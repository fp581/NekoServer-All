"""Setup puts a rebuilt server's photos back into Immich's library, before Immich's database is
loaded (immich_restore.py): Immich doesn't start without the files its database knows.

They come from the photo copy on the media drive and the weekly USB copy, straight into the
library: the files there were at the last backup, each checked against its checksum. A file
that is in the library already is never written over, and each one gets its name only once it is
whole, so a run cut off after hours is finished by the next one without copying anything twice.
What one backup lost, or holds damaged, is taken from the other one."""

import contextlib
from dataclasses import dataclass, field
import os
from pathlib import Path

import saved_files
from neko_common import (
    BackupDamaged,
    Destination,
    copy_checked_into,
    ensure_room,
    file_count,
    ledger_dates,
    photo_library,
    read_ledger,
    relative_path,
)
from still_working import said_while
from translatable import counted, filled, size_words, technical

FOLDERS = ('upload', 'library')  # Immich's own folders that hold the originals
PART_FILE = '.nekoserver-part'  # the file being copied, in its folder, until it is whole
LIST_FILE = 'reports/photos-not-restored.txt'  # on the apps drive
CHECK_EVERY = 200  # files between two looks at whether the library's drive is still the same one

MEDIA, USB = 'media', 'usb'
PLACES = {MEDIA: 'the media drive', USB: 'the USB backup drive'}
NO_ROOM_FOR = "Immich's photos"
STARTED = "Immich: bringing back your photos and videos from {place}. A big library can take hours."
STILL = 'Immich: still bringing back your photos and videos, {done} of {total} ({size} of {whole}).'
ALL_BACK = 'Immich: your photos and videos are back ({files}).'
SOME_LOST = {
    'one': '{count} photo or video could not be brought back. No backup has a good copy. Its name is in {list} .',
    'other': '{count} photos or videos could not be brought back. No backup has a good copy. Their names are in {list} .',
}


@dataclass
class Copying:
    """One backup's part of the work: how far it is, and what it could not give."""

    total: int = 0
    whole: int = 0
    done: int = 0
    size: int = 0
    lost: list = field(default_factory=list)  # paths in the library

    def words(self):
        return filled(STILL, done=self.done, total=self.total, size=size_words(self.size), whole=size_words(self.whole))


def media_copy(config):
    """The photo copy's folder on the media drive (modules/photo_preservation.py)."""
    photos = config.get('photos') or {}
    return Path(config['media_mount']) / relative_path(photos.get('archive_dir', 'photos/archive'))


def checksums(root):
    """The checksums the backup recorded; none when its list of them is damaged, as the list of a
    backup's files has its own."""
    try:
        return read_ledger(root)
    except RuntimeError:
        return {}


def files_at_last_backup(root):
    """([(saved copy, path in the library, checksum or None)], [paths no saved copy holds]) of
    the photo backup at `root`: the files its newest list names. When the last backup has no
    list that can be read, the newest version of everything it ever saved, as that one may hold
    photos no list names."""
    sums = checksums(root)
    sources = [(name, root / name) for name in FOLDERS]
    listed = saved_files.inventories(root)
    if listed and saved_files.list_gap(root, listed) is None:
        chosen = saved_files.newest_with_files(listed) or listed[0]
        files = saved_files.read_inventory(chosen[0])
        if files:
            found, missing, _ = saved_files.listed_versions(sources, root, files, sums)
            return found, missing
    newest = saved_files.latest_versions(sources)
    return [(copy, target, sums.get(copy.relative_to(root).as_posix())) for copy, target, _, _ in newest], []


def bring_from(root, library, log, place):
    """Every photo of the backup at `root` that the library lacks, copied into it. Returns the
    Copying, with what this backup could not give."""
    found, missing = files_at_last_backup(root)
    clear_parts(library, {path.parent for _, path, _ in found})
    left = [row for row in found if not os.path.lexists(library / row[1])]
    sizes = [copy.stat().st_size for copy, _, _ in left]
    work = Copying(total=len(left), whole=sum(sizes))
    work.lost += [path for path in missing if not os.path.lexists(library / path)]
    if not left:
        return work
    ensure_room(library, work.whole, NO_ROOM_FOR)
    log(filled(STARTED, place=place))
    dates, target = ledger_dates(root), Destination(library)
    try:
        with said_while(log, work.words):
            for (copy, path, expected), size in zip(left, sizes):
                if work.done % CHECK_EVERY == 0:
                    target.check(work.done)
                try:
                    put(copy, target, path, expected, dates.get(copy.relative_to(root).as_posix()))
                except BackupDamaged:
                    work.lost.append(str(path))
                work.done, work.size = work.done + 1, work.size + size
    finally:
        target.close()
    os.sync()  # every new name is on the drive before the journal says the photos are back
    return work


def clear_parts(library, folders):
    """The unfinished file a run that was cut off left in one of the library's folders."""
    for folder in folders:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            os.unlink(library / folder / PART_FILE)


def put(copy, target, path, expected, changed):
    """One photo in its place in the library (`target`, its open folder): written beside its name,
    checked, and only then given it. `changed`: when the original was last changed."""
    folder = target.folder(path.parent.parts)
    try:
        try:
            with copy.open('rb') as source:
                copy_checked_into(source, folder, PART_FILE, expected, copy)
            saved_files.original_date(PART_FILE, folder, changed)
            # Never over a file that came there meanwhile: a link fails where a name exists.
            with contextlib.suppress(FileExistsError):
                os.link(PART_FILE, path.name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(PART_FILE, dir_fd=folder)
    finally:
        os.close(folder)


def sources(config, on_usb):
    """The backups with photos that are here: MEDIA, USB, both or none. `on_usb(look)` opens the
    USB backup drive, read-only, and gives what `look` finds in its folder (bring_back.on_usb)."""
    found = [MEDIA] if saved_files.holds_photos(media_copy(config)) else []
    return [*found, USB] if on_usb(saved_files.holds_photos) else found


def restore(config, log, on_usb):
    """The photos brought back into Immich's library from the backups that are here: the media
    drive's copy first, the USB backup drive's for what is still missing then."""
    library = photo_library(config)
    library.mkdir(mode=0o755, parents=True, exist_ok=True)
    here = sources(config, on_usb)
    done = []
    if MEDIA in here:
        done.append(bring_from(media_copy(config), library, log, PLACES[MEDIA]))
    if USB in here and (not done or done[0].lost):
        done.append(on_usb(lambda root: bring_from(root, library, log, PLACES[USB])))
    say_what_is_lost(config, library, done, log)


def say_what_is_lost(config, library, done, log):
    """The photos no backup could give, by name in a list; or that all are back."""
    lost = sorted({path for work in done for path in work.lost if not os.path.lexists(library / path)})
    listed = Path(config['data_mount']) / LIST_FILE
    if not lost:
        listed.unlink(missing_ok=True)
        log(filled(ALL_BACK, files=file_count(sum(work.total for work in done))))
        return
    listed.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    listed.write_text('\n'.join(lost) + '\n')
    listed.chmod(0o600)
    log(counted(len(lost), SOME_LOST, list=technical(str(listed))))


def not_restored(config):
    """(how many photos no backup could give back, the file with their names)."""
    listed = Path(config['data_mount']) / LIST_FILE
    try:
        return len(listed.read_text().splitlines()), listed
    except OSError:
        return 0, listed
