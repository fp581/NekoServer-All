"""What an older release makes of the files this one writes in an upgrade, asked of that
release's own code (older_releases.py). A new app, login or service that an older release
stops at fails here, before a failed upgrade finds it on someone's server."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_store  # noqa: E402
import older_releases  # noqa: E402
import upgrade  # noqa: E402

READS_THE_LOGINS = """
import account_store
account_store.check_store(value)
answer = sorted(value['apps'])
"""
REFUSES_THE_APPS = """
import account_store
answer = []
for app, entry in value['apps'].items():
    try:
        account_store.check_store({**value, 'apps': {app: entry}})
    except ValueError:
        answer.append(app)
"""
# The way back's first act: the services the newer release added are removed (added_units).
REMOVES_THE_SERVICES = """
import tempfile, types
from pathlib import Path
import upgrade
units = Path(tempfile.mkdtemp())
for name, text in value['units'].items():
    (units / name).write_text(text)
def run(argv, **_):
    return types.SimpleNamespace(returncode=int('is-active' in argv), stdout='', stderr='')
upgrade.added_units(set(value['before']), units, run)
answer = sorted(p.name for p in units.iterdir())
"""

# 1.2.5 and 1.2.8 remove no folder watch. This one stays, and does nothing: the service it
# would start is removed.
STAYS = 'nekoserver-streaming-sync.path'


def every_login():
    """A store as setup leaves it, with every app and every server secret there is."""
    apps = {}
    for app in account_store.APPS:
        username, password = account_store.generate(app)
        apps[app] = {
            'username': username,
            'password': password,
            'state': 'verified',
            'allow_create': False,
            'source': 'generate',
            'restored': True,
        }
    others = {key: account_store.generate_other(key) for key in account_store.OTHERS}
    return {'format': 1, 'mode': 'generate', 'apps': apps, 'others': others}


class SavedLoginsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = {'data_mount': folder.name}
        self.store = Path(folder.name) / 'secrets/accounts'
        for check in ('check_parent', 'private'):
            patch = mock.patch.object(account_store, check)
            patch.start()
            self.addCleanup(patch.stop)

    def saved(self, name):
        return json.loads((self.store / name).read_text())

    def test_every_older_release_reads_the_logins_this_one_saves(self):
        account_store.save(self.config, every_login())
        store = self.saved(account_store.CREDENTIALS)
        for tag in older_releases.supported():
            with self.subTest(tag):
                self.assertEqual(older_releases.ask(tag, READS_THE_LOGINS, store), sorted(store['apps']))

    def test_the_newer_apps_are_the_ones_an_older_release_refuses(self):
        answers = [older_releases.ask(tag, REFUSES_THE_APPS, every_login()) for tag in older_releases.supported()]
        self.assertEqual(set().union(*answers), account_store.NEWER_APPS)

    def test_a_newer_apps_login_is_like_any_other_to_its_users(self):
        everything = every_login()
        account_store.save(self.config, everything)
        self.assertEqual(account_store.load(self.config), everything)
        account_store.update(self.config, 'bazarr', state='needs_setup')
        self.assertEqual(account_store.get(self.config, 'bazarr')['state'], 'needs_setup')
        listed = (self.store / 'APP-CREDENTIALS.txt').read_text()
        self.assertIn(everything['apps']['bazarr']['username'], listed)
        for name in (account_store.CREDENTIALS, account_store.NEWER_LOGINS):
            self.assertEqual((self.store / name).stat().st_mode & 0o777, 0o600)

    def test_an_older_release_put_back_leaves_the_newer_logins_for_the_next_upgrade(self):
        everything = every_login()
        account_store.save(self.config, everything)
        older = self.saved(account_store.CREDENTIALS)
        older['apps']['sonarr']['state'] = 'started'  # as its own setup saves it again
        (self.store / account_store.CREDENTIALS).write_text(json.dumps(older))
        self.assertEqual(account_store.get(self.config, 'bazarr'), everything['apps']['bazarr'])
        self.assertEqual(account_store.get(self.config, 'sonarr')['state'], 'started')

    def test_a_newer_login_found_in_the_store_moves_out_of_it(self):
        """The project's own test servers have it there (2.0.0-rc.14 before its release)."""
        everything = every_login()
        account_store.save(self.config, {**everything, 'apps': {}})
        (self.store / account_store.CREDENTIALS).write_text(json.dumps(everything))
        account_store.save(self.config, account_store.load(self.config))
        self.assertNotIn('bazarr', self.saved(account_store.CREDENTIALS)['apps'])
        self.assertEqual(account_store.load(self.config), everything)

    def test_a_restored_list_of_app_passwords_has_the_newer_logins_too(self):
        everything = every_login()
        root = self.store / 'root'
        self.config['data_mount'] = str(root / 'nekoserver-passwords-20261227-1200')
        account_store.save(self.config, everything)
        for app in ('bazarr', 'jellyfin'):
            entry = everything['apps'][app]
            self.assertEqual(account_store.restored_login(app, root), (entry['username'], entry['password']))


class ServicesTests(unittest.TestCase):
    def test_every_older_release_removes_each_service_it_does_not_have(self):
        """Its way back switches off and removes what this release added, and only that."""
        units = {unit.name: unit.read_text() for unit in upgrade.installed_units(ROOT / 'tests/golden/defaults')}
        for tag in older_releases.supported():
            with self.subTest(tag):
                before = [name for name in units if older_releases.names(tag, name.rsplit('.', 1)[0])]
                self.assertGreater(len(units), len(before))
                left = older_releases.ask(tag, REMOVES_THE_SERVICES, {'units': units, 'before': before})
                self.assertEqual(sorted({*left} - {STAYS}), sorted({*before} - {STAYS}))


if __name__ == '__main__':
    unittest.main()
