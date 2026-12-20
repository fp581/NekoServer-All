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
from tests.test_storage_jobs import Jobs, copy_deleting, last_result, saved_journal  # noqa: E402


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
