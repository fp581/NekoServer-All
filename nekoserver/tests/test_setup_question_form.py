"""The setup window draws a question from what setup says about it (its kind, its words for
the window, its choices, what an empty answer takes, the kind of each line before it), not
from the terminal's English. The terminal's own words stay as they are. A setup that says
nothing of the form (2.0.0-rc.14 or earlier, or a program that does not say it) is read
from its words, as the window of that release read them."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import io
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup  # noqa: E402
import setup_gui  # noqa: E402
import setup_progress  # noqa: E402
import wizard  # noqa: E402


@contextlib.contextmanager
def recording():
    """setup_progress records, and what the terminal is told is kept as the window's tee keeps it."""
    setup_progress.enable()
    before = sys.stdout
    sys.stdout = setup_progress._Tee(io.StringIO())
    try:
        yield sys.stdout._inner
    finally:
        sys.stdout = before
        setup_progress.disable()


def asked_with(answer):
    """A prompt that records the question as the window is told it, and answers `answer`."""
    seen = []

    def prompt(text):
        sys.stdout.write(text)
        seen.append(setup_progress.question(text))
        setup_progress.answered()
        return answer

    return prompt, seen


class FormTests(unittest.TestCase):
    """The side that asks says the question's form."""

    def test_a_question_says_its_form_and_the_terminal_is_asked_as_before(self):
        choices = [('1', 'Keep it'), ('2', 'Start again')]
        with recording() as terminal:
            with setup_progress.asked_as('choice', 'Which one?', choices, default='1'):
                prompt, seen = asked_with('2')
                prompt('Welche? (Eingabe allein: 1): ')
        self.assertEqual(terminal.getvalue(), 'Welche? (Eingabe allein: 1): ')
        self.assertEqual(
            seen[0]['window'],
            {
                'kind': 'choice',
                'text': 'Which one?',
                'choices': [{'answer': '1', 'label': 'Keep it'}, {'answer': '2', 'label': 'Start again'}],
                'default': '1',
            },
        )
        self.assertEqual(seen[0]['form'], 'choice')

    def test_a_question_that_says_nothing_of_its_form_has_none(self):
        with recording():
            prompt, seen = asked_with('')
            prompt('Listener username: ')
        self.assertIsNone(seen[0]['window'])

    def test_a_yes_no_question_is_one_whatever_the_terminal_says_to_type(self):
        with recording() as terminal:
            prompt, seen = asked_with('yes')
            guided_setup.yes_no('Go on?', prompt, lambda _line: None, how=' [ja/nein]: ')
        self.assertEqual(terminal.getvalue(), 'Go on? [ja/nein]: ')
        self.assertEqual(seen[0]['window'], {'kind': 'yesno', 'text': 'Go on?', 'choices': [], 'default': None})
        self.assertEqual(seen[0]['form'], 'yesno')

    def test_the_found_installations_menu_says_its_choices_and_default(self):
        found = {'choices': ['continue', 'change']}
        with (
            recording(),
            mock.patch.object(wizard, 'found_said', return_value=[]),
            mock.patch.object(wizard, 'choice_said', side_effect=lambda _f, c: (c.title(), 'under ' + c)),
        ):
            prompt, seen = asked_with('')
            wizard.existing_installation(found, prompt, lambda _line: None)
        form = seen[0]['window']
        self.assertEqual(form['kind'], 'choice')
        self.assertEqual(form['choices'], [{'answer': '1', 'label': 'Continue'}, {'answer': '2', 'label': 'Change'}])
        self.assertEqual(form['default'], '1, Continue')
        self.assertEqual(form['text'], 'Type its number, or no to stop')


class LineKindTests(unittest.TestCase):
    """Each line the terminal printed before a question carries its kind."""

    def test_the_lines_before_a_question_carry_their_kinds(self):
        with recording():
            print('Older words.')
            setup_progress.say_as(setup_progress.HEADING, print, '\n*** Etwas ***')
            print('About it.')
            setup_progress.say_as(setup_progress.TERMINAL, print, 'Strg+D lässt es.')
            prompt, seen = asked_with('')
            prompt('Was? ')
        # A heading starts the question's context, whatever its words look like.
        self.assertEqual(seen[0]['context'], ['*** Etwas ***', 'About it.', 'Strg+D lässt es.'])
        self.assertEqual(
            seen[0]['lines'],
            [
                {'kind': 'heading', 'text': '*** Etwas ***'},
                {'kind': None, 'text': 'About it.'},
                {'kind': 'terminal', 'text': 'Strg+D lässt es.'},
            ],
        )

    def test_the_windows_own_answer_echoed_in_the_terminal_is_marked(self):
        pending = {'seq': 1, 'event': mock.Mock(is_set=lambda: True), 'answer': 'Sun', 'skip': False}
        with recording():
            sys.stdout.write('Which day? ')
            setup_progress._from_window(pending, False)
            prompt, seen = asked_with('')
            prompt('What time? ')
        self.assertEqual(seen[0]['lines'], [{'kind': 'echo', 'text': 'Which day? Sun  (from the setup window)'}])

    def test_the_window_is_told_the_form_and_the_lines(self):
        with recording():
            with setup_progress.asked_as('text', 'Name?'):
                sys.stdout.write('Name: ')
                setup_progress.question('Name: ')
                shown = setup_gui.question_shown(setup_progress.pending_question())
        self.assertEqual(shown['window']['text'], 'Name?')
        self.assertEqual(shown['lines'], [])

    def test_the_finishing_screen_marks_its_ruled_lines_and_its_title(self):
        kinds = []

        def shown(_line=''):
            kinds.append(setup_progress.line_kind())

        with mock.patch.object(wizard, 'headline', return_value='Alles bereit'):
            wizard.finishing_screen({'data_mount': '/srv'}, {}, output=shown)
        self.assertEqual(kinds[:3], [setup_progress.RULE, setup_progress.TITLE, setup_progress.RULE])
        self.assertEqual(kinds[-1], setup_progress.RULE)
        self.assertEqual(kinds.count(setup_progress.TITLE), 1)

    def test_the_finished_fields_carry_the_kinds(self):
        fields = setup_gui.finished_fields({'lines': ['a', 'b'], 'kinds': ['rule', None]})
        self.assertEqual(fields['finish_kinds'], ['rule', None])
        self.assertIsNone(setup_gui.finished_fields({'lines': ['a']})['finish_kinds'])


class WindowTests(unittest.TestCase):
    """setup.js in Node (skipped without Node)."""

    def page(self, states):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        result = subprocess.run(
            [node, str(ROOT / 'tests' / 'setup_window_harness.mjs'), json.dumps(states), ''],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)

    @staticmethod
    def asked(question, **more):
        step = {'id': 'media', 'title': 'Apps', 'status': 'running', 'explanation': '', 'packages': [], 'notes': []}
        return {
            'version': 'x',
            'phase': 'running',
            'extras': [],
            'steps': [step],
            'current': 'media',
            'done': 0,
            'total': 1,
            'finish': [],
            'complete': False,
            'question': {'seq': 9, 'secret': False, 'page': None, **question},
            **more,
        }

    def test_a_choice_is_drawn_from_its_form_whatever_the_terminal_says(self):
        question = {
            'text': 'Welche Nummer? (Eingabe allein: 1): ',
            'kind': 'choice',
            'context': ['Zuerst dies.', '  a) Erste', '  b) Zweite'],
            'lines': [
                {'kind': 'said', 'text': 'Zuerst dies.'},
                {'kind': 'choice', 'text': '  a) Erste'},
                {'kind': 'choice', 'text': '  b) Zweite'},
            ],
            'window': {
                'kind': 'choice',
                'text': 'Which one?',
                'choices': [{'answer': '1', 'label': 'First'}, {'answer': '2', 'label': 'Second'}],
                'default': '1',
            },
        }
        seen = self.page([self.asked(question, choose=2)])
        self.assertEqual(seen['prompt'], 'Which one?')
        self.assertEqual([option[:2] for option in seen['options']], [['1', 'First'], ['2', 'Second']])
        self.assertEqual(seen['placeholder'], 'Leave it empty to use: 1')
        self.assertEqual(seen['context'], 'Zuerst dies.')  # the numbered lines are the buttons
        self.assertEqual(seen['posts'], [['api/answer', {'seq': 9, 'text': '2'}]])

    def test_a_yes_no_question_is_drawn_from_its_form(self):
        question = {
            'text': 'Weiter? [ja/nein]: ',
            'kind': 'yesno',
            'context': [],
            'lines': [],
            'window': {'kind': 'yesno', 'text': 'Go on?', 'choices': [], 'default': None},
        }
        seen = self.page([self.asked(question)])
        self.assertEqual((seen['prompt'], seen['yesnoHidden'], seen['placeholder']), ('Go on?', False, ''))

    def test_the_lines_are_shown_or_left_out_by_their_kind(self):
        lines = [
            {'kind': 'heading', 'text': '*** Etwas ***'},
            {'kind': 'said', 'text': 'Press Enter is part of this sentence.'},
            {'kind': 'terminal', 'text': 'Strg+D lässt es.'},
            {'kind': 'details', 'text': 'sdb1 on sdb'},
            {'kind': 'echo', 'text': 'Was? Jo'},
            {'kind': 'said', 'text': 'Danke.'},
        ]
        question = {
            'text': 'Name: ',
            'kind': 'text',
            'context': [line['text'] for line in lines],
            'lines': lines,
            'window': {'kind': 'text', 'text': 'Name?', 'choices': [], 'default': None},
        }
        seen = self.page([self.asked(question)])
        self.assertEqual(seen['context'], 'Press Enter is part of this sentence.\nDanke.')
        # On a question in its own words, what came after the window's last answer is said.
        page = {'form': 'ask', 'fields': {'answer': ''}, 'asking': 'answer', 'title': 'Name?', 'kind': 'text'}
        page.update(hint='', choices=[], send='Next', above=False, skip=None, skip_label='Skip for now')
        seen = self.page([self.asked({**question, 'page': page})])
        self.assertEqual(seen['said'], 'Danke.')

    def test_a_question_from_an_earlier_setup_is_read_from_its_words(self):
        # No form and no line kinds: 2.0.0-rc.14 or earlier (or a program that says nothing).
        question = {
            'text': 'Number of the SSD (Enter for 2, the recommended one): ',
            'kind': 'text',
            'context': ['=== Your drives ===', 'Now choose.', '  1) sdb', '  2) sdc', 'Details: sdb1 on sdb'],
        }
        seen = self.page([self.asked(question)])
        self.assertEqual(seen['prompt'], 'Number of the SSD')
        self.assertEqual([option[:2] for option in seen['options']], [['1', 'sdb'], ['2', 'sdc']])
        self.assertEqual(seen['placeholder'], 'Leave it empty to use: 2, the recommended one')
        self.assertEqual(seen['context'], 'Now choose.')

    def test_the_finishing_lines_leave_out_the_rules_and_title_by_their_kind(self):
        done = {
            **self.asked({'text': '', 'kind': 'text', 'context': []}),
            'phase': 'finished',
            'question': None,
            'title': 'Alles bereit',
            'finish': ['\n' + '#' * 10, '  Alles fertig', '#' * 10, '\nDone: 1 of 1 steps.'],
            'finish_kinds': ['rule', 'title', 'rule', None],
        }
        self.assertEqual(self.page([done])['lines'], 'Done: 1 of 1 steps.')
        # From an earlier setup: no kinds, the ruled lines and the title read from their words.
        earlier = {**done, 'finish': ['\n' + '=' * 10, '  Alles bereit!', '=' * 10, '\nDone.'], 'finish_kinds': None}
        self.assertEqual(self.page([earlier])['lines'], 'Done.')


class ConvertedQuestionsLookTheSameTests(unittest.TestCase):
    """A question setup now asks with its form looks exactly as the window drew it from its
    words before: nothing a person sees changes in this release."""

    def setUp(self):
        self.window = WindowTests()
        self.window.setUp = lambda: None

    def compare(self, question):
        shown = setup_gui.question_shown(question)
        earlier = {key: value for key, value in shown.items() if key not in ('window', 'lines')}
        fields = ('prompt', 'options', 'placeholder', 'context', 'said', 'yesnoHidden', 'answerHidden')
        now, before = (self.window.page([WindowTests.asked(q)]) for q in (shown, earlier))
        self.assertEqual({k: now[k] for k in fields}, {k: before[k] for k in fields})

    def test_a_steps_own_yes_no(self):
        with recording():
            guided_setup.show_step(print, 'Phone', ['Install the app.', 'Open it.'])
            prompt, seen = asked_with('yes')
            guided_setup.yes_no('Is this done: Phone?', prompt, lambda _line: None)
        self.compare(seen[0])

    def test_an_optional_extras_question(self):
        ctx = mock.Mock(config={}, apply=True)
        with recording(), mock.patch.object(guided_setup, 'interactive', return_value=True):
            prompt, seen = asked_with('no')
            with mock.patch.object(guided_setup, 'save_settings'):
                guided_setup.wanted(ctx, 'tv', 'Set up the TV?', ['It plays films.'], prompt, print)
        self.compare(seen[0])

    def test_the_found_installations_menu(self):
        found = {'choices': ['continue', 'change']}
        with (
            recording(),
            mock.patch.object(wizard, 'found_said', return_value=['NekoServer 2.0 is here.']),
            mock.patch.object(wizard, 'choice_said', side_effect=lambda _f, c: (c.title(), 'Keeps ' + c)),
        ):
            prompt, seen = asked_with('')
            wizard.existing_installation(found, prompt, print)
        self.compare(seen[0])


if __name__ == '__main__':
    unittest.main()
