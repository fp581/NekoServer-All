"""What setup calls a drive when it asks for it: its short name, then what goes on it here,
put together from the two, never by cutting a longer sentence at its first parenthesis."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules import storage  # noqa: E402
from neko_common import drive_holds  # noqa: E402


class DriveLabelTests(unittest.TestCase):
    def test_the_short_name_is_kept_whole(self):
        config = {}
        self.assertEqual(
            storage.drive_label(config, 'media_hdd', 'the big drive (the slow one)'),
            'the big drive (the slow one) (' + drive_holds(config, 'media_hdd') + ')',
        )

    def test_each_role_is_named_as_before(self):
        config = {}
        labels = [storage.drive_label(config, key, short) for key, short in storage.DRIVES]
        self.assertEqual(
            labels,
            [
                'the apps drive (' + drive_holds(config, 'data_ssd') + ')',
                'the media and backups drive (' + drive_holds(config, 'media_hdd') + ')',
            ],
        )


if __name__ == '__main__':
    unittest.main()
