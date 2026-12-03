"""The setup window's main button is the terminal's default: it highlighted "yes" on every
yes/no, also "It is lost: set them up again" (apps set up again with empty settings), a NAS
disk's password (most have none: Enter alone means no) and a Family Nest restore."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import questions  # noqa: E402


class MainButtonTests(unittest.TestCase):
    def test_the_safe_answer_is_the_main_button_where_the_default_is_no(self):
        for key in ('install_drive_lost', 'nas_login_needed', 'nest_restore'):
            example = questions.Q[key].get('example', {})
            self.assertEqual(questions.window(key, **example)['main'], 'no', key)

    def test_other_yes_no_questions_keep_yes_as_the_main_button(self):
        self.assertEqual(questions.window('keep_fewer', **questions.Q['keep_fewer'].get('example', {}))['main'], 'yes')


if __name__ == '__main__':
    unittest.main()
