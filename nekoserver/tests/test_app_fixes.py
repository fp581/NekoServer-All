"""Health checks that match what setup writes, hardware video that
remembers your choice, and imports, Nextcloud and onboarding that say what is left."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def client(category_field, category):
    """The download client media-connect.py makes in an Arr app."""
    return [
        {
            'name': 'Neko-qBittorrent',
            'enable': True,
            'implementation': 'QBittorrent',
            'fields': [
                {'name': 'host', 'value': 'qbittorrent'},
                {'name': 'port', 'value': 8080},
                {'name': 'username', 'value': 'u'},
                {'name': category_field, 'value': category},
            ],
        }
    ]


class HealthAuditCategoryTests(unittest.TestCase):
    """Each Arr app names its qBittorrent category field after its media (the media check,
    media.rs, judges by that field: tested there); the connector uses the same list."""

    def test_one_list_for_the_connector_and_the_audit(self):
        import qbit_setup

        connect = load('media_connect_check', 'media-connect.py')
        self.assertIs(connect.CATEGORY_FIELDS, qbit_setup.CATEGORY_FIELDS)


class Jellyfin:
    """Jellyfin's sign-in and encoding settings, as hardware video uses them."""

    def __init__(self, accel='none'):
        self.accel, self.saved = accel, None
        self.headers = {'Authorization': 'MediaBrowser Client="x"'}

    def call(self, endpoint, method='GET', payload=None):
        if endpoint == '/Users/AuthenticateByName':
            return {'AccessToken': 't', 'User': {'Policy': {'IsAdministrator': True}}}
        if endpoint == '/System/Configuration/encoding':
            if method == 'GET':
                return {'HardwareAccelerationType': self.accel, 'QsvDevice': ''}
            self.accel, self.saved = payload['HardwareAccelerationType'], payload
        return {}

    def close(self):
        pass


class HardwareVideoMemoryTests(unittest.TestCase):
    """Switched off by you stays off, also after a run that could not check the app."""

    CHIP = (('intel', '/dev/dri/renderD128', 'qsv', 'qsv'),)

    def setup_run(self, hv, report, jellyfin, check):
        before = hv.previous(report)
        with (
            mock.patch('account_store.enabled', return_value=True),
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p' * 12}),
            mock.patch('account_setup.wait'),
        ):
            done = hv.apps_on(
                {'media': {'services': ['jellyfin']}},
                self.CHIP,
                lambda line: None,
                client_factory=lambda app: jellyfin,
                check=check,
                before=before,
                # Its container is not running (this computer's own Docker is not the test's).
                running=lambda project, service: '',
            )
        hv.outcome(mock.Mock(), report, self.CHIP, done, before)
        return done

    def test_an_inconclusive_run_does_not_forget_you_switched_it_off(self):
        from modules import hardware_video as hv

        works = lambda app, node: {'codecs': ['h264'], 'encode': True, 'qsv': True}
        not_running = lambda app, node: None
        with tempfile.TemporaryDirectory() as d:
            report, jellyfin = Path(d) / 'hardware-video.json', Jellyfin()
            self.assertEqual(self.setup_run(hv, report, jellyfin, works)['jellyfin'], hv.State(hv.Code.ON, 'qsv'))
            jellyfin.accel = 'none'  # you switch it off
            self.assertEqual(self.setup_run(hv, report, jellyfin, not_running)['jellyfin'], hv.State(hv.Code.SOFTWARE))
            self.assertEqual(self.setup_run(hv, report, jellyfin, works)['jellyfin'], hv.State(hv.Code.SWITCHED_OFF))
            self.assertEqual(jellyfin.accel, 'none')

    def test_a_run_without_a_chip_keeps_the_memory(self):
        from modules import hardware_video as hv

        with tempfile.TemporaryDirectory() as d:
            report = Path(d) / 'reports/hardware-video.json'
            report.parent.mkdir()
            report.write_text(json.dumps({'apps': {'jellyfin': hv.REPORT_FIXED[hv.Code.SWITCHED_OFF]}}))
            ctx = mock.Mock(apply=True, config={'data_mount': d, 'media': {'services': ['jellyfin']}})
            with (
                mock.patch.object(hv.gpu, 'graphics', return_value=[]),
                mock.patch.object(hv.gpu, 'render_nodes', return_value=[]),
                mock.patch.object(hv, 'GPU_DEVICE', Path(d) / 'dri'),
            ):
                hv.run(ctx)
            self.assertEqual(hv.previous(report), {'jellyfin': hv.State(hv.Code.SWITCHED_OFF)})


class ChipTakenOutTests(unittest.TestCase):
    """The graphics chip is gone between two setup runs (taken out, switched off in the
    BIOS, the drives moved to another PC): Jellyfin is moved off the chip too, since it does
    not fall back by itself and whatever has to be converted would not play."""

    CHIP = HardwareVideoMemoryTests.CHIP
    CONFIG = {'media': {'services': ['jellyfin']}}

    def setUp(self):
        from modules import hardware_video as hv

        self.hv, self.said = hv, []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.report = self.folder / 'reports/hardware-video.json'
        self.report.parent.mkdir()
        self.jellyfin = Jellyfin()
        for patch in (
            mock.patch('account_store.enabled', return_value=True),
            mock.patch('account_store.get', return_value={'username': 'u', 'password': 'p' * 12}),
            mock.patch('account_setup.wait'),
            mock.patch('account_setup.Client', return_value=self.jellyfin),
            mock.patch.object(hv, 'container', return_value='abc123'),  # the app runs
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def with_chip(self, check):
        before = self.hv.previous(self.report)
        done = self.hv.apps_on(self.CONFIG, self.CHIP, self.said.append, check=check, before=before)
        self.hv.outcome(mock.Mock(), self.report, self.CHIP, done, before)
        return done['jellyfin']

    def without_chip(self):
        ctx = mock.Mock(apply=True, config={'data_mount': str(self.folder), **self.CONFIG})
        ctx.log = self.said.append
        with (
            mock.patch.object(self.hv.gpu, 'graphics', return_value=[]),
            mock.patch.object(self.hv.gpu, 'render_nodes', return_value=[]),
            mock.patch.object(self.hv, 'GPU_DEVICE', self.folder / 'dri'),
        ):
            self.hv.run(ctx)
        return self.hv.previous(self.report).get('jellyfin')

    works = staticmethod(lambda app, node: {'codecs': ['h264'], 'encode': True, 'qsv': True})

    @property
    def on_qsv(self):
        return self.hv.State(self.hv.Code.ON, 'qsv')

    def test_the_setting_setup_made_is_taken_back_and_made_again_when_the_chip_returns(self):
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.CHIP_AWAY))
        self.assertEqual(self.jellyfin.accel, 'none')  # Jellyfin converts in software now
        self.assertTrue(any('Hardware video is off in Jellyfin for now' in line for line in self.said), self.said)
        # A second run without the chip changes nothing and remembers the same.
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.CHIP_AWAY))
        # The chip is back: on again, never taken for "you switched it off".
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        self.assertEqual(self.jellyfin.accel, 'qsv')

    def test_a_chip_that_no_longer_passes_the_apps_check_is_taken_back_too(self):
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        self.assertEqual(self.with_chip(lambda app, node: None), self.hv.State(self.hv.Code.CHIP_AWAY))
        self.assertEqual(self.jellyfin.accel, 'none')
        self.assertEqual(self.with_chip(self.works), self.on_qsv)

    def test_a_setting_you_chose_yourself_is_never_taken_back(self):
        self.jellyfin.accel = 'vaapi'  # chosen in Jellyfin before setup ever ran
        self.assertEqual(self.with_chip(self.works), self.hv.State(self.hv.Code.KEPT, 'vaapi'))
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.KEPT, 'vaapi'))
        self.assertEqual(self.jellyfin.accel, 'vaapi')
        # Nor one you changed after setup made its own.
        self.report.write_text(json.dumps({'apps': {'jellyfin': 'on (qsv)'}}))
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.KEPT, 'vaapi'))
        self.assertEqual(self.jellyfin.accel, 'vaapi')

    def test_switched_off_by_you_stays_your_choice(self):
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        self.jellyfin.accel = 'none'
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.SWITCHED_OFF))
        self.assertEqual(self.with_chip(self.works), self.hv.State(self.hv.Code.SWITCHED_OFF))

    def test_an_app_that_cannot_be_reached_is_said_and_tried_again_next_time(self):
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        with mock.patch('account_setup.wait', side_effect=RuntimeError('jellyfin: unavailable')):
            self.assertEqual(self.without_chip(), self.on_qsv)  # still what it is set to
        self.assertTrue(any('still set to convert video on the graphics chip (qsv)' in line for line in self.said))
        self.assertEqual(self.jellyfin.accel, 'qsv')
        self.assertEqual(self.without_chip(), self.hv.State(self.hv.Code.CHIP_AWAY))

    def test_an_app_that_is_not_running_is_left_for_the_next_run(self):
        self.assertEqual(self.with_chip(self.works), self.on_qsv)
        with mock.patch.object(self.hv, 'container', return_value=None):
            self.assertEqual(self.without_chip(), self.on_qsv)
        self.assertEqual(self.jellyfin.accel, 'qsv')

    def test_switched_off_stays_off_when_the_words_change(self):
        """A release with other words for "you switched it off" reads the earlier run's code."""
        self.with_chip(self.works)
        self.jellyfin.accel = 'none'  # you switch it off
        self.with_chip(self.works)
        with mock.patch.dict(self.hv.STATE_WORDS, {self.hv.Code.SWITCHED_OFF: 'Made-up words for a switched-off app'}):
            self.with_chip(self.works)
        self.assertEqual(self.jellyfin.accel, 'none')

    def test_setups_own_setting_is_known_when_the_words_change(self):
        """The Quick Sync setup made on a chip that fails it is replaced, whatever its words."""
        self.with_chip(self.works)
        no_qsv = lambda app, node: {'codecs': ['h264'], 'encode': True, 'qsv': False}
        with mock.patch.dict(self.hv.STATE_WORDS, {self.hv.Code.ON: 'Hardware video in use ({method})'}):
            self.with_chip(no_qsv)
        self.assertEqual(self.jellyfin.accel, 'vaapi')

    def test_an_old_report_without_codes_is_read_by_its_frozen_words(self):
        """A report as 2.0.0-rc.13 wrote it: only the words, no codes beside them."""
        self.report.write_text(
            json.dumps({'apps': {'jellyfin': 'off: you switched hardware video off in the app, so it is left off'}})
        )
        self.with_chip(self.works)
        self.assertEqual(self.jellyfin.accel, 'none')
        self.report.write_text(json.dumps({'apps': {'jellyfin': 'on (qsv)'}}))
        self.jellyfin.accel = 'qsv'
        self.with_chip(lambda app, node: {'codecs': ['h264'], 'encode': True, 'qsv': False})
        self.assertEqual(self.jellyfin.accel, 'vaapi')  # recognised as setup's own Quick Sync

    def test_the_report_keeps_the_words_for_an_older_release(self):
        """The way back reads only the words: they stay beside the codes."""
        self.with_chip(self.works)
        saved = json.loads(self.report.read_text())
        self.assertEqual(saved['apps'], {'jellyfin': 'on (qsv)'})
        self.assertEqual(saved['states']['jellyfin']['state'], 'on')

    def test_immichs_setting_is_taken_back_the_same_way(self):
        immich = mock.Mock(headers={})
        settings = {'ffmpeg': {'accel': 'qsv', 'accelDecode': True}}
        immich.call.side_effect = lambda endpoint, method='GET', payload=None: (
            {'isAdmin': True, 'accessToken': 't'} if endpoint == '/api/auth/login' else settings
        )
        state = self.hv.immich_back_to_software({'username': 'u', 'password': 'p'}, immich, 'qsv')
        self.assertEqual(state, self.hv.State(self.hv.Code.CHIP_AWAY))
        self.assertEqual(immich.call.call_args_list[2], mock.call('/api/system-config', 'PUT', settings))
        self.assertEqual(settings['ffmpeg']['accel'], 'disabled')


def chip_run(plain_ok, low_power_ok, entries=('VAEntrypointEncSliceLP',)):
    """docker as hardware video calls it: vainfo, then the test encodes."""
    lines = 'VAProfileH264Main : VAEntrypointVLD\n' + ''.join(f'VAProfileH264Main : {e}\n' for e in entries)
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if argv[:2] == ['docker', 'ps']:
            return mock.Mock(stdout='abc123\n', returncode=0)
        if argv[-1:] != ['-']:
            return mock.Mock(stdout=lines, returncode=0)  # vainfo
        ok = low_power_ok if '-low_power' in argv else plain_ok
        return mock.Mock(stdout='', returncode=0 if ok else 1)

    return run, calls


class LowPowerEncoderTests(unittest.TestCase):
    """Intel chips whose only H.264 encoder is the low-power one (Jasper Lake, say)."""

    def test_a_low_power_only_chip_is_tested_in_low_power_mode(self):
        from modules import hardware_video as hv

        run, calls = chip_run(plain_ok=False, low_power_ok=True)
        self.assertEqual(
            hv.probe('jellyfin', '/dev/dri/renderD128', run),
            {'codecs': ['h264'], 'encode': True, 'low_power': True, 'qsv': True},
        )
        self.assertIn('-low_power', calls[-1])  # Quick Sync tried in low-power mode too
        self.assertIn('h264_qsv', calls[-1])

    def test_a_chip_with_the_normal_encoder_is_not_tried_in_low_power_mode(self):
        from modules import hardware_video as hv

        run, calls = chip_run(
            plain_ok=False, low_power_ok=True, entries=('VAEntrypointEncSlice', 'VAEntrypointEncSliceLP')
        )
        self.assertEqual(hv.probe('jellyfin', '/dev/dri/renderD128', run), {'codecs': ['h264'], 'encode': False})
        self.assertFalse(any('-low_power' in argv for argv in calls))

    def test_jellyfin_gets_its_low_power_switch_and_immich_vaapi_stays_in_software(self):
        from modules import hardware_video as hv

        video = {'codecs': ['h264'], 'encode': True, 'low_power': True, 'qsv': False}
        jellyfin = Jellyfin()
        said = hv.configure_jellyfin(
            {'username': 'u', 'password': 'p'}, 'vaapi', '/dev/dri/renderD128', jellyfin, video
        )
        self.assertEqual(said, hv.State(hv.Code.ON, 'vaapi'))
        self.assertIs(jellyfin.saved['EnableIntelLowPowerH264HwEncoder'], True)
        immich = mock.Mock()
        self.assertEqual(
            hv.configure_immich({'username': 'u', 'password': 'p'}, 'vaapi', '/dev/dri/renderD128', immich, video),
            hv.State(hv.Code.LOW_POWER_ONLY),
        )
        immich.call.assert_not_called()
        self.assertIsNone(
            hv.outcome(
                mock.Mock(),
                Path(tempfile.mkdtemp()) / 'r.json',
                [('intel', '/dev/dri/renderD128', 'qsv', 'qsv')],
                {'jellyfin': hv.State(hv.Code.ON, 'vaapi'), 'immich': hv.State(hv.Code.LOW_POWER_ONLY)},
            )
        )

    def test_a_normal_chip_gets_no_low_power_switch(self):
        from modules import hardware_video as hv

        jellyfin = Jellyfin()
        hv.configure_jellyfin(
            {'username': 'u', 'password': 'p'},
            'qsv',
            '/dev/dri/renderD128',
            jellyfin,
            {'codecs': ['h264'], 'encode': True, 'qsv': True},
        )
        self.assertNotIn('EnableIntelLowPowerH264HwEncoder', jellyfin.saved)


class GraphicsDeviceGoneTests(unittest.TestCase):
    """Docker refuses to start a container whose device is missing."""

    def test_immich_starts_without_the_device_when_the_pc_has_none(self):
        from modules import photos

        extra = [
            '-f',
            '/srv/nekoserver/compose/immich/hardware.yaml',
            '-f',
            '/srv/nekoserver/compose/immich/maintenance-images.json',
        ]
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(photos, 'compose_image_override', return_value=extra),
        ):
            said = []
            self.assertEqual(
                photos.usable_additions('compose.yaml', said.append, gpu=Path(d) / 'missing'),
                ['-f', '/srv/nekoserver/compose/immich/maintenance-images.json'],
            )
            self.assertTrue(said)
            self.assertEqual(photos.usable_additions('compose.yaml', said.append, gpu=d), extra)

    def test_the_hardware_video_step_takes_immichs_addition_out(self):
        from modules import hardware_video as hv

        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'compose/immich' / hv.HARDWARE
            target.parent.mkdir(parents=True)
            target.write_text('{}')
            self.assertTrue(hv.drop_immich_chip({'data_mount': d}, lambda line: None))
            self.assertFalse(target.exists())
            self.assertFalse(hv.drop_immich_chip({'data_mount': d}, lambda line: None))


class UnmountedShareTests(unittest.TestCase):
    """A network share not mounted now is gone, like an unplugged drive."""

    def test_an_unmounted_share_is_gone_and_a_finished_import_does_not_nag(self):
        import source_import as si

        with tempfile.TemporaryDirectory() as d:
            media = Path(d) / 'hdd'
            (media / 'library/movies').mkdir(parents=True)
            (Path(d) / 'nas').mkdir()  # the share unmounted: an empty folder on this PC
            source = {
                'category': 'movies',
                'type': 'remote',
                'uri': 'smb://nas/movies',
                'mounted_path': str(Path(d) / 'nas'),
                'copy_to_library': True,
            }
            with mock.patch.object(si, 'findmnt', return_value='ext4'), self.assertRaises(si.SourceGone):
                si.source_folder(source)
            with mock.patch.object(si, 'findmnt', return_value='ext4'):
                row = si.import_one(source, media, True, (None, None), None, {}, again=True)
                self.assertEqual(row['status'], 'needs_setup')
                self.assertIn('The folder is not there', row['reason'])
                row = si.import_one(
                    source, media, True, (None, None), None, {si.source_key(source): 'movies'}, again=True
                )
                self.assertEqual(row['status'], 'imported_earlier')


class NextcloudProxyTests(unittest.TestCase):
    def test_docker_range_is_trusted_and_a_home_range_gateway_only_by_itself(self):
        import gateway_tools

        info = lambda *gateways: json.dumps(
            [{'NetworkSettings': {'Networks': {f'n{i}': {'Gateway': g} for i, g in enumerate(gateways)}}}]
        )
        for gateways, expected in (
            (('172.23.0.1',), ['172.16.0.0/12']),
            (('192.168.80.1',), ['172.16.0.0/12', '192.168.80.1']),
        ):
            with mock.patch.object(gateway_tools, 'command', side_effect=['abc\n', info(*gateways)]):
                self.assertEqual(gateway_tools.cloud_proxies(['docker', 'compose']), expected)


class SeerrSonarrVersionTests(unittest.TestCase):
    def test_sonarr_5_is_not_refused(self):
        import seerr_providers as sp

        seerr, manager = mock.Mock(), mock.Mock()
        seerr.call.return_value = []
        manager.headers = {}
        manager.call.side_effect = lambda endpoint, *a: {
            '/system/status': {'version': '5.0.1.100', 'urlBase': ''},
            '/rootfolder': [],
        }[endpoint]
        with (
            mock.patch.object(sp, 'app_key', return_value='key'),
            self.assertRaisesRegex(sp.SetupRequired, 'library folder'),
        ):
            sp.provider(seerr, manager, '/srv', 'sonarr', False)


class QbitAutomaticModeTests(unittest.TestCase):
    class Fake:
        def __init__(self, automatic):
            self.preferences = {'save_path': '/data/downloads', 'auto_tmm_enabled': automatic}
            self.categories = {}

        def login(self, *a):
            pass

        def close(self):
            pass

        def call(self, endpoint, form=None, json_result=False):
            if endpoint == '/app/preferences':
                return dict(self.preferences)
            if endpoint == '/app/setPreferences':
                self.preferences.update(json.loads(form['json']))
            if endpoint == '/torrents/categories':
                return self.categories
            if endpoint == '/torrents/createCategory':
                self.categories[form['category']] = {'savePath': form['savePath']}
            return {}

    def test_switching_automatic_mode_on_is_said_once(self):
        import qbit_setup

        fake = self.Fake(False)
        said = []
        qbit_setup.configure('u', 'p', apply=True, categories=('music',), client=fake, output=said.append)
        self.assertEqual(sum('automatic mode' in line for line in said), 1)
        said.clear()
        qbit_setup.configure('u', 'p', apply=True, categories=('music',), client=fake, output=said.append)
        self.assertFalse(any('automatic mode' in line for line in said))


def onboarding_services():
    """The apps run_onboarding's settings have (only Sonarr's list), as the step sees them."""
    from neko_common import media_services

    return media_services({'media': {'services': ['sonarr']}})


class OnboardingReasonTests(unittest.TestCase):
    def run_onboarding(self, d, code, checks, previous=None, connecting=None, sources=None, services=('sonarr',)):
        """`code`: what the connecting program ends with; `connecting`: what it ends with
        when it makes the connections without a terminal (`code` when not given);
        `sources`: what the download sources step without a terminal says is left."""
        from modules import onboarding

        release = Path(d) / 'installer/releases' / ('v' + onboarding.VERSION)
        release.mkdir(parents=True)
        (release / 'onboard.py').write_text('')
        (Path(d) / 'reports').mkdir(exist_ok=True)
        (Path(d) / 'reports/onboarding.json').write_text(json.dumps({'checks': checks}))
        logs, commands = [], []

        def ran(cmd, **kwargs):
            commands.append(cmd)
            made = '--configure' in cmd and connecting is not None
            return mock.Mock(returncode=connecting if made else code)

        ctx = mock.Mock(
            apply=True,
            plan=(),
            previous=previous,
            log=logs.append,
            config={'data_mount': d, 'onboarding': {}, 'media': {'services': list(services)}},
        )
        with (
            mock.patch.object(onboarding.sys.stdin, 'isatty', return_value=False),
            mock.patch.object(onboarding.account_store, 'enabled', return_value=False),
            mock.patch.object(onboarding.subprocess, 'run', side_effect=ran),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(onboarding.guided_setup, 'checkpoint', return_value=False),
            mock.patch.object(onboarding, 'sources_without_a_terminal', return_value=sources),
        ):
            result = onboarding.run(ctx)
        self.commands = commands
        return result

    def test_a_failed_connector_is_a_step_left_with_its_reason(self):
        with tempfile.TemporaryDirectory() as d:
            result = self.run_onboarding(
                d,
                2,
                [
                    {'check': 'http:sonarr', 'status': 'pass'},
                    {'check': 'end_to_end_media', 'status': 'needs_setup', 'reason': 'witnessed'},
                    {'check': 'jellyfin:tv', 'status': 'needs_setup', 'reason': 'later'},
                    {'check': 'connector', 'status': 'fail'},
                ],
            )
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('the download sources it was given', result['reason'])
        self.assertIn('retry this step', result['reason'])

    def test_an_app_whose_login_is_not_checked_is_left_out_and_the_others_are_connected(self):
        # qBittorrent behind a download VPN that does not start: Jellyfin and Sonarr are still connected.
        checks = [{'check': 'http:sonarr', 'status': 'pass'}]
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch('modules.onboarding.logins_not_verified', return_value=['qbittorrent', 'seerr']),
        ):
            result = self.run_onboarding(d, 0, checks)
        made = [cmd for cmd in self.commands if '--configure' in cmd]
        self.assertEqual(len(made), 1)
        self.assertIn('--leave-out=qbittorrent', made[0])
        self.assertIn('--leave-out=seerr', made[0])
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('qBittorrent and Seerr are not connected', result['reason'])

    def test_without_a_terminal_an_unfinished_step_is_not_passed_on_the_check_alone(self):
        """An upgrade runs setup without a terminal: the step is not passed on the check
        alone (Lidarr's music folder could still be missing); the connections are made
        there, as at a terminal, asking nothing."""
        checks = [{'check': 'http:sonarr', 'status': 'pass'}]
        unfinished = {'onboarding': {'status': 'needs_setup'}}
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(self.run_onboarding(d, 0, checks, unfinished))
        made = [cmd for cmd in self.commands if '--configure' in cmd]
        self.assertEqual(len(made), 1)
        self.assertIn('--apply', made[0])
        with tempfile.TemporaryDirectory() as d:
            left = self.run_onboarding(d, 0, checks, unfinished, connecting=1)
        self.assertEqual(left['status'], 'needs_setup')
        self.assertIn('retry this step', left['reason'])
        # Finished before, with these very apps: the check is enough, nothing is connected again.
        finished = {'onboarding': {'status': 'success'}}
        with tempfile.TemporaryDirectory() as d:
            self.remember(d, onboarding_services())
            self.assertIsNone(self.run_onboarding(d, 0, checks, finished))
        self.assertFalse(any('--configure' in cmd for cmd in self.commands))
        # Finished before, but an app was added since (or no record says which): connected again.
        for known in (['qbittorrent'], None):
            with self.subTest(known=known), tempfile.TemporaryDirectory() as d:
                if known is not None:
                    self.remember(d, known)
                self.assertIsNone(self.run_onboarding(d, 0, checks, finished))
                self.assertTrue(any('--configure' in cmd for cmd in self.commands))
                # Then the apps connected are recorded, so the next run needs only the check.
                self.assertEqual(
                    json.loads((Path(d) / 'reports/connected-apps.json').read_text())['apps'],
                    sorted(onboarding_services()),
                )

    def test_without_a_terminal_an_added_app_is_connected_although_the_check_fails(self):
        """Sonarr added on the dashboard is not in Seerr yet, so the check alone says
        'needs setup': the connections are made anyway, and the step then passes."""
        checks = [{'check': 'seerr:provider:sonarr', 'status': 'needs_setup', 'reason': 'No provider'}]
        finished = {'onboarding': {'status': 'success'}}
        with tempfile.TemporaryDirectory() as d:
            self.remember(d, ['qbittorrent'])
            self.assertIsNone(self.run_onboarding(d, 1, checks, finished, connecting=0))
            self.assertEqual(
                json.loads((Path(d) / 'reports/connected-apps.json').read_text())['apps'],
                sorted(onboarding_services()),
            )
        self.assertTrue(any('--configure' in cmd for cmd in self.commands))

    @staticmethod
    def remember(folder, apps):
        """A record of the apps an earlier connecting run connected."""
        (Path(folder) / 'reports').mkdir(parents=True, exist_ok=True)
        (Path(folder) / 'reports/connected-apps.json').write_text(json.dumps({'apps': apps}))

    def test_without_a_terminal_the_download_sources_are_set_up_too(self):
        """Without a terminal (as in an upgrade) the download sources are set up too, so
        Prowlarr sends Byparr something."""
        from modules import onboarding

        ran, logs = [], []
        ctx = mock.Mock(log=logs.append, config={'media': {'services': ['prowlarr', 'sonarr']}})

        def run(cmd, **kwargs):
            ran.append((cmd, kwargs.get('stdin')))
            return mock.Mock(returncode=1)

        with mock.patch('recovery_tools.lock', return_value=mock.MagicMock()):
            said = [
                onboarding.sources_without_a_terminal(
                    ctx, settings, Path('/r/media-connect.py'), Path('/r/config.json'), run
                )
                for settings in ({}, {'configure_indexers': False})
            ]
        [(cmd, stdin)] = ran
        self.assertEqual(said, [onboarding.SOURCES_LEFT, None])
        self.assertEqual(
            cmd[1:], ['/r/media-connect.py', '--config', '/r/config.json', '--indexers', '--no-picker', '--apply']
        )
        self.assertEqual(stdin, onboarding.subprocess.DEVNULL)
        self.assertIn('Run  sudo bash install.sh  again', logs[0])

    def test_without_a_terminal_failed_download_sources_leave_the_step_unfinished(self):
        """The check passes and the apps were connected before, but the download sources
        step fails: the step is not passed. It passes once that step ends well."""
        from modules import onboarding

        checks = [{'check': 'http:sonarr', 'status': 'pass'}]
        finished = {'onboarding': {'status': 'success'}}
        services = ('sonarr', 'prowlarr')
        for sources, passed in ((onboarding.SOURCES_LEFT, False), (None, True)):
            with (
                self.subTest(sources=sources),
                tempfile.TemporaryDirectory() as d,
                mock.patch('modules.onboarding.extras_without_a_terminal', return_value=[]),
            ):
                self.remember(d, list(services))
                result = self.run_onboarding(d, 0, checks, finished, sources=sources, services=services)
                if passed:
                    self.assertIsNone(result)
                    continue
                self.assertEqual(result['status'], 'needs_setup')
                self.assertIn('download sources could not all be set up', result['reason'])

    def test_a_step_still_to_set_up_names_its_reason(self):
        with tempfile.TemporaryDirectory() as d:
            result = self.run_onboarding(
                d,
                1,
                [{'check': 'seerr:provider:sonarr', 'status': 'needs_setup', 'reason': 'Profile selection skipped'}],
            )
        self.assertIn('seerr:provider:sonarr: Profile selection skipped', result['reason'])


class OptionalAnswersTests(unittest.TestCase):
    """Setup run again used to ask the optional questions (download sources, indexers,
    the playback test) every time. Now it shows the last answers and asks again only
    when the person wants to change them."""

    def test_the_answers_are_kept_without_secrets_and_read_back(self):
        import neko_common

        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(neko_common.optional_answers(d), {})  # the first run: nothing kept
            neko_common.remember_answer(d, 'backup_times', 'kept')
            neko_common.remember_answer(d, 'indexers', 'none chosen')
            neko_common.remember_answer(d, 'playback', 'skipped')
            kept = json.loads(neko_common.optional_answers_file(d).read_text())
            self.assertEqual(kept, {'backup_times': 'kept', 'indexers': 'none chosen', 'playback': 'skipped'})
            neko_common.optional_answers_file(d).write_text(
                json.dumps({'sources': 7, 'odd': 'x', 'playback': 'skipped'})
            )
            self.assertEqual(neko_common.optional_answers(d), {'playback': 'skipped'})  # only what is known
            neko_common.optional_answers_file(d).write_text('[broken')
            self.assertEqual(neko_common.optional_answers(d), {})

    def test_answers_are_read_only_from_inside_the_ssd(self):
        """The SSD's path comes from the settings file: a link leading out of it is not read."""
        import neko_common

        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere) / 'answers.json'
            outside.write_text(json.dumps({'playback': 'skipped'}))
            file = neko_common.optional_answers_file(d)
            file.parent.mkdir(parents=True)
            file.symlink_to(outside)
            self.assertEqual(neko_common.optional_answers(d), {})
            file.unlink()
            file.write_text(json.dumps({'playback': 'skipped'}))
            self.assertEqual(neko_common.optional_answers(d), {'playback': 'skipped'})

    def test_the_source_wizard_and_the_indexer_choice_keep_how_they_went(self):
        wizard = load('source_wizard', 'source-wizard.py')
        self.assertEqual(wizard.sources_answer(0, 0), 'none added')
        self.assertEqual(wizard.sources_answer(1, 1), 'none added (1 in the list)')
        self.assertEqual(wizard.sources_answer(1, 3), '2 added (3 in the list)')
        connect = load('media_connect', 'media-connect.py')
        with tempfile.TemporaryDirectory() as d:
            schemas = [{'name': 'Alpha', 'implementation': 'A', 'fields': []}]
            answers = iter(['alp', ''])  # the filter, then Enter alone: none chosen
            with (
                mock.patch.object(connect, 'app_key', return_value='k'),
                mock.patch.object(connect, 'request', side_effect=[schemas, [], []]),
                mock.patch('builtins.input', side_effect=answers),
                mock.patch('builtins.print'),
            ):
                connect.configure_indexers(Path(d), False)
            self.assertEqual(
                json.loads((Path(d) / 'config/onboarding-answers.json').read_text()), {'indexers': 'none chosen'}
            )

    def gate(self, d, kept, typed, playback_done=False):
        from modules import onboarding

        release = Path(d) / 'installer/releases' / ('v' + onboarding.VERSION)
        release.mkdir(parents=True, exist_ok=True)
        (release / 'onboard.py').write_text('')
        (Path(d) / 'reports').mkdir(exist_ok=True)
        (Path(d) / 'reports/onboarding.json').write_text(
            json.dumps({'checks': [{'check': 'http:sonarr', 'status': 'pass'}]})
        )
        if kept is not None:
            (Path(d) / 'config').mkdir(exist_ok=True)
            (Path(d) / 'config/onboarding-answers.json').write_text(json.dumps(kept))
        if playback_done:
            (Path(d) / 'reports/onboarding').mkdir(exist_ok=True)
            (Path(d) / 'reports/onboarding/playback.json').write_text('{}')
        logs, printed, asked = [], [], []
        ctx = mock.Mock(
            apply=True,
            plan=(),
            previous=None,
            log=logs.append,
            config={'data_mount': d, 'onboarding': {}, 'media': {'services': ['sonarr', 'prowlarr', 'jellyfin']}},
        )
        del ctx.optional_kept
        del ctx.ask_optional_again  # the shared "ask again?" decision, not made yet in this run
        answers = iter(typed)

        def checkpoint(ctx, title, *a, **k):
            asked.append(title)
            return False

        def typed_in(prompt=''):
            printed.append(prompt)
            return next(answers)

        def shown(*words, **_):
            printed.append(' '.join(str(word) for word in words))

        with (
            mock.patch.object(onboarding.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(onboarding.account_store, 'enabled', return_value=False),
            # The connecting program runs inside setup's process: its script and options.
            mock.patch.object(onboarding.setup_progress, 'run_program', return_value=0) as run,
            mock.patch.object(onboarding.guided_setup, 'checkpoint', checkpoint),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch('builtins.input', typed_in),
            mock.patch('builtins.print', shown),
        ):
            onboarding.run(ctx)
        return [run.call_args[0][0], *run.call_args[0][1]], printed, asked, logs

    def test_a_rerun_shows_the_last_answers_and_asks_again_only_on_yes(self):
        kept = {'sources': 'none added', 'indexers': 'none chosen', 'playback': 'skipped'}
        with tempfile.TemporaryDirectory() as d:
            # The first run: nothing kept, every question asked, nothing extra said.
            cmd, printed, asked, logs = self.gate(d, None, [])
            # Media a person has is asked on the storage page, not here.
            self.assertNotIn('--sources', cmd)
            self.assertIn('--indexers', cmd)
            # The playback test is never asked during the run: noted as not tried yet.
            self.assertEqual(asked, [])
            self.assertIn(onboarding_words().PLAYBACK_LATER, logs)
            self.assertFalse([line for line in printed if 'Last time' in line])
            self.assertEqual(
                json.loads((Path(d) / 'config/onboarding-answers.json').read_text()), {'playback': 'skipped'}
            )
        with tempfile.TemporaryDirectory() as d:
            # Run again, answers kept, no: nothing is asked again.
            cmd, printed, asked, logs = self.gate(d, kept, ['no'])
            self.assertNotIn('--sources', cmd)
            # The sources step still runs, asking nothing: it adds the recommended ones
            # Prowlarr lacks.
            self.assertIn('--indexers', cmd)
            self.assertIn('--no-picker', cmd)
            self.assertIn('--libraries', cmd)  # not a question: still done
            self.assertEqual(asked, [])
            self.assertIn('Last time, the optional questions were answered this way:', printed)
            self.assertNotIn('  Download sources: none added', printed)
            self.assertIn('  Download sources (Prowlarr): none chosen', printed)
            self.assertIn('  Playback test: skipped', printed)
            self.assertTrue(any('Change any of these answers?' in line for line in printed), printed)
            self.assertIn('Optional questions: kept as answered last time', logs)
            self.assertIn(onboarding_words().PLAYBACK_LATER, logs)
        with tempfile.TemporaryDirectory() as d:
            # Yes: asked as on the first run.
            cmd, printed, asked, logs = self.gate(d, kept, ['yes'])
            self.assertNotIn('--sources', cmd)
            self.assertIn('--indexers', cmd)
            self.assertNotIn('--no-picker', cmd)
            self.assertEqual(asked, [])
            self.assertIn('Optional questions: asked again', logs)
        with tempfile.TemporaryDirectory() as d:
            # The playback test done already is not listed; a question with no kept answer is asked.
            cmd, printed, asked, logs = self.gate(d, {'sources': '1 added (1 in the list)'}, ['no'], playback_done=True)
            self.assertNotIn('--sources', cmd)
            self.assertIn('--indexers', cmd)
            self.assertFalse([line for line in printed if 'Playback test' in line])

    def test_the_connecting_program_takes_the_kept_sources_answer_and_hands_it_on(self):
        # An upgrade with kept answers passes --no-picker: onboard.py must take it, or
        # connecting the apps ends unfinished.
        onboard = load('onboard_no_picker', 'onboard.py')
        with mock.patch.object(onboard, 'checked_settings', str):  # no settings file read
            p = onboard.arguments()
        a = p.parse_args(['--config', 'my-config.json', '--configure', '--apply', '--indexers', '--no-picker'])
        onboard.refuse_option_mixes(p, a)
        cmd, _ = onboard.connector_command(a, ['prowlarr', 'sonarr'], Path('/srv/x'), Path('/mnt/y'))
        self.assertEqual(cmd[cmd.index('--indexers') + 1], '--no-picker')
        alone = p.parse_args(['--config', 'my-config.json', '--configure', '--no-picker'])
        with mock.patch('sys.stderr'), self.assertRaises(SystemExit):
            onboard.refuse_option_mixes(p, alone)


def onboarding_words():
    from modules import onboarding

    return onboarding


class NextcloudSettingsTests(unittest.TestCase):
    def test_a_missing_enabled_means_set_up_everywhere(self):
        import config_checks

        config = {'nextcloud': {'admin_user': 'admin'}}
        config_checks.nextcloud_default(config, ())
        self.assertIs(config['nextcloud']['enabled'], True)
        off = {'nextcloud': {'enabled': False}}
        config_checks.nextcloud_default(off, ('nextcloud',))
        self.assertIs(off['nextcloud']['enabled'], False)
        # No section and no Nextcloud step: nothing installed it.
        empty = {}
        config_checks.nextcloud_default(empty, ('media',))
        self.assertEqual(empty, {})
        config_checks.nextcloud_default(empty, ('nextcloud',))
        self.assertEqual(empty, {'nextcloud': {'enabled': True}})

    def test_every_reader_reads_a_missing_enabled_as_on(self):
        """capacity.py, dashboard.py and photo_backup.py (and neko_common.drive_holds) read
        a settings file without "enabled" as Nextcloud off, the rest as on: one Nextcloud
        was on in one place and missing from the dashboard and the weekly USB copy."""
        import gateway_tools
        import neko_common
        import placement
        import recovery_wizard
        from modules import capacity, dashboard, photo_backup, storage

        nothing = json.loads((ROOT / 'config.json').read_text())
        nothing['media_apps'] = {'photos': False, 'movies': False, 'music': False}
        for section, on in (({'admin_user': 'admin'}, True), ({'enabled': True}, True), ({'enabled': False}, False)):
            config = {**nothing, 'nextcloud': section}
            with self.subTest(section=section):
                self.assertIs(neko_common.nextcloud_enabled(config), on)
                self.assertEqual('Nextcloud' in capacity.usb_pending_words(config), on)
                self.assertEqual(dashboard.collector_settings(config, 3600)['nextcloud'], {'enabled': on})
                self.assertEqual(photo_backup.copies(config), (False, on))
                self.assertEqual('Nextcloud' in neko_common.drive_holds(config, 'media_hdd'), on)
                self.assertIs(gateway_tools.installed(config, 'nextcloud'), on)
                self.assertIs(placement.applies(config, placement.CLOUD), on)
                self.assertIs(storage.asked_where(config, 'cloud'), on)
                self.assertIs(recovery_wizard.nextcloud_on(config), on)

    def test_its_database_gets_a_minute_to_stop(self):
        from modules import nextcloud

        config = {'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media', 'nextcloud': {}}
        self.assertEqual(
            nextcloud.model(config, 'nextcloud:31-apache')['services']['database']['stop_grace_period'], '60s'
        )


class SourceWizardLevelTests(unittest.TestCase):
    """Its folders become the library's shows, films and artists."""

    def wizard(self):
        return load('source_wizard_levels', 'source-wizard.py')

    def test_a_single_shows_folder_or_loose_files_are_warned_about(self):
        wizard = self.wizard()
        with tempfile.TemporaryDirectory() as d:
            show = Path(d) / 'Breaking Bad'
            for name in ('Season 1', 'Season 02'):
                (show / name).mkdir(parents=True)
            self.assertIn('one show', wizard.level_warning(show, 'tv'))
            (Path(d) / 'film.mkv').write_text('')
            self.assertIn('video files', wizard.level_warning(d, 'movies'))
            shows = Path(d) / 'Shows'
            (shows / 'Breaking Bad').mkdir(parents=True)
            self.assertIsNone(wizard.level_warning(shows, 'tv'))
            self.assertIsNone(wizard.level_warning(Path(d) / 'not plugged in', 'tv'))

    def test_answering_no_to_the_warning_adds_nothing(self):
        wizard = self.wizard()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'Season 1').mkdir()
            replies = iter(['yes', 'tv', 'local', 'One show', d, 'no', 'no'])
            asked = []

            def reader(prompt):
                asked.append(prompt)
                return next(replies)

            with mock.patch('builtins.print'):
                sources = wizard.collect({}, reader)['sources']
        self.assertEqual(sources, [])
        self.assertTrue(any('contains your shows' in p for p in asked))


class MusicOnTheMediaDriveTests(unittest.TestCase):
    """Setup may put the music on the media drive (its recommended choice when that drive
    has more room): the library check, Lidarr's music folder and the source import look
    for it there, not on the SSD, so connecting the apps finishes and imported music goes
    where Navidrome and Lidarr look."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ssd, self.media = Path(tmp.name) / 'ssd', Path(tmp.name) / 'media'
        for name in ('movies', 'tv', 'music', 'downloads'):
            (self.media / 'library' / name).mkdir(parents=True)
        self.ssd.mkdir()
        self.music = self.media / 'library/music'

    def test_the_library_check_looks_where_the_music_is(self):
        import onboard

        rows = {r['check']: r['status'] for r in onboard.report(self.ssd, self.media, False, (), self.music)}
        self.assertEqual(rows['library:music'], 'pass')
        # Without being told, it still expects the SSD (the default place for music).
        rows = {r['check']: r['status'] for r in onboard.report(self.ssd, self.media, False, ())}
        self.assertEqual(rows['library:music'], 'needs_setup')

    def test_lidarr_gets_its_music_folder_on_the_media_drive(self):
        connect = load('media_connect_music', 'media-connect.py')
        calls, folders = [], []

        def request(app, key, endpoint, method='GET', payload=None):
            # A stand-in Lidarr: it keeps the folder it is given, and has one of each profile.
            calls.append((endpoint, method))
            if endpoint != '/rootfolder':
                return [{'id': 1, 'name': 'Any'}]
            if method == 'POST':
                folders.append({**payload, 'accessible': True})
            return folders

        with mock.patch.object(connect, 'app_key', return_value='k'), mock.patch.object(connect, 'request', request):
            connect.configure_root_folders(self.ssd, self.media, True, ('lidarr',), music=self.music)
        self.assertIn(('/rootfolder', 'POST'), calls)
        folders.clear()
        with mock.patch.object(connect, 'app_key', return_value='k'), mock.patch.object(connect, 'request', request):
            with self.assertRaisesRegex(RuntimeError, 'lidarr'):
                connect.configure_root_folders(self.ssd, self.media, True, ('lidarr',))

    def test_imported_music_goes_to_the_drive_setup_chose(self):
        import source_import

        roots = []
        config = {
            'data_mount': str(self.ssd),
            'media_mount': str(self.media),
            'media': {},
            'locations': {'music': 'media'},
        }
        source = {'type': 'local', 'path': '/srv/elsewhere', 'category': 'music'}

        def imported(source, root, *rest, **kw):
            roots.append(root)
            return {'status': 'copied'}

        with (
            mock.patch.object(source_import.os.path, 'ismount', return_value=True),
            mock.patch.object(source_import, 'import_one', imported),
        ):
            source_import.run(config, [source])
        self.assertEqual(roots, [self.media])


# The connecting step asks Docker first (modules/onboarding.docker_running); these tests
# run it on a PC that may have no Docker, so Docker answers here.
_DOCKER = None


def setUpModule():
    global _DOCKER
    from modules import onboarding as _onboarding

    _DOCKER = mock.patch.object(_onboarding, 'docker_running')
    _DOCKER.start()


def tearDownModule():
    _DOCKER.stop()


if __name__ == '__main__':
    unittest.main()
