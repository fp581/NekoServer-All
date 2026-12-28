"""Nextcloud must keep working on every gateway address, in any setup order."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance  # noqa: E402
import gateway_tools  # noqa: E402


class FakeNextcloud:
    """Records occ config:system calls and answers docker inspect."""

    def __init__(self, system=None, gateways=('172.19.0.1',)):
        self.system = system if system is not None else {'trusted_domains': ['localhost', '127.0.0.1']}
        self.gateways = gateways
        self.calls = []
        self.unreadable = set()
        self.killed = set()

    def __call__(self, args, timeout=30, env=None):
        self.calls.append(args)
        if args[-3:-1] == ['ps', '-q']:
            return 'abc123\n'
        if 'inspect' in args:
            networks = {f'net{i}': {'Gateway': g} for i, g in enumerate(self.gateways)}
            return json.dumps([{'NetworkSettings': {'Networks': networks}}])
        occ = args[args.index('occ') + 1 :]
        action, key = occ[0], occ[1]
        if action == 'config:system:get':
            if key not in self.system:
                # occ's answer for a setting that is not set: exit 1, nothing said.
                raise gateway_tools.CommandFailed('Gateway command failed (docker, exit 1): no reason given', 1, '', '')
            if key in self.killed:
                raise gateway_tools.CommandFailed(
                    'Gateway command failed (docker, exit 137): no reason given', 137, '', ''
                )
            if key in self.unreadable:
                raise RuntimeError('Gateway command took over 60 seconds (docker --host unix:///var/run/docker.sock)')
            return json.dumps(self.system[key])
        if action == 'config:system:delete':
            self.system.pop(key, None)
            return ''
        if action == 'config:system:set':
            value = occ[-1].split('=', 1)[1]
            if len(occ) == 4:  # indexed array entry
                array = self.system.setdefault(key, [])
                index = int(occ[2])
                array[index : index + 1] = [value]
            else:
                self.system[key] = value
            return ''
        raise AssertionError(args)


CONFIG = {
    'data_mount': '/srv/nekoserver',
    'gateway': {'services': ['nextcloud', 'jellyfin']},
    'nextcloud': {'enabled': True},
    'media': {'services': ['jellyfin']},
}


class CloudOriginTests(unittest.TestCase):
    def run_gateways(self, fake, *hosts):
        with (
            mock.patch.object(gateway_tools, 'command', fake),
            mock.patch('neko_common.compose_image_override', return_value=[]),
        ):
            for host in hosts:
                gateway_tools.configure_cloud_origin(CONFIG, host, 8447)

    def test_lan_then_tailnet_keeps_both_addresses_working(self):
        fake = FakeNextcloud()
        self.run_gateways(fake, '192.168.1.20', 'neko.tail1234.ts.net')
        self.assertNotIn('overwritehost', fake.system)
        self.assertEqual(
            fake.system['trusted_domains'], ['localhost', '127.0.0.1', '192.168.1.20', 'neko.tail1234.ts.net']
        )
        # No forced https: Nextcloud on this PC itself (http://127.0.0.1:8088) keeps working;
        # both gateways say the client used https.
        self.assertNotIn('overwriteprotocol', fake.system)
        # The first gateway's address stays the canonical one for background jobs.
        self.assertEqual(fake.system['overwrite.cli.url'], 'https://192.168.1.20:8447')

    def test_an_earlier_forced_https_is_taken_out(self):
        fake = FakeNextcloud({'trusted_domains': ['localhost'], 'overwriteprotocol': 'https'})
        self.run_gateways(fake, '192.168.1.20')
        self.assertNotIn('overwriteprotocol', fake.system)

    def test_the_link_address_does_not_flip_between_gateway_ports(self):
        # The home gateway on a spare port, then Tailscale on 8447, then the home one again.
        fake = FakeNextcloud()
        with (
            mock.patch.object(gateway_tools, 'command', fake),
            mock.patch('neko_common.compose_image_override', return_value=[]),
        ):
            gateway_tools.configure_cloud_origin(CONFIG, '192.168.1.20', 8452)
            gateway_tools.configure_cloud_origin(CONFIG, 'neko.tail1234.ts.net', 8447)
            gateway_tools.configure_cloud_origin(CONFIG, '192.168.1.20', 8452)
        self.assertEqual(fake.system['overwrite.cli.url'], 'https://192.168.1.20:8452')
        sets = [c for c in fake.calls if 'overwrite.cli.url' in c and 'config:system:set' in c]
        self.assertEqual(len(sets), 1)

    def test_a_new_home_address_takes_the_old_ones_place_in_the_links(self):
        """A server moved to another home: the old address stops being the address
        Nextcloud's background jobs put in their links."""
        fake = FakeNextcloud()
        self.run_gateways(fake, '192.168.1.35', 'neko.tail1234.ts.net', '192.168.31.11')
        self.assertEqual(fake.system['overwrite.cli.url'], 'https://192.168.31.11:8447')
        # The Tailscale gateway run again leaves it; so does the home one, at the same address.
        self.run_gateways(fake, 'neko.tail1234.ts.net', '192.168.31.11')
        self.assertEqual(fake.system['overwrite.cli.url'], 'https://192.168.31.11:8447')
        # A Tailscale name chosen as the link address is no home address: kept.
        named = FakeNextcloud()
        self.run_gateways(named, 'neko.tail1234.ts.net', '192.168.1.35', '192.168.31.11')
        self.assertEqual(named.system['overwrite.cli.url'], 'https://neko.tail1234.ts.net:8447')
        for host, home in (
            ('192.168.1.2', True),
            ('10.0.0.9', True),
            ('127.0.0.1', False),
            ('8.8.8.8', False),
            ('neko.ts.net', False),
            (None, False),
        ):
            self.assertEqual(gateway_tools.home_address(host), home, host)

    def test_removes_overwritehost_left_by_v0210(self):
        fake = FakeNextcloud({'trusted_domains': ['localhost'], 'overwritehost': '192.168.1.20:8447'})
        self.run_gateways(fake, 'neko.tail1234.ts.net')
        self.assertNotIn('overwritehost', fake.system)

    def test_keeps_an_overwritehost_the_user_set(self):
        fake = FakeNextcloud({'trusted_domains': ['localhost'], 'overwritehost': 'cloud.example.org'})
        self.run_gateways(fake, '192.168.1.20')
        self.assertEqual(fake.system['overwritehost'], 'cloud.example.org')

    def test_trusts_the_docker_gateway_hop(self):
        fake = FakeNextcloud(gateways=('172.19.0.1', '172.20.0.1'))
        self.run_gateways(fake, '192.168.1.20')
        # Docker's whole default range: a network made again with another number still works.
        self.assertEqual(fake.system['trusted_proxies'], ['172.16.0.0/12'])

    def test_a_gateway_outside_dockers_default_range_is_trusted_by_itself(self):
        # Never the whole 192.168.0.0/16: that is the usual home network range too.
        fake = FakeNextcloud(gateways=('192.168.48.1',))
        self.run_gateways(fake, '192.168.1.20')
        self.assertEqual(fake.system['trusted_proxies'], ['172.16.0.0/12', '192.168.48.1'])

    def test_the_persons_own_trusted_proxy_is_kept(self):
        # Docker's range is added, never written over the first entries of the list, so a
        # reverse proxy of the person's own keeps its trust.
        fake = FakeNextcloud({'trusted_domains': ['localhost'], 'trusted_proxies': ['10.0.0.5']})
        self.run_gateways(fake, '192.168.1.20')
        self.assertEqual(fake.system['trusted_proxies'], ['10.0.0.5', '172.16.0.0/12'])
        # A list with a gap (an entry taken out in the middle) is an object to occ.
        import gateway_tools

        self.assertEqual(gateway_tools.listed({'0': 'localhost', '2': 'x'}), (['localhost', 'x'], 3))
        self.assertEqual(gateway_tools.listed(None), ([], 0))
        self.assertEqual(gateway_tools.listed('nonsense'), (None, 0))

    def test_a_setting_that_could_not_be_read_is_never_overwritten(self):
        """occ timing out on the trusted domains is not an empty list: taking it for one would
        replace the first entry (localhost, or the other gateway's address)."""
        fake = FakeNextcloud()
        fake.unreadable.add('trusted_domains')
        with self.assertRaisesRegex(RuntimeError, "setting trusted_domains, so it did not change"):
            self.run_gateways(fake, '192.168.1.20')
        self.assertEqual(fake.system['trusted_domains'], ['localhost', '127.0.0.1'])
        self.assertFalse(any('config:system:set' in call for call in fake.calls))

    def test_a_read_killed_without_a_word_is_not_an_unset_setting(self):
        """Exit 137 (the process killed) says nothing either, and is not "not set": the first
        trusted domain must not be overwritten."""
        fake = FakeNextcloud()
        fake.killed.add('trusted_domains')
        with self.assertRaisesRegex(RuntimeError, 'setting trusted_domains, so it did not change'):
            self.run_gateways(fake, '192.168.1.20')
        self.assertEqual(fake.system['trusted_domains'], ['localhost', '127.0.0.1'])

    def test_rerun_is_idempotent(self):
        fake = FakeNextcloud()
        self.run_gateways(fake, '192.168.1.20', '192.168.1.20')
        self.assertEqual(fake.system['trusted_domains'].count('192.168.1.20'), 1)
        self.assertEqual(fake.system['trusted_proxies'], ['172.16.0.0/12'])

    def test_refuses_public_or_missing_gateway(self):
        fake = FakeNextcloud(gateways=('8.8.8.8',))
        with self.assertRaises(RuntimeError):
            self.run_gateways(fake, '192.168.1.20')

    def test_skipped_when_nextcloud_not_exposed(self):
        fake = FakeNextcloud()
        with mock.patch.object(gateway_tools, 'command', fake):
            gateway_tools.configure_cloud_origin(
                {**CONFIG, 'gateway': {'services': ['jellyfin']}}, '192.168.1.20', 8447
            )
        self.assertEqual(fake.calls, [])


class GatewayListTests(unittest.TestCase):
    """The shipped gateway list names every app; a media-only server (Immich and
    Nextcloud off) must not fail on it, while a list you wrote is taken as it is."""

    def test_the_default_list_follows_the_apps_set_up(self):
        config = {
            'gateway': {'services': list(gateway_tools.DEFAULT_SERVICES)},
            'media': {'services': ['jellyfin', 'seerr']},
            'photos': {'deploy_immich': False},
            'nextcloud': {'enabled': False},
        }
        self.assertEqual(gateway_tools.selected(config), ['jellyfin', 'seerr'])
        config['photos']['deploy_immich'] = True
        self.assertEqual(gateway_tools.selected(config), ['jellyfin', 'seerr', 'immich'])

    def test_a_list_you_wrote_names_what_is_missing(self):
        config = {
            'gateway': {'services': ['jellyfin', 'immich']},
            'media': {'services': ['jellyfin']},
            'photos': {'deploy_immich': False},
        }
        with self.assertRaisesRegex(RuntimeError, 'lists immich, but that app is not set up'):
            gateway_tools.selected(config)


class ReadinessTests(unittest.TestCase):
    CONFIG = {
        'gateway': {'services': ['navidrome'], 'confirmed_services': ['navidrome']},
        'media': {},
        'data_mount': '/srv/nekoserver',
        'media_mount': '/mnt/nekoserver-media',
    }

    def setUp(self):
        installed = mock.patch.object(gateway_tools, 'installed', return_value=True)  # the app is set up
        installed.start()
        self.addCleanup(installed.stop)

    def opener(self, pages):
        """A local opener answering each path with its body."""

        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, limit):
                return self.body.encode()

        fake = mock.Mock()
        fake.open.side_effect = lambda url, timeout=5: Response(next(b for p, b in pages.items() if url.endswith(p)))
        return fake

    def test_an_app_without_its_first_account_is_never_published(self):
        cases = (
            ('immich', {'/api/server/config': '{"isInitialized": false}'}),
            ('nextcloud', {'/status.php': '{"installed": false}'}),
            ('navidrome', {'/app/': '<script>window.__APP_CONFIG__ = "{\\"firstTime\\":true}"</script>'}),
        )
        for app, pages in cases:
            config = {'gateway': {'services': [app], 'confirmed_services': [app]}, 'media': {}}
            with (
                mock.patch.object(gateway_tools, 'local_opener', return_value=self.opener(pages)),
                self.assertRaisesRegex(RuntimeError, 'has no account yet'),
            ):
                gateway_tools.readiness(config)

    def test_navidrome_with_its_account_passes_its_check(self):
        page = '<script>window.__APP_CONFIG__ = "{\\"firstTime\\":false}"</script>'
        gateway_tools.navidrome_onboarded(self.opener({'/app/': page}))

    def test_a_snap_docker_is_named_before_any_container_is_checked(self):
        mock.patch.object(gateway_tools, 'navidrome_onboarded').start()
        self.addCleanup(mock.patch.stopall)
        # On Ubuntu the snap's Docker can take over Docker's socket, so every container looks
        # missing: the snap is named first, not the containers.
        with (
            mock.patch.object(gateway_tools.host, 'snap_docker', return_value=True),
            mock.patch('acceptance.containers') as containers,
        ):
            with self.assertRaisesRegex(RuntimeError, 'Docker is installed on this server as a snap'):
                gateway_tools.readiness(dict(self.CONFIG))
        containers.assert_not_called()

    def test_an_app_that_does_not_answer_is_named(self):
        config = {'gateway': {'services': ['jellyfin'], 'confirmed_services': ['jellyfin']}, 'media': {}}
        refused = mock.Mock()
        refused.open.side_effect = OSError('Connection refused')
        stopped = [{'id': 'container:jellyfin', 'name': 'Jellyfin / jellyfin', 'status': 'fail'}]
        with (
            mock.patch.object(gateway_tools, 'local_opener', return_value=refused),
            mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False),
            mock.patch('acceptance.containers', return_value=stopped),
        ):
            with self.assertRaisesRegex(
                RuntimeError, r'Jellyfin does not answer on this server.*http://127.0.0.1:8096'
            ):
                gateway_tools.readiness(config)

    def test_the_containers_not_verified_are_named(self):
        mock.patch.object(gateway_tools, 'navidrome_onboarded').start()
        self.addCleanup(mock.patch.stopall)
        rows = [{'id': 'container:navidrome', 'name': 'Music / navidrome', 'status': 'fail'}]
        with (
            mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False),
            mock.patch('acceptance.containers', return_value=rows),
        ):
            with self.assertRaisesRegex(
                RuntimeError, r'Music got no new address, because .*: Music / navidrome. Run  sudo docker ps -a'
            ):
                gateway_tools.readiness(dict(self.CONFIG))

    def test_a_container_still_starting_is_waited_for_whatever_its_words(self):
        """A container still starting is told by its check's own field, not by the words."""
        mock.patch.object(gateway_tools, 'navidrome_onboarded').start()
        mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False).start()
        healthy = [
            {'id': a, 'state': 'running', 'health': 'healthy'} for a in gateway_tools.selected(dict(self.CONFIG))
        ]
        mock.patch.object(gateway_tools.health, 'applications', return_value=healthy).start()
        self.addCleanup(mock.patch.stopall)
        row = {'id': 'container:navidrome', 'name': 'Music / navidrome', 'status': 'fail'}
        starting = [{**row, 'detail': 'Made-up words for a container still starting', 'starting': True}]
        passed = [{**row, 'status': 'pass', 'detail': 'ok'}]
        now, slept = [0.0], []

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        with mock.patch('acceptance.containers', side_effect=[starting, passed]):
            gateway_tools.readiness(dict(self.CONFIG), sleep=sleep, clock=lambda: now[0])
        self.assertEqual(slept, [10])

    def test_a_container_still_starting_is_waited_for(self):
        # Docker restarted minutes ago (a drive came back): a health check still "starting" is
        # waited for, not failed at once.
        from acceptance import STARTING

        mock.patch.object(gateway_tools, 'navidrome_onboarded').start()
        mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False).start()
        healthy = [
            {'id': a, 'state': 'running', 'health': 'healthy'} for a in gateway_tools.selected(dict(self.CONFIG))
        ]
        mock.patch.object(gateway_tools.health, 'applications', return_value=healthy).start()
        self.addCleanup(mock.patch.stopall)
        starting = [
            {
                'id': 'container:navidrome',
                'name': 'Music / navidrome',
                'status': 'fail',
                'detail': STARTING,
                'starting': True,
            }
        ]
        passed = [{'id': 'container:navidrome', 'name': 'Music / navidrome', 'status': 'pass', 'detail': 'ok'}]
        now = [0.0]
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        with mock.patch('acceptance.containers', side_effect=[starting, starting, passed]):
            gateway_tools.readiness(dict(self.CONFIG), sleep=sleep, clock=lambda: now[0])
        self.assertEqual(slept, [10, 10])
        # One that never gets through its check is still named, once the wait is over.
        with (
            mock.patch('acceptance.containers', return_value=starting),
            self.assertRaisesRegex(RuntimeError, 'Music got no new address, .*Music / navidrome'),
        ):
            gateway_tools.readiness(dict(self.CONFIG), sleep=sleep, clock=lambda: now[0])
        self.assertGreaterEqual(now[0], gateway_tools.STARTING_WAIT)
        # A container that is wrong (not merely starting) is not waited for.
        wrong = [{'id': 'container:navidrome', 'name': 'Music / navidrome', 'status': 'fail', 'detail': 'Inspect it'}]
        slept.clear()
        with (
            mock.patch('acceptance.containers', return_value=wrong),
            self.assertRaisesRegex(RuntimeError, 'one part of it is not running as setup set it up'),
        ):
            gateway_tools.readiness(dict(self.CONFIG), sleep=sleep, clock=lambda: now[0])
        self.assertEqual(slept, [])


def trouble(reason='why', itself=True):
    return gateway_tools.NotReady(reason, itself=itself, waits=itself)


class SlowServerTests(unittest.TestCase):
    """What a slow or busy server's containers mean for the apps' addresses: Docker's own
    answers, asked through the real checks (acceptance.containers)."""

    APPS = ['jellyfin', 'seerr', 'immich', 'navidrome']
    CONFIG = {
        'gateway': {'services': APPS, 'confirmed_services': APPS},
        'media': {'services': ['jellyfin', 'seerr', 'navidrome', 'prowlarr']},
        'media_apps': {'movies': True, 'music': True, 'photos': True},
        'photos': {'deploy_immich': True},
        'data_mount': '/srv/nekoserver',
        'media_mount': '/mnt/nekoserver-media',
    }

    def setUp(self):
        self.now, self.asked, self.health = 0.0, [], {}
        self.silent = False
        for target, name, value in (
            (gateway_tools, 'first_account_made', lambda opener, app: None),
            (gateway_tools, 'installed', lambda config, app: True),
            (gateway_tools.host, 'snap_docker', lambda: False),
            (gateway_tools.health, 'run', self.docker),
            (acceptance, 'mounts_ok', lambda *a: True),
            (acceptance, 'ports_ok', lambda *a: True),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def docker(self, args, timeout=8):
        """`docker ps` for one service, and `docker inspect` of it: running, with the health
        self.health gives (a list: one after the other)."""
        if self.silent:
            return None, ''
        if 'ps' in args:
            label = args[-1].rpartition('=')[2]
            self.asked.append(label)
            return 0, label.encode().hex().ljust(64, '0')[:64]
        service = bytes.fromhex(args[-1]).rstrip(b'\0').decode()
        found = self.health.get(service, 'healthy')
        if isinstance(found, list):
            found = found.pop(0) if len(found) > 1 else found[0]
        project = 'immich' if service in ('immich-server', 'database', 'redis', 'immich-machine-learning') else service
        labels = {'com.docker.compose.project': 'neko-' + project, 'com.docker.compose.service': service}
        state = {'Status': 'exited'} if found == 'stopped' else {'Status': 'running', 'Health': {'Status': found}}
        networks = {'nekoserver-media': {}}
        return 0, json.dumps(
            [{'Config': {'Labels': labels}, 'State': state, 'NetworkSettings': {'Networks': networks}}]
        )

    def ready(self):
        def sleep(seconds):
            self.now += seconds

        return gateway_tools.readiness(json.loads(json.dumps(self.CONFIG)), sleep=sleep, clock=lambda: self.now)

    def test_an_unhealthy_helper_holds_back_no_address(self):
        # Byparr, beside Prowlarr, and Immich's machine learning: neither gets an address.
        self.health = {'byparr': 'unhealthy', 'prowlarr': 'unhealthy', 'immich-machine-learning': 'unhealthy'}
        self.assertEqual(self.ready(), {})
        self.assertEqual(self.now, 0)
        self.assertNotIn('byparr', self.asked)

    def test_one_unhealthy_app_is_the_only_one_left_out(self):
        self.health = {'navidrome': 'unhealthy'}
        left = self.ready()
        self.assertEqual(list(left), ['navidrome'])
        self.assertGreaterEqual(self.now, gateway_tools.STARTING_WAIT)
        self.assertTrue(left['navidrome'].itself)
        self.assertIn(
            'one health check of it did not pass within 2 minutes: Navidrome / navidrome', left['navidrome'].reason
        )

    def test_an_app_unhealthy_after_setups_own_load_is_waited_for(self):
        self.health = {'jellyfin': ['unhealthy', 'unhealthy', 'healthy'], 'database': ['unhealthy', 'healthy']}
        self.assertEqual(self.ready(), {})
        self.assertEqual(self.now, 20)

    def test_a_stopped_app_is_left_out_at_once_and_is_not_itself(self):
        self.health = {'jellyfin': 'stopped'}
        left = self.ready()
        self.assertEqual((list(left), left['jellyfin'].itself, self.now), (['jellyfin'], False, 0))

    def test_a_docker_that_does_not_answer_is_said_as_that(self):
        self.silent = True
        with self.assertRaises(RuntimeError) as said:
            self.ready()
        self.assertIn('Docker did not answer when setup asked how it runs', str(said.exception))
        self.assertNotIn('not running', str(said.exception))

    def test_an_app_that_is_not_ready_keeps_only_an_address_it_has_and_is_safe(self):
        config = json.loads(json.dumps(self.CONFIG))
        for itself, had, kept in ((True, True, True), (True, False, False), (False, True, False)):
            left = {'jellyfin': trouble(itself=itself)}
            before = {'jellyfin', 'seerr'} if had else {'seerr'}
            now = gateway_tools.with_addresses(config, left, before)
            apps = ['seerr', 'immich', 'navidrome']
            self.assertEqual(gateway_tools.selected(now), ['jellyfin', *apps] if kept else apps)
            said = gateway_tools.left_out(left, before, now, {})['left_out']
            self.assertEqual('The address Jellyfin had before is switched off until then.' in said, had and not kept)
            self.assertIn('The addresses of your other apps are ready.', said)
        self.assertEqual(config, self.CONFIG)
        self.assertEqual(gateway_tools.left_out({}, set(), config, {'a': 1}), {'a': 1})

    def test_the_home_gateway_serves_only_the_apps_that_are_ready(self):
        config = json.loads(json.dumps(self.CONFIG))
        config['gateway'].update(lan_ip='192.168.1.5', lan_cidr='192.168.1.0/24')
        now = gateway_tools.with_addresses(config, {'immich': trouble()}, set())
        served = gateway_tools.lan_model(now, Path('/web'))['apps']['http']['servers']
        self.assertEqual(list(served), ['portal', 'jellyfin', 'seerr', 'navidrome'])
        self.assertNotIn('Immich', gateway_tools.portal(now, '192.168.1.5'))


class CloudOriginGuideTests(unittest.TestCase):
    """NEXTCLOUD.md describes what setup does: each gateway only adds its host, and the first
    one's address stays the address of background emails, so reapplying a gateway does not
    switch it."""

    def test_the_guide_describes_what_setup_does(self):
        text = (Path(__file__).resolve().parents[1] / 'NEXTCLOUD.md').read_text()
        self.assertNotIn('most recently applied gateway', text)
        self.assertIn("first gateway's address", text)

    def test_the_guide_says_who_can_open_a_share_link(self):
        """Nextcloud makes a share link with the address in use (the home one, or the Tailscale
        one), and NekoServer opens nothing to the internet, so the guide says a link sent to
        someone outside opens nothing for them."""
        root = Path(__file__).resolve().parents[1]
        text = (root / 'NEXTCLOUD.md').read_text()
        said = text[text.index('**Sharing a file by link.**') : text.index('## For administrators')]
        self.assertIn('opens nothing for them', said)
        self.assertIn('attach it to an email or a message instead', said)
        # The way it names for someone trusted is one README really has.
        self.assertIn('**A friend should see your films.**', (root / 'README.md').read_text())
        self.assertIn('"A friend should see your films"', said)


if __name__ == '__main__':
    unittest.main()
