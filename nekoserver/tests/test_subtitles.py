"""Automatic subtitles (SUBTITLES.md): Bazarr comes with Sonarr and Radarr "as a must",
on new servers and on every server that upgrades; it is given the server's language and
English; it is linked to Sonarr and Radarr through its settings API, the first run sending
everything and later runs only the link; it gets a login like Sonarr's; and a guard stops
it when a failed upgrade puts back a release that does not know it.

Bazarr's API is a stand-in here (FakeBazarr); the real-apps run checks the real one."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_setup  # noqa: E402
import bazarr_setup  # noqa: E402
import config_checks  # noqa: E402
import neko_common  # noqa: E402
import subtitles  # noqa: E402
from media_libraries import SetupRequired  # noqa: E402

KEY = 'ab' * 16  # a made-up key in the form Bazarr writes (32 hex letters)
# The media apps as 1.2.10 and every 2.0 release candidate saved them: no Bazarr.
BEFORE_BAZARR = ['jellyfin', 'navidrome', 'sonarr', 'radarr', 'lidarr', 'prowlarr', 'seerr', 'qbittorrent']
SHIPPED = json.loads((ROOT / 'config.json').read_text())['media']['services']


def settings(services, **more):
    return {'media': {'services': list(services)}, **more}


class MustTests(unittest.TestCase):
    """The owner's "as a must": no question, no settings migration, one rule."""

    def test_bazarr_comes_with_sonarr_or_radarr_on_every_server(self):
        apps = neko_common.media_services
        self.assertIn('bazarr', SHIPPED)  # a new server lists it
        self.assertIn('bazarr', apps(settings(SHIPPED)))
        # An upgrade from 1.2.10 or a 2.0 release candidate: the saved list has no Bazarr.
        self.assertEqual(apps(settings(BEFORE_BAZARR)), [*BEFORE_BAZARR, 'bazarr'])
        self.assertIn('bazarr', apps(settings(['jellyfin', 'sonarr'])))
        self.assertIn('bazarr', apps(settings(['jellyfin', 'radarr'])))
        # Without Sonarr and Radarr there is nothing for it to find subtitles for (D2).
        self.assertNotIn('bazarr', apps(settings(['jellyfin', 'navidrome', 'lidarr'])))
        self.assertNotIn('bazarr', apps(settings(['sonarr', 'radarr'])))  # no Jellyfin
        self.assertNotIn('bazarr', apps(settings(['jellyfin', 'bazarr'])))
        off = {'media_apps': {'movies': True, 'movies_downloads': False}}
        self.assertEqual(apps(settings(SHIPPED, **off)), ['jellyfin', 'navidrome', 'lidarr', 'prowlarr', 'qbittorrent'])

    def test_never_without_jellyfin(self):
        # The owner's rule: a server without Jellyfin is not given it, nor its subtitles.
        # Today Sonarr and Radarr come only with Jellyfin's group, but a list written by
        # hand ("services" under "media" wins over the groups) can hold them without it.
        apps = neko_common.media_services
        self.assertEqual(
            apps(settings(['sonarr', 'radarr', 'prowlarr', 'qbittorrent'])),
            ['sonarr', 'radarr', 'prowlarr', 'qbittorrent'],
        )
        self.assertEqual(apps(settings(['sonarr', 'radarr', 'bazarr'])), ['sonarr', 'radarr'])
        self.assertEqual(apps(settings(['jellyfin'])), ['jellyfin'])
        self.assertEqual(apps(settings(['jellyfin', 'navidrome', 'bazarr'])), ['jellyfin', 'navidrome'])

    def test_jellyfin_added_later_brings_bazarr_with_it(self):
        import add_apps

        config = json.loads((ROOT / 'config.json').read_text())
        config['media']['services'] = ['sonarr', 'radarr', 'prowlarr', 'seerr', 'qbittorrent']
        self.assertNotIn('bazarr', neko_common.media_services(config))
        add_apps.switch_on(config, 'media_movies', True)  # the Add apps page's Films and shows
        self.assertIn('jellyfin', config['media']['services'])
        self.assertIn('bazarr', neko_common.media_services(config))

    def test_only_the_hidden_setting_leaves_it_out(self):
        apps = neko_common.media_services
        hidden = {'subtitles': {'wanted': False}}
        self.assertNotIn('bazarr', apps(settings(SHIPPED, **hidden)))
        self.assertNotIn('bazarr', apps(settings(BEFORE_BAZARR, **hidden)))
        # Anything but false keeps it (the setup checks refuse a value that is not a switch).
        for kept in ({}, {'subtitles': {}}, {'subtitles': {'wanted': True}}, {'subtitles': {'languages': ['en']}}):
            self.assertIn('bazarr', apps(settings(BEFORE_BAZARR, **kept)))
        with self.assertRaisesRegex(RuntimeError, 'must be true or false'):
            config_checks.check_subtitles({'subtitles': {'wanted': 'no'}})

    def test_the_setup_checks_take_the_list_with_and_without_it(self):
        import installer

        self.assertIsNone(installer.services_problem(SHIPPED))
        self.assertIsNone(installer.services_problem(BEFORE_BAZARR))
        # The settings group is known, so it is never warned about as a typing mistake.
        template = json.loads((ROOT / 'config.json').read_text())
        config = {**template, 'subtitles': {'wanted': False, 'languages': ['he', 'en']}}
        self.assertEqual(config_checks.unknown_settings(config, template), [])


class LanguageTests(unittest.TestCase):
    """D3: the server's language, then English; saved where the owner can change it."""

    def locale(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'locale.conf'
        if text is not None:
            path.write_text(text)
        return (path,)

    def test_linux_language_first_then_the_time_zone_then_english(self):
        cases = [
            ('LANG=he_IL.UTF-8\n', 'UTC', ['he', 'en']),
            ('LANG="fr_FR.UTF-8"\n', 'Asia/Jerusalem', ['fr', 'en']),
            ('LANG=iw_IL.UTF-8\n', 'UTC', ['he', 'en']),  # Hebrew's old code
            ('LANG=en_US.UTF-8\n', 'Asia/Jerusalem', ['he', 'en']),  # English Linux in Israel
            (None, 'Asia/Jerusalem', ['he', 'en']),  # no language set
            ('LANG=C.UTF-8\n', 'Europe/Berlin', ['de', 'en']),
            ('LANG=en_GB.UTF-8\n', 'Europe/London', ['en']),
            ('LANG=xx_YY.UTF-8\n', 'America/New_York', ['en']),  # a language NekoServer does not know
        ]
        for text, zone, expected in cases:
            with self.subTest(text=text, zone=zone):
                config = {'timezone': zone}
                with mock.patch.object(subtitles, 'host_timezone', return_value=zone):
                    self.assertEqual(subtitles.subtitle_languages(config, self.locale(text)), expected)

    def test_the_rule_is_a_table_of_known_languages(self):
        self.assertEqual(subtitles.ZONE_LANGUAGES['Asia/Jerusalem'], 'he')
        self.assertLessEqual(set(subtitles.ZONE_LANGUAGES.values()), set(subtitles.LANGUAGE_NAMES))
        self.assertEqual(subtitles.languages_said(['he', 'en']), 'Hebrew and English')

    def test_saved_languages_win_and_are_saved_once(self):
        config = {'timezone': 'Asia/Jerusalem'}
        with mock.patch.object(subtitles, 'host_timezone', return_value='Asia/Jerusalem'):
            self.assertTrue(subtitles.remember_languages(config, self.locale(None)))
            self.assertEqual(config['subtitles'], {'languages': ['he', 'en']})
            self.assertFalse(subtitles.remember_languages(config, self.locale('LANG=fr_FR.UTF-8\n')))
        config['subtitles']['languages'] = ['en', 'he', 'ar']  # the owner's own choice
        self.assertEqual(subtitles.subtitle_languages(config, self.locale('LANG=fr_FR.UTF-8\n')), ['en', 'he', 'ar'])

    def test_a_wrong_saved_list_is_said_plainly(self):
        for wrong in ('he', [], ['he', 'he'], ['hebrew'], ['he'] * 2 + ['en', 'fr', 'de', 'it']):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(RuntimeError, 'not a list NekoServer can use'):
                config_checks.check_subtitles({'subtitles': {'languages': wrong}})


class SeedTests(unittest.TestCase):
    """Bazarr's settings file, with its key, written before its first start."""

    def test_written_once_for_the_apps_user_and_never_over_a_file_there(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(bazarr_setup.os, 'chown') as chown:
            app = Path(folder) / 'bazarr'
            app.mkdir()
            self.assertTrue(bazarr_setup.seed(app, 1000, 1000, make_key=lambda size: KEY))
            written = app / 'config' / 'config.yaml'
            self.assertEqual(written.read_text(), f'auth:\n  apikey: {KEY}\n')
            self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
            chown.assert_called_with(written, 1000, 1000, follow_symlinks=False)
            written.write_text('auth:\n  apikey: ffffffffffffffffffffffffffffffff\n')
            self.assertFalse(bazarr_setup.seed(app, 1000, 1000, make_key=lambda size: KEY))
            self.assertIn('ffff', written.read_text())

    def test_the_key_is_read_from_the_auth_section_only(self):
        text = (
            'general:\n  ip: 0.0.0.0\nsonarr:\n  apikey: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n'
            f"auth:\n  type: form\n  apikey: '{KEY}'\n  username: neko\nradarr:\n  apikey: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n"
        )
        self.assertEqual(bazarr_setup.auth_key(text), KEY)
        self.assertIsNone(bazarr_setup.auth_key('sonarr:\n  apikey: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n'))
        self.assertIsNone(bazarr_setup.auth_key('auth:\n  apikey: not-a-key\n'))
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(SetupRequired, "hasn't written its settings file yet"):
                bazarr_setup.bazarr_key(root)
            path = Path(root) / 'appdata' / 'bazarr' / 'config' / 'config.yaml'
            path.parent.mkdir(parents=True)
            path.write_text(text)
            self.assertEqual(bazarr_setup.bazarr_key(root), KEY)
            path.write_text('auth:\n  apikey:\n')
            with self.assertRaisesRegex(RuntimeError, 'no API key'):
                bazarr_setup.bazarr_key(root)


class FakeBazarr:
    """Bazarr's API as setup uses it: its settings, its language profiles, its health and
    its sign-in, kept in memory. Every request is noted."""

    def __init__(self, profiles=(), auth_type=None, username=''):
        self.headers = {}
        self.jar = set()
        self.sent = []  # the forms posted to the settings
        self.settings = {
            'general': {'use_sonarr': False, 'use_radarr': False},
            'sonarr': {'ip': '127.0.0.1', 'port': 8989, 'apikey': ''},
            'radarr': {'ip': '127.0.0.1', 'port': 7878, 'apikey': ''},
            'auth': {'type': auth_type, 'username': username, 'password': '', 'apikey': KEY},
        }
        self.profiles = [dict(p) for p in profiles]
        self.health = {'data': []}
        self.password = None
        self.keeps = True  # False: Bazarr loses what it is sent (read back differs)

    def call(self, endpoint, method='GET', payload=None, form=None, raw=False, headers=None):
        if endpoint == bazarr_setup.SETTINGS_API and method == 'POST':
            return self.save(list(form.items()) if isinstance(form, dict) else list(form))
        if endpoint == account_setup.BAZARR_LOGIN:
            return self.login(form)
        if endpoint == '/':
            return self.page()
        assert self.headers.get('X-API-KEY') == KEY, 'the API is asked without its key'
        return {
            bazarr_setup.SETTINGS_API: lambda: json.loads(json.dumps(self.settings)),
            bazarr_setup.PROFILES_API: lambda: json.loads(json.dumps(self.profiles)),
            bazarr_setup.HEALTH_API: lambda: self.health,
        }[endpoint]()

    def save(self, fields):
        assert self.headers.get('X-API-KEY') == KEY
        self.sent.append(fields)
        for name, value in fields:
            if name == 'languages-profiles':
                self.profiles = json.loads(value)
            elif name.startswith('settings-') and self.keeps:
                _, section, key = name.split('-', 2)
                value = {'true': True, 'false': False}.get(value, value)
                value = int(value) if key == 'port' else value
                if key == 'password':
                    self.password = value
                    value = 'pbkdf2:hashed'
                self.settings.setdefault(section, {})[key] = value
        return b''

    def login(self, form):
        if self.settings['auth']['type'] != 'form':
            raise account_setup.HTTPFailure(405)
        if (form['username'], form['password']) != (self.settings['auth']['username'], self.password):
            raise account_setup.HTTPFailure(401)
        self.jar.add('session')
        return b''

    def page(self):
        auth = self.settings['auth']['type']
        let_in = auth in (None, 'None') or 'session' in self.jar or self.headers.get('Authorization')
        inject = {'baseUrl': '', **({'apiKey': KEY} if let_in else {})}
        return b'<script>window.Bazarr = ' + json.dumps(inject).encode() + b';</script>'

    def close(self):
        pass

    def form(self, run=-1):
        return dict(self.sent[run])


def keys(root, app):
    return {'sonarr': 'S' * 32, 'radarr': 'R' * 32}[app]


class ConnectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings_file = self.root / 'appdata' / 'bazarr' / 'config' / 'config.yaml'
        settings_file.parent.mkdir(parents=True)
        settings_file.write_text(f'auth:\n  apikey: {KEY}\n')
        self.config = {'data_mount': str(self.root), 'subtitles': {'languages': ['he', 'en']}}

    def configure(self, bazarr, apps=('jellyfin', 'sonarr', 'radarr', 'bazarr'), apply=True):
        with mock.patch('builtins.print') as said:
            rows = bazarr_setup.configure(self.root, apply, apps, self.config, lambda *_: bazarr, keys)
        self.said = [str(c.args[0]) for c in said.call_args_list]
        return rows

    def test_the_first_run_links_sonarr_and_radarr_and_gives_languages_and_sources(self):
        bazarr = FakeBazarr()
        rows = self.configure(bazarr)
        self.assertEqual(
            rows, [{'check': 'bazarr:connected', 'status': 'pass'}, {'check': 'bazarr:health', 'status': 'pass'}]
        )
        sent = bazarr.sent[0]
        form = dict(sent)
        for app, port, key in (('sonarr', '8989', 'S' * 32), ('radarr', '7878', 'R' * 32)):
            self.assertEqual(form[f'settings-general-use_{app}'], 'true')
            self.assertEqual(form[f'settings-{app}-ip'], app)  # by name, on the apps' network
            self.assertEqual((form[f'settings-{app}-port'], form[f'settings-{app}-apikey']), (port, key))
        self.assertEqual(
            [v for n, v in sent if n == 'settings-general-enabled_providers'], list(bazarr_setup.PROVIDERS)
        )
        # Bazarr answers only under the names its page is opened by, also for setup itself.
        names = [v for n, v in sent if n == 'settings-general-allowed_hosts']
        self.assertEqual(names, ['127.0.0.1', 'localhost'])
        self.assertIn(urlsplit(account_setup.Client('bazarr').base).hostname, names)
        self.assertEqual([v for n, v in sent if n == 'languages-enabled'], ['he', 'en'])
        self.assertEqual(form['settings-backup-frequency'], 'Manually')  # NekoServer's backup covers it (D8)
        (profile,) = bazarr.profiles
        self.assertEqual((profile['profileId'], profile['name']), (1, 'NekoServer'))
        self.assertEqual([item['language'] for item in profile['items']], ['he', 'en'])
        for kind in ('serie', 'movie'):
            self.assertEqual(form[f'settings-general-{kind}_default_enabled'], 'true')
            self.assertEqual(form[f'settings-general-{kind}_default_profile'], '1')
        record = json.loads((self.root / 'appdata' / 'bazarr' / 'nekoserver-connected.json').read_text())
        self.assertEqual(record, {'format': 'neko-bazarr-connected-v1', 'profile': 1, 'languages': ['he', 'en']})
        self.assertIn('Bazarr finds Hebrew and English subtitles', self.said[0])
        self.assertEqual(self.said[1], neko_common.SOURCES_ADVICE)

    def slow(self, bazarr, failures, code=0):
        """Bazarr saves what it is sent, but its first `failures` answers do not arrive."""
        real, left = bazarr.call, [failures]

        def call(endpoint, method='GET', **kwargs):
            answer = real(endpoint, method, **kwargs)
            if method == 'POST' and left[0]:
                left[0] -= 1
                raise account_setup.HTTPFailure(code)
            return answer

        bazarr.call = call
        return bazarr

    def test_a_bazarr_still_starting_is_asked_again(self):
        bazarr = self.slow(FakeBazarr(), 2)
        with mock.patch.object(bazarr_setup.connect_when_ready, '__defaults__', (mock.Mock(),)):
            self.assertEqual(self.configure(bazarr)[0]['status'], 'pass')
        self.assertEqual(len(bazarr.profiles), 1)  # what a lost answer saved is not made twice

    def test_one_that_never_gets_ready_is_said_to_be_starting(self):
        waited = mock.Mock()
        with mock.patch.object(bazarr_setup.connect_when_ready, '__defaults__', (waited,)):
            rows = self.configure(self.slow(FakeBazarr(), 99, code=500))
            self.assertEqual((rows[0]['status'], rows[0]['reason']), ('needs_setup', bazarr_setup.STILL_STARTING))
            self.assertEqual([c.args[0] for c in waited.call_args_list], list(bazarr_setup.RETRY_AFTER))
            waited.reset_mock()
            refused = self.configure(self.slow(FakeBazarr(), 99, code=400))  # an answer: no reason to wait
        self.assertEqual(refused[0]['status'], 'fail')
        waited.assert_not_called()

    def test_a_later_run_sends_only_the_link_and_keeps_the_persons_changes(self):
        bazarr = FakeBazarr()
        self.configure(bazarr)
        bazarr.profiles[0]['items'].append({'id': 3, 'language': 'fr'})  # changed in Bazarr's own page
        self.configure(bazarr)
        later = bazarr.form()
        self.assertEqual(later['settings-sonarr-apikey'], 'S' * 32)
        self.assertFalse(
            any(name.startswith(('languages-', 'settings-general-enabled')) for name, _ in bazarr.sent[-1])
        )
        self.assertEqual(len(bazarr.profiles[0]['items']), 3)
        self.assertNotIn('settings-general-allowed_hosts', later)  # a name the person added stays

    def test_languages_changed_in_the_settings_are_sent_again_beside_the_persons_profiles(self):
        mine = {'profileId': 1, 'name': 'Mine', 'items': [{'id': 1, 'language': 'ja'}], 'cutoff': None}
        bazarr = FakeBazarr(profiles=[mine])
        self.configure(bazarr)
        self.assertEqual([p['profileId'] for p in bazarr.profiles], [1, 2])  # a new id beside the person's
        self.config['subtitles']['languages'] = ['en']
        self.configure(bazarr)
        self.assertEqual([p['name'] for p in bazarr.profiles], ['Mine', 'NekoServer'])
        self.assertEqual([i['language'] for i in bazarr.profiles[1]['items']], ['en'])
        self.assertEqual([v for n, v in bazarr.sent[-1] if n == 'languages-enabled'], ['en', 'ja'])
        self.assertNotIn('settings-general-enabled_providers', bazarr.form())  # sources only the first time

    def test_only_sonarr_switches_radarr_off(self):
        bazarr = FakeBazarr()
        self.configure(bazarr, apps=('jellyfin', 'sonarr', 'bazarr'))
        form = bazarr.form(0)
        self.assertEqual((form['settings-general-use_sonarr'], form['settings-general-use_radarr']), ('true', 'false'))
        self.assertNotIn('settings-radarr-apikey', form)

    def test_problems_are_rows_with_their_reason(self):
        lost = FakeBazarr()
        lost.keeps = False
        (row,) = self.configure(lost)
        self.assertEqual(row['status'], 'fail')
        self.assertIn("didn't keep a setting", row['reason'])
        (self.root / 'appdata' / 'bazarr' / 'config' / 'config.yaml').unlink()
        (row,) = self.configure(FakeBazarr())
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn("hasn't written its settings file yet", row['reason'])
        self.assertEqual(self.configure(FakeBazarr(), apps=('jellyfin', 'sonarr')), [])

    def test_a_preview_sends_nothing(self):
        bazarr = FakeBazarr()
        (row,) = self.configure(bazarr, apply=False)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertEqual(bazarr.sent, [])

    def test_no_subtitle_found_is_never_a_failure(self):
        # Bazarr's own problems are shown, never counted: a source paused for a while, or
        # nothing found yet, never holds setup (or an upgrade) up.
        import media_readiness

        bazarr = FakeBazarr()
        bazarr.health = {'data': [{'object': 'Wizdom', 'issue': 'Throttled for 1 hour'}]}
        rows = self.configure(bazarr)
        self.assertEqual(rows[1]['status'], 'needs_setup')
        self.assertEqual(rows[1]['reason'], 'Bazarr reports a problem: Wizdom: Throttled for 1 hour')
        self.assertIn(bazarr_setup.HEALTH_CHECK, media_readiness.REPORTED_ONLY)
        self.assertIn('jellyfin:subtitles', media_readiness.REPORTED_ONLY)


class LoginTests(unittest.TestCase):
    """Bazarr's login, made like Sonarr's: its sign-in page, proved in a session of its own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'appdata' / 'bazarr' / 'config' / 'config.yaml'
        path.parent.mkdir(parents=True)
        path.write_text(f'auth:\n  apikey: {KEY}\n')
        self.config = {'data_mount': folder.name}

    def test_a_new_login_is_made_and_its_password_proved(self):
        bazarr = FakeBazarr()
        entry = {'username': 'neko', 'password': 'pw-1', 'allow_create': True}
        self.assertIsNone(account_setup.bazarr(bazarr, entry, self.config))
        self.assertEqual(bazarr.settings['auth']['type'], 'form')
        self.assertEqual(bazarr.password, 'pw-1')
        self.assertIn('session', bazarr.jar)
        self.assertNotIn('X-API-KEY', bazarr.headers)  # proved without the key

    def test_a_login_there_already_is_only_checked(self):
        bazarr = FakeBazarr(auth_type='form', username='neko')
        bazarr.password = 'pw-1'
        entry = {'username': 'neko', 'password': 'pw-1', 'allow_create': False}
        self.assertIsNone(account_setup.bazarr(bazarr, entry, self.config))
        self.assertEqual(bazarr.sent, [])
        with self.assertRaises(account_setup.HTTPFailure):
            account_setup.bazarr(bazarr, {**entry, 'password': 'wrong'}, self.config)
        of_mary = FakeBazarr(auth_type='form', username='mary')
        with self.assertRaises(RuntimeError):
            account_setup.bazarr(of_mary, entry, self.config)

    def test_let_in_without_a_password_is_said_by_a_code(self):
        bazarr = FakeBazarr(auth_type='form', username='neko')
        bazarr.page = lambda: b'window.Bazarr = {"apiKey": "' + KEY.encode() + b'"}'
        entry = {'username': 'neko', 'password': 'pw-1', 'allow_create': False}
        note = account_setup.bazarr(bazarr, entry, self.config)
        self.assertEqual(note, account_setup.NOT_TRIED_LET_IN)
        self.assertIn('Bazarr lets this server in', account_setup.note_words('bazarr', note))

    def test_bazarr_has_a_login_a_health_page_and_a_browser_check(self):
        import account_store
        import browser_signin

        self.assertIn('bazarr', account_store.APPS)
        self.assertEqual(account_store.APPS['bazarr'][1], 6767)
        self.assertEqual(account_setup.HEALTH['bazarr'], '/api/system/ping')
        self.assertIn('bazarr', browser_signin.SIGNED_IN)
        config = {'media': {'services': BEFORE_BAZARR}}
        self.assertIn('bazarr', account_store.selected(config, ['media']))


class GuardTests(unittest.TestCase):
    """A failed upgrade's way back to a release that does not know Bazarr stops it."""

    def test_the_guard_stops_bazarr_only_on_a_way_back(self):
        text = bazarr_setup.guard_unit('/srv/nekoserver')
        self.assertTrue(text.startswith(neko_common.MANAGED_UNIT))  # every release's way back removes it
        stop = next(line for line in text.splitlines() if line.startswith('ExecStop=-/bin/sh -c "'))
        command = stop.split('"', 1)[1].rsplit('"', 1)[0]
        self.assertIn('docker compose -f /srv/nekoserver/compose/bazarr/compose.yaml -p neko-bazarr down', command)
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / 'upgrade.json'
            bin_dir = Path(folder) / 'bin'
            bin_dir.mkdir()
            stopped = Path(folder) / 'stopped'
            (bin_dir / 'docker').write_text(f'#!/bin/sh\necho "$@" > {stopped}\n')
            (bin_dir / 'docker').chmod(0o755)
            # The record and docker are stand-ins in the temporary folder.
            test_command = command.replace(str(bazarr_setup.UPGRADE_RECORD), str(record))
            test_command = test_command.replace('exec docker ', f'exec {bin_dir}/docker ')
            env = dict(os.environ)
            for phase, stops in (('verifying', False), ('going_back', True)):
                stopped.unlink(missing_ok=True)
                neko_common.atomic_json(record, {'format': 'x', 'phase': phase})
                subprocess.run(['/bin/sh', '-c', test_command], env=env, check=False)
                self.assertEqual(stopped.exists(), stops, phase)
            self.assertEqual(
                stopped.read_text().split(),
                ['compose', '-f', '/srv/nekoserver/compose/bazarr/compose.yaml', '-p', 'neko-bazarr', 'down'],
            )
            stopped.unlink()
            record.unlink()
            subprocess.run(['/bin/sh', '-c', test_command], env=env, check=False)  # no upgrade at all
            self.assertFalse(stopped.exists())
        with self.assertRaisesRegex(RuntimeError, 'characters the subtitles guard'):
            bazarr_setup.guard_unit('/srv/neko server')

    def test_the_way_back_switches_the_guard_off_as_a_service_the_newer_release_added(self):
        import upgrade

        with tempfile.TemporaryDirectory() as units:
            (Path(units) / bazarr_setup.GUARD).write_text(bazarr_setup.guard_unit('/srv/nekoserver'))
            ran = []

            def run(command, **_):
                ran.append(command)
                return subprocess.CompletedProcess(command, 3 if command[1] == 'is-active' else 0, '', '')

            removed, stuck, kept = upgrade.added_units(set(), units=units, run=run)
        self.assertEqual((removed, stuck, kept), ([bazarr_setup.GUARD], [], []))
        self.assertIn(['systemctl', 'disable', '--now', bazarr_setup.GUARD], ran)  # its stop is Bazarr's

    def test_the_guard_is_written_before_bazarr_starts_and_removed_without_it(self):
        from modules import media

        with tempfile.TemporaryDirectory() as units:
            ran = []
            run = lambda command, **_: ran.append(command) or subprocess.CompletedProcess(command, 0)
            with (
                mock.patch.object(neko_common, 'SYSTEMD_UNITS', Path(units)),
                mock.patch.object(bazarr_setup, 'SYSTEMD_UNITS', Path(units)),
                mock.patch('modules._schedules.safe_path', side_effect=Path),
                mock.patch.object(subtitles, 'host_timezone', return_value='Asia/Jerusalem'),
                mock.patch.object(subtitles, 'LOCALE_FILES', ()),
            ):
                context = mock.Mock(config={'data_mount': '/srv/nekoserver'}, log=lambda line: None)
                media.subtitles_settled(context, ['sonarr', 'bazarr'], Path('/srv/nekoserver'), run)
                self.assertTrue((Path(units) / bazarr_setup.GUARD).is_file())
                self.assertIn(['systemctl', 'enable', '--now', bazarr_setup.GUARD], ran)
                self.assertEqual(context.config['subtitles'], {'languages': ['he', 'en']})
                context.persist_config.assert_called_once()
                media.subtitles_settled(context, ['sonarr'], Path('/srv/nekoserver'), run)
                self.assertFalse((Path(units) / bazarr_setup.GUARD).exists())


class JellyfinTests(unittest.TestCase):
    """Bazarr and Jellyfin never both fetch subtitles for the same library."""

    def test_the_libraries_bazarr_keeps_get_no_subtitle_languages_in_jellyfin(self):
        import media_libraries

        libraries = [
            {
                'Name': 'Movies',
                'ItemId': 'm',
                'CollectionType': 'movies',
                'Locations': ['/data/movies'],
                'LibraryOptions': {'SubtitleDownloadLanguages': ['heb'], 'EnableRealtimeMonitor': True},
            },
            {
                'Name': 'TV Shows',
                'ItemId': 't',
                'CollectionType': 'tvshows',
                'Locations': ['/data/tv'],
                'LibraryOptions': {},
            },
            {
                'Name': 'My films',
                'ItemId': 'x',
                'CollectionType': 'movies',
                'Locations': ['/data/existing/movies'],
                'LibraryOptions': {'SubtitleDownloadLanguages': ['heb']},
            },
        ]
        posted = []

        class Jellyfin:
            def call(self, endpoint, method='GET', payload=None):
                if method == 'POST':
                    posted.append(payload)
                    return {}
                return libraries

        rows = media_libraries.subtitles_left_to_bazarr(Jellyfin(), log=lambda line: None)
        self.assertEqual(rows, [{'check': 'jellyfin:subtitles', 'status': 'pass'}])
        self.assertEqual(
            posted, [{'Id': 'm', 'LibraryOptions': {'SubtitleDownloadLanguages': [], 'EnableRealtimeMonitor': True}}]
        )

    def test_an_upgrade_leaves_jellyfins_subtitles_until_the_next_setup_run(self):
        """The release before, put back after a failed upgrade, has no Bazarr: Jellyfin must
        still fetch subtitles as it did."""
        import media_libraries

        for unfinished, told in ((True, 0), (False, 1)):
            with (
                self.subTest(unfinished=unfinished),
                mock.patch.multiple(
                    media_libraries,
                    upgrade_unfinished=mock.Mock(return_value=unfinished),
                    account_store=mock.MagicMock(),
                    jellyfin=mock.Mock(return_value=([], 'server', {})),
                    ensure_readiness_key=mock.DEFAULT,
                    subtitles_left_to_bazarr=mock.Mock(return_value=[]),
                ),
            ):
                media_libraries.configure(
                    '/srv/x', '/mnt/x', True, ('jellyfin', 'bazarr'), factory=mock.MagicMock(), plugins=False
                )
                self.assertEqual(media_libraries.subtitles_left_to_bazarr.call_count, told)


if __name__ == '__main__':
    unittest.main()
