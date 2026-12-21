"""An alert's Open button brings its card into view: the card is scrolled to once its page
is shown and drawn, never while it is still on a hidden page visited before (where the
scroll does nothing and the page then opens at its top), and only once (bug 933)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NODE = shutil.which('node')

# One card on the Family Nest page: hidden (no box on the screen) until the page is shown.
FAKE_PAGE = """
const scrolled = [], location = {hash: ''};
const card = {shown: false, getClientRects() { return this.shown ? [{}] : []; },
  scrollIntoView() { scrolled.push(this.shown ? 'seen' : 'hidden'); }};
const $ = id => (id === 'nest-kit-' ? card : null);
"""


def scrolls(steps):
    """Run the dashboard's showPlace, scrollToTarget and keepTargetOf through `steps` and
    return each scroll, 'seen' or 'hidden' (where the card was when it was scrolled to)."""
    app = (ROOT / 'dashboard/app.js').read_text()
    pieces = [re.search(r'^let scrollTarget = .*$', app, re.MULTILINE).group(0)]
    for name in ('showPlace', 'scrollToTarget', 'keepTargetOf'):
        pieces.append(re.search(rf'^function {name}\(.*?^\}}', app, re.MULTILINE | re.DOTALL).group(0))
    script = FAKE_PAGE + '\n'.join(pieces) + '\n' + ';\n'.join(steps) + ';\nconsole.log(JSON.stringify(scrolled));'
    return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(NODE, 'node is not installed')
class ScrollTargetTests(unittest.TestCase):
    def test_the_card_is_scrolled_to_once_its_page_is_shown(self):
        steps = [
            "showPlace(['nest', 'nest-kit-'])",  # the card is still on the hidden page
            'card.shown = true',  # the page is shown (route) and drawn (render)
            'scrollToTarget()',
            'scrollToTarget()',  # the next drawing: not again
        ]
        self.assertEqual(scrolls(steps), ['seen'])

    def test_a_card_already_shown_is_scrolled_to_at_once(self):
        self.assertEqual(scrolls(['card.shown = true', "showPlace(['nest', 'nest-kit-'])"]), ['seen'])

    def test_another_page_chosen_first_drops_the_target(self):
        steps = ["showPlace(['nest', 'nest-kit-'])", "keepTargetOf('apps')", 'card.shown = true', 'scrollToTarget()']
        self.assertEqual(scrolls(steps), [])


if __name__ == '__main__':
    unittest.main()
