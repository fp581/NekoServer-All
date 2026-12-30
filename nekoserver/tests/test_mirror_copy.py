"""Add protection by a move to the new drive first (mirror_copy.py): the order of its steps, what
must be true before the old drive is erased, and what every cut leaves.

On the stand-in server of test_mirror_make.py: no disk is touched here. The real programs, with the
power failing before every step, run in tests/loop_mirror_copy.py; migrate.py's own move has its
tests in test_migrate.py."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import mirror_add  # noqa: E402
import mirror_copy  # noqa: E402
import mirror_make  # noqa: E402
import storage_jobs  # noqa: E402
from mirror_copy import ERASING, LEFT, MOVED, WHOLE  # noqa: E402
from tests.test_mirror_make import MEDIA, NEW, OLD, TB, Server, holds, new_disk, old_disk  # noqa: E402
from tests.test_storage_refusals import disk, part, world  # noqa: E402

USED = TB
MD_UUID = 'aaaa:bbbb:cccc:dddd'
MIB = 2**20


class Moving:
    """migrate.py's move as mirror_copy.Moves gives it. `ends`: what each try leaves ('moved', 'as
    before' or 'waits')."""

    def __init__(self, server, ends='moved'):
        self.server, self.ends, self.waits = server, ends, False
        self.stopped_by, self.last_said, self.problem = None, 'The move stopped.', None
        self.target = None

    def onto(self, uuid):
        self.server.asked.append('move')
        self.target = {'uuid': uuid, 'fstype': 'ext4', 'previous_drive': dict(self.server.record)}
        self.finish()

    def back(self):
        self.server.asked.append('move back')
        now = {k: v for k, v in self.server.record.items() if k != 'previous_drive'}
        self.target = {**self.server.record['previous_drive'], 'previous_drive': now}
        self.finish()

    def finish(self):
        self.waits = self.ends == 'waits'
        if self.ends == 'moved' and self.target:
            self.server.record = self.target
            self.server.at = '/dev/md127' if self.server.record['uuid'] != MEDIA else '/dev/sda1'

    def unfinished(self):
        return self.waits

    def media(self):
        return self.server.record

    def forget_old(self):
        self.server.asked.append('forget the old drive')
        self.server.record.pop('previous_drive', None)

    def server_problem(self):
        self.server.asked.append('check the server')
        return self.problem

    def step(self):
        return 'copy_drive', True

    def copied(self):
        return USED // 2


class CopyServer(Server):
    """The media drive sda is full to its end; the array is made on the new drive, sdc."""

    def __init__(self, root):
        super().__init__(root, spare=0)
        self.record = {'uuid': MEDIA, 'fstype': 'ext4'}
        self.moves = Moving(self)
        self.erased, self.partuuid, self.let_go = [], None, 0
        self.erase_stops = None
        (self.root / 'state').mkdir()
        self.protection = mirror_copy.Protection(self.root / 'state')

    def answer(self, argv, said):
        if said.startswith('mdadm --detail --export'):
            return 0, f'MD_LEVEL=raid1\nMD_UUID={MD_UUID}\n'
        if argv[0] == 'lsblk':
            return 0, f'{self.partuuid}\n'
        if said.startswith('mdadm --grow'):
            self.makes_array(2, sdc1='in_sync', sda1='recovering')
            return 0, ''
        return super().answer(argv, said)

    def erase(self, by_id, serial, size_bytes, **layout):
        self.asked.append(f'erase {by_id} as {layout["layout"]}')
        self.erased.append(layout)
        if self.erase_refused:
            raise storage_jobs.Refused('busy', self.erase_refused)
        if layout['layout'] == 'mirror_member':
            return '/dev/sda1'
        self.partuuid = layout['partuuid']
        self.makes_array(1, sdc1='in_sync')
        if self.erase_stops:
            raise RuntimeError(self.erase_stops)
        return '/dev/sdc1'

    def filled(self):
        self.makes_array(2, sda1='in_sync', sdc1='in_sync')

    def context(self):
        ctx = super().context()
        ctx.media.record, ctx.media.used = self.record, lambda: USED
        ctx.media.identity = lambda: (self.record['uuid'], 'ext4', '') if self.at else None
        ctx.protection, ctx.moves = self.protection, self.moves
        ctx.let_go = lambda: setattr(self, 'let_go', self.let_go + 1)
        return ctx

    def pull_out(self, name):
        for link in (self.dev / 'disk/by-id').glob(f'{name}*'):
            link.unlink()


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.made = Path(tmp.name), 0

    def server(self):
        self.made += 1
        root = self.root / str(self.made)
        root.mkdir()
        return CopyServer(root)

    def seen(self, server, *disks):
        """(lsblk's rows, storage_jobs.describe's rows), with the drives the settings name."""
        named = storage_jobs.settings_uuids({'storage': {'media_hdd': server.record, 'data_ssd': {'uuid': 'apps-1'}}})
        shown = dict(world(*disks), named=named)
        return shown['lsblk'], storage_jobs.describe(shown)

    def protect(self, server, *disks):
        tree, rows = self.seen(server, *(disks or (old_disk(), new_disk())))
        chosen = next(row for row in rows if row['dev'] == 'sdc')
        return mirror_make.run_job(chosen, server.context(), tree, rows)

    def moved(self):
        """A server half done: the files on the new drive, the old one as it was."""
        server = self.server()
        self.assertEqual(self.protect(server)['state'], 'done')
        server.asked.clear()
        server.journals.clear()
        return server

    def closed_old(self, **more):
        return disk('sda', serial='S-OLD', size=4 * TB, children=[part('sda1', fstype='ext4', uuid=MEDIA, **more)])

    def in_use(self, server):
        md = {**holds('md127', 'ext4', server.record['uuid'], '/media'), 'type': 'raid1', 'path': '/dev/md127'}
        member = {**part('sdc1', fstype='linux_raid_member', uuid='array'), 'children': [md]}
        return disk('sdc', serial='S-NEW', size=4 * TB, children=[member])

    def half(self, server, old=None):
        _tree, rows = self.seen(server, old or self.closed_old(), self.in_use(server))
        return mirror_copy.half_done(server.context(), rows)

    def join(self, server, old=None):
        _tree, rows = self.seen(server, old or self.closed_old())
        server.sleep = lambda seconds: server.filled()
        return mirror_copy.second_yes(rows[0], server.context())


class MoveTests(Case):
    def test_the_new_drive_is_erased_and_the_files_moved_to_it_and_the_old_drive_is_left_alone(self):
        server = self.server()
        ended = self.protect(server)
        self.assertEqual((ended['state'], ended['message']), ('done', mirror_copy.MOVED_WORDS))
        self.assertEqual(server.did('erase'), [f'erase {NEW} as mirror_first'])
        self.assertLess(server.asked.index(f'erase {NEW} as mirror_first'), server.asked.index('move'))
        self.assertEqual(server.journals, [('erase', False), ('move', True)])
        self.assertEqual(server.journal, {})
        self.assertEqual([said for said in server.asked if '/dev/sda1' in said and 'mdadm' in said], [])

    def test_the_mirror_is_no_bigger_than_either_drive_can_hold(self):
        for size in (4 * TB, 3 * TB, 8 * TB):
            server = self.server()
            self.protect(server, old_disk(), new_disk(size))
            (layout,) = server.erased
            smaller = min(size, 4 * TB)
            self.assertLessEqual(layout['array_size'], smaller - storage_jobs.SPARE_END)
            self.assertGreater(layout['array_size'], smaller - storage_jobs.SPARE_END - MIB)
            # Its partition, copied onto the old drive, leaves room for both partition tables.
            self.assertLess(layout['part_size'] + storage_jobs.TABLE_ROOM, smaller)
            self.assertEqual(layout['part_size'] - layout['array_size'], mirror_add.END_ROOM)

    def test_what_is_remembered_names_both_drives_and_the_array(self):
        server = self.moved()
        record = server.protection.read()
        self.assertEqual((record['way'], record['step'], record['array_uuid']), ('copy', MOVED, MD_UUID))
        self.assertEqual(
            (record['old']['by_id'], record['old']['serial'], record['old']['uuid']), (OLD, 'S-OLD', MEDIA)
        )
        self.assertEqual(record['old']['size_bytes'], 4 * TB)
        self.assertEqual((record['new']['by_id'], record['new']['uuid']), (NEW, server.record['uuid']))
        self.assertGreaterEqual(record['copied_at'], record['started_at'])
        self.assertIsNone(record['joined_at'])

    def test_a_drive_too_full_for_the_mirror_says_how_much_to_delete(self):
        server = self.server()
        tree, rows = self.seen(server, old_disk(), new_disk())
        ctx = server.context()
        ctx.media.used = lambda: 39 * TB // 10
        shown = mirror_make.offer(ctx, tree, rows)
        self.assertIsNone(shown['way'])
        self.assertIn('Delete or move at least 90.6 GB', shown['why_not'])

    def test_a_new_drive_smaller_than_the_old_one_is_enough_for_the_files(self):
        server = self.server()
        tree, rows = self.seen(server, old_disk(), new_disk(2 * TB))
        offer = mirror_make.offer(server.context(), tree, rows)
        self.assertEqual((offer['way'], offer['disks'][0]['ok']), ('copy', True))
        tree, rows = self.seen(server, old_disk(), new_disk(TB))
        self.assertIn('too small', mirror_make.offer(server.context(), tree, rows)['disks'][0]['words'])

    def test_the_times_said_before_the_start(self):
        server = self.server()
        tree, rows = self.seen(server, old_disk(), new_disk())
        offer = mirror_make.offer(server.context(), tree, rows)
        said = offer['copy']
        self.assertAlmostEqual(offer['seconds'] / 3600, 1.85, 1)
        # Every file is compared with the apps paused, so the pause is as long as reading a drive.
        self.assertEqual(said['pause_seconds'], offer['seconds'] + mirror_copy.PAUSE_EXTRA)
        self.assertAlmostEqual(said['join_seconds'] / 3600, 7.4, 1)
        self.assertEqual((said['bytes'], said['long']), (USED, False))
        big = mirror_make.Survey(mirror_make.COPY, None, seconds=12 * 3600, disk_size=8 * TB)
        self.assertTrue(mirror_copy.times(big)['long'])

    def test_a_disk_with_other_files_beside_the_media_is_never_started(self):
        others = old_disk()
        others['children'].append(part('sda2', fstype='ntfs', uuid='other', size=TB))
        server = self.server()
        self.assertEqual(self.protect(server, others, new_disk())['message'], mirror_make.why_words('not_alone'))
        self.assertEqual(server.did('erase'), [])
        small = old_disk()
        small['children'].append(part('sda2', fstype='vfat', uuid='efi', size=512 * MIB))
        self.assertEqual(self.protect(self.server(), small, new_disk())['state'], 'done')


class MoveStoppedTests(Case):
    """Whatever stops the move, the old drive is in use and the new one can be chosen again."""

    def stopped(self, server, message):
        ended = self.protect(server)
        self.assertEqual((ended['state'], ended['message']), ('failed', message))
        self.assertEqual(server.record['uuid'], MEDIA)
        self.assertEqual(server.journal, {})
        return ended

    def freed(self, server):
        self.assertIsNone(server.array())
        self.assertFalse(server.notes)
        self.assertEqual(server.did('mdadm --zero-superblock'), ['mdadm --zero-superblock /dev/sdc1'])
        self.assertIsNone(server.protection.read())

    def test_a_drive_that_reads_back_wrong_goes_back_to_the_shop(self):
        server = self.server()
        server.moves.ends, server.moves.stopped_by = 'as before', migrate.NotTheSame('2 files are not the same')
        self.stopped(server, mirror_copy.NEW_DAMAGED)
        self.freed(server)

    def test_another_reason_is_said_as_the_technical_detail(self):
        server = self.server()
        server.moves.ends, server.moves.stopped_by = 'as before', RuntimeError('a backup is still running')
        self.assertIn('a backup is still running', self.stopped(server, mirror_copy.NOT_MOVED)['advice'])
        self.freed(server)

    def test_a_drive_that_cannot_be_prepared_is_freed(self):
        server = self.server()
        server.erase_stops = 'mkfs.ext4 failed: no room'
        self.assertIn('no room', self.stopped(server, mirror_copy.NOT_PREPARED)['advice'])
        self.assertEqual(server.did('move'), [])
        self.freed(server)

    def test_a_drive_refused_by_the_erase_changes_nothing(self):
        server = self.server()
        server.erase_refused = 'Linux is using the disk right now.'
        self.stopped(server, 'Linux is using the disk right now.')
        self.assertEqual(server.did('move') + server.did('mdadm'), [])

    def test_a_drive_pulled_out_is_freed_once_it_is_connected_again(self):
        server = self.server()
        server.moves.ends = 'as before'
        real = server.moves.onto
        server.moves.onto = lambda uuid: (real(uuid), server.pull_out(NEW))
        self.stopped(server, mirror_copy.NEW_GONE)
        self.assertEqual(server.did('mdadm --stop'), ['mdadm --stop /dev/md127'], 'Linux kept its array')
        self.assertEqual(server.protection.read()['step'], LEFT)
        mirror_copy.tidied(server.context())
        self.assertEqual(server.protection.read()['step'], LEFT, 'not connected yet')
        for suffix, number in (('', ''), ('-part1', '1')):
            (server.dev / 'disk/by-id' / (NEW + suffix)).symlink_to(f'../../sdc{number}')
        server.makes_array(1, sdc1='in_sync')
        server.asked.clear()
        mirror_copy.tidied(server.context())
        self.freed(server)

    def test_only_the_partition_this_change_made_is_taken_apart(self):
        server = self.moved()
        record = server.protection.read()
        server.partuuid = 'another-partition'
        self.assertTrue(mirror_copy.taken_apart(record, server.context()))
        server.partuuid = record['new']['partuuid']
        server.filled()
        self.assertTrue(mirror_copy.taken_apart(record, server.context()))
        self.assertEqual(server.did('mdadm --stop') + server.did('mdadm --zero'), [])

    def test_a_move_neither_done_nor_undone_keeps_its_note_for_retry(self):
        server = self.server()
        server.moves.ends = 'waits'
        ended = self.protect(server)
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_copy.MOVE_WAITS))
        self.assertEqual((server.journal['phase'], server.journal['committed']), ('move', True))
        self.assertIsNotNone(server.array())


class SecondYesTests(Case):
    """The old drive is erased only when everything the design asks for is true."""

    def kept(self, server, message=None, old=None):
        ended = self.join(server, old)
        self.assertEqual((ended['state'], ended['promise']), ('failed', 'nothing_erased'), ended)
        if message:
            self.assertEqual(ended['message'], message)
        self.assertEqual(server.did('erase'), [])
        self.assertEqual(server.journals, [])
        return ended

    def test_it_is_erased_laid_out_like_the_new_one_and_joins(self):
        server = self.moved()
        ended = self.join(server)
        self.assertEqual((ended['state'], ended['message']), ('done', mirror_make.DONE))
        order = ['check the server', 'smartctl --json --health /dev/sdc', f'erase {OLD} as mirror_member']
        order += [
            'forget the old drive',
            'mdadm /dev/md127 --add /dev/sda1',
            'mdadm --grow /dev/md127 --raid-devices=2',
        ]
        at = [server.asked.index(step) for step in order]
        self.assertEqual(at, sorted(at), server.asked)
        layout = server.erased[-1]
        self.assertEqual((layout['like'], layout['released']), ('/dev/sdc1', MEDIA))
        self.assertEqual(server.journals, [('erase', False), ('copy', True)])
        self.assertEqual((server.journal, server.let_go), ({}, 1))
        record = server.protection.read()
        self.assertEqual(record['step'], WHOLE)
        self.assertIsNotNone(record['joined_at'])
        self.assertNotIn('previous_drive', server.record)

    def test_without_its_own_record_no_old_drive_is_erased(self):
        server = self.moved()
        server.protection.gone()
        self.kept(server, mirror_copy.NOTHING_HALF_DONE)

    def test_a_record_of_other_drives_than_the_settings_name_is_worth_nothing(self):
        server = self.moved()
        server.record['uuid'] = 'moved-again'
        self.kept(server, mirror_copy.NOTHING_HALF_DONE)
        server = self.moved()
        server.record['previous_drive']['uuid'] = 'another-old-one'
        self.kept(server, mirror_copy.NOTHING_HALF_DONE)

    def test_another_drive_or_another_filesystem_is_kept(self):
        for old in (
            {**self.closed_old(), 'serial': 'S-ELSE'},
            {**self.closed_old(), 'size': 3 * TB},
        ):
            self.kept(self.moved(), mirror_copy.OLD_AWAY, old)
        self.kept(self.moved(), mirror_copy.OLD_CHANGED, self.closed_old() | {'children': []})
        others = self.closed_old()
        others['children'].append(part('sda2', fstype='ext4', uuid='other', size=TB))
        self.kept(self.moved(), mirror_copy.OLD_CHANGED, others)

    def test_an_old_drive_in_use_is_kept(self):
        self.kept(self.moved(), 'It is in use: your server has something on it open.', old_disk())

    def test_the_media_drive_must_be_open_from_the_array_the_move_made(self):
        def closed(server):
            server.at = None

        def another_source(server):
            server.at = '/dev/sdd1'

        def another_array(server):
            server.says['mdadm --detail --export'] = (0, 'MD_UUID=1:2:3:4\n')

        def no_array(server):
            shutil.rmtree(server.sys)

        for spoil in (closed, another_source, another_array, no_array):
            with self.subTest(spoil=spoil.__name__):
                server = self.moved()
                spoil(server)
                self.kept(server, mirror_copy.NOT_FROM_NEW)

    def test_a_server_that_does_not_pass_its_check_keeps_it(self):
        server = self.moved()
        server.moves.problem = 'the dashboard does not answer'
        self.assertIn('the dashboard does not answer', self.kept(server, mirror_copy.SERVER_NOT_WELL)['advice'])

    def test_a_new_drive_with_bad_health_or_a_failed_test_keeps_it(self):
        def test_log(value):
            return 0, json.dumps({'ata_smart_data': {'self_test': {'status': {'value': value}}}})

        taken = {'smartctl --test=short /dev/sdc': (0, '')}
        for says, message in (
            (
                {'smartctl --json --health /dev/sdc': (8, '{"smart_status": {"passed": false}}')},
                mirror_copy.IN_USE_DAMAGED,
            ),
            ({**taken, 'smartctl --json --cap': test_log(0x70)}, mirror_copy.IN_USE_DAMAGED),
            ({**taken, 'smartctl --json --cap': test_log(0x20)}, mirror_copy.IN_USE_UNTESTED),
        ):
            server = self.moved()
            server.says = says
            self.kept(server, message)

    def test_a_drive_the_erase_refuses_leaves_everything_as_it_was(self):
        server = self.moved()
        server.erase_refused = 'Linux is using the disk right now.'
        ended = self.join(server)
        self.assertEqual(ended['message'], 'Linux is using the disk right now.')
        self.assertEqual((server.journal, server.did('mdadm /dev/md127')), ({}, []))
        self.assertTrue(self.half(server)['can_go_back'])

    def test_one_the_mirror_does_not_take_is_offered_again(self):
        server = self.moved()
        server.says = {'mdadm /dev/md127 --add': (1, 'mdadm: cannot add')}
        ended = self.join(server)
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_copy.OLD_DRIVE.not_taken))
        blank = disk('sda', serial='S-OLD', size=4 * TB)
        self.assertIsNone(self.half(server, blank)['why_not'])
        self.assertFalse(self.half(server, blank)['can_go_back'])

    def test_one_that_fails_while_it_is_filled_goes_to_the_mirrors_own_card(self):
        server = self.moved()
        _tree, rows = self.seen(server, self.closed_old())
        server.sleep = lambda seconds: server.makes_array(2, sdc1='in_sync', sda1='faulty')
        ended = mirror_copy.second_yes(rows[0], server.context())
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_copy.OLD_DRIVE.gone))
        self.assertIsNone(server.protection.read())

    def test_no_other_caller_of_the_erase_lets_go_of_a_drive_the_files_were_moved_off(self):
        _tree, rows = self.seen(self.moved(), self.closed_old())
        self.assertEqual(storage_jobs.refusal(rows[0], 0)['code'], 'migrate_old')
        self.assertEqual(storage_jobs.refusal(rows[0], 0, released='another')['code'], 'migrate_old')
        self.assertIsNone(storage_jobs.refusal(rows[0], 0, released=MEDIA))
        root = Path(mirror_copy.__file__).parent
        naming = {p.name for p in root.glob('*.py') if 'released=' in p.read_text()}
        self.assertEqual(naming, {'mirror_copy.py', 'storage_jobs.py'})


class HalfDoneTests(Case):
    """What the page shows between the steps."""

    def test_the_old_drive_can_join_or_be_used_again(self):
        half = self.half(self.moved())
        self.assertEqual((half['by_id'], half['why_not'], half['can_go_back']), (OLD, None, True))
        self.assertAlmostEqual(half['seconds'] / 3600, 7.4, 1)

    def test_nothing_is_half_done_before_the_move_or_after_the_end(self):
        self.assertIsNone(self.half(self.server()))
        server = self.moved()
        server.filled()  # another drive became the second one
        self.assertIsNone(self.half(server))
        server = self.moved()
        self.join(server)
        self.assertIsNone(self.half(server))

    def test_a_drive_that_is_away_is_said(self):
        server = self.moved()
        _tree, rows = self.seen(server, self.in_use(server))
        half = mirror_copy.half_done(server.context(), rows)
        self.assertEqual((half['why_not'], half['can_go_back']), (mirror_copy.OLD_AWAY, False))
        shutil.rmtree(server.sys)
        half = self.half(server)
        self.assertEqual((half['why_not'], half['can_go_back']), (mirror_copy.NEW_AWAY, True))

    def test_the_offer_holds_it_beside_the_drives_that_can_join_instead(self):
        server = self.moved()
        third = disk('sdd', serial='S-THIRD', size=4 * TB)
        tree, rows = self.seen(server, self.closed_old(), self.in_use(server), third)
        shown = mirror_make.offer(server.context(), tree, rows)
        self.assertEqual((shown['way'], shown['half']['by_id']), (mirror_make.JOIN, OLD))
        usable = {row['by_id'] for row in shown['disks'] if row['ok']}
        self.assertEqual(usable, {'ata-WDC WD40EFRX_S-THIRD'})


class BackTests(Case):
    def test_the_old_drive_is_in_use_again_and_nothing_is_erased(self):
        server = self.moved()
        ended = mirror_copy.gone_back(server.context())
        self.assertEqual((ended['state'], ended['message']), ('done', mirror_copy.BACK_WORDS))
        self.assertEqual((server.record['uuid'], server.at), (MEDIA, '/dev/sda1'))
        self.assertIsNone(server.protection.read())
        self.assertEqual(server.did('erase') + server.did('mdadm'), [])
        self.assertEqual((server.journals, server.journal), ([('move', True)], {}))

    def test_one_that_does_not_work_leaves_the_new_drive_in_use(self):
        server = self.moved()
        server.moves.ends = 'as before'
        self.assertEqual(mirror_copy.gone_back(server.context())['message'], mirror_copy.NOT_BACK)
        self.assertEqual(server.protection.read()['step'], MOVED)

    def test_without_a_move_there_is_nothing_to_go_back_to(self):
        ended = mirror_copy.gone_back(self.server().context())
        self.assertEqual((ended['message'], ended['promise']), (mirror_copy.NOTHING_HALF_DONE, 'nothing_changed'))

    def test_one_that_waits_is_finished_by_retry(self):
        server = self.moved()
        server.moves.ends = 'waits'
        self.assertEqual(mirror_copy.gone_back(server.context())['message'], mirror_copy.BACK_WAITS)
        server.moves.ends = 'moved'
        ended = mirror_make.finish(server.journal, server.context())
        self.assertEqual((ended['state'], server.record['uuid']), ('done', MEDIA))


class CutTests(Case):
    """The power failing at each phase of each job's journal."""

    def cut_in_the_move(self, ends):
        server = self.server()
        server.moves.ends = 'waits'
        self.protect(server)
        server.moves.ends = ends
        return server

    def test_while_the_new_drive_is_erased(self):
        server = self.server()
        with (
            mock.patch.object(mirror_add, 'erased_member', side_effect=KeyboardInterrupt),
            self.assertRaises(BaseException),
        ):
            self.protect(server)
        self.assertEqual((server.journal['phase'], server.journal['committed']), ('erase', False))
        server.partuuid = server.journal['undo']['partuuid']
        server.makes_array(1, sdc1='in_sync')
        self.assertEqual(mirror_make.resume(server.journal, server.context())['state'], 'undone')
        self.assertEqual((server.array(), server.notes, server.journal), (None, False, {}))
        self.assertEqual(server.did('move'), [])

    def test_in_the_move_before_its_switch(self):
        server = self.cut_in_the_move('as before')
        ended = mirror_make.finish(server.journal, server.context())
        self.assertEqual((ended['state'], ended['message']), ('undone', mirror_make.UNDONE_ERASED))
        self.assertEqual((server.array(), server.record['uuid'], server.journal), (None, MEDIA, {}))

    def test_in_the_move_after_its_switch(self):
        server = self.cut_in_the_move('moved')
        self.assertEqual(mirror_make.finish(server.journal, server.context())['message'], mirror_copy.MOVED_WORDS)
        self.assertEqual(server.protection.read()['step'], MOVED)
        self.assertIsNotNone(server.array())

    def test_while_the_old_drive_is_erased_it_is_not_repeated_but_offered(self):
        server = self.moved()
        with (
            mock.patch.object(mirror_add, 'erased_member', side_effect=KeyboardInterrupt),
            self.assertRaises(BaseException),
        ):
            self.join(server)
        self.assertEqual((server.journal['phase'], server.journal['committed']), ('erase', False))
        server.asked.clear()
        ended = mirror_copy.join_undone(server.context())
        self.assertEqual((ended['state'], server.journal, server.asked), ('undone', {}, []))
        self.assertEqual(server.protection.read()['step'], ERASING)
        # Blank now, or still whole: the page offers the step again, and it works.
        for old in (disk('sda', serial='S-OLD', size=4 * TB), self.closed_old()):
            self.assertIsNone(self.half(server, old)['why_not'])
        self.assertEqual(self.join(server, disk('sda', serial='S-OLD', size=4 * TB))['state'], 'done')

    def test_a_drive_given_other_files_since_is_not_erased(self):
        server = self.moved()
        server.protection.write(step=ERASING)
        other = disk('sda', serial='S-OLD', size=4 * TB, children=[part('sda1', fstype='exfat', uuid='holiday')])
        self.assertEqual(self.half(server, other)['why_not'], mirror_copy.OLD_CHANGED)

    def test_while_the_old_drive_is_filled_it_goes_on(self):
        server = self.moved()
        _tree, rows = self.seen(server, self.closed_old())
        with mock.patch.object(mirror_copy, 'joined', side_effect=KeyboardInterrupt), self.assertRaises(BaseException):
            mirror_copy.second_yes(rows[0], server.context())
        self.assertEqual((server.journal['phase'], server.journal['committed']), ('copy', True))
        server.sleep = lambda seconds: server.filled()
        ended = mirror_copy.join_finished(server.journal['undo'], server.context())
        self.assertEqual((ended['state'], server.protection.read()['step']), ('done', WHOLE))
        self.assertEqual(server.did('erase'), [f'erase {OLD} as mirror_member'], 'erased once')

    def test_the_filling_waits_for_the_media_drive(self):
        server = self.moved()
        server.journal = {'phase': 'copy', 'committed': True, 'undo': {'way': 'md', 'old': NEW + '-part1'}}
        server.at = None
        ended = mirror_copy.join_finished(server.journal['undo'], server.context())
        self.assertEqual((ended['message'], server.journal['phase']), (mirror_copy.JOIN_WAITS, 'copy'))

    def test_cancel_finishes_or_undoes_a_move_and_says_so_when_it_cannot(self):
        for ends, words in (
            ('as before', mirror_make.UNDONE_ERASED),
            ('moved', mirror_copy.MOVED_WORDS),
            ('waits', mirror_copy.GIVEN_UP_MOVE),
        ):
            server = self.cut_in_the_move(ends)
            self.assertEqual(mirror_make.give_up(server.journal, server.context()), words)


class TidiedTests(Case):
    def test_the_record_goes_thirty_days_after_the_mirror_is_whole(self):
        server = self.moved()
        self.join(server)
        joined = server.protection.read()['joined_at']
        for days, there in ((29, True), (31, False)):
            with mock.patch.object(mirror_copy.time, 'time', return_value=joined + days * 86400):
                mirror_copy.tidied(server.context())
            self.assertEqual(server.protection.read() is not None, there, days)

    def test_the_record_goes_when_another_drive_became_the_second_one(self):
        server = self.moved()
        mirror_copy.tidied(server.context())
        self.assertIsNotNone(server.protection.read())
        server.filled()
        mirror_copy.tidied(server.context())
        self.assertIsNone(server.protection.read())
        mirror_copy.tidied(server.context())  # nothing to do


class MovesTests(unittest.TestCase):
    """migrate.py called as a job of the page needs it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = self.root / 'my-config.json'
        old = {'uuid': MEDIA, 'fstype': 'ext4'}
        self.config = {'storage': {'media_hdd': {'uuid': 'new-1', 'fstype': 'ext4', 'previous_drive': old}}}
        self.settings.write_text(json.dumps(self.config))
        self.taken = []
        places = self.root / 'migrate.json', self.root / 'staging', self.root / 'fstab'
        self.moves = mirror_copy.Moves(
            self.settings, self.taken.append, own=('a.service',), out=lambda l: None, places=places
        )
        patch = mock.patch.object(migrate, 'load_settings', lambda path: (path, json.loads(path.read_text())))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_move_is_given_the_jobs_own_units_and_keeps_what_stopped_it(self):
        def held(settings, drive, uuid, out, journal, staging, fstab, page):
            self.assertEqual((settings, drive, uuid, page.own), (self.settings, 'media_hdd', 'new-1', ('a.service',)))
            out('The move stopped.')
            page.stopped_by = migrate.NotTheSame('x')

        with mock.patch.object(migrate, 'move_held', held):
            self.moves.onto('new-1')
        self.assertIsInstance(self.moves.stopped_by, migrate.NotTheSame)
        self.assertEqual(self.moves.last_said, 'The move stopped.')

    def test_the_settings_are_taken_over_and_let_go_of_the_old_drive(self):
        self.assertEqual(self.moves.media()['uuid'], 'new-1')
        self.assertEqual(self.taken, [self.config])
        self.moves.forget_old()
        self.assertEqual(
            json.loads(self.settings.read_text())['storage']['media_hdd'], {'uuid': 'new-1', 'fstype': 'ext4'}
        )
        self.assertNotIn('previous_drive', self.taken[-1]['storage']['media_hdd'])

    def test_each_phase_of_a_move_has_a_step_with_words(self):
        words = mirror_copy.FACTS['step_words']
        for phase in ('checking', 'copying', 'stopped', 'verifying', 'switching', 'setup', 'checking_server'):
            migrate.record(self.moves.journal, phase=phase)
            step, copying = self.moves.step()
            self.assertIn(step, words)
            self.assertEqual(copying, phase == 'copying')
        migrate.record(self.moves.journal, phase='stopped', direction='back')
        self.assertEqual(self.moves.step(), ('pause', False))


class FollowedTests(Case):
    def test_the_page_is_told_how_much_is_copied(self):
        server, told = self.server(), threading.Event()
        ctx = server.context()
        ctx.progress = lambda step, **counts: (server.steps.append((step, counts)), told.set())
        with mirror_copy.followed(ctx, USED, every=0.001):
            self.assertTrue(told.wait(10))
        self.assertEqual(server.steps[0], ('copy_drive', {'bytes_done': USED // 2, 'bytes_total': USED, 'slow': False}))


class SourceTests(unittest.TestCase):
    def test_no_command_says_that_two_drives_are_alike_or_makes_an_array_of_two(self):
        source = Path(mirror_copy.__file__).read_text()
        self.assertNotIn('assume-clean', source)
        self.assertNotIn('--create', source)


if __name__ == '__main__':
    unittest.main()
