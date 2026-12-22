"""An undone move takes away only what the move itself put at the new place.

Before its commit point a move (or a move back) that is refused, fails or is cut off by the power
puts the new place back as it was. It knows what is its own from its journal: the names in each
new folder, written before the switch moves any of them into place. Anything else found there
(a file someone made while the copy ran, a folder with the same name as one of the kind's) was
not put there by the job: it is left where it is, never moved into the staging folder that is
deleted, and the result names it. After the commit point the kind's folders at the new place
were the apps' own (the switch found them empty), so an undo then takes all they hold, as before."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests import foreign_files  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, copy_deleting, last_result, promises_nothing_changed, saved_journal  # noqa: E402

FILMS = {'library/tv/show.mkv': 'show', 'library/downloads/a.part': 'dl', 'library/downloads/music/s.flac': 'song'}


class PowerCut(BaseException):
    """The job's process gone in the middle: nothing after it runs, not even its undo."""


class Owned(Jobs):
    def setUp(self):
        super().setUp()
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **FILMS)
        self.d3 = self.root / 'drives/d3'

    def copy_then(self, make):
        """migrate.copy that, at its last copy, lets someone else write at the new place."""

        def copied(source, target, final=False, **kwargs):
            copy_deleting(source, target, final=final, **kwargs)
            if final:
                make()

        return mock.patch.object(migrate, 'copy', copied)

    def theirs(self, rel, text='theirs'):
        return lambda: self.files(self.d3, **{rel: text})

    def cut_at(self, name):
        """The power goes off when storage_jobs.`name` is called; the job never undoes itself."""

        def gone(*_args, **_kwargs):
            raise PowerCut

        return [
            mock.patch.object(storage_jobs, name, gone),
            mock.patch.object(storage_jobs, 'undo_move', gone),
        ]

    def resume(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            return storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def assert_films_still_on_media(self):
        for rel, text in FILMS.items():
            self.assertEqual((self.root / 'media' / rel).read_text(), text, rel)
        self.assertEqual(json.loads(self.settings[0].read_text())['locations']['movies'], 'media')

    def write_settings(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))


class UndoOwnedTests(Owned):
    def test_a_file_made_in_the_new_downloads_folder_while_the_copy_ran_stays_when_the_move_is_refused(self):
        (self.d3 / 'library/downloads').mkdir(parents=True)
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        with self.copy_then(self.theirs('library/downloads/theirs.txt')):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/downloads/theirs.txt').read_text(), 'theirs')
        self.assertIn('is in the way', last_result(self.root)['message'])
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def test_an_undo_that_left_many_things_names_the_first_twenty_and_counts_the_rest(self):
        many = {f'library/tv/theirs-{n:02}.mkv': 'theirs' for n in range(25)}
        self.write_settings()
        with self.copy_then(lambda: self.files(self.d3, **many)):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        message = last_result(self.root)['message']
        self.assertIn(str(self.d3 / 'library/tv/theirs-19.mkv'), message)
        self.assertNotIn('theirs-20.mkv', message)
        self.assertIn(' and 5 more.', message)
        self.assertEqual(len(list((self.d3 / 'library/tv').iterdir())), 25)
        self.assert_films_still_on_media()

    def test_a_folder_with_the_name_of_a_kinds_folder_made_while_the_copy_ran_stays(self):
        # The films have no library/movies of their own: the job never copies one, so one found
        # at the new place is someone else's.
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        with self.copy_then(self.theirs('library/movies/theirs.mkv')):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/movies/theirs.mkv').read_text(), 'theirs')
        self.assert_films_still_on_media()

    def test_a_file_made_in_a_folder_already_put_in_place_stays_and_is_named(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))

        def made_then_failed(job, *args, **kwargs):
            self.files(self.d3, **{'library/tv/theirs.mkv': 'theirs'})
            raise OSError('Read-only file system')

        with mock.patch.object(storage_jobs.Job, 'commit', made_then_failed):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/tv/theirs.mkv').read_text(), 'theirs')
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists(), 'the new copy went back out of the way')
        self.assertFalse((self.d3 / 'library/downloads/a.part').exists())
        message = last_result(self.root)['message']
        self.assertIn('your settings were not changed.', message)
        # Said by its code, as every promise is: the result keeps it beside the words.
        self.assertEqual(last_result(self.root)['promise'], 'files_and_settings_kept')
        self.assertIn(str(self.d3 / 'library/tv/theirs.mkv'), message)
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def fails_at_the_commit(self, make):
        """Job.commit failing (the settings cannot be written) after `make()` wrote at the new place."""

        def made_then_failed(job, *args, **kwargs):
            make()
            raise OSError('Read-only file system')

        return mock.patch.object(storage_jobs.Job, 'commit', made_then_failed)

    def test_a_file_written_inside_a_folder_already_put_in_place_stays_there_with_it(self):
        # Something else than the stopped apps (a Samba client, a sync tool) writes in the show's
        # folder between the switch and a failed commit.
        self.files(self.root / 'media', **{'library/tv/Show/s01.mkv': 'ours'})
        self.write_settings()
        with self.fails_at_the_commit(self.theirs('library/tv/Show/theirs.srt')):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/tv/Show/theirs.srt').read_text(), 'theirs')
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists(), 'the rest went back out of the way')
        message = last_result(self.root)['message']
        self.assertIn(str(self.d3 / 'library/tv/Show'), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)), 'the show\'s own file is left with theirs')
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def test_a_file_the_move_put_in_place_and_the_owner_replaced_is_not_taken_back(self):
        self.write_settings()
        with self.fails_at_the_commit(self.theirs('library/tv/show.mkv', 'their own version')):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'their own version')
        self.assertIn(str(self.d3 / 'library/tv/show.mkv'), last_result(self.root)['message'])
        self.assert_films_still_on_media()

    def test_a_new_copy_that_holds_more_than_the_move_put_there_is_kept_and_named(self):
        # Written inside the new copy's folder while it was being put back: not provably the job's.
        self.write_settings()
        take_back = storage_jobs.take_back

        def then_written(target, copy_, names, skip):
            left = take_back(target, copy_, names, skip)
            if copy_.name == 'tv':
                self.files(copy_, **{'theirs.nfo': 'theirs'})
            return left

        with (
            mock.patch.object(storage_jobs.Job, 'commit', side_effect=OSError('Read-only file system')),
            mock.patch.object(storage_jobs, 'take_back', then_written),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        staging = self.d3 / f'nekoserver-new-movies-{ID}'
        self.assertEqual((staging / 'library/tv/theirs.nfo').read_text(), 'theirs')
        message = last_result(self.root)['message']
        self.assertIn(str(staging), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assert_films_still_on_media()

    def test_after_a_power_cut_in_the_switch_the_resume_leaves_what_someone_else_made(self):
        (self.d3 / 'library/downloads').mkdir(parents=True)
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        patches = self.cut_at('gone_or_empty')
        for patch in patches:
            patch.start()
        try:
            with self.copy_then(self.theirs('library/downloads/theirs.txt')), self.assertRaises(PowerCut):
                self.run_job('move', kind='movies', to='d3')
        finally:
            for patch in patches:
                patch.stop()
        self.assertEqual(saved_journal(self.root)['phase'], 'switch')
        self.assertEqual(self.resume(), 0)
        self.assertEqual((self.d3 / 'library/downloads/theirs.txt').read_text(), 'theirs')
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def test_after_a_power_cut_once_the_copy_was_in_place_the_resume_takes_only_it_away(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        patches = self.cut_at('sync_drives')
        for patch in patches:
            patch.start()
        try:
            with self.assertRaises(PowerCut):
                self.run_job('move', kind='movies', to='d3')
        finally:
            for patch in patches:
                patch.stop()
        # The new copy is in place; someone writes beside it before the start.
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'show')
        self.files(self.d3, **{'library/tv/theirs.mkv': 'theirs', 'library/downloads/theirs.part': 'p'})
        self.assertEqual(self.resume(), 0)
        self.assertEqual((self.d3 / 'library/tv/theirs.mkv').read_text(), 'theirs')
        self.assertEqual((self.d3 / 'library/downloads/theirs.part').read_text(), 'p')
        self.assertFalse((self.d3 / 'library/tv/show.mkv').exists())
        self.assertFalse((self.d3 / 'library/downloads/a.part').exists())
        result = last_result(self.root)
        self.assertEqual(result['state'], 'undone')
        self.assertIn(str(self.d3 / 'library/tv/theirs.mkv'), result['message'])
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def cut_by_an_earlier_release(self):
        """A move cut off once its copy was in place, as rc.12 left it: no record of what its
        switch put in place."""
        self.write_settings()
        patches = self.cut_at('sync_drives')
        for patch in patches:
            patch.start()
        try:
            with self.assertRaises(PowerCut):
                self.run_job('move', kind='movies', to='d3')
        finally:
            for patch in patches:
                patch.stop()
        journal = saved_journal(self.root)
        journal['undo'].pop('placed')
        storage_jobs.write_state(
            'journal.json', {k: v for k, v in journal.items() if k != 'format'}, self.root / 'state'
        )
        (self.root / f'state/placed-{ID}.json').unlink()

    def test_a_move_an_earlier_release_cut_in_its_switch_is_undone_and_can_be_made_again(self):
        self.cut_by_an_earlier_release()
        self.assertEqual(self.resume(), 0)
        # Nothing records what an earlier release put in place, so its new copy is kept and listed
        # rather than proven by a comparison at the start (the fifth review, D2d).
        self.assertIn(str(self.d3 / f'nekoserver-new-movies-{ID}'), last_result(self.root)['message'])
        self.assertFalse((self.d3 / 'library/tv').exists())
        self.assertFalse((self.d3 / 'library/downloads').exists())
        self.assert_films_still_on_media()
        again = dict(self.request('move', kind='movies', to='d3'), id='2' * 16)
        storage_jobs.run_request(again, self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual(last_result(self.root)['state'], 'done')

    def test_an_earlier_releases_new_copy_that_is_not_like_the_old_place_is_kept(self):
        self.cut_by_an_earlier_release()
        self.differ.append('>f+++++++++ theirs.srt')
        self.assertEqual(self.resume(), 0)
        staging = self.d3 / f'nekoserver-new-movies-{ID}'
        self.assertEqual((staging / 'library/tv/show.mkv').read_text(), 'show')
        message = last_result(self.root)['message']
        self.assertIn(str(staging), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assert_films_still_on_media()

    def test_an_earlier_releases_switch_undone_without_the_old_drive_leaves_the_new_place_and_says_so(self):
        self.cut_by_an_earlier_release()
        self.unplug('media')
        self.assertEqual(self.resume(), 0)
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'show')
        message = last_result(self.root)['message']
        self.assertIn(str(self.d3 / 'library/tv/show.mkv'), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))

    def test_a_move_put_back_with_nothing_of_anyone_else_there_leaves_no_trace(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        with mock.patch.object(storage_jobs.Job, 'commit', side_effect=OSError('Read-only file system')):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual(
            last_result(self.root)['message'],
            'The change stopped. Your files are still where they were, and your settings were not changed. A drive '
            'cannot be written to right now. It may have become read-only after a disk error. Technical detail: '
            'Read-only file system',
        )
        self.assertEqual(sorted(p.name for p in self.d3.iterdir()), [], 'the library folder it made goes too')
        self.assert_films_still_on_media()

    def test_the_switch_writes_what_it_puts_in_place_before_it_moves_any(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        seen = []
        move_folder = storage_jobs.move_folder

        def moving(source, target, skip=()):
            record = storage_jobs.read_state(f'placed-{ID}.json', self.root / 'state')
            placed = [None if names is None else sorted(names) for names in record['placed']]
            seen.append((saved_journal(self.root)['undo'].get('placed') and placed, Path(target).name))
            return move_folder(source, target, skip)

        with mock.patch.object(storage_jobs, 'move_folder', moving):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        # library/movies, library/tv, library/downloads: no films of their own, the show, the
        # films' download (the music's downloads are never the films').
        self.assertEqual(seen[0][0], [None, ['show.mkv'], ['a.part']])
        self.assertEqual([name for _, name in seen[:2]], ['tv', 'downloads'])  # then the old ones retired
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual((self.root / 'media/library/downloads/music/s.flac').read_text(), 'song')
        self.assertFalse((self.root / f'state/placed-{ID}.json').exists(), 'the record goes with the journal')

    def test_a_move_back_refused_for_a_file_made_meanwhile_keeps_it_and_its_old_copy(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        old = self.root / f'media/nekoserver-old-movies-{ID}'

        def made():
            self.files(self.root / 'media', **{'library/downloads/theirs.part': 'theirs'})

        request = dict(self.request('back', kind='movies', copy=ID), id='1' * 16)
        with self.copy_then(made):
            storage_jobs.run_request(request, self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertEqual((self.root / 'media/library/downloads/theirs.part').read_text(), 'theirs')
        self.assertFalse((old / 'library/downloads/theirs.part').exists())
        self.assertEqual((old / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual(self.saved()['locations']['movies'], 'd3')

    def test_a_move_back_undone_after_its_copy_was_in_place_gives_the_old_copy_back_whole(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        old = self.root / f'media/nekoserver-old-movies-{ID}'
        mode = (old / 'library/tv').stat().st_mode
        request = dict(self.request('back', kind='movies', copy=ID), id='1' * 16)
        with mock.patch.object(storage_jobs.Job, 'commit', side_effect=OSError('Read-only file system')):
            storage_jobs.run_request(request, self.config, self.settings, self.root / 'state', self.root / 'run')
        # Its copies went into the old copy before it stopped: that is said, not "Nothing was changed".
        message = last_result(self.root)['message']
        self.assertTrue(message.startswith('The change stopped.'), message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assertIn('The old copy on Media and backups drive was being brought up to date', message)
        self.assertEqual((old / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual((old / 'library/downloads/a.part').read_text(), 'dl')
        self.assertEqual((old / 'library/tv').stat().st_mode, mode)
        self.assertFalse((self.root / 'media/library/tv').exists())
        self.assertFalse((self.root / 'media/library/downloads/a.part').exists())
        self.assertEqual((self.root / 'media/library/downloads/music/s.flac').read_text(), 'song')
        self.assertEqual(self.saved()['locations']['movies'], 'd3')

    def test_an_undo_after_setup_refused_the_new_place_still_takes_back_what_the_apps_wrote_there(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))

        def refused(job):
            # The apps ran at the new place before setup stopped: what they wrote is theirs.
            # (Setup is run again for the old place by the undo: it writes nothing there.)
            if job.config['locations']['movies'] == 'd3':
                self.files(self.d3, **{'library/tv/new.mkv': 'new', 'library/movies/film.mkv': 'film'})
                raise RuntimeError('Immich refused')

        with (
            mock.patch.object(storage_jobs, 'setup_again', refused),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertEqual((self.root / 'media/library/tv/new.mkv').read_text(), 'new')
        self.assertEqual((self.root / 'media/library/movies/film.mkv').read_text(), 'film')
        self.assertFalse((self.d3 / 'library/tv').exists())
        self.assertFalse((self.d3 / 'library/movies').exists())
        # The apps used the new copy after the switch: kept and listed, never deleted by the undo.
        self.assertTrue((self.d3 / f'nekoserver-new-movies-{ID}').is_dir())
        self.assert_films_still_on_media()


class MoreUndoWordsTests(Owned):
    def test_a_file_of_the_owner_in_the_way_between_two_renames_stays_and_is_said_once(self):
        # The music's downloads are on d3: the films' downloads are moved in one by one.
        self.config['locations'] = {'movies': 'media', 'music': 'd3'}
        shutil.rmtree(self.root / 'media/library/downloads/music')
        self.files(self.root / 'media', **{'library/downloads/b.part': 'b'})
        self.files(self.d3, **{'library/downloads/music/s.flac': 'song'})
        self.write_settings()
        rename = os.rename

        def then_theirs(source, target, *args, **kwargs):
            rename(source, target, *args, **kwargs)
            if Path(target) == self.d3 / 'library/downloads/a.part':
                self.files(self.d3, **{'library/downloads/b.part': 'THEIRS'})

        with mock.patch.object(storage_jobs.os, 'rename', then_theirs):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertEqual((self.d3 / 'library/downloads/b.part').read_text(), 'THEIRS')
        self.assertFalse((self.d3 / 'library/downloads/a.part').exists())
        self.assertEqual((self.root / 'media/library/downloads/b.part').read_text(), 'b')
        message = last_result(self.root)['message']
        self.assertIn('is in the way: it is there already.', message)
        self.assertIn(str(self.d3 / 'library/downloads/b.part'), message.split('it is there already.')[1])

    def test_a_link_where_a_kinds_folder_goes_is_called_a_link(self):
        (self.root / 'elsewhere').mkdir()
        (self.d3 / 'library').mkdir(parents=True)
        self.write_settings()
        link = self.d3 / 'library/movies'

        def owner_links():
            if not os.path.lexists(link):
                os.symlink(self.root / 'elsewhere', link)
                foreign_files.owner_wrote(self, link)

        with self.copy_then(owner_links):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertIn('library/movies is in the way: it is a link to another place.', last_result(self.root)['message'])
        self.assertTrue((self.d3 / 'library/movies').is_symlink())

    def test_a_cut_in_the_switch_with_the_new_drive_away_at_the_start_names_what_may_be_on_it(self):
        self.write_settings()
        patches = self.cut_at('sync_drives')
        for patch in patches:
            patch.start()
        try:
            with self.assertRaises(PowerCut):
                self.run_job('move', kind='movies', to='d3')
        finally:
            for patch in patches:
                patch.stop()
        self.unplug('d3')
        self.assertEqual(self.resume(), 0)
        message = last_result(self.root)['message']
        self.assertIn(f'may already be in {self.d3 / "library/tv"} and {self.d3 / "library/downloads"}.', message)
        self.assertFalse(promises_nothing_changed(last_result(self.root)))
        self.assert_films_still_on_media()

    def test_old_folders_moved_aside_when_their_drive_is_back_go_whole_and_flag_the_old_copy(self):
        """Moved aside whole (the fourth review, 895): what was put in them while the drive was away
        goes into the old copy too, which is then flagged as maybe holding the only copy of a file."""
        self.write_settings()

        def setup_then_unplugged(job):
            self.unplug('media')

        with mock.patch.object(storage_jobs, 'setup_again', setup_then_unplugged):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.plug_in('media')
        self.files(self.root / 'media', **{'library/tv/put-there-since.mkv': 'theirs'})
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        old = self.root / f'media/nekoserver-old-movies-{ID}/library'
        self.assertEqual((old / 'tv/show.mkv').read_text(), 'show')
        self.assertEqual((old / 'downloads/a.part').read_text(), 'dl')
        self.assertEqual((old / 'tv/put-there-since.mkv').read_text(), 'theirs')
        self.assertEqual((self.root / 'media/library/downloads/music/s.flac').read_text(), 'song')
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])
        [copy] = storage_jobs.old_copies(self.config, measure=lambda _p: 0)
        self.assertTrue(storage_jobs.old_copy_row(self.config, self.root / 'state', copy)['newer_words'])


class CutWhileUndoingTests(Owned):
    """A power cut while a move is being undone, then the undo done again at the start: what
    the first undo left as someone else's is still left, and what was copied back stays."""

    def test_a_same_named_file_of_the_owner_survives_a_power_cut_while_the_new_copy_is_deleted(self):
        self.write_settings()

        def deleted_as_far_as_the_show(path, *_args, **_kwargs):
            (Path(path) / 'library/tv/show.mkv').unlink()
            raise PowerCut

        with (
            self.copy_then(self.theirs('library/tv/show.mkv', 'THEIRS')),
            mock.patch('shutil.rmtree', deleted_as_far_as_the_show),
            self.assertRaises(PowerCut),
        ):
            self.run_job('move', kind='movies', to='d3')
        self.assertEqual(self.resume(), 0)
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'THEIRS')
        self.assertIn(str(self.d3 / 'library/tv/show.mkv'), last_result(self.root)['message'])
        self.assertFalse((self.d3 / f'nekoserver-new-movies-{ID}').exists())
        self.assert_films_still_on_media()

    def test_an_undone_switch_keeps_its_new_copy_and_the_films_downloads(self):
        # The music is on d3 already, with its downloads inside the films' downloads folder there.
        self.config['locations'] = {'movies': 'media', 'music': 'd3'}
        shutil.rmtree(self.root / 'media/library/downloads/music')
        self.files(self.d3, **{'library/music/x.flac': 'x', 'library/downloads/music/s.flac': 'song'})
        self.write_settings()

        def refused(job):
            if job.config['locations']['movies'] == 'd3':
                raise RuntimeError('setup refused d3')

        with (
            mock.patch.object(storage_jobs, 'setup_again', refused),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch('shutil.rmtree', side_effect=AssertionError('the undo deleted its new copy')),
        ):
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 1)
        self.assertIsNone(saved_journal(self.root))
        self.assertTrue((self.d3 / f'nekoserver-new-movies-{ID}').is_dir())
        self.assertEqual((self.root / 'media/library/downloads/a.part').read_text(), 'dl')
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')
        self.assertEqual((self.d3 / 'library/downloads/music/s.flac').read_text(), 'song')
        self.assertEqual(self.saved()['locations']['movies'], 'media')

    def test_a_power_cut_after_the_old_folders_were_retired_keeps_the_downloads_at_the_new_place(self):
        # The music's downloads stay in the films' old downloads folder when it is retired.
        self.write_settings()
        with mock.patch.object(storage_jobs, 'paused', side_effect=PowerCut), self.assertRaises(PowerCut):
            self.run_job('move', kind='movies', to='d3')
        self.assertEqual(sorted(p.name for p in (self.root / 'media/library/downloads').iterdir()), ['music'])
        self.assertEqual(self.resume(), 0)
        storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual((self.d3 / 'library/downloads/a.part').read_text(), 'dl')
        self.assertEqual((self.d3 / 'library/tv/show.mkv').read_text(), 'show')
        self.assertEqual(last_result(self.root)['state'], 'resumed')


class EveryUndoStepTests(Jobs):
    """Each drive job, with the owner's things where its undo works, stopped at every rename and
    every delete it makes (inside its rename loops and inside the delete of its new copy too) by
    a failure, or by the power going off and then the start's repair (an undo done again after
    a partial one): nothing of the owner's is touched, the files are where the settings say, and
    whatever of the job's is left at the new place is named in the result."""

    STEPS = foreign_files.Steps((os, 'rename'), (os, 'unlink'), (os, 'rmdir'))
    FILMS = {
        'library/tv/show.mkv': 'show',
        'library/tv/Show/s01.mkv': 'episode',
        'library/downloads/a.part': 'a',
        'library/downloads/b.part': 'b',
    }

    def setUp(self):
        super().setUp()
        self.d3 = self.root / 'drives/d3'
        for patch in (
            mock.patch.object(storage_jobs, 'run'),
            # Hundreds of runs: what reaches the disk when is not what these tests are about.
            mock.patch.object(os, 'fsync', return_value=None),
            mock.patch.object(storage_jobs, 'sync_drives', return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def scene(self, job):
        """A fresh world: the films on media, or, for a move back, moved to d3 with their old copy
        on media. The music's downloads, in the films' downloads folder at the job's new place, make
        the job move the films' downloads in one by one."""
        for name in ('media', 'drives/d3', 'state', 'run', 'outside'):
            shutil.rmtree(self.root / name, ignore_errors=True)
            (self.root / name).mkdir(parents=True)
        self.config = json.loads(json.dumps(self.config))
        self.config['locations'] = {'movies': 'media', 'music': 'd3' if job == 'move' else 'media'}
        self.files(self.root / 'media', **self.FILMS)
        music = self.d3 if job == 'move' else self.root / 'media'
        self.files(music, **{'library/downloads/music/s.flac': 'song'})
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        if job == 'back':
            self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
            self.config = self.saved()
        self.new = self.root / 'media' if job == 'back' else self.d3
        self.old = self.d3 if job == 'back' else self.root / 'media'
        self.where = self.config['locations']['movies']
        self.before = foreign_files.tree_hash(self.old)
        self.sentinel = foreign_files.Sentinel(self, self.root / 'outside')
        self.planted = False
        return self.sentinel

    def job(self, job, plant, when):
        """The job run once, the owner planting `plant(new place)` at `when`: "copy" (during the last
        copy), "rename" (after the job moved a.part into place) or "commit" (between the switch and a
        commit that fails)."""
        rename, commit = os.rename, storage_jobs.Job.commit

        def once():
            if not self.planted:
                self.planted = True
                plant(self.new)

        def copied(source, target, final=False, **kwargs):
            copy_deleting(source, target, final=final, **kwargs)
            if final and when == 'copy':
                once()

        def renamed(source, target, *args, **kwargs):
            rename(source, target, *args, **kwargs)
            if when == 'rename' and Path(target) == self.new / 'library/downloads/a.part':
                once()

        def committed(job_, *args, **kwargs):
            if when != 'commit':
                return commit(job_, *args, **kwargs)
            once()
            raise OSError('Read-only file system')

        request = {'kind': 'movies', **({'to': 'd3'} if job == 'move' else {'copy': ID})}
        with (
            mock.patch.object(migrate, 'copy', copied),
            mock.patch.object(os, 'rename', renamed),
            mock.patch.object(storage_jobs.Job, 'commit', committed),
        ):
            storage_jobs.run_request(
                dict(self.request(job, **request), id='1' * 16),
                self.config,
                self.settings,
                self.root / 'state',
                self.root / 'run',
                out=lambda *_: None,
            )

    def resume(self):
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=lambda *_: None)

    def retry(self):
        """ "Try again" while the journal waits, then: the job undone, its files where they were, and
        anything of the job's still at the new place named."""
        if saved_journal(self.root):
            self.run_job('retry')
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.saved()['locations']['movies'], self.where)
        for rel, text in self.FILMS.items():
            self.assertEqual((self.where_files() / rel).read_text(), text, rel)
        message = last_result(self.root)['message']
        foreign_files.assert_unchanged_when_said(
            self, last_result(self.root), self.before, foreign_files.tree_hash(self.old)
        )
        owners = {str(path) for path in self.sentinel.items}
        for path in self.new.rglob('*'):
            if path.is_dir() or str(path) in owners or path.name == 's.flac' or 'nekoserver-old-' in str(path):
                continue
            self.assertTrue(
                any(str(above) in message for above in (path, *path.parents) if above != self.new),
                f'{path} of the job is left at the new place, unnamed: {message}',
            )

    def where_files(self):
        return self.old if self.where == 'd3' else self.root / 'media'

    def every_step(self, job, plant, when):
        foreign_files.every_step(
            self,
            self.STEPS,
            lambda: self.scene(job),
            lambda: self.job(job, plant, when),
            self.retry,
            self.resume,
        )

    def same_name(self, new):
        self.sentinel.plant([new / 'library/tv'], colliding=['show.mkv'])

    def between_renames(self, new):
        self.sentinel.plant([new / 'library/downloads'], colliding=['b.part'], mine=lambda folder: True)

    def deep_inside(self, new):
        self.sentinel.plant([new / 'library/tv/Show'])

    def test_a_move_with_an_owners_file_of_the_same_name_at_the_new_place(self):
        self.every_step('move', self.same_name, 'copy')

    def test_a_move_with_an_owners_file_appearing_between_two_renames(self):
        self.every_step('move', self.between_renames, 'rename')

    def test_a_move_with_an_owners_file_deep_in_a_folder_already_put_in_place(self):
        self.every_step('move', self.deep_inside, 'commit')

    def test_a_move_back_with_an_owners_file_of_the_same_name_at_the_new_place(self):
        self.every_step('back', self.same_name, 'copy')

    def test_a_move_back_with_an_owners_file_appearing_between_two_renames(self):
        self.every_step('back', self.between_renames, 'rename')

    def test_a_move_back_with_an_owners_file_deep_in_a_folder_already_put_in_place(self):
        self.every_step('back', self.deep_inside, 'commit')

    def test_a_twin_with_the_same_print_but_other_bytes_is_never_taken_for_the_moves(self):
        """A stranger's b.part appears at the new place while the move's own b.part is still in its
        copy: same name, size, time and permissions (its print), other bytes. A rename moves and
        never copies, so a name still in the copy can only be someone else's: it stays."""
        self.scene('move')
        staged = self.d3 / f'nekoserver-new-movies-{"1" * 16}/library/downloads/b.part'

        def twin(new):
            mine = new / 'library/downloads/b.part'
            mine.write_text('B')  # one byte, as the move's 'b'
            held = os.lstat(staged)
            os.chmod(mine, held.st_mode & 0o7777)
            os.utime(mine, ns=(held.st_atime_ns, held.st_mtime_ns))
            foreign_files.owner_wrote(self, mine)

        self.job('move', twin, 'rename')
        found = [p.read_text() for p in self.root.rglob('b.part')]
        self.assertIn('B', found, "the stranger's file was taken for the move's and deleted")

    def cut(self, step, run):
        with self.STEPS.failing_at(step, foreign_files.PowerCut()), contextlib.suppress(foreign_files.PowerCut):
            run()

    def test_an_undo_cut_off_twice_still_leaves_the_owners_file_of_the_same_name(self):
        """The power going off at any step of the undo, and again at any step of the undo done
        again at the start: the third time it ends, and the owner's file is still there."""

        def run():
            self.job('move', self.same_name, 'copy')

        self.scene('move')
        for first in range(self.STEPS.count(run)):
            self.scene('move')
            self.cut(first, run)
            if (saved_journal(self.root) or {}).get('phase') != 'switch':
                continue  # the job ended, or was cut before its switch: nothing of a switch to undo
            for second in range(self.STEPS.count(self.resume)):
                with self.subTest(first=first, second=second):
                    self.scene('move')
                    self.cut(first, run)
                    self.cut(second, self.resume)
                    self.resume()
                    self.retry()
                    self.sentinel.assert_untouched()


if __name__ == '__main__':
    unittest.main()
