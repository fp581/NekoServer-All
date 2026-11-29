"""No test changes the machine it runs on.

Seen on a real server in 1.1.0's own test nights: a run of this suite as the desktop's
person reached the real `systemctl` 74 times (daemon-reload, reset-failed, `disable --now`
of a NekoServer timer, a start of the dashboard's collector) through code under test that
a test had not patched. Without root each one asks the desktop for the person's password
(a dialog per call, on their screen); with the password typed, or as root, a test would
have switched a real timer off.

This module is the first one the suite loads (its name sorts first). From then on a
`systemctl` that would change something is not run. Nothing is asked and nothing changed:
a `daemon-reload` is answered as done (it changes no setting, and the code under test goes
on as it does on a server), anything else as refused, as it is for someone without the
right. Looking (is-active, show, cat ...) is left alone.
"""

import os
import shutil
import subprocess
import unittest

LOOKS = {
    'is-active',
    'is-enabled',
    'is-failed',
    'is-system-running',
    'get-default',
    'show',
    'cat',
    'status',
    'list-units',
    'list-timers',
    'list-unit-files',
    'list-dependencies',
    'show-environment',
}
REFUSED = []  # what a test would have changed, for whoever wonders


def changes(argv):
    """Whether this is the real systemctl asked to change something."""
    if not isinstance(argv, (list, tuple)) or not argv:
        return False
    if os.path.basename(str(argv[0])) != 'systemctl':
        return False
    if '--user' in argv:
        return True  # the person's own services: no test's to touch either
    words = [str(word) for word in argv[1:]]
    if '--version' in words or '--help' in words:
        return False
    verbs = [word for word in words if not word.startswith('-')]
    return not verbs or verbs[0] not in LOOKS


SYSTEM = ('/usr/bin', '/bin', '/usr/sbin', '/sbin', '/usr/local/bin', '/usr/local/sbin')


def the_real_one(argv, env=None):
    """Whether the systemctl this would run is the machine's own. A test's stand-in (a
    script in a folder the test put first on PATH, which notes what it was asked) is run
    as it always was."""
    path = (os.environ if env is None else env).get('PATH', os.defpath)
    found = shutil.which(str(argv[0]), path=path)
    # Where it was found, not where a link leads: a stand-in may be a link to /bin/true.
    return found is None or os.path.dirname(os.path.abspath(found)) in SYSTEM


def guarded(real):
    def start(self, args=None, *more, **how):
        if changes(args) and the_real_one(args, how.get('env')):
            REFUSED.append([str(word) for word in args])
            reload_only = 'daemon-reload' in args and '--user' not in args
            args = ['true' if reload_only else 'false']  # answered as done, or as refused
            how.pop('executable', None)
            how['shell'] = False
        return real(self, args, *more, **how)

    start.neko_guard = True
    return start


if not getattr(subprocess.Popen.__init__, 'neko_guard', False):
    subprocess.Popen.__init__ = guarded(subprocess.Popen.__init__)


class NoRealSystemChangeTests(unittest.TestCase):
    def test_a_systemctl_that_changes_something_is_not_run(self):
        before = len(REFUSED)
        done = subprocess.run(['systemctl', 'daemon-reload'], capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stdout), (0, ''))
        for argv in (
            ['systemctl', 'reset-failed'],
            ['systemctl', 'disable', '--now', 'nekoserver-example.timer'],
            ['/usr/bin/systemctl', '--no-block', 'start', 'nekoserver-example.service'],
            ['systemctl', '--user', 'show', 'x'],
        ):
            done = subprocess.run(argv, capture_output=True, text=True, check=False)
            self.assertEqual((done.returncode, done.stdout), (1, ''), argv)
        self.assertEqual(len(REFUSED) - before, 5)

    def test_looking_is_left_alone(self):
        for argv in (
            ['systemctl', 'is-active', 'x.service'],
            ['systemctl', 'show', '-p', 'Id', 'x'],
            ['systemctl', '--version'],
            ['docker', 'ps'],
            'systemctl daemon-reload',  # a string for a shell is not this guard's
        ):
            self.assertFalse(changes(argv), argv)
        self.assertTrue(changes(['systemctl']))

    def test_a_tests_own_stand_in_is_run_as_before(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            stand_in = os.path.join(folder, 'systemctl')
            with open(stand_in, 'w') as script:
                script.write('#!/bin/sh\necho asked "$@"\n')
            os.chmod(stand_in, 0o755)
            env = {**os.environ, 'PATH': folder + os.pathsep + os.environ.get('PATH', '')}
            self.assertFalse(the_real_one(['systemctl', 'daemon-reload'], env))
            done = subprocess.run(['systemctl', 'stop', 'x'], capture_output=True, text=True, env=env, check=False)
            self.assertEqual(done.stdout, 'asked stop x\n')
        self.assertTrue(the_real_one(['systemctl', 'stop', 'x'], {'PATH': '/usr/bin:/bin'}))


if __name__ == '__main__':
    unittest.main()
