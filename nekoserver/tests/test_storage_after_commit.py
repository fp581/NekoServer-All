"""A drive move after its commit point (the settings name the new place): the new place is the
truth from then on. Whatever finishes or undoes the move afterwards (the finish after a power cut,
an undo when setup refuses the new place, the tidying when a drive comes back) never deletes a file
that may be in no other place: the apps, a phone and a Samba share may all have written there.
Each test plays the family's writes at the moment a real one could happen."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests.foreign_files import PowerCut  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, copy_deleting, last_result, saved_journal  # noqa: E402


class AfterCommit(Jobs):
    def setUp(self):
        super().setUp()
        self.d3 = self.root / 'drives/d3'
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **{'library/tv/show.mkv': 'show', 'library/downloads/a.part': 'dl'})
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        patch = mock.patch.object(migrate, 'copy', copy_deleting)
        patch.start()
        self.addCleanup(patch.stop)

    def resume(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            return storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def finish(self):
        return storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run')

    def cut_in_setup(self, written):
        """The move passes its commit point; setup starts the apps on d3, which write
        `written` there; the power goes off before the old folders are retired."""

        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **written)
                raise PowerCut

        with mock.patch.object(storage_jobs, 'setup_again', setup), self.assertRaises(PowerCut):
            self.run_job('move', kind='movies', to='d3')
        self.assertTrue(saved_journal(self.root)['committed'])
        self.assertNotIn('retiring', saved_journal(self.root)['undo'])


class FinishAfterACut(AfterCommit):
    def test_what_the_apps_wrote_at_the_new_place_survives_the_finish(self):
        self.cut_in_setup({'library/tv/uploaded-during-setup.mkv': 'family video'})
        self.assertEqual(self.resume(), 0)
        # Docker starts at the start of the computer: the apps write on d3 again.
        self.files(self.d3, **{'library/tv/uploaded-after-boot.mkv': 'second video'})
        self.assertEqual(self.finish(), 0)
        self.assertEqual((self.d3 / 'library/tv/uploaded-during-setup.mkv').read_text(), 'family video')
        self.assertEqual((self.d3 / 'library/tv/uploaded-after-boot.mkv').read_text(), 'second video')
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_file_deleted_at_the_new_place_after_the_commit_does_not_come_back(self):
        self.cut_in_setup({'library/tv/new.mkv': 'new'})
        (self.d3 / 'library/tv/show.mkv').unlink()  # the family deleted it in Jellyfin
        self.resume()
        self.finish()
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists())
        self.assertNotIn('added at the new place', last_result(self.root)['message'])

    def test_what_was_written_at_the_old_place_after_the_last_copy_is_added_and_said(self):
        self.cut_in_setup({'library/tv/both.mkv': 'newer, at the new place'})
        self.resume()
        # An app started at the start of the computer with its old settings wrote at the old place.
        self.files(self.root / 'media', **{'library/tv/late.mkv': 'late', 'library/tv/both.mkv': 'older'})
        older = self.root / 'media/library/tv/both.mkv'
        import os

        os.utime(older, (1, 1))
        self.finish()
        self.assertEqual((self.d3 / 'library/tv/late.mkv').read_text(), 'late')
        self.assertEqual((self.d3 / 'library/tv/both.mkv').read_text(), 'newer, at the new place')
        message = last_result(self.root)['message']
        self.assertIn('added at the new place too, without deleting or replacing anything newer', message)
        self.assertIn('late.mkv', message)
        # The old place's own files are kept in the old copy, as after any move.
        old = self.root / f'media/nekoserver-old-movies-{self.request("move")["id"]}/library/tv/late.mkv'
        self.assertTrue(old.exists())


class JournalWriteFailsAtRetire(AfterCommit):
    def test_a_week_of_writes_survives_the_next_start(self):
        real = storage_jobs.Job.journal

        def journal(job, phase, committed, **undo):
            if undo.get('retiring'):
                raise OSError(28, 'No space left on device')
            return real(job, phase, committed, **undo)

        with mock.patch.object(storage_jobs.Job, 'journal', journal):
            self.run_job('move', kind='movies', to='d3')
        self.assertIn('finished at the next start', last_result(self.root)['advice'])
        self.files(self.d3, **{'library/tv/recorded-this-week.mkv': 'family video'})
        (self.d3 / 'library/tv/show.mkv').unlink()
        self.assertEqual(self.resume(), 0)
        self.finish()
        self.assertEqual((self.d3 / 'library/tv/recorded-this-week.mkv').read_text(), 'family video')
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists(), 'a file deleted this week came back')
        self.assertEqual(last_result(self.root)['state'], 'resumed')


class MoveBackToACopyThatMayBeNewer(AfterCommit):
    """Films moved to d3 and recorded onto it for weeks; d3 is unplugged and the owner moves
    them back from it (the way out of a lost drive). When d3 comes back its films folders hold
    the weeks of recordings, which are in no other place."""

    A, B, C = 'a' * 16, 'b' * 16, 'c' * 16

    def job_with(self, id_, job, **fields):
        return storage_jobs.run_request(
            dict(self.request(job, **fields), id=id_),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
            out=lambda *_: None,
        )

    def returned_copy(self):
        self.assertEqual(self.job_with(self.A, 'move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.files(self.d3, **{'library/tv/recorded-after-the-move.mkv': 'only here'})
        self.unplug('d3')
        self.assertEqual(self.job_with(self.B, 'back', kind='movies', copy=self.A), 0)
        self.config = self.saved()
        # Added on the media drive after the move back.
        self.files(self.root / 'media', **{'library/tv/recorded-since.mkv': 'on media'})
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        copies = storage_jobs.old_copies(self.config, measure=lambda _p: 0)
        return next(c for c in copies if c['place'] == 'd3')

    def test_the_returned_copy_is_marked_as_holding_newer_files(self):
        found = self.returned_copy()
        self.assertEqual(found['copy'], self.B)
        self.assertIn(found['path'], storage_jobs.newer_copies(self.root / 'state'))
        words = storage_jobs.newer_words(self.root / 'state', found['path'])
        self.assertIn('may be in no other place', words)
        self.assertIn('while it was away', words)

    def test_move_back_to_it_keeps_both_sets_and_deletes_nothing(self):
        found = self.returned_copy()
        self.assertEqual(self.job_with(self.C, 'back', kind='movies', copy=found['copy'], beside_ok=True), 0)
        tv = self.d3 / 'library/tv'
        self.assertEqual((tv / 'recorded-after-the-move.mkv').read_text(), 'only here')
        self.assertEqual((tv / 'recorded-since.mkv').read_text(), 'on media')
        message = last_result(self.root)['message']
        self.assertIn('nothing in it was deleted', message)
        self.assertNotIn(found['path'], storage_jobs.newer_copies(self.root / 'state'))

    def test_a_file_that_differs_is_kept_beside_the_new_one(self):
        found = self.returned_copy()
        both = Path(found['path']) / 'library/tv/show.mkv'
        both.write_text('changed on d3 before it went away')
        import os

        os.utime(both, (1, 1))  # older than the one on media
        self.job_with(self.C, 'back', kind='movies', copy=found['copy'], beside_ok=True)
        tv = self.d3 / 'library/tv'
        self.assertEqual((tv / 'show.mkv').read_text(), 'show')
        kept = tv / ('show.mkv' + storage_jobs.KEPT.format(id=self.C))
        self.assertEqual(kept.read_text(), 'changed on d3 before it went away')
        self.assertIn('1 file', last_result(self.root)['message'])

    def test_an_ordinary_old_copy_still_follows_what_was_deleted_since(self):
        # The old copy is exactly what the move copied (its record says so): a film deleted
        # after the move is not brought back by Move back.
        self.assertEqual(self.job_with(self.A, 'move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        (self.d3 / 'library/tv/show.mkv').unlink()
        self.files(self.d3, **{'library/tv/new.mkv': 'new'})
        self.assertEqual(self.job_with(self.B, 'back', kind='movies', copy=self.A), 0)
        tv = self.root / 'media/library/tv'
        self.assertFalse((tv / 'show.mkv').exists())
        self.assertEqual((tv / 'new.mkv').read_text(), 'new')
        self.assertNotIn('nothing in it was deleted', last_result(self.root)['message'])

    def test_a_file_saved_into_an_ordinary_old_copy_survives_move_back(self):
        self.assertEqual(self.job_with(self.A, 'move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        old = self.root / f'media/nekoserver-old-movies-{self.A}'
        self.files(old, **{'library/tv/saved-into-the-old-copy.mkv': 'only here'})
        self.assertEqual(self.job_with(self.B, 'back', kind='movies', copy=self.A), 0)
        self.assertEqual((self.root / 'media/library/tv/saved-into-the-old-copy.mkv').read_text(), 'only here')
        self.assertIn('nothing in it was deleted', last_result(self.root)['message'])


class UndoWithTheNewDriveAway(AfterCommit):
    """Setup refuses the new place because the new drive dropped off during it, after the apps
    it started had written there: the move is undone, but nothing can be copied back from a
    drive that is away."""

    def refused_with_d3_gone(self):
        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **{'library/tv/uploaded-during-setup.mkv': 'family video'})
                self.unplug('d3')
                raise RuntimeError('the media step failed: d3 is not there')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        return last_result(self.root)

    def test_the_result_says_what_stays_on_the_drive_that_is_away(self):
        result = self.refused_with_d3_gone()
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertNotIn('Nothing was changed', result['message'])
        self.assertIn('What the apps wrote there after the switch stays on Extra drive d3', result['message'])
        self.assertIsNone(saved_journal(self.root))

    def test_what_the_apps_wrote_comes_back_when_the_drive_does(self):
        self.refused_with_d3_gone()
        (self.root / 'media/library/tv/show.mkv').unlink()  # deleted on media since: stays deleted
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        tv = self.root / 'media/library/tv'
        self.assertEqual((tv / 'uploaded-during-setup.mkv').read_text(), 'family video')
        self.assertFalse((tv / 'show.mkv').exists(), "the move's own copy brought a deleted film back")
        # The rest of what the move put on d3 is an old copy the page offers to delete.
        found = [c for c in storage_jobs.old_copies(self.config, measure=lambda _p: 0) if c['place'] == 'd3']
        self.assertEqual(len(found), 1)
        self.assertIn('copied back', storage_jobs.newer_words(self.root / 'state', found[0]['path']))
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])
        # A later move to d3 is not refused for what the first one left.
        self.assertEqual(self.run_job('move', kind='movies', to='d3', id='f' * 16), 0, last_result(self.root))

    def test_the_drive_still_away_keeps_the_work_waiting(self):
        self.refused_with_d3_gone()
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        self.assertEqual([e['job'] for e in storage_jobs.waiting(self.root / 'state')], ['bring_back'])

    def test_a_move_undone_because_the_new_drive_went_after_the_switch_brings_its_writes_back(self):
        real = storage_jobs.Job.commit

        def commit(job, phase, change, **undo):
            real(job, phase, change, **undo)
            if phase == 'switch':
                self.files(self.d3, **{'library/tv/saved-right-after.mkv': 'from the phone'})
                self.unplug('d3')

        with mock.patch.object(storage_jobs.Job, 'commit', commit):
            self.run_job('move', kind='movies', to='d3')
        message = last_result(self.root)['message']
        self.assertIn('copies it back', message)
        self.assertNotIn('Nothing was changed', message)
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        self.assertEqual((self.root / 'media/library/tv/saved-right-after.mkv').read_text(), 'from the phone')


class UndoAfterTheSwitch(AfterCommit):
    """Setup refuses the new place after the switch: the move is undone. What is at the new place
    is copied back to the old one, and the new copy is deleted only when everything in it is
    provably at the old place too."""

    def refused(self, written=None, during_undo=None):
        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **(written or {}))
                raise RuntimeError('the media step failed')

        real = storage_jobs.take_out_of_place

        def take_out(job, *args):
            if during_undo:
                during_undo()
            return real(job, *args)

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch.object(storage_jobs, 'take_out_of_place', take_out),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        return last_result(self.root)['message']

    def test_what_the_apps_wrote_is_copied_back_and_the_new_copy_goes(self):
        message = self.refused({'library/tv/uploaded-during-setup.mkv': 'family video'})
        self.assertEqual((self.root / 'media/library/tv/uploaded-during-setup.mkv').read_text(), 'family video')
        self.assertFalse(list(self.d3.glob('nekoserver-new-*')))
        self.assertIn('Nothing was changed', message)

    def test_a_save_between_the_copy_back_and_the_delete_is_kept_and_named(self):
        def samba_save():
            self.files(self.d3, **{'library/tv/saved-over-samba.mkv': 'only here'})

        message = self.refused(during_undo=samba_save)
        found = list(self.root.rglob('saved-over-samba.mkv'))
        self.assertEqual(len(found), 1, 'the save was deleted')
        kept = next(self.d3.glob('nekoserver-new-*'))
        self.assertIn(str(kept), message)
        self.assertNotIn('Nothing was changed', message)

    def test_a_file_that_differs_at_the_old_place_is_kept_beside(self):
        self.refused({'library/tv/show.mkv': 'edited at the new place'})
        tv = self.root / 'media/library/tv'
        self.assertEqual((tv / 'show.mkv').read_text(), 'edited at the new place')
        self.assertEqual(
            (tv / ('show.mkv' + storage_jobs.KEPT.format(id=self.request('move')['id']))).read_text(), 'show'
        )


class TrueWordsAndWaysOut(AfterCommit):
    def test_an_undone_move_back_says_what_it_did_to_the_old_copy(self):
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.differ.append('show.mkv')
        self.assertEqual(self.run_job('back', kind='movies', copy=ID, id='e' * 16), 1)
        message = last_result(self.root)['message']
        self.assertNotIn('Nothing was changed', message)
        self.assertIn('The old copy on Media and backups drive was being brought up to date', message)
        self.assertIn('The settings were not changed', message)

    def test_a_move_back_refused_before_it_began_still_promises_nothing_changed(self):
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        with (
            mock.patch.object(storage_jobs, 'free_bytes', return_value=0),
            mock.patch.object(storage_jobs, 'du', return_value=10**12),
        ):
            self.assertEqual(self.run_job('back', kind='movies', copy=ID, id='e' * 16), 1)
        self.assertIn('Nothing was changed', last_result(self.root)['message'])

    def test_a_folder_that_holds_files_already_is_named_with_the_way_out(self):
        self.files(self.d3, **{'library/tv/left-there.mkv': 'x'})
        (self.d3 / 'nekoserver-new-movies-1111111111111111/library').mkdir(parents=True)
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        message = last_result(self.root)['message']
        self.assertIn(f'{self.d3}/library/tv holds files already (left-there.mkv)', message)
        self.assertIn('look in that folder', message)
        self.assertIn(f'{self.d3}/nekoserver-new-movies-1111111111111111', message)
        self.assertIn('Nothing was changed', message)

    def test_an_rc12_move_back_from_a_lost_drive_cut_in_its_switch_says_the_way_out(self):
        # The films are on d3, which is lost; the old copy on media was being put in place.
        self.config['locations'] = {'movies': 'd3', 'music': 'media'}
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        copy = '1' * 16
        staging = self.root / f'media/nekoserver-new-movies-{ID}'
        (staging / 'library').mkdir(parents=True)
        (self.root / 'media/library/tv').rename(staging / 'library/tv')
        (staging / 'library/tv').rename(self.root / 'media/library/tv')  # the switch moved it in place
        self.unplug('d3')
        job = storage_jobs.Job(
            self.request('back', kind='movies', copy=copy),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        job.journal('switch', False, staging=str(staging), here='d3', to='media', here_away=True)
        self.assertEqual(self.resume(), 0)
        message = last_result(self.root)['message']
        old = self.root / f'media/nekoserver-old-movies-{copy}'
        self.assertTrue(old.is_dir())
        self.assertIn(f'put them back into {old}', message)
        self.assertIn('press Move back again', message)
