"""1.1.0: a step whose own work is done, and whose rest is for the person whenever they
like, does not make a working server read "Setup is incomplete".

Seen in a real run on a real server: every app installed, signed in and answering at home
and through Tailscale, and the finishing page said "NOT FINISHED YET. Setup is incomplete",
because the phone had been left for later and no USB drive was chosen for the offline
copy. Those two results now say `later`, and are listed with the optional extras."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import finish_states  # noqa: E402
import installer  # noqa: E402
import wizard  # noqa: E402
from modules import photo_backup  # noqa: E402

LATER = {'status': 'needs_setup', 'later': True, 'reason': 'left for when you want it'}
PLAN = ['system', 'media', 'gateway_tailnet']


class ForLaterTests(unittest.TestCase):
    def test_the_two_results_that_can_wait_say_so(self):
        self.assertIs(photo_backup.NO_DRIVE_YET['later'], True)
        source = (Path(wizard.__file__).parent / 'modules' / 'gateway_tailnet.py').read_text()
        self.assertIn("'later': True,", source)
        self.assertNotIn('Private routes configured', source)  # said in plain words now

    def test_the_recorded_state_keeps_it_and_only_when_it_is_said(self):
        self.assertEqual(installer.outcome(dict(LATER), 'success'), LATER)
        plain = installer.outcome({'status': 'needs_setup', 'reason': 'sign in first'}, 'success')
        self.assertNotIn('later', plain)
        self.assertNotIn(
            'later', installer.outcome({'status': 'needs_setup', 'later': 'yes', 'reason': 'x'}, 'success')
        )

    def states(self, last):
        return {'system': {'status': 'success'}, 'media': {'status': 'success'}, 'gateway_tailnet': last}

    def test_it_is_listed_with_what_can_wait_and_the_server_is_ready(self):
        left = wizard.step_groups({}, self.states(dict(LATER)), PLAN)
        self.assertEqual((left['waiting'], left['optional']), ([], ['gateway_tailnet']))
        self.assertTrue(wizard.only_optional_left({}, self.states(dict(LATER)), PLAN))  # the first checkup runs
        self.assertEqual(wizard.judge(left, True, None), {'outcome': 'ready', 'optional': 1})

    def test_a_step_that_really_waits_still_holds_the_outcome_back(self):
        waits = {'status': 'needs_setup', 'reason': 'This server is not signed in to Tailscale yet'}
        left = wizard.step_groups({}, self.states(waits), PLAN)
        self.assertEqual((left['waiting'], left['optional']), (['gateway_tailnet'], []))
        self.assertFalse(wizard.only_optional_left({}, self.states(waits), PLAN))
        self.assertEqual(wizard.judge(left, None, None)['outcome'], 'pending')

    def test_the_finishing_page_marks_it_optional(self):
        facts = {'plan': PLAN, 'steps': {'system': 'success', 'media': 'success', 'gateway_tailnet': 'needs_setup'}}
        attention, pending = finish_states.step_items({**facts, 'later': ['gateway_tailnet']})
        self.assertEqual((attention, [item.get('optional') for item in pending]), ([], [True]))
        attention, pending = finish_states.step_items({**facts, 'later': []})
        self.assertEqual([item.get('optional') for item in pending], [None])


class FirstPageTests(unittest.TestCase):
    def test_the_extras_are_folded_under_more_options(self):
        """The brief for 1.1.0's install: "Keep advanced options collapsed". The first page
        showed twelve cards; the apps are four."""
        page = (Path(wizard.__file__).parent / 'setup-gui' / 'setup.js').read_text()
        self.assertIn("el('details', { class: 'more-options', id: 'more-options' }, moreSummary, more)", page)
        self.assertIn("const target = extra.part && extra.part !== first ? more : box;", page)
        # Its heading counts what is switched on inside, so nothing chosen is hidden.
        self.assertIn("(on ? ' (' + on + ' switched on)' : ' (none switched on)')", page)
        # An open group of steps has its own class: "running" alone is the page's layout.
        self.assertIn("{ class: 'group group-' + kind }", page)


if __name__ == '__main__':
    unittest.main()
