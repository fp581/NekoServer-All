"""LAN folder sharing (Samba) and the LAN HTTPS gateway share one home-network choice,
so a fresh setup with automatic LAN settings finishes Samba on the first pass."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import network_access  # noqa: E402
import recovery_tools  # noqa: E402
from modules import samba  # noqa: E402

ROWS = [
    {'interface': 'enp3s0', 'ip': '192.168.1.20', 'cidr': '192.168.1.0/24'},
    {'interface': 'wlan0', 'ip': '10.0.0.5', 'cidr': '10.0.0.0/24'},
]


class HomeBridgeTests(unittest.TestCase):
    """A bridge of your own carrying the home network (br0, bridge0) is offered like a
    network card; Docker's, libvirt's and the tunnels never are (startup.rs agrees)."""

    def test_a_restore_tests_own_network_is_never_a_home_network(self):
        """The restore test's bridge (neko-rt-<port>) has a private address but is never
        offered as the home network."""
        self.assertTrue(network_access.internal_interface('neko-rt-2284'))
        self.assertFalse(network_access.internal_interface('enp3s0'))

    def test_a_home_bridge_is_a_candidate_and_dockers_bridges_are_not(self):
        import json

        rows = [
            {
                'ifname': name,
                'addr_info': [{'family': 'inet', 'scope': 'global', 'local': '192.168.1.20', 'prefixlen': 24}],
            }
            for name in (
                'enp2s0',
                'br0',
                'bridge0',
                'br-lan',
                'docker0',
                'br-0123456789ab',
                'virbr0',
                'veth1',
                'tailscale0',
            )
        ]
        with mock.patch.object(network_access, 'command', return_value=json.dumps(rows)):
            found = [row['interface'] for row in network_access.candidates()]
        self.assertEqual(found, ['enp2s0', 'br0', 'bridge0', 'br-lan'])


class LanChoiceTests(unittest.TestCase):
    def ctx(self, **gateway):
        saved = []
        ctx = SimpleNamespace(config={'gateway': dict(gateway)}, log=print, apply=True)
        ctx.persist_config = lambda: saved.append(dict(ctx.config['gateway']))
        return ctx, saved

    # A home PC always uses its home network: setup chooses the connection by itself, without
    # a question, and says which.
    CABLE = {'interface': 'enp3s0', 'ip': '192.168.1.50', 'cidr': '192.168.1.0/24'}
    CABLE_2 = {'interface': 'enp4s0', 'ip': '192.168.7.9', 'cidr': '192.168.7.0/24'}
    WIFI = {'interface': 'wlp2s0', 'ip': '192.168.1.73', 'cidr': '192.168.1.0/24'}

    def choose(self, rows, route=None, **gateway):
        """choose_lan on a PC with these connections: (the settings after, what was said, what was saved)."""
        ctx, saved = self.ctx(**(gateway or {'lan_ip': 'auto', 'lan_cidr': 'auto'}))
        shown = []
        with (
            mock.patch('builtins.input', side_effect=AssertionError('a question was asked')),
            mock.patch.object(network_access, 'candidates', return_value=rows),
            mock.patch.object(network_access, 'wireless', lambda name, sys_net=None: name.startswith('wl')),
            mock.patch.object(network_access, 'default_route', return_value=route),
        ):
            self.assertTrue(network_access.choose_lan(ctx, output=shown.append))
        return ctx.config['gateway'], shown, saved

    def test_one_connection_is_used_and_said(self):
        gateway, shown, saved = self.choose([self.CABLE])
        self.assertEqual(gateway, {'lan_ip': '192.168.1.50', 'lan_cidr': '192.168.1.0/24'})
        self.assertEqual(shown, ['Home network: using your cable connection, 192.168.1.50'])
        self.assertEqual(saved, [gateway])
        gateway, shown, _ = self.choose([self.WIFI])
        self.assertEqual(shown, ['Home network: using your Wi-Fi connection, 192.168.1.73'])

    def test_a_cable_is_taken_before_wi_fi_whichever_is_listed_first(self):
        for rows in ([self.CABLE, self.WIFI], [self.WIFI, self.CABLE]):
            # Even when the internet goes out through the Wi-Fi.
            gateway, shown, _ = self.choose(rows, route='wlp2s0')
            self.assertEqual(gateway['lan_ip'], '192.168.1.50')
            self.assertEqual(shown, ['Home network: using your cable connection, 192.168.1.50'])

    def test_of_two_cables_the_one_the_internet_goes_through_is_taken(self):
        self.assertEqual(self.choose([self.CABLE, self.CABLE_2], route='enp4s0')[0]['lan_ip'], '192.168.7.9')
        self.assertEqual(self.choose([self.CABLE, self.CABLE_2], route='enp3s0')[0]['lan_ip'], '192.168.1.50')
        # Neither carries it (or it cannot be told): the first Linux lists.
        self.assertEqual(self.choose([self.CABLE, self.CABLE_2], route='')[0]['lan_ip'], '192.168.1.50')

    def test_a_rerun_keeps_the_connection_the_server_uses_while_it_is_up(self):
        saved_before = {'lan_ip': '192.168.1.73', 'lan_cidr': '192.168.1.0/24'}  # set up on Wi-Fi
        gateway, shown, saved = self.choose([self.CABLE, self.WIFI], **saved_before)
        self.assertEqual(gateway, saved_before)  # a cable plugged in since changes nothing
        self.assertEqual((shown, saved), ([], []))

    def test_a_rerun_whose_connection_is_gone_chooses_again_and_says_so(self):
        gateway, shown, saved = self.choose([self.CABLE], lan_ip='192.168.1.77', lan_cidr='192.168.1.0/24')
        self.assertEqual(gateway['lan_ip'], '192.168.1.50')
        self.assertIn('no longer 192.168.1.77', shown[0])
        self.assertIn('Reserve the new address for this server in your router', shown[0])
        self.assertEqual(shown[1], 'Home network: using your cable connection, 192.168.1.50')
        self.assertEqual(saved, [gateway])

    def test_nothing_is_asked_with_or_without_a_keyboard(self):
        ctx, _ = self.ctx(lan_ip='auto', lan_cidr='auto')
        with (
            mock.patch.object(network_access, 'candidates', return_value=[self.CABLE, self.WIFI]),
            mock.patch.object(network_access, 'wireless', lambda name, sys_net=None: name.startswith('wl')),
            mock.patch.object(network_access, 'default_route', return_value=None),
        ):
            self.assertTrue(network_access.choose_lan(ctx, output=lambda *_: None))
        self.assertEqual(ctx.config['gateway']['lan_ip'], '192.168.1.50')
        source = (ROOT / 'network_access.py').read_text()
        self.assertNotIn('questions.ask', source)
        self.assertNotIn('def pick(', source)

    def test_a_pc_on_an_ipv6_only_home_network_is_not_told_to_plug_in_a_cable(self):
        # The address list of an IPv6-only LAN (a stand-in for ip -j).
        import json

        rows = [
            {'ifname': 'lo', 'addr_info': [{'family': 'inet', 'scope': 'host', 'local': '127.0.0.1', 'prefixlen': 8}]},
            {
                'ifname': 'enp3s0',
                'addr_info': [
                    {'family': 'inet6', 'scope': 'global', 'local': 'fd12:3456:789a::20', 'prefixlen': 64},
                    {'family': 'inet6', 'scope': 'link', 'local': 'fe80::20', 'prefixlen': 64},
                ],
            },
        ]
        ctx, _ = self.ctx(lan_ip='auto', lan_cidr='auto')
        with (
            mock.patch.object(network_access, 'command', return_value=json.dumps(rows)),
            self.assertRaises(RuntimeError) as said,
        ):
            network_access.choose_lan(ctx, output=lambda *_: None)
        self.assertIn('on your home network (enp3s0), but only with an IPv6 address', str(said.exception))
        self.assertIn('turn on IPv4 (DHCP) in your router', str(said.exception))
        self.assertNotIn('Plug in a network cable', str(said.exception))

    def test_a_pc_that_is_not_connected_is_told_so_plainly(self):
        ctx, _ = self.ctx(lan_ip='auto', lan_cidr='auto')
        with (
            mock.patch.object(network_access, 'command', return_value='[]'),
            self.assertRaisesRegex(
                RuntimeError, 'This server is not connected to your home network. Plug in a network cable'
            ),
        ):
            network_access.choose_lan(ctx, output=lambda *_: None)
        routes = '[{"dst": "default", "gateway": "192.168.1.1", "dev": "enp3s0"}]'
        self.assertEqual(network_access.default_route(lambda argv: routes), 'enp3s0')
        self.assertIsNone(network_access.default_route(lambda argv: '[]'))
        # No check of its own before the first download (setup cannot start without the
        # internet anyway): a download that fails says so, with Retry.
        self.assertNotIn('network_access', (ROOT / 'modules/system.py').read_text())

    def test_samba_chooses_the_lan_itself_instead_of_waiting_for_the_gateway(self):
        ctx, _ = self.ctx(lan_ip='auto', lan_cidr='auto')
        ctx.config.update(
            networking={'share_mode': 'lan', 'shares': {'Media': '.'}},
            media_mount='/nonexistent',
            data_mount='/nonexistent-ssd',
        )
        asked = []

        def choose(context):
            asked.append(context)
            context.config['gateway'].update(lan_ip='192.168.1.20', lan_cidr='192.168.1.0/24')
            return True

        with (
            mock.patch.object(samba.os, 'geteuid', return_value=0),
            mock.patch.object(samba.host, 'current'),
            mock.patch.object(samba, 'previous_account', return_value=None),
            mock.patch.object(samba.network_access, 'choose_lan', side_effect=choose),
            mock.patch.object(samba.network_access, 'verify_lan') as verified,
            mock.patch.dict(samba.os.environ, {'SUDO_USER': 'root'}),
            self.assertRaisesRegex(RuntimeError, 'cannot tell whose account opens the shared folders'),
        ):
            samba.run(ctx)  # gets past the LAN step, to the next check
        self.assertEqual(asked, [ctx])
        verified.assert_called_once_with(
            {
                'gateway': {
                    'share_mode': 'lan',
                    'shares': {'Media': '.'},
                    'lan_ip': '192.168.1.20',
                    'lan_cidr': '192.168.1.0/24',
                }
            }
        )
        # With nobody to choose, Samba says how to finish instead of pointing at the gateway.
        ctx, _ = self.ctx(lan_ip='auto', lan_cidr='auto')
        ctx.config.update(networking={'share_mode': 'lan', 'shares': {'Media': '.'}}, data_mount='/nonexistent-ssd')
        with (
            mock.patch.object(samba.os, 'geteuid', return_value=0),
            mock.patch.object(samba.host, 'current'),
            mock.patch.object(samba.network_access, 'choose_lan', return_value=False),
        ):
            result = samba.run(ctx)
        self.assertEqual(result['status'], 'needs_setup')
        self.assertNotIn('gateway_lan', result['reason'])


class SambaAccountRecordTests(unittest.TestCase):
    """Setup writes down the Samba accounts it creates, so the uninstaller removes only those."""

    def test_a_created_account_is_recorded_once(self):
        with tempfile.TemporaryDirectory() as d:
            record = Path(d) / 'nekoserver-accounts'
            self.assertEqual(samba.created_accounts(record), [])
            samba.remember_account('neko', record)
            samba.remember_account('neko', record)
            samba.remember_account('dana', record)
            self.assertEqual(samba.created_accounts(record), ['neko', 'dana'])
            self.assertTrue(record.read_text().startswith('# Managed by NekoServer'))
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)


class SambaWaitsForItsFoldersTests(unittest.TestCase):
    """The library and photo archive are made by the media and photos steps: until those
    have run (Docker failed, say), the shares wait instead of failing. A share folder you
    named yourself must exist."""

    def run_with(self, shares, made=()):
        with tempfile.TemporaryDirectory() as media:
            for rel in made:
                (Path(media) / rel).mkdir(parents=True)
            ctx = SimpleNamespace(
                config={
                    'media_mount': media,
                    'data_mount': media + '/ssd',
                    'gateway': {'lan_ip': '192.168.1.20', 'lan_cidr': '192.168.1.0/24'},
                    'networking': {'share_mode': 'lan', 'shares': shares},
                    'photos': {'deploy_immich': True},
                },
                log=print,
                apply=True,
            )
            with (
                mock.patch.object(samba.os, 'geteuid', return_value=0),
                mock.patch.object(samba.host, 'current'),
                mock.patch.object(samba.network_access, 'choose_lan', return_value=True),
                mock.patch.object(samba.network_access, 'verify_lan'),
                mock.patch.object(samba, 'samba_account', return_value='neko'),
                mock.patch.object(samba.pwd, 'getpwnam'),
                mock.patch.object(samba, 'findmnt', return_value=media),
                mock.patch.object(samba.shutil, 'which', return_value=None),
            ):
                return samba.run(ctx)

    def test_default_shares_wait_for_the_steps_that_make_them(self):
        result = self.run_with({'Media': 'library', 'Photos': 'photos/archive'})
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('made by the media apps step', result['reason'])
        self.assertIn('made by the photos (Immich) step', result['reason'])

    def test_a_folder_you_named_must_exist(self):
        with self.assertRaisesRegex(RuntimeError, 'The folder of the share "Scans" is missing'):
            self.run_with({'Media': 'library', 'Scans': 'scans'}, made=['library'])


class SambaCommandMessageTests(unittest.TestCase):
    """A failed systemctl call shows its reason, not its "Created symlink" notice."""

    def test_the_reason_is_shown_without_the_link_notice(self):
        stderr = (
            "Created symlink '/etc/systemd/system/multi-user.target.wants/smb.service' → '/usr/lib/systemd/system/smb.service'.\n"
            "Job for smb.service failed because the control process exited with error code.\n"
        )
        with mock.patch.object(samba.subprocess, 'run', return_value=mock.Mock(returncode=1, stderr=stderr, stdout='')):
            with self.assertRaises(RuntimeError) as caught:
                samba.call(['systemctl', 'enable', '--now', 'smb.service'])
        self.assertIn('systemctl said: Job for smb.service failed', str(caught.exception))
        self.assertNotIn('Created symlink', str(caught.exception))


class SambaUnusedProgramsTests(unittest.TestCase):
    """winbind (and nmbd) are switched off on a server already set up: the settings backup
    refuses to run beside them, and a standalone Samba never uses them."""

    def fake(self, states):
        calls = []

        def run(argv, **_):
            calls.append(argv)
            if argv[1] == 'show':
                return mock.Mock(stdout=states.get(argv[2], 'LoadState=not-found\n'), returncode=0)
            return mock.Mock(stdout='', stderr='', returncode=0)

        return run, calls

    def test_running_winbind_is_switched_off_and_absent_units_are_left(self):
        run, calls = self.fake(
            {
                'winbind.service': 'LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n',
                'nmbd.service': 'LoadState=loaded\nUnitFileState=disabled\nActiveState=inactive\n',
            }
        )
        self.assertEqual(samba.switch_off_unused(run), ['winbind.service'])
        self.assertIn(['systemctl', 'disable', '--now', 'winbind.service'], calls)
        self.assertNotIn(['systemctl', 'disable', '--now', 'nmbd.service'], calls)

    def test_a_masked_or_missing_unit_is_not_touched(self):
        run, calls = self.fake({'winbind.service': 'LoadState=masked\nUnitFileState=masked\nActiveState=inactive\n'})
        self.assertEqual(samba.switch_off_unused(run), [])
        self.assertFalse(any(c[1] == 'disable' for c in calls))


class SambaOwnConfigTests(unittest.TestCase):
    """Your own smb.conf stays yours: setup joins it through an include line you add."""

    def test_an_include_line_in_your_own_file_counts(self):
        self.assertTrue(samba.includes_ours('[global]\n   include = /etc/samba/nekoserver.conf\n'))
        self.assertTrue(
            samba.includes_ours(
                '[global]\n  workgroup = HOME\n  include=/etc/samba/nekoserver.conf\n[Scans]\n  path = /srv/scans\n'
            )
        )
        self.assertFalse(
            samba.includes_ours('[global]\n  workgroup = HOME\n  # include = /etc/samba/nekoserver.conf\n')
        )
        self.assertFalse(samba.includes_ours('[global]\n  workgroup = HOME\n'))


class SambaAccountTests(unittest.TestCase):
    """The shares keep their account across runs by different administrators."""

    def test_the_first_account_stays(self):
        # No share file yet (the machine running the tests may have a real one).
        with (
            mock.patch.dict(samba.os.environ, {'SUDO_USER': 'dana'}),
            mock.patch.object(samba, 'previous_account', return_value=None),
        ):
            self.assertEqual(samba.samba_account({}, previous=None), 'dana')  # first setup
            self.assertEqual(samba.samba_account({}, previous='neko'), 'neko')  # dana runs setup later
            self.assertEqual(samba.samba_account({'samba_user': 'dana'}, previous='neko'), 'dana')  # on purpose
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / 'nekoserver.conf'
            conf.write_text(
                samba.share_config({'shares': {'Media': 'library'}, 'share_mode': 'tailnet'}, Path('/mnt/m'), 'neko')
            )
            self.assertEqual(samba.previous_account(conf), 'neko')
            conf.write_text('[global]\n   valid users = someone\n')  # not NekoServer's file
            self.assertIsNone(samba.previous_account(conf))
            self.assertIsNone(samba.previous_account(Path(d) / 'missing'))


class SambaPasswordTests(unittest.TestCase):
    def password(self, typed, code=0):
        """samba_password with these lines typed; (its answer, smbpasswd's calls, what was said)."""
        answers, calls, said = iter(typed), [], []

        def run(argv, **kwargs):
            calls.append((argv, kwargs.get('input')))
            return mock.Mock(returncode=code, stderr='Failed to add entry', stdout='')

        done = samba.samba_password('neko', run=run, ask=lambda prompt: next(answers), output=said.append)
        return done, calls, said

    def test_a_mistyped_password_is_asked_again(self):
        chosen = 'chosen-' + 'x' * 9  # made here, not a literal
        done, calls, said = self.password(['one', 'other', chosen, chosen])
        self.assertTrue(done)
        self.assertEqual(said, ["The passwords didn't match, or were empty. Try again."])
        # Given to smbpasswd on its input, twice, never on its command line.
        self.assertEqual(calls, [(['smbpasswd', '-s', '-a', 'neko'], f'{chosen}\n{chosen}\n')])

    def test_three_mismatches_or_an_empty_one_set_nothing(self):
        done, calls, _ = self.password(['a', 'b', '', '', 'c', 'd'])
        self.assertFalse(done)
        self.assertEqual(calls, [])

    def test_a_smbpasswd_that_hangs_is_said_not_a_traceback(self):
        import subprocess

        said = []

        def run(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 60)

        chosen = 'chosen-' + 'y' * 9  # made here, not a literal
        typed = iter([chosen, chosen])
        done = samba.samba_password('neko', run=run, ask=lambda prompt: next(typed), output=said.append)
        self.assertFalse(done)
        self.assertEqual(said, ['Samba did not take that password. smbpasswd said: no answer within a minute'])

    def test_a_password_too_long_for_smbpasswd_is_said_before_it_runs(self):
        # The real smbpasswd takes 254 bytes; 255 (or 128 letters with accents) end in
        # "Mismatch - password unchanged", so setup says so before running it.
        import account_store

        fits = 'a' * 254
        done, calls, _ = self.password([fits, fits])
        self.assertTrue(done)
        for long in ('a' * 255, 'é' * 128):
            with self.subTest(len(long.encode())):
                done, calls, said = self.password([long, long])
                self.assertFalse(done)
                self.assertEqual(calls, [])
                self.assertIn('too long', said[-1])
        # The accounts page refuses it at once (128 letters, but 256 bytes).
        with self.assertRaisesRegex(ValueError, 'too long for the shared folders'):
            account_store.validate_other('shared_folders', 'é' * 128)
        account_store.validate_other('shared_folders', 'é' * 127)

    def test_a_password_samba_refuses_is_said_and_sets_nothing(self):
        done, calls, said = self.password(['same', 'same'], code=1)
        self.assertFalse(done)
        self.assertEqual(said, ['Samba did not take that password. smbpasswd said: Failed to add entry'])
        self.assertEqual(len(calls), 1)


class SambaRewriteTests(unittest.TestCase):
    """NekoServer's own share file follows the settings; a foreign file, or widening
    tailnet-only sharing to the home network, stops setup."""

    def test_own_file_is_rewritten_and_the_two_guards_stay(self):
        own = samba.MANAGED_HEADER + '; never expose\n[global]\n   interfaces = lo 192.168.1.20\n[Media]\n'
        samba.check_rewrite(own, 'lan', {})  # a share added, say: fine
        tailnet = samba.MANAGED_HEADER + '; never expose\n[global]\n   interfaces = lo tailscale0\n'
        samba.check_rewrite(tailnet, 'tailnet', {})
        with self.assertRaisesRegex(RuntimeError, 'allow_tailnet_to_lan'):
            samba.check_rewrite(tailnet, 'lan', {})
        samba.check_rewrite(tailnet, 'lan', {'allow_tailnet_to_lan': True})
        with self.assertRaisesRegex(RuntimeError, 'not written by NekoServer'):
            samba.check_rewrite('[global]\n   workgroup = HOME\n', 'lan', {})


class SambaExampleTests(unittest.TestCase):
    """A smb.conf that is not NekoServer's: the package's untouched example is set aside
    (nobody's settings); a file someone wrote stops setup."""

    def test_the_packages_example_is_set_aside_and_a_written_one_stays(self):
        with tempfile.TemporaryDirectory() as d:
            main = Path(d) / 'smb.conf'
            main.write_text('# Sample configuration file\n[global]\n')
            logged = []
            samba.unmanaged_config(main, mock.Mock(packaged_example=lambda path: True), logged.append)
            self.assertFalse(main.exists())
            self.assertEqual((Path(d) / 'smb.conf.packaged').read_text(), '# Sample configuration file\n[global]\n')
            self.assertIn("was only the example that comes with Samba", logged[0])
            main.write_text('[global]\n   workgroup = HOME\n')
            with self.assertRaisesRegex(RuntimeError, 'already has settings of its own'):
                samba.unmanaged_config(main, mock.Mock(packaged_example=lambda path: False), logged.append)
            self.assertTrue(main.exists())


class SambaSharesTests(unittest.TestCase):
    """A media-only server (Immich off) has no photo archive: no default Photos share."""

    def test_the_default_photos_share_follows_immich(self):
        config = {
            'networking': {'shares': {'Media': 'library', 'Photos': 'photos/archive'}},
            'photos': {'deploy_immich': False},
        }
        self.assertEqual(samba.wanted_shares(config), {'Media': 'library'})
        config['photos']['deploy_immich'] = True
        self.assertEqual(samba.wanted_shares(config), {'Media': 'library', 'Photos': 'photos/archive'})

    def test_a_share_you_set_yourself_stays(self):
        config = {
            'networking': {'shares': {'Media': 'library', 'Photos': 'my-pictures'}},
            'photos': {'deploy_immich': False},
        }
        self.assertEqual(samba.wanted_shares(config), {'Media': 'library', 'Photos': 'my-pictures'})


class SambaMusicShareTests(unittest.TestCase):
    """The music is on the SSD by default, while the Media share is the media drive's
    library: a share must hold the folder Navidrome plays, so an album copied into it
    reaches Navidrome."""

    def config(self, **more):
        import json

        config = json.loads((ROOT / 'config.json').read_text())
        config.update({'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media', **more})
        config['networking'].update(lan_ip='192.168.1.20', lan_cidr='192.168.1.0/24')
        return config

    def shared(self, config):
        """{share name: (folder, read only)} of the share file setup writes."""
        settings = dict(config['networking'], shares=samba.wanted_shares(config))
        text = samba.share_config(settings, Path(config['media_mount']), 'neko', samba.placed_shares(config))
        found, name = {}, None
        for line in text.splitlines():
            if line.startswith('[') and line != '[global]':
                name = line[1:-1]
            elif name and line.startswith('   path = '):
                found[name] = [Path(line.split(' = ', 1)[1])]
            elif name and line.startswith('   read only = '):
                found[name].append(line.endswith('yes'))
        return found

    def test_the_folder_navidrome_plays_is_shared(self):
        from neko_common import music_library

        config = self.config()
        folders = {name: path for name, (path, _) in self.shared(config).items()}
        played = music_library(config)
        self.assertTrue(any(played == path or path in played.parents for path in folders.values()), folders)
        self.assertEqual(folders['Music'], Path('/srv/nekoserver/library/music'))
        self.assertTrue(self.shared(config)['Music'][1])  # read-only by default, as the others
        config['networking']['samba_media_write'] = True
        self.assertFalse(self.shared(config)['Music'][1])  # the same switch as for the films
        # Samba waits for the SSD as it does for the HDD: never the empty folder under it.
        guard = samba.storage_guard('/mnt/m', 'mnt-m.mount', 'lan', 'tailscaled.service', [folders['Music']])
        self.assertIn('RequiresMountsFor=/mnt/m /srv/nekoserver/library/music\n', guard)

    def test_music_on_the_media_drive_is_in_the_media_share(self):
        config = self.config(locations={'music': 'media'})
        self.assertEqual(samba.music_share(config), {})
        self.assertEqual(self.shared(config)['Media'][0], Path('/mnt/nekoserver-media/library'))

    def test_no_music_share_without_music_or_beside_one_of_yours(self):
        config = self.config()
        config['media_apps'] = {'music': False}
        self.assertEqual(samba.music_share(config), {})
        config = self.config()
        config['networking']['shares']['music'] = 'songs'
        self.assertEqual(samba.music_share(config), {})

    def test_the_music_share_waits_for_the_media_step(self):
        with tempfile.TemporaryDirectory() as media:
            (Path(media) / 'library').mkdir()
            config = self.config(media_mount=media, data_mount=media + '/ssd')
            ctx = SimpleNamespace(config=config, log=print, apply=True)
            with (
                mock.patch.object(samba.os, 'geteuid', return_value=0),
                mock.patch.object(samba.host, 'current'),
                mock.patch.object(samba.network_access, 'choose_lan', return_value=True),
                mock.patch.object(samba.network_access, 'verify_lan'),
                mock.patch.object(samba, 'samba_account', return_value='neko'),
                mock.patch.object(samba.pwd, 'getpwnam'),
                mock.patch.object(samba, 'findmnt', return_value=media),
                mock.patch.object(samba, 'immich_wanted', return_value=False),
            ):
                result = samba.run(ctx)
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('Music (' + media + '/ssd/library/music, made by the media apps step)', result['reason'])


class SambaHowToOpenTests(unittest.TestCase):
    """Windows never lists the shares under "Network" by itself (it finds servers there
    through WS-Discovery or NetBIOS, both of which this Samba leaves out), so setup says
    what to type instead, on Windows, a Mac and Linux."""

    def run_to_the_end(self, mode='lan', write=False, **more):
        """What setup said; the share file it wrote is kept in self.written. `write`:
        "samba_media_write"."""
        logged = []
        with tempfile.TemporaryDirectory() as d:
            media = Path(d, 'media')
            (media / 'library').mkdir(parents=True)
            (Path(d) / 'ssd/library/music').mkdir(parents=True)
            ctx = SimpleNamespace(
                config={
                    'data_mount': str(Path(d) / 'ssd'),
                    # The apps' user and group: accounts this PC has, as setup's own are.
                    'media': {'uid': os.getuid(), 'gid': os.getgid()},
                    **more,
                    'media_mount': str(media),
                    'gateway': {'lan_ip': '192.168.1.20', 'lan_cidr': '192.168.1.0/24'},
                    'networking': {
                        'share_mode': mode,
                        'tailnet_only': True,
                        'shares': {'Media': 'library'},
                        'samba_media_write': write,
                    },
                    'photos': {'deploy_immich': False},
                    'media_groups': {'movies': True},
                },
                log=logged.append,
                apply=True,
            )
            pdbedit = mock.Mock(returncode=0, stdout='neko:1000:\n')
            # What setup ran, and whether it held the backups' shared lock then.
            held, self.ran = [], []

            @contextlib.contextmanager
            def lock(config, changes_apps=True):
                held.append(changes_apps)
                yield
                held.pop()

            def call(argv, timeout=180):
                self.ran.append((argv, bool(held)))
                return 'mnt-media.mount'

            with (
                mock.patch.object(recovery_tools, 'lock', lock),
                mock.patch.object(samba.os, 'geteuid', return_value=0),
                mock.patch.object(samba.host, 'current') as family,
                mock.patch.object(samba.network_access, 'choose_lan', return_value=True),
                mock.patch.object(samba.network_access, 'verify_lan'),
                mock.patch.object(samba, 'samba_account', return_value='neko'),
                mock.patch.object(samba.pwd, 'getpwnam'),
                mock.patch.object(samba, 'findmnt', return_value=str(media)),
                mock.patch.object(samba.shutil, 'which', return_value='/usr/bin/x'),
                # Samba's own files (under /etc) go to the temporary folder.
                mock.patch.object(
                    samba, 'safe_path', lambda p: Path(d, str(p).lstrip('/')) if str(p).startswith('/etc') else Path(p)
                ),
                mock.patch.object(samba, 'SYSTEMD_UNITS', Path(d, 'units')),
                mock.patch.object(samba, 'remember_service'),
                mock.patch.object(samba, 'switch_off_unused', return_value=[]),
                mock.patch.object(samba, 'call', call),
                mock.patch.object(samba.subprocess, 'run', return_value=pdbedit),
            ):
                family.return_value.service.side_effect = lambda name: name + '.service'
                self.assertIsNone(samba.run(ctx))
            self.written = Path(d, 'etc/samba/nekoserver.conf').read_text().replace(d, '<tmp>')
            self.guard = Path(d, 'units/samba.service.d/10-nekoserver-storage.conf').read_text().replace(d, '<tmp>')
        return '\n'.join(logged)

    def test_setup_says_what_to_type_on_each_computer(self):
        said = self.run_to_the_end()
        self.assertIn('may not show up by themselves under "Network"', said)
        self.assertIn('\\\\192.168.1.20\\Media', said)  # Windows
        self.assertEqual(said.count('smb://192.168.1.20/Media'), 2)  # Mac, Linux
        self.assertIn('Sign in as neko', said)
        self.assertIn('"SMB file share"', said)  # a Chromebook

    def test_samba_is_restarted_only_under_the_lock_the_settings_backup_holds(self):
        """The nightly settings backup stops and starts Samba while it copies Samba's
        accounts: setup never restarts Samba in the middle of it."""
        self.run_to_the_end()
        self.assertIn((['systemctl', 'restart', 'samba.service'], True), self.ran)

    def test_a_whole_run_shares_the_music_navidrome_plays(self):
        """Through the whole step: the music on the SSD (the default)."""
        said = self.run_to_the_end(media_apps={'movies': True, 'music': True})
        self.assertIn('[Music]\n   path = <tmp>/ssd/library/music\n', self.written)
        self.assertIn('Shares: Media and Music.', said)
        self.assertIn('RequiresMountsFor=<tmp>/media <tmp>/ssd/library/music\n', self.guard)
        # The music on the media drive: it is in the Media share already.
        said = self.run_to_the_end(media_apps={'music': True}, locations={'music': 'media'})
        self.assertNotIn('[Music]', self.written)
        self.assertIn('Shares: Media.', said)

    def test_over_tailscale_it_names_the_address_to_use(self):
        lines = samba.how_to_open('tailnet', None, 'neko', {'Media': 'library'})
        self.assertIn('Tailscale must be on there', lines[0])
        self.assertIn('tailscale ip -4', lines[-1])

    def test_the_readme_says_it_too(self):
        text = (ROOT / 'README.md').read_text()
        for typed in ('\\\\192.168.1.20\\Media', 'smb://192.168.1.20/Media', 'Connect to Server', 'Map network drive'):
            self.assertIn(typed, text)


class SambaFilmsElsewhereTests(unittest.TestCase):
    """Setup asks where the films and shows go (the SSD, the media drive or a drive of
    their own), and the Media share follows: a film copied into its movies folder lands
    where Jellyfin looks, not in an empty folder on the media drive."""

    config = SambaMusicShareTests.config
    shared = SambaMusicShareTests.shared
    run_to_the_end = SambaHowToOpenTests.run_to_the_end

    def test_the_media_share_is_the_library_jellyfin_shows(self):
        from neko_common import movies_library

        config = self.config(locations={'movies': 'ssd'})
        shared = self.shared(config)
        self.assertEqual(movies_library(config), Path('/srv/nekoserver/library'))
        self.assertEqual(shared['Media'][0], Path('/srv/nekoserver/library'))
        config['networking']['samba_media_write'] = True
        self.assertFalse(self.shared(config)['Media'][1])

    def test_music_on_the_media_drive_keeps_a_share_of_its_own_then(self):
        config = self.config(locations={'movies': 'ssd', 'music': 'media'})
        self.assertEqual(self.shared(config)['Music'][0], Path('/mnt/nekoserver-media/library/music'))
        # Both on the SSD: the Media share holds the music, under music.
        config = self.config(locations={'movies': 'ssd', 'music': 'ssd'})
        self.assertEqual(samba.music_share(config), {})

    def test_a_media_share_of_your_own_stays_where_you_said(self):
        config = self.config(locations={'movies': 'ssd'})
        config['networking']['shares']['Media'] = 'my-films'
        self.assertEqual(self.shared(config)['Media'][0], Path('/mnt/nekoserver-media/my-films'))

    def test_a_whole_run_shares_the_films_and_waits_for_their_drive(self):
        said = self.run_to_the_end(media_apps={'movies': True, 'music': True}, locations={'movies': 'ssd'})
        self.assertIn('[Media]\n   path = <tmp>/ssd/library\n', self.written)
        self.assertIn('Shares: Media.', said)
        self.assertIn('RequiresMountsFor=<tmp>/media <tmp>/ssd/library\n', self.guard)


class SambaFilesOfTheAppsTests(unittest.TestCase):
    """Files copied into the writable Media share belong to the apps' account, even when
    the shares are another account's ("samba_user"). Otherwise a film would be that
    account's, 0744 in a 2755 folder (Samba's own masks), and Radarr, as the apps' user,
    would get "Permission denied" renaming it."""

    run_to_the_end = SambaHowToOpenTests.run_to_the_end

    def test_what_comes_in_through_a_writable_share_is_the_apps(self):
        import grp
        import pwd

        apps = pwd.getpwuid(os.getuid()).pw_name, grp.getgrgid(os.getgid()).gr_name
        self.run_to_the_end(media_apps={'movies': True, 'music': True})
        self.assertNotIn('force user', self.written)  # read-only shares: nothing comes in
        self.run_to_the_end(media_apps={'movies': True, 'music': True}, write=True)
        for share in ('Media', 'Music'):
            part = self.written.split(f'[{share}]\n')[1].split('\n\n')[0]
            self.assertIn(f'   read only = no\n   follow symlinks = no\n   force user = {apps[0]}', part)
            self.assertIn(f'   force group = {apps[1]}', part)


if __name__ == '__main__':
    unittest.main()


class SambaTailnetStartTests(unittest.TestCase):
    """With "bind interfaces only", smbd started before tailscale0 has its address never
    listens on the tailnet until it is restarted, so Samba waits for it after a reboot."""

    def test_tailnet_mode_waits_for_the_address_and_never_fails_the_start(self):
        from modules import samba

        text = samba.storage_guard('/mnt/m', 'mnt-m.mount', 'tailnet', 'tailscaled.service')
        start = [line for line in text.splitlines() if line.startswith('ExecStartPre=')]
        self.assertEqual(len(start), 1)
        self.assertTrue(start[0].startswith('ExecStartPre=-/bin/sh -c '))  # "-": a failure is ignored too
        self.assertIn('tailscale0', start[0])
        self.assertTrue(start[0].rstrip("'").endswith('exit 0'))
        self.assertIn('$$i', start[0])  # systemd's own $ escaped

    def test_home_network_mode_does_not_wait_for_tailscale(self):
        from modules import samba

        self.assertNotIn('ExecStartPre', samba.storage_guard('/mnt/m', 'mnt-m.mount', 'lan', 'tailscaled.service'))
