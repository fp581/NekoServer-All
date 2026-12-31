"""A container whose health check has not finished yet is marked so by a field of its
check row (acceptance.containers: 'starting'), which the first checkup and the gateway
step wait on (the gateway step's own test: test_gateway_cloud_origin.py); the row's detail
is only the words a person reads."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance  # noqa: E402
import cloud_checks  # noqa: E402
import first_checkup  # noqa: E402

REWORDED = 'Reworded: give it a minute, it is warming up.'
STARTING_ROW = {'id': 'container:jellyfin', 'name': 'Jellyfin', 'status': 'fail', 'detail': REWORDED, 'starting': True}


class StartingTests(unittest.TestCase):
    def test_a_starting_container_is_marked_by_a_field(self):
        with (
            mock.patch.object(acceptance, 'media_services', return_value=['jellyfin']),
            mock.patch.object(acceptance, 'container_state', return_value=('fail', 'starting')),
        ):
            row = acceptance.containers({'data_mount': '/srv/nekoserver'})[0]
        self.assertIs(row['starting'], True)
        self.assertEqual(row['detail'], acceptance.STARTING)
        with (
            mock.patch.object(acceptance, 'media_services', return_value=['jellyfin']),
            mock.patch.object(acceptance, 'container_state', return_value=('fail', '')),
        ):
            self.assertNotIn('starting', acceptance.containers({'data_mount': '/srv/nekoserver'})[0])

    def test_nextcloud_is_waited_for_only_while_its_containers_run(self):
        for as_made, waits in ((True, True), (False, False)):
            with (
                mock.patch.object(cloud_checks, 'inspected_containers', return_value=[]),
                mock.patch.object(cloud_checks, 'all_as_set_up', return_value=as_made),
                mock.patch.object(cloud_checks, 'live_status_ok', return_value=False),
            ):
                self.assertIs(acceptance.may_settle(cloud_checks.check({})[-1]), waits)

    def test_the_first_checkup_waits_for_it_whatever_its_words(self):
        reports = iter([{'automatic': [STARTING_ROW]}, {'automatic': [{**STARTING_ROW, 'status': 'pass'}]}])
        slept = []
        with (
            mock.patch.object(acceptance, 'inspect', side_effect=lambda *_: next(reports)),
            mock.patch.object(acceptance, 'save'),
        ):
            passed, problems = first_checkup.inspect({}, sleep=slept.append, clock=lambda: 0)
        self.assertEqual((passed, problems, slept), (1, [], [10]))


if __name__ == '__main__':
    unittest.main()
