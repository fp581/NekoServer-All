"""One drive has one size: the same number of bytes reads the same in setup and the tools
(Python), on the dashboard (JavaScript) and in the runtime's messages (Rust). One table,
tests/fixtures/sizes.json, holds the byte counts and their words; runtime/src/nest/mod.rs
checks its own function against the same file."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import existing_media  # noqa: E402
import recovery_wizard  # noqa: E402
import source_import  # noqa: E402
import storage_jobs  # noqa: E402
import translatable  # noqa: E402
from modules import storage  # noqa: E402

SIZES = json.loads((ROOT / 'tests/fixtures/sizes.json').read_text(encoding='utf-8'))
NODE = shutil.which('node')


def page_function(name):
    """One function of dashboard/app.js, as its source."""
    page = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')
    return re.search(rf'^function {name}\(.*?^}}$', page, re.MULTILINE | re.DOTALL)[0]


def lsblk(*rows):
    return json.dumps({'blockdevices': list(rows)})


class OneSizeTests(unittest.TestCase):
    def test_python_says_the_size_on_the_box(self):
        for count, words in SIZES:
            with self.subTest(count=count):
                self.assertEqual(translatable.size_words(count), words)

    def test_an_unknown_size_is_no_bytes(self):
        self.assertEqual(translatable.size_words(None), '0 bytes')

    def test_every_tool_uses_the_one_function(self):
        for tool in (existing_media, recovery_wizard, source_import, storage_jobs):
            with self.subTest(tool=tool.__name__):
                self.assertIs(tool.size_words, translatable.size_words)

    @unittest.skipUnless(NODE, 'no Node here')
    def test_the_dashboard_says_the_same(self):
        script = (
            'const numeric = v => typeof v === "number" && Number.isFinite(v);\n'
            + page_function('bytes')
            + f'\nconsole.log(JSON.stringify({json.dumps([count for count, _ in SIZES])}.map(bytes)));'
        )
        shown = json.loads(
            subprocess.run([NODE, '-e', script], capture_output=True, text=True, timeout=30, check=True).stdout
        )
        shown = [words.replace('\u00a0', ' ') for words in shown]  # the page never splits a size over two lines
        # Below 1 KB the dashboard writes "B": the same words stand in its speeds ("12 B/s").
        said = [re.sub(r' bytes?$', ' B', words) for _, words in SIZES]
        self.assertEqual(shown, said)

    def test_the_runtime_checks_the_same_table(self):
        source = (ROOT / 'runtime/src/nest/mod.rs').read_text(encoding='utf-8')
        self.assertIn('tests/fixtures/sizes.json', source)


class DriveSizeTests(unittest.TestCase):
    """The drive questions of setup: lsblk's sizes, in the words of the drive's box."""

    def test_setup_reads_exact_sizes(self):
        # lsblk's own short form rounds in steps of 1024 ("14.6T"), which made a 16 TB drive 16.1 TB.
        inside = {'name': 'sda1', 'size': 16000899612672}
        answer = lsblk({'name': 'sda', 'size': 16000900661248, 'children': [inside]}, {'name': 'sr0', 'size': '0'})
        with mock.patch.object(storage, 'call', return_value=answer) as asked:
            disk, empty = storage.inventory_now()['blockdevices']
        self.assertIn('-b', asked.call_args.args[0])
        self.assertEqual(storage.drive_size_words(disk['size']), '16.0 TB')
        self.assertEqual(storage.drive_size_words(disk['children'][0]['size']), '16.0 TB')
        self.assertEqual(empty['size'], '0B')

    def test_a_short_size_is_said_as_on_the_box_too(self):
        for text, words in (('1.8T', '2.0 TB'), ('465.8G', '500 GB'), ('9.6M', '10.1 MB'), (None, 'size unknown')):
            with self.subTest(text=text):
                self.assertEqual(storage.drive_size_words(text), words)

    def test_the_drive_setup_asks_for_is_big_enough(self):
        for smallest in (20, 50):
            needed = storage.drive_needed(smallest)
            with self.subTest(smallest=smallest):
                self.assertTrue(storage.big_enough({'size': f'{needed * 10**9}B'}, smallest))
                self.assertFalse(storage.big_enough({'size': f'{(needed - 1) * 10**9}B'}, smallest))


if __name__ == '__main__':
    unittest.main()
