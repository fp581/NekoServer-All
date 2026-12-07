"""The dashboard's list() keeps rows (objects) only; a list of words given to it comes
back empty, so the Family Nest page would show its Folders box empty after a save (and a
second Save would back up nothing) and restore points with no folder to restore. Folder
names and paths are read with words()."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP = (Path(__file__).resolve().parents[1] / 'dashboard' / 'app.js').read_text()


class WordListsTests(unittest.TestCase):
    def test_folder_and_path_lists_are_never_read_as_rows(self):
        # A restore point's paths and the backup settings' folders. (The Media and Drives
        # pages' "folders" are rows, each a folder with its details, and use list() rightly.)
        wrong = re.findall(r'list\((?:p|point\?|chosen\(\)|settings)\.(?:paths|folders)\)', APP)
        # The skipped files and the folders gone, on the backup card (lists of words too).
        wrong += re.findall(r'list\((?:unreadable\.items|status\.missing_folders)\)', APP)
        self.assertEqual(wrong, [])

    def test_no_function_hides_words_and_then_calls_it(self):
        # nestRestoreCard must not name a variable "words" and then call words() for the
        # folders: the card would fail to draw and the page stay on "Asking the server...".
        hiding = re.compile(r'(?:const|let|var)\s*(?:\[[^\]]*\bwords\b[^\]]*\]|words\b)')
        for body in APP.split('\nfunction ')[1:]:
            name = body.split('(', 1)[0]
            with self.subTest(function=name):
                self.assertFalse(hiding.search(body) and 'words(' in body)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class LibraryMarkTests(unittest.TestCase):
    def test_share_all_shown_fits_the_web_servers_limits(self):
        """Share all shown with the 200 titles a picker shows: each request stays well under
        the web server's 4096-byte body limit and its 15-second wait (three Jellyfin calls a
        title), every title is sent once, and the picker looks again after the last."""
        func = re.search(r'^async function libraryMark\(.*?^\}', APP, re.MULTILINE | re.DOTALL).group(0)
        script = (
            func
            + """
const sent = [];
const libraryAsk = async (op, body, after) => { sent.push([JSON.stringify(body).length, body.items, Boolean(after)]); return true; };
const ids = Array.from({length: 200}, (_, n) => n.toString(16).padStart(32, '0'));
libraryMark('m1', ids, true, () => {}).then(() => console.log(JSON.stringify(sent)));"""
        )
        out = subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout
        sent = json.loads(out)
        self.assertTrue(all(size < 2048 and len(items) <= 20 for size, items, _ in sent))
        self.assertEqual(len([i for _, items, _ in sent for i in items]), 200)
        self.assertEqual([after for *_, after in sent], [False] * (len(sent) - 1) + [True])


if __name__ == '__main__':
    unittest.main()
