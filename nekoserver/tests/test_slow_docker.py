"""A slow PC: Docker takes longer than usual to say how its containers are."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import acceptance
import cloud_checks
import finish_states
import status_checks

ROOT = Path(__file__).resolve().parents[1]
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

    def test_finding_an_app_s_container_is_waited_for(self):
        asked = self.commands_asked(lambda: acceptance.container_state({}, 'sonarr', 'sonarr', False))
        self.assertEqual(asked, ['ps', 'inspect'])

    def test_finding_nextcloud_s_containers_is_waited_for(self):
        asked = self.commands_asked(cloud_checks.inspected_containers)
        self.assertEqual(asked, ['ps', 'inspect'])

    def test_docker_is_never_made_to_add_up_the_containers_sizes(self):
        # "docker ps" with "{{json .}}" works out each container's size, 19 seconds on a busy
        # PC and a false "Docker is not answering" alert, unless told not to.
        listing = re.compile(r'''["']ps["'],\s*["']-a["'],(?:(?!\{\{json).)*?\{\{json \.\}\}''', re.S)
        for name, expected in (
            ('status_checks.py', 1),
            ('runtime/src/collect.rs', 1),
            ('runtime/src/download_vpn.rs', 1),
        ):
            commands = listing.findall((ROOT / name).read_text())
            self.assertEqual(len(commands), expected, name)
            for command in commands:
                self.assertIn('--size=false', command, name)

    def commands_asked(self, check):
        """The Docker commands `check` ran, each answered slowly: it stops at the first
        one it does not wait for."""
        asked = []
        ids = [f'{number:012x}' for number in range(len(cloud_checks.SERVICES))]

        def docker(args, timeout, **_):
            command = 'ps' if 'ps' in args else 'inspect'
            asked.append(command)
            if timeout < SLOW:
                raise subprocess.TimeoutExpired(args, timeout)
            one_app = any('service=' in arg for arg in args)
            found = '\n'.join(ids[:1] if one_app else ids)
            return subprocess.CompletedProcess(args, 0, found if command == 'ps' else '[]', '')

        with mock.patch.object(status_checks.subprocess, 'run', docker):
            check()
        return asked


if __name__ == '__main__':
    unittest.main()
