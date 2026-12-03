"""Streaming in Jellyfin what the server does not have: P2P Stream installed, and given
Prowlarr's download sources (Torrentio among them), its cache folder and its libraries."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import json
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import media_libraries
import media_readiness
import p2p_stream
from modules import onboarding

ID = p2p_stream.GUID.replace('-', '')
# Prowlarr's sources that are switched on, as prowlarr_sources gives them.
SOURCES = [{'id': 3, 'name': 'Torrentio'}, {'id': 7, 'name': 'YTS'}]
# The plugin's settings as a new install has them (its PluginConfiguration).
FRESH = {
    'Indexers': [],
    'TmdbApiKey': '',
    'DownloadPath': '',
    'CatalogPath': '',
    'MaxDiskGb': 30,
    'SearchMovieLibrary': 'P2P Movies',
    'SearchShowLibrary': 'P2P Shows',
    'TorrentNetwork': 'direct',
}


class Jellyfin:
    """Jellyfin with its plugins, its libraries, and P2P Stream's settings once installed."""

    def __init__(self, installed=True, status='Active', settings=None, own_tmdb=''):
        # Jellyfin's own TMDb plugin, with the key the person gave it (none by default).
        self.tmdb_plugin = {'TmdbApiKey': own_tmdb}
        self.plugins = [{'Id': ID, 'Name': 'P2P Stream', 'Status': status}] if installed else []
        self.repositories = []
        self.settings = json.loads(json.dumps(settings if settings is not None else FRESH))
        self.libraries = [{'Name': 'Films', 'Locations': ['/data/movies'], 'ItemId': 'a'}]
        self.calls = []

    def call(self, endpoint, method='GET', payload=None):
        self.calls.append((method, endpoint.split('?')[0]))
        if endpoint == '/Plugins':
            return self.plugins
        if endpoint == '/Repositories':
            if method == 'POST':
                self.repositories = payload
            return self.repositories
        if endpoint.startswith('/Packages/Installed/P2P%20Stream?'):
            self.plugins = [{'Id': ID, 'Name': 'P2P Stream', 'Status': 'Restart'}]
            return {}
        if endpoint == '/System/Restart':
            self.plugins = [{'Id': ID, 'Name': 'P2P Stream', 'Status': 'Active'}]
            return {}
        if endpoint == f'/Plugins/{p2p_stream.JELLYFIN_TMDB}/Configuration':
            return self.tmdb_plugin
        if endpoint == p2p_stream.settings_endpoint():
            if method == 'POST':
                self.settings = payload
                return None
            return json.loads(json.dumps(self.settings))
        if endpoint == '/Library/VirtualFolders' and method == 'GET':
            return self.libraries
        if endpoint.startswith('/Library/VirtualFolders?') and method == 'POST':
            query = dict(urllib.parse.parse_qsl(endpoint.split('?', 1)[1]))
            self.libraries.append({'Name': query['name'], 'Locations': [query['paths']], 'ItemId': query['name']})
            return None
        raise AssertionError(endpoint)

    def close(self):
        pass


class StreamingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'appdata' / 'jellyfin').mkdir(parents=True)
        (self.root / 'appdata' / 'prowlarr').mkdir(parents=True)
        (self.root / 'appdata' / 'prowlarr' / 'config.xml').write_text('<Config><ApiKey>pk</ApiKey></Config>')
        self.said = []

    def connect(self, jellyfin, apply=True, sources=SOURCES, typed=None, **more):
        ask = (lambda prompt: typed) if typed is not None else (lambda prompt: '')
        with mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=sources) as listed:
            rows = p2p_stream.connect(
                jellyfin, self.root, apply, ask=ask, log=self.said.append, clock=lambda: 0, sleep=lambda s: None, **more
            )
        self.listed = listed
        return rows

    def test_a_key_the_person_gave_jellyfin_is_used_and_not_asked_for(self):
        jellyfin = Jellyfin(own_tmdb=' their-key ')
        asked = []
        with mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES):
            [row] = p2p_stream.connect(jellyfin, self.root, True, ask=asked.append, log=self.said.append)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(jellyfin.settings['TmdbApiKey'], 'their-key')
        self.assertEqual(asked, [])

    def test_a_jellyfin_without_the_tmdb_plugin_still_asks(self):
        jellyfin = Jellyfin()
        jellyfin.tmdb_plugin = None  # its settings answer nothing usable
        [row] = self.connect(jellyfin, typed='typed-key')
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(jellyfin.settings['TmdbApiKey'], 'typed-key')

    def test_it_is_installed_and_finds_releases_through_every_prowlarr_source(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin, typed='tmdb-key')
        self.assertEqual((row['check'], row['status']), ('jellyfin:streaming', 'pass'))
        self.assertEqual(jellyfin.repositories[0]['Url'], p2p_stream.REPOSITORY)
        self.assertIn(('POST', '/System/Restart'), jellyfin.calls)
        self.listed.assert_called_once_with('pk')
        settings = jellyfin.settings
        self.assertEqual(
            settings['Indexers'],
            [
                {'Name': 'Prowlarr: Torrentio', 'Url': 'http://prowlarr:9696/3/api', 'ApiKey': 'pk', 'Enabled': True},
                {'Name': 'Prowlarr: YTS', 'Url': 'http://prowlarr:9696/7/api', 'ApiKey': 'pk', 'Enabled': True},
            ],
        )
        self.assertEqual((settings['DownloadPath'], settings['CatalogPath']), ('/data/streaming', '/config/p2pstream'))
        self.assertEqual(settings['TmdbApiKey'], 'tmdb-key')
        self.assertEqual(settings['TorrentNetwork'], 'direct')  # its own settings are kept
        # Where its search results go: two folders on the SSD and a library for each.
        for folder in ('P2P Movies', 'P2P Shows'):
            self.assertTrue((self.root / 'appdata/jellyfin/p2pstream' / folder).is_dir())
        names = {lib['Name']: lib['Locations'] for lib in jellyfin.libraries}
        self.assertEqual(names['Streaming films'], ['/config/p2pstream/P2P Movies'])
        self.assertEqual(names['Streaming shows'], ['/config/p2pstream/P2P Shows'])
        self.assertFalse([line for line in self.said if 'tmdb-key' in line])  # the key is never said

    def test_a_rerun_changes_nothing_and_keeps_the_persons_own_indexers(self):
        mine = {'Name': 'My Jackett', 'Url': 'http://jackett:9117/api', 'ApiKey': 'x', 'Enabled': True}
        old = {'Name': 'Prowlarr: Gone', 'Url': 'http://prowlarr:9696/1/api', 'ApiKey': 'pk', 'Enabled': True}
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'saved', 'Indexers': [mine, old]})
        self.connect(jellyfin)
        self.assertEqual(
            [i['Name'] for i in jellyfin.settings['Indexers']], ['My Jackett', 'Prowlarr: Torrentio', 'Prowlarr: YTS']
        )
        self.assertEqual(jellyfin.settings['TmdbApiKey'], 'saved')  # not asked again
        posts = len([c for c in jellyfin.calls if c[0] == 'POST'])
        self.connect(jellyfin)
        self.assertEqual(len([c for c in jellyfin.calls if c[0] == 'POST']), posts)

    def test_without_a_tmdb_key_it_says_how_to_get_one(self):
        [row] = self.connect(Jellyfin(), typed='')
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('themoviedb.org', row['reason'])

    def test_switched_off_nothing_is_installed_or_changed(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin, wanted=False)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(jellyfin.calls, [])

    def test_a_preview_changes_nothing(self):
        jellyfin = Jellyfin(installed=False)
        [row] = self.connect(jellyfin, apply=False)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertEqual([c for c in jellyfin.calls if c[0] == 'POST'], [])

    def test_it_never_holds_setup_up(self):
        self.assertIn('jellyfin:streaming', media_readiness.REPORTED_ONLY)
        self.assertIn('jellyfin:streaming', onboarding.EXTRAS)
        with mock.patch.object(p2p_stream, 'connect', side_effect=RuntimeError('jellyfin: HTTP 500')):
            [row] = media_libraries.streaming_rows(Jellyfin(), self.root, True, True)
        self.assertEqual(row['status'], 'fail')


class ProwlarrSourcesTests(unittest.TestCase):
    def test_only_the_switched_on_ones(self):
        listed = [{'id': 1, 'name': 'A', 'enable': True}, {'id': 2, 'name': 'B', 'enable': False}, {'name': 'bad'}]

        class Opener:
            def open(self, request, timeout):
                assert request.get_header('X-api-key') == 'pk'
                return io.BytesIO(json.dumps(listed).encode())

        self.assertEqual(p2p_stream.prowlarr_sources('pk', Opener()), [{'id': 1, 'name': 'A'}])

    def test_an_unreadable_settings_file_is_no_key(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(p2p_stream.prowlarr_key(d))


class RefreshTests(unittest.TestCase):
    """After the indexers step: streaming set up with the saved login, as the step that
    connects Jellyfin sets it up, also without a terminal (an upgrade from the dashboard):
    otherwise the search libraries are never made and Jellyfin's search finds nothing."""

    def test_new_sources_and_the_search_libraries_reach_jellyfin_and_a_failure_is_only_said(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'appdata/prowlarr').mkdir(parents=True)
            (Path(d) / 'appdata/jellyfin').mkdir(parents=True)
            (Path(d) / 'appdata/prowlarr/config.xml').write_text('<Config><ApiKey>pk</ApiKey></Config>')
            jellyfin, said = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'k'}), []
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in'),
                mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            ):
                p2p_stream.refresh_sources({'data_mount': d}, said.append, factory=lambda app: jellyfin)
            self.assertEqual(len(jellyfin.settings['Indexers']), 2)
            self.assertLessEqual({'Streaming films', 'Streaming shows'}, {f['Name'] for f in jellyfin.libraries})
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in', side_effect=RuntimeError('jellyfin: HTTP 401')),
            ):
                p2p_stream.refresh_sources({'data_mount': d}, said.append, factory=lambda app: jellyfin)
            self.assertIn('could not be set up yet', said[-1])


class DashboardKeyTests(unittest.TestCase):
    """Setup asks for the TMDB key only at a terminal, so an upgrade does not: the dashboard
    asks for it when the plugin has none, and gives it to the plugin."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for app in ('jellyfin', 'prowlarr'):
            (self.root / 'appdata' / app).mkdir(parents=True)
        (self.root / 'appdata/prowlarr/config.xml').write_text('<Config><ApiKey>pk</ApiKey></Config>')
        self.needed = self.root.joinpath(*p2p_stream.NEEDS_KEY)
        self.waiting = self.root.joinpath(*p2p_stream.KEY_WAITING)

    def give(self, jellyfin, said):
        with (
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
        ):
            return p2p_stream.give_key({'data_mount': str(self.root)}, said.append, factory=lambda app: jellyfin)

    def test_no_key_is_said_to_the_dashboard_and_the_pasted_one_reaches_the_plugin(self):
        jellyfin = Jellyfin()
        with mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES):
            p2p_stream.connect(jellyfin, self.root, True, ask=lambda prompt: '', log=lambda line: None)
        self.assertEqual(json.loads(self.needed.read_text()), {'needed': True})
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef\n')
        said = []
        self.assertEqual(self.give(jellyfin, said), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertFalse(self.waiting.exists())  # read once, then gone
        self.assertFalse(self.needed.exists())  # the dashboard stops asking
        self.assertFalse([line for line in said if '0123456789abcdef' in line])
        self.assertIn('has its TMDB key', said[-1])

    def test_a_key_that_could_not_be_given_is_removed_and_said(self):
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        said = []
        with mock.patch('account_store.get', return_value=None):
            self.assertEqual(p2p_stream.give_key({'data_mount': str(self.root)}, said.append), 1)
        self.assertFalse(self.waiting.exists())
        self.assertIn('could not take the key yet', said[-1])
        self.assertEqual(p2p_stream.give_key({'data_mount': str(self.root)}, said.append), 1)
        self.assertIn('No TMDB key is waiting', said[-1])

    def test_the_dashboard_service_gives_it(self):
        from modules import maintenance

        text = (ROOT / 'modules/maintenance.py').read_text()
        self.assertIn('p2p_stream.py set-key --config', text)
        self.assertTrue(hasattr(maintenance, 'run'))
        rust = (ROOT / 'runtime/src/control.rs').read_text()
        self.assertIn('"secrets/streaming-tmdb-key"', rust)
        self.assertEqual('/'.join(p2p_stream.KEY_WAITING), 'secrets/streaming-tmdb-key')
        self.assertIn('nekoserver-streaming-key.service', rust)
        collect = (ROOT / 'runtime/src/collect.rs').read_text()
        self.assertIn('/'.join(p2p_stream.NEEDS_KEY), collect)


if __name__ == '__main__':
    unittest.main()
