#!/usr/bin/env python3
"""The dashboard's Restore page against a real install (.github/workflows/real-apps.yml, job
real-home), through the dashboard's own web server and control service, as a browser asks.

Run in the NekoServer folder after lab/real_home.py backup, which made a nightly app backup
with a playlist in it:

  sudo python3 lab/real_restore_page.py

It uploads a new photo to Immich and has the photo copy made by its own unit. It chooses a
dashboard PIN, saved as setup saves it (setup answered with Enter left the server without
one). Then:
- without the PIN, the page's requests are refused;
- a look finds the photo copy and the nightly app backup;
- every photo is restored into a new folder, each the same as Immich's own file;
- that one photo, found in the backup's list of names, is restored alone;
- Navidrome's settings are restored alone, each file as the night's list has it, with its
  owner, and the playlist in its database;
- a restore is refused while another task holds the server;
- no photo's name is in the services' logs, and nothing Immich has was changed.

Each check prints PASS or FAIL with what it saw (never a password, a PIN or a key); exit 1
when one failed."""

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

import real_home
from real_setup import check, finished, wait_until

DASHBOARD = 'http://127.0.0.1:8787'
PHOTO_COPY = 'nekoserver-immich-db-backup.service'  # with the weekly schedule, the photo copy too
LOGS_OF = ('nekoserver-restore.service', 'nekoserver-control.service', 'nekoserver-dashboard.service')
AN_HOUR = 3600  # a photo this old is old enough to be copied (archive_min_age_seconds)
JOB_LIMIT = 600
CONTROL_STARTS = 60  # seconds the control service gets to answer after its restart
ANSWER_OF = {'look': 'found', 'names': 'names', 'check': 'plan', 'restore': 'result'}


class Page:
    """The Restore page's requests, with the headers a browser sends."""

    def __init__(self):
        self.token = None

    def ask(self, name, **body):
        headers = {'Content-Type': 'application/json', 'Origin': DASHBOARD, 'Sec-Fetch-Site': 'same-origin'}
        if self.token:
            headers['X-Neko-Token'] = self.token
        request = urllib.request.Request(f'{DASHBOARD}/api/control/{name}', json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as refused:
            return json.load(refused)

    def unlock(self, pin):
        answer = self.ask('unlock', pin=pin)
        self.token = answer.get('token')
        return answer

    def job(self, job, **fields):
        """One job asked for and followed to its end, as the page does; its answer."""
        started = self.ask('restore-start', job=job, **fields)
        if not started.get('ok'):
            return started
        deadline = time.monotonic() + JOB_LIMIT
        while time.monotonic() < deadline:
            state = self.ask('restore-state')
            answer = state.get(ANSWER_OF[job]) or {}
            if not state.get('working') and answer.get('id') == started['id']:
                return answer
            time.sleep(1)
        return {'state': 'no answer in time'}

    def restore(self, **choice):
        """Checked, then restored: (the new folder, how it ended)."""
        plan = self.job('check', **choice)
        if plan.get('state') != 'done':
            return None, plan
        return Path(plan['target']), self.job('restore', plan=plan['id'])


def new_photo():
    """A small PNG no one else has."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))

    side = 64
    rows = b''.join(b'\0' + secrets.token_bytes(3 * side) for _ in range(side))
    header = struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')


def upload_photo(config, name, content):
    """The photo uploaded to Immich with its administrator's saved login, as its app does."""
    import account_setup
    import account_store

    entry = account_store.get(config, 'immich')
    client = account_setup.Client('immich')
    signed = client.call('/api/auth/login', 'POST', {'email': entry['username'], 'password': entry['password']})
    taken = '2026-01-02T03:04:05.000Z'
    fields = {'deviceAssetId': name, 'deviceId': 'nekoserver-lab', 'fileCreatedAt': taken, 'fileModifiedAt': taken}
    mark = secrets.token_hex(16)
    parts = [f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items()]
    parts.append(
        f'--{mark}\r\nContent-Disposition: form-data; name="assetData"; filename="{name}"\r\n'
        'Content-Type: image/png\r\n\r\n'
    )
    body = ''.join(parts).encode() + content + f'\r\n--{mark}--\r\n'.encode()
    headers = {'Authorization': 'Bearer ' + signed['accessToken']}
    headers['Content-Type'] = f'multipart/form-data; boundary={mark}'
    try:
        client.call('/api/assets', 'POST', body, raw=True, headers=headers)
    except account_setup.HTTPFailure as exc:
        return exc
    return None


def originals(library):
    """{path under the library: its bytes' checksum} of the photos the copy takes."""
    found = {}
    for part in ('upload', 'library'):
        for path in (library / part).rglob('*') if (library / part).is_dir() else ():
            if path.is_file() and not path.name.startswith('.'):
                found[path.relative_to(library).as_posix()] = checksum(path)
    return found


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def restored_files(folder):
    found = (p for p in folder.rglob('*') if p.is_file() and not p.name.startswith('.'))
    return {p.relative_to(folder).as_posix(): checksum(p) for p in found}


def photo_backed_up(config, library):
    """A new photo in Immich and in the photo copy: its path in the library, or None."""
    content = new_photo()
    failed = upload_photo(config, f'neko-restore-{secrets.token_hex(4)}.png', content)
    check(failed is None, 'Immich took a new photo', failed)
    wanted = hashlib.sha256(content).hexdigest()
    path = next((path for path, found in originals(library).items() if found == wanted), None)
    check(path is not None, 'the photo is in Immich\'s library')
    if path is None:
        return None
    old = time.time() - AN_HOUR
    os.utime(library / path, (old, old))
    ran = subprocess.run(['systemctl', 'start', PHOTO_COPY], capture_output=True, text=True, check=False)
    check(ran.returncode == 0, f'the photo copy ran by its own unit ({PHOTO_COPY})', ran.stderr.strip())
    return path


def recommended(found, kind):
    """The backup a look recommends for this kind on the media drive (its entry), or None."""
    kinds = {row['kind']: row for row in found.get('kinds', [])}
    places = [place for place in kinds.get(kind, {}).get('places', []) if place['place'] == 'hdd']
    backups = places[0]['backups'] if places else []
    return next((backup for backup in backups if backup['recommended']), None)


def photos_restored(page, backup, library):
    before = originals(library)
    target, done = page.restore(what='photos', backup=backup['id'])
    check(done.get('state') == 'done', 'every photo restored from the page', done.get('message') or done)
    if done.get('state') != 'done':
        return
    got = restored_files(target)
    check(got == before, f'the {len(got)} restored photos are the same as Immich\'s {len(before)}')
    check(originals(library) == before, 'Immich\'s own photos are as they were')
    check(target.parent.name == real_home.RESTORED, 'they went into a new folder', target)


def one_photo_restored(page, backup, library, path):
    folder, _, name = path.rpartition('/')
    choice = {'what': 'photos', 'backup': backup['id']}
    names = page.job('names', **choice, folder=folder)
    listed = [entry['path'] for entry in names.get('entries', [])]
    check(path in listed, 'the backup\'s list of names has the new photo', len(listed))
    target, done = page.restore(**choice, path=path)
    check(done.get('state') == 'done', 'that one photo restored from the page', done.get('message') or done)
    if target is not None and target.is_dir():
        got = restored_files(target)
        check(got == {path: checksum(library / path)}, 'the folder holds that photo alone, the same as Immich\'s')
    for unit in LOGS_OF:
        log = subprocess.run(
            ['journalctl', '-u', unit, '--no-pager', '-o', 'cat'], capture_output=True, text=True, check=False
        )
        check(name not in log.stdout, f'the photo\'s name is not in the log of {unit}')


def app_restored(page, backup, media):
    app = 'navidrome'
    check(app in backup.get('apps', []), f'the nightly app backup holds {app}', backup.get('apps'))
    night = media / real_home.APP_SNAPSHOTS / backup['id'].partition(':')[2]
    target, done = page.restore(what='apps', who=app, backup=backup['id'])
    check(done.get('state') == 'done', f'{app}\'s settings restored from the page', done.get('message') or done)
    if done.get('state') != 'done':
        return
    rows = json.loads((night / 'manifest.json').read_text())['files']
    own = [row for row in rows if row['path'].startswith(f'appdata/{app}/') and row['kind'] == 'file']
    wrong = [row['path'] for row in own if not as_listed(target / row['path'], row)]
    check(own and not wrong, f'its {len(own)} files are as the night\'s list has them, with their owners', wrong)
    apps = sorted(p.name for p in (target / 'appdata').iterdir())
    check(apps == [app], 'no other app\'s settings came along', apps)
    held = real_home.playlists(target / f'appdata/{app}/navidrome.db')
    check(any(name.startswith('NekoServer round trip') for name in held), 'its database holds the playlist', held)
    check(len(done.get('commands', [])) == 3, 'the page has the commands that put them in place', done.get('commands'))


def as_listed(path, row):
    try:
        seen = path.stat()
    except OSError:
        return False
    return (checksum(path), seen.st_uid, seen.st_gid) == (row['sha256'], row['uid'], row['gid'])


@contextlib.contextmanager
def another_task():
    """The lock an upgrade or a drive move holds while it runs."""
    from neko_common import OPERATION_LOCK

    with open(OPERATION_LOCK, 'a') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        yield


def refused_while_busy(page, backup):
    plan = page.job('check', what='photos', backup=backup['id'])
    with another_task():
        said = page.job('restore', plan=plan.get('id'))
    check(said.get('error') == 'E47', 'a restore is refused while another task runs', said.get('message') or said)
    check(not Path(plan.get('target', '/')).exists(), 'and it made no folder')


def choose_pin():
    """A new dashboard PIN, saved and made known to the control service as setup's own
    dashboard step does it."""
    import account_store
    from modules import dashboard

    pin = account_store.generate_other('dashboard_pin')
    saved = dashboard.save_pin(dashboard.runtime_binary(), print, pin)
    check(saved, 'setup saves a dashboard PIN')
    dashboard.restart_control(print)
    return pin


def unlocked(page, pin, name, **body):
    """Whether the page takes the PIN, tried once the control service answers again after its
    restart: before that it refuses everything as unavailable, the right PIN too. The request
    `name` must need the PIN; its refusal without one shows that the service is there."""
    wait_until(lambda: page.ask(name, **body).get('error') == 'E43', CONTROL_STARTS)
    locked = page.ask(name, **body)
    check(locked.get('error') == 'E43', 'without the PIN the page is refused', locked)
    answer = page.unlock(pin)
    check(page.token, 'the dashboard PIN setup saved unlocks it', answer)
    return bool(page.token)


def main():
    config = real_home.settings()
    from neko_common import photo_library

    library, media = photo_library(config), Path(config['media_mount'])
    path = photo_backed_up(config, library)
    page = Page()
    if not unlocked(page, choose_pin(), 'restore-start', job='look'):
        return finished()
    found = page.job('look')
    photos, night = recommended(found, 'photos'), recommended(found, 'apps')
    check(photos is not None and night is not None, 'a look finds the photo copy and the nightly app backup')
    if photos and path:
        photos_restored(page, photos, library)
        one_photo_restored(page, photos, library, path)
        refused_while_busy(page, photos)
    if night:
        app_restored(page, night, media)
    return finished()


if __name__ == '__main__':
    if len(sys.argv) != 1:
        print(__doc__)
        sys.exit(2)
    sys.exit(main())
