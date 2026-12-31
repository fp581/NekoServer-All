#!/usr/bin/env python3
"""Read-only deployment inspection. --save writes a report; --manual records witnessed tests."""

import argparse, hashlib, json, os, platform, re, shlex, subprocess, sys, time, uuid
from pathlib import Path
import status_checks as health
import download_vpn
import installer, recovery_tools
import gateway_checks, native_runtime
import guided_setup
import setup_progress
from translatable import filled, listed, technical
import host
import permission_checks
import os_checks
import neko_common
from modules import docker as docker_module, tv
from neko_common import (
    files_root,
    music_backed_up,
    without_stop,
    music_downloads,
    photo_library,
    VERSION,
    mount_path,
    safe_path,
    atomic_json,
    reading_max_age,
    local_opener,
    app_port,
    DOCKER_STORAGE_DROPIN,
    dashboard_port,
    checked_settings,
    default_settings,
    immich_wanted,
    media_steps_left_out,
    media_services,
    verify_storage,
)
from acceptance_summary import scope_digest, with_data_scope

STATES = {'pass', 'fail', 'needs_setup', 'warning', 'blocked'}
OPENER = local_opener()
ROOT = Path(__file__).resolve().parent


def peer_port(inspect):
    """qBittorrent's TORRENTING_PORT from a container's environment, if set."""
    for item in inspect.get('Config', {}).get('Env') or []:
        if isinstance(item, str) and item.startswith('TORRENTING_PORT='):
            value = item.split('=', 1)[1]
            return int(value) if value.isdecimal() else None
    return None


def peer_bindings(peer, config):
    """The only non-loopback publications allowed: the configured qBittorrent peer port."""
    if peer is None or peer != config.get('media', {}).get('torrent_port'):
        return set()
    return {f'{peer}/tcp', f'{peer}/udp'}


# The download VPN's container in qBittorrent's project, and the files it may read
# (compose/gluetun.yaml, download_vpn.py).
VPN_SERVICE = neko_common.SHARED['compose']['vpn']['service']
VPN_FILES = [download_vpn.FACTS[key] for key in ('control', 'wireguard', 'openvpn', 'user', 'password')]
# A container whose health check has not finished yet (Docker started it a moment ago):
# its check row says so in its own 'starting' field (still_starting: what readers such as
# gateway_tools and first_checkup test), and these words as its detail.
STARTING = 'Still starting: its health check has not finished yet.'
# The same for one that runs as setup set it up, but whose own health check reports a
# problem ('unhealthy').
UNHEALTHY = (
    'It runs as setup set it up, but its own health check reports a problem. A busy server can cause this for a few '
    'minutes. If it stays, open Help → An app is stopped or not responding on the dashboard.'
)
# And for one Docker said nothing about ('no_answer').
NO_ANSWER = (
    'Docker did not answer in time, so this could not be checked. The app may still work. Run this check again when the '
    'server is less busy.'
)
# A check row holds the one that applies as a field of its own. SETTLING: those that can
# pass in a moment without anyone doing anything (may_settle).
SETTLING = {'starting': STARTING, 'unhealthy': UNHEALTHY}
UNPASSED = {**SETTLING, 'no_answer': NO_ANSWER}
# Where Immich's containers see the photo library and the database (shared.json, the list
# the snapshot's Compose rules use).
IMMICH_TARGETS = {
    service: tuple(targets) for service, targets in neko_common.SHARED['immich_targets'].items() if service != '_about'
}


def item(key, name, status, detail):
    if status not in STATES:
        raise ValueError('Invalid acceptance state')
    return {'id': key, 'name': name, 'status': status, 'detail': detail}


def boot_id():
    try:
        value = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        return value if re.fullmatch(r'[a-f0-9-]{36}', value) else None
    except OSError:
        return None


def fingerprint(config, profile):
    # Retain a digest, never arbitrary configuration values/credentials in the report.
    clean = {k: config.get(k) for k in ('data_mount', 'media_mount', 'external_backup_mount', 'storage')}
    for group, keys in {
        'media': ('services', 'uid', 'gid', 'bind_ip'),
        'photos': ('deploy_immich', 'immich_version', 'external_backup_uuid', 'external_backup_fstype', 'archive_dir'),
        'dashboard': ('port',),
        'runtime': ('backend',),
        'networking': ('share_mode', 'tailnet_only', 'samba_media_write', 'shares'),
        'gateway': ('services', 'lan_ip', 'lan_cidr', 'confirmed_services'),
        'tv': ('user', 'keep_awake', 'bluetooth'),
        'heartbeat': ('interval_seconds',),
        'host_backup': ('user', 'steam', 'samba', 'extra_paths', 'minimum_free_gb', 'time'),
        'server_os': ('hdd_idle_minutes', 'hdd_policy', 'journal_disk_mb', 'journal_ram_mb', 'journal_retention_days'),
    }.items():
        clean[group] = {k: config.get(group, {}).get(k) for k in keys}
    clean['profile'] = profile
    clean['modules'] = config['profiles'].get(profile)
    clean = with_data_scope(clean, config)
    return hashlib.sha256(json.dumps(clean, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def properties(out):
    """`systemctl show`'s answer (one name=value per line) as a dict."""
    pairs = (line.split('=', 1) for line in out.splitlines() if '=' in line)
    return dict(pairs)


def retired_timer(unit):
    rc, out = health.run(['systemctl', 'show', unit, '--property=LoadState,ActiveState,UnitFileState'])
    fields = properties(out)
    return fields.get('LoadState') == 'not-found' or (
        rc == 0
        and fields.get('ActiveState') == 'inactive'
        and fields.get('UnitFileState') in ('disabled', 'masked', 'static')
    )


def service(unit):
    rc, out = health.run(['systemctl', 'show', unit, '--property=LoadState,ActiveState,UnitFileState'])
    fields = properties(out)
    return (
        rc == 0
        and fields.get('LoadState') == 'loaded'
        and fields.get('ActiveState') == 'active'
        and fields.get('UnitFileState') in ('enabled', 'enabled-runtime')
    )


# The name of the first automatic check, on the report and the dashboard.
CONFIGURATION_CHECK = 'Your settings'


def load_json(path):
    return health.read_json(path)


def docker_info(config):
    rc, out = health.run(recovery_tools.DOCKER + ['info', '--format', '{{json .}}'], health.DOCKER_ANSWERS)
    try:
        value = json.loads(out)
    except ValueError:
        return False, None
    if rc != 0 or not isinstance(value, dict):
        return False, None
    valid = (
        value.get('DockerRootDir') == str(Path(config['data_mount']) / 'docker-engine')
        and value.get('Driver') == 'overlay2'
        and 'io.containerd.snapshotter' not in json.dumps(value.get('DriverStatus'))
    )
    return valid, value.get('ServerVersion') if isinstance(value.get('ServerVersion'), str) else None


def shown_units(value):
    """The unit names in a list `systemctl show` printed. A name with an escaped character
    (`mnt-nekoserver\\x2dmedia.mount`, the usual media drive's) is printed as it is by an
    older systemd and quoted, with the backslash doubled, by a newer one (systemd 262 and
    later); both forms are read, or the Docker guard check fails on every such server."""
    try:
        return set(value.split()) | set(shlex.split(value))
    except ValueError:
        return set(value.split())


def guard_check(config):
    try:
        text = safe_path(DOCKER_STORAGE_DROPIN).read_text()
        command = next(line.split('=', 1)[1] for line in text.splitlines() if line.startswith('ExecStartPre='))
        args = shlex.split(command)
        if len(args) != 4 or args[2] != '--config':
            return False
        if args[1] != 'storage-guard':
            return False
        script = safe_path(args[0])
        runtime = script.parent
        if script.name != native_runtime.NAME or script.read_bytes() != native_runtime.payload(ROOT, config):
            return False
        root = Path(config['data_mount']) / 'installer/guards'
        if (
            runtime.parent != root
            or not re.fullmatch('v' + neko_common.RELEASE_NUMBER, runtime.name)
            or args[3] != str(runtime / 'storage.json')
        ):
            return False
        if load_json(runtime / 'storage.json') != {k: config[k] for k in ('data_mount', 'media_mount', 'storage')}:
            return False
        if text != docker_module.guard_contents(config, runtime):
            return False
        rc, out = health.run(
            ['systemctl', 'show', 'docker.service', '--property=ExecStartPre,RequiresMountsFor,BindsTo']
        )
        props = properties(out)
        units = [line.split('=', 1)[1] for line in text.splitlines() if line.startswith('BindsTo=')][0].split()
        return (
            rc == 0
            and command in props.get('ExecStartPre', '')
            and 'ignore_errors=no' in props.get('ExecStartPre', '')
            and all(config[k] in props.get('RequiresMountsFor', '').split() for k in ('data_mount', 'media_mount'))
            and all(u in shown_units(props.get('BindsTo', '')) for u in units)
        )
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, StopIteration, subprocess.SubprocessError):
        return False


# Where an app sees its library or store inside its container.
DATA = '/data'


def drive_problem(config, keys):
    """Why the drives under `keys` are not the ones setup chose, or None: the runtime's own
    check (check-drives: UUID, filesystem, Btrfs subvolume, the NAS disk's WWN, no copy
    connected, two filesystems), the one every job makes, so this check never passes a
    drive the backups refuse. The SSD and the HDD must also take new files: the right
    drive, turned read-only by Linux after write errors, is not good enough. The USB drive is
    judged by its identity alone (the recovery menu leaves it mounted read-only)."""
    try:
        verify_storage(config, keys, writable='usb' not in keys)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        return str(exc) or 'The check of the drives could not run.'
    return None


def job_states(config, ask=None):
    """(states, None) or (None, why): the backups', the outage monitor's and the phone
    alerts' states as the dashboard shows them, worked out by the runtime
    (`nekoserver-runtime job-states`, collect.rs). The rules live there only, so this check
    and the dashboard never disagree."""
    import tempfile

    try:
        with tempfile.TemporaryDirectory(prefix='neko-jobs-') as work:
            path = Path(work) / 'settings.json'
            path.write_text(json.dumps(config))
            code, said = (ask or native_runtime.ask_runtime)(ROOT, config, ['job-states', '--config', str(path)])
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        return None, str(exc) or "NekoServer's background program could not run."
    if code != 0:
        return None, native_runtime.reason_of(said, f"NekoServer's background program stopped (exit code {code}).")
    for line in reversed((said or '').splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value, None
    return None, "NekoServer's background program gave no answer setup can read."


def ended(words):
    """Words from another program or an error, as a sentence that ends with a full stop."""
    return without_stop(words) + '.'


def verdict(good, bad):
    """A check's status: pass when good, fail when bad, else waiting for setup."""
    if good:
        return 'pass'
    if bad:
        return 'fail'
    return 'needs_setup'


def photo_containers():
    """Immich's containers, each as (app, service)."""
    return [('immich', s) for s in ('immich-server', 'database', 'redis', 'immich-machine-learning')]


def media_containers(config):
    """The media apps' containers, each as (app, service)."""
    specs = [(a, a) for a in media_services(config) if a in health.APPS and a != 'immich']
    if ('qbittorrent', 'qbittorrent') in specs and download_vpn.deployed(config['data_mount']):
        # Downloads through a VPN: its container is qBittorrent's door (download_vpn.py).
        specs.append(('qbittorrent', VPN_SERVICE))
    return specs


def containers(config, photos=False):
    results = []
    for app, svc in photo_containers() if photos else media_containers(config):
        # One question Docker left unanswered is enough: each more takes a minute (DOCKER_ANSWERS).
        silent = bool(results) and results[-1].get('no_answer') is True
        state, why = NOT_SAID if silent else container_state(config, app, svc, photos)
        if state == 'pass':
            detail = 'It runs with the folders, the network and the ports setup gave it.'
        else:
            detail = UNPASSED.get(why) or (
                'It does not run, or not with the folders, the network and the ports setup gave it. Run  sudo docker ps -a  to '
                'see its state, then run setup again.'
            )
        row = item('container:' + svc, health.APPS[app][0] + ' / ' + svc, state, detail)
        results.append({**row, why: True} if why else row)
    return results


def may_settle(check):
    """Whether a check row (containers, cloud_checks) did not pass for a reason that can
    pass by itself, so it is worth looking again in a moment (SETTLING)."""
    return any(check.get(why) is True for why in SETTLING)


def container_state(config, app, svc, photos):
    """(pass, fail or blocked, why: a key of UNPASSED or '') for the one
    container of `app`'s service `svc`: found by setup's labels, then inspected."""
    rc, out = health.run(
        recovery_tools.DOCKER
        + [
            'ps',
            '-aq',
            '--filter',
            'label=com.docker.compose.project=neko-' + app,
            '--filter',
            'label=com.docker.compose.service=' + svc,
        ],
        health.DOCKER_ANSWERS,
    )
    if rc is None:
        return NOT_SAID
    ids = out.splitlines()
    if not (rc == 0 and len(ids) == 1 and re.fullmatch(r'[a-f0-9]{12,64}', ids[0])):
        return 'fail', ''
    rc, out = health.run(recovery_tools.DOCKER + ['inspect', ids[0]], health.DOCKER_ANSWERS)
    if rc is None:
        return NOT_SAID
    try:
        values = json.loads(out)
        v = values[0] if rc == 0 and isinstance(values, list) and len(values) == 1 else {}
        return inspected_state(config, app, svc, photos, v)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return 'fail', ''


# container_state when Docker gave no answer: nothing is known of the container.
NOT_SAID = ('blocked', 'no_answer')


def inspected_state(config, app, svc, photos, v):
    """container_state from what `docker inspect` said of it (`v`)."""
    labels = v.get('Config', {}).get('Labels', {})
    running = v.get('State', {}).get('Status') == 'running'
    health_state = v.get('State', {}).get('Health', {}).get('Status', 'not_defined')
    exact = (
        labels.get('com.docker.compose.project') == 'neko-' + app and labels.get('com.docker.compose.service') == svc
    )
    binds = [m for m in v.get('Mounts', []) if isinstance(m, dict) and m.get('Type') == 'bind']
    mounts = mounts_ok(config, app, svc, binds)
    network = v.get('NetworkSettings', {})
    ports = ports_ok(config, app, svc, photos, v, network.get('Ports', {}))
    if behind_vpn(v):
        # qBittorrent runs in the VPN container's network (checked as its own row).
        mounts = mounts and app == 'qbittorrent'
    elif not photos:
        mounts = mounts and 'nekoserver-media' in network.get('Networks', {})
    if not (exact and running and mounts and ports):
        return 'fail', ''
    # Everything in place, and only its health check not passed: Docker (re)started it a
    # moment ago, or the server is too busy for it. The gateway step waits for such a container.
    return ('fail', health_state) if health_state in ('starting', 'unhealthy') else ('pass', '')


def bound(binds, source, targets, readonly=False, writable=False):
    """One of the container's bind mounts is `source` at one of `targets`. `writable`: the
    app must be able to write there (Docker's "RW")."""
    return any(
        m.get('Source') == source
        and m.get('Destination') in targets
        and (not readonly or m.get('RW') is False)
        and (not writable or m.get('RW') is True)
        for m in binds
    )


def behind_vpn(inspect):
    """The container runs in another one's network (qBittorrent behind the download VPN)."""
    return str(inspect.get('HostConfig', {}).get('NetworkMode', '')).startswith('container:')


def vpn_mounts_ok(config, binds):
    """The download VPN's container has its own files only, and only to read them."""
    allowed = {str(download_vpn.folder(config['data_mount']) / name) for name in VPN_FILES}
    return bool(binds) and all(m.get('Source') in allowed and m.get('RW') is False for m in binds)


def immich_mounts_ok(config, svc, binds):
    """An Immich container has the same bindings the snapshot checks (shared.json "immich_targets")."""
    targets = IMMICH_TARGETS.get(svc, ())
    if svc == 'immich-server':
        expected = str(photo_library(config))
    elif svc == 'database':
        expected = str(Path(config['data_mount']) / 'appdata/immich/postgres')
    else:
        expected = None
    # Photos are uploaded and the database written there: read-only, the
    # folder would be the right one and Immich still unusable, so being writable
    # is checked too, not only the path. The same for an app's own data.
    return expected is None or bound(binds, expected, targets, writable=True)


def library_mounts(app):
    """The library folders an app uses, as (folder, where the app sees it, whether the app only reads it)."""
    if app == 'jellyfin':
        # Writable: films and shows can be deleted from Jellyfin's apps.
        return [('movies', '/data/movies', False), ('tv', '/data/tv', False)]
    if app == 'navidrome':
        return [('music', '/music', True)]
    if app == 'qbittorrent':
        return [('downloads', DATA + '/downloads', False)]
    return [('', DATA, False)]


def library_mounts_ok(config, app, binds):
    """The app has its library folders bound, writable where it changes them."""
    library = files_root(config, 'music' if app in ('navidrome', 'lidarr') else 'movies') / 'library'
    # The others import, rename and download there: read-only (as a
    # monthly update checks them, and leaves them when it cannot open
    # them up again) they cannot work, though the folder is right.
    mounts = all(
        bound(binds, str(library / rel), (dest,), readonly=ro, writable=not ro) for rel, dest, ro in library_mounts(app)
    )
    if app == 'qbittorrent':
        mounts = mounts and bound(binds, str(music_downloads(config)), ('/data/downloads/music',), writable=True)
    return mounts


def mounts_ok(config, app, svc, binds):
    """The container has its own data folder, and the libraries it uses, bound as needed."""
    if svc == VPN_SERVICE:
        return vpn_mounts_ok(config, binds)
    if app == 'immich':
        return immich_mounts_ok(config, svc, binds)
    destination = {'seerr': '/app/config', 'navidrome': DATA}.get(app, '/config')
    mounts = bound(binds, str(Path(config['data_mount']) / 'appdata' / app), (destination,), writable=True)
    if app not in ('jellyfin', 'navidrome', 'sonarr', 'radarr', 'lidarr', 'qbittorrent'):
        return mounts
    return mounts and library_mounts_ok(config, app, binds)


def ports_ok(config, app, svc, photos, v, bindings):
    """Every port the container publishes is on 127.0.0.1 (qBittorrent's peer port aside),
    and the app's own port is among them. Behind the download VPN, qBittorrent publishes
    nothing itself: the VPN container publishes its page."""
    if behind_vpn(v):
        return not any(bindings.values())
    peer = peer_port(v) if app == 'qbittorrent' else None
    published = [p for key, rows in bindings.items() if rows and key not in peer_bindings(peer, config) for p in rows]
    ports = all(p.get('HostIp') == '127.0.0.1' for p in published)
    if not photos or svc == 'immich-server':
        ports = ports and any(
            p.get('HostPort') == str(health.APPS[app][2])
            for p in (bindings.get(str(health.APPS[app][2]) + '/tcp') or [])
        )
    return ports


MEDIA_CHECK = 'nekoserver-media-health.service'  # modules/media_monitor.py
MEDIA_REPORT = 'reports/media/latest.json'


# Checks of the end-to-end transfer and playback, done by the witnessed manual tests.
WITNESSED = (
    'end_to_end_media',
    'qbittorrent:authenticated_playback_or_transfer',
    'navidrome:authenticated_playback_or_transfer',
)


def media_audit(state, detail):
    """The one row that stands for the whole media check when it gives no rows of its own."""
    return [item('media:audit', 'Connections between the media apps', state, detail)]


def media_checks(config, run=None):
    """The media apps' configuration as the runtime's own check finds it (media.rs, the one
    the dashboard shows): it is run once now (it only reads), and its report is read. There
    is no second copy of those rules here, so this check and the dashboard never disagree."""
    run = run or subprocess.run  # looked up now, so a test's stand-in is the one used
    quiet = {'capture_output': True, 'text': True, 'check': False}
    if run(['systemctl', 'cat', MEDIA_CHECK], timeout=30, **quiet).returncode != 0:
        return media_audit('needs_setup', 'The app health checks are not set up yet. Run setup again: it sets them up.')
    started = time.time()
    ran = run(['systemctl', 'start', MEDIA_CHECK], timeout=360, **quiet)
    try:
        report = json.loads(safe_path(mount_path(config['data_mount']) / MEDIA_REPORT).read_text())
        if not isinstance(report, dict):
            raise ValueError('not a report')
    except (OSError, ValueError, RuntimeError):
        return media_audit(
            'fail', 'The check of the media apps did not finish. Check that the apps run, then check again.'
        )
    if not written_since(report, started):
        # The check stopped before it wrote its report (a drive its guard refused, its
        # lock, broken settings): the report there is an older run's, and its PASS rows
        # are not this check's. A check that found failing rows
        # also ends with an error, but after its report: that one is read.
        why = (getattr(ran, 'stderr', '') or getattr(ran, 'stdout', '') or '').strip()[:300]
        if getattr(ran, 'returncode', 0) != 0 and why:
            detail = filled(NO_NEW_MEDIA_REPORT_BECAUSE, why=without_stop(why), unit=technical(MEDIA_CHECK))
        else:
            detail = filled(NO_NEW_MEDIA_REPORT, unit=technical(MEDIA_CHECK))
        return media_audit('fail', detail)
    out = [row for group in ('services', 'integrations', 'readiness') for row in media_rows(group, report.get(group))]
    return out or media_audit(
        'needs_setup', 'The check of the media apps gave no results. Check that the apps run, then check again.'
    )


def written_since(report, started):
    """The report's own time (generated_at, written by the check) is not before `started`."""
    import datetime

    # The runtime writes nanoseconds ("...:00.123456789+00:00"); Python reads six digits.
    stamp = re.sub(r'(\.\d{6})\d+', r'\1', str(report.get('generated_at')), flags=re.ASCII)
    try:
        written = datetime.datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return False
    return written >= started - 1  # the check writes whole seconds on some systems


def media_rows(group, values):
    """The report's results in `group` as rows (at most 50, plain names only)."""
    if not isinstance(values, dict):
        return []
    rows = []
    for key, value in list(values.items())[:50]:
        if not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_:]+', key) or not isinstance(value, dict):
            continue
        if key in WITNESSED or value.get('result') not in STATES:
            continue
        rows.append(
            item(
                'media:' + group + ':' + key,
                key.replace('_', ' ').replace(':', ' / '),
                value['result'],
                'Set up as it should be.'
                if value['result'] == 'pass'
                else 'Not set up as it should be yet. Run setup again: it connects the apps.',
            )
        )
    return rows


def dashboard_check(port, now):
    try:
        with OPENER.open('http://127.0.0.1:' + str(port) + '/api/status', timeout=health.PAGE_ANSWERS) as response:
            if response.status != 200:
                return False
            payload = response.read(2000001)
        if len(payload) > 2000000:
            return False
        value = json.loads(payload)
        stamp = health.number(value.get('generated_at'), 0, now + 60)
        return (
            value.get('format') == 'neko-dashboard-v1' and stamp is not None and now - stamp <= reading_max_age(value)
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return False


CONTROL_UNIT = 'nekoserver-control.service'
OPENRGB_UNIT = 'nekoserver-openrgb.service'


def network_of(unit):
    """The network namespace a running service's main process is in (None when it does
    not run or that can't be read)."""
    rc, out = health.run(['systemctl', 'show', unit, '--property=MainPID', '--value'])
    pid = out.strip()
    if rc != 0 or not pid.isdecimal() or pid == '0':
        return None
    try:
        return os.readlink(f'/proc/{pid}/ns/net')
    except OSError:
        return None


def host_network():
    try:
        return os.readlink('/proc/1/ns/net')
    except OSError:
        return None


def control_check():
    """The control service (fans, lights, app controls) runs, on the computer's own
    network: after restarting an app it checks that the app answers on 127.0.0.1, which
    only works there (in a private network of its own, every restart from the dashboard
    would end as a failure)."""
    if not service(CONTROL_UNIT):
        return (
            'fail',
            "The dashboard's control service is not running or does not start with the server, so the dashboard cannot change "
            'fans, lights or apps. Run setup again: it switches it on.',
        )
    own, host_net = network_of(CONTROL_UNIT), host_network()
    if own is None or host_net is None:
        return (
            'needs_setup',
            'Not checked, because this check needs administrator rights. Run it again with sudo.',
        )
    if own != host_net:
        return (
            'fail',
            'The control service is cut off from your apps, so restarting an app on the dashboard ends as a failure. Run setup '
            'again: it puts that right.',
        )
    return 'pass', 'The control service runs, starts with the server and can reach your apps.'


def lighting_check():
    """With lighting, OpenRGB (root, drives hardware) must be in a private network of its
    own, never the computer's, where any program could reach it."""
    if not service(OPENRGB_UNIT):
        return (
            'fail',
            'OpenRGB, which controls the lights, is not running or does not start with the server. Run setup again: it switches '
            'it on. To go without it, set "rgb" to false under "dashboard" in my-config.json first.',
        )
    own, host_net = network_of(OPENRGB_UNIT), host_network()
    if own is None or host_net is None:
        return 'needs_setup', 'Not checked, because this check needs administrator rights. Run it again with sudo.'
    if own == host_net:
        return (
            'fail',
            'Any program on this server could reach OpenRGB, which controls hardware. Restart the server, then run setup '
            'again: it closes OpenRGB off.',
        )
    return 'pass', 'Only the control service of the dashboard can reach OpenRGB.'


def dashboard_checks(config, now):
    port = dashboard_port(config)
    good = port is not None and dashboard_check(port, now)
    out = [
        item(
            'dashboard:status',
            'Dashboard',
            'pass' if good else 'fail',
            'The dashboard answers with up-to-date information.'
            if good
            else 'The dashboard does not answer, or its information is out of date. Run setup again.',
        )
    ]
    for unit in ('nekoserver-dashboard.service', 'nekoserver-dashboard-collect.timer'):
        runs = service(unit)
        out.append(
            item(
                unit,
                unit,
                'pass' if runs else 'fail',
                'This part of the dashboard runs and starts with the server.'
                if runs
                else 'This part of the dashboard is not running or does not start with the server. Run setup again: it switches '
                'it on.',
            )
        )
    out.append(item('dashboard:control', "The dashboard's control service (fans, lights and apps)", *control_check()))
    # Lighting on, and OpenRGB set up (setup skips it where the system has none).
    values = config.get('dashboard', {})
    if (
        values.get('fan_control', True)
        and values.get('rgb', True)
        and Path('/etc/systemd/system', OPENRGB_UNIT).is_file()
    ):
        out.append(item('dashboard:lighting', 'Lighting (OpenRGB) closed off from other programs', *lighting_check()))
    return out


OPTIONAL = ('tv', 'notifications', 'heartbeat')


def restore_tests(modules, config):
    """The witnessed restore tests of the backups set up (beside the photo restore): one per
    kind of data, as the dashboard's RESTORE TRIED asks for (status_checks.restore_tests)."""
    out = []
    if 'photo_backup' in modules and neko_common.nextcloud_enabled(config):
        out += [
            (
                'cloud_restore',
                'Restore Nextcloud files from the weekly USB copy',
                'Run  sudo bash install.sh --recover , choose "Nextcloud files" and restore one user into a new folder. Open a few files of different kinds and compare them with the originals. Your files in Nextcloud are not replaced. You only upload the restored ones if you want them back.',
            )
        ]
    if 'music_backup' in modules and music_backed_up(config):
        out += [
            (
                'music_restore',
                'Restore music from the music backup',
                'In the NekoServer folder, run  sudo python3 music-recovery.py --backup <drive>/backups/music --snapshot <drive>/backups/music/snapshots/<newest> --destination <a new folder>  (<drive> is your media drive, /mnt/nekoserver-media by default). Play a few restored songs and check that the folders match. Your music library is not changed.',
            )
        ]
    if 'host_backup' in modules:
        out += [
            (
                'host_restore',
                'Restore the server settings backup',
                'In the NekoServer folder, use host-recovery.py to verify the backup and restore it into a new folder. Compare a few files with the originals. The restore changes no setting of this server.',
            )
        ]
    if 'app_backup' in modules:
        out += [
            (
                'app_restore',
                'Restore the app backup into a new folder',
                'In the NekoServer folder, use app-recovery.py to verify the backup and restore it into a new folder. Start the restored apps without a network connection, and check your accounts, settings and databases.',
            )
        ]
    return out


def manual_tests(modules, config):
    out = [
        (
            'missing_drive',
            'Starting without a drive',
            'Only with a backup on another drive: shut the server down, disconnect the media drive, and start the server. Your apps must stay off. Shut the server down again, connect the drive, and start it: the apps must come back. Never unplug a drive while the server is on.',
        )
    ]
    if 'media' in modules:
        out += [
            (
                'media_workflow',
                'Request, download and play a film or show',
                'Request something you are allowed to download, and follow it until you can play it in Jellyfin. If Jellyfin uses the graphics chip, check that too.',
            ),
            (
                'music_playback',
                'Add and play music',
                'Add music the way you plan to, then play it from Navidrome on the device you use for music.',
            ),
        ]
    if 'nextcloud' in modules:
        out += [
            (
                'cloud_client',
                'Use Nextcloud from a phone or computer',
                'On a phone or another computer, open Nextcloud at the address setup gave. Upload a test file, download it again and open it. Share it, and check that only the person you chose can open it.',
            )
        ]
    if 'photos' in modules and immich_wanted(config):
        out += [
            (
                'photo_preservation',
                'The photo copy to the media drive keeps deleted photos',
                'Take a few test photos on your phone and let them upload to Immich. After the next photo copy to the media drive, delete them on the phone and in Immich, and check that the copy on the media drive still has them. Use test photos only.',
            ),
            (
                'independent_restore',
                'Restore your photos in full',
                'Restore the photos and the Immich database that belong together into a separate test copy of Immich (RECOVERY.md shows how). Open photos, videos and albums there. That Immich starts is not enough: your photos must open.',
            ),
        ]
    if 'photo_backup' in modules:
        out += [
            (
                'external_backup',
                'Weekly USB copy',
                'After the weekly USB copy has run, check that new files are on the USB backup drive. Unplug the drive between two copies, connect it again, and check that the next copy works. Delete a test file, and check that its copy on that drive stays.',
            )
        ]
    if 'samba' in modules or 'tailscale' in modules:
        out += [
            (
                'remote_permissions',
                'Shared folders and access from other devices',
                'Open the shared folders and Tailscale from the computers and phones you use, also away from home. Check that nobody gets in without the password, and that a folder shared only for reading takes no new files.',
            )
        ]
    if 'gateway_lan' in modules or 'gateway_tailnet' in modules:
        out += [
            (
                'gateway_clients',
                'Open the apps on each phone and computer',
                'On each phone and computer you use, open the apps at the addresses setup gave. Sign in, play a video and upload a photo. On a phone, try it away from home too, with Tailscale on.',
            )
        ]
    if 'server_os' in modules:
        out += [
            (
                'server_idle',
                'Server left alone for a while',
                'Restart the server and leave it alone for an hour. Check from another device that your apps still answer while its screen is off.',
            )
        ]
    if 'tv' in modules:
        out += [
            (
                'tv_session',
                'Picture, sound and controller on the TV',
                'Check the TV picture and sound, the controller, the Steam sign-in, Remote Play and the shortcuts on the TV.',
            )
        ]
    if 'heartbeat' in modules:
        out += [
            (
                'outage_delivery',
                'Warning when the server goes offline',
                'Check at the outside service that your server checks in. Then stop the check-ins with  sudo systemctl stop nekoserver-heartbeat.timer , wait until the warning reaches you, and start them again with  sudo systemctl start nekoserver-heartbeat.timer .',
            )
        ]
    if 'notifications' in modules:
        out += [
            (
                'notification_delivery',
                'Alert on your phone',
                'Send yourself a test alert as NOTIFICATIONS.md shows, with the dashboard closed, and check that it reaches your phone.',
            )
        ]
    if 'recovery' in modules:
        out += [
            (
                'os_recovery',
                'Reinstall Linux and use your apps again',
                'Only with a backup on another drive that you tested: follow the steps in RECOVERY.md for replacing Linux, and check that your apps and files are there afterwards.',
            )
        ]
    out += restore_tests(modules, config)
    return [item(key, name, 'needs_setup', detail) for key, name, detail in out]


def log_rotation():
    """Containers whose logs have no size limit, or None if Docker cannot be read."""
    from modules import docker as docker_module

    rc, ids = health.run(['docker', 'ps', '-aq', '--no-trunc'], health.DOCKER_ANSWERS)
    # rc is None when Docker is not installed (or did not answer): nothing was checked.
    if rc != 0:
        return None
    if not ids.split():
        return []
    rc, out = health.run(['docker', 'inspect', *ids.split()], health.DOCKER_ANSWERS)
    try:
        return docker_module.unbounded_logs(json.loads(out)) if rc == 0 else None
    except ValueError:
        return None


def log_rotation_finding(unbounded):
    """(status, detail) for the container log check; None means Docker could not be read."""
    if unbounded == []:
        return 'pass', 'The log of every app has a size limit.'
    if unbounded is None:
        return (
            'needs_setup',
            'Docker gave no answer, so the size limits of the app logs were not checked. Check that Docker is running, then check again.',
        )
    if unbounded:
        return 'needs_setup', filled(UNLIMITED_LOGS_NAMED, containers=listed([technical(n) for n in unbounded[:8]]))
    return 'needs_setup', UNLIMITED_LOGS


# The media check that wrote no new report, with or without its own words.
NO_NEW_MEDIA_REPORT = (
    'The check of the media apps wrote no new report, so its last results are out of date and not shown. To see why, run  '
    'sudo journalctl -u {unit} .'
)
NO_NEW_MEDIA_REPORT_BECAUSE = (
    'The check of the media apps wrote no new report, so its last results are out of date and not shown. {why}. To see why, '
    'run  sudo journalctl -u {unit} .'
)
# Containers whose logs have no size limit.
UNLIMITED_LOGS = (
    'The logs of some apps have no size limit yet, so they could fill the apps drive. Restart the server, then run setup '
    'again: it gives them the limit.'
)
UNLIMITED_LOGS_NAMED = (
    'The logs of {containers} have no size limit yet, so they could fill the apps drive. Restart the server, then run setup '
    'again: it gives them the limit.'
)


def host_finding(supported):
    """(status, detail) for the recovery host check, naming every Linux family setup supports."""
    families = listed([f.label for f in host.FAMILIES], 'or')
    if supported:
        return 'pass', filled('NekoServer supports this Linux ({families}, on a 64-bit PC).', families=families)
    return 'needs_setup', filled(
        'NekoServer does not support this Linux. It needs {families} on a 64-bit PC.', families=families
    )


def unavailable_steps(config):
    """The steps setup itself recorded as not available on this PC ("unavailable" in its
    state on the SSD): a TV step on a PC without a desktop, the USB copy with nothing to
    copy. Empty when the state cannot be read."""
    try:
        # The SSD folder only as the settings checks allow it (absolute, no '..', no
        # links), and the state file read only from inside it.
        root = os.path.realpath(mount_path(config['data_mount']))
        state = os.path.realpath(os.path.join(root, 'installer', 'state', 'state.json'))
        if not state.startswith(root + os.sep):
            return set()
        saved = json.loads(safe_path(state).read_text())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return set()
    return (
        {name for name, row in saved.items() if isinstance(row, dict) and row.get('status') == 'unavailable'}
        if isinstance(saved, dict)
        else set()
    )


def accepted_modules(config, modules):
    """The planned steps that have something to accept: not optional extras you turned
    down ("wanted": false), nor what this PC can't have (the same decision the step
    itself makes, and what setup recorded as not available)."""
    skipped = unavailable_steps(config)
    # Nextcloud switched off in the settings ("enabled": false) is not set up: its checks
    # and its client test would only ever fail or wait (the nextcloud step skips itself).
    if not neko_common.nextcloud_enabled(config):
        skipped = skipped | {'nextcloud'}
    # A media group switched off (Photos, Movies and shows, Music): its steps set
    # nothing up, so there is nothing of theirs to accept; with every group off, none
    # of the media steps does.
    skipped = skipped | media_steps_left_out(config)
    return [
        m
        for m in modules
        if not (m in OPTIONAL and config.get(m, {}).get('wanted') is False)
        and not (m == 'tv' and not tv.available())
        and m not in skipped
    ]


BUNDLE_CHECK = 'Recovery copy of NekoServer'
# A check that waits for the drives' own checks.
DRIVES_FIRST = 'Not checked, because the check of the drives did not pass. Fix that first.'


class Inspection:
    """One run of the automatic checks: the settings, the steps checked, the time and the
    report, with what the drive checks found (`matched`, `drives`) and what the last
    report says (`previous`, and whether it is for the same profile and settings: `prior`)."""

    def __init__(self, config, modules, now, run):
        self.config = config
        self.modules = modules
        self.now = now
        self.run = run
        self.checks = run['automatic']
        self.matched = {}
        self.drives = False
        self.previous = {}
        self.prior = False
        self._states = []

    def add(self, *x):
        self.checks.append(item(*x))

    def judged(self, key, name, status, good, other):
        """A check whose words say what was found: `good` when it passed, `other` when not."""
        self.add(key, name, status, good if status == 'pass' else other)

    def states_now(self):
        """The runtime's job states, asked once per inspection."""
        if not self._states:
            self._states.append(job_states(self.config))
        return self._states[0]


def checked_modules(config, profile, run):
    """The steps of `profile`, once the settings are found sound; None (and the failed
    configuration row in `run`) when they are not."""
    checks = run['automatic']
    why = 'my-config.json has a mistake that stops NekoServer from reading it. Run  sudo bash install.sh : it says which setting.'
    try:
        if not isinstance(config, dict):
            raise installer.InstallerError('The settings file holds no settings: it must be one JSON object, {...}.')
        installer.validate_config(config)
        if profile not in config['profiles']:
            why = filled(
                'The settings have no profile "{profile}". They have: {names}.',
                profile=technical(profile),
                names=listed([technical(name) for name in sorted(config['profiles'])], 'plain'),
            )
            raise ValueError()
        modules = accepted_modules(
            config, installer.ordered(installer.load_modules(ROOT / 'modules'), config['profiles'][profile])
        )
        run['config_fingerprint'] = fingerprint(config, profile)
        run['dashboard_scope'] = scope_digest(config)
    except installer.InstallerError as exc:
        checks.append(item('configuration', CONFIGURATION_CHECK, 'fail', str(exc)))
        return None
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        checks.append(item('configuration', CONFIGURATION_CHECK, 'fail', why))
        return None
    return modules


def drive_rows(check):
    """The app SSD and the media drive: each the drive setup chose, and two drives."""
    config = check.config
    for role, name in (('data_ssd', 'Apps drive'), ('media_hdd', 'Media drive')):
        configured = bool(config['storage'][role].get('uuid'))
        problem = (
            drive_problem(config, (role,))
            if configured
            else 'No drive is chosen for it yet. Run  sudo bash install.sh  to choose one.'
        )
        check.matched[role] = problem is None
        check.add(
            'mount:' + role,
            name,
            verdict(check.matched[role], configured),
            'The drive setup chose is connected and takes new files.'
            if check.matched[role]
            # The runtime's words say what is wrong and what to do (another drive, or the
            # right one turned read-only), so they come first.
            else filled('{problem} The other checks wait until this is fixed.', problem=ended(problem)),
        )
    distinct = drive_problem(config, ('data_ssd', 'media_hdd')) if all(check.matched.values()) else 'not checked'
    check.drives = distinct is None
    if all(check.matched.values()) and not check.drives:
        check.add('mount:distinct', 'Two separate drives', 'fail', distinct)


AFTER_RESTART = 'Drives after a restart'


def reboot_row(check):
    """Whether the same checks passed on a later boot than the saved baseline."""
    config, run, now = check.config, check.run, check.now
    current_boot = boot_id()
    run['boot_id'] = current_boot
    previous = (
        load_json(Path(config['data_mount']) / 'reports/acceptance/latest.json') if check.matched['data_ssd'] else {}
    )
    prior = (
        previous.get('format') == 'neko-acceptance-v1'
        and previous.get('profile') == run['profile']
        and previous.get('config_fingerprint') == run['config_fingerprint']
    )
    check.previous, check.prior = previous, prior
    verified = (
        prior
        and current_boot is not None
        and previous.get('baseline_verified') is True
        and previous.get('reboot_boot_id') == current_boot
        and health.number(previous.get('reboot_verified_at'), 0, now) is not None
    )
    baseline = previous.get('baseline_boot_id') if prior and previous.get('baseline_verified') is True else current_boot
    run['baseline_verified'] = check.drives
    observed = (
        prior
        and previous.get('baseline_verified') is True
        and current_boot is not None
        and isinstance(baseline, str)
        and baseline != current_boot
        and check.drives
    )
    if (observed or verified) and check.drives:
        run.update(
            baseline_boot_id=baseline,
            reboot_boot_id=current_boot,
            reboot_verified_at=now if observed else previous['reboot_verified_at'],
        )
        check.add(
            'reboot',
            AFTER_RESTART,
            'pass',
            'After a restart of the server, both drives came back as they should.',
        )
    else:
        run['baseline_boot_id'] = current_boot
        check.add(
            'reboot',
            AFTER_RESTART,
            'needs_setup',
            'Not checked yet. Restart the server, then run this check again.',
        )


def bundle_row(check):
    """This release's installer, kept on the SSD for a recovery."""
    if not check.drives:
        check.add('bundle', BUNDLE_CHECK, 'blocked', DRIVES_FIRST)
        return
    try:
        bundle = Path(check.config['data_mount']) / 'installer/releases' / ('v' + VERSION)
        recovery_tools.verify_bundle(bundle, check.config)
        check.add(
            'bundle',
            BUNDLE_CHECK,
            'pass',
            'The apps drive holds a whole copy of this NekoServer release, for recovery.',
        )
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        check.add(
            'bundle',
            BUNDLE_CHECK,
            'needs_setup',
            'The apps drive holds no whole copy of this NekoServer release, so recovery could not use it. Run setup again: it '
            'makes the copy.',
        )


def checkpoint_good(config, valid, version):
    """The Docker recovery checkpoint matches the running engine, the drives and the
    media apps' account."""
    saved = load_json(Path(config['data_mount']) / 'installer/host-checkpoint.json')
    expected = {k: config[k] for k in ('storage', 'data_mount', 'media_mount')}
    return (
        valid
        and saved.get('format') == 'neko-host-checkpoint-v1'
        and saved.get('docker_version') == version
        and saved.get('architecture') == platform.machine()
        and saved.get('driver') == 'overlay2'
        and saved.get('docker_root') == str(Path(config['data_mount']) / 'docker-engine')
        and all(saved.get(k) == v for k, v in expected.items())
        and saved.get('uid') == config['media']['uid']
        and saved.get('gid') == config['media']['gid']
    )


def docker_rows(check):
    """Docker's store, service, guard, logs and checkpoint, then the apps' containers."""
    config, modules = check.config, check.modules
    if not check.drives:
        check.add(
            'docker:dependents',
            'Docker and the apps',
            'blocked',
            DRIVES_FIRST,
        )
        return
    valid, version = docker_info(config)
    check.judged(
        'docker:store',
        'Where Docker keeps its data',
        'pass' if valid else 'fail',
        'Docker runs and keeps its data on the apps drive.',
        'Docker does not answer, or it does not keep its data on the apps drive as setup set it. Run setup again: its Docker '
        'step says which.',
    )
    check.judged(
        'docker:service',
        'Docker starts with the server',
        'pass' if service('docker.service') else 'fail',
        'Docker is running and starts with the server.',
        'Docker is not running or does not start with the server, so your apps are off. Start it with  sudo systemctl enable '
        '--now docker .',
    )
    check.judged(
        'docker:guard',
        'Docker waits for the drives',
        'pass' if guard_check(config) else 'fail',
        'At every start, Docker waits until both drives are open.',
        'Docker does not wait for the drives, so your apps could start with empty folders while a drive is away. Run setup '
        'again: it sets this up.',
    )
    check.add('docker:logs', 'Size limits of the app logs', *log_rotation_finding(log_rotation()))
    check.judged(
        'checkpoint',
        'Note for reinstalling Linux',
        'pass' if checkpoint_good(config, valid, version) else 'needs_setup',
        'The apps drive holds an up-to-date note of how Docker is set up. NekoServer needs it after Linux is reinstalled.',
        'The note of how Docker is set up, which NekoServer needs after Linux is reinstalled, is missing or out of date. Run '
        'setup again: it writes the note.',
    )
    if 'media' in modules:
        check.checks.extend(containers(config))
        check.checks.extend(media_checks(config))
    if 'nextcloud' in modules:
        from cloud_checks import check as cloud_check

        check.checks.extend(cloud_check(config))
    if 'photos' in modules and immich_wanted(config):
        check.checks.extend(containers(config, photos=True))


BACKUP_STEPS = ('photo_preservation', 'photo_backup', 'app_backup', 'host_backup', 'music_backup')


def backups_selected(config, modules):
    """The backups this server has, by the dashboard's id."""
    # The photo archive and Immich's database copy only with Immich set up: with it
    # switched off those jobs are off too, and could never pass.
    selected = {'archive', 'database'} if 'photo_preservation' in modules and immich_wanted(config) else set()
    if 'photo_backup' in modules:
        selected.add('external')
    if 'app_backup' in modules:
        selected.add('applications')
    if 'music_backup' in modules and music_backed_up(config):
        selected.add('music')
    if 'host_backup' in modules:
        selected.add('host')
    return selected


def external_row(check):
    """The USB (or NAS) drive of the weekly copy is the one setup chose."""
    config = check.config
    spec = config.get('photos', {})
    external = health.mount_info(
        config['external_backup_mount'],
        spec.get('external_backup_uuid', ''),
        spec.get('external_backup_fstype', 'ext4'),
    )
    state = external['status']
    # Mounted: also the NAS disk setup chose, as the weekly copy checks it (the
    # UUID alone would pass a restored or copied LUN).
    problem = drive_problem(config, ('usb',)) if state == 'mounted' else None
    check.judged(
        'external:identity',
        'USB backup drive',
        verdict(state == 'mounted' and problem is None, state == 'wrong_drive' or problem is not None),
        'The USB backup drive you chose in setup is connected.',
        problem
        or 'The USB backup drive is not connected, which is fine between two copies. Connect it, then check again.',
    )


def backup_rows(check):
    """Each backup this server has: done recently, with its timer on."""
    if not any(step in check.modules for step in BACKUP_STEPS):
        return
    # Their reports live on the drives: only read from the drives setup chose, so a
    # refused SSD's old reports never pass.
    states, why = check.states_now() if check.drives else (None, DRIVES_FIRST)
    rows = states['backups'] if states else []
    if not states:
        check.add(
            'backup:states',
            'State of the backups',
            'blocked',
            filled('The backups could not be checked. {why}', why=ended(why)),
        )
    selected = backups_selected(check.config, check.modules)
    for job in rows:
        if job['id'] not in selected:
            continue
        status = verdict(
            job['status'] == 'pass'
            and job['last_success'] is not None
            and job['timer']['installed']
            and job['timer']['active'],
            job['status'] in ('fail', 'stale'),
        )
        check.judged(
            'backup:' + job['id'],
            job['name'],
            status,
            'The latest backup completed, and the next one is scheduled. Whether you can restore from it is a test of its own.',
            'There is no recent completed backup, or no next one is scheduled. The Backups page of the dashboard says which.',
        )
    if 'photo_backup' in check.modules:
        external_row(check)


def maintenance_rows(check):
    """The monthly overnight job: its timer, and a recent successful run."""
    config, now = check.config, check.now
    report = load_json(Path(config['data_mount']) / 'reports/jobs/maintenance.json') if check.drives else {}
    good = (
        report.get('status') == 'pass'
        and type(report.get('last_success')) in (int, float)
        and 0 <= now - report['last_success'] <= 35 * 86400
    )
    # The drive in use now holds no snapshot from it: the last one is on another drive.
    states = check.states_now()[0] if good else None
    jobs = (states or {}).get('backups') or []
    elsewhere = any(job['id'] == 'maintenance' and isinstance(job.get('earlier'), dict) for job in jobs)
    check.judged(
        'maintenance:timer',
        'Schedule of the monthly check',
        'pass' if service('nekoserver-maintenance.timer') else 'needs_setup',
        'The monthly check is scheduled.',
        'The monthly check is not scheduled. Run setup again: it schedules it.',
    )
    check.judged(
        'maintenance:rehearsal',
        'Latest monthly check',
        verdict(good and not elsewhere, report.get('status') == 'fail'),
        'The latest monthly check passed, with its test of bringing files back.',
        'The latest monthly check passed, but its snapshot is not on the drive for your backups. The next one runs in '
        'the night of the 1st.'
        if elsewhere
        else 'No monthly check has passed in the last 35 days. It runs in the night of the 1st, and the dashboard says why one '
        'failed.',
    )


def timer_rows(check):
    """The media check's timer when it is on, and the timers of jobs switched off gone."""
    config, modules = check.config, check.modules
    if 'media_monitor' in modules and config.get('monitoring', {}).get('enabled', True):
        check.judged(
            'media:timer',
            'Schedule of the app health checks',
            'pass' if service('nekoserver-media-health.timer') else 'needs_setup',
            'The app health checks are scheduled.',
            'The app health checks are not scheduled. Run setup again: it schedules them.',
        )
    for module, enabled, unit in (
        ('media_monitor', config.get('monitoring', {}).get('enabled', True), 'nekoserver-media-health.timer'),
        ('music_backup', music_backed_up(config), 'nekoserver-music-backup.timer'),
        ('backup_cards', neko_common.cards_enabled(config), neko_common.SHARED['cards']['timer']),
    ):
        if module in modules and not enabled:
            check.judged(
                'retired:' + unit,
                filled('Schedule switched off: {unit}', unit=technical(unit)),
                'pass' if retired_timer(unit) else 'needs_setup',
                'This schedule is off, as your settings say.',
                'Your settings switch this schedule off, but it still runs. Run setup again: it switches it off.',
            )


def heartbeat_row(check):
    """The outage monitor's last check-in was accepted, and its timer is on."""
    states, _ = check.states_now()
    heartbeat = (states or {}).get('heartbeat') or {'status': 'unknown', 'last_success': None, 'timer': {}}
    good = (
        heartbeat['status'] == 'pass'
        and heartbeat['last_success'] is not None
        and heartbeat['timer'].get('installed')
        and heartbeat['timer'].get('active')
    )
    check.judged(
        'heartbeat:delivery',
        'Check-ins with the outside service',
        verdict(good, heartbeat['status'] in ('fail', 'stale')),
        'The outside service took the latest check-in. Whether its warning reaches you is a test of its own.',
        'The outside service took no recent check-in, or the check-ins are not scheduled. Check the internet connection, then '
        'run setup again.',
    )


def notification_rows(check):
    """The phone alerts' timer is on, and an alert was accepted."""
    states, _ = check.states_now()
    delivery = (states or {}).get('notifications') or {'status': 'unknown', 'last_success': None, 'timer': {}}
    good = delivery['timer'].get('installed') and delivery['timer'].get('active')
    check.judged(
        'notifications:timer',
        'Schedule of the phone alerts',
        'pass' if good else 'needs_setup',
        'Phone alerts are scheduled.',
        'Phone alerts are not scheduled. Run setup again: it schedules them.',
    )
    check.judged(
        'notifications:delivery',
        'Latest phone alert',
        verdict(
            delivery['status'] not in ('fail', 'stale') and delivery['last_success'] is not None,
            delivery['status'] in ('fail', 'stale'),
        ),
        'The alert server took the latest alert. Whether it reaches your phone is a test of its own.',
        'The alert server has taken no alert yet, or the latest one did not get through. Run setup again: it sends a test.',
    )


def tailscale_row(check):
    """Tailscale is signed in and its service on."""
    rc, out = health.run(['tailscale', 'status', '--json'], 15)
    try:
        value = json.loads(out)
        active = rc == 0 and isinstance(value, dict) and value.get('BackendState') == 'Running'
    except ValueError:
        active = False
    check.judged(
        'tailscale',
        'Tailscale sign-in',
        'pass' if active and service(host.service('tailscale')) else 'needs_setup',
        'This server is signed in to Tailscale and starts it with the server.',
        'This server is not signed in to Tailscale, or Tailscale does not start with the server. Run setup again to sign it '
        'in.',
    )


def gateway_rows(check):
    """The application gateways (home network, Tailscale)."""
    for kind, module in (('lan', 'gateway_lan'), ('tailnet', 'gateway_tailnet')):
        if module not in check.modules:
            continue
        if check.drives:
            check.checks.extend(gateway_checks.check(check.config, kind))
        else:
            check.add(
                'gateway:' + kind,
                'Addresses of the apps',
                'blocked',
                DRIVES_FIRST,
            )
        if kind == 'lan':
            check.judged(
                'gateway:lan:service',
                'Home addresses start with the server',
                'pass' if service('nekoserver-gateway-lan.service') else 'needs_setup',
                'The home addresses are on and start with the server.',
                'The home addresses are off or do not start with the server. Run setup again: it switches them on.',
            )


def launchers_good(home, hashes):
    """Each TV launcher file is the one the TV step wrote (its checksum in the report)."""
    for name, digest in hashes.items():
        rel = Path(name)
        if (
            rel.is_absolute()
            or '..' in rel.parts
            or not isinstance(digest, str)
            or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or hashlib.sha256(safe_path(home / rel).read_bytes()).hexdigest() != digest
        ):
            return False
    return True


TV_SHORTCUTS = 'Shortcuts on the TV'


def tv_row(check):
    """The TV desktop's launchers are the ones the TV step installed."""
    config = check.config
    try:
        user, home = tv.desktop_user(config)
        saved = load_json(Path(config['data_mount']) / 'reports/tv-setup.json') if check.matched['data_ssd'] else {}
        hashes = saved.get('launchers_sha256', {})
        good = saved.get('user') == user.pw_name and isinstance(hashes, dict) and len(hashes) >= 2
        good = good and launchers_good(home, hashes)
        check.judged(
            'tv:launchers',
            TV_SHORTCUTS,
            'pass' if good else 'needs_setup',
            'The shortcuts on the TV desktop are as setup made them.',
            'The shortcuts on the TV desktop are missing or were changed. Run setup again: it makes them.',
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        check.add(
            'tv:launchers',
            TV_SHORTCUTS,
            'needs_setup',
            'Setup has no record of the shortcuts on the TV desktop. Run setup again: it makes them.',
        )


BACKGROUND_PROGRAM = "NekoServer's background program"


def runtime_rows(check):
    """NekoServer's own program, as each of its services runs it."""
    if not check.drives:
        check.add(
            'runtime',
            BACKGROUND_PROGRAM,
            'blocked',
            DRIVES_FIRST,
        )
        return
    try:
        check.checks.extend(native_runtime.acceptance_checks(check.config, check.modules))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        check.add(
            'runtime',
            BACKGROUND_PROGRAM,
            'needs_setup',
            "NekoServer's background program could not be checked. Run setup again: it installs the program anew.",
        )


def service_rows(check):
    """The checks of the steps that keep a service or a report: each only when its step is
    in the profile."""
    config, modules = check.config, check.modules
    if check.drives:
        check.checks.extend(permission_checks.check(config, modules))
    if 'server_os' in modules:
        check.checks.extend(os_checks.check(config))
    if 'maintenance' in modules:
        maintenance_rows(check)
    timer_rows(check)
    if 'dashboard' in modules:
        check.checks.extend(dashboard_checks(config, check.now))
    if 'heartbeat' in modules:
        heartbeat_row(check)
    if 'notifications' in modules:
        notification_rows(check)
    if 'tailscale' in modules:
        tailscale_row(check)
    if 'samba' in modules:
        check.judged(
            'samba',
            'Shared folders',
            'pass' if service(host.service('samba')) else 'needs_setup',
            'The shared folders are on and start with the server. Opening them from a computer is a test of its own.',
            'The shared folders are off or do not start with the server. Run setup again: it switches them on.',
        )
    gateway_rows(check)
    if 'tv' in modules:
        tv_row(check)
    runtime_rows(check)


def inspect(config, profile='full', now=None):
    now = time.time() if now is None else now
    run = {
        'format': 'neko-acceptance-v1',
        'version': VERSION,
        'generated_at': now,
        'run_id': str(uuid.uuid4()),
        'profile': profile,
        'automatic': [],
        'manual': [],
        'scope': 'selected deployment profile; manual results are user reported',
    }
    modules = checked_modules(config, profile, run)
    if modules is None:
        return summarize(run)
    check = Inspection(config, modules, now, run)
    check.add('configuration', CONFIGURATION_CHECK, 'pass', 'Your settings are complete and can be read.')
    check.add('host', 'This Linux', *host_finding(recovery_tools.host_supported()))
    drive_rows(check)
    reboot_row(check)
    bundle_row(check)
    if 'docker' in modules:
        docker_rows(check)
    backup_rows(check)
    service_rows(check)
    run['manual'] = carried(manual_tests(modules, config), check.previous, check.prior, now)
    return summarize(run)


def carried(manual, previous, same, now):
    """The witnessed tests, with what you recorded before for the same profile and settings
    (`same`): a later check, the one setup runs after every run included, must not throw
    away a test restore you watched. Only results you recorded (pass or fail, with when)
    are kept; anything else stays pending."""
    earlier = (
        {row.get('id'): row for row in previous.get('manual', []) if isinstance(row, dict)}
        if same and isinstance(previous.get('manual'), list)
        else {}
    )
    for check in manual:
        row = earlier.get(check['id'], {})
        if (
            row.get('status') in ('pass', 'fail')
            and row.get('evidence') == 'user_reported'
            and health.number(row.get('confirmed_at'), 0, now + 60) is not None
        ):
            check.update(status=row['status'], confirmed_at=row['confirmed_at'], evidence='user_reported')
    return manual


def summarize(report):
    report['summary'] = {
        group: {s: sum(x['status'] == s for x in report[group]) for s in STATES} for group in ('automatic', 'manual')
    }
    report['acceptance_complete'] = bool(report['automatic']) and all(
        x['status'] == 'pass' for group in ('automatic', 'manual') for x in report[group]
    )
    if report['acceptance_complete']:
        report['status'] = 'complete'
    elif any(x['status'] == 'fail' for group in ('automatic', 'manual') for x in report[group]):
        report['status'] = 'failed'
    else:
        report['status'] = 'pending'
    return report


# A check confirmed by hand: the typed answers (PASS <id>, FAIL <id>) are formats.
MANUAL_ASKED = 'Type {passed} if it worked or {failed} if it did not'


def record_manual(report, prompt=input):
    for check in report['manual']:
        print('\n' + check['name'] + '\n' + check['detail'])
        passed, failed = technical('PASS ' + check['id']), technical('FAIL ' + check['id'])
        asked = filled(MANUAL_ASKED, passed=passed, failed=failed)
        with setup_progress.asked_as('text', asked):
            value = prompt(asked + ', or press Enter to answer it later: ').strip()
        if value in (passed, failed):
            check.update(
                status='pass' if value == passed else 'fail',
                confirmed_at=time.time(),
                evidence='user_reported',
            )
    return summarize(report)


def guided_manual(config, report):
    """Yes/no handoffs for witnessed tests; never replace automatic findings."""
    from types import SimpleNamespace

    ctx = SimpleNamespace(config=config, apply=True)
    links = load_json(Path(config['data_mount']) / 'reports/gateway-tailnet.json').get('links', {})
    for check in report['manual']:
        key = check['id']
        targets = []
        if key.startswith('tv'):
            targets = [('steam', '')]
        elif any(word in key for word in ('media', 'music', 'cloud', 'photo', 'remote', 'gateway')):
            targets = [('url', url) for url in links.values() if guided_setup.valid_url(url)]
            if not targets:
                targets = [('url', f'http://127.0.0.1:{app_port(app)}/') for app in ('jellyfin', 'immich')]
        if any(word in key for word in ('notification', 'alert')):
            targets = [('url', 'https://ntfy.sh/docs/subscribe/phone/')]
        if 'heartbeat' in key or 'outage' in key:
            targets = [('url', 'https://healthchecks.io/docs/')]
        done = guided_setup.checkpoint(
            ctx,
            check['name'],
            [
                check['detail'],
                'Do the test on the device it names. The pages setup opens here are only there to help you.',
                'Never test on the only copy of your files. Restore into a new folder, as RECOVERY.md shows.',
                'Answer yes only when you have seen this work yourself. No shows the steps again, open opens the pages again, '
                'and Ctrl+D leaves it for later.',
            ],
            targets,
            ask='test_passed',
            values={'name': check['name']},
        )
        if done:
            check.update(status='pass', confirmed_at=time.time(), evidence='user_reported')
    return summarize(report)


def save(config, report):
    recovery_tools.mounts(config)  # Recheck immediately before any SSD report write.
    path = safe_path(Path(config['data_mount']) / 'reports/acceptance/latest.json')
    atomic_json(path, report)
    return path


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(ROOT),
        help=neko_common.SETTINGS_HELP,
    )
    parser.add_argument(
        '--profile', default='full', help='The set of setup steps to check (default: full, the whole server)'
    )
    parser.add_argument('--save', action='store_true', help='Save the report on the apps drive, for the dashboard')
    parser.add_argument(
        '--manual',
        action='store_true',
        help='Also ask about the tests you did yourself (such as a test restore) and record your answers. Needs --save and a '
        'terminal',
    )
    return parser


def exit_code(report):
    """0 when acceptance is complete, 2 when a check failed, 1 while some still wait."""
    if report['acceptance_complete']:
        return 0
    if report['status'] == 'failed':
        return 2
    return 1


def checked_and_said(a, config):
    """The inspection run (and the witnessed tests asked with --manual), saved with
    --save, and said on the screen. Returns the exit code."""
    report = inspect(config, a.profile)
    if a.manual:
        if config.get('guided_setup', {}).get('enabled', True):
            guided_manual(config, report)
        else:
            record_manual(report)
    if a.save:
        save(config, report)
    print(filled(REPORT_STATE[report['status']], profile=technical(report['profile'])))
    for group, heading in GROUP_HEADINGS.items():
        print('\n' + heading)
        for check in report[group]:
            said = STATE_SAID[group][check['status']]
            print(f"  [{said}] {check['name']}: {check['detail']} ({check['id']})")
    print('\nThe results of your own tests are what you reported. NekoServer did not check them itself.')
    return exit_code(report)


# The report on the screen: its first line, its two parts and the state of each check.
REPORT_STATE = {
    'complete': 'Check of this server (profile {profile}): everything passed, your own tests too.',
    'failed': 'Check of this server (profile {profile}): something failed. It is marked below.',
    'pending': 'Check of this server (profile {profile}): nothing failed, but some checks or tests are left.',
}
GROUP_HEADINGS = {'automatic': 'What NekoServer checked itself', 'manual': 'Tests only you can do'}
STATE_SAID = {
    'automatic': {
        'pass': 'Passed',
        'fail': 'Failed',
        'needs_setup': 'Action required',
        'warning': 'Warning',
        'blocked': 'Waiting',
    },
    'manual': {
        'pass': 'Passed, as you reported',
        'fail': 'Failed, as you reported',
        'needs_setup': 'Not tested yet',
        'warning': 'Warning',
        'blocked': 'Waiting',
    },
}


def main(argv=None):
    neko_common.readable_output()
    parser = arguments()
    a = parser.parse_args(argv)
    if a.manual and (not a.save or not sys.stdin.isatty()):
        parser.error('--manual needs --save too, and a terminal')
    if os.geteuid() != 0:
        print('This check needs administrator rights. Run the same command with sudo.', file=sys.stderr)
        return 2
    # The settings file read with what is wrong with it named (load_json would read a
    # broken or missing file as no settings, and the check could only say "Configuration or
    # selected dependency profile is invalid").
    try:
        config = installer.read_json(a.config)
    except installer.InstallerError as exc:
        print(filled('The check of this server did not start. {why}', why=str(exc)), file=sys.stderr)
        return 2
    try:
        return checked_and_said(a, config)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, installer.InstallerError, KeyboardInterrupt) as exc:
        print(
            filled(
                'The check of this server could not finish. No app was changed. {why}',
                why=ended(installer.failure_reason(exc)),
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
