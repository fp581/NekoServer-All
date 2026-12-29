"""How well this Linux is supported, said in one line at the start of setup (the terminal's
welcome and the setup window's first page).

The levels come from linux-support.json, the same table as SUPPORT.md's Linux table
(tests/test_linux_support.py checks them row for row), so what setup says and what the
document says cannot drift apart."""

import json
from pathlib import Path

import host

TABLE = Path(__file__).resolve().parent / 'linux-support.json'


def _row(release, rows):
    """The first row naming this system (by ID or ID_LIKE, and VERSION_ID when the row
    has one), or None."""
    system = release.get('ID', '').lower()
    like = set(release.get('ID_LIKE', '').lower().split())
    for row in rows:
        named = system in row.get('ids', ()) or bool(like & set(row.get('like', ())))
        version = row.get('version')
        if named and (version is None or version == release.get('VERSION_ID')):
            return row
    return None


def level(release):
    """How well this system is supported, as linux-support.json says ("Tested",
    "Experimental"); None for one the table does not name."""
    row = _row(release, json.loads(TABLE.read_text(encoding='utf-8'))['linux'])
    return row['level'] if row else None


def said(release=None):
    """The line for this system (`release`: its /etc/os-release values)."""
    release = host.os_release() if release is None else release
    table = json.loads(TABLE.read_text(encoding='utf-8'))
    name = release.get('PRETTY_NAME') or release.get('ID') or 'a Linux that does not say its name'
    known = level(release)
    if known is None:
        # Setup only gets here on a Linux it can install on (install.sh refuses the
        # others), but one the table does not name was never tried: never called tested.
        return (
            f'This server runs {name}, which is not in the list of systems NekoServer is tested on (SUPPORT.md), so '
            'treat it as experimental. Before it holds the only copy of anything, keep a backup elsewhere and test '
            'restoring from it.'
        )
    return f'This server runs {name}. How well NekoServer supports it: {known}, which means {table["meaning"][known]}.'
