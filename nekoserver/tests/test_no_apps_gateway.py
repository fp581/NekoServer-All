"""With every app off, the home-addresses step has nothing to do and is done: it never
fails with "No app for the gateway" and leaves setup "almost ready"."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib
import sys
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
            ):
                self.assertIsNone(step.run(ctx))
            if name.endswith('gateway_lan'):
                gone.assert_called_once()  # no home addresses: nothing follows a change of them
            self.assertIn('No app that you open from other devices is set up', said[0])

    def test_one_app_or_a_list_of_ones_own_is_not_skipped(self):
        self.assertFalse(gateway_tools.no_apps({**NONE, 'nextcloud': {'enabled': True}}))
        self.assertFalse(gateway_tools.no_apps({**NONE, 'gateway': {'services': ['jellyfin']}}))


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
