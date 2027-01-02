"""Files put back from a backup straight into the folder an app uses, on a server built again:
Immich's photos (photo_restore.py) and Nextcloud's files (nextcloud_anew.py).

The files there were at the last backup, each checked against its checksum. A file that is there
already is never written over, and each one gets its name only once it is whole, so a run cut off
after hours is finished by the next one without copying anything twice."""

import contextlib
from dataclasses import dataclass, field
import os
import subprocess
import time
from typing import NamedTuple

import saved_files
from bring_back_journal import BEGAN
from neko_common import BackupDamaged, Destination, copy_checked_into, ensure_room, ledger_dates, read_ledger
from still_working import said_while
from translatable import filled, size_words

PART_FILE = '.nekoserver-part'  # the file being copied, in its folder, until it is whole
# The files' list and the database copy of one weekly backup are made within this many seconds.
SAME_RUN = 86400
# More files than this that can't be read, anywhere on the drive: it is failing, not only worn in a spot.
MOST_UNREADABLE = 20
# Bytes read to see whether the drive still gives any. A smaller file may be kept in memory with its name.
PROBE = 4096
REPORTS = 'reports'  # the folder on the apps drive that the lists of lost files are in
CHECK_EVERY = 200  # files between two looks at whether the drive they go to is still the same one


PROBED = 10  # files tried, spread over the ones that are left, while none was read yet
ASK_SECONDS = 30
DRIVE_GONE = (
    "the drive with the backup can't be read any more. Check its cable and that it is connected. What was brought back so "
    'far stays, and the next try goes on from there'
)
DRIVE_FAILED = (
    'the drive with the backup gives no file any more. Check its cable and that it is connected. What was brought back so '
    'far stays, and the next try goes on from there. If that does not help, connect another backup of these files, or '
    'clone the whole drive to a new one, then try again'
)
DRIVE_FAILING = (
    "the drive with the backup is failing: {count} files on it can't be read. All the others are back and stay. Connect "
    'another backup of these files if you have one. Otherwise clone the whole drive to a new one soon, before more is '
    'lost. Then try again'
)
DRIVE_UNLISTED = (
    "the drive with the backup is failing: some of its folders can't be read, so setup can't tell every file that is "
    'missing. All that could be read is back and stays. Connect another backup of these files if you have one. Otherwise '
    'clone the whole drive to a new one soon, before more is lost. Then try again'
)
DRIVE_DROPS = (
    'the drive with the backup switches itself off each time setup reads certain files. All the others that could be read '
    'are back and stay. Connect another backup of these files if you have one. Otherwise clone the whole drive to a new '
    'one. Then try again'
)
# In the journal, for each backup (its `place`): {'drive': which one, 'files': {path: how often that
# drive stopped while it was read}}.
STOPPED_AT = 'stopped_at'
TWICE = 2  # so often, and the file is left alone


class Unreadable(Exception):
    """A saved copy the backup's drive can't read: a bad spot on it."""


class DriveFailing(RuntimeError):
    """The backup's drive could not read too many files, and no other backup gave them."""


class Words(NamedTuple):
    """What a restore says: what needs the room, that it started, and that it goes on."""

    what: str
    started: str
    still: str


@dataclass
class Copying:
    """One backup's part of the work: how far it is, and what it could not give."""

    total: int = 0
    whole: int = 0
    done: int = 0
    size: int = 0
    lost: list = field(default_factory=list)  # paths in the folder they go to
    unreadable: list = field(default_factory=list)  # those of them the drive could not read
    encrypted: list = field(default_factory=list)  # the paths of those Nextcloud had encrypted
    stopped: RuntimeError | None = None  # why the drive could give nothing more
    unlisted: RuntimeError | None = None  # why not every file it holds is known

    def said(self, still):
        return filled(still, done=self.done, total=self.total, size=size_words(self.size), whole=size_words(self.whole))


def checksums(root):
    """The checksums the backup recorded; none when its list of them is damaged, as the list of a
    backup's files has its own."""
    try:
        return read_ledger(root)
    except (OSError, RuntimeError):
        return {}


def dates_of(root):
    """When each original was last changed; none when the list of them can't be read."""
    try:
        return ledger_dates(root)
    except OSError:
        return {}


class Encrypted(Exception):
    """A saved copy that Nextcloud itself encrypted: no backup holds the keys."""


class Source:
    """The backup's drive as the files are read from it: it tells a bad spot, which costs the files
    on it, from a drive that has stopped. That drive may still be mounted and answer from memory,
    so it is asked for a file that must come from the drive itself."""

    def __init__(self, root):
        self.root, self.device = root, os.stat(root).st_dev
        self.gave = False  # a file of it could be read
        self.good = None  # ... one that is big enough to be asked for again

    def was_read(self, copy, size):
        self.gave = True
        if size >= PROBE:
            self.good = copy

    def there(self):
        """The drive is still open where it was: once it is closed, its folder is empty or gone."""
        try:
            return os.stat(self.root).st_dev == self.device
        except OSError:
            return False

    def answers(self, left):
        """The drive still gives a file. `left`: the saved copies still to be read."""
        return any(map(can_be_read, [self.good] if self.good else spread(left, PROBED)))


def spread(rows, count):
    """Up to `count` of `rows`, evenly apart, the last one among them."""
    count = min(count, len(rows))
    return [rows[(place + 1) * len(rows) // count - 1] for place in range(count)]


def can_be_read(copy):
    """The saved copy's beginning comes from the drive, not from what Linux kept of it in memory."""
    try:
        with readable():
            raw = copy.open('rb')
        with raw:
            os.posix_fadvise(raw.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            Reading(raw).read(PROBE)
    except Unreadable:
        return False
    return True


def drive_of(root):
    """Which drive `root` is on, by its serial number; '' when that can't be told."""

    def said(*asked):
        done = subprocess.run(asked, capture_output=True, text=True, timeout=ASK_SECONDS, check=False)
        return done.stdout.split()

    try:
        source = said('findmnt', '-n', '-v', '-o', 'SOURCE', '--target', str(root))
        return ' '.join(said('lsblk', '-s', '-n', '-o', 'SERIAL', *source[:1])) if source else ''
    except (OSError, subprocess.SubprocessError):
        return ''


class Stops:
    """The files at which a backup's drive stopped, as some USB enclosures switch off at a bad spot:
    without this, every try would stop at the same file."""

    def __init__(self, journal, place, root):
        self.journal, self.place, self.drive = journal, place, drive_of(root)
        kept = (journal.fact(STOPPED_AT) or {}).get(place) or {}
        # Another drive, a clone say, may give them.
        self.files = dict(kept.get('files') or {}) if kept.get('drive') == self.drive else {}

    def in_order(self, rows):
        """(the files to read, the paths to leave alone): one at which the drive stopped once comes
        last, as the drive may stop again."""
        rows = list(rows)
        times = {str(row[1]): self.files.get(str(row[1]), 0) for row in rows}
        wanted = [row for row in rows if times[str(row[1])] < TWICE]
        return sorted(wanted, key=lambda row: times[str(row[1])]), [path for path, n in times.items() if n >= TWICE]

    def at(self, path, more):
        """The drive stopped at `path`. Why the restore stops, or None when it stopped there before
        and nothing else is left to read (`more`: whether there is)."""
        self.files[path] = self.files.get(path, 0) + 1
        kept = self.journal.fact(STOPPED_AT) or {}
        row = {'drive': self.drive, 'files': self.files}
        self.journal.note(**{STOPPED_AT: {**kept, self.place: row}})
        if self.files[path] < TWICE:
            return RuntimeError(DRIVE_GONE)
        return DriveFailing(DRIVE_DROPS) if more else None


class Reading:
    """An open saved copy, whose errors are Unreadable: an error in writing stays an OSError."""

    def __init__(self, raw):
        self.raw = raw

    def read(self, size):
        with readable():
            return self.raw.read(size)


class FirstLooked(Reading):
    """Reading, which refuses a copy that Nextcloud encrypted (Encrypted)."""

    looked = False

    def read(self, size):
        part = super().read(size)
        if not self.looked and part.startswith(saved_files.ENCRYPTED_START):
            raise Encrypted
        self.looked = True
        return part


@contextlib.contextmanager
def readable():
    try:
        yield
    except OSError as exc:
        raise Unreadable from exc


def size_of(copy):
    """The saved copy's size; 0 when even that can't be read (its copying then says so)."""
    try:
        with readable():
            return copy.stat().st_size
    except Unreadable:
        return 0


def last_list(journal, made=None):
    """How new a list of a backup's files may be, to be one of the old server's (seconds): from
    before its restore began, as the jobs of this server list only what is back so far. `made`:
    given when an app here is replaced, and lists of its files may be older than that: when the old
    database copy was made."""
    began = journal.fact(BEGAN)
    if began is None:  # a record of an earlier release
        began = time.time()
        journal.note(**{BEGAN: began})
    return began if made is None else min(began, made + SAME_RUN)


def files_at_last_backup(root, sources, until):
    """([(saved copy, its path where it goes, checksum or None)], [paths no saved copy holds], [files
    and folders that can't be read, where no list tells what is in them]) of
    the backup at `root`: the files its newest list names. When the last backup has no list that
    can be read, the newest version of everything it ever saved, as that one may hold files no
    list names. `sources`: [(the folder's name where it goes, the folder in the backup)].
    `until`: a list made after that time is of this server's files, and is not the one (last_list)."""
    sums = checksums(root)
    try:
        listed = saved_files.inventories(root)
    except OSError:
        listed = []
    fitting = [row for row in listed if saved_files.list_time(row[0]) <= until]
    if fitting and (len(fitting) < len(listed) or saved_files.list_gap(root, listed) is None):
        files = saved_files.read_inventory(fitting[0][0])
        if files == {}:  # the files folder was empty at that backup; one that can't be read is no reason to go back
            older = saved_files.newest_with_files(fitting)
            files = older and saved_files.read_inventory(older[0])
        if files:
            found, missing, _ = saved_files.listed_versions(sources, root, files, sums, reads=False)
            return found, missing, []
    unread = []
    newest = saved_files.latest_versions(sources, unread)
    rows = [(copy, target, sums.get(copy.relative_to(root).as_posix())) for copy, target, _, _ in newest]
    return rows, [], [path.relative_to(root).as_posix() for path in unread]


def bring_from(root, sources, folder, words, log, until, stops):
    """Every file of the backup at `root` that `folder` lacks, copied into it (`sources`, `until`:
    as for files_at_last_backup; `stops`: Stops). Returns the Copying, with what this
    backup could not give: all that was left, when its drive gave nothing more (`stopped`)."""
    try:
        source = Source(root)
    except OSError:
        return Copying(unlisted=DriveFailing(DRIVE_UNLISTED))
    rows, work = prepared(source, sources, folder, until, stops)
    if not rows:
        return work
    ensure_room(folder, work.whole, words.what)
    log(words.started)
    target = Destination(folder)
    try:
        with said_while(log, lambda: work.said(words.still)):
            copied(source, rows, target, work, stops)
    finally:
        target.close()
    os.sync()  # every new name is on the drive before the journal says the files are back
    return work


def prepared(source, sources, folder, until, stops):
    """([((saved copy, path, checksum), size) of the files to copy], the Copying with what the backup
    is known not to give). As for bring_from."""
    found, missing, unread = files_at_last_backup(source.root, sources, until)
    clear_parts(folder, {path.parent for _, path, _ in found})
    left, left_alone = stops.in_order(row for row in found if not os.path.lexists(folder / row[1]))
    sizes = [size_of(copy) for copy, _, _ in left]
    work = Copying(total=len(left), whole=sum(sizes), unreadable=left_alone)
    work.lost += [path for path in missing if not os.path.lexists(folder / path)] + unread + left_alone
    if unread:
        work.unlisted = DriveFailing(DRIVE_UNLISTED)
    if not source.there():
        work.unlisted = RuntimeError(DRIVE_GONE)  # what it seemed to lack may be there
        return [], work
    return list(zip(left, sizes)), work


def copied(source, rows, target, work, stops):
    """Each of `rows` ((saved copy, path, checksum), size) copied to `target`, and counted in `work`,
    until the drive stops."""
    dates = dates_of(source.root)
    failing = None  # the first of the files in a row, up to now, that could not be read
    for place, ((copy, path, expected), size) in enumerate(rows, 1):
        if work.done % CHECK_EVERY == 0:
            target.check(work.done)
        changed = dates.get(copy.relative_to(source.root).as_posix())
        if copied_one((copy, target, path, expected, changed), work):
            source.was_read(copy, size)
            failing = None
        else:
            failing = failing or str(path)
            rest = [row for row, _ in rows[place:]]
            if not source.answers([row[0] for row in rest]):
                # A drive can stop a moment after the file it stopped for.
                why = stops.at(failing, bool(rest) or failing != str(path))
                left_unread(work, rest, why, source.gave)
                return
        work.done, work.size = work.done + 1, work.size + size


def left_unread(work, rest, why, gave):
    """The drive stopped, with `rest` still to be read. `why`: as Stops.at has it. When the drive
    `gave` nothing at all, another try may get nothing either, so the person can choose."""
    work.stopped = why if gave or not why else DriveFailing(DRIVE_FAILED)
    work.lost += [str(row[1]) for row in rest]


def copied_one(file, work):
    """One file copied (`file`: as put takes it), or counted in `work` as what it is. False when the
    drive could not read it."""
    path = file[2]
    try:
        put(*file)
    except BackupDamaged:
        work.lost.append(str(path))
    except Encrypted:
        work.encrypted.append(path)
    except Unreadable:
        work.lost.append(str(path))
        work.unreadable.append(str(path))
        return False
    return True


def must_be_whole(folder, works):
    """DriveFailing when a backup's drive stopped giving files, or could not read too many, and
    `folder` still lacks them as no other backup gave them (`works`: what bring_from returned for
    each)."""

    def still_missing(paths):
        return [path for path in paths if not os.path.lexists(folder / path)]

    for work in works:
        if work.unlisted:
            raise work.unlisted
        if work.stopped and still_missing(work.lost):
            raise work.stopped
        unreadable = still_missing(work.unreadable)
        if len(unreadable) > MOST_UNREADABLE:
            raise DriveFailing(filled(DRIVE_FAILING, count=len(unreadable)))


def clear_parts(folder, inside):
    """The unfinished file a run that was cut off left in one of the folders in `folder`."""
    for part in inside:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            os.unlink(folder / part / PART_FILE)


def put(copy, target, path, expected, changed):
    """One file in its place (`target`: the open folder of them all): written beside its name,
    checked, and only then given it. `changed`: when the original was last changed."""
    folder = target.folder(path.parent.parts)
    try:
        try:
            with readable():
                raw = copy.open('rb')
            with raw:
                copy_checked_into(FirstLooked(raw), folder, PART_FILE, expected, copy)
            saved_files.original_date(PART_FILE, folder, changed)
            # Never over a file that came there meanwhile: a link fails where a name exists.
            with contextlib.suppress(FileExistsError):
                os.link(PART_FILE, path.name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(PART_FILE, dir_fd=folder)
    finally:
        os.close(folder)


def write_names(listed, lost):
    """The names of the files no backup could give, in the private file `listed`; none, no file."""
    if not lost:
        listed.unlink(missing_ok=True)
        return
    listed.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    listed.write_text('\n'.join(lost) + '\n')
    listed.chmod(0o600)


def names_in(config, name):
    """How many names write_names left in `name` on the apps drive. Only a file of the folder that
    setup writes its reports to is read: 0 for one that leads elsewhere, over a link say."""
    data = os.path.realpath(config['data_mount'])
    reports = os.path.join(data, REPORTS) + os.sep
    listed = os.path.realpath(os.path.join(data, name))
    if not listed.startswith(reports):
        return 0
    try:
        with open(listed, encoding='utf-8') as names:
            return len(names.read().splitlines())
    except OSError:
        return 0
