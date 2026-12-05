"""A release folder counts as in use only when a unit names it as a whole path part:
"/v2.0.0" is also the start of "/v2.0.0-beta.3/", and a plain text match would keep a
release's folders for good once a beta's units named theirs."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import native_runtime  # noqa: E402


class InUseTests(unittest.TestCase):
    def setUp(self):
        self.units = Path(tempfile.mkdtemp())

    def unit(self, text):
        (self.units / 'nekoserver-dashboard.service').write_text(text)

    def test_a_beta_s_folder_is_not_its_release_s(self):
        self.unit('ExecStart=/srv/n/installer/runtime/v2.0.0-beta.3/nekoserver-runtime serve\n')
        self.assertFalse(native_runtime.in_use('/srv/n/installer/runtime/v2.0.0', self.units))
        self.assertTrue(native_runtime.in_use('/srv/n/installer/runtime/v2.0.0-beta.3', self.units))

    def test_the_folder_itself_at_the_end_of_a_line_or_in_quotes_counts(self):
        self.unit('WorkingDirectory=/srv/n/installer/releases/v2.0.0\nEnvironment="A=/srv/n/x/v1.2.4"\n')
        self.assertTrue(native_runtime.in_use('/srv/n/installer/releases/v2.0.0', self.units))
        self.assertTrue(native_runtime.in_use('/srv/n/x/v1.2.4', self.units))


if __name__ == '__main__':
    unittest.main()
