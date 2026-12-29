"""What this computer can do, found by looking rather than by the distribution's name.

Setup stops unless the computer has an x86-64 processor, systemd 247 or newer,
Python 3.11 or newer, a supported Linux family and no restart left pending by a
system update (setup's own package step can be the one that asks for it). Docker
Engine is required too; setup installs it when missing. SELinux may be enforcing on
Fedora, RHEL and openSUSE, where setup adds NekoServer's rules (selinux_policy.py);
on any other family setup stops while it is enforcing.
Everything else (AppArmor, firewall, desktop) is reported so a beginner can see what
was found.
"""

import datetime as dt
import json
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import host
import translatable
from translatable import filled, technical

MIN_PYTHON = (3, 11)
MIN_SYSTEMD = 247  # first release with every unit option NekoServer writes
# Firewalls that are switched on block Samba and the home gateway until they allow them
# (ports Docker publishes skip them, which is why the apps listen only on 127.0.0.1).
FIREWALLS = ('firewalld', 'nftables')
# SELinux enforcing on a family whose SELinux setup has no adapter (host.Family.selinux_packages).
SELINUX_ENFORCING = (
    'SELinux is enforcing, and NekoServer adds its SELinux rules only on Fedora, RHEL (Rocky, AlmaLinux, '
    'CentOS Stream) and openSUSE. On this Linux, switch SELinux to permissive: sudo setenforce 0, and '
    'SELINUX=permissive in /etc/selinux/config so it stays after a restart, then run setup again.'
)

# Said first when setup must stop before it changes anything (preflight, require), then
# each thing it lacks as a sentence of its own.
CANNOT_RUN = 'NekoServer setup cannot run on this server yet.'
# Said when Linux asks for a restart (/run/reboot-required or the like): what happened, why,
# and what to do. Setup's own package step can be what asked for it, so no earlier update is
# blamed. install.sh says the same words (test_host checks they match).
RESTART_FIRST = (
    'A restart is needed first. A Linux update, which can be one setup itself has just installed, changed '
    'parts of Linux that only take effect after a restart, and setup cannot continue safely before then. '
    'Restart this server (sudo reboot), then run  sudo bash install.sh  again: setup carries on where it stopped.'
)
# A required thing this computer lacks, with what was found instead.
REQUIRED = '{label} is required (found: {found}).'


def selinux_found(state, family):
    """What the report says of SELinux: off, permissive or enforcing, and whether setup adds its rules."""
    found = {'1': 'enforcing', '0': 'permissive'}.get(state, 'off')
    if found != 'off' and family is not None and family.selinux_packages:
        found += " (setup adds NekoServer's rules)"
    return found


def firewall_hint(firewalls):
    """How to let the home network reach the shared folders and the home addresses."""
    if 'firewalld' in firewalls:
        # One call cannot add a service and ports both: firewall-cmd refuses the pair.
        example = (
            'sudo firewall-cmd --permanent --add-service=samba && sudo firewall-cmd --permanent '
            '--add-port=8442-8447/tcp --add-port=8450-8499/tcp && sudo firewall-cmd --reload'
        )
    elif 'ufw' in firewalls:
        example = (
            'sudo ufw allow from 192.168.1.0/24 to any port 445,8442:8447,8450:8499 proto tcp  '
            '(your network instead of 192.168.1.0/24)'
        )
    else:
        # nftables on its own (Arch's nftables.service, say): a rule in its own ruleset,
        # inserted first: Arch's ruleset ends with a reject, and a rule added after it
        # let nothing through (tried in a network namespace).
        example = (
            'sudo nft insert rule inet filter input ip saddr 192.168.1.0/24 tcp dport { 445, 8442-8447, 8450-8499 } '
            'accept  (your network instead of 192.168.1.0/24; to keep it after a restart, put the same rule in '
            '/etc/nftables.conf too, in the input chain above its reject line)'
        )
    return filled(FIREWALL_HINT, firewalls=translatable.listed([technical(f) for f in firewalls]), example=example)


# What to do about a firewall that is on (firewall_hint), with a rule for it as the example.
FIREWALL_HINT = (
    'A firewall is on ({firewalls}). Allow your home network to reach the shared folders (port 445) and the home '
    'addresses (ports 8442-8447, or 8450-8499 when one of those is taken), for example  {example} . Tailscale '
    "needs no rule. Setup checks the home addresses from this server itself, which a firewall doesn't block: test "
    'them from a phone on your home Wi-Fi'
)


def memory_gib(root='/'):
    """The memory the apps may use, in GiB (0 when it can't be read): the PC's total, or
    less when this system is a container with a memory limit. /proc/meminfo shows the
    host's memory there, so a 1 GB container would read as 64 GB."""
    total = 0
    for line in read_file(root, '/proc/meminfo').splitlines():
        if line.startswith('MemTotal:'):
            try:
                total = int(line.split()[1]) / 2**20  # kB
            except (IndexError, ValueError):
                return 0
    # The limit of the whole system as it sees itself ("max": none), cgroups v2.
    limit = read_file(root, '/sys/fs/cgroup/memory.max')
    if total and limit.isdecimal():
        return min(total, int(limit) / 2**30)
    return total


# An "8 GB" PC reports a little less (the kernel and the graphics keep some).
ENOUGH_MEMORY_GIB = 7
# Below this the apps (about 2 GB when idle) and the system do not fit at all: a "4 GB"
# PC reports about 3.7.
TOO_LITTLE_MEMORY_GIB = 3
TOO_LITTLE_MEMORY = (
    'The apps alone use about 2 GB when idle, so with this little memory they keep being stopped. '
    'Add memory (4 GB at the very least, 8 GB to be comfortable) before you go on, or choose fewer apps'
)
LITTLE_MEMORY = (
    'The apps use about 2 GB when idle and more while Immich looks at new photos or Jellyfin converts a video. '
    'With less than 8 GB those can be stopped for lack of memory. Add memory if you can'
)
# No clock that is right reads earlier than this: this release did not exist yet. (It never
# needs moving: it only has to be before any release.) A clock further back makes every
# download fail on signatures or certificates, with errors that do not name the clock.
EARLIEST_RIGHT_DATE = '2026-01-01'


def memory_note(gib):
    """Measured on AlmaLinux: the apps take about 2 GB idle, more while Immich analyses new
    photos (its models load) or Jellyfin converts a video."""
    if not gib:
        return 'unknown'
    found = f'{gib:.1f} GB'
    if gib < TOO_LITTLE_MEMORY_GIB:
        found += ': ' + TOO_LITTLE_MEMORY
    elif gib < ENOUGH_MEMORY_GIB:
        found += ': ' + LITTLE_MEMORY
    return found


def read_file(root, path):
    """A file's text below `root`, or '' when it can't be read."""
    try:
        return (Path(root) / path.lstrip('/')).read_text(errors='replace').strip()
    except OSError:
        return ''


def _output(run, argv):
    try:
        result = run(argv, capture_output=True, text=True, timeout=15, check=False, env=host.environment())
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout.strip() if result.returncode == 0 else ''


def systemd_version(run=subprocess.run):
    """systemd's release number (0 when systemctl is missing or says something unexpected)."""
    match = re.match(r'systemd (\d+)', _output(run, ['systemctl', '--version']))
    return int(match.group(1)) if match else 0


def docker_versions(run=subprocess.run, which=shutil.which):
    """Docker Engine's and Compose's versions ('' for each that isn't installed or running)."""
    docker = _output(run, ['docker', 'version', '--format', '{{.Server.Version}}']) if which('docker') else ''
    return docker, _output(run, ['docker', 'compose', 'version', '--short']) if docker else ''


def firewall(run=subprocess.run, root='/'):
    """The host firewalls that are switched on."""
    on = ['ufw'] if re.search(r'(?m)^ENABLED=yes', read_file(root, '/etc/ufw/ufw.conf')) else []
    return on + [name for name in FIREWALLS if _output(run, ['systemctl', 'is-active', name + '.service']) == 'active']


def clock(run=subprocess.run, which=shutil.which):
    """Whether the network keeps the clock right, as systemd says: 'yes', 'no', or '' when it
    cannot say (no timedatectl, or no answer)."""
    return _output(run, ['timedatectl', 'show', '-p', 'NTPSynchronized', '--value']) if which('timedatectl') else ''


# A wrong clock makes downloads and the package managers fail with errors that do not
# name it ("certificate not yet valid", "signature from the future").
CLOCK_NOTE = (
    'no: the network does not keep this server\'s clock right. A wrong clock makes downloads and package '
    'installs fail with confusing errors (a certificate or a signature "not yet valid" or "expired"). Check '
    'the date and time (timedatectl) and let the network set them: sudo timedatectl set-ntp true'
)


def row(name, label, found, ok, required=False, problem=None):
    """`problem`: what setup says when a required row is not met (default: "is required")."""
    return {'name': name, 'label': label, 'found': found, 'ok': bool(ok), 'required': required, 'problem': problem}


def docker_rows(docker, compose, installed):
    """Installed but not running is the normal state before the Docker step: the
    packages are installed switched off, and that step starts it on the SSD."""
    missing = 'not installed yet (setup installs it)'
    return [
        row(
            'docker',
            'Docker Engine',
            docker or ('installed, not started yet (the Docker step starts it)' if installed else missing),
            True,
        ),
        row('compose', 'Docker Compose', compose or ('checked once Docker runs' if installed else missing), True),
    ]


def detect(run=subprocess.run, root='/', machine=None, python=None, which=shutil.which, now=None):
    """One row per finding: name, label, what was found, whether it is fine, and whether
    setup must stop without it."""
    machine = machine or platform.machine()
    python = python or sys.version_info[:2]
    family = host.detect(str(Path(root) / 'etc/os-release'))
    systemd = systemd_version(run) if which('systemctl') else 0
    selinux = read_file(root, '/sys/fs/selinux/enforce')
    apparmor = read_file(root, '/sys/module/apparmor/parameters/enabled')
    firewalls = firewall(run, root)
    restart = family is not None and family.reboot_pending(root)
    docker, compose = docker_versions(run, which)
    target = _output(run, ['systemctl', 'get-default']) if systemd else ''
    memory = memory_gib(root)
    synchronised = clock(run, which)
    today = dt.datetime.fromtimestamp(time.time() if now is None else now, dt.timezone.utc).date().isoformat()
    return [
        row('architecture', 'x86-64 processor', machine, machine == 'x86_64', True),
        row('python', 'Python 3.11 or newer', '.'.join(map(str, python)), tuple(python) >= MIN_PYTHON, True),
        row(
            'systemd',
            filled('systemd {version} or newer', version=MIN_SYSTEMD),
            str(systemd) if systemd else 'not found',
            systemd >= MIN_SYSTEMD,
            True,
        ),
        row('family', 'Supported Linux family', family.label if family else 'not supported yet', family, True),
        row('restart', 'No restart pending', 'restart needed' if restart else 'none', not restart, True, RESTART_FIRST),
        row(
            'cgroup',
            'Control groups v2',
            'yes' if read_file(root, '/sys/fs/cgroup/cgroup.controllers') else 'no',
            read_file(root, '/sys/fs/cgroup/cgroup.controllers'),
        ),
        *docker_rows(docker, compose, bool(which('docker'))),
        row(
            'selinux',
            'SELinux',
            selinux_found(selinux, family),
            selinux != '1' or (family is not None and bool(family.selinux_packages)),
            True,
            problem=SELINUX_ENFORCING,
        ),
        row('apparmor', 'AppArmor', 'on' if apparmor.upper().startswith('Y') else 'off', True),
        row('firewall', 'Firewall', firewall_hint(firewalls) if firewalls else 'off', not firewalls),
        row('desktop', 'Desktop', desktop_found(target, which), True),
        row(
            'memory',
            'Memory (8 GB or more recommended)',
            memory_note(memory),
            not memory or memory >= ENOUGH_MEMORY_GIB,
        ),
        row(
            'date',
            "This server's date",
            today,
            today >= EARLIEST_RIGHT_DATE,
            True,
            problem=(
                f"this server's clock says {today}, which is wrong (this release did not exist then), so every "
                'download would fail. Let the network set it:  sudo timedatectl set-ntp true  (or set it by hand: '
                "sudo timedatectl set-time 'YYYY-MM-DD HH:MM'), then run  sudo bash install.sh  again."
            ),
        ),
        row(
            'clock',
            'Clock set by the network',
            {'yes': 'yes', 'no': CLOCK_NOTE}.get(synchronised, 'unknown'),
            synchronised != 'no',
        ),
    ]


def desktop_found(target, which=shutil.which):
    """Whether this PC has a desktop. Starting in graphical mode is not enough: Ubuntu does
    that on a server too. A desktop also has its display server or session program (the
    ones the TV step looks for)."""
    if target != 'graphical.target':
        return 'no (server)'
    from modules.tv import DESKTOP_PROGRAMS

    return 'yes' if any(which(name) for name in DESKTOP_PROGRAMS) else 'no (no desktop installed)'


def value(rows, name):
    return next(row['found'] for row in rows if row['name'] == name)


def missing(rows):
    """The required things this computer lacks, as plain sentences."""
    return [
        row.get('problem') or filled(REQUIRED, label=row['label'], found=row['found'])
        for row in rows
        if row['required'] and not row['ok']
    ]


def report(rows, log=print):
    log('This server:')
    for row in rows:
        if row['ok']:
            mark = 'ok   '
        elif row['required']:
            mark = 'MISSING '
        else:
            mark = 'note '
        log('  ' + mark + row['label'] + ': ' + row['found'])


def require(rows):
    problems = missing(rows)
    if problems:
        raise RuntimeError('\n'.join([CANNOT_RUN, *problems]))


def upgrade_runs_setup_from(root, journal=None):
    """The upgrade tool (upgrade.py) is setting up or putting back the release in `root`:
    its open record names that folder as the release being installed or the one being put
    back. The old-release guard must not stop that setup: an upgrade that wrote its unit
    files and then failed leaves the services pointing at the newer runtime, so the
    previous release's folder looks older than the server, and the way back would never
    run. A person's own setup run from another folder is still stopped."""
    from neko_common import RECOVERY

    journal = Path(journal or RECOVERY['upgrade'][0])
    try:
        saved = json.loads(journal.read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict) or saved.get('format') != 'neko-upgrade-v1':
        return False
    if saved.get('phase') not in ('installing', 'verifying', 'failed', 'going_back', 'back_waits', 'back_failed'):
        return False
    named = [saved.get(key) for key in ('project', 'previous')]
    return any(isinstance(p, str) and p and Path(p).resolve() == Path(root).resolve() for p in named)


def newer_installed(root=None, version=None, units=None, journal=None):
    """The NekoServer release this server already runs when it is newer than this folder's,
    else None. An upgrade from the dashboard puts the new release on the SSD and sets it up
    from there; the folder you downloaded still holds the old one, so running setup from it
    again would set the old release up over the new one. The release running is the newest runtime copy on the SSD
    (installer/runtime/v<release>) that an installed service still points at. The services
    that finish a monthly update do not count: a newer release's finish points them at its
    runtime before it tries, and they stay so when the finish or its upgrade stops. Not while
    the upgrade tool itself runs this folder's setup (upgrade_runs_setup_from)."""
    import native_runtime
    from modules.maintenance import FINISHING
    from neko_common import VERSION, release_name

    root = Path(root or Path(__file__).resolve().parent)
    units = units or native_runtime.SYSTEMD_UNITS
    if upgrade_runs_setup_from(root, journal):
        return None
    try:
        settings = next(p for p in (root / 'my-config.json', root / 'config.json') if p.is_file())
        data = Path(json.loads(settings.read_text())['data_mount'])
        runtimes = native_runtime.release_folders(data / 'installer/runtime')
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    running = [native_runtime.release_number(p.name) for p in runtimes if native_runtime.in_use(p, units, FINISHING)]
    this = native_runtime.release_number('v' + (version or VERSION))
    newest = max(running, default=None)
    if newest and this and newest > this:
        return release_name(newest)
    return None


def preflight(rows=None, out=sys.stderr, root=None, units=None, journal=None):
    """install.sh's check before it installs or builds anything (and again just before
    setup starts): the things setup must stop without, said in plain sentences. 0 when
    there are none, 1 otherwise. The same check runs inside setup too."""
    from neko_common import VERSION

    problems = missing(detect() if rows is None else rows)
    if problems:
        print(CANNOT_RUN, file=out)
    for problem in problems:
        print(problem, file=out)
    newer = newer_installed(root, units=units, journal=journal)
    if newer:
        print(
            f'This folder has NekoServer {VERSION}, and this server already runs {newer} (upgraded from the '
            f'dashboard). Run  git fetch --tags && git checkout v{newer}  here first, then  sudo bash install.sh  again.',
            file=out,
        )
    return 1 if problems or newer else 0


if __name__ == '__main__':
    if sys.argv[1:] != ['preflight']:
        sys.exit('usage: python3 capabilities.py preflight')
    sys.exit(preflight())
