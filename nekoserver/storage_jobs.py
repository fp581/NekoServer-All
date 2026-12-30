#!/usr/bin/env python3
"""Storage from the dashboard: the root jobs behind the Drives page.

The control service checks a request from the page, writes request.json and starts
nekoserver-storage.service, which runs this tool as root (names and words in
shared.json "storage_jobs"):

  storage_jobs.py run --config <my-config.json> --request <request.json>
  storage_jobs.py resume --config <my-config.json>      at boot: finish or undo a cut-off job

This file holds the one list of reasons a disk is never offered (`refusal`) and the one
way a disk is erased (`erase`): the mirror's rebuild (mirror_add.py) and the media drive's
second drive (mirror_make.py) use both, and no other code writes a partition table or a filesystem."""

import contextlib
import json
import re
import os
import sqlite3
import time
import types
from pathlib import Path

from neko_common import NEXTCLOUD_FILES, SHARED, without_stop
from setup_progress import LOG_FINISHED, LOG_NEEDS_SETUP, LOG_PASS, LOG_UNAVAILABLE, STEP_MARKERS
from translatable import counted, filled, listed as said_list, number, size_words

# Disks are told apart by their names under /dev/disk/by-id, never by /dev/sdX alone.
BY_ID = Path('/dev/disk/by-id')
SYS_BLOCK = Path('/sys/class/block')
# A name under by-id that stands for a partition, not a whole disk.
PART_SUFFIX = '-part'
# Filesystems a drive may be taken over with as it is.
FILESYSTEMS = ('ext4', 'xfs', 'btrfs')
# Signatures of a disk that is part of a set (RAID, LVM, encryption, ZFS): erasing one of
# them would break that set, assembled or not.
SET_SIGNATURES = ('linux_raid_member', 'LVM2_member', 'crypto_LUKS', 'zfs_member', 'ddf_raid_member', 'isw_raid_member')
# What Linux itself runs from (as migrate.SYSTEM_MOUNTS, swap apart).
SYSTEM_MOUNTS = {'/', '/boot', '/boot/efi', '/efi', '/usr', '/var', '/home'}
LSBLK = 'NAME,KNAME,PATH,TYPE,SIZE,SERIAL,MODEL,TRAN,UUID,PARTUUID,FSTYPE,LABEL,MOUNTPOINTS,PKNAME,MAJ:MIN,FSUSED,RO'
# Under the test flag only loop devices are disks, and only they may ever be erased.
TEST_FLAG = 'NEKOSERVER_STORAGE_TEST'

WORDS = SHARED.get('storage_jobs', {}).get('role_words', {})
# Who finishes a job that was cut off (its `by`): the start of the computer, or Try again.
AT_START, BY_TRY_AGAIN = 'start', 'try_again'


def testing():
    return os.environ.get(TEST_FLAG) == '1'


# ---- what a job says, with its promise kept apart ----------------------------------------------
# A job's words may promise that nothing was changed. That promise is kept apart from the words
# around it, by its code (JobWords), until the result is written: an undo that kept or changed
# something takes it back (undone_words) by the code, never by finding its words, and the result
# keeps the code beside the words (`promise`).
PROMISE_WORDS = {
    'nothing_changed': 'Nothing was changed',
    'as_before': 'Everything is as it was before',
    # Said instead when an undo before the commit point kept or changed something.
    'files_and_settings_kept': 'Your files are still where they were, and your settings were not changed',
    # Said instead by a Move back undone after its copies went into the old copy.
    'settings_kept': 'Your settings were not changed',
    # A delete that stopped before it deleted anything (a file may have been renamed and renamed back).
    'nothing_deleted': 'Nothing was deleted',
    # An erase refused before anything was written to the disk.
    'nothing_erased': 'Nothing was erased',
}
# The codes that promise nothing at all was changed.
NOTHING_CHANGED_PROMISES = ('nothing_changed', 'as_before')
DETAIL = ' Technical detail: '


class JobWords:
    """A job's words: `before`, the promise (`promise`, a key of PROMISE_WORDS, then `end`, the
    rest of its sentence), `after`, and a technical detail said last (`detail`, with all that is
    said after it, as in the words). Joined to other words with +, as strings are; str() gives the
    words as the page shows them. `quoted` holds what setup said that the words quote (Quoted):
    its steps' own promises that nothing was changed stay in the words only while the job itself
    makes that promise.

    An undo that kept a file takes the promise back by its code; the words around it stay:

        words = JobWords('The disk is full. ', 'nothing_changed', '.')
        str(words)                                     "The disk is full. Nothing was changed."
        str(words.instead('files_and_settings_kept'))  "The disk is full. Your files are still where
                                                       they were, and your settings were not changed."

    A quoted step that said "Nothing was changed." loses that sentence in the same moment:

        step = Quoted('No NAS. Nothing was changed.')
        words = JobWords(f'Setup stopped: {step} ', 'nothing_changed', '.', quoted=[step])
        str(words.instead('settings_kept'))            "Setup stopped: No NAS. Your settings were not
                                                       changed."
    """

    def __init__(self, before='', promise=None, end='', after='', detail='', quoted=()):
        self.before, self.promise, self.end, self.after, self.detail = before, promise, end, after, detail
        self.quoted = tuple(quoted)

    def but(self, **changed):
        """These words with some of their parts changed."""
        parts = {'before': self.before, 'promise': self.promise, 'end': self.end, 'after': self.after}
        return JobWords(**{**parts, 'detail': self.detail, 'quoted': self.quoted, **changed})

    def text(self):
        """The words without the detail, with what they quote as it was said."""
        promised = PROMISE_WORDS[self.promise] + self.end if self.promise else ''
        return self.before + promised + self.after

    def words(self):
        """The words without the detail."""
        return self.as_promised(self.text())

    def __str__(self):
        return self.as_promised(self.text() + (DETAIL + self.detail if self.detail else ''))

    def as_promised(self, words):
        """`words` of these with what they quote said whole only while they promise that nothing
        was changed themselves."""
        if self.promise not in NOTHING_CHANGED_PROMISES:
            for quote in self.quoted:
                words = quote.unpromised_in(words)
        return words

    def __add__(self, more):
        if self.detail:
            return self.but(detail=self.detail + str(more))
        if not isinstance(more, JobWords):
            return self.but(after=self.after + more)
        quoted = self.quoted + more.quoted
        if self.promise is None:
            return more.but(before=self.text() + more.before, quoted=quoted)
        if more.promise is not None:
            raise ValueError('a job makes one promise at most')
        return self.but(after=self.after + more.text(), detail=more.detail, quoted=quoted)

    def __radd__(self, more):
        return self.but(before=more + self.before)

    def then(self, more):
        """`more` said after the words, before the detail (which stays last)."""
        return self.but(after=self.after + more)

    def instead(self, promise):
        """The words with `promise` said in place of a promise that nothing was changed."""
        return self.but(promise=promise) if self.promise in NOTHING_CHANGED_PROMISES else self

    def unpromised(self):
        """The words without a promise that nothing was changed (and the rest of its sentence),
        with no spaces at their end."""
        kept = self.but(promise=None, end='') if self.promise in NOTHING_CHANGED_PROMISES else self
        return JobWords(kept.words().rstrip(), detail=kept.detail, quoted=kept.quoted)


def said_of(words):
    """`words` as JobWords: plain words promise nothing."""
    return words if isinstance(words, JobWords) else JobWords(str(words))


# The sentences setup's steps end a reason with when they refused before changing anything
# (modules/storage.py, modules/network_storage.py, modules/docker.py, gateway_tools.py,
# modules/tv.py, and older releases' steps alike). A Drives job reads setup's reasons back
# from its log as plain words, where nothing marks them: these exact sentences, frozen, are
# how the job finds a step's own promise in them (Quoted). Never reworded with the steps' words.
OLD_STEP_PROMISES = re.compile(
    r' ?\b(?:Nothing was changed|Everything is as it was before(?: the job| it)?)(?:\.|(?=[;,)]|$))'
    r'|; nothing was changed\b| \(nothing was changed\)'
)


def old_step_promises_dropped(words):
    """`words` setup said (plain words from its log) without its steps' own promises that
    nothing was changed (OLD_STEP_PROMISES)."""
    return OLD_STEP_PROMISES.sub('', words)


class Quoted:
    """What setup said when a job ran it again and it stopped (`words`), as a job's words quote
    it: whole while the job promises that nothing was changed, and without its steps' own
    promises otherwise (`unpromised`), so a quoted step can never make that promise for a job
    that kept or changed something. Also when the quote's last full stop was left out."""

    def __init__(self, words):
        self.words = str(words)
        self.unpromised = old_step_promises_dropped(self.words)

    def __str__(self):
        return self.words

    def unpromised_in(self, text):
        """`text` with this quote in it said without its steps' promises."""
        whole, plain = self.words, self.unpromised
        text = text.replace(whole, plain)
        return text.replace(whole.rstrip('.'), plain.rstrip('.'))


def quoting(words, *quotes):
    """`words` (plain) that quote what setup said (each a Quoted, or None), as JobWords."""
    return JobWords(words, quoted=[quote for quote in quotes if quote is not None])


# The end of what a refused change says.
NOTHING_CHANGED = JobWords(promise='nothing_changed', end='.')
AND_NOTHING_CHANGED = ' ' + NOTHING_CHANGED
AND_AS_BEFORE = JobWords(' ', 'as_before', '.')
# What a job stopped before its commit point says when the files and settings are as they were.
FILES_AND_SETTINGS_KEPT = JobWords(promise='files_and_settings_kept', end='.')
# The end of a delete that stopped before it deleted anything, and of an erase refused before it wrote.
AND_NOTHING_DELETED = JobWords(' ', 'nothing_deleted', '.')
AND_NOTHING_ERASED = JobWords(' ', 'nothing_erased', '.')


# ---- what is plugged in ------------------------------------------------------------------


def walk(rows, parent=None):
    for row in rows:
        yield row, parent
        yield from walk(row.get('children') or [], row)


def by_id_names(folder=BY_ID):
    """{kernel name (sdc): [its names under by-id]}, whole disks only."""
    names = {}
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return names
    for entry in entries:
        if PART_SUFFIX in entry:
            continue
        target = os.path.basename(os.path.realpath(os.path.join(folder, entry)))
        names.setdefault(target, []).append(entry)
    return names


def preferred(names):
    """The by-id name a disk is shown and asked for by: the most telling kind first."""
    for prefix in ('nvme-', 'ata-', 'usb-', 'scsi-', 'mmc-', 'virtio-', 'wwn-', 'nvme-eui.'):
        for name in names:
            if name.startswith(prefix) and not name.startswith('nvme-eui.'):
                return name
    return names[0] if names else None


def holders(kname, sys_block=SYS_BLOCK):
    try:
        return sorted(os.listdir(Path(sys_block) / kname / 'holders'))
    except OSError:
        return []


def holders_of(world, kname):
    """What Linux built on this device (an md array, LVM, an open encrypted drive)."""
    if world.get('holders') is not None:
        return world['holders'].get(kname, [])
    return holders(kname)


def mounted_devices(proc=Path('/proc')):
    """ "major:minor" of every device mounted anywhere: this namespace, binds, and the
    containers' own (each process's mountinfo)."""
    found = set()
    try:
        pids = [p for p in os.listdir(proc) if p.isdecimal()]
    except OSError:
        pids = []
    for name in ['self', *pids]:
        try:
            text = (Path(proc) / name / 'mountinfo').read_text()
        except OSError:
            continue
        for line in text.splitlines():
            parts = line.split()
            if len(parts) > 2:
                found.add(parts[2])
    return found


def swap_devices(swaps=Path('/proc/swaps')):
    try:
        lines = Path(swaps).read_text().splitlines()[1:]
    except OSError:
        return set()
    return {os.path.realpath(line.split()[0]) for line in lines if line.split()}


def card_uuids(config):
    """The filesystems of the backup cards the catalogue enrolled, read only."""
    from neko_common import mount_path

    try:
        data = os.path.realpath(mount_path(config.get('data_mount') or ''))
    except (RuntimeError, TypeError):
        return set()
    # The catalogue only as a file of the apps drive's own folder (no link out of it).
    catalogue = os.path.realpath(os.path.join(data, SHARED['cards']['folder'], SHARED['cards']['catalogue']))
    if not catalogue.startswith(data + os.sep) or not os.path.isfile(catalogue):
        return set()
    try:
        with sqlite3.connect(f'file:{catalogue}?mode=ro', uri=True) as db:
            return {row[0] for row in db.execute('SELECT filesystem_uuid FROM volumes') if row[0]}
    except sqlite3.Error:
        return set()


def settings_uuids(config):
    """{filesystem UUID: refusal code} of every drive the settings name, plugged in or not."""
    named = {}
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    for key, record in storage.items():
        if not isinstance(record, dict):
            continue
        if record.get('uuid'):
            named[record['uuid']] = 'role' if key in ('data_ssd', 'media_hdd') else 'settings'
        previous = record.get('previous_drive')
        if isinstance(previous, dict) and previous.get('uuid'):
            named.setdefault(previous['uuid'], 'migrate_old')
    backup = (config.get('photos') or {}).get('external_backup_uuid')
    if backup:
        named.setdefault(backup, 'offline_backup')
    for uuid in card_uuids(config):
        named.setdefault(uuid, 'cards')
    return named


def world_now(config):
    """Everything `describe` reads, as Linux shows it now."""
    import subprocess

    shown = subprocess.run(['lsblk', '-J', '-b', '-o', LSBLK], capture_output=True, text=True, timeout=60, check=True)
    return {
        'lsblk': json.loads(shown.stdout).get('blockdevices', []),
        'by_id': by_id_names(),
        'holders': None,  # read from /sys as each device is described
        'mounted': mounted_devices(),
        'swaps': swap_devices(),
        'named': settings_uuids(config),
    }


def not_a_drive(name):
    """A block device lsblk calls a disk that is none: memory used as swap, a CD drive
    (setup's own list leaves the same names out: drive_table.NOT_A_DRIVE)."""
    import drive_table

    return bool(drive_table.NOT_A_DRIVE.match(name))


def describe(world):
    """One row per disk: what `refusal` needs to know of it, and what the page shows."""
    disk_type = 'loop' if testing() else 'disk'
    counts = {}
    for disk in world['lsblk']:
        counts[identity(disk)] = counts.get(identity(disk), 0) + 1
    world = dict(world, mounted_uuids=mounted_uuids(world))
    rows = []
    for disk in world['lsblk']:
        if disk.get('type') != disk_type:
            continue
        if not testing() and not_a_drive(str(disk.get('name', ''))):
            # Memory used as swap (zram0) is a "disk" to lsblk: it is no drive, so it gets no
            # row in the look.
            continue
        rows.append(disk_row(disk, world, counts))
    return rows


def loop_serial(disk, sys_block=SYS_BLOCK):
    """While testing, a loop device's serial is its backing file's name (it has none)."""
    if not testing() or disk.get('type') != 'loop':
        return ''
    try:
        return Path((Path(sys_block) / disk['kname'] / 'loop' / 'backing_file').read_text().strip()).name
    except (OSError, KeyError):
        return ''


def identity(disk):
    """(serial, model): what tells one disk from another."""
    return serial_of(disk), (disk.get('model') or '').strip()


def serial_of(disk):
    return (disk.get('serial') or '').strip() or loop_serial(disk)


def mounted_uuids(world):
    """The filesystem UUIDs mounted now. A Btrfs pool of several devices is mounted from
    one of them (mountinfo names an anonymous 0:N device): the others carry its UUID."""
    return {
        row['uuid']
        for top in world['lsblk']
        for row, _ in walk([top])
        if row.get('uuid') and (row.get('maj:min') in world['mounted'] or any(row.get('mountpoints') or []))
    }


def in_use(everything, world):
    """Whether any of these devices is mounted (in any namespace), a device of a mounted
    filesystem, or used as swap."""
    held = world.get('mounted_uuids') or set()
    mounted = any(
        r.get('maj:min') in world['mounted'] or any(r.get('mountpoints') or []) or r.get('uuid') in held
        for r in everything
    )
    swap = any(os.path.realpath(r['path']) in world['swaps'] for r in everything if r.get('path'))
    return mounted, swap


def disk_row(disk, world, counts):
    kname = disk.get('kname') or disk.get('name')
    by_id = preferred(world['by_id'].get(kname, []))
    parts = [row for row, _ in walk(disk.get('children') or [])]
    everything = [disk, *parts]
    mounted, swap = in_use(everything, world)
    return {
        'by_id': by_id,
        # Two disks with one serial (some USB cases say the same for every disk) would share
        # their by-id name: neither can be told apart, so neither is offered.
        'unique': bool(by_id) and counts.get(identity(disk)) == 1,
        'serial': serial_of(disk),
        'size_bytes': int(disk.get('size') or 0),
        'model': (disk.get('model') or '').strip(),
        'dev': kname,
        'path': disk.get('path') or f'/dev/{kname}',
        'tran': disk.get('tran'),
        'system': any(SYSTEM_MOUNTS & set(r.get('mountpoints') or []) for r in everything),
        'named': sorted({world['named'][r['uuid']] for r in everything if r.get('uuid') in world['named']}),
        'signatures': sorted({r['fstype'] for r in everything if r.get('fstype') in SET_SIGNATURES}),
        'holders': sorted({h for r in everything for h in holders_of(world, r.get('kname') or r.get('name') or '')}),
        'mounted': mounted,
        'swap': swap,
        'filesystems': [
            {k: r.get(k) for k in ('path', 'fstype', 'label', 'uuid', 'partuuid', 'size', 'fsused')}
            for r in everything
            if r.get('fstype')
        ],
        'partitions': len(parts),
        'partuuids': [r.get('partuuid') for r in parts],
        # Unless Linux says that it can be written to: older lsblk says it as text.
        'read_only': disk.get('ro') not in (False, 0, '0'),
    }


# ---- the one list of refusals ------------------------------------------------------------

NAMED_WORDS = {
    'role': 'NekoServer stores your apps, or your media and backups, on it.',
    'settings': 'NekoServer already uses it as an Extra drive.',
    'offline_backup': 'It is your USB backup drive.',
    'cards': 'It is one of your backup cards.',
    'migrate_old': 'Your files were moved off this drive. NekoServer leaves it alone while you can still switch back to it.',
}


def refusal(disk, minimum_bytes, released=None):
    """Why this disk (a `describe` row) may never be used, erased or added to a mirror, or
    None. The one list: the Drives page's offers and the mirror's rebuild both come from
    here, and `erase` asks it again right before it writes. `released`: the one filesystem whose
    drive may be erased although the files were moved off it: the old media drive, after the
    person's second yes (protect_join_job, which alone passes it), and only while the disk
    holds nothing else."""
    if not disk.get('by_id') or not disk.get('unique') or not disk.get('serial'):
        return refused(
            'unknown', 'NekoServer cannot be sure which disk this is, because it has no serial number of its own.'
        )
    if disk.get('system'):
        return refused('system', 'Your server runs from this disk (the system drive).')
    for code in ('role', 'settings', 'offline_backup', 'cards', 'migrate_old'):
        if code in disk.get('named', ()):
            if code == 'migrate_old' and released and given_up(disk, released):
                continue
            return refused(code, NAMED_WORDS[code])
    if 'linux_raid_member' in disk.get('signatures', ()) and disk.get('holders'):
        return refused('mirror_member', 'It is part of a RAID array that is running.')
    if disk.get('holders'):
        return refused('holders', 'Linux uses it as part of something else: an array, LVM or an encrypted drive.')
    if disk.get('signatures'):
        return refused(
            'signature',
            'It holds part of a RAID array, LVM, or an encrypted or ZFS drive. Erasing it could break that, so '
            'NekoServer leaves it alone.',
        )
    if disk.get('swap'):
        return refused('swap', 'Linux uses it as swap space.')
    if disk.get('mounted'):
        return refused('mounted', 'It is in use: your server has something on it open.')
    if int(disk.get('size_bytes') or 0) < int(minimum_bytes or 0):
        return refused('small', f'It is too small. It needs at least {size_words(minimum_bytes)}.')
    return None


def given_up(disk, released):
    """Whether the old media drive's filesystem `released` is all the disk holds."""
    import mirror_add

    return mirror_add.holds_only(disk, released)


def refused(code, words):
    return {'code': code, 'words': words}


def box_size(size):
    """A size as the words that confirm an erase hold it, as (number, unit): ('4', 'TB'),
    ('256', 'GB'), ('1.5', 'TB'). A format of its own (CONFIRM_ERASE below), kept as it was;
    every other text says a size with size_words."""
    size = int(size or 0)
    for unit, scale in (('TB', 10**12), ('GB', 10**9), ('MB', 10**6)):
        if size >= scale:
            value = size / scale
            shown = f'{value:.1f}' if value < 10 else f'{value:.0f}'
            return shown.removesuffix('.0'), unit
    return str(size), 'bytes'


# ---- the words a person types to confirm an erase or a delete --------------------------------
# A format, not prose: the page shows the words the look made (look.json, which an older release
# may have written) and the server makes them again to compare. Never reword or translate them,
# the kind names and the size's units in them included.
CONFIRM_ERASE = '{number} {unit} {serial}'
CONFIRM_DELETE = 'delete {kind}'
CONFIRM_DELETE_KEPT = 'delete kept {kind}'
CONFIRM_KINDS = {
    'backups': 'backups',
    'photos': 'photos',
    'movies': 'films and shows',
    'music': 'music',
    'cloud': 'Nextcloud files',
}
# How the words typed and the words asked for are compared, exactly as the page compares them
# (app.js confirmMatches): a run of these spaces counts as one and none at the ends, and only A
# to Z have a case (Python's and JavaScript's lower case differ for other letters, such as ß).
CONFIRM_SPACES = re.compile(r'[ \t\n\r\f\v\u00a0]+')
ASCII_LOWER = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')


def confirm_words(disk):
    """What the person types to erase this disk: its size and its serial's last four, so
    two disks of the same size never share them."""
    number, unit = box_size(disk['size_bytes'])
    return CONFIRM_ERASE.format(number=number, unit=unit, serial=disk['serial'][-4:])


def delete_words(kind, kept=False):
    """What the person types to delete an old copy of a kind's files (`kept`: set-aside files)."""
    return (CONFIRM_DELETE_KEPT if kept else CONFIRM_DELETE).format(kind=CONFIRM_KINDS[kind])


def confirm_form(words):
    """Words typed or asked for, as they are compared (CONFIRM_SPACES, ASCII_LOWER)."""
    return CONFIRM_SPACES.sub(' ', str(words)).strip(' ').translate(ASCII_LOWER)


def same_words(typed, wanted):
    """The confirm compared the same way as on the page: case and runs
    of spaces ignored, and never a match for no words asked."""
    return bool(confirm_form(wanted)) and confirm_form(typed) == confirm_form(wanted)


# ---- the one way a disk is erased ----------------------------------------------------------
# Nothing else in NekoServer writes a partition table or makes a filesystem. Before each
# write the disk is found again by its by-id name, its serial and size are read again, the
# refusals are asked again, and it is opened exclusively once (a device something holds or
# has mounted cannot be): a disk swapped or taken into use meanwhile stops the erase.

LABEL = 'neko-drive'
# GPT's type for a Linux filesystem partition.
LINUX_DATA = '0FC63DAF-8483-4772-8E79-3D69D8477DE4'


class Refused(RuntimeError):
    """A disk that may not be written to, with the refusal's code and its words (`said`, a JobWords:
    it promises that nothing was erased only while nothing was written to the disk yet)."""

    def __init__(self, code, words, begun=False):
        super().__init__(str(words))
        self.code = code
        self.said = said_of(words)
        self.begun = begun  # refused after its erase had begun: something was written to the disk
        # The words without their promise, and the promise's code (mirror_add.py's result says them).
        self.words = self.said.but(promise=None, end='').words().rstrip()
        self.promise = self.said.promise


def run(argv, stdin=None, timeout=600):
    import subprocess

    # Always a list of arguments and never a shell: each caller names the program itself,
    # and a path it passes is one it has checked.
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout, check=False)  # NOSONAR
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise RuntimeError(f'{argv[0]} failed: {said[-1] if said else f"exit code {done.returncode}"}')
    return done.stdout


def device_of(by_id, folder=BY_ID):
    """/dev/<name> of the disk with this by-id name, or None when it is not plugged in."""
    if not by_id or '/' in by_id or by_id in ('.', '..'):
        return None
    link = Path(folder) / by_id
    if not link.is_symlink():
        return None
    return os.path.realpath(link)


def recheck(by_id, serial, size_bytes, minimum_bytes, config, folder=BY_ID, look=None, released=None):
    """The disk as it is right now, or Refused: the same disk (by-id, serial and size), no
    refusal (`released`: refusal's own), and nothing holding it."""
    path = device_of(by_id, folder)
    if not path:
        raise Refused('unknown', 'The disk is not plugged in any more.')
    if testing() != os.path.basename(path).startswith('loop'):
        raise Refused('unknown', 'Only loop devices are written to while testing, and never one otherwise.')
    world = (look or world_now)(config)
    if folder != BY_ID:
        world['by_id'] = by_id_names(folder)
    rows = [row for row in describe(world) if row['dev'] == os.path.basename(path)]
    if len(rows) != 1:
        raise Refused('unknown', 'NekoServer could not find the disk again.')
    row = rows[0]
    if row['by_id'] != by_id or row['serial'] != serial or row['size_bytes'] != int(size_bytes):
        raise Refused('unknown', 'Another disk is plugged in where this one was.' + AND_NOTHING_ERASED)
    why = refusal(row, minimum_bytes, released)
    if why:
        raise Refused(why['code'], why['words'])
    try:
        os.close(os.open(path, os.O_RDONLY | os.O_EXCL))
    except OSError as error:
        raise Refused('busy', 'Linux is using the disk right now.' + AND_NOTHING_ERASED) from error
    return row


# Said in place of the promise when a disk is refused after its erase had begun.
ERASE_BEGUN = ' NekoServer had already begun to erase it, so what was on it may be lost.'


def checked_before_write(check, written):
    """`check()` (the disk as it is now, or Refused) before the next write; once something was written
    (`written`), a refusal no longer promises that nothing was erased."""
    try:
        return check()
    except Refused as refused:
        if not written:
            raise
        raise Refused(refused.code, refused.words + ERASE_BEGUN, begun=True) from refused


def settle():
    run(['udevadm', 'settle', '--timeout=60'])


def partition_path(by_id, number, folder=BY_ID):
    """/dev/<partition> number `number` of the disk, once udev has made it."""
    settle()
    link = Path(folder) / f'{by_id}-part{number}'
    if link.is_symlink():
        return os.path.realpath(link)
    disk = device_of(by_id, folder)
    shown = f'{disk}p{number}' if disk[-1].isdecimal() else f'{disk}{number}'
    if not Path(shown).exists():
        raise RuntimeError(f'The new partition {number} of {by_id} did not appear')
    return shown


def member_table(like_disk):
    """The partition table of a mirror's present member, as sfdisk writes it to the new
    disk: the same partitions, with new ids, and its end where the new disk ends."""
    kept = []
    for line in run(['sfdisk', '--dump', like_disk]).splitlines():
        if line.startswith(('label-id:', 'device:', 'last-lba:')):
            continue
        if line.startswith('/dev/'):
            fields = [f.strip() for f in line.split(':', 1)[1].split(',')]
            line = ', '.join(f for f in fields if not f.startswith('uuid='))
        kept.append(line)
    return '\n'.join(kept) + '\n'


# What a partition table takes at both ends of a disk: sfdisk starts the first partition 1 MiB in.
TABLE_ROOM = 2 * 2**20
# Left unused at the end of each drive NekoServer prepares, after the filesystem: a second
# drive of the "same" size may be a little smaller, and could not mirror this one otherwise.
SPARE_END = 128 * 2**20


def filesystem_size(part):
    """The size for a new filesystem on the partition `part`, as mkfs.ext4 takes it: all of
    it but SPARE_END."""
    size = int(run(['blockdev', '--getsize64', part]))
    return f'{(size - SPARE_END) // 1024}k'


def erase(
    by_id,
    serial,
    size_bytes,
    layout='data',
    like=None,
    label=None,
    *,
    config=None,
    minimum_bytes=None,
    journal=None,
    folder=BY_ID,
    look=None,
    proof=None,
    uuid=None,
    partuuid=None,
    part_size=None,
    array_size=None,
    released=None,
):
    """Erase the disk named by `by_id` (its `serial` and `size_bytes` as the person saw
    them) and lay it out; returns the device to use: the new ext4 partition (`data`; the
    filesystem ends SPARE_END before it does), or
    for a mirror (`mirror_member`, `like` a present member's /dev path) a partition like
    that member's or, when the members are whole disks, the disk itself; or for the second drive
    of a mirror not made yet (`mirror_second`, mirror_make.py) one empty partition, `part_size` bytes
    or, on a disk without that much, all of it; or for the drive the media drive moves to
    (`mirror_first`, mirror_copy.py) such a partition, in a mirror of that one drive, `array_size`
    bytes of it, which holds the new ext4 filesystem. `released`: refusal's own. `journal(fields)`
    is told each step's new ids before the step writes, so a cut-off erase is recognised
    and never run again. Raises Refused before anything is written to a disk that may not be.

    `proof(row)`: for a disk that is prepared because nothing is on it (`data` only): asked
    right before the first write, with the disk as it is then, and raises Refused unless
    nothing is. The disk is not wiped first: there is nothing to wipe. `uuid` and `partuuid`:
    the new filesystem's and partition's IDs, when they were made up before."""
    import uuid as uuids

    config = config or {}
    minimum = FACTS['min_bytes'] if minimum_bytes is None else minimum_bytes
    tell = journal or (lambda fields: None)
    written = []  # the programs that wrote to the disk so far (checked_before_write)

    def checked():
        return checked_before_write(
            lambda: recheck(by_id, serial, size_bytes, minimum, config, folder, look, released), written
        )

    def write(argv, **given):
        written.append(argv[0])  # noted first: a write that fails part-way may have written
        run(argv, **given)

    row = checked()
    disk = row['path']
    if layout == 'mirror_member':
        return mirror_layout(by_id, disk, like, checked, tell, folder, write)
    if layout not in ('data', 'mirror_second', 'mirror_first'):
        raise ValueError(f'unknown layout {layout}')
    partuuid, fsuuid = partuuid or str(uuids.uuid4()), uuid or str(uuids.uuid4())
    tell({'phase': 'erase', 'partuuid': partuuid, 'uuid': fsuuid})
    if proof:
        proof(row)  # may take a minute: the disk is found again (checked) after it, before the write
    else:
        wipe_all(row, checked, write)
    tell({'phase': 'partition', 'partuuid': partuuid, 'uuid': fsuuid})
    checked()
    fits = part_size and part_size + TABLE_ROOM <= row['size_bytes']
    write(
        ['sfdisk', '--wipe', 'always', '--wipe-partitions', 'always', disk],
        stdin=f'label: gpt\ntype={LINUX_DATA}, uuid={partuuid}' + (f', size={part_size // 512}\n' if fits else '\n'),
    )
    part = partition_path(by_id, 1, folder)
    if layout == 'mirror_second':
        return part
    if layout == 'mirror_first':
        checked()
        mirror_of_one(part, array_size, (label or LABEL)[:16], fsuuid, write)
        return part
    tell({'phase': 'format', 'partuuid': partuuid, 'uuid': fsuuid, 'partition': part})
    size = filesystem_size(part)
    checked()
    write(['mkfs.ext4', '-q', '-L', (label or LABEL)[:16], '-U', fsuuid, part, size])
    settle()
    return part


def mirror_of_one(part, size, label, fsuuid, write):
    """A mirror of the one drive that has the new partition `part`, `size` bytes of it, with a new
    ext4 filesystem on it. The disk is not checked again before mkfs: the running array holds it
    now, so nothing else can, and the filesystem goes into the array that has this partition."""
    import mirror_add
    import mirror_make

    write(mirror_make.one_drive_command(part, size))
    settle()
    array = mirror_add.array_with(mirror_add.SYS_BLOCK, Path(part).name)
    if array is None:
        raise RuntimeError(f'The mirror on {part} did not start')
    write(['mkfs.ext4', '-q', '-L', label, '-U', fsuuid, array['dev']])
    # The move finds the new filesystem by its UUID, right after this: Linux looks at the array again.
    run(['udevadm', 'trigger', '--action=change', f'--name-match={array["dev"]}'])
    settle()


def wipe_all(row, checked, write):
    """Every signature on the disk `row` (a `describe` row) taken away: its partitions' first."""
    disk = row['path']
    for found in reversed(row['filesystems']):
        if found.get('path') and found['path'] != disk:
            checked()
            write(['wipefs', '--all', found['path']])
    checked()
    write(['wipefs', '--all', disk])


def mirror_layout(by_id, disk, like, checked, tell, folder, write):
    """The new disk laid out like a present member `like` of the mirror (/dev path)."""
    if not like:
        raise ValueError('a mirror member is laid out like a present one: name it (like=)')
    # Asked of a running member, lsblk (util-linux 2.42) lists the array it holds first:
    # only the member's own row says how it is laid out. Without one, nothing is erased
    # (the first row would be the array, and the new disk laid out whole).
    rows = json.loads(run(['lsblk', '-J', '-o', 'PATH,TYPE,PKNAME,PARTN', like]))['blockdevices']
    real = os.path.realpath(like)
    shown = next((row for row in rows if os.path.realpath(row.get('path') or '') == real), None)
    if shown is None:
        raise Refused('unknown', f'NekoServer could not read how {like} is laid out.' + AND_NOTHING_ERASED)
    tell({'phase': 'erase', 'like': like})
    checked()
    write(['wipefs', '--all', disk])
    if shown.get('type') != 'part':
        return disk
    number = int(shown['partn'])
    tell({'phase': 'partition', 'like': like})
    checked()
    write(
        ['sfdisk', '--wipe', 'always', '--wipe-partitions', 'always', disk],
        stdin=member_table(f'/dev/{shown["pkname"]}'),
    )
    return partition_path(by_id, number, folder)


# ---- the kinds of data and their places --------------------------------------------------

FACTS = SHARED.get('storage_jobs', {})
FORMAT = 'neko-storage-v1'
STATE = Path(FACTS.get('state', '/etc/nekoserver-backups/storage'))
KINDS = ('backups', 'photos', 'movies', 'music', 'cloud')
# A kind's name as a sentence says it, the same as its card on the Drives page (storage.rs kind_name):
# a name, so no sentence changes its grammar for it ("everything in Photos", "Move Music to …").
# (neko_common.DATA_WORDS has the plain words, and CONFIRM_KINDS those a person types, which stay
# when these change.)
KIND_NAMES = {
    'backups': 'Backups',
    'photos': 'Photos',
    'movies': 'Films and shows',
    'music': 'Music',
    'cloud': NEXTCLOUD_FILES,
}


PLACE_WORDS = {'ssd': 'Apps drive', 'media': 'Media drive'}
# Room left free on the new drive beyond what is moved (as migrate.MARGIN).
MARGIN = 1.05
OLD_COPY = re.compile(r'nekoserver-old-(backups|photos|movies|music|cloud)-([0-9a-f]{16})')


def place_words(place):
    return PLACE_WORDS.get(place) or f'Extra drive {place}'


AWAY_WORDS = {
    'missing': '{drive} is not connected: your server finds nothing at {root}.',
    'other': '{drive} is not connected: a different drive is connected in its place, at {root}.',
}
PLUG_IN = 'Plug {drive} back in (the same drive), then try again.'


class Away(RuntimeError):
    """A drive the job needs is not there. Before the commit point the job is
    undone; after it, the journal stays and the start finishes it without that drive."""

    def __init__(self, place, words):
        super().__init__(words)
        self.place, self.advice = place, PLUG_IN.format(drive=place_words(place))


def away(config, place):
    """Why the drive `place` can't be used now, in words, or None (neko_common.drive_away)."""
    from neko_common import drive_away

    why = drive_away(config, place)
    if why is None:
        return None
    try:
        root = root_of(config, place)
    except RuntimeError:
        root = place
    return AWAY_WORDS[why].format(drive=place_words(place), root=root)


def left_behind(config, place):
    """The folder of the drive `place` when that drive was pulled and only its dead mount is left
    there, else None. `away` does not call that away: a job at work must then stop with its journal
    kept, so the next start, with the dead mount gone, undoes it whole."""
    from neko_common import mount_left_behind

    if away(config, place):
        return None
    root = root_of(config, place)
    return root if mount_left_behind(root) else None


def let_go_of_dead_mounts(job, places):
    """The mount each pulled drive of `places` left behind taken away, as drive_return.rs remount
    does: the drive is then away for every step, and none stops on its input/output errors."""
    for root in filter(None, (left_behind(job.config, place) for place in places)):
        try:
            run(['umount', '-l', str(root)])
        except RuntimeError as error:
            job.out(f'The old connection at {root} could not be closed: {error}')


def need(job, *places):
    """Each drive the next step reads or writes is there, or Away: checked before a job
    starts and again before each write, as a drive can go away in the middle of a job."""
    for place in dict.fromkeys(p for p in places if p):
        words = away(job.config, place)
        if words:
            raise Away(place, words)


def place_of(config, kind):
    """Where a kind of data is: "ssd", "media" or an extra drive's name."""
    from neko_common import location

    if kind == 'backups':
        return (config.get('locations') or {}).get('backups', 'media')
    return location(config, kind)


def kind_folders(kind):
    """The folders of a kind, as folders of the drive it is on."""
    from placement import BACKUP, DATA_FOLDERS

    return tuple(DATA_FOLDERS[BACKUP if kind == 'backups' else kind])


def inner_names(kind, rel):
    """The names in a kind's folder `rel` that are another kind's folders (for example, the films'
    downloads folder holds the music's downloads folder, which qBittorrent needs on the
    music's drive): never copied, compared, retired or moved with it, and never in the
    way of it."""
    names = set()
    for other in KINDS:
        if other != kind:
            for folder in kind_folders(other):
                if folder.startswith(rel + '/'):
                    names.add(folder[len(rel) + 1 :].split('/')[0])
    return tuple(sorted(names))


def kind_skips(kind):
    """inner_names for each folder of a kind, in the order of kind_folders."""
    return [inner_names(kind, rel) for rel in kind_folders(kind)]


def own_entries(folder, skip=()):
    """What a kind's folder holds that is its own (another kind's folder in it left out)."""
    try:
        return sorted(entry for entry in Path(folder).iterdir() if entry.name not in skip)
    except OSError:
        return []


def copy_skip(skip):
    """The keyword migrate.copy and migrate.differences take for `skip` (none when empty)."""
    return {'skip': skip} if skip else {}


def move_folder(source, target, skip=()):
    """A kind's folder moved on one drive: one rename, or, when another kind's folder is in
    it or at the target (`skip`), its own entries one by one, the other kind's left where it
    is. Done again after a power cut, it goes on with what is left."""
    source, target = Path(source), Path(target)
    if not skip or (not target.exists() and not any((source / name).exists() for name in skip)):
        os.rename(source, target)
        return
    if not target.exists():
        made_like(target, source)
    for entry in own_entries(source, skip):
        if (target / entry.name).exists() or (target / entry.name).is_symlink():
            raise RuntimeError(f'{target / entry.name} is in the way: it is there already.')
        os.rename(entry, target / entry.name)
    if not any(source.iterdir()):
        source.rmdir()


def made_like(folder, like):
    """A new folder with the mode and owner of the folder `like`."""
    import stat

    held = like.stat()
    folder.mkdir()
    os.chmod(folder, stat.S_IMODE(held.st_mode))
    if os.geteuid() == 0:
        os.chown(folder, held.st_uid, held.st_gid, follow_symlinks=False)


def places(config):
    from neko_common import extra_drives

    return ['ssd', 'media', *sorted(extra_drives(config))]


def root_of(config, place):
    from neko_common import drive_folder

    return Path(drive_folder(config, place))


def own_drive_path(config, path):
    """`path`, read from one of NekoServer's own records (a journal, a waiting work), as a Path when
    it is inside one of the drives' folders and reached through no link (its real path is the path
    itself); None for anything else, which a job never touches."""
    from neko_common import place_holding

    real = os.path.realpath(path)
    place = place_holding(config, real)
    root = os.path.realpath(root_of(config, place)) if place else None
    if root is None or real != os.path.abspath(path) or not real.startswith(root + os.sep):
        return None
    return Path(real)


def du(paths):
    """Bytes the folders hold (one filesystem each; a missing folder holds nothing)."""
    import subprocess

    there = [str(p) for p in paths if Path(p).exists()]
    if not there:
        return 0
    shown = subprocess.run(['du', '-s', '-b', '-x', '-c', *there], capture_output=True, text=True, check=False)
    lines = shown.stdout.strip().splitlines()
    return int(lines[-1].split()[0]) if lines else 0


def free_bytes(folder):
    found = os.statvfs(folder)
    return found.f_bavail * found.f_frsize


def same_drive(a, b):
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def target_problem(config, kind, to, size):
    """Why `kind` (holding `size` bytes) can't move to the place `to`, or None."""
    root = root_of(config, to)
    if kind == 'backups' and to == 'ssd':
        return 'Your backups are copies of what is on the Apps drive, so they must be on another drive.'
    gone = away(config, to)
    if gone:
        return gone
    if same_drive(root, root_of(config, place_of(config, kind))):
        return filled('Everything in {kind} is on this drive already.', kind=KIND_NAMES[kind])
    need, free = int(size * MARGIN), free_bytes(root)
    if free < need:
        return filled(
            'Not enough room: this needs {need}, and {drive} has {free} free.',
            need=size_words(need),
            drive=place_words(to),
            free=size_words(free),
        )
    return None


def targets(config, kind, size, weak=None):
    found = []
    for to in places(config):
        if to == place_of(config, kind):
            continue
        why = target_problem(config, kind, to, size)
        found.append(
            {
                'to': to,
                'words': place_words(to),
                'ok': why is None,
                'why_not': why,
                # Said before the move (no tick: moving files off a failing mirror is
                # a sensible rescue, and the cost is a slower rebuild, not lost files).
                'mirror_words': weak_words(weak or {}, to, place_of(config, kind)),
                **(beside_of(config, kind, to) if why is None else {'beside': [], 'beside_words': None}),
            }
        )
    return found


def mirror_arrays():
    """Every mirror on this server now (mirror_add.arrays_now)."""
    import mirror_add

    return mirror_add.arrays_now(ran, mirror_add.SYS_BLOCK)


def weak_mirrors(config, arrays):
    """{place: how} for each drive of the settings on a mirror of `arrays` that lost a
    drive ("lost") or is being rebuilt ("rebuilding")."""
    import types

    import mirror_add
    from neko_common import place_holding

    found = {}
    for array in arrays:
        if not array.get('degraded'):
            continue
        folder = mirror_add.mirror_folder(array, types.SimpleNamespace(run=ran))
        place = folder and place_holding(config, folder)
        if place:
            found[place] = 'rebuilding' if array.get('rebuilding') else 'lost'
    return found


# What a move onto or off a weak mirror says before it, by how the mirror is (weak_mirrors), and after it.
WEAK_WORDS = {
    'lost': (
        '{drive} is a mirror that has lost a drive. Moving files onto it or off it now slows its rebuild down, so '
        'your files stay on one drive for longer. Unless you need to move them now, wait until the Drives page shows '
        'the mirror is healthy.'
    ),
    'rebuilding': (
        '{drive} is a mirror that is being rebuilt. Moving files onto it or off it now slows the rebuild down, so '
        'your files stay on one drive for longer. Unless you need to move them now, wait until the Drives page shows '
        'the mirror is healthy.'
    ),
}
WEAK_DONE_WORDS = {
    'lost': (
        '{drive} is a mirror that has lost a drive, so this made its rebuild slower. Keep your server on until the '
        'Drives page shows the mirror is healthy.'
    ),
    'rebuilding': (
        '{drive} is a mirror that is being rebuilt, so this made the rebuild slower. Keep your server on until the '
        'Drives page shows the mirror is healthy.'
    ),
}


def weak_words(weak, *places_, done=False):
    """What a move onto or off a mirror that lost a drive (or is being rebuilt) says before it
    (or, `done`, after it), or None."""
    place = next((p for p in places_ if p in weak), None)
    if place is None:
        return None
    return filled((WEAK_DONE_WORDS if done else WEAK_WORDS)[weak[place]], drive=place_words(place))


def mirror_needing(row):
    """The mirror that lost a drive and could take the disk `row` as its replacement, or None."""
    return next(
        (
            a
            for a in mirror_arrays()
            if a['degraded'] and not a['rebuilding'] and a['min_bytes'] and refusal(row, a['min_bytes']) is None
        ),
        None,
    )


def beside_of(config, kind, to):
    """What the page shows of a move of `kind` to `to` that backs kinds up on their own
    drive: which (beside_backups) and the words its window says."""
    beside = beside_backups(config, kind, to)
    return {'beside': beside, 'beside_words': beside_words(config, beside) if beside else None}


# What the backups protect on the drive they go to: the photos (their archive) and the
# music (its nightly copy). A backup on the drive it protects is no help when that drive
# is lost (backup_plan.same_drive, the backups page's "same drive").
BACKED_UP = ('photos', 'music')


def backed_up_here(config, kind):
    """This server backs `kind` up onto the backups' drive."""
    from neko_common import media_group, music_backed_up

    return media_group(config, 'photos') if kind == 'photos' else music_backed_up(config)


def on_one_drive(config, a, b):
    try:
        return same_drive(root_of(config, a), root_of(config, b))
    except (RuntimeError, KeyError, TypeError):
        return False


def beside_backups(config, kind, to):
    """The kinds that would be backed up on the drive they are on once `kind` is on `to`
    and are not now: the backups moved onto the photos' or the music's drive, or the
    photos or the music moved onto the backups' drive."""
    if kind == 'backups':
        return [
            k
            for k in BACKED_UP
            if backed_up_here(config, k)
            and on_one_drive(config, place_of(config, k), to)
            and not on_one_drive(config, place_of(config, k), place_of(config, 'backups'))
        ]
    if kind in BACKED_UP and backed_up_here(config, kind):
        backups = place_of(config, 'backups')
        if on_one_drive(config, to, backups) and not on_one_drive(config, place_of(config, kind), backups):
            return [kind]
    return []


def beside_now(config):
    """The kinds backed up on the drive they are on now (the Drives page's "same drive")."""
    backups = place_of(config, 'backups')
    return [k for k in BACKED_UP if backed_up_here(config, k) and on_one_drive(config, place_of(config, k), backups)]


def weekly_copy_drive(config):
    import placement

    try:
        return placement.drive_of(config, placement.OFFLINE, placement.DATA)
    except (KeyError, RuntimeError):
        return None


def beside_words(config, kinds):
    """What the move window says of a move that backs `kinds` up on their own drive."""
    said = filled(
        'The backup of {kinds} would then be on the same drive as the files it backs up. That backup protects you '
        'from a mistake, like a file deleted or changed, but not from losing that drive.',
        kinds=said_list([KIND_NAMES[k] for k in kinds]),
    )
    if 'photos' in kinds:
        said += (
            ' Only the weekly USB copy of Photos would survive losing it.'
            if weekly_copy_drive(config)
            else ' Only a weekly USB copy of Photos would survive losing it, and no USB backup drive is set up yet.'
        )
    if 'music' in kinds:
        said += ' Music is not in the weekly USB copy, so losing that drive would lose your music and its backup.'
    return said


def old_copies(config, measure=du):
    """The copies a move left behind, on every drive: one folder each."""
    found = []
    for place in places(config):
        try:
            entries = sorted(root_of(config, place).iterdir())
        except OSError:
            continue
        for entry in entries:
            matched = OLD_COPY.fullmatch(entry.name)
            if not matched or entry.is_symlink() or not entry.is_dir():
                continue
            kind, copy = matched.groups()
            found.append(
                {
                    'kind': kind,
                    'copy': copy,
                    # What the page names it by for its delete: changes with what it holds.
                    'id': copy_id(entry),
                    'place': place,
                    'place_words': place_words(place),
                    'path': str(entry),
                    'bytes': measure([entry]),
                    'at': entry.stat().st_mtime,
                    'delete_words': delete_words(kind),
                }
            )
    return found


def copy_id(path, at=None):
    """The id the page names an old copy by when it asks to delete it (as kept_id for set-aside
    files): it changes with what the old copy holds, so a page drawn before a file was added to it
    or changed in it never deletes it. `at`: where it is now, when it was renamed since."""
    import migrate

    try:
        now = migrate.contents(at or path)
    except OSError:
        now = None
    return kept_id({'path': str(path)}, now)


def remembered_copies(config, before):
    """The old copies the look `before` (the last one) knew on drives that are away now:
    their folders can't be listed while the drive is away, yet the copy is still on it.
    Kept from look to look until the drive is back (then listed again) or given up."""
    found = []
    for copy_ in (before or {}).get('old_copies') or []:
        place, path = copy_.get('place'), Path(str(copy_.get('path') or ''))
        if place in places(config) and OLD_COPY.fullmatch(path.name) and away(config, place):
            found.append(dict(copy_, drive_away=True))
    return found


def copy_away(config, copy_):
    """Why nothing can be done with an old copy now because its drive is away, or None."""
    gone = copy_.get('drive_away') and away(config, copy_['place'])
    return f'{gone} {PLUG_IN.format(drive=place_words(copy_["place"]))}' if gone else None


# The old copies that hold files which may be in no other place, and why: one an undone move
# back gave back with what the apps had written at the new place since (undo_lost_switch), or
# the folders of a drive that was away while the files were moved back from it, retired when
# it came back with what the apps had written on it before it went (do_waiting).
NEWER = 'newer.json'
# Each says only what NekoServer checked: "differ" where it compared the files, "may" where it did not.
NEWER_WORDS = {
    # A switch back to this copy that stopped half way (cause not known) and was undone (undo_lost_switch).
    'undone': (
        'A switch back to this old copy stopped half way and was undone. Your apps used this copy for a while '
        'during that switch, so it may hold files they saved in it, for example photos uploaded from a phone. '
        'Those files may exist only in this copy. Look in it and save what you need before you delete it.'
    ),
    # A move to this drive undone while the drive was away; what came back from it was copied back (do_waiting).
    'brought_back': (
        'A move to this drive was undone while the drive was not connected. When it was connected again, NekoServer '
        'copied what your apps had saved on it back to your files, without deleting anything, and set aside the '
        'older version wherever a file differed. This old copy is what was left on the drive. Look in it before you '
        'delete it.'
    ),
    # This drive was away when the files were switched back from it; its folders became this old copy later.
    'returned': (
        'This drive was not connected when your files were switched back from it. Files your apps saved on it after '
        'the move, for example films recorded since, may exist only in this old copy. Look in it and save what you '
        'need before you delete it.'
    ),
    'not_brought_back': (
        'This old copy holds what your apps saved on this drive after a move that was undone. NekoServer could not '
        'copy all of it back to your files, so this may be the only copy of some files. Look in it and save what '
        'you need before you delete it.'
    ),
    # only_here_check compared it file by file: missing from your files, or with other contents.
    'only_here': (
        'NekoServer compared this copy with your files. Some files in it are missing from your files now, or differ '
        'from the versions there. Save any you want to keep before you delete this copy.'
    ),
    'changed': (
        'Something in this old copy changed after the move: a file was added or changed, by hand or by an app. That '
        'file may exist only in this copy. Look in it and save what you need before you delete it.'
    ),
    # Never compared: no record of what the move left in it.
    'no_record': (
        'NekoServer cannot tell whether every file in this old copy is also in your files now: it has no list of '
        'what the move left in it (an earlier version of NekoServer made it, or the move stopped half way), and it '
        'has not compared them. Files in it may differ from your files or exist only here. Look in it and save what '
        'you need before you delete it.'
    ),
    'outside': (
        'This old copy holds files outside the folders NekoServer moved, for example a file someone put in it. Those '
        'files may exist only in this copy. Look in it and save what you need before you delete it.'
    ),
}


def newer_copies(state):
    return set(newer_why(state))


def newer_why(state):
    """{path: why} of the old copies noted (an rc.13 note without its why: an undone move back)."""
    paths_ = (read_state(NEWER, state) or {}).get('paths') or []
    return dict.fromkeys(paths_, 'undone') if isinstance(paths_, list) else dict(paths_)


def newer_words(why):
    """What the page says, before an old copy is deleted, of why it may hold the only copy of a file
    (a key of UNPROVEN_WHY, from `unproven`), or None when it holds nothing that is not somewhere
    else too. Deleting it then needs the tick (saved_ok), which delete_old checks itself."""
    return NEWER_WORDS.get(why, NEWER_WORDS['changed']) if why else None


def note_newer(state, path, held=True, why='undone'):
    """The old copy at `path` noted as holding files that may be in no other place (`held`, for
    the reason `why`), or no longer."""
    noted = newer_why(state)
    wanted = {**noted, path: why} if held else {p: w for p, w in noted.items() if p != path}
    if wanted != noted:
        write_state(NEWER, {'paths': wanted}, state)


# The record of what an old copy holds exactly as its move copied it (old-<kind>-<id>.json,
# one per old copy): its entries with these prints are at the place the files went to as
# well. Move back is offered only into an old copy whose every entry is in its record, still
# with its print: then all of it is somewhere else too, and the move back may follow what was
# changed and deleted there since (its last copy deletes in the old copy). Any other old copy
# may hold files in no other place, and nothing is ever copied into it.
COPY_RECORD = 'old-{kind}-{id}.json'


def copy_record(state, kind, copy, path):
    """The record of the old copy at `path`, as {name: print} per kind folder, or None."""
    record = read_state(COPY_RECORD.format(kind=kind, id=copy), state) or {}
    return record.get('names') if record.get('path') == str(path) else None


UNPROVEN_WHY = {
    'undone': 'It may hold what your apps saved during a switch back to it that was undone.',
    'brought_back': 'It was made for a move that was undone while this drive was not connected.',
    'not_brought_back': 'It holds what your apps saved on this drive after a move that was undone.',
    'returned': 'It may hold what your apps saved on this drive before the drive was disconnected.',
    'no_record': 'NekoServer has no list of what it held when it was made.',
    'only_here': 'It holds files that are missing from your files now, or that differ from them.',
    'changed': 'Something in it changed after the move.',
}


def unproven(state, found, config, base=None):
    """Why the old copy `found` may hold files that are in no other place (a key of UNPROVEN_WHY), or
    None when its record shows every entry in it exactly as its move left it. `base`: the folder
    it is in now, when Move back has renamed it already (its record names it by its own name)."""
    noted = newer_why(state).get(found['path'])
    if noted:
        return noted if noted in UNPROVEN_WHY else 'undone'
    record = copy_record(state, found['kind'], found['copy'], found['path'])
    if record is None:
        return 'no_record'
    folders = zip(paths(config, found['kind'], found['place'], base or found['path']), kind_skips(found['kind']))
    for n, (folder, skip) in enumerate(folders):
        known = record[n] if n < len(record) else None
        if any(e.name not in unchanged(folder, skip, known) for e in own_entries(folder, skip)):
            return 'changed'
    return None


def outside_flag(found):
    """'outside' when the old copy `found` holds anything outside the kind's folders (or can not be
    looked at), else None."""
    try:
        return 'outside' if outside_entries(found['kind'], found['path']) else None
    except OSError:
        return 'outside'


def unproven_words(found, why):
    """What the page and the job say of an old copy Move back is not offered for, with the way
    that is always open: an ordinary move to that drive, which copies into a new folder of its
    own and changes nothing in the old copy."""
    return filled(
        'Switching back to this old copy is not offered. {why} Copying into it could lose files that exist only '
        'there. To have {kind} on {drive} again, press Move to… and choose {drive}. That copies everything in {kind} '
        'into a new folder there and leaves this old copy as it is, in {path}.',
        why=UNPROVEN_WHY[why],
        kind=KIND_NAMES[found['kind']],
        drive=place_words(found['place']),
        path=found['path'],
    )


# Why a delete must wait (delete_problem), for an old copy and for set-aside files: (drive away, unreadable).
DELETE_PROBLEMS = {
    'old_copy': (
        '{gone} Everything in {kind} is on that drive, so this old copy may be the only copy of it you can reach.',
        'NekoServer cannot read {kind} on {drive} right now, so this old copy may be the only copy of it you can '
        'reach. {trouble}',
    ),
    'set_aside': (
        '{gone} Everything in {kind} is on that drive, so these set-aside files may be the only copy you can reach.',
        'NekoServer cannot read {kind} on {drive} right now, so these set-aside files may be the only copy you can '
        'reach. {trouble}',
    ),
}


def delete_problem(config, kind, what='old_copy'):
    """Why an old copy of `kind` (or set-aside files, `what`) must not be deleted now, or None: the
    drive with the files of that kind now is away, or their folders there cannot be read. The old
    copy may then be the only copy within reach (that drive may never come back), so it is kept."""
    here = place_of(config, kind)
    away_words, unread_words = DELETE_PROBLEMS[what]
    gone = away(config, here)
    if gone:
        return filled(away_words, gone=gone, kind=KIND_NAMES[kind])
    for folder in paths(config, kind, here):
        try:
            os.listdir(folder)
        except FileNotFoundError:
            continue  # a folder the kind has none of
        except OSError as error:
            return filled(
                unread_words, kind=KIND_NAMES[kind], drive=place_words(here), trouble=trouble_words(error, config)
            )
    return None


def back_problem(config, found, state=None):
    """Why the kind can't go back to the old copy `found`, or None: the copy is on the drive
    the kind is on now (it was moved back there another way since), so a move back would copy
    onto the same drive and find its own files in the way; or it may hold files in no other
    place (unproven), so Move back must not copy into it. A drive that is away is never
    compared: a "Move back" from a lost drive is the way out (it copies nothing into the copy)."""
    same = same_place_words(config, found)
    if same:
        return same
    why = None if away(config, place_of(config, found['kind'])) else unproven(state, found, config)
    if why:
        return unproven_words(found, why)
    # Move back copies into the old copy, then puts it at the kind's folders there: they must be empty.
    return held_problem(config, found['kind'], found['place'])


def same_place_words(config, found):
    """Why the old copy `found` is no place to move back to because the kind is on its drive now."""
    kind, to = found['kind'], found['place']
    here = place_of(config, kind)
    if to == here or (not away(config, here) and same_drive(root_of(config, to), root_of(config, here))):
        return filled(
            'This old copy is on {drive}, and everything in {kind} is on that drive now, so there is nothing to switch '
            'back to. Press Delete old copy if you no longer need it.',
            drive=place_words(to),
            kind=KIND_NAMES[kind],
        )
    return None


def looked_again(job):
    """A new look, written before the job says how it ended. The page takes the look that is
    there when it sees the job's end; a look takes a few seconds (it measures each kind), so
    one written after the result would come too late and the page would show the old one
    (no "Move back" or "Delete the old copy" after a move). A look that can not be made
    never costs the job its result."""
    try:
        write_state(LOOK, look(job.config, state=job.state), job.state)
    except Exception as error:  # noqa: BLE001
        job.out(f'The disks could not be scanned after the change: {error}')


def release_problem(config, drive, copies):
    """Why the extra drive `drive` can't be given up now, or None. An old copy on it while it
    is away is said apart (away_copy_words)."""
    from neko_common import INSTALL_SECTION

    for kind in KINDS:
        if place_of(config, kind) == drive:
            return filled(
                'Everything in {kind} is on this drive. First move it to another drive with Move to… on the {kind} card.',
                kind=KIND_NAMES[kind],
            )
    if drive in (config.get(INSTALL_SECTION) or {}).values():
        return 'Some apps store their settings on it. Move them to another drive in setup first.'
    if any(c['place'] == drive and not c.get('drive_away') for c in copies):
        return 'An old copy is on it. First press Delete old copy, or switch your files back to it.'
    if folders_on(config, drive):
        return (
            'NekoServer uses a folder of films, shows or music on it. Press Disconnect folder for it on the Media '
            'folders page first.'
        )
    return None


def away_copy_words(drive, copies, state=None):
    """What "Stop using this drive" on a drive that is away says first, or None: the old copies
    the last look found on it, or the folders a move left there to become one when it is
    back. Connected, the same press is refused; away, the drive may be gone for good, so it
    goes on once the owner ticks (old_copy_ok) that NekoServer then forgets them."""
    kinds = [c['kind'] for c in copies if c['place'] == drive and c.get('drive_away')]
    kinds += [e.get('kind') for e in waiting(state) if e.get('job') == 'retire' and e.get('here') == drive]
    kinds = [k for k in dict.fromkeys(kinds) if k in KIND_NAMES]
    if not kinds:
        return None
    return filled(
        'An old copy of {kinds} is on this drive, left there by a move. Plug the drive in, then press Delete old copy '
        'or switch back to it first. If the drive is gone for good, tick that NekoServer will forget that old copy, '
        'and press Stop using this drive again.',
        kinds=said_list([KIND_NAMES[k] for k in kinds]),
    )


def folders_on(config, drive):
    """The person's own media folders (setup's existing-media question and the Media folders
    page: "placement" … "extra") that are on this drive: their binds name a path there."""
    from existing_media import listed_extras

    root = Path(os.path.realpath(root_of(config, drive)))
    saved = config.get('placement') if isinstance(config.get('placement'), dict) else {}
    found = []
    for row in ('movies', 'music'):
        for entry in listed_extras(saved, row):
            path = entry.get('path') if isinstance(entry, dict) else entry
            if isinstance(path, str) and root in (Path(os.path.realpath(path)), *Path(os.path.realpath(path)).parents):
                found.append(path)
    return found


# ---- what a job kept aside -------------------------------------------------------------------
# Nothing is ever put inside a library folder that an app did not put there. Where a copy that
# deletes nothing replaces a file that differs on both sides (the finish after a power cut, the
# copy back when a move is undone, what comes back from a drive that was away), the version it
# replaces goes into a folder of its own at the top of that drive, one per pass. A copy a job
# could not delete when it was undone (its new copy, or entries it had put in place that changed
# since) stays where it is. Each is recorded here with its fingerprint, shown on the Drives page,
# and deleted from there only while it is still exactly what was recorded.

KEPT_RECORD = 'kept.json'
KEPT_FOLDER = 'nekoserver-kept-{kind}-{id}-{n}'
KEPT_WORDS_OF = {
    'finish': (
        'Older versions of files that were replaced while a move that had stopped half way was finished. The version '
        'your apps use now was kept in place. Look in it before you delete it.'
    ),
    'undo': (
        'Older versions of files at the old place. They were replaced while a move was undone, by what the apps had '
        'saved at the new place. Look in it before you delete it.'
    ),
    'bring_back': (
        'Older versions of files. They were replaced while NekoServer copied back what the apps had saved on a '
        'drive that was not connected. Look in it before you delete it.'
    ),
    'new_copy': (
        'The copy NekoServer made for a move that was undone. Your apps may have saved files in it. If you delete it '
        'without the tick, NekoServer first checks that every file in it is also in your files.'
    ),
    # The same copy when NekoServer found in it what may be in no other place (kept_needs_tick).
    'new_copy_tick': (
        'The copy NekoServer made for a move that was undone. It may hold files that are in no other place. Look in '
        'it and save what you need before you delete it.'
    ),
    'back': (
        'Files that a switch back replaced or removed in the old copy while it brought the copy up to date. They '
        'may be the only copy of a version. Look in it before you delete it.'
    ),
    'left': (
        'What a move that was undone had put in place, and that changed afterwards. So NekoServer left it there. '
        'Look at it before you delete it.'
    ),
}


def kept_entries(state):
    return list((read_state(KEPT_RECORD, state) or {}).get('entries') or [])


def kept_save(state, entries):
    write_state(KEPT_RECORD, {'entries': entries}, state)


def kept_print(entry):
    """The fingerprint of what a kept entry holds now (migrate.contents; for named entries, theirs),
    or None when it is not there or can not be read."""
    import hashlib

    import migrate

    try:
        if entry.get('names') is None:
            return migrate.contents(entry['path'])
        seen = [(name, entry_print(Path(entry['path']) / name)) for name in sorted(entry['names'])]
        return hashlib.sha256(repr(seen).encode()).hexdigest()
    except OSError:
        return None


def kept_id(entry, now):
    """The id the page names a kept entry by: it changes with what it holds, so a delete pressed on
    what was shown never deletes something that changed since."""
    import hashlib

    return hashlib.sha256(f'{entry["path"]}\0{now}'.encode()).hexdigest()[:16]


def kept_pass(state, config, kind, place, job_id, step):
    """A new folder for what one copy pass replaces, made here (it was never there before: rsync
    overwrites what is in its backup folder already) and recorded before the pass begins."""
    settle_kept(state)
    root = root_of(config, place)
    for n in range(1, 1000):
        folder = root / KEPT_FOLDER.format(kind=kind, id=job_id, n=n)
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            continue
        entry = {'kind': kind, 'job': job_id, 'place': place, 'path': str(folder), 'step': step, 'print': None}
        kept_save(state, [*kept_entries(state), entry])
        return folder
    raise RuntimeError(f'NekoServer found no free name for another folder of set-aside files on {place_words(place)}')


def kept_done(state, folder):
    """A pass over: its folder taken away when it kept nothing, else its fingerprint recorded."""
    entries = kept_entries(state)
    if not any(p.is_file() or p.is_symlink() for p in Path(folder).rglob('*')):
        with contextlib.suppress(OSError):
            remove_empty(Path(folder))
        kept_save(state, [e for e in entries if e['path'] != str(folder)])
        return
    kept_save(state, [dict(e, print=kept_print(e)) if e['path'] == str(folder) else e for e in entries])


def tidy_kept(state, config):
    """The record of kept entries brought up to date at a job's end: a fingerprint taken for a pass a
    power cut stopped (settle_kept), and an entry no longer there (deleted from the page, or by
    the owner) dropped while its drive is connected."""
    settle_kept(state)
    entries = kept_entries(state)
    there = [e for e in entries if kept_there(e) or (e.get('place') and away(config, e['place']))]
    if there != entries:
        kept_save(state, there)


def settle_kept(state):
    """The fingerprint of a kept folder whose pass a power cut stopped, taken now that no pass
    writes in it."""
    entries = kept_entries(state)
    settled = [
        dict(e, print=kept_print(e)) if e.get('print') is None and Path(e['path']).exists() else e for e in entries
    ]
    if settled != entries:
        kept_save(state, settled)


def keep_left(state, config, kind, job_id, path, step, names=None, foreign=False):
    """What an undo could not delete (a new copy, or `names` in the folder `path`) recorded;
    `foreign`: a new copy found holding what is not the job's (its delete then needs the tick)."""
    from neko_common import place_holding

    entry = {'kind': kind, 'job': job_id, 'place': place_holding(config, Path(path)), 'path': str(path), 'step': step}
    if names is not None:
        entry['names'] = sorted(names)
    if foreign:
        entry['foreign'] = True
    entry['print'] = kept_print(entry)
    entries = [e for e in kept_entries(state) if (e['path'], e.get('names')) != (entry['path'], entry.get('names'))]
    kept_save(state, [*entries, entry])


def kept_needs_tick(state, entry):
    """Whether deleting a kept entry needs the tick that it was looked at, which delete_kept checks
    itself: everything but a move's new copy kept by its undo, and that copy too when the undo found
    in it what is not the job's (foreign), when a check found files only in it (newer.json), or
    when it holds anything outside the kind's folders (outside_entries)."""
    if entry.get('step') != 'new_copy' or entry.get('names') is not None or entry.get('foreign'):
        return True
    if entry['path'] in newer_why(state):
        return True
    try:
        return bool(outside_entries(entry['kind'], entry['path']))
    except OSError:
        return True


def kept_there(entry):
    """Whether anything of a kept entry is still where it was kept."""
    path = Path(entry['path'])
    if entry.get('names') is None:
        return os.path.lexists(path)
    return any(os.path.lexists(path / name) for name in entry['names'])


# A folder NekoServer names for a move, a delete or a set-aside pass, found at the top of a drive.
LEFT_NAME = re.compile(
    r'nekoserver-(?P<what>new|deleting|kept)-(?P<kind>backups|photos|movies|music|cloud)-[0-9a-f]{16}(?:-\d+)?',
    re.ASCII,
)
# The kinds whose folders on another drive may be shown as found (never the backups: their folder
# names are also folders NekoServer itself uses on the apps drive).
SHOWN_KINDS = ('photos', 'movies', 'music', 'cloud')


def set_aside(state):
    """The Set-aside files that may be deleted from the page: only what NekoServer recorded."""
    return kept_entries(state)


def found_rows(config, state):
    """What the page shows as information only, never with a Delete button: files NekoServer
    finds and did not record. Allowed, and nothing else: on a server with two drives or more, one
    of SHOWN_KINDS's own folders on a connected drive that kind is not on now (not a mount point,
    not empty, not one of the person's Media folders, not a place a change that is at work or
    stopped half way names), and a folder NekoServer named (LEFT_NAME, not the backups') that no
    record, change or waiting work names. An empty one of those is taken away (tidy_found), never
    shown."""
    journal = read_state(JOURNAL, state) or {}
    undo = journal.get('undo') or {}
    named = recorded_names(journal, state)
    busy_kind = (journal.get('request') or {}).get('kind')
    busy_places = {undo.get('here'), undo.get('to')} if journal else set()
    connected = [p for p in places(config) if not away(config, p)]
    if not any(not on_one_drive(config, a, b) for a in connected for b in connected if a != b):
        return []  # a server with one drive: nothing is on "another drive
    rows = []
    for place in connected:
        root = root_of(config, place)
        try:
            tops = sorted(root.iterdir())
        except OSError:
            continue
        rows += left_rows(place, tops, named)
        rows += other_drive_rows(config, place, busy_kind, busy_places)
    return rows


def recorded_names(journal, state):
    """Every path a change's journal (`journal`), a waiting work or a set-aside entry names."""
    named = {v for v in (journal.get('undo') or {}).values() if isinstance(v, str)}
    named |= {str(v) for e in waiting(state) for v in e.values() if isinstance(v, str)}
    named |= {e['path'] for e in kept_entries(state)}
    return named


def left_rows(place, tops, named):
    """found_rows' rows of the folders NekoServer named (LEFT_NAME, not the backups') at the top of
    `place` (`tops`) that nothing names and that are not empty."""
    rows = []
    for top in tops:
        matched = LEFT_NAME.fullmatch(top.name)
        if (
            matched
            and matched['kind'] in SHOWN_KINDS
            and top.is_dir()
            and not top.is_symlink()
            and str(top) not in named
            and any(top.iterdir())
        ):
            rows.append(found_row(matched['kind'], place, top, None))
    return rows


def other_drive_rows(config, place, busy_kind, busy_places):
    """found_rows' rows of SHOWN_KINDS's own folders on `place`, a drive that kind is not on now;
    never of the kind (`busy_kind`) a change at work or stopped half way names this drive for."""
    rows = []
    for kind in SHOWN_KINDS:
        if place_of(config, kind) == place or on_one_drive(config, place, place_of(config, kind)):
            continue
        if kind == busy_kind and place in busy_places:
            continue
        rows += own_folder_rows(config, kind, place)
    return rows


def own_folder_rows(config, kind, place):
    """The rows of a kind's own folders on `place` that hold something: not a mount point, and not
    one of the person's Media folders."""
    rows = []
    for folder, skip in zip(paths(config, kind, place), kind_skips(kind)):
        if not folder.is_dir() or folder.is_symlink() or os.path.ismount(folder) or person_folder(config, folder):
            continue
        names = sorted(e.name for e in own_entries(folder, skip))
        if names:
            rows.append(found_row(kind, place, folder, names))
    return rows


def found_row(kind, place, path, names):
    return {
        'kind': kind,
        'place': place,
        'place_words': place_words(place),
        'path': str(path),
        'names': names,
        'words': found_words(kind, path, names),
    }


def tidy_found(config, state):
    """Empty folders NekoServer named (LEFT_NAME) that nothing names any more, taken away."""
    named = recorded_names(read_state(JOURNAL, state) or {}, state)
    for place in places(config):
        if away(config, place):
            continue
        with contextlib.suppress(OSError):
            for top in root_of(config, place).iterdir():
                if (
                    LEFT_NAME.fullmatch(top.name)
                    and str(top) not in named
                    and top.is_dir()
                    and not top.is_symlink()
                    and not os.path.ismount(top)
                ):
                    with contextlib.suppress(OSError):
                        remove_empty(top)


def person_folder(config, folder):
    """Whether `folder` is, holds or is in one of the person's own media folders (the Media folders
    page): never shown here."""
    from existing_media import listed_extras

    saved = config.get('placement') if isinstance(config.get('placement'), dict) else {}
    real = Path(os.path.realpath(folder))
    for row in ('movies', 'music'):
        for entry in listed_extras(saved, row):
            path = entry.get('path') if isinstance(entry, dict) else entry
            if isinstance(path, str):
                theirs = Path(os.path.realpath(path))
                if theirs == real or theirs in real.parents or real in theirs.parents:
                    return True
    return False


def found_words(kind, path, names):
    """What the page says of a found row: information only."""
    if names is None:
        return filled(
            'NekoServer left these files in {path}. It does not use them. Look in that folder, and delete it yourself '
            'if you do not need it.',
            path=path,
        )
    return filled(
        'NekoServer keeps {kind} on another drive now, and does not use these files in {path}. Look at them, and '
        'delete them yourself if you do not need them.',
        kind=KIND_NAMES[kind],
        path=path,
    )


def kept_rows(config, state, measure=du):
    """The look's rows of the Set-aside files (set_aside): what jobs kept aside that is still there
    (or on a drive that is away)."""
    rows = []
    for entry in set_aside(state):
        row = kept_row(config, state, entry, measure)
        if row:
            rows.append(row)
    return rows


def kept_row(config, state, entry, measure):
    """kept_rows' row of one set-aside entry; None when it is of no kind the page shows, or not
    there any more on a drive that is connected."""
    place, kind = entry.get('place'), entry.get('kind')
    if kind not in KIND_NAMES:
        return None
    gone = away(config, place) if place else None
    path = Path(entry['path'])
    if not gone and not kept_there(entry):
        return None
    now = None if gone else kept_print(entry)
    held = [path / name for name in entry['names']] if entry.get('names') is not None else [path]
    tick = gone or kept_needs_tick(state, entry)
    step = 'new_copy_tick' if tick and entry.get('step', 'new_copy') == 'new_copy' else entry.get('step')
    return {
        'id': kept_id(entry, now),
        'kind': kind,
        'place': place,
        'place_words': place_words(place) if place else None,
        'path': str(path),
        'names': entry.get('names'),
        'bytes': 0 if gone else measure(held),
        'words': KEPT_WORDS_OF.get(step, KEPT_WORDS_OF['new_copy']),
        'where_words': filled('It is not in a shared folder. On the server it is {path}.', path=path),
        'delete_words': delete_words(kind, kept=True),
        # A move's new copy kept by its undo may be deleted without the tick: its contents are
        # checked first (only_here_check). Everything else needs the tick (kept_needs_tick).
        'needs_tick': bool(tick),
        'delete_why_not': kept_why_not(config, entry, gone, now),
    }


def kept_why_not(config, entry, gone, now):
    """Why a set-aside entry's Delete is not offered (its drive away, or what it holds changed since
    it was set aside: `now`), or None."""
    place, kind = entry.get('place'), entry.get('kind')
    why_not = f'{gone} {PLUG_IN.format(drive=place_words(place))}' if gone else None
    if not gone and (entry.get('print') is None or now != entry['print']):
        why_not = (
            'These files changed after NekoServer set them aside, so NekoServer no longer offers to delete them. '
            'Look at them on the server, and delete what you do not need yourself.'
        )
    # As for an old copy: with the files of that kind out of reach, it may be all there is.
    return why_not or delete_problem(config, kind, 'set_aside')


# ---- the files the page reads --------------------------------------------------------------


def write_state(name, payload, folder=None):
    from neko_common import atomic_json, ensure_directory

    folder = Path(folder or STATE)
    ensure_directory(folder, 0o700)
    atomic_json(folder / name, {'format': FORMAT, **payload})


def read_state(name, folder=None):
    from neko_common import read_journal

    return read_journal(Path(folder or STATE) / name, FORMAT)


def on_it(disk):
    """What is on a disk, in a few words: '2 partitions: NTFS "Photos" (1.2 TB used), unknown 16 MB'."""
    shown = [filesystem_words(found) for found in disk['filesystems']]
    if blank(disk):
        return 'Nothing: the disk is blank.'
    found = said_list(shown, 'plain') if shown else 'no filesystem NekoServer can read'
    count = disk['partitions']
    if not count:
        return found
    return counted(count, {'one': '{count} partition: {found}', 'other': '{count} partitions: {found}'}, found=found)


# Filesystems whose names are written in capitals or otherwise (the others as Linux names them).
FILESYSTEM_NAMES = {'ntfs': 'NTFS', 'exfat': 'exFAT', 'vfat': 'FAT'}


def filesystem_words(found):
    """One filesystem in a few words: 'NTFS "Photos" (1.2 TB used)'."""
    name = FILESYSTEM_NAMES.get(found['fstype'], found['fstype'])
    label, used = found.get('label'), found.get('fsused')
    if label and used:
        return filled('{name} "{label}" ({used} used)', name=name, label=label, used=size_words(used))
    if label:
        return filled('{name} "{label}"', name=name, label=label)
    if used:
        return filled('{name} ({used} used)', name=name, used=size_words(used))
    return name


def blank(disk):
    """Whether a disk (a `describe` row) is blank: no partition and no filesystem on it."""
    return not disk['partitions'] and not disk['filesystems']


def contents(disk):
    """What is on a disk as the look keeps it, to tell later whether it changed: how many
    partitions, and the type and UUID of each filesystem."""
    found = sorted([str(f.get('fstype') or ''), str(f.get('uuid') or '')] for f in disk['filesystems'])
    return {'partitions': disk['partitions'], 'filesystems': found}


# What on_it said of a blank disk in a look written before the look said `blank` and `contents`
# (NekoServer 2.0.0-rc.13 and earlier). Frozen: only those looks are read by it.
OLD_BLANK_WORDS = 'Nothing: the disk is blank.'


def shown_as_it_is(shown, disk):
    """Whether `disk` (a `describe` row, as it is now) holds what the look's row `shown` said: its
    contents; for a look written before it had them, a disk it showed blank must still be blank."""
    if isinstance(shown.get('contents'), dict):
        return shown['contents'] == contents(disk)
    return shown.get('on_it') != OLD_BLANK_WORDS or blank(disk)


# The advice of a refusal because the disks are no longer as the page showed them.
LOOK_AGAIN = 'Press Scan for drives.'


def as_shown(job, disk):
    """Stop before an erase unless `disk` (as it is now) holds what the last look, which the page
    showed, said it did: one blank then and formatted on another PC since is not erased."""
    looked = read_state(LOOK, job.state) or {}
    rows = looked.get('disks') if isinstance(looked.get('disks'), list) else []
    shown = next((r for r in rows if isinstance(r, dict) and r.get('by_id') == disk['by_id']), None)
    if shown is None or not shown_as_it_is(shown, disk):
        raise Stop('What is on that disk has changed since the page showed it.' + AND_NOTHING_ERASED, LOOK_AGAIN)


def taken_over(disk):
    """The one filesystem a disk may be taken over with as it is (ext4, XFS or Btrfs, small
    partitions such as an EFI or reserved one aside), or None: then it can only be erased."""
    useful = [f for f in disk['filesystems'] if f['fstype'] in FILESYSTEMS]
    others = [f for f in disk['filesystems'] if f['fstype'] not in FILESYSTEMS]
    if len(useful) == 1 and all(int(f.get('size') or 0) <= 2**30 for f in others):
        return useful[0]
    return None


def extra_drive_of(config, disk):
    """The extra drive (d3...) a disk is, by the UUIDs on it, or None."""
    from neko_common import extra_drives

    uuids = {f.get('uuid') for f in disk['filesystems']}
    return next((name for name, record in sorted(extra_drives(config).items()) if record.get('uuid') in uuids), None)


def disk_entry(config, disk, minimum, copies):
    why = refusal(disk, minimum)
    fs = taken_over(disk)
    drive = extra_drive_of(config, disk)
    problem = release_problem(config, drive, copies) if drive else None
    return {
        'by_id': disk['by_id'],
        'serial': disk['serial'],
        'size_bytes': disk['size_bytes'],
        'model': disk['model'],
        'dev': disk['dev'],
        'offer': offer_of(why, fs),
        'refused': why,
        'confirm_words': confirm_words(disk) if disk['serial'] else None,
        'on_it': on_it(disk),
        # What the page decides by, and what an erase checks the disk still holds (as_shown).
        'blank': blank(disk),
        'contents': contents(disk),
        'fs': fs
        and {'type': fs['fstype'], 'label': fs.get('label'), 'uuid': fs.get('uuid'), 'used_bytes': fs.get('fsused')},
        'drive': drive,
        'can_release': bool(drive) and problem is None,
        'why_not': problem,
    }


def drives_away(config, disks, copies, state=None):
    """The Extra drives of the settings that no disk here is: unplugged, or gone for good.
    The page shows them so that a drive that died, or was given away before "Stop using
    this drive" was pressed, can still be taken out of the settings (its name, its line in
    /etc/fstab and its folder)."""
    from neko_common import extra_drives

    here = {f.get('uuid') for d in disks for f in d['filesystems']}
    away = []
    for name, record in sorted(extra_drives(config).items()):
        if record.get('uuid') in here:
            continue
        problem = release_problem(config, name, copies)
        away.append(
            {
                'drive': name,
                'drive_words': place_words(name),
                'can_release': problem is None,
                'why_not': problem,
                # Said before the press, with its tick (release's old_copy_ok).
                'old_copy_words': away_copy_words(name, copies, state),
            }
        )
    return away


def offer_of(why, fs):
    """What the page offers for a disk: nothing when it is refused, else take it over as it
    is (one filesystem NekoServer can use) or erase it."""
    if why:
        return None
    return 'take_over' if fs else 'erase'


def look(config, world=None, measure=du, arrays=None, state=None):
    """look.json: every disk with its offer or refusal, each kind's size, where it may go,
    the old copies (also those the last look in `state` found on a drive that is away now),
    and the disks each array that lost a drive may take."""
    world = dict(world or world_now(config), named=settings_uuids(config))
    disks = describe(world)
    copies = old_copies(config, measure) + (remembered_copies(config, read_state(LOOK, state)) if state else [])
    import mirror_add

    if arrays is None:
        arrays = mirror_arrays()
    weak = weak_mirrors(config, arrays)
    sizes, kinds_targets = {}, {}
    for kind in KINDS:
        root = root_of(config, place_of(config, kind))
        size = measure([root / folder for folder in kind_folders(kind)])
        sizes[kind] = {'bytes': size, 'at': time.time()}
        kinds_targets[kind] = targets(config, kind, size, weak)
    minimum = FACTS['min_bytes']
    return {
        'at': time.time(),
        'disks': [disk_entry(config, d, minimum, copies) for d in disks],
        'away': drives_away(config, disks, copies, state),
        'mirror_offers': mirror_add.offers(
            disks, [a for a in arrays if a['degraded'] and not a['rebuilding']], refusal
        ),
        'sizes': sizes,
        'targets': kinds_targets,
        # Whether each may be deleted now (the page offers no "Delete" the job would refuse),
        # and why the drive the kind is on now is away (a "Move back" then takes the old copy
        # as it is, without what changed since: the page says so before it is pressed).
        'old_copies': [old_copy_row(config, state, c) for c in copies],
        # What jobs kept aside (older versions a copy replaced, a copy an undo could not delete).
        'kept': kept_rows(config, state, measure),
        # Found and not recorded: shown as information, never with a Delete button (found_rows).
        'found': found_rows(config, state) if state else [],
        'same_drive': beside_now(config),
        # Whether the media drive can get a second one, and which disks can be it (mirror_make.py).
        'protect': protect_offer(config, state, world['lsblk'], disks) if state else None,
    }


def old_copy_row(config, state, found):
    """An old copy as the page shows it: whether it may be deleted or moved back to now and why not,
    and, when Move back is not offered because it may hold files in no other place, the drive an
    ordinary move goes to instead (`instead`)."""
    gone = copy_away(config, found)
    same = same_place_words(config, found)
    here = place_of(config, found['kind'])
    # Whether it may hold the only copy of a file: asked of every old copy whose drive is here.
    flag = None if gone else unproven(state, found, config)
    why = None if same or away(config, here) else flag
    # Files outside the kind's folders are never moved back into place, so they do not stop Move back;
    # they are only in this copy, so the delete window asks for the tick.
    flag = flag or (None if gone else outside_flag(found))
    return dict(
        found,
        delete_why_not=gone or delete_problem(config, found['kind']),
        back_why_not=gone
        or same
        or (unproven_words(found, why) if why else None)
        or held_problem(config, found['kind'], found['place']),
        instead=found['place'] if why else None,
        here_away=away(config, here),
        # Said in the delete window before the words are typed, with the tick the job asks for.
        newer_words=newer_words(flag),
        # A move back to it that would back a kind up on its own drive: the same warning and
        # tick as a move there (targets).
        **beside_of(config, found['kind'], found['place']),
    )


# ---- the jobs ------------------------------------------------------------------------------
# Each job writes its journal before every step that changes anything, with the side of the
# job's commit point the step is on: a power cut before it is undone at the next start, one
# after it is finished. For a move the commit point is the settings write.

JOURNAL = 'journal.json'
RESULT = 'result.json'
LOOK = 'look.json'
PROGRESS = 'progress.json'
RUN_FOLDER = Path(FACTS.get('folder', '/run/nekoserver-control/storage'))
NEW_COPY = 'nekoserver-new-{kind}-{id}'
OLD_NAME = 'nekoserver-old-{kind}-{id}'
DELETING = 'nekoserver-deleting-{kind}-{id}'
# The units a Drives job runs in (the job, the boot's resume, the finish after Docker):
# one job at a time, under the operation lock, so the one at work is this job.
FINISH_UNIT = 'nekoserver-storage-finish'
OWN_UNITS = (
    FACTS.get('unit', 'nekoserver-storage.service'),
    FACTS.get('resume', 'nekoserver-storage-resume.service'),
    FINISH_UNIT + '.service',
)


# The page's own units: the Drives page keeps showing the job while the apps are stopped
# for the last copy. The dashboard's socket too: the service needs it (Requires=), so
# stopping the socket would stop the page, and setup run again a moment later would find
# the port held by the page's closed connections and move the dashboard to another one.
# The control service answers the page's questions about the job (storage.rs); its app
# buttons (restart, update) refuse while the operation lock is held (control.rs), which a
# Drives job holds from start to end.
PAGE_UNITS = (
    'nekoserver-dashboard.socket',
    'nekoserver-dashboard.service',
    'nekoserver-dashboard-collect.service',
    'nekoserver-control.service',
)


def left_alone():
    """The units a move of one kind leaves running: its own and the page's. A whole-drive
    move stops them all (the drive itself goes away)."""
    return (*OWN_UNITS, *PAGE_UNITS)


JOBS = (
    'look',
    'use',
    'release',
    'move',
    'back',
    'delete_old',
    'mirror_add',
    'protect',
    'protect_join',
    'protect_back',
    'retry',
    'give_up',
)


class Stop(RuntimeError):
    """A job that ends without a change, with its words (`said`, a JobWords), the advice the page shows,
    and `power_cut_said` when its words name the power cut that stopped it."""

    def __init__(self, message, advice=None, power_cut_said=False):
        super().__init__(str(message))
        self.said = said_of(message)
        self.advice = advice
        self.power_cut_said = power_cut_said


class Job:
    """One request at work: its files (journal, progress, result) and its settings."""

    def __init__(self, request, config, settings_files, state=None, folder=None, out=print):
        self.request, self.config, self.settings_files = request, config, list(settings_files)
        self.state, self.folder, self.out = Path(state or STATE), Path(folder or RUN_FOLDER), out
        # Where the places are recorded on the OS disk; a test's own state folder keeps its
        # record beside its journal. Decided by the folder itself, not by whether one was
        # passed: a job made by another job (one cut off that is finished, or given up) is
        # handed that job's folder, and must still write the real record on the OS disk.
        # Otherwise a drive given up stays in the real record, and the next setup puts it
        # back in the settings and stops at "Drive UUID … not found".
        self.record = None if self.state == Path(STATE) else self.state / 'places.json'
        self.id, self.action = request['id'], request['job']
        self.started = time.time()

    def words(self, step):
        kind = FACTS.get('kind_words', {}).get(self.request.get('kind'), '')
        return FACTS.get('step_words', {}).get(step, step).replace('{kind}', kind)

    def progress(self, step, **counts):
        from neko_common import atomic_json, ensure_directory

        ensure_directory(self.folder, 0o700)
        shown = {'bytes_done': 0, 'bytes_total': 0, 'files_done': 0, 'files_total': 0, 'percent': None, **counts}
        atomic_json(
            self.folder / PROGRESS,
            {'format': FORMAT, 'id': self.id, 'job': self.action, 'step': step, 'step_words': self.words(step)}
            | shown
            | {'at': time.time()},
        )

    def journal(self, phase, committed, **undo):
        saved = read_state(JOURNAL, self.state) or {}
        kept = saved.get('undo', {}) if saved.get('id') == self.id else {}
        write_state(
            JOURNAL,
            {
                'id': self.id,
                'job': self.action,
                'phase': phase,
                'committed': committed,
                'boot': this_boot(),
                'started_at': self.started,
                'request': self.request,
                'undo': kept | undo,
            },
            self.state,
        )

    def undo(self):
        return (read_state(JOURNAL, self.state) or {}).get('undo', {})

    def result(self, state, message, advice=None, power_cut=False, power_cut_said=False):
        """result.json: how the job ended, in words, for the page. `power_cut` when a power cut
        stopped it, `power_cut_said` when the words say so already (the page adds it otherwise)."""
        if state != 'working':
            # What the result says is on the drives before it is said, so a power cut right
            # after a "done" can not bring back what was deleted.
            sync_drives(*job_drives(self))
        write_state(
            RESULT,
            {
                'id': self.id,
                'job': self.action,
                **{k: self.request.get(k) for k in ('kind', 'drive', 'to')},
                'state': state,
                'message': str(message),
                # What the words promise (a key of PROMISE_WORDS), or None.
                'promise': said_of(message).promise,
                'advice': advice,
                'started_at': self.started,
                'finished_at': None if state == 'working' else time.time(),
                'power_cut': power_cut,
                'power_cut_said': power_cut_said,
                # How long the apps were paused for the last copy and the switch (said on
                # the page, and before the next move).
                'paused_seconds': getattr(self, 'paused_seconds', None),
            },
            self.state,
        )

    def done(self):
        for path in (self.state / JOURNAL, self.state / OWNED.format(id=self.id), self.folder / PROGRESS):
            path.unlink(missing_ok=True)
        tidy_kept(self.state, self.config)

    def save_settings(self):
        from neko_common import atomic_json, write_places

        # The record first: a my-config.json this job does not know of (where a release
        # was unpacked) is brought up to date from it by the next tool that reads it.
        write_places(self.config, self.record)
        for path in self.settings_files:
            atomic_json(path, self.config)

    def commit(self, phase, change, **undo):
        """The commit point: the settings change written in the journal first, then into
        every settings file. A cut between them is finished from the journal (reapply)."""
        self.journal(phase, True, change=change, **undo)
        apply_change(self.config, change)
        self.save_settings()

    def reapply(self, saved):
        """A committed job's settings change made again (the same each time), so finishing
        it never works from the settings as they were before."""
        change = (saved.get('undo') or {}).get('change')
        if saved.get('committed') and change:
            apply_change(self.config, change)
            self.save_settings()


def sync_drives(*folders):
    """Every write on the filesystems these folders are on put on the disk: Linux keeps
    writes in memory for a while, and a power cut drops what it kept, so a step that counts
    on them (a commit point, a "done") comes after this; otherwise the settings, fsynced,
    could name a new place whose copy and rename the power cut lost.
    syncfs, once per filesystem; sync() where the C library has no syncfs."""
    import ctypes

    try:
        syncfs = ctypes.CDLL(None, use_errno=True).syncfs
    except (OSError, AttributeError):
        syncfs = None
    seen = set()
    for folder in folders:
        try:
            fd = os.open(str(folder), os.O_RDONLY | os.O_DIRECTORY)
        except (OSError, TypeError):
            continue
        try:
            device = os.fstat(fd).st_dev
            if device not in seen:
                seen.add(device)
                if syncfs is None or syncfs(fd) != 0:
                    os.sync()
        finally:
            os.close(fd)


def job_drives(job):
    """The folders of the drives a job wrote on (its journal says which)."""
    undo = job.undo()
    found = []
    for place in (undo.get('here'), undo.get('to')):
        if place:
            try:
                found.append(root_of(job.config, place))
            except RuntimeError:
                pass
    if undo.get('deleting'):
        found.append(Path(undo['deleting']).parent)
    return found


def apply_change(config, change):
    """[[section, key, value]]: value None takes the key out."""
    for section, key, value in change:
        part = config.setdefault(section, {})
        if value is None:
            part.pop(key, None)
        else:
            part[key] = value


def this_boot():
    import migrate

    return migrate.this_boot()


# ---- A: add a drive, give one up ------------------------------------------------------------


def next_drive(config, fstab=None, record=None):
    """The next Extra drive's name free of every trace of an earlier one: the settings, the
    places record, a mount folder, an fstab line. A name still left in any of them (say a
    d4 dropped from the settings with its mount left) makes the new disk fail "Wrong
    filesystem already mounted"."""
    from modules import storage
    from neko_common import extra_drives, read_places

    taken = set(extra_drives(config)) | set((read_places(record) or {}).get('storage') or {})
    try:
        lines = Path(fstab or storage.FSTAB).read_text().splitlines()
    except OSError:
        lines = []
    in_fstab = {
        storage.fstab_folder(line.split()[1])
        for line in lines
        if len(line.split()) >= 2 and not line.lstrip().startswith('#')
    }
    root = extra_mount_root()
    for n in range(3, 100):
        name = f'd{n}'
        if name not in taken and not os.path.lexists(root / name) and str(root / name) not in in_fstab:
            return name
    raise Stop('NekoServer found no free name for another drive.' + AND_NOTHING_CHANGED)


def chosen_disk(job, minimum, released=None):
    """The disk the request names, as it is now, or Stop: the same by-id, serial and size
    the page showed, and no refusal (`released`: refusal's own)."""
    asked = job.request['disk']
    rows = describe(dict(world_now(job.config), named=settings_uuids(job.config)))
    found = [d for d in rows if d['by_id'] == asked['by_id']]
    if len(found) != 1 or found[0]['serial'] != asked['serial'] or found[0]['size_bytes'] != asked['size_bytes']:
        raise Stop('That disk is not plugged in the way the page showed it.' + AND_NOTHING_CHANGED, LOOK_AGAIN)
    why = refusal(found[0], minimum, released)
    if why:
        raise Stop(f'NekoServer cannot use that disk. {why["words"]}' + AND_NOTHING_CHANGED)
    return found[0]


def use(job):
    """Job A "use": a disk not in use becomes the next extra drive, taken over as it is or
    erased first; mounted at /mnt/nekoserver-drives/<name> by setup run again."""
    row = chosen_disk(job, FACTS['min_bytes'])
    erasing = job.request['how'] != 'take_over'
    if erasing and mirror_needing(row) and job.request.get('extra_ok') is not True:
        # The page offers this disk on the mirror's card too: erased for an Extra drive, it
        # leaves the mirror on one drive. A disk taken over keeps its files: never pointed
        # at the mirror's erase.
        raise Stop(
            'A mirror on your server has lost a drive, and this disk could replace it. To rebuild the mirror, press '
            'Erase and use as the replacement beside this disk, under Add the replacement drive on the mirror\'s card. '
            'To make it an Extra '
            'drive instead, tick that you want an Extra drive and press the button again.' + AND_NOTHING_CHANGED
        )
    name = next_drive(job.config, record=job.record)
    if job.request['how'] == 'take_over':
        fs = taken_over(row)
        if not fs:
            raise Stop(
                'That disk does not have the one filesystem NekoServer needs to use it as it is.' + AND_NOTHING_CHANGED
            )
        uuid, fstype = fs['uuid'], fs['fstype']
    else:
        if not same_words(job.request.get('confirm', ''), confirm_words(row)):
            raise Stop(
                'The words you typed do not match the disk.' + AND_NOTHING_ERASED,
                f'Type exactly: {confirm_words(row)}',
            )
        as_shown(job, row)
        job.progress('erase')
        disk = job.request['disk']

        def tell(fields):
            job.journal(fields['phase'], False, drive=name, erased=fields)
            job.progress(fields['phase'])

        erase(disk['by_id'], disk['serial'], disk['size_bytes'], label=f'neko-{name}', config=job.config, journal=tell)
        uuid, fstype = job.undo()['erased']['uuid'], 'ext4'
    add_drive(job, name, uuid, fstype)
    if not os.path.ismount(extra_mount_root() / name):
        # Unplugged while setup ran: never say "ready to use" for a disk that is no longer
        # there.
        return NOT_CONNECTED.format(drive=place_words(name))
    return f'{place_words(name)} is ready to use: {row["model"] or "the disk"}, {size_words(row["size_bytes"])}.'


NOT_CONNECTED = (
    '{drive} is set up, but it is not connected now. Plug it in again, then run setup again on your server, '
    'which opens the drive for use: sudo bash install.sh. If you no longer have the drive, press Stop using '
    'this drive.'
)


def add_drive(job, name, uuid, fstype):
    """The commit point of "use": the settings name the drive; setup run again mounts it."""
    add_settings(job, name, uuid, fstype)
    job.progress('mount')
    drive_setup(job, name)


def drive_setup(job, name):
    """Setup run again for the drive `name` added, live or at the start after a power cut."""
    try:
        setup_again(job)
    except RuntimeError as error:
        # The drive steps passed and the drive is mounted: another step failed (an image
        # download), and the drive is added all the same.
        quote = Quoted(error)
        if refused_place(job, None) or not os.path.ismount(extra_mount_root() / name):
            # Said in words that never promise nothing was changed (ended_by_error).
            raise RuntimeError(quote.unpromised) from error
        raise Stop(
            quoting(
                f'{place_words(name)} is added and ready to use. Setup was run again for it, and a step that '
                f'does not use the drive failed: {quote}',
                quote,
            ),
            'Once that is fixed, run setup again: sudo bash install.sh',
        ) from error


def add_settings(job, name, uuid, fstype):
    job.commit('mount', [['storage', name, {'uuid': uuid, 'fstype': fstype, 'added': True}]], drive=name)


def drive_let_go(folder):
    """A drive given up: its own fstab line taken out, unmounted, and its empty mount
    folder removed."""
    # The drive's name comes from the job's journal: only a folder inside the drives'
    # mount folder is touched.
    root = os.path.realpath(extra_mount_root())
    real = os.path.realpath(folder)
    if not real.startswith(root + os.sep):
        return
    drop_fstab_line(folder)
    if os.path.ismount(real):
        # A resolved path inside the drives' folder: it starts with "/", so umount can
        # never read it as an option.
        run(['umount', real])
    mount_folder_gone(Path(real))


def mount_folder_gone(folder):
    """Remove the empty mount folder of a drive given up, so the next drive can use its
    name (otherwise every drive given up uses up a name). Only an empty folder with
    nothing mounted on it is removed. Setup locked the folder (chattr +i) so nothing is
    written in it while its drive is away: it is unlocked first, or it cannot be removed."""
    if not folder.is_dir() or os.path.ismount(folder):
        return
    if shutil_which('chattr'):
        with contextlib.suppress(RuntimeError, OSError):
            run(['chattr', '-i', str(folder)])
    with contextlib.suppress(OSError):
        os.rmdir(folder)


def release(job):
    """Job A "release": an extra drive that holds nothing of NekoServer's is given up:
    unmounted, taken out of the settings, and its line taken out of /etc/fstab."""
    from neko_common import extra_drives

    name = job.request['drive']
    if name not in extra_drives(job.config):
        raise Stop(f'{place_words(name)} is not one of your drives.' + AND_NOTHING_CHANGED)
    copies = old_copies(job.config) + remembered_copies(job.config, read_state(LOOK, job.state))
    problem = release_problem(job.config, name, copies)
    if problem:
        raise Stop(problem + AND_NOTHING_CHANGED)
    folder = extra_mount_root() / name
    connected = os.path.ismount(folder)
    words = None if connected else away_copy_words(name, copies, job.state)
    if words and job.request.get('old_copy_ok') is not True:
        raise Stop(words + AND_NOTHING_CHANGED)
    if connected:
        # Before the commit point: a drive something still has open is refused as it is.
        run(['umount', str(folder)])
    job.commit('release', [['storage', name, None]], drive=name)
    dropped = drop_waiting(job.state, name)
    drive_let_go(folder)
    # One that was not connected (the page's "Not connected" card: unplugged, or gone for good).
    done = f'{place_words(name)} is no longer used. ' + (
        'You can unplug it.' if connected else 'NekoServer has forgotten it. Nothing on the drive was changed.'
    )
    if dropped:
        done += ' The tidying up that waited for this drive, after an earlier move, will not be done now.'
    told_every_service(job, done)
    return done


def told_every_service(job, done):
    """Setup run again for a drive given up, live or at the start after a power cut. The
    dashboard, the backups and the checks each keep their own copy of the drives, and setup
    writes them (as it does when a drive is added). Without it they keep the drive until
    setup next runs, and the Drives page goes on showing a drive given up as in use."""
    try:
        setup_again(job)
    except RuntimeError as problem:
        quote = Quoted(problem)
        raise Stop(
            quoting(
                f'{done} NekoServer could not run setup again to tell every service ({quote}). Until it does, '
                'the Drives page may still show the drive as in use.',
                quote,
            ),
            'Run setup again on your server: sudo bash install.sh',
        ) from problem


def extra_mount_root():  # read when used: tests point it elsewhere
    from neko_common import EXTRA_MOUNTS

    return Path(EXTRA_MOUNTS)


def drop_fstab_line(mountpoint, fstab=None):
    """The line setup wrote for this drive taken out of /etc/fstab (nothing else)."""
    from modules import storage
    from neko_common import atomic_write

    fstab = Path(fstab or storage.FSTAB)
    lines = fstab.read_text().splitlines(keepends=True)
    kept = [
        line
        for line in lines
        if not (
            len(line.split()) == 6
            and storage.fstab_folder(line.split()[1]) == str(mountpoint)
            and storage.own_line(line.split())
        )
    ]
    if kept != lines:
        atomic_write(fstab, ''.join(kept), 0o644)
        run(['systemctl', 'daemon-reload'])


def setup_again(job):
    """Setup without questions, so every service and backup knows the new place
    (migrate.setup_again: the way an upgrade and a drive move run it). It waits for the
    backups' lock instead of refusing its steps (upgrade.launch_setup). It counts a step
    that was already failing, as refused_place reads them, except for a drive given up,
    which reads none: an unrelated step failing then is not the release's doing."""
    import migrate

    log = job.state / f'setup-{job.id}.log'
    try:
        with system_umask_held():
            migrate.setup_again(job.config, job.settings_files[-1], log, out=job.out, strict=job.action != 'release')
    finally:
        old_setup_logs_gone(job.state)


SETUP_LOGS_KEPT = 20


def old_setup_logs_gone(folder, kept=SETUP_LOGS_KEPT):
    """Each job that runs setup again leaves its log (setup-<job>.log); the newest twenty
    are kept and older ones removed."""
    try:
        logs = sorted(Path(folder).glob('setup-*.log'), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for log in logs[kept:]:
        with contextlib.suppress(OSError):
            if log.is_file() and not log.is_symlink():
                log.unlink()


# Where the system's umask is read: the one a login starts with, so the one setup has when
# started by hand (022 on Debian, Ubuntu, Fedora, openSUSE and Arch). Not PID 1's: that is
# 0000 (systemd's own; its services get DefaultUMask). openSUSE keeps only the vendor copy.
LOGIN_DEFS = (Path('/etc/login.defs'), Path('/usr/etc/login.defs'))


@contextlib.contextmanager
def system_umask_held():
    """Inside it, the system's umask (system_umask) instead of this job's own. The job's
    unit keeps its own files private (UMask=0077); setup makes folders others use (the
    drives' mount folders, the apps' folders; made 0700 they lock the apps out), so it runs
    with the umask it has when started by hand."""
    wanted = system_umask()
    before = None if wanted is None else os.umask(wanted)
    try:
        yield
    finally:
        if before is not None:
            os.umask(before)


def system_umask():
    """The system's umask (login.defs UMASK), or None when it is not said or would let the
    group or others write (the job's own private umask then stays)."""
    text = next((path.read_text(errors='replace') for path in LOGIN_DEFS if path.is_file()), '')
    found = re.search(r'^[ \t]*UMASK[ \t]+(0?[0-7]{3})[ \t]*$', text, re.MULTILINE)
    if not found:
        return None
    mask = int(found[1], 8)
    return mask if mask & 0o022 == 0o022 else None


# ---- B: move one kind of data -----------------------------------------------------------------


def paths(config, kind, place, base=None):
    """The folders of a kind at a place (or inside `base`, a copy's folder there)."""
    root = Path(base) if base else root_of(config, place)
    return [root / rel for rel in kind_folders(kind)]


def gone_or_empty(folder, skip=()):
    """Make way for a folder moved in: nothing there, or an empty folder (a mount point
    setup closed, chattr +i) taken away; one that holds only another kind's folders (`skip`)
    stays, and the folder moved in joins them."""
    folder = Path(folder)
    if not folder.exists() and not folder.is_symlink():
        return
    if skip and folder.is_dir() and not folder.is_symlink() and any(folder.iterdir()) and not own_entries(folder, skip):
        return
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise Stop(f'{folder} is in the way: it is {in_the_way(folder)}.' + AND_NOTHING_CHANGED)
    run(['chattr', '-i', str(folder)]) if shutil_which('chattr') else None
    folder.rmdir()


def in_the_way(folder):
    """What a folder in the way of a move is, in words."""
    if folder.is_symlink():
        return 'a link to another place'
    return 'not empty' if folder.is_dir() else 'a file'


def parents_like(target, here_root, to_root):
    """The folders above a kind's folder at its new place that are not there yet, made
    with the mode and owner of the same folders at the old place (of the folder above it
    at the new place, where the old place has none): the job's unit makes its files
    private (UMask=0077), and a 0700 library/ kept Sonarr and Radarr, which do not run as
    root, out of their folders. Each is made under a hidden name and renamed once it has
    its mode, so a power cut never leaves one with the unit's 0700."""
    import stat

    for folder in reversed(missing_parents(target, to_root)):
        like = here_root / folder.relative_to(to_root)
        seen = (like if like.is_dir() else folder.parent).stat()
        making = folder.with_name(f'.{folder.name}.making')
        if making.is_dir() and not making.is_symlink():
            making.rmdir()  # an empty one a power cut left
        making.mkdir()
        os.chmod(making, stat.S_IMODE(seen.st_mode))
        if (seen.st_uid, seen.st_gid) != (making.stat().st_uid, making.stat().st_gid):
            os.chown(making, seen.st_uid, seen.st_gid, follow_symlinks=False)
        os.rename(making, folder)


def missing_parents(target, to_root):
    """The folders above `target` up to `to_root` that are not there yet, the deepest first."""
    missing = []
    folder = Path(target).parent
    while folder != to_root and to_root in folder.parents and not folder.exists():
        missing.append(folder)
        folder = folder.parent
    return missing


def shutil_which(name):
    import shutil

    return shutil.which(name)


def move(job):
    """Job B "move": a kind of data to another drive, the old copy kept (migrate.py's way,
    for one kind's folders)."""

    kind, to = job.request['kind'], job.request['to']
    here = place_of(job.config, kind)
    if to == here:
        raise Stop(
            filled('Everything in {kind} is on {drive} already.', kind=KIND_NAMES[kind], drive=place_words(to))
            + AND_NOTHING_CHANGED
        )
    need(job, here, to)
    size = du(paths(job.config, kind, here))
    problem = target_problem(job.config, kind, to, size)
    if problem:
        raise Stop(problem + AND_NOTHING_CHANGED)
    beside_ticked(job, kind, to, 'move')
    staging = root_of(job.config, to) / NEW_COPY.format(kind=kind, id=job.id)
    if os.path.lexists(staging):
        # The copy's last pass deletes in it what the old place does not have, and its undo
        # deletes it whole: it must be a folder this job made.
        raise Stop(
            f'Something already has the name NekoServer gives the new copy: {staging}. NekoServer does not know '
            'what it is, so it leaves it alone.' + AND_NOTHING_CHANGED
        )
    new = paths(job.config, kind, to, staging)
    held = held_problem(job.config, kind, to)
    if held:
        raise Stop(held + AND_NOTHING_CHANGED)
    weak = weak_words(weak_mirrors(job.config, mirror_arrays()), to, here, done=True)
    job.journal('copy', False, staging=str(staging), here=here, to=to, before=steps_working(job.config))
    switch_data(job, kind, here, to, paths(job.config, kind, here), new, size)
    done = filled(
        'Everything in {kind} is on {to} now. The old copy stays on {here} until you delete it.',
        kind=KIND_NAMES[kind],
        to=place_words(to),
        here=place_words(here),
    )
    return done + (f' {weak}' if weak else '')


def held_problem(config, kind, to):
    """Why the kind can not be moved (or moved back) to `to` now, or None: one of its folders
    there holds files (held_words). Asked before anything is copied or stopped."""
    for folder, skip in zip(paths(config, kind, to), kind_skips(kind)):
        if folder.exists() and not os.path.ismount(folder) and own_entries(folder, skip):
            return held_words(config, kind, to, folder, skip)
    return None


def held_words(config, kind, to, folder, skip):
    """Why a move to `to` is refused because the kind's `folder` there holds files, and the way
    out: what is in it, and any new copy an earlier move kept on that drive (what it holds may
    be the reason). NekoServer can not prove whose those files are, so it never removes them."""
    names = sorted(e.name for e in own_entries(folder, skip))
    kept = sorted(str(p) for p in root_of(config, to).glob(f'nekoserver-new-{kind}-*') if p.is_dir())
    said = (
        f'{folder} already holds files ({paths_listed(names[:5], len(names))}). NekoServer only moves files into empty '
        'folders, and it cannot tell whose these are, so it leaves them alone. Look in that folder, save what you '
        'need somewhere else, delete the rest, and try again.'
    )
    if kept:
        said += f' An earlier move also left its new copy on that drive: {paths_listed(kept, len(kept))}.'
    return said + ' The Drives page shows these files.'


# What a move (or a switch back) refused for want of its tick says to do.
BESIDE_TICK_WORDS = {
    'move': ' To move {kind} anyway, tick the box that says you understand, then press the button again.',
    'back': ' To switch {kind} back anyway, tick the box that says you understand, then press the button again.',
}


def beside_ticked(job, kind, to, doing):
    """A move (`doing` 'move') or a switch back ('back') that would back a kind up on the drive it is
    on goes only with the tick its window asks for, or Stop."""
    beside = beside_backups(job.config, kind, to)
    if beside and job.request.get('beside_ok') is not True:
        raise Stop(
            beside_words(job.config, beside)
            + filled(BESIDE_TICK_WORDS[doing], kind=KIND_NAMES[kind])
            + AND_NOTHING_CHANGED
        )


def steps_working(config):
    import migrate

    try:
        return migrate.steps_working(config)
    except Exception:  # noqa: BLE001
        # No record of the steps: the check after the move is the dashboard's.
        return []


def copy_all(job, sources, targets_, size, final):
    job.progress('last_copy' if final else 'copy', bytes_total=size)
    for source, target, skip in zip(sources, targets_, kind_skips(job.request['kind'])):
        need(job, *job_places(job))
        if not source.exists():
            continue
        copy_folder(job, source, target, skip, size, final)


def copy_folder(job, source, target, skip, size, final):
    """One folder of copy_all's copy."""
    import migrate

    target.mkdir(parents=True, exist_ok=True)
    # The target is the job's own new folder, or a Move back's old copy. Into an old copy every
    # file a pass replaces or deletes goes into a new, empty set-aside folder on that drive
    # first (rsync's quick check decides what is copied; nothing it touches is lost).
    rel = target.relative_to(staging_of(job)) if job.action == 'back' else None
    kept = kept_pass(job.state, job.config, job.request['kind'], job.undo()['to'], job.id, 'back') if rel else None
    try:
        if kept:
            (kept / rel).mkdir(parents=True)
        into = {'keep_in': kept / rel} if kept else {}
        migrate.copy(source, target, final=final, out=job.out, **into, **copy_skip(skip))
    except migrate.CopyStopped as stopped:
        if stopped.full:
            drive = job.undo().get('to')
            raise Stop(
                full_words(job.config, drive, size, filled('the copy of {kind}', kind=KIND_NAMES[job.request['kind']]))
                + AND_NOTHING_CHANGED,
                FULL_ADVICE + (BACK_AGAIN if job.action == 'back' else ' Then try again.'),
            ) from stopped
        raise
    finally:
        if kept:
            kept_done(job.state, kept)


def staging_of(job):
    return Path(job.undo().get('staging', ''))


# What a full drive leaves the owner to do (the Drives page offers the deletes it names).
FULL_ADVICE = 'Make room on that drive. You can delete an old copy or set-aside files on this page.'
# What a switch back that stopped leaves: its old copy may no longer be one a switch back goes into.
BACK_AGAIN = (
    ' Then press Scan for drives. The page offers to switch back again only if the old copy is still exactly as the '
    'move left it. Otherwise it offers Move to… for that drive.'
)


def full_words(config, place, needed, doing):
    """A full drive said as one: which drive, what the step needed and what is free on it."""
    try:
        free = free_bytes(root_of(config, place))
    except (OSError, RuntimeError):
        free = None
    room = f'about {size_words(int(needed * MARGIN))}' if needed else 'more room than it has'
    said = f'{place_words(place)} is full: {doing} needs {room}'
    return said + (f', and {size_words(free)} is free.' if free is not None else '.')


def room_problem(config, place, needed, doing):
    """full_words before a copy that needs `needed` bytes on `place`, when it has less free, or None."""
    try:
        enough = free_bytes(root_of(config, place)) >= int(needed * MARGIN)
    except (OSError, RuntimeError):
        return None  # the copy itself says what is wrong with the drive
    return None if enough else full_words(config, place, needed, doing)


def switch_data(job, kind, here, to, sources, staged, size):
    """Copy while the apps run, stop them, copy what changed, compare, then switch."""
    import migrate

    try:
        copy_all(job, sources, staged, size, final=False)
        job.journal('stop', False, paused_at=time.time())
        job.progress('stop')
        stopped = migrate.stop_writers(
            out=job.out, note=lambda units: job.journal('stop', False, stopped=units), own=left_alone()
        )
        copy_all(job, sources, staged, size, final=True)
        # How many files each new folder holds: a resume after the switch checks they are
        # there before it finishes.
        job.journal('compare', False, copied=list(map(file_count, staged, kind_skips(kind))))
        job.progress('compare')
        for source, target, skip in zip(sources, staged, kind_skips(kind)):
            if source.exists() and migrate.differences(source, target, **copy_skip(skip)):
                raise Stop(
                    filled(
                        'The copy of {kind} on {drive} is not the same as the original. ',
                        kind=KIND_NAMES[kind],
                        drive=place_words(to),
                    )
                    + JobWords(promise='nothing_changed', end=', and your apps are running as before.'),
                    f'Check {place_words(to)} (its cable).'
                    + (BACK_AGAIN if job.action == 'back' else ' Then try again.'),
                )
        put_in_place(job, kind, here, to, staged)
    except BaseException as error:
        if not (read_state(JOURNAL, job.state) or {}).get('committed'):
            try:
                undo_move(job)
            except Exception as undo_error:  # noqa: BLE001
                raise NotUndone(error, undo_error) from undo_error
            finally:
                # Whatever stopped the undo, the apps run again (on the old place: the
                # settings still name it).
                migrate.start_again(job.undo().get('stopped'), job.out)
        raise
    finish_move(job, kind, here, stopped)


class NotUndone(RuntimeError):
    """A move or a move back stopped before its commit point, and putting back what it had
    done stopped too. Its journal stays, so "Try again" or the next start finish the undo;
    "Nothing was changed" would not be true."""

    def __init__(self, error, undo_error):
        # The words of the first error before its promise that nothing was changed, which the
        # failed undo makes untrue.
        said = error.said if isinstance(error, Stop) else said_of(error)
        why = (said.before if said.promise in NOTHING_CHANGED_PROMISES else str(said)).rstrip(' .;')
        super().__init__(f'The change stopped ({why}), and undoing what it had done stopped too: {undo_error}.')


def put_in_place(job, kind, here, to, staged):
    """The switch: the new copy moved to its place and the settings written (the commit
    point). The old folders stay where they are until setup has run again. What it puts in
    place is recorded before anything is moved (placed_record): an undo takes away that and
    nothing else found there (take_back)."""
    # The old place as it was copied, too (the apps are stopped, and the copy was compared):
    # what is found there later with these prints is known to be at the new place as well.
    olds = [] if job.undo().get('here_away') else paths(job.config, kind, here)
    write_state(
        OWNED.format(id=job.id),
        {'id': job.id, 'placed': placed_now(kind, staged), 'copied_from': placed_now(kind, olds) if olds else None},
        job.state,
    )
    # The folders above the kind's folders that the switch makes (library/, say), said first: an
    # undo takes them away again once they are empty (made_gone), so "Nothing was changed" stays true.
    to_root = root_of(job.config, to)
    made = {
        str(f) for t, c in zip(paths(job.config, kind, to), staged) if c.exists() for f in missing_parents(t, to_root)
    }
    job.journal('switch', False, placed=True, **({'made': sorted(made)} if made else {}))
    job.progress('switch')
    need(job, *job_places(job))
    if kind == 'backups' and here != 'media':
        unbind_backups(job.config)
    for target, skip in zip(paths(job.config, kind, to), kind_skips(kind)):
        gone_or_empty(target, skip)
    for copy_, target, skip in zip(staged, paths(job.config, kind, to), kind_skips(kind)):
        if copy_.exists():
            parents_like(target, root_of(job.config, here if here in job_places(job) else to), root_of(job.config, to))
            move_folder(copy_, target, skip)
    # The copy and its new names on the disk before the settings say them.
    sync_drives(root_of(job.config, to), root_of(job.config, here))
    was = (job.config.get('locations') or {}).get(kind)
    job.commit('switch', [['locations', kind, None if kind == 'backups' and to == 'media' else to]], was=was)


# The record of what a switch puts in place, beside the journal: one entry for each name, which
# for a big library is more than the page reads of a journal (storage.rs, 1 MB).
OWNED = 'placed-{id}.json'


def placed_now(kind, staged):
    """For each folder of the new copy, {name: entry_print} of what is in it (None where there
    is no such folder): what the switch is about to put in place."""
    return [
        {entry.name: entry_print(entry) for entry in own_entries(copy_, skip)} if copy_.is_dir() else None
        for copy_, skip in zip(staged, kind_skips(kind))
    ]


def entry_print(path):
    """What an entry is, to know it again after a rename (which keeps all of it): its kind,
    permissions, size, time and a link's target, and for a folder everything in it
    (migrate.contents). A file written or replaced in it gives another one."""
    import stat

    import migrate

    held = os.lstat(path)
    if stat.S_ISDIR(held.st_mode):
        return f'folder {held.st_mode} {migrate.contents(path)}'
    target = os.readlink(path) if stat.S_ISLNK(held.st_mode) else ''
    return f'{held.st_mode} {held.st_size} {held.st_mtime_ns} {target}'


def placed_record(job, journal):
    """(what the switch put in place, one {name: print} per kind folder and None where it put
    none; whether the prints are known). [] when the journal says no switch began. A switch
    of rc.12, which recorded nothing, put there the names the old place has (its last copy
    mirrored them with the apps stopped, and nothing has used the old place since); their
    prints are not known, so its new copy is kept (undo_move). With that old place away nothing is known:
    every folder of the kind is given as holding nothing of the job's (proven None)."""
    undo, kind = journal.get('undo') or {}, job.request['kind']
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    if undo.get('placed') and record.get('id') == job.id:
        return record.get('placed') or [], True
    if journal.get('phase') != 'switch':
        return [], True
    here = undo.get('here')
    if not here or away(job.config, here):
        return [{} for _ in kind_folders(kind)], None
    olds = paths(job.config, kind, here)
    return [
        dict.fromkeys(e.name for e in own_entries(old, skip)) if old.is_dir() else None
        for old, skip in zip(olds, kind_skips(kind))
    ], False


def backup_binds(config):
    from modules import storage

    return storage.backup_binds(config)


def fstab_binds(config, fstab=None):
    """Setup's block of bind lines written for these settings now (setup writes the same
    when it runs again), so no start of the computer mounts the old place over the new."""
    from modules import storage
    from neko_common import atomic_write

    fstab = Path(fstab or storage.FSTAB)
    text = fstab.read_text() if fstab.exists() else ''
    lines = [
        storage.installed_line(source, target, drive, storage.bind_parent(config, target))
        for _, source, target, drive in storage.installed_binds(config)
    ]
    wanted = storage.with_block(text, storage.INSTALL_BEGIN, storage.INSTALL_END, lines)
    if wanted != text and (lines or storage.INSTALL_BEGIN in text):
        atomic_write(fstab, wanted, 0o644)
        run(['systemctl', 'daemon-reload'])


def unbind_backups(config, fstab=None):
    """The backups' folders on an extra drive no longer mounted at their places on the
    media drive (their lines out of /etc/fstab too)."""
    binds = backup_binds(config)
    without = json.loads(json.dumps(config))
    without['locations'].pop('backups', None)
    fstab_binds(without, fstab)
    for _, _source, target, _drive in binds:
        if os.path.ismount(target):
            run(['umount', str(target)])


def rebind_backups(config, out=print):
    """An undone backups move from an extra drive: their folders there mounted again."""
    import types

    from modules import storage

    storage.mount_installed(types.SimpleNamespace(config=config, log=out))


def retire_old(job, kind, here):
    """The old folders renamed into one old copy, out of every app's way. Said in the journal
    first: a finish done again after a power cut then carries nothing over from the old place
    (finish_cut_move), as there is nothing left there to carry."""
    if not job.undo().get('retiring'):
        job.journal('start', True, retiring=True)
    if away(job.config, here):
        # Its folders are retired when it is back: nothing is written on it now.
        wait_for(job.state, retire_waits(job, kind, here))
    else:
        retire_folders(job.config, kind, here, job.id)
        record_old_copy(job, kind, here)
    staging = Path(job.undo().get('staging', ''))
    if staging.name.startswith('nekoserver-new-') and staging.is_dir():
        # Only its empty folders: what is still in it was never put in place, and may be the
        # only copy (a rename a power cut lost leaves the files there).
        if not remove_empty(staging):
            job.out(f'{staging} still holds files, so it is kept.')


def retire_waits(job, kind, here):
    """The waiting entry of old folders moved aside once their drive `here` is back (or, when
    moving them aside failed, can be written again). Their whole folders are moved aside, never a
    list of names: what was put in them meanwhile (an app on the old drive while the move stopped
    half way) goes into the old copy with the rest, which the page then flags as holding files
    that may be in no other place (it has no record). A move back from a lost drive copied nothing
    from it: noted as holding newer files once moved aside (do_waiting)."""
    entry = {'job': 'retire', 'kind': kind, 'here': here, 'id': job.id}
    if job.action == 'back' and job.undo().get('here_away'):
        entry['returned'] = True
    else:
        # What the old place held as the move copied it: the old copy's record once it is made.
        owned = read_state(OWNED.format(id=job.id), job.state) or {}
        if owned.get('id') == job.id and owned.get('copied_from'):
            entry['copied_from'] = owned['copied_from']
    return entry


def record_old_copy(job, kind, here):
    """The record of the old copy just retired (COPY_RECORD): the prints of what the old place held
    as the move copied it (the switch's record, copied_from). Move back compares every entry of the
    old copy with it (unproven), so anything written there since is never taken for the move's.
    Nothing is recorded when that is not known (a move back from a lost drive copied nothing)."""
    owned = read_state(OWNED.format(id=job.id), job.state) or {}
    names = owned.get('copied_from') if owned.get('id') == job.id else None
    if not names:
        return
    old = root_of(job.config, here) / OLD_NAME.format(kind=kind, id=job.id)
    write_state(COPY_RECORD.format(kind=kind, id=job.id), {'path': str(old), 'names': names}, job.state)


def retire_folders(config, kind, here, id_):
    """The kind's whole folders at `here` moved into the old copy (another kind's folder in one of
    them left where it is)."""
    old = root_of(config, here) / OLD_NAME.format(kind=kind, id=id_)
    for folder, rel, skip in zip(paths(config, kind, here), kind_folders(kind), kind_skips(kind)):
        if not folder.exists() or os.path.ismount(folder) or (skip and not own_entries(folder, skip)):
            continue
        (old / rel).parent.mkdir(parents=True, exist_ok=True)
        move_folder(folder, old / rel, skip)


def job_places(job):
    """The drives a move or a "back" reads or writes now: both, or only the one it goes to
    when it leaves a drive that is lost (a "Move back" from it)."""
    undo = job.undo()
    if undo.get('here_away'):
        return [undo.get('to')]
    return [p for p in (undo.get('here'), undo.get('to')) if p]


WAITING = 'waiting.json'


def delete_waits(config, undo):
    """The waiting entry of an old copy's delete: the folder, and the drive that holds it
    (the one it is deleted on, and only there, once it is back)."""
    from neko_common import place_holding

    deleting = undo.get('deleting', '')
    entry = {'job': 'delete_old', 'deleting': deleting, 'place': place_holding(config, Path(deleting).parent)}
    return entry | ({'moving': undo['moving']} if undo.get('moving') else {})


def drop_waiting(state, place):
    """The work waiting for the drive `place`, which is given up, dropped: a new disk given
    its name later must never get it. True when there was some."""
    entries = waiting(state)
    kept = [e for e in entries if (e.get('here') or e.get('place')) != place]
    if kept != entries:
        write_state(WAITING, {'entries': kept}, state)
    return kept != entries


def wait_for(state, entry):
    """Work kept for a drive that is away (its old folders retired, an old copy deleted),
    done when it is back (waiting_work); it never holds up another job."""
    entries = waiting(state)
    if entry not in entries:
        write_state(WAITING, {'entries': [*entries, entry]}, state)


def waiting(state=None):
    return list((read_state(WAITING, state) or {}).get('entries') or [])


def waiting_work(config, state=None, out=print):
    """What waits for a drive that is back now, done; the rest kept."""
    kept = []
    for entry in waiting(state):
        place = entry.get('here') or entry.get('place')
        try:
            if not place or away(config, place):
                kept.append(entry)
                continue
            do_waiting(config, entry, place, state)
        except (OSError, RuntimeError, KeyError) as error:
            out(f'What waited for {place} could not be done yet: {error}')
            kept.append(entry)
    if kept:
        write_state(WAITING, {'entries': kept}, state)
    elif read_state(WAITING, state) is not None:
        (Path(state or STATE) / WAITING).unlink(missing_ok=True)
    tidy_found(config, state)
    protection_tidied(config, state, out)


def do_waiting(config, entry, place, state=None):
    """One waiting entry done, its drive `place` there."""
    if entry.get('job') == 'retire' and place_of(config, entry['kind']) != place:
        retire_waiting(config, entry, place, state)
    elif entry.get('job') == 'bring_back':
        bring_back(config, entry, place, state)
    elif entry.get('job') == 'name_back':
        old_copy_named_again(config, entry)
    elif entry.get('job') == 'delete_old':
        delete_waiting(config, entry, place)


def retire_waiting(config, entry, place, state):
    """A waiting retire done: the kind's folders on `place` renamed to an old copy, recorded."""
    retire_folders(config, entry['kind'], place, entry['id'])
    old = root_of(config, place) / OLD_NAME.format(kind=entry['kind'], id=entry['id'])
    if entry.get('copied_from') and old.is_dir():
        # The old copy's record, as a move that moved it aside itself writes it (record_old_copy).
        write_state(
            COPY_RECORD.format(kind=entry['kind'], id=entry['id']),
            {'path': str(old), 'names': entry['copied_from']},
            state,
        )
    if entry.get('returned'):
        # What the apps wrote on this drive before it went away: in no other place.
        old = root_of(config, place) / OLD_NAME.format(kind=entry['kind'], id=entry['id'])
        if old.is_dir():
            note_newer(state, str(old), why='returned')


def delete_waiting(config, entry, place):
    """A waiting delete done, on its drive `place`."""
    import shutil

    from neko_common import place_holding

    gone = Path(entry.get('deleting', ''))
    # Only the folder this job named, on the drive it was on.
    if gone.name.startswith('nekoserver-deleting-') and place_holding(config, gone.parent) == place:
        moved_into(gone, [Path(p) for p in entry.get('moving') or []])
        if gone.exists() and drive_inside(gone):
            named_back(config, entry)  # never deleted across another drive: shown on the page again
        elif gone.exists():
            shutil.rmtree(gone)


def remove_empty(folder):
    """The empty folders in `folder`, and it, taken away; True when it is gone."""
    for left in sorted(
        (p for p in folder.rglob('*') if p.is_dir() and not p.is_symlink()), key=lambda p: -len(p.parts)
    ):
        if not any(left.iterdir()):
            left.rmdir()
    if any(folder.iterdir()):
        return False
    folder.rmdir()
    return True


def file_count(folder, skip=()):
    """The files (anything but a folder) in a folder and below it, links not followed and
    another kind's folders in it (`skip`, inner_names) left out, as the copy leaves them;
    0 for a folder that is not there."""
    total = 0
    for top, folders, files in os.walk(folder, followlinks=False):
        if top == os.fspath(folder):
            folders[:] = [name for name in folders if name not in skip]
        total += len(files) + sum(1 for name in folders if os.path.islink(os.path.join(top, name)))
    return total


def switch_lost(job, saved):
    """Whether the new place of a committed move or "back" lost what was put there (a
    power cut before the drive had it): a new folder with fewer files than were
    copied into it while nothing has run since (phase "switch"), or an empty one while the
    old place has files."""
    undo = saved.get('undo') or {}
    kind, here, to = job.request.get('kind'), undo.get('here'), undo.get('to')
    if saved.get('phase') not in ('switch', 'start') or not (kind and here and to):
        return False
    copied = undo.get('copied') or []
    old = root_of(job.config, here) / OLD_NAME.format(kind=kind, id=job.id)
    for n, (was, now, rel, skip) in enumerate(
        zip(paths(job.config, kind, here), paths(job.config, kind, to), kind_folders(kind), kind_skips(kind))
    ):
        there = file_count(now, skip)
        if saved.get('phase') == 'switch' and n < len(copied) and there < copied[n]:
            return True
        if there == 0 and max(file_count(was, skip), file_count(old / rel, skip)) > 0:
            return True
    return False


def undo_lost_switch(job, kind, here):
    """A switch the power cut lost undone from the old place, which still has everything
    (it is retired only after the new place is on the disk): the settings name it again,
    folders retired early (the backups') given back, whatever is left at the new place moved
    out of the apps' way (a "back" gives its old copy its name again). Never copies the new
    place over the old one (an unswitch does: here the new place is the one that lost
    files). Done again from the start until it ends (lost_undone)."""
    to = job.undo()['to']
    if not job.undo().get('lost_undone'):
        job.journal('lost', True, change=[['locations', kind, job.undo().get('was')]])
        if kind == 'backups' and to != 'media':
            forward = json.loads(json.dumps(job.config))
            apply_change(forward, [['locations', kind, to]])
            unbind_backups(forward)
        unretire(job, kind, here)
        apply_change(job.config, job.undo()['change'])
        job.save_settings()
        undo_move(job)
        if job.action == 'back':
            # Its old copy now holds what the apps wrote at the new place since the start too.
            staging = Path(job.undo()['staging'])
            note_newer(job.state, str(staging.with_name(OLD_NAME.format(kind=kind, id=job.request['copy']))))
        if away(job.config, to):
            # What the apps wrote there after the switch is copied back once it is connected.
            wait_for(job.state, bring_back_waits(job, kind, to))
        sync_drives(root_of(job.config, here), root_of(job.config, to))
        job.journal('lost', True, lost_undone=True)


AWAY_LOST_WORDS = (
    '{gone} So everything in {kind} stays on {here}, as before the move. What your apps saved on {to} after the '
    'switch stays there. When {to} is connected again, NekoServer copies it back to {here} without deleting '
    'anything, and the rest becomes an old copy on {to}.'
)
# Said when the switch's new place lost files it had been given (switch_lost): the cause is not known.
LOST_WORDS = (
    'The switch of {kind} to {to} stopped half way, perhaps because your server restarted, and the copy on {to} '
    'lost files. Everything in {kind} stays on {here}, as before. Anything NekoServer finds left on {to} is '
    'listed on the Drives page.'
)


def lost_words(kind, to, here, gone, went_away):
    """What a lost switch says: the drive it went to away (`went_away`), or its copy lost."""
    return filled(AWAY_LOST_WORDS if went_away else LOST_WORDS, kind=KIND_NAMES[kind], to=to, here=here, gone=gone)


def finish_lost(job, kind, here):
    """After Docker: the undone switch's apps on the old place again (setup), then Stop."""
    import migrate

    undo_lost_switch(job, kind, here)
    stopped = migrate.stop_writers(out=job.out, note=lambda units: None, own=left_alone())
    also, quote = '', None
    try:
        setup_again(job)
    except Exception as error:  # noqa: BLE001
        # Said; the files and the settings are as before the move.
        quote = Quoted(error)
        also = f' Setup was run again for {place_words(here)}, and it stopped: {quote}'
    finally:
        migrate.start_again(stopped, job.out)
    kept, to = job.undo().get('kept'), job.undo()['to']
    gone = away(job.config, to) or f'{place_words(to)} is not connected.'
    went_away = job.undo().get('away') == to
    raise Stop(
        quoting(lost_words(kind, place_words(to), place_words(here), gone, went_away) + also, quote),
        filled('To move {kind}, start the move again on the Drives page.', kind=KIND_NAMES[kind])
        + (f' What was at the new place is set aside in {kept}. Look there for anything added since.' if kept else ''),
        power_cut_said=not went_away,
    )


def finish_move(job, kind, here, stopped):
    """After the commit point: setup run again, the old folders retired, the apps started."""
    import migrate

    job.journal('start', True)
    job.progress('start')
    to = job.undo()['to']
    if away(job.config, to):
        # The new place went away after the switch: back to the old one, which has it all.
        job.journal('start', True, away=to)
        migrate.start_again(stopped, job.out)
        finish_lost(job, kind, here)
    gone = away(job.config, here)
    error = None if job.undo().get('set_up') else set_up_after_switch(job, kind, here, stopped, gone)
    other = Quoted(error) if error else None
    not_retired = retire_after_switch(job, kind, here, stopped)
    if not_retired:
        raise Stop(
            quoting(
                filled(
                    'Everything in {kind} is on {to} now, and your apps use it there. NekoServer could not move the old '
                    'folders on {here} aside into the old copy. They stay where they were, and nothing in them is lost: '
                    '{folders}. The Drives page shows them. NekoServer tries again at the next change and the next '
                    'start.',
                    kind=KIND_NAMES[kind],
                    to=place_words(to),
                    here=place_words(here),
                    folders=paths_listed([str(p) for p in paths(job.config, kind, here) if p.exists()], 0),
                )
                + (f' Setup was run again for the move, and it stopped too: {other}' if other else '')
                + ' ',
                other,
            )
            + trouble_said(not_retired, job.config),
            READ_ONLY_ADVICE.format(drive=place_words(here)),
        )
    if other and gone:
        raise Stop(
            quoting(
                filled(
                    'Everything in {kind} is on {to} now. {gone} Setup was run again for the move, and it stopped: '
                    '{other}',
                    kind=KIND_NAMES[kind],
                    to=place_words(to),
                    gone=gone,
                    other=str(other),
                ),
                other,
            ),
            f'Run setup again once {place_words(here)} is connected again, or once nothing else is on it and you '
            'have pressed Stop using this drive for it: sudo bash install.sh',
        )
    if other:
        raise Stop(
            quoting(
                filled(
                    'Everything in {kind} is on {to} now, and your apps use it there. Setup was run again for the '
                    'move, and a step that does not use {kind} failed: {other}',
                    kind=KIND_NAMES[kind],
                    to=place_words(job.undo()['to']),
                    other=str(other),
                ),
                other,
            ),
            'Once that is fixed, run setup again: sudo bash install.sh',
        )
    job.progress('check')
    before = job.undo().get('before') or []
    problem = before and migrate.server_check(job.config, before)
    if problem:
        raise Stop(
            filled(
                'The move of {kind} is done, but the check of your server afterwards found a problem: {problem}',
                kind=KIND_NAMES[kind],
                problem=problem,
            )
        )


def set_up_after_switch(job, kind, here, stopped, gone):
    """finish_move's setup run again (for the backups, their old folders retired first); what
    stopped it, or None."""
    try:
        if kind == 'backups':
            # Setup never mounts the backups' new place over files at the old one.
            sync_drives(root_of(job.config, job.undo()['to']))
            retire_old(job, kind, here)
        setup_again(job)
        # Done once: a finish after a cut from here on never stops the apps again.
        job.journal('start', True, set_up=True)
    except Exception as error:  # noqa: BLE001
        # A refusal of the place undoes the move, never half; never onto a drive that is
        # away (the "Move back" from a lost drive is the way out).
        if refused_place(job, kind) and not gone:
            unswitch(job, kind, here, stopped, error)
        return error
    return None


def retire_after_switch(job, kind, here, stopped):
    """finish_move's retire of the old folders, and the apps started again however it ends; what
    stopped the retire, or None."""
    import migrate

    try:
        # What the apps have at the new place on the disk before the old one is retired.
        sync_drives(root_of(job.config, job.undo()['to']))
        if not job.undo().get('retiring'):
            # Written before the retire (retire_old): a journal that can not be written keeps
            # the job for the next start, which then only retires (set_up).
            job.journal('start', True, retiring=True)
        try:
            retire_old(job, kind, here)
        except (OSError, RuntimeError) as error:
            # The old folders stay where they are (nothing in them is lost; the Drives page lists
            # them), and moving them aside waits for the next start and the next job (wait_for).
            # The job ends all the same, or it would hold every other Drives job up for good.
            wait_for(job.state, retire_waits(job, kind, here))
            return error
    finally:
        migrate.start_again(stopped, job.out)
        paused(job)
    return None


def paused(job):
    """The time from the apps' stop to their start again, kept for the result."""
    since = job.undo().get('paused_at')
    if isinstance(since, (int, float)):
        job.paused_seconds = max(0, round(time.time() - since))


def moved_here(config, kind, state=None):
    """While setup runs again for a Drives job's move of `kind` (its journal past the
    commit point: phase "start", or "unswitch" while the move is undone): (the folder of the
    drive the kind left, the folder of the drive the settings name now); None any other
    time. Setup's checks that an app's own record names the folder the settings do take
    the first for the second then, and write the second (for example Immich's .env)."""
    saved = read_state(JOURNAL, state)
    if not saved or not saved.get('committed') or saved.get('job') not in ('move', 'back'):
        return None
    undo = saved.get('undo') or {}
    ends = {'start': (undo.get('here'), undo.get('to')), 'unswitch': (undo.get('to'), undo.get('here'))}
    left, now = ends.get(saved.get('phase'), (None, None))
    try:
        if (saved.get('request') or {}).get('kind') != kind or not left or now != place_of(config, kind):
            return None
        return root_of(config, left), root_of(config, now)
    except RuntimeError:
        return None


# The setup steps that use a kind's folders, or the drives themselves. After a move's
# switch, a setup run that fails is taken as a refusal of the new place, and the move is
# undone (unswitch), unless its log shows the run finished and each of these steps that
# it has PASSED (or cannot be had on this PC, or waits for the person): then the failure was another step's (an
# image download, the gateway), the move is finished and that failure said. A step the
# run held up (BLOCKED) or never reached is no pass: it may not have pointed its app at
# the new folder yet (Immich's .env still naming the old one while its step waits on the
# gateway).
PLACE_STEPS = ('storage', 'capacity', 'docker')
KIND_STEPS = {
    'photos': ('photos', 'photo_backup', 'photo_preservation'),
    'cloud': ('nextcloud',),
    'movies': ('media', 'samba'),
    'music': ('media', 'music', 'music_backup', 'samba'),
    'backups': ('app_backup', 'host_backup', 'photo_backup', 'maintenance', 'backup_cards'),
}
# The installer's log markers, as it writes them (setup_progress holds them, a format read in
# logs an older release wrote too): a step line's marker, then its step.
PASSED, NEEDS_SETUP, NOT_HERE = (marker.strip() for marker in (LOG_PASS, LOG_NEEDS_SETUP, LOG_UNAVAILABLE))
STEP_LINE = re.compile(r'(?:^|\] )(' + '|'.join(marker.strip() for marker in STEP_MARKERS) + r') ([a-z_]+)')
FINE = (PASSED, NOT_HERE)
# NEEDS SETUP is a pass only for the backup steps (their drive not plugged in): a step that
# points an app at its folders may stop for the person before it wrote them.
BACKUP_STEPS = ('photo_backup', 'music_backup', 'backup_cards', 'app_backup', 'host_backup')


def refused_place(job, kind):
    """Whether the failed setup run of this move or added drive (its log, setup-<id>.log)
    refused the new place: True unless it ran to its end and every one of the kind's and the drives' steps
    it had ended PASS (a step it did not have is not in its plan)."""
    try:
        text = (job.state / f'setup-{job.id}.log').read_text(errors='replace')
    except OSError:
        return True
    last, ended = {}, False
    for line in text.splitlines():
        found = STEP_LINE.search(line)
        if found:
            last[found[2]], ended = found[1], False
        elif LOG_FINISHED in line:
            ended = True
    return not ended or any(
        last.get(step, PASSED) not in (*FINE, *((NEEDS_SETUP,) if step in BACKUP_STEPS else ()))
        for step in (*PLACE_STEPS, *KIND_STEPS.get(kind, ()))
    )


def unswitch(job, kind, here, stopped, why):
    """Setup refused the new place after the switch (for example, Immich's .env still names
    the old folder): the move undone, so the server is as it was, never half. What the apps wrote
    in the new folders meanwhile is copied back into the old ones (still there: they are
    retired after setup), the settings name the old place again, the new copy goes (a
    "back" keeps its old copy) and setup runs again for the old place. The journal says
    "unswitch" first: a power cut in it goes on with it at the next start. Ends with Stop:
    the job failed and nothing was changed."""
    import migrate

    to = job.undo()['to']
    back_change = [['locations', kind, job.undo().get('was')]]
    job.journal('unswitch', True, change=back_change, why=str(why))
    job.progress('unswitch')
    earlier = job.undo().get('stopped_again') or []
    also, quote = '', None
    try:
        migrate.stop_writers(
            out=job.out,
            note=lambda units: job.journal('unswitch', True, stopped_again=[*earlier, *units]),
            own=left_alone(),
        )
        if not job.undo().get('files_back'):
            unswitch_files(job, kind, here)
        else:
            # Undone at the start already, before Docker (resume): only what an app wrote in a
            # new folder since (one its record still named) is added, nothing deleted or lost.
            # What is not copied back stays where it is, which the Drives page lists.
            plan = written_since(job, kind, here, to)
            doing = f'copying back what the apps saved on {place_words(to)}'
            copied_back(job, kind, here, lambda: add_without_deleting(job, kind, here, 'undo', plan, doing=doing))
        try:
            setup_again(job)
        except Exception as error:  # noqa: BLE001
            # Said; the files and the settings are as before.
            quote = Quoted(error)
            also = f' Setup was run again for {place_words(here)}, and it stopped too: {quote}'
    finally:
        # Whatever stopped the undo, the apps run again: the journal still says "unswitch",
        # so the next start goes on with it before Docker.
        migrate.start_again(list(dict.fromkeys([*(stopped or []), *job.undo().get('stopped_again', [])])), job.out)
        paused(job)
    # `why` is what setup said when it refused the new place (also as an older release kept it in
    # the journal): quoted, as `also` is.
    words = said_of(unswitch_words(job, kind, here, to, why) + also)
    raise Stop(
        words.but(quoted=[*words.quoted, Quoted(why), *([quote] if quote else [])]),
        f'Setup\'s log says why: {job.state / f"setup-{job.id}.log"}',
    )


def copied_back(job, kind, here, copy):
    """`copy()` (an add_without_deleting into the kind's folders at `here`) run, and what it did said
    in the journal: why it could not copy everything (not_copied_back), and whether it added or
    replaced anything (copied_any), so the words never say "Nothing was changed" after it did. Also
    when an earlier try copied it already (a stop before this was said): what the apps wrote at the
    new place, which is not what the switch put there, is what was copied back."""
    before = held_print(paths(job.config, kind, here))
    problem = copy()
    changed = held_print(paths(job.config, kind, here)) != before or apps_wrote(job, kind)
    job.journal(
        'unswitch',
        True,
        **(not_copied_back_fields(said_of(problem)) if problem else {}),
        **({'copied_any': True} if changed or replaced_words(job, 'undo') else {}),
    )
    return problem


def not_copied_back_fields(problem):
    """The journal's words of why an undo could not copy everything back (a JobWords): whole, as an
    older release reads them, and in their parts, so the detail stays last when more is said."""
    return {
        'not_copied_back': str(problem),
        'not_copied_back_words': problem.words(),
        'not_copied_back_detail': problem.detail,
    }


# How a journal written before it kept the detail apart (not_copied_back_words, NekoServer
# 2.0.0-rc.13 and earlier) joined it to the words. Frozen: only those journals are read by it.
OLD_DETAIL = ' Technical detail: '


def not_copied_back_said(undo):
    """Why an undo could not copy everything back, as JobWords, from the journal (not_copied_back_fields)."""
    words, detail = undo.get('not_copied_back_words'), undo.get('not_copied_back_detail')
    if isinstance(words, str) and isinstance(detail, str):
        return JobWords(words, detail=detail)
    words, _, detail = str(undo['not_copied_back']).partition(OLD_DETAIL)
    return JobWords(words, detail=detail)


def apps_wrote(job, kind):
    """Whether the kind's folders at the new place hold anything the switch did not put there as it
    put it (its record, placed-<id>.json): what the apps wrote there since."""
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    placed = record.get('placed') if record.get('id') == job.id else None
    if placed is None:
        return True  # nothing says what was the move's: count it as written
    for n, (folder, skip) in enumerate(zip(paths(job.config, kind, job.undo()['to']), kind_skips(kind))):
        known = placed[n] if n < len(placed) else None
        if any(e.name not in unchanged(folder, skip, known) for e in own_entries(folder, skip)):
            return True
    return False


def held_print(folders):
    """A fingerprint of what the folders hold (migrate.contents of each; None for one not there)."""
    import migrate

    found = []
    for folder in folders:
        try:
            found.append(migrate.contents(folder) if Path(folder).is_dir() else None)
        except OSError:
            found.append('unreadable')
    return found


def unswitch_words(job, kind, here, to, why):
    """What an undo after setup refused the new place says: where the files are, what was copied
    back, what was not and where it is; "Nothing was changed" only when nothing was."""
    undo = job.undo()
    said = filled(
        'Everything in {kind} stays on {here}. Setup could not use it on {to}: {why}.',
        kind=KIND_NAMES[kind],
        here=place_words(here),
        to=place_words(to),
        why=without_stop(why),
    )
    if job.action == 'back':
        said += BACK_UNSWITCH_WORDS.format(to=place_words(to), here=place_words(here))
    if undo.get('left_on') == to:
        return said + ' ' + filled(LEFT_ON_WORDS, to=place_words(to), here=place_words(here), kind=KIND_NAMES[kind])
    if undo.get('not_copied_back'):
        said += ' ' + NOT_COPIED_BACK_WORDS.format(to=place_words(to))
        if job.action == 'back':
            said += f' What was not copied back is in the old copy on {place_words(to)}.'
        elif not undo.get('kept'):
            said += f' What was not copied back stays on {place_words(to)}.'
        return said + replaced_words(job, 'undo') + ' ' + not_copied_back_said(undo)
    if undo.get('copied_any'):
        return (
            said
            + f' What the apps saved on {place_words(to)} in the meantime was copied back to {place_words(here)}.'
            + replaced_words(job, 'undo')
        )
    return said + ('' if job.action == 'back' else AND_NOTHING_CHANGED)


BACK_UNSWITCH_WORDS = (
    ' Before that, the old copy on {to} was brought up to date with your files on {here}. What that replaced or '
    'deleted in it is set aside, under Set-aside files. Your files on {here} were not touched.'
)


def replaced_words(job, step):
    """Where the older versions this job's copies replaced at the place the apps use (step `step`)
    are kept, or ''."""
    kept = [e['path'] for e in kept_entries(job.state) if e.get('job') == job.id and e.get('step') == step]
    if not kept:
        return ''
    return (
        ' Where a file at the old place was replaced by a newer one the apps had saved at the new place, the older '
        f'version is set aside in {paths_listed(kept, len(kept))}. That is not a shared folder. The Drives page lists it '
        'under Set-aside files.'
    )


NOT_COPIED_BACK_WORDS = 'What the apps saved on {to} after the switch could not all be copied back.'
LEFT_ON_WORDS = (
    '{to} is not connected now. What the apps saved there after the switch stays on {to}. When it is connected '
    'again, NekoServer copies it back to {kind} on {here} without deleting anything, and the rest becomes an old '
    'copy on {to}.'
)


def bring_back_waits(job, kind, to):
    """The waiting entry of a move undone while the drive it went to, `to`, is away: what the apps
    wrote there after the switch is copied back once it is connected again (bring_back). With
    the switch's record of what it put there, which is not copied back (it is a copy of what
    the old place has, and a file deleted there since must not come back)."""
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    return {
        'job': 'bring_back',
        'kind': kind,
        'place': to,
        'id': job.id,
        'names': record.get('placed') if record.get('id') == job.id else None,
        'staging': job.undo().get('staging', ''),
    }


def bring_back(config, entry, place, state):
    """A drive `place` back that a move was undone without (bring_back_waits): what the apps wrote
    in the kind's folders there after the switch added to the kind where it is now, deleting
    nothing and leaving a newer file there as it is (one it replaces is kept beside it); then
    those folders retired into an old copy on `place`, noted for the page (note_newer), and the
    move's emptied new copy folder taken away. Done again from the start until it ends."""

    kind, id_ = entry['kind'], entry['id']
    into = place_of(config, kind)
    if into == place:
        return  # the kind is on that drive again (an undo turned round): nothing to bring
    gone = away(config, into)
    if gone:
        raise RuntimeError(gone)
    plan = written_there(config, kind, place, into, entry.get('names') or [])
    problem = None
    if plan:
        doing = f'copying back what the apps saved on {place_words(place)}'
        needed = du([source / name for source, _, _, _, wrote in plan for name in wrote])
        job = types.SimpleNamespace(state=state, config=config, id=id_, out=lambda *_: None)
        problem = room_problem(config, into, needed, doing) or add_without_deleting(
            job, kind, into, 'bring_back', plan, newest=True, doing=doing, needed=needed
        )
    # Whatever it says, the folders become an old copy: what was not copied back is in it (and
    # said on the page), so the drive is never waited for again for this.
    retire_folders(config, kind, place, id_)
    staging = Path(entry.get('staging') or '')
    if staging.name.startswith('nekoserver-new-') and staging.is_dir():
        remove_empty(staging)  # what is still in it was never put in place: it stays
    old = root_of(config, place) / OLD_NAME.format(kind=kind, id=id_)
    if old.is_dir():
        note_newer(state, str(old), why='not_brought_back' if problem else 'brought_back')


def written_there(config, kind, place, into, names):
    """bring_back's plan: in each of the kind's folders on `place`, what the apps wrote there after
    the switch (not what the switch put in place, `names`), to add where the kind is, `into`."""
    plan = []
    folders = zip(paths(config, kind, place), paths(config, kind, into), kind_folders(kind), kind_skips(kind))
    for n, (source, target, rel, skip) in enumerate(folders):
        if not source.is_dir() or os.path.ismount(source):
            continue
        own = unchanged(source, skip, names[n] if n < len(names) else None)
        wrote = sorted(e.name for e in own_entries(source, skip) if e.name not in own)
        if wrote:
            plan.append((source, target, rel, skip, wrote))
    return plan


def not_as_placed(job, kind, here, to):
    """add_without_deleting's plan of the copy back of an undo after the switch: in each of the
    kind's folders at the new place, the entries that are not there as the switch placed them
    (its record, placed-<id>.json): what the apps wrote since. Only those are copied, with rsync's
    quick check, so the apps are never stopped for a whole library's read. Without a record, every
    entry. The new copy itself is kept and listed afterwards (undo_move), so a change this misses
    is never lost."""
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    placed = record.get('placed') if record.get('id') == job.id else None
    plan = []
    folders = zip(paths(job.config, kind, here), paths(job.config, kind, to), kind_folders(kind), kind_skips(kind))
    for n, (old, new, rel, skip) in enumerate(folders):
        if not new.is_dir() or os.path.ismount(new):
            continue
        known = placed[n] if placed is not None and n < len(placed) else None
        same = set(unchanged(new, skip, known)) if placed is not None else set()
        wrote = sorted(e.name for e in own_entries(new, skip) if e.name not in same)
        if wrote:
            plan.append((new, old, rel, skip, wrote))
    return plan


def written_since(job, kind, here, to):
    """add_without_deleting's plan of an undo finished at the start already: each new folder an app
    wrote in since (one its record still named), copied back whole."""
    return [
        (new, old, rel, skip, None)
        for old, new, rel, skip in zip(
            paths(job.config, kind, here), paths(job.config, kind, to), kind_folders(kind), kind_skips(kind)
        )
        if new.is_dir() and not os.path.ismount(new) and own_entries(new, skip)
    ]


def unswitch_files(job, kind, here):
    """unswitch's part on the drives: the backups' new place unmounted, folders retired
    before setup given back, what the apps wrote in the new folders copied back into the
    old ones (the old ones then equal them), the settings back, the new copy out of the way
    (undo_move). Done again from the start until it ends (files_back): at a resume it runs
    before Docker, so no app has written at the old place yet."""

    to = job.undo()['to']
    need(job, here)
    if kind == 'backups' and to != 'media':
        forward = json.loads(json.dumps(job.config))
        apply_change(forward, [['locations', kind, to]])
        unbind_backups(forward)
    unretire(job, kind, here)
    if away(job.config, to) and not job.undo().get('copied_back'):
        # Nothing can be copied back from a drive that is away (it may be why setup failed):
        # what the apps wrote there is brought back when it is connected again (bring_back).
        wait_for(job.state, bring_back_waits(job, kind, to))
        job.journal('unswitch', True, copied_back=True, left_on=to)
    if not job.undo().get('copied_back'):
        # Added to the old place, which may hold what is in no other place (a file saved there
        # after the last copy), so nothing there is deleted and a file there that is replaced
        # goes into a kept folder. Not made again once done (copied_back): it only adds, so doing
        # it again after a power cut would lose nothing, but there is nothing more to add. One
        # that can not finish (the old drive full) leaves the rest at the new place, which the
        # undo then keeps (not_copied_back): the apps go back to the old place all the same.
        plan = not_as_placed(job, kind, here, to)
        doing = f'copying back what the apps saved on {place_words(to)}'
        if plan:
            copied_back(job, kind, here, lambda: add_without_deleting(job, kind, here, 'undo', plan, doing=doing))
        sync_drives(root_of(job.config, here))
        job.journal('unswitch', True, copied_back=True)
    apply_change(job.config, job.undo()['change'])
    job.save_settings()
    undo_move(job)
    sync_drives(root_of(job.config, here), root_of(job.config, to))
    job.journal('unswitch', True, files_back=True)


def unretire(job, kind, here):
    """Folders retired before setup ran (the backups') given their places back."""
    if away(job.config, here):
        return
    old = root_of(job.config, here) / OLD_NAME.format(kind=kind, id=job.id)
    for folder, rel, skip in zip(paths(job.config, kind, here), kind_folders(kind), kind_skips(kind)):
        free = not own_entries(folder, skip) if skip else not folder.exists()
        if free and (old / rel).exists():
            folder.parent.mkdir(parents=True, exist_ok=True)
            move_folder(old / rel, folder, skip)
    if old.is_dir():
        for left in sorted((p for p in old.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            if not any(left.iterdir()):
                left.rmdir()
        if not any(old.iterdir()):
            old.rmdir()


def undo_move(job):
    """The new copy taken out of the apps' places again and deleted; the old folders were
    never touched. Before the commit point only what the switch put in place goes, as it put
    it there (placed_record, put_there); what else is found there is left, and kept in the
    journal ("left", "changed") for the words that say how the job ended (left_words)."""
    journal = read_state(JOURNAL, job.state) or {}
    saved, phase = journal.get('undo', {}), journal.get('phase')
    switching = phase in ('switch', 'unswitch', 'lost')
    staging = Path(saved.get('staging', ''))
    kind, to, here = job.request['kind'], saved.get('to'), saved.get('here')
    # Nothing on a new place that is away: what was copied there stays in its
    # nekoserver-new- folder, which no app uses.
    there = not (to and away(job.config, to))
    if to and there and not saved.get('taken_back'):
        new_copy_taken_back(job, journal, staging)
    if there:
        made_gone(saved.get('made') or [])
    if kind == 'backups' and here not in (None, 'media') and switching:
        rebind_backups(job.config, job.out)
    if there and job.action == 'move' and staging.name.startswith('nekoserver-new-') and staging.is_dir():
        drop_staging(job, staging, phase == 'lost' or job.undo().get('keep_copy'))
    if job.action == 'back':
        restore_back_copy(job, journal)


def new_copy_taken_back(job, journal, staging):
    """undo_move's new copy taken out of the apps' places at the new place, back into its staging
    folder (`staging`), and the journal told what stayed there and whether the copy is kept."""
    saved, phase, committed = journal.get('undo', {}), journal.get('phase'), bool(journal.get('committed'))
    kind, to = job.request['kind'], saved.get('to')
    # After the commit point (an unswitch, a lost switch) the kind's folders at the new
    # place were the apps' own: the switch found them empty, and what the apps wrote in
    # them since was copied back to the old place (or, a lost switch, is kept: drop_staging).
    placed, proven = (None, True) if committed else placed_record(job, journal)
    left, changed = take_out_of_place(job, kind, to, staging, placed)
    if proven is None:
        left, changed = [], left + changed  # nothing there is provably anyone's
    elif changed:
        # What the job had put in place and that changed since stays where it is, recorded so
        # the Drives page shows it and deletes it, once the owner has looked, only while it
        # is still as it was left (keep_left). What the job never put there is never offered.
        for folder in sorted({str(Path(p).parent) for p in changed}):
            names = [Path(p).name for p in changed if str(Path(p).parent) == folder]
            keep_left(job.state, job.config, kind, job.id, folder, 'left', names=names)
    # The staging copy is deleted only when all of it is provably somewhere else: before the
    # commit point, when it holds exactly what the switch recorded (a file written into it
    # while it was put back is not provably the job's); after it (an unswitch, which copied
    # the new place back first), when every file in it is at the old place as it is here.
    if committed:
        # After the switch the apps used it: never deleted by the undo, kept and listed.
        keep = job.action == 'move'
    else:
        keep = job.action == 'move' and not (proven and copy_as_placed(job, kind, to, staging, placed))
    # Said once everything is back in the staging copy and before any of it is deleted:
    # take_back knows what is the job's only while the staging copy is whole, so an undo
    # done again after a power cut in the delete below never takes anything back again.
    job.journal(
        phase,
        committed,
        taken_back=True,
        left=left[:SHOWN],
        left_count=len(left),
        changed=changed[:SHOWN],
        changed_count=len(changed),
        changed_kept=bool(changed) and bool(proven),
        keep_copy=keep,
    )


def made_gone(made):
    """The folders a switch made above the kind's folders (put_in_place) taken away again, the
    deepest first, each only while it is empty (anything put in one since keeps it)."""
    for folder in sorted(map(Path, made), key=lambda p: -len(p.parts)):
        # Its hidden name while it was made (parents_like), if a stop came in between.
        for each in (folder.with_name(f'.{folder.name}.making'), folder):
            with contextlib.suppress(OSError):
                if each.is_dir() and not each.is_symlink() and not any(each.iterdir()):
                    each.rmdir()


def take_out_of_place(job, kind, to, staging, placed):
    """The new copy taken out of the apps' places again, into its staging folder: in each
    of the kind's folders what the switch put there (`placed`, one {name: print} per folder,
    None where it put none), or, `placed` None, all the kind's there. Returns (the paths of what
    was left that the job never put there, those of what it put there that was written in or
    changed since)."""
    left, changed = [], []
    folders = zip(paths(job.config, kind, to, staging), paths(job.config, kind, to), kind_skips(kind))
    for n, (copy_, target, skip) in enumerate(folders):
        names = placed_in(placed, n)
        if placed is not None and names is None:
            continue  # the switch put nothing in this folder: whatever is there is not the job's
        if target.is_dir() and not target.is_symlink() and not os.path.ismount(target):
            for path in take_back(target, copy_, names, skip):
                name = Path(path).name
                ours = names is not None and name in names and not os.path.lexists(copy_ / name)
                (changed if ours else left).append(path)
    return left, changed


def placed_in(placed, n):
    """What the switch put in the kind's `n`th folder (one {name: print} of `placed`), None where it
    put none or nothing is recorded."""
    if placed is None or n >= len(placed):
        return None
    return placed[n]


def take_back(target, copy_, names, skip):
    """The entries `names` the switch moved from `copy_` into `target` (None: every entry of
    the kind's there) moved back (put_there). Anything else stays where it is, and the folder
    with it; the paths of what stayed are returned (worked out from the folders, so an undo
    cut off before it said them finds them again)."""
    entries = own_entries(target, skip)
    mine = [e for e in entries if put_there(e, copy_, names)]
    left = sorted(str(e) for e in entries if e not in mine)
    if not left and not copy_.exists() and not any(os.path.lexists(target / name) for name in skip):
        # The folder the switch renamed into place, given its name in the copy back whole.
        copy_.parent.mkdir(parents=True, exist_ok=True)
        os.rename(target, copy_)
        return []
    if mine:
        copy_.parent.mkdir(parents=True, exist_ok=True)
        if not copy_.exists():
            made_like(copy_, target)
        for entry in mine:
            os.rename(entry, copy_ / entry.name)
        if not any(target.iterdir()):
            target.rmdir()
    return left


def put_there(entry, copy_, names):
    """Whether `entry` is one the switch moved from `copy_`: `copy_` no longer has its name
    (renames move, never copy, so one found beside a name still in `copy_` is someone
    else's), and, `names` given, its name is there and it is still exactly what was moved
    (its print; one written in or replaced since is not only the job's any more)."""
    if os.path.lexists(copy_ / entry.name) or (names is not None and entry.name not in names):
        return False
    known = None if names is None else names[entry.name]
    try:
        return known is None or entry_print(entry) == known
    except OSError:
        return False


def copy_as_placed(job, kind, to, staging, placed):
    """Whether the staging copy holds nothing but what the switch recorded, each entry as it
    was (put_there's test from the other side): only then is all of it the job's."""
    return only_kind_folders(kind, staging) and prints_as_placed(job.config, kind, to, staging, placed)


def only_kind_folders(kind, staging):
    """Whether the staging copy holds nothing but the kind's folders and the folders above them."""
    allowed = {Path(*Path(rel).parts[:n]) for rel in kind_folders(kind) for n in range(1, len(Path(rel).parts))}
    for top, folders, files in os.walk(staging):
        rel = Path(top).relative_to(staging)
        if str(rel) in kind_folders(kind):
            folders.clear()
            continue
        for name in folders + files:
            if rel / name not in allowed and str(rel / name) not in kind_folders(kind):
                return False
    return True


def prints_as_placed(config, kind, to, staging, placed):
    """Whether each entry in the staging copy's kind folders is one the switch recorded (`placed`),
    as it was then."""
    for copy_, names in zip(paths(config, kind, to, staging), placed):
        for entry in own_entries(copy_):
            known = (names or {}).get(entry.name)
            try:
                if known is None or entry_print(entry) != known:
                    return False
            except OSError:
                return False
    return True


# Where what an undo could not delete is, and the way to it on the page (kept_rows).
KEPT_THERE = (
    ' It is set aside in {kept}. That is not a shared folder. The Drives page lists it under Set-aside files, so '
    'you can delete it when you no longer need it.'
)
KEPT_WORDS = (
    ' NekoServer did not delete the copy it made on the new drive. Something was saved into it or changed in it '
    "while it was being put back, so it may hold files that are not NekoServer's." + KEPT_THERE
)
UNSWITCH_KEPT_WORDS = ' NekoServer did not delete the copy it made at the new place.' + KEPT_THERE
NOT_COPIED_BACK_KEPT_WORDS = ' What was not copied back stays at the new place.' + KEPT_THERE


BACK_UNDONE_WORDS = ' The old copy on {to} was being brought up to date when the change stopped.{kept} Your files on {here} were not touched.'
# Said only when a pass of the Move back did set something aside (back_kept).
BACK_KEPT_WORDS = ' What that replaced or deleted in it is set aside. The Drives page lists it under Set-aside files.'


def back_kept(job):
    """The set-aside folders a Move back's passes filled (each pass's empty one is taken away)."""
    return [e['path'] for e in kept_entries(job.state) if e.get('job') == job.id and e.get('step') == 'back']


def undone_words(job, words):
    """`words` (JobWords, or plain words) of a job that ended, with what its undo left at the new place
    (left_words); a promise that nothing was changed is taken back, by its code, while the undo
    has kept or changed something before the commit point (drop_staging keeps a new copy that may
    hold what is not the job's). A technical detail stays at the very end."""
    words = said_of(words)
    saved = read_state(JOURNAL, job.state) or {}
    undo = saved.get('undo') or {}
    if (undo.get('kept') or undo.get('changed')) and not saved.get('committed'):
        # Also "Nothing was changed, and your apps are running as before" (a copy that differed).
        words = words.instead('files_and_settings_kept')
        words = words.then(KEPT_WORDS.format(kept=undo['kept']) if undo.get('kept') else '')
    elif undo.get('kept') and saved.get('phase') == 'unswitch':
        kept_words = NOT_COPIED_BACK_KEPT_WORDS if undo.get('not_copied_back') else UNSWITCH_KEPT_WORDS
        words = words.unpromised().then(kept_words.format(kept=undo['kept']))
    if back_into_old_copy(saved):
        # Its copies went into the old copy (only adding, except in what its move had copied there).
        kept = BACK_KEPT_WORDS if back_kept(job) else ''
        undone = BACK_UNDONE_WORDS.format(to=place_words(undo['to']), kept=kept, here=place_words(undo.get('here')))
        words = words.instead('settings_kept').then(undone)
    return words.then(left_words(job))


def back_into_old_copy(saved):
    """Whether a journal (`saved`) is of a Move back undone before its commit point, whose copies
    went into the old copy on a drive that is there."""
    undo = saved.get('undo') or {}
    return bool(
        saved.get('job') == 'back'
        and not saved.get('committed')
        and undo.get('to')
        and undo.get('into_old_copy', True)
        and not undo.get('here_away')
    )


# How many of the paths an undo left are named: the page reads at most 200,000 bytes of a
# result (storage.rs), and a whole downloads folder could be more.
SHOWN = 20


def paths_listed(paths_, count):
    """The paths, and how many more there are: "a, b and 1,240 more"."""
    more = (count or len(paths_)) - len(paths_)
    if more <= 0:
        return said_list([str(p) for p in paths_])
    return counted(
        more,
        {'one': '{paths} and {count} more', 'other': '{paths} and {count} more'},
        paths=said_list([str(p) for p in paths_], 'plain'),
        count=number(more),
    )


def left_words(job):
    """What an undo left at the new place, said after how the job ended: what the job did not put
    there ("Nothing was changed" stays true: the job never touched it), and what it put there
    that was written in or changed since (undone_words then puts the promise right); '' when
    nothing."""
    undo = job.undo()
    left, changed = undo.get('left') or [], undo.get('changed') or []
    # A Move back's "new place" is the drive of the old copy: said by its name.
    where = f'On {place_words(undo["to"])}' if job.action == 'back' and undo.get('to') else 'At the new place'
    said = ''
    if left:
        said += (
            f' {where}, NekoServer found things it had not put there, and it did not move or delete them: '
            f'{paths_listed(left, undo.get("left_count"))}.'
        )
    if changed:
        said += (
            f' {where}, NekoServer could not be sure that some things hold only what it had put there. '
            'Something may have been saved in them or changed since, so it left them as they are: '
            f'{paths_listed(changed, undo.get("changed_count"))}. '
            + (
                'The Drives page lists them under Set-aside files, so you can delete them once you have looked at them.'
                if undo.get('changed_kept')
                else 'Look at them on the server, save what you need, and delete the rest.'
            )
        )
    if changed and job.action == 'back':
        # What a move back put in place came from its old copy, which no longer holds it.
        said += (
            ' They came from the old copy, which no longer holds them, so switching back to it is not offered any '
            'more. Move to… can still copy your files to that drive.'
        )
    return said


def drop_staging(job, staging, keep):
    """A move's new copy, taken out of the apps' places, deleted. Kept (`keep`) when it may hold
    what is not the job's: undoing a lost switch, an app's writes since the start (an upload
    from a phone); before the commit point, something written into it (copy_as_placed). Then
    only its empty folders go, and the journal says where the rest is kept."""
    import shutil

    saved = read_state(JOURNAL, job.state) or {}
    # Before the commit point a copy is kept only when something not the job's was found in it.
    foreign = bool(keep) and not saved.get('committed')
    if not keep and drive_inside(staging):
        keep = foreign = True  # never deleted across another drive connected inside it
    if not keep:
        shutil.rmtree(staging)
    elif not remove_empty(staging):
        keep_left(job.state, job.config, job.request['kind'], job.id, staging, 'new_copy', foreign=foreign)
        job.journal(saved.get('phase'), bool(saved.get('committed')), kept=str(staging))


OLD_COPY_GONE = 'That old copy is not there any more.' + AND_NOTHING_CHANGED


def old_copy(job, gone=OLD_COPY_GONE, by='copy'):
    """The old copy the request names (`by` its move's id, "copy", or, for a delete, by the id that
    changes with what it holds, "id"), or Stop with the words `gone`."""
    kind, copy = job.request['kind'], job.request['copy']
    found = [c for c in old_copies(job.config, measure=lambda _paths: 0) if (c['kind'], c[by]) == (kind, copy)]
    if len(found) != 1:
        raise Stop(gone, 'Press Scan for drives to see what is there now.')
    return found[0]


def back(job):
    """Job B "back": while the old copy exists, the kind goes back to it, with a fresh copy
    of what changed since (the old copy is the target of the copy)."""
    kind = job.request['kind']
    found = old_copy(job)
    # Into an old copy only while all it holds is somewhere else too (unproven): Move back's
    # last copy deletes in it what is not at the place the files are now.
    problem = back_problem(job.config, found, job.state)
    if problem:
        raise Stop(problem + AND_NOTHING_CHANGED)
    here, to = place_of(job.config, kind), found['place']
    need(job, to)
    lost = away(job.config, here)
    size = 0 if lost else du(paths(job.config, kind, here))
    # The old copy takes in what changed since the move: its drive needs the room for that.
    room, free = int(size * MARGIN) - du([found['path']]), free_bytes(root_of(job.config, to))
    if free < room:
        raise Stop(
            f'There is not enough room on {place_words(to)}. It needs {size_words(room)} more, and '
            f'{size_words(free)} is free.' + AND_NOTHING_CHANGED
        )
    # The same warning and tick as a move to that drive.
    beside_ticked(job, kind, to, 'back')
    staging = root_of(job.config, to) / NEW_COPY.format(kind=kind, id=job.id)
    if os.path.lexists(staging):
        # The old copy is renamed to that name (Linux renames over an empty folder), and an
        # undo deletes what it does not know there.
        raise Stop(
            f'Something already has the name NekoServer gives the new copy: {staging}. NekoServer does not know '
            'what it is, so it leaves it alone.' + AND_NOTHING_CHANGED
        )
    job.journal(
        'copy',
        False,
        staging=str(staging),
        here=here,
        to=to,
        before=steps_working(job.config),
        here_away=bool(lost),
        into_old_copy=False,
    )
    try:
        os.rename(found['path'], staging)
    except OSError as error:
        raise Stop(
            f'NekoServer could not use the old copy on {place_words(to)}.'
            + AND_NOTHING_CHANGED
            + ' '
            + trouble_said(error, job.config),
            READ_ONLY_ADVICE.format(drive=place_words(to)),
        ) from error
    # Checked again once renamed (no app or person writes into it under its new name): a file
    # put into it between the check above and the rename is never copied over or deleted.
    try:
        why = None if lost else unproven(job.state, found, job.config, base=staging)
        if why:
            raise Stop(unproven_words(found, why) + AND_NOTHING_CHANGED)
        # From here its copies go into the old copy (undone_words says so if the job stops).
        job.journal('copy', False, into_old_copy=True)
    except BaseException:
        # Nothing was copied into it yet: it gets its own name back.
        if staging.is_dir() and not os.path.lexists(found['path']):
            os.rename(staging, found['path'])
        raise
    if lost:
        # The way out when the drive they were moved to is lost: the old copy is put
        # back as it is, and nothing is read or written on the lost drive.
        switch_data(job, kind, here, to, [], paths(job.config, kind, to, staging), 0)
        note_newer(job.state, found['path'], held=False)
        return filled(
            'Your apps use the older copy of {kind} on {to} again, as it was. {lost} Files added to {kind} or changed '
            'since the move are not in that copy. They stay on {here}, in case that drive is connected again.',
            kind=KIND_NAMES[kind],
            to=place_words(to),
            lost=lost,
            here=place_words(here),
        )
    switch_data(job, kind, here, to, paths(job.config, kind, here), paths(job.config, kind, to, staging), size)
    note_newer(job.state, found['path'], held=False)
    (job.state / COPY_RECORD.format(kind=kind, id=found['copy'])).unlink(missing_ok=True)
    kept = back_kept(job)
    return filled(
        'Everything in {kind} is back on {to}. The copy on {here} stays until you delete it.',
        kind=KIND_NAMES[kind],
        to=place_words(to),
        here=place_words(here),
    ) + (
        f' Where the old copy had another version of a file, or a file that is gone now, that version is set '
        f'aside in {paths_listed(kept, len(kept))}. The Drives page lists it under Set-aside files.'
        if kept
        else ''
    )


def delete_old(job):
    """Job B "delete_old": the old copy renamed to its "being deleted" name first (never
    offered again), then deleted."""
    import shutil

    entry, now = kept_found(job)
    if entry is not None:
        return delete_kept(job, entry, now)
    found = old_copy(job, CHANGED_SINCE, by='id')
    need(job, found['place'])
    problem = delete_problem(job.config, found['kind'])
    if problem:
        here = place_of(job.config, found['kind'])
        advice = (
            PLUG_IN
            if away(job.config, here)
            else 'Check that drive (its cable), then press Scan for drives and try again.'
        )
        raise Stop(f'{problem}' + AND_NOTHING_DELETED, advice.format(drive=place_words(here)))
    if not same_words(job.request.get('confirm', ''), found['delete_words']):
        raise Stop('The words you typed do not match.' + AND_NOTHING_DELETED, f'Type exactly: {found["delete_words"]}')
    refuse_drive_inside(found['path'])
    # Without the tick that what may be the only copy was saved, the contents are checked first.
    if job.request.get('saved_ok') is not True:
        only_here_check(job, found['kind'], found['path'], 'old copy')
    gone = Path(found['path']).with_name(DELETING.format(kind=found['kind'], id=found['copy']))
    if os.path.lexists(gone):
        raise Stop(
            f'Something on {found["place_words"]} already has the name NekoServer gives a folder it deletes: {gone}. '
            'NekoServer does not know what it is, so it leaves it alone.' + AND_NOTHING_DELETED,
            'Look at that folder on the server. Move it somewhere else or delete it yourself, then try again.',
        )
    # The rename, the step that can fail (a drive that went read-only), comes before the commit
    # point: a power cut before it is passed puts the old copy's name back (undo_cut_off).
    job.journal('rename', False, deleting=str(gone), original=found['path'])
    job.progress('delete')
    try:
        os.rename(found['path'], gone)
    except OSError as error:
        raise Stop(
            f'NekoServer could not delete the old copy on {found["place_words"]}.'
            + AND_NOTHING_DELETED
            + ' '
            + trouble_said(error, job.config),
            READ_ONLY_ADVICE.format(drive=found['place_words']),
        ) from error
    # Checked again under its new name, where nothing writes into it any more: what was saved into
    # it while it was compared (which can take hours) is never deleted unchecked.
    if copy_id(found['path'], gone) != job.request['copy']:
        os.rename(gone, found['path'])
        note_newer(job.state, found['path'], why='changed')
        raise Stop(
            'Something was saved into this old copy, or changed in it, while NekoServer was checking it.'
            + AND_NOTHING_DELETED,
            'Look in it and save what you need. Then press Scan for drives and try again.',
        )
    job.journal('delete', True, renamed=True)
    shutil.rmtree(gone)
    note_newer(job.state, found['path'], held=False)
    (job.state / COPY_RECORD.format(kind=found['kind'], id=found['copy'])).unlink(missing_ok=True)
    return filled(
        'The old copy of {kind} on {drive} is deleted.', kind=KIND_NAMES[found['kind']], drive=found['place_words']
    )


def only_here(config, kind, base):
    """What deleting the copy at `base` would lose, as paths in it: everything that is not a folder
    (files, links and the rest) outside the kind's own folders (outside_entries), and in them what is
    not at the same place where the kind is now with the same contents, by checksum (rsync --checksum
    --dry-run). None when that can not be proven (then nothing may be deleted): the kind's drive is
    away, a folder can not be read, or the comparison stopped (any rsync exit code but 0)."""
    import migrate

    here = place_of(config, kind)
    if away(config, here):
        return None
    try:
        found = outside_entries(kind, base)
    except OSError:
        return None
    folders = zip(paths(config, kind, here, base), paths(config, kind, here), kind_skips(kind), kind_folders(kind))
    for copy_, now, skip, rel in folders:
        if copy_.is_symlink() or not copy_.is_dir():
            continue  # a link or a file in its place is outside_entries'
        if not now.is_dir():
            try:
                found += [os.path.join(rel, name) for name in not_folders(copy_, skip)]
            except OSError:
                return None
            continue
        lines = migrate.differences(copy_, now, **copy_skip(skip))
        if migrate.comparison_stopped(lines):
            return None
        found += [os.path.join(rel, line.split(' ', 1)[-1]) for line in lines if counted_line(line)]
    return found


def counted_line(line):
    """Whether a line of rsync's --itemize-changes names an entry of the copy that is not where the
    kind is now with the same contents: sent (<, >), made there (c) or a hard link (h), and not a
    folder (a folder's files have lines of their own)."""
    return line[:1] in '<>ch' and line[1:2] in 'fLDS'


def not_folders(folder, skip=()):
    """Every entry in `folder` and below it that is not a folder (a link to one included, never
    followed), as paths relative to it; another kind's folders in it (`skip`) left out. Raises
    OSError when a folder in it can not be read."""
    found = []

    def unreadable(error):
        raise error

    for top, folders, files in os.walk(folder, onerror=unreadable):
        rel = os.path.relpath(top, folder)
        if rel == '.':
            folders[:] = [name for name in folders if name not in skip]
            files = [name for name in files if name not in skip]
        links = [name for name in folders if os.path.islink(os.path.join(top, name))]
        folders[:] = [name for name in folders if name not in links]
        found += [os.path.normpath(os.path.join(rel, name)) for name in sorted(files + links)]
    return found


def outside_entries(kind, base):
    """What the copy at `base` holds outside the kind's own folders: at its top, in a folder of its
    own, or in another kind's folder inside one of the kind's. Every entry that is not a folder,
    as paths relative to `base`; an empty folder holds nothing to lose. Nothing of the kind's own
    folders is read (cheap enough for drawing the page). Raises OSError when a folder can not be
    read."""
    own = dict(zip(kind_folders(kind), kind_skips(kind)))
    found = []

    def unreadable(error):
        raise error

    for top, folders, files in os.walk(base, onerror=unreadable):
        rel = os.path.relpath(top, base)
        if rel in own:
            # The kind's own folder: only another kind's folders in it are outside it.
            inner = own[rel]
            found += [os.path.join(rel, name) for name in sorted(files) if name in inner]
            links = [name for name in folders if name in inner and os.path.islink(os.path.join(top, name))]
            found += [os.path.join(rel, name) for name in links]
            folders[:] = [name for name in folders if name in inner and name not in links]
            continue
        links = [name for name in folders if os.path.islink(os.path.join(top, name))]
        folders[:] = [name for name in folders if name not in links]
        found += [os.path.normpath(os.path.join(rel, name)) for name in sorted(files + links)]
    return found


def drive_inside(folder):
    """The folder in `folder` (or `folder` itself) where another drive is connected, or None: a
    mount point the kernel's mount table names there, or a folder on another filesystem. A delete
    never crosses onto it: the copies and comparisons leave it out (rsync -x), so nothing proves
    that what it holds is anywhere else."""
    from neko_common import mount_table

    folder = Path(folder)
    real = os.path.realpath(folder)
    for point, _kind in mount_table() or []:
        if point == real or point.startswith(real.rstrip('/') + '/'):
            return Path(point)
    try:
        if os.path.ismount(folder):
            return folder
        device = folder.lstat().st_dev
    except OSError:
        return None
    for top, folders, _files in os.walk(folder):
        for name in folders:
            path = Path(top, name)
            with contextlib.suppress(OSError):
                held = path.lstat()
                if not path.is_symlink() and (held.st_dev != device or os.path.ismount(path)):
                    return path
    return None


def drive_inside_words(inside):
    """What a delete says when it will not cross onto another drive (drive_inside)."""
    return f'Another drive is connected inside this folder: {shown_path(inside)}. Disconnect it first.'


def refuse_drive_inside(*folders):
    """Stop before a delete changes anything when another drive is connected inside one of `folders`."""
    for folder in folders:
        inside = drive_inside(folder)
        if inside:
            raise Stop(drive_inside_words(inside) + AND_NOTHING_DELETED, 'Then press Scan for drives and try again.')


def shown_path(path):
    """A path as a sentence can say it: a byte that is not text, and a line break, written out."""
    text = os.fsencode(str(path)).decode('utf-8', 'backslashreplace')
    return text.replace('\n', '\\n')


# "1 file", "1,200 files" (counted(), its number shown with number()).
FILES = {'one': '{count} file', 'other': '{count} files'}
# What a delete without the tick says when the copy (an old copy, or a move's kept copy) was compared
# with where the kind is now, file by file with checksums (only_here): could not, or what differs.
ONLY_HERE_WORDS = {
    'old copy': {
        'unchecked': 'NekoServer could not compare this old copy with {kind}.',
        'one': '{count} file in this old copy is missing from {kind} now, or differs from the version there: {first}.',
        'other': (
            '{count} files in this old copy are missing from {kind} now, or differ from the versions there, for '
            'example {first}.'
        ),
    },
    'copy': {
        'unchecked': 'NekoServer could not compare this copy with {kind}.',
        'one': '{count} file in this copy is missing from {kind} now, or differs from the version there: {first}.',
        'other': (
            '{count} files in this copy are missing from {kind} now, or differ from the versions there, for example '
            '{first}.'
        ),
    },
}


def only_here_check(job, kind, path, what):
    """A delete without the tick: every file in the copy at `path` must be in the kind's folders where
    they are now, with the same contents; otherwise nothing is deleted, the copy is flagged, and the
    result says how many files are only there. Runs with the apps running; a stop leaves all as it was."""
    job.progress('compare')
    found = only_here(job.config, kind, Path(path))
    words = ONLY_HERE_WORDS[what]
    if found is None:
        raise Stop(
            filled(words['unchecked'], kind=KIND_NAMES[kind]) + AND_NOTHING_DELETED,
            'Press Scan for drives and try again. To delete it anyway, tick that you have saved what you need.',
        )
    if found:
        note_newer(job.state, str(path), why='only_here')
        first = paths_listed([shown_path(p) for p in found[:3]], len(found))
        raise Stop(
            counted(len(found), words, count=number(len(found)), kind=KIND_NAMES[kind], first=first)
            + AND_NOTHING_DELETED,
            'Look in it and save what you need. To delete it anyway, tick that you have saved what you need.',
        )


# ---- system errors said in plain words --------------------------------------------------------

TROUBLE_WORDS = {
    'read_only': '{drive} cannot be written to right now. It may have become read-only after a disk error.',
    'full': '{drive} is full.',
    'not_allowed': 'NekoServer was not allowed to change a file on {drive}.',
    'gone': '{drive} is not connected, or a folder NekoServer needs on it is gone.',
    'io': '{drive} could not be read or written. It may be failing.',
}
TROUBLE_ERRNO = {
    30: 'read_only',
    28: 'full',
    122: 'full',
    13: 'not_allowed',
    1: 'not_allowed',
    2: 'gone',
    19: 'gone',
    6: 'gone',
    5: 'io',
}
TROUBLE_TEXT = (
    ('Read-only file system', 'read_only'),
    ('No space left', 'full'),
    ('Disk quota', 'full'),
    ('Permission denied', 'not_allowed'),
    ('Operation not permitted', 'not_allowed'),
    ('Input/output error', 'io'),
    ('No such file or directory', 'gone'),
)


def trouble(error, config):
    """(a plain sentence for a system error, naming the drive; the raw words to put once at the end
    as "Technical detail"), or (the error's own words, '') for one NekoServer wrote itself."""
    import migrate
    from neko_common import place_holding

    raw = str(error).strip()
    if not isinstance(error, (OSError, migrate.CopyStopped)):
        said = app_names(raw).rstrip('.')
        return said[:1].upper() + said[1:] + '.', ''
    which = TROUBLE_ERRNO.get(getattr(error, 'errno', None))
    which = which or next((w for text, w in TROUBLE_TEXT if text in raw), None)
    path = getattr(error, 'filename', None) or getattr(error, 'target', None)
    place = None
    with contextlib.suppress(Exception):
        place = place_holding(config, Path(str(path))) if path else None
    drive = place_words(place) if place else 'A drive'
    if path and own_notes(path):
        drive = 'The system drive, where NekoServer keeps its own notes,'
    plain = TROUBLE_WORDS[which].format(drive=drive) if which else 'A file could not be copied, moved or read.'
    return plain, raw


# NekoServer's own notes of the Drives jobs (journal, result, records), and their temporary files.
OWN_NOTES = re.compile(
    r'\.?(?:journal|result|look|progress|kept|newer|waiting|places|placed-[0-9a-f]+|old-[a-z]+-[0-9a-f]+)\.json.*'
)


def own_notes(path):
    """Whether `path` is one of NekoServer's own notes (OWN_NOTES, or in its state folders)."""
    path = Path(str(path))
    return bool(OWN_NOTES.fullmatch(path.name)) or any(folder in path.parents for folder in (Path(STATE), RUN_FOLDER))


def trouble_said(error, config):
    """trouble's two parts as they go at the end of a result: the plain sentence, then the detail
    (JobWords, which keeps the detail last when more is said)."""
    plain, raw = trouble(error, config)
    return JobWords(plain, detail=raw)


def trouble_words(error, config):
    """trouble_said's words."""
    return str(trouble_said(error, config))


def app_names(text):
    """Service names in a message as the apps' names (Jellyfin's service is said "Jellyfin")."""
    names = {a['id']: a['name'] for a in SHARED.get('apps', []) if isinstance(a, dict) and 'id' in a}
    names.update(
        {'backup': 'the nightly backup', 'app-backup': 'the app backup', 'host-backup': 'the server settings backup'}
    )

    def said(found):
        core = found[1]
        return names.get(core) or names.get(core.split('-')[0]) or core.replace('-', ' ')

    return re.sub(r'nekoserver-([a-z0-9-]+)\.(?:service|timer|socket|path)', said, text)


CHANGED_SINCE = (
    'What you asked to delete is not there any more, or it changed after the page showed it.' + AND_NOTHING_DELETED
)
READ_ONLY_ADVICE = (
    'A drive that suddenly cannot be written to is often read-only after a disk error. Check {drive} (its cable, '
    'and its health on this page), then press Scan for drives and try again.'
)


def kept_found(job):
    """(the kept entry the request names by its id, as kept_rows gave it, and what it holds now),
    or (None, None)."""
    for entry in set_aside(job.state):
        if entry.get('kind') == job.request['kind'] and kept_there(entry) and not away(job.config, entry['place']):
            now = kept_print(entry)
            if kept_id(entry, now) == job.request['copy']:
                return entry, now
    return None, None


def delete_kept(job, entry, now):
    """What a job kept aside (kept_rows) deleted, only while it is exactly what was recorded: moved
    into a "being deleted" folder at the top of its drive first (the journal names both, so a power
    cut half-way is finished at the start), then deleted."""
    import shutil

    kind = entry['kind']
    problem = delete_problem(job.config, kind, 'set_aside')
    if problem:
        raise Stop(f'{problem}' + AND_NOTHING_DELETED, PLUG_IN.format(drive=place_words(place_of(job.config, kind))))
    if entry.get('print') is None or now != entry['print']:
        raise Stop(
            'These set-aside files changed after NekoServer set them aside, so NekoServer does not delete them.'
            + AND_NOTHING_DELETED,
            'Press Scan for drives. The page then says what you can do with them.',
        )
    wanted = delete_words(kind, kept=True)
    if not same_words(job.request.get('confirm', ''), wanted):
        raise Stop('The words you typed do not match.' + AND_NOTHING_DELETED, f'Type exactly: {wanted}')
    path = Path(entry['path'])
    moving = [path / name for name in entry['names']] if entry.get('names') is not None else [path]
    refuse_drive_inside(*(p for p in moving if os.path.lexists(p)))
    if job.request.get('saved_ok') is not True:
        if not kept_needs_tick(job.state, entry):
            # A move's new copy kept by its undo: deleted without the tick once its contents are checked.
            only_here_check(job, kind, entry['path'], 'copy')
        else:
            # Set-aside files may be the only copy of what they hold: the page's tick, checked here too.
            raise Stop(
                'Set-aside files may be the only copy of what they hold.' + AND_NOTHING_DELETED,
                'Tick that you have looked at them and saved what you need, then press Delete set-aside files again.',
            )
    gone = root_of(job.config, entry['place']) / DELETING.format(kind=kind, id=job.request['copy'])
    if os.path.lexists(gone):
        raise Stop(
            f'Something on {place_words(entry["place"])} already has the name NekoServer gives a folder it deletes: '
            f'{gone}. NekoServer does not know what it is, so it leaves it alone.' + AND_NOTHING_DELETED,
            'Look at that folder on the server. Move it somewhere else or delete it yourself, then try again.',
        )
    # Moved into the "being deleted" folder before the commit point (that can fail: a drive gone
    # read-only); a power cut before it is passed moves them back (undo_cut_off).
    job.journal('rename', False, deleting=str(gone), moving=[str(p) for p in moving])
    job.progress('delete')
    try:
        moved_into(gone, moving)
    except OSError as error:
        set_aside_put_back(job.config, job.undo())
        raise Stop(
            'NekoServer could not delete these set-aside files.'
            + AND_NOTHING_DELETED
            + ' '
            + trouble_said(error, job.config),
            READ_ONLY_ADVICE.format(drive=place_words(entry['place'])),
        ) from error
    # Checked again where nothing writes into them any more (as an old copy's delete does).
    moved = (
        {'path': str(gone), 'names': entry['names']}
        if entry.get('names') is not None
        else {'path': str(gone / path.name)}
    )
    if kept_print(moved) != entry['print']:
        set_aside_put_back(job.config, job.undo())
        note_newer(job.state, entry['path'], why='changed')
        raise Stop(
            'Something was saved into these set-aside files, or changed in them, while NekoServer was checking them.'
            + AND_NOTHING_DELETED,
            'Press Scan for drives. The page then says what you can do with them.',
        )
    job.journal('delete', True)
    kept_save(
        job.state,
        [e for e in kept_entries(job.state) if e['path'] != entry['path'] or e.get('names') != entry.get('names')],
    )
    shutil.rmtree(gone)
    note_newer(job.state, entry['path'], held=False)
    shown = (
        f'{paths_listed([p.name for p in moving], len(moving))} in {path}' if entry.get('names') is not None else path
    )
    return f'The set-aside files ({shown}) are deleted.'


def moved_into(gone, moving):
    """The entries `moving` that are still there moved into the folder `gone` (made when missing)."""
    for entry in moving:
        if os.path.lexists(entry):
            gone.mkdir(mode=0o700, exist_ok=True)
            os.rename(entry, gone / Path(entry).name)


WORK = {'use': use, 'release': release, 'move': move, 'back': back, 'delete_old': delete_old}


# ---- D: a mirror's replacement drive (mirror_add.py, with this file's erase) ---------------


# The programs whose words mirror_add reads ("missing", "faulty", "write errs"), run in English
# whatever language the PC is set to: they print device paths and numbers, never a person's names
# (findmnt does, as the system's language writes them, so it keeps that language).
IN_ENGLISH = ('btrfs', 'mdadm')


def ran(argv, timeout=None):
    """(exit code, what it said) of a command, for mirror_add: a missing tool, or one past
    its time limit, says so."""
    import subprocess

    from neko_common import in_english

    env = in_english() if argv[0] in IN_ENGLISH else None
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, str(error)
    return done.returncode, done.stdout + done.stderr


def mirror_context(job):
    import mirror_add

    return mirror_add.Context(**mirror_named(job))


def mirror_named(job):
    """What mirror_add.Context and mirror_make.Context are both given."""
    return {
        'run': ran,
        'erase': lambda *given, **more: erase(*given, config=job.config, **more),
        'refused': Refused,
        'journal': lambda phase, committed=False, undo=None: job.journal(phase, committed, **(undo or {})),
        'progress': job.progress,
        'clear': lambda: own_journal_gone(job),
        # The mirror's drive is checked before the erase, the add and a cut-off finish.
        # Always given, so a Context without it fails loudly.
        'away': lambda folder: mirror_drive_away(job.config, folder),
        'let_go': lambda: let_go_of_operation(job),
    }


def own_journal_gone(job):
    """The journal removed only while it is this job's: a run that follows a rebuild without the
    operation lock must never remove one another job wrote meanwhile."""
    if (read_state(JOURNAL, job.state) or {}).get('id') == job.id:
        (job.state / JOURNAL).unlink(missing_ok=True)


def another_at_work(job):
    """Whether the journal is another job's now (one at work, or cut off and waiting)."""
    saved = read_state(JOURNAL, job.state)
    return bool(saved) and saved.get('id') != job.id


# Held by the run that follows a Btrfs rebuild once it has let go of the operation lock.
MIRROR_LOCK = 'mirror.lock'


def let_go_of_operation(job):
    """A Btrfs rebuild from its commit point on (btrfs replace start took the drive; the
    committed journal tracks it): the operation lock is let go for the hours of the copy and
    the balance. The nightly backups, the USB copy and the monthly check give way to that
    lock, so they would be put off exactly while the pool has no second copy. The journal
    still keeps upgrades, drive moves, Update now and other Drives jobs waiting
    (migrate.unfinished_job, the runtime's waits_for), and the mirror's own lock keeps a
    second run (Try again, a start) from following the same rebuild meanwhile."""
    from neko_common import ensure_directory, hold_operation

    if getattr(job, 'following', None) is None:
        ensure_directory(job.folder, 0o700)
        job.following = hold_operation(job.folder / MIRROR_LOCK)
        if job.following is None:
            return  # another run follows it already: this one keeps the operation lock
    held = getattr(job, 'held', None)
    if held is not None:
        held.close()


MIRROR_FOLLOWED_WORDS = (
    "Your mirror's new drive is being filled right now, and NekoServer is watching it. Cancelling would stop "
    'nothing: the copy goes on by itself, and the change ends by itself once the copy is done. Wait until the '
    'Drives page shows the mirror is healthy.'
) + AND_NOTHING_CHANGED
MIRROR_BUSY = (
    "A mirror's new drive is being filled right now. Other changes on the Drives page wait until that is done."
)


def mirror_followed(job):
    """Whether a run follows a mirror's rebuild now (it holds the mirror's own lock)."""
    from neko_common import held_lock_reason

    lock = job.folder / MIRROR_LOCK
    return lock.exists() and bool(held_lock_reason([(lock, MIRROR_BUSY)]))


def mirror_drive_away(config, folder):
    """None when the drive that holds `folder` (a mirror's mount) is there and the one the
    settings name; "missing" or "other" when not; None for a folder on no drive of theirs."""
    from neko_common import drive_away, place_holding

    place = place_holding(config, folder)
    return drive_away(config, place) if place else None


def mirror_job(job):
    """Job D: mirror_add.py lays the disk out like the member still there (this file's erase) and
    adds it."""
    import mirror_add

    confirmed_disk(job)
    return mirror_add.run_job(job.request, mirror_context(job))


def confirmed_disk(job, released=None):
    """The disk a mirror's job may erase, as it is now, or Stop: the one the page showed, with
    what it showed on it, and the words typed are its words (`released`: refusal's own)."""
    row = chosen_disk(job, 0, released)
    if not same_words(job.request.get('confirm', ''), confirm_words(row)):
        raise Stop(
            'The words you typed do not match the disk.' + AND_NOTHING_ERASED, f'Type exactly: {confirm_words(row)}'
        )
    as_shown(job, row)
    return row


# ---- the media drive gets a second drive (mirror_make.py and mirror_copy.py, with this file's erase)


def protect_context(job, started_here=True):
    """mirror_make's Context. `started_here`: the apps the job stopped are this start's, so it
    starts them again; after a restart Docker starts them itself, once the resume has ended."""
    import migrate
    import mirror_copy
    import mirror_make
    from neko_common import drive_folder

    media = mirror_make.Media(job.config['storage']['media_hdd'], drive_folder(job.config, 'media'))
    return mirror_make.Context(
        media=media,
        config=job.config,
        refusal=refusal,
        stop_apps=lambda noted: migrate.stop_writers(out=job.out, note=noted, own=left_alone()),
        start_apps=lambda stopped: (migrate.start_again(stopped, out=job.out) or []) if started_here else [],
        noted=lambda: {**job.undo(), 'phase': (read_state(JOURNAL, job.state) or {}).get('phase')},
        media_failing=media_failing,
        protection=mirror_copy.Protection(job.state),
        moves=mirror_copy.Moves(
            job.settings_files[-1] if job.settings_files else None,
            taken=lambda config: settings_taken(job, config),
            own=left_alone(),
            out=job.out,
            umask=system_umask_held,
        ),
        **mirror_named(job),
    )


def settings_taken(job, config):
    """The settings a whole-drive move wrote into its one file, taken by the job and put into every
    other copy of them."""
    if config != job.config:
        job.config.clear()
        job.config.update(config)
    job.save_settings()


# The dashboard's last reading, whose judgement of a drive's health is the one the pages show.
READING = Path('/run/nekoserver-dashboard/status.json')


def media_failing(reading=None):
    """Whether the dashboard's last reading says that the media drive is failing."""
    from neko_common import json_object

    rows = json_object(reading or READING).get('storage')
    return any(
        isinstance(row, dict) and row.get('id') == 'media_hdd' and (row.get('smart') or {}).get('status') == 'fail'
        for row in (rows if isinstance(rows, list) else [])
    )


def protect_offer(config, state, tree, disks):
    """look.json's `protect` (mirror_make.offer), or None without a media drive in the settings."""
    import mirror_make

    if not isinstance((config.get('storage') or {}).get('media_hdd'), dict):
        return None
    looking = Job({'id': None, 'job': 'look'}, config, [], state)
    return mirror_make.offer(protect_context(looking), tree, disks)


def protect_job(job):
    """The media drive's second drive, chosen and confirmed on the page."""
    import mirror_make

    row = confirmed_disk(job)
    world = dict(world_now(job.config), named=settings_uuids(job.config))
    fields = mirror_make.run_job(row, protect_context(job), world['lsblk'], describe(world))
    protection_tidied(job.config, job.state, job.out)
    return fields


def protect_join_job(job):
    """The second yes: the old media drive, which the files were moved off, becomes the second copy.
    The only caller that names a drive `refusal` may let go of, and only the one remembered."""
    import mirror_copy

    ctx = protect_context(job)
    record = mirror_copy.half_record(ctx)
    row = confirmed_disk(job, released=record['old']['uuid'] if record else None)
    return mirror_copy.second_yes(row, ctx)


def protect_back_job(job):
    import mirror_copy

    return mirror_copy.gone_back(protect_context(job))


def protect_resumed(job, saved):
    """One of PROTECT_JOBS cut off before its commit point, in this start (Retry) or an earlier one."""
    import mirror_copy
    import mirror_make

    ctx = protect_context(job, started_here=saved.get('boot') == this_boot())
    return mirror_copy.join_undone(ctx) if job.action == 'protect_join' else mirror_make.resume(saved, ctx)


def protect_finished(job, saved):
    import mirror_copy
    import mirror_make

    ctx = protect_context(job)
    if job.action == 'protect_join':
        return mirror_copy.join_finished(saved['undo'], ctx)
    fields = mirror_make.finish(saved, ctx)
    protection_tidied(job.config, job.state, job.out)
    return fields


def protect_given_up(job, saved):
    """Cancel this change for one of PROTECT_JOBS: the words of its result."""
    import mirror_copy
    import mirror_make

    ctx = protect_context(job, started_here=saved.get('boot') == this_boot())
    if job.action == 'protect_join' and not saved.get('committed'):
        return mirror_copy.join_undone(ctx)['message']
    return mirror_make.give_up(saved, ctx)


def protection_waits(state):
    """Whether a new drive whose try ended while it was not connected is still to be made free."""
    import mirror_copy

    return (mirror_copy.Protection(state or STATE).read() or {}).get('step') == mirror_copy.LEFT


def protection_tidied(config, state=None, out=print):
    """mirror_copy.tidied, at a start, before each job and after Add protection; what does not work
    now is tried again. Not while a change is unfinished, which may still need what is remembered."""
    import mirror_copy

    if mirror_copy.Protection(state or STATE).read() is None or read_state(JOURNAL, state) is not None:
        return
    looking = Job({'id': None, 'job': 'look'}, config, [], state, out=out)
    try:
        mirror_copy.tidied(protect_context(looking))
    except (OSError, RuntimeError, KeyError) as error:
        out(f'What Add protection left could not be tidied up yet: {error}')


def mirror_add_finished(job, saved):
    import mirror_add

    return mirror_add.finish(saved, mirror_context(job))


# The jobs that end by themselves once a mirror's new drive is filled. They follow it for hours
# with the apps running, keep their own journal, and say their own results.
MIRROR_JOBS = {
    'mirror_add': mirror_job,
    'protect': protect_job,
    'protect_join': protect_join_job,
    'protect_back': protect_back_job,
}
# Those that give the media drive its second drive.
PROTECT_JOBS = ('protect', 'protect_join', 'protect_back')


# ---- running a request, and the boot's resume ------------------------------------------------


REQUEST = RUN_FOLDER / FACTS.get('request', 'request.json')


def request_path(value):
    """The request the unit names: only the control service's own request file, which it
    writes after checking each field (storage.rs), never another file."""
    wanted = os.path.realpath(REQUEST)
    if os.path.realpath(str(value)) != wanted:
        raise SystemExit(f'The request must be {wanted}')
    return wanted


def read_request(path):
    from neko_common import read_journal

    request = read_journal(path, FORMAT)
    if not request or request.get('job') not in JOBS or not re.fullmatch(r'[0-9a-f]{16}', str(request.get('id'))):
        raise SystemExit(f'{path}: not a storage request')
    return request


def request_done(path, request):
    """The request is taken away once its job has ended, however it ended. The control
    service counts a request file younger than a minute as a job on its way (storage.rs,
    ON_ITS_WAY: the time systemd may take to start this unit), so a file left behind would
    keep the Drives page on "Working on it…" with every button off for up to a minute.
    Only this job's own request: a newer one is never touched."""
    from neko_common import read_journal

    try:
        waiting = read_journal(path, FORMAT)
        if waiting and waiting.get('id') == request.get('id'):
            os.unlink(path)
    except OSError:
        pass


def run_request(request, config, settings_files, state=None, folder=None, out=print):
    """One request, start to end, under the one guard every entry point has (guarded)."""
    return guarded(
        Job(request, config, settings_files, state, folder, out),
        requested,
        request,
        config,
        settings_files,
        state,
        folder,
        out,
    )


def guarded(job, work, *given):
    """`work(*given)` with nothing let through: whatever stops it, the page gets a result, the journal
    stays for Try again and the next start, and the words never claim that nothing was changed."""
    try:
        return work(*given)
    except Exception as error:  # noqa: BLE001
        said = read_state(RESULT, job.state) or {}
        if said.get('id') == job.id and said.get('state') not in (None, 'working'):
            return 1  # it said how it ended already; what stopped after that changes nothing of it
        saved = read_state(JOURNAL, job.state)
        job.result(
            'failed',
            'The change stopped before it was finished. The Drives page shows where your files are now. '
            + trouble_words(error, job.config),
            stuck_advice(job.config, saved) if saved else 'Press Scan for drives, then try again.',
        )
        return 1


DOCKER_WAIT = 300  # seconds a drive job waits for a Docker that is still starting


def docker_starting():
    """systemd has Docker's start still under way or queued (it may be waiting for a drive)."""
    try:
        shown = run(['systemctl', 'show', 'docker.service', '--property=ActiveState,Job'], timeout=30)
    except (OSError, RuntimeError):
        return False
    found = {}
    for line in shown.splitlines():
        name, equals, value = line.partition('=')
        if equals:
            found[name] = value
    return found.get('ActiveState') == 'activating' or found.get('Job', '0') not in ('', '0')


def docker_settled(starting=None, sleep=time.sleep, clock=time.monotonic):
    """Waits, for a limited time, until Docker has started or its start has failed: a job
    asked for right after the server started stops and starts the apps through it."""
    starting = starting or docker_starting
    until = clock() + DOCKER_WAIT
    while starting() and clock() < until:
        sleep(2)


def requested(request, config, settings_files, state=None, folder=None, out=print):
    """One request, start to end. look only reads; every other job holds the operation lock."""
    job = Job(request, config, settings_files, state, folder, out)
    if job.action == 'look':
        return looked(job)
    stuck = read_state(JOURNAL, job.state)
    if job.action in ('retry', 'give_up'):
        return retried_or_given_up(job, stuck)
    if stuck and mirror_followed(job):
        job.result('failed', MIRROR_BUSY, TRY_LATER)
        return 1
    if stuck:
        job.result('failed', STUCK_WORDS, stuck_advice(job.config, stuck))
        return 1
    return under_the_lock(job)


def looked(job):
    """Look again: the page's look written."""
    job.progress('look')
    # What waits for a drive that is back is done first, so the look shows it done; the page's
    # last result then says so, instead of what an earlier change said.
    did = waiting_now(job)
    write_state(LOOK, look(job.config, state=job.state), job.state)
    (job.folder / PROGRESS).unlink(missing_ok=True)
    if did:
        job.result('done', TIDIED)
    return 0


def retried_or_given_up(job, stuck):
    """Try again or Cancel this change of the job stopped half way (`stuck`, its journal)."""
    if not stuck:
        done = waiting_now(job)
        job.result(
            'failed',
            'No change is waiting to be finished.' + (f' {TIDIED}' if done else AND_NOTHING_CHANGED),
        )
        return 1
    if job.action == 'retry':
        return retry(job)
    if stuck.get('job') in MIRROR_JOBS and mirror_followed(job):
        # Giving up would stop nothing (the rebuild goes on), and its follower, which let
        # go of the operation lock, would clear a journal that is then another job's.
        job.result('failed', MIRROR_FOLLOWED_WORDS, TRY_LATER)
        return 1
    give_up(job, stuck)
    return 1  # a job given up is a job not done: its result says "failed"


def under_the_lock(job):
    """A change run under the operation lock, once nothing else is at work."""
    from neko_common import OPERATION_BUSY, OPERATION_LOCK, hold_operation

    held = hold_operation(OPERATION_LOCK)
    if held is None:
        job.result('failed', OPERATION_BUSY + '.', TRY_LATER)
        return 1
    job.held = held  # a Btrfs rebuild lets go of it once committed (let_go_of_operation)
    with held:
        import migrate

        # An unfinished app update, upgrade or terminal move first: setup, run again by the
        # job after hours of copying, refuses while one waits.
        waits = migrate.nothing_at_work()
        busy = nightly_at_work(job.config) or (waits and f'{waits}.' + AND_NOTHING_CHANGED)
        if busy:
            job.result('failed', busy)
            return 1
        waiting_work(job.config, job.state, job.out)
        return worked(job)


TIDIED = (
    'NekoServer did the tidying up that waited for a drive to be connected again, such as moving old folders '
    'aside into an old copy. The Drives page shows the result.'
)


def waiting_now(job):
    """The work that waits for a drive that is back (waiting_work), done now for Look again, or for
    Try again with no change waiting: only under the operation lock, with no change stopped half way
    and nothing else at work (otherwise it waits for the next job or start, as before). True when
    some was done."""
    import migrate
    from neko_common import OPERATION_LOCK, hold_operation

    if not waiting(job.state) and not protection_waits(job.state):
        return False
    held = hold_operation(OPERATION_LOCK)
    if held is None:
        return False
    with held:
        if read_state(JOURNAL, job.state) or nightly_at_work(job.config) or migrate.nothing_at_work():
            return False
        before = waiting(job.state), protection_waits(job.state)
        waiting_work(job.config, job.state, job.out)
        return (waiting(job.state), protection_waits(job.state)) != before


NIGHTLY_AT_WORK = (
    'A backup, a restore or the weekly USB copy is running right now. The Backups page shows which one. Try '
    'again when it is done.'
) + AND_NOTHING_CHANGED


def nightly_at_work(config):
    """Why no job may start now, or None: a backup, a restore or an app update
    holds the backups' lock, or the USB copy (or a restore from it) holds the drive's.
    Upgrades and drive moves hold the operation lock, which the job holds already."""
    import migrate
    from modules import capacity
    from neko_common import held_lock_reason

    return held_lock_reason([(migrate.recovery_lock(config), NIGHTLY_AT_WORK), (capacity.USB_LOCK, NIGHTLY_AT_WORK)])


# Said after OPERATION_BUSY, when another job holds the operation lock.
TRY_LATER = 'Try again later.'
STUCK_WORDS = 'A change on the Drives page stopped half way, and it is not finished yet.'
STUCK_ADVICE = (
    'NekoServer finishes it at the next start. To finish it now, plug its drives back in and press Retry. '
    'Only if you have lost a drive for good, press Finish without that drive. What is done already stays done, '
    'and NekoServer then tells you what is left.'
)
STUCK_HERE_ADVICE = (
    'NekoServer tries again at the next start. To try now, press Retry. What is done already stays done, and '
    'NekoServer then tells you what is left.'
)
# After a Try again that failed with every drive there (tried_again): the way out that needs no drive away.
STUCK_TRIED_ADVICE = STUCK_HERE_ADVICE + (
    ' If it fails the same way again, press Cancel this change. NekoServer then stops trying to finish it, keeps '
    'your files where your settings say, and tells you what is left to do.'
)
# A change that needs no drive (a drive added or let go, a mirror's new drive).
STUCK_NO_DRIVE_ADVICE = STUCK_HERE_ADVICE + (
    ' To stop trying, press Cancel this change: NekoServer then tells you what is left to do.'
)


# Said before those when a system error stopped it. Never "Scan for drives": the page and the control
# service take no scan while a change waits to be finished (storage.rs start).
STUCK_DRIVE_ADVICE = (
    'A drive that suddenly cannot be written to is often read-only after a disk error. Check the drive (its cable, '
    'and its health on this page). If it was unplugged and is connected again now, restart your server, so it can '
    'use the drive again. '
)


def stuck_drive_advice(error):
    """What to do about the drive when `error` is a system error (its file could not be read or
    written), else nothing."""
    return STUCK_DRIVE_ADVICE if isinstance(error, OSError) else ''


def stuck_advice(config, saved):
    """What the page says of a change waiting to be finished, naming only the buttons the page shows
    for it: "Finish without that drive" while a drive of it is away, "Cancel this change" for one that
    needs no drive or after a Try again failed with every drive there (give_up takes both)."""
    saved = saved or {}
    places = cut_places(config, saved)
    if not places:
        return STUCK_NO_DRIVE_ADVICE
    if any(away(config, p) or left_behind(config, p) for p in places):
        return STUCK_ADVICE
    return STUCK_TRIED_ADVICE if saved.get('tried_again') else STUCK_HERE_ADVICE


def retry(job):
    """A job the start could not finish, tried again now (its drives back): the start's own
    steps, the resume then the finish, in this run, under the operation lock and with the
    apps stopped, as at the start before Docker (the resume copies the new place back,
    deletes the staging, and moves folders the apps use); a mirror's replacement drive
    leaves them running. However it ends, it leaves a result; one that leaves the change
    unfinished keeps the note it made in the journal first (tried_again), which opens Cancel this
    change (give_up) while every drive is there."""
    from neko_common import OPERATION_BUSY, OPERATION_LOCK, hold_operation

    held = hold_operation(OPERATION_LOCK)
    if held is None:
        job.result('failed', OPERATION_BUSY + '.', TRY_LATER)
        return 1
    with held:
        # Noted first: a Try again that does not finish the change, whichever way it ends,
        # opens Cancel this change while every drive is there (give_up, stuck_advice).
        stuck = read_state(JOURNAL, job.state)
        if stuck and not stuck.get('tried_again'):
            write_state(JOURNAL, {**stuck, 'tried_again': True}, job.state)
        try:
            return tried(job, held)
        except Exception as error:  # noqa: BLE001
            job.result(
                'failed',
                f'Trying again stopped, and the change is still not finished. {trouble_words(error, job.config)}',
                stuck_drive_advice(error) + STUCK_TRIED_ADVICE,
            )
            return 1


def tried(job, held):
    """retry's work under the operation lock."""
    import migrate

    busy = nightly_at_work(job.config)
    if busy:
        job.result('failed', busy, stuck_advice(job.config, read_state(JOURNAL, job.state)))
        return 1
    # What stop_writers stopped before it was refused (the timers first): started again,
    # so "Nothing was changed" is true.
    noted = []

    def note(units):
        noted[:] = units

    rebuild = (read_state(JOURNAL, job.state) or {}).get('job') in MIRROR_JOBS
    try:
        stopped = [] if rebuild else migrate.stop_writers(out=job.out, note=note, own=left_alone())
    except RuntimeError as error:
        migrate.start_again(noted, out=job.out)
        job.result(
            'failed',
            f'NekoServer must stop your apps to finish the change, and it could not. {app_names(str(error)).rstrip(".")}. '
            'It started again what it had stopped.' + AND_NOTHING_CHANGED,
            STUCK_TRIED_ADVICE,
        )
        return 1
    try:
        code = resumed(job.config, job.settings_files, job.state, job.folder, job.out, hand_off=False)
        saved = read_state(JOURNAL, job.state)
        if code or not saved or not saved.get('committed'):
            return code
        cut = Job(saved['request'], job.config, job.settings_files, job.state, job.folder, job.out)
        cut.held = held
        return finish_held(cut, saved, by=BY_TRY_AGAIN)
    finally:
        # However it ended, what this run stopped runs again: nothing a finish does after a
        # cut deletes what the apps write meanwhile (carry_over only adds).
        migrate.start_again(stopped, out=job.out)


def give_up(job, stuck):
    """A job that can not be finished (its drive lost) let go, under the operation lock:
    before its commit point it is undone as far as the drives that are there allow; after
    it the settings stay as the switch wrote them, and what it could not do is said (and
    done later when it needs a drive that is away). Every way it ends is said in the
    result; the caller's exit code is 1 for each (the job was not done)."""
    from neko_common import OPERATION_BUSY, OPERATION_LOCK, hold_operation

    held = hold_operation(OPERATION_LOCK)
    if held is None:
        job.result('failed', OPERATION_BUSY + '.', TRY_LATER)
        return
    with held:
        cut = Job(stuck['request'], job.config, job.settings_files, job.state, job.folder, job.out)
        undo = stuck.get('undo') or {}
        places = cut_places(job.config, stuck)
        let_go_of_dead_mounts(job, places)
        if places and not any(away(job.config, place) for place in places) and not stuck.get('tried_again'):
            # With every drive there, Try again finishes the change with what the apps wrote at
            # the new place: Cancel this change is for one that Try again could not finish.
            job.result(
                'failed',
                'All the drives this change needs are connected, so press Retry first.' + AND_NOTHING_CHANGED,
                STUCK_HERE_ADVICE,
            )
            return
        if cut.action in PROTECT_JOBS:
            words = protect_given_up(cut, stuck)
        elif not stuck.get('committed'):
            try:
                undo_cut_off(cut, stuck)
                words = undone_words(
                    cut,
                    name_taken_words(cut.config, stuck)
                    or 'NekoServer stopped trying to finish the change, and undid it.' + AND_AS_BEFORE,
                )
            except OSError as error:
                # Undoing it stops on a drive that can not be written to (read-only, say): the
                # settings were never changed, so the change ends here, and what is left waits.
                words = cancelled_undone_half(cut, stuck, error)
        elif cut.action in ('move', 'back'):
            words = move_given_up(cut, stuck)
        elif cut.action == 'delete_old':
            wait_for(cut.state, delete_waits(cut.config, undo))
            words = (
                'NekoServer stopped trying to finish the change. It finishes deleting the old copy later, at the next '
                'start or the next change on the Drives page, once that drive is connected and can be written to.'
            )
        elif cut.action == 'use' and undo.get('drive'):
            words = give_up_drive(cut, undo['drive'])
        elif cut.action == 'mirror_add':
            words = mirror_given_up(undo)
        else:
            cut.reapply(stuck)
            words = 'NekoServer stopped trying to finish the change. Run setup again so every app matches your settings: sudo bash install.sh'
        cut.result('failed', words)
        cut.done()


def cancelled_undone_half(job, stuck, error):
    """Cancel this change before its commit point when undoing it stops: a move's new copy is kept
    and listed; a delete's or a Move back's renamed old copy gets its name back when it can
    (name_back_waits). Returns the words."""
    undo = stuck.get('undo') or {}
    staging = own_drive_path(job.config, undo.get('staging') or '/')
    if job.action == 'move' and staging and staging.name.startswith('nekoserver-new-') and staging.is_dir():
        keep_left(job.state, job.config, job.request['kind'], job.id, staging, 'new_copy')
    elif job.action in ('back', 'delete_old'):
        wait_for(job.state, name_back_waits(job.config, stuck))
    return (
        'NekoServer stopped trying to finish the change. Your files are still where they were, and your settings '
        'were not changed. NekoServer could not tidy up everything it had begun. What is left is listed on the '
        f'Drives page, or is put right once the drive can be written to again. {trouble_words(error, job.config)}'
    )


def name_taken_words(config, saved):
    """What a delete or a Move back undone before its commit point says when its old copy could not get
    its own name back because something else has that name now, or None."""
    if saved.get('job') not in ('back', 'delete_old'):
        return None
    entry = name_back_waits(config, saved)
    gone, original = Path(entry['deleting']), Path(entry['original'])
    if gone == original or not gone.is_dir() or not os.path.lexists(original):
        return None
    stopped = (
        'The change stopped before it was finished.' + AND_NOTHING_DELETED
        if saved.get('job') == 'delete_old'
        else 'The change stopped before it was finished, and your files are still where they were.'
    )
    return stopped + (
        f' The old copy is now in {gone}: NekoServer could not give it its own name back, because something else '
        f'now has that name ({original}).'
    )


def name_back_waits(config, saved):
    """The waiting entry that gives a renamed old copy its own name back (a delete or a Move back that
    stopped before its commit point while its drive was away or could not be written to)."""
    from neko_common import place_holding

    undo, request = saved.get('undo') or {}, saved.get('request') or {}
    if saved.get('job') == 'back':
        gone = Path(undo.get('staging') or '/')
        original = gone.with_name(OLD_NAME.format(kind=request.get('kind'), id=request.get('copy')))
    else:
        gone, original = Path(undo.get('deleting') or '/'), Path(undo.get('original') or '/')
    return {
        'job': 'name_back',
        'deleting': str(gone),
        'original': str(original),
        'place': place_holding(config, gone.parent),
    }


def move_given_up(job, stuck):
    """A move (or a move back) let go after its commit point: the settings stay as the
    switch wrote them, the old place is retired once its drive is back, and the apps it
    stopped are started again. Returns the words for the result."""
    import migrate

    undo, kind = stuck.get('undo') or {}, (stuck.get('request') or {}).get('kind')
    job.reapply(stuck)
    here = undo.get('here')
    # The old folders are moved aside only once setup has pointed the apps at the new place
    # (set_up): before that the apps still use them.
    still_used = bool(here) and place_of(job.config, kind) != here and not undo.get('set_up')
    if here and place_of(job.config, kind) != here and undo.get('set_up'):
        wait_for(job.state, retire_waits(job, kind, here))
    # A finish whose last copy failed kept the apps stopped for itself: nothing else
    # starts them again once it is given up. Docker does not start while the media
    # drive it needs is away.
    failed = migrate.start_again(undo.get('stopped'), out=job.out)
    started = (
        filled(
            '{apps} did not start again, so your apps stay stopped until the drive is connected again.',
            apps=said_list(failed),
        )
        if failed
        else 'The apps it had stopped are running again.'
    )
    now = place_of(job.config, kind)
    said = filled(
        'NekoServer stopped trying to finish the change. {started} Your settings keep {kind} on {drive}.',
        started=started,
        kind=KIND_NAMES.get(kind, kind),
        drive=place_words(now),
    )
    gone = away(job.config, now)
    if gone:
        said += ' ' + filled(
            '{gone} Your apps cannot reach {kind} until that drive is connected again.',
            gone=gone,
            kind=KIND_NAMES.get(kind, kind),
        )
    if still_used:
        old = paths_listed([str(p) for p in paths(job.config, kind, here) if p.exists()], 0) or place_words(here)
        said += (
            f' But your apps still use the old folders on {place_words(here)} until setup runs again, so the newest '
            f'files may be there: {old}. NekoServer leaves those folders where they are. After setup, copy anything '
            f'saved there since the move to {place_words(now)} yourself.'
        )
    return said + ' Run setup again so every app uses that place: sudo bash install.sh'


def mirror_given_up(undo):
    """The words for a mirror's rebuild let go (its pool may never come back, and setup
    does not rebuild a mirror). Its journal is committed once the new
    drive was handed to the mirror (btrfs replace start), so giving up stops NekoServer
    following it, not the rebuild: what it leaves, how to see it, and the recovery page's
    row for a drive still missing."""
    given = 'NekoServer stopped trying to finish the change. It no longer watches the rebuild of your mirror, '
    # Each row named whole, so the docs test finds it in RECOVERY.md.
    if str(undo.get('array') or '').startswith('md-'):
        return (
            given + 'which goes on by itself. The new drive is in the array. To see how far the copy onto it is, run '
            '"cat /proc/mdstat". If the array still lacks a drive once it is done, see RECOVERY.md, '
            '"A drive of a RAID array failed".'
        )
    return (
        given + 'which goes on by itself while the pool is open. The new drive was erased and handed to it. To see '
        'how far it is, run "sudo btrfs replace status" with the pool\'s folder. If "sudo btrfs filesystem show" '
        'still says a device of the pool is missing, see RECOVERY.md, "A drive of a Btrfs pool failed".'
    )


def give_up_drive(job, drive):
    """An added drive whose setup never worked, given up: out of the settings and
    the record, its own fstab line taken out and unmounted; the disk is left as it is."""
    if any(place_of(job.config, kind) == drive for kind in KINDS):
        job.reapply(read_state(JOURNAL, job.state))
        return f'NekoServer stopped trying to finish the change. {place_words(drive)} holds your files now, so it stays in your settings.'
    (job.config.get('storage') or {}).pop(drive, None)
    job.save_settings()
    drive_let_go(extra_mount_root() / drive)
    return (
        f'NekoServer stopped trying to finish the change, and {place_words(drive)} was not added. Its disk is left '
        'as it is. To use it, add it again on the Drives page.'
    )


def stopped_state(saved):
    """A job that ended with Stop: problem after its commit point (the change is made, but
    setup or the server check after it says something is wrong); failed before it changed
    anything (no journal yet, or still copying) or when setup refused the new place and
    the move was undone (unswitch); undone when it put things back."""
    if saved.get('phase') in ('unswitch', 'lost'):
        return 'failed'
    if saved.get('committed'):
        return 'problem'
    if saved.get('phase') in (None, 'copy', 'rename'):
        return 'failed'
    return 'undone'


def worked(job):
    job.result('working', '')
    try:
        if job.action in MIRROR_JOBS:
            fields = MIRROR_JOBS[job.action](job)
            looked_again(job)
            return mirror_result(job, fields)
        message = WORK[job.action](job)
    except Stop as stop:
        saved = read_state(JOURNAL, job.state) or {}
        state = stopped_state(saved)
        job.result(state, undone_words(job, stop.said), stop.advice)
        job.done()
        return 1
    except Refused as refused:
        looked_again(job)  # refused for what the disks are now: the page shows that
        job.result('failed', refused_words(refused))
        job.done()
        return 1
    except Away as gone:
        ended_away(job, gone)
        return 1
    except NotUndone as stuck:
        ended_not_undone(job, stuck)
        return 1
    except Exception as error:  # noqa: BLE001
        ended_by_error(job, error)
        return 1
    looked_again(job)
    job.result('done', message)
    job.done()
    return 0


def refused_words(refused):
    """What a job says of a disk refused at its erase: nothing at all was changed while nothing was
    written to the disk (its promise that nothing was erased said as that), and no promise once
    something was."""
    if refused.begun:
        return refused.said
    if refused.said.promise == 'nothing_erased':
        return refused.said.but(promise='nothing_changed')
    return refused.said + AND_NOTHING_CHANGED


def ended_away(job, gone):
    """worked's end when a drive the job needs went away (`gone`): finished at the next start after
    the commit point, else undone."""
    saved = read_state(JOURNAL, job.state)
    if saved and saved.get('committed'):
        stopped_by(job, saved, str(gone))
        job.result(
            'failed',
            f'{gone} NekoServer finishes the change at the next start, without that drive if it is still not connected.',
        )
        return
    job.result('failed', undone_words(job, f'{gone} ' + away_promise(job)), gone.advice)
    job.done()


def ended_not_undone(job, stuck):
    """worked's end when the undo of a stopped job could not be finished (`stuck`)."""
    # The journal stays (with why, for the words of the undo finished later): the page
    # shows the job as waiting to be finished.
    stopped_by(job, read_state(JOURNAL, job.state), str(stuck))
    kind = job.request.get('kind')
    here = place_words(job.undo().get('here') or place_of(job.config, kind))
    job.result(
        'failed',
        filled(
            '{stuck} Everything in {kind} is still on {here}, where your settings keep it, and your apps are running '
            'again.',
            stuck=str(stuck),
            kind=KIND_NAMES[kind],
            here=here,
        ),
        stuck_advice(job.config, read_state(JOURNAL, job.state)),
    )


def ended_by_error(job, error):
    """worked's end when something else stopped the job (`error`), said on the page."""
    # Said on the page; the journal decides what the boot does.
    saved = read_state(JOURNAL, job.state)
    said = trouble_said(error, job.config)
    if saved and saved.get('committed'):
        stopped_by(job, saved, str(said))
        job.result(
            'failed', f'The change stopped after the switch. {said}', 'NekoServer finishes it at the next start.'
        )
        return
    # A disk erase that stopped part-way has wiped the disk already.
    if (saved or {}).get('phase') in ('erase', 'partition', 'format', 'add'):
        job.result('failed', f'The change stopped. The disk was already erased. To use it, erase it again. {said}')
        job.done()
        return
    if saved and job.action not in ('move', 'back'):
        # Kept, so Try again or the next start put back what it had begun (undo_cut_off).
        job.result('failed', f'The change stopped before it was finished. {said}', stuck_advice(job.config, saved))
        return
    before = FILES_AND_SETTINGS_KEPT if saved else 'It stopped before it changed anything.'
    job.result(
        'failed',
        undone_words(job, 'The change stopped. ' + before + ' ' + said),
        'Press Scan for drives to see where your files are now.' + (BACK_AGAIN if job.action == 'back' else ''),
    )
    job.done()


def away_promise(job):
    """What a move undone because a drive went away may promise: that nothing was changed, unless
    the drive it was copying to is the one away, with what it copied so far still on it."""
    undo = job.undo()
    to, staging = undo.get('to'), undo.get('staging')
    if job.action == 'move' and to and staging and away(job.config, to):
        return FILES_AND_SETTINGS_KEPT.then(
            f' What NekoServer had copied so far stays on {place_words(to)}, in {staging}. Once the drive is '
            'connected again, the Drives page lists it under Set-aside files.'
        )
    return NOTHING_CHANGED


def mirror_result(job, fields, power_cut=False):
    """The journal is mirror_add's to clear: a start that finds the pool not open keeps it
    for the next start, which finishes the copy and mirrors what was written meanwhile."""
    if another_at_work(job):
        # Its result and progress are the page's now: the rebuild's end is not written over them.
        job.out(f'The mirror job ended ({fields["state"]}): {fields["message"]}')
    else:
        message = fields['message']
        if fields.get('promise'):  # mirror_add.py's words, with the code of what they promise
            message = JobWords(message + ' ', fields['promise'], '.')
        job.result(fields['state'], message, fields.get('advice'), fields.get('power_cut', power_cut))
        (job.folder / PROGRESS).unlink(missing_ok=True)
    if getattr(job, 'following', None) is not None:
        job.following.close()
    return 0 if fields['state'] in ('done', 'resumed') else 1


# How long the start waits for a drive of a cut-off job (setup's x-systemd.device-timeout).
DRIVE_WAIT_SECONDS = 90


def resume(config, settings_files, state=None, folder=None, out=print, hand_off=True):
    """At the start of the computer, before Docker: a job a power cut stopped is undone
    (before its commit point) or finished (after it). A finish that needs Docker (setup run
    again) is handed to a unit that runs after it. However it ends, the page has a result: one
    that stopped keeps the journal for Try again and the next start."""
    try:
        return resumed(config, settings_files, state, folder, out, hand_off)
    except Exception as error:  # noqa: BLE001
        saved = read_state(JOURNAL, state)
        if not saved:
            raise
        job = Job(saved['request'], config, settings_files, state, folder, out)
        job.result(
            'failed',
            f'Finishing the change at the start stopped, and it is not finished yet. {trouble_words(error, config)}',
            stuck_drive_advice(error) + stuck_advice(config, saved),
        )
        return 1


def resumed(config, settings_files, state=None, folder=None, out=print, hand_off=True):
    """resume's work."""
    waiting_work(config, state, out)
    saved = read_state(JOURNAL, state)
    if not saved:
        return 0
    job = Job(saved['request'], config, settings_files, state, folder, out)
    job.started = saved.get('started_at', job.started)
    if saved.get('committed') and incomplete(saved):
        journal_incomplete(job, saved)
        return 0
    gone = still_away(config, saved)
    if gone:
        saved = without_drive(job, saved, gone)
        if saved is None:
            return 1 if read_state(JOURNAL, job.state) else 0
    if job.action == 'mirror_add' and not saved.get('committed'):
        import mirror_add

        return mirror_result(job, mirror_add.resume(saved, mirror_context(job)), power_cut=True)
    if job.action in PROTECT_JOBS and not saved.get('committed'):
        ended = protect_resumed(job, saved)
        if ended:
            return mirror_result(job, ended, power_cut=True)
        saved = read_state(JOURNAL, job.state)
    if not saved.get('committed') and not undo_cut_off(job, saved):
        undone_at_start(job, saved)
        return 0
    saved = committed_before_docker(job, saved)
    committed_finished(job, saved, settings_files, hand_off)
    return 0


# Said from the start's hand-over until the finish after Docker ends, when its result replaces it.
FINISHING = (
    'A change to your drives stopped half way, and NekoServer is finishing or undoing it now. You do not need to do '
    'anything. If it has stopped any apps for this, it starts them again at the end. This page then says how it '
    'went.'
)


def committed_finished(job, saved, settings_files, hand_off):
    """A committed job finished once what must come before Docker is done: one that copies or
    mounts handed to the finish after Docker (`hand_off`), the others finished here."""
    if job.action in ('move', 'back', 'use', 'release', *MIRROR_JOBS):
        if hand_off:
            job.result('working', FINISHING)
            hand_to_finish(settings_files)
        return
    finish_cut_off(job, saved, by=AT_START if hand_off else BY_TRY_AGAIN)


def still_away(config, saved):
    """The drives a cut-off job (its journal `saved`) needs that are away at the start."""
    places, deadline = cut_places(config, saved), time.monotonic() + DRIVE_WAIT_SECONDS
    # A drive mounted with nofail may come up after this unit starts (a USB disk spinning
    # up): it is given setup's device timeout before it counts as away.
    while (gone := [p for p in places if away(config, p)]) and time.monotonic() < deadline:
        time.sleep(5)
    return gone


def undone_at_start(job, saved):
    """The result of a job cut off before its commit point, undone at the start (or by Try again)."""
    cut = not saved.get('stopped')
    words = UNDONE_WORDS.get(job.action, UNDONE_WORDS['move'])
    if not cut:
        words = 'NekoServer has now finished undoing the change.' + AND_AS_BEFORE
    taken = name_taken_words(job.config, saved)
    job.result('undone', undone_words(job, taken or words), power_cut=cut, power_cut_said=cut and not taken)
    job.done()


def committed_before_docker(job, saved):
    """A committed job's part that must be done before an app starts: a lost switch undone,
    the settings as the journal has them, an undo's files copied back."""
    if job.action in ('move', 'back') and (saved.get('phase') == 'lost' or switch_lost(job, saved)):
        # Before Docker, so no app starts on the new place that lost its files.
        undo_lost_switch(job, job.request['kind'], saved['undo']['here'])
        saved = read_state(JOURNAL, job.state) or saved
    job.reapply(read_state(JOURNAL, job.state) or saved)
    if saved.get('phase') == 'unswitch' and job.action in ('move', 'back') and not saved['undo'].get('files_back'):
        unswitch_files(job, job.request['kind'], saved['undo']['here'])
    return saved


def hand_to_finish(settings_files):
    """The finish that needs Docker (setup run again), in a unit that runs after it."""
    run(
        [
            'systemd-run',
            '--no-block',
            f'--unit={FINISH_UNIT}',
            '--property=After=docker.service',
            '--property=TimeoutStartSec=infinity',
            sys_executable(),
            '-Es',
            str(Path(__file__).resolve()),
            'finish',
            *[f'--config={p}' for p in settings_files],
        ]
    )


# How a job's words say it was cut off (power_cut_said): the server stopped or the job was ended, cause
# not known, so never "the power went off".
CUT_OFF = 'The change stopped half way, perhaps because your server restarted.'
UNDONE_WORDS = {
    'move': CUT_OFF + AND_AS_BEFORE,
    'use': (
        CUT_OFF + ' The disk was being erased, so it was not added. What was on it is gone. To use it, erase it '
        'again on the Drives page.'
    ),
}


def added_after_all(job, saved):
    """An erase cut off after the filesystem was made with the ids the journal holds: the
    drive is added after all (the commit point written now). Never erased again."""
    erased = saved.get('undo', {}).get('erased') or {}
    if erased.get('phase') != 'format' or not uuid_there(erased.get('uuid')):
        return False
    add_settings(job, saved['undo']['drive'], erased['uuid'], 'ext4')
    return True


def uuid_there(uuid):
    if not uuid:
        return False
    import subprocess

    subprocess.run(['udevadm', 'settle'], capture_output=True, timeout=60, check=False)
    found = subprocess.run(['blkid', '-U', uuid], capture_output=True, text=True, timeout=60, check=False)
    return found.returncode == 0 and bool(found.stdout.strip())


def sys_executable():
    import sys

    return sys.executable


def cut_places(config, saved):
    """The drives a cut-off job still needs: a move's or a "back"'s two (one, leaving a
    lost drive), the drive an old copy is deleted on."""
    from neko_common import place_holding

    undo = saved.get('undo') or {}
    if saved.get('job') == 'delete_old':
        return [p for p in (place_holding(config, Path(undo.get('deleting') or '/').parent),) if p]
    if saved.get('job') not in ('move', 'back'):
        return []
    if undo.get('here_away'):
        return [undo['to']] if undo.get('to') else []
    return [p for p in (undo.get('here'), undo.get('to')) if p]


def without_drive(job, saved, gone):
    """At the start, a cut-off job whose drive is away, done as far as the drives
    that are there allow, never waiting on the one that is not: undone before its commit
    point; after it finished on the drive that is there (forward when the drive it left is
    away, back when the one it went to is); a delete kept for the drive. The journal for
    the resume to go on with, or None when the job ended here (or must wait for both)."""
    undo, words = saved.get('undo') or {}, ' '.join(away(job.config, p) for p in gone)
    here, to = undo.get('here'), undo.get('to')
    if not saved.get('committed'):
        undone_without_drive(job, saved, gone, words)
        return None
    if job.action == 'delete_old':
        wait_for(job.state, delete_waits(job.config, undo))
        job.result(
            'failed',
            f'{words} NekoServer deletes the old copy once that drive is connected again.',
            'Plug the drive back in.',
            power_cut=True,
        )
        job.done()
        return None
    if len(gone) > 1 or job.action not in ('move', 'back'):
        job.result(
            'failed',
            f'NekoServer finishes the change once its drives are connected again. {words}',
            STUCK_ADVICE,
            power_cut=True,
        )
        return None
    if gone == [here]:
        if saved.get('phase') in ('unswitch', 'lost'):
            forward_again(job, saved)
        job.journal(read_state(JOURNAL, job.state)['phase'], True, here_away=True)
        return read_state(JOURNAL, job.state)
    # The drive it went to is away: back to the one it left, which has everything.
    undo_lost_switch(job, job.request['kind'], here)
    job.journal('lost', True, away=to)
    return read_state(JOURNAL, job.state)


def undone_without_drive(job, saved, gone, words):
    """without_drive's job cut off before its commit point, undone as far as the drives that are
    there allow; `words` say which are away."""
    undo = saved.get('undo') or {}
    undo_cut_off(job, saved)
    kept = undo.get('staging') if job.action == 'move' and undo.get('to') in gone else None
    also, put = copied_so_far(job, undo, kept)
    later = old_copy_named_later(job, saved, gone)
    also += NAMED_LATER if later else ''
    promise = 'files_and_settings_kept' if put or kept or later else 'nothing_changed'
    said = JobWords(f'{CUT_OFF} {words} ', promise, '.', also)
    words = undone_words(job, said)
    job.result('undone', words, power_cut=True, power_cut_said=True)
    job.done()


def copied_so_far(job, undo, kept):
    """(What an undone move says of its copy left on the drive that is away, `kept`; the kind's
    folders there the switch may have moved part of it into already)."""
    to = undo.get('to')
    also = f' What was copied so far stays in {kept}' if kept else ''
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    put = []
    if kept and undo.get('placed') and record.get('id') == job.id:
        # The switch may have moved part of the copy into the kind's folders there already.
        put = [str(f) for f, names in zip(paths(job.config, job.request['kind'], to), record['placed']) if names]
        also += f', and part of it may already be in {paths_listed(put, len(put))}' if put else ''
    also += '. Once the drive is connected again, look there and delete what NekoServer copied.' if kept else ''
    return also, put


NAMED_LATER = ' When that drive is connected again, NekoServer gives the old copy its own name back.'


def old_copy_named_later(job, saved, gone):
    """Whether an undone Move back's or delete's old copy is under a temporary name on a drive that
    is away: then it is given its own name back when that drive is connected again (name_back_waits,
    written here), and NAMED_LATER says so."""
    undo = saved.get('undo') or {}
    if job.action in ('back', 'delete_old') and (undo.get('staging') or undo.get('deleting')):
        entry = name_back_waits(job.config, saved)
        if entry['place'] in gone and Path(entry['deleting']).name != Path(entry['original']).name:
            wait_for(job.state, entry)
            return True
    return False


def forward_again(job, saved):
    """An undo (unswitch) that has to go to a drive that is lost now turned round: the new
    folders it had moved out of the way go back to their places, and the switch is kept."""
    kind, undo = job.request['kind'], saved['undo']
    to, staging = undo['to'], Path(undo.get('staging', ''))
    kept = staging.with_name(OLD_NAME.format(kind=kind, id=job.request.get('copy', '')))
    if job.action == 'back' and not staging.is_dir() and kept.is_dir():
        os.rename(kept, staging)
    for copy_, target, skip in zip(paths(job.config, kind, to, staging), paths(job.config, kind, to), kind_skips(kind)):
        free = not own_entries(target, skip) if skip else not target.exists()
        if copy_.exists() and free:
            target.parent.mkdir(parents=True, exist_ok=True)
            move_folder(copy_, target, skip)
    forward = [['locations', kind, None if kind == 'backups' and to == 'media' else to]]
    job.journal('start', True, change=forward, files_back=False, copied_back=False, taken_back=False)
    job.reapply(read_state(JOURNAL, job.state))


def undo_cut_off(job, saved):
    if job.action in ('move', 'back'):
        undo_move(job)
    elif job.action == 'use':
        return added_after_all(job, saved)
    elif job.action == 'delete_old':
        undo = saved.get('undo') or {}
        set_aside_put_back(job.config, undo) if undo.get('moving') else old_copy_named_again(job.config, undo)
    return False


def set_aside_put_back(config, undo):
    """A delete of set-aside files stopped before its commit point: what it had moved into its
    "being deleted" folder (made by it: the delete checked the name was free) moved back where it
    was, and that folder taken away once empty."""
    gone = own_drive_path(config, undo.get('deleting') or '/')
    if gone is None or not gone.name.startswith('nekoserver-deleting-') or not gone.is_dir():
        return
    for path in undo.get('moving') or []:
        back = own_drive_path(config, path)
        if back and os.path.lexists(gone / back.name) and not os.path.lexists(back):
            os.rename(gone / back.name, back)
    if not any(gone.iterdir()):
        gone.rmdir()


def old_copy_named_again(config, undo):
    """An old copy's delete stopped before its commit point: the old copy, renamed to its "being
    deleted" name already, given its own name back (its delete checked that name was free)."""
    gone = own_drive_path(config, undo.get('deleting') or '/')
    original = own_drive_path(config, undo.get('original') or '/')
    if (
        gone
        and original
        and gone.name.startswith(('nekoserver-deleting-', 'nekoserver-new-'))
        and OLD_COPY.fullmatch(original.name)
        and gone.parent == original.parent
        and gone.is_dir()
        and not os.path.lexists(original)
    ):
        os.rename(gone, original)


def named_back(config, undo):
    """A delete that must not go on (another drive is connected inside what it deletes) put back:
    set-aside files where they were, an old copy under its own name."""
    if undo.get('moving'):
        set_aside_put_back(config, undo)
        return
    gone = Path(undo.get('deleting') or '/')
    original = undo.get('original') or gone.with_name(gone.name.replace('nekoserver-deleting-', 'nekoserver-old-', 1))
    old_copy_named_again(config, {'deleting': str(gone), 'original': str(original)})


def restore_back_copy(job, saved):
    """A "back" undone: the old copy it was copying into keeps its old name again."""
    staging = Path(saved['undo'].get('staging', ''))
    original = staging.with_name(OLD_NAME.format(kind=job.request['kind'], id=job.request['copy']))
    # Never over something that has that name now (name_taken_words then says where it is).
    if staging.is_dir() and not away(job.config, saved['undo'].get('to')) and not os.path.lexists(original):
        os.rename(staging, original)


def stopped_by(job, saved, reason):
    """The reason a job stopped after its commit point, kept in its journal so finishing it
    says that, never a power cut."""
    write_state(JOURNAL, {**saved, 'stopped': reason[:400]}, job.state)


def finished_words(saved, by=AT_START):
    """(words, power_cut) for a job finished at the start (`by` 'the start') or by "Try again"."""
    if saved.get('stopped'):
        return f'The change had stopped ({saved["stopped"]}). It is finished now.', False
    finished = (
        'NekoServer finished it when your server started again.'
        if by == AT_START
        else 'NekoServer finished it when you pressed Retry.'
    )
    return f'{CUT_OFF} {finished}', True


def finish_cut_off(job, saved, by=AT_START):
    """After the commit point: the rest of the job, which never changes its outcome; finished at the
    start (`by` 'the start') or by Try again."""
    if job.action == 'delete_old' and not deleted_after_commit(job, saved):
        return
    words, power_cut = finished_words(saved, by)
    job.result('resumed', words, power_cut=power_cut, power_cut_said=power_cut)
    job.done()


def deleted_after_commit(job, saved):
    """A delete cut off after its commit point, finished: False when it must not go on (another
    drive is connected inside what it deletes), its result then said here."""
    import shutil

    gone = Path(saved['undo'].get('deleting', ''))
    moving = saved['undo'].get('moving')
    if moving and gone.name.startswith('nekoserver-deleting-'):
        moved_into(gone, [Path(p) for p in moving])  # a kept entry, checked before the commit point
    inside = drive_inside(gone) if gone.name.startswith('nekoserver-deleting-') and gone.exists() else None
    if inside:
        # Never deleted across it, and never a change that fails the same way at every start.
        named_back(job.config, saved['undo'])
        not_deleted_across(job, gone, inside, 'set_aside' if moving else 'old_copy')
        return False
    if gone.name.startswith('nekoserver-deleting-') and gone.exists():
        shutil.rmtree(gone)
    original = gone.with_name(gone.name.replace('nekoserver-deleting-', 'nekoserver-old-', 1))
    # A delete of rc.13 or earlier was committed before its rename: the old copy may still be
    # under its own name. One renamed before its commit point (renamed) is never looked for.
    renamed = saved['undo'].get('renamed')
    if not moving and not renamed and original.name.startswith('nekoserver-old-') and original.exists():
        shutil.rmtree(original)
    return True


NOT_DELETED_ACROSS = {
    'old_copy': 'NekoServer did not finish deleting the old copy. {inside} {where}',
    'set_aside': 'NekoServer did not finish deleting these set-aside files. {inside} {where}',
}


def not_deleted_across(job, gone, inside, what):
    """The result of a delete (`what`: 'old_copy' or 'set_aside') that stopped at another drive
    connected inside it (`inside`)."""
    where = (
        filled('It stays in {path}.', path=shown_path(gone))
        if gone.exists()
        else 'It is back where it was, so the Drives page shows it again.'
    )
    job.result(
        'failed',
        filled(NOT_DELETED_ACROSS[what], inside=drive_inside_words(inside), where=where),
        'Then look at that folder on the server.' if gone.exists() else 'Then delete it again on the Drives page.',
    )
    job.done()


def finish_cut_move(job, saved):
    """A move or a "back" cut off after its switch: finished (what was written at the old
    place after the last copy added at the new place, never deleting there: carry_over; then
    setup, the old folders retired, the apps started), or, cut off while it was being undone
    (unswitch), undone."""
    import migrate

    kind, here = job.request.get('kind'), saved['undo']['here']
    if saved.get('phase') == 'lost' or switch_lost(job, saved):
        finish_lost(job, kind, here)
    if saved['undo'].get('here_away') and saved.get('phase') == 'unswitch':
        forward_again(job, saved)
        saved = read_state(JOURNAL, job.state)
    if saved.get('phase') == 'unswitch':
        unswitch(job, kind, here, saved['undo'].get('stopped'), saved['undo'].get('why', ''))
    if job.undo().get('set_up'):
        # Setup ran for the new place already and the apps were started on it: only the old
        # folders are left to retire, which needs no app stopped.
        finish_move(job, kind, here, [])
        return
    # What an earlier attempt stopped and did not start (a power cut) is started with the rest.
    earlier = job.undo().get('stopped') or []

    def note(units):
        job.journal('start', True, stopped=list(dict.fromkeys([*earlier, *units])))

    try:
        stopped = list(dict.fromkeys([*earlier, *migrate.stop_writers(out=job.out, note=note, own=left_alone())]))
    except RuntimeError as error:
        # What was stopped before the refusal is in the journal (note): finish_held starts it
        # again, and the finish is tried again at the next start or with Try again.
        said = app_names(str(error)).rstrip('.')
        raise RuntimeError(f'Your apps could not be stopped for it. {said[:1].upper()}{said[1:]}.') from error
    # Once the old folders started to be retired there is nothing left to carry over. Carrying
    # over never deletes, and what it can not add stays at the old place (in the old copy), so
    # the finish goes on whatever it says.
    if not away(job.config, here) and not job.undo().get('retiring'):
        # Said each time: a pass after a later cut that adds everything takes back what an
        # earlier one could not add.
        failed = carry_over(job, kind, here, saved['undo']['to'])
        job.journal('start', True, carry_failed=str(failed) if failed else None)
    finish_move(job, kind, here, stopped)


def carry_over(job, kind, here, to):
    """A move finished after a cut past its commit point: what was written at the old place
    after its last copy (by an app started at the start of the computer before setup had run
    for the new place, say) added at the new place. The new place is the truth from the
    commit point on (the apps may have written there since), so nothing there is deleted, a
    newer file there is left as it is, and a file it replaces goes into a kept folder of this
    pass. What the old place still has exactly as it was copied (the switch's record,
    copied_from) is at the new place already and is not copied again, so a file deleted at the
    new place since never comes back. Returns why it could not all be added (a full drive, a
    file rsync could not copy), or None: nothing of it is lost then, it stays at the old place
    and goes into the old copy with the rest."""
    record = read_state(OWNED.format(id=job.id), job.state) or {}
    known = (record.get('copied_from') if record.get('id') == job.id else None) or []
    plan = []
    folders = zip(paths(job.config, kind, here), paths(job.config, kind, to), kind_folders(kind), kind_skips(kind))
    for n, (old, new, rel, skip) in enumerate(folders):
        if not old.is_dir() or os.path.ismount(old) or not new.is_dir():
            continue
        same = unchanged(old, skip, known[n] if n < len(known) else None)
        later = sorted(e.name for e in own_entries(old, skip) if e.name not in same)
        if later:
            plan.append((old, new, rel, later))
    if not plan:
        return None
    named = [str(old / name) for old, _, _, later in plan for name in later]
    job.journal('start', True, carried=named[:SHOWN], carried_count=len(named))
    needed = du([Path(path) for path in named])
    doing = 'copying what was saved at the old place after the last copy'
    problem = room_problem(job.config, to, needed, doing)
    if problem:
        return problem
    plan = [(old, new, rel, (), later) for old, new, rel, later in plan]
    return add_without_deleting(job, kind, to, 'finish', plan, newest=True, doing=doing, needed=needed)


def add_without_deleting(job, kind, place, step, plan, newest=False, doing='the copy', needed=0):
    """Each (source, target, rel, skip, names) of `plan` copied into its target on `place`, which may
    hold files that are in no other place: nothing there is deleted, only the entries `names` are
    copied (all but `skip` when None), a newer file there is left (`newest`), and each file the copy
    replaces goes into a kept folder of this pass (kept_pass). Returns why it could not all be
    copied (a full drive said as one), or None. Nothing is lost when it stops: what was not
    copied is still where it was copied from."""
    import migrate

    kept = kept_pass(job.state, job.config, kind, place, job.id, step)
    try:
        for source, target, rel, skip, names in plan:
            target.mkdir(parents=True, exist_ok=True)
            (kept / rel).mkdir(parents=True)
            extra = copy_skip(skip) if names is None else {'only': names}
            # rsync's quick check (size and time): nothing it skips is ever deleted, as nothing here
            # deletes, and a change takes no whole-library read (Delete checks contents instead).
            migrate.copy(source, target, out=job.out, keep_in=kept / rel, newest=newest, **extra)
    except migrate.CopyStopped as stopped:
        return full_words(job.config, place, needed, doing) if stopped.full else trouble_said(stopped, job.config)
    except Exception as error:  # noqa: BLE001
        # Whatever stops a copy that only adds, nothing is lost: the job goes on and says it.
        return trouble_said(error, job.config)
    finally:
        kept_done(job.state, kept)
    return None


def unchanged(folder, skip, known):
    """The names in `folder` whose print is still the one `known` ({name: print}) has: what
    is there exactly as a job recorded it."""
    same = []
    for entry in own_entries(folder, skip):
        with contextlib.suppress(OSError):
            if (known or {}).get(entry.name) == entry_print(entry):
                same.append(entry.name)
    return same


def carried_words(job):
    """What a finish after a cut copied from the old place (carry_over), or ''."""
    undo = job.undo()
    if not undo.get('carried'):
        return ''
    named = paths_listed(undo['carried'], undo.get('carried_count'))
    kind, here = job.request.get('kind'), undo.get('here')
    old = root_of(job.config, here) / OLD_NAME.format(kind=kind, id=job.id)
    where = f'in the old copy, {old}' if old.is_dir() else 'where it was'
    if undo.get('carry_failed'):
        return (
            f' Some files were saved at the old place after the last copy, and NekoServer could not copy them all '
            f'to the new place: {named}. Nothing of them is lost. They stay on {place_words(here)}, {where}. Look '
            f'there for what you need. {undo["carry_failed"]}'
        )
    said = (
        f' Some files were saved at the old place after the last copy: {named}. NekoServer copied them to the new '
        'place without deleting anything there. Where the new place had a newer version of a file, it kept that '
        f'one. The old place\'s version of each file stays on {place_words(here)}, {where}.'
    )
    kept = [e['path'] for e in kept_entries(job.state) if e.get('job') == job.id and e.get('step') == 'finish']
    if kept:
        said += (
            f' Where a file at the new place was replaced, its earlier version is set aside in '
            f'{paths_listed(kept, len(kept))}. The Drives page lists it under Set-aside files.'
        )
    return said


# How often the finish after Docker tries for the operation lock, 10 s apart (a job a
# timer started as the PC came up may hold it for a few minutes).
FINISH_LOCK_TRIES = 60


def finish(config, settings_files, state=None, folder=None, out=print, sleep=time.sleep):
    """After Docker, at the start: a cut-off move, added drive or drive given up finished
    (setup run again, then the old folders retired and the apps started), under the
    operation lock as the job itself was, so the control service's app buttons wait for it
    too (control.rs)."""
    saved = read_state(JOURNAL, state)
    if not saved or not saved.get('committed'):
        return 0
    job = Job(saved['request'], config, settings_files, state, folder, out)
    return guarded(job, finish_waited, job, saved, sleep)


def finish_waited(job, saved, sleep):
    """finish's work: the operation lock waited for, then the finish."""
    from neko_common import OPERATION_BUSY, OPERATION_LOCK, hold_operation

    for _ in range(FINISH_LOCK_TRIES):
        held = hold_operation(OPERATION_LOCK)
        if held is not None:
            job.held = held
            with held:
                return finish_held(job, saved)
        sleep(10)
    job.result('failed', OPERATION_BUSY + '.', 'NekoServer tries again at the next start.')
    return 1


def finish_held(job, saved, by=AT_START):
    """A committed job finished, at the start of the computer (`by` 'the start') or by Try again."""
    if incomplete(saved):
        return journal_incomplete(job, saved)
    job.reapply(saved)
    try:
        if job.action in MIRROR_JOBS:
            return finish_mirror(job, saved)
        name = (saved.get('undo') or {}).get('drive')
        finish_by_action(job, saved, name)
    except Stop as stop:
        state = stopped_state(read_state(JOURNAL, job.state) or saved)
        looked_again(job)
        words = undone_words(job, stop.said) + carried_words(job)
        job.result(state, words, stop.advice, power_cut=not saved.get('stopped'), power_cut_said=stop.power_cut_said)
        job.done()
        return 1
    except Exception as error:  # noqa: BLE001
        return finish_stopped(job, saved, error, by)
    words, power_cut = finished_words(saved, by)
    words += carried_words(job)
    if job.action == 'use' and name and not os.path.ismount(extra_mount_root() / name):
        words = f'{words} {NOT_CONNECTED.format(drive=place_words(name))}'
    looked_again(job)
    job.result('resumed', words, power_cut=power_cut, power_cut_said=power_cut)
    job.done()
    return 0


def finish_by_action(job, saved, name):
    """finish_held's work for each kind of job (`name`: the drive a release or a use names)."""
    if job.action == 'release':
        drop_waiting(job.state, name)
        drive_let_go(extra_mount_root() / name)
        told_every_service(job, f'{place_words(name)} is no longer used.')
    elif job.action == 'use':
        drive_setup(job, name)
    else:
        finish_cut_move(job, saved)


def finish_stopped(job, saved, error, by):
    """finish_held's end when something stopped the finish (`error`): the journal stays for the next
    try, and the apps it stopped never wait for it. Returns 1."""
    import migrate

    left = read_state(JOURNAL, job.state) or saved
    stopped = (left.get('undo') or {}).get('stopped') or []
    doing = 'Finishing the change at the start' if by == AT_START else 'Finishing the change'
    said = [f'{doing} stopped.']
    if stopped:
        failed = migrate.start_again(stopped, job.out) or []
        job.journal(left.get('phase'), True, stopped=failed)
        said.append(
            filled('{apps} did not start again.', apps=said_list(failed))
            if failed
            else 'The apps it had stopped are running again.'
        )
    where = (left.get('request') or {}).get('kind')
    if where in KIND_NAMES:
        here = place_words(place_of(job.config, where))
        said.append(
            filled('Everything in {kind} is on {here}, where your settings keep it.', kind=KIND_NAMES[where], here=here)
        )
    said.append(trouble_words(error, job.config))
    job.result('failed', ' '.join(said), stuck_advice(job.config, left))
    return 1


def incomplete(saved):
    """Whether a move's or a move back's journal lacks what finishing or undoing it needs (its
    places and its kind): one written from an empty record, say."""
    undo, request = saved.get('undo') or {}, saved.get('request') or {}
    return saved.get('job') in ('move', 'back') and not (
        undo.get('here') and undo.get('to') and request.get('kind') in KINDS
    )


def journal_incomplete(job, saved):
    """A job whose journal can not be finished from: nothing is moved or deleted to finish it, the
    apps it stopped are started, the journal goes (it would stop every start the same way), and
    the result says where the settings put the files. Returns 1: the job was not finished."""
    import migrate

    failed = migrate.start_again((saved.get('undo') or {}).get('stopped'), job.out)
    kind = (saved.get('request') or {}).get('kind')
    words = (
        "A change on the Drives page stopped half way, and NekoServer's note of it is incomplete. So NekoServer could "
        'not finish it, and it did not move or delete anything more for it.'
    )
    if kind in KIND_NAMES:
        words += ' ' + filled(
            'Everything in {kind} is on {here}, where your settings keep it.',
            kind=KIND_NAMES[kind],
            here=place_words(place_of(job.config, kind)),
        )
    words += (
        ' ' + filled('{apps} did not start again.', apps=said_list(failed))
        if failed
        else ' The apps it had stopped are running again.'
    )
    job.result(
        'problem',
        words,
        'Check on the Drives page where your files are. Then run setup again, so every app uses the place your '
        'settings name: sudo bash install.sh. An old copy or a nekoserver-new- folder the change left stays until '
        'you delete it.',
        power_cut=not saved.get('stopped'),
    )
    job.done()
    return 1


def finish_mirror(job, saved):
    """A mirror's new drive whose filling a power cut stopped: Btrfs or md goes on with it by
    itself; it is waited for here (after the start, never holding it up) and what is left done."""
    from neko_common import ensure_directory, hold_operation

    ensure_directory(job.folder, 0o700)
    job.following = hold_operation(job.folder / MIRROR_LOCK)
    if job.following is None:
        job.out('Another run follows the copy onto the new drive already; this one leaves it to that run.')
        return 1
    fields = (protect_finished if job.action in PROTECT_JOBS else mirror_add_finished)(job, saved)
    state = 'resumed' if fields['state'] == 'done' else fields['state']
    looked_again(job)
    return mirror_result(job, {**fields, 'state': state}, power_cut=True)


def main(argv=None):
    import argparse

    from neko_common import read_settings, take_places

    parser = argparse.ArgumentParser(description='The Drives page\'s root jobs (storage from the dashboard).')
    parser.add_argument('action', choices=('run', 'resume', 'finish'))
    parser.add_argument('--config', action='append', required=True)
    parser.add_argument('--request', default=str(REQUEST))
    given = parser.parse_args(argv)
    config = read_settings(given.config[0])
    take_places(config, given.config)
    if given.action == 'run':
        path = request_path(given.request)
        request = read_request(path)
        try:
            if request['job'] != 'look':
                docker_settled()
            return run_request(request, config, given.config)
        finally:
            request_done(path, request)
            from neko_common import fresh_readings

            fresh_readings()
    return (resume if given.action == 'resume' else finish)(config, given.config)


if __name__ == '__main__':
    raise SystemExit(main())
