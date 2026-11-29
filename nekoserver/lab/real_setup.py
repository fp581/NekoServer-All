#!/usr/bin/env python3
"""Setup itself, run for real on a PC (a GitHub runner): a fresh install, and upgrades from
earlier releases, each ending with the apps connected, Byparr running and the download
sites Cloudflare guards in Prowlarr. (.github/workflows/real-apps.yml, job real-setup.)

Run in a NekoServer folder (the release being installed); my-config.json is the one there:

  python3 lab/real_setup.py config     the settings a person with one disk answers: the
                                       media apps, both parts on the system disk
  python3 lab/real_setup.py accounts   the logins a person at the terminal is asked for,
                                       made for them (Enter: strong passwords made)
  python3 lab/real_setup.py check      what must be true afterwards

The unit tests and lab/real_sources.py run setup's steps one by one against the apps; this
runs install.sh as a person does, so what happens between the steps (the Compose files
written on an upgrade, Byparr started beside Prowlarr, the step that connects the apps)
is tried too. Each check prints PASS or FAIL with what it saw; exit 1 when one failed."""

import importlib.util
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# The NekoServer folder it runs in, and the settings there. Never one named on the
# command line: the checks of this release run against an older release's folder too.
HERE = Path.cwd()
SETTINGS = HERE / 'my-config.json'
PROWLARR = 'http://127.0.0.1:9696'
# The parts a PC with one disk keeps on it (modules/storage.py SYSTEM_FOLDERS).
FOLDERS = {'data_ssd': '/var/lib/nekoserver/apps', 'media_hdd': '/var/lib/nekoserver/media'}
# The apps Prowlarr hands its sources to (media-connect.py connects each).
LINKED = ('Sonarr', 'Radarr', 'Lidarr')


def system_filesystem():
    uuid, fstype = subprocess.run(
        ['findmnt', '-no', 'UUID,FSTYPE', '--target', '/'], capture_output=True, text=True, check=True
    ).stdout.split()
    return uuid, fstype


def write_config():
    """The settings of a person who chose the media apps and the one disk: what the
    wizard writes for that (the rest as the template has it)."""
    # The template of the release in this folder (an older one, for an upgrade).
    config = json.loads((HERE / 'config.json').read_text())
    uuid, fstype = system_filesystem()
    config['storage'] = {key: {'uuid': uuid, 'fstype': fstype, 'folder': folder} for key, folder in FOLDERS.items()}
    config['timezone'] = 'UTC'
    config['media']['uid'] = config['media']['gid'] = 1001  # the runner's account
    SETTINGS.write_text(json.dumps(config, indent=2) + '\n')
    print(f'Settings for one disk ({fstype} {uuid[:8]}...) written to {SETTINGS}')


def make_logins():
    """The apps' logins, as a person at the terminal answers the accounts page with Enter
    (strong passwords made for each). Setup asks for them only at a terminal, and the
    runner has none; once saved, setup goes on by itself. Uses the account_store of the
    release in this folder (the same page since 1.0.0), after storage mounted the SSD."""
    sys.path.insert(0, str(HERE))
    import account_store

    config = json.loads(SETTINGS.read_text())
    apps = account_store.selected(config, ('media',))
    account_store.collect(config, apps, prompt=lambda *_: '', allow_corrections=False)
    print('Logins made for:', ', '.join(apps))


FAILED = []


def check(condition, text, saw=None):
    if condition:
        print(f'PASS: {text}', flush=True)
    else:
        FAILED.append(text)
        print(f'FAIL: {text}' + (f'\n   saw: {saw}' if saw is not None else ''), flush=True)


def prowlarr(key, path):
    request = urllib.request.Request(PROWLARR + '/api/v1' + path, headers={'X-Api-Key': key})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def running_containers():
    names = subprocess.run(
        ['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, check=False
    ).stdout
    return set(names.split())


def setup_finished(data):
    """Setup's own record of its steps: each done (one that waits for the person, such as
    Tailscale's sign-in, is not in the media profile)."""
    try:
        saved = json.loads((data / 'installer' / 'state' / 'state.json').read_text())
    except (OSError, ValueError):
        saved = {}
    states = {name: row.get('status') for name, row in saved.items() if isinstance(row, dict)}
    failed = {step: status for step, status in states.items() if status not in ('success', 'skipped')}
    check(states and not failed, 'every step of setup finished', failed or states)
    containers = running_containers()
    print('   running:', ', '.join(sorted(containers)))
    check('neko-prowlarr-byparr-1' in containers, 'Byparr runs beside Prowlarr')


def sources_added(key):
    """The recommended sources, Byparr's proxy and the apps Prowlarr hands them to;
    Prowlarr's sources by name."""
    indexers = {row['name']: row for row in prowlarr(key, '/indexer')}
    print('   Prowlarr has:', ', '.join(sorted(indexers)))
    spec = importlib.util.spec_from_file_location('media_connect', HERE / 'media-connect.py')
    connect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(connect)
    schemas = {str(s.get('name')).casefold(): s for s in prowlarr(key, '/indexer/schema')}
    wanted = [
        connect.indexer_name(schemas[n])
        for n in connect.recommended_names()
        if n in schemas and not connect.needs_login(schemas[n])
    ]
    missing = [n for n in wanted if n not in indexers]
    check(not missing, 'every recommended source that needs no login is in Prowlarr', missing)
    tags = {t['id']: t['label'] for t in prowlarr(key, '/tag')}
    proxies = prowlarr(key, '/indexerproxy')
    check(any(p.get('implementation') == connect.PROXY_KIND for p in proxies), "Prowlarr has Byparr's proxy", proxies)
    through = sorted(n for n, row in indexers.items() if connect.CLOUDFLARE_TAG in {tags.get(t) for t in row['tags']})
    print('   through Byparr:', ', '.join(through) or 'none')
    linked = {row.get('name') for row in prowlarr(key, '/applications')}
    missing_links = [app for app in LINKED if app not in linked]
    check(not missing_links, 'Prowlarr hands its sources to Sonarr, Radarr and Lidarr', sorted(linked))
    return indexers


def torrentio_finds(key, torrentio):
    """A search through Prowlarr's Torznab answer, as Sonarr and Radarr make it."""
    query = urllib.parse.urlencode({'apikey': key, 't': 'movie', 'imdbid': '0063350'})
    try:
        with urllib.request.urlopen(f'{PROWLARR}/{torrentio["id"]}/api?{query}', timeout=180) as answer:
            found = answer.read().count(b'<item>')
    except OSError as exc:  # HTTPError included
        found = f'no answer ({exc})'
    check(isinstance(found, int) and found > 0, 'Torrentio finds a film through Prowlarr', found)


def check_server():
    sys.path.insert(0, str(HERE))
    import neko_common

    config = json.loads(SETTINGS.read_text())
    data = Path(config['data_mount'])
    print(f'This folder holds NekoServer {neko_common.VERSION}')
    setup_finished(data)
    text = (data / 'appdata' / 'prowlarr' / 'config.xml').read_text()
    key = re.search(r'<ApiKey>([^<]+)</ApiKey>', text).group(1)
    indexers = sources_added(key)
    if 'Torrentio' in indexers:
        torrentio_finds(key, indexers['Torrentio'])
    print('\nAll passed.' if not FAILED else '\nFailed: ' + '; '.join(FAILED))
    return 1 if FAILED else 0


if __name__ == '__main__':
    commands = {'config': write_config, 'accounts': make_logins, 'check': check_server}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
