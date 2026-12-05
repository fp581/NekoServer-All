"""Switches saved in the settings but not shown in the template (config.json), such as
"family_nest", are known settings: setup never warns they are "not a setting NekoServer
knows". A mistyped one is still caught."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config_checks  # noqa: E402

TEMPLATE = json.loads((ROOT / 'config.json').read_text())


class FamilyNestSettingTests(unittest.TestCase):
    def test_the_saved_family_nest_switch_is_a_known_setting(self):
        config = {'family_nest': {'wanted': True, 'host': True, 'client': True}}
        self.assertEqual(config_checks.unknown_settings(config, TEMPLATE, 'the settings file'), [])

    def test_a_mistyped_one_is_still_caught_and_named(self):
        said = config_checks.unknown_settings({'famly_nest': {}}, TEMPLATE, 'the settings file')
        self.assertEqual(len(said), 1)
        self.assertIn('Did you mean "family_nest"?', said[0])


if __name__ == '__main__':
    unittest.main()
