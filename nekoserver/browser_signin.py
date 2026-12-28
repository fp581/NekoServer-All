"""Signs the server's own web browser in to each app, with the saved logins.

The account step proves a login from Python and throws its session away: the browser on
the server's desktop never sees it, so every app would ask for its password the first time
it is opened there. This step opens the desktop user's own Firefox without a window, goes
to each app at the address its shortcut and the dashboard open (http://127.0.0.1:<port>/),
types the saved login into the app's own sign-in page and checks, from that page, that the
app now answers as signed in. The browser keeps what the app gave it (its "remember me"
cookie, or its saved sign-in), so the shortcut opens the app signed in in this PC's Firefox,
until the app ends that sign-in. Other browsers, phones and TVs sign in by themselves.

Firefox is driven over Marionette, its own remote-control connection (what Selenium
uses), on this computer only and only while this step runs, and only once the kernel shows
that the port is held by the desktop person's own account. Nothing is installed for it.
A password is sent to the app's page and nowhere else: never to a command line, a file or
the log.

Firefox's settings folder can be used by one Firefox at a time, so nothing is done while
the person has Firefox open (as during setup: the setup window is in it). A job then
finishes it (modules/desktop.py, finish_later), with this file as its command:

    sudo python3 browser_signin.py run --config <settings>
"""

import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from setup_gui import peer_uid
from translatable import filled

# Firefox's Marionette port (its own default; it is not open outside this step).
PORT = 2828
FIREFOXES = ('firefox', 'firefox-esr')
ENTER = ''

# Asked of the app's own page: does the app answer this browser as signed in? Each is the
# body of a function that returns a promise of true or false. An app that keeps its
# sign-in in the page (Jellyfin, Navidrome) is asked with what the page kept.
FETCH_OK = (
    "return fetch(%s, {credentials: 'same-origin', redirect: 'manual', headers: %s}).then(r => r.ok, () => false);"
)


def fetch_ok(path, headers=None):
    return FETCH_OK % (json.dumps(path), json.dumps(headers or {}))


SIGNED_IN = {
    'jellyfin': """
        let saved; try { saved = JSON.parse(localStorage.getItem('jellyfin_credentials') || '{}'); } catch (e) { return false; }
        const server = (saved.Servers || []).find(s => s.AccessToken && s.UserId);
        if (!server) return false;
        return fetch('/Users/Me', {headers: {Authorization: 'MediaBrowser Token="' + server.AccessToken + '"'}})
            .then(r => r.ok, () => false);
    """,
    'navidrome': """
        const token = localStorage.getItem('token');
        if (!token) return false;
        return fetch('/api/song?_start=0&_end=1', {headers: {'X-ND-Authorization': 'Bearer ' + token}})
            .then(r => r.ok, () => false);
    """,
    # The media managers' API wants its key even with the sign-in cookie; the page the
    # web app loads first answers a signed-in browser only (and sends others to sign in).
    **{app: fetch_ok('/initialize.json') for app in ('sonarr', 'radarr', 'lidarr', 'prowlarr')},
    # Bazarr puts its API key into its own page only for a browser it let in (account_setup
    # bazarr_page_key): the page is fetched again and the key looked for.
    'bazarr': """
        return fetch('/', {credentials: 'same-origin', redirect: 'manual'})
            .then(r => r.ok ? r.text() : '', () => '')
            .then(page => /"apiKey":\\s*"[0-9a-f]{32}"/.test(page));
    """,
    'qbittorrent': fetch_ok('/api/v2/app/preferences'),
    'seerr': fetch_ok('/api/v1/auth/me'),
    'immich': fetch_ok('/api/users/me'),
    'nextcloud': fetch_ok('/ocs/v2.php/cloud/user?format=json', {'OCS-APIRequest': 'true'}),
}

# The sign-in fields on the page now: the password box that can be seen, and the box for
# the name just before it. Jellyfin shows pictures of its users first, with the boxes
# behind "Manual Login": that button is pressed when it is there.
FIELDS = """
    const seen = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)
        && getComputedStyle(e).visibility !== 'hidden' && !e.disabled;
    const boxes = [...document.querySelectorAll('input')].filter(seen);
    const password = boxes.find(e => e.type === 'password');
    if (!password) {
        const manual = document.querySelector('.btnManual');
        if (manual && seen(manual)) manual.click();
        return null;
    }
    const before = boxes.slice(0, boxes.indexOf(password))
        .filter(e => ['text', 'email', ''].includes(e.type));
    return before.length ? [before[before.length - 1], password] : null;
"""

# Seerr's sign-in page offers Jellyfin first and its own login behind a button whose words
# change between versions; its sign-in is one request, sent from its page.
SEERR = """
    const [email, password] = arguments;
    return fetch('/api/v1/auth/local', {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({email, password}),
    }).then(r => r.ok, () => false);
"""

# qBittorrent's sign-in cookie lasts until the browser closes. Kept for a year instead
# (the app still ends a session nobody used for as long as its own setting says).
# (qBittorrent 4 calls it SID, qBittorrent 5 QBT_SID_<port>.)
KEEP_COOKIE = {'qbittorrent': ('SID', 'QBT_SID')}
YEAR = 365 * 24 * 3600


# Refused.code: Firefox is open on this PC (the setup window is in it), so nothing was tried.
FIREFOX_OPEN = 'firefox_open'


class Refused(RuntimeError):
    """The browser, or the app's page, did not do what was asked. Never holds a password.
    `code`: what the caller decides by (FIREFOX_OPEN), when it is one of those."""

    def __init__(self, words, code=None):
        super().__init__(words)
        self.code = code


class Marionette:
    """Firefox's remote-control connection: each message is its length, a colon, and JSON."""

    def __init__(self, port, owner, seconds=60):
        self.socket = socket.create_connection(('127.0.0.1', port), timeout=seconds)
        # Logins go only to the Firefox this step started: the kernel's table of connections
        # must show that the other end of this one belongs to its account.
        if peer_uid(self.socket.getpeername(), self.socket.getsockname()) != owner:
            self.close()
            raise Refused('the program on the port is not the Firefox started for this step')
        self.number = 0
        self.buffer = b''
        hello = self.read()
        if not isinstance(hello, dict) or hello.get('marionetteProtocol') != 3:
            raise Refused('the browser did not answer as Firefox does')

    def read(self):
        while b':' not in self.buffer:
            self.more()
        length, self.buffer = self.buffer.split(b':', 1)
        if not re.fullmatch(rb'\d{1,8}', length):  # at most 100 MB less one
            raise Refused('the browser sent an answer that cannot be read')
        size = int(length)
        while len(self.buffer) < size:
            self.more()
        body, self.buffer = self.buffer[:size], self.buffer[size:]
        return json.loads(body)

    def more(self):
        data = self.socket.recv(65536)
        if not data:
            raise Refused('the browser closed')
        self.buffer += data

    def send(self, command, **parameters):
        self.number += 1
        body = json.dumps([0, self.number, command, parameters]).encode()
        self.socket.sendall(str(len(body)).encode() + b':' + body)
        while True:
            answer = self.read()
            if isinstance(answer, list) and len(answer) == 4 and answer[1] == self.number:
                break
        if answer[2]:
            # Firefox's own word for what went wrong ("no such element"); its message may
            # quote the script, which holds no password (they are passed as arguments).
            raise Refused('the browser refused a step: ' + str(answer[2].get('error', 'unknown')))
        result = answer[3]
        return result.get('value') if isinstance(result, dict) and set(result) == {'value'} else result

    def script(self, body, *arguments):
        """Run in the page; a promise is waited for."""
        return self.send('WebDriver:ExecuteScript', script=body, args=list(arguments))

    def close(self):
        try:
            self.socket.close()
        except OSError:
            pass


def element(reference):
    """The id of an element a script returned."""
    if not isinstance(reference, dict) or len(reference) != 1:
        raise Refused('the page gave no sign-in box')
    return next(iter(reference.values()))


def is_signed_in(browser, app):
    try:
        return browser.script(SIGNED_IN[app]) is True
    except Refused:
        # The page was moving on to another (a sign-in just accepted): asked again.
        return False


def type_login(browser, username, password):
    """Type the login into the sign-in boxes on the page now. False: no boxes (yet)."""
    try:
        found = browser.script(FIELDS)
    except Refused:
        return False
    if not found:
        return False
    name, secret = element(found[0]), element(found[1])
    for box, text in ((name, username), (secret, password)):
        browser.send('WebDriver:ElementClear', id=box)
        browser.send('WebDriver:ElementSendKeys', id=box, text=text)
    browser.send('WebDriver:ElementSendKeys', id=secret, text=ENTER)
    return True


def keep_cookie(browser, app, now=time.time):
    names = KEEP_COOKIE.get(app)
    if not names:
        return
    for cookie in browser.send('WebDriver:GetCookies') or []:
        if str(cookie.get('name', '')).startswith(names) and not cookie.get('expiry'):
            browser.send('WebDriver:AddCookie', cookie={**cookie, 'expiry': int(now()) + YEAR})


def type_once(browser, app, username, password):
    """The saved login typed into the app's page: True once it is (an app's sign-in boxes
    may not be on the page yet). Seerr signs in from its page's own script."""
    if app != 'seerr':
        return type_login(browser, username, password)
    if browser.script(SEERR, username, password) is not True:
        raise Refused("the app didn't accept the saved login from the browser")
    return True


def sign_in(browser, app, port, username, password, seconds=45, clock=time.monotonic, sleep=time.sleep):
    """Sign this browser in to `app` at its local address. Returns 'already' (it was signed
    in), 'signed_in', or raises Refused with what stopped it."""
    browser.send('WebDriver:Navigate', url=f'http://127.0.0.1:{port}/')
    end = clock() + seconds
    typed = False
    while True:
        if is_signed_in(browser, app):
            keep_cookie(browser, app)
            return 'signed_in' if typed else 'already'
        if clock() >= end:
            break
        if not typed:
            typed = type_once(browser, app, username, password)
            if typed and app != 'seerr':
                # A refused login leaves the page where it is: given time, then over.
                end = min(end, clock() + 25)
        sleep(0.5)
    if typed:
        raise Refused("the app didn't sign the browser in with the saved login")
    raise Refused("the app didn't show a sign-in page in time")


def find_firefox(which=shutil.which):
    return next((found for found in (which(name) for name in FIREFOXES) if found), None)


def in_use(user, run=subprocess.run):
    """Whether this person has Firefox open: its settings folder can be used by one
    Firefox at a time, so the sign-in waits for it to be closed."""
    for name in (*FIREFOXES, 'firefox-bin'):
        found = run(['pgrep', '-u', str(user.pw_uid), '-x', name], capture_output=True, check=False)
        if found.returncode == 0:
            return True
    return False


# While Firefox is open the job keeps looking, every two seconds, for this long; the timer
# starts it again half a minute later, so Firefox closed for a minute is always noticed.
WATCH_SECONDS = 270
LOOK_EVERY = 2
CLOSING_SECONDS = 4  # Firefox writes its settings as it closes
ASKED_STAMP = 'reports/browser-signin-asked'
ASK_EVERY = 24 * 3600  # the person is asked to close Firefox once a day at most
# What is true afterwards: Firefox on the server is signed in to these apps. Another browser,
# a phone or a TV signs in separately, and an app may ask again later (its sign-in ends).
WAITING_SAID = (
    'Close Firefox for a minute',
    'Then NekoServer signs Firefox on the server in to your apps. It notices when Firefox is closed, signs in, '
    'and tells you when you can open it again.',
)
DONE_SAID = (
    'Firefox is signed in to your apps',
    'NekoServer signed Firefox on the server in to your apps and checked each one. You can open Firefox again. An '
    'app may ask for its login again later. Phones, TVs and other browsers sign in separately.',
)


def tell(user, title, words, run=subprocess.run, which=shutil.which):
    """A notification on the person's desktop, when they are signed in to it (their session's
    message bus is there) and the desktop can show one. True when it was handed over.
    Without it, Firefox could stay open for days while the job waits without a word, and
    every app goes on asking for its login."""
    bus = Path('/run/user') / str(user.pw_uid) / 'bus'
    if not bus.exists():
        return False
    env = ['env', f'DBUS_SESSION_BUS_ADDRESS=unix:path={bus}', f'XDG_RUNTIME_DIR={bus.parent}']
    as_them = [] if os.geteuid() == user.pw_uid else ['runuser', '-u', user.pw_name, '--']
    if which('notify-send'):
        notify = ['notify-send', '--app-name=NekoServer', '--icon=dialog-information', title, words]
    elif which('gdbus'):
        notify = [
            'gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
            '--object-path', '/org/freedesktop/Notifications', '--method', 'org.freedesktop.Notifications.Notify',
            'NekoServer', '0', 'dialog-information', title, words, '[]', '{}', '-1',
        ]  # fmt: skip
    else:
        return False
    try:
        return run([*as_them, *env, *notify], capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ask_to_close(user, stamp, now=time.time):
    """The person asked, once a day at most, to close Firefox for a minute. True when asked now."""
    try:
        if now() - stamp.stat().st_mtime < ASK_EVERY:
            return False
    except OSError:
        pass  # never asked
    if not tell(user, *WAITING_SAID):
        return False
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text('')
    except OSError:
        pass
    return True


def closed_within(user, seconds, open_now=None, clock=time.monotonic, sleep=time.sleep):
    """Whether the person's Firefox is closed, looked at every two seconds for `seconds`."""
    open_now = open_now or in_use
    end = clock() + seconds
    while open_now(user):
        if clock() >= end:
            return False
        sleep(LOOK_EVERY)
    return True


TRY_EVERY = 300  # seconds between two tries that start Firefox


def tried_lately(report, now=time.time):
    """The job tried, and found an app not signed in, less than five minutes ago. It runs
    every half minute to notice Firefox being closed; the tries that start Firefox stay
    five minutes apart, so an app that is down for a while (a backup, an update) does not
    use up the job's tries in ten minutes."""
    try:
        saved = json.loads(Path(report).read_text())
        apps = saved.get('apps') if isinstance(saved, dict) else None
        # Only while an app is still to sign in: with all of them signed in (setup did it
        # meanwhile) the job has nothing to wait for, and takes itself away.
        waiting = isinstance(apps, dict) and 'not_signed_in' in apps.values()
        return waiting and saved.get('tries', 0) > 0 and now() - Path(report).stat().st_mtime < TRY_EVERY
    except (OSError, ValueError, TypeError):
        return False


def port_free(port=PORT):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


def command(firefox, user, home, profile=None):
    """Firefox without a window, as the desktop's person, with remote control on."""
    argv = [firefox, '--headless', '--marionette', '--no-remote']
    if profile:
        argv += ['--profile', str(profile)]
    env = ['HOME=' + str(home), 'MOZ_HEADLESS=1']
    runtime = Path('/run/user') / str(user.pw_uid)
    if runtime.is_dir():
        env.append('XDG_RUNTIME_DIR=' + str(runtime))
    if os.geteuid() == user.pw_uid:
        return ['env', *env, *argv]
    return ['runuser', '-u', user.pw_name, '--', 'env', *env, *argv]


def connect(port, owner, seconds=60, clock=time.monotonic, sleep=time.sleep):
    end = clock() + seconds
    while True:
        try:
            return Marionette(port, owner)
        except (OSError, Refused):
            if clock() >= end:
                raise Refused("Firefox didn't start in time") from None
            sleep(0.5)


# Each app's line (sign_in_all): what was checked in Firefox on the server.
ALREADY_SIGNED_IN = '{app}: Firefox on the server was already signed in (checked just now)'
NOW_SIGNED_IN = '{app}: Firefox on the server is now signed in (checked just now)'
NOT_SIGNED_IN = '{app}: Firefox on the server is not signed in ({reason})'


def sign_in_all(logins, user, home, firefox=None, profile=None, output=print, port=PORT):
    """Sign the person's Firefox in to every app of `logins`: [(app, title, port, username,
    password)]. Returns {app: 'signed_in' | 'already' | the reason it was not}. Raises
    Refused when the browser itself could not be used (none here, open now)."""
    firefox = firefox or find_firefox()
    if not firefox:
        raise Refused('the server has no Firefox')
    if in_use(user):
        raise Refused('Firefox is open', code=FIREFOX_OPEN)
    if not port_free(port):
        raise Refused('another program is using the port Firefox is driven through')
    process = subprocess.Popen(
        command(firefox, user, home, profile),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    browser = None
    results = {}
    try:
        browser = connect(port, user.pw_uid)
        browser.send('WebDriver:NewSession', capabilities={'alwaysMatch': {'pageLoadStrategy': 'eager'}})
        browser.send('WebDriver:SetTimeouts', script=20000, pageLoad=30000)
        for app, title, app_port, username, password in logins:
            try:
                results[app] = sign_in(browser, app, app_port, username, password)
                output(filled(ALREADY_SIGNED_IN if results[app] == 'already' else NOW_SIGNED_IN, app=title))
            except Refused as exc:
                results[app] = str(exc)
                output(filled(NOT_SIGNED_IN, app=title, reason=str(exc)))
        try:
            # Firefox's own way out: it writes what it keeps (cookies, saved sign-ins) first.
            browser.send('Marionette:Quit', flags=['eAttemptQuit'])
        except (Refused, OSError):
            pass
    finally:
        if browser:
            browser.close()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
    return results


def main(argv=None):
    """The job: sign in what is still to sign in, once Firefox is closed; take the job
    away when every app is signed in."""
    import argparse
    from types import SimpleNamespace

    from modules import desktop, tv
    from neko_common import read_settings

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run',))
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print('Run it with sudo: only the administrator can read the saved logins.')
        return 2
    config = read_settings(args.config)
    ctx = SimpleNamespace(config=config, log=print)
    try:
        user, home = tv.desktop_user(config)
    except (KeyError, RuntimeError) as exc:
        print(filled('Browser sign-in: this server has no desktop user ({reason})', reason=str(exc)))
        desktop.finish_later(config, None, print, own_job=True)
        return 0
    if in_use(user):
        # Asked once a day, then watched for: closed for a minute is enough. Looking only
        # every five minutes, and saying nothing, could miss Firefox ever being closed.
        stamp = Path(config['data_mount']) / ASKED_STAMP
        if ask_to_close(user, stamp):
            print('Browser sign-in: asked on the desktop to close Firefox for a minute')
        if not closed_within(user, WATCH_SECONDS):
            print('Browser sign-in: Firefox is open; waiting for it to be closed')
            return 0
        time.sleep(CLOSING_SECONDS if WATCH_SECONDS else 0)
    if tried_lately(Path(config['data_mount']) / desktop.SIGNIN_REPORT):
        return 0
    report = desktop.sign_browser_in(ctx, user, home, from_setup=False)
    desktop.finish_later(config, report, print, own_job=True)  # says on the desktop when every app is signed in
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
