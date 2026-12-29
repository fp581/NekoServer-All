#!/usr/bin/env python3
"""The files a person installs a release with, made from the commit checked out here:

  nekoserver-<release>.tar.gz       the release's files (git archive, as .gitattributes says)
  nekoserver-install.sh             the file a person downloads and runs, with the release's
                                    number and the archive's checksum written into it
  nekoserver-install.sh.sha256      that file's own checksum, for `sha256sum --check`

  python3 build_installer.py --tag v2.1.0 --out FOLDER

The same commit gives the same bytes each time: the archive's dates are the commit's, and
gzip writes no date or name. .github/workflows/release-installer.yml attaches the three
files to the release. Uncommitted changes are never in them."""

import argparse
import gzip
import hashlib
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSTALL_FILE = 'nekoserver-install.sh'  # the template here, and the file made from it
# What stands in the template for the release's number and the archive's checksum.
RELEASE_MARK = '@RELEASE@'
CHECKSUM_MARK = '@ARCHIVE_SHA256@'
VERSION_LINE = re.compile(r"^VERSION = '([0-9A-Za-z.-]+)'$", re.MULTILINE)


def committed(name, repository):
    """A file of the repository as the commit has it."""
    shown = subprocess.run(['git', '-C', str(repository), 'show', f'HEAD:{name}'], capture_output=True, check=True)
    return shown.stdout.decode()


def release_number(repository):
    found = VERSION_LINE.search(committed('nekoserver/neko_common.py', repository))
    if not found:
        sys.exit('nekoserver/neko_common.py does not say which release this is')
    return found[1]


def archive(repository, release):
    """The release's files under one top folder, compressed. (tar.umask: no write rights for
    a group, whatever the git settings of the computer that makes it say.)"""
    top = f'--prefix=NekoServer-{release}/'
    packed = subprocess.run(
        ['git', '-C', str(repository), '-c', 'tar.umask=0022', 'archive', '--format=tar', top, 'HEAD'],
        capture_output=True,
        check=True,
    )
    return gzip.compress(packed.stdout, mtime=0)


def filled_in(template, release, checksum):
    """The template with the release's number and the archive's checksum in it."""
    for mark in (RELEASE_MARK, CHECKSUM_MARK):
        if mark not in template:
            sys.exit(f'{INSTALL_FILE} has no {mark} to fill in')
    return template.replace(RELEASE_MARK, release).replace(CHECKSUM_MARK, checksum)


def build(tag, out, repository=HERE.parents[1]):
    release = release_number(repository)
    if tag != 'v' + release:
        sys.exit(f'the tag is {tag}, but the files say they are {release}')
    payload = archive(repository, release)
    template = committed(f'nekoserver/release/{INSTALL_FILE}', repository)
    install_file = filled_in(template, release, hashlib.sha256(payload).hexdigest()).encode()
    out.mkdir(parents=True, exist_ok=True)
    (out / f'nekoserver-{release}.tar.gz').write_bytes(payload)
    (out / INSTALL_FILE).write_bytes(install_file)
    own = hashlib.sha256(install_file).hexdigest()
    (out / f'{INSTALL_FILE}.sha256').write_text(f'{own}  {INSTALL_FILE}\n')


def main():
    parser = argparse.ArgumentParser(description='Make the install file of a release, and the archive it downloads.')
    parser.add_argument('--tag', required=True, help="the release's tag; the files must be of that release")
    parser.add_argument('--out', required=True, type=Path, help='the folder to write the three files in')
    options = parser.parse_args()
    build(options.tag, options.out)


if __name__ == '__main__':
    main()
