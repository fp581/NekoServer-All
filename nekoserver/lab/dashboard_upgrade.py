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
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path


HERE = Path.cwd()


def new_version():
    text = (HERE / 'neko_common.py').read_text()
    return re.search(r"^VERSION = '([0-9a-z.-]+)'$", text, re.MULTILINE)[1]


def rank(name):
    """A release folder's place in order (neko_common.release_rank's rule: a beta, then a
    release candidate, then the release). Not imported from neko_common: this tool then
    runs the OLD release's upgrade.py in this same Python, and an earlier import of the new
    neko_common would make the old upgrade read the new VERSION (and refuse the new
    release as "not newer than this release")."""
    found = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)(?:-(beta|rc)\.(\d+))?', name)
    if not found:
        return (0,)
    major, minor, patch, stage, number = found.groups()
    return (int(major), int(minor), int(patch), {'beta': 0, 'rc': 1}.get(stage, 2), int(number or 0))


def installed_release(data):
    """The release the server runs now: the newest one kept on the SSD."""
    kept = sorted(
        (p for p in (data / 'installer' / 'releases').glob('v*') if (p / 'upgrade.py').is_file()),
        # By release rank: all the digits in a row put v2.0.0-beta.2 after v2.0.0.
        key=lambda p: rank(p.name),
    )
    if not kept:
        sys.exit(f'No release is kept in {data}/installer/releases: install one first')
    return kept[-1]


def data_folder():
    """The apps drive that keeps the releases: my-config.json's here, else the default
    in config.json (a fresh checkout has no my-config.json)."""
    settings = HERE / 'my-config.json'
    if not settings.is_file():
        settings = HERE / 'config.json'
    return Path(json.loads(settings.read_text())['data_mount'])


def packed(version):
    """The checked-out commit as GitHub's tag download is: a .tar.gz with one top folder."""
    return subprocess.run(
        ['git', 'archive', '--format=tar.gz', f'--prefix=NekoServer-All-{version}/', 'HEAD'],
        cwd=HERE.parent,
        capture_output=True,
        check=True,
    ).stdout


# --fail-late: setup's last step in the offered release does its whole work, then fails, so
# the release before is put back over everything the new one writes.
LAST_STEP = 'nekoserver/modules/maintenance.py'
FAILS_LATE = b"""

whole_step = run


def run(context):
    whole_step(context)
    raise RuntimeError('This step is made to fail (lab/dashboard_upgrade.py --fail-late).')
"""


def failing_late(package):
    """The packed release with FAILS_LATE added to its last step; nothing else differs."""
    changed = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(package)) as old,
        tarfile.open(fileobj=changed, mode='w:gz', format=tarfile.PAX_FORMAT) as new,
    ):
        for member in old:
            content = old.extractfile(member).read() if member.isfile() else b''
            if member.name.endswith('/' + LAST_STEP):
                content += FAILS_LATE
                member.size = len(content)
            new.addfile(member, io.BytesIO(content))
    return changed.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fail-late', action='store_true', help="the offered release's last step fails")
    asked = parser.parse_args()
    old = installed_release(data_folder())
    version = new_version()
    tag = 'v' + version
    payload = failing_late(packed(version)) if asked.fail_late else packed(version)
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
