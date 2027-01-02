"""The saved copies in a weekly backup of files (the photo copy on the media drive, the USB
backup drive), read for a restore: which files there were at a backup, which saved copy holds
each one's content, and which of several versions is the current one.

It only reads. The recovery menu (recovery_wizard.py) restores with it into a new folder, and
setup puts a rebuilt server's photos and Nextcloud files back with it (photo_restore.py,
nextcloud_anew.py)."""

import contextlib
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import re
import stat
import zlib

from neko_common import backup_files, latest_note, saved_names, saved_versions, sha256_file, valid_ledger_path
from neko_restore import read_at_most

MEDIA_DRIVE, USB_DRIVE = 'the media drive', 'the USB backup drive'  # as a sentence names them
ORIGINALS = ('upload', 'library')  # Immich's own folders that hold the originals
SHOWN = '%Y-%m-%d %H:%M %Z'  # a backup's date, as a person is shown it


def original_date(name, folder, changed):
    """Give the restored file `name` (in the open `folder`, or a path when None) the date
    its original was last changed (`changed`, ns; None: not noted, the file keeps the
    time of the restore). A drive that can't hold that date leaves the file as it is."""
    if changed is not None:
        with contextlib.suppress(OSError, OverflowError):
            os.utime(name, ns=(changed, changed), dir_fd=folder, follow_symlinks=False)


# The weekly backup never overwrites: the first copy keeps the file's own name, and
# each later edit is kept beside it as name.neko-<UTC time the backup saw it>[-n].ext.
# So the dated copies are the NEWER versions.
# A name that ends in a dot ("notes.") keeps it: its versions are notes.neko-<date>. (an
# empty extension, not none).
VERSIONED = re.compile(r'^(?P<stem>.+)\.neko-(?P<stamp>\d{8}T\d{6}Z)(?:-(?P<n>\d+))?(?:\.(?P<ext>[^.]*))?$')


def own_name(match):
    """The name a dated version belongs to: its stem and its extension (an empty one
    kept: notes. stays notes.)."""
    return match['stem'] + ('' if match['ext'] is None else '.' + match['ext'])


class Versions:
    """What a backup folder establishes about its dated copies. A dated name is a version
    of another file only when the backup said so: it records which file each version
    belongs to, and the note naming a file's current copy names one of its versions.
    Anything else, a name that merely looks dated (report.neko-20250101T120000Z.txt saved
    in its own right) or an older version from a backup without that record, is restored
    as a file of its own: two files are never merged into one on a guess, so nothing is
    lost (at worst an older version comes back as an extra file)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.names = saved_names(folder)
        self.recorded = saved_versions(folder)

    def original(self, name, match):
        if name in self.recorded:
            return self.recorded[name]
        guess = self.names.get(match['stem']) or own_name(match)
        return guess if noted_latest(self.folder, guess) == name else None


def live_name(key, root=None):
    """Where the live original of a backup copy is: a dated version
    (photo.neko-20261020T010000Z.jpg) is an earlier state of photo.jpg. With `root` (the
    backup tree) its folder says so; without it, the name alone is taken."""
    path = Path(key)
    record = Versions(Path(root) / path.parent) if root is not None else None
    return str(path.with_name(version_of(path.name, record)[0]))


def version_of(name, record=None):
    """(the file's own name, sort key); the first copy (no date) sorts oldest. `record`:
    what the file's backup folder says about its versions (Versions)."""
    match = VERSIONED.match(name)
    if not match:
        return name, ('', 0)
    if record is None:
        original = own_name(match)
    else:
        original = record.original(name, match)
        if original is None:
            return name, ('', 0)
    return original, (match['stamp'], int(match['n'] or 0))


def readable(stamp):
    try:
        return (
            dt.datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).astimezone().strftime(SHOWN)
        )
    except ValueError:
        return 'first backup'


def noted_latest(folder, original):
    """The saved copy the weekly backup last saw as current (from its note), or None.
    Old backups have no notes; then the newest date wins."""
    try:
        # The note holds the name exactly as the runtime wrote it (backup.rs mark_latest, no
        # newline): taken as it is, not trimmed, so a name that starts or ends with a space
        # stays itself and names the right version.
        name = (folder / latest_note(original)).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    return name if name and '/' not in name else None


def looked_at(path, follow=False):
    """What the file system says of `path` (os.stat_result), or None when nothing is there. Only
    "not found" means that: any other error, as of a drive that fails, is raised. (Path.is_file
    and is_dir say False for it from Python 3.14 on.)"""
    try:
        return os.stat(path) if follow else os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def is_folder(path, follow=False):
    found = looked_at(path, follow)
    return found is not None and stat.S_ISDIR(found.st_mode)


def version_groups(sources, unread=None):
    """{path in the restore: [(sort key, saved copy, the file's own name)]}: every saved
    copy of each file, its first copy and its dated versions together. `unread`: as for
    backup_files."""
    groups, names = {}, {}
    for name, source in sources:
        try:
            if not is_folder(source, follow=True):
                continue
        except OSError:
            if unread is None:
                raise
            unread.append(Path(source))
            continue
        for path, _ in backup_files(source, unread=unread):
            if path.parent not in names:
                names[path.parent] = Versions(path.parent)
            original, key = version_of(path.name, names[path.parent])
            groups.setdefault(Path(name) / path.parent.relative_to(source) / original, []).append((key, path, original))
    return groups


def latest_versions(sources, unread=None):
    """[(source file, path in the restore, date of that version, how many versions)]:
    the current version of every file, restored under the file's own name. `unread`: as for
    backup_files."""
    groups = version_groups(sources, unread)
    chosen = []
    for target, found in groups.items():
        found.sort()
        key, path, original = found[-1]
        noted = noted_latest(path.parent, original) if len(found) > 1 else None
        for candidate in found:
            if candidate[1].name == noted:
                key, path, _ = candidate
        chosen.append((path, target, readable(key[0]) if key[0] else 'first backup', len(found)))
    return chosen


# Each weekly copy that finishes writes which files you had then (their path in the
# backup and the saved copy holding each one's content then), as
# .neko-inventory/<UTC time>.json.gz at the backup's root (runtime inventory.rs). In
# format v2 each entry also has that content's SHA-256 (v1 has none): a saved copy can be
# moved later (into neko-replaced, when a file became a folder) and a new file can take
# its old name, so the checksum, not the name, says which content the list meant.
INVENTORY_DIR = '.neko-inventory'
INVENTORY_NAME = re.compile(r'^(\d{8}T\d{6}Z)(?:-(\d{1,9}))?\.json\.gz$')
INVENTORY_LIMIT = 1 << 30  # unpacked; a list this big is not trusted


def inventories(root):
    """[(path, date)] of a backup's lists of the files you had, newest first."""
    folder = Path(root) / INVENTORY_DIR
    found = []
    if is_folder(folder):
        for path in folder.iterdir():
            match = INVENTORY_NAME.match(path.name)
            if match and stat.S_ISREG(os.lstat(path).st_mode):
                found.append(((match[1], int(match[2] or 0)), path))
    return [(path, readable(key[0])) for key, path in sorted(found, reverse=True)]


LAST_RUN = 'last-run.json'  # which list stands for the newest run (runtime inventory.rs LAST_RUN)
STAMP = re.compile(r'^\d{8}T\d{6}Z$')


def last_run(root, listed):
    """(the date of the newest backup run, whether the newest list covers it) as that run's
    note says, or None for a backup with no note that can be read (an old one)."""
    note = Path(root) / INVENTORY_DIR / LAST_RUN
    try:
        value = json.loads(note.read_text()) if note.is_file() and not note.is_symlink() else None
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict) or value.get('format') != 'neko-last-run-v1':
        return None
    at = value.get('at')
    if not isinstance(at, str) or not STAMP.match(at):
        return None
    newest = listed[0][0].name if listed else None
    covered = newest is not None and value.get('state', 'complete') == 'complete' and value.get('list') == newest
    return readable(at), covered


def list_gap(root, listed):
    """The date of the newest backup run when the newest list does not cover it (that
    run was cut off part-way, or its list could not be written: its note still says
    "pending"), else None. An old backup with no note: its newest list is taken as its
    newest run."""
    date, covered = last_run(root, listed) or (None, True)
    return None if covered else date


def dated_by_last_run(root, listed):
    """`listed` with the newest list dated by the newest run it covers: a run that finds the
    files of the list before it writes no new one, and is the last backup all the same."""
    date, covered = last_run(root, listed) or (None, False)
    return [(listed[0][0], date), *listed[1:]] if covered else listed


INVENTORY_FORMATS = ('neko-inventory-v1', 'neko-inventory-v2')
SHA256 = re.compile(r'^[0-9a-f]{64}$')


def inventory_entry(value):
    """(saved copy's name, its SHA-256 or None for a v1 list) of one list entry, or None
    when the entry is not one NekoServer writes."""
    if isinstance(value, str):
        copy, sha = value, None
    elif isinstance(value, dict) and isinstance(value.get('sha256'), str) and SHA256.match(value['sha256']):
        copy, sha = value.get('copy'), value['sha256']
    else:
        return None
    if not isinstance(copy, str) or not valid_ledger_path(copy) or '/' in copy:
        return None
    return copy, sha


def read_inventory(path):
    """{path in the backup: (name of the saved copy beside it, its SHA-256 or None)}, or
    None when the list is missing, damaged or of an unknown kind (then nothing is
    restored from it). A v2 list's entries all have a checksum; a v1 list's have none."""
    try:
        with gzip.open(path, 'rb') as stream:
            raw = read_at_most(stream, INVENTORY_LIMIT)
        value = json.loads(raw) if len(raw) <= INVENTORY_LIMIT else None
    except (OSError, EOFError, ValueError, zlib.error):
        return None
    kind = value.get('format') if isinstance(value, dict) else None
    files = value.get('files') if kind in INVENTORY_FORMATS else None
    if not isinstance(files, dict):
        return None
    out = {}
    for key, raw in files.items():
        entry = inventory_entry(raw)
        if not valid_ledger_path(key) or entry is None or (entry[1] is None) != (kind == 'neko-inventory-v1'):
            return None
        out[key] = entry
    return out


def plain_file(root, key):
    """A regular file at `key` under `root`, reached without following any link. OSError when that
    can't be read."""
    path, found = Path(root), None
    for part in key.split('/'):
        path = path / part
        found = looked_at(path)
        if found is None or stat.S_ISLNK(found.st_mode):
            return False
    return stat.S_ISREG(found.st_mode)


REPLACED = 'neko-replaced'  # <user>/neko-replaced/<when>/<path in files> (runtime backup.rs)


def replaced_since(key, sums):
    """A Nextcloud file (<user>/files/<path>) whose place was taken over by a folder, or
    one of whose folders was once a file: the backup moved what stood in the way into
    <user>/neko-replaced/<when>/, so a name in an old list may now hold other content."""
    user, _, rest = key.partition('/')
    if not rest.startswith('files/'):
        return False
    inside = rest[len('files/') :]
    aside = re.compile(re.escape(user) + '/' + REPLACED + r'/[^/]+/(.+)$')
    for saved in sums:
        moved = aside.match(saved)
        if moved and (moved[1] == inside or moved[1].startswith(inside + '/') or inside.startswith(moved[1] + '/')):
            return True
    return False


class Located:
    """Where the content a list names is now. With its checksum (v2 lists): the
    saved copy beside the file when it still holds that content, else any saved copy the
    checksum list records with that checksum (a copy moved into neko-replaced, say). Never
    a copy whose content differs, even under the same name. `reads`: a
    copy without a recorded checksum is read to tell. Without that, one which may hold it is
    given, also one that can't be read, for a caller whose copying finds that out and says so."""

    def __init__(self, root, sums, reads=True):
        self.root, self.sums, self.reads = Path(root), sums, reads
        self.by_sum = {}
        for key, sha in sums.items():
            self.by_sum.setdefault(sha, []).append(key)

    def holds(self, saved, sha):
        """Whether the copy holds that content; None when that can't be told."""
        try:
            if not plain_file(self.root, saved):
                return False
            recorded = self.sums.get(saved)
            if recorded is None and self.reads:
                recorded = sha256_file(self.root / saved)
        except OSError:
            return None
        return None if recorded is None else recorded == sha

    def find(self, key, copy, sha):
        """The saved copy (a path in the backup) holding `sha`, or None."""
        saved = key.rsplit('/', 1)[0] + '/' + copy
        # The same name first (the copy moved aside keeps it), then any other.
        others = sorted(self.by_sum.get(sha, []), key=lambda k: (k.rsplit('/', 1)[-1] != copy, k))
        in_doubt = None
        for place in [saved, *(k for k in others if k != saved)]:
            held = self.holds(place, sha)
            if held:
                return place
            if held is None:
                in_doubt = in_doubt or place
        return None if self.reads else in_doubt

    def there(self, saved):
        """`saved` when a file is there, whatever it holds; else None."""
        try:
            return saved if plain_file(self.root, saved) else None
        except OSError:
            return None if self.reads else saved


def listed_place(located, key, copy, sha):
    """Where one listed file's content is: a saved copy's path in the backup, None when no
    saved copy holds it, or UNCERTAIN (a list without checksums, and a file that changed
    between file and folder since)."""
    if sha is not None:
        return located.find(key, copy, sha)
    if replaced_since(key, located.sums):
        return UNCERTAIN
    return located.there(key.rsplit('/', 1)[0] + '/' + copy)


UNCERTAIN = object()


def listed_versions(sources, root, files, sums=None, reads=True):
    """([(saved copy, path in the restore, checksum or None)], [paths missing from the
    backup], [paths a list without checksums can't place]) for the files an inventory
    lists under the restored folders. `reads`: as for Located."""
    located = Located(root, sums or {}, reads)
    chosen, missing, uncertain = [], [], []
    for name, folder in sources:
        try:
            prefix = Path(folder).relative_to(root).as_posix() + '/'
        except ValueError:
            continue
        for key, (copy, sha) in sorted(files.items()):
            if not key.startswith(prefix):
                continue
            saved = listed_place(located, key, copy, sha)
            if saved is UNCERTAIN:
                uncertain.append(key)
            elif saved is None:
                missing.append(key)
            else:
                chosen.append((Path(root) / saved, Path(name) / key[len(prefix) :], sha))
    return chosen, missing, uncertain


def list_time(path):
    """When a list of the files there were was made, from its name (seconds)."""
    stamp = INVENTORY_NAME.match(path.name)[1]
    return dt.datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).timestamp()


def newest_with_files(listed):
    """The newest list that names any file, when the newest of all names none (the files
    folder was empty at that backup: a new HDD, say, before anything was put back);
    (path, date), else None."""
    if read_inventory(listed[0][0]):
        return None
    return next(((path, date) for path, date in listed[1:] if read_inventory(path)), None)


LOOKED_IN = 5000  # folders looked in for a first file, at most


def holds_a_file(folders):
    """One of these folders holds a file, in it or below. It stops at the first one found; a tree
    of more than LOOKED_IN folders without a file in them is taken to hold some."""
    left = [Path(folder) for folder in folders]
    for _ in range(LOOKED_IN):
        if not left:
            return False
        try:
            with os.scandir(left.pop()) as entries:
                for entry in entries:
                    if entry.is_file(follow_symlinks=False):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        left.append(Path(entry.path))
        except (NotADirectoryError, FileNotFoundError):
            continue
        except OSError:
            return True  # one that can't be read is not called empty
    return True


def holds_photos(base):
    """A photo backup at `base` holds a photo: under the folders a restore takes them from."""
    return holds_a_file(base / name for name in (*ORIGINALS, REPLACED))


def cloud_users(usb):
    """Whose Nextcloud files the backup holds. OSError when that can't be read."""
    folder = Path(usb) / 'nextcloud'
    if not is_folder(folder, follow=True):
        return []
    return sorted(p.name for p in folder.iterdir() if is_folder(p) and is_folder(p / 'files', follow=True))


ENCRYPTED_START = b'HBEGIN:'  # of a file that Nextcloud encrypted


def encrypted_by_nextcloud(folder, sample=200):
    """Nextcloud's server-side encryption starts each file with an "HBEGIN:" header. The
    first `sample` files are read through their open folders (os.fwalk), as the restore
    wrote them: by its whole path, a file deep in long folder names is longer than Linux
    opens (4096 bytes), and the menu stopped with a traceback after the restore."""
    seen = 0
    for _, dirs, names, folder_fd in os.fwalk(folder, follow_symlinks=False):
        dirs.sort()
        for name in sorted(names):
            if seen >= sample:
                return False
            header = encryption_header(name, folder_fd)
            if header is None:
                continue
            seen += 1
            if header:
                return True
    return False


def encryption_header(name, folder_fd):
    """Whether the file `name` in the open folder starts with Nextcloud's "HBEGIN:"; None
    when it is no file to count (a symlink, something else, or one that can't be opened)."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder_fd)
    except OSError:
        return None  # a symlink, or not readable
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        try:
            return os.read(fd, len(ENCRYPTED_START)) == ENCRYPTED_START
        except OSError:
            return False  # a file, counted, that could not be read
    except OSError:
        return None
    finally:
        os.close(fd)
