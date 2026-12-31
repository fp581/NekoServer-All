"""The Immich version of the newest copy of Immich's database, for a rebuilt server: a copy
goes back only into the Immich version that made it, and that version can be chosen only
before Immich is installed (modules/photos.py immich_release)."""

import datetime as dt
from pathlib import Path
import re
from typing import NamedTuple

from backup_origin import own_path, read
from neko_common import sha256_file

FOLDER = 'immich-database'  # on the USB backup drive, and in backups/ on the media drive (backup.rs)
COPY = re.compile(r'immich-(\d{8}T\d{6})Z\.sql', re.ASCII)
STAMP = '%Y%m%dT%H%M%S'
NOTE_FORMAT = 'neko-immich-dump-v1'
NOTE_LIMIT = 64_000
CLOCK_WRONG = dt.timedelta(days=1)  # a copy dated further ahead was made while the clock was wrong


class Copy(NamedTuple):
    """A copy of Immich's database that can be trusted."""

    version: str  # the Immich release that made it
    made: dt.datetime
    path: Path
    on_usb: bool = False  # its path is then the one inside the USB backup drive


def made_at(name):
    """When a copy was made, from its name (backup.rs dump_time); None for any other file."""
    found = COPY.fullmatch(name)
    try:
        return dt.datetime.strptime(found[1], STAMP).replace(tzinfo=dt.timezone.utc) if found else None
    except ValueError:
        return None


def version_noted(copy, usable, accepted=None):
    """The Immich version in a copy's note, when the copy still matches the checksum there
    and `usable` accepts the version; else None. `accepted(origin, made)`, when given, must
    take the apps drive the note names, and the time the copy was made, too."""
    note = read(copy.with_name(copy.name + '.json'), NOTE_LIMIT)
    version = note.get('immich_version')
    if note.get('format') != NOTE_FORMAT or not isinstance(version, str) or not usable(version):
        return None
    if accepted and not accepted(note.get('origin'), made_at(copy.name).timestamp()):
        return None
    return version if own_path(copy) and sha256_file(copy) == note.get('sha256') else None


def newest_in(folder, usable, accepted=None):
    """The newest copy in `folder` that can be trusted (Copy), or None. `accepted`: as for
    version_noted."""
    if not folder.is_dir():
        return None
    latest = dt.datetime.now(dt.timezone.utc) + CLOCK_WRONG
    dated = [(made_at(copy.name), copy) for copy in folder.iterdir()]
    for made, copy in sorted(((made, copy) for made, copy in dated if made and made <= latest), reverse=True):
        version = version_noted(copy, usable, accepted)
        if version:
            return Copy(version, made, copy)
    return None


def newest_on_usb(config, usable, accepted=None):
    """newest_in the USB backup drive the settings name, which is only read."""
    from modules.capacity import look_on_usb

    def look(root):
        found = newest_in(root / FOLDER, usable, accepted)
        return found and found._replace(path=found.path.relative_to(root), on_usb=True)

    photos = config.get('photos') or {}
    return look_on_usb(photos.get('external_backup_uuid', ''), photos.get('external_backup_fstype', 'ext4'), look)


def newest(config, usable, accepted=None):
    """The newest copy on the media drive, else on the USB backup drive (Copy); None without
    one, or when a drive can't be read. `accepted`: as for version_noted."""
    try:
        found = newest_in(Path(config['media_mount']) / 'backups' / FOLDER, usable, accepted)
    except OSError:
        found = None
    return found or newest_on_usb(config, usable, accepted)
