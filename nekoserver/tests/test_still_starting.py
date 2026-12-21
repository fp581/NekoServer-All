"""A container whose health check has not finished yet is marked so by a field of its
check row (acceptance.containers: 'starting'), which the first checkup and the gateway
step wait on; the row's detail is only the words a person reads."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance  # noqa: E402
import first_checkup  # noqa: E402
import gateway_tools  # noqa: E402

REWORDED = 'Reworded: give it a minute, it is warming up.'
STARTING_ROW = {'id': 'container:jellyfin', 'name': 'Jellyfin', 'status': 'fail', 'detail': REWORDED, 'starting': True}


class Stop(Exception):
    """Ends the gateway step once it went past its wait."""


class StartingTests(unittest.TestCase):
    def test_a_starting_container_is_marked_by_a_field(self):
        with (
            mock.patch.object(acceptance, 'media_services', return_value=['jellyfin']),
            mock.patch.object(acceptance, 'container_state', return_value=('fail', True)),
        ):
            row = acceptance.containers({'data_mount': '/srv/nekoserver'})[0]
        self.assertIs(row['starting'], True)
        self.assertEqual(row['detail'], acceptance.STARTING)
        with (
            mock.patch.object(acceptance, 'media_services', return_value=['jellyfin']),
            mock.patch.object(acceptance, 'container_state', return_value=('fail', False)),
        ):
            self.assertNotIn('starting', acceptance.containers({'data_mount': '/srv/nekoserver'})[0])

    def test_the_first_checkup_waits_for_it_whatever_its_words(self):
        reports = iter([{'automatic': [STARTING_ROW]}, {'automatic': [{**STARTING_ROW, 'status': 'pass'}]}])
        slept = []
        with (
            mock.patch.object(acceptance, 'inspect', side_effect=lambda *_: next(reports)),
            mock.patch.object(acceptance, 'save'),
        ):
            passed, problems = first_checkup.inspect({}, sleep=slept.append, clock=lambda: 0)
        self.assertEqual((passed, problems, slept), (1, [], [10]))

    def test_the_gateway_step_waits_for_it_whatever_its_words(self):
        rows = iter([[STARTING_ROW], []])
        slept = []
        with (
            mock.patch.object(gateway_tools, 'selected', return_value=[]),
            mock.patch.object(gateway_tools, 'local_opener'),
            mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False),
            mock.patch.object(gateway_tools, 'unverified_containers', side_effect=lambda *_: next(rows)),
            mock.patch.object(gateway_tools.health, 'applications', side_effect=Stop),
            self.assertRaises(Stop),
        ):
            gateway_tools.readiness({'gateway': {'confirmed_services': []}}, sleep=slept.append, clock=lambda: 0)
        self.assertEqual(slept, [10])


if __name__ == '__main__':
    unittest.main()
