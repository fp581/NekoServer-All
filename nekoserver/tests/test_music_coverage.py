"""Every place that holds data is in a backup or listed as not backed up: music on a drive
of its own is copied when Music is on (the nightly music copy is off by default)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backup_plan  # noqa: E402
import neko_common  # noqa: E402
from modules import dashboard, music_backup  # noqa: E402

OWN = {
    'data_mount': '/srv/nekoserver',
    'media_mount': '/mnt/nekoserver-media',
    'media_apps': {'movies': False, 'music': True, 'photos': False},
    'music': {'backup_enabled': False},
    'storage': {'d3': {'uuid': 'hdd2-0001', 'fstype': 'ext4'}},
    'locations': {'music': 'd3'},
}


class MusicCoverageTests(unittest.TestCase):
    def test_music_on_a_drive_of_its_own_is_copied_whatever_the_old_switch(self):
        self.assertTrue(neko_common.music_backed_up(OWN))
        beside = {**OWN, 'locations': {'music': 'media'}}
        self.assertFalse(neko_common.music_backed_up(beside))
        self.assertFalse(neko_common.music_backed_up({**OWN, 'media_apps': {'music': False}}))
        self.assertTrue(neko_common.music_backed_up({**beside, 'music': {'backup_enabled': True}}))

    def test_the_dashboard_is_told_what_the_schedule_goes_by(self):
        """The Backups page called the music backup off from the switch alone, while a folder of the
        person's own ("Back this up too?" answered yes) was copied each night."""
        shipped = json.loads((ROOT / 'config.json').read_text())
        folder = {'path': '/mnt/tank/music', 'holds': 'music', 'use': 'in_place', 'slot': 'music'}
        switch_off = {**shipped, 'media_apps': {'music': True}, 'music': {'backup_enabled': False}}
        for what, more, runs in (
            ('the switch', {'music': {'backup_enabled': True}}, True),
            (
                'an Extra drive',
                {'storage': {**shipped['storage'], **OWN['storage']}, 'locations': {'music': 'd3'}},
                True,
            ),
            ('a folder, yes', {'placement': {'music': {'extra': [{**folder, 'backup': True}]}}}, True),
            ('a folder, no', {'placement': {'music': {'extra': [{**folder, 'backup': False}]}}}, False),
            ('none of them', {}, False),
        ):
            with self.subTest(what=what):
                config = {**switch_off, **more}
                self.assertIs(neko_common.music_backed_up(config), runs)
                self.assertEqual(dashboard.collector_settings(config, 1800)['music'], {'backup_enabled': runs})

    def test_the_copy_waits_for_that_drive(self):
        unit = music_backup.definitions(OWN, '/bin/x', '/etc/g.json')['nekoserver-music-backup.service']
        self.assertIn('RequiresMountsFor=/srv/nekoserver /mnt/nekoserver-media /mnt/nekoserver-drives/d3\n', unit)

    def test_the_backups_page_lists_it_once_either_way(self):
        keys = [row['key'] for row in backup_plan.table(OWN)]
        self.assertNotIn('not_copied_music', keys)
        beside = [row['key'] for row in backup_plan.table({**OWN, 'locations': {'music': 'media'}})]
        self.assertIn('not_copied_music', beside)


if __name__ == '__main__':
    unittest.main()
