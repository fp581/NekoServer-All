"""Job D of the Drives page: a mirror that lost a drive gets its
replacement from the dashboard.

storage_jobs.py runs it as root (`run` for the job, `resume` at boot, `offers` for its look)
and hands it its own two functions: `refusal(disk_row, minimum_bytes)` and `erase(by_id,
serial, size_bytes, layout, like, label)`. This file has no refusal list and writes no
partition table of its own: the drive is checked and laid out there, by the one entry point.

- mdadm: the drive laid out like a member that is still there (`like`), then `mdadm <md>
  --add <it>`. The rebuild runs on by itself (and on after a restart): the job ends once it
  has started, and the dashboard shows the array's "rebuilding x %".
- Btrfs: `btrfs replace start <missing devid> <it> <mount>`, waited for, then the balance
  RECOVERY.md names (mirrors anything written while the drive was missing). Btrfs copies
  with the pool open and the apps running, so this job never stops them nor holds back
  their start (apps.rs waits_for, storage_jobs.py retry). Its journal lasts only while a run
  follows the copy: a run that cannot follow it to its end lets go (Btrfs goes on by itself,
  the Drives page shows the pool rebuilding, and its words name the balance to run). A
  power cut during either: the next start (or Try again) follows it on, with the apps
  running; a start that finds the pool not open keeps the journal, HOLD_RUNS starts at most.
  While it follows the copy and the balance (hours), it does not hold the operation lock, so
  the nightly backups are not put off exactly while the pool has no second copy.

Commands are lists, never a shell. Tests give `run` and the /sys folder: no disk is touched.
"""

import os
import re
import time
from pathlib import Path

from neko_common import SHARED

FACTS = SHARED['storage_jobs']
# Each disk with its partitions inside it (/sys/class/block lists them side by side).
SYS_BLOCK = '/sys/block'
ARRAY = re.compile(r'(md)-([A-Za-z0-9_-]{1,64})|(btrfs)-([0-9a-fA-F-]{8,64})')
# md's sync_action: only an idle (or frozen) array takes a new member; recover, resync,
# repair, reshape, check, or a word not known yet, counts as at work (nothing offered).
MD_QUIET = ('idle', 'frozen')
# GPT keeps a copy of its table in the last 33 sectors of a disk, after every partition.
GPT_BACKUP = 33
# mdadm metadata 0.90 and 1.0 keep their superblock at the end of a member, past the data.
END_ROOM = 4 << 20
END_METADATA = ('0.90', '1.0')
# The longest a look at a Btrfs replace may take: a hung one never holds the job for ever.
STATUS_LIMIT = 120
# How many looks 10 s apart a replace may still say "Never started" after its start.
NEVER_LOOKS = 30
# How many tries (starts or "Try again") a Btrfs rebuild's journal may hold the page while
# its pool is not open.
HOLD_RUNS = 3
# How many looks 30 s apart the finish waits for its pool to open: at the start, the
# drive-return service opens a pool that misses a drive (mount -o degraded) only after
# its ordinary mount has failed, which is often after the finish has started.
OPEN_LOOKS = 10
# `btrfs replace status` words, in the order they are looked for, and the states that are over.
REPLACE_WORDS = (
    ('never started', 'never'),
    ('finished on', 'finished'),
    ('canceled on', 'canceled'),
    ('cancelled on', 'canceled'),
    ('suspended on', 'suspended'),
    ('% done', 'running'),
)
OVER = ('never', 'finished', 'canceled')
BALANCE_LATER = 'Then run the balance RECOVERY.md names ("A drive of a Btrfs pool failed"), so what was written meanwhile is on both drives too.'
# What a replace that is over, paused or unreadable left behind when the pool still misses a drive.
NOT_WHOLE = {
    'never': 'Btrfs did not start copying onto the new drive, so the pool itself was not changed. The new drive was erased; see RECOVERY.md, "A drive of a Btrfs pool failed".',
    'canceled': 'The copy onto the new drive was cancelled, so the pool still misses a drive. Add the new drive again from the Drives page.',
    'suspended': f'Btrfs paused the copy onto the new drive. Restart the server: Btrfs goes on with it when the pool opens, and the Drives page shows the pool rebuilding until it is done. {BALANCE_LATER}',
    'unknown': f'The copy onto the new drive could not be followed. Btrfs goes on with it by itself, and the Drives page shows the pool rebuilding until it is done. {BALANCE_LATER}',
    'finished': 'Btrfs says the copy ended, but the pool still misses a drive, so your data is not on two drives yet. See RECOVERY.md, "A drive of a Btrfs pool failed".',
}
# Kernel names and Btrfs's numbers are ASCII digits (str.isdigit() also takes "²").
DIGITS = '0123456789'


def line(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def number(path):
    try:
        return int(line(path) or '')
    except ValueError:
        return None


# ---- what a mirror needs ---------------------------------------------------------------


def md_array(sys_block, name):
    """An mdadm array as /sys says it: degraded or not, a member still there (`like`, the
    layout the new drive copies), and the room the new drive needs."""
    md = Path(sys_block) / name / 'md'
    if not md.is_dir():
        return None
    action = line(md / 'sync_action') or 'idle'
    members = md_members(md)
    component = number(md / 'component_size')  # KiB each member holds
    need = None
    like = None
    if members and component:
        kname, offset = members[0]
        like = f'/dev/{kname}'
        need = md_need(sys_block, md, kname, offset, component)
    return {
        'id': f'md-{name}',
        'kind': 'md',
        'dev': f'/dev/{name}',
        'degraded': (number(md / 'degraded') or 0) > 0,
        'rebuilding': action not in MD_QUIET,
        'like': like,
        'min_bytes': need,
    }


def array_with(sys_block, kname):
    """The mdadm array (md_array) that holds the partition or disk `kname`, or None."""
    for held in sorted(Path(sys_block).glob(f'md*/md/dev-{kname}')):
        return md_array(sys_block, held.parents[1].name)
    return None


# A partition no bigger than this is a computer's own (EFI, Windows' reserved one), not files.
SMALL_PARTITION = 2**30


def holds_only(disk, uuid):
    """Whether the filesystem `uuid` is all a disk (a storage_jobs.describe row) holds, small
    partitions of a computer's own aside: erasing the disk then loses nothing but that one."""
    found = disk['filesystems']
    others = [f for f in found if f.get('uuid') != uuid and not 0 < int(f.get('size') or 0) <= SMALL_PARTITION]
    return not others and any(f.get('uuid') == uuid for f in found)


def md_members(md):
    """The members still working: (kernel name, data offset in sectors)."""
    members = []
    for dev in sorted(md.glob('dev-*')):
        if 'faulty' in (line(dev / 'state') or ''):
            continue
        members.append((dev.name[len('dev-') :], number(dev / 'offset') or 0))
    return members


def disk_of(kname):
    """The disk a partition's kernel name belongs to: sdb1 → sdb, nvme0n1p2 → nvme0n1,
    mmcblk0p1 → mmcblk0 (the "p" only after a digit, so sdp1 → sdp). Plain string steps, no
    regular expression: a name read from /sys never costs more than one pass."""
    base = kname.rstrip(DIGITS)
    if base == kname:
        return kname
    if base.endswith('p') and len(base) > 1 and base[-2] in DIGITS:
        return base[:-1]
    return base


def percent_done(said):
    """The x of "x% done" in a replace status, or None."""
    end = said.find('% done')
    if end < 0:
        return None
    start = end
    while start > 0 and said[start - 1] in DIGITS + '.':
        start -= 1
    try:
        return float(said[start:end])
    except ValueError:
        return None


def md_need(sys_block, md, kname, offset, component):
    """The bytes a new member needs, laid out like the member `kname`."""
    partition = Path(sys_block) / disk_of(kname) / kname
    start = number(partition / 'start') if partition.is_dir() else None
    if start is not None:
        # A partition: the new drive gets one of the same size at the same place, and room
        # for GPT's copy after it; never more than the member's own disk holds, so a disk of
        # the same size always fits.
        end = start + (number(partition / 'size') or 0) + GPT_BACKUP
        return min(end, number(partition.parent / 'size') or end) * 512
    version = (line(md / 'metadata_version') or '').split(':')[-1]
    return offset * 512 + component * 1024 + (END_ROOM if version in END_METADATA else 0)


def btrfs_pool(run, uuid):
    """A Btrfs pool by its UUID: the missing device's number and size, a device still there,
    and where the pool is mounted (it must be, degraded, to be repaired)."""
    rc, said = run(['btrfs', 'filesystem', 'show', '--raw', uuid])
    if rc != 0:
        return None
    missing, present = None, None
    for found in re.finditer(r'devid\s+(\d+)\s+size\s+(\d+)\s+used\s+\d+\s+path\s+(.*)', said):
        devid, size, path = int(found[1]), int(found[2]), found[3].strip()
        if 'MISSING' in path or path.startswith('<missing'):
            missing = missing or (devid, size)
        elif path.startswith('/dev/'):
            present = present or path
    # Mounted degraded (as a replace needs it), btrfs-progs gives the missing device as
    # "size 0". btrfs replace refuses a new drive smaller than the lost one, so its real
    # size is read from the pool's own record of its devices (the chunk tree).
    if missing and missing[1] == 0 and present:
        rc, tree = run(['btrfs', 'inspect-internal', 'dump-tree', '-t', 'chunk', present])
        found = re.search(rf'devid {missing[0]} total_bytes (\d+)', tree) if rc == 0 else None
        missing = (missing[0], int(found[1]) if found else 0)
    rc, mounted = run(['findmnt', '-n', '-o', 'TARGET', '--source', f'UUID={uuid}'])
    mount = mounted.splitlines()[0].strip() if rc == 0 and mounted.strip() else None
    # A replace at work still lists the missing device until it ends: ask Btrfs itself.
    # Anything but a replace that is over (or never was) counts as at work.
    rebuilding = False
    if mount:
        rc, said = run(['btrfs', 'replace', 'status', '-1', mount], timeout=STATUS_LIMIT)
        rebuilding = replace_state(rc, said) not in OVER
    return {
        'id': f'btrfs-{uuid}',
        'kind': 'btrfs',
        'dev': None,
        'degraded': missing is not None,
        'rebuilding': rebuilding,
        'devid': missing[0] if missing else None,
        'like': present,
        'mount': mount,
        'min_bytes': missing[1] if missing else None,
    }


def find(array_id, run, sys_block):
    found = ARRAY.fullmatch(array_id or '')
    if not found:
        return None
    if found[1]:
        return md_array(sys_block, found[2])
    return btrfs_pool(run, found[4])


def degraded(run, sys_block):
    """The mirrors that lost a drive and are not being rebuilt."""
    return [a for a in arrays_now(run, sys_block) if a['degraded'] and not a['rebuilding']]


def arrays_now(run, sys_block):
    """Every mirror: mdadm's from /sys, Btrfs pools from `btrfs filesystem show`. One being
    rebuilt still counts as degraded until its new drive holds everything."""
    out = []
    for md in sorted(Path(sys_block).glob('md*')):
        array = md_array(sys_block, md.name)
        if array:
            out.append(array)
    rc, said = run(['btrfs', 'filesystem', 'show', '--raw'])
    if rc == 0:
        for uuid in re.findall(r'uuid:\s*([0-9a-fA-F-]{8,64})', said):
            pool = btrfs_pool(run, uuid)
            if pool:
                out.append(pool)
    return out


def offers(disks, arrays, refusal):
    """look.json's `mirror_offers`: for each mirror that lost a drive, which disks may be its
    replacement, by storage_jobs' one refusal function with the room the mirror needs."""
    out = {}
    for array in arrays:
        rows = []
        for disk in disks:
            refused = (
                refusal(disk, array['min_bytes'] or 0)
                if array['min_bytes']
                else {
                    'code': 'unknown',
                    'words': 'The mirror does not say how much room its drives need.',
                }
            )
            rows.append(
                {
                    'by_id': disk.get('by_id'),
                    'ok': refused is None,
                    'words': None if refused is None else refused['words'],
                }
            )
        out[array['id']] = rows
    return out


# ---- the job ------------------------------------------------------------------------------


def why_not(array):
    """Why this mirror takes no replacement now, or None."""
    if array is None:
        return 'That mirror is not on this server any more. Press Scan for drives.'
    if array['rebuilding']:
        return 'This mirror is already being rebuilt. Wait until the dashboard shows it healthy.'
    if not array['degraded']:
        return 'This mirror has all its drives, so it needs no replacement.'
    if not array['like'] or not array['min_bytes']:
        return 'No drive of this mirror is left to copy from. Its data cannot be rebuilt from the dashboard; see RECOVERY.md.'
    if array['kind'] == 'btrfs' and not array['mount']:
        return 'The pool is not open. Restart the server (it opens the pool on the drives left), then try again.'
    return None


def run_job(request, ctx):
    """The job from request.json. Returns result.json's fields (state, message, advice, and `promise`:
    the code of what the message promises, said after it by storage_jobs, or none)."""
    array = find(request.get('array'), ctx.run, ctx.sys_block)
    refused = why_not(array)
    if refused:
        return {'state': 'failed', 'message': refused, 'advice': None}
    gone = drive_gone(array, ctx)
    if gone:
        return {'state': 'failed', 'message': gone, 'promise': 'nothing_erased', 'advice': None}
    disk = request['disk']
    ctx.journal('erase', committed=False, undo={'disk': disk})
    ctx.progress('erase')
    target, member, failed = erased_member(
        disk, ctx, NOT_FOUND_AGAIN, layout='mirror_member', like=array['like'], minimum_bytes=array['min_bytes']
    )
    if failed:
        return failed
    gone = drive_gone(array, ctx)
    if gone:
        ctx.clear()
        return {
            'state': 'failed',
            'message': 'The new drive was erased, but the mirror itself was not changed. ' + gone,
            'advice': None,
        }
    ctx.journal('add', committed=False, undo={'disk': disk, 'member': member})
    ctx.progress('add')
    return add(array, target, member, ctx)


NOT_FOUND_AGAIN = (
    'The new drive was erased, but your server could not find it again by its name, so the mirror itself was not '
    'changed. Restart your server, then try again.'
)


def erased_member(disk, ctx, not_found_again, **layout):
    """The new drive erased and laid out (`layout`: storage_jobs.erase's own arguments): (its
    device, its stable name, None); or, when it was refused or not found again
    (`not_found_again`: the words for that), (None, None, the result's fields), the journal gone."""
    try:
        target = ctx.erase(disk['by_id'], disk['serial'], disk['size_bytes'], **layout)
    except ctx.refused as e:
        ctx.clear()
        # storage_jobs' refusal: its words, and the code of what they promise (its result says it).
        promise = getattr(e, 'promise', None)
        words = {'message': getattr(e, 'words', str(e)), **({'promise': promise} if promise else {})}
        return None, None, {'state': 'failed', **words, 'advice': None}
    # The new member by its stable name: kernel names change across a restart.
    member = member_name(disk['by_id'], target, ctx.dev)
    if member is None:
        # Without its stable name, a restart could not tell whether the add happened.
        ctx.clear()
        return None, None, {'state': 'failed', 'message': not_found_again, 'advice': None}
    return target, member, None


def mirror_folder(array, ctx):
    """Where the mirror is mounted (the drive the settings know it as): a Btrfs pool's
    mount, or where the md array's device is mounted; None when it is mounted nowhere."""
    if array.get('mount'):
        return array['mount']
    if not array.get('dev'):
        return None
    rc, said = ctx.run(['findmnt', '-n', '-o', 'TARGET', '--source', array['dev']])
    lines = said.splitlines() if rc == 0 else []
    return lines[0].strip() if lines and lines[0].strip() else None


def drive_gone(array, ctx):
    """Before the job starts and before each write to the mirror: the words that
    refuse it when the mirror's drive is away or another drive is mounted in its place;
    None when it is there (or the mirror is mounted nowhere, so no drive names it)."""
    folder = mirror_folder(array, ctx)
    found = folder and ctx.away(folder)
    if not found:
        return None
    said = (
        'The drive of this mirror ({folder}) is not connected. Plug it in (the same drive), then try again.'
        if found == 'missing'
        else 'A different drive is connected where the drive of this mirror ({folder}) should be. Plug in the drive '
        'that was set up, then try again.'
    )
    return said.format(folder=folder)


def resolve(dev, name):
    """The kernel name a /dev/disk/by-id name leads to now, or None."""
    if not name:
        return None
    try:
        return Path(os.readlink(Path(dev) / 'disk' / 'by-id' / name)).name
    except OSError:
        return None


def member_name(by_id, target, dev):
    """The by-id name of what erase laid out: the disk, or its partition ("-partN")."""
    disk = resolve(dev, by_id)
    name = Path(target).name
    if disk is None:
        return None
    if name == disk:
        return by_id
    found = re.fullmatch(re.escape(disk) + r'p?(\d+)', name)
    part = f'{by_id}-part{found[1]}' if found else None
    # Only a name resume can follow back to this very partition.
    return part if part and resolve(dev, part) == name else None


def add(array, target, member, ctx):
    if array['kind'] == 'md':
        rc, said = ctx.run(['mdadm', array['dev'], '--add', target])
        if rc != 0:
            ctx.clear()
            return {
                'state': 'failed',
                'message': 'The mirror did not take the new drive, so the mirror itself was not changed. The new drive was erased.',
                'advice': (said.strip().splitlines() or [''])[-1][:300] or None,
            }
        ctx.clear()
        return {
            'state': 'done',
            'message': 'The new drive is in the mirror, and your data is being copied onto it. The dashboard shows how far; keep the server on until it finishes (a restart in between is fine).',
            'advice': None,
        }
    rc, said = ctx.run(['btrfs', 'replace', 'start', str(array['devid']), target, array['mount']])
    if rc != 0:
        ctx.clear()
        return {
            'state': 'failed',
            'message': 'The pool did not take the new drive, so the pool itself was not changed. The new drive was erased.',
            'advice': (said.strip().splitlines() or [''])[-1][:300] or None,
        }
    ctx.journal('rebuild', committed=True, undo={'array': array['id'], 'member': member})
    ctx.let_go()
    return finish_btrfs(array, member, ctx)


def last_words(said):
    return (said.strip().splitlines() or [''])[-1][:300] or 'nothing'


def replace_state(rc, said):
    """What `btrfs replace status -1` says (btrfs-progs cmds/replace.c, one line per state):
    'never' ("Never started"), 'running' ("x% done"), 'finished' ("Started on ..., finished
    on ..."), 'canceled' ("..., canceled on ... at x%"), 'suspended' ("..., suspended on ...
    at x%"), or 'unknown' (no answer, or one not in that list)."""
    if rc != 0:
        return 'unknown'
    text = said.lower()
    for words, state in REPLACE_WORDS:
        if words in text:
            return state
    return 'unknown'


def wait_replace(array, ctx):
    """Follow Btrfs's replace until it is over: (its state, what Btrfs said).

    `btrfs replace start` without -B returns before the kernel has begun (or refused) the
    replace, so "Never started" right after it means "not yet", and a suspended one may go on
    by itself: only one that stays so for NEVER_LOOKS looks is taken as it is."""
    waits = 0
    while True:
        rc, said = ctx.run(['btrfs', 'replace', 'status', '-1', array['mount']], timeout=STATUS_LIMIT)
        state = replace_state(rc, said)
        if state == 'running':
            done = percent_done(said)
            if done is not None:
                ctx.progress('rebuild', percent=done)
        elif state in ('never', 'suspended') and waits < NEVER_LOOKS:
            waits += 1
        else:
            return state, said
        ctx.sleep(10)


def read_errors(said):
    """The uncorrectable read and write errors a finished replace reports (0 when not said)."""
    errors = 0
    for part in said.split(','):
        words = part.split()
        # ", N write errs, M uncorr. read errs" (plain string steps, no regular expression)
        if len(words) >= 2 and words[0].isdecimal() and words[1] in ('write', 'uncorr.'):
            errors += int(words[0])
    return errors


def healed(array, member, ctx):
    """Whether the pool now misses no device and holds the new one."""
    kname = resolve(ctx.dev, member)
    rc, said = ctx.run(['btrfs', 'filesystem', 'show', '--raw', array['id'][len('btrfs-') :]])
    return (
        kname is not None
        and rc == 0
        and 'missing' not in said.lower()
        and re.search(rf'path\s+/dev/{re.escape(kname)}\s*$', said, re.MULTILINE) is not None
    )


def finish_btrfs(array, member, ctx):
    """Wait for Btrfs's replace, then mirror what was written meanwhile (RECOVERY.md).
    Done only on the kernel's own "finished" and a pool that misses no device."""
    how, said = wait_replace(array, ctx)
    # Every state is over for this job: the journal goes, so nothing waits for it. A copy
    # Btrfs still makes goes on by itself, and the page shows the pool rebuilding.
    ctx.clear()
    # A pool whole again counts, whatever the replace record says: a cut after the replace
    # ended leaves no record at the next mount ("Never started").
    if not healed(array, member, ctx):
        return {'state': 'failed', 'message': NOT_WHOLE[how], 'advice': 'Btrfs said: ' + last_words(said)}
    ctx.progress('rebuild', percent=100.0)
    return balanced(array, read_errors(said), ctx)


def converted(mount, ctx):
    """The balance filters that bring what was written while a drive was missing back to
    the pool's own layout (RAID1C3, RAID6...), as `btrfs filesystem df` names it. ',soft'
    rewrites only the chunks that are not in it yet. RAID1 when the layout can not be read."""
    _rc, said = ctx.run(['btrfs', 'filesystem', 'df', mount])

    def kept(kind):
        found = re.findall(rf'^{kind}, (\w+):', said, re.MULTILINE)
        return next((p.lower() for p in found if p.lower() not in ('single', 'dup')), 'raid1')

    return [f'-dconvert={kept("Data")},soft', f'-mconvert={kept("Metadata")},soft']


def balanced(array, errors, ctx):
    """The balance after a replace, and the result it ends with."""
    rc, said = ctx.run(['btrfs', 'balance', 'start', *converted(array['mount'], ctx), array['mount']])
    if errors:
        return {
            'state': 'problem',
            'message': f'The new drive is in the pool, but {errors} pieces could not be read from the drive left, so some files may be damaged. Check the pool as RECOVERY.md says.',
            'advice': f'Run `sudo btrfs scrub start -B {array["mount"]}` to find which files.',
        }
    if rc != 0:
        return {
            'state': 'problem',
            'message': 'The new drive is in the pool. Mirroring what was written while the drive was missing did not finish; restart the server, then run the balance RECOVERY.md names.',
            'advice': last_words(said),
        }
    return {
        'state': 'done',
        'message': 'The new drive is in the pool and your data is on both drives again. Restart the server once, so the pool opens the ordinary way.',
        'advice': None,
    }


def resume(journal, ctx):
    """At boot, a job cut off by a power cut: before the add, nothing was changed in the
    mirror (undone); after it, the rebuild goes on by itself (resumed). A Btrfs rebuild cut
    off (committed, so storage_jobs calls `finish` itself) is finished the same way here."""
    request = journal.get('request') or {}
    undo = journal.get('undo') or {}
    phase = journal.get('phase')
    if phase == 'rebuild':
        return finish(journal, ctx)
    array = find(request.get('array'), ctx.run, ctx.sys_block)
    member = array is not None and is_member(array, undo.get('member'), ctx)
    ctx.clear()
    if member:
        return {
            'state': 'resumed',
            'message': 'The server stopped while the new drive was added. It is in the mirror, and the copy onto it goes on by itself; the dashboard shows how far.',
            'advice': None,
            'power_cut': True,
        }
    erased = phase == 'add'
    return {
        'state': 'undone',
        'message': 'Your server stopped before the new drive was added, so the mirror itself was not changed.'
        + (
            ' The new drive was erased; add it again from the Drives page.'
            if erased
            else ' Try again from the Drives page.'
        ),
        'advice': None,
        'power_cut': True,
    }


def finish(journal, ctx):
    """A Btrfs rebuild started before a restart: waited for and balanced. Nothing is erased
    and no replace is started. A pool not open is waited for (OPEN_LOOKS), then keeps the
    journal for the next start or "Try again", but for HOLD_RUNS of them at most: the page
    is never held for good (a replace still at work keeps the pool shown as rebuilding, so
    nothing is offered)."""
    undo = journal.get('undo') or {}
    array = find((journal.get('request') or {}).get('array'), ctx.run, ctx.sys_block)
    if array is None:
        # Btrfs lists no such pool: its drive is unplugged, so it waits too.
        gone = 'The drive of this pool is not connected. Plug it in (the same drive), then try again.'
    else:
        gone = drive_gone(array, ctx) if array['kind'] == 'btrfs' else None
    if gone:
        # It waits for the drive: the journal stays as it is, a start that finds
        # the drive away is not one of the HOLD_RUNS, and the next start finishes it.
        return {'state': 'failed', 'message': 'The copy onto the new drive waits. ' + gone, 'advice': None}
    for _ in range(OPEN_LOOKS if array['kind'] == 'btrfs' else 0):
        if array['mount']:
            break
        ctx.sleep(30)
        array = find(array['id'], ctx.run, ctx.sys_block) or array
    runs = undo.get('runs', 0) + 1
    if runs > HOLD_RUNS:
        ctx.clear()
        return {
            'state': 'failed',
            'message': f'The pool was not open in {HOLD_RUNS} tries, so the Drives page lets go of the copy onto the new drive. See RECOVERY.md, "A drive of a Btrfs pool failed".',
            'advice': 'Run `sudo btrfs replace status <the pool folder>` to see how it stands.',
        }
    ctx.journal('rebuild', committed=True, undo={**undo, 'runs': runs})
    if array is None or array['kind'] != 'btrfs' or not array['mount']:
        return {
            'state': 'failed',
            'message': 'The pool is not open, so the copy onto the new drive cannot be finished now. Press Retry on the Drives page; if the pool still does not open, see RECOVERY.md, "A drive of a Btrfs pool failed".',
            'advice': None,
        }
    ctx.let_go()
    return finish_btrfs(array, undo.get('member'), ctx)


def is_member(array, member, ctx):
    """Whether the new member (its by-id name) is in the mirror now."""
    kname = resolve(ctx.dev, member)
    if kname is None:
        return False
    if array['kind'] == 'md':
        return (Path(ctx.sys_block) / Path(array['dev']).name / 'md' / f'dev-{kname}').is_dir()
    rc, said = ctx.run(['btrfs', 'filesystem', 'show', '--raw', array['id'][len('btrfs-') :]])
    return rc == 0 and re.search(rf'path\s+/dev/{re.escape(kname)}\s*$', said, re.MULTILINE) is not None


class Context:
    """What the job is given by storage_jobs: its runner, its erase and the exception that
    erase raises, its journal, progress and clear (journal removed), the /sys and /dev
    folders, and a clock (tests give their own). `run(argv, timeout=None)` never uses a shell."""

    def __init__(
        self,
        run,
        erase,
        refused,
        journal,
        progress,
        clear,
        sys_block=SYS_BLOCK,
        dev='/dev',
        sleep=time.sleep,
        away=None,
        let_go=None,
    ):
        self.run = run
        # `let_go()`: called once a Btrfs rebuild is committed, before its hours of waiting;
        # storage_jobs lets go of the operation lock then (let_go_of_operation).
        self.let_go = let_go or (lambda: None)
        # `away(folder)`: None when the drive mounted at `folder` is there and the one
        # the settings name, else what is wrong ("missing", "other"); storage_jobs gives
        # neko_common.drive_away. Without one, nothing is checked.
        self.away = away or (lambda folder: None)
        self.refused = refused  # the exception storage_jobs' erase raises, in the person's words
        self.erase = erase
        self.journal = journal
        self.progress = progress
        self.clear = clear
        self.sys_block = sys_block
        self.dev = dev
        self.sleep = sleep
