"""Shortcuts on the server's own desktop: the dashboard, the web browser, Steam and every
app NekoServer installed, on any supported Linux. They also appear in the app menu.

Nothing starts by itself when you log in. A shortcut NekoServer made earlier is brought
up to date; one you made or changed yourself is left alone.
"""

from translatable import filled, listed, technical
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import account_store
import browser_signin
from modules import tv
from modules.dashboard import LAUNCHER
from neko_common import (
    MANAGED_UNIT,
    APPS,
    MEDIA_APPS,
    SYSTEMD_UNITS,
    VERSION,
    atomic_json,
    atomic_write,
    dashboard_port,
    find_program,
    immich_wanted,
    media_services,
    navidrome_login,
    nextcloud_enabled,
    safe_path,
    check_units,
    write_units,
)

DEPENDENCIES = ['dashboard']
DESCRIPTION = 'Desktop shortcuts for the dashboard, the web browser, Steam and your apps'
MANAGED = 'X-NekoServer-Managed=true'
NO_DESKTOP = 'This server has no desktop, so there is no place for shortcuts. You open every app in a browser on your other devices.'
# Debian's own Firefox is called firefox-esr there.
BROWSERS = (
    'firefox',
    'firefox-esr',
    'chromium',
    'google-chrome-stable',
    'google-chrome',
    'brave',
    'microsoft-edge-stable',
)


def entry(name, exec_line, icon, comment=''):
    return (
        '[Desktop Entry]\nType=Application\nName='
        + name
        + '\n'
        + ('Comment=' + comment + '\n' if comment else '')
        + 'Exec='
        + exec_line
        + '\nIcon='
        + icon
        + '\nTerminal=false\n'
        + MANAGED
        + '\n'
    )


def installed_apps(config):
    """The apps set up on this server, in the dashboard's order."""
    data = Path(config['data_mount'])
    services = media_services(config)
    if not config.get('music', {}).get('create_desktop_shortcut', True):
        services = [s for s in services if s != 'navidrome']
    found = []
    for app in APPS:
        if app in MEDIA_APPS:
            present = app in services
        else:
            # Immich and Nextcloud have their own folder once set up, and keep it when
            # switched off: the app must be wanted too, by the rule its own step uses, so
            # a switched-off Nextcloud or Immich loses its shortcut.
            wanted = immich_wanted(config) if app == 'immich' else nextcloud_enabled(config)
            present = wanted and (data / 'compose' / app / 'compose.yaml').is_file()
        if present:
            found.append(app)
    return found


def shortcuts(config, which=find_program, launcher=LAUNCHER):
    """{file name: contents} of every shortcut this server should have. (`which` also
    looks in the games folders, where Debian and Ubuntu keep Steam.)"""
    files = {}
    port = dashboard_port(config)
    if port:
        files['nekoserver-dashboard.desktop'] = entry(
            'NekoServer Dashboard',
            str(launcher) if launcher.is_file() else f'xdg-open http://127.0.0.1:{port}/',
            'utilities-system-monitor',
            'Your home server: apps, backups, drives and hardware',
        )
    browser = next((which(b) for b in BROWSERS if which(b)), None)
    if browser:
        files['nekoserver-browser.desktop'] = entry('Web Browser', browser, 'web-browser', 'Browse the web')
    steam = which('steam')
    if steam:
        files['nekoserver-steam-desktop.desktop'] = entry('Steam', steam, 'steam', 'Your games')
    # The apps open in Firefox when it is here: it is the browser setup signs in to them
    # (browser_signin), which may not be the one this desktop opens links with.
    opener = next((which(b) for b in browser_signin.FIREFOXES if which(b)), None) or 'xdg-open'
    for app in installed_apps(config):
        name, purpose, app_port = APPS[app]
        files[f'nekoserver-{app}.desktop'] = entry(
            name, f'{opener} http://127.0.0.1:{app_port}/', 'applications-multimedia', purpose
        )
    return files


# What the browser sign-in found, per app: kept apart from the account step's "verified"
# (the login works) because a working login says nothing about this PC's browser.
SIGNIN_REPORT = 'reports/browser-signin.json'
# Firefox's settings folder can be used by one Firefox at a time, and during setup
# Firefox is open (the setup window is in it). What could not be done then is done by
# this job: a few minutes after the PC starts, and from then on, it watches for Firefox
# being closed (looking every two seconds; the person is asked on the desktop to close it
# for a minute), signs in, and takes itself away once every app is signed in.
SIGNIN = 'nekoserver-browser-signin'
SIGNIN_TIMER = SIGNIN + '.timer'
SIGNIN_SERVICE = SIGNIN + '.service'
# How often the job may start Firefox and still find an app not signed in (an app that
# is down, a login changed in the app) before it stops trying; setup's next run starts it again.
SIGNIN_TRIES = 12
LATER = (
    'NekoServer does it by itself once Firefox has been closed for a minute, or when this server next starts. A message on '
    'the desktop asks you to close Firefox and says when it is done. Until then, an app asks for its login once.'
)


def signin_units(data, release):
    """{name: text} of the job's service and timer."""
    return {
        SIGNIN_SERVICE: '[Unit]\nDescription=NekoServer signs this PC\'s browser in to the apps\n'
        f'RequiresMountsFor={data}\nAfter=docker.service\n'
        '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=15min\n'
        f'ExecStart=/usr/bin/python3 -Es {release}/browser_signin.py run --config {release}/config.json\n',
        SIGNIN_TIMER: '[Unit]\nDescription=NekoServer signs this PC\'s browser in to the apps\n'
        f'[Timer]\nOnBootSec=3min\nOnUnitInactiveSec=30s\nUnit={SIGNIN_SERVICE}\n'
        '[Install]\nWantedBy=timers.target\n',
    }


def finish_later(config, report, log, run=subprocess.run, own_job=False):
    """The job switched on while an app is still not signed in, and taken away once all
    are (or nothing is to sign in). Returns whether it is on."""
    units = [SYSTEMD_UNITS / name for name in (SIGNIN_TIMER, SIGNIN_SERVICE)]
    pending = bool(report) and 'not_signed_in' in report.get('apps', {}).values()
    if pending and report.get('tries', 0) >= SIGNIN_TRIES:
        log(
            'Browser sign-in: Firefox on this server is still not signed in to every app after several tries, so those apps '
            'ask for their login. Setup tries again the next time it runs. The report that says why, on the apps drive: '
            f'{SIGNIN_REPORT}'
        )
        pending = False
    if not pending:
        # Said first: taking the job away may end the program that says it (below).
        told_done(config, report)
        if own_job:
            # The job taking itself away (`own_job`) must not stop its own service: that
            # would end it on the spot, before its files are removed, so it would show as
            # "failed", its units would stay, and the person would never be told that
            # Firefox can be opened again. The timer goes, the files go, and the service
            # ends by itself as this program does.
            there = [path for path in units if own_unit_file(path)]
            if there:
                run(
                    ['systemctl', 'disable', '--now', SIGNIN_TIMER],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                for path in there:
                    path.unlink()
                run(['systemctl', 'daemon-reload'], check=False, capture_output=True, text=True, timeout=60)
            return False
        from modules._schedules import remove

        remove(units, run, lambda line: None)
        # Taken away while it was at work (setup ran meanwhile), the job ends "failed" in
        # systemd's list though nothing is wrong: forgotten there.
        run(['systemctl', 'reset-failed', SIGNIN_SERVICE], check=False, capture_output=True, text=True, timeout=60)
        return False
    data = safe_path(config['data_mount'])
    definitions = signin_units(data, data / 'installer' / 'releases' / ('v' + VERSION))
    check_units(definitions, 'browser sign-in')
    write_units(definitions)
    for command in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', SIGNIN_TIMER]):
        run(command, check=True, capture_output=True, text=True, timeout=60)
    # The job stopped while at work (its unit written again) is no failure to show.
    run(['systemctl', 'reset-failed', SIGNIN_SERVICE], check=False, capture_output=True, text=True, timeout=60)
    return True


def told_done(config, report, tell=None):
    """The person who was asked to close Firefox is told that it can be opened again, by
    whichever finished the sign-in: the job, or setup run meanwhile, so nobody waits with
    Firefox closed for nothing. Once."""
    stamp = safe_path(Path(config['data_mount']) / browser_signin.ASKED_STAMP)
    signed = bool(report) and bool(report.get('apps')) and 'not_signed_in' not in report['apps'].values()
    if not signed or not stamp.is_file():
        return False
    try:
        import pwd

        user = pwd.getpwnam(report.get('user', ''))
    except (KeyError, TypeError):
        return False
    (tell or browser_signin.tell)(user, *browser_signin.DONE_SAID)
    stamp.unlink(missing_ok=True)
    return True


def signed_in_before(config, user):
    """The apps the last report says this person's browser is signed in to."""
    try:
        earlier = json.loads(safe_path(Path(config['data_mount']) / SIGNIN_REPORT).read_text())
    except (OSError, ValueError):
        return set()
    if (
        not isinstance(earlier, dict)
        or earlier.get('user') != user.pw_name
        or not isinstance(earlier.get('apps'), dict)
    ):
        return set()
    return {app for app, state in earlier['apps'].items() if state == 'signed_in'}


def own_unit_file(path):
    """A unit file that is there and NekoServer's own (never one someone else wrote)."""
    try:
        return path.is_file() and path.read_text().startswith(MANAGED_UNIT)
    except OSError:
        return False


def tries_before(config):
    try:
        earlier = json.loads(safe_path(Path(config['data_mount']) / SIGNIN_REPORT).read_text())
    except (OSError, ValueError):
        return 0
    tries = earlier.get('tries') if isinstance(earlier, dict) else 0
    return tries if type(tries) is int and tries >= 0 else 0


def browser_logins(config):
    """[(app, its name, its port, username, password)] of every installed app whose saved
    login the account step has verified. Navidrome: the login that is the person's own."""
    logins = []
    for app in installed_apps(config):
        account = navidrome_login(config) if app == 'navidrome' else app
        saved = account_store.get(config, account, verified=True)
        if saved:
            logins.append((app, APPS[app][0], APPS[app][2], saved['username'], saved['password']))
    return logins


NOT_SIGNED_IN = (
    'Browser sign-in: Firefox on this server is not signed in to your apps, so each app asks for its login the first time '
    'you open it. {why}'
)


def sign_in_or_say_why(ctx, logins, user, home, sign_in_all):
    """({app: what signing in found}, {app: its code}): sign_in_all's answer, or for every
    app why nothing was tried (said in the log too), with the refusal's code
    (browser_signin.FIREFOX_OPEN) when it has one."""
    try:
        return sign_in_all(logins, user, home, output=ctx.log), {}
    except browser_signin.Refused as exc:
        apps = [app for app, *_ in logins]
        codes = dict.fromkeys(apps, exc.code) if exc.code else {}
        if exc.code == browser_signin.FIREFOX_OPEN:
            ctx.log(
                'Browser sign-in: Firefox is open on this server, perhaps for the setup window, so NekoServer could not sign '
                'it in to your apps yet. ' + LATER
            )
        else:
            ctx.log(filled(NOT_SIGNED_IN, why=str(exc)))
        return dict.fromkeys(apps, str(exc)), codes
    except (OSError, ValueError):
        ctx.log(filled(NOT_SIGNED_IN, why='Firefox could not be started.'))
        return dict.fromkeys((app for app, *_ in logins), 'the browser could not be started'), {}


def sign_browser_in(ctx, user, home, sign_in_all=None, from_setup=True):
    """Sign the desktop's own browser in to every app, so its shortcut opens the app
    signed in. Never fails setup: what could not be done is said, and tried again by the
    job (finish_later). `from_setup`: setup itself is asking (a new count of tries), not
    the job."""
    sign_in_all = sign_in_all or browser_signin.sign_in_all
    if not account_store.enabled(ctx.config):
        return None
    try:
        logins = browser_logins(ctx.config)
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        ctx.log(filled(NOT_SIGNED_IN, why=str(exc)))
        return None
    if not logins:
        ctx.log('Browser sign-in: waiting until setup has checked the saved login of an app.')
        return None
    results, codes = sign_in_or_say_why(ctx, logins, user, home, sign_in_all)
    # Firefox open for every app: nothing was tried, so it is not a try.
    waited = bool(results) and set(codes.values()) == {browser_signin.FIREFOX_OPEN} and set(codes) == set(results)
    # The apps the browser was seen signed in to now. One carried over from an earlier run
    # below is not among them: the finishing page says "signed in earlier, not checked now".
    checked = sorted(app for app, result in results.items() if result in ('signed_in', 'already'))
    if waited:
        # Nothing was looked at, so what an earlier run found still stands: a run with
        # Firefox open must not mark every app "not signed in" and ask the person to close
        # Firefox once more for nothing.
        earlier = signed_in_before(ctx.config, user)
        results = {app: ('already' if app in earlier else result) for app, result in results.items()}
    done = sorted(app for app, result in results.items() if result in ('signed_in', 'already'))
    report = {
        'user': user.pw_name,
        'browser': 'firefox',
        'apps': {app: ('signed_in' if app in done else 'not_signed_in') for app in results},
        'reasons': {app: result for app, result in results.items() if app not in done},
        'reason_codes': {app: code for app, code in codes.items() if app not in done},
        'tries': (0 if from_setup else tries_before(ctx.config)) + (0 if waited else 1),
        'checked': checked,
        'at': time.time(),
    }
    atomic_json(safe_path(Path(ctx.config['data_mount']) / SIGNIN_REPORT), report)
    if done and not waited:
        ctx.log(
            filled('Browser sign-in: signed in on this server to {apps}.', apps=listed([APPS[app][0] for app in done]))
        )
    return report


def ours(path):
    """A shortcut NekoServer wrote (and nobody changed into something else)."""
    try:
        return MANAGED in path.read_text(errors='replace')
    except OSError:
        return False


def retire(folder, files):
    """Take away NekoServer's own shortcut of an app that is no longer set up (switched
    off since): it would open a page that is not there. One of yours is never touched.
    Returns the apps whose shortcut was taken away."""
    taken = []
    for app in APPS:
        path = safe_path(folder / f'nekoserver-{app}.desktop')
        if path.name not in files and path.is_file() and ours(path):
            path.unlink()
            taken.append(app)
    return taken


def place(path, text, user, home, log):
    path = safe_path(path)
    if path.exists():
        if path.is_file() and path.read_text(errors='replace') == text:
            return
        # NekoServer's own shortcut still owned by root (a run cut off between writing it
        # and handing it over) is written again; one of yours is never touched.
        if not path.is_file() or not ours(path) or path.stat().st_uid not in (user.pw_uid, 0):
            log(f'Desktop: kept your own {path.name}')
            return
    tv.ensure_user_dir(path.parent, home, user)
    atomic_write(path, text, 0o755)
    os.chown(path, user.pw_uid, user.pw_gid, follow_symlinks=False)
    if shutil.which('gio'):
        # GNOME shows a desktop launcher only once it is marked as trusted.
        subprocess.run(
            tv.user_command(user, home, ['gio', 'set', str(path), 'metadata::trusted', 'true']),
            capture_output=True,
            timeout=30,
            check=False,
        )


NOT_FINISHED_LATER = (
    'Browser sign-in: setup could not switch on the task that signs Firefox in later, so your apps may ask for their login. '
    'Run setup again to try once more. The error: {why}'
)


def run(ctx):
    if not ctx.apply:
        ctx.log('This run only looked: no desktop shortcut was made or changed.')
        return
    if not tv.has_desktop():
        ctx.log(
            'Desktop shortcuts: none, because this server has no desktop. You open every app in a browser on your other '
            'devices.'
        )
        return {'status': 'unavailable', 'reason': NO_DESKTOP}
    try:
        user, home = tv.desktop_user(ctx.config)
    except (KeyError, RuntimeError) as exc:
        ctx.log(filled('Desktop shortcuts: none were made. Every app also opens in a browser. {why}', why=str(exc)))
        return {
            'status': 'unavailable',
            'reason': 'This server has no desktop account to make shortcuts for. Every app opens in a browser.',
        }
    # Steam starts in Big Picture at login only when the TV step was asked for it
    # (tv.big_picture); otherwise NekoServer's own autostart entry is taken away.
    autostart = safe_path(home / tv.AUTOSTART)
    if not tv.big_picture_on(ctx.config) and autostart.is_file() and ours(autostart):
        autostart.unlink()
        ctx.log('Desktop: Steam Big Picture no longer opens by itself when you sign in.')
    files = shortcuts(ctx.config)
    folders = [home / '.local/share/applications']
    if ctx.config.get('tv', {}).get('desktop_shortcuts', True):
        desktop = tv.desktop_folder(user, home)
        if desktop is None:
            ctx.log(
                'Desktop shortcuts: your apps are in the app menu only, because this desktop has no Desktop folder.'
            )
        else:
            folders.append(desktop)
    taken = []
    for folder in folders:
        taken += [app for app in retire(folder, files) if app not in taken]
        for name, text in files.items():
            place(folder / name, text, user, home, ctx.log)
    # Said once per app, though its shortcut is in the menu and on the Desktop.
    for app in taken:
        ctx.log(f'Desktop: the {APPS[app][0]} shortcut is gone, because the app is switched off.')
    report = sign_browser_in(ctx, user, home)
    try:
        finish_later(ctx.config, report, ctx.log)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        ctx.log(filled(NOT_FINISHED_LATER, why=technical(str(exc) or type(exc).__name__)))
    names = sorted(t.split('\nName=', 1)[1].split('\n', 1)[0] for t in files.values())
    ctx.log(filled('Desktop shortcuts: {names}', names=listed(names, 'plain')))
