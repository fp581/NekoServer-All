"""With every app off, the home-addresses step has nothing to do and is done: it never
fails with "No app for the gateway" and leaves setup "almost ready"."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gateway_tools  # noqa: E402
from neko_common import SHARED  # noqa: E402

NONE = {
    'media_apps': {'photos': False, 'movies': False, 'music': False},
    'nextcloud': {'enabled': False},
    'gateway': {'services': list(gateway_tools.DEFAULT_SERVICES)},  # the template's list
}


class NoAppsTests(unittest.TestCase):
    def test_no_app_means_nothing_to_do_not_a_failure(self):
        self.assertTrue(gateway_tools.no_apps(NONE))
        for name in ('modules.gateway_lan', 'modules.gateway_tailnet'):
            step = importlib.import_module(name)
            said = []
            ctx = types.SimpleNamespace(config=NONE, apply=True, log=said.append)
            forget = mock.patch.object(step, 'forget_moves', create=True)
            with (
                mock.patch.object(gateway_tools, 'configure', side_effect=AssertionError('configured')),
                forget as gone,
                mock.patch.object(step, 'forget_addresses', create=True) as home,
                mock.patch.object(gateway_tools, 'forget_app_routes') as routes,
            ):
                self.assertIsNone(step.run(ctx))
            if name.endswith('gateway_lan'):
                gone.assert_called_once()  # no home addresses: nothing follows a change of them
                home.assert_called_once()
            else:
                routes.assert_called_once()
            self.assertIn('No app that you open from other devices is set up', said[0])

    def test_one_app_or_a_list_of_ones_own_is_not_skipped(self):
        self.assertFalse(gateway_tools.no_apps({**NONE, 'nextcloud': {'enabled': True}}))
        self.assertFalse(gateway_tools.no_apps({**NONE, 'gateway': {'services': ['jellyfin']}}))


class LastAppRemovedTests(unittest.TestCase):
    """The last app with an address switched off: no address is left that leads to it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {**NONE, 'data_mount': str(self.root)}
        self.said = []

    def keep(self, path, value):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(json.dumps(value))

    def kept(self, path):
        return json.loads((self.root / path).read_text())

    def test_the_apps_tailscale_routes_go_and_the_dashboards_stays(self):
        host = 'neko.tail1234.ts.net'
        ours = gateway_tools.desired(host, ['jellyfin', 'immich'], 'http://127.0.0.1:8099')
        theirs = {'TCP': {'9000': {'HTTPS': True}}, 'Web': {host + ':9000': {'Handlers': {}}}}
        state = {k: {**ours[k], **theirs[k]} for k in ('TCP', 'Web')}
        self.keep(
            'gateway/tailnet-owned.json', {'format': 'neko-tailnet-owned-v1', 'status': 'configured', 'owned': ours}
        )
        links = {'jellyfin': 'https://a/', 'immich': 'https://b/', 'dashboard': 'https://c/'}
        self.keep(gateway_tools.TAILNET_REPORT, {'services': ['jellyfin', 'immich'], 'links': links})
        off = []
        with (
            mock.patch.object(gateway_tools, 'serve_state', return_value=state),
            mock.patch.object(gateway_tools, 'route_off', off.append),
            mock.patch.object(gateway_tools.recovery_tools, 'lock', return_value=contextlib.nullcontext()),
        ):
            self.assertTrue(gateway_tools.forget_app_routes(self.config, self.said.append))
            self.assertEqual(off, ['8443', '8445'])
            # A second run finds nothing left to do.
            self.assertFalse(gateway_tools.forget_app_routes(self.config, self.said.append))
        self.assertEqual(list(self.kept('gateway/tailnet-owned.json')['owned']['TCP']), ['8448'])
        report = self.kept(gateway_tools.TAILNET_REPORT)
        self.assertEqual((report['services'], report['links']), ([], {'dashboard': 'https://c/'}))
        self.assertIn('Tailscale addresses of your apps are off', self.said[0])

    def test_a_server_without_tailscale_routes_asks_tailscale_nothing(self):
        with mock.patch.object(gateway_tools, 'serve_state', side_effect=AssertionError('asked')):
            self.assertFalse(gateway_tools.forget_app_routes(self.config, self.said.append))

    def test_the_home_gateway_is_stopped_and_its_service_and_report_go(self):
        from modules import gateway_lan

        units = self.root / 'units'
        units.mkdir()
        unit = units / gateway_tools.GATEWAY_LAN_UNIT
        self.keep(gateway_tools.LAN_REPORT, {'services': ['jellyfin']})
        ctx = types.SimpleNamespace(config=self.config, log=self.said.append)
        ran = []
        with mock.patch.object(gateway_lan, 'SYSTEMD_UNITS', units):
            unit.write_text('[Unit]\nDescription=Someone else\n')
            gateway_lan.forget_addresses(ctx, run=lambda argv, **_: ran.append(argv))
            self.assertTrue(unit.is_file())  # not NekoServer's: not touched
            self.assertEqual(ran, [])
            unit.write_text(gateway_tools.unit({'data_mount': '/s', 'media_mount': '/m'}, Path('/c'), Path('/t')))
            gateway_lan.forget_addresses(ctx, run=lambda argv, **_: ran.append(argv))
        self.assertFalse(unit.exists())
        self.assertFalse((self.root / gateway_tools.LAN_REPORT).exists())
        self.assertEqual(ran[0], ['systemctl', 'disable', '--now', gateway_tools.GATEWAY_LAN_UNIT])


class GatewayRestartTests(unittest.TestCase):
    def test_a_refused_start_check_stops_the_restarts(self):
        """With its start check refusing (the home address gone, say), the gateway is not
        started again every 10 s for ever: systemd's default limit of 5 starts in 10 s never
        stops that, so the unit has a limit of its own that ends the tries."""
        text = gateway_tools.unit({'data_mount': '/srv/n', 'media_mount': '/mnt/m'}, Path('/opt/x'), Path('/s'))
        fields = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
        seconds = {'s': 1, 'min': 60}

        def length(value):
            number = value.rstrip('mins')
            return int(number) * seconds[value[len(number) :]]

        self.assertEqual(fields['Restart'], 'on-failure')  # a crash is still started again
        tries = int(fields['StartLimitBurst'])
        self.assertLess(tries * length(fields['RestartSec']), length(fields['StartLimitIntervalSec']))
        self.assertLessEqual(tries, 10)
        self.assertLess(text.index('StartLimitBurst='), text.index('[Service]'))  # read only in [Unit]

    def test_the_start_check_is_given_the_time_it_waits_for_the_home_address(self):
        """After a power cut the PC is up before the router gives it its home address, so
        the start check waits for the address (startup.rs wait_for_lan) instead of using up
        its tries in a minute. systemd must let it wait, and the tries must still end with
        the address gone for good."""
        text = gateway_tools.unit({'data_mount': '/srv/n', 'media_mount': '/mnt/m'}, Path('/opt/x'), Path('/s'))
        fields = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
        wait = SHARED['gateway_start']['address_wait_seconds']
        self.assertGreaterEqual(wait, 120)  # a home router's start, after the PC's
        self.assertGreater(int(fields['TimeoutStartSec'].rstrip('s')), wait)  # systemd's default is 90 s
        self.assertGreater(text.index('TimeoutStartSec='), text.index('[Service]'))
        tries = int(fields['StartLimitBurst'])
        each = wait + int(fields['RestartSec'].rstrip('s'))
        self.assertLess(tries * each, int(fields['StartLimitIntervalSec'].rstrip('s')))


if __name__ == '__main__':
    unittest.main()
