"""The short guides at the end of setup, and the Family Nest guide beside its switch: the
setup window and the terminal show the same ones, each only while it is true."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import explanations  # noqa: E402
import finish_guides  # noqa: E402
import finish_page  # noqa: E402
import wizard  # noqa: E402
from modules import family_nest  # noqa: E402
from test_doc_links import anchors  # noqa: E402
import test_setup_flow  # noqa: E402
from test_finish_window import SUMMARY  # noqa: E402

NEST = explanations.EXTRA_BY_ID['family_nest']


class GuideCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.config = {'data_mount': str(self.data), 'dashboard': {'port': 8787}, 'family_nest': {'enabled': True}}

    def write(self, name, value):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def in_window(self, summary=SUMMARY, **more):
        """The guides of the window's finishing page, by title."""
        return {guide['title']: guide for guide in finish_page.page(self.config, summary, **more)['guides']}

    def in_terminal(self, **states):
        said = []
        states = {'dashboard': 'success', 'family_nest': 'success', **states}
        records = {step: {'status': status} for step, status in states.items()}
        wizard.finishing_screen(self.config, records, None, said.append, ran=list(records))
        return '\n'.join(said)

    def assert_link_is_there(self, url):
        page, _, anchor = url.removeprefix(explanations.GUIDES).partition('#')
        self.assertIn(anchor, anchors((ROOT / page).read_text()))


class NestSwitchTests(GuideCase):
    def first_page(self, more):
        said = []
        wizard.show_first_page(self.config, said.append, more)
        return '\n'.join(said)

    def test_the_terminal_says_where_the_guide_is_under_its_switch(self):
        self.assertIn(NEST['explanation'] + '\n        ' + NEST['short_guide_said'], self.first_page(more=True))
        self.assertNotIn(NEST['short_guide_said'], self.first_page(more=False))  # its switch is folded away

    def test_the_window_links_it_on_its_card_only(self):
        link = explanations.short_guide_link(NEST)
        self.assert_link_is_there(link['url'])
        self.assertIsNone(explanations.short_guide_link(explanations.EXTRA_BY_ID['tv']))
        window = test_setup_flow.SetupWindowTests()
        extras = [
            {'id': 'family_nest', 'title': 'Nest', 'explanation': 'x', 'installs': [], 'on': True, 'short_guide': link},
            {'id': 'tv', 'title': 'TV', 'explanation': 'x', 'installs': [], 'on': True, 'short_guide': None},
        ]
        seen = window.page([{**window.choose(), 'extras': extras}])
        self.assertEqual([len(lines) for _, lines in seen['smallPrint']], [1, 0])


class NestNextStepsTests(GuideCase):
    def test_both_screens_show_the_steps_and_the_link(self):
        guide = self.in_window()[finish_guides.NEST_TITLE]
        self.assertEqual(guide['steps'], list(finish_guides.NEST_STEPS))
        self.assertLessEqual(len(guide['steps']), 5)
        said = self.in_terminal()
        for number, step in enumerate(finish_guides.NEST_STEPS, 1):
            self.assertIn(f'  {number}. {step}', said)
        self.assertIn('Read the short guide: ' + guide['link']['url'], said)

    def test_the_steps_name_the_buttons_of_the_page(self):
        page = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("signIn: 'Sign the nest in to Tailscale'", page)
        self.assertIn('Sign the nest in to Tailscale', ' '.join(finish_guides.NEST_STEPS))

    def test_nothing_is_said_with_family_nest_off_or_not_installed(self):
        unfinished = {'id': 'step:family_nest', 'state': 'failed', 'reason': 'step_did_not_finish'}
        self.assertNotIn(finish_guides.NEST_TITLE, self.in_window({**SUMMARY, 'attention': [unfinished]}))
        self.assertNotIn(finish_guides.NEST_TITLE, self.in_terminal(family_nest='failed'))
        self.config['family_nest']['enabled'] = False
        self.assertNotIn(finish_guides.NEST_TITLE, self.in_window())
        self.assertNotIn(finish_guides.NEST_TITLE, self.in_terminal())

    def test_a_nest_in_use_is_not_set_up_again(self):
        folder = family_nest.nest_folder(self.config).relative_to(self.data)
        for name, value in (
            ('private/client.json', {}),
            ('host/slots.json', {'slots': [{'id': 'amy'}]}),
        ):
            with self.subTest(name):
                self.write(folder / name, value)
                self.assertNotIn(finish_guides.NEST_TITLE, self.in_window())
                (self.data / folder / name).unlink()
        self.assertIn(finish_guides.NEST_TITLE, self.in_window())

    def test_only_an_administrator_can_look_whether_it_is_in_use(self):
        with mock.patch.object(family_nest, 'paired', side_effect=PermissionError):
            self.assertIsNone(finish_guides.family_nest(self.config))


if __name__ == '__main__':
    unittest.main()
