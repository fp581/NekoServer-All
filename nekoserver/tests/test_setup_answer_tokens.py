"""The answers the setup window sends ("yes", "no", "open", "check") are tokens of the
protocol between the window and setup, not words for people: they are fixed on both sides,
and setup takes them whatever words the terminal takes from a person."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup  # noqa: E402
import questions  # noqa: E402
import setup_progress  # noqa: E402

# The terminal's words in another language: the window's tokens must still be taken.
GERMAN = {'ja': setup_progress.ANSWER_YES, 'nein': setup_progress.ANSWER_NO}


def window_tokens():
    """The ANSWER constant of setup.js, as {key: token}."""
    script = (ROOT / 'setup-gui' / 'setup.js').read_text()
    body = re.search(r'const ANSWER = Object\.freeze\(\{([^}]*)\}\)', script)[1]
    return dict(re.findall(r"(\w+): '([^']*)'", body))


class TokenTests(unittest.TestCase):
    def test_the_tokens_are_fixed_bytes(self):
        tokens = (
            setup_progress.ANSWER_YES,
            setup_progress.ANSWER_NO,
            setup_progress.ANSWER_OPEN,
            setup_progress.ANSWER_CHECK,
        )
        self.assertEqual(tokens, ('yes', 'no', 'open', 'check'))

    def test_the_window_sends_the_same_tokens_setup_reads(self):
        tokens = {
            'yes': setup_progress.ANSWER_YES,
            'no': setup_progress.ANSWER_NO,
            'open': setup_progress.ANSWER_OPEN,
            'check': setup_progress.ANSWER_CHECK,
        }
        self.assertEqual(window_tokens(), tokens)
        # The page's Yes and No buttons name a token of the script by its key.
        page = (ROOT / 'setup-gui' / 'index.html').read_text()
        self.assertEqual(re.findall(r'data-answer="([^"]*)"', page), ['yes', 'no'])
        self.assertEqual(guided_setup.OPEN_AGAIN, setup_progress.ANSWER_OPEN)
        self.assertEqual(guided_setup.CHECK_AGAIN, setup_progress.ANSWER_CHECK)

    def test_a_yes_no_question_takes_the_windows_token_whatever_a_person_types(self):
        with mock.patch.object(guided_setup, 'TYPED', GERMAN):
            for sent, expected in (('yes', True), ('no', False), ('open', 'open'), ('ja', True), ('nein', False)):
                answer = guided_setup.yes_no(
                    'Done?', lambda _text, sent=sent: sent, lambda _line: None, others=('open',)
                )
                self.assertEqual(answer, expected, sent)

    def test_the_retry_page_takes_the_windows_token_whatever_a_person_types(self):
        with mock.patch.object(guided_setup, 'TYPED', GERMAN):
            self.assertEqual(guided_setup.retry_answer('yes', True, {'yes'}, 'no'), 'yes')
            self.assertEqual(guided_setup.retry_answer('no', True, {'yes'}, ''), '')
            self.assertEqual(guided_setup.retry_answer('ja', True, {'yes'}, 'no'), 'yes')

    def test_a_choice_whose_first_is_taken_by_enter_says_so_whatever_its_words(self):
        reworded = {**questions.Q['nas_kind'], 'how': 'Tippe 1 oder 2, dann Eingabe.'}
        with mock.patch.dict(questions.Q, {'nas_kind': reworded}):
            self.assertTrue(questions.window('nas_kind')['first'])
        self.assertTrue(questions.window('logins_who')['first'])
        self.assertFalse(questions.window('assistant_model')['first'])

    def test_a_yes_no_question_in_its_own_words_sends_the_tokens(self):
        page = questions.window('phone_ready')
        self.assertEqual(
            [choice['answer'] for choice in page['choices']], [setup_progress.ANSWER_YES, setup_progress.ANSWER_NO]
        )
        self.assertEqual(page['main'], setup_progress.ANSWER_YES)
        self.assertEqual(questions.window('nest_restore')['main'], setup_progress.ANSWER_NO)


if __name__ == '__main__':
    unittest.main()
