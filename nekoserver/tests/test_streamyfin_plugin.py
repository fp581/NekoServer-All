"""Streamyfin's plugin for Jellyfin is installed and given Seerr's address for phones."""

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
import account_store
import media_libraries
import media_readiness
import streamyfin_plugin
from modules import onboarding

SEERR = 'https://neko.tail1234.ts.net:8444'
ID = streamyfin_plugin.GUID.replace('-', '')


class Jellyfin:
    """Jellyfin with its plugins, and Streamyfin's own settings once it is installed."""

    def __init__(self, installed=True, status='Active', settings=None, builds=True, keeps=True):
        self.plugins = [{'Id': ID, 'Name': 'Streamyfin', 'Status': status}] if installed else []
        self.repositories = [{'Name': 'Mine', 'Url': 'https://example.org/m.json', 'Enabled': True}]
        self.config = {'notifications': {'itemAdded': {'enabled': True}}, 'settings': settings or {'other': 1}}
        self.builds, self.keeps, self.calls, self.closed = builds, keeps, [], False
        self.headers = {}

    def call(self, endpoint, method='GET', payload=None):
        self.calls.append((method, endpoint.split('?')[0]))
        if endpoint == '/Plugins':
            return self.plugins
        if endpoint == '/Repositories':
            if method == 'POST':
                self.repositories = payload
            return self.repositories
        if endpoint.startswith('/Packages/Installed/Streamyfin?'):
            if not self.builds:
                raise media_libraries.AppHTTPError('jellyfin', 404)
            self.plugins = [{'Id': ID, 'Name': 'Streamyfin', 'Status': 'Restart'}]
            return {}
        if endpoint == '/System/Restart':
            self.plugins = [{'Id': ID, 'Name': 'Streamyfin', 'Status': 'Active'}]
            return {}
        if endpoint == '/streamyfin/v1/backup':
            return {'plugin': '0.70.1.0', 'config': json.loads(json.dumps(self.config))}
        if endpoint == '/streamyfin/config/yaml' and method == 'POST':
            if self.keeps:
                self.config = json.loads(payload['Value'])
            return {'Error': False}
        raise AssertionError(endpoint)

    def close(self):
        self.closed = True


class StreamyfinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.said = []

    def addresses(self, seerr=SEERR + '/'):
        (self.root / 'reports').mkdir(exist_ok=True)
        (self.root / streamyfin_plugin.ADDRESSES).write_text(json.dumps({'links': {'seerr': seerr}}))

    def connect(self, jellyfin, apply=True, **more):
        return streamyfin_plugin.connect(
            jellyfin, self.root, apply, log=self.said.append, clock=lambda: 0, sleep=lambda s: None, **more
        )

    def test_seerr_removed_clears_the_address_nekoserver_gave_and_no_other(self):
        jellyfin = Jellyfin(settings={'other': 1, streamyfin_plugin.SEERR_URL: {'locked': True, 'value': SEERR}})
        self.assertTrue(streamyfin_plugin.clear_address(jellyfin))
        self.assertEqual(
            jellyfin.config['settings'], {'other': 1, streamyfin_plugin.SEERR_URL: {'locked': True, 'value': ''}}
        )
        self.assertFalse(streamyfin_plugin.clear_address(jellyfin))
        own = Jellyfin(settings={streamyfin_plugin.SEERR_URL: {'locked': False, 'value': 'https://seerr.example.org'}})
        self.assertFalse(streamyfin_plugin.clear_address(own))
        self.assertFalse(streamyfin_plugin.clear_address(Jellyfin(installed=False)))
        # Seerr added again: its address is given again.
        self.addresses()
        self.connect(jellyfin)
        self.assertEqual(jellyfin.config['settings'][streamyfin_plugin.SEERR_URL]['value'], SEERR)

    def test_it_is_installed_from_its_own_repository_and_jellyfin_restarted(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin)
        self.assertEqual((row['check'], row['status']), ('jellyfin:streamyfin', 'pass'))
        self.assertIn('once the secure addresses are made', row['reason'])
        # The person's own repository is kept beside it.
        self.assertEqual(
            [r['Url'] for r in jellyfin.repositories], ['https://example.org/m.json', streamyfin_plugin.REPOSITORY]
        )
        self.assertIn(('POST', '/System/Restart'), jellyfin.calls)
        self.assertEqual(
            self.said, ['Jellyfin: Streamyfin is installed. Jellyfin restarts for it, which takes about a minute.']
        )

    def test_a_check_alone_installs_and_changes_nothing(self):
        jellyfin = Jellyfin(installed=False)
        self.assertEqual(self.connect(jellyfin, apply=False)[0]['status'], 'needs_setup')
        self.addresses()
        jellyfin = Jellyfin()
        self.assertEqual(self.connect(jellyfin, apply=False)[0]['status'], 'needs_setup')
        self.assertFalse([call for call in jellyfin.calls if call[0] == 'POST'])

    def test_seerrs_address_is_the_one_value_changed(self):
        self.addresses()
        jellyfin = Jellyfin(settings={'other': 1, 'jellyseerrServerUrl': {'locked': True, 'value': 'https://old'}})
        self.assertEqual(self.connect(jellyfin), [{'check': 'jellyfin:streamyfin', 'status': 'pass'}])
        self.assertEqual(
            jellyfin.config,
            {
                'notifications': {'itemAdded': {'enabled': True}},
                'settings': {'other': 1, 'jellyseerrServerUrl': {'locked': True, 'value': SEERR}},  # the lock kept
            },
        )
        # A second run writes nothing.
        jellyfin.calls.clear()
        self.connect(jellyfin)
        self.assertFalse([call for call in jellyfin.calls if call[0] == 'POST'])

    def test_settings_the_plugin_did_not_keep_are_a_failure_said(self):
        self.addresses()
        [row] = media_libraries.streamyfin_rows(Jellyfin(keeps=False), self.root, True, True, True)
        self.assertEqual(row['status'], 'fail')
        self.assertIn("did not keep Seerr's address", row['reason'])

    def test_no_build_for_this_jellyfin_and_a_plugin_not_active_wait(self):
        with mock.patch.object(streamyfin_plugin, 'time'):
            [row] = media_libraries.streamyfin_rows(
                Jellyfin(installed=False, builds=False), self.root, True, True, True
            )
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('could not find Streamyfin in the plugin list on GitHub', row['reason'])
        [row] = media_libraries.streamyfin_rows(Jellyfin(status='NotSupported'), self.root, True, True, True)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('Its state there: NotSupported.', row['reason'])

    def test_switched_off_or_without_seerr(self):
        jellyfin = Jellyfin(installed=False)
        self.assertIn('Switched off', self.connect(jellyfin, wanted=False)[0]['reason'])
        self.assertEqual(jellyfin.calls, [])
        self.addresses()
        jellyfin = Jellyfin()
        self.assertEqual(self.connect(jellyfin, with_seerr=False), [{'check': 'jellyfin:streamyfin', 'status': 'pass'}])
        self.assertNotIn(('POST', '/streamyfin/config/yaml'), jellyfin.calls)

    def test_only_a_private_https_address_is_ever_given(self):
        self.assertIsNone(streamyfin_plugin.seerr_address(self.root))
        self.addresses('http://192.168.1.5:5055/')
        self.assertIsNone(streamyfin_plugin.seerr_address(self.root))
        self.addresses()
        self.assertEqual(streamyfin_plugin.seerr_address(self.root), SEERR)

    def test_the_address_is_given_once_the_private_addresses_are_made(self):
        self.addresses()
        config = {'data_mount': str(self.root)}
        jellyfin = Jellyfin()
        login = {'username': 'neko', 'password': 'p', 'state': 'verified'}
        with (
            mock.patch.object(account_store, 'get', return_value=login),
            mock.patch.object(media_libraries, 'sign_in') as signed_in,
        ):
            self.assertTrue(streamyfin_plugin.give_address(config, self.said.append, factory=lambda app: jellyfin))
            signed_in.assert_called_once_with(jellyfin, 'neko', 'p')
            self.assertEqual(streamyfin_plugin.address_kept(jellyfin.config), SEERR)
            self.assertTrue(jellyfin.closed)
            # A plugin that is not there is the connecting step's to install; a failure is said, never raised.
            self.assertIsNone(
                streamyfin_plugin.give_address(config, self.said.append, factory=lambda app: Jellyfin(installed=False))
            )
            broken = Jellyfin(keeps=False)
            broken.config['settings'] = {}
            self.assertIsNone(streamyfin_plugin.give_address(config, self.said.append, factory=lambda app: broken))
        self.assertIn("its plugin does not have Seerr's address yet", self.said[-1])

    def test_it_never_holds_setup_up(self):
        self.assertIn(streamyfin_plugin.CHECK, media_readiness.REPORTED_ONLY)


class ExtrasSaidTests(unittest.TestCase):
    """A search plugin that is not on is said where the person sees it, not only in a report."""

    def test_an_extra_that_is_not_on_is_said_with_why(self):
        said = []
        ctx = SimpleNamespace(log=said.append)
        onboarding.extras_said(
            ctx,
            [
                {'check': 'jellyfin:search_and_request', 'status': 'needs_setup', 'reason': 'Jellyfin Enhanced is NotSupported'},
                {'check': 'jellyfin:streamyfin', 'status': 'pass'},
                {'check': 'jellyfin:movies', 'status': 'fail', 'reason': 'not an extra'},
            ],
        )  # fmt: skip
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith('Searching in Jellyfin for films and shows you do not have is not on yet: '))
        self.assertIn('Jellyfin Enhanced is NotSupported', said[0])

    def test_the_extras_rows_are_read_from_the_connecting_steps_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'reports').mkdir()
            rows = [{'check': 'jellyfin:streamyfin', 'status': 'fail'}, {'check': 'connector', 'status': 'pass'}]
            (Path(tmp) / 'reports/onboarding.json').write_text(json.dumps({'checks': rows}))
            self.assertEqual(onboarding.extras_reported({'data_mount': tmp}), rows[:1])
            self.assertEqual(onboarding.extras_reported({'data_mount': tmp + '/none'}), [])

    def test_without_a_terminal_both_plugins_are_set_up_with_the_saved_login(self):
        ctx = SimpleNamespace(config={'data_mount': '/nonexistent', 'media': {'services': ['jellyfin', 'seerr']}})
        client = Jellyfin()
        login = {'username': 'neko', 'password': 'p', 'state': 'verified'}
        with (
            mock.patch.object(account_store, 'get', return_value=login),
            mock.patch.object(media_libraries, 'Client', return_value=client),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(media_libraries, 'search_and_request_rows', return_value=[{'check': 'a'}]) as search,
            mock.patch.object(media_libraries, 'streaming_rows', return_value=[{'check': 'b'}]) as streaming,
            mock.patch.object(onboarding, 'media_services', return_value=['jellyfin', 'seerr']),
        ):
            rows = onboarding.extras_without_a_terminal(ctx, {})
        search.assert_called_once_with(client, '/nonexistent', True, True)
        streaming.assert_called_once_with(client, '/nonexistent', True, True, False)  # P2P Stream too, no Prowlarr
        self.assertEqual([row['check'] for row in rows], ['a', 'jellyfin:streamyfin', 'b'])
        self.assertTrue(client.closed)

    def test_without_a_terminal_a_seerr_whose_login_waits_is_left_out(self):
        # Connected to a Seerr with no administrator yet, Jellyfin's search would offer requests that go nowhere.
        ctx = SimpleNamespace(config={'data_mount': '/nonexistent'})
        login = {'username': 'neko', 'password': 'p', 'state': 'verified'}
        with (
            mock.patch.object(account_store, 'get', return_value=login),
            mock.patch.object(media_libraries, 'Client', return_value=Jellyfin()),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(media_libraries, 'search_and_request_rows') as search,
            mock.patch.object(media_libraries, 'streamyfin_rows', return_value=[]) as streamyfin,
            mock.patch.object(media_libraries, 'streaming_rows', return_value=[]),
            mock.patch.object(onboarding, 'media_services', return_value=['jellyfin', 'seerr']),
        ):
            onboarding.extras_without_a_terminal(ctx, {}, ['seerr'])
        search.assert_not_called()
        self.assertIs(streamyfin.call_args.args[-1], False)  # no Seerr address for the phones

    def test_a_refused_sign_in_names_only_the_extras_switched_on(self):
        ctx = SimpleNamespace(config={'data_mount': '/nonexistent'})
        with (
            mock.patch.object(account_store, 'get', return_value={'username': 'neko', 'password': 'p'}),
            mock.patch.object(media_libraries, 'Client', return_value=Jellyfin()),
            mock.patch.object(media_libraries, 'sign_in', side_effect=RuntimeError('jellyfin: HTTP 401')),
            mock.patch.object(onboarding, 'media_services', return_value=['jellyfin']),  # no Seerr
        ):
            rows = onboarding.extras_without_a_terminal(ctx, {'streaming': False})
        self.assertEqual([row['check'] for row in rows], ['jellyfin:streamyfin'])


if __name__ == '__main__':
    unittest.main()
