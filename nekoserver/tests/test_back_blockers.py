"""back_blockers.py: what kept an older release from being put back, cleared before the
second try. Each blocker has a test, and none of them deletes anything."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import back_blockers  # noqa: E402
import neko_common  # noqa: E402

RUNNING = (
    'a1\tnekoserver-nest\trest-server\n'
    'b2\tnekoserver-nest\ttailscale\n'
    'c3\tneko-jellyfin\tjellyfin\n'
    'd4\tsomeone-elses\tdatabase\n'
    'e5\t\t\n'
)


class Docker:
    """A stand-in for subprocess.run: Docker with these containers."""

    def __init__(self, rows=RUNNING, code=0, stop_code=0):
        self.rows, self.code, self.stop_code, self.ran = rows, code, stop_code, []

    def __call__(self, argv, **_):
        self.ran.append(argv)
        stop = argv[1] == 'stop'
        code = self.stop_code if stop else self.code
        return subprocess.CompletedProcess(argv, code, '' if stop else self.rows, 'no such container' if code else '')

    def changes(self):
        return [argv for argv in self.ran if argv[1] != 'ps']


class NewerContainersTests(unittest.TestCase):
    BEFORE = ['neko-jellyfin/jellyfin', 'nekoserver-nest/rest-server']

    def test_a_container_only_the_newer_release_has_is_stopped_and_frees_its_port(self):
        """rc.3's nest-tailscale held port 8765, which rc.2's own nest container needs."""
        docker = Docker()
        said = back_blockers.stop_newer(self.BEFORE, docker)
        self.assertEqual(docker.changes(), [['docker', 'stop', 'b2']])
        self.assertIn('nekoserver-nest/tailscale', said[0])

    def test_nothing_is_stopped_without_the_records_list_or_an_answer_from_docker(self):
        for before, docker in ((None, Docker()), (self.BEFORE, Docker(code=1)), ('damaged', Docker())):
            self.assertEqual(back_blockers.stop_newer(before, docker), [])
            self.assertEqual(docker.changes(), [])

    def test_a_container_that_does_not_stop_is_said_and_the_try_goes_on(self):
        said = back_blockers.stop_newer(self.BEFORE, Docker(stop_code=1))
        self.assertIn('could not be stopped (no such container): nekoserver-nest/tailscale', said[0])

        def hangs(argv, **_):
            if argv[1] == 'stop':
                raise subprocess.TimeoutExpired(argv, 300)
            return Docker()(argv)

        self.assertIn('could not be stopped', back_blockers.stop_newer(self.BEFORE, hangs)[0])

    def test_the_record_lists_every_container_of_nekoservers_the_stopped_ones_too(self):
        docker = Docker()
        self.assertEqual(
            back_blockers.names_now(docker),
            ['neko-jellyfin/jellyfin', 'nekoserver-nest/rest-server', 'nekoserver-nest/tailscale'],
        )
        self.assertIn('-a', docker.ran[0])
        self.assertIsNone(back_blockers.names_now(Docker(code=1)))


class PackagesTests(unittest.TestCase):
    def test_another_installation_is_waited_for_and_one_cut_off_is_finished(self):
        family = mock.Mock()
        self.assertEqual(back_blockers.free_packages(family), [])
        self.assertEqual([call[0] for call in family.method_calls], ['wait_until_idle', 'reconcile'])

    def test_a_package_manager_that_stays_locked_is_said_and_the_try_goes_on(self):
        family = mock.Mock()
        family.wait_until_idle.side_effect = RuntimeError('pacman is still locked')
        self.assertIn('pacman is still locked', back_blockers.free_packages(family)[0])


class QuietTests(unittest.TestCase):
    def test_a_busy_computer_gets_time_to_catch_up(self):
        busy, slept = iter([True, True, False]), []
        self.assertEqual(back_blockers.wait_until_quiet(lambda: next(busy), slept.append), [])
        self.assertEqual(slept, [back_blockers.QUIET_EVERY] * 2)

    def test_the_wait_ends(self):
        slept = []
        said = back_blockers.wait_until_quiet(lambda: True, slept.append)
        self.assertEqual(sum(slept), back_blockers.QUIET_LONGEST)
        self.assertIn('still busy after 15 minutes', said[0])

    def test_busy_is_a_setup_at_work_or_more_work_than_cores(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(back_blockers.os, 'cpu_count', lambda: 2):
            lock = Path(folder) / 'setup.lock'
            with mock.patch.object(back_blockers.os, 'getloadavg', lambda: (1.5, 9, 9)):
                self.assertFalse(back_blockers.busy(lock))
                with neko_common.hold_operation(lock):
                    self.assertTrue(back_blockers.busy(lock))
            with mock.patch.object(back_blockers.os, 'getloadavg', lambda: (2.5, 0, 0)):
                self.assertTrue(back_blockers.busy(lock))


class ClearTests(unittest.TestCase):
    def test_every_blocker_is_cleared_the_newer_containers_first(self):
        order = []
        steps = {
            'stop_newer': lambda before: order.append(before) or ['stopped'],
            'free_packages': lambda: order.append('packages') or [],
            'wait_until_quiet': lambda: order.append('quiet') or ['busy'],
        }
        with mock.patch.multiple(back_blockers, **steps):
            self.assertEqual(back_blockers.clear(['x']), ['stopped', 'busy'])
        self.assertEqual(order, [['x'], 'packages', 'quiet'])


if __name__ == '__main__':
    unittest.main()
