"""Shared local filesystem safety; standard library only."""

import contextlib
import ctypes
import errno
import functools
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from translatable import as_given, counted, filled, listed, size_words, technical

# What a setup step says when it is run without administrator rights.
NEEDS_ROOT = 'This part of setup needs administrator rights. Run  sudo bash install.sh .'


NEEDS_CURL = (
    'The program curl, which sends messages to services outside your home, is not installed, so this is not set up. Install '
    "curl and ca-certificates with your Linux's package manager, then run setup again."
)


def command_failed(argv, said):
    """The words for a command a setup step needs and that did not work: its name and first
    word only (the rest may hold private values), and its own words last."""
    return filled(
        'A command setup needs did not work: {command}. Run setup again. If this comes back, a helper needs what '
        '{program} said: {said}',
        command=technical(' '.join(str(word) for word in argv[:2] if not str(word).startswith('-'))),
        program=technical(argv[0]),
        said=technical(said or 'nothing'),
    )


VERSION = '2.0.0-rc.17'

# "Europe/London", and the one-word zones zoneinfo also ships ("Japan", "CET", "UTC").
TIMEZONE_PATTERN = re.compile(r'[A-Za-z_][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)*')
ZONEINFO = Path('/usr/share/zoneinfo')
ETC_TIMEZONE = Path('/etc/timezone')


def adopt_doas_user(environ=os.environ):
    """doas (sudo's stand-in on some PCs) names the account that started it in DOAS_USER
    alone; NekoServer reads SUDO_USER (and SUDO_UID, SUDO_GID) to know whose account the
    server is for. Copied over here, once, as install.sh does, so a tool started with doas
    itself (doas python3 migrate.py) sees the same account."""
    import pwd

    name = environ.get('DOAS_USER')
    if not name or (environ.get('SUDO_USER') or name) != name:
        return
    environ['SUDO_USER'] = name
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        return
    environ.setdefault('SUDO_UID', str(entry.pw_uid))
    environ.setdefault('SUDO_GID', str(entry.pw_gid))


adopt_doas_user()


def readable_output():
    """Text the terminal's character set has no room for (a dash, or a file name in another
    script, on a Latin-1 locale) is shown as "?" instead of stopping the tool with a codec
    error."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')


HANGUPS = (signal.SIGHUP, signal.SIGTERM)


def stop_on_hangup():
    """A closed terminal or SSH connection (SIGHUP), or a `kill` or the system shutting
    down (SIGTERM), stops a tool as Ctrl+C does, so the cleanup in its finally blocks
    still runs: the start protection lifted (host.py), a drive mounted for a measurement
    unmounted again and the terminal's echo switched back on (setup's steps), Immich
    started again after a snapshot (recover.py). Left to Python, either signal ends the
    tool on the spot and none of that happens.
    Only the first one: a second does not cut that cleanup short. Returns the handlers
    there were before."""
    stopping = []

    def stop(number, frame):
        if not stopping:
            stopping.append(number)
            raise KeyboardInterrupt

    return {number: signal.signal(number, stop) for number in HANGUPS}


@contextlib.contextmanager
def stopping_on_hangup():
    """stop_on_hangup for the length of a block; the handlers there were come back after
    it. Only Python's main thread may set them: from any other, nothing changes."""
    before = stop_on_hangup() if threading.current_thread() is threading.main_thread() else {}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def local_timezone(localtime='/etc/localtime', etc_timezone=ETC_TIMEZONE, zoneinfo=ZONEINFO):
    """This PC's timezone: from the /etc/localtime link, else /etc/timezone (Debian and
    Ubuntu keep it there, and cloud images often copy the file instead of linking it),
    else None."""
    try:
        link = os.readlink(localtime)
        if 'zoneinfo/' in link:
            return link.split('zoneinfo/', 1)[1]
    except OSError:
        pass
    try:
        name = Path(etc_timezone).read_text().strip()
    except OSError:
        return None
    return name if name and TIMEZONE_PATTERN.fullmatch(name) and (Path(zoneinfo) / name).is_file() else None


def chosen_timezone(config):
    """The zone the settings name (``timezone``, or the legacy ``media.timezone`` and
    ``maintenance.timezone``), None when they leave it to this PC (``"auto"``, or none)."""
    value = config.get('timezone')
    if value == 'auto':
        return None
    for section in ('media', 'maintenance'):
        if value is None:
            group = config.get(section, {})
            value = group.get('timezone') if isinstance(group, dict) else None
    return value


def host_timezone(config):
    """IANA zone used for container TZ and systemd timer schedules.

    Order: top-level ``timezone``, the legacy ``media.timezone`` and
    ``maintenance.timezone`` keys, then the host's /etc/localtime, then UTC.
    ``"auto"`` (the default in a new config) means "use this PC's timezone".
    """
    value = chosen_timezone(config)
    if value is None:
        value = local_timezone()
    if value is None:
        # Not knowable: night-time jobs then run at UTC times (the setup log says so).
        value = 'UTC'
    if not isinstance(value, str) or not TIMEZONE_PATTERN.fullmatch(value):
        raise RuntimeError(
            '"timezone" in my-config.json must be a time zone such as Europe/London, or "auto". Setup stops until it is fixed.'
        )
    if ZONEINFO.is_dir() and not (ZONEINFO / value).is_file():
        raise RuntimeError(unknown_zone(value))
    return value


UNKNOWN_ZONE = (
    '"timezone" in my-config.json is {value}, which is not a time zone this server knows. Setup stops until it is fixed. Write '
    'it as in the full list (timedatectl list-timezones), such as Europe/London, or "auto" for the server\'s own.'
)
UNKNOWN_ZONE_MEANT = (
    '"timezone" in my-config.json is {value}, which is not a time zone this server knows. Did you mean {meant}? Setup stops '
    'until it is fixed. Write it as in the full list (timedatectl list-timezones), or "auto" for the server\'s own.'
)


def unknown_zone(value):
    """Why a time zone name was refused, with the one most likely meant: a typo or the wrong
    capitals ("Europe/Londn", "europe/london") were "not installed", which sent a person
    looking for something to install."""
    import difflib
    import zoneinfo

    known = sorted(zoneinfo.available_timezones())
    meant = next((zone for zone in known if zone.lower() == value.lower()), None)
    meant = meant or next(iter(difflib.get_close_matches(value, known, n=1, cutoff=0.8)), None)
    return filled(UNKNOWN_ZONE_MEANT if meant else UNKNOWN_ZONE, value=technical(value), meant=technical(meant))


# The facts setup shares with the runtime (runtime/src/shared.json, built into it): one
# copy, so the two can never disagree.
SHARED = json.loads((Path(__file__).resolve().parent / 'runtime/src/shared.json').read_text())

# The one name of each backup, check and update, by the id of its report (reports/jobs).
JOB_NAMES = {job: name for job, name in SHARED['job_names'].items() if job != '_about'}

# A release's number as the code and its folders name it: 2.0.0, or a numbered pre-release
# from 2.0.0 on, 2.0.0-beta.2 or 2.0.0-rc.1 (shared.json "release_number"; a tag adds "v").
RELEASE_NUMBER = SHARED['release_number']
PRE_RELEASE_STAGES = {'beta': 0, 'rc': 1}  # then the release itself


def nest_slots(drive):
    """Family Nest's slots mounted under shared.json's nest.mounts from disk images in
    nest.images on the drive at `drive`: they keep that drive busy."""
    slots = Path(SHARED['nest']['mounts'])
    if not (Path(drive) / SHARED['nest']['images']).is_dir() or not slots.is_dir():
        return []
    return [str(slot) for slot in sorted(slots.iterdir()) if os.path.ismount(slot)]


def release_rank(text):
    """(2, 0, 0, 0, 2) from "2.0.0-beta.2" or "v2.0.0-beta.2": the numbers, the stage
    (0 a beta, 1 a release candidate, 2 the release itself) and the pre-release's own
    number. Ranks sort as SemVer does: 2.0.0-beta.1 < 2.0.0-beta.2 < 2.0.0-rc.1 < 2.0.0.
    None for anything else."""
    match = re.fullmatch('v?' + RELEASE_NUMBER, str(text))
    if not match:
        return None
    major, minor, patch, stage, number = match.groups()
    return int(major), int(minor), int(patch), PRE_RELEASE_STAGES.get(stage, 2), int(number or 0)


def tag_rank(text):
    """A release's rank from its tag or number: "v2.0.0-beta.2", "1.0.0". The tags of the
    betas before 2.0.0 ("v0.46.1-beta", "v0.43.0Beta") rank as the release of their
    numbers. None for anything else (a typo is no release)."""
    found = release_rank(text)
    match = None if found else re.fullmatch(SHARED['release_tag'], str(text))
    if found or not match:
        return found
    numbers = tuple(int(n) for n in match.groups()[:3])
    # From 2.0.0 every beta is numbered: an unnumbered or mistyped beta tag there
    # ("v2.0.0-Beta.3") ranks before every numbered one, never as the release itself
    # (which would offer it as 2.0.0, above every beta and release candidate).
    if match.group(4) and numbers >= (2, 0, 0):
        return numbers + (0, 0)
    return numbers + (2, 0)


def release_name(rank):
    """ "2.0.0-beta.2" from (2, 0, 0, 0, 2): release_rank the other way. Numbers alone,
    (1, 2, 3), are that release."""
    major, minor, patch, stage, number = (*rank, 2, 0)[:5]
    stages = {n: name for name, n in PRE_RELEASE_STAGES.items()}
    return f'{major}.{minor}.{patch}' + (f'-{stages[stage]}.{number}' if stage in stages else '')


# A release's own folder in a path, with its number in the one group: /v1.1.0/, /v2.0.0-rc.2/.
RELEASE_IN_PATH = re.compile(r'/v(\d{1,6}\.\d{1,6}\.\d{1,6}(?:-(?:beta|rc)\.\d{1,6})?)/')
# Every app NekoServer can install: {id: (name, what it's for, local port)}. The one
# list the installer, checks, dashboard and runtime take names and ports from.
APPS = {app['id']: (app['name'], app['role'], app['port']) for app in SHARED['apps']}
MEDIA_APPS = tuple(app['id'] for app in SHARED['apps'] if app['media'])


def app_named(app):
    """An app's own name ("Immich") for its id, or the id of one NekoServer does not list."""
    return APPS[app][0] if app in APPS else app


def app_port(app):
    return APPS[app][2]


def app_ports(apps):
    """{app: local port} for the named apps."""
    return {app: app_port(app) for app in apps}


# Local ports already taken: every app, Immich's restore test (2284), the private
# Tailscale addresses (8442-8448) and the download VPN's control server (shared.json
# "download_vpn" "control_port"). The dashboard (8787 by default) must avoid them all.
APP_PORTS = frozenset(
    {*(port for _, _, port in APPS.values()), 2284, *range(8442, 8449), SHARED['download_vpn']['control_port']}
)
DASHBOARD_DEFAULT_PORT = 8787
# The optional AI assistant (modules/assistant.py, ASSISTANT.md): Ollama, on this PC
# only (127.0.0.1), asked by the dashboard's Ask Neko page. Its port is not in
# APP_PORTS: something of the person's own on it (an Ollama they installed) keeps it,
# and the assistant is not installed.
ASSISTANT = 'assistant'
# The steps a finished server does not wait for, in the terminal, the setup window and
# the dashboard alike: the assistant, whose step turns anything that
# goes wrong into "needs a look". The TV, phone alerts and heartbeat are needed once you
# asked for them (left out, their step finishes anyway).
OPTIONAL_STEPS = frozenset((ASSISTANT,))
OLLAMA_PORT = 11434


def dashboard_port(config):
    """The dashboard's local port as configured, or None when the setting isn't a usable port."""
    port = config.get('dashboard', {}).get('port', DASHBOARD_DEFAULT_PORT)
    return port if type(port) is int and 1024 <= port <= 65535 else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Requests to the apps never follow a redirect (it could lead anywhere)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_opener(*handlers, seconds=None):
    """An opener for the apps on this computer: no proxy, no redirects. `seconds`: the most
    one request may take in all, its answer read whole (TimeLimit)."""
    timed = (TimeLimit(seconds),) if seconds else ()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), *timed, *handlers)


class TimeLimit(urllib.request.HTTPHandler):
    """Plain HTTP requests that end with TimeoutError once they have taken `seconds` in
    all. The socket's own timeout counts per read, so an app answering a byte every few
    seconds would otherwise keep setup waiting for good."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds = seconds

    def http_open(self, req):
        return self.do_open(lambda host, **options: _TimedConnection(host, seconds=self.seconds, **options), req)


class _TimedConnection(http.client.HTTPConnection):
    """A connection whose socket reads stop at its deadline (_TimedSocket)."""

    def __init__(self, host, seconds, **options):
        super().__init__(host, **options)
        self.seconds = seconds

    def connect(self):
        deadline = time.monotonic() + self.seconds
        super().connect()
        plain = self.sock
        timeout = plain.gettimeout()
        self.sock = _TimedSocket(plain.family, plain.type, plain.proto, fileno=plain.detach())
        self.sock.read_timeout, self.sock.deadline = timeout, deadline


class _TimedSocket(socket.socket):
    """A socket whose every read waits at most until `deadline` (time.monotonic), and at
    most `read_timeout` seconds (None: no limit of its own). http.client reads the answer,
    headers and body, through recv_into."""

    def recv_into(self, buffer, nbytes=0, flags=0):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('the answer did not come whole in time')
        self.settimeout(left if self.read_timeout is None else min(self.read_timeout, left))
        return super().recv_into(buffer, nbytes, flags)


# Where NekoServer's systemd units live; every one it writes starts with MANAGED_UNIT.
SYSTEMD_UNITS = Path('/etc/systemd/system')
# How NekoServer knows its own systemd units: the start of their Description. Setup, the
# upgrade, its way back to an older release and the uninstaller of every release read
# it, so each unit's Description is a file format, not prose: never reworded or
# translated (tests/test_unit_descriptions.py pins every one). Words for a person are
# never made from a Description.
OWN_UNIT_DESCRIPTION = 'Description=NekoServer '
MANAGED_UNIT = '[Unit]\n' + OWN_UNIT_DESCRIPTION
# What every long-lived NekoServer service of the runtime is kept from (the control and
# collect services, the heartbeat and the alerts): the kernel's log, the clock, new
# namespaces, another personality, real-time scheduling, and system calls outside
# systemd's set for services (no mounting, swapping, rebooting, module or raw-port calls).
SERVICE_SANDBOX = (
    'ProtectKernelLogs=yes\nProtectClock=yes\nRestrictNamespaces=yes\nLockPersonality=yes\n'
    'RestrictRealtime=yes\nSystemCallArchitectures=native\nSystemCallFilter=@system-service\n'
)
# The whole sandbox of a small service that only asks something on the internet (the outage
# check-in, the name lookup check): no rights of its own, the internet and local sockets
# only, never Docker's.
INTERNET_ONLY_SANDBOX = (
    'NoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\n'
    'PrivateDevices=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\n'
    'RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX\nCapabilityBoundingSet=\n'
    f'{SERVICE_SANDBOX}InaccessiblePaths=-/run/docker.sock -/var/run/docker.sock\n'
)
# How long a snapshot's recovery (its resume service, and its ExecStopPost) may take: the
# 3-hour wait for the shared recovery lock while another job holds it (backup.rs
# coordinate), plus the recovery itself. Without a journal to process it returns at once.
RESUME_TIMEOUT = '3h30min'
# Docker waits for both drives (written by the docker step, checked by recovery).
# Seconds an app that saves files gets to close before Docker ends it by force, whenever the
# server switches off or restarts. The nightly backup gives the same (the runtime's
# clean_stop.rs STOP_LIMIT). Docker's own 10 seconds cut off a big database on a slow server.
# The templates in compose/ say it too.
APP_STOP_SECONDS = 120
DOCKER_STORAGE_DROPIN = SYSTEMD_UNITS / 'docker.service.d/10-nekoserver-storage.conf'


# A systemd unit with one of NekoServer's names that NekoServer did not write.
NOT_OURS = (
    '{file} in /etc/systemd/system was not written by NekoServer, so setup leaves it as it is and this part of setup stops here. Move that file '
    'away if you do not need it, then run setup again.'
)
NOT_OURS_FOR = (
    '{file} in /etc/systemd/system was not written by NekoServer, which needs that name for its own service ({what}). Setup '
    'leaves the file as it is and this part of setup stops here. Move it away if you do not need it, then run setup again.'
)


def not_ours(path):
    return filled(NOT_OURS, file=technical(Path(path).name))


def check_units(names, what):
    """Refuse to replace a systemd unit NekoServer didn't write (checked before any
    change is made)."""
    for name in names:
        path = safe_path(SYSTEMD_UNITS / name)
        if path.exists() and not path.read_text().startswith(MANAGED_UNIT):
            raise RuntimeError(filled(NOT_OURS_FOR, file=technical(path.name), what=what))


# systemd's record of when a persistent timer (Persistent=true) last ran. A record left
# behind (an older uninstaller did not remove it) makes a timer created again with the same
# name count every night since as missed and run its job as soon as it is switched on.
TIMER_STAMPS = Path('/var/lib/systemd/timers')


def forget_last_run(unit):
    """Before a NekoServer timer's unit file is first written: systemd's left-over record
    of its last run goes, so the new timer waits for its first scheduled time. A timer that
    is already there keeps its record (a night the PC was off is still caught up)."""
    unit = Path(unit)
    if unit.suffix != '.timer' or not unit.name.startswith('nekoserver-') or unit.exists():
        return
    (TIMER_STAMPS / ('stamp-' + unit.name)).unlink(missing_ok=True)


def write_units(units):
    for name, text in units.items():
        forget_last_run(SYSTEMD_UNITS / name)
        atomic_write(SYSTEMD_UNITS / name, text, 0o644)


def nightly_timer(description, time, zone, persistent):
    """The text of a systemd timer that starts its service every night at `time` (HH:MM)
    in `zone`. `persistent`: a night missed while the PC was off is caught up at boot."""
    return (
        f'[Unit]\nDescription={description}\n'
        f'[Timer]\nOnCalendar=*-*-* {time}:00 {zone}\nPersistent={"true" if persistent else "false"}\n'
        '[Install]\nWantedBy=timers.target\n'
    )


# Each job's recovery record (journal) and the service that finishes it, shared with the
# runtime, which writes them.
RECOVERY = {job: (Path(r['journal']), r['service']) for job, r in SHARED['recovery'].items()}
MAINTENANCE_JOURNAL = RECOVERY['maintenance'][0]


def upgrade_unfinished():
    """An upgrade is at work, or one was not finished: the release before may still be put
    back. What that release would refuse, or could not undo in an app, waits for the next
    setup run."""
    return RECOVERY['upgrade'][0].exists()


# Held by a running setup (install.sh keeps it open); the runtime checks the same file.
SETUP_LOCK = Path(SHARED['setup_lock'])
# Held for the whole of every job that changes the server, also while one that was cut off
# is finished, so two never run at the same time, whether started from the dashboard or a
# terminal. In /run: a restart lets it go. OPERATION_BUSY is said when it is held.
OPERATION_LOCK = Path(SHARED['operation_lock'])
OPERATION_BUSY = (
    'Another task that changes this server is running (adding or removing an app, a Drives page or Media folders change, '
    'a change of who can see the dashboard, a drive check, a drive move, a restore or an upgrade)'
)


# Set by a Drives job for the setup it runs again: recovery_tools.lock waits this
# many seconds for the backups' lock instead of refusing at once (a nightly job may take it
# for a moment before it gives way to the job).
LOCK_WAIT = 'NEKOSERVER_LOCK_WAIT'


def hold_operation(lock=None, wait=False):
    """The operation lock, held until the returned file is closed (or the program ends);
    None when another upgrade or drive move holds it (`wait`: wait for it instead)."""
    import fcntl

    held = open(lock or OPERATION_LOCK, 'a')
    try:
        fcntl.flock(held, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        held.close()
        return None
    return held


COLLECT_UNIT = 'nekoserver-dashboard-collect.service'


def start_aside(unit, run=None):
    """Ask systemd to start `unit`, and go on without waiting for it. Nothing is wrong when it can
    not be asked: the unit has a timer that starts it later."""
    import subprocess

    try:
        (run or subprocess.run)(
            ['systemctl', 'start', '--no-block', unit], capture_output=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        pass


def fresh_readings(run=None):
    """The dashboard's readings taken now, not at the next minute: asked for by a job of the
    Drives, Media folders or Add apps page as it ends. The page shows what the last reading found, so
    without this it would show the drives as they were before the job for up to a minute
    (a disk just connected missing after "Look again", or "Delete the old copy" offered for
    a copy "Move back" had just put back in use)."""
    start_aside(COLLECT_UNIT, run)


def json_object(path):
    """The JSON object a file holds, as a dict; {} when the file is missing or unreadable,
    is not JSON, or holds something other than an object."""
    try:
        saved = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def read_journal(journal, expected_format):
    """A job's record (journal) as a dict, or None when it is missing, unreadable, not a
    JSON object or not of `expected_format` (an upgrade's and a drive move's differ)."""
    saved = json_object(journal)
    return saved if saved.get('format') == expected_format else None


def held_lock_reason(locks):
    """The reason paired with the first of these (lock file, reason) that another program
    holds right now, or None. A None lock is skipped, and so is a lock file that cannot
    be opened (its folder is missing, say)."""
    import fcntl

    for path, reason in locks:
        if path is None:
            continue
        try:
            with open(path, 'a') as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return reason
        except OSError:
            continue
    return None


# Every job that changes the apps' versions with the update journal (MAINTENANCE_JOURNAL):
# the monthly check, its retry and the service that finishes a cut-off one, the weekly
# app updates and "Update now" on the dashboard (one instance per app; systemctl matches
# the pattern against the services loaded now).
MAINTENANCE_UNITS = (
    'nekoserver-maintenance.service',
    'nekoserver-maintenance-resume.service',
    'nekoserver-maintenance-retry.service',
    'nekoserver-updates.service',
    'nekoserver-update-now@*.service',
)
# How to see whether one of them is still working.
MAINTENANCE_SHOWN = "sudo systemctl list-units 'nekoserver-maintenance*' 'nekoserver-update*'"


def maintenance_running(run=subprocess.run):
    """An app update (the monthly one, the weekly one, "Update now", or the service that
    finishes a cut-off one) is working right now (all are oneshot services: "activating"
    while they run)."""
    try:
        result = run(
            ['systemctl', 'is-active', *MAINTENANCE_UNITS], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return bool({'activating', 'deactivating'} & set(result.stdout.split()))


# An app cannot be switched off while an update that stopped half way would start it again.
UPDATE_HALF_WAY = (
    'An app update stopped half way, and finishing or undoing it starts {app} again, so setup did not switch {app} off. '
    'Let the update finish with  sudo systemctl start nekoserver-maintenance-resume.service , then run  '
    'sudo bash install.sh  again.'
)


def pending_maintenance(journal=MAINTENANCE_JOURNAL, outcome='Nothing was changed.', running=None):
    """Why setup must not run yet, or None. An unfinished monthly update must be finished
    (or rolled back) before anything else touches the apps: another version would
    replace the program that can finish it, and even the same version would start the
    apps, letting them write data that a pending rollback then replaces."""
    running = running or maintenance_running  # looked up now, so a test's stand-in is used
    journal = Path(journal)
    if not journal.exists():
        return None
    try:
        started = json.loads(journal.read_text()).get('version')
    except (OSError, ValueError, AttributeError):
        started = None
    which = f'NekoServer v{started}' if isinstance(started, str) and started else 'an earlier NekoServer'
    if running():
        return (
            f'An app update started by {which} is running right now (it can take an hour or more). '
            f'Let it finish: {MAINTENANCE_SHOWN}  lists no running one once it has. '
            f'Then run  sudo bash install.sh  again. {outcome}'
        )
    return (
        f'An app update started by {which} stopped half way, so some apps may still be stopped. Setup waits until that '
        'update is finished or undone. Start that with:\n'
        '  sudo systemctl start nekoserver-maintenance-resume.service\n'
        f'When the command has ended without an error, run  sudo bash install.sh  again. {outcome}\n'
        'If it keeps failing, this release can finish the update instead (it changes nothing else):\n'
        '  sudo bash install.sh --finish-update'
    )


def typed(input_fn, question):
    """The answer, stripped; Ctrl+D is an empty answer."""
    try:
        return input_fn(question).strip()
    except EOFError:
        return ''


def nas_disk_wwn(saved, seen, label, choose):
    """The WWN to keep for a drive on a NAS disk (iSCSI), as the runtime checks it
    (backup.rs other_nas_disk): the NAS disk setup chose, never a restored or copied LUN
    with the same filesystem UUID. `saved` is the WWN kept from before (or None), `seen` the
    one Linux shows now. A disk that shows none can't be told from a copy, so it is refused
    here as the runtime refuses it, instead of passing setup and failing every start.
    `choose` says how to pick the drive again."""
    if not seen:
        raise RuntimeError(
            f'The {label} is on a NAS disk without an identifier of its own (WWN), so setup could not tell it from a copy of '
            'that disk and this part of setup stops here. On the NAS, switch on the identifier of the LUN (WWN or NAA), then run setup again.'
        )
    if saved and seen != saved:
        raise RuntimeError(
            f'The {label} has the right UUID, but it is on another NAS disk than before ({seen}, not {saved}). Most likely it '
            f'is a restored or copied LUN, so this part of setup stops here. {choose} Nothing was changed.'
        )
    return seen


# What a name from outside (a drive's label, a folder's name) must not carry onto the
# terminal as it is: control characters (ESC starts the sequences that clear the screen
# or retitle the window) and the marks that turn text right to left, which can make
# "pics<RLO>gpj.exe" read as "picsexe.jpg". neko_restore.show does the same for its
# lists (that file stands alone, so it has its own).
UNSHOWN = re.compile('[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]')


def typed_folder(text, environ=os.environ):
    """A folder as a person types or pastes it, as the path it names. A folder dragged
    into the terminal comes in quotes ('/home/ana/My Films'), one copied from a shell has
    its spaces escaped (/home/ana/My\\ Films), and ~ is the home folder of the person who
    ran sudo (setup runs as root). All of these are understood."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in '\'"':
        text = text[1:-1]
    elif '\\' in text:
        text = re.sub(r'\\(.)', r'\1', text)
    if text == '~' or text.startswith('~/'):
        import pwd

        name = environ.get('SUDO_USER')
        try:
            home = pwd.getpwnam(name).pw_dir if name and name != 'root' else os.path.expanduser('~')
        except KeyError:
            return text
        text = home.rstrip('/') + text[1:]
    return text


def printable(text):
    """`text` as it can be printed: each such character written as its code (\\x1b)."""
    return UNSHOWN.sub(lambda m: m.group(0).encode('unicode_escape').decode('ascii'), str(text))


def without_stop(reason):
    """A reason as text without its last full stop, for a sentence that quotes it and goes
    on after it ("{why}. Run setup again."): reasons are whole sentences, and a second full
    stop would follow the first. An ellipsis stays."""
    text = str(reason)
    return text[:-1] if text.endswith('.') and not text.endswith('..') else text


def with_stop(reason):
    """A reason with a full stop, for a line that quotes it while another sentence follows
    ("The error: connection lost. Setup stops here."): a program often gives only words."""
    text = str(reason).strip()
    return text if text.endswith(('.', '!', '?')) else text + '.'


def whole_number(opts, group, key, default, low, high):
    """The whole number `key` under `group` in the settings (`opts` is that group), from
    `low` to `high`; anything else refused with the setting, the file and the range named,
    so the person knows what to write."""
    value = opts.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise RuntimeError(
            filled(
                '"{key}" under "{group}" in my-config.json is {value}, so setup stops here. Write a whole number from '
                '{low} to {high} there (or take the line out to use {default}), then run setup again.',
                key=technical(key),
                group=technical(group),
                value=technical(repr(value)),
                low=low,
                high=high,
                default=default,
            )
        )
    return value


def look_alike_letters(text):
    """True when `text` mixes Latin letters with Cyrillic or Greek ones, many of which look
    the same (Cyrillic а and Latin a): "Меdia" can't be told from "Media" on a screen.
    A name all in one alphabet ("Медиа", "Música") is fine."""
    scripts = {unicodedata.name(c, '').split(' ')[0] for c in text if c.isalpha()}
    return 'LATIN' in scripts and bool(scripts & {'CYRILLIC', 'GREEK'})


def safe_path(path):
    path = Path(path)
    if '..' in path.parts:
        raise RuntimeError(
            f'The path {path} has ".." in it, which NekoServer does not follow. Write the full path without it.'
        )
    for item in (path, *path.parents):
        if item.is_symlink():
            raise RuntimeError(
                f'{item} is a link to another place, and NekoServer never follows a link here. Replace it with a real file or '
                'folder, then try again.'
            )
    return path


# Where Debian and Ubuntu put games (Steam among them), which root's PATH leaves out.
GAMES_DIRS = ('/usr/games', '/usr/local/games')


def find_program(name, which=shutil.which):
    """The full path of a program on PATH or in the games folders, or None. Its folder is
    the real one (/usr/bin, not root's /usr/sbin where that is a link to it), so a
    shortcut names the program as the system does."""
    found = which(name) or next((found for found in (which(name, path=folder) for folder in GAMES_DIRS) if found), None)
    if not found:
        return None
    found = Path(found)
    return str(found.parent.resolve() / found.name)


def regular_files(root):
    """(path, size) of every regular file under root; symlinks and unreadable entries skipped."""
    for folder, _dirs, files in os.walk(root):
        for name in files:
            path = Path(folder) / name
            try:
                info = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, info.st_size


def reading_max_age(snapshot):
    """How old the dashboard's readings may be before they count as late: what the readings
    say themselves (`late_after`, decided once by the collector, collect.rs), the same
    answer the page and the phone alerts use. Readings from before they said so: the most
    it could be (a 5-minute interval)."""
    value = (snapshot or {}).get('late_after')
    return value if type(value) is int and 180 <= value <= 630 else 630


# exFAT has no owners or permissions (chmod is silently ignored): the mount options
# alone decide who can read the backup copies, so it is mounted for root only. Same
# options as the backup program (backup.rs usb_mount_options).
PRIVATE_EXFAT = 'uid=0,gid=0,fmask=0177,dmask=0077'


def usb_mount_command(fstype, writable, device, folder):
    """The mount command for the USB backup drive: private, and for exFAT with Linux's own
    driver (shared.json "exfat_mount"; through FUSE who may read it can't be checked)."""
    driver = SHARED['exfat_mount']['arguments'] if fstype == 'exfat' else []
    return ['mount', *driver, '-o', usb_mount_options(fstype, writable), device, str(folder)]


def usb_mount_options(fstype, writable=False):
    options = ('rw' if writable else 'ro') + ',nosuid,nodev,noexec'
    return options + ',' + PRIVATE_EXFAT if fstype == 'exfat' else options


def private_mount_options(options, fstype):
    """Are these (findmnt) mount options root-only? Always for filesystems with real
    permissions; exFAT needs uid/gid 0 and masks hiding everything from others."""
    if fstype != 'exfat':
        return True
    found = {key: value for key, _, value in (o.partition('=') for o in options.split(',') if '=' in o)}

    def hidden(key):
        try:
            return int(found[key], 8) & 0o077 == 0o077
        except (KeyError, ValueError):
            return False

    return found.get('uid', '0') == '0' and found.get('gid', '0') == '0' and hidden('fmask') and hidden('dmask')


def systemd_arg(value):
    """One argument for a systemd unit line, quoted so that spaces, quotes, `$` and `%`
    stay part of it ("Neko Server/recover.py" is one argument, not two)."""
    text = str(value)
    if any(c in text for c in '\n\r\0'):
        raise RuntimeError(
            f'The path {text!r} has a line break in it, so NekoServer cannot use it. Rename that folder.'
        )
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'


# Long file names in backups. The rules match backup.rs (fitted, version_parts,
# latest_marker, partial_name), which writes them.
NAME_MAX = 255  # longest name ext4 and exFAT accept, in bytes
VERSION_TAG = len('.neko-20261022T104800Z-9999')  # room kept for a version's date
NAMES_FILE = '.neko-names.json'  # full names behind shortened version names


def fitted(text, room, whole):
    """`text` when it fits in `room` bytes; otherwise its start (cut between characters)
    and `~` plus 8 hex of the SHA-256 of `whole`, so long names stay distinct."""
    data = text.encode()
    if len(data) <= room:
        return text
    tag = '~' + hashlib.sha256(whole.encode()).hexdigest()[:8]
    return data[: max(0, room - len(tag))].decode('utf-8', 'ignore') + tag


def version_parts(name):
    """(stem, extension) of a file's dated versions: name.ext -> ('name', '.ext')."""
    stem, dot, ext = name.rpartition('.')
    stem, ext = (stem, dot + ext) if stem else (name, '')
    if len(stem.encode()) + VERSION_TAG + len(ext.encode()) <= NAME_MAX:
        return stem, ext
    if len(ext.encode()) + VERSION_TAG + 24 > NAME_MAX:
        stem, ext = name, ''
    return fitted(stem, NAME_MAX - VERSION_TAG - len(ext.encode()), name), ext


LATEST_SUFFIX = '.neko-latest'  # the note naming a file's current saved copy


def latest_note(name):
    """The name of the note saying which saved copy of `name` is current."""
    return '.' + fitted(name, NAME_MAX - len('.') - len(LATEST_SUFFIX), name) + LATEST_SUFFIX


def partial_name(name):
    """A short name of its own for a copy in progress, whatever the file's length. The
    name's bytes as the drive has them (os.fsencode): an old file name that is not UTF-8
    (Latin-1 `Caf\\xe9.flac`, say) works too, and a UTF-8 name gives the same result as
    hashing its text."""
    return '.neko-' + hashlib.sha256(os.fsencode(name)).hexdigest()[:16] + '.neko-part'


def saved_names(folder):
    """{shortened version stem: the file's full name} kept in a backup folder."""
    value = json_object(Path(folder) / NAMES_FILE)
    names = value.get('names') if value.get('format') == 'neko-names-v1' else None
    return (
        {k: v for k, v in names.items() if isinstance(k, str) and isinstance(v, str) and '/' not in v}
        if isinstance(names, dict)
        else {}
    )


def saved_versions(folder):
    """{dated copy: the file it is a version of}, as the backup recorded them in the
    folder's names file."""
    value = json_object(Path(folder) / NAMES_FILE)
    versions = value.get('versions') if value.get('format') == 'neko-names-v1' else None
    return (
        {
            k: v
            for k, v in versions.items()
            if isinstance(k, str) and isinstance(v, str) and '/' not in v and '/' not in k
        }
        if isinstance(versions, dict)
        else {}
    )


LEDGER_NAME = '.neko-ledger.json'  # checksum ledger at the root of a backup tree
QUARANTINE = 'neko-damaged'  # damaged copies kept aside at the root; never data


def valid_ledger_path(rel):
    """A ledger path is plain and relative: no leading /, no '.', '..' or empty parts."""
    return (
        isinstance(rel, str)
        and rel
        and '\0' not in rel
        and not rel.startswith('/')
        and all(part not in ('', '.', '..') for part in rel.split('/'))
    )


_JSON_GAP = re.compile(r'[ \t\n\r]*')


class _JsonMembers:
    """The members of the JSON object in a file, one at a time, read a piece at a time:
    a ledger of a million photos read whole takes most of a gigabyte of memory. The runtime
    reads it row by row too (ledger.rs)."""

    PIECE = 1 << 20

    def __init__(self, handle):
        import json.scanner

        self.handle, self.text, self.at, self.done = handle, '', 0, False
        self.scan = json.scanner.make_scanner(json.JSONDecoder())  # one JSON value at a place

    def _more(self):
        piece = self.handle.read(self.PIECE)
        self.done = not piece
        self.text, self.at = self.text[self.at :] + piece, 0

    def _char(self):
        """The next character that is not white space (consumed), '' at the end."""
        while True:
            at = _JSON_GAP.match(self.text, self.at).end()
            if at < len(self.text):
                self.at = at + 1
                return self.text[at]
            if self.done:
                return ''
            self._more()

    def value(self):
        """The next whole JSON value."""
        while True:
            self.at = _JSON_GAP.match(self.text, self.at).end()
            try:
                value, end = self.scan(self.text, self.at)
            except (StopIteration, ValueError):
                end = None
            # Cut at the piece's end (or not whole yet): read on and take it again.
            if end is None or (end == len(self.text) and not self.done):
                if self.done:
                    raise ValueError('cut short')
                self._more()
                continue
            self.at = end
            return value

    def at_end(self):
        """Only white space is left (nothing after the object)."""
        return self._char() == ''

    def members(self):
        """The key of each member of the object that comes next; the caller takes the
        member's value with value(), or its own members with members()."""
        if self._char() != '{':
            raise ValueError('not an object')
        sign = self._char()
        while sign != '}':
            if sign != '"':
                raise ValueError('no key')
            self.at -= 1
            key = self.value()
            if self._char() != ':':
                raise ValueError('no colon')
            yield key
            sign = self._char()
            if sign == ',':
                sign = self._char()
            elif sign != '}':
                raise ValueError('no comma')


def _ledger_rows(path, rest):
    """Each (relative path, row) of the checksum ledger at `path`, one at a time: the
    file is read a piece at a time and never held whole (_JsonMembers). Its other
    members (format, retired) are put into `rest`. A ledger with any unsafe path or
    malformed entry is not trusted at all."""
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(
            f'The list of checksums, {path}, is a link or a folder, not a file, so NekoServer does not use it.'
        )
    entries = False
    try:
        with path.open(encoding='utf-8') as handle:
            reader = _JsonMembers(handle)
            for key in reader.members():
                if key != 'entries':
                    rest[key] = reader.value()
                    continue
                entries = True
                yield from _checked_entries(reader, path)
            if not reader.at_end():
                raise ValueError('more after the ledger')
    except (OSError, ValueError):
        entries = False
    # The format comes after the entries in the file: judged once it is all read.
    if not entries or rest.get('format') != 'neko-ledger-v1':
        raise RuntimeError(
            f'NekoServer cannot read the list of checksums, {path}, so it cannot tell which copy is good.'
        )


def _checked_entries(reader, path):
    """The ledger's "entries", one (relative path, row) at a time; one with an unsafe path
    or without a checksum stops it all (RuntimeError)."""
    for rel in reader.members():
        row = reader.value()
        sha = row.get('sha256') if isinstance(row, dict) else None
        if not valid_ledger_path(rel) or not (isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha)):
            raise RuntimeError(
                f'The list of checksums, {path}, is damaged, so NekoServer does not use it to tell which copy is good.'
            )
        yield rel, row


def read_ledger(root):
    """{relative path: sha256} recorded for a backup tree, or {} if it has no ledger yet.
    Read row by row, keeping only each row's checksum (_ledger_rows)."""
    path = Path(root) / LEDGER_NAME
    if not path.exists():
        return {}
    return {rel: row['sha256'] for rel, row in _ledger_rows(path, {})}


def ledger_dates(root):
    """{relative path: when its original was last changed (nanoseconds since 1970)} for
    the saved copies whose checksum-list row notes it ("mtime_ns", written by the backup
    program, ledger.rs). A saved copy's own date is the time it was written, so a restore
    takes the original's date from here. {} when the list can't be read."""
    path = Path(root) / LEDGER_NAME
    if not path.exists():
        return {}
    try:
        return {
            rel: row['mtime_ns']
            for rel, row in _ledger_rows(path, {})
            if type(row.get('mtime_ns')) is int and abs(row['mtime_ns']) < 2**62
        }
    except RuntimeError:
        return {}


def record_ledger(root, entries, how, replace=(), retire=None):
    """Add {relative path: sha256} to a tree's checksum ledger, with the same rules as the
    backup program: one writer at a time (its lock), an existing entry is never
    replaced, and the new ledger is written to `.neko-ledger.json.<uuid>.tmp`,
    fsync'd, renamed and its folder fsync'd. Returns the paths actually added.
    `replace`: paths whose entry you settled yourself when two ledgers disagreed (the
    recovery wizard asks first); only those are overwritten. `retire`: {path: why} for
    saved copies you accepted as lost (the wizard asks first): each entry moves to
    "retired" with when and why, so the checks stop expecting it (backup's ledger.rs
    keeps that part as it is).
    The ledger is copied row by row into the new file, like read_ledger reads it: read
    whole, a ledger of a million photos takes most of a gigabyte."""
    import fcntl
    import uuid

    root = safe_path(Path(root))
    for rel, sha in entries.items():
        if not valid_ledger_path(rel) or not re.fullmatch(r'[0-9a-f]{64}', sha):
            raise RuntimeError(
                'NekoServer did not note a checksum, because it is not a whole one. The list of checksums stays as it was.'
            )
    with open(root / '.neko-ledger.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A backup task is using this backup now. Try again when it has finished.') from None
        path = root / LEDGER_NAME
        temp = root / f'{LEDGER_NAME}.{uuid.uuid4()}.tmp'
        try:
            with open(temp, 'x', encoding='utf-8') as out:
                os.fchmod(out.fileno(), 0o600)
                added = _copy_ledger(path, out, root, entries, how, set(replace), retire or {})
                out.flush()
                os.fsync(out.fileno())
            if added:
                os.replace(temp, path)
                fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            if temp.exists():
                temp.unlink()
        return added


def _write_other_members(out, path, rest, retired):
    """The ledger's members after its entries: the format, and the copies given up as lost
    (those of before with `retired` added), then whatever else the ledger had."""
    before = rest.pop('retired', {})
    if not isinstance(before, dict):
        raise RuntimeError(
            f'NekoServer cannot read the list of checksums, {path}, so it cannot tell which copy is good.'
        )
    rest['format'] = 'neko-ledger-v1'
    if before or retired:
        rest['retired'] = {**before, **retired}
    for key, value in rest.items():
        out.write(', ' + json.dumps(key) + ': ' + json.dumps(value))


def _copy_ledger(path, out, root, entries, how, replace, retire):
    """Write the ledger at `path` to `out` with record_ledger's changes, one row at a
    time. Returns the paths added, then the paths retired."""
    import time

    def new_row(rel):
        return {'sha256': entries[rel], 'size': (root / rel).stat().st_size, 'verified_at': time.time(), 'how': how}

    rest, retired, added, there = {}, {}, set(), set()
    written = False
    out.write('{"entries": {')

    def put(rel, row):
        nonlocal written
        if rel in retire:  # given up as lost: kept under "retired", with when and why
            retired[rel] = {**row, 'retired_at': time.time(), 'why': retire[rel]}
            return
        out.write((', ' if written else '') + json.dumps(rel) + ': ' + json.dumps(row))
        written = True

    for rel, row in _ledger_rows(path, rest) if path.exists() else ():
        if rel in entries:
            there.add(rel)
            if rel in replace:
                row = new_row(rel)
                added.add(rel)
        put(rel, row)
    for rel in entries:
        if rel not in there:
            added.add(rel)
            put(rel, new_row(rel))
    out.write('}')
    _write_other_members(out, path, rest, retired)
    out.write('}')
    return [rel for rel in entries if rel in added] + [rel for rel in retire if rel in retired]


# The first line (or the start of one) of the configuration files NekoServer writes, by
# which setup, the upgrade and the uninstaller of every release know them as its own. A
# format, not prose: never reworded or translated (tests/test_ownership_marks.py pins it).
OWN_FILE_MARK = '# Managed by NekoServer'


def in_english():
    """The environment for a program whose messages are read here: its messages in English
    (LC_ALL=C) whatever language the PC is set to, so a translated message is never taken
    for another. LANGUAGE is dropped: it can override the language of the messages even
    under LC_ALL."""
    found = {key: value for key, value in os.environ.items() if key != 'LANGUAGE'}
    found['LC_ALL'] = 'C'
    return found


class Fact(str):
    """A log line that is also a fact another step acts on (the Media folders page reads
    them, media_locations.py): `kind` names it, so no reader looks for words in the line."""

    NOT_RESTARTED = 'not_restarted'  # an app that sees the person's own folders
    NOT_COPIED = 'not_copied'  # one of the person's folders waiting to be copied
    FILES_LEFT_OUT = 'files_left_out'  # a folder copied with files left out
    STILL_CONNECTED = 'still_connected'  # a folder taken away that an app holds open
    NEEDS_TERMINAL = 'needs_terminal'  # an upgrade refused until setup runs in a terminal (upgrade.py)

    def __new__(cls, kind, line):
        fact = super().__new__(cls, line)
        fact.kind = kind
        return fact


def facts(lines, kind):
    """The lines that are Facts of this kind, in their order."""
    return [line for line in lines if getattr(line, 'kind', None) == kind]


def sha256_file(path):
    """SHA-256 of a file, read in full."""
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


# Entries a restore could not read: the first five, then how many more, then the whole sentence.
AND_MORE = {'one': '{shown} and {count} more', 'other': '{shown} and {count} more'}
ENTRIES_UNREAD = {
    'one': '{count} entry could not be read: {entries}',
    'other': '{count} entries could not be read: {entries}',
}


class UnreadableEntries(RuntimeError):
    """Some entries of a folder tree could not be listed or read; `problems` holds
    (path, why) for each. Raised after the whole tree was walked, so all are named."""

    def __init__(self, problems):
        self.problems = problems
        shown = listed([filled('{entry}: {why}', entry=technical(str(p)), why=why) for p, why in problems[:5]], 'plain')
        more = len(problems) - 5
        # the entries, as the restore names them
        self.listed = counted(more, AND_MORE, shown=shown) if more > 0 else shown
        super().__init__(counted(len(problems), ENTRIES_UNREAD, entries=self.listed))


def file_entry(path, problems):
    """(path, size) of a regular file; anything else is added to `problems`."""
    try:
        info = path.lstat()
    except OSError as error:
        problems.append((path, error.strerror))
        return None
    if stat.S_ISREG(info.st_mode):
        return path, info.st_size
    problems.append((path, 'a link' if stat.S_ISLNK(info.st_mode) else 'not a normal file'))
    return None


# The system's own folders. A folder NekoServer walks (to restore, import, copy or size
# it) comes from a settings file or a backup's own record, so a changed record must not
# be able to point a restore or an import at them. Drives and folders anywhere else
# (/srv, /mnt, /data, /home, a desktop drive under /media or /run/media) are fine.
SYSTEM_FOLDERS = (
    '/bin',
    '/boot',
    '/dev',
    '/etc',
    '/lib',
    '/lib32',
    '/lib64',
    '/proc',
    '/root',
    '/run',
    '/sbin',
    '/sys',
    '/usr',
)
DESKTOP_DRIVES = '/run/media'


def inside(path, folder):
    """True when `path` (already resolved) is `folder` or somewhere under it."""
    return os.path.commonpath([path, folder]) == folder


def plain_folder(value):
    """A folder about to be walked, checked first (folder paths come from settings
    files): absolute, with no '..', no symlinks along the way, and not one of the
    system's own folders."""
    text = str(value)
    if '\x00' in text or '..' in Path(text).parts or not Path(text).is_absolute():
        raise RuntimeError(
            f'"{text}" is not a full folder path. Write it from the start, beginning with / and without "..".'
        )
    real = os.path.realpath(text)
    if real == '/' or (any(inside(real, system) for system in SYSTEM_FOLDERS) and not inside(real, DESKTOP_DRIVES)):
        raise RuntimeError(
            f'"{text}" is one of the folders of Linux itself, which NekoServer does not read. Choose another folder.'
        )
    safe_path(Path(text))  # no symlinks along the way, so the resolved path is the same folder
    return Path(real)


def strict_files(root, skip=None, skip_dirs=()):
    """Every regular file under `root` as (path, size), strictly: an unreadable folder or
    file, a symlink or a special file is an error, never silently left out. `skip(here,
    name)` names files that are not data (temporary or partial files); `skip_dirs` are
    folder names left out at the top level. Used by restores and media imports."""
    root = plain_folder(root)
    problems, out = [], []

    def unreadable(error):
        problems.append((error.filename, error.strerror))

    for folder, dirs, files in os.walk(root, onerror=unreadable):
        here = Path(folder)
        if here == root:
            dirs[:] = [d for d in dirs if d not in skip_dirs]
        problems.extend((here / d, 'a link') for d in dirs if (here / d).is_symlink())
        wanted = (name for name in files if not (skip and skip(here, name)))
        out.extend(entry for entry in (file_entry(here / name, problems) for name in wanted) if entry)
    if problems:
        raise UnreadableEntries(problems)
    return out


LEDGER_LOCK = '.neko-ledger.lock'
ATOMIC_TEMP = re.compile(r'\.neko-\d+-\d+-\d+')  # the backup program's atomic-write temporaries


def not_backup_data(here, root, name):
    """The tree's own ledger (with its lock, temporaries and an unreadable one set aside)
    at the root, and in any folder the version names, current-version notes, partial
    copies and atomic-write temporaries: kept next to the data, not data. Only these
    exact names and patterns: a user's own `.neko-notes.txt` is data (backup.rs
    metadata_name and ledger_file say the same)."""
    if here == root and (name in (LEDGER_NAME, LEDGER_LOCK) or name.startswith(LEDGER_NAME + '.')):
        return True
    return name == NAMES_FILE or name.endswith((LATEST_SUFFIX, '.neko-part')) or ATOMIC_TEMP.fullmatch(name) is not None


def backup_files(root, tree_root=None):
    """Every data file under `root`, a folder of a backup tree, strictly (see
    strict_files). Notes, partial files and, at the tree's own root (`tree_root`, where
    its ledger is), the ledger and the folder of damaged copies are not data. A restore
    reads folders below the tree's root (a user's files, a photo section): there a
    folder named neko-damaged or a file named like the ledger is someone's own (the
    backup program draws the same line)."""
    root = Path(root)
    at_root = tree_root is not None and Path(tree_root) == root
    try:
        return strict_files(
            root,
            lambda here, name: not_backup_data(here, root if at_root else None, name),
            (QUARANTINE,) if at_root else (),
        )
    except UnreadableEntries as exc:
        raise RuntimeError(
            filled(
                'NekoServer could not read every file of this backup, so nothing was restored. Not read: {files}',
                files=exc.listed,
            )
        ) from None


class BackupDamaged(RuntimeError):
    """A backup copy no longer matches its recorded checksum (the copy is at fault)."""


def copy_checked(source, target, expected=None):
    """Copy one file into a new `target`: stream it while hashing, fsync, read it back
    from disk and hash again. Raises if the two disagree or, when `expected` (its
    recorded checksum) is given, if the backup copy no longer matches it."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        with open(source, 'rb') as src:
            return copy_checked_into(src, folder, target.name, expected, source)
    finally:
        os.close(folder)


def copy_checked_into(src, folder, name, expected=None, what=None):
    """copy_checked's copy, written as a new file `name` in the open folder `folder` (a
    folder handle: the file lands in that folder, wherever its path now leads), never
    through a link and never over a file already there. `src`: an open binary file;
    `what`: where it is read from, for the messages. Returns the checksum written."""
    what = what or name
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
    stream = hashlib.sha256()
    try:
        with os.fdopen(fd, 'w+b') as out:
            os.fchmod(out.fileno(), 0o600)
            while chunk := src.read(1 << 20):
                stream.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
            # Written to the drive: dropped from memory, so the read below comes from the
            # drive itself (from memory, damage on the drive would never be seen).
            os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            out.seek(0)
            landed = hashlib.file_digest(out, 'sha256').hexdigest()
        if landed != stream.hexdigest():
            raise RuntimeError(
                f'Restoring {what} did not work: the file written does not match the backup, so it was taken away again. Check the '
                'drive you restore to, then try again.'
            )
    except (OSError, RuntimeError):
        # A copy cut off part-way (the drive filled up, a read error) or written wrong is
        # never left under the file's own name, where it would pass for a good restored file.
        with contextlib.suppress(OSError):
            os.unlink(name, dir_fd=folder)
        raise
    if expected is not None and landed != expected:
        raise BackupDamaged(f'{what} is damaged in the backup: it no longer matches its checksum.')
    return landed


def settings_path(value):
    """A settings file given on the command line (--config), checked before it is read:
    a .json file name, made absolute, with no '..' and no symlinks along the way."""
    text = str(value)
    if '\x00' in text or '..' in Path(text).parts:
        raise RuntimeError(f'The settings file {value} cannot be used, because its path has ".." in it.')
    path = Path(text).absolute()
    if path.suffix != '.json':
        raise RuntimeError(f'The settings file must be a .json file, and {path} is not one.')
    return safe_path(path)


def read_settings(value):
    """The settings file (--config) as a dict, read through settings_path. Whatever is
    wrong with it (a cut-off file, say) is a RuntimeError naming the file in plain words,
    never a Python traceback."""
    path = settings_path(value)
    try:
        config = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise RuntimeError(
            f'{path} is not there. Name your settings file with --config, or run  '
            'sudo bash install.sh  without it: setup then makes my-config.json.'
        ) from None
    except OSError as exc:
        raise RuntimeError(f'The settings file {path} could not be read. The error: {exc.strerror}') from None
    except ValueError as exc:  # UnicodeError too
        where = f' (line {exc.lineno}, column {exc.colno})' if isinstance(exc, json.JSONDecodeError) else ''
        raise RuntimeError(
            f'{path} is not a settings file NekoServer can read (it is not valid JSON{where}). It may be damaged. Correct it, '
            'or name another one with --config.'
        ) from None
    if not isinstance(config, dict):
        raise RuntimeError(
            f'{path} is not a settings file: there are no settings in it. Name another one with --config.'
        )
    template = settings_template()
    wrong = next((k for k, v in config.items() if k in template and type(v) is not type(template[k])), None)
    if wrong:
        # A setting of the wrong kind ("media": null, "data_mount": []) is said here, once,
        # in words, instead of every tool that reads it stopping with a Python traceback.
        raise RuntimeError(
            f'"{wrong}" in {path} must be {KIND_WORDS[type(template[wrong])]}, as in the {SETTINGS_TEMPLATE} that came with '
            'NekoServer. Correct it, or name another settings file with --config.'
        )
    return config


# What each kind of value in the settings template is called in a message.
KIND_WORDS = {dict: 'a section in { }', list: 'a list in [ ]', str: 'text in quotes', bool: 'true or false'}


@functools.cache
def settings_template():
    """The top-level settings of the template (config.json beside this file) whose kind
    every settings file keeps: a section stays a section, a folder stays text. Empty when
    the template can't be read (reading settings does not need it)."""
    template = json_object(Path(__file__).resolve().parent / SETTINGS_TEMPLATE)
    return {k: v for k, v in template.items() if type(v) in KIND_WORDS}


# The settings a command uses when no --config is given (default_settings).
MY_SETTINGS = 'my-config.json'  # made by the wizard; git does not track it
SETTINGS_TEMPLATE = 'config.json'  # the template in the release folder (no drives in it)
BUNDLE_MANIFEST = 'release-manifest.json'  # beside the copy kept on the SSD (modules/recovery.MANIFEST)
NO_SETTINGS = '<no settings file found>'
NO_SETTINGS_HELP = (
    'config.json in this folder is the settings template (no drives in it), not your settings. '
    'Run  sudo bash install.sh  first (it makes my-config.json), or name your settings file with '
    '--config (for example --config my-config.json)'
)


# What --config is, in every tool's --help.
SETTINGS_HELP = 'Your settings file. Left out: my-config.json in this folder (in the copy setup keeps on the apps drive: its config.json)'


def default_settings(folder):
    """The settings file a command in `folder` uses without --config: my-config.json when
    the wizard made it; config.json in the copy kept on the SSD (installer/releases/v...,
    where it is your settings, with release-manifest.json beside it); otherwise
    NO_SETTINGS, which checked_settings refuses, because there config.json is only the
    template. An argparse default: it is only checked when --config is not given."""
    folder = Path(folder)
    if (folder / MY_SETTINGS).is_file():
        return str(folder / MY_SETTINGS)
    if (folder / BUNDLE_MANIFEST).is_file() and (folder / SETTINGS_TEMPLATE).is_file():
        return str(folder / SETTINGS_TEMPLATE)
    return NO_SETTINGS


def checked_settings(value):
    """argparse type for --config: the value as given, but never the template stand-in
    (no settings found next to the command)."""
    import argparse

    if value == NO_SETTINGS:
        raise argparse.ArgumentTypeError(NO_SETTINGS_HELP)
    return value


# NekoServer's services run with systemd's ProtectHome, which hides these from them, so
# a drive mounted under one would be invisible to the dashboard, the gateway and the
# alert services. Refused before anything is installed.
HIDDEN_FROM_SERVICES = ('/home', '/root', '/run/user')


# The system's top-level folders a drive is mounted inside of, never on.
TOP_FOLDERS = ('mnt', 'srv', 'home', 'var', 'tmp')


# Where each app keeps your files, chosen at setup ("locations": "ssd" or "media"; the
# apps' settings and databases always stay on the SSD, movies and shows on the media drive).
# Downloads live with the music: Lidarr moves finished downloads into the library, which
# works only on one drive. A missing setting means the original layout below.
# Where each app's files live by default (shared with the runtime).
LOCATIONS = {what: (place['default'], tuple(place['folders'])) for what, place in SHARED['locations'].items()}
DRIVE_KEYS = {'ssd': 'data_mount', 'media': 'media_mount'}


# A drive beyond the app SSD and the media drive (free placement): listed under
# "storage" by a short name of its own ("d3"), and mounted at /mnt/nekoserver-drives/d3.
# A row's data may be put on one ("locations": {"photos": "d3"}).
EXTRA_MOUNTS = Path('/mnt/nekoserver-drives')
DRIVE_NAME = re.compile(r'[a-z][a-z0-9]{0,15}')
OLD_STORAGE_KEYS = ('data_ssd', 'media_hdd')


def extra_drives(config):
    """{name: its record} of the drives under "storage" beyond the SSD and the media drive."""
    storage = config.get('storage')
    if not isinstance(storage, dict):
        return {}
    # Only a name a drive can have counts, as for the runtime (common::extra_drive), so
    # drives_in_use and drive_folder agree on what is a drive ("d-1" is not).
    return {
        name: record
        for name, record in storage.items()
        if name not in OLD_STORAGE_KEYS
        and name not in DRIVE_KEYS
        and isinstance(record, dict)
        and DRIVE_NAME.fullmatch(name)
    }


# Where the Drives page last put things: the Extra drives and "locations", on the OS disk.
# A Drives job writes it at each commit point, beside the settings files it knows. A
# my-config.json elsewhere (where a release was unpacked) does not get the change, so setup,
# the uninstaller, recovery and migrate.py read this record too, or they would undo the
# Drives page's work when started with that file after the SSD was lost. Only a server whose
# owner used the Drives page has one. The SSD and the media drive are not in it: a new SSD
# is the settings file's own.
PLACES_RECORD = Path('/etc/nekoserver-os/places.json')
PLACE_NAMES = {'ssd': 'the apps drive', 'media': 'the media drive'}
NEXTCLOUD_FILES = 'Nextcloud files'
# Each kind of data as a word inside a sentence. (storage_jobs.KIND_NAMES has them as the names
# of their cards on the Drives page.)
DATA_WORDS = {
    'backups': 'backups',
    'photos': 'photos',
    'movies': 'films and shows',
    'music': 'music',
    'cloud': NEXTCLOUD_FILES,
}


def folders_of(config):
    """The person's own folders of films, shows and music the settings connect ({row of the
    placement table: its folders}): the ones setup asked about, and the ones the Media
    folders page connected or made on an Extra drive."""
    table = config.get('placement')
    if not isinstance(table, dict):
        return {}
    return {
        row: json.loads(json.dumps(entry['extra']))
        for row, entry in sorted(table.items())
        if isinstance(entry, dict) and isinstance(entry.get('extra'), list) and entry['extra']
    }


def places_of(config):
    """The part of the settings the record holds, the media folders included: a folder
    connected or made on the dashboard's Media folders page must survive setup being run
    from a settings file that lacks it (an older copy, or one a job could not write)."""
    locations = config.get('locations')
    places = {
        'storage': json.loads(json.dumps(extra_drives(config))),
        'locations': json.loads(json.dumps(locations)) if isinstance(locations, dict) else {},
        'folders': folders_of(config),
    }
    if replaced_drives(config):
        places[REPLACED_DRIVES] = json.loads(json.dumps(replaced_drives(config)))
    return places


# The drives that were lost for good and replaced on the dashboard (lost_drive.py): {filesystem
# UUID: {"place", "disks" (model and serial number), "at", "by" (the new drive's record)}}.
REPLACED_DRIVES = 'replaced_drives'


def replaced_drives(config):
    found = config.get(REPLACED_DRIVES)
    return found if isinstance(found, dict) else {}


def with_replaced_drives(config, replaced):
    """`config` with the drives of `replaced` (the record's) known as replaced: a role that still names
    one of them gets the drive that took its place, so an older settings file never brings a replaced
    drive back into use. The same config when it knows them all."""
    if replaced_drives(config) == replaced:
        return config
    new = json.loads(json.dumps(config))
    new[REPLACED_DRIVES] = json.loads(json.dumps(replaced))
    for place, key in STORAGE_KEYS.items():
        record = (new.get('storage') or {}).get(key) or {}
        # One after another: a replaced drive's own replacement may have been lost too.
        for _ in replaced:
            entry = replaced.get(record.get('uuid')) or {}
            if entry.get('place') != place:
                break
            record = entry['by']
        if record:
            new['storage'][key] = json.loads(json.dumps(record))
    return new


def taken_back(config, uuid):
    """A person chose this drive again in setup: it is no replaced drive any more."""
    replaced_drives(config).pop(uuid, None)


def write_places(config, record=None, keep_drives=False, given_up=()):
    """The record written (atomic, fsynced) from these settings. `keep_drives`: an Extra
    drive the record has and these settings lack is kept (setup saving a settings file
    that never had it), except one this run gave up (`given_up`: setup's "Is this
    drive permanently unavailable?" answered yes)."""
    places = places_of(config)
    if keep_drives:
        saved = read_places(record) or {'storage': {}}
        kept = {name: drive for name, drive in saved['storage'].items() if name not in given_up}
        places['storage'] = {**kept, **places['storage']}
    atomic_json(record or PLACES_RECORD, places)


def read_places(record=None):
    """The record, or None when there is none (or it can not be read: then the settings file
    is used alone)."""
    value = json_object(record or PLACES_RECORD)
    if not isinstance(value.get('storage'), dict) or not isinstance(value.get('locations'), dict):
        return None
    return value


def with_folders(config, folders):
    """`config` (changed in place) with exactly these folders in its placement table. The
    rest of the table follows the settings and is worked out again by setup
    (existing_page.keep_table), which carries the folders over."""
    table = config.get('placement') if isinstance(config.get('placement'), dict) else {}
    for row, entry in table.items():
        if isinstance(entry, dict) and row not in folders:
            entry.pop('extra', None)
    for row, kept in folders.items():
        entry = table.get(row) if isinstance(table.get(row), dict) else {}
        table[row] = {**entry, 'extra': json.loads(json.dumps(kept))}
    if table:
        config['placement'] = table


def current_places(config, record=None):
    """(settings, line): the settings with the record's Extra drives, places and folders
    when they differ from these, and the line that says so; (the same settings, None)
    otherwise. A record that names no folders (an older one) keeps the settings' own."""
    record = Path(record or PLACES_RECORD)
    saved = read_places(record)
    if saved is None:
        return config, None
    given, replaced = config, saved.get(REPLACED_DRIVES)
    if isinstance(replaced, dict):
        config = with_replaced_drives(config, replaced)
    now = places_of(config)
    folders = saved.get('folders') if isinstance(saved.get('folders'), dict) else None
    same_places = (now['storage'], now['locations']) == (saved['storage'], saved['locations'])
    same_folders = folders is None or now['folders'] == folders
    if same_places and same_folders:
        return config, None if config is given else filled(REPLACED_NOTED, record=technical(str(record)))
    new = json.loads(json.dumps(config))
    if not same_folders:
        with_folders(new, folders)
    if same_places:
        # Only the folders differ: said as that, the places left as they are.
        count = sum(len(kept) for kept in folders.values())
        line = counted(count, CHANGED_FOLDERS, record=technical(str(record)))
        return new, line
    storage = new['storage'] if isinstance(new.get('storage'), dict) else {}
    for name in extra_drives(new):
        del storage[name]
    storage.update(json.loads(json.dumps(saved['storage'])))
    new['storage'] = storage
    if saved['locations']:
        new['locations'] = json.loads(json.dumps(saved['locations']))
    else:
        new.pop('locations', None)
    said = [
        filled('{kind} on {place}', kind=DATA_WORDS.get(kind, kind), place=place_name(place))
        for kind, place in sorted(saved['locations'].items())
    ]
    if said:
        line = filled(MOVED_PLACES, places=listed(said), record=technical(str(record)))
    else:
        line = filled(MOVED_EVERYTHING, record=technical(str(record)))
    drives = drives_said(config, saved)
    return new, filled('{line} {drives}', line=line, drives=drives) if drives else line


# Setup takes the places the dashboard moved this server's data to ({record}: the dashboard's note of them).
CHANGED_FOLDERS = {
    'one': (
        'Your media folders were changed on the dashboard, so NekoServer uses them as they are there: {count} folder of yours '
        'is connected. (Noted in {record}.)'
    ),
    'other': (
        'Your media folders were changed on the dashboard, so NekoServer uses them as they are there: {count} folders of '
        'yours are connected. (Noted in {record}.)'
    ),
}
MOVED_PLACES = (
    'Your files were moved on the dashboard, so NekoServer uses them where they are now: {places}. (Noted in {record}.)'
)
MOVED_EVERYTHING = (
    'Your files were moved on the dashboard, so NekoServer uses them where they are now: everything is on the apps drive and '
    'the media drive. (Noted in {record}.)'
)
REPLACED_NOTED = (
    'A drive was replaced on the dashboard, so NekoServer uses the new one and leaves the old one alone. (Noted in '
    '{record}.)'
)
EXTRA_DRIVES_NAMED = {
    'one': 'The note names Extra drive {names}.',
    'other': 'The note names the Extra drives {names}.',
}


def place_name(place):
    """A place as the line about moved data names it: the apps or media drive, or an Extra drive."""
    return PLACE_NAMES.get(place) or filled('Extra drive {name}', name=as_given(str(place)))


def drives_said(config, saved):
    """The Extra drives the record names, said when the settings file has others (setup
    takes a drive the file lacks from the record, and says so)."""
    names = sorted(saved['storage'])
    if set(names) == set(extra_drives(config)):
        return ''
    if not names:
        return 'The note names no Extra drives.'
    return counted(len(names), EXTRA_DRIVES_NAMED, names=listed([as_given(name) for name in names]))


def take_places(config, paths=(), out=print, record=None):
    """The record's places put into `config` (changed in place) and into each settings file
    in `paths` that is there (best effort: one that can not be written is said), with one
    line. True when the record was used."""
    new, line = current_places(config, record)
    if line is None:
        return False
    config.clear()
    config.update(new)
    written, failed = [], []
    for path in dict.fromkeys(Path(p) for p in paths if p):
        try:
            now = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(now, dict):
                continue
            fixed, _ = current_places(now, record)
            if fixed is not now:
                owner = path.stat()
                atomic_json(path, fixed)
                if os.geteuid() == 0:
                    os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)
                written.append(str(path))
        except (OSError, ValueError, RuntimeError) as error:
            failed.append(
                filled(
                    '{file} could not be brought up to date, but NekoServer uses the places above all the same. The error: {error}',
                    file=technical(str(path)),
                    error=error,
                )
            )
    # One line: what is used, and only what was really written (a --dry-run writes none).
    done = (
        [filled('NekoServer wrote them into {files} too.', files=listed([technical(f) for f in written]))]
        if written
        else []
    )
    out(' '.join([line, *done, *failed]))
    return True


# Whether a drive is there: an Extra drive gone, with an empty mount folder (or another
# disk) in its place, must not be read and written as if it were the drive. A job checks
# each drive it uses before it starts and before each write.
STORAGE_KEYS = {'ssd': 'data_ssd', 'media': 'media_hdd'}


def mounted_uuid(folder):
    """The filesystem UUID of what is mounted at `folder`; '' for a mount that has none (a
    network share) or when it can not be read; None when nothing is mounted there. findmnt
    alone: a bind of a folder on the same filesystem (a role kept on the disk Linux runs
    from, or on the drive both roles share) is no mount to os.path.ismount, and findmnt
    shows it with its filesystem's UUID."""
    try:
        found = subprocess.run(
            ['findmnt', '-n', '-o', 'UUID', '--mountpoint', str(folder)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    if found.returncode != 0:
        return None  # findmnt finds nothing mounted there
    words = found.stdout.split()
    return words[-1] if words else ''  # the top mount, the one paths reach


def mount_left_behind(folder):
    """Whether only the mount of a drive that was pulled is left at `folder`: Linux keeps it, on a
    device that is gone (collect.rs dead_mount says the same for the dashboard)."""
    source = (findmnt('SOURCE', folder) or '').split('[')[0]
    return source.startswith('/dev/') and not os.path.exists(source)


def drive_away(config, place):
    """None when the drive `place` ("ssd", "media" or an Extra drive's name) is there: the
    filesystem the settings name, mounted at its folder. "missing" when nothing is mounted
    there (or it is no drive of the settings), "other" when another disk is. A layout that
    names no filesystem for it (one drive; a folder on a network share) needs its folder."""
    try:
        root = drive_folder(config, place)
    except (RuntimeError, KeyError, TypeError):
        return 'missing'
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    record = storage.get(STORAGE_KEYS.get(place, place))
    uuid = record.get('uuid') if isinstance(record, dict) else None
    if not uuid:
        return None if Path(root).is_dir() else 'missing'
    now = mounted_uuid(root)
    if now is None:
        return 'missing'
    return 'other' if now and now != uuid else None


def place_holding(config, path):
    """The drive ("ssd", "media" or an Extra drive's name) whose folder holds `path`, the
    deepest one (an Extra drive's folder may be under another's); None for none."""
    real = Path(os.path.realpath(path))
    found = None
    for place in ('ssd', 'media', *sorted(extra_drives(config))):
        try:
            root = Path(os.path.realpath(drive_folder(config, place)))
        except (RuntimeError, KeyError, TypeError):
            continue
        if (root == real or root in real.parents) and (found is None or len(root.parts) > len(found[1].parts)):
            found = (place, root)
    return found[0] if found else None


def not_a_drive(config, drive):
    """Why `drive` is no drive of these settings, in words."""
    storage = config.get('storage')
    if isinstance(storage, dict) and isinstance(storage.get(drive), dict):
        return (
            f'"{drive}" under "storage" in my-config.json is not a name a drive can have: setup names them '
            'd3, d4 and so on (a small letter, then small letters or digits, 16 at most). Run  sudo bash '
            'install.sh  to choose that drive again.'
        )
    return f'"{drive}" is not a drive under "storage" in my-config.json. Setup stops until it is fixed.'


def drive_folder(config, drive):
    """Where a drive is mounted: /srv/nekoserver for "ssd", /mnt/nekoserver-media for
    "media", /mnt/nekoserver-drives/<name> for another one under "storage"."""
    if drive in DRIVE_KEYS:
        return mount_path(config[DRIVE_KEYS[drive]])
    if drive not in extra_drives(config):
        raise RuntimeError(not_a_drive(config, drive))
    return EXTRA_MOUNTS / drive


def music_backed_up(config):
    """The nightly music copy runs on this server: Music is on, and its switch is on, or
    the music is on a drive of its own (every place that holds data is in a backup; the
    copy goes to the backups' drive, so a library beside them stays a "not backed up" row
    of the backups page)."""
    if not media_group(config, 'music'):
        return False
    if config.get('music', {}).get('backup_enabled', True) is not False:
        return True
    # A music folder of the person's own that they asked to back up.
    table = config.get('placement') if isinstance(config.get('placement'), dict) else {}
    own = (table.get('music') or {}).get('extra') if isinstance(table.get('music'), dict) else None
    if isinstance(own, list) and any(isinstance(e, dict) and e.get('backup') is True for e in own):
        return True
    try:
        return location(config, 'music') not in DRIVE_KEYS
    except RuntimeError:
        return False


def location(config, what):
    """The drive that holds `what` (photos, music, cloud, movies): 'ssd', 'media', or the
    name of another drive under "storage"."""
    default, _ = LOCATIONS[what]
    chosen = (config.get('locations') or {}).get(what, default)
    if chosen not in DRIVE_KEYS and chosen not in extra_drives(config):
        if isinstance(chosen, str) and isinstance((config.get('storage') or {}).get(chosen), dict):
            raise RuntimeError(
                filled(
                    '"{key}" under "locations" in my-config.json: {why}',
                    key=technical(what),
                    why=not_a_drive(config, chosen),
                )
            )
        raise RuntimeError(
            filled(
                '"{key}" under "locations" in my-config.json must be "ssd", "media" or a drive under "storage". Setup '
                'stops until it is fixed.',
                key=technical(what),
            )
        )
    return chosen


def files_root(config, what):
    """The drive's folder (/srv/nekoserver, /mnt/nekoserver-media or another drive's) that
    holds `what`."""
    return drive_folder(config, location(config, what))


def movies_library(config):
    """The folder the films, the shows and their downloads are in (library/movies,
    library/tv, library/downloads): on the media drive unless placed elsewhere."""
    return files_root(config, 'movies') / 'library'


# Where a group's apps keep their settings and databases when not on the apps' drive:
# "install": {"photos": "d3"} in the settings, naming a drive under "storage".
INSTALL_SECTION = 'install'


def drives_in_use(config):
    """The extra drives something is placed on (an app's files, or its settings and
    database): the ones setup mounts and every job checks."""
    placed = [config.get('locations'), config.get(INSTALL_SECTION)]
    named = {drive for section in placed if isinstance(section, dict) for drive in section.values()}
    return sorted(drive for drive in named if isinstance(drive, str) and drive in extra_drives(config))


def drives_watched(config):
    """The extra drives the drive checks watch, as the runtime's common::drives_watched:
    those in use, then those holding only a folder the Media folders page made."""
    found = drives_in_use(config)
    placement = config.get('placement')
    rows = placement.values() if isinstance(placement, dict) else ()
    for row in rows:
        extra = row.get('extra') if isinstance(row, dict) else None
        for entry in extra if isinstance(extra, list) else ():
            name = entry.get('made') if isinstance(entry, dict) else None
            if isinstance(name, str) and name in extra_drives(config) and name not in found:
                found.append(name)
    return found


def made_folders(config):
    """The folders the Media folders page made on Extra drives, as the runtime's jobs and
    the dashboard read them ("placement": {row: {"extra": [{"path", "made"}]}}; common.rs
    made_on and drives_watched): {} with none. Every job is told of them, so a drive that
    holds only such a folder is watched like any other: mounted again when plugged back
    in, its apps restarted, and shown as away on the dashboard while it is gone."""
    found = {}
    placement = config.get('placement')
    for row, entry in sorted(placement.items()) if isinstance(placement, dict) else ():
        extra = entry.get('extra') if isinstance(entry, dict) else None
        made = [
            {'path': e['path'], 'made': e['made']}
            for e in (extra if isinstance(extra, list) else ())
            if isinstance(e, dict)
            and isinstance(e.get('path'), str)
            and isinstance(e.get('made'), str)
            and e['made'] in extra_drives(config)
        ]
        if made:
            found[row] = {'extra': made}
    return found


def photo_library(config):
    """Immich's photos and videos (its upload location)."""
    return files_root(config, 'photos') / LOCATIONS['photos'][1][0]


def music_library(config):
    return files_root(config, 'music') / LOCATIONS['music'][1][0]


def music_downloads(config):
    return files_root(config, 'music') / LOCATIONS['music'][1][1]


def cloud_files(config):
    """Nextcloud's files (its data folder)."""
    return files_root(config, 'cloud') / LOCATIONS['cloud'][1][0]


def mount_path(value):
    path = safe_path(value)
    if (
        not path.is_absolute()
        or len(path.parts) == 1
        or (len(path.parts) == 2 and path.parts[1] in TOP_FOLDERS)
        or '..' in path.parts
        or not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(value))
    ):
        raise RuntimeError(
            f'A drive cannot open at "{value}". Write the full path of a folder of its own, such as /srv/nekoserver, with only '
            'the letters A to Z, digits and . _ - / in it.'
        )
    written = os.path.normpath(str(value))
    if written.startswith('//'):
        # Linux keeps two slashes at the start as written, but the drive's real folder has
        # one, so later checks would take it for a link and stop setup partway.
        raise RuntimeError(f'The drive folder {value} must have only one "/" at its start: write {written[1:]}.')
    if any(path == Path(top) or Path(top) in path.parents for top in HIDDEN_FROM_SERVICES):
        raise RuntimeError(
            f'A drive cannot open at {value}: NekoServer\'s services cannot see folders under /home, /root or /run/user. '
            'Choose a folder under /srv or /mnt instead, such as /srv/nekoserver.'
        )
    return path


def relative_path(value):
    path = Path(value)
    if (
        path.is_absolute()
        or '..' in path.parts
        or str(path) == '.'
        or not re.fullmatch(r'[A-Za-z0-9_./-]+', str(value))
    ):
        raise RuntimeError(
            f'"{value}" in my-config.json must be a folder inside the drive: written without / at its start and without "..", '
            'with only the letters A to Z, digits and . _ - / in it. Setup stops until it is fixed.'
        )
    return path


# Where a JSON answer can start in occ's output: the start of a line (after spaces).
OCC_JSON_START = re.compile(r'^[ \t]*([{\[])', re.MULTILINE)


def occ_json(text):
    """The JSON answer Nextcloud's occ printed (`--output=json`), or None when there is
    none. PHP prints its warnings and notices on the same output, before or after the
    answer, and they carry braces of their own ("{closure}"): taking everything from the
    first "{" read no answer at all then, and setup waited 15 minutes for one. The
    answer is the first JSON value that starts a line; whatever follows it is left."""
    decoder = json.JSONDecoder()
    for start in OCC_JSON_START.finditer(text or ''):
        try:
            return decoder.raw_decode(text, start.start(1))[0]
        except ValueError:
            continue
    return None


def fetch(url, what, limit, timeout=30, opener=None, headers=None):
    """A download setup needs (an app's release list or compose file), or a plain reason
    it failed: no internet, a page that is gone, GitHub's request limit."""
    request = urllib.request.Request(url, headers={'User-Agent': 'NekoServer-installer', **(headers or {})})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            return _whole_answer(response, url, what, limit, timeout)
    except http.client.HTTPException as exc:
        # Not an OSError: an answer cut off part-way (IncompleteRead) or a header line
        # too long to be a web site's (LineTooLong, a proxy's page, say) came out in
        # Python's words ("got more than 65536 bytes when reading header line").
        raise RuntimeError(
            f'{what} did not work: the answer from {url} was cut off or was not a web page. Run setup again later. The error: '
            f'{type(exc).__name__}'
        ) from None
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429) and 'api.github.com' in url:
            tag = _latest_tag_from_web(url, timeout, opener)
            if tag:
                return json.dumps({'tag_name': tag}).encode()
            raise RuntimeError(
                f'{what} did not work: GitHub limits how often one address may ask, and that limit is reached. Wait an hour, '
                f'then run setup again. (HTTP {exc.code})'
            ) from None
        raise RuntimeError(
            f'{what} did not work: {url} answered with an error (HTTP {exc.code}). Run setup again later.'
        ) from None
    except OSError as exc:
        raise RuntimeError(_not_downloaded(exc, url, what)) from None


def _latest_tag_from_web(url, timeout, opener):
    """For GitHub's API address of a project's latest release, that release's tag as its
    web page tells it: github.com/<project>/releases/latest leads to the latest stable
    release's own page. The web pages do not count against the API's 60 requests an
    hour per address, which a shared address (a provider's or an office's) can use up.
    None for another address, or when the page does not say."""
    project = re.fullmatch(r'https://api\.github\.com/repos/([\w.-]+/[\w.-]+)/releases/latest', url)
    if not project:
        return None
    page = f'https://github.com/{project[1]}/releases/latest'
    request = urllib.request.Request(page, headers={'User-Agent': 'NekoServer-installer'}, method='HEAD')
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            landed = response.geturl()
    except (OSError, http.client.HTTPException):
        return None
    tag = re.fullmatch(re.escape(f'https://github.com/{project[1]}/releases/tag/') + r'([\w.-]+)', landed)
    return tag and tag[1]


def _whole_answer(response, url, what, limit, timeout):
    """The whole of a download's answer, read within `timeout` seconds and no more than
    `limit` bytes; one cut off part-way (fewer bytes than it promised) raises IncompleteRead."""
    # `timeout` is for the whole answer: the socket's own limit is per read, and a
    # server sending a byte a second kept setup waiting for good.
    deadline, data = time.monotonic() + timeout, b''
    read = getattr(response, 'read1', response.read)
    while len(data) <= limit:
        if time.monotonic() > deadline:
            raise RuntimeError(
                f'{what} did not work: {url} did not answer in full within {timeout} seconds. Run setup again later.'
            )
        chunk = read(min(65536, limit + 1 - len(data)))
        if not chunk:
            break
        data += chunk
    # More than `limit` bytes, or fewer than promised, is an error: a compose file cut
    # short must never be used as if it were whole.
    promised = getattr(response, 'headers', {}).get('Content-Length')
    if len(data) > limit:
        raise RuntimeError(
            f'{what} did not work: the answer from {url} is much larger than expected, so setup did not use it. Run setup again later.'
        )
    if isinstance(promised, str) and promised.isdecimal() and len(data) < int(promised):
        raise http.client.IncompleteRead(data, int(promised) - len(data))
    return data


def _not_downloaded(exc, url, what):
    """Why a download did not reach its site, in words: a clock set wrong makes every
    certificate look not valid yet, or expired; anything else is the network."""
    reason = str(getattr(exc, 'reason', exc))
    if re.search(r'not yet valid|certificate has expired', reason, re.IGNORECASE):
        return (
            f"{what} did not work, and the error looks like this server's clock is wrong. Check the date and time with  "
            'timedatectl , let the network set them with  sudo timedatectl set-ntp true , wait a minute, then run setup again. '
            f'The error for {url}: {reason}'
        )
    return (
        f'{what} did not work: this server could not reach {url}. Check that it is connected to the internet, then run setup '
        f'again. The error: {reason}'
    )


# Images are downloaded before the apps are started: a slow connection then has hours,
# not the minutes a start may take, and a cut-off download goes on where it stopped.
PULL_SECONDS = 4 * 3600


# What compose_up says, by the number of ports or containers. {app}: the app's name.
PORTS_TAKEN = {
    'one': (
        '{app} cannot start: {ports}. {app} needs it: stop that program and keep it from starting with the server (for '
        'a service, sudo systemctl disable --now its name), then run setup again.'
    ),
    'other': (
        '{app} cannot start: {ports}. {app} needs them: stop those programs and keep them from starting with the '
        'server (for a service, sudo systemctl disable --now its name), then run setup again.'
    ),
}
NO_NETWORK = {
    'one': '{app}: {containers} was running without its network (left so by an earlier start that failed); recreating it.',
    'other': (
        '{app}: {containers} were running without their network (left so by an earlier start that failed); recreating '
        'them.'
    ),
}
IMAGE_DAMAGED = {
    'one': (
        '{app}: {containers} cannot start because its downloaded image is damaged (most likely a download cut off by '
        'a power loss): downloading it again.'
    ),
    'other': (
        '{app}: {containers} cannot start because their downloaded images are damaged (most likely a download cut off '
        'by a power loss): downloading them again.'
    ),
}
IMAGE_STILL_DAMAGED = {
    'one': (
        '{app}: {containers} still cannot start after its image was downloaded again, so this part of setup stops here. Check the '
        'drive the images are on (sudo dmesg | tail), then run setup again.'
    ),
    'other': (
        '{app}: {containers} still cannot start after their images were downloaded again, so this part of setup stops here. Check '
        'the drive the images are on (sudo dmesg | tail), then run setup again.'
    ),
}


def compose_up(base, what, log=None, timeout=900):
    """Download the images (any amount of time a slow connection needs; a download cut off
    by Ctrl+C goes on where it stopped next time) and then start the app."""
    services = compose_services(base, what)
    taken = busy_ports(base, services, what)
    if taken:
        # Docker would say only "failed to bind host port ...: address already in use".
        raise RuntimeError(
            counted(
                len(taken),
                PORTS_TAKEN,
                app=what,
                ports=listed(
                    [
                        filled('port {port} ({ip}) is in use by {holder}', port=port, ip=technical(ip), holder=holder)
                        for port, ip, holder in taken
                    ]
                ),
            )
        )
    named = services_to_pull(base, what, services)
    if named:
        if log:
            log(f'{what}: downloading the app. This can take a while on a slow connection.')
        pull_images([*base, 'pull', '--quiet', *named], what, log)
    result = checked_run([*base, 'up', '-d'], timeout, f'{what} (docker compose up)')
    lost = without_network(base, what)
    if lost:
        if log:
            log(counted(len(lost), NO_NETWORK, app=what, containers=listed([technical(name) for name in lost])))
        result = checked_run(
            [*base, 'up', '-d', '--force-recreate', '--no-deps', *lost], timeout, f'{what} (docker compose up)'
        )
    broken = damaged_images(base, what)
    if broken:
        if log:
            log(
                counted(
                    len(broken),
                    IMAGE_DAMAGED,
                    app=what,
                    containers=listed([technical(name) for name, _ in broken]),
                )
            )
        names = [name for name, _ in broken]
        download_again(base, what, services, names)
        result = checked_run(
            [*base, 'up', '-d', '--force-recreate', '--no-deps', *names], timeout, f'{what} (docker compose up)'
        )
        still = damaged_images(base, what)
        if still:
            raise RuntimeError(
                counted(
                    len(still),
                    IMAGE_STILL_DAMAGED,
                    app=what,
                    containers=listed([filled('{name} ({why})', name=technical(name), why=why) for name, why in still]),
                )
            )
    return result


# What a container says when the program its image names cannot run: the image's files
# are not what they should be. A power loss during setup's download can do this: Docker
# lists the image as complete, but the files of its last layer were lost with the
# unwritten disk cache, and the container restarts for ever with this line.
BROKEN_PROGRAM = re.compile(r'exec \S+: (?:exec format error|no such file or directory)', re.IGNORECASE)


def damaged_images(base, what, sleep=time.sleep):
    """(service, what its container said) for each container of the app that cannot start
    because its image is damaged (BROKEN_PROGRAM in its output). A container whose program
    cannot run exits at once and Docker restarts it: looked for right after the start, and
    once more after a moment when a container is not running yet."""
    docker = docker_command(base)
    for last in (False, True):
        rows = compose_rows(base, what)
        if all(row.get('State') == 'running' for row in rows):
            return []
        found = broken_containers(docker, rows)
        if found or last:
            return found
        sleep(2)  # a container still being created: let Docker start it
    return []


def docker_command(base):
    """The docker command the compose command `base` is built on."""
    return list(base[: base.index('compose')]) if 'compose' in base else ['docker']


def broken_containers(docker, rows):
    """(service, the line) for each container, among the compose rows, that is not running
    and says its program cannot run."""
    found = []
    for row in rows:
        name, container = row.get('Service'), row.get('ID') or row.get('Name')
        if not name or not container or row.get('State') == 'running':
            continue
        match = BROKEN_PROGRAM.search(container_said(docker, container))
        if match:
            found.append((name, match.group(0)))
    return sorted(found)


def container_said(docker, container):
    """The last lines of a container's output ("" when Docker cannot be asked)."""
    try:
        said = subprocess.run(
            [*docker, 'logs', '--tail', '20', container],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    return (said.stdout or '') + (said.stderr or '')


def download_again(base, what, services, names):
    """Remove the containers and the images of `names` (the app's services) and download
    the images anew: Docker keeps a damaged image as complete, so a plain pull would
    change nothing."""
    docker = docker_command(base)
    checked_run([*base, 'rm', '-sf', *names], 300, f'{what} (docker compose rm)')
    images = sorted({str(services.get(name, {}).get('image') or '') for name in names} - {''})
    if images:
        checked_run([*docker, 'image', 'rm', '-f', *images], 300, f'{what} (docker image rm)')
    pull_images([*base, 'pull', '--quiet', *names], what)


def compose_services(base, what):
    """The app's services as docker compose resolves them."""
    shown = checked_run([*base, 'config', '--format', 'json'], 120, f'{what} (docker compose config)')
    try:
        return json.loads(shown.stdout or '{}').get('services') or {}
    except ValueError:
        raise RuntimeError(
            f'{what}: Docker gave no answer setup can read about its settings files. Run setup again.'
        ) from None


def port_taken(ip, port, protocol='tcp'):
    """Binding this address as Docker would fails: another program listens there."""
    kind = socket.SOCK_DGRAM if protocol == 'udp' else socket.SOCK_STREAM
    with socket.socket(socket.AF_INET6 if ':' in ip else socket.AF_INET, kind) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a closing connection is no holder
        try:
            probe.bind((ip, port))
        except OSError as exc:
            return exc.errno == errno.EADDRINUSE
    return False


def port_holder(port, protocol='tcp', docker=('docker',)):
    """Who listens on this port, for a person to find it: a program and its process, or
    the Docker container publishing it."""
    try:
        shown = subprocess.run(
            ['ss', '-Hlunp' if protocol == 'udp' else '-Hltnp', f'sport = :{port}'],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        shown = ''
    found = re.search(r'users:\(\("([^"]+)",pid=(\d+)', shown)
    if not found:
        return 'another program'
    if found.group(1) == 'docker-proxy':
        try:
            names = subprocess.run(
                [*docker, 'ps', '--filter', f'publish={port}', '--format', '{{.Names}}'],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            ).stdout.split()
        except (OSError, subprocess.SubprocessError):
            names = []
        if not names:
            return 'another Docker container'
        return counted(len(names), DOCKER_CONTAINERS, names=listed([technical(name) for name in names]))
    return f'{found.group(1)} (process {found.group(2)})'


# The Docker containers that hold a port, by their number.
DOCKER_CONTAINERS = {'one': 'the Docker container {names}', 'other': 'the Docker containers {names}'}


def compose_rows(base, what):
    """The app's containers as docker compose ps lists them (a dict each)."""
    shown = checked_run([*base, 'ps', '--format', 'json'], 60, f'{what} (docker compose ps)').stdout or ''
    try:
        rows = json.loads(shown)  # an older Compose: one JSON list
        rows = rows if isinstance(rows, list) else [rows]
    except ValueError:  # a newer one: a JSON object per line
        rows = [json.loads(line) for line in shown.splitlines() if line.strip().startswith('{')]
    return [row for row in rows if isinstance(row, dict)]


def without_network(base, what):
    """Services whose running container has no network at all. A start that failed while
    Docker set up its networking (a port in use, say) can leave the container that way,
    and Docker 29 goes on starting it without one: the app runs, but nothing can reach it.
    No NekoServer app runs without a network: qBittorrent behind the download VPN runs in
    the VPN container's (network_mode "container:..."), which is no network of its own."""
    docker = list(base[: base.index('compose')]) if 'compose' in base else ['docker']
    lost = []
    for row in compose_rows(base, what):
        if row.get('State') != 'running' or not (row.get('ID') or row.get('Name')):
            continue
        try:
            shown = subprocess.run(
                [
                    *docker,
                    'inspect',
                    '--format',
                    '{{len .NetworkSettings.Networks}} {{.HostConfig.NetworkMode}}',
                    row.get('ID') or row.get('Name'),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        count, _, mode = shown.stdout.strip().partition(' ')
        if shown.returncode == 0 and count == '0' and not mode.startswith('container:'):
            lost.append(row.get('Service'))
    return sorted(name for name in lost if name)


def busy_ports(base, services, what):
    """[(port, address, holder)] for the ports these services publish that another program
    holds now. The app's own running containers hold theirs: those are left out, also when
    a new release moves a port to another of the app's services (`up` frees it)."""
    wanted = [
        (name, p)
        for name, service in sorted(services.items())
        for p in (service.get('ports') or [])
        if isinstance(p, dict) and p.get('published')
    ]
    if not wanted:
        return []
    rows = [row for row in compose_rows(base, what) if row.get('State') == 'running']
    running = {row.get('Service') for row in rows}
    own = {
        int(publisher['PublishedPort'])
        for row in rows
        for publisher in (row.get('Publishers') or [])
        if isinstance(publisher, dict) and str(publisher.get('PublishedPort', '')).isdecimal()
    }
    docker = tuple(base[: base.index('compose')]) if 'compose' in base else ('docker',)
    taken = []
    for name, p in wanted:
        ip, port, protocol = p.get('host_ip') or '0.0.0.0', int(p['published']), p.get('protocol') or 'tcp'  # nosec B104  # the default address for testing whether a port is free (bound and closed at once), not a server
        if name not in running and port not in own and port_taken(ip, port, protocol):
            taken.append((port, ip, port_holder(port, protocol, docker)))
    return taken


def services_to_pull(base, what, services=None, present=None):
    """The services whose image must be downloaded: only one not on this PC yet (an app
    set up for the first time). Setup never downloads a newer image for an app that is
    already there (a named one, lscr.io/...:latest, say): that would update the app
    outside the monthly update, which first takes the snapshot it can roll back to and
    tests the new version (MONTHLY-MAINTENANCE.md). After a monthly update, maintenance
    pins each service to the exact image it tested (sha256:...): such an image cannot be
    downloaded by its ID ("pull access denied for sha256"), and must already be on this
    PC, which is checked instead. `present(image)`: whether Docker has it (tests)."""
    if services is None:
        services = compose_services(base, what)
    docker = list(base[: base.index('compose')]) if 'compose' in base else ['docker']
    if present is None:

        def present(image):
            return (
                subprocess.run(
                    [*docker, 'image', 'inspect', image], capture_output=True, text=True, timeout=60, check=False
                ).returncode
                == 0
            )

    named = []
    for name, service in sorted(services.items()):
        image = str(service.get('image') or '')
        if image.startswith('sha256:'):
            if not present(image):
                raise RuntimeError(
                    f'{what} cannot start: the version an app update chose for {name} ({image[:19]}...) is no longer on this '
                    'server. Run the monthly check again with  sudo systemctl start nekoserver-maintenance.service , or take '
                    f'"{name}" out of maintenance-images.json beside its compose.yaml, then run setup again.'
                )
        elif not image or not present(image):
            named.append(name)
    return named


# A registry that is limiting requests ("toomanyrequests"), or a connection that drops
# part-way, answers like this. Each is worth waiting for and trying again.
TRANSIENT_PULL = (
    'toomanyrequests',
    'too many requests',
    'tls handshake timeout',
    'unexpected eof',
    # A registry closing the connection mid-answer: Docker ends its message with ": EOF".
    ': eof',
    'i/o timeout',
    'context deadline exceeded',
    'connection reset',
    'temporary failure',
    'service unavailable',
    'bad gateway',
    'gateway timeout',
    '502',
    '503',
    '504',
)
PULL_RETRY_WAITS = (30, 60, 120, 240, 480)


def pull_images(argv, what, log=None, waits=PULL_RETRY_WAITS, sleep=time.sleep):
    """docker compose pull, tried again after a wait when the registry is limiting
    requests or the connection dropped (several apps pull at setup, from the same
    registries). Other failures, and one that keeps failing, raise."""
    for attempt, wait in enumerate((*waits, None)):
        try:
            return checked_run(argv, PULL_SECONDS, f'{what} (docker compose pull)')
        except RuntimeError as exc:
            said = str(exc).lower()
            if wait is None or not any(mark in said for mark in TRANSIENT_PULL):
                raise
            if log:
                reason = next((line.strip() for line in reversed(str(exc).splitlines()) if line.strip()), '')
                log(
                    f'{what}: the download did not go through. The download site is busy, or the connection dropped. Setup '
                    f'tries again in {wait} seconds (attempt {attempt + 1} of {len(waits)}). The error: {reason[-160:]}'
                )
            sleep(wait)


def output_within(argv, seconds, start=subprocess.Popen, now=time.monotonic, sleep=time.sleep):
    """(exit code, what it printed) of `argv`, or None when it does not end within
    `seconds`. For a look at a folder a shared folder may hold: one mounted hard (as setup
    mounts them) holds every look while the NAS is away, so only this child waits; it is
    killed, never waited for (it may stay stuck until the share answers). For short
    answers only (a path, a word)."""
    try:
        child = start(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return None
    deadline = now() + seconds
    while child.poll() is None:
        if now() >= deadline:
            child.kill()
            with contextlib.suppress(AttributeError, OSError):
                child.stdout.close()
            return None
        sleep(0.05)
    said = child.stdout.read() if getattr(child, 'stdout', None) else ''
    return child.returncode, said


def answered_within(argv, seconds, start=subprocess.Popen, now=time.monotonic, sleep=time.sleep):
    """The exit code of `argv`, or None when it does not end within `seconds` (output_within)."""
    found = output_within(argv, seconds, start, now, sleep)
    return None if found is None else found[0]


# The filesystems whose folders can stop answering (a NAS that is away), and the
# automounts that become one when first used.
NETWORK_FILESYSTEMS = ('nfs', 'nfs4', 'cifs', 'smb3', 'smbfs', 'fuse.sshfs', 'autofs')
MOUNTINFO = Path('/proc/self/mountinfo')
# How long a share that did not answer counts as away without being asked again: one
# setup run asks about the same folder many times, and each try waits its full limit.
AWAY_FOR = 60
_ASKED = {}  # (what, path) -> (answer, when): real paths for the run, "no answer" for AWAY_FOR


def mount_table(table=None):
    """(mount point, filesystem type) of every mount on this PC, from the kernel's mount
    table (a file in /proc, never a look at a folder). None when it can't be read."""
    try:
        text = (table or MOUNTINFO).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    found = []
    for line in text.splitlines():
        mine, _, theirs = line.partition(' - ')
        fields, kind = mine.split(), theirs.split()[:1]
        if len(fields) > 4 and kind:
            found.append((re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]), kind[0]))
    return found


def network_mounts(table=None):
    """The mount points of network filesystems (and automounts) on this PC, from the
    kernel's mount table (never a look at a share). None when it can't be read."""
    mounts = mount_table(table)
    return None if mounts is None else [point for point, kind in mounts if kind in NETWORK_FILESYSTEMS]


def is_mount_point(path, table=None):
    """Something is mounted at `path`, as the kernel's mount table says. os.path.ismount
    looks at the folder itself, and on a share that stopped answering that look waits
    for as long as the share is away, past any time limit of the caller's.
    os.path.ismount only when the table can't be read."""
    mounts = mount_table(table)
    if mounts is None:
        return os.path.ismount(path)
    return os.path.normpath(str(path)) in {point for point, _ in mounts}


def mounted_here(path):
    """A drive, or a folder of one, is mounted at `path`: what the folder itself says
    (os.path.ismount) or what the kernel's mount table says. The apps kept in a folder of
    the disk Linux runs from are a folder bound in place on the same filesystem, which
    os.path.ismount does not call a mount on ext4 (Debian, Ubuntu); on Btrfs the folder
    is a subvolume, which it does call one. The kernel's table sees both."""
    return os.path.ismount(path) or is_mount_point(path)


def on_a_share(path, table=None):
    """`path` is at or under a network mount (or that can't be told): a look at it may wait."""
    mounts = network_mounts(table)
    shown = str(path)
    return mounts is None or any(shown == m or shown.startswith(m.rstrip('/') + '/') for m in mounts)


def recently_away(path, now=time.monotonic):
    """A look at `path` got no answer less than AWAY_FOR seconds ago."""
    kept = _ASKED.get(('away', str(path)))
    return bool(kept) and now() - kept[1] < AWAY_FOR


def real_path(path, seconds=15, table=None, ask=None):
    """os.path.realpath(path). On a share, asked by a child with a time limit (a share
    that is away holds every look at its folders, the share's own folder too) and kept
    for the run: None when no answer came (then not asked again for AWAY_FOR seconds).
    A path on this PC's own drives is resolved directly."""
    if not on_a_share(path, table):
        return os.path.realpath(path)
    kept = _ASKED.get(('real', str(path)))
    if kept:
        return kept[0]
    if recently_away(path):
        return None
    found = (ask or output_within)(['realpath', '-m', '--', str(path)], seconds)
    if found is None or found[0] != 0:
        _ASKED[('away', str(path))] = (None, time.monotonic())
        return None
    answer = found[1].rstrip('\n') or None
    _ASKED[('real', str(path))] = (answer, time.monotonic())
    return answer


def folder_answers(path, seconds=15, table=None):
    """`path` is a folder, and answers within `seconds`. On a share, asked by a child
    looking into it (`path/.`, so an automount is mounted by the look); one that did not
    answer is not asked again for AWAY_FOR seconds. A folder on this PC's own drives is
    looked at directly."""
    if not on_a_share(path, table):
        return os.path.isdir(path)
    if recently_away(path):
        return False
    answered = answered_within(['test', '-d', str(path) + '/.'], seconds)
    if answered is None:
        _ASKED[('away', str(path))] = (None, time.monotonic())
    return answered == 0


def findmnt(columns, target, by='--mountpoint', run=None, timeout=10):
    """findmnt's columns for the mount in effect at target: with mounts stacked on one
    folder it lists them oldest first, and the last one is the one in use. None when
    nothing is mounted there (or findmnt can't say)."""
    try:
        result = (run or subprocess.run)(
            ['findmnt', '-n', '-o', columns, by, str(target)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in (result.stdout or '').splitlines() if line.strip()]
    return lines[-1] if result.returncode == 0 and lines else None


def checked_run(argv, timeout, what=None):
    """Run a command that must succeed. A failure raises RuntimeError with the command's
    own last words, so the setup log says why (not just "exit status 1")."""
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(
            filled(
                '{what} did not work. Run setup again. If this comes back, a helper needs what {program} said: {said}',
                what=what or technical(argv[0]),
                program=technical(argv[0]),
                said=technical(last_words(result.stderr or result.stdout)),
            )
        )
    return result


def last_words(output, limit=500):
    """The last lines of a command's output, up to about `limit` characters, cut only at
    a line boundary (a cut mid-line would give messages like "rror toomanyrequests")."""
    lines = [line.rstrip() for line in (output or '').strip().splitlines() if line.strip()]
    kept = []
    for line in reversed(lines):
        if kept and sum(len(k) + 1 for k in kept) + len(line) > limit:
            break
        kept.insert(0, line[-limit:])
    return '\n'.join(kept) or 'no details'


def atomic_write(path, payload, mode=0o600):
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written only where its real path is the path asked for: a link on the way is refused.
    real = os.path.realpath(path)
    if not real.startswith(os.sep) or real != os.path.abspath(path):
        raise RuntimeError(f'Refusing symlink path: {path}')
    # The folder is opened once (never through a link) and the file made and renamed in
    # it, not by path again: a folder swapped for a link after the check is not followed.
    folder = os.open(os.path.dirname(real), FOLDER_FLAGS)
    try:
        atomic_write_at(folder, os.path.basename(real), payload, mode)
    finally:
        os.close(folder)


def atomic_write_at(folder, name, payload, mode=0o600, owner=None):
    """atomic_write for `name` in an open folder (its fd): the temporary file is made,
    given to `owner` (uid, gid) when named, and renamed relative to that folder."""
    temp = f'.{name}-{os.urandom(4).hex()}'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=folder)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            if owner:
                os.fchown(stream.fileno(), *owner)
            stream.write(payload.encode('utf-8') if isinstance(payload, str) else payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)  # the new name survives a power cut
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=folder)


def open_folder_below(root, parts, make=0, owner=None):
    """The folder root/parts... opened (an fd the caller closes), one part at a time from
    the one before, never through a link. For root writing into a folder an app's account
    owns: that account could swap a part for a link between a check of the path and a
    write by path; opened this way, a link is refused (OSError). The last `make` parts are
    made when missing, given to `owner` (uid, gid) when named."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for index, part in enumerate(parts):
            if index >= len(parts) - make:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o755, dir_fd=fd)
                    if owner:
                        os.chown(part, *owner, dir_fd=fd, follow_symlinks=False)
            found = os.open(part, FOLDER_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = found
    except BaseException:
        os.close(fd)
        raise
    return fd


def atomic_json(path, payload):
    atomic_write(path, json.dumps(payload, indent=2) + '\n')


# ---- The media apps, a part of their own --------------------------------------------------
# The media apps (setup's first page; guided_setup.choose_media_apps without it): Jellyfin with Seerr, the
# apps that find and download (Sonarr, Radarr, Lidarr, Prowlarr, qBittorrent), Immich,
# Navidrome, video on the graphics chip and the hourly app check. The answer
# is "wanted" under "media_apps"; nothing there means yes, as older servers have them all.
# Every step that looks after these apps asks the two functions below,
# never media.services or photos.deploy_immich alone.
MEDIA_SECTION = 'media_apps'
# The media apps come in three groups, each chosen on its own: any combination, none and
# photos alone included. Saved as "photos", "movies" and "music" under "media_apps"; one
# not chosen yet is on. "wanted": false (the older single yes/no, or a settings file
# written by hand) switches off every group that
# has no answer of its own. Which apps a group holds is in shared.json ("groups"): an
# app is set up when every group it names is on.
MEDIA_GROUPS = ('photos', 'movies', 'music')
GROUP_NAMES = {
    'photos': 'Photos (Immich)',
    'movies': 'Films and shows (Jellyfin)',
    'music': 'Music (Navidrome)',
}
# Finding and downloading is part of its group, as people expect: Movies and shows is Jellyfin with
# Seerr, Sonarr and Radarr; Music is Navidrome with Lidarr; Prowlarr and qBittorrent,
# which those need, come with either. Each of the two groups has one small switch, "Also
# find and download new ones", saved as "movies_downloads" and "music_downloads" beside
# the groups and on unless switched off: off leaves Jellyfin, or Navidrome, alone.
# "downloads" is not saved: it says whether any finding and downloading is set up.
FINDING = {'movies': 'movies_downloads', 'music': 'music_downloads'}
DOWNLOADS = 'downloads'
APP_GROUPS = {app['id']: tuple(app.get('groups', ())) for app in SHARED['apps']}


def server_exists(config):
    """This PC has a NekoServer server already: one of its schedules is installed (on the
    system disk, so it is seen with the app drive unplugged too), or Docker's folder is
    on the app drive. Not so on a PC setup runs on for the first time."""
    try:
        if any(SYSTEMD_UNITS.glob('nekoserver-*')):
            return True
    except OSError:
        pass
    # The app drive's folder comes from the settings: looked at only once it is proved to
    # be a mount folder, and Docker's folder to lie inside it with every link followed.
    try:
        data = os.path.realpath(mount_path(config.get('data_mount') or '/srv/nekoserver'))
    except (RuntimeError, ValueError, TypeError):
        return False
    engine = os.path.realpath(os.path.join(data, 'docker-engine'))
    return engine.startswith(data + os.sep) and os.path.isdir(engine)


def media_group_chosen(config, group):
    """This group has an answer: its own, or the one yes/no for all of them."""
    section = config.get(MEDIA_SECTION)
    return isinstance(section, dict) and (
        isinstance(section.get(group), bool) or isinstance(section.get('wanted'), bool)
    )


def media_group(config, group):
    """The group is part of this server: its own answer, else on unless "wanted" is false."""
    section = config.get(MEDIA_SECTION)
    if group == DOWNLOADS:
        return any(media_group(config, of) and media_group(config, switch) for of, switch in FINDING.items())
    if group in FINDING.values():
        # On unless switched off (its group decides the rest: an app needs both).
        return not (isinstance(section, dict) and section.get(group) is False)
    if not isinstance(section, dict):
        return True
    if isinstance(section.get(group), bool):
        return section[group]
    return section.get('wanted') is not False


def media_apps_wanted(config):
    """Any of the media groups is part of this server."""
    return any(media_group(config, group) for group in MEDIA_GROUPS)


# The kinds of files on a drive, as drive_holds names them, in the order it names them.
HELD_WORDS = (
    ('photos', 'your photos'),
    ('music', 'your music'),
    ('movies', 'your films and shows'),
    ('cloud', 'your Nextcloud files'),
)


def held_on(config, drive):
    """The kinds of files this server keeps on `drive` ('ssd' or 'media'), in words, as the
    settings place them now (location; its default where nothing was chosen yet)."""
    kept = {
        'photos': media_group(config, 'photos'),
        'music': media_group(config, 'music'),
        'movies': media_group(config, 'movies'),
        'cloud': nextcloud_enabled(config),
    }
    found = []
    for what, words in HELD_WORDS:
        try:
            where = location(config, what)
        except RuntimeError:
            where = LOCATIONS[what][0]
        if kept[what] and where == drive:
            found.append(words)
    return found


def drive_holds(config, key):
    """What goes on the drive of this role ('data_ssd', 'media_hdd', 'usb'), naming only
    what this server has (never "photos" with Photos off) and where the settings really
    put it (photos and music go to the media drive on a server whose apps drive is small)."""
    if key == 'data_ssd':
        return listed(['your apps', *held_on(config, 'ssd')])
    if key == 'media_hdd':
        return listed([*held_on(config, 'media'), 'the backups'])
    copied = ['photos'] * immich_wanted(config) + [NEXTCLOUD_FILES] * nextcloud_enabled(config)
    return 'the weekly USB copy of your ' + (listed(copied) or 'files')


def app_wanted(config, app):
    """Every group the app belongs to is on (an app in no group is not a media app)."""
    return all(media_group(config, group) for group in APP_GROUPS.get(app, ()))


# Said wherever setup adds sources the apps fetch from: the download sources in Prowlarr,
# and the subtitle sources in Bazarr.
SOURCES_ADVICE = 'Use only providers and content you are authorized to access.'
# Automatic subtitles (SUBTITLES.md) come with Sonarr and Radarr, "as a must" for 2.0: Bazarr
# is counted whenever either of them is set up, whatever media.services lists, so a server
# whose saved list predates Bazarr (1.2.10, any 2.0 release candidate) gets it by its next
# setup run, upgrade or Add apps, with no change to its settings. Only with Jellyfin (the
# owner's rule: a server without Jellyfin is not given it, nor its subtitles); a list
# written by hand can hold Sonarr or Radarr without it. The one way to leave it out is the
# hidden setting "wanted": false under SUBTITLES. Mirrored by the runtime (common.rs
# media_services).
SUBTITLES = 'subtitles'
SUBTITLE_APP = 'bazarr'
SUBTITLE_SOURCES = ('sonarr', 'radarr')
SUBTITLE_PLAYER = 'jellyfin'


def subtitles_wanted(config):
    """The subtitles are not switched off by hand ("wanted": false under "subtitles")."""
    section = config.get(SUBTITLES)
    return not (isinstance(section, dict) and section.get('wanted') is False)


def listed_media_apps(config, listed):
    """`listed` (a media.services list) as setup reads it: Bazarr added when Jellyfin and
    Sonarr or Radarr are on it and the subtitles are not switched off, else taken off."""
    others = [app for app in listed if app != SUBTITLE_APP]
    if not (subtitles_wanted(config) and SUBTITLE_PLAYER in others and set(others) & set(SUBTITLE_SOURCES)):
        return others
    return list(listed) if SUBTITLE_APP in listed else [*others, SUBTITLE_APP]


def media_services(config):
    """The media apps set up: those in media.services whose groups are on (none with
    every group off), Bazarr with Sonarr or Radarr (SUBTITLES). One left out is stopped by
    the media step, and its data kept."""
    wanted = [app for app in config.get('media', {}).get('services', []) if app_wanted(config, app)]
    return listed_media_apps(config, wanted)


# Which Navidrome login the person is given. Navidrome has two: the administrator, and a
# "listener" that is not one, which the music check signs in with (a login with the
# least rights is the safer one to keep a token of).
# - A server whose logins were made by the App passwords step: the administrator, as in
#   every other app ("your_login": "administrator" under "music"). The listener is then
#   NekoServer's own checking account.
# - An older server, where the person was given the listener for their phone: the
#   listener stays the one the guides give for phones, as
#   they are signed in with it and Navidrome keeps playlists and favourites per
#   account; the guides name both logins. Nothing is switched silently.
ADMINISTRATOR = 'administrator'


def navidrome_login(config):
    """The saved login (account_store's name) the person signs in to Navidrome with."""
    music = config.get('music')
    yours = music.get('your_login') if isinstance(music, dict) else None
    return 'navidrome' if yours == ADMINISTRATOR else 'navidrome_listener'


def media_apps_installed(config):
    """The media apps this server already has, Immich among them: those whose Compose
    file is on the SSD. None on a new server (or before the SSD is mounted)."""
    return [app for app in (*MEDIA_APPS, 'immich') if app_installed(config, app)]


def app_installed(config, app):
    """Whether setup has set up `app` on this server: its Compose file is on the apps drive,
    whether the app runs now or not (collect.rs app_state goes by the same file)."""
    data = os.path.realpath(mount_path(config['data_mount']))
    # The SSD's path comes from the settings file: a file is looked at only once it
    # is proved to lie on the SSD with every link followed.
    manifest = os.path.realpath(os.path.join(data, 'compose', app, 'compose.yaml'))
    return manifest.startswith(data + os.sep) and os.path.isfile(manifest)


# The steps that are only about the media apps: with them left out each one sets nothing
# up (and stops or retires what it set up before), and nothing checks them afterwards.
MEDIA_STEPS = (
    'media',
    'photos',
    'photo_preservation',
    'hardware_video',
    'onboarding',
    'music',
    'music_backup',
    'media_monitor',
    'app_backup',
)
# ... and the ones that are about one group alone.
GROUP_STEPS = {
    'photos': ('photos', 'photo_preservation'),
    'movies': (),
    'music': ('music', 'music_backup'),
}


def apps_to_connect(config):
    """There are apps for the connecting step (onboarding) and the hourly check of them
    (media_monitor) to work on: Jellyfin and its libraries, or the download apps."""
    return media_group(config, 'movies') or media_group(config, DOWNLOADS)


def media_steps_left_out(config):
    """The steps that set nothing up on this server because their group is off: a
    group's own steps, and with every group off all the media steps."""
    if not media_apps_wanted(config):
        return set(MEDIA_STEPS)
    left = {step for group in MEDIA_GROUPS if not media_group(config, group) for step in GROUP_STEPS[group]}
    return left if apps_to_connect(config) else left | {'onboarding', 'media_monitor'}


def immich_wanted(config):
    """Immich is set up: photos.deploy_immich, and the Photos group not left out."""
    return media_group(config, 'photos') and config.get('photos', {}).get('deploy_immich') is True


def cards_enabled(config):
    """Backup cards are switched on (setup's first page, explanations.EXTRAS
    "backup_cards"). Off without an answer (an older server has none)."""
    import explanations

    return explanations.extra_state(config, explanations.EXTRA_BY_ID['backup_cards']) is True


def nest_enabled(config):
    """Family Nest is switched on (setup's first page, explanations.EXTRAS
    "family_nest"). Off without an answer (an older server has none)."""
    import explanations

    return explanations.extra_state(config, explanations.EXTRA_BY_ID['family_nest']) is True


def cards_settings(config):
    """What the runtime's card job, the control service and the dashboard collector are
    told about backup cards, or None while they are off: then the files they read stay
    exactly as before (an upgrade changes nothing until the switch is on). The sources
    are the ones CARD-RECOVERY.md promises: Immich's originals and Nextcloud's files."""
    if not cards_enabled(config):
        return None
    return {'enabled': True, 'immich': immich_wanted(config), 'nextcloud': nextcloud_enabled(config)}


def nextcloud_enabled(config):
    """Nextcloud is set up, read the one way everything reads it: on unless its "enabled"
    is false, as modules/nextcloud.py runs it (and config_checks.nextcloud_default writes
    a missing one in as true). Read as off, a missing "enabled" would leave a running
    Nextcloud out of the dashboard, the capacity notes and the weekly USB copy. Off too while
    its files are still to come back from a lost drive: nothing then starts it, opens its
    address or backs up what it lacks (modules/nextcloud.py closed_until_files_are_back)."""
    return nextcloud_chosen(config) and not files_awaited('cloud')


def nextcloud_chosen(config):
    """The settings have Nextcloud on, also while it is closed (files_awaited)."""
    section = config.get('nextcloud')
    return not (isinstance(section, dict) and section.get('enabled') is False)


# The files that come back after their drive was lost, one line per kind (lost_files.py).
RESTORING_LIST = Path(SHARED['storage_jobs']['state']) / SHARED['storage_jobs']['restoring']
RESTORING_FORMAT = SHARED['storage_jobs']['restoring_format']
# A line's states: not back yet (the first three), in their place but the app not told yet,
# and back with the app told.
FILES_WAITING, FILES_COPYING, FILES_FAILED = 'waiting', 'copying', 'failed'
FILES_PLACED, FILES_BACK = 'placed', 'done'
NOT_BACK = (FILES_WAITING, FILES_COPYING, FILES_FAILED)


def restoring_state(kind, path=None):
    """How far the files of `kind` are on their way back (the state of their line), or None when
    none are awaited. A list that is there and cannot be read counts as "not back yet": an app
    is never opened without its files because of it."""
    path = Path(path or RESTORING_LIST)
    saved = read_journal(path, RESTORING_FORMAT)
    lines = saved.get('lines') if saved else None
    if not isinstance(lines, list):
        return FILES_FAILED if os.path.lexists(path) else None
    return next((line.get('state') for line in lines if isinstance(line, dict) and line.get('kind') == kind), None)


def files_awaited(kind, path=None):
    """The drive with the files of `kind` was lost, and they are not back on the new one yet."""
    return restoring_state(kind, path) in NOT_BACK


# The optional questions setup asks (the media apps, the backup times, and when it
# connects the media apps), by the key their last answer is kept under, and the words
# the next run shows them with.
OPTIONAL_QUESTIONS = {
    MEDIA_SECTION: 'Media apps',
    'backup_times': 'Backup times',
    'indexers': 'Download sources (Prowlarr)',
    'playback': 'Playback test',
}


def optional_answers_file(data_mount):
    """Where setup keeps the last answer to each optional question. No secrets: how many
    sources were added, which indexers were chosen, whether the playback test was done."""
    return Path(data_mount) / 'config' / 'onboarding-answers.json'


def optional_answers(data_mount):
    """The last answers by question, or {} when none were kept yet (or the file can't be read)."""
    file = optional_answers_file(data_mount)
    # The SSD's path comes from the settings file: the answers are read only from a file
    # that lies inside it once every link is followed.
    if not os.path.realpath(file).startswith(os.path.realpath(data_mount) + os.sep):
        return {}
    kept = json_object(file)
    return {key: value for key, value in kept.items() if key in OPTIONAL_QUESTIONS and isinstance(value, str)}


def remember_answer(data_mount, question, text):
    """Keep the answer just given to an optional question, so that the next setup run
    shows it and asks again only when the person wants to change it."""
    kept = optional_answers(data_mount)
    kept[question] = str(text)[:200]
    path = optional_answers_file(data_mount)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, kept)


# ---- When the backups run (one place, asked by setup) ---------------------------------
# The three times a person chooses: "backup_times" in the settings file, asked at the
# drives step (guided_setup.choose_backup_times). Every timer is written from them (job_times).
BACKUP_TIMES = 'backup_times'
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
DAILY_DEFAULT = '04:15'  # the media apps' snapshot; the other nightly jobs keep their distance from it
WEEKLY_DAY_DEFAULT, WEEKLY_DEFAULT = 'Sun', '03:00'  # the USB copy of the photos and Nextcloud files
# How the photo originals and Immich's database are copied (photos.backup_schedule):
# "weekly", one weekly job before the USB copy, or "legacy", an archive every few minutes
# and a nightly database copy. A settings file without the switch gets the template's.
PHOTO_SCHEDULE_DEFAULT = 'weekly'


def photo_schedule(config):
    """The photo backup schedule the settings choose (PHOTO_SCHEDULE_DEFAULT when unset)."""
    photos = config.get('photos')
    return photos.get('backup_schedule', PHOTO_SCHEDULE_DEFAULT) if isinstance(photos, dict) else PHOTO_SCHEDULE_DEFAULT


MONTHLY_DEFAULT = '02:30'  # the monthly check on the 1st, and the weekly app updates
# How far from the daily time each nightly job starts (minutes), so they never start in
# the same minute: the music copy first, then the app snapshot, then this PC's own
# settings. The Immich database copy of the old daily photo schedule goes two hours before.
NIGHTLY_OFFSETS = {'music': -30, 'app': 0, 'host': 60, 'photo_database': -120, 'cards': 120}
# The backup cards go an hour after the last of them (this PC's settings), so the
# copy onto a card never waits for the jobs' lock behind a nightly backup.
# In the weekly photo schedule the Immich database copy goes just before the USB copy,
# which takes it along (Sunday 02:15 before 03:00).
DATABASE_BEFORE_USB = 45
# ASCII: in Python \d is any Unicode digit, and a time written in other digits
# (Arabic-Indic, say) would reach the timers' OnCalendar, which systemd cannot read.
TIME_OF_DAY = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d', re.ASCII)


def valid_time(text):
    """True for "HH:MM" on a 24-hour clock."""
    return isinstance(text, str) and TIME_OF_DAY.fullmatch(text) is not None


def typed_time(text):
    """A time of day as typed at a question, "2:30" or "02:30", as "HH:MM" (the form the
    settings keep and everything reads); None when it is no time of day."""
    if not isinstance(text, str):
        return None
    padded = '0' + text if re.fullmatch(r'\d:\d\d', text, re.ASCII) else text
    return padded if valid_time(padded) else None


def minutes_later(time, minutes):
    """ "HH:MM" shifted by `minutes` (negative for earlier), going round midnight."""
    hours, mins = (int(part) for part in time.split(':'))
    total = (hours * 60 + mins + minutes) % (24 * 60)
    return f'{total // 60:02d}:{total % 60:02d}'


def day_before_if_wrapped(day, time, minutes):
    """The weekday a job lands on when it runs `minutes` from `time` on `day`: the day
    before when the shift goes back past midnight (Sun 00:20 less 45 minutes is Sat 23:35),
    the day after when it goes forward past it."""
    hours, mins = (int(part) for part in time.split(':'))
    days = (hours * 60 + mins + minutes) // (24 * 60)
    return WEEKDAYS[(WEEKDAYS.index(day) + days) % 7]


# How far the Immich database copy moves earlier at a time, when its usual time before the
# USB copy is skipped by a clock change (database_offset).
CLOCK_CHANGE_STEP = 15


def clock_change_skips(time, zone, on_day=lambda date: True, today=None):
    """The first date of the coming year, among those `on_day` accepts (every day unless
    given), on which `time` (HH:MM) does not exist in `zone`, or None: the night the clocks
    go forward skips it (02:30 on the last Sunday of March in Berlin), and systemd then
    runs a job set for it not that night but at its next time. `today`: where the year
    starts (tests)."""
    import datetime as dt
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        place = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    hours, mins = (int(part) for part in time.split(':'))
    start = today or dt.date.today()
    for ahead in range(366):
        date = start + dt.timedelta(days=ahead)
        if not on_day(date):
            continue
        local = dt.datetime(date.year, date.month, date.day, hours, mins)
        there = local.replace(tzinfo=place).astimezone(dt.timezone.utc).astimezone(place)
        if there.replace(tzinfo=None) != local:
            return date
    return None


def on_weekday(day):
    """For clock_change_skips: the dates that fall on weekday `day` ("Sun")."""
    return lambda date: WEEKDAYS[date.weekday()] == day


def skipped_by_clock_change(day, time, zone, today=None):
    """Whether `time` (HH:MM) on weekday `day` does not exist on one such day of the coming
    year in `zone` (02:15 on a Sunday in March in New York and in Berlin): systemd then
    runs a job set for it a week later, not that day."""
    return clock_change_skips(time, zone, on_weekday(day), today) is not None


def earlier_past_clock_change(day, time, offset, zone, today=None):
    """`offset` (minutes from `time` on weekday `day`), made earlier by CLOCK_CHANGE_STEP
    until the time it lands on is not skipped by a clock change in `zone`."""
    while offset > -24 * 60 and skipped_by_clock_change(
        day_before_if_wrapped(day, time, offset), minutes_later(time, offset), zone, today
    ):
        offset -= CLOCK_CHANGE_STEP
    return offset


def database_offset(day, time, zone, today=None):
    """Minutes from the USB copy (weekday `day` at `time`) to its Immich database copy: 45
    before it, or earlier still when that time is skipped by a clock change in `zone`. The
    copy would be skipped that week and the USB drive would get the week-old one (Sunday
    02:15, before the default 03:00, becomes 01:45 in New York or Berlin)."""
    return earlier_past_clock_change(day, time, -DATABASE_BEFORE_USB, zone, today)


# The Immich database copy's time in the older settings template, which nobody was
# asked about: on those servers it is still written in the settings, as
# photos.database_backup_time, and is skipped by the clock change like the one above.
DATABASE_TIME_BEFORE_0_48 = '02:15'


def backup_times(config):
    """The times setup asked for: {'daily', 'weekly_day', 'weekly', 'monthly'}, checked, or
    None when the settings file has none (an older one): each job then keeps the time
    its own setting named (job_times)."""
    chosen = config.get(BACKUP_TIMES)
    if chosen is None:
        return None
    if not isinstance(chosen, dict):
        raise RuntimeError(
            '"backup_times" in my-config.json must be a group of settings with "daily", "weekly_day", "weekly" and "monthly". '
            'Setup stops until it is fixed.'
        )
    times = {
        'daily': chosen.get('daily', DAILY_DEFAULT),
        'weekly_day': chosen.get('weekly_day', WEEKLY_DAY_DEFAULT),
        'weekly': chosen.get('weekly', WEEKLY_DEFAULT),
        'monthly': chosen.get('monthly', MONTHLY_DEFAULT),
    }
    for key in ('daily', 'weekly', 'monthly'):
        if not valid_time(times[key]):
            raise RuntimeError(
                filled(
                    '"{key}" under "backup_times" in my-config.json must be a time of day as HH:MM, not {value}. Setup '
                    'stops until it is fixed.',
                    key=technical(key),
                    value=technical(repr(times[key])),
                )
            )
    if times['weekly_day'] not in WEEKDAYS:
        raise RuntimeError(
            filled(
                '"weekly_day" under "backup_times" in my-config.json must be one of {days}. Setup stops until it is '
                'fixed.',
                days=listed(WEEKDAYS, 'or'),
            )
        )
    return times


def _own_time(config, section, key, default):
    """A job's time from its own setting (older settings files without "backup_times")."""
    value = config.get(section, {}).get(key, default) if isinstance(config.get(section, {}), dict) else default
    if not valid_time(value):
        raise RuntimeError(
            f'"{key}" under "{section}" in my-config.json must be a time of day as HH:MM. Setup stops until it is fixed.'
        )
    return value


def job_times(config):
    """When each scheduled job runs, as its timer is written: app (the media apps'
    snapshot), music, host (this PC's own settings), cards (the backup cards),
    photo_database (the daily Immich database copy of the old photo schedule),
    photo_database_weekly and
    photo_database_weekly_day (the same copy just before the USB copy: the day before it
    when the 45 minutes cross midnight), usb_day and usb (the USB copy), monthly (the
    monthly check and the weekly app updates). From "backup_times" when setup asked for
    them, else from each job's own older setting, so an older server keeps its times."""
    chosen = backup_times(config)
    if chosen is None:
        photos = config.get('photos', {})
        day = photos.get('backup_weekday', WEEKLY_DAY_DEFAULT) if isinstance(photos, dict) else WEEKLY_DAY_DEFAULT
        if day not in WEEKDAYS:
            raise RuntimeError(
                filled(
                    '"backup_weekday" under "photos" in my-config.json must be one of {days}. Setup stops until it is '
                    'fixed.',
                    days=listed(WEEKDAYS, 'or'),
                )
            )
        database = _own_time(config, 'photos', 'database_backup_time', DATABASE_TIME_BEFORE_0_48)
        weekly, weekly_day = database, day
        if database == DATABASE_TIME_BEFORE_0_48:
            # The old default, not a time a person chose: moved like the one derived
            # from "backup_times" below, so the USB copy never takes a week-old one.
            offset = earlier_past_clock_change(day, database, 0, host_timezone(config))
            weekly, weekly_day = minutes_later(database, offset), day_before_if_wrapped(day, database, offset)
        return {
            'app': _own_time(config, 'app_backup', 'time', DAILY_DEFAULT),
            'music': _own_time(config, 'music', 'backup_time', '03:45'),
            'host': _own_time(config, 'host_backup', 'time', '05:15'),
            'cards': minutes_later(
                _own_time(config, 'host_backup', 'time', '05:15'), NIGHTLY_OFFSETS['cards'] - NIGHTLY_OFFSETS['host']
            ),
            'photo_database': database,
            'photo_database_weekly': weekly,
            'photo_database_weekly_day': weekly_day,
            'usb_day': day,
            'usb': _own_time(config, 'photos', 'backup_time', WEEKLY_DEFAULT),
            'monthly': _own_time(config, 'maintenance', 'time', MONTHLY_DEFAULT),
        }
    before_usb = database_offset(chosen['weekly_day'], chosen['weekly'], host_timezone(config))
    return {
        'app': minutes_later(chosen['daily'], NIGHTLY_OFFSETS['app']),
        'music': minutes_later(chosen['daily'], NIGHTLY_OFFSETS['music']),
        'host': minutes_later(chosen['daily'], NIGHTLY_OFFSETS['host']),
        'cards': minutes_later(chosen['daily'], NIGHTLY_OFFSETS['cards']),
        'photo_database': minutes_later(chosen['daily'], NIGHTLY_OFFSETS['photo_database']),
        'photo_database_weekly': minutes_later(chosen['weekly'], before_usb),
        'photo_database_weekly_day': day_before_if_wrapped(chosen['weekly_day'], chosen['weekly'], before_usb),
        'usb_day': chosen['weekly_day'],
        'usb': chosen['weekly'],
        'monthly': chosen['monthly'],
    }


def backup_times_said(config):
    """The three times in a few words, as setup shows them and keeps them as its answer."""
    times = job_times(config)
    return f"daily {times['app']}, weekly {times['usb_day']} {times['usb']}, monthly on the 1st at {times['monthly']}"


def refresh_settings(target, wanted, log, label):
    """Bring a scheduled job's saved settings up to date after a setup run (an app added
    or removed, say). Only a job that is installed has them; True when they changed."""
    if not Path(target).is_file():
        return False
    try:
        current = json.loads(Path(target).read_text())
    except (OSError, ValueError):
        current = None
    if current == wanted:
        return False
    atomic_json(target, wanted)
    log(f'{label}: brought up to date.')
    return True


def rename_no_replace(source, target):
    """Move `source` (a file or a folder) to `target` on the same drive, never over
    something already there (FileExistsError): unlike os.rename, which replaces an empty
    folder or a file at `target` if one appeared since it was checked."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    if rename is None:
        raise RuntimeError(
            'This Linux is too old for NekoServer to move folders safely (it lacks renameat2), so nothing was moved.'
        )
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:  # RENAME_NOREPLACE
        code = ctypes.get_errno()
        raise (FileExistsError if code == errno.EEXIST else OSError)(code, os.strerror(code), str(target))


def made_whole(directory, mode, uid, gid):
    """Make one folder that appears with its owner and mode already set: made under a
    temporary name beside it, then moved into place. Cut off between making and
    chowning it (Ctrl+C, a power cut), a folder made in place would stay root's for
    good, and the app or desktop user it was meant for could never write to it."""
    temp = directory.with_name('.' + directory.name + '.neko-new')
    if temp.is_dir() and not temp.is_symlink():
        try:
            temp.rmdir()  # left by a run cut off here; empty, as it was made
        except OSError:
            pass
    temp.mkdir(mode=mode)
    if uid is not None:
        os.chown(temp, uid, gid)
    temp.chmod(mode)  # Apply after ownership changes, independent of umask.
    try:
        rename_no_replace(temp, directory)
    except FileExistsError:
        temp.rmdir()  # made meanwhile by something else: that one stays
    except (OSError, RuntimeError):
        # A filesystem without no-replace renames (FAT, say): made in place.
        temp.rmdir()
        directory.mkdir(mode=mode)
        if uid is not None:
            os.chown(directory, uid, gid)
        directory.chmod(mode)


# The folder a PostgreSQL container is given. From version 18 its database is in a folder
# inside this one, which the container makes private, and its own account must be able to
# pass through this one: made for root alone, the database never starts. On this PC the
# folder above it is root's only.
DATABASE_FOLDER_MODE = 0o755


def ensure_directory(path, mode=0o755, uid=None, gid=None):
    """Create parents with explicit access, preserving existing ownership/modes.

    Only directories created by this call are changed. Never recursively chmod
    a populated tree to make a service appear healthy.
    """
    path = safe_path(path)
    missing = []
    parent = path
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    if not parent.is_dir():
        raise RuntimeError(
            f'NekoServer cannot make the folder {path}, because {parent} is a file, not a folder. Move that file away, then try again.'
        )
    for directory in reversed(missing):
        made_whole(directory, mode, uid, gid)
    if not path.is_dir():
        raise RuntimeError('Expected directory')
    return path


def mounted_identity(path):
    """(UUID, filesystem type, tree) of the mount in effect at path, or None. The tree is
    the Btrfs subvolume ("/@data"), or the folder of a drive mounted from a folder, as
    findmnt shows it in brackets (/dev/sdb1[/@data]); '' for the whole filesystem. The
    same reading as the runtime's drive check (backup.rs guard)."""
    import nfs_exports

    found = findmnt('UUID,FSTYPE,SOURCE', path) or ''
    shared = nfs_exports.mounted(found)
    if shared:
        # A folder a NAS shares over NFS has no UUID: the identity made from its address.
        return (*shared, '')
    fields = found.split()
    if len(fields) < 3:
        return None
    tree = fields[2].split('[', 1)[1].rstrip(']').rstrip('/') if '[' in fields[2] else ''
    return fields[0], fields[1], tree


def identity_matches(path, expected):
    """The drive mounted at path carries the identity `expected` (a storage.<drive> record)
    names: its UUID and filesystem, and the Btrfs subvolume it is used with. A quick look
    for the recovery menu, which asks often while it works; the drive check itself (copies,
    the NAS disk's WWN) is the runtime's (verify_storage)."""
    found = mounted_identity(path)
    wanted = str(expected.get('subvolume') or '').rstrip('/')
    return found is not None and found == (expected.get('uuid'), expected.get('fstype'), wanted)


def verify_storage(config, keys=('data_ssd', 'media_hdd'), ask=None, writable=False):
    """The drives are the ones setup chose (UUID, filesystem, Btrfs subvolume, the NAS disk's
    WWN), no copy of one is connected, and the SSD and the HDD are two filesystems: checked
    by the runtime (`nekoserver-runtime check-drives`, backup.rs), the same check every job
    and Docker's start guard make. The rules live once, there, so setup and the runtime can
    never disagree. `writable`: each also takes new
    files (not turned read-only by Linux after write errors)."""
    import tempfile

    import known_fixes
    import native_runtime

    if tuple(keys) == OLD_STORAGE_KEYS:
        # ... and every other drive something is placed on, or that holds a folder
        # the Media folders page made: the drives the runtime's guard watches.
        keys = (*keys, *drives_watched(config))
    settings = {k: config.get(k) for k in ('data_mount', 'media_mount', 'external_backup_mount', 'storage')}
    photos = config.get('photos') or {}
    settings['photos'] = {
        k: photos.get(k) for k in ('external_backup_uuid', 'external_backup_fstype', 'external_backup_network')
    }
    with tempfile.TemporaryDirectory(prefix='neko-drives-') as work:
        path = Path(work) / 'drives.json'
        path.write_text(json.dumps(settings))
        args = ['check-drives', '--config', str(path), '--drives', ','.join(keys)] + (
            ['--writable'] if writable else []
        )
        code, said = (ask or native_runtime.ask_runtime)(Path(__file__).resolve().parent, config, args)
    if code != 0:
        reason = native_runtime.reason_of(
            said, f'The check of the drives stopped before it was done. Run setup again. (Exit code {code}.)'
        )
        found = known_fixes.known(native_runtime.reason_id_of(said))
        # A drive not connected names its fix by its id (the runtime says it on a line
        # of its own), so setup finds the fix whatever the words.
        raise known_fixes.KnownFailure(reason, found) if found else RuntimeError(reason)


def compose_image_override(manifest):
    """Extra Compose files next to a manifest, in order: the hardware video addition
    (graphics device, see modules/hardware_video.py), NekoServer's rights settings for a
    downloaded file (security.yaml, modules/photos.py), then maintenance's private
    immutable image pins. All must be private and root-owned."""
    out = []
    for name in ('hardware.yaml', 'security.yaml', 'maintenance-images.json'):
        path = safe_path(Path(manifest).parent / name)
        if not path.exists():
            continue
        if path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
            raise RuntimeError(
                filled(
                    "The extra Compose file {file} must belong to root and be readable by root only, so setup does not "
                    'use it and this part of setup stops here. Fix it with  sudo chown root: {file}  and  sudo chmod 600 {file} , then run '
                    'setup again.',
                    file=technical(str(path)),
                )
            )
        out += ['-f', str(path)]
    return out


GIB = 1024**3


# What a drive keeps free after a restore or a copy onto it: this much, or this share of it.
LEAST_KEPT_FREE = 5 * GIB
SHARE_KEPT_FREE = 0.05


def room_to_keep(usage):
    """What a drive keeps free after a restore or a copy onto it (`usage`: its
    shutil.disk_usage): 5 GB or 5% of it, so the apps that write there go on working."""
    return max(LEAST_KEPT_FREE, int(usage.total * SHARE_KEPT_FREE))


def ensure_room(folder, need, what='This restore'):
    """Refuse a restore that would leave less than room_to_keep free where it goes, so a
    big restore never fills a drive or stops half-way. Shared by every restore: photos,
    Nextcloud files, nightly snapshots and monthly snapshots."""
    import shutil

    usage = shutil.disk_usage(folder)
    reserve = room_to_keep(usage)
    if need + reserve > usage.free:
        raise RuntimeError(
            f'There is not enough free space. {what} needs {size_words(need)}, and the drive must keep {size_words(reserve)} '
            f'free for the apps that write there, but it has only {size_words(usage.free)} free. Free up space on it, or choose a folder '
            'on another drive.'
        )


FILES = {'one': '{count} file', 'other': '{count} files'}


def file_count(count):
    """ "1 file", "2 files"."""
    return counted(count, FILES)


FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


OTHER_DRIVE_INSIDE = (
    'The folder "{folder}" in {path} is on another drive now, so the restore stops there. Close the drive that is open in that '
    'folder, then restore into a new folder.'
)


class DestinationGone(RuntimeError):
    """The restore folder is not the one the restore began in any more: its drive was
    unplugged, or another drive (or folder) is at its path now."""


class Destination:
    """A restore's new folder, opened once (as the repair's Tree opens a drive). Every
    folder and file of the restore is made from that open folder, never by its path
    again, and refused when it would be on another filesystem; before each file the path
    is checked to still lead to the folder that was opened. So when the drive is
    unplugged mid-restore, or another one is mounted there, the restore stops instead of
    going on in the empty folder on the system disk or on the other drive."""

    def __init__(self, path):
        self.path = Path(path)
        self.fd = os.open(self.path, FOLDER_FLAGS)
        held = os.fstat(self.fd)
        self.held = (held.st_dev, held.st_ino)

    def same(self):
        """The restore folder's path still leads to the folder that was opened."""
        try:
            now = os.stat(self.path, follow_symlinks=False)
        except OSError:
            return False
        return (now.st_dev, now.st_ino) == self.held

    def check(self, done):
        """Before a write: DestinationGone, saying how far the restore got, once it moved."""
        if not self.same():
            raise DestinationGone(
                f'The restore stopped after {file_count(done)}, because {self.path} is no longer the folder it began in: '
                'its drive was disconnected, or another drive is open there now. Nothing more was written. The files '
                'restored so far stay on that drive. Connect it again, then restore into a new folder.'
            )

    def folder(self, parts):
        """The open folder `parts` below the restore folder, made when missing, reached from
        the restore folder's open folder without following a link. The caller closes it."""
        fd = os.dup(self.fd)
        try:
            for part in parts:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=fd)
                found = os.open(part, FOLDER_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = found
                if os.fstat(fd).st_dev != self.held[0]:
                    raise DestinationGone(
                        filled(OTHER_DRIVE_INSIDE, folder=technical(part), path=technical(str(self.path)))
                    )
        except BaseException:
            os.close(fd)
            raise
        return fd

    def entry(self, parts):
        """An open handle on a file or folder already restored below the restore folder,
        reached from its open folder without following a link and never made anew, so
        owners, modes and times go to what was restored. The caller closes it."""
        fd = os.dup(self.fd)
        try:
            for depth, part in enumerate(parts, 1):
                flags = (
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK if depth == len(parts) else FOLDER_FLAGS
                )
                found = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = found
                if os.fstat(fd).st_dev != self.held[0]:
                    raise DestinationGone(
                        filled(OTHER_DRIVE_INSIDE, folder=technical(part), path=technical(str(self.path)))
                    )
        except BaseException:
            os.close(fd)
            raise
        return fd

    def write_json(self, name, payload):
        """`name` in the restore folder itself, written through its open folder and swapped
        in whole (as atomic_json does by path)."""
        part = f'.{name}.part'
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part, dir_fd=self.fd)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=self.fd)
        with os.fdopen(fd, 'w') as out:
            out.write(json.dumps(payload, indent=2) + '\n')
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)  # the folder too, so the new name survives a power cut (as atomic_write)

    def close(self):
        os.close(self.fd)
