"""A nightly backup cut off by a power cut is finished by setup itself, at its recovery step,
and never by waiting for the service that does it at a start: that service waits for the
lock an upgrade holds, so an upgrade's setup would wait for itself until it gives up."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import fcntl
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules import recovery  # noqa: E402


class CutOffBackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        for name in ('installer', 'reports/jobs'):
            (self.data / name).mkdir(parents=True)
        self.apps, self.host = self.data / 'applications.json', self.data / 'host.json'
        self.record, self.report = self.data / 'app-resume.json', self.data / 'reports/jobs/host.json'
        patch = mock.patch.object(
            recovery,
            'CUT_OFF_BACKUPS',
            (
                ('applications', 'app-resume', self.apps, (self.record,)),
                ('host', 'host-resume', self.host, (self.data / 'host-resume.json',)),
            ),
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.said = []
        self.ctx = SimpleNamespace(config={'data_mount': str(self.data)}, log=self.said.append)

    def finish(self, answer=(0, '')):
        ask = mock.Mock(side_effect=[answer, answer])
        recovery.finish_cut_off_backups(self.ctx, ask)
        return [call.args[2] for call in ask.call_args_list]

    def cut_off(self):
        """The app backup left its record of stopped apps, the other a report that says it runs."""
        self.record.touch()
        self.report.write_text('{"status": "running"}')

    def set_up(self):
        self.apps.touch()
        self.host.touch()

    def test_each_backup_set_up_here_is_finished_by_the_runtime(self):
        self.cut_off()
        self.assertEqual(self.finish(), [])
        self.set_up()
        self.assertEqual(
            self.finish(),
            [['app-resume', '--config', str(self.apps)], ['host-resume', '--config', str(self.host)]],
        )
        self.assertEqual(self.said, [])

    def test_nothing_is_asked_or_said_when_no_backup_was_cut_off(self):
        """Seen after the media drive was replaced: the runtime refused the new drive, and
        setup said that two backups, which had both ended well, had stopped half way."""
        self.set_up()
        self.report.write_text('{"status": "pass"}')
        self.assertEqual(self.finish((1, 'NekoServer runtime failed: Drive check failed.')), [])
        self.assertEqual(self.said, [])

    def test_one_that_cannot_be_finished_is_said_and_setup_goes_on(self):
        self.cut_off()
        self.set_up()
        for answer in ((1, 'NekoServer runtime failed: Samba is starting.'), subprocess.TimeoutExpired('x', 1)):
            with self.subTest(answer=answer):
                self.said.clear()
                self.assertEqual(len(self.finish(answer)), 2)
                self.assertEqual(len(self.said), 2)
                self.assertTrue(all('tries again when this server next starts' in line for line in self.said))

    def test_a_backup_at_work_is_not_a_cut_off_one(self):
        self.cut_off()
        self.set_up()
        with open(self.data / 'installer/recovery.lock', 'w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.finish(), [])

    def test_no_step_waits_for_a_service_that_finishes_a_cut_off_job(self):
        starts = re.compile(r"""'--now'.*resume""", re.IGNORECASE)
        lines = [line for step in (ROOT / 'modules').glob('*.py') for line in step.read_text().splitlines()]
        waited = [line.strip() for line in lines if starts.search(line) and "'--no-block'" not in line]
        self.assertEqual(waited, [])


if __name__ == '__main__':
    unittest.main()
