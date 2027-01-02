"""The app SSD replaced and setup run again, while the Music group's settings stay on a
drive of their own: new logins for Navidrome and Lidarr would be refused by the apps, and
connecting the apps would stop. An app whose settings are kept is never given a login it
does not know: its login comes from a list of app passwords
the recovery menu restored, or is typed; and "not verified" says what to do."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import json
import os
import secrets
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_setup  # noqa: E402
import account_store  # noqa: E402
import neko_common  # noqa: E402

# Made when the tests run: nothing that looks like a real password is written here.
KEPT = 'kept-' + secrets.token_hex(10)


class KeptSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        self.ssd = self.top / 'ssd'
        (self.ssd / 'appdata').mkdir(parents=True)
        self.drives = self.top / 'drives'
        patch = mock.patch.object(neko_common, 'EXTRA_MOUNTS', self.drives)
        patch.start()
        self.addCleanup(patch.stop)
        self.config = {
            'data_mount': str(self.ssd),
            'media_mount': str(self.top / 'media'),
            'accounts': {'enabled': True},
            'storage': {
                'data_ssd': {'uuid': 'new-ssd', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'hdd-1', 'fstype': 'ext4'},
                'd3': {'uuid': 'd3-1', 'fstype': 'ext4'},
            },
            'install': {'music': 'd3'},
            'media': {'services': ['navidrome', 'lidarr', 'jellyfin']},
        }
        self.kept = self.drives / 'd3' / 'nekoserver' / 'appdata'

    def keep(self, app):
        """The app's settings, kept on its own drive (not yet mounted at the SSD's place)."""
        (self.kept / app).mkdir(parents=True)
        (self.kept / app / 'navidrome.db').write_text('x')

    def test_an_app_whose_settings_are_kept_on_its_drive_has_data(self):
        self.assertTrue(account_store.fresh(self.config, 'navidrome'))
        self.keep('navidrome')
        self.assertFalse(account_store.fresh(self.config, 'navidrome'))
        self.assertFalse(account_store.fresh(self.config, 'navidrome_listener'))  # the same app
        # An app on the SSD looks at the SSD alone, as before.
        self.assertTrue(account_store.fresh(self.config, 'jellyfin'))
        (self.ssd / 'appdata/jellyfin').mkdir()
        (self.ssd / 'appdata/jellyfin/x').write_text('x')
        self.assertFalse(account_store.fresh(self.config, 'jellyfin'))

    def test_a_link_out_of_its_drive_is_refused(self):
        (self.drives / 'd3' / 'nekoserver').mkdir(parents=True)
        (self.drives / 'd3' / 'nekoserver' / 'appdata').symlink_to(self.top)
        with self.assertRaises(RuntimeError):
            account_store.fresh(self.config, 'navidrome')

    def store(self, apps=None):
        saved = {}
        stored = {'format': 1, 'mode': 'generate', 'apps': apps or {}}
        for name, stand_in in (('load', lambda config: stored), ('save', lambda config, value: saved.update(value))):
            patch = mock.patch.object(account_store, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        return saved

    def test_a_login_made_before_the_drive_was_seen_is_not_used(self):
        """The accounts page was answered (strong passwords made) before the storage step
        mounted the drive: by then Navidrome is known to have its own account."""
        saved = self.store()
        made = {'username': 'neko-admin', 'password': 'made-' + secrets.token_hex(8), 'state': 'planned',
                'allow_create': True, 'source': 'generate'}  # fmt: skip
        account_store.AHEAD.clear()
        account_store.AHEAD.update(mode='generate', apps={'navidrome': made}, others={})
        self.addCleanup(account_store.AHEAD.clear)
        self.keep('navidrome')
        typed = iter(['dana'])
        passwords = iter([KEPT, KEPT])
        said = []
        with mock.patch.object(account_store, 'restored_login', return_value=None):
            account_store.collect(
                self.config,
                ['navidrome'],
                prompt=lambda q='': next(typed),
                password_prompt=lambda q='': next(passwords),
                output=said.append,
            )
        entry = saved['apps']['navidrome']
        self.assertEqual((entry['username'], entry['password'], entry['allow_create']), ('dana', KEPT, False))
        self.assertIn('  This app already has data. Enter its current login. Setup does not reset it.', said)

    def test_a_login_question_can_be_left_for_later(self):
        """Its own button in the window, Ctrl+D in the terminal: the saved login stays, and the
        other apps are asked about all the same."""
        refused = {'username': 'ana', 'password': KEPT, 'state': 'needs_setup', 'allow_create': False}
        self.store({'jellyfin': dict(refused), 'sonarr': dict(refused)})
        asked = []

        def ask(key, prompt=None, choices=None, leave=False, **values):
            asked.append((key, leave, values['app']))
            raise EOFError

        with (
            mock.patch.object(account_store.questions, 'ask', ask),
            mock.patch.object(account_store, 'restored_login', return_value=None),
        ):
            account_store.collect(self.config, ['jellyfin', 'sonarr'], output=lambda line: None)
        self.assertEqual([(key, leave) for key, leave, _ in asked], [('login_retry', True)] * 2)
        for question in ('login_retry', 'login_from_list', 'login_restored'):
            self.assertEqual(
                account_store.questions.window(question, app='Jellyfin')['skip_label'], 'Leave this login for later'
            )

    def test_the_login_comes_from_a_password_list_the_recovery_menu_restored(self):
        restored = self.top / 'root' / 'nekoserver-passwords-20261112-1200' / 'secrets' / 'accounts'
        restored.mkdir(parents=True)
        listed = restored / 'credentials.json'
        entry = {'username': 'neko-admin', 'password': KEPT, 'state': 'verified', 'allow_create': False}
        listed.write_text(json.dumps({'format': 1, 'mode': 'generate', 'apps': {'navidrome': entry}}))
        os.chmod(listed, 0o600)
        with mock.patch.object(account_store, 'private'):
            found = account_store.restored_login('navidrome', root=self.top / 'root')
            self.assertEqual(found, ('neko-admin', KEPT))
            self.assertIsNone(account_store.restored_login('lidarr', root=self.top / 'root'))
        said = []
        with mock.patch.object(account_store, 'restored_login', return_value=('neko-admin', KEPT)):
            got = account_store.existing_login(self.config, 'navidrome', {}, None, None, said.append)
        self.assertEqual(got, ('neko-admin', KEPT))
        self.assertTrue(said[0].startswith('  Setup takes its login from the list of app passwords you restored'))
        self.assertFalse([line for line in said if KEPT in line], 'the password is never said')

    def test_a_restored_login_the_app_refused_is_not_used_again(self):
        """The saved login came from the restored list and the app refused it: choosing c
        asks for the login, instead of taking the same one from the list again."""
        saved = self.store()
        refused = {'username': 'neko-admin', 'password': KEPT, 'state': 'needs_setup', 'allow_create': False}
        value = {'format': 1, 'mode': 'generate', 'apps': {'navidrome': refused}}
        said = []
        with (
            mock.patch.object(account_store, 'restored_login', return_value=('neko-admin', KEPT)),
            mock.patch.object(account_store, 'ask_login', return_value=('dana', 'typed-' + KEPT)) as asked,
        ):
            account_store.correct_unverified(
                self.config, 'navidrome', refused, value, (lambda q='': 'c', None, said.append)
            )
        asked.assert_called_once()
        self.assertEqual((saved['apps']['navidrome']['username'], refused['password']), ('dana', 'typed-' + KEPT))
        self.assertTrue(any('delete that folder' in line for line in said))

    def test_without_one_it_says_where_a_backups_list_is_and_asks(self):
        asked = []

        def ask_login(*given, **named):
            asked.append(given)
            return 'dana', KEPT

        with (
            mock.patch.object(account_store, 'restored_login', return_value=None),
            mock.patch.object(account_store, 'password_lists', return_value=True),
            mock.patch.object(account_store, 'ask_login', side_effect=ask_login),
        ):
            said = []
            got = account_store.existing_login(self.config, 'lidarr', {}, None, None, said.append)
        self.assertEqual(got, ('dana', KEPT))
        self.assertEqual(said, [account_store.LIST_IN_BACKUP])
        self.assertIn('The list of app passwords', said[0])
        self.assertTrue(asked[0][1], 'asked as the login of an app that has its account')

    def test_a_list_in_a_backup_is_found_where_the_backups_keep_it(self):
        media = Path(self.config['media_mount'])
        self.assertFalse(account_store.password_lists(self.config))
        run = media / 'backups/password-lists/20261112T000000Z'
        run.mkdir(parents=True)
        (run / 'secrets.tar.cms').write_bytes(b'sealed')
        self.assertTrue(account_store.password_lists(self.config))
        # The recovery menu's own names: if they change there, this is told.
        source = (ROOT / 'recovery_wizard.py').read_text()
        for folder in account_store.PASSWORD_LIST_FOLDERS:
            self.assertIn(f"'{folder}'", source)
        self.assertIn("SEALED = 'secrets.tar.cms'", source)

    def test_an_app_that_stopped_answering_is_never_told_to_retype_its_login(self):
        """An account step that timed out part-way (HTTP 0, apps on a slow hard disk, say)
        is said as an app that stopped answering, never as "an account of its own"."""
        self.keep('navidrome')  # even where a kept login would be the usual advice
        entry = {'username': 'neko-admin', 'state': 'verified', 'allow_create': True}
        for code in (0, 502, 503):
            lines, pending = [], []
            with mock.patch.object(account_setup.store, 'update'):
                account_setup.not_verified(
                    self.config, 'navidrome', entry, account_setup.HTTPFailure(code), lines.append, pending
                )
            self.assertEqual(pending, ['navidrome'])
            self.assertIn('it stopped answering half way through', lines[0])
            self.assertIn('setup then tries its saved login again', lines[0])
            self.assertNotIn('an account of its own', lines[0])
            self.assertEqual('HTTP' in lines[0], bool(code))  # the answer's number, when there was an answer
        # An app that is running but answers with its own server error on every try is
        # said as that: its login is kept, and nobody is told it stopped answering.
        lines, pending = [], []
        with mock.patch.object(account_setup.store, 'update') as update:
            account_setup.not_verified(
                self.config, 'navidrome', entry, account_setup.HTTPFailure(500), lines.append, pending, broken=True
            )
        update.assert_called_once_with(self.config, 'navidrome', state='verified')
        self.assertIn('answers with a server error (HTTP 500) on every try', lines[0])
        self.assertNotIn('stopped answering', lines[0])
        # A login the app refused is still said as before.
        lines = []
        with mock.patch.object(account_setup.store, 'update'):
            account_setup.not_verified(
                self.config, 'navidrome', entry, account_setup.HTTPFailure(401), lines.append, []
            )
        self.assertIn('Choose c instead only if Navidrome administrator already had an account', lines[0])

    def test_a_server_error_only_on_the_last_try_is_an_app_still_starting(self):
        """An app that restarts during its step gives no answer twice, then a 500 while it
        starts its database: said as an app that stopped answering, never as broken."""
        entry = {'username': 'neko-admin', 'password': 'x', 'state': 'verified', 'allow_create': False}
        for tries, said in (
            ((0, 503, 500), 'it stopped answering half way through (HTTP 500: it may be starting again'),
            ((500, 500, 500), 'answers with a server error (HTTP 500) on every try'),
        ):
            failures = iter(account_setup.HTTPFailure(code) for code in tries)
            lines = []
            with (
                mock.patch.object(account_setup.store, 'get', return_value=entry),
                mock.patch.object(account_setup.store, 'update'),
                mock.patch.object(account_setup, 'one_check', side_effect=lambda *a, **k: next(failures)),
            ):
                self.assertEqual(account_setup.provision(self.config, ['jellyfin'], lines.append), ['jellyfin'])
            self.assertIn(said, lines[-1])

    def check_listener(self, answers):
        """The listener's step (its login saved and verified) with these sign-in answers of
        Navidrome: what is left, the lines said, the pauses, and the states saved."""
        entry = {'username': 'listener', 'password': 'x', 'state': 'verified', 'allow_create': False}
        answers, lines, pauses, failures = iter(answers), [], [], {}

        def step(*_):
            answer = next(answers)
            if answer is not None:
                raise answer

        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update') as update,
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup, 'account_step', side_effect=step),
            mock.patch.object(account_setup.time, 'sleep', pauses.append),
        ):
            left = account_setup.provision(
                self.config, ['navidrome_listener'], lines.append, mock.Mock(), failures=failures
            )
        return left, lines, pauses, [call.kwargs['state'] for call in update.call_args_list], failures

    def test_a_busy_app_is_asked_again_after_the_pause_it_names(self):
        """Navidrome takes 5 sign-ins in 20 seconds: one more is answered with 429, which
        refuses nothing."""
        left, lines, pauses, states, _ = self.check_listener(
            [account_setup.HTTPFailure(429, '7'), account_setup.HTTPFailure(429), None]
        )
        self.assertEqual((left, pauses, states), ([], [7, account_setup.BUSY_WAIT], ['verified']))
        self.assertIn('the app is busy. Setup waits 7 seconds, then tries again.', lines[1])
        self.assertIn('login details verified', lines[-1])

    def test_an_app_busy_on_every_try_is_said_as_busy(self):
        busy = [account_setup.HTTPFailure(429, '20') for _ in range(account_setup.TRIES)]
        left, lines, pauses, states, failures = self.check_listener(busy)
        self.assertEqual((left, pauses, states), (['navidrome_listener'], [20, 20], ['verified']))
        self.assertIn('the app is busy. It got too many sign-ins in a short time (HTTP 429)', lines[-1])
        self.assertIn('The saved login stays saved. You do not need to type it again.', lines[-1])
        self.assertIn('Run  sudo bash install.sh  again in a few minutes', lines[-1])
        self.assertNotIn('choose c', lines[-1])
        self.assertNotIn('an account of its own', lines[-1])
        # Nobody is sent to the app's page, or asked to type the login (left_for_later).
        self.assertFalse(account_setup.answered(failures['navidrome_listener']))

    def test_a_refused_login_is_not_waited_for(self):
        left, lines, pauses, states, _ = self.check_listener([account_setup.HTTPFailure(401)])
        self.assertEqual((left, pauses, states), (['navidrome_listener'], [], ['needs_setup']))
        self.assertIn('choose c when it asks about', lines[-1])

    def test_the_pause_of_a_busy_app_has_a_limit(self):
        for asked, seconds in (
            ('0', 1),
            ('20', 20),
            ('86400', account_setup.LONGEST_BUSY_WAIT),
            ('Tue, 29 Dec 2026 11:32:08 GMT', account_setup.BUSY_WAIT),
            (None, account_setup.BUSY_WAIT),
        ):
            with self.subTest(asked=asked):
                self.assertEqual(account_setup.busy_wait(account_setup.HTTPFailure(429, asked)), seconds)

    def test_the_pause_is_read_from_the_apps_answer(self):
        client = account_setup.Client('navidrome')
        for headers, asked in (({'Retry-After': '20'}, '20'), ({}, None)):
            answer = urllib.error.HTTPError(client.base, 429, 'Too Many Requests', headers, io.BytesIO())
            with (
                mock.patch.object(client.opener, 'open', side_effect=answer),
                self.assertRaises(account_setup.HTTPFailure) as failed,
            ):
                client.call(account_setup.NAVIDROME_LOGIN, 'POST', {})
            self.assertEqual((failed.exception.code, failed.exception.retry_after), (429, asked))

    def test_waiting_for_seerr_never_asks_the_internet(self):
        """Seerr's /api/v1/status asks GitHub first, so it hangs while the home internet is
        down; its public settings need nothing from outside."""
        client = mock.Mock()
        account_setup.wait('seerr', client)
        client.call.assert_called_once_with('/api/v1/settings/public', raw=True)

    def test_a_slow_app_keeps_the_state_of_its_login(self):
        """An app that did not answer in time, or that Docker could not show, refused
        nothing: a verified login stays verified, and only a refused one needs setup."""
        entry = {'username': 'neko-admin', 'state': 'verified', 'allow_create': False}
        slow = (
            account_setup.NotAnswering(0, 180),
            account_setup.HTTPFailure(503),
            account_setup.NotRunning('Local account setup command failed'),
            TimeoutError(),
        )
        for exc in slow:
            with mock.patch.object(account_setup.store, 'update') as update:
                account_setup.not_verified(self.config, 'jellyfin', entry, exc, lambda line: None, [])
            update.assert_called_once_with(self.config, 'jellyfin', state='verified')
        with mock.patch.object(account_setup.store, 'update') as update:
            account_setup.not_verified(
                self.config, 'jellyfin', entry, account_setup.HTTPFailure(401), lambda line: None, []
            )
        update.assert_called_once_with(self.config, 'jellyfin', state='needs_setup')

    def test_a_busy_music_check_after_the_listener_signed_in_refuses_nothing(self):
        import music_client

        entry = {'username': 'listener', 'password': 'x', 'state': 'verified', 'allow_create': False}
        with (
            mock.patch.object(account_setup.store, 'get', return_value={'username': 'neko-admin'}),
            mock.patch.object(account_setup, 'listener'),
            mock.patch.object(
                music_client, 'inspect', side_effect=RuntimeError('Music authentication or API check failed')
            ),
            self.assertRaises(account_setup.HTTPFailure) as raised,
        ):
            account_setup.account_step(self.config, 'navidrome_listener', None, entry, mock.Mock(), [])
        self.assertFalse(account_setup.answered(raised.exception))

    def test_a_login_that_waits_for_another_apps_slow_check_refuses_nothing(self):
        entry = {'username': 'listener', 'password': 'x', 'state': 'planned', 'allow_create': True}
        client = mock.Mock(call=mock.Mock(return_value={}))
        for app in ('navidrome_listener', 'seerr'):
            with (
                self.subTest(app=app),
                mock.patch.object(account_setup.store, 'get', return_value=None),
                self.assertRaises(account_setup.NotRunning) as raised,
            ):
                account_setup.account_step(self.config, app, client, entry, mock.Mock(), [])
            self.assertFalse(account_setup.answered(raised.exception))
            self.assertIn("administrator login is checked", str(raised.exception))

    def test_a_listener_navidrome_lacks_is_made_also_on_a_navidrome_with_data(self):
        """Logins switched on for a server whose Navidrome has data: the listener's entry
        is saved as an existing login (allow_create False), yet the account was never made."""
        entry = {'username': 'listener', 'password': KEPT, 'state': 'planned', 'allow_create': False}
        signed = {'username': 'listener', 'isAdmin': False, 'token': 't', 'id': 'u1'}
        client = mock.Mock()
        client.call.side_effect = [account_setup.HTTPFailure(401), signed]
        administrator = mock.Mock()
        administrator.call.side_effect = [[{'userName': 'neko-admin'}], [{'id': 1}], None, [{'id': 1}], None]
        with mock.patch.object(account_setup, 'navidrome'):
            self.assertEqual(account_setup.listener(client, entry, administrator, {}), signed)
        calls = [call.args[:2] for call in administrator.call.call_args_list]
        self.assertIn((account_setup.NAVIDROME_USERS, 'POST'), calls)
        self.assertIn((account_setup.NAVIDROME_USERS + 'u1/library/', 'PUT'), calls)

    def test_a_listener_made_on_a_try_that_failed_gets_its_libraries_on_the_next(self):
        # Made on a Navidrome with data (allow_create False), then giving it the libraries
        # failed: on the next try it signs in, and its libraries are given then.
        entry = {'username': 'listener', 'password': KEPT, 'state': 'planned', 'allow_create': False}
        signed = {'username': 'listener', 'isAdmin': False, 'token': 't', 'id': 'u1'}
        client = mock.Mock(call=mock.Mock(return_value=signed))
        administrator = mock.Mock(call=mock.Mock(side_effect=[[{'id': 1}], None]))
        with mock.patch.object(account_setup, 'navidrome'):
            self.assertEqual(account_setup.listener(client, entry, administrator, {}), signed)
        administrator.call.assert_called_with(account_setup.NAVIDROME_USERS + 'u1/library/', 'PUT', {'libraryIds': [1]})

    def test_only_a_container_docker_could_not_show_counts_as_not_running(self):
        """A failed `docker inspect` asked no app; a failed occ in Nextcloud (an unknown
        user, say) is Nextcloud's answer, so it is not taken for an app not running."""
        failed = mock.Mock(returncode=1, stdout='', stderr='')
        with mock.patch.object(account_setup.subprocess, 'run', return_value=failed):
            with self.assertRaises(account_setup.NotRunning):
                account_setup.docker(['inspect', 'abc'])
            with self.assertRaises(RuntimeError) as raised:
                account_setup.docker(['compose', 'exec', 'nextcloud', 'php', 'occ', 'user:info'])
        self.assertNotIsInstance(raised.exception, account_setup.NotRunning)

    def test_an_app_that_only_started_once_is_not_said_to_have_an_account(self):
        """Seerr's first account step failed (Jellyfin not verified yet), after Seerr had
        started and written its own files: it has no account, so the advice is to try
        again, never to type a login it has."""
        (self.ssd / 'appdata/seerr').mkdir()
        (self.ssd / 'appdata/seerr/settings.json').write_text('{}')
        made = {'username': 'neko-admin', 'allow_create': True}
        said = account_setup.what_to_do('seerr', made)
        self.assertNotIn('has an account of its own', said)
        self.assertIn('press Enter when it asks about Seerr administrator', said)

    def test_not_verified_says_what_to_do(self):
        self.keep('navidrome')
        typed = {'username': 'dana', 'allow_create': False}
        said = account_setup.what_to_do('navidrome', typed)
        self.assertIn('Navidrome administrator has an account of its own', said)
        self.assertIn('choose c when it asks', said)
        self.assertIn('The list of app passwords', said)
        made = {'username': 'neko-admin', 'allow_create': True}
        fresh = account_setup.what_to_do('jellyfin', made)
        self.assertIn('setup tries to create its account again', fresh)
        # The retry question says why the made login cannot work.
        saved = self.store({'navidrome': {**made, 'password': 'made-' + secrets.token_hex(8),
                                          'state': 'needs_setup', 'source': 'generate'}})  # fmt: skip
        lines = []
        account_store.collect(self.config, ['navidrome'], prompt=lambda q='': '', output=lines.append)
        self.assertIn('Type c only if it already had an account', ' '.join(lines))
        self.assertEqual(saved['apps']['navidrome']['state'], 'needs_setup')  # kept, never replaced unasked


class CutOffCheckTests(unittest.TestCase):
    def test_a_verified_login_stays_verified_when_its_check_is_cut_off(self):
        written = []
        with (
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup.store, 'update', lambda config, app, **kw: written.append(kw)),
            mock.patch.object(account_setup, 'account_step', side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            account_setup.one_check({}, 'jellyfin', {'state': 'verified'}, print, lambda app: mock.Mock())
        self.assertEqual(written, [])


if __name__ == '__main__':
    unittest.main()
