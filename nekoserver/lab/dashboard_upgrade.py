#!/usr/bin/env python3
"""The dashboard's "Upgrade NekoServer", run for real on a PC (a GitHub runner) that has an
earlier release installed (.github/workflows/real-apps.yml, job real-setup).

  sudo python3 lab/dashboard_upgrade.py                the upgrade
  sudo python3 lab/dashboard_upgrade.py --fail-late    the same with a release whose last
                                                       step fails, to see the old one put back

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


def failing_late():
    """The checked-out commit's files with FAILS_LATE added to its last step, as a git tree:
    nothing else differs, and neither the folder nor its branch is changed."""
    step = git('hash-object', '-w', '--stdin', input=git('show', f'HEAD:{LAST_STEP}') + FAILS_LATE).decode().strip()
    with tempfile.TemporaryDirectory() as own:
        index = {**os.environ, 'GIT_INDEX_FILE': str(Path(own) / 'index')}
        git('read-tree', 'HEAD', env=index)
        git('update-index', '--cacheinfo', f'100644,{step},{LAST_STEP}', env=index)
        return git('write-tree', env=index).decode().strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fail-late', action='store_true', help="the offered release's last step fails")
    asked = parser.parse_args()
    old = installed_release()
    version = new_version()
    tag = 'v' + version
    payload = packed(version, failing_late() if asked.fail_late else 'HEAD')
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
