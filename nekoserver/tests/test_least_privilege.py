"""Each app gets only the rights it needs: the containers drop every Linux capability
(the linuxserver images get back the few their start-up uses, which Docker gives every
container anyway), and the Compose check of the monthly update lets a file take rights
away but never add one beyond those."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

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
            # Its browser runs as the image's own user (1000): seen opening a page without any.
            ('prowlarr.yaml', 'byparr'),
        ):
            block = service(file, name)
            self.assertEqual(listed(block, 'cap_drop'), ['ALL'], f'{file} {name}')
            self.assertIsNone(listed(block, 'cap_add'), f'{file} {name}')
            self.assertEqual(listed(block, 'security_opt'), ['no-new-privileges=true'], f'{file} {name}')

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


class NoNewPrivilegesTests(unittest.TestCase):
    def test_every_nextcloud_service_runs_with_no_new_privileges(self):
        from modules import nextcloud

        config = {'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media', 'nextcloud': {}}
        services = nextcloud.model(config, 'nextcloud:31-apache')['services']
        self.assertEqual(sorted(services), ['cron', 'database', 'nextcloud', 'redis'])
        for name, settings in services.items():
            self.assertEqual(settings['security_opt'], ['no-new-privileges=true'], name)

    def test_immichs_own_file_gets_no_new_privileges_from_an_addition_read_everywhere(self):
        import tempfile

        import neko_common
        from modules import photos

        text = photos.hardening()
        for name in ('immich-server', 'immich-machine-learning', 'redis', 'database'):
            self.assertIn(f'  {name}:\n    security_opt:\n      - no-new-privileges=true\n', text)
        self.assertNotIn('cap_add', text)
        with tempfile.TemporaryDirectory() as folder:
            compose = Path(folder) / 'compose.yaml'
            compose.write_text('services: {}\n')
            addition = Path(folder) / photos.HARDENING
            addition.write_text(text)
            addition.chmod(0o600)
            real_stat = Path.stat

            def as_root(path, *args, **kwargs):
                # The real file's facts, owned by root: only files that exist are seen.
                found = real_stat(path, *args, **kwargs)
                return mock.Mock(st_uid=0, st_mode=found.st_mode)

            with mock.patch.object(Path, 'stat', autospec=True, side_effect=as_root):
                self.assertEqual(neko_common.compose_image_override(compose), ['-f', str(addition)])
        # The runtime reads it too, and a new Immich release keeps it.
        runtime = (ROOT / 'runtime/src/maintenance.rs').read_text(encoding='utf-8')
        self.assertIn('const HARDENING: &str = "security.yaml";', runtime)
        self.assertIn('for name in [HARDWARE, HARDENING] {', runtime)


class DatabaseInitTests(unittest.TestCase):
    """PostgreSQL as PID 1 takes the end of a leftover process (a health check that ran too long)
    for a crash of its own and restarts. With Docker's init as PID 1 it never sees that process."""

    def test_nextcloud_s_database_runs_under_an_init_process(self):
        from modules import nextcloud

        config = {'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media', 'nextcloud': {}}
        services = nextcloud.model(config, 'nextcloud:31-apache')['services']
        databases = [name for name, service in services.items() if service['image'].startswith('postgres:')]
        self.assertEqual(databases, ['database'])
        self.assertIs(services['database']['init'], True)

    def test_immich_s_database_runs_under_an_init_process(self):
        from modules import photos

        self.assertTrue(photos.hardening().split('  database:\n')[1].endswith('\n    init: true\n'))

    def test_no_other_template_runs_a_database_of_its_own(self):
        for compose in (ROOT / 'compose').glob('*.yaml'):
            self.assertNotRegex(compose.read_text(encoding='utf-8'), r'image: .*(postgres|mariadb|mysql)', compose.name)


def unit(name):
    """A unit as setup writes it on the fixed server of the golden tests (test_golden_units
    keeps these files equal to what the modules render)."""
    lines = (ROOT / 'tests/golden/defaults' / name).read_text(encoding='utf-8').splitlines()
    return lines


SANDBOX = [
    'ProtectKernelLogs=yes',
    'ProtectClock=yes',
    'RestrictNamespaces=yes',
    'LockPersonality=yes',
    'RestrictRealtime=yes',
    'SystemCallArchitectures=native',
    'SystemCallFilter=@system-service',
]


class ServiceRightsTests(unittest.TestCase):
    def test_the_runtimes_services_are_kept_from_the_kernel_log_clock_and_odd_system_calls(self):
        for name in (
            'nekoserver-control.service',
            'nekoserver-dashboard-collect.service',
            'nekoserver-heartbeat.service',
            'nekoserver-notifications.service',
            'nekoserver-notifications-test.service',
        ):
            lines = unit(name)
            for line in SANDBOX:
                self.assertIn(line, lines, name)
        # The fans are set by writing to /sys.
        self.assertNotIn('ProtectKernelTunables=yes', unit('nekoserver-control.service'))

    def test_the_collector_keeps_only_the_rights_its_readings_need(self):
        lines = unit('nekoserver-dashboard-collect.service')
        caps = [line for line in lines if line.startswith('CapabilityBoundingSet=')]
        self.assertEqual(caps, ['CapabilityBoundingSet=CAP_SYS_RAWIO CAP_SYS_ADMIN CAP_DAC_READ_SEARCH'])

    def test_the_heartbeat_and_the_alerts_run_as_a_user_of_their_own(self):
        for name, private in (
            ('nekoserver-heartbeat.service', '/etc/nekoserver-heartbeat/config.json'),
            ('nekoserver-notifications.service', '/etc/nekoserver-notifications/config.json'),
            ('nekoserver-notifications-test.service', '/etc/nekoserver-notifications/config.json'),
        ):
            lines = unit(name)
            self.assertIn('DynamicUser=yes', lines, name)
            self.assertNotIn('User=root', lines, name)
            self.assertIn('CapabilityBoundingSet=', lines, name)
            self.assertIn('LoadCredential=config:' + private, lines, name)
        # The timer's runs and the test share one user, so they keep one record, in the
        # folders systemd keeps for that user (never through the links to them).
        for name in ('nekoserver-notifications.service', 'nekoserver-notifications-test.service'):
            lines = unit(name)
            self.assertIn('User=nekoserver-alerts', lines)
            start = next(line for line in lines if line.startswith('ExecStart='))
            self.assertIn('--state /var/lib/private/nekoserver-notifications', start)
            self.assertIn('--runtime /run/private/nekoserver-notifications', start)
        self.assertIn(
            '--test', next(line for line in unit('nekoserver-notifications-test.service') if 'ExecStart' in line)
        )

    def test_openrgb_reaches_only_the_devices_the_lights_are_on(self):
        lines = unit('nekoserver-openrgb.service')
        for line in (
            'ProtectSystem=strict',
            'ProtectKernelModules=yes',
            'ProtectControlGroups=yes',
            'CapabilityBoundingSet=CAP_SYS_RAWIO CAP_DAC_OVERRIDE',
            'DevicePolicy=closed',
            'DeviceAllow=char-i2c rw',
            'DeviceAllow=char-hidraw rw',
        ):
            self.assertIn(line, lines)

    def test_a_runtime_copy_a_service_user_runs_can_be_run_by_any_user(self):
        import tempfile

        import native_runtime

        with tempfile.TemporaryDirectory() as top:
            binary = Path(top) / 'home' / 'v1' / 'nekoserver-runtime'
            binary.parent.mkdir(parents=True, mode=0o700)
            binary.parent.parent.chmod(0o700)
            binary.write_bytes(b'')
            binary.chmod(0o750)
            native_runtime.open_to_services(binary)
            for path in (binary.parent.parent, binary.parent, binary):
                self.assertEqual(path.stat().st_mode & 0o777, 0o755, path)


class SambaTests(unittest.TestCase):
    def test_shares_take_smb3_signed_and_encrypted_where_it_can_and_share_no_printer(self):
        from modules import samba

        text = samba.share_config({'shares': {'Movies': 'library/movies'}}, Path('/mnt/media'), 'neko')
        glob = text[: text.index('[Movies]')].splitlines()
        for line in (
            '   server min protocol = SMB3',
            '   server signing = mandatory',
            '   server smb encrypt = desired',
            '   load printers = no',
        ):
            self.assertIn(line, glob)
        self.assertNotIn('SMB2', text)


class FamilyNestLoginsTests(unittest.TestCase):
    def test_the_logins_file_is_root_s_alone_also_one_made_before(self):
        import tempfile

        from modules import family_nest

        with tempfile.TemporaryDirectory() as top:
            auth = Path(top) / 'nest' / 'auth'
            auth.mkdir(parents=True)
            manifest = Path(top) / 'compose' / 'compose.yaml'
            manifest.parent.mkdir()
            ctx = mock.Mock()
            with mock.patch.object(family_nest, 'compose_up'), mock.patch.object(family_nest, 'compose', create=True):
                family_nest.start_service(ctx, '127.0.0.1', manifest, auth)
                logins = auth / '.htpasswd'
                self.assertEqual(logins.stat().st_mode & 0o777, 0o600)
                logins.chmod(0o640)  # as 2.0 made it
                family_nest.start_service(ctx, '127.0.0.1', manifest, auth)
                self.assertEqual(logins.stat().st_mode & 0o777, 0o600)
        runtime = (ROOT / 'runtime/src/nest/host.rs').read_text(encoding='utf-8')
        self.assertNotIn('0o640', runtime)


if __name__ == '__main__':
    unittest.main()
