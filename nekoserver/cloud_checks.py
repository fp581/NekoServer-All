"""Read-only live Nextcloud acceptance checks; never read administrator secrets."""

import json
from pathlib import Path

import status_checks as health
from neko_common import app_port, cloud_files, local_opener

DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
# The check of its containers.
CONTAINERS, PARTS = 'cloud:containers', 'Nextcloud and its database'
SERVICES = {'nextcloud', 'database', 'redis', 'cron'}


def check(config):
    rows = []

    def record(key, name, ok, good, bad):
        rows.append(
            {
                'id': key,
                'name': name,
                'status': 'pass' if ok else 'fail',
                'detail': good if ok else bad,
            }
        )

    inspected = inspected_containers()
    if inspected is None:
        from acceptance import NO_ANSWER

        rows.append(
            {'id': CONTAINERS, 'name': PARTS, 'status': 'blocked', 'detail': NO_ANSWER, 'no_answer': True},
        )
    else:
        record(
            CONTAINERS,
            PARTS,
            all_as_set_up(config, inspected),
            'All parts of Nextcloud run with the folders and the port setup gave them.',
            'A part of Nextcloud does not run, or not with the folders and the port setup gave it. Run setup again.',
        )
    record(
        'cloud:status',
        'Nextcloud answers',
        live_status_ok(),
        'Nextcloud answers and is ready to use.',
        'Nextcloud does not answer, is in maintenance mode, or has an upgrade of its own to finish. Open it to see which, or '
        'run setup again.',
    )
    if rows[0]['status'] == 'pass' != rows[-1]['status']:
        # Its containers run as setup made them, and it is not ready: as another app's health
        # check would say. A busy server's Nextcloud can be a few minutes late (may_settle).
        rows[-1]['unhealthy'] = True
    return rows


def all_as_set_up(config, inspected):
    """Each of Nextcloud's containers is there once, and as setup made it."""
    checked = [container_as_set_up(config, row) for row in inspected]
    return (
        len(checked) == len(SERVICES)
        and {service for service, _ in checked} == SERVICES
        and all(ok for _, ok in checked)
    )


def inspected_containers():
    """Docker's view of Nextcloud's four containers ([] unless there are exactly four), or
    None when Docker gave no answer."""
    code, text = health.run(
        [*DOCKER, 'ps', '-aq', '--filter', 'label=com.docker.compose.project=neko-nextcloud'],
        health.DOCKER_ANSWERS,
    )
    if code is None:
        return None
    ids = text.split()
    if code != 0 or len(ids) != len(SERVICES):
        return []
    code, text = health.run([*DOCKER, 'inspect', *ids], health.DOCKER_ANSWERS)
    if code is None:
        return None
    try:
        return json.loads(text) if code == 0 else []
    except ValueError:
        return []


def container_as_set_up(config, row):
    """(its service, whether it runs with only Nextcloud's own port on 127.0.0.1 and the
    folders it should have) for one inspected container."""
    service = row.get('Config', {}).get('Labels', {}).get('com.docker.compose.service')
    binds = row.get('HostConfig', {}).get('PortBindings') or {}
    if service == 'nextcloud':
        published = binds.get('80/tcp') == [{'HostIp': '127.0.0.1', 'HostPort': '8088'}]
    else:
        published = not any(binds.values())
    mounts = {m.get('Destination'): m.get('Source') for m in row.get('Mounts', []) if m.get('Type') == 'bind'}
    folders = all(mounts.get(dest) == source for dest, source in wanted_folders(config, service).items())
    return service, row.get('State', {}).get('Running') is True and published and folders


def wanted_folders(config, service):
    """{folder in the container: folder on this PC} a service of Nextcloud must have."""
    if service in ('nextcloud', 'cron'):
        return {
            '/var/www/html': str(Path(config['data_mount']) / 'appdata/nextcloud/html'),
            '/var/www/html/data': str(cloud_files(config)),
        }
    if service == 'database':
        return {'/var/lib/postgresql/data': str(Path(config['data_mount']) / 'appdata/nextcloud/postgres')}
    return {}


def live_status_ok():
    """Nextcloud answers its status page: installed, not in maintenance, no upgrade waiting."""
    try:
        opener = local_opener()
        with opener.open(f'http://127.0.0.1:{app_port("nextcloud")}/status.php', timeout=10) as response:
            status = json.loads(response.read(64000))
        return (
            status.get('installed') is True
            and status.get('maintenance') is False
            and status.get('needsDbUpgrade') is False
        )
    except (OSError, ValueError, AttributeError):
        return False
