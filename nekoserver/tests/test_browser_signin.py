"""The server's own browser is signed in to each app with the saved login."""

import json
import pwd
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import account_store
import browser_signin
from modules import desktop

USER = pwd.getpwuid(os.getuid())


class Clock:
    """Time that passes only when waited for."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Page:
    """A browser on an app's page: signed in once the right login was typed."""

    def __init__(self, password='right', signed_in=False, boxes_after=0, cookies=()):
        self.password = password
        self.signed_in = signed_in
        self.boxes_after = boxes_after  # how many looks until the sign-in boxes are there
        self.cookies = list(cookies)
        self.typed = {}
        self.sent = []

    def send(self, command, **parameters):
        self.sent.append((command, parameters))
        if command == 'WebDriver:ElementSendKeys':
            if parameters['text'] == browser_signin.ENTER:
                self.signed_in = self.typed.get('secret') == self.password
            else:
                self.typed[parameters['id']] = parameters['text']
        if command == 'WebDriver:GetCookies':
            return self.cookies
        if command == 'WebDriver:AddCookie':
            self.cookies = [parameters['cookie']]
        return None

    def script(self, body, *arguments):
        if body == browser_signin.FIELDS:
            if self.boxes_after > 0:
                self.boxes_after -= 1
                return None
            return [{'element-1': 'name'}, {'element-1': 'secret'}]
        if body == browser_signin.SEERR:
            self.signed_in = arguments[1] == self.password
            return self.signed_in
        return self.signed_in


class SignInTests(unittest.TestCase):
    def sign_in(self, page, app='sonarr', password='right'):
        clock = Clock()
        return browser_signin.sign_in(page, app, 8989, 'neko', password, clock=clock, sleep=clock.sleep)

    def test_the_login_is_typed_into_the_page_at_the_local_address(self):
        page = Page()
        self.assertEqual(self.sign_in(page), 'signed_in')
        self.assertEqual(page.sent[0], ('WebDriver:Navigate', {'url': 'http://127.0.0.1:8989/'}))
        self.assertEqual(page.typed, {'name': 'neko', 'secret': 'right'})

    def test_a_browser_already_signed_in_is_left_alone(self):
        page = Page(signed_in=True)
        self.assertEqual(self.sign_in(page), 'already')
        self.assertEqual(page.typed, {})

    def test_a_page_that_takes_a_while_to_show_its_boxes_is_waited_for(self):
        self.assertEqual(self.sign_in(Page(boxes_after=6)), 'signed_in')

    def test_a_refused_login_is_not_called_signed_in(self):
        with self.assertRaises(browser_signin.Refused) as raised:
            self.sign_in(Page(), password='wrong')
        self.assertIn('did not sign the browser in', str(raised.exception))
        self.assertNotIn('wrong', str(raised.exception))

    def test_an_app_that_never_shows_a_sign_in_page_is_said(self):
        with self.assertRaises(browser_signin.Refused) as raised:
            self.sign_in(Page(boxes_after=10_000))
        self.assertIn('no sign-in page', str(raised.exception))

    def test_seerr_is_signed_in_from_its_page_with_its_own_login(self):
        page = Page()
        self.assertEqual(self.sign_in(page, app='seerr'), 'signed_in')
        self.assertEqual(page.typed, {})
        with self.assertRaises(browser_signin.Refused):
            self.sign_in(Page(), app='seerr', password='wrong')

    def test_qbittorrents_cookie_is_kept_after_the_browser_closes(self):
        page = Page(cookies=[{'name': 'QBT_SID_8080', 'value': 'x', 'path': '/', 'domain': '127.0.0.1'}])
        self.sign_in(page, app='qbittorrent')
        self.assertGreater(page.cookies[0]['expiry'], 1_700_000_000)
        # An app whose cookie the app itself keeps is not touched.
        other = Page(cookies=[{'name': 'SonarrAuth', 'value': 'x'}])
        self.sign_in(other)
        self.assertNotIn('expiry', other.cookies[0])

    def test_every_app_with_a_login_has_its_signed_in_question(self):
        apps = {app for app in account_store.APPS if app != 'navidrome_listener'}
        self.assertEqual(apps, set(browser_signin.SIGNED_IN))


class MarionetteTests(unittest.TestCase):
    """The connection itself, against a stand-in that speaks Firefox's messages."""

    def serve(self, answers):
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        self.addCleanup(server.close)
        received = []

        def frame(value):
            body = json.dumps(value).encode()
            return str(len(body)).encode() + b':' + body

        def run():
            connection, _ = server.accept()
            with connection:
                connection.sendall(frame({'applicationType': 'gecko', 'marionetteProtocol': 3}))
                buffer = b''
                for answer in answers:
                    while b':' not in buffer:
                        buffer += connection.recv(4096)
                    size, buffer = buffer.split(b':', 1)
                    while len(buffer) < int(size):
                        buffer += connection.recv(4096)
                    message, buffer = json.loads(buffer[: int(size)]), buffer[int(size) :]
                    received.append(message)
                    reply = frame([1, message[1], *answer])
                    # In two pieces: an answer may arrive split anywhere.
                    connection.sendall(reply[:3])
                    connection.sendall(reply[3:])

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        return server.getsockname()[1], received

    def test_a_command_is_sent_and_its_value_read(self):
        port, received = self.serve([(None, {'value': True}), (None, {'sessionId': 'abc'})])
        browser = browser_signin.Marionette(port)
        self.addCleanup(browser.close)
        self.assertIs(browser.script('return true;', 'neko'), True)
        self.assertEqual(received[0], [0, 1, 'WebDriver:ExecuteScript', {'script': 'return true;', 'args': ['neko']}])
        self.assertEqual(browser.send('WebDriver:NewSession'), {'sessionId': 'abc'})

    def test_a_refusal_names_firefoxs_word_and_nothing_typed(self):
        port, _ = self.serve([({'error': 'no such element', 'message': 'secret-password in here'}, None)])
        browser = browser_signin.Marionette(port)
        self.addCleanup(browser.close)
        with self.assertRaises(browser_signin.Refused) as raised:
            browser.send('WebDriver:ElementClear', id='x')
        self.assertIn('no such element', str(raised.exception))
        self.assertNotIn('secret-password', str(raised.exception))

    def test_the_browser_runs_without_a_window_as_the_desktops_person(self):
        other = SimpleNamespace(pw_name='mary', pw_uid=USER.pw_uid + 1)
        argv = browser_signin.command('/usr/bin/firefox', other, Path('/home/mary'))
        self.assertEqual(argv[:4], ['runuser', '-u', 'mary', '--'])
        self.assertIn('HOME=/home/mary', argv)
        self.assertEqual(argv[-4:], ['/usr/bin/firefox', '--headless', '--marionette', '--no-remote'])

    def test_an_open_firefox_is_not_started_a_second_time(self):
        with (
            mock.patch.object(browser_signin, 'in_use', return_value=True),
            mock.patch('subprocess.Popen') as started,
            self.assertRaises(browser_signin.Refused) as raised,
        ):
            browser_signin.sign_in_all([], USER, Path('/tmp'), firefox='/usr/bin/firefox')
        self.assertEqual(str(raised.exception), 'Firefox is open')
        started.assert_not_called()


class DesktopStepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / 'ssd'
        self.config = {
            'data_mount': str(self.data),
            'accounts': {'enabled': True},
            'media': {'services': ['jellyfin', 'navidrome', 'sonarr']},
            'music': {'your_login': 'administrator'},
        }
        self.logins = {
            'jellyfin': {'username': 'neko', 'password': 'jelly-pass', 'state': 'verified'},
            'navidrome': {'username': 'neko', 'password': 'music-pass', 'state': 'verified'},
            'navidrome_listener': {'username': 'listener', 'password': 'listen-pass', 'state': 'verified'},
            'sonarr': {'username': 'neko', 'password': 'not-yet', 'state': 'needs_setup'},
        }
        self.log = []
        self.ctx = SimpleNamespace(config=self.config, log=self.log.append)
        patch = mock.patch.object(
            account_store,
            'get',
            lambda config, app, verified=False: (
                self.logins.get(app)
                if not verified or self.logins.get(app, {}).get('state') == 'verified'
                else None
            ),
        )
        patch.start()
        self.addCleanup(patch.stop)

    def step(self, sign_in_all):
        return desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=sign_in_all)

    def test_only_verified_logins_are_signed_in_and_the_result_is_kept_apart(self):
        asked = []

        def sign_in_all(logins, user, home, output):
            asked.extend(logins)
            return {'jellyfin': 'signed_in', 'navidrome': 'the app showed no sign-in page in time'}

        report = self.step(sign_in_all)
        self.assertEqual([login[0] for login in asked], ['jellyfin', 'navidrome'])  # Sonarr: not verified
        self.assertEqual(asked[0][1:], ('Jellyfin', 8096, 'neko', 'jelly-pass'))
        self.assertEqual(asked[1][4], 'music-pass')  # the person's own Navidrome login
        self.assertEqual(report['apps'], {'jellyfin': 'signed_in', 'navidrome': 'not_signed_in'})
        saved = (self.data / desktop.SIGNIN_REPORT).read_text()
        self.assertEqual(json.loads(saved), report)
        self.assertNotIn('pass', saved)
        self.assertIn('Browser sign-in: signed in on this PC to Jellyfin', self.log)

    def test_the_listener_is_used_where_it_is_the_persons_navidrome_login(self):
        self.config['music'] = {}
        asked = []
        self.step(lambda logins, user, home, output: asked.extend(logins) or {})
        self.assertEqual(asked[1][3:], ('listener', 'listen-pass'))

    def test_an_open_firefox_is_said_with_what_to_do_and_setup_goes_on(self):
        def sign_in_all(logins, user, home, output):
            raise browser_signin.Refused('Firefox is open')

        report = self.step(sign_in_all)
        self.assertEqual(set(report['apps'].values()), {'not_signed_in'})
        self.assertIn('Close Firefox and run  sudo bash install.sh  again', self.log[0])

    def test_nothing_is_done_with_saved_logins_switched_off(self):
        self.config['accounts'] = {'enabled': False}
        self.assertIsNone(self.step(lambda *a, **k: self.fail('not to be called')))


if __name__ == '__main__':
    unittest.main()
