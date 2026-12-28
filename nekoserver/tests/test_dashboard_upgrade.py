"""The lab's upgrade the way the dashboard does it (lab/dashboard_upgrade.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dashboard_upgrade', ROOT / 'lab/dashboard_upgrade.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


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


if __name__ == '__main__':
    unittest.main()
