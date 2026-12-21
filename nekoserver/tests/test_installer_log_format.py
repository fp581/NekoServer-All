"""The installer's step lines in install.log are a format, not prose: upgrade.py (of this
release and of the others an upgrade or its way back runs), storage_jobs.py and CI
(real-apps.yml) read them back. Their bytes are pinned here, never reworded or translated."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import installer  # noqa: E402
import setup_progress  # noqa: E402

FROZEN = {
    'LOG_START': 'START ',
    'LOG_PASS': 'PASS ',
    'LOG_FAILED': 'FAILED ',
    'LOG_NEEDS_SETUP': 'NEEDS SETUP ',
    'LOG_UNAVAILABLE': 'UNAVAILABLE ',
    'LOG_BLOCKED': 'BLOCKED ',
    'LOG_FINISHED': 'Finished:',  # the line goes on with a space: 'Finished: 3 of 4 steps done; ...'
}


class LogFormatTests(unittest.TestCase):
    def test_the_markers_are_these_bytes(self):
        for name, marker in FROZEN.items():
            self.assertEqual(getattr(installer, name), marker, name)
        self.assertEqual(installer.MARKERS, tuple(FROZEN.values()))
        # The setup window leaves the step lines (not the last one) out of a question's context.
        self.assertEqual(setup_progress.STEP_MARKERS, tuple(FROZEN.values())[:-1])

    def written(self, outcome):
        said = []
        installer.record_outcome(
            'media', outcome, {'media': {'status': 'running'}}, 'success', installer.Tally(), said.append
        )
        return said[0]

    def test_each_writer_starts_its_line_with_its_marker(self):
        self.assertEqual(self.written(None), 'PASS media')
        self.assertEqual(self.written({'status': 'needs_setup', 'reason': 'r'}), 'NEEDS SETUP media: r')
        self.assertEqual(self.written({'status': 'unavailable', 'reason': 'r'}), 'UNAVAILABLE media: r')
        said = []
        tally = installer.Tally()
        tally.failures = ['a']
        installer.finished(['a', 'b'], tally, mock.Mock(side_effect=said.append, path='/x/install.log'))
        self.assertEqual(said, ['Finished: 1 of 2 steps done; 1 failed, waiting or unfinished; log=/x/install.log'])

    def test_a_failed_step_is_started_then_failed(self):
        said = []
        module = SimpleNamespace(run=mock.Mock(side_effect=RuntimeError('broke')))
        with tempfile.TemporaryDirectory() as folder:
            log = mock.Mock(side_effect=said.append, path=Path(folder) / 'install.log')
            installer.tried_step('media', {'media': {'object': module}}, None, {}, Path(folder) / 's.json', log, False)
        self.assertEqual(said, ['START media', 'FAILED media: broke'])


if __name__ == '__main__':
    unittest.main()
