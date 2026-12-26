"""The fourth outside review of the drive jobs (bug ledger rows 893 to 907), each finding run with
the REAL rsync (test_storage_real_rsync's harness), as the reviewer's scripts ran it:

- 893: an undo after the switch compares contents, never size and time, before it deletes.
- 894: an old copy's "being deleted" name is checked free before anything happens.
- 895, 898, 905: what NekoServer leaves on a drive is listed (old folders that could not be moved
  aside, files at a place that is not the kind's place now), moved aside whole, and moving aside
  that failed or waited for a drive is done again at Look again, Try again and the next job.
- 896, 899, 902, 906: the words say what happened ("Nothing was changed" only when nothing was).
- 899, 900, 904: an old copy that may hold the only copy of a file is flagged by the server, and
  deleting it needs the tick, checked by the server; a page drawn before it changed can not
  delete it (its id changes with what it holds).
- 901, 903: a task that fails the same way every time leaves a result and a way out.
- 907: the safety checks no test held before (R1, R2, R18, R22)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import errno
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests.foreign_files import PowerCut, tree_listing  # noqa: E402
from tests.test_storage_jobs import ID, last_result, promises_nothing_changed, saved_journal  # noqa: E402
from tests.test_storage_real_rsync import ID2, ID3, ID4, RealRsync  # noqa: E402

UP = {'library/movies/Up (2009)/Up.mkv': 'up, a film longer than ten bytes'}
FILMS_WORDS = 'delete films and shows'


class Review4(RealRsync):
    def setUp(self):
        super().setUp()
        self.state = self.root / 'state'

    def moved(self, **extra):
        """The films moved from the media drive to d3 (the old copy left on the media drive)."""
        self.files(self.root / 'media', **UP, **extra)
        self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 0, last_result(self.root))
        self.config = self.saved()

    def refused(self, kind='movies', to='d3', job='move', written=None, before_setup=None, **fields):
        """A move (or Move back) past its switch whose setup refuses the new place, after the apps
        wrote `written` there (and `before_setup(self)` ran)."""

        def setup(running):
            if running.config['locations'].get(kind) == to:
                self.files(storage_jobs.root_of(self.config, to), **(written or {}))
                if before_setup:
                    before_setup(self)
                raise RuntimeError('the media step failed')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
        ):
            code = self.job(
                job, ID if job == 'move' else ID2, kind=kind, **({'to': to} if job == 'move' else {}), **fields
            )
        return code, last_result(self.root)

    def look_rows(self):
        cfg = self.saved()
        copies = [
            storage_jobs.old_copy_row(cfg, self.state, c) for c in storage_jobs.old_copies(cfg, measure=lambda _p: 0)
        ]
        return copies, storage_jobs.kept_rows(cfg, self.state, measure=lambda _p: 0)

    def listed(self):
        """Every path the Drives page lists: each kind's place, every old copy, every set-aside row."""
        cfg = self.saved()
        out = [
            str(p)
            for kind in storage_jobs.KINDS
            for p in storage_jobs.paths(cfg, kind, storage_jobs.place_of(cfg, kind))
        ]
        copies, rows = self.look_rows()
        found = [r['path'] for r in storage_jobs.found_rows(cfg, self.state)]
        return out + [c['path'] for c in copies] + [r['path'] for r in rows] + found

    def found_in_listed(self, text):
        """Whether a file holding exactly `text` is in a place the Drives page lists."""
        for place in self.listed():
            for path in [Path(place), *Path(place).rglob('*')] if Path(place).is_dir() else [Path(place)]:
                if path.is_file() and not path.is_symlink() and path.read_text() == text:
                    return True
        return False


class SameContentsNotSameTime(Review4):
    """893: a file the apps changed at the new place keeping its size and time to the nanosecond
    (a tag editor that keeps the date) survives the undo of a move whose setup was refused."""

    def edited(self, same_ns):
        self.files(self.root / 'media', **{'library/movies/Holiday (2019)/clip.mkv': 'ORIGINAL-RATING=1'})
        os.utime(self.root / 'media/library/movies/Holiday (2019)/clip.mkv', ns=(1_600_000_000_123_456_789,) * 2)

        def edit(test):
            clip = test.d3 / 'library/movies/Holiday (2019)/clip.mkv'
            held = os.stat(clip)
            clip.write_text('ORIGINAL-RATING=5')
            ns = held.st_mtime_ns if same_ns else held.st_mtime_ns + 1000
            os.utime(clip, ns=(ns, ns))

        code, result = self.refused(before_setup=edit)
        self.assertEqual(code, 1, result)
        self.assertTrue(self.found_in_listed('ORIGINAL-RATING=5'), result['message'])
        self.assertFalse(promises_nothing_changed(last_result(self.root)))

    def test_the_same_nanosecond(self):
        self.edited(True)

    def test_the_same_second(self):
        self.edited(False)


class DeletingNameTaken(Review4):
    """894 and R1: a folder of the owner's that carries the "being deleted" name is never touched."""

    def test_an_old_copy_delete_refuses_a_taken_name(self):
        self.moved()
        foreign = self.root / f'media/nekoserver-deleting-movies-{ID}'
        self.files(foreign, **{'family/only-copy.jpg': 'a photo kept nowhere else'})
        [copy], _ = self.look_rows()
        code = self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS, saved_ok=True)
        self.assertEqual(code, 1)
        self.assertIn('already has the name NekoServer gives a folder it deletes', last_result(self.root)['message'])
        self.assertIn('Nothing was deleted', last_result(self.root)['message'])
        self.assertEqual(last_result(self.root)['promise'], 'nothing_deleted', 'by its code too')
        self.assertIsNone(saved_journal(self.root))
        self.resume()
        self.assertEqual((foreign / 'family/only-copy.jpg').read_text(), 'a photo kept nowhere else')
        self.assertTrue(Path(copy['path']).is_dir())

    def test_a_set_aside_delete_refuses_a_taken_name(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        self.files(self.d3, **{'library/movies/Up (2009)/Up.mkv': 'edited on d3, the newest one'})
        os.utime(self.d3 / 'library/movies/Up (2009)/Up.mkv', (1, 1))
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'changed at the old place after'})
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.config = self.saved()
        _, rows = self.look_rows()
        [row] = [r for r in rows if Path(r['path']).name.startswith('nekoserver-kept-')]
        foreign = self.d3 / f'nekoserver-deleting-movies-{row["id"]}'
        self.files(foreign, **{'mine.txt': 'the owner\'s'})
        code = self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True)
        self.assertEqual(code, 1)
        self.assertIn('already has the name', last_result(self.root)['message'])
        self.assertEqual((foreign / 'mine.txt').read_text(), 'the owner\'s')
        self.assertTrue(Path(row['path']).is_dir())


class MovedAsideWhole(Review4):
    """895: the old drive away during the finish; what an app wrote there under a new name after
    the last copy goes into the old copy with the rest once the drive is back, and the films can
    be moved back there."""

    def test_a_new_name_at_the_old_place_goes_into_the_old_copy(self):
        self.files(self.root / 'media', **UP, **{'library/downloads/a.part': 'a'})
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/downloads/new download.part': 'downloaded after the start'})
        self.unplug('media')
        self.finish()
        self.plug_in('media')
        self.config = self.saved()
        self.assertEqual(self.job('move', ID2, kind='music', to='ssd'), 0, last_result(self.root))
        old = self.root / f'media/nekoserver-old-movies-{ID}/library/downloads/new download.part'
        self.assertEqual(old.read_text(), 'downloaded after the start')
        self.assertFalse((self.root / 'media/library/downloads').exists())
        [copy] = [c for c in self.look_rows()[0] if c['kind'] == 'movies']
        self.assertTrue(copy['newer_words'], 'an old copy holding what was never carried over is flagged')
        self.config = self.saved()
        self.assertEqual(self.job('move', ID3, kind='movies', to='media'), 0, last_result(self.root))


class NotMovedAside(Review4):
    """898: old folders that can not be moved aside (the drive went read-only) are listed, are
    tried again at the next job, and never block a later move back."""

    def test_a_failed_move_aside_is_listed_and_done_at_the_next_job(self):
        self.files(self.root / 'media', **UP, **{'library/tv/Show/e1.mkv': 'e1'})
        real = storage_jobs.retire_folders
        read_only = [True]

        def retire(*given, **named):
            if read_only[0]:
                raise OSError(errno.EROFS, 'Read-only file system')
            return real(*given, **named)

        with mock.patch.object(storage_jobs, 'retire_folders', retire):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
            result = last_result(self.root)
            self.assertEqual(result['state'], 'problem')
            self.assertIn('Drives page', result['message'])
            self.config = self.saved()
            # Shown as information, never offered for a delete (the fifth review, 908).
            shown = {r['path'] for r in storage_jobs.found_rows(self.config, self.state)}
            self.assertIn(str(self.root / 'media/library/movies'), shown)
            self.assertIn(str(self.root / 'media/library/tv'), shown)
            self.assertEqual(self.look_rows()[1], [])
            read_only[0] = False
            self.assertEqual(self.job('move', ID2, kind='music', to='ssd'), 0, last_result(self.root))
        old = self.root / f'media/nekoserver-old-movies-{ID}'
        self.assertEqual((old / 'library/tv/Show/e1.mkv').read_text(), 'e1')
        self.assertFalse((self.root / 'media/library/movies').exists())
        self.config = self.saved()
        self.assertEqual(self.job('move', ID3, kind='movies', to='media'), 0, last_result(self.root))


class ReturnedDrive(Review4):
    """905: a drive back with what the apps wrote on it before it went away: Look again and Try
    again do its waiting work, and until then its files are listed."""

    def back_from_lost(self):
        self.moved()
        self.files(self.d3, **{'library/movies/Recorded (2026)/rec.mkv': 'only on d3'})
        self.unplug('d3')
        self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 0, last_result(self.root))
        self.config = self.saved()
        self.plug_in('d3')
        self.assertTrue(self.found_in_listed('only on d3'), 'listed even before the waiting work ran')

    def test_look_again_does_the_waiting_work(self):
        self.back_from_lost()
        self.assertEqual(self.job('look', ID3), 0)
        old = self.d3 / f'nekoserver-old-movies-{ID2}/library/movies/Recorded (2026)/rec.mkv'
        self.assertEqual(old.read_text(), 'only on d3')
        self.assertEqual(storage_jobs.waiting(self.state), [])

    def test_try_again_does_the_waiting_work(self):
        self.back_from_lost()
        self.job('retry', ID3)
        old = self.d3 / f'nekoserver-old-movies-{ID2}/library/movies/Recorded (2026)/rec.mkv'
        self.assertEqual(old.read_text(), 'only on d3')
        self.assertFalse(promises_nothing_changed(last_result(self.root)))


class UnswitchWords(Review4):
    """896: an undo finished at the start; an app wrote at the new place afterwards; copying that
    back fails and setup fails again: both are said, and the file is listed."""

    def test_a_failed_copy_back_after_the_start_is_said_and_listed(self):
        self.files(self.root / 'media', **UP)
        real = storage_jobs.unswitch_files

        def cut_after_files_back(job, kind, here):
            real(job, kind, here)
            raise PowerCut

        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                raise RuntimeError('the media step failed')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch.object(storage_jobs, 'unswitch_files', cut_after_files_back),
            self.assertRaises(PowerCut),
        ):
            self.job('move', ID, kind='movies', to='d3')
        self.resume()
        recorded = 'recorded after the start, longer than ten bytes'
        self.files(self.d3, **{'library/movies/Recorded At Boot/rec.mkv': recorded})

        def gateway(job):
            raise RuntimeError('the gateway step failed')

        with (
            self.full_rsync(into=str(self.root / 'media/library')),
            mock.patch.object(storage_jobs, 'setup_again', gateway),
        ):
            self.finish()
        message = last_result(self.root)['message']
        self.assertIn('could not all be copied back', message)
        self.assertIn('gateway step failed', message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertTrue(self.found_in_listed(recorded))


class BackRefusedWords(Review4):
    """899: a Move back whose setup refuses the old copy's drive after its switch says the old copy
    was changed, and an old copy left holding the only copy of a file is flagged."""

    def test_the_words_say_the_old_copy_was_brought_up_to_date(self):
        self.moved(**{'library/movies/Old Film/o.mkv': 'old film'})
        (self.d3 / 'library/movies/Old Film/o.mkv').unlink()
        code, result = self.refused(job='back', to='media', copy=ID)
        self.assertEqual(code, 1)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('old copy', result['message'])

    def test_what_the_apps_wrote_during_setup_flags_the_old_copy(self):
        self.moved()
        party = 'the birthday video, recorded during setup, far longer than ten bytes'
        with self.full_rsync(into=str(self.d3 / 'library')):
            code, result = self.refused(
                job='back', to='media', copy=ID, written={'library/movies/Party (2026)/party.mkv': party}
            )
        self.assertEqual(code, 1)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertTrue(self.found_in_listed(party))
        self.config = self.saved()
        [copy] = self.look_rows()[0]
        self.assertTrue(copy['newer_words'])
        self.assertTrue(copy['back_why_not'])
        code = self.job('delete_old', ID3, kind='movies', copy=copy['id'], confirm=FILMS_WORDS)
        self.assertEqual(code, 1, 'the server asks for the tick itself')
        self.assertTrue(Path(copy['path']).is_dir())


class OnlyCopyFlagged(Review4):
    """900 and 904: an old copy holding a file in no other place is flagged; deleting it needs the
    tick, checked by the server; a page drawn before it changed can not delete it."""

    def test_a_file_added_by_hand_flags_the_old_copy(self):
        self.moved()
        [copy] = self.look_rows()[0]
        self.assertIsNone(copy['newer_words'], 'an old copy exactly as the move left it')
        old = Path(copy['path'])
        self.files(old, **{'library/movies/Rescued/r.mkv': 'copied here by hand'})
        [now] = self.look_rows()[0]
        self.assertTrue(now['newer_words'])
        self.assertNotEqual(now['id'], copy['id'], 'the id changes with what it holds')
        self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 1)
        self.assertIn('Nothing was deleted', last_result(self.root)['message'])
        self.assertEqual(last_result(self.root)['promise'], 'nothing_deleted', 'by its code too')
        self.assertEqual(self.job('delete_old', ID3, kind='movies', copy=now['id'], confirm=FILMS_WORDS), 1)
        self.assertTrue(old.is_dir())
        self.assertEqual(
            self.job('delete_old', ID4, kind='movies', copy=now['id'], confirm=FILMS_WORDS, saved_ok=True),
            0,
            last_result(self.root),
        )
        self.assertFalse(old.exists())

    def test_an_old_copy_as_the_move_left_it_is_deleted_without_the_tick(self):
        self.moved()
        [copy] = self.look_rows()[0]
        self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 0)
        self.assertFalse(Path(copy['path']).exists())

    def test_a_version_skipped_as_older_flags_the_old_copy_and_is_not_said_added(self):
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'v1'})
        self.cut_in_setup()
        new = self.d3 / 'library/movies/Up (2009)/Up.mkv'
        new.write_text('HALF WRITTEN')
        os.utime(new, (1_900_000_000, 1_900_000_000))  # an app on d3 with its clock in 2030
        (self.root / 'media/library/movies/Up (2009)/Up.mkv').write_text('GOOD FINAL VERSION')
        self.assertEqual(self.finish(), 0, last_result(self.root))
        message = last_result(self.root)['message']
        self.assertNotIn('was added at the new place too', message)
        self.assertTrue(self.found_in_listed('GOOD FINAL VERSION'))
        [copy] = self.look_rows()[0]
        self.assertTrue(copy['newer_words'])


class ReadOnlyDelete(Review4):
    """901: deleting an old copy on a drive that went read-only changes nothing and holds nothing up;
    a delete that stops half way leaves a result at every Try again and a way out."""

    def test_a_rename_refused_changes_nothing(self):
        self.moved()
        [copy] = self.look_rows()[0]
        real = os.rename

        def rename(source, target, *given, **named):
            if 'nekoserver-deleting-' in str(target):
                raise OSError(errno.EROFS, 'Read-only file system')
            return real(source, target, *given, **named)

        with mock.patch.object(storage_jobs.os, 'rename', rename):
            self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 1)
        result = last_result(self.root)
        self.assertIn('Nothing was deleted', result['message'])
        self.assertEqual(result['promise'], 'nothing_deleted', 'by its code too')
        self.assertIn('read-only', result['message'] + ' ' + (result['advice'] or ''))
        self.assertIsNone(saved_journal(self.root))
        self.assertTrue(Path(copy['path']).is_dir())
        self.assertEqual(self.job('move', ID3, kind='music', to='d3'), 0, last_result(self.root))

    def test_a_delete_that_keeps_failing_has_a_way_out(self):
        self.moved()
        [copy] = self.look_rows()[0]

        def rmtree(path, *given, **named):
            raise OSError(errno.EROFS, 'Read-only file system', str(path))

        with mock.patch('shutil.rmtree', rmtree):
            self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=copy['id'], confirm=FILMS_WORDS), 1)
            for n in range(2):
                self.job('retry', ID3)
                result = last_result(self.root)
                self.assertEqual((result['job'], result['state']), ('retry', 'failed'), result)
                self.assertIn('Read-only', result['message'])
            self.job('give_up', ID4)
        self.assertIsNone(saved_journal(self.root), last_result(self.root))
        # What is left waits to be deleted at the next change or start (the fifth review: no button
        # for anything not recorded).
        self.assertTrue([e for e in storage_jobs.waiting(self.state) if e.get('job') == 'delete_old'])
        self.assertEqual(self.job('move', ID3, kind='music', to='d3'), 0, last_result(self.root))


class BackRenameRefused(Review4):
    """902: a Move back whose old copy can not be renamed (its drive read-only) says nothing about
    the old copy having changed: nothing was copied."""

    def test_nothing_is_said_brought_up_to_date(self):
        self.moved()
        real = os.rename

        def rename(source, target, *given, **named):
            if 'nekoserver-new-' in str(target):
                raise OSError(errno.EROFS, 'Read-only file system')
            return real(source, target, *given, **named)

        with mock.patch.object(storage_jobs.os, 'rename', rename):
            self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 1)
        message = last_result(self.root)['message']
        self.assertNotIn('brought up to date', message)
        self.assertIn('Nothing was changed', message)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')


class NeverStops(Review4):
    """903: a service that never stops: every Try again says why, and Cancel this change works while
    every drive is there."""

    def test_a_way_out_while_all_drives_are_here(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup(written={'library/movies/New (2026)/n.mkv': 'only on d3'})

        def never(out=print, note=None, own=()):
            note(['nekoserver-backup.timer'])
            raise RuntimeError('These did not stop: nekoserver-jellyfin.service')

        with mock.patch.object(migrate, 'stop_writers', never):
            self.finish()
            for n in range(2):
                self.assertEqual(self.job('retry', ID2), 1)
                result = last_result(self.root)
                self.assertIn('Jellyfin', result['message'])
                self.assertIn('Cancel this change', result['advice'])
            self.assertEqual(self.job('give_up', ID3), 1)
        self.assertIsNone(saved_journal(self.root), last_result(self.root))
        self.assertTrue(self.found_in_listed('only on d3'))
        self.config = self.saved()
        self.assertEqual(self.job('move', ID4, kind='music', to='ssd'), 0, last_result(self.root))

    def test_cancel_with_every_drive_here_waits_for_a_failed_try_again(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        self.assertEqual(self.job('give_up', ID3), 1)
        self.assertIn('press Retry', last_result(self.root)['message'])
        self.assertTrue(saved_journal(self.root))


class BackRace(Review4):
    """906: a file written into the old copy between Move back's check and its rename is never lost:
    the renamed copy is checked again."""

    def test_a_write_after_the_check(self):
        self.moved()
        old = self.root / f'media/nekoserver-old-movies-{ID}/library/movies'
        real = storage_jobs.back_problem

        def racing(config, found, state=None):
            said = real(config, found, state)
            self.files(old, **{'Only Here (2026)/rescued.mkv': 'the owner copied this here by hand'})
            self.began[ID2] = tree_listing(*self.drives)  # the owner's write, not the job's
            return said

        with mock.patch.object(storage_jobs, 'back_problem', racing):
            self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 1)
        self.assertEqual((old / 'Only Here (2026)/rescued.mkv').read_text(), 'the owner copied this here by hand')
        self.assertIn('Nothing was changed', last_result(self.root)['message'])
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')

    def test_finish_without_the_new_drive_says_it_is_not_connected(self):
        self.files(self.root / 'media', **UP)

        def boom(job):
            raise RuntimeError('an unexpected error after the switch')

        with mock.patch.object(storage_jobs, 'paused', boom):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
        self.unplug('d3')
        self.job('give_up', ID2)
        message = last_result(self.root)['message']
        self.assertIn('not connected', message)


class SafetyChecksHeld(Review4):
    """907: the safety checks that no test held (R2, R18, R22; R1 is DeletingNameTaken)."""

    def test_r2_set_aside_files_on_a_drive_that_is_away_are_not_deleted(self):
        self.files(self.root / 'media', **UP)
        self.cut_in_setup()
        self.files(self.d3, **{'library/movies/Up (2009)/Up.mkv': 'edited on d3, the newest one'})
        os.utime(self.d3 / 'library/movies/Up (2009)/Up.mkv', (1, 1))
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'changed at the old place after'})
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.config = self.saved()
        self.assertEqual(self.job('move', ID2, kind='movies', to='media'), 0, last_result(self.root))
        self.config = self.saved()
        _, rows = self.look_rows()
        [row] = [r for r in rows if Path(r['path']).name.startswith('nekoserver-kept-')]
        self.unplug('d3', 'other')  # another disk at its folder holding the same names
        code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True)
        self.assertEqual(code, 1)
        self.assertTrue(Path(row['path']).is_dir())

    def test_r18_an_undo_with_the_old_place_away_keeps_the_new_copy(self):
        self.files(self.root / 'media', **UP)
        real = storage_jobs.add_without_deleting

        def copy_back_then_unplugged(job, kind, place, step, plan, **named):
            said = real(job, kind, place, step, plan, **named)
            self.unplug('media')
            return said

        recorded = 'recorded on d3 during setup'
        with mock.patch.object(storage_jobs, 'add_without_deleting', copy_back_then_unplugged):
            self.refused(written={'library/movies/Rec/r.mkv': recorded})
        self.plug_in('media')
        found = [p for p in self.root.rglob('r.mkv') if p.read_text() == recorded]
        self.assertTrue(any(str(self.d3) in str(p) for p in found), 'the new copy on d3 is kept')

    def test_r22_a_waiting_move_aside_never_runs_once_the_kind_is_back_on_that_drive(self):
        self.files(self.root / 'media', **UP)
        storage_jobs.wait_for(self.state, {'job': 'retire', 'kind': 'movies', 'here': 'media', 'id': ID})
        storage_jobs.waiting_work(self.config, self.state, out=lambda *_: None)
        self.assertEqual(
            (self.root / 'media/library/movies/Up (2009)/Up.mkv').read_text(), UP['library/movies/Up (2009)/Up.mkv']
        )
        self.assertFalse((self.root / f'media/nekoserver-old-movies-{ID}').exists())


if __name__ == '__main__':
    unittest.main()
