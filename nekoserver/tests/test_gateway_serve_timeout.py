"""A Tailscale address that does not finish setting up in time is said for what is known:
the command did not finish. HTTPS Certificates being off in the Tailscale account is the most
likely reason, so it is named as the thing to check first, with where to switch it on, but
never as the confirmed cause."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gateway_tools  # noqa: E402


def timed_out(args, **_):
    raise subprocess.TimeoutExpired(args, 45)


class ServeTimeoutTests(unittest.TestCase):
    def said(self, args):
        with mock.patch.object(gateway_tools.subprocess, 'run', timed_out):
            with self.assertRaises(RuntimeError) as caught:
                gateway_tools.command(args, 45)
        return str(caught.exception)

    def test_a_serve_that_does_not_finish_names_what_to_check_not_a_cause(self):
        said = self.said(['tailscale', 'serve', '--bg', '--https=8443', 'http://127.0.0.1:8096'])
        self.assertIn('did not finish setting up an app address within 45 seconds', said)
        self.assertIn('First check that HTTPS certificates are on', said)
        self.assertIn(gateway_tools.DNS_PAGE, said)
        self.assertIn('sudo bash install.sh', said)
        self.assertNotIn('are off', said)  # not confirmed, so never said as the cause

    def test_other_commands_keep_their_own_words(self):
        said = self.said(['docker', '--host', 'unix:///var/run/docker.sock', 'ps'])
        self.assertEqual(
            said,
            'A command setup needs did not work: docker. Run setup again. If this comes back, a helper needs what docker '
            'said: nothing within 45 seconds',
        )


if __name__ == '__main__':
    unittest.main()
