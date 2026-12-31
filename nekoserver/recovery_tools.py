"""Explicit, local Docker recovery and isolated Immich restore rehearsal."""

import copy
import datetime as dt
import fcntl
import sys
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import urllib.request
import urllib.error
import uuid
from contextlib import contextmanager
from pathlib import Path
import neko_common
from translatable import filled, technical
from translatable import listed as listing  # restart_owed has a list of its own named listed
from neko_common import (
    OWN_FILE_MARK,
    VERSION,
    systemd_arg,
    safe_path,
    mount_path,
    atomic_json,
    atomic_write,
    local_opener,
    DOCKER_STORAGE_DROPIN,
)
from installer import validate_config
from modules import docker as docker_module
import native_runtime
import selinux_policy
import setup_progress
from neko_common import mounted_here

# The settings file, next to the installer and in its preserved copy on the SSD.
CONFIG_NAME = 'config.json'
RECOVER_TOOL = 'recover.py'
DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
PROJECT_LABEL = 'label=com.docker.compose.project='  # a docker filter for one Compose project's things
SERVICES = {'database', 'redis', 'immich-server', 'immich-machine-learning'}
FORMAT = 'neko-immich-snapshot-v1'

# Where to look when a program a recovery step uses fails, named in its message.
LOOK_AT = {
    'docker': 'sudo systemctl status docker  and  sudo journalctl -u docker -n 50',
    'systemctl': 'sudo systemctl --failed',
}


def command_problem(name, why, timeout=60):
    """A failed recovery command said plainly: what happened and what to do next. Only
    the program's name: its output is never shown (see command)."""
    look = LOOK_AT.get(name, 'sudo journalctl -n 50')
    if why == 'missing':
        return (
            f'The program "{name}" is not installed on this server, so this step cannot run yet. '
            + (
                'Setup installs Docker:  sudo bash install.sh  (after replacing Linux, install it with '
                'recover.py install-docker --apply instead: RECOVERY.md, step 4). '
                if name == 'docker'
                else ''
            )
            + 'Then run this command again.'
        )
    if why == 'timeout':
        return (
            f'"{name}" did not answer within {timeout} seconds. It may be busy (a backup or an update, say): '
            f'wait a few minutes and run this command again. If it keeps happening, check it with  {look}'
        )
    return (
        f'"{name}" reported an error, so this step stopped. See what is wrong with  {look}  '
        'then run this command again.'
    )


def command(argv, timeout=60, stdin=None, stdout=None):
    # Never print command output: Compose can render passwords, SQL can contain personal data.
    # Every argument is plain text without a hidden NUL character. The values come from the
    # settings file, which only root can write, and the list goes to the program directly,
    # never through a shell, so no value can add a command or an option of its own.
    if not all(isinstance(part, str) and '\0' not in part for part in argv):
        raise RuntimeError(command_problem(str(argv[0]) if argv else 'command', 'error'))
    try:
        # Safe as said above: root-only settings, an argument list, no shell.
        result = subprocess.run(  # NOSONAR
            argv,
            stdin=stdin,
            stdout=stdout if stdout is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        raise RuntimeError(command_problem(argv[0], 'missing')) from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(command_problem(argv[0], 'timeout', timeout)) from None
    except OSError:
        raise RuntimeError(command_problem(argv[0], 'error')) from None
    if result.returncode:
        raise RuntimeError(command_problem(argv[0], 'error'))
    if stdout is not None:
        return ''
    value = result.stdout
    return value.decode() if isinstance(value, bytes) else value


def json_command(argv):
    return json.loads(command(argv))


def digest(path):
    h = hashlib.sha256()
    with safe_path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


RECOVERY_PATH = re.compile(r'/[\w ./,()+@~-]+')


def regular_files(root):
    """Every file under root, sorted, listed strictly: a folder or file that can't be read,
    a symlink or a special file stops the job (neko_common.UnreadableEntries) instead of
    being left out. Planning, copying and verifying a snapshot all use this one listing,
    so a file missing from the copy can't also be missing from its manifest."""
    text = str(root)
    # Absolute, without '..' (and, below, without links), in letters (any language),
    # digits, spaces and . _ - , ( ) + @ ~: a copy on a desktop-mounted drive sits under
    # a name such as /run/media/you/My Passport (2). Anything else is refused unread.
    if not RECOVERY_PATH.fullmatch(text) or '..' in Path(text).parts:
        raise RuntimeError('Recovery folder path is not a plain absolute path: ' + text)
    root = neko_common.plain_folder(text)
    if not root.is_dir():
        raise RuntimeError('Recovery source directory missing')
    return sorted(path for path, _size in neko_common.strict_files(root))


def stopped_cleanly(base, services):
    """After `compose stop`: each stopped service's container exists, no longer runs, and
    was not killed (exit 137 or out of memory). A forced stop can leave half-written app
    data, which a snapshot would copy faithfully. Same rule as the nightly app snapshot."""
    ids = command(base + ['ps', '-a', '-q', *services]).split()
    if len(ids) < len(services):
        raise RuntimeError('A stopped Immich service has no container; snapshot not taken')
    for row in json.loads(command(DOCKER + ['inspect', *ids])):
        state = row.get('State', {}) if isinstance(row, dict) else {}
        if state.get('Running') is not False:
            raise RuntimeError('Immich is still running after being stopped; snapshot not taken')
        if state.get('ExitCode') == 137 or state.get('OOMKilled'):
            raise RuntimeError(
                'Immich did not shut down cleanly (it was killed); snapshot not taken. Let it start and settle, then try again'
            )


def copy_verified(source, target):
    source = safe_path(source)
    target = safe_path(target)
    before = source.stat()
    if target.exists():
        raise RuntimeError('Recovery destination already exists; never overwrite')
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with source.open('rb') as inp, target.open('xb') as out:
        os.fchmod(out.fileno(), 0o600)
        shutil.copyfileobj(inp, out, 1024 * 1024)
        out.flush()
        os.fsync(out.fileno())
    after = source.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ino,
    ) or digest(source) != digest(target):
        raise RuntimeError('Recovery source changed or copy checksum failed; incomplete copy retained')


def mounts(config):
    validate_config(config)
    neko_common.verify_storage(config)


@contextmanager
def lock(config, changes_apps=True, patient=None, limit=1800, asking=False):
    """The shared lock that backups and monthly updates hold too. A monthly update can
    start (and fail, keeping its journal) while this waits, so whatever changes or starts
    apps checks for an unfinished update again once the lock is held, right before it
    begins. Docker re-attachment and backup repair (changes_apps=False) stay allowed:
    they may be what lets a stuck update finish. The download VPN's switch takes it with
    changes_apps=False too, and checks for an unfinished job itself, to say so in the
    dashboard's words (download_vpn.apply_once). `asking`: the run asks the person
    things on the way, and lets the lock go while each question waits (set_aside)."""
    # The SSD folder comes from the settings file, so it is checked first (a plain absolute
    # path, no symlinks, not a system folder) and only the checked path is looked at.
    mount = neko_common.plain_folder(config['data_mount'])
    path = safe_path(mount / 'installer/recovery.lock')
    # The installer folder is made only on the mounted SSD: with the SSD missing it would
    # be made on the system disk underneath (a lock the backups never see, and a folder
    # that later stops the SSD's own mount there).
    if not path.parent.is_dir() and not mounted_here(mount):
        raise RuntimeError(f'The apps drive is not open at {mount}. Connect it, or restart the server, then try again')
    path.parent.mkdir(parents=True, exist_ok=True)
    if patient is None:
        patient, limit = how_patient(limit)
    with path.open('a') as stream:
        os.fchmod(stream.fileno(), 0o600)
        taken(stream, patient, limit, changes_apps)
        if asking:
            HELD.append((stream, changes_apps))
        try:
            yield
        finally:
            if asking:
                HELD.remove((stream, changes_apps))


# The shared lock while a run that asks the person holds it (lock with asking): let go
# while a question waits for its answer (set_aside).
HELD = []


def taken(stream, patient, limit, changes_apps):
    """The shared lock taken, and with changes_apps no unfinished monthly update left."""
    wait_for(stream, patient, limit)
    if changes_apps:
        blocked = neko_common.pending_maintenance(
            neko_common.MAINTENANCE_JOURNAL, 'Setup stopped before changing anything else.'
        )
        if blocked:
            raise RuntimeError(blocked)


@contextmanager
def set_aside():
    """While a question waits for the person, the lock taken with asking is let go: a
    nightly backup is not held up by a question left open overnight. It is taken again
    before the run goes on, after a backup or monthly update that started meanwhile
    however long that takes, so the step is not failed half-way; Ctrl+C ends the run
    without waiting for it. Not taken back (an unfinished monthly update found once it
    is held), the whole run ends (setup_progress.RunEnds, which no step's own error
    handling and no program run inside setup catches) rather than going on without
    the lock."""
    held = list(HELD)
    for stream, _ in held:
        fcntl.flock(stream, fcntl.LOCK_UN)
    try:
        yield
    except KeyboardInterrupt:
        held = []
        raise
    finally:
        for stream, changes_apps in held:
            try:
                taken(stream, True, None, changes_apps)
            except RuntimeError as error:
                raise setup_progress.RunEnds(str(error)) from None


def guarded(context, step):
    """A setup step that changes apps: previewed as it is; applied only with the drives
    checked and the shared lock held (modules/media and modules/photos run this way)."""
    if not context.apply:
        return step(context)
    mounts(context.config)
    with lock(context.config):
        return step(context)


def how_patient(limit):
    """(patient, limit) for a run that did not say: a run at a terminal waits; so does the
    setup a Drives job runs again, for the seconds it gives (neko_common.LOCK_WAIT)."""
    try:
        given = int(os.environ.get(neko_common.LOCK_WAIT, ''))
    except ValueError:
        given = 0
    if given > 0:
        return True, given
    return sys.stdin.isatty(), limit


# Said by every program that takes the lock (setup, account-setup.py, the recovery menu,
# reattach), so it names no one command: "run install.sh again" would be wrong for the
# person who ran account-setup.py or the recovery menu.
BUSY = (
    'A NekoServer backup, update or monthly check is running right now (the Backups page of the dashboard shows '
    'which one). Wait for it to finish (usually under an hour), then run the same command again.'
)


class Busy(RuntimeError):
    """The shared lock is held by a backup or monthly update (said in BUSY's words)."""


def say_waiting(limit):
    """Tell the person the run waits for the lock, and for how long at most (`limit` seconds,
    None: as long as it takes)."""
    print(
        'Waiting for a NekoServer backup, update or monthly check that is running right now to finish '
        + (f'(up to {limit // 60} minutes)...' if limit is not None else '(your answers are kept)...'),
        flush=True,
    )


def wait_for(stream, patient, limit=1800, sleep=None):
    """Take the shared lock. Night-time backups hold it too: an interactive run waits
    for them (up to `limit` seconds, or with None as long as they take, saying so)
    instead of failing with a puzzling error."""
    import time

    sleep = sleep or time.sleep
    waited = 0
    while True:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if not patient or (limit is not None and waited >= limit):
                raise Busy(BUSY) from None
            if waited == 0:
                say_waiting(limit)
            sleep(5)
            waited += 5


def require_root():
    if os.geteuid() != 0:
        raise RuntimeError('This change needs the administrator: run the same command again with  sudo  in front')


def host_supported():
    import host

    return platform.machine() == 'x86_64' and host.supported()


def checkpoint(config, apply=False):
    mounts(config)
    info = json_command(DOCKER + ['info', '--format', '{{json .}}'])
    target = str(Path(config['data_mount']) / 'docker-engine')
    version = info.get('ServerVersion', '')
    # The version may carry a package suffix (openSUSE's Docker says "29.7.2_ce"): read as
    # the reattach reads it, by its leading numbers.
    if (
        info.get('DockerRootDir') != target
        or info.get('Driver') != 'overlay2'
        or 'io.containerd.snapshotter' in json.dumps(info.get('DriverStatus'))
        or docker_release(version) is None
    ):
        raise RuntimeError(
            'Checkpoint supports verified classic overlay2 Docker on the apps drive only'
            f' (found: driver {info.get("Driver")}, root {info.get("DockerRootDir")}, version {version or "unknown"})'
        )
    result = {
        'format': 'neko-host-checkpoint-v1',
        'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'version': VERSION,
        'architecture': platform.machine(),
        'docker_version': version,
        'driver': 'overlay2',
        'docker_root': target,
        'storage': copy.deepcopy(config['storage']),
        'data_mount': config['data_mount'],
        'media_mount': config['media_mount'],
        'uid': config.get('media', {}).get('uid', 1000),
        'gid': config.get('media', {}).get('gid', 1000),
    }
    if apply:
        require_root()
        atomic_json(Path(config['data_mount']) / 'installer/host-checkpoint.json', result)
    return result


def verify_bundle(bundle, config):
    bundle = safe_path(bundle)
    manifest = json.loads(safe_path(bundle / 'release-manifest.json').read_text())
    entries = manifest.get('sha256')
    if (
        not isinstance(entries, dict)
        or not entries
        or not all(x in entries for x in ('installer.py', 'neko_common.py', 'modules/docker.py'))
    ):
        raise RuntimeError('Incomplete preserved installer manifest')
    for name, expected in entries.items():
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts or not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise RuntimeError('Invalid preserved installer checksum entry')
        if digest(bundle / rel) != expected:
            raise RuntimeError('Preserved installer checksum mismatch')
    saved = json.loads(safe_path(bundle / CONFIG_NAME).read_text())
    differ = differing(saved, config, ('data_mount', 'media_mount', 'storage'))
    if differ:
        raise RuntimeError(
            f'the settings you named do not name the same drives as the settings kept with NekoServer on the apps drive '
            f'({bundle / CONFIG_NAME}): {differ} differ. They may be another server\'s settings, or older ones. '
            f'Nothing was changed. Run the same command with  --config {bundle / CONFIG_NAME}'
        )
    return manifest['version']


def differing(saved, config, keys):
    """The settings among `keys` whose values differ between `saved` and `config`, named
    for a person ("storage" is the drives), or ''. Said in the refusals that compare the
    settings with what the SSD keeps, so the person learns what differs (the drives of
    another server, say), not only that something does."""
    words = {'storage': 'the drives (storage)', 'data_mount': 'data_mount', 'media_mount': 'media_mount'}
    return listing([words.get(key, key) for key in keys if saved.get(key) != config.get(key)])


def docker_release(text):
    """(major, minor, patch) from 'Docker version 29.9.2, build x' or '29.9.2', else None."""
    match = re.search(r'(\d{1,9})\.(\d{1,9})\.(\d{1,9})', text or '')  # bounded: no backtracking blow-up
    return tuple(int(n) for n in match.groups()) if match else None


def docker_new_enough(found, saved):
    """This Docker can take the store over: the version that last ran it (recorded in the
    host checkpoint), or a newer one, as the OS's own updates move Docker on over the same
    store; never an older one, which may not read it."""
    have, want = docker_release(found), docker_release(saved)
    if have is None or want is None:
        return found == saved or found.startswith('Docker version ' + saved + ',')
    return have >= want


def tool_path(config, name=RECOVER_TOOL):
    """This release's recovery tool as the person types it: the copy kept on the SSD."""
    return f"{config.get('data_mount', '/srv/nekoserver')}/installer/releases/v{VERSION}/{name}"


def runtime_problem(bundle, runs=None):
    """Why the NekoServer program kept with this release on the SSD cannot be Docker's
    start guard on this Linux, or None. It was built on the PC that set the server up: one
    built on a newer Linux (Arch, Ubuntu 24.04, Fedora) may not start on an older one
    (Debian 12), and Docker would then never start."""
    binary = Path(bundle) / 'runtime/bin' / native_runtime.NAME
    if (runs or native_runtime.runs_here)(binary):
        return None
    return filled(
        'The NekoServer program kept on the apps drive ({binary}) was built on the earlier Linux and does not start '
        'on this one, so Docker could not be started with it. Nothing was changed. Run  sudo bash install.sh  with '
        'your settings first: it builds the program for this Linux and puts it in place of the kept copy (it stops '
        'at the Docker step, which is expected). Then run reattach again.',
        binary=technical(str(binary)),
    )


# Docker's two systemd units: the service, and the socket that would start it again on demand.
DOCKER_UNITS = ('docker.service', 'docker.socket')


def install_docker(config, apply=False, family=None):
    """Docker's packages for this Linux, installed the way setup installs them (Docker's
    own repository on Debian, Ubuntu, Fedora and RHEL; the system's on Arch and openSUSE),
    and left stopped: a fresh Docker that starts would make its own empty store, and the
    reattach step starts Docker itself, from the SSD."""
    import host

    family = family or host.current()
    if not apply:
        return {
            'status': 'needs_setup',
            'reason': f'Preview: installs Docker and its Compose plugin for {family.label} and keeps them '
            'stopped. Run again with --apply to install them',
        }
    require_root()
    installed = family.install(['docker', 'docker-compose'])
    still = [
        unit
        for unit in DOCKER_UNITS
        if subprocess.run(
            ['systemctl', 'is-active', '--quiet', unit], capture_output=True, timeout=15, check=False
        ).returncode
        == 0
    ]
    if still:
        raise RuntimeError(
            filled(
                'Docker is running ({units}). Stop it before reattaching:  {command}',
                units=listing([technical(unit) for unit in still]),
                command=technical('sudo systemctl stop ' + ' '.join(DOCKER_UNITS)),
            )
        )
    return {
        'status': 'needs_setup',
        'installed': installed,
        'reason': filled(
            'Docker is installed and stopped. Next, run:  {command}',
            command=technical(f'sudo python3 {tool_path(config)} reattach'),
        ),
    }


def docker_installed(config):
    """The Docker client and daemon programs are there."""
    if not (shutil.which('docker') and shutil.which('dockerd')):
        raise RuntimeError(
            filled(
                'Docker is not installed on this Linux yet. Install it (it is kept stopped) with  {command}  and '
                'run this again',
                command=technical(f'sudo python3 {tool_path(config)} install-docker --apply'),
            )
        )


def docker_ready(config, wanted):
    """Docker is installed, the version that last ran the store (`wanted`) or newer, and
    stopped: reattach starts it itself, from the SSD."""
    docker_installed(config)
    for argv in (DOCKER + ['--version'], ['dockerd', '--version']):
        installed = command(argv).strip()
        if not docker_new_enough(installed, wanted):
            raise RuntimeError(
                f'Install Docker {wanted} or newer (client and daemon) before reattachment: the apps last '
                f'ran with Docker {wanted}, and an older one may not read their store. This server has: {installed}. '
                'A Docker from the system\'s own packages (docker.io on Debian) is often older: remove it '
                '(sudo apt remove docker.io) and install Docker\'s own with  sudo python3 '
                + tool_path(config)
                + ' install-docker --apply'
            )
    for unit in DOCKER_UNITS:
        result = subprocess.run(
            ['systemctl', 'is-active', '--quiet', unit], capture_output=True, timeout=15, check=False
        )
        if result.returncode == 0:
            raise RuntimeError(
                'Stop Docker service and socket before reattachment:  sudo systemctl stop ' + ' '.join(DOCKER_UNITS)
            )


def saved_checkpoint(config, bundle):
    """The record of the old server on the SSD (installer/host-checkpoint.json), read and
    checked against this PC and the settings: the same kind of PC and Docker store, the
    same drives and the same media account. A record that differs is refused, said plainly."""
    record = Path(config['data_mount']) / 'installer/host-checkpoint.json'
    # The drive's folder comes from the settings, a file: the record is read only as a .json
    # file, by its real path (as source_import reads the source list).
    real = os.path.realpath(safe_path(record))
    if not (real.startswith(os.sep) and real.endswith('.json')):
        raise RuntimeError(f'the record on the apps drive ({record}) is not a .json file. Nothing was changed.')
    with open(real, encoding='utf-8') as handle:
        saved = json.loads(handle.read())
    kept = Path(bundle) / CONFIG_NAME
    if (
        saved.get('format') != 'neko-host-checkpoint-v1'
        or saved.get('architecture') != platform.machine()
        or saved.get('driver') != 'overlay2'
    ):
        raise RuntimeError(
            f'the record on the apps drive ({record}) is not one this tool can use: it was made on another kind of PC '
            f'({saved.get("architecture") or "unknown"}, this one is {platform.machine()}) or for another kind of '
            'Docker store. Reattaching works only on the same kind (RECOVERY.md, "Replace the OS and reattach the '
            'existing store"). Nothing was changed. Set the apps up again with  sudo bash install.sh  and get your '
            'things back with  sudo bash install.sh --recover .'
        )
    differ = differing(saved, config, ('storage', 'data_mount', 'media_mount'))
    if differ:
        raise RuntimeError(
            f'the record on the apps drive ({record}) was made for other drives than your settings name: {differ} differ. '
            'These may be another server\'s drives, or the settings older ones. Nothing was changed. Use the '
            f'settings of the server these drives come from:  --config {kept}'
        )
    media = config.get('media', {})
    named, recorded = (media.get('uid', 1000), media.get('gid', 1000)), (saved.get('uid'), saved.get('gid'))
    if named != recorded:
        raise RuntimeError(
            f'your settings name the media account {named[0]}:{named[1]}, but the apps\' files on this drive belong '
            f'to {recorded[0]}:{recorded[1]} (the record {record}). Reattaching never changes who owns files. '
            f'Nothing was changed. Use the settings of the server these drives come from:  --config {kept}'
        )
    return saved


def reattach_command(config):
    """The command that reattaches for real, with the apps drive's UUID as its confirmation."""
    return f"sudo python3 {tool_path(config)} reattach --apply --confirm {config['storage']['data_ssd']['uuid']}"


def reattach(config, bundle, apply=False, confirm=''):
    mounts(config)
    verify_bundle(bundle, config)
    problem = runtime_problem(bundle)
    if problem:
        raise RuntimeError(problem)
    saved = saved_checkpoint(config, bundle)
    target = Path(config['data_mount']) / 'docker-engine'
    if saved.get('docker_root') != str(target) or not target.is_dir() or not any(target.iterdir()):
        raise RuntimeError('Expected persistent Docker store is missing or empty')
    if not host_supported():
        import host

        raise RuntimeError(
            filled(
                'Automatic reattachment supports x86_64 {families}. This server runs something else, so follow the '
                'steps in RECOVERY.md by hand',
                families=listing([f.label for f in host.FAMILIES], 'or'),
            )
        )
    docker_ready(config, saved['docker_version'])
    daemon = safe_path(Path('/etc/docker/daemon.json'))
    desired = docker_module.prepare_daemon_config(daemon, target)
    default = safe_path(Path('/var/lib/docker'))
    # Docker's own empty folder tree (made on its first start) is no data: the same test as setup.
    if default.exists() and docker_module.store_in_use(default):
        raise RuntimeError('Default Docker store contains data; manual migration required')
    override = safe_path(DOCKER_STORAGE_DROPIN)
    if override.exists() and not override.read_text().startswith(OWN_FILE_MARK + '\n'):
        raise RuntimeError('Unmanaged Docker guard preserved; review it first')
    if not apply:
        return {
            'status': 'needs_setup',
            'reason': filled(
                'Preview passed; nothing was changed. To reattach for real, run:  {command}',
                command=technical(reattach_command(config)),
            ),
            'docker_version': saved['docker_version'],
        }
    require_root()
    if confirm != config['storage']['data_ssd']['uuid']:
        raise RuntimeError(
            filled(
                'Nothing was changed: reattaching needs the UUID of your apps drive after --confirm, as a check '
                'that it is the right drive. Run:  {command}',
                command=technical(reattach_command(config)),
            )
        )
    with lock(config, changes_apps=False):
        start_reattached(config, daemon, desired, saved)
    return {
        'status': 'needs_setup',
        'reason': 'Docker store reattached and running. Next: run  sudo bash install.sh  to set up the rest '
        'of this Linux again (timers, network, TV), then open each app and check your photos, music and videos (RECOVERY.md, step 6)',
    }


def start_reattached(config, daemon, desired, saved):
    """Docker set to the SSD's store and started, under the lock; stopped again when it
    does not run as the record says it must."""
    # Recheck disk identities immediately before writing OS configuration.
    mounts(config)
    # Docker's start guard is a runtime copy on the SSD: where SELinux is on, its label
    # (selinux_policy) must be known before it is written, or systemd refuses to run it.
    selinux_policy.setup(config)
    docker_module.install_storage_guard(config)
    atomic_write(daemon, json.dumps(desired, indent=2) + '\n', 0o644)
    try:
        # A start tried by hand earlier (and refused) leaves systemd's "started too
        # often" count behind, which would refuse this start too.
        subprocess.run(['systemctl', 'reset-failed', *DOCKER_UNITS], capture_output=True, timeout=30, check=False)
        command(['systemctl', 'enable', '--now', 'docker'], docker_module.DOCKER_STARTS)
        actual = checkpoint(config)
        if not docker_new_enough(actual['docker_version'], saved['docker_version']):
            raise RuntimeError('Running Docker is older than the checkpoint')
        # The store runs with this Docker now: the record names it from here on.
        checkpoint(config, apply=True)
    except BaseException:
        # A failed adoption must not keep a mismatched daemon running.
        stopped = subprocess.run(['systemctl', 'stop', *DOCKER_UNITS], capture_output=True, timeout=30, check=False)
        if stopped.returncode:
            raise RuntimeError(
                'Post-start verification failed and Docker could not be stopped; inspect service/socket locally'
            ) from None
        raise


def on_ssd(config, *parts):
    """`parts` below the app SSD, with no symlink along the way, and proved to lie on the
    SSD with every link followed (the SSD's path comes from the settings file)."""
    safe_path(Path(config['data_mount']).joinpath(*parts))
    data = os.path.realpath(config['data_mount'])
    path = os.path.realpath(os.path.join(data, *parts))
    if not path.startswith(data + os.sep):
        raise RuntimeError('Refusing a path that leaves the apps drive: ' + path)
    return path


def compose_args(config):
    compose = on_ssd(config, 'compose', 'immich', 'compose.yaml')
    env = on_ssd(config, 'compose', 'immich', '.env')
    if not os.path.isfile(compose) or not os.path.isfile(env):
        raise RuntimeError('Existing Immich manifest and environment required')
    return DOCKER + ['compose', '-p', 'neko-immich', '-f', compose, '--env-file', env]


def validate_model(model, upload, database, ask=None):
    """The Immich Compose file a snapshot covers and a restore test rebuilds, with its photos
    at `upload` and its database at `database`: checked by the runtime (check-compose
    --upload --database, maintenance.rs snapshot_ok), with the update's own rules, so a file
    the update installs is never one a snapshot refuses. The rules live once, in the
    runtime: a second copy here would drift from them."""
    import tempfile

    import native_runtime

    with tempfile.TemporaryDirectory(prefix='neko-compose-') as work:
        path = Path(work) / 'model.json'
        path.write_text(json.dumps(model))
        args = ['check-compose', '--model', str(path), '--upload', str(upload), '--database', str(database)]
        code, said = (ask or native_runtime.ask_runtime)(Path(__file__).resolve().parent, {}, args)
    if code != 0:
        raise RuntimeError(native_runtime.reason_of(said, f'the Compose check stopped (exit {code})'))
    return model['services']


def freeze_images(base, model):
    model = copy.deepcopy(model)
    for name, service in model['services'].items():
        ids = command(base + ['ps', '-a', '-q', name]).split()
        if len(ids) != 1:
            raise RuntimeError('Exactly one existing Immich container per service is required')
        image = command(DOCKER + ['inspect', '--format', '{{.Image}}', ids[0]]).strip()
        user = command(DOCKER + ['image', 'inspect', '--format', '{{.Config.User}}', image]).strip()
        if user not in ('', '0', 'root', '0:0', 'root:root'):
            raise RuntimeError('Non-root image permissions require manual isolated recovery')
        values = json_command(DOCKER + ['image', 'inspect', '--format', '{{json .RepoDigests}}', image])
        if (
            not isinstance(values, list)
            or not values
            or not re.fullmatch(r'[A-Za-z0-9./:_-]+@sha256:[0-9a-f]{64}', values[0])
        ):
            raise RuntimeError('Immich image lacks an immutable repository digest')
        service['image'] = values[0]
    return model


def within(path, parent):
    return path == parent or parent in path.parents


def new_folder(config, path, kind):
    path = mount_path(path)
    parents = [Path(config['data_mount']) / kind, Path(config['media_mount']) / kind]
    if not any(path.parent == p for p in parents):
        raise RuntimeError(
            filled('Use a new folder directly inside {kind} on the apps drive or the media drive', kind=technical(kind))
        )
    if path.exists():
        raise RuntimeError('Recovery destination exists; use a new empty name')
    return path


def enough_space(path, required):
    ancestor = path
    while not ancestor.exists():
        ancestor = ancestor.parent
    if shutil.disk_usage(ancestor).free < required + 100 * 1024 * 1024:
        raise RuntimeError('Insufficient free space for recovery copy plus reserve')


def dump_complete(path):
    """A disk that fills up mid-dump can leave a cut-off file even when every program
    reports success; pg_dump ends a finished plain dump with this line."""
    with open(path, 'rb') as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 4096))
        return b'-- PostgreSQL database dump complete' in stream.read()


def snapshot_plan(config, destination):
    """Read what the snapshot records: Compose settings, the pinned Immich version, the
    exact images and the running services. On --apply this runs only while holding the
    shared lock, so a monthly update cannot change any of it before the copy is made."""
    mounts(config)
    base = compose_args(config)
    model = json_command(base + ['config', '--format', 'json'])
    upload = safe_path(neko_common.photo_library(config))
    database = safe_path(Path(config['data_mount']) / 'appdata/immich/postgres')
    validate_model(model, upload, database)
    version = None
    with open(on_ssd(config, 'compose', 'immich', '.env')) as stream:
        settings = stream.read()
    for line in settings.splitlines():
        if line.startswith('IMMICH_VERSION='):
            version = line.split('=', 1)[1]
    if not isinstance(version, str) or not re.fullmatch(r'v\d+\.\d+\.\d+', version):
        raise RuntimeError('A pinned Immich version is required')
    destination = new_folder(config, destination, 'recovery-snapshots')
    files = regular_files(upload)
    dbfiles = regular_files(database)
    enough_space(destination, sum(p.stat().st_size for p in files) + 2 * sum(p.stat().st_size for p in dbfiles))
    model = freeze_images(base, model)
    running = command(base + ['ps', '--status', 'running', '--services']).split()
    if 'database' not in running or any(x not in SERVICES for x in running):
        raise RuntimeError('Immich database must be running with only standard services')
    resume = sorted(set(running) - {'database'})
    return base, model, upload, database, version, destination, files, resume


# A manual snapshot stops Immich's services; this record (and a boot hook while it
# exists) restarts them if the machine stopped before the snapshot could, such as after
# a power cut or a killed process, where no `finally` runs.
SNAPSHOT_RESUME = neko_common.RECOVERY['immich_snapshot'][0]
SNAPSHOT_HOOK = neko_common.SYSTEMD_UNITS / 'nekoserver-immich-snapshot-resume.service'


def hook_command(config, config_path):
    """What the boot hook runs. The installer bundle that setup preserved on the app SSD
    (with its configuration copy) is preferred: it stays where it is, while the folder
    setup was run from may be moved, renamed or deleted before the next boot."""
    bundle = Path(config['data_mount']) / 'installer/releases' / ('v' + VERSION)
    script, settings = bundle / RECOVER_TOOL, bundle / CONFIG_NAME
    if not (script.is_file() and settings.is_file()):
        script, settings = Path(__file__).resolve().with_name(RECOVER_TOOL), Path(config_path).resolve()
    return ' '.join(systemd_arg(a) for a in ('/usr/bin/python3', script, '--config', settings, 'resume'))


def snapshot_hook(config, config_path):
    """Runs once at boot, only while a restart is still owed."""
    return (
        '[Unit]\nDescription=NekoServer: restart Immich after an interrupted manual snapshot\n'
        'Wants=docker.service\nAfter=docker.service\nRequiresMountsFor='
        + systemd_arg(mount_path(config['data_mount']))
        + '\n'
        'ConditionPathExists=' + str(SNAPSHOT_RESUME) + '\n[Service]\nType=oneshot\n'
        # Room for resume's wait for the lock (RESUME_WAIT), and its start of Immich after.
        'TimeoutStartSec=' + str(RESUME_WAIT + 1800) + '\n'
        'ExecStart=' + hook_command(config, config_path) + '\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )


def owe_restart(config, config_path, services):
    """Record the services to restart, and the boot hook, before any of them stops."""
    neko_common.ensure_directory(SNAPSHOT_RESUME.parent, 0o700)
    atomic_json(
        SNAPSHOT_RESUME, {'format': 'neko-immich-snapshot-resume-v1', 'project': 'neko-immich', 'services': services}
    )
    atomic_write(SNAPSHOT_HOOK, snapshot_hook(config, config_path), 0o644)
    command(['systemctl', 'daemon-reload'])
    command(['systemctl', 'enable', '--quiet', SNAPSHOT_HOOK.name])


# Longer than the snapshot's stop of a service (`stop -t 60`): a stop the daemon still
# carries out after its command ended is over by then.
STOP_SETTLE = 75


def restart_owed(config, base=None, sleep=time.sleep):
    """Start the recorded services again and check that they run; only then is the
    record (and the boot hook) removed. Otherwise both stay for the next boot or
    `recover.py resume`.

    A recorded service still running when this begins may have an earlier stop on its way
    (Docker goes on stopping a container after `docker compose stop` timed out or was cut
    off): it is waited out (STOP_SETTLE), started again and checked once more before the
    record goes, so that stop cannot leave Immich off with nothing to start it."""
    if not SNAPSHOT_RESUME.exists():
        return []
    try:
        saved = json.loads(SNAPSHOT_RESUME.read_text())
        listed = saved['services']
        if (
            saved.get('format') != 'neko-immich-snapshot-resume-v1'
            or not isinstance(listed, list)
            or not set(listed) <= SERVICES - {'database'}
        ):
            raise ValueError
        # Names taken from Immich's fixed service list, not from the file's own text.
        services = [name for name in sorted(SERVICES) if name in listed]
    except (OSError, ValueError, KeyError, TypeError):
        raise RuntimeError('Unreadable record of Immich services to restart: ' + str(SNAPSHOT_RESUME)) from None
    base = base or compose_args(config)

    def running_now():
        return set(command(base + ['ps', '--status', 'running', '--services']).split())

    pending = bool(set(services) & running_now())
    if services:
        command(base + ['start', *services], 180)
    if pending:
        sleep(STOP_SETTLE)
        command(base + ['start', *services], 180)
    running = running_now()
    if not set(services) <= running:
        raise RuntimeError(
            filled(
                'Immich did not start again ({services}). NekoServer tries again at the next start of the server; '
                'to try now, run:  {command}',
                services=listing([technical(name) for name in sorted(set(services) - running)]),
                command=technical(
                    f"sudo python3 {Path(config['data_mount']) / 'installer/releases' / ('v' + VERSION) / RECOVER_TOOL} "
                    'resume'
                ),
            )
        )
    if SNAPSHOT_HOOK.exists():
        command(['systemctl', 'disable', '--quiet', SNAPSHOT_HOOK.name])
        SNAPSHOT_HOOK.unlink()
        command(['systemctl', 'daemon-reload'])
    SNAPSHOT_RESUME.unlink()
    return services


RESUME_WAIT = 3 * 3600  # as the runtime's own resumes wait for the lock


def resume(config):
    """Restart Immich after a manual snapshot that was cut off (boot hook / recover.py resume).
    It waits for the lock, also with no one at the keyboard: at boot a nightly backup that
    caught up often holds it, and giving up at once would leave Immich stopped until the
    next restart."""
    require_root()
    with lock(config, patient=True, limit=RESUME_WAIT):
        mounts(config)
        return {'status': 'pass', 'reason': 'Immich services running', 'restarted': restart_owed(config)}


@contextmanager
def restarted_after(config, base, resume):
    """Whatever was running runs again afterwards, also when stopping failed half-way. If
    that fails too, the snapshot's own reason stays the one reported, with this beside it."""
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        if resume:
            restart_again(config, base, failed)


def restart_again(config, base, failed):
    """Immich started again after a snapshot. When the snapshot itself failed, a failed
    restart is said (with how to retry it) instead of hiding why the snapshot failed."""
    try:
        restart_owed(config, base)
    except Exception as exc:
        if not failed:
            raise
        print(
            f'Immich could not be started again ({exc}); start it with:  sudo python3 recover.py resume',
            file=sys.stderr,
        )


# Marks a snapshot or a rehearsal that is not usable yet.
INCOMPLETE = '.incomplete'
# A snapshot's own files, beside its copy of the photos and of the database folder: the
# database dump, Immich's Compose settings as they were, and the record of the rest.
SNAPSHOT_SQL = 'database.sql'
SNAPSHOT_COMPOSE = 'compose-resolved.json'
SNAPSHOT_RECORD = 'snapshot.json'


def snapshot(config, destination, apply=False, config_path=None):
    if not apply:
        plan = snapshot_plan(config, destination)
        version, files = plan[4], plan[6]
        return {
            'status': 'needs_setup',
            'reason': 'Preview only; nothing was changed. With --apply it pauses Immich, copies every photo and '
            'video and its database into the new folder, then starts Immich again. Run the same command with  --apply  added',
            'files': len(files),
            'immich_version': version,
        }
    require_root()
    with lock(config):
        # One cut off earlier: Immich runs again before anything else, but only once the
        # drives are checked to be the ones setup chose.
        mounts(config)
        restart_owed(config)
        # Everything recorded is read (and the drives re-checked) only now, under the lock.
        base, model, upload, database, version, destination, files, resume = snapshot_plan(config, destination)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination.mkdir(mode=0o700)
        atomic_json(
            destination / INCOMPLETE,
            {
                'reason': 'Snapshot is not usable until manifest publication',
                'source_project': 'neko-immich',
                'resume_services': resume,
            },
        )
        with restarted_after(config, base, resume):
            if resume:
                owe_restart(config, config_path or Path(__file__).with_name(CONFIG_NAME), resume)
                command(base + ['stop', '-t', '60', *resume], 180)
                stopped_cleanly(base, resume)
            # Rescan after writers stop, including all original/generated/profile/marker files.
            files = regular_files(upload)
            database_bytes = sum(p.stat().st_size for p in regular_files(database))
            enough_space(destination, sum(p.stat().st_size for p in files) + 2 * database_bytes)
            photo = destination / 'upload'
            photo.mkdir(mode=0o700)
            for directory in sorted(p for p in upload.rglob('*') if p.is_dir()):
                safe_path(directory)
                (photo / directory.relative_to(upload)).mkdir(parents=True, exist_ok=True, mode=0o700)
            for source in files:
                copy_verified(source, photo / source.relative_to(upload))
            sql = destination / SNAPSHOT_SQL
            with sql.open('xb') as output:
                os.fchmod(output.fileno(), 0o600)
                command(
                    base
                    + [
                        'exec',
                        '-T',
                        'database',
                        'sh',
                        '-ec',
                        'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-acl',
                    ],
                    1800,
                    stdout=output,
                )
                output.flush()
                os.fsync(output.fileno())
            if sql.stat().st_size < 100:
                raise RuntimeError('Database dump unexpectedly small')
            if not dump_complete(sql):
                raise RuntimeError('Database dump is incomplete (no end marker); the disk may be full')
            atomic_json(destination / SNAPSHOT_COMPOSE, model)
            entries = {
                str(p.relative_to(destination)): digest(p)
                for p in regular_files(destination)
                if p != destination / INCOMPLETE
            }
            metadata = {
                'format': FORMAT,
                'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                'immich_version': version,
                'source_upload': str(upload),
                'source_database': str(database),
                'database_bytes': database_bytes,
                'sha256': entries,
                'empty_directories': [str(p.relative_to(photo)) for p in sorted(photo.rglob('*')) if p.is_dir()],
            }
            atomic_json(destination / SNAPSHOT_RECORD, metadata)
            (destination / INCOMPLETE).unlink()
    return {
        'status': 'pass',
        'reason': 'Matched full-upload/database snapshot created; restore acceptance still required',
        'snapshot': str(destination),
        'files': len(files),
    }


def check_snapshot_files(path, entries):
    """Every file in the snapshot folder is one its record lists (`entries`: name to
    checksum), and each is read and compared with its checksum."""
    actual = {str(p.relative_to(path)) for p in regular_files(path)} - {SNAPSHOT_RECORD}
    if actual != set(entries):
        raise RuntimeError('Snapshot file inventory differs')
    for name, expected in entries.items():
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts or not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise RuntimeError('Invalid snapshot checksum entry')
        if digest(path / rel) != expected:
            raise RuntimeError('Snapshot checksum mismatch')


def snapshot_model(path, meta, entries):
    """Immich's Compose settings as the snapshot kept them, read once more and checked:
    unchanged since its checksum, for the folders the record names, every image pinned."""
    payload = (path / SNAPSHOT_COMPOSE).read_bytes()
    if hashlib.sha256(payload).hexdigest() != entries[SNAPSHOT_COMPOSE]:
        raise RuntimeError('Snapshot Compose changed during verification')
    model = json.loads(payload)
    if type(meta.get('database_bytes')) is not int or meta['database_bytes'] < 1:
        raise RuntimeError('Snapshot database size estimate missing')
    validate_model(model, Path(meta['source_upload']), Path(meta['source_database']))
    if not all(re.fullmatch(r'[A-Za-z0-9./:_-]+@sha256:[0-9a-f]{64}', s['image']) for s in model['services'].values()):
        raise RuntimeError('Snapshot images are not pinned by digest')
    return model


def verify_snapshot(path):
    path = safe_path(path)
    if (path / INCOMPLETE).exists():
        raise RuntimeError('Incomplete snapshot cannot be restored')
    meta = json.loads(safe_path(path / SNAPSHOT_RECORD).read_text())
    if meta.get('format') != FORMAT or not re.fullmatch(r'v\d+\.\d+\.\d+', meta.get('immich_version', '')):
        raise RuntimeError('Unsupported snapshot format/version')
    entries = meta.get('sha256')
    if not isinstance(entries, dict) or not {SNAPSHOT_SQL, SNAPSHOT_COMPOSE} <= set(entries):
        raise RuntimeError('Snapshot lacks database/Compose checksums')
    check_snapshot_files(path, entries)
    model = snapshot_model(path, meta, entries)
    dirs = meta.get('empty_directories', [])
    if not isinstance(dirs, list) or any(
        not isinstance(x, str) or Path(x).is_absolute() or '..' in Path(x).parts for x in dirs
    ):
        raise RuntimeError('Invalid snapshot directory inventory')
    return meta, model


def test_bridge(port):
    """The Linux name of a rehearsal's network (one per port, at most 15 characters), so
    the host firewall rules below can name it before it exists."""
    return f'neko-rt-{port}'


def clear_left_bridge(port, run=None):
    """An earlier restore test's network on this port, left by a test that failed or was
    stopped (its containers stopped, not removed), removed with those stopped containers:
    Docker refuses a second network with the same bridge name, so the next test on the port
    would fail at its start. A test still running is left alone (the port check said so
    before). Returns the projects cleared."""
    run = run or command
    cleared = []
    for network in run(DOCKER + ['network', 'ls', '--filter', 'name=neko-restore-', '-q']).split():
        found = json.loads(run(DOCKER + ['network', 'inspect', network]))
        details = found[0] if isinstance(found, list) and found else {}
        if (details.get('Options') or {}).get('com.docker.network.bridge.name') != test_bridge(port):
            continue
        project = (details.get('Labels') or {}).get('com.docker.compose.project', '')
        if not re.fullmatch(r'neko-restore-[0-9a-f]{12}', project):
            continue
        label = PROJECT_LABEL + project
        if run(DOCKER + ['ps', '-q', '--filter', label]).split():
            raise RuntimeError(f'An earlier restore test ({project}) still runs on its network; stop it first')
        stopped = run(DOCKER + ['ps', '-a', '-q', '--filter', label]).split()
        if stopped:
            run(DOCKER + ['rm', *stopped])
        run(DOCKER + ['network', 'rm', network])
        cleared.append(project)
    return cleared


# What the restored app may still do on its network: answer the connections made to it
# (the person opening it on the published port). Anything it starts itself is dropped:
# towards this PC (INPUT: Samba, SSH, the other apps' ports on all addresses) and through
# it (DOCKER-USER: the home network, other Docker networks, the internet).
FIREWALL_CHAINS = ('INPUT', 'DOCKER-USER')


def firewall_rule(chain, bridge, within_passes=True):
    # Through this PC: only towards somewhere else. Between the test's own containers
    # (Immich and its database, Redis and ML), traffic stays on the bridge, and Linux
    # passes it through the same chain when bridge netfilter is on (Docker turns it on):
    # without "! -o", the restored Immich could not reach its own database.
    within = ['!', '-o', bridge] if chain == 'DOCKER-USER' and within_passes else []
    return [
        chain,
        '-i',
        bridge,
        *within,
        '-m',
        'conntrack',
        '!',
        '--ctstate',
        'ESTABLISHED,RELATED',
        '-m',
        'comment',
        '--comment',
        'NekoServer restore test: no new connections from the restored app',
        '-j',
        'DROP',
    ]


def isolate_host(bridge, run=None):
    """Put the rehearsal network's host firewall rules in place (once: an existing one is
    kept), before anything starts on it. Fails closed: without them nothing starts."""
    run = run or (lambda argv: command(argv, 30))
    for chain in FIREWALL_CHAINS:
        rule = firewall_rule(chain, bridge)
        try:
            run(['iptables', '-C', *rule])
            continue
        except RuntimeError:
            pass
        try:
            run(['iptables', '-I', *rule])
        except RuntimeError as exc:
            raise RuntimeError(
                f'The restore test was not started: the firewall rule that keeps the restored app from reaching '
                f'this server and the network could not be added ({exc}). Docker must manage the firewall with iptables '
                '(its DOCKER-USER chain).'
            ) from None
    # An older rule for this network (within_passes=False) also dropped the traffic between
    # the test's own apps. It stays in the firewall until the PC restarts, so each copy of
    # it is removed here, once the right ones are in place (the network is never left open).
    for _ in range(20):
        try:
            run(['iptables', '-D', *firewall_rule('DOCKER-USER', bridge, within_passes=False)])
        except RuntimeError:
            break


def isolated_model(model, meta, workspace, port):
    # The restored app must not call out (to this PC, the home network, another app or
    # the internet), but the person has to open it from this PC. Docker publishes no
    # port for a container on an "internal" network (the monthly restore test uses one,
    # and asks the app from inside it), so this test network is an ordinary bridge
    # without IP masquerading, named, with host firewall rules (isolate_host) dropping
    # every connection the app starts itself: the published port works, nothing else does.
    result = {
        'services': {},
        'networks': {
            'default': {
                'driver_opts': {
                    'com.docker.network.bridge.enable_ip_masquerade': 'false',
                    'com.docker.network.bridge.name': test_bridge(port),
                }
            }
        },
    }
    validate_model(model, Path(meta['source_upload']), Path(meta['source_database']))
    for name, source in model['services'].items():
        result['services'][name] = isolated_service(name, source, workspace, port)
    return result


# What a service of the snapshot keeps in the rehearsal; its folders and ports are set anew.
KEPT_SETTINGS = (
    'image',
    'command',
    'entrypoint',
    'environment',
    'healthcheck',
    'shm_size',
    'stop_grace_period',
    'init',
)


def isolated_service(name, source, workspace, port):
    """One service of the snapshot's Compose settings as the rehearsal runs it: never
    restarted, its folders in the rehearsal's workspace, Immich itself on `port` of this PC."""
    service = {k: copy.deepcopy(source[k]) for k in KEPT_SETTINGS if k in source}
    service['restart'] = 'no'
    service['volumes'] = []  # filled below: the order of the keys is kept as before
    env = service.get('environment', {})
    if not isinstance(env, dict):
        raise RuntimeError('Canonical service environment required')
    for key in ('UPLOAD_LOCATION', 'DB_DATA_LOCATION'):
        env.pop(key, None)
    if name == 'immich-server':
        env['DB_HOSTNAME'] = 'database'
        env['REDIS_HOSTNAME'] = 'redis'
        env['IMMICH_MACHINE_LEARNING_URL'] = 'http://immich-machine-learning:3003'
        service['environment'] = env
    # Self-hosted integrations cannot call out through the internal test network.
    if any(value is not None and '$' in str(value) for value in env.values()):
        raise RuntimeError('Unresolved environment interpolation in snapshot')
    service['volumes'] = isolated_volumes(name, source, workspace)
    if name == 'immich-server':
        service['ports'] = [{'target': 2283, 'published': str(port), 'host_ip': '127.0.0.1', 'protocol': 'tcp'}]
    if 'depends_on' in source:
        if not isinstance(source['depends_on'], dict) or not set(source['depends_on']) <= SERVICES:
            raise RuntimeError('Unsupported service dependency')
        service['depends_on'] = copy.deepcopy(source['depends_on'])
    return service


def isolated_volumes(name, source, workspace):
    """A service's folders, each bound to its own folder in the rehearsal's workspace
    (the clock's /etc/localtime left out)."""
    volumes = []
    for volume in source.get('volumes', []):
        if volume.get('source') == '/etc/localtime':
            continue
        if name == 'immich-server':
            folder = workspace / 'upload'
        elif name == 'database':
            folder = workspace / 'postgres'
        else:
            folder = workspace / 'cache' / volume['source']
        volumes.append(
            {'type': 'bind', 'source': str(folder), 'target': volume['target'], 'bind': {'create_host_path': False}}
        )
    return volumes


def ready_database(base, attempts=60):
    for _ in range(attempts):
        try:
            command(
                base + ['exec', '-T', 'database', 'sh', '-ec', 'exec pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
                10,
            )
            return
        except RuntimeError:
            time.sleep(2)
    raise RuntimeError('Isolated database did not become ready')


def restored_tables(base):
    value = command(
        base
        + [
            'exec',
            '-T',
            'database',
            'sh',
            '-ec',
            "exec psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Atc \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'\"",
        ],
        30,
    ).strip()
    if not value.isdecimal() or int(value) < 1:
        raise RuntimeError('Restored database contains no verified application tables')
    return int(value)


def http_ready(port, seconds=600, clock=time.monotonic, sleep=time.sleep):
    """The isolated app answers its front page. A freshly imported Immich starts next to
    every app of the server, which can take several minutes; the wait is bounded by
    `seconds` (10 minutes), not by a number of tries."""
    opener = local_opener()
    deadline = clock() + seconds
    while True:
        try:
            with opener.open(f'http://127.0.0.1:{port}/', timeout=3) as response:
                if response.status == 200:
                    return True
        except urllib.error.HTTPError as exc:
            exc.close()
        except OSError:
            pass
        if clock() >= deadline:
            return False
        sleep(2)


def port_in_use(config, port, run=subprocess.run):
    """Why the restore-test port is taken. A restore test is left running for a person to
    check, so the usual holder is an earlier one: name it and say how to stop it."""
    try:
        shown = run(
            [*DOCKER, 'ps', '--filter', f'publish={port}', '--format', '{{.Label "com.docker.compose.project"}}'],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout.split()
    except (OSError, subprocess.SubprocessError):
        shown = []
    project = next((p for p in shown if re.fullmatch(r'neko-restore-[0-9a-f]{12}', p)), None)
    if not project:
        return f'Restore-test port {port} is already in use by another program; choose another with --port'
    for root in (config.get('data_mount'), config.get('media_mount')):
        for report in sorted(Path(root or '/nonexistent').glob('recovery-tests/*/restore-report.json')):
            try:
                if json.loads(report.read_text()).get('project') == project:
                    return (
                        f'An earlier restore test ({project}) is still running on port {port}, left for you to check. '
                        f'Stop it with  sudo docker --host unix:///var/run/docker.sock compose -p {project} -f {report.parent}/compose.json down  '
                        'and run this again, or choose another port with --port'
                    )
            except (OSError, ValueError):
                continue
    return (
        f'An earlier restore test ({project}) is still running on port {port}. Stop it with  '
        f'sudo docker stop $(sudo docker ps -q --filter label=com.docker.compose.project={project})  and run this again, or choose another port with --port'
    )


SEARCH_PATH_EMPTY = b"SELECT pg_catalog.set_config('search_path', '', false);"
SEARCH_PATH_PUBLIC = b"SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);"


def staged_sql(lines):
    """The lines of a database dump for the restore rehearsal: pg_dump's own statement that
    empties the search path is swapped for one that keeps "public", and nothing else is
    touched. Only that statement as a whole line of the dump's own SQL is swapped, never the
    same text inside the saved rows (an album description may hold it)."""
    in_rows = False  # between "COPY ... FROM stdin;" and "\.": the rows of a table
    for line in lines:
        bare = line.rstrip(b'\r\n')
        if in_rows:
            in_rows = bare != b'\\.'
        elif bare.startswith(b'COPY ') and bare.endswith(b' FROM stdin;'):
            in_rows = True
        elif bare == SEARCH_PATH_EMPTY:
            line = SEARCH_PATH_PUBLIC + line[len(bare) :]
        yield line


def check_test_port(config, port):
    """The rehearsal's port is an unprivileged one other than Immich's own, and free now."""
    if type(port) is not int or not 1024 <= port <= 65535 or port == 2283:
        raise RuntimeError('Use a distinct unprivileged restore-test port')
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            raise RuntimeError(port_in_use(config, port)) from None


def new_test_project():
    """A new Compose project name for the rehearsal, which no container or network has yet."""
    project = 'neko-restore-' + uuid.uuid4().hex[:12]
    for argv in (
        DOCKER + ['ps', '-a', '--filter', PROJECT_LABEL + project, '-q'],
        DOCKER + ['network', 'ls', '--filter', PROJECT_LABEL + project, '-q'],
    ):
        if command(argv).strip():
            raise RuntimeError('Restore project identity already exists')
    return project


def copy_photos(snapshot_path, workspace, meta):
    """The snapshot's photos and videos copied into the workspace, each compared with its checksum."""
    (workspace / 'upload').mkdir(mode=0o700)
    for name in meta.get('empty_directories', []):
        (workspace / 'upload' / name).mkdir(parents=True, exist_ok=True, mode=0o700)
    for source in regular_files(snapshot_path / 'upload'):
        target = workspace / 'upload' / source.relative_to(snapshot_path / 'upload')
        copy_verified(source, target)
        if digest(target) != meta['sha256'][str(source.relative_to(snapshot_path))]:
            raise RuntimeError('Snapshot photo changed after verification')


def make_service_folders(isolated):
    """Each folder the rehearsal's services are bound to, made in its workspace."""
    for service in isolated['services'].values():
        for volume in service['volumes']:
            safe_path(volume['source']).mkdir(parents=True, exist_ok=True, mode=0o700)


def staged_database(snapshot_path, workspace, meta):
    """The snapshot's database dump, made ready for the rehearsal's database in the
    workspace (restore.sql, private), and checked against its checksum before and after."""
    sql = workspace / 'restore.sql'
    if digest(snapshot_path / SNAPSHOT_SQL) != meta['sha256'][SNAPSHOT_SQL]:
        raise RuntimeError('Snapshot SQL changed after verification')
    with (snapshot_path / SNAPSHOT_SQL).open('rb') as inp, sql.open('xb') as out:
        os.fchmod(out.fileno(), 0o600)
        for line in staged_sql(inp):
            out.write(line)
        out.flush()
        os.fsync(out.fileno())
    if digest(snapshot_path / SNAPSHOT_SQL) != meta['sha256'][SNAPSHOT_SQL]:
        raise RuntimeError('Snapshot SQL changed during restore staging')
    return sql


def restore_test(config, snapshot_path, workspace, port=2284, apply=False, confirm=''):
    mounts(config)
    snapshot_path = safe_path(snapshot_path)
    meta, model = verify_snapshot(snapshot_path)
    workspace = new_folder(config, workspace, 'recovery-tests')
    if within(workspace, snapshot_path) or within(snapshot_path, workspace):
        raise RuntimeError('Restore workspace and backup must be separate')
    check_test_port(config, port)
    enough_space(workspace, sum(p.stat().st_size for p in regular_files(snapshot_path)) + 2 * meta['database_bytes'])
    isolated = isolated_model(model, meta, workspace, port)
    if not apply:
        return {
            'status': 'needs_setup',
            'reason': 'The snapshot checked out; nothing was changed. To build the separate test copy, run the same '
            'command again with  --apply --confirm RESTORE-ISOLATED  added',
            'immich_version': meta['immich_version'],
            'url': f'http://127.0.0.1:{port}/',
        }
    require_root()
    if confirm != 'RESTORE-ISOLATED':
        raise RuntimeError(
            'Nothing was changed: add  --confirm RESTORE-ISOLATED  to the command to build the separate test copy '
            '(it never touches your real Immich)'
        )
    with lock(config):
        # Under the lock: a second test started at the same time waits here, so it never
        # takes the first one's new network and containers (made, not yet started) for ones
        # a stopped test left.
        clear_left_bridge(port)
        project = new_test_project()
        workspace.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        workspace.mkdir(mode=0o700)
        atomic_write(workspace / INCOMPLETE, 'Restore rehearsal incomplete\n')
        base = DOCKER + ['compose', '-p', project, '-f', str(workspace / 'compose.json')]
        started = False
        try:
            copy_photos(snapshot_path, workspace, meta)
            make_service_folders(isolated)
            sql = staged_database(snapshot_path, workspace, meta)
            atomic_json(workspace / 'compose.json', isolated)
            command(base + ['config', '-q'])
            isolate_host(test_bridge(port))
            # Only fresh isolated Postgres starts before import; Immich cannot migrate it first.
            started = True
            command(base + ['up', '-d', '--no-deps', '--pull', 'missing', 'database'], 900)
            ready_database(base)
            with sql.open('rb') as inp:
                command(
                    base
                    + [
                        'exec',
                        '-T',
                        'database',
                        'sh',
                        '-ec',
                        'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction --set ON_ERROR_STOP=on -f -',
                    ],
                    1800,
                    stdin=inp,
                )
            tables = restored_tables(base)
            command(base + ['up', '-d', '--pull', 'missing'], 900)
            healthy = http_ready(port)
            result = {
                'status': 'needs_setup',
                'project': project,
                'immich_version': meta['immich_version'],
                'database_tables': tables,
                'http_ready': healthy,
                'url': f'http://127.0.0.1:{port}/',
                'reason': 'Isolated import completed; sign in, check original files/albums/video and deletion behavior before accepting recovery',
            }
            atomic_json(workspace / 'restore-report.json', result)
            if not healthy:
                raise RuntimeError(
                    f'The restored app did not answer at {result["url"]} within 10 minutes; its report is kept. '
                    f'See what it is doing with  sudo docker compose -p {project} ps  and  sudo docker compose -p {project} logs --tail 50'
                )
            (workspace / INCOMPLETE).unlink()
            return result
        except BaseException:
            if started:
                try:
                    command(base + ['stop'], 180)
                except Exception:
                    raise RuntimeError(
                        'Isolated restore failed and its test services could not be stopped; inspect the workspace project'
                    ) from None
            raise
