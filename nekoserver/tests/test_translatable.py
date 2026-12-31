"""The helpers that keep every sentence translatable as one whole: translatable.py for the
terminal and the pages setup makes, and the "words for people" block that dashboard/app.js
and setup-gui/setup.js each carry (run in Node, skipped without it). Both say the same
English, choose plural forms and say lists the same way, and mark technical values and
given names, which are set apart only in a page that reads right to left."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import translatable  # noqa: E402
from translatable import as_given, counted, filled, listed, number, technical  # noqa: E402

HARNESS = Path(__file__).resolve().parent / 'translatable_harness.mjs'
NODE = shutil.which('node')
PAGES = ('dashboard/app.js', 'setup-gui/setup.js')
START = '/* ---------- words for people ----------'
END = '/* ---------- end of words for people ---------- */'
BACKUPS = {'one': '{count} backup failed', 'other': '{count} backups failed'}
LRI, FSI, PDI = '\u2066', '\u2068', '\u2069'


def block(page):
    """The "words for people" block of a page script, as it reads at the left margin."""
    source = (ROOT / page).read_text(encoding='utf-8')
    first_line = source.rindex('\n', 0, source.index(START)) + 1
    return textwrap.dedent(source[first_line : source.index(END)])


def run(page, calls, direction=None):
    command = [NODE, str(HARNESS), page, json.dumps(calls)] + ([direction] if direction else [])
    return json.loads(subprocess.run(command, capture_output=True, text=True, timeout=60, check=True).stdout)


def hebrew_shape(n):
    """The shape of Hebrew's plural rule (CLDR 44: one, two, other), as a translation would
    add it: no Hebrew words are needed to show that the helpers take it."""
    return {1: 'one', 2: 'two'}.get(n, 'other')


class PythonHelperTests(unittest.TestCase):
    def test_filled_puts_named_values_in_and_leaves_unknown_marks(self):
        self.assertEqual(filled('Back up {folder} to {drive}', folder='Photos', drive='USB'), 'Back up Photos to USB')
        self.assertEqual(filled('Keep {kept}, {unknown}', kept=3), 'Keep 3, {unknown}')
        # Braces that are not a mark are text, not a format: nothing is raised.
        self.assertEqual(filled('{"a": 1} {x}', x='y'), '{"a": 1} y')

    def test_counted_chooses_a_whole_sentence_per_form(self):
        self.assertEqual(counted(1, BACKUPS), '1 backup failed')
        self.assertEqual(
            [counted(n, BACKUPS) for n in (0, 2, 1000)], ['0 backups failed', '2 backups failed', '1000 backups failed']
        )
        # The number shown another way, and the sentence's other values.
        self.assertEqual(
            counted(12345, {'one': '{count} file', 'other': '{count} files'}, count=number(12345)), '12,345 files'
        )
        self.assertEqual(
            counted(2, {'one': '{count} on {drive}', 'other': '{count} on {drive}'}, drive='USB'), '2 on USB'
        )

    def test_a_language_with_more_forms_fits_and_other_stands_in(self):
        forms = {'one': 'one:{count}', 'two': 'two:{count}', 'other': 'other:{count}'}
        with (
            mock.patch.dict(translatable.PLURAL_RULES, {'he': hebrew_shape}),
            mock.patch.dict(translatable.DIRECTIONS, {'he': 'rtl'}),
            mock.patch.object(translatable, 'LANGUAGE', 'he'),
        ):
            self.assertEqual([counted(n, forms) for n in (1, 2, 3, 20)], ['one:1', 'two:2', 'other:3', 'other:20'])
            # English's two forms only: the language's "two" falls back on "other".
            self.assertEqual(counted(2, BACKUPS), '2 backups failed')

    def test_listed_says_a_list_as_english_does(self):
        self.assertEqual(
            [listed(items) for items in ([], ['A'], ['A', 'B'], ['A', 'B', 'C'])], ['', 'A', 'A and B', 'A, B and C']
        )
        self.assertEqual(listed(['A', 'B', 'C'], 'or'), 'A, B or C')
        self.assertEqual(listed(['A', 'B', 'C'], 'plain'), 'A, B, C')
        self.assertEqual(listed(iter(['A', 'B'])), 'A and B')  # any iterable

    def test_marked_values_are_unchanged_left_to_right(self):
        command = technical('sudo bash install.sh')
        self.assertEqual(command, 'sudo bash install.sh')
        self.assertEqual(filled('Run {command}.', command=command), 'Run sudo bash install.sh.')
        self.assertEqual(listed([as_given('Photos'), technical('/mnt/a')]), 'Photos and /mnt/a')

    def test_marked_values_are_isolated_in_a_sentence_that_reads_right_to_left(self):
        with mock.patch.dict(translatable.DIRECTIONS, {'en': 'rtl'}):
            said = filled('{command} {drive} {plain}', command=technical('ls -l'), drive=as_given('Fotos'), plain='x')
            self.assertEqual(said, f'{LRI}ls -l{PDI} {FSI}Fotos{PDI} x')
            self.assertEqual(listed([technical('a'), 'b'], 'plain'), f'{LRI}a{PDI}, b')


@unittest.skipUnless(NODE, 'no Node here')
class PageHelperTests(unittest.TestCase):
    def test_the_two_pages_carry_the_same_block(self):
        # The pages share no file: each carries a copy, and the copies must not drift apart.
        self.assertEqual(block(PAGES[0]), block(PAGES[1]))

    def test_each_page_names_its_language_and_direction_in_its_html_too(self):
        # index.html starts with what showLanguage sets, so nothing changes when the script runs.
        for page in PAGES:
            with self.subTest(page=page):
                locale, direction, root = run(page, [['LOCALE'], ['DIRECTION'], ['showLanguage']])
                self.assertEqual((locale, direction), ('en-GB', 'ltr'))
                self.assertEqual(root, {'lang': 'en-GB', 'dir': 'ltr'})
                html = (ROOT / page).parent.joinpath('index.html').read_text(encoding='utf-8')
                self.assertIn(f'<html lang="{locale}" dir="{direction}" ', html)
                self.assertIn('showLanguage(document.documentElement)', (ROOT / page).read_text(encoding='utf-8'))

    def test_the_page_helpers_say_what_the_python_ones_say(self):
        calls = [
            ['filled', 'Back up {folder} to {drive}', {'folder': 'Photos', 'drive': 'USB'}],
            ['filled', 'Keep {kept}, {unknown}', {'kept': 3}],
            ['counted', 1, BACKUPS],
            ['counted', 0, BACKUPS],
            ['counted', 2, BACKUPS],
            ['counted', 12345, {'one': '{count} file', 'other': '{count} files'}, {'count': '12,345'}],
            ['listed', []],
            ['listed', ['A']],
            ['listed', ['A', 'B']],
            ['listed', ['A', 'B', 'C']],
            ['listed', ['A', 'B', 'C'], 'or'],
            ['listed', ['A', 'B', 'C'], 'plain'],
            ['listed', [1, 2]],
            ['filled', 'Run {command}.', {'command': {'technical': 'sudo bash install.sh'}}],
        ]
        python = [
            'Back up Photos to USB',
            'Keep 3, {unknown}',
            counted(1, BACKUPS),
            counted(0, BACKUPS),
            counted(2, BACKUPS),
            counted(12345, {'one': '{count} file', 'other': '{count} files'}, count=number(12345)),
            listed([]),
            listed(['A']),
            listed(['A', 'B']),
            listed(['A', 'B', 'C']),
            listed(['A', 'B', 'C'], 'or'),
            listed(['A', 'B', 'C'], 'plain'),
            listed([1, 2]),
            filled('Run {command}.', command=technical('sudo bash install.sh')),
        ]
        for page in PAGES:
            with self.subTest(page=page):
                self.assertEqual(run(page, calls), python)

    def test_a_right_to_left_page_isolates_marked_values_only(self):
        calls = [
            [
                'filled',
                '{command} {drive} {plain}',
                {'command': {'technical': 'ls -l'}, 'drive': {'given': 'Fotos'}, 'plain': 'x'},
            ],
            ['listed', [{'technical': 'a'}, 'b'], 'plain'],
            ['showLanguage'],
        ]
        said, said_list, root = run(PAGES[0], calls, 'rtl')
        self.assertEqual(said, f'{LRI}ls -l{PDI} {FSI}Fotos{PDI} x')
        self.assertEqual(said_list, f'{LRI}a{PDI}, b')
        self.assertEqual(root['dir'], 'rtl')

    def test_no_page_keeps_the_two_form_plural_helper(self):
        # plural(n, one, many = one + 's') made the plural in code; counted() takes whole sentences.
        for page in PAGES:
            with self.subTest(page=page):
                self.assertIsNone(
                    re.search(r'\bfunction plural\(|[^.\w]plural\(', (ROOT / page).read_text(encoding='utf-8'))
                )


if __name__ == '__main__':
    unittest.main()
