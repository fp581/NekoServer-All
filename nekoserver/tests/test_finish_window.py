"""The finishing and phone pages in the setup window: the finishing page is a page, not
the terminal's text in a box, and no page of the window tells a person to type a command
where it has a button. The finishing page has a card for each app (address, how it
stands, Open, Show login, a test that can be left for later); the phone page's app steps
have the address with its QR code and Show login."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import finish_page  # noqa: E402
import finish_states  # noqa: E402
import guided_setup  # noqa: E402
import phone_guide  # noqa: E402
import setup_gui  # noqa: E402
import setup_progress  # noqa: E402
import wizard  # noqa: E402

DONE = {'state': 'done', 'reason': None, 'action': None}
SUMMARY = {
    'outcome': 'pending',
    'apps': [
        {
            'id': 'jellyfin', 'name': 'Jellyfin', 'url': 'https://neko.example.ts.net:8442', 'local_url': '',
            'test': 'play_video',
            'states': {
                'installed': DONE, 'login': DONE, 'address': DONE,
                'tried': {'state': 'not_tested', 'reason': 'nobody_tried_yet', 'action': None},
            },
        },
        {
            'id': 'prowlarr', 'name': 'Prowlarr', 'url': '', 'local_url': 'http://127.0.0.1:9696', 'test': None,
            'states': {
                'installed': DONE, 'address': DONE,
                'login': {'state': 'failed', 'reason': 'saved_login_refused', 'action': None},
            },
        },
    ],
    'server': {'backup': DONE, 'restore': {'state': 'not_tested', 'reason': 'nobody_tried_yet', 'action': None}},
    'tests': [
        {'id': 'play_video', 'app': 'jellyfin', 'state': 'not_tested', 'reason': 'nobody_tried_yet'},
        {'id': 'tv_picture', 'state': 'waiting', 'reason': 'you_chose_later'},
    ],
    'attention': [],
    'pending': [
        {'id': 'step:gateway_tailnet', 'state': 'waiting', 'reason': 'step_waits_for_you'},
        {'id': 'login:prowlarr', 'state': 'failed', 'reason': 'saved_login_refused'},
    ],
}  # fmt: skip
CONFIG = {'dashboard': {'port': 8787}, 'data_mount': '/srv/nekoserver'}


class PageTests(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            self.page = finish_page.page(CONFIG, SUMMARY, pin_set=True)

    def test_the_heading_says_the_real_outcome(self):
        self.assertEqual(self.page['heading'], wizard.OUTCOMES['pending'])
        ready = {**SUMMARY, 'outcome': 'ready', 'pending': []}
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            self.assertEqual(finish_page.page(CONFIG, ready)['heading'], wizard.OUTCOMES['ready_unscheduled'])
        self.assertIsNone(finish_page.page(CONFIG, None))

    def test_each_app_has_its_address_its_states_its_login_and_its_test(self):
        jellyfin, prowlarr = self.page['apps']
        self.assertEqual(jellyfin['url'], 'https://neko.example.ts.net:8442')
        self.assertEqual(
            [(s['label'], s['state'], s['words']) for s in jellyfin['states']],
            [('Installed', 'done', 'done'), ('Opens on the server', 'done', 'done')],
        )
        # The saved login is with the rest of signing in, apart from what the app itself does.
        self.assertEqual([s['label'] for s in jellyfin['signin']['states']], ['Login details verified'])
        self.assertEqual(jellyfin['login'], 'jellyfin')  # what Show login fetches
        self.assertEqual(jellyfin['test']['title'], 'Play a video in Jellyfin')
        self.assertEqual(jellyfin['test']['words'], 'Not tested yet.')
        # Asked as a question whose answers say what they record.
        self.assertEqual(
            (jellyfin['test']['question'], jellyfin['test']['yes'], jellyfin['test']['no']),
            ('Play a video in Jellyfin. Does it play?', 'Yes, it plays', "No, it doesn't play"),
        )
        # An app without a saved login or a test has no such button; its address at home is shown.
        self.assertEqual((prowlarr['url'], prowlarr['login'], prowlarr['test']), ('http://127.0.0.1:9696', '', None))
        self.assertEqual(
            prowlarr['signin']['states'][0]['words'],
            "failed (NekoServer couldn't sign in with the saved login)",
        )

    def test_what_waits_is_named_and_the_rest_is_in_plain_words(self):
        self.assertEqual(
            [item['text'] for item in self.page['waiting']],
            [
                wizard.title('gateway_tailnet'),  # under "Action required", which is not said again
                "Prowlarr: failed (NekoServer couldn't sign in with the saved login)",
            ],
        )
        self.assertEqual([test['id'] for test in self.page['tests']], ['tv_picture'])  # no app's card has it
        self.assertEqual([state['label'] for state in self.page['backups']], ['Backup', 'Restore test'])
        self.assertEqual(self.page['dashboard']['url'], 'http://127.0.0.1:8787')
        self.assertIn('Your dashboard has a PIN', self.page['dashboard']['pin'])

    def test_no_command_is_on_the_page_but_the_two_for_coming_back_later(self):
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            both = [self.page, finish_page.page(CONFIG, SUMMARY, pin_set=False)]
        # Where the terminal types a command the page has a button; the two commands for
        # another day (setup again, a password seen) are at the bottom, and only there.
        text = json.dumps([{key: value for key, value in page.items() if key != 'later'} for page in both])
        for command in ('sudo ', 'account-setup', 'install.sh', '/tmp/', '--recover'):
            self.assertNotIn(command, text, command)
        self.assertIn('To set a PIN, run setup again', text)
        later = ' '.join(self.page['later'])
        self.assertIn('sudo bash install.sh', later)
        self.assertIn('Finished steps stay finished', later)
        self.assertIn('Show login on this page', later)
        self.assertIn('account-setup.py show <app>', later)
        self.assertIn('/srv/nekoserver/installer/releases/', later)

    def test_the_buttons_it_has_are_the_only_ones_answered(self):
        self.assertEqual(finish_page.offered(self.page), ({'jellyfin'}, {'play_video', 'tv_picture'}))
        self.assertEqual(finish_page.offered(None), (set(), set()))
        # The PIN and the shared folders' password, when the store has them, have Show login too.
        with_secrets = {**self.page, 'secrets': [{'name': 'Dashboard PIN', 'login': 'dashboard_pin'}]}
        self.assertIn('dashboard_pin', finish_page.offered(with_secrets)[0])


class SeenElsewhereTests(unittest.TestCase):
    """Setup run over SSH, its window seen on another computer through the tunnel: an
    address on the server itself (127.0.0.1) would open that computer, so the page never
    shows one as a link. It gives the Tailscale address where there is one, else the SSH
    command that brings it to that computer (bug 929)."""

    def page(self, config):
        with (
            mock.patch.object(wizard, 'dashboard_port', return_value=8787),
            mock.patch.dict(os.environ, SUDO_USER='alex'),
        ):
            return finish_page.page(config, SUMMARY, pin_set=True, elsewhere=True)

    def test_no_link_to_the_server_itself_and_the_tunnel_for_each(self):
        with tempfile.TemporaryDirectory() as folder:
            shown = self.page({**CONFIG, 'data_mount': folder})
        jellyfin, prowlarr = shown['apps']
        self.assertEqual((jellyfin['url'], jellyfin['reach']), ('https://neko.example.ts.net:8442', ''))
        self.assertEqual(prowlarr['url'], '')
        self.assertEqual(
            prowlarr['reach'],
            'Prowlarr opens on the server only. To open it on this computer, connect to the server again with  '
            "ssh -L 9696:127.0.0.1:9696 alex@<this server's address>  and then open http://127.0.0.1:9696 here.",
        )
        self.assertEqual(shown['dashboard']['url'], '')
        self.assertIn('ssh -L 8787:127.0.0.1:8787 alex@', shown['dashboard']['where'])
        links = [app['url'] for app in shown['apps']] + [shown['dashboard']['url']]
        self.assertFalse([url for url in links if '127.0.0.1' in url])

    def test_the_dashboards_tailscale_address_when_it_has_one(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / 'reports' / 'gateway-tailnet.json'
            report.parent.mkdir()
            links = {'dashboard': 'https://neko.example.ts.net:8448/'}
            report.write_text(json.dumps({'status': 'configured', 'links': links}))
            shown = self.page({**CONFIG, 'data_mount': folder})
        self.assertEqual(shown['dashboard']['url'], 'https://neko.example.ts.net:8448/')
        self.assertEqual(shown['dashboard']['where'], 'It opens on any computer or phone signed in to your Tailscale.')

    def test_on_this_pc_the_page_is_as_before(self):
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            shown = finish_page.page(CONFIG, SUMMARY, pin_set=True)
        self.assertEqual((shown['apps'][1]['url'], shown['apps'][1]['reach']), ('http://127.0.0.1:9696', ''))
        self.assertEqual(
            (shown['dashboard']['url'], shown['dashboard']['where']),
            ('http://127.0.0.1:8787', 'It opens on this server.'),
        )

    def test_the_window_on_this_pc_decides(self):
        with (
            mock.patch.object(finish_page, 'page') as made,
            mock.patch.object(setup_progress, 'has_window', return_value=False),
        ):
            wizard.window_finish_page(CONFIG, SUMMARY)
        self.assertIs(made.call_args.args[5], True)


class WindowTests(unittest.TestCase):
    """The window's server answers the finishing page's buttons, and nothing else."""

    def setUp(self):
        self.window = setup_gui.Window.__new__(setup_gui.Window)
        self.window.config = dict(CONFIG)
        self.window._saved = lambda: dict(CONFIG)
        self.window.answered_page = None  # no page to make again: wizard.finish_once did not run
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            page = finish_page.page(CONFIG, SUMMARY)
        finished = mock.patch.object(setup_progress, 'last', return_value={'page': page, 'lines': []})
        finished.start()
        self.addCleanup(finished.stop)
        nothing_asked = mock.patch.object(setup_progress, 'pending_question', return_value=None)
        nothing_asked.start()
        self.addCleanup(nothing_asked.stop)

    def test_show_login_works_for_an_app_of_the_page_only(self):
        import account_store

        saved = {'username': 'neko', 'password': 'p' * 12}
        with (
            mock.patch.object(account_store, 'get', return_value=saved) as get,
            mock.patch.object(guided_setup, 'qr_image', return_value=''),
        ):
            status, body, _ = self.window.login('jellyfin')
            self.assertEqual((status, json.loads(body)['username']), (200, 'neko'))
            get.assert_called_once()
            self.assertEqual(self.window.login('nextcloud')[0], 403)  # not on the page

    def test_a_tests_answer_is_kept_and_anything_else_is_refused(self):
        with mock.patch.object(finish_states, 'record_test') as kept:
            self.assertEqual(self.window.tried('play_video', 'later')[0], 200)
            kept.assert_called_once_with(CONFIG, 'play_video', 'later')
            self.assertEqual(self.window.tried('cloud_file', 'seen')[0], 403)  # not a test of this page
        with mock.patch.object(finish_states, 'record_test', side_effect=ValueError('Not an answer')):
            status, body, _ = self.window.tried('play_video', 'whatever')
        self.assertEqual((status, json.loads(body)['ok']), (409, False))


class StayOpenTests(unittest.TestCase):
    def test_setup_stays_for_the_pages_buttons_until_enter_and_never_waits_unattended(self):
        said = []
        terminal = mock.Mock(isatty=lambda: True, readline=mock.Mock(return_value='\n'))
        wizard.keep_window_open(said.append, terminal)
        terminal.readline.assert_called_once()
        self.assertIn('Press Enter here when you are done with it.', said[-1])
        nobody = io.StringIO('')
        wizard.keep_window_open(said.append, nobody)  # not a terminal: returns at once
        self.assertEqual(len(said), 2)

    def test_setup_stops_waiting_after_a_while_so_its_lock_is_let_go(self):
        left_open = mock.Mock(isatty=lambda: True, readline=lambda *_: time.sleep(10))
        window_side, terminal_side = os.openpty()
        late_enter = threading.Timer(8, os.write, (window_side, b'\n'))  # ends a wait the limit missed
        late_enter.start()
        started = time.monotonic()
        try:
            with open(terminal_side) as terminal, mock.patch.object(sys, 'stdin', terminal):
                with mock.patch.multiple(setup_progress, FINISH_WAIT=1, unanswered=False):
                    self.assertIsNone(wizard.keep_window_open([].append, left_open))
                with mock.patch.multiple(setup_progress, FINISH_WAIT=1, unanswered=False):
                    # The window's question watches the terminal too: the limit ends that wait.
                    self.assertIsNone(wizard.keep_window_open([].append, terminal, {'docker'}))
        finally:
            late_enter.cancel()
            os.close(window_side)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_question_that_keeps_what_is_shown_after_the_hour_does_not_wait_at_the_next(self):
        # The storage page takes Ctrl+D as "keep what is shown": setup must still stop.
        def kept(question):
            try:
                return setup_progress.asking_input(question)
            except EOFError:
                return ''

        def slow_answer(_question):
            time.sleep(5)

        said = []
        started = time.monotonic()
        with mock.patch.object(setup_progress, '_real_input', slow_answer):
            with mock.patch.multiple(setup_progress, FINISH_WAIT=1, unanswered=False):
                with setup_progress.waiting_at_most_an_hour(said.append):
                    self.assertEqual(kept('Ask the optional questions again? '), '')
                    with self.assertRaises(EOFError):
                        setup_progress.asking_input('Which way do you want the logins made? ')
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual(len(said), 1)

    def test_after_the_hour_a_step_question_outside_the_wait_does_not_wait_either(self):
        # The Tailscale sign-in, say: setup's lock would be held for days.
        with mock.patch.object(setup_progress, '_real_input', return_value=None):
            with mock.patch.multiple(setup_progress, unanswered=True):
                with self.assertRaises(EOFError):
                    setup_progress.asking_input('Does the Tailscale app on the phone show Connected? ')

    def test_each_question_gets_an_hour_of_its_own(self):
        def answered_late(_):
            time.sleep(0.7)
            return 'yes'

        with mock.patch.object(setup_progress, '_real_input', answered_late):
            with mock.patch.multiple(setup_progress, FINISH_WAIT=1, unanswered=False):
                with setup_progress.waiting_at_most_an_hour([].append):
                    answers = [setup_progress.asking_input('?') for _ in range(3)]
        self.assertEqual(answers, ['yes'] * 3)


def state(word, reason=None, **action):
    return {'state': word, 'reason': reason, 'action': action or None}


# A server with its home and remote addresses, sign-in states and what is left to do.
FULL = {
    **SUMMARY,
    'outcome': 'attention',
    'portal': {'url': 'https://192.168.1.20:8442/', **state('done', 'answered_here')},
    'apps': [
        {
            'id': 'jellyfin', 'name': 'Jellyfin', 'url': 'https://neko.example.ts.net:8442',
            'local_url': 'http://127.0.0.1:8096/', 'home_url': 'https://192.168.1.20:8096/',
            'remote_url': 'https://neko.example.ts.net:8442', 'test': None,
            'states': {
                'installed': DONE, 'login': state('done', 'saved_login_worked'), 'address': DONE,
                'home': state('done', 'answered_here'), 'remote': state('not_tested', 'not_checked_from_here'),
                'account': state('done', 'account_made'), 'browser': state('not_tested', 'browser_signed_in_earlier'),
            },
        },
        {
            'id': 'sonarr', 'name': 'Sonarr', 'url': 'http://127.0.0.1:8989/', 'local_url': 'http://127.0.0.1:8989/',
            'home_url': None, 'remote_url': None, 'test': None,
            'states': {
                'installed': DONE, 'login': state('not_tested', 'no_login_kept'), 'address': DONE,
                'home': state('not_tested', 'address_not_set_up'), 'remote': state('not_tested', 'address_not_set_up'),
                'account': state('not_tested', 'no_login_kept'), 'browser': state('not_tested', 'browser_not_tried_here'),
            },
        },
    ],
    'backups': [
        {'id': 'applications', 'step': 'app_backup', **state('done')},
        {'id': 'music', 'step': 'music_backup', **state('not_tested', 'has_not_run_yet', do='run_backup')},
    ],
    'attention': [{'id': 'step:docker', **state('failed', 'step_did_not_finish', do='retry_step', step='docker')}],
    'pending': [
        {'id': 'step:tailscale', **state('waiting', 'step_waits_for_you', do='finish_step', step='tailscale')},
        {'id': 'login:prowlarr', **state('failed', 'saved_login_refused', do='enter_login', app='prowlarr')},
        {'id': 'step:assistant', 'optional': True, **state('failed', 'step_did_not_finish', do='retry_step', step='assistant')},
    ],
}  # fmt: skip
JUDGED = {'outcome': 'attention', 'optional': 1}


class FinishItemsTests(unittest.TestCase):
    """What is left is said with what to do about it, and a "Try this step again" where
    setup can run the step; the optional extras come apart, below; each app has its home
    and remote addresses, and signing in to it, each as far as it was checked."""

    def setUp(self):
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            self.page = finish_page.page(CONFIG, FULL, True, JUDGED, ['docker', 'tailscale', 'assistant'])

    def test_each_unfinished_item_says_what_is_left_and_has_its_button(self):
        (docker,) = self.page['attention']
        self.assertEqual(docker['retry'], 'docker')
        self.assertIn('Try this step again', docker['todo'])
        tailscale, prowlarr = self.page['waiting']
        self.assertEqual(tailscale['retry'], 'tailscale')
        self.assertIn('only you can do', tailscale['todo'])
        # A login to enter again is not a step setup can run from here: words, no button.
        self.assertEqual((prowlarr['retry'], prowlarr['todo']), (None, finish_page.TODO_SAID['enter_login']))
        # The optional extra is listed on its own, never with what is needed.
        self.assertEqual([item['retry'] for item in self.page['optional']], ['assistant'])
        self.assertEqual(finish_page.retries(self.page), {'docker', 'tailscale', 'assistant'})
        # A step setup cannot run now has no button.
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            none = finish_page.page(CONFIG, FULL, True, JUDGED, [])
        self.assertEqual(finish_page.retries(none), set())
        self.assertEqual(finish_page.retries(None), set())

    def left(self, retryable, reasons=None):
        """The two steps that wait for the person, with these buttons and these reasons."""
        summary = {
            **FULL,
            'attention': [],
            'pending': [
                {'id': 'step:tailscale', **state('waiting', 'step_waits_for_you', do='finish_step', step='tailscale')},
                {'id': 'step:gateway_tailnet', 'state': 'waiting', 'reason': 'step_waits_for_you'},
            ],
        }
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            return finish_page.page(CONFIG, summary, True, JUDGED, retryable, reasons=reasons)

    def test_each_step_that_waits_says_what_is_missing_and_how_to_go_on(self):
        """The step's own reason, then its button; without a button, how to go on is said once
        over the list; and never a name alone with neither."""
        why = {'tailscale': 'The sign-in to Tailscale was left for later', 'gateway_tailnet': 'HTTPS is off.'}
        both = self.left(['tailscale', 'gateway_tailnet'], why)
        self.assertEqual(
            [item['todo'] for item in both['waiting']],
            [
                'The sign-in to Tailscale was left for later. To continue now, press Try this step again.',
                'HTTPS is off. To continue now, press Try this step again.',
            ],
        )
        self.assertEqual(both['waiting_note'], '')
        # An item that came without its action is known by its reason, and has the button too.
        self.assertEqual([item['retry'] for item in both['waiting']], ['tailscale', 'gateway_tailnet'])
        none = self.left([], why)
        self.assertEqual(none['waiting'][1]['todo'], 'HTTPS is off.')
        self.assertEqual(none['waiting_note'], finish_page.RUN_SETUP_AGAIN)
        self.assertEqual(self.left([])['waiting_note'], finish_page.RUN_SETUP_AGAIN)

    def test_a_test_says_how_it_stands_as_a_sentence(self):
        for reason, tested in (('nobody_tried_yet', 'not_tested'), ('you_chose_later', 'waiting'), (None, 'done')):
            words = finish_page.test_shown({'id': 'play_video', 'state': tested, 'reason': reason})['words']
            self.assertRegex(words, r'^[A-Z].*\.$')
        self.assertEqual(words, 'You said it works.')

    def test_the_heading_says_the_runs_one_outcome(self):
        self.assertEqual((self.page['heading'], self.page['outcome']), (wizard.OUTCOMES['attention'], 'attention'))
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            # The summary alone was ready; the run's outcome (a failed checkup, say) is not.
            ready = {**FULL, 'outcome': 'ready', 'attention': [], 'pending': []}
            self.assertEqual(finish_page.page(CONFIG, ready, True, {'outcome': 'pending', 'optional': 0})['heading'],
                             wizard.OUTCOMES['pending'])  # fmt: skip

    def test_each_address_is_shown_apart_with_what_was_checked(self):
        jellyfin, sonarr = self.page['apps']
        self.assertEqual(
            [(a['label'], a['url'], a['state'], a['words']) for a in jellyfin['addresses']],
            [
                ('At home', 'https://192.168.1.20:8096/', 'done', finish_page.ADDRESS_SAID['answered_here']),
                ('Away, with Tailscale', 'https://neko.example.ts.net:8442', 'not_tested', 'Not tested yet.'),
            ],
        )
        # "Worked" only for an address the server opened and got an answer from.
        self.assertEqual(
            finish_page.ADDRESS_SAID['answered_here'],
            'This address worked on the server. Try opening it on your phone or another computer.',
        )
        self.assertEqual([a['words'] for a in sonarr['addresses']], ['Not set up.', 'Not set up.'])
        self.assertIn('on the server only', self.page['reach_note'])
        self.assertEqual(
            self.page['portal'],
            {'url': 'https://192.168.1.20:8442/', 'state': 'done', 'words': finish_page.ADDRESS_SAID['answered_here']},
        )

    def test_signing_in_is_said_as_far_as_it_was_checked(self):
        jellyfin, sonarr = self.page['apps']
        self.assertEqual(
            [(s['label'], s['words']) for s in jellyfin['signin']['states']],
            [
                ('Account available', ''),
                ('Login details verified', ''),
                ('Firefox on the server', "an earlier setup signed Firefox on the server in. It wasn't checked this time, because Firefox was open"),
            ],
        )  # fmt: skip
        self.assertIn('Sign in separately on each phone or TV', jellyfin['signin']['devices'])
        self.assertEqual(sonarr['signin']['devices'], '')  # no login kept: nothing to show
        self.assertNotIn('p' * 12, json.dumps(self.page))

    def test_backups_say_whether_they_ran(self):
        self.assertEqual(
            [(b['label'], b['words']) for b in self.page['backups']],
            [
                (wizard.title('app_backup'), 'its last run completed'),
                (wizard.title('music_backup'), "it hasn't run yet"),
                ('Restore test', 'not tested yet'),
            ],
        )


class TryAgainTests(unittest.TestCase):
    """ "Try this step again" on the finishing page runs that step while setup waits for
    Enter, and the finishing page comes again after it."""

    def test_the_windows_answer_names_a_step_of_the_page_or_nothing(self):
        terminal = mock.Mock(isatty=lambda: True, readline=mock.Mock(return_value='\n'))
        said = []
        chosen = wizard.keep_window_open(said.append, terminal, {'docker'}, ask=lambda prompt: 'docker')
        self.assertEqual(chosen, 'docker')
        terminal.readline.assert_not_called()  # the window and the terminal answer one question
        self.assertIsNone(wizard.keep_window_open(said.append, terminal, {'docker'}, ask=lambda prompt: ''))
        self.assertIsNone(wizard.keep_window_open(said.append, terminal, {'docker'}, ask=lambda prompt: 'storage'))
        nobody = io.StringIO('')
        self.assertIsNone(wizard.keep_window_open(said.append, nobody, {'docker'}, ask=lambda prompt: 'docker'))

    def test_the_step_runs_and_the_finishing_page_comes_again(self):
        window = mock.Mock()
        tried = []
        rounds = iter([(1, 'docker'), (0, None)])
        with (
            mock.patch.object(wizard, 'finish_once', side_effect=lambda *args: next(rounds)) as once,
            mock.patch.object(setup_progress, 'last', return_value={'steps': ['docker'], 'at': 5.0}),
            mock.patch.object(setup_progress, 'event') as event,
            mock.patch.object(wizard, 'read_json', return_value={'docker': {'status': 'success'}}),
            mock.patch.object(wizard, 'state_file', return_value=Path('/nonexistent/state.json')),
        ):
            code = wizard.after_setup(1, Path('/x/my-config.json'), Path('/x'), lambda *a: None, window, tried.append)
        self.assertEqual((code, tried), (0, ['docker']))
        event.assert_called_once_with('again', step='docker')
        window.delivered.clear.assert_called_once()
        self.assertEqual(once.call_count, 2)
        self.assertEqual(once.call_args.args[0], 0, 'every step settled after the retry')

    def test_the_first_checkup_runs_once_however_often_a_step_is_tried_again(self):
        checked = {}
        with mock.patch.multiple(
            wizard,
            read_json=mock.Mock(return_value={'data_mount': '/x'}),
            state_file=mock.Mock(),
            first_checkup_now=mock.Mock(return_value={'verdict': 'ok'}),
            read_facts=mock.Mock(return_value=(None, None)),
            planned=mock.Mock(return_value=([],)),
            finishing_screen=mock.Mock(return_value=True),
        ):
            for _ in range(2):
                wizard.finish_once(
                    0, Path('/x/my-config.json'), Path('/x'), lambda line='': None, None, ((), None), checked
                )
            wizard.first_checkup_now.assert_called_once()
            self.assertEqual(wizard.finishing_screen.call_args.args[4], {'verdict': 'ok'})

    def test_the_window_goes_back_to_the_steps_while_it_runs(self):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        setup_progress.event('plan', steps=['docker'])
        outcome = {'outcome': 'attention', 'optional': 0, 'badge': 'Needs fixing'}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'my-config.json'
            path.write_text(json.dumps({'data_mount': folder}))
            window = setup_gui.Window(path, {}, wizard.STEPS, ['docker'])
            self.addCleanup(window.stop)
            window.freeze()  # setup has started
            setup_progress.event('finished', lines=[], complete=False, title='x', page=None, outcome=outcome)
            state = window.state()
            self.assertEqual((state['phase'], state['outcome']), ('finished', outcome))
            setup_progress.event('again', step='docker')
            self.assertEqual(window.state()['phase'], 'running')
            setup_progress.event('finished', lines=[], complete=True, title='y', page=None, outcome=None)
            self.assertEqual(window.state()['phase'], 'finished')


class AnsweredAgainTests(unittest.TestCase):
    """An answer given on the finishing page shows on that page at once, and again after
    the page is reloaded or opened again: the page is made again with the answers as they
    are now, never left as setup made it when it finished (bug 927)."""

    def setUp(self):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = {'data_mount': folder.name, 'tv': {'wanted': True}}
        path = Path(folder.name) / 'my-config.json'
        path.write_text(json.dumps(self.config))
        jellyfin = {'id': 'jellyfin', 'name': 'Jellyfin', 'url': 'http://127.0.0.1:8096/', 'local_url': ''}
        facts = {
            'apps': [jellyfin], 'plan': [], 'steps': {'media': 'success', 'app_backup': 'success', 'tv': 'success'},
            'off': [], 'tv': True, 'containers': {'jellyfin': ('running', 'healthy')},
            'logins': {'jellyfin': 'verified'}, 'answers': {'jellyfin': True}, 'library': {},
            'jobs': {'applications': 'pass'}, 'witnessed': {}, 'person': {},
        }  # fmt: skip
        judged = {'outcome': 'pending'}
        page = wizard.window_finish_page(self.config, wizard.summary_of(facts), judged)
        setup_progress.event('finished', lines=[], complete=False, title='x', page=page, outcome=judged)
        self.window = setup_gui.Window(path, {}, wizard.STEPS, ['docker'])
        self.addCleanup(self.window.stop)
        self.window.answered_page = lambda: wizard.answered_page(self.config, facts, judged, None)

    def shown(self):
        """Each test on the page with its state, and the page's Restore test."""
        page = self.window.state()['finish_page']
        tests = {test['id']: test['state'] for test in page['tests']}
        tests.update({app['test']['id']: app['test']['state'] for app in page['apps'] if app['test']})
        restore = next(row['state'] for row in page['backups'] if row['label'] == wizard.RESTORE_TEST)
        return tests, restore

    def test_a_restore_that_did_not_work_stays_shown_after_a_reload(self):
        self.assertEqual(self.shown()[0]['app_restore'], 'not_tested')
        self.assertEqual(self.window.tried('app_restore', 'not_working')[0], 200)
        self.assertEqual(self.shown(), (self.shown()[0], 'failed'))
        self.assertEqual(self.shown()[0]['app_restore'], 'failed')
        self.window.get('')  # the page reloaded
        self.assertEqual(self.shown()[0]['app_restore'], 'failed')

    def test_the_app_and_tv_tests_show_their_answers_too(self):
        self.window.tried('play_video', 'seen')
        self.window.tried('tv_sound', 'not_working')
        tests = self.shown()[0]
        self.assertEqual(
            (tests['play_video'], tests['tv_sound'], tests['tv_picture']), ('done', 'failed', 'not_tested')
        )

    def test_an_answer_saved_elsewhere_shows_when_the_page_is_opened_again(self):
        finish_states.record_test(self.config, 'tv_picture', 'seen')
        self.assertEqual(self.shown()[0]['tv_picture'], 'not_tested')  # the page has not asked yet
        self.window.get('')
        self.assertEqual(self.shown()[0]['tv_picture'], 'done')


class PhoneStepTests(unittest.TestCase):
    """The phone page in the window: each app's step is short, with the address, its QR
    code and Show login; the terminal keeps its lines, command included."""

    def test_the_windows_step_has_buttons_where_the_terminal_has_a_command(self):
        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder}
            window = phone_guide.window_step(config, 'jellyfin', 'https://neko.example.ts.net:8442')
            terminal = phone_guide.instructions(config, 'jellyfin', 'https://neko.example.ts.net:8442', asks=False)
        self.assertEqual(window['address'], 'https://neko.example.ts.net:8442')
        self.assertEqual(window['login'], 'jellyfin')
        self.assertEqual(len(window['lines']), 2)
        self.assertNotIn('account-setup', json.dumps(window))
        self.assertNotIn('terminal', json.dumps(window))
        self.assertIn('account-setup.py show jellyfin', ' '.join(terminal))  # the terminal's own way stays

    def test_the_part_page_sends_the_windows_version_of_a_step(self):
        step = {
            'id': 'jellyfin', 'title': 'Jellyfin', 'lines': ['a', 'run  sudo python3 x/account-setup.py show jellyfin'],
            'window': {'lines': ['Install it.'], 'address': 'https://x:8442', 'login': 'jellyfin'},
        }  # fmt: skip
        with mock.patch.object(guided_setup, 'qr_image', return_value='data:image/svg+xml;base64,AAAA') as code:
            shown = guided_setup.window_step(step, False)
        code.assert_called_once_with('https://x:8442')
        self.assertEqual(
            shown,
            {
                'id': 'jellyfin', 'title': 'Jellyfin', 'lines': ['Install it.'], 'done': False,
                'address': 'https://x:8442', 'qr': 'data:image/svg+xml;base64,AAAA', 'login': 'jellyfin',
            },
        )  # fmt: skip
        # A step with nothing of its own for the window is listed as the terminal lists it.
        plain = guided_setup.window_step({'id': 'away', 'title': 'Away', 'lines': ['x']}, True)
        self.assertEqual(plain, {'id': 'away', 'title': 'Away', 'lines': ['x'], 'done': True})

    def test_show_login_is_answered_for_a_step_of_the_part(self):
        import account_store

        window = setup_gui.Window.__new__(setup_gui.Window)
        window.config, window._saved = {}, lambda: {}
        asked = {'page': {'form': 'part', 'steps': [{'id': 'jellyfin', 'login': 'jellyfin'}, {'id': 'away'}]}}
        with (
            mock.patch.object(setup_progress, 'pending_question', return_value=asked),
            mock.patch.object(setup_progress, 'last', return_value=None),
            mock.patch.object(account_store, 'get', return_value={'username': 'neko', 'password': 'p' * 12}),
            mock.patch.object(guided_setup, 'qr_image', return_value=''),
        ):
            self.assertEqual(window.login('jellyfin')[0], 200)
            self.assertEqual(window.login('immich')[0], 403)


class TunnelWindowTests(unittest.TestCase):
    def test_a_window_opened_through_the_ssh_tunnel_keeps_its_buttons(self):
        # No browser was opened on this PC, but the window was fetched through the tunnel:
        # setup stays for its Show login and Try again buttons.
        window = mock.Mock(opened=True)
        with (
            mock.patch.multiple(
                wizard,
                read_json=mock.Mock(return_value={}),
                state_file=mock.Mock(),
                first_checkup_now=mock.Mock(return_value=None),
                read_facts=mock.Mock(return_value=(None, None)),
                planned=mock.Mock(return_value=([],)),
                finishing_screen=mock.Mock(return_value=True),
                judge=mock.Mock(return_value={'outcome': 'ready'}),
                step_groups=mock.Mock(),
                window_finish_page=mock.Mock(return_value=None),
                keep_window_open=mock.Mock(return_value=None),
            ),
            mock.patch.object(wizard.setup_progress, 'has_window', return_value=False),
            mock.patch.object(wizard.setup_progress, 'event'),
        ):
            wizard.finish_once(
                0, Path('/x/my-config.json'), Path('/x/state'), lambda line='': None, window, ((), None), {}
            )
            wizard.keep_window_open.assert_called_once()


if __name__ == '__main__':
    unittest.main()
