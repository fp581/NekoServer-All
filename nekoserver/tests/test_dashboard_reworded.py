"""dashboard/app.js with its own words changed, as a rewording or a translation would
change them (skipped without Node): what the page does must not depend on what it says.
Each test runs the page once as it is and once with the words that used to decide
something replaced by made-up ones, and expects the same behaviour both times."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent / 'dashboard_harness.mjs'
ROOT = HARNESS.parents[1]
NODE = shutil.which('node')


def page(*calls, reword=None):
    """Answers of the page's own functions, one per (name, argument) call, with the page's
    quoted texts named in `reword` ({text: other text}) changed first."""
    result = subprocess.run(
        [NODE, str(HARNESS), json.dumps(calls), json.dumps(reword or {})],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(result.stdout)


def both(*calls, reword):
    """The answers of the page as it is, then of the page reworded."""
    return page(*calls), page(*calls, reword=reword)


@unittest.skipUnless(NODE, 'node is not installed')
class AddAppsTryAgainTests(unittest.TestCase):
    """A Try again after a reload starts with the tick its add was started with (A2)."""

    @staticmethod
    def item(state):
        return {
            'id': 'media_movies',
            'title': 'Movies and shows',
            'state': state,
            'way': 'add',
            'choice': {'label': 'Also find and download new ones', 'default': True},
        }

    @staticmethod
    def reading(choice):
        return {'add_apps': {'job': {'item': 'media_movies', 'choice': choice, 'status': 'stopped'}}}

    def test_the_tick_does_not_depend_on_the_button_words(self):
        calls = (
            ('addRetry', {'item': self.item('unfinished'), 's': self.reading(False)}),
            ('addRetry', {'item': self.item('unfinished'), 's': self.reading(True)}),
            ('addRetry', {'item': self.item('addable'), 's': self.reading(False)}),
        )
        for answers in both(*calls, reword={'Try again': 'Have another go'}):
            unticked, ticked, fresh = answers
            self.assertFalse(unticked['ticked'], 'a tick taken off stays off')
            self.assertEqual(unticked['sent'][0][1]['option'], False)
            self.assertTrue(ticked['ticked'])
            # A first Add after a reload starts with the tick's own default.
            self.assertTrue(fresh['ticked'])
            self.assertEqual(fresh['sent'][0][1]['option'], True)

    def test_the_offer_says_whether_it_is_a_try_again(self):
        again, first = page(
            ('addCard', [self.item('unfinished'), {}, False]), ('addCard', [self.item('addable'), {}, False])
        )
        self.assertIs(again['action']['again'], True)
        self.assertIs(first['action']['again'], False)


if __name__ == '__main__':
    unittest.main()
