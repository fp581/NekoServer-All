"""Install the nightly photo and database copy, retiring old frequent archive timers."""

import native_runtime
import subprocess
from neko_common import (
    DATABASE_KEEP_DEFAULT,
    PHOTO_SCHEDULE_DEFAULT,
    RESUME_TIMEOUT,
    SYSTEMD_UNITS,
    WEEKDAYS,
    not_ours,
)
from pathlib import Path
from neko_common import safe_path, relative_path, atomic_write, host_timezone, forget_last_run, immich_wanted, job_times

DEPENDENCIES = ['photos']
DESCRIPTION = 'Copy your photos and the Immich database to the media drive every night'


def command_line(binary, guard, data, media, age, archive, keep):
    """The runtime command the timer runs (tests check it against the real program)."""
    return f'{binary} preservation --config {guard} --data {data} --media {media} --min-age {age} --archive-dir {archive} --db-keep {keep}'


# The nightly run pauses Immich for its last photos and the database copy (backup.rs
# paused_backup). Its resume starts Immich again: when the run ends in any way
# (ExecStopPost), and at boot after a power cut.
RESUME = 'nekoserver-immich-resume'


def resume_command(binary, guard, command='immich-resume'):
    return f'{binary} {command} --config {guard}'


def resume_unit(binary, guard, data, name=RESUME, command='immich-resume'):
    """Immich lives on the SSD only, so its resume needs only that drive (not the HDD):
    a HDD that dropped out mid-run must not keep Immich stopped. The drive-return
    service runs it again once a missing drive is back. Nextcloud's resume after the
    weekly USB copy (`name`, `command`) is the same."""
    return (
        f'[Unit]\nDescription={name}\nRequiresMountsFor={data}\nAfter=docker.service\nRequires=docker.service\n'
        f'[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec={RESUME_TIMEOUT}\nExecStart={resume_command(binary, guard, command)}\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )


# The job that makes the Immich database copy (and pauses Immich for it).
DB_BACKUP = ' --db-backup'


DB_JOB = 'nekoserver-immich-db-backup'


def database_calendar(times, zone):
    """The OnCalendar lines of the Immich database copy, one copy a day: every night at the same
    time, but on the USB copy's day before it, as the USB copy takes the copy along (on the day
    before when the 90 minutes cross midnight)."""
    nightly, before_usb = times['photo_database'], times['photo_database_weekly']
    if nightly == before_usb:
        return f'OnCalendar=*-*-* {nightly}:00 {zone}\n'
    usb_day = times['photo_database_weekly_day']
    others = ','.join(day for day in WEEKDAYS if day != usb_day)
    return f'OnCalendar={others} *-*-* {nightly}:00 {zone}\nOnCalendar={usb_day} *-*-* {before_usb}:00 {zone}\n'


def calendars(cfg, schedule, interval):
    """The [Timer] lines of the photo jobs, from the times setup asked for (backup_times).
    The "weekly" schedule has one job a night for the photos and the database
    (database_calendar). The old one has the archive pass every `interval` minutes, and the
    database copy every night."""
    times = job_times(cfg)
    zone = host_timezone(cfg)
    if schedule == 'weekly':
        return {DB_JOB: database_calendar(times, zone) + 'Persistent=true\n'}
    return {
        'nekoserver-photo-preservation': f'OnBootSec=10min\nOnUnitInactiveSec={interval}min\n',
        DB_JOB: f'OnCalendar=*-*-* {times["photo_database"]}:00 {zone}\nPersistent=true\n',
    }


def service_text(name, cmd, data, media, binary, guard):
    """A job's unit. The one that makes the database copy pauses Immich: whenever it ends
    (finished, failed, stopped or cut off), its ExecStopPost starts Immich again. A run
    caught up at boot waits for Docker, which pausing Immich needs."""
    text = f'[Unit]\nDescription={name}\nRequiresMountsFor={data} {media}\nAfter=docker.service\nWants=docker.service\n[Service]\nType=oneshot\nExecStart={cmd}\n'
    if cmd.endswith(DB_BACKUP):
        text += f'ExecStopPost={resume_command(binary, guard)}\nTimeoutStopSec={RESUME_TIMEOUT}\n'
    return text


def install_resume(binary, guard, data):
    resume = SYSTEMD_UNITS / (RESUME + SERVICE)
    text = resume_unit(binary, guard, data)
    if resume.exists() and f'Description={RESUME}' not in resume.read_text():
        raise RuntimeError(not_ours(resume))
    safe_path(resume)
    atomic_write(resume, text, 0o644)


def require_mounts(*paths):
    for p in paths:
        if (
            p.is_symlink()
            or subprocess.run(
                ['findmnt', '-n', '--mountpoint', str(p)], stdout=subprocess.DEVNULL, check=False, timeout=30
            ).returncode
        ):
            raise RuntimeError(f'Missing mount: {p}')


# The schedules this step installs (legacy and weekly); the USB copy has its own.
TIMER = '.timer'
SERVICE = '.service'
UNITS = [
    name + suffix
    for name in ('nekoserver-photo-preservation', 'nekoserver-immich-db-backup')
    for suffix in (TIMER, SERVICE)
] + [RESUME + SERVICE]


def switch_off(ctx, units=None, run=subprocess.run):
    """No Immich, no photos to keep: no schedule. Ones an earlier setup installed are
    stopped and removed, so they don't keep running against a stopped Immich (the USB
    copy of Nextcloud files has a schedule of its own and stays)."""
    from modules._schedules import remove

    removed = remove([Path(units or SYSTEMD_UNITS) / name for name in UNITS], run, ctx.log)
    ctx.log(
        'Photo copy to the media drive: off now, because Immich is switched off. The copies made so far stay.'
        if removed
        else 'Photo copy to the media drive: off, because Immich is switched off.'
    )


def archive_timing(opts):
    """(how often the photo archive runs, in minutes, at least 15; how old a photo must be
    to be archived, in seconds, at least 60), as the photo settings say."""
    interval = opts.get('archive_interval_minutes', 360)
    age = opts.get('archive_min_age_seconds', 600)
    if not isinstance(interval, int) or interval < 15 or not isinstance(age, int) or age < 60:
        raise RuntimeError(
            '"archive_interval_minutes" (15 or more) and "archive_min_age_seconds" (60 or more) under "photos" in '
            'my-config.json must be whole numbers. Setup stops until they are fixed.'
        )
    return interval, age


def write_managed_unit(name, target, content):
    """One systemd unit of a photo job written; an existing one is replaced only when it
    is this job's own (its exact managed description)."""
    if target.exists() and target.read_text() != content:
        previous = target.read_text()
        # Require this unit's exact managed description before updating it.
        if f'Description={name}' not in previous:
            raise RuntimeError(not_ours(target))
    safe_path(target)
    forget_last_run(target)  # a timer created again must not run every missed night at once
    atomic_write(target, content, 0o644)


# What the step says once the photo backup to the media drive is on, by its schedule.
PRESERVATION_ON = {
    'weekly': 'Photo copy to the media drive is on: every night, a copy of the photo originals and of their database.',
    'periodic': (
        'Photo copy to the media drive is on: a regular archive of the photo originals, and a copy of their '
        'database every night.'
    ),
}


def run(ctx):
    if not ctx.apply:
        ctx.log('This run only looked: the photo copy was not changed.')
        return
    cfg = ctx.config
    data = Path(cfg['data_mount'])
    media = Path(cfg['media_mount'])
    opts = cfg['photos']
    if not immich_wanted(cfg):
        return switch_off(ctx)
    require_mounts(data, media)
    interval, age = archive_timing(opts)
    archive = relative_path(opts.get('archive_dir', 'photos/archive'))
    binary = native_runtime.deploy_on_ssd(cfg)
    keep = opts.get('database_keep', DATABASE_KEEP_DEFAULT)
    if type(keep) is not int or not 0 <= keep <= 520:
        raise RuntimeError(
            '"database_keep" under "photos" in my-config.json must be a whole number from 0 to 520. Setup stops until '
            'it is fixed.'
        )
    guard = native_runtime.backup_guard(cfg)
    base = command_line(binary, guard, data, media, age, archive, keep)
    schedule = opts.get('backup_schedule', PHOTO_SCHEDULE_DEFAULT)
    if schedule not in ('legacy', 'weekly'):
        raise RuntimeError(
            '"backup_schedule" under "photos" in my-config.json must be "weekly" or "legacy". Setup stops until it is fixed.'
        )
    if schedule == 'weekly':
        from modules._schedules import retire

        retire(
            [SYSTEMD_UNITS / ('nekoserver-photo-preservation.' + suffix) for suffix in ('timer', 'service')],
            subprocess.run,
        )
    services = {
        name: (base + (DB_BACKUP if name == DB_JOB else ''), calendar)
        for name, calendar in calendars(cfg, schedule, interval).items()
    }
    # The DB job also archives to keep an identical fail-closed precondition.
    for name, (cmd, calendar) in services.items():
        service = SYSTEMD_UNITS / (name + SERVICE)
        timer = SYSTEMD_UNITS / (name + TIMER)
        timer_text = f'[Unit]\nDescription={name} timer\n[Timer]\n{calendar}\n[Install]\nWantedBy=timers.target\n'
        for target, text in ((service, service_text(name, cmd, data, media, binary, guard)), (timer, timer_text)):
            write_managed_unit(name, target, text.replace('\\n', '\n'))
    install_resume(binary, guard, data)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, timeout=120)
    subprocess.run(['systemctl', 'enable', RESUME + SERVICE], check=True, capture_output=True, text=True, timeout=120)
    # Output captured: systemd's "Created symlink" notes stay off the screen; a failure's own
    # words still reach the log (installer.failure_reason).
    for name in services:
        subprocess.run(
            ['systemctl', 'enable', '--now', name + TIMER], check=True, capture_output=True, text=True, timeout=120
        )
    ctx.log(PRESERVATION_ON['weekly' if schedule == 'weekly' else 'periodic'])
