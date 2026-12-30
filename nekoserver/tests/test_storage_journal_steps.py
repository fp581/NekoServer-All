"""Storage from the dashboard: which side of the commit point each step of a job says
it is on, and what the start of the computer does with a job a power cut stopped.
A journal that said "committed" too early would make the
start finish a move whose data never reached its new place; one that said it too late
would undo a move whose settings already name the new place. The copies, the stops and
setup are migrate.py's, faked as in test_storage_jobs."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate
import storage_jobs
from tests.test_storage_jobs import ID, Jobs, copy_deleting, last_result, promises_nothing_changed, saved_journal
from tests.test_storage_refusals import disk, part, world

UNIT = 'nekoserver-immich.service'
# setup_again as the release has it (the tests of test_storage_jobs fake it).
SETUP_AGAIN = storage_jobs.setup_again


class Marked(Jobs):
    """The journal's, the progress's and the result's writes, in order."""

    def setUp(self):
        super().setUp()
        self.marks, self.copies, self.checks, self.kept = [], [], [], []
        job = storage_jobs.Job
        journal, progress, result = job.journal, job.progress, job.result

        def journaled(job, phase, committed, **undo):
            self.marks.append(('journal', phase, committed))
            return journal(job, phase, committed, **undo)

        def progressed(job, step, **counts):
            self.marks.append(('progress', step, counts.get('bytes_total')))
            return progress(job, step, **counts)

        def resulted(job, state, message, *more, **how):
            self.marks.append(('result', state))
            return result(job, state, message, *more, **how)

        def copied(source, target, final=False, out=print, again=False, skip=(), only=None, keep_in=None, newest=False):
            self.copies.append((str(Path(source).relative_to(self.root)), final, again))
            self.kept.append(keep_in and Path(keep_in).relative_to(self.root))
            copy_deleting(source, target, final, out, again, skip, only, keep_in, newest)

        def checked(config, before):
            self.checks.append(before)
            return self.problem

        self.problem = None
        self.tools = mock.Mock()
        for patch in (
            mock.patch.object(job, 'journal', journaled),
            mock.patch.object(job, 'progress', progressed),
            mock.patch.object(job, 'result', resulted),
            mock.patch.object(migrate, 'copy', copied),
            mock.patch.object(migrate, 'server_check', checked),
            mock.patch.object(storage_jobs, 'du', return_value=7),
            mock.patch.object(storage_jobs, 'run', self.tools),
            mock.patch.object(
                storage_jobs, 'shutil_which', lambda name: '/usr/bin/chattr' if name == 'chattr' else None
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def journals(self):
        return [m[1:] for m in self.marks if m[0] == 'journal']

    def world_now(self, config):
        # The disk as the test has it when the job looks (a test may change it after patching).
        return world(self.disk)

    def job(self, job, **fields):
        return storage_jobs.Job(
            self.request(job, **fields), self.config, self.settings, self.root / 'state', self.root / 'run'
        )

    def resume(self):
        return storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def finish(self):
        return storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run')


class MoveStepsTests(Marked):
    def test_a_move_is_committed_only_at_the_switch(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        self.assertEqual(
            self.marks,
            [
                ('result', 'working'),
                ('journal', 'copy', False),
                ('progress', 'copy', 7),
                ('journal', 'stop', False),
                ('progress', 'stop', None),
                ('journal', 'stop', False),
                ('progress', 'last_copy', 7),
                ('journal', 'compare', False),
                ('progress', 'compare', None),
                ('journal', 'switch', False),
                ('progress', 'switch', None),
                ('journal', 'switch', True),
                ('journal', 'start', True),
                ('progress', 'start', None),
                ('journal', 'start', True),  # setup has run: a finish after a cut never stops the apps again
                ('journal', 'start', True),  # the old folders are retired from here on
                ('progress', 'check', None),
                ('result', 'done'),
            ],
        )
        # The first copy while the apps run, the last one after they stopped.
        source = 'ssd/photos/immich-library'
        self.assertEqual(self.copies, [(source, False, False), (source, True, False)])
        self.assertEqual(self.checks, [], 'no steps were working before: nothing to check after')

    def test_a_copy_into_a_folder_that_holds_files_already_says_so(self):
        # A move back copies into the old copy, which holds the files as they were.
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        self.copies.clear()
        self.assertEqual(self.run_job('back', kind='photos', copy=ID), 0)
        # rsync's quick check only, no whole-library read inside a change (the fifth review, 911).
        self.assertEqual([c[1:] for c in self.copies], [(False, False), (True, False)])

    def test_a_kind_of_several_folders_moves_the_ones_there(self):
        # Films and shows: library/movies is not there, library/tv and library/downloads are.
        self.files(self.root / 'media/library', **{'tv/s01.mkv': 'tv', 'downloads/a.part': 'dl'})
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.assertEqual((self.root / 'drives/d3/library/tv/s01.mkv').read_text(), 'tv')
        self.assertEqual((self.root / 'drives/d3/library/downloads/a.part').read_text(), 'dl')
        old = self.root / f'media/nekoserver-old-movies-{ID}/library'
        self.assertEqual(sorted(p.name for p in old.iterdir()), ['downloads', 'tv'])

    def test_the_way_back_is_committed_only_at_the_switch(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.marks.clear()
        self.assertEqual(self.run_job('back', kind='photos', copy=ID), 0)
        self.assertEqual(self.journals()[0], ('copy', False))
        self.assertIn(('progress', 'copy', 7), self.marks)
        self.assertEqual(
            [j for j in self.journals() if j[1]], [('switch', True), ('start', True), ('start', True), ('start', True)]
        )

    def test_an_old_copy_is_marked_for_deletion_before_it_is_touched(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.marks.clear()
        self.assertEqual(self.run_job('delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True), 1)
        self.assertEqual(last_result(self.root)['advice'], 'Type exactly: delete photos')
        self.assertEqual(
            self.run_job(
                'delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='delete photos'
            ),
            0,
        )
        # Marked before it is touched; the commit point comes once the rename (which can fail) is done.
        self.assertLess(self.marks.index(('journal', 'rename', False)), self.marks.index(('progress', 'delete', None)))
        self.assertIn(('journal', 'delete', True), self.marks)


class InTheWayTests(Marked):
    def test_an_empty_folder_at_the_new_place_is_taken_away_first(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        closed = self.root / 'media/photos/immich-library'
        closed.mkdir(parents=True)
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        self.tools.assert_any_call(['chattr', '-i', str(closed)])
        self.assertEqual((closed / 'x.jpg').read_text(), 'one')

    def test_a_link_at_the_new_place_is_in_the_way(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        (self.root / 'elsewhere').mkdir()
        (self.root / 'media/photos').mkdir()
        (self.root / 'media/photos/immich-library').symlink_to(self.root / 'elsewhere')
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertIn('is in the way: it is a link to another place', last_result(self.root)['message'])
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')

    def test_files_at_the_new_place_stop_the_move_before_any_copy(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.files(self.root / 'media/photos/immich-library', **{'mine.jpg': 'theirs'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        message = last_result(self.root)['message']
        self.assertIn('already holds files (mine.jpg)', message)
        self.assertTrue(message.endswith('Nothing was changed.'))
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')
        self.assertEqual((self.copies, self.journals()), ([], []))


class BackupsTests(Marked):
    def setUp(self):
        super().setUp()
        self.unbound, self.rebound = [], []
        for patch in (
            mock.patch.object(storage_jobs, 'unbind_backups', lambda config: self.unbound.append(config)),
            mock.patch.object(storage_jobs, 'rebind_backups', self.rebind),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def rebind(self, config, out=print):
        self.rebound.append(1)

    def test_backups_back_on_the_media_drive_leave_their_binds_and_their_setting(self):
        self.config['locations'] = {'backups': 'd3'}
        self.files(self.root / 'drives/d3', **{'backups/host.tar': 'h'})
        self.assertEqual(self.run_job('move', kind='backups', to='media'), 0)
        self.assertEqual(len(self.unbound), 1)
        self.assertEqual((self.root / 'media/backups/host.tar').read_text(), 'h')
        self.assertNotIn('backups', self.saved()['locations'])

    def test_only_backups_away_from_the_media_drive_have_binds(self):
        self.files(self.root / 'media', **{'backups/host.tar': 'h'})
        self.assertEqual(self.run_job('move', kind='backups', to='d3'), 0)
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        self.assertEqual(self.unbound, [])

    def test_a_cut_switch_of_backups_from_an_extra_drive_mounts_them_there_again(self):
        for kind, here, again in (('backups', 'd3', 1), ('backups', 'media', 0), ('photos', 'd3', 0)):
            with self.subTest(kind=kind, here=here):
                self.rebound.clear()
                job = self.job('move', kind=kind, to='ssd')
                staging = self.root / f'ssd/nekoserver-new-{kind}-{ID}'
                job.journal('switch', False, staging=str(staging), here=here, to='ssd')
                self.assertEqual(self.resume(), 0)
                self.assertEqual(len(self.rebound), again)


class StoppedTests(Marked):
    def test_an_error_before_the_switch_changes_nothing(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        with mock.patch.object(migrate, 'copy', side_effect=OSError('No space left on device')):
            self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertEqual(
            last_result(self.root)['message'],
            'The change stopped. Your files are still where they were, and your settings were not changed. '
            'A drive is full. Technical detail: No space left on device',
        )
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.started, [None])

    def test_an_error_after_the_commit_point_is_left_for_the_start_to_finish(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        with mock.patch.object(storage_jobs.Job, 'save_settings', side_effect=OSError('Read-only file system')):
            self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertEqual(
            last_result(self.root)['message'],
            'The change stopped after the switch. A drive cannot be written to right now. It may have become '
            'read-only after a disk error. Technical detail: Read-only file system',
        )
        self.assertEqual(last_result(self.root)['advice'], 'NekoServer finishes it at the next start.')
        self.assertTrue(saved_journal(self.root)['committed'])
        # Never undone: the settings may name the new place already.
        self.assertEqual((self.root / 'media/photos/immich-library/x.jpg').read_text(), 'one')
        self.assertFalse((self.root / f'media/nekoserver-new-photos-{ID}/photos/immich-library').exists())
        self.assertEqual(self.started, [])

    def test_a_server_check_that_fails_after_the_move_still_says_it_moved(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.problem = 'Immich does not answer'
        with mock.patch.object(storage_jobs, 'steps_working', lambda config: [UNIT]):
            self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual(self.checks, [[UNIT]])
        self.assertEqual(last_result(self.root)['state'], 'problem')
        self.assertEqual(
            last_result(self.root)['message'],
            'The move of Photos is done, but the check of your server afterwards found a problem: Immich does not answer',
        )
        self.assertIsNone(saved_journal(self.root))

    def refused_at_the_erase(self, refused):
        """A "use" whose erase raises `refused`: its result."""
        self.disk = disk('sdc', serial='S-AAAA')
        with (
            mock.patch.object(storage_jobs, 'world_now', self.world_now),
            mock.patch.object(storage_jobs, 'erase', side_effect=refused),
        ):
            shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
            asked = {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}
            self.page_showed(self.disk)
            self.assertEqual(self.run_job('use', how='erase', disk=asked, confirm='4 TB AAAA'), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertIsNone(saved_journal(self.root))
        self.assertFalse(self.settings[0].exists())
        return last_result(self.root)

    def test_a_disk_refused_at_the_erase_is_said_and_nothing_changes(self):
        refused = storage_jobs.Refused('busy', 'Linux is using the disk right now.' + storage_jobs.AND_NOTHING_ERASED)
        result = self.refused_at_the_erase(refused)
        # Nothing written to the disk and no setting changed: the whole promise, said once.
        self.assertEqual(result['message'], 'Linux is using the disk right now. Nothing was changed.')
        self.assertTrue(promises_nothing_changed(result))

    def test_a_disk_refused_after_its_erase_began_promises_nothing(self):
        begun = storage_jobs.Refused(
            'busy', 'Linux is using the disk right now.' + storage_jobs.ERASE_BEGUN, begun=True
        )
        result = self.refused_at_the_erase(begun)
        self.assertIsNone(result['promise'])
        self.assertIn('already begun to erase it', result['message'])

    def test_an_erase_that_stops_part_way_says_the_disk_is_wiped(self):
        self.disk = disk('sdc', serial='S-AAAA')

        def wiped_then_stopped(*_args, journal, **_kw):
            journal({'phase': 'partition', 'partuuid': 'p', 'uuid': 'u'})
            raise RuntimeError('The new partition 1 did not appear')

        with (
            mock.patch.object(storage_jobs, 'world_now', self.world_now),
            mock.patch.object(storage_jobs, 'erase', wiped_then_stopped),
        ):
            shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
            asked = {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}
            self.page_showed(self.disk)
            self.assertEqual(self.run_job('use', how='erase', disk=asked, confirm='4 TB AAAA'), 1)
        said = last_result(self.root)['message']
        self.assertIn('The disk was already erased', said)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))


class CutMoveTests(Marked):
    def cut(self, phase, kind='movies', to='d3', here='media', job='move', placed=None, **fields):
        staging = self.root / ('drives/d3' if to == 'd3' else to) / f'nekoserver-new-{kind}-{ID}'
        saved = self.job(job, kind=kind, to=to, **fields)
        saved.started = 123.0
        saved.journal(phase, False, staging=str(staging), here=here, to=to, placed=placed)
        return staging

    def test_without_a_journal_the_start_does_nothing(self):
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.marks, [])

    def test_a_folder_already_at_the_new_place_stays_when_a_copy_is_cut(self):
        mount_point = self.root / 'drives/d3/library/tv'
        mount_point.mkdir(parents=True)
        staging = self.cut('copy')
        self.files(staging / 'library/downloads', **{'a.part': 'half'})
        self.assertEqual(self.resume(), 0)
        self.assertTrue(mount_point.is_dir())
        self.assertFalse(staging.exists())
        self.assertEqual(last_result(self.root)['started_at'], 123.0)

    def test_a_cut_switch_takes_back_only_the_folders_that_were_switched(self):
        # library/tv and library/downloads were switched (the journal says what it put there);
        # library/movies never was.
        self.files(self.root / 'drives/d3/library', **{'tv/s01.mkv': 'tv', 'downloads/a.part': 'dl'})
        self.files(self.root / 'media/library', **{'tv/s01.mkv': 'tv', 'downloads/a.part': 'dl'})
        d3 = self.root / 'drives/d3/library'
        placed = [
            None,
            *(
                {name: storage_jobs.entry_print(d3 / rel / name)}
                for rel, name in [('tv', 's01.mkv'), ('downloads', 'a.part')]
            ),
        ]
        storage_jobs.write_state(f'placed-{ID}.json', {'id': ID, 'placed': placed}, self.root / 'state')
        staging = self.cut('switch', placed=True)
        self.assertEqual(self.resume(), 0)
        self.assertFalse((self.root / 'drives/d3/library/tv').exists())
        self.assertFalse((self.root / 'drives/d3/library/downloads').exists())
        self.assertFalse(staging.exists())
        self.assertEqual((self.root / 'media/library/tv/s01.mkv').read_text(), 'tv')
        self.assertEqual(last_result(self.root)['state'], 'undone')

    def test_a_job_cut_before_its_switch_is_undone_without_the_drive_it_came_from(self):
        self.cut('copy', kind='photos', to='media', here='d3')
        (self.root / 'drives/d3').rmdir()
        # Undone without the drive (nothing was written on it), never waiting for it.
        self.assertEqual(self.resume(), 0)
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertIsNone(saved_journal(self.root))

    def test_a_cut_way_back_gives_the_old_copy_its_name_again(self):
        staging = self.cut('copy', kind='photos', to='ssd', job='back', copy=ID)
        self.files(staging / 'photos/immich-library', **{'x.jpg': 'one'})
        self.assertEqual(self.resume(), 0)
        old = self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg'
        self.assertEqual(old.read_text(), 'one')
        self.assertFalse(staging.exists())


class FinishedAtTheStartTests(Marked):
    def committed(self, job, phase='start', **fields):
        saved = self.job(job, **fields)
        kept = ('drive', 'deleting', 'change', 'here', 'to')
        saved.journal(phase, True, **{k: v for k, v in fields.items() if k in kept})
        return saved

    def test_committed_moves_ways_back_added_drives_and_mirrors_finish_after_docker(self):
        for job in ('move', 'back', 'use', 'mirror_add'):
            with self.subTest(job=job):
                self.tools.reset_mock()
                self.committed(job, kind='photos', here='ssd', to='media', copy=ID)
                self.assertEqual(self.resume(), 0)
                self.tools.assert_called_once_with(
                    [
                        'systemd-run',
                        '--no-block',
                        '--unit=nekoserver-storage-finish',
                        '--property=After=docker.service',
                        '--property=TimeoutStartSec=infinity',
                        sys.executable,
                        '-Es',
                        str(Path(storage_jobs.__file__).resolve()),
                        'finish',
                        f'--config={self.settings[0]}',
                        f'--config={self.settings[1]}',
                    ]
                )

    def test_a_cut_deletion_is_finished_whichever_name_the_copy_has(self):
        for renamed in (True, False):
            with self.subTest(renamed=renamed):
                old = self.root / f'ssd/nekoserver-old-photos-{ID}'
                gone = self.root / f'ssd/nekoserver-deleting-photos-{ID}'
                self.files(gone if renamed else old, **{'photos/immich-library/x.jpg': 'one'})
                self.committed('delete_old', phase='delete', kind='photos', copy=ID, deleting=str(gone))
                self.assertEqual(self.resume(), 0)
                self.assertFalse(old.exists() or gone.exists())
                self.assertEqual(last_result(self.root)['state'], 'resumed')
                self.assertTrue(last_result(self.root)['power_cut'])
                self.assertIsNone(saved_journal(self.root))
                self.tools.assert_not_called()

    def test_a_deletion_journal_naming_another_folder_deletes_nothing(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.committed('delete_old', phase='delete', kind='photos', copy=ID, deleting=str(self.root / 'ssd/photos'))
        self.assertEqual(self.resume(), 0)
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')

    def test_a_cut_release_is_finished_after_docker_with_setup_run_again(self):
        dropped = []
        change = [['storage', 'd3', None]]
        self.committed('release', phase='release', drive='d3', change=change)
        with mock.patch.object(storage_jobs, 'drop_fstab_line', dropped.append):
            self.assertEqual(self.resume(), 0)
            self.assertEqual(self.tools.call_args.args[0][0], 'systemd-run')
            self.assertEqual(self.finish(), 0)
        self.assertEqual(dropped, [self.root / 'drives/d3'])
        self.assertNotIn('d3', self.saved(0)['storage'])
        # Setup runs again without the drive, so the dashboard and the backups forget it too.
        self.assertEqual(['d3' in setup['storage'] for setup in self.setups], [False])
        self.assertFalse((self.root / 'drives/d3').exists())
        self.assertEqual((last_result(self.root)['state'], last_result(self.root)['power_cut']), ('resumed', True))

    def test_an_erase_cut_after_the_format_adds_an_ext4_drive_with_the_erases_id(self):
        asked = []
        job = self.job('use', how='erase', disk={})
        job.journal('format', False, drive='d4', erased={'phase': 'format', 'uuid': 'u-made', 'partuuid': 'p'})
        with mock.patch.object(storage_jobs, 'uuid_there', lambda uuid: asked.append(uuid) or True):
            self.resume()
        self.assertEqual(asked, ['u-made'])
        self.assertEqual(self.saved()['storage']['d4'], {'uuid': 'u-made', 'fstype': 'ext4', 'added': True})

    def test_an_erase_cut_before_its_filesystem_says_the_disk_was_erased(self):
        job = self.job('use', how='erase', disk={})
        job.journal('partition', False, drive='d4', erased={'phase': 'partition', 'uuid': 'u-made', 'partuuid': 'p'})
        self.assertEqual(self.resume(), 0)
        self.assertEqual(last_result(self.root)['message'], storage_jobs.UNDONE_WORDS['use'])
        self.assertIn('erase it again on the Drives page', last_result(self.root)['message'])

    def test_a_filesystem_is_there_only_when_blkid_finds_its_id(self):
        calls = []

        def ran(argv, **named):
            calls.append((argv, named))
            if argv[0] == 'blkid':
                return mock.Mock(returncode=self.found[0], stdout=self.found[1])
            return mock.Mock(returncode=0, stdout='')

        with mock.patch('subprocess.run', ran):
            self.found = (0, '')
            self.assertFalse(storage_jobs.uuid_there(''))
            self.assertEqual(calls, [], 'no id: nothing asked')
            for found, there in (((0, '/dev/sdc1\n'), True), ((0, '\n'), False), ((2, '/dev/sdc1\n'), False)):
                with self.subTest(found=found):
                    calls.clear()
                    self.found = found
                    self.assertIs(storage_jobs.uuid_there('u-made'), there)
                    self.assertEqual(
                        calls,
                        [
                            (['udevadm', 'settle'], {'capture_output': True, 'timeout': 60, 'check': False}),
                            (
                                ['blkid', '-U', 'u-made'],
                                {'capture_output': True, 'text': True, 'timeout': 60, 'check': False},
                            ),
                        ],
                    )

    def test_the_finish_does_nothing_for_a_job_that_was_not_committed(self):
        self.job('move', kind='photos', to='media').journal('copy', False, here='ssd', to='media')
        self.assertEqual(self.finish(), 0)
        self.assertEqual(self.setups, [])
        self.assertIsNotNone(saved_journal(self.root))

    def test_the_finish_stops_the_apps_copies_what_is_left_and_starts_them_again(self):
        # The copy at the new place is complete; the old folder was retired already.
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        self.committed('move', kind='photos', to='media')
        saved = storage_jobs.read_state('journal.json', self.root / 'state')
        saved['undo'].update(here='ssd', to='media', change=[['locations', 'photos', 'media']])
        storage_jobs.write_state('journal.json', saved, self.root / 'state')
        seen = []

        def stop_writers(out=print, note=None, own=()):
            note([UNIT])
            seen.append(saved_journal(self.root))
            return [UNIT]

        with mock.patch.object(migrate, 'stop_writers', stop_writers):
            self.assertEqual(self.finish(), 0)
        self.assertEqual(self.copies, [], 'nothing left at the old place to copy')
        # The apps it stopped are in the journal at once, still on the far side of the commit.
        self.assertEqual((seen[0]['phase'], seen[0]['committed'], seen[0]['undo']['stopped']), ('start', True, [UNIT]))
        self.assertEqual(self.started, [[UNIT]])
        self.assertEqual((last_result(self.root)['state'], last_result(self.root)['power_cut']), ('resumed', True))

    def late_write_at_the_old_place(self):
        """A move past its commit point, cut off; an app wrote late.jpg at the old place since."""
        self.files(self.root / 'ssd/photos/immich-library', **{'late.jpg': 'meanwhile'})
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        self.committed('move', kind='photos', to='media')
        saved = storage_jobs.read_state('journal.json', self.root / 'state')
        saved['undo'].update(here='ssd', to='media')
        storage_jobs.write_state('journal.json', saved, self.root / 'state')
        running = [UNIT]

        def stop_writers(out=print, note=None, own=()):
            stopped, running[:] = list(running), []
            note(stopped)
            return stopped

        return stop_writers

    def test_a_finish_whose_copy_fails_still_ends_with_the_apps_started_and_says_where_the_files_are(self):
        """The finish stops the apps, then its copy from the old place fails: the copy only adds, so
        nothing is lost and the finish goes on; the apps start on the new place, the late file stays
        at the old place (in the old copy) and the words say so. No start ever stops them again
        for this job."""
        stop_writers = self.late_write_at_the_old_place()
        with (
            mock.patch.object(migrate, 'stop_writers', stop_writers),
            mock.patch.object(migrate, 'copy', side_effect=RuntimeError('The copy stopped (rsync exit code 23)')),
        ):
            self.assertEqual(self.finish(), 0)
        self.assertEqual(self.started, [[UNIT]])
        self.assertIsNone(saved_journal(self.root))
        message = last_result(self.root)['message']
        self.assertIn('could not copy them all to the new place', message)
        old = self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/late.jpg'
        self.assertEqual(old.read_text(), 'meanwhile')
        self.assertIn(str(old.parents[2]), message)
        self.assertNotIn('stay stopped', message)

    def test_try_again_whose_copy_fails_still_finishes_and_starts_the_apps(self):
        stop_writers = self.late_write_at_the_old_place()
        with (
            mock.patch.object(migrate, 'stop_writers', stop_writers),
            mock.patch.object(migrate, 'copy', side_effect=RuntimeError('The copy stopped (rsync exit code 23)')),
        ):
            self.assertEqual(self.run_job('retry'), 0)
        self.assertIn([UNIT], self.started)
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_finish_whose_apps_can_not_be_stopped_starts_again_what_it_stopped(self):
        stop_writers = self.late_write_at_the_old_place()

        def refused(out=print, note=None, own=()):
            note([UNIT])
            raise RuntimeError('nekoserver-app-backup.service is at work')

        with mock.patch.object(migrate, 'stop_writers', refused):
            self.assertEqual(self.finish(), 1)
        self.assertEqual(self.started, [[UNIT]])
        self.assertEqual(saved_journal(self.root)['undo']['stopped'], [])
        result = last_result(self.root)
        self.assertIn('Your apps could not be stopped for it', result['message'])
        self.assertIn('The apps it had stopped are running again.', result['message'])
        # Every drive it needs is here: Try again is the way, never "Finish without that drive".
        self.assertNotIn('Finish without that drive', result['advice'])
        with mock.patch.object(migrate, 'stop_writers', stop_writers):
            self.assertEqual(self.run_job('retry'), 0)

    def test_a_finish_that_fails_once_the_apps_started_never_says_they_stay_stopped(self):
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        self.committed('move', kind='photos', to='media')
        saved = storage_jobs.read_state('journal.json', self.root / 'state')
        saved['undo'].update(here='ssd', to='media')
        storage_jobs.write_state('journal.json', saved, self.root / 'state')

        def stop_writers(out=print, note=None, own=()):
            note([UNIT])
            return [UNIT]

        with (
            mock.patch.object(migrate, 'stop_writers', stop_writers),
            mock.patch.object(storage_jobs, 'retire_old', side_effect=OSError('the old folder could not be renamed')),
        ):
            self.assertEqual(self.finish(), 1)
        self.assertEqual(self.started, [[UNIT]])
        message = last_result(self.root)['message']
        self.assertIn('the old folder could not be renamed', message)
        self.assertNotIn('stay stopped', message)

    def test_the_finish_adds_what_is_at_the_old_place_without_deleting_at_the_new(self):
        # The new place is the truth after the commit point: what the old place has (here no
        # record says it was copied) is added there, never with a delete.
        self.files(self.root / 'ssd/photos/immich-library', **{'late.jpg': 'meanwhile'})
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        self.committed('move', kind='photos', to='media')
        saved = storage_jobs.read_state('journal.json', self.root / 'state')
        saved['undo'].update(here='ssd', to='media')
        storage_jobs.write_state('journal.json', saved, self.root / 'state')
        self.assertEqual(self.finish(), 0)
        # rsync's quick check: no whole-library read inside a change (the fifth review, 911).
        self.assertEqual(self.copies, [('ssd/photos/immich-library', False, False)])
        # What it replaces goes into a kept folder of its own at the top of the new drive.
        self.assertEqual(self.kept, [Path(f'media/nekoserver-kept-photos-{ID}-1/photos/immich-library')])
        self.assertTrue((self.root / 'media/photos/immich-library/x.jpg').exists())
        self.assertIn('late.jpg', last_result(self.root)['message'])

    def test_a_finish_that_fails_is_tried_again_at_the_next_start(self):
        self.committed('use', phase='mount', drive='d4', change=[['storage', 'd4', {'uuid': 'u'}]])
        with mock.patch.object(storage_jobs, 'setup_again', side_effect=RuntimeError('setup failed')):
            self.assertEqual(self.finish(), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertEqual(last_result(self.root)['message'], 'Finishing the change at the start stopped. Setup failed.')
        self.assertIn('press Retry', last_result(self.root)['advice'])
        self.assertIn('Cancel this change', last_result(self.root)['advice'], 'a change that needs no drive')
        self.assertIsNotNone(saved_journal(self.root))

    def test_a_finish_whose_setup_fails_on_a_step_without_the_drive_ends_the_job(self):
        """As the live job: a drive added (and mounted) or given up is done, and a setup step
        that does not use it failing is a problem to fix, not a stuck job."""
        log = self.root / 'state' / f'setup-{ID}.log'

        def setup(job):
            log.write_text('PASS storage\nPASS capacity\nFAILED tailscale\nFinished: 30 of 32 steps done\n')
            raise RuntimeError('the Tailscale sign-in has expired')

        for action, change in (('use', {'uuid': 'u'}), ('release', None)):
            self.committed(action, phase='mount', drive='d4', change=[['storage', 'd4', change]])
            with (
                mock.patch.object(storage_jobs, 'setup_again', setup),
                mock.patch.object(storage_jobs, 'drop_fstab_line'),
                mock.patch.object(storage_jobs.os.path, 'ismount', return_value=True),
            ):
                self.assertEqual(self.finish(), 1)
            self.assertEqual(last_result(self.root)['state'], 'problem', action)
            self.assertIn('the Tailscale sign-in has expired', last_result(self.root)['message'])
            self.assertIsNone(saved_journal(self.root))


class OldCopiesTests(Marked):
    def test_only_real_folders_with_an_old_copys_name_are_offered_or_deleted(self):
        ssd = self.root / 'ssd'
        (self.root / 'elsewhere').mkdir()
        (ssd / 'aaa-not-a-copy').mkdir()
        (ssd / f'nekoserver-old-movies-{ID}').symlink_to(self.root / 'elsewhere')
        (ssd / f'nekoserver-old-music-{ID}').write_text('a file, not a copy')
        self.files(ssd / f'nekoserver-old-photos-{ID}', **{'photos/immich-library/x.jpg': 'one'})
        copies = storage_jobs.old_copies(self.config, measure=lambda paths: 5)
        self.assertEqual([(c['kind'], c['place'], c['bytes']) for c in copies], [('photos', 'ssd', 5)])
        self.assertEqual(copies[0]['at'], (ssd / f'nekoserver-old-photos-{ID}').stat().st_mtime)
        self.assertEqual(
            self.run_job(
                'delete_old',
                kind='movies',
                copy=self.copy_id('movies'),
                saved_ok=True,
                confirm='delete films and shows',
            ),
            1,
        )
        self.assertIn('not there any more', last_result(self.root)['message'])
        self.assertTrue((self.root / 'elsewhere').is_dir())

    def test_a_drive_that_is_away_hides_no_other_drives_copies(self):
        shutil.rmtree(self.root / 'media')
        self.files(self.root / f'drives/d3/nekoserver-old-music-{ID}', **{'library/music/a.flac': 'a'})
        copies = storage_jobs.old_copies(self.config, measure=lambda paths: 0)
        self.assertEqual([(c['kind'], c['place']) for c in copies], [('music', 'd3')])


class UseAndReleaseTests(Marked):
    def setUp(self):
        super().setUp()
        self.disk = disk('sdc', serial='S-AAAA', children=[part('sdc1', fstype='ext4', uuid='u-new')])
        patch = mock.patch.object(storage_jobs, 'world_now', self.world_now)
        patch.start()
        self.addCleanup(patch.stop)

    def asked(self):
        shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
        return {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}

    def test_a_drive_the_settings_name_is_never_taken_even_when_not_mounted(self):
        self.disk = disk('sdc', serial='S-AAAA', children=[part('sdc1', fstype='ext4', uuid='ssd-1')])
        self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 1)
        self.assertEqual(
            last_result(self.root)['message'],
            'NekoServer cannot use that disk. NekoServer stores your apps, or your media and backups, on it. '
            'Nothing was changed.',
        )
        self.assertFalse(self.settings[0].exists())

    def test_an_erased_disk_is_added_by_the_id_its_erase_gave_it(self):
        asked = []

        def erase(by_id, serial, size, label=None, config=None, journal=None):
            asked.append((by_id, serial, size, label))
            journal({'phase': 'format', 'partuuid': 'p-1', 'uuid': 'u-erased', 'partition': '/dev/sdc1'})
            return '/dev/sdc1'

        self.page_showed(self.disk)
        with mock.patch.object(storage_jobs, 'erase', erase):
            self.assertEqual(self.run_job('use', how='erase', disk=self.asked(), confirm='4 TB AAAA'), 0)
        self.assertEqual(asked, [(self.asked()['by_id'], 'S-AAAA', self.asked()['size_bytes'], 'neko-d4')])
        self.assertEqual(self.saved()['storage']['d4'], {'uuid': 'u-erased', 'fstype': 'ext4', 'added': True})
        self.assertIn(('progress', 'erase', None), self.marks)
        self.assertIn(('progress', 'mount', None), self.marks)

    def test_a_drive_given_up_is_unmounted_by_its_place(self):
        mounted = self.root / 'drives/d3'
        with (
            # Mounted until the job's umount.
            mock.patch.object(
                storage_jobs.os.path, 'ismount', lambda path: Path(path) == mounted and not self.tools.called
            ),
            mock.patch.object(storage_jobs, 'drop_fstab_line', return_value=None),
        ):
            self.assertEqual(self.run_job('release', drive='d3'), 0)
        self.assertEqual(self.tools.call_args_list[0], mock.call(['umount', str(mounted)]))
        self.assertNotIn('umount', [c.args[0][0] for c in self.tools.call_args_list[1:]])

    def test_a_drive_name_leading_out_of_the_drives_folder_is_never_touched(self):
        outside = self.root / 'outside'
        outside.mkdir()
        with mock.patch.object(storage_jobs, 'drop_fstab_line') as dropped:
            storage_jobs.drive_let_go(storage_jobs.extra_mount_root() / '../outside')
        dropped.assert_not_called()
        self.assertTrue(outside.is_dir())

    def test_only_the_drives_own_line_leaves_fstab(self):
        fstab = self.root / 'fstab'
        line = f'UUID=d3-uuid {self.root}/drives/d3 ext4 defaults,nofail 0 2\n'
        kept = 'UUID=x / ext4 defaults 0 1\nUUID=y /home ext4 defaults 0 2\n'
        fstab.write_text(kept + line)
        with (
            mock.patch('modules.storage.FSTAB', fstab),
            mock.patch('modules.storage.own_line', lambda f: 'd3' in f[1]),
        ):
            storage_jobs.drop_fstab_line(self.root / 'drives/d3')
        self.assertEqual(fstab.read_text(), kept)
        self.assertEqual(fstab.stat().st_mode & 0o777, 0o644)
        self.tools.assert_called_once_with(['systemctl', 'daemon-reload'])

    def test_setup_runs_again_with_the_persons_settings_and_a_log_of_its_own(self):
        called = []
        job = self.job('move', kind='photos', to='media')
        with mock.patch.object(migrate, 'setup_again', lambda *given, **named: called.append((given, named['strict']))):
            SETUP_AGAIN(job)
        self.assertEqual(called, [((self.config, self.settings[-1], self.root / f'state/setup-{ID}.log'), True)])

    def test_a_drive_given_up_does_not_count_a_step_that_was_already_failing(self):
        called = []
        with mock.patch.object(migrate, 'setup_again', lambda *given, **named: called.append(named['strict'])):
            SETUP_AGAIN(self.job('release', drive='d3'))
        self.assertEqual(called, [False])


class MirrorJournalTests(Marked):
    """Job D's resume and finish are mirror_add.py's: this file turns their answers
    into the result the page shows."""

    def setUp(self):
        super().setUp()
        self.answer = {}
        fake = mock.Mock()
        fake.Context = lambda **named: named
        # mirror_add.resume clears the journal of every job it resumes.
        fake.resume = lambda saved, ctx: ctx['clear']() or self.answer
        fake.finish = lambda saved, ctx: self.answer
        fake.run_job = lambda request, ctx: self.answer
        patch = mock.patch.dict(sys.modules, mirror_add=fake)
        patch.start()
        self.addCleanup(patch.stop)

    def cut(self, committed):
        self.job('mirror_add', array='md-md0').journal('add', committed, member='/dev/sdc1')

    def test_a_cut_mirror_job_is_mirror_adds_to_resume(self):
        self.answer = {'state': 'resumed', 'message': 'The rebuild goes on.', 'advice': 'Leave it on.'}
        self.cut(False)
        self.assertEqual(self.resume(), 0)
        shown = last_result(self.root)
        self.assertEqual(
            (shown['state'], shown['message'], shown['advice'], shown['power_cut']),
            ('resumed', 'The rebuild goes on.', 'Leave it on.', True),
        )
        self.assertIsNone(saved_journal(self.root))
        self.answer = {'state': 'failed', 'message': 'The new drive is gone.', 'power_cut': False}
        self.cut(False)
        self.assertEqual(self.resume(), 1)
        self.assertFalse(last_result(self.root)['power_cut'])

    def test_a_mirror_job_run_now_is_no_power_cut(self):
        self.answer = {'state': 'done', 'message': 'The new drive is in the mirror.'}
        job = self.job('mirror_add', array='md-md0')
        self.assertEqual(storage_jobs.mirror_result(job, self.answer), 0)
        self.assertFalse(last_result(self.root)['power_cut'])

    def test_a_look_past_its_time_limit_is_an_answer_not_a_crash(self):
        """A `btrfs replace status` that hangs is read as "could not be followed"."""
        rc, said = storage_jobs.ran(['sleep', '5'], timeout=0.1)
        self.assertNotEqual(rc, 0)
        self.assertIn('timed out', said)

    def test_a_mirror_pool_not_open_keeps_its_journal_for_the_next_start(self):
        self.answer = {'state': 'failed', 'message': 'The pool is not open. Restart the server once more.'}
        self.cut(True)
        job = self.job('mirror_add', array='md-md0')
        self.assertEqual(storage_jobs.mirror_result(job, self.answer), 1)
        self.assertTrue(saved_journal(self.root)['committed'])

    def test_try_again_follows_a_mirror_copy_with_the_apps_running(self):
        """Btrfs copies with the pool open: Try again stops nothing for the hours it waits."""
        self.answer = {'state': 'done', 'message': 'Both drives again.'}
        self.cut(True)
        with mock.patch.object(migrate, 'stop_writers') as stop:
            self.assertEqual(self.run_job('retry'), 0)
        stop.assert_not_called()
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_committed_mirror_job_is_waited_for_after_the_start(self):
        for answer, state, code in (('done', 'resumed', 0), ('failed', 'failed', 1)):
            with self.subTest(answer=answer):
                self.answer = {'state': answer, 'message': f'It is {answer}.', 'advice': 'Look at the Drives page.'}
                self.cut(True)
                self.assertEqual(self.finish(), code)
                shown = last_result(self.root)
                self.assertEqual(
                    (shown['state'], shown['message'], shown['advice'], shown['power_cut']),
                    (state, f'It is {answer}.', 'Look at the Drives page.', True),
                )


class ProtectJournalTests(Marked):
    """The media drive's second drive (mirror_make.py): how its answers become the page's result,
    and which of its cuts go on, wait or are undone. The steps themselves: test_mirror_make.py."""

    def setUp(self):
        super().setUp()
        self.answer, self.contexts, self.goes_on = {}, [], False
        fake = mock.Mock()
        fake.Context = lambda **named: self.contexts.append(named) or named
        fake.resume = self.resumed_by_it
        fake.finish = lambda saved, ctx: self.answer
        fake.give_up = lambda saved, ctx: 'NekoServer stopped trying to finish the change.'
        patch = mock.patch.dict(sys.modules, mirror_make=fake)
        patch.start()
        self.addCleanup(patch.stop)

    def resumed_by_it(self, saved, ctx):
        if self.goes_on:
            ctx['journal']('copy', True)
            return None
        ctx['clear']()
        return self.answer

    def cut(self, phase, committed):
        self.job('protect').journal(phase, committed, way='md')

    def test_one_cut_before_its_commit_point_is_undone_at_the_start(self):
        self.answer = {'state': 'undone', 'message': 'NekoServer undid it.', 'advice': None}
        self.cut('pause', False)
        self.assertEqual(self.resume(), 1)
        shown = last_result(self.root)
        self.assertEqual((shown['state'], shown['power_cut']), ('undone', True))
        self.assertIsNone(saved_journal(self.root))

    def test_one_whose_beginning_is_whole_is_handed_to_the_finish_after_docker(self):
        self.goes_on = True
        self.cut('mark', False)
        with mock.patch.object(storage_jobs, 'hand_to_finish') as handed:
            self.assertEqual(self.resume(), 0)
        handed.assert_called_once()
        self.assertTrue(saved_journal(self.root)['committed'])
        self.answer = {'state': 'done', 'message': 'On two drives.', 'advice': None}
        self.assertEqual(self.finish(), 0)
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_at_a_start_docker_starts_the_apps_and_retry_starts_them_itself(self):
        self.answer = {'state': 'undone', 'message': 'NekoServer undid it.', 'advice': None}
        self.cut('pause', False)
        with mock.patch.object(storage_jobs, 'this_boot', return_value='a later start'):
            self.resume()
        self.assertEqual(self.contexts[-1]['start_apps'](['docker.service']), [])
        self.assertEqual(self.started, [])
        self.cut('pause', False)
        with mock.patch.object(migrate, 'stop_writers') as stop:
            self.run_job('retry')
        stop.assert_not_called()
        self.contexts[-1]['start_apps'](['docker.service'])
        self.assertIn(['docker.service'], self.started)

    def test_cancel_says_what_it_leaves_and_is_refused_while_the_copy_is_followed(self):
        self.cut('copy', True)
        with mock.patch.object(storage_jobs, 'mirror_followed', return_value=True):
            self.assertEqual(self.run_job('give_up'), 1)
        self.assertEqual(last_result(self.root)['message'], str(storage_jobs.MIRROR_FOLLOWED_WORDS))
        self.assertIsNotNone(saved_journal(self.root))
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIn('stopped trying', last_result(self.root)['message'])
        self.assertIsNone(saved_journal(self.root))

    def test_a_second_yes_cut_off_is_not_repeated_and_its_filling_goes_on(self):
        ended = {'state': 'undone', 'message': 'The old drive may be erased already.', 'advice': None}
        filled = {'state': 'done', 'message': 'On two drives.', 'advice': None}
        with (
            mock.patch('mirror_copy.join_undone', side_effect=lambda ctx: ctx['clear']() or ended),
            mock.patch('mirror_copy.join_finished', return_value=filled) as finished,
            mock.patch.object(storage_jobs, 'hand_to_finish') as handed,
        ):
            self.job('protect_join').journal('erase', False, way='md')
            self.assertEqual(self.resume(), 1)
            self.assertEqual(last_result(self.root)['state'], 'undone')
            handed.assert_not_called()
            self.job('protect_join').journal('copy', True, way='md', old='x-part1')
            self.assertEqual(self.resume(), 0)
            handed.assert_called_once()
            self.assertEqual(self.finish(), 0)
        self.assertEqual(finished.call_args.args[0]['old'], 'x-part1')

    def test_the_way_back_cut_off_is_finished_after_docker(self):
        self.answer = {'state': 'done', 'message': 'The old drive again.', 'advice': None}
        self.job('protect_back').journal('move', True, way='copy', back=True)
        with mock.patch.object(storage_jobs, 'hand_to_finish') as handed:
            self.assertEqual(self.resume(), 0)
        handed.assert_called_once()
        self.assertEqual(self.finish(), 0)
        self.assertEqual(last_result(self.root)['message'], 'The old drive again.')

    def test_the_settings_a_move_wrote_are_taken_into_every_copy_of_them(self):
        self.contexts.clear()
        job = self.job('protect')
        storage_jobs.protect_context(job)
        moved = json.loads(json.dumps(self.config))
        moved['storage']['media_hdd'] = {'uuid': 'new-1', 'previous_drive': {'uuid': 'hdd-1'}}
        self.contexts[-1]['moves'].taken(moved)
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-1')
        for n in range(len(self.settings)):
            self.assertEqual(self.saved(n)['storage']['media_hdd'], moved['storage']['media_hdd'])

    def test_a_scan_frees_a_new_drive_that_is_connected_again(self):
        import mirror_copy

        record = mirror_copy.Protection(self.root / 'state')
        record.write(step=mirror_copy.LEFT)
        with mock.patch.object(mirror_copy, 'tidied', side_effect=lambda ctx: record.gone()) as tidied:
            self.job('protect_join').journal('copy', True)
            storage_jobs.protection_tidied(self.config, self.root / 'state')
            tidied.assert_not_called()
            (self.root / 'state' / storage_jobs.JOURNAL).unlink()
            self.run_job('look')
            self.assertEqual(last_result(self.root)['message'], storage_jobs.TIDIED)
            self.run_job('look')
        tidied.assert_called_once()

    def test_the_dashboards_own_reading_says_whether_the_media_drive_is_failing(self):
        reading = self.root / 'status.json'
        for storage, fails in (
            ([{'id': 'media_hdd', 'smart': {'status': 'fail'}}], True),
            ([{'id': 'media_hdd', 'smart': {'status': 'warning'}}, {'id': 'os', 'smart': {'status': 'fail'}}], False),
            ('damaged', False),
        ):
            reading.write_text(json.dumps({'storage': storage}))
            self.assertEqual(storage_jobs.media_failing(reading), fails, storage)
        self.assertFalse(storage_jobs.media_failing(self.root / 'not-there.json'))


if __name__ == '__main__':
    unittest.main()
