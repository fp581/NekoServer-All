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
   (kept on the SSD), so the server is back on the release it had. If that fails too, it
   clears what is known to get in the way (back_blockers.py) and tries once more
   (BACK_ATTEMPTS in all, also across restarts), then stops and says what to do."""

import argparse
import datetime as dt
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
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from neko_common import (
    without_stop,
    SETTINGS_HELP,
    read_settings,
    ASSISTANT,
    RECOVERY,
    SETUP_LOCK,
    SHARED,
    DASHBOARD_DEFAULT_PORT,
    LOCK_WAIT,
    MAINTENANCE_JOURNAL,
    OPERATION_BUSY,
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
from neko_common import Fact, mounted_here, start_aside, take_places
from translatable import counted, filled, listed, technical

# Every module the upgrade uses is loaded now, before any setup runs: a way back runs an
# older release's setup, and that one may delete this release's folder as a spare.
import back_blockers
import host
import installer
import storage_jobs
from release_folder import INSTALL_FILE, PAGE
from modules import samba, tv
from modules.maintenance import FINISHING, UPDATE_CHECK

JOURNAL = RECOVERY['upgrade'][0]
ROOT = Path(__file__).resolve().parent
UPGRADES = 'installer/upgrades'  # on the SSD: each upgrade's download, its unpacked release and logs
ARCHIVE_SUFFIX = '.tar.gz'
MIGRATE_JOURNAL = Path('/etc/nekoserver-backups/migrate.json')  # migrate.py JOURNAL
FORMAT = 'neko-upgrade-v1'
ARCHIVE = 'https://codeload.github.com/fp581/NekoServer-All/tar.gz/refs/tags/{tag}'
# A release's tag, in every form tags take (v0.46.1-beta, 0.47.4-beta, and numbered
# pre-releases such as v2.0.0-beta.1 or v2.0.0-rc.1): the same rule as the runtime's.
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
    'Check that this server is connected to the internet, then start the upgrade again'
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
# Every job that holds the backups' shared lock (installer/recovery.lock), so the person
# knows what to wait for.
SHARED_LOCK_HELD = (
    'A backup, an app update or a change to the download VPN, the TMDB key or the download sources is running'
)


# What work_at_hand found, by its code.
SETUP_RUNNING = 'setup_running'
SHARED_LOCK = 'shared_lock'  # the backups' shared lock, held (SHARED_LOCK_HELD)
LOCK_WORDS = {SETUP_RUNNING: 'Setup (sudo bash install.sh) is running', SHARED_LOCK: SHARED_LOCK_HELD}


def work_at_hand(lock=SETUP_LOCK, journal=JOURNAL, maintenance=None, recovery=None, monthly=True):
    """(code, why) of the work that keeps the upgrade from starting now, or None. Setup
    holds its lock while it runs; an unfinished app update or monthly check is finished
    first (`monthly`: looked at too), and a Drives page change or a move to another drive
    that is not finished stops it; an upgrade already recorded is not started twice. The
    backups' lock is tried too: a backup or an app update at work is waited for by setup,
    but an upgrade would then sit for hours."""
    if Path(journal).exists():
        return 'upgrade', 'A NekoServer upgrade is already at work (or one was cut off and is being put right)'
    if monthly and Path(maintenance or MAINTENANCE_JOURNAL).exists():
        return 'monthly_update', UNFINISHED_MONTHLY
    if Path(MIGRATE_JOURNAL).exists():
        return 'drive_move', (
            'A move to a new drive is not finished yet (if it stopped half way, finish it with: '
            'sudo python3 migrate.py resume)'
        )
    if (storage_jobs.STATE / storage_jobs.JOURNAL).exists():
        return 'drives_change', (
            'A change on the Drives page is not finished yet (press Retry there, or Finish without that drive for a '
            'drive lost for good, or restart this server)'
        )
    held = held_lock_reason([(lock, SETUP_RUNNING), (recovery, SHARED_LOCK)])
    return (held, LOCK_WORDS[held]) if held else None


def nothing_at_work(lock=SETUP_LOCK, journal=JOURNAL, maintenance=None, recovery=None, monthly=True):
    """Why the upgrade cannot start now, in words (work_at_hand), or None."""
    found = work_at_hand(lock=lock, journal=journal, maintenance=maintenance, recovery=recovery, monthly=monthly)
    return found[1] if found else None


def owner(config):
    """The account the server was set up for (its shares, its TV), which setup needs as
    SUDO_USER when it runs without you; None when no earlier run recorded one."""
    return samba.previous_account() or tv.previous_user(config)


def unpack(bundle, target, tag):
    """The release's files into `target`, refusing links, devices, absolute paths and paths
    out of the folder: tarfile's 'data' filter, done by hand because Python 3.11.0 to
    3.11.3 lack it (Debian 12 ships 3.11.2)."""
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
    bundle.extractall(target, members=members)  # nosec B202  # every member was checked just above: files and folders only, no absolute or ".." paths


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
    with open(os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'ab') as log:
        code = run(
            ['bash', str(project / 'install.sh'), '--finish-update'],
            cwd=project,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=SETUP_LONGEST,
            check=False,
        ).returncode
    if code or Path(maintenance or MAINTENANCE_JOURNAL).exists():
        return project, (
            f'The app update that stopped half way could not be finished by {tag} (what happened is in {log_file})'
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


# The installer's record of its steps on the SSD, written (and synced) as each step starts.
STEPS = 'installer/state/state.json'


def step_records(config):
    """Each setup step's record on the SSD: {name: record}; {} when there is none to read."""
    try:
        states = json.loads((ssd(config) / STEPS).read_text())
    except (OSError, ValueError, KeyError, RuntimeError):
        return {}
    return {name: s for name, s in states.items() if isinstance(s, dict)} if isinstance(states, dict) else {}


def step_states(config):
    """Each setup step's recorded status: {name: status}."""
    return {name: record.get('status') for name, record in step_records(config).items()}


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
    """The setup steps that did not work in their last run, sorted: failed, or waiting
    for you (Tailscale signed out, say), so a release running them for real may fail them
    for reasons of their own. A step only cut off (left "running") worked as far as anyone
    knows, so it failing in the next run counts, and so does one only a newer release has
    (its upgrade failed and was put back): this release never ran it, so it failing again
    in a newer release is that release's doing."""
    return sorted(
        name
        for name, status in step_states(config).items()
        if status in ('failed', *WAITING_STATES) and (ROOT / 'modules' / f'{name}.py').is_file()
    )


def setup_profile(config, modules=None):
    """The profile this server's setup runs ("full" from the guided setup; a smaller one,
    or None for the steps switched on in the settings, when set up so by hand), as setup
    recorded it. The upgrade and the way back run the same one, so they never set up apps
    a smaller installation does not have. When none is recorded (a server set up by an
    older release): the smallest profile that covers every step done, so nothing is left
    out and nothing is added."""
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


# How long setup waits for the backups' lock (an upgrade's, a Drives job's), and the
# longest it may run before it is stopped: an upgrade's, a way back's and an add's.
SETUP_LOCK_WAIT = 600
SETUP_LONGEST = 6 * 3600


def run_setup(project, settings, account, log_file, run=subprocess.run):
    """That release's setup, with the saved settings, without questions and without
    updating the system, for the steps this server is set up with (setup_profile).
    Returns its exit code (installer.WAITING when a step only waits for you; what else
    1 can mean, setup_problem reads from the log)."""
    profile = setup_profile(json.loads(settings_path(settings).read_text()))
    chosen = ['--profile', profile] if profile else []
    atomic_write(project / 'my-config.json', Path(settings).read_bytes(), 0o600)
    return launch_setup(project, [*chosen, '--apply'], account, log_file, run)


def launch_setup(project, arguments, account, log_file, run=subprocess.run, env=None):
    """Runs <project>/install.sh with `arguments` as `account` (SUDO_USER), with empty
    input and without updating the system, appending what it says to `log_file`. Its
    exit code; a run past SETUP_LONGEST, or one that cannot start, raises. `env` holds
    the caller's own extra variables for setup.

    It waits for the backups' lock as a Drives job does (SETUP_LOCK_WAIT). Without a
    terminal, setup would not wait at all: a nightly job holding the lock for a moment
    would fail a step and the release would be put back (or, on the way back, the server
    left needing you)."""
    env = {**os.environ, 'NEKOSERVER_KEEP_SYSTEM': '1', LOCK_WAIT: str(SETUP_LOCK_WAIT), **(env or {})}
    if account:
        env['SUDO_USER'] = account
    with open(os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'ab') as log:
        return run(
            ['bash', str(Path(project) / 'install.sh'), *arguments],
            cwd=project,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=SETUP_LONGEST,
            check=False,
        ).returncode


def setup_problem(setup, project, settings, account, log_file, failing=(), subject=None):
    """Why a release's setup did not work, or None. Setup that could not be started or
    that ran past its time (six hours) is a failure like any other, never an exception
    that would skip putting the previous release back. Exit code 1 alone says little:
    the installer ends with it when a step only waits for you (so it did before the
    upgrade too, which is not its doing), older releases end with it when a step failed,
    and install.sh ends with it for its own refusals before the installer starts (the
    setup lock held by another run, its preflight, a missing prerequisite). So what the
    run wrote to the log decides: a FAILED line is a failed step (even one new in the
    release, which the check never looks at), and without any START or Finished line of
    the installer the steps never ran (a refusal with any exit code, which changed nothing).
    A step in `failing` did not work before the upgrade: it failing again is not the
    release's doing and does not count. `subject`: how the words name the setup run
    (ITS_SETUP, the release's, unless given)."""
    subject = subject or ITS_SETUP
    log_file = Path(log_file)
    if not is_inside(log_file.parent, log_file):
        return f'{subject} did not run: the log {log_file} is a link to a file outside {log_file.parent}'
    written = log_file.stat().st_size if log_file.is_file() else 0
    try:
        code = setup(project, settings, account, log_file)
    except subprocess.TimeoutExpired:
        return f'{subject} ran for more than six hours and was stopped (the log: {log_file})'
    except (OSError, subprocess.SubprocessError) as exc:
        return f'{subject} could not run ({exc}; the log: {log_file})'
    if code == 0:
        return None
    said = log_since(log_file, written)
    failed = FAILED_LINE.findall(said)
    new = [line for line in failed if line[len(installer.LOG_FAILED) :].split(':')[0] not in failing]
    if new or (code == installer.STEP_FAILED and not failed):
        failed_words = listed([technical(line) for line in new], 'plain') if new else f'exit code {code}'
        return f'{subject} ended with a failed step ({failed_words}; the log: {log_file})'
    if code in (installer.WAITING, installer.STEP_FAILED) and FINISHED_LINE.search(said):
        return None
    if not STARTED_LINE.search(said):
        last = next((line.strip() for line in reversed(said.splitlines()) if line.strip()), 'nothing was said')
        terminal = code == NEEDS_TERMINAL or OLD_ARCH_NEW_PACKAGES in last
        return SetupRefused(f'{subject} {REFUSED_WORDS} ({last}; the log: {log_file})', needs_terminal=terminal)
    return f'{subject} stopped (exit code {code}; the log says why: {log_file})'


class SetupRefused(str):
    """setup_problem's answer for a setup that changed nothing: install.sh refused before
    any step ran (a pending restart, the setup lock). `needs_terminal`: only setup run in a
    terminal can clear it, so the update night does not try that release again."""

    def __new__(cls, words, needs_terminal=False):
        refused = super().__new__(cls, words)
        refused.needs_terminal = needs_terminal
        return refused


# The installer's own lines in setup's log (installer.MARKERS), each after a time stamp:
# a step that failed, the end of a run, and any line of a run that began (a step started
# or the end), which install.sh's own refusals never reach. A protocol between releases,
# never reworded or translated: this release reads the log of the release it upgrades to,
# and the way back reads the older release's (setup_progress holds the markers;
# tests/test_installer_log_format.py pins their bytes).
FAILED_LINE = re.compile(r'^\[[^\]\n]*\] (' + installer.LOG_FAILED + '.*)$', re.MULTILINE)
FINISHED_LINE = re.compile(r'^\[[^\]\n]*\] ' + installer.LOG_FINISHED + ' ', re.MULTILINE)
STARTED_LINE = re.compile(
    r'^\[([^\]\n]*)\] (' + installer.LOG_START + '|' + installer.LOG_FINISHED + ' )', re.MULTILINE
)
# How setup_problem's words name the release's setup run, and what they say of one that changed
# nothing: install.sh refused (a pending restart, the setup lock).
ITS_SETUP = 'its setup'
REFUSED_WORDS = 'stopped before any step ran'
REFUSED = f'{ITS_SETUP} {REFUSED_WORDS}'
# install.sh's exit code when only setup run in a terminal can go on (NEKOSERVER_KEEP_SYSTEM:
# Arch's new packages, openSUSE's Python needing a system update). A protocol code.
NEEDS_TERMINAL = 4
# host.py's sentence (ARCH_NEW_PACKAGES) as 2.0.0-rc.13 and earlier end setup with it (exit
# code 2) when Arch needs new packages: the release upgraded to or put back may be one of
# them. A format now: never reworded.
OLD_ARCH_NEW_PACKAGES = (
    'On Arch new packages come only with a full system update, which the dashboard never does. '
    'Run  sudo bash install.sh  in a terminal: it updates the system first.'
)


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
    now (one only waiting for you does not count), the dashboard does not answer with that release, or an installed service still
    runs another one. The optional AI assistant does not count: whatever happens to it
    (its download cut off, too little memory now) must never put the previous release
    back for everything else."""
    now = step_states(config)
    lost = sorted(step for step in set(before) - {ASSISTANT} if now.get(step) not in (DONE, *WAITING_STATES))
    if lost:
        return filled('these steps worked before and do not now: {steps}', steps=listed([technical(s) for s in lost]))
    wanted = release_name(numbers(tag))
    if version_now(wanted) != wanted:
        return f'the dashboard does not answer with {wanted}'
    behind = running_now(wanted)
    if behind:
        return filled(
            'these services do not run {release}: {units}',
            release=wanted,
            units=listed([technical(unit) for unit in behind]),
        )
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
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status', timeout=timeout) as answer:  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected - NekoServer's own dashboard at a fixed http://127.0.0.1 address
            return json.loads(answer.read(4_000_000)).get('version')
    except (OSError, ValueError):
        return None


def services_behind(version, units=UNITS):
    """NekoServer's installed services and timers whose definition names another
    release's files (each release has its own folder: /v<version>/): every backup worker,
    the dashboard and the rest must run `version`. Not the services that finish a monthly
    update: a newer release's finish points them at its runtime before it tries, and they
    stay so when the finish or its upgrade stops."""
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


UNIT_KINDS = ('.service', '.timer', '.socket', '.path')  # as the uninstaller (uninstaller.UNIT_KINDS)
# What starts a service by itself (a folder watch: the streaming sync's .path unit): switched
# off before the services, so none starts one again once it is stopped.
STARTERS = ('.timer', '.socket', '.path')


def restart_pending(root='/'):
    """Why the upgrade can't start: an earlier system update waits for a restart. Setup
    then stops before changing anything (install.sh, exit 3), the new release's and the
    old one's alike, so the upgrade would only fail, then fail to go back. None when none
    waits, or it can't be told."""
    try:
        family = host.current()
    except (host.Unsupported, OSError):
        return None
    if family.reboot_pending(root):
        return 'This server waits for a restart after a Linux update (restart it first)'
    return None


def installed_units(units=None):
    """NekoServer's unit files (`nekoserver-*` services, timers, sockets and folder watches),
    the ones that start a service first: never the copies kept beside them
    (`.before-<time>`), which name an old release and would fail every upgrade's check."""
    found = (p for p in Path(units or UNITS).glob('nekoserver-*') if p.suffix in UNIT_KINDS and p.is_file())
    return sorted(found, key=lambda p: (p.suffix not in STARTERS, p.name))


def stopped_for_good(name, run):
    """`name` switched off and no longer running. A template (`x@.service`) is no unit of its
    own: systemd can't stop it by that name, so it is switched off and its instances
    (`x@<anything>.service`) are stopped instead."""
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
    ones would keep running the newer release's program. Returns (removed, stuck, kept): a
    unit that did not stop keeps its file, so the check after it still sees the newer
    service running and the way back does not pass; one that is not recognisably
    NekoServer's (someone else wrote it meanwhile) is kept, and not touched."""
    run = run or subprocess.run
    removed, stuck, kept = [], [], []
    for unit in installed_units(units):
        if unit.name in before:
            continue
        if not nekoservers(unit):
            kept.append(unit.name)
            continue
        try:
            stopped = stopped_for_good(unit.name, run)
        except (OSError, subprocess.SubprocessError):  # it did not stop within its time
            stopped = False
        if not stopped:
            stuck.append(unit.name)
            continue
        unit.unlink(missing_ok=True)
        removed.append(unit.name)
    if removed:
        run(['systemctl', 'daemon-reload'], capture_output=True, text=True, timeout=120, check=False)
    return removed, stuck, kept


def nekoservers(unit):
    """Whether a unit file is recognisably one NekoServer's setup writes: it runs a release's
    program (names its folder), or its description is NekoServer's or the unit's own name
    (as modules/_schedules.retire recognises them). The Descriptions of every release are
    read here, so they are a format (neko_common.OWN_UNIT_DESCRIPTION)."""
    try:
        text = unit.read_text(errors='replace')
    except OSError:
        return False
    stem = unit.name.rsplit('.', 1)[0]
    described = {f'Description={stem}', f'Description={stem} timer'}
    return bool(RELEASE_IN_PATH.search(text)) or any(
        line.startswith('Description=') and ('NekoServer' in line or line in described) for line in text.splitlines()
    )


KEEP_LOGS = 10


def tidy(work, journal=JOURNAL, keep_logs=KEEP_LOGS):
    """Once an upgrade has finished (its record is gone), its download and the release
    unpacked from it go, with the release's build folder (gigabytes): the release it set up
    keeps its own copy on the SSD (installer/releases). Only the newest logs stay. Nothing
    else in the folder is touched, and nothing while an upgrade is unfinished."""
    if Path(journal).exists() or not Path(work).is_dir():
        return []
    removed = drop_downloads(work)
    logs = sorted(
        (p for p in Path(work).glob('*.log') if p.is_file() and not p.is_symlink()), key=lambda p: p.stat().st_mtime
    )
    for old in logs[:-keep_logs] if keep_logs else logs:
        old.unlink()
        removed.append(old.name)
    return removed


def drop_downloads(work):
    """The downloaded releases in `work` (installer/upgrades) removed, with what was unpacked
    and built from them; nothing else there is touched. Returns their names."""
    if not Path(work).is_dir():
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
    return removed


def units_before(saved, units=None):
    """The units that were there before the upgrade: the list its record holds. A record
    without one (a damaged file) counts every installed unit, so nothing is removed."""
    if isinstance(saved.get('units'), list):
        return set(saved['units'])
    return {u.name for u in installed_units(units)}


def upgrade(tag, settings, out=print, **more):
    """The whole upgrade (see the top of this file), holding the operation lock from start
    to end, so a drive move started meanwhile (from a terminal too) waits. Returns 0 when
    the server runs the new release, 1 when it was put back on this one, 2 when it needs
    you (its record stays) or when nothing was changed (refused, or the download failed)."""
    held = hold_operation(OPERATION_LOCK)
    if held is None:
        out(OPERATION_BUSY + '; the upgrade did not start, nothing was changed. Try again later.')
        return 2
    with held:
        work = upgrades_folder(settings)
        code = upgrade_held(tag, settings, out, **more)
        tidy_after(work, more.get('journal', JOURNAL), out)
        return code


def upgrades_folder(settings):
    """This server's upgrade folder, read from the settings before the work starts (None
    when they can't be read). It is read at the start because at the end the settings may
    be gone: putting the previous release back removes the copy of the newer one on the
    SSD, and with it the settings file `upgrade.py resume` was run with. Read too late, the
    download and the build folder (gigabytes) would stay in installer/upgrades."""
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
    """Why the SSD has too little room for an upgrade, or None. Checked first because a
    nearly full SSD would fail the build part-way, run the old setup on a full SSD, and
    leave the download and the build on it when the way back did not pass."""
    try:
        left = free if free is not None else shutil.disk_usage(ssd(config)).free
    except OSError:
        return None
    if left >= UPGRADE_ROOM:
        return None
    return (
        f'The apps drive has {left / 1000**3:.1f} GB free, and an upgrade needs about {UPGRADE_ROOM // 1000**3} GB '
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
    refused = refusal_before_start(tag, config, lock, journal, recovery)
    if refused:
        out(refused)
        return 2
    work = ssd(config) / UPGRADES
    previous = kept_release(config, ssd(config) / RELEASES / ('v' + VERSION))
    if not (previous / 'install.sh').is_file():
        out(
            f'This release\'s files are not kept on the apps drive ({previous}), so there would be no way back. '
            'Nothing was changed. Run  sudo bash install.sh  first, then start the upgrade again'
        )
        return 2
    downloaded = None
    # Asked of the monthly record itself: asking nothing_at_work again and comparing its
    # words skipped the finish (and went on with the upgrade over the unfinished update)
    # whenever something else, a lock taken meanwhile, came first in its answer.
    if Path(MAINTENANCE_JOURNAL).exists():
        out(f'An app update stopped half way. {tag} finishes it first (this can take a while)...')
        downloaded, problem = finish_monthly_update(tag, work, upgrade_log(work, tag), get, run=finish_run)
        if problem:
            out(problem + '; the upgrade did not start. Try again later.')
            return 2
        out('The app update is finished. The upgrade goes on.')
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
        containers=back_blockers.names_now(),
    )
    if not downloaded:
        out(f'Downloading NekoServer {tag}...')
    try:
        project = downloaded or download(tag, work, get)
    except DOWNLOAD_ERRORS as exc:
        # A download cut off part-way (a short archive, a connection closed early) is one
        # of these too: the record goes, and app updates and the monthly check go on.
        journal.unlink(missing_ok=True)
        out(f'{download_words(exc, tag, work)}; this server stays on {VERSION}')
        return 2
    # Not "it builds the background program": since 1.2.8 it is mostly the release's
    # ready-built one, taken in seconds (seen on a real server: 2 minutes 41 in all).
    out(f'Installing {tag} (a few minutes; longer when the background program is compiled). The log: {log_file}')
    record('installing', journal, project=str(project))
    problem = setup_problem(setup, project, settings, account, log_file, failing)
    if isinstance(problem, SetupRefused):
        # Nothing was set up, so the older setup is not run (it would be refused the same way).
        journal.unlink(missing_ok=True)
        out(refused_words(tag, problem, downloaded))
        return 2
    if problem is None:
        record('verifying', journal)
        out(f'Checking that the server works with {tag}...')
        problem = checked(check or (lambda: verify(config, tag, before)))
    if problem is None:
        journal.unlink(missing_ok=True)
        out(f'NekoServer {tag} is installed and checked')
        out(
            f'The folder you installed NekoServer from still has the old release. Before you run setup by hand again: in a '
            f'folder made with git clone, run  git fetch --tags && git checkout {tag}. If you used {INSTALL_FILE}, download '
            f'the new one from {PAGE}/tag/{tag} and run  bash {INSTALL_FILE}.'
        )
        return 0
    record('failed', journal, problem=problem)
    out(f'The upgrade to {tag} did not pass: {without_stop(problem)}. Going back to {VERSION}...')
    return go_back(previous, settings, account, log_file, out, setup, journal, before)


# An upgrade whose setup changed nothing (SetupRefused), and one only setup run in a
# terminal can clear (Arch's new packages, openSUSE's Python): said with the command.
NOT_STARTED = 'The upgrade to {tag} did not start: {problem}. Nothing was changed; this server stays on {version}'
NOT_STARTED_AFTER_MONTHLY = (
    'The upgrade to {tag} did not start: {problem}. {tag} finished the app update that had stopped half way, and nothing else was '
    'changed; this server stays on {version}'
)
TERMINAL_FIRST = (
    'The upgrade to {tag} needs setup run in a terminal first. Nothing was changed; this server stays on {version}. '
    'On the server, run  sudo bash install.sh  in a terminal, then start the upgrade again. What setup said: '
    '{problem}'
)
TERMINAL_FIRST_AFTER_MONTHLY = (
    'The upgrade to {tag} needs setup run in a terminal first. {tag} finished the app update that had stopped half way, and nothing else '
    'was changed; this server stays on {version}. On the server, run  sudo bash install.sh  in a terminal, then '
    'start the upgrade again. What setup said: {problem}'
)


def refused_words(tag, problem, downloaded):
    """What the upgrade says when its setup changed nothing (a SetupRefused `problem`); a
    Fact of NEEDS_TERMINAL when only setup run in a terminal can clear it. `downloaded`:
    the release finished an unfinished monthly update first."""
    if problem.needs_terminal:
        words = TERMINAL_FIRST_AFTER_MONTHLY if downloaded else TERMINAL_FIRST
        return Fact(Fact.NEEDS_TERMINAL, filled(words, tag=tag, problem=without_stop(problem), version=VERSION))
    words = NOT_STARTED_AFTER_MONTHLY if downloaded else NOT_STARTED
    return filled(words, tag=tag, problem=without_stop(problem), version=VERSION)


def refusal_before_start(tag, config, lock, journal, recovery):
    """Why the upgrade to `tag` does not start (an older release, too little room on the
    SSD, other work going on), or None."""
    if not numbers(tag) or numbers(tag) <= numbers(VERSION):
        return f'{tag} is not newer than this release ({VERSION}); nothing was changed'
    short = room_short(config)
    if short:
        return short
    # The update night lets go of the backups' lock only once this run holds the operation
    # lock (maintenance.rs start_release), and a backup that takes it after that gives way
    # to the upgrade: so that lock held is looked at again for up to a minute.
    waited = 0
    while (found := work_at_hand(lock=lock, journal=journal, recovery=recovery, monthly=False)) and found[
        0
    ] == SHARED_LOCK:
        if waited >= 60:
            break
        time.sleep(5)
        waited += 5
    busy = (found[1] if found else None) or restart_pending()
    if busy:
        return filled(BUSY_NOW, busy=busy)
    return None


# Other work keeps the upgrade from starting (work_at_hand's words, or a pending restart).
BUSY_NOW = '{busy}. The upgrade did not start, and nothing was changed. Try again when it is done.'


# What a download, an archive or a check over the network can raise when it fails part-way.
DOWNLOAD_ERRORS = (RuntimeError, OSError, tarfile.TarError, EOFError, ValueError, http.client.HTTPException)
# Said when the release did not fit on the SSD, where it is downloaded and unpacked.
NO_ROOM = (
    'The apps drive is full, so the download of {tag} did not fit in {work} (the release and its unpacked files '
    'take a few hundred MB); nothing was changed. Make room on the apps drive, then start the upgrade again'
)


def download_words(exc, tag, work):
    """What to say of a download that failed. A full SSD is named with what to do, not
    as Python's own "[Errno 28] No space left on device", which says neither."""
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


# How often the previous release's setup is run to put it back: once, and once more after
# what is known to get in its way is cleared (back_blockers.py). Counted in the upgrade's
# record before each try, so a restart in the middle never starts the count again.
BACK_ATTEMPTS = 2
WHY_KEPT = 600  # characters of a try's reason kept in the record, which the dashboard reads whole


@dataclass(frozen=True)
class WayBack:
    """What putting the previous release back needs, the same for every try."""

    previous: Path
    settings: Path
    account: str | None
    log_file: Path
    config: dict
    before: tuple
    journal: Path
    setup: object  # run_setup, or a test's own
    check: object  # verify for the previous release, or a test's own
    out: object

    def passes(self):
        """None when the server runs the previous release whole; else why it does not."""
        return checked(self.check or (lambda: verify(self.config, self.previous.name, self.before)))


def attempts_of(saved):
    """The tries to put the previous release back that the record `saved` holds: each with
    its number and time, what was cleared before it, and why it failed (none yet: cut off)."""
    rows = (saved or {}).get('attempts')
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def go_back(previous, settings, account, log_file, out=print, setup=run_setup, journal=JOURNAL, before=(), check=None):
    """The previous release's setup again, from its copy on the SSD, then the same check
    as after an upgrade: every step that worked before works again, and the dashboard and
    every service run that release. Only then is the upgrade's record removed. A try that
    fails is followed by another, up to BACK_ATTEMPTS in all; then the record stays, and
    nothing else (app updates, the monthly check) starts until you have finished it."""
    config = json.loads(settings_path(settings).read_text())
    way = WayBack(previous, settings, account, log_file, config, tuple(before), journal, setup, check, out)
    used = len(attempts_of(read(journal)))
    for number in range(used + 1, BACK_ATTEMPTS + 1):
        code = try_back(way, number)
        if code is not None:
            return code
    # Every try was used before this run (a restart since): a slow server may have become
    # ready after the last one, so it is looked at again, and nothing is set up.
    if used >= BACK_ATTEMPTS and way.passes() is None:
        return went_back(way)
    return gave_up(way)


def try_back(way, number):
    """One try, in the record from before it starts: the exit code when it ended the way
    back (done, or waiting for a restart or for you), None when it failed."""
    earlier = attempts_of(read(way.journal))
    row = {'number': number, 'at': time.time()}
    saved = record('going_back', way.journal, attempts=[*earlier, row])
    if number > 1:
        way.out(filled(TRY_AGAIN, release=way.previous.name, number=number, tries=BACK_ATTEMPTS))
        row['cleared'] = clear_blockers(way, saved)
        saved = record('going_back', way.journal, attempts=[*earlier, row])
    stuck = switch_off_newer(way, saved)
    if stuck and number == BACK_ATTEMPTS:
        return waits(way, earlier, stuck_words(way, stuck))
    problem = (
        filled(STILL_RUNNING, units=listed([technical(unit) for unit in stuck])) if stuck else set_up_again(way, saved)
    )
    if isinstance(problem, SetupRefused) and restart_pending():
        # A system update during the upgrade owes a restart, and every setup refuses until
        # then: the resume service finishes the way back as the computer starts.
        return waits(way, earlier, RESTART_FIRST.format(release=way.previous.name))
    if problem is None:
        return went_back(way, number)
    row['problem'] = str(problem)[:WHY_KEPT]
    record('going_back', way.journal, attempts=[*earlier, row])
    way.out(
        filled(TRY_FAILED, release=way.previous.name, number=number, tries=BACK_ATTEMPTS, why=without_stop(problem))
    )
    return None


TRY_AGAIN = 'Going back to {release}, try {number} of {tries}: clearing what may be in the way first...'
TRY_FAILED = 'Going back to {release} did not pass (try {number} of {tries}): {why}'
STILL_RUNNING = 'these services of the newer release did not stop: {units}'
PROGRAM_NOT_BACK = "the newer release's program could not be given its own name back ({reason})"
DOWNLOAD_REMOVED = 'The apps drive was nearly full, so the downloaded files of the newer release were deleted'


def clear_blockers(way, saved):
    """What may have kept the last try from passing, cleared: back_blockers.py's, and the
    newer release's download and build when the apps drive is nearly full. What was done,
    in words, said and for the record."""
    done = back_blockers.clear(saved.get('containers'))
    try:
        if room_short(way.config) and drop_downloads(ssd(way.config) / UPGRADES):
            done.append(DOWNLOAD_REMOVED)
    except OSError as exc:
        way.out(f'The download of the newer release could not be deleted ({exc})')
    for line in done:
        way.out(line)
    return done


def switch_off_newer(way, saved):
    """The services the newer release added, switched off and removed (added_units), and
    noted in the record; returns those that did not stop. The older setup never runs beside
    a newer release's service still at work."""
    removed, stuck, kept = added_units(units_before(saved))
    record('going_back', way.journal, removed=sorted({*saved.get('removed', ()), *removed}))
    for name in removed:
        way.out(f'Removed {name}: the newer release added it')
    for name in kept:
        way.out(f'Kept {name}: it was added during the upgrade, but not by NekoServer, so it was not touched')
    return stuck


def set_up_again(way, saved):
    """The previous release's setup, then its check: why it did not pass, or None. An error
    on the way is a try that failed, so the next one follows and the end is always said."""
    try:
        show_hidden(ssd(way.config) / 'installer/runtime')
    except (OSError, RuntimeError) as exc:
        return filled(PROGRAM_NOT_BACK, reason=str(exc))
    # A step the previous release had not finished before the upgrade (failed, waiting for
    # you, or cut off) failing again is not the way back's doing.
    unfinished = {*saved.get('unfinished', ()), *saved.get('failing', ())}
    problem = setup_problem(way.setup, way.previous, way.settings, way.account, way.log_file, unfinished)
    return way.passes() if problem is None else problem


def waits(way, earlier, words):
    """The way back waits for a restart or for you ("back_waits"), and `upgrade.py resume`
    (at the next start) goes on with it. The try that has to wait did not run the older
    setup, so it does not count: the record keeps the `earlier` ones only."""
    record('back_waits', way.journal, attempts=earlier)
    way.out(words)
    return 2


def stuck_words(way, stuck):
    return filled(
        'Going back to {release} stopped before its setup ran: these services of the newer release did not '
        'stop: {units}. Stop them ({command}), then run  {resume}  to finish going back. '
        'App updates and the monthly check wait until then.',
        release=way.previous.name,
        units=listed([technical(unit) for unit in stuck]),
        command=technical('sudo systemctl stop ' + ' '.join(stuck)),
        resume=technical(f'sudo python3 {way.previous}/upgrade.py resume'),
    )


RESTART_FIRST = (
    'Going back to {release} needs a restart first: a Linux update asked for one. Restart this '
    'server. Going back then finishes by itself as it starts. App updates and the monthly check wait '
    'until then.'
)


def went_back(way, number=1):
    """The previous release runs and passed its check: the record goes, and it is said."""
    saved = read(way.journal) or {}
    way.journal.unlink(missing_ok=True)
    # The last line said is the report's reason, the one the dashboard shows until an
    # upgrade succeeds: what to do and when it goes away come first (the report keeps
    # 300 characters), then why the upgrade did not go in.
    if number > 1:
        way.out(filled('Going back worked on try {number}', number=number))
    to = saved.get('to') or 'the newer release'
    why = f'did not pass: {saved["problem"]}' if saved.get('problem') else 'was cut off before it was checked'
    way.out(
        f'The upgrade to {to} was not installed: this server went back to {way.previous.name.lstrip("v")} and passed '
        "its check. Try the upgrade again when you're ready; this note goes away once one succeeds. "
        f'The upgrade {why}'
    )
    return 1


def gave_up(way):
    """Every try failed: the record stays ("back_failed"), and it says what to do. Said
    apart from a way back cut off or waiting: this one ended, and a person who then sets a
    release up by hand may close the record at the next start (settled)."""
    saved = record('back_failed', way.journal)
    tries = attempts_of(saved)
    why = tries[-1].get('problem') if tries else None
    way.out(
        counted(
            len(tries),
            BOTH_FAILED,
            to=technical(saved.get('to') or 'the newer release'),
            release=way.previous.name,
            command=technical(f'sudo bash {way.previous}/install.sh'),
            why=without_stop(why or 'the last try was cut off when the server stopped'),
            log=technical(str(way.log_file)),
        )
    )
    return 2


# Said when the way back failed too, and NekoServer tries no more. The command names setup by
# its full path: only root can open the folder it is in, so an ordinary account cannot go
# there first. The report keeps 300 characters: what happened, what goes on and the command
# come before the reason.
BOTH_FAILED = {
    'one': (
        'The upgrade to {to} failed. Going back to {release} was tried {count} time and failed too. App updates and the '
        'monthly check are paused. On the server, run  {command}  (it carries on where it stopped). The Apps page of '
        'the dashboard shows which apps run now. Why: {why}. The log: {log}'
    ),
    'other': (
        'The upgrade to {to} failed. Going back to {release} was tried {count} times and failed too. App updates and the '
        'monthly check are paused. On the server, run  {command}  (it carries on where it stopped). The Apps page of '
        'the dashboard shows which apps run now. Why: {why}. The log: {log}'
    ),
}


# The upgrade tool of a 1.2 release moves the newer release's runtime copy to a hidden
# name, with a link at its own name, while its way back runs the older setup. A way back
# cut off then leaves both behind, and every later setup of that release would refuse the
# link ("Refusing symlink path"); show_hidden puts the copy back.
HIDDEN = '.going-back'  # the end of a hidden runtime copy's name


def show_hidden(home):
    """Give each hidden runtime copy in `home` (installer/runtime) its own name back: the
    link at that name goes, the folder moves back."""
    found = [p for p in home.glob('.v*' + HIDDEN) if p.is_dir() and not p.is_symlink()] if home.is_dir() else []
    for aside in found:
        folder = aside.with_name(aside.name[1 : -len(HIDDEN)])
        if folder.is_symlink():
            folder.unlink()
        if not folder.exists():
            aside.rename(folder)


def resume(settings, out=print, setup=run_setup, journal=JOURNAL):
    """At boot: an upgrade that was cut off. One cut off before its setup began changed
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
    phase = saved.get('phase')
    config = None if phase == 'downloading' else json.loads(settings_path(settings).read_text())
    # Cut off while install.sh still fetched or compiled the background program: no step
    # was recorded since the record said "installing", so nothing was set up, as when it
    # was cut off while it downloaded, and the older setup is not run again.
    try:
        began = phase != 'installing' or (ssd(config) / STEPS).stat().st_mtime >= float(saved.get('at'))
    except (OSError, TypeError, ValueError, KeyError, RuntimeError):
        began = True
    if phase == 'downloading' or not began:
        journal.unlink(missing_ok=True)
        out(
            f'The upgrade to {saved.get("to") or "a newer release"} was cut off before its setup began; nothing had '
            f'changed and this server still runs {VERSION}. Start the upgrade again from the Updates page'
        )
        # 2, not 0: nothing was upgraded, so the report says "partial", not "pass", and the
        # dashboard never shows a cut-off upgrade as a success. Nothing changed either, so
        # the update night tries that release again.
        return 2
    if settled(config, out, journal, saved=saved):
        return 0
    previous = kept_release(config, saved.get('previous', ''))
    if len(attempts_of(saved)) < BACK_ATTEMPTS:
        out(filled('An upgrade was cut off before it was checked. Going back to {release}...', release=previous.name))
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
    That is so when a person ran setup themself after an upgrade that did not finish:
    without this, the next start would put the older release back over their install.
    `by_hand` (a person's setup run just ended): the release the server had before counts
    too, which is what a failed way back asks for. Says so and returns True; otherwise
    changes nothing. A runtime copy a 1.2 release's way back hid gets its own name back
    with the record (show_hidden), also when that way back was cut off early (a power
    cut, `systemctl stop`)."""
    saved = saved or read(journal)
    if saved is None or saved.get('phase') == 'downloading':
        return False
    wanted, here = numbers(str(saved.get('to') or '')), numbers(VERSION)
    back = by_hand and here == numbers(Path(str(saved.get('previous') or '')).name)
    if not wanted or not (here >= wanted or back):
        return False
    gone = [name for name in saved.get('removed') or () if not (Path(UNITS) / str(name)).is_file()]
    if not by_hand and (saved.get('phase') in ('going_back', 'back_waits') or gone):
        # The way back had begun, or ended without passing after it removed the newer
        # release's services (added_units): the newer release could pass its check with
        # those services gone, so the way back is finished instead. Set up again by hand,
        # the newer release has them back.
        return False
    if (
        not by_hand
        and saved.get('phase') != 'verifying'
        and set(steps_unfinished(config)) - set(saved.get('failing', ()))
    ):
        # At a start, the release running this may be the failed one itself: the way back
        # cut off (a power cut) before the older setup rewrote the resume service. A step
        # new in it that failed is not among those checked, so the check alone could pass
        # a release that failed. A person's setup that ended whole leaves no such step; one
        # that did not finish is put back like the upgrade. A step that did not work
        # before the upgrade does not count. Cut off while it was checked,
        # setup had ended whole: a step that failed then failed before the upgrade too, and
        # the check decides.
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
    record would stay until the next start, and app updates and the monthly check wait.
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
    row = {
        'job': 'upgrade',
        'unit': RESUME_UNIT,
        'tag': saved['to'],
        'started_at': time.time(),
        'finished_at': time.time(),
    }
    if numbers(VERSION) >= numbers(str(saved['to'])):
        row.update(status='pass', last_success=row['finished_at'])
    else:
        # A try cut off before its setup began installed nothing of it, so the update night
        # still tries that release (updates.rs put_back).
        row.update(
            status='partial',
            missing=said[-1:],
            last_partial=row['finished_at'],
            last_success=None,
            nothing_changed=not setup_began(config, saved),
        )
    keep_report(ssd(config) / REPORT, row)
    forget_failure()
    return True


def forget_failure():
    """The resume service's failure at an earlier start is over: the dashboard reads the
    service's last result too, and would go on saying the upgrade failed until a restart."""
    argv = ['systemctl', 'reset-failed', RESUME_UNIT + '.service']
    subprocess.run(argv, capture_output=True, timeout=30, check=False)


def setup_began(config, saved):
    """After a person's setup run: whether the upgrade in the record `saved` got as far as
    its setup's steps. One cut off while install.sh still fetched or compiled the
    background program wrote no START line to the upgrade's log since the record said
    "installing" (or no log at all), so nothing was set up. resume_held asks the steps'
    state file instead, which the installer saves at once, but a person's setup has
    rewritten it since; the log, which only the upgrade writes, still tells."""
    if saved.get('phase') != 'installing':
        return True
    try:
        log = upgrade_log(ssd(config) / UPGRADES, saved.get('to'))
        said = log.read_text(errors='replace') if log.exists() else ''
        since = int(float(saved['at']))
        return any(dt.datetime.fromisoformat(stamp).timestamp() >= since for stamp, _ in STARTED_LINE.findall(said))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError):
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
    release again; one put back, or refused until setup runs in a terminal, it does not,
    and every later report of that release says so ("put_back_before"). The reason is the
    last thing the upgrade said. The report is written only to the SSD when it is mounted,
    and a report that can't be written never stops the upgrade."""
    path = ssd(config) / REPORT
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = {}
    # Another upgrade at work (its record names another release): this start is refused
    # by the lock, and must not write its report over the running upgrade's, or the
    # dashboard would call the running one failed.
    at_work = read(journal) if journal.exists() else None
    # The release it tried: the update night does not try one that was put back again
    # (updates.rs release_due), only the Upgrade button does. A resume names it in the record.
    tag = unit.split('@', 1)[1] if '@' in unit else (at_work or {}).get('to')
    if at_work and tag and str(at_work.get('to') or '') != tag:
        return work(out)
    said = []

    def told(line):
        # A Fact stays one: ended_report reads it.
        said.append(line if isinstance(line, str) else str(line))
        out(line)

    if not isinstance(old, dict):
        old = {}
    row = {
        'job': 'upgrade',
        'unit': unit,
        'tag': tag,
        'status': 'running',
        'started_at': now(),
        'finished_at': None,
        'last_success': old.get('last_success'),
        # An earlier try at this release was put back: a refusal of it afterwards, or a
        # retry cut off by a restart, shows its own reason, and the update night still
        # leaves it (updates.rs put_back).
        'put_back_before': old.get('tag') == tag
        and (
            old.get('put_back_before') is True
            or old.get('status') in ('partial', 'fail')
            and not old.get('nothing_changed')
        ),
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
        row = ended_report(row, code, last, journal)
        keep_report(path, row)
    return code


def ended_report(row, code, last, journal):
    """The report of the upgrade that ended with `code`, `last` the last thing it said
    (a Fact of NEEDS_TERMINAL when only setup run in a terminal can go on)."""
    if code == 0:
        row.update(status='pass', last_success=row['finished_at'])
    elif code == 2 and journal.exists():
        row.update(status='fail', reason=last)
    else:
        # A refusal that only a run in a terminal can clear (Arch's new packages) is no
        # refusal the update night tries again: it would be refused the same way each time.
        retried = code == 2 and getattr(last, 'kind', None) != Fact.NEEDS_TERMINAL
        row.update(status='partial', missing=[last], last_partial=row['finished_at'], nothing_changed=retried)
    return row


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
    them, brought up to date and said."""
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
        code = reported(config, RESUME_UNIT, lambda out: resume(args.config, out))
    else:
        recovery = ssd(config) / 'installer/recovery.lock'
        unit = 'nekoserver-upgrade@' + args.tag
        code = reported(config, unit, lambda out: upgrade(args.tag, args.config, out, recovery=recovery))
    look_for_app_updates(code)
    return service_code(code)


def look_for_app_updates(code, start=start_aside):
    """After an upgrade that passed, the daily update check once, now: the Updates page lists the
    apps the last check found, so an app the release brought would be missing there for up to a
    day. The upgrade has ended and its report is written, so the check changes neither."""
    if code == 0:
        start(UPDATE_CHECK)


def service_code(code, journal=JOURNAL):
    """What the upgrade's service ends with: a failure only when the upgrade needs you (its
    record is still there, the report says "fail"). Put back, or nothing changed, is said
    in the report ("partial") and ends with 0, so the dashboard shows what happened rather
    than "Its service could not run (exit 1)"."""
    return code if code and journal.exists() else 0


if __name__ == '__main__':
    sys.exit(main())
