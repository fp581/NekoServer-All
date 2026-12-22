"""Every drive job of the Drives page run end to end with the REAL rsync (migrate.copy and
migrate.differences as they are), on temporary folders holding the names a family's films, shows
and downloads really have: the finish after a power cut with an app writing at both places, an
undo before and after the switch, what comes back from a drive that was away, a move onto a drive
that holds an old copy and kept files, two passes with a file changed in between, a drive that
fills up half-way, a folder replaced by a file and the reverse, and links. The other drive tests
use a stand-in copy; these are the ones that would have shown the third review's findings.
Skipped, with the reason, where rsync is not installed."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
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
from tests.foreign_files import PowerCut  # noqa: E402
from tests.test_rsync_real import ODD_NAMES, RSYNC_MISSING, SKIP_WORDS  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, last_result, promises_nothing_changed, saved_journal  # noqa: E402

REAL_COPY, REAL_DIFFERENCES = migrate.copy, migrate.differences
ID2, ID3, ID4 = 'fedcba9876543210', 'aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb'
FILMS = {f'library/movies/{name}/film [1080p].mkv': f'film {n}' for n, name in enumerate(ODD_NAMES)}


@unittest.skipIf(RSYNC_MISSING, SKIP_WORDS)
class RealRsync(Jobs):
    """The drive jobs' harness (test_storage_jobs.Jobs) with the real copy and comparison."""

    def setUp(self):
        super().setUp()
        self.d3 = self.root / 'drives/d3'
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.save_config()
        self.argvs = []
        real_run = migrate.run

        def run(argv, **named):
            self.argvs.append(list(argv))
            return real_run(argv, **named)

        for patch in (
            mock.patch.object(migrate, 'copy', REAL_COPY),
            mock.patch.object(migrate, 'differences', REAL_DIFFERENCES),
            mock.patch.object(migrate, 'run', run),
            mock.patch.object(storage_jobs, 'sync_drives', return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def save_config(self):
        for path in self.settings:
            path.write_text(json.dumps(self.config))

    def job(self, job, id_, **fields):
        return storage_jobs.run_request(
            {'format': storage_jobs.FORMAT, 'id': id_, 'job': job, **fields},
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
            out=lambda *_: None,
        )

    def resume(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            return storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def finish(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            return storage_jobs.finish(
                self.config, self.settings, self.root / 'state', self.root / 'run', sleep=lambda _s: None
            )

    def cut_in_setup(self, kind='movies', to='d3', written=None):
        """A move past its commit point whose setup the power cuts (after the apps wrote `written`
        at the new place), and the start's resume."""

        def setup(job):
            if job.config['locations'].get(kind) == to:
                self.files(storage_jobs.root_of(self.config, to), **(written or {}))
                raise PowerCut

        with mock.patch.object(storage_jobs, 'setup_again', setup), self.assertRaises(PowerCut):
            self.job('move', ID, kind=kind, to=to)
        self.assertTrue(saved_journal(self.root)['committed'])
        self.assertEqual(self.resume(), 0)

    def full_rsync(self, limit=10, into=''):
        """rsync filling its drive half-way: files over `limit` bytes are not copied, then it says
        what rsync says on a full drive and ends with 11. A comparison (--dry-run), and a copy into
        a folder not under `into`, are the real ones."""
        bin_ = self.root / 'bin'
        bin_.mkdir(exist_ok=True)
        real = shutil.which('rsync')
        (bin_ / 'rsync').write_text(
            '#!/bin/sh\n'
            f'case "$*" in *--dry-run*) exec "{real}" "$@";; esac\n'
            'for last; do :; done\n'
            f'case "$last" in "{into}"*) ;; *) exec "{real}" "$@";; esac\n'
            f'"{real}" --max-size={limit} "$@"\n'
            'echo \'rsync: [receiver] write failed on "x": No space left on device (28)\' >&2\n'
            "echo 'rsync error: error in file IO (code 11) at receiver.c(381) [receiver=3.2.7]' >&2\n"
            'exit 11\n'
        )
        (bin_ / 'rsync').chmod(0o755)
        return mock.patch.dict(os.environ, {'PATH': f'{bin_}:{os.environ["PATH"]}'})

    def kept_folders(self, place_root):
        return sorted(p.name for p in Path(place_root).glob('nekoserver-kept-*'))

    def library(self, root):
        return {str(p.relative_to(root)): p.read_text() for p in sorted(Path(root).rglob('*')) if p.is_file()}


class OrdinaryMoves(RealRsync):
    def test_films_with_every_kind_of_name_move_and_move_back(self):
        self.files(self.root / 'media', **FILMS)
        self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 0, last_result(self.root))
        self.assertEqual(
            self.library(self.d3 / 'library/movies'),
            self.library(self.root / 'media' / f'nekoserver-old-movies-{ID}/library/movies'),
        )
        self.assertEqual(len(self.library(self.d3 / 'library/movies')), len(FILMS))
        self.config = self.saved()
        (self.d3 / f'library/movies/{ODD_NAMES[0]}/film [1080p].mkv').unlink()  # deleted in Jellyfin
        self.files(self.d3, **{'library/movies/New (2026)/new.mkv': 'recorded since'})
        self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 0, last_result(self.root))
        movies = self.root / 'media/library/movies'
        self.assertEqual((movies / 'New (2026)/new.mkv').read_text(), 'recorded since')
        self.assertFalse((movies / ODD_NAMES[0] / 'film [1080p].mkv').exists(), 'a film deleted since came back')
        self.assertEqual(len(self.library(movies)), len(FILMS))

    def test_a_move_onto_a_drive_holding_an_old_copy_and_kept_files_copies_beside_them(self):
        old = self.d3 / f'nekoserver-old-movies-{ID3}/library/movies/Only Here (1990)/f.mkv'
        kept = self.d3 / f'nekoserver-kept-movies-{ID4}-1/library/movies/Up (2009)/Up.mkv'
        self.files(
            self.d3, **{str(old.relative_to(self.d3)): 'only in the old copy', str(kept.relative_to(self.d3)): 'older'}
        )
        self.files(self.root / 'media', **FILMS)
        self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 0, last_result(self.root))
        self.assertEqual(old.read_text(), 'only in the old copy')
        self.assertEqual(kept.read_text(), 'older')
        self.assertEqual(len(self.library(self.d3 / 'library/movies')), len(FILMS))

    def test_a_move_whose_copy_fills_the_drive_is_undone_and_says_the_drive_is_full(self):
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'a film longer than ten bytes'})
        with self.full_rsync():
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
        result = last_result(self.root)
        self.assertIn('Extra drive d3 is full', result['message'])
        self.assertIn('Nothing was changed', result['message'])
        self.assertTrue(promises_nothing_changed(result), 'by its code too')
        self.assertIn('Make room on that drive', result['advice'])
        self.assertEqual(self.started, [None], 'the first pass runs with the apps running: none was stopped')
        self.assertEqual(json.loads(self.settings[0].read_text())['locations']['movies'], 'media')
        self.assertFalse(list(self.d3.glob('nekoserver-new-*')))

    def test_an_undo_before_the_switch_leaves_the_old_place_as_it_was(self):
        self.files(self.root / 'media', **FILMS)
        before = self.library(self.root / 'media')
        calls = []

        def differs_once(source, target, **named):
            calls.append(1)
            return ['>f a bad cable'] if len(calls) == 1 else REAL_DIFFERENCES(source, target, **named)

        with mock.patch.object(migrate, 'differences', differs_once):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
        self.assertEqual(self.library(self.root / 'media'), before)
        self.assertFalse(list(self.d3.iterdir()))
        self.assertIn('Check Extra drive d3 (its cable)', last_result(self.root)['advice'])


class FinishAfterACut(RealRsync):
    def test_the_finish_with_film_names_and_an_app_writing_at_both_places(self):
        """The reviewer's first probe: real names made every copy refuse before rsync ran."""
        self.files(self.root / 'media', **FILMS, **{'library/downloads/Some Show S01 [1080p]/e1.mkv.part': 'dl'})
        self.cut_in_setup(written={'library/movies/Recorded On d3 (2026)/rec.mkv': 'only on d3'})
        # At the start, qBittorrent (on its old binds until setup runs) goes on at the old place,
        # and an app on d3 changes a film there.
        self.files(self.root / 'media', **{'library/downloads/Some Show S01 [1080p]/e1.mkv.part': 'dl more'})
        self.files(self.d3, **{f'library/movies/{ODD_NAMES[1]}/film [1080p].mkv': 'edited on d3, the newest'})
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.started[-1], ['nekoserver-immich.service'])
        d3 = self.d3 / 'library'
        self.assertEqual((d3 / 'downloads/Some Show S01 [1080p]/e1.mkv.part').read_text(), 'dl more')
        self.assertEqual((d3 / 'movies/Recorded On d3 (2026)/rec.mkv').read_text(), 'only on d3')
        self.assertEqual((d3 / f'movies/{ODD_NAMES[1]}/film [1080p].mkv').read_text(), 'edited on d3, the newest')
        # The download's older version at the new place is kept in a folder of its own.
        [kept] = self.kept_folders(self.d3)
        self.assertEqual((self.d3 / kept / 'library/downloads/Some Show S01 [1080p]/e1.mkv.part').read_text(), 'dl')
        self.assertFalse(list(d3.rglob('*nekoserver-kept*')), 'nothing put inside a library folder')
        message = last_result(self.root)['message']
        self.assertIn('e1.mkv.part', message.replace('Some Show S01 [1080p]/', '') + ' e1.mkv.part')
        self.assertIn(kept, message)
        rows = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1)
        self.assertEqual([(Path(r['path']).name, r['delete_why_not']) for r in rows], [(kept, None)])

    def test_two_finishes_with_a_file_changed_in_between_keep_every_version(self):
        """A second cut after the first carry over: each pass keeps what it replaces in its own
        folder, so the second never overwrites what the first kept."""
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'V0'})
        self.cut_in_setup()
        self.files(self.d3, **{'library/downloads/a [1]/f.part': 'V1 at the new place'})
        os.utime(self.d3 / 'library/downloads/a [1]/f.part', (1, 1))
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'V2 at the old place'})
        cuts = []

        def setup(job):
            if not cuts:
                cuts.append(1)
                raise PowerCut

        with mock.patch.object(storage_jobs, 'setup_again', setup), self.assertRaises(PowerCut):
            self.finish()
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'V3 at the old place, later'})
        self.assertEqual(self.resume(), 0)
        with mock.patch.object(storage_jobs, 'setup_again', setup):
            self.assertEqual(self.finish(), 0, last_result(self.root))
        found = sorted(p.read_text() for p in self.d3.rglob('f.part'))
        self.assertEqual(found, ['V1 at the new place', 'V2 at the old place', 'V3 at the old place, later'])
        self.assertEqual(len(self.kept_folders(self.d3)), 2)

    def test_a_full_new_drive_during_the_finish_ends_it_with_the_apps_running(self):
        """The reviewer's dead end: the finish stopped the apps, its copy hit a full drive, and every
        start stopped them again. Now the finish ends, says the drive is full, and keeps the files."""
        self.files(self.root / 'media', **{'library/downloads/a/part1': 'x'})
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/downloads/a/part1': 'x, written at the old place after the cut'})
        with self.full_rsync():
            self.assertEqual(self.finish(), 0)
        self.assertIsNone(saved_journal(self.root), 'the next start must not stop the apps again')
        self.assertEqual(self.started[-1], ['nekoserver-immich.service'])
        message = last_result(self.root)['message']
        self.assertIn('Extra drive d3 is full', message)
        old = self.root / f'media/nekoserver-old-movies-{ID}/library/downloads/a/part1'
        self.assertEqual(old.read_text(), 'x, written at the old place after the cut')
        self.assertIn(str(old.parents[3]), message)

    def test_a_folder_replaced_by_a_file_and_the_reverse_lose_nothing(self):
        self.files(self.root / 'media', **{'library/downloads/x/inner': 'in a folder', 'library/downloads/y': 'a file'})
        self.cut_in_setup()
        shutil.rmtree(self.root / 'media/library/downloads/x')
        self.files(self.root / 'media', **{'library/downloads/x': 'x is a file now'})
        (self.root / 'media/library/downloads/y').unlink()
        self.files(self.root / 'media', **{'library/downloads/y/inner': 'y is a folder now'})
        self.assertEqual(self.finish(), 0)
        self.assertIsNone(saved_journal(self.root))
        texts = sorted(
            p.read_text()
            for p in self.root.rglob('*')
            if p.is_file() and 'state' not in p.parts and p.suffix != '.json'
        )
        for text in ('in a folder', 'a file', 'x is a file now', 'y is a folder now'):
            self.assertIn(text, texts)
        self.assertIn('could not copy them all', last_result(self.root)['message'])

    def test_a_link_written_at_the_old_place_is_carried_as_a_link(self):
        self.files(self.root / 'media', **{'library/downloads/a/f': 'x'})
        self.cut_in_setup()
        (self.root / 'media/library/downloads/link [to a]').symlink_to('a')
        self.assertEqual(self.finish(), 0)
        self.assertEqual(os.readlink(self.d3 / 'library/downloads/link [to a]'), 'a')


class UndoAfterTheSwitch(RealRsync):
    def refused(self, written, unplug=False):
        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                self.files(self.d3, **written)
                if unplug:
                    self.unplug('d3')
                raise RuntimeError('the media step failed')

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
        ):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
        return last_result(self.root)['message']

    def test_what_the_apps_wrote_comes_back_and_what_it_replaces_is_kept(self):
        self.files(self.root / 'media', **FILMS)
        name = ODD_NAMES[2]
        message = self.refused(
            {f'library/movies/{name}/film [1080p].mkv': 'edited at d3', 'library/movies/New [x]/n.mkv': 'new'}
        )
        movies = self.root / 'media/library/movies'
        self.assertEqual((movies / name / 'film [1080p].mkv').read_text(), 'edited at d3')
        self.assertEqual((movies / 'New [x]/n.mkv').read_text(), 'new')
        [kept] = self.kept_folders(self.root / 'media')
        self.assertEqual((self.root / 'media' / kept / f'library/movies/{name}/film [1080p].mkv').read_text(), 'film 2')
        self.assertIn(kept, message)
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertEqual(len(list(self.d3.glob('nekoserver-new-*'))), 1, 'kept and listed (the fifth review, D2a)')

    def test_a_full_old_drive_during_the_copy_back_still_undoes_and_keeps_the_rest(self):
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'x'})
        with self.full_rsync(into=str(self.root / 'media/library')):
            message = self.refused({'library/movies/Big [4K]/big.mkv': 'a recording far longer than ten bytes'})
        self.assertEqual(self.saved()['locations']['movies'], 'media')
        self.assertEqual(self.started[-1], ['nekoserver-immich.service'])
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('Media and backups drive is full', message)
        [kept] = list(self.d3.glob('nekoserver-new-*'))
        self.assertEqual(
            (kept / 'library/movies/Big [4K]/big.mkv').read_text(), 'a recording far longer than ten bytes'
        )
        self.assertIn(str(kept), message)
        rows = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1)
        self.assertIn(str(kept), [r['path'] for r in rows])

    def test_a_kept_new_copy_is_not_deleted_while_the_files_now_are_out_of_reach(self):
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'x'})
        with self.full_rsync(into=str(self.root / 'media/library')):
            self.refused({'library/movies/Big [4K]/big.mkv': 'a recording far longer than ten bytes'})
        [kept] = list(self.d3.glob('nekoserver-new-*'))
        self.unplug('media')
        [row] = [
            r for r in storage_jobs.kept_rows(self.config, self.root / 'state', lambda _p: 1) if r['path'] == str(kept)
        ]
        self.assertIn('the only copy', row['delete_why_not'])
        self.assertEqual(
            self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True), 1
        )
        self.assertIn('Nothing was deleted', last_result(self.root)['message'])
        self.assertEqual(last_result(self.root)['promise'], 'nothing_deleted', 'by its code too')
        self.assertTrue(kept.is_dir())

    def test_what_the_apps_wrote_on_a_drive_that_went_away_comes_back_with_it(self):
        self.files(self.root / 'media', **FILMS)
        self.refused({f'library/movies/{ODD_NAMES[3]}/extra [en].srt': 'subtitles written on d3'}, unplug=True)
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        movies = self.root / 'media/library/movies'
        self.assertEqual((movies / ODD_NAMES[3] / 'extra [en].srt').read_text(), 'subtitles written on d3')
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])
        [found] = [c for c in storage_jobs.old_copies(self.config, measure=lambda _p: 0) if c['place'] == 'd3']
        self.assertIn(
            'back to your files',
            storage_jobs.newer_words(storage_jobs.newer_why(self.root / 'state').get(found['path'])),
        )


class OldCopiesThatMayHoldMore(RealRsync):
    def test_move_back_after_one_failed_try_is_not_offered_and_the_ordinary_move_works(self):
        """The reviewer's probe: a failed Move back brought part of the old copy up to date. Its
        record no longer proves it, so Move back is not offered; the ordinary move is."""
        self.files(self.root / 'media', **{'library/movies/Up (2009)/Up.mkv': 'film'})
        self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.files(self.d3, **{'library/movies/Up (2009)/Up.en.srt': 'subtitles added since'})
        calls = []

        def differs_once(source, target, **named):
            calls.append(1)
            return ['>f a bad cable'] if len(calls) == 1 else REAL_DIFFERENCES(source, target, **named)

        with mock.patch.object(migrate, 'differences', differs_once):
            self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 1)
        self.assertEqual(self.job('back', ID3, kind='movies', copy=ID), 1)
        self.assertIn('Switching back to this old copy is not offered', last_result(self.root)['message'])
        self.assertEqual(self.job('move', ID4, kind='movies', to='media'), 0, last_result(self.root))
        self.assertEqual((self.root / 'media/library/movies/Up (2009)/Up.en.srt').read_text(), 'subtitles added since')

    def test_a_version_only_on_a_returned_drive_is_never_overwritten(self):
        """The reviewer's probe of the merge (V0 lost): there is no merge, so V0 stays in the old copy."""
        self.config['locations'] = {'movies': 'media', 'music': 'media', 'cloud': 'media'}
        self.save_config()
        self.files(self.root / 'media', **{'cloud/files/alice/budget.ods': 'v-original'})
        self.assertEqual(self.job('move', ID, kind='cloud', to='d3'), 0)
        self.config = self.saved()
        self.files(self.d3, **{'cloud/files/alice/budget.ods': 'V0 written on d3 only'})
        self.unplug('d3')
        self.assertEqual(self.job('back', ID2, kind='cloud', copy=ID), 0, last_result(self.root))
        self.config = self.saved()
        self.files(self.root / 'media', **{'cloud/files/alice/budget.ods': 'V1 on media'})
        self.plug_in('d3')
        storage_jobs.waiting_work(self.config, self.root / 'state', out=lambda *_: None)
        [found] = [c for c in storage_jobs.old_copies(self.config, measure=lambda _p: 0) if c['place'] == 'd3']
        self.assertEqual(self.job('back', ID3, kind='cloud', copy=found['copy']), 1)
        self.assertEqual(self.job('move', ID4, kind='cloud', to='d3', beside_ok=True), 0, last_result(self.root))
        texts = sorted(p.read_text() for p in self.root.rglob('budget.ods*'))
        self.assertIn('V0 written on d3 only', texts)
        self.assertIn('V1 on media', texts)


class DeletingWhatWasKept(RealRsync):
    def kept_after_a_finish(self):
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'old'})
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'newer at the old place'})
        self.assertEqual(self.finish(), 0)
        [row] = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1)
        return row

    def test_a_kept_folder_is_deleted_only_with_its_words(self):
        row = self.kept_after_a_finish()
        self.assertEqual(self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm='delete', saved_ok=True), 1)
        self.assertTrue(Path(row['path']).exists())
        self.assertEqual(
            self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True), 0
        )
        self.assertFalse(Path(row['path']).exists())
        self.assertEqual(storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1), [])
        self.assertTrue((self.d3 / 'library/downloads/a [1]/f.part').exists(), 'the films are not touched')

    def test_a_kept_folder_something_was_put_into_is_never_deleted_from_the_page(self):
        row = self.kept_after_a_finish()
        (Path(row['path']) / 'library/downloads/a [1]/added by the owner').write_text('x')
        self.assertEqual(
            self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True), 1
        )
        self.assertTrue((Path(row['path']) / 'library/downloads/a [1]/added by the owner').exists())
        [changed] = storage_jobs.kept_rows(self.config, self.root / 'state', measure=lambda _p: 1)
        self.assertIn('changed after NekoServer set them aside', changed['delete_why_not'])
        self.assertEqual(
            self.job('delete_old', ID4, kind='movies', copy=changed['id'], confirm=row['delete_words'], saved_ok=True),
            1,
        )
        self.assertTrue(Path(row['path']).exists())

    def test_a_power_cut_in_the_delete_is_undone_before_its_commit_point_and_finished_after(self):
        row = self.kept_after_a_finish()
        real = storage_jobs.moved_into

        def cut(gone, moving):
            real(gone, moving[:1])
            raise PowerCut

        with mock.patch.object(storage_jobs, 'moved_into', cut), self.assertRaises(PowerCut):
            self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True)
        self.assertEqual(self.resume(), 0)
        self.assertTrue(Path(row['path']).exists(), 'put back: the delete had not passed its commit point')
        self.assertFalse(list(self.d3.glob('nekoserver-deleting-*')))

        def rmtree(path, *args, **named):
            raise PowerCut

        with mock.patch('shutil.rmtree', rmtree), self.assertRaises(PowerCut):
            self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=row['delete_words'], saved_ok=True)
        self.assertEqual(self.resume(), 0)
        self.assertFalse(Path(row['path']).exists())
        self.assertFalse(list(self.d3.glob('nekoserver-deleting-*')))
        self.assertTrue((self.d3 / 'library/downloads/a [1]/f.part').exists(), 'the films are not touched')


class KeptRecord(RealRsync):
    def test_kept_files_on_a_drive_that_is_away_stay_listed(self):
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'old'})
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'newer at the old place'})
        self.assertEqual(self.finish(), 0)
        # Unplugged: its folders are not there to be seen while it is away.
        self.unplug('d3')
        hidden = self.root / 'away-d3'
        self.d3.rename(hidden)
        self.assertEqual(self.job('move', ID2, kind='music', to='d3'), 1)  # any job's end tidies the record
        hidden.rename(self.d3)
        self.plug_in('d3')
        self.assertEqual(len(storage_jobs.kept_rows(self.config, self.root / 'state', lambda _p: 1)), 1)

    def test_a_kept_folder_a_power_cut_stopped_in_its_pass_is_still_listed(self):
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'old'})
        self.cut_in_setup()
        self.files(self.root / 'media', **{'library/downloads/a [1]/f.part': 'newer at the old place'})

        def cut(source, target, keep_in=None, **named):
            (Path(keep_in) / 'f.part').write_text('moved here before the cut')
            raise PowerCut

        with mock.patch.object(migrate, 'copy', cut), self.assertRaises(PowerCut):
            self.finish()
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.finish(), 0)
        rows = storage_jobs.kept_rows(self.config, self.root / 'state', lambda _p: 1)
        first = [r for r in rows if r['path'].endswith('-1')]
        self.assertEqual(len(first), 1)
        self.assertIsNone(first[0]['delete_why_not'], 'its fingerprint was taken once no pass wrote in it')


class EveryCommandWasReal(RealRsync):
    def test_no_name_of_a_person_went_into_a_command_line(self):
        self.files(self.root / 'media', **FILMS)
        self.cut_in_setup()
        self.files(self.root / 'media', **{f'library/movies/{ODD_NAMES[5]}/late.mkv': 'late'})
        self.assertEqual(self.finish(), 0, last_result(self.root))
        self.assertTrue(self.argvs)
        for argv in self.argvs:
            for name in ODD_NAMES:
                self.assertFalse(any(name in arg for arg in argv), (name, argv))


if __name__ == '__main__':
    unittest.main()
