"""What a disk that is not in use holds, looked at read-only right before the Drives page erases it:
whether a filesystem on it is empty, and whether it holds backups a NekoServer server made. Nothing
of it is changed: it is opened without its journal being replayed, and closed again."""

import contextlib
import os
import subprocess
import tempfile
from pathlib import Path

from neko_common import LEDGER_NAME

# Read-only for each filesystem this looks into, without replaying the journal of one that was
# unplugged while it was written to.
READ_ONLY = {
    'ext4': 'ro,noload',
    'ext3': 'ro,noload',
    'xfs': 'ro,norecovery',
    'btrfs': 'ro,rescue=nologreplay',
    'exfat': 'ro',
    'vfat': 'ro',
    'ntfs': 'ro',
}
NOTHING_RUNS = ',nosuid,nodev,noexec'
WAIT_SECONDS = 60
# What the weekly USB copy keeps at the top of its drive, and the other backups on the media drive.
BACKUP_SIGNS = (
    LEDGER_NAME,
    '.neko-inventory',
    f'nextcloud/{LEDGER_NAME}',
    'app-settings',
    f'photos/archive/{LEDGER_NAME}',
    'backups/media-applications',
    'backups/monthly',
    'backups/music',
)
# A new ext4 filesystem has this folder of its own.
OWN_FOLDERS = ('lost+found',)


@contextlib.contextmanager
def opened(device, fstype, run=subprocess.run, options=None):
    """The top folder of the filesystem on `device`, opened read-only (or with `options`) in a
    folder of its own that only root can reach, or None when it cannot be opened."""
    options = options or READ_ONLY.get(fstype)
    if options is None:
        yield None
        return
    # Removed only as an empty folder, never with what is in it: a filesystem that did not close is
    # still there.
    folder = tempfile.mkdtemp(prefix='nekoserver-look-')
    try:
        command = ['mount', '-t', fstype, '-o', options + NOTHING_RUNS, str(device), folder]
        if run(command, capture_output=True, timeout=WAIT_SECONDS, check=False).returncode:
            yield None
            return
        try:
            yield Path(folder)
        finally:
            if run(['umount', folder], capture_output=True, timeout=WAIT_SECONDS, check=False).returncode:
                raise RuntimeError(f'The disk {device} could not be closed after it was looked at')
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(folder)


def devices_of(disk, run=subprocess.run):
    """The /dev paths of `disk` and of its partitions."""
    listed = run(['lsblk', '-n', '-l', '-o', 'PATH', disk['path']], capture_output=True, text=True, check=False)
    return listed.stdout.split()


def noted_again(disk, run=subprocess.run):
    """udev told to look at `disk` again, so the next scan shows what is really on it."""
    run(['udevadm', 'trigger', '--action=change', *devices_of(disk, run)], capture_output=True, check=False)
    run(['udevadm', 'settle', '--timeout=60'], capture_output=True, check=False)


def on_the_disk(disk, run=subprocess.run):
    """[{"path", "fstype"}] of the filesystems on `disk` (a storage_jobs.describe row), read from the
    disk itself now. lsblk repeats what udev noted when it last looked, and udev can miss a
    filesystem made since: a disk with files on it then looks blank."""
    found = []
    for path in devices_of(disk, run):
        probe = ['blkid', '-p', '-s', 'TYPE', '-o', 'value', path]
        fstype = run(probe, capture_output=True, text=True, check=False).stdout.strip()
        if fstype:
            found.append({'path': path, 'fstype': fstype})
    return found


def not_shown(disk, read=on_the_disk):
    """Whether a filesystem is on `disk` that its row, and so the page, does not have."""
    shown = {found['path'] for found in disk['filesystems']}
    return any(found['path'] not in shown for found in read(disk))


def empty(folder):
    """Whether nothing was ever put in the filesystem open at `folder`."""
    return not [entry for entry in folder.iterdir() if entry.name not in OWN_FOLDERS]


def holds_backups(folder):
    """Whether the filesystem open at `folder` holds backups NekoServer made."""
    return any((folder / sign).exists() for sign in BACKUP_SIGNS)


def disk_holds_backups(disk, open_it=opened):
    """Whether any filesystem of `disk` (a storage_jobs.describe row) that can be opened does."""
    for found in disk['filesystems']:
        with open_it(found['path'], found['fstype']) as folder:
            if folder is not None and holds_backups(folder):
                return True
    return False


def empty_linux_filesystem(found, open_it=opened):
    """Whether the filesystem `found` (of a disk's row) can be used as it is: it opens, and
    nothing is on it."""
    with open_it(found['path'], found['fstype']) as folder:
        return folder is not None and empty(folder)
