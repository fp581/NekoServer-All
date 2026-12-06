"""The family library during setup (modules/family_library.py, docs/family-sharing-design.md idea 6):
which apps its Tailscale machine passes through, when it is set up at all, and the
Compose file it starts, without root, Docker or a real Tailscale."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules import family_library  # noqa: E402

ON = {'family_nest': {'enabled': True}}


def config(*apps, **more):
    return {**ON, 'media': {'services': list(apps)}, **more}


class PassesTests(unittest.TestCase):
    def test_each_app_is_passed_through_on_its_own_port_by_its_name(self):
        found = family_library.passes(config('jellyfin', 'navidrome', 'seerr', 'sonarr', 'qbittorrent'))
        self.assertEqual(
            found,
            [
                {'app': 'jellyfin', 'port': 8096, 'target': 'jellyfin:8096'},
                {'app': 'navidrome', 'port': 4533, 'target': 'navidrome:4533'},
                {'app': 'seerr', 'port': 5055, 'target': 'seerr:5055'},
            ],
        )

    def test_seerr_only_beside_jellyfin(self):
        found = family_library.passes(config('navidrome', 'seerr'))
        self.assertEqual([p['app'] for p in found], ['navidrome'])

    def test_only_with_family_backups_kept_here_and_a_player(self):
        self.assertEqual(len(family_library.wanted(config('jellyfin'))), 1)
        self.assertEqual(family_library.wanted({'media': {'services': ['jellyfin']}}), [])
        self.assertEqual(family_library.wanted(config('jellyfin', family_nest={'enabled': True, 'host': False})), [])
        # Seerr and the download apps alone are nothing to stream.
        self.assertEqual(family_library.wanted(config('seerr', 'sonarr')), [])


class ComposeTests(unittest.TestCase):
    TEMPLATE = (ROOT / 'compose' / 'family-library.yaml').read_text()

    def test_the_machine_publishes_no_port_and_is_the_one_the_runtime_asks(self):
        self.assertNotIn('ports:', self.TEMPLATE)
        machine = (ROOT / 'runtime' / 'src' / 'nest' / 'machine.rs').read_text()
        container = re.search(r'container_name: (\S+)', self.TEMPLATE).group(1)
        self.assertIn(f'container: "{container}"', machine)
        # On the apps' own network, where each app answers by its name.
        self.assertIn('name: nekoserver-media', self.TEMPLATE)

    def test_setup_starts_it_with_its_state_on_the_ssd_and_writes_the_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project, machine = root / 'compose', root / 'nest' / 'library' / 'tailscale'
            settings = root / 'etc' / 'library.json'
            found = family_library.passes(config('jellyfin'))
            with (
                mock.patch.object(family_library, 'folders', return_value=(project, machine)),
                mock.patch.object(family_library, 'SETTINGS', settings),
                mock.patch.object(family_library, 'compose_up') as up,
            ):
                family_library.start(SimpleNamespace(config={}, log=print), found)
            written = (project / 'compose.yaml').read_text()
            self.assertIn(f'"{machine}:/var/lib/tailscale"', written)
            self.assertNotIn('${NEKO_', written)
            self.assertEqual(up.call_args.args[0][-2:], ['-p', 'nekoserver-library'])
            self.assertEqual(json.loads(settings.read_text()), {'passes': found})

    def test_switched_off_it_stops_and_its_list_goes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / 'compose'
            project.mkdir()
            (project / 'compose.yaml').write_text('services: {}\n')
            settings = root / 'library.json'
            settings.write_text('{}')
            with (
                mock.patch.object(family_library, 'folders', return_value=(project, root / 'state')),
                mock.patch.object(family_library, 'SETTINGS', settings),
                mock.patch.object(family_library.subprocess, 'run') as run,
            ):
                family_library.stop(SimpleNamespace(config={}))
            self.assertEqual(run.call_args.args[0][-1], 'down')
            self.assertFalse(settings.exists())

    def test_it_waits_for_tailscale_while_family_backups_are_not_on(self):
        with tempfile.TemporaryDirectory() as folder:
            nest = Path(folder) / 'nest.json'
            nest.write_text(json.dumps({'host': {'enabled': False}}))
            said = []
            with (
                mock.patch.object(family_library.os, 'geteuid', return_value=0),
                mock.patch.object(family_library.family_nest, 'SETTINGS', nest),
                mock.patch.object(family_library, 'start') as start,
                mock.patch.object(family_library, 'stop') as stop,
            ):
                family_library.run(SimpleNamespace(config=config('jellyfin'), apply=True, log=said.append))
            start.assert_not_called()
            stop.assert_called_once()
            self.assertIn('waits for Tailscale', said[0])


if __name__ == '__main__':
    unittest.main()
