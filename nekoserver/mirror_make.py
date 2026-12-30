"""Add protection (the Drives page): the media drive, on one disk until now, gets a second
drive, and the two become a mirror.

storage_jobs.py runs it as root (`run_job`, `resume` before Docker at a start, `finish` after
it, `give_up`, and `survey` for its look) and hands it its own functions (Context), as it does
for mirror_add.py, whose steps this file shares. This file erases nothing itself: the new drive
goes through storage_jobs.erase, and the media drive is never erased, formatted or divided
again here. The media drive's layout decides the way (`way_of`), and any other layout is refused
with the reason:

- MD, an ext4 or XFS filesystem that ends well before its partition does (every drive NekoServer
  prepared since 2.1: storage_jobs.SPARE_END). mdadm's notes at the END of a partition (metadata
  1.0) then overwrite nothing. The apps pause while the drive becomes a mirror of ONE drive; then
  the second drive is added and md copies onto it while the apps run. One drive and not "two, one
  missing": md then counts no lost drive, so nothing says that a mirror lost one.
- BTRFS, a Btrfs filesystem on one drive: the new drive is added to it and one balance rewrites
  every piece as RAID1, with the apps running. Btrfs lets an old piece go only once its two new
  copies are written, and goes on by itself after a restart.
- JOIN: a mirror of one drive an earlier try left. Only the second drive is added.
- COPY, any other ext4 or XFS filesystem: nothing is unused at its end, so the files are moved to
  the new drive first, and the old one joins later, after a second yes. In mirror_copy.py.

What each disk holds when the power fails at a phase of the journal ("new" is the second drive):

| phase | media drive             | new drive          | at the next start                       |
|-------|-------------------------|--------------------|-----------------------------------------|
| erase | everything, untouched   | erased or half so  | undone: nothing to put back             |
| add   | everything (Btrfs)      | empty, or in the   | in the pool: goes on. Not: undone       |
|       |                         | pool with no file  |                                         |
| pause | everything, untouched   | an empty partition | undone                                  |
| mark  | everything; md's notes  | an empty partition | a whole mirror of one drive: goes on.   |
|       | in the unused end or not|                    | Half of one: its notes taken away again |
| copy  | everything              | a part of it       | goes on where it was                    |

md copies only from a drive that is in the mirror to one that was added later. So the new drive
is added only after `erase`, only to the array that holds the media drive, and no command here
makes an array of two drives at once or says that they are alike already (--assume-clean).

Commands are lists, never a shell. Tests give `run` and the /sys folder: no disk is touched."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

import mirror_add
from storage_jobs import MARGIN, SPARE_END
from translatable import filled, listed, size_words

MD, BTRFS, JOIN, COPY = 'md', 'btrfs', 'join', 'copy'
MIB = 2**20
# md's notes and its map of what is not copied yet go into the unused end of the partition. They
# take less than 1 MiB; less room than this is not used, so nothing is ever tight.
END_NEEDED = 64 * MIB
# A mirrored piece of a Btrfs filesystem needs room on both drives, so the old one needs some
# that no piece has taken yet, or the balance stops half way.
UNALLOCATED_NEEDED = 10 * 10**9
# Btrfs copies only what is used: the new drive needs that, and a tenth more.
BTRFS_ROOM = 1.1
# Where the one partition of a disk storage_jobs.erase laid out starts.
PARTITION_START = MIB
SECTOR = 512

# For the time said before the start: bytes a hard drive reads or writes in a second, on average
# over its whole surface (a cautious figure). The balance reads and writes what is used about
# three times on the old drive.
SPEED = 150 * 10**6
BALANCE_PASSES = 3
# From here on the speed measured is said instead of a guess; below SLOW it is explained.
MEASURED_AFTER = 600
SLOW = 40 * 10**6
# USB 3 starts at 5000 (Linux says a USB socket's speed in Mbit/s).
USB_3 = 5000

LOOK_EVERY = 10  # seconds between two looks at the copy
# How many looks in a row md may copy nothing, with the mirror not whole, before the new drive
# counts as gone: at a start it may still be on its way.
QUIET_LOOKS = 30
# How often the balance is started before it counts as one that does not finish.
BALANCE_STARTS = 3
# The filesystem is looked at here, for reading only, before it is opened in its own place.
CHECK_FOLDER = '/mnt/neko-protect'
ARRAY_NAME = '/dev/md/neko-media'
ARRAYS = ('md', 'linear', 'raid0', 'raid1', 'raid4', 'raid5', 'raid6', 'raid10')
# What a step of this file, of migrate.py or a program it runs raises when it does not work.
TROUBLE = (RuntimeError, OSError, subprocess.SubprocessError)


class Stopped(RuntimeError):
    """A step that did not work: a program's own last words."""


# ---- which way, or why none --------------------------------------------------------------


class Layout(NamedTuple):
    """How the media drive is laid out. None for what could not be read."""

    network: bool = False
    shared: bool = False  # its disk also holds the apps drive or Linux itself
    kind: str = 'part'  # lsblk's word for what the filesystem is on
    drives: int = 1  # the drives the filesystem or its array is on
    fstype: str = 'ext4'
    failing: bool = False
    program: bool = True  # what the way needs is installed
    spare: int | None = None  # ext4, XFS: bytes between the filesystem's end and its partition's
    clean: bool = True  # ext4: closed or open in good order, no errors noted in it
    unallocated: int | None = None  # Btrfs: bytes no piece has taken
    errors: int | None = None  # Btrfs: read, write and checksum errors counted
    alone: bool = True  # its disk holds no other files


# Why a drive gets no protection, in words; the keys are way_of's codes.
WHY_NOT = {
    'network': 'Your network storage box protects its own disks. Set up a mirror there.',
    'shared': (
        'Your films share one drive with your apps or with Linux. Give the films a drive of their own first, then '
        'add protection.'
    ),
    'locked': 'This drive is encrypted, or it uses LVM. NekoServer does not change such a drive.',
    'failing': (
        'The Media drive is failing. Copying all of it now could finish it off. Move your files to a new drive '
        'first. STORAGE.md says how, under "Moving to a bigger drive".'
    ),
    'program': (
        'Your server does not have the program this needs yet. Run setup again, which adds it: sudo bash install.sh'
    ),
    'btrfs_program': (
        "Your server does not have Btrfs's own program, which this needs. Install it with your Linux's package "
        'manager (btrfs-progs, on openSUSE btrfsprogs), then press Scan for drives.'
    ),
    'not_alone': (
        'The Media drive also has another partition with files on it. The last step of adding protection erases the '
        'whole drive, so NekoServer does not start. Move those files to another drive and delete that partition, '
        'then press Scan for drives.'
    ),
    'errors': (
        'The Media drive has counted errors, so check it first. Run  sudo bash install.sh --recover  and choose '
        '"Check or repair a drive".'
    ),
    'no_room': (
        'The Media drive is too full to add protection. Delete or move at least {size} of files on it, then press '
        'Scan for drives.'
    ),
    'unread': (
        'NekoServer could not read how the Media drive is laid out, so it cannot add protection now. Press Scan for '
        'drives to try again.'
    ),
}
ALREADY = 'already'  # two drives or more: nothing to add


def way_of(layout):
    """(the way, None), or (None, why not: a key of WHY_NOT, or ALREADY). The whole rule."""
    refused = why_not_this_drive(layout)
    if refused:
        return None, refused
    if layout.kind in ARRAYS:
        return (JOIN, None) if layout.program else (None, 'program')
    return btrfs_way(layout) if layout.fstype == 'btrfs' else end_way(layout)


def why_not_this_drive(layout):
    """What stands in the way whatever filesystem the drive has, or None."""
    if layout.network:
        return 'network'
    if layout.drives > 1 or (layout.kind in ARRAYS and layout.kind != 'raid1'):
        return ALREADY
    if layout.shared:
        return 'shared'
    if layout.kind not in ('part', 'disk', 'loop', *ARRAYS):
        return 'locked'
    return 'failing' if layout.failing else None


def btrfs_way(layout):
    if not layout.program:
        return None, 'btrfs_program'
    if layout.errors is None or layout.unallocated is None:
        return None, 'unread'
    if layout.errors:
        return None, 'errors'
    return (None, 'no_room') if layout.unallocated < UNALLOCATED_NEEDED else (BTRFS, None)


def end_way(layout):
    """ext4 and XFS: where the drive stands with room at its end, by a move to the new drive
    without. The program is asked last, so nobody installs it for a drive that is refused."""
    if layout.fstype not in ('ext4', 'xfs') or layout.spare is None:
        return None, 'unread'
    if not layout.clean:
        return None, 'errors'
    way = MD if layout.spare >= END_NEEDED else COPY
    if way == COPY and not layout.alone:
        return None, 'not_alone'
    return (way, None) if layout.program else (None, 'program')


def why_words(why, short=UNALLOCATED_NEEDED):
    """`short`: the bytes of files to delete first, for a drive that is too full."""
    return filled(WHY_NOT[why], size=size_words(short))


# ---- reading the media drive ---------------------------------------------------------------


class Survey(NamedTuple):
    """The media drive as it is now: the way, or why none, and what the way needs to know."""

    way: str | None
    why: str | None
    path: str = ''  # what holds the filesystem: /dev/sdb1, or the array of one drive
    member: str = ''  # the stable name of the drive's partition (by-id), for a restart
    filesystem: int = 0  # ext4, XFS: its size in bytes
    disk_size: int = 0
    need: int = 0  # bytes the new drive must have
    part_size: int = 0  # the size of its partition: no bigger, so any drive that fits can replace it
    seconds: int = 0  # how long the copy takes, about
    used: int = 0  # COPY: the bytes its files take
    disk: dict | None = None  # COPY: the media drive's own disk (a storage_jobs.describe row)
    short: int = UNALLOCATED_NEEDED  # why_words' own


def numbers(pattern, said):
    """The numbers a program printed where `pattern` says, as {name: number}."""
    return {name: int(value) for name, value in re.findall(pattern, said, re.MULTILINE)}


def filesystem_end(run, fstype, path):
    """(bytes the filesystem takes, whether it is in good order) by its own header, which
    these programs only read; (None, ...) when it cannot be read."""
    if fstype == 'xfs':
        _rc, said = run(['xfs_db', '-r', '-c', 'sb 0', '-c', 'print dblocks blocksize', path])
        found = numbers(r'^(dblocks|blocksize) = (\d+)$', said)
        return found.get('dblocks', 0) * found.get('blocksize', 0) or None, True
    _rc, said = run(['dumpe2fs', '-h', path])
    found = numbers(r'^(Block count|Block size):\s+(\d+)$', said)
    state = re.search(r'^Filesystem state:\s+(.*)$', said, re.MULTILINE)
    return found.get('Block count', 0) * found.get('Block size', 0) or None, bool(state) and state[1] == 'clean'


def device_size(run, path):
    rc, said = run(['blockdev', '--getsize64', path])
    return int(said) if rc == 0 and said.strip().isdecimal() else None


def btrfs_usage(run, mount):
    """What `btrfs filesystem usage` says: bytes not taken by any piece, bytes used, and the
    profile of each kind of piece ({'Data': {'single'}, ...}); None for what it does not say."""
    rc, said = run(['btrfs', 'filesystem', 'usage', '--raw', mount])
    found = numbers(r'^\s+(Device unallocated|Used):\s+(\d+)$', said) if rc == 0 else {}
    profiles = {}
    for kind, profile in re.findall(r'^(Data|Metadata|System|Data\+Metadata),\s*(\w+):', said, re.MULTILINE):
        profiles.setdefault(kind, set()).add(profile.lower())
    return found.get('Device unallocated'), found.get('Used'), profiles


def btrfs_errors(run, mount):
    """The errors Btrfs has counted on the drive, or None when it does not say."""
    rc, said = run(['btrfs', 'device', 'stats', mount])
    counted = re.findall(r'^\[[^\]]*\]\.\w+\s+(\d+)$', said, re.MULTILINE)
    return sum(int(n) for n in counted) if rc == 0 and counted else None


def health(run, path):
    """The drive's own health check (SMART): True, False, or None for a drive that does not answer,
    as in many USB cases."""
    _rc, said = run(['smartctl', '--json', '--health', path])
    try:
        return json.loads(said)['smart_status']['passed'] is True
    except (ValueError, KeyError, TypeError):
        return None


def failing(run, path):
    """Whether its health check says that the drive is failing. One that does not answer is not
    called failing."""
    return health(run, path) is False


def holding(tree, uuid):
    """[(lsblk's row, its disk's row)] of everything that holds the filesystem `uuid`. An
    array is listed under each of its drives, so one row for each of those."""
    found = []

    def walk(row, top):
        if row.get('uuid') == uuid:
            found.append((row, top))
        for child in row.get('children') or []:
            walk(child, top)

    for top in tree:
        walk(top, top)
    return found


def survey(ctx, tree, disks):
    """The media drive as it is now (Survey), from lsblk's `tree`, storage_jobs.describe's
    rows (`disks`) and the programs that read a filesystem's own header."""
    record = ctx.media.record
    if record.get('network'):
        return Survey(None, 'network')
    found = holding(tree, record.get('uuid')) if record.get('uuid') else []
    if not found:
        return Survey(None, 'unread')
    row, top = found[0]
    disk = next((d for d in disks if d['dev'] == (top.get('kname') or top.get('name'))), None)
    if disk is None:
        return Survey(None, 'unread')
    layout, filesystem, used = layout_of(ctx, row, disk, len(found), tree)
    way, why = way_of(layout)
    if way is None:
        return Survey(None, why)
    if way == COPY:
        return copy_survey(ctx, row, disk)
    size, part_size, need = sizes(ctx, way, row, filesystem, used)
    half = half_of(ctx, row['path'])
    member = mirror_add.member_name(disk['by_id'], half, ctx.dev)
    if member is None or not size:
        return Survey(None, 'unread')
    return Survey(
        way=way,
        why=None,
        path=row['path'],
        member=member,
        filesystem=filesystem or 0,
        disk_size=disk['size_bytes'],
        need=need,
        part_size=part_size,
        seconds=int(size * (BALANCE_PASSES if way == BTRFS else 1) / SPEED),
    )


def array_room(*disk_sizes):
    """The bytes each half of the mirror holds when it is made anew on disks of these sizes: as much
    as fits on the smallest, less the room NekoServer leaves unused on every drive it prepares, so a
    drive sold as the same size can replace either. Whole MiB."""
    return (min(disk_sizes) - SPARE_END) // MIB * MIB


def copy_survey(ctx, row, disk):
    """The Survey of a media drive whose files move to the new drive first. The mirror is no bigger
    than this drive, so its files must fit in a little less than it has now."""
    used, room = ctx.media.used(), array_room(disk['size_bytes'])
    member = mirror_add.member_name(disk['by_id'], row['path'], ctx.dev)
    if member is None or room <= 0:
        return Survey(None, 'unread')
    if used * MARGIN > room:
        return Survey(None, 'no_room', short=int(used - room / MARGIN))
    return Survey(
        way=COPY,
        why=None,
        path=row['path'],
        member=member,
        disk_size=disk['size_bytes'],
        need=int(used * MARGIN) + SPARE_END,
        seconds=int(used / SPEED),
        used=used,
        disk=disk,
    )


def layout_of(ctx, row, disk, drives, tree):
    """(Layout, the filesystem's size, the bytes used) of the media drive. Only what the way
    could need is asked: no program runs for a drive that is refused by its place alone."""
    apps = (ctx.config.get('storage') or {}).get('data_ssd') or {}
    layout = Layout(
        shared=disk['system']
        or bool(ctx.media.record.get('folder'))
        or any(found == disk['dev'] for found in disks_of(tree, apps.get('uuid'))),
        kind=row.get('type') or '',
        drives=drives,
        fstype=row.get('fstype') or '',
    )
    if why_not_this_drive(layout):
        return layout, None, None
    layout = layout._replace(failing=failing(ctx.run, disk['path']) or ctx.media_failing())
    if layout.kind in ARRAYS:
        slots = mirror_add.number(Path(ctx.sys_block) / Path(row['path']).name / 'md' / 'raid_disks')
        return layout._replace(drives=slots or 2, program=ctx.has_md()), None, None
    if layout.fstype == 'btrfs':
        free, used, _profiles = btrfs_usage(ctx.run, ctx.media.mount)
        errors = btrfs_errors(ctx.run, ctx.media.mount)
        return layout._replace(program=ctx.has('btrfs'), unallocated=free, errors=errors), None, used
    filesystem, clean = filesystem_end(ctx.run, layout.fstype, row['path'])
    whole = device_size(ctx.run, row['path'])
    spare = whole - filesystem if whole and filesystem else None
    alone = mirror_add.holds_only(disk, ctx.media.record.get('uuid'))
    return layout._replace(program=ctx.has_md(), spare=spare, clean=clean, alone=alone), filesystem, None


def disks_of(tree, uuid):
    return {top.get('kname') or top.get('name') for _row, top in holding(tree, uuid)} if uuid else set()


def component(filesystem):
    """The bytes each half of the mirror holds: the filesystem, rounded up to whole MiB, so a
    second drive a little smaller than the first still fits."""
    return -(-filesystem // MIB) * MIB


def sizes(ctx, way, row, filesystem, used):
    """(the bytes the copy goes through, the size of the new drive's partition, the bytes the new
    drive must have). A Btrfs filesystem takes a smaller partition too: all the drive has."""
    if way == BTRFS:
        return used, device_size(ctx.run, row['path']) or 0, int((used or 0) * BTRFS_ROOM) + PARTITION_START
    if way == JOIN:
        kib = mirror_add.number(Path(ctx.sys_block) / Path(row['path']).name / 'md' / 'component_size')
        size = (kib or 0) * 1024
    else:
        size = component(filesystem)
    part_size = size + mirror_add.END_ROOM  # md's notes come after the data
    return size, part_size, PARTITION_START + part_size + MIB  # and after it GPT's second table


def half_of(ctx, path):
    """The partition or disk under an array of one drive; anything else is its own half."""
    md = Path(ctx.sys_block) / Path(path).name / 'md'
    members = mirror_add.md_members(md) if md.is_dir() else []
    return f'/dev/{members[0][0]}' if members else path


# ---- the second drive -----------------------------------------------------------------------

STICK = 'Sticks and cards wear out quickly. Use a drive.'
SLOW_USB = 'This drive is on a slow USB socket. Use a blue one (USB 3).'
DAMAGED = 'This new drive reports damage already. Use another one.'
# Said beside a drive that can be used.
ON_USB = (
    'A drive on a USB cable works, but if its plug comes loose the second copy is behind until it has caught up. A '
    'drive inside the server is better.'
)
HEALTH_HIDDEN = 'NekoServer cannot read the health of this drive through its USB case, so it cannot check it first.'
SSD_BESIDE_HDD = 'It works at the speed of the hard drive beside it.'
SIZES_DIFFER = 'The new drive has {new} and the Media drive {old}. Together they hold {both}. The rest of the bigger drive stays unused.'
# Two drives sold as the same size differ by less than this.
SAME_SIZE = 0.01


def drive_problem(ctx, disk, need):
    """Why the disk (a storage_jobs.describe row) cannot be the second drive, in words, or None:
    the one list of refusals first, then what only matters for a mirror."""
    refused = ctx.refusal(disk, need)
    if refused:
        return refused['words']
    place = Path(ctx.sys_block) / disk['dev']
    if disk['dev'].startswith('mmcblk') or (disk['tran'] == 'usb' and mirror_add.line(place / 'removable') == '1'):
        return STICK
    speed = usb_speed(place) if disk['tran'] == 'usb' else None
    if speed is not None and speed < USB_3:
        return SLOW_USB
    return DAMAGED if failing(ctx.run, disk['path']) else None


def usb_speed(place):
    """The speed (Mbit/s) of the USB socket a disk is on, or None: the nearest folder above
    the disk in /sys that says one."""
    for folder in Path(os.path.realpath(place)).parents:
        speed = mirror_add.line(folder / 'speed')
        if speed:
            return float(speed) if speed.replace('.', '', 1).isdecimal() else None
    return None


def drive_notes(ctx, disk, seen, media_disk):
    """What to know about a disk that can be the second drive, one sentence each."""
    spins = [
        mirror_add.line(Path(ctx.sys_block) / dev / 'queue' / 'rotational') == '1' for dev in (disk['dev'], media_disk)
    ]
    old, new = seen.disk_size, disk['size_bytes']
    notes = [ON_USB] if disk['tran'] == 'usb' else []
    if notes and health(ctx.run, disk['path']) is None:
        notes.append(HEALTH_HIDDEN)
    if spins == [False, True]:
        notes.append(SSD_BESIDE_HDD)
    if abs(new - old) > old * SAME_SIZE:
        notes.append(filled(SIZES_DIFFER, new=size_words(new), old=size_words(old), both=size_words(min(new, old))))
    return notes


# The disks nobody would think of as the second drive: what the server runs from and uses.
NOT_LISTED = ('system', 'role')


def offer(ctx, tree, disks):
    """look.json's `protect`: whether the media drive can get a second one, how, and which disks
    can be it, and `half` when its files moved to a new drive and the old one can join
    (mirror_copy.half_done). None when there is nothing to say (it is on two drives already)."""
    import mirror_copy

    seen = survey(ctx, tree, disks)
    if seen.why == ALREADY:
        return None
    half = mirror_copy.half_done(ctx, disks)
    if seen.way is None:
        return {'way': None, 'why_not': why_words(seen.why, seen.short), 'disks': [], 'half': half}
    media_disk = mirror_add.disk_of(Path(half_of(ctx, seen.path)).name)
    rows = []
    for disk in disks:
        refused = ctx.refusal(disk, seen.need)
        if refused and refused['code'] in NOT_LISTED:
            continue
        words = drive_problem(ctx, disk, seen.need)
        rows.append(
            {
                'by_id': disk['by_id'],
                'ok': words is None,
                'words': words,
                'notes': [] if words else drive_notes(ctx, disk, seen, media_disk),
            }
        )
    return {
        'way': seen.way,
        'why_not': None,
        'min_bytes': seen.need,
        'seconds': seen.seconds,
        'copy': mirror_copy.times(seen) if seen.way == COPY else None,
        'disks': rows,
        'half': half,
    }


# ---- the new drive's own test -----------------------------------------------------------------

TEST_GOOD, TEST_HAS_ERRORS, TEST_NOT_DONE, TEST_UNREAD = 'good', 'errors', 'not_done', 'unread'
TEST_LOOK = 15  # seconds between two looks at the test
TEST_LOOKS = 60  # a short test takes about two minutes; no drive takes this long
# smartctl's exit code: these bits say that the drive did not take the command.
SMART_NO_ANSWER = 0b111
# What a drive's log says of a test: 0 is good, and these are a test that runs or that ended without
# a verdict (SATA, whose status byte has it in its upper half, and SAS alike; NVMe). Anything else
# is an error found.
RUNNING, CUT_SHORT, NVME_CUT_SHORT = 15, (1, 2), (1, 2, 3, 4, 8, 9)
TEST_CUT_SHORT = (
    "The new drive did not finish its own test, so NekoServer does not use it yet. Check the drive's cable and "
    'power, then try again.'
)


def test_code(shown):
    """(the code of the last test, the codes that are no verdict) of smartctl's JSON."""
    if 'nvme_self_test_log' in shown:
        log = shown['nvme_self_test_log']
        if log['current_self_test_operation']['value']:
            return RUNNING, NVME_CUT_SHORT
        return log['table'][0]['self_test_result']['value'], NVME_CUT_SHORT
    if 'scsi_self_test_0' in shown:
        return shown['scsi_self_test_0']['result']['value'], CUT_SHORT
    return shown['ata_smart_data']['self_test']['status']['value'] >> 4, CUT_SHORT


def self_test_state(said):
    """What a drive's log of its tests (smartctl's JSON) says of the last one: one of the TEST_
    words, or None while it runs."""
    try:
        code, cut_short = test_code(json.loads(said))
    except (ValueError, KeyError, TypeError, IndexError):
        return TEST_UNREAD
    if code == RUNNING:
        return None
    if code in cut_short:
        return TEST_NOT_DONE
    return TEST_HAS_ERRORS if code else TEST_GOOD


def untrusted(ctx, path, words=(DAMAGED, TEST_CUT_SHORT)):
    """Why a drive may not be trusted with the files (one of `words`: damaged, not tested), or None:
    its health check, then its own short test, which takes about two minutes. A drive that does not
    take the test, or keeps no log of it that can be read (many USB cases), is not refused: the page
    said before the start that its health is hidden."""
    damaged, not_tested = words
    ctx.progress('self_test')
    if failing(ctx.run, path):
        return damaged
    if ctx.run(['smartctl', '--test=short', path])[0] & SMART_NO_ANSWER:
        return None
    state = None  # still running after the last look: not done either
    for _ in range(TEST_LOOKS):
        ctx.sleep(TEST_LOOK)
        state = self_test_state(ctx.run(['smartctl', '--json', '--capabilities', '--log=selftest', path])[1])
        if state is not None:
            break
    if state in (TEST_GOOD, TEST_UNREAD):
        return None
    return damaged if state == TEST_HAS_ERRORS else not_tested


# ---- the job --------------------------------------------------------------------------------

DONE = (
    'Your films and backups are now on two drives. If one of them fails, everything goes on working, and NekoServer '
    'tells you which one to replace. This does not replace your backups: a file you delete is deleted on both drives. '
    'Keep your backups on other drives, such as the weekly USB copy.'
)
NOT_FOUND_AGAIN = (
    'The new drive was erased, but your server could not find it again by its name. The Media drive was not changed. '
    'Restart your server, then try again.'
)
STAYS = 'Your files are on the Media drive as before, and your apps use it. The new drive was erased.'
NOT_TAKEN = 'The new drive could not be added. ' + STAYS
# md's first copy ended without a whole mirror: the mirror's own card on the page goes on from here.
NEW_DRIVE_GONE = (
    'The new drive stopped answering while the second copy was made. Your files are safe on the Media drive, and your '
    'apps go on using it, but there is no second copy yet.'
)
NEW_DRIVE_GONE_ADVICE = (
    "Check the new drive's cable and power. This page now shows the mirror under \"A mirror lost a drive\": add the "
    'drive again there, or another one. If this page then says that the drive holds part of a RAID array, RECOVERY.md '
    'says how to add it again, under "The second copy stopped half way".'
)
BALANCE_STOPPED = (
    'The second copy could not be finished. Your files are safe, and your apps go on using them, but they are not '
    'protected yet.'
)
BALANCE_STOPPED_ADVICE = (
    'Check that both drives are connected, then press Retry: the copy goes on where it stopped. If the new drive is '
    'broken, press Cancel this change. RECOVERY.md says what to do then, under "The second copy stopped half way".'
)
WAITS_FOR_DRIVE = (
    'The second copy waits, because the Media drive is not connected. It holds the only whole copy of your files, so '
    'plug it in (the same drive), then restart your server.'
)
APPS_NOT_STARTED = ' {apps} did not start again. Restart your server to start them.'


def said(state, message, advice=None, promise=None):
    """The fields of result.json."""
    return {'state': state, 'message': message, 'advice': advice, **({'promise': promise} if promise else {})}


def last_line(output):
    return (output.strip().splitlines() or [''])[-1][:300]


def do(ctx, argv):
    """The command run, or Stopped with its last words."""
    rc, output = ctx.run(argv)
    if rc != 0:
        raise Stopped(last_line(output) or f'{argv[0]} stopped with exit code {rc}')
    return output


class Filled(NamedTuple):
    """What is said of the drive that is filled when it does not end well."""

    not_taken: str  # the mirror did not take it
    gone: str  # it stopped answering before it held everything
    advice: str


NEW_DRIVE = Filled(NOT_TAKEN, NEW_DRIVE_GONE, NEW_DRIVE_GONE_ADVICE)


def run_job(disk, ctx, tree, disks):
    """The job from the page. `disk`: the row of the new drive, checked against the page and the
    words typed (storage_jobs.confirmed_disk). Returns result.json's fields."""
    seen = survey(ctx, tree, disks)
    if seen.way is None:
        two = seen.why == ALREADY
        words = 'The Media drive is on more than one drive already.' if two else why_words(seen.why, seen.short)
        return said('failed', words, promise='nothing_changed')
    problem = drive_problem(ctx, disk, seen.need)
    if problem:
        return said('failed', problem, promise='nothing_erased')
    if ctx.away(ctx.media.mount):
        return said('failed', 'The Media drive is not connected. Plug it in, then try again.', promise='nothing_erased')
    problem = untrusted(ctx, disk['path'])
    if problem:
        return said('failed', problem, promise='nothing_erased')
    if seen.way == COPY:
        import mirror_copy

        return mirror_copy.moved_over(disk, seen, ctx)
    ctx.journal('erase', False, {'way': seen.way, 'old': seen.member, 'disk': ctx.identity(disk)})
    ctx.progress('erase')
    target, member, refused = mirror_add.erased_member(
        ctx.identity(disk),
        ctx,
        NOT_FOUND_AGAIN,
        layout='mirror_second',
        part_size=seen.part_size,
        minimum_bytes=seen.need,
    )
    if refused:
        return refused
    half = {'new': member}
    stopped = None
    if seen.way == BTRFS:
        stopped = pool_of_two(target, half, ctx)
    elif seen.way == MD:
        stopped = mirror_of_one(seen, half, ctx)
    else:
        ctx.journal('copy', True, half)
    if stopped:
        return stopped
    ctx.let_go()
    return copied(ctx, ctx.noted())


def pool_of_two(target, half, ctx):
    """The new drive added to the Btrfs filesystem: the fields of a result when it was not. The
    journal's commit point follows at once, and the balance after it."""
    ctx.journal('add', False, half)
    ctx.progress('add')
    rc, output = ctx.run(['btrfs', 'device', 'add', target, ctx.media.mount])
    if rc != 0:
        ctx.clear()
        return said('failed', NOT_TAKEN, last_line(output) or None)
    ctx.journal('copy', True)
    return None


# ---- ext4 and XFS: a mirror of one drive ------------------------------------------------------


def mirror_of_one(seen, half, ctx):
    """The apps paused, the media drive made a mirror of one drive, and the apps started again:
    the fields of a result when it could not be, with the drive as it was."""
    stopped = []

    def noted(units):
        stopped[:] = units
        ctx.journal('pause', False, {**half, 'stopped': units})

    noted([])
    ctx.progress('pause')
    try:
        ctx.stop_apps(noted)
        marked(seen, ctx)
    except TROUBLE as error:
        return unmarked_and_said(ctx, stopped, error)
    ctx.journal('copy', True)
    ctx.progress('start')
    ctx.journal('copy', True, {'stopped': ctx.start_apps(stopped)})
    return None


def marked(seen, ctx):
    """md's notes written into the unused end of the media drive's partition, and the drive
    opened again through the array. Raises when anything is not exactly as expected."""
    names = ctx.media.names()
    ctx.journal('mark', False)
    ctx.progress('mark')
    inside = ctx.media.close()
    ctx.journal('mark', False, {'inside': inside})
    # Read again now that it is closed: it may have been made bigger since the page was shown.
    fstype = ctx.media.record['fstype']
    filesystem, clean = filesystem_end(ctx.run, fstype, seen.path)
    whole = device_size(ctx.run, seen.path) or 0
    if filesystem != seen.filesystem or not clean or whole - filesystem < END_NEEDED:
        raise Stopped('The Media drive is no longer laid out as it was')
    do(ctx, one_drive_command(seen.path, component(filesystem)))
    settled(ctx, seen.path)
    array = array_of(seen.member, ctx)
    if array is None:
        raise Stopped('The mirror did not start')
    if (device_size(ctx.run, array['dev']) or 0) < filesystem:
        raise Stopped('The mirror is smaller than what the Media drive holds')
    checked_for_reading(array['dev'], names, ctx)
    ctx.media.open(inside)
    if not ctx.media.is_open() or ctx.media.source() != array['dev']:
        raise Stopped('The Media drive did not open again through the mirror')


def one_drive_command(part, size):
    """mdadm's command for a mirror of the one drive `part`, `size` bytes of it: the notes at the
    partition's end (metadata 1.0). It never names a second drive."""
    return ['mdadm', '--create', ARRAY_NAME, '--run', '--force', '--level=1', '--raid-devices=1'] + [
        '--metadata=1.0',
        '--bitmap=internal',
        f'--size={size // 1024}',
        part,
    ]


def settled(ctx, part):
    """Linux looked at the partition again (an array's member now, or a plain filesystem)."""
    ctx.run(['udevadm', 'trigger', '--action=change', f'--name-match={part}'])
    do(ctx, ['udevadm', 'settle', '--timeout=60'])


def checked_for_reading(device, names, ctx):
    """The filesystem opened through the array for reading only, with the folders it had."""
    folder = ctx.check_folder
    Path(folder).mkdir(mode=0o700, parents=True, exist_ok=True)
    do(ctx, ['mount', '-o', 'ro', device, folder])
    try:
        same = sorted(os.listdir(folder)) == names
    finally:
        do(ctx, ['umount', folder])
    if not same:
        raise Stopped('The Media drive does not show the same folders through the mirror')


def array_of(member, ctx):
    """The array that holds the drive with the stable name `member`, or None."""
    kname = mirror_add.resolve(ctx.dev, member)
    return mirror_add.array_with(ctx.sys_block, kname) if kname else None


def unmarked(member, inside, ctx):
    """The media drive as it was before its mirror of one drive: the array stopped, md's notes
    taken out of the unused end, and the drive open. The same when done twice; it never takes
    an array with two drives apart. Raises when the drive could not be opened."""
    kname = mirror_add.resolve(ctx.dev, member)
    if kname is None:
        raise Stopped('The Media drive is not connected')
    part, array = f'/dev/{kname}', array_of(member, ctx)
    if array and len(mirror_add.md_members(Path(ctx.sys_block) / Path(array['dev']).name / 'md')) != 1:
        raise Stopped('The Media drive is part of a mirror of two drives')
    if array:
        if ctx.media.is_open():
            inside = ctx.media.close()
        do(ctx, ['mdadm', '--stop', array['dev']])
    # Its notes are looked for even without an array: the power may have failed between the two.
    if ctx.run(['mdadm', '--examine', part])[0] == 0:
        do(ctx, ['mdadm', '--zero-superblock', part])
    settled(ctx, part)
    if not ctx.media.is_open():
        ctx.media.open(inside)
    if not ctx.media.is_open():
        raise Stopped('The Media drive did not open again')


def unmarked_and_said(ctx, stopped, error):
    """The end of a mirror of one drive that could not be made (`error`): the drive put back as
    it was and the apps started. Kept in the journal when that does not work either."""
    undo = ctx.noted()
    why = 'NekoServer could not turn the Media drive into a mirror. '
    try:
        if undo['phase'] == 'mark':
            unmarked(undo['old'], undo.get('inside') or [], ctx)
    except TROUBLE as again:
        return said(
            'failed',
            why + 'It could not open the drive again either, so your apps stay stopped. Your files are safe on it.',
            filled('Restart your server, which opens the drive again. Technical detail: {why}', why=str(again)),
        )
    not_started = ctx.start_apps(stopped)
    ctx.clear()
    apps = filled(APPS_NOT_STARTED, apps=listed(not_started)) if not_started else ''
    return said('failed', why + STAYS + apps, filled('Technical detail: {why}', why=str(error)))


# ---- the copy, followed to its end ------------------------------------------------------------


class Pace:
    """How fast the copy goes, measured from this run's first look: the seconds left are said only
    once MEASURED_AFTER of them were seen."""

    def __init__(self, clock):
        self.clock, self.began, self.first = clock, None, 0

    def of(self, done, total):
        """progress' counts for `done` of `total` (bytes, or percent of 100)."""
        now = self.clock()
        if self.began is None or done < self.first:
            self.began, self.first = now, done
        passed, copied_now = now - self.began, done - self.first
        if passed < MEASURED_AFTER or copied_now <= 0:
            return {}
        return {'seconds_left': int((total - done) * passed / copied_now), 'speed': copied_now / passed}

    def counts(self, done, total):
        """progress' counts for bytes, and whether the drive writes slowly."""
        found = self.of(done, total)
        slow = 0 < found.pop('speed', SLOW) < SLOW
        return {'bytes_done': done, 'bytes_total': total, 'slow': slow, **found}


def copied(ctx, undo):
    """The second copy followed until it is whole or cannot be: the fields of the result."""
    if undo['way'] == BTRFS:
        return balanced(ctx)
    return joined(ctx, undo)


def joined(ctx, undo, words=NEW_DRIVE):
    """The drive undo['new'] in the array of the drive the files are on (undo['old']), and md's copy
    onto it followed. `words`: what is said of it when it does not end well."""
    array = array_of(undo['old'], ctx)
    try:
        if not mirror_add.is_member(array, undo['new'], ctx):
            kname = mirror_add.resolve(ctx.dev, undo['new'])
            if kname is None:
                raise Stopped('The new drive is not connected')
            added(array['dev'], f'/dev/{kname}', ctx)
        if slots(array, ctx) < 2:
            do(ctx, ['mdadm', '--grow', array['dev'], '--raid-devices=2'])
    except Stopped as error:
        ctx.clear()
        return said('failed', words.not_taken + not_started_words(undo), str(error))
    whole = md_followed(array, undo['new'], ctx)
    ctx.clear()
    if whole:
        return said('done', DONE + not_started_words(undo))
    return said('failed', words.gone + not_started_words(undo), words.advice)


def added(array, part, ctx):
    """The new drive given to the array. A start without it leaves notes of an older state on it,
    which md may not take back: they are taken off (it is the drive this job erased), and md then
    fills it from its beginning."""
    if ctx.run(['mdadm', array, '--add', part])[0] != 0:
        ctx.run(['mdadm', '--zero-superblock', part])
        do(ctx, ['mdadm', array, '--add', part])


def not_started_words(undo):
    return filled(APPS_NOT_STARTED, apps=listed(undo['stopped'])) if undo.get('stopped') else ''


def md_folder(array, ctx):
    return Path(ctx.sys_block) / Path(array['dev']).name / 'md'


def slots(array, ctx):
    """How many drives the array has places for. While it is given one more, md says "2 (1)"."""
    return int((mirror_add.line(md_folder(array, ctx) / 'raid_disks') or '0').split()[0])


def in_sync(md):
    """Whether the array has two drives, none missing, and each holds everything."""
    states = [(mirror_add.line(dev / 'state') or '').split(',') for dev in md.glob('dev-*')]
    return (
        mirror_add.number(md / 'raid_disks') == 2
        and mirror_add.number(md / 'degraded') == 0
        and len(states) == 2
        and all('in_sync' in state for state in states)
    )


def md_followed(array, new, ctx):
    """Follow md's copy: True once both drives hold everything, False when the new drive failed,
    or when md copies nothing for QUIET_LOOKS looks in a row."""
    md, pace, quiet = md_folder(array, ctx), Pace(ctx.clock), 0
    while not in_sync(md):
        kname = mirror_add.resolve(ctx.dev, new)
        state = mirror_add.line(md / f'dev-{kname}' / 'state') or ''
        if 'faulty' in state.split(','):
            return False
        done, total = sectors(mirror_add.line(md / 'sync_completed'))
        quiet = 0 if total else quiet + 1
        if quiet > QUIET_LOOKS:
            return False
        if total:
            ctx.progress('second_copy', **pace.counts(done, total))
        ctx.sleep(LOOK_EVERY)
    return True


def sectors(completed):
    """md's sync_completed ("1234 / 5678", in sectors) as bytes; (0, 0) when nothing is copied."""
    found = re.fullmatch(r'(\d+) / (\d+)', completed or '')
    return (int(found[1]) * SECTOR, int(found[2]) * SECTOR) if found else (0, 0)


# One balance for every kind of piece: from its start, whatever is written anew is on both
# drives too, so no file is ever only on the new one. "soft" passes over what is done.
BALANCE = ('-dconvert=raid1,soft', '-mconvert=raid1,soft')


def on_both(profiles):
    """Whether every kind of piece Btrfs lists is on two drives."""
    return bool(profiles) and all(found == {'raid1'} for found in profiles.values())


def balance_left(output):
    """The percent a running balance still has to do, or None when none is running."""
    found = re.search(r'(\d+)% left', output)
    return int(found[1]) if found else None


def balanced(ctx):
    """The balance started, or found at work after a restart, and followed. Protected is said
    only when Btrfs lists nothing that is on one drive. The journal stays when it is not, so the
    page never shows a filesystem half converted as a whole mirror."""
    mount, pace, starts, output = ctx.media.mount, Pace(ctx.clock), 0, ''
    while True:
        _rc, status = ctx.run(['btrfs', 'balance', 'status', mount], timeout=mirror_add.STATUS_LIMIT)
        left = balance_left(status)
        if left is None:
            if on_both(btrfs_usage(ctx.run, mount)[2]):
                ctx.clear()
                return said('done', DONE)
            if starts >= BALANCE_STARTS:
                return said('failed', BALANCE_STOPPED, BALANCE_STOPPED_ADVICE + technical_detail(output))
            starts += 1
            if 'paused' in status:  # only a person pauses one; it holds up a new start
                ctx.run(['btrfs', 'balance', 'cancel', mount])
            _rc, output = ctx.run(['btrfs', 'balance', 'start', '--background', *BALANCE, mount])
        else:
            counts = pace.of(100 - left, 100)
            counts.pop('speed', None)
            ctx.progress('second_copy', percent=float(100 - left), **counts)
        ctx.sleep(LOOK_EVERY)


def technical_detail(output):
    line = last_line(output)
    return filled(' Technical detail: {line}', line=line) if line else ''


# ---- after a restart, Retry and Cancel this change ----------------------------------------------

UNDONE = 'The change stopped before the Media drive had a second drive, and NekoServer undid it.'
UNDONE_ERASED = UNDONE + ' The new drive may be erased already. To start again, press Add protection.'
STILL_CLOSED = (
    'The change stopped half way, and the Media drive could not be opened again. Your files are safe on it, and your '
    'apps stay stopped.'
)


def resume(journal, ctx):
    """A job cut off before its commit point, before any app starts: the fields of the result when
    it is undone, or None when what it had begun is whole, and it goes on (its journal is then
    committed). The table at the top of this file says which."""
    undo, phase = journal.get('undo') or {}, journal.get('phase')
    if undo.get('way') == COPY:
        import mirror_copy

        return mirror_copy.undone(undo, ctx)
    if phase == 'add' and mirror_add.is_member(ctx.media.pool(), undo.get('new'), ctx):
        ctx.journal('copy', True)
        return None
    try:
        if phase == 'mark' and marked_whole(undo, ctx):
            ctx.journal('copy', True, {'stopped': ctx.start_apps(undo.get('stopped') or [])})
            return None
        if phase == 'mark':
            unmarked(undo['old'], undo.get('inside') or [], ctx)
    except TROUBLE as error:
        return said(
            'failed',
            STILL_CLOSED,
            filled('Check that it is connected, then restart your server. Technical detail: {why}', why=str(error)),
        )
    ctx.start_apps(undo.get('stopped') or [])
    ctx.clear()
    return said('undone', UNDONE_ERASED)


def marked_whole(undo, ctx):
    """Whether the media drive is a whole mirror of one drive now, open through it (opened here
    when nothing is open in its place)."""
    array = array_of(undo['old'], ctx)
    if array is None or slots(array, ctx) != 1:
        return False
    if not ctx.media.is_open():
        ctx.media.open(undo.get('inside') or [])
    return ctx.media.is_open() and ctx.media.source() == array['dev']


def finish(journal, ctx):
    """The second copy a restart (or Retry) goes on with. The media drive holds the only whole copy,
    so it is waited for, and without it the journal stays."""
    undo = journal.get('undo') or {}
    if undo.get('way') == COPY:
        import mirror_copy

        return mirror_copy.move_finished(undo, ctx)
    if waited_for(undo, ctx):
        ctx.let_go()
        return copied(ctx, undo)
    return said('failed', WAITS_FOR_DRIVE)


def waited_for(undo, ctx):
    """Whether the media drive is open, and in its array, within the time a start may need."""
    for _ in range(mirror_add.OPEN_LOOKS):
        if ready(undo, ctx):
            return True
        ctx.sleep(30)
    return False


def ready(undo, ctx):
    return ctx.media.is_open() and (undo['way'] == BTRFS or array_of(undo['old'], ctx) is not None)


GIVEN_UP = 'NekoServer stopped trying to finish the change. Your files are on the Media drive and are not protected. '
GIVEN_UP_MD = GIVEN_UP + (
    'If both drives are connected, the second copy may still go on by itself, and this page shows it.'
)
GIVEN_UP_BTRFS = GIVEN_UP + (
    'The new drive is part of the Media drive already, so do not take it out or erase it. RECOVERY.md says how to '
    'finish, under "The second copy stopped half way".'
)


def give_up(journal, ctx):
    """Cancel this change: the words of its result. Before the commit point it is undone; after
    it, only the watching ends, because the new drive is in the mirror already."""
    if (journal.get('undo') or {}).get('way') == COPY and journal.get('committed'):
        import mirror_copy

        return mirror_copy.move_given_up(journal['undo'], ctx)
    if not journal.get('committed'):
        fields = resume(journal, ctx)
        if fields is not None:
            return fields['message']
    return GIVEN_UP_BTRFS if (journal.get('undo') or {}).get('way') == BTRFS else GIVEN_UP_MD


# ---- what storage_jobs hands over ---------------------------------------------------------------


class Media:
    """The media drive's folder: closed and opened as a drive move does it (migrate.py)."""

    def __init__(self, record, mount):
        self.record, self.mount = record, str(mount)

    def names(self):
        return sorted(os.listdir(self.mount))

    def used(self):
        """The bytes its files take."""
        import migrate

        return migrate.used_bytes(self.mount)

    def close(self):
        """Closed, with what was open inside its folder, which is returned."""
        import migrate

        return migrate.closed(self.mount)

    def open(self, inside):
        """Opened by its line in /etc/fstab, which names the filesystem and not the disk: the same
        line opens the drive alone and through its mirror."""
        import migrate

        migrate.run(['mount', self.mount], 120, check=False)
        migrate.mount_inside_again(self.mount, inside)

    def identity(self):
        import migrate

        return migrate.mounted_identity(self.mount)

    def is_open(self):
        return (self.identity() or ('',))[0] == self.record['uuid']

    def source(self):
        """The device open there now, by its kernel's name (/dev/md127)."""
        import migrate

        shown = migrate.run(['findmnt', '-n', '-o', 'SOURCE', '--mountpoint', self.mount], 30, check=False)
        lines = shown.stdout.split()
        return os.path.realpath(lines[-1]) if lines else None

    def pool(self):
        """The Btrfs filesystem, as mirror_add names a pool."""
        return {'kind': 'btrfs', 'id': f'btrfs-{self.record["uuid"]}'}


MD_START_TIMER = 'nekoserver-mirror-start.timer'


class Context(mirror_add.Context):
    """What the job is given: mirror_add's Context and, for the media drive, its folder (`media`),
    the settings, the one list of refusals, the apps' stop and start, and `noted`: what the journal
    holds, with its phase. `protection` and `moves` are mirror_copy.py's."""

    def __init__(
        self,
        media,
        config,
        refusal,
        stop_apps,
        start_apps,
        noted,
        media_failing=lambda: False,
        clock=time.monotonic,
        check_folder=CHECK_FOLDER,
        protection=None,
        moves=None,
        **shared,
    ):
        super().__init__(**shared)
        self.media, self.config, self.refusal = media, config, refusal
        self.stop_apps, self.start_apps, self.noted = stop_apps, start_apps, noted
        self.media_failing, self.clock, self.check_folder = media_failing, clock, check_folder
        self.protection, self.moves = protection, moves

    def has(self, program):
        return shutil.which(program) is not None

    def has_md(self):
        """mdadm, and NekoServer's timer that starts a mirror with a drive missing: without it a
        server that starts with one of the two drives would wait for the other for ever."""
        return self.has('mdadm') and self.run(['systemctl', 'is-enabled', '--quiet', MD_START_TIMER])[0] == 0

    @staticmethod
    def identity(disk):
        return {key: disk[key] for key in ('by_id', 'serial', 'size_bytes')}


def wants_mdadm(record):
    """Whether setup should install mdadm for a later Add protection: the media drive (its record in
    the settings) is an ext4 or XFS drive of its own. No other server gets the program, which
    changes how a computer starts."""
    return record.get('fstype') in ('ext4', 'xfs') and not (record.get('network') or record.get('folder'))
