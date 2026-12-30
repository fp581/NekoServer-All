"""The new, empty drives setup prepares itself, so that a beginner need not type a command.

looked_at   on the storage page: each bare drive is looked at closely (empty_drive.py), and one
            proven empty can be chosen like any other
confirmed   the person confirms each chosen one by name, before the review
approved    the review is approved: the drives go to the storage step of this run, and to
            nowhere else. No setting says "prepare", so a run with nobody there never does
prepare     in the storage step: proven empty once more, then storage_jobs.erase, the one way
            NekoServer writes to a disk

While a drive is prepared, a note of it is kept (NOTE), so that setup run again after a power
cut knows its own unfinished work from a disk that holds something."""

import contextlib
import copy
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import drive_table
import empty_drive
import questions
import setup_progress
import storage_jobs
from translatable import counted, filled, listed, number, technical

ROLES = ('data_ssd', 'media_hdd')
LABELS = {'data_ssd': 'neko-apps', 'media_hdd': 'neko-media'}
FSTYPE = 'ext4'  # what storage_jobs.erase makes
NOTE = 'prepare.json'  # in storage_jobs.STATE
NOT_EMPTY = 'not_empty'  # the refusal's code when the disk is no longer proven empty

TO_FORMAT = drive_table.HOW_TO_FORMAT + ', then scan for drives again'
# Why a bare drive is not offered, and what the person can do ({name}: Linux's name for it).
WHY = {
    empty_drive.UNKNOWN: (
        "setup can't tell it apart from other drives, because it has no serial number of its own",
        'To use it, ' + TO_FORMAT,
    ),
    empty_drive.SMALL: ('it is too small for the apps or the media', ''),
    empty_drive.IN_USE: ('something else on this server uses it', ''),
    empty_drive.NETWORK: ('it is reached over the network, and another computer may be using it', ''),
    empty_drive.CARD: (
        'it is an SD card or built-in memory, which setup does not prepare',
        'To use it, ' + TO_FORMAT,
    ),
    empty_drive.READ_ONLY: ('it is write-protected', ''),
    empty_drive.SET: (drive_table.PART_OF_A_SET.why, drive_table.PART_OF_A_SET.how),
    empty_drive.WRITTEN: (
        "something is written on it, and setup can't tell what",
        "It may be files from a computer or a camera, or an encrypted drive. If you are sure you don't need it, "
        + TO_FORMAT,
    ),
    empty_drive.UNREADABLE: ("parts of it can't be read", 'It may be broken. Return it if it is new'),
    empty_drive.SLOW: (
        'it answers too slowly for setup to be sure that it is empty',
        'It may be broken, or connected through a slow USB port. Try another port, then scan for drives again',
    ),
}
# What changed on the drive between the list and the closer look (a partition made meanwhile).
CHANGED = ('it changed while setup looked at it', 'Scan for drives again')
UNFINISHED = (
    'setup stopped while it prepared this drive, and its filesystem needs a repair',
    'If you have put nothing on it since, ' + TO_FORMAT,
)
LOOKING = {
    'one': 'Looking closely at {count} empty drive, to be sure nothing is on it. This can take a minute…',
    'other': 'Looking closely at {count} empty drives, to be sure nothing is on them. This can take a minute for each…',
}


# ---- the storage page: which drives are new and empty -----------------------------------------


def smallest():
    """The bytes a drive needs for the smaller of the two roles."""
    from modules import storage

    return int(min(storage.sizes(key)[0] for key in ROLES) * storage.GIB * storage.OVERHEAD)


def looked_at(inventory, config, output):
    """The drive list (modules/storage.inventory_now) with each bare drive looked at closely: one
    proven empty is shown with the filesystem setup would make on it and what is needed to make
    it (`new`), any other with why it is not offered (`not_offered`). Nothing is written. When
    Linux can't describe the drives, the list stays as it is: none is offered."""
    from modules import storage

    tops = inventory.get('blockdevices', [])
    bare = [top for top in tops if storage.empty_disk(top) and top.get('tran') != 'iscsi']
    note = noted()
    if not bare and not note:
        return inventory
    if bare:
        output(counted(len(bare), LOOKING))
    try:
        disks = disks_now(config)
    except (OSError, ValueError, subprocess.SubprocessError):
        return inventory
    seen = {}
    for top in tops:
        disk = disks.get(top.get('name'))
        shown = begun_before(top, disk, note) or (closely(top, disk) if top in bare else None)
        if shown:
            seen[top['name']] = shown
    tell_twins([top['new'] for top in seen.values() if top.get('new')])
    return {**inventory, 'blockdevices': [seen.get(top.get('name'), top) for top in tops]}


def disks_now(config):
    """{Linux's name: storage_jobs.describe's row} of every disk connected now."""
    return {disk['dev']: disk for disk in storage_jobs.describe(storage_jobs.world_now(config))}


def closely(top, disk):
    """A bare disk's row of the drive list, after the closer look."""
    if disk is None:
        return not_offered(top, *CHANGED)
    why = empty_drive.look(disk, smallest())
    if why:
        return not_offered(top, *WHY.get(why, CHANGED))
    return to_prepare(top, disk, {'uuid': str(uuid.uuid4()), 'partuuid': str(uuid.uuid4())})


def begun_before(top, disk, note):
    """The row of the disk an earlier run began to prepare, or None for any other: one with the
    partition alone can be finished; a filesystem that is whole is used as it is (None too)."""
    if not note or disk is None or not same_disk(disk, note):
        return None
    if begun(disk, note) and not storage_jobs.refusal(disk, smallest()):
        return to_prepare(top, disk, note, begun=True)
    part = made(disk, note)
    if part and not disk['mounted'] and not whole(part):
        return not_offered(top, *UNFINISHED)
    return None


def not_offered(top, why, how):
    return {**top, 'not_offered': drive_table.Verdict(why, how.format(name=top.get('name', '')))}


def to_prepare(top, disk, ids, begun=False):
    """The disk's row of the drive list as it will be, once prepared with these IDs."""
    new = {
        **{key: disk[key] for key in ('by_id', 'serial', 'size_bytes', 'model', 'path')},
        'uuid': ids['uuid'],
        'partuuid': ids['partuuid'],
        'begun': begun,
        'stick': top.get('tran') == 'usb' and top.get('rm') in (True, 1, '1'),
        'twin': False,
    }
    return {**top, 'children': [], 'uuid': new['uuid'], 'fstype': FSTYPE, 'new': new}


def tell_twins(news):
    """Marks the new drives of one model and size: the person compares their serial numbers."""
    kinds = [(new['model'], new['size_bytes']) for new in news]
    for new, kind in zip(news, kinds):
        new['twin'] = kinds.count(kind) > 1


# ---- a drive setup began to prepare ------------------------------------------------------------


def noted():
    """The note of a drive being prepared, or None."""
    note = storage_jobs.read_state(NOTE)
    wanted = ('by_id', 'serial', 'size_bytes', 'uuid', 'partuuid')
    return note if note and all(note.get(key) for key in wanted) else None


def forget():
    (Path(storage_jobs.STATE) / NOTE).unlink(missing_ok=True)


def forget_used(config):
    """The note goes once the settings name its drive: nothing on it is unfinished any more."""
    note = noted()
    records = (config.get('storage') or {}).values()
    if note and note['uuid'] in [record.get('uuid') for record in records if isinstance(record, dict)]:
        forget()


def same_disk(disk, ids):
    return all(disk[key] == ids[key] for key in ('by_id', 'serial', 'size_bytes'))


def begun(disk, ids):
    """The disk holds the one partition setup made (`partuuid` was made up for it, so no other
    program can have made it), and no filesystem yet."""
    return same_disk(disk, ids) and disk['partuuids'] == [ids['partuuid']] and not disk['filesystems']


def made(disk, ids):
    """The path of the one partition setup made, when setup's own filesystem is on it, or None."""
    if not same_disk(disk, ids) or disk['partuuids'] != [ids['partuuid']]:
        return None
    shown = [(found.get('uuid'), found.get('fstype'), found.get('path')) for found in disk['filesystems']]
    return shown[0][2] if len(shown) == 1 and shown[0][:2] == (ids['uuid'], FSTYPE) else None


def whole(part):
    """The filesystem setup made is complete (e2fsck -n changes nothing)."""
    return empty_drive.answer(['e2fsck', '-n', part])[0] == 0


# ---- confirmed by name, before the approval ----------------------------------------------------

CONNECTED = {'usb': 'connected by USB'}
INSIDE = 'inside the server'
SERIAL = "Serial number: {serial} (it is on the drive's label)"
FOUND_EMPTY = (
    'NekoServer looked at it and found it empty. When you approve the installation, NekoServer prepares it for {what}. '
    'Nothing is written to it before that.'
)
FOUND_BEGUN = (
    'Setup had begun to prepare this drive when it stopped. When you approve the installation, NekoServer finishes '
    'that, for {what}. Nothing is written to it before that.'
)
USED_BEFORE = {
    'one': 'It has been in use for {hours} hour before, but it is empty now.',
    'other': 'It has been in use for {hours} hours before, but it is empty now.',
}
TWINS = (
    'Another new drive of the same model and size is connected. Compare the serial number with the label of the drive '
    'you mean.'
)
NO_OTHER = 'No other drive is changed.'
HARDLY_USED = 24  # hours: the maker's own tests, and the time since the drive was connected


def confirmed(config, inventory, output, prompt=None):
    """Each new drive chosen for a role is shown with its serial number, and confirmed. True to go
    on, with the drives noted for the review (drive_table.PREPARE_ASKED); False when the person
    would rather choose another drive. EOFError when the question is left."""
    from modules import storage

    drive_table.PREPARE_ASKED.clear()
    table = drive_table.rows(inventory, config, storage.discover_filesystems(inventory))
    for row in [row for row in table if row['new']]:
        roles = [key for key in ROLES if (config['storage'].get(key) or {}).get('uuid') == row['uuid']]
        if not roles:
            continue
        if not says_yes(row, roles, config, output, prompt):
            drive_table.PREPARE_ASKED.clear()
            output('Nothing was written to that drive. Choose your drives again.')
            return False
        drive_table.PREPARE_ASKED.append({**row['new'], 'roles': roles, 'drive': drive_table.words(row)})
    return True


def says_yes(row, roles, config, output, prompt):
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== A new drive ===')
    with setup_progress.lines_as(setup_progress.SAID):
        for line in about(row, roles, config):
            output(line)
    variant = 'begun' if row['new']['begun'] else 'twin' if row['new']['twin'] else 'new'
    typed = questions.ask('prepare_drive', prompt, variant=variant)
    # The word itself, and nothing like it: Enter alone chooses another drive.
    return typed.strip().lower() == setup_progress.ANSWER_YES


def about(row, roles, config):
    """What the person reads before they confirm the drive."""
    new = row['new']
    what = listed([drive_table.holds(config, key) for key in roles])
    kind = f"{drive_table.size_of(row)} {row['type']}"
    lines = [
        row['model'] or 'A drive that does not say its make',
        listed([kind, CONNECTED.get(row['kind'], INSIDE)], 'plain'),
        filled(SERIAL, serial=technical(new['serial'])),
        filled(FOUND_BEGUN if new['begun'] else FOUND_EMPTY, what=what),
    ]
    hours = hours_used(new['path'])
    if hours and hours >= HARDLY_USED and not new['begun']:
        lines.append(counted(hours, USED_BEFORE, hours=number(hours)))
    if new['twin']:
        lines.append(TWINS)
    return [*lines, NO_OTHER]


def hours_used(path):
    """How long the drive has been switched on, as it says itself, or None (smartctl only reads)."""
    if not shutil.which('smartctl'):
        return None
    _code, said = empty_drive.answer(['smartctl', '--json', '--attributes', path])
    try:
        hours = json.loads(said)['power_on_time']['hours']
    except (ValueError, KeyError, TypeError):
        return None
    return hours if isinstance(hours, int) else None


# ---- approved ----------------------------------------------------------------------------------


def approved(config):
    """The review is approved: the confirmed drives go to the storage step of this run. The
    settings name each only once it is prepared, so setup stopped before that asks for the
    drive again, instead of looking for one that does not exist."""
    drive_table.PREPARE_AHEAD.clear()
    for new in drive_table.PREPARE_ASKED:
        records = {key: copy.deepcopy(config['storage'][key]) for key in new['roles']}
        for key in new['roles']:
            config['storage'][key] = {}
        drive_table.PREPARE_AHEAD.append({**new, 'records': records})
    drive_table.PREPARE_ASKED.clear()


# ---- prepared, in the storage step ---------------------------------------------------------------

PREPARING = 'Preparing your new drive ({drive}) for {roles}. This can take a few minutes…'
PREPARED = 'The new drive ({drive}) is ready.'
RUN_AGAIN = 'To choose a drive again, run  sudo bash install.sh  again.'
# {reason}: why the drive was refused.
STOPPED = 'Setup stopped before it prepared the new drive ({drive}). {reason} Setup wrote nothing to it. ' + RUN_AGAIN
STOPPED_HALF_WAY = (
    'Setup stopped while it prepared the new drive ({drive}). {reason} Your other drives were not touched. ' + RUN_AGAIN
)
NO_LONGER_EMPTY = 'It is no longer proven empty: something was written to it since you chose it, or it is in use.'
GONE = (
    'The new drive ({drive}) stopped answering while NekoServer prepared it. Your other drives were not touched. Check '
    'its cable, then try this step again.'
)
FAILED = (
    'NekoServer could not finish preparing the new drive ({drive}). Your other drives were not touched. Try this step '
    'again. If it fails again, the drive may be broken. Technical detail: {error}'
)


def prepare(new, config, output):
    """The drive (an entry of drive_table.PREPARE_AHEAD) prepared and tried out, or RuntimeError
    with what happened. Tried again after a failure, it finishes what it had begun."""
    roles = listed([drive_table.role(key) for key in new['roles']])
    output(filled(PREPARING, drive=new['drive'], roles=roles))
    try:
        tried(made_already(new, config) or erased(new, config))
    except storage_jobs.Refused as refused:
        if not refused.begun:
            forget()
        words = STOPPED_HALF_WAY if refused.begun else STOPPED
        raise RuntimeError(filled(words, drive=new['drive'], reason=full_stop(refused.words))) from refused
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        gone = storage_jobs.device_of(new['by_id']) is None
        raise RuntimeError(filled(GONE if gone else FAILED, drive=new['drive'], error=technical(error))) from error
    output(filled(PREPARED, drive=new['drive']))


def full_stop(words):
    return words.rstrip('.') + '.'


def erased(new, config):
    """The new filesystem's device, made by the one way a disk is written to."""
    ids = {key: new[key] for key in ('by_id', 'serial', 'size_bytes', 'uuid', 'partuuid')}

    def tell(fields):
        storage_jobs.write_state(NOTE, {**ids, 'phase': fields['phase']})

    def proof(disk):
        """Asked by erase right before its first write, of the disk as it is then."""
        if not begun(disk, new) and empty_drive.look(disk, smallest()):
            raise storage_jobs.Refused(NOT_EMPTY, NO_LONGER_EMPTY)

    return storage_jobs.erase(
        new['by_id'],
        new['serial'],
        new['size_bytes'],
        label=LABELS[new['roles'][0]],
        config=config,
        minimum_bytes=smallest(),
        journal=tell,
        proof=proof,
        uuid=new['uuid'],
        partuuid=new['partuuid'],
    )


def made_already(new, config):
    """The device of the filesystem an earlier try of this run made whole, or None."""
    part = next((made(disk, new) for disk in disks_now(config).values() if same_disk(disk, new)), None)
    return part if part and whole(part) else None


TRY_FILE = 'neko-try'
TRY_BYTES = 2**20


def tried(part):
    """The new filesystem opens, and gives back what is written to it."""
    folder = tempfile.mkdtemp(prefix='neko-new-drive-')
    storage_jobs.run(['mount', part, folder])
    try:
        file, wanted = Path(folder) / TRY_FILE, os.urandom(TRY_BYTES)
        with file.open('wb') as handle:
            handle.write(wanted)
            handle.flush()
            os.fsync(handle.fileno())
        if file.read_bytes() != wanted:
            raise RuntimeError(f'{part} did not give back what was written to it')
        file.unlink()
    finally:
        storage_jobs.run(['umount', folder])
        with contextlib.suppress(OSError):
            os.rmdir(folder)
