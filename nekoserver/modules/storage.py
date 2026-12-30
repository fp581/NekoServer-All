"""The drives: chosen by the person, found by their UUID, opened at every start.

Nothing here writes a filesystem. A new, empty drive the person chose is prepared first, by
new_drives.py; every other drive is opened as it is."""

import contextlib
import copy
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import types
from pathlib import Path
from typing import NamedTuple

import drive_table
import known_fixes
from translatable import counted, filled, listed, size_words, technical
from neko_common import (
    NEEDS_ROOT,
    app_named,
    command_failed,
    without_stop,
    in_english,
    nextcloud_enabled,
    atomic_json,
    atomic_write,
    drives_in_use,
    extra_drives,
    findmnt,
    mount_path,
    nas_disk_wwn,
    safe_path,
)

DEPENDENCIES = ['system', 'network_storage']
# The two roles every server has: (its record under "storage", the setting that says where it is mounted).
OLD_ROLES = (('data_ssd', 'data_mount'), ('media_hdd', 'media_mount'))
DESCRIPTION = 'Find the drives, open the ones you chose at every start, and place your apps and files on them'


# How /etc/fstab names a drive by its UUID ("UUID=1234-..."), and the file itself.
BY_UUID_WORD = 'UUID='
FSTAB = Path('/etc/fstab')
# How the setup window names a row of the drive list in an answer ("drive:4").
WINDOW_ROW = 'drive:'


def window_row(answer):
    """The number of the row the setup window names ("drive:4" is "4"), or None."""
    return answer.removeprefix(WINDOW_ROW) if answer.startswith(WINDOW_ROW) else None


class CommandFailed(RuntimeError):
    """A command that did not work: `said`, its own words, apart from the sentence."""

    def __init__(self, argv, said):
        self.said = said
        super().__init__(command_failed(argv, said))


def call(argv, timeout=30):
    """A tool's output, read with its messages in English (btrfs's "Some devices missing")."""
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False, env=in_english())
    if p.returncode:
        raise CommandFailed(argv, p.stderr.strip()[:400])
    return p.stdout.strip()


def inventory_now():
    """Every disk and partition, as lsblk JSON (one command, used by all drive pickers),
    each size exact ("16000900661248B")."""
    columns = 'NAME,SIZE,TYPE,FSTYPE,UUID,MOUNTPOINT,MOUNTPOINTS,MODEL,RM,TRAN,LABEL,WWN,ROTA'
    found = json.loads(call(['lsblk', '-J', '-b', '-o', columns]))
    return {**found, 'blockdevices': [with_exact_size(row) for row in found.get('blockdevices', [])]}


def with_exact_size(row):
    """An lsblk row and the rows in it, each size in bytes with its unit: lsblk -b gives the
    bare number (as text in older releases), which size_bytes would not know as bytes."""
    size = str(row.get('size', ''))
    exact = {**row, 'size': size + 'B'} if re.fullmatch(r'\d+', size, re.ASCII) else dict(row)
    if 'children' in row:
        exact['children'] = [with_exact_size(child) for child in row['children']]
    return exact


# What can hold a filesystem: a disk or partition, an opened encrypted drive (LUKS), an
# LVM volume or a software RAID array. The last three sit on top of one or more disks.
VOLUME_KINDS = ('part', 'disk', 'crypt', 'lvm', 'raid0', 'raid1', 'raid4', 'raid5', 'raid6', 'raid10', 'md')
DEV = '/dev/'  # where Linux shows drives
MAPPER = DEV + 'mapper/'  # and the unlocked encrypted ones, by the name they were opened with
BY_UUID = DEV + 'disk/by-uuid/'  # each filesystem by its UUID
# Where Linux keeps itself: the root and the boot folders (Arch often mounts the EFI
# partition at /efi). A disk holding any of them is the system disk.
SYSTEM_MOUNTS = ('/', '/boot', '/boot/efi', '/efi')


def mount_points(dev):
    """Every folder an lsblk row is mounted at. MOUNTPOINT names only one of them: a
    Btrfs system partition mounted as several subvolumes (/, /home, /.snapshots) may
    show /home there, so MOUNTPOINTS (util-linux 2.37 and newer) is read too."""
    found = {dev.get('mountpoint')} | set(dev.get('mountpoints') or ())
    return {m for m in found if m}


def holds_system(dev):
    """This lsblk row, or anything under it, holds the system (SYSTEM_MOUNTS)."""
    return bool(mount_points(dev) & set(SYSTEM_MOUNTS)) or any(holds_system(c) for c in dev.get('children', []))


def device_sub_uuid(name):
    """A Btrfs device's own UUID (UUID_SUB): each device of a pool has its own, a cloned
    drive the same as its original. None when it can't be read."""
    for path in (DEV + name, MAPPER + name):
        if os.path.exists(path):
            try:
                return call(['blkid', '-s', 'UUID_SUB', '-o', 'value', path]) or None
            except (RuntimeError, OSError, subprocess.SubprocessError):
                return None
    return None


def merged(rows, sub_uuid=device_sub_uuid):
    """One candidate per filesystem. A filesystem lsblk lists more than once is still one:
    an LVM volume or RAID array under each disk it spans (same name), or a Btrfs pool
    over several drives (one UUID, a device each, each device with its own UUID_SUB). Two
    other devices with one UUID are clones, which mounting by UUID can't tell apart."""
    by_uuid = {}
    for row in rows:
        by_uuid.setdefault(row['uuid'], []).append(row)
    return [one_filesystem(group, sub_uuid) for group in by_uuid.values()]


CLONED = (
    'Two connected drives have the same ID (UUID): one is a copy (a clone) of the other. Setup cannot tell them apart, so '
    'it stops here. Disconnect the copy, then run setup again.'
)


def one_filesystem(group, sub_uuid=device_sub_uuid):
    """The lsblk rows of one UUID as one candidate, on every disk they span. Btrfs rows are
    one pool only when each device has a UUID_SUB of its own: a copy of a Btrfs drive (dd,
    a disk cloner) has the same one, and the kernel could then write to either drive."""
    names = sorted({r['name'] for r in group})
    mountpoint = next((r['mountpoint'] for r in group if r['mountpoint']), None)
    sized = {}
    if len(names) > 1:
        if not all(r['fstype'] == 'btrfs' for r in group):
            raise RuntimeError(CLONED)
        pool_members(names, sub_uuid)
        sized = pool_size(group, mountpoint)
    disks = sorted({d for r in group for d in r['physical_disks'] if d})
    return {
        **group[0],
        'physical_disks': disks,
        'physical_disk': disks[0] if disks else None,
        'mountpoint': mountpoint,
        'unlocks': sorted({n for r in group for n in r.get('unlocks', ())}),
        **sized,
    }


# How many copies of the data a Btrfs data profile keeps, for working out how much of a
# pool over several drives is usable. RAID5 and RAID6 are counted as 2 and 3 copies,
# which is never more than they really hold (their parity takes less), so they are safe.
PROFILE_COPIES = {'SINGLE': 1, 'DUP': 2, 'RAID1': 2, 'RAID10': 2, 'RAID1C3': 3, 'RAID1C4': 4, 'RAID5': 2, 'RAID6': 3}


def kept_copies(sizes, copies):
    """Bytes usable on drives of these sizes when every piece of data is kept on `copies`
    different drives (RAID1 and the like): the most x with sum(min(size, x)) >= copies * x.
    A 32 GB drive mirrored with a 4 TB one holds 32 GB, not 2 TB."""
    if len(sizes) < copies:
        return 0
    low, high = 0, sum(sizes) // copies
    while low < high:
        middle = (low + high + 1) // 2
        if sum(min(s, middle) for s in sizes) >= copies * middle:
            low = middle
        else:
            high = middle - 1
    return low


def profile_capacity(profile, sizes):
    """Usable bytes of a Btrfs pool of drives of `sizes` keeping its data as `profile`."""
    if profile == 'SINGLE':
        return sum(sizes)
    if profile == 'DUP':  # both copies on the same drive
        return sum(sizes) // 2
    if profile == 'RAID0':  # striped over at least two drives
        return min(sum(sizes), 2 * (sum(sizes) - max(sizes)))
    return kept_copies(sizes, PROFILE_COPIES.get(profile, len(sizes)))


def data_profiles(names):
    """The data profiles of a Btrfs pool (RAID1, SINGLE...), read from one of its drives
    (`btrfs inspect-internal dump-tree -t chunk`, which needs root and the btrfs tool),
    or None when they can't be read. More than one while a conversion is unfinished."""
    for name in names:
        path = DEV + name if os.path.exists(DEV + name) else MAPPER + name
        if not os.path.exists(path):
            continue
        try:
            text = call(['btrfs', 'inspect-internal', 'dump-tree', '-t', 'chunk', path], timeout=60)
        except (RuntimeError, OSError, subprocess.SubprocessError):
            continue
        found = {
            (set(kind.split('|')) - {'DATA', 'METADATA', 'SYSTEM'} or {'SINGLE'}).pop()
            for kind in re.findall(r'\btype ([A-Z0-9|]+)', text)
            if 'DATA' in kind.split('|')
        }
        if found:
            return found
    return None


def mounted_capacity(folder):
    """Usable bytes of the filesystem mounted at `folder`, as it reports them (used and
    still free: Btrfs works out the free space by its data profile), or None."""
    try:
        found = os.statvfs(folder)
    except OSError:
        return None
    return (found.f_blocks - found.f_bfree + found.f_bavail) * found.f_frsize


def pool_size(group, mountpoint):
    """{'size', 'size_note'} for a Btrfs pool over several drives (its lsblk rows). Not the
    first drive's size (that would depend on the order lsblk lists them): the
    pool's own figure when it is mounted, else what its data profile makes usable, else,
    when the profile can't be read, only its smallest drive, to be safe (and said so)."""
    members = {r['name']: size_bytes(r.get('size')) for r in group}
    sizes = sorted(s for s in members.values() if s)
    named = {'sizes': ' + '.join(size_words(s) for s in sizes)}
    usable = mounted_capacity(mountpoint) if mountpoint else None
    if usable is not None:
        return {'size': f'{usable}B', 'size_note': counted(len(members), POOL_REPORTED, **named)}
    profiles = data_profiles(sorted(members)) if sizes else None
    if profiles:
        return {
            'size': f'{min(profile_capacity(p, sizes) for p in profiles)}B',
            'size_note': counted(
                len(members), POOL_BY_PROFILE, profiles=listed([technical(p) for p in sorted(profiles)]), **named
            ),
        }
    return {'size': f'{sizes[0]}B' if sizes else None, 'size_note': counted(len(members), POOL_UNREAD, **named)}


# The size note of a Btrfs pool over several drives (read inside brackets in the drive
# list), by the number of its drives. {sizes}: each drive's size ("500 GB + 1.0 TB").
POOL_REPORTED = {
    'one': 'a Btrfs pool of {count} drive ({sizes}); the usable space is what the pool itself reports',
    'other': 'a Btrfs pool of {count} drives ({sizes}); the usable space is what the pool itself reports',
}
POOL_BY_PROFILE = {
    'one': 'a Btrfs pool of {count} drive ({sizes}) that stores its data as {profiles}; this much is usable',
    'other': 'a Btrfs pool of {count} drives ({sizes}) that stores its data as {profiles}; this much is usable',
}
POOL_UNREAD = {
    'one': (
        'a Btrfs pool of {count} drive ({sizes}) whose layout (RAID1 or not) could not be read, so only its '
        'smallest drive is counted, to be safe. To read it, run setup with sudo, with the btrfs tool installed'
    ),
    'other': (
        'a Btrfs pool of {count} drives ({sizes}) whose layout (RAID1 or not) could not be read, so only its '
        'smallest drive is counted, to be safe. To read it, run setup with sudo, with the btrfs tool installed'
    ),
}


def pool_members(names, sub_uuid=device_sub_uuid):
    """Several devices with one Btrfs UUID are one pool only when each has a UUID_SUB of
    its own. One that can't be read (blkid needs root to read a device that is not in its
    cache) fails closed too, but says so: the drives are not known to be copies."""
    subs = [sub_uuid(n) for n in names]
    unread = [n for n, sub in zip(names, subs) if sub is None]
    if unread:
        raise RuntimeError(
            filled(
                'Setup could not read the Btrfs device ID of {drive}, so it stops here: without it, the drives of a '
                'Btrfs pool look the same as copies of one drive. Run  sudo bash install.sh  so setup may read it. If '
                'it still cannot, check that the drive is connected and working.',
                drive=technical(DEV + unread[0]),
            )
        )
    if len(set(subs)) != len(subs):
        raise RuntimeError(CLONED)


CRYPTTAB = Path('/etc/crypttab')


def unlocked_at_boot(name, crypttab=CRYPTTAB):
    """An opened encrypted drive (`name` as lsblk shows it) that Linux unlocks at every
    start, so it can be mounted then: it is listed in /etc/crypttab, without `noauto`
    (a line with it is only unlocked by hand)."""
    try:
        lines = crypttab.read_text().splitlines()
    except OSError:
        return False
    rows = [line.split() for line in lines if line.strip() and not line.lstrip().startswith('#')]
    return any(row[0] == name and 'noauto' not in (row[3].split(',') if len(row) > 3 else ()) for row in rows)


def boot_unlock_problem(device, crypttab=CRYPTTAB):
    """Why an encrypted drive can't be used yet, or None. That is the drive itself, or the
    encrypted drives under it (an LVM volume or RAID array on top of encrypted drives)."""
    names = [*(device.get('unlocks') or ()), *([device['name']] if device.get('kind') == 'crypt' else [])]
    locked = [n for n in names if not unlocked_at_boot(n, crypttab)]
    if not locked:
        return None
    return filled(
        '{drive} is an encrypted drive that you unlocked by hand. NekoServer needs it at every start, so Linux must '
        'unlock it then. Add it to /etc/crypttab (with a key file, or a password asked at start-up), restart, and run '
        'setup again.',
        drive=technical(MAPPER + locked[0]),
    )


def candidate(dev, parent, physical, unlocks=(), tran=None, wwn=None):
    """One lsblk row as a filesystem setup could use, or None. `unlocks`: the encrypted
    drives it sits on, which Linux must open before it can be mounted."""
    uuid = dev.get('uuid')
    fs = dev.get('fstype')
    kind = dev.get('type', '')
    if kind not in VOLUME_KINDS or not uuid or fs not in ('ext4', 'xfs', 'btrfs'):
        return None
    return {
        'uuid': uuid,
        'fstype': fs,
        'name': dev.get('name', ''),
        'size': dev.get('size'),
        'label': dev.get('label'),
        'model': dev.get('model') or parent,
        'mountpoint': dev.get('mountpoint') or next(iter(sorted(mount_points(dev))), None),
        'physical_disks': [physical],
        'kind': kind,
        'unlocks': list(unlocks),
        # On a NAS (iSCSI): its disk's transport and identity (WWN), never its sdX name.
        'network': tran == 'iscsi',
        'wwn': wwn,
    }


def unlocked(device):
    """The chosen drive, unless it is an encrypted one Linux doesn't unlock at start."""
    problem = boot_unlock_problem(device)
    if problem:
        raise RuntimeError(problem)
    return device


# Where Linux reports the software RAID arrays (each /sys/block/<md>/md).
SYS_BLOCK = '/sys/block'
RAID_KINDS = ('md', 'linear', 'raid0', 'raid1', 'raid4', 'raid5', 'raid6', 'raid10')


def raid_lost(name, sys_block=None):
    """What a software RAID array is missing, or None: the array `name` (md0, as lsblk
    and /sys/block name it) with a failed or absent drive, as the names of its failed drives
    (an empty list: a drive is missing). Reads nothing for other names."""
    md = Path(sys_block or SYS_BLOCK) / name / 'md'
    if not md.is_dir():
        return None
    try:
        missing = int((md / 'degraded').read_text().strip() or 0)
    except (OSError, ValueError):
        missing = 0
    failed = []
    for member in sorted(md.glob('dev-*')):
        try:
            states = (member / 'state').read_text().split(',')
        except OSError:
            continue
        if any(s.strip() == 'faulty' for s in states):
            failed.append(member.name[len('dev-') :])
    if not missing and not failed:
        return None
    return failed


# A RAID array that has lost a drive, chosen for NekoServer (setup stops), or already in use
# (a warning: a rerun never stops a working server for it): by the drives that failed, or
# MISSING when none failed and one is absent.
ARRAY_LOST_DRIVE = {
    'one': (
        'The RAID array {array} has lost a drive: {drives} failed. Files you put on it would be less protected: if '
        'another drive fails too, you may lose them. So setup stops here. Replace or reconnect the drive and let the '
        'array rebuild (cat /proc/mdstat shows the progress), then run setup again.'
    ),
    'other': (
        'The RAID array {array} has lost drives: {drives} failed. Files you put on it would be less protected: if '
        'another drive fails too, you may lose them. So setup stops here. Replace or reconnect the drives and let the '
        'array rebuild (cat /proc/mdstat shows the progress), then run setup again.'
    ),
}
ARRAY_MISSING_DRIVE = (
    'The RAID array {array} has lost a drive: a drive is missing. Files you put on it would be less protected: if '
    'another drive fails too, you may lose them. So setup stops here. Replace or reconnect the drive and let the array '
    'rebuild (cat /proc/mdstat shows the progress), then run setup again.'
)
IN_USE_LOST_DRIVE = {
    'one': (
        '{target}: the RAID array {array} has lost a drive ({drives} failed), so your files there are less protected: '
        'if another drive fails too, you may lose them. Replace the failed drive and let the array rebuild. The '
        'dashboard shows its state on Server health, under "Drive space and health".'
    ),
    'other': (
        '{target}: the RAID array {array} has lost drives ({drives} failed), so your files there are less protected: '
        'if another drive fails too, you may lose them. Replace the failed drives and let the array rebuild. The '
        'dashboard shows its state on Server health, under "Drive space and health".'
    ),
}
IN_USE_MISSING_DRIVE = (
    '{target}: the RAID array {array} has lost a drive (a drive is missing), so your files there are less protected: if '
    'another drive fails too, you may lose them. Replace or reconnect the drive and let the array rebuild. The '
    'dashboard shows its state on Server health, under "Drive space and health".'
)


def array_words(lost, forms, missing, **named):
    """The sentence for a RAID array that has lost a drive (raid_lost's `lost`)."""
    if not lost:
        return filled(missing, **named)
    return counted(len(lost), forms, drives=listed([technical(name) for name in lost]), **named)


def whole(device, sys_block=None):
    """The chosen drive, unless it is a RAID array that has lost a drive: what you put on
    it would start life with no second copy, and the mirror may be about to go too."""
    if device.get('kind') not in RAID_KINDS:
        return device
    lost = raid_lost(device.get('name', ''), sys_block)
    if lost is not None:
        raise RuntimeError(
            array_words(lost, ARRAY_LOST_DRIVE, ARRAY_MISSING_DRIVE, array=technical(device.get('name', '')))
        )
    return device


def discover_filesystems(inventory, sub_uuid=device_sub_uuid):
    """Return candidates, never auto-select a device on model/size alone."""
    rows, placed = [], []

    def walk(dev, parent='', disk=None, unlocks=(), tran=None, wwn=None):
        physical = dev.get('name', '') if dev.get('type') == 'disk' else disk
        if dev.get('type') == 'disk':
            tran, wwn = dev.get('tran'), dev.get('wwn')
        placed.append((dev, physical))
        row = candidate(dev, parent, physical, unlocks, tran, wwn)
        if row:
            rows.append(row)
        below = (*unlocks, dev.get('name', '')) if dev.get('type') == 'crypt' else unlocks
        for child in dev.get('children', []):
            walk(child, dev.get('model') or parent, physical, below, tran, wwn)

    for device in inventory.get('blockdevices', []):
        walk(device)
    os_disks, system_ids = system_disks(placed)
    # The system's own filesystems (and anything sharing a disk with them) are never offered.
    mine = [r for r in rows if r['uuid'] not in system_ids]
    return [v for v in merged(mine, sub_uuid) if not set(v['physical_disks']) & os_disks]


def system_disks(placed):
    """The disks and filesystem UUIDs of the system, from (lsblk row, its disk) pairs. A
    Btrfs system pool over two drives shows as mounted on one of them only (lsblk names
    one member): every disk with a device of a system filesystem is a system disk."""
    system_ids = {dev.get('uuid') for dev, _ in placed if mount_points(dev) & set(SYSTEM_MOUNTS)}
    os_disks = {disk for dev, disk in placed if mount_points(dev) & set(SYSTEM_MOUNTS)}
    os_disks |= {disk for dev, disk in placed if dev.get('uuid') and dev.get('uuid') in system_ids}
    return os_disks, system_ids


NOT_LINUX = {'ntfs': 'NTFS (Windows)', 'exfat': 'exFAT', 'vfat': 'FAT'}


def empty_disk(dev):
    """A whole disk with nothing on it yet (a new drive straight from the box): no
    filesystem, no partitions, not in use. Not RAM disks, eMMC boot areas or empty slots;
    a partition without a filesystem may be one Windows keeps for itself, so never those."""
    return (
        dev.get('type') == 'disk'
        and not dev.get('fstype')
        and not dev.get('children')
        and not dev.get('mountpoint')
        and dev.get('size') not in (None, '0B')
        and not re.match(r'(zram|ram|nbd)\d|mmcblk\d+(boot|rpmb)', dev.get('name', ''))
    )


# The two drive roles as a sentence names them.
THE_APPS_DRIVE = 'the apps drive'
THE_MEDIA_DRIVE = 'the media drive'
# The two drive roles of the settings, each with its short name.
DRIVES = (('data_ssd', THE_APPS_DRIVE), ('media_hdd', THE_MEDIA_DRIVE))


def drive_label(config, key, short):
    """What setup calls a drive when it asks for it: its short name, and what goes on it
    on this server (only that)."""
    from neko_common import drive_holds

    return short + ' (' + drive_holds(config, key) + ')'


GIB = 1024**3
# lsblk's size letters, either case, and the power of 1024 each stands for.
UNITS = {letter: power for power, unit in enumerate('BKMGTP') for letter in (unit, unit.lower())}


def size_bytes(text):
    """lsblk's size ("465.8G", "1.8T", "9.6M") in bytes, or None when it says none."""
    match = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*([BKMGTP])i?B?\s*', str(text or ''), re.IGNORECASE)
    if not match:
        return None
    return int(float(match[1].replace(',', '.')) * 1024 ** UNITS[match[2]])


def drive_size_words(text):
    """lsblk's size as it stands on the drive's box: "16.0 GB", "2.0 TB" (lsblk's own words
    when they say no size)."""
    found = size_bytes(text)
    return str(text or 'size unknown') if found is None else size_words(found)


def sizes(key):
    """(smallest, recommended) free space in GB for this drive: the drive space step's own
    numbers (capacity.py), so the two never disagree."""
    from modules import capacity

    return capacity.SSD if key == 'data_ssd' else capacity.HDD


# A filesystem keeps a share of its drive for itself (ext4 about 5 %: blocks reserved
# for root, its own tables), so a drive of exactly the minimum size never has that much
# free. The picker allows for it, so it never accepts a drive the drive space step then
# refuses.
OVERHEAD = 1.07


def big_enough(device, smallest):
    """The drive is big enough to have `smallest` GB free once formatted (a smaller one
    never can). Unknown sizes are left to the drive space step."""
    found = size_bytes(device.get('size'))
    return found is None or found >= smallest * GIB * OVERHEAD


def gb_on_box(size):
    """A drive's smallest size, in bytes, in the whole GB of a drive's box: rounded up, so a
    drive with that number on its box is never too small."""
    return math.ceil(size / 10**9)


def drive_needed(smallest):
    """The drive size that has `smallest` GB free once formatted, in the GB of a drive's box
    (size_words): said with the minimum, so a 23 GB drive is never refused as "too small: it
    needs at least 23 GB". The free space itself is counted in units of 1024, as the drive
    space step and the "minimum_free_gb" settings count it."""
    return gb_on_box(smallest * GIB * OVERHEAD)


def local_ssd(key, device):
    """The application SSD is on this PC: it holds the databases and setup's own records,
    and makes the apps fast. A disk on a NAS is for the media HDD and the backup drive."""
    if key == 'data_ssd' and device.get('network'):
        import drive_table

        raise RuntimeError(
            f"{drive_table.said(device, first=True)} is a disk on the NAS. The apps drive must be connected to "
            'this server (by USB 3, or inside it): it holds the databases and setup\'s own records, and is what makes '
            'the apps fast. Choose the NAS disk for the media drive, then run setup again. Nothing was changed.'
        )
    return device


def new_drive(record, device):
    """The settings of a drive just chosen: its UUID and filesystem, and nothing kept from
    the drive it replaces. The old drive's Btrfs subvolume ("/@data", say) would make an
    ext4 replacement fail its check, and a new Btrfs one look for a subvolume it may not
    have; the new drive's own subvolume is found again when it is mounted
    (remember_subvolumes, mount_all)."""
    record.clear()
    record.update(uuid=device['uuid'], fstype=device['fstype'])
    if device.get('network'):
        record['network'] = {'transport': 'iscsi', 'wwn': device.get('wwn')}


# A role with no drive yet, in a run that only looks, by the number of drives it could have.
NOT_CHOSEN = {
    'one': '{role}: not chosen yet. {count} formatted drive could be used.',
    'other': '{role}: not chosen yet. {count} formatted drives could be used.',
}


def role_drive(config, key, label, found, asking):
    """The drive of one role, by its UUID: the one in the settings, checked, or one
    chosen now. None when the role has no drive of its own to count: it is kept on the
    disk Linux runs from, or nothing is chosen in a run that only looks.
    `found`: (the filesystems setup may use, the drive list, lsblk's listing);
    `asking`: (apply, interactive, input_fn, out_fn)."""
    items, table, inventory = found
    apply, interactive, input_fn, out_fn = asking
    record = config['storage'][key]
    uuid = record.get('uuid', '').strip()
    if uuid:
        uuid = saved_choice(
            record,
            uuid,
            items,
            key,
            label,
            apply,
            inventory=inventory,
            config=config,
            interactive=interactive,
            out_fn=out_fn,
            table=table,
        )
    if uuid:
        return uuid
    if not apply:
        out_fn(counted(len(items), NOT_CHOSEN, role=PAGE_ROLES[key]))
        return None
    if not interactive:
        raise RuntimeError(
            f'No drive is chosen for {label} yet. Run  sudo bash install.sh  in a terminal on the server to choose it.'
        )
    row = choose_new(config, table, key, input_fn, out_fn)
    if row['system']:
        on_system_disk(record, key)
        return None
    other = config['storage'].get('data_ssd') or {}
    if key == 'media_hdd' and row['uuid'] and other.get('uuid') == row['uuid']:
        # The drive the apps were just given: both roles become folders of it.
        on_one_drive_both(config, row)
        return None
    device = whole(unlocked(row['device']))
    local_ssd(key, device)
    new_drive(record, device)
    return device['uuid']


# One filesystem saved for both roles as if it were two drives (one drive for both is saved
# with a folder for each, on_one_drive_both).
SAME_FILESYSTEM = (
    'my-config.json names the same drive as the apps drive and as the media drive, without a folder for each, '
    'so setup stops here. Take "media_hdd" out of "storage" in my-config.json and run  sudo bash install.sh  again: it '
    'asks for that drive anew, and you may choose the same one.'
)


def resolve_storage_identity(config, inventory, apply=False, interactive=False, input_fn=None, out_fn=print):
    """Identify disks by verified UUID. Explicit confirmation is required for unknown devices."""
    input_fn = input_fn or input  # looked up now: setup's own, or a test's stand-in
    import drive_table

    items = discover_filesystems(inventory)
    configured = config.setdefault('storage', {})
    # Everything connected, each drive with the number it is chosen by and named with after.
    table = drive_table.rows(inventory, config, items) if apply else []
    selected = set()
    selected_disks = set()
    for key, short in DRIVES:
        label = drive_label(config, key, short)
        record = configured.setdefault(key, {})
        if shared_folder(record, key):
            # A folder the NAS shares (NFS): no disk to look for here; network_storage
            # tried it out, and mounting it below shows whether it is still there.
            selected.add(record.get('uuid', '').strip())
            continue
        if system_folder(record, key):
            continue  # a folder of the disk Linux runs from: checked when it is mounted
        uuid = role_drive(config, key, label, (items, table, inventory), (apply, interactive, input_fn, out_fn))
        if uuid is None:
            continue
        if uuid in selected:
            raise RuntimeError(SAME_FILESYSTEM)
        selected_disks |= own_disks(uuid, items, selected_disks, apply)
        selected.add(uuid)
    return configured


# ---- a role kept on the disk Linux runs from ---------------------------------------------
# The person may choose that disk for the apps, for the media and backups, or for both (a
# PC with one drive). The role is then a folder of that disk, mounted at the role's usual
# place by a bind mount, so every path and every check stays what it is: findmnt shows
# such a mount as /dev/sda2[/var/lib/nekoserver/apps], the way it shows a Btrfs
# subvolume, and the record keeps that folder as its "subvolume", which every drive
# check (here and in the runtime) already compares.
# The folders are fixed, one for each role, and never one inside the other (the app
# backup copies the app folder: the backups must not be in it).
SYSTEM_FOLDERS = {'data_ssd': '/var/lib/nekoserver/apps', 'media_hdd': '/var/lib/nekoserver/media'}
# Both roles on one drive of its own (any number of drives works, one included): the drive
# is mounted once here, and each role is a folder of it, mounted at the role's usual place
# as on the disk Linux runs from.
ONE_DRIVE = '/mnt/nekoserver-drives/one'
ONE_DRIVE_KEY = 'one_drive'  # the drive's own line among the mounts (mount_specs)
SHARED_FOLDERS = {'data_ssd': ONE_DRIVE + '/nekoserver/apps', 'media_hdd': ONE_DRIVE + '/nekoserver/media'}


def on_one_drive(folder):
    """The folder is a role's on a drive both roles share (not the disk Linux runs from)."""
    return isinstance(folder, str) and folder in SHARED_FOLDERS.values()


def inside_filesystem(folder):
    """The folder as findmnt shows it inside its filesystem: /nekoserver/apps for one of
    the shared drive's, the folder itself on the disk Linux runs from."""
    return folder[len(ONE_DRIVE) :] if on_one_drive(folder) else folder


def system_folder(record, key):
    """The folder of the system disk this role is kept in, or None for a drive of its
    own. The settings name it ("folder"); only the role's own fixed folder is accepted,
    and that constant is what is used."""
    if not isinstance(record, dict) or record.get('folder') is None:
        return None
    if key in SHARED_FOLDERS and record['folder'] == SHARED_FOLDERS[key]:
        return SHARED_FOLDERS[key]
    if key not in SYSTEM_FOLDERS or record['folder'] != SYSTEM_FOLDERS[key]:
        raise RuntimeError(
            f'"folder" of "{key}" under "storage" in my-config.json must be {SYSTEM_FOLDERS.get(key, "left out")}: '
            'setup sets it when you choose the system drive. Take it out and run setup again to choose a drive.'
        )
    return SYSTEM_FOLDERS[key]


def system_folders(config):
    """{where a role is mounted: its folder on the system disk} for the roles kept there."""
    found = {}
    for key, mount_key in (('data_ssd', 'data_mount'), ('media_hdd', 'media_mount')):
        folder = system_folder(config.get('storage', {}).get(key), key)
        if folder:
            found[str(mount_path(config[mount_key]))] = folder
    return found


def system_filesystem():
    """(UUID, filesystem type) of the filesystem Linux runs from."""
    found = (findmnt('UUID,FSTYPE', '/', '--target') or '').split()
    if len(found) != 2:
        raise RuntimeError(
            'Setup cannot tell which drive Linux runs from, so it cannot keep anything of NekoServer on it. Run setup '
            'again and choose another drive. (findmnt / gave no UUID.)'
        )
    return found[0], found[1]


def system_free_gb():
    """The room left on the filesystem Linux runs from, in GB."""
    return shutil.disk_usage('/').free // 10**9


# ---- snapshots of the disk Linux runs from (1.0.1, seen on CachyOS) ----------------------
# Linux on Btrfs often comes with a tool that keeps snapshots of "/": snapper with a
# snapshot around every package update (CachyOS, Garuda), Timeshift in its Btrfs mode
# (Linux Mint). A role kept on that disk is a folder of the snapshotted tree, so every
# snapshot keeps the apps' data and the media too: files deleted later go on taking room,
# and going back to a snapshot takes NekoServer's side back with Linux. Setup changes
# nothing about the snapshots; the drive list says it before that disk is chosen.
# openSUSE keeps /var in a subvolume of its own, outside its snapshots: nothing is said there.
SYSTEM_HOME = '/var/lib/nekoserver'  # the folder both of SYSTEM_FOLDERS are in
SNAPPER_CONFIGS = 'etc/snapper/configs'
TIMESHIFT_SETTINGS = 'etc/timeshift/timeshift.json'
SNAPPER_ROOT = re.compile(r'^\s*SUBVOLUME\s*=\s*(["\']?)/\1\s*$', re.MULTILINE)


def snapshot_tools(root='/'):
    """The tools set up to keep snapshots of the tree Linux runs from, by the names people
    know them by: snapper with a configuration for "/", Timeshift in its Btrfs mode. Read
    from their settings, which every account may read; one that cannot be read, or says
    something else, counts as not there."""
    found = []
    try:
        configs = sorted(p for p in (Path(root) / SNAPPER_CONFIGS).iterdir() if p.is_file())
        if any(SNAPPER_ROOT.search(p.read_text(errors='replace')) for p in configs):
            found.append('snapper')
    except OSError:
        pass
    try:
        settings = json.loads((Path(root) / TIMESHIFT_SETTINGS).read_text(errors='replace'))
        if isinstance(settings, dict) and str(settings.get('btrfs_mode')).lower() == 'true':
            found.append('Timeshift')
    except (OSError, ValueError):
        pass
    return found


def kept_with_linux(root='/'):
    """NekoServer's folder on the disk Linux runs from is part of the tree "/" is (Btrfs
    gives every subvolume a device number of its own): what a snapshot of "/" holds. The
    folder that is there counts, or the nearest one above it while it is not made yet."""
    folder = Path(root) / SYSTEM_HOME.lstrip('/')
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder.stat().st_dev == Path(root).stat().st_dev


def system_snapshots(root='/'):
    """The snapshot tools whose snapshots would hold a role kept on the disk Linux runs
    from; [] when there are none, when Linux is not on Btrfs, or when NekoServer's folder
    is in a subvolume of its own (snapshots stop at one)."""
    try:
        if system_filesystem()[1] != 'btrfs' or not kept_with_linux(root):
            return []
    except (OSError, RuntimeError):
        return []
    return snapshot_tools(root)


def on_one_drive_both(config, row):
    """Both roles placed on the drive in this row of the list (the media role chosen on
    the drive the apps were just given): each a folder of it."""
    device = whole(unlocked(row['device']))
    for key in ('data_ssd', 'media_hdd'):
        record = config['storage'].setdefault(key, {})
        record.clear()
        record.update(uuid=device['uuid'], fstype=device['fstype'], folder=SHARED_FOLDERS[key])


def shared_with(config):
    """(the shared drive's UUID, its filesystem type) when both roles are on one drive of
    its own; None otherwise."""
    storage = config.get('storage', {})
    records = [storage.get(key) if isinstance(storage.get(key), dict) else {} for key in ('data_ssd', 'media_hdd')]
    if all(on_one_drive(record.get('folder')) for record in records) and records[0].get('uuid') == records[1].get(
        'uuid'
    ):
        return records[0]['uuid'], records[0].get('fstype', '')
    return None


def on_system_disk(record, key):
    """The settings of a role just placed on the disk Linux runs from."""
    uuid, fstype = system_filesystem()
    record.clear()
    record.update(uuid=uuid, fstype=fstype, folder=SYSTEM_FOLDERS[key])


def validate_system_folder(uuid, fstype):
    """A role kept on the system disk names the filesystem Linux runs from now (a
    reinstalled Linux has another: setup stops instead of using a folder of it unasked)."""
    if system_filesystem() != (uuid, fstype):
        raise RuntimeError(
            f'The settings keep a part of NekoServer on the system drive (UUID {uuid}), but Linux now runs from '
            'another one. That happens when Linux was installed again, or when the settings come from another server. '
            'Take that drive\'s entry out of "storage" in my-config.json and run setup again to choose where it goes. '
            'Nothing was changed.'
        )


def no_spaces(folder):
    """The folder a drive opens at, which /etc/fstab cannot hold with a space in its name."""
    if any(c.isspace() for c in folder):
        raise RuntimeError(
            filled(
                'A drive cannot open at a folder with a space in its name: {folder}. Change that folder in '
                'my-config.json, then run setup again.',
                folder=technical(folder),
            )
        )


def bind_line(folder, mountpoint):
    """The fstab line that mounts a folder of the system disk, or of the drive both roles
    share (once that drive is mounted), at a role's place."""
    no_spaces(mountpoint)
    if on_one_drive(folder):
        # nofail: a drive that is late or missing (a mirror that lost a disk) never stops
        # the PC from starting; the apps wait for these mounts.
        return f'{folder} {mountpoint} none bind,nofail,x-systemd.requires-mounts-for={ONE_DRIVE} 0 0'
    return f'{folder} {mountpoint} none bind 0 0'


# The options of the shared drive's folders, as setup writes them now and wrote before.
ONE_DRIVE_BINDS = (
    f'bind,nofail,x-systemd.requires-mounts-for={ONE_DRIVE}',
    f'bind,x-systemd.requires-mounts-for={ONE_DRIVE}',
)


def own_bind_line(found):
    if len(found) != 6 or found[2] != 'none' or found[4:] != ['0', '0']:
        return False
    if found[0] in SYSTEM_FOLDERS.values():
        return found[3] == 'bind'
    return on_one_drive(found[0]) and found[3] in ONE_DRIVE_BINDS


def bind_line_index(lines, mountpoint, entry, connected=None, notes=None):
    """The index of the fstab line to replace with `entry` (a role's folder on the system
    disk), None when its place has no line yet. NekoServer's own line there is replaced:
    its bind line, or its line for a drive that is not connected any more (the drive given
    up for the system disk). Any other line for the place stops setup."""
    folder = f'the folder {entry.split()[0]}'
    connected = connected or drive_connected
    return replaceable_line(lines, mountpoint, own_bind_line, connected, notes, folder + ' on the system drive', folder)


def replaceable_line(lines, mountpoint, mine, connected, notes, replaced_by, written_for, why=''):
    """The index of the one fstab line for `mountpoint`'s folder that NekoServer may
    replace, None when the folder has no line yet: its own line of this kind (`mine`), or
    its line for a drive that is not connected any more, said through `notes` as
    `replaced_by`. Any other line for the folder stops setup, saying what NekoServer did
    not write it for (`written_for`) and `why` it mounts the folder itself."""
    folder = fstab_folder(mountpoint)
    matches = [
        (i, s.split())
        for i, s in enumerate(lines)
        if s.strip() and not s.lstrip().startswith('#') and len(s.split()) >= 2 and fstab_folder(s.split()[1]) == folder
    ]
    if not matches:
        return None
    index, found = matches[0]
    if len(matches) == 1 and mine(found):
        return index
    if len(matches) == 1 and own_line(found) and not connected(found[0][len(BY_UUID_WORD) :]):
        if notes is not None:
            notes.append(
                f'{mountpoint}: the earlier drive ({found[0]}) is not connected. Its line in /etc/fstab '
                f'is replaced by one for {replaced_by}.'
            )
        return index
    theirs = '\n'.join('    ' + lines[i].strip() for i, _ in matches)
    raise RuntimeError(
        f'/etc/fstab already has a line for {mountpoint}, which NekoServer did not write for {written_for}:\n'
        f'{theirs}\n{why}Take that line out of /etc/fstab, close what is open there (sudo umount <folder>), '
        'and run  sudo bash install.sh  again.'
    )


def shared_folder(record, key):
    """The address of the folder a NAS shares over NFS that this drive's saved record names
    (nfs_exports.py), or None for a drive that is a disk. Only the media drive may be one:
    the SSD holds the databases and setup's own records."""
    import nfs_exports

    export = nfs_exports.checked_record(record, f'"{key}" under "storage"')
    if export and key == 'data_ssd':
        raise RuntimeError(
            f'The apps drive cannot be a folder shared over NFS ({export}): it holds the databases and '
            "setup's own records, and must be connected to this server (by USB 3, or inside it). Take \"data_ssd\" out "
            'of "storage" in my-config.json and run  sudo bash install.sh  again. Nothing was changed.'
        )
    return export


def shared_folders(config):
    """{identity: address} of the drives in the settings that are folders shared over NFS."""
    found = {}
    for key, record in config.get('storage', {}).items():
        export = shared_folder(record, key) if isinstance(record, dict) else None
        if export:
            found[record['uuid']] = export
    return found


def choose_new(config, table, key, input_fn, out_fn):
    """The drive for `key`, asked for in the list of everything connected (drive_table.py):
    by its number there (nothing is typed back; the choice is said in words). A drive that cannot have the
    role (the disk Linux runs from, one in use elsewhere, the USB backup drive, a disk on
    the NAS for the app SSD, one too small) is in the list with the reason, and refused."""
    import drive_table

    if not drive_table.usable(table, key, config):
        why = drive_table.none_usable(table, key, config)
        import setup_progress

        if setup_progress.page_looks_again():
            drive_table.show_once(table, config, out_fn)
            drive_table.wait_to_look_again(why, input_fn, out_fn)
        raise RuntimeError(why)
    drive_table.show_once(table, config, out_fn)
    return drive_table.ask(table, key, config, input_fn, out_fn)


def not_offered(inventory, uuid):
    """Why a connected filesystem with this UUID is not one setup offers (a loop device, a
    filesystem Linux apps can't use, the system disk), or None when none is connected."""

    def walk(dev, system):
        here = system or holds_system(dev)
        if dev.get('uuid') == uuid:
            return why_not(dev, here)
        return next((found for child in dev.get('children', []) if (found := walk(child, here))), None)

    return next((found for dev in inventory.get('blockdevices', []) if (found := walk(dev, False))), None)


def why_not(dev, system):
    """The reason one lsblk row is not offered as a drive."""
    name, kind, fs = DEV + str(dev.get('name')), dev.get('type', ''), dev.get('fstype')
    if system:
        return f'{name} is on the system drive, which NekoServer never uses for your files'
    if kind not in VOLUME_KINDS:
        what = 'a loop device (a file attached as a disk)' if kind == 'loop' else f'a "{kind}" device'
        return (
            f'{name} is {what}, which NekoServer does not use for its drives: they must be real drives (or their '
            'partitions, LVM volumes, RAID arrays or encrypted drives)'
        )
    if fs not in ('ext4', 'xfs', 'btrfs'):
        return f'{name} is formatted {NOT_LINUX.get(fs, fs or "with nothing yet")}, not ext4, XFS or Btrfs'
    return None


def saved_choice(
    record, uuid, items, key, label, apply, inventory=None, config=None, interactive=False, out_fn=print, table=()
):
    """A drive already in the settings: it must be connected, of the same type and, when
    setup goes on to mount it, unlocked by Linux at every start as a newly chosen one must
    be (settings reused after a reinstall may name an encrypted drive opened by hand).
    Returns its UUID, or '' when setup asks for the drive again: it is too small, or it
    is not connected (replaced) and someone is at the keyboard."""
    matches = [d for d in items if d['uuid'] == uuid]
    if len(matches) > 1:
        raise RuntimeError(CLONED)
    if not matches:
        asking = apply and interactive
        said = gone_said(key, uuid, not_offered(inventory or {}, uuid), asking)
        if not asking:
            raise known_fixes.KnownFailure(said, 'drive_missing')
        out_fn(said)
        record.pop('uuid', None)
        record.pop('fstype', None)
        return ''
    if apply and too_small(matches[0], key, label, config or {}, interactive, out_fn):
        record.pop('uuid', None)
        record.pop('fstype', None)
        return ''
    if record.get('fstype') and record['fstype'] != matches[0]['fstype']:
        raise RuntimeError(
            filled(
                OTHER_FORMAT,
                uuid=technical(uuid),
                found=technical(matches[0]['fstype']),
                saved=technical(record['fstype']),
            )
        )
    if apply:
        unlocked(matches[0])
        local_ssd(key, matches[0])
        same_nas_disk(record, matches[0], label)
        said_last_time(table, uuid, key, out_fn)
    record['fstype'] = matches[0]['fstype']
    return uuid


HELD = {'data_ssd': 'the apps', 'media_hdd': 'the media files and the backups'}


def gone_said(key, uuid, reason, asking):
    """A saved drive that setup cannot use now, in plain words: the drive that held the
    apps is not connected (or is connected but cannot be used, `reason`), and what to do:
    choose the new one now when setup asks (`asking`), else in a terminal. Nothing is
    formatted either way. Raised, it names its fix (known_fixes 'drive_missing')."""
    drive = f'The drive that held {HELD.get(key, "your files")} (UUID {uuid})'
    if asking:
        unplugged, choose = 'stop here (Ctrl+C), connect it', 'choose the new one below'
    else:
        unplugged = 'connect it'
        choose = 'run  sudo bash install.sh  in a terminal on the server and choose the new one'
    if reason:
        return (
            f'{drive} is connected, but {reason}. To use another one, {choose}. No drive is formatted without your yes.'
        )
    return (
        f'{drive} is not connected. If it is only unplugged, {unplugged} and run setup again. '
        f'If you replaced it, {choose}. No drive is formatted without your yes.'
    )


def said_last_time(table, uuid, key, out_fn):
    """A rerun says which drive it uses again: as the list names it, with its UUID."""
    import drive_table

    row = drive_table.saved_row(table, uuid)
    if row:
        out_fn(drive_table.last_time(row, key))


def same_nas_disk(record, device, label):
    """A drive saved as being on the NAS is still that NAS disk (the same WWN, when the NAS
    reports one), and a drive on the NAS is noted as one (older settings may not say so)."""
    saved = record.get('network')
    if device.get('network'):
        wwn = nas_disk_wwn(
            (saved or {}).get('wwn'),
            device.get('wwn'),
            label.removeprefix('the '),
            'Check on the NAS which LUN is which, then run setup again.',
        )
        record['network'] = {'transport': 'iscsi', 'wwn': wwn}
    elif saved:
        record.pop('network', None)


# A saved drive smaller than its role needs; {note} says how a Btrfs pool's size was counted.
TOO_SMALL = (
    '{drive}, the drive saved as {role}, is too small: NekoServer needs one of at least {needed} GB ({free} GB free once '
    'formatted).'
)
TOO_SMALL_POOL = (
    '{drive}, the drive saved as {role}, is too small ({note}): NekoServer needs one of at least {needed} GB ({free} GB '
    'free once formatted).'
)


def too_small(device, key, label, config, interactive, out_fn):
    """A saved drive smaller than the drive needs (older settings were checked only after
    mounting it): True when setup asks for the drive again. A server already set up
    on it is left as it is (the drive space step says how full it is), and so is one the
    settings mount already: choosing another then means taking that one out first, which
    the message says how to do."""
    smallest, _ = sizes(key)
    folder = config.get('data_mount' if key == 'data_ssd' else 'media_mount', '')
    if big_enough(device, smallest) or (Path(str(config.get('data_mount', ''))) / 'docker-engine').is_dir():
        return False
    import drive_table

    named = {
        'drive': drive_table.said(device, first=True),
        'role': drive_table.role(key),
        'needed': drive_needed(smallest),
        'free': smallest,
        'note': device.get('size_note'),
    }
    said = filled(TOO_SMALL_POOL if device.get('size_note') else TOO_SMALL, **named)
    if device.get('mountpoint') and device['mountpoint'] == folder:
        raise RuntimeError(
            f'{said} To choose another, take it out first:  sudo umount {folder} , take the line with '
            f"UUID={device['uuid']} out of /etc/fstab (sudo nano /etc/fstab), then run  sudo bash install.sh  "
            'again in a terminal: it asks for the drive anew. Nothing on the drive is changed.'
        )
    if not interactive:
        raise RuntimeError(f'{said} Run  sudo bash install.sh  in a terminal to choose another one.')
    out_fn(f'{said} Choose {label} again:')
    return True


def own_disks(uuid, items, taken, apply):
    """The physical disks the chosen filesystem is on (all of them, for a pool or an
    array), none of which the other drive may share."""
    physical = set(next(v['physical_disks'] for v in items if v['uuid'] == uuid))
    if physical & taken:
        raise RuntimeError(
            'The apps drive and the media drive are two parts of one physical drive, so setup stops here. Run '
            ' sudo bash install.sh  again and choose either a second drive, or the same part for both. If '
            'my-config.json already names them, take "media_hdd" out of "storage" there first.'
        )
    if not physical and apply:
        name = next((v['name'] for v in items if v['uuid'] == uuid), uuid)
        raise RuntimeError(
            f'Setup cannot tell which physical drive /dev/{name} is on, so it cannot make sure the apps drive and '
            'the media drive are two different drives. It stops here. Run setup again and choose a part of '
            'a real drive instead. (Linux lists no disk under it, as with a loop device or a disk image.)'
        )
    return physical


def network_uuids(config):
    """The drives in the settings that are on a NAS (recorded when they were chosen)."""
    return frozenset(
        record['uuid']
        for record in config.get('storage', {}).values()
        if isinstance(record, dict) and record.get('network') and record.get('uuid')
    )


# Settings of a drive that are not as setup writes them ({name}: "data_ssd", "d3" ...).
NO_UUID = (
    '"uuid" of "{name}" under "storage" in my-config.json is missing or is not a drive\'s ID, so setup stops here. Take '
    '"{name}" out of "storage" and run  sudo bash install.sh  again to choose the drive, or put its UUID there (lsblk -f '
    'lists them).'
)
WRONG_FSTYPE = (
    '"fstype" of "{name}" under "storage" in my-config.json must be ext4, xfs or btrfs. Setup stops until it is fixed '
    '(lsblk -f shows how the drive is formatted).'
)


# A connected drive that is not formatted as the settings say it is.
OTHER_FORMAT = (
    'The drive with ID {uuid} is formatted {found}, but the settings say {saved}, so setup stops here. Check that it is '
    'the right drive. If it is, correct its "fstype" under "storage" in my-config.json, then run setup again.'
)


def role_spec(config, key, mount_key):
    """What to mount for one of the two roles, from the settings, checked: (the role, the
    UUID, the filesystem type, where it is mounted, its Btrfs subvolume or None)."""
    record = config.get('storage', {}).get(key, {})
    uuid = record.get('uuid', '').strip()
    fstype = record.get('fstype', '').strip()
    target = str(mount_path(config[mount_key]))
    if not uuid or not re.fullmatch(r'[A-Za-z0-9-]{8,80}', uuid):
        raise RuntimeError(filled(NO_UUID, name=key))
    if not shared_folder(record, key) and fstype not in ('ext4', 'xfs', 'btrfs'):
        raise RuntimeError(filled(WRONG_FSTYPE, name=key))
    if not Path(target).is_absolute() or str(Path(target)) in ('/', '/mnt', '/srv', '/home', '/var'):
        raise RuntimeError(
            filled(
                'Setup never opens a drive at {folder}: that folder belongs to Linux or holds other drives. Change '
                '"{setting}" in my-config.json (config.json shows the usual one), then run setup again.',
                folder=technical(target),
                setting=technical(mount_key),
            )
        )
    if Path(target).is_symlink():
        raise RuntimeError(
            filled(
                '{folder} is a link to another folder, and setup never opens a drive at a link. Take the link away, or '
                'change "{setting}" in my-config.json, then run setup again.',
                folder=technical(target),
                setting=technical(mount_key),
            )
        )
    return key, uuid, fstype, target, subvolume_of(record)


def mount_specs(config):
    roles = [role_spec(config, key, mount_key) for key, mount_key in OLD_ROLES]
    if Path(roles[0][3]) in Path(roles[1][3]).parents or Path(roles[1][3]) in Path(roles[0][3]).parents:
        raise RuntimeError(
            '"data_mount" and "media_mount" in my-config.json must be two folders, neither inside the other. Setup stops '
            'until they are fixed.'
        )
    shared = shared_with(config)
    # One drive for both roles: the drive itself first, then the two folders of it.
    specs = [(ONE_DRIVE_KEY, shared[0], shared[1], ONE_DRIVE, None)] if shared else []
    specs += roles + extra_specs(config)
    # Two roles kept on the system disk are two folders of one filesystem: the same UUID,
    # told apart by their folders. Two drives of their own are two filesystems.
    drives = [s[1] for s in specs if s[3] not in system_folders(config)]
    if len(set(drives)) != len(drives) or len({s[3] for s in specs}) != len(specs):
        raise RuntimeError(
            'my-config.json names one drive, or one folder to open a drive at, twice, so setup stops here. Each entry '
            'under "storage" needs a UUID of its own, and "data_mount" and "media_mount" must be two folders.'
        )
    return specs


def extra_specs(config):
    """The drives beyond the SSD and the media drive that something is placed on
    ("locations" naming a drive under "storage"): each mounted at its own folder under
    /mnt/nekoserver-drives, by the same rules as the two."""
    from neko_common import EXTRA_MOUNTS, drives_in_use, extra_drives

    specs = []
    # An extra drive added from the dashboard's Drives page ("added": true) is mounted
    # before anything is put on it; any other drive only once something is placed on it.
    added = {name for name, record in extra_drives(config).items() if record.get('added') is True}
    in_use = set(drives_in_use(config))
    for name in sorted(in_use | added):
        record = extra_drives(config)[name]
        uuid, fstype = str(record.get('uuid', '')).strip(), str(record.get('fstype', '')).strip()
        if not re.fullmatch(r'[A-Za-z0-9-]{8,80}', uuid):
            raise RuntimeError(filled(NO_UUID, name=name))
        if name not in in_use and not Path(BY_UUID + uuid).exists():
            # Added with nothing on it yet, and unplugged (a USB disk): setup, upgrades and
            # Add go on without it. Setup run again with it plugged in mounts it.
            continue
        if not shared_folder(record, name) and fstype not in ('ext4', 'xfs', 'btrfs'):
            raise RuntimeError(filled(WRONG_FSTYPE, name=name))
        specs.append((name, uuid, fstype, str(EXTRA_MOUNTS / name), subvolume_of(record)))
    return specs


def subvolume_of(record):
    """The Btrfs subvolume a drive is used with ("/" + path inside the filesystem, from
    `storage.<drive>.subvolume`), or None for the filesystem's default (and other types)."""
    value = record.get('subvolume')
    if value in (None, '', '/'):
        return None
    if record.get('folder'):
        # A role on the system disk: the folder as findmnt shows it, learned when it was mounted.
        if not isinstance(value, str) or not value.startswith('/') or any(c.isspace() for c in value):
            raise RuntimeError(
                '"subvolume" under "storage" in my-config.json must be the folder findmnt shows for that drive, such as '
                '/var/lib/nekoserver/apps. Take the line out and run setup again: setup finds the folder itself.'
            )
        return value.rstrip('/')
    if (
        record.get('fstype') != 'btrfs'
        or not isinstance(value, str)
        or not value.startswith('/')
        or '..' in value.split('/')
        or any(c.isspace() or c == ',' for c in value)
    ):
        raise RuntimeError(
            '"subvolume" under "storage" in my-config.json must be the path of a Btrfs subvolume, such as /@data, and only '
            'a drive formatted Btrfs has one. Setup stops until it is fixed.'
        )
    return value.rstrip('/')


def mounted_subvolume(target, run=subprocess.run):
    """The subvolume a Btrfs drive is mounted with at `target` ("/@data"), or None when
    nothing is mounted there or it is the filesystem's top level."""
    source = findmnt('SOURCE', target, run=run) or ''
    if '[' not in source:
        return None
    inside = source.split('[', 1)[1].rstrip(']')
    return inside.rstrip('/') or None


def remember_subvolumes(config, run=subprocess.run):
    """A Btrfs drive that is already mounted in a subvolume other than the default keeps
    that subvolume: fstab is written with it, so a restart mounts the same tree, not the
    filesystem's default one (whose files the apps would find missing)."""
    for key, mount_key in [('data_ssd', 'data_mount'), ('media_hdd', 'media_mount')]:
        record = config.get('storage', {}).get(key, {})
        if record.get('subvolume') or (record.get('fstype') != 'btrfs' and not record.get('folder')):
            continue
        found = mounted_subvolume(config[mount_key], run)
        if found:
            record['subvolume'] = found


def validate_device(uuid, fstype):
    source = Path(BY_UUID + uuid)
    if not source.exists():
        raise known_fixes.KnownFailure(
            f'The drive with ID {uuid} is not connected, so setup stops here. Connect it, then run setup again '
            '(lsblk -f lists the drives this server sees).',
            'drive_missing',
            f'The drive with ID {uuid} is not connected',
        )
    actual_type = call(['blkid', '-s', 'TYPE', '-o', 'value', str(source)])
    if actual_type != fstype:
        raise RuntimeError(
            filled(OTHER_FORMAT, uuid=technical(uuid), found=technical(actual_type), saved=technical(fstype))
        )
    real = source.resolve()
    host_source = (findmnt('SOURCE', '/', '--target') or '').split('[')[0]
    host_block = Path(host_source)
    # Refuse using the exact OS filesystem even when identified by alternate device path,
    # or by its UUID (by-uuid may name another device of a Btrfs system pool).
    if (host_block.exists() and host_block.resolve() == real) or findmnt('UUID', '/', '--target') == uuid:
        raise RuntimeError(
            f'The settings name the system drive (UUID {uuid}, the drive Linux runs from) as if it were a drive of its '
            'own, so setup stops here. Take that drive\'s entry out of "storage" in my-config.json and run setup again '
            'to choose where it goes.'
        )
    return str(source)


# A drive on a NAS (iSCSI, network_storage.py) is mounted once the network
# is up and this PC has logged in to the NAS (_netdev, and the login service required);
# an ext4 one that loses the NAS long enough to fail writes turns read-only rather than
# carry on half-written (errors=remount-ro), so nothing writes past a fault unseen.
NETWORK_OPTIONS = ',_netdev,x-systemd.requires={unit}'
NETWORK_EXT4 = ',errors=remount-ro'


def login_unit():
    """The service that logs this PC in to the NAS at every start, on this Linux."""
    import host

    return host.service('iscsi-login')


def disk_of(uuid, sys_class=Path('/sys/class/block')):
    """The disk (sdc) the filesystem with this UUID is on: itself, or the disk its
    partition belongs to. None when it is not connected."""
    try:
        name = Path(os.path.realpath(BY_UUID + uuid)).name
    except OSError:
        return None
    entry = Path(sys_class) / name
    if not entry.exists():
        return None
    return Path(os.path.realpath(entry)).parent.name if (entry / 'partition').exists() else name


def on_network(uuid):
    """Where the filesystem with this UUID comes from when it is on a NAS's iSCSI disk
    ({'portal', 'iqn', 'lun'}), else None."""
    from modules.network_storage import where

    disk = disk_of(uuid)
    return where(disk) if disk else None


# How long a drive may take to appear at boot before its mount is given up. Large hard
# drives, in USB enclosures or spinning up one after another, can take half a minute; a
# shorter wait can leave the HDD unmounted, and Docker and every app with it.
# `nofail` keeps the rest of the boot from waiting for it.
MOUNT_OPTIONS = 'defaults,nofail,x-systemd.device-timeout=90s'
# Lines NekoServer wrote before, upgraded in place.
OLDER_OPTIONS = ('defaults,nofail,x-systemd.device-timeout=15s',)


def fstab_line(uuid, fstype, mountpoint, subvolume=None, network=None):
    """The line that mounts a drive at every start. `network`: the drive is on a NAS
    (None: found out from the drive itself, on_network)."""
    no_spaces(mountpoint)
    if network is None:
        network = on_network(uuid) is not None
    options = MOUNT_OPTIONS
    if network:
        options += NETWORK_OPTIONS.format(unit=login_unit()) + (NETWORK_EXT4 if fstype == 'ext4' else '')
    options += f',subvol={subvolume}' if subvolume else ''
    return f'UUID={uuid} {mountpoint} {fstype} {options} 0 2'


def uuid_of(source):
    """The filesystem UUID an fstab source names (LABEL=, PARTUUID=, PARTLABEL=, a /dev
    path), or None when it can't be found (a drive not connected)."""
    try:
        device = source if source.startswith(DEV) else call(['findfs', source])
        return call(['blkid', '-s', 'UUID', '-o', 'value', device]) or None
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return None


def fstab_folder(field):
    """An fstab mount folder as a plain path (\\040 is a space; /srv/x/ is /srv/x)."""
    return os.path.normpath(field.replace('\\040', ' '))


def same_drive(source, uuid, resolve=uuid_of):
    """An fstab source that names this drive, however it is written."""
    plain = source.replace('"', '')
    if plain in (f'UUID={uuid}', BY_UUID + uuid):
        return True
    if plain.startswith(BY_UUID_WORD):
        return False
    return plain.startswith(('LABEL=', 'PARTUUID=', 'PARTLABEL=', DEV)) and resolve(plain) == uuid


def drive_connected(uuid):
    """A drive with this filesystem UUID is connected to this PC."""
    return os.path.exists(BY_UUID + uuid)


def own_line(found):
    """The fields are a line NekoServer wrote (UUID=, the folder, a type, its own options,
    then 0 2), for whatever drive."""
    options = found[3].split(',') if len(found) == 6 else []
    added = ('subvol=', '_netdev', 'x-systemd.requires=', NETWORK_EXT4.lstrip(','))
    base = ','.join(o for o in options if not o.startswith(added))
    return found[0].startswith(BY_UUID_WORD) and found[4:] == ['0', '2'] and base in (MOUNT_OPTIONS, *OLDER_OPTIONS)


def existing_line(lines, uuid, mountpoint, entry, resolve=uuid_of, connected=drive_connected, notes=None):
    """The index of the fstab line already mounting this drive or folder, None when there
    is none. One NekoServer wrote with older options may be brought up to date, and one
    NekoServer wrote for a drive that is not connected any more (the SSD or the HDD
    replaced after it broke) is replaced, said through `notes`; any other line for the
    same drive or folder (however its drive or folder is written) stops setup: two lines
    for one folder would mount whichever comes first."""
    wanted = entry.split()
    folder = fstab_folder(mountpoint)
    matches = [
        (i, s.split())
        for i, s in enumerate(lines)
        if s.strip()
        and not s.lstrip().startswith('#')
        and len(s.split()) >= 2
        and (fstab_folder(s.split()[1]) == folder or same_drive(s.split()[0], uuid, resolve))
    ]
    if not matches:
        return None
    index, found = matches[0]
    if (
        len(matches) == 1
        and own_line(found)
        and fstab_folder(found[1]) == folder
        and found[0] != wanted[0]
        and not connected(found[0][len(BY_UUID_WORD) :])
    ):
        if notes is not None:
            notes.append(
                f'{mountpoint}: the earlier drive ({found[0]}) is not connected. Its line in /etc/fstab '
                f'is replaced by one for the new drive (UUID {uuid}).'
            )
        return index
    # Older options are upgraded; with a subvolume the line must carry the same one. A
    # line of NekoServer's without one mounted the filesystem's default tree: once that
    # tree is known (and saved as the subvolume), the line is pinned to it.
    older = tuple(o + wanted[3][len(MOUNT_OPTIONS) :] for o in OLDER_OPTIONS)
    default = (MOUNT_OPTIONS, *OLDER_OPTIONS) if wanted[3] != MOUNT_OPTIONS else ()

    # One of NekoServer's own lines for this drive, with or without the NAS options (the
    # drive moved to or from a NAS), and the same subvolume or none yet: brought up to date.
    def subvolume(options):
        return next((o for o in options.split(',') if o.startswith('subvol=')), None)

    ours = own_line(found) and subvolume(found[3]) in (subvolume(wanted[3]), None)
    if (
        len(matches) != 1
        or found[:3] != wanted[:3]
        or len(found) < 4
        or not (found[3] in (wanted[3], *older, *default) or ours)
    ):
        theirs = '\n'.join('    ' + lines[i].strip() for i, _ in matches)
        raise RuntimeError(
            f'/etc/fstab already has a line for this drive (UUID {uuid}) or for {mountpoint}, '
            f'which NekoServer did not write:\n{theirs}\nNekoServer opens the drive itself at '
            f'{mountpoint} (with options that let the server start even when the drive is missing). '
            f'Take that line out of /etc/fstab, close the drive if it is open there '
            f'(sudo umount <folder>), and run  sudo bash install.sh  again.'
        )
    return index


def keep_first(path, backup):
    """The fstab as it was before NekoServer, kept whole: written aside, then published
    under its name (never over one), so a power cut can't leave a cut-off copy behind
    that would then be kept for good."""
    temp = safe_path(backup.with_name(backup.name + '.part'))
    temp.unlink(missing_ok=True)
    with temp.open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(path.read_bytes())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temp, backup)
    finally:
        temp.unlink()
    directory = os.open(backup.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def waits_for_first_use(target):
    """Only systemd's automount holds this folder: the shared folder behind it (NFS) is
    mounted the first time something uses it, and is not mounted now."""
    return findmnt('FSTYPE', target) == 'autofs'


def open_shared_folder(target):
    """The first use of a shared folder since the start: systemd mounts it now (with its
    line in /etc/fstab), or says within half a minute that the NAS does not answer."""
    try:
        os.listdir(target)
    except OSError as exc:
        raise RuntimeError(
            f'Your server could not open the shared folder for {target}, so setup stops here. Check that the NAS is '
            f'on and still shares it with this server, then run setup again. The error: {exc.strerror}'
        ) from None


def shared_folder_line(lines, mountpoint, entry, connected=drive_connected, notes=None):
    """The index of the fstab line to replace with `entry`, the line of a shared folder
    (NFS) for `mountpoint`; None when the folder has no line yet. A line NekoServer wrote
    there is brought up to date: its own for a shared folder (another address, other
    options), or its own for a drive that is not connected any more (the HDD given up
    for the NAS). Any other line for the folder stops setup, as for a drive."""
    import nfs_exports

    shared = f'the shared folder {entry.split()[0]}'
    why = (
        f'NekoServer mounts the shared folder itself at {mountpoint} (with options that let the server start even '
        'when the NAS is off). '
    )
    return replaceable_line(lines, mountpoint, nfs_exports.own_line, connected, notes, shared, shared, why)


def line_for(spec, lines, kinds, notes):
    """(the fstab line for one drive to mount, the index of the line of `lines` it takes
    the place of or None): a folder of the disk Linux runs from, a folder a NAS shares,
    or a drive by its UUID. `kinds`: (the UUIDs on a NAS, {identity: address} of the
    shared folders, {mountpoint: folder} of the roles on the system disk)."""
    import nfs_exports

    _, uuid, fstype, mountpoint, subvolume = spec
    network, exports, folders = kinds
    if mountpoint in folders:
        entry = bind_line(folders[mountpoint], mountpoint)
        return entry, bind_line_index(lines, mountpoint, entry, notes=notes)
    if uuid in exports:
        entry = nfs_exports.fstab_line(exports[uuid], mountpoint, fstype)
        return entry, shared_folder_line(lines, mountpoint, entry, notes=notes)
    entry = fstab_line(uuid, fstype, mountpoint, subvolume, network=uuid in network)
    return entry, existing_line(lines, uuid, mountpoint, entry, notes=notes)


def install_fstab(specs, path=FSTAB, log=None, network=frozenset(), exports=None, folders=None):
    """Add (or bring up to date) the lines that mount the SSD and HDD at boot: NekoServer's
    own line with older options, or for a drive that is gone (replaced), is rewritten. A
    line for the same drive or folder that NekoServer didn't write stops setup instead.
    `network`: the UUIDs of the drives on a NAS, mounted once it can be reached;
    `exports`: {identity: address} of the drives that are folders a NAS shares (NFS);
    `folders`: {mountpoint: folder} of the roles kept on the disk Linux runs from."""
    exports = exports or {}
    folders = folders or {}
    path = safe_path(path)
    existing = path.read_text() if path.exists() else ''
    lines = existing.splitlines()
    additions, upgraded, notes = [], False, []
    for spec in specs:
        entry, index = line_for(spec, lines, (network, exports, folders), notes)
        if index is None:
            additions.append(entry)
        elif lines[index].split() != entry.split():
            lines[index] = entry
            upgraded = True
    for note in notes if log else ():
        log(note)
    if not additions and not upgraded:
        return False
    backup = safe_path(path.with_name(path.name + '.nekoserver.bak'))
    # The first backup is the fstab as it was before NekoServer: kept, never replaced.
    if path.exists() and not backup.exists():
        keep_first(path, backup)
    payload = '\n'.join(lines).rstrip('\n') + '\n' + ''.join(a + '\n' for a in additions)
    atomic_write(path, payload, 0o644)
    return True


# Not drives anyone plugs in: snap images and other files attached as disks, swap in
# memory, RAM disks, network block devices, CD drives.
NOT_DRIVES = re.compile(r'(loop|zram|ram|nbd|sr)\d')


def disk_line(inventory):
    """One line naming this PC's drives (for the log), without loop devices, swap in
    memory and anything under 1 GB, which only push the drive question off the screen."""
    found = [
        disk_words(d)
        for d in inventory.get('blockdevices', [])
        if not NOT_DRIVES.match(str(d.get('name', ''))) and (size_bytes(d.get('size')) or 0) >= GIB
    ]
    if not found:
        return 'No drives were found on this server.'
    return filled('Drives on this server: {drives}', drives=listed(found, 'plain'))


def disk_words(disk):
    """One drive in disk_line: its name, size and model, and whether Linux runs from it."""
    shown = technical(
        ' '.join(
            str(part).strip()
            for part in (disk.get('name'), drive_size_words(disk.get('size')), disk.get('model'))
            if part
        )
    )
    return filled('{drive} (the system drive)', drive=shown) if holds_system(disk) else shown


def run(context):
    import new_drives

    inventory = inventory_now()
    context.log(disk_line(inventory))
    if not context.apply:
        resolve_storage_identity(context.config, inventory, apply=False, out_fn=context.log)
        context.log('This run only looked: no drive was changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    for tool in ('findmnt', 'blkid', 'mount', 'systemctl'):
        if not shutil.which(tool):
            raise RuntimeError(
                filled(
                    'The program {tool}, which setup needs to open the drives, is not installed. Install it with your '
                    "Linux's package manager, then run setup again.",
                    tool=technical(tool),
                )
            )
    # Before the drives: what goes on them depends on it (guided_setup.choose_media_apps).
    choose_media_apps(context)
    if prepare_new_drives(context):
        inventory = inventory_now()
    # Every drive question of this step is one page in the setup window (storage_page).
    with storage_page(context, inventory):
        place_drives(context, inventory)
    new_drives.forget_used(context.config)
    choose_backup_times(context)


def prepare_new_drives(context):
    """The new, empty drives confirmed and approved in this run, prepared (new_drives.prepare), and
    each named in the settings as soon as it is ready. Whether there were any."""
    import new_drives

    waiting = drive_table.PREPARE_AHEAD
    prepared = bool(waiting)
    while waiting:
        new = waiting[0]
        new_drives.prepare(new, context.config, context.log)
        context.drives_changed = True
        context.config.setdefault('storage', {}).update(copy.deepcopy(new['records']))
        save_storage(context)
        new_drives.forget()
        waiting.pop(0)  # last: a step tried again finds what is left to do
    return prepared


def chosen_drives(context, inventory):
    """The drives named in the settings or chosen now, checked: what to mount. Nothing is
    mounted or saved yet."""
    config, interactive = context.config, sys.stdin.isatty()
    resolve_storage_identity(config, inventory, apply=True, interactive=interactive, out_fn=context.log)
    remember_subvolumes(config)
    installation_drives_connected(config, asked=lost_drive_asked if interactive else None)
    specs = mount_specs(config)
    checked_before_mount(config, specs)
    return specs


def place_drives(context, inventory):
    """The drives chosen, checked and mounted, then where each app keeps your files and
    the drive of the weekly offline copy."""
    before = copy.deepcopy(context.config)
    try:
        specs = chosen_drives(context, inventory)
    except BaseException:
        # What this step was told so far is not kept (a retry, or a later save, would write it
        # to the settings file): "Nothing was changed." is true.
        context.config.clear()
        context.config.update(before)
        raise
    # Saved for unattended reruns only once the choice passed these checks: a wrong pick
    # is asked again on the next run instead of being kept.
    save_storage(context)
    if context.config != before:
        context.drives_changed = True
    mount_all(context, specs)
    remember_media_apps(context)
    before = drives_in_use(context.config)
    choose_locations(context, inventory=inventory)
    settle_installs(context)
    if drives_in_use(context.config) != before:
        # A drive of its own chosen for an app's files: checked, saved and mounted like the two.
        specs = mount_specs(context.config)
        checked_before_mount(context.config, specs)
        save_storage(context)
        mount_all(context, specs)
    mount_installed(context)
    choose_usb(context)
    existing_media_asked(context)


# ---- an app's settings on another drive -------------------------------------------------
# "install" in the settings places a group's apps on a drive of their own: each app's
# settings folder there (<drive>/nekoserver/appdata/<app>) is mounted at its usual place
# (<apps' drive>/appdata/<app>), so every path stays what it is. The folder underneath is
# made unwritable: with the drive away, the app finds a folder it cannot write to
# instead of starting over empty on the apps' drive.
# A format (how NekoServer knows its own file, in every release): never reworded or
# translated (tests/test_ownership_marks.py pins it).
INSTALL_BEGIN = '# NekoServer: apps installed on another drive (written by setup from my-config.json)'
INSTALL_END = '# NekoServer: end of apps installed on another drive'


def installed_binds(config):
    """[(app, its folder on its drive, its usual place, where that drive is mounted)]."""
    import placement
    from neko_common import drive_folder

    data = mount_path(config['data_mount'])
    binds = []
    for app, drive in sorted(placement.apps_elsewhere(config).items()):
        mounted = Path(drive_folder(config, drive))
        binds.append((app, mounted / 'nekoserver' / 'appdata' / app, data / 'appdata' / app, mounted))
    return binds + backup_binds(config)


def backup_binds(config):
    """The backups moved to an extra drive from the dashboard ("locations":
    {"backups": "d3"}): each of their folders there is mounted at its usual place on the
    media drive, so every backup job keeps its paths."""
    import placement
    from neko_common import drive_folder, extra_drives

    drive = (config.get('locations') or {}).get('backups')
    if drive not in extra_drives(config):
        return []
    mounted, media = Path(drive_folder(config, drive)), mount_path(config['media_mount'])
    return [('backups', mounted / rel, media / rel, mounted) for rel in placement.DATA_FOLDERS[placement.BACKUP]]


def bind_parent(config, target):
    """The drive a bind's usual place is on: the media drive for the backups, else the apps'."""
    media = mount_path(config['media_mount'])
    return media if media in Path(target).parents else mount_path(config['data_mount'])


def installed_line(source, target, drive, data):
    """The fstab line that mounts an app's folder on its drive at its usual place, once
    both drives are there; a drive that is away never stops the PC from starting."""
    if any(c.isspace() for c in f'{source}{target}{drive}{data}'):
        raise RuntimeError(
            filled(
                'An app cannot keep its settings in a folder with a space in its name: {folder}. Setup stops here. '
                'Change the drive folders in my-config.json, then run setup again.',
                folder=technical(source),
            )
        )
    wait = f'x-systemd.requires-mounts-for={drive},x-systemd.requires-mounts-for={data}'
    return f'{source} {target} none bind,nofail,{wait} 0 0'


def with_block(text, begin, end, lines):
    """The fstab text with NekoServer's block between `begin` and `end` holding `lines`
    (no block at all with none); everything outside it is as it was."""
    kept, inside = [], False
    for line in text.splitlines():
        if line.strip() == begin:
            inside = True
        elif line.strip() == end:
            inside = False
        elif not inside:
            kept.append(line)
    if inside:
        raise RuntimeError(
            filled(
                'The end line of NekoServer\'s part of /etc/fstab is missing, so setup cannot tell which lines are its '
                'own and does not change the file. Put this line back after the last line of that part, then run setup '
                'again:  {end}  (the part starts with  {begin} )',
                begin=technical(begin),
                end=technical(end),
            )
        )
    body = '\n'.join(kept).rstrip('\n') + '\n'
    return body + ''.join(line + '\n' for line in ([begin, *lines, end] if lines else []))


def unwritable(folder, run=subprocess.run):
    """The folder under a mount, closed to everyone: nothing is written there while the
    drive is away. Immutable where the filesystem can; else nobody's to open."""
    try:
        done = run(['chattr', '+i', str(folder)], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        done = None
    if done is None or done.returncode:
        os.chown(folder, 0, 0, follow_symlinks=False)
        os.chmod(folder, 0o000)


def on_its_drive(target, drive):
    """The app's usual place is the mount of its folder on that drive."""
    try:
        return os.path.ismount(target) and os.stat(target).st_dev == os.stat(drive).st_dev
    except OSError:
        return False


def block_targets(text, begin, end):
    """The folders the lines of setup's block in /etc/fstab mount."""
    found, inside = [], False
    for line in text.splitlines():
        if line.strip() == begin:
            inside = True
        elif line.strip() == end:
            inside = False
        elif inside and len(line.split()) >= 2:
            found.append(line.split()[1])
    return found


GIVEN_UP_MOUNTED = (
    'An app is installed on another drive ({target} shows it), but my-config.json no longer places it there, so setup '
    'stops here. Setup does not move an app that is set up back to the apps drive: its settings and database would have '
    'to be copied with the app stopped. Put its group back under "install" in my-config.json and run setup again. '
    '{promise}'
)
# How a refusal of the drive step ends: the first while this step has changed nothing, the
# second once it has opened a drive or written /etc/fstab or the settings (step_promise). The
# first is one of the sentences the Drives jobs know by its words (storage_jobs.OLD_STEP_PROMISES):
# never reworded.
NOTHING_CHANGED = 'Nothing was changed.'
FILES_LEFT = 'Your drives are open, and setup moved or deleted no file.'


def step_promise(context):
    """What a refusal in this step may promise, by what the step has done so far."""
    return FILES_LEFT if getattr(context, 'drives_changed', False) is True else NOTHING_CHANGED


def given_up(text, binds, log, run=subprocess.run, promise=NOTHING_CHANGED):
    """The apps the settings placed on another drive at an earlier run and no longer do.
    With the folder still mounted from that drive the app is set up there: setup stops
    and says why. With the drive gone the closed folder underneath is opened again, so
    the app can be set up on the apps' drive; its settings come back from a backup."""
    wanted = {str(target) for _, _source, target, _drive in binds}
    gone = [target for target in block_targets(text, INSTALL_BEGIN, INSTALL_END) if target not in wanted]
    # Every one is looked at before the first folder is opened again: a refusal changes nothing.
    mounted = next((target for target in gone if os.path.ismount(target)), None)
    if mounted:
        raise RuntimeError(filled(GIVEN_UP_MOUNTED, target=technical(mounted), promise=promise))
    for target in gone:
        folder = safe_path(Path(target))
        if folder.is_dir():
            run(['chattr', '-i', str(folder)], capture_output=True, text=True, timeout=30, check=False)
            # Its owner and group only: the media step hands an empty folder of root's to the
            # app's user, as it makes new app folders (0o750).
            os.chmod(folder, 0o750)  # nosec B103  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - owner and group only; nothing for other accounts
            log(
                f'{target}: the drive this app was installed on is no longer in the settings, so setup installs the '
                'app on the apps drive with empty settings. To bring its settings back from a backup, run  '
                'sudo bash install.sh --recover  (RECOVERY.md says how).'
            )


# A drive a group's apps are installed on that is not connected, by the number of apps on it.
LOST_DRIVE = {
    'one': (
        'The drive that {apps} is installed on is not connected (UUID {uuid}), so setup stops here. If it is only '
        'unplugged, connect it and run setup again. If it is lost, run  sudo bash install.sh  in a terminal on the '
        'server: it asks, and sets {apps} up again on the apps drive with empty settings. You can then '
        'bring its settings back from a backup with  sudo bash install.sh --recover  (it restores into a new '
        'folder, never over an app; RECOVERY.md says how to put them in place). Nothing was changed.'
    ),
    'other': (
        'The drive that {apps} are installed on is not connected (UUID {uuid}), so setup stops here. If it is only '
        'unplugged, connect it and run setup again. If it is lost, run  sudo bash install.sh  in a terminal on the '
        'server: it asks, and sets these apps up again on the apps drive with empty settings. You can then '
        'bring their settings back from a backup with  sudo bash install.sh --recover  (it restores into a new '
        'folder, never over an app; RECOVERY.md says how to put them in place). Nothing was changed.'
    ),
}


def installation_drives_connected(config, by_uuid=None, asked=None):
    """Every drive a group's apps are installed on is connected. A drive that is not:
    `asked` (someone at the keyboard) says whether it is lost, and a lost one is given up
    (its groups are set up again on the apps drive, their settings brought back from a
    backup by the recovery menu). Otherwise setup stops and says what to do. Every drive is
    asked about before the first is given up, so a stop changes nothing in the settings."""
    import placement
    from neko_common import APPS

    lost = []
    for drive in sorted(set(placement.apps_elsewhere(config).values())):
        uuid = str(extra_drives(config)[drive].get('uuid', ''))
        if Path((by_uuid or BY_UUID) + uuid).exists():
            continue
        names = [APPS[app][0] for app, on in sorted(placement.apps_elsewhere(config).items()) if on == drive]
        apps = listed(names)
        if asked is None or not asked(apps, uuid):
            raise RuntimeError(counted(len(names), LOST_DRIVE, apps=apps, uuid=technical(uuid)))
        lost.append(drive)
    for drive in lost:
        give_up_drive(config, drive)


def give_up_drive(config, drive):
    """A lost drive taken out of the settings: the groups installed on it go back to the
    apps drive, and the drive is no longer one of the server's, unless files of
    an app are kept there too (then the step that mounts it says it is missing)."""
    install = config.get('install') if isinstance(config.get('install'), dict) else {}
    for row in [row for row, on in install.items() if on == drive]:
        install.pop(row)
    places = config.get('locations') if isinstance(config.get('locations'), dict) else {}
    if drive not in places.values():
        config.get('storage', {}).pop(drive, None)


# Said on the storage page for a drive of a group's own that is not connected: what to do
# on the page itself, never "edit the settings file".
LOST_GROUP_DRIVE = (
    'The drive for {what} (UUID {uuid}) is not connected. If it is only unplugged, stop here (Ctrl+C), connect '
    'it and run setup again. If it was lost, choose the drive that replaces it below. The apps that were on it start '
    'there with empty settings. You can bring their settings back from a backup afterwards: run  sudo bash install.sh '
    '--recover  and choose "App settings, from a nightly backup". Nothing is formatted.'
)


def lost_placed_drives(config, by_uuid=None):
    """The drives beyond the SSD and the HDD that something is placed on (a group's files
    or apps) and that are not connected: {name: (what it holds, in words; the apps on it)}.
    A shared folder on a NAS is never "lost" here (its NAS may only be off)."""
    import install_state
    import placement

    found = {}
    for name, words in install_state.missing_group_drives(config, by_uuid or BY_UUID).items():
        uuid = str(extra_drives(config)[name].get('uuid', ''))
        apps = [app for row in sorted(rows_on(config, name)) for app in placement.apps_of(row)]
        found[name] = (words, uuid, list(dict.fromkeys(apps)))
    return found


def rows_on(config, name):
    """The rows of the placement table (photos, movies, music, cloud) whose files or apps
    the settings put on drive `name`."""
    found = set()
    for section in ('locations', 'install'):
        saved = config.get(section) if isinstance(config.get(section), dict) else {}
        found |= {row for row, drive in saved.items() if drive == name}
    return found


def give_up_placed(config, name):
    """A lost drive taken out of the settings everywhere it is named: "storage",
    "locations", "install" and the placement table, so the storage page asks where its
    groups go now and nothing is left naming it."""
    import existing_page

    config.get('storage', {}).pop(name, None)
    for section in ('locations', 'install'):
        saved = config.get(section) if isinstance(config.get(section), dict) else {}
        for row in [row for row, drive in saved.items() if drive == name]:
            saved.pop(row)
    if isinstance(config.get('placement'), dict):
        # A folder the Media folders page made on it goes with it.
        for entry in config['placement'].values():
            if isinstance(entry, dict) and isinstance(entry.get('extra'), list):
                entry['extra'] = [e for e in entry['extra'] if not (isinstance(e, dict) and e.get('made') == name)]
        # Worked out again from the drives left, the person's own folders carried over.
        existing_page.keep_table(config)


def lost_ahead(draft, chosen, log, by_uuid=None):
    """On the storage page: each lost drive of a group's own is said, and given up on the
    copy of the settings, so the page asks for the drive that replaces it among the drive
    list. Kept in `chosen` for the settings once the person approves (keep_ahead)."""
    for name, (words, uuid, apps) in lost_placed_drives(draft, by_uuid).items():
        log(filled(LOST_GROUP_DRIVE, what=words, uuid=technical(uuid)))
        give_up_placed(draft, name)
        chosen.setdefault('lost', {})[name] = {'what': words, 'apps': apps}


def settings_start_empty(lost, run=subprocess.run):
    """After the approval: the apps of each lost drive's groups start again on the drive
    that replaces it with empty settings. Their containers are removed now (never their
    data), so the media step makes them again on the new drive instead of leaving them
    running on the lost drive's empty folder; the finishing page says so (drive_table.STARTED_EMPTY)."""
    import drive_table
    from neko_common import EXTRA_MOUNTS

    for name, said in lost.items():
        for app in said['apps']:
            ids = containers_of(app, run)
            if ids:
                run(['docker', 'rm', '-f', *ids], capture_output=True, text=True, timeout=120, check=False)
        drive_table.STARTED_EMPTY[name] = said
        # The lost drive's mount folder keeps its name (never given to a new drive), with
        # the empty folders Docker made in it while the drive was away taken out.
        if (EXTRA_MOUNTS / name).is_dir():
            clear_leftovers(EXTRA_MOUNTS / name)


def containers_of(app, run=subprocess.run):
    """The ids of the containers of one app (its Compose project neko-<app>)."""
    try:
        found = run(
            ['docker', 'ps', '-aq', '--filter', f'label=com.docker.compose.project=neko-{app}'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return found.stdout.split() if found.returncode == 0 else []


def lost_drive_asked(apps, uuid):
    """The person's answer: True when the drive is lost and its apps are set up again."""
    import questions

    return questions.yes_no('install_drive_lost', apps=apps, uuid=uuid) is True


def kept_words(app, source, target, drive):
    if app == 'backups':
        return f'Backups: {target} is kept on the drive at {drive} ({source}).'
    return f'{app_named(app)}: its settings are kept on the drive at {drive} ({source}).'


def never_over_files(binds, promise=NOTHING_CHANGED):
    """Setup stops, before anything is changed, when a usual place still holds the files
    the settings put on another drive: moving them is a job of its own."""
    for app, _source, target, drive in binds:
        if app == 'backups' and not on_its_drive(target, drive) and has_files(target):
            raise RuntimeError(
                f'Your backups are still in {target}, but my-config.json puts them on {drive}, so setup stops here. '
                'Setup does not move files. Take "backups" out of "locations" in my-config.json and run setup again, then '
                f'move them on the dashboard\'s Drives page. {promise}'
            )
        if not on_its_drive(target, drive) and has_files(target):
            raise RuntimeError(
                f'{app_named(app)} already keeps its settings on the apps drive ({target}), but my-config.json places '
                'it on another drive, so setup stops here. Setup does not move an app that is set up. Take its group out '
                f'of "install" in my-config.json and run setup again. {promise}'
            )


def mount_installed(context, fstab=FSTAB):
    """Every app installed on another drive has its folder there mounted at its usual
    place, now and at every start. An app whose settings are on the apps' drive already
    is never moved: setup stops and says so before anything is changed."""
    config = context.config
    binds = installed_binds(config)
    promise = step_promise(context)
    never_over_files(binds, promise)
    lines = [installed_line(source, target, drive, bind_parent(config, target)) for _, source, target, drive in binds]
    fstab = safe_path(fstab)
    text = fstab.read_text() if fstab.exists() else ''
    given_up(text, binds, context.log, promise=promise)
    wanted = with_block(text, INSTALL_BEGIN, INSTALL_END, lines)
    if wanted != text and (lines or INSTALL_BEGIN in text):
        atomic_write(fstab, wanted, 0o644)
        call(['systemctl', 'daemon-reload'])
    for app, source, target, drive in binds:
        if on_its_drive(target, drive):
            continue
        safe_path(source).mkdir(parents=True, exist_ok=True)
        safe_path(target).mkdir(parents=True, exist_ok=True)
        unwritable(target)
        call(['mount', str(target)])
        if not on_its_drive(target, drive):
            raise RuntimeError(
                filled(
                    'Setup opened the folder of {app} on its own drive, but {target} does not show it, so setup stops '
                    'here: {app} would start with empty settings. Restart the server, then run setup again.',
                    app=app_named(app),
                    target=technical(target),
                )
            )
        context.log(kept_words(app, source, target, drive))


def existing_media_asked(context):
    """Films and shows the person already has (existing_page.py): asked once, with
    someone at the keyboard; the answer is saved with the drives."""
    import existing_page

    if not sys.stdin.isatty():
        if existing_page.keep_table(context.config) and hasattr(context, 'persist_config'):
            context.persist_config()
        return
    if existing_page.ask(context, output=context.log) and hasattr(context, 'persist_config'):
        context.persist_config()


# ---- chosen before the approval ---------------------------------------------------------
# Setup's storage page comes before the review and the one approval (wizard.py), when
# nothing of NekoServer is mounted yet. The choices are made on a copy of the settings.
# The drives of the roles, the offline drive and the folders of films already there go
# into the settings file once the person approves. Where each app keeps its files is kept
# for this run only (drive_table.PLACES_AHEAD): only the mounted drives show whether such
# files are there already, and those stay where they are (choose_locations).
AHEAD_SECTIONS = ('storage', 'photos', 'placement', 'app_backup', 'host_backup')
# Top-level answers asked before the approval too: the backups page's times and its counts.
AHEAD_KEYS = ('backup_times', 'backup_counts_reviewed')


def choose_ahead(config, log):
    """The storage page, asked before anything is installed. Returns {'settings': what
    it changes in the settings file (section_changes), 'places': where each app's files
    go, 'lines': the choices in words, for the review}; all empty when nothing is left to
    ask or nobody is at the keyboard. Nothing is mounted, written or saved here."""
    chosen = {'settings': {}, 'places': {}, 'lines': []}
    drive_table.PREPARE_ASKED.clear()
    if not sys.stdin.isatty():
        return chosen
    draft = copy.deepcopy(config)
    import install_state

    # A saved drive that is not connected (replaced) is asked for here too.
    if page_fields(config) or install_state.missing_drives(config, BY_UUID) or lost_placed_drives(config):
        drives_ahead(draft, chosen, log)
    else:
        # The drives are known (a run after the first, an update): the films question is
        # still asked before the approval, never after.
        existing_ahead(draft, log)
    # The backups page and the accounts page: asked before the approval too. After it,
    # only what needs the running server asks.
    others_ahead(draft, log)
    chosen['settings'] = section_changes(config, draft)
    roles_asked(draft)
    return chosen


def roles_asked(draft):
    """The drives of the two roles as the storage page leaves them, kept for the review
    (explanations.drives_changed)."""
    import drive_table

    storage = draft.get('storage') or {}
    chosen = {key: (storage.get(key) or {}).get('uuid') for key in ('data_ssd', 'media_hdd')}
    drive_table.ROLES_ASKED.clear()
    drive_table.ROLES_ASKED.update({key: uuid for key, uuid in chosen.items() if uuid})


def existing_ahead(draft, log):
    """The films, shows and music already there (existing_page), on the copy of the
    settings, when the storage page has nothing else to ask."""
    import existing_page

    context = types.SimpleNamespace(config=draft, log=log, apply=True, config_path=None)
    existing_page.ask(context, output=log)
    # The offline drive left out at an earlier run is offered again: "run setup again" is
    # the way to add one later; "none for now" again keeps it out.
    photos = draft.get('photos') if isinstance(draft.get('photos'), dict) else {}
    if photos.get(OFFLINE_WANTED) is False and not photos.get('external_backup_uuid'):
        photos.pop(OFFLINE_WANTED)
        choose_usb(context)


def others_ahead(draft, log):
    """The backups page (times and counts) and the accounts page, on the copy of the
    settings. The answers to optional questions are kept on the app drive: one that is not
    mounted yet gets them in a folder of its own, left behind once the run ends."""
    import tempfile

    import account_store
    import drive_table
    import guided_setup

    mounted = findmnt('SOURCE', str(mount_path(draft['data_mount']))) is not None
    with tempfile.TemporaryDirectory(prefix='neko-ahead-') as scratch:
        times = copy.deepcopy(draft)
        if not mounted:
            times['data_mount'] = scratch
        context = types.SimpleNamespace(config=times, log=log, apply=True, config_path=None, plan=None, previous=None)
        guided_setup.choose_backup_times(context)
        if hasattr(context, 'ask_optional_again'):
            guided_setup.OPTIONAL_AGAIN['again'] = context.ask_optional_again
        for key in AHEAD_KEYS:
            if key in times:
                draft[key] = times[key]
        for section in ('app_backup', 'host_backup'):
            if section in times:
                draft[section] = times[section]
    drive_table.TIMES_AHEAD.clear()
    drive_table.TIMES_AHEAD.update(asked=True)
    account_store.ask_ahead(draft, output=log)


def drives_ahead(draft, chosen, log):
    """The storage page on the copy of the settings: the drives, where each app keeps its
    files and is installed, the offline drive, and films already there."""
    import drive_table
    import existing_page

    import new_drives
    import setup_progress
    from modules import capacity

    context = types.SimpleNamespace(config=draft, log=log, apply=True, config_path=None)
    inventory = drives_to_choose(draft, log)
    lost_ahead(draft, chosen, log)
    # The page can be made again from the drives as they are now (r in the terminal, Look
    # again in the window), so a drive formatted or plugged in while the page is open is
    # seen without running all of setup again. What it had asked so far is dropped.
    start, asked_before = copy.deepcopy(draft), copy.deepcopy(chosen)
    if page_fields(draft) and sys.stdin.isatty():
        drive_table.say_look_again(log)
    while True:
        try:
            with storage_page(context, inventory, again=True):
                resolve_storage_identity(draft, inventory, apply=True, interactive=True, out_fn=log)
                chosen['places'] = wished_places(context, inventory)
                installs = wished_installs(context, inventory)
                if installs:
                    chosen['installs'] = installs
                # A drive just chosen for files or installs is not the offline copy too.
                drive_table.TAKEN_AHEAD[:] = taken_rows(chosen['places'], installs)
                try:
                    choose_usb(context, inventory)
                finally:
                    drive_table.TAKEN_AHEAD.clear()
                existing_page.ask(context, output=log)
                setup_progress.page_looked_at_again()  # the window's button, pressed at a question of no field
            # A new drive is prepared only once it is confirmed by name; "Choose another drive"
            # shows the drives again, as "Stop, I will change the drive" below does.
            if not new_drives.confirmed(draft, inventory, log):
                raise setup_progress.LookAgain
            # Less room than recommended on a drive just chosen: asked now, not after the
            # approval; "Stop, I will change the drive" shows the drives again.
            if not capacity.ask_ahead(draft, output=log):
                raise setup_progress.LookAgain
            break
        except setup_progress.LookAgain:
            # With nobody there every question is left at once, and the same page would
            # give the same "Stop, I will change the drive" for ever: setup stops.
            if setup_progress.unanswered:
                raise EOFError from None
            draft.clear()
            draft.update(copy.deepcopy(start))
            chosen.clear()
            chosen.update(copy.deepcopy(asked_before))
            drive_table.forget_shown()
            log('\nLooking at the drives again...')
            settled()
            inventory = drives_to_choose(draft, log)
    chosen['lines'] = ahead_lines(draft, inventory, chosen['places'], chosen.get('installs') or {})


def drives_to_choose(draft, log):
    """The drives connected now, for the storage page before the approval. While a role still needs
    a drive, each bare one is looked at closely, and one proven empty can be chosen too."""
    import install_state
    import new_drives

    inventory = inventory_now()
    log(disk_line(inventory))
    needed = {key for key, _short in DRIVES} & set(page_fields(draft))
    if needed or install_state.missing_drives(draft, BY_UUID):
        return new_drives.looked_at(inventory, draft, log)
    return inventory


def settled(run=subprocess.run):
    """Wait until Linux has taken in what just changed on the drives (udev's queue is
    empty), at most ten seconds: the drive list is read from what udev knows, and a drive
    formatted a moment ago is still "without a filesystem" there until it has caught up."""
    try:
        run(['udevadm', 'settle', '--timeout=10'], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def uuid_chosen(added, name, key):
    """The UUID of the drive chosen for `name` in a settings section's additions (`key`:
    the one setting it is kept under, None for a record with its own "uuid"), or None."""
    record = added.get(name) if key is None else {'uuid': added.get(key)}
    uuid = record.get('uuid') if isinstance(record, dict) else None
    return (uuid.strip() or None) if isinstance(uuid, str) else None


def places_chosen(places):
    """Where each app keeps its files: "ssd", "media", or {"uuid": …} of a drive of their own."""
    return {
        what: place if isinstance(place, str) else {'uuid': place.get('uuid')}
        for what, place in places.items()
        if isinstance(place, str) or (isinstance(place, dict) and place.get('uuid'))
    }


def chosen_before(chosen):
    """The drives of a storage page gone back from (Back on the review), kept for the page
    asked again (drive_table.BEFORE_BACK); `chosen`: what choose_ahead returned, None to
    forget them (setup starts, or stops)."""
    import drive_table

    drive_table.BEFORE_BACK.clear()
    settings = (chosen or {}).get('settings') or {}
    for section, key, names in (
        ('storage', None, ('data_ssd', 'media_hdd')),
        ('photos', 'external_backup_uuid', ('usb',)),
    ):
        change = settings.get(section)
        added = change[0] if isinstance(change, tuple) and isinstance(change[0], dict) else {}
        for name in names:
            uuid = uuid_chosen(added, name, key)
            if uuid:
                drive_table.BEFORE_BACK[name] = uuid
    places = places_chosen((chosen or {}).get('places') or {})
    if places:
        drive_table.BEFORE_BACK['places'] = places


def taken_rows(places, installs):
    """The UUIDs of the drives the storage page chose for files or installs (rows of the
    drive list; 'ssd' and 'media' are not rows)."""
    rows = [*places.values(), *(installs or {}).values()]
    return [row['uuid'] for row in rows if isinstance(row, dict) and row.get('uuid')]


def keys_changed(old, new):
    """(the keys `new` sets or changes, the keys it no longer has) of one section; each a
    dictionary, anything else counting as empty."""
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    return {key: value for key, value in new.items() if old.get(key) != value}, [key for key in old if key not in new]


def section_changes(before, after):
    """What the storage page changed, section by section: {section: (the keys it set,
    the keys it took out)}, and the top-level answers of the films question as they are."""
    import existing_page

    found = {section: keys_changed(before.get(section), after.get(section)) for section in AHEAD_SECTIONS}
    changes = {section: change for section, change in found.items() if change[0] or change[1]}
    # The films question's two answers of their own (that it was asked, the folders to
    # copy), and the backups page's.
    for key in (existing_page.ASKED, existing_page.ANSWERED, existing_page.COPIES, *AHEAD_KEYS):
        if after.get(key) and after.get(key) != before.get(key):
            changes[key] = after[key]
    return changes


def keep_ahead(config, chosen):
    """The storage page's choices put into the settings as they are now (the first page's
    switches were saved meanwhile), and the places kept for the storage step of this run."""
    import drive_table
    import new_drives

    for section, change in chosen['settings'].items():
        if not isinstance(change, tuple):
            config[section] = change
            continue
        added, gone = change
        kept = config.setdefault(section, {})
        kept.update(added)
        for key in gone:
            kept.pop(key, None)
    # A lost drive of a group's own, given up on the page: out of the settings everywhere,
    # and its groups' apps made again on the drive that replaces it.
    for name in chosen.get('lost') or {}:
        give_up_placed(config, name)
    settings_start_empty(chosen.get('lost') or {})
    drive_table.PLACES_AHEAD.clear()
    drive_table.PLACES_AHEAD.update(chosen['places'])
    drive_table.INSTALL_AHEAD.clear()
    drive_table.INSTALL_AHEAD.update(chosen.get('installs') or {})
    drive_table.ROLES_AHEAD.clear()
    if 'storage' in chosen['settings']:
        # The page chose (or changed) the drives in this run: the storage step says so.
        drive_table.ROLES_AHEAD.update(
            {key: (config.get('storage', {}).get(key) or {}).get('uuid') for key in ('data_ssd', 'media_hdd')}
        )
    new_drives.approved(config)


def wished_places(context, inventory):
    """Where each app is to keep your files, asked before the drives are mounted:
    {'photos': 'ssd' | 'media' | a row of the drive list}. Files found on a drive that is
    open already are not asked about: they stay where they are."""
    import drive_table
    import setup_progress

    config = context.config
    asked = page_fields(config)
    table = drive_table.rows(inventory, config, discover_filesystems(inventory))
    room = room_ahead(config, table)
    on_nas = bool(config.get('storage', {}).get('media_hdd', {}).get('network'))
    others = data_drives(config, inventory)
    # The window's page offers every drive as "a separate drive" (the roles are chosen
    # on the same page); the ones that became the app SSD or the backups' drive are those.
    taken = {
        str(row['number']): WINDOW_ROLES[role]
        for row in table
        if (role := drive_table.role_of(row, config)) in WINDOW_ROLES
    }
    places = {}
    for what, threshold in WHERE:
        if what not in asked:
            continue
        if kept_location(config, what):
            setup_progress.page_answer(what)  # not a choice: said once the drives are mounted
            continue
        best = recommended(room['ssd'], threshold)
        places[what] = asked_location(context, what, best, room, on_nas, others=others, taken=taken)
    return places


# What a group's apps are called when the page asks where they are installed.
INSTALLED_NAMES = {
    'photos': 'Immich',
    'movies': 'Jellyfin and the apps with it',
    'music': 'Navidrome',
    'cloud': 'Nextcloud',
}
INSTALL_HERE = 'Recommended: the apps drive'


def install_drives(config, inventory):
    """The drives a group's apps may be installed on besides the apps' own: connected to
    this PC itself (never a NAS), with a filesystem Linux apps can use, and with
    no role of their own."""
    import drive_table

    return [row for row in data_drives(config, inventory) if not drive_table.drive_verdict(row, 'data_ssd', config)]


def asked_install(context, what, others):
    """The drive a group's apps keep their settings and databases on, asked: the apps'
    drive (Enter, and the answer when nothing else is said) or one of `others`, returned
    as its row of the drive list. None for the apps' drive."""
    import drive_table

    name = INSTALLED_NAMES[what]
    context.log(f'Where should {name} be installed (the settings and the database)?')
    context.log('  1) the apps drive  (recommended)')
    for n, row in enumerate(others, 2):
        context.log(f'  {n}) a drive of its own: {drive_table.brief(row)}')
    for _ in range(3):
        answer = drive_table.field('install_' + what, input, 'Number (Enter for the recommended one): ')
        if answer in ('', '1'):
            return None
        if window_row(answer) is not None:
            # The window names the row of the list.
            named = next((row for row in others if str(row['number']) == window_row(answer)), None)
            if named is not None:
                return named
        elif answer.isdecimal() and 2 <= int(answer) < 2 + len(others):
            return others[int(answer) - 2]
        context.log(f'Type a number from 1 to {1 + len(others)}, or press Enter.')
    return None


def wished_installs(context, inventory):
    """Where each group's apps are to be installed, asked before the drives are mounted:
    {'photos': a row of the drive list} for the groups given a drive of their own.
    Nothing is asked on a PC with no drive that could be one."""
    config = context.config
    others = install_drives(config, inventory)
    if not others:
        return {}
    installs = {}
    for what in installs_asked(config):
        row = asked_install(context, what, others)
        if row is not None:
            installs[what] = row
    return installs


# An installation drive for one group's apps is not offered: it is not yet reliable when
# the group's drive is away. The storage page offers one installation drive for all the
# apps together. A server whose settings name one ("install") keeps working with it; the
# code stays, only the offer is off.
OFFER_GROUP_INSTALLS = False


def installs_asked(config):
    """The groups whose installation drive the page asks for: the ones it asks a place
    for (their app is new to this server), unless their settings name a drive already.
    None while OFFER_GROUP_INSTALLS is off."""
    if not OFFER_GROUP_INSTALLS:
        return []
    asked = page_fields(config)
    named = config.get('install') if isinstance(config.get('install'), dict) else {}
    return [what for what, _threshold in WHERE if what in asked and what not in named]


def settle_installs(context):
    """The installation drives chosen on the storage page, now that the apps' drive is
    mounted. A group with settings on the apps' drive already stays there, and that is
    said: an app that is set up is never moved. Any other is written to "install" in the
    settings, its drive listed under "storage"; the caller mounts it."""
    import drive_table
    import placement

    config = context.config
    data = mount_path(config['data_mount'])
    for what, row in drive_table.INSTALL_AHEAD.items():
        name = INSTALLED_NAMES[what]
        if any(has_files(data / 'appdata' / app) for app in placement.apps_of(what)):
            context.log(f'{name}: kept on the apps drive, where its settings already are.')
            continue
        config.setdefault('install', {})[what] = placed_on(config, row)
        context.log(f'{name}: installed on {drive_table.brief(row)}, a drive of its own.')
    drive_table.INSTALL_AHEAD.clear()


def room_ahead(config, table):
    """The room, in GB, on the drive of each role, whether it is open yet or not."""
    room = {}
    for name, key, mount_key in (('ssd', 'data_ssd', 'data_mount'), ('media', 'media_hdd', 'media_mount')):
        record = config.get('storage', {}).get(key) or {}
        if findmnt('SOURCE', str(mount_path(config[mount_key]))) is not None:
            room[name] = free_gb(config[mount_key])
        elif system_folder(record, key) and not on_one_drive(system_folder(record, key)):
            room[name] = system_free_gb()
        else:
            room[name] = free_on(
                next((row for row in table if row['uuid'] and row['uuid'] == record.get('uuid')), None)
            )
    return room


def free_on(row):
    """The room on a drive of the list that is not open, from its size and how full it is."""
    if row is None:
        return 0
    if row['new']:
        from modules import capacity

        return int((size_bytes(row['size']) or 0) * capacity.NEW_DRIVE_FREE) // 10**9
    return int((size_bytes(row['size']) or 0) * (100 - (row['full'] or 0)) / 100) // 10**9


PLACE_SAID = {'ssd': 'on the apps drive', 'media': 'on the media drive'}
ONE_PLACE_SAID = 'on the one drive of this server, with the apps and the backups'


def place_line(config, what, place):
    """Where one kind of files is kept, as the review says it."""
    import drive_table

    one = isinstance(place, str) and one_place(config)
    if one:
        # "The SSD" and "the media drive" are one drive here, so the review names it once,
        # as the drive with the apps. Their backup is on it too, whichever folder they are in.
        said = ONE_PLACE_SAID
    elif isinstance(place, str):
        said = PLACE_SAID[place]
    else:
        said = filled('on {drive}, a separate drive', drive=drive_table.brief(place))
    if (place == 'media' or one) and what in backed_up_beside(config):
        said = filled('{where}. {note}', where=said, note=SAME_DRIVE_AS_BACKUP)
    return filled('{files}: {where}', files=files_named(config, what).heading, where=said)


# What happens to a folder of the person's own, as the review says it, for each kind of files.
NEW_FILES_THERE = {
    'movies': 'New films are saved in {path}',
    'tv': 'New shows are saved in {path}',
    'music': 'New music is saved in {path}',
}
USED_THERE = {
    'movies': 'Your films in {path}: used where they are',
    'tv': 'Your shows in {path}: used where they are',
    'music': 'Your music in {path}: used where it is',
}
USED_AND_NEW_THERE = {
    'movies': 'Your films in {path}: used where they are, and new ones are saved there',
    'tv': 'Your shows in {path}: used where they are, and new ones are saved there',
    'music': 'Your music in {path}: used where it is, and new music is saved there',
}
COPIED_FROM_THERE = {
    'movies': 'Your films in {path}: copied into the NekoServer library. Your folder stays as it is',
    'tv': 'Your shows in {path}: copied into the NekoServer library. Your folder stays as it is',
    'music': 'Your music in {path}: copied into the NekoServer library. Your folder stays as it is',
}


def own_folder_lines(config):
    """What happens to each folder of the person's own, as the review says it."""
    import existing_media
    import existing_page

    lines = []
    for entry in existing_media.extras(config):
        if entry['use'] == existing_media.NEW:
            words = NEW_FILES_THERE
        else:
            words = USED_AND_NEW_THERE if entry['new_files'] else USED_THERE
        lines.append(filled(words[entry['holds']], path=technical(entry['path'])))
    for wanted in config.get(existing_page.COPIES) or []:
        lines.append(filled(COPIED_FROM_THERE[wanted['holds']], path=technical(wanted['path'])))
    return lines


def offline_line(config, named):
    """The offline backup's drive, that there is none by choice, or that none could be
    chosen (no drive connected can be one, so nothing was asked)."""
    photos = config.get('photos', {})
    if photos.get('external_backup_uuid'):
        return ['USB backup drive: ' + named(photos['external_backup_uuid'])]
    if photos.get(OFFLINE_WANTED) is False:
        return ['USB backup drive: none for now']
    return [OFFLINE_NONE_YET]


# The review's line when no connected drive could be the offline backup (as the weekly
# copy's step then says, photo_backup.NO_DRIVE_YET).
OFFLINE_NONE_YET = (
    'USB backup drive: not set up, because no drive connected now can be one. To add one, connect a drive you can unplug '
    'and run  sudo bash install.sh  again'
)


def ahead_lines(config, inventory, places, installs=None):
    """The storage page's choices in words, for the review before the approval."""
    import drive_table

    table = drive_table.rows(inventory, config, discover_filesystems(inventory))
    by_uuid = {row['uuid']: row for row in table if row['uuid']}

    def named(uuid):
        row = by_uuid.get(uuid)
        if row is None:
            return 'the drive chosen before'
        return filled('{drive}. New: NekoServer prepares it' if row['new'] else '{drive}', drive=drive_table.brief(row))

    lines = []
    for key in ('data_ssd', 'media_hdd'):
        record = config.get('storage', {}).get(key) or {}
        folder = system_folder(record, key)
        where = 'the system drive' if folder and not on_one_drive(folder) else named(record.get('uuid'))
        lines.append(f'{PAGE_ROLES[key]}: {where}')
    lines += [place_line(config, what, places[what]) for what, _threshold in WHERE if what in places]
    for what, row in (installs or {}).items():
        lines.append(f'{INSTALLED_NAMES[what]}: installed on {drive_table.brief(row)}, a drive of its own')
    return lines + offline_line(config, named) + own_folder_lines(config)


def checked_before_mount(config, specs):
    """Every drive to mount is the one the settings name, and nothing else is in its place.
    The drives first, all of them: place_checked may already tidy empty folders away."""
    exports = shared_folders(config)
    folders = system_folders(config)
    for _, uuid, fstype, target, _ in specs:
        if target in folders and not on_one_drive(folders[target]):
            validate_system_folder(uuid, fstype)
        elif uuid not in exports:
            validate_device(uuid, fstype)  # raises if the drive identity is wrong
    for _, uuid, fstype, target, _ in specs:
        if waits_for_first_use(target):
            continue  # a shared folder not opened since the start: mount_all opens and checks it
        place_checked(target, uuid, fstype, target in folders)


def place_checked(target, uuid, fstype, a_folder):
    """What is at a drive's mount folder now is that drive (`a_folder`: a role kept in a
    folder of the disk Linux runs from), or nothing but empty folders left by Docker."""
    current = findmnt('SOURCE', target)
    if current is not None:
        mounted = current.split('[')[0]
        if mounted_filesystem(target) != (uuid, fstype):
            raise RuntimeError(
                filled(
                    'Another drive ({drive}) is already open at {folder}, not the one your settings name, so setup stops '
                    'here. Close it with  sudo umount {folder} , then run setup again.',
                    drive=technical(mounted),
                    folder=technical(target),
                )
            )
        if not a_folder:
            only_a_folder(target, fstype, mounted_subvolume(target))
    elif Path(target).exists() and not clear_leftovers(Path(target)):
        raise RuntimeError(
            f'There are files in the folder {target}, on the system drive. A drive opened there would hide them, so '
            'setup stops here and removes none of them. Move them to another folder, then run setup again.'
        )


def clear_leftovers(folder):
    """The folder a drive is mounted at, with nothing mounted there: the empty folders
    left in it are removed (Docker makes them while the drive is away).
    Nothing else is touched: no file, no link, nothing on another filesystem. True when
    the folder is empty now."""
    if os.path.ismount(folder) or folder.is_symlink():
        return False
    device = folder.lstat().st_dev
    for root, _dirs, files in os.walk(folder, topdown=False, followlinks=False):
        here = Path(root)
        if here == folder or files or here.lstat().st_dev != device or os.path.ismount(here):
            continue
        try:
            here.rmdir()  # an empty folder only: rmdir refuses anything else
        except OSError:
            continue
    return not any(folder.iterdir())


# false under "photos": no removable drive for the weekly offline copy, by choice (the storage page).
OFFLINE_WANTED = 'external_backup_wanted'
PAGE_TITLE = 'Where should NekoServer store your apps and files?'
PAGE_HINT = filled(
    'Choose a drive for each line. The files on it stay, and NekoServer adds folders of its own once you approve the '
    'installation. {promise} A drive that cannot be used for a line says why.',
    promise=drive_table.ONLY_NEW_DRIVES,
)
# How the page names the drive roles and the places (the terminal's own words are drive_table's).
PAGE_ROLES = {
    'data_ssd': 'Apps drive',
    'media_hdd': 'Media drive',
    'usb': 'USB backup drive (optional)',
}
# Each role as a sentence names it, where the window says a drive is taken ("already the apps
# drive"; setup.js takenDrives). The words the window made from the title before 2.0.0-rc.17.
PAGE_ROLES_IN_SENTENCE = {
    'data_ssd': THE_APPS_DRIVE,
    'media_hdd': THE_MEDIA_DRIVE,
    'usb': 'the USB backup drive (optional)',
}
PAGE_PLACES = {
    'ssd': 'Apps drive',
    'media': 'Media drive',
}
PAGE_PLACES_RECOMMENDED = {
    'ssd': 'Recommended: apps drive',
    'media': 'Recommended: media drive',
}
# What the Backups line holds, as the page says it: your files are there too unless their
# own line names another drive.
MEDIA_DRIVE_SAID = (
    'The media drive holds the backups NekoServer makes (all but the weekly USB copy), and those of your films and shows, '
    'photos, music and Nextcloud files whose line below says "Media drive".'
)
SAME_DRIVE_AS_BACKUP = (
    'The backup is then on the same drive: it protects against a mistake, not against losing that drive. For a copy '
    'on another drive, choose a USB backup drive too'
)
SMB_SAID = (
    "To use a drive on a NAS (a storage device on your home network), choose that on setup's first page. NekoServer "
    'uses it as a disk of its own (iSCSI) or as a shared folder (NFS). Folders shared the Windows way (SMB) cannot be '
    'used here yet.'
)


def page_ssd_room(config, row):
    """The room, in GB, on the drive of NekoServer and your apps as the page opens: the
    drive that has the role, or the one recommended for it (`row`); 0 when there is none."""
    if findmnt('SOURCE', str(mount_path(config['data_mount']))) is not None:
        return free_gb(config['data_mount'])
    return free_on(row)


def place_options(best, others):
    """The places a kind of files may be kept, as the page lists them: the recommended
    one first and said so, then the other of the two, then the drives of their own."""
    other = 'ssd' if best == 'media' else 'media'
    return [[best, PAGE_PLACES_RECOMMENDED[best]], [other, PAGE_PLACES[other]], *others]


@contextlib.contextmanager
def storage_page(context, inventory, again=False):
    """While this is active, the drive questions of this step are one page in the setup
    window: a line for each role with the drives to choose from (each with why it cannot
    be that one, when it cannot), a line for where each app keeps your files, and the
    removable drive of the offline copy. The window sends them together; the terminal is
    asked line by line. Nothing is shown when nothing is left to ask, or with nobody there."""
    asked = page_fields(context.config) if sys.stdin.isatty() else {}
    if not asked:
        yield
        return
    import drive_table
    import setup_progress

    config = context.config
    table = drive_table.rows(inventory, config, discover_filesystems(inventory))
    best = drive_table.recommended(table, config)
    before = drive_table.chosen_before_back(table, config)
    roles = [
        {
            'key': key,
            'title': PAGE_ROLES[key],
            'in_sentence': PAGE_ROLES_IN_SENTENCE[key],
            'said': MEDIA_DRIVE_SAID
            if key == 'media_hdd'
            else filled('For {what}.', what=drive_table.holds(config, key)),
            'needs': drive_table.needs(key),
            'optional': key == 'usb',
            'rows': drive_table.for_window(table, key, config),
            # Chosen already when the page opens: change it only if you want another.
            'recommended': str(best[key]['number']) if best.get(key) else '',
            # ... and said as "chosen before" when it is the one chosen before Back was pressed.
            'before': best.get(key) is not None and before.get(key) is best[key],
        }
        for key in ('data_ssd', 'media_hdd', 'usb')
        if key in asked
    ]
    others = [
        [f"drive:{row['number']}", f"On a separate drive: {row['number']} · {drive_table.words(row)}"]
        for row in data_drives(config, inventory)
    ]
    # A group's line is a row of the table: the drive its apps are installed on, and the
    # drive its files are on. The first is offered only where there is a drive for it.
    install_on = [['', INSTALL_HERE]] + [
        [f"drive:{row['number']}", f"On a drive of its own: {row['number']} · {drive_table.words(row)}"]
        for row in install_drives(config, inventory)
    ]
    installs = installs_asked(config) if len(install_on) > 1 else []
    ssd_room = page_ssd_room(config, best.get('data_ssd'))
    places = [
        {
            'key': what,
            'title': files_named(config, what).heading,
            'options': place_options(recommended(ssd_room, threshold), others),
            # Chosen already when the page opens, and named: nothing is left for setup to decide unseen.
            'recommended': window_place_before(what, data_drives(config, inventory))
            or recommended(ssd_room, threshold),
            # Said under the line while the backups' drive is chosen for it.
            'beside_backup': SAME_DRIVE_AS_BACKUP + '.' if what in backed_up_beside(config) else '',
            **(
                {'group': INSTALLED_NAMES[what], 'install': {'key': 'install_' + what, 'options': install_on}}
                if what in installs
                else {}
            ),
        }
        for what, threshold in WHERE
        if what in asked
    ]
    asked = {**asked, **{'install_' + what: '' for what in installs}}
    with setup_progress.page(
        drive_table.STORAGE_PAGE,
        asked,
        title=PAGE_TITLE,
        hint=PAGE_HINT,
        roles=roles,
        places=places,
        names=drive_table.NAMES_CHANGE,
        network=SMB_SAID,
        again=again,  # the page can be made again from the drives as they are now (Look again)
    ):
        yield


def page_fields(config):
    """What the storage page still has to ask on this server, as {field: ''}: a drive role
    with no drive yet, a kind of files with no place yet, the offline drive not chosen."""
    storage = config.get('storage', {})
    asked = {}
    for key, _short in DRIVES:
        record = storage.get(key) if isinstance(storage.get(key), dict) else {}
        if not str(record.get('uuid', '')).strip():
            asked[key] = ''
    places = config.get('locations') if isinstance(config.get('locations'), dict) else {}
    for what, _threshold in WHERE:
        if what == 'movies' and set_up_before(config):
            continue  # a server that is set up keeps its films where they are, unasked
        if (
            asked_where(config, what)
            and places.get(what) not in DRIVE_WORDS
            and places.get(what) not in extra_drives(config)
            and what not in drive_table_places()
        ):
            asked[what] = ''
    photos = config.get('photos', {})
    if not photos.get('external_backup_uuid') and photos.get(OFFLINE_WANTED) is not False:
        asked['usb'] = ''
    return asked


def save_storage(context):
    """The drives' saved identities written to the settings file (unattended reruns)."""
    config_path = context.config_path
    # The controller may supply a working config without a writable config file.
    if hasattr(context, 'persist_config'):
        context.persist_config()
    elif config_path is not None and config_path.is_file():
        payload = json.loads(config_path.read_text())
        payload['storage'] = context.config['storage']
        atomic_json(config_path, payload)


DRIVES_CLOSED = (
    'The folder {top}, where NekoServer opens your extra drives, was closed to other accounts (mode {mode}), so the '
    'apps and the shared folders could not reach files on those drives. Setup opened it (mode {now}). The files on the '
    'drives keep their own permissions.'
)


def drives_folder_open(specs, log, top=None, like=None):
    """/mnt/nekoserver-drives: NekoServer's own folder of the Extra drives' mount points
    (nothing private in it) has the mode and owner of the folder it is in, /mnt (`like`;
    root's, 0755), so the apps' account, Samba, NFS and the person's own login can pass to
    a folder on an Extra drive. Made only for a server with one; one closed by a umask
    (0700) is opened, and said. Each drive's own top stays as its filesystem has it. The
    mode is copied from /mnt, never a fixed one written here (SonarCloud S2612)."""
    from neko_common import EXTRA_MOUNTS

    top = Path(top or EXTRA_MOUNTS)
    if not any(Path(spec[3]).parent == top for spec in specs):
        return
    reference = Path(like or top.parent).stat()
    wanted, owner = stat.S_IMODE(reference.st_mode), (reference.st_uid, reference.st_gid)
    made = not top.exists()
    if made:
        top.mkdir()
    seen = top.lstat()
    if not stat.S_ISDIR(seen.st_mode):
        raise RuntimeError(
            filled(
                '{top} must be a folder, because NekoServer opens your extra drives in it, but something else has that '
                'name. Move it away, then run setup again.',
                top=technical(top),
            )
        )
    root = os.geteuid() == 0
    if stat.S_IMODE(seen.st_mode) == wanted and (not root or (seen.st_uid, seen.st_gid) == owner):
        return
    if root:
        os.chown(top, *owner, follow_symlinks=False)
    os.chmod(top, wanted)
    if not made:
        modes = {'mode': stat.S_IMODE(seen.st_mode), 'now': wanted}
        log(filled(DRIVES_CLOSED, top=technical(top), **{name: technical(f'{m:04o}') for name, m in modes.items()}))


def mount_all(context, specs, fstab=FSTAB):
    """fstab written, the drives mounted and checked. A Btrfs drive mounted for the first
    time without a saved subvolume mounts the filesystem's default tree, which can be a
    subvolume (`btrfs subvolume set-default`, `/@data` say): that tree is saved as the
    drive's subvolume and its fstab line pinned to it, so a restart (or a later change of
    the default) mounts the same files, and the next run finds the line its own."""
    exports = shared_folders(context.config)
    folders = system_folders(context.config)
    written = install_fstab(specs, fstab, context.log, network_uuids(context.config), exports, folders)
    if written or not all(os.path.ismount(spec[3]) for spec in specs):
        context.drives_changed = True  # a refusal later in this step says so (step_promise)
    call(['systemctl', 'daemon-reload'])
    drives_folder_open(specs, context.log)
    pinned = []
    for key, uuid, fstype, target, subvolume in specs:
        found = mount_and_check(uuid, target, subvolume, fstype, context.log, folders.get(target))
        note = raid_note(target)
        if note:
            context.log(note)
        if found != subvolume and key in context.config['storage']:
            context.config['storage'][key]['subvolume'] = found
            pinned.append((key, uuid, fstype, target, found))
            context.log(
                f'{target}: kept in the folder {found} of the system drive.'
                if target in folders
                else f'{target}: the drive\'s default Btrfs subvolume is {found}. NekoServer always opens this one from '
                'now on.'
            )
        named = folders.get(target) or exports.get(uuid) or f'UUID={uuid}'
        context.log(f'{target} is open ({named}), and opens again at every start.')
    if pinned:
        save_storage(context)
        install_fstab(mount_specs(context.config), fstab, context.log, network_uuids(context.config), exports, folders)
        call(['systemctl', 'daemon-reload'])


MOUNT_WAIT = 600


def raid_note(target, sys_block=None):
    """A warning when the drive mounted at `target` is a RAID array that has lost a drive
    (a rerun with saved drives never stops a working server for it), or None."""
    source = (findmnt('SOURCE', target) or '').split('[')[0]
    name = os.path.basename(source)
    lost = raid_lost(name, sys_block) if name.startswith('md') else None
    if lost is None:
        return None
    return array_words(lost, IN_USE_LOST_DRIVE, IN_USE_MISSING_DRIVE, target=technical(target), array=technical(name))


def only_a_folder(target, fstype, inside):
    """Only Btrfs has subvolumes. On an ext4 or XFS drive, findmnt showing a folder
    (/dev/sdb1[/films]) means a folder of the drive is mounted there (a bind mount), not
    the whole drive: the apps would see only that folder, and a restart would mount the
    whole drive instead. Setup stops and says so."""
    if fstype != 'btrfs' and inside:
        raise RuntimeError(
            f'Only the folder {inside} of the drive is open at {target}, not the whole drive, so setup stops here. '
            f'Close it with  sudo umount {target} , and take out its line in /etc/fstab if you added one. Then run  '
            'sudo bash install.sh  again: setup opens the whole drive there itself.'
        )


def pool_lacks_a_drive(uuid):
    """A Btrfs pool over several drives with one of them gone: `btrfs filesystem show`
    lists the drives it finds and ends with "*** Some devices missing". Such a pool
    refuses an ordinary mount; only `-o degraded` opens it on the drives left."""
    try:
        shown = call(['btrfs', 'filesystem', 'show', uuid], timeout=30)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return False
    return any(line.strip().startswith('***') and 'missing' in line for line in shown.splitlines())


def seal_extra(target, run=subprocess.run):
    """The empty folder a drive beyond the two is mounted on, closed before it is mounted:
    while that drive is away nothing can be made in its place (otherwise Docker makes the
    apps' folders on the system disk, and an app starts there empty)."""
    from neko_common import EXTRA_MOUNTS

    place = Path(target)
    if place.parent != Path(EXTRA_MOUNTS) or any(place.iterdir()):
        return
    unwritable(place, run)


def mount_target(target, uuid, fstype, log=None):
    """`mount target` (fstab's line), or, for a Btrfs pool missing a drive, the same with
    `degraded` added: a rerun of setup on a server whose mirror lost a drive goes on, and
    says so, as the drive-return service does at boot (drive_return.rs)."""
    try:
        call(['mount', target], timeout=MOUNT_WAIT)
    except RuntimeError:
        if fstype != 'btrfs' or not pool_lacks_a_drive(uuid):
            raise
        call(['mount', '-o', 'degraded', target], timeout=MOUNT_WAIT)
        if log:
            log(
                f'{target}: a drive of the Btrfs pool is missing, so setup opened the pool on the drives left '
                '(degraded). Your files there are less protected until the drive is replaced: if another drive fails, '
                'you may lose them. RECOVERY.md shows how to replace it.'
            )


def mounted_now(target, uuid, fstype, log):
    """Mount a drive that is not mounted yet: its empty folder closed first (seal_extra).
    A big drive replaying its journal after a power cut can take minutes."""
    seal_extra(target)
    try:
        mount_target(target, uuid, fstype, log)
    except subprocess.TimeoutExpired:
        if findmnt('TARGET', target) is None:  # the kernel may still have finished it
            raise RuntimeError(
                f'The drive for {target} did not open within {MOUNT_WAIT // 60} minutes, so setup stops here. Check '
                'that it is connected and working (sudo dmesg shows what it is doing), then run setup again.'
            ) from None
    except CommandFailed as exc:
        raise RuntimeError(
            filled(
                'Setup could not open the drive for {folder}, so it stops here. Check that the drive is connected and '
                'working, then run setup again. mount said: {said}',
                folder=technical(target),
                said=technical(exc.said),
            )
        ) from None


def the_folder_mounted(target, folder, found):
    """What findmnt shows at `target` is the folder of the disk Linux runs from the role
    is kept in."""
    if not found or not found.endswith(inside_filesystem(folder)):
        raise RuntimeError(
            f'{target} should be the folder {folder} of the system drive, but something else is '
            f'open there ({found or "a whole drive"}), so setup stops here. Close it with  sudo umount {target} , then '
            'run setup again.'
        )


def mount_and_check(uuid, target, subvolume, fstype='btrfs', log=None, folder=None):
    """Mount the drive (unless it is) and make sure what is mounted is the drive, and the
    Btrfs subvolume, the settings name. Returns the subvolume mounted: with none saved
    (the fstab line names none) that is the filesystem's default tree, whatever it is;
    always None for a drive that is not Btrfs. `folder`: the role is kept in this folder
    of the disk Linux runs from (made when it is not there); what is returned is that
    folder as findmnt shows it, and it must be that folder."""
    Path(target).mkdir(parents=True, exist_ok=True)
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
    if findmnt('TARGET', target) is None:
        mounted_now(target, uuid, fstype, log)
    elif waits_for_first_use(target):
        open_shared_folder(target)
    if mounted_filesystem(target) != (uuid, fstype):
        raise RuntimeError(
            f'The drive opened at {target} is not the one your settings name, so setup stops here and puts nothing on '
            f'it. Close it with  sudo umount {target} , then run setup again.'
        )
    found = mounted_subvolume(target)
    if folder:
        the_folder_mounted(target, folder, found)
    else:
        only_a_folder(target, fstype, found)
    if subvolume is not None and found != subvolume:
        raise RuntimeError(
            f'{target} is open with the Btrfs subvolume {found or "(default)"}, but the settings say {subvolume}, so '
            'setup stops here: after a restart, a different part of the drive would open there. Correct "subvolume" '
            f'under "storage" in my-config.json, or close the drive with  sudo umount {target} , then run setup again.'
        )
    return found


# The four kinds of files setup asks a place for (neko_common.LOCATIONS), each with the room, in
# GB, that makes the apps drive the better one for it (recommended()).
WHERE = (('photos', 500), ('movies', None), ('music', 400), ('cloud', None))


class FilesNamed(NamedTuple):
    """The name of one kind of files, whole in both places it is read."""

    in_sentence: str
    heading: str  # at the start of a line ("The music library: on the apps drive")


FILES_NAMED = {
    'photos': FilesNamed("Immich's photos and videos", "Immich's photos and videos"),
    'movies': FilesNamed('the films and shows', 'The films and shows'),
    'music': FilesNamed('the music library', 'The music library'),
    'cloud': FilesNamed("Nextcloud's files", "Nextcloud's files"),
}
# The same when its apps also find and download new ones: the downloads go with it.
WITH_DOWNLOADS = {
    'movies': FilesNamed(
        'the films and shows (and their downloads)',
        'The films and shows (and their downloads)',
    ),
    'music': FilesNamed('the music library (and its downloads)', 'The music library (and its downloads)'),
}


def files_named(config, what):
    """The name of a kind of files on this server: its downloads are part of it only when its
    download apps are part of this server (neko_common.FINDING)."""
    from neko_common import FINDING, media_group

    finds = what in FINDING and media_group(config, what) and media_group(config, FINDING[what])
    return (WITH_DOWNLOADS if finds else FILES_NAMED)[what]


def asked_where(config, what):
    """Whether this server keeps such files at all: no question about where the photos go
    without Immich, the music without the Music group, or Nextcloud's files with
    Nextcloud switched off."""
    from neko_common import immich_wanted, media_group

    if what == 'photos':
        return immich_wanted(config)
    if what == 'movies':
        from neko_common import apps_to_connect

        return apps_to_connect(config)  # Jellyfin's library, or the download apps' folders
    if what == 'music':
        return media_group(config, 'music')
    return nextcloud_enabled(config)


def recommended(ssd_gb, threshold):
    """The better drive on this server: the SSD (faster) when it is big enough to hold it
    for years (`threshold` GB), else the media drive (bigger). No threshold (Nextcloud's
    files, which grow without limit and need no speed): the media drive."""
    return 'ssd' if threshold is not None and ssd_gb >= threshold else 'media'


def has_files(folder):
    try:
        return folder.is_dir() and any(folder.iterdir())
    except OSError:
        return False


def kept_location(config, what):
    """The drives where `what` already holds files: [] when it is nowhere yet, one drive
    when it stays there (moving it is a job of its own), or both."""
    from neko_common import DRIVE_KEYS, LOCATIONS

    return [
        drive
        for drive in ('ssd', 'media')
        if any(has_files(Path(config[DRIVE_KEYS[drive]]) / rel) for rel in LOCATIONS[what][1])
    ]


def free_gb(folder):
    try:
        found = os.statvfs(folder)
    except OSError:
        return 0
    return found.f_bavail * found.f_frsize // 10**9


DRIVE_WORDS = {'ssd': THE_APPS_DRIVE, 'media': THE_MEDIA_DRIVE}
OTHER_DRIVE_TOO = {
    'ssd': 'The apps drive holds another folder of these files too. NekoServer leaves it alone and does not back it up.',
    'media': (
        'The media drive holds another folder of these files too. NekoServer leaves it alone and does not back it up.'
    ),
}
# The roles by the names a place has ("ssd", "media").
WINDOW_ROLES = {'data_ssd': 'ssd', 'media_hdd': 'media'}


def taken_place(context, what, place):
    """The place chosen for a kind of files (`what`), as "locations" names it: "ssd",
    "media", or the name of a drive of their own, which is then listed under "storage"."""
    files = files_named(context.config, what).heading
    if isinstance(place, dict):
        context.log(filled('{files}: on {drive}, a separate drive', files=files, drive=drive_table_said(place)))
        return placed_on(context.config, place)
    context.log(filled('{files}: on {drive}', files=files, drive=DRIVE_WORDS[place]))
    return place


def place_of(context, kind, asking):
    """One kind of files given its place in "locations". `kind`: its row of WHERE;
    `asking`: (the question to ask with, or False with nobody there; (room, on_nas);
    the drives beyond the two). Returns True when the settings changed."""
    import setup_progress

    what, threshold = kind
    asks, drives, others = asking
    config = context.config
    chosen = config['locations']
    kept = kept_location(config, what)
    if chosen.get(what) in DRIVE_WORDS:
        same_place(context, what, files_named(config, what).in_sentence, chosen[what], kept)
        return False
    if chosen.get(what) in extra_drives(config):
        return False  # on a drive of its own, as chosen before
    # Chosen on the storage page before the approval (choose_ahead); files found now win.
    wish = None if kept else drive_table_places().get(what)
    if what == 'movies' and (kept or set_up_before(config) or (wish is None and not asks)):
        # Where older servers have them (the media drive): not written down unless
        # someone chose, so a server that is set up keeps its settings.
        setup_progress.page_answer(what)
        return False
    if kept:
        chosen[what] = where_kept(context, what, files_named(config, what).in_sentence, kept)
        setup_progress.page_answer(what)  # not a choice here: the files are where they are
        return True
    place = wish
    if place is None:
        place = new_place(context, what, threshold, drives, asks, others=others)
    chosen[what] = taken_place(context, what, place)
    return True


def choose_locations(context, input_fn=None, interactive=None, inventory=None):
    """Where each app keeps your files, asked once (saved as "locations"): the SSD, the
    media drive (the better one pre-selected), or another drive connected to this PC
    (`inventory`: what lsblk lists; such a drive is added under "storage" and mounted
    by the caller). The backups, restores and checks all follow the choice
    (neko_common.files_root). A place already holding files stays as it is."""
    config = context.config
    chosen = config.setdefault('locations', {})
    interactive = sys.stdin.isatty() if interactive is None else interactive
    room = {'ssd': free_gb(config['data_mount']), 'media': free_gb(config['media_mount'])}
    on_nas = bool(config.get('storage', {}).get('media_hdd', {}).get('network'))
    others = data_drives(config, inventory) if interactive and inventory else []
    asking = (interactive and (input_fn or input), (room, on_nas), others)
    # A kind whose app is not part of this server is asked about if it is added later.
    changed = False
    for what, threshold in WHERE:
        if asked_where(config, what):
            # Every kind is settled, whatever an earlier one did: place_of before the "or".
            changed = place_of(context, (what, threshold), asking) or changed
    if chosen.get('photos') == 'media' and asked_where(config, 'photos'):
        context.log(photos_on_media(config))
    if chosen.get('music') == 'media' and 'music' in backed_up_beside(config) and asked_where(config, 'music'):
        context.log(MUSIC_ON_MEDIA)
    if changed and hasattr(context, 'persist_config'):
        context.persist_config()


# Said when the photos are on the media drive: its weekly photo archive is on that drive
# too (backup.rs), so only the USB copy is on another drive.
PHOTOS_ON_MEDIA = (
    "Immich's photos are on the media drive, and so is their weekly archive copy. The archive keeps older "
    'versions, but losing that drive loses both.'
)
PHOTOS_ON_ONE_DRIVE = (
    "Immich's photos are on the one drive of this server, and so is their weekly archive copy. The archive keeps older "
    'versions, but losing that drive loses both.'
)
# ... and what follows, by whether the server has an offline backup.
OFFLINE_IS_THE_COPY = 'The weekly USB copy is the copy on another drive.'
OFFLINE_LEFT_OUT = (
    'The weekly USB copy, on another drive, is not set up. To add it, connect a drive you can unplug and run  '
    'sudo bash install.sh  again.'
)
OFFLINE_WAITING = (
    'For a copy on another drive, set up the weekly USB copy: choose a USB backup drive when setup asks for it.'
)


def photos_on_media(config):
    """What the photos' place means for their copies, as it is on this server: never
    "the weekly USB backup" when none is chosen, nor "another drive" on a one-drive server."""
    photos = config.get('photos', {})
    if photos.get('external_backup_uuid'):
        offline = OFFLINE_IS_THE_COPY
    else:
        offline = OFFLINE_LEFT_OUT if photos.get(OFFLINE_WANTED) is False else OFFLINE_WAITING
    return ' '.join([PHOTOS_ON_ONE_DRIVE if one_place(config) else PHOTOS_ON_MEDIA, offline])


def one_place(config):
    """The apps and the media are on one drive (a drive of its own holding both, or the
    disk Linux runs from): "the SSD" and "the media drive" are the same drive there."""
    import drive_table

    return shared_with(config) is not None or len(drive_table.system_roles(config)) == 2


def backed_up_beside(config):
    """The kinds of files whose backup copy is kept on the backups' drive: the photos
    (their weekly archive) and, where the music backup is switched on, the music. Kept on
    that same drive, the copy is lost with it."""
    return ('photos', 'music') if config.get('music', {}).get('backup_enabled') is True else ('photos',)


MUSIC_ON_MEDIA = (
    'The music is on the media drive, and so is its backup. The backup protects against a mistake, not '
    'against losing that drive.'
)


def data_drives(config, inventory):
    """The drives connected to this PC, beyond the two roles, that an app's files may be
    kept on: a filesystem Linux apps can use, a disk of its own (not the one Linux runs
    from, not one of the roles'), big enough, not in use elsewhere. Rows of the drive
    list (drive_table.py), with the numbers they have there."""
    import drive_table

    table = drive_table.rows(inventory, config, discover_filesystems(inventory))
    return [
        row
        for row in table
        if not row['system']
        and row['device'] is not None
        and not row['new']  # setup prepares only the drives of the two roles
        and not drive_table.role_of(row, config)
        and not drive_table.drive_verdict(row, 'media_hdd', config)
    ]


def placed_on(config, row):
    """The name ("ssd", "media", or one such as "d3" under "storage") of the drive in this
    row of the list: the role it has, the name it was given before, or a new one."""
    storage = config.setdefault('storage', {})
    for key, name in (('data_ssd', 'ssd'), ('media_hdd', 'media')):
        if isinstance(storage.get(key), dict) and storage[key].get('uuid') == row['uuid']:
            return name
    for name, record in extra_drives(config).items():
        if record.get('uuid') == row['uuid']:
            return name
    name = next(f'd{n}' for n in range(3, 100) if f'd{n}' not in storage and not used_before(f'd{n}'))
    storage[name] = {}
    new_drive(storage[name], whole(unlocked(row['device'])))
    return name


def used_before(name):
    """A drive name whose mount folder is still there (a lost drive's): never given to a
    new drive, so the apps' Compose files name the new one and their containers are made
    again on it instead of running on the lost drive's empty folder."""
    from neko_common import EXTRA_MOUNTS

    return (EXTRA_MOUNTS / name).exists()


def drive_table_places():
    import drive_table

    return drive_table.PLACES_AHEAD


def drive_table_said(row):
    import drive_table

    return drive_table.brief(row)


def new_place(context, what, threshold, drives, input_fn, others=()):
    """The drive for `what`, which has no files yet. Asked (`input_fn`, False when no one is
    at the keyboard): the better drive is offered first. Not asked: the better one on a new
    server, and on an older server the layout it had, so nothing moves without being asked."""
    from neko_common import LOCATIONS

    room, on_nas = drives
    best = recommended(room['ssd'], threshold)
    if not input_fn:
        return LOCATIONS[what][0] if set_up_before(context.config) else best
    return asked_location(context, what, best, room, on_nas, input_fn, others=others)


def where_kept(context, what, words, kept):
    """The drive that already holds `what`'s files (`words`: their name in a sentence); with
    files on both, setup stops."""
    if len(kept) > 1:
        raise RuntimeError(
            filled(
                "Setup found {files} on both the apps drive and the media drive, and can't tell which ones "
                'the app uses, so it stops here. Look in both folders, then say which one it is: put '
                '{setting} (or "media") in my-config.json and run setup again. The other folder is left as it is. '
                '{promise}',
                files=words,
                promise=step_promise(context),
                setting=technical(f'"locations": {{"{what}": "ssd"}}'),
            )
        )
    files = files_named(context.config, what).heading
    context.log(
        filled('{files}: kept on {drive}, where the files already are', files=files, drive=DRIVE_WORDS[kept[0]])
    )
    return kept[0]


def set_up_before(config):
    """True when apps were set up on this SSD before (their settings are there)."""
    appdata = Path(config['data_mount']) / 'appdata'
    try:
        return appdata.is_dir() and any(appdata.iterdir())
    except OSError:
        return False


def same_place(context, what, words, chosen, kept):
    """A saved choice must be where the files are (`words`: their name in a sentence): the app
    would start on an empty folder."""
    if kept and chosen not in kept:
        raise RuntimeError(
            filled(
                'my-config.json puts {files} on {chosen}, but the files are on {found}, so setup stops here: the app '
                'would start with an empty folder. Put {setting} back in my-config.json and run setup again. To move '
                "the files, use the dashboard's Drives page. {promise}",
                files=words,
                chosen=DRIVE_WORDS[chosen],
                found=DRIVE_WORDS[kept[0]],
                setting=technical(f'"locations": {{"{what}": "{kept[0]}"}}'),
                promise=step_promise(context),
            )
        )
    if len(kept) > 1:
        context.log(
            filled(
                '{files}: used from {drive}, as your settings say. {other}',
                files=files_named(context.config, what).heading,
                drive=DRIVE_WORDS[chosen],
                other=OTHER_DRIVE_TOO['media' if chosen == 'ssd' else 'ssd'],
            )
        )


# The media drive as a choice in the terminal's list: {on the NAS: {whether it has the most room: words}}.
MEDIA_CHOICE = {
    False: {
        'most': 'the media drive: {free} GB free, the most room',
        'some': 'the media drive: {free} GB free',
    },
    True: {
        'most': 'the media drive (on the NAS): {free} GB free, the most room',
        'some': 'the media drive (on the NAS): {free} GB free',
    },
}


def asked_location(context, what, best, room, on_nas, input_fn=None, others=(), taken=None):
    """The drive for a kind of files, asked: the better one first, Enter takes it. `others`: the
    drives beyond the two that it may be kept on (data_drives), offered after them; one
    chosen is returned as its row. `what`: also its line on the storage page, where the window
    names the drive itself ("ssd", "media", "drive:4" for row 4 of the list) or leaves it
    to setup. `taken`: {row number: "ssd" or "media"} for the drives that are the two."""
    import drive_table

    files = files_named(context.config, what)
    # "The most room" only when it has it: a media drive can have less free than the SSD.
    most = 'most' if room['media'] > room['ssd'] else 'some'
    said = {
        'media': filled(MEDIA_CHOICE[on_nas][most], free=room['media']),
        'ssd': filled('the apps drive: {free} GB free, faster', free=room['ssd']),
    }
    options = [best, 'ssd' if best == 'media' else 'media']
    if one_place(context.config):
        # One drive holds both roles: it is offered once, not twice under two names, and
        # not asked about with no other drive.
        if not others:
            context.log(filled('{files}: kept on the one drive of this server.', files=files.heading))
            return best
        options = [best]
        said[best] = f'the drive of this server, with the apps: {room[best]} GB free'
    context.log(f'Where should {files.in_sentence} be kept? (The backups follow wherever you choose.)')
    for n, drive in enumerate(options, 1):
        context.log(f'  {n}) {said[drive]}' + ('  (recommended)' if drive == best else ''))
    first = len(options) + 1
    for n, row in enumerate(others, first):
        context.log(f'  {n}) a separate drive: {drive_table.brief(row)}')
    return place_asked(context, (options, others), input_fn, what, taken)


def look_again_if_asked(answer):
    """r, as at a drive's number: the page looks at the drives again (setup_progress.LookAgain)."""
    import drive_table
    import setup_progress

    if answer.strip().lower() == drive_table.LOOK_AGAIN and setup_progress.page_looks_again():
        raise setup_progress.LookAgain


def place_asked(context, offered, input_fn, key, taken=None):
    """The place the person names among `offered` (the drives, the drives of their own),
    asked three times at most; the recommended one (the first) after that."""
    import drive_table

    options, others = offered
    before = place_before(key, options, others)
    prompt = 'Number (Enter for the recommended one): '
    if before is not None:
        # Chosen on this page before Back was pressed on the review: Enter takes it.
        prompt = f'Number (Enter for {before[0]}, as you chose before): '
    for _ in range(3):
        answer = drive_table.field(key, input_fn or input, prompt)
        look_again_if_asked(answer)
        if not answer and before is not None:
            return before[1]
        if len(options) == 1 and answer.isdecimal() and int(answer) >= 2:
            # Numbered from 2 here: the place_answered numbers count two drives first.
            answer = str(int(answer) + 1)
        place = place_answered(answer, options, others, taken)
        if place is not None:
            return place
        context.log(f'Type a number from 1 to {len(options) + len(others)}, or press Enter.')
    return options[0]


def place_before(key, options, others):
    """(its number in the list as printed, the place) of what was chosen for this line
    before Back was pressed on the review, while it is still offered; None otherwise."""
    import drive_table

    chosen = (drive_table.BEFORE_BACK.get('places') or {}).get(key)
    if isinstance(chosen, str) and chosen in options:
        return options.index(chosen) + 1, chosen
    if isinstance(chosen, dict):
        for number, row in enumerate(others, len(options) + 1):
            if row.get('uuid') and row['uuid'] == chosen.get('uuid'):
                return number, row
    return None


def window_place_before(key, rows):
    """What the window's list has chosen for a line when the page opens after Back: "ssd",
    "media" or "drive:<number>" (`rows`: the drives of their own offered); None when
    nothing was chosen before, or that drive is gone."""
    import drive_table

    chosen = (drive_table.BEFORE_BACK.get('places') or {}).get(key)
    if isinstance(chosen, str):
        return chosen
    if isinstance(chosen, dict):
        row = next((row for row in rows if row.get('uuid') and row['uuid'] == chosen.get('uuid')), None)
        return f"drive:{row['number']}" if row else None
    return None


def place_answered(answer, options, others, taken=None):
    """The place an answer names: "ssd" or "media" (the window's words), a row of `others`
    ("drive:4" from the window, or its number in the terminal's list), the first of
    `options` for Enter alone. None for an answer that names none. The window's row of
    the drive that became the app SSD or the backups' drive (`taken`) is that drive."""
    if answer in DRIVE_WORDS:
        return answer
    if window_row(answer) is not None:
        if window_row(answer) in (taken or {}):
            return taken[window_row(answer)]
        return next((row for row in others if str(row['number']) == window_row(answer)), None)
    if answer in ('', '1', '2'):
        return options[int(answer) - 1] if answer else options[0]
    if answer.isdecimal() and 3 <= int(answer) < 3 + len(others):
        return others[int(answer) - 3]
    return None


def choose_usb(context, inventory=None):
    """Pick the USB backup drive with the other drives, so the space check covers it. `inventory`:
    the drives as the page shows them (looked at now when not given)."""
    photos = context.config.setdefault('photos', {})
    if photos.get('external_backup_uuid') or not sys.stdin.isatty() or photos.get(OFFLINE_WANTED) is False:
        return
    from modules.photo_backup import select_external

    inventory = inventory or inventory_now()
    try:
        chosen = select_external(context.config, inventory, out_fn=context.log)
    except RuntimeError as exc:
        context.log(f'No USB backup drive yet. {without_stop(exc)}. Setup asks again at the weekly USB copy\'s step.')
        return
    if chosen is None:
        # "None for now" is an answer: the weekly copy is left out, and nothing asks again.
        photos[OFFLINE_WANTED] = False
        context.log(
            'USB backup drive: none, as you chose, so there is no weekly USB copy. To add one later, '
            'connect the drive and run  sudo bash install.sh  again: setup asks for it before it changes anything.'
        )
    if hasattr(context, 'persist_config'):
        context.persist_config()


# The steps that write a backup or update timer: the backup times are asked only when
# the run has one of them (a profile with no backups never asks).
JOB_STEPS = frozenset(
    ('photo_preservation', 'photo_backup', 'music_backup', 'app_backup', 'host_backup', 'backup_cards', 'maintenance')
)


def choose_media_apps(context):
    """The media groups, for setup run without its first page (guided_setup.choose_media_apps)."""
    from guided_setup import choose_media_apps as ask

    ask(context)


def remember_media_apps(context):
    from guided_setup import remember_media_apps as keep

    keep(context)


def choose_backup_times(context):
    """When the backups run (daily, weekly, monthly), asked here with the drives so the
    person answers every question at the start (guided_setup.choose_backup_times). Asked
    before the approval already in this run: kept as chosen, nothing asked again."""
    import drive_table

    if drive_table.TIMES_AHEAD.get('asked'):
        from neko_common import BACKUP_TIMES, backup_times_said, remember_answer

        remember_answer(context.config['data_mount'], BACKUP_TIMES, backup_times_said(context.config))
        context.log('Backup times: as chosen before the approval, ' + backup_times_said(context.config))
        return
    plan = getattr(context, 'plan', None)
    if isinstance(plan, (list, tuple)) and not JOB_STEPS & set(plan):
        return
    from guided_setup import choose_backup_times as ask

    ask(context)


def mounted_filesystem(target):
    """(UUID, filesystem type) of what is mounted at target, or None, read from the
    filesystem itself as identity_matches does: findmnt's UUID column, or blkid of the
    mounted device when that column is empty. Never by comparing device paths: every
    device of a Btrfs pool carries the pool's UUID, findmnt names one of them (the lowest
    device ID) as the source, and /dev/disk/by-uuid may point at another."""
    import nfs_exports

    found = findmnt('UUID,FSTYPE,SOURCE', target) or ''
    fields = found.split()
    if len(fields) == 3:
        return fields[0], fields[1]
    shared = nfs_exports.mounted(found)
    if shared:
        return shared
    if len(fields) == 2 and fields[1].startswith(DEV):
        return uuid_of(fields[1].split('[')[0]), fields[0]
    return None
