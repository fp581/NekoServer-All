"""The setup window: a small page in the PC's own browser, beside the terminal that runs
`sudo bash install.sh`. Before setup starts it explains what will be installed and lets
the person switch the optional parts on or off; while setup runs it shows the step under
way, the packages it installs and what each one is for, and asks every question setup
asks (with the terminal's last lines as context) so it can be answered in either place;
at the end it shows the finishing screen.

It is served by setup itself on 127.0.0.1, on a port picked at random, behind a path
nobody can guess (a token), and only for as long as setup runs."""

import contextlib
import fcntl
import ipaddress
import json
import os
import pwd
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import explanations
import guided_setup
import linux_support
import setup_progress
import setup_stages
import neko_common
from neko_common import JOB_NAMES, VERSION, atomic_json, find_program, settings_path
from translatable import technical

ROOT = Path(__file__).resolve().parent
FILES = ROOT / 'setup-gui'
INDEX = 'index.html'
PLAIN = 'text/plain'
JSON = 'application/json'
HTML = 'text/html; charset=utf-8'
STATIC = {
    'theme.css': ('../dashboard/theme.css', 'text/css; charset=utf-8'),
    'setup.css': ('setup.css', 'text/css; charset=utf-8'),
    'setup.js': ('setup.js', 'text/javascript; charset=utf-8'),
    'theme.js': ('theme.js', 'text/javascript; charset=utf-8'),
    'logo.svg': ('../dashboard/logo.svg', 'image/svg+xml'),
}
NOT_FOUND = (404, b'Not found', PLAIN)
# Every route the window answers under its token's address. Anything else is "not found"
# before it is looked at, so a new route must be listed here, and the route test
# (test_every_route_needs_the_cookie_unless_it_is_listed_as_open) then asks it without
# the cookie.
GET_ROUTES = ('', INDEX, 'api/state', *('static/' + name for name in STATIC))
POST_ROUTES = (
    'api/readiness',
    'api/continue',
    'api/back',
    'api/start',
    'api/choose',
    'api/login',
    'api/test',
    'api/answer',
)


def refusal(title, text):
    """A short page that says why the window did not open (a page, so it wraps to the
    browser's width and reads as words, not as code)."""
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"><title>NekoServer setup</title></head><body>'
        f'<h1>{title}</h1><p>{text}</p></body></html>'
    )
    return 403, page.encode(), HTML


# A request that is not the page itself, without this browser's cookie (an older window
# after the address was opened again elsewhere, say), or the page loaded from another
# account than the one that opened the window first.
SPENT = refusal(
    'This setup window is open somewhere else',
    'It was opened again in another browser window, which is the one that works now. Use that one, '
    'or load this address again from the same account on this server to use it here instead.',
)
# Another account (or one that can't be told) asks for the page before the window does.
OTHER_ACCOUNT = refusal(
    'Only the account that runs setup can open this window',
    'Open it from that account\'s desktop on this server (or as root).',
)


# A change asked for by a page other than the window's own.
def own_origin(origins, host):
    """Whether a request's Origin headers name this window's own page: exactly one, on
    plain HTTP (the window is served on this PC only), at the Host the request was sent to.
    A request without a Host header is refused, not an error."""
    if not host or not origins or len(origins) != 1:
        return False
    sent = urllib.parse.urlsplit(origins[0])
    return sent.scheme == 'http' and sent.netloc == host and not sent.path.strip('/')


ANOTHER_PAGE = refusal(
    'Only the setup window can change setup',
    'Another web page tried to change your setup choices; nothing was changed. Use the setup window itself.',
)
COOKIE = 'neko_setup'
# The kernel's lists of TCP connections; each line names the account that owns it.
TCP_TABLES = (Path('/proc/net/tcp'), Path('/proc/net/tcp6'))
# The browsers that open a page as a small window of its own (Chromium's --app), in the
# order tried; any other browser gets a normal window.
APP_BROWSERS = (
    'chromium',
    'chromium-browser',
    'google-chrome-stable',
    'google-chrome',
    'brave',
    'brave-browser',
    'microsoft-edge-stable',
    'microsoft-edge',
)
WINDOW = ('1180', '480')  # the smallest the window is opened at; it is placed low on the screen
# As tall as this where the screen has room: at 480 rows, after the header, the stages and
# the notice, a page is a small box to scroll in. The window still leaves the top of the
# screen, and the terminal there, in sight.
TALLEST = 820
PAGE_FETCHES = 5  # seconds an open window may take to fetch a page (it asks every second)
LARGEST_BODY = 40_000  # a page of fields, each up to setup_progress.LONGEST_ANSWER
# Seconds a connection may stay silent while its request comes in. Without a limit, a
# connection that sent half a request would hold a thread of setup's own process for good,
# and enough of them (another account on this PC can open them) would leave none to start.
REQUEST_WAIT = 10


# The window's stages before setup's own pages: the check of this computer (readiness_page.py),
# and the wait while install.sh installs setup's tools.
READINESS, PREPARING = 'readiness', 'preparing'
# How a window passes from the check to setup, two programs with install.sh between them: this
# variable names the open socket it is served on and what its browser knows it by. Only the
# programs install.sh starts have it, and Linux shows it to their own account alone.
HANDED_ON = 'NEKOSERVER_WINDOW'
LOWEST_HANDED = 20  # the socket's number, above the ones install.sh uses itself (9: setup's lock)


def handed_on():
    """The window the check left open, once: {'socket', 'token', 'session', 'claimant'}, or None."""
    try:
        given = json.loads(os.environ.pop(HANDED_ON, ''))
        served = socket.socket(fileno=given['socket'])
        if served.getsockname()[0] == '127.0.0.1':
            return {**given, 'socket': served}
        served.close()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    return None


# The window's buttons before setup starts, and the page each is on.
BUTTON_STAGE = {'continue': 'apps', 'back': 'review'}
STORAGE_AHEAD = 'Where should NekoServer store your apps and files?'


def question_shown(question):
    """The question setup is waiting on, as the window is told it; None when there is none.
    `window` is its form and `lines` the lines before it with their kinds (setup_progress);
    `kind` and `context` say the same for a window of 2.0.0-rc.13 or earlier."""
    if question is None:
        return None
    return {
        'seq': question['seq'],
        'text': question['text'],
        'secret': question['secret'],
        'kind': question.get('form', 'text'),
        'context': question.get('context', []),
        'window': question.get('window'),
        'lines': question.get('lines', []),
        'page': question.get('page'),
    }


def save_choices(path, config, changes, settle=False):
    """The first page's switches written to the settings file (its owner kept): the ones
    in `changes` ({id: on}), and with `settle` every one as it stands, so that no step
    asks about it (explanations.settle). `config` is the file as it is now."""
    by_id = {e['id']: e for e in explanations.EXTRAS}
    for key, value in changes.items():
        explanations.set_extra(config, by_id[key], value)
    if 'download_vpn' in changes:
        # Answered here, the first page's answer counts again over the dashboard's switch.
        import download_vpn

        download_vpn.forget_dashboard_choice(config)
    if settle:
        explanations.settle(config)
    path = Path(path)
    owner = (path.stat().st_uid, path.stat().st_gid) if path.exists() else None
    atomic_json(path, config)
    if owner is not None and os.geteuid() == 0:
        os.chown(path, *owner, follow_symlinks=False)


def log_file():
    """Where the installer writes its full log now (it moves onto the SSD once the drives
    are set up); '' before the steps begin."""
    return (setup_progress.last('log') or {}).get('path', '')


# The titles of steps that are not in wizard.STEPS (a step another one needs, run with it).
UNLISTED_TITLES = {'music_backup': JOB_NAMES['music']}


def step_title(name):
    """A step's title when wizard.STEPS has none: its own here, else its id as it is (a
    step of a newer release that this one has no title for)."""
    return UNLISTED_TITLES.get(name) or technical(name)


def family_packages():
    """{'names': this Linux's package names for one of NekoServer's names, 'vulkan': the
    graphics driver packages for this PC's chips}. NekoServer's own names (and Intel's
    and AMD's drivers) when this Linux or the chips can't be told."""
    try:
        import host

        names = host.current().names
    except (OSError, RuntimeError, ValueError):

        def names(wanted):
            return [wanted]

    try:
        import gpu

        vulkan = gpu.vulkan_packages(gpu.graphics()) or []
    except (OSError, RuntimeError, ValueError):
        vulkan = ['vulkan-intel', 'lib32-vulkan-intel']
    return {'names': names, 'vulkan': vulkan}


def _package_rows(names):
    return [{'name': p, 'explanation': explanations.PACKAGES.get(p, '')} for p in dict.fromkeys(names)]


def _plain(host):
    """An address as text, with 127.0.0.1 written the IPv6 way (::ffff:127.0.0.1) as plain IPv4."""
    ip = ipaddress.ip_address(host)
    return str(ip.ipv4_mapped or ip) if ip.version == 6 else str(ip)


def table_address(field):
    """(address, port) from the connection tables' "0100007F:1F90" (IPv4) or 32 hex
    digits and a port (IPv6). Each group of 8 digits is 4 bytes in this computer's order."""
    host, _, port = field.partition(':')
    if len(host) not in (8, 32):
        raise ValueError('not an address')
    raw = b''.join(int(host[i : i + 8], 16).to_bytes(4, sys.byteorder) for i in range(0, len(host), 8))
    return _plain(str(ipaddress.ip_address(raw))), int(port, 16)


def _owner_in(line, wanted):
    """The uid column of a table line describing exactly `wanted` (client end, server end)."""
    fields = line.split()
    try:
        return int(fields[7]) if (table_address(fields[1]), table_address(fields[2])) == wanted else None
    except (IndexError, ValueError):
        return None


def peer_uid(client, server, tables=TCP_TABLES):
    """The account that owns the client end of a connection made on this PC: the line of
    the client's own socket (its address is `client`, connected to `server`) in the
    connection tables. None when it is not listed."""
    wanted = ((_plain(client[0]), client[1]), (_plain(server[0]), server[1]))
    for table in tables:
        try:
            lines = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        found = next((uid for uid in (_owner_in(line, wanted) for line in lines) if uid is not None), None)
        if found is not None:
            return found
    return None


def expected_owners(config):
    """The accounts whose browser may open the setup window: root (setup itself), the
    account that ran sudo, and the desktop user the window is opened for."""
    owners = {0, os.geteuid()}
    if os.environ.get('SUDO_UID', '').isdecimal():
        owners.add(int(os.environ['SUDO_UID']))
    try:
        owners.add(pwd.getpwnam(guided_setup.desktop_command(config, ['true'])[2]).pw_uid)
    except (OSError, RuntimeError, KeyError, ValueError, IndexError):
        pass
    return owners


# choose(): the settings file is there but can't be read, so nothing was written.
UNREADABLE = object()
# choose() with start: the choices are not the ones the review on the screen was made from.
CHANGED = object()
CHANGED_SAID = (
    "Your choices changed after this review appeared, so setup didn't start. Check the review, then start setup again."
)
UNREADABLE_SAID = (
    'Setup can\'t read your settings file right now. There may be a mistake in it, such as a comma. Your switch '
    'was not saved, and the file is unchanged. Fix the file (my-config.json), then change the switch again.'
)


class Window:
    """The server behind the setup window, running in a thread of setup's own process."""

    def __init__(
        self,
        config_path,
        config,
        titles,
        plan,
        version=VERSION,
        owners=None,
        tables=TCP_TABLES,
        session=None,
        groups=(),
        handed=None,
    ):
        # `handed`: the window of the check of this computer, to go on in (handed_on).
        # `session`: the name of a menu of its own the window follows instead of setup's
        # steps (the recovery menu, the uninstaller): it shows what the terminal says and
        # asks the menu's questions; there are no switches and no step list.
        self.menu = session
        # The headings the steps are shown under (wizard.STEP_GROUPS); none: one list.
        self.groups = tuple(groups)
        self.seen = set()  # the stages shown so far (setup_stages.stage_rows)
        self.config_path = Path(config_path)
        self.config = config
        self.titles = dict(titles)
        self.plan = [name for name in plan if name in self.titles]
        self.version = version
        # How well this Linux is supported, on the first page as in the terminal's welcome.
        self.linux = linux_support.said()
        self.token = secrets.token_urlsafe(24)
        # The address (with the token) is in the browser's command line, which any account
        # on this PC can read. So it works once: the first page load gets this session's
        # cookie, and every request after it needs that cookie (a reload in the same
        # browser has it). Another account that reads the address later gets nothing.
        # Another account that reads it first can't take it either: only a connection
        # owned by root or the desktop user (looked up in the kernel's connection
        # tables) may load the page that first time.
        self.session = secrets.token_urlsafe(32)
        self.opened = False
        # The account whose browser opened it: the same account (or root) may open the
        # address again later, in a new browser window, and that one gets a new session;
        # the old window's cookie stops working then (it says so).
        self.claimant = None
        # Set by the wizard when setup finishes (wizard.finish_once): makes the finishing
        # page again with the tests' answers as they are now. The page it made last, with
        # the "finished" event it belongs to: (its seq, the page).
        self.answered_page = None
        self.page_now = (None, None)
        self.owners = expected_owners(config) if owners is None else set(owners)
        self.tables = tables
        self.packages = None  # this Linux's package names (family_packages), once asked
        self.started = threading.Event()  # Start was pressed in the window
        # Counts what changes a review: a switch saved, a page shown anew (show). The window
        # sends the count of the review on its screen with Start.
        self.revision = 0
        # Before setup starts: 'apps' (the first page), 'storage' (the drives are being
        # asked for), 'review'. The wizard says which (show); the window's Continue and
        # Back are kept in `button` until the wizard takes them (pressed).
        self.stage = 'apps'
        self.button = None
        self.storage_lines = []
        self.frozen = bool(session)  # setup has started (or this is a menu): the choices are fixed
        self.delivered = threading.Event()  # the page has shown the finishing screen
        self.check = None  # the check's page while the window shows it (show_check)
        self.waits = threading.Event()  # the page has shown that setup's tools are being installed
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler(), bind_and_activate=not handed)
        if handed:
            self._take_over(handed)
        self.server.daemon_threads = True
        # Nothing about one request (a window closed mid-reply, a broken one) is printed:
        # the setup terminal is asking its own questions meanwhile.
        self.server.handle_error = lambda request, address: None
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name='setup-window')
        self.thread.start()

    @property
    def url(self):
        return 'http://127.0.0.1:' + str(self.server.server_address[1]) + '/t/' + self.token + '/'

    def admit(self, route, cookie, method='GET', owner=lambda: None):
        """(allowed, new session cookie to send or None, the refusal otherwise) for a
        request with this cookie header. The page itself, the first time it is loaded
        (GET) from a connection of an expected account (`owner` looks it up), is let in
        and given the cookie; a request of any other kind never claims it."""
        sent = {}
        for part in (cookie or '').split(';'):
            name, _, value = part.strip().partition('=')
            sent[name] = value
        # Compared as bytes: compare_digest raises on text with non-ASCII characters (a
        # cookie another page on 127.0.0.1 set, say), which would end every request.
        if secrets.compare_digest(sent.get(COOKIE, '').encode(), self.session.encode()):
            return True, None, None
        if method != 'GET' or route not in ('', INDEX):
            return False, None, SPENT
        uid = owner()
        if uid not in self.owners:
            return False, None, (SPENT if self.opened else OTHER_ACCOUNT)
        with self.lock:
            if not self.opened:
                self.opened, self.claimant = True, uid
                return True, self.session, None
            if uid in (self.claimant, 0):
                # Opened again (the window was closed, or a browser lost its cookie when it
                # closed): a new session for this browser, the old one's ends.
                self.session = secrets.token_urlsafe(32)
                return True, self.session, None
        return False, None, SPENT

    def _take_over(self, handed):
        """Goes on in the window of the check: the same address, and the browser that has it."""
        self.server.socket.close()
        self.server.socket = handed['socket']
        self.server.server_address = handed['socket'].getsockname()
        self.token, self.session, self.claimant = handed['token'], handed['session'], handed['claimant']
        self.opened = True

    def hand_on(self):
        """The variable that lets setup go on in this window (handed_on), once its page has
        said that it waits; None when no browser has it open. What the page asks meanwhile
        waits at the socket until setup answers it."""
        self.show(PREPARING)
        self.waits.wait(PAGE_FETCHES)
        self.server.shutdown()
        if not self.opened:
            return None
        given = {
            'socket': fcntl.fcntl(self.server.socket, fcntl.F_DUPFD, LOWEST_HANDED),
            'token': self.token,
            'session': self.session,
            'claimant': self.claimant,
        }
        return {HANDED_ON: json.dumps(given)}

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    # ----- what the page shows

    @staticmethod
    def _told():
        """What setup said of its steps so far, each by step: (its latest state, the packages
        it wanted, its notes, how often it was tried again at the end)."""
        latest, packages, notes, tried_out = {}, {}, {}, {}
        for record in setup_progress.events():
            if record['kind'] == 'step':
                latest[record['name']] = record
                if record['status'] == 'running':
                    tried_out.pop(record['name'], None)  # tried again at the end: offered anew
            elif record['kind'] == 'packages' and record.get('step'):
                packages.setdefault(record['step'], []).extend(record['wanted'])
            elif record['kind'] == 'note' and record.get('step'):
                notes.setdefault(record['step'], []).append(record['text'])
            elif record['kind'] == 'tried_out':
                tried_out[record['name']] = record.get('times', 0)
        return latest, packages, notes, tried_out

    def _steps(self):
        """Every step of the plan with its latest state, packages and notes. Once the
        installer has said which steps it runs (its plan, with the steps the others need,
        such as the music backup), those are the list: the same steps the terminal and
        the log count. A step that did not finish has its card (failure_card.py)."""
        latest, packages, notes, tried_out = self._told()
        ran = setup_progress.last('plan')
        plan = list(dict.fromkeys([*(ran['steps'] if ran else ()), *self.plan]))
        states = {name: latest.get(name, {'status': 'pending'}) for name in plan}
        steps = [
            {
                'id': name,
                'title': self.step_name(name),
                'explanation': explanations.STEP_EXPLANATIONS.get(name, ''),
                'status': states[name].get('status', 'pending'),
                'reason': states[name].get('reason', ''),
                'packages': _package_rows(packages.get(name, [])),
                'notes': notes.get(name, [])[-6:],
                'optional': name in neko_common.OPTIONAL_STEPS,
            }
            for name in plan
        ]
        for step in steps:
            if step['status'] in ('failed', 'needs_setup'):
                step['card'] = self._card(step, states, ran, plan, tried_out.get(step['id'], 0))
            if step['status'] == 'blocked':
                step['waiting_for'] = self._waiting_for(states[step['id']])
        return steps

    def _waiting_for(self, record):
        """The titles of the steps a waiting step waits for (its "Waiting for ..." in the window)."""
        from wizard import title, waited_for

        return [title(name) for name in waited_for(record)]

    def step_name(self, name):
        return self.titles.get(name) or step_title(name)

    def _card(self, step, states, ran, plan, tried_out):
        """What a step that did not finish says: what failed, what still works, what you
        can do, whether a retry is safe (failure_card.card), and the log file."""
        import failure_card

        return failure_card.card(
            step['id'],
            states[step['id']],
            states,
            self.step_name,
            needs=(ran or {}).get('needs') or {},
            plan=plan,
            log_path=log_file(),
            tried_out=tried_out,
            optional=step['optional'],
        )

    def _extras(self):
        with self.lock:
            return [
                {
                    'id': e['id'],
                    'title': e['title'],
                    'explanation': e['explanation'],
                    'installs': self._installs(e),
                    'on': explanations.extra_state(self.config, e),
                    'part': dict(explanations.PARTS)[e['part']],
                    'needs': list(e.get('needs', ())),
                    'needs_said': e.get('needs_said', ''),
                    'under': e.get('under', ''),
                    'small': e.get('small', ''),
                    'short_guide': explanations.short_guide_link(e),
                }
                for e in explanations.EXTRAS
            ]

    def _review(self):
        """The page after the switches: what Install will do, and what its button says
        (a server that exists is changed, not installed)."""
        with self.lock:
            again = neko_common.server_exists(self.config)
            return {
                'title': explanations.REVIEW_TITLE_AGAIN if again else explanations.REVIEW_TITLE,
                'button': explanations.APPLY if again else explanations.INSTALL,
                'intro': explanations.REVIEW_INTRO_AGAIN if again else explanations.REVIEW_INTRO,
                'note': explanations.CHOOSE_NOTE_AGAIN if again else explanations.CHOOSE_NOTE,
                # Where the files go first: the one choice on the review that is about the
                # person's own drives, so it comes first rather than below the fold.
                'sections': (
                    [{'title': explanations.STORAGE_HEADING, 'lines': self.storage_lines, 'wide': True}]
                    if self.storage_lines
                    else []
                )
                + [{'title': title, 'lines': lines} for title, lines in explanations.review(self.config)],
            }

    def _installs(self, extra):
        """What an extra installs, as this Linux names the packages (Ubuntu's
        mesa-vulkan-drivers, not Arch's vulkan-intel), and for the TV the graphics driver
        of this PC's own chip (as the TV step picks it), each with what it is for."""
        if self.packages is None:
            self.packages = family_packages()
        names = list(extra['installs'])
        if extra['id'] == 'tv':
            names = [n for n in names if 'vulkan' not in n]
            names[2:2] = self.packages['vulkan']
        rows, seen = [], set()
        for name in names:
            for own in self.packages['names'](name):
                if own not in seen:
                    seen.add(own)
                    rows.append({'name': own, 'explanation': explanations.PACKAGES.get(name, '')})
        return rows

    def _phase(self, finished, steps):
        if finished:
            return 'finished'
        if self.stage in (READINESS, PREPARING):
            return self.stage
        if self.menu:
            return 'running'
        if self.frozen or self.started.is_set() or any(s['status'] != 'pending' for s in steps):
            return 'running'
        if self.stage == 'storage':
            return 'running'  # its questions are asked as a step's are
        return 'choose'

    def _stages(self, phase, finished, asked):
        """The six stages for the indicator at the top (setup_stages), None for a menu of
        its own. `asked`: the question waiting, as setup_progress records it."""
        if self.menu or phase in (READINESS, PREPARING):
            return None
        page = None if (self.frozen or phase != 'choose') and not self._ahead() else self.stage
        now = setup_stages.stage_of(
            page=page,
            form=((asked or {}).get('page') or {}).get('form'),
            step=(asked or {}).get('step'),
            finished=phase == 'finished',
            stopped=bool(finished and finished.get('stopped') is True),
        )
        with self.lock:
            if now:
                self.seen.add(now)
            seen = set(self.seen)
        return setup_stages.stage_rows(now, seen)

    def _ahead(self):
        """The storage page before setup starts (its questions are asked as a step's are)."""
        return self.stage == 'storage' and not self.frozen

    def state(self):
        steps = self._steps()
        finished = last_finished()
        phase = self._phase(finished, steps)
        current = next((s for s in steps if s['status'] == 'running'), None)
        asked = setup_progress.pending_question()
        question = question_shown(asked)
        if phase == 'finished':
            self.delivered.set()
        # Counted as the terminal's summary and the log count them: steps done, out of the
        # steps this PC can have (one not available here counts in neither).
        here = [s for s in steps if s['status'] != 'unavailable']
        if phase == PREPARING:
            self.waits.set()
        # The storage page before setup starts: a page of its own, no steps and no count yet.
        ahead = self.stage == 'storage' and not self.frozen
        if ahead:
            here = []
        session = self.menu or (STORAGE_AHEAD if ahead else None)
        return {
            'version': self.version,
            'linux': self.linux,
            'phase': phase,
            'stage': self.stage,
            'extras': self._extras(),
            'review': self._review() if phase == 'choose' else None,
            'readiness': self.check if phase == READINESS else None,
            'revision': self.revision,
            'steps': steps,
            'groups': setup_stages.grouped(self.groups, steps, (asked or {}).get('step')) if self.groups else [],
            'stages': self._stages(phase, finished, asked),
            'log': log_file(),
            'current': current['id'] if current else None,
            'done': sum(1 for s in here if s['status'] == 'success'),
            'total': len(here),
            'question': question,
            # A menu of its own: its name and the terminal's last lines.
            'session': {'title': session, 'lines': setup_progress.recent_lines(30)} if session else None,
            **finished_fields(finished, self._finish_page(finished)),
        }

    def show(self, stage, storage_lines=()):
        """The page the window shows before setup starts, as the wizard goes through them."""
        with self.lock:
            self.stage = stage
            if stage == 'apps':
                self.seen = set()  # back to the start (Back on the review): the stages after it are to come again
            self.storage_lines = list(storage_lines)
            self.button = None
            # A page shown anew is a new review: its drives may be others (Back, then the
            # storage page again), which the switches' count alone does not show. A window
            # still showing the review from before (a second behind, its tab asleep) must
            # not start setup with it, least of all while the drives are being asked.
            self.revision += 1

    def show_check(self, page):
        """The check of this computer (readiness_page.page): its findings, and its buttons."""
        with self.lock:
            self.check = page
        self.show(READINESS)

    def press_check(self, answer):
        """A button of the check pressed. False for one its page does not have: with something
        that stops setup there is none to go on with."""
        with self.lock:
            offered = [button['answer'] for button in self.check['buttons']] if self.stage == READINESS else []
            if answer not in offered:
                return False
            self.button = answer
            return True

    def press(self, button):
        """Continue (on the first page) or Back (on the review) pressed in the window.
        False once setup has started, or on a page that has no such button."""
        with self.lock:
            if self.frozen or self.stage != BUTTON_STAGE[button]:
                return False
            self.button = button
            return True

    def pressed(self):
        """The button pressed since the wizard last asked, taken once."""
        with self.lock:
            button, self.button = self.button, None
            return button

    def freeze(self):
        """Setup has started (in the terminal or the window): from now on the choices
        are fixed, so a late request from the window cannot change the settings file
        the installer is writing to."""
        with self.lock:
            self.frozen = True

    def _saved(self):
        """The settings file as it is now (what the installer, or you, changed since the
        window opened); the window's copy when there is no file; None when the file is
        there but can't be read (a mistake typed into it): then nothing is written over
        it, or your edits would be lost."""
        if not self.config_path.exists():
            return self.config
        try:
            value = json.loads(settings_path(self.config_path).read_text(encoding='utf-8'))
        except (OSError, ValueError, RuntimeError):
            return None
        return value if isinstance(value, dict) else None

    def choose(self, changes, start=False, reviewed=None):
        """Switch extras on or off, saved to the settings file at once (owner kept):
        only the switches change, on the file as it is now. False once setup has
        started; with start, every extra is saved as it stands (explanations.settle: the
        first page was gone through, so no step asks about one again) and setup starts
        in one step. `reviewed`: the revision of the review the person saw; when the
        choices are no longer those (a switch saved after it, one sent with Start, or
        another page shown since: Back, the drives asked again), the change is saved and setup does not start (CHANGED), so what installs is
        always what the review said."""
        by_id = {e['id']: e for e in explanations.EXTRAS}
        chosen = {k: v for k, v in changes.items() if k in by_id and isinstance(v, bool)}
        with self.lock:
            if self.frozen:
                return False
            stale = start and reviewed is not None and (reviewed != self.revision or bool(chosen))
            if chosen or start:
                config = self._saved()
                if config is None:
                    return UNREADABLE
                save_choices(self.config_path, config, chosen, settle=start and not stale)
                self.config = config
                self.revision += 1 if chosen else 0
            if stale:
                return CHANGED
            if start:
                self.frozen = True
                self.started.set()
        if chosen:
            setup_progress.event('chosen', **chosen)
        return True

    # ----- the requests

    def get(self, route):
        """(status, body, content type) for a GET inside the token's path."""
        if route in ('', INDEX):
            self._make_page_again()  # opened again, or reloaded: answers given since show
            return 200, (FILES / INDEX).read_bytes(), HTML
        if route.startswith('static/') and route[7:] in STATIC:
            name, kind = STATIC[route[7:]]
            return 200, (FILES / name).read_bytes(), kind
        if route == 'api/state':
            return 200, json.dumps(self.state()).encode(), JSON
        return NOT_FOUND

    def post(self, route, body):
        """(status, body, content type) for a POST with its JSON body."""
        if route in ('api/continue', 'api/back'):
            return self._fixed_or_ok(self.press(route[len('api/') :]))
        if route == 'api/start':
            return self._fixed_or_ok(self.start_pressed(body if isinstance(body, dict) else {}))
        if not isinstance(body, dict):
            return NOT_FOUND
        if route == 'api/readiness':
            return 200, json.dumps({'ok': self.press_check(body.get('answer'))}).encode(), JSON
        if route == 'api/choose':
            return self._fixed_or_ok(self.choose(body))
        if route == 'api/login':
            return self.login(body.get('app'))
        if route == 'api/test':
            return self.tried(body.get('test'), body.get('word'))
        if route == 'api/answer':
            return 200, json.dumps({'ok': self.answered(body)}).encode(), JSON
        return NOT_FOUND

    def start_pressed(self, body):
        """Install pressed: the switches pressed in the window that are not saved yet, and
        the review it showed (its number), each only when it is what it should be."""
        choices = body.get('choices')
        reviewed = body.get('reviewed')
        return self.choose(
            choices if isinstance(choices, dict) else {},
            start=True,
            reviewed=reviewed if type(reviewed) is int else None,
        )

    @staticmethod
    def answered(body):
        """The window's answer to the question setup is waiting on: True when it was taken.
        The terminal may have answered first, and then it is not."""
        fields = body.get('fields')
        return bool(
            isinstance(body.get('seq'), int)
            and isinstance(body.get('text'), str)
            and len(body['text']) <= setup_progress.LONGEST_ANSWER
            and setup_progress.answer_from_window(
                body['seq'],
                body['text'],
                skip=body.get('skip') is True,
                fields=fields if isinstance(fields, dict) else None,
                again=body.get('again') is True,
            )
        )

    def login(self, app):
        """A saved login for the window's "Show login" button. Only for an app the question
        waiting offers (its "logins" page, guided_setup.show_logins, or a step of a part), read from the private
        store when asked for and sent to the window's own page alone: the request needs
        this window's cookie, on this PC's loopback. It is never recorded: no event, no
        log, no report."""
        asked = setup_progress.pending_question() or {}
        page = asked.get('page') or {}
        offered = [row.get('id') for row in page.get('apps', [])] if page.get('form') == 'logins' else []
        if page.get('form') == 'part':
            # A step of a part (the phone's): the login its own Show login button names.
            offered = [step.get('login') for step in page.get('steps', []) if step.get('login')]
        # A step's own question (an app's sign-in check): the logins on its page
        # (guided_setup.handoff), so the login is there where it is asked for.
        handoff = page.get('handoff') if isinstance(page.get('handoff'), dict) else {}
        offered += [row.get('id') for row in handoff.get('logins') or [] if isinstance(row, dict)]
        offered = [*offered, *self._finish_offers()[0]]  # the finishing page's cards
        if not isinstance(app, str) or app not in offered:
            return 403, b'{"ok": false, "reason": "No sign-in step is asking for that login now."}', JSON
        try:
            import account_store

            entry = account_store.get(self._saved() or self.config, app)
        except (OSError, RuntimeError, ValueError, KeyError):
            entry = None
        if not entry:
            return 404, b'{"ok": false, "reason": "That login is not saved on this server."}', JSON
        # No QR code of the password: the codes on the page are for the phone's
        # apps and the server's address; the name and the password are shown far apart,
        # for the phone's camera to copy one at a time.
        shown = {'ok': True, 'username': entry['username'], 'password': entry['password']}
        return 200, json.dumps(shown).encode(), JSON

    def _finish_offers(self):
        """(the logins, the tests) the finishing page has a button for, once it is shown."""
        import finish_page

        finished = setup_progress.last('finished')
        return finish_page.offered(finished.get('page') if finished else None)

    def tried(self, test, word):
        """What the person said about a test on the finishing page (it worked, it did not,
        later), kept where the dashboard and the next run read it (finish_states). Only a
        test that page shows, and only one of its three answers."""
        import finish_states

        if not isinstance(test, str) or test not in self._finish_offers()[1]:
            return 403, b'{"ok": false, "reason": "That test is not on this page."}', JSON
        try:
            finish_states.record_test(self._saved() or self.config, test, word)
        except (ValueError, RuntimeError, OSError) as problem:
            return 409, json.dumps({'ok': False, 'reason': str(problem)}).encode(), JSON
        self._make_page_again()
        return 200, b'{"ok": true}', JSON

    def _make_page_again(self):
        """The finishing page made again with the answers given since (answered_page), for
        the "finished" event it belongs to; kept as it was when it cannot be made."""
        if not callable(self.answered_page):
            return
        finished = last_finished()
        page = self.answered_page() if finished else None
        if page:
            with self.lock:
                self.page_now = (finished['seq'], page)

    def _finish_page(self, finished):
        """The finishing page to show: the one made again since, while it belongs to this
        "finished" event, else the one setup made when it finished."""
        with self.lock:
            seq, page = self.page_now
        if not finished:
            return None
        return page if seq == finished['seq'] else finished.get('page')

    @staticmethod
    def _fixed_or_ok(taken):
        if taken is UNREADABLE:
            return 409, json.dumps({'ok': False, 'reason': UNREADABLE_SAID}).encode(), JSON
        if taken is CHANGED:
            return 409, json.dumps({'ok': False, 'reason': CHANGED_SAID}).encode(), JSON
        if taken:
            return 200, b'{"ok": true}', JSON
        return 409, b'{"ok": false, "reason": "Setup has started, so the choices are fixed."}', JSON

    # ----- the server

    def _handler(self):
        window = self

        class Handler(BaseHTTPRequestHandler):
            server_version = 'NekoServerSetup/' + window.version
            timeout = REQUEST_WAIT
            sys_version = ''

            def log_message(self, *args):  # nothing on the terminal, nothing in a log
                pass

            def route(self, listed):
                """The route asked for, after the token; None when it is not one of `listed`."""
                prefix = '/t/' + window.token + '/'
                port = str(window.server.server_address[1])
                # Only this PC's own address: a web page elsewhere can't reach it by a
                # name it points at 127.0.0.1 (DNS rebinding).
                if self.headers.get('Host') not in ('127.0.0.1:' + port, 'localhost:' + port):
                    return None
                if not self.path.startswith(prefix):
                    return None
                route = self.path[len(prefix) :].split('?', 1)[0]
                return route if route in listed else None

            def handle_one_request(self):
                # A window closed in the middle of a reply is not an error to print on
                # the setup terminal (in the middle of a question, say).
                try:
                    super().handle_one_request()
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    self.close_connection = True

            def admitted(self, route):
                def owner():
                    return peer_uid(self.client_address, self.connection.getsockname(), window.tables)

                allowed, given, self.refusal = window.admit(route, self.headers.get('Cookie'), self.command, owner)
                self.given = given
                return allowed

            def reply(self, answer):
                code, body, kind = answer
                self.send_response(code)
                if getattr(self, 'given', None):
                    self.send_header(
                        'Set-Cookie', f'{COOKIE}={self.given}; Path=/t/{window.token}/; HttpOnly; SameSite=Strict'
                    )
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:")
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                route = self.route(GET_ROUTES)
                if route is None:
                    return self.reply(NOT_FOUND)
                self.reply(window.get(route) if self.admitted(route) else self.refusal)

            def do_POST(self):
                route = self.route(POST_ROUTES)
                if route is None:
                    return self.reply(NOT_FOUND)
                # A change comes from this window's own page only: the browser sends the
                # window's cookie to a page on another port of this PC too (the same site
                # for a cookie), so the cookie alone would let such a page press Start.
                # Browsers always send Origin with a POST.
                if not own_origin(self.headers.get_all('Origin'), self.headers.get('Host')):
                    return self.reply(ANOTHER_PAGE)
                if not self.admitted(route):
                    return self.reply(self.refusal)
                body, refusal = json_body(self.headers, self.rfile)
                if refusal is not None:
                    return self.reply(refusal)
                self.reply(window.post(route, body))

        return Handler


def json_body(headers, rfile):
    """(body, None) for a POST's JSON body, or (None, answer) for one too large, of a bad
    length or not JSON (an empty body is {})."""
    try:
        length = int(headers.get('Content-Length') or 0)
    except ValueError:
        return None, (400, b'Bad length', PLAIN)
    if length < 0:
        return None, (400, b'Bad length', PLAIN)
    if length > LARGEST_BODY:
        return None, (413, b'Too large', PLAIN)
    try:
        return json.loads(rfile.read(length) or b'{}'), None
    except ValueError:
        return None, (400, b'Bad JSON', PLAIN)


SCREEN = re.compile(r'current (\d+) x (\d+)')  # xrandr's line for the whole screen


def screen_size(config, run=subprocess.run):
    """(width, height) of the desktop user's screen from xrandr, or None (Wayland without
    xrandr, no desktop, a tool missing): the window is then left where the desktop puts it."""
    xrandr = find_program('xrandr')
    if not xrandr:
        return None
    try:
        result = run(
            guided_setup.desktop_command(config, [xrandr, '--current']),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError):
        return None
    match = SCREEN.search(result.stdout or '')
    return (int(match[1]), int(match[2])) if match and result.returncode == 0 else None


def last_finished():
    """setup_progress's last "finished" event, unless a step the finishing page chose to
    try again runs now (None then, and while setup runs)."""
    finished = setup_progress.last('finished')
    again = setup_progress.last('again')
    if finished and again and again['seq'] > finished['seq']:
        return None
    return finished


def finished_fields(finished, page=None):
    """The window's state fields about the finished run (empty ones while it runs).
    `page`: the finishing page to show (Window._finish_page)."""
    finished = finished or {}
    return {
        'finish': finished.get('lines', []),
        # The kind of each of those lines (setup_progress.lines_as), where setup said them.
        'finish_kinds': finished.get('kinds'),
        # The finishing page (finish_page.py); without one the window shows the lines.
        'finish_page': page,
        'title': finished.get('title') or '',
        'stopped': finished.get('stopped') is True,
        'complete': finished.get('complete') is True,
        # The run's one outcome (wizard.judge): the badge and the label say it.
        'outcome': finished.get('outcome') or None,
    }


def window_size(screen, margin=60):
    """The window's (width, height): taller on a screen that has room for it, never more
    than the screen less a margin above and below, never less than WINDOW. Without the
    screen's size, a height most screens have (768 rows less the desktop's bars)."""
    if not screen:
        return (WINDOW[0], '640')
    height = max(int(WINDOW[1]), min(TALLEST, screen[1] - 2 * margin))
    return (WINDOW[0], str(height))


def window_position(screen, size=WINDOW, margin=60):
    """Where the small window goes: low on the screen, a little in from the left, and
    always wholly on the screen (a laptop's 768 rows are not a monitor's 1080)."""
    width, height = screen
    x = margin if width > int(size[0]) + margin else 0
    y = max(0, height - int(size[1]) - margin)
    return str(x) + ',' + str(y)


def open_window(config, url):
    """Open the page as a small window of the desktop user's browser. False when there is
    no desktop or no browser to open it with (setup goes on in the terminal alone)."""
    browser = next((found for found in (find_program(name) for name in APP_BROWSERS) if found), None)
    screen = screen_size(config) if browser or find_program('firefox') else None
    size = window_size(screen)
    if browser:
        argv = [
            browser,
            '--app=' + url,
            '--window-size=' + ','.join(size),
            '--no-first-run',
            '--no-default-browser-check',
        ]
        if screen:
            argv.append('--window-position=' + window_position(screen, size))
    elif find_program('firefox'):
        argv = [find_program('firefox'), '--new-window', url, '--width', size[0], '--height', size[1]]
    elif find_program('xdg-open'):
        argv = [find_program('xdg-open'), url]
    else:
        return False
    return guided_setup.launch_quietly(config, argv)


# ----- a menu of its own in the window: the recovery menu, the uninstaller


@contextlib.contextmanager
def session(title, config, output=print, opener=None):
    """While this is active, a menu that is not setup (the recovery menu, the uninstaller)
    has the setup window too, when there is a desktop: it shows what the terminal says
    and asks every question the menu asks, and either place answers. Without a desktop,
    or when the window cannot be served or opened, the menu runs in the terminal alone,
    exactly as without it: recovery is used when things are broken, so nothing here may
    stop it. Yields the window, or None."""
    setup_progress.enable()
    window = None
    try:
        window = Window(Path('/nonexistent/no-settings-to-change.json'), config, {}, [], session=title)
        if (opener or open_window)(config, window.url):
            setup_progress.window_shown()
            output('A window opened in your browser with the same questions: answer there or here, as you like.')
        else:
            window.stop()
            window = None
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        window = None
    try:
        if window is None:
            yield None
        else:
            with setup_progress.watching_prompts():
                yield window
    finally:
        if window is not None:
            window.stop()
        setup_progress.disable()


# ----- setup stopped before the wizard

STOPPED_TITLE = 'Setup stopped before it began'
STOP_WAIT = 30  # seconds the window may take to open and show it
NOTHING_TOUCHED = 'Nothing on your drives was changed.'
# The command that runs setup, as the reasons quote it: a command, never reworded or translated.
SETUP_COMMAND = 'install.sh'
AGAIN = f'Once that is fixed, run  sudo bash {SETUP_COMMAND}  again.'


def stop_lines(reason):
    """The stopped window's words: the reason once, and what to do once (the reason
    usually says it already, naming the command: "…then run  sudo bash install.sh  again")."""
    return [reason, '', NOTHING_TOUCHED + ('' if SETUP_COMMAND in reason else ' ' + AGAIN)]


def _settings(path):
    """The settings (who the desktop user is), or {} when there are none yet."""
    try:
        value = json.loads(settings_path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, RuntimeError):
        return {}
    return value if isinstance(value, dict) else {}


def stop_note(value):
    """The file install.sh made for the reason (mktemp: /tmp/tmp.XXXXXXXXXX), checked
    before it is read: only a file of that name, directly in the system's temporary
    folder, and not a link. None for anything else."""
    real = os.path.realpath(str(value))
    if os.path.dirname(real) != os.path.realpath(tempfile.gettempdir()):
        return None
    if not re.fullmatch(r'tmp\.\w{6,32}', os.path.basename(real), re.ASCII) or os.path.islink(str(value)):
        return None
    return Path(real)


def show_stopped(note, settings=ROOT / 'my-config.json', output=print, wait=STOP_WAIT, opener=None):
    """Setup stopped before the wizard (install.sh's package step: a site that could not be
    reached, say). Its reason, the file `note` host.py wrote, is shown in the setup window
    too, on a PC with a desktop: the window otherwise opens only after the packages and
    the build. Served until the window has shown it (its finishing screen then stays on
    screen), at most `wait` seconds. True when the window showed it."""
    note = stop_note(note)
    if note is None:
        return False
    try:
        text = note.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeDecodeError):
        return False
    if not text:
        return False
    config = _settings(settings)
    setup_progress.enable()
    handed = handed_on()
    try:
        window = Window(settings, config, {}, [], handed=handed)
    except OSError:
        setup_progress.disable()
        return False
    try:
        window.freeze()
        setup_progress.event('finished', title=STOPPED_TITLE, lines=stop_lines(text), complete=False, stopped=True)
        if not handed and not (opener or open_window)(config, window.url):
            return False
        output('The setup window shows this too.')
        shown = window.delivered.wait(wait)
        if shown:
            window.delivered.clear()
            window.delivered.wait(2)  # the page's own files (its style, the logo) are fetched too
        return shown
    finally:
        window.stop()
        setup_progress.disable()


def main(argv):
    if len(argv) != 2 or argv[0] != 'stopped':
        print('usage: python3 setup_gui.py stopped <file with the reason>', file=sys.stderr)
        return 2
    show_stopped(argv[1])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
