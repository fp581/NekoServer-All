#!/usr/bin/env python3
"""Immich 4 on a real PC (a GitHub runner): a new install of it, and the update of a server
that runs Immich 3, with photos in it (.github/workflows/real-apps.yml, jobs real-home and
real-immich-upgrade).

Run in the NekoServer folder (a fresh install of this release); my-config.json is the one
there:

  sudo python3 lab/immich_upgrade.py fresh        after setup on a new server: Immich 4 runs,
                                                  its cache folder is NekoServer's
  sudo python3 lab/immich_upgrade.py no-cache     after the monthly check: its snapshot holds
                                                  the database and not the cache folder

  python3 lab/immich_upgrade.py config            the settings for a server with photos only,
                                                  Immich pinned to the newest Immich 3
  sudo python3 lab/immich_upgrade.py photos       photos uploaded and put in an album
  sudo python3 lab/immich_upgrade.py found        the update check finds Immich 4, which waits
                                                  for the owner, and Immich 3 still runs
  sudo python3 lab/immich_upgrade.py undone       Update now, with a photo file changed while
                                                  the new Immich is checked: the database was
                                                  really upgraded by then, and all of it must
                                                  be undone
  sudo python3 lab/immich_upgrade.py updated      Update now: Immich 4 runs with every photo

Each check prints PASS or FAIL with what it saw (never a password or a key); exit 1 when
one failed."""

import hashlib
import json
import secrets
import struct
import subprocess
import sys
import tarfile
import threading
import time
import uuid
import zlib
from pathlib import Path

import real_home
from real_setup import HERE, SETTINGS, check, finished

# NekoServer's own modules, beside this folder.
sys.path.insert(0, str(HERE))
import account_setup  # noqa: E402
import account_store  # noqa: E402
import neko_common  # noqa: E402
from modules import photos  # noqa: E402

OLD_MAJOR, NEW_MAJOR = 3, 4
OLD_POSTGRES, NEW_POSTGRES = '14', '19'
ALBUM = 'Summer by the sea'
PHOTOS = 5
UPLOADED = Path('/var/tmp/neko-lab-photos.json')  # the photos sent to Immich: id and checksum
CHECK_UNIT = 'nekoserver-update-check.service'
JOURNAL = Path('/etc/nekoserver-backups/maintenance-resume.json')
INSTALLING = 'updating'  # the journal's phase once anything changes
CHANGED_FILE = 'upload/changed-by-the-lab.txt'


def write_config():
    """The settings of real_home.py config with Photos alone, on Immich 3."""
    real_home.write_config()
    config = json.loads(SETTINGS.read_text())
    config['media_apps'] = dict.fromkeys(config['media_apps'], False) | {'photos': True}
    config['nextcloud']['enabled'] = False
    config['profiles']['media'] = [s for s in config['profiles']['media'] if s not in ('nextcloud', 'music')]
    config['photos']['immich_version'] = photos.newest_fix_release(OLD_MAJOR, real_home.with_token)
    SETTINGS.write_text(json.dumps(config, indent=2) + '\n')
    print('Immich', config['photos']['immich_version'], 'will be installed')


def immich(config):
    """Immich's API, signed in with the login setup saved for it."""
    entry = account_store.get(config, 'immich')
    client = account_setup.Client('immich')
    login = {'email': entry['username'], 'password': entry['password']}
    client.headers['Authorization'] = 'Bearer ' + client.call('/api/auth/login', 'POST', login)['accessToken']
    return client


def database(config):
    return Path(config['data_mount']) / 'appdata/immich/postgres'


def postgres_at(folder):
    """The PostgreSQL that made the database in `folder`; None when there is none."""
    made = folder / 'PG_VERSION'
    return made.read_text().strip() if made.is_file() else None


def cache(config):
    return Path(config['data_mount']) / 'appdata/immich/cache'


def runs_immich(config, major):
    """The Immich major that answers now."""
    real_home.check_app(config, 'immich')
    said = json.loads(real_home.answer('immich', '/api/server/version'))
    check(said.get('major') == major, f'Immich {major} runs', said)


def fresh():
    config = real_home.settings()
    runs_immich(config, NEW_MAJOR)
    version = postgres_at(database(config) / NEW_POSTGRES)
    check(version == NEW_POSTGRES, f'its database is PostgreSQL {NEW_POSTGRES}', version)
    check((cache(config) / '.nekoserver-cache').is_file(), f'its cache folder is {cache(config)}, made by NekoServer')
    server = subprocess.run(
        ['docker', 'inspect', '--format', '{{json .Mounts}}', 'immich_server'],
        capture_output=True,
        text=True,
        check=True,
    )
    bound = {mount['Destination']: mount['Source'] for mount in json.loads(server.stdout)}
    check(bound.get('/cache') == str(cache(config)), "Immich's server uses that folder", bound)
    return finished()


def no_cache_in_snapshot():
    config = real_home.settings()
    newest = sorted((Path(config['media_mount']) / 'backups/monthly').glob('*/data.tar'))[-1]
    with tarfile.open(newest) as archive:
        names = [name for name in archive.getnames() if name.startswith('appdata/immich/')]
    check(any(name.endswith('/PG_VERSION') for name in names), "the snapshot holds Immich's database")
    held = [name for name in names if name.startswith('appdata/immich/cache')]
    check(not held, "it does not hold Immich's cache folder", held[:5])
    return finished()


def picture(number):
    """A small PNG picture unlike any other."""

    def chunk(kind, content):
        body = kind + content
        return struct.pack('>I', len(content)) + body + struct.pack('>I', zlib.crc32(body))

    side = 64
    rows = b''.join(b'\x00' + secrets.token_bytes(side * 3) for _ in range(side))
    header = struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0)
    text = b'Comment\x00NekoServer lab photo ' + str(number).encode()
    parts = [(b'IHDR', header), (b'tEXt', text), (b'IDAT', zlib.compress(rows)), (b'IEND', b'')]
    return b'\x89PNG\r\n\x1a\n' + b''.join(chunk(*part) for part in parts)


def upload(client, name, content):
    """One photo sent as Immich's own apps send it: its id."""
    edge = uuid.uuid4().hex
    fields = {'fileCreatedAt': '2026-07-01T10:00:00.000Z', 'fileModifiedAt': '2026-07-01T10:00:00.000Z'}
    body = b''.join(
        f'--{edge}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    )
    head = f'--{edge}\r\nContent-Disposition: form-data; name="assetData"; filename="{name}"\r\n'
    body += f'{head}Content-Type: image/png\r\n\r\n'.encode() + content + f'\r\n--{edge}--\r\n'.encode()
    sent = {'Content-Type': f'multipart/form-data; boundary={edge}'}
    return client.call('/api/assets', 'POST', body, headers=sent)['id']


def add_photos():
    config = real_home.settings()
    runs_immich(config, OLD_MAJOR)
    client = immich(config)
    sent = {}
    for number in range(PHOTOS):
        content = picture(number)
        sent[upload(client, f'sea-{number}.png', content)] = hashlib.sha256(content).hexdigest()
    album = client.call('/api/albums', 'POST', {'albumName': ALBUM, 'assetIds': list(sent)})
    UPLOADED.write_text(json.dumps({'album': album['id'], 'photos': sent}))
    photos_there(config, 'uploaded')
    return finished()


def photos_there(config, when):
    """The album is there with every photo, and each photo opens and is the one sent."""
    sent = json.loads(UPLOADED.read_text())
    client = immich(config)
    album = client.call('/api/albums/' + sent['album'])
    seen = (album.get('albumName'), album.get('assetCount'))
    check(seen == (ALBUM, len(sent['photos'])), f'{when}: the album "{ALBUM}" has its photos', seen)
    same = [
        hashlib.sha256(client.call(f'/api/assets/{photo}/original', raw=True)).hexdigest() == checksum
        for photo, checksum in sent['photos'].items()
    ]
    check(all(same), f'{when}: each of the {len(same)} photos opens and is the one that was uploaded', same)


def waiting(config):
    """Immich's versions waiting on the Updates page, and its record of the last try."""
    folder = Path(config['data_mount']) / 'backups/updates'

    def read(name):
        path = folder / name
        return json.loads(path.read_text()) if path.is_file() else {}

    return read('pending.json').get('apps', {}).get('immich', []), read('immich-major.json')


def ran(unit):
    """The unit run to its end, with its log shown."""
    done = subprocess.run(['systemctl', 'start', unit], capture_output=True, text=True, check=False)
    log = subprocess.run(
        ['journalctl', '-u', unit, '-n', '60', '--no-pager', '-o', 'cat'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    print(f'   {unit} said:\n     ' + '\n     '.join(log.strip().splitlines()))
    return done.returncode == 0


def find_update():
    config = real_home.settings()
    check(ran(CHECK_UNIT), 'the update check ran by its own unit')
    found, _ = waiting(config)
    majors = [row for row in found if row['version'].startswith(f'v{NEW_MAJOR}.')]
    check(len(majors) == 1, f'it found Immich {NEW_MAJOR}', [row['version'] for row in found])
    needs = majors[0].get('needs') or {} if majors else {}
    enough = [drive['free'] >= drive['needed'] for drive in needs.get('drives', [])]
    check(enough and all(enough), 'it measured the room the update needs, and there is enough', needs)
    runs_immich(config, OLD_MAJOR)
    return finished()


def update_now(config):
    found, _ = waiting(config)
    newest = next(row for row in found if row['version'].startswith(f'v{NEW_MAJOR}.'))
    return ran(f"nekoserver-update-now@immich:{newest['sig']}.service")


def change_a_photo_file(library, done):
    """Once the update has begun to change things, a file added to the photo library: the
    check of the photo files, the last one before the update is kept, then fails."""
    while not done.is_set():
        try:
            if json.loads(JOURNAL.read_text()).get('phase') == INSTALLING:
                (library / CHANGED_FILE).write_text('changed while the new Immich was checked\n')
                return
        except (OSError, ValueError):
            pass  # no update at work yet, or its journal is being written
        time.sleep(0.2)


def undone_update():
    config = real_home.settings()
    library, done = neko_common.photo_library(config), threading.Event()
    watcher = threading.Thread(target=change_a_photo_file, args=(library, done))
    watcher.start()
    try:
        update_now(config)
    finally:
        done.set()
        watcher.join()
    changed = library / CHANGED_FILE
    check(changed.is_file(), 'a photo file was changed while the new Immich was checked')
    _, record = waiting(config)
    check(record.get('state') == 'undone', 'the update was undone', record)
    check('photo files changed' in record.get('reason', ''), 'for the reason the lab made', record.get('reason'))
    changed.unlink(missing_ok=True)
    runs_immich(config, OLD_MAJOR)
    version = postgres_at(database(config))
    check(version == OLD_POSTGRES, f'the database is PostgreSQL {OLD_POSTGRES} again', version)
    photos_there(config, 'after the undo')
    aside = list(database(config).parent.parent.glob('immich.neko-failed-*/postgres/*/PG_VERSION'))
    upgraded = [path for path in aside if path.parent.name == NEW_POSTGRES]
    check(len(upgraded) == 1, 'the upgraded database is set aside, so it really was upgraded', [str(p) for p in aside])
    chosen = Path(config['data_mount']) / 'backups/updates/approved.json'
    kept = json.loads(chosen.read_text())['apps'] if chosen.is_file() else {}
    check('immich' not in kept, 'no update night tries it again', kept)
    return finished()


def finished_update():
    config = real_home.settings()
    check(update_now(config), 'Update now ended well')
    _, record = waiting(config)
    check(record.get('state') == 'installed', 'the update was kept', record)
    check(record.get('files', 0) >= PHOTOS, 'it says how many photo files it checked', record.get('files'))
    runs_immich(config, NEW_MAJOR)
    photos_there(config, 'after the update')
    folder = database(config)
    version = postgres_at(folder / NEW_POSTGRES)
    check(version == NEW_POSTGRES, f'the database is PostgreSQL {NEW_POSTGRES}', version)
    earlier = folder / f'{OLD_POSTGRES}.bak'
    check(not earlier.exists(), 'the earlier database is not left beside it')
    copies = list((Path(config['media_mount']) / 'backups/immich-before-upgrade').glob('immich-*.sql'))
    check(len(copies) == 1, 'the second copy of the earlier database is on the media drive', [p.name for p in copies])
    return finished()


COMMANDS = {
    'fresh': fresh,
    'no-cache': no_cache_in_snapshot,
    'config': write_config,
    'photos': add_photos,
    'found': find_update,
    'undone': undone_update,
    'updated': finished_update,
}


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    sys.exit(COMMANDS[sys.argv[1]]())
