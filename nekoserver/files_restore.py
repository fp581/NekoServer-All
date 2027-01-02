"""Files put back from a backup straight into the folder an app uses, on a server built again:
Immich's photos (photo_restore.py) and Nextcloud's files (nextcloud_anew.py).

The files there were at the last backup, each checked against its checksum. A file that is there
already is never written over, and each one gets its name only once it is whole, so a run cut off
after hours is finished by the next one without copying anything twice."""

import contextlib
from dataclasses import dataclass, field
import os
from pathlib import Path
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
PROBE = 4096  # bytes read to see whether a file can be
CHECK_EVERY = 200  # files between two looks at whether the drive they go to is still the same one


# After this many files in a row that can't be read, as many more are tried, spread over the ones that
# are left: a bad spot costs the files on it, and a drive that gives none of those has failed.
UNREADABLE_IN_A_ROW = 10
DRIVES = Path('/sys/dev/block')  # a name here for every drive that is connected (Linux)
DRIVE_GONE = (
    "the drive with the backup can't be read any more. Check that it is connected. What was brought back so far stays, "
    'and the next try goes on from there'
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
# In the journal, for each backup (its `place`): the files at which its drive went once, which are
# read last from then on, and those at which it went a second time, which are left alone.
DROPPED_AT, NOT_TRIED = 'dropped_at', 'not_tried'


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


class Source:
    """The backup's drive as the files are read from it: it tells a bad spot, which costs the files
    on it, from a drive that has gone or failed, which stops the restore."""

    def __init__(self, root, drives=DRIVES):
        device = os.stat(root).st_dev
        self.connected = drives / f'{os.major(device)}:{os.minor(device)}'
        self.seen = self.connected.exists()  # a pool or a share has no name of its own there
        self.failed = 0

    def read(self):
        self.failed = 0

    def gone(self):
        return self.seen and not self.connected.exists()

    def unreadable(self, left):
        """A file of a drive that is there could not be read. Why the restore stops, when the whole
        drive fails; None for a bad spot. `left`: the saved copies still to be read."""
        self.failed += 1
        if self.failed < UNREADABLE_IN_A_ROW:
            return None
        if not any(map(can_be_read, spread(left, UNREADABLE_IN_A_ROW))):
            return DriveFailing(DRIVE_FAILED)
        self.failed = 0
        return None


def spread(rows, count):
    """Up to `count` of `rows`, evenly apart, the last one among them."""
    count = min(count, len(rows))
    return [rows[(place + 1) * len(rows) // count - 1] for place in range(count)]


def can_be_read(copy):
    """The saved copy's beginning can be read."""
    try:
        with readable():
            raw = copy.open('rb')
        with raw:
            Reading(raw).read(PROBE)
    except Unreadable:
        return False
    return True


class Drops:
    """The files at which a backup's drive went away while they were read, as some USB enclosures do
    at a bad spot: without this, every try would stop at the same file."""

    def __init__(self, journal, place):
        self.journal, self.place = journal, place

    def of(self, name):
        return list((self.journal.fact(name) or {}).get(self.place, ()))

    def keep(self, name, paths):
        self.journal.note(**{name: {**(self.journal.fact(name) or {}), self.place: paths}})

    def in_order(self, rows):
        """(the files to read, the ones to leave alone): the ones it went at once come last, as the
        drive may go again there."""
        once, left_alone = self.of(DROPPED_AT), set(self.of(NOT_TRIED))
        rows = [(str(row[1]), row) for row in rows]
        wanted = [(path, row) for path, row in rows if path not in left_alone]
        wanted.sort(key=lambda pair: once.index(pair[0]) + 1 if pair[0] in once else 0)
        return [row for _, row in wanted], [path for path, _ in rows if path in left_alone]

    def went_at(self, path, more):
        """The drive went at `path`. Why the restore stops, or None when it went there before and
        nothing else is left to read (`more`: whether there is)."""
        once = self.of(DROPPED_AT)
        self.keep(DROPPED_AT, [*(other for other in once if other != path), path])
        if path not in once:
            return RuntimeError(DRIVE_GONE)
        self.keep(NOT_TRIED, [*self.of(NOT_TRIED), path])
        return DriveFailing(DRIVE_DROPS) if more else None


def try_all_again(journal):
    """Another drive may be connected for the next try: no file is left alone there."""
    journal.note(**{NOT_TRIED: {}})


class Reading:
    """An open saved copy, whose errors are Unreadable: an error in writing stays an OSError."""

    def __init__(self, raw):
        self.raw = raw

    def read(self, size):
        with readable():
            return self.raw.read(size)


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
            found, missing, _ = saved_files.listed_versions(sources, root, files, sums, unreadable_too=True)
            return found, missing, []
    unread = []
    newest = saved_files.latest_versions(sources, unread)
    rows = [(copy, target, sums.get(copy.relative_to(root).as_posix())) for copy, target, _, _ in newest]
    return rows, [], [path.relative_to(root).as_posix() for path in unread]


def bring_from(root, sources, folder, words, log, until, drops):
    """Every file of the backup at `root` that `folder` lacks, copied into it (`sources`, `until`:
    as for files_at_last_backup; `drops`: Drops). Returns the Copying, with what this backup could not give: all that
    was left, when its drive gave nothing more (`stopped`)."""
    try:
        source = Source(root)
    except OSError:
        return Copying(unlisted=DriveFailing(DRIVE_UNLISTED))
    found, missing, unread = files_at_last_backup(root, sources, until)
    clear_parts(folder, {path.parent for _, path, _ in found})
    left, left_alone = drops.in_order(row for row in found if not os.path.lexists(folder / row[1]))
    sizes = [size_of(copy) for copy, _, _ in left]
    work = Copying(total=len(left), whole=sum(sizes))
    work.lost += [path for path in missing if not os.path.lexists(folder / path)] + unread + left_alone
    work.unreadable += left_alone
    if unread:
        work.unlisted = DriveFailing(DRIVE_UNLISTED)
    if source.gone():
        work.unlisted = RuntimeError(DRIVE_GONE)  # what it seemed to lack may be there
        return work
    if not left:
        return work
    ensure_room(folder, work.whole, words.what)
    log(words.started)
    dates, target = dates_of(root), Destination(folder)
    try:
        with said_while(log, lambda: work.said(words.still)):
            for place, ((copy, path, expected), size) in enumerate(zip(left, sizes), 1):
                if work.done % CHECK_EVERY == 0:
                    target.check(work.done)
                try:
                    put(copy, target, path, expected, dates.get(copy.relative_to(root).as_posix()))
                    source.read()
                except BackupDamaged:
                    source.read()
                    work.lost.append(str(path))
                except Unreadable:
                    work.lost.append(str(path))
                    work.unreadable.append(str(path))
                    rest = left[place:]
                    if source.gone():
                        work.stopped = drops.went_at(str(path), bool(rest))
                    else:
                        work.stopped = source.unreadable([row[0] for row in rest])
                    if work.stopped:
                        work.lost += [str(row[1]) for row in rest]
                        break
                work.done, work.size = work.done + 1, work.size + size
    finally:
        target.close()
    os.sync()  # every new name is on the drive before the journal says the files are back
    return work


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
                copy_checked_into(Reading(raw), folder, PART_FILE, expected, copy)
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


def names_in(listed):
    """How many names write_names left there."""
    try:
        return len(listed.read_text().splitlines())
    except OSError:
        return 0
