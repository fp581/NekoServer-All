"""Docker foundation with guarded, non-migrating data-root configuration."""

from translatable import filled, listed, technical
import native_runtime
import json
import os
import shutil
import subprocess
from pathlib import Path
import host
from status_checks import DOCKER_STARTS, DOCKER_STOPS
from neko_common import (
    APP_STOP_SECONDS,
    NEEDS_ROOT,
    OWN_FILE_MARK,
    command_failed,
    safe_path,
    mount_path,
    atomic_write,
    atomic_json,
    findmnt,
    files_awaited,
    VERSION,
    DOCKER_STORAGE_DROPIN,
)

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Install Docker, which runs the apps, and store its data on the apps drive'
DAEMON_FILE = Path('/etc/docker/daemon.json')  # Docker's own settings (tests point it elsewhere)


def call(args, timeout=120):
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode:
        raise RuntimeError(command_failed(args, proc.stderr.strip()[-500:]))
    return proc.stdout.strip()


# Folders far too wide to be the data root itself, built from their names. They are only
# compared with the folder named, never written to.
TOO_WIDE = frozenset(('/', *('/' + folder for folder in ('home', 'var', 'tmp', 'mnt', 'srv'))))


OPEN_IT_FIRST = 'Check that the apps drive is connected, then run setup again: its drives step opens it.'


def mounted_data_root(root):
    root = safe_path(root)
    if not root.is_absolute() or str(root) in TOO_WIDE:
        raise RuntimeError(
            f'The apps drive cannot be the folder {root}. "data_mount" in my-config.json must be a folder of its own '
            'where that drive opens, such as /srv/nekoserver. Setup stops until it is fixed.'
        )
    if not shutil.which('findmnt'):
        raise RuntimeError(
            'The program findmnt, which setup needs to check the drives, is not installed. Install util-linux, then run '
            'setup again.'
        )
    if not root.is_dir():
        raise RuntimeError(f'The folder of the apps drive, {root}, is not there. {OPEN_IT_FIRST}')
    mountpoint = findmnt('TARGET', root, '--target')
    if mountpoint == '/':
        raise RuntimeError(
            f'The apps drive is not open at {root}: that folder is on the system drive now. {OPEN_IT_FIRST}'
        )
    if mountpoint is None or Path(mountpoint) != root:
        raise RuntimeError(
            f'The apps drive must open at {root} itself, but that is only a folder inside {mountpoint}. {OPEN_IT_FIRST}'
        )
    return mountpoint, findmnt('SOURCE', root, '--target')


def already_used(where, target):
    """Docker was already set up on this PC: NekoServer never moves or deletes its data."""
    return RuntimeError(
        f'Docker is already used on this server and keeps its data in {where}. NekoServer needs Docker to keep its '
        f'data on the apps drive ({target}), and setup never moves or deletes Docker data that is already there, so this part of setup '
        'stops here. STORAGE.md says what you can do, under "If Docker is already used on the server". Then run setup '
        'again.'
    )


CONTAINERD_STORE = (
    'Docker on this server keeps its images in the containerd image store, which NekoServer does not support. Setup never '
    'switches the store by itself, because Docker then no longer shows what is in the old one, so this part of setup stops here. If you '
    'need nothing in it, set "containerd-snapshotter" to false and take "containerd-migration" out, both under '
    '"features" in /etc/docker/daemon.json. Restart Docker, then run setup again.'
)


def prepare_daemon_config(path, target):
    """Return new config; never silently migrate or replace an existing data-root."""
    content = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(content, dict):
        raise RuntimeError(
            "Docker's settings file, /etc/docker/daemon.json, is not one JSON object ({...}), so setup cannot add to it "
            'and this part of setup stops here. Correct the file, then run setup again.'
        )
    existing = content.get('data-root')
    if existing and existing != str(target):
        raise already_used(existing, target)
    features = content.setdefault('features', {})
    if (
        not isinstance(features, dict)
        or features.get('containerd-snapshotter') is True
        or features.get('containerd-migration') is True
    ):
        raise RuntimeError(CONTAINERD_STORE)
    features['containerd-snapshotter'] = False
    content['data-root'] = str(target)
    bound_logs(content)
    return content


# Docker's systemd units: the service, and the socket that starts it again on demand.
DOCKER_SERVICE = 'docker.service'
# Where the running Docker keeps its images and containers.
DOCKER_ROOT_DIR = ['docker', 'info', '--format', '{{.DockerRootDir}}']
DOCKER_SOCKET = 'docker.socket'

# Settings that daemon.json and a flag on Docker's service command line can both set:
# set in both, Docker refuses to start ("specified both as a flag and in the
# configuration file").
FLAG_KEYS = {
    '--data-root': 'data-root',
    '-g': 'data-root',
    '--graph': 'data-root',
    '--log-driver': 'log-driver',
    '--log-opt': 'log-opts',
    '--storage-driver': 'storage-driver',
    '-s': 'storage-driver',
}


def service_flags(run=subprocess.run):
    """The command line Docker's service starts it with (its ExecStart, drop-ins included)."""
    try:
        shown = run(
            ['systemctl', 'show', DOCKER_SERVICE, '-p', 'ExecStart', '--value'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    return shown.stdout if shown.returncode == 0 else ''


def flag_conflicts(content, command):
    """The daemon.json settings this Docker's service already sets as flags."""
    words = [w.split('=', 1)[0] for w in command.replace(';', ' ').split()]
    return sorted({FLAG_KEYS[w] for w in words if w in FLAG_KEYS and FLAG_KEYS[w] in content})


def validate_daemon(content, run=subprocess.run):
    """Docker's own check of the new daemon.json, before it replaces the old one: a file
    Docker refuses would leave it unable to start. Docker before 23 has no such check."""
    conflicts = flag_conflicts(content, service_flags(run))
    if conflicts:
        raise RuntimeError(
            filled(
                "Docker's service already sets {flags} on its command line (a drop-in in "
                '/etc/systemd/system/docker.service.d, for example), and NekoServer sets it in /etc/docker/daemon.json. '
                'Docker refuses to start with both, so this part of setup stops here. Take the flag out of the service, then run '
                'setup again.',
                flags=listed([technical(flag) for flag in conflicts]),
            )
        )
    dockerd = shutil.which('dockerd')
    if not dockerd:
        return
    import tempfile

    with tempfile.NamedTemporaryFile('w', suffix='.json') as draft:  # no secrets in it
        json.dump(content, draft)
        draft.flush()
        checked = run(
            [dockerd, '--validate', '--config-file', draft.name],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    said = (checked.stdout + checked.stderr).strip()
    if checked.returncode and 'unknown flag' not in said:
        raise RuntimeError(
            filled(
                "Docker does not accept the settings setup wants to give it, so this part of setup stops here. Docker's settings were "
                'not changed. Correct what Docker names in /etc/docker/daemon.json, then run setup again. Docker said: '
                '{said}',
                said=technical(said[-300:]),
            )
        )


# Docker keeps container logs forever by default (json-file without rotation), which
# can fill the SSD. Applies to containers created after Docker next starts.
LOG_LIMITS = {'max-size': '10m', 'max-file': '3'}


def bound_logs(content):
    """Add log rotation defaults to daemon.json without overriding your own choices:
    another log driver (journald, local, ...) or limits you set are kept as they are."""
    if content.get('log-driver', 'json-file') != 'json-file':
        return content
    opts = content.setdefault('log-opts', {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"log-opts" in /etc/docker/daemon.json must be a group of settings, {...}, so setup cannot add to it and '
            'this part of setup stops here. Correct the file, then run setup again.'
        )
    for key, value in LOG_LIMITS.items():
        opts.setdefault(key, value)
    return content


def unbounded_logs(inspected):
    """Names of containers (from docker inspect) that write json-file logs with no size limit."""
    names = []
    for c in inspected:
        log = (c.get('HostConfig') or {}).get('LogConfig') or {}
        if log.get('Type', 'json-file') == 'json-file' and not (log.get('Config') or {}).get('max-size'):
            names.append(str(c.get('Name', '?')).lstrip('/'))
    return sorted(names)


def store_in_use(default):
    """Whether Docker's own store holds anything of anyone's: a container, an image or a
    volume. Docker makes the folder tree on its first start, so the folder alone (as after
    the package was installed, or after NekoServer was uninstalled) proves nothing."""
    default = Path(default)
    places = [default / 'containers', default / 'volumes', *default.glob('image/*/imagedb/content/sha256')]
    return any(
        place.is_dir() and any(p.name not in ('metadata.db', 'backingFsBlockDev') for p in place.iterdir())
        for place in places
    )


def container_names(default):
    """The names of the containers in the store of a Docker that is not running, from Docker's
    own record of each; one whose record can't be read is left out."""
    names = []
    for record in sorted(Path(default).glob('containers/*/config.v2.json')):
        try:
            name = json.loads(record.read_text(encoding='utf-8')).get('Name')
        except (OSError, ValueError, AttributeError):
            continue
        if name:
            names.append(str(name).lstrip('/'))
    return sorted(names)


def active_store_in_use(call=None):
    """The same for a running Docker: anything in it, by its own count."""
    call = call or globals()['call']
    counts = call(['docker', 'info', '--format', '{{.Containers}} {{.Images}}']).split()
    return counts != ['0', '0'] or bool(call(['docker', 'volume', 'ls', '-q']).strip())


def check_existing_docker(target):
    """Never convert an existing Docker installation that holds something; one with
    nothing in it is taken over (it starts again from the SSD)."""
    default = Path('/var/lib/docker')
    if default.exists() and store_in_use(default):
        raise already_used(default, target)
    if target.exists() and any(target.iterdir()):
        # Safe to reuse a target only when Docker already points to it.
        if (target.parent / 'installer/host-checkpoint.json').is_file():
            # The usual reason: Linux was reinstalled and the SSD put back. Name the way out.
            raise RuntimeError(
                f'The apps drive already holds the apps of an earlier NekoServer installation ({target}). Setup does '
                'not take them over by itself, because the Docker version must be checked first. Follow "Replace the OS '
                'and reattach the existing store" in RECOVERY.md '
                f'(sudo python3 {target.parent}/installer/releases/v{VERSION}/recover.py reattach), '
                'then run setup again.'
            )
        raise RuntimeError(
            f'The folder {target} on the apps drive already holds Docker data that this setup did not make. Setup never '
            'takes over or deletes such data, so this part of setup stops here. If you need nothing in it, move that folder away, then '
            'run setup again.'
        )


def write_atomic(path, payload):
    atomic_write(path, payload, 0o644)


def verify_classic_store():
    status = call(['docker', 'info', '--format', '{{json .DriverStatus}}'])
    if 'io.containerd.snapshotter' in status:
        raise RuntimeError(CONTAINERD_STORE)
    try:
        json.loads(status)
    except ValueError:
        raise RuntimeError(
            'Setup could not read how Docker stores its images, so this part of setup stops here. Restart Docker with  sudo systemctl '
            'restart docker , then run setup again.'
        ) from None


# How long systemd lets Docker's service stop: its apps close side by side, and Docker needs
# a few seconds more. Some Linux versions allow a service only 10 seconds.
DOCKER_STOP_SECONDS = APP_STOP_SECONDS + 30


def guard_contents(config, runtime):
    paths = [str(mount_path(config[k])) for k in ('data_mount', 'media_mount')]
    units = [call(['systemd-escape', '--path', '--suffix=mount', p]) for p in paths]
    guard = str(runtime / 'nekoserver-runtime') + ' storage-guard'
    # The folders of apps installed on another drive: Docker starts after they
    # are mounted, and starts all the same when such a drive is away.
    import placement

    data = mount_path(config['data_mount'])
    later = [
        call(['systemd-escape', '--path', '--suffix=mount', str(data / 'appdata' / app)])
        for app in sorted(placement.apps_elsewhere(config))
    ]
    return (
        OWN_FILE_MARK + '\n[Unit]\nRequiresMountsFor=' + ' '.join(paths) + '\n'
        'BindsTo=' + ' '.join(units) + '\nAfter=' + ' '.join(units + later) + '\n'
        '[Service]\nExecStartPre=' + guard + ' --config ' + str(runtime / 'storage.json') + '\n'
        f'TimeoutStopSec={DOCKER_STOP_SECONDS}\n'
    )


def install_storage_guard(config):
    root = mount_path(config['data_mount'])
    runtime = safe_path(root / 'installer' / 'guards' / ('v' + VERSION))
    runtime.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[1]
    atomic_json(runtime / 'storage.json', {k: config[k] for k in ('data_mount', 'media_mount', 'storage')})
    guard = native_runtime.deploy(project, config, runtime)
    # Docker's start guard must run on this Linux, or Docker never starts: a copy built on
    # a newer Linux (kept on the SSD through a reinstall) may not. Checked before Docker's
    # settings are touched.
    if not native_runtime.runs_here(guard):
        raise RuntimeError(
            f'The NekoServer program at {guard} does not start on this Linux (it was built on another '
            'one), so Docker could not start with it. Run  sudo bash install.sh  first: it builds the '
            'program for this Linux. Docker\'s settings were not changed.'
        )
    override = DOCKER_STORAGE_DROPIN
    desired = guard_contents(config, runtime)
    if override.exists() and not safe_path(override).read_text().startswith(OWN_FILE_MARK + '\n'):
        raise RuntimeError(
            f'{override}, a settings file of Docker\'s service, was not written by NekoServer, so setup does not overwrite '
            'it and this part of setup stops here. Move the file away if you do not need it, then run setup again.'
        )
    write_atomic(override, desired)
    call(['systemctl', 'daemon-reload'])


NOT_INSTALLED = (
    '{program} is not installed, and my-config.json tells setup not to install it, so this part of setup stops here. To let setup '
    'install it, set "install_engine" to true under "docker" in my-config.json, then run setup again.'
)


def ensure_active_compose(settings):
    """An already running managed engine may still lack its Compose plugin."""
    result = subprocess.run(['docker', 'compose', 'version'], capture_output=True, check=False, timeout=60)
    if result.returncode == 0:
        return
    if not settings.get('install_engine', False):
        raise RuntimeError(filled(NOT_INSTALLED, program='Docker Compose'))
    host.current().install(['docker-compose'])
    call(['docker', 'compose', 'version'])


WAITS_FOR_DRIVES = 'At every start, Docker waits until the apps drive and the media drive are open.'


def run(context):
    settings = context.config.get('docker', {})
    root = settings.get('persistent_root', context.config.get('data_mount', '/srv/nekoserver'))
    if root != context.config.get('data_mount'):
        raise RuntimeError(
            '"persistent_root" under "docker" in my-config.json must be the same as "data_mount". Take that line out '
            '(Docker always uses the apps drive), then run setup again.'
        )
    root = str(mount_path(root))  # the same spelling the drop-in uses (no trailing slash)
    mount, source = mounted_data_root(root)
    target = Path(root) / 'docker-engine'
    context.log(f'The apps drive is open at {mount} ({source}). Docker keeps its data there, in {target}.')
    if not context.apply:
        context.log('This run only looked: Docker was not changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    if not shutil.which('systemctl'):
        raise RuntimeError('This Linux does not run systemd (systemctl is missing), and NekoServer needs it.')
    if host.snap_docker():
        raise RuntimeError(host.SNAP_DOCKER)
    daemon_file = DAEMON_FILE
    daemon = prepare_daemon_config(daemon_file, target)
    # Do not mutate a running daemon or silently relocate existing images/volumes.
    active = subprocess.run(['systemctl', 'is-active', '--quiet', 'docker'], check=False, timeout=30).returncode == 0
    if active and call(DOCKER_ROOT_DIR) != str(target):
        stop_empty_store(context, target)
        active = False
    if active:
        keep_running(context, settings, daemon_file, daemon, target, root)
        return
    check_stopped_store(daemon_file, target)
    install_engine(settings)
    for sub in ('compose', 'appdata', 'vm', 'installer', 'secrets', 'docker-engine'):
        (Path(root) / sub).mkdir(parents=True, exist_ok=True, mode=0o750)
    # The mount requirement first, then the SSD data-root: a run that stops in between
    # (Ctrl+C, a failed runtime build) never leaves Docker set to the SSD folder without
    # the guard, which would let it start at boot before the SSD and fill that folder
    # on the system disk. RequiresMountsFor works for UUID-backed fstab or native mounts.
    validate_daemon(daemon)  # before the guard, which is a setting of Docker's too
    install_storage_guard(context.config)
    write_atomic(daemon_file, json.dumps(daemon, indent=2) + '\n')
    if settings.get('enable_service', True):
        start_on_ssd(target)
        close_apps_without_files(context.config)
    context.log(f'Docker keeps its data in {target}. ' + WAITS_FOR_DRIVES)


def close_apps_without_files(config):
    """Docker, just started, starts every app it ran before. Nextcloud is closed again at once
    while its files are still to come back from a lost drive, not only when its own step runs."""
    from modules import nextcloud

    definition = Path(config['data_mount']) / nextcloud.DEFINITION / nextcloud.COMPOSE_FILE
    if files_awaited('cloud') and definition.is_file():
        nextcloud.containers_removed(config)


def stop_empty_store(context, target):
    """Docker runs from another folder: stopped, to run from the SSD, when nothing is in
    it; refused when something is."""
    actual = call(DOCKER_ROOT_DIR)
    if active_store_in_use():
        raise already_used(actual, target)
    # Nothing in it (just installed, or NekoServer uninstalled): it runs from the SSD from now on.
    context.log(
        f'Docker keeps its data in {actual}, and there is nothing in it (no container, image or volume). Setup stops '
        'Docker and starts it again from the apps drive.'
    )
    subprocess.run(['systemctl', 'stop', DOCKER_SOCKET, DOCKER_SERVICE], check=True, timeout=DOCKER_STOPS)


def keep_running(context, settings, daemon_file, daemon, target, root):
    """Docker already runs from the SSD: its settings and guard are checked and written
    again, and the containers it runs are not restarted."""
    if not daemon_file.exists() or json.loads(daemon_file.read_text()).get('data-root') != str(target):
        raise RuntimeError(
            'Docker keeps its data in the right folder, but /etc/docker/daemon.json does not say so, so this part of setup stops here: '
            f'at the next start Docker might use another folder. Put "data-root": "{target}" in that file, then run '
            'setup again.'
        )
    override = DOCKER_STORAGE_DROPIN
    if not override.exists() or f'RequiresMountsFor={root}' not in override.read_text():
        raise RuntimeError(
            'Docker is running without the setting that makes it wait for the apps drive, and setup adds that only while '
            'Docker is stopped. Stop it with  sudo systemctl stop docker  (your apps stop too), then run setup again: it '
            'starts them.'
        )
    ensure_active_compose(settings)
    context.log('Docker is already running from the apps drive.')
    verify_classic_store()
    validate_daemon(daemon)
    install_storage_guard(context.config)
    write_atomic(daemon_file, json.dumps(daemon, indent=2) + '\n')
    context.log(WAITS_FOR_DRIVES + ' The apps that are running were not restarted.')


def check_stopped_store(daemon_file, target):
    """A stopped Docker: one set up elsewhere is checked as any existing Docker is; one
    already set to the SSD folder is refused while what is in it is not known to be
    Docker's classic store."""
    already_configured = daemon_file.exists() and json.loads(daemon_file.read_text()).get('data-root') == str(target)
    if not already_configured:
        check_existing_docker(target)
    elif (
        target.exists()
        and any(target.iterdir())
        and json.loads(daemon_file.read_text()).get('features', {}).get('containerd-snapshotter') is not False
    ):
        raise RuntimeError(
            'Docker is stopped, so setup cannot check how it stores its images, and this part of setup stops here. Start it with  sudo '
            'systemctl start docker , then run setup again.'
        )


def install_engine(settings):
    """Docker and its Compose plugin, installed when one is missing and the settings allow it."""
    has_docker = shutil.which('docker') is not None
    has_compose = (
        has_docker
        and subprocess.run(['docker', 'compose', 'version'], capture_output=True, check=False, timeout=60).returncode
        == 0
    )
    if not (has_docker and has_compose):
        if not settings.get('install_engine', False):
            raise RuntimeError(filled(NOT_INSTALLED, program='Docker'))
        host.current().install(['docker', 'docker-compose'])


def start_on_ssd(target):
    """Docker started, and stopped again unless it says it runs from the SSD folder."""
    # Earlier failed starts (the guard missing after a drive problem, say) make systemd
    # refuse a start with "attempted too often"; that count is cleared first.
    subprocess.run(
        ['systemctl', 'reset-failed', DOCKER_SERVICE, DOCKER_SOCKET], capture_output=True, timeout=30, check=False
    )
    call(['systemctl', 'enable', '--now', 'docker'], timeout=DOCKER_STARTS)
    actual = call(DOCKER_ROOT_DIR)
    if actual != str(target):
        call(['systemctl', 'stop', 'docker'], timeout=DOCKER_STOPS)
        raise RuntimeError(
            f'Docker started with its data in {actual} instead of {target} on the apps drive, so setup stopped Docker '
            'again. Look for a setting that names that folder in /etc/docker/daemon.json and in the files of '
            '/etc/systemd/system/docker.service.d, take it out, then run setup again.'
        )
    verify_classic_store()
