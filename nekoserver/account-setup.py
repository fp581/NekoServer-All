#!/usr/bin/env python3
"""Interactive account setup for already deployed NekoServer apps."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import account_store
import account_setup
import backup_secrets
import native_runtime
import setup_progress
from guided_setup import terminal_qr
from translatable import filled, listed, technical
from modules.accounts import finish_pending, where_saved
from types import SimpleNamespace
from neko_common import (
    SETTINGS_HELP,
    safe_path,
    settings_path,
    verify_storage,
    checked_settings,
    default_settings,
    media_services,
    navidrome_login,
    without_stop,
)
from recovery_tools import lock


SHOW_HELP = (
    'To see one app\'s username and password on this screen, one at a time:  '
    'sudo python3 account-setup.py show jellyfin  (leave out the app name to choose from a list).'
)
SHOW_WARNING = (
    'This puts a password on the screen. Check that nobody else can see it, and do not take a '
    'photo or screenshot of it.'
)
# Moves to the top, clears the screen and, in most terminals, the lines scrolled out of view too.
CLEAR_SCREEN = '\033[H\033[2J\033[3J'
# A word on Navidrome's two logins, whose names alone do not say which one is yours.
# An older server: the phones play music with the listener.
SHOW_HINT = {
    'navidrome_listener': 'Phones and computers set up so far use this one: it is the account for playing '
    'music (not an administrator). Playlists and favourites belong to the login that made them.',
    'navidrome': 'The administrator, for managing Navidrome. Phones set up so far play music with the other '
    'Navidrome login, the listener.',
}
# A server whose Navidrome logins were made by the App passwords step: the administrator is yours.
SHOW_HINT_ADMINISTRATOR = {
    'navidrome': 'Your Navidrome login, on your phone and computer too.',
    'navidrome_listener': "NekoServer's own login for checking the music library (not an administrator). "
    'Yours is the Navidrome administrator.',
}


def show_hints(settings):
    """The hints for this server's Navidrome logins (neko_common.navidrome_login)."""
    try:
        config = json.loads(settings_path(settings).read_text())
    except (OSError, ValueError, RuntimeError):
        return SHOW_HINT
    return SHOW_HINT_ADMINISTRATOR if navidrome_login(config) == 'navidrome' else SHOW_HINT


def show_refused(screen):
    """Why the logins cannot be shown here, or ''. They are shown only to root (the file
    they come from is root's alone) and only on a terminal screen: never into a pipe, a
    file or a log, where a password would stay behind."""
    if os.geteuid() != 0:
        return filled(
            'Run it with sudo (only the administrator may see the passwords):  {command}',
            command=technical(filled('sudo python3 {tool} show', tool=str(Path(__file__).resolve()))),
        )
    if not screen.isatty():
        return (
            'The passwords are shown only on a screen, never into a file, a log or another program. '
            'Run this in a terminal window.'
        )
    return ''


def saved_logins(settings):
    """The saved logins, from the SSD the settings name (checked to be that drive)."""
    config = json.loads(settings_path(settings).read_text())
    verify_storage(config, keys=('data_ssd',))
    return account_store.load(config)['apps']


# The login screen's questions, in the setup window's words (where Enter is its Send).
HIDE_ASKED = 'Press Send to hide it (the screen is cleared).'
SHOW_ASKED = 'Type a number to show that login'


def show_entry(app, entry, prompt, output, qr, hints=SHOW_HINT):
    """One login on the screen until Enter, then the screen is cleared."""
    output(SHOW_WARNING + '\n')
    output(account_store.APPS[app][0])
    if app in hints:
        output('  ' + hints[app])
    if entry['state'] != 'verified':
        output('  (Setup has not confirmed this login yet: it may not work until setup has finished.)')
    output('  Username: ' + entry['username'])
    # Far apart, for a phone's camera to copy one without the other.
    output('\n' * 4)
    output('  Password: ' + entry['password'])
    code = qr(entry['password'])
    if code:
        output(
            '\n  Or scan this code with the phone camera: it shows the password as text you can copy and '
            'paste into the app.\n' + code
        )
    output('  Capital letters matter: type it exactly as shown.')
    try:
        with setup_progress.asked_as('text', HIDE_ASKED):
            prompt('\nPress Enter to hide it (the screen is cleared). ')
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        output(CLEAR_SCREEN)


def show_menu(logins, prompt, output, qr, hints=SHOW_HINT):
    """A numbered list of the saved logins; each number shows one. Enter stops."""
    names = [app for app in account_store.APPS if app in logins]
    while True:
        output('Saved logins:')
        menu = [(str(number), account_store.APPS[app][0]) for number, app in enumerate(names, 1)]
        for number, name in menu:
            setup_progress.say_as(setup_progress.CHOICE, output, f'  {number}. {name}')
        try:
            with setup_progress.asked_as('choice', SHOW_ASKED, menu):
                answer = prompt('Type a number to show that login (press Enter to stop): ').strip()
        except (EOFError, KeyboardInterrupt):
            return
        if not answer:
            return
        if answer.isdecimal() and 1 <= int(answer) <= len(names):
            show_entry(names[int(answer) - 1], logins[names[int(answer) - 1]], prompt, output, qr, hints)
        else:
            output('Type one of the numbers above, or press Enter to stop.')


def show(settings, app=None, prompt=input, output=print, qr=terminal_qr, screen=sys.stdout):
    """`account-setup.py show [APP]`: one app's saved login on this screen, as text and
    as a QR code, so it can go onto a phone without reading the whole password file.
    Nothing is written to a log or a file."""
    problem = show_refused(screen)
    if problem:
        output(problem)
        return 2
    try:
        logins = saved_logins(settings)
    except RuntimeError as exc:
        output(
            filled(
                "The saved logins couldn't be read: {why}. Check that the apps drive is connected, then try again.",
                why=without_stop(exc),
            )
        )
        return 2
    except (OSError, ValueError, KeyError, TypeError):
        output(
            "The saved logins couldn't be read. Check that the apps drive is connected and that the settings file "
            'is the one setup uses (add  --config /path/to/my-config.json), then try again.'
        )
        return 2
    if not logins:
        output('No app logins are saved yet. Setup makes them at its "App passwords" step:  sudo bash install.sh')
        return 1
    hints = show_hints(settings)
    if app is None:
        show_menu(logins, prompt, output, qr, hints)
        return 0
    key = app.strip().lower().replace('-', '_')
    if key not in logins:
        output(
            filled(
                'There is no saved login called "{app}". Saved logins: {saved}.',
                app=app,
                saved=listed([name for name in account_store.APPS if name in logins], 'plain'),
            )
        )
        return 2
    show_entry(key, logins[key], prompt, output, qr, hints)
    return 0


# What `signin` answers (the weekly update reads the exit code).
SIGNED_IN, REFUSED, NO_LOGIN, NOT_CHECKED, SERVER_ERROR = 0, 1, 3, 4, 5


def signin(settings, app, output=print):
    """`account-setup.py signin APP`: whether the app takes its saved login now. The weekly
    update asks before it installs a new version and again after: an update that breaks
    signing in is undone. Nothing is made or changed, and no password is printed. Exit
    code 0: signed in; 1: refused (the reason is printed); 3: no saved login to try;
    4: the app could not be checked now (it is not running, gave no answer in time,
    answered "not ready" while it restarts, or is busy), which says nothing about its login; 5: the
    app runs but answered the sign-in with its own server error (asked again, then taken
    as a broken update)."""
    if os.geteuid() != 0:
        output('Run it with sudo: only the administrator may use the saved logins')
        return NO_LOGIN
    try:
        config = json.loads(settings_path(settings).read_text())
        verify_storage(config, keys=('data_ssd',))
        if not account_store.enabled(config) or app not in account_store.APPS:
            return NO_LOGIN
        answer = account_setup.signs_in(config, app)
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if account_setup.server_error(exc):
            output(app + ': it is running, but answers the sign-in with a server error (HTTP 500)')
            return SERVER_ERROR
        if not account_setup.answered(exc):
            output(app + ': its login could not be checked now (' + (str(exc) or type(exc).__name__) + ')')
            return NOT_CHECKED
        output(app + ': the saved login was not accepted (' + (str(exc) or type(exc).__name__) + ')')
        return REFUSED
    if answer is None:
        output(
            app + ': no saved login could be tried (none is saved, or the app takes no password now: '
            'two-factor sign-in in Nextcloud, password sign-in switched off in Seerr, qBittorrent letting '
            'this server in without one)'
        )
        return NO_LOGIN
    output(app + ': signed in with its saved login')
    return SIGNED_IN


def deployed_apps(config):
    """The chosen apps that setup has put on this server (each has its Compose file)."""
    apps = []
    for app in account_store.selected(config, ('media', 'photos', 'nextcloud')):
        deployment = 'navidrome' if app == 'navidrome_listener' else app
        if safe_path(Path(config['data_mount']) / 'compose' / deployment / 'compose.yaml').is_file():
            apps.append(app)
    return apps


# What to do when --apply cannot read the saved logins (it stops before it changes anything).
LOGINS_HINT = (
    'They are left as they are. To put back the list from a backup:  sudo bash install.sh --recover , '
    'then "Restore something from a backup" and "The list of app passwords".'
)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=SHOW_HELP)
    parser.add_argument(
        'action',
        nargs='?',
        choices=('show', 'signin'),
        help='show: put one app\'s login on this screen (and as a QR code), one at a time; '
        'signin: check that an app takes its saved login (nothing is changed or shown)',
    )
    parser.add_argument('app', nargs='?', help='with show: the app, such as jellyfin (leave out for a list)')
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    parser.add_argument(
        '--apply',
        action='store_true',
        help='Set up or check the app accounts, asking as it goes (needs sudo and a terminal); without it '
        'nothing is changed',
    )
    args = parser.parse_args()
    if args.action == 'show':
        return show(args.config, args.app)
    if args.action == 'signin':
        if not args.app:
            parser.error('signin needs the app, such as jellyfin')
        return signin(args.config, args.app.strip().lower())
    if not args.apply:
        print('Read-only: use --apply interactively to choose and configure accounts. No secrets printed.')
        return 0
    if os.geteuid() != 0 or not sys.stdin.isatty():
        parser.error('Run with sudo in an interactive terminal')
    try:
        settings = settings_path(args.config)
    except RuntimeError as exc:
        # A settings file not named .json, say: said in one plain line.
        print(f'Nothing was set up: {exc}', file=sys.stderr)
        return 2
    config = json.loads(settings.read_text())
    config['accounts'] = {**config.get('accounts', {}), 'enabled': True}
    try:
        verify_storage(config)
    except RuntimeError as exc:
        # The drive check's own words say what is wrong and what to do.
        print(f'Nothing was set up: {exc}', file=sys.stderr)
        return 2
    apps = deployed_apps(config)
    if not apps:
        parser.error('No selected deployed app manifests found; run the installer first')
    try:
        before = account_store.get(config, 'qbittorrent')  # the first read of the saved logins
    except (RuntimeError, OSError) as exc:
        print(
            f'Nothing was set up: the saved app logins could not be read ({str(exc).rstrip(".")}). {LOGINS_HINT}',
            file=sys.stderr,
        )
        return 2
    account_store.collect(config, apps)  # asked without the lock the backups wait for
    failures = {}
    with lock(config):
        pending = account_setup.provision(config, apps, failures=failures)
    pending = finish_pending(SimpleNamespace(config=config, apply=True, log=print), pending, failures)
    passed_on = pass_on_qbittorrent(args.config, config, apps, before)
    # A login changed here is in the backups' list at once, not only after the next night. With
    # the drives file as setup and the Drives page left it: the settings file may be older.
    backup_secrets.seal_password_list(config, print, native_runtime.BACKUP_GUARD)
    for line in where_saved(config):
        print(line)
    return 1 if pending or not passed_on else 0


def pass_on_qbittorrent(settings, config, apps, before, run=subprocess.run):
    """A qBittorrent login changed here (c: enter the current login) is passed on to the
    download clients setup made in Sonarr, Radarr and Lidarr. They keep their own copy of
    it and would go on using the old one: downloads would stop without a word. True when
    nothing was left to do or it was passed on."""
    now = account_store.get(config, 'qbittorrent', verified=True)
    if (
        'qbittorrent' not in apps
        or not before
        or not now
        or (now['username'], now['password']) == (before['username'], before['password'])
    ):
        return True
    managers = [app for app in ('sonarr', 'radarr', 'lidarr') if app in media_services(config)]
    if not managers:
        return True
    print(
        filled(
            'qBittorrent: its login changed; passing it on to the download client in {apps}.',
            apps=listed(managers),
        )
    )
    script = Path(__file__).with_name('media-connect.py')
    # It writes to the apps and may restart qBittorrent: never in the middle of a backup,
    # an app update or a drive job, which hold this lock.
    with lock(config):
        passed = run(
            [sys.executable, str(script), '--config', str(settings), '--pass-on-login', '--apply'], check=False
        )
    if passed.returncode:
        print(
            'qBittorrent: the new login is not in every app yet (see above). Enter it in each app '
            '(Settings, Download Clients, Neko-qBittorrent), or run  sudo bash install.sh  again'
        )
        return False
    return True


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, ValueError, KeyboardInterrupt, EOFError):
        print('Account setup incomplete; saved choices preserved. No credentials printed.', file=sys.stderr)
        raise SystemExit(1) from None
