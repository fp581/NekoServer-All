#!/usr/bin/env python3
"""Setup itself, run for real on a PC (a GitHub runner): a fresh install, and upgrades from
earlier releases, each ending with the apps connected, Byparr running, the download
sites Cloudflare guards in Prowlarr, streaming in Jellyfin set up, Jellyfin able to
delete films and shows, and Bazarr set up and linked to Sonarr and Radarr, with its login
and its guard, whether the server had it before or not (.github/workflows/real-apps.yml,
job real-setup).

Run in a NekoServer folder (the release being installed); my-config.json is the one there:

  python3 lab/real_setup.py config     the settings a person with one disk answers: the
                                       media apps, both parts on the system disk, and
                                       the monthly check set up
  python3 lab/real_setup.py check      what must be true afterwards
  sudo python3 lab/real_setup.py monthly
                                       the monthly check, started as its timer starts it
                                       (real_home.py's server too): it must pass, with
                                       every app set up in its snapshot and restored
  sudo python3 lab/real_setup.py cut_off
                                       a server settings backup cut off by a power cut
  sudo python3 lab/real_setup.py way_back
                                       what must be true after a failed upgrade, in the
                                       older release's own folder on the apps drive
  sudo python3 lab/real_setup.py healed
                                       the same after a first way back that failed and a
                                       second that worked (dashboard_upgrade.py
                                       --blocks-port nekoservers)
  sudo python3 lab/real_setup.py stopped
                                       after two that failed (--blocks-port someones): the
                                       record, the report and the dashboard say it, and
                                       someone else's container is left alone
  sudo python3 lab/real_setup.py finished_by_hand
                                       after the command it gave was run: nothing is left

The unit tests and lab/real_sources.py run setup's steps one by one against the apps; this
runs install.sh as a person does, so what happens between the steps (the Compose files
written on an upgrade, Byparr started beside Prowlarr, the step that connects the apps)
is tried too. Each check prints PASS or FAIL with what it saw; exit 1 when one failed."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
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
    # The apps chosen on setup's first page (setup asks at a terminal for a group with no
    # answer): films and shows, and music (Lidarr is linked to Prowlarr too); no photos.
    config['media_apps'] = {'movies': True, 'music': True, 'photos': False}
    # With the dashboard, as on every server set up with the guided setup: an upgrade
    # (the dashboard's own button) is checked by the dashboard answering with the new
    # release, so a server without it could never pass one.
    # The settings backup too, whose cut-off run an upgrade must finish (cut_off below).
    # The monthly check too (lab/real_setup.py monthly), without Nextcloud, which it would
    # set up with it, and without the system updates it starts after a pass. The reserve of
    # free space is the smallest allowed: the runner's disk is small.
    config['profiles']['media'] = [*config['profiles']['media'], 'dashboard', 'host_backup', 'maintenance']
    config['nextcloud']['enabled'] = False
    config['maintenance'].update(minimum_free_gb=2, system_updates_monthly=False)
    SETTINGS.write_text(json.dumps(config, indent=2) + '\n')
    print(f'Settings for one disk ({fstype} {uuid[:8]}...) written to {SETTINGS}')


FAILED = []


def check(condition, text, saw=None):
    if condition:
        print(f'PASS: {text}', flush=True)
    else:
        FAILED.append(text)
        print(f'FAIL: {text}' + (f'\n   saw: {saw}' if saw is not None else ''), flush=True)


def wait_until(look, seconds, pause=2):
    """Whether `look()` came true within `seconds`, asked again after each `pause`."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if look():
            return True
        time.sleep(pause)
    return False


def finished():
    """The last line of a run, and its exit code: 1 when a check failed."""
    print('\nAll passed.' if not FAILED else '\nFailed: ' + '; '.join(FAILED))
    return 1 if FAILED else 0


def prowlarr(key, path):
    request = urllib.request.Request(PROWLARR + '/api/v1' + path, headers={'X-Api-Key': key})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def running_containers():
    names = subprocess.run(
        ['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, check=False
    ).stdout
    return set(names.split())


# The step a 1.2 release leaves for later on this server: it cannot add the sites Cloudflare
# guards (it has no Byparr).
LEFT_BY_OLDER = {'onboarding': 'needs_setup'}


def steps_finished(data, allowed=None):
    """Setup's own record of its steps: each done (one that waits for the person, such as
    Tailscale's sign-in, is not in the media profile), but for those `allowed` to wait."""
    try:
        saved = json.loads((data / 'installer' / 'state' / 'state.json').read_text())
    except (OSError, ValueError):
        saved = {}
    states = {name: row.get('status') for name, row in saved.items() if isinstance(row, dict)}
    fine = {'success', 'skipped'}
    failed = {s: status for s, status in states.items() if status not in fine and (allowed or {}).get(s) != status}
    check(states and not failed, 'every step of setup finished', failed or states)


def setup_finished(data):
    """Every step done, Byparr beside Prowlarr, and streaming's search folders made."""
    steps_finished(data)
    containers = running_containers()
    print('   running:', ', '.join(sorted(containers)))
    check('neko-prowlarr-byparr-1' in containers, 'Byparr runs beside Prowlarr')
    # Made with the two libraries Jellyfin's search puts what it finds in (p2p_stream.py),
    # by an upgrade without a terminal too.
    catalog = data / 'appdata' / 'jellyfin' / 'p2pstream'
    made = sorted(p.name for p in catalog.iterdir()) if catalog.is_dir() else []
    check({'P2P Movies', 'P2P Shows'} <= set(made), "streaming's search folders are made", made)


def jellyfin_can_delete():
    """Films and shows can be deleted from Jellyfin's apps: its account (abc, the
    PUID setup gives it) writes and removes a file in both library folders."""
    for folder in ('/data/movies', '/data/tv'):
        probe = f'{folder}/.nekoserver-delete-check'
        done = subprocess.run(
            ['docker', 'exec', '-u', 'abc', 'neko-jellyfin-jellyfin-1', 'sh', '-c', f'touch {probe} && rm {probe}'],
            capture_output=True,
            text=True,
            check=False,
        )
        check(done.returncode == 0, f'Jellyfin can delete in {folder}', done.stderr.strip())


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
    # By kind (setup names them neko-sonarr and so on).
    linked = {row.get('implementation') for row in prowlarr(key, '/applications')}
    missing_links = [app for app in LINKED if app not in linked]
    check(not missing_links, 'Prowlarr hands its sources to Sonarr, Radarr and Lidarr', sorted(linked))
    return indexers


# Torrentio itself, asked for the film the checks search for.
TORRENTIO = 'https://torrentio.strem.fun/stream/movie/tt0063350.json'


def silent(name, address):
    """Why an outside service (`name`) does not answer from this machine at all (down, or
    limiting the address GitHub's machines share), asked directly and again after a wait;
    None when it answers. A check that needs the service itself is then not judged: it says
    nothing about NekoServer. Every other check still counts."""
    for wait in (60, 120, 0):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(address, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60
            ):
                return None
        except OSError as exc:  # HTTPError included
            why = str(exc)
        if wait:
            print(f'   {name} does not answer from here ({why}); asking again in {wait} seconds')
            time.sleep(wait)
    print(f'NOT JUDGED: {name} does not answer from this machine ({why})', flush=True)
    return why


def torrentio_silent():
    return silent('Torrentio', TORRENTIO)


def torrentio_finds(key, torrentio):
    """A search through Prowlarr's Torznab answer, as Sonarr and Radarr make it.

    Torrentio limits how often one address may ask, and GitHub's machines share theirs:
    "429 Too Many Requests" is asked again after a wait, a few times, before it counts.
    """
    query = urllib.parse.urlencode({'apikey': key, 't': 'movie', 'imdbid': '0063350'})
    for wait in (60, 120, 240, 0):
        try:
            with urllib.request.urlopen(f'{PROWLARR}/{torrentio["id"]}/api?{query}', timeout=180) as answer:
                found = answer.read().count(b'<item>')
        except OSError as exc:  # HTTPError included
            found = f'no answer ({exc})'
        if not (wait and isinstance(found, str) and '429' in found):
            break
        print(f'   Torrentio said too many requests; asking again in {wait} seconds')
        time.sleep(wait)
    check(isinstance(found, int) and found > 0, 'Torrentio finds a film through Prowlarr', found)


def bazarr_set_up(config, data):
    """Bazarr, which comes with Sonarr and Radarr whatever the saved list of apps says
    (an upgrade from a release without it too): running, its guard started, linked to
    both, its login asked for, and NekoServer's profile in the server's languages."""
    import bazarr_setup
    import subtitles

    check('neko-bazarr-bazarr-1' in running_containers(), 'Bazarr runs, set up by the upgrade or the install')
    guard = subprocess.run(['systemctl', 'is-active', bazarr_setup.GUARD], capture_output=True, text=True, check=False)
    check(guard.stdout.strip() == 'active', 'its guard for a way back is started', guard.stdout.strip())
    bazarr = bazarr_setup.client_for(bazarr_setup.bazarr_key(data))
    settings = bazarr.call(bazarr_setup.SETTINGS_API)
    linked = {app: settings['general'].get(f'use_{app}') for app in ('sonarr', 'radarr')}
    check(linked == {'sonarr': True, 'radarr': True}, 'Bazarr is linked to Sonarr and Radarr', linked)
    check(
        settings['auth'].get('type') == 'form',
        "Bazarr asks for setup's login on its sign-in page",
        settings['auth'].get('type'),
    )
    profiles = bazarr.call(bazarr_setup.PROFILES_API)
    record = bazarr_setup.read_record(data) or {}
    ours = next((p for p in profiles if p.get('profileId') == record.get('profile')), {})
    wanted = subtitles.subtitle_languages(config)
    found = [item.get('language') for item in ours.get('items', [])]
    check(found == wanted, f"NekoServer's subtitle profile holds {', '.join(wanted)}", profiles)


def check_server():
    sys.path.insert(0, str(HERE))
    import neko_common

    config = json.loads(SETTINGS.read_text())
    data = Path(config['data_mount'])
    print(f'This folder holds NekoServer {neko_common.VERSION}')
    setup_finished(data)
    jellyfin_can_delete()
    bazarr_set_up(config, data)
    text = (data / 'appdata' / 'prowlarr' / 'config.xml').read_text()
    key = re.search(r'<ApiKey>([^<]+)</ApiKey>', text).group(1)
    indexers = sources_added(key)
    if 'Torrentio' in indexers and not torrentio_silent():
        torrentio_finds(key, indexers['Torrentio'])
    return finished()


# The monthly check's unit, and a drop-in that sets its clock to the night for this run:
# it stops at once in the daytime (maintenance.night_end_hour), and the runner's clock is
# UTC whatever the hour.
MONTHLY = 'nekoserver-maintenance.service'
AT_NIGHT = Path('/run/systemd/system') / (MONTHLY + '.d') / 'lab-night.conf'


def night_zone():
    """A POSIX time zone in which it is now one o'clock at night (the unit reads TZ)."""
    behind = (time.gmtime().tm_hour - 1) % 24
    return f'LAB{behind - 24 if behind > 12 else behind:+d}'


def set_up_apps(config):
    """The apps the monthly check must snapshot: those setup set up (maintenance.rs names)."""
    import neko_common

    apps = neko_common.media_services(config)
    if neko_common.immich_wanted(config):
        apps.append('immich')
    if config.get('nextcloud', {}).get('enabled') is True:
        apps.append('nextcloud')
    return apps


def json_under(root, name):
    """The JSON file `name` inside the folder `root`, read only once it is proved to lie
    there with every link followed: the folder comes from the settings file."""
    base = os.path.realpath(root)
    path = os.path.realpath(os.path.join(base, name))
    if not path.startswith(base + os.sep):
        raise ValueError(f'{name} is not inside {root}')
    return json.loads(Path(path).read_text())


def monthly_check():
    """The monthly check started by its own unit, at night by its clock: it must pass, with
    every app set up in the snapshot, each one's restore test passed, and the apps back."""
    sys.path.insert(0, str(HERE))
    config = json.loads(SETTINGS.read_text())
    data, media = Path(config['data_mount']), Path(config['media_mount'])
    apps = set_up_apps(config)
    AT_NIGHT.parent.mkdir(parents=True, exist_ok=True)
    AT_NIGHT.write_text(f'[Service]\nEnvironment=TZ={night_zone()}\n')
    started = time.monotonic()
    try:
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        ran = subprocess.run(['systemctl', 'start', MONTHLY], capture_output=True, text=True, check=False)
    finally:
        AT_NIGHT.unlink()
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
    took = time.monotonic() - started
    log = subprocess.run(
        ['journalctl', '-u', MONTHLY, '-n', '40', '--no-pager', '-o', 'cat'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    print('   the monthly check said:\n     ' + '\n     '.join(log.strip().splitlines()))
    check(ran.returncode == 0, f'the monthly check ran by its own unit ({took:.0f} s)', ran.stderr.strip())
    try:
        report = json_under(data, 'reports/jobs/maintenance.json')
    except (OSError, ValueError) as exc:
        report = {'error': str(exc)}
    shown = {k: report.get(k) for k in ('status', 'reason', 'stage', 'missing', 'error') if report.get(k)}
    check(report.get('status') == 'pass', 'the monthly check passed', shown)
    runs = sorted((media / 'backups/monthly').glob('*/manifest.json'))
    snapshot = runs[-1].parent.relative_to(media) if runs else None
    manifest = json_under(media, snapshot / 'manifest.json') if runs else {}
    missing = sorted(set(apps) - set(manifest.get('apps', [])))
    check(not missing, f'its snapshot holds every app set up ({", ".join(apps)})', missing or manifest.get('apps'))
    for app in apps:
        try:
            said = json_under(media, snapshot / f'{app}-restore-test.json').get('status')
        except (OSError, TypeError, ValueError) as exc:
            said = exc
        check(said == 'pass', f"{app}'s restore test passed", said)
    # By Compose project: Immich's containers have names of their own (immich_server).
    projects = subprocess.run(
        ['docker', 'ps', '--format', '{{.Label "com.docker.compose.project"}}'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    down = [app for app in apps if f'neko-{app}' not in projects]
    check(not down, 'every app runs again afterwards', down)
    if 'bazarr' in apps:
        # The media check the monthly check ran (media-health --checking) wrote its report:
        # Bazarr's row is its link to Sonarr and Radarr, read from its status.
        try:
            row = json_under(data, 'reports/media/latest.json')['integrations']['bazarr']
        except (OSError, ValueError, KeyError, TypeError) as exc:
            row = {'error': str(exc)}
        check(row.get('result') == 'pass', "the app check finds Bazarr reaching Sonarr and Radarr", row)
    return finished()


# What a settings backup cut off by a power cut leaves (runtime host_snapshot.rs): its record
# of what to start again. Samba is not on this server, so nothing is.
SETTINGS_BACKUP_CUT_OFF = {'format': 'neko-host-resume-v1', 'smb_was_active': False}
RECORDS = Path('/etc/nekoserver-backups')


def cut_off_backup():
    """A settings backup cut off and not finished yet, as an upgrade may find it."""
    record = RECORDS / 'host-resume.json'
    record.write_text(json.dumps(SETTINGS_BACKUP_CUT_OFF))
    record.chmod(0o600)
    return 0


def report_is_true(data, version):
    """The upgrade's report (its message is what the dashboard shows): put back, on the
    release it names, and why."""
    report = json_under(data, 'reports/jobs/upgrade.json')
    said = ' '.join(report.get('missing') or [str(report.get('reason'))])
    print('   the upgrade said:', said)
    check(report.get('status') == 'partial', 'the upgrade is reported as put back', report.get('status'))
    true = all(part in said for part in (f'runs {version} again', 'passed its check', 'FAILED maintenance'))
    check(true, 'its message says which release runs and which step failed', said)
    check(not (RECORDS / 'upgrade.json').exists(), 'no unfinished upgrade is left')


# Navidrome takes 5 sign-ins in 20 seconds from one address, and the older release's code
# does not wait when Navidrome says so. Setup signed in moments ago, so the check lets that
# window pass before it signs in itself.
SIGN_IN_PAUSE = 25


def logins_work(config):
    """Every app answers and takes its saved login, asked by the older release's own code.
    What it says names no password."""
    import account_setup
    import account_store

    time.sleep(SIGN_IN_PAUSE)
    apps = account_store.selected(config, ('media',))
    waiting = account_setup.provision(config, apps, output=lambda line: print('  ', line))
    check(apps and not waiting, f'every app takes its saved login ({", ".join(apps)})', waiting)


def bazarr_gone():
    """Bazarr came with the newer release: stopped, and its guard's unit removed."""
    running = running_containers()
    check('neko-bazarr-bazarr-1' not in running, 'Bazarr is stopped', sorted(running))
    guard = Path('/etc/systemd/system/nekoserver-subtitles-guard.service')
    check(not guard.exists(), "Bazarr's guard is removed")


def way_back():
    sys.path.insert(0, str(HERE))
    import neko_common

    config = json.loads(SETTINGS.read_text())
    data = Path(config['data_mount'])
    print(f'The release put back is NekoServer {neko_common.VERSION}')
    report_is_true(data, neko_common.VERSION)
    steps_finished(data, allowed=LEFT_BY_OLDER)
    logins_work(config)
    bazarr_gone()
    return finished()


# The containers dashboard_upgrade.py's --blocks-port leaves (its BLOCKERS).
NEWER_OWN, SOMEONES = 'neko-lab-newer', 'someones-app'
STATUS = 'http://127.0.0.1:8787/api/status'
ALERT_WAIT = 300  # seconds the dashboard gets to take a reading with the alert in it
READING_PAUSE = 10


def settings_and_data():
    sys.path.insert(0, str(HERE))
    config = json.loads(SETTINGS.read_text())
    return config, Path(config['data_mount'])


def newest_log(data):
    logs = sorted((data / 'installer/upgrades').glob('*.log'), key=lambda p: p.stat().st_mtime)
    return logs[-1].read_text(errors='replace') if logs else ''


def healed():
    """The first way back failed (Sonarr's port was taken), the second one worked."""
    config, data = settings_and_data()
    report = json_under(data, 'reports/jobs/upgrade.json')
    check(report.get('status') == 'partial', 'the upgrade is reported as put back', report)
    check(not (RECORDS / 'upgrade.json').exists(), 'no unfinished upgrade is left')
    failed = newest_log(data).count(' FAILED media')
    check(failed == 1, 'the older setup failed once on the media apps, then worked', failed)
    running = running_containers()
    check(NEWER_OWN not in running, "the newer release's container is stopped", sorted(running))
    check('neko-sonarr-sonarr-1' in running, 'Sonarr has its port back', sorted(running))
    steps_finished(data)
    logins_work(config)
    return finished()


def dashboard_reading():
    """What the dashboard shows now: its last reading; {} when it does not answer."""
    try:
        with urllib.request.urlopen(STATUS, timeout=30) as answer:
            return json.loads(answer.read())
    except (OSError, ValueError):
        return {}


def upgrade_alert(ended):
    """The dashboard's alert about the upgrade in a reading taken after it `ended`, waited
    for; {} when none came. A reading from before shows an upgrade still at work, and the lab
    runs it outside its service, so the dashboard then says it was cut off."""
    found = {}

    def shown():
        reading = dashboard_reading()
        if reading.get('generated_at', 0) > ended:
            found.update(next((a for a in reading.get('alerts', []) if a.get('id') == 'backup:upgrade'), {}))
        return found.get('level') == 'critical'

    wait_until(shown, ALERT_WAIT, READING_PAUSE)
    return found


def stopped():
    """Both ways back failed: it stopped, and says what failed, what runs and what to do."""
    _, data = settings_and_data()
    record = json.loads((RECORDS / 'upgrade.json').read_text())
    tries = record.get('attempts', [])
    check(record.get('phase') == 'back_failed', 'the upgrade stopped', record.get('phase'))
    check(len(tries) == 2, 'it tried twice, and no more', tries)
    check(all(row.get('problem') for row in tries), 'each try has its reason', tries)
    report = json_under(data, 'reports/jobs/upgrade.json')
    command = f'sudo bash {record.get("previous")}/install.sh'
    check(report.get('status') == 'fail' and command in str(report.get('reason')), 'the report has the command', report)
    check(SOMEONES in running_containers(), "someone else's container still runs")
    detail = str(upgrade_alert(report['finished_at']).get('detail'))
    print('   the alert says:', detail)
    check('Running now:' in detail and 'Jellyfin' in detail, 'the alert names the apps that run', detail)
    check(detail.endswith(command), 'the alert ends with the command', detail)
    return finished()


def finished_by_hand():
    """The command run once the port was free: the server is whole, and the record is gone."""
    config, data = settings_and_data()
    check(not (RECORDS / 'upgrade.json').exists(), 'no unfinished upgrade is left')
    steps_finished(data)
    check('neko-sonarr-sonarr-1' in running_containers(), 'Sonarr runs')
    logins_work(config)
    return finished()


if __name__ == '__main__':
    commands = {
        'config': write_config,
        'check': check_server,
        'monthly': monthly_check,
        'cut_off': cut_off_backup,
        'way_back': way_back,
        'healed': healed,
        'stopped': stopped,
        'finished_by_hand': finished_by_hand,
    }
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
