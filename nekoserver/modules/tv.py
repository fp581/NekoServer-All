"""Steam on your TV: Steam with Big Picture, a browser and Bluetooth, installed for a
real non-root desktop user, with the packages each Linux family has for it."""

import guided_setup
import questions
import hashlib
import os
import platform
import pwd
import re
import shutil
import subprocess
from pathlib import Path
from neko_common import safe_path, atomic_write, atomic_json, ensure_directory, find_program
import host
from translatable import as_given, filled, listed, technical

DEPENDENCIES = ['system', 'recovery']
DESCRIPTION = 'Set up Steam on your TV: Steam, controller support and the TV shortcuts'
SCHEMA = 'org.gnome.settings-daemon.plugins.power'
POWER_KEY = 'sleep-inactive-ac-type'
REPORT = 'reports/tv-setup.json'
# The login autostart entry that opens Steam in Big Picture, inside the TV user's home.
# The name of Steam's shortcut, in the menu and (with Big Picture) in the login autostart.
STEAM_SHORTCUT = 'nekoserver-steam.desktop'
AUTOSTART = '.config/autostart/' + STEAM_SHORTCUT
IDLE_CHECK = 'tv:idle_suspend'
# The TV tests a person tries (picture, sound, controller, Steam) that each try of this
# step stands for: a "yes" here is their word for those tests too, so the finishing page
# (finish_states) does not ask them again.
HANDOFF_TESTS = {
    'display_audio_playback': ('picture', 'sound'),
    'controller': ('controller',),
    'steam_login_remote_play': ('steam',),
}


def command(argv, timeout=30):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


from gpu import graphics, vulkan_packages  # noqa: E402  (shared with hardware_video)
from neko_common import mounted_here


def previous_checks(root):
    """TV hardware tests already confirmed in an earlier run."""
    try:
        import json

        report = json.loads((Path(root) / REPORT).read_text())
        return {
            row['check']
            for row in report.get('checks', [])
            if isinstance(row, dict) and row.get('status') == 'user_confirmed'
        }
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def previous_user(config):
    """The account the TV was set up for in an earlier run (its report), or None."""
    try:
        import json

        name = json.loads((Path(config['data_mount']) / REPORT).read_text()).get('user')
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return name if isinstance(name, str) and re.fullmatch(r'[a-z_][a-z0-9_-]*[$]?', name) else None


CHOOSE_TV_USER = (
    'Put the name you log in to this server\'s desktop with under "user" in "tv" in the settings, then run setup again'
)


def account(name=None, uid=None):
    """The account with this name (or number). One that does not exist is a plain
    message saying what to set, not Python's "getpwnam(): name not found"."""
    try:
        return pwd.getpwnam(name) if name is not None else pwd.getpwuid(uid)
    except KeyError:
        shown = f'"{name}"' if name is not None else f'number {uid}'
        raise RuntimeError(f'There is no account {shown} on this server for the TV. {CHOOSE_TV_USER}') from None


def desktop_user(config):
    """The person the TV, its shortcuts and the desktop shortcuts are for. "auto" is who
    ran sudo the first time; later runs keep that account (the report says who), whoever
    runs setup then. tv.user names another account on purpose."""
    selected = config.get('tv', {}).get('user', 'auto')
    if selected == 'auto':
        sudo = previous_user(config) or os.environ.get('SUDO_USER')
        if sudo and sudo != 'root':
            user = account(sudo)
        else:
            uid = config.get('media', {}).get('uid', 1000)
            if type(uid) is not int:
                raise RuntimeError(f'The media user number in the settings is not a number. {CHOOSE_TV_USER}')
            user = account(uid=uid)
    else:
        if not isinstance(selected, str) or not re.fullmatch(r'[a-z_][a-z0-9_-]*[$]?', selected):
            raise RuntimeError(f'The TV user in the settings is not an account name. {CHOOSE_TV_USER}')
        user = account(selected)
    home = safe_path(user.pw_dir)
    if (
        user.pw_uid < 1000
        or user.pw_name == 'root'
        or user.pw_shell.endswith(('nologin', 'false'))
        or not home.is_absolute()
        or home == Path('/')
        or not home.is_dir()
        or home.stat().st_uid != user.pw_uid
    ):
        raise RuntimeError(
            'Steam on your TV needs a desktop account that is not root and owns its home folder. Set "user" under "tv" in my-config.json'
        )
    return user, home


def desktop_entry(name, exec_line, icon):
    return f'[Desktop Entry]\nType=Application\nName=NekoServer {name}\nExec={exec_line}\nIcon={icon}\nTerminal=false\nCategories=AudioVideo;Game;\nX-NekoServer-Managed=true\n'


def launchers(steam='/usr/bin/steam', browser='/usr/bin/firefox'):
    """The TV's own shortcuts, with the programs where this Linux keeps them. The
    dashboard, browser, Steam and app shortcuts come from the desktop step
    (modules/desktop.py), on every Linux."""
    return {
        STEAM_SHORTCUT: desktop_entry('Steam Big Picture', steam + ' -gamepadui', 'steam'),
        'nekoserver-youtube.desktop': desktop_entry(
            'YouTube', browser + ' --new-window https://www.youtube.com/', 'web-browser'
        ),
    }


def big_picture_on(config):
    """Steam starts in Big Picture when the TV user logs in: "big_picture" under "tv" is
    true and the TV is not switched off. Off when it was never answered."""
    opts = config.get('tv', {}) if isinstance(config.get('tv'), dict) else {}
    return opts.get('big_picture') is True and opts.get('wanted') is not False


def big_picture(ctx, prompt=None, output=None):
    """Whether Steam should start in Big Picture when the TV user logs in. The answer is
    "big_picture" under "tv" in the settings: asked once, only when someone is at the
    keyboard (Enter alone means yes), and saved there. Without a keyboard, or when the
    question is left, the saved answer counts, and none means no."""
    opts = ctx.config.setdefault('tv', {})
    if isinstance(opts.get('big_picture'), bool):
        return opts['big_picture']
    if not guided_setup.interactive(ctx):
        return False
    output = output or print
    while True:
        try:
            typed = questions.ask('tv_big_picture', prompt).strip().lower()
        except EOFError:
            output('')
            return False
        if typed in ('', 'yes', 'y', 'no', 'n'):
            break
        output('Please type yes or no.')
    opts['big_picture'] = typed in ('', 'yes', 'y')
    guided_setup.save_settings(ctx)
    return opts['big_picture']


def autostart_files(steam, wanted):
    """{name: text} of the login autostart entry: Steam in Big Picture when it is
    `wanted`, else nothing."""
    return {STEAM_SHORTCUT: launchers(steam)[STEAM_SHORTCUT]} if wanted else {}


def remove_autostart(home, user, recorded, log):
    """NekoServer's own Big Picture autostart entry taken away: one the TV step recorded
    or marked as NekoServer's. A file of someone else's, or one reached through a link,
    stays as it is."""
    try:
        path = safe_path(home / AUTOSTART)
    except RuntimeError:
        return
    if path.is_file() and own_launcher(path, home, user, recorded):
        path.unlink()
        log(filled('Steam: no longer starts in Big Picture when {user} logs in.', user=as_given(user.pw_name)))


def browser():
    """The web browser already on this PC (the desktop step's list), or None."""
    from modules.desktop import BROWSERS

    return next((found for found in (find_program(name) for name in BROWSERS) if found), None)


# The XDG settings folder in a home.
USER_CONFIG = '.config'


def user_command(user, home, argv):
    return [
        'runuser',
        '-u',
        user.pw_name,
        '--',
        'env',
        'HOME=' + str(home),
        'XDG_CONFIG_HOME=' + str(home / USER_CONFIG),
        'XDG_DATA_HOME=' + str(home / '.local/share'),
        *argv,
    ]


def desktop_folder(user, home):
    """The desktop user's Desktop folder, or None when there is none to put shortcuts in:
    xdg-user-dirs sets it to the home folder itself when ~/Desktop was deleted (common
    with a window manager), and shortcuts would then land loose in the home folder. The
    menu entries are made either way."""
    if not shutil.which('xdg-user-dir'):
        return home / 'Desktop'
    result = command(user_command(user, home, ['xdg-user-dir', 'DESKTOP']))
    if result.returncode:
        return home / 'Desktop'
    value = safe_path(result.stdout.strip().rstrip('/') or '/')
    if value == home:
        return None
    if not value.is_absolute() or home not in value.parents:
        raise RuntimeError('Desktop location must be a non-symlink directory inside the user home')
    return value


def ensure_user_dir(path, home, user):
    path = safe_path(path)
    if path != home and home not in path.parents:
        raise RuntimeError('User directory outside the selected home')
    for item in reversed((path, *path.parents)):
        if item == home or home in item.parents:
            user_folder(item, user)


def user_folder(item, user):
    """One folder of the user's home, theirs: made theirs, handed over when a cut-off run
    left it root's and empty, refused when it is someone else's or not a folder."""
    if not item.exists():
        ensure_directory(item, 0o755, user.pw_uid, user.pw_gid)
        return
    if left_by_a_cut_off_run(item):
        os.chown(item, user.pw_uid, user.pw_gid, follow_symlinks=False)
    if not item.is_dir() or item.stat().st_uid != user.pw_uid:
        raise RuntimeError('Existing TV user directory has incompatible ownership/type')


def left_by_a_cut_off_run(item):
    """An empty folder of root's in the user's home: what an older release's run, cut off
    between making a folder and handing it to the user, could leave behind. Handed over."""
    return item.is_dir() and not item.is_symlink() and item.stat().st_uid == 0 and not any(item.iterdir())


def recorded_launchers(root):
    """{path inside the home: sha256} of the launchers the TV step wrote last time (its report)."""
    try:
        import json

        value = json.loads((Path(root) / REPORT).read_text()).get('launchers_sha256')
    except (OSError, ValueError, AttributeError):
        return {}
    return value if isinstance(value, dict) else {}


def own_launcher(path, home, user, recorded):
    """A launcher NekoServer wrote and nobody changed since: exactly what the last run
    recorded, or marked as NekoServer's and owned by the desktop user. It is brought up to
    date when the browser or Steam it opens moved (another browser installed, say)."""
    if not path.is_file() or path.is_symlink() or path.stat().st_uid != user.pw_uid:
        return False
    payload = path.read_bytes()
    try:
        rel = str(path.relative_to(home))
    except ValueError:
        return False
    return recorded.get(rel) == hashlib.sha256(payload).hexdigest() or b'\nX-NekoServer-Managed=true\n' in payload


def check_launchers(destinations, user, home, recorded):
    """Stop before anything changes when a launcher or a folder on the way is someone's own."""
    for given, text in destinations.items():
        path = safe_path(given)
        current = path.exists() and path.is_file() and path.read_text(errors='replace') == text
        if path.exists() and not current and not own_launcher(path, home, user, recorded):
            raise RuntimeError(
                'The TV shortcut there is not the one NekoServer made. Setup leaves your shortcut as it is'
            )
        if path.exists() and (path.stat().st_uid != user.pw_uid or not path.stat().st_mode & 0o100):
            raise RuntimeError(
                'The TV shortcut there has the wrong owner, or cannot be started. Setup leaves the file as it is: look at it, then run setup again'
            )
        check_folders_on_the_way(path, user, home)


def check_folders_on_the_way(path, user, home):
    for ancestor in (path.parent, *path.parent.parents):
        if (
            (ancestor == home or home in ancestor.parents)
            and ancestor.exists()
            and (not ancestor.is_dir() or ancestor.stat().st_uid != user.pw_uid)
        ):
            raise RuntimeError('TV shortcut directory is not owned by the desktop user')


def write_launchers(destinations, user, home, recorded):
    """The launchers written: new ones, and NekoServer's own ones that are out of date."""
    for path, text in destinations.items():
        ensure_user_dir(path.parent, home, user)
        if path.exists() and (path.read_text(errors='replace') == text or not own_launcher(path, home, user, recorded)):
            continue
        atomic_write(path, text, 0o755)
        os.chown(path, user.pw_uid, user.pw_gid, follow_symlinks=False)


def sleep_blocked(run=command):
    """The server-OS step has masked every sleep target: no desktop setting can put the
    PC to sleep, whatever desktop (KDE, XFCE, GNOME) the TV user runs."""
    from modules.server_os import TARGETS

    result = run(['systemctl', 'is-enabled', *TARGETS])
    states = result.stdout.split()
    return len(states) == len(TARGETS) and all(s == 'masked' for s in states)


def power_setup(user, home, run=command, blocked=None):
    """Keep the desktop from suspending the PC. The system-wide block (server_os) is what
    counts; GNOME's own suspend-on-AC setting is switched off too where it exists, so
    its power panel agrees. Other desktops have no such setting to change here."""
    if (blocked or (lambda: sleep_blocked(run)))():
        return {'check': IDLE_CHECK, 'status': 'pass', 'reason': 'sleep is blocked system-wide'}
    if not shutil.which('gsettings') or not shutil.which('dbus-run-session'):
        return {
            'check': IDLE_CHECK,
            'status': 'needs_setup',
            'reason': 'Disable automatic AC suspend in desktop power settings to keep the server running',
        }

    def call(args):
        return run(user_command(user, home, ['dbus-run-session', '--', 'gsettings', *args]))

    writable = call(['writable', SCHEMA, POWER_KEY])
    if writable.returncode or writable.stdout.strip() != 'true':
        return {
            'check': IDLE_CHECK,
            'status': 'needs_setup',
            'reason': 'Setup cannot change the desktop\'s sleep setting on power (it is missing or locked). Check the desktop\'s power settings',
        }
    result = call(['set', SCHEMA, POWER_KEY, 'nothing'])
    saved = call(['get', SCHEMA, POWER_KEY])
    return {
        'check': IDLE_CHECK,
        'status': 'pass'
        if not result.returncode and not saved.returncode and saved.stdout.strip() == "'nothing'"
        else 'needs_setup',
    }


def keep_awake(user, home, log):
    """The sleep check, plus GNOME's own setting aligned where it exists (a desktop
    without it is fine: the system-wide block is what counts)."""
    result = power_setup(user, home)
    if result['status'] == 'pass' and shutil.which('gsettings') and shutil.which('dbus-run-session'):
        gnome = power_setup(user, home, blocked=lambda: False)
        if gnome['status'] != 'pass':
            log('TV: no GNOME power setting to change (another desktop); sleep stays blocked system-wide')
    return result


# Why Steam on your TV is not available on this Linux.
NO_STEAM_PACKAGE = {
    'rhel': (
        'RHEL, Rocky Linux, AlmaLinux and CentOS Stream have no Steam package. Flatpak Steam is the way there, which '
        'NekoServer does not set up yet.'
    ),
    'leap': (
        'openSUSE Leap has no Steam package. Flatpak Steam is the way there, which NekoServer does not set up yet.'
    ),
}
NO_DESKTOP = 'This server has no desktop (it is a server install), so there is no TV to set up. Your apps work on your other devices.'
# A display server or a desktop session: without one of these nobody sees a desktop here.
DESKTOP_PROGRAMS = (
    'Xorg',
    'Xwayland',
    'gnome-shell',
    'startplasma-wayland',
    'startplasma-x11',
    'xfce4-session',
    'cinnamon-session',
    'mate-session',
    'lxqt-session',
)
# What each Linux family needs switched on before its repositories offer Steam (and the
# 32-bit libraries Steam needs). NekoServer never changes these itself: they are the
# owner's choice, and setup says exactly what to run.
STEAM_SOURCES = {
    'arch': (
        'Switch on the multilib repository: in /etc/pacman.conf remove the # before [multilib] and its Include line, '
        'then run  sudo pacman -Syu .'
    ),
    'debian': (
        "Allow 32-bit packages and Debian's contrib and non-free sections: run  sudo dpkg --add-architecture i386 , "
        'add  contrib non-free  to every Components: line in /etc/apt/sources.list.d/*.sources (or to each deb line '
        'of /etc/apt/sources.list), then run  sudo apt update .'
    ),
    'ubuntu': (
        "Allow 32-bit packages and Ubuntu's multiverse section: run  sudo dpkg --add-architecture i386 && sudo "
        'add-apt-repository multiverse && sudo apt update .'
    ),
    'fedora': (
        "Switch on RPM Fusion's Steam repository, Fedora's third-party source for it: run  sudo dnf install "
        'fedora-workstation-repositories && sudo dnf config-manager setopt rpmfusion-nonfree-steam.enabled=1 .'
    ),
    'suse': (
        "Add openSUSE's non-OSS repository: run  sudo zypper addrepo -f https://download.opensuse.org/tumbleweed/"
        'repo/non-oss/ repo-non-oss  (Slowroll: https://download.opensuse.org/slowroll/repo/non-oss/), then  sudo '
        'zypper refresh .'
    ),
}
OTHER_STEAM_SOURCE = 'Switch on the repository your Linux keeps Steam in.'


def has_desktop(which=shutil.which):
    return any(which(name) for name in DESKTOP_PROGRAMS)


def unavailable_reason(family):
    """Why this Linux can't have Steam from its repositories (None when it can): RHEL
    and its rebuilds don't package it, and openSUSE Leap 16 dropped it with the 32-bit
    libraries it needs (Tumbleweed and Slowroll have it, in non-OSS)."""
    if family.name == 'rhel':
        return NO_STEAM_PACKAGE['rhel']
    if family.name == 'suse' and family.release.get('ID') == 'opensuse-leap':
        return NO_STEAM_PACKAGE['leap']
    return None


def steam_source(family):
    """What to switch on before this family's repositories offer Steam (whole sentences)."""
    if family.name == 'debian' and family.ubuntu():
        return STEAM_SOURCES['ubuntu']
    return STEAM_SOURCES.get(family.name, OTHER_STEAM_SOURCE)


def steam_ready(family):
    """The repositories can supply Steam's 32-bit side. On Debian and Ubuntu the i386
    architecture must be allowed first: without it apt still lists steam-installer, and
    installing it fails on its i386 libraries ("held broken packages")."""
    return family.name != 'debian' or 'i386' in family.foreign_architectures()


def unoffered(family, packages):
    """Those of `packages` the repositories switched on here do not offer, Steam among
    them while they can't supply its 32-bit side (steam_ready)."""
    return [p for p in packages if not family.available(p) or (p == 'steam' and not steam_ready(family))]


def available():
    """TV setup can run on this PC: its Linux has Steam and the PC has a desktop. The
    same decision as the step itself (not_possible), so acceptance never asks for TV
    checks on a PC the step skipped (a server without a desktop, say)."""
    return host.detect() is not None and unavailable_reason(host.current()) is None and has_desktop()


def not_possible(ctx):
    """Why TV setup can't run on this PC (an unavailable result), or None when it can."""
    if os.geteuid() != 0:
        raise RuntimeError('Setting up Steam on your TV needs administrator rights: run setup with sudo.')
    if platform.machine() != 'x86_64' or not host.supported():
        raise RuntimeError('Steam on your TV cannot be set up on this system yet.')
    reason = unavailable_reason(host.current())
    if reason:
        return {'status': 'unavailable', 'reason': reason}
    if not shutil.which('runuser'):
        raise RuntimeError(
            'Setting up Steam on your TV needs the runuser program, to change the desktop account\'s settings as '
            'that account. Install it (it comes with util-linux), then run setup again.'
        )
    if not has_desktop():
        # No desktop on this PC (a server install): there is nothing to show on a TV.
        ctx.log(
            'Steam on your TV: skipped, because this server has no desktop (no graphical session is installed), so '
            'there is nothing to show on a TV.'
        )
        return {'status': 'unavailable', 'reason': NO_DESKTOP}
    return None


FLATPAK_STEAM = 'com.valvesoftware.Steam'
SYSTEM_FLATPAKS = Path('/var/lib/flatpak')


def flatpak_steam(home, which=shutil.which, system=SYSTEM_FLATPAKS):
    """The command that starts a Flatpak Steam already on this PC (for everyone, or in
    the TV user's own Flatpaks), or None. The TV step uses it rather than installing a
    second Steam from the distribution beside it."""
    flatpak = find_program('flatpak', which)
    folders = (Path(system), Path(home) / '.local/share/flatpak')
    if flatpak and any((folder / 'app' / FLATPAK_STEAM / 'current').exists() for folder in folders):
        return f'{flatpak} run {FLATPAK_STEAM}'
    return None


def wanted_packages(opts, vendors, has_browser, flatpak=False):
    """The packages the TV step installs: Steam (unless a Flatpak Steam is there:
    `flatpak`) and its controller rules, the Vulkan driver for Intel or AMD graphics
    (`vendors`: gpu.graphics), Firefox when the PC has no browser yet, and Bluetooth
    unless tv.bluetooth is false."""
    packages = [*([] if flatpak else ['steam']), 'steam-devices', *vulkan_packages(vendors)]
    if not has_browser:
        packages.append('firefox')
    if opts.get('bluetooth', True):
        packages += ['bluez', 'bluez-utils']
    return packages


def run(ctx):
    if not ctx.apply:
        ctx.log('Steam on your TV is set up by the tv or full profile with --apply')
        return
    # Switched off is skipped before anything else: an option the person turned off is
    # never reported as "not available on this system".
    if switched_off(ctx.config):
        ctx.log('Steam on your TV: skipped, because it is switched off in setup.')
        return
    impossible = not_possible(ctx)
    if impossible:
        return impossible
    family = host.current()
    if left_out_by_choice(ctx):
        ctx.log('Steam on your TV: skipped, as you chose.')
        return
    cfg = ctx.config
    opts = cfg.get('tv', {})
    user, home, root = checked_places(cfg, opts)
    desktop = desktop_folder(user, home) if opts.get('desktop_shortcuts', True) else None
    flatpak = flatpak_steam(home)
    if flatpak:
        ctx.log(
            filled(
                'TV: Steam from Flatpak ({flatpak}) is already on this server, so the TV uses it and no second Steam '
                'is installed.',
                flatpak=technical(FLATPAK_STEAM),
            )
        )
    steam_program, browser_program = expected_programs(family, flatpak)
    starts = big_picture(ctx)
    destinations = launcher_places(
        launchers(steam_program, browser_program), home, desktop, autostart_files(steam_program, starts)
    )
    # Inspect every launcher/ancestor before any packages, power settings or files change.
    recorded = recorded_launchers(root)
    check_launchers(destinations, user, home, recorded)
    if opts.get('keep_awake', True):
        power_folder_is_theirs(home, user)
    vendors = graphics()
    if not vulkan_packages(vendors):
        say_no_vulkan(ctx, vendors)
    packages = wanted_packages(opts, vendors, bool(browser()), flatpak=bool(flatpak))
    not_offered = packages_installed(ctx, family, packages, flatpak)
    if not_offered:
        return not_offered
    steam_program = flatpak or find_program('steam') or steam_program
    browser_program = browser() or browser_program
    programs_are_there(steam_program, browser_program)
    files = launchers(steam_program, browser_program)
    destinations = {path: files[path.name] for path in destinations}
    if not starts:
        remove_autostart(home, user, recorded, ctx.log)
    results = [{'check': 'tv:packages', 'status': 'pass'}]
    if opts.get('bluetooth', True):
        results.append(bluetooth_row())
    write_launchers(destinations, user, home, recorded)
    if opts.get('keep_awake', True):
        ensure_user_dir(home / USER_CONFIG, home, user)
        results.append(keep_awake(user, home, ctx.log))
    results.append({'check': 'tv:launchers', 'status': 'pass'})
    results += confirmed_rows(ctx, root, handoffs(opts))
    write_report(root, user, home, results, destinations)
    ctx.log(
        filled(
            'TV shortcuts installed for {user}. Next, test the Steam sign-in, Remote Play, the controller and the '
            'TV picture. The report: {report}',
            user=as_given(user.pw_name),
            report=technical(str(root / REPORT)),
        )
    )
    if any(row['status'] == 'needs_setup' for row in results):
        return {
            'status': 'needs_setup',
            # The server's side is done: the tests are for the person, when they like (installer.outcome).
            'later': True,
            'reason': 'Steam on your TV is installed but not tested yet. To test the Steam sign-in, the controller, '
            'picture and sound, run  sudo bash install.sh  in a terminal on the server.',
        }
    return {
        'status': 'configured',
        'reason': 'Steam on your TV is set up, and you confirmed its tests (tv-setup.json).',
    }


def checked_places(cfg, opts):
    """(the desktop's account, its home, the app SSD for the TV's report), once the TV's
    switches are true or false and the SSD is mounted."""
    user, home = desktop_user(cfg)
    if any(key in opts and type(opts[key]) is not bool for key in ('desktop_shortcuts', 'bluetooth', 'keep_awake')):
        raise RuntimeError(
            'The TV settings "desktop_shortcuts", "bluetooth" and "keep_awake" under "tv" in my-config.json must each '
            'be true or false. Setup stops until they are fixed.'
        )
    root = safe_path(cfg['data_mount'])
    if not mounted_here(root):
        raise RuntimeError(
            'The apps drive is not open, and the TV step keeps its report there. Check that the apps drive is '
            'connected, then run setup again.'
        )
    return user, home, root


def expected_programs(family, flatpak):
    """(Steam, the browser) the launchers start: the ones here, else where this Linux's
    packages put them. The browser already here opens YouTube; Firefox is installed only
    where there is none."""
    steam = flatpak or find_program('steam') or ('/usr/games/steam' if family.name == 'debian' else '/usr/bin/steam')
    return steam, browser() or (
        '/usr/bin/firefox-esr' if family.name == 'debian' and not family.ubuntu() else '/usr/bin/firefox'
    )


def programs_are_there(steam_program, browser_program):
    """The programs the launchers start are installed (Steam's first word: a Flatpak's
    command has more)."""
    for binary in (steam_program.split()[0], browser_program):
        if not Path(binary).is_file():
            raise RuntimeError(
                filled(
                    'A program a TV shortcut starts is not installed, so the shortcut would not work: {program}. '
                    'Install it, then run setup again.',
                    program=technical(binary),
                )
            )


def launcher_places(files, home, desktop, autostart=None):
    """{where each launcher goes: its text}: the user's applications, the desktop when
    the shortcuts are wanted there (`desktop`, else None), and the login autostart
    folder for the `autostart` entries (autostart_files)."""
    destinations = {home / '.local/share/applications' / name: text for name, text in files.items()}
    if desktop:
        destinations.update({desktop / name: text for name, text in files.items()})
    destinations.update({home / AUTOSTART: text for text in (autostart or {}).values()})
    return destinations


def say_no_vulkan(ctx, vendors):
    """Said when this PC has no graphics chip a Vulkan driver package is for."""
    if 'nvidia' in vendors:
        ctx.log(
            "TV: no Intel or AMD graphics chip was found (NVIDIA needs its maker's driver, installed your Linux's own "
            'way), so Steam is installed without a Vulkan driver package.'
        )
    else:
        ctx.log('TV: no Intel or AMD graphics chip was found, so Steam is installed without a Vulkan driver package.')


def switched_off(config):
    """Whether the person switched Steam on your TV off (setup's first page saves it)."""
    section = config.get('tv')
    return isinstance(section, dict) and section.get('wanted') is False


def left_out_by_choice(ctx):
    """The person said no to the TV (asked only when the first page left it open)."""
    return (
        guided_setup.wanted(
            ctx,
            'tv',
            'Set up Steam on your TV',
            [
                'If a TV is plugged into this server, NekoServer installs Steam with controller and graphics',
                'support, Bluetooth for a controller and a YouTube shortcut, and helps you test them on the TV.',
                'Skip it if this server has no TV; your apps work on your other devices either way.',
            ],
        )
        is False
    )


def power_folder_is_theirs(home, user):
    """The desktop's power settings folder is the user's own (or not there yet)."""
    power_dir = safe_path(home / USER_CONFIG)
    if power_dir.exists() and (not power_dir.is_dir() or power_dir.stat().st_uid != user.pw_uid):
        raise RuntimeError(
            filled(
                "The desktop's power settings folder belongs to another account, so setup does not change it: "
                '{folder}. Give it back to {user}, then run setup again.',
                folder=technical(str(power_dir)),
                user=as_given(user.pw_name),
            )
        )


def packages_installed(ctx, family, packages, flatpak):
    """The TV's packages installed where they are missing; a needs_setup result that says
    what to switch on when the repositories here do not offer them
    (nothing is changed then). Flatpak Steam runs without steam-devices."""
    missing = [p for p in packages if not family.installed(p)]
    unavailable = unoffered(family, missing)
    if flatpak and 'steam-devices' in unavailable:
        # Flatpak Steam runs without it; only some controllers need its rules.
        ctx.log(
            filled(
                'TV: steam-devices (controller rules) is not offered here; most controllers work in Flatpak Steam '
                'without it. If yours is not seen: {how} Then run setup again.',
                how=steam_source(family),
            )
        )
        packages = [p for p in packages if p != 'steam-devices']
        missing = [p for p in missing if p != 'steam-devices']
        unavailable = [p for p in unavailable if p != 'steam-devices']
    if unavailable:
        ctx.log(
            filled(
                'TV packages that the repositories switched on here do not offer: {packages}. NekoServer changes no '
                'repository itself.',
                packages=listed([technical(family.names(p)[0]) for p in unavailable]),
            )
        )
        return {
            'status': 'needs_setup',
            'reason': filled(
                'Steam and its packages are not in the repositories switched on here. To get them: {how} Then try '
                'again (nothing was changed)',
                how=steam_source(family),
            ),
        }
    if missing:
        ctx.log(filled('Installing the TV packages: {packages}', packages=listed([technical(p) for p in missing])))
        try:
            family.install(missing, timeout=1800)
        except RuntimeError as exc:
            raise RuntimeError(
                filled(
                    'The TV packages could not be installed. Update the system as usual, then try again. {problem}',
                    problem=str(exc),
                )
            ) from None
    if not all(family.installed(p) for p in packages):
        raise RuntimeError(
            'Setup installed the TV packages, but some of them are still missing afterwards. Run setup again; if '
            'this comes back, update the system as usual first.'
        )
    return None


def bluetooth_row():
    """Bluetooth switched on for a controller, and the report's row for it."""
    enabled = command(['systemctl', 'enable', '--now', 'bluetooth.service'])
    active = command(['systemctl', 'is-active', '--quiet', 'bluetooth.service'])
    return {
        'check': 'tv:bluetooth_service',
        'status': 'pass' if not enabled.returncode and not active.returncode else 'needs_setup',
    }


def handoffs(opts):
    """What only the person can do and test on the TV: (key, title, steps, what opens)."""
    return [
        (
            'steam_login_remote_play',
            'Steam sign-in and Remote Play',
            [
                'In Steam on this server, sign into your own account. Approve any external sign-in/2FA directly in Steam.',
                'On your MAIN gaming PC, sign into Steam and enable Remote Play in Steam settings. '
                'The installer cannot open settings on that other PC.',
                'On this server, start a Remote Play stream from that PC and test a game.',
            ],
            [('steam', '')],
        ),
        (
            'controller',
            'Pair and test the Xbox controller',
            [
                'Connect the controller by USB, or put it into Bluetooth pairing mode and pair it in settings.',
                'In Steam, open controller settings and test buttons, sticks and navigation. '
                'Some dongle/controller models need an additional compatible driver.',
            ],
            [('bluetooth', ''), ('steam', '')] if opts.get('bluetooth', True) else [('steam', '')],
        ),
        (
            'display_audio_playback',
            'Test TV picture, audio and playback',
            [
                'On the connected TV, check the intended HDMI resolution and refresh rate in display settings.',
                'Play a permitted sample in the browser, check TV audio, and use the controller to navigate.',
                'It counts only once tested on this real TV, sound and controller together.',
            ],
            [('settings', ''), ('url', 'https://www.youtube.com/')],
        ),
    ]


def confirmed_rows(ctx, root, steps):
    """The TV's tests as one part with one question, and a row for each: confirmed by
    the person, or still to do."""
    # One part with one question (in the window, a sliding yes for each): the tests
    # confirmed in an earlier run are not asked for again.
    before = [key for key, *_ in steps if ('tv:' + key) in previous_checks(root)]
    confirmed = guided_setup.part(
        ctx,
        'Try the TV: Steam, the controller, picture and sound',
        [{'id': key, 'title': title, 'lines': instructions} for key, title, instructions, _ in steps],
        'tv_worked',  # the question's words are in questions.py
        done=before,
        targets=[('steam', '')],
    )
    return [
        {
            'check': 'tv:' + key,
            'status': 'user_confirmed' if key in confirmed else 'needs_setup',
            'reason': 'You confirmed it in the terminal. NekoServer did not test the hardware itself',
        }
        for key, _title, _instructions, _targets in steps
    ]


def write_report(root, user, home, results, destinations):
    """The TV's report on the SSD: whose desktop, every check, and each launcher's checksum."""
    atomic_json(
        root / REPORT,
        {
            'user': user.pw_name,
            'checks': results,
            'launchers_sha256': {
                str(path.relative_to(home)): hashlib.sha256(text.encode()).hexdigest()
                for path, text in destinations.items()
            },
        },
    )
