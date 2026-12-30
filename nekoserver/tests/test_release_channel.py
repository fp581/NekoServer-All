"""A rebuilt server that had joined the beta stays on it (release_channel.py): the nightly
app backup notes the channel, and setup on a new apps drive reads it there."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backup_origin  # noqa: E402
import release_channel  # noqa: E402
from modules import capacity  # noqa: E402

OLD, NEW = 'a' * 32, 'b' * 32


class CarryOverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = {'data_mount': str(self.root / 'ssd'), 'media_mount': str(self.root / 'hdd')}
        (self.root / 'ssd/installer').mkdir(parents=True)
        self.nightly = self.root / 'hdd' / release_channel.NIGHTLY
        self.usb = self.root / 'usb'
        self.usb_there = True
        self.said = []
        looked = mock.patch.object(capacity, 'look_on_usb', self.look_on_usb)
        looked.start()
        self.addCleanup(looked.stop)

    def look_on_usb(self, uuid, fstype, look):
        return look(self.usb) if self.usb_there else None

    def night(self, day, channel=None, origin=OLD, folder=None):
        night = (folder or self.nightly) / f'snapshot-{day}000000-1'
        night.mkdir(parents=True)
        manifest = {'origin': origin, **({'release_channel': channel} if channel else {})}
        (night / 'manifest.json').write_text(json.dumps(manifest))

    def own_backups_began(self):
        record = self.root / 'ssd' / backup_origin.APPS_RECORD
        record.write_text(json.dumps({'format': 'neko-origin-v1', 'id': NEW, 'since': 0.0}))

    def channel(self):
        """The channel saved on the apps drive after setup looked, or None."""
        release_channel.carry_over(self.config, self.said.append)
        file = self.root / 'ssd' / release_channel.CHOSEN_CHANNEL
        return json.loads(file.read_text())['channel'] if file.exists() else None

    def test_the_newest_backup_of_the_old_server_decides(self):
        self.night(100, 'stable')
        self.night(200, 'beta')
        self.assertEqual(self.channel(), 'beta')
        self.assertEqual(self.said, [release_channel.BETA_AGAIN])
        # The next run finds the choice and says nothing.
        self.assertEqual(self.channel(), 'beta')
        self.assertEqual(len(self.said), 1)

    def test_a_server_that_was_or_left_for_stable_stays_there(self):
        self.assertIsNone(self.channel(), 'a new server')
        self.night(100, 'beta')
        self.night(200, 'stable')
        self.assertIsNone(self.channel())
        self.night(300)  # made by a release that did not note it
        self.assertIsNone(self.channel())
        self.assertEqual(self.said, [])

    def test_a_channel_chosen_on_this_server_stays(self):
        self.night(100, 'beta')
        file = self.root / 'ssd' / release_channel.CHOSEN_CHANNEL
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({'channel': 'stable'}))
        self.assertEqual(self.channel(), 'stable')

    def test_backups_restored_later_count_and_this_servers_own_do_not(self):
        # The Family Nest answered only on a later run: this server made backups meanwhile.
        self.own_backups_began()
        self.night(300, 'stable', origin=NEW)
        self.assertIsNone(self.channel())
        self.night(200, 'beta')
        self.assertEqual(self.channel(), 'beta')

    def test_with_only_the_usb_drive_left_its_copy_decides(self):
        self.night(100, 'beta', folder=self.usb / release_channel.ON_USB)
        self.usb_there = False
        self.assertIsNone(self.channel(), 'the drive is not plugged in')
        self.usb_there = True
        self.assertEqual(self.channel(), 'beta')

    def test_the_usb_drive_is_not_opened_once_this_server_has_backups(self):
        self.own_backups_began()
        with mock.patch.object(capacity, 'look_on_usb') as look:
            self.assertIsNone(self.channel())
        look.assert_not_called()

    def test_folders_the_runtime_did_not_make_are_left_alone(self):
        self.night(100, 'beta')
        (self.nightly / 'snapshot-my-copy').mkdir()
        (self.nightly / 'snapshot-my-copy/manifest.json').write_text('{}')
        self.assertEqual(self.channel(), 'beta')

    def test_the_runtime_notes_the_channel_and_saves_the_choice_the_same_way(self):
        source = {name: (ROOT / f'runtime/src/{name}.rs').read_text() for name in ('app_snapshot', 'updates')}
        usb = (ROOT / 'runtime/src/usb_app_settings.rs').read_text()
        self.assertIn('"release_channel":crate::updates::server_channel(', source['app_snapshot'])
        self.assertIn('"release_channel": nightly["release_channel"]', usb)
        self.assertIn(f'"format": "{release_channel.FORMAT}"', source['updates'])
        self.assertTrue(release_channel.CHOSEN_CHANNEL.endswith('/release-channel.json'))


if __name__ == '__main__':
    unittest.main()
