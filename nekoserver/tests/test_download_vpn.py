"""Downloads through a VPN (DOWNLOAD-VPN.md): off unless switched on; switched on,
qBittorrent runs in gluetun's network (its whole traffic through the VPN, with a kill
switch), Prowlarr's searches go through gluetun's proxy, and nothing else changes. The VPN
file is kept root-only in the SSD's secrets, never in the settings file."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance  # noqa: E402
import config_checks  # noqa: E402
import download_vpn  # noqa: E402
import explanations  # noqa: E402
import questions  # noqa: E402
import setup_gui  # noqa: E402
from modules import maintenance, media  # noqa: E402
from neko_common import APP_PORTS, SHARED  # noqa: E402

try:
    import yaml
except ImportError:  # the CI installs it (ci-requirements.txt)
    yaml = None

DATA = Path('/srv/nekoserver')


def setUpModule():
    # This computer's own unfinished jobs never answer for the stand-in server's.
    unfinished = mock.patch('migrate.unfinished_job', return_value=None)
    unfinished.start()
    unittest.addModuleCleanup(unfinished.stop)


VALUES = (DATA, Path('/mnt/nekoserver-media'), 1000, 1000, 'Europe/London', '127.0.0.1', DATA)
DOCKER = shutil.which('docker')


def gluetun(kind='wireguard', login=False, data=DATA):
    return media.vpn_service(media.render(media.template('gluetun'), *VALUES), data, (kind, login))


def qbittorrent(vpn=None, peer_port=None):
    """qBittorrent's manifest as setup writes it, with the VPN's service (`vpn`) or not."""
    return media.adapt_to_host(
        'qbittorrent', media.render(media.template('qbittorrent'), *VALUES), True, peer_port, vpn
    )


class TemplateTests(unittest.TestCase):
    def test_qbittorrent_runs_in_gluetuns_network_with_its_page_published_there(self):
        text = qbittorrent(gluetun())
        self.assertIn('    network_mode: "service:gluetun"\n', text)
        own = text[: text.index('  gluetun:\n')]
        self.assertNotIn('ports:', own)
        self.assertNotIn('    networks:', own)
        vpn = text[text.index('  gluetun:\n') :]
        self.assertIn('      - "127.0.0.1:8080:8080"\n', vpn)
        self.assertIn(f'      - "127.0.0.1:{SHARED["download_vpn"]["control_port"]}:8000"\n', vpn)
        # Sonarr, Radarr and Lidarr keep reaching it as "qbittorrent".
        self.assertIn('        aliases:\n          - qbittorrent\n', vpn)
        self.assertIn('      HTTPPROXY: "on"\n', vpn)
        self.assertIn('      - NET_ADMIN\n', vpn)
        self.assertIn('      - /dev/net/tun:/dev/net/tun\n', vpn)

    def test_the_vpn_image_follows_its_makers_stable_major(self):
        # A moving tag, so the weekly updates bring each new release of that major.
        image = re.search(r'image: (\S+)', media.template('gluetun')).group(1)
        self.assertEqual(image, 'qmcgaw/gluetun:v3')

    def test_the_vpn_file_and_its_login_are_bound_read_only_from_the_secrets(self):
        files = '/srv/nekoserver/secrets/download-vpn/'
        wireguard = gluetun('wireguard')
        self.assertIn('      VPN_TYPE: wireguard\n', wireguard)
        self.assertIn(f'        source: "{files}wg0.conf"\n        target: /gluetun/wireguard/wg0.conf\n', wireguard)
        self.assertNotIn('openvpn', wireguard.lower().replace('openvpn_', ''))
        openvpn = gluetun('openvpn', login=True)
        self.assertIn('      VPN_TYPE: openvpn\n      OPENVPN_CUSTOM_CONFIG: /gluetun/custom.ovpn\n', openvpn)
        for name, target in (('custom.ovpn', '/gluetun/custom.ovpn'), ('openvpn_user', '/run/secrets/openvpn_user')):
            self.assertIn(
                f'        source: "{files}{name}"\n        target: {target}\n        read_only: true\n', openvpn
            )
        self.assertNotIn('openvpn_user', gluetun('openvpn', login=False))
        # Every bind is read-only and never made by Docker when the file is missing.
        self.assertEqual(openvpn.count('type: bind'), openvpn.count('read_only: true'))
        self.assertEqual(openvpn.count('type: bind'), openvpn.count('create_host_path: false'))
        # The places the markers stood are filled in, never left as comments.
        self.assertNotIn(media.VPN_ENV_MARK, openvpn)
        self.assertNotIn(media.VPN_FILE_MARK, openvpn)

    def test_the_peer_port_is_left_out_behind_the_vpn(self):
        text = qbittorrent(gluetun(), peer_port=51413)
        self.assertNotIn('51413', text)
        self.assertIn('51413', qbittorrent(None, peer_port=51413))

    def test_setup_knows_its_own_file_whatever_the_vpn_and_the_peer_port(self):
        plain = media.without_host_adaptations(qbittorrent())
        for text in (qbittorrent(gluetun()), qbittorrent(gluetun('openvpn', True)), qbittorrent(None, 51413)):
            self.assertEqual(media.without_host_adaptations(text), plain)
            self.assertTrue(media.same_but_host(text, media.render(media.template('qbittorrent'), *VALUES)))

    @unittest.skipUnless(yaml, 'PyYAML is not installed')
    def test_the_manifest_reads_as_two_services_on_the_apps_network(self):
        model = yaml.safe_load(qbittorrent(gluetun('openvpn', True)))
        self.assertEqual(sorted(model['services']), ['gluetun', 'qbittorrent'])
        self.assertEqual(model['services']['qbittorrent']['network_mode'], 'service:gluetun')
        self.assertEqual(model['services']['gluetun']['networks'], {'neko-media': {'aliases': ['qbittorrent']}})
        self.assertEqual(model['networks']['neko-media']['name'], 'nekoserver-media')

    @unittest.skipUnless(DOCKER, 'docker is not installed')
    def test_docker_compose_reads_both_files(self):
        with tempfile.TemporaryDirectory() as folder:
            for kind in ('wireguard', 'openvpn'):
                path = Path(folder) / f'{kind}.yaml'
                path.write_text(qbittorrent(gluetun(kind, True)))
                done = subprocess.run(
                    [DOCKER, 'compose', '-f', str(path), '-p', 'neko-qbittorrent', 'config', '-q'],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_control_port_is_kept_from_the_dashboard(self):
        self.assertIn(SHARED['download_vpn']['control_port'], APP_PORTS)
        self.assertIn(f':{SHARED["download_vpn"]["control_port"]}:8000', media.template('gluetun'))


def settings(folder, **media_settings):
    """A server's settings with the download apps, its SSD in `folder`."""
    return {
        'data_mount': folder,
        'media': {'services': ['sonarr', 'prowlarr', 'qbittorrent'], **media_settings},
        'media_apps': {'movies': True, 'movies_downloads': True},
    }


class SettingTests(unittest.TestCase):
    def test_it_is_off_unless_switched_on(self):
        template = json.loads((ROOT / 'config.json').read_text())
        self.assertIs(template['media']['download_vpn'], False)
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(download_vpn.wanted(settings(folder), folder))
            self.assertTrue(download_vpn.wanted(settings(folder, download_vpn=True), folder))
            self.assertFalse(download_vpn.wanted(settings(folder, download_vpn='yes'), folder))

    def test_without_the_download_apps_there_is_nothing_to_send_through_it(self):
        with tempfile.TemporaryDirectory() as folder:
            config = settings(folder, download_vpn=True)
            config['media_apps'].update(movies_downloads=False, music=False)
            self.assertFalse(download_vpn.wanted(config, folder))
            config = settings(folder, download_vpn=True, services=['jellyfin'])
            self.assertFalse(download_vpn.wanted(config, folder))

    def test_the_dashboards_switch_wins_until_the_first_page_is_answered_again(self):
        with tempfile.TemporaryDirectory() as folder:
            config = settings(folder, download_vpn=True)
            download_vpn.choose(folder, False)
            choice = Path(folder) / 'secrets/download-vpn/choice.json'
            self.assertEqual(choice.stat().st_mode & 0o777, 0o600)
            for made in ('secrets', 'secrets/download-vpn'):
                self.assertEqual((Path(folder) / made).stat().st_mode & 0o777, 0o700, made)
            self.assertFalse(download_vpn.wanted(config, folder))
            extra = explanations.EXTRA_BY_ID['download_vpn']
            self.assertFalse(explanations.extra_state(config, extra))
            # The first page's switch pressed: its answer counts again.
            saved = Path(folder) / 'my-config.json'
            setup_gui.save_choices(saved, config, {'download_vpn': True})
            self.assertFalse(choice.exists())
            self.assertTrue(download_vpn.wanted(config, folder))
            self.assertIs(json.loads(saved.read_text())['media']['download_vpn'], True)

    def test_a_setting_that_is_not_true_or_false_is_refused(self):
        config_checks.check_switches({'media': {'download_vpn': True}}, ['media'])
        with self.assertRaisesRegex(
            RuntimeError, '"download_vpn" under "media" in my-config.json must be true or false'
        ):
            config_checks.check_switches({'media': {'download_vpn': 'on'}}, ['media'])

    def test_the_vpn_file_never_goes_into_the_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            config = settings(folder, download_vpn=True)
            kept = []

            def keep(cfg, path, login):
                kept.append((path, login))
                return 'openvpn', None

            answers = iter(['/nonexistent/vpn.ovpn', str(Path(folder) / 'vpn.ovpn'), 'me', 'secret'])
            (Path(folder) / 'vpn.ovpn').write_text('client\nremote 1.2.3.4 1194\nauth-user-pass\n')
            log = []
            kind = download_vpn.ask_for_file(config, log.append, ask=lambda key, secret=False: next(answers), keep=keep)
            self.assertEqual(kind, 'openvpn')
            self.assertEqual(kept, [(Path(folder) / 'vpn.ovpn', ('me', 'secret'))])
            self.assertIn('there is no file at /nonexistent/vpn.ovpn', log[0])
            self.assertNotIn('secret', json.dumps(config))


class SetupQuestionTests(unittest.TestCase):
    def test_it_is_an_optional_extra_offered_only_with_the_download_apps(self):
        extra = explanations.EXTRA_BY_ID['download_vpn']
        self.assertEqual((extra['part'], extra['section'], extra['key']), ('extras', 'media', 'download_vpn'))
        self.assertFalse(extra['on_default'])
        self.assertEqual(extra['title'], 'Downloads through a VPN')
        self.assertIn('Free plans usually forbid', extra['small'])
        self.assertIn('Streaming in Jellyfin', extra['small'])
        on = {'media_apps': {'movies': True, 'movies_downloads': True}, 'media': {}}
        self.assertTrue(explanations.offered(on, extra))
        # The downloads' own switch on while Movies and shows is off counts for nothing.
        off = {'media_apps': {'movies': False, 'movies_downloads': True, 'music': False}, 'media': {}}
        self.assertFalse(explanations.offered(off, extra))
        music = {'media_apps': {'movies': False, 'music': True, 'music_downloads': True}, 'media': {}}
        self.assertTrue(explanations.offered(music, extra))

    def test_the_terminal_says_what_it_needs_once(self):
        import wizard

        said = []
        config = {'media_apps': {'movies': False, 'music': False}, 'media': {}, 'data_mount': '/nonexistent'}
        extras = explanations.shown()
        number = [e['id'] for e in extras].index('download_vpn') + 1
        self.assertIsNone(wizard.switched(config, extras, str(number), said.append))
        self.assertEqual(
            said,
            [
                '"Downloads through a VPN" needs one of these switched on first: Also find and download new ones '
                '(in Movies and shows, or in Music).'
            ],
        )

    def test_the_review_says_setup_asks_for_the_file_only_when_it_is_on(self):
        asked = lambda config: [
            w for h, words in explanations.review(config) if h == 'Setup stops to ask you' for w in words
        ]  # noqa: E731
        base = {'media_apps': {'movies': True, 'movies_downloads': True}, 'media': {}, 'data_mount': '/nonexistent'}
        self.assertFalse(any('VPN provider' in line for line in asked(base)))
        on = {**base, 'media': {'download_vpn': True}}
        self.assertTrue(any('VPN provider' in line for line in asked(on)))
        off = {**on, 'media_apps': {'movies': False, 'movies_downloads': True, 'music': False}}
        self.assertFalse(any('VPN provider' in line for line in asked(off)))

    def test_the_questions_are_asked_in_plain_words(self):
        for key in ('vpn_file', 'vpn_user', 'vpn_password'):
            self.assertEqual(questions.Q[key]['screen'], 'Downloads through a VPN')
        self.assertEqual(questions.Q['vpn_password']['kind'], 'secret')
        self.assertIn('.conf', questions.Q['vpn_file']['hint'])
        self.assertIn('.ovpn', questions.Q['vpn_file']['hint'])

    def test_switched_on_without_a_file_it_stays_off_and_says_so(self):
        with tempfile.TemporaryDirectory() as folder:
            config = settings(folder, download_vpn=True)
            log = []
            self.assertIsNone(download_vpn.for_setup(config, log.append, interactive=True, asked=lambda c, lg: None))
            self.assertIn('no VPN file was given, so it stays off', log[-1])
            # Kept as the dashboard's switch, so the card and the next run agree.
            self.assertIs(download_vpn.dashboard_choice(folder), False)
            # With a file kept, it is used and nothing is asked.
            Path(folder, 'secrets/download-vpn/wg0.conf').write_text('[Interface]\n')
            download_vpn.choose(folder, True)
            self.assertEqual(download_vpn.for_setup(config, log.append, interactive=True, asked=self.fail), 'wireguard')

    def test_the_file_is_handed_to_the_runtime_with_the_login_in_a_private_file(self):
        seen = {}

        def runtime(project, config, args):
            seen['args'] = args
            login = Path(args[args.index('--login') + 1])
            seen['login'] = (login.read_text(), login.stat().st_mode & 0o777)
            return 0, 'openvpn\n'

        config = {'data_mount': '/srv/n', 'media_mount': '/mnt/m', 'storage': {}}
        kind, why = download_vpn.keep_file(config, Path('/tmp/x.ovpn'), ('me', 'pw'), ask_runtime=runtime)
        self.assertEqual((kind, why), ('openvpn', None))
        self.assertEqual(seen['args'][:1], ['download-vpn'])
        self.assertEqual(seen['login'], ('me\npw\n', 0o600))
        refused = lambda *a: (1, 'NekoServer runtime failed: This file names its server by name')  # noqa: E731
        kind, why = download_vpn.keep_file(config, Path('/tmp/x.ovpn'), None, ask_runtime=refused)
        self.assertEqual((kind, why), (None, 'This file names its server by name'))


class DeployTests(unittest.TestCase):
    class Context:
        def __init__(self, config):
            self.config, self.logged = config, []

        def log(self, line):
            self.logged.append(line)

    def test_the_vpn_file_is_asked_for_before_the_shared_lock_is_taken(self):
        happened = []
        context = mock.Mock(apply=True, config={'data_mount': '/x', 'media': {'services': ['qbittorrent']}})
        with (
            mock.patch.object(download_vpn, 'for_setup', side_effect=lambda *a: happened.append('asked')),
            mock.patch('recovery_tools.guarded', side_effect=lambda *a: happened.append('locked')),
        ):
            media.run(context)
        self.assertEqual(happened, ['asked', 'locked'])

    def test_qbittorrent_is_stopped_before_it_moves_into_the_vpn_or_out_of_it(self):
        ran = []
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'compose.yaml'
            dest.write_text(qbittorrent())
            context = self.Context({'data_mount': folder})
            with (
                mock.patch.object(media, 'services_to_pull', return_value=['gluetun']),
                mock.patch.object(media, 'pull_images', side_effect=lambda argv, *a: ran.append(argv)),
                mock.patch.object(media, 'compose_image_override', return_value=['-f', 'pins']),
            ):
                media.stopped_before_change(
                    context, 'qbittorrent', dest, qbittorrent(gluetun()), run=lambda argv, timeout: ran.append(argv)
                )
            # The VPN's image is downloaded while qBittorrent still runs, and only then is it stopped.
            self.assertEqual(ran[0][-3:], ['pull', '--quiet', 'gluetun'])
            # With the images maintenance pinned: qBittorrent's tested one is never downloaded anew.
            self.assertIn('pins', ran[0])
            self.assertFalse((Path(folder) / 'compose.next.yaml').exists())
        ran.pop(0)
        self.assertEqual(ran[0][-1], 'down')
        self.assertEqual(ran[0][:3], ['docker', 'compose', '-f'])
        self.assertIn('with the download VPN', context.logged[-1])
        self.assertTrue(media.vpn_changed(qbittorrent(), qbittorrent(gluetun())))
        self.assertTrue(media.vpn_changed(qbittorrent(gluetun()), qbittorrent()))
        self.assertFalse(media.vpn_changed(qbittorrent(gluetun()), qbittorrent(gluetun('openvpn'))))

    def test_a_new_apps_compose_file_is_written_with_the_vpn_on_or_off(self):
        # A fresh install: no Compose file yet, for an app inside the VPN or not.
        for content in ('services:\n  jellyfin:\n    image: jellyfin/jellyfin\n', qbittorrent(gluetun())):
            with self.subTest(vpn=media.BEHIND_VPN in content), tempfile.TemporaryDirectory() as folder:
                dest = Path(folder) / 'app' / 'compose.yaml'
                context = self.Context({'data_mount': folder})
                with (
                    mock.patch.object(media, 'run_cmd'),
                    mock.patch.object(media, 'verify_storage'),
                    mock.patch.object(media, 'compose_up'),
                    mock.patch.object(media, 'compose_image_override', return_value=[]),
                    mock.patch.object(media, 'remember'),
                ):
                    self.assertIsNone(media.deployed(context, 'app', (dest, content), None, []))
                self.assertEqual(dest.read_text(), content)

    def test_a_new_vpn_file_in_the_same_place_restarts_qbittorrents_project(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'compose.yaml'
            dest.write_text(qbittorrent(gluetun()))
            context = self.Context({'data_mount': folder, 'media': {}})
            ran = []
            for vpn, written in (('wireguard', qbittorrent(gluetun())), (None, qbittorrent())):
                ran.clear()
                with (
                    mock.patch.object(media, 'checked_ids', return_value=(1000, 1000, 'UTC', '127.0.0.1')),
                    mock.patch.object(media, 'files_root', return_value=Path(folder)),
                    mock.patch.object(media, 'prepared_manifests', return_value=({'qbittorrent': (dest, written)}, {})),
                    mock.patch.object(media, 'deployed', return_value=None),
                ):
                    media.redeploy(context, 'qbittorrent', vpn, run=lambda argv, timeout: ran.append(argv))
                # The same file with the VPN: restarted, so gluetun reads the new VPN file.
                self.assertEqual([argv[-1] for argv in ran], ['restart'] if vpn else [])

    def test_the_vpns_image_pin_goes_with_it(self):
        with tempfile.TemporaryDirectory() as folder:
            pins = Path(folder) / 'maintenance-images.json'
            pins.write_text(
                json.dumps({'services': {'qbittorrent': {'image': 'sha256:a'}, 'gluetun': {'image': 'sha256:b'}}})
            )
            media.without_vpn_pin(Path(folder))
            self.assertEqual(json.loads(pins.read_text()), {'services': {'qbittorrent': {'image': 'sha256:a'}}})
            self.assertEqual(pins.stat().st_mode & 0o777, 0o600)
            media.without_vpn_pin(Path(folder))  # nothing left to take away
            media.without_vpn_pin(Path(folder) / 'none')

    def test_the_dashboards_change_is_set_up_by_a_service_of_its_own(self):
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/mnt/nekoserver-media',
            'timezone': 'UTC',
            'maintenance': {},
        }
        with mock.patch.object(maintenance, 'host_timezone', return_value='UTC'):
            units = maintenance.definitions(config, '/usr/local/lib/x/nekoserver-runtime', '/etc/x.json')
        unit = units[SHARED['download_vpn']['service']]
        self.assertIn('download_vpn.py apply --config', unit)
        self.assertIn('RequiresMountsFor=/srv/nekoserver /mnt/nekoserver-media', unit)


class ProwlarrTests(unittest.TestCase):
    CURRENT = {'id': 1, 'proxyEnabled': False, 'proxyType': 'http', 'proxyHostname': '', 'proxyPort': 8080}

    def test_prowlarrs_searches_go_through_the_vpns_proxy_while_it_is_on(self):
        on = download_vpn.proxy_settings(self.CURRENT, True)
        self.assertEqual(
            {
                k: on[k]
                for k in ('proxyEnabled', 'proxyType', 'proxyHostname', 'proxyPort', 'proxyBypassLocalAddresses')
            },
            {
                'proxyEnabled': True,
                'proxyType': 'http',
                'proxyHostname': 'gluetun',
                'proxyPort': 8888,
                'proxyBypassLocalAddresses': True,
            },
        )
        # The apps Prowlarr talks to on this server are asked directly.
        for app in ('sonarr', 'radarr', 'lidarr', 'byparr', 'localhost'):
            self.assertIn(app, on['proxyBypassFilter'].split(','))
        self.assertIsNone(download_vpn.proxy_settings(on, True))  # already so
        off = download_vpn.proxy_settings(on, False)
        self.assertIs(off['proxyEnabled'], False)
        self.assertIsNone(download_vpn.proxy_settings(self.CURRENT, False))

    def test_a_proxy_of_your_own_is_never_replaced_or_taken_away(self):
        own = {**self.CURRENT, 'proxyEnabled': True, 'proxyHostname': 'proxy.home', 'proxyPort': 3128}
        self.assertIsNone(download_vpn.proxy_settings(own, True))
        self.assertIsNone(download_vpn.proxy_settings(own, False))

    def test_a_prowlarr_not_set_up_yet_is_said_only_while_the_vpn_is_on(self):
        config = {'data_mount': '/srv/neko', 'media': {'services': ['prowlarr']}}
        with mock.patch.object(download_vpn, 'prowlarr_key', return_value=None):
            self.assertIn('sent through the VPN once setup', download_vpn.prowlarr_proxy(config, True))
            self.assertEqual(download_vpn.prowlarr_proxy(config, False), '')

    def test_a_prowlarr_that_does_not_answer_fails_no_search_on_a_server_that_never_had_the_vpn(self):
        unreachable = mock.Mock(open=mock.Mock(side_effect=OSError('connection refused')))
        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder, 'media': {'services': ['prowlarr', 'qbittorrent']}}
            with (
                mock.patch.object(download_vpn, 'prowlarr_key', return_value='key'),
                mock.patch.object(download_vpn, 'PROWLARR_WAIT', 0),
            ):
                self.assertEqual(download_vpn.prowlarr_proxy(config, False, [].append, unreachable), '')
                download_vpn.folder(folder).mkdir(parents=True)
                (download_vpn.folder(folder) / download_vpn.KINDS['wireguard']).write_text('[Interface]\n')
                said = download_vpn.prowlarr_proxy(config, False, [].append, unreachable)
        self.assertIn('its searches fail', said)

    def test_a_prowlarr_still_starting_is_waited_for_before_it_is_said_not_changed(self):
        # The weekly updates have just started Prowlarr again and its proxy is already right:
        # nothing is to change, so nothing is marked as waiting on the card.
        answers = [OSError('connection refused'), json.dumps(self.CURRENT).encode()]

        class Opener:
            def open(self, request, timeout):
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return mock.MagicMock(**{'__enter__.return_value.read.return_value': answer})

        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder, 'media': {'services': ['prowlarr', 'qbittorrent']}}
            download_vpn.folder(folder).mkdir(parents=True)
            (download_vpn.folder(folder) / download_vpn.KINDS['wireguard']).write_text('[Interface]\n')
            with (
                mock.patch.object(download_vpn, 'prowlarr_key', return_value='key'),
                mock.patch.object(download_vpn.time, 'sleep') as slept,
            ):
                self.assertEqual(download_vpn.prowlarr_proxy(config, False, [].append, Opener()), '')
        slept.assert_called_once()

    def test_a_prowlarr_not_changed_is_marked_by_the_fact_not_by_its_words(self):
        """Prowlarr's proxy that could not be changed marks the card's report whatever words say
        it, also inside a longer message (qBittorrent not set up, switching off)."""

        def failing(*given, **named):
            raise OSError('Connection refused')

        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder, 'media': {'services': ['prowlarr', 'qbittorrent']}}
            Path(folder, 'reports').mkdir()
            download_vpn.folder(folder).mkdir(parents=True)
            (download_vpn.folder(folder) / download_vpn.KINDS['wireguard']).write_text('[Interface]\n')
            with (
                mock.patch.object(download_vpn, 'prowlarr_key', return_value='key'),
                mock.patch.object(download_vpn, 'prowlarr_host_settings', failing),
                mock.patch.object(download_vpn, 'PROWLARR_LATER', 'Prowlarr waits: press Try again later'),
            ):
                said = download_vpn.prowlarr_proxy(config, True, [].append)
                download_vpn.not_set_up(config, None, RuntimeError('no image'), None, [].append)
            read = lambda: json.loads(Path(folder, 'reports/download-vpn.json').read_text())  # noqa: E731
            self.assertIn('Prowlarr waits', read()['message'])
            self.assertIs(read()['prowlarr_pending'], True)
            download_vpn.report(config, True, said)
            self.assertIs(read()['prowlarr_pending'], True)
            download_vpn.report(config, True, str(said) + ' Said again in other words.', prowlarr_pending=False)
            self.assertIs(read()['prowlarr_pending'], False)

    def test_a_prowlarr_not_changed_is_marked_on_the_card_until_it_is(self):
        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder, 'media': {'services': ['prowlarr', 'qbittorrent']}}
            Path(folder, 'reports').mkdir()
            download_vpn.report(config, True, download_vpn.ProxySaid(download_vpn.PROWLARR_LATER, True))
            read = lambda: json.loads(Path(folder, 'reports/download-vpn.json').read_text())  # noqa: E731
            self.assertIs(read()['prowlarr_pending'], True)
            download_vpn.say_on_card(config, '')  # setup changed it since
            self.assertIs(read()['prowlarr_pending'], False)
            # A new VPN file that waited for the lock keeps waiting: connecting the apps
            # alone never says it is in use.
            download_vpn.report(
                config, True, f'{download_vpn.NOTHING_CHANGED} yet: a backup was still running', None, True
            )
            download_vpn.say_on_card(config, '')
            self.assertTrue(download_vpn.change_waits(folder))

    def test_the_settings_are_saved_whole(self):
        sent = []

        class Opener:
            def open(self, request, timeout):
                sent.append((request.get_method(), request.full_url, request.data))
                body = json.dumps(ProwlarrTests.CURRENT).encode()
                return mock.MagicMock(__enter__=lambda s: mock.Mock(read=lambda n: body), __exit__=lambda *a: None)

        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder, 'media': {'services': ['prowlarr', 'qbittorrent']}}
            with mock.patch.object(download_vpn, 'prowlarr_key', return_value='key'):
                self.assertEqual(download_vpn.prowlarr_proxy(config, True, opener=Opener()), '')
        self.assertEqual([m for m, _, _ in sent], ['GET', 'PUT'])
        self.assertTrue(sent[1][1].endswith('/api/v1/config/host/1'))
        self.assertEqual(json.loads(sent[1][2])['proxyHostname'], 'gluetun')


class SetupSaysTests(unittest.TestCase):
    """Setup with the VPN on and a Prowlarr proxy of the person's own: Prowlarr's searches
    stay outside the VPN, and that is said in setup and on the dashboard's card."""

    def test_a_proxy_of_your_own_is_said_in_setup_and_on_the_card(self):
        from modules import onboarding

        own = {**ProwlarrTests.CURRENT, 'proxyEnabled': True, 'proxyHostname': 'proxy.home', 'proxyPort': 3128}
        with tempfile.TemporaryDirectory() as folder:
            config = {
                'data_mount': folder,
                'media': {'services': ['prowlarr', 'qbittorrent'], 'download_vpn': True},
                'media_apps': {'downloads': True},
            }
            manifest = Path(folder, 'compose/qbittorrent/compose.yaml')
            manifest.parent.mkdir(parents=True)
            manifest.write_text('services:\n  qbittorrent:\n' + media.BEHIND_VPN)
            Path(folder, 'reports').mkdir()
            download_vpn.report(config, True)
            logs = []
            ctx = mock.Mock(log=logs.append, config=config)
            with (
                mock.patch.object(download_vpn, 'prowlarr_key', return_value='key'),
                mock.patch.object(download_vpn, 'host_settings', return_value=own),
            ):
                onboarding.prowlarr_through_vpn(ctx)
            written = json.loads(Path(folder, 'reports/download-vpn.json').read_text())
        self.assertIn('proxy of your own', written['message'])
        self.assertTrue(any('proxy of your own' in line for line in logs), logs)

    def test_prowlarr_follows_the_vpn_when_the_connecting_step_does_not_run(self):
        from modules import media, onboarding

        config = {'data_mount': '/ssd', 'media': {'services': ['prowlarr', 'qbittorrent']}}
        ctx = mock.Mock(config=config, apply=True)
        # The media step failed on another app: the connecting step is blocked.
        quiet = [
            'checked_host',
            'files_root',
            'refuse_linked_folders',
            'library_folders',
            'app_folders',
            'media_network',
            'stop_unselected',
        ]
        with contextlib.ExitStack() as stack:
            for name in quiet:
                stack.enter_context(mock.patch.object(media, name, return_value=mock.MagicMock()))
            stack.enter_context(mock.patch.object(media, 'prepared_manifests', return_value=({}, {})))
            stack.enter_context(mock.patch.object(media, 'checked_ids', return_value=(1000, 1000, 'UTC', '')))
            stack.enter_context(mock.patch.object(media, 'chosen_services', return_value=['prowlarr', 'qbittorrent']))
            stack.enter_context(
                mock.patch.object(media, 'deploy_manifests', return_value={'sonarr': 'sonarr: port in use'})
            )
            stack.enter_context(mock.patch.object(media.custom_indexers, 'install', return_value=[]))
            stack.enter_context(mock.patch.object(media.os, 'geteuid', return_value=0))
            stack.enter_context(mock.patch.object(download_vpn, 'for_setup', return_value=None))
            stack.enter_context(mock.patch('sys.stdin.isatty', return_value=False))
            proxy = stack.enter_context(mock.patch.object(download_vpn, 'prowlarr_proxy', return_value='said'))
            report = stack.enter_context(mock.patch.object(download_vpn, 'report'))
            with self.assertRaises(RuntimeError):
                media._run(ctx)
            proxy.assert_called_once_with(config, False, ctx.log)
            report.assert_called_once_with(config, False, 'said', unchanged=False, prowlarr_pending=False)
            # qBittorrent not set up again with the VPN as it was: it still runs behind it.
            stack.enter_context(
                mock.patch.object(media, 'deploy_manifests', return_value={'qbittorrent': 'qbittorrent: pull refused'})
            )
            stack.enter_context(mock.patch.object(download_vpn, 'for_setup', return_value='wireguard'))
            stack.enter_context(mock.patch.object(download_vpn, 'deployed', return_value=True))
            proxy.reset_mock()
            report.reset_mock()
            with self.assertRaises(RuntimeError):
                media._run(ctx)
            proxy.assert_called_once_with(config, True, ctx.log)
            report.assert_called_once_with(config, True, 'said', unchanged=False, prowlarr_pending=False)
            # Switched off, and qBittorrent could not be stopped: it still runs behind the VPN.
            stack.enter_context(mock.patch.object(download_vpn, 'for_setup', return_value=None))
            proxy.reset_mock()
            report.reset_mock()
            with self.assertRaises(RuntimeError):
                media._run(ctx)
            report.assert_called_once_with(config, True, 'said', unchanged=False, prowlarr_pending=False)
            # Logins not verified yet: the connecting step returns early.
            stack.enter_context(mock.patch.object(onboarding, 'docker_running'))
            stack.enter_context(mock.patch.object(onboarding, 'follow_favourite_shows'))
            stack.enter_context(mock.patch.object(onboarding, 'apps_to_connect', return_value=True))
            stack.enter_context(mock.patch.object(onboarding, 'logins_not_verified', return_value=['jellyfin']))
            through = stack.enter_context(mock.patch.object(onboarding, 'prowlarr_through_vpn'))
            self.assertEqual(onboarding.run(ctx)['status'], 'needs_setup')
            through.assert_called_once_with(ctx)

    def test_setup_restarts_the_vpn_for_a_file_the_dashboard_could_not_set_up(self):
        from modules import media

        config = {'data_mount': '/ssd', 'media': {'services': ['qbittorrent']}}
        ctx = mock.Mock(config=config, apply=True)
        dest = Path('/ssd/compose/qbittorrent/compose.yaml')
        quiet = ['checked_host', 'files_root', 'refuse_linked_folders', 'library_folders', 'app_folders']
        with contextlib.ExitStack() as stack:
            for name in [*quiet, 'media_network', 'stop_unselected', 'compose_image_override']:
                stack.enter_context(mock.patch.object(media, name, return_value=mock.MagicMock()))
            stack.enter_context(
                mock.patch.object(media, 'prepared_manifests', return_value=({'qbittorrent': (dest, '')}, {}))
            )
            stack.enter_context(mock.patch.object(media, 'checked_ids', return_value=(1000, 1000, 'UTC', '')))
            stack.enter_context(mock.patch.object(media, 'chosen_services', return_value=['qbittorrent']))
            stack.enter_context(mock.patch.object(media, 'deploy_manifests', return_value={}))
            stack.enter_context(mock.patch.object(media.os, 'geteuid', return_value=0))
            stack.enter_context(mock.patch('sys.stdin.isatty', return_value=False))
            stack.enter_context(mock.patch.object(download_vpn, 'for_setup', return_value='wireguard'))
            stack.enter_context(mock.patch.object(download_vpn, 'deployed', return_value=True))
            report = stack.enter_context(mock.patch.object(download_vpn, 'report'))
            stack.enter_context(mock.patch.object(download_vpn, 'prowlarr_proxy', return_value=''))
            waits = stack.enter_context(mock.patch.object(download_vpn, 'change_waits', return_value=True))
            run = stack.enter_context(mock.patch.object(media, 'run_cmd'))
            media._run(ctx)
            self.assertEqual(run.call_args.args[0][-1], 'restart')
            # Another app that did not start does not hold the restart up; qBittorrent's own does.
            for failed, restarts in (
                ({'seerr': 'seerr: slow to start'}, True),
                ({'qbittorrent': 'qbittorrent: no VPN'}, False),
            ):
                run.reset_mock()
                media.deploy_manifests.return_value = failed
                with self.assertRaises(RuntimeError):
                    media._run(ctx)
                self.assertEqual(run.called, restarts)
                # Not restarted, the change stays waiting for the next setup run.
                self.assertIs(report.call_args.kwargs['unchanged'], not restarts)
                # Its failed start may have stopped the VPN too: never said to run on the file before.
                self.assertNotIn('still uses', report.call_args.args[2])
            # A restart that fails is said with the app that did not start, and the report is still written.
            run.side_effect = RuntimeError('docker compose restart failed')
            report.reset_mock()
            media.deploy_manifests.return_value = {'jellyfin': 'jellyfin: slow to start'}
            with self.assertRaisesRegex(RuntimeError, 'jellyfin: slow to start.*qbittorrent: not restarted'):
                media._run(ctx)
            self.assertIs(report.call_args.kwargs['unchanged'], True)
            run.side_effect = None
            media.deploy_manifests.return_value = {}
            # Set up as the dashboard asked: the VPN that runs reads the file kept, no restart.
            waits.return_value = False
            run.reset_mock()
            media._run(ctx)
            run.assert_not_called()


class ReportTests(unittest.TestCase):
    def test_what_was_set_up_is_written_for_the_dashboard(self):
        with tempfile.TemporaryDirectory() as folder:
            config = {
                'data_mount': folder,
                'media': {'services': ['jellyfin', 'qbittorrent'], 'download_vpn': True},
                'media_apps': {'movies': True},
            }
            Path(folder, 'reports').mkdir()
            download_vpn.report(config, True, 'said')
            written = json.loads(Path(folder, 'reports/download-vpn.json').read_text())
            self.assertEqual(
                (written['on'], written['wanted'], written['streaming'], written['message']), (True, True, True, 'said')
            )
            self.assertLessEqual(abs(written['applied_at'] - time.time()), 5)
            config['onboarding'] = {'streaming': False}
            download_vpn.report(config, False)
            self.assertFalse(json.loads(Path(folder, 'reports/download-vpn.json').read_text())['streaming'])

    def test_what_runs_is_read_from_qbittorrents_compose_file(self):
        # Switched off, a start that failed after the old project (and its VPN) was taken
        # down leaves the new file: Prowlarr must not be left sending searches to the VPN.
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(download_vpn.deployed(folder))
            manifest = Path(folder, 'compose/qbittorrent/compose.yaml')
            manifest.parent.mkdir(parents=True)
            manifest.write_text('services:\n  qbittorrent:\n' + media.BEHIND_VPN)
            Path(folder, 'reports').mkdir()
            download_vpn.report({'data_mount': folder, 'media': {}}, False)  # an older report says off
            self.assertTrue(download_vpn.deployed(folder))
            manifest.write_text('services:\n  qbittorrent:\n    ports: []\n')
            download_vpn.report({'data_mount': folder, 'media': {}}, True)
            self.assertFalse(download_vpn.deployed(folder))

    def test_docker_too_slow_to_stop_qbittorrent_is_said_on_the_card(self):
        with tempfile.TemporaryDirectory() as folder:
            config = {
                'data_mount': folder,
                'media': {'services': ['jellyfin', 'qbittorrent'], 'download_vpn': False},
                'media_apps': {'movies': True},
            }
            Path(folder, 'reports').mkdir()
            slow = subprocess.TimeoutExpired(['docker', 'compose', 'down'], 300)
            said = []
            with (
                mock.patch.object(media, 'redeploy', side_effect=slow),
                mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            ):
                self.assertEqual(download_vpn.apply(config, said.append), 1)
            written = json.loads(Path(folder, 'reports/download-vpn.json').read_text())
            self.assertIn('qBittorrent could not be set up', written['message'])
            self.assertIn('timed out', written['message'])


class ApplyTests(unittest.TestCase):
    """The dashboard's change set up by its service (download_vpn.py apply)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.config = {
            'data_mount': self.folder,
            'media': {'services': ['prowlarr', 'qbittorrent'], 'download_vpn': False},
            'media_apps': {'downloads': True},
        }
        Path(self.folder, 'reports').mkdir()
        download_vpn.choose(self.folder, False)
        (download_vpn.folder(self.folder) / download_vpn.KINDS['wireguard']).write_text('[Interface]\n')

    def written(self):
        return json.loads(Path(self.folder, 'reports/download-vpn.json').read_text())

    def test_a_second_press_while_the_first_is_set_up_is_set_up_too(self):
        # Switched on; while qBittorrent restarts, the switch is pressed again (off). The
        # service was already running, so that press started nothing: it is seen here.
        download_vpn.choose(self.folder, True)
        asked = []

        def redeploy(step, app, vpn):
            asked.append(vpn)
            if len(asked) == 1:
                time.sleep(0.01)
                download_vpn.choose(self.folder, False)

        with (
            mock.patch.object(media, 'redeploy', side_effect=redeploy),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(download_vpn, 'prowlarr_proxy', return_value=''),
        ):
            self.assertEqual(download_vpn.apply(self.config, lambda line: None), 0)
        self.assertEqual(asked, ['wireguard', None])
        self.assertEqual((self.written()['on'], self.written()['wanted']), (False, False))

    def test_a_press_while_it_is_set_up_keeps_the_card_changing(self):
        # Pressed again while qBittorrent restarts: the report of that round is older than
        # the press, so the card says "Changing" (download_vpn.rs reading) until the next
        # round is set up, not "Not switched off yet" with its alert.
        download_vpn.choose(self.folder, True)

        def redeploy(step, app, vpn):
            time.sleep(0.01)
            download_vpn.choose(self.folder, False)

        with (
            mock.patch.object(media, 'redeploy', side_effect=redeploy),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(download_vpn, 'prowlarr_proxy', return_value=''),
        ):
            self.assertEqual(download_vpn.apply_once(self.config, lambda line: None), 0)
        chosen = json.loads((download_vpn.folder(self.folder) / download_vpn.FACTS['choice']).read_text())
        self.assertGreater(chosen['chosen_at'], self.written()['applied_at'])

    def test_switching_off_takes_prowlarrs_proxy_away_even_when_qbittorrent_fails(self):
        # The VPN is stopped before qBittorrent's start fails: Prowlarr must not go on
        # sending every search to a proxy that is gone. qBittorrent is not set up again,
        # so the card goes on saying it is as its Compose file stands, with Try again.
        manifest = Path(self.folder, 'compose/qbittorrent/compose.yaml')
        manifest.parent.mkdir(parents=True)
        manifest.write_text('services:\n  qbittorrent:\n' + media.BEHIND_VPN)
        with (
            mock.patch.object(media, 'redeploy', side_effect=RuntimeError('the downloads drive is away')),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(download_vpn, 'prowlarr_proxy', return_value='') as proxy,
        ):
            self.assertEqual(download_vpn.apply(self.config, lambda line: None), 1)
        proxy.assert_called_once_with(self.config, False, mock.ANY)
        self.assertIn('qBittorrent could not be set up', self.written()['message'])
        self.assertIs(self.written()['on'], True)

    def test_the_other_kinds_file_stays_until_qbittorrent_is_set_up_with_the_new_one(self):
        # An OpenVPN file kept before, then a WireGuard file: the newer one is used, and the
        # old one, which gluetun's project still binds, goes only once that is set up again.
        files = download_vpn.folder(self.folder)
        old = files / download_vpn.KINDS['openvpn']
        old.write_text('client\n')
        os.utime(old, (1, 1))
        download_vpn.choose(self.folder, True)
        self.assertEqual(download_vpn.kept(self.folder), 'wireguard')
        # Whichever kind it is: an older WireGuard file gives way to a newer OpenVPN one.
        wireguard = files / download_vpn.KINDS['wireguard']
        os.utime(wireguard, (0, 0))
        self.assertEqual(download_vpn.kept(self.folder), 'openvpn')
        os.utime(wireguard)
        locked = mock.patch('recovery_tools.lock', return_value=mock.MagicMock())
        with locked, mock.patch.object(media, 'redeploy', side_effect=RuntimeError('no')):
            download_vpn.apply(self.config, lambda line: None)
        self.assertTrue(old.exists())
        with (
            locked,
            mock.patch.object(media, 'redeploy') as redeploy,
            mock.patch.object(download_vpn, 'prowlarr_proxy', return_value=''),
        ):
            self.assertEqual(download_vpn.apply(self.config, lambda line: None), 0)
        # The clean-up is no second press: qBittorrent is set up once.
        redeploy.assert_called_once()
        self.assertFalse(old.exists())
        self.assertTrue((files / download_vpn.KINDS['wireguard']).exists())

    def test_a_file_of_the_other_kind_given_while_one_is_set_up_is_set_up_next(self):
        files = download_vpn.folder(self.folder)
        download_vpn.choose(self.folder, True)
        newer = files / download_vpn.KINDS['openvpn']
        # The OpenVPN login kept from before: given again without it, the file uses it.
        login = [files / download_vpn.FACTS[key] for key in ('user', 'password')]
        for path in login:
            path.write_text('kept\n')
            os.utime(path, (1, 1))
        asked = []

        def redeploy(step, app, vpn):
            asked.append(vpn)
            if len(asked) == 1:
                time.sleep(0.01)
                newer.write_text('client\n')  # given on the dashboard meanwhile

        with (
            mock.patch.object(media, 'redeploy', side_effect=redeploy),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(download_vpn, 'prowlarr_proxy', return_value=''),
        ):
            download_vpn.apply(self.config, lambda line: None)
        self.assertEqual(asked, ['wireguard', 'openvpn'])
        self.assertTrue(newer.exists())
        self.assertTrue(all(path.exists() for path in login))
        self.assertFalse((files / download_vpn.KINDS['wireguard']).exists())

    def test_a_backup_holding_the_lock_too_long_is_said_on_the_card(self):
        from recovery_tools import BUSY, Busy

        download_vpn.choose(self.folder, True)
        held = mock.MagicMock()
        held.__enter__.side_effect = Busy(BUSY)
        said = []
        with (
            mock.patch.object(media, 'redeploy') as redeploy,
            mock.patch('recovery_tools.lock', return_value=held) as lock,
            mock.patch.object(download_vpn, 'held_lock_reason', return_value=None) as setup,
        ):
            self.assertEqual(download_vpn.apply(self.config, said.append), 1)
            redeploy.assert_not_called()
            self.assertEqual(
                lock.call_args.kwargs,
                {'patient': True, 'limit': download_vpn.LOCK_WAIT_SECONDS, 'changes_apps': False},
            )
            written = self.written()
            self.assertEqual((written['on'], written['wanted']), (False, True))
            self.assertIn('Nothing was changed yet: a backup or monthly update was still running', written['message'])
            self.assertIn('Press Try again', written['message'])
            self.assertGreater(written['applied_at'], 0)  # the card stops saying it is changing
            self.assertTrue(download_vpn.change_waits(self.folder))  # setup sets it up next
            # Setup holding the lock is named, not a backup the Backups page does not show.
            setup.side_effect = lambda locks: locks[0][1]
            download_vpn.apply(self.config, said.append)
            self.assertIn('Nothing was changed yet: setup (an app being added', self.written()['message'])
            self.assertNotIn('Backups page', self.written()['message'])

    def test_a_change_not_set_up_still_waits_when_the_words_change(self):
        """The report says the change was not set up in a field of its own: a release with
        other words (an upgrade) still restarts qBittorrent for the waiting VPN file."""
        from recovery_tools import BUSY, Busy

        download_vpn.choose(self.folder, True)
        held = mock.MagicMock()
        held.__enter__.side_effect = Busy(BUSY)
        with (
            mock.patch('recovery_tools.lock', return_value=held),
            mock.patch.object(download_vpn, 'held_lock_reason', return_value=None),
        ):
            download_vpn.apply(self.config, lambda line: None)
        self.assertIs(self.written()['unchanged'], True)
        with mock.patch.object(download_vpn, 'NOTHING_CHANGED', 'Made-up words'):
            self.assertTrue(download_vpn.change_waits(self.folder))

    def test_a_report_without_the_field_is_read_by_its_frozen_words(self):
        """A report as 2.0.0-rc.14 wrote it: only the message says the change waits."""
        path = Path(self.folder, 'reports/download-vpn.json')
        for message, waits in (
            ('Nothing was changed yet: a backup or monthly update was still running after 15 minutes.', True),
            ('qBittorrent could not be set up: no space left', False),
            ('', False),
        ):
            path.write_text(json.dumps({'format': 'neko-download-vpn-v1', 'on': True, 'message': message}))
            self.assertEqual(download_vpn.change_waits(self.folder), waits, message)

    def test_an_app_update_left_unfinished_once_the_lock_is_held_is_said_in_plain_words(self):
        """An app update can start, and fail, while the switch waits for the shared lock. The
        card then names it in the words the dashboard's switch uses, never the lock's advice
        for setup at a terminal (sudo commands, "monthly update")."""
        download_vpn.choose(self.folder, True)
        words = 'An app update or the monthly check is not finished yet'
        with (
            mock.patch.object(media, 'redeploy') as redeploy,
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch('migrate.unfinished_job', return_value=words),
        ):
            self.assertEqual(download_vpn.apply(self.config, lambda line: None), 1)
        redeploy.assert_not_called()
        said = self.written()['message']
        self.assertEqual(said, f'{download_vpn.NOTHING_CHANGED}: {words}. Press Try again once it has finished')
        self.assertNotIn('sudo', said)

    def test_the_shared_lock_itself_sends_no_setup_advice_to_the_card(self):
        """The lock is taken without its check for setup at a terminal: the switch checks
        for an unfinished job itself, once the lock is held."""
        import recovery_tools

        download_vpn.choose(self.folder, True)
        journal = Path(self.folder, 'maintenance.json')
        journal.write_text('{"version": "2.0.0"}')
        Path(self.folder, 'installer').mkdir()
        with (
            mock.patch.object(media, 'redeploy') as redeploy,
            mock.patch.object(recovery_tools.neko_common, 'MAINTENANCE_JOURNAL', journal),
            mock.patch.object(recovery_tools.neko_common, 'maintenance_running', return_value=False),
            mock.patch('migrate.unfinished_job', return_value='An app update or the monthly check is not finished yet'),
        ):
            download_vpn.apply(self.config, lambda line: None)
        redeploy.assert_not_called()
        self.assertNotIn('sudo', self.written()['message'])


class LoginCheckTests(unittest.TestCase):
    """Before the saved login is sent to qBittorrent, its port is proved to be its own:
    behind the VPN, the port is the VPN container's of the same project."""

    def answers(self, root, vpn_labels=None, vpn_running=True):
        container = {
            'State': {'Running': True},
            'Config': {
                'Labels': {
                    'com.docker.compose.project': 'neko-qbittorrent',
                    'com.docker.compose.service': 'qbittorrent',
                }
            },
            'Mounts': [{'Type': 'bind', 'Source': str(root / 'appdata/qbittorrent')}],
            'HostConfig': {'NetworkMode': 'container:' + 'b' * 64, 'PortBindings': {}},
        }
        vpn = {
            'State': {'Running': vpn_running},
            'Config': {
                'Labels': vpn_labels
                or {'com.docker.compose.project': 'neko-qbittorrent', 'com.docker.compose.service': 'gluetun'}
            },
            'HostConfig': {'PortBindings': {'8080/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8080'}]}},
        }
        return iter(['a' * 12, json.dumps([container]), json.dumps([vpn])])

    def test_qbittorrents_port_behind_the_vpn_is_its_own_vpn_containers(self):
        import account_setup

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'compose/qbittorrent').mkdir(parents=True)
            (root / 'compose/qbittorrent/compose.yaml').write_text('services: {}\n')
            config = {'data_mount': str(root)}
            with mock.patch.object(account_setup, 'docker', side_effect=self.answers(root)):
                self.assertEqual(account_setup.verify_project(config, 'qbittorrent'), 8080)
            # Another project's container, or one stopped: refused, nothing is sent.
            other = {'com.docker.compose.project': 'neko-sonarr', 'com.docker.compose.service': 'gluetun'}
            for answers in (self.answers(root, vpn_labels=other), self.answers(root, vpn_running=False)):
                with mock.patch.object(account_setup, 'docker', side_effect=answers):
                    with self.assertRaises(RuntimeError):
                        account_setup.verify_project(config, 'qbittorrent')


class AcceptanceTests(unittest.TestCase):
    """The acceptance check of the running containers, with the VPN."""

    def inspect(self, svc, mode='bridge', ports=None, binds=()):
        return {
            'Config': {'Labels': {'com.docker.compose.project': 'neko-qbittorrent', 'com.docker.compose.service': svc}},
            'State': {'Status': 'running', 'Health': {'Status': 'healthy'}},
            'HostConfig': {'NetworkMode': mode},
            'Mounts': [{'Type': 'bind', **b} for b in binds],
            'NetworkSettings': {
                'Ports': ports or {},
                'Networks': {} if mode.startswith('container:') else {'nekoserver-media': {}},
            },
        }

    def test_qbittorrent_behind_the_vpn_and_the_vpns_container_pass(self):
        config = {'data_mount': '/srv/n', 'media_mount': '/mnt/m', 'media': {}}
        files = '/srv/n/secrets/download-vpn/'
        gluetun_ports = {
            '8080/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8080'}],
            '8000/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8190'}],
        }
        vpn = self.inspect(
            'gluetun',
            ports=gluetun_ports,
            binds=[{'Source': files + 'wg0.conf', 'RW': False}, {'Source': files + 'control.toml', 'RW': False}],
        )
        self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'gluetun', False, vpn), ('pass', False))
        # Its files writable, another folder, or a port beyond this PC: refused.
        writable = json.loads(json.dumps(vpn))
        writable['Mounts'][0]['RW'] = True
        self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'gluetun', False, writable)[0], 'fail')
        other = json.loads(json.dumps(vpn))
        other['Mounts'][0]['Source'] = '/srv/n/appdata/qbittorrent'
        self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'gluetun', False, other)[0], 'fail')
        public = json.loads(json.dumps(vpn))
        public['NetworkSettings']['Ports']['8080/tcp'][0]['HostIp'] = '0.0.0.0'
        self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'gluetun', False, public)[0], 'fail')
        # qBittorrent in gluetun's network publishes nothing of its own.
        with mock.patch.object(acceptance, 'mounts_ok', return_value=True):
            behind = self.inspect('qbittorrent', mode='container:4f1c')
            self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'qbittorrent', False, behind)[0], 'pass')
            behind['NetworkSettings']['Ports'] = {'8080/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8080'}]}
            self.assertEqual(acceptance.inspected_state(config, 'qbittorrent', 'qbittorrent', False, behind)[0], 'fail')

    def test_the_vpns_container_is_checked_only_while_the_vpn_is_on(self):
        config = {'data_mount': '/srv/n', 'media': {'services': ['qbittorrent']}, 'media_apps': {'movies': True}}
        checked = []

        def state(config, app, svc, photos):
            checked.append(svc)
            return 'pass', False

        with mock.patch.object(acceptance, 'container_state', side_effect=state):
            for on in (False, True):
                checked.clear()
                with mock.patch.object(download_vpn, 'deployed', return_value=on):
                    rows = acceptance.containers(config)
                self.assertEqual(checked, ['qbittorrent', 'gluetun'] if on else ['qbittorrent'])
        self.assertEqual(rows[-1]['name'], 'qBittorrent / gluetun')


if __name__ == '__main__':
    unittest.main()
