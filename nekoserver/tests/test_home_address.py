"""1.1.0: the server's address on the home network changes (a new router, another address
after a restart) and NekoServer moves to it by itself. Seen on a real server moved to
another home: every home address was dead until someone ran setup in a terminal."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import home_address  # noqa: E402
from modules import gateway_lan  # noqa: E402

SAVED = {'data_mount': '/srv/x', 'gateway': {'lan_ip': '192.168.1.35', 'lan_cidr': '192.168.1.0/24'}}
NEW = [{'interface': 'wlan0', 'ip': '192.168.31.11', 'cidr': '192.168.31.0/24'}]


def due(seen=None, here=False, rows=NEW, config=SAVED, now=1000.0):
    return home_address.due(config, seen or {}, now, lambda c: here, lambda: rows, lambda rows: rows[0])


class DueTests(unittest.TestCase):
    def test_nothing_is_moved_while_the_saved_address_is_this_servers(self):
        self.assertEqual(due(here=True), ('same', None))

    def test_no_address_chosen_or_no_network_is_left_alone(self):
        self.assertEqual(due(config={'gateway': {}}), ('none', None))
        self.assertEqual(due(config={'gateway': {'lan_ip': 'auto', 'lan_cidr': 'auto'}}), ('none', None))
        # A cable out, the router off: the saved address is kept, the gateway waits.
        self.assertEqual(due(rows=[]), ('offline', None))

    def test_a_new_address_is_followed_only_once_it_is_still_there_at_the_next_look(self):
        self.assertEqual(due(), ('wait', '192.168.31.11'))
        self.assertEqual(due({'address': '192.168.31.11'}), ('move', '192.168.31.11'))
        self.assertEqual(due({'address': '192.168.31.99'}), ('wait', '192.168.31.11'))  # changed again meanwhile
        # Setup that did not work for it is not run again every five minutes.
        failed = {'address': '192.168.31.11', 'failed_at': 900.0}
        self.assertEqual(due(failed), ('wait', '192.168.31.11'))
        self.assertEqual(due(failed, now=900.0 + home_address.TRY_AGAIN), ('move', '192.168.31.11'))


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.seen = self.root / 'seen.json'
        self.config = {**SAVED, 'data_mount': str(self.root)}
        self.said, self.setups = [], []
        self.here, self.rows, self.fails = False, NEW, False

    def look(self, now=1000.0):
        import network_access

        def setup(config, settings, log, out=print):
            self.setups.append((settings, Path(log).name))
            if self.fails:
                raise RuntimeError('setup ended with a failed step')

        with (
            mock.patch('neko_common.read_settings', return_value=self.config),
            mock.patch.object(network_access, 'still_here', lambda config: self.here),
            mock.patch.object(network_access, 'candidates', lambda: self.rows),
        ):
            return home_address.run(
                ['kept.json', 'own.json'], self.said.append, lambda: now, self.seen, setup, lambda out, work: work()
            )

    def test_the_second_look_runs_setup_again(self):
        self.assertEqual(self.look(), 0)
        self.assertEqual(self.setups, [])
        self.assertIn('it has 192.168.31.11 now', self.said[0])
        self.assertEqual(self.look(), 0)
        self.assertEqual(self.setups, [('kept.json', home_address.LOG_NAME)])  # the settings kept with the release
        self.assertIn('moved from 192.168.1.35 to 192.168.31.11', self.said[1])
        self.assertIn('are at 192.168.31.11 now', self.said[2])
        self.assertEqual(home_address.read_seen(self.seen), {})
        # Setup wrote the new address: the next look finds it this server's, and does nothing.
        self.here = True
        self.assertEqual(self.look(), 0)
        self.assertEqual(len(self.setups), 1)

    def test_setup_that_does_not_finish_is_said_and_tried_again_an_hour_later(self):
        self.fails = True
        self.look()
        self.assertEqual(self.look(), 1)
        self.assertIn('setup did not finish (setup ended with a failed step)', self.said[-1])
        self.look(now=1000.0 + 600)
        self.assertEqual(len(self.setups), 1)
        self.look(now=1000.0 + home_address.TRY_AGAIN)
        self.assertEqual(len(self.setups), 2)

    def test_an_address_that_came_back_and_a_network_that_is_away_forget_the_look(self):
        self.look()
        self.assertTrue(home_address.read_seen(self.seen))
        self.rows = []
        self.look()
        self.assertEqual(home_address.read_seen(self.seen), {})
        self.assertIn('no home-network address now', self.said[-1])
        self.assertEqual(self.setups, [])

    def test_an_upgrade_or_a_drive_move_at_work_is_waited_out(self):
        import network_access

        self.seen.write_text(json.dumps({'format': home_address.FORMAT, 'address': '192.168.31.11'}))
        with (
            mock.patch('neko_common.read_settings', return_value=self.config),
            mock.patch.object(network_access, 'still_here', lambda config: False),
            mock.patch.object(network_access, 'candidates', lambda: NEW),
        ):
            code = home_address.run(['kept.json'], self.said.append, lambda: 1.0, self.seen, None, lambda out, work: 2)
        self.assertEqual(code, 0)
        self.assertIn('looked at again afterwards', self.said[-1])


class UnitTests(unittest.TestCase):
    def test_the_job_runs_this_releases_program_with_both_settings_files(self):
        units = gateway_lan.move_units('/srv/n', '/home/ana/NekoServer/my-config.json')
        service, timer = (units[name] for name in gateway_lan.MOVE_UNITS)
        bundle = f'/srv/n/installer/releases/v{gateway_lan.VERSION}'
        self.assertIn(
            f'ExecStart=/usr/bin/python3 -Es {bundle}/home_address.py run --config {bundle}/config.json '
            '--config "/home/ana/NekoServer/my-config.json"\n',
            service,
        )
        self.assertIn('OnBootSec=4min', timer)
        self.assertIn('OnUnitInactiveSec=5min', timer)
        for text in units.values():
            self.assertTrue(text.startswith('[Unit]\nDescription=NekoServer '))  # one of NekoServer's own
        # Setup run from the copy kept on the SSD names that one file once.
        again = gateway_lan.move_units('/srv/n', f'{bundle}/config.json')[gateway_lan.MOVE_UNITS[0]]
        self.assertEqual(again.count('--config'), 1)


if __name__ == '__main__':
    unittest.main()
