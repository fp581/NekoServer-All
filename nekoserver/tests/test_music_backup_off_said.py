"""The music backup is off on a new server (config.json ships "backup_enabled": false) without a
question being asked, so the setup line says plainly that it is off, that the music is not
backed up, and how to switch it on; a server without Music says there is nothing to back up."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import music_backup  # noqa: E402


class Ctx:
    def __init__(self, config):
        self.config, self.apply, self.said = config, False, []

    def log(self, line):
        self.said.append(line)


class MusicBackupOffTests(unittest.TestCase):
    def said(self, music_on):
        ctx = Ctx({'music': {'backup_enabled': False}})
        with (
            mock.patch('neko_common.music_backed_up', return_value=False),
            mock.patch('neko_common.media_group', return_value=music_on),
        ):
            music_backup.run(ctx)
        return ctx.said

    def test_off_says_the_music_is_not_backed_up_and_how_to_switch_it_on(self):
        said = self.said(music_on=True)
        self.assertEqual(said, [music_backup.MUSIC_BACKUP_OFF])
        self.assertIn('Your music is not backed up', said[0])
        self.assertIn('"backup_enabled": true under "music" in my-config.json', said[0])
        self.assertIn('sudo bash install.sh', said[0])

    def test_without_music_there_is_nothing_to_back_up(self):
        self.assertEqual(self.said(music_on=False), [music_backup.NO_MUSIC])


if __name__ == '__main__':
    unittest.main()
