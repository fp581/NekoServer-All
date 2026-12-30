"""Everything connected to the PC is shown before the first drive question; each role is chosen by
a row's number, with nothing typed back; and every later message names the drive as the list
did, never by its Linux name alone.

The words are held by a golden file (tests/golden/drive-questions.txt): the whole conversation
of a first run, a rerun, and a PC with no drive to use. When a change to them is meant, write it
again on purpose:

    NEKO_UPDATE_GOLDEN=1 python3 -m unittest tests.test_drive_table"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import copy
import difflib
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import drive_table  # noqa: E402
import nfs_exports  # noqa: E402
import setup_progress  # noqa: E402
from modules import photo_backup, storage  # noqa: E402

GOLDEN = ROOT / 'tests' / 'golden' / 'drive-questions.txt'
UPDATE = os.environ.get('NEKO_UPDATE_GOLDEN') == '1'


def part(name, fstype, uuid, size, label=None, mountpoint=None):
    return {
        'name': name, 'type': 'part', 'fstype': fstype, 'uuid': uuid, 'size': size, 'label': label,
        'mountpoint': mountpoint,
    }  # fmt: skip


def disk(name, size, model, tran, rota, *parts, **more):
    return {
        'name': name, 'type': 'disk', 'size': size, 'model': model, 'tran': tran, 'rota': rota,
        'children': list(parts), **more,
    }  # fmt: skip


# One of everything: the disk Linux runs from, an SSD, an HDD the desktop opened, a USB
# stick (exFAT), a USB stick too small, a new disk with nothing on it, a disk on a NAS
# (iSCSI), a second NVMe drive, a Windows disk; and what is no drive at all.
INVENTORY = {
    'blockdevices': [
        {'name': 'loop0', 'type': 'loop', 'size': '73.9M', 'fstype': 'squashfs', 'mountpoint': '/snap/core/1'},
        {'name': 'sr0', 'type': 'rom', 'size': '1024M'},
        disk(
            'nvme0n1', '476.9G', 'WD SN770', 'nvme', False,
            part('nvme0n1p1', 'vfat', 'EF00-0001', '512M', mountpoint='/boot/efi'),
            part('nvme0n1p2', 'ext4', 'root-0001', '476.4G', mountpoint='/'),
        ),
        disk('sda', '465.8G', 'Samsung SSD 870', 'sata', False, part('sda1', 'ext4', 'ssd-0001', '465.8G', 'apps')),
        disk(
            'sdb', '1.8T', 'WDC WD20EZRZ', 'sata', True,
            part('sdb1', 'ext4', 'hdd-0001', '1.8T', 'media', '/run/media/neko/media'),
        ),
        disk('sdc', '28.7G', 'SanDisk Ultra', 'usb', True, part('sdc1', 'exfat', 'USB0-0001', '28.7G', 'BACKUP'), rm=True),
        disk('sdd', '14.9G', 'Cruzer Blade', 'usb', True, part('sdd1', 'ext4', 'small-0001', '14.9G', 'stick'), rm=True),
        {'name': 'sde', 'type': 'disk', 'size': '931.5G', 'model': 'ST1000DM010', 'tran': 'sata', 'rota': True},
        {
            'name': 'sdf', 'type': 'disk', 'size': '3.6T', 'model': 'Synology LUN', 'tran': 'iscsi', 'rota': True,
            'wwn': '0x6001405abc', 'fstype': 'ext4', 'uuid': 'nas-0001', 'label': 'nas-media',
        },
        disk('nvme1n1', '232.9G', 'KINGSTON SNV2S250G', 'nvme', False, part('nvme1n1p1', 'xfs', 'nvme-0002', '232.9G')),
        disk('sdg', '238.5G', 'Crucial MX500', 'sata', False, part('sdg1', 'ntfs', 'WIN0-0001', '238.5G', 'Windows')),
        {'name': 'zram0', 'type': 'disk', 'size': '8G', 'mountpoint': '[SWAP]'},
    ]
}  # fmt: skip
FOLDERS = {
    'data_mount': '/nonexistent/nekoserver-test',
    # Folders no computer has: a server's own media drive (with photos on it, say) is not the test's.
    'media_mount': '/nonexistent/nekoserver-media',
    'external_backup_mount': '/nonexistent/nekoserver-photos',
}
# What looking into each drive finds: (how full in percent, whether it holds files).
INSIDE = {'sda1': (1, None), 'sdb1': (40, True), 'sdc1': (None, None), 'sdd1': (3, None), 'nvme1n1p1': (None, None)}


def looked(name, uuid, fstype, mountpoint):
    return INSIDE.get(name, (None, None))


class DriveListCase(unittest.TestCase):
    def setUp(self):
        drive_table.forget_shown()
        for target, stand_in in ((drive_table, looked), (storage, lambda name: None)):
            name = 'look_inside' if target is drive_table else 'device_sub_uuid'
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        # The disk Linux runs from, the same on every machine: ext4 with 300 GB free.
        for name, value in (('system_filesystem', ('root-0001', 'ext4')), ('system_free_gb', 300)):
            patch = mock.patch.object(storage, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def table(self, config=None, inventory=None):
        return drive_table.rows(inventory or INVENTORY, config or dict(FOLDERS))


class TableTests(DriveListCase):
    def test_the_retry_page_looks_for_a_missing_drive_the_way_the_list_shows_it(self):
        import known_fixes

        fix = known_fixes.fix_for('Drive UUID ssd-0001 not found')
        self.assertIn(known_fixes.DRIVE_LIST_LOOK, fix['steps'])
        # The words the Retry page sends the person to are the list's own: the name and size
        # on the row, the UUID behind its Details.
        row = self.table()[1]
        self.assertIn('Details', known_fixes.DRIVE_LIST_LOOK)
        self.assertTrue(drive_table.details(row).startswith('Details: '))
        self.assertIn('UUID ssd-0001', drive_table.details(row))
        self.assertIn('GB', drive_table.words(row))
        self.assertNotIn('UUID', drive_table.words(row))
        self.assertNotIn('column', ' '.join(fix['steps']))

    def test_every_drive_is_a_row_with_its_number_and_what_it_is(self):
        table = self.table()
        self.assertEqual(
            [(row['number'], row['name'], drive_table.words(row)) for row in table],
            [
                (1, 'nvme0n1', 'WD SN770, 512 GB NVMe SSD'),
                (2, 'sda1', 'Samsung SSD 870, 500 GB SSD, named "apps"'),
                (3, 'sdb1', 'WDC WD20EZRZ, 2.0 TB HDD, named "media"'),
                (4, 'sdc1', 'SanDisk Ultra, 30.8 GB USB drive, named "BACKUP"'),
                (5, 'sdd1', 'Cruzer Blade, 16.0 GB USB drive, named "stick"'),
                (6, 'sde', 'ST1000DM010, 1.0 TB HDD'),
                (7, 'sdf', 'Synology LUN, 4.0 TB network disk (iSCSI), named "nas-media"'),
                (8, 'nvme1n1p1', 'KINGSTON SNV2S250G, 250 GB NVMe SSD'),
                (9, 'sdg1', 'Crucial MX500, 256 GB SSD, named "Windows"'),
            ],
        )
        # The main line never says what a home user would not know: Linux's names, the
        # filesystem, the ID. Those are in the details.
        config = dict(FOLDERS)
        for row in table:
            main = f"{drive_table.words(row)} - {drive_table.state(row, config)}"
            for word in ('ext4', 'xfs', 'UUID', row['name'] + ' ', row['name'] + ':'):
                self.assertNotIn(word, main, main)
        self.assertEqual(
            drive_table.details(table[1]), 'Details: sda1 on sda, ext4, UUID ssd-0001, not open, about 1 % full'
        )
        states = [drive_table.state(row, config) for row in table]
        self.assertEqual(states[1], 'ready to use')
        self.assertEqual(states[2], 'has files: kept as they are')
        self.assertEqual(states[5], "can't be used: it has no filesystem yet")
        # The filesystem, its UUID, where it is open and how full it is.
        inside = {row['name']: drive_table.inside(row) for row in table}
        self.assertEqual(inside['sda1'], ['ext4', 'UUID ssd-0001', 'not open', 'about 1 % full'])
        self.assertEqual(
            inside['sdb1'], ['ext4', 'UUID hdd-0001', 'open at /run/media/neko/media', 'about 40 % full', 'holds files']
        )
        self.assertEqual(inside['sdf'], ['ext4', 'UUID nas-0001', 'the NAS disk 0x6001405abc', 'not open'])
        self.assertEqual(inside['sdg1'], ['NTFS (Windows)', 'UUID WIN0-0001', 'not open'])
        self.assertEqual((inside['nvme0n1'], inside['sde']), ([], []))

    def test_each_role_says_which_drives_can_have_it_and_why_the_others_cannot(self):
        config = dict(FOLDERS)
        table = self.table(config)

        def can(key):
            return [row['number'] for row in drive_table.usable(table, key, config)]

        # The disk Linux runs from (1) can hold the apps or the media, never the offline backup.
        self.assertEqual(can('data_ssd'), [1, 2, 3, 8])
        self.assertEqual(can('media_hdd'), [1, 2, 3, 7, 8])
        # A disk on the NAS may hold the backup; the 16.0 GB stick (5) is too small for it.
        self.assertEqual(can('usb'), [2, 3, 4, 7, 8])
        self.assertEqual(drive_table.verdict(table[0], 'usb', config), drive_table.SYSTEM_NOT_OFFLINE)
        why = {row['number']: drive_table.verdict(row, 'data_ssd', config) for row in table}
        self.assertEqual(why[1], '')
        self.assertTrue(why[4].startswith('it is formatted exFAT, which Linux apps can'), why[4])
        self.assertEqual(
            why[5],
            'it is too small, because the apps drive needs a drive of at least 23 GB (20 GB free once formatted)',
        )
        self.assertTrue(why[6].startswith('it has no filesystem yet. To use it, format it as ext4 yourself'), why[6])
        self.assertIn('sudo mkfs.ext4 /dev/sde  (this erases what is on it)', why[6])
        self.assertTrue(why[7].startswith('it is on the NAS, and the apps drive must be connected'))
        self.assertIn('copy its files elsewhere first', why[9])
        # The drive just chosen for the apps may hold the media and backups too (one drive
        # works); it is never the offline backup as well.
        config['storage'] = {'data_ssd': {'uuid': 'ssd-0001'}}
        self.assertEqual(drive_table.verdict(table[1], 'media_hdd', config), '')
        self.assertTrue(drive_table.verdict(table[1], 'usb', config))
        self.assertEqual(drive_table.verdict(table[1], 'data_ssd', config), '')
        self.assertEqual(drive_table.role_of(table[1], config), 'data_ssd')

    def test_a_drive_in_use_elsewhere_and_two_roles_on_one_disk_are_refused(self):
        inventory = copy.deepcopy(INVENTORY)
        sda = inventory['blockdevices'][3]
        sda['children'][0]['mountpoint'] = '/mnt/films'
        sda['children'].append(part('sda2', 'ext4', 'ssd-0002', '100G'))
        config = {**FOLDERS, 'storage': {'media_hdd': {'uuid': 'ssd-0002'}}}
        table = self.table(config, inventory)
        named = {row['name']: row for row in table}
        self.assertEqual(
            drive_table.verdict(named['sda1'], 'data_ssd', config),
            'it is in use at /mnt/films. To use it, unmount it first (sudo umount /mnt/films, and take out its '
            'line in /etc/fstab if you added one)',
        )
        named['sda1']['mountpoint'] = None
        self.assertEqual(
            drive_table.verdict(named['sda1'], 'data_ssd', config),
            'it is on the same disk as the media drive',
        )

    def test_two_drives_of_one_model_and_size_are_told_apart(self):
        rows = [
            {'export': '', 'label': '', 'model': 'WD Red', 'type': 'HDD', 'size': '3.6T', 'disks': ['sdb'],
             'uuid': '1111-aaaa', 'name': 'sdb1'},
            {'export': '', 'label': '', 'model': 'WD Red', 'type': 'HDD', 'size': '3.6T', 'disks': ['sdc'],
             'uuid': '2222-bbbb', 'name': 'sdc1'},
            {'export': '', 'label': '', 'model': 'Samsung', 'type': 'SSD', 'size': '465.8G', 'disks': ['sda'],
             'uuid': '3333-cccc', 'name': 'sda1'},
        ]  # fmt: skip
        drive_table.told_apart(rows)
        self.assertEqual(
            [drive_table.words(row) for row in rows],
            ['WD Red, 4.0 TB HDD, ID ending aaaa', 'WD Red, 4.0 TB HDD, ID ending bbbb', 'Samsung, 500 GB SSD'],
        )
        # IDs that end alike: as much of the end as tells them apart.
        twins = [dict(rows[0], uuid='hdd-uuid-0001'), dict(rows[1], uuid='hdd-second-0001')]
        drive_table.told_apart(twins)
        self.assertEqual([row['twin'] for row in twins], ['ID ending uuid-0001', 'ID ending second-0001'])

    def test_a_folder_the_nas_shares_is_a_row_with_its_role(self):
        export = 'nas.lan:/volume1/media'
        config = {**FOLDERS, 'storage': {'media_hdd': nfs_exports.record_for(export, 'nfs4')}}
        row = self.table(config)[-1]
        self.assertEqual((row['number'], row['name'], row['type']), (10, export, 'network folder (NFS)'))
        self.assertEqual(drive_table.brief(row), 'drive 10 (a folder the NAS shares (/volume1/media))')
        self.assertEqual(drive_table.details(row), 'Details: the NAS shares it at nas.lan:/volume1/media')
        self.assertEqual(drive_table.role_of(row, config), 'media_hdd')
        self.assertEqual(drive_table.verdict(row, 'usb', config), 'it is already the media drive')

    def test_what_is_no_drive_is_left_out_and_a_disk_of_reserved_partitions_is_never_one_to_format(self):
        inventory = {
            'blockdevices': [
                {'name': 'mmcblk0boot0', 'type': 'disk', 'size': '4M'},
                {'name': 'sdx', 'type': 'disk', 'size': '0B'},
                disk('sdh', '1T', 'X', 'sata', True, {'name': 'sdh1', 'type': 'part', 'size': '16M', 'fstype': None}),
                disk('sdi', '1T', 'Y', 'sata', True, part('sdi1', 'swap', 'swap-1', '8G')),
            ]
        }
        table = self.table(inventory=inventory)
        self.assertEqual([row['name'] for row in table], ['sdh', 'sdi'])
        self.assertEqual(
            [row['problem'] for row in table],
            [drive_table.ONLY_PARTS, 'nothing on it is a filesystem Linux apps can keep files on'],
        )

    def test_a_drive_not_open_is_looked_into_only_through_its_own_header(self):
        """How full an ext4 drive is comes from dumpe2fs -h (read-only), and only when the
        device is still the one with that UUID; nothing is mounted to look."""
        ran = []

        def run(argv, **_):
            ran.append(argv)
            return SimpleNamespace(stdout='Block count:              1000\nFree blocks:              750\n')

        self.assertEqual(drive_table.ext_fullness('sdb1', run), 25)
        self.assertEqual(ran, [['dumpe2fs', '-h', '/dev/sdb1']])
        self.assertIsNone(drive_table.ext_fullness('sdb1', lambda argv, **_: SimpleNamespace(stdout='')))
        self.assertFalse(drive_table.still_that_drive('sdb1', 'no-such-uuid'))
        self.assertFalse(drive_table.still_that_drive('sdb1', ''))
        source = (ROOT / 'drive_table.py').read_text()
        self.assertNotIn("'mount'", source)
        self.assertNotIn('mkfs', source.replace('sudo mkfs.ext4 /dev/{name}', ''))  # only as words to the person

    def test_lsblk_is_asked_whether_a_disk_spins(self):
        with mock.patch.object(storage, 'call', return_value='{"blockdevices": []}') as call:
            storage.inventory_now()
        self.assertIn('ROTA', call.call_args[0][0][-1].split(','))


class Conversation:
    """What the terminal shows: every line setup prints and every question with its answer."""

    def __init__(self, answers):
        self.answers = iter(answers)
        self.lines = []
        self.pages = []

    def out(self, line):
        self.lines.append(str(line))

    def ask(self, prompt=''):
        answer = next(self.answers)
        self.pages.append(setup_progress.page_shown())
        self.lines.append(f'{prompt}[{answer}]')
        return answer

    def heading(self, text):
        self.lines += ['', f'===== {text} =====']


class QuestionTests(DriveListCase):
    def first_run(self, talk):
        config = dict(FOLDERS)
        storage.resolve_storage_identity(config, INVENTORY, True, True, talk.ask, talk.out)
        return config

    def test_the_whole_conversation_is_the_golden_text(self):
        talk = Conversation(['5', '2', '3', '9', '4', '1', '1'])
        talk.heading('A first run: the list, then the apps drive, the media drive and the USB backup drive')
        config = self.first_run(talk)
        photo_backup.select_external(config, INVENTORY, talk.ask, talk.out)
        self.assertEqual(config['storage']['data_ssd'], {'uuid': 'ssd-0001', 'fstype': 'ext4'})
        self.assertEqual(config['storage']['media_hdd'], {'uuid': 'hdd-0001', 'fstype': 'ext4'})
        self.assertEqual(config['photos']['external_backup_uuid'], 'USB0-0001')
        talk.heading('Setup run again: the drives chosen last time')
        storage.resolve_storage_identity(config, INVENTORY, True, True, talk.ask, talk.out)
        talk.heading('A PC with one drive: the system drive holds the apps, the media and the backups')
        alone = {'blockdevices': [INVENTORY['blockdevices'][2]]}
        one = dict(FOLDERS)
        with mock.patch('builtins.input', talk.ask):
            storage.resolve_storage_identity(one, alone, True, True, talk.ask, talk.out)
        self.assertEqual(
            one['storage'],
            {
                'data_ssd': {'uuid': 'root-0001', 'fstype': 'ext4', 'folder': '/var/lib/nekoserver/apps'},
                'media_hdd': {'uuid': 'root-0001', 'fstype': 'ext4', 'folder': '/var/lib/nekoserver/media'},
            },
        )
        talk.heading('A PC with no drive that can be used')
        bare = {'blockdevices': [INVENTORY['blockdevices'][2], INVENTORY['blockdevices'][7]]}
        with self.assertRaises(RuntimeError) as caught, mock.patch.object(storage, 'system_free_gb', return_value=5):
            storage.resolve_storage_identity(dict(FOLDERS), bare, True, True, talk.ask, talk.out)
        talk.out(caught.exception)
        said = '\n'.join(talk.lines).strip() + '\n'
        if UPDATE:
            GOLDEN.write_text(said)
        kept = GOLDEN.read_text() if GOLDEN.is_file() else ''
        diff = '\n'.join(difflib.unified_diff(kept.splitlines(), said.splitlines(), 'golden', 'now', lineterm=''))
        self.assertEqual(said, kept, 'the drive questions changed:\n' + diff)

    def test_every_message_names_the_drive_as_the_list_did(self):
        talk = Conversation(['5', '2', '3'])
        config = self.first_run(talk)
        said = [line for line in talk.lines if 'drive 2' in line.lower() or 'drive 5' in line.lower()]
        self.assertIn(
            'Drive 5 (Cruzer Blade, 16.0 GB USB drive, named "stick") cannot be the apps drive: it is too small, because '
            'the apps drive needs a drive of at least 23 GB (20 GB free once formatted). Choose another one from the list.',
            said,
        )
        # The choice is said back in words; no name is typed (choosing changes nothing on a drive).
        self.assertIn(
            'Drive 2 (Samsung SSD 870, 500 GB SSD, named "apps") is the apps drive. Choosing it changes nothing on it.',
            said,
        )
        self.assertFalse([line for line in talk.lines if 'to confirm' in line])
        # A rerun: the saved choice with its number, its description and its UUID.
        rerun = Conversation([])
        storage.resolve_storage_identity(config, INVENTORY, True, True, rerun.ask, rerun.out)
        self.assertEqual(
            rerun.lines,
            [
                'Last time you chose drive 2 (Samsung SSD 870, 500 GB SSD, named "apps") as the apps drive. '
                'It is used again.',
                'Last time you chose drive 3 (WDC WD20EZRZ, 2.0 TB HDD, named "media") as the media drive. '
                'It is used again.',
            ],
        )
        # A later error names it the same way (a disk on the NAS saved as the apps drive).
        nas = {**FOLDERS, 'storage': {'data_ssd': {'uuid': 'nas-0001', 'fstype': 'ext4'}}}
        with self.assertRaisesRegex(RuntimeError, r'^Drive 7 \(Synology LUN, 4\.0 TB network disk \(iSCSI\)'):
            storage.resolve_storage_identity(nas, INVENTORY, True, True, rerun.ask, rerun.out)
        # No message is a Linux name alone: none starts with one.
        self.assertFalse([line for line in talk.lines if line.startswith(('sd', 'nvme', '/dev/'))])

    def test_the_list_is_shown_once_before_the_first_question_and_again_only_when_it_changed(self):
        talk = Conversation(['2', 'sda1', '3', 'sdb1', '4', 'sdc1'])
        config = self.first_run(talk)
        photo_backup.select_external(config, INVENTORY, talk.ask, talk.out)
        self.assertEqual(talk.lines.count('Everything connected to this server:'), 1)
        self.assertEqual(talk.lines[0], 'Everything connected to this server:')
        self.assertIn(drive_table.NAMES_CHANGE, talk.lines)
        self.assertIn(drive_table.LIST_CHANGES_NOTHING, talk.lines)
        # A drive plugged in since the list was shown: the list is shown again.
        more = copy.deepcopy(INVENTORY)
        more['blockdevices'].append(disk('sdz', '1T', 'New', 'usb', True, part('sdz1', 'ext4', 'new-0001', '1T')))
        config['photos'] = {}
        again = Conversation(['', ''])
        photo_backup.select_external(config, more, again.ask, again.out)
        self.assertEqual(again.lines[0], 'Everything connected to this server:')

    def test_the_apps_are_never_recommended_onto_a_hard_disk_in_place_of_linuxs_ssd(self):
        """With an SSD Linux runs from and one hard disk, the apps are not recommended onto the
        hard disk: every database write there is so slow that the apps' accounts time out and
        Nextcloud never finishes installing."""
        system = INVENTORY['blockdevices'][2]  # the NVMe SSD Linux runs from
        hard_disk, other_ssd = INVENTORY['blockdevices'][4], INVENTORY['blockdevices'][3]
        with mock.patch.object(drive_table, 'system_verdict', return_value=''):
            best = drive_table.recommended(self.table(inventory={'blockdevices': [system, hard_disk]}), dict(FOLDERS))
            self.assertTrue(best['data_ssd']['system'])
            self.assertEqual(best['media_hdd']['uuid'], 'hdd-0001')
            # One SSD of its own still takes both: it is no slower than Linux's.
            best = drive_table.recommended(self.table(inventory={'blockdevices': [system, other_ssd]}), dict(FOLDERS))
            self.assertEqual((best['data_ssd']['uuid'], best['media_hdd']['uuid']), ('ssd-0001', 'ssd-0001'))
            # Linux itself on a hard disk: nothing is gained by keeping the apps there.
            slow = {**system, 'name': 'sdh', 'tran': 'sata', 'rota': True}
            best = drive_table.recommended(self.table(inventory={'blockdevices': [slow, hard_disk]}), dict(FOLDERS))
            self.assertEqual(best['data_ssd']['uuid'], 'hdd-0001')
        # Linux's SSD with no room for the apps: the hard disk.
        with mock.patch.object(drive_table, 'system_verdict', return_value='it has too little room'):
            best = drive_table.recommended(self.table(inventory={'blockdevices': [system, hard_disk]}), dict(FOLDERS))
            self.assertEqual(best['data_ssd']['uuid'], 'hdd-0001')

    def test_the_media_drive_is_an_internal_one_before_a_usb_drive(self):
        """A USB drive of the same size as an internal one, or bigger, listed first: the media
        and backups go on the internal drive (a USB drive can be unplugged or knocked loose),
        the apps stay on Linux's SSD rather than go to the USB drive, and the USB drive is left
        for the offline backup. Found on a test server's install."""
        system = INVENTORY['blockdevices'][2]  # the NVMe SSD Linux runs from
        internal = INVENTORY['blockdevices'][4]  # a 2.0 TB hard disk on SATA
        for size in ('1.8T', '3.6T'):
            with self.subTest(usb_size=size):
                usb = disk('sdh', size, 'WD Elements', 'usb', True, part('sdh1', 'ext4', 'usb-hdd-01', size, 'big'))
                rows = self.table(inventory={'blockdevices': [system, usb, internal]})
                with mock.patch.object(drive_table, 'system_verdict', return_value=''):
                    best = drive_table.recommended(rows, dict(FOLDERS))
                self.assertEqual(best['media_hdd']['uuid'], 'hdd-0001')
                self.assertTrue(best['data_ssd']['system'])
                self.assertEqual(best['usb']['uuid'], 'usb-hdd-01')
        # With only a USB drive of its own, it still takes the media.
        usb = disk('sdh', '1.8T', 'WD Elements', 'usb', True, part('sdh1', 'ext4', 'usb-hdd-01', '1.8T', 'big'))
        with mock.patch.object(drive_table, 'system_verdict', return_value=''):
            best = drive_table.recommended(self.table(inventory={'blockdevices': [system, usb]}), dict(FOLDERS))
        self.assertEqual(best['media_hdd']['uuid'], 'usb-hdd-01')

    def test_with_an_ssd_and_a_hard_disk_the_apps_get_the_ssd_whatever_the_sizes(self):
        """The media drive is the biggest one, except where that would put the apps on a hard
        disk beside an SSD: (the drives, the apps drive, the media drive)."""

        def ssd(name, size):
            return disk(name, size, 'Samsung SSD', 'sata', False, part(name + '1', 'ext4', name, size))

        def hdd(name, size):
            return disk(name, size, 'WD Blue', 'sata', True, part(name + '1', 'ext4', name, size))

        cases = {
            'SSD twice as big': ([ssd('sda', '1.8T'), hdd('sdb', '931.5G')], 'sda', 'sdb'),
            'equal sizes': ([ssd('sda', '931.5G'), hdd('sdb', '931.5G')], 'sda', 'sdb'),
            'equal sizes, hard disk first': ([hdd('sdb', '931.5G'), ssd('sda', '931.5G')], 'sda', 'sdb'),
            'hard disk bigger': ([ssd('sda', '465.8G'), hdd('sdb', '1.8T')], 'sda', 'sdb'),
            # Too small for the media: the SSD holds both, the apps still never the hard disk.
            'hard disk too small for media': ([ssd('sda', '1.8T'), hdd('sdb', '30G')], 'sda', 'sda'),
            # No room for both on the SSD: each drive only has the role it can hold.
            'SSD too small for both': ([ssd('sda', '58G'), hdd('sdb', '30G')], 'sdb', 'sda'),
            # With two SSDs the apps have one anyway: the biggest drive stays the media's.
            'two SSDs and a hard disk': ([ssd('sda', '1.8T'), ssd('sdc', '465.8G'), hdd('sdb', '931.5G')], 'sdc', 'sda'),
            'two SSDs, hard disk biggest': ([ssd('sda', '465.8G'), ssd('sdc', '931.5G'), hdd('sdb', '1.8T')], 'sdc', 'sdb'),
            'two SSDs': ([ssd('sda', '1.8T'), ssd('sdc', '465.8G')], 'sdc', 'sda'),
            'two hard disks': ([hdd('sda', '1.8T'), hdd('sdb', '465.8G')], 'sdb', 'sda'),
        }  # fmt: skip
        system = INVENTORY['blockdevices'][2]
        for name, (drives, apps, media) in cases.items():
            with self.subTest(name), mock.patch.object(drive_table, 'system_verdict', return_value='no room'):
                rows = self.table(inventory={'blockdevices': [system, *drives]})
                config = dict(FOLDERS)
                best = drive_table.recommended(rows, config)
                self.assertEqual((best['data_ssd']['uuid'], best['media_hdd']['uuid']), (apps, media))
                for key in ('data_ssd', 'media_hdd'):
                    self.assertEqual(drive_table.verdict(best[key], key, config), '')

    def test_a_drive_that_has_its_role_keeps_it_beside_a_hard_disk(self):
        saved = {**FOLDERS, 'storage': {'media_hdd': {'uuid': 'ssd-0001', 'fstype': 'ext4'}}}
        two = {'blockdevices': [INVENTORY['blockdevices'][3], INVENTORY['blockdevices'][4]]}
        best = drive_table.recommended(self.table(saved, two), saved)
        self.assertEqual((best['data_ssd']['uuid'], best['media_hdd']['uuid']), ('hdd-0001', 'ssd-0001'))

    def test_what_setup_recommends_follows_each_disks_kind_and_never_its_words(self):
        """The USB drive for the offline backup, an SSD for the apps and the apps kept on Linux's SSD
        beside a hard disk: the same choices with every row's type said in other words."""
        system, hard_disk = INVENTORY['blockdevices'][2], INVENTORY['blockdevices'][4]

        def reworded(table):
            for n, row in enumerate(table):
                row['type'] = f'kind number {n}'
            return table

        with mock.patch.object(drive_table, 'system_verdict', return_value=''):
            for words in ('as shown', 'reworded'):
                with self.subTest(words=words):
                    shown = (lambda table: table) if words == 'as shown' else reworded
                    best = drive_table.recommended(shown(self.table()), dict(FOLDERS))
                    numbers = {key: row['number'] for key, row in best.items()}
                    self.assertEqual(numbers, {'data_ssd': 2, 'media_hdd': 3, 'usb': 4})
                    two = shown(self.table(inventory={'blockdevices': [system, hard_disk]}))
                    best = drive_table.recommended(two, dict(FOLDERS))
                    self.assertTrue(best['data_ssd']['system'])
                    self.assertEqual(best['media_hdd']['uuid'], 'hdd-0001')

    def test_each_disk_kind_is_said_in_its_own_words(self):
        """The kind decides, and the words show it: the type each row shows is the one of its kind."""
        kinds = {row['name']: (row['kind'], row['type']) for row in self.table()}
        self.assertEqual(kinds['sda1'], ('ssd', 'SSD'))
        self.assertEqual(kinds['sdb1'], ('hdd', 'HDD'))
        self.assertEqual(kinds['sdc1'], ('usb', 'USB drive'))
        self.assertEqual(kinds['nvme1n1p1'], ('nvme', 'NVMe SSD'))
        self.assertEqual(kinds['sdf'], ('iscsi', 'network disk (iSCSI)'))

    def test_the_drive_chosen_before_back_is_the_one_enter_takes(self):
        """Back on the review asks for the drives again with the ones chosen before marked, so
        Enter takes them; setup's own choice is offered only where the one chosen is not
        connected."""
        self.addCleanup(drive_table.BEFORE_BACK.clear)
        drive_table.BEFORE_BACK.update(data_ssd='nvme-0002', media_hdd='hdd-0001', usb='no-such-drive')
        best = drive_table.recommended(self.table(), dict(FOLDERS))
        self.assertEqual((best['data_ssd']['uuid'], best['media_hdd']['uuid']), ('nvme-0002', 'hdd-0001'))
        self.assertEqual(best['usb']['number'], 4)  # the one chosen is not connected: setup's own again
        talk = Conversation(['', ''])
        config = self.first_run(talk)
        self.assertEqual(config['storage']['data_ssd']['uuid'], 'nvme-0002')
        said = '\n'.join(talk.lines)
        self.assertIn('(chosen before)', said)
        self.assertNotIn('(recommended)', said)
        self.assertRegex(said, r'\(the apps drive\) \(Enter for \d+, the one you chose before\): \[\]')
        # The offline drive chosen before: Enter takes it, and "none" still leaves it out.
        table, config = self.table(), dict(FOLDERS)
        drive_table.BEFORE_BACK.clear()
        drive_table.BEFORE_BACK.update(usb=table[6]['uuid'])  # drive 7: not the one setup itself would offer
        usb = drive_table.chosen_before_back(table, config)['usb']
        self.assertEqual(usb['number'], 7)
        talk = Conversation([''])
        self.assertIs(drive_table.ask(table, 'usb', config, talk.ask, talk.out, skippable=True), usb)
        self.assertIn('the one you chose before; none leaves it out for now', '\n'.join(talk.lines))
        talk = Conversation(['none'])
        self.assertIsNone(drive_table.ask(table, 'usb', config, talk.ask, talk.out, skippable=True))
        # A role that has its drive in the settings keeps it, whatever was chosen before.
        saved = {**FOLDERS, 'storage': {'data_ssd': {'uuid': 'ssd-0001', 'fstype': 'ext4'}}}
        self.assertEqual(drive_table.recommended(self.table(saved), saved)['data_ssd']['uuid'], 'ssd-0001')

    def test_r_looks_again_only_on_a_page_that_can_be_made_again(self):
        """r instead of a number, where the storage page offers it."""
        table, config = self.table(), dict(FOLDERS)
        with setup_progress.page(drive_table.STORAGE_PAGE, {'data_ssd': ''}, again=True):
            talk = Conversation([' R '])
            with self.assertRaises(setup_progress.LookAgain):
                drive_table.ask(table, 'data_ssd', config, talk.ask, lambda line: None)
        # Asked alone (the weekly backup step): r is no number, said as any other.
        talk = Conversation(['r', '2'])
        row = drive_table.ask(table, 'data_ssd', config, talk.ask, talk.out)
        self.assertEqual(row['number'], 2)
        self.assertIn('Type a number from 1 to', '\n'.join(talk.lines))

    def test_with_no_drive_for_a_role_the_page_waits_for_one_instead_of_stopping_setup(self):
        """The page "No drive here can be ..." lets setup wait while a drive is formatted, instead of
        stopping so that all of it has to be run again."""
        why = 'No drive here can be the apps drive.\n  - drive 1: it is blank\nThen run  sudo bash install.sh  again.'
        said = []
        with setup_progress.page(drive_table.STORAGE_PAGE, {'data_ssd': ''}, again=True):
            with self.assertRaises(setup_progress.LookAgain):
                drive_table.wait_to_look_again(why, lambda prompt='': '', said.append)
            for answer in ('stop', ' No '):
                with self.assertRaisesRegex(RuntimeError, 'No drive here can be the apps drive'):
                    drive_table.wait_to_look_again(why, lambda prompt='': answer, said.append)

            def gone(prompt=''):
                raise EOFError

            with self.assertRaises(RuntimeError):
                drive_table.wait_to_look_again(why, gone, said.append)
        self.assertIn('  - drive 1: it is blank', said[0])
        self.assertNotIn('Then run', said[0])  # setup waits: nothing to run again
        self.assertIn('Connect a new, empty drive now, or format one', said[1])
        # Where the page cannot be made again, setup stops with the reason.
        table = self.table(inventory={'blockdevices': []})
        with self.assertRaisesRegex(RuntimeError, 'No drive here can be'):
            storage.choose_new(dict(FOLDERS), table, 'data_ssd', None, said.append)

    def test_enter_alone_takes_the_recommended_drive_or_skips_the_usb_drive(self):
        """Every drive line comes with the recommended drive, so a person who changes nothing gets
        a sensible layout (three drives)."""
        talk = Conversation(['', ''])
        config = self.first_run(talk)
        # The media and backups: the biggest drive in this PC (the HDD, before the bigger
        # disk on the NAS); the apps: the bigger SSD of the others.
        self.assertEqual(config['storage']['media_hdd']['uuid'], 'hdd-0001')
        self.assertEqual(config['storage']['data_ssd']['uuid'], 'ssd-0001')
        said = '\n'.join(talk.lines)
        self.assertIn('named "apps", about 1 % full  (recommended)', said)
        self.assertIn('(the apps drive) (Enter for 2, the recommended one): []', said)
        self.assertIn('(the media drive) (Enter for 3, the recommended one): []', said)
        best = drive_table.recommended(self.table(), dict(FOLDERS))
        self.assertEqual({key: row['number'] for key, row in best.items()}, {'data_ssd': 2, 'media_hdd': 3, 'usb': 4})
        # Where no drive can have the role there is nothing to recommend, and Enter stops.
        bare = {'blockdevices': [INVENTORY['blockdevices'][7]]}
        table = self.table(inventory=bare)
        self.assertIsNone(drive_table.recommended(table, dict(FOLDERS))['data_ssd'])
        folders, enter = dict(FOLDERS), Conversation(['']).ask
        with self.assertRaisesRegex(RuntimeError, 'No drive was chosen for the apps drive. Run  sudo bash install.sh'):
            drive_table.ask(table, 'data_ssd', folders, enter, lambda line: None)
        config = {**FOLDERS, 'storage': {'data_ssd': {'uuid': 'ssd-0001'}, 'media_hdd': {'uuid': 'hdd-0001'}}}
        # The offline backup is optional: Enter skips it, whatever is recommended.
        talk = Conversation([''])
        self.assertIsNone(photo_backup.select_external(config, INVENTORY, talk.ask, talk.out))
        self.assertTrue(
            talk.lines[-1].endswith('(the USB backup drive) (Enter alone leaves it out for now): []'),
            talk.lines[-1],
        )


class WindowFormTests(DriveListCase):
    """The setup window gets the same list as a page: a card for each drive, chosen by
    clicking (its number is the answer); nothing is typed back."""

    def test_each_question_is_a_page_of_the_same_list_and_nothing_is_typed_back(self):
        talk = Conversation(['2', '3'])
        config = dict(FOLDERS)
        storage.resolve_storage_identity(config, INVENTORY, True, True, talk.ask, talk.out)
        choose = talk.pages[0]
        self.assertEqual((choose['form'], choose['asking'], choose['skippable']), ('drives', 'choice', False))
        self.assertEqual(choose['what'], 'Choose the drive for your apps, your photos and your music (the apps drive).')
        self.assertTrue(choose['needs'].startswith('It needs at least 20 GB free'))
        self.assertEqual(choose['names'], drive_table.NAMES_CHANGE)
        self.assertEqual(len(choose['rows']), 9)
        self.assertEqual(
            choose['rows'][1],
            {
                'number': 2,
                'name': 'sda1',
                'what': 'Samsung SSD 870, 500 GB SSD, named "apps"',
                'state': 'ready to use',
                'details': 'Details: sda1 on sda, ext4, UUID ssd-0001, not open, about 1 % full',
                'about': 'sda1 on sda, ext4, UUID ssd-0001, not open, about 1 % full',
                'role': '',
                'why': '',
                'why_short': '',
                'caution': '',
                'state_in_caution': False,
            },
        )
        # The disk Linux runs from can be chosen, and says what that means before it is.
        self.assertEqual((choose['rows'][0]['why'], choose['rows'][0]['caution']), ('', drive_table.SYSTEM_DISK))
        self.assertTrue(choose['rows'][0]['state_in_caution'])
        self.assertEqual(len(talk.pages), 2)  # two questions, no confirmation between them
        self.assertNotIn('confirm', choose)
        # The media HDD's page: the drive just chosen says its role, and may hold both.
        second = talk.pages[1]['rows'][1]
        self.assertEqual((second['role'], second['why']), ('Chosen as the apps drive', ''))

    def test_the_usb_drive_page_can_be_skipped(self):
        talk = Conversation([''])
        config = {**FOLDERS, 'storage': {'data_ssd': {'uuid': 'ssd-0001'}, 'media_hdd': {'uuid': 'hdd-0001'}}}
        photo_backup.select_external(config, INVENTORY, talk.ask, talk.out)
        self.assertTrue(talk.pages[0]['skippable'])
        self.assertEqual(talk.pages[0]['needs'], '')


def split_as_before(text):
    """A verdict cut at its first ". ", as 2.0.0-rc.13 cut it: (why, how to make it usable)."""
    why, _, how = str(text).partition('. ')
    return why, how


class VerdictPartsTests(DriveListCase):
    """Why a drive cannot have a role and how to make it usable are said apart (Verdict),
    so the lists show the first without cutting a sentence at its first ". "."""

    def verdicts(self):
        table = self.table()
        config = dict(FOLDERS)
        rows = [row for row in table if any(drive_table.verdict(row, key, config) for key in drive_table.ROLES)]
        with mock.patch.object(storage, 'system_free_gb', return_value=5):
            system = drive_table.system_verdict('data_ssd', config)
        bad_usb = {**table[3], 'backup': None, 'fstype': 'vfat'}
        return [drive_table.verdict(row, key, config) for row in rows for key in drive_table.ROLES] + [
            system,
            drive_table.backup_verdict(bad_usb, config),
            drive_table.in_use({**table[2], 'mountpoint': '/mnt/media'}, '/srv'),
        ]

    def test_the_parts_are_what_the_cut_sentence_gave(self):
        found = [said for said in self.verdicts() if said]
        self.assertTrue(any(drive_table.Verdict.parts(said)[1] for said in found))
        for said in found:
            with self.subTest(said):
                why, how = split_as_before(said)
                self.assertEqual(drive_table.Verdict.parts(said), (why, how))
                self.assertEqual(drive_table.first_sentence(said), why.rstrip('.'))

    def test_the_rows_show_as_before(self):
        table, config = self.table(), dict(FOLDERS)
        unusable = [row for row in table if all(drive_table.verdict(row, key, config) for key in drive_table.ROLES)]
        self.assertTrue(any(split_as_before(drive_table.verdict(row, 'media_hdd', config))[1] for row in unusable))
        for row in unusable:
            with self.subTest(row['name']):
                why, rest = split_as_before(drive_table.verdict(row, 'media_hdd', config))
                self.assertEqual(drive_table.how_to(row, config), rest.rstrip('.') + '.' if rest else '')
                self.assertEqual(drive_table.state(row, config), "can't be used: " + why.rstrip('.'))

    def test_a_why_with_a_full_stop_inside_is_shown_whole(self):
        # Reworded, a why may hold ". " itself: the list still names all of it, and the
        # line under the drive only how to make it usable.
        row = {**self.table()[2], 'mountpoint': '/mnt/My. Films'}
        busy = drive_table.in_use(row, '/srv')
        self.assertEqual(drive_table.first_sentence(busy), 'it is in use at /mnt/My. Films')
        reworded = drive_table.Verdict('it is busy, e.g. open. Elsewhere', 'Close it')
        self.assertEqual(drive_table.first_sentence(reworded), 'it is busy, e.g. open. Elsewhere')
        self.assertEqual(drive_table.Verdict.parts(reworded)[1], 'Close it')
        self.assertEqual(str(reworded), 'it is busy, e.g. open. Elsewhere. Close it')


class StoragePageTests(DriveListCase):
    """The drives step's questions are one page in the window."""

    def context(self, **more):
        config = {**FOLDERS, 'photos': {'deploy_immich': True}, **more}
        return SimpleNamespace(config=config, log=lambda line: None)

    def test_the_page_asks_only_what_has_no_answer_yet(self):
        new = self.context().config
        self.assertEqual(
            list(storage.page_fields(new)), ['data_ssd', 'media_hdd', 'photos', 'movies', 'music', 'cloud', 'usb']
        )
        # A kind of files this server does not keep has no line; a saved answer is not asked again.
        partly = {
            **new,
            'media_apps': {'photos': False},
            'storage': {'data_ssd': {'uuid': 'ssd-0001', 'fstype': 'ext4'}},
            'locations': {'music': 'ssd'},
        }
        self.assertEqual(list(storage.page_fields(partly)), ['media_hdd', 'movies', 'cloud', 'usb'])
        done = {
            **partly,
            'storage': {**partly['storage'], 'media_hdd': {'uuid': 'hdd-0001', 'fstype': 'ext4'}},
            'locations': {'music': 'ssd', 'cloud': 'media', 'movies': 'media'},
            'photos': {'external_backup_uuid': 'USB0-0001'},
        }
        self.assertEqual(storage.page_fields(done), {})
        # A server that is set up is not asked where its films are: they stay where they are.
        with mock.patch.object(storage, 'set_up_before', return_value=True):
            self.assertNotIn('movies', storage.page_fields(partly))
        # Nothing to ask, or nobody there: no page.
        for config, at_terminal in ((done, True), (new, False)):
            with mock.patch('sys.stdin.isatty', return_value=at_terminal):
                with storage.storage_page(SimpleNamespace(config=config), INVENTORY):
                    self.assertIsNone(setup_progress.page_shown())

    def test_every_line_is_on_the_page_and_the_windows_answers_are_not_asked_again(self):
        ctx = self.context()
        never = mock.Mock(side_effect=AssertionError('asked in the terminal'))
        said = []
        with mock.patch('sys.stdin.isatty', return_value=True), storage.storage_page(ctx, INVENTORY):
            page = setup_progress.page_shown()
            self.assertEqual((page['form'], page['title']), ('storage', storage.PAGE_TITLE))
            self.assertEqual(
                [(role['key'], role['title'], role['optional']) for role in page['roles']],
                [
                    ('data_ssd', 'Apps drive', False),
                    ('media_hdd', 'Media drive', False),
                    ('usb', 'USB backup drive (optional)', True),
                ],
            )
            # The window says a taken drive by the role's sentence, as it said it from the title before.
            for role in page['roles']:
                title = role['title']
                self.assertIn(role['in_sentence'], (f'the {title}', f'the {title[0].lower()}{title[1:]}'))
            # Each role's drives with why one cannot be it: the capacity is said in numbers.
            ssd = page['roles'][0]
            self.assertTrue(ssd['needs'].startswith('It needs at least 20 GB free (a drive of 23 GB or more). 100 GB'))
            self.assertIn(
                'it is too small, because the apps drive needs a drive of at least 23 GB', ssd['rows'][4]['why']
            )
            self.assertEqual(ssd['rows'][1]['why'], '')
            self.assertEqual([place['key'] for place in page['places']], ['photos', 'movies', 'music', 'cloud'])
            # Backups are a line of their own; files kept beside their backup are told so.
            self.assertEqual(page['roles'][1]['said'], storage.MEDIA_DRIVE_SAID)
            # Each line names the recommended place first, chosen when the page opens: nothing
            # is left for setup to decide unseen. No drive is the apps' yet, so that is the backups'.
            self.assertEqual(
                page['places'][0]['options'][:2],
                [
                    ['media', 'Recommended: media drive'],
                    ['ssd', 'Apps drive'],
                ],
            )
            self.assertEqual(page['places'][0]['recommended'], 'media')
            self.assertEqual(storage.place_options('ssd', [])[0], ['ssd', 'Recommended: apps drive'])
            # The photos always have a copy there; the music only where its backup is switched on.
            music_backup = ctx.config.get('music', {}).get('backup_enabled') is True
            self.assertEqual(
                [bool(place['beside_backup']) for place in page['places']], [True, False, music_backup, False]
            )
            self.assertEqual(storage.backed_up_beside({'music': {'backup_enabled': True}}), ('photos', 'music'))
            self.assertEqual(storage.backed_up_beside({}), ('photos',))
            # The two roles' drives, or a drive of their own: any other drive that could hold them.
            self.assertEqual(
                [option[0] for option in page['places'][0]['options']],
                ['media', 'ssd', 'drive:2', 'drive:3', 'drive:7', 'drive:8'],
            )
            self.assertEqual(
                page['places'][0]['options'][2][1],
                'On a separate drive: 2 · Samsung SSD 870, 500 GB SSD, named "apps"',
            )
            self.assertIn('SMB) cannot be used here yet', page['network'])
            # The window sends every line with the first question's answer.
            setup_progress._page['answers'].update({'data_ssd': '2', 'media_hdd': '3', 'usb': '4', 'photos': 'media'})
            storage.resolve_storage_identity(ctx.config, INVENTORY, True, True, never, said.append)
            self.assertEqual(ctx.config['storage']['data_ssd'], {'uuid': 'ssd-0001', 'fstype': 'ext4'})
            self.assertEqual(ctx.config['storage']['media_hdd'], {'uuid': 'hdd-0001', 'fstype': 'ext4'})
            # A place named by the window is taken as it is ("media"), with no number typed.
            room = {'ssd': 400, 'media': 900}
            self.assertEqual(storage.asked_location(ctx, 'photos', 'ssd', room, False, never), 'media')
            # The page offers drives 2 and 3 as "a separate drive" too (the roles are chosen
            # on the same page). Picked in the window once they are the apps drive and the
            # backups' drive, they are those two drives, never refused with the terminal's "Type
            # a number from 1 to 3".
            setup_progress._page['answers'].update({'photos': 'drive:3', 'movies': 'drive:2', 'music': 'drive:8'})
            asked = []
            with mock.patch.object(storage, 'page_fields', return_value=('photos', 'movies', 'music')):
                places = storage.wished_places(SimpleNamespace(config=ctx.config, log=asked.append), INVENTORY)
            self.assertEqual((places['photos'], places['movies'], places['music']['number']), ('media', 'ssd', 8))
            self.assertFalse([line for line in asked if line.startswith('Type a number')], asked)
            photo_backup.select_external(ctx.config, INVENTORY, never, said.append)
            self.assertEqual(ctx.config['photos']['external_backup_uuid'], 'USB0-0001')
        self.assertIsNone(setup_progress.page_shown())
        self.assertIn(
            'Drive 2 (Samsung SSD 870, 500 GB SSD, named "apps") is the apps drive. Choosing it changes nothing on it.',
            said,
        )

    def test_an_apps_files_can_have_a_drive_of_their_own(self):
        """Any other drive that could hold them is offered beside the two roles' drives: in
        the window by its row ("drive:8"), in the terminal by a number after the two."""
        chosen = {
            'data_ssd': {'uuid': 'ssd-0001', 'fstype': 'ext4'},
            'media_hdd': {'uuid': 'hdd-0001', 'fstype': 'ext4'},
        }
        ctx = self.context(storage=chosen, nextcloud={'enabled': False}, media_apps={'movies': False, 'music': False})
        ctx.persist_config = mock.Mock()
        said = []
        ctx.log = said.append
        with mock.patch.object(storage, 'free_gb', return_value=400):
            # The terminal: 1 and 2 are the two roles' drives, 3 onward the others (rows 7 and 8).
            storage.choose_locations(ctx, lambda prompt='': '4', True, inventory=INVENTORY)
        self.assertIn(
            '  3) a separate drive: drive 7 (Synology LUN, 4.0 TB network disk (iSCSI), named "nas-media")',
            said,
        )
        self.assertEqual(ctx.config['locations'], {'photos': 'd3'})
        self.assertEqual(ctx.config['storage']['d3'], {'uuid': 'nvme-0002', 'fstype': 'xfs'})
        self.assertIn(
            "Immich's photos and videos: on drive 8 (KINGSTON SNV2S250G, 250 GB NVMe SSD), a separate drive",
            said,
        )
        # It is mounted like the two (neko_common.drives_in_use), and is no longer free for another role.
        import neko_common

        self.assertEqual(neko_common.drives_in_use(ctx.config), ['d3'])
        table = self.table(ctx.config)
        self.assertEqual(
            drive_table.verdict(table[7], 'usb', ctx.config),
            "it already holds an app's files (chosen as a drive of their own)",
        )
        # The window names the row; a drive that is one of the roles is that role, not a new name.
        again = self.context(
            storage=dict(chosen), nextcloud={'enabled': False}, media_apps={'movies': False, 'music': False}
        )
        again.persist_config = mock.Mock()
        with mock.patch.object(storage, 'free_gb', return_value=400), storage.storage_page(again, INVENTORY):
            pass
        row = next(row for row in self.table(again.config) if row['uuid'] == 'hdd-0001')
        self.assertEqual(storage.placed_on(again.config, row), 'media')

    def test_none_for_now_is_an_answer_for_the_offline_backup(self):
        """A skipped USB drive is a choice: saved, not asked again by the weekly backup step (which
        would wait as "needs you"), and the weekly copy is left out."""
        ctx = self.context(storage={'data_ssd': {'uuid': 'ssd-0001'}, 'media_hdd': {'uuid': 'hdd-0001'}})
        ctx.persist_config = mock.Mock()
        said = []
        ctx.log = said.append
        with (
            mock.patch('sys.stdin.isatty', return_value=True),
            mock.patch.object(storage, 'inventory_now', return_value=INVENTORY),
            mock.patch('builtins.input', return_value=''),
        ):
            storage.choose_usb(ctx)
            self.assertIs(ctx.config['photos']['external_backup_wanted'], False)
            ctx.persist_config.assert_called_once()
            self.assertTrue(
                any(
                    line.startswith('USB backup drive: none, as you chose, so there is no weekly USB copy')
                    for line in said
                )
            )
            self.assertNotIn('usb', storage.page_fields(ctx.config))
            # Not asked a second time, by this step or by the weekly backup step.
            with mock.patch('builtins.input', side_effect=AssertionError('asked again')):
                storage.choose_usb(ctx)
                step = SimpleNamespace(config=ctx.config, apply=True, log=said.append)
                with (
                    mock.patch('os.geteuid', return_value=0),
                    mock.patch.object(photo_backup, 'switch_off') as off,
                ):
                    result = photo_backup.run(step)
        self.assertEqual(result['status'], 'unavailable')
        self.assertIn('Off, as you chose', result['reason'])
        off.assert_called_once()
        # The dashboard's settings carry the choice (the collector shows the job as switched off).
        from modules import dashboard

        self.assertIn("clean['photos']['external_backup_wanted'] = False", (ROOT / 'modules/dashboard.py').read_text())
        self.assertTrue(callable(dashboard.run))

    def test_nothing_asks_for_a_drives_name_any_more(self):
        import neko_common

        self.assertFalse(hasattr(neko_common, 'confirmed'))
        self.assertFalse(hasattr(drive_table, 'confirm'))
        for name in ('drive_table.py', 'neko_common.py', 'modules/storage.py', 'modules/photo_backup.py'):
            self.assertNotIn('to confirm it is', (ROOT / name).read_text(), name)
        self.assertNotIn('page.confirm', (ROOT / 'setup-gui/setup.js').read_text())


if __name__ == '__main__':
    unittest.main()


class HoldsTests(unittest.TestCase):
    """What a drive's line says it holds is where the settings really put the files: a
    server whose photos and music went to the media drive (its apps drive is small) never
    reads "your apps, your photos and your music" for the apps drive."""

    BASE = {'media_apps': {'photos': True, 'music': True, 'movies': True}, 'nextcloud': {'enabled': False}}

    def test_the_default_places(self):
        self.assertEqual(drive_table.holds(self.BASE, 'data_ssd'), 'your apps, your photos and your music')
        self.assertEqual(drive_table.holds(self.BASE, 'media_hdd'), 'your films and shows and the backups')

    def test_photos_and_music_on_the_media_drive(self):
        config = {**self.BASE, 'locations': {'photos': 'media', 'music': 'media'}}
        self.assertEqual(drive_table.holds(config, 'data_ssd'), 'your apps')
        self.assertEqual(
            drive_table.holds(config, 'media_hdd'),
            'your photos, your music, your films and shows and the backups',
        )

    def test_files_this_server_does_not_keep_are_never_named(self):
        config = {'media_apps': {'photos': False, 'music': False, 'movies': False}, 'nextcloud': {'enabled': False}}
        self.assertEqual(drive_table.holds(config, 'data_ssd'), 'your apps')
        self.assertEqual(drive_table.holds(config, 'media_hdd'), 'the backups')
