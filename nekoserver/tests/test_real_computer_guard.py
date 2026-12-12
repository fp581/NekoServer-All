"""The guard that keeps the tests off the real computer (real_computer_guard.py): a real systemctl,
systemd-run, docker, mount or package manager, or a write under the system's folders, stops the test
at once with the command or path named; harmless programs and a test's own stand-ins
go through. And every test file puts the guard in place before anything else."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent


class GuardTests(unittest.TestCase):
    def assertStopped(self, named, call, *args, **kwargs):
        with self.assertRaises(real_computer_guard.TouchedTheRealComputer) as stopped:
            call(*args, **kwargs)
        self.assertIn(named, str(stopped.exception))
        self.assertIn('TESTING.md', str(stopped.exception))

    def test_the_programs_that_change_a_system_are_stopped(self):
        self.assertStopped(
            'systemctl disable --now x.timer', subprocess.run, ['systemctl', 'disable', '--now', 'x.timer']
        )
        # Looking is not let through either: the answer would be this computer's.
        self.assertStopped('systemctl is-active docker', subprocess.run, ['systemctl', 'is-active', 'docker'])
        self.assertStopped('docker compose up', subprocess.check_output, ['/usr/bin/docker', 'compose', 'up'])
        self.assertStopped('mount /dev/sdb1', subprocess.Popen, ['sudo', 'mount', '/dev/sdb1', '/mnt/x'])
        self.assertStopped('pacman -S steam', subprocess.call, ['nice', '-n', '10', 'pacman', '-S', 'steam'])
        self.assertStopped('apt-get install', subprocess.run, 'DEBIAN_FRONTEND=x apt-get install y', shell=True)
        self.assertStopped('runuser -u neko', subprocess.run, ['bash', '-c', 'true && runuser -u neko -- id'])
        self.assertStopped('setsebool', os.system, 'setsebool -P x on')
        # A unit started for later (storage_jobs.hand_to_finish) is the real systemd too.
        self.assertStopped('systemd-run --no-block', subprocess.run, ['systemd-run', '--no-block', 'true'])
        # Not found here is no excuse: on another computer it would be.
        self.assertStopped('semanage', subprocess.run, ['semanage', 'fcontext', '-l'])

    def test_harmless_programs_and_stand_ins_go_through(self):
        self.assertEqual(subprocess.run([sys.executable, '-c', 'print(1)'], capture_output=True).stdout, b'1\n')
        self.assertEqual(subprocess.run('echo systemctl', shell=True, capture_output=True).stdout, b'systemctl\n')
        # Checking a compose file only reads it; anything else docker compose does is stopped.
        self.assertTrue(real_computer_guard.only_reads_a_compose_file(['docker', 'compose', '-f', 'a.yaml', 'config']))
        self.assertFalse(real_computer_guard.only_reads_a_compose_file(['docker', 'compose', '-p', 'config', 'up']))
        self.assertFalse(real_computer_guard.only_reads_a_compose_file(['docker', 'config', 'ls']))
        with tempfile.TemporaryDirectory() as folder:
            stand_in = Path(folder, 'systemctl')
            stand_in.write_text('#!/bin/sh\necho "stand-in $*"\n')
            stand_in.chmod(0o755)
            env = {**os.environ, 'PATH': folder + os.pathsep + os.environ['PATH']}
            said = subprocess.run(['systemctl', 'stop', 'x'], env=env, capture_output=True, text=True).stdout
            self.assertEqual(said, 'stand-in stop x\n')
            self.assertEqual(subprocess.run([str(stand_in), 'start'], capture_output=True).returncode, 0)
            # A stand-in may be a link to /bin/true: where it is found counts, not where it leads.
            stand_in.unlink()
            stand_in.symlink_to('/bin/true')
            self.assertEqual(subprocess.run(['systemctl', 'daemon-reload'], env=env).returncode, 0)

    def test_writes_under_the_systems_folders_are_stopped(self):
        self.assertStopped('/etc/samba/nekoserver.conf', open, '/etc/samba/nekoserver.conf', 'w')
        self.assertStopped('/srv/nekoserver/x', Path('/srv/nekoserver/x').write_text, '')
        # The first folder made is stopped: /mnt/nekoserver-media itself where it isn't there yet.
        self.assertStopped('/mnt/nekoserver-media', os.makedirs, '/mnt/nekoserver-media/library')
        self.assertStopped('/var/lib/nekoserver', os.open, '/var/lib/nekoserver', os.O_WRONLY | os.O_CREAT)
        self.assertStopped('/usr/local/bin/x', os.replace, '/tmp/x', '/usr/local/bin/x')
        self.assertStopped('/etc/systemd/system/x.timer', os.unlink, '/etc/systemd/system/x.timer')
        folder = os.open('/etc', os.O_RDONLY | os.O_DIRECTORY)  # reading is fine
        self.addCleanup(os.close, folder)
        self.assertStopped('/etc/.x', os.open, '.x', os.O_WRONLY | os.O_CREAT, dir_fd=folder)

    def test_reading_and_the_tests_own_folders_go_through(self):
        with open('/etc/os-release') as release:
            self.assertTrue(release.read())
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'etc').mkdir()
            Path(folder, 'etc', 'x').write_text('x')
            os.symlink('/etc/os-release', Path(folder, 'link'))  # a link to it, made in the test's folder
            os.replace(Path(folder, 'etc', 'x'), Path(folder, 'y'))


class EveryTestFileTests(unittest.TestCase):
    def test_every_test_file_puts_the_guard_in_place_first(self):
        for path in sorted(TESTS.glob('test_*.py')):
            with self.subTest(path.name):
                body = ast.parse(path.read_text()).body
                first = next(node for node in body if isinstance(node, (ast.Import, ast.ImportFrom)))
                self.assertIsInstance(first, ast.Import)
                self.assertEqual([name.name for name in first.names], ['real_computer_guard'])
                self.assertIs(first, next(node for node in body if not isinstance(node, ast.Expr)))


if __name__ == '__main__':
    unittest.main()
