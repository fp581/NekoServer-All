"""The dashboard's list() keeps rows (objects) only; a list of words given to it comes
back empty. On a beta.2 VM the Family Nest page showed its Folders box empty after a
save (a second Save then backed up nothing) and restore points with no folder to
restore. Folder names and paths are read with words()."""

import re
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
        # nestRestoreCard named its badge text "words" and then called words() for the
        # folders: the card failed to draw and the page stayed on "Asking the server..."
        # (beta.2 VM, after the fix above).
        hiding = re.compile(r'(?:const|let|var)\s*(?:\[[^\]]*\bwords\b[^\]]*\]|words\b)')
        for body in APP.split('\nfunction ')[1:]:
            name = body.split('(', 1)[0]
            with self.subTest(function=name):
                self.assertFalse(hiding.search(body) and 'words(' in body)


if __name__ == '__main__':
    unittest.main()
