"""Install the native monthly backup/rehearsal/update/rollback transaction."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import host
import native_runtime
import release_channel
from translatable import counted, filled, technical
from neko_common import (
    SYSTEMD_UNITS,
    VERSION,
    atomic_json,
    refresh_settings,
    safe_path,
    verify_storage,
    host_timezone,
    check_units,
    write_units,
    job_times,
)
from neko_common import MAINTENANCE_JOURNAL, NEEDS_ROOT, RECOVERY, SHARED, maintenance_running, whole_number

# No photo_backup: the monthly snapshot stays on the HDD, so a missing
# or unconfigured USB drive must not block monthly updates.
DEPENDENCIES = ['docker', 'recovery', 'photos', 'nextcloud']
DESCRIPTION = (
    'Daily check for app updates, weekly protected updates (each app on its own, after a snapshot of it), '
    'and a monthly check of every backup copy with a restore test'
)
RESUME_SERVICE = RECOVERY['maintenance'][1]
RETRY_SERVICE = 'nekoserver-maintenance-retry.service'
RETRY_TIMER = 'nekoserver-maintenance-retry.timer'
UPDATES_TIMER = 'nekoserver-updates.timer'
CHECK_TIMER = 'nekoserver-update-check.timer'
UPDATE_CHECK = 'nekoserver-update-check.service'
SYSTEM_TIMER = 'nekoserver-system-check.timer'
# What takes the space on each drive, measured once a week (runtime space_measure.rs).
MEASURE_SERVICE = 'nekoserver-space-measure.service'
MEASURE_TIMER = 'nekoserver-space-measure.timer'
# Tried at these times, when the night's tasks have usually ended and the day's have not begun.
MEASURE_TIMES = ('05:30', '06:00', '06:30')
UPGRADE_RESUME = 'nekoserver-upgrade-resume.service'
# Streaming in Jellyfin: what the plugin writes into its two libraries' folders is brought
# into Jellyfin (streaming_sync.rs), started by the folders changing.
STREAMING_WATCH = 'nekoserver-streaming-sync.path'
# The same check every 10 minutes: a folder watch is not recursive, so a new episode in a
# season folder that is there already is not seen by it.
STREAMING_TIMER = 'nekoserver-streaming-sync.timer'
STREAMING_STARTERS = (STREAMING_WATCH, STREAMING_TIMER)
STREAMING_SYNC = 'nekoserver-streaming-sync.service'
UPGRADE_JOURNAL = str(RECOVERY['upgrade'][0])
DAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


# A maintenance switch that is not true or false.
MUST_BE_BOOLEAN = '"{key}" under "maintenance" in my-config.json must be true or false. Setup stops until it is fixed.'


def options(config):
    opts = config.get('maintenance', {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"maintenance" in my-config.json must be a section in braces ({ ... }). Setup stops until it is fixed.'
        )
    # The monthly time setup asked for (backup_times), carried in "time" for the runtime,
    # which reads it from this step's settings file (maintenance.rs again_next_night).
    opts = {**opts, 'time': job_times(config)['monthly']}
    time = opts['time']
    zone = host_timezone(config)
    if not (Path('/usr/share/zoneinfo') / zone).is_file():
        raise RuntimeError(
            filled(
                'The time zone for the monthly check, {zone}, is not one this server knows (it must be a name from '
                '/usr/share/zoneinfo, such as Europe/London). Set "timezone" in my-config.json to such a name, or to '
                '"auto" for this server\'s own time zone. Setup stops until it is fixed.',
                zone=technical(str(zone)),
            )
        )
    for key, default, low, high in (
        ('minimum_free_gb', 20, 2, 100000),
        ('health_wait_seconds', 300, 30, 1800),
        ('night_end_hour', 6, 1, 7),
        ('keep_snapshots', 3, 0, 120),
        # How many days a new app version waits before the weekly update installs it.
        ('settle_days', 7, 1, 30),
    ):
        whole_number(opts, 'maintenance', key, default, low, high)
    # Major versions are installed only when you approve them (see MONTHLY-MAINTENANCE.md).
    for key, pattern in (('immich_major_update', r'(v\d+(\.\d+\.\d+)?)?'), ('nextcloud_major_update', r'(\d{1,3})?')):
        value = opts.get(key, '')
        if not isinstance(value, str) or not re.fullmatch(pattern, value.strip()):
            raise RuntimeError(
                filled(
                    '"{key}" under "maintenance" in my-config.json is not a version: leave it empty, or use the '
                    'version the dashboard shows. Setup stops until it is fixed.',
                    key=technical(key),
                )
            )
    if opts.get('nekoserver_channel', 'stable') not in ('beta', 'stable'):
        raise RuntimeError(
            '"nekoserver_channel" under "maintenance" in my-config.json must be "beta" or "stable". Setup stops until '
            'it is fixed.'
        )
    if not isinstance(opts.get('nekoserver_auto_upgrade', True), bool):
        raise RuntimeError(filled(MUST_BE_BOOLEAN, key=technical('nekoserver_auto_upgrade')))
    # The system's own updates (runtime system_update.rs): security updates on the weekly
    # update night, the rest on the monthly night. On unless set to false.
    for key in ('security_updates', 'system_updates_monthly'):
        if not isinstance(opts.get(key, True), bool):
            raise RuntimeError(filled(MUST_BE_BOOLEAN, key=technical(key)))
    if opts.get('update_day', 'Wed') not in DAYS:
        raise RuntimeError(
            '"update_day" under "maintenance" in my-config.json must be Mon, Tue, Wed, Thu, Fri, Sat or Sun. Setup '
            'stops until it is fixed.'
        )
    if int(time[:2]) >= opts.get('night_end_hour', 6):
        raise RuntimeError(
            filled(
                'The monthly check must start at night, before {end} ("night_end_hour" under "maintenance" in '
                'my-config.json), and it is set to {time}. Choose an earlier monthly backup time, then run setup '
                'again.',
                end=f'{opts.get("night_end_hour", 6):02d}:00',
                time=time,
            )
        )
    return opts


def guard_settings(config):
    """What the monthly update's own settings file holds: the settings with the monthly
    time resolved (options) and the folders setup decided (`paths`): the update reads them
    and never works them out again."""
    return {**config, 'maintenance': options(config), 'paths': native_runtime.saved_paths(config)}


# A one-off job that may take as long as it needs (finishing or undoing a run).
ONESHOT = '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
# A one-off job that is stopped when it takes more than half an hour.
ONESHOT_HALF_HOUR = '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=30min\n'


def night_job(description, shared, zone, limit, start, finish):
    """A job that stops apps and runs in the household's time zone: the monthly check, the
    update night, Update now. Its stop step (`finish`) finishes or undoes a run cut off,
    and is never cut off itself (that would leave the apps stopped)."""
    return (
        f'[Unit]\nDescription={description}\n'
        + shared
        + f'[Service]\nType=oneshot\nUMask=0077\nEnvironment=TZ={zone}\nTimeoutStartSec={limit}\nTimeoutStopSec=infinity\n'
        + f'ExecStart={start}\nExecStopPost={finish}\n'
    )


def definitions(config, binary, guard):
    opts = options(config)
    start = opts.get('time', '02:30')
    zone = host_timezone(config)
    command = f'{binary} maintenance-resume --config {guard}'
    # This release's files on the SSD (modules/recovery.py keeps them there).
    bundle = Path(config['data_mount']) / 'installer/releases' / ('v' + VERSION)
    shared = f'RequiresMountsFor={config["data_mount"]} {config["media_mount"]}\nAfter=docker.service\nRequires=docker.service\n'
    # The jobs that install want Docker, never require it: setup and Docker's own package
    # stop or restart docker.service, and with it required systemd would stop the job
    # half-way through the install. The same goes for a USB drive that drops out for a
    # moment: an upgrade (its way back, too) requires only the app SSD, where its files
    # are; the system's updates require no drive at all (a USB apps SSD that resets while
    # every app restarts must never stop apt or dnf mid-install). That job checks the
    # drives as it starts, and a drive lost later costs only its report.
    wants_docker = 'After=docker.service\nWants=docker.service\n'
    installing = f'RequiresMountsFor={config["data_mount"]}\n' + wants_docker
    # A rollback is never cut off part-way (that would leave the apps stopped): it may
    # take as long as it needs. Each step inside it has its own time limit.
    return {
        'nekoserver-maintenance.service': night_job(
            'NekoServer monthly check of every backup copy, snapshot and restore test',
            shared,
            zone,
            '18h',
            f'{binary} maintenance --config {guard}',
            command,
        ),
        # No daytime catch-up after a powered-off night. Native worker also checks the window.
        'nekoserver-maintenance.timer': '[Unit]\nDescription=NekoServer monthly night maintenance\n[Timer]\n'
        + f'OnCalendar=*-*-01 {start}:00 {zone}\nPersistent=false\nRandomizedDelaySec=0\n[Install]\nWantedBy=timers.target\n',
        'nekoserver-maintenance-resume.service': '[Unit]\nDescription=NekoServer recover interrupted monthly maintenance\n'
        + shared
        + ONESHOT
        + f'ExecStart={command}\n[Install]\nWantedBy=multi-user.target\n',
        # An update whose finishing failed (Immich not ready in time, say) keeps its journal,
        # and the nightly app backups wait for it: tried again every hour, not only at the
        # next restart. It runs only while a journal is there, and never waits for the lock
        # (NEKOSERVER_MAINTENANCE_RETRY): with another job at work it tries again next hour.
        RETRY_SERVICE: '[Unit]\nDescription=NekoServer retry an unfinished monthly update\n'
        + shared
        + f'ConditionPathExists={MAINTENANCE_JOURNAL}\n'
        '[Service]\nType=oneshot\nUMask=0077\nEnvironment=NEKOSERVER_MAINTENANCE_RETRY=1\nTimeoutStartSec=infinity\n'
        + f'ExecStart={command}\n',
        RETRY_TIMER: '[Unit]\nDescription=NekoServer hourly retry of an unfinished monthly update\n[Timer]\n'
        f'OnCalendar=*-*-* *:17:00 {zone}\nPersistent=false\n[Install]\nWantedBy=timers.target\n',
        # The weekly protected app updates: each app with a version that has settled is
        # updated on its own, after a snapshot of it, on the update night at the monthly
        # time (never on the 1st: that night is the monthly check's). The same journal and
        # resume service as the monthly run finish or undo one that was cut off.
        'nekoserver-updates.service': night_job(
            'NekoServer weekly protected app updates',
            shared,
            zone,
            '18h',
            f'{binary} update-apps --config {guard}',
            command,
        ),
        # "Update now" on the dashboard (the control service starts it, for one app):
        # the same steps, at any time of day; it goes on if the page is closed.
        'nekoserver-update-now@.service': night_job(
            'NekoServer update %i now', shared, zone, '6h', f'{binary} update-apps --config {guard} --app %i', command
        ),
        # "Upgrade NekoServer" on the dashboard: this release's upgrade.py, kept on the SSD
        # with the settings it runs with. Never stopped part-way by a time limit: it
        # ends by itself, either upgraded or put back on this release. The dashboard
        # starts it only with every drive there (control.rs start_upgrade).
        'nekoserver-upgrade@.service': '[Unit]\nDescription=NekoServer upgrade to %i\n'
        + installing
        + ONESHOT
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/upgrade.py run --tag %i --config {bundle}/config.json\n',
        # The system's own updates (%i: security, on the weekly update night; all, on the
        # monthly night), started by those nights once their own work went well. Never
        # a question from the package tools; never cut off part-way by a time limit
        # shorter than an update needs. The system's usual file mode (UMask 0022): the
        # stricter one of NekoServer's own jobs would leave installed files unreadable.
        'nekoserver-system-update@.service': '[Unit]\nDescription=NekoServer install the system updates (%i)\n'
        + wants_docker
        + f'[Service]\nType=oneshot\nUMask=0022\nEnvironment=TZ={zone}\nEnvironment=DEBIAN_FRONTEND=noninteractive\n'
        # zypper waits up to 10 minutes for another zypper or PackageKit to finish.
        + 'Environment=ZYPP_LOCK_TIMEOUT=600\n'
        + 'TimeoutStartSec=7h\n'
        + f'ExecStart={binary} system-update --kind %i --config {guard}\n',
        # "Add them" or "No thanks" on the dashboard (%i: yes or no), for the recommended
        # download sources an update found Prowlarr lacking (media-connect.py).
        'nekoserver-recommended-sources@.service': '[Unit]\nDescription=NekoServer answer %i to the new recommended download sources\n'
        + shared
        + ONESHOT_HALF_HOUR
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/media-connect.py --config {bundle}/config.json'
        + ' --indexers --no-picker --apply --answer-recommended %i\n',
        # The TMDB key pasted on the dashboard (control.rs keeps it in its own folder in the
        # SSD's secrets, shared.json "streaming_key"), given to streaming in Jellyfin;
        # p2p_stream.py removes it once it is given (or refused by TMDB).
        'nekoserver-streaming-key.service': '[Unit]\nDescription=NekoServer give streaming in Jellyfin its TMDB key\n'
        + shared
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=15min\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/p2p_stream.py set-key --config {bundle}/config.json\n',
        # The download VPN switched on or off, or given a new file, on the dashboard
        # (control.rs keeps the file and the switch in the SSD's secrets): qBittorrent
        # and Prowlarr set up for it (download_vpn.py). It may wait for a backup that holds
        # the shared lock, and set up again a change made meanwhile, so it has longer.
        SHARED['download_vpn']['service']: '[Unit]\nDescription=NekoServer set up downloads through a VPN\n'
        + shared
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=90min\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/download_vpn.py apply --config {bundle}/config.json\n',
        # After a restart that cut an upgrade off: put the server back on the release it
        # had (only while the upgrade's record is there). At boot it waits for the media
        # drive, as the setup it runs needs it; cut off by a drive that drops out, it runs
        # again when the drive is back (drive_return.rs), as its record is still there.
        UPGRADE_RESUME: '[Unit]\nDescription=NekoServer finish an interrupted upgrade\n'
        + f'RequiresMountsFor={config["media_mount"]}\n'
        + installing
        # The cut-off backups are finished first: they wait for the lock this job holds, and
        # the older release's setup it runs waits for them.
        + f'After=nekoserver-app-resume.service nekoserver-host-resume.service\nConditionPathExists={UPGRADE_JOURNAL}\n'
        + ONESHOT
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/upgrade.py resume --config {bundle}/config.json\n'
        + '[Install]\nWantedBy=multi-user.target\n',
        UPDATES_TIMER: '[Unit]\nDescription=NekoServer weekly app update night\n[Timer]\n'
        + f'OnCalendar={opts.get("update_day", "Wed")} *-*-02..31 {start}:00 {zone}\nPersistent=false\nRandomizedDelaySec=0\n'
        '[Install]\nWantedBy=timers.target\n',
        # The daily look for new versions, while the apps run: it downloads them and notes
        # the day each was first seen; it stops and changes nothing.
        UPDATE_CHECK: '[Unit]\nDescription=NekoServer daily check for app updates\n'
        + shared
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=4h\n'
        + f'ExecStart={binary} update-check --config {guard}\n',
        # The System tab's daily look at the Linux updates waiting and whether a restart
        # is needed: it refreshes the package lists only, and never installs a package.
        # The system's usual file mode (UMask 0022), so the lists it refreshes stay
        # readable to the package tools run by a person; its own answer is written private.
        # It needs only the SSD it writes to: it looks also when Docker cannot start after
        # the night's updates or the media drive is away, when the System tab is read most.
        # It waits for the network, as the look a start catches up on runs at once.
        'nekoserver-system-check.service': '[Unit]\nDescription=NekoServer daily look at the system updates waiting\n'
        + f'RequiresMountsFor={config["data_mount"]}\n'
        + 'After=network-online.target\nWants=network-online.target\n'
        + ONESHOT_HALF_HOUR.replace('UMask=0077', 'UMask=0022')
        # zypper waits up to 5 minutes for PackageKit or YaST, within the 10 minutes each of
        # its queries may take (system_check.rs QUERY_TIMEOUT).
        + 'Environment=ZYPP_LOCK_TIMEOUT=300\n'
        + f'ExecStart={binary} system-check --config {guard}\n',
        # It reads only, gives way to every other task within seconds, and runs when the drives
        # have nothing else to do. It measures once a week: at its other starts it ends at once.
        MEASURE_SERVICE: '[Unit]\nDescription=NekoServer weekly look at what takes the space\n'
        + shared
        + '[Service]\nType=oneshot\nUMask=0077\nNice=19\nIOSchedulingClass=idle\nTimeoutStartSec=4h\n'
        + f'ExecStart={binary} space-measure --config {guard}\n',
        MEASURE_TIMER: '[Unit]\nDescription=NekoServer weekly look at what takes the space\n[Timer]\n'
        + ''.join(f'OnCalendar=*-*-* {time}:00 {zone}\n' for time in MEASURE_TIMES)
        + 'Persistent=false\n[Install]\nWantedBy=timers.target\n',
        # Also once after each start, so a restart that finished the night's system updates
        # is not followed by a day of listing them as waiting.
        SYSTEM_TIMER: '[Unit]\nDescription=NekoServer daily look at the system updates waiting\n[Timer]\n'
        f'OnCalendar=*-*-* 13:51:00 {zone}\nOnBootSec=10min\nPersistent=true\n[Install]\nWantedBy=timers.target\n',
        CHECK_TIMER: '[Unit]\nDescription=NekoServer daily check for app updates\n[Timer]\n'
        f'OnCalendar=*-*-* 13:41:00 {zone}\nPersistent=true\n[Install]\nWantedBy=timers.target\n',
        **(streaming_units(config, binary, guard) if streaming_on(config) else {}),
    }


def streaming_on(config):
    """Streaming in Jellyfin is set up (p2p_stream.wanted)."""
    import p2p_stream

    return p2p_stream.wanted(config)


def streaming_units(config, binary, guard):
    """A search in Jellyfin makes P2P Stream write what it found into its two folders, and
    the plugin's own quick scan does not always bring it into Jellyfin. Each new entry in
    either folder starts the runtime's check, which asks Jellyfin to scan that library when
    something is missing (streaming_sync.rs). The watch sees the two folders only, not the
    seasons inside a show (systemd's folder watches are not recursive), so a timer runs the
    same check every 10 minutes too; it looks only at the title and season folders that
    changed since its last check, so it costs next to nothing when nothing did."""
    import p2p_stream

    catalog = Path(config['data_mount']).joinpath(*p2p_stream.CATALOG_ON_SSD)
    watched = ''.join(f'PathChanged={catalog / folder}\n' for folder, _, _ in p2p_stream.LIBRARIES)
    return {
        STREAMING_WATCH: '[Unit]\nDescription=NekoServer watch for films and shows found in Jellyfin\'s search\n'
        + f'[Path]\n{watched}Unit={STREAMING_SYNC}\n[Install]\nWantedBy=paths.target\n',
        STREAMING_TIMER: '[Unit]\nDescription=NekoServer look for new episodes found in Jellyfin\'s search\n'
        + f'[Timer]\nOnBootSec=5min\nOnUnitActiveSec=10min\nAccuracySec=1min\nUnit={STREAMING_SYNC}\n'
        + '[Install]\nWantedBy=timers.target\n',
        STREAMING_SYNC: '[Unit]\nDescription=NekoServer bring films and shows found in Jellyfin\'s search into its libraries\n'
        + f'RequiresMountsFor={config["data_mount"]}\nAfter=docker.service\n'
        + '[Service]\nType=oneshot\nUMask=0077\nNice=10\nTimeoutStartSec=10min\n'
        + f'ExecStart={binary} jellyfin-streaming-sync --config {guard}\n',
    }


def streaming_watch(config, run=subprocess.run):
    """The folder watch and its timer on while streaming in Jellyfin is set up; switched
    off (and their files removed) when it no longer is."""
    if streaming_on(config):
        for unit in STREAMING_STARTERS:
            run(['systemctl', 'enable', '--now', unit], check=True, capture_output=True, timeout=120)
        return
    there = [unit for unit in STREAMING_STARTERS if safe_path(SYSTEMD_UNITS / unit).exists()]
    if not there:
        return
    for unit in there:
        run(['systemctl', 'disable', '--now', unit], check=False, capture_output=True, timeout=120)
    for name in (*STREAMING_STARTERS, STREAMING_SYNC):
        safe_path(SYSTEMD_UNITS / name).unlink(missing_ok=True)
    run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=120)


GUARD = Path('/etc/nekoserver-backups/maintenance.json')


def refresh(config, log, target=None):
    """After every setup run: the installed monthly update works on the apps set up now
    (an app added later is backed up and updated too; one switched off is left alone)."""
    try:
        options(config)
    except RuntimeError as exc:
        log(f'App updates and the monthly check: not brought up to date, so they go on as before. {exc}')
        return False
    return refresh_settings(target or GUARD, guard_settings(config), log, 'App updates and the monthly check')


def run(ctx):
    options(ctx.config)
    if not ctx.apply:
        ctx.log(
            filled(
                'This run only looked: app updates and the monthly check were not changed. The monthly check is planned for '
                '{time}.',
                time=options(ctx.config).get('time', '02:30'),
            )
        )
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    config = ctx.config
    verify_storage(config)
    binary = native_runtime.deploy_on_ssd(config)
    guard = safe_path(GUARD)
    # Installed native worker has no dependency on the original working directory.
    units = definitions(config, binary, guard)
    check_units(units, 'maintenance')
    backup_key(ctx)
    release_channel.carry_over(config, ctx.log)
    atomic_json(guard, guard_settings(config))
    write_units(units)
    restart_check(ctx.log)
    for args in (
        ['systemctl', 'daemon-reload'],
        ['systemctl', 'enable', '--now', '--no-block', RESUME_SERVICE],
        ['systemctl', 'enable', '--now', 'nekoserver-maintenance.timer'],
        ['systemctl', 'enable', '--now', RETRY_TIMER],
        ['systemctl', 'enable', '--now', UPDATES_TIMER],
        ['systemctl', 'enable', '--now', CHECK_TIMER],
        ['systemctl', 'enable', '--now', SYSTEM_TIMER],
        ['systemctl', 'enable', '--now', MEASURE_TIMER],
        ['systemctl', 'enable', UPGRADE_RESUME],
    ):
        subprocess.run(args, check=True, capture_output=True, timeout=1200)
    streaming_watch(config)
    opts = options(ctx.config)
    ctx.log(
        filled(
            '{updates} {monthly}',
            updates=counted(opts.get('settle_days', 7), APP_UPDATES_ON, day=opts.get('update_day', 'Wed')),
            monthly=counted(opts.get('keep_snapshots', 3), MONTHLY_KEEPS)
            if opts.get('keep_snapshots', 3)
            else MONTHLY_KEEPS_ALL,
        )
    )


# What the step says once app updates are on, by the days a new version waits.
APP_UPDATES_ON = {
    'one': (
        'App updates are on. NekoServer looks for new versions every day. On {day} nights it updates each app whose new '
        'version has been out for {count} day, one app at a time, after a snapshot of it.'
    ),
    'other': (
        'App updates are on. NekoServer looks for new versions every day. On {day} nights it updates each app whose new '
        'version has been out for {count} days, one app at a time, after a snapshot of it.'
    ),
}
# The monthly check, by the number of complete monthly snapshots kept (0: all of them).
MONTHLY_KEEPS = {
    'one': (
        'On the 1st, NekoServer checks every backup, takes a snapshot of every app and tests bringing files back. It '
        'keeps the newest complete monthly snapshot.'
    ),
    'other': (
        'On the 1st, NekoServer checks every backup, takes a snapshot of every app and tests bringing files back. It '
        'keeps the newest {count} complete monthly snapshots.'
    ),
}
MONTHLY_KEEPS_ALL = (
    'On the 1st, NekoServer checks every backup, takes a snapshot of every app and tests bringing files back. It '
    'keeps all complete monthly snapshots.'
)


def restart_check(log, family=None):
    """On Fedora and RHEL, the package with dnf needs-restarting, which the System tab asks
    whether the computer needs a restart (runtime system_check.rs). Without it the tab
    compares the installed kernels with the running one, so a failed install is only said."""
    try:
        family = family or host.current()
        if family.name in ('fedora', 'rhel'):
            family.install(['needs-restarting'])
    except RuntimeError as exc:
        log(
            'Linux updates: setup could not install the program that tells whether an update needs a restart (dnf '
            f'needs-restarting), so NekoServer looks only at the version of Linux itself for that. {exc}'
        )


NO_BACKUP_KEY = (
    'There is no backup password yet, so the monthly snapshots store the password files of your apps without encryption. Only '
    'the administrator (root) can read them there. To encrypt them, run  sudo python3 backup_secrets.py --setup  in the '
    'NekoServer folder.'
)


def backup_key(ctx):
    """The backup key, made once with the backup password (backup_secrets.setup)."""
    import account_store
    import backup_secrets

    # Chosen on the accounts page before the approval, and still here when the first step
    # could not make the key with it (account_store.make_backup_key). Only in memory, never in
    # a file or log.
    chosen = account_store.AHEAD.pop('backup', None)
    if backup_secrets.configured():
        # Kept from before (also after new drives): which backup password is in force.
        if not account_store.AHEAD.get('backup_key_made'):
            ctx.log(backup_secrets.kept_key())
    elif chosen or sys.stdin.isatty():
        # No key chosen (three mismatches, or Ctrl+D): the monthly update is still
        # installed; its snapshots keep the password files unencrypted until a key exists.
        try:
            backup_secrets.setup(out=ctx.log, chosen=chosen)
        except (RuntimeError, EOFError) as exc:
            ctx.log(filled('{no_key} {why}', no_key=NO_BACKUP_KEY, why=str(exc)).strip())
    else:
        ctx.log(NO_BACKUP_KEY)


FINISHING = (RESUME_SERVICE, RETRY_SERVICE, RETRY_TIMER)


def finish_update(log=print, run=subprocess.run, guard=None, journal=None, deploy=None, running=None):
    """`sudo bash install.sh --finish-update`: an unfinished monthly update (its journal is
    there) finished by THIS release. Setup refuses to run while one is unfinished, so a
    fix to the way back in a newer release could otherwise never reach a server whose
    older release keeps failing to finish it. Only this release's runtime is put in place
    and the services that finish the update are pointed at it; nothing else is set up,
    changed or updated. Returns True when the update was finished (or there was none)."""
    journal = Path(journal or MAINTENANCE_JOURNAL)
    if not journal.exists():
        log('No app update is waiting to be finished. Run  sudo bash install.sh  as usual.')
        return True
    if (running or maintenance_running)():
        raise RuntimeError(
            'The app update is running now, or is being finished, so there is nothing to do. Let it finish. To see how far it '
            'is, run  sudo systemctl status nekoserver-maintenance-resume.service .'
        )
    guard = safe_path(Path(guard or GUARD))
    config = json.loads(guard.read_text())
    options(config)
    verify_storage(config)
    binary = (deploy or native_runtime.deploy)(
        Path(__file__).resolve().parents[1], config, Path(config['data_mount']) / 'installer/runtime' / ('v' + VERSION)
    )
    units = {name: text for name, text in definitions(config, binary, guard).items() if name in FINISHING}
    check_units(units, 'maintenance')
    write_units(units)
    for args in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', RETRY_TIMER]):
        run(args, check=True, capture_output=True, timeout=120)
    log(
        f'NekoServer {VERSION} finishes the app update that stopped half way. If it has to undo the update, this can take a '
        'while...'
    )
    # Run as its service, so a closed terminal or Ctrl+C never stops a way back half-way.
    done = run(['systemctl', 'start', RESUME_SERVICE], check=False).returncode == 0 and not journal.exists()
    if not done:
        raise RuntimeError(
            'NekoServer could not finish the app update, so some apps may still be stopped. It tries again every hour. To see '
            'what happened, run  sudo journalctl -u nekoserver-maintenance-resume.service .'
        )
    log('The app update is finished. Now run  sudo bash install.sh  as usual.')
    return True
