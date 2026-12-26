"""Every dashboard button a runtime text tells a person to press exists on the dashboard.

The runtime's alerts, reports and answers name buttons ("Press Refresh card list"). A button
renamed on the dashboard and not here sends the person looking for something that is not
there. This test reads the runtime's product code (as tests/test_no_logic_on_words_rust.py
does), takes each label after "press", and looks it up in the dashboard's own code."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

from test_no_logic_on_words_rust import SOURCES, code_of, product_files

DASHBOARD = Path(__file__).resolve().parents[1] / 'dashboard'
LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"', re.S)
# "Press Retry", "press Save setting": the label starts with a capital letter and goes on for
# as long as one of the known labels does.
PRESSED = re.compile(r'\b[Pp]ress ([A-Z][^.,:;()\\]*)')
# Setup's own window, not the dashboard's page.
ELSEWHERE = {'Ctrl'}


def dashboard_labels():
    """Every quoted text of the dashboard that starts like a label, longest first."""
    code = (DASHBOARD / 'app.js').read_text(encoding='utf-8')
    page = (DASHBOARD / 'index.html').read_text(encoding='utf-8').replace('&amp;', '&')
    found = set(re.findall(r"'([A-Z][^'\n]{1,60})'", code)) | set(re.findall(r'>\s*([A-Z][^<\n]{1,60}?)\s*<', page))
    # A label with a value in it ("Use as backup card {next}") is known by what is before it.
    return sorted({label.split('{')[0].strip() for label in found} - {''}, key=len, reverse=True)


def pressed():
    """(file, what a runtime text says after "press") for each time it does."""
    for path in product_files():
        for literal in LITERAL.findall(code_of(path)):
            text = re.sub(r'\\\n\s*', '', literal)
            for label in PRESSED.findall(text):
                yield str(path.relative_to(SOURCES)), label


class RuntimeNamesRealButtonsTests(unittest.TestCase):
    def test_each_button_a_runtime_text_names_is_on_the_dashboard(self):
        labels = dashboard_labels()
        named = [(file, said) for file, said in pressed() if said.split(' ')[0] not in ELSEWHERE]
        self.assertGreater(len(named), 20)
        unknown = [
            f'{file}: press {said}'
            for file, said in named
            if not any(said == label or said.startswith(label + ' ') for label in labels)
        ]
        self.assertEqual(unknown, [], 'No such button on the dashboard:\n' + '\n'.join(unknown))


if __name__ == '__main__':
    unittest.main()
