"""Install OS-wide no-sleep policy, bounded journal and guarded HDD boot policy."""

import json
import os
import re
from pathlib import Path
import shutil
import subprocess

import native_runtime
import host
from translatable import filled, technical
from neko_common import (
    INTERNET_ONLY_SANDBOX,
    OWN_FILE_MARK,
    MANAGED_UNIT,
    SHARED,
    whole_number,
    SYSTEMD_UNITS,
    VERSION,
    atomic_json,
    atomic_write,
    check_units,
    findmnt,
    safe_path,
    verify_storage,
    write_units,
    without_stop,
)

HDD_UNIT = 'nekoserver-hdd-policy.service'
# Brings the apps back when the SSD or HDD returns after a drop-out (see runtime drive_return.rs).
DRIVE_UNIT = 'nekoserver-drive-return.service'
DRIVE_SETTINGS = Path('/etc/nekoserver-os/drives.json')
HDD_GUARD = Path('/etc/nekoserver-os/storage.json')  # the HDD policy's settings (hdd_guard)
# Checks the drives on a network storage box every minute (runtime nas_watch.rs).
NAS_WATCH = SHARED['nas_watch']['service']
NAS_WATCH_TIMER = SHARED['nas_watch']['timer']
# Starts a software RAID array left waiting for a missing disk (mirror_units below).
MIRROR_START = 'nekoserver-mirror-start.service'
MIRROR_START_TIMER = 'nekoserver-mirror-start.timer'
# Puts the name lookup settings back that a power cut left with Tailscale (runtime name_lookup.rs).
NAME_LOOKUP = 'nekoserver-name-lookup.service'
# Tries every 10 minutes whether names on the internet can be looked up (runtime name_lookup.rs).
LOOKUP_CHECK, LOOKUP_CHECK_TIMER = native_runtime.LOOKUP_CHECK, native_runtime.LOOKUP_CHECK_TIMER


DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Keep the server awake, limit the size of its logs, and set how the media drive saves power'
# Sandboxing for these root services (systemd.exec(5)) that needs no mount namespace of
# their own: drive return releases a dead mount itself (umount), which in a namespace of
# its own would be released for that namespace only, and the drive never mounted again.
# Left out, as each would break a service here: ProtectSystem (the jobs write to /etc),
# ProtectClock and PrivateDevices (both close /dev: hdparm, and blkid reading a drive),
# and a smaller capability set (umount, hdparm and reading the drives need root's).
SANDBOX = (
    'NoNewPrivileges=yes\nRestrictRealtime=yes\nRestrictSUIDSGID=yes\nLockPersonality=yes\n'
    'SystemCallArchitectures=native\nUMask=0077\n'
)
# The HDD power service only reads the mounts and drives (findmnt, lsblk, blkid) and sets
# the drive's timer (hdparm): it also gets a /tmp of its own, no home folders, and the
# kernel's settings and control groups read-only.
SANDBOX_NAMESPACED = SANDBOX + 'PrivateTmp=yes\nProtectHome=yes\nProtectKernelTunables=yes\nProtectControlGroups=yes\n'
TARGETS = ('sleep.target', 'suspend.target', 'hibernate.target', 'hybrid-sleep.target', 'suspend-then-hibernate.target')
MARKER = OWN_FILE_MARK + ' server_os\n'


def settings(config):
    opts = config.get('server_os', {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"server_os" in my-config.json must be a section in braces ({ ... }). Setup stops until it is fixed.'
        )
    policy = opts.get('hdd_policy', 'keep_spinning')
    if policy not in ('keep_spinning', 'idle', 'unchanged'):
        raise RuntimeError(
            '"hdd_policy" under "server_os" in my-config.json must be "keep_spinning", "idle" or "unchanged". Setup '
            'stops until it is fixed.'
        )
    minutes = opts.get('hdd_idle_minutes', 60)
    if type(minutes) is not int or minutes not in range(30, 331, 30):
        raise RuntimeError(
            '"hdd_idle_minutes" under "server_os" in my-config.json must be a whole number of minutes from 30 to '
            '330, in steps of 30. Setup stops until it is fixed.'
        )
    values = {}
    for key, default, low, high in (
        ('journal_disk_mb', 512, 64, 4096),
        ('journal_ram_mb', 64, 16, 256),
        ('journal_retention_days', 14, 1, 90),
    ):
        values[key] = whole_number(opts, 'server_os', key, default, low, high)
    return policy, values


def hdd_guard(config):
    policy, _ = settings(config)
    return {
        **native_runtime.storage_config(config),
        'server_os': {
            'hdd_policy': policy,
            'hdd_idle_minutes': config.get('server_os', {}).get('hdd_idle_minutes', 60),
        },
    }


# The sleep targets that were masked before NekoServer masked them: the uninstaller
# unmasks only the others, so a PC that was kept awake on purpose stays that way.
MASKS_BEFORE = Path('/etc/nekoserver-os/sleep-masks-before.json')


def masked(name, units=SYSTEMD_UNITS):
    path = Path(units) / name
    return path.is_symlink() and os.readlink(path) == '/dev/null'


def remember_masks(definitions, record=MASKS_BEFORE, units=SYSTEMD_UNITS):
    """Written once, the first time: which targets were already masked. An older install
    without this record (its own drop-ins are there already) masked them itself: none."""
    if record.exists():
        return
    ours = any(Path(name).is_file() and Path(name).read_text().startswith(MARKER) for name in definitions)
    before = [] if ours else [name for name in TARGETS if masked(name, units)]
    atomic_json(record, {'format': 'neko-sleep-masks-v1', 'masked_before': before})


JOURNALD = Path('/etc/systemd/journald.conf')
JOURNAL_DROPIN = '/etc/systemd/journald.conf.d/90-nekoserver.conf'


def files(config, journald=JOURNALD):
    _, values = settings(config)
    wanted, _ = journal_limits(values, journald)
    return {
        '/etc/systemd/sleep.conf.d/90-nekoserver.conf': MARKER
        + '[Sleep]\nAllowSuspend=no\nAllowHibernation=no\nAllowHybridSleep=no\nAllowSuspendThenHibernate=no\n',
        # A laptop as the server keeps running with its lid closed.
        '/etc/systemd/logind.conf.d/90-nekoserver.conf': MARKER
        + '[Login]\nIdleAction=ignore\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\n'
        'HandleLidSwitchDocked=ignore\n',
        JOURNAL_DROPIN: MARKER + '[Journal]\n' + ''.join(key + '=' + value + '\n' for key, value in wanted.items()),
    }


# The journal limits NekoServer sets, and which way is stricter: a smaller disk or RAM
# limit or a shorter keeping time, but more disk kept free.
SIZE_UNITS = {'': 1, 'K': 1024, 'M': 1024**2, 'G': 1024**3, 'T': 1024**4, 'P': 1024**5, 'E': 1024**6}
TIME_UNITS = {
    'us': 1e-6,
    'usec': 1e-6,
    'ms': 1e-3,
    'msec': 1e-3,
    's': 1,
    'sec': 1,
    'second': 1,
    'seconds': 1,
    'm': 60,
    'min': 60,
    'minute': 60,
    'minutes': 60,
    'h': 3600,
    'hr': 3600,
    'hour': 3600,
    'hours': 3600,
    'd': 86400,
    'day': 86400,
    'days': 86400,
    'w': 604800,
    'week': 604800,
    'weeks': 604800,
    'M': 2629800,
    'month': 2629800,
    'months': 2629800,
    'y': 31557600,
    'year': 31557600,
    'years': 31557600,
}


def size_bytes(text):
    """journald's size ("512M", "1G", "1048576") in bytes, or None when it is not one."""
    found = re.fullmatch(r'(\d+(?:\.\d+)?)\s*([KMGTPE]?)i?B?', text.strip(), re.IGNORECASE)
    return float(found.group(1)) * SIZE_UNITS[found.group(2).upper()] if found else None


def time_seconds(text):
    """journald's time span ("14day", "2 weeks", "1h 30min", "3600") in seconds, or None."""
    parts = re.findall(r'(\d+(?:\.\d+)?)\s*([A-Za-z]*)', text)
    if not parts or re.sub(r'(\d+(?:\.\d+)?)\s*([A-Za-z]*)', '', text).strip():
        return None
    total = 0.0
    for number, unit in parts:
        if (unit or 's') not in TIME_UNITS:
            return None
        total += float(number) * TIME_UNITS[unit or 's']
    return total


def stricter(key, theirs, ours):
    """True when the administrator's value limits the journal at least as much as ours.
    0 (or a value that cannot be read) is never stricter: for keeping time it means no limit."""
    measure = time_seconds if key == 'MaxRetentionSec' else size_bytes
    mine, other = measure(ours), measure(theirs)
    if not other or mine is None:
        return False
    return other >= mine if key == 'SystemKeepFree' else other <= mine


def journald_files(journald=JOURNALD):
    """journald.conf and the administrator's drop-ins beside it (never NekoServer's own),
    in the order journald reads them: the main file first, then the drop-ins by name."""
    folder = Path(str(journald) + '.d')
    try:
        dropins = sorted(
            (p for p in folder.glob('*.conf') if p.name != Path(JOURNAL_DROPIN).name), key=lambda p: p.name
        )
    except OSError:
        dropins = []
    return [Path(journald)] + dropins


def journal_settings(path):
    """{key: value} of the [Journal] section of one journald file ({} when unreadable)."""
    try:
        lines = Path(path).read_text(errors='replace').splitlines()
    except OSError:
        return {}
    found, section = {}, ''
    for line in (line.strip() for line in lines):
        if line.startswith('['):
            section = line
        elif section == '[Journal]' and '=' in line and not line.startswith(('#', ';')):
            key, _, value = line.partition('=')
            found[key.strip()] = value.strip()
    return found


# The my-config.json setting (under "server_os") for each limit you can choose.
JOURNAL_OPTIONS = {
    'SystemMaxUse': 'journal_disk_mb',
    'RuntimeMaxUse': 'journal_ram_mb',
    'MaxRetentionSec': 'journal_retention_days',
}


def admin_journal(ours, journald=JOURNALD):
    """The administrator's own journal limits: ({key: (value, file)} that NekoServer's
    drop-in would override, {key: (value, file)} read after it, which win anyway). The
    last file journald reads a key from is the one that counts."""
    before, after = {}, {}
    for path in journald_files(journald):
        later = path.parent.name.endswith('.d') and path.name > Path(JOURNAL_DROPIN).name
        for key, theirs in journal_settings(path).items():
            if key in ours:
                (after if later else before)[key] = (theirs, path)
    return before, after


def journal_limits(values, journald=JOURNALD):
    """(the limits NekoServer's drop-in sets, what to say about the administrator's own).
    A drop-in wins over journald.conf, so a limit set there would be overridden silently:
    a stricter one is kept (NekoServer leaves that key out), a looser one is replaced and
    said. A drop-in of yours named after 90-nekoserver.conf wins anyway, and is said too."""
    ours = {
        'SystemMaxUse': f'{values["journal_disk_mb"]}M',
        'RuntimeMaxUse': f'{values["journal_ram_mb"]}M',
        'MaxRetentionSec': f'{values["journal_retention_days"]}day',
        'SystemKeepFree': '1G',
    }
    wanted, notes = dict(ours), []
    before, after = admin_journal(ours, journald)
    for key, (theirs, path) in before.items():
        if theirs == ours[key]:
            continue
        named = journal_named(key, theirs, path, ours[key])
        if stricter(key, theirs, ours[key]):
            del wanted[key]
            notes.append(filled(JOURNAL_STRICTER, **named))
        elif key in JOURNAL_OPTIONS:
            notes.append(filled(JOURNAL_REPLACED_KEEP, option=JOURNAL_OPTIONS[key], **named))
        else:
            notes.append(filled(JOURNAL_REPLACED, **named))
    for key, (theirs, path) in after.items():
        if theirs != ours[key]:
            notes.append(filled(JOURNAL_READ_AFTER, **journal_named(key, theirs, path, ours[key])))
    return wanted, notes


# What journal_limits says of a log limit of yours. {setting}: yours ("SystemMaxUse=8G"),
# {file}: where it is, {ours}: NekoServer's value.
JOURNAL_STRICTER = "Logs: your {setting} ({file}) is stricter than NekoServer's {ours}, so yours is kept."
JOURNAL_REPLACED = (
    "Logs: your {setting} ({file}) is replaced by NekoServer's {ours} (its drop-in wins over journald.conf)."
)
JOURNAL_REPLACED_KEEP = (
    "Logs: your {setting} ({file}) is replaced by NekoServer's {ours} (its drop-in wins over journald.conf). To "
    'keep yours, set "{option}" under "server_os" in my-config.json.'
)
JOURNAL_READ_AFTER = "Logs: your {setting} ({file}) is read after NekoServer's drop-in, so it wins over {ours}."


def journal_named(key, theirs, path, ours):
    """The values of a journal_limits sentence."""
    return {'setting': technical(f'{key}={theirs}'), 'file': technical(str(path)), 'ours': technical(ours)}


def log_journal_limits(config, log, journald=JOURNALD):
    for note in journal_limits(settings(config)[1], journald)[1]:
        log(note)


def drive_devices(config, run=subprocess.run):
    """systemd's names for the devices of the SSD, the HDD and each other drive something
    is placed on, by their IDs: drive-return runs when one of them appears, and
    starts the apps Docker could not start while it was away (drive_return.rs)."""
    import nfs_exports
    from neko_common import drives_watched

    names = []
    # Watched, not only in use: a drive that holds only a folder the Media folders page made
    # comes back the same way.
    for key in ('data_ssd', 'media_hdd', *drives_watched(config)):
        if nfs_exports.export_of(config['storage'][key]):
            # A folder the NAS shares has no device systemd could see return: the NAS
            # check starts drive-return once the NAS answers again (nas_watch.rs).
            continue
        uuid = config['storage'][key]['uuid']
        shown = run(
            ['systemd-escape', '--path', '--suffix=device', '/dev/disk/by-uuid/' + uuid],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        names.append(shown)
    return names


def drive_unit(binary, devices):
    """Run whenever either drive appears (at boot too, when there is nothing to do), after
    the drives have been mounted at boot: the drives mounted again, Docker and the shares
    started, then each job a missing drive cut off finished (drive_return.rs)."""
    return (
        '[Unit]\nDescription=NekoServer bring the apps back when a drive returns\n'
        'After=local-fs.target\n'
        '[Service]\nType=oneshot\n'
        f'ExecStart={binary} drive-return --config {DRIVE_SETTINGS}\n'
        # It waits up to 10 minutes for a drive, then finishes any job the drive cut off
        # (a monthly update's rollback included), which must never be cut off itself.
        'TimeoutStartSec=infinity\n' + SANDBOX + '[Install]\nWantedBy=' + ' '.join(devices) + '\n'
    )


# The units' Descriptions: also how setup knows they are its own, so a format between
# releases, never reworded (neko_common.OWN_UNIT_DESCRIPTION).
NAS_WATCH_DESCRIPTION = 'NekoServer check the drives on the network storage box'
NAS_WATCH_OWNED = '[Unit]\nDescription=NekoServer check the drives'  # as every release wrote them
HDD_DESCRIPTION = 'NekoServer verified media HDD standby policy'


def nas_watch_units(binary):
    """The check, every minute, of the drives on a network storage box (nas_watch.rs):
    the apps stopped once when one stops taking writes, started again once all do."""
    return {
        NAS_WATCH: f'[Unit]\nDescription={NAS_WATCH_DESCRIPTION}\n'
        'After=remote-fs.target\n[Service]\nType=oneshot\n'
        f'ExecStart={binary} nas-watch --config {DRIVE_SETTINGS}\n'
        # Each step has its own limit: the test write 20 s, each resume job it runs 3 h
        # (drive_return.rs). The service itself has no limit: one would kill it mid-rollback.
        'TimeoutStartSec=infinity\n' + SANDBOX,
        NAS_WATCH_TIMER: f'[Unit]\nDescription={NAS_WATCH_DESCRIPTION} every minute\n'
        '[Timer]\nOnBootSec=3min\nOnUnitInactiveSec=1min\nAccuracySec=10s\n[Install]\nWantedBy=timers.target\n',
    }


def on_a_nas(config):
    """A drive on a NAS: the SSD or the HDD, or only the backup drive (the NAS check
    logs in to it again when it drops out too)."""
    return (
        any(isinstance(r, dict) and r.get('network') for r in config.get('storage', {}).values())
        or config.get('network_storage', {}).get('wanted') is True
        or bool(native_runtime.shared_folders(config))  # a folder of yours on a share
    )


def mirror_units(mdadm):
    """A mirror (mdadm) that lost a disk is put together at boot from the disk left and
    then left waiting ("inactive"): Debian's and Ubuntu's initramfs start a waiting array
    only while they wait for the disk Linux runs from, and mdadm's own last resort (start
    it after 30 s) is never asked for, as there is no systemd in the initramfs to ask and
    afterwards the disk is already taken, so its mount would fail after 90 s. One minute
    into the boot, mdadm starts each array it put together part-way, as its last resort
    would have; with nothing waiting it changes nothing."""
    return {
        MIRROR_START: '[Unit]\nDescription=NekoServer start a mirror that lost a disk on the disk left\n'
        'DefaultDependencies=no\n[Service]\nType=oneshot\n'
        f'ExecStart=-{mdadm} --incremental --run --scan\n',
        MIRROR_START_TIMER: '[Unit]\nDescription=NekoServer wait for the disks of a mirror before starting it '
        'without one\nDefaultDependencies=no\n[Timer]\nOnBootSec=60\nAccuracySec=1s\n'
        '[Install]\nWantedBy=sysinit.target\n',
    }


def name_lookup_unit(binary):
    """Run before each start of Tailscale, which never waits long for it and starts whatever it
    finds. Without Tailscale nothing starts it."""
    return (
        '[Unit]\nDescription=NekoServer repair the name lookup after a power cut\n'
        f'Before={host.TAILSCALE_UNIT}\n[Service]\nType=oneshot\nExecStart={binary} name-lookup\n'
        'TimeoutStartSec=30\n' + SANDBOX + f'[Install]\nWantedBy={host.TAILSCALE_UNIT}\n'
    )


def lookup_check_units(binary):
    """The check behind the dashboard's alerts about name lookup and the internet: a user of its
    own, as the dashboard's collector has no network on purpose. Its result is in /run, so a
    restart starts the count again; the last address found is in /var/lib, so it outlives one."""
    folder = LOOKUP_CHECK.removesuffix('.service')
    return {
        LOOKUP_CHECK: '[Unit]\nDescription=NekoServer check that names on the internet can be looked up\n'
        'After=network-online.target\n[Service]\nType=oneshot\nDynamicUser=yes\nUMask=0077\n'
        f'RuntimeDirectory={folder}\nRuntimeDirectoryMode=0755\nRuntimeDirectoryPreserve=yes\n'
        f'StateDirectory={folder}\nStateDirectoryMode=0700\n'
        f'ExecStart={binary} name-lookup-check\nTimeoutStartSec=30\n' + INTERNET_ONLY_SANDBOX,
        LOOKUP_CHECK_TIMER: '[Unit]\nDescription=NekoServer check the name lookup every 10 minutes\n'
        '[Timer]\nOnBootSec=2min\nOnUnitInactiveSec=10min\n[Install]\nWantedBy=timers.target\n',
    }


def own_unit(path):
    return path.is_file() and path.read_text().startswith(MANAGED_UNIT)


def switch_mirror_start(mdadm, run):
    """The mirror start on with mdadm there (its units just written), off and taken away without."""
    if mdadm:
        run(['systemctl', 'reenable', MIRROR_START_TIMER], check=True, capture_output=True, timeout=30)
        return
    run(['systemctl', 'disable', MIRROR_START_TIMER], check=False, capture_output=True, timeout=30)
    for name in (MIRROR_START, MIRROR_START_TIMER):
        unit = SYSTEMD_UNITS / name
        if own_unit(unit):
            unit.unlink()


def refresh_drive_unit(config, log, run=subprocess.run, unit=None):
    """After a change made on the dashboard (a folder made on an Extra drive, or taken
    away): the drives drive-return waits for are the ones watched now, so a drive that got
    its first folder on the Media folders page is mounted again and its apps restarted
    when it is plugged back in. True when the unit was written."""
    unit = unit or SYSTEMD_UNITS / DRIVE_UNIT
    if not own_unit(unit):
        return False
    current = unit.read_text()
    started = re.search(r'^ExecStart=(\S+) drive-return ', current, re.MULTILINE)
    if not started:
        return False
    wanted = drive_unit(started.group(1), drive_devices(config, run))
    if wanted == current:
        return False
    atomic_write(unit, wanted, 0o644)
    run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    run(['systemctl', 'reenable', DRIVE_UNIT], check=True, capture_output=True, timeout=30)
    log('Drive return: the drives it waits for brought up to date')
    return True


def install_mirror_program(config, log):
    """mdadm, for a media drive that Add protection on the Drives page can give a second drive
    (mirror_make.wants_mdadm); on no other server. Protection is an extra: setup goes on without
    the program, and the Drives page then says what is missing."""
    import mirror_make
    import storage_jobs

    if shutil.which('mdadm'):
        return
    record = (config.get('storage') or {}).get('media_hdd') or {}
    source = findmnt('SOURCE', str(config.get('media_mount') or ''))
    if not source or not mirror_make.wants_mdadm(storage_jobs.ran, record, source):
        return
    try:
        host.current().install(['mdadm'])
    except RuntimeError as problem:
        log(
            filled(
                'Add protection on the Drives page is not ready yet: mdadm could not be installed. {why}',
                why=str(problem),
            )
        )


def install_drive_return(config, project, run=subprocess.run):
    # any_user: the name lookup check has a user of its own.
    binary = native_runtime.deploy(
        project, config, Path('/usr/local/lib/nekoserver-os') / ('v' + VERSION), any_user=True
    )
    units = {
        DRIVE_UNIT: drive_unit(binary, drive_devices(config, run)),
        NAME_LOOKUP: name_lookup_unit(binary),
        **lookup_check_units(binary),
    }
    check_units([*units, NAS_WATCH, NAS_WATCH_TIMER, MIRROR_START, MIRROR_START_TIMER], 'Drive return')
    atomic_json(safe_path(DRIVE_SETTINGS), native_runtime.storage_config(config))
    if on_a_nas(config):
        units.update(nas_watch_units(binary))
    mdadm = shutil.which('mdadm')
    if mdadm:
        units.update(mirror_units(mdadm))
    write_units(units)
    run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    # Re-enabled each run: the drives' IDs (and so the devices it waits for) may change.
    run(['systemctl', 'reenable', DRIVE_UNIT], check=True, capture_output=True, timeout=30)
    # These are written on every run, so an older server gets them too.
    run(['systemctl', 'reenable', NAME_LOOKUP], check=True, capture_output=True, timeout=30)
    run(['systemctl', 'enable', '--now', LOOKUP_CHECK_TIMER], check=True, capture_output=True, timeout=30)
    switch_mirror_start(mdadm, run)
    if on_a_nas(config):
        run(['systemctl', 'enable', '--now', NAS_WATCH_TIMER], check=True, capture_output=True, timeout=30)
    else:
        # No drive on a NAS (any more): no check of one.
        run(['systemctl', 'disable', '--now', NAS_WATCH_TIMER], check=False, capture_output=True, timeout=30)
        for name in (NAS_WATCH, NAS_WATCH_TIMER):
            unit = Path('/etc/systemd/system') / name
            if unit.is_file() and unit.read_text().startswith(NAS_WATCH_OWNED):
                unit.unlink()


def unit(binary, guard, config):
    return (
        f'[Unit]\nDescription={HDD_DESCRIPTION}\n'
        f'RequiresMountsFor={config["data_mount"]} {config["media_mount"]}\n'
        '[Service]\nType=oneshot\nRemainAfterExit=yes\n'
        f'ExecStart={binary} hdd-policy --config {guard}\nTimeoutStartSec=180\n'
        + SANDBOX_NAMESPACED
        + '[Install]\nWantedBy=multi-user.target\n'
    )


def run(context):
    policy, _ = settings(context.config)
    definitions = files(context.config)
    if not context.apply:
        context.log(
            filled(
                'Server settings: switches sleep off, limits the size of the logs, and sets the media drive\'s power '
                'setting ({policy}). Linux keeps managing its memory cache.',
                policy=technical(policy),
            )
        )
        return
    if os.geteuid() != 0 or not shutil.which('systemctl'):
        raise RuntimeError(
            'The server settings step needs administrator rights and systemd. Run setup with sudo on a Linux that '
            'uses systemd.'
        )
    refuse_files_of_others(definitions)
    remember_masks(definitions)
    log_journal_limits(context.config, context.log)
    for name, content in definitions.items():
        atomic_write(Path(name), content, 0o644)
    subprocess.run(['systemctl', 'mask', *TARGETS], check=True, capture_output=True, timeout=30)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    subprocess.run(['systemctl', 'restart', 'systemd-journald.service'], check=True, capture_output=True, timeout=30)
    # Existing logind sessions are retained. Masks/sleep policy apply immediately;
    # IdleAction is also loaded on the next normal reboot.
    context.log(
        'Server settings: sleep is off and the logs have a size limit. The screen may still go dark when idle; that '
        'does not stop the server.'
    )
    install_mirror_program(context.config, context.log)
    install_drive_return(context.config, Path(__file__).resolve().parents[1])
    context.log(
        'Drive return: when the apps drive or the media drive is connected again after it was away, NekoServer opens '
        'it again and the apps start again by themselves.'
    )
    if policy == 'unchanged':
        hdd_policy_off(context)
        return
    return hdd_policy_on(context, policy)


# A sleep setting of someone else's, which setup does not overwrite.
OWN_SLEEP_SETTING = (
    'This server has a sleep setting of its own that setup does not overwrite, so it cannot switch sleep off and '
    'this part of setup stops here: {file}. Move it aside, then run setup again.'
)


def refuse_files_of_others(definitions):
    """Setup's drop-ins and sleep masks go only where there is nothing, or its own: a
    file, unit or link someone else made stops setup (RuntimeError). Masks are
    deliberate symlinks to /dev/null; their parents are inspected separately."""
    for name in definitions:
        path = safe_path(name)
        if path.exists() and not path.read_text().startswith(MARKER):
            raise RuntimeError(
                filled(
                    'A settings file that setup would write is already there and is not NekoServer\'s, so setup leaves it '
                    'as it is and this part of setup stops here: {file}. Move it aside, then run setup again.',
                    file=technical(str(path)),
                )
            )
    for name in TARGETS:
        path = SYSTEMD_UNITS / name
        safe_path(path.parent)
        if path.is_symlink():
            if os.readlink(path) != '/dev/null':
                raise RuntimeError(filled(OWN_SLEEP_SETTING, file=technical(str(path))))
        elif path.exists():
            raise RuntimeError(filled(OWN_SLEEP_SETTING, file=technical(str(path))))


def hdd_policy_off(context):
    """No HDD power setting: the one setup made before (its own unit) is switched off and
    deleted. A file left behind would name an older release and fail an upgrade's last check."""
    previous = safe_path(SYSTEMD_UNITS / HDD_UNIT)
    if previous.exists():
        if f'Description={HDD_DESCRIPTION}\n' not in previous.read_text():
            raise RuntimeError(
                filled(
                    'A service for the media drive\'s power setting is there and is not NekoServer\'s, so setup leaves '
                    'it as it is and this part of setup stops here: {file}. Move it aside, then run setup again.',
                    file=technical(str(previous)),
                )
            )
        subprocess.run(['systemctl', 'disable', '--now', HDD_UNIT], check=True, capture_output=True, timeout=30)
        previous.unlink()
        subprocess.run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    context.log(
        "Media drive power: left as it is (\"unchanged\"). NekoServer's earlier power setting, if any, is switched "
        'off; a setting it changed on the drive itself stays until you change it back.'
    )


def hdd_policy_on(context, policy):
    """The media HDD's power setting applied at every start (hdparm, through the runtime's
    own service), and what the service did; a needs_setup result when it can't be."""
    verify_storage(context.config)
    if not shutil.which('hdparm'):
        family = host.current()
        if family.available('hdparm'):
            family.install(['hdparm'])
    if not shutil.which('hdparm'):
        return {
            'status': 'needs_setup',
            'reason': (
                'Sleep is off and the logs have a size limit. To let the media drive spin down too, install hdparm, '
                'then run setup again.'
            ),
        }
    binary = native_runtime.deploy(
        Path(__file__).resolve().parents[1], context.config, Path('/usr/local/lib/nekoserver-os') / ('v' + VERSION)
    )
    guard = safe_path(HDD_GUARD)
    check_units([HDD_UNIT], 'HDD policy')
    atomic_json(guard, hdd_guard(context.config))
    write_units({HDD_UNIT: unit(binary, guard, context.config)})
    subprocess.run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    result = subprocess.run(['systemctl', 'enable', HDD_UNIT], capture_output=True, timeout=190, check=False)
    if result.returncode:
        return {
            'status': 'needs_setup',
            'reason': filled(
                "Sleep is off and the logs have a size limit. The media drive's power setting did not work, or the "
                'drive does not support it. No setting was forced on any drive. To see why, run  sudo journalctl -u '
                '{unit} .',
                unit=technical(HDD_UNIT),
            ),
        }
    repeated = subprocess.run(['systemctl', 'restart', HDD_UNIT], capture_output=True, timeout=190, check=False)
    if repeated.returncode:
        return {
            'status': 'needs_setup',
            'reason': hdd_not_started(hdd_service_said('runtime failed')),
        }
    # What the service did: the timer it set, or why the drive keeps its own settings
    # (in a USB case, an SSD, encrypted): nothing for anyone to do then. Read from its line
    # for programs; a runtime of 2.0.0-rc.13 or earlier writes only the line for people.
    result = hdd_result()
    said = result['said'] if result else hdd_service_said(OLD_HDD_SAID)
    if said:
        context.log(filled('Media drive power: {said}', said=said))
    else:
        context.log(filled('Media drive power: {policy}, set at every start.', policy=technical(policy)))


def hdd_not_started(why):
    """The step's reason when the media drive's power service did not start (`why`: what it
    logged, or '')."""
    if why:
        return filled(HDD_NOT_STARTED_BECAUSE, why=without_stop(why), unit=technical(HDD_UNIT))
    return filled(HDD_NOT_STARTED, unit=technical(HDD_UNIT))


HDD_NOT_STARTED = (
    "The media drive's power-saving service did not start, and it recorded no reason. Setup goes on without it, "
    'and the drive keeps its own power settings. The log:  sudo journalctl -u {unit}'
)
HDD_NOT_STARTED_BECAUSE = (
    "The media drive's power-saving service did not start: {why}. Setup goes on without it, and the drive keeps "
    'its own power settings. The log:  sudo journalctl -u {unit}'
)


# How the runtime's HDD policy service begins its line for programs (os_policy.rs
# RESULT_LINE): JSON with "applied" and "said". A format, never reworded.
HDD_RESULT = 'NekoServer HDD policy result: '
# How a runtime of 2.0.0-rc.13 or earlier began its line for people, the only one it wrote.
OLD_HDD_SAID = 'Drive power settings:'


def hdd_result(run=subprocess.run):
    """The HDD policy service's last result for programs ({'applied', 'said'}), or None
    when its log holds none (an older runtime, or no log)."""
    found = hdd_service_said(HDD_RESULT, run)
    try:
        value = json.loads(found) if found else None
    except ValueError:
        return None
    if isinstance(value, dict) and isinstance(value.get('applied'), bool) and isinstance(value.get('said'), str):
        return value
    return None


def hdd_service_said(marker, run=subprocess.run):
    """The HDD policy service's own last line with ``marker`` in its log, after the marker
    ('' if there is none): why it failed, or what it set."""
    try:
        shown = run(
            ['journalctl', '-u', HDD_UNIT, '-n', '20', '-o', 'cat', '--no-pager'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        shown = ''
    lines = [line.strip() for line in shown.splitlines() if marker in line]
    return lines[-1].split(marker, 1)[-1].lstrip(' :').rstrip('.') if lines else ''
