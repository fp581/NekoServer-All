"""Install the weekly add-only USB copy of Immich's photos and Nextcloud's files (either
or both, whichever is set up), run as root, failing closed if the USB drive is missing."""

import json
import re
import subprocess
import sys
from pathlib import Path

import native_runtime
from translatable import counted, filled, technical
from modules.photo_preservation import resume_command, resume_unit
from neko_common import (
    not_ours,
    nextcloud_enabled,
    nas_disk_wwn,
    cloud_files,
    MANAGED_UNIT,
    RESUME_TIMEOUT,
    SYSTEMD_UNITS,
    atomic_json,
    atomic_write,
    forget_last_run,
    host_timezone,
    immich_wanted,
    listed,
    mount_path,
    relative_path,
    safe_path,
    job_times,
)

# The drives and their space check only: a server with Nextcloud and no Immich gets its
# USB copy too, and a photo step that failed doesn't hold back the Nextcloud copy. In a
# full setup it still runs after the photo steps (the profile's order).
DEPENDENCIES = ['storage', 'capacity']
DESCRIPTION = 'Copy photos, Nextcloud files and settings to the USB backup drive every week'

SYSTEM_MOUNTS = ('/', '/boot', '/boot/efi', '/efi', '/home', '/var')  # /efi: where Arch often mounts the EFI partition
BACKUP_FILESYSTEMS = ('ext4', 'xfs', 'btrfs', 'exfat')


# How the weekly copy's command names Nextcloud's files (it copies them when there).
CLOUD_FLAG = ' --cloud '


def disk_layout(config, inventory):
    """([(filesystem row, its physical disk)], disks holding the system, the SSD or the HDD)."""
    forbidden = {u for u in (config.get('storage', {}).get(k, {}).get('uuid') for k in ('data_ssd', 'media_hdd')) if u}
    rows = []
    busy_disks = set()

    def walk(row, disk=None):
        physical = row.get('name') if row.get('type') == 'disk' else disk
        # Every folder it is mounted at: a Btrfs system partition may show /home in MOUNTPOINT.
        mounted = {row.get('mountpoint')} | set(row.get('mountpoints') or ())
        if row.get('uuid') in forbidden or mounted & set(SYSTEM_MOUNTS):
            busy_disks.add(physical)
        rows.append((row, physical))
        for child in row.get('children', []):
            walk(child, physical)

    for row in inventory.get('blockdevices', []):
        walk(row)
    return rows, busy_disks | system_pool_disks(rows), forbidden


def system_pool_disks(rows):
    """A Btrfs system pool over several disks shows its mount on one member only: every
    disk with a device of a system filesystem (the same UUID) is a system disk."""

    def mounted(row):
        return {row.get('mountpoint')} | set(row.get('mountpoints') or ())

    system_ids = {row.get('uuid') for row, _ in rows if row.get('uuid') and mounted(row) & set(SYSTEM_MOUNTS)}
    return {physical for row, physical in rows if row.get('uuid') in system_ids}


def eligible(config, inventory):
    """Filesystems that may hold the USB backup. It must be on its own physical disk: a
    partition of the system disk, the SSD or the media HDD would be lost together with
    what it is meant to protect."""
    rows, busy_disks, forbidden = disk_layout(config, inventory)

    def usable_mount(mount):
        return (
            not mount
            or mount == config['external_backup_mount']
            or (isinstance(mount, str) and mount.startswith(('/run/media/', '/media/')))
        )

    return [
        {**row, 'physical_disk': physical}
        for row, physical in rows
        if row.get('type') in ('disk', 'part')
        and not row.get('new')  # an empty drive setup would prepare for another role (new_drives)
        and row.get('uuid')
        and row['uuid'] not in forbidden
        and row.get('fstype') in BACKUP_FILESYSTEMS
        and usable_mount(row.get('mountpoint'))
        and physical
        and physical not in busy_disks
    ]


def shared_disk(config, inventory, uuid):
    """Why a saved USB drive cannot be used (it shares a disk with the system, the SSD
    or the HDD), or None. A drive that is not plugged in is checked by the weekly job."""
    rows, busy_disks, _ = disk_layout(config, inventory)
    for row, physical in rows:
        if row.get('uuid') == uuid and physical in busy_disks:
            return (
                f'The saved USB backup drive (UUID {uuid}) is a part of the drive /dev/{physical}, which also holds the '
                'system, the apps or the media. If that drive fails, the files and their backup are both lost, so this part of setup '
                'stops here. Take "external_backup_uuid" out of "photos" in my-config.json and run setup again to choose '
                'another drive.'
            )
    return None


# What a drive's filesystem is called in the message about one that can't be used.
UNSUITABLE = {'vfat': 'FAT (FAT32)', 'ntfs': 'NTFS (Windows)'}


def plugged_in(row):
    """A disk lsblk reports as removable or on USB: a stick or an external drive, never
    an internal disk (a second disk with Windows on it, say)."""
    return row.get('rm') in (True, '1', 1) or row.get('tran') == 'usb'


def no_backup_drive(config, inventory):
    """Why no drive can hold the USB backup: a plugged-in USB or removable drive whose
    filesystem can't (FAT32 on many small sticks, NTFS) is named, with what to do.
    Formatting is only ever suggested for such a drive."""
    rows, busy_disks, _ = disk_layout(config, inventory)
    external = {row.get('name') for row, _ in rows if row.get('type') == 'disk' and plugged_in(row)}
    wrong = [
        filled(
            '{drive} is formatted {format}',
            drive=technical('/dev/' + str(row.get('name'))),
            format=UNSUITABLE[row['fstype']],
        )
        for row, physical in rows
        if row.get('type') in ('disk', 'part')
        and row.get('fstype') in UNSUITABLE
        and physical in external
        and physical not in busy_disks
    ]
    if wrong:
        return counted(len(wrong), WRONG_FORMAT, drives=listed(wrong))
    return NO_FITTING_DRIVE


# Plugged-in drives whose filesystem cannot hold the USB backup, by their number.
WRONG_FORMAT = {
    'one': (
        'No drive can be the USB backup drive yet: {drives}. It must be exFAT or ext4 (FAT32 cannot hold '
        'files over 4 GB, such as videos). Copy off anything you need from it, then format it as exFAT or ext4 '
        '(this erases it) with the Disks app (GNOME) or KDE Partition Manager, and run setup again.'
    ),
    'other': (
        'No drive can be the USB backup drive yet: {drives}. It must be exFAT or ext4 (FAT32 cannot hold '
        'files over 4 GB, such as videos). Copy off anything you need from the one you want to use, then format it '
        'as exFAT or ext4 (this erases it) with the Disks app (GNOME) or KDE Partition Manager, and run setup again.'
    ),
}
NO_FITTING_DRIVE = (
    'No drive connected now can be the USB backup drive: it must be a formatted drive of its own (a USB drive, for '
    'example), not the system drive, the apps drive or the media drive. Plug one in first.'
)


def select_external(config, inventory, input_fn=None, out_fn=print):
    """Explicitly identify a formatted external filesystem; never guess or format."""
    input_fn = input_fn or input  # looked up now: setup's own, or a test's stand-in
    candidates = eligible(config, inventory)
    if len({v['uuid'] for v in candidates}) != len(candidates):
        raise RuntimeError(
            'Two connected drives have the same ID (UUID), so one is probably a copy of the other, and setup cannot tell them '
            'apart. Unplug one, then run setup again.'
        )
    if not candidates:
        raise RuntimeError(no_backup_drive(config, inventory))
    import drive_table

    # Chosen in the same list as the app SSD and the media HDD, by the same numbers.
    table = drive_table.rows(inventory, config)
    drive_table.show_once(table, config, out_fn)
    row = drive_table.ask(table, 'usb', config, input_fn, out_fn, skippable=True)
    if row is None:
        return None  # skipped for now, as offered
    chosen = row['backup']
    photos = config.setdefault('photos', {})
    photos.update(external_backup_uuid=chosen['uuid'], external_backup_fstype=chosen['fstype'])
    photos.pop('external_backup_network', None)  # an earlier drive's; check_drive notes this one's
    return chosen


def copies(config):
    """What the weekly USB copy takes besides the password list and the app settings,
    which it always takes: (Immich's photo archive, Nextcloud's files)."""
    return (
        immich_wanted(config),
        nextcloud_enabled(config),
    )


def command_line(config, binary, guard, uuid, fstype, source, dest):
    """The runtime command the weekly timer runs (tests check it against the real program).
    `source`: the photo archive, or None when Immich isn't set up."""
    cmd = (
        f'{binary} weekly --config {guard} --uuid {uuid} --fstype {fstype}'
        + (f' --source {source}' if source else '')
        + f' --dest {dest} --media-root {config["media_mount"]} --data {config["data_mount"]}'
    )
    if copies(config)[1]:
        # Nextcloud user files get the same add-only weekly copy as photos.
        cmd += CLOUD_FLAG + str(cloud_files(config))
    return cmd


def check_drive(config, uuid, fstype):
    """The saved USB drive is a disk of its own, of a filesystem it may use, and when it is
    a disk on a NAS, the same NAS disk as before (its WWN)."""
    from modules.storage import inventory_now

    if shared_backup_folder(config):
        return  # tried out by the network storage step; the weekly copy mounts it by its address
    inventory = inventory_now()
    problem = shared_disk(config, inventory, uuid)
    if problem:
        raise RuntimeError(problem)
    same_nas_disk(config.setdefault('photos', {}), nas_identity(inventory, uuid))
    if fstype not in BACKUP_FILESYSTEMS:
        raise RuntimeError(
            f'The saved USB backup drive is formatted {fstype}, and the backup needs ext4, XFS, Btrfs or exFAT. This part of setup stops '
            'here. Take "external_backup_uuid" out of "photos" in my-config.json and run setup again to choose another drive.'
        )
    if uuid in {config.get('storage', {}).get(key, {}).get('uuid') for key in ('data_ssd', 'media_hdd')}:
        raise RuntimeError(
            'my-config.json names the apps drive or the media drive as the USB backup drive too, so the backup would be '
            'lost with the files. This part of setup stops here. Take "external_backup_uuid" out of "photos" in my-config.json and run '
            'setup again to choose another drive.'
        )


def shared_backup_folder(config):
    """The address of the folder a NAS shares over NFS that is the backup drive (the
    network storage step chose it and tried it out, nfs_exports.py), or None for a drive.
    It is never the media drive's own folder: a copy kept with what it protects is lost
    with it."""
    import nfs_exports

    photos = config.get('photos', {})
    record = {
        'uuid': photos.get('external_backup_uuid'),
        'fstype': photos.get('external_backup_fstype'),
        'network': photos.get('external_backup_network'),
    }
    export = nfs_exports.checked_record(record, '"external_backup_uuid" (and "external_backup_network") under "photos"')
    if export and record['uuid'] == config.get('storage', {}).get('media_hdd', {}).get('uuid'):
        raise RuntimeError(
            f'The USB backup drive and the media drive are the same shared folder ({export}). A backup stored with '
            'what it protects is lost with it. Share a second folder on the NAS for the backup, take "backup" '
            'out of "nfs" under "network_storage" in my-config.json, and run setup again.'
        )
    return export


def nas_identity(inventory, uuid):
    """The WWN of the NAS disk (iSCSI) the filesystem `uuid` is on; None when it is not
    on a NAS, or not plugged in now."""
    rows, _, _ = disk_layout({}, inventory)
    disks = {row.get('name'): row for row, _ in rows if row.get('type') == 'disk'}
    for row, physical in rows:
        disk = disks.get(physical) or {}
        if row.get('uuid') == uuid and disk.get('tran') == 'iscsi':
            return disk.get('wwn') or ''
    return None


def same_nas_disk(photos, wwn):
    """A backup drive on a NAS is the NAS disk it was: a restored or copied LUN carries the
    same filesystem UUID, so the UUID alone is not enough. Saved the first time (also for
    older settings that lack it), and checked by the weekly copy (backup.rs) through the drives file."""
    if wwn is None:
        return
    saved = (photos.get('external_backup_network') or {}).get('wwn')
    choose = (
        'Choose which one to use: remove "external_backup_uuid" under "photos" in my-config.json and run setup again.'
    )
    photos['external_backup_network'] = {
        'transport': 'iscsi',
        'wwn': nas_disk_wwn(saved, wwn, 'USB backup drive', choose),
    }


def left_out_by_choice(ctx):
    """The weekly copy left out: no removable drive was chosen for it."""
    switch_off(ctx.log)
    ctx.log('Weekly USB copy: off, as you chose. No drive is set up for it.')
    return {
        'status': 'unavailable',
        'reason': 'Off, as you chose: no USB backup drive is set up.',
    }


NO_DRIVE_YET = {
    'status': 'needs_setup',
    'later': True,  # optional, and nothing else waits for it (installer.outcome)
    'reason': 'No USB backup drive is chosen yet, so there is no weekly USB copy of {what}. Connect a drive and run  '
    'sudo bash install.sh  again to choose it.',
}


def the_drive(ctx, opts):
    """(the offline drive's UUID, None), or (None, the step's result) when there is none:
    left out by choice, or not chosen yet. Asked for by name (install.sh --module
    photo_backup) a drive left out is asked again, and "none for now" again
    keeps it left out."""
    left_out = opts.get('external_backup_wanted') is False and not str(opts.get('external_backup_uuid', '')).strip()
    again = left_out and getattr(ctx, 'only', None) == 'photo_backup' and sys.stdin.isatty()
    if left_out and not again:
        return None, left_out_by_choice(ctx)
    if again:
        opts.pop('external_backup_wanted')
    uuid = chosen_drive(ctx, opts)
    if uuid is not None:
        return uuid, None
    if again:
        opts['external_backup_wanted'] = False
        return None, left_out_by_choice(ctx)
    return None, {**NO_DRIVE_YET, 'reason': filled(NO_DRIVE_YET['reason'], what=what_is_copied(*copies(ctx.config)))}


def chosen_drive(ctx, opts):
    """The USB drive's UUID: the saved one, or the one you pick now (saved for next
    time). None when it has to be picked and nobody is at the keyboard."""
    uuid = opts.get('external_backup_uuid', '').strip()
    if uuid:
        return uuid
    if not sys.stdin.isatty():
        return None
    from modules.storage import inventory_now

    inventory = inventory_now()
    if not eligible(ctx.config, inventory):
        # No drive connected that could be one: nothing to choose, so nothing is asked and
        # nothing has failed. The page before has told the owner that no drive connected now
        # can be the offline backup, so the step must not stop setup with "did not finish".
        ctx.log(
            filled(
                'Weekly USB copy: {why} Until then there is no weekly USB copy.',
                why=no_backup_drive(ctx.config, inventory),
            )
        )
        return None
    if select_external(ctx.config, inventory, out_fn=ctx.log) is None:
        return None
    if hasattr(ctx, 'persist_config'):
        ctx.persist_config()
    elif getattr(ctx, 'config_path', None):
        saved = json.loads(ctx.config_path.read_text())
        saved['photos'] = opts
        atomic_json(ctx.config_path, saved)
    return opts['external_backup_uuid']


SERVICE_UNIT = SYSTEMD_UNITS / 'nekoserver-photo-backup.service'
TIMER_UNIT = SYSTEMD_UNITS / 'nekoserver-photo-backup.timer'


def archive_source(config):
    """Immich's photo archive folder (a real folder, never a link)."""
    source = safe_path(
        Path(config['media_mount']) / relative_path(config.get('photos', {}).get('archive_dir', 'photos/archive'))
    )
    if source.is_symlink():
        raise RuntimeError(
            f'The folder of the weekly photo copies, {source}, is a link to another place, so this part of setup stops here. Replace the '
            'link with a real folder, then run setup again.'
        )
    return source


def destination(config):
    dest = mount_path(config['external_backup_mount'])
    if not dest.is_absolute() or str(dest) in ('/', '/home', '/mnt', '/srv') or dest.is_symlink():
        raise RuntimeError(
            f'"external_backup_mount" in my-config.json is {dest}, a folder that belongs to Linux, holds other drives or is '
            'a link. The USB backup drive needs a folder of its own, such as /mnt/nekoserver-photos. Setup stops until '
            'it is fixed.'
        )
    return dest


def schedule(config):
    """(weekday, HH:MM) of the weekly copy: the weekly time setup asked for (backup_times)."""
    times = job_times(config)
    return times['usb_day'], times['usb']


# The weekly copy pauses Nextcloud for its last files and its database copy (backup.rs
# paused_cloud). Its resume starts Nextcloud again: when the run ends in any way
# (ExecStopPost), and at boot after a power cut.
CLOUD_RESUME = 'nekoserver-nextcloud-resume'


def runtime_of(cmd):
    """The program and the settings guard the weekly command (command_line) names."""
    binary, _, rest = cmd.partition(' weekly --config ')
    return binary, rest.split(' ', 1)[0]


def unit_texts(config, cmd, photos, day, when):
    """The weekly service and its timer, as install_units writes them."""
    binary, guard = runtime_of(cmd)
    cloud = CLOUD_FLAG in cmd
    service = (
        '[Unit]\nDescription=NekoServer add-only USB backup of photos and Nextcloud files\nRequiresMountsFor='
        + config['media_mount']
        + '\n'
        # Docker is up first, for the Nextcloud pause in a run caught up at boot.
        + 'After=docker.service'
        + (' nekoserver-immich-db-backup.service' if photos else '')
        + '\n'
        + '[Service]\nType=oneshot\nExecStart='
        + cmd
        + '\n'
        + (
            f'ExecStopPost={resume_command(binary, guard, "cloud-resume")}\nTimeoutStopSec={RESUME_TIMEOUT}\n'
            if cloud
            else ''
        )
    )
    schedule = (
        '[Unit]\nDescription=NekoServer weekly USB backup schedule\n[Timer]\nOnCalendar='
        + day
        + ' *-*-* '
        + when
        + ':00 '
        + host_timezone(config)
        + '\nPersistent=true\n[Install]\nWantedBy=timers.target\n'
    )
    return service, schedule


# The start of the weekly timer as an older release wrote it: still NekoServer's own. A
# format, never reworded.
OLD_TIMER_UNIT = '[Unit]\nDescription=Weekly NekoServer photo backup\n'


def install_units(config, cmd, photos, day, when, unit=None, timer=None):
    """Write the weekly service and timer and switch the timer on. Only a unit NekoServer
    wrote is replaced (the timer's older wording included). With Nextcloud, also its
    resume service, beside the weekly one."""
    unit = unit or SERVICE_UNIT
    timer = timer or TIMER_UNIT
    cloud = CLOUD_FLAG in cmd
    binary, guard = runtime_of(cmd)
    service, schedule = unit_texts(config, cmd, photos, day, when)
    for path, text in ((unit, service), (timer, schedule)):
        current = path.read_text() if path.exists() else text
        if current != text and not current.startswith((MANAGED_UNIT, OLD_TIMER_UNIT)):
            raise RuntimeError(not_ours(path))
    resume = unit.parent / (CLOUD_RESUME + '.service')
    if cloud and resume.exists() and f'Description={CLOUD_RESUME}\n' not in resume.read_text():
        raise RuntimeError(not_ours(resume))
    forget_last_run(timer)  # a timer created again must not run every missed week at once
    atomic_write(unit, service, 0o644)
    atomic_write(timer, schedule, 0o644)
    if cloud:
        atomic_write(resume, resume_unit(binary, guard, config['data_mount'], CLOUD_RESUME, 'cloud-resume'), 0o644)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, timeout=120)
    subprocess.run(
        ['systemctl', 'enable', '--now', timer.name], check=True, capture_output=True, text=True, timeout=120
    )  # (see photo_preservation)
    if cloud:
        subprocess.run(['systemctl', 'enable', resume.name], check=True, capture_output=True, text=True, timeout=120)


def run(ctx):
    opts = ctx.config.setdefault('photos', {})
    if not ctx.apply:
        ctx.log('This run only looked: the weekly USB copy was not changed.')
        return
    photos, cloud = copies(ctx.config)
    uuid, waiting = the_drive(ctx, opts)
    if uuid is None:
        return waiting
    if not re.fullmatch(r'[A-Za-z0-9-]{8,80}', uuid):
        raise RuntimeError(
            '"external_backup_uuid" under "photos" in my-config.json is not a drive\'s ID, so this part of setup stops here. Take the line '
            'out and run setup again to choose the drive.'
        )
    fstype = opts.get('external_backup_fstype', 'ext4')
    known = opts.get('external_backup_network')
    check_drive(ctx.config, uuid, fstype)
    if opts.get('external_backup_network') != known and hasattr(ctx, 'persist_config'):
        # The NAS disk's WWN, learned now, is saved in my-config.json at once: a later setup
        # must compare against it, never take a replacement disk for a first look. Kept only
        # in memory and in the runtime's drives file, it would be lost.
        ctx.persist_config()
    source = archive_source(ctx.config) if photos else None
    # The photos step makes this folder; when it could not run (Docker failed, say),
    # this step waits for it instead of failing on its account.
    if photos and not source.is_dir():
        return {
            'status': 'needs_setup',
            'reason': 'Waiting for the Immich step, which makes the folder this copy starts from. Finish that step, then run '
            'setup again.',
        }
    dest = destination(ctx.config)
    day, when = schedule(ctx.config)
    binary = native_runtime.deploy_on_ssd(ctx.config)
    cmd = command_line(ctx.config, binary, native_runtime.backup_guard(ctx.config), uuid, fstype, source, dest)
    install_units(ctx.config, cmd, photos, day, when)
    seal_passwords(binary, native_runtime.backup_guard(ctx.config), ctx.log)
    ctx.log(
        filled(
            'The weekly USB copy is on. It copies {what}. When the USB backup drive is not connected, the copy '
            'fails and says so, instead of writing to the system drive.',
            what=what_is_copied(photos, cloud),
        )
    )


NO_PASSWORD_LIST = (
    'Setup could not make the encrypted password list for the USB backup drive, so the weekly USB copy counts as incomplete until there '
    'is one. Run setup again to try once more. The error: {why}'
)


def seal_passwords(binary, guard, log):
    """Setup's own encrypted password list on the HDD (backup.rs seal_passwords), made
    again whenever a password or the backup key changed: the weekly USB copy takes it,
    so the USB drive holds the app passwords from the first week on, not only after the
    first monthly snapshot. A failure is said; the USB copy then reports itself
    incomplete until a list is there."""
    try:
        done = subprocess.run(
            [str(binary), 'seal-passwords', '--config', str(guard)],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log(filled(NO_PASSWORD_LIST, why=technical(exc)))
        return
    said = str(done.stdout or '').strip().splitlines()
    if done.returncode == 0 and said:
        log(said[-1])
    else:
        why = str(done.stderr or done.stdout or '').strip()[-300:]
        log(filled(NO_PASSWORD_LIST, why=technical(why)))


def switch_off(log):
    """No removable drive chosen for the weekly copy: an installed one is stopped and its
    schedule switched off. Its unit files stay (the dashboard shows the job as switched off) and
    the copies already on the USB drive are kept."""
    from modules._schedules import retire

    units = [SERVICE_UNIT, TIMER_UNIT]
    if any(u.exists() for u in units):
        retire(units, subprocess.run)
        log('Weekly USB copy: switched off. The copies on the USB backup drive stay.')


def what_is_copied(photos, cloud):
    """Always the password list and the app settings: the USB drive is their only copy
    that leaves the house."""
    names = [name for name, on in (("Immich's photos and videos", photos), ("Nextcloud's files", cloud)) if on]
    return listed(names + ['the password list', 'the app settings'])


def refresh(config, log, unit=None, timer=None):
    """After every setup run: the installed weekly copy takes what is set up now, so
    Nextcloud (or Immich) added later is on the USB drive from the next week on. The
    program the installed job already runs stays; nothing happens when the copy is not
    installed."""
    unit = unit or SERVICE_UNIT
    timer = timer or TIMER_UNIT
    if not unit.is_file():
        return False
    current = unit.read_text()
    found = re.search(r'^ExecStart=(\S+) weekly ', current, re.MULTILINE)
    opts = config.get('photos', {})
    uuid = str(opts.get('external_backup_uuid', '')).strip()
    photos, cloud = copies(config)
    if not found or not re.fullmatch(r'[A-Za-z0-9-]{8,80}', uuid):
        return False
    try:
        source = archive_source(config) if photos else None
        if source is not None and not source.is_dir():
            log(
                'Weekly USB copy: not brought up to date yet, because the photo copy to the media drive has not made its folder.'
            )
            return False
        cmd = command_line(
            config,
            found.group(1),
            native_runtime.backup_guard(config),
            uuid,
            opts.get('external_backup_fstype', 'ext4'),
            source,
            destination(config),
        )
        # After every setup run, which is where passwords are made and changed.
        seal_passwords(found.group(1), native_runtime.backup_guard(config), log)
        day, when = schedule(config)
        # Current only when both files are as setup would write them now (the copy, and the
        # day and time) and the timer is on. Otherwise a copy switched off while no app was
        # set up, or a new schedule, would stay as it was.
        service, timer_text = unit_texts(config, cmd, photos, day, when)
        on = subprocess.run(['systemctl', 'is-enabled', '--quiet', timer.name], check=False, timeout=30)
        if current == service and timer.is_file() and timer.read_text() == timer_text and on.returncode == 0:
            return False
        install_units(config, cmd, photos, day, when, unit, timer)
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        log(f'Weekly USB copy: not brought up to date, so it goes on as before. {exc}')
        return False
    log(filled('Weekly USB copy: it now takes {what}.', what=what_is_copied(photos, cloud)))
    return True
