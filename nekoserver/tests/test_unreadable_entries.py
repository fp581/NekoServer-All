"""A restore that meets files it cannot read names them from the entries themselves, never
by cutting the exception's own sentence apart."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import neko_common  # noqa: E402


class UnreadableEntriesTests(unittest.TestCase):
    def test_the_restore_names_the_entries_whatever_the_exceptions_words(self):
        problem = neko_common.UnreadableEntries([(Path('/b/photos/a.jpg'), 'Permission denied')])
        problem.args = ('Made-up words with no separator',)
        with mock.patch.object(neko_common, 'strict_files', side_effect=problem):
            with self.assertRaises(RuntimeError) as said:
                neko_common.backup_files('/b')
        self.assertEqual(
            str(said.exception),
            'NekoServer could not read every file of this backup, so nothing was restored. Not read: '
            '/b/photos/a.jpg: Permission denied',
        )


if __name__ == '__main__':
    unittest.main()
