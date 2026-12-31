"""A storage job with a drive that is gone (a blank disk in its place).

Every drive a job uses is checked before it starts and before each write (that it is there, and
the same drive); a "Move back" from a lost drive is the way out; the start finishes or undoes a
cut-off job without a drive that is away; and a job the start cannot finish can be tried again
or given up, never holding up every other job."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import neko_common  # noqa: E402
import storage_jobs  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, copy, last_result, promises_nothing_changed, saved_journal  # noqa: E402
from tests.test_storage_refusals import world  # noqa: E402

OLD = 'f' * 16
LOOK = storage_jobs.look  # the real one: the jobs' tests stand another in for it


def listing(folder):
    return sorted(str(p.relative_to(folder)) for p in Path(folder).rglob('*'))


def journal(root, action, phase, request, **undo):
    storage_jobs.write_state(
        'journal.json',
        {
            'id': ID,
            'job': action,
            'phase': phase,
            'committed': True,
            'boot': 'before',
            'started_at': 1.0,
            'request': {'format': storage_jobs.FORMAT, 'id': ID, 'job': action, **request},
            'undo': undo,
        },
        Path(root) / 'state',
    )


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.config = {'data_mount': '/srv/x', 'media_mount': '/mnt/y', 'storage': {'d3': {'uuid': 'd3-uuid'}}}

    def state(self, now):
        with mock.patch.object(neko_common, 'mounted_uuid', return_value=now, create=True):
            return neko_common.drive_away(self.config, 'd3')

    def test_a_drive_is_there_only_mounted_and_the_same(self):
        self.assertEqual(self.state(None), 'missing')
        self.assertEqual(self.state('another-uuid'), 'other')
        self.assertIsNone(self.state('d3-uuid'))
        self.assertIsNone(self.state(''))  # a mount whose UUID can not be read

    def test_a_drive_not_in_the_settings_is_missing(self):
        self.assertEqual(neko_common.drive_away(self.config, 'd9'), 'missing')

    def test_nothing_is_mounted_at_a_plain_folder(self):
        self.assertIsNone(neko_common.mounted_uuid(Path(__file__).parent))

    def findmnt(self, code, out):
        found = mock.Mock(returncode=code, stdout=out)
        return mock.patch.object(neko_common.subprocess, 'run', return_value=found)

    def test_a_bind_of_a_folder_is_a_mount_with_its_filesystems_uuid(self):
        """os.path.ismount is False for a bind of a folder on the same filesystem (a role kept on
        the disk Linux runs from); findmnt shows it."""
        with self.findmnt(0, 'root-uuid\n'), mock.patch('os.path.ismount', return_value=False):
            self.assertEqual(neko_common.mounted_uuid('/srv/x'), 'root-uuid')
        with self.findmnt(1, ''):
            self.assertIsNone(neko_common.mounted_uuid('/srv/x'))
        with self.findmnt(0, '\n'):
            self.assertEqual(neko_common.mounted_uuid('/srv/x'), '')

    def test_of_two_mounts_on_one_folder_the_top_one_counts(self):
        """findmnt lists a hidden lower mount first; paths reach the last."""
        with self.findmnt(0, 'd3-uuid\nanother-uuid\n'):
            self.assertEqual(neko_common.mounted_uuid('/srv/x'), 'another-uuid')

    def test_a_pulled_drive_leaves_only_its_mount_behind(self):
        """Linux keeps the mount of a drive that was pulled, on a device that is gone."""
        for source, behind in (
            ('/dev/neko-test-pulled1', True),
            ('/dev/neko-test-pulled1[/@data]', True),
            ('/dev/null', False),
            ('nas:/volume1/media', False),
        ):
            with self.subTest(source=source), self.findmnt(0, source + '\n'):
                self.assertIs(neko_common.mount_left_behind('/srv/x'), behind)
        with self.findmnt(1, ''):
            self.assertIs(neko_common.mount_left_behind('/srv/x'), False)

    def test_the_system_disk_and_one_drive_layouts_are_there(self):
        modules = str(Path(__file__).resolve().parents[1] / 'modules')
        sys.path.insert(0, modules)
        self.addCleanup(sys.path.remove, modules)
        import storage

        system = {
            'data_mount': '/srv/x',
            'media_mount': '/mnt/y',
            'storage': {
                key: {'uuid': 'root-uuid', 'fstype': 'ext4', 'folder': folder}
                for key, folder in storage.SYSTEM_FOLDERS.items()
            },
        }
        one = {
            'data_mount': '/srv/x',
            'media_mount': '/mnt/y',
            'storage': {
                key: {'uuid': 'one-uuid', 'fstype': 'ext4', 'folder': folder}
                for key, folder in storage.SHARED_FOLDERS.items()
            },
        }
        with mock.patch('os.path.ismount', return_value=False):
            with self.findmnt(0, 'root-uuid\n'):
                self.assertEqual([neko_common.drive_away(system, p) for p in ('ssd', 'media')], [None, None])
            with self.findmnt(0, 'one-uuid\n'):
                self.assertEqual([neko_common.drive_away(one, p) for p in ('ssd', 'media')], [None, None])
            with self.findmnt(1, ''):
                self.assertEqual(neko_common.drive_away(one, 'ssd'), 'missing')


class BeforeTheStartTests(Jobs):
    def test_a_move_to_a_drive_that_is_away_is_refused_before_anything(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.unplug('d3')
        self.assertEqual(self.run_job('move', kind='photos', to='d3'), 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('Extra drive d3 is not connected', result['message'])
        self.assertIn('Nothing was changed', result['message'])
        self.assertTrue(promises_nothing_changed(result), 'by its code too')
        self.assertIn('Plug Extra drive d3 back in', result['advice'])
        self.assertEqual(listing(self.root / 'drives/d3'), [])
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.started, [])

    def test_a_move_from_a_drive_with_another_disk_in_its_place_is_refused(self):
        self.config['locations'] = {'photos': 'd3'}
        self.files(self.root / 'drives/d3/photos/immich-library', **{'x.jpg': 'one'})
        self.unplug('d3', 'other')
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertIn('a different drive is connected in its place', last_result(self.root)['message'])
        self.assertEqual(listing(self.root / 'media'), [])

    def test_a_drive_that_is_away_is_not_offered_as_a_place(self):
        self.unplug('d3')
        self.assertIn('is not connected', storage_jobs.target_problem(self.config, 'photos', 'd3', 0))

    def test_a_move_back_to_a_drive_that_is_away_is_refused(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.unplug('ssd')
        self.assertEqual(self.run_job('back', kind='photos', copy=ID), 1)
        self.assertIn('Apps drive is not connected', last_result(self.root)['message'])
        self.assertEqual(self.saved()['locations'], {'photos': 'media'})

    def test_an_old_copy_on_a_drive_that_is_away_is_not_deleted(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.unplug('ssd')
        self.assertEqual(
            self.run_job(
                'delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='Delete Photos'
            ),
            1,
        )
        self.assertIn('not connected', last_result(self.root)['message'])
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}').exists())

    def look_at_old_copies(self):
        return LOOK(self.config, world=world(), measure=lambda _: 0, arrays=[])['old_copies']

    def test_an_old_copy_is_not_deleted_while_the_drive_with_the_files_now_is_away(self):
        # The old copy may then be the only copy within reach: the drive may never come back.
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.config = self.saved()
        self.unplug('media')
        self.assertEqual(
            self.run_job(
                'delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='Delete Photos'
            ),
            1,
        )
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('Media drive is not connected', result['message'])
        self.assertIn('may be the only copy of it you can reach', result['message'])
        self.assertIn('Nothing was deleted.', result['message'])
        self.assertEqual(result['promise'], 'nothing_deleted', 'by its code too')
        self.assertIn('Plug Media drive back in', result['advice'])
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg').exists())
        # The page is told before anyone presses the button, and a Move back says what it can
        # not bring (storage_jobs.back: the old copy as it is).
        shown = self.look_at_old_copies()[0]
        self.assertIn('may be the only copy of it you can reach', shown['delete_why_not'])
        self.assertIn('Media drive is not connected', shown['here_away'])
        self.plug_in('media')
        shown = self.look_at_old_copies()[0]
        self.assertEqual((shown['delete_why_not'], shown['here_away']), (None, None))

    def test_an_old_copy_is_not_deleted_while_the_files_now_cannot_be_read(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.config = self.saved()
        real = os.listdir

        def unreadable(path='.'):
            if Path(path) == self.root / 'media/photos/immich-library':
                raise OSError(5, 'Input/output error')
            return real(path)

        with mock.patch.object(storage_jobs.os, 'listdir', unreadable):
            self.assertEqual(
                self.run_job(
                    'delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='Delete Photos'
                ),
                1,
            )
        self.assertIn('cannot read Photos', last_result(self.root)['message'])
        self.assertIn('Check that drive', last_result(self.root)['advice'])
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}').exists())


class MidJobTests(Jobs):
    def test_a_drive_that_goes_away_during_the_copy_undoes_the_move_and_is_not_written_again(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})

        def copy_then_unplug(source, target, final=False, out=print, again=False):
            copy(source, target)
            self.unplug('d3')

        with mock.patch.object(migrate, 'copy', copy_then_unplug):
            self.assertEqual(self.run_job('move', kind='photos', to='d3'), 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('Extra drive d3 is not connected', result['message'])
        self.assertIn('stays on Extra drive d3', result['message'])
        self.assertFalse(self.settings[0].exists())
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')
        self.assertIsNone(saved_journal(self.root))

    def test_a_new_place_that_goes_away_after_the_switch_is_undone_from_the_old_one(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        real = storage_jobs.sync_drives

        def sync_then_unplug(*folders):
            real(*folders)
            if self.root / 'drives/d3' in map(Path, folders):
                self.unplug('d3')

        with mock.patch.object(storage_jobs, 'sync_drives', sync_then_unplug):
            self.assertEqual(self.run_job('move', kind='photos', to='d3'), 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('stays on Apps drive', result['message'])
        self.assertNotIn('photos', self.saved().get('locations', {}))
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')
        self.assertIsNone(saved_journal(self.root))


class LostDriveBackTests(Jobs):
    """The person's way out: the films' old copy on the media drive taken back while d3,
    the drive they were moved to, is lost."""

    def moved_to_d3(self):
        films = storage_jobs.paths(self.config, 'movies', 'media')[0]
        self.files(films, **{'old.mkv': 'from before'})
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.files(storage_jobs.paths(self.config, 'movies', 'd3')[0], **{'new.mkv': 'since'})
        self.config = self.saved()
        self.unplug('d3')
        return films

    def test_t1_18_move_back_from_a_lost_drive_takes_the_old_copy_and_never_touches_the_drive(self):
        films = self.moved_to_d3()
        before = listing(self.root / 'drives/d3')
        self.assertEqual(self.run_job('back', kind='movies', copy=ID), 0)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'done')
        self.assertIn('older copy of Films and shows on Media drive again, as it was', result['message'])
        self.assertIn('are not in that copy', result['message'])
        self.assertEqual((films / 'old.mkv').read_text(), 'from before')
        self.assertFalse((films / 'new.mkv').exists())
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertEqual(listing(self.root / 'drives/d3'), before)
        self.assertIsNone(saved_journal(self.root))
        waiting = storage_jobs.waiting(self.root / 'state')
        self.assertEqual(waiting, [{'job': 'retire', 'kind': 'movies', 'here': 'd3', 'id': ID, 'returned': True}])

    def test_its_old_folders_are_retired_once_the_drive_is_back(self):
        self.moved_to_d3()
        self.run_job('back', kind='movies', copy=ID)
        self.config = self.saved()
        self.plug_in('d3')
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        retired = self.root / f'drives/d3/nekoserver-old-movies-{ID}'
        self.assertTrue(any(p.name == 'new.mkv' for p in retired.rglob('*')))
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])

    def test_setup_failing_after_it_never_undoes_onto_the_lost_drive(self):
        self.moved_to_d3()
        with mock.patch.object(storage_jobs, 'setup_again', side_effect=RuntimeError('d3 is not connected')):
            self.assertEqual(self.run_job('back', kind='movies', copy=ID), 1)  # done, with what setup said
        result = last_result(self.root)
        self.assertEqual(result['state'], 'problem')
        self.assertIn('is on Media drive now', result['message'])
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertIsNone(saved_journal(self.root))


class AtTheStartTests(Jobs):
    def resume_and_finish(self):
        with mock.patch.object(storage_jobs, 'run'):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        config = json.loads(self.settings[0].read_text())
        storage_jobs.finish(
            config, self.settings, self.root / 'state', self.root / 'run', out=print, sleep=lambda s: None
        )

    def write_settings(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))

    def test_t1_18_an_undo_onto_a_lost_drive_is_turned_round_and_finished(self):
        """A "Move back" of films from d3 to media, refused by setup; the undo was cut off while
        copying onto d3, which is gone; the films already in media's old copy."""
        films = storage_jobs.paths(self.config, 'movies', 'media')[0]
        kept = self.root / f'media/nekoserver-old-movies-{OLD}'
        self.files(kept / films.relative_to(self.root / 'media'), **{'a.mkv': 'film'})
        self.config['locations'] = {'movies': 'd3'}
        self.write_settings()
        staging = self.root / f'media/nekoserver-new-movies-{ID}'
        journal(
            self.root,
            'back',
            'unswitch',
            {'kind': 'movies', 'copy': OLD},
            staging=str(staging),
            here='d3',
            to='media',
            change=[['locations', 'movies', 'd3']],
            was='d3',
        )
        self.unplug('d3')
        self.resume_and_finish()
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertEqual((films / 'a.mkv').read_text(), 'film')
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(last_result(self.root)['state'], 'resumed')
        self.assertEqual(listing(self.root / 'drives/d3'), [])

    def test_a_move_whose_new_drive_is_away_at_the_start_goes_back_to_the_old_one(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.config['locations'] = {'photos': 'd3'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'd3'},
            staging=str(self.root / f'drives/d3/nekoserver-new-photos-{ID}'),
            here='ssd',
            to='d3',
            change=[['locations', 'photos', 'd3']],
            was=None,
        )
        self.unplug('d3')
        self.resume_and_finish()
        self.assertNotIn('photos', self.saved().get('locations', {}))
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('Extra drive d3 is not connected', result['message'])
        self.assertIn('stays on Apps drive', result['message'])
        self.assertIsNone(saved_journal(self.root))

    def test_a_copy_cut_off_on_a_drive_that_is_away_is_named(self):
        staging = self.root / f'drives/d3/nekoserver-new-photos-{ID}'
        journal(self.root, 'move', 'copy', {'kind': 'photos', 'to': 'd3'}, staging=str(staging), here='ssd', to='d3')
        saved = storage_jobs.read_state('journal.json', self.root / 'state')
        storage_jobs.write_state('journal.json', dict(saved, committed=False), self.root / 'state')
        self.unplug('d3')
        with mock.patch.object(storage_jobs, 'run'):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'undone')
        self.assertIn(f'What was copied so far stays in {staging}', result['message'])

    def test_a_drive_that_comes_up_late_at_the_start_keeps_the_move(self):
        self.files(self.root / 'drives/d3/photos/immich-library', **{'x.jpg': 'one'})
        self.config['locations'] = {'photos': 'd3'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'd3'},
            staging=str(self.root / f'drives/d3/nekoserver-new-photos-{ID}'),
            here='ssd',
            to='d3',
            change=[['locations', 'photos', 'd3']],
            was=None,
        )
        self.unplug('d3')
        with (
            mock.patch.object(storage_jobs, 'DRIVE_WAIT_SECONDS', 60),
            mock.patch.object(storage_jobs.time, 'sleep', mock.Mock(side_effect=lambda seconds: self.plug_in('d3'))),
        ):
            self.resume_and_finish()
        self.assertEqual(self.saved()['locations'], {'photos': 'd3'})
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_delete_whose_drive_is_away_waits_for_it_and_holds_up_nothing(self):
        gone = self.root / f'drives/d3/nekoserver-deleting-photos-{ID}'
        self.files(gone, **{'x.jpg': 'one'})
        journal(self.root, 'delete_old', 'delete', {'kind': 'photos', 'copy': ID}, deleting=str(gone))
        self.unplug('d3')
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('deletes the old copy once that drive is connected again', last_result(self.root)['message'])
        self.assertTrue(gone.exists())
        self.plug_in('d3')
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        self.assertFalse(gone.exists())

    def test_a_job_that_waits_for_two_drives_can_be_given_up(self):
        self.config['locations'] = {'photos': 'd3'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'd3'},
            here='media',
            to='d3',
            change=[['locations', 'photos', 'd3']],
            was='media',
            stopped=['docker.service'],
        )
        self.unplug('d3')
        self.unplug('media')
        self.assertEqual(
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print), 1
        )
        self.assertIsNotNone(saved_journal(self.root))
        self.assertIn('Finish without that drive', last_result(self.root)['advice'])
        self.assertEqual(self.run_job('move', kind='music', to='ssd'), 1)
        self.assertIn('press Retry', last_result(self.root)['advice'])
        self.started.clear()
        self.run_job('give_up')
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('stopped trying to finish the change', last_result(self.root)['message'])
        # The apps the stuck finish kept stopped are started again.
        self.assertIn(['docker.service'], self.started)
        self.assertIn('The apps it had stopped are running again', last_result(self.root)['message'])

    def test_a_job_given_up_says_the_apps_that_did_not_start_again(self):
        self.config['locations'] = {'photos': 'd3'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'd3'},
            here='media',
            to='d3',
            change=[['locations', 'photos', 'd3']],
            was='media',
            stopped=['docker.service'],
        )
        self.unplug('d3')
        self.unplug('media')
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        with mock.patch.object(migrate, 'start_again', return_value=['docker.service']):
            self.run_job('give_up')
        said = last_result(self.root)['message']
        self.assertIn('docker.service did not start again, so your apps stay stopped', said)
        self.assertNotIn('started again.', said)
        # Setup never ran for the new place, so the apps still use the old folders: nothing waits to
        # move them aside (the fifth review, 912).
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])
        self.assertIn('still use the old folders on Media drive', said)

    def test_a_job_the_start_could_not_finish_is_tried_again_once_its_drive_is_back(self):
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        self.config['locations'] = {'photos': 'media'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'media'},
            here='ssd',
            to='media',
            change=[['locations', 'photos', 'media']],
            was=None,
        )
        self.unplug('ssd')
        self.unplug('media')
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=print)
        self.assertIsNotNone(saved_journal(self.root))
        self.plug_in('ssd')
        self.plug_in('media')
        self.assertEqual(self.run_job('retry'), 0)
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_try_again_resumes_under_the_lock_with_the_apps_stopped(self):
        """The start's resume assumes no app runs (it copies the new place back and deletes the
        staging); "Try again" runs it as the start would."""
        self.config['locations'] = {'photos': 'media'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'start',
            {'kind': 'photos', 'to': 'media'},
            here='ssd',
            to='media',
            change=[['locations', 'photos', 'media']],
            was=None,
        )
        seen, real = [], storage_jobs.resumed

        def resume(*args, **kwargs):
            held = neko_common.hold_operation(self.root / 'operation.lock')
            seen.append((held is None, list(self.started)))
            if held is not None:
                held.close()
            return real(*args, **kwargs)

        stops = []
        writers = self.stop_writers

        def stop_writers(**kwargs):
            stops.append(True)
            return writers(**kwargs)

        with (
            mock.patch.object(storage_jobs, 'resumed', resume),
            mock.patch.object(migrate, 'stop_writers', stop_writers),
        ):
            self.assertEqual(self.run_job('retry'), 0)
        self.assertTrue(seen[0][0])  # the lock was held
        self.assertTrue(stops)
        self.assertEqual(seen[0][1], [])  # nothing started again before it
        self.assertIn(['nekoserver-immich.service'], self.started)

    def test_give_up_is_refused_while_every_drive_of_the_job_is_there(self):
        self.config['locations'] = {'photos': 'd3'}
        self.write_settings()
        journal(
            self.root,
            'move',
            'unswitch',
            {'kind': 'photos', 'to': 'd3'},
            here='media',
            to='d3',
            change=[['locations', 'photos', 'd3']],
            was='media',
        )
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIn('press Retry first', last_result(self.root)['message'])
        self.assertIsNotNone(saved_journal(self.root))
        self.assertEqual(self.saved()['locations']['photos'], 'd3')

    def test_a_change_whose_drive_was_pulled_is_let_go_without_that_drive(self):
        """The page calls a pulled drive not connected and offers Finish without that drive (storage.rs
        away_in), so the job must take it: the mount the drive left behind goes first."""
        journal(self.root, 'move', 'copy', {'kind': 'photos', 'to': 'd3'}, here='media', to='d3')
        d3 = self.root / 'drives/d3'
        waits = saved_journal(self.root)
        asked = []

        def umount(argv, **_):
            asked.append(argv)
            self.unplug('d3')
            return ''

        with (
            mock.patch.object(neko_common, 'mount_left_behind', lambda folder: Path(folder) == d3),
            mock.patch.object(storage_jobs, 'run', umount),
        ):
            self.assertIn('Finish without that drive', storage_jobs.stuck_advice(self.config, waits))
            self.run_job('give_up')
        self.assertEqual(asked[0], ['umount', '-l', str(d3)])
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('stopped trying to finish the change', last_result(self.root)['message'])

    def test_a_given_up_delete_waits_for_its_drive_and_is_done_once_it_is_back(self):
        gone = self.root / f'drives/d3/nekoserver-deleting-photos-{ID}'
        self.files(gone, **{'x.jpg': 'one'})
        journal(self.root, 'delete_old', 'delete', {'kind': 'photos', 'copy': ID}, deleting=str(gone))
        self.unplug('d3')
        self.run_job('give_up')
        self.assertEqual(
            storage_jobs.waiting(self.root / 'state'),
            [{'job': 'delete_old', 'deleting': str(gone), 'place': 'd3'}],
        )
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=print)
        self.assertFalse(gone.exists())
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])

    def test_a_waiting_delete_is_done_only_on_the_drive_it_was_on(self):
        gone = self.root / f'media/nekoserver-deleting-photos-{ID}'
        self.files(gone, **{'x.jpg': 'one'})
        storage_jobs.wait_for(self.root / 'state', {'job': 'delete_old', 'deleting': str(gone), 'place': 'd3'})
        storage_jobs.waiting_work(self.config, self.root / 'state', out=print)
        self.assertTrue(gone.exists())


class MediaFoldersTests(Jobs):
    def test_a_folder_on_an_extra_drive_that_is_away_is_refused(self):
        import media_locations

        folder = self.root / 'drives/d3/media/movies'
        folder.mkdir(parents=True)
        media_locations.folder_drive_there(self.config, str(folder))  # there: no refusal
        self.unplug('d3')
        with self.assertRaises(media_locations.Refusal) as refused:
            media_locations.folder_drive_there(self.config, str(folder))
        self.assertIn('Extra drive d3, which is not connected', str(refused.exception))


if __name__ == '__main__':
    unittest.main()
