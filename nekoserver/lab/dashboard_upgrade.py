#!/usr/bin/env python3
"""The dashboard's "Upgrade NekoServer", run for real on a PC (a GitHub runner) that has an
earlier release installed (.github/workflows/real-apps.yml, job real-setup).

  sudo python3 lab/dashboard_upgrade.py                the upgrade
  sudo python3 lab/dashboard_upgrade.py --fail-late    the same with a release whose last
                                                       step fails, to see the old one put back
  sudo python3 lab/dashboard_upgrade.py --blocks-port nekoservers
  sudo python3 lab/dashboard_upgrade.py --blocks-port someones
                                                       the same with a made-up next release
                                                       (this commit under NEXT) that fails and
                                                       leaves a container on Sonarr's port, so
                                                       the first way back fails too: one of
                                                       NekoServer's own, which the second try
                                                       clears, or someone else's, which it must
                                                       leave alone, and stop

Run in the NekoServer folder of the release being upgraded to. The button starts the
upgrade service of the release the server runs (nekoserver-upgrade@<tag>), which runs
that release's own upgrade.py: it downloads the new release from GitHub, runs its setup
without a terminal, checks the result and puts the old release back if it fails. This
does the same through the old release's own code, kept on the SSD, with one difference:
the release is not on GitHub yet, so the download is this folder's checked-out commit
(HEAD), packed the way GitHub packs a tag (`git archive`, one top folder).

Exit code: 0 when the server runs the new release, 1 when it was put back, 2 when it
needs you (the old upgrade's own codes)."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


HERE = Path.cwd()


def new_version():
    text = (HERE / 'neko_common.py').read_text()
    return re.search(r"^VERSION = '([0-9a-z.-]+)'$", text, re.MULTILINE)[1]


# The service the dashboard's button starts, as the release the server runs installed it.
UPGRADE_UNIT = Path('/etc/systemd/system/nekoserver-upgrade@.service')


def installed_release():
    """The folder of the release the server runs now, on the SSD: the one whose upgrade.py
    its upgrade service runs. A newer one can be kept beside it (an upgrade put back)."""
    found = re.search(r' (/\S+)/upgrade\.py run ', UPGRADE_UNIT.read_text()) if UPGRADE_UNIT.is_file() else None
    if not found:
        sys.exit(f'{UPGRADE_UNIT} names no installed release: install one first')
    return Path(found[1])


def git(*args, **options):
    """What a git command says about the repository of this folder."""
    return subprocess.run(['git', *args], cwd=HERE.parent, capture_output=True, check=True, **options).stdout


def packed(version, tree='HEAD'):
    """The checked-out commit (or `tree`) as GitHub's tag download is: a .tar.gz with one top folder."""
    return git('archive', '--format=tar.gz', f'--prefix=NekoServer-All-{version}/', tree)


# --fail-late: setup's last step in the offered release does its whole work, then fails, so
# the release before is put back over everything the new one writes.
LAST_STEP = 'nekoserver/modules/maintenance.py'
FAILS_LATE = b"""

whole_step = run


def run(context):
    whole_step(context)
    raise RuntimeError('This step is made to fail (lab/dashboard_upgrade.py --fail-late).')
"""


# --blocks-port: the container on Sonarr's port, by whose it is: its name and its Docker
# project. NekoServer knows its own by the project's name (back_blockers.PROJECTS).
BLOCKERS = {'nekoservers': 'neko-lab-newer', 'someones': 'someones-app'}
SONARR = 'neko-sonarr-sonarr-1'
SONARR_PORT = 8989
# Sonarr's own image, so nothing is downloaded; it only sleeps.
BLOCKS_PORT = """

import subprocess


def docker(*words):
    return subprocess.run(['docker', *words], check=True, capture_output=True, text=True).stdout.strip()


def fails(context):
    image = docker('inspect', '--format', '{{.Image}}', '%(sonarr)s')
    docker('stop', '%(sonarr)s')
    labels = ['com.docker.compose.project=%(name)s', 'com.docker.compose.service=app']
    docker(
        'run', '--detach', '--name', '%(name)s', '--restart', 'unless-stopped',
        *(word for label in labels for word in ('--label', label)),
        '--publish', '%(port)d:%(port)d', '--entrypoint', 'sleep', image, 'infinity',
    )
    raise RuntimeError('This step is made to fail (lab/dashboard_upgrade.py --blocks-port).')


whole_step = run


def run(context):
    whole_step(context)
    fails(context)
"""
# The release after this one, for a server that runs this commit already: every file that
# says the release's number (tests/test_release_number.py), with the words before it there.
NEXT = '99.0.0'
NUMBERED = {
    'nekoserver/neko_common.py': "\nVERSION = '",
    'nekoserver/config.json': 'NekoServer v',
    'nekoserver/runtime/Cargo.toml': '\nversion = "',
    'nekoserver/runtime/Cargo.lock': 'name = "nekoserver-runtime"\nversion = "',
}


def committed(path):
    return git('show', f'HEAD:{path}')


def changed(files):
    """The checked-out commit's files with `files` ({path: bytes}) in place of its own, as a
    git tree: nothing else differs, and neither the folder nor its branch is changed."""
    with tempfile.TemporaryDirectory() as own:
        index = {**os.environ, 'GIT_INDEX_FILE': str(Path(own) / 'index')}
        git('read-tree', 'HEAD', env=index)
        for path, content in files.items():
            blob = git('hash-object', '-w', '--stdin', input=content).decode().strip()
            git('update-index', '--cacheinfo', f'100644,{blob},{path}', env=index)
        return git('write-tree', env=index).decode().strip()


def failing_late():
    """This commit with FAILS_LATE added to its last step."""
    return changed({LAST_STEP: committed(LAST_STEP) + FAILS_LATE})


def next_release(version, blocker):
    """This commit under the number NEXT, with BLOCKS_PORT added to its last step."""
    files = {
        path: committed(path).replace((before + version).encode(), (before + NEXT).encode(), 1)
        for path, before in NUMBERED.items()
    }
    adds = BLOCKS_PORT % {'sonarr': SONARR, 'port': SONARR_PORT, 'name': BLOCKERS[blocker]}
    return changed({**files, LAST_STEP: committed(LAST_STEP) + adds.encode()})


def offered(asked):
    """(version, git tree) of the release the upgrade is to."""
    version = new_version()
    if asked.blocks_port:
        return NEXT, next_release(version, asked.blocks_port)
    return version, failing_late() if asked.fail_late else 'HEAD'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fail-late', action='store_true', help="the offered release's last step fails")
    parser.add_argument('--blocks-port', choices=tuple(BLOCKERS), help="the offered release blocks Sonarr's port")
    asked = parser.parse_args()
    old = installed_release()
    version, tree = offered(asked)
    tag = 'v' + version
    payload = packed(version, tree)
    print(f'Upgrading from {old.name} to {tag}, as the dashboard does ({len(payload) // 1024} KB packed)', flush=True)

    # The old release's own code, as its upgrade service runs it (never this folder's).
    sys.path.insert(0, str(old))
    import upgrade

    settings = old / 'config.json'
    config = json.loads(settings.read_text())
    recovery = upgrade.ssd(config) / 'installer/recovery.lock'

    def download(url, what, limit, timeout=30, **_):
        print(f'   download of {url} answered with this commit', flush=True)
        return payload

    def run(out):
        return upgrade.upgrade(tag, settings, out, recovery=recovery, get=download)

    def said(line):
        print(line, flush=True)

    return upgrade.reported(config, 'nekoserver-upgrade@' + tag, run, out=said)


if __name__ == '__main__':
    sys.exit(main())
