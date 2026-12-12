#!/usr/bin/env python3
"""Upgrade NekoServer itself to a newer release, as the dashboard's Updates page starts it
(the NekoServer tab, "Upgrade NekoServer"): a background service runs this, so closing
the page stops nothing.

  sudo python3 upgrade.py run --tag v1.0.0         the upgrade (nekoserver-upgrade@<tag>)
  sudo python3 upgrade.py resume                   after a restart: put a cut-off one right

What it does, in order (a record in /etc/nekoserver-backups/upgrade.json says how far
it got, so a power cut at any point is put right at the next start):
1. Checks nothing else is at work: no setup, no other upgrade. App updates and the
   monthly check wait while the record is there. An unfinished app update or monthly
   check is finished first by the newer release (its  install.sh --finish-update ), so a
   fix in that release reaches a server whose own release cannot finish it.
2. Downloads the release from GitHub (over HTTPS, from this project's tag) and checks it
   names the version it should. Releases are not signed yet: whoever can push a tag to
   the project's GitHub can publish a release (as for `git pull`).
3. Runs that release's setup with your saved settings, without questions. It never
   updates the system packages (that is a separate job you start yourself); on Arch a
   release that needs a new package stops and says to run setup in a terminal.
4. Checks the result: every step that was done before is done again, the services run
   the new release, and the dashboard answers with the new version.
5. If setup failed or the check did not pass, runs the previous release's setup again
   (kept on the SSD), so the server is back on the release it had."""

import argparse
import contextlib
import errno
import http.client
import json
import os
import shutil
import re
import subprocess
import sys
import tarfile
import time
import zlib
from pathlib import Path, PurePosixPath

from neko_common import (
    SETTINGS_HELP,
    read_settings,
    ASSISTANT,
    RECOVERY,
    SETUP_LOCK,
    SHARED,
    DASHBOARD_DEFAULT_PORT,
    LOCK_WAIT,
    MAINTENANCE_JOURNAL,
    OPERATION_LOCK,
    RELEASE_IN_PATH,
    RELEASE_NUMBER,
    VERSION,
    atomic_json,
    atomic_write,
    checked_settings,
    dashboard_port,
    default_settings,
    ensure_directory,
    fetch,
    held_lock_reason,
    hold_operation,
    mount_path,
    read_journal,
    release_name,
    safe_path,
    settings_path,
    tag_rank,
)
from neko_common import mounted_here

JOURNAL = RECOVERY['upgrade'][0]
ROOT = Path(__file__).resolve().parent
UPGRADES = 'installer/upgrades'  # on the SSD: each upgrade's download, its unpacked release and logs
ARCHIVE_SUFFIX = '.tar.gz'
MIGRATE_JOURNAL = Path('/etc/nekoserver-backups/migrate.json')  # migrate.py JOURNAL
FORMAT = 'neko-upgrade-v1'
ARCHIVE = 'https://codeload.github.com/fp581/NekoServer-All/tar.gz/refs/tags/{tag}'
# A release's tag, the ways one was really written (v0.46.1-beta, 0.47.4-beta): the runtime's rule too.
TAG = re.compile(SHARED['release_tag'])
# The status the installer records for a step that worked (installer.py
# complete_status), and those of a step waiting for you (Tailscale signed out after its
# 180 days, say, and the steps that wait on it): never the upgrade's doing, also when the
# step worked before.
DONE = 'success'
WAITING_STATES = ('needs_setup', 'blocked')
UNITS = Path('/etc/systemd/system')
# Where each release's files are kept on the SSD (modules/recovery.py).
RELEASES = 'installer/releases'
LIMIT = 200 * 1024 * 1024  # the release archive is a few MB
# Said for a download cut off part-way, or an archive that is not whole.
CUT_OFF = (
    'The download of {tag} was cut off or is damaged (it is not a whole release); nothing was changed. '
    'Check that this PC is connected to the internet, then start the upgrade again'
)


def numbers(text):
    """A release's rank from its tag or number (neko_common.tag_rank)."""
    return tag_rank(text)


def record(phase, journal=JOURNAL, **more):
    saved = read(journal) or {'format': FORMAT, 'from': VERSION, 'started_at': time.time()}
    saved.update(phase=phase, at=time.time(), **more)
    ensure_directory(journal.parent, 0o700)
    atomic_json(journal, saved)
    return saved


def read(journal=JOURNAL):
    return read_journal(journal, FORMAT)


UNFINISHED_MONTHLY = 'An app update or the monthly check is not finished yet; it is finished by itself first'


def nothing_at_work(lock=SETUP_LOCK, journal=JOURNAL, maintenance=None, recovery=None, monthly=True):
    """Why the upgrade cannot start now, or None. Setup holds its lock while it runs;
    an unfinished app update or monthly check is finished first (`monthly`: looked at
    too); an upgrade already recorded is not started twice; a drive move or a Drives page
    change left part-way is finished first, or setup would run over drives half switched.
    The backups' lock is tried too: a backup or an app update at work is waited for by
    setup, but an upgrade would then sit for hours."""
    if Path(journal).exists():
        return 'A NekoServer upgrade is already at work (or one was cut off and is being put right)'
    if monthly and Path(maintenance or MAINTENANCE_JOURNAL).exists():
        return UNFINISHED_MONTHLY
    if Path(MIGRATE_JOURNAL).exists():
        return 'A move to another drive is not finished yet (sudo python3 migrate.py resume)'
    import storage_jobs

    if (storage_jobs.STATE / storage_jobs.JOURNAL).exists():
        return (
            'A change on the Drives page is not finished yet (Try again or Give it up there, or restart the computer)'
        )
    return held_lock_reason(
        [
            (lock, 'Setup (sudo bash install.sh) is running'),
            (recovery, 'A backup or an app update is running'),
        ]
    )


def owner(config):
    """The account the server was set up for (its shares, its TV), which setup needs as
    SUDO_USER when it runs without you; None when no earlier run recorded one."""
    from modules import samba, tv

    return samba.previous_account() or tv.previous_user(config)


def unpack(bundle, target, tag):
    """The release's files into `target`, refusing links, devices, absolute paths and paths
    out of the folder: tarfile's 'data' filter, done by hand on Python 3.11.0 to 3.11.3,
    which lack it (Debian 12 has 3.11.2: the upgrade stopped there with an AttributeError)."""
    refused = RuntimeError(f'The download of {tag} is not a NekoServer release; nothing was changed')
    if hasattr(tarfile, 'data_filter'):
        try:
            bundle.extractall(target, filter='data')
        except tarfile.FilterError:
            raise refused from None
        return
    members = bundle.getmembers()
    for member in members:
        if not (member.isfile() or member.isdir()) or member.name.startswith('/'):
            raise refused
        if '..' in PurePosixPath(member.name).parts:
            raise refused
        # As the filter does: owned by whoever unpacks it, no set-user-ID or group/other write bits.
        member.uid, member.gid, member.uname, member.gname = os.getuid(), os.getgid(), '', ''
        member.mode &= 0o755
    bundle.extractall(target, members=members)


def download(tag, work, get=fetch):
    """The release, unpacked into `work`/<tag>, checked to name that version (not signed:
    see the top of this file): returns its nekoserver folder."""
    ensure_directory(work, 0o700)
    archive = safe_path(work / (tag + ARCHIVE_SUFFIX))
    try:
        payload = get(ARCHIVE.format(tag=tag), 'NekoServer ' + tag, LIMIT + 1, timeout=300)
    except http.client.HTTPException:  # the connection closed part-way
        raise RuntimeError(CUT_OFF.format(tag=tag)) from None
    if len(payload) > LIMIT:
        raise RuntimeError(f'The download of {tag} is larger than any NekoServer release; nothing was changed')
    atomic_write(archive, payload, 0o600)
    target = safe_path(work / tag)
    if target.exists():
        import shutil

        shutil.rmtree(target)
    ensure_directory(target, 0o700)
    try:
        with tarfile.open(archive) as bundle:
            unpack(bundle, target, tag)
    except (tarfile.TarError, EOFError, zlib.error):
        # A short or damaged archive: tarfile's own words list every format it tried.
        raise RuntimeError(CUT_OFF.format(tag=tag)) from None
    tops = [p for p in target.iterdir() if p.is_dir()]
    if len(tops) != 1 or not (tops[0] / 'nekoserver/install.sh').is_file():
        raise RuntimeError(f'The download of {tag} is not a NekoServer release; nothing was changed')
    project = tops[0] / 'nekoserver'
    found = re.search(r"^VERSION = '([0-9a-z.-]+)'$", (project / 'neko_common.py').read_text(), re.MULTILINE)
    if not found or numbers(found[1]) != numbers(tag):
        raise RuntimeError(
            f'The download says it is {found[1] if found else "no release"}, not {tag}; nothing was changed'
        )
    return project


def finish_monthly_update(tag, work, log_file, get=fetch, run=subprocess.run, maintenance=None):
    """An unfinished monthly update finished by the newer release, the way
    `sudo bash install.sh --finish-update` does it by hand: (its folder, None) when it is
    finished, or (its folder or None, why not). The release is downloaded first; the
    upgrade then goes on from that same download, so its runtime is not built twice.

    The release that started a monthly update finishes it, but when that release has the
    bug that keeps it from finishing, it never can, and the upgrade with the fix was
    refused while it was unfinished: a server stayed stuck until someone ran the newer
    release's --finish-update by hand (Byparr's health check on 1.2.4, a real server on
    2026-12-01)."""
    try:
        project = download(tag, work, get)
    except DOWNLOAD_ERRORS as exc:
        return None, download_words(exc, tag, work)
    env = {**os.environ, 'NEKOSERVER_KEEP_SYSTEM': '1'}
    with open(log_file, 'ab') as log:
        code = run(
            ['bash', str(project / 'install.sh'), '--finish-update'],
            cwd=project,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=6 * 3600,
            check=False,
        ).returncode
    if code or Path(maintenance or MAINTENANCE_JOURNAL).exists():
        return project, (
            f'The unfinished monthly update could not be finished by {tag} (what happened is in {log_file})'
        )
    return project, None


def ssd(config):
    """The application SSD the settings name, checked to be a safe mount folder."""
    return mount_path(config['data_mount'])


def kept_release(config, folder):
    """A release's copy on the SSD (installer/releases/v<number>), checked to be one."""
    releases = ssd(config) / RELEASES
    path = safe_path(Path(folder))
    if path.parent != releases or not re.fullmatch('v' + RELEASE_NUMBER, path.name):
        raise RuntimeError(f'Not a kept NekoServer release: {folder}')
    return path


def step_states(config):
    """Each setup step's recorded status (the record on the SSD): {name: status}."""
    try:
        states = json.loads((ssd(config) / 'installer/state/state.json').read_text())
    except (OSError, ValueError, KeyError, RuntimeError):
        return {}
    if not isinstance(states, dict):
        return {}
    return {name: state.get('status') for name, state in states.items() if isinstance(state, dict)}


def steps_done(config):
    """The setup steps recorded as done."""
    return {name for name, status in step_states(config).items() if status == DONE}


# What the installer records for a step that failed, and for one a cut-off run left
# part-way (installer.py): the last setup run did not finish whole.
UNFINISHED = ('failed', 'running')


def steps_unfinished(config):
    """The setup steps that failed or were cut off in the last run, sorted."""
    return sorted(name for name, status in step_states(config).items() if status in UNFINISHED)


def steps_failed(config):
    """The setup steps whose last run failed, sorted. A step only cut off (left "running")
    worked as far as anyone knows, so it failing in the next run counts, and so does one
    only a newer release has (its upgrade failed and was put back): this release never
    ran it, so it failing again in a newer release is that release's doing."""
    return sorted(
        name
        for name, status in step_states(config).items()
        if status == 'failed' and (ROOT / 'modules' / f'{name}.py').is_file()
    )


def setup_profile(config, modules=None):
    """The profile this server's setup runs ("full" from the guided setup; a smaller one,
    or None for the steps switched on in the settings, when set up so by hand), as setup
    recorded it. The upgrade and the way back run the same one: they ran "full" for
    everyone, which set up apps a smaller installation never had (the review of 0.47.2).
    Not recorded yet (set up before 0.47.3): the smallest profile that covers every step
    done, so nothing is left out and nothing is added."""
    import installer

    profiles = config.get('profiles') or {}
    try:
        saved = json.loads((ssd(config) / 'installer/state' / installer.PROFILE_FILE).read_text())
    except (OSError, ValueError, RuntimeError, KeyError):
        saved = None
    if isinstance(saved, dict) and saved.get('format') == installer.PROFILE_FORMAT:
        chosen = saved.get('profile')
        if chosen is None or chosen in profiles:
            return chosen
    done = steps_done(config)
    modules = modules or installer.load_modules(ROOT / 'modules')
    fits = []
    for name, selected in profiles.items():
        try:
            plan = installer.ordered(modules, selected)
        except (KeyError, installer.InstallerError):
            continue
        if done <= set(plan):
            fits.append((len(plan), name != 'full', name))
    return min(fits)[2] if fits else 'full'


# How long the upgrade's setup waits for the backups' lock (as storage_jobs.SETUP_LOCK_WAIT).
SETUP_LOCK_WAIT = 600


def run_setup(project, settings, account, log_file, run=subprocess.run):
    """That release's setup, with the saved settings, without questions and without
    updating the system, for the steps this server is set up with (setup_profile).
    Returns its exit code (installer.WAITING when a step only waits for you; what else
    1 can mean, setup_problem reads from the log)."""
    profile = setup_profile(json.loads(settings_path(settings).read_text()))
    chosen = ['--profile', profile] if profile else []
    atomic_write(project / 'my-config.json', Path(settings).read_bytes(), 0o600)
    # Waiting for the backups' lock as a Drives job does (storage_jobs SETUP_LOCK_WAIT):
    # without a terminal setup did not wait at all, so a nightly job that took the lock
    # for a moment while giving way failed a step, and the release was put back (or, on
    # the way back, the server was left needing you).
    env = {**os.environ, 'NEKOSERVER_KEEP_SYSTEM': '1', LOCK_WAIT: str(SETUP_LOCK_WAIT)}
    if account:
        env['SUDO_USER'] = account
    with open(log_file, 'ab') as log:
        return run(
            ['bash', str(project / 'install.sh'), *chosen, '--apply'],
            cwd=project,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=6 * 3600,
            check=False,
        ).returncode


def setup_problem(setup, project, settings, account, log_file, failing=()):
    """Why a release's setup did not work, or None. Setup that could not be started or
    that ran past its time (six hours) is a failure like any other, never an exception
    that would skip putting the previous release back. Exit code 1 alone says little:
    the installer ends with it when a step only waits for you (so it did before the
    upgrade too, which is not its doing), a release before 0.48.1 ended with it when a
    step failed, and install.sh ends with it for its own refusals before the installer
    starts (the setup lock held by another run, its preflight, a missing prerequisite).
    So what the run wrote to the log decides: a FAILED line is a failed step (even one new
    in the release, which the check never looks at), and without any START or Finished
    line of the installer the steps never ran (a refusal with any exit code, which changed
    nothing). A step in `failing` already failed before the upgrade: it failing again is
    not the release's doing and does not count."""
    import installer

    log_file = Path(log_file)
    if not is_inside(log_file.parent, log_file):
        return f'its setup did not run: the log {log_file} is a link to a file outside {log_file.parent}'
    written = log_file.stat().st_size if log_file.is_file() else 0
    try:
        code = setup(project, settings, account, log_file)
    except subprocess.TimeoutExpired:
        return f'its setup ran for more than six hours and was stopped (the log: {log_file})'
    except (OSError, subprocess.SubprocessError) as exc:
        return f'its setup could not run ({exc}; the log: {log_file})'
    if code == 0:
        return None
    said = log_since(log_file, written)
    failed = FAILED_LINE.findall(said)
    new = [line for line in failed if line[len('FAILED ') :].split(':')[0] not in failing]
    if new or (code == installer.STEP_FAILED and not failed):
        return f'its setup ended with a failed step ({"; ".join(new) or f"exit code {code}"}; the log: {log_file})'
    if code in (installer.WAITING, installer.STEP_FAILED) and FINISHED_LINE.search(said):
        return None
    if not STARTED_LINE.search(said):
        last = next((line.strip() for line in reversed(said.splitlines()) if line.strip()), 'nothing was said')
        return f'{REFUSED} ({last}; the log: {log_file})'
    return f'its setup stopped (exit code {code}; the log says why: {log_file})'


# The installer's own lines in setup's log (installer.MARKERS), each after a time stamp:
# a step that failed, the end of a run, and any line of a run that began (a step started
# or the end), which install.sh's own refusals never reach.
FAILED_LINE = re.compile(r'^\[[^\]\n]*\] (FAILED .*)$', re.MULTILINE)
FINISHED_LINE = re.compile(r'^\[[^\]\n]*\] Finished: ', re.MULTILINE)
STARTED_LINE = re.compile(r'^\[[^\]\n]*\] (START |Finished: )', re.MULTILINE)
# A setup that changed nothing: install.sh refused (a pending restart, the setup lock).
REFUSED = 'its setup stopped before any step ran'


def log_since(log_file, written):
    """What a setup run wrote to its log: the part after the `written` bytes that were
    there before it (the upgrade's log is appended to, run after run)."""
    try:
        with open(log_file, 'rb') as log:
            log.seek(written)
            return log.read().decode(errors='replace')
    except OSError:
        return ''


def upgrade_log(work, tag):
    """The upgrade's log in `work` (installer/upgrades): <tag>.log for a release tag,
    resume.log for anything else (at a start the tag is read back from the record, a
    file, so it is checked as one), and never a file outside `work` (a link put there)."""
    name = str(tag)
    if not TAG.fullmatch(name):
        name = 'resume'
    log_file = Path(work) / (name + '.log')
    if not is_inside(work, log_file):
        raise RuntimeError(f'The upgrade log {log_file} is a link to a file outside {work}')
    return log_file


def is_inside(folder, path):
    """Whether `path` lies inside `folder` once every link is followed."""
    return os.path.realpath(path).startswith(os.path.realpath(folder) + os.sep)


def works_on(config, tag, before, version_now, running_now):
    """Why the server does not pass its check for release `tag` (after the upgrade, or
    after the previous release was put back), or None: a step that worked before has failed
    now (one only waiting for you does not count), the dashboard does not answer with that
    release, or an installed service still runs another one. The optional AI assistant does
    not count: whatever happens to it (its download cut off, too little memory now) must
    never put the previous release back for everything else."""
    now = step_states(config)
    lost = sorted(step for step in set(before) - {ASSISTANT} if now.get(step) not in (DONE, *WAITING_STATES))
    if lost:
        return 'these steps worked before and do not now: ' + ', '.join(lost)
    wanted = release_name(numbers(tag))
    if version_now(wanted) != wanted:
        return f'the dashboard does not answer with {wanted}'
    behind = running_now(wanted)
    if behind:
        return f'these services do not run {wanted}: ' + ', '.join(behind)
    return None


def dashboard_port_of(config, version):
    """The dashboard's port as that release's setup left it (setup picks another one when
    8787 is taken and keeps it in the settings it saves with the release on the SSD)."""
    try:
        saved = json.loads((ssd(config) / RELEASES / ('v' + version) / 'config.json').read_text())
    except (OSError, ValueError):
        saved = config
    return dashboard_port(saved) or dashboard_port(config) or DASHBOARD_DEFAULT_PORT


def dashboard_version(config, version, timeout=10):
    """The version the dashboard answers with, on the port that release uses."""
    import urllib.request

    port = dashboard_port_of(config, version)
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status', timeout=timeout) as answer:
            return json.loads(answer.read(4_000_000)).get('version')
    except (OSError, ValueError):
        return None


def services_behind(version, units=UNITS):
    """NekoServer's installed services and timers whose definition names another
    release's files (each release has its own folder: /v<version>/): every backup worker,
    the dashboard and the rest must run `version`. Not the services that finish a monthly
    update: a newer release's finish points them at its runtime before it tries, and they
    stay so when the finish or its upgrade stops."""
    from modules.maintenance import FINISHING

    behind = []
    for unit in installed_units(units):
        if unit.name in FINISHING:
            continue
        try:
            text = unit.read_text(errors='replace') if unit.is_file() else ''
        except OSError:
            continue
        if any(found != version for found in RELEASE_IN_PATH.findall(text)):
            behind.append(unit.name)
    return behind


UNIT_KINDS = ('.service', '.timer', '.socket')  # as the uninstaller (uninstaller.UNIT_KINDS)


def restart_pending(root='/'):
    """Why the upgrade can't start: an earlier system update waits for a restart. Setup
    then stops before changing anything (install.sh, exit 3), the new release's and the
    old one's alike, so the upgrade would only fail, then fail to go back (the audit of
    0.46.2). None when none waits, or it can't be told."""
    import host

    try:
        family = host.current()
    except (host.Unsupported, OSError):
        return None
    if family.reboot_pending(root):
        return 'This computer waits for a restart after a system update (restart it first)'
    return None


def installed_units(units=None):
    """NekoServer's unit files (`nekoserver-*` services, timers and sockets): never the
    copies kept beside them (`.before-<time>`, the audit of 0.46.2: such a copy names an old
    release and failed every upgrade's check)."""
    return sorted(p for p in Path(units or UNITS).glob('nekoserver-*') if p.suffix in UNIT_KINDS and p.is_file())


def stopped_for_good(name, run):
    """`name` switched off and no longer running. A template (`x@.service`) is no unit of its
    own: systemd can't stop it by that name, so it is switched off and its instances
    (`x@<anything>.service`) are stopped instead (the review of 0.47.0: the stop of the
    template's own name always failed, so the way back never passed)."""
    quiet = {'capture_output': True, 'text': True, 'check': False}
    if '@.' in name:
        instances = name.replace('@.', '@*.')
        off = run(['systemctl', 'disable', name], timeout=120, **quiet)
        stop = run(['systemctl', 'stop', instances], timeout=120, **quiet)
        left = run(
            ['systemctl', 'list-units', '--state=active,activating,deactivating', '--no-legend', '--plain', instances],
            timeout=60,
            **quiet,
        )
        return not off.returncode and not stop.returncode and not left.returncode and not (left.stdout or '').strip()
    stop = run(['systemctl', 'disable', '--now', name], timeout=120, **quiet)
    alive = run(['systemctl', 'is-active', '--quiet', name], timeout=60, **quiet)
    return not stop.returncode and alive.returncode != 0


def added_units(before, units=None, run=None):
    """The units the newer release added (not there before the upgrade), switched off and
    removed when its release is put back: the older setup writes only its own, so the new
    ones would keep running the newer release's program. Returns (removed, stuck): a unit
    that did not stop keeps its file, so it is still seen and the way back does not pass
    (the review of 0.46.3: a failed stop was ignored and the file removed, so the check
    after it missed the newer service that still ran)."""
    run = run or subprocess.run
    removed, stuck = [], []
    for unit in installed_units(units):
        if unit.name in before:
            continue
        if not stopped_for_good(unit.name, run):
            stuck.append(unit.name)
            continue
        unit.unlink(missing_ok=True)
        removed.append(unit.name)
    if removed:
        run(['systemctl', 'daemon-reload'], capture_output=True, text=True, timeout=120, check=False)
    return removed, stuck


KEEP_LOGS = 10


def tidy(work, journal=JOURNAL, keep_logs=KEEP_LOGS):
    """Once an upgrade has finished (its record is gone), its download and the release
    unpacked from it go, with the release's build folder (gigabytes): the release it set up
    keeps its own copy on the SSD (installer/releases). Only the newest logs stay. They
    stayed for good before (the review of 0.47.2). Nothing else in the folder is touched,
    and nothing while an upgrade is unfinished."""
    import shutil

    if Path(journal).exists() or not Path(work).is_dir():
        return []
    removed = []
    for entry in sorted(Path(work).iterdir()):
        archive = entry.name.endswith(ARCHIVE_SUFFIX) and TAG.fullmatch(entry.name.removesuffix(ARCHIVE_SUFFIX))
        unpacked = TAG.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink()
        if archive and entry.is_file() and not entry.is_symlink():
            entry.unlink()
        elif unpacked:
            shutil.rmtree(entry)
        else:
            continue
        removed.append(entry.name)
    logs = sorted(
        (p for p in Path(work).glob('*.log') if p.is_file() and not p.is_symlink()), key=lambda p: p.stat().st_mtime
    )
    for old in logs[:-keep_logs] if keep_logs else logs:
        old.unlink()
        removed.append(old.name)
    return removed


# The units a release added, with that release: an upgrade started by a release before
# 0.46.3 keeps no list of the units it found (`units` in its record), so a way back from
# there takes these out by name when the release put back is older than theirs. Seen on
# the rig: 0.46.2 put back with 0.46.3's dashboard socket left holding the port, and its
# dashboard could never start ("Address already in use").
ADDED_SINCE = {'nekoserver-dashboard.socket': (0, 46, 3)}


def units_before(saved, previous, units=None):
    """The units that were there before the upgrade: the record's own list, or, for a
    record without one, every installed unit but those a release newer than `previous`
    added (ADDED_SINCE)."""
    if isinstance(saved.get('units'), list):
        return set(saved['units'])
    older = (numbers(previous.name) or (0, 0, 0))[:3]
    return {u.name for u in installed_units(units) if ADDED_SINCE.get(u.name, (0, 0, 0)) <= older}


BUSY_MOVE = 'A drive move (migrate.py) or another upgrade is at work'


def upgrade(tag, settings, out=print, **more):
    """The whole upgrade (see the top of this file), holding the operation lock from start
    to end, so a drive move started meanwhile (from a terminal too) waits. Returns 0 when
    the server runs the new release, 1 when it was put back on this one, 2 when it needs
    you (its record stays) or when nothing was changed (refused, or the download failed)."""
    held = hold_operation(OPERATION_LOCK)
    if held is None:
        out(BUSY_MOVE + '; the upgrade did not start, nothing was changed. Try again later.')
        return 2
    with held:
        work = upgrades_folder(settings)
        code = upgrade_held(tag, settings, out, **more)
        tidy_after(work, more.get('journal', JOURNAL), out)
        return code


def upgrades_folder(settings):
    """This server's upgrade folder, read from the settings before the work starts (None
    when they can't be read). Read again at the end, the settings may be gone: putting the
    previous release back removes the copy of the newer one on the SSD, and the settings
    file of `upgrade.py resume` run from that copy with it (seen on the VM: the download
    and the build folder, gigabytes, then stayed in installer/upgrades)."""
    try:
        return ssd(json.loads(settings_path(settings).read_text())) / UPGRADES
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return None


def tidy_after(work, journal, out=print):
    """tidy for this server's upgrade folder `work`; a folder that can't be tidied never
    fails the upgrade."""
    if work is None:
        out(
            'The finished upgrade\'s files could not be tidied (the settings could not be read); they stay in '
            + UPGRADES
        )
        return
    try:
        tidy(work, journal)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        out(f'The finished upgrade\'s files could not be tidied ({exc}); they stay in ' + UPGRADES)


# The room an upgrade needs on the SSD: the download, the runtime's build (gigabytes) and
# the new release's folders, with some to spare for the apps.
UPGRADE_ROOM = 6 * 1000**3


def room_short(config, free=None):
    """Why the SSD has too little room for an upgrade, or None. Nothing looked first: a
    nearly full SSD failed the build part-way, the old setup then ran on a full SSD, and a
    way back that did not pass left the download and the build on it."""
    try:
        left = free if free is not None else shutil.disk_usage(ssd(config)).free
    except OSError:
        return None
    if left >= UPGRADE_ROOM:
        return None
    return (
        f'The app SSD has {left / 1000**3:.1f} GB free, and an upgrade needs about {UPGRADE_ROOM // 1000**3} GB '
        '(its download and build); nothing was changed. Free some room on it, then start the upgrade again'
    )


def upgrade_held(
    tag,
    settings,
    out=print,
    get=fetch,
    setup=run_setup,
    check=None,
    journal=JOURNAL,
    recovery=None,
    lock=SETUP_LOCK,
    finish_run=subprocess.run,
):
    config = json.loads(settings_path(settings).read_text())
    if not numbers(tag) or numbers(tag) <= numbers(VERSION):
        out(f'{tag} is not newer than this release ({VERSION}); nothing was changed')
        return 2
    short = room_short(config)
    if short:
        out(short)
        return 2
    busy = nothing_at_work(lock=lock, journal=journal, recovery=recovery, monthly=False) or restart_pending()
    if busy:
        out(busy + '; the upgrade did not start, nothing was changed. Try again later.')
        return 2
    work = ssd(config) / UPGRADES
    previous = kept_release(config, ssd(config) / RELEASES / ('v' + VERSION))
    if not (previous / 'install.sh').is_file():
        out(
            f'This release\'s files are not kept on the SSD ({previous}), so there would be no way back; run  sudo bash install.sh  first'
        )
        return 2
    downloaded = None
    # Asked of the monthly record itself: asking nothing_at_work again and comparing its
    # words skipped the finish (and went on with the upgrade over the unfinished update)
    # whenever something else, a lock taken meanwhile, came first in its answer.
    if Path(MAINTENANCE_JOURNAL).exists():
        out(f'A monthly update is not finished; {tag} finishes it first (this can take a while)...')
        downloaded, problem = finish_monthly_update(tag, work, upgrade_log(work, tag), get, run=finish_run)
        if problem:
            out(problem + '; the upgrade did not start. Try again later.')
            return 2
        out('The monthly update is finished; the upgrade goes on.')
    account = owner(config)
    before, failing = steps_done(config), steps_failed(config)
    log_file = upgrade_log(work, tag)
    record(
        'downloading',
        journal,
        to=tag,
        previous=str(previous),
        log=str(log_file),
        before=sorted(before),
        failing=failing,
        unfinished=steps_unfinished(config),
        units=[unit.name for unit in installed_units()],
    )
    try:
        project = downloaded or download(tag, work, get)
    except DOWNLOAD_ERRORS as exc:
        # A download cut off part-way (a short archive, a connection closed early) is one
        # of these too: the record goes, and app updates and the monthly check go on.
        journal.unlink(missing_ok=True)
        out(f'{download_words(exc, tag, work)}; this server stays on {VERSION}')
        return 2
    out(f'Setting up {tag} (this takes a while: it builds the background program). The log: {log_file}')
    record('installing', journal, project=str(project))
    problem = setup_problem(setup, project, settings, account, log_file, failing)
    if problem and problem.startswith(REFUSED):
        # Nothing was set up, so the older setup is not run (it would be refused the same way).
        journal.unlink(missing_ok=True)
        changed = f'The monthly update was finished by {tag}; nothing else' if downloaded else 'Nothing'
        out(f'The upgrade to {tag} did not start: {problem}. {changed} was changed; this server stays on {VERSION}')
        return 2
    if problem is None:
        record('verifying', journal)
        problem = checked(check or (lambda: verify(config, tag, before)))
    if problem is None:
        journal.unlink(missing_ok=True)
        out(f'NekoServer {tag} is installed and checked')
        out(
            'The NekoServer-All folder you downloaded still has the old release: run  git pull  there '
            'before you run  sudo bash install.sh  from it again.'
        )
        return 0
    record('failed', journal, problem=problem)
    out(f'The upgrade to {tag} did not pass: {problem}. Putting {VERSION} back...')
    return go_back(previous, settings, account, log_file, out, setup, journal, before)


# What a download, an archive or a check over the network can raise when it fails part-way.
DOWNLOAD_ERRORS = (RuntimeError, OSError, tarfile.TarError, EOFError, ValueError, http.client.HTTPException)
# Said when the release did not fit on the SSD, where it is downloaded and unpacked.
NO_ROOM = (
    'The SSD is full, so the download of {tag} did not fit in {work} (the release and its unpacked files take '
    'a few hundred MB); nothing was changed. Make room on the SSD, then start the upgrade again'
)


def download_words(exc, tag, work):
    """What to say of a download that failed. A full SSD was said as Python's own
    "[Errno 28] No space left on device", which names neither the drive nor what to do
    (deep check 601, the update run on a nearly full SSD)."""
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return NO_ROOM.format(tag=tag, work=work)
    return str(exc) or type(exc).__name__


def checked(check):
    """The check's answer: why the server does not pass it, or None. A check that itself
    fails (the dashboard answering half a reply, say) is a failed check, never an error
    that would leave the upgrade's record behind without putting the release back."""
    try:
        return check()
    except DOWNLOAD_ERRORS as exc:
        return f'the check could not be made ({exc or type(exc).__name__})'


def verify(config, tag, before):
    """The real check of the server for release `tag`."""
    return works_on(config, tag, before, lambda wanted: dashboard_version(config, wanted), services_behind)


def go_back(previous, settings, account, log_file, out=print, setup=run_setup, journal=JOURNAL, before=(), check=None):
    """The previous release's setup again, from its copy on the SSD, then the same check
    as after an upgrade: every step that worked before works again, and the dashboard and
    every service run that release. Only then is the upgrade's record removed; otherwise
    it stays, and nothing else (app updates, the monthly check) starts until you have
    finished it."""
    saved = record('going_back', journal)
    config = json.loads(settings_path(settings).read_text())
    removed, stuck = added_units(units_before(saved, previous))
    # Kept in the record: a way back that then does not pass leaves the newer release
    # without these services, and 2.0's start-up check reads this list so it never closes
    # the record on that release as if it had passed.
    record('going_back', journal, removed=sorted({*saved.get('removed', ()), *removed}))
    for name in removed:
        out(f'Removed {name}: the newer release added it')
    if stuck:
        # The older setup never runs beside a newer release's service still at work (it
        # ran first before, and the failure was only said after it: the review of 0.47.2).
        # Still "going_back": some services may be removed already, and resume finishes it.
        out(
            'These services of the newer release did not stop: '
            + ', '.join(stuck)
            + f'. Nothing else was changed. Stop them (sudo systemctl stop {" ".join(stuck)}), then run  '
            'sudo python3 upgrade.py resume  to put the release back. App updates and the monthly check wait until then.'
        )
        return 2
    # A step the previous release had not finished before the upgrade (failed, or cut off)
    # failing again is not the way back's doing.
    unfinished = saved.get('unfinished', saved.get('failing', ()))
    with newer_runtimes_hidden(ssd(config) / 'installer/runtime', previous.name):
        problem = setup_problem(setup, previous, settings, account, log_file, unfinished)
    if problem is None:
        problem = checked(check or (lambda: verify(config, previous.name, before)))
    if problem is None:
        journal.unlink(missing_ok=True)
        # The last line said is the report's reason, the one the dashboard shows until an
        # upgrade succeeds: what to do and when it goes away come first (the report keeps
        # 300 characters), then why the upgrade did not go in.
        to = saved.get('to') or 'the newer release'
        why = f'did not pass: {saved["problem"]}' if saved.get('problem') else 'was cut off before it was checked'
        out(
            f'Nothing was lost: this server runs {previous.name.lstrip("v")} again and passed its check. '
            "Try the upgrade again when you're ready; this note goes away once one succeeds. "
            f'The upgrade to {to} {why}'
        )
        return 1
    # Said apart from a way back cut off (still "going_back"): this one ended, and a person
    # who then sets a release up by hand may close the record at the next start (settled).
    record('back_failed', journal)
    out(
        f'Putting {previous.name} back did not pass either: {problem}. Run  sudo bash install.sh  in {previous} '
        f'(it carries on where it stopped); the log: {log_file}. App updates and the monthly check wait until then.'
    )
    return 2


HIDDEN = '.going-back'  # the end of a runtime copy's name while the way back hides it


@contextlib.contextmanager
def newer_runtimes_hidden(home, previous):
    """While the previous release's setup runs: the runtime copies of newer releases in
    `home` (installer/runtime) are moved to a hidden name, with a link left at their own
    name. The guard of a release before 0.47.10 (capabilities.newer_installed) knows
    nothing of the upgrade's record: it saw the services still pointing at the newer
    runtime and stopped the way back with "this server already runs ..." (the review of
    0.47.10). The guard and the cleanup after setup count only real folders, never links,
    while every service the newer setup wrote still finds its program through the link.
    Afterwards each copy gets its own name back, as before; one hidden when the power was
    cut is put back first."""
    import native_runtime

    show_hidden(home)
    floor = native_runtime.release_number(previous)
    hidden = []
    try:
        for folder in native_runtime.release_folders(home) if floor else []:
            if native_runtime.release_number(folder.name) > floor:
                aside = folder.with_name('.' + folder.name + HIDDEN)
                folder.rename(aside)
                hidden.append(folder)
                folder.symlink_to(aside.name)
        yield
    finally:
        show_hidden(home, hidden)


def show_hidden(home, folders=None):
    """Give each hidden runtime copy in `home` its own name back (all of them, or those of
    `folders`): the link at that name goes, the folder moves back."""
    found = [p for p in home.glob('.v*' + HIDDEN) if p.is_dir() and not p.is_symlink()] if home.is_dir() else []
    for aside in found:
        folder = aside.with_name(aside.name[1 : -len(HIDDEN)])
        if folders is not None and folder not in folders:
            continue
        if folder.is_symlink():
            folder.unlink()
        if not folder.exists():
            aside.rename(folder)


def resume(settings, out=print, setup=run_setup, journal=JOURNAL):
    """At boot: an upgrade that was cut off. One cut off while it downloaded changed
    nothing; one cut off while it set up or checked the new release is put back on the
    release it had (the new one may be half set up). It waits for the operation lock."""
    with hold_operation(OPERATION_LOCK, wait=True):
        work = upgrades_folder(settings)
        code = resume_held(settings, out, setup, journal)
        tidy_after(work, journal, out)
        return code


def resume_held(settings, out, setup, journal):
    saved = read(journal)
    if saved is None:
        if journal.exists():
            out(f'The upgrade record {journal} is not readable; look at it, then remove it')
            return 2
        return 0
    if saved.get('phase') == 'downloading':
        journal.unlink(missing_ok=True)
        out(
            f'The upgrade to {saved.get("to") or "a newer release"} was cut off while it downloaded; nothing had '
            f'changed and this server still runs {VERSION}. Start the upgrade again from the Updates page'
        )
        # 2, not 0: nothing was upgraded, so the report says "partial", not "pass", and the
        # dashboard never shows a cut-off upgrade as a success. Nothing changed either, so
        # the update night tries that release again.
        return 2
    config = json.loads(settings_path(settings).read_text())
    if settled(config, out, journal, saved=saved):
        return 0
    previous = kept_release(config, saved.get('previous', ''))
    out('An upgrade was cut off before it was checked; putting ' + previous.name + ' back')
    log_file = upgrade_log(ssd(config) / UPGRADES, saved.get('to') or 'resume')
    before = [step for step in saved.get('before') or [] if isinstance(step, str)]
    settings = settings_of(previous, settings)
    return go_back(previous, settings, owner(config), log_file, out, setup, journal, before)


def settings_of(release, settings):
    """The settings file the way back gives `release`'s setup: the one in its own folder.
    The resume service runs from the newer release once its setup has rewritten it, with
    that release's settings file, written in its own format; the older setup was handed
    it. The file given (`settings`) when the release has none of that name."""
    own = release / Path(str(settings)).name
    return own if own.is_file() else settings


def settled(config, out=print, journal=JOURNAL, saved=None, check=None, by_hand=False):
    """An upgrade's record closed because the server already runs, whole, the release it
    was for or a newer one: this release (the one running this) is that release, every
    step that worked before the upgrade works, and the dashboard and every service run it.
    That is so when a person ran setup themself after an upgrade that did not finish.
    Seen on the rig: 0.46.3 installed by hand over a failed upgrade to it, and the next
    start put 0.46.2 back over it. `by_hand` (a person's setup run just ended): the
    release the server had before counts too, which is what a failed way back asks for.
    Says so and returns True; otherwise changes nothing. A runtime copy the way back hid
    (newer_runtimes_hidden) gets its own name back with the record: a way back cut off
    before the older setup marked a step running (a power cut, `systemctl stop`) left the
    copy hidden, and the next start closed the record here without giving it back, so the
    link stayed at the copy's name for good and every later setup of that release refused
    it ("Refusing symlink path")."""
    saved = saved or read(journal)
    if saved is None or saved.get('phase') == 'downloading':
        return False
    wanted, here = numbers(str(saved.get('to') or '')), numbers(VERSION)
    back = by_hand and here == numbers(Path(str(saved.get('previous') or '')).name)
    if not wanted or not (here >= wanted or back):
        return False
    if not by_hand and saved.get('phase') == 'going_back':
        # The way back had begun: it may have removed the newer release's services already
        # (added_units). Cut off then (a power cut), the next start found the newer release
        # passing its check and closed the record on it, with those services gone. A way
        # back that began is finished. (One that ended without passing is "back_failed".)
        return False
    if not by_hand and saved.get('phase') != 'verifying' and steps_unfinished(config):
        # At a start, the release running this may be the failed one itself: the way back
        # cut off (a power cut) before the older setup rewrote the resume service. A step
        # new in it that failed is not among those checked, so the check passed and the
        # record was closed on a release that failed. A person's setup that ended whole
        # leaves no such step; one that did not finish is put back like the upgrade. Cut
        # off while it was checked, setup had ended whole: a step that failed then failed
        # before the upgrade too, and the check decides.
        return False
    before = [step for step in saved.get('before') or [] if isinstance(step, str)]
    if checked(check or (lambda: verify(config, 'v' + VERSION, before))) is not None:
        return False
    show_hidden(ssd(config) / 'installer/runtime')
    journal.unlink(missing_ok=True)
    out(
        f'The upgrade to {saved["to"]} that did not finish is closed: this server runs {VERSION} and passed its '
        'check. App updates and the monthly check go on.'
    )
    return True


def settle_after_setup(config, out=print, journal=JOURNAL, check=None):
    """After a setup run a person started (never the upgrade's own): an upgrade's record
    left open is closed when the server now passes the check (settled). Without this the
    record stayed until the next start, and app updates and the monthly check waited.
    The upgrade's report ends with it too ("pass" on the release it was for, "partial" on
    the one the server had), or the dashboard would go on saying the upgrade needs you.
    Nothing happens while an upgrade or a drive move is at work."""
    saved = read(journal)
    if saved is None:
        return False
    held = hold_operation(OPERATION_LOCK)
    if held is None:
        return False
    said = []
    with held:
        if not settled(config, said.append, journal, saved, check, by_hand=True):
            return False
    out(said[-1])
    row = {'job': 'upgrade', 'unit': RESUME_UNIT, 'started_at': time.time(), 'finished_at': time.time()}
    if numbers(VERSION) >= numbers(str(saved['to'])):
        row.update(status='pass', last_success=row['finished_at'])
    else:
        row.update(status='partial', missing=said[-1:], last_partial=row['finished_at'], last_success=None)
    keep_report(ssd(config) / REPORT, row)
    return True


# The upgrade's report, beside the other jobs' (the dashboard's "last upgrade" line and
# its alert read it), and the service each kind of run is (the dashboard asks systemd
# whether a run said to be at work still is).
REPORT = 'reports/jobs/upgrade.json'
RESUME_UNIT = 'nekoserver-upgrade-resume'


def reported(config, unit, work, journal=JOURNAL, now=time.time, out=print):
    """Run work(out) and keep its report as the other jobs keep theirs: "running" while at
    work, then "pass" (upgraded), "partial" (nothing changed, or put back on this
    release: the apps work) or "fail" (it needs you: the record is still there). An upgrade
    that changed nothing says so ("nothing_changed"), so the update night tries that
    release again; one put back it does not, and a refusal of it afterwards keeps that. The
    reason is the last thing the upgrade said. The report is written only to the SSD
    when it is mounted, and a report that can't be written never stops the upgrade."""
    path = ssd(config) / REPORT
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = {}
    # Another upgrade at work (its record names another release): this start is refused
    # by the lock, and its report must not stand for the one at work. It wrote "running",
    # then "fail" over the running upgrade's report: the dashboard called it failed.
    at_work = read(journal) if journal.exists() else None
    tag = unit.split('@', 1)[1] if '@' in unit else None
    if at_work and tag and str(at_work.get('to') or '') != tag:
        return work(out)
    said = []

    def told(line):
        said.append(str(line))
        out(line)

    row = {
        'job': 'upgrade',
        'unit': unit,
        # The release it tried: the update night does not try one that was put back again
        # (updates.rs release_due), only the Upgrade button does.
        'tag': unit.split('@', 1)[1] if '@' in unit else None,
        'status': 'running',
        'started_at': now(),
        'finished_at': None,
        'last_success': old.get('last_success') if isinstance(old, dict) else None,
    }
    keep_report(path, row)
    code = 2
    try:
        code = work(told)
    except Exception as exc:
        said.append(f'the upgrade stopped on an error ({type(exc).__name__}: {exc})')
        raise
    finally:
        last = said[-1] if said else 'the upgrade stopped without saying why'
        row['finished_at'] = now()
        if code == 0:
            row.update(status='pass', last_success=row['finished_at'])
        elif code == 2 and journal.exists():
            row.update(status='fail', reason=last)
        else:
            row.update(status='partial', missing=[last], last_partial=row['finished_at'], nothing_changed=code == 2)
        # Refused after this release was put back: its put-back report stays, with the
        # reason it failed, so the update night still does not try it again by itself
        # (the same rule as updates.rs put_back).
        if (
            row.get('nothing_changed')
            and isinstance(old, dict)
            and old.get('tag') == tag
            and old.get('status') in ('partial', 'fail')
            and not old.get('nothing_changed')
        ):
            row = old
        keep_report(path, row)
    return code


def keep_report(path, row):
    if not mounted_here(path.parents[2]):
        return
    try:
        ensure_directory(path.parent)
        atomic_json(path, row)
    except OSError as exc:
        print(f'The upgrade report could not be written ({exc}); the upgrade goes on', file=sys.stderr)


def settings_for_run(path):
    """The settings, with the places the Drives page recorded when the file is older than
    them, brought up to date and said (T1-17)."""
    from neko_common import take_places

    config = read_settings(path)
    take_places(config, [path])
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run', 'resume'))
    parser.add_argument('--tag', help='with run: the release, such as v1.0.0')
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run it with sudo')
    if args.action == 'run' and not (args.tag and TAG.fullmatch(args.tag)):
        parser.error('run needs --tag with a release, such as v1.0.0')
    try:
        config = settings_for_run(args.config)
    except RuntimeError as exc:
        print(f'Nothing was upgraded: {exc}', file=sys.stderr)
        return 2
    if args.action == 'resume':
        return service_code(reported(config, RESUME_UNIT, lambda out: resume(args.config, out)))
    recovery = ssd(config) / 'installer/recovery.lock'
    unit = 'nekoserver-upgrade@' + args.tag
    return service_code(reported(config, unit, lambda out: upgrade(args.tag, args.config, out, recovery=recovery)))


def service_code(code, journal=JOURNAL):
    """What the upgrade's service ends with: a failure only when the upgrade needs you (its
    record is still there, the report says "fail"). Put back, or nothing changed, is said
    in the report ("partial"): ending with 1 then left the service failed, and the
    dashboard showed "Its service could not run (exit 1)" in place of what happened."""
    return code if code and journal.exists() else 0


if __name__ == '__main__':
    sys.exit(main())
