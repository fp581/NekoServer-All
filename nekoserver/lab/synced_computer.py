#!/usr/bin/env python3
"""A computer that keeps a folder the same as Nextcloud, and what happens to its files when
the server's own are gone or older (.github/workflows/real-apps.yml, job real-sync). The
computer is Nextcloud's own command-line client, nextcloudcmd, in a container.

Run in the NekoServer folder of a server set up by lab/real_home.py, in this order:

  sudo python3 lab/synced_computer.py client      the client, in an image of its own
  sudo python3 lab/synced_computer.py new_drive   the media drive replaced by an empty one and
                                                  setup run again, nothing restored yet
  sudo python3 lab/synced_computer.py older       a rebuilt server: Nextcloud brought back from
                                                  its nightly backup by setup's Nextcloud step,
                                                  a file added after that backup gone

new_drive and older each print the files before, what the server reports, the files after, and
one line that starts with VERDICT. nextcloudcmd never asks before it deletes, as the desktop
client does not either unless its owner switched that question on. The runner has one disk: a
replaced drive is Nextcloud's folder on it moved aside while Nextcloud is stopped, so setup's
page that asks for the new drive is not tried here.

Each check prints PASS or FAIL with what it saw (never a password); exit 1 when one failed."""

import base64
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from types import SimpleNamespace
import urllib.parse
import xml.etree.ElementTree as ElementTree

import real_home
from real_home import settings
from real_setup import HERE, check, finished
from restored_nextcloud import occ, run_setup

IMAGE = 'neko-lab-nextcloudcmd'
# The Ubuntu releases whose package is the client, the newest client first (35.0.5, 33.0.7
# and 4.0.6 on 2026-12-29).
UBUNTU = ('27.04', '26.10', '26.04')
SERVER = 'http://127.0.0.1:8088'
COMPUTERS = Path('/var/tmp/neko-synced-computers')
DAV = '{DAV:}'
FINGERPRINT = '{http://owncloud.org/ns}data-fingerprint'
ASKED = (
    b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop>'
    b'<d:resourcetype/><oc:data-fingerprint/></d:prop></d:propfind>'
)
# The client's log lines worth showing: what it decided about files.
TELLING = ('fingerprint', 'RESTORING', 'INSTRUCTION_REMOVE', 'Removing', 'conflict', 'rror')
SHOWN = 25


def make_client():
    for release in UBUNTU:
        recipe = (
            f'FROM ubuntu:{release}\nRUN apt-get update && '
            'DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nextcloud-desktop-cmd\n'
        )
        built = subprocess.run(
            ['docker', 'build', '--network', 'host', '-t', IMAGE, '-'], input=recipe, text=True, check=False
        )
        if built.returncode == 0:
            break
        print(f'The client of Ubuntu {release} could not be installed: trying an older one')
    said = client('--version')
    print('CLIENT:', said.stdout.strip())
    check(said.returncode == 0 and bool(said.stdout.strip()), "Nextcloud's client runs", said.stderr)
    return finished()


def client(*command, folder=None):
    mount = ['--volume', f'{folder}:/sync'] if folder else []
    return subprocess.run(
        ['docker', 'run', '--rm', '--network', 'host', '--env', 'HOME=/tmp', *mount, IMAGE, 'nextcloudcmd', *command],
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )


class Person:
    """A Nextcloud account and the computer that keeps a folder the same as it."""

    def __init__(self, name):
        import account_setup

        self.name, self.password = name, secrets.token_hex(16)
        self.folder = COMPUTERS / name
        self.folder.mkdir(parents=True)
        occ('user:add', '--password-from-env', '--', name, password=self.password)
        self.web = account_setup.Client('nextcloud')
        self.root = f'/remote.php/dav/files/{name}/'
        basic = base64.b64encode(f'{name}:{self.password}'.encode()).decode()
        self.headers = {'Authorization': 'Basic ' + basic}

    def ask(self, path, method, content=None, **headers):
        return self.web.call(
            self.root + urllib.parse.quote(path), method, content, raw=True, headers={**self.headers, **headers}
        )

    def upload(self, path, content):
        self.ask(path, 'PUT', content, **{'Content-Type': 'text/plain'})

    def listed(self, path=''):
        """(the files the server lists below `path`, its data fingerprint)."""
        answer = self.ask(path, 'PROPFIND', ASKED, Depth='1', **{'Content-Type': 'application/xml'})
        files, fingerprint = set(), ''
        for row in ElementTree.fromstring(answer).iter(DAV + 'response'):
            found = urllib.parse.unquote(row.findtext(DAV + 'href')).removeprefix(self.root)
            if found.strip('/') == path.strip('/'):
                fingerprint = next((p.text or '' for p in row.iter(FINGERPRINT)), '')
            elif next(row.iter(DAV + 'collection'), None) is None:
                files.add(found)
            else:
                files |= self.listed(found)[0]
        return files, fingerprint

    def sync(self):
        done = client(
            '--non-interactive',
            '-u',
            self.name,
            '-p',
            self.password,
            '--path',
            '/',
            '/sync',
            SERVER,
            folder=self.folder,
        )
        lines = [line for line in (done.stdout + done.stderr).splitlines() if any(word in line for word in TELLING)]
        print(f'   the client ended with {done.returncode} and said:')
        for line in lines[:SHOWN]:
            print('     ' + line.replace(self.password, '...')[:300])
        check(done.returncode == 0, f"{self.name}'s computer synced", (done.stdout + done.stderr)[-1500:])

    def held(self):
        """{file: checksum} on the computer, the client's own notes left out."""
        return {
            str(path.relative_to(self.folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.folder.rglob('*')
            if path.is_file() and not path.name.startswith(('.sync_', '._sync_', '.owncloudsync', '.nextcloudsync'))
        }


def show(title, names):
    print(f'{title}: {len(names)}')
    for name in sorted(names):
        print('     ' + name)


def judged(person, before, situation):
    """The computer synced with the server as it is now, and what became of its files."""
    server, fingerprint = person.listed()
    show(f"SERVER REPORTS, before {person.name}'s computer syncs again", server)
    print(f'     data-fingerprint: {fingerprint or "(none)"}')
    person.sync()
    after = person.held()
    show(f"FILES AFTER on {person.name}'s computer", after)
    lost = [name for name, digest in before.items() if digest not in after.values()]
    back, _ = person.listed()
    show('SERVER REPORTS, after that sync', back)
    if lost:
        print(
            f"VERDICT ({situation}): the synced computer LOST {len(lost)} of its {len(before)} files: {', '.join(lost)}"
        )
    else:
        print(f'VERDICT ({situation}): the synced computer KEPT all of its {len(before)} files')
    check(not lost, f'{situation}: no file on the synced computer was lost', lost)
    check(not set(before) - back, f'{situation}: the server has them again', sorted(set(before) - back))


def pieces(config):
    from modules import nextcloud

    folder = Path(config['data_mount']) / nextcloud.DEFINITION
    return nextcloud, nextcloud.compose_base(folder / nextcloud.COMPOSE_FILE, folder / '.env')


def first_sync(person):
    person.sync()
    before = person.held()
    show(f"FILES BEFORE on {person.name}'s computer", before)
    return before


def new_drive():
    from neko_common import cloud_files

    config = settings()
    person = Person('lab-anna')
    person.ask('Work', 'MKCOL')
    for path in ('letter.txt', 'Work/plan.txt', 'Work/budget.txt'):
        person.upload(path, f'{path} of {person.name}\n'.encode())
    before = first_sync(person)
    check({'letter.txt', 'Work/plan.txt', 'Work/budget.txt'} <= set(before), 'the computer has the files', list(before))
    _, base = pieces(config)
    subprocess.run(base + ['stop'], check=True)
    cloud = Path(os.path.realpath(cloud_files(config))).parent
    os.rename(cloud, cloud.with_name('cloud-on-the-old-drive'))
    print(f'The media drive is new: it has no {cloud}. Setup runs again, nothing is restored yet.')
    run_setup()
    judged(person, before, 'a new media drive')
    _, fingerprint = person.listed()
    run_setup()
    check(person.listed()[1] == fingerprint, 'an ordinary setup run afterwards leaves the data-fingerprint alone')
    return finished()


def set_aside(data):
    """The apps drive as a new one has it: nothing of Nextcloud."""
    import nextcloud_restore

    for part in nextcloud_restore.PARTS:
        aside = data / 'lab-old-apps-drive' / part
        aside.parent.mkdir(parents=True, exist_ok=True)
        os.rename(data / part, aside)


def nextcloud_step(config):
    """Setup's own Nextcloud step, as when a person runs setup at a terminal and answers yes
    to bringing Nextcloud back."""
    import guided_setup

    nextcloud, _ = pieces(config)
    guided_setup.interactive = lambda ctx: True
    guided_setup.yes_no = lambda question: print(question, '[answered: yes]') or True
    nextcloud.run(SimpleNamespace(config=config, log=print, apply=True, persist_config=lambda: None))


def older():
    import nextcloud_restore
    from neko_common import cloud_files

    config = settings()
    media, files = Path(config['media_mount']), Path(os.path.realpath(cloud_files(config)))
    person = Person('lab-ben')
    person.upload('old.txt', b'there before the backup\n')
    _, night = real_home.nightly_backup(media)
    person.upload('new.txt', b'added after the backup\n')
    before = first_sync(person)
    check({'old.txt', 'new.txt'} <= set(before), 'the computer has both files', list(before))
    if not nextcloud_restore.own_ids(files):
        # Made again by Nextcloud when it needs it; not yet since the drive was replaced above.
        own = files / ('appdata_' + occ('config:system:get', 'instanceid').strip())
        own.mkdir()
        shutil.chown(own, 33, 33)
        print(f'{own.name}, which Nextcloud had not made again yet, made for it')
    _, base = pieces(config)
    subprocess.run(base + ['down'], check=True)
    (files / person.name / 'files/new.txt').unlink()
    set_aside(Path(config['data_mount']))
    print(f'The server is rebuilt with older files and the backup {night.name}: new.txt is not on it.')
    nextcloud_step(config)
    judged(person, before, 'Nextcloud brought back from a backup')
    return finished()


if __name__ == '__main__':
    commands = {'client': make_client, 'new_drive': new_drive, 'older': older}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.path.insert(0, str(HERE))
    sys.exit(commands[sys.argv[1]]())
