"""What setup is about to change on this computer, in words, for the page that is shown
before it changes anything (readiness_page.py).

Made from what setup itself goes by: the package names and the makers' package servers of
this Linux's family (host.py), the graphics drivers (gpu.py) and install.sh's own list of the
small tools that are missing. A package added there appears here by itself."""

import urllib.parse

import drive_table
import gpu
import host
import readiness
from translatable import filled, listed, technical

ALWAYS = 'Always, whatever you choose'
IF_CHOSEN = 'Only if you choose them'
NEVER = 'Never'
AGAIN = 'On this server'

ARCH_UPDATE = (
    "All of your Linux's own programs are brought up to date first (pacman -Syu), because Arch-based Linux supports "
    'nothing less. This can need a restart afterwards.'
)
SOURCES_REPAIRED = (
    "If an earlier NekoServer left a wrong entry for Docker's or Tailscale's package server, setup puts it right."
)
TOOLS = "Small tools this Linux does not have yet are installed: {packages}."
PROGRAMS = 'These programs are installed: {packages}.'
MAKERS = "They come from your Linux's own package servers, and from these, which setup adds: {sites}."
OWN_SERVERS = "They come from your Linux's own package servers."
EPEL = 'EPEL, the extra package source for this Linux, is added.'
BUILD_TOOLS = (
    "If NekoServer's ready-made background program can't be downloaded, Rust and a C compiler are installed to build "
    'it here ({packages}).'
)
SELINUX_RULES = "NekoServer's own rules are added to SELinux ({packages})."
ALWAYS_AFTER = (
    "Docker, Tailscale and NekoServer's own background services are switched on. They run the apps, the backups, the "
    'updates and the dashboard.',
    'Sleep and suspend are switched off, so the server stays awake.',
    'Folders are made for the apps and your files, on the drives you choose, and for NekoServer itself.',
    'A few system files are changed: the list of drives (/etc/fstab, with a copy saved first), the settings of Docker, '
    'and those for sleep, the power button and the size of the system log.',
    'A system group is made (nekoserver-control). No user account is made.',
)
# What a part installs besides its app, by NekoServer's names (host.py), and what it is for.
OPTIONAL = (
    (('samba',), '{packages}: to share folders with the computers at home.'),
    (('caddy',), "{packages}: for the apps' addresses at home."),
    (('nfs-utils', 'open-iscsi'), '{packages}: to use a NAS.'),
    (('steam',), '{packages}: for Steam on your TV.'),
    (('restic',), '{packages}: for a Family Nest.'),
    (('mdadm',), '{packages}: with a media drive that NekoServer prepares, so it can get a second one later.'),
)
VIDEO_DRIVERS = '{packages}: so that films are converted on the graphics chip.'
NEVER_DONE = (
    drive_table.ONLY_NEW_DRIVES,
    'Setup never changes firewall rules, and never opens a port on your router.',
    'Setup never touches the containers of another program.',
)
KEPT = 'NekoServer is set up again from this folder. Your apps, settings and files are kept.'


def named(family, wanted):
    """This Linux's names of the packages (`wanted`: NekoServer's own names), as words."""
    return listed([technical(name) for one in wanted for name in family.names(one)])


def package_sources(family):
    """Where the programs come from: this Linux's own servers, and the makers' setup adds."""
    sites = [urllib.parse.urlsplit(maker.address).hostname for maker in family.repositories.values()]
    if not sites:
        return [OWN_SERVERS]
    lines = [filled(MAKERS, sites=listed([technical(site) for site in dict.fromkeys(sites)]))]
    return [*lines, EPEL] if family.name == 'rhel' else lines


def first_changes(computer, family):
    """What happens before anything of NekoServer is installed."""
    lines = [ARCH_UPDATE] if family.name == 'arch' else []
    if family.name == 'debian':
        lines.append(SOURCES_REPAIRED)
    if computer.missing_tools:
        lines.append(filled(TOOLS, packages=listed([technical(tool) for tool in computer.missing_tools])))
    return lines


def always(computer, family):
    lines = [
        *first_changes(computer, family),
        filled(PROGRAMS, packages=named(family, host.APP_PACKAGES)),
        *package_sources(family),
        filled(BUILD_TOOLS, packages=named(family, host.TOOLCHAIN_PACKAGES)),
    ]
    if readiness.selinux_on(computer):
        lines.append(filled(SELINUX_RULES, packages=listed([technical(name) for name in family.selinux_packages])))
    return [*lines, *ALWAYS_AFTER]


def if_chosen(computer, family):
    lines = [filled(words, packages=named(family, wanted)) for wanted, words in OPTIONAL]
    drivers = [name for chip in computer.graphics() for name in gpu.VIDEO.get(chip, ())]
    if drivers:
        lines.append(filled(VIDEO_DRIVERS, packages=named(family, drivers)))
    return lines


def ahead(computer):
    """[(title, lines)]: what setup is about to change on this computer, and what it never does."""
    family = computer.family()
    if family is None:
        return []
    return [
        (ALWAYS, always(computer, family)),
        (IF_CHOSEN, if_chosen(computer, family)),
        (NEVER, list(NEVER_DONE)),
    ]


def ahead_again(computer):
    """The short form, on a server that is set up already: only what changes this time."""
    family = computer.family()
    return [(AGAIN, [*(first_changes(computer, family) if family else []), KEPT])]
