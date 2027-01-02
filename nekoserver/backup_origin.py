"""Which apps drive, or which Linux install, a backup was made from (the runtime's
origin.rs says how it is recorded and why). The recovery menu uses it to mark the backups
from before a drive was replaced (or Linux installed again), so a person in a disaster
picks the right one and not a copy of the new, empty apps; and a restore from such a
backup lets that kind's old backups go (the backups keep them until then)."""

import hashlib
import json
import os
from pathlib import Path
import subprocess

from neko_common import SHARED, atomic_json, mount_path
from translatable import counted
import setup_progress

APPS_RECORD = 'installer/origin.json'  # the apps drive's own id (origin.rs APPS_RECORD)
EARLIER = 'earlier'  # a backup that records no origin, made before the drive came into being
MACHINE_ID = '/etc/machine-id'
BEFORE = {
    'host': ' - from before Linux was installed again',
}
BEFORE_DRIVE = ' - from before the apps drive was replaced'
SINCE = ' - made since the drive change'
BORN_SECONDS = 30
MANIFEST = 'manifest.json'  # a backup's own record, in its folder


def own_path(path):
    """`path` by its real path when that is the path itself; None when a link leads elsewhere: only
    NekoServer's own records are read, never what a link makes of one."""
    real = os.path.realpath(path)
    if not real.startswith(os.sep) or real != os.path.abspath(path):
        return None
    return Path(real)


def read(path, limit=2_000_000):
    try:
        path = own_path(path)
        if path is None or path.stat().st_size > limit:
            return {}
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def apps_now(config):
    """(id, since) of the apps drive, or None when no backup job has written it yet (or the
    settings name no apps drive)."""
    if not config.get('data_mount'):
        return None
    saved = read(Path(config['data_mount']) / APPS_RECORD, 4096)
    found = saved.get('id')
    if saved.get('format') != 'neko-origin-v1' or not isinstance(found, str) or len(found) != 32:
        return None
    since = saved.get('since')
    return found, since if isinstance(since, (int, float)) else 0.0


def born(path):
    """When the folder came into being (seconds), for a mounted drive when its filesystem was
    made; 0.0 when that can't be told, as the runtime has it (origin.rs UNKNOWN). Only a folder
    where a drive may open is looked at, and never through a link."""
    try:
        checked = own_path(mount_path(path))
        if checked is None:
            return 0.0
        folder = os.open(checked, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except (OSError, RuntimeError):
        return 0.0
    try:
        # Not every Python that setup runs on can ask itself. The folder is given open ("-": the standard
        # input), so that no path is on the command line.
        done = subprocess.run(
            ['stat', '--format=%W', '-'], stdin=folder, capture_output=True, text=True, timeout=BORN_SECONDS, check=True
        )
        return max(0.0, float(done.stdout))
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0
    finally:
        os.close(folder)


def drive_now(config):
    """apps_now, also before a backup job has written the drive's id: then (None, when its
    filesystem was made). A backup that names a drive is of another one then, and one that names
    none is of an earlier one only when it is older than this drive's filesystem."""
    return apps_now(config) or (None, born(config['data_mount']))


# In place of drive_now, where a backup that names no drive may be of an earlier one whenever it was
# made: the filesystem can be older than the last backup, or not say when it was made.
ANY_TIME = (None, float('inf'))


def system_now(machine_id=MACHINE_ID):
    """(id, None) of this Linux install: its machine id scrambled as the runtime does. When
    the install came into being is not known here, so a host backup that records no origin
    is never marked."""
    try:
        found = Path(machine_id).read_text().strip()
    except OSError:
        return None
    if len(found) < 16:
        return None
    return hashlib.sha256(f'nekoserver backup origin\n{found}'.encode()).hexdigest()[:32], None


def now_for(config, kind):
    return system_now() if kind == 'host' else apps_now(config)


def origin_of(recorded, made, now):
    """A backup's origin: the one it recorded, else by when it was made (seconds); None
    when that cannot be told."""
    if isinstance(recorded, str):
        return recorded
    current, since = now
    if since is None:
        return None
    return current if made >= since else EARLIER


def released(config, kind):
    path = Path(config['data_mount']) / SHARED['old_backups']['folder'] / f'{kind}.json'
    return path, {o for o in read(path).get('released') or () if isinstance(o, str)}


def from_before(config, kind, runs, made, now=None):
    """The folders of `runs` ((folder, label) pairs, each with its manifest.json) made
    before the drive change. `made(folder)` says when one was made (seconds). `now`: the drive
    the apps are on, when not as now_for has it."""
    now = now or now_for(config, kind)
    if not now:
        return set()
    _, let_go = released(config, kind)
    before = set()
    for folder, _ in runs:
        origin = origin_of(read(Path(folder) / MANIFEST, 128_000_000).get('origin'), made(folder), now)
        if origin is not None and origin != now[0] and origin not in let_go:
            before.add(folder)
    return before


def marked(config, kind, runs, made):
    """`runs` ((folder, label) pairs, each with its manifest.json) with the ones from before
    the drive change marked, and, when there are such, the others marked as made since.
    `made(folder)` says when one was made (seconds)."""
    before = from_before(config, kind, runs, made)
    if not before:
        return runs
    old = BEFORE.get(kind, BEFORE_DRIVE)
    return [(folder, label + (old if folder in before else SINCE)) for folder, label in runs]


def nights_from_before(config, folder):
    """How many nightly app backups in `folder` (on the backup drive) are from before the
    apps drive was replaced: for setup to say they are kept and how to restore them. None
    are known before the first backup on this drive wrote its id."""
    root = Path(folder)
    runs = [(path, '') for path in root.glob('snapshot-*-*') if (path / MANIFEST).is_file()]
    return len(from_before(config, 'apps', runs, lambda path: int(path.name.split('-')[1]) / 1e6))


def restored_from(config, kind, folder, made):
    """After a restore of `kind` from the backup in `folder` worked: the backups of its
    origin may go from now on (release_origin)."""
    release_origin(config, kind, recorded_origin(folder), made)


def recorded_origin(folder):
    """The apps drive (or Linux install) a backup says it was made from; None when it says none."""
    return read(Path(folder) / MANIFEST, 128_000_000).get('origin')


def release_origin(config, kind, recorded, made):
    """The backups of `kind` with this origin (`recorded`, or by when it was `made`) may go, the
    way any old backup goes. Nothing when it is this drive's own origin, or can't be told."""
    now = now_for(config, kind)
    if not now:
        return
    origin = origin_of(recorded, made, now)
    if origin is None or origin == now[0]:
        return
    path, let_go = released(config, kind)
    if origin in let_go:
        return
    atomic_json(path, {'format': 'neko-old-backups-v1', 'released': sorted(let_go | {origin})})


def kept(config):
    """{kind: {origin, ...}} of the backups kept from before a drive change, as the backup
    jobs last found them (their reports' "old_backups"), but those already let go; with
    their count and size."""
    found, count, size = {}, 0, 0
    for kind, folders in old_backups(config):
        _, let_go = released(config, kind)
        for row in folders.values():
            held = {o for o in (row.get('origins') or ()) if isinstance(o, str)} - let_go
            if held and isinstance(row.get('count'), int) and row['count'] > 0:
                found.setdefault(kind, set()).update(held)
                count += row['count']
                size += row.get('bytes') if isinstance(row.get('bytes'), int) else 0
    return found, count, size


def old_backups(config):
    """(kind, its folders) of each backup job's report's "old_backups", of the kinds that have them."""
    reports = own_path(Path(config['data_mount']) / 'reports/jobs')
    for report in sorted(reports.glob('*.json')) if reports and reports.is_dir() else ():
        for kind, folders in (read(report, 64_000_000).get('old_backups') or {}).items():
            if kind in SHARED['old_backups']['kinds'] and isinstance(folders, dict):
                yield kind, folders


def let_go(config, found):
    """The owner said the old backups shown may go: exactly those origins, per kind."""
    for kind, origins in found.items():
        path, before = released(config, kind)
        atomic_json(path, {'format': 'neko-old-backups-v1', 'released': sorted(before | origins)})


RELEASE_ASKED = 'Type yes to allow deleting them'  # the question of --release, as the window says it


# How many backups from before a drive change are kept, and why.
KEPT_SAID = {
    'one': (
        '{count} backup from before the drive change ({size} GB) is kept until you restore from it or allow '
        'deleting it.'
    ),
    'other': (
        '{count} backups from before the drive change ({size} GB) are kept until you restore from them or allow '
        'deleting them.'
    ),
}

# The kind only a person restores, by hand (origin.rs RESTORED_BY_HAND): no restore ends its stay.
RESTORED_BY_HAND = 'immich'
IMMICH_STAYS = (
    "Immich's database copies stay until you allow deleting them, also after you restore one, because NekoServer "
    "can't tell that you did."
)


def main(argv=None, ask=input, out=print):
    import argparse

    from neko_common import read_settings

    parser = argparse.ArgumentParser(
        description='Show the backups saved from before the apps drive was replaced (or Linux was installed again). '
        'With --release, allow deleting them: the usual clean-up of old backups then deletes them, oldest first.'
    )
    parser.add_argument('--config', default='my-config.json', help='the settings setup was run with')
    parser.add_argument('--release', action='store_true', help='allow deleting them (asks first)')
    args = parser.parse_args(argv)
    config = read_settings(args.config)
    found, count, size = kept(config)
    if not count:
        out('No backups from before a drive change are saved, so there is nothing to delete.')
        return 0
    out(counted(count, KEPT_SAID, size=f'{size / 1e9:.1f}'))
    if RESTORED_BY_HAND in found:
        out(IMMICH_STAYS)
    if not args.release:
        out('To allow deleting them: sudo python3 backup_origin.py --config my-config.json --release')
        return 0
    out('Once you allow it, each new backup deletes the oldest of them. Restore what you need first.')
    with setup_progress.asked_as('text', RELEASE_ASKED):
        allowed = ask('Type yes to allow deleting them: ').strip().lower() == 'yes'
    if not allowed:
        out('Nothing was changed.')
        return 1
    let_go(config, found)
    out('Done. From now on, each backup keeps only as many backups as your settings ask for.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
