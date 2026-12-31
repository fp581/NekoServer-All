"""Configure private Rust host/Steam/Samba snapshots and staged recovery."""

import json
import os
from pathlib import Path
import pwd
import re
import subprocess

import native_runtime
import host
from modules.app_backup import kept_count
from translatable import filled
from neko_common import (
    NEEDS_ROOT,
    RESUME_TIMEOUT,
    whole_number,
    SYSTEMD_UNITS,
    atomic_json,
    check_units,
    host_timezone,
    nightly_timer,
    refresh_settings,
    safe_path,
    verify_storage,
    write_units,
    job_times,
)

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = (
    "Back up the settings of this server, NekoServer, Samba and Steam every night, and the extra folders you list"
)
HOST_FILES = (
    '/etc/fstab',
    '/etc/hostname',
    '/etc/hosts',
    '/etc/locale.conf',
    '/etc/vconsole.conf',
    '/etc/passwd',
    '/etc/group',
    '/etc/docker/daemon.json',
    # This PC's iSCSI name, the one the NAS allows (also saved in the settings, which setup
    # puts back). The targets' own records are not kept: they hold the CHAP password in
    # plain text, and setup asks for it again after Linux is installed again.
    '/etc/iscsi/initiatorname.iscsi',
    # The i2c driver OpenRGB needs for memory and motherboard lighting.
    '/etc/modules-load.d/nekoserver-i2c.conf',
    # OpenRGB's own settings, not its whole folder: the server writes a log there
    # all the time (logs/), which made the settings backup fail now and then.
    '/var/lib/nekoserver-openrgb/OpenRGB/OpenRGB.json',
    '/var/lib/nekoserver-openrgb/OpenRGB/sizes.ors',
)
HOST_DIRS = (
    '/etc/nekoserver-backups',
    '/etc/nekoserver-os',
    '/etc/nekoserver-notifications',
    '/etc/nekoserver-gateway',
    '/etc/nekoserver-heartbeat',
    '/etc/systemd/sleep.conf.d',
    '/etc/systemd/logind.conf.d',
    '/etc/systemd/journald.conf.d',
    # Fan curves, lighting choices and the PIN hash; the dashboard's settings.
    '/etc/nekoserver-control',
    '/etc/nekoserver-dashboard',
)
PRIVATE = Path('/etc/nekoserver-backups/host.json')
SETTINGS_BACKUPS = 'server settings backups'
BACKUP_UNIT, BACKUP_TIMER = 'nekoserver-host-backup.service', 'nekoserver-host-backup.timer'
RESUME_UNIT = 'nekoserver-host-resume.service'
SAMBA_UNITS = 'smb.service smbd.service nmb.service nmbd.service'  # by every Linux's names for them
OWN_UNITS = str(SYSTEMD_UNITS / 'nekoserver-')  # how the path of each of NekoServer's services starts


NO_SUCH_USER = (
    'The server settings backup is not set up, because this server has no account with the name setup should save the Steam '
    'files of. Put your own login name in "user" under "host_backup" in my-config.json, then run setup again.'
)


def settings(config):
    opts = config.get('host_backup', {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"host_backup" in my-config.json must be a group of settings, {...}. Setup stops until it is fixed.'
        )
    for key in ('steam', 'samba'):
        if type(opts.get(key, True)) is not bool:
            raise RuntimeError(
                f'"{key}" under "host_backup" in my-config.json must be true or false. Setup stops until it is fixed.'
            )
    whole_number(opts, 'host_backup', 'minimum_free_gb', 2, 1, 1024)
    kept_count(config, 'host_backup', SETTINGS_BACKUPS)  # 1 to 7, or an earlier setting kept as it was
    paths = opts.get('extra_paths', [])
    if not isinstance(paths, list) or len(paths) > 32 or any(not isinstance(p, str) for p in paths):
        raise RuntimeError(
            '"extra_paths" under "host_backup" in my-config.json must be a list of at most 32 folders, each with its full '
            'path. Setup stops until it is fixed.'
        )
    return opts


def previous_user(target=None):
    """The account host snapshots already back up (None when not installed yet)."""
    try:
        saved = json.loads((target or PRIVATE).read_text()).get('host_backup', {})
    except (OSError, ValueError, AttributeError):
        return None
    try:
        if isinstance(saved.get('user'), str):
            return pwd.getpwnam(saved['user'])
        if type(saved.get('steam_uid')) is int:
            return pwd.getpwuid(saved['steam_uid'])
    except KeyError:
        return None
    return None


def choose_user(config, opts, previous):
    selected = opts.get('user', 'auto')
    if selected == 'auto':
        # Keep backing up the same person: setup run later by another administrator
        # (or with sudo from another account) must not switch whose files are copied.
        if previous is not None:
            return previous
        selected = os.environ.get('SUDO_USER') or config.get('tv', {}).get('user', 'auto')
    if selected == 'auto':
        return pwd.getpwuid(config.get('media', {}).get('uid', 1000))
    if isinstance(selected, str) and re.fullmatch(r'[a-z_][a-z0-9_-]*[$]?', selected):
        return pwd.getpwnam(selected)
    raise RuntimeError(NO_SUCH_USER)


def system_paths():
    """Host settings and NekoServer's own units, always backed up when present."""
    family = host.family_or_default()
    paths = (
        [str(SYSTEMD_UNITS / name) for name in (BACKUP_UNIT, BACKUP_TIMER, RESUME_UNIT)]
        + list(HOST_FILES)
        + list(family.settings)
        + list(HOST_DIRS)
    )
    # Preserve only NekoServer units/drop-ins, not unrelated host services.
    paths += [str(p) for p in sorted(SYSTEMD_UNITS.glob('nekoserver-*')) if not p.is_symlink() and str(p) not in paths]
    paths += [str(SYSTEMD_UNITS / name) for name in (family.service('docker') + '.d', family.service('samba') + '.d')]
    return paths


def owned_home(user):
    home = safe_path(user.pw_dir)
    if user.pw_uid < 1000 or not home.is_absolute() or not home.is_dir() or home.stat().st_uid != user.pw_uid:
        raise RuntimeError(
            f'The server settings backup saves one person\'s Steam files, and the account {user.pw_name} cannot be that '
            'person: it is a system account, or its home folder is missing or belongs to someone else. Put your own login '
            'name in "user" under "host_backup" in my-config.json, then run setup again.'
        )
    return home


def steam_paths(home):
    """Every Steam folder in this home, native and Flatpak alike: a person who switched
    keeps the old one beside the new, and only one of them holds the current saves (the
    nightly backup takes the games' Proton folders from the one signed in to last). A
    folder may be a link to another disk; links are resolved only here, and where they
    lead must belong to the home's owner."""
    roots = [
        home / '.local/share/Steam',
        home / '.steam/steam',
        home / '.var/app/com.valvesoftware.Steam/.local/share/Steam',
    ]
    found = dict.fromkeys(root.resolve(strict=True) for root in roots if root.exists())
    for steam in found:
        if steam.stat().st_uid != home.stat().st_uid:
            raise RuntimeError(
                f'The Steam folder {steam} belongs to another account, so the server settings backup cannot take it, and '
                'this part of setup stops here. To leave Steam out of that backup, set "steam" to false under "host_backup" in '
                'my-config.json, then run setup again.'
            )
    return [steam / name for steam in found or [roots[0]] for name in ('config', 'userdata', 'steamapps/compatdata')]


def extra_path(config, home, value):
    path = safe_path(value)
    media = Path(config['media_mount'])
    if not path.is_absolute() or not any(root in path.parents for root in (home, Path(config['data_mount']), media)):
        raise RuntimeError(
            f'"extra_paths" under "host_backup" in my-config.json names {path}, which is neither in your home folder nor on '
            "one of NekoServer's drives. Setup stops until it is fixed."
        )
    if path == media / 'backups' or media / 'backups' in path.parents:
        raise RuntimeError(
            f'"extra_paths" under "host_backup" in my-config.json names {path}, which is where the backups are kept: a backup '
            'cannot hold itself. Setup stops until it is taken out.'
        )
    return path


def guard(config, previous=None):
    """Resolve the selected desktop identity at install time, never at timer time.
    With user "auto", the account chosen the first time stays chosen."""
    opts = settings(config)
    sources = []

    def add(path, optional=True, steam=False):
        row = {'id': 'source' + str(len(sources)), 'path': str(Path(path)), 'optional': optional}
        if steam:
            # Left out (and reported) on a night Steam is open; the rest is still saved.
            row['steam'] = True
        sources.append(row)

    add(Path(config['data_mount']) / 'installer/releases')
    add(Path(config['data_mount']) / 'gateway')
    for path in system_paths():
        add(path)
    user = user_paths(config, opts, previous, add)
    samba = opts.get('samba', True)
    if samba:
        add('/etc/samba')
        add('/var/lib/samba')
    value = native_runtime.storage_config(config)
    value['host_backup'] = {
        'sources': sources,
        'samba': samba,
        'steam_uid': user.pw_uid if user and opts.get('steam', True) else None,
        'user': user.pw_name if user else None,
        'minimum_free_bytes': opts.get('minimum_free_gb', 2) * 1024**3,
        # "earlier": an older settings file's count outside 1 to 7, kept as it is.
        'keep_snapshots': kept_count(config, 'host_backup', SETTINGS_BACKUPS)[0],
        **({'earlier': True} if kept_count(config, 'host_backup', SETTINGS_BACKUPS)[1] else {}),
    }
    return value


def user_paths(config, opts, previous, add):
    """Steam's folders and the extra paths in the desktop account's home, handed to `add`.
    Returns that account, or None when neither is backed up."""
    if not (opts.get('steam', True) or opts.get('extra_paths')):
        return None
    user = choose_user(config, opts, previous)
    home = owned_home(user)
    for path in steam_paths(home) if opts.get('steam', True) else []:
        add(path, steam=True)
    for value in opts.get('extra_paths', []):
        add(extra_path(config, home, value), False)
    return user


def expected(config, target=None):
    """What the installed list should hold: the same answer for setup, refresh and the
    acceptance check (the account already backed up stays chosen)."""
    return guard(config, previous_user(target))


def same_backup(saved, wanted):
    """Whether two lists save the same places. NekoServer's own services do not count: some
    are there only for a while (an upgrade's, a restart still owed), each setup run lists
    the ones of that moment, and one that is gone is passed over at night."""

    def places(value):
        listed = value.get('host_backup', {})
        kept = {
            (row.get('path'), row.get('optional'), row.get('steam'))
            for row in listed.get('sources', [])
            if not str(row.get('path')).startswith(OWN_UNITS)
        }
        return {**value, 'host_backup': {**listed, 'sources': kept}}

    return places(saved) == places(wanted)


def refresh(config, log, target=None):
    """After every setup step: an existing host snapshot list is brought up to date
    (new releases add places to back up), even when only another part of the server
    was set up. Nothing happens when host snapshots are not installed."""
    target = target or PRIVATE
    if not target.is_file():
        return False
    try:
        wanted = expected(config, target)
    except (KeyError, RuntimeError) as exc:
        log(f'Server settings backup: what it saves was not brought up to date. {exc}')
        return False
    return refresh_settings(target, wanted, log, 'Server settings backup')


# Sandboxing for the snapshot and its resume service (systemd.exec(5)): they read the
# settings, the chosen home's Steam files and Samba's, write the snapshot onto the HDD and
# their record into /etc, and stop and start Samba through systemd. So: home folders
# read-only, a /tmp of their own, the kernel's settings and control groups read-only, and
# no new privileges. Not ProtectSystem (the record in /etc), nor ProtectClock or
# PrivateDevices (the drive check reads the drives' own IDs with blkid).
SANDBOX = (
    'NoNewPrivileges=yes\nRestrictRealtime=yes\nRestrictSUIDSGID=yes\nLockPersonality=yes\n'
    'SystemCallArchitectures=native\nPrivateTmp=yes\nProtectHome=read-only\nProtectKernelTunables=yes\n'
    'ProtectControlGroups=yes\n'
)


def definitions(config, binary, private):
    settings(config)
    time = job_times(config)['host']  # an hour after the daily time setup asked for (backup_times)
    resume = f'{binary} host-resume --config {private}'
    mounts = f'RequiresMountsFor={config["data_mount"]} {config["media_mount"]}\n'
    # A night missed while the PC was off is caught up at boot, when the resume service
    # runs too and holds the same job lock: the backup waits for it instead of failing.
    # Both wait for Samba to finish starting, so neither ever finds Samba half started.
    return {
        BACKUP_UNIT: '[Unit]\nDescription=NekoServer host and user snapshot\n'
        + mounts
        + f'After={RESUME_UNIT} nekoserver-maintenance-resume.service {SAMBA_UNITS}\n'
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=6h\n'
        + f'ExecStart={binary} host-snapshot --config {private}\nExecStopPost={resume}\nTimeoutStopSec={RESUME_TIMEOUT}\n'
        + SANDBOX,
        BACKUP_TIMER: nightly_timer(
            'NekoServer nightly host and user snapshot', time, host_timezone(config), persistent=True
        ),
        RESUME_UNIT: '[Unit]\nDescription=NekoServer recover Samba after interrupted snapshot\n'
        + mounts
        + f'After={SAMBA_UNITS}\n'
        + f'[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec={RESUME_TIMEOUT}\n'
        + f'ExecStart={resume}\n'
        + SANDBOX
        + '[Install]\nWantedBy=multi-user.target\n',
    }


def run(context):
    settings(context.config)
    if not context.apply:
        context.log('This run only looked: the server settings backup was not changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    verify_storage(context.config)
    try:
        options = expected(context.config)
    except KeyError:
        return {'status': 'needs_setup', 'reason': NO_SUCH_USER}
    binary = native_runtime.deploy_on_ssd(context.config)
    private = safe_path(PRIVATE)
    units = definitions(context.config, binary, private)
    check_units(units, 'server settings backup')
    atomic_json(private, options)
    write_units(units)
    for command in (
        ['systemctl', 'daemon-reload'],
        ['systemctl', 'enable', RESUME_UNIT],  # for the next start: modules/recovery.py finishes a cut-off one
        ['systemctl', 'enable', '--now', BACKUP_TIMER],
    ):
        subprocess.run(command, check=True, capture_output=True, timeout=300)
    context.log(
        filled(
            'Server settings backup: on, every night at {time}. It saves the settings of this server and NekoServer, '
            "Samba's settings and accounts, Steam's settings and saves (only on a night when Steam is closed) and the "
            'extra folders in "extra_paths", if you listed any, to the media drive.',
            time=job_times(context.config)['host'],
        )
    )
