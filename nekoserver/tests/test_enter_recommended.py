"""Enter alone takes the recommended answer, everywhere a choice has one: the one marked
as recommended, whatever its words."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import recovery_wizard  # noqa: E402


class EnterTakesTheRecommendedTests(unittest.TestCase):
    def test_the_recovery_choice_with_a_recommended_option(self):
        asked, said = [], []
        options = [('latest', recovery_wizard.recommended('Only the newest version')), ('all', 'Every version')]

        def prompt(question):
            asked.append(question)
            return ''

        self.assertEqual(recovery_wizard.choose('Which versions?', options, prompt, said.append), 'latest')
        self.assertEqual(asked, ['Choose a number (Enter for 1): '])
        self.assertIn('  1. Only the newest version (recommended)', said)

    def test_the_recommended_one_is_known_by_its_mark_not_its_words(self):
        with mock.patch.object(recovery_wizard, 'RECOMMENDED', ' (empfohlen)'):
            options = [('a', 'Every version'), ('b', recovery_wizard.recommended('Only the newest'))]
        options.append(('c', 'Something (recommended) by its own words'))
        said = []
        self.assertEqual(recovery_wizard.choose('Which?', options, lambda _q: '', said.append), 'b')
        self.assertIn('  2. Only the newest (empfohlen)', said)

    def test_a_choice_with_none_recommended_still_wants_a_number(self):
        typed = iter(['', '2'])
        said = []
        options = [('a', 'One'), ('b', 'Two')]
        self.assertEqual(recovery_wizard.choose('Which?', options, lambda q: next(typed), said.append), 'b')
        self.assertIn('Please type one of the numbers shown.', said)


if __name__ == '__main__':
    unittest.main()
