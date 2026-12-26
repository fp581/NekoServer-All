"""SELinux on Fedora, RHEL and openSUSE: what NekoServer adds so that its services run
while SELinux is enforcing, and how the uninstaller takes it away again.

Setup's first step (modules/system.py) calls setup() whenever SELinux is on, enforcing
or permissive, before any NekoServer service starts. It adds, in the standard ways:

- File labels (semanage fcontext): NekoServer's runtime copies are programs (bin_t),
  like any program in /usr/local/bin. systemd then starts them as unconfined_service_t,
  as it does every service of the system's own that has no policy of its own. Without
  the label a copy on the apps drive is var_lib_t, and systemd may not run it at all.
  The home gateway's state folder gets Caddy's own label (httpd_var_lib_t, as
  /var/lib/caddy has).
- Port labels (semanage port): the home gateway's ports for Caddy (http_port_t), and
  OpenRGB's port for the lighting link (systemd_socket_proxyd_port_t, the port type
  Fedora's policy lets systemd-socket-proxyd connect to).
- Switches (setsebool), each only when its step is set up: Caddy passing requests on
  to the apps (httpd_can_network_connect, the standard switch for a reverse proxy), and
  Samba sharing folders it did not create (samba_export_all_rw).
- A small policy module (MODULE_TE below) for what no label or switch covers, built on
  this PC with checkmodule and semodule_package and installed with semodule.

What was added is recorded (RECORD), so that the next run adds only what is missing and
the uninstaller removes exactly that (removal()). Docker is left as Docker CE installs
it: it does not label containers (its "selinux-enabled" is off by default), so the apps
read their folders through plain bind mounts, and no folder of the person's is relabelled
for them. Setup stops when Docker has been told to label containers (docker_labels()).
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import host
from translatable import filled, listed, technical
from neko_common import atomic_json, json_object

ENFORCE = 'sys/fs/selinux/enforce'  # there while SELinux is on: 1 enforcing, 0 permissive
RECORD = Path('/etc/nekoserver-os/selinux.json')
FORMAT = 'neko-selinux-v1'
MODULE = 'nekoserver'
# The policy module. Each rule says what it is for; nothing is broader than one source
# domain, one target type and the permissions the denials logged on Fedora 45 named. A
# rule whose types come from a package that may be missing (container-selinux, say) is
# in an optional block: the module installs without it, and the block counts once the
# package is there.
MODULE_TE = """module nekoserver 1.0;

require {
	type init_t;
}

# The lighting link (nekoserver-openrgb-proxy.service) runs systemd-socket-proxyd with
# NoNewPrivileges=yes. systemd may start it in its own domain all the same, it may write
# to the journal, and it may look at its own process and namespace files.
optional {
	require {
		type systemd_socket_proxyd_t, syslogd_var_run_t, kernel_t, nsfs_t;
		class process2 nnp_transition;
		class sock_file write;
		class unix_dgram_socket sendto;
		class file getattr;
	}
	allow init_t systemd_socket_proxyd_t:process2 nnp_transition;
	allow systemd_socket_proxyd_t syslogd_var_run_t:sock_file write;
	allow systemd_socket_proxyd_t kernel_t:unix_dgram_socket sendto;
	allow systemd_socket_proxyd_t nsfs_t:file getattr;
}

# The same link reads its own pidfd (pidfs_t is new in the policy of 2025).
optional {
	require {
		type systemd_socket_proxyd_t, pidfs_t;
		class file getattr;
	}
	allow systemd_socket_proxyd_t pidfs_t:file getattr;
}

# A runtime copy that runs as init_t (one not labelled bin_t yet): the lighting control
# service connects to the link's socket, which systemd labels with the link's domain.
optional {
	require {
		type systemd_socket_proxyd_t;
		class unix_stream_socket connectto;
	}
	allow init_t systemd_socket_proxyd_t:unix_stream_socket connectto;
}

# InaccessiblePaths=/run/docker.sock in NekoServer's services and the home gateway's:
# systemd mounts over Docker's socket in the service's own view of the files.
optional {
	require {
		type container_var_run_t;
		class sock_file mounton;
	}
	allow init_t container_var_run_t:sock_file mounton;
}

# The same, with NoNewPrivileges=yes: the ip and docker commands it runs keep their own
# domains, and the Family Nest client reaches its backup server's port (8765, lirc_port_t).
optional {
	require {
		type ifconfig_t;
		class process2 nnp_transition;
	}
	allow init_t ifconfig_t:process2 nnp_transition;
}

optional {
	require {
		type container_runtime_t;
		class process2 nnp_transition;
	}
	allow init_t container_runtime_t:process2 nnp_transition;
}

optional {
	require {
		type lirc_port_t;
		class tcp_socket name_connect;
	}
	allow init_t lirc_port_t:tcp_socket name_connect;
}
"""

# The runtime copies' places, under the apps drive and under /usr/local/lib
# (native_runtime.SYSTEM_HOMES): one folder per release, the program in it.
RUNTIME_ON_THE_DRIVE = '/installer/(guards|runtime)/v[^/]+/nekoserver-runtime'
RUNTIME_IN_LIB = '/usr/local/lib/nekoserver-[^/]+/v[^/]+/nekoserver-runtime'
CADDY_STATE = '/gateway/caddy-state'  # gateway_tools._apply_lan
# The apps drive kept as a folder of the system disk (modules/storage.py SYSTEM_FOLDERS):
# bind-mounted at the apps drive's folder, so its files have two paths, and a relabel of
# the whole disk goes by this one.
SYSTEM_FOLDER = '/var/lib/nekoserver/apps'
OPENRGB_PORT = 6742  # modules/dashboard.py lighting_units
GATEWAY_PORT_TYPE = 'http_port_t'
PROXY_PORT_TYPE = 'systemd_socket_proxyd_port_t'
# The switch each step needs, when that step is set up.
SWITCHES = {'gateway_lan': 'httpd_can_network_connect', 'samba': 'samba_export_all_rw'}


def enabled(root='/'):
    return (Path(root) / ENFORCE).is_file()


def mode(root='/'):
    """'enforcing', 'permissive' or 'off'."""
    try:
        return {'1': 'enforcing', '0': 'permissive'}.get((Path(root) / ENFORCE).read_text().strip(), 'off')
    except OSError:
        return 'off'


def _escaped(path):
    """A folder as a literal in a file-context pattern (a regular expression)."""
    special = set('.^$*+?()[]{}|\\')
    return ''.join('\\' + c if c in special else c for c in str(path).rstrip('/'))


def drive_roots(config):
    """The apps drive's folder, and the system disk's folder behind it when that is where
    it is kept."""
    return list(dict.fromkeys([str(config['data_mount']).rstrip('/'), SYSTEM_FOLDER]))


def file_labels(config):
    """[(type, pattern)] NekoServer labels."""
    labels = [('bin_t', RUNTIME_IN_LIB)]
    for root in drive_roots(config):
        labels.append(('bin_t', _escaped(root) + RUNTIME_ON_THE_DRIVE))
        labels.append(('httpd_var_lib_t', _escaped(root) + CADDY_STATE + '(/.*)?'))
    for _, pattern in labels:
        if any(c.isspace() or c in '\'"' for c in pattern):
            raise RuntimeError(
                filled(
                    'The folder of the apps drive, {folder}, has a space or a quote in its name, which SELinux cannot '
                    'handle here, so setup stops. Change "data_mount" in my-config.json to a folder without one, then run '
                    'setup again.',
                    folder=technical(str(config['data_mount'])),
                )
            )
    return labels


def relabelled_places(config, root='/'):
    """The folders on this PC whose labels change, for restorecon: the runtime copies'
    folders under /usr/local/lib and on the apps drive, and the gateway's state."""
    system = Path(root)
    places = ['/' + str(p.relative_to(system)) for p in sorted(system.glob('usr/local/lib/nekoserver-*'))]
    for folder in drive_roots(config):
        places += [folder + '/installer/guards', folder + '/installer/runtime', folder + CADDY_STATE]
    return [p for p in places if os.path.lexists(system / p.lstrip('/'))]


def gateway_ports(config):
    """The home gateway's ports (gateway_tools: the usual ones, the spares, and any set in
    the settings), as runs of neighbouring ports: ['8442-8447', '8450-8499']."""
    from gateway_tools import LAN_DEFAULTS, SPARE_PORTS

    chosen = config.get('gateway', {}).get('lan_ports', {}) if isinstance(config.get('gateway'), dict) else {}
    ports = set(LAN_DEFAULTS.values()) | set(SPARE_PORTS)
    if isinstance(chosen, dict):
        ports |= {p for p in chosen.values() if type(p) is int and 1024 <= p <= 65535}
    runs = []
    for port in sorted(ports):
        if runs and runs[-1][1] == port - 1:
            runs[-1][1] = port
        else:
            runs.append([port, port])
    return [str(low) if low == high else f'{low}-{high}' for low, high in runs]


def port_labels(config):
    """[(type, 'tcp', ports)] NekoServer labels."""
    return [(GATEWAY_PORT_TYPE, 'tcp', ports) for ports in gateway_ports(config)] + [
        (PROXY_PORT_TYPE, 'tcp', str(OPENRGB_PORT))
    ]


def switches(plan):
    return [SWITCHES[step] for step in SWITCHES if step in plan]


def read_record(path=RECORD):
    """What setup added, as it recorded it ({} when there is no record or it can't be read)."""
    saved = json_object(path)
    return saved if saved.get('format') == FORMAT else {}


def _said(result):
    return ((result.stdout or '') + (result.stderr or '')).strip()


NOT_ADDED = (
    'Setup could not read or change the SELinux settings NekoServer needs, and without them SELinux may block it. Run setup '
    'again. {program} said: {said}'
)


def _run(run, argv, timeout=300):
    """A command's result; RuntimeError in plain words when it can't run or fails."""
    try:
        result = run(argv, capture_output=True, text=True, timeout=timeout, check=False, env=host.environment())
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(filled(NOT_ADDED, program=technical(argv[0]), said=technical(exc))) from None
    if result.returncode != 0:
        raise RuntimeError(
            filled(NOT_ADDED, program=technical(argv[0]), said=technical(_said(result)[-400:] or 'nothing'))
        )
    return result


def local_file_labels(run):
    """{(type, pattern)} of the file labels added on this PC (semanage fcontext -l -C)."""
    found = set()
    for line in _run(run, ['semanage', 'fcontext', '-l', '-C']).stdout.splitlines():
        words = line.split()
        if words and words[0].startswith('/') and ':' in words[-1]:
            parts = words[-1].split(':')
            if len(parts) >= 3:
                found.add((parts[2], words[0]))
    return found


def port_table(run):
    """{(proto, ports): type} of every port label (semanage port -l), each entry as it is
    listed: '8443', '8442-8447'."""
    table = {}
    for line in _run(run, ['semanage', 'port', '-l']).stdout.splitlines():
        words = line.replace(',', ' ').split()
        if len(words) >= 3 and words[1] in ('tcp', 'udp', 'sctp', 'dccp'):
            for ports in words[2:]:
                table.setdefault((words[1], ports), words[0])
    return table


def switch_on(run, name):
    return _run(run, ['getsebool', name]).stdout.strip().endswith('--> on')


def docker_labels(daemon=None, flags=None):
    """Why Docker would refuse the apps' folders, or None: Docker told to label containers
    for SELinux. Docker CE's default is not to."""
    from modules import docker as docker_module

    daemon = Path(daemon or docker_module.DAEMON_FILE)
    try:
        settings = json.loads(daemon.read_text())
    except (OSError, ValueError):
        settings = {}
    command = docker_module.service_flags() if flags is None else flags
    on = (isinstance(settings, dict) and settings.get('selinux-enabled') is True) or any(
        word in ('--selinux-enabled', '--selinux-enabled=true') for word in command.split()
    )
    if not on:
        return None
    return filled(
        'Docker is set to label its containers for SELinux ("selinux-enabled" in {file}, or on the command line of '
        "Docker's service). NekoServer's apps use folders on your drives that are not labelled for that (your films, "
        'shows, music and photos, which Samba shares too), so SELinux would block the apps. Setup stops here. Take that '
        'setting out (Docker itself leaves it off), then run setup again.',
        file=technical(str(daemon)),
    )


def build_module(run, folder):
    """nekoserver.pp built from MODULE_TE in `folder`."""
    te, mod, pp = (Path(folder) / (MODULE + suffix) for suffix in ('.te', '.mod', '.pp'))
    te.write_text(MODULE_TE)
    _run(run, ['checkmodule', '-M', '-m', '-o', str(mod), str(te)])
    _run(run, ['semodule_package', '-o', str(pp), '-m', str(mod)])
    return pp


def module_sha256():
    return hashlib.sha256(MODULE_TE.encode()).hexdigest()


def installed_modules(run):
    return {line.split()[0] for line in _run(run, ['semodule', '-l']).stdout.splitlines() if line.strip()}


def import_lines(file_wanted, ports_wanted, switches_wanted):
    """semanage import's lines (the format semanage export writes) for what is missing."""
    lines = [f"fcontext -a -t {kind} '{pattern}'" for kind, pattern in file_wanted]
    lines += [f'port -a -t {kind} -p {proto} {ports}' for kind, proto, ports in ports_wanted]
    lines += [f'boolean -m --on {name}' for name in switches_wanted]
    return lines


def added(file_wanted, ports_wanted, switches_wanted):
    """What a run added, in words for the log."""
    return (
        [f'the label {kind} for {pattern}' for kind, pattern in file_wanted]
        + [f'the label {kind} for port {ports}' for kind, _, ports in ports_wanted]
        + [f'the switch {name}' for name in switches_wanted]
    )


def setup(config, plan=(), log=print, run=subprocess.run, family=None, root='/', record=RECORD):
    """Add what NekoServer needs to SELinux on this PC (nothing when SELinux is off), once:
    each later run adds only what is missing. Raises RuntimeError in plain words when
    something can't be added."""
    if not enabled(root):
        return False
    family = family or host.current()
    if not family.selinux_packages:
        # Enforcing, setup stopped before this (capabilities.SELINUX_ENFORCING).
        log(
            f'SELinux is {mode(root)}. NekoServer has rules for it only on Fedora, RHEL and openSUSE, so none are added here.'
        )
        return False
    log(f'SELinux is {mode(root)}: setup checks the rules NekoServer needs, and adds what is missing.')
    problem = docker_labels()
    if problem:
        raise RuntimeError(problem)
    family.install(list(family.selinux_packages))
    saved = read_record(record)
    done = {
        'format': FORMAT,
        'module': saved.get('module', False),
        'module_sha256': saved.get('module_sha256'),
        'file_labels': [list(x) for x in saved.get('file_labels', [])],
        'port_labels': [list(x) for x in saved.get('port_labels', [])],
        'switches': list(saved.get('switches', [])),
        'relabelled': list(saved.get('relabelled', [])),
    }
    if done['module_sha256'] != module_sha256() or MODULE not in installed_modules(run):
        with tempfile.TemporaryDirectory(prefix='nekoserver-selinux-') as folder:
            _run(run, ['semodule', '-i', str(build_module(run, folder))], timeout=600)
        done.update(module=True, module_sha256=module_sha256())
        atomic_json(record, done)
        log(filled('SELinux: the policy module {module} is installed.', module=technical(MODULE)))
    have = local_file_labels(run)
    file_wanted = [label for label in file_labels(config) if label not in have]
    table = port_table(run)
    ports_wanted = []
    for kind, proto, ports in port_labels(config):
        there = table.get((proto, ports))
        if there is None:
            ports_wanted.append((kind, proto, ports))
        elif there != kind:
            log(
                f'SELinux: port {ports} already has the label {there}, so setup leaves it as it is. If a part of '
                'NekoServer cannot use that port, choose another one in my-config.json.'
            )
    # The lighting link's port type is not in every policy (older ones lack it), and a
    # policy without it would refuse the whole import: it goes on its own.
    proxy = [label for label in ports_wanted if label[0] == PROXY_PORT_TYPE]
    ports_wanted = [label for label in ports_wanted if label[0] != PROXY_PORT_TYPE]
    switches_wanted = [name for name in switches(plan) if not switch_on(run, name)]
    lines = import_lines(file_wanted, ports_wanted, switches_wanted)
    if lines:
        with tempfile.NamedTemporaryFile('w', prefix='nekoserver-selinux-', suffix='.txt') as changes:
            changes.write('\n'.join(lines) + '\n')
            changes.flush()
            _run(run, ['semanage', 'import', '-f', changes.name], timeout=600)
        done['file_labels'] += [list(x) for x in file_wanted]
        done['port_labels'] += [list(x) for x in ports_wanted]
        done['switches'] += switches_wanted
        # Recorded at once: a later step that fails (restorecon, say) must not leave them
        # added without a record, which uninstall reads to take them away.
        atomic_json(record, done)
        log(filled('SELinux: added {rules}.', rules=listed(added(file_wanted, ports_wanted, switches_wanted))))
    for kind, proto, ports in proxy:
        try:
            _run(run, ['semanage', 'port', '-a', '-t', kind, '-p', proto, ports], timeout=600)
        except RuntimeError as exc:
            log(filled('SELinux may block the RGB lighting (OpenRGB). The other rules are added. {why}', why=str(exc)))
            continue
        done['port_labels'].append([kind, proto, ports])
        atomic_json(record, done)
        log(f'SELinux: added the label {kind} for port {ports}.')
    places = relabelled_places(config, root)
    if places:
        _run(run, ['restorecon', '-R', *places], timeout=900)
    done['relabelled'] = list(dict.fromkeys(done['relabelled'] + places))
    atomic_json(record, done)
    return True


def relabel(paths, run=subprocess.run, root='/'):
    """Give files NekoServer just wrote the label their place has (restorecon): a runtime
    copy written into a folder takes that folder's label until then. Nothing when SELinux
    is off."""
    if not enabled(root) or not paths or not shutil.which('restorecon'):
        return
    _run(run, ['restorecon', *[str(p) for p in paths]])


def removal(saved, exists=os.path.lexists):
    """The commands that take away what setup added ([] when it added nothing), in order:
    the module, the switches turned on, the ports, the file labels, then the folders
    relabelled back."""
    if not saved:
        return []
    commands = [['semodule', '-r', MODULE]] if saved.get('module') else []
    commands += [['setsebool', '-P', name, 'off'] for name in saved.get('switches', [])]
    commands += [
        ['semanage', 'port', '-d', '-t', kind, '-p', proto, ports]
        for kind, proto, ports in saved.get('port_labels', [])
    ]
    commands += [['semanage', 'fcontext', '-d', pattern] for _, pattern in saved.get('file_labels', [])]
    places = [p for p in saved.get('relabelled', []) if exists(p)]
    if places and saved.get('file_labels'):
        commands.append(['restorecon', '-R', *places])
    return commands
