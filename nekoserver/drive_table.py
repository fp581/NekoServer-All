"""Everything connected to this server, as setup shows it before it asks for a drive.

One table serves every drive question. The terminal prints it and the setup window
draws it; each role (the app SSD, the media HDD, the USB backup drive) is chosen by a
row's number (nothing is typed back: choosing changes nothing on a drive). A row says what the drive is in
plain words, and every later message names the drive the same way, with the number it
had: never by its Linux name alone, since sdb can be sdc at the next start. NekoServer
itself remembers a drive by its UUID, which the table shows and nobody has to type.

Nothing here changes a drive. It reads the list lsblk gave (modules/storage.inventory_now)
and looks at how full a drive is. A drive proven empty is a row like any other, with the
filesystem setup would make on it (new_drives.looked_at).
"""

import contextlib
import os
import re
import shutil
import subprocess

import setup_progress
from neko_common import extra_drives, printable, typed
import translatable
from translatable import filled, technical

# The roles a drive can have, by what setup calls them; what goes on each is holds(), for
# the apps this server has and where its files are placed.
ROLES = {
    'data_ssd': ('the apps drive',),
    'media_hdd': ('the media drive',),
    'usb': ('the USB backup drive',),
}
NAMES_CHANGE = (
    'The short names in the details (sdb1, nvme0n1p2) are Linux\'s own and can change at the next start. '
    'You never have to type them: NekoServer remembers each drive by its ID.'
)
# What setup does to a drive, and never does: the one sentence every page and guide says.
ONLY_NEW_DRIVES = (
    'Setup never formats a drive that has anything on it. It prepares a new, empty drive only when you choose it.'
)
LIST_CHANGES_NOTHING = 'Showing this list changes nothing. ' + ONLY_NEW_DRIVES


# Where each app keeps your files, as chosen on the storage page before the approval
# (modules/storage.choose_ahead), for the storage step of the same run: {'photos': 'ssd' |
# 'media' | a row of this list}. Kept here because the installer loads its steps as
# modules of their own, and this one is shared by all of them.
PLACES_AHEAD = {}
# ... and the drive a group's apps are installed on, when not the apps' own: {'photos': a row of this list}.
INSTALL_AHEAD = {}
# ... and that the backups page was asked then ({'asked': True}): not asked again in the run.
TIMES_AHEAD = {}
# ... and the app SSD and the media HDD chosen there in this run: {'data_ssd': its UUID, ...}.
ROLES_AHEAD = {}
# ... and the same as soon as they are chosen, before the approval, for the review.
ROLES_ASKED = {}
# The new, empty drives chosen there, for setup to prepare (new_drives.confirmed): as the review
# shows them before the approval...
PREPARE_ASKED = []
# ... and, once approved, for the storage step of the same run (new_drives.approved). Never in the
# settings file: a run with nobody there prepares nothing.
PREPARE_AHEAD = []
# The UUIDs of drives the storage page chose for files or installs while it asks the
# offline drive (not in the settings until the approval).
TAKEN_AHEAD = []
# The drives chosen on the storage page before Back was pressed on the review page:
# {'data_ssd': a filesystem's UUID, 'media_hdd': ..., 'usb': ...}. The page asked again
# starts from them, where they can still have the role (recommended).
BEFORE_BACK = {}
LOOK_AGAIN = 'r'  # typed instead of a drive's number, where the page offers it
LOOK_AGAIN_SAID = (
    'Tip: if a drive is missing from the list below, or you format or plug one in now, type r instead of a '
    'number (in the setup window: Scan for drives) and setup scans for drives again.'
)
# The drives of a group's own given up as lost on the storage page, for the
# finishing page: {name: {'what': the groups in words, 'apps': [...]}}.
STARTED_EMPTY = {}
# The drive-space warnings the person chose to go on with on the storage page, for the
# drive space step of the same run: {'drives': the drives chosen, 'warned': the drives
# warned about}. Kept here, not in the step's own file: the installer loads each step as a
# module of its own (installer.load_modules), so what the wizard wrote into its copy of the
# step the step would never see, and it would ask the same question again a minute after
# the approval.
SPACE_ACCEPTED = {}


def role(key):
    """'the apps drive', 'the media drive' or 'the offline backup drive'."""
    return ROLES[key][0]


def holds(config, key):
    """What goes on the drive of this role, on this server (neko_common.drive_holds)."""
    from neko_common import drive_holds

    return drive_holds(config, key)


def asked_for(config, key):
    """The role as every drive question names it: what goes on the drive, then its name."""
    return f'the drive for {holds(config, key)} ({role(key)})'


# ----- what each row is


# Each kind of disk (a row's `kind`, which the recommendations go by) and the words that show it
# (its `type`). A folder a NAS shares is a row of kind "network" with words of its own.
KIND_WORDS = {
    'iscsi': 'network disk (iSCSI)',
    'usb': 'USB drive',
    'nvme': 'NVMe SSD',
    'sd': 'SD card or eMMC',
    'ssd': 'SSD',
    'hdd': 'HDD',
    'unknown': 'drive',
}
# The kinds that do not spin: the apps' databases want one of these.
SOLID_STATE = ('nvme', 'ssd')


def kind_of(disk):
    """A disk's kind (a key of KIND_WORDS), from how it is connected and whether it spins."""
    how, name = disk.get('tran'), str(disk.get('name', ''))
    if how in ('iscsi', 'usb', 'nvme'):
        return how
    if name.startswith('nvme'):
        return 'nvme'
    if name.startswith('mmcblk'):
        return 'sd'
    if disk.get('rota') in (False, 0, '0'):
        return 'ssd'
    if disk.get('rota') in (True, 1, '1'):
        return 'hdd'
    return 'unknown'


def still_that_drive(name, uuid, by_uuid=None):
    """The device lsblk listed under this UUID is still the one Linux has under it."""
    from modules.storage import BY_UUID, DEV

    try:
        return bool(uuid) and os.path.realpath((by_uuid or BY_UUID) + uuid) == os.path.realpath(DEV + name)
    except OSError:
        return False


def ext_fullness(name, run=subprocess.run):
    """How full an ext2, ext3 or ext4 drive that is not open is, in percent, read from its
    own header (dumpe2fs -h, which changes nothing), or None when that can't be read."""
    from modules.storage import DEV

    try:
        result = run(['dumpe2fs', '-h', DEV + name], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    found = dict(re.findall(r'^(Block count|Free blocks):\s+(\d+)\s*$', result.stdout, re.MULTILINE))
    total, free = int(found.get('Block count', 0)), int(found.get('Free blocks', 0))
    return round((total - free) * 100 / total) if total else None


def look_inside(name, uuid, fstype, mountpoint):
    """(how full in percent, whether it holds files) for one filesystem; either is None
    when setup cannot tell without opening the drive, which it does not do here."""
    if mountpoint:
        try:
            usage = shutil.disk_usage(mountpoint)
            with os.scandir(mountpoint) as entries:
                files = any(entry.name != 'lost+found' for entry in entries)
        except OSError:
            return None, None
        return (round(usage.used * 100 / usage.total) if usage.total else None), files
    if fstype in ('ext2', 'ext3', 'ext4') and still_that_drive(name, uuid):
        return ext_fullness(name), None
    return None, None


# What lsblk lists that is no drive of yours: files attached as disks, CD drives, memory.
NOT_A_DRIVE = re.compile(r'(loop|sr|zram|ram|nbd|fd)\d|mmcblk\d+(boot|rpmb)')
# What a partition holds when it is part of something else (listed under it).
SET_MEMBERS = ('LVM2_member', 'crypto_LUKS', 'linux_raid_member', 'zfs_member')
# ... or swap.
PART_OF_ANOTHER = (*SET_MEMBERS, 'swap')


class Verdict(str):
    """Why a drive cannot have a role, in two parts: why (what the lists say after the
    drive's name) and how to make it usable (said under the drive in the full list). As a
    string it is both, as one sentence after the other. Any other string is a why alone."""

    def __new__(cls, why, how=''):
        said = super().__new__(cls, f'{why}. {how}' if how else why)
        said.why, said.how = why, how
        return said

    @staticmethod
    def parts(text):
        """(why, how to make it usable) of a verdict; ('', '') for none."""
        return (text.why, text.how) if isinstance(text, Verdict) else (str(text or ''), '')


# How to format a drive that setup does not prepare.
HOW_TO_FORMAT = (
    'format it as ext4 yourself with the Disks app (GNOME) or KDE Partition Manager, or in a terminal with  '
    'sudo mkfs.ext4 /dev/{name}  (this erases what is on it)'
)


def entry(dev, disk, **more):
    """One row of the table from one lsblk row and the disk it is on."""
    from modules.storage import mount_points

    kind = kind_of(disk)
    return {
        'name': str(dev.get('name', '')),
        'size': dev.get('size'),
        'size_note': '',
        'kind': kind,
        'type': KIND_WORDS[kind],
        # The two names a drive brings with it, printed as they are on the terminal: a
        # label with ESC in it could clear the screen or retitle the window.
        'model': printable(str(dev.get('model') or disk.get('model') or '').strip()),
        'label': printable(dev.get('label') or ''),
        'fstype': dev.get('fstype') or '',
        'uuid': dev.get('uuid') or '',
        'mountpoint': dev.get('mountpoint') or next(iter(sorted(mount_points(dev))), None),
        'disks': [str(disk.get('name', ''))],
        'full': None,
        'files': None,
        'system': False,
        'problem': '',  # why it can be no drive of NekoServer's at all
        'export': '',  # the address, for a folder a NAS shares (NFS)
        'device': None,  # as the app SSD or the media HDD (modules/storage.candidate)
        'backup': None,  # as the USB backup drive (modules/photo_backup.eligible)
        'bare': False,  # Linux shows nothing on it, and setup has not looked closer
        'new': dev.get('new'),  # proven empty, for setup to prepare: which drive it is (new_drives)
        **more,
    }


def filesystem_row(dev, disk, usable, backups, look):
    """The row of one filesystem: as setup would use it when it can, as lsblk shows it otherwise."""
    row = entry(dev, disk)
    device = usable.get(row['uuid'])
    if device:
        # A pool or an array over several drives: its name, size and disks as setup counts them.
        row.update(
            name=device['name'],
            size=device.get('size'),
            size_note=device.get('size_note') or '',
            mountpoint=device.get('mountpoint'),
            disks=list(device.get('physical_disks') or row['disks']),
            device=device,
        )
    row['backup'] = backups.get(row['uuid'])
    row['full'], row['files'] = look(row['name'], row['uuid'], row['fstype'], row['mountpoint'])
    return row


def shared_rows(config):
    """The folders a NAS shares over NFS that the network storage step chose: each is a
    row, so the list is everything this server keeps files on."""
    from modules.photo_backup import shared_backup_folder
    from modules.storage import shared_folders

    # A record that is wrong is left out here: the step that uses it says what is wrong with it.
    found = {}
    try:
        found.update(shared_folders(config))
    except RuntimeError:
        pass
    try:
        backup = shared_backup_folder(config)
    except RuntimeError:
        backup = None
    if backup:
        found.setdefault(config.get('photos', {}).get('external_backup_uuid'), backup)
    return [
        entry(
            {'name': address, 'uuid': identity, 'fstype': 'nfs'},
            {},
            kind='network',
            type='network folder (NFS)',
            export=address,
        )
        for identity, address in found.items()
    ]


# A network share mounted on this server by hand or by the desktop: listed, with why it is no
# drive for NekoServer's roles, so the person is not left wondering where it went.
NETWORK_FILESYSTEMS = ('nfs', 'nfs4', 'cifs', 'smb3')
SHARE_NOT_A_DRIVE = Verdict(
    'a network share can hold data, not the apps',
    'To use its films, shows or music, give its folder on the "Media you already have" page',
)


def mounted_shares(listed, run=None):
    """Rows for the network shares mounted here that the list has not got already
    (`listed`: the NAS folders the network storage step chose)."""
    import json
    import subprocess

    run = run or subprocess.run
    try:
        shown = run(
            ['findmnt', '-J', '-t', ','.join(NETWORK_FILESYSTEMS), '-o', 'TARGET,SOURCE,FSTYPE'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        mounts = json.loads(shown.stdout or '{}').get('filesystems') or []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    known = {row['export'] for row in listed}
    return [
        entry(
            {'name': m.get('source', ''), 'fstype': m.get('fstype', ''), 'mountpoint': m.get('target')},
            {},
            kind='network',
            type=f"network share ({str(m.get('fstype', '')).upper()})",
            problem=SHARE_NOT_A_DRIVE,
        )
        for m in mounts
        if isinstance(m, dict) and m.get('source') and m.get('source') not in known
    ]


def with_children(dev, disk):
    """A device and everything under it, each with the disk it is on."""
    yield dev, disk
    for child in dev.get('children', []):
        yield from with_children(child, disk)


def rows_of(top, seen, usable, backups, look):
    """The rows of one disk that is not the system's: every filesystem on it (one that
    spans several disks once, under the first), or the disk itself with the reason when
    nothing on it can be used."""
    from modules import storage

    if top.get('not_offered'):
        return [entry(top, top, problem=top['not_offered'])]
    found = []
    for dev, _ in with_children(top, top):
        fstype = dev.get('fstype')
        if fstype and fstype not in PART_OF_ANOTHER:
            identity = dev.get('uuid') or dev.get('name')
            if identity not in seen:  # a pool or an array is listed under each of its disks
                seen.add(identity)
                found.append(filesystem_row(dev, top, usable, backups, look))
        elif storage.empty_disk(dev):
            how = HOW_TO_FORMAT.format(name=dev.get('name', ''))
            bare = dev.get('tran') != 'iscsi'
            found.append(entry(dev, top, problem=Verdict('it has no filesystem yet', 'To use it, ' + how), bare=bare))
    if not found and top.get('type') == 'disk':
        found.append(entry(top, top, problem=nothing_to_use(top)))
    return found


PART_OF_A_SET = Verdict('it belongs to a set of drives or is encrypted', 'NekoServer leaves it alone')
ONLY_PARTS = "it is divided into parts, and setup can't tell what they hold"


def nothing_to_use(top):
    """Why a disk without a filesystem setup could list has no role."""
    held = {dev.get('fstype') for dev, _ in with_children(top, top)}
    if held & set(SET_MEMBERS):
        return PART_OF_A_SET
    if top.get('children') and held == {None}:
        return ONLY_PARTS
    return 'nothing on it is a filesystem Linux apps can keep files on'


def not_a_drive(top):
    """A loop device, an optical drive, or an empty card-reader slot (a disk of no size)."""
    return bool(
        NOT_A_DRIVE.match(str(top.get('name', ''))) or top.get('type') in ('loop', 'rom') or top.get('size') == '0B'
    )


def rows(inventory, config, items=None, look=None):
    """Every drive connected to this server, in lsblk's order, each with the number it is
    chosen by: the disk Linux runs from (one row), every filesystem on the other disks,
    every disk with nothing on it yet, and the folders a NAS shares. `items`: the drives
    setup may use as it found them already (modules/storage.discover_filesystems)."""
    from modules import storage
    from modules.photo_backup import eligible

    look = look or look_inside
    usable = {v['uuid']: v for v in (storage.discover_filesystems(inventory) if items is None else items)}
    backups = {v['uuid']: v for v in (eligible(config, inventory) if config.get('external_backup_mount') else [])}
    tops = inventory.get('blockdevices', [])
    placed = [pair for top in tops for pair in with_children(top, top.get('name', ''))]
    os_disks, _ = storage.system_disks(placed)
    found, seen = [], set()
    for top in tops:
        if not_a_drive(top):
            continue
        if str(top.get('name', '')) in os_disks:
            found.append(entry(top, top, system=True, fstype='', uuid='', label='', mountpoint=None))
        else:
            found += rows_of(top, seen, usable, backups, look)
    shared = shared_rows(config)
    return numbered_rows(found + shared + mounted_shares(shared))


def numbered_rows(found):
    """The rows with the number each is chosen by, and what every message calls it after."""
    on_disks = {row['uuid']: row['disks'] for row in found if row['uuid']}
    told_apart(found)
    for number, row in enumerate(found, 1):
        row['number'] = number
        row['on_disks'] = on_disks  # every drive's disks: two roles never share one
        for device in (row['device'], row['backup']):
            if device is not None:
                device['said'] = brief(row)
                device['said_first'] = brief(row, first=True)
    return found


# ----- how a row is said


def size_of(row):
    from modules.storage import drive_size_words

    return drive_size_words(row.get('size')) if row.get('size') else ''


def plain_words(row):
    """What the drive is in plain words, without what tells two identical ones apart."""
    if row['export']:
        # Its folder on the NAS tells two of them apart; the NAS's address is in its details.
        return f"a folder the NAS shares ({row['export'].partition(':')[2] or row['export']})"
    named = filled('named "{label}"', label=translatable.as_given(row['label'])) if row['label'] else ''
    said = [row['model'] or named, ' '.join(part for part in (size_of(row), row['type']) if part)]
    if row['model'] and named:
        said.append(named)
    if len(row['disks']) > 1:
        said.append(filled('over {count} disks', count=len(row['disks'])))
    return translatable.listed([part for part in said if part], 'plain') or 'a drive'


def told_apart(found):
    """Drives that read the same (two of one model and size): each gets the end of its
    ID in its main line, the same ID its details show in full."""
    seen = {}
    for row in found:
        seen.setdefault(plain_words(row), []).append(row)
    for same in seen.values():
        endings = id_endings([row['uuid'] or row['name'] for row in same])
        for row, ending in zip(same, endings):
            row['twin'] = f'ID ending {ending}' if len(same) > 1 else ''
    for row in found:
        if row.get('new'):  # it has no ID yet, and its label shows its serial number
            row['twin'] = f"serial number ending {row['new']['serial'][-4:]}"


def id_endings(ids):
    """The shortest ends of these IDs that differ: their last 4 characters (enough for
    real filesystem IDs), else whole dash-separated parts of them, never half a word."""
    ends = [each[-4:] for each in ids]
    parts = 1
    while len(set(ends)) < len(ids) and parts <= max(each.count('-') for each in ids):
        parts += 1
        ends = ['-'.join(each.split('-')[-parts:]) for each in ids]
    return ends if len(set(ends)) == len(ids) else ids


def words(row):
    """What the drive is: its model or the name it was given (its label), its size and
    kind. Never its filesystem or its ID, which are in its details (`details`), unless two
    drives would read the same."""
    twin = row.get('twin')
    return plain_words(row) + (f', {twin}' if twin else '')


def details(row):
    """The drive's details as the terminal says them under it: linux_words after DETAILS."""
    return DETAILS + linux_words(row)


DETAILS = 'Details: '


def linux_words(row):
    """The drive's details, behind the window's Details: Linux's name for it, the disk it is
    on, the filesystem and its ID, where it is open, how full it is."""
    if row['export']:
        return f"the NAS shares it at {row['export']}"
    disk = row['disks'][0] if row['disks'] else ''
    name = technical(row['name'])
    if disk and disk != row['name']:
        name = filled('{name} on {disk}', name=name, disk=technical(disk))
    return translatable.listed([name, *inside(row)], 'plain')


class Standing(str):
    """How a drive stands, in words, and which way (`kind`: one of STANDINGS)."""

    def __new__(cls, words, kind):
        stands = super().__new__(cls, words)
        stands.kind = kind
        return stands


STANDINGS = ('chosen', 'unusable', 'system', 'files', 'ready', 'new')
NEW_AND_EMPTY = 'new and empty: NekoServer prepares it'
BEGUN = 'setup had begun to prepare it when it stopped: NekoServer can finish that'


def state(row, config):
    """How the drive stands, after its name (a Standing): chosen already, ready to use,
    holding files that are kept, or why it cannot be used (the first sentence of it: the way
    to make it usable is said under it, and when it is chosen all the same)."""
    has = role_of(row, config)
    if has:
        return Standing(f'chosen as {role(has)}', 'chosen')
    if not any(not verdict(row, key, config) for key in ROLES):
        return Standing("can't be used: " + first_sentence(verdict(row, 'media_hdd', config)), 'unusable')
    if row['system']:
        return Standing(SYSTEM_STATE, 'system')
    if row['new']:
        return Standing(BEGUN if row['new']['begun'] else NEW_AND_EMPTY, 'new')
    return Standing('has files: kept as they are', 'files') if row['files'] else Standing('ready to use', 'ready')


def first_sentence(text):
    """Why a drive cannot have a role, without how to make it usable (Verdict)."""
    return Verdict.parts(text)[0].rstrip('.')


def how_to(row, config):
    """The line under a drive's name: the roles it can have, or how to make it usable."""
    if role_of(row, config):
        return ''
    roles = [role(key) for key in ROLES if not verdict(row, key, config)]
    rest = Verdict.parts(verdict(row, 'media_hdd', config))[1]
    rest = rest.rstrip('.') + '.' if rest else ''
    if not roles:
        return rest
    can = translatable.filled('Can be {roles}.', roles=translatable.listed(roles, 'or'))
    # A USB drive as its maker formatted it: it can be the backup drive, and this is how it
    # could hold the apps or the media.
    return f'{can} {rest}' if rest and made_for_other_computers(row) else can


def made_for_other_computers(row):
    """Formatted the way most new USB drives are sold (exFAT, NTFS, FAT)."""
    from modules.storage import NOT_LINUX

    return row['fstype'] in NOT_LINUX


def brief(row, first=False):
    """The drive as every message after the list names it: its number there and what it is
    (`first`: to start a sentence with)."""
    return filled(BRIEF_FIRST if first else BRIEF, number=row['number'], drive=words(row))


# A drive as the messages after the list name it (brief): in a sentence, or starting one.
BRIEF = 'drive {number} ({drive})'
BRIEF_FIRST = 'Drive {number} ({drive})'


def said(device, first=False):
    """A chosen drive as the list named it (`first`: to start a sentence with); its Linux
    name alone when it came from no list."""
    named = device.get('said_first' if first else 'said')
    return named or technical(str(device.get('name', '')))


def fullness(row):
    """'about 40 % full, holds files', 'empty', or '' when setup cannot tell."""
    return translatable.listed(fullness_facts(row), 'plain')


def fullness_facts(row):
    """How full the drive is, each fact a value of its own: ['empty'], ['about 40 % full',
    'holds files'], or [] when setup cannot tell."""
    if row['files'] is False:
        return ['empty']
    known = [] if row['full'] is None else [filled('about {full} % full', full=row['full'])]
    return known + (['holds files'] if row['files'] else [])


def inside(row):
    """The filesystem's facts, each a value of its own: its type and UUID, the NAS disk,
    where it is open, how full it is."""
    if row['export'] or not row['fstype'] or row['new']:
        return []
    from modules.storage import NOT_LINUX

    uuid = filled('UUID {uuid}', uuid=technical(row['uuid'])) if row['uuid'] else 'no UUID'
    facts = [NOT_LINUX.get(row['fstype'], technical(row['fstype'])), uuid]
    if (row['device'] or {}).get('wwn') and row['device'].get('network'):
        facts.append(filled('the NAS disk {wwn}', wwn=technical(row['device']['wwn'])))
    facts.append(filled('open at {folder}', folder=technical(row['mountpoint'])) if row['mountpoint'] else 'not open')
    facts += fullness_facts(row)
    if row['size_note']:
        facts.append(row['size_note'])
    return facts


def system_roles(config):
    """The roles kept on the disk Linux runs from (a folder of it each)."""
    from modules.storage import on_one_drive

    storage = config.get('storage', {})
    return [
        key
        for key in ('data_ssd', 'media_hdd')
        if isinstance(storage.get(key), dict)
        and storage[key].get('folder')
        and not on_one_drive(storage[key].get('folder'))
    ]


def shares_with_apps(row, key, config):
    """The media and backups asked for on the drive just chosen for the apps (a new
    choice in this run, not one set up already): both can be folders of it."""
    apps = config.get('storage', {}).get('data_ssd') or {}
    return key == 'media_hdd' and bool(row['uuid']) and apps.get('uuid') == row['uuid'] and not apps.get('subvolume')


def role_of(row, config):
    """The role this drive has in the settings now ('data_ssd', 'media_hdd', 'usb'), or None.
    The disk Linux runs from may have both of the first two: the first is named."""
    if row['system']:
        return next(iter(system_roles(config)), None)
    if not row['uuid']:
        return None
    storage = config.get('storage', {})
    for key in ('data_ssd', 'media_hdd'):
        if (storage.get(key) or {}).get('uuid') == row['uuid']:
            return key
    return 'usb' if config.get('photos', {}).get('external_backup_uuid') == row['uuid'] else None


# Said with the disk Linux runs from wherever it can be chosen (a PC with one drive, or
# with one drive beside it, is a server too).
SYSTEM_STATE = 'the system drive (the drive Linux runs from)'  # how such a drive stands (state)
SYSTEM_DISK = (
    f'It is {SYSTEM_STATE}. NekoServer then uses a folder on it '
    '(/var/lib/nekoserver). If that drive fails, you lose Linux and what is stored there together, and a full '
    'system drive stops Linux too. A drive of its own is the safer choice.'
)
# Said when the backups go to the disk the apps are on.
SAME_DISK_BACKUPS = (
    'The backups are then on the same disk as what they copy. They still help after a mistake or a broken app, '
    'but not when that disk fails: the weekly USB copy, on a drive you can unplug, is what covers that.'
)
SYSTEM_NOT_OFFLINE = 'it is the system drive, and the USB backup drive must be a drive of its own that you can unplug'
# Said after SYSTEM_DISK on a PC that keeps snapshots of that disk (1.0.1, seen on CachyOS:
# Btrfs with snapper). The snapshots hold NekoServer's folder as well.
SYSTEM_SNAPSHOTS = (
    'This server also takes snapshots of that drive ({tools}), and they would hold what NekoServer stores there too. '
    'Files you delete later go on taking room until the snapshots holding them are deleted, and going back to a '
    'snapshot takes the apps and their files back to that day as well.'
)
SYSTEM_FILESYSTEMS = ('ext4', 'xfs', 'btrfs')


def system_caution():
    """What choosing the disk Linux runs from means, with the snapshots a tool on this server
    keeps of it (modules/storage.system_snapshots) when NekoServer's folder is in them."""
    from modules import storage

    tools = storage.system_snapshots()
    return SYSTEM_DISK + (' ' + filled(SYSTEM_SNAPSHOTS, tools=translatable.listed(tools)) if tools else '')


def system_verdict(key, config):
    """Why the disk Linux runs from cannot have the role `key`, or '': it can hold the
    apps, the media and backups, or both, when its filesystem is one the apps can use and
    it has room for what is put there (the minimums of both roles when both are on it)."""
    from modules import storage

    if key == 'usb':
        return SYSTEM_NOT_OFFLINE
    try:
        _uuid, fstype = storage.system_filesystem()
        free = storage.system_free_gb()
    except (OSError, RuntimeError):
        return 'setup cannot read the filesystem Linux runs from'
    if fstype not in SYSTEM_FILESYSTEMS:
        return f'Linux runs from a {fstype} filesystem, which the apps cannot keep their files on'
    needed = sum(storage.sizes(role_key)[0] for role_key in {key, *system_roles(config)})
    if free < needed:
        both = ' together with what is already kept there' if set(system_roles(config)) - {key} else ''
        return Verdict(
            f'it has too little room: {free} GB free, and {role(key)} needs at least {needed} GB there{both}',
            f'Free {needed - free} GB more on it to use it',
        )
    return ''


def in_use(row, folder):
    """Why a drive open somewhere of its own cannot be taken, or ''. One the desktop opened
    by itself (/run/media, /media), or one open where setup would put it, is free."""
    where = row['mountpoint']
    if not where or where == folder or str(where).startswith(('/run/media/', '/media/')):
        return ''
    return Verdict(
        f'it is in use at {where}',
        f'To use it, unmount it first (sudo umount {where}, and take out its line in /etc/fstab if you added one)',
    )


def verdict(row, key, config):
    """Why this drive cannot have the role `key`, in words that follow "cannot be the app
    SSD: "; '' when it can."""
    if row['system']:
        return system_verdict(key, config)
    if row['problem']:
        return row['problem']
    has = role_of(row, config)
    if shares_with_apps(row, key, config):
        return shared_verdict(row)
    if has and has != key:
        return f'it is already {role(has)}'
    if row['uuid'] and (
        row['uuid'] in TAKEN_AHEAD or any(record.get('uuid') == row['uuid'] for record in extra_drives(config).values())
    ):
        return "it already holds an app's files (chosen as a drive of their own)"
    if row['export']:
        return 'it is a folder the NAS shares; the network storage step chooses those'
    if row['new'] and new_verdict(row, key):
        return new_verdict(row, key)
    return backup_verdict(row, config) if key == 'usb' else drive_verdict(row, key, config)


NEW_FOR_BACKUP = Verdict(
    'it has no filesystem yet, and setup prepares only the apps drive and the media drive',
    'Format it as exFAT with the Disks app, so that any computer can read your backup, then scan for drives again',
)
STICK_FOR_APPS = 'it is a USB stick, and the databases of the apps wear one out quickly'


def new_verdict(row, key):
    """Why a drive proven empty is not offered for the role `key` all the same, or ''."""
    if key == 'usb':
        return NEW_FOR_BACKUP
    return STICK_FOR_APPS if key == 'data_ssd' and row['new']['stick'] else ''


def shared_verdict(row):
    """Why the apps' drive cannot hold the media and the backups too, or '': it must have
    room for what both need."""
    from modules import storage

    device = row['device'] or {}
    if device.get('network'):
        return 'it is on the NAS'
    needed = storage.sizes('data_ssd')[0] + storage.sizes('media_hdd')[0]
    if not storage.big_enough(device, needed):
        return f'it is too small for both, because the apps and the media and backups together need {needed} GB free'
    return ''


def not_a_device(row):
    """Why a filesystem setup found no usable device for cannot have a role."""
    from modules import storage

    if row['fstype'] in ('ext4', 'xfs', 'btrfs'):
        return 'it is not a drive, a partition, an LVM volume, a RAID array or an encrypted drive'
    sold_so = 'Many new USB drives are sold like this. ' if made_for_other_computers(row) else ''
    return Verdict(
        f"it is formatted {storage.NOT_LINUX.get(row['fstype'], row['fstype'])}, which Linux apps can't keep "
        'their files on',
        f'{sold_so}To use it for your apps or your media, copy its files elsewhere first, then '
        + HOW_TO_FORMAT.format(name=row['name']),
    )


def drive_verdict(row, key, config):
    """Why a filesystem cannot be the app SSD or the media HDD, or ''."""
    from modules import storage

    device = row['device']
    if device is None:
        return not_a_device(row)
    busy = in_use(row, config.get('data_mount' if key == 'data_ssd' else 'media_mount'))
    if busy:
        return busy
    if key == 'data_ssd' and device.get('network'):
        return (
            'it is on the NAS, and the apps drive must be connected to this server (by USB 3, or '
            'inside it): it holds the databases and is what makes the apps fast'
        )
    other = (config.get('storage', {}).get('media_hdd' if key == 'data_ssd' else 'data_ssd') or {}).get('uuid')
    if other and set(row['disks']) & set(row['on_disks'].get(other, ())):
        return 'it is on the same disk as ' + role('media_hdd' if key == 'data_ssd' else 'data_ssd')
    smallest, _ = storage.sizes(key)
    if not storage.big_enough(device, smallest):
        counted = f" ({row['size_note']})" if row['size_note'] else ''
        return (
            f'it is too small{counted}, because {role(key)} needs a drive of at least {storage.drive_needed(smallest)} GB '
            f'({smallest} GB free once formatted)'
        )
    return ''


def backup_verdict(row, config):
    """Why a filesystem cannot be the USB backup drive, or ''."""
    from modules.photo_backup import BACKUP_FILESYSTEMS, UNSUITABLE

    if row['backup'] is not None:
        return backup_size_verdict(row)
    if row['fstype'] not in BACKUP_FILESYSTEMS:
        return Verdict(
            f"it is formatted {UNSUITABLE.get(row['fstype'], row['fstype'])}; the USB backup drive must be exFAT or ext4 "
            '(FAT32 cannot hold files over 4 GB, such as videos)',
            'Copy off anything you need from it, then format it yourself (this erases it) with the Disks app '
            '(GNOME) or KDE Partition Manager',
        )
    busy = in_use(row, config.get('external_backup_mount'))
    if busy:
        return busy
    return (
        'it must be a drive of its own: this one is on the same disk as the system, the apps drive or '
        'the media drive, and one disk failing would then lose both copies'
    )


def backup_size_verdict(row):
    """Why a drive that could be the USB backup drive is too small for it, or '' (so a
    small drive is never offered with nothing said)."""
    from modules import storage
    from modules.capacity import USB_MIN

    found = storage.size_bytes(row['size'])
    needed = USB_MIN * storage.GIB
    if found is None or found >= needed:
        return ''
    counted = f" ({row['size_note']})" if row['size_note'] else ''
    return f'it is too small{counted}, because the USB backup drive needs at least {storage.gb_on_box(needed)} GB'


def usable(table, key, config):
    """The rows that can have this role."""
    return [row for row in table if not verdict(row, key, config)]


_last_shown = None  # the list last printed in this run (show_once)


def forget_shown():
    """The next show_once prints the list whatever was printed before (a new run)."""
    global _last_shown
    _last_shown = None


def show_once(table, config, out_fn=print):
    """The full list, printed before the first drive question of a run and again only
    when what is connected has changed since."""
    global _last_shown
    now = [(row['name'], row['uuid']) for row in table]
    if now != _last_shown:
        _last_shown = now
        for kind, line in shown_as(table, config):
            setup_progress.say_as(kind, out_fn, line)


def shown(table, config):
    """The full list as the terminal prints it before the first drive question."""
    return [line for _, line in shown_as(table, config)]


def shown_as(table, config):
    """shown, each line with its kind for the setup window (setup_progress.lines_as):
    a drive's line is a choice, its details Linux's names, the rest words for the person."""
    said = setup_progress.SAID
    lines = [(said, 'Everything connected to this server:')]
    for row in table:
        lines.append((setup_progress.CHOICE, f"  {row['number']}) {words(row)} - {state(row, config)}"))
        if how_to(row, config):
            lines.append((said, '       ' + how_to(row, config)))
        lines.append((setup_progress.DETAILS, '       ' + details(row)))
    return [*lines, (said, NAMES_CHANGE), (said, LIST_CHANGES_NOTHING)]


def say_look_again(out_fn):
    """LOOK_AGAIN_SAID: how to look again in the terminal (the window has its own button)."""
    setup_progress.say_as(setup_progress.TERMINAL, out_fn, LOOK_AGAIN_SAID)


def needs(key):
    """What a drive of this role must have, said with its question ('' for the USB drive)."""
    if key == 'usb':
        return ''
    from modules import storage

    smallest, recommended = storage.sizes(key)
    return (
        f'It needs at least {smallest} GB free (a drive of {storage.drive_needed(smallest)} GB or more). '
        f'{recommended} GB or more is recommended.'
    )


def listed(table, key, config):
    """The lines before one drive question: what is asked, then every drive by its number,
    each with why it cannot be this one when it cannot."""
    lines = [' '.join(part for part in (f'Now choose {asked_for(config, key)}.', needs(key)) if part)]
    for row in table:
        why = verdict(row, key, config)
        facts = translatable.listed([part for part in (words(row), fullness(row)) if part], 'plain')
        # The reason in short: how to make the drive usable is in the full list above, and
        # said again when that drive is chosen all the same.
        lines.append(f"  {row['number']}) {facts}" + (f'  - not this one: {first_sentence(why)}' if why else ''))
    return lines


def for_window(table, key, config):
    """The same list as the setup window draws it: one card for each drive."""
    return [window_card(row, key, config) for row in table]


def window_card(row, key, config):
    """One drive's card in the setup window. Beside the words, what the window needs to
    put them together without reading them: the details without their heading (`about`),
    the reason it cannot have the role as a list names it (`why_short`), and whether the
    caution says already how it stands (`state_in_caution`). `details` is the terminal's
    line, for a window of 2.0.0-rc.13 or earlier."""
    why = verdict(row, key, config)
    stands = state(row, config)
    # What choosing it means, said before it is chosen (the disk Linux runs from).
    caution = system_caution() if row['system'] and key != 'usb' and not why else ''
    return {
        'number': row['number'],
        'name': row['name'],
        'what': words(row),
        'state': stands,
        'details': details(row),
        'about': linux_words(row),
        'role': (f'Chosen as {role(has)}' if (has := role_of(row, config)) else ''),
        'why': why,
        'why_short': Verdict.parts(why)[0],
        'caution': caution,
        'state_in_caution': bool(caution) and stands.kind == 'system',  # SYSTEM_DISK names it
    }


def another_drive(key):
    """The drive to connect when none here can have the role: what to buy, in sizes a
    shop shows, so the stop says what would let setup go on, not only why it stopped."""
    from modules import storage

    smallest, recommended = storage.sizes(key)
    return (
        f'  Or connect a drive for it: one of {storage.drive_needed(smallest)} GB or more ({recommended} GB or more '
        'is recommended). It can be new and empty, or already formatted (ext4 is the safe choice).'
    )


def none_usable(table, key, config):
    """Why no drive here can have this role, drive by drive, and what to do."""
    lines = [f"  - {brief(row)}: {verdict(row, key, config)}" for row in table]
    found = (
        '\n'.join(lines) if lines else '  No drive was found: check that it is connected and shows up in the Disks app.'
    )
    return (
        f'No drive here can be {role(key)} ({holds(config, key)}). Setup never formats a drive that has '
        f'anything on it, and never takes a drive that is in use elsewhere.\n{found}\n{another_drive(key)}\n'
        'Then run  sudo bash install.sh  again. Nothing was changed.'
    )


# ----- the question


def numbered(table, answer):
    """The row with the number typed, or None."""
    return table[int(answer) - 1] if answer.isdecimal() and 1 <= int(answer) <= len(table) else None


STORAGE_PAGE = 'storage'  # the page every drive question of the drives step is on (modules/storage.py)


def size_bytes(row):
    from modules import storage

    return storage.size_bytes(row.get('size')) or 0


def has_role_already(table, config):
    """The drive each role has in the settings, where it is in the list: a role that has
    its drive keeps it."""
    saved = config.get('storage', {})
    uuids = {
        key: saved[key].get('uuid') if isinstance(saved.get(key), dict) else None for key in ('data_ssd', 'media_hdd')
    }
    uuids['usb'] = config.get('photos', {}).get('external_backup_uuid')
    return {key: next((row for row in table if uuid and row['uuid'] == uuid), None) for key, uuid in uuids.items()}


def free_for_a_role(row, chosen):
    """Not chosen for another role, and on none of their disks."""
    taken = [other for other in chosen.values() if other is not None]
    return row not in taken and not any(set(row['disks']) & set(other['disks']) for other in taken)


def drives_of_their_own(table, key, config, chosen):
    """The drives besides the disk Linux runs from that may have the role and have none yet."""
    return [
        row for row in table if not row['system'] and free_for_a_role(row, chosen) and not verdict(row, key, config)
    ]


def best_for(table, key, config, chosen, order):
    """The first drive of its own in `order`; the disk Linux runs from only where there is none."""
    own = drives_of_their_own(table, key, config, chosen)
    if own:
        return min(own, key=order)
    return next((row for row in table if row['system'] and not verdict(row, key, config)), None)


def in_this_pc_first(row):
    """An internal drive before a USB drive, before one on a NAS, then the biggest: a USB
    drive can be unplugged or knocked loose, and it is the one to keep for the offline backup."""
    return bool((row['device'] or {}).get('network')), row['kind'] == 'usb', -size_bytes(row)


def ssd_first(row):
    return row['kind'] not in SOLID_STATE, -size_bytes(row)


def of_its_own(row):
    """A drive was chosen, and it is not the disk Linux runs from."""
    return row is not None and not row['system']


def recommended(table, config):
    """The drive setup would choose for each role (best_layout), never a new, empty one: setup
    prepares a drive only when a person picks it themselves. Where the new one would be the
    better choice than the disk Linux runs from, nothing is chosen for the role, so that nobody
    passes over the drive they bought for it by pressing Enter."""
    formatted = [row for row in table if not row['new']]
    best = best_layout(formatted, config)
    if len(formatted) < len(table):
        with_new = best_layout(table, config)
        for key in ('data_ssd', 'media_hdd'):
            if not of_its_own(best[key]) and of_its_own(with_new[key]) and with_new[key]['new']:
                best[key] = None
    return best


def best_layout(table, config):
    """The drive setup would choose for each role, so that a person who changes nothing
    gets a sensible layout: {'data_ssd': row or None, 'media_hdd': ..., 'usb': ...}.

    The media and backups get the biggest drive of their own that can hold them (one inside
    this server before a USB drive, and either before one on a NAS); the apps get an SSD among the
    others inside this server, the biggest, else another drive inside it, else the disk Linux runs
    from, and a USB drive only when that cannot hold them (apps_drive). Whatever the sizes, the
    apps are not put on a hard disk beside an SSD that can hold them (apps_off_a_hard_disk). The
    offline backup gets a USB drive that is neither. With three drives that is the classic three-drive layout.
    The disk Linux runs from is recommended only where no drive of its own can have the role
    (for the apps: none inside this server); with one
    drive of its own, both are on it, unless that drive is a hard disk and Linux runs from
    an SSD with room for the apps: the apps then stay on the SSD (apps_beside_media). A
    role that has its drive already keeps it, and that drive is offered for no other."""
    chosen = has_role_already(table, config)
    both_open = chosen['data_ssd'] is None and chosen['media_hdd'] is None
    if chosen['media_hdd'] is None:
        chosen['media_hdd'] = best_for(table, 'media_hdd', config, chosen, in_this_pc_first)
    if chosen['data_ssd'] is None:
        chosen['data_ssd'] = apps_drive(table, config, chosen)
        if both_open:
            chosen.update(apps_off_a_hard_disk(chosen['data_ssd'], chosen['media_hdd'], config))
        # No other drive of its own: both on that one drive, before the disk Linux runs from.
        chosen['data_ssd'] = apps_beside_media(chosen['data_ssd'], chosen['media_hdd'], config)
    # The apps' drive chosen, and no other drive of its own for the backups: that one, before the system disk.
    chosen['media_hdd'] = media_beside_apps(chosen['media_hdd'], chosen['data_ssd'], config)
    if chosen['usb'] is None:
        usb = [row for row in drives_of_their_own(table, 'usb', config, chosen) if row['kind'] == 'usb']
        chosen['usb'] = usb[0] if usb else None
    return {**chosen, **chosen_before_back(table, config)}


def chosen_before_back(table, config):
    """{role: its row} for each role the settings have no drive for and the person chose a
    drive for before pressing Back on the review, while that drive is connected and may
    still have the role: the page asked again offers the person's own choice, not setup's."""
    has = has_role_already(table, config)
    rows = {key: saved_row(table, uuid) for key, uuid in BEFORE_BACK.items() if key in ROLES and uuid}
    return {
        key: row for key, row in rows.items() if row is not None and has[key] is None and not verdict(row, key, config)
    }


def apps_drive(table, config, chosen):
    """The apps' drive: the best one inside this server of their own (an SSD first), else the disk
    Linux runs from when it can hold them, and only then a USB drive: a USB drive can be
    unplugged or knocked loose, and it is the one to keep for the offline backup."""
    inside = [row for row in drives_of_their_own(table, 'data_ssd', config, chosen) if row['kind'] != 'usb']
    if inside:
        return min(inside, key=ssd_first)
    system = next((row for row in table if row['system'] and not verdict(row, 'data_ssd', config)), None)
    return system or best_for(table, 'data_ssd', config, chosen, ssd_first)


def apps_off_a_hard_disk(apps, media, config):
    """{role: drive} once the media, which choose first, have taken an SSD at least as big as
    the hard disk and left that to the apps: the two change places when each can hold the
    other's files, else both go on the SSD when it has room for both. The databases of the
    apps need the SSD (apps_beside_media says why); films play as well from a hard disk."""
    found = {'data_ssd': apps, 'media_hdd': media}
    if not (of_its_own(apps) and of_its_own(media)):
        return found
    if apps['kind'] != 'hdd' or media['kind'] not in SOLID_STATE or verdict(media, 'data_ssd', config):
        return found
    if not verdict(apps, 'media_hdd', config):
        return {'data_ssd': media, 'media_hdd': apps}
    return found if shared_verdict(media) else {**found, 'data_ssd': media}


def apps_beside_media(apps, media, config):
    """The apps' drive: the one found, or the media's drive of its own when no other
    drive of its own was found for the apps and that one can hold both. Never a hard
    disk in place of an SSD Linux runs from: the apps' databases are written to all the
    time, and on a laptop's hard disk each write can take so long that the apps' accounts
    time out and Nextcloud never finishes installing. The apps then stay on the SSD, in a
    folder of it, and the hard disk has the media and the backups."""
    if of_its_own(apps) or not of_its_own(media):
        return apps
    if verdict(media, 'data_ssd', config) or shared_verdict(media):
        return apps
    if apps is not None and apps['kind'] in SOLID_STATE and media['kind'] not in SOLID_STATE:
        return apps
    return media


def media_beside_apps(media, apps, config):
    """The media and backups' drive: the one found, or the apps' drive of its own when
    no other drive of its own was found for them and it can hold both."""
    if of_its_own(media) or not of_its_own(apps):
        return media
    if shares_with_apps(apps, 'media_hdd', config) and not shared_verdict(apps):
        return apps
    return media


def field(key, input_fn, prompt):
    """One answer of a page: what the setup window sent for it with an earlier question
    of the page, else the question itself, asked in the terminal and in the window.
    Ctrl+D, and the window's Skip, are an empty answer."""
    return field_and_sender(key, input_fn, prompt)[0]


def field_and_sender(key, input_fn, prompt):
    """field, with whether the answer is the window's own (its list for this line, sent
    with the page): there an empty answer is a choice ("None for now"), where Enter alone
    in the terminal takes what the question offers."""
    sent = setup_progress.page_answer(key)
    if sent is not None:
        return ('' if sent[0] == 'skip' else sent[1].strip()), True
    setup_progress.page_asks(key)
    answer = typed(input_fn, prompt)
    # The window sends every field: this one's copy is not asked for twice.
    return answer, setup_progress.page_answer(key) is not None


def own_page(table, key, config, skippable):
    """The page of a role asked alone; nothing more on the storage page, which shows
    every role at once. Returns (the page, the name of this role's field on it)."""
    shown = setup_progress.page_shown()
    if shown and shown.get('form') == STORAGE_PAGE:
        return contextlib.nullcontext(), key
    page = setup_progress.page(
        'drives',
        {'choice': ''},
        what=f'Choose {asked_for(config, key)}.',
        needs=needs(key),
        rows=for_window(table, key, config),
        skippable=skippable,
        skip_label=filled('Leave out {role} for now', role=role(key)),
        names=NAMES_CHANGE,
    )
    return page, 'choice'


# A drive chosen for a role, said back; one that cannot have it, with why.
TAKEN = 'Drive {number} ({drive}) is {role}. Choosing it changes nothing on it.'
TAKEN_NEW = 'Drive {number} ({drive}) is {role}. Setup asks you once more before it prepares this drive.'
REFUSED = 'Drive {number} ({drive}) cannot be {role}: {why}. Choose another one from the list.'


def say_taken(row, key, config, out_fn):
    """Say the choice back in words, with what the disk Linux runs from means."""
    out_fn(filled(TAKEN_NEW if row['new'] else TAKEN, number=row['number'], drive=words(row), role=role(key)))
    if row['system']:
        out_fn(system_caution())
        if key == 'media_hdd' and 'data_ssd' in system_roles(config):
            out_fn(SAME_DISK_BACKUPS)
    elif shares_with_apps(row, key, config):
        out_fn(SAME_DISK_BACKUPS)
    return row


def answered(table, key, config, answer, out_fn):
    """The row an answer names when it may have the role; None, with the reason said,
    for a number that is not in the list or a drive that cannot have it."""
    row = numbered(table, answer)
    if row is None:
        out_fn(f'Type a number from 1 to {len(table)}, as the list shows them.')
        return None
    why = verdict(row, key, config)
    if why:
        out_fn(filled(REFUSED, number=row['number'], drive=words(row), role=role(key), why=why))
        return None
    return say_taken(row, key, config, out_fn)


def show_choices(table, key, config, out_fn):
    """The numbered drives for the role `key`, the recommended one (or the one chosen
    before Back) marked. Returns (that drive's row or None, whether it was chosen before)."""
    best = recommended(table, config).get(key)
    mark = f"  {best['number']}) " if best is not None else None
    before = best is not None and chosen_before_back(table, config).get(key) is best
    beside_best = '  (chosen before)' if before else '  (recommended)'
    for index, line in enumerate(listed(table, key, config)):
        kind = setup_progress.CHOICE if index else setup_progress.SAID  # what is asked, then a line for each drive
        setup_progress.say_as(kind, out_fn, line + beside_best if mark and line.startswith(mark) else line)
    return best, before


def left_out(answer, windows, before):
    """An answer that leaves a drive that may wait out: the window's "None for now"
    (whatever was chosen before), or none, skip or 0 for the drive chosen before Back."""
    if windows and not answer:
        return True
    return before and answer.strip().lower() in ('none', 'skip', '0')


def ask(table, key, config, input_fn=None, out_fn=print, attempts=3, skippable=False):
    """The drive for the role `key`, chosen by its number in the list. Nothing is typed
    back: choosing a drive changes nothing on it, and the choice is
    said in words before anything is mounted. A drive that cannot have the role is
    refused at once with the reason, and another asked for. Enter alone (or Ctrl+D)
    stops: None when the choice may be left for later (`skippable`), otherwise an error
    that says to run setup again.

    On the storage page (modules/storage.py) the window shows every role at once and
    sends them together; asked alone (the weekly backup step), the role is a page of
    its own."""
    input_fn = input_fn or input  # looked up now: setup's own, or a test's stand-in
    what = asked_for(config, key)
    best, before = show_choices(table, key, config, out_fn)
    best, leave = what_enter_does(best, skippable, before)
    stopped = (
        f'No drive was chosen for {role(key)}. Run  sudo bash install.sh  again to choose it; nothing was changed.'
    )
    page, name = own_page(table, key, config, skippable)
    with page:
        for _ in range(attempts):
            answer, windows = field_and_sender(name, input_fn, f'Number of {what} ({leave}): ')
            if skippable and left_out(answer, windows, before):
                return None
            answer = answer or (str(best['number']) if best else '')
            if answer.strip().lower() == LOOK_AGAIN and setup_progress.page_looks_again():
                raise setup_progress.LookAgain
            if not answer:
                return none_chosen(skippable, stopped)
            row = answered(table, key, config, answer, out_fn)
            if row is not None:
                return row
    raise RuntimeError(stopped)


def what_enter_does(best, skippable, before=False):
    """(the drive Enter alone takes, or None; the words that say so). A role that may
    be left for later is left by Enter; otherwise Enter takes the drive setup would
    choose (nothing is changed by choosing it), or stops setup when there is none.
    `before`: that drive is the one chosen before Back was pressed, and said as that."""
    if skippable and before and best is not None:
        return best, f"Enter for {best['number']}, the one you chose before; none leaves it out for now"
    if skippable:
        return None, 'Enter alone leaves it out for now'
    if best is None:
        return None, 'Enter alone stops setup here'
    return best, f"Enter for {best['number']}, " + ('the one you chose before' if before else 'the recommended one')


def wait_to_look_again(why, input_fn=None, out_fn=print):
    """No drive here can have a role, on a page that can be made again: said with what to
    do, and waited for. Never returns: LookAgain once the person has formatted or connected
    a drive (Enter, or the window's Look again), or setup stops with the reason (stop,
    Ctrl+D). Waiting here spares running the whole of setup again for a drive formatted a
    minute later."""
    input_fn = input_fn or input
    out_fn(why.rsplit('\n', 1)[0])
    out_fn(
        'Connect a new, empty drive now, or format one (the Disks app formats one; ext4 is the safe choice). Setup waits here, '
        'and nothing was changed.'
    )
    try:
        # Not typed(): Ctrl+D (or a terminal that is gone) must stop, never look again for ever.
        answer = input_fn('Press Enter when the drive is ready and setup looks again (type stop to end setup): ')
    except EOFError:
        answer = 'stop'
    setup_progress.page_answer('again')  # the window's Look again
    if answer.strip().lower() in ('stop', 'no', 'n', 'q', 'quit'):
        raise RuntimeError(why)
    raise setup_progress.LookAgain


def none_chosen(skippable, stopped):
    """No drive chosen: None when the role may be left for later, else setup stops."""
    if skippable:
        return None
    raise RuntimeError(stopped)


def last_time(row, key):
    """What a rerun says about a drive chosen before. One chosen on the storage page of
    this very run is said as that: "Last time you chose" would puzzle a first install,
    where the choice is a minute old and there was no last time."""
    chosen = brief(row)
    if ROLES_AHEAD.get(key) == row['uuid']:
        return f'As chosen before the approval, {chosen} is {role(key)}.'
    return f'Last time you chose {chosen} as {role(key)}. It is used again.'


def saved_row(table, uuid):
    """The row of the drive saved under this UUID, or None when it is not connected."""
    return next((row for row in table if row['uuid'] == uuid), None)
