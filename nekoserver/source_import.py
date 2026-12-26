#!/usr/bin/env python3
"""Verified, add-only media copies from local folders or existing network mounts."""

import argparse
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from stat import S_ISREG
import neko_common
from translatable import as_given, counted, filled, listed, number, technical
from neko_common import (
    without_stop,
    UnreadableEntries,
    findmnt,
    partial_name,
    safe_path,
    atomic_json,
    strict_files,
    verify_storage,
    rename_no_replace,
    checked_settings,
    default_settings,
)
from neko_common import mounted_here


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


class SourceGone(RuntimeError):
    """The source folder is not there (a drive unplugged after its import, say)."""


class NotMountedYet(SourceGone):
    """A network share set up to be mounted when it is first opened (automount) that did
    not connect when the import opened it (the NAS off or asleep, say)."""


def size_words(count):
    """A number of bytes as people say it: "1.5 GB"."""
    for unit, size in (('TB', 1000**4), ('GB', 1000**3), ('MB', 1000**2), ('kB', 1000)):
        if count >= size:
            return f'{count / size:.1f} {unit}'
    return f'{count} bytes'


class Said(RuntimeError):
    """Why a source was not copied, in words for the person and with no folder of theirs
    in it: the report keeps them as they are (other errors get one general reason)."""


class SourceChanged(RuntimeError):
    """A file changed while it was copied (still being written, say); names the file."""


SOURCE_CHANGED = 'Source changed during import'


# The kernel's names for SMB and NFS mounts: a share mounted with `mount -t smb3` (or
# smb3 in /etc/fstab) shows as smb3, not cifs.
NETWORK_TYPES = ('cifs', 'smb3', 'nfs', 'nfs4')


def source_list(path):
    """The sources in the source list file (config/media-sources.json, which the source
    wizard writes). A file that is not such a list (damaged, or changed by hand) is
    ValueError in words, never a traceback, and nothing is written over it."""
    fix = f'fix the file {path} or move it away, then run setup again'
    # The path comes from the command line or the settings: checked where it is read.
    # Only a .json file is read, by its real path, never through a link.
    real = os.path.realpath(safe_path(path))
    if not (real.startswith(os.sep) and real.endswith('.json')) or '\x00' in real:
        raise ValueError(f'The list of your media sources must be a .json file; {path} is not one')
    try:
        with open(real, encoding='utf-8') as handle:
            value = json.loads(handle.read())
    except ValueError:
        raise ValueError(f'The list of your media sources is damaged (it is not valid JSON); {fix}') from None
    sources = value.get('sources', []) if isinstance(value, dict) else None
    if not isinstance(sources, list) or not all(isinstance(source, dict) for source in sources):
        raise ValueError(f'The list of your media sources is not in the form setup writes; {fix}')
    return sources


def source_key(source):
    """A source's identity in the record of finished imports (never its path itself)."""
    where = source.get('mounted_path') if source.get('type') == 'remote' else source.get('path')
    return hashlib.sha256((str(source.get('category')) + '\0' + str(where)).encode()).hexdigest()[:16]


def source_folder(source):
    if source.get('type') == 'indexer':
        return None
    if source.get('type') == 'remote':
        value = source.get('mounted_path')
        if not value:
            raise Said(
                'This network share is only noted: it has no folder on this PC yet. Mount it here, then add it '
                'again in the source wizard with the folder it is mounted on'
            )
        path = safe_path(value)
        kind = share_type(path)
        if kind == 'autofs':
            raise NotMountedYet('The network share is not mounted yet')
        if kind not in NETWORK_TYPES:
            # The share is not mounted there now (unmounted after its import, the NAS off):
            # the folder is then an empty one on this PC, never copied from. Gone, like an
            # unplugged drive, so a finished import is not reported as a step left to do.
            raise SourceGone('Remote folder is not on a mounted SMB/NFS share')
    elif source.get('type') == 'local':
        path = safe_path(source['path'])
    else:
        raise RuntimeError('Unknown source type')
    if not path.is_absolute() or not path.is_dir():
        raise SourceGone('Source folder is not accessible')
    return path


def share_type(path):
    """The filesystem type at `path`, after opening the folder once: a share set up with
    an automount (x-systemd.automount in /etc/fstab) is mounted only when something opens
    it, and until then shows as autofs."""
    try:
        with os.scandir(path) as listing:
            next(listing, None)
    except OSError:
        pass  # not there or not readable: findmnt and the checks after it say what it is
    return findmnt('FSTYPE', path, '--target')


# Filesystems whose inode numbers are made up again each time a file is looked up (FAT
# and exFAT drives, FUSE drivers, SMB shares without server inode numbers): a file
# planned early in a long import can come back with another number, unchanged. Those
# are identified by drive, size and date instead.
UNSTABLE_INODES = ('vfat', 'msdos', 'exfat', 'fuseblk', 'cifs', 'smb3')


def stable_inodes(path):
    """False when the filesystem at `path` does not keep its inode numbers (see above).
    An unknown type is taken to keep them, which is the stricter check."""
    kind = findmnt('FSTYPE', path, '--target') or ''
    return not (kind in UNSTABLE_INODES or kind.startswith('fuse.'))


# Files still being written by another program; never imported.
TEMPORARY = ('.neko-part', '.part', '.tmp', '.crdownload', '.!qB')
# What a download program leaves beside its downloads for its own use, never media and
# never finished: qBittorrent's ".<torrent>.parts" (pieces of the files you did not
# choose). They must not be copied into the library as films or music.
LEFTOVERS = ('.parts',)
# How to copy what is new in a source copied before (it is skipped otherwise).
AGAIN = 'sudo python3 source_import.py --config my-config.json --again --apply'


class DriveGone(Exception):
    """The destination drive is no longer the mounted drive it was: the whole import stops
    (not just this source), before anything more is written."""


# The kernel's table of what is mounted where (a fixed file, read fresh each time).
MOUNT_TABLE = Path('/proc/self/mountinfo')


def mount_id(root):
    """The kernel's ID of the mount at `root`, or None when nothing is mounted there. A
    new mount (the drive plugged in again, or another one) gets a new ID."""
    found = None
    for line in MOUNT_TABLE.read_text(encoding='utf-8', errors='replace').splitlines():
        fields = line.split()
        # Spaces and other odd characters appear as octal escapes (\040 for a space).
        point = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]) if len(fields) > 4 else None
        if point == str(root):
            found = fields[0]  # the last one mounted there is the one in use
    return found


class DriveGuard:
    """The destination's own drive, remembered while it is mounted. Checked before each
    file and again before it is published: if the drive was unmounted, a copy would land
    in the empty folder underneath, on the system disk, and could fill it."""

    def __init__(self, root):
        self.root = Path(root)
        self.mount = mount_id(self.root)
        if self.mount is None:
            raise DriveGone('Destination drive is not mounted')
        self.device = None  # the drive's own device number, from the first folder checked

    def check(self, path):
        path = Path(path)
        while not path.exists() and path != self.root and self.root in path.parents:
            path = path.parent  # a folder still to be made: check where it will be made
        try:
            device = os.stat(path).st_dev
        except OSError:
            device = None
        if self.device is None:
            self.device = device
        self.same(device)

    def check_fd(self, fd):
        """The same check for an open folder or file (its handle, not its name)."""
        try:
            device = os.fstat(fd).st_dev
        except OSError:
            device = None
        if self.device is None:
            self.device = device
        self.same(device)

    def same(self, device):
        if mount_id(self.root) != self.mount or device is None or device != self.device:
            raise DriveGone('The destination drive is no longer mounted; the import stopped before writing more')


class IncompleteSource(RuntimeError):
    """Parts of a source could not be read; `paths` are relative to the source folder."""

    def __init__(self, paths):
        self.paths = paths
        super().__init__(filled('Could not read: {paths}', paths=listed([technical(p) for p in paths[:5]], 'plain')))


# Folders are opened one name at a time, each inside the one before, never following a
# symlink. A source folder (a download client's, say) and the library folders can be
# changed by the apps' containers while a copy runs: a file or folder swapped for a
# symlink between the checks and the copy could otherwise make NekoServer (which runs as
# root) read a file from outside the source, or write one outside the library.
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def rename_at(folder, old, new):
    """Rename `old` to `new` inside the open `folder`, never over something already there
    (FileExistsError). Raises RuntimeError without Linux renameat2."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    if rename is None:
        raise RuntimeError('Linux renameat2 is needed to publish files safely')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(folder, os.fsencode(old), folder, os.fsencode(new), 1) != 0:  # RENAME_NOREPLACE
        code = ctypes.get_errno()
        raise (FileExistsError if code == errno.EEXIST else OSError)(code, os.strerror(code), new)


def make_folder(parent, name, mode, uid, gid):
    """Make the folder `name` inside the open `parent` with its owner and mode already set
    (made under a temporary name, then moved into place, as ensure_directory does)."""
    temp = '.' + name + '.neko-new'
    try:
        os.rmdir(temp, dir_fd=parent)  # left by a run cut off here (never a symlink: rmdir refuses one)
    except OSError:
        pass
    os.mkdir(temp, mode, dir_fd=parent)
    set_owner(parent, temp, mode, uid, gid)
    try:
        rename_at(parent, temp, name)
    except FileExistsError:
        os.rmdir(temp, dir_fd=parent)  # made meanwhile by something else: that one stays
    except (OSError, RuntimeError):
        # A filesystem without no-replace renames (FAT, say): made in place.
        os.rmdir(temp, dir_fd=parent)
        os.mkdir(name, mode, dir_fd=parent)
        set_owner(parent, name, mode, uid, gid)


def set_owner(parent, name, mode, uid, gid):
    """Owner and mode of a folder just made, through its own handle (not its name)."""
    folder = os.open(name, FOLDER, dir_fd=parent)
    try:
        if uid is not None:
            os.fchown(folder, uid, gid)
        os.fchmod(folder, mode)  # after the owner change, whatever the umask
    finally:
        os.close(folder)


def open_folder(path, mode=None, uid=None, gid=None):
    """A handle on the folder `path`, opened from / one name at a time without following
    any symlink (OSError if one is in the way). With `mode`, missing folders are made."""
    folder = os.open('/', FOLDER)
    try:
        for name in Path(path).parts[1:]:
            try:
                inner = os.open(name, FOLDER, dir_fd=folder)
            except FileNotFoundError:
                if mode is None:
                    raise
                make_folder(folder, name, mode, uid, gid)
                inner = os.open(name, FOLDER, dir_fd=folder)
            os.close(folder)
            folder = inner
    except BaseException:
        os.close(folder)
        raise
    return folder


def identity(info, stable=True):
    """What makes a file the one that was planned: its drive and inode, or on a
    filesystem without stable inode numbers its drive, size and date."""
    return (info.st_dev, info.st_ino) if stable else (info.st_dev, info.st_size, info.st_mtime_ns)


def open_source(current, stat, stable=True):
    """The source file, opened without following a symlink anywhere below the source
    folder, and checked to be the very file that was planned (see identity(), a regular
    file). Anything else means the source changed since it was checked."""
    parent = open_folder(current.parent)
    try:
        reader = os.open(current.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    finally:
        os.close(parent)
    info = os.fstat(reader)
    if not S_ISREG(info.st_mode) or identity(info, stable) != identity(stat, stable):
        os.close(reader)
        raise SourceChanged(SOURCE_CHANGED)
    return reader


def fd_digest(fd):
    h = hashlib.sha256()
    offset = 0
    while chunk := os.pread(fd, 1024 * 1024, offset):
        h.update(chunk)
        offset += len(chunk)
    return h.hexdigest()


def remove_partial(parent, temp):
    """A partial copy left by an interrupted run is removed (only a plain file)."""
    try:
        info = os.stat(temp, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not S_ISREG(info.st_mode):
        raise RuntimeError('Unsafe partial import')
    os.unlink(temp, dir_fd=parent)


def copy_into(reader, writer, stat):
    """Stream the source into the new file, then check both: the source kept its size
    and date while it was read, and the copy on disk holds the same bytes."""
    while chunk := os.read(reader, 1024 * 1024):
        write_all(writer, chunk)
    os.fsync(writer)
    # Dropped from memory, so the copy is read back from the drive: read from memory, a
    # drive that did not keep the bytes passed (as neko_common.copy_checked_into does).
    os.posix_fadvise(writer, 0, 0, os.POSIX_FADV_DONTNEED)
    after = os.fstat(reader)
    if after.st_size != stat.st_size or after.st_mtime_ns != stat.st_mtime_ns or fd_digest(writer) != fd_digest(reader):
        raise SourceChanged(SOURCE_CHANGED)


def write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def publish_at(parent, temp, name, expected):
    """Publish the finished copy `temp` as `name` inside the open `parent`, never over an
    existing file: a hard link (no symlink followed), or a no-replace rename on drives
    without hard links (exFAT). `expected` is the copy's own (device, inode): a file
    put in its place meanwhile is never published."""
    try:
        os.link(temp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS):
            raise
        rename_at(parent, temp, name)
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (info.st_dev, info.st_ino) != expected:
        raise RuntimeError('Library folder changed during import')
    os.fsync(parent)


def copy_mode(original):
    """A copy's permissions: read and written by the library's owner and group (the media
    apps), and readable by other accounts only when the original was (Samba may use another
    account than the library's owner). A copy is never more open than its original."""
    return 0o660 | (original.st_mode & 0o004)


def import_file(current, dest, stat, uid, gid, guard=None, stable=True):
    """Copy one file next to its destination, check it, then publish it (never over an
    existing file). The destination drive is checked before writing and before publishing.
    Source and library folders are used through handles opened without following
    symlinks, so a folder or file swapped meanwhile can't send the copy elsewhere."""
    if guard:
        guard.check(dest.parent)
    reader = open_source(current, stat, stable)
    parent = None
    try:
        parent = open_folder(safe_path(dest.parent), 0o2775, uid, gid)
        if guard:
            guard.check_fd(parent)
        # A short name of its own: a 255-byte name plus a suffix would be too long.
        temp = partial_name(dest.name)
        remove_partial(parent, temp)
        writer = os.open(temp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=parent)
        try:
            copy_into(reader, writer, stat)
            os.fchmod(writer, copy_mode(stat))
            if uid is not None:
                os.fchown(writer, uid, gid)
            # The original's date, so a later run recognises the copy without reading both.
            os.utime(writer, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            if guard:
                guard.check_fd(writer)
            mine = os.fstat(writer)
            publish_at(parent, temp, dest.name, (mine.st_dev, mine.st_ino))
        finally:
            os.close(writer)
            try:
                os.unlink(temp, dir_fd=parent)
            except FileNotFoundError:
                pass
    finally:
        os.close(reader)
        if parent is not None:
            os.close(parent)


def legacy_target(folder, media, category):
    """Where releases before 0.39.5 put this source: a folder of its own inside the
    library. Jellyfin read that folder as one TV show (with the real shows as its
    seasons), and the Arr apps as one movie, artist or show."""
    identity = hashlib.sha256((category + '\0' + str(folder.resolve())).encode()).hexdigest()[:16]
    return safe_path(Path(media) / 'library' / category / ('source-' + identity))


def import_target(folder, media, category):
    """The library folder itself (library/tv, say), checked not to overlap the source:
    each show, movie or artist folder of the source lands where Jellyfin, Navidrome and
    the Arr apps look for one. A file already there that differs is never replaced."""
    target = safe_path(Path(media) / 'library' / category)
    managed = target.resolve()
    here = folder.resolve()
    if here == managed or managed in here.parents or here in managed.parents:
        raise Said('This folder is inside the NekoServer library (or holds it), so it cannot be copied into it')
    return target


def move_legacy(folder, media, category, guard=None):
    """Move what an earlier release imported into this source's own folder up into the
    library, folder by folder (same drive: a rename, nothing copied). Names already in
    the library stay where they are; they are returned so the report can name them."""
    legacy = legacy_target(folder, media, category)
    if not legacy.is_dir():
        return []
    if guard:
        guard.check(legacy)
    left = []
    for item in sorted(legacy.iterdir()):
        if item.is_symlink():
            left.append(item.name)
            continue
        try:
            rename_no_replace(item, legacy.parent / item.name)
        except FileExistsError:
            left.append(item.name)
    if not left:
        legacy.rmdir()
    return left


SAMPLE = 1024 * 1024  # bytes of each piece same_samples compares


def same_samples(first, second, size):
    """Whether two files of the same `size` hold the same bytes at their start, middle and
    end (all of them when they are small): a quick first look (see already_copied), which
    finds most different files (a copy cut off and filled up, another file put in its
    place) without reading them whole."""
    places = sorted({0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)})
    try:
        with first.open('rb') as one, second.open('rb') as two:
            for place in places:
                one.seek(place)
                two.seek(place)
                if one.read(SAMPLE) != two.read(SAMPLE):
                    return False
    except OSError:
        return False
    return True


def already_copied(current, dest, apply=False):
    """True when `dest` is the copy of `current` an earlier run made; False when it is a
    different file (never replaced). Same size, the same three pieces (same_samples, a
    quick first look), then the whole contents: only reading both whole sees a difference
    anywhere in them, such as a source changed after its copy was made or a copy damaged on
    the library drive. This is asked only when an import runs again (`--again`)
    or carries on after being cut off. A preview (without `apply`) takes the quick look
    alone: only the run that copies reads both whole, once. A match from before 0.39.5
    (another date) takes its original's date."""
    if dest.is_symlink() or not dest.is_file():
        return False  # a symlink there is never "the copy"
    have, want = dest.stat(), current.stat()
    if have.st_size != want.st_size:
        return False
    if not same_samples(current, dest, want.st_size) or (apply and digest(current) != digest(dest)):
        return False
    if apply and have.st_mtime_ns != want.st_mtime_ns:
        os.utime(dest, ns=(have.st_atime_ns, want.st_mtime_ns), follow_symlinks=False)
    return True


def unfinished_files(folder, downloading, leftovers):
    """The test strict_files asks of each file name: a file still being downloaded
    (TEMPORARY) or a download program's own leftover (LEFTOVERS) is left out, and its path,
    relative to the source, goes into `downloading` or `leftovers` when they are kept."""

    def unfinished(here, name):
        if not name.endswith(LEFTOVERS + TEMPORARY):
            return False
        if name.endswith(LEFTOVERS):
            noted = leftovers
        else:
            noted = downloading
        if noted is not None:
            noted.append(shown_name((Path(here) / name).relative_to(folder)))
        return True

    return unfinished


def listed_files(folder, unfinished):
    """Every file of the source, listed strictly: a folder that cannot be read makes the
    source incomplete, with the places that could not be read."""
    try:
        return strict_files(folder, unfinished)
    except UnreadableEntries as exc:
        raise IncompleteSource(
            [Path(p).relative_to(folder).as_posix() if Path(p).is_relative_to(folder) else '.' for p, _ in exc.problems]
        ) from None


def planned_copies(
    folder, target, apply=False, conflicts=None, downloading=None, leftovers=None, links=None, known=None
):
    """[(file, where it goes, its stat)] for every file not imported yet. Strict listing:
    a folder that cannot be read makes this source incomplete (nothing is copied),
    instead of silently leaving an album out. A different file already at a file's place
    in the library (another source's `folder.jpg`, one Sonarr replaced) is kept and the
    file left out: its path, relative to the source, goes into `conflicts`. A file still
    being downloaded (TEMPORARY) is left out too, its path in `downloading`; a download
    program's own leftover (LEFTOVERS) likewise, its path in `leftovers`.
    With `links` (a list), a file that has several names in the source (hard links, as
    download programs and the Arr apps make them) is planned once: each further name
    goes into `links` as (file, where it goes, its stat, where the first name goes), to
    be made a hard link in the library, so it is neither counted for room nor copied twice.
    `known`: the names (relative to the source) of the files copied by earlier imports,
    which are not copied again while their show, movie or artist folder is still in the
    library, even when Sonarr, Radarr or Lidarr renamed, replaced or deleted them there
    since. With that folder gone (a new library drive), they are copied again. A file lying
    loose in the source has the library folder itself as its folder: its copy counts as
    still there while any file or folder of this source's earlier copies is (another
    source's files in a new library folder do not count). Each file listed now is added to it."""
    found = listed_files(folder, unfinished_files(folder, downloading, leftovers))
    entries, first, stable = [], {}, {}
    known = set() if known is None else known
    kept = any((target / Path(name).parts[0]).exists() for name in known)
    for found_path, _ in sorted(found):
        current = safe_path(found_path)
        dest = safe_path(target / current.relative_to(folder))
        relative = current.relative_to(folder)
        name = shown_name(relative)
        home_kept = (target / relative.parts[0]).exists() if len(relative.parts) > 1 else kept
        copied_before = name in known and home_kept
        known.add(name)
        # lstat: the file itself (strict_files found it a regular file, never a symlink).
        stat = current.lstat()
        same_file = several_names(stat, current, stable) if links is not None else None
        if already_there(current, dest, folder, apply, conflicts, same_file, first):
            continue
        if copied_before:
            continue
        if same_file in first:
            links.append((current, dest, stat, first[same_file]))
            continue
        if same_file:
            first[same_file] = dest
        entries.append((current, dest, stat))
    return entries


def already_there(current, dest, folder, apply, conflicts, same_file, first):
    """A file is at `dest` already (noted as note_conflict does, and an earlier copy of a
    file with several names kept in `first` for the further names): True; else False."""
    if not (dest.exists() or dest.is_symlink()):
        return False
    if note_conflict(current, dest, folder, apply, conflicts) and same_file:
        first.setdefault(same_file, dest)  # copied by an earlier run: linked to as well
    return True


def several_names(stat, current, stable):
    """(drive, inode) of a file that has more than one name (hard links), else None.
    Only where inode numbers are kept (stable_inodes, asked once per drive: `stable`)."""
    if stat.st_nlink < 2:
        return None
    if stat.st_dev not in stable:
        stable[stat.st_dev] = stable_inodes(current.parent)
    return (stat.st_dev, stat.st_ino) if stable[stat.st_dev] else None


def note_conflict(current, dest, folder, apply, conflicts):
    """A file already at `dest`: an earlier copy of `current` (nothing to do: True), or a
    different file, kept and noted in `conflicts` (raised when no list is kept)."""
    if already_copied(current, dest, apply):
        return True
    if conflicts is None:
        raise RuntimeError('Existing imported file differs; refusing overwrite')
    conflicts.append(current.relative_to(folder).as_posix())
    return False


def link_copy(current, dest, stat, first, uid, gid, guard=None):
    """Make `dest` a hard link to `first`, the library's copy of the same source file
    under its first name, so the file is in the library once, as it is in the source.
    False when that can't be done (the first copy is not there, or the drive has no hard
    links): the caller then copies the file like any other."""
    now = current.lstat()
    if identity(now) != identity(stat) or (now.st_size, now.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        raise SourceChanged(SOURCE_CHANGED)
    try:
        have = os.stat(first, follow_symlinks=False)
    except OSError:
        return False
    # Copies keep their original's size and date: anything else there is not that copy.
    if not S_ISREG(have.st_mode) or (have.st_size, have.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        return False
    if guard:
        guard.check(dest.parent)
    source = open_folder(first.parent)
    try:
        parent = open_folder(safe_path(dest.parent), 0o2775, uid, gid)
        try:
            if guard:
                guard.check_fd(parent)
            os.link(first.name, dest.name, src_dir_fd=source, dst_dir_fd=parent, follow_symlinks=False)
            os.fsync(parent)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV, errno.EMLINK):
                raise
            return False
        finally:
            os.close(parent)
    finally:
        os.close(source)
    return True


def hard_links_work(folder):
    """Whether the library drive at `folder` (or the nearest folder above it that is
    there) takes hard links: a file is made and linked there, and both are removed.
    False when that can't be tried (no right to write there, say), so room is never
    counted short."""
    place = Path(folder)
    while not place.is_dir() and place != place.parent:
        place = place.parent
    probe = place / f'.neko-link-test-{os.getpid()}'
    second = place / f'.neko-link-test-{os.getpid()}-2'
    try:
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
    except OSError:
        return False
    try:
        os.link(probe, second, follow_symlinks=False)
    except OSError:
        return False
    else:
        os.unlink(second)
        return True
    finally:
        os.unlink(probe)


def configured_folder(source):
    """The folder the source list names, whether or not it is there now."""
    value = source.get('mounted_path') if source.get('type') == 'remote' else source.get('path')
    return Path(value) if value and Path(value).is_absolute() else None


# Folders of an earlier import that could not be moved up, by their number.
LEGACY_LEFT = {
    'one': (
        'An earlier import of this source is in {folder} in the library; this folder could not be moved up because '
        'the library already has a folder of that name: {names}. Compare and merge them by hand, then run setup again.'
    ),
    'other': (
        'An earlier import of this source is in {folder} in the library; these folders could not be moved up because '
        'the library already has a folder of that name: {names}. Compare and merge them by hand, then run setup again.'
    ),
}


def legacy_left(left, folder, media, category):
    return {
        'status': 'needs_setup',
        'copied': 0,
        'reason': counted(
            len(left), LEGACY_LEFT, folder=as_given(legacy_target(folder, media, category).name), names=first_ten(left)
        ),
    }


def copy_source(source, media, apply=False, uid=None, gid=None, guard=None, progress=None, known=None):
    """One source copied (or previewed) into `media`'s library: its report row. `known`:
    as planned_copies; the files that could not be copied are taken out of it again.
    `progress(files_done, bytes_done, files_total, bytes_total)`, when given, is told
    before the first file and after each one (the dashboard shows it, copy_entries)."""
    category = source.get('category')
    if category not in ('movies', 'tv', 'music'):
        raise RuntimeError('Invalid media category')
    try:
        folder = source_folder(source)
    except SourceGone:
        earlier = while_unplugged(source, media, category, apply, guard)
        if earlier:
            return earlier
        raise
    if folder is None:
        return {'status': 'reference_only', 'copied': 0, 'reason': 'Configure this indexer through Prowlarr'}
    target = import_target(folder, media, category)
    left = move_legacy(folder, media, category, guard) if apply else []
    if left:
        return legacy_left(left, folder, media, category)
    conflicts, downloading, leftovers, links = [], [], [], []
    entries = planned_copies(folder, target, apply, conflicts, downloading, leftovers, links, known)
    # On a library drive that takes no hard links (exFAT, some NAS shares), each further
    # name is copied as a file of its own, so its room is counted too.
    linkable = not links or hard_links_work(target)
    required = room_checked(media, entries, links, linkable)
    copied_again = []
    skipped = copy_entries(entries, folder, uid, gid, guard, links, progress, copied_again) if apply else []
    if known is not None:
        known.difference_update(skipped)
    copied = len(entries) + len(links) - len(skipped) if apply else 0
    result = {
        'status': 'copied' if apply else 'preview',
        'copied': copied,
        'new_files': len(entries) + len(links),
        'bytes': required,
        'destination': str(target),
    }
    result = with_downloading(with_skipped(with_conflicts(result, conflicts), skipped), downloading)
    if not apply and not linkable:
        copied_again = [stat for _, _, stat, _ in links]
    return with_links(with_leftovers(result, leftovers), links, copied_again)


def room_checked(media, entries, links, linkable):
    """The bytes the copies need on `media`'s library drive; Said when they do not fit."""
    required = sum(stat.st_size for _, _, stat in entries)
    if not linkable:
        required += sum(stat.st_size for _, _, stat, _ in links)
    room = shutil.disk_usage(media)
    # What the library drive keeps free for downloads, imports and streaming, never filled.
    free = max(0, room.free - neko_common.room_to_keep(room))
    if required > free:
        raise Said(
            # Says how much is missing: rounded, both sizes could read "1.5 GB".
            f'Nothing was copied: it needs {size_words(required)} and the library drive has {size_words(free)} free '
            f'besides the 5 GB or 5% it keeps free ({size_words(required - free)} too little). Free some room or take '
            'this folder out of the source list'
        )
    return required


def shown_name(path):
    """A file name as it can be printed and saved in the report, even one that is not
    UTF-8 (its odd bytes shown as \\xe9)."""
    return os.fsencode(str(path)).decode('utf-8', 'backslashreplace')


def copy_entries(entries, folder, uid, gid, guard, links=(), progress=None, copied_again=None):
    """Copy each planned file, then give each further name of a file with several names
    (`links`, see planned_copies) its hard link; returns the ones skipped because their
    name could not be used (relative to the source), so one odd name never stops the
    whole source. A further name that could not be linked is copied, its stat added to
    `copied_again`; when the drive has no room left for that copy, the import stops with
    how much is missing. `progress`: told the files and bytes done of the total, before
    the first file and after each one (a hard link takes no bytes; a further name copied
    instead adds its size to both)."""
    skipped, stable = [], {}
    planned = [(*entry, None) for entry in entries] + list(links)
    count = CopyCount(sum(stat.st_size for _, _, stat in entries))
    if progress:
        progress(0, 0, len(planned), count.bytes_total)
    for done, entry in enumerate(planned, 1):
        current, stat = entry[0], entry[2]
        if stat.st_dev not in stable:
            stable[stat.st_dev] = stable_inodes(current.parent)
        copy_one(entry, folder, (uid, gid, guard), stable[stat.st_dev], copied_again, count, skipped)
        if progress:
            progress(done, count.bytes_done, len(planned), count.bytes_total)
    return skipped


class CopyCount:
    """The bytes to copy in all, and those copied so far (for copy_entries' progress)."""

    def __init__(self, bytes_total):
        self.bytes_total = bytes_total
        self.bytes_done = 0


def copy_one(entry, folder, owner, inodes_kept, copied_again, count, skipped):
    """One planned file copied, or a further name of a file made its hard link (a copy when
    the drive will not link it). `owner`: (uid, gid, guard) for import_file."""
    current, dest, stat, first = entry
    uid, gid, guard = owner
    try:
        if first is None or not link_copy(current, dest, stat, first, uid, gid, guard):
            if first is not None:
                room_for_one_more(first.parent, stat.st_size)
                if copied_again is not None:
                    copied_again.append(stat)
                count.bytes_total += stat.st_size
                first = None  # copied: its bytes count as done below
            import_file(current, dest, stat, uid, gid, guard, inodes_kept)
    except UnicodeError:
        skipped.append(shown_name(current.relative_to(folder)))
    except SourceChanged:
        raise SourceChanged(shown_name(current.relative_to(folder))) from None
    count.bytes_done += stat.st_size if first is None else 0


def room_for_one_more(folder, size):
    """Said (Said) when the library drive has no room for one more copy of `size` bytes:
    a further name the drive would not link, copied instead."""
    free = shutil.disk_usage(folder).free
    if size > free:
        raise Said(
            f'Copying stopped: the library drive does not take hard links, so a file the source holds under two '
            f'names needs {size_words(size)} more and the drive has {size_words(free)} free. The files before it '
            'were copied. Free some room, then copy again'
        )


# The first ten names of a report row, and how many more there are.
AND_MORE = {'one': '{shown} and {count} more', 'other': '{shown} and {count} more'}
# Files left out, by their number: {count} the number, {names} the first ten.
SKIPPED = {
    'one': (
        '{count} file was not copied because its name could not be used (rename it, then copy again with '
        '--again): {names}'
    ),
    'other': (
        '{count} files were not copied because their names could not be used (rename them, then copy again with '
        '--again): {names}'
    ),
}
STILL_DOWNLOADING = {
    'one': (
        '{count} file was still being downloaded (or written) and was not copied: {names}. When it has finished, '
        'copy it with  {again}  (in the NekoServer folder)'
    ),
    'other': (
        '{count} files were still being downloaded (or written) and were not copied: {names}. When they have '
        'finished, copy them with  {again}  (in the NekoServer folder)'
    ),
}
CONFLICTS = {
    'one': (
        '{count} file was left out because the library already has a different file at that place (kept as it '
        'is): {names}'
    ),
    'other': (
        '{count} files were left out because the library already has a different file at that place (kept as '
        'they are): {names}'
    ),
}


def first_ten(names):
    """The first ten names, and how many more there are: a report row names at most ten."""
    shown = listed([as_given(name) for name in names[:10]], 'plain')
    return counted(len(names) - 10, AND_MORE, shown=shown) if len(names) > 10 else shown


def files_said(forms, names, **named):
    """A sentence about files, by their number, naming the first ten."""
    return counted(len(names), forms, count=number(len(names)), names=first_ten(names), **named)


def with_said(result, said):
    """The report row with one more sentence after its reason."""
    result['reason'] = (
        filled('{reason}. {said}', reason=without_stop(result['reason']), said=said) if result.get('reason') else said
    )
    return result


def with_skipped(result, skipped):
    """The report row, naming the files whose names could not be copied."""
    if skipped:
        result['skipped_names'] = len(skipped)
        with_said(result, files_said(SKIPPED, skipped))
    return result


def with_downloading(result, downloading):
    """The report row, naming the files left out because they were still being downloaded:
    the source counts as imported, so without this the finished download would never be
    copied and nothing would say so."""
    if downloading:
        result['still_downloading'] = len(downloading)
        with_said(result, files_said(STILL_DOWNLOADING, downloading, again=technical(AGAIN)))
    return result


def with_leftovers(result, leftovers):
    """The report row, naming a download program's own files that were left out: they
    are no media, and there is nothing to do about them."""
    if leftovers:
        result['download_leftovers'] = len(leftovers)
        with_said(
            result,
            filled(
                "Left out, as a download program's own files and no films, shows or music (qBittorrent's .parts): "
                '{names}',
                names=first_ten(leftovers),
            ),
        )
    return result


def with_links(result, links, copied_again=()):
    """The report row, saying what became of files with several names: kept once (a link
    in the library, no room of its own), or copied again where the library drive takes no
    hard links (`copied_again`: their stats), with the room that takes."""
    if not links:
        return result
    result['hard_links'] = len(links) - len(copied_again)
    said = []
    if len(links) > len(copied_again):
        count = neko_common.file_count(len(links) - len(copied_again))
        said.append(
            f'Kept once in the library: {count} that the source holds under a second name (hard links, as download '
            'programs and Sonarr or Radarr make them). Each second name is a link there too and takes no room of its own'
        )
    if copied_again:
        result['copied_twice'] = len(copied_again)
        count = neko_common.file_count(len(copied_again))
        room = size_words(sum(stat.st_size for stat in copied_again))
        said.append(
            f'Copied again: {count} that the source holds under a second name, because the library drive does not '
            f'take hard links. Each second name is a copy of its own and takes room ({room} in all, counted above)'
        )
    for line in said:
        result['reason'] = result['reason'] + '. ' + line if result.get('reason') else line
    return result


def while_unplugged(source, media, category, apply, guard):
    """The row for a source that isn't there now but that a release before 0.39.5 (which
    kept no record) imported: its folder in the library moves up even with the source
    unplugged, and it was copied before. None when there was no earlier import."""
    named = configured_folder(source)
    if not named or not legacy_target(named, media, category).is_dir():
        return None
    left = move_legacy(named, media, category, guard) if apply else []
    if left:
        return legacy_left(left, named, media, category)
    return {
        'status': 'imported_earlier',
        'copied': 0,
        'reason': 'Source not connected now; its files were copied before',
    }


def with_conflicts(result, conflicts):
    """The report row, naming the files left out because the library has others there."""
    if conflicts:
        result['kept_library_version'] = len(conflicts)
        result['reason'] = files_said(CONFLICTS, conflicts)
    return result


# A source whose folders or files could not be read, by their number.
UNREADABLE = {
    'one': 'Nothing was copied: {count} folder or file could not be read: {paths}',
    'other': 'Nothing was copied: {count} folders or files could not be read: {paths}',
}


# The record of finished imports, on the app SSD.
RECORD = Path('config', 'imported-sources.json')


def finished_imports(record_path):
    """{source key: category} of the sources whose import finished (empty when none or
    the record can't be read)."""
    try:
        finished = json.loads(record_path.read_text()).get('finished', {})
    except (OSError, ValueError, AttributeError):
        return {}
    return finished if isinstance(finished, dict) else {}


def copied_files(record_path):
    """{source key: [names of its files copied into the library]} (empty when none or the
    record can't be read): a copy asked for again copies only the others."""
    try:
        files = json.loads(record_path.read_text()).get('files', {})
    except (OSError, ValueError, AttributeError):
        return {}
    return files if isinstance(files, dict) else {}


def save_finished(record_path, finished, files):
    record_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(record_path, {'format': 'neko-imported-sources-v1', 'finished': finished, 'files': files})


def gone(source, finished):
    """A source folder that isn't there: unplugged after its import finished is nothing
    left to do; never imported is a step left."""
    if source_key(source) in finished:
        return {
            'status': 'imported_earlier',
            'copied': 0,
            'reason': 'Source not connected now; its files were copied before',
        }
    return {
        'status': 'needs_setup',
        'reason': 'Source folder not found: connect the drive, or take it out of the source list',
    }


def not_mounted_yet(source, finished):
    """An automount share that did not connect: not "not found", since its folder is
    there; a finished import is still nothing left to do."""
    if source_key(source) in finished:
        return gone(source, finished)
    return {
        'status': 'needs_setup',
        'reason': 'The network share is not mounted yet: it did not connect when the import '
        'opened it. Check that the NAS is on and the share works (open the folder), then run setup again',
    }


def import_one(source, root, apply, owner, guard, finished, again=False, progress=None, files=None):
    """One source copied into `root`'s library: its row for the report. A finished
    import is recorded in `finished`, and not done again unless asked (`again`): Sonarr,
    Radarr or Lidarr may since have renamed or replaced those files in the library, and a
    second copy would bring the originals back. Asked again, only the files not copied
    before are copied (`files`, copied_files). DriveGone stops the whole import."""
    if source_key(source) in finished and not again:
        return {
            'status': 'imported_earlier',
            'copied': 0,
            'reason': f'Copied before; not copied again (to copy what is new in it, in the NekoServer folder: {AGAIN})',
        }
    files = {} if files is None else files
    known = set(files.get(source_key(source)) or ())
    try:
        result = copy_source(source, root, apply, *owner, guard, progress, known)
    except NotMountedYet:
        return not_mounted_yet(source, finished)
    except SourceGone:
        return gone(source, finished)
    except SourceChanged as exc:
        return {
            'status': 'needs_setup',
            'reason': filled(
                'A file changed while it was being copied (another program may still be writing it): {file}. The '
                'files before it were copied; run setup again when it is finished.',
                file=str(exc),
            ),
        }
    except Said as exc:
        return {'status': 'needs_setup', 'reason': str(exc)}
    except IncompleteSource as exc:
        # Only paths inside the source are reported, never the source's own location.
        return {
            'status': 'needs_setup',
            'reason': counted(
                len(exc.paths), UNREADABLE, paths=listed([technical(p) for p in exc.paths[:10]], 'plain')
            ),
        }
    except (RuntimeError, OSError, KeyError, ValueError) as exc:
        if getattr(exc, 'errno', None) == errno.ENOSPC:
            # The library drive filled up while it copied (downloads write there too).
            return {
                'status': 'needs_setup',
                'reason': 'The library drive is full, so copying stopped part-way; the files before it were '
                'copied. Free some room on it, then copy again',
            }
        return {
            'status': 'needs_setup',
            'reason': 'Source inaccessible, unmounted, overlapping, changed, unsafe or conflicting; inspect source before retry',
        }
    if apply and result['status'] in ('copied', 'imported_earlier'):
        finished[source_key(source)] = source.get('category')
        files[source_key(source)] = sorted(known)
    return result


def run(config, sources, apply=False, verify=None, again=False, progress=None):
    media = neko_common.mount_path(config['media_mount'])
    data = neko_common.mount_path(config['data_mount'])
    if not mounted_here(media) or not mounted_here(data):
        raise RuntimeError('Mounted data SSD and media HDD required')
    uid, gid = int(config['media'].get('uid', 1000)), int(config['media'].get('gid', 1000))
    if apply and (uid <= 0 or gid <= 0):
        raise RuntimeError('Positive media UID/GID required')
    if apply and os.geteuid() != 0:
        raise RuntimeError('Use sudo to create media owned by the configured UID/GID')
    rows = []
    record_path = data / RECORD
    finished, files = finished_imports(record_path), copied_files(record_path)
    owner = (uid, gid) if apply else (None, None)
    # Music goes where setup put it (on the SSD or the media drive), where Navidrome and
    # Lidarr look. Films and shows go to the drive their library is on (the media drive
    # unless placed elsewhere).
    music = neko_common.files_root(config, 'music')
    films = neko_common.files_root(config, 'movies')
    guards = {root: DriveGuard(root) for root in {data, media, music, films}} if apply else {}
    for index, source in enumerate(sources):
        root = music if source.get('category') == 'music' else films
        result = import_one(source, root, apply, owner, guards.get(root), finished, again, progress, files)
        # Inventory may contain private URLs; reports never serialize source entries.
        rows.append(dict(source_number=index + 1, category=source.get('category'), **result))
    if verify:
        verify()
    if apply:
        save_finished(record_path, finished, files)
    atomic_json(data / 'reports' / 'source-import.json', {'apply': apply, 'sources': rows})
    return 1 if any(r['status'] == 'needs_setup' for r in rows) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=checked_settings, default=default_settings(Path(__file__).parent))
    parser.add_argument('--sources')
    parser.add_argument('--data-root')
    parser.add_argument('--media-root')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument(
        '--selected-only',
        action='store_true',
        help='Copy only inventory entries explicitly selected in the source wizard',
    )
    parser.add_argument(
        '--again', action='store_true', help='Copy what is new in sources copied before (they are skipped otherwise)'
    )
    args = parser.parse_args(argv)
    try:
        # The settings file comes from the command line: as the source list, it is read
        # only as a .json file, by its real path, never through a link.
        real = os.path.realpath(safe_path(args.config))
        if not (real.startswith(os.sep) and real.endswith('.json')) or '\x00' in real:
            raise RuntimeError(f'the settings file must be a .json file; {args.config} is not one')
        with open(real, encoding='utf-8') as handle:
            config = json.loads(handle.read())
        if args.data_root:
            config['data_mount'] = args.data_root
        if args.media_root:
            config['media_mount'] = args.media_root
        inventory = safe_path(args.sources or str(Path(config['data_mount']) / 'config' / 'media-sources.json'))
        sources = source_list(inventory)
        if args.selected_only:
            sources = [s for s in sources if s.get('copy_to_library') is True]
        if args.apply:
            verify_storage(config)
        result = run(
            config,
            sources,
            args.apply,
            verify=(lambda: verify_storage(config)) if args.apply else None,
            again=args.again,
        )
        if result:
            outcome = 'incomplete; check source-import report'
        elif args.apply:
            outcome = 'complete'
        else:
            outcome = 'preview complete'
        print('Source import:', outcome)
        return result
    except DriveGone as exc:
        print(
            filled(
                'Source import stopped: {why}. Connect the drive again (or restart the computer), then run it again.',
                why=str(exc),
            ),
            file=sys.stderr,
        )
        return 2
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(filled('Source import stopped: {why}. Nothing was copied.', why=stop_reason(exc)), file=sys.stderr)
        return 2


def stop_reason(exc):
    """Why the import could not run, in words: a missing setting named as one (str() of a
    KeyError is the key alone), a system error with the file it was about."""
    if isinstance(exc, KeyError):
        return f'the setting {exc} is missing'
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror + (f' ({exc.filename})' if exc.filename else '')
    return str(exc) or type(exc).__name__


if __name__ == '__main__':
    sys.exit(main())
