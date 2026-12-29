"""lab/immich_upgrade.py starts by itself, as the job runs it: with only its own folder known
to Python. (What it checks in the real Immich is run by .github/workflows/real-apps.yml.)"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT.parent / '.github/workflows/real-apps.yml'


class LabScriptTests(unittest.TestCase):
    def setUp(self):
        env = {name: value for name, value in os.environ.items() if name != 'PYTHONPATH'}
        lab = [sys.executable, 'lab/immich_upgrade.py']
        self.ran = subprocess.run(lab, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, check=False)

    def test_it_finds_nekoservers_modules_whatever_step_runs_first(self):
        self.assertEqual((self.ran.returncode, self.ran.stderr), (2, ''))  # no step named: it says how to use it
        self.assertIn('sudo python3 lab/immich_upgrade.py undone', self.ran.stdout)

    def test_every_step_the_workflow_runs_is_one_it_has(self):
        steps = re.findall(r'run: .*lab/immich_upgrade\.py ([a-z-]+)', WORKFLOW.read_text())
        self.assertEqual(len(steps), 7)
        for step in steps:
            self.assertRegex(self.ran.stdout, rf'lab/immich_upgrade\.py {step} ')


if __name__ == '__main__':
    unittest.main()
