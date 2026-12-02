"""Each app gets only the rights it needs: the containers drop every Linux capability
(the linuxserver images get back the few their start-up uses, which Docker gives every
container anyway), and the Compose check of the monthly update lets a file take rights
away but never add one beyond those."""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SHARED = json.loads((ROOT / 'runtime/src/shared.json').read_text(encoding='utf-8'))
# The linuxserver images' start-up (as root) makes the app's user and its files, then runs
# the app as that user, and stops it again on the way down.
LINUXSERVER = ['CHOWN', 'SETUID', 'SETGID', 'DAC_OVERRIDE', 'FOWNER', 'KILL']


def service(file, name):
    """The lines of one service of a Compose template, as text (no YAML reader needed)."""
    text = (ROOT / 'compose' / file).read_text(encoding='utf-8')
    start = text.index(f'\n  {name}:\n') + 1
    end = re.search(r'\n(  \S|\S)', text[start + 1 :])
    return text[start : start + 1 + end.start() + 1] if end else text[start:]


def listed(block, key):
    """The items of a list setting (`key:` then `- item` lines) in a service's text."""
    found = re.search(rf'\n    {key}:\n((?:      - .*\n)+)', block)
    return [line.strip()[2:] for line in found.group(1).splitlines()] if found else None


class ByparrNetworkTests(unittest.TestCase):
    def test_only_prowlarr_reaches_byparr_and_byparr_goes_out_on_its_own(self):
        prowlarr = service('prowlarr.yaml', 'prowlarr')
        byparr = service('prowlarr.yaml', 'byparr')
        self.assertEqual(listed(prowlarr, 'networks'), ['neko-media', 'byparr'])
        self.assertEqual(listed(byparr, 'networks'), ['byparr', 'byparr-internet'])
        text = (ROOT / 'compose' / 'prowlarr.yaml').read_text(encoding='utf-8')
        networks = text[text.index('\nnetworks:\n') :]
        self.assertIn('  byparr:\n    internal: true\n', networks)
        self.assertIn('  byparr-internet: {}\n', networks)
        # Prowlarr's proxy address names Byparr's container, which the shared network
        # between the two answers for.
        connect = (ROOT / 'media-connect.py').read_text(encoding='utf-8')
        self.assertIn("BYPARR_URL = 'http' + '://byparr:8191/'", connect)


class ContainerRightsTests(unittest.TestCase):
    def test_apps_that_run_as_a_user_of_their_own_keep_no_capability(self):
        for file, name in (
            ('navidrome.yaml', 'navidrome'),
            ('seerr.yaml', 'seerr'),
            ('assistant.yaml', 'ollama'),
            ('family-nest.yaml', 'tailscale'),
            ('family-nest.yaml', 'rest-server'),
            ('family-library.yaml', 'tailscale'),
        ):
            block = service(file, name)
            self.assertEqual(listed(block, 'cap_drop'), ['ALL'], f'{file} {name}')
            self.assertIsNone(listed(block, 'cap_add'), f'{file} {name}')
            self.assertEqual(listed(block, 'security_opt'), ['no-new-privileges:true'], f'{file} {name}')

    def test_the_linuxserver_images_get_back_only_what_their_start_up_uses(self):
        for name in ('jellyfin', 'sonarr', 'radarr', 'lidarr', 'prowlarr', 'qbittorrent'):
            block = service(f'{name}.yaml', name)
            self.assertIn('image: lscr.io/linuxserver/', block)
            self.assertEqual(listed(block, 'cap_drop'), ['ALL'], name)
            self.assertEqual(listed(block, 'cap_add'), LINUXSERVER, name)

    def test_the_update_check_allows_only_capabilities_docker_gives_anyway(self):
        compose = SHARED['compose']
        self.assertEqual(compose['cap_add'], LINUXSERVER)
        for key in ('cap_drop', 'cap_add', 'read_only'):
            self.assertIn(key, compose['service_keys'])
        for wider in ('NET_ADMIN', 'SYS_ADMIN', 'NET_RAW', 'SYS_PTRACE', 'ALL'):
            self.assertNotIn(wider, compose['cap_add'])
        self.assertNotIn('privileged', compose['service_keys'])


if __name__ == '__main__':
    unittest.main()
