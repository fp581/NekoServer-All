"""A new, empty drive prepared by setup (new_drives.py): what the list says of it, that a person
confirms it by name before the approval, that only this run prepares it, and that it is proven
empty again right before the first write. The drives are pictures: no test opens a disk."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import copy
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import drive_table
import empty_drive
import explanations
import new_drives
import setup_progress
import storage_jobs
from modules import capacity, photo_backup, storage
from tests.test_storage_refusals import disk, part, world

TB = 10**12
CONFIG = {
    'data_mount': '/nonexistent/nekoserver-test',
    'media_mount': '/nonexistent/nekoserver-media',
    'external_backup_mount': '/nonexistent/nekoserver-photos',
}
SYSTEM = {
    'name': 'nvme0n1',
    'type': 'disk',
    'size': '512110190592B',
    'model': 'WD SN770',
    'tran': 'nvme',
    'rota': False,
    'children': [{'name': 'nvme0n1p1', 'type': 'part', 'size': '500G', 'fstype': 'ext4', 'uuid': 'root', 'mountpoint': '/'}],
}  # fmt: skip


def shown(name='sdc', size=4 * TB, model='WD Red Plus', tran='sata', **extra):
    """A disk as the drive list reads it (modules/storage.inventory_now)."""
    return {'name': name, 'type': 'disk', 'size': f'{size}B', 'model': model, 'tran': tran, 'rota': True, **extra}


def seen(name='sdc', size=4 * TB, model='WD Red Plus', serial='WD-WX42D617K2L', **extra):
    """The same disk as storage_jobs describes it."""
    return disk(name, size=size, model=model, serial=serial, **{'ro': False, **extra})


def by_id(row):
    return f'ata-{row["model"]}_{row["serial"]}'


NOTED = {
    'by_id': 'ata-WD Red Plus_WD-WX42D617K2L',
    'serial': 'WD-WX42D617K2L',
    'size_bytes': 4 * TB,
    'uuid': '11111111-0000-4000-8000-000000000001',
    'partuuid': '22222222-0000-4000-8000-000000000002',
    'phase': 'format',
}


class DrivesCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / 'state'
        self.lines = []
        for patch in (
            mock.patch.object(storage_jobs, 'STATE', self.state),
            mock.patch.object(storage, 'system_filesystem', return_value=('root', 'ext4')),
            mock.patch.object(storage, 'system_free_gb', return_value=300),
            mock.patch.object(storage, 'device_sub_uuid', return_value=None),
            mock.patch.object(drive_table, 'look_inside', return_value=(None, None)),
            mock.patch.object(drive_table, 'mounted_shares', return_value=[]),
            mock.patch.object(new_drives, 'hours_used', return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for kept in (drive_table.PREPARE_ASKED, drive_table.PREPARE_AHEAD):
            kept.clear()
            self.addCleanup(kept.clear)

    def note(self, **more):
        storage_jobs.write_state(new_drives.NOTE, {**NOTED, **more})

    def looked(self, tops, disks, found=None, config=CONFIG):
        """The list after the closer look; `found`: {disk: what the look says} (None: empty)."""
        found = found or {}
        with (
            mock.patch.object(storage_jobs, 'world_now', return_value=world(*disks)),
            mock.patch.object(empty_drive, 'look', side_effect=lambda row, least: found.get(row['dev'])) as look,
        ):
            inventory = new_drives.looked_at({'blockdevices': tops}, config, self.lines.append)
        self.closely = [call.args[0]['dev'] for call in look.call_args_list]
        return inventory

    def row(self, inventory, number=1, config=CONFIG):
        return drive_table.rows(inventory, config)[number - 1]


class ListTests(DrivesCase):
    def test_a_drive_proven_empty_can_be_the_apps_drive_or_the_media_drive(self):
        inventory = self.looked([shown()], [seen()])
        row = self.row(inventory)
        self.assertEqual(drive_table.words(row), 'WD Red Plus, 4.0 TB HDD, serial number ending 7K2L')
        self.assertEqual(drive_table.state(row, CONFIG), 'new and empty: NekoServer prepares it')
        self.assertEqual(drive_table.how_to(row, CONFIG), 'Can be the apps drive or the media drive.')
        self.assertEqual(drive_table.details(row), 'Details: sdc', 'no ID that is not on the drive yet')
        self.assertEqual(
            self.lines, ['Looking closely at 1 empty drive, to be sure nothing is on it. This can take a minute…']
        )

    def test_it_is_never_the_usb_backup_drive_nor_one_of_an_apps_own(self):
        inventory = self.looked([shown()], [seen()])
        self.assertIs(drive_table.verdict(self.row(inventory), 'usb', CONFIG), drive_table.NEW_FOR_BACKUP)
        self.assertEqual(photo_backup.eligible(CONFIG, inventory), [])
        self.assertEqual(storage.data_drives(CONFIG, inventory), [])

    def test_a_usb_stick_is_not_for_the_apps(self):
        row = self.row(self.looked([shown(tran='usb', rm=True)], [seen(tran='usb')]))
        self.assertEqual(drive_table.verdict(row, 'data_ssd', CONFIG), drive_table.STICK_FOR_APPS)
        self.assertEqual(drive_table.verdict(row, 'media_hdd', CONFIG), '')

    def test_each_reason_not_to_offer_a_bare_drive_is_said_and_it_has_no_role(self):
        codes = [value for name, value in vars(empty_drive).items() if name.isupper() and isinstance(value, str)]
        codes = [code for code in codes if code != empty_drive.CARD_NAME]
        self.assertGreaterEqual(len(codes), 12)
        for code in codes:
            with self.subTest(code):
                row = self.row(self.looked([shown()], [seen()], {'sdc': code}))
                self.assertIsNone(row['new'])
                self.assertEqual(row['uuid'], '')
                for key in drive_table.ROLES:
                    self.assertTrue(drive_table.verdict(row, key, CONFIG))
                self.assertNotIn('{', str(row['problem']))
        self.assertIn('something is written on it', str(self.why({'sdc': empty_drive.WRITTEN})))

    def why(self, found):
        return self.row(self.looked([shown()], [seen()], found))['problem']

    def test_a_drive_that_holds_anything_is_never_looked_at_or_offered(self):
        """A drive as its maker formatted it, one with files, a member of a set, a partition with
        nothing Linux knows, a NAS disk and the system drive: none is opened, none is new."""
        tops = [
            SYSTEM,
            shown('sda', children=[{'name': 'sda1', 'type': 'part', 'size': '1T', 'fstype': 'exfat', 'uuid': 'A-1'}]),
            shown('sdb', fstype='ntfs', uuid='B-1'),
            shown('sdd', fstype='linux_raid_member'),
            shown('sde', children=[{'name': 'sde1', 'type': 'part', 'size': '16M', 'fstype': None}]),
            shown('sdf', tran='iscsi'),
        ]
        inventory = self.looked(tops, [])
        self.assertEqual(self.closely, [])
        self.assertEqual(self.lines, [])
        table = drive_table.rows(inventory, CONFIG)
        self.assertFalse([row for row in table if row['new']])
        self.assertEqual(table[3]['problem'], drive_table.PART_OF_A_SET)
        self.assertEqual(table[4]['problem'], drive_table.ONLY_PARTS)

    def test_a_drive_that_changed_or_that_linux_cannot_describe_is_not_offered(self):
        self.assertEqual(self.row(self.looked([shown()], []))['problem'].why, new_drives.CHANGED[0])
        tops = {'blockdevices': [shown()]}
        with mock.patch.object(storage_jobs, 'world_now', side_effect=OSError('no lsblk')):
            self.assertIs(new_drives.looked_at(tops, CONFIG, self.lines.append), tops)
        self.assertEqual(self.row(tops)['problem'].why, 'it has no filesystem yet')

    def test_a_drive_sold_formatted_says_so_and_what_to_do(self):
        top = shown('sda', tran='usb', children=[{'name': 'sda1', 'type': 'part', 'size': '1T', 'fstype': 'exfat',
                                                  'uuid': 'A-1', 'label': 'My Passport'}])  # fmt: skip
        said = drive_table.how_to(self.row({'blockdevices': [top]}), CONFIG)
        self.assertTrue(said.startswith('Can be the USB backup drive. Many new USB drives are sold like this. '), said)
        self.assertIn('copy its files elsewhere first', said)


class RecommendedTests(DrivesCase):
    def best(self, *pairs):
        inventory = self.looked([top for top, _ in pairs], [row for _, row in pairs if row])
        best = drive_table.recommended(drive_table.rows(inventory, CONFIG), CONFIG)
        return {key: row and row['name'] for key, row in best.items()}

    def test_a_new_drive_is_never_the_choice_enter_takes(self):
        """Nor is the system drive then, where the new one would be better: the person picks."""
        self.assertEqual(
            self.best((SYSTEM, None), (shown(), seen())), {'data_ssd': 'nvme0n1', 'media_hdd': None, 'usb': None}
        )
        old = shown(
            'sda', size=TB, children=[{'name': 'sda1', 'type': 'part', 'size': '900G', 'fstype': 'ext4', 'uuid': 'old'}]
        )
        self.assertEqual(self.best((SYSTEM, None), (old, None), (shown(), seen()))['media_hdd'], 'sda1')
        self.assertEqual(self.best((shown(), seen())), {'data_ssd': None, 'media_hdd': None, 'usb': None})

    def test_enter_alone_stops_and_the_number_takes_it(self):
        inventory = self.looked([shown()], [seen()])
        table = drive_table.rows(inventory, CONFIG)
        with self.assertRaisesRegex(RuntimeError, 'No drive was chosen'):
            drive_table.ask(table, 'data_ssd', CONFIG, lambda prompt: '', self.lines.append)
        row = drive_table.ask(table, 'data_ssd', CONFIG, lambda prompt: '1', self.lines.append)
        self.assertTrue(row['new'])
        self.assertIn('Setup asks you once more before it prepares this drive.', self.lines[-1])


class ConfirmTests(DrivesCase):
    def chosen(self, roles=('media_hdd',), tops=None, disks=None):
        inventory = self.looked(tops or [shown()], disks or [seen()])
        new = self.row(inventory)['new']
        return inventory, {**CONFIG, 'storage': {key: {'uuid': new['uuid'], 'fstype': 'ext4'} for key in roles}}

    def confirm(self, inventory, config, answer):
        self.prompts = []

        def prompt(text):
            self.prompts.append(text)
            self.page = setup_progress.page_shown()
            return answer

        return new_drives.confirmed(config, inventory, self.lines.append, prompt)

    def test_the_person_reads_the_drives_name_and_serial_and_types_yes(self):
        inventory, config = self.chosen()
        self.lines.clear()
        self.assertTrue(self.confirm(inventory, config, 'yes'))
        self.assertEqual(
            self.lines,
            [
                '\n=== A new drive ===',
                'WD Red Plus',
                '4.0 TB HDD, inside the server',
                "Serial number: WD-WX42D617K2L (it is on the drive's label)",
                'NekoServer looked at it and found it empty. When you approve the installation, NekoServer prepares it for '
                f'{drive_table.holds(config, "media_hdd")}. Nothing is written to it before that.',
                'No other drive is changed.',
            ],
        )
        self.assertIn('Prepare this new drive?', self.prompts[0])
        self.assertEqual([c['label'] for c in self.page['choices']], ['Prepare this drive', 'Choose another drive'])
        self.assertEqual(self.page['main'], 'no', 'a key pressed without reading prepares nothing')
        [new] = drive_table.PREPARE_ASKED
        self.assertEqual((new['roles'], new['serial']), (['media_hdd'], 'WD-WX42D617K2L'))

    def test_anything_but_yes_chooses_another_drive(self):
        inventory, config = self.chosen()
        for answer in ('', 'y', 'no', 'ok', '1'):
            self.assertFalse(self.confirm(inventory, config, answer), answer)
            self.assertEqual(drive_table.PREPARE_ASKED, [])

    def test_a_drive_not_chosen_is_not_asked_about(self):
        inventory, _ = self.chosen()
        self.assertTrue(self.confirm(inventory, {**CONFIG, 'storage': {'data_ssd': {'uuid': 'other'}}}, 'no'))
        self.assertEqual((self.prompts, drive_table.PREPARE_ASKED), ([], []))

    def test_one_drive_for_both_roles_is_confirmed_once(self):
        inventory, config = self.chosen(('data_ssd', 'media_hdd'))
        self.assertTrue(self.confirm(inventory, config, 'yes'))
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(drive_table.PREPARE_ASKED[0]['roles'], ['data_ssd', 'media_hdd'])

    def test_two_new_drives_alike_are_told_apart_by_the_serial_number(self):
        inventory, config = self.chosen(
            tops=[shown(), shown('sdd')], disks=[seen(), seen('sdd', serial='WD-OTHER9999')]
        )
        names = [drive_table.words(row) for row in drive_table.rows(inventory, CONFIG)]
        self.assertEqual([name[-4:] for name in names], ['7K2L', '9999'])
        self.assertTrue(self.confirm(inventory, config, 'yes'))
        self.assertIn(new_drives.TWINS, self.lines)
        self.assertIn('I compared the serial number', self.page['choices'][0]['label'])

    def test_a_drive_used_before_says_so(self):
        inventory, config = self.chosen()
        with mock.patch.object(new_drives, 'hours_used', return_value=3200):
            self.confirm(inventory, config, 'yes')
        self.assertIn('It has been in use for 3,200 hours before, but it is empty now.', self.lines)

    def test_the_review_names_the_drive_and_its_room_is_counted(self):
        inventory, config = self.chosen()
        self.assertEqual(explanations.drives_promise(), explanations.NOTHING_FORMATTED)
        self.confirm(inventory, config, 'yes')
        self.assertEqual(
            explanations.drives_promise(),
            'Setup prepares 1 new, empty drive: WD Red Plus, 4.0 TB HDD, serial number ending 7K2L. It formats no other '
            'drive and never deletes your files.',
        )
        lines = storage.ahead_lines({**config, 'photos': {}}, inventory, {})
        self.assertTrue(lines[1].endswith('serial number ending 7K2L). New: NekoServer prepares it'), lines)
        uuid = config['storage']['media_hdd']['uuid']
        self.assertEqual(capacity.free_before_mount(uuid), int(4 * TB * 0.93))

    def test_approved_it_goes_to_this_runs_storage_step_and_never_to_the_settings(self):
        inventory, config = self.chosen()
        self.confirm(inventory, config, 'yes')
        record = copy.deepcopy(config['storage']['media_hdd'])
        new_drives.approved(config)
        self.assertEqual(config['storage'], {'media_hdd': {}})
        self.assertNotIn(record['uuid'], json.dumps(config))
        self.assertEqual(drive_table.PREPARE_ASKED, [])
        self.assertEqual(drive_table.PREPARE_AHEAD[0]['records'], {'media_hdd': record})


class AheadTests(DrivesCase):
    """The storage page of a first install, from the list to the approved settings."""

    def test_an_unattended_run_looks_at_nothing_and_prepares_nothing(self):
        drive_table.PREPARE_ASKED.append({'uuid': 'from an earlier page'})
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=False),
            mock.patch.object(new_drives, 'looked_at', side_effect=AssertionError('looked')),
        ):
            storage.choose_ahead(dict(CONFIG), self.lines.append)
        self.assertEqual((drive_table.PREPARE_ASKED, drive_table.PREPARE_AHEAD), ([], []))

    def test_chosen_confirmed_and_approved(self):
        config = {**CONFIG, 'storage': {}, 'photos': {}}
        answers = iter(['1', '1'])  # the one new drive for both roles
        choose = storage.resolve_storage_identity

        def roles(draft, inventory, **how):
            return choose(draft, inventory, **{**how, 'input_fn': lambda prompt: next(answers)})

        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'inventory_now', return_value={'blockdevices': [shown()]}),
            mock.patch.object(storage_jobs, 'world_now', return_value=world(seen())),
            mock.patch.object(empty_drive, 'look', return_value=None),
            mock.patch.object(storage, 'resolve_storage_identity', side_effect=roles),
            mock.patch.object(storage, 'wished_places', return_value={}),
            mock.patch.object(storage, 'choose_usb'),
            mock.patch.object(storage, 'others_ahead'),
            mock.patch('existing_page.ask', return_value=False),
            mock.patch('builtins.input', return_value='yes'),
        ):
            chosen = storage.choose_ahead(config, self.lines.append)
        self.assertEqual(config['storage'], {}, 'nothing is saved before the approval')
        self.assertEqual(len(drive_table.PREPARE_ASKED), 1)
        storage.keep_ahead(config, chosen)
        self.assertEqual(config['storage'], {'data_ssd': {}, 'media_hdd': {}})
        [new] = drive_table.PREPARE_AHEAD
        self.assertEqual({r['folder'] for r in new['records'].values()}, set(storage.SHARED_FOLDERS.values()))
        self.addCleanup(drive_table.ROLES_AHEAD.clear)
        self.addCleanup(drive_table.ROLES_ASKED.clear)


class Prepared(DrivesCase):
    """The storage step, with the disk's tools faked (storage_jobs.run)."""

    def setUp(self):
        super().setUp()
        self.disk, self.ran, self.fails = seen(), [], {}
        self.new = {
            **{key: NOTED[key] for key in ('by_id', 'serial', 'size_bytes', 'uuid', 'partuuid')},
            'model': 'WD Red Plus',
            'roles': ['media_hdd'],
            'drive': 'WD Red Plus, 4.0 TB HDD',
            'records': {'media_hdd': {'uuid': NOTED['uuid'], 'fstype': 'ext4'}},
        }
        self.looks = []
        self.found = lambda: None  # what the closer look says
        real_open, folder = os.open, Path(self.state).parent / 'by-id'
        folder.mkdir()
        (folder / NOTED['by_id']).symlink_to('/dev/sdc')
        (folder / f'{NOTED["by_id"]}-part1').symlink_to('/dev/sdc1')
        erase = storage_jobs.erase

        def opened(path, *rest, **named):
            return real_open('/dev/null', os.O_RDONLY) if path == '/dev/sdc' else real_open(path, *rest, **named)

        def look(disk_, least):
            self.looks.append(len(self.writes()))
            return self.found()

        for patch in (
            mock.patch.object(storage_jobs, 'run', self.run_tool),
            mock.patch.object(storage_jobs, 'world_now', side_effect=lambda config: world(self.disk)),
            mock.patch.object(storage_jobs, 'by_id_names', return_value={'sdc': [NOTED['by_id']]}),
            mock.patch.object(storage_jobs, 'erase', side_effect=lambda *a, **n: erase(*a, folder=folder, **n)),
            mock.patch.object(storage_jobs, 'device_of', side_effect=lambda name, folder=None: self.device(name)),
            mock.patch.object(storage_jobs.os, 'open', side_effect=opened),
            mock.patch.object(empty_drive, 'look', side_effect=look),
            mock.patch.object(new_drives, 'whole', return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def device(self, name):
        return '/dev/sdc' if name == NOTED['by_id'] and self.disk else None

    def writes(self):
        return [argv[0] for argv in self.ran if argv[0] in ('wipefs', 'sfdisk', 'mkfs.ext4')]

    def run_tool(self, argv, stdin=None, timeout=600):
        self.ran.append(argv)
        if argv[0] in self.fails:
            raise self.fails.pop(argv[0])
        if argv[0] == 'sfdisk':
            self.disk = seen(children=[part('sdc1', partuuid=NOTED['partuuid'])])
        if argv[0] == 'mkfs.ext4':
            made = part('sdc1', partuuid=NOTED['partuuid'], fstype='ext4', uuid=NOTED['uuid'])
            self.disk = seen(children=[made])
        return f'{4 * TB}\n' if argv[0] == 'blockdev' else ''

    def prepare(self):
        new_drives.prepare(self.new, CONFIG, self.lines.append)

    def refused(self):
        with self.assertRaises(RuntimeError) as raised:
            self.prepare()
        return str(raised.exception)

    def test_the_drive_is_proven_empty_right_before_the_first_write_and_then_tried(self):
        self.prepare()
        self.assertEqual(self.writes(), ['sfdisk', 'mkfs.ext4'], 'nothing to wipe on an empty drive')
        self.assertEqual(self.looks, [0])
        [mkfs] = [argv for argv in self.ran if argv[0] == 'mkfs.ext4']
        self.assertEqual(mkfs[2:7], ['-L', 'neko-media', '-U', NOTED['uuid'], '/dev/sdc1'])
        self.assertEqual([argv[0] for argv in self.ran[-2:]], ['mount', 'umount'])
        self.assertEqual(self.lines[-1], 'The new drive (WD Red Plus, 4.0 TB HDD) is ready.')

    def test_a_drive_written_to_since_it_was_chosen_is_left_alone(self):
        for why in (empty_drive.WRITTEN, empty_drive.UNREADABLE, empty_drive.SLOW, empty_drive.IN_USE):
            self.found = lambda why=why: why
            said = self.refused()
            self.assertIn('Setup stopped before it prepared the new drive', said)
            self.assertIn('no longer proven empty', said)
            self.assertIn('Setup wrote nothing to it.', said)
            self.assertEqual(self.writes(), [])
            self.assertIsNone(new_drives.noted(), 'no note of a drive left alone')

    def test_another_disk_in_its_place_is_left_alone(self):
        for other in (seen(serial='WD-OTHER'), seen(size=4 * TB + 512), seen(fstype='ext4', mountpoints=['/media/x'])):
            self.disk = other
            self.assertIn('Setup wrote nothing to it.', self.refused())
            self.assertEqual(self.writes(), [])

    def test_a_disk_changed_during_the_last_look_is_left_alone(self):
        """The look takes a minute: the disk is found again, by name, serial and size, after it."""

        def swapped():
            self.disk = seen(serial='WD-OTHER')

        self.found = swapped
        self.assertIn('Another disk is plugged in where this one was.', self.refused())
        self.assertEqual(self.writes(), [])

    def test_a_drive_unplugged_while_it_is_prepared(self):
        def unplug(*_):
            self.disk = None
            return RuntimeError('mkfs.ext4 failed: Input/output error')

        real = self.run_tool

        def run_tool(argv, **named):
            if argv[0] == 'mkfs.ext4':
                raise unplug()
            return real(argv, **named)

        with mock.patch.object(storage_jobs, 'run', run_tool):
            self.assertIn('stopped answering while NekoServer prepared it', self.refused())
        self.assertIsNotNone(new_drives.noted(), 'its note is kept, to finish it')

    def test_tried_again_it_finishes_what_it_had_begun(self):
        self.fails['mkfs.ext4'] = RuntimeError('mkfs.ext4 failed: x')
        self.assertIn('Try this step again.', self.refused())
        self.found = lambda: empty_drive.DIVIDED  # it holds its own partition now
        self.prepare()
        self.assertEqual(self.writes(), ['sfdisk', 'mkfs.ext4', 'sfdisk', 'mkfs.ext4'])

    def test_tried_again_a_whole_filesystem_is_not_made_twice(self):
        self.fails['mount'] = RuntimeError('mount failed: x')
        self.refused()
        self.prepare()
        self.assertEqual(self.writes(), ['sfdisk', 'mkfs.ext4'])

    def test_a_partition_of_someone_else_is_never_finished(self):
        for children in (
            [part('sdc1', partuuid='someone-elses')],
            [part('sdc1', partuuid=NOTED['partuuid']), part('sdc2', partuuid='x')],
            [part('sdc1', partuuid=NOTED['partuuid'], fstype='xfs', uuid='y')],
        ):
            self.disk = seen(children=children)
            self.found = lambda: empty_drive.DIVIDED
            self.assertIn('no longer proven empty', self.refused())
            self.assertEqual(self.writes(), [])

    def test_the_step_names_the_drive_in_the_settings_once_it_is_ready(self):
        config = {**CONFIG, 'storage': {'media_hdd': {}}}
        saved = []
        context = SimpleNamespace(
            config=config,
            config_path=None,
            log=self.lines.append,
            persist_config=lambda: saved.append(copy.deepcopy(config['storage'])),
        )
        self.assertFalse(storage.prepare_new_drives(context))
        drive_table.PREPARE_AHEAD.append(self.new)
        self.fails['sfdisk'] = RuntimeError('sfdisk failed: x')
        with self.assertRaises(RuntimeError):
            storage.prepare_new_drives(context)
        self.assertEqual((saved, len(drive_table.PREPARE_AHEAD)), ([], 1))
        self.assertTrue(storage.prepare_new_drives(context))
        self.assertEqual(saved, [{'media_hdd': {'uuid': NOTED['uuid'], 'fstype': 'ext4'}}])
        self.assertEqual(drive_table.PREPARE_AHEAD, [])
        self.assertIsNone(new_drives.noted())


class NoteTests(DrivesCase):
    """Setup run again after a power cut, or Ctrl+C, while it prepared a drive."""

    def shown_again(self, *children, note=None, **extra):
        self.note(**(note or {}))
        kids = [{'name': c['name'], 'type': 'part', 'size': '3T', 'fstype': c.get('fstype'), 'uuid': c.get('uuid')}
                for c in children]  # fmt: skip
        return self.row(self.looked([shown(children=kids)], [seen(children=list(children), **extra)]))

    def test_its_own_partition_without_a_filesystem_can_be_finished(self):
        row = self.shown_again(part('sdc1', partuuid=NOTED['partuuid']))
        self.assertEqual(drive_table.state(row, CONFIG), drive_table.BEGUN)
        self.assertEqual((row['new']['uuid'], row['new']['begun']), (NOTED['uuid'], True))
        config = {**CONFIG, 'storage': {'media_hdd': {'uuid': NOTED['uuid']}}}
        inventory = {'blockdevices': [{**shown(), 'uuid': NOTED['uuid'], 'fstype': 'ext4', 'new': row['new']}]}
        prompts = []
        new_drives.confirmed(config, inventory, self.lines.append, lambda text: prompts.append(text) or 'yes')
        self.assertIn('Finish preparing this drive?', prompts[0])

    def test_only_the_noted_partition_of_the_noted_disk(self):
        own = part('sdc1', partuuid=NOTED['partuuid'])
        for name, row in {
            'another partition': self.shown_again(part('sdc1', partuuid='other')),
            'one more partition': self.shown_again(own, part('sdc2')),
            'another disk': self.shown_again(own, note={'serial': 'WD-OTHER'}),
            'another size': self.shown_again(own, note={'size_bytes': 5}),
            'in use': self.shown_again(part('sdc1', partuuid=NOTED['partuuid'], mountpoints=['/media/x'])),
        }.items():
            with self.subTest(name):
                self.assertIsNone(row['new'])
                self.assertEqual(row['problem'], drive_table.ONLY_PARTS)

    def test_a_filesystem_it_had_made_is_used_as_it_is_when_it_is_whole(self):
        made = part('sdc1', partuuid=NOTED['partuuid'], fstype='ext4', uuid=NOTED['uuid'], size=4 * TB)
        with mock.patch.object(empty_drive, 'answer', return_value=(0, '')) as asked:
            row = self.shown_again(made)
        asked.assert_called_once_with(['e2fsck', '-n', '/dev/sdc1'])
        self.assertIsNone(row['new'])
        self.assertEqual(drive_table.verdict(row, 'media_hdd', CONFIG), '')
        with mock.patch.object(empty_drive, 'answer', return_value=(4, '')):
            row = self.shown_again(made)
        self.assertEqual(row['problem'].why, new_drives.UNFINISHED[0])

    def test_the_note_goes_once_the_settings_name_the_drive(self):
        self.note()
        new_drives.forget_used({'storage': {'media_hdd': {'uuid': 'other'}, 'data_ssd': {}}})
        self.assertIsNotNone(new_drives.noted())
        new_drives.forget_used({'storage': {'media_hdd': {'uuid': NOTED['uuid']}}})
        self.assertIsNone(new_drives.noted())

    def test_a_damaged_note_is_none(self):
        for less in ({'uuid': ''}, {'partuuid': None}, {'serial': ''}):
            self.note(**less)
            self.assertIsNone(new_drives.noted())


class HoursTests(unittest.TestCase):
    def test_the_drives_own_clock_or_nothing(self):
        for said, hours in (('{"power_on_time": {"hours": 31}}', 31), ('{}', None), ('', None), ('[]', None)):
            with (
                mock.patch('shutil.which', return_value='/usr/bin/smartctl'),
                mock.patch.object(empty_drive, 'answer', return_value=(4, said)),
            ):
                self.assertEqual(new_drives.hours_used('/dev/sdc'), hours)


class TextTests(unittest.TestCase):
    def test_no_text_says_that_setup_never_formats_a_drive_at_all(self):
        """The old promise, in every guide and every word of setup. What is still true (a card, a
        NAS disk, the uninstaller, a drive with something on it) is said with its own words."""
        old = re.compile(
            r'[Ss]etup \**never (formats|formats or wipes) (a drive|one)\b(?! that has)|storage step never formats',
        )
        files = [*ROOT.glob('*.md'), ROOT.parent / 'README.md', *ROOT.glob('*.py'), *(ROOT / 'modules').glob('*.py')]
        files += [*(ROOT / 'setup-gui').glob('*.js'), *(ROOT / 'dashboard').glob('*.js')]
        found = [f'{file.name}: {hit.group()}' for file in files for hit in old.finditer(file.read_text())]
        self.assertEqual(found, [])

    def test_only_the_erase_writes_to_a_disk(self):
        for file in ('empty_drive.py', 'new_drives.py'):
            source = (ROOT / file).read_text()
            for tool in ("'mkfs", "'sfdisk", "'--all'", "'parted", "'sgdisk", "'dd'"):
                self.assertNotIn(tool, source, file)


if __name__ == '__main__':
    unittest.main()
