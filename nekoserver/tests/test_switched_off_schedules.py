"""A switched-off schedule (the music backup turned off, say) keeps its files, naming this release:
files still naming an older release's folders fail the upgrade's last check ("every NekoServer
service runs the new release"), and the old release is put back."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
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
        # A release's folder may be a numbered beta's (/v2.0.0-beta.2/); a schedule switched off
        # under one moves on as from any other release.
        unit = self.units / 'nekoserver-music-backup.service'
        unit.write_text(SERVICE.replace('/v1.1.0/', '/v2.0.0-beta.2/'))
        with mock.patch.object(upgrade, 'UNITS', self.units):
            self.retire()
            self.assertEqual(upgrade.services_behind(VERSION, self.units), [])
        self.assertIn(f'/installer/runtime/v{VERSION}/nekoserver-runtime music-backup', unit.read_text())

    def test_the_hdd_unit_switched_off_is_deleted_and_passes_the_upgrades_check(self):
        from modules import server_os

        unit = self.units / server_os.HDD_UNIT
        unit.write_text(
            '[Unit]\nDescription=NekoServer verified media HDD standby policy\n[Service]\n'
            'ExecStart=/usr/local/lib/nekoserver-os/v1.1.0/nekoserver-runtime hdd-policy\n'
        )
        with (
            mock.patch.object(server_os, 'SYSTEMD_UNITS', self.units),
            mock.patch('subprocess.run', lambda argv, **how: self.ran.append(argv)),
        ):
            server_os.hdd_policy_off(mock.Mock())
        self.assertFalse(unit.exists())
        self.assertNotIn(server_os.HDD_UNIT, upgrade.services_behind(VERSION, self.units))
        self.assertEqual(self.ran[-1], ['systemctl', 'daemon-reload'])

    def test_a_schedule_that_is_not_there_is_left_alone(self):
        (self.units / 'nekoserver-music-backup.service').unlink()
        (self.units / 'nekoserver-music-backup.timer').unlink()
        self.retire()
        self.assertEqual(self.ran, [])


if __name__ == '__main__':
    unittest.main()
