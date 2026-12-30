"""The lab's upgrade the way the dashboard does it (lab/dashboard_upgrade.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import back_blockers  # noqa: E402
import neko_common  # noqa: E402


def lab_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f'lab/{name}.py')
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


lab = lab_script('dashboard_upgrade')
checks = lab_script('real_setup')


class InstalledReleaseTests(unittest.TestCase):
    def test_it_is_the_release_the_upgrade_service_runs(self):
        """Not the newest one kept: after a failed upgrade that is the newer one."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lab, 'UPGRADE_UNIT', Path(tmp) / 'unit'):
            with self.assertRaises(SystemExit):
                lab.installed_release()
            lab.UPGRADE_UNIT.write_text((ROOT / 'tests/golden/defaults/nekoserver-upgrade@.service').read_text())
            release = f'v{lab.new_version()}'
            self.assertEqual(lab.installed_release(), Path('/srv/nekoserver/installer/releases') / release)


class FailingLateTests(unittest.TestCase):
    def test_only_the_last_step_changes_and_it_fails_after_its_work(self):
        files = {
            lab.LAST_STEP: b'done = []\n\n\ndef run(context):\n    done.append(context)\n',
            'nekoserver/other.py': b'same\n',
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lab, 'HERE', Path(tmp) / 'nekoserver'):
            for name, content in files.items():
                file = Path(tmp) / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(content)
            lab.git('init', '--quiet')
            lab.git('add', '.')
            lab.git(
                '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '--quiet', '--no-gpg-sign', '-m', 't'
            )
            package = lab.packed('1', lab.failing_late())
            self.assertEqual(lab.git('status', '--porcelain'), b'')
            with tarfile.open(fileobj=io.BytesIO(package)) as offered:
                after = {m.name: offered.extractfile(m).read() for m in offered if m.isfile()}
            self.assertEqual(after['NekoServer-All-1/nekoserver/other.py'], b'same\n')
            file = Path(tmp) / 'step.py'
            file.write_bytes(after['NekoServer-All-1/' + lab.LAST_STEP])
            step_spec = importlib.util.spec_from_file_location('failing_step', file)
            module = importlib.util.module_from_spec(step_spec)
            step_spec.loader.exec_module(module)
        with self.assertRaisesRegex(RuntimeError, 'made to fail'):
            module.run('context')
        self.assertEqual(module.done, ['context'])


class NextReleaseTests(unittest.TestCase):
    def test_every_number_of_the_release_is_the_next_ones(self):
        """The files that say it (tests/test_release_number.py), and no old number left."""
        now = neko_common.VERSION
        kept = {}
        files = lambda path: (ROOT.parent / path).read_bytes()
        with mock.patch.object(lab, 'committed', files), mock.patch.object(lab, 'changed', kept.update):
            lab.next_release(now, 'nekoservers')
        self.assertEqual(sorted(kept), sorted((*lab.NUMBERED, lab.LAST_STEP)))
        for path, before in lab.NUMBERED.items():
            self.assertIn((before + lab.NEXT).encode(), kept[path], path)
            self.assertNotIn((before + now).encode(), kept[path], path)

    def test_the_step_does_its_work_then_takes_sonarrs_port_and_fails(self):
        for blocker, name in lab.BLOCKERS.items():
            adds = lab.BLOCKS_PORT % {'sonarr': lab.SONARR, 'port': lab.SONARR_PORT, 'name': name}
            ran = []
            with tempfile.TemporaryDirectory() as tmp:
                file = Path(tmp) / 'blocking_step.py'
                file.write_text('done = []\n\n\ndef run(context):\n    done.append(context)\n' + adds)
                step_spec = importlib.util.spec_from_file_location('blocking_step', file)
                step = importlib.util.module_from_spec(step_spec)
                step_spec.loader.exec_module(step)
            step.docker = lambda *words, ran=ran: ran.append(words) or 'sha256:1'
            with self.assertRaisesRegex(RuntimeError, 'made to fail'):
                step.run('context')
            self.assertEqual(step.done, ['context'])
            self.assertEqual([words[0] for words in ran], ['inspect', 'stop', 'run'])
            self.assertIn(f'com.docker.compose.project={name}', ran[2])
            # Only NekoServer's own is one the second try may stop.
            self.assertEqual(name.startswith(back_blockers.PROJECTS), blocker == 'nekoservers')
        self.assertIn('8989:8989', (ROOT / 'compose/sonarr.yaml').read_text())


class UpgradeAlertTests(unittest.TestCase):
    ENDED = 1000.0

    def alert(self, *readings):
        with (
            mock.patch.object(checks, 'dashboard_reading', side_effect=readings),
            mock.patch.object(checks.time, 'sleep'),
        ):
            return checks.upgrade_alert(self.ENDED)

    def reading(self, at, detail, level='critical'):
        return {'generated_at': at, 'alerts': [{'id': 'backup:upgrade', 'level': level, 'detail': detail}]}

    def test_a_reading_from_before_the_end_is_not_the_answer(self):
        """The first real run read the alert of a reading taken while the upgrade was at work."""
        before = self.reading(self.ENDED - 5, 'Stopped half way')
        after = self.reading(self.ENDED + 40, 'NekoServer has stopped trying.')
        self.assertEqual(self.alert(before, {}, after)['detail'], 'NekoServer has stopped trying.')

    def test_without_an_alert_in_time_there_is_none(self):
        with mock.patch.object(checks, 'ALERT_WAIT', 0):
            self.assertEqual(self.alert(), {})


if __name__ == '__main__':
    unittest.main()
