"""One-time, interactive desktop handoffs. Never run a browser as root."""

import contextlib
import getpass
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

import host
import setup_progress
from neko_common import JOB_NAMES, VERSION, find_program, safe_path, without_stop
from neko_common import mounted_here
from translatable import filled, listed, technical


# The backups as a sentence names them: JOB_NAMES' names, in the letters a sentence writes.
THE_JOBS = {
    'music': 'the music backup',
    'database': 'the Immich database backup',
    'external': 'the weekly USB copy',
    'applications': 'the nightly app backup',
    'host': 'the server settings backup',
    'maintenance': 'the monthly check',
}
# The Immich database backup on the day of the weekly USB copy, which has a time of its own.
DATABASE_BEFORE_USB = 'the Immich database backup on the USB copy’s day'
# When a nightly job that a backup time moved runs first (the backups page's review).
NEXT_NIGHT = 'the next night'


# The words a person types in the terminal, by the answer each stands for: words, which may
# be reworded or translated. The window's own answers (setup_progress.ANSWERS) are tokens,
# taken as they are whatever these say.
TYPED = {
    'yes': setup_progress.ANSWER_YES,
    'y': setup_progress.ANSWER_YES,
    'no': setup_progress.ANSWER_NO,
    'n': setup_progress.ANSWER_NO,
    'open': setup_progress.ANSWER_OPEN,
    'check': setup_progress.ANSWER_CHECK,
}


def answer_of(typed):
    """The answer a typed or sent line stands for: the window's token as it is, a word a
    person typed as its answer, anything else as it is."""
    return typed if typed in setup_progress.ANSWERS else TYPED.get(typed, typed)


def yes_no(question, prompt=None, output=None, how=' [yes/no]: ', others=()):
    """Ask until the answer is yes or no. Returns True or False, or None when the person
    pressed Ctrl+D (leave it for now). Ctrl+C stops setup (KeyboardInterrupt goes on),
    as it does everywhere else. The one yes/no question used across NekoServer.
    `others`: more words the question takes ("open", at a step that opened a page),
    returned as they are."""
    prompt = prompt or input
    output = output or print
    while True:
        try:
            with setup_progress.asked_as('yesno', ' '.join(question.split())):
                answer = answer_of(prompt(question + how).strip().lower())
        except EOFError:
            output('')
            return None
        except KeyboardInterrupt:
            output('')
            raise
        if answer == setup_progress.ANSWER_YES:
            return True
        if answer == setup_progress.ANSWER_NO:
            return False
        if answer in others:
            return answer
        output(filled('Please type {answers}.', answers=listed(('yes', 'no', *others), 'or')))


def interactive(ctx):
    return bool(
        getattr(ctx, 'apply', False) and ctx.config.get('guided_setup', {}).get('enabled', True) and sys.stdin.isatty()
    )


def desktop_command(config, argv):
    """Use the invoking desktop user and a minimal environment, including its bus."""
    user = desktop_account(config)
    home = safe_path(user.pw_dir)
    if (
        user.pw_uid < 1000
        or user.pw_name == 'root'
        or user.pw_shell.endswith(('nologin', 'false'))
        or not home.is_dir()
        or home.stat().st_uid != user.pw_uid
    ):
        raise RuntimeError('An existing, logged-in non-root desktop user is required')
    runtime = safe_path(Path('/run/user') / str(user.pw_uid))
    if not runtime.is_dir() or runtime.stat().st_uid != user.pw_uid:
        raise RuntimeError('No active desktop runtime for the selected user')
    env = [
        'HOME=' + str(home),
        'USER=' + user.pw_name,
        'LOGNAME=' + user.pw_name,
        'PATH=/usr/local/bin:/usr/bin:/bin',
        'XDG_RUNTIME_DIR=' + str(runtime),
    ]
    bus = runtime / 'bus'
    if bus.exists():
        env.append('DBUS_SESSION_BUS_ADDRESS=unix:path=' + str(bus))
    env += display_environment(runtime)
    env += x_authority(user, home, runtime)
    return ['runuser', '-u', user.pw_name, '--', 'env', '-i', *env, *argv]


def desktop_account(config):
    """The desktop's account: the one that ran sudo (checked against its UID), else the
    TV's chosen user, else the media apps' account."""
    name = os.environ.get('SUDO_USER')
    if name and name != 'root':
        user = pwd.getpwnam(name)
        if os.environ.get('SUDO_UID') and str(user.pw_uid) != os.environ['SUDO_UID']:
            raise RuntimeError('Desktop identity does not match sudo user')
        return user
    selected = config.get('tv', {}).get('user', 'auto')
    return pwd.getpwnam(selected) if selected != 'auto' else pwd.getpwuid(config.get('media', {}).get('uid', 1000))


def display_environment(runtime):
    """DISPLAY and WAYLAND_DISPLAY as the desktop has them: ones that name a display, and
    a Wayland socket that is there in the user's runtime folder."""
    env = []
    display = os.environ.get('DISPLAY', '')
    wayland = os.environ.get('WAYLAND_DISPLAY', '')
    local = re.fullmatch(r':\d+(?:\.\d+)?', display)
    if local:
        env.append('DISPLAY=' + display)
    if re.fullmatch(r'wayland-\d+', wayland) and (runtime / wayland).exists():
        env.append('WAYLAND_DISPLAY=' + wayland)
    elif not wayland and local:
        # sudo may strip WAYLAND_DISPLAY; use an actual socket in this user's runtime. Only
        # from a terminal on the desktop itself: over SSH there is no local DISPLAY, and a
        # window opened on the PC's own screen would be one the person cannot see.
        sockets = sorted(p for p in runtime.glob('wayland-*') if re.fullmatch(r'wayland-\d+', p.name) and p.is_socket())
        if len(sockets) == 1:
            env.append('WAYLAND_DISPLAY=' + sockets[0].name)
    return env


def x_authority(user, home, runtime):
    """XAUTHORITY, when it names the user's own file in their home or runtime folder."""
    auth = os.environ.get('XAUTHORITY', '')
    if not auth:
        return []
    candidate = safe_path(auth)
    if (
        candidate.is_file()
        and candidate.stat().st_uid == user.pw_uid
        and (home in candidate.parents or runtime in candidate.parents)
    ):
        return ['XAUTHORITY=' + str(candidate)]
    return []


def valid_url(url):
    try:
        parsed = urlsplit(url)
        return (
            isinstance(url, str)
            and len(url) < 4096
            and not any(ord(ch) < 33 or ord(ch) == 127 for ch in url)
            and not parsed.username
            and not parsed.password
            and bool(parsed.hostname)
            and (
                parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost'))
            )
        )
    except (TypeError, ValueError):
        return False


PAGE_ROOT = Path('/usr/local/share/nekoserver-pages')


def valid_page(path, root=None):
    """A local page NekoServer wrote itself: a regular file directly inside PAGE_ROOT."""
    root = Path(root or PAGE_ROOT)
    try:
        path = Path(path)
        return (
            path.is_absolute()
            and path.parent == root
            and path.suffix == '.html'
            and not path.is_symlink()
            and not root.is_symlink()
            and path.is_file()
        )
    except (TypeError, ValueError, OSError):
        return False


# GNOME's settings window, which also has the Bluetooth page.
SETTINGS_APP = '/usr/bin/gnome-control-center'


def launch(ctx, target, kind='url'):
    """Targets are passed as argv, never as shell text. No GUI secrets in logs."""
    if not interactive(ctx):
        return False
    try:
        desktop_command(ctx.config, ['/usr/bin/true'])
    except (OSError, RuntimeError, KeyError, ValueError):
        return False
    if kind == 'page':
        if not valid_page(target):
            raise ValueError('Unsupported local page')
        target = Path(target).as_uri()
        kind = 'url'
    elif kind == 'url' and not valid_url(target):
        raise ValueError('Unsupported browser URL')
    argv = browser_argv(target) if kind == 'url' else app_argv(kind)
    if argv is None:
        return False
    return launch_quietly(ctx.config, argv)


def browser_argv(url):
    """The command that opens `url` in the browser you already use (xdg-open, installed
    when it is missing; else Firefox), or None when there is none. A browser is never
    installed here."""
    if not shutil.which('xdg-open') and os.geteuid() == 0 and host.supported():
        try:
            host.current().install(['xdg-utils'])
        except (OSError, subprocess.SubprocessError, RuntimeError):
            return None
    if shutil.which('xdg-open'):
        return ['/usr/bin/xdg-open', url]
    if shutil.which('firefox'):
        return ['/usr/bin/firefox', '--new-window', url]
    return None


def app_argv(kind):
    """The command of a desktop app setup opens ('steam', 'bluetooth', 'settings'), or
    None when it is not installed."""
    # Steam lives in /usr/games on Debian and Ubuntu, in /usr/bin elsewhere.
    commands = {
        'steam': [find_program('steam') or '/usr/bin/steam', '-gamepadui'],
        'bluetooth': ['/usr/bin/blueman-manager'],
        'settings': [SETTINGS_APP, 'display'],
    }
    if kind not in commands:
        raise ValueError('Unsupported desktop application')
    argv = commands[kind]
    if kind == 'bluetooth' and Path(SETTINGS_APP).is_file():
        argv = [SETTINGS_APP, 'bluetooth']
    return argv if Path(argv[0]).is_file() else None


def launch_quietly(config, argv):
    """Start a program on the desktop, detached and silent (argv, never shell text). True
    when it succeeds within two seconds or is still running then (a long-lived app was
    launched; any confirmation is still asked for); False when it failed or could not start."""
    try:
        command = desktop_command(config, argv)
        child = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd='/',
        )
        try:
            return child.wait(timeout=2) == 0
        except subprocess.TimeoutExpired:
            return True
    except (OSError, RuntimeError, KeyError, ValueError):
        return False


KEYS = 'Ctrl+D leaves it for later and setup goes on. Ctrl+C stops setup.'
BACKUPS_HEADING = '\n=== When should backups run? ==='
# The backup times page's skip button, which keeps every time and number as the page
# opened with them (any edit on the page is left out): the times setup suggests on a
# first run, the ones the server has on a later run. The window's note says which.
KEEP_SUGGESTED = 'Keep suggested times'
KEEP_CURRENT = 'Keep current times'


# How to see a step's instructions again: No in the terminal, and the window's own button for it.
STEP_AGAIN = 'Then come back to the terminal. To see the steps again and try once more, answer No.'
STEP_AGAIN_WINDOW = 'Then come back to the terminal. To see the steps again and try once more, answer No (in the setup window: {button}).'


def show_step(output, title, instructions, keys=KEYS, no='No'):
    """The step's instructions. `no`: the label of the setup window's button for no (the
    step's own question names it), said beside the terminal's No when it differs."""
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== ' + title + ' ===')
    with setup_progress.lines_as(setup_progress.SAID):
        for number, instruction in enumerate(instructions, 1):
            output(str(number) + '. ' + instruction)
    said = STEP_AGAIN if no == 'No' else filled(STEP_AGAIN_WINDOW, button=no)
    said += ' ' + keys
    setup_progress.say_as(setup_progress.TERMINAL, output, said)


def prepared_targets(targets, prepare, output):
    """The step's targets and what `prepare` adds to them (nothing when it fails, said)."""
    current = list(targets)
    if prepare:
        # Said first: what it prepares can take most of a minute (a sign-in link from
        # Tailscale), and a silent screen looks like setup has stopped.
        output('One moment: getting this step ready (this can take up to a minute)...')
        try:
            current.extend(prepare() or ())
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            output('Setup could not get this step ready. Follow the steps yourself, or answer no to try again.')
    return current


def open_targets(ctx, targets, output):
    """Launches each target; returns the ones that were launched."""
    launched = []
    for kind, target in targets:
        opened = launch(ctx, target, kind)
        if opened:
            launched.append((kind, target))
        if kind in ('url', 'page'):
            # Print only to the user's console, not the durable installer logger.
            output(
                filled(
                    'Opened: {address}' if opened else 'Open this address yourself: {address}',
                    address=technical(target),
                )
            )
        elif not opened:
            output(filled("Setup couldn't open {what}. Open it from your desktop menu.", what=target))
    return launched


# ----- what setup already launched, so a step does not launch it again
#
# Each page (or desktop app) is launched once per setup, and "Open again" launches it
# once more on request. Opening it again on every "Not yet", every "Retry this step" and
# every rerun would leave a new Tailscale sign-in tab each time, and the person would
# lose track of which one to use. The record says only that setup launched it; nobody
# knows whether its tab is still open.
#
# In memory it is kept by the full address. In the file (for a rerun) each one is kept
# as its site and a fingerprint of the full address, never the address itself: its
# path or query can carry a sign-in code (Tailscale's login.tailscale.com/a/<code>).
LAUNCHED_FILE = 'opened-pages.json'
LAUNCHED_FORMAT = 'neko-opened-pages-v1'
# A record older than this is from an earlier setup: that setup's page opens again.
ONE_SETUP = 12 * 3600
_launched = {}  # the full address (an app: its name) -> when setup launched it
# The answers a step that opened a page takes besides yes and no.
OPEN_AGAIN, CHECK_AGAIN = setup_progress.ANSWER_OPEN, setup_progress.ANSWER_CHECK


def seconds_now():
    import time  # here, not at the top: this file has a loop variable named time

    return time.time()


def target_key(kind, target):
    return target if kind in ('url', 'page') else kind


def fingerprint(key):
    import hashlib

    return hashlib.sha256(key.encode('utf-8')).hexdigest()


def site_of(key):
    """The site of an address (scheme, host and port, no path or query); an app's name as it is."""
    try:
        parts = urlsplit(key)
        if not parts.hostname:
            return key if '/' not in key else 'a page of this server'
        return f'{parts.scheme}://{parts.hostname}' + (f':{parts.port}' if parts.port else '')
    except ValueError:
        return 'an address'


def launched_file(config):
    """Where the record is kept between runs: beside setup's own state on the apps drive
    (installer.state_folders), or None while that drive or folder is not there (the
    record is then kept for this run alone)."""
    mount = config.get('data_mount') if isinstance(config, dict) else None
    if not isinstance(mount, str) or not mount or '\x00' in mount:
        return None
    real = os.path.realpath(mount)
    folder = Path(real) / 'installer' / 'state'
    if not mounted_here(real) or folder.is_symlink() or not folder.is_dir():
        return None
    return folder / LAUNCHED_FILE


def read_launched(path):
    """{fingerprint: {'site', 'fingerprint', 'at'}} from the file; empty when it is missing or unreadable."""
    import json

    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        rows = data.get('opened', []) if data.get('format') == LAUNCHED_FORMAT else []
        return {row['fingerprint']: row for row in rows if isinstance(row.get('at'), (int, float))}
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        return {}


def write_launched(path, rows, now):
    """The record written again with the rows of this setup; nothing when it cannot be."""
    from neko_common import atomic_json

    if path is None:
        return
    kept = [row for row in rows.values() if now - row['at'] < ONE_SETUP]
    try:
        atomic_json(path, {'format': LAUNCHED_FORMAT, 'opened': kept})
    except (OSError, RuntimeError, ValueError):
        pass  # not writable: the record of this run is in memory still


def launched_before(config, kind, target, now):
    """Whether setup launched this target earlier in this setup (this run, or a run the file recorded)."""
    key = target_key(kind, target)
    if now - _launched.get(key, -ONE_SETUP) < ONE_SETUP:
        return True
    row = read_launched(launched_file(config)).get(fingerprint(key))
    return bool(row) and now - row['at'] < ONE_SETUP


def note_launched(config, targets, now):
    """These targets were launched now: in memory and in the file."""
    if not targets:
        return
    path = launched_file(config)
    rows = read_launched(path)
    for kind, target in targets:
        key = target_key(kind, target)
        _launched[key] = now
        rows[fingerprint(key)] = {'site': site_of(key), 'fingerprint': fingerprint(key), 'at': now}
    write_launched(path, rows, now)


def forget_launched(config, targets):
    """A step that is done: its targets leave the record (a later step may open them)."""
    path = launched_file(config)
    rows = read_launched(path)
    for kind, target in targets:
        key = target_key(kind, target)
        _launched.pop(key, None)
        rows.pop(fingerprint(key), None)
    if path is not None and path.exists():
        write_launched(path, rows, seconds_now())


def open_once(ctx, targets, output):
    """Launches the targets setup has not launched yet in this setup. One it has is
    named, with how to launch it again, and is not launched."""
    now = seconds_now()
    fresh = []
    for kind, target in targets:
        if not launched_before(ctx.config, kind, target, now):
            fresh.append((kind, target))
        elif kind in ('url', 'page'):
            output(f'Setup opened this page earlier, so it does not open it again: {target}')
        else:
            output(f'Setup started {kind} earlier, so it does not start it again.')
    note_launched(ctx.config, open_targets(ctx, fresh, output) or (), now)


def open_again(ctx, targets, output):
    """ "Open again": each target launched once more, as asked."""
    note_launched(ctx.config, open_targets(ctx, targets, output) or (), seconds_now())


def check_passed(verify, output):
    """Whether the step's own check passes (no check: yes); a failure is said with its reason."""
    if not verify:
        return True
    why = ''
    try:
        passed = verify()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        passed, why = False, str(exc)
    if not passed:
        output(filled(NOT_DONE_WHY, why=without_stop(why)) if why else NOT_DONE)
    return passed


# Moves to the top, clears the screen and, in most terminals, the lines scrolled out of view too.
CLEAR_SCREEN = '\033[H\033[2J\033[3J'


def saved_logins(config, apps):
    """[{'id', 'title', 'username'}] for the accounts among `apps` (account_store's names)
    that have a saved login. Empty when the logins cannot be read (no SSD yet)."""
    import account_store

    found = []
    for app in apps:
        if app not in account_store.APPS:
            continue  # an app with no login of its own here (the dashboard, say)
        try:
            entry = account_store.get(config, app)
        except (OSError, RuntimeError, ValueError, KeyError):
            return []
        if entry:
            found.append({'id': app, 'title': account_store.APPS[app][0], 'username': entry['username']})
    return found


def qr_image(text):
    """`text` as a QR code the setup window can show (an SVG picture as a data: address),
    or '' without qrencode. The text goes in on qrencode's input, never on its command
    line, where other accounts on this PC could read it."""
    import base64

    if not shutil.which('qrencode'):
        return ''
    try:
        made = subprocess.run(
            ['qrencode', '-t', 'SVG', '-m', '2', '-o', '-'],
            input=text,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    if made.returncode or '<svg' not in made.stdout:
        return ''
    picture = made.stdout[made.stdout.index('<svg') :]
    return 'data:image/svg+xml;base64,' + base64.b64encode(picture.encode()).decode()


def terminal_qr(text):
    """`text` as a QR code drawn in the terminal, or '' without qrencode (its input, not
    its command line, as qr_image)."""
    if not shutil.which('qrencode'):
        return ''
    try:
        made = subprocess.run(
            ['qrencode', '-t', 'ANSIUTF8', '-m', '2'],
            input=text,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    return made.stdout if made.returncode == 0 else ''


# Between a username and its password on the screen: far enough apart for a phone's
# camera to copy one without the other.
APART = '\n' * 6


def show_one_login(login, entry, screen, wait, qr):
    """One saved login on the screen alone, until Enter; the screen is cleared after."""
    code = qr(entry['password'])
    scan = f'\n  Or scan this code with the phone camera: it shows the password as text.\n{code}' if code else ''
    screen(
        f"\n  {login['title']}\n  Username: {entry['username']}\n{APART}  Password: {entry['password']}\n"
        + scan
        + '  Capital letters matter: type it exactly as shown.\n'
    )
    try:
        wait('  Press Enter to hide it (the screen is cleared): ')
    finally:
        screen(CLEAR_SCREEN)


def show_logins(config, apps, prompt=None, output=None, screen=None, wait=None, qr=terminal_qr, paged=None):
    """At a step that asks the person to sign in to apps whose logins setup made or saved:
    says that they are saved, and offers to show one. In the terminal the username, the
    password and a QR code of it go to the screen alone (`screen`), until Enter, and
    the screen is cleared after; nothing of it reaches the log, a report or the window's
    events. In the setup window the same step is a page with a "Show login"
    button for each app, which fetches the login when pressed (setup_gui.Window.login).
    Does nothing when none of the apps has a saved login. `paged`: the field this
    question is on a page the caller has open (a part's), instead of a page of its own."""
    import account_store

    logins = saved_logins(config, apps)
    if not logins:
        return
    prompt, output = prompt or input, output or print
    screen, wait = screen or setup_progress.screen_only, wait or setup_progress.ask_terminal
    output('Your login for this step is saved on this server. Setup never writes it to a log.')
    for number, login in enumerate(logins, 1):
        output(f"  {number}) {login['title']}: {login['username']}")
    own_page = contextlib.nullcontext() if paged else setup_progress.page('logins', {'answer': ''}, apps=logins)
    with own_page:
        setup_progress.page_asks(paged or 'answer')
        while True:
            answer = prompt('Show a login now? Type its number (Enter alone: go on): ').strip()
            if not answer:
                return
            if not (answer.isdecimal() and 1 <= int(answer) <= len(logins)):
                output(f'Type a number from 1 to {len(logins)}, or press Enter alone to go on.')
                continue
            login = logins[int(answer) - 1]
            show_one_login(login, account_store.get(config, login['id']), screen, wait, qr)
            output('The login is hidden again.')


def checkpoint(
    ctx,
    title,
    instructions,
    targets=(),
    verify=None,
    prepare=None,
    prompt=None,
    output=None,
    logins=(),
    question=None,
    ask=None,
    values=None,
    window=None,
):
    """No repeats the instructions; yes must also pass any supplied verifier. `logins`:
    the saved logins (account_store's names) this step asks the person to sign in with,
    offered to be shown before the question (show_logins), and on the question's page in
    the setup window too. `question`: what yes means here, in the step's own words ("Does
    the Tailscale app on the phone show Connected?"); every step says its own, so no step
    ends in a question that could be any step's.

    Each target is launched once per setup (open_once): not again on No, on a failed
    check, on "Retry this step" or on a rerun. A new one (`prepare` gave another sign-in
    link) is. "open" (the window's "Open again") launches them once more, and "check"
    (its "Check again", with `verify`) runs the check alone. `window`: {'steps': [2-4
    short lines], 'why': one line} for a step whose window page says everything itself
    (the Tailscale sign-in and its secure addresses), with the link's QR code.

    EOF (Ctrl+D) leaves this step pending; Ctrl+C stops setup. Background/read-only runs never launch or
    prompt. Callers retain machine and witnessed evidence as separate concepts.
    """
    if not interactive(ctx):
        return False
    prompt = prompt or input
    output = output or print
    step = {'title': title, 'question': question, 'ask': ask, 'values': values or {}, 'window': window}
    try:
        while True:
            show_step(output, title, instructions, KEYS, no_label(ask))
            current = prepared_targets(targets, prepare, output)
            open_once(ctx, current, output)
            show_logins(ctx.config, logins, prompt, output)
            answer = step_answer(ctx, step, current, verify, logins, prompt, output)
            if answer is None:
                raise EOFError
            if answer is CHECKED or (answer and check_passed(verify, output)):
                forget_launched(ctx.config, current)
                return True
            if not answer:
                output("Here is what to do, once more.")
    except EOFError:
        output(
            '\nThis step is left for later. To finish it, run  sudo bash install.sh  again. Your answers stay saved.'
        )
        return False


# A step's own check did not pass (check_passed), with what it found when it says.
NOT_DONE = 'Setup checked this step, and it is not done yet. Look at the step again, then try once more.'
NOT_DONE_WHY = 'Setup checked this step, and it is not done yet: {why}. Look at the step again, then try once more.'
CHECKED = 'checked'  # step_answer: "Check again" ran the step's check, and it passed


def step_answer(ctx, step, targets, verify, logins, prompt, output):
    """The answer to a step's question: True, False, None (left for later), or CHECKED.
    "open" and "check" are answered here, and the question is asked again: neither
    repeats the instructions or runs the step's preparation again."""
    others = (OPEN_AGAIN, CHECK_AGAIN) if verify else (OPEN_AGAIN,)
    if not targets:
        others = (CHECK_AGAIN,) if verify else ()
    shown = handoff(ctx.config, targets, verify, logins, step['window'])
    while True:
        say_handoff(targets, others, output)
        answer = asked(step, shown, others, prompt, output)
        if answer == OPEN_AGAIN:
            open_again(ctx, targets, output)
        elif answer == CHECK_AGAIN:
            if check_passed(verify, output):
                return CHECKED
        else:
            return answer


def asked(step, shown, others, prompt, output):
    """The step's own question, asked once in the terminal and the window."""
    import questions

    extra = {'handoff': shown} if shown else {}
    if step['ask']:
        # The step's own question, in the words of questions.py: the window may
        # leave it for later ("Finish this step later", as Ctrl+D here).
        return questions.yes_no(step['ask'], prompt, output, leave=True, others=others, extra=extra, **step['values'])
    with setup_progress.page(CONFIRM_STEP, {'answer': ''}, skip_label=questions.FINISH_LATER, **extra):
        setup_progress.page_asks('answer')
        return yes_no(step['question'] or f"Is this done: {step['title']}?", prompt, output, others=others)


def handoff(config, targets, verify, logins, window):
    """What the step's page in the setup window shows besides its question: the
    addresses as links ("Open again" launches them once more), "Check again" when the
    step has a check of its own, its saved logins ("Show login"), and for a step that
    says everything itself, its short steps, why, and each link's QR code. None for a
    step with none of these."""
    links = [{'url': target} for kind, target in targets if kind == 'url' and valid_url(target)]
    rows = saved_logins(config, logins) if logins else []
    if not (targets or rows or window):
        return None
    shown = {'links': links, 'open': bool(targets), 'check': bool(verify), 'logins': rows}
    if window:
        shown.update(steps=list(window.get('steps', ())), why=window.get('why', ''), missing=window.get('missing', ''))
        for link in links:
            link['qr'] = qr_image(link['url'])
    return shown


def say_handoff(targets, others, output):
    """In the terminal, under the step: its addresses, and the words it takes besides yes and no."""
    for kind, target in targets:
        if kind == 'url':
            output(filled('The page for this step: {url}', url=technical(target)))
    said = HANDOFF_WORDS.get((OPEN_AGAIN in others, CHECK_AGAIN in others))
    if said:
        output(said)


# What a step's question takes besides yes and no, by (it opens a page, it has a check).
HANDOFF_WORDS = {
    (
        True,
        True,
    ): 'Besides yes and no: type open to open the page again, or check to check again without opening anything.',
    (True, False): 'Besides yes and no: type open to open the page again.',
    (False, True): 'Besides yes and no: type check to check again without opening anything.',
}


# The page a step's own yes/no is asked on (the window: a question that can be left).
CONFIRM_STEP = 'confirm_step'


def no_label(ask):
    """The label of the window's no button for a step's question: its own (questions.py),
    or the plain No of a question without one."""
    if not ask:
        return 'No'
    import questions

    return questions.words(ask)['no'] or 'No'


def part(ctx, title, steps, question, done=(), intro=(), targets=(), prompt=None, output=None, status=()):
    """Several steps about one thing (setting up the phone, the TV), shown as one part
    with ONE question at the end, instead of a yes/no after every step.
    `steps`: [{'id', 'title', 'lines', 'logins'}]; `done`: the ids confirmed in an
    earlier run, which are listed as done and not asked for again.
    The terminal lists every step in order and asks `question` once: yes confirms all of
    them. The setup window gives each step a sliding "yes" of its own and one Continue:
    with every one on yes the part is confirmed; with some still off, those stay for the
    next run and the ones marked are remembered. No (or Ctrl+D) keeps the part for the
    next run. Returns the ids confirmed, `done` among them. `status`: rows setup
    checked itself ([{'status', 'title', 'reason', 'next', 'shows'}]), shown above the
    steps in the window (the terminal lists them in `intro`)."""

    confirmed = {step['id'] for step in steps if step['id'] in done}
    todo = [step for step in steps if step['id'] not in confirmed]
    if not todo or not interactive(ctx):
        return confirmed
    prompt = prompt or input
    output = output or print
    part_said(title, intro, steps, confirmed, output)
    if not setup_progress.has_window():
        # With the setup window open, its one page has every code and login of the part:
        # no other page is opened beside it. The phone is not this PC, so a browser page of
        # QR codes or Tailscale's download page here would only be in the way.
        open_targets(ctx, list(targets), output)
    shown = [window_step(step, step['id'] in confirmed) for step in steps]
    import questions

    asked = questions.words(question)  # the part's one question, by its key in questions.py
    # One page in the window from the first question of the part to its last: the
    # terminal's "Show a login now?" and the steps' own Show login buttons are on the same
    # page. The window's Continue answers both at once ('show' with nothing, as Enter
    # alone does in the terminal).
    with setup_progress.page(
        'part',
        {'show': '', 'answer': '', 'done': ''},
        id=question,  # what the window keeps its switches by over a reload (never the words)
        title=title,
        question=asked['title'],
        hint=asked['hint'],
        steps=shown,
        status=list(status),
    ):
        try:
            show_logins(
                ctx.config, [login for step in todo for login in step.get('logins', ())], prompt, output, paged='show'
            )
            sent = setup_progress.page_answer('answer')  # the window's Continue, sent with 'show'
            if sent is not None and sent[0] == 'skip':
                raise EOFError
        except EOFError:
            # Ctrl+D at "Show a login now?" leaves the part
            # for the next run, as at its own question. It must not escape: the step would
            # fail ("Stopped at a question") and hold up every step after it.
            output('')
            left_for_later(steps, confirmed, output)
            return confirmed
        if sent is not None:
            answer = answer_of(sent[1].strip().lower()) == setup_progress.ANSWER_YES
        else:
            setup_progress.page_asks('answer')
            answer = yes_no('\n' + asked['title'], prompt, output, how='\n' + asked['how'] + ' ')
        marked = setup_progress.page_answer('done')  # the window's switches, when it answered
    confirmed |= part_confirmed(todo, answer, marked)
    left_for_later(steps, confirmed, output)
    return confirmed


def left_for_later(steps, confirmed, output):
    """Says which steps of a part are kept for the next run of setup (none: nothing said)."""
    left = [step['title'] for step in steps if step['id'] not in confirmed]
    if left:
        output(filled('Left for the next run of setup: {steps}.', steps=listed(left)))


def window_step(step, done):
    """A step of a part as the setup window shows it. `step['window']` (optional): its
    own short lines there, an address shown with its QR code, and the saved login a
    "Show login" button fetches; without it the window lists the terminal's lines."""
    own = step.get('window') or {}
    shown = {'id': step['id'], 'title': step['title'], 'lines': list(own.get('lines', step['lines'])), 'done': done}
    if own.get('address'):
        shown['address'] = own['address']
        shown['qr'] = qr_image(own['address'])
    if own.get('login'):
        shown['login'] = own['login']
    # The phone's app in its store, with a QR code for each kind of phone.
    stores = [{**store, 'qr': qr_image(store['url'])} for store in own.get('stores', ())]
    if stores:
        shown['stores'] = stores
    return shown


def part_said(title, intro, steps, confirmed, output):
    """A part as the terminal lists it: its title, what setup found, then every step in
    order with its lines; one confirmed in an earlier run is only named."""
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== ' + title + ' ===')
    for line in intro:
        output(line)
    for number, step in enumerate(steps, 1):
        mark = '  (done last time)' if step['id'] in confirmed else ''
        output(f"\nStep {number} of {len(steps)}: {step['title']}{mark}")
        for line in () if mark else step['lines']:
            output('  - ' + line)
    output('\nDo the steps in order, then come back here. ' + KEYS)


def part_confirmed(todo, answer, marked):
    """The steps of a part confirmed by its one answer: all of them with yes; with
    anything else, the ones the setup window's switches marked (when it answered)."""
    if answer:
        return {step['id'] for step in todo}
    if marked and marked[0] == 'answer':
        return {step['id'] for step in todo if step['id'] in str(marked[1]).split()}
    return set()


def typed_or_left(ask, question):
    """An answer as typed, in small letters; None when the question was left (Ctrl+D)."""
    try:
        return ask(question).strip().lower()
    except EOFError:
        return None


def retry_answer(answer, one, answers, leave):
    """What a typed answer chooses on the retry page: "yes" for the one step, the number
    of a step in the list, `leave`; None for an answer that is none of these."""
    if one and answer_of(answer) == setup_progress.ANSWER_YES:
        return setup_progress.ANSWER_YES
    if answer in answers and not one:
        return answer
    if answer in ('', leave) or answer_of(answer) == setup_progress.ANSWER_NO:
        return leave
    return None


def retry_question(rows, leave='', ask=None, output=None):
    """Steps that did not finish, each with its reason, the fix setup knows for it
    (known_fixes.py) and a way to try it again. `rows`: [{'answer', 'title', 'reason',
    'fix'}], where 'answer' is what choosing that step returns: "yes" for the one step
    that just failed, its number in the list at the end of a run. Returns the answer
    chosen, or `leave` ("no", or '' for Enter alone) when none is; Ctrl+D leaves too.
    In the setup window this is one page: each step with a "Retry this step" button."""

    ask, output = ask or input, output or print
    one = len(rows) == 1 and rows[0]['answer'] == setup_progress.ANSWER_YES
    say_unfinished(rows, one, output)
    with setup_progress.page('retry', {'answer': ''}, steps=rows, leave=leave):
        setup_progress.page_asks('answer')
        return retry_chosen(rows, one, leave, ask, output)


def say_unfinished(rows, one, output):
    """Each step that did not finish, with its reason and the fix setup knows for it."""
    import failure_card
    import known_fixes

    for row in rows:
        number = '' if one else f"  {row['answer']}) "
        if row.get('card'):
            # What failed, what still works, what to do and whether a retry is safe, each on
            # a line; the whole reason and the log file under them.
            for line in failure_card.lines(row['card'], first=number or None):
                output(line)
            continue
        output(number + filled("Couldn't finish {step}: {reason}", step=row['title'], reason=row['reason']))
        for line in known_fixes.lines(row['fix']) if row.get('fix') else ():
            output(line)


def retry_chosen(rows, one, leave, ask, output):
    """The answer to retry_question, asked up to three times; `leave` when none is given."""
    question = (
        'Retry this step now? [yes/no]: ' if one else 'Retry one now? Type its number (Enter alone: finish setup): '
    )
    answers = {row['answer'] for row in rows}
    for _ in range(3):
        answer = typed_or_left(ask, question)
        if answer is None:
            return leave
        chosen = retry_answer(answer, one, answers, leave)
        if chosen is not None:
            return chosen
        output('Type yes or no.' if one else 'Type one of the numbers above, or press Enter alone to finish setup.')
    return leave


def new_password(what, ask=None, output=print, tries=3):
    """A password chosen now and typed twice, hidden. In the setup window the two are one
    page (two hidden fields that must match before they are sent); in the terminal they
    are asked one after the other. Returns it; None when the two differed (or were
    empty) `tries` times, or the question was left (Ctrl+D, the window's Skip for now).
    It is never written anywhere: the caller hands it on."""

    ask = ask or getpass.getpass
    with setup_progress.password_page(what):
        for attempt in range(tries):
            try:
                first = setup_progress.page_field('password', ask, f'{what}: ')
                again = setup_progress.page_field('again', ask, 'Confirm password: ')
            except EOFError:
                return None
            if first and first == again:
                return first
            if attempt < tries - 1:
                output("The passwords didn't match, or were empty. Try again.")
    return None


def private_entry(question, valid, hint, ask=None, output=print, attempts=3, exact=False):
    """A private value typed without showing it (a URL or token). A typo is explained and
    asked again, up to `attempts` times; blank, or still not valid, returns '' (the step
    waits for you instead of failing). A trailing "/" from copying is dropped, and spaces
    around it, unless `exact`: a passphrase is used as typed (one ending in a space or "/"
    could never open the Recovery Kit it was saved with)."""
    ask = ask or getpass.getpass
    for _ in range(attempts):
        try:
            typed = ask(question)
            value = typed if exact else typed.strip().rstrip('/')
        except EOFError:
            return ''
        if not value or valid(value):
            return value
        output(hint)
    return ''


def save_settings(ctx):
    if hasattr(ctx, 'persist_config'):
        ctx.persist_config()


def login_command(config, app='<app>'):
    """The command that shows an app's login with a QR code (account-setup.py show), from
    the copy of this release kept on the SSD: it stays when this folder is updated or
    removed."""
    data = str(config.get('data_mount') or '/srv/nekoserver').rstrip('/')
    return f'sudo python3 {data}/installer/releases/v{VERSION}/account-setup.py show {app}'


def wanted(ctx, section, question, explain=(), prompt=None, output=None):
    """Ask once whether an optional extra is wanted and save the answer.

    Returns True/False, or None when nobody is there to ask. The answer is saved as
    "wanted" under `section` in the settings file; edit it there to change your mind.
    """
    options = ctx.config.setdefault(section, {})
    if isinstance(options.get('wanted'), bool):
        return options['wanted']
    if not interactive(ctx):
        return None
    prompt = prompt or input
    output = output or print
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== Optional: ' + question + ' ===')
    for line in explain:
        output(line)
    answer = yes_no(question, prompt, output)
    if answer is None:
        return None
    options['wanted'] = answer
    save_settings(ctx)
    if not options['wanted']:
        output(
            filled(
                'Skipped. To set it up later, change "wanted" to true under "{section}" in my-config.json and run  '
                'sudo bash install.sh  again.',
                section=technical(section),
            )
        )
    return options['wanted']


# "Change any of these answers?" as answered on the pages before the approval
# ({'again': True | False}; modules/storage.others_ahead), for the steps after it.
OPTIONAL_AGAIN = {}


def optional_kept(ctx, asked, prompt=None, output=None):
    """Setup run again: shows the last answer to every optional question (the backup
    times, the download sources, the indexers, the playback test) and asks once in the
    run whether to ask them again. Returns the questions in `asked` not to ask: none
    when no answer was kept yet (the first run, or an older release) or on yes; the
    ones with a kept answer on no (Ctrl+D counts as no). A question with no kept answer
    is asked either way. The decision is kept on `ctx` for the later steps of the run."""
    from neko_common import OPTIONAL_QUESTIONS, optional_answers

    kept = optional_answers(ctx.config['data_mount'])
    shown = [question for question in asked if question in kept]
    if not shown:
        return []
    # Asked once in the run: the pages before the approval and the steps after it have
    # contexts of their own, so the answer is kept here too, or it would be asked twice.
    again = getattr(ctx, 'ask_optional_again', OPTIONAL_AGAIN.get('again'))
    if again is None:
        prompt = prompt or input
        output = output or print
        output('')
        output('Last time, the optional questions were answered this way:')
        for question in OPTIONAL_QUESTIONS:
            if question in kept:
                output(f'  {OPTIONAL_QUESTIONS[question]}: {answer_shown(ctx, question, kept[question])}')
        import questions

        again = bool(questions.yes_no('ask_again', prompt, output))
        output('')
        ctx.log('Optional questions: ' + ('asked again' if again else 'kept as answered last time'))
        ctx.ask_optional_again = again
    return [] if again else shown


# The media apps, asked group by group: what each adds, in plain words. The sizes are
# measured on a fresh install with all three (TESTING.md).
MEDIA_QUESTION = 'Which media apps to install?'
MEDIA_EXPLAINED = (
    'The media apps come in groups, and you can leave out any of them. Answer yes or no for each one.',
    'All three together take about 6 GB on the apps drive (downloaded once) and about 2 GB of memory when idle.',
    'Nextcloud, the dashboard, the backups, Tailscale, the shared folders, the alerts and the AI assistant',
    'are set up either way. Answering no later never deletes anything. The apps of that group stop,',
    'their settings, data and media stay saved, and yes brings them back.',
)
GROUP_EXPLAINED = {
    'photos': ('', 'Photos: Immich, your own photo backup and gallery, with its archive and its weekly USB copy.'),
    'movies': (
        '',
        'Films and shows: Jellyfin to watch them, Seerr to ask for new ones, and Sonarr, Radarr and Prowlarr',
        'with qBittorrent, which find and download them. Bazarr finds their subtitles. Video plays on the',
        'graphics chip.',
    ),
    'music': (
        '',
        'Music: Navidrome, your music player, with the music backup, and Lidarr with Prowlarr and qBittorrent,',
        'which find and download music.',
    ),
}


def settle_no_with_apps(ctx):
    """The answer no (from the first page, a question or the settings file) on a server
    that already has media apps: said once, here, with what happens to them. The apps
    whose group is now off are stopped by the media steps (media.left_out, the photo
    steps' switch_off); their settings, your photos, music and films and every backup
    stay where they are, and yes brings them back. Returns the apps found."""
    from neko_common import APPS, app_wanted, media_apps_installed

    # The apps this server has whose group is now off (an app of two groups as soon as
    # one of them is).
    installed = [app for app in media_apps_installed(ctx.config) if not app_wanted(ctx.config, app)]
    if not installed:
        return []
    ctx.log(
        filled(
            'Media apps: you switched off a group this server already has ({apps}). They are stopped in '
            'this run; their settings, your photos, music and films and every backup stay where they are. '
            'Nothing is deleted, and answering yes at a later run brings them back.',
            apps=listed([APPS[app][0] for app in installed]),
        )
    )
    return installed


def choose_media_apps(ctx, prompt=None, output=None):
    """The media question asked (asked_media_apps), then what no means on a server that
    already has the apps (settle_no_with_apps)."""
    asked_media_apps(ctx, prompt, output)
    settle_no_with_apps(ctx)


def asked_media_apps(ctx, prompt=None, output=None):
    """Ask which media groups to install (Photos, Movies and shows, Music: a yes or no
    each) and save the answers under "media_apps". Setup's first page
    (wizard.wait_to_start, the setup window) saves every one of them, so this asks only
    when setup runs without that page (installer.py itself), at the drives step, before
    the drives are chosen. A group left alone (Ctrl+D, or nobody at the terminal) is on
    and not saved, so it is asked again next time."""
    from neko_common import GROUP_NAMES, MEDIA_GROUPS, media_group_chosen

    options = checked_media_options(ctx.config)
    if not interactive(ctx):
        return
    # A group chosen already (on setup's first page, or by hand in the settings) is not
    # asked: only setup run without that page (installer.py itself) gets here with one
    # open. Finding and downloading comes with its group; its switch is on the first page.
    to_ask = [group for group in MEDIA_GROUPS if not media_group_chosen(ctx.config, group)]
    if not to_ask:
        return
    prompt = prompt or input
    output = output or print
    setup_progress.say_as(setup_progress.HEADING, output, '\n=== Optional: ' + MEDIA_QUESTION + ' ===')
    for line in MEDIA_EXPLAINED:
        output(line)
    names = GROUP_NAMES
    answered = groups_answered(to_ask, prompt, output)
    if not answered:
        return
    options.update(answered)
    if all(isinstance(options.get(group), bool) for group in MEDIA_GROUPS):
        options.pop('wanted', None)  # every group has its own answer: the one yes/no decides nothing more
    save_settings(ctx)
    said = [filled(GROUP_ON if on else GROUP_LEFT_OUT, group=names[group]) for group, on in answered.items()]
    ctx.log(filled('Media apps: {groups}', groups=listed(said, 'plain')))


# Each media group's answer in the log (asked_media_apps).
GROUP_ON = '{group}: yes'
GROUP_LEFT_OUT = '{group}: no, left out'


def checked_media_options(config):
    """The "media_apps" section of the settings (made when it is not there), as far as a
    settings file can be trusted: an object whose answers are true or false."""
    from neko_common import FINDING, MEDIA_GROUPS, MEDIA_SECTION

    options = config.setdefault(MEDIA_SECTION, {})
    if not isinstance(options, dict):
        raise RuntimeError('"media_apps" in my-config.json must be an object, such as {"photos": true}')
    for key in ('wanted', *MEDIA_GROUPS, *FINDING.values()):
        if key in options and type(options[key]) is not bool:
            raise RuntimeError(f'"{key}" under "media_apps" must be true or false')
    return options


def groups_answered(to_ask, prompt, output):
    """{group: yes or no} for the groups asked about now; one left alone (Ctrl+D) is not
    among them: it is set up, and asked about again next time."""
    import questions
    from neko_common import GROUP_NAMES

    answered = {}
    for group in to_ask:
        about = ' '.join(line for line in GROUP_EXPLAINED[group] if line)
        answer = questions.yes_no('install_group', prompt, output, group=GROUP_NAMES[group], about=about)
        if answer is None:
            output('Left for now. Setup installs it (as with yes) and asks again next time.')
            continue
        answered[group] = answer
    return answered


def remember_media_apps(ctx):
    """The media answer kept with the other optional answers, once the SSD that keeps
    them is mounted (never before: a file written there first would sit on the system
    disk under the SSD's folder)."""
    from neko_common import MEDIA_GROUPS, MEDIA_SECTION, media_group, media_group_chosen, remember_answer

    if any(media_group_chosen(ctx.config, group) for group in MEDIA_GROUPS):
        on = [group for group in MEDIA_GROUPS if media_group(ctx.config, group)]
        remember_answer(ctx.config['data_mount'], MEDIA_SECTION, ', '.join(on) if on else 'none')


def answer_shown(ctx, question, kept):
    """A kept answer as the rerun lists it: the backup times as the settings hold them now
    (the file may have been made again since, with other times), any other as given."""
    from neko_common import BACKUP_TIMES, backup_times_said

    return backup_times_said(ctx.config) if question == BACKUP_TIMES else kept


def ask_choice(question, default, valid, hint, prompt=input, output=print, attempts=3):
    """One short answer typed at `question` (which says the default): Enter, or Ctrl+D,
    keeps `default`; an answer `valid` refuses is explained with `hint` and asked again,
    up to `attempts` times, after which the default stands and the output says so."""
    for _ in range(attempts):
        try:
            answer = prompt(question).strip()
        except EOFError:
            output('')
            return default
        if not answer:
            return default
        if valid(answer):
            return answer
        output(hint)
    output(f'Setup keeps {default}.')
    return default


def ask_on_page(key, question, default, valid, hint, prompt=input, output=print, normalise=None):
    """ask_choice for one field of a page the setup window shows whole (setup_progress.page):
    when the window already sent this field, that answer is used (checked like a typed
    one) and the terminal is not asked; the window's "Skip for now" keeps the default.
    `normalise` puts an accepted answer in the form the page knows ("sat" as "Sat") before
    it is recorded for the page and returned."""

    normalise = normalise or (lambda answer: answer)
    given = setup_progress.page_answer(key)
    if given is not None:
        kind, value = given
        if kind == 'skip':
            return default
        value = value.strip()
        if not value:
            return default  # left empty in the window: what Enter alone is in the terminal
        if valid(value):
            setup_progress.say_as(setup_progress.ECHO, output, f'{question}{value}  (from the setup window)')
            value = normalise(value)
            setup_progress.page_set(key, value)
            return value
        output(hint)
    setup_progress.page_asks(key)
    answer = normalise(ask_choice(question, default, valid, hint, prompt, output))
    setup_progress.page_set(key, answer)
    return answer


def revisits_every_job(ctx):
    """True when this run writes every scheduled job's timer again: a full setup run, or
    one whose plan has every timer-writing step installed so far (ctx.previous: each step
    as the last run left it). A run of one step (install.sh --module host_backup,
    --profile, --retry-failed) reaches the drives step too, since nearly every step needs
    it, but would rewrite only its own timer at new times and leave the rest at the old."""
    plan, previous = getattr(ctx, 'plan', None), getattr(ctx, 'previous', None)
    if not isinstance(plan, (list, tuple)) or not isinstance(previous, dict):
        return True
    from modules.storage import JOB_STEPS

    installed = {step for step in JOB_STEPS if previous.get(step, {}).get('status') == 'success'}
    return installed <= set(plan)


def choose_backup_times(ctx, prompt=None, output=None):
    """Ask when the backups run (the daily jobs, the weekly USB copy, the monthly check)
    and save the answers as "backup_times" in the settings file; every timer is written
    from them (neko_common.job_times). Enter keeps the time shown: the server's current
    times, so an older server keeps its schedule (its settings untouched when every
    answer is Enter and its other jobs had times of their own). Asked once; a run after
    that shows the answer and asks again only on request (optional_kept). Setup without
    a person at the terminal (an upgrade), or a run that would not write every timer
    again (revisits_every_job), changes nothing. The setup window shows the
    three as one page (setup_progress.page) and may answer them together."""
    from neko_common import BACKUP_TIMES, WEEKDAYS, backup_times, backup_times_said, job_times, optional_answers

    if not interactive(ctx):
        return
    prompt = prompt or input
    output = output or print
    if not revisits_every_job(ctx):
        said = backup_times_said(ctx.config)
        output(f'Only a full setup run (sudo bash install.sh) changes the backup times. This run keeps {said}.')
        ctx.log('Backup times kept, not a full run: ' + said)
        return
    remembered = optional_answers(ctx.config['data_mount']).get(BACKUP_TIMES)
    if remembered is not None and remembered != backup_times_said(ctx.config):
        # The settings file was made again since (from the template, say): the times in
        # it are the ones the timers would get, so they are asked, not offered to keep.
        output(
            f'The backup times in the settings ({backup_times_said(ctx.config)}) are not the ones you chose last '
            f'time ({remembered}), so setup asks for them again.'
        )
    elif remembered is not None and BACKUP_TIMES in optional_kept(ctx, [BACKUP_TIMES], prompt, output):
        ctx.log('Backup times kept: ' + backup_times_said(ctx.config))
        return
    now = job_times(ctx.config)
    night_end = ctx.config.get('maintenance', {}).get('night_end_hour', 6)
    own = {'daily': now['app'], 'weekly_day': now['usb_day'], 'weekly': now['usb'], 'monthly': now['monthly']}
    counts = backup_counts(ctx.config)
    shown = {**own, 'monthly': monthly_offered(now['monthly'], night_end)}
    shown.update({KEEP_FIELD + field['group']: count_offered(field) for field in counts})
    kept = 'suggested' if remembered is None and own == suggested_times() else 'current'
    keep = KEEP_SUGGESTED if kept == 'suggested' else KEEP_CURRENT
    page = setup_progress.page(
        BACKUP_TIMES,
        shown,
        weekdays=list(WEEKDAYS),
        night_end=night_end,
        counts=[{**field, 'said': count_said(field)} for field in counts],
        table=backup_rows(ctx.config),
        daily_said=daily_said(ctx.config),
        weekly_copy=weekly_copy(ctx.config),
        weekly_name=JOB_NAMES['external'],
        weekly_said=weekly_said(ctx.config),
        monthly_said=filled(MONTHLY_SAID, end=f'{night_end:02d}:00'),
        skip_label=keep,
        kept=kept,
    )
    with page:
        # The questions only: what is said once they are answered (the counts kept, the
        # times settled and how to change them later) is said with the real output.
        asking, saying = one_backup_question(ctx, shown, counts, prompt, output, keep)
        chosen = ask_backup_times(ctx, now, night_end, asking, saying)
        kept = ask_backup_counts(counts, asking, saying)
    keep_counts(ctx, kept, output)
    # Older settings (no "backup_times" yet) gave each job a time of its own.
    moved = jobs_moved(ctx.config, now, chosen) if backup_times(ctx.config) is None else []
    if moved and chosen == own:
        # Every answer kept the time shown, yet saved as "backup_times" they would move
        # the music, settings or database copy to its fixed distance from the daily and
        # weekly times (job_times): the server keeps the times it has.
        times_settled(ctx, output, 'kept as they were')
        return
    if moved:
        output(filled('With these times, {moved}.', moved=listed(moved)))
    ctx.config[BACKUP_TIMES] = chosen
    save_settings(ctx)
    times_settled(ctx, output, 'chosen')


# How many nightly backups are kept: a number from 1 to 7 for the app backups and one for
# the settings backups, on the same page as the times. The numbers, their limits and what
# a change does are backup_plan's; an older count that setup no longer offers stays as it
# is, and nothing is removed, until a number is chosen here.
KEEP_FIELD = 'keep_'


def backup_counts(config):
    """The "keep the latest [N]" fields this server has (backup_plan.count_field): the
    app backups only with media apps, the settings backups always."""
    import backup_plan

    groups = [row['group'] for row in backup_plan.table(config) if row.get('group')]
    return [backup_plan.count_field(config, group) for group in dict.fromkeys(groups)]


def backup_rows(config):
    """What is backed up, where it goes, when, and how many are kept: the page's table."""
    import backup_plan

    return [
        {key: row.get(key) for key in ('key', 'what', 'drive', 'when', 'kept', 'covers', 'same_drive', 'note')}
        for row in backup_plan.table(config)
    ]


def count_offered(field):
    """What a count's question offers: the number it has, or nothing for an earlier count
    outside the limits, so that Enter leaves it as it is."""
    return '' if field['earlier'] else str(field['value'])


def suggested_times():
    """The backup times setup suggests (neko_common's defaults), as the page's fields."""
    from neko_common import DAILY_DEFAULT, MONTHLY_DEFAULT, WEEKLY_DAY_DEFAULT, WEEKLY_DEFAULT

    return {
        'daily': DAILY_DEFAULT,
        'weekly_day': WEEKLY_DAY_DEFAULT,
        'weekly': WEEKLY_DEFAULT,
        'monthly': MONTHLY_DEFAULT,
    }


# What a "keep the newest" number does, said beside it in the terminal and the window.
COUNT_KEEPS = 'Every night, NekoServer keeps the newest {what}.'
COUNT_RANGE = 'Choose from {least} to {most}. This never deletes your photos, films or music.'


def count_said(field):
    """A count's sentences: what it keeps, when an older backup is deleted (backup_plan.rule)
    and its limits."""
    return [
        filled(COUNT_KEEPS, what=field['what']),
        field['rule'],
        filled(COUNT_RANGE, least=field['least'], most=field['most']),
    ]


def ask_backup_counts(counts, prompt, output):
    """One question for each count, on the backups page: {group: the number typed, '' for
    Enter on a count that stays as it is}."""
    chosen = {}
    for field in counts:
        least, most = field['least'], field['most']
        for line in count_said(field):
            output(line)
        if field['review']:
            output(field['review'])
        offered = count_offered(field)
        chosen[field['group']] = ask_on_page(
            KEEP_FIELD + field['group'],
            f"How many {field['what']} should NekoServer keep? ({least} to {most}, Enter "
            + (f'for {offered}' if offered else 'leaves them as they are')
            + '): ',
            offered,
            lambda answer, least=least, most=most: answer.isdecimal() and least <= int(answer) <= most,
            f'Type a whole number from {least} to {most}.',
            prompt,
            output,
        )
    return chosen


def keep_counts(ctx, chosen, output):
    """The numbers chosen written to the settings (backup_plan.set_count), once, and said.
    Nothing is removed here: the scheduled job does that after its next backup that
    succeeds."""
    import backup_plan

    # Every earlier count (outside 1 to 7) was shown on this page with its review, so the
    # run after the approval does not ask about it again (installer.review_backup_counts).
    earlier = set(backup_plan.earlier_groups(ctx.config))
    changed = bool(earlier) and earlier <= set(chosen) and ctx.config.get(backup_plan.REVIEWED) is not True
    if changed:
        ctx.config[backup_plan.REVIEWED] = True
    for group, answer in chosen.items():
        if not answer:
            continue
        keep, earlier = backup_plan.count(ctx.config, group)
        if earlier or keep != int(answer):
            backup_plan.set_count(ctx.config, group, int(answer))
            changed = True
            what = backup_plan.COUNTED[group][0]
            output(f'From now on, NekoServer keeps the newest {answer} {what}. {backup_plan.rule(group)}')
            ctx.log(f'Backups kept: {answer} {what}')
    if changed:
        save_settings(ctx)


def times_settled(ctx, output, how):
    """The backup times as they now stand: remembered as the answer to this optional
    question, said, and logged (`how`: chosen, or kept as they were)."""
    from neko_common import BACKUP_TIMES, backup_times_said, remember_answer

    said = backup_times_said(ctx.config)
    # Remembered only where the settings are saved too: before the approval nothing is
    # kept, and the run remembers the times then (modules/storage.py choose_backup_times).
    if hasattr(ctx, 'persist_config'):
        remember_answer(ctx.config['data_mount'], BACKUP_TIMES, said)
    output(f'Backups run {said}. To change this later, run  sudo bash install.sh  again and say yes to asking again.')
    ctx.log(f'Backup times {how}: {said}')


def jobs_moved(config, now, chosen):
    """On a server set up by an older release the music backup, the server settings backup
    and Immich's database copy had times of their own; from "backup_times" they keep a
    fixed distance from the daily or weekly time (job_times). Each one `chosen` moves,
    in words ("the music backup moves from 03:45 to 22:30"), so nothing changes unsaid."""
    from neko_common import BACKUP_TIMES, job_times, photo_schedule

    after = job_times({**config, BACKUP_TIMES: chosen})
    jobs = [
        ('music', THE_JOBS['music']),
        ('host', THE_JOBS['host']),
        ('photo_database', THE_JOBS['database']),
    ]
    if photo_schedule(config) == 'weekly':
        jobs.append(('photo_database_weekly', DATABASE_BEFORE_USB))
    moved = []
    for job, words in jobs:
        before, later = job_said(now, job), job_said(after, job)
        if before != later:
            moved.append(f'{words} moves from {before} to {later}')
    return moved


def job_said(times, job):
    """A job's time from job_times, with its day when it has one of its own."""
    if job == 'photo_database_weekly':
        return f"{times['photo_database_weekly_day']} {times[job]}"
    return times[job]


def monthly_offered(current, night_end):
    """The monthly time to offer as the default: the one the server has, unless it is no
    longer before `night_end` (maintenance.night_end_hour lowered since), then the latest
    time with the same minutes that is, since Enter must never keep a time the maintenance
    step refuses (modules/maintenance.py options)."""
    if int(current[:2]) < night_end:
        return current
    return f'{max(night_end - 1, 0):02d}:{current[3:]}'


# What runs at each time, said beside it in the terminal and the window.
DAILY_SAID = 'Every night: {what}.'
WEEKLY_SAID = 'Every week, onto the USB backup drive: {what}.'
MONTHLY_SAID = (
    'On the 1st of each month, NekoServer checks every backup, takes a snapshot of every app and runs a restore '
    'test. The weekly app updates start at this time too. It must start at night, before {end}.'
)


def daily_said(config):
    """DAILY_SAID for this server."""
    return filled(DAILY_SAID, what=daily_words(config))


def weekly_said(config):
    """WEEKLY_SAID for this server."""
    return filled(WEEKLY_SAID, what=weekly_words(config))


def daily_words(config):
    """What runs at the daily time, for this server only (the music backup only with Music on,
    say)."""
    from neko_common import media_group

    parts = []
    if any(media_group(config, group) for group in ('movies', 'music')):
        parts.append(filled('{backup} at the time you choose', backup=THE_JOBS['applications']))
    from neko_common import music_backed_up

    if music_backed_up(config):
        parts.append(filled('{backup} 30 minutes before it', backup=THE_JOBS['music']))
    if media_group(config, 'photos'):
        before = (
            '{backup} 2 hours 45 minutes before it'
            if parts
            else '{backup} 2 hours 45 minutes before the time you choose'
        )
        parts.append(filled(before, backup=THE_JOBS['database']))
    # The settings copy runs an hour after the daily time on every server (job_times),
    # with or without media apps.
    hour_after = '{backup} an hour after it' if parts else '{backup} an hour after the time you choose'
    parts.append(filled(hour_after, backup=THE_JOBS['host']))
    return listed(parts)


def weekly_copy(config):
    """The weekly USB copy runs on this server: the offline drive was not left out.
    Otherwise its day and time are not asked."""
    return config.get('photos', {}).get('external_backup_wanted') is not False


def weekly_words(config):
    """What the weekly USB copy takes, for this server only."""
    from modules import photo_backup

    photos, cloud = photo_backup.copies(config)
    taken = [name for name, on in (('your photos', photos), ('your Nextcloud files', cloud)) if on]
    what = listed(taken + ['the password list', 'the app settings'])
    if not photos:
        return what
    return filled('{copied}, with {backup} 90 minutes before it', copied=what, backup=THE_JOBS['database'])


WEEKLY_HINT = 'Type a time of day as HH:MM, for example 03:00.'


WEEKLY_DAY_ASKED = 'On which day should the weekly USB copy run? ({days}; Enter for {now}): '


def ask_weekly(now, prompt, output):
    """The weekly USB copy's day and time."""
    from neko_common import WEEKDAYS

    days = listed(WEEKDAYS, 'plain')
    typed_days = {day.casefold(): day for day in WEEKDAYS}
    weekday = ask_on_page(
        'weekly_day',
        filled(WEEKLY_DAY_ASKED, days=days, now=now['usb_day']),
        now['usb_day'],
        lambda answer: answer.casefold() in typed_days,
        filled('Type the day as one of {days}.', days=days),
        prompt,
        output,
        lambda answer: typed_days.get(answer.casefold(), answer),
    )
    weekly = ask_on_page(
        'weekly',
        f'At what time on that day? (HH:MM, Enter for {now["usb"]}): ',
        now['usb'],
        a_time,
        WEEKLY_HINT,
        prompt,
        output,
        typed_time,
    )
    return weekday, weekly


def a_time(answer):
    """A time of day as typed ("2:30" too: it is kept as 02:30)."""
    return typed_time(answer) is not None


def typed_time(answer):
    from neko_common import typed_time

    return typed_time(answer)


def clock_change_misses(config, which, chosen, today=None):
    """The jobs that question `which` ('daily', 'weekly' or 'monthly') times, at the
    `chosen` "backup_times", that a night the clocks go forward skips on this PC's clock:
    [(what, 'HH:MM', the first such date, when it runs next)]. systemd does not run a job
    whose time does not exist that night; it waits for its next time."""
    from neko_common import BACKUP_TIMES, clock_change_skips, host_timezone, job_times, media_group, music_backed_up
    from neko_common import on_weekday

    times = job_times({**config, BACKUP_TIMES: chosen})
    if which == 'daily':
        jobs = [(THE_JOBS['host'], times['host'], None, NEXT_NIGHT)]
        if music_backed_up(config):
            jobs.insert(0, (THE_JOBS['music'], times['music'], None, NEXT_NIGHT))
        if any(media_group(config, group) for group in ('movies', 'music')):
            jobs.insert(0, (THE_JOBS['applications'], times['app'], None, NEXT_NIGHT))
    elif which == 'weekly':
        jobs = [(THE_JOBS['external'], times['usb'], on_weekday(times['usb_day']), 'a week later')]
    else:
        update_day = on_weekday(config.get('maintenance', {}).get('update_day', 'Wed'))
        jobs = [
            (THE_JOBS['maintenance'], times['monthly'], lambda date: date.day == 1, 'a month later'),
            (
                'the weekly app updates',
                times['monthly'],
                lambda date: date.day > 1 and update_day(date),
                'a week later',
            ),
        ]
    zone = host_timezone(config)
    misses = []
    for what, time, days, next_run in jobs:
        date = clock_change_skips(time, zone, days or (lambda date: True), today)
        if date is not None:
            misses.append((what, time, date, next_run))
    return misses


def time_past_clock_change(config, which, chosen, valid):
    """The time nearest to question `which`'s answer (later first, in quarter hours) that
    `valid` accepts and no clock change skips, to suggest; None when there is none."""
    from neko_common import minutes_later

    for quarters in range(1, 4 * 24):
        for minutes in (15 * quarters, -15 * quarters):
            time = minutes_later(chosen[which], minutes)
            if valid(time) and not clock_change_misses(config, which, {**chosen, which: time}):
                return time
    return None


def ask_past_clock_change(ctx, which, chosen, valid, hint, prompt, output):
    """Question `which`'s answer, asked once more when a night the clocks go forward on
    this PC's clock skips one of the jobs it times (02:30 in Berlin on the last Sunday of
    March): said in plain words with another time to choose. Enter keeps the answer: it
    is the person's choice, never changed without them."""
    from neko_common import host_timezone

    misses = clock_change_misses(ctx.config, which, chosen)
    if not misses:
        return chosen[which]
    _, time, date, next_run = misses[0]
    output(
        filled(
            "On your server's clock ({zone}) the clocks go forward on {date}, and that night has no {time}: {jobs} "
            'would be skipped that night and run again {next_run}. This happens every year.',
            zone=technical(host_timezone(ctx.config)),
            date=f'{date:%a %d %b %Y}',
            time=time,
            jobs=listed([miss[0] for miss in misses]),
            next_run=next_run,
        )
    )
    better = time_past_clock_change(ctx.config, which, chosen, valid)
    offer = f'Type another time (for example {better})' if better else 'Type another time'
    return ask_on_page(
        which,
        f'{offer}, or press Enter to keep {chosen[which]}: ',
        chosen[which],
        valid,
        hint,
        prompt,
        output,
        typed_time,
    )


CHANGE_TIMES = ('change', 'c')  # typed at the one backups question to choose every time and count
KEEP_OR_CHANGE = '{keep}: press Enter. To choose your own times, type change: '


def backups_as_shown(ctx, shown, counts):
    """The times and counts the backups page offers, in one sentence."""
    times = filled(RUN_WITH_WEEKLY if weekly_copy(ctx.config) else RUN_WITHOUT_WEEKLY, **shown)
    kept = [
        filled('the newest {count} {what}', count=count_offered(field), what=field['what'])
        for field in counts
        if count_offered(field)
    ]
    return ' '.join([times, *([filled('Kept: {kept}.', kept=listed(kept))] if kept else [])])


# The times the backups page offers, in the terminal's one question (backups_as_shown).
RUN_WITH_WEEKLY = (
    'The backups run every night at {daily}, the weekly USB copy on {weekly_day} at {weekly}, and the monthly '
    'check on the 1st at {monthly}.'
)
RUN_WITHOUT_WEEKLY = 'The backups run every night at {daily}, and the monthly check on the 1st at {monthly}.'


def one_backup_question(ctx, shown, counts, prompt, output, keep=KEEP_CURRENT):
    """One question in the terminal instead of five (the daily time, the weekly day, its
    time, the monthly time and how many backups to keep, where Enter is the usual answer
    to each). It says the times and counts offered and asks once: Enter keeps them all
    (`keep`: what the window's button for that says), "change" asks each one. Returns the
    (prompt, output) the questions after it are asked with: for "keep them all" a prompt
    that answers Enter and an output that says nothing.

    The setup window is not asked this: its page shows every field at once, and what it
    sends for the first field answers this question, and the rest is taken from it. A
    count that needs a look (one from an earlier release, outside the limits) is never
    passed over: each question is then asked."""

    if any(field['review'] or field['earlier'] for field in counts):
        return prompt, output
    # A time the clocks skip once a year is said, with another time offered
    # (ask_past_clock_change), so such a time is never kept by one Enter for them all.
    offered = {key: shown[key] for key in ('daily', 'weekly_day', 'weekly', 'monthly')}
    asked = ('daily', 'weekly', 'monthly') if weekly_copy(ctx.config) else ('daily', 'monthly')
    if any(clock_change_misses(ctx.config, which, offered) for which in asked):
        return prompt, output
    setup_progress.say_as(setup_progress.HEADING, output, BACKUPS_HEADING)
    output(backups_as_shown(ctx, shown, counts))
    try:
        first = setup_progress.page_field('daily', prompt, filled(KEEP_OR_CHANGE, keep=keep))
    except EOFError:
        first = ''  # Ctrl+D, or the window's keep button: what is shown is kept
    typed = (first or '').strip()
    if not typed:
        return (lambda _question='': ''), (lambda _line='': None)
    if typed.lower() in CHANGE_TIMES:
        return prompt, output
    # A time typed here, or the daily time the window sent with its page: it is the answer
    # to the first question that follows, and the rest are asked (or come from the window).
    return once_then(typed, prompt), output


def once_then(first, prompt):
    """A prompt that gives `first` as its first answer, then asks as `prompt` does."""
    waiting = [first]

    def ask(question=''):
        return waiting.pop() if waiting else prompt(question)

    return ask


def ask_backup_times(ctx, now, night_end, prompt, output):
    """The questions in the terminal (the window answers through ask_on_page); the chosen
    "backup_times" settings. The weekly copy's are asked only on a server that has it."""
    from neko_common import host_timezone

    setup_progress.say_as(setup_progress.HEADING, output, BACKUPS_HEADING)
    output(
        filled(
            "Times use your server's clock ({zone}). Press Enter to keep the time shown. Choose hours when nobody "
            'uses the server: the apps pause for a moment while NekoServer copies them.',
            zone=technical(host_timezone(ctx.config)),
        )
    )
    output(daily_said(ctx.config))
    daily_hint = 'Type a time of day as HH:MM, for example 04:15.'
    daily = ask_on_page(
        'daily',
        f'When should the daily backups run? (HH:MM, Enter for {now["app"]}): ',
        now['app'],
        a_time,
        daily_hint,
        prompt,
        output,
        typed_time,
    )
    chosen = {'daily': daily, 'weekly_day': now['usb_day'], 'weekly': now['usb'], 'monthly': now['monthly']}
    chosen['daily'] = ask_past_clock_change(ctx, 'daily', chosen, a_time, daily_hint, prompt, output)
    if weekly_copy(ctx.config):
        output(weekly_said(ctx.config))
        chosen['weekly_day'], chosen['weekly'] = ask_weekly(now, prompt, output)
        chosen['weekly'] = ask_past_clock_change(ctx, 'weekly', chosen, a_time, WEEKLY_HINT, prompt, output)
    # else no weekly copy on this server: its day and time stay as they are, unasked.
    output(filled(MONTHLY_SAID, end=f'{night_end:02d}:00'))
    offered = monthly_offered(now['monthly'], night_end)
    why = '' if offered == now['monthly'] else f'; {now["monthly"]} is not before {night_end:02d}:00'
    at_night = lambda answer: a_time(answer) and int(typed_time(answer)[:2]) < night_end  # noqa: E731
    monthly_hint = f'Type a time of day as HH:MM before {night_end:02d}:00, for example 02:30.'
    chosen['monthly'] = ask_on_page(
        'monthly',
        f'At what time should the monthly check start? (HH:MM before {night_end:02d}:00, Enter for {offered}{why}): ',
        offered,
        at_night,
        monthly_hint,
        prompt,
        output,
        typed_time,
    )
    chosen['monthly'] = ask_past_clock_change(ctx, 'monthly', chosen, at_night, monthly_hint, prompt, output)
    return chosen
