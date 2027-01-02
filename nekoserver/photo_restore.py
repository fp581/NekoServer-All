"""Setup puts a rebuilt server's photos back into Immich's library, before Immich's database is
loaded (immich_restore.py): Immich doesn't start without the files its database knows.

They come from the photo copy on the media drive and the weekly USB copy, straight into the
library (files_restore.py). What one backup lost, or holds damaged, is taken from the other."""

import os
from pathlib import Path

import saved_files
from files_restore import DRIVE_GONE, Stops, Words, bring_from, must_be_whole, write_names
from neko_common import file_count, photo_library, relative_path
from translatable import counted, filled, technical

FOLDERS = ('upload', 'library')  # Immich's own folders that hold the originals
LIST_FILE = 'reports/photos-not-restored.txt'  # on the apps drive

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


def media_copy(config):
    """The photo copy's folder on the media drive (modules/photo_preservation.py)."""
    photos = config.get('photos') or {}
    return Path(config['media_mount']) / relative_path(photos.get('archive_dir', 'photos/archive'))


def sources(config, on_usb):
    """The backups with photos that are here: MEDIA, USB, both or none. `on_usb(look)` opens the
    USB backup drive, read-only, and gives what `look` finds in its folder (bring_back.on_usb)."""
    found = [MEDIA] if saved_files.holds_photos(media_copy(config)) else []
    return [*found, USB] if on_usb(saved_files.holds_photos) else found


def photos_from(root, library, log, place, until, journal):
    """What the photo backup at `root` can give the library (files_restore.bring_from)."""
    words = Words(NO_ROOM_FOR, filled(STARTED, place=PLACES[place]), STILL)
    return bring_from(
        root, [(name, root / name) for name in FOLDERS], library, words, log, until, Stops(journal, place, root)
    )


def restore(config, log, on_usb, until, journal):
    """The photos brought back into Immich's library from the backups that are here: the media
    drive's copy first, the USB backup drive's for what is still missing then. `until`: as for
    files_restore.files_at_last_backup; `journal`: setup's record (bring_back_journal.py)."""
    library = photo_library(config)
    library.mkdir(mode=0o755, parents=True, exist_ok=True)
    here = sources(config, on_usb)
    done = []
    if MEDIA in here:
        done.append(photos_from(media_copy(config), library, log, MEDIA, until, journal))
    if USB in here and (not done or done[0].lost or done[0].unlisted):
        work = on_usb(lambda root: photos_from(root, library, log, USB, until, journal))
        if work is None:
            raise RuntimeError(DRIVE_GONE)  # it was there a moment ago
        done.append(work)
    say_what_is_lost(config, library, done, log)


def say_what_is_lost(config, library, done, log):
    """The photos no backup could give, by name in a list; or that all are back. RuntimeError when
    a backup's drive failed on the way (files_restore.must_be_whole)."""
    lost = sorted({path for work in done for path in work.lost if not os.path.lexists(library / path)})
    listed = Path(config['data_mount']) / LIST_FILE
    write_names(listed, lost)
    if lost:
        log(counted(len(lost), SOME_LOST, list=technical(str(listed))))
    must_be_whole(library, done)
    if not lost:
        log(filled(ALL_BACK, files=file_count(sum(work.total for work in done))))
