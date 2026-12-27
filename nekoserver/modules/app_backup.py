"""Install Rust snapshots of media application state on the separate HDD."""

from translatable import counted, filled
from pathlib import Path
import subprocess

import native_runtime
from neko_common import (
    RESUME_TIMEOUT,
    media_services,
    nextcloud_enabled,
    atomic_json,
    host_timezone,
    nightly_timer,
    refresh_settings,
    safe_path,
    verify_storage,
    check_units,
    write_units,
    job_times,
    SYSTEMD_UNITS,
)

DEPENDENCIES = ['media', 'recovery']
DESCRIPTION = 'Back up the settings of your apps and Nextcloud every night'


# The one case an app backup is removed before a new one has succeeded (runtime,
# backup::make_room), in the words every place that states the rule uses (backup_plan.rule).
ROOM_EXCEPTION = (
    'when the media drive is too full for the next backup, the oldest ones are deleted first to make room '
    '(never the newest, and none when that would not make enough room)'
)


KEEP_ALL = 'Every backup stays: none is deleted to keep to a number.'
KEEP_NEWEST = {
    'one': 'NekoServer keeps the newest backup and deletes the older ones after each backup that succeeds.',
    'other': 'NekoServer keeps the newest {count} backups and deletes older ones after each backup that succeeds.',
}


def retention(keep):
    """What happens to older snapshots, as setup says it."""
    kept = KEEP_ALL if keep == 0 else counted(keep, KEEP_NEWEST)
    return filled('{kept} One exception: {exception}.', kept=kept, exception=ROOM_EXCEPTION)


# How many nightly backups are kept: 3 on a new server, a whole number from 1 to
# 7. One count for the app backups ("app_backup") and one for the settings backups
# ("host_backup"); nothing else is counted by them.
KEEP = 'keep_snapshots'
KEEP_DEFAULT, KEEP_LEAST, KEEP_MOST = 3, 1, 7
# Beside a count from an older release that is outside 1 to 7 (up to 3650 was allowed,
# and 0 kept every backup): setup notes that it is the earlier setting (installer.py,
# review_backup_counts). It goes on working exactly as it did, and nothing is removed for
# the new limit, until the person changes it.
KEEP_EARLIER = 'keep_snapshots_earlier'
EARLIER_MOST = 3650
APP_BACKUPS = 'nightly app backups'


def kept_count(config, group, what):
    """(how many `what` the settings keep under `group`, whether that is an earlier
    setting outside 1 to 7, kept as it was). Anything else is refused in plain words."""
    options = config.get(group, {})
    if not isinstance(options, dict):
        raise RuntimeError(
            f'"{group}" in my-config.json must be a group of settings, {{...}}. Setup stops until it is fixed.'
        )
    keep = options.get(KEEP, KEEP_DEFAULT)
    if type(keep) is int and KEEP_LEAST <= keep <= KEEP_MOST:
        return keep, False
    if options.get(KEEP_EARLIER) is True and type(keep) is int and 0 <= keep <= EARLIER_MOST:
        return keep, True
    raise RuntimeError(
        f'"{KEEP}" under "{group}" in my-config.json is {keep!r}, but NekoServer keeps from {KEEP_LEAST} to {KEEP_MOST} '
        f'{what}. Write a whole number from {KEEP_LEAST} to {KEEP_MOST} there (a new server keeps {KEEP_DEFAULT}). Setup stops '
        'until it is fixed.'
    )


def runtime_count(config, group, what):
    """The count as the scheduled job is given it: with "earlier" when it is an earlier
    setting outside 1 to 7, which the job then keeps to as before (0: every backup)."""
    keep, earlier = kept_count(config, group, what)
    return {KEEP: keep, **({'earlier': True} if earlier else {})}


def keep_snapshots(config):
    """Nightly app snapshots to keep on the HDD: 1 to 7 (an earlier setting: see KEEP_EARLIER)."""
    return kept_count(config, 'app_backup', APP_BACKUPS)[0]


def guard_config(config):
    """The private settings the nightly app backup runs with. The acceptance check
    compares the installed file against this same function, so the two cannot drift."""
    options = native_runtime.storage_config(config)
    options['media'] = {'services': media_services(config)}
    # Nextcloud's database, settings and program files are backed up each night too.
    options['nextcloud'] = nextcloud_enabled(config)
    options['app_backup'] = runtime_count(config, 'app_backup', APP_BACKUPS)
    return options


GUARD = Path('/etc/nekoserver-backups/applications.json')


def refresh(config, log, target=None):
    """After every setup run: the installed nightly backup covers the apps selected now
    (an app added with  --module media  is backed up from the next night on)."""
    try:
        wanted = guard_config(config)
    except (KeyError, RuntimeError) as exc:
        log(f'Nightly app backup: what it saves was not brought up to date. {exc}')
        return False
    return refresh_settings(target or GUARD, wanted, log, 'Nightly app backup')


def definitions(config, binary, guard):
    data, media = config['data_mount'], config['media_mount']
    time = job_times(config)['app']  # the daily time setup asked for (backup_times)
    keep_snapshots(config)
    resume = f'{binary} app-resume --config {guard}'
    # A night missed while the PC was off is caught up at boot, when the resume service
    # runs too and holds the same job lock: the backup waits for it instead of failing.
    return {
        'nekoserver-app-backup.service': (
            '[Unit]\nDescription=NekoServer media application snapshot\n'
            f'RequiresMountsFor={data} {media}\nAfter=docker.service nekoserver-app-resume.service nekoserver-maintenance-resume.service\n'
            '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=6h\n'
            f'ExecStart={binary} app-snapshot --config {guard}\n'
            f'ExecStopPost={resume}\nTimeoutStopSec={RESUME_TIMEOUT}\n'
        ),
        'nekoserver-app-backup.timer': nightly_timer(
            'NekoServer nightly media application snapshot', time, host_timezone(config), persistent=True
        ),
        'nekoserver-app-resume.service': (
            '[Unit]\nDescription=NekoServer restart applications after interrupted snapshot\n'
            f'RequiresMountsFor={data}\nAfter=docker.service\nRequires=docker.service\n'
            f'[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec={RESUME_TIMEOUT}\n'
            f'ExecStart={resume}\n[Install]\nWantedBy=multi-user.target\n'
        ),
    }


# The nightly app backups kept from before the apps drive was replaced, a whole sentence per count.
KEPT_FROM_BEFORE = {
    'one': (
        'Nightly app backup: {count} backup of the app settings from before the apps drive was replaced is kept on '
        'the media drive, beside the new ones, until you restore from it or say it may go. To bring your settings '
        'back: sudo bash install.sh --recover, then "App settings, from a nightly backup".'
    ),
    'other': (
        'Nightly app backup: {count} backups of the app settings from before the apps drive was replaced are kept '
        'on the media drive, beside the new ones, until you restore from them or say they may go. To bring your '
        'settings back: sudo bash install.sh --recover, then "App settings, from a nightly backup".'
    ),
}


def run(context):
    if not context.apply:
        context.log('This run only looked: the nightly app backup was not changed.')
        return
    config = context.config
    if not media_services(config) and not nextcloud_enabled(config):
        # None of its apps on this server (the media apps, and Nextcloud): its
        # schedule is retired (the snapshots already on the HDD stay). The restart-after-an-
        # interrupted-snapshot service stays: with nothing interrupted it does nothing.
        from modules._schedules import retire

        retire([SYSTEMD_UNITS / f'nekoserver-app-backup.{suffix}' for suffix in ('timer', 'service')], subprocess.run)
        context.log(
            'Nightly app backup: off, because neither the media apps nor Nextcloud is set up. Backups already made stay.'
        )
        return
    # Validate calendar and native payload before touching installed files.
    definitions(config, '/placeholder/runtime', '/placeholder/config')
    verify_storage(config)
    binary = native_runtime.deploy_on_ssd(config)
    guard = safe_path(GUARD)
    options = guard_config(config)
    units = definitions(config, binary, guard)
    check_units(units, 'application backup')
    # Written only when it changes: the weekly USB copy reads its change time as when the
    # apps last changed (usb_app_settings::stale).
    if not guard.is_file():
        atomic_json(guard, options)
    refresh_settings(guard, options, context.log, 'Nightly app backup')
    write_units(units)
    for command in (
        ['systemctl', 'daemon-reload'],
        # For the next start: modules/recovery.py finishes a cut-off one.
        ['systemctl', 'enable', 'nekoserver-app-resume.service'],
        ['systemctl', 'enable', '--now', 'nekoserver-app-backup.timer'],
    ):
        subprocess.run(command, check=True, capture_output=True, timeout=1200)
    context.log(
        filled(
            'Nightly app backup: on, every night at {time}, to the media drive. It saves the settings and '
            'databases of your media apps and Nextcloud, and each app stops for a short time while it is copied. {kept}',
            time=job_times(config)['app'],
            kept=retention(keep_snapshots(config)),
        )
    )
    # After a new apps drive the nightly backups start again with fresh, empty apps; the
    # ones from before stay (the runtime never removes them for the new ones): said here,
    # with the way to bring the settings back, so nobody waits for them to come by themselves.
    import backup_origin

    before = backup_origin.nights_from_before(config, Path(config['media_mount']) / 'backups/media-applications')
    if before:
        context.log(counted(before, KEPT_FROM_BEFORE))
