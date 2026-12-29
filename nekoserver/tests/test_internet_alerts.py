"""The dashboard's alerts about name lookup and the internet: each opens a guide of its own,
and setup's server check says when the check behind them is off or can't start."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import explanations
import native_runtime
from modules import server_os
from test_dashboard_page import page

ROOT = Path(__file__).resolve().parents[1]
SECTION = 'RECOVERY.md#no-name-lookup-after-a-power-cut'


@unittest.skipUnless(shutil.which('node'), 'needs node')
class GuideTests(unittest.TestCase):
    def test_each_alert_opens_its_own_guide_with_the_recovery_section(self):
        for alert, guide, words in (
            ('name-lookup', 'name_lookup', 'Restart your server. As it starts, it repairs this by itself.'),
            ('internet', 'internet', 'If other devices are online'),
        ):
            with self.subTest(alert=alert):
                opened, said = page(('guideFor', alert), ('guideShown', guide))
                self.assertEqual(opened, guide)
                self.assertIn(words, said['words'])
                self.assertEqual(said['links'], [explanations.GUIDES + SECTION])
        self.assertIn('\n## No name lookup after a power cut\n', (ROOT / 'RECOVERY.md').read_text())


class LookupCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.program = Path(temporary.name) / 'nekoserver-runtime'
        self.program.write_bytes(b'program')
        self.timer = 'ActiveState=active\nUnitFileState=enabled\n'
        self.result = 'Result=success\n'

    def state(self):
        unit = server_os.LOOKUP_CHECK
        loaded = (
            f'ExecStart={{ path={self.program} ; argv[]={self.program} name-lookup-check ; }}\n'
            f'FragmentPath={native_runtime.SYSTEMD_UNITS / unit}\n'
        )
        answers = {
            (unit, '--property=ExecStart,FragmentPath'): loaded,
            (server_os.LOOKUP_CHECK_TIMER, '--property=ActiveState,UnitFileState'): self.timer,
            (unit, '--property=Result'): self.result,
        }
        health = mock.Mock(run=lambda args: (0, answers[tuple(args[2:])]))
        job = (unit, self.program, 'name-lookup-check', False)
        return native_runtime.task_state(job, hashlib.sha256(b'program').hexdigest(), {}, health)

    def test_setups_check_covers_it_whatever_the_drives_do(self):
        for policy in ('keep_spinning', 'idle', 'leave'):
            jobs = native_runtime.installed_jobs({'server_os': {'hdd_policy': policy}}, {'server_os'})
            self.assertIn((server_os.LOOKUP_CHECK, 'name-lookup-check'), [(job[0], job[2]) for job in jobs])
        self.assertEqual(native_runtime.installed_jobs({}, set()), [])

    def test_a_check_that_runs_passes(self):
        self.assertEqual(self.state(), ('pass', native_runtime.TASK_CURRENT))

    def test_a_schedule_that_is_off_needs_setup(self):
        for timer in ('ActiveState=inactive\nUnitFileState=enabled\n', 'ActiveState=active\nUnitFileState=disabled\n'):
            self.timer = timer
            self.assertEqual(self.state(), ('needs_setup', native_runtime.TASK_OUT_OF_DATE))

    def test_a_check_that_cannot_start_is_said(self):
        self.result = 'Result=exit-code\n'
        self.assertEqual(self.state(), ('warning', native_runtime.LOOKUP_CHECK_STOPPED))


if __name__ == '__main__':
    unittest.main()
