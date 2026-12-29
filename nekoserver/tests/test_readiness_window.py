"""The check of this computer in the setup window: the same words as the terminal, its
buttons, and the window that stays open while install.sh goes on to setup."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import readiness  # noqa: E402
import readiness_page  # noqa: E402
import setup_gui  # noqa: E402
import setup_progress  # noqa: E402
import wizard  # noqa: E402
from test_readiness import ReadinessCase  # noqa: E402

CONFIG = json.loads((ROOT / 'config.json').read_text())


def open_page(window):
    """A browser of the desktop's account opens the window: what asks for a route from then on."""
    port = window.server.server_address[1]
    host = f'127.0.0.1:{port}'
    kept = {}

    def ask(route='', body=None):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
        headers = {'Host': host, 'Origin': 'http://' + host, 'Cookie': kept.get('cookie', '')}
        method, sent = ('GET', None) if body is None else ('POST', json.dumps(body))
        connection.request(method, f'/t/{window.token}/{route}', body=sent, headers=headers)
        answer = connection.getresponse()
        text = answer.read()
        kept['cookie'] = (answer.headers.get('Set-Cookie') or kept.get('cookie', '')).split(';')[0]
        connection.close()
        return answer.status, json.loads(text) if route.startswith('api/') else text

    ask()
    return ask


class WindowCase(ReadinessCase):
    def setUp(self):
        super().setUp()
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        family = mock.patch.object(setup_gui, 'family_packages', return_value={'names': lambda n: [n], 'vulkan': []})
        family.start()
        self.addCleanup(family.stop)

    def window(self, **more):
        window = setup_gui.Window(Path('/nonexistent/x.json'), CONFIG, {}, [], owners={os.getuid()}, **more)
        self.addCleanup(window.server.server_close)
        return window

    def shown(self, short=False, **more):
        computer = self.computer(**more)
        return readiness_page.page(readiness.gather(computer), computer, 'Nothing yet.', short)


class CheckInTheWindowTests(WindowCase):
    def check(self, page):
        window = self.window()
        self.addCleanup(window.server.shutdown)
        window.freeze()
        window.show_check(page)
        return window, open_page(window)

    def test_a_button_of_the_page_is_taken_once(self):
        window, ask = self.check(self.shown())
        state = ask('api/state')[1]
        self.assertEqual((state['phase'], state['stages']), ('readiness', None))
        self.assertEqual(ask('api/readiness', {'answer': 'go_on'})[1], {'ok': True})
        self.assertEqual(wizard.window_pressed(window), wizard.GO_ON_TO_SETUP)
        self.assertIsNone(wizard.window_pressed(window))

    def test_stop_page_offers_no_go_on(self):
        window, ask = self.check(self.shown(room=lambda path: 0))
        self.assertEqual(ask('api/readiness', {'answer': 'go_on'})[1], {'ok': False})
        self.assertIsNone(wizard.window_pressed(window))
        self.assertEqual(ask('api/readiness', {'answer': 'again'})[1], {'ok': True})

    def test_no_setting_can_be_changed_and_setup_not_started_from_it(self):
        window, ask = self.check(self.shown())
        with mock.patch.object(setup_gui, 'save_choices') as saved:
            for route in ('api/choose', 'api/start', 'api/continue'):
                self.assertEqual(ask(route, {'tv': True})[0], 409)
        saved.assert_not_called()
        self.assertFalse(window.started.is_set())

    def test_a_button_answers_the_terminals_question(self):
        window, ask = self.check(self.shown())
        said = []
        threading.Timer(0.2, ask, ('api/readiness', {'answer': 'stop'})).start()
        reading, writing = os.pipe()
        self.addCleanup(os.close, writing)
        with os.fdopen(reading) as terminal, mock.patch.object(sys, 'stdin', terminal), mock.patch('sys.stdout'):
            import builtins

            answer = readiness_page.asked(self.shown(), said.append, builtins.input, window)
        self.assertEqual(answer, wizard.STOP_HERE)
        self.assertEqual(said, ['Stop here, change nothing (pressed in the setup window)'])


class HandedOnTests(WindowCase):
    def test_setup_goes_on_in_the_window_the_check_left_open(self):
        first = self.window()
        first.freeze()
        first.show_check(self.shown())
        ask = open_page(first)
        seen = []
        polling = threading.Timer(0.1, lambda: seen.append(ask('api/state')[1]['phase']))
        polling.start()
        given = first.hand_on()
        polling.join()
        self.assertEqual(seen, ['preparing'])
        first.server.server_close()  # (the program ends here: its own copy of the socket goes)
        # What the page asks while nobody serves it waits, and setup answers it.
        waiting = threading.Thread(target=lambda: seen.append(ask('api/state')[1]['phase']))
        waiting.start()
        os.environ.update(given)
        second = self.window(handed=setup_gui.handed_on())
        self.addCleanup(second.server.shutdown)
        waiting.join(20)
        self.assertEqual(seen, ['preparing', 'choose'])
        self.assertEqual(second.url, first.url)
        self.assertNotIn(setup_gui.HANDED_ON, os.environ)  # nothing setup starts has it

    def test_the_socket_outlives_a_program_and_keeps_off_install_shs_numbers(self):
        window = self.window()
        open_page(window)
        with mock.patch.object(setup_gui, 'PAGE_FETCHES', 0):
            given = json.loads(window.hand_on()[setup_gui.HANDED_ON])
        self.addCleanup(os.close, given['socket'])
        self.assertGreaterEqual(given['socket'], setup_gui.LOWEST_HANDED)
        self.assertTrue(os.get_inheritable(given['socket']))

    def test_a_window_no_browser_opened_is_not_handed_on(self):
        window = self.window()
        with mock.patch.object(setup_gui, 'PAGE_FETCHES', 0):
            self.assertIsNone(window.hand_on())

    def test_a_broken_word_of_it_is_no_window(self):
        for text in ('', 'x', '{}', '{"socket": 987654}', '{"socket": "1"}', '[]'):
            with self.subTest(text):
                os.environ[setup_gui.HANDED_ON] = text
                self.assertIsNone(setup_gui.handed_on())

    def handed(self):
        window = self.window()
        window.freeze()
        ask = open_page(window)
        with mock.patch.object(setup_gui, 'PAGE_FETCHES', 0):
            os.environ.update(window.hand_on())
        window.server.server_close()
        return ask

    def test_the_wizard_opens_no_second_window(self):
        ask = self.handed()
        said = []
        path = self.write('my-config.json', json.dumps(CONFIG))
        with mock.patch.object(setup_gui, 'open_window') as opened:
            window = wizard.setup_window(path, said.append)
        self.addCleanup(window.stop)
        opened.assert_not_called()
        self.assertIn('goes on in the window that is open', said[0])
        self.assertEqual(ask('api/state')[1]['phase'], 'choose')

    def test_a_stop_before_setups_pages_is_shown_in_it(self):
        ask = self.handed()
        note = tempfile.NamedTemporaryFile('w', prefix='tmp.', suffix='', delete=False)
        self.addCleanup(os.unlink, note.name)
        with note:
            note.write('Setup could not reach example.org.')
        seen = []

        def poll():  # every state, as the page asks, until setup has ended
            while not seen or seen[-1]['phase'] != 'finished':
                seen.append(ask('api/state')[1])

        page = threading.Thread(target=poll)
        page.start()
        opener = mock.Mock()
        with mock.patch.object(setup_gui, 'stop_note', return_value=Path(note.name)):
            shown = setup_gui.show_stopped(note.name, output=lambda line: None, opener=opener)
        page.join()
        self.assertTrue(shown)
        opener.assert_not_called()
        self.assertEqual((seen[-1]['phase'], seen[-1]['stopped']), ('finished', True))


@unittest.skipUnless(shutil.which('node'), 'node is not here')
class PageTests(WindowCase):
    def page(self, page, *more, **state):
        shown = {
            'version': 'x',
            'phase': 'readiness',
            'stage': 'readiness',
            'extras': [],
            'steps': [],
            'groups': [],
            'stages': None,
            'question': None,
            'session': None,
            'readiness': page,
            'revision': 1,
            'total': 0,
        }
        harness = str(Path(__file__).resolve().parent / 'setup_window_harness.mjs')
        states = [{**shown, **state}, *({**shown, **other} for other in more)]
        result = subprocess.run(
            ['node', harness, json.dumps(states), 'look'], capture_output=True, text=True, timeout=60, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_window_says_every_word_the_terminal_says(self):
        for page in (self.shown(graphics=list, render_nodes=list), self.shown(room=lambda path: 0)):
            seen = self.page(page)
            self.assertEqual(seen['shown'], ['readiness'])
            self.assertEqual(seen['check']['title'], page['title'])
            words = [line for _, _, lines in seen['check']['parts'] for line in lines]
            terminal = [
                line.split('- ', 1)[1] for line in readiness_page.lines_of(page) if line.lstrip().startswith('- ')
            ]
            self.assertEqual(words, terminal)
            self.assertEqual([b[0] for b in seen['check']['buttons']], [b['label'] for b in page['buttons']])

    def test_what_stops_setup_is_marked_and_offers_only_a_new_look(self):
        seen = self.page(self.shown(room=lambda path: 0))['check']
        self.assertEqual(seen['parts'][0][:2], ['review-part wide check-stop', 'Must be fixed first'])
        self.assertEqual([b[0] for b in seen['buttons']], ['Check again', 'Stop here, change nothing'])

    def test_the_short_form_folds_the_facts_away(self):
        page = self.shown(short=True, server=True)
        parts = [title for _, title, _ in self.page(page)['check']['parts']]
        self.assertEqual(parts, ['What we found', 'On this server'])

    def test_a_press_is_sent_once_and_a_new_look_offers_the_buttons_again(self):
        seen = self.page(self.shown(), pressCheck=1)
        self.assertIn(['api/readiness', {'answer': 'go_on'}], seen['posts'])
        self.assertTrue(all(disabled for _, _, disabled in seen['check']['buttons']))
        seen = self.page(self.shown(room=lambda path: 0), {'readiness': self.shown(), 'revision': 2}, pressCheck=1)
        self.assertFalse(any(disabled for _, _, disabled in seen['check']['buttons']))

    def test_the_wait_for_the_tools_has_a_page_of_its_own(self):
        self.assertEqual(self.page(None, phase='preparing')['shown'], ['preparing'])


if __name__ == '__main__':
    unittest.main()
