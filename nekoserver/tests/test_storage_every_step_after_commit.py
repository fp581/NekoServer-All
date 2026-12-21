"""Every step of a drive move after its commit point, cut off.

The four ways a move goes on after the settings name the new place: the finish (setup, the old
folders retired), the undo when setup refuses the new place (unswitch), the undo when the new
drive goes away after the switch (undo_lost_switch, then the files brought back when it returns),
and the old folders retired later because their drive was away. Each is stopped at every rename,
unlink, rmdir, delete, copy and journal write it makes, as a failure (a journal write that fails
when the system disk is full, say) and as a power cut followed by the start's repair. An app
writes at the new place during setup, and after the cut a phone uploads there and a Samba share
saves at both places. Then the owner's rule: every file the family had or wrote is still on one
of the drives, exactly as it was written (a duplicate to tidy is fine; a lost file never is)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import shutil
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests import foreign_files  # noqa: E402
from tests.test_storage_jobs import Jobs, last_result, saved_journal  # noqa: E402

FILMS = {'library/tv/show.mkv': 'show', 'library/tv/Show/s01.mkv': 'episode', 'library/downloads/a.part': 'dl'}


class EveryStepAfterCommit(Jobs):
    STEPS = foreign_files.Steps(
        (os, 'rename'),
        (os, 'unlink'),
        (os, 'rmdir'),
        (shutil, 'rmtree'),
        (migrate, 'copy'),
        (storage_jobs.Job, 'journal'),
    )

    def setUp(self):
        super().setUp()
        self.d3 = self.root / 'drives/d3'
        for patch in (
            mock.patch.object(storage_jobs, 'run'),
            mock.patch.object(storage_jobs, 'sync_drives', return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def scene(self):
        for name in ('media', 'drives/d3', 'state', 'run', 'outside'):
            shutil.rmtree(self.root / name, ignore_errors=True)
            (self.root / name).mkdir(parents=True)
        self.unplugged.clear()
        self.config = json.loads(json.dumps(self.config))
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        self.files(self.root / 'media', **FILMS)
        self.family = {Path(rel).name: text for rel, text in FILMS.items()}
        self.writes = 0
        # A link of the family's in the library: moved with it, never followed.
        os.symlink(self.root / 'outside/elsewhere.mkv', self.root / 'media/library/tv/family-link')
        # The owner's own things at the top of both drives and beside the films' folders: never
        # touched at all (foreign_files.every_step checks them where they are).
        sentinel = foreign_files.Sentinel(self, self.root / 'outside')
        sentinel.plant([self.root / 'media', self.d3])
        return sentinel

    def write(self, folder, who):
        """A file someone saves in `folder`: noted, as it must be found again."""
        self.writes += 1
        name = f'{who}-{self.writes}.dat'
        self.files(folder, **{name: f'{who} wrote this, write {self.writes}'})
        self.family[name] = f'{who} wrote this, write {self.writes}'

    def run_move(self, setup, commit=None):
        real = storage_jobs.Job.commit

        def committed(job, phase, change, **undo):
            real(job, phase, change, **undo)
            if commit and phase == 'switch':
                commit()

        with (
            mock.patch.object(storage_jobs, 'setup_again', setup),
            mock.patch.object(storage_jobs, 'refused_place', return_value=True),
            mock.patch.object(storage_jobs.Job, 'commit', committed),
        ):
            self.run_job('move', kind='movies', to='d3')

    def app_writes(self, refuse=False):
        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                self.write(self.d3 / 'library/tv', 'app')
                if refuse:
                    raise RuntimeError('the media step failed')

        return setup

    def owner_adds(self, _sentinel):
        """After the cut: a phone uploads at the new place, Samba saves at both places."""
        for place, folder, who in (
            ('d3', 'library/tv', 'phone'),
            ('d3', 'library/movies', 'samba'),
            ('media', 'library/tv', 'samba'),
        ):
            if not storage_jobs.away(self.config, place):
                self.write(storage_jobs.root_of(self.config, place) / folder, who)

    def resume(self):
        quiet = {'out': lambda *_: None}
        storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', **quiet)
        storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run', **quiet)

    def retry(self):
        """Every drive back, "Try again" while the journal waits, and what waited done; then
        nothing of the family's is lost."""
        self.unplugged.clear()
        if saved_journal(self.root):
            self.run_job('retry')
        storage_jobs.waiting_work(self.saved(), self.root / 'state', out=lambda *_: None)
        self.assert_nothing_lost()

    def assert_nothing_lost(self):
        found = {}
        for path in self.root.rglob('*'):
            if path.is_file() and not path.is_symlink() and 'outside' not in path.parts and 'state' not in path.parts:
                found.setdefault(path.name, set()).add(path.read_text())
        for name, text in self.family.items():
            self.assertIn(text, found.get(name, set()), f'{name} ("{text}") is on no drive any more')
        # Looked for by name among everything: before Python 3.12, rglob('family-link') skips a
        # link whose target is not there.
        links = {os.readlink(p) for p in self.root.rglob('*') if p.name == 'family-link' and p.is_symlink()}
        self.assertIn(str(self.root / 'outside/elsewhere.mkv'), links, "the family's link is on no drive any more")

    def every_step(self, run):
        foreign_files.every_step(self, self.STEPS, self.scene, run, self.retry, self.resume, self.owner_adds)

    def test_the_finish(self):
        self.every_step(lambda: self.run_move(self.app_writes()))

    def test_the_undo_when_setup_refuses_the_new_place(self):
        self.every_step(lambda: self.run_move(self.app_writes(refuse=True)))

    def test_the_undo_when_the_new_drive_goes_after_the_switch(self):
        def gone():
            self.write(self.d3 / 'library/tv', 'phone')
            self.unplug('d3')

        self.every_step(lambda: self.run_move(self.app_writes(), commit=gone))

    def test_the_old_folders_retired_once_their_drive_is_back(self):
        self.every_step(lambda: self.run_move(self.app_writes(), commit=lambda: self.unplug('media')))


class PartialDeletes(Jobs):
    """A delete the power cuts off half-way, and the start that goes on with it."""

    def setUp(self):
        super().setUp()
        self.config['locations'] = {'movies': 'media', 'music': 'media'}
        self.files(self.root / 'media', **FILMS)
        for path in self.settings:
            path.write_text(json.dumps(self.config))

    def cut_after_one_file(self):
        """shutil.rmtree that removes its deepest file, then the power goes off."""

        def rmtree(path, *args, **kwargs):
            deepest = max((p for p in Path(path).rglob('*') if p.is_file()), key=lambda p: len(p.parts))
            deepest.unlink()  # a file inside a folder of the copy: that folder no longer matches its record
            raise foreign_files.PowerCut

        return mock.patch.object(shutil, 'rmtree', rmtree)

    def resume(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run', out=lambda *_: None)

    def test_an_undo_cut_in_the_delete_of_its_new_copy_finishes_it_and_keeps_nothing_half(self):
        """The taken_back guard: the undo done again at the start does not judge the half-deleted
        copy again (it would no longer match the switch's record, and be kept as possibly
        someone else's); it finishes deleting it."""
        cut = self.cut_after_one_file()
        with mock.patch.object(storage_jobs.Job, 'commit', side_effect=OSError('Read-only file system')):
            with cut, self.assertRaises(foreign_files.PowerCut):
                self.run_job('move', kind='movies', to='d3')
        self.assertTrue(saved_journal(self.root)['undo']['taken_back'])
        self.resume()
        self.assertFalse(list((self.root / 'drives/d3').glob('nekoserver-new-*')), 'a half-deleted copy was kept')
        self.assertNotIn('kept in', last_result(self.root)['message'])
        self.assertEqual((self.root / 'media/library/tv/show.mkv').read_text(), 'show')

    def test_a_delete_of_an_old_copy_cut_half_way_is_finished_at_the_start_and_touches_nothing_else(self):
        self.assertEqual(self.run_job('move', kind='movies', to='d3'), 0)
        self.config = self.saved()
        self.files(self.root / 'media', **{'beside.txt': 'the owner\'s'})
        cut = self.cut_after_one_file()
        with cut, self.assertRaises(foreign_files.PowerCut):
            self.run_job(
                'delete_old',
                kind='movies',
                copy=self.copy_id('movies', self.request('x')['id']),
                confirm='delete films and shows',
            )
        self.resume()
        self.assertFalse([p for p in (self.root / 'media').iterdir() if p.name.startswith('nekoserver-')])
        self.assertEqual((self.root / 'media/beside.txt').read_text(), "the owner's")
        self.assertEqual((self.root / 'drives/d3/library/tv/show.mkv').read_text(), 'show')
        self.assertEqual(last_result(self.root)['state'], 'resumed')
