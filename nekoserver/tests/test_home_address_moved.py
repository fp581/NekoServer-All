"""The router gave the server another home-network address (after a restart, a new router).

The home gateway's start check waits for the saved address, which never comes back. Two
things must still work then:
- the dashboard says so: its collector lists this PC's addresses with `ip`, which needs a
  netlink socket; without one the check would say "unknown" and show no alert;
- setup run again moves the gateway to the new address at once: `systemctl enable --now`
  would join the start still waiting for the old address and time out after 30 s
  ("Gateway command took over 30 seconds").
"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gateway_tools  # noqa: E402
from modules import dashboard  # noqa: E402


class HomeAddressMovedTests(unittest.TestCase):
    def test_the_collector_may_list_this_pcs_addresses(self):
        units = dashboard.units(Path('/srv/n'), Path('/opt/neko'), Path('/etc/neko/config.json'), 8787, 60)
        collector = units['nekoserver-dashboard-collect.service']
        line = next(row for row in collector.splitlines() if row.startswith('RestrictAddressFamilies='))
        self.assertIn('AF_NETLINK', line.split('=', 1)[1].split())
        self.assertIn('AF_UNIX', line.split('=', 1)[1].split())

    def test_the_collector_may_read_addresses_but_not_change_the_network(self):
        # AF_NETLINK alone would let this root unit add or change links; without
        # CAP_NET_ADMIN, `ip -j address show up` still reads and every change is refused.
        units = dashboard.units(Path('/srv/n'), Path('/opt/neko'), Path('/etc/neko/config.json'), 8787, 60)
        rows = units['nekoserver-dashboard-collect.service'].splitlines()
        caps = next(row for row in rows if row.startswith('CapabilityBoundingSet='))
        self.assertNotIn('~', caps)  # a list of what it keeps, not of what it is denied
        self.assertNotIn('CAP_NET_ADMIN', caps)
        self.assertTrue(any(row.startswith('RestrictAddressFamilies=') and 'AF_NETLINK' in row for row in rows))

    def test_setup_restarts_the_gateway_instead_of_joining_a_start_that_still_waits(self):
        ran = []
        with mock.patch.object(gateway_tools, 'command', side_effect=lambda args, **_: ran.append(list(args)) or ''):
            gateway_tools.start_lan_gateway()
        self.assertNotIn('--now', [word for args in ran for word in args])
        self.assertIn(['systemctl', 'enable', gateway_tools.GATEWAY_LAN_UNIT], ran)
        self.assertEqual(ran[-1], ['systemctl', 'restart', gateway_tools.GATEWAY_LAN_UNIT])

    def test_a_gateway_that_used_up_its_start_limit_while_it_waited_is_started_again(self):
        """At boot the gateway waits 240 s for the old address, fails, and Restart=on-failure
        can use up StartLimitBurst=6. systemd would then refuse setup's restart for 30
        minutes ("Gateway command failed (systemctl restart nekoserver-gateway-lan.service)"),
        though setup run again is the fix the dashboard's "home address changed" alert gives.
        Setup clears the limit first (reset-failed)."""
        unit = gateway_tools.GATEWAY_LAN_UNIT
        limit_hit = [True]

        def systemctl(args, **_):
            if args == ['systemctl', 'reset-failed', unit]:
                limit_hit[0] = False
            elif args == ['systemctl', 'restart', unit] and limit_hit[0]:
                raise gateway_tools.CommandFailed(
                    f'Gateway command failed (systemctl restart {unit}): Job for {unit} failed because '
                    'start of the service was attempted too often.',
                    1,
                    '',
                    f'Job for {unit} failed because start of the service was attempted too often.\n',
                )
            return ''

        with mock.patch.object(gateway_tools, 'command', side_effect=systemctl) as called:
            gateway_tools.start_lan_gateway()
        self.assertEqual(called.call_args_list[-1].args[0], ['systemctl', 'restart', unit])
        self.assertFalse(limit_hit[0])


if __name__ == '__main__':
    unittest.main()
