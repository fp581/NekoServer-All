"""The lab's upgrade the way the dashboard does it (lab/dashboard_upgrade.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dashboard_upgrade', ROOT / 'lab/dashboard_upgrade.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


class DataFolderTests(unittest.TestCase):
    def test_a_fresh_checkout_without_my_config_uses_the_default_apps_drive(self):
        """It stopped with FileNotFoundError on a test server upgraded from a fresh checkout."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lab, 'HERE', Path(tmp)):
            (Path(tmp) / 'config.json').write_text(json.dumps({'data_mount': '/srv/nekoserver'}))
            self.assertEqual(lab.data_folder(), Path('/srv/nekoserver'))
            (Path(tmp) / 'my-config.json').write_text(json.dumps({'data_mount': '/mnt/ssd'}))
            self.assertEqual(lab.data_folder(), Path('/mnt/ssd'))
        # The checkout's own config.json names the default.
        self.assertEqual(json.loads((ROOT / 'config.json').read_text())['data_mount'], '/srv/nekoserver')


if __name__ == '__main__':
    unittest.main()
