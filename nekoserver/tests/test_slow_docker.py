"""A slow PC: Docker takes longer than usual to say how its containers are."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import subprocess
import unittest
from unittest import mock

import finish_states
import status_checks

# What a busy PC can need for `docker ps`, in seconds.
SLOW = 45
SONARR = {
    'State': 'running',
    'Status': 'Up 5 minutes',
    'Labels': 'com.docker.compose.project=neko-sonarr,com.docker.compose.service=sonarr',
}


def slow_docker(args, timeout, **_):
    if timeout < SLOW:
        raise subprocess.TimeoutExpired(args, timeout)
    return subprocess.CompletedProcess(args, 0, json.dumps(SONARR), '')


class SlowDockerTests(unittest.TestCase):
    def test_a_slow_answer_is_waited_for(self):
        with (
            mock.patch.object(status_checks.subprocess, 'run', slow_docker),
            mock.patch.object(status_checks, 'media_services', return_value=['sonarr']),
            mock.patch.object(status_checks, 'immich_wanted', return_value=False),
            mock.patch.object(status_checks, 'nextcloud_enabled', return_value=False),
        ):
            self.assertEqual(finish_states.container_states({}), {'sonarr': ('running', 'not_defined')})


if __name__ == '__main__':
    unittest.main()
