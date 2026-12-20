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
from tests.test_storage_jobs import ID, Jobs, last_result  # noqa: E402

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
        self.assertIn('is in the way', message)
        foreign_files.assert_unchanged_when_said(self, message, before, foreign_files.tree_hash(self.d3))
        self.assertEqual(self.started, [])


if __name__ == '__main__':
    unittest.main()
