"""The dashboard's refresh gives keyboard focus back to the same control (withFocus). On
the Processes page two programs can share a name: focus on one's ⋯ button stays with that
process when a refresh reorders the rows, and goes nowhere once it has ended (bug 931)."""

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

# A few nodes, enough for processRow and withFocus: each knows its children, its data,
# its attributes, and whether it is in the page.
FAKE_PAGE = """
let page = [], focused = null;
const node = tag => ({tagName: tag.toUpperCase(), dataset: {}, attrs: {}, kids: [], isConnected: false,
  textContent: '', append(...k) { this.kids.push(...k); }, addEventListener() {},
  setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k] ?? null; },
  focus() { focused = this; }});
const el = (tag, cls, words) => Object.assign(node(tag), {textContent: words === undefined ? '' : String(words)});
const button = words => Object.assign(node('button'), {textContent: words});
const document = {get activeElement() { return focused; }, querySelectorAll: () => page};
const text = (v, fallback = '') => (typeof v === 'string' && v ? v : fallback);
const pct = v => v + '%', bytes = v => v + ' B', appName = () => '', desktopAction = () => null;
const PROCESS_STATES = {}, openMenu = () => {}, processMenu = () => [];
function draw(rows) {
  for (const n of page) n.isConnected = false;
  page = rows.map(r => processRow(r).kids[0].kids.find(k => k.tagName === 'BUTTON'));
  for (const n of page) n.isConnected = true;
}
"""


def focus_after(before, after):
    """The pid whose ⋯ button has the focus after a refresh from rows `before` (the first
    focused) to rows `after`, or None."""
    app = (ROOT / 'dashboard/app.js').read_text()
    pieces = [
        re.search(rf'^const {name} = .*$', app, re.MULTILINE).group(0)
        for name in ('FOCUSABLE', 'WORD_COLUMNS', 'DIRECTION', 'MARK', 'ISOLATES')
    ]
    for name in (
        *('asGiven', 'isMarked', 'plainValue', 'filled'),
        *('keyed', 'focusName', 'withFocus', 'menuButton', 'processKey', 'processRow'),
    ):
        pieces.append(re.search(rf'^function {name}\(.*?^\}}', app, re.MULTILINE | re.DOTALL).group(0))
    script = (
        FAKE_PAGE
        + '\n'.join(pieces)
        + f"""
const before = {json.dumps(before)}, after = {json.dumps(after)};
draw(before); page[0].focus();
withFocus(() => draw(after));
const at = focused && focused.isConnected ? page.indexOf(focused) : -1;
console.log(JSON.stringify(at < 0 ? null : after[at].pid));"""
    )
    return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(NODE, 'node is not installed')
class ProcessFocusTests(unittest.TestCase):
    def test_focus_stays_with_the_same_process_when_the_rows_change_order(self):
        first, second = {'pid': 312, 'start': 10, 'name': 'nginx'}, {'pid': 478, 'start': 20, 'name': 'nginx'}
        self.assertEqual(focus_after([first, second], [second, first]), 312)

    def test_focus_goes_nowhere_when_the_process_has_ended(self):
        first, second = {'pid': 312, 'start': 10, 'name': 'nginx'}, {'pid': 478, 'start': 20, 'name': 'nginx'}
        self.assertIsNone(focus_after([first, second], [second]))
        # A new process given the same number is not the one that ended.
        self.assertIsNone(focus_after([first], [{**first, 'start': 99}]))


if __name__ == '__main__':
    unittest.main()
