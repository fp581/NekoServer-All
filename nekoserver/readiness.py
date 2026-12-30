"""Whether this computer is ready for NekoServer, found by looking alone (install.sh runs it
before it changes anything; readiness_page.py shows it and asks).

Each check gives findings of one kind: STOP (setup cannot run until it is fixed), WARNING
(setup can go on, and the person should know first) or INFO (a fact). The checks reuse what
setup itself decides by (capabilities.py, drive_table.py, modules/docker.py), so the page and
setup never disagree. Nothing here writes, mounts, installs, starts or locks anything, and
no finding names an account, an address, a folder or a drive's label: a page of findings can
be shown to a stranger.

Only the standard library and NekoServer's own files that need nothing else: setup's tools
are not installed yet when this runs."""

import datetime as dt
import email.utils
import http.client
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import capabilities
import drive_table
import gpu
import host
import install_state
import linux_support
import neko_common
from modules import docker as docker_step
from modules import storage, tailscale
from translatable import counted, filled, listed, size_words, technical

ROOT = Path(__file__).resolve().parent
STOP, WARNING, INFO = 'stop', 'warning', 'info'
# What a check that cannot read this computer raises: that check says so, the others go on.
UNREADABLE = (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError)


class Finding(NamedTuple):
    """One line of the page: its kind, what it is about, and the words a person reads."""

    kind: str
    topic: str
    words: str


class Answer(NamedTuple):
    """How a site answered: the time it says it is (None when it says none), or why it did not."""

    date: dt.datetime | None = None
    problem: str = ''


# ----- the places setup downloads from

SITE_WAIT = 10  # seconds a site gets to answer
NO_ANSWER_IN_TIME = 'no answer in time'
# Where NekoServer and its apps come from, on every Linux.
APP_SITES = {
    'https://github.com/': 'GitHub (github.com)',
    'https://ghcr.io/': "GitHub's app store (ghcr.io)",
    'https://registry-1.docker.io/': "Docker's app store (registry-1.docker.io)",
    'https://lscr.io/': "LinuxServer's app store (lscr.io)",
}
# Where each Linux family's own packages come from. (RHEL's rebuilds each have a site of their own.)
PACKAGE_SITES = {
    'arch': 'https://archlinux.org/',
    'debian': 'https://deb.debian.org/',
    'ubuntu': 'http://archive.ubuntu.com/ubuntu/',  # (this one answers no https)
    'fedora': 'https://mirrors.fedoraproject.org/',
    'suse': 'https://download.opensuse.org/',
}
PACKAGES_OF_LINUX = "your Linux's own package server ({site})"
MAKER_SITE = "{maker}'s package server ({site})"


def site_answer(url):
    """How `url` answers a plain "are you there" (HEAD). Any answer counts, a refusal of the
    site's own too: the site was reached."""
    request = urllib.request.Request(url, method='HEAD')
    try:
        with urllib.request.build_opener().open(request, timeout=SITE_WAIT) as response:
            said = response.headers.get('Date')
    except urllib.error.HTTPError as answered:
        said = answered.headers.get('Date')
    except (OSError, http.client.HTTPException) as problem:
        return Answer(problem=str(getattr(problem, 'reason', problem)) or type(problem).__name__)
    try:
        return Answer(date=email.utils.parsedate_to_datetime(said))
    except (TypeError, ValueError):
        return Answer()


def sites_for(family):
    """{address: what it is, in words} of every place setup downloads from on this Linux."""
    sites = dict(APP_SITES)
    if family is None:
        return sites
    ubuntu = family.name == 'debian' and family.ubuntu()
    packages = PACKAGE_SITES.get('ubuntu' if ubuntu else family.name)
    if packages:
        sites[packages] = filled(PACKAGES_OF_LINUX, site=technical(urllib.parse.urlsplit(packages).hostname))
    for repository in family.repositories.values():
        site = urllib.parse.urlsplit(repository.address).hostname
        sites[f'https://{site}/'] = filled(MAKER_SITE, maker=repository.maker, site=technical(site))
    return sites


def ask_sites(sites, fetch, wait=SITE_WAIT):
    """{address: Answer} for every site, all asked at once. A name lookup has no time limit
    of its own, so one still waiting after `wait` seconds counts as no answer."""
    answers = {}

    def ask(url):
        answers[url] = fetch(url)

    asking = [threading.Thread(target=ask, args=(url,), daemon=True) for url in sites]
    for thread in asking:
        thread.start()
    until = time.monotonic() + wait
    for thread in asking:
        thread.join(max(0, until - time.monotonic()))
    return {url: answers.get(url, Answer(problem=NO_ANSWER_IN_TIME)) for url in sites}


# ----- what the checks read


def own_family(run, root):
    """This Linux's family (host.py), ready to answer; None for one NekoServer has none for."""
    path = os.path.join(root, 'etc/os-release')
    family = host.detect(path)
    return family(run, host.os_release(path)) if family else None


def found_here(config_path):
    """What there is of NekoServer on this computer already (install_state.found), or {}."""
    from installer import DEFAULT_STATE

    try:
        return install_state.found(settings=config_path, default_state=DEFAULT_STATE)
    except UNREADABLE:
        return {}


@dataclass
class Computer:
    """This computer, as the checks read it. Every reading can be another one in a test."""

    run: Callable = subprocess.run
    which: Callable = shutil.which
    root: str = '/'
    now: Callable = time.time
    fetch: Callable = site_answer
    inventory: Callable = storage.inventory_now
    snapshots: Callable = storage.system_snapshots
    graphics: Callable = gpu.graphics
    render_nodes: Callable = gpu.render_nodes
    port_taken: Callable = neko_common.port_taken
    port_holder: Callable = neko_common.port_holder
    room: Callable = lambda path: shutil.disk_usage(path).free
    signed_in: Callable = tailscale.connected
    config: dict = field(default_factory=dict)
    here: dict = field(default_factory=dict)  # what is here of NekoServer already (found_here)
    server: bool = False  # NekoServer runs here already (neko_common.server_exists)
    # What install.sh knows of this Linux: where its packages go, the room they need there
    # in MB, how to free some, and the small tools it has to install.
    packages_at: str = '/'
    least_free: int = 0
    clean_hint: str = ''
    missing_tools: tuple = ()
    apps_ahead: bool = True  # this run installs the apps, not a part that may do without Docker
    only_looking: bool = False  # install.sh --readiness: setup does not follow
    answers: dict | None = None  # how the sites answered, once asked

    def family(self):
        return own_family(self.run, self.root)

    def release(self):
        return host.os_release(os.path.join(self.root, 'etc/os-release'))

    def rows(self):
        """capabilities.py's findings. Docker is not asked for its version: on a computer
        where systemd holds its socket, asking would start it."""
        return capabilities.detect(
            self.run, self.root, which=lambda name: None if name == 'docker' else self.which(name), now=self.now()
        )

    def told(self, argv):
        """What a command that only looks prints. RuntimeError when it fails."""
        result = self.run(argv, capture_output=True, text=True, timeout=20, check=False, env=neko_common.in_english())
        if result.returncode:
            raise RuntimeError(neko_common.command_failed(argv, result.stderr))
        return result.stdout.strip()

    def said(self, argv):
        """The same, or '' when it fails."""
        try:
            return self.told(argv)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return ''

    def sites(self):
        """How the sites answered: asked once for the internet and the clock together."""
        if self.answers is None:
            self.answers = ask_sites(sites_for(self.family()), self.fetch)
        return self.answers


# ----- Linux, the processor, memory

LINUX_TESTED = 'Linux: {name}. NekoServer is tested on this Linux with every release.'
LINUX_EXPERIMENTAL = (
    'Linux: {name}. Support for it is experimental: NekoServer works on it, but is tested on it less often from '
    'start to end. Before this server holds the only copy of anything, keep a backup elsewhere and test restoring '
    'from it.'
)
BUILT_ON = '{name} (built on {base})'


def base_of(release):
    """The Ubuntu or Debian release a derivative is built on ("Ubuntu noble"), or ''."""
    if release.get('ID') in host.Debian.ids:
        return ''
    for name, key in (('Ubuntu', 'UBUNTU_CODENAME'), ('Debian', 'DEBIAN_CODENAME')):
        if release.get(key):
            return f'{name} {release[key]}'
    return ''


def linux(computer):
    """Which Linux this is and how well NekoServer knows it. (One it cannot run on is a stop
    of required().)"""
    release = computer.release()
    if computer.family() is None:
        return []
    name, base = release.get('PRETTY_NAME') or release.get('ID', ''), base_of(release)
    named = filled(BUILT_ON, name=name, base=base) if base else name
    tested = linux_support.level(release) == 'Tested'
    words = filled(LINUX_TESTED if tested else LINUX_EXPERIMENTAL, name=named)
    return [Finding(INFO if tested else WARNING, 'linux', words)]


def required(computer):
    """What setup cannot run without (capabilities.py): the processor, systemd, the Linux
    family, no restart waiting, SELinux, a date that can be right."""
    return [
        Finding(STOP, row['name'], row['problem'] or capabilities.missing([row])[0])
        for row in computer.rows()
        if row['required'] and not row['ok']
    ]


# The processor's name in /proc/cpuinfo.
PROCESSOR_NAME = re.compile(r'^model name\s*:\s*(.+)$', re.MULTILINE)


def processor(computer):
    found = PROCESSOR_NAME.search(capabilities.read_file(computer.root, '/proc/cpuinfo'))
    if not found:
        return []
    model = found[1].replace('(R)', '').replace('(TM)', '')
    return [Finding(INFO, 'processor', filled('Processor: {model}.', model=technical(model)))]


MEMORY_ENOUGH = 'Memory: {size} GB. That is enough for all the apps.'
MEMORY_SHORT = 'Memory: {size} GB. {why}.'


def memory(computer):
    """Never a stop: NekoServer 2.0 ran on a computer with little memory, with fewer apps."""
    gib = capabilities.memory_gib(computer.root)
    if not gib:
        return [Finding(INFO, 'memory', "Memory: setup can't tell how much this computer has.")]
    size = f'{gib:.1f}'
    if gib >= capabilities.ENOUGH_MEMORY_GIB:
        return [Finding(INFO, 'memory', filled(MEMORY_ENOUGH, size=size))]
    little = gib < capabilities.TOO_LITTLE_MEMORY_GIB
    why = capabilities.TOO_LITTLE_MEMORY if little else capabilities.LITTLE_MEMORY
    return [Finding(WARNING, 'memory', filled(MEMORY_SHORT, size=size, why=why))]


# ----- drives

MB = 1024**2
MB_PER_GB = 1024
ROOM_SHORT = (
    'Your system drive has only {free} GB free. Setup needs at least {least} GB there for the programs it '
    'installs. Free up some space (for example: {command}), then check again.'
)
ROOM_UNKNOWN = "Setup can't tell how much room your system drive has. Make sure at least {least} GB is free there before you go on."


def room(computer):
    """The room the packages need on the disk Linux runs from (install.sh's own numbers)."""
    least = computer.least_free // MB_PER_GB
    try:
        free = computer.room(computer.packages_at) // MB
    except OSError:
        return [Finding(WARNING, 'room', filled(ROOM_UNKNOWN, least=least))]
    if free >= computer.least_free:
        return []
    words = filled(ROOM_SHORT, free=free // MB_PER_GB, least=least, command=technical(computer.clean_hint))
    return [Finding(STOP, 'room', words)]


DRIVE = 'Drive: {drive}. {stands}'
DRIVE_FULLNESS = 'Drive: {drive}, {fullness}. {stands}'
NOT_OPENED = 'Drive: {drive}. {stands} It is not open, so setup did not look at what is on it.'
SYSTEM_DRIVE = (
    'Drive: {drive}, {free} free. Linux runs from this drive. Setup can keep the apps here if you have no other drive.'
)
SYSTEM_DRIVE_UNUSABLE = (
    "Drive: {drive}, {free} free. Linux runs from this drive. Setup can't keep the apps here: {why}."
)
DRIVE_READY = 'Setup can use it.'
DRIVE_FILES = 'Setup can use it, and keeps the files that are on it.'
DRIVE_CHOSEN = 'NekoServer uses it already.'
DRIVE_IN_USE = "Something else on this computer uses it, so setup can't use it until it is unmounted."
DRIVE_BARE = 'It looks empty. Setup looks at it more closely when you choose your drives, and prepares it if you want.'
DRIVE_UNUSABLE = "Setup can't use it: {why}."
DRIVE_IN_ARRAY = (
    'It is part of a disk array (RAID), so NekoServer will not use it on its own, to be sure nothing on it is changed.'
)
DRIVE_GONE = 'The drive {drive} went away while setup was looking at it. If you want to use it, connect it again, then check again.'
DRIVES_UNREAD = (
    "Drives: setup can't list the drives of this computer. It looks again when you choose where your files go."
)
SNAPSHOTS = (
    'This computer takes snapshots of its system drive ({tools}). If you keep NekoServer on that drive, files you '
    'delete go on taking room until the snapshots that hold them are deleted.'
)
ARRAY_MEMBER = 'linux_raid_member'


def array_disks(inventory):
    """The names of the disks that are part of a disk array."""
    return {
        str(top.get('name', ''))
        for top in inventory.get('blockdevices', [])
        if any(dev.get('fstype') == ARRAY_MEMBER for dev, _ in drive_table.with_children(top, top))
    }


def nameless(row):
    """What the drive is, without the name a person gave it (its label can be a family's name)."""
    return drive_table.plain_words({**row, 'label': ''})


def standing(row, config, arrays):
    """(kind, words) for how a drive that Linux does not run from stands."""
    if drive_table.role_of(row, config):
        return INFO, DRIVE_CHOSEN
    if row['problem'] and arrays & set(row['disks']):
        return WARNING, DRIVE_IN_ARRAY
    if drive_table.in_use(row, None):
        return INFO, DRIVE_IN_USE  # (never where: the folder's name can be a person's)
    if row['bare']:
        return INFO, DRIVE_BARE
    stands = drive_table.state(row, config)
    if stands.kind == 'unusable':
        why = drive_table.first_sentence(drive_table.verdict(row, 'media_hdd', config))
        return INFO, filled(DRIVE_UNUSABLE, why=why)
    return INFO, DRIVE_FILES if stands.kind == 'files' else DRIVE_READY


def system_drive(row, computer):
    """The drive Linux runs from: its free room, and whether the apps can be kept there."""
    free = size_words(computer.room(computer.root))
    why = drive_table.first_sentence(drive_table.system_verdict('data_ssd', computer.config))
    form = SYSTEM_DRIVE_UNUSABLE if why else SYSTEM_DRIVE
    return Finding(INFO, 'drive', filled(form, drive=nameless(row), free=free, why=why))


def drive(row, computer, arrays):
    """One drive: what it is, how full, and whether setup can use it."""
    if not any((Path(computer.root) / 'dev' / name).exists() for name in row['disks']):
        return Finding(WARNING, 'drive', filled(DRIVE_GONE, drive=nameless(row)))
    if row['system']:
        return system_drive(row, computer)
    kind, stands = standing(row, computer.config, arrays)
    fullness = drive_table.fullness(row)
    unopened = row['fstype'] and not row['mountpoint'] and not fullness
    form = NOT_OPENED if unopened else (DRIVE_FULLNESS if fullness else DRIVE)
    return Finding(kind, 'drive', filled(form, drive=nameless(row), stands=stands, fullness=fullness))


def drives(computer):
    """Every drive in or on this computer, as Linux lists it now. None is opened to look."""
    try:
        inventory = computer.inventory()
        table = drive_table.rows(inventory, computer.config)
        arrays = array_disks(inventory)
        found = [drive(row, computer, arrays) for row in table if row['kind'] != 'network']
    except UNREADABLE:
        return [Finding(WARNING, 'drives', DRIVES_UNREAD)]
    tools = computer.snapshots()
    if tools:
        found.append(Finding(WARNING, 'snapshots', filled(SNAPSHOTS, tools=listed(tools))))
    return found


# ----- the graphics chip

MAKERS = {'intel': 'Intel', 'amd': 'AMD', 'nvidia': 'NVIDIA'}
CHIP_CONVERTS = 'Graphics: {chips}. Films can be converted on the graphics chip, which keeps the processor free.'
CHIP_CANNOT = (
    'Graphics: {chips}. NekoServer does not use this chip for video, so the processor converts films. Most films '
    'play without any converting, so you notice this only on some phones and TVs.'
)
NO_CHIP = (
    'Graphics: setup found no graphics chip it can use for video, so the processor converts films. Most films play '
    'without any converting, so you notice this only on some phones and TVs.'
)


def graphics(computer):
    """Whether films can be converted on the graphics chip (gpu.video_choices)."""
    chips = computer.graphics()
    named = listed([MAKERS[chip] for chip in chips])
    if gpu.video_choices(computer.render_nodes()):
        return [Finding(INFO, 'graphics', filled(CHIP_CONVERTS, chips=named))]
    return [Finding(WARNING, 'graphics', filled(CHIP_CANNOT, chips=named) if chips else NO_CHIP)]


# ----- Docker and the ports

DOCKER_HOLDS = {
    'one': (
        'Docker is already installed and holds {count} container of its own ({names}). NekoServer needs a Docker of '
        'its own, so it does not touch this one. Set NekoServer up on another computer, or move that container away first.'
    ),
    'other': (
        'Docker is already installed and holds {count} containers of its own ({names}). NekoServer needs a Docker of '
        'its own, so it does not touch these. Set NekoServer up on another computer, or move these containers away first.'
    ),
}
DOCKER_HOLDS_DATA = (
    'Docker is already installed and holds app images or data of its own. NekoServer needs a Docker of its own, so it '
    'does not touch them. Set NekoServer up on another computer, or remove what you no longer need from Docker first.'
)
DOCKER_EMPTY = 'Docker is already installed and holds nothing. Setup will use it.'
DOCKER_STORE = 'var/lib/docker'


def docker_contents(computer):
    """(whether the Docker here holds anything, its containers' names). One that does not run
    is read from its folder: asking it would start it."""
    if computer.said(['systemctl', 'is-active', docker_step.DOCKER_SERVICE]) == 'active':
        names = computer.told(['docker', 'ps', '--all', '--format', '{{.Names}}']).split()
        return bool(names) or docker_step.active_store_in_use(computer.told), names
    store = Path(computer.root) / DOCKER_STORE
    return docker_step.store_in_use(store), docker_step.container_names(store)


def docker_problem(computer):
    """Why the Docker (or a program like it) already here stops setup, or ''."""
    if host.snap_docker(computer.root):
        return host.SNAP_DOCKER
    family = computer.family()
    if family is not None and not family.installed('docker'):
        clash = family.container_clash()
        if clash:
            return clash
    holds, names = docker_contents(computer)
    if not holds:
        return ''
    if not names:
        return DOCKER_HOLDS_DATA
    return counted(len(names), DOCKER_HOLDS, names=listed([technical(name) for name in names]))


def docker(computer):
    """A Docker that is not NekoServer's: setup never takes over one that holds something
    (modules/docker.py), and says so here instead of after the packages. A run of one step
    alone may not need Docker at all, so it is only told."""
    if computer.server:
        return []
    problem = docker_problem(computer)
    if problem:
        return [Finding(STOP if computer.apps_ahead else WARNING, 'docker', problem)]
    return [Finding(INFO, 'docker', DOCKER_EMPTY)] if computer.which('docker') else []


APP_PORT_TAKEN = (
    'Port {port} is already used by {holder}. {app} needs this port. If you choose {app}, stop that program first, or '
    'setup stops when it reaches {app}.'
)
DASHBOARD_PORT_TAKEN = (
    'Port {port} is already used by {holder}. The dashboard normally uses this port, so setup gives it another one.'
)
LOCAL = '127.0.0.1'


def ports(computer):
    """The ports the apps and the dashboard need that another program has. Never a stop: the
    person may not choose that app. On a server NekoServer's own apps hold them."""
    if computer.server:
        return []
    found = []
    for app, port in neko_common.app_ports(neko_common.APPS).items():
        if port and computer.port_taken(LOCAL, port):
            words = filled(APP_PORT_TAKEN, port=port, holder=computer.port_holder(port), app=neko_common.app_named(app))
            found.append(Finding(WARNING, 'port', words))
    port = neko_common.dashboard_port(computer.config)
    if port and computer.port_taken(LOCAL, port):
        words = filled(DASHBOARD_PORT_TAKEN, port=port, holder=computer.port_holder(port))
        found.append(Finding(WARNING, 'port', words))
    return found


# ----- the internet and the clock

INTERNET_WORKS = (
    'Internet: it works. Setup asked {sites} whether they answer, and sent nothing about you or this computer.'
)
NO_INTERNET = (
    'This computer cannot reach the internet. Setup needs it to download the apps. Check the cable or Wi-Fi, then '
    'check again.'
)
# On a server set up already, which can hold everything this run needs.
NO_INTERNET_SERVER = (
    'This computer cannot reach the internet. Setup can go on with what is already on this server, but it cannot '
    'download anything new. Check the cable or Wi-Fi first if you can.'
)
SITES_BLOCKED = (
    'The internet works, but setup got no answer from {sites}. Setup downloads from there. A network filter or a work '
    'network may be blocking it.'
)


def answered(answers):
    return [url for url, answer in answers.items() if not answer.problem]


def offline(answers):
    """No site answered over https. (A Wi-Fi login page can answer for a plain http one.)"""
    return not any(url.startswith('https://') for url in answered(answers))


def internet(computer):
    """Whether the places setup downloads from can be reached."""
    answers, named = computer.sites(), sites_for(computer.family())
    if offline(answers):
        if any(host.CLOCK.search(answer.problem) for answer in answers.values()):
            return []  # the clock is what is wrong, and clock() says so
        if computer.server:
            return [Finding(WARNING, 'internet', NO_INTERNET_SERVER)]
        return [Finding(STOP, 'internet', NO_INTERNET)]
    silent = [named[url] for url, answer in answers.items() if answer.problem]
    if silent:
        return [Finding(WARNING, 'internet', filled(SITES_BLOCKED, sites=listed(silent)))]
    return [Finding(INFO, 'internet', filled(INTERNET_WORKS, sites=listed(list(named.values()))))]


A_DAY = dt.timedelta(days=1)
CLOCK_WRONG = (
    "This computer's clock says {here}, but the internet says {there}. Downloads fail when the clock is wrong. Let the "
    'network set it ({command}) or set the date and time yourself, then check again.'
)
CLOCK_REFUSED = (
    "This computer's clock looks wrong (it says {here}), so secure downloads fail. Let the network set it ({command}) or "
    'set the date and time yourself, then check again.'
)
CLOCK_ALONE = (
    "The network does not keep this computer's clock right. Downloads fail when a clock drifts too far. Let the network "
    'set it: {command}'
)
SET_CLOCK = technical('sudo timedatectl set-ntp true')


def day(moment):
    return f'{moment.day} {moment:%B %Y}'


def clock(computer):
    """The clock against the time the sites say, and whether the network keeps it right. (A
    date before this release existed is a stop of required().)"""
    here = dt.datetime.fromtimestamp(computer.now(), dt.timezone.utc)
    if here.date().isoformat() < capabilities.EARLIEST_RIGHT_DATE:
        return []
    answers = computer.sites()
    # (The newest: a site can hand on an answer it kept from hours or days ago, with its time.)
    there = max((answer.date for answer in answers.values() if answer.date), default=None)
    if there is not None and abs(there - here) > A_DAY:
        words = filled(CLOCK_WRONG, here=day(here), there=day(there), command=SET_CLOCK)
        return [Finding(STOP, 'clock', words)]
    if offline(answers) and any(host.CLOCK.search(answer.problem) for answer in answers.values()):
        return [Finding(STOP, 'clock', filled(CLOCK_REFUSED, here=day(here), command=SET_CLOCK))]
    if capabilities.clock(computer.run, computer.which) == 'no':
        return [Finding(WARNING, 'clock', filled(CLOCK_ALONE, command=SET_CLOCK))]
    return []


# ----- what else is on this computer

TAILSCALE_SIGNED_IN = 'Tailscale is already installed and signed in on this computer. Setup uses it as it is.'
TAILSCALE_THERE = 'Tailscale is already installed on this computer. Setup asks you to sign in to it.'


def tailscale_here(computer):
    """(Never the account's name or an address.)"""
    if not computer.which('tailscale'):
        return []
    return [Finding(INFO, 'tailscale', TAILSCALE_SIGNED_IN if computer.signed_in() else TAILSCALE_THERE)]


NO_DESKTOP = (
    'This computer has no desktop. Setup asks its questions here in the terminal. You can also answer in the browser '
    'of another computer: setup shows how when it starts.'
)
DESKTOP = 'This computer has a desktop, so setup also opens a window in your browser.'
FIREWALL = '{hint}. NekoServer never changes firewall rules itself.'
CGROUP_OLD = (
    'This Linux uses an old way of sharing memory and processor time between programs (control groups v1). The apps '
    'run, but some limits and measurements do not work. A newer release of your Linux fixes this.'
)
SELINUX_ON = "SELinux is on. That is fine: setup adds NekoServer's own rules to it."
APPARMOR_ON = 'AppArmor is on. That is fine: NekoServer works with it.'


def system(computer):
    """The desktop, the firewall, SELinux, AppArmor and control groups (capabilities.py)."""
    rows = {row['name']: row for row in computer.rows()}
    desktop = rows['desktop']['found'] == 'yes'
    found = [Finding(INFO, 'desktop', DESKTOP if desktop else NO_DESKTOP)]
    if not rows['firewall']['ok']:
        found.append(Finding(INFO, 'firewall', filled(FIREWALL, hint=rows['firewall']['found'])))
    if not rows['cgroup']['ok']:
        found.append(Finding(WARNING, 'cgroup', CGROUP_OLD))
    if rows['selinux']['ok'] and selinux_on(computer):
        found.append(Finding(INFO, 'selinux', SELINUX_ON))
    if rows['apparmor']['found'] == 'on':
        found.append(Finding(INFO, 'apparmor', APPARMOR_ON))
    return found


def selinux_on(computer):
    """SELinux is on, on a Linux setup adds its rules on."""
    family = computer.family()
    state = capabilities.read_file(computer.root, '/sys/fs/selinux/enforce')
    return bool(state and family is not None and family.selinux_packages)


# The firmware's own record of Secure Boot: four bytes of attributes, then 1 (on) or 0.
SECURE_BOOT = 'sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c'
SECURE_BOOT_ON = 'Secure Boot is on. That is fine: NekoServer does not need it switched off.'


def secure_boot(computer):
    """Said only when it is on: it stops nothing NekoServer installs."""
    try:
        on = (Path(computer.root) / SECURE_BOOT).read_bytes()[4:5] == b'\x01'
    except OSError:
        return []  # started without EFI, which has no Secure Boot
    return [Finding(INFO, 'secure_boot', SECURE_BOOT_ON)] if on else []


ALREADY_NEWER = (
    'NekoServer {old} is already set up on this computer. Going on updates it to {new} and keeps your apps, settings '
    'and files.'
)
ALREADY_SAME = (
    'NekoServer {new} is already set up on this computer. Going on lets you change it, and keeps your apps, settings '
    'and files.'
)
PARTLY_THERE = 'NekoServer is partly set up on this computer. Going on lets you finish it.'


def already_here(computer):
    """The NekoServer that is here already (install_state.found)."""
    kind, version = computer.here.get('kind'), computer.here.get('version')
    if kind == install_state.UNFINISHED:
        return [Finding(INFO, 'nekoserver', PARTLY_THERE)]
    if kind != install_state.INSTALLED:
        return []
    older = version and version != computer.here.get('this_version')
    words = filled(ALREADY_NEWER if older else ALREADY_SAME, old=version, new=computer.here.get('this_version'))
    return [Finding(INFO, 'nekoserver', words)]


# Held by a package manager while it works (apt and dpkg, pacman, dnf and zypper).
PACKAGE_LOCKS = (
    *host.DPKG_LOCKS,
    host.APT_LISTS_LOCK,
    '/usr/lib/sysimage/rpm/.rpm.lock',
    '/var/lib/rpm/.rpm.lock',
)
PACKAGES_BUSY = 'Your Linux is installing updates of its own right now. Setup waits for it to finish.'
SETUP_RUNNING = 'Setup is running in another window now. This is only a look.'


def at_work(computer):
    """What works on this computer now: its own updates, and (for a look alone) setup. The
    locks are read from Linux's list of them, never taken."""
    held = set(computer.said(['lslocks', '-n', '-o', 'PATH']).splitlines())
    pacman = (Path(computer.root) / host.PACMAN_LOCK.lstrip('/')).exists()
    found = [Finding(INFO, 'packages', PACKAGES_BUSY)] if pacman or held & set(PACKAGE_LOCKS) else []
    if computer.only_looking and neko_common.SHARED['setup_lock'] in held:
        found.append(Finding(INFO, 'setup', SETUP_RUNNING))
    return found


# ----- all of them

# The checks that can stop setup: run again right before the first change (stops_now).
CAN_STOP = (required, room, docker, clock, internet)
CHECKS = (
    already_here,
    linux,
    processor,
    memory,
    *CAN_STOP,
    drives,
    graphics,
    ports,
    tailscale_here,
    system,
    secure_boot,
    at_work,
)
UNCHECKED = "Setup couldn't check one thing on this computer ({what}). It goes on without it."


def looked(check, computer):
    """The check's findings; one that cannot read this computer says that instead."""
    try:
        return check(computer)
    except UNREADABLE:
        return [Finding(INFO, 'unchecked', filled(UNCHECKED, what=technical(check.__name__)))]


def gather(computer):
    """Every finding, in the page's order."""
    return [finding for check in CHECKS for finding in looked(check, computer)]


def of_kind(findings, kind):
    return [finding.words for finding in findings if finding.kind == kind]


def stops_now(computer):
    """The words of everything that stops setup, looked at now."""
    return of_kind([finding for check in CAN_STOP for finding in looked(check, computer)], STOP)
