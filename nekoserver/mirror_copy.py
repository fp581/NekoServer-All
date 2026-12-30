"""Add protection for a media drive that cannot become a mirror where it stands (mirror_make.COPY):
an ext4 or XFS drive whose filesystem reaches its end, as on almost every server set up before 2.1.

Three jobs of the Drives page, each run by storage_jobs.py as root with mirror_make.Context:

1. `moved_over` (Add protection): the new drive is erased and becomes a mirror of ONE drive
   (storage_jobs.erase, mirror_first), no bigger than the old drive can hold later. Then
   migrate.py's whole-drive move: copied while the apps run, the apps paused, the last changes
   copied, every file compared by checksum, and only then the switch. The old drive is only read.
2. A person looks around, for as long as they like. `gone_back` (Go back to the old drive) is
   migrate.py's own way back.
3. `second_yes` (Use the old drive as the second copy): the old drive is erased and joins. This is
   the one place where NekoServer erases a drive the family's files were on, so all of this must be
   true first (`not_ready`): protection.json names this very drive by its name, serial number, size
   and filesystem; the media drive is open from the new drive's array; the server passes its check;
   the new drive's health and its own short test are good; and the person typed the drive's words.
   It never starts by itself.

What each drive holds when the power fails at a phase of a job's journal:

| job          | phase | old drive           | new drive          | at the next start                    |
|--------------|-------|---------------------|--------------------|--------------------------------------|
| protect      | erase | everything, in use  | erased or half so  | undone: its mirror is taken apart    |
| protect      | move  | everything          | a part, or all     | migrate.py undoes it or finishes it  |
| protect_back | move  | everything until    | everything         | the same                             |
|              |       | the move            |                    |                                      |
| protect_join | erase | erased or half so   | everything, in use | not repeated: the page offers it anew|
| protect_join | copy  | a part              | everything, in use | goes on where it was                 |

protection.json outlives the jobs' journals: it is what remembers the two drives between the steps.
Without it no old drive is ever erased."""

import contextlib
import threading
import time
import uuid as uuids
from pathlib import Path
from typing import NamedTuple

import migrate
import mirror_add
from mirror_make import (
    COPY,
    LOOK_EVERY,
    MD,
    NOT_FOUND_AGAIN,
    SPEED,
    STAYS,
    TROUBLE,
    UNDONE_ERASED,
    Filled,
    Pace,
    Stopped,
    array_of,
    array_room,
    do,
    joined,
    said,
    settled,
    slots,
    untrusted,
    waited_for,
)
from neko_common import SHARED, atomic_json, ensure_directory, read_journal
from translatable import filled

FACTS = SHARED['storage_jobs']
DRIVE = 'media_hdd'  # migrate.py's name for the media drive
# The steps of protection.json: the files are on the new drive and the old one is as it was; the
# second yes was given, so the old drive may be erased; both drives hold everything. And a new
# drive whose try ended while it was not connected: its mirror of one drive is still to take apart.
MOVED, ERASING, WHOLE, LEFT = 'moved', 'erasing', 'whole', 'left'
# How long the record of a finished change is kept.
KEPT_SECONDS = FACTS['protection_kept_days'] * 86400
# Beside reading both drives once more, the pause holds the last changes, the switch and setup.
PAUSE_EXTRA = 15 * 60
# A copy longer than this can hold up the backups of more than one night.
ONE_NIGHT = 86400


# ---- what is remembered between the steps -------------------------------------------------------


class Protection:
    """protection.json: {way, step, old: {by_id, serial, size_bytes, uuid}, new: {the same, member,
    partuuid}, array_uuid, started_at, copied_at, joined_at}. The runtime reads it too
    (storage.rs, for the reminder and for backups that waited)."""

    def __init__(self, folder):
        self.path = Path(folder) / FACTS['protection']

    def read(self):
        return read_journal(self.path, FACTS['format'])

    def write(self, **fields):
        """These fields changed or added; the others stay."""
        ensure_directory(self.path.parent, 0o700)
        atomic_json(self.path, {**(self.read() or {}), 'format': FACTS['format'], **fields})

    def gone(self):
        self.path.unlink(missing_ok=True)


def half_record(ctx):
    """protection.json while the old drive may still join, or None. The settings must name the
    drives it names: a media drive moved again in a terminal since makes it worth nothing."""
    record = ctx.protection.read() if ctx.protection else None
    if not record or record.get('step') not in (MOVED, ERASING):
        return None
    media = ctx.media.record
    if media.get('uuid') != record['new']['uuid']:
        return None
    previous = (media.get('previous_drive') or {}).get('uuid')
    return record if record['step'] == ERASING or previous == record['old']['uuid'] else None


OLD_AWAY = 'The old drive is not connected. Connect it to finish, then press Scan for drives.'
OLD_CHANGED = 'The old drive no longer holds what the move left on it, so NekoServer does not erase it.'
NEW_AWAY = (
    'The Media drive is not connected. Plug it in (the same drive). If it does not work any more, go back to the old '
    'drive.'
)


def old_drive(record, disks):
    """The old drive among storage_jobs.describe's rows: the same name, serial number and size."""
    wanted = record['old']
    same = (d for d in disks if all(d[key] == wanted[key] for key in ('by_id', 'serial', 'size_bytes')))
    return next(same, None)


def old_refused(record, disk, ctx):
    """Why the old drive may not be erased, in words, or None: the one list of refusals, with the
    exception for exactly this drive; and it holds the files the move left, or nothing at all when
    an erase the person asked for was cut off."""
    if disk is None:
        return OLD_AWAY
    uuid = record['old']['uuid']
    begun = record['step'] == ERASING and not disk['filesystems']
    if not begun and not mirror_add.holds_only(disk, uuid):
        return OLD_CHANGED
    refused = ctx.refusal(disk, 0, released=uuid)
    return refused['words'] if refused else None


def half_done(ctx, disks):
    """look.json's protect.half: the old drive that can become the second copy, or be used again;
    None when nothing is half done."""
    record = half_record(ctx)
    if record is None:
        return None
    array = array_of(record['new']['member'], ctx)
    if array and slots(array, ctx) != 1:
        return None  # another drive became the second one
    disk = old_drive(record, disks)
    old = record['old']
    return {
        'by_id': old['by_id'],
        'serial': old['serial'],
        'size_bytes': old['size_bytes'],
        'model': old.get('model'),
        'why_not': NEW_AWAY if array is None else old_refused(record, disk, ctx),
        'can_go_back': disk is not None and mirror_add.holds_only(disk, old['uuid']),
        'moved_at': record['copied_at'],
        'seconds': int(array_room(old['size_bytes']) / SPEED),
    }


def times(seen):
    """What the confirmation says of the time (`seen`: the media drive's Survey), in seconds: the
    copy, the pause, the later joining; and the bytes copied. Every file is compared while the apps
    are paused, and both drives are read at once for that."""
    pause = seen.seconds + PAUSE_EXTRA
    return {
        'bytes': seen.used,
        'pause_seconds': pause,
        'join_seconds': int(array_room(seen.disk_size) / SPEED),
        'long': seen.seconds + pause > ONE_NIGHT,
    }


# ---- migrate.py's move, run by a job of the page ----------------------------------------------------


class Moves:
    """migrate.py's whole-drive move for the media drive, under the operation lock the job holds.
    `settings`: the file it reads and writes; `taken(config)`: called with what that file says
    afterwards, for the job's own settings and their other copies. `own`: the units the job needs;
    `umask`: held while setup runs. `places`: migrate.py's journal, staging folder and fstab."""

    def __init__(self, settings, taken, own=(), out=print, umask=contextlib.nullcontext, places=None):
        self.settings, self.taken, self.own, self.out, self.umask = settings, taken, own, out, umask
        self.journal, self.staging, self.fstab = places or (migrate.JOURNAL, migrate.STAGING, migrate.FSTAB)
        self.stopped_by, self.last_said = None, ''

    def heard(self, line):
        self.last_said = line
        self.out(line)

    def ran(self, work, *given):
        """One of migrate.py's own functions, with what stopped it kept."""
        page = migrate.ForThePage(self.own)
        with self.umask():
            work(self.settings, *given, page=page)
        self.stopped_by = page.stopped_by

    def onto(self, uuid):
        self.ran(migrate.move_held, DRIVE, uuid, self.heard, self.journal, self.staging, self.fstab)

    def back(self):
        self.ran(migrate.back_held, self.heard, self.journal, self.staging, self.fstab, DRIVE)

    def finish(self):
        """A move or a way back that stopped half way finished, or undone before its switch."""
        with self.umask():
            migrate.resume_held(self.settings, self.heard, self.journal, self.staging, self.fstab)

    def unfinished(self):
        return self.journal.exists()

    def media(self):
        """The media drive's record as the settings name it now."""
        _path, config = migrate.load_settings(self.settings)
        self.taken(config)
        return config['storage'][DRIVE]

    def forget_old(self):
        """The settings no longer name the old drive as the one to go back to."""
        path, config = migrate.load_settings(self.settings)
        migrate.set_drive(path, config, DRIVE, config['storage'][DRIVE])
        self.taken(config)

    def server_problem(self):
        """Why the server does not pass its check now, or None."""
        _path, config = migrate.load_settings(self.settings)
        return migrate.server_check(config, [])

    def step(self):
        """(the page's step, whether the files are being copied) of the move at work."""
        saved = migrate.read(self.journal) or {}
        phase = saved.get('phase')
        if saved.get('direction') == 'back' and phase in ('stopping', 'stopped'):
            return 'pause', False
        return STEPS.get(phase, 'copy_drive'), phase == 'copying'

    def copied(self):
        """The bytes on the new drive so far."""
        return migrate.used_bytes(self.staging) if self.staging.is_mount() else 0


# migrate.py's phases, as the page's steps (shared.json step_words).
STEPS = {
    'stopped': 'last_changes',
    'verifying': 'compare_drive',
    'switching': 'switch_drive',
    'setup': 'switch_drive',
    'started_partly': 'check',
    'checking_server': 'check',
}


@contextlib.contextmanager
def followed(ctx, total=0, every=LOOK_EVERY):
    """While it is open, the page is told every few seconds where migrate.py's move is, and how much
    of `total` bytes is copied: the move itself only keeps its own note."""
    over, pace = threading.Event(), Pace(ctx.clock)

    def look():
        while not over.wait(every):
            with contextlib.suppress(OSError):
                step, copying = ctx.moves.step()
                ctx.progress(step, **(pace.counts(ctx.moves.copied(), total) if copying and total else {}))

    looking = threading.Thread(target=look, daemon=True)
    looking.start()
    try:
        yield
    finally:
        over.set()
        looking.join()


# ---- job 1: the files move to the new drive ----------------------------------------------------------

MOVED_WORDS = (
    'Your films, shows and backups are now on the new drive, and your apps use it. They are not protected yet: the '
    'second copy is still to come. Look around for a day. When all is well, let the old drive become the second copy.'
)
NEW_GONE = 'The new drive stopped answering while your files were copied to it. ' + STAYS
NEW_GONE_ADVICE = "Check the new drive's cable and power, then try again."
NEW_DAMAGED = 'The new drive could not be read back correctly, so NekoServer does not use it. ' + STAYS
NEW_DAMAGED_ADVICE = 'Return the new drive to the shop, and use another one.'
NOT_PREPARED = 'NekoServer could not prepare the new drive. ' + STAYS
NOT_MOVED = 'NekoServer could not move your files to the new drive. ' + STAYS
MOVE_WAITS = (
    'The move to the new drive stopped half way, and it is not finished yet. Your files are safe: the old drive still '
    'has all of them. Keep both drives connected.'
)
BACK_WAITS = (
    'The switch back to the old drive stopped half way, and it is not finished yet. Keep both drives connected.'
)
WAITS_ADVICE = 'Check that both drives are connected, then press Retry. NekoServer also tries again at the next start.'


def detail(why):
    return filled('Technical detail: {why}', why=str(why)) if why else None


def moved_over(disk, seen, ctx):
    """Add protection, up to the new drive in use. `disk`: the new drive's row, checked and confirmed;
    `seen`: the media drive's Survey. Returns result.json's fields."""
    new = ctx.identity(disk)
    ids = {'uuid': str(uuids.uuid4()), 'partuuid': str(uuids.uuid4())}
    old = old_identity(seen, ctx)
    ctx.journal('erase', False, {'way': COPY, 'old': old, 'disk': new, 'started_at': time.time(), **ids})
    ctx.progress('erase')
    room = array_room(old['size_bytes'], new['size_bytes'])
    try:
        _target, member, refused = mirror_add.erased_member(
            new,
            ctx,
            NOT_FOUND_AGAIN,
            layout='mirror_first',
            label='neko-media',
            part_size=room + mirror_add.END_ROOM,
            array_size=room,
            minimum_bytes=seen.need,
            **ids,
        )
        if refused:
            return refused
        array_uuid = uuid_of(array_of(member, ctx), ctx)
    except TROUBLE as error:
        put_away(ctx.noted(), ctx)
        ctx.clear()
        return said('failed', NOT_PREPARED, detail(error))
    # Noted as past undoing by this job: from here migrate.py's own note says whether the move is
    # undone or finished, and that needs Docker, so it is done after a start and not before it.
    ctx.journal('move', True, {'new': member, 'array_uuid': array_uuid})
    ctx.progress('copy_drive')
    with followed(ctx, seen.used):
        ctx.moves.onto(ids['uuid'])
    return after_move(ctx.noted(), ctx)


def old_identity(seen, ctx):
    """What is remembered of the old drive, whose partition has the stable name `seen.member`."""
    disk = seen.disk
    return {**ctx.identity(disk), 'model': disk['model'], 'uuid': ctx.media.record['uuid']}


def uuid_of(array, ctx):
    """The array's own ID (mdadm's), by which it is known again after a start."""
    if array is None:
        raise Stopped('The mirror on the new drive did not start')
    lines = do(ctx, ['mdadm', '--detail', '--export', array['dev']]).splitlines()
    found = next((line.split('=', 1)[1].strip() for line in lines if line.startswith('MD_UUID=')), '')
    if not found:
        raise Stopped('The mirror on the new drive has no ID')
    return found


def after_move(undo, ctx, cut=False):
    """The end of the move, by what migrate.py left: the new drive in use, the old one as before (and
    the new one free again), or a move that waits. `cut`: it was finished after a restart."""
    if ctx.moves.unfinished():
        return waits(MOVE_WAITS, ctx)
    if ctx.moves.media()['uuid'] == undo['uuid']:
        ctx.protection.write(
            **remembered(undo),
            step=MOVED,
            started_at=undo['started_at'],
            copied_at=time.time(),
            joined_at=None,
        )
        ctx.clear()
        return said('done', MOVED_WORDS)
    gone = mirror_add.resolve(ctx.dev, undo['disk']['by_id']) is None
    put_away(undo, ctx)
    ctx.clear()
    return said('undone', UNDONE_ERASED) if cut else not_moved(gone, ctx)


def remembered(undo):
    """protection.json's fields that name the two drives, from the job's journal."""
    new = {**undo['disk'], 'uuid': undo['uuid'], 'partuuid': undo['partuuid'], 'member': undo.get('new')}
    return {'way': COPY, 'old': undo['old'], 'new': new, 'array_uuid': undo.get('array_uuid')}


def waits(words, ctx):
    """The result of a move that is neither done nor undone: the journal stays for Retry."""
    why = detail(ctx.moves.stopped_by or ctx.moves.last_said)
    return said('failed', words, ' '.join(filter(None, (WAITS_ADVICE, why))))


def not_moved(gone, ctx):
    """What stopped the move, with the old drive in use as before (`gone`: the new drive is away)."""
    if gone:
        return said('failed', NEW_GONE, NEW_GONE_ADVICE)
    if isinstance(ctx.moves.stopped_by, migrate.NotTheSame):
        return said('failed', NEW_DAMAGED, NEW_DAMAGED_ADVICE)
    return said('failed', NOT_MOVED, detail(ctx.moves.stopped_by or ctx.moves.last_said))


def put_away(undo, ctx):
    """The new drive free again after a try that ended, so it can be chosen anew: at once, or, when
    it is not connected, once it is (`tidied`)."""
    try:
        free = taken_apart(remembered(undo), ctx)
    except TROUBLE:
        free = False
    if not free:
        ctx.protection.write(**remembered(undo), step=LEFT)


def taken_apart(record, ctx):
    """The mirror of one drive on the new drive stopped, and md's notes taken off it. True once
    nothing of it is left; False when the drive is not connected. It touches only the partition this
    change made, known by its ID, and never a mirror of two drives."""
    new = record['new']
    member = f'{new["by_id"]}-part1'
    kname = mirror_add.resolve(ctx.dev, member)
    if kname is None:
        stop_left_array(record['array_uuid'], ctx)
        return False
    part, array = f'/dev/{kname}', array_of(member, ctx)
    if partition_id(part, ctx) != new['partuuid'] or (array and slots(array, ctx) != 1):
        return True
    if array:
        do(ctx, ['mdadm', '--stop', array['dev']])
    if ctx.run(['mdadm', '--examine', part])[0] == 0:
        do(ctx, ['mdadm', '--zero-superblock', part])
    settled(ctx, part)
    return True


def partition_id(part, ctx):
    return ctx.run(['lsblk', '-d', '-n', '-o', 'PARTUUID', part])[1].strip().lower()


def stop_left_array(array_uuid, ctx):
    """The array of a drive that was pulled out: Linux keeps it, and would give the drive another one
    when it is connected again."""
    for md in sorted(Path(ctx.sys_block).glob('md*/md')):
        dev = f'/dev/{md.parent.name}'
        if array_uuid and f'MD_UUID={array_uuid}' in ctx.run(['mdadm', '--detail', '--export', dev])[1].split():
            ctx.run(['mdadm', '--stop', dev])


def undone(undo, ctx):
    """The job cut off while the new drive was erased: nothing else was touched yet."""
    put_away(undo, ctx)
    ctx.clear()
    return said('undone', UNDONE_ERASED)


def move_finished(undo, ctx):
    """After a start, or Retry: the move (or the way back) finished or undone by migrate.py's note."""
    ctx.progress('check')
    ctx.moves.finish()
    return after_back(undo, ctx) if undo.get('back') else after_move(undo, ctx, cut=True)


GIVEN_UP_MOVE = (
    'NekoServer stopped trying to finish the move here. It is still not finished, and your apps may stay stopped until '
    'it is. Keep both drives connected. Finish it with this command in the NekoServer folder: sudo python3 migrate.py '
    'resume'
)


def move_given_up(undo, ctx):
    """Cancel this change for a move: one more try to finish or undo it, because between the two no
    drive is the right one. Returns the words of the result."""
    fields = move_finished(undo, ctx)
    return GIVEN_UP_MOVE if ctx.moves.unfinished() else fields['message']


# ---- job 2, when the person wants it: back to the old drive --------------------------------------------

BACK_WORDS = (
    'Your apps use the old drive again. What was saved since the move is still on the other drive, but your apps do '
    'not see it there. Your files are on one drive and are not protected.'
)
NOT_BACK = 'NekoServer could not switch back to the old drive. Your files are on the new drive, and your apps use it.'
NOTHING_HALF_DONE = 'No old drive is waiting to become the second copy. Press Scan for drives.'


def gone_back(ctx):
    """Go back to the old drive, as `migrate.py back` does. Nothing is erased or copied."""
    record = half_record(ctx)
    if record is None:
        return said('failed', NOTHING_HALF_DONE, promise='nothing_changed')
    ctx.journal('move', True, {'way': COPY, 'back': True, 'old': record['old']})
    ctx.progress('pause')
    with followed(ctx):
        ctx.moves.back()
    return after_back(ctx.noted(), ctx)


def after_back(undo, ctx):
    if ctx.moves.unfinished():
        return waits(BACK_WAITS, ctx)
    back = ctx.moves.media()['uuid'] == undo['old']['uuid']
    if back:
        ctx.protection.gone()
    ctx.clear()
    if back:
        return said('done', BACK_WORDS)
    return said('failed', NOT_BACK, detail(ctx.moves.stopped_by or ctx.moves.last_said))


# ---- job 3: the old drive is erased and joins -----------------------------------------------------------

NOT_FROM_NEW = 'The Media drive is not open from the new drive, so NekoServer did not erase the old one.'
NOT_FROM_NEW_ADVICE = 'Check that the new drive is connected, restart your server, then try again.'
SERVER_NOT_WELL = 'Your server does not pass its check, so NekoServer did not erase the old drive.'
SERVER_NOT_WELL_ADVICE = 'Put this right first, then try again: {why}'
IN_USE_DAMAGED = (
    'The new drive, which your files are on now, reports damage. So NekoServer did not erase the old drive, which '
    'still has your files as they were at the move.'
)
IN_USE_UNTESTED = (
    'The new drive, which your files are on now, did not finish its own test. So NekoServer did not erase the old '
    "drive. Check the new drive's cable and power, then try again."
)
OLD_NOT_FOUND = (
    'The old drive was erased, but your server could not find it again by its name. Your files are on the new drive, '
    'and your apps use it. Restart your server, then try again.'
)
OLD_DRIVE = Filled(
    not_taken=(
        'The old drive was erased, but it could not be added. Your files are on the new drive, and your apps use it. '
        'They are not protected yet.'
    ),
    gone=(
        'The old drive stopped answering while the second copy was made. Your files are safe on the new drive, and '
        'your apps go on using it, but there is no second copy yet.'
    ),
    advice=(
        "Check the old drive's cable and power. This page now shows the mirror under \"A mirror lost a drive\": add the "
        'drive again there, or another one. If this page then says that the drive holds part of a RAID array, '
        'RECOVERY.md says how to add it again, under "The second copy stopped half way".'
    ),
)
JOIN_UNDONE = (
    'The change stopped before the old drive became the second copy. Your files are on the new drive, and your apps '
    'use it. The old drive may be erased already. To go on, press Use the old drive as the second copy.'
)


class Ready(NamedTuple):
    """The second yes may be carried out: protection.json, and the array the media drive is open from."""

    record: dict
    array: dict


def second_yes(disk, ctx):
    """Use the old drive as the second copy. `disk`: its row, as it is now, checked against the page
    and the words typed. Returns result.json's fields."""
    ready, refused = not_ready(disk, ctx)
    if refused:
        return refused
    record, array = ready
    # Before the erase: a drive that is found blank after a cut is then known as this one.
    ctx.protection.write(step=ERASING)
    # As in mirror_make: "old" is the drive the files are on, "new" the one that is filled.
    ctx.journal('erase', False, {'way': MD, 'old': record['new']['member'], 'disk': ctx.identity(disk)})
    ctx.progress('erase')
    _target, member, refused = mirror_add.erased_member(
        ctx.identity(disk),
        ctx,
        OLD_NOT_FOUND,
        layout='mirror_member',
        like=array['like'],
        minimum_bytes=array['min_bytes'],
        released=record['old']['uuid'],
    )
    if refused:
        return refused
    ctx.journal('copy', True, {'new': member})
    return old_joins(ctx.noted(), ctx)


def not_ready(disk, ctx):
    """(Ready, None), or (None, the result's fields) when anything the erase of the old drive needs
    is not so (the list at the top of this file)."""

    def refused(words, advice=None):
        return None, said('failed', words, advice, promise='nothing_erased')

    record = half_record(ctx)
    if record is None:
        return refused(NOTHING_HALF_DONE)
    why = old_refused(record, old_drive(record, [disk]), ctx)
    if why:
        return refused(why)
    array = open_from_new(record, ctx)
    if array is None:
        return refused(NOT_FROM_NEW, NOT_FROM_NEW_ADVICE)
    ctx.progress('check')
    problem = ctx.moves.server_problem()
    if problem:
        return refused(SERVER_NOT_WELL, filled(SERVER_NOT_WELL_ADVICE, why=problem))
    disk_in_use = f'/dev/{mirror_add.disk_of(Path(array["like"]).name)}'
    why = untrusted(ctx, disk_in_use, (IN_USE_DAMAGED, IN_USE_UNTESTED))
    if why:
        return refused(why)
    # The test took minutes: the media drive must still be the one the files were moved to.
    array = open_from_new(record, ctx)
    return (Ready(record, array), None) if array else refused(NOT_FROM_NEW, NOT_FROM_NEW_ADVICE)


def open_from_new(record, ctx):
    """The array of the new drive when it is the very one the move made, has this one drive, and the
    media drive is open from it; else None."""
    array = array_of(record['new']['member'], ctx)
    if array is None or slots(array, ctx) != 1:
        return None
    if ctx.away(ctx.media.mount) or not ctx.media.is_open() or ctx.media.source() != array['dev']:
        return None
    try:
        return array if uuid_of(array, ctx) == record['array_uuid'] else None
    except Stopped:
        return None


def old_joins(undo, ctx):
    """The erased old drive added to the mirror and filled, with the apps running."""
    ctx.moves.forget_old()
    ctx.let_go()
    array = array_of(undo['old'], ctx)
    fields = joined(ctx, undo, OLD_DRIVE)
    if fields['state'] == 'done':
        ctx.protection.write(step=WHOLE, joined_at=time.time())
    elif slots(array, ctx) > 1:
        ctx.protection.gone()  # a mirror that lost a drive, which the page mends on its own card
    return fields


def join_undone(ctx):
    """The second yes cut off before the old drive was added: the erase is not repeated by itself."""
    ctx.clear()
    return said('undone', JOIN_UNDONE)


JOIN_WAITS = (
    'The second copy waits, because the Media drive is not connected. It holds the only whole copy of your files, so '
    'plug it in (the same drive), then restart your server.'
)


def join_finished(undo, ctx):
    """After a start, or Retry: the filling of the old drive goes on."""
    return old_joins(undo, ctx) if waited_for(undo, ctx) else said('failed', JOIN_WAITS)


# ---- tidying up ------------------------------------------------------------------------------------------


def tidied(ctx):
    """What protection.json still remembers put right (storage_jobs.protection_tidied): a new drive
    that is connected again after its try ended is made free, and a record that is of no more use goes."""
    record = ctx.protection.read()
    if not record:
        return
    step = record.get('step')
    if step == LEFT:
        done = taken_apart(record, ctx)
    elif step == WHOLE:
        done = time.time() - record['joined_at'] > KEPT_SECONDS
    else:
        array = array_of(record['new']['member'], ctx)
        done = array is not None and slots(array, ctx) > 1  # another drive became the second one
    if done:
        ctx.protection.gone()
