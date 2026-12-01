"""1.2.5: an old download folder never sets itself up over the 2.0.0 beta. 1.2.4 read a
beta's folder name ("v2.0.0-beta.2") as no release, so its guard did not fire and running
`sudo bash install.sh` in the old folder would have set 1.2.4 up over the beta."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import capabilities  # noqa: E402
import native_runtime  # noqa: E402


class OldFolderTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.data = self.base / 'ssd'
        self.root = self.base / 'NekoServer-All' / 'nekoserver'
        self.root.mkdir(parents=True)
        (self.root / 'my-config.json').write_text(json.dumps({'data_mount': str(self.data)}))
        self.units = self.base / 'units'
        self.units.mkdir()

    def runs(self, release):
        folder = self.data / 'installer' / 'runtime' / ('v' + release)
        folder.mkdir(parents=True)
        (self.units / 'nekoserver-dashboard.service').write_text(f'ExecStart={folder}/nekoserver-runtime serve\n')

    def test_a_beta_s_folder_is_read(self):
        self.assertEqual(native_runtime.release_number('v2.0.0-beta.2'), (2, 0, 0, 0, 2))
        self.assertGreater(native_runtime.release_number('v2.0.0-beta.2'), native_runtime.release_number('v1.2.5'))

    def test_setup_from_an_old_folder_is_refused_on_a_server_running_the_beta(self):
        self.runs('2.0.0-beta.2')
        said = capabilities.newer_installed(self.root, '1.2.5', self.units, journal=self.base / 'no-upgrade.json')
        self.assertEqual(said, '2.0.0-beta.2')

    def test_the_same_release_or_an_older_one_is_not_refused(self):
        self.runs('1.2.4')
        self.assertIsNone(
            capabilities.newer_installed(self.root, '1.2.5', self.units, journal=self.base / 'no-upgrade.json')
        )


if __name__ == '__main__':
    unittest.main()
