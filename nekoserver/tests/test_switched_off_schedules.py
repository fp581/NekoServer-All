"""1.2.3, a real server upgraded from 1.1.0 with the music backup switched off: the
schedule was stopped but its files still named 1.1.0's folders, the upgrade's last check
("every NekoServer service runs the new release") failed on them, and the old release was
put back. A switched-off schedule keeps its files, now naming this release."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import upgrade
from modules import _schedules
from neko_common import VERSION

SERVICE = """[Unit]
Description=NekoServer versioned music backup
[Service]
Type=oneshot
ExecStart=/srv/nekoserver/installer/runtime/v1.1.0/nekoserver-runtime music-backup --config /etc/nekoserver-backups/storage.json
"""
TIMER = """[Unit]
Description=NekoServer nightly music backup
[Timer]
OnCalendar=*-*-* 03:45:00
"""


class SwitchedOffTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.units = Path(folder.name)
        (self.units / 'nekoserver-music-backup.service').write_text(SERVICE)
        (self.units / 'nekoserver-music-backup.timer').write_text(TIMER)
        self.ran = []

    def retire(self):
        paths = [self.units / 'nekoserver-music-backup.timer', self.units / 'nekoserver-music-backup.service']
        _schedules.retire(paths, lambda argv, **how: self.ran.append(argv))

    def test_the_kept_files_name_this_release_and_pass_the_upgrades_check(self):
        with mock.patch.object(upgrade, 'UNITS', self.units):
            self.assertEqual(upgrade.services_behind(VERSION, self.units), ['nekoserver-music-backup.service'])
            self.retire()
            self.assertEqual(upgrade.services_behind(VERSION, self.units), [])
        text = (self.units / 'nekoserver-music-backup.service').read_text()
        self.assertIn(f'/installer/runtime/v{VERSION}/nekoserver-runtime music-backup', text)
        # Still switched off: stopped and disabled, and systemd told the files changed.
        self.assertIn(['systemctl', 'disable', '--now', 'nekoserver-music-backup.timer'], self.ran)
        self.assertIn(['systemctl', 'stop', 'nekoserver-music-backup.service'], self.ran)
        self.assertEqual(self.ran[-1], ['systemctl', 'daemon-reload'])

    def test_a_beta_s_folder_moves_to_this_release_too(self):
        # 1.2.5: an upgrade to the 2.0.0 beta that fails is put back to this release, and the
        # beta's setup had already pointed switched-off schedules at /v2.0.0-beta.2/. Not
        # read as a release folder (1.2.4's rule), they stayed there and the put-back ended
        # as "needs you" ("these services do not run 1.2.4").
        unit = self.units / 'nekoserver-music-backup.service'
        unit.write_text(SERVICE.replace('/v1.1.0/', '/v2.0.0-beta.2/'))
        with mock.patch.object(upgrade, 'UNITS', self.units):
            self.retire()
            self.assertEqual(upgrade.services_behind(VERSION, self.units), [])
        self.assertIn(f'/installer/runtime/v{VERSION}/nekoserver-runtime music-backup', unit.read_text())

    def test_a_schedule_that_is_not_there_is_left_alone(self):
        (self.units / 'nekoserver-music-backup.service').unlink()
        (self.units / 'nekoserver-music-backup.timer').unlink()
        self.retire()
        self.assertEqual(self.ran, [])


if __name__ == '__main__':
    unittest.main()
