#!/usr/bin/env python3
"""Verify a music backup inventory, optionally restoring to a new directory."""

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from neko_common import copy_checked_into, safe_path
from translatable import counted, filled, listed, technical
from snapshot_restore import failure_reason

# What a drive answers when it cannot hold a file's name: exFAT and FAT refuse " * : < > ?
# \ | (EINVAL from Linux's own driver, ENOENT through FUSE), and some names are too long
# or not valid there. A full or failing drive answers otherwise and still stops the restore.
NAME_REFUSED = {errno.EINVAL, errno.ENOENT, errno.EILSEQ, errno.ENAMETOOLONG}


def restore(root, snapshot, destination=None):
    """Check every file a backup run's list names against its copy in the backup, and
    with `destination` restore them all into that new folder. Returns how many files."""
    root = safe_path(Path(root))
    seen = set()
    verified = [checked_file(root, row, seen) for row in listed_files(root, snapshot)]
    if destination is not None:
        restore_into(root, Path(destination), verified)
    return len(verified)


def listed_files(root, snapshot):
    """The rows of a backup run's list (in the backup's snapshots folder)."""
    # Both are named on the command line: the list is read only once it is proved to lie
    # directly in the backup's snapshots folder, with every link followed.
    shelf = os.path.realpath(safe_path(root / 'snapshots'))
    listing = os.path.realpath(safe_path(Path(snapshot)))
    if (
        not listing.startswith(shelf + os.sep)
        or os.path.dirname(listing) != shelf
        or os.stat(listing).st_size > 128_000_000
    ):
        raise RuntimeError('choose a list of one backup run straight inside backups/music/snapshots')
    with open(listing) as stream:
        value = json.loads(stream.read())
    if value.get('format') != 'neko-music-backup-v1' or not isinstance(value.get('files'), list):
        raise RuntimeError('the list of this music backup run is not valid, so it may be damaged')
    return value['files']


def checked_file(root, row, seen):
    """One row of the list, checked, and its copy in the backup read and compared with its
    checksum: (copy, path in the library, checksum, date or None). `seen`: the paths of
    the rows before it."""
    name = row.get('path')
    if not isinstance(name, str) or not name or '\x00' in name:
        raise RuntimeError('the list names a music file with a name that is not valid, so it may be damaged')
    rel = Path(name)
    if rel.is_absolute() or '..' in rel.parts or str(rel) != name or name == '.':
        raise RuntimeError('the list names a file outside the music folder, so it is not restored')
    if str(rel) in seen:
        raise RuntimeError('the list names the same music file twice, so it may be damaged')
    seen.add(str(rel))
    checksum = row['sha256']
    if not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum):
        raise RuntimeError('the list has a fingerprint (checksum) that is not valid, so it may be damaged')
    source = safe_path(root / 'objects' / checksum[:2] / checksum)
    if type(row.get('size')) is not int or row['size'] < 0 or not source.is_file():
        raise RuntimeError('a saved music file is missing or not valid, so the backup may be damaged')
    with source.open('rb') as stream:
        if source.stat().st_size != row['size'] or hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
            raise RuntimeError('a saved music file does not match its fingerprint (checksum), so it is damaged')
    # The file's date, when the list has one (a file from an older list gets today's).
    mtime = row.get('mtime')
    if mtime is not None and type(mtime) is not int:
        raise RuntimeError('the list has a file date that is not valid, so it may be damaged')
    return source, rel, checksum, mtime


def restore_into(root, destination, verified):
    """The checked files copied into the new folder `destination`."""
    dest = safe_path(destination)
    if not dest.is_absolute() or dest.exists() or dest == root or root in dest.parents or dest in root.parents:
        raise RuntimeError('choose a new folder for the restore, apart from the backup')
    dest.mkdir(mode=0o700)
    # Every file is written through the folder made just now, opened once (its parent
    # may be writable by others): a folder swapped in at its path meanwhile gets no
    # part of the copy. Writing each file by its path could split the files between the
    # two folders while the count said all were restored (monthly-recovery.py stages a
    # snapshot the same way).
    folder = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        refused = copied_into(folder, verified)
        here = os.stat(dest, follow_symlinks=False)
        made = os.fstat(folder)
        if (here.st_dev, here.st_ino) != (made.st_dev, made.st_ino):
            raise RuntimeError(
                f'{dest} was replaced while the music was restored, so nothing there is a checked copy. '
                'Choose a new folder and restore again.'
            )
    finally:
        os.close(folder)
    if refused:
        raise RuntimeError(names_refused(refused, len(verified), dest))


def copied_into(folder, verified):
    """Every checked file copied under the open `folder`; the paths of those whose names
    its drive refused (every other error stops the restore)."""
    refused = []
    for source, rel, checksum, mtime in verified:
        try:
            write_copy(folder, source, rel, checksum, mtime)
        except OSError as exc:
            if exc.errno not in NAME_REFUSED:
                raise
            refused.append(str(rel))
    return refused


def names_refused(refused, total, dest):
    """What a restore says when the drive it went to refused some file names: which files
    are missing, that the rest is there, and how to get them all."""
    names = [technical(name) for name in refused[:10]]
    more = len(refused) - len(names)
    shown = filled('{names} and {count} more', names=listed(names, 'plain'), count=more) if more else listed(names)
    said = counted(len(refused), NAMES_REFUSED, total=total, dest=technical(str(dest)), shown=shown)
    return said + ' ' + counted(total - len(refused), RESTORED_THERE)


# A restore whose drive refused some file names (names_refused), a whole sentence per count.
NAMES_REFUSED = {
    'one': (
        '{count} of {total} music files was not restored, because the drive of {dest} cannot hold its name '
        '(exFAT and FAT drives refuse " * : < > ? \\ | in a name): {shown}.'
    ),
    'other': (
        '{count} of {total} music files were not restored, because the drive of {dest} cannot hold their names '
        '(exFAT and FAT drives refuse " * : < > ? \\ | in a name): {shown}.'
    ),
}
RESTORED_THERE = {
    'one': (
        'The other {count} file is restored there. To get every file, restore into a new folder on a Linux drive '
        '(ext4), such as the media drive.'
    ),
    'other': (
        'The other {count} files are restored there. To get every file, restore into a new folder on a Linux '
        'drive (ext4), such as the media drive.'
    ),
}


def write_copy(folder, source, rel, checksum, mtime=None):
    """One music file copied to `rel` under the open `folder` (its descriptor): its
    subfolders made, the file created there, read back from the drive and compared with
    its checksum, and given back its date `mtime` (seconds) when the list has it."""
    for parent in reversed(rel.parents):
        if str(parent) != '.':
            try:
                os.mkdir(str(parent), 0o700, dir_fd=folder)
            except FileExistsError:
                pass
    # Written out to the drive and read back from the drive itself, as every other restore
    # does: read straight after the write, Linux would answer from its memory, and a drive
    # that did not keep the bytes would pass.
    with source.open('rb') as inp:
        if copy_checked_into(inp, folder, str(rel), what=str(rel)) != checksum:
            os.unlink(str(rel), dir_fd=folder)
            raise RuntimeError(
                'a restored music file does not match its fingerprint (checksum), so the restore stopped'
            )
    if mtime is not None:
        os.utime(str(rel), (mtime, mtime), dir_fd=folder, follow_symlinks=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', required=True, help='The music backup folder (backups/music on the media drive)')
    parser.add_argument(
        '--snapshot',
        required=True,
        help='The list of one backup run: a file in that folder\'s snapshots (backups/music/snapshots/...)',
    )
    parser.add_argument('--destination', help='Restore into this new folder. Without it, the backup is only checked')
    args = parser.parse_args(argv)
    existed = args.destination is not None and os.path.lexists(args.destination)
    try:
        count = restore(args.backup, args.snapshot, args.destination)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        # Said in plain words, never as a traceback (a missing folder above the destination,
        # or a name an exFAT drive refused).
        print('The music backup was not fully restored: ' + failure_reason(exc), file=sys.stderr)
        if args.destination and not existed and os.path.lexists(args.destination):
            print(
                f'What was restored is saved in {args.destination}. Look at it or delete it, then restore again '
                'into a new folder.',
                file=sys.stderr,
            )
        return 1
    print(
        f'NekoServer checked {count} music files. '
        + ('They are restored in the new folder.' if args.destination else 'No file you use now was changed.')
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
