"""Search and request in Jellyfin (jellyfin_requests.py): Jellyfin Enhanced installed and
connected to Seerr through Jellyfin's own API, as Jellyfin's source has it (Jellyfin.Api
Controllers: Packages, Repositories, Plugins, System)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import sys
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import jellyfin_requests  # noqa: E402
import media_libraries  # noqa: E402
import media_readiness  # noqa: E402
import onboard  # noqa: E402

PLUGIN_ID = jellyfin_requests.GUID.replace('-', '')  # as Jellyfin lists plugin IDs
WANTED = {
    'JellyseerrEnabled': True,
    'JellyseerrShowSearchResults': True,
    'JellyseerrUrls': 'http://seerr:5055',
    'JellyseerrApiKey': 'seerr-key',
    'JellyseerrAutoImportUsers': True,
}


class Jellyfin:
    """A Jellyfin as its API answers: a plugin installed waits for a restart ("Restart")
    and is "Active" after it; every change asked is noted."""

    def __init__(self, plugin=None, settings=None, repositories=None):
        self.plugin = plugin  # None, or its Status
        self.settings = dict(settings or {'JellyseerrEnabled': False, 'CustomSplashText': 'mine'})
        self.repositories = list(
            repositories or [{'Name': 'Mine', 'Url': 'https://example.org/m.json', 'Enabled': True}]
        )
        self.changes = []
        self.available = True  # the plugin's repository has a build for this Jellyfin
        self.download_fails = 0  # how many tries of the download GitHub turns away (HTTP 500)
        self.list_fails = 0  # how many tries GitHub does not give the plugin list (HTTP 404)
        self.slow = False  # the install takes longer than one call is waited for
        self.keeps_settings = True
        self.comes_back = True
        self.down = False
        self.headers = {}

    def call(self, endpoint, method='GET', payload=None):
        if self.down:
            raise media_libraries.AppUnavailable('jellyfin')
        path, _, query = endpoint.partition('?')
        if method != 'GET':
            self.changes.append((method, path))
        if path == '/Plugins':
            return [{'Id': 'b' * 32, 'Name': 'Another', 'Status': 'Active'}] + (
                [{'Id': PLUGIN_ID, 'Name': 'Jellyfin Enhanced', 'Version': '12.16.0.0', 'Status': self.plugin}]
                if self.plugin
                else []
            )
        if path == '/Repositories':
            if method == 'POST':
                self.repositories = payload
            return self.repositories
        if path == '/Packages/Installed/Jellyfin%20Enhanced':
            asked = dict(urllib.parse.parse_qsl(query))
            assert asked == {'assemblyGuid': jellyfin_requests.GUID, 'repositoryUrl': jellyfin_requests.REPOSITORY}
            assert any(r['Url'] == jellyfin_requests.REPOSITORY for r in self.repositories), 'repository first'
            if not self.available or self.list_fails:
                self.list_fails = max(0, self.list_fails - 1)
                raise media_libraries.AppHTTPError('jellyfin', 404)
            if self.download_fails:
                self.download_fails -= 1
                raise media_libraries.AppHTTPError('jellyfin', 500)
            self.plugin = 'Restart'
            if self.slow:
                raise media_libraries.AppUnavailable('jellyfin')
            return {}
        if path == '/System/Restart':
            if self.comes_back:
                self.plugin = 'Active'
            return {}
        if path == f'/Plugins/{PLUGIN_ID}/Configuration':
            if method == 'POST':
                if self.keeps_settings:
                    self.settings = payload
                return {}
            return dict(self.settings)
        raise AssertionError(f'Jellyfin was not expected to be asked {method} {endpoint}')


REFRESH_PAGE = jellyfin_requests.refresh_page  # the real one (the tests below count calls of it)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class SeerrRemovedTests(unittest.TestCase):
    def test_its_search_is_switched_off_and_the_rest_of_the_plugin_stays(self):
        jellyfin = Jellyfin(plugin='Active', settings={**WANTED, 'CustomSplashText': 'mine'})
        self.assertTrue(jellyfin_requests.disconnect(jellyfin))
        self.assertEqual(jellyfin.settings, {**WANTED, 'CustomSplashText': 'mine', 'JellyseerrEnabled': False})
        self.assertFalse(jellyfin_requests.disconnect(jellyfin))  # done: nothing more to change
        # Seerr added again: connect puts it back as it was.
        with (
            mock.patch.object(jellyfin_requests, 'seerr_key', return_value='seerr-key'),
            mock.patch.object(jellyfin_requests, 'refresh_page'),
        ):
            jellyfin_requests.connect(jellyfin, '/srv/n', True, log=lambda _: None)
        self.assertEqual(jellyfin.settings, {**WANTED, 'CustomSplashText': 'mine'})

    def test_a_seerr_of_the_persons_own_and_a_missing_plugin_are_left_alone(self):
        own = {**WANTED, 'JellyseerrUrls': 'http://192.168.1.9:5055'}
        for jellyfin in (Jellyfin(plugin='Active', settings=own), Jellyfin(), Jellyfin(plugin='Disabled')):
            self.assertFalse(jellyfin_requests.disconnect(jellyfin))
            self.assertEqual(jellyfin.changes, [])


class SearchAndRequestTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(jellyfin_requests, 'seerr_key', return_value='seerr-key')
        patch.start()
        self.addCleanup(patch.stop)
        self.said = []
        # Jellyfin's page in its container (refresh_page): counted here, tried below.
        self.refreshed = []
        page = mock.patch.object(
            jellyfin_requests, 'refresh_page', side_effect=lambda log=print: self.refreshed.append(1)
        )
        page.start()
        self.addCleanup(page.stop)

    def connect(self, jellyfin, apply=True, wanted=True):
        clock = Clock()
        return jellyfin_requests.connect(
            jellyfin, '/mnt/ssd', apply, wanted, log=self.said.append, clock=clock, sleep=clock.sleep
        )

    def test_each_run_signs_in_to_jellyfin_as_a_device_of_its_own(self):
        # Jellyfin signs out the user's sessions on the same device: setup and the TMDB key
        # service, run side by side, must not throw each other out.
        with mock.patch.object(media_libraries.os, 'getpid', side_effect=[101, 202]):
            one, other = media_libraries.Client('jellyfin'), media_libraries.Client('jellyfin')
        self.assertNotEqual(one.headers['Authorization'], other.headers['Authorization'])

    def test_every_run_that_changes_things_has_browsers_fetch_jellyfins_page_again(self):
        """Jellyfin's page is refreshed after the plugin is installed: a browser that opened
        Jellyfin before would keep the page without it (Jellyfin answers "not changed")."""
        jellyfin = Jellyfin()
        self.connect(jellyfin)
        self.connect(jellyfin)  # already installed and connected: the refresh is still done
        self.assertEqual(len(self.refreshed), 2)
        # A run that only checks, and one with it switched off, touch nothing.
        self.connect(Jellyfin(), apply=False)
        self.connect(Jellyfin(), wanted=False)
        self.assertEqual(len(self.refreshed), 2)

    def test_the_page_is_given_todays_date_in_jellyfins_own_container(self):
        asked = []

        def docker(args):
            asked.append(args)
            return 'abc123def456\n' if args[0] == 'ps' else ''

        self.assertTrue(REFRESH_PAGE(self.said.append, docker))
        self.assertEqual(asked[0][:2], ['ps', '-q'])
        self.assertIn('label=com.docker.compose.project=neko-jellyfin', asked[0])
        self.assertEqual(asked[1], ['exec', 'abc123def456', 'touch', '/usr/share/jellyfin/web/index.html'])
        self.assertEqual(self.said, [])
        # Every word of it is one setup's own docker command lets through.
        import account_setup
        import re

        for argument in (*asked[0], *asked[1]):
            self.assertTrue(re.fullmatch(account_setup.ARGUMENT, argument), argument)
        # No container, or Docker refusing: said with what to do on the device, and setup goes on.
        self.assertFalse(REFRESH_PAGE(self.said.append, lambda args: ''))

        def refuses(args):
            raise RuntimeError('Local account setup command failed; private output was suppressed')

        self.assertFalse(REFRESH_PAGE(self.said.append, refuses))
        self.assertEqual(self.said, [jellyfin_requests.OLD_PAGE] * 2)
        self.assertIn('Ctrl+F5', self.said[0])

    def rows(self, jellyfin, apply=True, wanted=True):
        """As setup's library step reports it (media_libraries.search_and_request_rows)."""
        clock = Clock()
        with (
            mock.patch.object(jellyfin_requests.time, 'monotonic', clock),
            mock.patch.object(jellyfin_requests.time, 'sleep', clock.sleep),
            mock.patch('builtins.print', self.said.append),
        ):
            return media_libraries.search_and_request_rows(jellyfin, '/mnt/ssd', apply, wanted)

    def test_it_is_installed_by_its_id_jellyfin_restarts_and_it_is_connected_to_seerr(self):
        jellyfin = Jellyfin()
        self.assertEqual(self.connect(jellyfin), [{'check': 'jellyfin:search_and_request', 'status': 'pass'}])
        self.assertEqual(
            jellyfin.changes,
            [
                ('POST', '/Repositories'),
                ('POST', '/Packages/Installed/Jellyfin%20Enhanced'),
                ('POST', '/System/Restart'),
                ('POST', f'/Plugins/{PLUGIN_ID}/Configuration'),
            ],
        )
        # The person's own repository is kept beside the plugin's.
        self.assertEqual(
            [r['Url'] for r in jellyfin.repositories], ['https://example.org/m.json', jellyfin_requests.REPOSITORY]
        )
        # Seerr's settings are set; the plugin's other settings are kept as they were.
        self.assertEqual({k: jellyfin.settings[k] for k in WANTED}, WANTED)
        self.assertEqual(jellyfin.settings['CustomSplashText'], 'mine')
        self.assertIn('you can search and ask for new films there now', '\n'.join(self.said))

    def test_a_server_where_it_is_set_up_already_is_not_changed(self):
        jellyfin = Jellyfin(plugin='Active', settings=dict(WANTED), repositories=[])
        self.assertEqual(self.connect(jellyfin)[0]['status'], 'pass')
        self.assertEqual(jellyfin.changes, [])

    def test_only_the_seerr_settings_that_differ_are_set_again(self):
        jellyfin = Jellyfin(plugin='Active', settings={**WANTED, 'JellyseerrApiKey': 'an old key'})
        self.connect(jellyfin)
        self.assertEqual(jellyfin.changes, [('POST', f'/Plugins/{PLUGIN_ID}/Configuration')])
        self.assertEqual(jellyfin.settings['JellyseerrApiKey'], 'seerr-key')

    def test_a_check_without_apply_changes_nothing(self):
        for jellyfin in (Jellyfin(), Jellyfin(plugin='Active')):
            (only,) = self.connect(jellyfin, apply=False)
            self.assertEqual(only['status'], 'needs_setup')
            self.assertTrue('Setup installs Jellyfin Enhanced' in only['reason'] or 'Setup connects' in only['reason'])
            self.assertEqual(jellyfin.changes, [])

    def test_switched_off_it_is_neither_installed_nor_changed(self):
        jellyfin = Jellyfin(plugin='Active')
        (only,) = self.connect(jellyfin, wanted=False)
        self.assertEqual(only['status'], 'pass')
        self.assertIn('Switched off', only['reason'])
        self.assertEqual(jellyfin.changes, [])

    def test_no_build_for_this_jellyfin_is_said_and_holds_nothing_up(self):
        jellyfin = Jellyfin()
        jellyfin.available = False
        (only,) = self.rows(jellyfin)
        self.assertEqual(only['status'], 'needs_setup')
        # Jellyfin answers the same for both, so neither is claimed.
        self.assertIn('could not be read just now, or it has no version for this Jellyfin yet', only['reason'])
        self.assertIn('Seerr itself works as before', only['reason'])
        # Reported, never holding setup up: Seerr works without it.
        self.assertEqual(onboard.readiness_exit([only, {'check': 'jellyfin:current_libraries', 'status': 'pass'}]), 0)
        self.assertIn('jellyfin:search_and_request', media_readiness.REPORTED_ONLY)

    def test_a_plugin_list_github_does_not_give_is_asked_for_again(self):
        # GitHub answered "503 Backend.max_conn reached" once on 2026-12-26; Jellyfin says
        # 404 for it, as for a plugin with no build for this Jellyfin.
        jellyfin = Jellyfin()
        jellyfin.list_fails = 2
        self.assertEqual([r['status'] for r in self.rows(jellyfin)], ['pass'])
        self.assertEqual(jellyfin.plugin, 'Active')

    def test_an_install_slower_than_one_call_is_waited_for(self):
        jellyfin = Jellyfin()
        jellyfin.slow = True
        self.assertEqual([r['status'] for r in self.rows(jellyfin)], ['pass'])
        self.assertEqual(jellyfin.changes.count(('POST', '/Packages/Installed/Jellyfin%20Enhanced')), 1)

    def test_a_download_github_turns_away_is_tried_again(self):
        # GitHub sometimes refuses the download for a while, and Jellyfin answers 500.
        jellyfin = Jellyfin()
        jellyfin.download_fails = 2
        rows = self.rows(jellyfin)
        self.assertEqual([r['status'] for r in rows if r['check'] == 'jellyfin:search_and_request'], ['pass'])
        self.assertEqual(jellyfin.plugin, 'Active')

    def test_a_download_that_keeps_failing_is_left_for_the_next_run_and_said(self):
        jellyfin = Jellyfin()
        jellyfin.download_fails = jellyfin_requests.INSTALL_TRIES
        (only,) = self.rows(jellyfin)
        self.assertEqual(only['status'], 'needs_setup')
        self.assertIn('could not download Jellyfin Enhanced from GitHub', only['reason'])
        self.assertIn('Setup tries again when it runs next', only['reason'])

    def test_a_plugin_jellyfin_will_not_run_is_said_as_jellyfin_says_it(self):
        (only,) = self.rows(Jellyfin(plugin='NotSupported'))
        self.assertEqual(only['status'], 'needs_setup')
        self.assertIn('is not active in Jellyfin (its state there: NotSupported)', only['reason'])

    def test_jellyfin_that_does_not_start_again_is_waited_for_three_minutes_then_said(self):
        jellyfin = Jellyfin()
        jellyfin.comes_back = False
        (only,) = self.rows(jellyfin)
        self.assertEqual(only['status'], 'needs_setup')
        self.assertIn('did not start again with Jellyfin Enhanced within 3 minutes', only['reason'])

    def test_settings_jellyfin_did_not_keep_are_a_failure(self):
        jellyfin = Jellyfin(plugin='Active')
        jellyfin.keeps_settings = False
        (only,) = self.rows(jellyfin)
        self.assertEqual(only['status'], 'fail')
        self.assertIn('did not keep the Seerr settings', only['reason'])

    def test_the_switch_is_checked_like_the_other_onboarding_switches(self):
        import config_checks

        source = Path(config_checks.__file__).read_text()
        self.assertIn("'search_and_request_in_jellyfin',", source)


class Refusing:
    """An opener whose every request Jellyfin answers with this HTTP status, or not at all."""

    def __init__(self, status=None):
        self.status = status

    def open(self, request, timeout):
        if self.status is None:
            raise OSError('timed out')
        raise urllib.error.HTTPError(request.full_url, self.status, 'refused', {}, io.BytesIO(b''))


class ClientErrorTests(unittest.TestCase):
    """A call's trouble is known by its kind and its HTTP status, never by its words."""

    def client(self, status=None):
        client = media_libraries.Client('jellyfin')
        client.opener = Refusing(status)
        return client

    def test_a_password_jellyfin_refuses_is_to_be_typed_again_whatever_the_words(self):
        client = self.client(401)
        with mock.patch.object(media_libraries, 'HTTP_ERROR', 'Jellyfin answered with status {status}'):
            with self.assertRaises(media_libraries.SetupRequired):
                media_libraries.sign_in(client, 'admin', 'secret')

    def test_no_build_for_this_jellyfin_is_known_whatever_the_words(self):
        jellyfin = Jellyfin()
        client = self.client(404)
        jellyfin.call = lambda endpoint, method='GET', payload=None: (
            jellyfin.repositories if endpoint == '/Repositories' else client.call(endpoint, method, payload)
        )
        now, sleep = Clock(), Clock().sleep
        with mock.patch.object(media_libraries, 'HTTP_ERROR', 'Jellyfin answered with status {status}'):
            with self.assertRaises(jellyfin_requests.PluginNotInstalled):
                jellyfin_requests.install(jellyfin, lambda line: None, now, sleep)

    def test_a_revoked_key_is_known_whatever_the_words(self):
        client = self.client(403)
        with mock.patch.object(media_libraries, 'HTTP_ERROR', 'Jellyfin answered with status {status}'):
            with self.assertRaisesRegex(media_libraries.SetupRequired, 'no longer accepts'):
                media_readiness.jellyfin_folders(client)

    def test_a_slow_library_add_is_waited_for_whatever_the_words(self):
        client = self.client()
        with (
            mock.patch.object(media_libraries, 'UNAVAILABLE', 'Reworded'),
            mock.patch.object(media_libraries, 'folders', return_value=[]),
            mock.patch.object(media_libraries, 'matching', return_value={'Name': 'Movies'}),
        ):
            self.assertEqual(media_libraries.add_library(client, 'movies', 'Movies', 'movies'), {'Name': 'Movies'})


class SeerrLinkedToAnotherJellyfinTests(unittest.TestCase):
    """After a rebuilt server's Jellyfin settings come back from a backup, Jellyfin has the
    old server's ID and the Seerr setup made has the new one. Setup leaves Seerr's choice as
    it is and says what to do, not only "custom server selection preserved"."""

    class Seerr:
        def __init__(self, linked='new-server'):
            self.headers = {}
            self.linked = linked

        def call(self, path, method='GET'):
            return {'/settings/public': {'initialized': True}, '/settings/jellyfin': self.linked}[path]

    def setUp(self):
        import json
        import tempfile

        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(__import__('shutil').rmtree, self.root)
        (self.root / 'appdata/seerr').mkdir(parents=True)
        (self.root / 'appdata/seerr/settings.json').write_text(json.dumps({'main': {'apiKey': 'k'}}))

    def said(self, text):
        self.assertIn('Seerr is linked to another Jellyfin server', text)
        self.assertIn("put Seerr's, Sonarr's and Radarr's back too, from the same night as Jellyfin's", text)
        self.assertIn('APP-BACKUPS.md, step 2', text)
        self.assertNotIn('custom server selection', text)

    def test_connecting_the_apps_says_what_to_do(self):
        client = self.Seerr({'serverId': 'new-server'})
        with self.assertRaises(media_libraries.SetupRequired) as raised:
            media_libraries.seerr(client, self.root, 'old-server', ['1', '2'], apply=False)
        self.said(str(raised.exception))

    def test_the_readiness_row_says_the_same(self):
        found = media_readiness.seerr_row(self.Seerr({'serverId': 'new-server'}), self.root, 'old-server', ['1', '2'])
        self.assertEqual(found['status'], 'needs_setup')
        self.said(found['reason'])
        # Without a Jellyfin ID to compare, NekoServer says it could not verify the link.
        self.assertIn(
            'could not verify',
            str(media_readiness.seerr_row(self.Seerr({'serverId': 'new-server'}), self.root, '', ['1', '2'])),
        )

    def test_a_seerr_not_linked_to_any_jellyfin_yet_is_told_to_finish_its_first_run(self):
        # A first-time Seerr has no ID: it is told to finish its first run, not to put
        # settings back.
        for linked in ({'serverId': ''}, {}, {'serverId': None}, None, []):
            with self.subTest(linked=linked):
                client = self.Seerr(linked)
                with self.assertRaises(media_libraries.SetupRequired) as raised:
                    media_libraries.seerr(client, self.root, 'this-server', ['1', '2'], apply=False)
                self.assertIn('not linked to a Jellyfin server yet', str(raised.exception))
                self.assertNotIn('another Jellyfin', str(raised.exception))
                row = media_readiness.seerr_row(self.Seerr(linked), self.root, 'this-server', ['1', '2'])
                self.assertEqual(row['reason'], media_libraries.SEERR_NOT_LINKED)

    def test_the_page_says_which_apps_go_back_together(self):
        page = (ROOT / 'APP-BACKUPS.md').read_text()
        self.assertIn('put all four back, from the same night', page)


if __name__ == '__main__':
    unittest.main()
