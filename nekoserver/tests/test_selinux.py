"""SELinux on Fedora, RHEL and openSUSE (selinux_policy.py): what setup adds, only when
SELinux is on; the policy module's rules, each one narrow; and what the uninstaller takes
away again."""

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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import host  # noqa: E402
import native_runtime  # noqa: E402
import selinux_policy  # noqa: E402
import uninstaller  # noqa: E402
from test_uninstaller import FakeSystem  # noqa: E402

CONFIG = {'data_mount': '/srv/nekoserver'}


class FakeFamily:
    """A Fedora that records what it is asked to install."""

    selinux_packages = host.Fedora.selinux_packages

    def __init__(self):
        self.installed = []

    def install(self, names):
        self.installed.append(list(names))


class FakeTools:
    """semanage, semodule and the rest as they answer on a Fedora with SELinux on. Every
    command is recorded; semanage import's file is read while it is there."""

    def __init__(self, modules='', file_labels='', ports='', switches=None):
        self.calls = []
        self.imported = []
        self.modules = modules
        self.file_labels = file_labels
        self.ports = ports
        self.switches = switches or {}

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        out = ''
        if argv[:2] == ['semodule', '-l']:
            out = self.modules
        elif argv[:4] == ['semanage', 'fcontext', '-l', '-C']:
            out = self.file_labels
        elif argv[:3] == ['semanage', 'port', '-l']:
            out = self.ports
        elif argv[0] == 'getsebool':
            out = f'{argv[1]} --> {self.switches.get(argv[1], "off")}\n'
        elif argv[:2] == ['semanage', 'import']:
            self.imported = Path(argv[-1]).read_text().splitlines()
        elif argv[0] == 'checkmodule':
            Path(argv[argv.index('-o') + 1]).write_text('mod')
        elif argv[0] == 'semodule_package':
            Path(argv[argv.index('-o') + 1]).write_text('pp')
        return SimpleNamespace(returncode=0, stdout=out, stderr='')

    def ran(self, *prefix):
        return [argv for argv in self.calls if argv[: len(prefix)] == list(prefix)]


def selinux_on(root, state='1'):
    path = Path(root) / selinux_policy.ENFORCE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(state + '\n')


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.record = self.root / 'etc/nekoserver-os/selinux.json'
        no_docker_labels = mock.patch.object(selinux_policy, 'docker_labels', return_value=None)
        no_docker_labels.start()
        self.addCleanup(no_docker_labels.stop)

    def setup(self, tools, plan=(), family=None, config=CONFIG):
        lines = []
        done = selinux_policy.setup(
            config, plan, lines.append, run=tools, family=family or FakeFamily(), root=self.root, record=self.record
        )
        return done, lines

    def test_nothing_happens_where_selinux_is_off(self):
        tools = FakeTools()
        with mock.patch.object(host, 'current', side_effect=AssertionError('no family asked')):
            done = selinux_policy.setup(CONFIG, (), print, run=tools, root=self.root, record=self.record)
        self.assertFalse(done)
        self.assertEqual(tools.calls, [])
        self.assertFalse(self.record.exists())
        # A copy just written is left as it is too.
        selinux_policy.relabel([self.root / 'x'], run=tools, root=self.root)
        self.assertEqual(tools.calls, [])

    def test_the_first_run_adds_the_module_the_labels_the_ports_and_the_switches(self):
        selinux_on(self.root)
        for folder in ('srv/nekoserver/installer/runtime', 'usr/local/lib/nekoserver-dashboard'):
            (self.root / folder).mkdir(parents=True)
        family = FakeFamily()
        tools = FakeTools(ports='http_port_t                    tcp      80, 81, 443, 488, 8008, 8009, 8443, 9000\n')
        done, lines = self.setup(tools, plan=['system', 'storage', 'gateway_lan', 'samba'], family=family)
        self.assertTrue(done)
        self.assertEqual(family.installed, [['checkpolicy', 'policycoreutils-python-utils']])
        # The module is built from its text on this PC, then installed.
        names = [argv[0] for argv in tools.calls]
        self.assertLess(names.index('checkmodule'), names.index('semodule_package'))
        [install] = tools.ran('semodule', '-i')
        self.assertTrue(install[-1].endswith('nekoserver.pp'))
        self.assertEqual(
            tools.imported,
            [
                "fcontext -a -t bin_t '/usr/local/lib/nekoserver-[^/]+/v[^/]+/nekoserver-runtime'",
                "fcontext -a -t bin_t '/srv/nekoserver/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'",
                "fcontext -a -t httpd_var_lib_t '/srv/nekoserver/gateway/caddy-state(/.*)?'",
                "fcontext -a -t bin_t '/var/lib/nekoserver/apps/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'",
                "fcontext -a -t httpd_var_lib_t '/var/lib/nekoserver/apps/gateway/caddy-state(/.*)?'",
                'port -a -t http_port_t -p tcp 8442-8447',
                'port -a -t http_port_t -p tcp 8450-8499',
                'boolean -m --on httpd_can_network_connect',
                'boolean -m --on samba_export_all_rw',
            ],
        )
        # The lighting link's port on its own: a policy without its type refuses only that.
        self.assertEqual(
            tools.ran('semanage', 'port', '-a'),
            [['semanage', 'port', '-a', '-t', 'systemd_socket_proxyd_port_t', '-p', 'tcp', '6742']],
        )
        # Only the folders that are there are relabelled, after the labels were added.
        self.assertEqual(
            tools.calls[-1],
            ['restorecon', '-R', '/usr/local/lib/nekoserver-dashboard', '/srv/nekoserver/installer/runtime'],
        )
        saved = json.loads(self.record.read_text())
        self.assertTrue(saved['module'])
        self.assertEqual(len(saved['file_labels']), 5)
        self.assertEqual(len(saved['port_labels']), 3)
        self.assertEqual(saved['switches'], ['httpd_can_network_connect', 'samba_export_all_rw'])
        self.assertIn('SELinux is enforcing', lines[0])

    def test_a_later_run_adds_only_what_is_missing(self):
        selinux_on(self.root, '0')  # permissive: set up all the same, so enforcing works later
        listed = ''.join(
            f'{pattern}    all files    system_u:object_r:{kind}:s0\n'
            for kind, pattern in selinux_policy.file_labels(CONFIG)
        )
        ports = (
            'http_port_t                    tcp      8450-8499, 8442-8447, 80, 443\n'
            'systemd_socket_proxyd_port_t   tcp      6742\n'
        )
        tools = FakeTools(modules='nekoserver\nother\n', file_labels=listed, ports=ports, switches={})
        self.record.parent.mkdir(parents=True)
        self.record.write_text(
            json.dumps(
                {'format': selinux_policy.FORMAT, 'module': True, 'module_sha256': selinux_policy.module_sha256()}
            )
        )
        done, lines = self.setup(tools, plan=['system'])
        self.assertTrue(done)
        self.assertIn('SELinux is permissive', lines[0])
        self.assertEqual(tools.ran('checkmodule') + tools.ran('semodule', '-i') + tools.ran('semanage', 'import'), [])
        # A switch whose step is not set up is not turned on.
        self.assertEqual(tools.ran('getsebool'), [])

    def test_a_changed_module_or_one_removed_by_hand_is_installed_again(self):
        selinux_on(self.root)
        self.record.parent.mkdir(parents=True)
        self.record.write_text(json.dumps({'format': selinux_policy.FORMAT, 'module': True, 'module_sha256': 'older'}))
        tools = FakeTools(modules='nekoserver\n')
        self.setup(tools)
        self.assertEqual(len(tools.ran('semodule', '-i')), 1)
        self.record.write_text(
            json.dumps(
                {'format': selinux_policy.FORMAT, 'module': True, 'module_sha256': selinux_policy.module_sha256()}
            )
        )
        tools = FakeTools(modules='other\n')
        self.setup(tools)
        self.assertEqual(len(tools.ran('semodule', '-i')), 1)

    def test_a_switch_already_on_and_a_port_of_another_type_are_left_alone(self):
        selinux_on(self.root)
        tools = FakeTools(ports='websm_port_t   tcp   9090\n', switches={'samba_export_all_rw': 'on'})
        _, lines = self.setup(tools, plan=['samba'], config={**CONFIG, 'gateway': {'lan_ports': {'portal': 9090}}})
        self.assertNotIn('boolean -m --on samba_export_all_rw', tools.imported)
        self.assertNotIn('port -a -t http_port_t -p tcp 9090', tools.imported)
        self.assertTrue(any('port 9090 already has the label websm_port_t' in line for line in lines))
        self.assertEqual(json.loads(self.record.read_text())['switches'], [])  # not NekoServer's to turn off

    def test_a_failing_command_stops_the_step_with_its_reason(self):
        selinux_on(self.root)

        def failing(argv, **kwargs):
            if argv[0] == 'checkmodule':
                return SimpleNamespace(returncode=1, stdout='', stderr='nekoserver.te:5: syntax error')
            return FakeTools()(argv, **kwargs)

        with self.assertRaisesRegex(RuntimeError, 'checkmodule said: nekoserver.te:5: syntax error'):
            self.setup(failing)

    def test_what_was_added_is_recorded_when_a_later_command_fails(self):
        """restorecon fails after the labels, ports and switches were added: the record still
        names them, so uninstall takes them away."""
        selinux_on(self.root)
        (self.root / 'srv/nekoserver/installer/runtime').mkdir(parents=True)
        tools = FakeTools()

        def failing(argv, **kwargs):
            if argv[0] == 'restorecon':
                return SimpleNamespace(returncode=1, stdout='', stderr='restorecon: no such file')
            return tools(argv, **kwargs)

        with self.assertRaisesRegex(RuntimeError, 'restorecon'):
            self.setup(failing, plan=['system', 'storage', 'gateway_lan', 'samba'])
        saved = json.loads(self.record.read_text())
        self.assertTrue(saved['file_labels'])
        self.assertTrue(saved['port_labels'])

    def test_a_policy_without_the_lighting_links_port_type_refuses_only_that(self):
        selinux_on(self.root)
        tools = FakeTools()

        def refusing(argv, **kwargs):
            if argv[:3] == ['semanage', 'port', '-a']:
                return SimpleNamespace(returncode=1, stdout='', stderr='ValueError: Type x is invalid')
            return tools(argv, **kwargs)

        done, lines = self.setup(refusing)
        self.assertTrue(done)
        self.assertTrue(any('SELinux may block the RGB lighting (OpenRGB)' in line for line in lines))
        self.assertEqual(len(json.loads(self.record.read_text())['port_labels']), 2)

    def test_a_family_without_an_selinux_adapter_adds_nothing(self):
        """Permissive there (enforcing, capabilities stops setup first): said, and nothing run."""
        selinux_on(self.root, '0')
        tools = FakeTools()
        done, lines = self.setup(tools, family=host.Arch)
        self.assertFalse(done)
        self.assertIn('only on Fedora, RHEL and openSUSE', lines[0])
        self.assertEqual(tools.calls, [])

    def test_the_fedora_family_names_its_tools(self):
        for family in (host.Fedora, host.Rhel, host.Suse):
            self.assertEqual(family.selinux_packages, ('checkpolicy', 'policycoreutils-python-utils'))
        for family in (host.Arch, host.Debian):
            self.assertEqual(family.selinux_packages, ())

    def test_a_copy_just_written_gets_its_label(self):
        selinux_on(self.root)
        tools = FakeTools()
        with mock.patch.object(selinux_policy.shutil, 'which', return_value='/usr/sbin/restorecon'):
            selinux_policy.relabel([self.root / 'a', self.root / 'b'], run=tools, root=self.root)
        self.assertEqual(tools.calls, [['restorecon', str(self.root / 'a'), str(self.root / 'b')]])


class LabelTests(unittest.TestCase):
    def test_an_apps_drive_elsewhere_is_named_as_a_literal(self):
        labels = selinux_policy.file_labels({'data_mount': '/mnt/apps.ssd+1/'})
        self.assertIn(('bin_t', r'/mnt/apps\.ssd\+1/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'), labels)
        # The system disk's own folder too, by which a relabel of the whole disk goes.
        self.assertIn(
            ('bin_t', '/var/lib/nekoserver/apps/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'), labels
        )
        with self.assertRaisesRegex(RuntimeError, 'a space or a quote'):
            selinux_policy.file_labels({'data_mount': '/mnt/my apps'})

    def test_every_runtime_copy_matches_a_label(self):
        """The places the copies are deployed to (native_runtime.SYSTEM_HOMES, the guards and
        the runtime on the apps drive) match the patterns."""
        patterns = [
            re.compile(pattern + '$') for kind, pattern in selinux_policy.file_labels(CONFIG) if kind == 'bin_t'
        ]
        places = [f'/usr/local/lib/{home}/v2.1.0/nekoserver-runtime' for home in native_runtime.SYSTEM_HOMES]
        places += ['/srv/nekoserver/installer/guards/v2.1.0/nekoserver-runtime']
        places += ['/srv/nekoserver/installer/runtime/v2.1.0-rc.1/nekoserver-runtime']
        for place in places:
            self.assertTrue(any(p.match(place) for p in patterns), place)
        self.assertFalse(any(p.match('/srv/nekoserver/installer/runtime/v2.1.0/other') for p in patterns))

    def test_the_gateway_ports_are_the_usual_ones_the_spares_and_any_chosen(self):
        self.assertEqual(selinux_policy.gateway_ports(CONFIG), ['8442-8447', '8450-8499'])
        config = {**CONFIG, 'gateway': {'lan_ports': {'portal': 8448, 'jellyfin': 9443, 'odd': 'x'}}}
        self.assertEqual(selinux_policy.gateway_ports(config), ['8442-8448', '8450-8499', '9443'])

    def test_the_lighting_links_port_is_openrgbs(self):
        from modules import dashboard

        units = dashboard.lighting_units('/usr/lib/systemd/systemd-socket-proxyd')
        text = ''.join(units.values())
        self.assertIn(f'--server-port {selinux_policy.OPENRGB_PORT}\n', text)
        self.assertIn(f' 127.0.0.1:{selinux_policy.OPENRGB_PORT}\n', text)


class ModuleTests(unittest.TestCase):
    """The policy module allows what the denials on Fedora 45 named, and nothing broader."""

    RULES = {
        'allow init_t systemd_socket_proxyd_t:process2 nnp_transition;',
        'allow systemd_socket_proxyd_t syslogd_var_run_t:sock_file write;',
        'allow systemd_socket_proxyd_t kernel_t:unix_dgram_socket sendto;',
        'allow systemd_socket_proxyd_t nsfs_t:file getattr;',
        'allow systemd_socket_proxyd_t pidfs_t:file getattr;',
        'allow init_t systemd_socket_proxyd_t:unix_stream_socket connectto;',
        'allow init_t container_var_run_t:sock_file mounton;',
        'allow init_t ifconfig_t:process2 nnp_transition;',
        'allow init_t container_runtime_t:process2 nnp_transition;',
        'allow init_t lirc_port_t:tcp_socket name_connect;',
    }

    def rules(self):
        return {line.strip() for line in selinux_policy.MODULE_TE.splitlines() if line.strip().startswith('allow ')}

    def test_each_rule_is_there_and_no_other(self):
        self.assertEqual(self.rules(), self.RULES)

    def test_no_rule_is_broader_than_one_type_and_its_permissions(self):
        text = selinux_policy.MODULE_TE
        self.assertTrue(text.startswith('module nekoserver '))
        for rule in self.rules():
            self.assertNotIn('*', rule)
            self.assertNotIn('~', rule)
            self.assertNotIn('{', rule)
            self.assertNotIn(' self:', rule)
        for word in ('typeattribute', 'permissive ', 'type_transition', 'dontaudit', 'neverallow', 'attribute '):
            self.assertNotIn(word, text)

    def test_every_type_a_rule_uses_is_required_where_it_is_used(self):
        """A rule names only types its own block requires (or the module's, init_t): a block
        whose package is missing then simply does not count."""
        blocks = re.findall(r'optional \{(.*?)\n\}', selinux_policy.MODULE_TE, re.S)
        self.assertEqual(len(blocks), 7)
        for block in blocks:
            required = set(re.findall(r'\w+_t\b', re.search(r'require \{(.*?)\}', block, re.S).group(1)))
            for rule in re.findall(r'allow .*;', block):
                used = set(re.findall(r'\b\w+_t\b', rule))
                self.assertLessEqual(used - {'init_t'}, required, rule)
        self.assertEqual(selinux_policy.MODULE_TE.count('{') - selinux_policy.MODULE_TE.count('}'), 0)


class DockerTests(unittest.TestCase):
    def test_docker_told_to_label_containers_stops_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Path(tmp) / 'daemon.json'
            self.assertIsNone(selinux_policy.docker_labels(daemon, flags=''))
            daemon.write_text(json.dumps({'data-root': '/srv/nekoserver/docker-engine'}))
            self.assertIsNone(selinux_policy.docker_labels(daemon, flags='/usr/bin/dockerd -H fd://'))
            self.assertIn('selinux-enabled', selinux_policy.docker_labels(daemon, flags='dockerd --selinux-enabled'))
            daemon.write_text(json.dumps({'selinux-enabled': True}))
            self.assertIn('Take that setting out', selinux_policy.docker_labels(daemon, flags=''))


class RemovalTests(unittest.TestCase):
    SAVED = {
        'format': selinux_policy.FORMAT,
        'module': True,
        'file_labels': [['bin_t', '/srv/nekoserver/installer/(guards|runtime)/v[^/]+/nekoserver-runtime']],
        'port_labels': [['http_port_t', 'tcp', '8442-8447']],
        'switches': ['httpd_can_network_connect'],
        'relabelled': ['/srv/nekoserver/installer/runtime', '/usr/local/lib/nekoserver-os'],
    }

    def test_what_setup_added_is_taken_away_and_nothing_else(self):
        self.assertEqual(selinux_policy.removal({}), [])
        commands = selinux_policy.removal(self.SAVED, exists=lambda path: 'srv' in path)
        self.assertEqual(
            commands,
            [
                ['semodule', '-r', 'nekoserver'],
                ['setsebool', '-P', 'httpd_can_network_connect', 'off'],
                ['semanage', 'port', '-d', '-t', 'http_port_t', '-p', 'tcp', '8442-8447'],
                ['semanage', 'fcontext', '-d', '/srv/nekoserver/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'],
                ['restorecon', '-R', '/srv/nekoserver/installer/runtime'],
            ],
        )

    def test_the_uninstaller_reads_the_record_and_removes_each_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            system = FakeSystem(tmp).populate()
            system.write('/etc/nekoserver-os/selinux.json', json.dumps(self.SAVED))
            system.failing[('semanage', 'port')] = (1, 'ValueError: Port tcp/8442-8447 is not defined')
            plan = system.plan()
            notes = '\n'.join(plan.groups['server']['notes'])
            self.assertIn('SELinux: what setup added goes', notes)
            shown = []
            with mock.patch.object(uninstaller.shutil, 'which', return_value='/usr/bin/x'):
                left = uninstaller.remove(
                    plan,
                    {key for key, *_ in uninstaller.CHOICES},
                    run=system.run,
                    out=shown.append,
                    root=system.root,
                    call=system.call,
                    sleep=lambda seconds: None,
                )
            for command in selinux_policy.removal(self.SAVED, exists=lambda path: False):
                self.assertIn(command, system.calls)
            # One part removed by hand already does not keep the others.
            self.assertIn(['semanage', 'fcontext', '-d', self.SAVED['file_labels'][0][1]], system.calls)
            self.assertTrue(any('part of what setup added to SELinux' in item for item in left))
            self.assertFalse((system.root / 'etc/nekoserver-os/selinux.json').exists())

    def test_without_a_record_nothing_of_selinux_is_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            system = FakeSystem(tmp).populate()
            plan = system.plan()
            self.assertNotIn('SELinux', '\n'.join(plan.groups['server']['notes']))
            with mock.patch.object(uninstaller.shutil, 'which', return_value='/usr/bin/x'):
                uninstaller.remove(
                    plan,
                    {'server'},
                    run=system.run,
                    out=lambda line: None,
                    root=system.root,
                    call=system.call,
                    sleep=lambda seconds: None,
                )
            self.assertFalse(any(argv[0] in ('semodule', 'semanage', 'setsebool') for argv in system.calls))


class StepTests(unittest.TestCase):
    """The system step, the first of every setup run, adds the rules before any service starts."""

    def context(self, apply):
        from installer import Context

        lines = []
        ctx = Context({'timezone': 'UTC', 'required_commands': []}, lines.append, apply=apply)
        ctx.plan = ['system', 'storage', 'samba']
        return ctx, lines

    def test_setup_adds_them_and_a_look_changes_nothing(self):
        from modules import system

        for apply in (True, False):
            with self.subTest(apply=apply):
                ctx, lines = self.context(apply)
                with (
                    mock.patch.object(system.selinux_policy, 'setup') as setup,
                    mock.patch.object(system.selinux_policy, 'enabled', return_value=True),
                    mock.patch.object(system.selinux_policy, 'mode', return_value='enforcing'),
                    mock.patch.object(system.shutil, 'which', return_value=None),
                ):
                    system.run(ctx)
                if apply:
                    setup.assert_called_once_with(ctx.config, ctx.plan, ctx.log)
                else:
                    setup.assert_not_called()
                    self.assertTrue(any('SELinux is enforcing: setup adds' in line for line in lines))

    def test_a_deployed_copy_is_relabelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(native_runtime, 'payload', return_value=b'\x7fELF\x02\x01binary'),
                mock.patch.object(native_runtime.selinux_policy, 'relabel') as relabel,
            ):
                project = Path(tmp) / 'project'
                (project / 'runtime').mkdir(parents=True)
                (project / 'runtime/build.json').write_text('{}')
                target = native_runtime.deploy(project, {}, Path(tmp) / 'copy')
            relabel.assert_called_once_with([target])


if __name__ == '__main__':
    unittest.main()
