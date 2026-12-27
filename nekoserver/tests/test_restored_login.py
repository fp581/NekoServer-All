"""The apps drive lost, and setup brings Nextcloud back from its backup: its accounts are the
old ones, so the login setup made for it before that never fits. It is told by a mark in the
saved login (account_store.mark_restored), the old login is asked for first, and nothing
makes or changes an account."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import secrets
import sys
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
            mock.patch.object(account_store, 'restored_login', lambda app: listed),
            mock.patch.object(account_store, 'ask_login', lambda *a, **k: ('typed', OLD)),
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


if __name__ == '__main__':
    unittest.main()
