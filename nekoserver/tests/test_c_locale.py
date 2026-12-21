"""Programs whose messages NekoServer reads run with their messages in English (LC_ALL=C,
LANGUAGE dropped), whatever language the PC is set to: a reworded or translated systemctl,
mount.nfs or btrfs message would otherwise not be recognised."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import nfs_exports  # noqa: E402
import recovery_wizard  # noqa: E402
import storage_jobs  # noqa: E402
from modules import samba, storage  # noqa: E402

GERMAN = {'LANG': 'de_DE.UTF-8', 'LC_ALL': 'de_DE.UTF-8', 'LANGUAGE': 'de:en'}


class CLocaleTests(unittest.TestCase):
    def env_of(self, call):
        """The environment `call` ran its program with, on a PC set to German."""
        done = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        with mock.patch.dict(os.environ, GERMAN), mock.patch('subprocess.run', return_value=done) as ran:
            call()
        return ran.call_args.kwargs.get('env') or {}

    def assert_english(self, env):
        self.assertEqual(env.get('LC_ALL'), 'C')
        self.assertNotIn('LANGUAGE', env)
        self.assertEqual(env.get('LANG'), 'de_DE.UTF-8')  # the rest of the environment is kept

    def test_samba_reads_systemctl_in_english(self):
        self.assert_english(self.env_of(lambda: samba.call(['systemctl', 'enable', '--now', 'smb'])))

    def test_the_nfs_check_reads_mount_in_english(self):
        ran = mock.Mock(return_value=subprocess.CompletedProcess([], 0, stdout='', stderr=''))
        with mock.patch.dict(os.environ, GERMAN):
            nfs_exports.run_tool(['mount', '-t', 'nfs', 'nas:/x', '/mnt'], 90, ran)
        self.assert_english(ran.call_args.kwargs.get('env') or {})

    def test_the_storage_step_reads_btrfs_in_english(self):
        self.assert_english(self.env_of(lambda: storage.call(['btrfs', 'filesystem', 'show', 'uuid'])))

    def test_the_mirror_job_reads_btrfs_and_mdadm_in_english(self):
        for argv in (['btrfs', 'filesystem', 'show', '--raw'], ['mdadm', '/dev/md0', '--add', '/dev/sdb']):
            self.assert_english(self.env_of(lambda argv=argv: storage_jobs.ran(argv)))

    def test_the_mirror_job_reads_findmnt_in_the_pcs_language(self):
        """findmnt prints a mount folder, which may hold a person's own name: in the C locale it
        would come back with its letters escaped."""
        self.assertEqual(self.env_of(lambda: storage_jobs.ran(['findmnt', '-n', '-o', 'TARGET'])), {})

    def test_the_recovery_menu_reads_tar_in_english(self):
        with mock.patch.dict(os.environ, GERMAN):
            self.assert_english(recovery_wizard.in_english())


if __name__ == '__main__':
    unittest.main()
