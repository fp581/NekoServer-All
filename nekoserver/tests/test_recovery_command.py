"""recovery_tools.command runs only plain-text arguments, never a value with a hidden NUL."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import recovery_tools  # noqa: E402


class CommandArgumentTests(unittest.TestCase):
    def test_an_argument_that_is_not_plain_text_is_refused_before_anything_runs(self):
        for argv in (['docker', 'compose', 'ps\0-x'], ['docker', b'compose'], ['docker', None]):
            with self.subTest(argv=argv), mock.patch.object(recovery_tools.subprocess, 'run') as run:
                with self.assertRaises(RuntimeError):
                    recovery_tools.command(argv)
                run.assert_not_called()

    def test_plain_arguments_run_as_a_list_without_a_shell(self):
        with mock.patch.object(
            recovery_tools.subprocess, 'run', return_value=mock.Mock(returncode=0, stdout=b'')
        ) as run:
            recovery_tools.command(['docker', 'compose', 'ps'])
        self.assertEqual(run.call_args.args[0], ['docker', 'compose', 'ps'])
        self.assertNotIn('shell', run.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
