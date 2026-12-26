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
        # How many items Jellyfin lists in each library (by its ID).
        self.counts = {}
        self.calls = []
        # A slow Jellyfin: how often its list is read before a library it was asked for has
        # its ID, while the call that asked for it goes unanswered (None: answered at once).
        self.adding = None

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
            if self.adding is not None:
                self.adding -= 1
                if self.adding <= 0:
                    self.libraries[-1].setdefault('ItemId', self.libraries[-1]['Name'])
            return self.libraries
        if endpoint.startswith('/Library/VirtualFolders?') and method == 'POST':
            query = dict(urllib.parse.parse_qsl(endpoint.split('?', 1)[1]))
            made = {'Name': query['name'], 'Locations': [query['paths']]}
            self.libraries.append(made)
            if self.adding is not None:
                raise media_libraries.AppUnavailable('jellyfin')
            made['ItemId'] = query['name']
            return None
        if endpoint.startswith('/Items?') and method == 'GET':
            query = dict(urllib.parse.parse_qsl(endpoint.split('?', 1)[1]))
            self.count_asked = (query['Recursive'], query['Limit'])
            return {'Items': [], 'TotalRecordCount': self.counts.get(query['ParentId'], 0)}
        if endpoint == '/Library/Refresh' and method == 'POST':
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

    def connect(self, jellyfin, apply=True, sources=SOURCES, typed=None, checked=None, **more):
        ask = (lambda prompt: typed) if typed is not None else (lambda prompt: '')
        with (
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=sources) as listed,
            mock.patch.object(p2p_stream, 'tmdb_check', return_value=checked or p2p_stream.ACCEPTED),
        ):
            rows = p2p_stream.connect(
                jellyfin, self.root, apply, ask=ask, log=self.said.append, clock=lambda: 0, sleep=lambda s: None, **more
            )
        self.listed = listed
        return rows

    def test_a_prowlarr_switched_off_is_never_asked(self):
        # Downloads switched off: Prowlarr's key file stays, but Prowlarr is stopped. The
        # plugin is set up with its own sources instead of the step failing.
        jellyfin = Jellyfin()
        config = {'data_mount': str(self.root), 'media': {'services': ['jellyfin']}}
        with (
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(p2p_stream, 'tmdb_check', return_value=p2p_stream.ACCEPTED),
            mock.patch.object(p2p_stream, 'prowlarr_sources', side_effect=RuntimeError('refused')) as listed,
        ):
            given = p2p_stream.given_once(config, str(self.root), 'key', self.said.append, lambda app: jellyfin)
        listed.assert_not_called()
        self.assertEqual(given, (p2p_stream.ACCEPTED, None))
        self.assertEqual(jellyfin.settings['TmdbApiKey'], 'key')

    def test_a_prowlarr_switched_off_takes_its_sources_out(self):
        theirs = {'Name': 'Mine', 'Url': 'http://mine/api', 'ApiKey': 'm', 'Enabled': True}
        made = {'Name': 'Prowlarr: A', 'Url': p2p_stream.PROWLARR + '/1/api', 'ApiKey': 'pk', 'Enabled': True}
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'k', 'Indexers': [theirs, made]})
        [row] = self.connect(jellyfin, with_prowlarr=False)
        self.assertEqual(jellyfin.settings['Indexers'], [theirs])
        self.assertIn('only its own sources', row['reason'])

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

    def test_a_typed_key_tmdb_refuses_is_not_saved_and_the_dashboard_keeps_asking(self):
        jellyfin = Jellyfin()
        jellyfin.tmdb_plugin = None
        with mock.patch('builtins.print') as said:
            [row] = self.connect(jellyfin, typed='cut-short', checked=p2p_stream.REFUSED)
        said.assert_called_once_with(p2p_stream.NOT_ACCEPTED)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertFalse(jellyfin.settings.get('TmdbApiKey'))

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

    def test_libraries_made_now_are_scanned_once(self):
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'saved'})
        self.connect(jellyfin)
        self.assertEqual(jellyfin.calls.count(('POST', '/Library/Refresh')), 1)
        self.assertIn(
            'Jellyfin: it looks through its libraries now, so what you find and stream appears in them.', self.said
        )
        # Made and listing their titles: never scanned again.
        self.connect(jellyfin)
        self.assertEqual(jellyfin.calls.count(('POST', '/Library/Refresh')), 1)

    def test_a_library_jellyfin_adds_slowly_is_waited_for(self):
        # v2.0.0-rc.13 on 2026-12-21: Jellyfin was busy after its restarts and took longer
        # than one call is waited for, so streaming was left not set up.
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'saved'})
        jellyfin.adding = 3
        with mock.patch('time.sleep') as waited:
            [row] = self.connect(jellyfin)
        self.assertEqual(row['status'], 'pass')
        self.assertTrue(waited.called)
        self.assertEqual([f['Name'] for f in jellyfin.libraries], ['Films', 'Streaming films', 'Streaming shows'])
        self.assertEqual(jellyfin.calls.count(('POST', '/Library/Refresh')), 1)

    def test_a_library_jellyfin_never_adds_is_said_by_its_name(self):
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'saved'})
        jellyfin.adding = 10**6
        clock = iter(range(0, 10**6, 30))
        with (
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            mock.patch('time.monotonic', lambda: next(clock)),
            mock.patch('time.sleep'),
        ):
            [row] = media_libraries.streaming_rows(jellyfin, self.root, True, True, True)
        self.assertEqual(row['status'], 'fail')
        self.assertIn('did not finish adding the library "Streaming films" within 2 minutes', row['reason'])

    def test_a_library_that_lists_nothing_while_its_folder_holds_titles_is_scanned(self):
        # Made while empty, Jellyfin never made its folder, and the plugin's quick scan
        # never reached what it wrote there: a show, with its seasons and episodes.
        jellyfin = Jellyfin(settings={**FRESH, 'TmdbApiKey': 'saved'})
        self.connect(jellyfin)
        jellyfin.calls.clear()
        show = self.root / 'appdata/jellyfin/p2pstream/P2P Shows/Dark (2017) [tmdbid-70523]'
        for season, episode in (('Season 01', 'Dark S01E01.strm'), ('Season 02', 'Dark S02E01.strm')):
            (show / season).mkdir(parents=True)
            (show / season / episode).write_text('http://jellyfin:8096/P2PStream/play/x/tv/70523/1/1\n')
        jellyfin.counts = {'Streaming films': 0, 'Streaming shows': 0}
        self.connect(jellyfin)
        self.assertEqual(jellyfin.calls.count(('POST', '/Library/Refresh')), 1)
        self.assertEqual(jellyfin.count_asked, ('true', '0'))
        # Once Jellyfin lists them, nothing more; an empty folder needs no scan either.
        jellyfin.calls.clear()
        jellyfin.counts = {'Streaming films': 0, 'Streaming shows': 3}
        self.connect(jellyfin)
        self.assertNotIn(('POST', '/Library/Refresh'), jellyfin.calls)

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
            [row] = media_libraries.streaming_rows(Jellyfin(), self.root, True, True, True)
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
            config = {'data_mount': d, 'media': {'services': ['jellyfin', 'prowlarr']}}
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in'),
                mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            ):
                p2p_stream.refresh_sources(config, said.append, factory=lambda app: jellyfin)
            self.assertEqual(len(jellyfin.settings['Indexers']), 2)
            self.assertLessEqual({'Streaming films', 'Streaming shows'}, {f['Name'] for f in jellyfin.libraries})
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in', side_effect=RuntimeError('jellyfin: HTTP 401')),
            ):
                p2p_stream.refresh_sources(config, said.append, factory=lambda app: jellyfin)
            self.assertIn('is not set up yet', said[-1])

    def test_a_dashboard_answer_does_not_install_the_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'appdata/prowlarr').mkdir(parents=True)
            (Path(d) / 'appdata/prowlarr/config.xml').write_text('<Config><ApiKey>pk</ApiKey></Config>')
            jellyfin = Jellyfin(installed=False)
            config = {'data_mount': d, 'media': {'services': ['jellyfin', 'prowlarr']}}
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in'),
            ):
                p2p_stream.refresh_sources(config, [].append, factory=lambda app: jellyfin, installs=False)
            self.assertNotIn(('POST', '/System/Restart'), jellyfin.calls)
            self.assertEqual(jellyfin.plugins, [])

    def test_the_tmdb_key_left_for_later_is_not_asked_again(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'appdata/prowlarr').mkdir(parents=True)
            (Path(d) / 'appdata/jellyfin').mkdir(parents=True)
            (Path(d) / 'appdata/prowlarr/config.xml').write_text('<Config><ApiKey>pk</ApiKey></Config>')
            jellyfin = Jellyfin(settings=dict(FRESH))
            config = {'data_mount': d, 'media': {'services': ['jellyfin', 'prowlarr']}}
            with (
                mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
                mock.patch.object(media_libraries, 'sign_in'),
                mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
                mock.patch.object(p2p_stream, 'own_tmdb_key', return_value=None),
                mock.patch('sys.stdin.isatty', return_value=True),
                mock.patch('questions.ask', side_effect=AssertionError('asked again')),
            ):
                p2p_stream.refresh_sources(config, [].append, factory=lambda app: jellyfin)
            self.assertEqual(len(jellyfin.settings['Indexers']), 2)


class LibrarySyncUnitTests(unittest.TestCase):
    """What search adds reaches Jellyfin's libraries: the runtime's check starts whenever
    either search folder changes, only while streaming in Jellyfin is set up."""

    def setUp(self):
        from modules import maintenance

        self.maintenance = maintenance
        self.config = json.loads((ROOT / 'config.json').read_text())
        self.config['media'] = {'services': ['jellyfin', 'prowlarr']}

    def units(self, config):
        return self.maintenance.definitions(config, Path('/r/nekoserver-runtime'), Path('/etc/g.json'))

    def test_the_folders_are_watched_and_the_runtime_checks_them(self):
        units = self.units(self.config)
        watch = units['nekoserver-streaming-sync.path']
        for folder in ('P2P Movies', 'P2P Shows'):
            self.assertIn(f'PathChanged=/srv/nekoserver/appdata/jellyfin/p2pstream/{folder}\n', watch)
        self.assertIn('Unit=nekoserver-streaming-sync.service\n', watch)
        self.assertIn('WantedBy=paths.target', watch)
        # The watch is not recursive: the same check every 10 minutes catches a new episode
        # in a season folder that was there already.
        timer = units['nekoserver-streaming-sync.timer']
        for line in ('OnBootSec=5min', 'OnUnitActiveSec=10min', 'AccuracySec=1min'):
            self.assertIn(line + '\n', timer)
        self.assertIn('Unit=nekoserver-streaming-sync.service\n', timer)
        self.assertIn('WantedBy=timers.target', timer)
        sync = units['nekoserver-streaming-sync.service']
        self.assertIn('ExecStart=/r/nekoserver-runtime jellyfin-streaming-sync --config /etc/g.json\n', sync)
        self.assertIn('"jellyfin-streaming-sync" => streaming_sync::run', (ROOT / 'runtime/src/main.rs').read_text())
        off = self.units({**self.config, 'onboarding': {'streaming': False}})
        self.assertFalse([name for name in off if 'streaming-sync' in name])

    def test_switched_off_the_watch_and_its_timer_are_removed(self):
        calls = []

        def run(argv, **kw):
            calls.append(argv)

        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.maintenance, 'SYSTEMD_UNITS', Path(d)):
            self.maintenance.streaming_watch(self.config, run)
            self.assertEqual(
                calls,
                [
                    ['systemctl', 'enable', '--now', 'nekoserver-streaming-sync.path'],
                    ['systemctl', 'enable', '--now', 'nekoserver-streaming-sync.timer'],
                ],
            )
            calls.clear()
            for kind in ('path', 'timer', 'service'):
                (Path(d) / f'nekoserver-streaming-sync.{kind}').write_text('[Unit]\nDescription=NekoServer x\n')
            self.maintenance.streaming_watch({**self.config, 'onboarding': {'streaming': False}}, run)
            self.assertEqual(calls[0], ['systemctl', 'disable', '--now', 'nekoserver-streaming-sync.path'])
            self.assertEqual(calls[1], ['systemctl', 'disable', '--now', 'nekoserver-streaming-sync.timer'])
            self.assertEqual(calls[-1], ['systemctl', 'daemon-reload'])
            self.assertEqual(list(Path(d).iterdir()), [])
            calls.clear()
            self.maintenance.streaming_watch({**self.config, 'onboarding': {'streaming': False}}, run)
            self.assertEqual(calls, [])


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
        self.config = {'data_mount': str(self.root), 'media': {'services': ['jellyfin', 'prowlarr']}}

    def test_switched_off_the_warning_goes_and_nothing_is_installed(self):
        # Streaming switched off after the dashboard asked for a key: the next setup run
        # takes the warning away, and a key pasted anyway installs nothing.
        p2p_stream.key_needed(self.root, True)
        rows = p2p_stream.connect(Jellyfin(), self.root, True, wanted=False)
        self.assertEqual(rows[0]['status'], 'pass')
        self.assertFalse(self.needed.exists())
        p2p_stream.key_needed(self.root, True)
        self.waiting.parent.mkdir(parents=True, exist_ok=True)
        self.waiting.write_text('key')
        self.config['onboarding'] = {'streaming': False}
        jellyfin = Jellyfin(installed=False)
        self.assertEqual(self.give(jellyfin, []), 1)
        self.assertEqual(jellyfin.calls, [])
        self.assertFalse(self.needed.exists() or self.waiting.exists())

    def give(self, jellyfin, said, checked=p2p_stream.ACCEPTED):
        with (
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            mock.patch.object(p2p_stream, 'tmdb_check', return_value=checked),
        ):
            return p2p_stream.give_key(self.config, said.append, factory=lambda app: jellyfin, sleep=lambda s: None)

    def test_a_key_tmdb_refuses_is_not_saved_and_the_card_stays(self):
        jellyfin = Jellyfin()
        with mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES):
            p2p_stream.connect(jellyfin, self.root, True, ask=lambda prompt: '', log=lambda line: None)
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdee\n')
        said = []
        self.assertEqual(self.give(jellyfin, said, checked=p2p_stream.REFUSED), 1)
        self.assertFalse(jellyfin.settings.get('TmdbApiKey'))
        self.assertTrue(self.needed.exists())  # the dashboard goes on asking, and says why
        self.assertIn('TMDB did not accept that key', json.loads(self.needed.read_text())['why'])
        self.assertIn('TMDB did not accept that key', said[-1])
        self.assertFalse(self.waiting.exists())

    def test_a_new_key_pasted_replaces_the_one_the_plugin_has(self):
        jellyfin = Jellyfin()
        jellyfin.settings['TmdbApiKey'] = 'ffffffffffffffffffffffffffffffff'
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef\n')
        self.assertEqual(self.give(jellyfin, []), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')

    def test_tmdb_is_asked_about_the_key_and_only_401_refuses_it(self):
        import outside_request

        asked = []

        def send(url, headers=None):
            asked.append((url, headers))
            return answer

        for answer, said in (
            ((outside_request.REFUSED, 401), p2p_stream.REFUSED),
            ((outside_request.ACCEPTED, 200), p2p_stream.ACCEPTED),
            ((outside_request.UNREACHABLE, None), p2p_stream.UNCHECKED),
            ((outside_request.REFUSED, 503), p2p_stream.UNCHECKED),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(p2p_stream.tmdb_check('abc', send), said)
        self.assertEqual(asked[0], ('https://api.themoviedb.org/3/configuration?api_key=abc', None))

    def test_the_long_read_access_token_goes_in_the_header(self):
        import outside_request

        asked = []

        def send(url, headers=None):
            asked.append((url, headers))
            return outside_request.ACCEPTED, 200

        token = 'eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJ4In0.c2lnbmF0dXJl'
        self.assertEqual(p2p_stream.tmdb_check(token, send), p2p_stream.ACCEPTED)
        self.assertEqual(asked, [('https://api.themoviedb.org/3/configuration', {'Authorization': f'Bearer {token}'})])

    def test_a_key_that_could_not_be_checked_is_saved_and_said_so(self):
        jellyfin = Jellyfin()
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef\n')
        said = []
        self.assertEqual(self.give(jellyfin, said, checked=p2p_stream.UNCHECKED), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertTrue(any('saved, but not checked' in line for line in said), said)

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

    def test_a_key_that_could_not_be_given_is_kept_and_the_dashboard_says_why(self):
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        said, slept = [], []
        with mock.patch('account_store.get', return_value=None):
            given = p2p_stream.give_key(self.config, said.append, sleep=slept.append)
        self.assertEqual(given, 1)
        self.assertEqual(len(slept), p2p_stream.TRIES - 1)  # tried again while Jellyfin is busy
        self.assertTrue(self.waiting.exists())  # kept for the next try
        self.assertIn('could not take the key yet', said[-1])
        why = json.loads(self.needed.read_text())['why']
        self.assertIn("Jellyfin's login is not saved yet", why)
        self.assertIn('The key is saved', why)

    def test_a_key_kept_while_jellyfin_was_busy_is_given_by_the_next_setup(self):
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        jellyfin = Jellyfin()
        with (
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            mock.patch.object(p2p_stream, 'tmdb_check', return_value=p2p_stream.ACCEPTED),
        ):
            p2p_stream.connect(jellyfin, self.root, True, ask=lambda prompt: '', log=lambda line: None)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertFalse(self.waiting.exists())
        self.assertFalse(self.needed.exists())

    def test_a_key_pasted_again_while_jellyfin_is_busy_is_the_one_given(self):
        jellyfin = Jellyfin()
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdee')
        real = p2p_stream.connect

        def pasted_again(*args, **kwargs):
            if self.waiting.read_text().endswith('ee'):
                self.waiting.write_text('0123456789abcdef0123456789abcdef')
                raise RuntimeError('Jellyfin is restarting')
            return real(*args, **kwargs)

        with mock.patch.object(p2p_stream, 'connect', side_effect=pasted_again):
            self.assertEqual(self.give(jellyfin, []), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')

    def test_a_busy_jellyfin_that_answers_on_a_later_try_takes_the_key(self):
        jellyfin = Jellyfin()
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        real = p2p_stream.connect
        tries = []

        def busy_once(*args, **kwargs):
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError('Jellyfin is restarting')
            return real(*args, **kwargs)

        with mock.patch.object(p2p_stream, 'connect', side_effect=busy_once):
            self.assertEqual(self.give(jellyfin, []), 0)
        self.assertEqual(len(tries), 2)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertFalse(self.waiting.exists())

    def test_a_key_another_job_gave_while_jellyfin_was_busy_is_not_called_refused(self):
        jellyfin = Jellyfin()
        self.waiting.parent.mkdir(parents=True)
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        real = p2p_stream.connect

        def given_meanwhile(*args, **kwargs):
            if self.waiting.exists():  # an upgrade gives the key and removes its file
                self.waiting.unlink()
                raise RuntimeError('Jellyfin is restarting')
            return real(*args, **kwargs)

        with (
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p'}),
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(p2p_stream, 'prowlarr_sources', return_value=SOURCES),
            mock.patch.object(p2p_stream, 'connect', side_effect=given_meanwhile),
            mock.patch.object(
                p2p_stream, 'tmdb_check', side_effect=lambda key: key and p2p_stream.ACCEPTED or p2p_stream.REFUSED
            ),
        ):
            self.assertEqual(
                p2p_stream.give_key(self.config, [].append, factory=lambda app: jellyfin, sleep=lambda s: None), 0
            )
        self.assertFalse(self.needed.exists())

    def test_a_key_left_where_older_releases_put_it_is_taken_too(self):
        old = self.root.joinpath(*p2p_stream.KEY_OLD)
        old.parent.mkdir(parents=True)
        old.write_text('0123456789abcdef0123456789abcdef\n')
        jellyfin = Jellyfin()
        said = []
        self.assertEqual(self.give(jellyfin, said), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertFalse(old.exists())

    def test_the_new_place_wins_and_both_are_removed(self):
        old = self.root.joinpath(*p2p_stream.KEY_OLD)
        self.waiting.parent.mkdir(parents=True)
        old.write_text('ffffffffffffffffffffffffffffffff')
        self.waiting.write_text('0123456789abcdef0123456789abcdef')
        jellyfin = Jellyfin()
        self.assertEqual(self.give(jellyfin, []), 0)
        self.assertEqual(jellyfin.settings['TmdbApiKey'], '0123456789abcdef0123456789abcdef')
        self.assertFalse(old.exists())
        self.assertFalse(self.waiting.exists())
        self.assertTrue(self.waiting.parent.is_dir())  # the folder stays for the next key

    def test_streaming_is_set_up_with_jellyfin_unless_switched_off(self):
        on = {'media': {'services': ['jellyfin', 'prowlarr']}}
        self.assertTrue(p2p_stream.wanted(on))
        self.assertFalse(p2p_stream.wanted({**on, 'onboarding': {'streaming': False}}))
        self.assertFalse(p2p_stream.wanted({'media': {'services': ['navidrome']}}))

    def test_the_dashboard_service_gives_it(self):
        from modules import maintenance

        text = (ROOT / 'modules/maintenance.py').read_text()
        self.assertIn('p2p_stream.py set-key --config', text)
        self.assertTrue(hasattr(maintenance, 'run'))
        rust = (ROOT / 'runtime/src/control.rs').read_text()
        # One place for where the key waits (shared.json), read by both halves.
        self.assertIn('SHARED["streaming_key"]', rust)
        self.assertEqual('/'.join(p2p_stream.KEY_WAITING), 'secrets/streaming-key/tmdb-key')
        self.assertEqual('/'.join(p2p_stream.KEY_OLD), 'secrets/streaming-tmdb-key')
        self.assertIn('nekoserver-streaming-key.service', rust)
        collect = (ROOT / 'runtime/src/collect.rs').read_text()
        self.assertIn('/'.join(p2p_stream.NEEDS_KEY), collect)


if __name__ == '__main__':
    unittest.main()
