#!/usr/bin/env python3
"""Move your apps drive or your media drive to a new, bigger drive, with both plugged in.
NekoServer never writes to the old drive, so you can go back until you unplug it.

  sudo python3 migrate.py list                      the drives you can move to
  sudo python3 migrate.py move --drive media_hdd --to <UUID>
  sudo python3 migrate.py back [--drive media_hdd]  go back to the old drive (--drive only when both were moved)
  sudo python3 migrate.py resume                    after a restart: finish a move that stopped half way

Before you start, make the new drive's filesystem yourself and leave it empty. NekoServer
never formats a drive. For example: sudo mkfs.ext4 -L neko-media /dev/sdX1
NekoServer keeps a note of how far the move got, so a power cut at any point is put right
(the note: /etc/nekoserver-backups/migrate.json). What `move` does, in order:
1. Checks the new drive: it has a filesystem of its own, on another disk than the old
   drive and the system drive. It is empty and big enough for what the old drive holds.
2. Copies everything while your apps keep running. This is the long part. Owners,
   permissions, hard links, ACLs and extended attributes are copied too.
3. Stops the apps, Docker, Samba and NekoServer's tasks, and copies what changed meanwhile.
4. Compares every file on both drives by its checksum. Any difference stops
   the move, and your apps start again on the old drive, as before.
5. Switches: your server opens the new drive where the old one was (the old line in
   /etc/fstab is saved beside it), the settings name the new drive, and setup runs again,
   without questions and without a system update, so every service knows the new drive.
   Your apps start again. Then your server is checked the way an upgrade checks it: every
   setup step that worked before works again, and every NekoServer service runs this version.
The old drive stays exactly as it was. A move and a NekoServer upgrade never run at the
same time."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

from translatable import counted, filled, listed, number, technical

from neko_common import (
    SETTINGS_HELP,
    read_settings,
    MAINTENANCE_JOURNAL,
    VERSION,
    OPERATION_BUSY,
    OPERATION_LOCK,
    RECOVERY,
    SETUP_LOCK,
    SHARED,
    atomic_json,
    atomic_write,
    checked_settings,
    default_settings,
    ensure_directory,
    held_lock_reason,
    hold_operation,
    json_object,
    mount_path,
    nest_slots,
    read_journal,
    settings_path,
    without_stop,
)

JOURNAL = Path('/etc/nekoserver-backups/migrate.json')
# The words a move says when it changed nothing, or left a drive as it was: one place each, so what
# checks that a move says them only of drives left as they were (tests/foreign_files.py) follows them.
NOTHING_CHANGED = 'Nothing was changed'
UNCHANGED = 'unchanged'
UPGRADE_JOURNAL = RECOVERY['upgrade'][0]
FORMAT = 'neko-migrate-v1'
DRIVES = {'data_ssd': ('data_mount', 'apps drive'), 'media_hdd': ('media_mount', 'media drive')}
# Said when the drive to move or take back is not named, or not one of the two.
WHICH_DRIVE = 'Choose a drive: --drive data_ssd for the apps drive, or --drive media_hdd for the media drive'
FILESYSTEMS = ('ext4', 'xfs', 'btrfs')
STAGING = Path('/mnt/neko-migrate')
FSTAB = Path('/etc/fstab')
# Owners, permissions, hard links, ACLs, extended attributes and sparse files kept, by
# number (the accounts are the same on this PC); never into another filesystem mounted
# inside (-x).
RSYNC = ['rsync', '-aHAXS', '--numeric-ids', '-x']
# Room left free on the new drive beyond what the old one holds.
MARGIN = 1.05
# The services stopped for the last copy: everything that writes to the drives.
WRITERS = (*SHARED['writers'], 'nmb.service', 'nmbd.service')


# What may be passed to a program: a plain word, path, option, UUID= name or a unit
# pattern (nekoserver-*: systemctl matches it itself), never a shell construct or a
# control character (the commands run without a shell anyway).
ARGUMENT = re.compile(r'[A-Za-z0-9_@%+=:,./*-]+')
UNIT = re.compile(r'[A-Za-z0-9_@.-]+\.(?:service|timer|socket|path)')
REFUSED_COMMAND = 'NekoServer did not run a command, because something in it is not a plain word or folder path'


def run(argv, timeout=None, check=True, capture=True, errors=False):
    """`errors` (with `capture` off): what the program says on its error output is kept for the
    caller, while its ordinary output still goes to the terminal."""
    checked = [a for a in argv if ARGUMENT.fullmatch(a)]
    if len(checked) != len(argv):
        raise RuntimeError(REFUSED_COMMAND)
    if errors and not capture:
        return subprocess.run(checked, stderr=subprocess.PIPE, text=True, timeout=timeout, check=check)
    return subprocess.run(checked, capture_output=capture, text=True, timeout=timeout, check=check)


def read(journal=JOURNAL):
    return read_journal(journal, FORMAT)


def record(journal=JOURNAL, **fields):
    saved = read(journal) or {'format': FORMAT, 'started_at': time.time()}
    saved.update(at=time.time(), **fields)
    ensure_directory(journal.parent, 0o700)
    atomic_json(journal, saved)
    return saved


def load_settings(settings):
    from neko_common import take_places

    config = read_settings(settings)
    take_places(config, [settings])  # the Drives page's places
    return settings_path(settings), config


def lsblk():
    """Every filesystem lsblk knows: name, UUID, type, size, mounted where, its disk, and
    how a disk is connected (TRAN: iscsi for a disk on a NAS)."""
    shown = json.loads(
        run(['lsblk', '-J', '-b', '-p', '-o', 'NAME,UUID,FSTYPE,SIZE,MOUNTPOINTS,PKNAME,TYPE,TRAN'], 60).stdout
    )

    def walk(rows):
        for row in rows:
            yield row
            yield from walk(row.get('children') or [])

    return list(walk(shown.get('blockdevices', [])))


def used_bytes(folder):
    stats = os.statvfs(folder)
    return (stats.f_blocks - stats.f_bfree) * stats.f_frsize


def physical_disks(rows, name):
    """The physical disks (sda, nvme0n1) the device `name` is built on: through an
    encrypted (LUKS) layer, LVM or a RAID array, down to the disks themselves. A system
    on /dev/mapper/root is on the disk under its encrypted partition, not on that partition."""
    found, todo, seen = set(), [name], set()
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        same = [r for r in rows if r.get('name') == current]
        parents = [r['pkname'] for r in same if r.get('pkname')]
        if not parents or any(r.get('type') == 'disk' for r in same):
            found.add(current)
        else:
            todo.extend(parents)
    return found


# What Linux itself runs from: the system, its boot and EFI partitions (often on a disk of
# their own), its separate /usr, /var or /home, and its swap.
SYSTEM_MOUNTS = {'/', '/boot', '/boot/efi', '/efi', '/usr', '/var', '/home', '[SWAP]'}


def system_disks(rows):
    """Every physical disk Linux runs from. A Btrfs system over several drives shows its
    folder on one of them only: each drive with that filesystem's UUID is a member too."""
    mounted = [r for r in rows if SYSTEM_MOUNTS & set(r.get('mountpoints') or [])]
    pools = {r['uuid'] for r in mounted if r.get('uuid')}
    members = mounted + [r for r in rows if r.get('uuid') in pools]
    return set().union(*(physical_disks(rows, r['name']) for r in members))


def disk_of(rows, uuid):
    """The physical disks the filesystem `uuid` is on (none when it is not found)."""
    row = next((r for r in rows if r.get('uuid') == uuid), None)
    return physical_disks(rows, row['name']) if row else set()


def on_nas(rows, disks):
    """True when one of `disks` is a disk on a NAS (iSCSI)."""
    return any(r.get('tran') == 'iscsi' for r in rows if r.get('name') in disks)


def setup_would_refuse(inventory, uuid):
    """Why setup's drive step would refuse the filesystem `uuid` after the move (a loop
    device, a filesystem it can't use, an encrypted drive Linux doesn't unlock at start),
    or None. Checked first: a move that switched and then had setup refuse the drive
    could go neither on nor back."""
    from modules import storage

    offered = {device['uuid']: device for device in storage.discover_filesystems(inventory)}
    if uuid not in offered:
        return storage.not_offered(inventory, uuid) or 'setup cannot use this drive'
    return storage.boot_unlock_problem(offered[uuid])


def targets(config, drive, rows=None, used=None, inventory=None):
    """The filesystems `drive` can move to: a supported type, not mounted, on a disk of
    its own (not the old drive's, the other drive's, the USB backup drive's or the
    system's), big enough, and for the SSD on this PC (setup refuses a NAS disk for it).
    Each as (uuid, fstype, size, name); the reasons the others are left out, as words."""
    if rows is None:
        from modules.storage import inventory_now

        rows, inventory = lsblk(), inventory_now()
    from modules import storage
    from storage_jobs import du

    folder = mount_path(config[DRIVES[drive][0]])
    if used is None:
        # A role kept as a folder of the system disk holds that folder, not the whole disk.
        kept = storage.system_folder(config.get('storage', {}).get(drive), drive)
        used = du([folder]) if kept else used_bytes(folder)
    need = int(used * MARGIN)
    taken = set().union(
        *(disk_of(rows, config['storage'][k]['uuid']) for k in DRIVES if config.get('storage', {}).get(k))
    )
    backup = config.get('photos', {}).get('external_backup_uuid')
    backup_disks = disk_of(rows, backup) if backup else set()
    system = system_disks(rows)
    found, left_out = [], []
    for row in rows:
        disks = physical_disks(rows, row.get('name'))
        if not row.get('uuid') or row.get('fstype') not in FILESYSTEMS or disks & (taken | system):
            continue
        why = refused_target(row, need, inventory) or kept_for(drive, rows, disks, backup_disks)
        if why:
            left_out.append(f'{row.get("name")}: {why}')
        else:
            found.append((row['uuid'], row['fstype'], int(row['size']), row.get('name')))
    return found, left_out


def refused_target(row, need, inventory):
    """Why the filesystem can't take the drive (mounted, too small, or one setup would
    refuse), or None. `inventory`: lsblk's tree, for setup's own checks."""
    return why_not(row, need) or (inventory is not None and setup_would_refuse(inventory, row['uuid'])) or None


def kept_for(drive, rows, disks, backup_disks):
    """Why a disk is kept out for this drive: the USB backup's, or a NAS disk for the SSD."""
    if disks & backup_disks:
        return 'this is the USB backup drive, and a backup must stay on a drive of its own'
    if drive == 'data_ssd' and on_nas(rows, disks):
        return (
            'this disk is on the NAS, and the apps drive must be plugged into your server itself, '
            'because it holds the databases'
        )
    return None


def why_not(row, need):
    """Why a filesystem on a disk of its own still can't take the drive, or None."""
    if any(row.get('mountpoints') or []):
        places = [m for m in row['mountpoints'] if m]
        return filled(
            'it is open at {places}, so close it first ({command})',
            places=listed(places),
            command=technical('sudo umount ' + ' '.join(places)),
        )
    if int(row.get('size') or 0) < need:
        return f'it is {int(row.get("size") or 0) / 1e9:.0f} GB, but {need / 1e9:.0f} GB is needed'
    return None


class ForThePage:
    """What a move that a job of the Drives page runs (mirror_copy.py) does otherwise than one from
    the terminal. The job holds the operation lock and keeps a note of its own, which is no reason
    to wait. `own`: the units it needs, never waited for, stopped or counted. `stopped_by`: what
    stopped the move before its switch, so the page can say it in its own words."""

    def __init__(self, own=()):
        self.own, self.stopped_by = own, None


def nothing_at_work(lock=SETUP_LOCK, recovery=None, page=None):
    """Why a move (either way) cannot start now, or None: setup running, an unfinished app
    update, monthly check, upgrade or move, or a backup or app update at work (the
    backups' shared lock, `recovery`). A change from the Drives page that is not finished
    has copies at work at a drive's top (nekoserver-new-...): the whole drive is never
    copied with them. A copy of this file from another release than the server runs is
    refused too: setup after the switch runs this file's release, which would put an older
    one back or not be kept on the SSD at all."""
    import upgrade

    unfinished = unfinished_job(page)
    if unfinished:
        return unfinished
    behind = upgrade.services_behind(VERSION)
    if behind:
        return (
            f'This copy of migrate.py comes with NekoServer {VERSION}, but your server runs another version '
            f'({behind[0]} shows it). Update this folder first: run git pull, or download the version the '
            'dashboard shows. To move the media drive, you can also run the copy saved on the apps drive:  '
            'sudo python3 <apps drive>/installer/releases/v<version the dashboard shows>/migrate.py'
        )
    return held_lock_reason(
        [
            (lock, 'Setup is running (sudo bash install.sh)'),
            (recovery, upgrade.SHARED_LOCK_HELD),
        ]
    )


# A drive move running, or one that stopped half way (upgrade.py says the same).
UNFINISHED_MOVE = (
    'A move to a new drive is not finished yet (if it stopped half way, finish it with: sudo python3 migrate.py resume)'
)


def unfinished_job(page=None):
    """The words of an app update, upgrade, drive move or Drives page change at work or left
    unfinished, or None: the jobs a change that writes into the apps, or moves a drive, waits
    for (the runtime's apps::waits_for, row Settings). The Drives page's note comes before the
    move's: a move with both is the page's own, and is finished there. A move for the page
    (`page`, a ForThePage) does not wait for the page's note."""
    import storage_jobs

    drives_page = (
        storage_jobs.STATE / storage_jobs.JOURNAL,
        'A change on the Drives page is not finished yet (if it stopped half way, restart your server)',
    )
    for path, what in (
        (MAINTENANCE_JOURNAL, 'An app update or the monthly check is not finished yet'),
        (UPGRADE_JOURNAL, 'A NekoServer upgrade is not finished yet'),
        *(() if page else (drives_page,)),
        (JOURNAL, UNFINISHED_MOVE),
    ):
        if Path(path).exists():
            return what
    return None


def recovery_lock(config):
    return mount_path(config['data_mount']) / 'installer/recovery.lock'


def on_the_moved_drive(path, mountpoint):
    """This copy of migrate.py, or the settings, is on the drive being moved, which is
    unmounted during the switch."""
    here = Path(__file__).resolve()
    return any(mountpoint == p or mountpoint in p.parents for p in (Path(path).resolve(), here))


FROM_THE_DOWNLOAD = (
    'This copy of migrate.py, or its settings, is on the {label} itself, and that drive is closed during the '
    'switch. Run this from the NekoServer folder you downloaded onto the system drive, with its my-config.json'
)


def empty(folder):
    """A new filesystem holds nothing but what mkfs makes (lost+found)."""
    return all(p.name == 'lost+found' for p in Path(folder).iterdir())


def mount_staging(uuid, fstype, staging=STAGING):
    ensure_directory(staging, 0o700)
    if os.path.ismount(staging):
        raise RuntimeError(f'another drive is already open at {staging}, so close it first (sudo umount {staging})')
    run(['mount', '-t', fstype, f'UUID={uuid}', str(staging)], 120)
    return staging


class CopyStopped(RuntimeError):
    """A pass of the copy that did not finish: rsync's exit code, its last words, and whether the
    drive it wrote to is full (`full`), so a caller can say that in plain words."""

    def __init__(self, code, said, target):
        self.code, self.said, self.target = code, said, Path(target)
        self.full = any(sign in said for sign in FULL_SIGNS)
        # rsync's last line is its summary ("rsync error: ... (code 23)"): the line before says what.
        told = [line for line in said.splitlines() if line.strip() and not line.startswith('rsync error:')]
        if self.full:
            why = ' because the drive it writes to is full'
        else:
            why = f'. rsync said: {told[-1]}' if told else f' (rsync exit code {code})'
        super().__init__(f'The copy into {target} did not finish{why}')


# What rsync says when the drive it writes to is full, or the account's quota on it used up.
FULL_SIGNS = ('No space left on device', 'Disk quota exceeded')


def copy(source, target, final=False, out=print, again=False, skip=(), only=None, keep_in=None, newest=False):
    """One pass of the copy; the last one (`final`, with the apps stopped) also removes
    from the new drive what was deleted on the old one meanwhile, so whatever is in `target`
    must be the caller's own (copy_to_new proves it, see our_copy). `again`: the new drive
    holds an earlier attempt's copy, whose files are compared by checksum, not by size
    and time: a file the comparison found different (a bad cable, say) keeps its size and
    time, so it would never be copied again and every later attempt would stop on it.
    `skip`: names at the top of `source` that are another kind's folders (a Drives job):
    neither copied nor deleted at `target`.
    A Drives job also copies into a place that may hold files in no other place, never deleting
    there: `only` names what at the top of `source` is copied (a list given to rsync as data,
    so any name works, never read as a pattern), `keep_in` is a new, empty folder on the
    target's drive into which rsync moves each file it replaces (a later pass needs a folder of
    its own: rsync overwrites what is in it already), and `newest` leaves a file at `target`
    that is newer than the source's as it is. Raises CopyStopped when the pass does not end."""
    if only is not None and not only:
        check_copy(final, skip, only, keep_in)
        return  # nothing named, nothing to copy
    with names_file(only) as listed:
        argv = copy_argv(source, target, final, again, skip, listed, keep_in, newest)
        check_copy(final, skip, only, keep_in, argv)
        if final:
            out('Your apps are stopped now. Copying what changed meanwhile...')
        elif again:
            out('Copying everything again and checking what an earlier try copied, while your apps keep running...')
        else:
            out('Copying everything while your apps keep running...')
        done = run(argv, check=False, capture=False, errors=True)
    said = (done.stderr or '').strip()
    for line in said.splitlines():
        out(line)
    # 24: files vanished while copying (the apps were running): the last pass gets them.
    if done.returncode not in ((0,) if final else (0, 24)):
        raise CopyStopped(done.returncode, said, target)


def check_copy(final, skip, only, keep_in, argv=()):
    """What copy refuses before rsync runs (the tests' stand-in copy asks the same): a pass that
    deletes with a list of names, a kept folder that is not new and empty, a
    name of a person's in a pattern (excluded), and an argument run would refuse."""
    if final and only is not None:
        raise ValueError('a copy that deletes at its target must copy everything')
    if keep_in and (not Path(keep_in).is_dir() or any(Path(keep_in).iterdir())):
        raise ValueError(f'{keep_in} must be a new, empty folder, because rsync would replace what is in it')
    excluded(skip)
    if not all(ARGUMENT.fullmatch(a) for a in argv):
        raise RuntimeError(REFUSED_COMMAND)


def copy_argv(source, target, final=False, again=False, skip=(), listed=None, keep_in=None, newest=False):
    """The rsync command of one pass of `copy` (`listed`: the file that names what is copied)."""
    return [
        *RSYNC,
        *(['--delete'] if final else []),
        # -a leaves out -r with a list of names: given back, each folder named is copied whole.
        *(['-r', '--from0', f'--files-from={listed}'] if listed else []),
        *(['--backup', f'--backup-dir={keep_in}'] if keep_in else []),
        *(['--update'] if newest else []),
        *(['--checksum'] if again else []),
        *excluded(skip),
        f'{source}/',
        f'{target}/',
    ]


@contextlib.contextmanager
def names_file(names):
    """A file of `names` for rsync's --files-from, each ended by a zero byte (--from0), so a name
    with a space, a bracket, a star or even a line break is taken as it is; removed afterwards.
    None when no names are given."""
    if names is None:
        yield None
        return
    import tempfile

    held, path = tempfile.mkstemp(prefix='nekoserver-names-')
    try:
        with os.fdopen(held, 'wb') as written:
            written.write(b''.join(os.fsencode(name) + b'\0' for name in names))
        yield path
    finally:
        os.unlink(path)


# A name `excluded` gives rsync as a pattern: NekoServer's own folder names only.
OWN_NAME = re.compile(r'[A-Za-z0-9_.-]+')


def excluded(skip):
    """rsync's words for names at the top of the copy left out (and kept at the target): only
    another kind's folders, which are NekoServer's own plain names. A person's file name never
    goes into a pattern (rsync would read its brackets and stars): it goes to rsync as data."""
    for name in skip:
        if not OWN_NAME.fullmatch(name):
            raise ValueError(f'{name!r} is not one of NekoServer\'s own folder names')
    return [f'--exclude=/{name}' for name in skip]


# The one line differences gives when its comparison fails, for people to read: never an empty
# list, which would mean "the same". Code knows that answer by its `stopped`, never by these words.
class NotTheSame(RuntimeError):
    """The new drive, read back, does not hold the same as the old one."""


COMPARISON_STOPPED = 'the comparison of every file did not finish'


class Differences(list):
    """differences' answer: rsync's line for each entry that differs. `stopped` is rsync's exit
    code when the comparison did not finish (then the list holds the one line that says so)."""

    def __init__(self, lines=(), stopped=None):
        super().__init__(lines)
        self.stopped = stopped


def comparison_stopped(differ):
    """Whether differences' answer `differ` is of a comparison that did not finish (a plain list,
    as a test gives, never is)."""
    return getattr(differ, 'stopped', None) is not None


def differences(source, target, skip=()):
    """Every file compared by checksum: what differs (empty when the copy is exact), as Differences."""
    shown = run(
        [
            *RSYNC,
            '--delete',
            '--checksum',
            '--dry-run',
            '--itemize-changes',
            *excluded(skip),
            f'{source}/',
            f'{target}/',
        ],
        check=False,
    )
    if shown.returncode != 0:
        return Differences([f'{COMPARISON_STOPPED} (rsync exit code {shown.returncode})'], stopped=shown.returncode)
    return Differences(line for line in shown.stdout.splitlines() if line.strip())


BOOT_ID = Path('/proc/sys/kernel/random/boot_id')


def this_boot():
    """This boot's ID: it changes at every start of the computer."""
    try:
        return BOOT_ID.read_text().strip()
    except OSError:
        return ''


def monotonic_usec():
    """Now, on the clock systemd times its services by (microseconds since boot)."""
    return int(time.clock_gettime(time.CLOCK_MONOTONIC) * 1_000_000)


def started_since(units, since):
    """Those of `units` started after `since` (monotonic_usec, this boot): running now,
    or started and stopped again meanwhile (by you, or by a recovery that stopped them).
    None when systemd could not say for one of them: then nobody knows."""
    started = []
    for unit in units:
        shown = run(['systemctl', 'show', '--property=InactiveExitTimestampMonotonic', unit], 30, check=False)
        value = (getattr(shown, 'stdout', '') or '').strip().partition('=')[2]
        if getattr(shown, 'returncode', 0) or not value.isdecimal():
            return None
        if int(value) > since:
            started.append(unit)
    return started


def copy_note(journal, drive):
    """The record of the copy a move of `drive` left on its new drive (beside the move's
    record, one per drive), so the same move started again may go on with that copy instead
    of refusing a drive that is no longer empty."""
    return Path(journal).with_name(f'migrate-copy-{drive}.json')


def contents(folder):
    """A fingerprint of everything in `folder`: each entry's path, kind, permissions, size
    and time, and a link's target (links never followed). A file added, removed or changed
    gives another one. Raises OSError when a folder in it can't be read."""
    digest = hashlib.sha256()

    def unreadable(error):
        raise error

    for top, folders, files in os.walk(folder, onerror=unreadable):
        folders.sort()
        for name in sorted(folders + files):
            path = os.path.join(top, name)
            held = os.lstat(path)
            target = os.readlink(path) if stat.S_ISLNK(held.st_mode) else ''
            seen = (os.path.relpath(path, folder), held.st_mode, held.st_size, held.st_mtime_ns, target)
            digest.update(repr(seen).encode())
    return digest.hexdigest()


def note_copy(journal, drive, old_uuid, new, staging):
    """What the move left on its new drive, noted while that drive is still mounted at
    `staging` (nothing is noted when another drive, or none, is mounted there)."""
    there = mounted_identity(staging)
    if not there or there[0] != new.get('uuid'):
        return
    try:
        fingerprint = contents(staging)
    except OSError:
        return  # not noted: a move started again then refuses the drive, which is safe
    ensure_directory(Path(journal).parent, 0o700)
    atomic_json(
        copy_note(journal, drive), {'drive': drive, 'old': old_uuid, 'new': new['uuid'], 'contents': fingerprint}
    )


def our_copy(journal, drive, old_uuid, new_uuid, staging):
    """The new drive mounted at `staging` holds exactly what an earlier try of this same move
    left on it, and nothing else. Only then may the move go on with it: its last pass deletes
    from the new drive whatever is not on the old one, so anything there must be the move's own.
    Naming the drives alone is not enough: the owner, told the old drive was unchanged, may
    since have emptied the new one and put files of their own on it."""
    note = json_object(copy_note(journal, drive))
    if (note.get('drive'), note.get('old'), note.get('new')) != (drive, old_uuid, new_uuid) or not note.get('contents'):
        return False
    try:
        return note['contents'] == contents(staging)
    except OSError:
        return False


def copy_cut(journal, drive, old_uuid, new_uuid):
    """Whether the note says a copy of this same move onto this drive began and never noted what
    it left (copy_to_new marks the start): a power cut stopped it part-way."""
    note = json_object(copy_note(journal, drive))
    return (note.get('drive'), note.get('old'), note.get('new')) == (drive, old_uuid, new_uuid) and bool(
        note.get('started')
    )


def not_empty(name, staging, cut=None):
    """Why a new drive that holds something the move can not prove its own is refused, and what to do.
    `cut`: the old drive's folder, when the note says a copy of this same move onto it was cut off."""
    names = sorted(p.name for p in Path(staging).iterdir() if p.name != 'lost+found')
    shown = names[:5] + ([f'{len(names) - 5} more'] if len(names) > 5 else [])
    held = listed(shown)
    if cut:
        return (
            f'{name} is not empty. It holds {held}. NekoServer noted that an earlier try of this same move began '
            'copying onto it and stopped half way (after a power cut, say). So it may hold part of a copy: folders '
            f'and files with the same names as those in {cut}. The move cannot be sure that nothing else was put '
            'there since, so it does not go on with that copy. Nothing on the drive was changed. To check, compare '
            f'the names above with what this command shows: sudo ls {cut} . If you put nothing of your own on this '
            'drive since, it is safe to empty it and start the move again. If you did, copy those files somewhere '
            'safe first. To empty it, delete what it holds or make a new filesystem on it (for example sudo '
            'mkfs.ext4 /dev/sdX1), then start the move again'
        )
    return (
        f'{name} is not empty. It holds {held}. NekoServer moves only onto an empty drive, or onto the copy an '
        'earlier try of this same move left there untouched, so these may be your files. Nothing on the drive was '
        'changed. If they are yours, copy them somewhere safe first. Then empty the drive: delete what it holds or '
        'make a new filesystem on it (for example sudo mkfs.ext4 /dev/sdX1), then start the move again'
    )


def switching(journal):
    """The record just before the switch, with this boot and the time: what the move
    stopped must not have run again since (see ran_again_on_old)."""
    record(journal, phase='switching', boot=this_boot(), since=monotonic_usec())


def active(units):
    return [u for u in units if run(['systemctl', 'is-active', '--quiet', u], 30, check=False).returncode == 0]


def nekoserver_units(states='active'):
    """NekoServer's own services and timers in `states` (the dashboard included). A
    oneshot job (a backup) at work is "activating", not "active"."""
    listed = run(['systemctl', 'list-units', '--plain', '--no-legend', '--state=' + states, 'nekoserver-*'], 30).stdout
    return [line.split()[0] for line in listed.splitlines() if line.split()]


AT_WORK = 'activating,deactivating,reloading'
# Running, or at work: what is still there after a stop.
UP_OR_AT_WORK = 'active,' + AT_WORK
# What starts a service by itself: a timer, or a folder watch (the streaming sync's .path
# unit). Stopped first, so nothing starts meanwhile, and started again after.
STARTERS = ('.timer', '.path')
# How long a job at work is waited for once the timers are stopped: the dashboard's
# collector, the phone alerts and the heartbeat run every minute for a few seconds (the
# collector at most 180), so one of them is often at work just then; without the wait a
# move could end, after hours of copying, with "is at work (a backup or another job)". A backup at
# work takes longer than this and still stops the move.
SHORT_JOBS_WAIT = 200


# NekoServer's services that write none of its data: one of them at work (a gateway
# waiting for its address, the dashboard's collector) never holds a move up. Any other
# service of NekoServer's at work does, one not named here too (a backup, an update, a
# card, the media folders, a Drives job of someone else's, a unit added later).
QUIET = frozenset(
    {
        'nekoserver-dashboard.service',
        'nekoserver-dashboard-collect.service',
        'nekoserver-control.service',
        'nekoserver-gateway-lan.service',
        'nekoserver-openrgb.service',
        'nekoserver-openrgb-proxy.service',
        'nekoserver-notifications.service',
        'nekoserver-notifications-test.service',
        'nekoserver-heartbeat.service',
        'nekoserver-nas-watch.service',
        'nekoserver-hdd-policy.service',
        'nekoserver-name-lookup.service',
        'nekoserver-name-lookup-check.service',
        'nekoserver-media-health.service',
        'nekoserver-update-check.service',
        'nekoserver-system-check.service',
        # It only asks Jellyfin to scan its streaming libraries.
        'nekoserver-streaming-sync.service',
        # It runs nothing: it only stops Bazarr when an older release is put back.
        'nekoserver-subtitles-guard.service',
        # It only waits, then starts the add service; stopped, the next start does it.
        'nekoserver-remove-resume.service',
    }
)


def at_work_now(own=()):
    """The services at work that a move must wait for: not timers or watches, not QUIET ones, and
    not `own`, the units of the job asking (a Drives job's oneshot is at work itself)."""
    return [u for u in nekoserver_units(AT_WORK) if not u.endswith(STARTERS) and u not in QUIET and u not in own]


def jobs_at_work(out=print, sleep=time.sleep, wait=SHORT_JOBS_WAIT, own=()):
    """NekoServer's services at work (at_work_now), once short ones had `wait` seconds to end."""
    waited = 0
    while True:
        busy = at_work_now(own)
        if not busy or waited >= wait:
            return busy
        if waited == 0:
            out(filled('Waiting up to a few minutes for {tasks} to finish...', tasks=listed(busy)))
        sleep(5)
        waited += 5


# The heartbeat writes nothing on the drives and only tells the outside monitor that the
# server is on: it keeps ticking through a move, which can take hours, so the monitor
# never reports the server as down meanwhile.
HEARTBEAT = ('nekoserver-heartbeat.timer', 'nekoserver-heartbeat.service')


def stop_writers(journal=JOURNAL, out=print, sleep=time.sleep, note=None, own=()):
    """Everything that writes to the drives stops; what ran is noted to start again. The
    timers and folder watches go first, so no job starts meanwhile; a job already at work (a backup worker,
    a oneshot service: "activating") is given a few minutes to end, then stops the move
    rather than being cut off half-way. `note(stopped)`: where that is written down (this
    move's journal unless named: the dashboard's storage jobs keep their own). `own`: the
    units of the job asking, never waited for, stopped or counted."""
    note = note or (lambda stopped: record(journal, phase='stopped', stopped=stopped))
    own = (*own, *HEARTBEAT)
    timers = [u for u in nekoserver_units() if u.endswith(STARTERS) and u not in own]
    note(timers)
    for unit in timers:
        run(['systemctl', 'stop', unit], 600, check=False)
    # A timer still active would start a backup during the quiet copy and the switch,
    # so a stop that fails is never passed over.
    ticking = [u for u in nekoserver_units(UP_OR_AT_WORK) if u in timers]
    if ticking:
        raise RuntimeError(filled('These services did not stop: {units}', units=listed(ticking, 'plain')))
    busy = jobs_at_work(out, sleep, own=own)
    if busy:
        raise RuntimeError(
            counted(
                len(busy),
                {
                    'one': '{tasks} is still running (a backup or another task). Try again once it has finished',
                    'other': '{tasks} are still running (backups or other tasks). Try again once they have finished',
                },
                tasks=listed(busy),
            )
        )
    # What is left at work is QUIET (the check above): stopped too, and started again after.
    running = [u for u in nekoserver_units(UP_OR_AT_WORK) if not u.endswith(STARTERS) and u not in own]
    rest = list(dict.fromkeys(active(WRITERS) + running))
    stopped = timers + rest
    note(stopped)
    for unit in rest:
        run(['systemctl', 'stop', unit], 600, check=False)
    still = active(WRITERS) + [u for u in nekoserver_units(UP_OR_AT_WORK) if not u.endswith(STARTERS) and u not in own]
    if still:
        raise RuntimeError(filled('These services did not stop: {units}', units=listed(still, 'plain')))
    return stopped


def start_again(stopped, out=print):
    """Start again what the move stopped; returns those that did not start."""
    failed = []
    for unit in reversed([u for u in stopped or [] if isinstance(u, str) and UNIT.fullmatch(u)]):
        if run(['systemctl', 'start', unit], 600, check=False).returncode != 0:
            out(f'{unit} did not start again. To start it, run: sudo systemctl start {unit}')
            failed.append(unit)
    return failed


def mounted_identity(folder):
    """(UUID, filesystem, Btrfs subvolume or "") of what is mounted at `folder` now (the
    last of mounts stacked there), or None when nothing is."""
    shown = run(['findmnt', '-n', '-o', 'UUID,FSTYPE,SOURCE', '--mountpoint', str(folder)], 30, check=False)
    lines = [line.split() for line in shown.stdout.splitlines() if line.split()] if shown.returncode == 0 else []
    if not lines or len(lines[-1]) < 3:
        return None
    uuid, fstype, source = lines[-1][:3]
    subvolume = source.split('[', 1)[1].rstrip(']') if '[' in source else ''
    return uuid, fstype, '' if subvolume == '/' else subvolume


def nas_disk_of(folder):
    """The WWN of the disk under what is mounted at `folder` ('' when Linux shows none), read
    as the runtime reads it (backup.rs checked_drive): findmnt's source device, then lsblk
    from it down to its disk."""
    shown = run(['findmnt', '-n', '-o', 'SOURCE', '--mountpoint', str(folder)], 30, check=False)
    sources = shown.stdout.split() if shown.returncode == 0 else []
    if not sources:
        return ''
    device = sources[-1].split('[', 1)[0]
    disks = run(['lsblk', '-n', '-s', '-o', 'TYPE,WWN', device], 30, check=False)
    for line in disks.stdout.splitlines() if disks.returncode == 0 else []:
        fields = line.split()
        if fields[:1] == ['disk']:
            return fields[1] if len(fields) > 1 else ''
    return ''


def other_nas_disk(folder, old):
    """Why the drive mounted at `folder` is not the NAS disk the settings keep for the old
    drive (its WWN), or None: a restored or copied LUN carries the same filesystem UUID
    (the runtime refuses it the same way). Nothing to check for a drive not on a NAS."""
    wwn = (old.get('network') or {}).get('wwn') or ''
    if not wwn:
        return None
    seen = nas_disk_of(folder)
    if seen == wwn:
        return None
    if seen:
        return (
            f'has its UUID but is on another NAS disk ({seen}, not {wwn}), most likely a restored or copied one (LUN)'
        )
    return "is on a NAS disk that NekoServer can't tell apart from others, because Linux shows no WWN for it"


def same_drives(mountpoint, old, staging, new):
    """Both drives are still the ones the move began with, before each step: a drive that
    dropped out would leave its folder an empty one on the system disk, and the last copy
    (which deletes what is not on the old drive) and an empty-to-empty comparison would
    then pass over nothing. The old drive is also still the NAS disk setup chose."""
    if mounted_identity(mountpoint) != (old['uuid'], old['fstype'], old.get('subvolume') or ''):
        raise RuntimeError(
            f'the old drive is no longer the drive open at {mountpoint} (it was unplugged, or it failed)'
        )
    problem = other_nas_disk(mountpoint, old)
    if problem:
        raise RuntimeError(f'the old drive open at {mountpoint} {problem}')
    if (mounted_identity(staging) or ('',))[0] != new['uuid']:
        raise RuntimeError(f'the new drive is no longer the drive open at {staging}')


def mount_lines(lines, mountpoint):
    """The lines of /etc/fstab that mount `mountpoint` (a comment is not one)."""
    from modules.storage import fstab_folder

    wanted = os.path.normpath(mountpoint)
    return [
        i
        for i, line in enumerate(lines)
        if not line.lstrip().startswith('#') and line.split()[1:2] and fstab_folder(line.split()[1]) == wanted
    ]


def names_drive(line, uuid):
    """The fstab line's source is the drive `uuid` (UUID=..., quoted or not)."""
    return line.split()[0].replace('"', '') == f'UUID={uuid}'


def system_folder(drive, record):
    """The folder of the disk Linux runs from that the drive `record` is (a PC with one
    drive: setup keeps the role there, bind-mounted at its usual place), or None for a
    drive of its own. A role in a folder of one drive both roles share is refused: moving
    one of them alone would leave that drive unmounted under the other."""
    from modules import storage

    folder = storage.system_folder(record, drive)
    if folder and storage.on_one_drive(folder):
        raise RuntimeError(
            f'The {DRIVES[drive][1]} and the {DRIVES["media_hdd" if drive == "data_ssd" else "data_ssd"][1]} are '
            f'both folders on one drive, and this move cannot separate them yet. {NOTHING_CHANGED}'
        )
    return folder


def mounts_record(line, drive, record):
    """The fstab line mounts the drive `record`: its UUID=... line, or for a role kept on
    the disk Linux runs from, setup's own bind line of its folder (a PC that had one
    drive and was given a second one later)."""
    folder = system_folder(drive, record)
    if folder:
        return line.split()[:1] == [folder] and line.split()[2:4] == ['none', 'bind']
    return names_drive(line, record['uuid'])


def line_for(drive, record, mountpoint):
    """The fstab line that mounts the drive `record` at `mountpoint`."""
    from modules.storage import bind_line, fstab_line

    folder = system_folder(drive, record)
    if folder:
        return bind_line(folder, str(mountpoint))
    return fstab_line(record['uuid'], record['fstype'], str(mountpoint), record.get('subvolume') or None)


def fstab_problem(mountpoint, drive, record, fstab=FSTAB):
    """Why the switch could not rewrite /etc/fstab for the drive `record` at `mountpoint`
    (it needs exactly one line mounting that folder, naming the drive as UUID=..., or
    setup's bind line of its folder on the disk Linux runs from), or None. Checked before
    anything is done: found only at the switch, the old drive would already be unmounted
    and the apps stopped, and resume would stop at the same place (with a
    /dev/disk/by-uuid/ line, say)."""
    try:
        lines = fstab.read_text().splitlines()
        found = mount_lines(lines, mountpoint)
        if len(found) == 1 and mounts_record(lines[found[0]], drive, record):
            return None
    except OSError as exc:
        return f'NekoServer cannot read {fstab} ({exc.strerror}). {NOTHING_CHANGED}'
    except RuntimeError as exc:
        return str(exc)
    return (
        f'The move needs exactly one line in {fstab} that opens {mountpoint} and starts with UUID={record["uuid"]}, '
        f'so it can switch that line. {NOTHING_CHANGED}. Fix that file, then try again. Setup says what to change '
        'when you run it again: sudo bash install.sh'
    )


def switch_fstab(mountpoint, drive, old, new, fstab=FSTAB, now=None):
    """The line that mounts `mountpoint` names the new drive `new` instead of `old` (drive
    records); the fstab as it was is kept beside it (fstab.neko-before-move-<time>)."""
    lines = fstab.read_text().splitlines()
    found = mount_lines(lines, mountpoint)
    if len(found) != 1 or not mounts_record(lines[found[0]], drive, old):
        raise RuntimeError(f'/etc/fstab does not have exactly one line that opens the old drive at {mountpoint}')
    kept = fstab.with_name(f'{fstab.name}.neko-before-move-{int(now or time.time())}')
    shutil.copy2(fstab, kept)
    lines[found[0]] = line_for(drive, new, mountpoint)
    atomic_write(fstab, '\n'.join(lines) + '\n', 0o644)
    return kept


def set_drive(settings, config, drive, record_, previous=None):
    """The settings name the drive `record_` (its UUID, filesystem and Btrfs subvolume,
    if any; nothing of the record it replaces), and keep the one it replaces, whole,
    under "previous_drive", to go back to."""
    record_ = {k: v for k, v in record_.items() if k != 'previous_drive'}
    if previous:
        record_['previous_drive'] = {k: v for k, v in previous.items() if k != 'previous_drive'}
    config['storage'][drive] = record_
    atomic_json(settings, config)


# How setup run again for a drive is named in what it says when it did not work (an upgrade
# names a release's: upgrade.ITS_SETUP).
SETUP = 'setup'


def setup_again(config, settings, log_file, out=print, said=None, strict=False):
    """This release's setup, without questions and without a system update, so every
    service and backup learns the new drive (upgrade.py runs it the same way). `said` is
    what it tells first (home_address.py says why it runs). RuntimeError with why when it
    did not work. A step that failed, waited for you or was cut off before this run
    failing again is not the drive change's doing, so it does not count, unless `strict`:
    the Drives page's jobs need every failed step, because their refused_place reads them
    to undo a refused move."""
    import upgrade

    bundle = upgrade.kept_release(config, mount_path(config['data_mount']) / 'installer/releases' / ('v' + VERSION))
    unfinished = [] if strict else {*upgrade.steps_unfinished(config), *upgrade.steps_failed(config)}
    out(said or 'Running setup again so every service knows the new drive. This takes a while...')
    owner = upgrade.owner(config)
    problem = upgrade.setup_problem(upgrade.run_setup, bundle, settings, owner, log_file, unfinished, SETUP)
    if problem:
        raise RuntimeError(problem)


def steps_working(config):
    """The setup steps that work now (recorded before the move, for the check after it)."""
    import upgrade

    return sorted(upgrade.steps_done(config))


def server_check(config, before):
    """Why the server does not pass the upgrade's check after the move, or None: a setup
    step that worked before does not now (setup's exit code 1 can mean one failed), the
    dashboard does not answer, or a NekoServer service does not run this release."""
    import upgrade

    return upgrade.verify(config, 'v' + VERSION, before)


TRY_LATER = f'. {NOTHING_CHANGED}. Try again later.'


def with_operation(out, work, wait=False):
    """`work()` holding the operation lock (shared with upgrade.py) from start to end."""
    held = hold_operation(OPERATION_LOCK, wait)
    if held is None:
        out(OPERATION_BUSY + TRY_LATER)
        return 2
    with held:
        return work()


def move(settings, drive, new_uuid, out=print, journal=JOURNAL, staging=STAGING, fstab=FSTAB):
    """The whole move (see the top of this file). 0: done; 1: stopped, nothing changed; 2: needs you."""
    return with_operation(out, lambda: move_held(settings, drive, new_uuid, out, journal, staging, fstab))


def other_subvolume(old, mounted, label):
    """Why the drive is mounted with another Btrfs subvolume than the settings name, or None.
    A subvolume the settings name must be the one mounted (taking the mounted one instead
    could copy another tree); settings that name none take the mounted one."""
    named = (old.get('subvolume') or '').rstrip('/')
    if not named or named == mounted.rstrip('/'):
        return None
    shown = f'with the Btrfs subvolume {mounted}' if mounted else 'at its top level'
    return (
        f'The {label} is open {shown}, but the settings name {named} (a Btrfs subvolume). {NOTHING_CHANGED}. '
        'Open the drive with the subvolume the settings name, then start the move again. '
        'Setup does that when you run it again: sudo bash install.sh'
    )


def move_held(settings, drive, new_uuid, out, journal, staging, fstab, page=None):
    """move's work, under the operation lock (`page`: a ForThePage, for a job of the Drives page)."""
    path, config = load_settings(settings)
    if drive not in DRIVES:
        out(WHICH_DRIVE)
        return 2
    busy = nothing_at_work(recovery=recovery_lock(config), page=page)
    if busy:
        out(busy + TRY_LATER)
        return 2
    mount_key, label = DRIVES[drive]
    mountpoint = mount_path(config[mount_key])
    if on_the_moved_drive(path, mountpoint):
        out(FROM_THE_DOWNLOAD.format(label=label))
        return 2
    old = {k: v for k, v in config['storage'][drive].items() if k != 'previous_drive'}
    if (old.get('network') or {}).get('transport') == 'nfs':
        # A folder the NAS shares is no drive this can unmount, copy as a whole and swap.
        out(
            f"The {label} is a folder your NAS shares over NFS ({old['network'].get('export')}). This move only "
            f'moves a drive to another drive, so it cannot move this folder. {NOTHING_CHANGED}. To go back to a '
            'drive, read "Folders a NAS shares over NFS" in STORAGE.md.'
        )
        return 2
    # The drive as it is mounted now, its Btrfs subvolume included (the settings may not
    # name it): the move checks it is still that one before each step, and `back` needs it.
    mounted = mounted_identity(mountpoint)
    if not mounted or mounted[:2] != (old.get('uuid'), old.get('fstype')):
        out(f'The {label} your settings name is not the drive open at {mountpoint}. {NOTHING_CHANGED}')
        return 2
    other = other_subvolume(old, mounted[2], label)
    if other:
        out(other)
        return 2
    problem = other_nas_disk(mountpoint, old)
    if problem:
        out(f'The {label} open at {mountpoint} {problem}. {NOTHING_CHANGED}')
        return 2
    if mounted[2]:
        old['subvolume'] = mounted[2]
    problem = fstab_problem(mountpoint, drive, old, fstab)
    if problem:
        out(problem)
        return 2
    target = move_target(config, drive, new_uuid, label, out)
    if target is None:
        return 2
    _, fstype, _, name = target
    record(
        journal,
        phase='checking',
        drive=drive,
        mount=str(mountpoint),
        old=old,
        new={'uuid': new_uuid, 'fstype': fstype},
        before=steps_working(config),
    )
    new = {'uuid': new_uuid, 'fstype': fstype}
    try:
        copy_to_new(journal, drive, old, new, (mountpoint, staging, name), out, page.own if page else ())
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        if page:
            page.stopped_by = exc
        return stopped_safely(exc, label, journal, staging, out)
    except KeyboardInterrupt:
        return stopped_safely(CTRL_C, label, journal, staging, out)
    switching(journal)
    return switch(path, config, drive, journal, staging, fstab, out)


def move_target(config, drive, new_uuid, label, out):
    """The drive `new_uuid` among those the move can use (targets), or None, said why."""
    found, left_out = targets(config, drive)
    target = next((t for t in found if t[0] == new_uuid), None)
    if target is None:
        why = (
            filled('Drives not offered: {drives}', drives=listed(left_out, 'plain'))
            if left_out
            else 'NekoServer did not find it among the drives the move can use'
        )
        out(
            f'The {label} cannot move to the drive {new_uuid}. {why}. {NOTHING_CHANGED}. '
            'To see the drives you can move to, run: sudo python3 migrate.py list'
        )
    return target


def copy_to_new(journal, drive, old, new, places, out, own=()):
    """The copy of move_held, before its switch: the new drive mounted at the staging
    folder, everything copied twice (the second time with the writers stopped), then every
    file compared. `places`: (the drive's mount folder, the staging folder, the new drive's
    name); `own`: stop_writers' own. Raises when the move must stop."""
    mountpoint, staging, name = places
    mount_staging(new['uuid'], new['fstype'], staging)
    again = not empty(staging)
    if again and not our_copy(journal, drive, old.get('uuid'), new['uuid'], staging):
        cut = copy_cut(journal, drive, old.get('uuid'), new['uuid'])
        raise RuntimeError(not_empty(name, staging, mountpoint if cut else None))
    # Until this try notes what it left (when it stops, see stopped_safely, or once the copy
    # is checked, below), nothing on the drive is provably its own: a power cut meanwhile
    # leaves no note, and a move started again refuses the drive.
    # The note says only that this copy began (no fingerprint, so our_copy never takes it for
    # the move's own): a refusal after a power cut can then say what the drive holds.
    ensure_directory(Path(journal).parent, 0o700)
    atomic_json(
        copy_note(journal, drive), {'drive': drive, 'old': old.get('uuid'), 'new': new['uuid'], 'started': True}
    )
    record(journal, phase='copying')
    same_drives(mountpoint, old, staging, new)
    copy(mountpoint, staging, out=out, again=again)
    stop_writers(journal, own=own)
    same_drives(mountpoint, old, staging, new)
    copy(mountpoint, staging, final=True, out=out)
    record(journal, phase='verifying')
    out('Comparing every file on both drives by its checksum. This reads both drives once more...')
    # Mounted again first, so the comparison reads the new drive, not Linux's memory of
    # what was just copied onto it: a new drive that kept other bytes would otherwise pass.
    run(['umount', str(staging)], 300)
    mount_staging(new['uuid'], new['fstype'], staging)
    same_drives(mountpoint, old, staging, new)
    differ = differences(mountpoint, staging)
    if comparison_stopped(differ):
        raise RuntimeError(f'{differ[0]}, so the copy on the new drive could not be checked')
    if differ:
        raise NotTheSame(
            counted(
                len(differ),
                {
                    'one': 'after the copy, {count} file is not the same on both drives ({first})',
                    'other': 'after the copy, {count} files are not the same on both drives (the first: {first})',
                },
                count=number(len(differ)),
                first=differ[0],
            )
        )
    same_drives(mountpoint, old, staging, new)
    # A switch that stops (the old drive busy, or the apps run again on it first) is followed
    # by the move started again, which goes on with this copy.
    note_copy(journal, drive, old.get('uuid'), new, staging)


UUID = re.compile(r'[A-Za-z0-9-]{8,80}')
SUBVOLUME = re.compile(r'(/[A-Za-z0-9@._-]+)*')
# A drive's folder as setup writes it (/mnt/nekoserver-media, say): a full path of plain
# names. The move's record is a file, so its folder is checked before any command sees it.
FOLDER = re.compile(r'(/[A-Za-z0-9@._-]+)+')


def drive_not_back(saved):
    """Why the drive in place before the move (the record's "old") is not mounted at its
    folder again, after mounting it from /etc/fstab (which still names it) when nothing
    is: a move cut off in its switch, just after it unmounted that drive, leaves the
    folder an empty one on the system disk, and the apps started on it would write there.
    None when it
    is in place, or the record names no folder (nothing to check)."""
    folder, old = saved.get('mount'), saved.get('old') or {}
    if not folder or not old.get('uuid'):
        return None
    if not FOLDER.fullmatch(folder):
        # Never handed to a command: a damaged record ("--all", say) would be an option.
        return (
            f'NekoServer\'s note of the drive move is damaged (it names {folder!r} as the drive\'s folder), so the '
            'apps were not started. Restart your server: it then opens the drive that is in place, as /etc/fstab says'
        )
    expected = (old['uuid'], old.get('fstype'), old.get('subvolume') or '')
    if mounted_identity(folder) is None:
        run(['mount', '--', folder], 120, check=False)  # after "--": a folder, never an option
    there = mounted_identity(folder)
    if there == expected:
        return None
    shown = f'the drive {there[0]}' if there else 'no drive'
    return (
        f'{folder} has {shown} open, not the drive it had before ({old["uuid"]}), so the apps were not started. '
        'They would save to the wrong place. Plug that drive in, then open it and finish with these two commands: '
        f'sudo mount {folder}  then  sudo python3 migrate.py resume'
    )


def stopped_safely(exc, label, journal, staging, out=print):
    """The move stopped before its switch: the new drive is unmounted, the drive in place
    before is mounted again if the switch had unmounted it, and what the move stopped (as
    its record says: also when stopping failed part-way) is started again. The record goes
    only once all of it runs again; otherwise it stays, with what is left. Only the move's
    own new drive is unmounted: a folder that was in use already (the move refused it)
    keeps what someone else mounted there."""
    saved = read(journal) or {}
    ours = (saved.get('new') or {}).get('uuid')
    there = mounted_identity(staging)
    if ours and there and there[0] == ours:
        if saved.get('direction') != 'back' and saved.get('phase') not in (None, 'checking'):
            # Past its check of the new drive: what is on it now is this move's own copy.
            note_copy(journal, saved.get('drive'), (saved.get('old') or {}).get('uuid'), saved['new'], staging)
        run(['umount', str(staging)], 120, check=False)
    going_back = saved.get('direction') == 'back'
    unchanged = (
        f'The {label} is still the drive it was moved to' if going_back else f'The {label} is still the old drive'
    )
    stop = 'Going back to the old drive stopped' if going_back else 'The move stopped'
    missing = drive_not_back(saved)
    if missing:
        record(journal, phase='restart_failed')
        out(f'{stop}: {without_stop(exc)}. But {missing}')
        return 2
    failed = start_again(saved.get('stopped'), out)
    if failed:
        record(journal, phase='restart_failed', stopped=failed)
        out(
            filled(
                '{stop}: {exc}. {unchanged}, {as_before}. But these did not start again: {units}. Start each one, '
                'then finish with these commands: sudo systemctl start <name>  then  sudo python3 migrate.py resume',
                stop=stop,
                exc=without_stop(exc),
                unchanged=unchanged,
                as_before=UNCHANGED,
                units=listed(failed),
            )
        )
        return 2
    journal.unlink(missing_ok=True)
    out(f'{stop}: {without_stop(exc)}. {unchanged}, {UNCHANGED}, and your apps run as before.')
    return 1


def checked_move(saved, config, drive):
    """The move's record, checked against the settings before anything is done with it:
    the folder is the one the settings mount the drive at, both drives' UUIDs are UUIDs
    and the filesystems ones NekoServer moves to."""
    mountpoint = mount_path(config[DRIVES[drive][0]])
    old, new = saved.get('old') or {}, saved.get('new') or {}
    if (
        str(mountpoint) != saved.get('mount')
        or not all(UUID.fullmatch(str(d.get('uuid', ''))) for d in (old, new))
        or new.get('fstype') not in FILESYSTEMS
        or not all(SUBVOLUME.fullmatch(str(d.get('subvolume') or '')) for d in (old, new))
    ):
        raise RuntimeError(
            f'NekoServer\'s note of the move does not match your settings. Look at the note, then delete it: {JOURNAL}'
        )
    return str(mountpoint), old, new


def fstab_names_new(mountpoint, new, fstab, drive):
    """The one active line that mounts the folder names the new drive (a comment or
    another line naming it does not count): the switch was made before a restart."""
    lines = fstab.read_text().splitlines()
    found = mount_lines(lines, mountpoint)
    return len(found) == 1 and mounts_record(lines[found[0]], drive, new)


def mounted_in_place(mountpoint, new, there, fstab, drive):
    """Already switched and mounted (resume after setup or the check failed, with the apps
    started again on it): nothing to unmount; setup and the check run again."""
    return there == (new['uuid'], new['fstype'], new.get('subvolume') or '') and fstab_names_new(
        mountpoint, new, fstab, drive
    )


def mounted_inside(mountpoint):
    """What keeps the drive at `mountpoint` busy besides the apps, in the order it is
    unmounted: what is mounted inside its folder (the person's own media folders, bound
    there by /etc/fstab), deepest first, then Family Nest's slots when their disk images
    are on this drive."""
    shown = run(['findmnt', '-J', '-R', '-o', 'TARGET', str(mountpoint)], 30, check=False)
    inside = []

    def walk(rows):
        for row in rows:
            inside.append(str(row.get('target')))
            walk(row.get('children') or [])

    try:
        tops = json.loads(shown.stdout or '{}').get('filesystems') or []
    except ValueError:
        tops = []
    for top in tops:
        walk(top.get('children') or [])
    inside.reverse()  # deepest first
    return inside + nest_slots(mountpoint)


def mount_inside_again(mountpoint, inside):
    """What was mounted inside the drive's folder, mounted again from /etc/fstab. Family
    Nest's slots are not: their service, which the move stopped, mounts them when it starts."""
    for target in reversed(inside):
        if target.startswith(str(mountpoint) + '/'):
            run(['mount', target], 120, check=False)


class StillOpen(RuntimeError):
    """A drive that could not be unmounted; `stuck`: the folders inside it that could not be."""

    def __init__(self, mountpoint, stuck):
        super().__init__(f'{mountpoint} could not be closed')
        self.stuck = stuck


def closed(mountpoint):
    """The drive at `mountpoint` unmounted, what is mounted inside it first (mounted_inside), which
    is returned. StillOpen when it can't be, with everything mounted again as it was."""
    inside = mounted_inside(mountpoint)
    for target in inside:
        run(['umount', target], 600, check=False)
    run(['umount', str(mountpoint)], 600, check=False)
    if os.path.ismount(mountpoint):
        stuck = [target for target in inside if os.path.ismount(target)]
        mount_inside_again(mountpoint, inside)
        raise StillOpen(mountpoint, stuck)
    return inside


def unmounted_and_switched(mountpoint, drive, old, new, fstab):
    """The old drive unmounted (closed) and /etc/fstab naming the new one. Returns what was
    mounted inside, or raises when the folder can't be unmounted, with everything as it was."""
    try:
        inside = closed(mountpoint)
    except StillOpen as still:
        stuck = still.stuck
        raise RuntimeError(
            filled(
                'your server could not close the drive at {mountpoint}, so nothing was switched ({folders} could not '
                'be closed). Try the move again once nothing else uses the drive',
                mountpoint=mountpoint,
                folders=listed(stuck),
            )
            if stuck
            else filled(
                'your server could not close the drive at {mountpoint}, so nothing was switched (a program still uses '
                'it). Try the move again once nothing else uses the drive',
                mountpoint=mountpoint,
            )
        ) from still
    if not fstab_names_new(mountpoint, new, fstab, drive):
        switch_fstab(mountpoint, drive, old, new, fstab)
    return inside


# Why a move stopped by Ctrl+C before its switch stopped.
CTRL_C = 'Ctrl+C was pressed'


@contextlib.contextmanager
def ctrl_c_ignored():
    """Ctrl+C does nothing meanwhile, nor in the commands started meanwhile: a switch
    stopped half-way would leave every app stopped until the next restart."""
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def said(line):
    """print, going on quietly once the terminal is gone (its SSH connection dropped), so a
    move is never left half-way for want of a terminal to write to."""
    try:
        print(line, flush=True)
    except OSError:
        pass


def switch(settings, config, drive, journal=JOURNAL, staging=STAGING, fstab=FSTAB, out=print):
    """The new drive takes the old one's place, with Ctrl+C ignored until it is done."""
    with ctrl_c_ignored():
        return switched(settings, config, drive, journal, staging, fstab, out)


def switched(settings, config, drive, journal, staging, fstab, out):
    """switch's work; idempotent, so a restart in the middle is finished by `resume`."""
    mountpoint, old, new = checked_move(read(journal), config, drive)
    # Whatever is mounted at the folder must be one of the two drives (after a restart
    # in the middle, fstab may already name the new one).
    there = mounted_identity(mountpoint)
    if (
        there is not None
        and there != (old['uuid'], old['fstype'], old.get('subvolume') or '')
        and there[0] != new['uuid']
    ):
        out(
            f'{mountpoint} has another drive open ({there[0]}), neither the old drive nor the new one. '
            'Nothing was switched'
        )
        return 2
    run(['umount', str(staging)], 600, check=False)
    in_place = mounted_in_place(mountpoint, new, there, fstab, drive)
    inside = []
    if not in_place:
        try:
            inside = unmounted_and_switched(mountpoint, drive, old, new, fstab)
        except RuntimeError as exc:
            # Nothing was switched: the apps start again on the drive in place.
            return stopped_safely(exc, DRIVES[drive][1], journal, staging, out)
    set_drive(settings, config, drive, new, old)
    if not in_place:
        run(['mount', mountpoint], 120, check=False)
        mount_inside_again(mountpoint, inside)
    there = mounted_identity(mountpoint)
    if there is None or there[0] != new['uuid']:
        out(
            f'The new drive {new["uuid"]} did not open at {mountpoint} (it shows {there[0] if there else "nothing"}). '
            'Check /etc/fstab: a copy of it from before the move is saved beside it. Then finish with: '
            'sudo python3 migrate.py resume'
        )
        return 2
    record(journal, phase='setup')
    log_file = Path(mountpoint if drive == 'data_ssd' else config['data_mount']) / 'installer/migrate.log'
    try:
        setup_again(config, settings, log_file, out)
    except RuntimeError as exc:
        out(
            f'The new drive is in place, but {without_stop(exc)}. Fix that, then finish with: sudo python3 migrate.py resume'
        )
        return 2
    return started_and_checked(config, drive, journal, out)


def started_and_checked(config, drive, journal, out=print):
    """After the switch: what the move stopped starts again on the drive now in place,
    and the server passes the upgrade's check. Until both have, the record stays (phase
    "started_partly" or "setup"), and `resume` carries on from there, never back."""
    saved = read(journal) or {}
    failed = start_again(saved.get('stopped'), out)
    if failed:
        record(journal, phase='started_partly', stopped=failed)
        out(
            filled(
                'The switch to the other drive is done, but these did not start again: {units}. Start each one, then '
                'finish with these commands: sudo systemctl start <name>  then  sudo python3 migrate.py resume',
                units=listed(failed),
            )
        )
        return 2
    record(journal, phase='checking_server', stopped=[])
    before = [step for step in saved.get('before') or [] if isinstance(step, str)]
    problem = server_check(config, before)
    if problem:
        record(journal, phase='setup')
        out(
            f'The drive is in place, but your server does not pass its check: {problem}. '
            'Fix that, then finish with this command, which runs setup and the check again: '
            'sudo python3 migrate.py resume'
        )
        return 2
    going_back = saved.get('direction') == 'back'
    journal.unlink(missing_ok=True)
    copy_note(journal, drive).unlink(missing_ok=True)
    label = DRIVES[drive][1]
    old = saved.get('old') or {}
    if going_back:
        out(f'The {label} is the old drive again. Anything saved to the other drive since the move is still there.')
    elif old.get('folder'):
        # The old place is a folder of the disk Linux runs from: never "disconnect it".
        out(
            f'Done. The {label} is now the new drive, open at {saved.get("mount")}. Its old folder on the system '
            f'drive ({old["folder"]}) was not changed and still takes up space there. Keep it until you are sure. '
            'To go back to it, run: sudo python3 migrate.py back'
        )
    else:
        out(
            f'Done. The {label} is now the new drive, open at {saved.get("mount")}. The old drive was not changed. '
            'Keep it until you are sure, then unplug it. To go back to it, run: sudo python3 migrate.py back'
        )
    return 0


def back(settings, out=print, journal=JOURNAL, staging=STAGING, fstab=FSTAB, drive=None):
    """Go back to the old drive of `drive` (needed when both drives were moved): the
    settings and /etc/fstab name it again (its Btrfs subvolume too), and setup runs. The
    same checks, lock and durable record as a move, so it never overlaps another job, and
    `resume` finishes it after a restart. What was written to the newer drive since the
    move stays on it."""
    return with_operation(out, lambda: back_held(settings, out, journal, staging, fstab, drive))


NOT_MOVED = 'No drive was moved, so there is nothing to go back to. Your settings name no earlier drive'


class NothingMoved(str):
    """which_back's why when no drive was moved at all: nothing to do, which is no failure."""


def which_back(config, drive):
    """The drive `back` takes back, or (None, why not)."""
    moved = [d for d in DRIVES if config['storage'].get(d, {}).get('previous_drive')]
    if drive:
        if drive not in DRIVES:
            return None, WHICH_DRIVE
        if drive not in moved:
            return None, (
                f'The {DRIVES[drive][1]} was not moved, so there is nothing to go back to. '
                'Your settings name no earlier drive for it'
            )
        return drive, None
    if len(moved) > 1:
        return None, (
            'Both drives were moved. Say which one goes back: --drive data_ssd for the apps drive, '
            'or --drive media_hdd for the media drive'
        )
    if not moved:
        return None, NothingMoved(NOT_MOVED)
    return moved[0], None


def connected_uuids(folder='/dev/disk/by-uuid'):
    """The UUIDs of the filesystems connected now (no path is made from a UUID the
    settings hold)."""
    try:
        return set(os.listdir(folder))
    except OSError:
        return set()


def back_problem(config, path, drive, previous, current, fstab=FSTAB, page=None):
    """Why `back` can't take `drive` back now, or None: another job at work, the settings'
    records not valid, run from the drive it moves, the old drive not connected."""
    mount_key, label = DRIVES[drive]
    busy = nothing_at_work(recovery=recovery_lock(config), page=page)
    if busy:
        return busy + TRY_LATER
    if (
        not all(UUID.fullmatch(str(d.get('uuid', ''))) for d in (previous, current))
        or previous.get('fstype') not in FILESYSTEMS
        or not SUBVOLUME.fullmatch(str(previous.get('subvolume') or ''))
    ):
        return f'What your settings say about the {label} is not valid. {NOTHING_CHANGED}'
    if on_the_moved_drive(path, mount_path(config[mount_key])):
        return FROM_THE_DOWNLOAD.format(label=label)
    if previous['uuid'] not in connected_uuids():
        return f'The old {label} ({previous["uuid"]}) is not connected. Plug it in, then try again'
    return fstab_problem(mount_path(config[mount_key]), drive, current, fstab)


def back_held(settings, out, journal, staging, fstab, wanted=None, page=None):
    """back's work, under the operation lock (`page`: as move_held's)."""
    path, config = load_settings(settings)
    drive, why = which_back(config, wanted)
    if drive is None:
        out(why)
        return 1 if isinstance(why, NothingMoved) else 2
    mount_key, label = DRIVES[drive]
    previous = config['storage'][drive]['previous_drive']
    current = {k: v for k, v in config['storage'][drive].items() if k != 'previous_drive'}
    problem = back_problem(config, path, drive, previous, current, fstab, page)
    if problem:
        out(problem)
        return 2
    record(
        journal,
        phase='stopping',
        direction='back',
        drive=drive,
        mount=str(mount_path(config[mount_key])),
        old=current,
        new=previous,
        before=steps_working(config),
    )
    try:
        stop_writers(journal, own=page.own if page else ())
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        if page:
            page.stopped_by = exc
        return stopped_safely(exc, label, journal, staging, out)
    except KeyboardInterrupt:
        return stopped_safely(CTRL_C, label, journal, staging, out)
    switching(journal)
    return switch(path, config, drive, journal, staging, fstab, out)


def resume(settings, out=print, journal=JOURNAL, staging=STAGING, fstab=FSTAB):
    """After a restart (or once you put right what it said): a move cut off before its
    switch changed nothing (the apps are started again on the old drive); one cut off
    while it switched, or after it, is finished on the new drive. It waits for the lock."""
    return with_operation(out, lambda: resume_held(settings, out, journal, staging, fstab), wait=True)


def ran_again_on_old(saved, fstab):
    """A move recorded as switching whose /etc/fstab still names the old drive, while
    something it stopped (Docker, Samba, a NekoServer service) ran again since: it runs
    now, the computer was started again (Docker starts at boot), or it was started and
    stopped again meanwhile (stopped for a recovery, say). Its writes are on the old
    drive only."""
    new, drive = saved.get('new') or {}, saved.get('drive')
    if drive in DRIVES and fstab_names_new(saved.get('mount', ''), new, fstab, drive):
        return False
    stopped = [u for u in saved.get('stopped') or [] if isinstance(u, str) and UNIT.fullmatch(u)]
    if active(stopped):
        return True
    # What can't be known counts as "ran again": a record without the boot and the time
    # (written by an older release), this boot's ID unreadable, or systemd
    # not saying when a service last started. Starting over only copies again; switching
    # to a copy that is out of date would lose what was saved since.
    boot, since, now = saved.get('boot'), saved.get('since'), this_boot()
    if not (isinstance(boot, str) and boot and now and type(since) is int) or boot != now:
        return True
    started = started_since(stopped, since)
    return started is None or bool(started)


def switched_before(saved, settings):
    """The move in the record `saved` stopped after its switch to the new drive.
    "restart_failed" is a move stopped before its switch, whose apps did not all start
    again; an older release also wrote it after a switch, so the drive mounted tells them
    apart. It is looked for at the folder the settings name, never at one read from the record."""
    phase, drive = saved.get('phase'), saved.get('drive')
    if phase in ('started_partly', 'checking_server'):
        return True
    if phase != 'restart_failed' or not isinstance(drive, str) or drive not in DRIVES:
        return False
    _, config = load_settings(settings)
    mounted = mounted_identity(mount_path(config[DRIVES[drive][0]]))
    return (mounted or ('',))[0] == (saved.get('new') or {}).get('uuid')


def resume_held(settings, out, journal, staging, fstab):
    saved = read(journal)
    if saved is None:
        if Path(journal).exists():
            # A record that can't be read is not "nothing to do": it still keeps upgrades
            # and setup waiting, so resume must not say it is done.
            out(
                f'NekoServer cannot read its note of the drive move. {NOTHING_CHANGED}. Look at the note and at '
                'your drives, then delete the note once the drive is where it should be. '
                f'The note is {journal}, and this shows your drives: sudo findmnt'
            )
            return 2
        return 0
    phase = saved.get('phase')
    drive = saved.get('drive')
    label = DRIVES[drive][1] if isinstance(drive, str) and drive in DRIVES else 'drive'
    if phase == 'switching' and ran_again_on_old(saved, fstab):
        # Not switched yet, and what the move stopped runs again (a restart started it on
        # the old drive): what was written since is not on the new drive, so switching to
        # it would lose it. The move starts over instead (its copy is quick the second time).
        again = (
            'Go back again (sudo python3 migrate.py back)'
            if saved.get('direction') == 'back'
            else 'Start the move again (sudo python3 migrate.py move ...). It goes on with the copy already there, '
            'so it copies only what changed'
        )
        return stopped_safely(
            'your apps may have run again on the old drive before the switch (after a restart, say), '
            f'so the copy on the new drive may not be up to date. {again}',
            label,
            journal,
            staging,
            out,
        )
    if phase in ('switching', 'setup'):
        path, config = load_settings(settings)
        return switch(path, config, saved['drive'], journal, staging, fstab, out)
    if switched_before(saved, settings):
        path, config = load_settings(settings)
        checked_move(saved, config, saved['drive'])
        return started_and_checked(config, saved['drive'], journal, out)
    return stopped_safely(
        'it stopped half way, before the switch, perhaps because your server restarted', label, journal, staging, out
    )


def list_targets(settings, out=print):
    _, config = load_settings(settings)
    for drive, (_, label) in DRIVES.items():
        if not config.get('storage', {}).get(drive):
            continue
        try:
            found, left_out = targets(config, drive)
        except OSError as exc:
            out(
                f'The {label} ({drive}): NekoServer cannot read its folder ({exc.strerror}). '
                'Perhaps it is not plugged in, or your server cannot open it.'
            )
            continue
        out(f'Drives the {label} ({drive}) can move to:')
        for uuid, fstype, size, name in found:
            out(f'  {name}  {fstype}  {size / 1e9:.0f} GB   sudo python3 migrate.py move --drive {drive} --to {uuid}')
        if not found:
            out(
                '  None yet. It needs an empty filesystem on another disk, big enough. '
                'Make one first, for example: sudo mkfs.ext4 /dev/sdX1'
            )
        for why in left_out:
            out('  Not offered: ' + why)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('list', 'move', 'back', 'resume'))
    parser.add_argument(
        '--drive',
        choices=tuple(DRIVES),
        help='the drive to move: data_ssd (the apps drive) or media_hdd (the media drive, with the media and '
        'backups). With back, needed only when both were moved',
    )
    parser.add_argument('--to', help='with move: the UUID of the new drive\'s filesystem (list shows them)')
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('This needs administrator rights. Run it with sudo in front: sudo python3 migrate.py ...')
    try:
        read_settings(args.config)  # a damaged file is said in words, before anything is done
    except RuntimeError as exc:
        print(f'Nothing was moved: {exc}', file=sys.stderr)
        return 2
    if not shutil.which('rsync'):
        parser.error(
            'This needs the program rsync, which is not installed. Run setup again, which installs it, '
            'then try again: sudo bash install.sh'
        )
    if args.action == 'move' and not (args.drive and args.to):
        parser.error(
            'move needs --drive and --to. To see the drives and their UUIDs, run: sudo python3 migrate.py list'
        )
    if args.action == 'move' and not UUID.fullmatch(args.to):
        # Said apart, so a mistyped UUID is named as such rather than "needs --drive and --to".
        parser.error(
            f'--to {args.to} is not a filesystem UUID. Copy one from what this shows: sudo python3 migrate.py list'
        )
    if args.action == 'list':
        return list_targets(args.config)
    # A dropped SSH connection hangs the terminal up: the move goes on to its end without it
    # (and the commands it starts, which inherit this), never leaving the server stopped.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    if args.action == 'move':
        return move(args.config, args.drive, args.to, said)
    if args.action == 'back':
        return back(args.config, said, drive=args.drive)
    return resume(args.config, said)


if __name__ == '__main__':
    sys.exit(main())
