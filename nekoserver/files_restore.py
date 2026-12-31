"""Files put back from a backup straight into the folder an app uses, on a server built again:
Immich's photos (photo_restore.py) and Nextcloud's files (nextcloud_anew.py).

The files there were at the last backup, each checked against its checksum. A file that is there
already is never written over, and each one gets its name only once it is whole, so a run cut off
after hours is finished by the next one without copying anything twice."""

import contextlib
from dataclasses import dataclass, field
import os
from typing import NamedTuple

import saved_files
from neko_common import BackupDamaged, Destination, copy_checked_into, ensure_room, ledger_dates, read_ledger
from still_working import said_while
from translatable import filled, size_words

PART_FILE = '.nekoserver-part'  # the file being copied, in its folder, until it is whole
# The files' list and the database copy of one weekly backup are made within this many seconds.
SAME_RUN = 86400
CHECK_EVERY = 200  # files between two looks at whether the drive they go to is still the same one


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

    def said(self, still):
        return filled(still, done=self.done, total=self.total, size=size_words(self.size), whole=size_words(self.whole))


def checksums(root):
    """The checksums the backup recorded; none when its list of them is damaged, as the list of a
    backup's files has its own."""
    try:
        return read_ledger(root)
    except RuntimeError:
        return {}


def files_at_last_backup(root, sources, made=None):
    """([(saved copy, its path where it goes, checksum or None)], [paths no saved copy holds]) of
    the backup at `root`: the files its newest list names. When the last backup has no list that
    can be read, the newest version of everything it ever saved, as that one may hold files no
    list names. `sources`: [(the folder's name where it goes, the folder in the backup)].
    `made`: given when this server has made backups of its own since the old one's: a list from
    long after that time is of this server's files, and is not the one."""
    sums = checksums(root)
    listed = saved_files.inventories(root)
    fitting = [row for row in listed if made is None or saved_files.list_time(row[0]) <= made + SAME_RUN]
    if fitting and (len(fitting) < len(listed) or saved_files.list_gap(root, listed) is None):
        chosen = saved_files.newest_with_files(fitting) or fitting[0]
        files = saved_files.read_inventory(chosen[0])
        if files:
            found, missing, _ = saved_files.listed_versions(sources, root, files, sums)
            return found, missing
    newest = saved_files.latest_versions(sources)
    return [(copy, target, sums.get(copy.relative_to(root).as_posix())) for copy, target, _, _ in newest], []


def bring_from(root, sources, folder, words, log, made=None):
    """Every file of the backup at `root` that `folder` lacks, copied into it (`sources`, `made`:
    as for files_at_last_backup). Returns the Copying, with what this backup could not give."""
    found, missing = files_at_last_backup(root, sources, made)
    clear_parts(folder, {path.parent for _, path, _ in found})
    left = [row for row in found if not os.path.lexists(folder / row[1])]
    sizes = [copy.stat().st_size for copy, _, _ in left]
    work = Copying(total=len(left), whole=sum(sizes))
    work.lost += [path for path in missing if not os.path.lexists(folder / path)]
    if not left:
        return work
    ensure_room(folder, work.whole, words.what)
    log(words.started)
    dates, target = ledger_dates(root), Destination(folder)
    try:
        with said_while(log, lambda: work.said(words.still)):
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
    os.sync()  # every new name is on the drive before the journal says the files are back
    return work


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
