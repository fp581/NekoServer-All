"""The accounts page and the backups page come before the one approval: nothing is asked
after "Install selected apps" but what needs the running server. The dashboard PIN and the shared folders' password are on the accounts page,
made for you or typed, and the steps after the approval take them without asking."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_store  # noqa: E402
import drive_table  # noqa: E402
import setup_progress  # noqa: E402
from modules import storage  # noqa: E402


ORIGINAL_OTHERS_WANTED = account_store.others_wanted


def settings(folder, **more):
    return {
        'data_mount': folder,
        'accounts': {'enabled': True},
        'media_apps': {'photos': True, 'movies': False, 'music': False},
        'photos': {'deploy_immich': True},
        'nextcloud': {'enabled': False},
        **more,
    }


def setUpModule():
    """These tests are about the logins, the PIN and the shared folders' password. Whether
    the backup password is asked too depends on a key file of the machine they run on (a
    set-up server has one, a build machine has none), so it has its own tests (test_asked_before_approval)."""
    patch = mock.patch.object(account_store, 'backup_wanted', return_value=False)
    patch.start()
    unittest.addModuleCleanup(patch.stop)


class AheadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.addCleanup(account_store.AHEAD.clear)
        self.said = []
        wanted = mock.patch.object(account_store, 'others_wanted', return_value=['dashboard_pin', 'shared_folders'])
        wanted.start()
        self.addCleanup(wanted.stop)

    def test_made_for_you_the_logins_pin_and_shared_folders_password_are_kept_for_the_run(self):
        config = settings(self.folder)
        typed = iter(['1'])
        account_store.ask_ahead(
            config, lambda q='': next(typed), mock.Mock(side_effect=AssertionError), self.said.append
        )
        self.assertEqual(account_store.AHEAD['mode'], 'generate')
        self.assertEqual(sorted(account_store.AHEAD['apps']), ['immich'])
        pin = account_store.AHEAD['others']['dashboard_pin']
        self.assertRegex(pin, r'^\d{8}$')
        self.assertEqual(len(account_store.AHEAD['others']['shared_folders']), 32)
        # Nothing was written: the app drive is not open yet.
        self.assertFalse((Path(self.folder) / 'secrets').exists())
        self.assertFalse(any(pin in line for line in self.said))  # never said

    def test_enter_alone_takes_the_recommended_passwords_made_for_you(self):
        # Enter alone takes the recommended answer here, as at every other question.
        typed = iter([''])
        account_store.ask_ahead(
            settings(self.folder), lambda q='': next(typed), mock.Mock(side_effect=AssertionError), self.said.append
        )
        self.assertEqual(account_store.AHEAD['mode'], 'generate')
        self.assertNotIn('Type 1 or 2.', self.said)

    def test_the_music_listener_may_not_take_the_administrator_typed_just_before(self):
        config = {**settings(self.folder), 'media': {'services': ['navidrome']}}
        config['media_apps'] = {'photos': False, 'movies': False, 'music': True}
        answers = iter(['2', 'mary', 'mary', 'listener'])
        secrets_typed = iter(['p' * 12] * 6 + ['', '', 's' * 14, 's' * 14])
        account_store.ask_ahead(config, lambda q='': next(answers), lambda q='': next(secrets_typed), self.said.append)
        self.assertEqual(account_store.AHEAD['apps']['navidrome']['username'], 'mary')
        self.assertEqual(account_store.AHEAD['apps']['navidrome_listener']['username'], 'listener')
        self.assertIn('The music listener needs a different username from the Navidrome administrator.', self.said)

    def test_typed_ones_are_checked_and_a_pin_may_be_left_out(self):
        config = settings(self.folder)
        answers = iter(['2', 'neko@example.org'])
        secrets_typed = iter(['p' * 12, 'p' * 12, '', '', 's' * 14, 's' * 14])
        account_store.ask_ahead(config, lambda q='': next(answers), lambda q='': next(secrets_typed), self.said.append)
        self.assertEqual(account_store.AHEAD['apps']['immich']['username'], 'neko@example.org')
        self.assertEqual(account_store.AHEAD['others'], {'dashboard_pin': '', 'shared_folders': 's' * 14})
        with self.assertRaisesRegex(ValueError, '6 to 8 digits'):
            account_store.validate_other('dashboard_pin', '12ab')
        with self.assertRaisesRegex(ValueError, '12 to 128'):
            account_store.validate_other('shared_folders', 'short')

    def test_a_pin_anyone_tries_first_is_refused_when_chosen(self):
        for easy in ('123456', '98765432', '000000', '121212', '12341234', '1212121'):
            self.assertTrue(account_store.easy_pin(easy), easy)
        for fine in ('583920', '246813', '12345670', '135790'):
            self.assertFalse(account_store.easy_pin(fine), fine)
        typed = iter(['123456', '123456', '583920', '583920'])
        got = account_store.asked_other('dashboard_pin', 'custom', lambda q='': next(typed), self.said.append)
        self.assertEqual(got, '583920')
        self.assertIn(account_store.EASY_PIN, self.said)
        # One already saved still reads as a valid store entry.
        account_store.validate_other('dashboard_pin', '123456')

    def test_three_wrong_tries_are_said_and_left_for_later(self):
        typed = iter(['1234', '1234'] * 3)
        got = account_store.asked_other('dashboard_pin', 'custom', lambda q='': next(typed), self.said.append)
        self.assertEqual(got, '')
        self.assertIn('  Dashboard PIN: not set for now. Run setup again to choose one.', self.said)

    def test_a_login_the_app_has_already_is_told_its_own_limits(self):
        with self.assertRaisesRegex(ValueError, 'A password has 1 to 128 characters'):
            account_store.validate_login('jellyfin', 'mary', '', existing=True)
        with self.assertRaisesRegex(ValueError, 'A password has 12 to 128 characters'):
            account_store.validate_login('jellyfin', 'mary', 'short', existing=False)

    def test_a_samba_tool_that_hangs_still_lets_the_page_ask(self):
        import subprocess

        hung = subprocess.TimeoutExpired(['pdbedit'], 15)
        with (
            mock.patch.object(account_store.Path, 'exists', return_value=True),  # a PIN is set already
            mock.patch('shutil.which', return_value='/usr/bin/pdbedit'),
            mock.patch('subprocess.run', side_effect=hung),
        ):
            wanted = ORIGINAL_OTHERS_WANTED(self.sharing(photos=True))
        self.assertEqual(wanted, ['shared_folders'])

    def sharing(self, **groups):
        """The settings of a new server, its media groups as chosen on setup's first page."""
        config = json.loads((ROOT / 'config.json').read_text())
        config['media_mount'] = self.folder
        config['media_apps'] = {'photos': False, 'movies': False, 'music': False, **groups}
        return config

    def test_no_shared_folders_password_is_asked_where_nothing_is_shared(self):
        """A server with nothing to share (only Nextcloud chosen) is not asked for a shared
        folders password, which no step would use."""
        no_pdbedit = mock.patch('shutil.which', return_value=None)
        pin_set = mock.patch.object(account_store.Path, 'exists', return_value=True)
        with no_pdbedit, pin_set:
            self.assertEqual(ORIGINAL_OTHERS_WANTED(self.sharing()), [])
            for group in ('photos', 'movies', 'music'):
                with self.subTest(group):
                    self.assertEqual(ORIGINAL_OTHERS_WANTED(self.sharing(**{group: True})), ['shared_folders'])

    def test_the_page_has_a_row_for_each_secret_with_no_user_name(self):
        with account_store.accounts_page(settings(self.folder), ['immich'], ['dashboard_pin', 'shared_folders']):
            page = setup_progress.page_shown()
        rows = {row['id']: row for row in page['apps']}
        self.assertTrue(rows['dashboard_pin']['secret_only'] and rows['dashboard_pin']['pin'])
        self.assertTrue(rows['shared_folders']['secret_only'])
        self.assertIn('pass:dashboard_pin', page['fields'])

    def test_after_the_approval_the_store_takes_them_and_nothing_is_asked(self):
        config = settings(self.folder)
        account_store.AHEAD.update(
            mode='generate',
            apps={'immich': {'username': 'neko_1@server.invalid', 'password': 'x' * 32, 'state': 'planned',
                             'allow_create': True, 'source': 'generate'}},
            others={'dashboard_pin': '12345678', 'shared_folders': 'y' * 20},
        )  # fmt: skip
        never = mock.Mock(side_effect=AssertionError('asked'))
        with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
            account_store.collect(config, ['immich'], never, never, self.said.append)
            stored = account_store.load(config)
            self.assertEqual(stored['apps']['immich']['username'], 'neko_1@server.invalid')
            self.assertEqual(stored['others']['dashboard_pin'], '12345678')
            # Show login reads a secret like an app's login.
            self.assertEqual(account_store.get(config, 'shared_folders')['password'], 'y' * 20)
            account_store.AHEAD.clear()
            self.assertEqual(account_store.other(config, 'dashboard_pin'), '12345678')

    def test_a_login_the_apps_drive_already_has_is_said_to_stay_in_use(self):
        """Linux installed again, the apps drive kept: the accounts page made new logins before
        that drive was open. The saved ones stay, and setup says so."""
        config = settings(self.folder)
        entry = {'state': 'verified', 'allow_create': False, 'source': 'generate'}
        saved = {**entry, 'username': 'neko_old@server.invalid', 'password': 'o' * 32}
        new = {**entry, 'username': 'neko_new@server.invalid', 'password': 'n' * 32}
        never = mock.Mock(side_effect=AssertionError('asked'))
        with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
            account_store.save(config, {'format': 1, 'mode': 'generate', 'apps': {'immich': saved}})
            account_store.AHEAD.update(mode='generate', apps={'immich': new}, others={})
            account_store.collect(config, ['immich'], never, never, self.said.append)
            self.assertEqual(account_store.load(config)['apps']['immich']['username'], saved['username'])
            self.assertEqual(len(self.said), 1)
            self.assertIn('already has a saved login for Immich administrator', self.said[0])
            # The step run again after it saved this run's own logins: nothing was replaced.
            account_store.AHEAD['apps'] = {'immich': dict(saved)}
            account_store.collect(config, ['immich'], never, never, self.said.append)
        self.assertEqual(len(self.said), 1)

    def test_the_accounts_page_does_not_say_a_login_is_created(self):
        account_store.ask_ahead(
            settings(self.folder), prompt=lambda q='': '1', password_prompt=mock.Mock(), output=self.said.append
        )
        made = next(line for line in self.said if 'with a strong password' in line)
        self.assertTrue(made.startswith('  New login: username '))

    def test_a_pin_asked_again_and_left_empty_is_no_longer_shown(self):
        """With the PIN file removed to choose a new PIN (DASHBOARD.md) and the new one left
        empty, the dashboard has no PIN, and "Show login" no longer shows the old one."""
        config = settings(self.folder)
        never = mock.Mock(side_effect=AssertionError('asked'))
        with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
            account_store.AHEAD.update(mode='custom', apps={}, others={'dashboard_pin': '11112222'})
            account_store.collect(config, [], never, never, self.said.append)
            self.assertEqual(account_store.load(config)['others'], {'dashboard_pin': '11112222'})
            account_store.AHEAD.update(mode='custom', apps={}, others={'dashboard_pin': ''})
            account_store.collect(config, [], never, never, self.said.append)
            self.assertEqual(account_store.load(config)['others'], {})
            account_store.AHEAD.clear()
            self.assertIsNone(account_store.get(config, 'dashboard_pin'))

    def test_a_server_whose_apps_have_logins_asks_nothing(self):
        config = settings(self.folder)
        stored = {'format': 1, 'mode': 'generate', 'apps': {'immich': {}}, 'others': {}}
        with (
            mock.patch.object(account_store, 'load', return_value=stored),
            mock.patch.object(account_store, 'others_wanted', return_value=[]),
        ):
            account_store.ask_ahead(config, mock.Mock(side_effect=AssertionError('asked')))
        self.assertEqual(account_store.AHEAD, {})


class SharesOfAnotherAccountTests(unittest.TestCase):
    """The shared folders can belong to another account than the person who runs setup
    (a second administrator, or "samba_user" in the settings). Samba is asked about that
    account, so no run makes a new password and "Show login" shows the one Samba has."""

    def setUp(self):
        self.addCleanup(account_store.AHEAD.clear)
        asked = []

        def pdbedit(argv, **_):
            asked.append(argv[-1])
            return SimpleNamespace(stdout='bob:1001:Bob\n' if argv[-1] == 'bob' else '', returncode=0)

        self.asked = asked
        for patch in (
            mock.patch.object(account_store.Path, 'exists', return_value=True),  # a PIN is set already
            mock.patch('shutil.which', return_value='/usr/bin/pdbedit'),
            mock.patch('subprocess.run', side_effect=pdbedit),
            mock.patch.dict('os.environ', {'SUDO_USER': 'alice'}),
            # A server with a folder to share (the shares themselves are not these tests' matter).
            mock.patch('modules.samba.anything_to_share', return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_account_named_in_the_settings_is_the_one_samba_is_asked_about(self):
        wanted = ORIGINAL_OTHERS_WANTED({'networking': {'samba_user': 'bob'}})
        self.assertEqual(self.asked, ['bob'])
        self.assertEqual(wanted, [])

    def test_the_account_the_shares_already_have_is_kept_for_a_second_administrator(self):
        from modules import samba

        with mock.patch.object(samba, 'previous_account', return_value='bob'):
            wanted = ORIGINAL_OTHERS_WANTED({'networking': {'samba_user': 'auto'}})
        self.assertEqual((self.asked, wanted), (['bob'], []))

    def test_no_new_password_is_made_over_the_one_the_shares_have(self):
        stored = {'format': 1, 'mode': 'generate', 'apps': {'immich': {}}, 'others': {'shared_folders': 'k' * 32}}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(account_store, 'load', return_value=stored):
            config = settings(folder, networking={'samba_user': 'bob'})
            account_store.ask_ahead(config, mock.Mock(side_effect=AssertionError('asked')), output=lambda line: None)
        self.assertEqual(account_store.AHEAD, {})

    def test_shares_with_no_account_yet_are_the_person_who_ran_sudo(self):
        from modules import samba

        with mock.patch.object(samba, 'previous_account', return_value=None):
            wanted = ORIGINAL_OTHERS_WANTED({})
        self.assertEqual((self.asked, wanted), (['alice'], ['shared_folders']))


class StepsTakeThemTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(account_store.AHEAD.clear)

    def test_the_dashboard_sets_the_pin_chosen_ahead_without_asking(self):
        from modules import dashboard

        account_store.AHEAD.update(others={'dashboard_pin': '24681357'})
        with (
            mock.patch.object(dashboard, 'CONTROL_CONFIG', Path(tempfile.mkdtemp())),
            mock.patch.object(dashboard, 'save_pin', return_value=True) as saved,
            mock.patch.object(dashboard.setup_progress, 'password_page', side_effect=AssertionError('asked')),
        ):
            self.assertTrue(dashboard.choose_pin(Path('/x/runtime'), lambda line: None))
        saved.assert_called_once_with(Path('/x/runtime'), mock.ANY, '24681357')

    def test_samba_takes_the_password_chosen_ahead(self):
        from modules import samba

        account_store.AHEAD.update(others={'shared_folders': 'z' * 16})
        ran = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout='', stderr=''))
        with mock.patch('guided_setup.new_password', side_effect=AssertionError('asked')):
            self.assertTrue(samba.samba_password('neko', ran))
        self.assertEqual(ran.call_args.kwargs['input'], 'z' * 16 + '\n' + 'z' * 16 + '\n')

    def test_backup_times_chosen_ahead_are_not_asked_again(self):
        self.addCleanup(drive_table.TIMES_AHEAD.clear)
        drive_table.TIMES_AHEAD.update(asked=True)
        with tempfile.TemporaryDirectory() as folder:
            context = SimpleNamespace(config={'data_mount': folder}, log=mock.Mock(), plan=None)
            with mock.patch('guided_setup.choose_backup_times', side_effect=AssertionError('asked')):
                storage.choose_backup_times(context)
            kept = json.loads(next(Path(folder).rglob('*.json')).read_text())
        self.assertIn('backup_times', kept)

    def test_the_backups_answers_are_carried_through_the_approval(self):
        before = {'backup_times': None, 'app_backup': {'keep_snapshots': 7}}
        after = {
            'backup_times': {'daily': '23:00'},
            'backup_counts_reviewed': True,
            'app_backup': {'keep_snapshots': 3},
        }
        changes = storage.section_changes(before, after)
        self.assertEqual(changes['backup_times'], {'daily': '23:00'})
        self.assertIs(changes['backup_counts_reviewed'], True)
        self.assertEqual(changes['app_backup'], ({'keep_snapshots': 3}, []))


if __name__ == '__main__':
    unittest.main()
