"""Check drive space right after the drives are chosen, before anything is installed."""

from translatable import counted, filled, listed
import datetime as dt
import fcntl
import glob
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import drive_table
import guided_setup
import questions
import setup_progress
from neko_common import cloud_files, photo_library, regular_files, sha256_file, usb_mount_command, version_parts

DEPENDENCIES = ['storage']
DESCRIPTION = 'Check that the drives have enough free space before the apps are installed'

GIB = 1024**3
# (hard minimum, recommended) free space in GiB.
SSD = (20, 100)  # Docker images (~20 GB), app data, photos and music live here.
HDD = (50, 500)  # Movies, shows, Nextcloud files and every HDD backup.
USB_MIN = 16  # The USB copy must at least fit photos + Nextcloud files.
INSTALLED_MIN = 10  # A group's apps on a drive of their own: their settings and databases.
# What an empty drive sold as 1 GB has free once formatted, at the least: 10^9 bytes,
# less what ext4 keeps for itself (about 5 %) and a little more for its tables.
SOLD_AS_FREE = 0.9 * 10**9
# The share of an empty drive that is free once setup has prepared it: ext4 keeps the rest for itself.
NEW_DRIVE_FREE = 0.93


def free_bytes(path):
    return shutil.disk_usage(path).free


def used_bytes(path):
    """Apparent size of a folder in bytes; 0 if it does not exist."""
    path = Path(path)
    if not path.is_dir():
        return 0
    try:
        result = subprocess.run(
            ['du', '-s', '-B1', '--apparent-size', '--', str(path)],
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        return int(result.stdout.split()[0]) if result.returncode == 0 else 0
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0


PHOTO_SECTIONS = ('upload', 'library')


def archive_folder(config):
    """The permanent photo archive on the HDD (what the weekly USB job copies)."""
    return Path(config['media_mount']) / config.get('photos', {}).get('archive_dir', 'photos/archive')


# A file Nextcloud is still receiving (backup.rs nextcloud_upload_in_progress): any other
# name ending in .part is someone's own file, and is copied.
NEXTCLOUD_UPLOAD = re.compile(r'\.ocTransferId\d+\.part$')
# The form of the name Nextcloud gives its own folder in its data folder.
NEXTCLOUD_APPDATA = re.compile(r'appdata_oc[a-z0-9]{10}')


def nextcloud_appdata(config):
    """Nextcloud's own folder in its data folder, `appdata_<instance id>`, named by
    `instanceid` in its config.php on the SSD; None when that cannot be read (backup.rs
    nextcloud_internal reads it the same way)."""
    try:
        text = (Path(config['data_mount']) / 'appdata/nextcloud/html/config/config.php').read_text(errors='replace')
    except (OSError, KeyError):
        return None
    found = re.search(r"'instanceid'\s*=>\s*'([a-z0-9]{2,40})'", text)
    return 'appdata_' + found[1] if found else None


def nextcloud_internal(name, known):
    """Only Nextcloud's own folder is skipped: a user named `appdata_alice` is a user."""
    return name == known if known else NEXTCLOUD_APPDATA.fullmatch(name) is not None


def usb_sources(config):
    """(folder on this server, matching folder on the USB drive) for everything the weekly
    job copies there; mirrors the layout the server program writes. Photos come from the
    HDD archive, which keeps photos deleted from Immich and every saved version."""
    pairs = [(archive_folder(config) / name, name) for name in PHOTO_SECTIONS]
    cloud = cloud_files(config)
    internal = nextcloud_appdata(config)
    try:
        users = sorted(cloud.iterdir()) if cloud.is_dir() else []
    except OSError:
        users = []
    for user in users:
        if (
            nextcloud_internal(user.name, internal)
            or user.name.startswith('.')
            or user.is_symlink()
            or not (user / 'files').is_dir()
        ):
            continue
        pairs.append((user / 'files', f'nextcloud/{user.name}/files'))
    return pairs


def awaiting_archive(config):
    """Bytes of photos and videos on the SSD that the HDD archive does not hold yet; the
    nightly archive copy adds them there, and the weekly USB copy then adds them too."""
    library = photo_library(config)
    return pending_bytes(archive_folder(config), [(library / name, name) for name in PHOTO_SECTIONS])


def dated_in_future(name, now):
    """A copy named more than a day ahead of the clock was made while the clock was wrong
    (backup.rs dated_in_future): it is not the newest copy, whatever its name says."""
    try:
        made = dt.datetime.strptime(name[7:22], '%Y%m%dT%H%M%S').replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return False
    return made > now + 86400


def newest_dump_bytes(config, now=None):
    """Size of the newest Immich database copy with a believable date; the weekly job adds
    one to the USB drive."""
    folder = Path(config['media_mount']) / 'backups/immich-database'
    now = time.time() if now is None else now
    try:
        newest = max(
            (f for f in folder.glob('immich-*.sql') if f.is_file() and not dated_in_future(f.name, now)), default=None
        )
        return newest.stat().st_size if newest else 0
    except OSError:
        return 0


def pending_bytes(root, pairs, mirror=()):
    """Bytes the next weekly copy still has to write to the USB drive at root: every file
    it does not hold yet, in the current content. Earlier versions already on the drive
    are not counted as reusable room: the backup only ever adds. Folders named in
    `mirror` are copies of the HDD photo archive and follow the mirror's rules
    (`mirrored`). The checksum comparison of every copy is the monthly run's, not the
    weekly copy's, so it is not counted here."""
    total = 0
    for source, name in pairs:
        noted = current_files(source) if name in mirror else set()
        for path, size in regular_files(source):
            if path.name.endswith('.neko-part') or NEXTCLOUD_UPLOAD.search(path.name):
                continue
            target = root / name / path.relative_to(source)
            done = mirrored(path, target, path in noted) if name in mirror else copied(path, target)
            if not done:
                total += size
    return total


def current_files(folder):
    """Archive files named by a `.neko-latest` note: the weekly mirror checks these by
    checksum every week."""
    named = set()
    for note in Path(folder).rglob('.*.neko-latest'):
        try:
            # As the runtime wrote it (no newline): trimming it would make " clip.mp4"
            # checked differently from how the mirror checks it.
            name = note.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        if name and '/' not in name:
            named.add(note.parent / name)
    return named


def mirrored(source, target, verify):
    """Does the USB drive hold this archive file intact, as the weekly mirror decides?
    The archive never changes a saved file, so a different copy is damaged: the mirror
    keeps it aside and writes the file again in full. A same-size copy written after the
    file last changed is trusted without reading it, unless `verify` (a file a
    current-version note names), which compares checksums like the mirror does."""
    try:
        info, copy = source.lstat(), target.stat()
    except OSError:
        return False
    if copy.st_size != info.st_size:
        return False
    if not verify and copy.st_mtime_ns >= info.st_ctime_ns:
        return True
    try:
        return sha256_file(source) == sha256_file(target)
    except OSError:
        return False


def copied(source, target):
    """Does the USB drive already hold this content? Decided like the backup itself: a
    copy of the same size written after the source last changed (its status-change time,
    which cannot be set back) counts without reading it; otherwise the copy and its saved
    versions are compared by checksum. A same-size edit therefore needs room again."""
    try:
        info, copy = source.lstat(), target.stat()
    except OSError:
        return False
    if copy.st_size == info.st_size and copy.st_mtime_ns >= info.st_ctime_ns:
        return True
    plain = target.name.rpartition('.')[0] or target.name  # the names older releases gave saved versions
    stem, ext = version_parts(target.name)
    versions = [
        v
        for s in dict.fromkeys((stem, plain))
        for v in target.parent.glob(glob.escape(s) + '.neko-*' + glob.escape(ext))
        if not v.name.endswith('.neko-part')
    ]
    wanted = None
    for saved in [target, *versions]:
        try:
            if saved.stat().st_size != info.st_size:
                continue
            wanted = wanted or sha256_file(source)
            if sha256_file(saved) == wanted:
                return True
        except OSError:
            continue
    return False


BY_UUID = 'UUID='  # findmnt and fstab name a drive by its UUID this way
# Held by the weekly USB copy (backup.rs) and the recovery menu while they use the drive.
USB_LOCK = Path('/run/nekoserver-photo-backup.lock')


def usb_room(uuid, pairs, fstype='ext4', lock=USB_LOCK):
    """(free bytes, bytes still to copy) on the USB drive, or None if it is not attached
    or busy (look_on_usb): its numbers are changing then, and the next setup run measures
    it."""
    return look_on_usb(uuid, fstype, lambda root: measure(root, pairs), lock)


def look_on_usb(uuid, fstype, look, lock=USB_LOCK):
    """What `look` finds on the USB drive, given its folder; None if the drive is not attached
    or busy. A drive that is not open anywhere is opened read-only, looked at and closed
    again; nothing on it is changed. While the weekly copy (or a restore from the drive)
    uses it, it is left alone: a read-only mount of it would make the weekly copy's own
    mount fail."""
    device = Path('/dev/disk/by-uuid') / uuid
    if not uuid or not device.exists():
        return None
    try:
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    try:
        return opened_usb(uuid, fstype, look)
    finally:
        os.close(fd)


def opened_usb(uuid, fstype, look):
    """look_on_usb's look, with the USB lock held."""
    try:
        found = subprocess.run(
            ['findmnt', '-n', '-o', 'TARGET', '--source', BY_UUID + uuid],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        targets = found.stdout.split('\n') if found.returncode == 0 else []
        if targets and targets[0].strip():
            return look(Path(targets[0].strip()))
        with tempfile.TemporaryDirectory(prefix='neko-usb-') as folder:
            opened = subprocess.run(
                usb_mount_command(fstype, False, BY_UUID + uuid, folder),
                capture_output=True,
                timeout=60,
                check=False,
            )
            if opened.returncode:
                return None
            try:
                return look(Path(folder))
            finally:
                subprocess.run(['umount', folder], capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def measure(root, pairs):
    return free_bytes(root), pending_bytes(root, pairs, mirror=PHOTO_SECTIONS)


def gib(value):
    """Space as the messages say it: whole GB, but never rounded up ("19.6 GB free",
    not the 20 GB it is short of)."""
    amount = value / GIB
    return f'{amount:.0f} GB' if round(amount) <= amount else f'{amount:.1f} GB'


# A drive with less room than NekoServer needs (setup stops), and one with less than is
# recommended (asked about), by what the drive is for: the apps, the media and backups, or
# both on one drive.
TOO_LITTLE = {
    'apps': (
        'The apps drive has only {free} free, and NekoServer needs at least {least} GB there for {purpose}. Free up space on '
        'it, or choose a bigger drive.'
    ),
    'media': (
        'The media drive has only {free} free, and NekoServer needs at least {least} GB there for {purpose}. '
        'Free up space on it, or choose a bigger drive.'
    ),
    'one': (
        'The one drive of this server has only {free} free, and NekoServer needs at least {least} GB there for the apps, your '
        'files and the backups together. Free up space on it, or add a second drive.'
    ),
}
LESS_ROOM = {
    'apps': (
        'The apps drive has {free} free. That is more than the {least} GB NekoServer needs, but it may fill up soon: a drive '
        'of {better} GB or more is recommended for {purpose}.'
    ),
    'media': (
        'The media drive has {free} free. That is more than the {least} GB NekoServer needs, but it may fill up '
        'soon: a drive of {better} GB or more is recommended for {purpose}.'
    ),
    'one': (
        'The one drive of this server has {free} free. That is more than the {least} GB NekoServer needs, but it may fill up '
        'soon: a drive of {better} GB or more is recommended for the apps, your files and the backups together.'
    ),
}
# A media drive kept from before (a rebuild) with less room than a new one needs: said, and
# setup goes on, because it is this home's own files that fill it.
KEPT_SHORT = {
    'media': (
        'The media drive has only {free} free. It already holds files or backups from before, so setup goes on with it. '
        'When it is full, new files and backups cannot be saved. Free up space on it soon, or move files to another drive '
        "on the dashboard's Drives page."
    ),
    'one': (
        'The one drive of this server has only {free} free. It already holds files or backups from before, so setup goes on '
        'with it. When it is full, new files and backups cannot be saved. Free up space on it soon, or add a second drive '
        "and move files to it on the dashboard's Drives page."
    ),
}


def media_kept(config):
    """The media drive holds this home's files or backups already: files in the folders the
    storage step knows them by (storage.kept_location), the photo archive, or the backups."""
    from backup_plan import COUNTED
    from modules import storage

    media = Path(config['media_mount'])
    backups = [archive_folder(config), *(media / folder for _, folder in COUNTED.values())]
    return any('media' in storage.kept_location(config, what) for what, _ in storage.WHERE) or any(
        storage.has_files(folder) for folder in backups
    )


def least_to_go_on(name, minimum, kept):
    """The free space (GiB) setup stops below. The media drive's part of the minimum is room
    for files a kept drive (`kept`) already holds; the apps' part is always needed, for the
    app images setup downloads next."""
    return minimum - HDD[0] if kept and name in KEPT_SHORT else minimum


def assess(
    config,
    free=free_bytes,
    used=used_bytes,
    usb_space=usb_room,
    dump=newest_dump_bytes,
    unarchived=awaiting_archive,
    same=None,
    named=None,
    kept_short=None,
):
    """Return (problems that stop the install, warnings worth confirming). The USB copies
    are compared by size and date, as the weekly copy does; reading every photo on both
    drives is the monthly checksum check's job. `same`: whether two folders are on one
    filesystem (same_filesystem). `named`: a list given to be filled with the drive each
    warning is about, in the warnings' order: what the question asked before the approval
    is compared by (the free space it says changes a little as files are written).
    `kept_short`: a list given to be filled with what is said, never asked, about a kept
    drive with less room than a new one needs (KEPT_SHORT)."""
    data, media = Path(config['data_mount']), Path(config['media_mount'])
    named = [] if named is None else named
    kept_short = [] if kept_short is None else kept_short
    stop, warn = [], []
    from neko_common import drive_holds

    # Only what each drive holds on this server.
    checks = (
        ('apps', data, SSD, drive_holds(config, 'data_ssd')),
        ('media', media, HDD, drive_holds(config, 'media_hdd')),
    )
    if (same or same_filesystem)(data, media):
        # Both kept on one filesystem (the disk Linux runs from): its room is
        # counted once, against what both need together.
        both = (SSD[0] + HDD[0], SSD[1] + HDD[1])
        checks = (('one', data, both, ''),)
    kept = media_kept(config)
    for name, path, (minimum, recommended), purpose in checks:
        space = free(path)
        least = least_to_go_on(name, minimum, kept)
        if space < least * GIB:
            stop.append(filled(TOO_LITTLE[name], free=gib(space), least=least, purpose=purpose))
        elif space < minimum * GIB:
            kept_short.append(filled(KEPT_SHORT[name], free=gib(space)))
        # The recommendation is a drive size as sold (500 GB is 465 GiB, less once
        # formatted): an empty drive of that size passes, so a new "500 GB" HDD is never
        # warned about as too small.
        elif space < recommended * SOLD_AS_FREE:
            warn.append(filled(LESS_ROOM[name], free=gib(space), least=minimum, better=recommended, purpose=purpose))
            named.append(name)
    stop += installed_elsewhere(config, free)
    # The archive also keeps photos deleted from Immich and earlier versions.
    photos = max(used(photo_library(config)), used(archive_folder(config)))
    cloud = used(cloud_files(config))
    room = usb_space(
        config.get('photos', {}).get('external_backup_uuid', ''),
        usb_sources(config),
        fstype=config.get('photos', {}).get('external_backup_fstype', 'ext4'),
    )
    if room is not None:
        # What the next copy must write (new files, changed files, this week's database
        # copy) plus room to grow. Old versions already on the drive are never reused.
        free_now, pending = room
        pending += unarchived(config) + dump(config)
        needed = max(USB_MIN * GIB, pending + int((photos + cloud) * 0.2))
        if free_now < needed:
            warn.append(
                f'The USB backup drive has {gib(free_now)} free. The next weekly USB copy still has to add '
                f'{gib(pending)} ({usb_pending_words(config)}), and {gib(needed)} or more free is recommended so there is '
                'room for later copies too. Use a bigger drive for it, or free up space on it.'
            )
            named.append('USB backup drive')
    return stop, warn


def usb_pending_words(config):
    """What the next weekly copy still has to add, naming only what this server has."""
    from neko_common import immich_wanted, nextcloud_enabled

    photos = immich_wanted(config)
    cloud = nextcloud_enabled(config)
    return listed(
        ['photos not on that drive yet'] * photos + ['Nextcloud files'] * cloud + ['a database copy'] * photos
    )


# A drive that apps would be installed on, with too little room, by the number of apps.
INSTALLED_SHORT = {
    'one': (
        'The drive {apps} would be installed on has only {free} free. Its settings and database need at least '
        '{least} GB there. Free up space on it, or choose another drive for it on the storage page.'
    ),
    'other': (
        'The drive {apps} would be installed on has only {free} free. Their settings and databases need at least '
        '{least} GB there. Free up space on it, or choose another drive for them on the storage page.'
    ),
}


def installed_elsewhere(config, free=free_bytes):
    """The problems of the drives a group's apps are installed on ("install" in the
    settings): each needs room for those apps' settings and databases."""
    import placement
    from neko_common import APPS, drive_folder

    by_drive = {}
    for app, drive in sorted(placement.apps_elsewhere(config).items()):
        by_drive.setdefault(drive, []).append(APPS[app][0])
    problems = []
    for drive, names in by_drive.items():
        space = free(drive_folder(config, drive))
        if space < INSTALLED_MIN * GIB:
            problems.append(
                counted(len(names), INSTALLED_SHORT, apps=listed(names), free=gib(space), least=INSTALLED_MIN)
            )
    return problems


def same_filesystem(first, second):
    """The two folders are on one filesystem (two roles kept on the disk Linux runs from)."""
    try:
        return os.stat(first).st_dev == os.stat(second).st_dev
    except OSError:
        return False


def ask(question, prompt=input, output=print):
    """yes -> True; no, Ctrl+D or Ctrl+C -> False."""
    return bool(guided_setup.yes_no(question, prompt, output))


def installed(config):
    """True once Docker and the apps already live on the data SSD (a re-run)."""
    return (Path(config.get('data_mount', '/srv/nekoserver')) / 'docker-engine').is_dir()


def say(ctx, line):
    """One line of this step in the log, named as its own."""
    ctx.log('Drive space: ' + line)


MEASURING = (
    'setup adds up the size of your photos and Nextcloud files. With many files this can take a few minutes. '
    'You do not need to press anything.'
)


def said_measuring(ctx):
    """Said before the folders are added up, when there is something in them to add up
    (a big photo library on a slow hard disk takes minutes: without a word setup looks
    stuck, and a second Enter would answer the next question unseen)."""
    try:
        folders = (photo_library(ctx.config), archive_folder(ctx.config), cloud_files(ctx.config))
        if any(Path(folder).is_dir() and any(Path(folder).iterdir()) for folder in folders):
            say(ctx, MEASURING)
    except (OSError, KeyError, TypeError, RuntimeError, ValueError):
        pass  # nothing to add up that can be named: the check itself says what it finds


# ---- asked before the approval -----------------------------------------------------
# The question about a drive with less room than recommended is asked before the approval,
# so it never stops the run after it: on the storage page, once the drives are chosen, from the
# free space the chosen drives have before setup opens them. The step during the run goes
# on without asking only for the same drives and warnings about the same drives; anything
# else (a warning that could not be told before, other drives) is still asked during the run.
ACCEPTED = drive_table.SPACE_ACCEPTED  # shared with the wizard's page (see there)


def chosen_drives(config):
    """The drives the settings give each role, as the answer given before the approval is
    kept for: {role: (UUID, folder)}."""
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    found = {}
    for key in ('data_ssd', 'media_hdd'):
        record = storage.get(key) if isinstance(storage.get(key), dict) else {}
        found[key] = (record.get('uuid'), record.get('folder'))
    photos = config.get('photos') if isinstance(config.get('photos'), dict) else {}
    found['usb'] = (photos.get('external_backup_uuid'), None)
    return found


def free_before_mount(uuid, run=subprocess.run):
    """The free bytes of the filesystem with this UUID, before setup opens it: where it is
    open already (the disk Linux runs from, say), else from an ext4 drive's own header
    (dumpe2fs -h, which changes nothing), less what it keeps for root. None when that
    cannot be told without opening the drive, which is not done before the approval."""
    if not uuid:
        return None
    new = next((new for new in drive_table.PREPARE_ASKED if new['uuid'] == uuid), None)
    if new:
        return int(new['size_bytes'] * NEW_DRIVE_FREE)
    try:
        found = run(
            ['findmnt', '-n', '-o', 'TARGET', '--source', BY_UUID + uuid],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        target = found.stdout.split('\n')[0].strip() if found.returncode == 0 else ''
        if target:
            return free_bytes(target)
        header = run(
            ['dumpe2fs', '-h', '/dev/disk/by-uuid/' + uuid], capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if header.returncode:
        return None
    fields = dict(
        re.findall(r'^(Free blocks|Reserved block count|Block size):\s+(\d+)\s*$', header.stdout, re.MULTILINE)
    )
    if len(fields) != 3:
        return None
    return max(0, int(fields['Free blocks']) - int(fields['Reserved block count'])) * int(fields['Block size'])


def warnings_ahead(config, named, free_of=free_before_mount):
    """The warnings `assess` gives for the drives chosen on the storage page, before they
    are opened. A drive whose free space cannot be told yet is not warned about here (the
    step during the run measures it, and asks); the offline backup drive neither (what its
    next copy needs is only known once the drives are open). Problems that stop the
    install are the step's own, said during the run."""
    paths = {}
    for key, mount_key in (('data_ssd', 'data_mount'), ('media_hdd', 'media_mount')):
        paths[str(Path(config[mount_key]))] = chosen_drives(config)[key][0]

    def free(path):
        uuid = paths.get(str(Path(path)))
        space = free_of(uuid) if uuid else None
        return float('inf') if space is None else space

    def same(first, second):
        return paths.get(str(first)) is not None and paths.get(str(first)) == paths.get(str(second))

    try:
        _, warn = assess(config, free=free, used=lambda path: 0, usb_space=lambda *a, **k: None, same=same, named=named)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
        named.clear()
        return []
    return warn


def ask_ahead(config, prompt=input, output=print, free_of=free_before_mount):
    """The drive space question on the storage page, for the drives just chosen there:
    True to go on (nothing to ask, or "Go on"), False to choose the drives again. Only a
    first install asks it, as the step does."""
    ACCEPTED.clear()
    if installed(config):
        return True
    named = []
    warn = warnings_ahead(config, named, free_of)
    if not warn:
        return True
    if not asked_to_go_on(warn, prompt, output):
        output('Choose another drive, or free up space on this one and look at the drives again.')
        return False
    ACCEPTED.update(drives=chosen_drives(config), warned=set(named))
    return True


def asked_to_go_on(warn, prompt, output):
    """The warnings, numbered, and the question whether to go on with them."""
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== Drive space ===')
    with setup_progress.lines_as(setup_progress.SAID):
        for number, line in enumerate(warn, 1):
            output(f'{number}. {line}')
    which = 'this drive' if len(warn) == 1 else 'these drives'
    return bool(questions.yes_no('drive_space', prompt, output, which=which))


def accepted_ahead(config, named):
    """The person chose to go on with these warnings before the approval: the same drives,
    and every warning about a drive they were warned about there."""
    return (
        bool(ACCEPTED)
        and ACCEPTED.get('drives') == chosen_drives(config)
        and bool(named)
        and set(named) <= ACCEPTED.get('warned', set())
    )


def run(ctx, prompt=input, output=print):
    if not ctx.apply:
        say(ctx, 'setup checks it once the drives are chosen.')
        return
    rerun = installed(ctx.config)
    said_measuring(ctx)
    named, kept_short = [], []
    stop, warn = assess(ctx.config, named=named, kept_short=kept_short)
    for line in kept_short:
        say(ctx, line)
    # The minimums are for a new install. Afterwards the drives fill with your own
    # photos and files; say so, but never block the rest of a re-run.
    if stop and not rerun:
        raise RuntimeError(' '.join(stop))
    for line in stop + warn:
        say(ctx, line)
    if not (stop or warn or kept_short):
        say(ctx, 'every drive has enough.')
    if rerun or not warn:
        return
    if accepted_ahead(ctx.config, named):
        say(ctx, 'you chose on the storage page to go on with this.')
        return
    if not guided_setup.interactive(ctx) or asked_to_go_on(warn, prompt, output):
        return
    return {
        'status': 'needs_setup',
        'reason': 'You chose to stop at the drive space check. Free up space or choose bigger drives, then run setup again.',
    }
