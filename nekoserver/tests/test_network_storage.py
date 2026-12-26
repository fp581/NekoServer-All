"""Drives on a NAS over iSCSI: the connection step
(modules/network_storage.py) and what the drive step does with such a disk."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import host  # noqa: E402
from modules import network_storage as nas  # noqa: E402
from modules import storage  # noqa: E402

IQN = 'iqn.2013-03.com.wdc:ex4100:media'
BACKUP = 'iqn.2013-03.com.wdc:ex4100:backup'
PORTAL = '192.168.1.20:3260'


def done(code=0, out='', err=''):
    return mock.Mock(returncode=code, stdout=out, stderr=err)


# A target's saved record as `iscsiadm -m node -T … -p …` shows it, with setup's settings.
RECORD = 'node.name = x\n' + ''.join(f'{k} = {v}\n' for k, v in nas.KEPT.items())


def node_shown(argv):
    """True for the command that shows a target's saved record."""
    return argv[:3] == ['iscsiadm', '-m', 'node'] and '-o' not in argv and '--login' not in argv


class ConnectionTests(unittest.TestCase):
    def test_an_address_is_read_as_the_nas_portal(self):
        self.assertEqual(nas.portal_of('192.168.1.20'), PORTAL)
        self.assertEqual(nas.portal_of(' nas.home:3261 '), 'nas.home:3261')
        for odd in ('', '192.168.1.300', 'nas home', '1.2.3.4:0', '1.2.3.4:70000', 'a;b', '$(x)'):
            self.assertIsNone(nas.portal_of(odd), odd)

    def test_the_saved_choices_are_checked_before_anything_changes(self):
        import config_checks

        good = {'network_storage': {'wanted': True, 'portal': PORTAL, 'targets': [IQN]}}
        config_checks.validate(good, ['network_storage'])
        for bad in ({'wanted': 'yes'}, {'portal': 'nas home'}, {'targets': ['x; reboot']}, {'targets': IQN}):
            with self.assertRaises(RuntimeError, msg=str(bad)):
                config_checks.validate({'network_storage': bad}, ['network_storage'])

    def test_the_targets_the_nas_offers_are_listed(self):
        shown = f'{PORTAL},1 {IQN}\n{PORTAL},1 {BACKUP}\nnot a line\n{PORTAL},1 bad name\n'
        self.assertEqual(nas.discovered(PORTAL, run=lambda *a, **k: done(out=shown)), [(IQN, PORTAL), (BACKUP, PORTAL)])
        with self.assertRaisesRegex(RuntimeError, 'listed no iSCSI disks.*connection refused'):
            nas.discovered(PORTAL, run=lambda *a, **k: done(4, err='iscsiadm: connection refused'))

    def test_the_login_is_for_good_and_a_session_already_there_is_fine(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return done(nas.SESSION_EXISTS if '--login' in argv else 0, RECORD if node_shown(argv) else '')

        with mock.patch.object(nas, 'patient'):
            nas.log_in(IQN, PORTAL, run)
        node = ['iscsiadm', '-m', 'node', '-T', IQN, '-p', PORTAL]
        self.assertIn([*node, '-o', 'update', '-n', 'node.startup', '-v', 'automatic'], calls)
        self.assertEqual(calls[-1], [*node, '--login'])
        # Ten minutes before writes fail: two minutes is short enough to abort ext4's journal.
        self.assertIn([*node, '-o', 'update', '-n', 'node.session.timeo.replacement_timeout', '-v', '600'], calls)
        with tempfile.TemporaryDirectory() as d:
            for n, target in ((1, IQN), (2, BACKUP)):
                (Path(d) / f'session{n}').mkdir()
                (Path(d) / f'session{n}' / 'targetname').write_text(target + '\n')
                (Path(d) / f'session{n}' / 'recovery_tmo').write_text('120\n')
            block, links = Path(d) / 'block', Path(d) / 'by-path'
            (block / 'sdc' / 'device').mkdir(parents=True)
            (block / 'sdc' / 'device' / 'timeout').write_text('30\n')
            links.mkdir()
            (links / f'ip-{PORTAL}-iscsi-{IQN}-lun-1').symlink_to(block / 'sdc')
            nas.patient(IQN, d, block, links)
            self.assertEqual((block / 'sdc' / 'device' / 'timeout').read_text(), '120')
            self.assertEqual((Path(d) / 'session1' / 'recovery_tmo').read_text(), '600')
            self.assertEqual((Path(d) / 'session2' / 'recovery_tmo').read_text(), '120\n')
        refused = lambda argv, **k: done(  # noqa: E731
            24 if '--login' in argv else 0,
            RECORD if node_shown(argv) else '',
            err='iscsiadm: Login failed: authorization failure',
        )
        with self.assertRaisesRegex(RuntimeError, 'allowed on that target .*CHAP'), mock.patch.object(nas, 'patient'):
            nas.log_in(IQN, PORTAL, refused)
        # As iscsiadm says it for a wrong CHAP password: exit 24, a vague last line.
        vague = lambda argv, **k: done(  # noqa: E731
            24 if '--login' in argv else 0,
            RECORD if node_shown(argv) else 'Logging in to [iface: default, target: x]',
            err='iscsiadm: Could not log into all portals',
        )
        with self.assertRaisesRegex(RuntimeError, 'NAS refused the login'), mock.patch.object(nas, 'patient'):
            nas.log_in(IQN, PORTAL, vague)

    def test_disks_on_a_nas_wait_for_it_at_every_start(self):
        self.assertIn('KERNELS=="session[0-9]*"', nas.RULE)  # iSCSI disks only
        self.assertIn('ATTR{timeout}="120"', nas.RULE)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(nas, 'run_tool') as tool:
            rule = Path(d) / 'rule'
            nas.install_rule(rule)
            self.assertEqual(rule.read_text(), nas.RULE)
            tool.assert_called_once_with(['udevadm', 'control', '--reload'], 30)
            nas.install_rule(rule)
            self.assertEqual(tool.call_count, 1)

    def test_discovery_only_lists_and_never_rewrites_saved_records(self):
        """Discovery only lists targets: open-iscsi's plain discovery would rewrite each saved
        record from the defaults and take its CHAP login away at a repeat setup."""
        calls = []
        nas.discovered(PORTAL, run=lambda argv, **k: calls.append(argv) or done(out=f'{PORTAL},1 {IQN}\n'))
        self.assertEqual(calls[0][-2:], ['-o', 'nonpersistent'])

    def test_a_lost_chap_login_is_asked_again_or_stops_setup(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / IQN / '192.168.1.20,3260,1'
            folder.mkdir(parents=True)
            (folder / 'default').write_text('node.session.auth.authmethod = None\n')
            self.assertFalse(nas.chap_kept(IQN, PORTAL, (Path(d),)))
            nas.set_chap(IQN, PORTAL, 'neko', 'a-long-secret-1', roots=(Path(d),))
            self.assertTrue(nas.chap_kept(IQN, PORTAL, (Path(d),)))
        ctx = StepTests.Ctx({'network_storage': {'wanted': True, 'portal': PORTAL, 'targets': [IQN], 'chap': [IQN]}})
        with (
            mock.patch.object(nas, 'answers', return_value=True),
            mock.patch.object(nas, 'discovered', return_value=[(IQN, PORTAL)]),
            mock.patch.object(nas, 'install_rule'),
            mock.patch.object(nas, 'known_at'),
            mock.patch.object(nas, 'chap_kept', return_value=False),
            mock.patch.object(nas, 'log_in') as logged_in,
        ):
            with self.assertRaisesRegex(RuntimeError, 'CHAP login of .* is no longer in its iSCSI settings'):
                nas.connected(ctx, ctx.config['network_storage'], False)
            logged_in.assert_not_called()

    def test_a_target_the_nas_no_longer_offers_is_never_forgotten(self):
        """A saved target the NAS does not offer now stops setup instead of being dropped from the
        list."""
        with self.assertRaisesRegex(
            RuntimeError, f'does not offer {BACKUP} now.*Setup changed no drive and none of your files'
        ):
            nas.chosen_targets([(IQN, PORTAL)], [IQN, BACKUP], None, print)
        self.assertEqual(
            nas.chosen_targets([(IQN, PORTAL), (BACKUP, PORTAL)], [IQN, BACKUP], None, print), [IQN, BACKUP]
        )

    def test_a_setting_that_was_not_saved_stops_the_login(self):
        """Each saved setting is checked after it is written: a login that works must not hide one
        that was not saved."""
        failing = lambda argv, **k: done(13 if '-o' in argv else 0, err='iscsiadm: could not write record')  # noqa: E731
        with self.assertRaisesRegex(RuntimeError, 'could not save the setting'):
            nas.log_in(IQN, PORTAL, failing)
        stale = RECORD.replace('= 600', '= 120')
        quiet = lambda argv, **k: done(0, stale if node_shown(argv) else '')  # noqa: E731
        with self.assertRaisesRegex(RuntimeError, 'do not say what setup wrote .*replacement_timeout'):
            nas.log_in(IQN, PORTAL, quiet)

    def test_a_network_wait_that_could_not_be_switched_on_stops_setup(self):
        """A network wait that could not be switched on stops setup; it is never reported as in
        place."""
        with (
            mock.patch.object(nas, 'wait_online_unit', return_value='systemd-networkd-wait-online.service'),
            mock.patch.object(nas, 'run_tool', side_effect=lambda argv, *a: done(1 if argv[1] == 'enable' else 0)),
        ):
            with self.assertRaisesRegex(RuntimeError, 'could not switch .* on, so this server would not wait'):
                nas.wait_for_network(print)
        said = []
        with (
            mock.patch.object(nas, 'wait_online_unit', return_value='systemd-networkd-wait-online.service'),
            mock.patch.object(nas, 'run_tool', return_value=done()),
        ):
            nas.wait_for_network(said.append)
        self.assertIn('once the network is up', said[0])

    def test_a_target_listed_at_another_address_is_saved_at_the_one_given(self):
        # A target may list itself at another address (127.0.0.1), so a login at the address
        # typed would find "No records": its record is made at the address given.
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return done(21 if argv[-1] == PORTAL else 0)  # 21: no records

        nas.known_at(IQN, PORTAL, run)
        self.assertEqual(calls[-1], ['iscsiadm', '-m', 'node', '-T', IQN, '-p', PORTAL, '-o', 'new'])
        calls.clear()
        nas.known_at(IQN, PORTAL, lambda argv, **k: calls.append(argv) or done())
        self.assertEqual(len(calls), 1)  # already there

    def test_a_typo_to_does_the_nas_ask_for_a_login_is_asked_again_not_taken_as_no(self):
        answers = iter(['yse', 'y e s', 'YES', 'neko'])
        said = []
        with (
            mock.patch.object(nas, 'set_chap') as saved,
            mock.patch.object(nas.questions, 'shown', return_value=contextlib.nullcontext()),
        ):
            got = nas.asked_chap(IQN, PORTAL, lambda q: next(answers), said.append, lambda q: 'a-long-secret-1')
        self.assertTrue(got)
        self.assertEqual(said.count('Please type yes or no.'), 2)
        saved.assert_called_once()
        # Enter alone, and no, are no (the question says so).
        for answer in ('', 'no', ' N '):
            with mock.patch.object(nas.questions, 'shown', return_value=contextlib.nullcontext()):
                self.assertFalse(nas.asked_chap(IQN, PORTAL, lambda q: answer, said.append, None))

    def test_a_chap_password_is_written_in_the_targets_settings_never_on_a_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / IQN / '192.168.1.20,3260,1'
            folder.mkdir(parents=True)
            (folder / 'default').write_text('node.name = x\nnode.session.auth.authmethod = None\n')
            nas.set_chap(IQN, PORTAL, 'neko', 'a-long-secret-1', roots=(Path(d) / 'missing', Path(d)))
            record = folder / 'default'
            text = record.read_text()
            self.assertIn('node.session.auth.authmethod = CHAP', text)
            self.assertIn('node.session.auth.password = a-long-secret-1', text)
            self.assertNotIn('authmethod = None', text)
            self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
            # A record made by hand (`-o new`) has no third part in its name.
            (folder / 'default').unlink()
            folder.rmdir()
            plain = Path(d) / IQN / '192.168.1.20,3260'
            plain.mkdir()
            (plain / 'default').write_text('node.name = x\n')
            self.assertEqual(nas.node_record(IQN, PORTAL, (Path(d),)), plain / 'default')
            self.assertIsNone(nas.node_record(IQN, '192.168.1.2:3260', (Path(d),)))
            (plain / 'default').unlink()
            plain.rmdir()
            folder.mkdir()
            (folder / 'default').write_text('node.name = x\n')
            # The older layout: the portal entry is the file itself.
            (folder / 'default').unlink()
            folder.rmdir()
            folder.write_text('node.name = x\n')
            self.assertEqual(nas.node_record(IQN, PORTAL, (Path(d),)), folder)
            with self.assertRaisesRegex(RuntimeError, 'its iSCSI settings were not saved'):
                nas.set_chap(BACKUP, PORTAL, 'neko', 'a-long-secret-1', roots=(Path(d),))
        self.assertTrue(nas.chap_ok('neko', 'twelve-chars'))
        for user, password in (
            ('neko', 'short'),
            ('', 'twelve-chars'),
            ('ne ko ', 'twelve-chars'),
            ('n', 'has=equals12'),
        ):
            self.assertFalse(nas.chap_ok(user, password), (user, password))
        source = (ROOT / 'modules/network_storage.py').read_text()
        self.assertNotIn("'-v', password", source)

    def test_the_disks_are_found_by_their_stable_names(self):
        with tempfile.TemporaryDirectory() as d:
            by_path, dev = Path(d) / 'by-path', Path(d) / 'dev'
            by_path.mkdir()
            dev.mkdir()
            for disk in ('sdc', 'sdd', 'sda'):
                (dev / disk).touch()
            (by_path / f'ip-{PORTAL}-iscsi-{IQN}-lun-1').symlink_to(dev / 'sdc')
            (by_path / f'ip-{PORTAL}-iscsi-{BACKUP}-lun-0').symlink_to(dev / 'sdd')
            (by_path / 'pci-0000:00:17.0-ata-1').symlink_to(dev / 'sda')
            found = nas.disks_of(IQN, by_path)
            self.assertEqual([(f['lun'], Path(f['device']).name) for f in found], [(1, 'sdc')])
            self.assertEqual(nas.where('sdd', by_path), {'portal': PORTAL, 'iqn': BACKUP, 'lun': 0})
            self.assertIsNone(nas.where('sda', by_path))
            self.assertEqual(
                nas.format_command(found[0], IQN),
                f'sudo mkfs.ext4 -L neko-media1 {by_path}/ip-{PORTAL}-iscsi-{IQN}-lun-1',
            )
            # Two targets' LUNs get labels of their own, never the same one.
            self.assertIn('-L neko-backup1 ', nas.format_command(found[0], BACKUP))
        self.assertEqual(nas.disks_of(IQN, '/nonexistent'), [])

    def test_a_lun_is_described_by_size_filesystem_and_identity(self):
        disk = {'lun': 1, 'path': 'x', 'device': '/dev/sdc'}
        row = {'name': 'sdc', 'size': '1.8T', 'wwn': '0x6001405abc', 'children': [{'fstype': 'ext4', 'uuid': 'u-1'}]}
        self.assertEqual(nas.described(disk, row), 'LUN 1: /dev/sdc, 1.8T, ext4 (UUID u-1); identity 0x6001405abc')
        self.assertIn('empty: no filesystem yet', nas.described(disk, {'name': 'sdc', 'size': '1.8T'}))

    def test_a_lun_that_cannot_be_inspected_stops_setup_instead_of_passing_as_empty(self):
        # lsblk failing, an unreadable answer or no row must never make the LUN look "empty: no
        # filesystem yet", with the command that formats it.
        for shape, words in (
            (
                done(32, '', 'lsblk: /dev/sdc: not a block device'),
                'lsblk could not read /dev/sdc: lsblk: /dev/sdc: not a',
            ),
            (done(32, '', ''), 'lsblk could not read /dev/sdc: exit status 32'),
            (done(0, 'not json'), 'lsblk gave no readable answer for /dev/sdc'),
            (done(0, '[]'), 'lsblk gave no readable answer for /dev/sdc'),
            (done(0, '{"blockdevices": []}'), 'lsblk listed no disk at /dev/sdc'),
        ):
            with self.assertRaises(RuntimeError) as caught:
                nas.lsblk_row('/dev/sdc', run=lambda *args, **kw: shape)
            self.assertIn(words, str(caught.exception))
        row = nas.lsblk_row('/dev/sdc', run=lambda *args, **kw: done(0, '{"blockdevices": [{"name": "sdc"}]}'))
        self.assertEqual(row, {'name': 'sdc'})
        # Through the step's listing: the LUN is neither described nor counted as empty.
        logs = []
        disks = [{'lun': 1, 'device': '/dev/sdc', 'path': 'p'}]
        failed = RuntimeError('lsblk could not read /dev/sdc: exit status 32')
        ctx = mock.Mock(log=logs.append)
        with (
            mock.patch.object(nas, 'wait_for_disks', return_value=disks),
            mock.patch.object(nas, 'lsblk_row', side_effect=failed),
        ):
            with self.assertRaises(RuntimeError) as caught:
                nas.listed_disks(ctx, PORTAL, [IQN])
        self.assertEqual(
            str(caught.exception),
            'Setup could not read LUN 1, a disk of the NAS, so it cannot tell what is on it and stops here. Setup '
            'changed no drive and none of your files. Run setup again. The error: lsblk could not read /dev/sdc: exit '
            'status 32',
        )
        self.assertFalse(any('empty' in line for line in logs))
        # A row short of its name or size is still said without a "?" in it.
        said = nas.described(disks[0], {'fstype': 'ext4', 'uuid': 'u-1'})
        self.assertEqual(said, 'LUN 1: /dev/sdc, size unknown, ext4 (UUID u-1); identity no WWN reported')

    def test_the_initiator_name_is_read_or_made_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'initiatorname.iscsi'
            path.write_text('## comment\nInitiatorName=iqn.2004-10.com.ubuntu:01:abcdef\n')
            self.assertEqual(nas.initiator_name(path), 'iqn.2004-10.com.ubuntu:01:abcdef')
            path.unlink()
            made = nas.initiator_name(path, run=lambda *a, **k: done(out='iqn.2005-03.org.open-iscsi:1234abcd\n'))
            self.assertEqual(made, 'iqn.2005-03.org.open-iscsi:1234abcd')
            self.assertIn('InitiatorName=' + made, path.read_text())

    def test_the_name_the_nas_allows_is_kept_after_linux_is_installed_again(self):
        """A new Linux makes a new iSCSI name, which the NAS refuses: the old name is kept, also in
        the host backups."""
        ran = []

        def run(argv, **kwargs):
            ran.append(argv)
            return done()

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'initiatorname.iscsi'
            path.write_text('InitiatorName=iqn.2004-10.com.ubuntu:01:new\n')
            options, said = {}, []
            self.assertEqual(nas.kept_initiator(options, said.append, path, run), 'iqn.2004-10.com.ubuntu:01:new')
            self.assertEqual(options['initiator'], 'iqn.2004-10.com.ubuntu:01:new')
            self.assertEqual(ran, [])
            options = {'initiator': 'iqn.2004-10.com.ubuntu:01:laptop'}
            with mock.patch('host.current', return_value=mock.Mock(service=lambda name: name)):
                self.assertEqual(
                    nas.kept_initiator(options, said.append, path, run), 'iqn.2004-10.com.ubuntu:01:laptop'
                )
            self.assertEqual(path.read_text(), 'InitiatorName=iqn.2004-10.com.ubuntu:01:laptop\n')
            self.assertIn(['systemctl', 'restart', 'iscsid'], ran)
            self.assertIn('iSCSI name is the saved one again, which the NAS allows', said[-1])
        from modules import host_backup

        self.assertIn('/etc/iscsi/initiatorname.iscsi', host_backup.HOST_FILES)

    def test_the_wait_for_the_network_follows_the_network_manager(self):
        enabled = {'systemd-networkd.service'}

        def run(argv, **kwargs):
            return done(0 if argv[-1] in enabled else 1)

        self.assertEqual(nas.wait_online_unit(run), 'systemd-networkd-wait-online.service')
        enabled = {'NetworkManager.service'}
        self.assertEqual(nas.wait_online_unit(run), 'NetworkManager-wait-online.service')
        enabled = set()
        self.assertIsNone(nas.wait_online_unit(run))

    def test_each_linux_names_the_tools_and_the_login_service(self):
        self.assertEqual(host.Debian.service('iscsi-login'), 'open-iscsi.service')
        for family in (host.Arch, host.Fedora, host.Rhel, host.Suse):
            self.assertEqual(family.service('iscsi-login'), 'iscsi.service', family)
            self.assertEqual(family.service('iscsid'), 'iscsid.service')
        fedora = host.Fedora(lambda *a, **k: None, {})
        self.assertEqual(fedora.names('open-iscsi'), ['iscsi-initiator-utils'])
        for family in (host.Arch, host.Debian, host.Suse):
            self.assertEqual(family(lambda *a, **k: None, {}).names('open-iscsi'), ['open-iscsi'], family)


class StepTests(unittest.TestCase):
    """The step as setup runs it, every command stood in for."""

    class Ctx:
        apply = True

        def __init__(self, config):
            self.config, self.lines, self.saved = config, [], 0

        def log(self, line):
            self.lines.append(line)

        def persist_config(self):
            self.saved += 1

    def step(self, config, answers=(), rows=None, chap=None, log_in=None):
        ctx = self.Ctx(config)
        typed = iter(answers)
        logged_in = []
        rows = rows or {'sdc': {'name': 'sdc', 'size': '1.8T', 'fstype': 'ext4', 'uuid': 'u-1', 'wwn': '0x1'}}
        disks = {
            IQN: [{'lun': 1, 'device': '/dev/sdc', 'path': f'/dev/disk/by-path/ip-{PORTAL}-iscsi-{IQN}-lun-1'}],
            BACKUP: [{'lun': 0, 'device': '/dev/sdd', 'path': f'/dev/disk/by-path/ip-{PORTAL}-iscsi-{BACKUP}-lun-0'}],
        }
        with (
            mock.patch.object(nas.os, 'geteuid', return_value=0),
            mock.patch('sys.stdin.isatty', return_value=True),
            mock.patch('builtins.input', side_effect=lambda prompt='': next(typed)),
            mock.patch('getpass.getpass', side_effect=lambda prompt='': chap or ''),
            mock.patch.object(nas, 'install_tools'),
            mock.patch.object(nas, 'initiator_name', return_value='iqn.2004-10.com.ubuntu:01:laptop'),
            mock.patch.object(nas, 'answers', return_value=True),
            mock.patch.object(nas, 'nfs_answers', return_value=False),
            mock.patch.object(nas, 'discovered', return_value=[(IQN, PORTAL), (BACKUP, PORTAL)]),
            mock.patch.object(nas, 'log_in', side_effect=log_in or (lambda iqn, portal: logged_in.append(iqn))),
            mock.patch.object(nas, 'known_at'),
            mock.patch.object(nas, 'install_rule'),
            mock.patch.object(nas, 'set_chap') as chap_saved,
            mock.patch.object(nas, 'wait_for_disks', side_effect=lambda iqn: disks[iqn]),
            mock.patch.object(nas, 'lsblk_row', side_effect=lambda device: rows[Path(device).name]),
            mock.patch.object(nas, 'wait_online_unit', return_value='NetworkManager-wait-online.service'),
            mock.patch.object(nas, 'run_tool', return_value=done()) as tool,
            mock.patch.object(nas, 'chap_kept', return_value=True),
        ):
            result = nas.run(ctx)
        return ctx, result, logged_in, chap_saved, tool

    def test_a_chap_login_saved_by_0_46_0_is_noted_and_watched(self):
        """Settings that say nothing about CHAP: a target whose login is there is noted, so losing
        it later is noticed."""
        config = {'network_storage': {'wanted': True, 'portal': PORTAL, 'targets': [IQN, BACKUP]}}
        with mock.patch.object(nas, 'chap_kept', side_effect=lambda iqn, portal: iqn == IQN):
            ctx = self.Ctx(config)
            with (
                mock.patch.object(nas.os, 'geteuid', return_value=0),
                mock.patch('sys.stdin.isatty', return_value=False),
                mock.patch.object(nas, 'install_tools'),
                mock.patch.object(nas, 'kept_initiator', return_value='iqn.2004-10.com.ubuntu:01:laptop'),
                mock.patch.object(nas, 'answers', return_value=True),
                mock.patch.object(nas, 'discovered', return_value=[(IQN, PORTAL), (BACKUP, PORTAL)]),
                mock.patch.object(nas, 'log_in'),
                mock.patch.object(nas, 'known_at'),
                mock.patch.object(nas, 'install_rule'),
                mock.patch.object(nas, 'wait_online_unit', return_value='NetworkManager-wait-online.service'),
                mock.patch.object(nas, 'run_tool', return_value=done()),
                mock.patch.object(nas, 'listed_disks', return_value=[]),
            ):
                nas.run(ctx)
        self.assertEqual(config['network_storage']['chap'], [IQN])
        # Lost later: noticed, and with no one to type it, setup stops.
        again = self.Ctx(config)
        with mock.patch.object(nas, 'chap_kept', return_value=False), mock.patch.object(nas, 'known_at'):
            with self.assertRaisesRegex(RuntimeError, 'no longer in its iSCSI settings'):
                nas.logged_in(again, IQN, PORTAL, False, True, False)

    def test_a_backup_drive_alone_on_the_nas_gets_the_nas_check(self):
        from modules import server_os

        self.assertTrue(server_os.on_a_nas({'network_storage': {'wanted': True}, 'storage': {}}))
        self.assertFalse(server_os.on_a_nas({'storage': {'media_hdd': {'uuid': 'x'}}}))

    def test_the_backup_drive_on_the_nas_is_the_nas_disk_it_was(self):
        """The offline backup drive on the NAS is checked by its WWN, as the SSD and the HDD are."""
        from modules import photo_backup
        import native_runtime

        inventory = {'blockdevices': [
            {'name': 'sdc', 'type': 'disk', 'tran': 'iscsi', 'wwn': '0x6001', 'children': [
                {'name': 'sdc1', 'type': 'part', 'uuid': 'bk-11111', 'fstype': 'ext4'}]}
        ]}  # fmt: skip
        self.assertEqual(photo_backup.nas_identity(inventory, 'bk-11111'), '0x6001')
        self.assertIsNone(photo_backup.nas_identity(inventory, 'other'))
        photos = {}
        photo_backup.same_nas_disk(photos, '0x6001')  # noted the first time
        self.assertEqual(photos['external_backup_network']['wwn'], '0x6001')
        with self.assertRaisesRegex(RuntimeError, 'on another NAS disk than before'):
            photo_backup.same_nas_disk(photos, '0x6002')
        config = {'data_mount': '/srv/n', 'media_mount': '/mnt/m', 'storage': {}, 'photos': photos}
        self.assertEqual(native_runtime.storage_config(config)['backup_drive'], {'wwn': '0x6001'})

    def test_a_refused_login_asks_for_the_chap_login(self):
        """A saved target the NAS refuses asks for the CHAP login (after Linux is installed again,
        the login is no longer in iSCSI's settings)."""
        tries = []

        def log_in(iqn, portal):
            tries.append(iqn)
            if tries.count(iqn) == 1:
                raise nas.LoginRefused('Could not log in')

        config = {'network_storage': {'wanted': True, 'portal': PORTAL, 'targets': [IQN]}}
        ctx, _, _, chap_saved, _ = self.step(config, ['y', 'neko'], chap='a-long-password', log_in=log_in)
        self.assertEqual(tries, [IQN, IQN])
        self.assertEqual(config['network_storage']['chap'], [IQN])
        self.assertIn(f'The NAS refused the login to {IQN}.', ctx.lines)

    def test_without_a_network_manager_to_wait_for_it_is_refused_before_connecting(self):
        """Without a network service to wait for, the NAS is refused: its drives would go missing
        after each restart."""
        ctx = self.Ctx({'network_storage': {'wanted': True, 'portal': PORTAL}})
        with (
            mock.patch.object(nas.os, 'geteuid', return_value=0),
            mock.patch('sys.stdin.isatty', return_value=False),
            mock.patch.object(nas, 'install_tools'),
            mock.patch.object(nas, 'wait_online_unit', return_value=None),
            mock.patch.object(nas, 'connected') as connected,
        ):
            with self.assertRaisesRegex(
                RuntimeError, 'cannot wait for the network.*did not open the drives on the NAS'
            ):
                nas.run(ctx)
        connected.assert_not_called()

    def test_switched_off_it_does_nothing(self):
        ctx = self.Ctx({})
        self.assertIsNone(nas.run(ctx))
        self.assertIn('not used', ctx.lines[0])

    def test_the_first_run_asks_the_address_the_targets_and_chap_then_logs_in(self):
        rows = {
            'sdc': {'name': 'sdc', 'size': '1.8T', 'fstype': 'ext4', 'uuid': 'u-1', 'wwn': '0x1'},
            'sdd': {'name': 'sdd', 'size': '931G', 'wwn': '0x2'},
        }
        config = {'network_storage': {'wanted': True}}
        ctx, result, logged_in, chap_saved, tool = self.step(
            config, ['192.168.1.20', '1,2', 'y', 'neko', 'n'], rows, chap='a-long-secret-1'
        )
        self.assertEqual(
            config['network_storage'],
            {
                'wanted': True,
                'kind': 'iscsi',  # what the NAS offers at its address
                'portal': PORTAL,
                'targets': [IQN, BACKUP],
                'chap': [IQN],
                'initiator': 'iqn.2004-10.com.ubuntu:01:laptop',
            },
        )
        self.assertEqual(logged_in, [IQN, BACKUP])
        chap_saved.assert_called_once_with(IQN, PORTAL, 'neko', 'a-long-secret-1', run=mock.ANY)
        self.assertGreaterEqual(ctx.saved, 1)
        said = '\n'.join(ctx.lines)
        self.assertIn('iqn.2004-10.com.ubuntu:01:laptop', said)  # to allow on the NAS
        self.assertIn('LUN 1: /dev/sdc, 1.8T, ext4 (UUID u-1)', said)
        self.assertIn('one box', said)
        self.assertNotIn('a-long-secret-1', said)
        tool.assert_any_call(['systemctl', 'enable', 'NetworkManager-wait-online.service'], 60)
        # The empty LUN: never formatted, its command given.
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn(
            f'sudo mkfs.ext4 -L neko-backup0 /dev/disk/by-path/ip-{PORTAL}-iscsi-{BACKUP}-lun-0', result['reason']
        )
        self.assertIn('never formats', result['reason'])

    def test_a_later_run_uses_what_was_saved_and_asks_nothing(self):
        config = {'network_storage': {'wanted': True, 'portal': PORTAL, 'targets': [IQN]}}
        ctx, result, logged_in, chap_saved, _ = self.step(config)
        self.assertIsNone(result)
        self.assertEqual(logged_in, [IQN])
        chap_saved.assert_not_called()

    def test_an_address_that_does_not_answer_stops_with_what_to_check(self):
        ctx = self.Ctx({'network_storage': {'wanted': True, 'portal': PORTAL}})
        with (
            mock.patch.object(nas.os, 'geteuid', return_value=0),
            mock.patch.object(nas, 'install_tools'),
            mock.patch.object(nas, 'initiator_name', return_value='iqn.2004-10.com.ubuntu:01:laptop'),
            mock.patch.object(nas, 'answers', return_value=False),
            mock.patch.object(nas, 'wait_for_network'),
        ):
            with self.assertRaisesRegex(RuntimeError, 'Nothing answers at 192.168.1.20:3260. Check that the NAS is on'):
                nas.run(ctx)


class DriveStepTests(unittest.TestCase):
    """The drive step with a disk on the NAS."""

    INVENTORY = {
        'blockdevices': [
            {'name': 'sda', 'type': 'disk', 'tran': 'sata', 'children': [{'name': 'sda1', 'type': 'part', 'fstype': 'ext4', 'uuid': 'os-1', 'mountpoints': ['/']}]},
            {'name': 'sdb', 'type': 'disk', 'tran': 'usb', 'size': '232.9G', 'children': [{'name': 'sdb1', 'type': 'part', 'fstype': 'ext4', 'uuid': 'ssd-1', 'size': '232.9G'}]},
            {'name': 'sdc', 'type': 'disk', 'tran': 'iscsi', 'wwn': '0x6001405abc', 'size': '1.8T', 'fstype': 'ext4', 'uuid': 'nas-1'},
        ]
    }  # fmt: skip

    def setUp(self):
        # The disk Linux runs from, the same on every machine these tests run on: ext4 and
        # full, so it is in the list and cannot be chosen (tests/test_drive_table.py has
        # the one with room).
        for name, value in (('system_filesystem', ('root-fs-0001', 'ext4')), ('system_free_gb', 0)):
            patch = mock.patch.object(storage, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_nas_disk_is_known_as_one_with_its_identity(self):
        found = {v['uuid']: v for v in storage.discover_filesystems(self.INVENTORY, sub_uuid=lambda n: None)}
        self.assertTrue(found['nas-1']['network'])
        self.assertEqual(found['nas-1']['wwn'], '0x6001405abc')
        self.assertFalse(found['ssd-1']['network'])
        # The list of everything connected says what it is and which NAS disk.
        import drive_table

        table = drive_table.rows(self.INVENTORY, {}, list(found.values()))
        row = next(row for row in table if row['uuid'] == 'nas-1')
        self.assertEqual(drive_table.words(row), '1.8 TB network disk (iSCSI)')
        self.assertIn('the NAS disk 0x6001405abc', drive_table.inside(row))
        record = {}
        storage.new_drive(record, found['nas-1'])
        self.assertEqual(record['network'], {'transport': 'iscsi', 'wwn': '0x6001405abc'})
        self.assertEqual(
            storage.network_uuids({'storage': {'media_hdd': record, 'data_ssd': {'uuid': 'ssd-1'}}}), {'nas-1'}
        )

    def test_the_apps_ssd_is_never_a_nas_disk(self):
        nas_disk = {'name': 'sdc', 'network': True}
        with self.assertRaisesRegex(RuntimeError, 'apps drive must be connected to this server'):
            storage.local_ssd('data_ssd', nas_disk)
        self.assertIs(storage.local_ssd('media_hdd', nas_disk), nas_disk)

    def test_the_ssd_question_never_offers_a_nas_disk(self):
        # The NAS disks are never offered for the SSD, so none is refused once picked.
        import drive_table

        items = storage.discover_filesystems(self.INVENTORY, sub_uuid=lambda n: None)
        config = {'data_mount': '/srv/x', 'media_mount': '/mnt/m'}
        table = drive_table.rows(self.INVENTORY, config, items)

        def can_be(key):
            return [row['uuid'] for row in drive_table.usable(table, key, config)]

        self.assertEqual((can_be('data_ssd'), can_be('media_hdd')), (['ssd-1'], ['ssd-1', 'nas-1']))
        nas = next(row for row in table if row['uuid'] == 'nas-1')
        self.assertIn('the apps drive must be connected to this server', drive_table.verdict(nas, 'data_ssd', config))
        # With the only local drive taken, nothing is left for the SSD: said, not asked.
        taken = {**config, 'storage': {'media_hdd': {'uuid': 'ssd-1'}}}
        with self.assertRaisesRegex(RuntimeError, 'it is on the NAS, and the apps drive must be'):
            storage.choose_new(taken, table, 'data_ssd', None, None)

    def test_a_saved_nas_disk_must_be_the_same_one(self):
        record = {'uuid': 'nas-1', 'network': {'transport': 'iscsi', 'wwn': '0xaaa'}}
        with self.assertRaisesRegex(RuntimeError, 'another NAS disk than before'):
            storage.same_nas_disk(record, {'network': True, 'wwn': '0xbbb'}, 'the media and backups drive')
        storage.same_nas_disk(record, {'network': True, 'wwn': '0xaaa'}, 'the media and backups drive')
        old = {'uuid': 'nas-1'}  # a record from an older setup, with no network part
        storage.same_nas_disk(old, {'network': True, 'wwn': '0xaaa'}, 'the media and backups drive')
        self.assertEqual(old['network'], {'transport': 'iscsi', 'wwn': '0xaaa'})
        storage.same_nas_disk(old, {'network': False}, 'the media and backups drive')
        self.assertNotIn('network', old)

    def test_the_nas_check_is_never_killed_by_a_limit_of_its_own(self):
        """Each resume job the NAS check runs may take hours, so the check has no time limit."""
        from modules import server_os

        unit = server_os.nas_watch_units('/x/nekoserver-runtime')[server_os.NAS_WATCH]
        self.assertIn('TimeoutStartSec=infinity\n', unit)

    def test_a_nas_disk_that_shows_no_wwn_is_refused_as_the_runtime_refuses_it(self):
        """A NAS disk with no WWN is refused by setup, as the runtime refuses it at every start."""
        from modules import photo_backup

        for record in ({'uuid': 'nas-1', 'network': {'transport': 'iscsi', 'wwn': '0xaaa'}}, {'uuid': 'nas-1'}):
            with self.assertRaisesRegex(
                RuntimeError, 'The media and backups drive is on a NAS disk without an identifier of its own'
            ):
                storage.same_nas_disk(record, {'network': True, 'wwn': ''}, 'the media and backups drive')
        for photos in ({'external_backup_network': {'wwn': '0x6001'}}, {}):
            with self.assertRaisesRegex(RuntimeError, 'without an identifier of its own'):
                photo_backup.same_nas_disk(photos, '')

    def test_a_nas_disk_is_mounted_once_the_network_and_the_login_are_up(self):
        with mock.patch.object(storage, 'login_unit', return_value='open-iscsi.service'):
            line = storage.fstab_line('nas-1', 'ext4', '/mnt/nekoserver-media', network=True)
            self.assertEqual(
                line,
                'UUID=nas-1 /mnt/nekoserver-media ext4 defaults,nofail,x-systemd.device-timeout=90s,_netdev,'
                'x-systemd.requires=open-iscsi.service,errors=remount-ro 0 2',
            )
            # Btrfs and XFS have no errors= option: the rest is the same.
            self.assertNotIn('errors=', storage.fstab_line('nas-1', 'xfs', '/mnt/m', network=True))
            self.assertTrue(storage.own_line(line.split()))
            local = storage.fstab_line('nas-1', 'ext4', '/mnt/nekoserver-media', network=False)
            self.assertNotIn('_netdev', local)
            # A drive that moved to the NAS: NekoServer's own line is brought up to date.
            self.assertEqual(storage.existing_line([local], 'nas-1', '/mnt/nekoserver-media', line), 0)
            with tempfile.TemporaryDirectory() as d:
                fstab = Path(d) / 'fstab'
                fstab.write_text(local + '\n')
                spec = [('media_hdd', 'nas-1', 'ext4', '/mnt/nekoserver-media', None)]
                self.assertTrue(storage.install_fstab(spec, fstab, network={'nas-1'}))
                self.assertEqual(fstab.read_text(), line + '\n')
                self.assertFalse(storage.install_fstab(spec, fstab, network={'nas-1'}))
        # Someone else's line for the drive still stops setup.
        theirs = 'UUID=nas-1 /mnt/nekoserver-media ext4 defaults,_netdev 0 0'
        with self.assertRaisesRegex(RuntimeError, 'which NekoServer did not write'):
            storage.existing_line([theirs], 'nas-1', '/mnt/nekoserver-media', local)

    def test_a_btrfs_nas_drive_pinned_to_its_subvolume_keeps_its_network_options(self):
        """Pinning a btrfs drive to its default subvolume keeps the NAS options, so the drive is
        mounted only after the network and the login."""
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/mnt/nekoserver-media',
            'storage': {
                'data_ssd': {'uuid': 'ssd-11111', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'nas-11111', 'fstype': 'btrfs', 'network': {'transport': 'iscsi'}},
            },
        }
        context = mock.Mock(config=config, log=lambda line: None)
        with tempfile.TemporaryDirectory() as d:
            fstab = Path(d) / 'fstab'
            fstab.write_text('')
            found = {'/srv/nekoserver': None, '/mnt/nekoserver-media': '/@media'}
            with (
                mock.patch.object(storage, 'call'),
                mock.patch.object(storage, 'mount_and_check', side_effect=lambda u, t, *a: found[t]),
                mock.patch.object(storage, 'raid_note', return_value=None),
                mock.patch.object(storage, 'save_storage'),
            ):
                storage.mount_all(context, storage.mount_specs(config), fstab)
            media = next(line for line in fstab.read_text().splitlines() if 'nas-11111' in line)
        self.assertIn('subvol=/@media', media)
        self.assertIn('_netdev', media)

    def test_a_drive_is_found_on_the_nas_from_its_uuid(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'by-uuid').mkdir()
            block = root / 'class'
            (block / 'sdc' / 'sdc1').mkdir(parents=True)
            (block / 'sdc' / 'sdc1' / 'partition').write_text('1\n')
            links = root / 'links'
            links.mkdir()
            os.symlink(block / 'sdc' / 'sdc1', links / 'sdc1')
            (root / 'by-uuid' / 'u-1').symlink_to(root / 'dev-sdc1')
            (root / 'dev-sdc1').touch()
            with mock.patch.object(storage, 'BY_UUID', str(root / 'by-uuid') + '/'):
                # The name the UUID link leads to, found under /sys/class/block.
                os.symlink(block / 'sdc' / 'sdc1', block / 'dev-sdc1')
                self.assertEqual(storage.disk_of('u-1', block), 'sdc')
                self.assertIsNone(storage.disk_of('missing', block))


class SetupWindowTests(unittest.TestCase):
    def test_the_first_screen_offers_the_nas_switch_off_by_default(self):
        import explanations
        import wizard

        extra = next(e for e in explanations.EXTRAS if e['id'] == 'network_storage')
        self.assertFalse(explanations.extra_state({}, extra))
        self.assertIn('open-iscsi', extra['installs'])
        self.assertIn('never formats', extra['explanation'])
        self.assertIn('network_storage', wizard.STEPS)
        self.assertIn('network_storage', storage.DEPENDENCIES)  # before the drive step
        config = json.loads((ROOT / 'config.json').read_text())
        self.assertIs(config['network_storage']['wanted'], False)


if __name__ == '__main__':
    unittest.main()


class ReadOnlyCheckTests(unittest.TestCase):
    """The recovery menu's "Check or repair a drive", every command stood in. A check and a repair
    are two actions with two approvals."""

    def setUp(self):
        import recovery_wizard

        self.wizard = recovery_wizard
        self.calls, self.said = [], []
        self.config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/mnt/nekoserver-media',
            'storage': {
                'data_ssd': {'uuid': 'ssd-0001', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'nas-0001', 'fstype': 'ext4'},
            },
        }
        self.writable = {'/srv/nekoserver': True, '/mnt/nekoserver-media': False}
        self.errors = {}
        self.codes = {}
        self.busy = None
        self.lock = contextlib.nullcontext()
        self.mounted = 'nas-0001'  # the drive findmnt finds at the folder
        self.kind = 'ext4'  # how findmnt says it is formatted
        self.still_at = ''  # where findmnt finds the drive mounted after the unmount

    def run_(self, argv, **kwargs):
        if argv[:2] == ['systemctl', 'list-unit-files']:
            # No timer is on here, and the question changes nothing, so it is left out of
            # the order (test_recovery_sections has the timers).
            return mock.Mock(returncode=0, stdout='', stderr='')
        if argv[0] == 'findmnt' and 'TARGET,FSTYPE' in argv:
            # The drive is connected only here and holds no other drive (test_recovery_sections
            # has the drives connected twice); left out of the order like the timers.
            return mock.Mock(returncode=0, stdout='', stderr='')
        self.calls.append(argv)
        if argv[0] == 'systemctl' and argv[1] == 'start' and argv[2].endswith('.mount'):
            self.writable['/mnt/nekoserver-media'] = True  # mounted again, repaired
        out = 'mnt-nekoserver\\x2dmedia.mount\n' if argv[0] == 'systemd-escape' else 'clean\n'
        if argv[0] == 'findmnt' and '-S' in argv:
            out = self.still_at  # is the drive still mounted anywhere?
        elif argv[0] == 'findmnt':
            media = argv[-1] == '/mnt/nekoserver-media'
            out = f'/dev/sdb1 {self.kind} {self.mounted}\n' if media else '/dev/sda2 ext4 ssd-0001\n'
        return mock.Mock(returncode=self.codes.get(argv[0], 0), stdout=out, stderr='')

    def order(self):
        """The commands run, in order (systemctl with what it did)."""
        return [c[0] if c[0] != 'systemctl' else c[0] + ' ' + c[1] for c in self.calls]

    def check(self, answers, action='check'):
        typed = iter(answers)
        with (
            mock.patch.object(self.wizard.os.path, 'ismount', return_value=True),
            mock.patch.object(self.wizard, 'is_mount_point', return_value=True),
            mock.patch.object(
                self.wizard, 'start_apps', side_effect=lambda run, out, config: self.calls.append(['apps'])
            ),
            mock.patch.object(self.wizard, 'repair_blocked', side_effect=lambda c, r: self.busy),
        ):
            self.wizard.check_read_only(
                self.config,
                lambda q='': next(typed),
                self.said.append,
                self.run_,
                lambda f: self.writable[str(f)],
                lambda f: self.errors.get(str(f), 0),
                hold=lambda lock: self.lock,
                action=action,
            )

    WORK = ['findmnt', 'systemctl stop', 'umount', 'findmnt', 'e2fsck', 'systemd-escape', 'systemctl start', 'apps']

    def test_a_check_only_looks_and_the_apps_are_started_again_in_that_order(self):
        """The menu's "Run a check" is its own action. It opens the drive read-only (e2fsck -n), so nothing on
        the drive changes, and it asks once, before anything is stopped."""
        self.check(['yes'])
        self.assertEqual(self.order(), self.WORK)
        self.assertEqual(self.calls[2], ['umount', '/mnt/nekoserver-media'])  # never -f or -l
        self.assertEqual(self.calls[4], ['e2fsck', '-f', '-n', '/dev/disk/by-uuid/nas-0001'])
        self.assertNotIn('-p', self.calls[4])
        self.assertIn('the check found no damage', self.said[-1])

    def test_a_repair_is_its_own_action_approved_by_the_drives_name(self):
        """The repair is not what a "yes" to the check leads to. It is chosen by itself, warned
        about, and approved by typing the drive's name."""
        self.check(['sdb1'], action='repair')
        self.assertEqual(self.order(), self.WORK)
        self.assertEqual(self.calls[4], ['e2fsck', '-f', '-p', '/dev/disk/by-uuid/nas-0001'])
        self.assertIn('is repaired, connected again and takes new files', self.said[-1])
        said = '\n'.join(self.said)
        self.assertIn('It can NOT be undone', said)
        self.assertIn('copy anything on this drive that you can\'t lose', said)
        # A repair can lose files, and the words say so.
        self.assertNotIn('only what is broken', said)

    def test_an_e2fsck_that_fails_hangs_or_asks_is_said_in_plain_words(self):
        """e2fsck run through stand-in programs: one that cannot work on the drive (exit 8, "Bad
        magic number in super-block"), one that hangs, and one that asks a question. Each ends
        in plain words, never in a false "found problems", a Python timeout or a question nobody
        sees."""
        device = '/dev/disk/by-uuid/nas-0001'
        seen = []

        def failing(argv, **kwargs):
            seen.append(kwargs)
            return mock.Mock(returncode=8, stdout='e2fsck: Bad magic number in super-block\n', stderr='')

        with self.assertRaises(RuntimeError) as failed:
            self.wizard.repaired(device, self.said.append, failing)
        self.assertIn('could not work on the drive at all (exit 8', str(failed.exception))
        self.assertNotIn('does not fix without asking', str(failed.exception))
        self.assertIs(seen[0].get('stdin'), subprocess.DEVNULL, 'no question waits unseen for an answer')

        def hanging(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])

        for step in (self.wizard.looked_at, self.wizard.repaired):
            with self.subTest(step=step.__name__), self.assertRaises(RuntimeError) as hung:
                step(device, self.said.append, hanging)
            self.assertIn('did not finish within 6 hours', str(hung.exception))
            self.assertIn('The apps stay stopped', str(hung.exception))
            self.assertNotIn('timed out after', str(hung.exception))

    def test_enter_alone_or_a_yes_never_approves_a_repair(self):
        for typed in ('', 'yes', 'y', 'sdb', '/dev/sdb1 x'):
            with self.subTest(typed=typed):
                self.calls.clear()
                self.check([typed], action='repair')
                self.assertEqual(self.order(), ['findmnt'])  # looked at only: nothing stopped, unmounted or run
                self.assertIn('Nothing was changed', self.said[-1])

    def test_the_exact_drive_and_what_stops_are_said_before_the_question(self):
        """Before the one question: the device, where it is mounted, how it is formatted, what it
        holds, and that every app stops and for how long."""
        asked = []

        def prompt(question=''):
            asked.append(len(self.said))
            return 'no'

        with (
            mock.patch.object(self.wizard.os.path, 'ismount', return_value=True),
            mock.patch.object(self.wizard, 'is_mount_point', return_value=True),
            mock.patch.object(self.wizard, 'repair_blocked', return_value=None),
        ):
            self.wizard.check_read_only(
                self.config,
                prompt,
                self.said.append,
                self.run_,
                lambda f: self.writable[str(f)],
                lambda f: 3 if str(f) == '/mnt/nekoserver-media' else 0,
                hold=lambda lock: self.lock,
            )
        before = '\n'.join(self.said[: asked[0]])
        for words in (
            'the media drive',
            '/dev/sdb1 (identity nas-0001)',
            '/mnt/nekoserver-media (formatted as ext4)',
            'movies, shows and music',
            'does NOT take new files',
            'Linux counted 3 errors on it',
            'EVERY app is stopped',
            'an hour or more',
        ):
            self.assertIn(words, before)
        self.assertEqual(self.order(), ['findmnt'])

    def test_a_drive_still_mounted_somewhere_is_never_checked_or_repaired(self):
        """No check or repair of a mounted filesystem. A drive the unmount left mounted at another
        folder is refused, and the apps are not started onto it."""
        for action, typed in (('check', 'yes'), ('repair', 'sdb1')):
            with self.subTest(action=action):
                self.calls.clear()
                self.still_at = '/srv/other-folder\n'
                with self.assertRaisesRegex(RuntimeError, 'still open at /srv/other-folder, so it was NOT checked'):
                    self.check([typed], action=action)
                self.assertNotIn('e2fsck', self.order())
                self.assertNotIn('apps', self.order())

    def test_a_network_share_is_never_checked_or_repaired_from_this_pc(self):
        """A share's filesystem is the NAS's own. Whatever the settings say, what is mounted there
        decides: nothing is asked, stopped or run."""
        for kind in ('nfs4', 'cifs'):
            for action in ('check', 'repair'):
                with self.subTest(kind=kind, action=action):
                    self.calls.clear()
                    self.kind = kind
                    self.check([], action=action)
                    self.assertEqual(self.order(), ['findmnt'])
                    said = '\n'.join(self.said)
                    self.assertIn('never checks or repairs a shared folder from this server', said)
                    self.assertIn('Nothing was changed', self.said[-1])

    def test_a_check_that_finds_damage_changes_nothing_and_keeps_the_apps_stopped(self):
        """After a check that found damage, the writers are not started onto the drive; the drive
        is connected again so that files can be copied off before a repair."""
        self.codes['e2fsck'] = 4  # e2fsck -n: errors found, left as they are
        self.check(['yes'])
        self.assertEqual(self.order(), self.WORK[:-1])  # everything but the apps
        said = '\n'.join(self.said)
        self.assertIn('The check found damage on /dev/sdb1. Nothing on the drive was changed.', said)
        self.assertIn('The apps stay stopped', said)
        self.assertIn('choose "Repair a drive"', said)

    def test_a_check_that_could_not_run_is_not_called_a_clean_drive(self):
        self.codes['e2fsck'] = 8
        with self.assertRaisesRegex(RuntimeError, 'the check could not be done'):
            self.check(['yes'])
        self.assertNotIn('apps', self.order())

    def test_a_drive_formatted_otherwise_gets_its_own_tools_command(self):
        """Not ext4: said before the question; with a yes the apps are stopped and the drive
        disconnected for its own tool, as before, with the command for this action."""
        self.config['storage']['media_hdd']['fstype'] = self.kind = 'xfs'
        for action, typed, command in (('check', 'yes', 'xfs_repair -n'), ('repair', 'sdb1', 'xfs_repair /dev')):
            with self.subTest(action=action):
                self.calls.clear()
                with self.assertRaisesRegex(RuntimeError, 'sudo ' + command):
                    self.check([typed], action=action)
                self.assertIn(
                    'only drives formatted as ext4 itself. This one is formatted as xfs.', '\n'.join(self.said)
                )
                self.assertEqual(self.order(), ['findmnt', 'systemctl stop', 'umount', 'findmnt'])

    def test_a_repair_cut_off_or_on_another_drive_is_never_called_a_success(self):
        """An e2fsck that was killed (a negative code) is never taken as a repair, and the drive
        mounted at the folder must be the one the settings name."""
        self.codes['e2fsck'] = -9
        with self.assertRaisesRegex(RuntimeError, r'the repair program \(e2fsck\) was stopped before it finished'):
            self.check(['sdb1'], action='repair')
        self.assertNotIn(['apps'], self.calls)
        self.calls.clear()
        self.codes.clear()
        self.mounted = 'other-0001'
        with self.assertRaisesRegex(RuntimeError, 'holds another drive than the settings name'):
            self.check(['y'])
        self.assertEqual([c[0] for c in self.calls], ['findmnt'])  # nothing stopped or unmounted

    def test_a_drive_with_no_identity_in_the_settings_says_what_to_do(self):
        """A drive record with no UUID in the settings stops the check with what to do next."""
        found = ('/dev/sdb1', 'ext4', 'abcd-1234-ef')
        with self.assertRaises(RuntimeError) as said:
            self.wizard.named_drive('the media drive', '/mnt/nekoserver-media', {'fstype': 'ext4'}, found)
        text = str(said.exception)
        self.assertIn('the media drive has no drive identity in the settings', text)
        self.assertIn('Nothing was changed', text)
        self.assertIn('lsblk -f', text)
        self.assertIn('"uuid"', text)

    def test_nothing_is_done_without_a_yes_or_when_every_drive_writes(self):
        self.check(['n'])
        self.assertEqual(self.order(), ['findmnt'])  # the drive was looked at, nothing more
        self.assertIn('Nothing was changed', self.said[-1])
        self.calls.clear()
        self.writable['/mnt/nekoserver-media'] = True
        self.check([])
        self.assertEqual(self.calls, [])
        self.assertIn('nothing to check', self.said[-1])
        self.check([], action='repair')
        self.assertEqual(self.calls, [])
        self.assertIn('nothing to repair', self.said[-1])

    def test_nothing_is_touched_while_another_operation_is_at_work(self):
        """Nothing is stopped or unmounted while a move, an upgrade, an update or a backup is at
        work."""
        self.lock = None  # a drive move or an upgrade holds the operation lock
        self.check([])
        self.assertEqual(self.calls, [])
        self.assertIn('a drive move or an upgrade)', self.said[-1])
        self.lock = contextlib.nullcontext()
        self.busy = 'A NekoServer task is running (nekoserver-photo-backup.service)'
        self.check(['y'])
        self.assertEqual(self.order(), ['findmnt'])
        self.assertIn('photo-backup.service). Choose this again once it has finished', self.said[-1])

    def test_a_job_at_work_or_an_unfinished_update_blocks_the_repair(self):
        listed = 'nekoserver-photo-backup.service loaded activating start\nnekoserver-nas-watch.service loaded activating x\n'
        run = lambda argv, **k: mock.Mock(returncode=0, stdout=listed)  # noqa: E731
        # An SSD that is not there, never the real /srv/nekoserver of the PC the tests run on.
        self.config = {**self.config, 'data_mount': '/nonexistent/srv'}
        with mock.patch('upgrade.nothing_at_work', return_value=None):
            self.assertEqual(
                self.wizard.repair_blocked(self.config, run),
                'A NekoServer task is running (nekoserver-photo-backup.service)',
            )
            quiet = lambda argv, **k: mock.Mock(
                returncode=0, stdout='nekoserver-nas-watch.service loaded activating x\n'
            )  # noqa: E731
            self.assertIsNone(self.wizard.repair_blocked(self.config, quiet))
        with mock.patch('upgrade.nothing_at_work', return_value='An app update is not finished yet'):
            self.assertEqual(self.wizard.repair_blocked(self.config, run), 'An app update is not finished yet')

    def test_the_menu_holding_setups_lock_itself_is_not_a_running_setup(self):
        """install.sh takes setup's lock before it starts the menu. The lock this process holds
        itself is left out, so the check does not answer "Setup is running"; one held by another
        process still counts."""
        import fcntl
        import subprocess

        def quiet(argv, **kwargs):
            return mock.Mock(returncode=0, stdout='')

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock = root / 'setup.lock'
            config = {**self.config, 'data_mount': str(root)}
            with (
                mock.patch.dict(self.wizard.SHARED, {'setup_lock': str(lock)}),
                mock.patch('upgrade.SETUP_LOCK', lock),
                mock.patch('upgrade.JOURNAL', root / 'no-upgrade.json'),
                mock.patch('upgrade.MAINTENANCE_JOURNAL', root / 'no-update.json'),
                mock.patch('upgrade.MIGRATE_JOURNAL', root / 'no-move.json'),
            ):
                with open(lock, 'a') as ours:
                    fcntl.flock(ours, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertTrue(self.wizard.setup_lock_is_ours())
                    self.assertIsNone(self.wizard.repair_blocked(config, quiet))
                self.assertFalse(self.wizard.setup_lock_is_ours())
                code = (
                    'import fcntl, sys, time; held = open(sys.argv[1], "a"); fcntl.flock(held, fcntl.LOCK_EX); '
                    'print("held", flush=True); time.sleep(60)'
                )
                other = subprocess.Popen([sys.executable, '-c', code, str(lock)], stdout=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(other.stdout.readline().strip(), 'held')
                    self.assertEqual(
                        self.wizard.repair_blocked(config, quiet), 'Setup (sudo bash install.sh) is running'
                    )
                finally:
                    other.kill()
                    other.wait()

    def test_with_only_the_backup_drive_on_the_nas_the_apps_are_started_here(self):
        """With no drive of its own on the NAS, the NAS check is not started: the apps are started
        here, so they never stay stopped."""
        ran, said = [], []
        with mock.patch.object(self.wizard.Path, 'is_file', return_value=True):
            self.wizard.start_apps(
                lambda argv, **k: ran.append(argv) or mock.Mock(returncode=0), said.append, {'storage': {}}
            )
        self.assertNotIn(['systemctl', 'start', self.wizard.NAS_WATCH], ran)
        self.assertIn(['systemctl', 'start', 'docker.service'], ran)
        self.assertEqual(said[-1], 'The apps are started again.')

    def test_a_test_write_that_waits_for_the_nas_stops_the_check(self):
        """With the NAS away, the check's test write gives up after its time limit instead of
        freezing the menu."""
        import threading

        never = threading.Event()
        with mock.patch.object(self.wizard, 'test_write', side_effect=lambda folder: never.wait(5)):
            with self.assertRaisesRegex(RuntimeError, 'is still waiting after 0.1 s'):
                self.wizard.takes_writes('/mnt/x', wait=0.1)
        with mock.patch.object(self.wizard, 'test_write', return_value=True):
            self.assertTrue(self.wizard.takes_writes('/mnt/x'))

    def test_the_apps_started_again_through_the_nas_check_are_said_as_they_are(self):
        """The words "started again" are said only when the NAS check let the apps start."""
        said, ran = [], []
        with tempfile.TemporaryDirectory() as d:
            state, lock = Path(d) / 'state.json', Path(d) / 'lock'

            def run(argv, **k):
                ran.append(argv)
                return mock.Mock(returncode=1)  # the check refused (a drive check failed)

            with (
                mock.patch.object(self.wizard, 'NAS_WATCH_STATE', state),
                mock.patch.object(self.wizard, 'NAS_WATCH_LOCK', str(lock)),
                mock.patch.object(self.wizard.Path, 'is_file', return_value=True),
            ):
                self.wizard.start_apps(run, said.append, {'storage': {'media_hdd': {'network': {'wwn': '0x1'}}}})
            self.assertTrue(json.loads(state.read_text())['held'])
        self.assertIn(['systemctl', 'start', self.wizard.NAS_WATCH], ran)
        self.assertIn('were not started yet', said[-1])

    def test_a_drive_that_still_writes_but_had_errors_is_checked_too(self):
        """A local drive with filesystem errors (a loose cable) may still take writes; Linux's
        error count says it needs a check."""
        self.writable['/mnt/nekoserver-media'] = True
        self.errors['/srv/nekoserver'] = 3
        self.check(['sda2'], action='repair')
        self.assertEqual(self.calls[2], ['umount', '/srv/nekoserver'])
        self.assertEqual(self.calls[4], ['e2fsck', '-f', '-p', '/dev/disk/by-uuid/ssd-0001'])
        self.assertIn('the apps themselves, their settings and their databases', '\n'.join(self.said))

    def test_the_error_count_is_read_from_the_mounted_filesystem(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'sdb1').mkdir()
            (Path(d) / 'sdb1' / 'errors_count').write_text('2\n')
            with (
                mock.patch.object(self.wizard, 'findmnt', return_value='/dev/sdb1'),
                mock.patch.object(self.wizard.os.path, 'realpath', return_value='/dev/sdb1'),
            ):
                self.assertEqual(self.wizard.ext4_errors('/srv/x', Path(d)), 2)
            with mock.patch.object(self.wizard, 'findmnt', return_value=None):
                self.assertEqual(self.wizard.ext4_errors('/srv/x', Path(d)), 0)

    def test_a_drive_in_use_is_never_forced_and_bad_damage_is_left_to_you(self):
        self.codes['umount'] = 32
        with self.assertRaisesRegex(RuntimeError, '(?s)could not be closed.*apps stay stopped'):
            self.check(['y'])
        self.assertNotIn('e2fsck', [c[0] for c in self.calls])
        self.codes = {'e2fsck': 4}
        self.calls.clear()
        with self.assertRaisesRegex(RuntimeError, 'Run  sudo e2fsck -f /dev/disk/by-uuid/nas-0001  yourself'):
            self.check(['sdb1'], action='repair')
        self.assertNotIn('apps', [c[0] for c in self.calls])


class LocationTests(unittest.TestCase):
    """Setup asks where each app keeps your files; everything follows the choice."""

    class Ctx:
        def __init__(self, config):
            self.config, self.lines, self.saved = config, [], 0

        def log(self, line):
            self.lines.append(line)

        def persist_config(self):
            self.saved += 1

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {
            'data_mount': str(self.root / 'srv'),
            'media_mount': str(self.root / 'mnt'),
            'photos': {'deploy_immich': True},  # each place is asked for only with its app
        }
        for drive in ('srv', 'mnt'):
            (self.root / drive).mkdir()

    def ask(self, answers, ssd_gb=230, interactive=True):
        ctx = self.Ctx(self.config)
        typed = iter(answers)
        with mock.patch.object(storage, 'free_gb', lambda f: ssd_gb if f.endswith('srv') else 1800):
            storage.choose_locations(ctx, lambda prompt='': next(typed), interactive)
        return ctx

    def test_the_better_drive_is_offered_first_and_enter_takes_it(self):
        ctx = self.ask(['', '', '2', ''])  # photos, films and shows, music, Nextcloud's files
        # A 250 GB SSD: photos and music on the media drive; music moved to the SSD by hand.
        self.assertEqual(
            self.config['locations'], {'photos': 'media', 'movies': 'media', 'music': 'ssd', 'cloud': 'media'}
        )
        said = '\n'.join(ctx.lines)
        self.assertIn('the media and backups drive: 1800 GB free, the most room  (recommended)', said)
        self.assertIn('The backups follow wherever you choose', said)
        # Photos on the media drive have their archive copy there too.
        self.assertIn('so is their weekly archive copy', said)
        self.assertEqual(ctx.saved, 1)
        # A big SSD: photos and music there.
        self.config.pop('locations')
        self.ask([], ssd_gb=900, interactive=False)
        self.assertEqual(self.config['locations'], {'photos': 'ssd', 'music': 'ssd', 'cloud': 'media'})

    def test_the_media_drive_is_called_the_most_room_only_when_it_has_it(self):
        """The media drive is "the most room" only when it has more than the SSD (24 GB free beside
        26 GB is not)."""
        ctx = self.Ctx(self.config)
        with mock.patch.object(storage, 'free_gb', lambda f: 26 if f.endswith('srv') else 24):
            storage.choose_locations(ctx, lambda prompt='': '', True)
        said = '\n'.join(ctx.lines)
        self.assertIn('the media and backups drive: 24 GB free  (recommended)', said)
        self.assertNotIn('the most room', said)

    def test_a_server_set_up_before_keeps_its_layout_when_no_one_is_asked(self):
        """A server set up before, run with nobody at the keyboard, keeps its layout: an empty
        music folder and a small SSD do not move the music to the media drive."""
        (self.root / 'srv/appdata/jellyfin').mkdir(parents=True)
        self.ask([], ssd_gb=230, interactive=False)
        self.assertEqual(self.config['locations'], {'photos': 'ssd', 'music': 'ssd', 'cloud': 'media'})

    def test_setup_in_a_terminal_asks_with_the_keyboard(self):
        ctx = self.Ctx(self.config)
        with (
            mock.patch.object(storage, 'free_gb', lambda f: 230 if f.endswith('srv') else 1800),
            mock.patch('builtins.input', side_effect=['2', '', '', '']),
        ):
            storage.choose_locations(ctx, None, True)
        self.assertEqual(self.config['locations']['photos'], 'ssd')  # the second offer, typed

    def test_the_usb_backup_drive_is_never_offered_as_the_ssd_or_the_hdd(self):
        import drive_table

        inventory = {
            'blockdevices': [
                {'name': name, 'type': 'disk', 'size': '2T', 'fstype': 'ext4', 'uuid': uuid}
                for name, uuid in (('sdb', 'hdd-1111'), ('sdc', 'usb-1111'))
            ]
        }
        config = {**self.config, 'photos': {'external_backup_uuid': 'usb-1111'}}
        table = drive_table.rows(inventory, config)
        self.assertEqual([row['uuid'] for row in drive_table.usable(table, 'media_hdd', config)], ['hdd-1111'])
        self.assertEqual(drive_table.verdict(table[1], 'media_hdd', config), 'it is already the offline backup drive')

    def test_files_already_on_a_drive_stay_there_and_a_wrong_setting_stops_setup(self):
        library = self.root / 'srv/photos/immich-library'
        library.mkdir(parents=True)
        (library / 'upload').mkdir()
        self.ask(['', '', ''])
        self.assertEqual(self.config['locations']['photos'], 'ssd')  # the older layout
        self.config['locations']['photos'] = 'media'
        with self.assertRaisesRegex(RuntimeError, 'would start with an empty folder'):
            self.ask([])

    def test_files_on_both_drives_are_never_guessed(self):
        """With photos on both drives, setup stops instead of choosing one without a word."""
        for drive in ('srv', 'mnt'):
            (self.root / drive / 'photos/immich-library/upload').mkdir(parents=True)
        with self.assertRaisesRegex(
            RuntimeError, 'on both the apps drive and the media and backups drive, and can.t tell which'
        ):
            self.ask(['', ''])
        self.assertNotIn('photos', self.config.get('locations', {}))
        # Once the settings say which one, it is used, and the other is named as left alone.
        self.config['locations'] = {'photos': 'media'}
        ctx = self.ask(['', '', ''])
        self.assertEqual(self.config['locations']['photos'], 'media')
        self.assertIn('The apps drive holds another folder of these files too', '\n'.join(ctx.lines))

    def test_every_path_follows_the_choice(self):
        import neko_common

        config = {'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media'}
        self.assertEqual(str(neko_common.photo_library(config)), '/srv/nekoserver/photos/immich-library')
        self.assertEqual(str(neko_common.cloud_files(config)), '/mnt/nekoserver-media/cloud/files')
        config['locations'] = {'photos': 'media', 'music': 'media', 'cloud': 'ssd'}
        self.assertEqual(str(neko_common.photo_library(config)), '/mnt/nekoserver-media/photos/immich-library')
        self.assertEqual(str(neko_common.music_library(config)), '/mnt/nekoserver-media/library/music')
        self.assertEqual(str(neko_common.music_downloads(config)), '/mnt/nekoserver-media/library/downloads/music')
        self.assertEqual(str(neko_common.cloud_files(config)), '/srv/nekoserver/cloud/files')
        # The runtime's jobs get the choice with the drives.
        import native_runtime
        from modules import photo_backup

        config['storage'] = {}
        self.assertEqual(native_runtime.storage_config(config)['locations'], config['locations'])
        # The folders setup decided are written down for the runtime (common::saved_path), so
        # the USB copy takes Nextcloud's files from where setup put them.
        self.assertEqual(
            native_runtime.storage_config(config)['paths'],
            {
                'photos': '/mnt/nekoserver-media/photos/immich-library',
                'music': '/mnt/nekoserver-media/library/music',
                'downloads': '/mnt/nekoserver-media/library/downloads/music',
                'cloud': '/srv/nekoserver/cloud/files',
            },
        )
        # The NAS check gets what it needs to log in again, never a password.
        config['network_storage'] = {
            'wanted': True,
            'portal': '192.168.1.20',
            'targets': ['iqn.x:a'],
            'chap': ['iqn.x:a'],
        }
        self.assertEqual(
            native_runtime.storage_config(config)['network_storage'],
            {'wanted': True, 'portal': '192.168.1.20', 'targets': ['iqn.x:a']},
        )
        config['network_storage']['wanted'] = False
        self.assertNotIn('network_storage', native_runtime.storage_config(config))
        cmd = photo_backup.command_line(
            {**config, 'nextcloud': {'enabled': True}}, 'bin', 'guard', 'u', 'ext4', None, '/mnt/usb'
        )
        self.assertIn('--cloud /srv/nekoserver/cloud/files', cmd)
        import config_checks

        with self.assertRaises(RuntimeError):
            config_checks.validate({'locations': {'photos': 'usb'}}, [])
        with self.assertRaises(RuntimeError):
            config_checks.validate({'locations': {'films': 'ssd'}}, [])

    def test_no_data_path_is_written_out_by_hand_any_more(self):
        """Every step, backup, restore and check reads the paths from the resolvers."""
        import re

        allowed = {'neko_common.py', 'test_', 'common.rs'}
        for path in [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py'), *ROOT.glob('runtime/src/*.rs')]:
            if any(a in path.name for a in allowed):
                continue
            text = path.read_text()
            if path.suffix == '.rs':
                text = text.split('#[cfg(test)]')[0]
            for pattern in (r"data_mount'\]\) / 'photos/immich-library", r"media_mount'\]\) / 'cloud/files",
                            r'data\.join\("photos/immich-library"\)', r'data\.join\("library/music"\)',
                            r'media\.join\("cloud/files"\)', r"data / 'library/downloads/music'"):  # fmt: skip
                self.assertIsNone(re.search(pattern, text), f'{path.name}: {pattern}')
