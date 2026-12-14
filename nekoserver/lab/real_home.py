#!/usr/bin/env python3
"""Setup run for real on a PC (a GitHub runner) by a person who chose photos, files and
music: Immich, Nextcloud and Navidrome on one disk, then the nightly app backup and a
restore of it into a new folder (.github/workflows/real-apps.yml, job real-home).

Run in the NekoServer folder (a fresh install of this release); my-config.json is the one
there:

  python3 lab/real_home.py config        the settings: Photos (Immich), Personal files
                                         (Nextcloud) and Music (Navidrome, without finding
                                         and downloading), both parts on the system disk;
                                         the releases pinned when GitHub's limit for the
                                         runner's address is nearly used up (pin_releases)
  sudo python3 lab/real_home.py check    what must be true after setup
  sudo python3 lab/real_home.py backup   the nightly app backup and a restore of it
  sudo python3 lab/real_setup.py monthly
                                         the monthly check (real_setup.py says what it checks)

check, for each of the three apps: its containers run, its web address answers as the
app itself (Immich's ping, Nextcloud's status.php installed and not in maintenance,
Navidrome's ping), and the login setup saved for it signs in (account_setup.signs_in,
as the weekly update checks it; Navidrome's listener too, by the music step's own check).

backup: a playlist made in Navidrome and a file uploaded to Nextcloud (WebDAV), then the
nightly app backup run by its own unit (nekoserver-app-backup.service), then restored
into new folders: the app settings by app-recovery.py restore, as the recovery menu's
"App settings, from a nightly backup" runs it; Nextcloud's nightly backup by the
functions setup brings Nextcloud back with (nextcloud_restore.py: found, checked and
unpacked; it has no command of its own, and nothing restores it into a new folder for a
person). What the nightly backup holds is compared (APP-BACKUPS.md): Navidrome's
database with the playlist in it, and Nextcloud's database with the uploaded file's row.
The file's own bytes are not in the nightly backup (the weekly USB copy holds them), so
they are not claimed here.

Each check prints PASS or FAIL with what it saw (never a password or a key); exit 1 when
one failed."""

import base64
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import real_setup
from real_setup import HERE, SETTINGS, check

# The groups chosen on setup's first page: Photos and Music, Movies and shows not, and
# Music without "Also find and download new ones" (Navidrome alone). Nextcloud is on
# unless switched off; it is said here all the same.
GROUPS = {'photos': True, 'movies': False, 'music': True, 'music_downloads': False}
# The steps a full setup runs for these apps, besides the media profile's. A full run
# also asks for Tailscale, the USB drive and more, none of which a runner has.
HOME_STEPS = ('photos', 'photo_preservation', 'nextcloud', 'music')
# Each app: its Compose project, the services that must run, and its health address.
APPS = {
    'immich': ('neko-immich', ('immich-server', 'immich-machine-learning', 'redis', 'database'), '/api/server/ping'),
    'nextcloud': ('neko-nextcloud', ('nextcloud', 'database', 'redis', 'cron'), '/status.php'),
    'navidrome': ('neko-navidrome', ('navidrome',), '/ping'),
}
APP_SNAPSHOTS = 'backups/media-applications'  # on the HDD (APP-BACKUPS.md)
RESTORED = 'restored'  # beside them, where the recovery menu restores into
# Setup asks GitHub's API, without signing in, for the current Immich and Nextcloud
# releases. GitHub allows an address 60 such requests an hour, and a runner's address is
# shared with other jobs: with fewer left than this, the lab asks with the job's token.
GITHUB_API = 'https://api.github.com'
FEW_LEFT = 10


def write_config():
    """The settings of real_setup.py config (one disk, the runner's account, the
    dashboard), with these apps in place of the media apps."""
    real_setup.write_config()
    config = json.loads(SETTINGS.read_text())
    config['media_apps'] = dict(GROUPS)
    config['nextcloud']['enabled'] = True
    wanted = [*config['profiles']['media'], *HOME_STEPS]
    full = config['profiles']['full']
    # In the order a full setup takes them (Immich and Nextcloud before the accounts
    # step), then those a full setup runs only for another step (the music backup).
    config['profiles']['media'] = [s for s in full if s in wanted] + [s for s in wanted if s not in full]
    pin_releases(config)
    SETTINGS.write_text(json.dumps(config, indent=2) + '\n')
    print('Groups:', json.dumps(GROUPS), '; steps:', ', '.join(config['profiles']['media']))


def anonymous_requests_left():
    """How many more requests GitHub's API takes from this address without a sign-in this
    hour (asking does not count as one); 0 when it cannot be told."""
    try:
        with urllib.request.urlopen(GITHUB_API + '/rate_limit', timeout=30) as said:
            return json.loads(said.read())['resources']['core']['remaining']
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def with_token(request, timeout):
    """urlopen signed in with the job's token (GH_TOKEN), as setup's fetch calls it."""
    request.add_header('Authorization', 'Bearer ' + os.environ['GH_TOKEN'])
    return urllib.request.urlopen(request, timeout=timeout)


def pin_releases(config):
    """With GitHub's anonymous limit for this address nearly used up (by other jobs on it),
    the releases setup would find, found here with the job's token by setup's own
    functions and written in as a person may pin them ("immich_version" under "photos",
    "image" under "nextcloud"). Otherwise setup finds them itself, as on a person's PC."""
    left = anonymous_requests_left()
    if left >= FEW_LEFT or not os.environ.get('GH_TOKEN'):
        print(f'GitHub takes {left} more requests from this address this hour: setup finds the releases itself')
        return
    sys.path.insert(0, str(HERE))
    from modules import nextcloud, photos
    from neko_common import fetch

    config['photos']['immich_version'] = photos.resolve_immich_version('auto', with_token)
    latest = fetch(GITHUB_API + '/repos/nextcloud/server/releases/latest', 'Nextcloud', 200000, 30, with_token)
    config['nextcloud']['image'] = nextcloud.image_for_release(json.loads(latest))
    print(
        f'GitHub takes only {left} more requests from this address this hour: Immich '
        f"{config['photos']['immich_version']} and {config['nextcloud']['image']} pinned, as setup would find them"
    )


def settings():
    sys.path.insert(0, str(HERE))
    return json.loads(SETTINGS.read_text())


def containers(project):
    """{service: Docker's status} of a Compose project's running containers."""
    listed = subprocess.run(
        ['docker', 'ps', '--filter', f'label=com.docker.compose.project={project}']
        + ['--format', '{{.Label "com.docker.compose.service"}}\t{{.Status}}'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    rows = (line.partition('\t') for line in listed.splitlines())
    return {service: status for service, tab, status in rows if tab}


def answer(app, endpoint, seconds=300):
    """What the app answers at `endpoint` (bytes), waited for up to `seconds` while it
    starts; or the last error."""
    import account_setup

    client = account_setup.Client(app)
    deadline = time.monotonic() + seconds
    while True:
        try:
            return client.call(endpoint, raw=True)
        except account_setup.HTTPFailure as exc:
            if time.monotonic() > deadline:
                return exc
            time.sleep(5)


def healthy(app, said):
    """The app's health address answers as the app itself."""
    if isinstance(said, Exception):
        return False
    if app == 'navidrome':
        return True  # its ping: any answer that is not an error
    try:
        status = json.loads(said)
    except ValueError:
        return False
    if app == 'immich':
        return status.get('res') == 'pong'
    return status.get('installed') is True and status.get('maintenance') is False


def check_app(config, app):
    import account_setup

    project, services, endpoint = APPS[app]
    running = containers(project)
    check(all(s in running for s in services), f'{app}: its containers run ({", ".join(services)})', running)
    said = answer(app, endpoint)
    shown = said if isinstance(said, Exception) else said[:200].decode(errors='replace')
    check(healthy(app, said), f'{app}: {endpoint} answers as {app}', shown)
    try:
        signed_in = account_setup.signs_in(config, app)
    except (RuntimeError, OSError, ValueError) as exc:  # its own words, which never hold the password
        signed_in = f'{type(exc).__name__}: {exc}'
    check(signed_in is True, f'{app}: the login setup saved for it signs in', signed_in)


def check_server():
    config = settings()
    import music_client
    import neko_common

    print(f'This folder holds NekoServer {neko_common.VERSION}')
    real_setup.steps_finished(Path(config['data_mount']))
    for app in APPS:
        check_app(config, app)
    listener = music_client.check(config)
    check(listener.get('status') == 'pass', "navidrome: the listener's login works (the music step's check)", listener)
    return finished()


def finished():
    print('\nAll passed.' if not real_setup.FAILED else '\nFailed: ' + '; '.join(real_setup.FAILED))
    return 1 if real_setup.FAILED else 0


def make_playlist(config, name):
    """A playlist made in Navidrome with its administrator's saved login (Subsonic's token
    sign-in: the password never goes on the address)."""
    import account_setup
    import account_store
    import music_client

    entry = account_store.get(config, 'navidrome')
    signed = music_client.credential(entry['username'], entry['password'])  # Subsonic's own token and salt
    query = {
        'u': signed['user'],
        't': signed['token'],
        's': signed['salt'],
        'v': '1.16.1',
        'c': 'nekoserver-lab',
        'f': 'json',
    }
    endpoint = '/rest/createPlaylist.view?' + urllib.parse.urlencode({**query, 'name': name})
    try:
        said = account_setup.Client('navidrome').call(endpoint).get('subsonic-response', {})
    except account_setup.HTTPFailure as exc:
        said = {'error': str(exc)}
    check(said.get('status') == 'ok', f'Navidrome made the playlist "{name}"', said.get('error'))


def upload_file(config, name, content):
    """A file put in Nextcloud over WebDAV with its administrator's saved login, and read back."""
    import account_setup
    import account_store

    entry = account_store.get(config, 'nextcloud')
    basic = base64.b64encode((entry['username'] + ':' + entry['password']).encode()).decode()
    path = '/remote.php/dav/files/' + urllib.parse.quote(entry['username'], safe='') + '/' + name
    client = account_setup.Client('nextcloud')
    headers = {'Authorization': 'Basic ' + basic}
    try:
        client.call(path, 'PUT', content, raw=True, headers={**headers, 'Content-Type': 'text/plain'})
        back = client.call(path, raw=True, headers=headers)
    except account_setup.HTTPFailure as exc:
        back = exc
    check(back == content, f'Nextcloud keeps {name} (uploaded over WebDAV, read back the same)', back)


def new_runs(folder, before):
    """The backup runs (snapshot-<time>-<number>) in `folder` not in `before`, newest last."""
    found = sorted(p for p in folder.glob('snapshot-*') if p.is_dir()) if folder.is_dir() else []
    return [p for p in found if p not in before]


def nightly_backup(media):
    """The nightly app backup as its timer starts it: its own unit, waited for."""
    import nextcloud_restore

    folders = (media / APP_SNAPSHOTS, media / nextcloud_restore.NIGHTLY_DIR)
    before = [set(new_runs(folder, ())) for folder in folders]
    started = time.monotonic()
    ran = subprocess.run(
        ['systemctl', 'start', 'nekoserver-app-backup.service'], capture_output=True, text=True, check=False
    )
    took = time.monotonic() - started
    log = subprocess.run(
        ['journalctl', '-u', 'nekoserver-app-backup.service', '-n', '25', '--no-pager', '-o', 'cat'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    print('   the backup said:\n     ' + '\n     '.join(log.strip().splitlines()))
    check(ran.returncode == 0, f'the nightly app backup ran by its own unit ({took:.0f} s)', ran.stderr.strip())
    made = [new_runs(folder, old) for folder, old in zip(folders, before)]
    for folder, runs in zip(folders, made):
        check(len(runs) == 1, f'it made one new backup in {folder}', [p.name for p in runs])
    return [runs[-1] if runs else None for runs in made]


def playlists(database):
    """The playlist names in a Navidrome database, read without changing it."""
    with sqlite3.connect(f'file:{database}?mode=ro', uri=True) as db:
        return {row[0] for row in db.execute('select name from playlist')}


def same_file(first, second):
    try:
        return first.read_bytes() == second.read_bytes()
    except OSError as exc:
        return exc


def apps_restored(config, snapshot, target, playlist):
    """The app settings' night restored as the recovery menu restores it, Navidrome's part
    compared."""
    data = Path(config['data_mount'])
    done = subprocess.run(
        [
            sys.executable,
            str(HERE / 'app-recovery.py'),
            'restore',
            '--snapshot',
            str(snapshot),
            '--destination',
            str(target),
        ]
        + ['--preserve-owners'],
        capture_output=True,
        text=True,
        check=False,
    )
    print('   app-recovery.py said:', (done.stdout + done.stderr).strip())
    check(done.returncode == 0, f'app-recovery.py restored {snapshot.name} into {target}')
    database = target / 'appdata/navidrome/navidrome.db'
    try:
        found = playlists(database)
    except (OSError, sqlite3.Error) as exc:
        found = exc
    check(isinstance(found, set) and playlist in found, f'the restored Navidrome database holds "{playlist}"', found)
    compose = 'compose/navidrome/compose.yaml'
    same = same_file(data / compose, target / compose)
    check(same is True, f'the restored {compose} is the same as the server\'s', same)


def nextcloud_restored(config, run, target, name):
    """Nextcloud's night found, checked and unpacked into a new folder by setup's own
    restore functions, its database copy with the uploaded file's row."""
    import nextcloud_restore
    from neko_common import cloud_files

    data = Path(config['data_mount'])
    ids = nextcloud_restore.own_ids(cloud_files(config))
    backup, said = nextcloud_restore.found_backup(config, ids, print)
    picked = backup.snapshot.name if backup else said
    check(backup is not None and backup.snapshot == run, f'setup would bring Nextcloud back from {run.name}', picked)
    if backup is None:
        return
    target.mkdir(mode=0o700)
    try:
        nextcloud_restore.unpacked(backup, target)
        dump, note = backup.dump
        nextcloud_restore.checked_copy(dump, target / nextcloud_restore.SQL, note['sha256'])
        failed = None
    except (OSError, RuntimeError, ValueError) as exc:
        failed = exc
    check(failed is None, f'its backup unpacked into {target}, every checksum matching', failed)
    if failed:
        return
    # The database's own row for the file: "files/<name>" in its file table.
    held = f'files/{name}'.encode() in (target / nextcloud_restore.SQL).read_bytes()
    check(held, f"the restored Nextcloud database has {name}'s row")
    program = nextcloud_restore.VERSION_PHP
    same = same_file(data / program, target / program)
    check(same is True, f'the restored {program} is the same as the server\'s', same)


def round_trip():
    config = settings()
    media = Path(config['media_mount'])
    mark = secrets.token_hex(4)
    playlist, name = f'NekoServer round trip {mark}', f'neko-round-trip-{mark}.txt'
    make_playlist(config, playlist)
    upload_file(config, name, f'NekoServer backup round trip {mark}\n'.encode())
    apps, cloud = nightly_backup(media)
    for app in ('navidrome', 'nextcloud'):
        said = answer(app, APPS[app][2])
        check(
            healthy(app, said), f'{app} answers again after the backup', said if isinstance(said, Exception) else None
        )
    restored = media / RESTORED
    restored.mkdir(mode=0o700, exist_ok=True)
    if apps:
        apps_restored(config, apps, restored / f'apps-round-trip-{mark}', playlist)
    if cloud:
        nextcloud_restored(config, cloud, restored / f'nextcloud-round-trip-{mark}', name)
    return finished()


if __name__ == '__main__':
    commands = {'config': write_config, 'check': check_server, 'backup': round_trip}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
