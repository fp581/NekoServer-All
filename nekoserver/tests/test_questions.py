"""Every question has its own words for the setup window (a title, a hint, buttons that say what
they do) and the terminal asks the same question in the same words, with one line on how to
answer (questions.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import fcntl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import questions  # noqa: E402
import recovery_tools  # noqa: E402
import setup_progress  # noqa: E402


class Asked:
    """A person at the terminal: the prompts shown, the window's page at each, the answers."""

    def __init__(self, *answers):
        self.answers, self.prompts, self.pages = list(answers), [], []

    def __call__(self, prompt=''):
        self.prompts.append(prompt)
        self.pages.append(setup_progress.page_shown())
        answer = self.answers.pop(0)
        if answer is EOFError:
            raise EOFError
        return answer


class WordsTests(unittest.TestCase):
    def test_the_terminal_asks_in_the_same_words_with_how_to_answer(self):
        self.assertEqual(
            questions.terminal('tailscale_connected'),
            '\nIs this server connected to Tailscale?\n'
            'The Tailscale page in your browser says so once you have signed in and pressed Connect.\n'
            'Type yes or no, then press Enter. ',
        )
        # A choice lists what each number means, in the buttons' words.
        asked = questions.terminal('logins_who')
        self.assertIn('How would you like to set up your app accounts?', asked)
        self.assertIn('  1) Create strong passwords for me (recommended)\n  2) Choose my own logins\n', asked)
        self.assertTrue(asked.endswith('Type 1 or 2, then press Enter. Enter alone takes the first. '))
        # Something that can wait says what Enter alone does.
        self.assertIn('Press Enter alone', questions.terminal('alerts_token'))
        self.assertIn('It is not shown while you type.', questions.terminal('alerts_token'))

    def test_the_window_gets_a_title_a_hint_and_buttons_that_say_what_they_do(self):
        page = questions.window('alert_arrived', said='The alert server accepted the test message.')
        self.assertEqual(page['title'], 'Did the test message arrive on your phone?')
        self.assertEqual(
            page['choices'],
            [{'answer': 'yes', 'label': 'Yes, it arrived'}, {'answer': 'no', 'label': 'Not yet, show the steps again'}],
        )
        page = questions.window('alerts_token')
        self.assertEqual(
            (page['kind'], page['send'], page['skip'], page['skip_label']),
            ('secret', 'Save token', '', 'Continue without a token'),
        )
        page = questions.window('nas_folder', words='your films')
        self.assertEqual(
            (page['title'], page['skip_label']),
            ('Which shared folder is for your films?', 'Use a drive on this server instead'),
        )
        self.assertTrue(page['above'])

    def test_asked_in_both_places_and_the_answer_is_what_the_code_always_read(self):
        person = Asked('2')
        self.assertEqual(questions.ask('logins_who', person), '2')
        self.assertEqual(person.pages[0]['form'], 'ask')
        self.assertEqual(person.pages[0]['title'], 'How would you like to set up your app accounts?')
        self.assertEqual(person.prompts[0], questions.terminal('logins_who'))
        self.assertIsNone(setup_progress.page_shown())  # the page ends with the question
        # Yes or no: True, False, a wrong word asked again, Ctrl+D left.
        said = []
        person = Asked('maybe', 'yes')
        self.assertIs(questions.yes_no('drive_space', person, said.append), True)
        self.assertEqual(said, ['Please type yes or no.'])
        self.assertIs(questions.yes_no('drive_space', Asked('no'), said.append), False)
        self.assertIsNone(questions.yes_no('drive_space', Asked(EOFError), said.append))
        # A step that can be left says so to the window.
        person = Asked('yes')
        questions.yes_no('tailscale_connected', person, said.append, leave=True)
        self.assertTrue(person.pages[0]['leave'])

    def test_a_list_made_at_run_time_is_the_windows_buttons_and_the_terminals_numbers(self):
        rows = [('0', 'No assistant'), ('1', 'qwen3.5:4b')]
        person = Asked('1')
        questions.ask('assistant_model', person, choices=rows, default='no assistant')
        self.assertEqual(
            person.pages[0]['choices'],
            [{'answer': '0', 'label': 'No assistant'}, {'answer': '1', 'label': 'qwen3.5:4b'}],
        )
        self.assertIn('  0) No assistant\n  1) qwen3.5:4b\n', person.prompts[0])
        self.assertTrue(person.prompts[0].endswith('Enter alone chooses no assistant. '))

    def test_the_questions_own_lines_are_not_shown_again_as_what_came_before(self):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        with setup_progress._lock:
            setup_progress._recent.extend(
                [(None, 'A list of drives.'), (None, 'Is this server connected to Tailscale?')]
            )
        record = setup_progress.question(questions.terminal('tailscale_connected'))
        setup_progress.answered()
        self.assertEqual(record['context'], ['A list of drives.'])

    def test_a_lock_taken_with_asking_is_let_go_while_the_person_answers(self):
        def free(path):
            with open(path, 'a') as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    return False

        with (
            tempfile.TemporaryDirectory() as data,
            mock.patch.object(recovery_tools.neko_common, 'pending_maintenance', return_value=None),
        ):
            held = Path(data, 'installer/recovery.lock')
            held.parent.mkdir()
            seen = []
            with recovery_tools.lock({'data_mount': data}, patient=False, asking=True):
                questions.ask('login_retry', lambda prompt: seen.append(free(held)) or '', app='Jellyfin')
                seen.append(free(held))
                with setup_progress.page('confirm_step', {'answer': ''}):  # a site account's checkpoint
                    seen.append(free(held))
                seen.append(free(held))
        self.assertEqual(seen, [True, False, True, False])

    def test_a_lock_not_taken_back_after_a_question_ends_the_whole_run(self):
        # The lock is waited for as long as it takes, but a monthly update left unfinished
        # meanwhile still refuses it. Steps catch RuntimeError and go on to the next one:
        # without the lock they must not.
        unfinished = 'A monthly update started by NekoServer v1 did not finish'
        with (
            tempfile.TemporaryDirectory() as data,
            mock.patch.object(recovery_tools.neko_common, 'pending_maintenance', side_effect=[None, unfinished]),
        ):
            Path(data, 'installer').mkdir()
            with recovery_tools.lock({'data_mount': data}, patient=False, asking=True):
                with self.assertRaises(SystemExit) as stopped:
                    try:
                        with setup_progress.page('confirm_step', {'answer': ''}):
                            pass
                    except RuntimeError:
                        self.fail('caught like any step error')
        self.assertEqual(str(stopped.exception), unfinished)

    def test_a_page_leaves_input_as_it_was(self):
        """lab/real_sources.py answers the download sources step with its own input(): a
        page that loaded installer.py (own_prompts) put the real one back, read at EOF."""
        script = (
            'import builtins, setup_progress\n'
            "builtins.input = lambda prompt='': 'typed'\n"
            "with setup_progress.page('fields', {'baseUrl': ''}):\n"
            "    print(setup_progress.page_field('baseUrl', input, ''))\n"
        )
        run = subprocess.run(
            [sys.executable, '-c', script], cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL
        )
        self.assertEqual((run.stdout, run.stderr), ('typed\n', ''))

    def test_every_question_is_asked_somewhere(self):
        """A text nobody asks would be reviewed for nothing."""
        source = '\n'.join(
            path.read_text(encoding='utf-8')
            for path in [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py')]
            if path.name != 'questions.py'
        )
        unused = [key for key in questions.Q if f"'{key}'" not in source]
        self.assertEqual(unused, [])


if __name__ == '__main__':
    unittest.main()
