"""The words on the Apps page when no card is shown: with Favourites on, "No favourites
yet" only when none of the apps is a favourite; a search that matches none of them says
that instead (bug 932)."""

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


def message(favourites, search, apps=('jellyfin', 'immich')):
    """The dashboard's own noAppsMessage with Favourites on, these favourites and this search."""
    app = (ROOT / 'dashboard/app.js').read_text()
    pieces = [
        re.search(rf'^const {name} = .*$', app, re.MULTILINE).group(0)
        for name in ('list', 'DIRECTION', 'MARK', 'ISOLATES')
    ]
    for name in ('asGiven', 'isMarked', 'plainValue', 'filled', 'firstOf', 'serverApps', 'extraApps', 'noAppsMessage'):
        pieces.append(re.search(rf'^function {name}\(.*?^\}}', app, re.MULTILINE | re.DOTALL).group(0))
    script = (
        f"""
const LOCAL = true, CATALOG = {{jellyfin: {{}}, immich: {{}}, youtube: {{}}}};
const state = {{appFilter: 'favorites'}}, favorites = new Set({json.dumps(favourites)});
const $ = () => ({{value: {json.dumps(search)}}});
"""
        + '\n'.join(pieces)
        + f"\nconsole.log(JSON.stringify(noAppsMessage({{applications: {json.dumps([{'id': a} for a in apps])}}})));"
    )
    return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(NODE, 'node is not installed')
class NoAppsMessageTests(unittest.TestCase):
    def test_a_search_that_matches_no_favourite_says_so(self):
        self.assertEqual(message(['jellyfin'], 'photo'), 'No favourites match “photo”.')

    def test_no_favourites_at_all_says_how_to_add_one(self):
        added = 'No favourites yet. Select ☆ next to an app to add it.'
        self.assertEqual(message([], ''), added)
        self.assertEqual(message([], 'photo'), added)
        # A favourite of an app no longer on this server is no favourite here.
        self.assertEqual(message(['sonarr'], 'photo'), added)


if __name__ == '__main__':
    unittest.main()
