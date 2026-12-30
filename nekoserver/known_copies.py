"""Which copies of one kind of files NekoServer knows of, for the words said before a delete.

Nothing here is a promise. A backup on a connected drive is looked for there, now, by its
name and date ("checked"); one on the USB backup drive, in a Family Nest or on backup cards
is known only from its last finished run, and is said so. No backup's content is read."""

import datetime as dt
import re
from pathlib import Path

from neko_common import SHARED, drive_away, drive_folder, json_object
from readiness import day
from translatable import as_given, filled

# Where a copy is (`where`): each has its own sentence.
ARCHIVE, MUSIC_BACKUP, USB, CARDS, NEST = 'archive', 'music', 'usb', 'cards', 'nest'
# The kinds each place holds. Films and shows are in none of them (backup_plan.py not_copied).
HOLDS = {
    ARCHIVE: ('photos',),
    MUSIC_BACKUP: ('music',),
    USB: ('photos', 'cloud'),
    CARDS: ('photos', 'cloud'),
}
# The list of one night of the music backup: "<microseconds>-<process>..." (backup_here.rs numbered_made).
MUSIC_NIGHT = re.compile(r'(\d{16})-.+', re.ASCII)
MUSIC_NIGHTS = 'backups/music/snapshots'
ARCHIVE_FOLDER = 'photos/archive'
# The archive's own record of its runs (inventory.rs LAST_RUN), and its time's format.
ARCHIVE_RUN, ARCHIVE_TIME = '.neko-inventory/last-run.json', '%Y%m%dT%H%M%SZ'
USB_REPORT = 'reports/jobs/external.json'
BY_UUID = Path('/dev/disk/by-uuid')

WORDS = {
    ARCHIVE: 'on {drive}, the copy of {day}',
    MUSIC_BACKUP: 'on {drive}, the music backup of {day}',
    USB: 'on the USB backup drive, last copied on {day}',
    CARDS: 'on your backup cards, last copied on {day}',
    NEST: 'in the Family Nest of {name}, last copied on {day}',
}
NOT_CONNECTED = ' (it is not connected, so NekoServer cannot check it now)'
NOT_CHECKED = ' (NekoServer has not checked it now)'
# A nest keeps a number of backups, never all of them (nest/host.rs, the clean-up of old backups).
IN_TIME = ' (backups there are deleted in time, so bring back what you need soon)'
SAME_DRIVE = ' (it is on this same drive)'


def moment(seconds):
    """A time as the server's own clock says it, or None for what is no time."""
    try:
        return dt.datetime.fromtimestamp(float(seconds)) if float(seconds) > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def backups_place(config):
    return (config.get('locations') or {}).get('backups', 'media')


def on_backups_drive(config, folder):
    """`folder` on the drive the backups are on, or None while that drive is not connected."""
    place = backups_place(config)
    return None if drive_away(config, place) else Path(drive_folder(config, place)) / folder


def archive_copy(config):
    """When the photo archive was last copied to, by its own record; None without one."""
    folder = on_backups_drive(config, ARCHIVE_FOLDER)
    try:
        return folder and dt.datetime.strptime(json_object(folder / ARCHIVE_RUN)['at'], ARCHIVE_TIME).replace(
            tzinfo=dt.timezone.utc
        ).astimezone().replace(tzinfo=None)
    except (KeyError, TypeError, ValueError, OSError):
        return None


def music_copy(config):
    """When the newest night of the music backup was made; None without one."""
    folder = on_backups_drive(config, MUSIC_NIGHTS)
    try:
        nights = [MUSIC_NIGHT.fullmatch(entry.name) for entry in folder.iterdir()] if folder else []
    except OSError:
        return None
    return moment(max((int(found[1]) for found in nights if found), default=0) / 1e6)


def usb_copy(config):
    return moment(json_object(Path(config['data_mount']) / USB_REPORT).get('last_success'))


def cards_copy(config):
    facts = SHARED['cards']
    shown = json_object(Path(config['data_mount']) / facts['folder'] / facts['status'])
    return moment((shown.get('set') or {}).get('last_write_at'))


def usb_connected(config):
    uuid = (config.get('photos') or {}).get('external_backup_uuid')
    return bool(uuid) and (BY_UUID / uuid).exists()


def nest_copies(config, folder):
    """[(whose nest it is, when)]: for each nest this server is paired with, its newest backup
    that has `folder` in it."""
    root = Path(config['data_mount']) / SHARED['nest']['folder']
    found = []
    for pairing in sorted((root / 'private').glob('client*.json')):
        points = json_object(root / pairing.stem / 'snapshots.json').get('snapshots')
        times = [
            point.get('time')
            for point in (points if isinstance(points, list) else [])
            if isinstance(point, dict)
            and point.get('future') is not True
            and any(Path(folder).is_relative_to(str(path)) for path in point.get('paths') or [])
        ]
        at = nest_time(max((t for t in times if isinstance(t, str)), default=''))
        if at:
            found.append((json_object(pairing).get('from') or '', at))
    return found


def nest_time(text):
    """restic's time of a backup (up to nanoseconds, which Python 3.11 does not read)."""
    try:
        return dt.datetime.fromisoformat(re.sub(r'(\.\d{6})\d+', r'\1', text)).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


READ = {ARCHIVE: archive_copy, MUSIC_BACKUP: music_copy, USB: usb_copy, CARDS: cards_copy}
CHECKED_NOW = (ARCHIVE, MUSIC_BACKUP)


def copies_of(config, kind, place, folder, place_words):
    """[{'where', 'at', 'checked', 'words'}] of the copies of `kind` NekoServer knows of.
    `place`: the drive the files are on, `folder`: their folder there."""
    found = []
    for where, kinds in HOLDS.items():
        at = READ[where](config) if kind in kinds else None
        if at is None:
            continue
        checked = where in CHECKED_NOW
        words = filled(WORDS[where], drive=place_words(backups_place(config)), day=day(at))
        if checked:
            words += SAME_DRIVE if backups_place(config) == place else ''
        elif where == USB and not usb_connected(config):
            words += NOT_CONNECTED
        else:
            words += NOT_CHECKED
        found.append({'where': where, 'at': at.timestamp(), 'checked': checked, 'words': words})
    for name, at in nest_copies(config, folder):
        words = filled(WORDS[NEST], name=as_given(name), day=day(at)) + IN_TIME
        found.append({'where': NEST, 'at': at.timestamp(), 'checked': False, 'words': words})
    return found
