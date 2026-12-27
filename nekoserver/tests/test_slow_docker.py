"""A slow PC: Docker takes longer than usual to say how its containers are."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import http.server
import json
import re
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import acceptance
import account_setup
import cloud_checks
import finish_states
import status_checks
from modules import docker as docker_step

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

    def test_a_slow_answer_to_the_account_step_is_no_wrong_login(self):
        def docker(args, timeout, **_):
            raise subprocess.TimeoutExpired(args, timeout)

        with (
            mock.patch.object(account_setup.subprocess, 'run', docker),
            self.assertRaises(account_setup.NotRunning) as said,
        ):
            account_setup.docker(['ps', '-q'])
        self.assertFalse(account_setup.answered(said.exception))
        self.assertIn('Docker did not finish in time', str(said.exception))

    def test_docker_gets_minutes_to_start_with_every_app_in_it(self):
        asked = {}

        def call(args, timeout=120):
            asked[tuple(args)] = timeout
            return '/srv/x/docker-engine'

        with (
            mock.patch.object(docker_step, 'call', call),
            mock.patch.object(docker_step, 'verify_classic_store'),
            mock.patch.object(docker_step.subprocess, 'run'),
        ):
            docker_step.start_on_ssd('/srv/x/docker-engine')
        self.assertGreaterEqual(asked[('systemctl', 'enable', '--now', 'docker')], 300)

    def test_a_slow_page_is_an_answer_on_the_finishing_screen(self):
        """All the apps' pages are asked at once: slow ones cost the slowest one's time."""

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(0.4)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        apps = [{'id': f'app{n}', 'local_url': f'http://127.0.0.1:{server.server_port}/'} for n in range(8)]
        started = time.monotonic()
        self.assertEqual(finish_states.answering(apps), {app['id']: True for app in apps})
        self.assertLess(time.monotonic() - started, 8 * 0.4)
        self.assertGreaterEqual(finish_states.REACH_SECONDS, 15)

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
