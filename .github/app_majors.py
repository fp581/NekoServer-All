#!/usr/bin/env python3
"""The weekly look for new major versions of everything NekoServer installs
(workflows/app-majors.yml). For each part in app-majors.json it asks GitHub for the newest
stable release. When its major is newer than the one NekoServer supports, it opens one issue
with what to check, unless that issue is open already. It changes no code.

  python3 .github/app_majors.py    in the repository, with GH_TOKEN and GH_REPO set

Exits 1 when a part could not be looked up, after looking at all the others."""

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARTS = HERE / 'app-majors.json'
SHARED = HERE.parent / 'nekoserver/runtime/src/shared.json'
LABEL = 'app-major'
OPEN_ISSUES = 500  # more than there will ever be; gh lists 30 when not told
# A stable version tag: v4.0.1, 4.0.20.3014, release-5.3.2. Its first number is the major.
STABLE = re.compile(r'(?:v|release-)?(\d+)(?:\.\d+)+')
CHECKLIST = (
    'Release notes read',
    'Compose file or settings compared (services, folders, settings names)',
    'Database migration understood, and whether there is a way back',
    'Every call NekoServer makes to it checked',
    'Room and downtime measured',
    'Real-apps tests added',
    'Guides updated',
    'Its major raised in .github/app-majors.json (Immich: runtime/src/shared.json)',
    'Target release named here',
)


def gh(*args):
    """GitHub's own command line, signed in with the job's token."""
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True, timeout=120).stdout


def parts():
    """Every part, each with the major NekoServer supports."""
    shared = json.loads(SHARED.read_text())
    listed = json.loads(PARTS.read_text())['parts']
    return [{**part, 'major': shared[part['shared']]['supported']} if 'shared' in part else part for part in listed]


def newest_major(part, ask=gh):
    """The major of the part's newest stable release."""
    if 'tags' in part:
        refs = json.loads(ask('api', f"repos/{part['repo']}/git/matching-refs/tags/{part['tags']}"))
        stable = re.compile('refs/tags/' + re.escape(part['tags']) + r'(\d+)_\d+')
        majors = [int(found[1]) for ref in refs if (found := stable.fullmatch(ref['ref']))]
        return max(majors)
    # GitHub's latest release is never a draft or marked as a test version.
    tag = json.loads(ask('api', f"repos/{part['repo']}/releases/latest"))['tag_name']
    found = STABLE.fullmatch(tag)
    if not found:
        raise ValueError(f'the tag {tag} is no version')
    return int(found[1])


def title(part, major):
    return f"New major version: {part['name']} {major} (NekoServer supports {part['major']})"


def body(part):
    page = 'tags' if 'tags' in part else 'releases'
    lines = [f"What changed: https://github.com/{part['repo']}/{page}", '']
    return '\n'.join(lines + [f'- [ ] {step}' for step in CHECKLIST])


def open_titles(ask=gh):
    limit = str(OPEN_ISSUES)
    found = ask('issue', 'list', '--state', 'open', '--label', LABEL, '--limit', limit, '--json', 'title')
    return {issue['title'] for issue in json.loads(found)}


def look(listed, ask=gh, log=print):
    """Issues opened for the new majors among `listed`; the names that could not be looked up."""
    ask('label', 'create', LABEL, '--force', '--description', 'A new major version NekoServer does not support yet')
    already, failed = open_titles(ask), []
    for part in listed:
        try:
            major = newest_major(part, ask)
        except (subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
            log(f"{part['name']}: could not be looked up ({type(exc).__name__}: {exc})")
            failed.append(part['name'])
            continue
        log(f"{part['name']}: newest {major}, supported {part['major']}")
        wanted = title(part, major)
        if major > part['major'] and wanted not in already:
            ask('issue', 'create', '--title', wanted, '--label', LABEL, '--body', body(part))
            log(f'  opened: {wanted}')
    return failed


if __name__ == '__main__':
    sys.exit(1 if look(parts()) else 0)
