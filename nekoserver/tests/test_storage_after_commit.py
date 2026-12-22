"""A drive move after its commit point (the settings name the new place): the new place is the
truth from then on. Whatever finishes or undoes the move afterwards (the finish after a power cut,
an undo when setup refuses the new place, the tidying when a drive comes back) never deletes a file
that may be in no other place: the apps, a phone and a Samba share may all have written there.
Each test plays the family's writes at the moment a real one could happen."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage_jobs  # noqa: E402
from tests.foreign_files import PowerCut  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, copy_deleting, last_result, promises_nothing_changed, saved_journal  # noqa: E402


class AfterCommit(Jobs):
    def setUp(self):
        super().setUp()
        self.d3 = self.root / 'drives/d3'
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **{'library/tv/show.mkv': 'show', 'library/downloads/a.part': 'dl'})
        for path in self.settings:
            path.write_text(json.dumps(self.config))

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
        self.assertIn('NekoServer copied them to the new place without deleting anything there', message)
        self.assertIn('late.mkv', message)
        # The old place's own files are kept in the old copy, as after any move.
        old = self.root / f'media/nekoserver-old-movies-{self.request("move")["id"]}/library/tv/late.mkv'
        self.assertTrue(old.exists())


class CutAfterSetup(AfterCommit):
    def test_a_finish_after_setup_ran_never_stops_the_apps_again(self):
        def cut(job, kind, here):
            raise PowerCut

        with mock.patch.object(storage_jobs, 'retire_old', cut), self.assertRaises(PowerCut):
            self.run_job('move', kind='movies', to='d3')
        self.assertTrue(saved_journal(self.root)['undo']['set_up'])
        self.resume()
        stops = []

        def stop_writers(out=print, note=None, own=()):
            stops.append(1)
            return []

        with mock.patch('migrate.stop_writers', stop_writers):
            self.assertEqual(self.finish(), 0)
        self.assertEqual(stops, [], 'the apps run on the new place already: never stopped again')
        self.assertIsNone(saved_journal(self.root))
        self.assertTrue((self.root / f'media/nekoserver-old-movies-{ID}/library/tv/show.mkv').exists())


class NoRoomForTheLateWrites(AfterCommit):
    def test_a_finish_without_room_for_what_came_late_says_so_before_it_copies(self):
        import migrate

        self.cut_in_setup({})
        self.resume()
        self.files(self.root / 'media', **{'library/tv/late.mkv': 'late'})
        with (
            mock.patch.object(storage_jobs, 'du', return_value=10**12),
            mock.patch.object(storage_jobs, 'free_bytes', return_value=10**9),
            mock.patch.object(migrate, 'copy') as copied,
        ):
            self.assertEqual(self.finish(), 0)
        copied.assert_not_called()
        message = last_result(self.root)['message']
        self.assertIn('Extra drive d3 is full', message)
        self.assertIn('1.1 TB', message)
        self.assertTrue((self.root / f'media/nekoserver-old-movies-{ID}/library/tv/late.mkv').exists())


class JournalWriteFailsAtRetire(AfterCommit):
    def test_a_week_of_writes_survives_the_next_start(self):
        real = storage_jobs.Job.journal

        def journal(job, phase, committed, **undo):
            if undo.get('retiring'):
                raise OSError(28, 'No space left on device')
            return real(job, phase, committed, **undo)

        with mock.patch.object(storage_jobs.Job, 'journal', journal):
            self.run_job('move', kind='movies', to='d3')
        self.assertIn('finishes it at the next start', last_result(self.root)['advice'])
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
        words = storage_jobs.newer_words(storage_jobs.newer_why(self.root / 'state').get(found['path']))
        self.assertIn('may exist only in this old copy', words)
        self.assertIn('was not connected when your files were switched back from it', words)

    def test_move_back_to_it_is_refused_with_the_way_that_is_open(self):
        found = self.returned_copy()
        before = sorted(p.relative_to(found['path']) for p in Path(found['path']).rglob('*'))
        self.assertEqual(self.job_with(self.C, 'back', kind='movies', copy=found['copy'], beside_ok=True), 1)
        message = last_result(self.root)['message']
        self.assertIn('Switching back to this old copy is not offered', message)
        self.assertIn('what your apps saved on this drive before the drive was disconnected', message)
        self.assertIn('press Move to… and choose Extra drive d3', message)
        self.assertIn('Nothing was changed', message)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')
        self.assertEqual(sorted(p.relative_to(found['path']) for p in Path(found['path']).rglob('*')), before)
        self.assertEqual(self.saved()['locations']['movies'], 'media')

    def test_the_ordinary_move_to_that_drive_copies_beside_it_and_changes_nothing_in_it(self):
        found = self.returned_copy()
        both = Path(found['path']) / 'library/tv/show.mkv'
        both.write_text('changed on d3 before it went away')
        look = storage_jobs.old_copy_row(self.config, self.root / 'state', found)
        self.assertEqual(look['instead'], 'd3')
        self.assertIn('Switching back to this old copy is not offered', look['back_why_not'])
        self.assertEqual(
            self.job_with(self.C, 'move', kind='movies', to='d3', beside_ok=True), 0, last_result(self.root)
        )
        tv = self.d3 / 'library/tv'
        self.assertEqual((tv / 'recorded-since.mkv').read_text(), 'on media')
        self.assertEqual((tv / 'show.mkv').read_text(), 'show')
        # The old copy is as it was: what only it has is still there, for the owner to look at.
        self.assertEqual(both.read_text(), 'changed on d3 before it went away')
        self.assertEqual((Path(found['path']) / 'library/tv/recorded-after-the-move.mkv').read_text(), 'only here')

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

    def test_a_file_saved_into_an_ordinary_old_copy_stops_move_back_and_survives(self):
        self.assertEqual(self.job_with(self.A, 'move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        old = self.root / f'media/nekoserver-old-movies-{self.A}'
        self.files(old, **{'library/tv/saved-into-the-old-copy.mkv': 'only here'})
        self.assertEqual(self.job_with(self.B, 'back', kind='movies', copy=self.A), 1)
        self.assertIn('Something in it changed after the move', last_result(self.root)['message'])
        self.assertEqual((old / 'library/tv/saved-into-the-old-copy.mkv').read_text(), 'only here')
        self.assertEqual(self.job_with(self.C, 'move', kind='movies', to='media'), 0, last_result(self.root))
        self.assertEqual((old / 'library/tv/saved-into-the-old-copy.mkv').read_text(), 'only here')


class OldCopyWithoutARecord(AfterCommit):
    def test_an_old_copy_no_record_vouches_for_is_never_moved_back_into(self):
        old = self.root / f'drives/d3/nekoserver-old-movies-{ID}'
        self.files(old, **{'library/tv/show.mkv': 'from an earlier release', 'library/tv/only-here.mkv': 'only here'})
        self.assertEqual(self.run_job('back', kind='movies', copy=ID), 1)
        message = last_result(self.root)['message']
        self.assertIn('no list of what it held', message)
        self.assertIn('Nothing was changed', message)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')
        self.assertEqual((old / 'library/tv/show.mkv').read_text(), 'from an earlier release')
        [found] = storage_jobs.old_copies(self.config, measure=lambda _p: 0)
        self.assertEqual(storage_jobs.old_copy_row(self.config, self.root / 'state', found)['instead'], 'd3')

    def test_a_late_write_kept_in_the_old_copy_stops_move_back(self):
        self.cut_in_setup({})
        self.resume()
        self.files(self.root / 'media', **{'library/tv/late.mkv': 'written at the old place after the cut'})
        self.finish()
        self.config = self.saved()
        old = self.root / f'media/nekoserver-old-movies-{ID}'
        (self.d3 / 'library/tv/late.mkv').write_text('changed at the new place since')
        self.assertEqual(self.run_job('back', kind='movies', copy=ID, id='e' * 16), 1)
        self.assertIn('Something in it changed after the move', last_result(self.root)['message'])
        self.assertEqual((old / 'library/tv/late.mkv').read_text(), 'written at the old place after the cut')


class RetireNeverReplaces(AfterCommit):
    def test_moving_folders_aside_never_renames_over_what_the_old_copy_holds(self):
        old = self.root / f'media/nekoserver-old-movies-{ID}/library/tv'
        self.files(old, **{'show.mkv': 'already in the old copy, only here'})
        with self.assertRaises(OSError):
            storage_jobs.retire_folders(self.config, 'movies', 'media', ID)
        self.assertEqual((old / 'show.mkv').read_text(), 'already in the old copy, only here')
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')


class UndoBeforeTheCommit(AfterCommit):
    def test_a_new_copy_written_into_while_it_is_put_back_is_kept(self):
        real_commit, real_take = storage_jobs.Job.commit, storage_jobs.take_out_of_place

        def commit(job, phase, change, **undo):
            if phase == 'switch':
                raise OSError('Read-only file system')
            return real_commit(job, phase, change, **undo)

        def take_out(job, kind, to, staging, placed):
            done = real_take(job, kind, to, staging, placed)
            (staging / 'library/tv/show.mkv').write_text('written into it while it was put back')
            return done

        with (
            mock.patch.object(storage_jobs.Job, 'commit', commit),
            mock.patch.object(storage_jobs, 'take_out_of_place', take_out),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        found = [p.read_text() for p in self.d3.rglob('show.mkv')]
        self.assertEqual(found, ['written into it while it was put back'])
        self.assertIn('did not delete the copy it made', last_result(self.root)['message'])


class PromiseByItsCode(AfterCommit):
    """Whether the words of a job that stopped may still say nothing was changed is decided by the
    promise's code (storage_jobs.Said), never by finding its words: in other words, an undo that
    kept something takes the promise back all the same, and the result keeps the code."""

    REWORDED = {'nothing_changed': "Rien n'a été changé", 'as_before': 'Tout est comme avant'}

    def stopped(self, job_id, words, undo=storage_jobs.undo_move):
        """A move stopped at its commit point (with a promise that nothing was changed) while
        something is saved into its new copy as it is put back, so its undo keeps that copy; the
        promises said as `words` say them. Its result."""
        real_commit, real_take = storage_jobs.Job.commit, storage_jobs.take_out_of_place

        def commit(job, phase, change, **undo_fields):
            if phase == 'switch':
                raise storage_jobs.Stop('The settings could not be written.' + storage_jobs.AND_NOTHING_CHANGED)
            return real_commit(job, phase, change, **undo_fields)

        def take_out(job, kind, to, staging, placed):
            done = real_take(job, kind, to, staging, placed)
            (staging / 'library/tv/show.mkv').write_text('written into it while it was put back')
            return done

        with (
            mock.patch.object(storage_jobs.Job, 'commit', commit),
            mock.patch.object(storage_jobs, 'take_out_of_place', take_out),
            mock.patch.dict(storage_jobs.PROMISE_WORDS, words),
            mock.patch.object(storage_jobs, 'undo_move', undo),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3', id=job_id), 1)
        self.flagged.clear()  # promises said in other words on purpose: their code is what is checked here
        return last_result(self.root)

    def assert_no_promise(self, message):
        for promised in (storage_jobs.PROMISE_WORDS['nothing_changed'], *self.REWORDED.values()):
            self.assertNotIn(promised, message)

    def test_a_kept_new_copy_takes_the_promise_back_in_whatever_words(self):
        for job_id, words in (('a' * 16, {}), ('b' * 16, self.REWORDED)):
            with self.subTest(words=words):
                result = self.stopped(job_id, words)
                self.assertEqual(result['promise'], 'files_and_settings_kept')
                self.assert_no_promise(result['message'])
                self.assertIn('did not delete the copy it made', result['message'])

    def test_an_undo_that_stops_too_never_promises_in_whatever_words(self):
        def stuck(job):
            raise OSError(30, 'Read-only file system')

        for job_id, words in (('a' * 16, {}), ('b' * 16, self.REWORDED)):
            with self.subTest(words=words):
                message = self.stopped(job_id, words, undo=stuck)['message']
                self.assertIn('The change stopped (The settings could not be written)', message)
                self.assertIn('undoing what it had done stopped too', message)
                self.assert_no_promise(message)
                # The next move is not held up by this one, nor by what it left on d3.
                (self.root / 'state' / storage_jobs.JOURNAL).unlink()
                shutil.rmtree(self.d3)
                self.d3.mkdir()


class ChangedEntriesAreListed(AfterCommit):
    def test_an_entry_of_the_moves_changed_before_the_undo_is_left_listed_and_deletable(self):
        real_commit = storage_jobs.Job.commit

        def commit(job, phase, change, **undo):
            if phase == 'switch':
                (self.d3 / 'library/tv/show.mkv').write_text('changed at the new place before the undo')
                raise OSError('Read-only file system')
            return real_commit(job, phase, change, **undo)

        with mock.patch.object(storage_jobs.Job, 'commit', commit):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertIn('The Drives page lists them', last_result(self.root)['message'])
        [row] = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1)
        self.assertEqual(
            (row['path'], row['names'], row['delete_why_not']), (str(self.d3 / 'library/tv'), ['show.mkv'], None)
        )
        self.assertEqual(
            self.run_job(
                'delete_old', kind='movies', copy=row['id'], confirm=row['delete_words'], id='e' * 16, saved_ok=True
            ),
            0,
        )
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists())
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')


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
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('What the apps saved there after the switch stays on Extra drive d3', result['message'])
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
        self.assertIn(
            'back to your files',
            storage_jobs.newer_words(storage_jobs.newer_why(self.root / 'state').get(found[0]['path'])),
        )
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])
        # A later move to d3 is not refused for what the first one left.
        self.assertEqual(self.run_job('move', kind='movies', to='d3', id='f' * 16), 0, last_result(self.root))

    def test_a_newer_file_where_the_files_are_now_is_not_replaced_by_what_comes_back(self):
        import os

        self.refused_with_d3_gone()
        newer = self.root / 'media/library/tv/uploaded-during-setup.mkv'
        self.files(self.root / 'media', **{'library/tv/uploaded-during-setup.mkv': 'saved again on media, newest'})
        os.utime(newer, (4_000_000_000, 4_000_000_000))
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        self.assertEqual(newer.read_text(), 'saved again on media, newest')
        found = sorted(p.read_text() for p in self.d3.rglob('uploaded-during-setup.mkv'))
        self.assertEqual(found, ['family video'], 'the version from d3 stays in its old copy')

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
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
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

    def test_what_the_apps_wrote_is_copied_back_and_the_new_copy_is_kept_and_listed(self):
        message = self.refused({'library/tv/uploaded-during-setup.mkv': 'family video'})
        self.assertEqual((self.root / 'media/library/tv/uploaded-during-setup.mkv').read_text(), 'family video')
        # The apps used it after the switch: the undo never deletes it (the fifth review, D2a).
        [kept] = self.d3.glob('nekoserver-new-*')
        rows = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 0)
        self.assertIn(str(kept), [r['path'] for r in rows])
        self.assertIn('was copied back to Media and backups drive', message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))

    def test_a_save_between_the_copy_back_and_the_delete_is_kept_and_named(self):
        def samba_save():
            self.files(self.d3, **{'library/tv/saved-over-samba.mkv': 'only here'})

        message = self.refused(during_undo=samba_save)
        found = list(self.root.rglob('saved-over-samba.mkv'))
        self.assertEqual(len(found), 1, 'the save was deleted')
        kept = next(self.d3.glob('nekoserver-new-*'))
        self.assertIn(str(kept), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))

    def test_a_file_that_differs_at_the_old_place_is_kept_in_a_folder_of_its_own(self):
        message = self.refused({'library/tv/show.mkv': 'edited at the new place'})
        tv = self.root / 'media/library/tv'
        self.assertEqual((tv / 'show.mkv').read_text(), 'edited at the new place')
        kept = self.root / f'media/nekoserver-kept-movies-{ID}-1'
        self.assertEqual((kept / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual(sorted(p.name for p in tv.iterdir()), ['show.mkv'], 'nothing put beside the films')
        self.assertIn(str(kept), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        rows = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 4)
        [row] = [r for r in rows if r['path'] == str(kept)]
        self.assertIsNone(row['delete_why_not'])

    def test_a_file_the_copy_back_could_not_bring_keeps_the_new_copy(self):
        import migrate

        def stopped(source, target, final=False, **named):
            if named.get('keep_in'):
                raise migrate.CopyStopped(23, 'rsync: some files could not be copied', target)
            return copy_deleting(source, target, final=final, **named)

        with mock.patch.object(migrate, 'copy', stopped):
            message = self.refused({'library/tv/show.mkv': 'edited at the new place, longer'})
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')
        [kept] = list(self.d3.glob('nekoserver-new-*'))
        self.assertEqual((kept / 'library/tv/show.mkv').read_text(), 'edited at the new place, longer')
        self.assertIn('could not all be copied back', message)
        self.assertIn(str(kept), message)
        # The technical detail stays last, after where the copy is set aside.
        self.assertTrue(message.endswith('rsync said: rsync: some files could not be copied'), message)
        self.assertLess(message.index(str(kept)), message.index('Technical detail'))

    def test_why_the_copy_back_stopped_is_read_from_an_older_releases_journal_too(self):
        """A journal an older release wrote has the words and the detail in one string."""
        job = storage_jobs.Job(
            {'id': ID, 'job': 'move', 'kind': 'movies', 'to': 'd3'},
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        why = 'A file could not be copied, moved or read. Technical detail: ' + COPY_STOPPED
        for fields in (
            {'not_copied_back': why},
            storage_jobs.not_copied_back_fields(
                storage_jobs.Said('A file could not be copied, moved or read.', detail=COPY_STOPPED)
            ),
        ):
            with self.subTest(fields=sorted(fields)):
                job.journal('unswitch', True, here='media', to='d3', kept=str(self.d3 / 'kept'), **fields)
                said = storage_jobs.undone_words(job, storage_jobs.unswitch_words(job, 'movies', 'media', 'd3', 'no'))
                self.assertTrue(str(said).endswith('Technical detail: ' + COPY_STOPPED), str(said))
                self.assertIn('It is set aside in', str(said))


COPY_STOPPED = 'The copy did not finish. rsync said: rsync: some files could not be copied'


class TrueWordsAndWaysOut(AfterCommit):
    def test_an_undone_move_back_says_what_it_did_to_the_old_copy(self):
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.differ.append('show.mkv')
        self.assertEqual(self.run_job('back', kind='movies', copy=ID, id='e' * 16), 1)
        message = last_result(self.root)['message']
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('The old copy on Media and backups drive was being brought up to date', message)
        self.assertIn('Your settings were not changed', message)
        self.assertIn(last_result(self.root)['promise'], ('settings_kept', 'files_and_settings_kept'))

    def test_a_move_back_refused_before_it_began_still_promises_nothing_changed(self):
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        with (
            mock.patch.object(storage_jobs, 'free_bytes', return_value=0),
            mock.patch.object(storage_jobs, 'du', return_value=10**12),
        ):
            self.assertEqual(self.run_job('back', kind='movies', copy=ID, id='e' * 16), 1)
        self.assertIn('Nothing was changed', last_result(self.root)['message'])
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')

    def test_a_folder_that_holds_files_already_is_named_with_the_way_out(self):
        self.files(self.d3, **{'library/tv/left-there.mkv': 'x'})
        self.files(self.d3, **{'nekoserver-new-movies-1111111111111111/library/tv/x.mkv': 'left by a move'})
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        message = last_result(self.root)['message']
        self.assertIn(f'{self.d3}/library/tv already holds files (left-there.mkv)', message)
        self.assertIn('Look in that folder', message)
        self.assertIn(f'{self.d3}/nekoserver-new-movies-1111111111111111', message)
        self.assertIn('Nothing was changed', message)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')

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
        self.assertIn('so switching back to it is not offered any more', message)
        # With the drive it came from away nothing there is provably the job's: shown as information
        # (the fourth review, 895), never offered for a delete (the fifth review, 908).
        self.assertIn('Look at them on the server', message)
        self.assertEqual(storage_jobs.kept_rows(self.config, self.root / 'state', lambda _p: 0), [])
        self.assertTrue(storage_jobs.found_rows(self.config, self.root / 'state'))
