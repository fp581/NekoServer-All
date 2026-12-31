"""The server's own browser is signed in to each app with the saved login."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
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
import finish_states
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
        page = Page()
        with self.assertRaises(browser_signin.Refused) as raised:
            self.sign_in(page, password='wrong')
        self.assertIn("didn't sign the browser in", str(raised.exception))
        self.assertNotIn('wrong', str(raised.exception))

    def test_an_app_that_never_shows_a_sign_in_page_is_said(self):
        page = Page(boxes_after=10_000)
        with self.assertRaises(browser_signin.Refused) as raised:
            self.sign_in(page)
        self.assertIn("didn't show a sign-in page", str(raised.exception))

    def test_seerr_is_signed_in_from_its_page_with_its_own_login(self):
        page = Page()
        self.assertEqual(self.sign_in(page, app='seerr'), 'signed_in')
        self.assertEqual(page.typed, {})
        refused = Page()
        with self.assertRaises(browser_signin.Refused):
            self.sign_in(refused, app='seerr', password='wrong')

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
        browser = browser_signin.Marionette(port, USER.pw_uid)
        self.addCleanup(browser.close)
        self.assertIs(browser.script('return true;', 'neko'), True)
        self.assertEqual(received[0], [0, 1, 'WebDriver:ExecuteScript', {'script': 'return true;', 'args': ['neko']}])
        self.assertEqual(browser.send('WebDriver:NewSession'), {'sessionId': 'abc'})

    def test_a_refusal_names_firefoxs_word_and_nothing_typed(self):
        port, _ = self.serve([({'error': 'no such element', 'message': 'secret-password in here'}, None)])
        browser = browser_signin.Marionette(port, USER.pw_uid)
        self.addCleanup(browser.close)
        with self.assertRaises(browser_signin.Refused) as raised:
            browser.send('WebDriver:ElementClear', id='x')
        self.assertIn('no such element', str(raised.exception))
        self.assertNotIn('secret-password', str(raised.exception))

    def test_nothing_is_read_from_a_port_another_account_holds(self):
        port, received = self.serve([(None, {'value': True})])
        with self.assertRaises(browser_signin.Refused) as raised:
            browser_signin.Marionette(port, USER.pw_uid + 1)
        self.assertIn('not the Firefox started', str(raised.exception))
        self.assertEqual(received, [])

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
                self.logins.get(app) if not verified or self.logins.get(app, {}).get('state') == 'verified' else None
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
        self.assertIn('Browser sign-in: signed in on this server to Jellyfin.', self.log)

    def test_the_listener_is_used_where_it_is_the_persons_navidrome_login(self):
        self.config['music'] = {}
        asked = []
        self.step(lambda logins, user, home, output: asked.extend(logins) or {})
        self.assertEqual(asked[1][3:], ('listener', 'listen-pass'))

    def test_an_open_firefox_is_said_with_what_to_do_and_setup_goes_on(self):
        def sign_in_all(logins, user, home, output):
            raise browser_signin.Refused('Firefox is open', code=browser_signin.FIREFOX_OPEN)

        report = self.step(sign_in_all)
        self.assertEqual(set(report['apps'].values()), {'not_signed_in'})
        # During setup Firefox is open (the setup window is in it); a job finishes it.
        self.assertIn('NekoServer does it by itself once Firefox has been closed for a minute', self.log[0])
        self.assertEqual(report['tries'], 0)  # nothing was tried

    def test_an_open_firefox_is_known_by_its_code_whatever_its_words(self):
        """Firefox open is a code beside the words, saved in the report: reworded, nothing
        is counted as a try and the finishing page still says it waits for Firefox."""

        def firefox_open(logins, user, home, output):
            raise browser_signin.Refused('Reworded: the browser is busy.', code=browser_signin.FIREFOX_OPEN)

        report = self.step(firefox_open)
        self.assertEqual(report['tries'], 0)
        self.assertEqual(set(report['reason_codes'].values()), {browser_signin.FIREFOX_OPEN})
        self.assertIn('NekoServer does it by itself once Firefox has been closed for a minute', self.log[0])
        self.assertEqual(
            finish_states.browser({'browser': report}, 'jellyfin')['reason'], 'browser_waits_for_firefox_closed'
        )

    def test_the_browser_says_firefox_is_open_by_its_code(self):
        with (
            mock.patch.object(browser_signin, 'find_firefox', return_value='/usr/bin/firefox'),
            mock.patch.object(browser_signin, 'in_use', return_value=True),
            self.assertRaises(browser_signin.Refused) as refused,
        ):
            browser_signin.sign_in_all([], mock.Mock(), Path('/home/x'))
        self.assertEqual(refused.exception.code, browser_signin.FIREFOX_OPEN)

    def test_the_report_says_which_apps_were_seen_signed_in_now_and_which_earlier(self):
        """An app carried over from an earlier run while Firefox was open was reported as
        signed in, as if seen now; the finishing page needs to tell the two apart."""
        report = self.step(lambda logins, user, home, output: {'jellyfin': 'already', 'navidrome': 'no page'})
        self.assertEqual((report['checked'], type(report['at'])), (['jellyfin'], float))

        def firefox_open(logins, user, home, output):
            raise browser_signin.Refused('Firefox is open', code=browser_signin.FIREFOX_OPEN)

        carried = self.step(firefox_open)
        self.assertEqual(carried['apps']['jellyfin'], 'signed_in')  # what the earlier run saw still stands
        self.assertEqual(carried['checked'], [])  # but nothing was looked at now

    def units(self):
        folder = self.data / 'units'
        folder.mkdir(parents=True, exist_ok=True)
        ran = []
        patches = (
            mock.patch.object(desktop, 'SYSTEMD_UNITS', folder),
            mock.patch('neko_common.SYSTEMD_UNITS', folder),
            mock.patch('modules._schedules.SYSTEMD_UNITS', folder),
            mock.patch('neko_common.TIMER_STAMPS', self.data / 'stamps'),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return folder, ran, lambda argv, **more: ran.append(argv) or mock.Mock(returncode=0, stdout='', stderr='')

    def test_a_job_finishes_it_once_firefox_is_closed_and_takes_itself_away(self):
        folder, ran, run = self.units()
        waiting = {'apps': {'jellyfin': 'not_signed_in'}, 'tries': 0}
        self.assertTrue(desktop.finish_later(self.config, waiting, self.log.append, run))
        service = (folder / desktop.SIGNIN_SERVICE).read_text()
        release = f'{self.data}/installer/releases/v{desktop.VERSION}'
        self.assertIn(
            f'ExecStart=/usr/bin/python3 -Es {release}/browser_signin.py run --config {release}/config.json', service
        )
        self.assertIn('OnBootSec=3min', (folder / desktop.SIGNIN_TIMER).read_text())
        self.assertIn(['systemctl', 'enable', '--now', 'nekoserver-browser-signin.timer'], ran)
        self.assertEqual(ran[-1], ['systemctl', 'reset-failed', desktop.SIGNIN_SERVICE])  # stopped at work: no failure
        # Every app signed in: the job is taken away.
        done = {'apps': {'jellyfin': 'signed_in'}, 'tries': 1}
        self.assertFalse(desktop.finish_later(self.config, done, self.log.append, run))
        self.assertEqual(list(folder.iterdir()), [])
        # An app that stays refused: the job stops after its tries, and says where the reason is.
        desktop.finish_later(self.config, waiting, self.log.append, run)
        stuck = {'apps': {'jellyfin': 'not_signed_in'}, 'tries': desktop.SIGNIN_TRIES}
        self.assertFalse(desktop.finish_later(self.config, stuck, self.log.append, run))
        self.assertEqual(list(folder.iterdir()), [])
        self.assertIn('still not signed in to every app after several tries', self.log[-1])

    def test_the_jobs_tries_are_counted_and_setup_starts_the_count_again(self):
        refused = lambda logins, user, home, output: {'jellyfin': 'the app showed no sign-in page in time'}
        first = desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=refused, from_setup=False)
        second = desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=refused, from_setup=False)
        self.assertEqual((first['tries'], second['tries']), (1, 2))
        again = desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=refused)
        self.assertEqual(again['tries'], 1)

    def test_the_job_waits_while_firefox_is_open_and_signs_in_once_it_is_closed(self):
        with (
            mock.patch('os.geteuid', return_value=0),
            mock.patch('neko_common.read_settings', return_value=self.config),
            mock.patch.object(desktop.tv, 'desktop_user', return_value=(USER, Path(USER.pw_dir))),
            mock.patch.object(desktop, 'sign_browser_in', return_value={'apps': {}}) as signed,
            mock.patch.object(desktop, 'finish_later') as later,
            mock.patch('builtins.print'),
        ):
            with (
                mock.patch.object(browser_signin, 'in_use', return_value=True),
                mock.patch.object(browser_signin, 'WATCH_SECONDS', 0),
                mock.patch.object(browser_signin, 'tell', return_value=True) as told,
            ):
                self.assertEqual(browser_signin.main(['run', '--config', 'x.json']), 0)
                # The person is asked on the desktop to close Firefox, once a day.
                self.assertEqual(told.call_args.args[1:], browser_signin.WAITING_SAID)
                self.assertEqual(browser_signin.main(['run', '--config', 'x.json']), 0)
                told.assert_called_once()
            signed.assert_not_called()
            later.assert_not_called()  # the job stays for the next look
            with mock.patch.object(browser_signin, 'in_use', return_value=False):
                self.assertEqual(browser_signin.main(['run', '--config', 'x.json']), 0)
            self.assertFalse(signed.call_args.kwargs['from_setup'])
            later.assert_called_once()

    def test_firefox_closed_for_a_minute_is_noticed_and_the_person_is_told_when_it_is_done(self):
        """While Firefox is open the job watches; it signs in once Firefox is closed, then says on
        the desktop that Firefox can be opened again."""
        looks = iter([True, True, True, False])
        clock = Clock()
        self.assertTrue(browser_signin.closed_within(USER, 60, lambda user: next(looks), clock, clock.sleep))
        self.assertEqual(clock.now, 3 * browser_signin.LOOK_EVERY)
        clock = Clock()
        self.assertFalse(browser_signin.closed_within(USER, 10, lambda user: True, clock, clock.sleep))
        self.assertLessEqual(clock.now, 10 + browser_signin.LOOK_EVERY)
        done = {'apps': {'jellyfin': 'signed_in'}}
        with (
            mock.patch('os.geteuid', return_value=0),
            mock.patch('neko_common.read_settings', return_value=self.config),
            mock.patch.object(desktop.tv, 'desktop_user', return_value=(USER, Path(USER.pw_dir))),
            mock.patch.object(desktop, 'sign_browser_in', return_value=done),
            mock.patch.object(desktop, 'finish_later', return_value=False),
            mock.patch.object(browser_signin, 'in_use', side_effect=[True, True, False]),
            mock.patch.object(browser_signin.time, 'sleep'),
            mock.patch.object(browser_signin, 'tell', return_value=True) as told,
            mock.patch('builtins.print'),
        ):
            self.assertEqual(browser_signin.main(['run', '--config', 'x.json']), 0)
        self.assertEqual([call.args[1:] for call in told.call_args_list], [browser_signin.WAITING_SAID])
        stamp = self.data / browser_signin.ASKED_STAMP
        self.assertTrue(stamp.is_file())
        # Whoever finishes the sign-in (the job, or setup run meanwhile) says so, once, to
        # the person who was asked; an app still not signed in, or nobody asked: nothing.
        said = []
        tell = lambda user, title, words: said.append((user.pw_name, title))
        waiting = {'user': USER.pw_name, 'apps': {'jellyfin': 'signed_in', 'seerr': 'not_signed_in'}}
        self.assertFalse(desktop.told_done(self.config, waiting, tell))
        signed = {'user': USER.pw_name, 'apps': {'jellyfin': 'signed_in'}}
        self.assertTrue(desktop.told_done(self.config, signed, tell))
        self.assertEqual(said, [(USER.pw_name, browser_signin.DONE_SAID[0])])
        self.assertFalse(stamp.exists())
        self.assertFalse(desktop.told_done(self.config, signed, tell))
        self.assertEqual(len(said), 1)
        self.assertIn('OnUnitInactiveSec=30s', desktop.signin_units(self.data, self.data)[desktop.SIGNIN_TIMER])

    def test_the_job_takes_itself_away_without_stopping_itself(self):
        """Finishing, the job removes its files and says Firefox can be opened again before it
        stops its own service, which ends it; it never shows as failed."""
        folder = self.data / 'units'
        folder.mkdir(parents=True)
        ran = []
        run = lambda argv, **how: ran.append(argv) or mock.Mock(returncode=0)
        waiting = {'user': USER.pw_name, 'apps': {'jellyfin': 'not_signed_in'}, 'tries': 1}
        done = {'user': USER.pw_name, 'apps': {'jellyfin': 'signed_in'}, 'tries': 2}
        stamp = self.data / browser_signin.ASKED_STAMP
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text('')
        with (
            mock.patch.object(desktop, 'SYSTEMD_UNITS', folder),
            mock.patch.object(desktop, 'check_units'),
            mock.patch.object(
                desktop, 'write_units', lambda units: [(folder / n).write_text(t) for n, t in units.items()]
            ),
            mock.patch.object(browser_signin, 'tell', return_value=True) as told,
        ):
            desktop.finish_later(self.config, waiting, self.log.append, run)
            self.assertEqual(len(list(folder.iterdir())), 2)
            ran.clear()
            self.assertFalse(desktop.finish_later(self.config, done, self.log.append, run, own_job=True))
        self.assertEqual(list(folder.iterdir()), [])
        self.assertNotIn(['systemctl', 'stop', desktop.SIGNIN_SERVICE], ran)
        self.assertEqual(ran[0], ['systemctl', 'disable', '--now', desktop.SIGNIN_TIMER])
        told.assert_called_once()  # said before anything is taken away
        self.assertEqual(told.call_args.args[1:], browser_signin.DONE_SAID)

    def test_setup_run_with_firefox_open_keeps_what_was_signed_in_before(self):
        """Setup run again while Firefox is open keeps the apps signed in before, so the person is
        not asked to close Firefox once more for nothing."""

        def signed(logins, user, home, output):
            return {app: 'signed_in' for app, *_ in logins}

        def firefox_open(logins, user, home, output):
            raise browser_signin.Refused('Firefox is open', code=browser_signin.FIREFOX_OPEN)

        first = desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=signed)
        self.assertNotIn('not_signed_in', first['apps'].values())
        again = desktop.sign_browser_in(self.ctx, USER, Path(USER.pw_dir), sign_in_all=firefox_open)
        self.assertEqual(again['apps'], first['apps'])
        self.assertEqual((again['reasons'], again['tries']), ({}, 0))
        # Another person's report says nothing about this one's browser.
        other = mock.Mock(pw_name='someone-else', pw_dir=USER.pw_dir, pw_uid=USER.pw_uid)
        theirs = desktop.sign_browser_in(self.ctx, other, Path(USER.pw_dir), sign_in_all=firefox_open)
        self.assertEqual(set(theirs['apps'].values()), {'not_signed_in'})

    def test_tries_that_start_firefox_stay_five_minutes_apart(self):
        """The job runs every half minute to notice Firefox being closed; an app that is
        down for a while must not use up its twelve tries in ten minutes."""
        report = self.data / desktop.SIGNIN_REPORT
        self.assertFalse(browser_signin.tried_lately(report))  # never tried
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({'apps': {'jellyfin': 'not_signed_in'}, 'tries': 2}))
        at = report.stat().st_mtime
        self.assertTrue(browser_signin.tried_lately(report, now=lambda: at + 60))
        self.assertFalse(browser_signin.tried_lately(report, now=lambda: at + browser_signin.TRY_EVERY))
        # Waiting for Firefox to be closed is no try: the sign-in follows at once.
        report.write_text(json.dumps({'apps': {'jellyfin': 'not_signed_in'}, 'tries': 0}))
        self.assertFalse(browser_signin.tried_lately(report, now=lambda: at + 1))
        # Every app signed in meanwhile (setup did it): nothing to wait for, the job ends itself.
        report.write_text(json.dumps({'apps': {'jellyfin': 'signed_in'}, 'tries': 1}))
        self.assertFalse(browser_signin.tried_lately(report, now=lambda: at + 1))
        report.write_text('not json')
        self.assertFalse(browser_signin.tried_lately(report, now=lambda: at + 1))

    def test_a_message_goes_to_the_persons_own_desktop_or_nowhere(self):
        ran = []

        def run(argv, **how):
            ran.append(argv)
            return mock.Mock(returncode=0)

        bus = mock.patch.object(browser_signin.Path, 'exists', return_value=True)
        with bus, mock.patch('os.geteuid', return_value=0):
            sent = browser_signin.tell(USER, 'Title', 'Words', run, lambda name: '/usr/bin/' + name)
            self.assertTrue(sent)
            argv = ran[0]
            self.assertEqual(argv[:4], ['runuser', '-u', USER.pw_name, '--'])
            self.assertIn(f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{USER.pw_uid}/bus', argv)
            self.assertEqual(argv[-2:], ['Title', 'Words'])
            self.assertIn('notify-send', argv)
            # No notify-send: the desktop's own message service is asked directly.
            browser_signin.tell(USER, 'Title', 'Words', run, lambda name: name == 'gdbus' and '/usr/bin/gdbus')
            self.assertIn('org.freedesktop.Notifications.Notify', ran[1])
            self.assertFalse(browser_signin.tell(USER, 'Title', 'Words', run, lambda name: None))
        # Nobody signed in to the desktop: nothing is run.
        with mock.patch.object(browser_signin.Path, 'exists', return_value=False):
            self.assertFalse(browser_signin.tell(USER, 'Title', 'Words', run, lambda name: '/usr/bin/' + name))
        self.assertEqual(len(ran), 2)

    def test_nothing_is_done_with_saved_logins_switched_off(self):
        self.config['accounts'] = {'enabled': False}
        self.assertIsNone(self.step(lambda *a, **k: self.fail('not to be called')))


if __name__ == '__main__':
    unittest.main()
