"""Verify a nightly snapshot, or restore it into a NEW, isolated directory.

Shared by app-recovery.py (app settings) and host-recovery.py (Steam, Samba and other
host files). Nothing here starts containers or services, or writes to live paths.
"""

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys

from neko_common import Destination, safe_path, ensure_room, sha256_file
from still_working import Progress, said_while
from translatable import filled, technical


# What the restore did, written into the new folder next to the files.
REPORT_NAME = 'restore-report.json'
STILL_RESTORING = 'Still restoring: {percent}% done.'


@dataclass(frozen=True)
class Kind:
    """What differs between the two nightly snapshot kinds."""

    format: str
    restore_format: str
    roots: tuple = ()  # allowed first path parts; empty = sourceN
    links: bool = False  # symlinks are stored as inert text files
    aside: str = ''  # the folder beside the snapshots where one may be set aside as hard links
    report: dict = field(default_factory=dict)
    restored_message: str = ''
    failed_message: str = ''

    def root_ok(self, first):
        if self.roots:
            return first in self.roots
        return first.startswith('source') and first[6:].isdecimal()

    def kinds(self):
        return ('file', 'directory', 'symlink') if self.links else ('file', 'directory')


APPS = Kind(
    format='neko-media-snapshot-v1',
    restore_format='neko-media-restore-v1',
    roots=('appdata', 'compose', 'installer'),
    # The weekly USB copy reads the newest nightly app backup from here (usb_app_settings.rs).
    aside='.usb-copy',
    report={'containers_started': False, 'application_startup_verified': False},
    restored_message='Files restored into a new folder. Your apps were not changed or restarted.',
    failed_message="The snapshot could not be checked or restored. Your apps' files were not changed.",
)

HOST = Kind(
    format='neko-host-snapshot-v1',
    restore_format='neko-host-restore-v1',
    links=True,
    report={
        'services_started': False,
        'application_startup_verified': False,
        'links_are_inert_text': True,
        'live_paths_changed': False,
    },
    restored_message='Files restored into a new private folder (shortcut links are saved as plain text there, so they '
    'point nowhere until copied back). Nothing on the server was changed or restarted.',
    failed_message='The snapshot could not be checked or restored. The settings your server uses now were not changed.',
)


def relative(kind, value):
    """A snapshot entry's path inside its tree. Linux allows any character in a name but
    "/" and NUL, so a backslash (notes\\2026.txt) is part of a name like any other, as
    the nightly snapshots record it; only "..", ".", absolute paths and NUL are refused."""
    if not isinstance(value, str) or not value or '\x00' in value:
        raise RuntimeError('the snapshot lists a file with a name that is not valid, so it may be damaged')
    path = PurePosixPath(value)
    if (
        not path.parts
        or value == '.'
        or path.is_absolute()
        or '..' in path.parts
        or '.' in path.parts
        or str(path) != value
    ):
        raise RuntimeError('the snapshot lists a file outside its own folders, so it is not restored')
    if not kind.root_ok(path.parts[0]):
        raise RuntimeError('the snapshot lists a file NekoServer does not back up, so it is not restored')
    return Path(*path.parts)


def check_metadata(row):
    for key, maximum in (('uid', 2**32 - 2), ('gid', 2**32 - 2), ('mode', 0o7777), ('size', 2**63 - 1)):
        if type(row.get(key)) is not int or not 0 <= row[key] <= maximum:
            raise RuntimeError('the snapshot\'s details of a file are not valid, so it may be damaged')
    # When the file was last changed. Optional: older snapshots do not record it.
    if 'mtime' in row and (
        type(row['mtime']) is not int
        or abs(row['mtime']) > 2**62
        or type(row.get('mtime_nsec')) is not int
        or not 0 <= row['mtime_nsec'] < 10**9
    ):
        raise RuntimeError('the snapshot\'s details of a file are not valid, so it may be damaged')
    # Setuid/setgid file execution is never needed for restored settings: those bits are
    # never given back (restored_mode). A snapshot that recorded them is still restored,
    # since nightly app snapshots can hold them and refusing would make it unrestorable.


def only_set_aside(kind, snapshot, rel, metadata):
    """The number of names a snapshot file may have: 1, its own. A file with another name
    could be changed through that name after it was checked, so it is refused; the one
    other name allowed is the same file set aside for the weekly USB copy (`kind.aside`
    beside the snapshot, the same path in it), which the server made and only reads."""
    if not kind.aside:
        return 1
    try:
        aside = safe_path(snapshot.parent / kind.aside / 'payload' / rel).lstat()
    except (OSError, RuntimeError):
        return 1
    return 2 if (aside.st_dev, aside.st_ino) == (metadata.st_dev, metadata.st_ino) else 1


def check_row(kind, snapshot, row, inventory):
    if not isinstance(row, dict):
        raise RuntimeError('a line of the snapshot\'s list of files is not valid, so it may be damaged')
    rel = relative(kind, row.get('path'))
    if str(rel) in inventory or row.get('kind') not in kind.kinds():
        raise RuntimeError('the snapshot\'s list of files names a file twice or is not valid, so it may be damaged')
    check_metadata(row)
    path = safe_path(snapshot / 'payload' / rel)
    metadata = path.lstat()
    if row['kind'] == 'directory':
        if not path.is_dir():
            raise RuntimeError('a folder of the snapshot is missing, so it is incomplete')
    elif (
        not path.is_file()
        or metadata.st_nlink != only_set_aside(kind, snapshot, rel, metadata)
        or metadata.st_size != row['size']
        or sha256_file(path) != row.get('sha256')
    ):
        raise RuntimeError('a file of the snapshot does not match its checksum or size, so it is damaged')
    if row['kind'] == 'symlink' and (
        not isinstance(row.get('link_target'), str) or path.read_text() != row['link_target']
    ):
        raise RuntimeError('a shortcut link in the snapshot does not match its list, so it may be damaged')
    return rel


def inside(row, folder):
    """Whether a line of the list is about `folder` or something in it. One that names nothing
    readable counts too, so that check_row refuses it."""
    path = row.get('path') if isinstance(row, dict) else None
    return not isinstance(path, str) or path == folder or path.startswith(folder + '/')


def file_bytes(rows):
    return sum(row['size'] for row in rows if row['kind'] != 'directory')


def counted_rows(rows, progress, before=0, passes=1):
    """The rows one by one; `progress` (still_working.Progress) is told, after each, how many of
    the bytes of all `passes` over them are done, `before` of them by an earlier pass."""
    sizes = [row.get('size') if isinstance(row, dict) else 0 for row in rows]
    total = sum(size for size in sizes if isinstance(size, int)) * passes
    done = before
    for row, size in zip(rows, sizes):
        yield row
        done += size if isinstance(size, int) else 0
        progress(done, total)


def verify(kind, snapshot, within=None, progress=None, passes=1):
    """The snapshot's manifest, once every file it lists matches. `within`: only this folder of
    it (appdata/sonarr, say) is looked at, and only its files are in the manifest returned.
    `progress` and `passes`: as for counted_rows."""
    snapshot = safe_path(Path(snapshot))
    manifest_path = safe_path(snapshot / 'manifest.json')
    if not manifest_path.is_file() or manifest_path.stat().st_size > 128_000_000:
        raise RuntimeError('the snapshot\'s list of files is missing or too large, so it may be damaged')
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('format') != kind.format:
        raise RuntimeError('this snapshot was made in a format this version cannot read')
    rows = manifest.get('files')
    if not isinstance(rows, list) or not rows or len(rows) > 200_000:
        raise RuntimeError('the snapshot\'s list of files is not valid, so it may be damaged')
    if within is not None:
        rows = [row for row in rows if inside(row, within)]
    inventory = {}
    for row in counted_rows(rows, progress or Progress(), passes=passes):
        inventory[str(check_row(kind, snapshot, row, inventory))] = row
    payload = safe_path(snapshot / 'payload')
    actual = set() if within is None else {within}
    for parent, dirs, files in os.walk(payload / (within or ''), followlinks=False):
        for name in dirs + files:
            actual.add(str(safe_path(Path(parent) / name).relative_to(payload)))
    # Top-level parents (app snapshots) are created privately by the worker, unlisted.
    synthetic = set(kind.roots)
    if actual - synthetic != set(inventory) - synthetic:
        raise RuntimeError('the snapshot has files missing, or files its list does not name, so it may be damaged')
    return {**manifest, 'files': rows}


def restore(kind, snapshot, destination, preserve_owners=False, within=None, progress=None):
    """The snapshot's files, checked, in the new folder `destination`; with `within` (as for
    verify) only that folder's. `progress` is told how much of the checking and the copying
    is done."""
    snapshot = safe_path(Path(snapshot))
    destination = safe_path(Path(destination))
    if not destination.is_absolute() or destination.exists():
        raise RuntimeError('The folder to restore into must be new, and given as a full path (starting with /)')
    if destination == snapshot or snapshot in destination.parents or destination in snapshot.parents:
        raise RuntimeError('the restore folder must be outside the snapshot, and the snapshot outside it')
    if not destination.parent.is_dir():
        # Said with what to do: a missing parent is never made here (see below).
        raise RuntimeError(
            f'The folder {destination.parent} does not exist, so nothing was restored. Create it first '
            f'(sudo mkdir -p "{destination.parent}"), or choose a new folder inside one that exists'
        )
    progress = progress or Progress()
    manifest = verify(kind, snapshot, within, progress, passes=2)
    size = file_bytes(manifest['files'])
    ensure_room(destination.parent, size)
    if preserve_owners and os.geteuid() != 0:
        raise RuntimeError('giving the files back their owners needs sudo: run the command again with sudo')
    destination.mkdir(mode=0o700)  # Never create missing parents or reuse an existing directory.
    rows = manifest['files']
    # Opened once: every folder and file is made from that open folder, and before each
    # one the path must still lead to it. A drive unplugged or replaced mid-restore stops
    # the restore; it never goes on in a folder made anew on the system disk or another drive.
    target = Destination(destination)
    try:
        for done, row in enumerate(counted_rows(rows, progress, before=size, passes=2)):
            target.check(done)
            copy_row(kind, snapshot, target, row)
        target.check(len(rows))
        finish(kind, manifest, target, preserve_owners)
    finally:
        target.close()
    return destination


def finish(kind, manifest, target, preserve_owners):
    """The report, owners and times, all through the restore folder opened at the start, so
    a different folder put at the same path meanwhile never gets them. The path is checked
    again after each, so the restore never says it worked once the folder it began in is
    not there any more."""
    rows = manifest['files']
    # Privately retain evidence before applying original directory permissions. Owners
    # count as restored only after every chown/chmod worked: a failure leaves the
    # report saying so (the command itself fails too).
    report = {
        'format': kind.restore_format,
        'files': len(rows),
        'checksums_verified': True,
        'original_owners_restored': False,
        'ownership': 'incomplete' if preserve_owners else 'not requested',
        **kind.report,
    }
    if kind.links:
        report.update(
            sources=manifest.get('sources', []),
            missing_optional=manifest.get('missing_optional', []),
            left_out=manifest.get('left_out', []),
        )  # Steam's, on a night Steam was open
    target.write_json(REPORT_NAME, report)
    if preserve_owners:
        apply_owners(kind, target, rows)
        target.check(len(rows))
        report.update(original_owners_restored=True, ownership='restored')
        target.write_json(REPORT_NAME, report)
    report['times_restored'] = apply_times(kind, target, rows)
    target.check(len(rows))
    target.write_json(REPORT_NAME, report)


def copy_row(kind, snapshot, target, row):
    """Copy one inventory entry into the new folder (`target`, the open Destination)
    privately, verifying its checksum as written."""
    rel = relative(kind, row['path'])
    if row['kind'] == 'directory':
        os.close(target.folder(rel.parts))
        return
    folder = target.folder(rel.parent.parts)
    try:
        written = os.open(
            rel.name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder
        )
    finally:
        os.close(folder)
    with safe_path(snapshot / 'payload' / rel).open('rb') as source, os.fdopen(written, 'r+b') as output:
        shutil.copyfileobj(source, output, 65536)
        output.flush()
        os.fsync(output.fileno())
        # Dropped from memory, so the check reads what the drive holds: a check against
        # the memory copy would pass even when the drive did not keep the bytes.
        os.posix_fadvise(output.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        output.seek(0)
        found = hashlib.sha256()
        for block in iter(lambda: output.read(1 << 20), b''):
            found.update(block)
    if found.hexdigest() != row['sha256']:
        raise RuntimeError(
            'a restored file does not match its checksum, so the restore stopped. What was restored so far stays in the folder'
        )


def restored_mode(row):
    """The mode a restored entry gets: its own, never with a file's setuid or setgid bits."""
    if row['kind'] == 'symlink':
        return 0o600
    return row['mode'] & ~0o6000 if row['kind'] == 'file' else row['mode']


def apply_owners(kind, target, rows):
    """Original owners and modes, deepest entries first so parents stay writable, each
    set on the restored entry itself (opened from the restore folder, `target`)."""
    for row in sorted(rows, key=lambda r: len(relative(kind, r['path']).parts), reverse=True):
        fd = target.entry(relative(kind, row['path']).parts)
        try:
            os.chown(fd, row['uid'], row['gid'])
            os.chmod(fd, restored_mode(row))
        finally:
            os.close(fd)


def apply_times(kind, target, rows):
    """Each file and folder gets back the time it was last changed: synchronisation and
    tools that compare ages would otherwise see every restored file as new. Folders come
    last (deepest first), because putting files into a folder changes its time. The files
    themselves are already restored and verified, so a time that can't be set (a
    filesystem that refuses it) is reported, not a failure. True when every time was set."""
    dated = [row for row in rows if 'mtime' in row]
    done = True
    for row in sorted(dated, key=lambda r: (r['kind'] == 'directory', -len(relative(kind, r['path']).parts))):
        changed = row['mtime'] * 10**9 + row['mtime_nsec']
        try:
            fd = target.entry(relative(kind, row['path']).parts)
        except OSError:
            done = False
            continue
        try:
            os.utime(fd, ns=(os.fstat(fd).st_atime_ns, changed))
        except OSError:
            done = False
        finally:
            os.close(fd)
    return done


def main(kind, description, argv=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        'command',
        choices=('verify', 'restore'),
        help='verify: check every file of the snapshot against its checksum (changes nothing). '
        'restore: check it, then copy it into a new folder',
    )
    parser.add_argument(
        '--snapshot', required=True, help='The snapshot folder, as the backups folder on the media drive names it'
    )
    parser.add_argument('--destination', help='With restore: a new folder for the files (its parent must exist)')
    parser.add_argument(
        '--preserve-owners',
        action='store_true',
        help='With restore: give the files the owners and permissions they had (needs sudo). '
        'Without it, they are private to the account that runs this',
    )
    args = parser.parse_args(argv)
    if args.command == 'restore' and not args.destination:
        parser.error('restore requires --destination')
    existed = args.command == 'restore' and Path(args.destination).exists()
    try:
        if args.command == 'verify':
            verify(kind, args.snapshot)
            print('NekoServer checked the snapshot: its list of files and every file match.')
        else:
            progress = Progress()
            with said_while(print, lambda: filled(STILL_RESTORING, percent=progress.percent)):
                restore(kind, args.snapshot, args.destination, args.preserve_owners, progress=progress)
            print(kind.restored_message)
    # Ctrl+C too: said like any other stop, with what is left, not as a Python traceback.
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, KeyboardInterrupt) as exc:
        print(kind.failed_message + ' Reason: ' + failure_reason(exc), file=sys.stderr)
        if args.command == 'restore' and not existed and Path(args.destination).exists():
            print(
                filled(
                    'What was restored before it stopped is kept in {folder} (incomplete). Look at it or delete it, '
                    'then restore again into a new folder.',
                    folder=technical(args.destination),
                ),
                file=sys.stderr,
            )
        return 1
    return 0


def failure_reason(exc):
    """Why a verify or restore stopped, in a line the person can act on (a full drive, a
    folder that already exists, a damaged file). NekoServer's own messages are shown as
    they are; for a system error its short description and the file it was about. These
    never hold file contents or passwords."""
    if isinstance(exc, RuntimeError):
        return str(exc)
    if isinstance(exc, KeyboardInterrupt):
        return 'stopped with Ctrl+C'
    if isinstance(exc, OSError):
        where = f' ({exc.filename})' if exc.filename else ''
        return (exc.strerror or type(exc).__name__) + where
    return 'the snapshot\'s list of files is not valid (' + type(exc).__name__ + ')'
