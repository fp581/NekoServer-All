#!/usr/bin/env python3
"""An app removed from the dashboard's Add apps page and added again, for real, on a server
setup has just set up (.github/workflows/real-apps.yml: music on the media apps' server,
photos on the server with Immich and Nextcloud).

  sudo python3 lab/real_remove.py media_music    in the NekoServer folder setup was run from

As the page's Remove and Add do it: the control service's own unit, nekoserver-add@<item>. The
removal is cut off in the middle, as by a power cut, and carried on by the service that does
so at a start (remove_apps.py resume). Then its apps must be gone from Docker, the dashboard's
settings and Prowlarr, every other app must still answer and take its login, the nightly
backup must pass without it, and every file of the app must be as it was. Added again, it must
run with the settings it had. Each check prints PASS or FAIL with what it saw; exit 1 when one
failed."""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path.cwd())]

import add_apps  # noqa: E402
import remove_apps  # noqa: E402
from real_setup import (  # noqa: E402
    SETTINGS,
    SIGN_IN_PAUSE,
    check,
    finished,
    json_under,
    prowlarr,
    set_up_apps,
    wait_until,
)

DASHBOARD_SETTINGS = Path('/etc/nekoserver-dashboard/config.json')
NIGHTLY = 'nekoserver-app-backup.service'
STEP_RECORDS = 'installer/state/state.json'
WAITS_FOR_TAILSCALE = 'gateway_tailnet'
# How long the removal's setup run may take to reach its steps, and to end once carried on.
TO_ITS_STEPS = 10 * 60
TO_ITS_END = 40 * 60
# What an app that stops, or starts, may write of its own: never the person's settings or files.
# (From PostgreSQL 18, Immich 4's, a database is in a folder named after its version.)
OF_ITS_OWN = re.compile(
    r'(-wal|-shm|\.pid|\.lock|\.log|\.txt)$|/(logs?|cache|Sentry|asp)/|/postgres/(\d+/(docker/)?)?(base|global|pg_\w+)/'
)


def systemctl(*arguments):
    return subprocess.run(['systemctl', *arguments], capture_output=True, text=True, check=False)


def containers(app):
    return remove_apps.containers(app)


def report(data):
    return json_under(data, add_apps.FACTS['report'])


def files_of(config, item, apps):
    """The paths of every file of these apps and of the person's own files with them."""
    data = Path(config['data_mount'])
    tops = [data / kind / app for kind in ('appdata', 'compose') for app in apps]
    tops += [folder for _, folder in remove_apps.file_folders(config, item)]
    found = {str(p) for top in tops for p in top.rglob('*') if p.is_file()}
    return {path for path in found if not OF_ITS_OWN.search(path)}


def mark_files(config, item, apps):
    """A file of our own beside each app's settings and in the person's files, to be found
    again word for word."""
    marks = [Path(config['data_mount']) / 'appdata' / app / 'neko-lab-mark' for app in apps]
    marks += [folder / 'neko-lab-mark' for _, folder in remove_apps.file_folders(config, item)]
    for mark in marks:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(str(mark))
    return marks


def refused_alone(item, data):
    """An app that others need does not go by itself, and nothing changes."""
    systemctl('start', f'nekoserver-add@{item}:remove.service')
    row = report(data)
    check(row.get('status') == 'refused' and 'is needed by' in row['said'][0], f'{item} alone is refused', row)


def removed_through_a_power_cut(item, together, data):
    """The removal's service killed while its setup is at work, then carried on as at a start."""
    word = add_apps.FACTS['remove']['together' if together else 'word']
    unit = f'nekoserver-add@{item}:{word}.service'
    log = data / add_apps.FACTS['log']
    began = time.time()
    systemctl('start', '--no-block', unit)

    def at_its_steps():
        return log.is_file() and log.stat().st_mtime > began and ' START ' in log.read_text(errors='replace')

    check(wait_until(at_its_steps, TO_ITS_STEPS), 'the removal reached the steps of setup')
    systemctl('kill', '--signal=KILL', unit)
    check(wait_until(lambda: not running(unit), 60), 'the removal was cut off')
    check((data / add_apps.FACTS['remove']['journal']).is_file(), 'its journal is on the apps drive')
    resumed = systemctl('start', add_apps.FACTS['remove']['resume_unit'])
    check(resumed.returncode == 0, 'the service of the next start runs', resumed.stderr)
    ended = wait_until(lambda: report(data).get('status') not in ('running', None), TO_ITS_END)
    row = report(data)
    check(ended and row.get('status') == 'pass', 'the removal was carried on and passed', row)
    check(not (data / add_apps.FACTS['remove']['journal']).exists(), 'its journal is gone')


def running(unit):
    return systemctl('show', '-p', 'ActiveState', '--value', unit).stdout.strip() in ('active', 'activating')


def linked_in_prowlarr(data):
    """The apps Prowlarr hands its sources to; None without Prowlarr."""
    settings = data / 'appdata/prowlarr/config.xml'
    if not containers('prowlarr'):
        return None
    key = re.search(r'<ApiKey>([^<]+)</ApiKey>', settings.read_text()).group(1)
    return {row.get('implementation') for row in prowlarr(key, '/applications')}


def logins_work():
    """Every app there is now answers and takes its saved login (no password is said)."""
    import account_setup
    import account_store

    config = json.loads(SETTINGS.read_text())
    time.sleep(SIGN_IN_PAUSE)
    apps = account_store.selected(config, ('media', 'photos', 'nextcloud'))
    waiting = account_setup.provision(config, apps, output=lambda line: print('  ', line))
    check(apps and not waiting, f'every app takes its saved login ({", ".join(apps)})', waiting)


def check_removed(gone, stay, data):
    left = [app for app in gone if containers(app)]
    check(not left, f'no container is left of {", ".join(gone)}', left)
    missing = [app for app in stay if not containers(app)]
    check(not missing, f'the other apps still run ({", ".join(stay)})', missing)
    shown = set_up_apps(json.loads(DASHBOARD_SETTINGS.read_text()))
    check(not set(shown) & set(gone), 'the dashboard no longer lists it', shown)
    linked = linked_in_prowlarr(data)
    if linked is not None and 'lidarr' in gone:
        check('Lidarr' not in linked, 'Prowlarr no longer sends to Lidarr', linked)
    if stay:
        logins_work()
    ran = systemctl('start', NIGHTLY)
    check(ran.returncode == 0, 'the nightly app backup passes without it', ran.stderr)


def added_again(row, records):
    """Whether the add of this report did all it can on a runner, which has no Tailscale
    account. An add to a server set up with a smaller profile runs the full one, so its
    Tailscale addresses then wait for the sign-in, and the page says so."""
    left = [step for step in row.get('steps', []) if records.get(step, {}).get('status') != 'success']
    return row.get('status') == ('needs_you' if left else 'pass') and set(left) <= {WAITS_FOR_TAILSCALE}


def check_added_again(item, choice, gone, data):
    systemctl('start', f'nekoserver-add@{add_apps.instance_of(item, choice)}.service')
    row = report(data)
    check(added_again(row, json_under(data, STEP_RECORDS)), f'{item} is added again', row)
    missing = [app for app in gone if not containers(app)]
    check(not missing, 'its apps run again', missing)
    linked = linked_in_prowlarr(data)
    if linked is not None and 'lidarr' in gone:
        check('Lidarr' in linked, 'Prowlarr sends to Lidarr again', linked)
    # The login it had before: its settings and its database were found, not made anew.
    logins_work()


def main(item):
    if item not in remove_apps.ITEMS:
        raise SystemExit('Give one of: ' + ', '.join(remove_apps.ITEMS))
    config = json.loads(SETTINGS.read_text())
    data = Path(config['data_mount'])
    inner = remove_apps.inside(config, item)
    gone = remove_apps.leaving(config, item)
    stay = [app for app in set_up_apps(config) if app not in gone]
    print(f'Removing {item}: {", ".join(gone)} go, {", ".join(stay)} stay')
    marks = mark_files(config, item, gone)
    before = files_of(config, item, gone)
    if inner:
        refused_alone(item, data)
        check(all(containers(app) for app in gone), 'nothing was changed by the refusal')
    removed_through_a_power_cut(item, bool(inner), data)
    check_removed(gone, stay, data)
    lost = sorted(before - files_of(config, item, gone))
    check(not lost, f'every one of its {len(before)} files is still there', lost[:20])
    check_added_again(item, bool(inner), gone, data)
    check(all(mark.is_file() and mark.read_text() == str(mark) for mark in marks), 'its folders are the same ones')
    for mark in marks:
        mark.unlink(missing_ok=True)
    return finished()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ''))
