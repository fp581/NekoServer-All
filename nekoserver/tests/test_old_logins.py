"""The logins and the download VPN of the server before this one, from its encrypted list of app
passwords (old_logins.py): the apps get the logins they know, the VPN comes back switched on,
and the unpacked list is gone once every login works."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import account_store  # noqa: E402
import backup_secrets  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import download_vpn  # noqa: E402
import old_logins  # noqa: E402
from rebuilt_server import PASSWORD, RebuiltServer  # noqa: E402

VPN_FILE = '[Interface]\nPrivateKey = x\n'


def entry(username, password, **more):
    return {'username': username, 'password': password, 'state': 'verified', 'allow_create': False, **more}


OLD_LOGINS = {
    'sonarr': entry('mary', 'old-sonarr'),
    'navidrome': entry('mary', 'an-old-password-1'),
    'navidrome_listener': entry('listener', 'an-old-password-2'),
    'jellyfin': entry('mary', 'an-old-password-3'),
    'radarr': entry('mary smith', 'short'),
}
STORE = str(account_store.STORE)
VPN_FOLDER = download_vpn.FACTS['folder']


def new_entry(app):
    return {'username': 'neko_1', 'password': 'made-for-this-server', 'state': 'planned', 'allow_create': True}


@unittest.skipUnless(shutil.which('openssl'), 'the openssl command is not installed')
class OldLoginsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = RebuiltServer(folder.name)
        self.config = self.server.config
        real = os.stat
        self.store = {'format': 1, 'mode': 'generate', 'apps': {app: new_entry(app) for app in OLD_LOGINS}}
        held = self.server.in_place()
        held.__enter__()
        self.addCleanup(held.__exit__, None, None, None)
        for name, stand_in in (
            # The store and the list must be root's: here they are the test's own.
            ('private', lambda path, directory=False: real(path)),
            ('load', lambda config: json.loads(json.dumps(self.store))),
            ('save', lambda config, value: self.store.update(value)),
        ):
            patch = mock.patch.object(account_store, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.journal = steps.Journal(self.config)
        self.journal.begin(True, [steps.LOGINS, steps.VPN])

    def list_with(self, **vpn):
        files = {STORE: json.dumps({'format': 1, 'mode': 'custom', 'apps': OLD_LOGINS})}
        files.update({f'{VPN_FOLDER}/{download_vpn.FACTS[key]}': text for key, text in vpn.items()})
        return self.server.password_list(files)

    def unpack(self, run, password=PASSWORD):
        old_logins.unpack(self.journal, run, password, self.server.said.append)

    def lists_left(self):
        return list(self.server.home.iterdir())

    def test_each_app_gets_the_login_it_knows(self):
        self.unpack(self.list_with())
        old_logins.take_logins(self.config, back=['sonarr', 'navidrome'], empty=['jellyfin', 'radarr'])
        apps = self.store['apps']
        # Back with its accounts: its own old login, and never one that would make an account.
        self.assertEqual((apps['sonarr']['username'], apps['sonarr']['password']), ('mary', 'old-sonarr'))
        self.assertEqual((apps['sonarr']['allow_create'], apps['sonarr']['restored']), (False, True))
        self.assertEqual(apps['navidrome_listener']['username'], 'listener')
        # Starting empty: its new account is made with the old login, when setup may make such a one.
        self.assertEqual((apps['jellyfin']['password'], apps['jellyfin']['allow_create']), ('an-old-password-3', True))
        self.assertEqual(apps['radarr'], new_entry('radarr'))

    def test_a_login_that_works_already_is_not_changed(self):
        self.unpack(self.list_with())
        self.store['apps']['jellyfin']['state'] = 'verified'
        old_logins.take_logins(self.config, back=[], empty=['jellyfin'])
        self.assertEqual(self.store['apps']['jellyfin']['password'], 'made-for-this-server')

    def test_a_wrong_password_leaves_nothing_behind_and_can_be_tried_again(self):
        run = self.list_with()
        with self.assertRaises(backup_secrets.WrongPassword):
            self.unpack(run, 'not the password')
        self.assertEqual((self.lists_left(), self.journal.state(steps.LOGINS)), ([], steps.WAITING))
        self.unpack(run)
        self.assertEqual(self.journal.state(steps.LOGINS), steps.BACK)

    def test_a_list_left_half_unpacked_by_a_power_cut_is_deleted(self):
        run = self.list_with()
        half = old_logins.new_folder()
        half.mkdir()
        self.journal.note(**{old_logins.OPENED: str(half)})
        with mock.patch.object(old_logins, 'new_folder', return_value=self.server.home / 'nekoserver-passwords-next'):
            self.unpack(run)
        self.assertEqual([path.name for path in self.lists_left()], ['nekoserver-passwords-next'])

    def test_only_the_folder_setup_made_is_ever_deleted(self):
        for other in (self.server.data, self.server.home / 'documents'):
            other.mkdir(exist_ok=True)
            self.journal.note(**{old_logins.OPENED: str(other)})
            old_logins.drop_opened(self.journal)
            self.assertTrue(other.is_dir())

    def test_the_unpacked_list_goes_once_every_login_works(self):
        self.unpack(self.list_with())
        self.store['apps'] = {'sonarr': entry('mary', 'old-sonarr'), 'jellyfin': new_entry('jellyfin')}
        self.assertFalse(old_logins.settled(self.config, ['sonarr', 'jellyfin']))
        self.assertEqual(len(self.lists_left()), 1)
        self.store['apps']['jellyfin']['state'] = 'verified'
        self.assertTrue(old_logins.settled(self.config, ['sonarr', 'jellyfin']))
        self.assertEqual(self.lists_left(), [])

    def restored_vpn(self, **vpn):
        """What the runtime is given to check and save."""
        given = []

        def keep(config, path, login=None):
            given.append((path.name, path.read_text(), login))
            return 'wireguard', None

        self.unpack(self.list_with(**vpn))
        old_logins.restore_vpn(self.config, self.journal, self.server.said.append, keep)
        return given

    def test_the_vpn_comes_back_switched_on(self):
        self.assertEqual(self.restored_vpn(wireguard=VPN_FILE), [('wg0.conf', VPN_FILE, None)])
        self.assertEqual(self.journal.state(steps.VPN), steps.BACK)
        self.assertIs(download_vpn.dashboard_choice(self.config['data_mount']), True)
        self.assertIn(old_logins.VPN_ON, self.server.said)

    def test_the_vpn_keeps_the_switch_and_the_login_it_had(self):
        given = self.restored_vpn(
            openvpn='client\nauth-user-pass\n', user='mary\n', password='pw\n', choice='{"on": false}'
        )
        self.assertEqual(given, [('custom.ovpn', 'client\nauth-user-pass\n', ('mary', 'pw'))])
        self.assertIs(download_vpn.dashboard_choice(self.config['data_mount']), False)
        self.assertNotIn(old_logins.VPN_ON, self.server.said)

    def test_a_vpn_file_on_this_server_stays(self):
        here = download_vpn.folder(self.config['data_mount'])
        here.mkdir(parents=True)
        (here / download_vpn.FACTS['wireguard']).write_text('newer')
        self.assertEqual(self.restored_vpn(wireguard=VPN_FILE), [])
        self.assertEqual(self.journal.state(steps.VPN), steps.HAS_DATA)

    def test_a_list_without_a_vpn_says_so(self):
        self.assertEqual(self.restored_vpn(), [])
        self.assertEqual(self.journal.state(steps.VPN), steps.NOT_HELD)

    def test_a_vpn_file_that_is_refused_is_said_and_switches_nothing_on(self):
        self.unpack(self.list_with(wireguard=VPN_FILE))
        old_logins.restore_vpn(self.config, self.journal, print, lambda *args: (None, 'It names no server.'))
        self.assertEqual(self.journal.state(steps.VPN), steps.WITHOUT)
        self.assertEqual(self.journal.why(steps.VPN), 'It names no server.')
        self.assertIsNone(download_vpn.dashboard_choice(self.config['data_mount']))


if __name__ == '__main__':
    unittest.main()
