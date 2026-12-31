"""The Drives page's jobs leave alone what is not their own, and say only what is true.

The foreign file sentinel (tests/foreign_files.py) plants the owner's files where a job works,
also under the names the job gives its own folders; each job must leave them exactly as they
were, and may say "Nothing was changed" only when nothing was."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests import foreign_files  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, last_result, promises_nothing_changed, saved_journal  # noqa: E402

REAL_COPY = migrate.copy


class OwnedTests(Jobs):
    def setUp(self):
        super().setUp()
        (self.root / 'outside').mkdir()
        self.sentinel = foreign_files.Sentinel(self, self.root / 'outside')
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **{'library/tv/show.mkv': 'show', 'library/downloads/a.part': 'dl'})
        self.d3 = self.root / 'drives/d3'

    @unittest.skipUnless(shutil.which('rsync'), 'rsync is not installed')
    def test_a_move_never_copies_into_a_folder_of_the_owner_that_has_the_name_of_its_new_copy(self):
        self.sentinel.plant([self.d3], colliding=[f'nekoserver-new-movies-{ID}/library/tv'])
        before = foreign_files.tree_hash(self.d3)
        # The real copy, whose last pass deletes at its target what the source does not have.
        with mock.patch.object(migrate, 'copy', REAL_COPY):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.sentinel.assert_untouched()
        message = last_result(self.root)['message']
        self.assertIn('already has the name NekoServer gives the new copy', message)
        foreign_files.assert_unchanged_when_said(self, last_result(self.root), before, foreign_files.tree_hash(self.d3))
        self.assertEqual(self.started, [])

    def test_a_move_back_never_takes_a_folder_of_the_owner_with_the_name_of_its_new_copy(self):
        self.config['locations']['movies'] = 'd3'
        # The films left the media drive (a Move back into folders that hold files is refused first).
        shutil.rmtree(self.root / 'media/library')
        self.files(self.d3, **{'library/tv/show.mkv': 'now'})
        old = self.root / f'media/nekoserver-old-movies-{"f" * 16}'
        self.files(old, **{'library/tv/show.mkv': 'before'})
        self.prove_old_copy('media', 'movies', 'f' * 16)
        theirs = self.root / f'media/nekoserver-new-movies-{ID}'
        # (An empty one is taken away as a folder NekoServer left: the fifth review, D6.)
        self.files(theirs, **{'mine.txt': 'the owner'})
        self.assertEqual(self.run_job('back', kind='movies', copy='f' * 16), 1)
        self.assertIn('already has the name NekoServer gives the new copy', last_result(self.root)['message'])
        self.assertTrue(old.is_dir())
        self.assertEqual((theirs / 'mine.txt').read_text(), 'the owner')
        self.assertEqual(self.started, [])

    def old_copy_on_media(self):
        """Films moved Media -> d3 (old copy O1 on Media), then d3 -> Media; the owner deleted
        the old copy that second move left on d3. O1 is on the drive the films are on now."""
        old = self.root / f'media/nekoserver-old-movies-{"f" * 16}'
        self.files(old, **{'library/tv/show.mkv': 'before'})
        return old

    def test_move_back_to_an_old_copy_on_the_drive_the_files_are_on_now_is_refused_before_anything(self):
        old = self.old_copy_on_media()
        before = foreign_files.tree_hash(self.root / 'media')
        self.assertEqual(self.run_job('back', kind='movies', copy='f' * 16), 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('everything in Films and shows is on that drive now', result['message'])
        foreign_files.assert_unchanged_when_said(self, result, before, foreign_files.tree_hash(self.root / 'media'))
        self.assertTrue(old.is_dir(), 'the old copy keeps the name the page shows')
        self.assertEqual(self.started, [], 'no app was stopped')
        self.assertIsNotNone(storage_jobs.same_place_words(self.config, {'kind': 'movies', 'place': 'media'}))
        self.assertIsNone(storage_jobs.same_place_words(self.config, {'kind': 'movies', 'place': 'd3'}))

    def release_away(self, **fields):
        """ "Stop using this drive" on d3's "Not connected" card."""
        fstab = self.root / 'fstab'
        fstab.write_text('UUID=x / ext4 defaults 0 1\n')
        self.unplug('d3')
        with (
            mock.patch('modules.storage.FSTAB', fstab),
            mock.patch.object(storage_jobs, 'run', mock.Mock()),
            mock.patch.object(storage_jobs.os.path, 'ismount', return_value=False),
        ):
            return self.run_job('release', drive='d3', **fields)

    def test_a_drive_that_is_away_with_an_old_copy_on_it_is_released_only_with_the_tick(self):
        old = {
            'kind': 'photos',
            'copy': 'f' * 16,
            'place': 'd3',
            'path': str(self.d3 / f'nekoserver-old-photos-{"f" * 16}'),
        }
        storage_jobs.write_state(storage_jobs.LOOK, {'old_copies': [old]}, self.root / 'state')
        self.unplug('d3')
        # The look made once it was away still knows the old copy (its folder can't be listed now).
        self.assertEqual(
            [c['path'] for c in storage_jobs.remembered_copies(self.config, {'old_copies': [old]})], [old['path']]
        )
        storage_jobs.wait_for(self.root / 'state', {'job': 'retire', 'kind': 'music', 'here': 'd3', 'id': 'a' * 16})
        storage_jobs.wait_for(self.root / 'state', {'job': 'retire', 'kind': 'music', 'here': 'd4', 'id': 'b' * 16})
        self.assertEqual(self.release_away(), 1)
        said = last_result(self.root)['message']
        self.assertIn('old copy of Photos', said)
        self.assertIn('Nothing was changed', said)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')
        self.assertIn('d3', self.config['storage'])
        # The drive is gone for good: the owner ticks that the old copy is forgotten.
        self.assertEqual(self.release_away(old_copy_ok=True), 0)
        self.assertNotIn('d3', self.saved()['storage'])
        said = last_result(self.root)['message']
        self.assertIn('Nothing on the drive was changed', said)
        self.assertIn('The tidying up that waited for this drive', said)
        # Its waiting work is dropped (a new disk given the name d3 never gets it); others' stays.
        self.assertEqual([e['here'] for e in storage_jobs.waiting(self.root / 'state')], ['d4'])

    def test_a_move_whose_undo_fails_starts_the_apps_again_and_never_says_nothing_was_changed(self):
        def undo_fails(job):
            raise RuntimeError('the new copy could not be taken out of the way')

        self.differ.extend(['library/tv/show.mkv'])  # the comparison fails: the move is undone
        with mock.patch.object(storage_jobs, 'undo_move', undo_fails):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual(self.started, [['nekoserver-immich.service']], 'the apps run again')
        result = last_result(self.root)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('could not be taken out of the way', result['message'])
        self.assertIsNotNone(saved_journal(self.root), 'kept, so Try again or the next start finish the undo')
        # Try again finishes the undo, and never blames a power cut.
        self.started.clear()
        self.assertEqual(self.run_job('retry'), 0)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'undone')
        self.assertIn('Everything is as it was before', result['message'])
        self.assertTrue(promises_nothing_changed(result), 'by its code too')
        self.assertFalse(result['power_cut'])
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')
        self.assertIsNone(saved_journal(self.root))


@unittest.skipUnless(shutil.which('rsync'), 'rsync is not installed')
class EveryStepTests(Jobs):
    """A move stopped at any step (a failure, or the power going off, then the start's
    repair), the owner adding files at both places, then tried again: nothing of the
    owner's is touched."""

    def scene(self):
        for name in ('media', 'drives/d3', 'state', 'run', 'outside'):
            shutil.rmtree(self.root / name, ignore_errors=True)
            (self.root / name).mkdir(parents=True)
        for path in self.settings:
            path.unlink(missing_ok=True)
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **{'library/tv/show.mkv': 'show', 'library/downloads/a.part': 'dl'})
        sentinel = foreign_files.Sentinel(self, self.root / 'outside')
        self.owner_adds(sentinel)
        return sentinel

    def owner_adds(self, sentinel):
        # Beside the films' folders (not in them: those the move takes), at both places.
        sentinel.plant([self.root / 'media/library', self.root / 'drives/d3'], mine=self.jobs_own)

    @staticmethod
    def jobs_own(folder):
        """Folders the job makes under its own names, or the films' own: not the owner's to use."""
        return folder.name.startswith('nekoserver-') or folder.name in ('tv', 'downloads', 'movies')

    def move(self):
        with mock.patch.object(migrate, 'copy', REAL_COPY):
            self.run_job('move', kind='movies', to='d3')

    def power_back(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()), mock.patch.object(migrate, 'copy', REAL_COPY):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def again(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()), mock.patch.object(migrate, 'copy', REAL_COPY):
            saved = saved_journal(self.root)
            if saved and saved.get('committed'):
                storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run')
            elif saved:
                self.run_job('retry')
            else:
                self.run_job('move', kind='movies', to='d3')

    def test_the_owners_files_survive_a_move_stopped_at_any_step_and_tried_again(self):
        steps = foreign_files.Steps(
            (migrate, 'copy'),
            (storage_jobs, 'put_in_place'),
            (storage_jobs, 'move_folder'),
            (storage_jobs, 'setup_again'),
            (storage_jobs, 'retire_folders'),
        )
        foreign_files.every_step(self, steps, self.scene, self.move, self.again, self.power_back, self.owner_adds)


if __name__ == '__main__':
    unittest.main()
