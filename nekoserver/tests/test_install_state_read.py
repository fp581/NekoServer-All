"""install_state.read_object reads only a .json file, by its real path: a settings file
named on the command line (--config) can never make it read another kind of file, or
read through a link (path traversal)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import install_state  # noqa: E402


class ReadObjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_a_json_file_is_read(self):
        path = self.folder / 'my-config.json'
        path.write_text(json.dumps({'data_mount': '/srv/nekoserver'}))
        self.assertEqual(install_state.read_object(path), {'data_mount': '/srv/nekoserver'})

    def test_another_kind_of_file_a_link_or_nothing_is_never_read(self):
        other = self.folder / 'shadow'
        other.write_text(json.dumps({'secret': 1}))
        self.assertEqual(install_state.read_object(other), {})
        link = self.folder / 'link.json'
        os.symlink(other, link)
        self.assertEqual(install_state.read_object(link), {})
        self.assertEqual(install_state.read_object(self.folder / 'missing.json'), {})
        (self.folder / 'list.json').write_text('[1, 2]')
        self.assertEqual(install_state.read_object(self.folder / 'list.json'), {})


class PlannedStepsTests(unittest.TestCase):
    def test_a_step_a_newer_release_added_and_never_run_is_not_a_step_left(self):
        # A 1.2.9 server updated by hand: family_nest is new in the template and has no
        # record. It belongs to the update, so the server counts as installed, not cut off.
        with tempfile.TemporaryDirectory() as folder:
            template = {'profiles': {'full': ['system', 'media', 'family_nest']}}
            (Path(folder) / install_state.SETTINGS_TEMPLATE).write_text(json.dumps(template))
            config = {
                'profiles': {'full': ['system', 'media']},
                'profile_steps_known': {'full': ['system', 'media']},
            }
            states = {'system': 'success', 'media': 'success'}
            self.assertEqual(install_state.planned_steps(config, states, folder), ['system', 'media'])
            # Once it has run (and stopped), it is one of the steps.
            states['family_nest'] = 'failed'
            self.assertEqual(install_state.planned_steps(config, states, folder), ['system', 'media', 'family_nest'])


if __name__ == '__main__':
    unittest.main()
