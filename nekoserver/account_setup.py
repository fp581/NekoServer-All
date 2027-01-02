"""One-time account provisioning over fixed loopback APIs; no runtime worker."""

import base64
import http.cookiejar
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml - only for the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion

import account_store as store
from neko_common import SHARED, app_port, local_opener, occ_json, photo_library, safe_path, without_stop
from qbit_setup import BLOCKED
from status_checks import DOCKER_ANSWERS
from translatable import filled

ARR = {
    app: (version, app_port(app))
    for app, version in (('sonarr', 'v3'), ('radarr', 'v3'), ('lidarr', 'v1'), ('prowlarr', 'v1'))
}
# What Seerr tells anyone: whether it is set up, and whether password sign-in is on. It is
# also Seerr's health page: its /api/v1/status first asks GitHub for releases, and hangs
# while the home internet is down.
SEERR_PUBLIC = '/api/v1/settings/public'
HEALTH = {
    'jellyfin': '/System/Info/Public',
    'navidrome': '/ping',
    'qbittorrent': '/api/v2/app/version',
    'immich': '/api/server/ping',
    'seerr': SEERR_PUBLIC,
    'nextcloud': '/status.php',
    # Bazarr's own "are you there", which needs no sign-in.
    'bazarr': '/api/system/ping',
}
# Navidrome's sign-in, and its list of users (the administrator's).
NAVIDROME_LOGIN = '/auth/login'
NAVIDROME_USERS = '/api/user/'
# A Docker container's id, in its short or full form.
CONTAINER_ID = r'[a-f0-9]{12,64}'


def arr_endpoint(app, path):
    """A path of a media manager's API (Sonarr, Radarr, Lidarr, Prowlarr): /api/<its version><path>."""
    return '/api/' + ARR.get(app, ('v1', 0))[0] + path


# An app's answer to the account step that is not what it asked (HTTPFailure): its error
# code, or no answer that could be read (no reply, or one that is not what the app sends). The login itself is never in the words.
APP_ERROR = 'the app answered with an error (HTTP {code}). Setup never writes a login to a log'
NO_REPLY = 'the app gave no answer setup could read. Setup never writes a login to a log'


class HTTPFailure(RuntimeError):
    """`retry_after`: the answer's Retry-After header, as the app sent it (busy_wait reads it)."""

    def __init__(self, code, retry_after=None):
        self.code = code
        self.retry_after = retry_after
        super().__init__(filled(APP_ERROR, code=code) if code else NO_REPLY)


class Client:
    def __init__(self, app, port=None):
        self.base = f'http://127.0.0.1:{port or store.APPS[app][1]}'
        self.headers = {'Accept': 'application/json', 'Referer': self.base}
        if app == 'jellyfin':
            self.headers['Authorization'] = (
                'MediaBrowser Client="NekoServer", Device="Installer", DeviceId="neko-account-setup", Version="1"'
            )
        self.jar = http.cookiejar.CookieJar()
        self.opener = local_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, endpoint, method='GET', payload=None, form=None, raw=False, headers=None):
        if not endpoint.startswith('/') or endpoint.startswith('//') or '\\' in endpoint:
            raise ValueError("setup refused to send a request to an address that isn't one of the app's own")
        request_headers = {**self.headers, **(headers or {})}
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            request_headers['Content-Type'] = 'application/x-www-form-urlencoded'
        elif payload is not None:
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            request_headers.setdefault('Content-Type', 'application/json')
        else:
            body = None
        request = urllib.request.Request(self.base + endpoint, data=body, headers=request_headers, method=method)
        try:
            with self.opener.open(request, timeout=12) as response:
                data = response.read(1_000_001)
                if len(data) > 1_000_000:
                    raise RuntimeError("the app's answer was larger than setup expects, so it was not read")
                if raw:
                    return data
                return json.loads(data) if data.strip() else {}
        except urllib.error.HTTPError as exc:
            failure = HTTPFailure(exc.code, exc.headers.get('Retry-After'))
            exc.close()
            raise failure from None
        except (OSError, ValueError):
            raise HTTPFailure(0) from None

    def close(self):
        self.jar.clear()
        self.headers.clear()


# What may be passed to docker: a word (a name, a label, a path, an account name with
# Nextcloud's allowed characters) or an option, never a shell construct or a control character.
# A word may hold spaces after its first character ("Mary Smith", a Nextcloud account
# name), and start with any character a Nextcloud name may start with (".alice",
# "_admin", "@home", "'tis") except "-", which would read as an option: Docker gets each
# argument as one, never through a shell.
ARGUMENT = r"--|[A-Za-z0-9/_.@'][A-Za-z0-9 _.@:/=+,'-]*|--?[A-Za-z][A-Za-z0-9-]*(?:=[A-Za-z0-9_./:,-]*)?"


DOCKER_SLOW = 'Docker did not finish in time, as it can on a busy server. Setup changed nothing in the app'


def docker(args, input_text=None, timeout=DOCKER_ANSWERS):
    """Docker's own command line (never a shell). Every argument must be a plain word (a
    name, a path, a label) or an option; anything else is refused before it is passed on."""
    checked = []
    for argument in args:
        if not isinstance(argument, str) or not re.fullmatch(ARGUMENT, argument):
            raise RuntimeError('setup refused to run an account command: a part of it is not a plain word or option')
        checked.append(argument)
    if not checked:
        raise RuntimeError('setup refused to run an empty account command')
    try:
        result = subprocess.run(
            ['docker', '--host', 'unix:///var/run/docker.sock', *checked],
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # Nothing is known of the app or its login: tried again, never typed again.
        raise NotRunning(DOCKER_SLOW) from None
    if result.returncode:
        # Docker did not show a container (slow, or one being recreated): no app was asked
        # anything, so it is said as an app that could not be reached. A command run in an
        # app (Nextcloud's occ, an unknown user, say) that fails is the app's own answer.
        failed = RuntimeError if checked[0] == 'compose' else NotRunning
        raise failed('an account command in Docker failed. Its output is not shown, as it may hold a login')
    return result.stdout + (result.stderr if args and args[0] == 'logs' else '')


def allowed(entry):
    if not entry['allow_create']:
        raise RuntimeError(
            "the app didn't accept the saved username and password, and it already has an account, so setup "
            "doesn't create or reset one. Run  sudo bash install.sh  again and choose c when it asks about this "
            'app, to enter the login the app really has'
        )


def attempt(action):
    try:
        return action()
    except HTTPFailure as exc:
        if exc.code not in (400, 401, 403):
            raise
        return None


def check(condition):
    if not condition:
        raise RuntimeError("setup signed in, but the account isn't the administrator setup expects")


def basic_sign_in(entry):
    """The Authorization header that sends the login of `entry` (HTTP Basic, RFC 7617)."""
    login = f"{entry['username']}:{entry['password']}"
    return 'Basic ' + base64.b64encode(login.encode()).decode()


class NotRunning(RuntimeError):
    """The app is not running at all, or not ready yet: its step did not start it (a
    download that failed, a port another program holds), Docker could not show it running,
    or a media manager has not written its API key yet. Nothing about its
    login is known, and nothing in the browser can finish it: it is tried again once its
    app runs."""


class WaitsForLogin(NotRunning):
    """The app's step needs another app's administrator login (WAITS_FOR), which is not
    verified yet: it is tried again once that login is right."""


# The apps whose step signs in with another app's administrator login.
WAITS_FOR = {'navidrome_listener': 'navidrome', 'seerr': 'jellyfin'}


class NotAnswering(HTTPFailure):
    """The app did not answer in time: it may still be starting. After an update an app
    can take many minutes to update its database first (Jellyfin answers 503 meanwhile,
    Immich does not answer at all), and that says nothing about its login."""

    def __init__(self, code, seconds):
        super().__init__(code)
        self.args = (
            f'it did not answer within {seconds} seconds; it may still be starting (after an update an app '
            'can be busy updating its database for a while)',
        )


def wait(app, client, seconds=60):
    endpoint = HEALTH.get(app, arr_endpoint(app, '/system/status'))
    deadline = time.monotonic() + seconds
    while True:
        try:
            client.call(endpoint, raw=True)
            return
        except HTTPFailure as exc:
            if exc.code in (401, 403):
                return
            if exc.code not in NO_ANSWER and exc.code != SERVER_ERROR:
                raise
            if time.monotonic() >= deadline:
                raise NotAnswering(exc.code, seconds) from None
            time.sleep(min(2, max(0, deadline - time.monotonic())))


def jellyfin(client, entry):
    def login():
        result = client.call(
            '/Users/AuthenticateByName', 'POST', {'Username': entry['username'], 'Pw': entry['password']}
        )
        check(
            result.get('User', {}).get('Name') == entry['username']
            and result.get('User', {}).get('Policy', {}).get('IsAdministrator') is True
            and result.get('AccessToken')
        )
        client.headers['X-Emby-Token'] = result['AccessToken']
        client.headers['Authorization'] = (
            client.headers['Authorization'].split(', Token=')[0] + ', Token="' + result['AccessToken'] + '"'
        )
        return result

    info = client.call('/System/Info/Public')
    result = attempt(login)
    if not result:
        allowed(entry)
        check(info.get('StartupWizardCompleted') is False)
        client.call('/Startup/User')  # Initialize the first user before updating it.
        client.call('/Startup/User', 'POST', {'Name': entry['username'], 'Password': entry['password']})
    if entry['allow_create'] and info.get('StartupWizardCompleted') is False:
        client.call('/Startup/RemoteAccess', 'POST', {'EnableRemoteAccess': False, 'EnableAutomaticPortMapping': False})
        client.call('/Startup/Complete', 'POST')
    login()
    client.call('/Sessions/Logout', 'POST')


def immich(client, entry):
    def login():
        value = client.call('/api/auth/login', 'POST', {'email': entry['username'], 'password': entry['password']})
        check(value.get('isAdmin') is True and value.get('userEmail', '').casefold() == entry['username'].casefold())
        return value

    result = attempt(login)
    if not result:
        allowed(entry)
        check(client.call('/api/server/config').get('isInitialized') is False)
        client.call(
            '/api/auth/admin-sign-up',
            'POST',
            {'email': entry['username'], 'password': entry['password'], 'name': entry['username'].split('@')[0]},
        )
        result = login()
    client.headers['Authorization'] = 'Bearer ' + result['accessToken']
    client.call('/api/auth/logout', 'POST')


def navidrome(client, entry):
    body = {'username': entry['username'], 'password': entry['password']}
    result = attempt(lambda: client.call(NAVIDROME_LOGIN, 'POST', body))
    if not result:
        allowed(entry)
        client.call('/auth/createAdmin', 'POST', body)  # Upstream refuses if any user exists.
        result = client.call(NAVIDROME_LOGIN, 'POST', body)
    check(result.get('username') == entry['username'] and result.get('isAdmin') is True and result.get('token'))
    client.headers['X-ND-Authorization'] = 'Bearer ' + result['token']


def listener(client, entry, administrator, admin_entry):
    navidrome(administrator, admin_entry)
    body = {'username': entry['username'], 'password': entry['password']}
    value = attempt(lambda: client.call(NAVIDROME_LOGIN, 'POST', body))
    made = not value
    if made:
        users = administrator.call(NAVIDROME_USERS)
        check(isinstance(users, list))
        # The listener is NekoServer's own account: made whenever Navidrome lacks it, also
        # on a Navidrome with data (logins switched on later, or restored without them).
        taken = any(user.get('userName') == entry['username'] for user in users)
        if taken:
            allowed(entry)
        check(not taken)
        libraries = administrator.call('/api/library/')
        check(isinstance(libraries, list) and libraries)
        administrator.call(
            NAVIDROME_USERS,
            'POST',
            {'userName': entry['username'], 'name': entry['username'], 'password': entry['password'], 'isAdmin': False},
        )
        value = client.call(NAVIDROME_LOGIN, 'POST', body)
    check(
        value.get('username') == entry['username']
        and value.get('isAdmin') is False
        and value.get('token')
        and value.get('id')
    )
    # Its libraries are given until its login is verified, so a try cut off between
    # making it and giving them (Navidrome busy with its first scan, say) is made good.
    if made or entry['state'] != 'verified':
        libraries = administrator.call('/api/library/')
        check(isinstance(libraries, list) and bool(libraries))
        identity = urllib.parse.quote(str(value['id']), safe='')
        administrator.call(
            NAVIDROME_USERS + identity + '/library/', 'PUT', {'libraryIds': [lib['id'] for lib in libraries]}
        )
    return value


# The app's "Authentication Required" settings (Settings, General, Security) that still ask
# for the login: setup chooses "Enabled"; "Disabled for Local Addresses" is the app's
# other choice, often picked by hand later, and still asks everyone outside the home
# network. Radarr 7 and Sonarr 5 add "Disabled for Localhost": only the container's own
# loopback is let in, and setup comes in through Docker's port mapping, so it is asked
# to sign in too. With "Forms" the password is proved by the sign-in below either way (the
# app sets its cookie only for the right one); with "Basic" the app may let setup in
# whatever it sends, which is looked at first (ARR_LET_IN).
SIGN_IN_REQUIRED = ('enabled', 'disabledforlocaladdresses', 'disabledforlocalhost')
# What an app's check returns when the saved password could not be tried: never "signed
# in" (signs_in), whatever the words the setup log says for it (note_words).
NOT_TRIED_LET_IN = 'not_tried_let_in'  # the app lets this PC in without a password
NOT_TRIED_PASSWORD_OFF = 'not_tried_password_off'  # password sign-in is switched off (Seerr)
NOT_TRIED_TWO_FACTOR = 'not_tried_two_factor'  # two-factor sign-in is on (Nextcloud)
NOT_TRIED = frozenset((NOT_TRIED_LET_IN, NOT_TRIED_PASSWORD_OFF, NOT_TRIED_TWO_FACTOR))
ARR_LET_IN = (
    'login details not tested yet. This app lets computers on your home network in without a password (in the '
    'app: Settings, General, Security, Authentication Required, "Disabled for Local Addresses"), so NekoServer '
    'could not test the saved password. The saved login stays saved. To let NekoServer test it, choose '
    '"Enabled" there.'
)


def page_key(client):
    """The API key on the page the web app loads first: it is there only for a session
    the app let in, and the page sends out to the sign-in page otherwise."""
    try:
        loaded = json.loads(client.call('/initialize.json', raw=True))
    except ValueError:
        return None
    return loaded.get('apiKey') if isinstance(loaded, dict) else None


# Seconds an app gets to close by itself before Docker ends it.
RESTART_GRACE = 30
# Why restart_container could not, as the reason in NOT_VERIFIED (which adds what to run next).
NOT_RESTARTED = (
    '{app} stopped running, so setup could not restart it. Its login page works with the saved login only after a restart. '
    'Run  sudo docker ps -a  to see its state'
)


def restart_container(app):
    """Restart the app's container, not the app inside it. Asked through its own API, Sonarr
    can start a second copy of itself beside the one its container starts: the copy the
    container starts then finds the port taken, stops and is started again, without end."""
    ids = running_containers(app, app)
    if len(ids) != 1:
        raise NotRunning(filled(NOT_RESTARTED, app=store.CATALOG[app][0]))
    docker(['restart', '-t', str(RESTART_GRACE), ids[0]], timeout=RESTART_GRACE + DOCKER_ANSWERS)


def arr(client, entry, config, app):
    """The media manager's login, made when it has none. Returns NOT_TRIED_LET_IN when the
    saved password could not be tried, or None."""
    key_file = safe_path(Path(config['data_mount']) / 'appdata' / app / 'config.xml')
    try:
        key = ET.parse(key_file).findtext('ApiKey')  # nosec B314  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse - the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
    except (OSError, ET.ParseError):
        raise NotRunning('Media manager API key is not ready') from None
    check(isinstance(key, str) and bool(key.strip()))
    client.headers['X-Api-Key'] = key
    endpoint = arr_endpoint(app, '/config/host')
    current = client.call(endpoint)
    check(isinstance(current, dict) and 'authenticationMethod' in current and 'username' in current)
    if not current.get('username') and not current.get('password'):
        allowed(entry)
        current.update(
            authenticationMethod='forms',
            authenticationRequired='enabled',
            username=entry['username'],
            password=entry['password'],
            passwordConfirmation=entry['password'],
        )
        client.call(endpoint, 'PUT', current)
        # The app saves the new sign-in settings at once but applies them only after a
        # restart (its settings page says "restart required"): until then there is no
        # sign-in page, and the password check below would find no session. Restart it and
        # wait for it to answer again.
        restart_container(app)
        wait(app, client, seconds=180)
    else:
        check(current.get('username') == entry['username'])
    verified = client.call(endpoint)
    # "Basic (Browser Popup)" is the app's other sign-in, chosen in its own first-run box.
    method = str(verified.get('authenticationMethod', '')).lower()
    check(
        verified.get('username') == entry['username']
        and method in ('forms', 'basic')
        and str(verified.get('authenticationRequired', '')).lower() in SIGN_IN_REQUIRED
    )
    return arr_password_proved(client, entry, method, key)


def arr_password_proved(client, entry, method, key):
    """The media manager's password tried in a session of its own, signed in the way
    the app asks for (`method`). Returns NOT_TRIED_LET_IN when the app lets this computer
    in without a password, or None."""
    # API-key success is not proof of the selected login password. Use a fresh
    # session without the API key and verify an authenticated page.
    client.headers.pop('X-Api-Key', None)
    client.jar.clear()
    if method == 'basic':
        try:
            if page_key(client) == key:  # asked with no password at all
                return NOT_TRIED_LET_IN
        except HTTPFailure:
            pass  # 401: the app asks for the password
        client.headers['Authorization'] = basic_sign_in(entry)
    else:
        try:
            client.call(
                '/login',
                'POST',
                form={'username': entry['username'], 'password': entry['password'], 'rememberMe': 'false'},
                raw=True,
            )
        except HTTPFailure as exc:
            if exc.code != 302 or not client.jar:
                raise
        check(any(cookie.name.endswith('Auth') or 'Auth' in cookie.name for cookie in client.jar))
    # The API itself wants the key even with a session (401 without it, since Sonarr
    # v4), so the session is proved on the page the web app loads first.
    check(page_key(client) == key)
    return None


# Bazarr's sign-in setting ("auth" in its settings): none, the browser's own box ("basic")
# or its sign-in page ("form"), which setup chooses as it does in Sonarr.
BAZARR_NO_SIGN_IN = (None, '', 'None')
BAZARR_SIGN_INS = ('form', 'basic')
BAZARR_LOGIN = '/api/system/account'
BAZARR_LET_IN = (
    'login details not tested yet. Bazarr lets this server in without a password, so NekoServer could not test '
    'the saved password. The saved login stays saved. To let NekoServer test it, choose Form under '
    'Authentication in Bazarr (Settings, General, Security).'
)


def bazarr_sign_in(settings):
    """(how Bazarr asks to sign in, its user name) from its settings, as its API gives them."""
    auth = settings.get('auth') if isinstance(settings, dict) else None
    check(isinstance(auth, dict) and 'type' in auth)
    return auth.get('type'), auth.get('username') or ''


def bazarr(client, entry, config):
    """Bazarr's login, made when it has none: its sign-in page, as in Sonarr. Bazarr keeps
    only a hash of the password. Returns NOT_TRIED_LET_IN when the saved password could not
    be tried, or None."""
    import bazarr_setup

    try:
        key = bazarr_setup.bazarr_key(config['data_mount'])
    except RuntimeError as exc:
        raise NotRunning(str(exc)) from None
    client.headers['X-API-KEY'] = key
    method, username = bazarr_sign_in(client.call(bazarr_setup.SETTINGS_API))
    if method in BAZARR_NO_SIGN_IN and not username:
        allowed(entry)
        form = [
            ('settings-auth-type', 'form'),
            ('settings-auth-username', entry['username']),
            ('settings-auth-password', entry['password']),
        ]
        client.call(bazarr_setup.SETTINGS_API, 'POST', form=form, raw=True)
    else:
        check(username == entry['username'])
    method, username = bazarr_sign_in(client.call(bazarr_setup.SETTINGS_API))
    check(username == entry['username'] and method in BAZARR_SIGN_INS)
    return bazarr_password_proved(client, entry, method, key)


def bazarr_page_key(client):
    """Whether Bazarr's own page carries its API key: Bazarr puts it there only for a
    browser it let in (bazarr/app/ui.py). Assumption, checked by the real-apps run."""
    try:
        page = client.call('/', raw=True)
    except HTTPFailure:
        return None  # 401: it asks for the password first
    found = re.search(rb'"apiKey":\s*"([0-9a-f]{32})"', page)
    return found.group(1).decode() if found else None


def bazarr_password_proved(client, entry, method, key):
    """Bazarr's password tried in a session of its own, the way Bazarr asks for it.
    Returns NOT_TRIED_LET_IN when Bazarr lets this server in without one, or None.
    Assumption, checked by the real-apps run: the sign-in page posts action, username and
    password to /api/system/account and gets 204 with a session cookie."""
    client.headers.pop('X-API-KEY', None)
    client.jar.clear()
    if bazarr_page_key(client) == key:  # asked with no password at all
        return NOT_TRIED_LET_IN
    if method == 'basic':
        client.headers['Authorization'] = basic_sign_in(entry)
    else:
        form = {'action': 'login', 'username': entry['username'], 'password': entry['password']}
        client.call(BAZARR_LOGIN, 'POST', form=form, raw=True)
        check(bool(client.jar))
    check(bazarr_page_key(client) == key)
    return None


QBITTORRENT_LET_IN = (
    'login details not tested yet. qBittorrent lets some computers in without a password (in qBittorrent: Tools, '
    'Options, Web UI, "Bypass authentication for clients ..."), so NekoServer could not test the saved '
    'password. The saved login stays saved. To let NekoServer test it, untick those boxes.'
)


def qbittorrent(client, entry):
    """qBittorrent's Web UI login. Returns NOT_TRIED_LET_IN when the saved password could
    not be tried, or None."""
    made = False

    def login(username, password):
        try:
            reply = client.call(
                '/api/v2/auth/login', 'POST', form={'username': username, 'password': password}, raw=True
            )
        except HTTPFailure as exc:
            # 403: qBittorrent has blocked this PC for a while after too many wrong
            # passwords (typed in the browser, which comes in from the same address). It
            # tried no login, so the saved one keeps its state.
            if exc.code == 403:
                raise NotRunning(BLOCKED) from None
            raise
        # qBittorrent 4 answers a good login with "Ok." and a cookie named SID;
        # qBittorrent 5 with an empty 204 and QBT_SID_<port>. A wrong login is
        # "Fails." (or 401). The session cookie is the proof.
        if reply.strip() not in (b'Ok.', b'') or not any(
            cookie.name == 'SID' or cookie.name.startswith('QBT_SID') for cookie in client.jar
        ):
            return None
        return True

    if not attempt(lambda: login(entry['username'], entry['password'])):
        allowed(entry)
        ids = docker(
            [
                'ps',
                '-q',
                '--filter',
                'label=com.docker.compose.project=neko-qbittorrent',
                '--filter',
                'label=com.docker.compose.service=qbittorrent',
            ]
        ).split()
        check(len(ids) == 1 and re.fullmatch(CONTAINER_ID, ids[0]))
        logs = docker(['logs', '--tail', '200', ids[0]])
        matches = re.findall(r'temporary password is provided for this session:\s*(\S+)', logs)
        check(bool(matches))
        check(login('admin', matches[-1]))
        preferences = client.call('/api/v2/app/preferences')
        check(preferences.get('web_ui_username', 'admin') == 'admin')
        client.call(
            '/api/v2/app/setPreferences',
            'POST',
            form={
                'json': json.dumps(
                    {
                        'web_ui_username': entry['username'],
                        'web_ui_password': entry['password'],
                        'bypass_local_auth': False,
                        'bypass_auth_subnet_whitelist_enabled': False,
                    }
                )
            },
            raw=True,
        )
        client.call('/api/v2/auth/logout', 'POST', form={}, raw=True)
        client.jar.clear()
        check(login(entry['username'], entry['password']))
        made = True
    preferences = client.call('/api/v2/app/preferences')
    check(preferences.get('web_ui_username') == entry['username'])
    # A computer qBittorrent lets in without a password (this one, or one in a network
    # ticked there: people tick Docker's for their apps) is given a session whatever
    # password it sends, so the one above proved nothing. Setup switches both off when
    # it makes the login; switched on again later, they are the person's choice.
    let_in = (
        preferences.get('bypass_local_auth') is not False
        or preferences.get('bypass_auth_subnet_whitelist_enabled') is not False
    )
    client.call('/api/v2/auth/logout', 'POST', form={}, raw=True)
    if let_in:
        check(not made)
        return NOT_TRIED_LET_IN
    return None


def seerr_signed_in_as(client, result, entry):
    """The signed-in session must be Seerr's first user with the saved email. Seerr 3.5
    answers a sign-in with little more than the id; the signed-in user's own page
    (/auth/me) still carries the email, so that is what is checked."""
    check(result.get('id') == 1)
    me = client.call('/api/v1/auth/me')
    check(me.get('id') == 1 and me.get('email', '').casefold() == entry['username'].casefold())


SEERR_PASSWORD_OFF = (
    'login details not tested yet. Password sign-in is switched off in Seerr (Settings, Users, "Enable Local '
    'Sign-In"), so Seerr takes no password and NekoServer could not test the saved one. The saved login stays '
    'saved. To let NekoServer test it, switch that setting on again.'
)


def seerr(client, entry, jellyfin_entry):
    """Seerr's first user, signed in with the saved email and password. Returns
    NOT_TRIED_PASSWORD_OFF when the saved password could not be tried, or None."""
    login_body = {'email': entry['username'], 'password': entry['password']}
    try:
        result = attempt(lambda: client.call('/api/v1/auth/local', 'POST', login_body))
    except HTTPFailure as exc:
        # Seerr answers every password with HTTP 500 ("Password sign-in is disabled")
        # once "Enable Local Sign-In" is off, which people do to have their users sign in
        # with Jellyfin only. That is not a wrong password: it can't be tried. (A Seerr
        # setup is still to make has it on: Seerr starts with it on.)
        if exc.code != 500 or client.call(SEERR_PUBLIC).get('localLogin') is not False:
            raise
        check(not entry['allow_create'])
        return NOT_TRIED_PASSWORD_OFF
    if not result:
        allowed(entry)
        # Seerr may be initialized already: its own first-run page, finished by hand, signs
        # in with Jellyfin and leaves user 1 without a password. The checks below still
        # prove user 1 has the saved email and no password before one is set.
        if jellyfin_entry is None:  # Jellyfin slow or refused: Seerr's login is tried again after it
            raise WaitsForLogin("Seerr's login waits until Jellyfin's administrator login is checked")
        sign_in = {
            'username': jellyfin_entry['username'],
            'password': jellyfin_entry['password'],
            'email': entry['username'],
        }
        where = {'hostname': 'jellyfin', 'port': app_port('jellyfin'), 'useSsl': False, 'urlBase': '', 'serverType': 2}
        try:
            result = client.call('/api/v1/auth/jellyfin', 'POST', {**sign_in, **where})
        except HTTPFailure as exc:
            # Once Seerr is linked to Jellyfin (an earlier run got this far), it refuses
            # the address again ("Jellyfin hostname already configured", HTTP 500); the
            # Jellyfin login alone signs that user in.
            if exc.code != 500:
                raise
            result = client.call('/api/v1/auth/jellyfin', 'POST', sign_in)
        seerr_signed_in_as(client, result, entry)
        # A partially completed managed setup may already have set the password.
        # Never overwrite a password that does not authenticate with saved choices.
        check(client.call('/api/v1/user/1/settings/password').get('hasPassword') is False)
        client.call('/api/v1/user/1/settings/password', 'POST', {'newPassword': entry['password']})
        client.call('/api/v1/auth/logout', 'POST')
        client.jar.clear()
        result = client.call('/api/v1/auth/local', 'POST', login_body)
    seerr_signed_in_as(client, result, entry)
    if entry['allow_create'] and client.call(SEERR_PUBLIC).get('initialized') is False:
        client.call('/api/v1/settings/initialize', 'POST')
    check(client.call(SEERR_PUBLIC).get('initialized') is True)
    client.call('/api/v1/auth/logout', 'POST')


def nextcloud_occ(config, *args):
    """Nextcloud's own command line (occ) inside its container, as its web user."""
    manifest = safe_path(Path(config['data_mount']) / 'compose/nextcloud/compose.yaml')
    env = safe_path(manifest.parent / '.env')
    return docker(
        [
            'compose',
            '-p',
            'neko-nextcloud',
            '-f',
            str(manifest),
            '--env-file',
            str(env),
            'exec',
            '-T',
            '--user',
            'www-data',
            'nextcloud',
            'php',
            'occ',
            *args,
        ]
    )


def nextcloud_two_factor(config, username, groups=()):
    """Whether Nextcloud asks this user for a second sign-in step: turned on for the
    user, or required of them by the administrator. Required "for everyone" counts; one
    required only for some groups, or for all but some, counts only when this user is
    covered (`groups`: the user's groups, from user:info)."""
    state = nextcloud_occ(config, 'twofactorauth:state', '--', username)
    if 'is enabled for user' in state:
        return True
    enforced = nextcloud_occ(config, 'twofactorauth:enforce')
    if 'is enforced' not in enforced or 'not enforced' in enforced:
        return False
    if 'is enforced for all users' in enforced and 'except members of' not in enforced:
        return True
    try:
        listed = nextcloud_occ(config, 'config:list', 'system', '--output=json')
    except RuntimeError:  # can't be told: the refused password counts as wrong
        return False
    return two_factor_required_of(listed, groups)


def two_factor_required_of(listed, groups):
    """Nextcloud's own rule for enforced two-factor sign-in (MandatoryTwoFactor::isEnforcedFor),
    from its settings (`occ config:list system --output=json`): with groups named, only
    their members; otherwise everyone but the members of the excluded groups. False when
    the settings can't be read: a refused password is then a wrong password."""
    try:
        system = occ_json(listed)['system']
        named, excluded = (
            system.get('twofactor_enforced_groups') or [],
            system.get('twofactor_enforced_excluded_groups') or [],
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    if not isinstance(named, list) or not isinstance(excluded, list) or str(system.get('twofactor_enforced')) != 'true':
        return False
    if named:
        return any(group in groups for group in named)
    return not any(group in groups for group in excluded)


NEXTCLOUD_TWO_FACTOR = (
    'administrator found, password not tested yet. Two-factor sign-in is on, so Nextcloud takes only an app password '
    'from a program like NekoServer, not the saved one. The saved login stays saved, and two-factor sign-in can '
    'stay on.'
)


def nextcloud(client, entry, config):
    """The administrator, from Nextcloud's own user list (occ), then the saved password
    over WebDAV. With two-factor sign-in on, Nextcloud refuses every plain password
    there (HTTP 401) and only takes an app password, so the occ check is the answer and
    the step is not stuck for ever. Returns NOT_TRIED_TWO_FACTOR when the saved password
    could not be tried, or None."""
    status = client.call('/status.php')
    check(status.get('installed') is True and status.get('maintenance') is False and not status.get('needsDbUpgrade'))
    info = occ_json(nextcloud_occ(config, 'user:info', '--output=json', '--', entry['username']))
    check(isinstance(info, dict) and info.get('enabled') is True and 'admin' in info.get('groups', []))
    path = '/remote.php/dav/files/' + urllib.parse.quote(entry['username'], safe='') + '/'
    try:
        client.call(
            path,
            'PROPFIND',
            b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>',
            raw=True,
            headers={'Authorization': basic_sign_in(entry), 'Content-Type': 'application/xml', 'Depth': '0'},
        )
    except HTTPFailure as exc:
        if exc.code != 401 or not nextcloud_two_factor(config, entry['username'], info.get('groups', [])):
            raise
        return NOT_TRIED_TWO_FACTOR
    return None


# Held back while an update is checked (maintenance.rs `quarantined`): published on a
# port Docker picks, on this computer only, until the update is committed.
QUARANTINED = ('immich', 'nextcloud')


VPN = SHARED['compose']['vpn']


def door(project, value):
    """The container that publishes the app's page (`value`: `docker inspect` of the app's
    own). qBittorrent behind the download VPN runs in the VPN container's network
    ("container:<id>"), which publishes its page: that one, checked to be this project's
    own VPN container, running."""
    mode = str(value.get('HostConfig', {}).get('NetworkMode', ''))
    if project != VPN['app'] or not mode.startswith('container:'):
        return value
    vpn = mode.split(':', 1)[1]
    check(re.fullmatch(CONTAINER_ID, vpn))
    found = json.loads(docker(['inspect', vpn]))
    check(isinstance(found, list) and len(found) == 1)
    if found[0].get('State', {}).get('Running') is not True:
        # Restarting: qBittorrent cannot be reached now, which says nothing about its login.
        raise NotRunning('qBittorrent cannot be reached: the download VPN it runs behind is not running')
    labels = found[0].get('Config', {}).get('Labels', {})
    check(
        labels.get('com.docker.compose.project') == 'neko-' + project
        and labels.get('com.docker.compose.service') == VPN['service']
    )
    return found[0]


def running_containers(project, service):
    """The ids of this service's running containers."""
    return docker(
        [
            'ps',
            '-q',
            '--filter',
            'label=com.docker.compose.project=neko-' + project,
            '--filter',
            'label=com.docker.compose.service=' + service,
        ]
    ).split()


def given_port(value, port):
    """The port Docker picked for a held-back container's page (`value`: its `docker
    inspect`; `port`: the page's port inside it), checked to be on 127.0.0.1 only."""
    given = (value.get('NetworkSettings', {}).get('Ports') or {}).get(str(port) + '/tcp')
    check(
        isinstance(given, list)
        and len(given) == 1
        and given[0].get('HostIp') == '127.0.0.1'
        and re.fullmatch(r'[1-9]\d{3,4}', str(given[0].get('HostPort', '')))
        and 1024 <= int(given[0]['HostPort']) <= 65535
    )
    return int(given[0]['HostPort'])


def verify_project(config, app, quarantined=False):
    """Prove the local port belongs to this managed app before sending a secret; returns
    that port. Normally the app's own fixed port. With `quarantined` (the weekly update's
    login check), Immich and Nextcloud may instead be the update's held-back container,
    published on a port Docker picked: the same identity checks, and that port, read from
    Docker, on 127.0.0.1 only."""
    project = 'navidrome' if app == 'navidrome_listener' else app
    service = 'immich-server' if project == 'immich' else project
    root = Path(config['data_mount'])
    manifest = safe_path(root / 'compose' / project / 'compose.yaml')
    stopped = NotRunning(f'{store.CATALOG[project][0]} is not running: the step that starts it did not finish')
    if not manifest.is_file():
        raise stopped  # its step stopped before it was set up at all (Immich's release not found, say)
    ids = running_containers(project, service)
    if not ids:
        # Said as what it is (the app never started), not as "identity check did not
        # match", which would send a beginner to sign in to an app that is not there.
        raise stopped
    check(len(ids) == 1 and re.fullmatch(CONTAINER_ID, ids[0]))
    values = json.loads(docker(['inspect', ids[0]]))
    check(isinstance(values, list) and len(values) == 1)
    value = values[0]
    if value.get('State', {}).get('Running') is not True:
        raise stopped  # restarting: nothing can be asked of it now
    labels = value.get('Config', {}).get('Labels', {})
    check(
        labels.get('com.docker.compose.project') == 'neko-' + project
        and labels.get('com.docker.compose.service') == service
    )
    expected = (
        photo_library(config)
        if project == 'immich'
        else root / {'nextcloud': 'appdata/nextcloud/html'}.get(project, 'appdata/' + project)
    )
    check(any(m.get('Type') == 'bind' and m.get('Source') == str(expected) for m in value.get('Mounts', [])))
    bindings = door(project, value).get('HostConfig', {}).get('PortBindings', {})
    port = 80 if project == 'nextcloud' else store.APPS[project][1]
    ports = bindings.get(str(port) + '/tcp')
    check(isinstance(ports, list) and len(ports) == 1 and ports[0].get('HostIp') == '127.0.0.1')
    if ports[0].get('HostPort') == str(store.APPS[project][1]):
        return store.APPS[project][1]
    # Held back: asked for any port ("0" or none), and the one Docker gave it.
    check(quarantined and project in QUARANTINED and ports[0].get('HostPort') in ('0', '', None))
    return given_port(value, port)


def signs_in(config, app, client_factory=Client, seconds=60):
    """Whether `app` takes its saved login now, for the weekly update (before and after it
    installs a new version). Read-only: with `allow_create` off the app checks below never
    make or change an account, and nothing is written to the saved logins. Returns None
    when there is no saved login to try, or it could not be tried (Nextcloud with
    two-factor sign-in on, Seerr with password sign-in off, qBittorrent letting this PC
    in without one); raises with the reason
    (never a password) when the app refuses it. `seconds`: how long to wait for the app
    to answer (a short look before "Continue unfinished setup" waits only a few)."""
    entry = store.get(config, app)
    if not entry:
        return None
    entry = {**entry, 'allow_create': False}
    # The port is the one proved to be the app's (the held-back one during an update).
    client = client_factory(app, verify_project(config, app, quarantined=True))
    try:
        wait(app, client, seconds)
        if app in ARR:
            note = arr(client, entry, config, app)
        elif app == 'bazarr':
            note = bazarr(client, entry, config)
        elif app == 'seerr':
            note = seerr(client, entry, None)
        elif app == 'nextcloud':
            note = nextcloud(client, entry, config)
        else:
            note = {'jellyfin': jellyfin, 'immich': immich, 'navidrome': navidrome, 'qbittorrent': qbittorrent}[app](
                client, entry
            )
        # The saved password not tried (let in without one, password sign-in off,
        # two-factor on): that is "not known", never "signed in".
        return None if note in NOT_TRIED else True
    finally:
        client.close()


def what_to_do(app, entry, answered=True):
    """What to do about an app that did not take its saved login, in plain words. An app
    that did not answer at all (`answered` false) has not refused anything: it is tried
    again, never re-typed."""
    name = store.APPS[app][0]
    if not answered:
        return filled(ONCE_IT_ANSWERS, app=name)
    if store.listed_login(app, entry):
        return filled(IN_RESTORED_LIST, app=name)
    if store.restored(entry):
        return filled(OLD_LOGIN, app=name)
    if not entry.get('allow_create'):
        return filled(OWN_ACCOUNT, app=name)
    # Setup was to make the account. Files in the app's folder do not show it has one:
    # every app writes its own files as soon as it starts once.
    return filled(MAKE_IT_AGAIN, app=name)


# What to do about a saved login an app did not take (what_to_do).
ONCE_IT_ANSWERS = 'Run  sudo bash install.sh  again once {app} answers: setup then tries its saved login again.'
# One the list of app passwords restored from a backup has a login for (account_store.listed_login).
IN_RESTORED_LIST = (
    'The list of app passwords you restored has a login for {app}, so you do not need to type it: choose c when '
    'setup asks about {app}, now or when you run  sudo bash install.sh  again. Setup then uses the login from that '
    'list.'
)
# One setup brought back from its backup (account_store.mark_restored).
OLD_LOGIN = (
    'It needs the login it had before: run  sudo bash install.sh  again, choose c when it asks about {app}, and type '
    'that login. The list of app passwords in a backup has it: sudo bash install.sh --recover, "The list of app '
    'passwords".'
)
CAME_BACK = (
    'setup brought it back from its backup with the accounts it had then, and could not sign in with the saved login. '
    'Setup changed nothing in those accounts'
)
OWN_ACCOUNT = (
    '{app} has an account of its own: run  sudo bash install.sh  again, choose c when it asks about {app}, and '
    'type the login {app} has now (the list of app passwords in a backup has it: sudo bash install.sh --recover, '
    '"The list of app passwords").'
)
MAKE_IT_AGAIN = (
    'Run  sudo bash install.sh  again and press Enter when it asks about {app}: setup tries to create its account '
    'again. Choose c instead only if {app} already had an account (its settings were kept from before) or you '
    'created one yourself in its page, and type that login.'
)


ODD_ANSWER = 'the app answered in a form setup does not know'
# No reply at all (0: nothing came in time, or the connection was refused), or the reply
# of something in front of an app that is not ready (502, 503).
NO_ANSWER = (0, 502, 503)
# The app's own error. While its health page gives it, the app is not ready yet (wait).
# Once that page answers, a 500 in the step is tried again (the app may only be busy for a
# moment); a 500 on every try is an app that is broken, not a login that is wrong.
SERVER_ERROR = 500
STOPPED_ANSWERING = (
    'it stopped answering half way through (it may be starting again, or this server or its drive is very busy). '
    'Setup changed nothing'
)
SERVER_ERROR_SAID = (
    'it is running, but answers with a server error (HTTP 500) on every try. Setup changed nothing. The app '
    'itself may be broken (an update that could not update its database, say): its own log says why'
)


def running(config, app):
    """The app's container runs (whether or not it is the right one: verify_project's
    other checks say that). False only when it is not running at all."""
    try:
        verify_project(config, app)
    except NotRunning:
        return False
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return True


def provision(config, apps, output=print, client_factory=Client, failures=None):
    """The apps whose login is still not verified. `failures`, when given, gets each
    checked app's error by name (finish_pending reads it)."""
    pending = []
    for app in apps:
        entry = store.get(config, app)
        if not entry:
            pending.append(app)
            continue
        output(filled(CHECKING, app=store.APPS[app][0]))
        exc = check_with_tries(config, app, entry, output, client_factory, pending)
        if exc is not None and failures is not None:
            failures[app] = exc
    return pending


# The setup log's lines while an app's login is checked (provision, check_with_tries).
CHECKING = '{app}: checking its login'
SERVER_ERROR_AGAIN = '{app}: it answered with a server error. Waiting for it, then trying again.'
BUSY_AGAIN = '{app}: the app is busy. Setup waits {seconds} seconds, then tries again.'
STOPPED_AGAIN = '{app}: it stopped answering half way through. Waiting for it, then trying again.'


def check_with_tries(config, app, entry, output, client_factory, pending):
    """One app's account step, tried up to TRIES times; one that still fails is added to
    `pending` and said (not_verified), and its error is returned (None once verified)."""
    server_errors = 0
    for attempt in range(1, TRIES + 1):
        exc = one_check(config, app, entry, output, client_factory, restarting=attempt > 1)
        if exc is None:
            return
        server_errors += server_error(exc)
        if attempt < TRIES and worth_another_try(app, exc, output):
            continue
        not_verified(config, app, entry, exc, output, pending, broken=server_errors == TRIES)
        return exc


def worth_another_try(app, exc, output):
    """Whether an app's step that failed with `exc` is tried once more, which is said. An app
    that asked for a pause (busy) gets it here first."""
    name = store.APPS[app][0]
    if busy(exc):
        seconds = busy_wait(exc)
        output(filled(BUSY_AGAIN, app=name, seconds=seconds))
        time.sleep(seconds)
        return True
    if not (stopped_answering(exc) or server_error(exc)):
        return False
    # The app answered, then stopped part-way (it restarted: an upgrade or a plugin's
    # settings can restart it) or gave its own error (it may only be busy). The step
    # changed nothing, so it is waited for and tried once more.
    output(filled(SERVER_ERROR_AGAIN if server_error(exc) else STOPPED_AGAIN, app=name))
    return True


# How many times one app's step is tried when the app stops answering part-way through,
# answers it with its own server error, or is busy. (Navidrome counts the sign-ins of the
# 20 seconds before too, so one pause may not be enough; two always are.)
TRIES = 3

# "Too many requests": the app limits how often it is asked, whoever asks. Navidrome takes
# 5 sign-ins in 20 seconds from one address, and checking its two logins takes 3.
TOO_MANY_REQUESTS = 429
# The pause in seconds when the app names none (Navidrome's window), and the longest one.
BUSY_WAIT = 20
LONGEST_BUSY_WAIT = 60


def busy(exc):
    """The app took no more requests for now: it did not look at the login."""
    return isinstance(exc, HTTPFailure) and exc.code == TOO_MANY_REQUESTS


def busy_wait(exc):
    """The seconds a busy app asked to wait (Retry-After, when it is a number), within
    LONGEST_BUSY_WAIT; else BUSY_WAIT."""
    asked = str(exc.retry_after or '').strip()
    if not re.fullmatch(r'\d{1,9}', asked, re.ASCII):
        return BUSY_WAIT
    return min(max(int(asked), 1), LONGEST_BUSY_WAIT)


def stopped_answering(exc):
    """The app gave no answer, or its "not ready" (502, 503), in the middle of its step."""
    return isinstance(exc, HTTPFailure) and exc.code in NO_ANSWER and not isinstance(exc, NotAnswering)


def server_error(exc):
    """The app, its health page answering, gave its own error (500) in the middle of its step."""
    return isinstance(exc, HTTPFailure) and exc.code == SERVER_ERROR and not isinstance(exc, NotAnswering)


# How often a restarting app's container is looked for again.
RESTART_LOOK = 3


def running_again(config, app, seconds):
    """For a try after the app stopped answering part-way (it restarts): Docker can say for
    a moment that its container is not running. Waits, at most `seconds`, until
    verify_project finds it again; still not running then, its NotRunning is raised."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return verify_project(config, app)
        except NotRunning:
            if time.monotonic() >= deadline:
                raise
            time.sleep(RESTART_LOOK)


def one_check(config, app, entry, output, client_factory, restarting=False):
    """One try of an app's account step: None when it is verified, else what went wrong.
    `restarting`: a try after the app stopped answering part-way, or gave a server error,
    so a container not running is waited for (running_again); on a first try it is said at
    once."""
    client = client_factory('navidrome' if app == 'navidrome_listener' else app)
    opened = []  # other clients the step opens, closed with this one
    seconds = config.get('accounts', {}).get('wait_seconds', 180)
    try:
        if restarting:
            running_again(config, app, seconds)
        else:
            verify_project(config, app)
        wait('navidrome' if app == 'navidrome_listener' else app, client, seconds)
        # A login still being made is marked as started; a verified one keeps its state
        # while it is checked, so a check cut off part-way never unverifies it.
        if entry['state'] != 'verified':
            store.update(config, app, state='started')
        note = account_step(config, app, client, entry, client_factory, opened)
        store.update(config, app, state='verified', allow_create=False)
        if store.restored(entry):
            store.update(config, app, restored=False)
        output(filled('{app}: {note}', app=store.APPS[app][0], note=note_words(app, note)))
        return None
    except (
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ) as exc:
        return exc
    finally:
        client.close()
        for other in opened:
            other.close()


def note_words(app, note):
    """What the setup log says after an app's name once its check went well: LOGIN_VERIFIED,
    or why its saved password could not be tried (`note`, a NOT_TRIED code)."""
    if note == NOT_TRIED_LET_IN:
        return {'qbittorrent': QBITTORRENT_LET_IN, 'bazarr': BAZARR_LET_IN}.get(app, ARR_LET_IN)
    return {NOT_TRIED_PASSWORD_OFF: SEERR_PASSWORD_OFF, NOT_TRIED_TWO_FACTOR: NEXTCLOUD_TWO_FACTOR}.get(
        note, LOGIN_VERIFIED
    )


LOGIN_VERIFIED = 'login details verified'


def account_step(config, app, client, entry, client_factory, opened):
    """The app's own account step, with its client: a NOT_TRIED code when it went well
    but its saved password could not be tried, else None ("verified"). A client it opens besides is added to `opened`."""
    if app in ARR:
        return arr(client, entry, config, app)
    if app == 'bazarr':
        return bazarr(client, entry, config)
    if app == 'navidrome_listener':
        admin = store.get(config, 'navidrome', verified=True)
        if admin is None:  # Navidrome slow or refused: the listener's login is tried again after it
            raise WaitsForLogin("the music listener's login waits until Navidrome's administrator login is checked")
        extra = client_factory('navidrome')
        opened.append(extra)
        listener(client, entry, extra, admin)
        import music_client

        try:
            music_client.save(config, music_client.credential(entry['username'], entry['password']))
        except RuntimeError as exc:
            # Navidrome has just taken this login (listener): a slow or busy answer to the
            # music check refused nothing, so it is said and tried again as no answer.
            raise HTTPFailure(0) from exc
        return None
    if app == 'seerr':
        return seerr(client, entry, store.get(config, 'jellyfin', verified=True))
    if app == 'nextcloud':
        return nextcloud(client, entry, config)
    steps = {'jellyfin': jellyfin, 'immich': immich, 'navidrome': navidrome, 'qbittorrent': qbittorrent}
    return steps[app](client, entry)


def answered(exc):
    """Whether the app answered before `exc`: False when it never ran, gave no answer in
    time, gave its own server error, was too busy to look, or Docker itself failed or was
    too slow. Only an answered failure says anything about the login."""
    return not (
        stopped_answering(exc)
        or busy(exc)
        or server_error(exc)
        or isinstance(exc, (NotAnswering, NotRunning, OSError, subprocess.SubprocessError))
    )


def not_verified(config, app, entry, exc, output, pending, broken=False):
    """An account step that failed with `exc`: added to `pending`, and said with its
    reason and what to do. `broken`: the app gave its own server error (500) on every try;
    a 500 after tries that got no answer is an app still starting, said as that."""
    silent = stopped_answering(exc) or server_error(exc)
    login_refused = answered(exc)
    # Only a login the app answered and refused needs setting up again. An app that never
    # ran, or did not answer in time, refused nothing: its login keeps the state it had, so
    # a slow PC never turns a good login into one the next run asks to be typed again.
    store.update(config, app, state='needs_setup' if login_refused else entry['state'])
    pending.append(app)
    # The reason, never the password: the checks' own messages name no values.
    # (A reply of another shape, a list where a record was expected, reaches here
    # as AttributeError: said in words.)
    reason = ODD_ANSWER if isinstance(exc, AttributeError) else str(exc) or type(exc).__name__
    # An app that stopped answering half way through its step (no reply in time, or its
    # own "not ready" while it restarts) refused nothing either: said as that, and tried
    # again, never "has an account of its own": on a slow drive every app's step can time
    # out, and the person must not be told to re-type a login that is right.
    if silent:
        # (The answer's number stays in the line, for whoever reads the log.)
        reason = filled(STOPPED_WITH_CODE, code=exc.code) if exc.code else STOPPED_ANSWERING
    if store.restored(entry) and login_refused:
        reason = CAME_BACK
    advice = what_to_do(app, entry, answered=login_refused)
    if broken:
        reason = SERVER_ERROR_SAID
        advice = 'Run  sudo bash install.sh  again once the app works in its own page.'
    if busy(exc):
        reason, advice = BUSY_SAID
    if isinstance(exc, WaitsForLogin):
        admin = store.APPS[WAITS_FOR[app]][0]
        advice = filled(ADMIN_FIRST, admin=admin)
    if app == 'immich' and isinstance(exc, (NotAnswering, NotRunning)) and immich_waits_for_its_photos(config):
        reason, advice = photos_first(config)
    output(filled(NOT_VERIFIED, app=store.APPS[app][0], reason=without_stop(reason), advice=advice))


STOPPED_WITH_CODE = (
    'it stopped answering half way through (HTTP {code}: it may be starting again, or this server or its drive is very '
    'busy). Setup changed nothing'
)
# An app still busy after every pause: the reason, and what to do.
BUSY_SAID = (
    'the app is busy. It got too many sign-ins in a short time (HTTP 429), so it did not check this login',
    'You do not need to type it again. Run  sudo bash install.sh  again in a few minutes: setup then tries it again.',
)
ADMIN_FIRST = 'Do what the line of {admin} says first: once that login is right, this one is tried again with it.'
# An app whose login check failed (not_verified): the reason, then what to do.
NOT_VERIFIED = '{app}: login details not verified: {reason}. The saved login stays saved. {advice}'


# After a new HDD, Immich restarts over and over until its photos are back, and on a server
# built again setup doesn't start it before (immich_restore.py), so waiting for it never helps.
PHOTOS_FIRST = (
    'Immich cannot start yet: its photos are not on this drive (a new or emptied drive), and it cannot run until '
    'they are back',
    'Restore the photos first: sudo bash install.sh --recover, "Restore something from a backup", '
    '"Photos and videos (Immich)", and copy them back as it says. Immich starts once you run  '
    'sudo bash install.sh  again after that.',
)


def photos_first(config):
    """Why an Immich without its photos can't start, and what to do: on a server built again,
    setup brings them back itself (immich_restore.py)."""
    import immich_restore

    return immich_restore.PHOTOS_FIRST if immich_restore.waits_for_photos(config) else PHOTOS_FIRST


def immich_waits_for_its_photos(config):
    """Setup holds Immich back until its photos are here (a server built again), or none of
    Immich's folders is on the photo drive, and Immich's own log says it stops
    for a missing folder marker ("Failed to read (/data/encoded-video/.immich): ENOENT"):
    its database knows photos that are not there. A new Immich, still starting or stopped
    for another reason, never logs that (it makes its folders itself once it is up)."""
    import immich_restore
    from modules import photos

    try:
        if immich_restore.waits_for_photos(config):
            return True
        if any((photo_library(config) / name).is_dir() for name in photos.IMMICH_FOLDERS):
            return False
        ids = docker(
            [
                'ps',
                '-aq',
                '--filter',
                'label=com.docker.compose.project=neko-immich',
                '--filter',
                'label=com.docker.compose.service=immich-server',
            ]
        ).split()
        said = docker(['logs', '--tail', '200', ids[0]]) if ids else ''
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return False
    return any('Failed to read' in line and photos.MARKER in line for line in said.splitlines())
