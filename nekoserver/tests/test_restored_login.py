"""The apps drive lost, and setup brings Nextcloud back from its backup: its accounts are the
old ones, so the login setup made for it before that never fits. It is told by a mark in the
saved login (account_store.mark_restored), the old login is asked for first, and nothing
makes or changes an account."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_setup  # noqa: E402
import account_store  # noqa: E402
import questions  # noqa: E402
from modules import accounts, nextcloud  # noqa: E402

NEW, OLD = 'new-' + secrets.token_hex(8), 'old-' + secrets.token_hex(8)


class Nextcloud:
    """A restored Nextcloud: only "ana" is there, with her old password."""

    def __init__(self, app, port=None):
        self.asked = []

    def call(self, endpoint, method='GET', payload=None, raw=False, headers=None):
        self.asked.append((method, endpoint))
        if endpoint == '/status.php':
            return {'installed': True, 'maintenance': False, 'needsDbUpgrade': False}
        return b''

    def close(self):
        pass


def occ(config, *args):
    if args[-1] != 'ana':
        # occ's "user not found": exit 1, so docker() raises.
        raise RuntimeError('an account command in Docker failed. Its output is not shown, as it may hold a login')
    return '{"user_id": "ana", "enabled": true, "groups": ["admin"]}'


class RestoredTests(unittest.TestCase):
    def setUp(self):
        made = {'username': 'neko-admin', 'password': NEW, 'state': 'planned', 'allow_create': True}
        self.stored = {'format': 1, 'mode': 'generate', 'apps': {'nextcloud': made}}
        self.config = {
            'data_mount': '/nonexistent/apps',
            'media_mount': '/nonexistent/media',
            'accounts': {'enabled': True},
        }
        self.said = []
        self.ctx = SimpleNamespace(config=self.config, apply=True, log=self.said.append)
        for target, name, value in (
            (account_store, 'load', lambda config: self.stored),
            (account_store, 'save', lambda config, value: None),
            (account_store, 'restored_login', lambda app: None),
            (account_setup, 'verify_project', lambda config, app, quarantined=False: 8088),
            (account_setup, 'nextcloud_occ', occ),
            (accounts.guided_setup, 'interactive', lambda ctx: True),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        lock = mock.patch.object(accounts, 'lock', mock.MagicMock())
        lock.start()
        self.addCleanup(lock.stop)
        real = account_setup.provision
        provision = mock.patch.object(
            account_setup, 'provision', lambda *a, **k: real(*a, **{'client_factory': Nextcloud, **k})
        )
        provision.start()
        self.addCleanup(provision.stop)

    def entry(self):
        return self.stored['apps']['nextcloud']

    def provision(self):
        return account_setup.provision(self.config, ['nextcloud'], output=self.said.append)

    def test_bringing_nextcloud_back_marks_its_saved_login(self):
        self.config['nextcloud'] = {'admin_user': 'neko-admin'}
        nextcloud.restore_pieces(self.ctx, self.config['nextcloud']).adopt('neko-admin')
        self.assertTrue(account_store.restored(self.entry()))

    def test_the_refused_login_is_said_as_a_restored_app(self):
        account_store.mark_restored(self.config, 'nextcloud')
        self.assertIs(self.entry()['allow_create'], False)
        self.assertEqual(self.provision(), ['nextcloud'])
        line = self.said[-1]
        self.assertIn('setup brought it back from its backup with the accounts it had then', line)
        self.assertIn('choose c when it asks about Nextcloud', line)
        for wrong in ('create its account', 'account command', 'press Enter'):
            self.assertNotIn(wrong, line)

    def test_the_old_login_is_asked_for_at_once_and_until_it_works(self):
        account_store.mark_restored(self.config, 'nextcloud')
        pending = self.provision()
        asked = []

        def ask(key, prompt=None, choices=None, **values):
            asked.append(key)
            return 'c'

        typed = iter([('anna', OLD), ('ana', OLD)])
        with (
            mock.patch.object(questions, 'ask', ask),
            mock.patch.object(account_store, 'ask_login', side_effect=lambda *a, **k: next(typed)),
            mock.patch.object(accounts.guided_setup, 'checkpoint', side_effect=AssertionError('sent to its page')),
        ):
            self.assertEqual(accounts.finish_pending(self.ctx, pending), [])
        self.assertEqual(asked, ['login_restored', 'login_restored'])
        self.assertEqual((self.entry()['username'], self.entry()['state']), ('ana', 'verified'))
        self.assertFalse(account_store.restored(self.entry()))

    def test_a_login_of_the_restored_list_is_offered_in_the_same_run(self):
        """The app's settings and the list of app passwords were restored before this run: the
        login of the list is offered as soon as the app refuses the saved one."""
        self.entry().update(allow_create=False)
        pending = self.provision()
        asked = []

        def ask(key, prompt=None, choices=None, **values):
            asked.append(key)
            return 'c'

        with (
            mock.patch.object(account_store, 'restored_login', return_value=('ana', OLD)),
            mock.patch.object(questions, 'ask', ask),
            mock.patch.object(accounts.guided_setup, 'checkpoint', side_effect=AssertionError('sent to its page')),
        ):
            self.assertEqual(accounts.finish_pending(self.ctx, pending), [])
        self.assertEqual(asked, ['login_from_list'])
        self.assertEqual((self.entry()['username'], self.entry()['state']), ('ana', 'verified'))

    def test_without_the_login_of_the_list_the_apps_page_is_offered_as_before(self):
        self.entry().update(allow_create=False)
        pending = self.provision()
        with (
            mock.patch.object(account_store, 'restored_login', return_value=('ana', OLD)),
            mock.patch.object(questions, 'ask', side_effect=['']),
            mock.patch.object(accounts.guided_setup, 'checkpoint', return_value=False) as page,
        ):
            self.assertEqual(accounts.finish_pending(self.ctx, pending), ['nextcloud'])
        page.assert_called_once()

    def test_left_for_later_it_stays_as_it_is(self):
        account_store.mark_restored(self.config, 'nextcloud')
        for answer in ('', EOFError):
            with mock.patch.object(questions, 'ask', side_effect=[answer]):
                self.assertEqual(accounts.finish_pending(self.ctx, ['nextcloud']), ['nextcloud'])
        with mock.patch.object(accounts.guided_setup, 'interactive', return_value=False):
            self.assertEqual(accounts.finish_pending(self.ctx, ['nextcloud']), ['nextcloud'])
        self.assertEqual((self.entry()['username'], self.entry()['allow_create']), ('neko-admin', False))

    def test_the_old_login_is_the_first_and_the_main_answer(self):
        for question in ('login_restored', 'login_from_list'):
            shown = questions.window(question, app='Nextcloud')
            self.assertEqual((shown['choices'][0]['answer'], shown['main']), ('c', 'c'))
            self.assertIn('Nextcloud', shown['title'])

    def asked_with(self, listed, **entry):
        """(the question asked, what was said, the login saved) when c is answered."""
        asked, said = [], []
        self.entry().update(state='needs_setup', **entry)

        def ask(key, prompt=None, choices=None, **values):
            asked.append(key)
            return 'c'

        with (
            mock.patch.object(account_store, 'restored_login', return_value=listed),
            mock.patch.object(account_store, 'ask_login', return_value=('typed', OLD)),
            mock.patch.object(questions, 'ask', ask),
        ):
            advice = account_setup.what_to_do('nextcloud', self.entry())
            account_store.ask_old_login(self.config, 'nextcloud', output=said.append)
        return asked, advice, said, self.entry()['username']

    def test_a_restored_list_with_the_login_is_offered_and_nothing_is_typed(self):
        for entry in ({'allow_create': False}, {'allow_create': True}, {'allow_create': False, 'restored': True}):
            with self.subTest(entry):
                self.entry().update(username='neko-admin', password=NEW)
                asked, advice, said, name = self.asked_with(('ana', OLD), **entry)
                self.assertEqual((asked, name), (['login_from_list'], 'ana'))
                self.assertIn('you do not need to type it', advice)
                self.assertFalse([line for line in said if 'create its account' in line])

    def test_without_a_list_or_with_the_refused_login_in_it_the_words_stay(self):
        for listed in (None, ('neko-admin', NEW)):
            with self.subTest(listed is None):
                self.entry().update(username='neko-admin', password=NEW)
                asked, advice, _, name = self.asked_with(listed, allow_create=False)
                self.assertEqual((asked, name), (['login_retry'], 'typed'))
                self.assertIn('type the login', advice)


class RealAdministratorTests(unittest.TestCase):
    """Everything was lost, and Nextcloud's old database put back by hand: the settings name
    the administrator the new setup made up, and Nextcloud has only the old accounts. The
    monthly check's test file, among others, follows the settings."""

    MADE_UP = 'neko_ca69ea7c1642'
    IMAGE = 'nextcloud:33-apache'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = {
            'data_mount': folder.name,
            'media_mount': folder.name + '/media',
            'accounts': {'enabled': True},
            'nextcloud': {'enabled': True, 'image': self.IMAGE, 'admin_user': self.MADE_UP},
        }
        compose = Path(folder.name) / 'compose/nextcloud'
        compose.mkdir(parents=True)
        self.manifest, self.managed = compose / 'compose.yaml', compose / 'managed.json'
        model = nextcloud.model(self.config, self.IMAGE)
        self.manifest.write_text(json.dumps(model))
        self.managed.write_text(
            json.dumps({'image': self.IMAGE, 'model': model, 'settings': nextcloud.settings(self.config, self.IMAGE)})
        )
        self.said, self.saved, self.asked = [], [], []
        self.ctx = SimpleNamespace(
            config=self.config,
            apply=True,
            log=self.said.append,
            persist_config=lambda: self.saved.append(self.named()),
        )

    def named(self):
        return self.config['nextcloud']['admin_user']

    def installed(self):
        return json.loads(self.managed.read_text())['settings']['admin_user']

    def take(self, login, listed, state='verified'):
        entry = {'username': login, 'password': OLD, 'state': state, 'allow_create': False}

        def accounts_of(base):
            self.asked.append(base)
            if isinstance(listed, Exception):
                raise listed
            return listed

        with (
            mock.patch.object(account_store, 'load', return_value={'apps': {'nextcloud': entry}}),
            mock.patch.object(nextcloud, 'listed_accounts', accounts_of),
        ):
            return nextcloud.take_real_administrator(self.ctx)

    def test_the_name_of_the_working_login_replaces_one_nextcloud_does_not_have(self):
        for login, real in (('ana', 'ana'), ('mary.smith', 'mary.smith'), ('ana', 'Ana')):
            with self.subTest(login=login, real=real):
                self.config['nextcloud']['admin_user'] = self.MADE_UP
                self.assertTrue(self.take(login, ['bob', real]))
                self.assertEqual((self.named(), self.installed(), self.saved[-1]), (real, real, real))
                self.assertIn(f'the name of your saved login in them: {real}', self.said[-1])
                # A name with a dot is one the settings take, so the next setup run goes on.
                nextcloud.options(self.config)

    def test_nothing_changes_unless_nextcloud_has_the_one_and_not_the_other(self):
        for login, listed, state in (
            ('ana', ['ana', self.MADE_UP], 'verified'),  # both are there: the settings' own is right
            ('ana', ['ana', self.MADE_UP.upper()], 'verified'),
            ('ana', ['bob'], 'verified'),
            ('ana', ['ana'], 'needs_setup'),  # a login that does not work proves nothing
            ('-ana', ['-ana'], 'verified'),  # occ would read it as an option
        ):
            with self.subTest(login=login, listed=listed, state=state):
                self.assertFalse(self.take(login, listed, state))
        self.assertEqual((self.named(), self.installed()), (self.MADE_UP, self.MADE_UP))
        self.assertEqual((self.saved, self.said), ([], []))

    def test_nextcloud_is_asked_only_when_the_names_differ(self):
        self.assertFalse(self.take(self.MADE_UP, ['ana']))
        self.assertEqual(self.asked, [])

    def test_an_upgrade_leaves_it_for_the_next_setup_run(self):
        """The release before may be put back, and it stops at a name that is not its own."""
        with mock.patch.object(nextcloud.neko_common, 'upgrade_unfinished', return_value=True):
            self.assertFalse(self.take('ana', ['ana']))
        self.assertEqual((self.named(), self.installed(), self.asked), (self.MADE_UP, self.MADE_UP, []))

    def test_a_nextcloud_that_does_not_answer_leaves_it_for_the_next_run(self):
        self.assertFalse(self.take('ana', RuntimeError('no answer')))
        self.assertEqual((self.named(), self.installed()), (self.MADE_UP, self.MADE_UP))
        self.assertEqual(self.said, [nextcloud.ADMIN_NOT_CHECKED])

    def test_the_next_setup_run_goes_on_and_leaves_the_container_as_it_is(self):
        self.take('ana', ['ana'])
        before = self.manifest.read_text()
        owned = json.loads(self.managed.read_text())
        nextcloud.brought_up_to_date(self.ctx, owned, self.IMAGE, (self.manifest, self.managed))
        self.assertEqual(self.manifest.read_text(), before)
        self.assertEqual(self.installed(), 'ana')

    def test_a_new_release_still_reaches_the_container_with_its_first_administrator(self):
        self.take('ana', ['ana'])
        owned = json.loads(self.managed.read_text())
        owned['model']['services']['redis'].pop('restart')  # as an earlier release had it
        nextcloud.brought_up_to_date(self.ctx, owned, self.IMAGE, (self.manifest, self.managed))
        services = json.loads(self.manifest.read_text())['services']
        self.assertEqual(services['redis']['restart'], 'unless-stopped')
        self.assertEqual(services['nextcloud']['environment']['NEXTCLOUD_ADMIN_USER'], self.MADE_UP)

    def test_the_accounts_step_does_it_once_the_login_works(self):
        for pending, done in (([], 1), (['nextcloud'], 0), (['immich'], 1)):
            with (
                self.subTest(pending=pending),
                mock.patch.multiple(
                    accounts,
                    verify_storage=mock.DEFAULT,
                    lock=mock.MagicMock(),
                    finish_pending=mock.Mock(return_value=pending),
                    where_saved=mock.Mock(return_value=[]),
                ),
                mock.patch.object(account_store, 'selected', return_value=['immich', 'nextcloud']),
                mock.patch.object(account_setup, 'provision', return_value=pending),
                mock.patch.object(account_setup, 'immich_waits_for_its_photos', return_value=False),
                mock.patch.object(nextcloud, 'take_real_administrator') as take,
            ):
                accounts.run(self.ctx)
            self.assertEqual(take.call_count, done)


if __name__ == '__main__':
    unittest.main()
