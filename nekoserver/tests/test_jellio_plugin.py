"""Jellio puts your films and shows in Stremio (jellio_plugin.py, stremio_account.py).

Setup installs the plugin in Jellyfin, makes the login the addon signs in with (no
administrator, hidden, films and shows only), makes the addon's link with Jellyfin's
private HTTPS address, and adds it, with Torrentio, to your Stremio account once you
approve a code there. No Stremio password is ever asked for.
"""

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import jellio_plugin  # noqa: E402
import media_readiness  # noqa: E402
import stremio_account  # noqa: E402

ID = jellio_plugin.GUID.replace('-', '')
ADDRESS = 'https://neko.tail1234.ts.net:8443'
LIBRARIES = [
    {'Name': 'Movies', 'CollectionType': 'movies', 'ItemId': 'aaa', 'Locations': ['/data/movies']},
    {'Name': 'Shows', 'CollectionType': 'tvshows', 'ItemId': 'bbb', 'Locations': ['/data/tv']},
    {'Name': 'Music', 'CollectionType': 'music', 'ItemId': 'ccc', 'Locations': ['/data/music']},
]


class Jellyfin:
    """Jellyfin as the administrator sees it, and as the addon's own login does."""

    def __init__(self, installed=True, users=None, tokens=('t-1', 't-2')):
        self.plugins = [{'Id': ID, 'Name': 'Jellio++', 'Status': 'Active'}] if installed else []
        self.repositories = []
        self.users = users if users is not None else []
        self.tokens, self.live, self.calls = list(tokens), set(), []
        self.headers = {}

    def factory(self, app):
        jellyfin = self

        class Own:
            headers = {}

            def call(self, endpoint, method='GET', payload=None):
                return jellyfin.own_call(self.headers, endpoint, method, payload)

        made = Own()
        made.headers = {}
        return made

    def own_call(self, headers, endpoint, method, payload):
        if endpoint == '/Users/AuthenticateByName':
            assert 'nekoserver-stremio' in headers['Authorization']
            token = self.tokens.pop(0)
            self.live.add(token)
            return {'AccessToken': token}
        if endpoint == '/Users/Me':
            if headers.get('X-Emby-Token') not in self.live:
                raise RuntimeError('jellyfin: HTTP 401')
            return {}
        if endpoint.startswith('/jelliopp/'):
            return {'id': 'jelliopp', 'name': 'Jellio++'}
        raise AssertionError(endpoint)

    def call(self, endpoint, method='GET', payload=None):
        self.calls.append((method, endpoint.split('?')[0]))
        if endpoint == '/Plugins':
            return self.plugins
        if endpoint == '/Repositories':
            if method == 'POST':
                self.repositories = payload
            return self.repositories
        if endpoint.startswith('/Packages/Installed/'):
            self.plugins = [{'Id': ID, 'Name': 'Jellio++', 'Status': 'Restart'}]
            return {}
        if endpoint == '/System/Restart':
            self.plugins = [{'Id': ID, 'Name': 'Jellio++', 'Status': 'Active'}]
            return {}
        if endpoint == '/Library/VirtualFolders':
            return LIBRARIES
        if endpoint == '/Users':
            return self.users
        if endpoint == '/Users/New':
            user = {'Id': 'u1', 'Name': payload['Name'], 'Policy': {'IsAdministrator': False, 'EnableAllFolders': True}}
            self.users.append(user)
            return user
        if endpoint.endswith('/Policy'):
            self.users[0]['Policy'] = payload
            return {}
        if endpoint.startswith('/Users/Password'):
            return {}
        raise AssertionError(endpoint)


class Stremio:
    """Stremio's account and sign-in codes, without the internet."""

    def __init__(self, approves=True, addons=None):
        self.approves, self.addons, self.codes = approves, list(addons or []), 0
        self.KeyRefused = stremio_account.KeyRefused

    def new_code(self):
        self.codes += 1
        return {'code': 'ABCD', 'link': 'https://link.stremio.com/ABCD'}

    def approved_key(self, code):
        return 'account-key' if self.approves else None

    def add(self, key, url, manifest, ours):
        self.addons = stremio_account.with_addon(self.addons, url, manifest, ours)
        return True

    def add_torrentio(self, key):
        self.addons.append({'transportUrl': stremio_account.TORRENTIO})
        return True


class JellioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'appdata' / 'jellyfin').mkdir(parents=True)
        (self.root / 'appdata' / 'seerr').mkdir(parents=True)
        (self.root / 'appdata' / 'seerr' / 'settings.json').write_text(json.dumps({'main': {'apiKey': 'seerr-key'}}))
        self.said = []
        self.config = {'data_mount': str(self.root), 'media': {'services': ['jellyfin', 'seerr']}}

    def addresses(self):
        (self.root / 'reports').mkdir(exist_ok=True)
        (self.root / jellio_plugin.ADDRESSES).write_text(json.dumps({'links': {'jellyfin': ADDRESS + '/'}}))

    def connect(self, jellyfin, apply=True, **more):
        return jellio_plugin.connect(
            jellyfin,
            self.root,
            apply,
            log=self.said.append,
            clock=lambda: 0,
            sleep=lambda s: None,
            factory=jellyfin.factory,
            **more,
        )

    def give(self, jellyfin, stremio, interactive=True, answer=True):
        ctx = SimpleNamespace(config=self.config, apply=True)
        with (
            mock.patch('guided_setup.interactive', return_value=interactive),
            mock.patch('guided_setup.checkpoint', side_effect=lambda *a, verify, **k: answer and verify()),
        ):
            return jellio_plugin.give_link(ctx, self.said.append, stremio, jellyfin.factory)

    def settings_in(self, link):
        encoded = link.split('/jelliopp/')[1].split('/manifest.json')[0]
        return json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))

    def test_it_is_installed_from_its_own_repository(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(jellyfin.repositories[0]['Url'], jellio_plugin.REPOSITORY)
        self.assertIn(('POST', '/System/Restart'), jellyfin.calls)

    def test_switched_off_nothing_is_touched(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin, wanted=False)
        self.assertEqual(row['reason'], 'Switched off (onboarding.stremio)')
        self.assertEqual(jellyfin.calls, [])

    def test_the_addon_signs_in_with_a_hidden_login_that_sees_films_and_shows_only(self):
        jellyfin = Jellyfin()
        self.connect(jellyfin)
        [user] = jellyfin.users
        self.assertEqual(user['Name'], 'stremio-nekoserver')
        policy = user['Policy']
        self.assertFalse(policy['IsAdministrator'])
        self.assertTrue(policy['IsHidden'])
        self.assertFalse(policy['EnableAllFolders'])
        self.assertEqual(policy['EnabledFolders'], ['aaa', 'bbb'])
        state = jellio_plugin.read_state(self.root)
        self.assertEqual((state['token'], state['libraries']), ('t-1', ['aaa', 'bbb']))
        self.assertEqual(jellio_plugin.state_file(self.root).stat().st_mode & 0o777, 0o600)

    def test_a_working_token_is_kept_and_a_dead_one_replaced(self):
        jellyfin = Jellyfin()
        self.connect(jellyfin)
        self.connect(jellyfin)
        self.assertEqual(jellio_plugin.read_state(self.root)['token'], 't-1')
        jellyfin.live.clear()  # signed out in Jellyfin
        self.connect(jellyfin)
        self.assertEqual(jellio_plugin.read_state(self.root)['token'], 't-2')
        self.assertIn(('POST', '/Users/Password'), jellyfin.calls)

    def test_the_link_holds_what_jellio_reads_and_jellyfins_https_address(self):
        jellyfin = Jellyfin()
        self.addresses()
        self.connect(jellyfin)
        link, _ = jellio_plugin.made_link(self.config)
        self.assertTrue(link.startswith(ADDRESS + '/jelliopp/'))
        self.assertTrue(link.endswith('/manifest.json'))
        self.assertNotIn('=', link)
        self.assertEqual(
            self.settings_in(link),
            {
                'ServerName': 'NekoServer',
                'AuthToken': 't-1',
                'LibrariesGuids': ['aaa', 'bbb'],
                'PublicBaseUrl': ADDRESS,
                'JellyseerrEnabled': True,
                'JellyseerrUrl': 'http://seerr:5055',
                'JellyseerrApiKey': 'seerr-key',
            },
        )
        self.assertEqual(jellio_plugin.app_link(link)[:10], 'stremio://')

    def test_requests_switched_off_leave_seerrs_key_out(self):
        jellyfin = Jellyfin()
        self.addresses()
        self.connect(jellyfin)
        self.config['onboarding'] = {'stremio_requests': False}
        link, _ = jellio_plugin.made_link(self.config)
        self.assertNotIn('JellyseerrApiKey', self.settings_in(link))

    def test_no_link_before_the_private_addresses(self):
        jellyfin = Jellyfin()
        [row] = self.connect(jellyfin)
        self.assertIn('once the private addresses are', row['reason'])
        self.assertIsNone(self.give(jellyfin, Stremio()))

    def test_an_approved_code_adds_jellio_and_torrentio_to_stremio(self):
        jellyfin, stremio = Jellyfin(), Stremio(addons=[{'transportUrl': 'https://other.example/manifest.json'}])
        self.addresses()
        self.connect(jellyfin)
        link = self.give(jellyfin, stremio)
        urls = [a['transportUrl'] for a in stremio.addons]
        self.assertEqual(urls, ['https://other.example/manifest.json', link, stremio_account.TORRENTIO])
        state = jellio_plugin.read_state(self.root)
        self.assertEqual(
            (state['stremio_key'], state['in_stremio'], state['torrentio_added']), ('account-key', link, True)
        )

    def test_a_later_run_asks_nothing_and_a_new_link_replaces_ours(self):
        jellyfin, stremio = Jellyfin(), Stremio()
        self.addresses()
        self.connect(jellyfin)
        first = self.give(jellyfin, stremio)
        self.give(jellyfin, stremio, interactive=False)
        self.assertEqual(stremio.codes, 1)
        jellyfin.live.clear()
        self.connect(jellyfin)  # a new token: a new link
        second = self.give(jellyfin, stremio, interactive=False)
        self.assertNotEqual(first, second)
        self.assertEqual([a['transportUrl'] for a in stremio.addons], [stremio_account.TORRENTIO, second])

    def test_torrentio_can_be_left_out(self):
        jellyfin, stremio = Jellyfin(), Stremio()
        self.config['onboarding'] = {'stremio_torrentio': False}
        self.addresses()
        self.connect(jellyfin)
        self.give(jellyfin, stremio)
        self.assertNotIn(stremio_account.TORRENTIO, [a['transportUrl'] for a in stremio.addons])

    def test_a_code_left_is_not_asked_again_for_the_same_link(self):
        jellyfin, stremio = Jellyfin(), Stremio()
        self.addresses()
        self.connect(jellyfin)
        self.give(jellyfin, stremio, answer=False)
        self.give(jellyfin, stremio)
        self.assertEqual(stremio.codes, 1)
        self.assertEqual(stremio.addons, [])
        self.assertIn(jellio_plugin.BY_HAND, self.said)

    def test_stremio_out_of_reach_never_fails_the_step(self):
        jellyfin, stremio = Jellyfin(), Stremio()
        stremio.new_code = mock.Mock(side_effect=stremio_account.StremioError('Stremio could not be reached'))
        self.addresses()
        self.connect(jellyfin)
        self.assertIsNone(self.give(jellyfin, stremio))
        self.assertIn('setup tries again next time', self.said[-1])

    def test_a_refused_key_is_forgotten(self):
        jellyfin, stremio = Jellyfin(), Stremio()
        stremio.add = mock.Mock(side_effect=stremio_account.KeyRefused('Session does not exist'))
        self.addresses()
        self.connect(jellyfin)
        jellio_plugin.save_state(self.root, {**jellio_plugin.read_state(self.root), 'stremio_key': 'old'})
        self.give(jellyfin, stremio, interactive=False)
        self.assertNotIn('stremio_key', jellio_plugin.read_state(self.root))

    def test_it_never_holds_setup_up(self):
        self.assertIn('jellyfin:stremio', media_readiness.REPORTED_ONLY)


class Answer:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self, most):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Opener:
    """Stremio's servers: each request's URL and body, answered from `answers` by path."""

    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def open(self, request, timeout):
        path = request.full_url.split('?')[0].rsplit('/', 1)[1]
        body = json.loads(request.data) if request.data else None
        self.sent.append((request.full_url, body))
        return Answer(self.answers[path])


class StremioAccountTests(unittest.TestCase):
    def test_a_code_is_asked_for_the_way_stremios_apps_ask(self):
        opener = Opener({'create': {'result': {'code': 'ABCD', 'link': 'https://www.stremio.com/link?code=ABCD'}}})
        self.assertEqual(stremio_account.new_code(opener)['code'], 'ABCD')
        self.assertEqual(opener.sent[0][0], 'https://link.stremio.com/api/v2/create?type=Create')

    def test_the_key_comes_once_approved(self):
        waiting = Opener({'read': {'error': {'message': 'Not authorized yet'}}})
        self.assertIsNone(stremio_account.approved_key('ABCD', waiting))
        approved = Opener({'read': {'result': {'authKey': 'k'}}})
        self.assertEqual(stremio_account.approved_key('ABCD', approved), 'k')
        self.assertEqual(approved.sent[0][0], 'https://link.stremio.com/api/v2/read?type=Read&code=ABCD')

    def test_our_addon_replaces_an_earlier_link_of_ours_and_keeps_the_rest(self):
        others = {
            'transportUrl': 'https://v3-cinemeta.strem.io/manifest.json',
            'manifest': {},
            'flags': {'official': True},
        }
        old = {'transportUrl': ADDRESS + '/jelliopp/OLD/manifest.json', 'manifest': {}, 'flags': {}}
        opener = Opener(
            {'addonCollectionGet': {'result': {'addons': [others, old]}}, 'addonCollectionSet': {'result': {}}}
        )
        self.assertTrue(
            stremio_account.add(
                'k', ADDRESS + '/jelliopp/NEW/manifest.json', {'id': 'j'}, ADDRESS + '/jelliopp/', opener
            )
        )
        url, body = opener.sent[-1]
        self.assertEqual(url, 'https://api.strem.io/api/addonCollectionSet')
        self.assertEqual(body['type'], 'AddonCollectionSet')
        self.assertEqual(
            [a['transportUrl'] for a in body['addons']],
            [others['transportUrl'], ADDRESS + '/jelliopp/NEW/manifest.json'],
        )

    def test_a_torrentio_of_your_own_is_kept(self):
        mine = {'transportUrl': 'https://torrentio.strem.fun/realdebrid=XYZ/manifest.json', 'manifest': {}, 'flags': {}}
        opener = Opener({'addonCollectionGet': {'result': {'addons': [mine]}}})
        self.assertFalse(stremio_account.add_torrentio('k', opener))
        self.assertEqual(len(opener.sent), 1)

    def test_a_signed_out_key_is_said_as_refused(self):
        opener = Opener({'addonCollectionGet': {'error': {'message': 'Session does not exist', 'code': 1}}})
        with self.assertRaises(stremio_account.KeyRefused):
            stremio_account.addons('k', opener)


if __name__ == '__main__':
    unittest.main()
