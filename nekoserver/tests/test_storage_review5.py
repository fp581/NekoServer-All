"""The fifth outside review of the drive jobs (bug ledger rows 908 to 916), each finding run with the
REAL rsync (test_storage_real_rsync's harness), as the reviewer's scripts ran it:

- 908, 914: what NekoServer merely finds on a drive is shown as information only, never with a
  Delete button, and never for its own folders, the backups, a change at work or a one-drive server.
- 909, 911: a change takes no whole-library read (rsync's quick check); the undo after the switch
  keeps the new copy; Move back sets aside what it replaces in the old copy; Delete without the tick
  compares contents first.
- 910, 912, 913, 914: every entry point leaves a result; Cancel after a cut before setup leaves the
  old folders the apps still use; a renamed old copy gets its name back once its drive is back;
  system errors are said in plain words with the raw text at the end.
- 915: the waiting tidying writes the old copy's record.
- 916: the fifth round's mutation survivors (N1-N29)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests.foreign_files import PowerCut  # noqa: E402
from tests.test_storage_jobs import ID, last_result, promises_nothing_changed, saved_journal  # noqa: E402
from tests.test_storage_real_rsync import ID2, ID3, ID4  # noqa: E402
from tests.test_storage_review4 import FILMS_WORDS, UP, Review4  # noqa: E402

# What a real install leaves on the apps drive and the media drive (setup's modules, the runtime and
# the backups): NekoServer's own folders, none of them a set-aside file.
SSD_OWN = {
    'backups/immich-database/immich-2026-12-20.sql.gz': 'weekly Immich database copy',
    'backups/monthly/2026-12/manifest.json': 'the monthly run',
    'backups/maintenance-work/run-7/sealed-config.tar': 'an update way back',
    'installer/recovery.lock': '',
    'installer/places.json': '{}',
    'nekoserver-control/state.json': '{}',
    'apps/immich/upload/x.jpg': 'app data',
    'docker/volumes/x': 'docker',
    'photos/immich-library/upload/a.jpg': 'a photo',
}
MEDIA_OWN = {
    'library/movies/Up (2009)/Up.mkv': 'up',
    'library/tv/Show/e1.mkv': 'e1',
    'library/downloads/incomplete/x.part': 'dl',
    'library/downloads/music/s.flac': 'song download',
    'library/music/Album/a.flac': 'a song',
    'photos/archive/2026/a.jpg': 'the archive',
    'backups/apps/immich/db.sql.gz': 'app backup',
    'backups/host/host.tar': 'host backup',
}


class Review5(Review4):
    def offered_for_delete(self):
        copies, rows = self.look_rows()
        return [c['path'] for c in copies] + [r['path'] for r in rows]

    def found(self):
        return storage_jobs.found_rows(self.saved() if self.settings[0].exists() else self.config, self.state)


class NothingToDeleteOnAFreshServer(Review5):
    """908 and D1: a fresh two-drive server offers nothing to delete, and shows nothing as found."""

    def test_a_fresh_server(self):
        self.files(self.root / 'ssd', **SSD_OWN)
        self.files(self.root / 'media', **MEDIA_OWN)
        self.save_config()
        self.assertEqual(self.offered_for_delete(), [])
        self.assertEqual(self.found(), [])
        rows = storage_jobs.kept_rows(self.config, self.state, measure=lambda _p: 0)
        self.assertEqual(rows, [])

    def test_the_backups_are_never_shown_on_any_drive(self):
        self.files(self.root / 'ssd', **SSD_OWN)
        self.files(self.d3, **{'backups/old/x.tar': 'left on d3', 'photos/archive/a.jpg': 'left on d3'})
        self.save_config()
        self.assertEqual(self.found(), [])

    def test_a_kind_folder_on_another_drive_is_information_only(self):
        self.files(self.root / 'media', **UP)
        self.files(self.d3, **{'library/movies/Kept (2026)/k.mkv': 'left on d3'})
        self.save_config()
        [row] = self.found()
        self.assertEqual(row['path'], str(self.d3 / 'library/movies'))
        self.assertNotIn('id', row)
        self.assertIn('does not use these files', row['words'])
        self.assertEqual(self.offered_for_delete(), [])


class FoundAllowRule(Review5):
    """D1, N14-N18: what is never shown as found."""

    def setUp(self):
        super().setUp()
        self.files(self.root / 'media', **UP)
        self.files(self.d3, **{'library/movies/Kept (2026)/k.mkv': 'left on d3'})
        self.save_config()

    def test_not_while_a_change_names_that_place(self):
        storage_jobs.write_state(
            storage_jobs.JOURNAL,
            {'id': ID, 'job': 'move', 'request': {'kind': 'movies'}, 'undo': {'here': 'media', 'to': 'd3'}},
            self.state,
        )
        self.assertEqual(self.found(), [])

    def test_not_one_of_the_persons_media_folders_nor_inside_or_around_one(self):
        for theirs in (self.d3 / 'library/movies', self.d3 / 'library', self.d3 / 'library/movies/Kept (2026)'):
            with self.subTest(theirs=theirs):
                self.config['placement'] = {'movies': {'extra': [{'path': str(theirs)}]}}
                self.save_config()
                with mock.patch('existing_media.listed_extras', lambda saved, row: [{'path': str(theirs)}]):
                    self.assertEqual(self.found(), [])

    def test_not_a_mount_point(self):
        real = os.path.ismount
        folder = str(self.d3 / 'library/movies')
        with mock.patch.object(storage_jobs.os.path, 'ismount', lambda p: str(p) == folder or real(p)):
            self.assertEqual(self.found(), [])

    def test_not_on_a_server_with_one_drive(self):
        self.files(self.d3, **{f'nekoserver-new-movies-{ID}/library/movies/x.mkv': 'left by a move'})
        with mock.patch.object(storage_jobs, 'on_one_drive', return_value=True):
            self.assertEqual(self.found(), [])

    def test_an_empty_folder_nekoserver_named_is_taken_away_not_shown(self):
        empty = self.d3 / f'nekoserver-new-movies-{ID}/library/movies'
        empty.mkdir(parents=True)
        # Any change does it first (with the waiting tidying).
        self.assertEqual(self.job('move', ID2, kind='music', to='ssd'), 0, last_result(self.root))
        self.config = self.saved()
        self.assertFalse(empty.parent.parent.exists())
        self.assertEqual([r['path'] for r in self.found()], [str(self.d3 / 'library/movies')])


class NoProofInsideAChange(Review5):
    """909, 911, D2: no --checksum in a change, the undo past the switch keeps the new copy, and Delete
    without the tick compares contents."""

    def test_the_undo_past_the_switch_reads_no_whole_library_and_keeps_its_copy(self):
        self.files(self.root / 'media', **UP)
        # Only what runs once setup refused the new place: the move's own comparison of its fresh copy
        # (with the apps stopped, before the switch) is not the undo's.
        code, result = self.refused(
            written={'library/movies/Rec/r.mkv': 'recorded on d3 during setup'}, before_setup=lambda t: t.argvs.clear()
        )
        self.assertEqual(code, 1, result)
        self.assertFalse([a for a in self.argvs if '--checksum' in a], 'no whole-library read inside a change')
        self.assertEqual((self.root / 'media/library/movies/Rec/r.mkv').read_text(), 'recorded on d3 during setup')
        rows = storage_jobs.kept_rows(self.saved(), self.state, measure=lambda _p: 0)
        [row] = [r for r in rows if 'nekoserver-new-movies' in r['path']]
        self.assertFalse(row['needs_tick'])
        self.config = self.saved()
        code = self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words'])
        self.assertEqual(code, 0, last_result(self.root))
        self.assertFalse(Path(row['path']).exists())

    def test_the_start_makes_no_checksum_call_and_no_comparison(self):
        self.files(self.root / 'media', **UP)
        real = storage_jobs.unswitch_files

        def cut(job, kind, here):
            raise PowerCut

        def setup(running):
            if running.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **{'library/movies/Rec/r.mkv': 'recorded'})
                raise RuntimeError('the media step failed')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch.object(storage_jobs, 'unswitch_files', cut),
            self.assertRaises(PowerCut),
        ):
            self.job('move', ID, kind='movies', to='d3')
        del real
        self.argvs.clear()
        with mock.patch.object(migrate, 'differences', side_effect=AssertionError('a comparison at the start')):
            self.assertEqual(self.resume(), 0)
        self.assertTrue(self.argvs, 'the start copied back')
        self.assertFalse([a for a in self.argvs if '--checksum' in a])

    def test_a_same_nanosecond_edit_at_the_old_place_is_never_lost(self):
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'RATING=1 original'})

        def setup(running):
            if running.config['locations'].get('movies') == 'd3':
                clip = self.root / 'media/library/movies/Up (2009)/Up.mkv'
                held = os.stat(clip)
                clip.write_text('RATING=5 original')
                os.utime(clip, ns=(held.st_atime_ns, held.st_mtime_ns))
                raise PowerCut

        with mock.patch.object(storage_jobs, 'setup_again', setup), self.assertRaises(PowerCut):
            self.job('move', ID, kind='movies', to='d3')
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.config = self.saved()
        [copy] = self.look_rows()[0]
        with mock.patch.object(
            storage_jobs, 'look', lambda config, state=None: {'flagged': storage_jobs.newer_why(state)}
        ):
            self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 1)
        self.assertIn(
            'missing from Films and shows now, or differs from the version there', last_result(self.root)['message']
        )
        # Looked at again with the flag set: the page shows the tick with the result, with no scan in between.
        self.assertEqual(storage_jobs.read_state(storage_jobs.LOOK, self.state)['flagged'], {copy['path']: 'only_here'})
        self.assertTrue(self.found_in_listed('RATING=5 original'))
        [copy] = self.look_rows()[0]
        self.assertTrue(copy['newer_words'], 'flagged once the comparison found it')

    def test_immich_s_own_marker_files_are_no_difference(self):
        """Immich writes the time into its markers at every start, so they always differ."""
        library = 'photos/immich-library'
        old = self.root / f'media/nekoserver-old-photos-{ID}'
        self.files(old, **{f'{library}/upload/.immich': '1', f'{library}/upload/a.jpg': 'a photo'})
        self.files(self.root / 'ssd', **{f'{library}/upload/.immich': '2', f'{library}/upload/a.jpg': 'a photo'})
        self.assertEqual(storage_jobs.only_here(self.config, 'photos', old), [])
        # Any other file is one, also with a marker's name in a folder that is not Immich's own.
        self.files(old, **{f'{library}/upload/b.jpg': 'only here', f'{library}/mine/.immich': 'only here'})
        self.assertEqual(
            sorted(storage_jobs.only_here(self.config, 'photos', old)),
            [f'{library}/mine/.immich', f'{library}/upload/b.jpg'],
        )

    def test_move_back_sets_aside_what_it_replaces_or_deletes_in_the_old_copy(self):
        self.moved(**{'library/movies/Old Film/o.mkv': 'old film'})
        (self.d3 / 'library/movies/Old Film/o.mkv').unlink()  # deleted in Jellyfin after the move
        self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 0, last_result(self.root))
        self.config = self.saved()
        rows = storage_jobs.kept_rows(self.config, self.state, measure=lambda _p: 0)
        self.assertTrue(any('nekoserver-kept-movies' in r['path'] for r in rows), rows)
        self.assertTrue(self.found_in_listed('old film'))


class AResultAtEveryEntry(Review5):
    """910, 914, D3: every entry point leaves a result; system errors in plain words."""

    def test_cancel_whose_undo_keeps_failing_ends_the_change(self):
        self.files(self.root / 'media', **UP)

        def copy(source, target, **named):
            raise migrate.CopyStopped(23, 'rsync: write failed: Read-only file system (30)', target)

        def rmtree(path, *given, **named):
            raise OSError(errno.EROFS, 'Read-only file system', str(path))

        real_copy = migrate.copy

        def final_fails(source, target, **named):
            real_copy(source, target, **named)
            if named.get('final'):
                copy(source, target)

        with mock.patch.object(migrate, 'copy', final_fails), mock.patch('shutil.rmtree', rmtree):
            self.job('move', ID, kind='movies', to='d3')
            self.assertTrue(saved_journal(self.root), last_result(self.root))
            self.job('retry', ID2)
            self.assertEqual(self.job('give_up', ID3), 1)
        result = last_result(self.root)
        self.assertIn('stopped trying', result['message'])
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.job('move', ID4, kind='music', to='ssd'), 0, last_result(self.root))

    def test_an_unexpected_error_anywhere_leaves_a_result_and_the_journal(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        with mock.patch.object(storage_jobs, 'give_up', side_effect=OSError(errno.EIO, 'Input/output error')):
            self.assertEqual(self.job('give_up', ID3), 1)
        message = last_result(self.root)['message']
        self.assertTrue(saved_journal(self.root))
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertTrue(message.endswith('Technical detail: [Errno 5] Input/output error'), message)

    def test_the_advice_for_a_change_that_waits_names_no_button_that_is_off(self):
        """The control service refuses a scan while a change waits, so the page greys it out."""
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        with mock.patch.object(storage_jobs, 'resumed', side_effect=OSError(errno.EIO, 'Input/output error')):
            for stopped in (lambda: self.job('retry', ID2), self.resume):
                self.assertEqual(stopped(), 1)
                self.assertTrue(saved_journal(self.root))
                advice = last_result(self.root)['advice']
                self.assertNotIn('Scan for drives', advice)
                self.assertIn('restart your server', advice)
                self.assertIn('press Retry', advice)

    def test_a_read_only_drive_is_said_in_plain_words(self):
        self.moved()
        [copy] = self.look_rows()[0]
        real = os.rename

        def rename(source, target, *given, **named):
            if 'nekoserver-deleting-' in str(target):
                raise OSError(errno.EROFS, 'Read-only file system', str(source))
            return real(source, target, *given, **named)

        with mock.patch.object(storage_jobs.os, 'rename', rename):
            self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS)
        message = last_result(self.root)['message']
        self.assertIn('Media drive cannot be written to right now', message)
        self.assertEqual(message.count('Read-only file system'), 1)
        self.assertIn('Technical detail:', message)

    def test_service_names_become_app_names(self):
        self.assertEqual(
            storage_jobs.app_names('These services did not stop: nekoserver-jellyfin.service'),
            'These services did not stop: Jellyfin',
        )

    def test_the_start_leaves_a_result_when_it_crashes(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        with mock.patch.object(
            storage_jobs, 'committed_before_docker', side_effect=OSError(errno.EIO, 'Input/output error')
        ):
            self.assertEqual(self.resume(), 1)
        self.assertIn('Finishing the change at the start stopped', last_result(self.root)['message'])
        self.assertTrue(saved_journal(self.root))

    def test_a_journal_write_after_the_rename_keeps_the_journal_and_never_says_nothing_changed(self):
        self.moved()
        [copy] = self.look_rows()[0]
        real = storage_jobs.Job.journal

        def journal(job, phase, committed, **undo):
            if phase == 'delete':
                raise OSError(errno.EIO, 'Input/output error')
            return real(job, phase, committed, **undo)

        with mock.patch.object(storage_jobs.Job, 'journal', journal):
            self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 1)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertTrue(saved_journal(self.root))
        self.resume()
        self.assertTrue(Path(copy['path']).is_dir(), 'the old copy has its own name again')


class CancelBeforeSetup(Review5):
    """912, D4: Cancel after a cut before setup moves nothing aside and says where the newest files are."""

    def test_cancel_leaves_the_folders_the_apps_still_use(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/movies/Party (2026)/party.mkv': 'saved after the cut'})

        def never(out=print, note=None, own=()):
            note(['nekoserver-backup.timer'])
            raise RuntimeError('These services did not stop: nekoserver-jellyfin.service')

        with mock.patch.object(migrate, 'stop_writers', never):
            self.finish()
            self.job('retry', ID2)
        self.job('give_up', ID3)
        message = last_result(self.root)['message']
        self.assertIn('still use the old folders on Media drive', message)
        self.assertEqual(storage_jobs.waiting(self.state), [])
        self.job('look', ID4)
        self.assertEqual((self.root / 'media/library/movies/Party (2026)/party.mkv').read_text(), 'saved after the cut')


class NameBack(Review5):
    """913, D5: a renamed old copy whose drive is away at the start gets its name back once it is back."""

    def test_the_old_copys_name_comes_back(self):
        self.moved()
        [copy] = self.look_rows()[0]
        real = os.rename

        def rename(source, target, *given, **named):
            real(source, target, *given, **named)
            if 'nekoserver-deleting-' in str(target):
                raise PowerCut

        with mock.patch.object(storage_jobs.os, 'rename', rename), self.assertRaises(PowerCut):
            self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS)
        self.unplug('media')
        self.resume()
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('own name back', last_result(self.root)['message'])
        self.plug_in('media')
        self.job('look', ID3)
        self.assertTrue(Path(copy['path']).is_dir())
        self.assertIn('tidying up', last_result(self.root)['message'], 'Look again says what it did')

    def test_an_old_copy_named_later_never_comes_with_the_promise_in_whatever_words(self):
        """Whether the old copy gets its name back later decides the promise, never the words that
        say so."""
        self.moved()
        [copy] = self.look_rows()[0]
        real = os.rename

        def rename(source, target, *given, **named):
            real(source, target, *given, **named)
            if 'nekoserver-deleting-' in str(target):
                raise PowerCut

        with mock.patch.object(storage_jobs.os, 'rename', rename), self.assertRaises(PowerCut):
            self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS)
        self.unplug('media')
        with mock.patch.object(storage_jobs, 'NAMED_LATER', ' Le nom revient plus tard.'):
            self.resume()
        result = last_result(self.root)
        self.assertIn('Le nom revient plus tard.', result['message'])
        self.assertEqual(result['promise'], 'files_and_settings_kept')


class NameTaken(Review5):
    """The fifth review's b2 (rename, then the original name taken): the start says where the old copy
    is, never that everything is as it was, and writes over nothing."""

    def test_the_start_says_where_the_old_copy_is(self):
        self.moved()
        [copy] = self.look_rows()[0]
        real = os.rename

        def rename(source, target, *given, **named):
            real(source, target, *given, **named)
            if 'nekoserver-deleting-' in str(target):
                raise PowerCut

        with mock.patch.object(storage_jobs.os, 'rename', rename), self.assertRaises(PowerCut):
            self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS)
        self.files(Path(copy['path']), **{'mine.txt': 'made since'})
        self.resume()
        message = last_result(self.root)['message']
        self.assertIn('something else now has that name', message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertEqual((Path(copy['path']) / 'mine.txt').read_text(), 'made since')
        self.assertTrue(self.found_in_listed('up, a film longer than ten bytes'))


class WaitingRecord(Review5):
    """915, D6: the waiting tidying writes the old copy's record, so Move back is offered."""

    def test_move_back_is_offered_after_a_waiting_move_aside(self):
        self.files(self.root / 'media', **UP)

        def setup_then_unplugged(job):
            self.unplug('media')

        with mock.patch.object(storage_jobs, 'setup_again', setup_then_unplugged):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 0, last_result(self.root))
        self.plug_in('media')
        self.config = self.saved()
        self.job('look', ID2)
        [copy] = self.look_rows()[0]
        self.assertIsNone(copy['back_why_not'], copy['back_why_not'])


class FifthRoundChecksHeld(Review5):
    """916: the fifth round's mutation survivors, each held by a test here."""

    def renamed(self, name='nekoserver-deleting-movies-' + ID):
        old = self.root / f'media/nekoserver-old-movies-{ID}'
        gone = self.root / 'media' / name
        self.files(gone, **{'library/movies/x.mkv': 'x'})
        return old, gone

    def test_n1_never_across_folders(self):
        old, gone = self.renamed()
        storage_jobs.old_copy_named_again(self.config, {'deleting': str(gone), 'original': str(self.d3 / old.name)})
        self.assertTrue(gone.is_dir())

    def test_n2_never_over_a_taken_name(self):
        old, gone = self.renamed()
        self.files(old, **{'mine.txt': 'the owner'})
        storage_jobs.old_copy_named_again(self.config, {'deleting': str(gone), 'original': str(old)})
        self.assertTrue(gone.is_dir())
        self.assertEqual((old / 'mine.txt').read_text(), 'the owner')

    def test_n3_only_to_an_old_copy_name(self):
        old, gone = self.renamed()
        storage_jobs.old_copy_named_again(
            self.config, {'deleting': str(gone), 'original': str(self.root / 'media/library2')}
        )
        self.assertTrue(gone.is_dir())
        self.assertFalse((self.root / 'media/library2').exists())

    def test_n4_a_finish_after_the_rename_never_deletes_the_original_name(self):
        old, gone = self.renamed()
        self.files(old, **{'mine.txt': 'made since'})
        job = storage_jobs.Job(
            {'format': storage_jobs.FORMAT, 'id': ID, 'job': 'delete_old', 'kind': 'movies'},
            self.config, self.settings, self.state, self.root / 'run', out=lambda *_: None,
        )  # fmt: skip
        saved = {'undo': {'deleting': str(gone), 'renamed': True}, 'committed': True}
        storage_jobs.finish_cut_off(job, saved)
        self.assertEqual((old / 'mine.txt').read_text(), 'made since')

    def test_n7_set_aside_files_are_deleted_only_with_the_tick(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        self.files(self.d3, **{'library/movies/Up (2009)/Up.mkv': 'edited on d3, the newest one'})
        os.utime(self.d3 / 'library/movies/Up (2009)/Up.mkv', (1, 1))
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'changed at the old place after'})
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.config = self.saved()
        _, rows = self.look_rows()
        [row] = [r for r in rows if 'nekoserver-kept-' in r['path']]
        self.assertTrue(row['needs_tick'])
        self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words']), 1)
        self.assertTrue(Path(row['path']).is_dir())

    def test_n8_putting_back_never_writes_over_a_taken_name(self):
        gone = self.root / f'media/nekoserver-deleting-movies-{ID}'
        self.files(gone, **{'f.part': 'moved in'})
        self.files(self.root / 'media', **{'here/f.part': 'made since'})
        storage_jobs.set_aside_put_back(
            self.config, {'deleting': str(gone), 'moving': [str(self.root / 'media/here/f.part')]}
        )
        self.assertEqual((self.root / 'media/here/f.part').read_text(), 'made since')
        self.assertEqual((gone / 'f.part').read_text(), 'moved in')

    def test_n20_an_old_copy_is_flagged_also_while_the_files_drive_is_away(self):
        self.moved()
        old = self.root / f'media/nekoserver-old-movies-{ID}'
        self.files(old, **{'library/movies/Rescued/r.mkv': 'by hand'})
        self.unplug('d3')
        [copy] = self.look_rows()[0]
        self.assertTrue(copy['newer_words'])

    def test_n23_no_tidying_while_a_change_waits(self):
        self.files(self.root / 'media', **UP)
        storage_jobs.wait_for(self.state, {'job': 'retire', 'kind': 'movies', 'here': 'media', 'id': ID})
        self.config['locations']['movies'] = 'd3'
        self.save_config()
        storage_jobs.write_state(
            storage_jobs.JOURNAL, {'id': ID2, 'job': 'move', 'request': {'kind': 'music'}, 'undo': {}}, self.state
        )
        job = storage_jobs.Job(
            {'format': storage_jobs.FORMAT, 'id': ID3, 'job': 'look'},
            self.config, self.settings, self.state, self.root / 'run', out=lambda *_: None,
        )  # fmt: skip
        self.assertFalse(storage_jobs.waiting_now(job))
        self.assertTrue((self.root / 'media/library/movies').is_dir())

    def test_n26_a_delete_stopped_at_its_rename_ended_failed(self):
        self.assertEqual(storage_jobs.stopped_state({'phase': 'rename', 'committed': False}), 'failed')

    def test_n28_what_an_earlier_try_copied_back_still_counts(self):
        self.files(self.root / 'media', **UP)
        calls = []
        real = storage_jobs.add_without_deleting

        def copy_back_then_stop(job, *given, **named):
            said = real(job, *given, **named)
            if not calls:
                calls.append(1)
                raise PowerCut
            return said

        def setup(running):
            if running.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **{'library/movies/Rec/r.mkv': 'recorded'})
                raise RuntimeError('the media step failed')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch.object(storage_jobs, 'add_without_deleting', copy_back_then_stop),
            self.assertRaises(PowerCut),
        ):
            self.job('move', ID, kind='movies', to='d3')
        with mock.patch.object(storage_jobs, 'setup_again', return_value=None):
            self.resume()
            self.finish()
        message = last_result(self.root)['message']
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('was copied back to Media drive', message)


if __name__ == '__main__':
    unittest.main()
