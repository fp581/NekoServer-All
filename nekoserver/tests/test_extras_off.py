"""Phone alerts or the outage monitor switched off (in the setup window, or "wanted":
false) are switched off for real: the installed timer is stopped and disabled before
the saved destination is read, and no timer is enabled again."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import _schedules, heartbeat, notifications  # noqa: E402


class SwitchedOffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.units = Path(tmp.name)
        for name in ('nekoserver-notifications', 'nekoserver-heartbeat'):
            for suffix in ('timer', 'service'):
                (self.units / f'{name}.{suffix}').write_text('[Unit]\nDescription=NekoServer something\n')
        self.calls = []
        for patch in (
            mock.patch.object(_schedules, 'SYSTEMD_UNITS', self.units),
            mock.patch.object(_schedules, 'subprocess', mock.Mock(run=lambda argv, **_: self.calls.append(argv))),
        ):
            patch.start()
        self.addCleanup(mock.patch.stopall)

    def ran(self, module, section):
        logged = []
        ctx = mock.Mock(apply=True, config={section: {'wanted': False}}, log=logged.append)
        with (
            mock.patch.object(module.os, 'geteuid', return_value=0),
            mock.patch.object(module, 'safe_path', side_effect=AssertionError('the saved destination was read')),
            mock.patch.object(
                module, 'subprocess', mock.Mock(run=mock.Mock(side_effect=AssertionError('a timer was enabled again')))
            ),
        ):
            self.assertIsNone(module.run(ctx))
        return '\n'.join(logged)

    def test_phone_alerts_off_stop_their_timer(self):
        self.ran(notifications, 'notifications')
        self.assertIn(['systemctl', 'disable', '--now', 'nekoserver-notifications.timer'], self.calls)
        self.assertIn(['systemctl', 'stop', 'nekoserver-notifications.service'], self.calls)

    def test_the_outage_monitor_off_stops_its_timer_and_says_to_pause_the_monitor(self):
        said = self.ran(heartbeat, 'heartbeat')
        self.assertIn(['systemctl', 'disable', '--now', 'nekoserver-heartbeat.timer'], self.calls)
        self.assertIn('pause or delete its check at the outside service', said)

    def test_an_outage_monitor_never_set_up_is_not_said_to_need_pausing(self):
        """Outage alerts skipped at setup: no run says "pause (or delete) the check at your
        outside monitor" for a monitor that was never made."""
        for path in self.units.iterdir():
            path.unlink()
        said = self.ran(heartbeat, 'heartbeat')
        self.assertEqual(said, 'Outage warnings: not set up, as you chose.')
        self.assertEqual(self.calls, [])

    def test_never_set_up_and_off_does_nothing(self):
        for path in self.units.iterdir():
            path.unlink()
        self.assertTrue(
            _schedules.switched_off({'heartbeat': {'wanted': False}}, 'heartbeat', 'nekoserver-heartbeat', print)
        )
        self.assertEqual(self.calls, [])
        self.assertFalse(_schedules.switched_off({'heartbeat': {}}, 'heartbeat', 'nekoserver-heartbeat', print))


if __name__ == '__main__':
    unittest.main()
