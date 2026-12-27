"""lab/real_apps.py: which data folder it takes from its command line. (What it checks in
the real apps is run by .github/workflows/real-apps.yml, not here.)"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('lab_real_apps', ROOT / 'lab/real_apps.py')
real_apps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real_apps)


class DataFolderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(os.path.realpath(folder.name))
        self.servers, self.outside = self.top / 'srv', self.top / 'srv-other'
        self.data = self.servers / 'nekoserver'
        self.data.mkdir(parents=True)
        self.outside.mkdir()
        patch = mock.patch.object(real_apps, 'SERVERS', str(self.servers))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_folder_where_servers_are_kept_is_taken(self):
        self.assertEqual(real_apps.data_folder(str(self.data)), self.data)

    def test_any_other_folder_is_refused(self):
        (self.servers / 'link').symlink_to(self.outside)
        for refused in (self.outside, self.servers, f'{self.data}/../../srv-other', f'{self.servers}/link'):
            asked = str(refused)
            with self.subTest(asked):
                with self.assertRaisesRegex(SystemExit, 'ROOT must be a folder inside'):
                    real_apps.data_folder(asked)

    def test_a_folder_that_is_not_there_is_refused(self):
        missing = str(self.servers / 'missing')
        with self.assertRaisesRegex(SystemExit, 'ROOT must be a folder that exists'):
            real_apps.data_folder(missing)

    def test_seed_writes_bazarrs_settings_only_in_a_folder_it_takes(self):
        with mock.patch('builtins.print'):
            self.assertEqual(real_apps.main(['real_apps.py', 'seed', str(self.data)]), 0)
        key = (self.data / real_apps.SEEDED_KEY).read_text()
        self.assertEqual(key, real_apps.bazarr_setup.bazarr_key(self.data))
        refused = ['real_apps.py', 'seed', str(self.outside)]
        with self.assertRaises(SystemExit):
            real_apps.main(refused)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_the_checks_do_not_start_in_a_refused_folder(self):
        refused = ['real_apps.py', str(self.outside)]
        with mock.patch.object(real_apps, 'make_the_show') as made, self.assertRaises(SystemExit):
            real_apps.main(refused)
        made.assert_not_called()


if __name__ == '__main__':
    unittest.main()
