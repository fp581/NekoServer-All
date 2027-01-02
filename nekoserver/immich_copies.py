"""The copies of Immich's database, for a rebuilt server. The version of the newest one: a copy
goes back only into the Immich version that made it, and that version can be chosen only
before Immich is installed (modules/photos.py immich_release). And the copy of an earlier
Immich that a new, empty one does not show (earlier_left)."""

import datetime as dt
from pathlib import Path
import re
import subprocess
from typing import NamedTuple

import backup_origin
from backup_origin import own_path, read
import bring_back_journal
from neko_common import sha256_file
from translatable import filled, technical

IMMICH_DATABASE = 'database'  # its database's service in Immich's Compose file
FOLDER = 'immich-database'  # on the USB backup drive, and in backups/ on the media drive (backup.rs)
COPY = re.compile(r'immich-(\d{8}T\d{6})Z\.sql', re.ASCII)
STAMP = '%Y%m%dT%H%M%S'
NOTE_FORMAT = 'neko-immich-dump-v1'
NOTE_LIMIT = 64_000
CLOCK_WRONG = dt.timedelta(days=1)  # a copy dated further ahead was made while the clock was wrong
# When an Immich was set up: it writes a row with the time into this table at its first start, and
# one at each new version. The oldest time tells one Immich's database from another's, also after
# a copy was loaded by hand.
FIRST_START = 'SELECT min("createdAt") FROM version_history'
ASK_FIRST_START = f"psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -At -c '{FIRST_START}'"
VERSION_ROWS = re.compile(rb'COPY public\.version_history \(')  # where the table's rows begin in a copy
END_OF_ROWS = b'\\.\n'
# "2026-12-20 02:00:00.123+00": a time as Postgres writes it, with its zone's hours (and minutes).
WRITTEN_TIME = re.compile(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d\d):?(\d\d)?', re.ASCII)
EARLIER_LEFT = (
    "Immich: the media drive also holds a copy of your earlier Immich's database, from {day}, made by Immich {version}. "
    'The Immich here is a new one, so it does not show your earlier photos, albums and people yet. Photo files that a '
    'restore brought back are in {files}. {next} What you add to Immich until then is not in the earlier one. '
    'To put it back by hand, follow "Rebuild Immich from the USB drive" in RECOVERY.md from step 3, with this copy: {copy} '
    '. If you do not need the copy, press "Delete old backups" on the dashboard\'s Backups page.'
)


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


def oldest_time(text):
    """The oldest of the times in `text`, as Postgres writes them; None without one."""
    found = (''.join((when, hours, minutes or '00')) for when, hours, minutes in WRITTEN_TIME.findall(text))
    return min((dt.datetime.strptime(when, '%Y-%m-%d %H:%M:%S%z') for when in found), default=None)


def running_since(base, run):
    """When the running Immich was set up, or None when its database does not say. `base`: Docker
    Compose for Immich's project."""
    asked = [*base, 'exec', '-T', IMMICH_DATABASE, 'sh', '-c', ASK_FIRST_START]
    try:
        done = run(asked, capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return None
    return oldest_time(done.stdout or '') if done.returncode == 0 else None


def copy_since(copy):
    """When the Immich of the database copy `copy` was set up, or None when it does not say."""
    try:
        with open(copy, 'rb') as lines:
            if not any(map(VERSION_ROWS.match, lines)):
                return None
            rows = list(iter(lambda: next(lines, END_OF_ROWS), END_OF_ROWS))
    except OSError:
        return None
    return oldest_time(b''.join(rows).decode(errors='replace'))


def from_before(config):
    """(copy, its note, when it was made) of the copies on the media drive made with an earlier apps
    drive and not yet given up by the owner, newest first. Until the first backup on a new
    drive has written its id, every copy there is from an earlier one."""
    folder = Path(config['media_mount']) / 'backups' / FOLDER
    if not folder.is_dir():
        return []
    now = backup_origin.apps_now(config)
    _, given_up = backup_origin.released(config, 'immich')
    found = []
    for copy in folder.iterdir():
        made = made_at(copy.name)
        note = read(copy.with_name(copy.name + '.json'), NOTE_LIMIT)
        if made is None or note.get('format') != NOTE_FORMAT:
            continue
        recorded = note.get('origin')
        origin = backup_origin.origin_of(recorded, made.timestamp(), now) if now else recorded or backup_origin.EARLIER
        if not (now and origin == now[0]) and origin not in given_up:
            found.append((copy, note, made))
    return sorted(found, key=lambda row: row[2], reverse=True)


def earlier_left(config, base, files, log, run=subprocess.run):
    """Says that the media drive holds a database copy of an earlier Immich than the running one, as
    when a Family Nest answered only after setup had installed a new one: its photos are in
    `files`, but Immich shows none of them. Not once the copy was loaded by hand (the running
    Immich is then the earlier one)."""
    about = bring_back_journal.about_earlier(config, bring_back_journal.IMMICH)
    copies = from_before(config) if about else []
    running = running_since(base, run) if copies else None
    if running is None:
        return
    for copy, note, made in copies:
        since = copy_since(copy)
        if since is not None and since < running:
            log(
                filled(
                    EARLIER_LEFT,
                    day=made.date().isoformat(),
                    version=technical(str(note.get('immich_version'))),
                    files=technical(str(files)),
                    next=about,
                    copy=technical(str(copy)),
                )
            )
            return
