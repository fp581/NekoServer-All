"""Your films and shows in Stremio, through Jellio (README.md, "Stremio").

Jellio is a plugin for Jellyfin that makes Jellyfin's films and shows a Stremio addon.
NekoServer uses Jellio++ (github.com/wujekbogdan/jellio-plus-plus), the fork made for
Jellyfin 12: the first Jellio and Jellio+ load only on Jellyfin 10.11. It is set up with
Jellyfin's API the way Streamyfin's plugin is (streamyfin_plugin.py): its repository
added, the plugin installed and Jellyfin restarted for it.

Stremio signs in to Jellyfin through the addon's link, which holds a Jellyfin sign-in
token. That token belongs to a login of its own, `stremio-nekoserver`: not an
administrator, hidden from Jellyfin's sign-in page, and allowed to see only the film and
show libraries. Its password is made up by setup and never kept: the token is what
Stremio uses, and a new token is made when that one stops working.

Stremio opens addons on other devices only over HTTPS, so the link is made with
Jellyfin's private Tailscale address once the private addresses are set up
(modules/gateway_tailnet.py calls give_link). The link is then added to the person's
Stremio account (stremio_account.py), or shown as a QR code to add by hand. Torrentio
is added beside it (onboarding.stremio_torrentio: false leaves it out): it streams what
the server does not have, from torrents, on the device that plays it, with no room on
the server needed.

With Seerr, the link also turns on Jellio's "Request" entries: a film or episode you do
not have gets a Request button in Stremio, which asks Seerr for it, and Sonarr or Radarr
download it (onboarding.stremio_requests: false leaves them out). For that the link
holds Seerr's key, so the link is kept like a password: only in a root-only file.

Switched off (onboarding.stremio: false), the plugin is neither installed nor changed.
"""

import base64
import json
import secrets
import time
from pathlib import Path

import jellyfin_requests
from media_libraries import Client, SetupRequired, folders, row, seerr_key
from neko_common import atomic_json, media_services, safe_path

NAME = 'Jellio++'
# The plugin's own ID and repository (the plugin's manifest and its README's "Installation").
# The repository lists a build for Jellyfin 12 and one for 10.11; Jellyfin takes its own.
GUID = 'e874be83-fe36-4568-abac-f5ce0574b409'
REPOSITORY = 'https://raw.githubusercontent.com/wujekbogdan/jellio-plus-plus/metadata/jellyfin-repo-manifest.json'
# Where the plugin answers in Jellyfin (its controllers' routes).
ROUTE = '/jelliopp'
CHECK = 'jellyfin:stremio'
WAITS = 'Stremio does not show your films and shows yet; Jellyfin itself works as before'

# The Jellyfin login the addon signs in with, and the device its token is made for.
USER = 'stremio-nekoserver'
DEVICE = 'MediaBrowser Client="Stremio (NekoServer)", Device="Stremio", DeviceId="nekoserver-stremio", Version="1"'
# Jellyfin's kinds of library the addon shows: films and shows.
KINDS = ('movies', 'tvshows')
SERVER_NAME = 'NekoServer'

# Root-only, next to Jellyfin's own settings: the token, the libraries, the link, and
# the Stremio account key (stremio_account.py).
STATE = 'appdata/jellyfin/nekoserver-stremio.json'
# Where the private addresses are kept once they are made (modules/gateway_tailnet.py).
ADDRESSES = 'reports/gateway-tailnet.json'


# ---- What setup keeps -------------------------------------------------------------------


def state_file(root):
    return safe_path(Path(root) / STATE)


def read_state(root):
    try:
        found = json.loads(state_file(root).read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_state(root, state):
    atomic_json(state_file(root), state)  # atomic_write's 0600


# ---- The login Stremio uses ---------------------------------------------------------------


def film_and_show_libraries(client):
    """The ids of Jellyfin's film and show libraries, your own folders' ones too."""
    return sorted(str(f['ItemId']) for f in folders(client) if f.get('CollectionType') in KINDS and f.get('ItemId'))


def find_user(client, state):
    """The addon's Jellyfin login ({Id, Name, Policy}), by the id kept or by its name."""
    users = client.call('/Users')
    if not isinstance(users, list):
        raise RuntimeError('jellyfin: unsupported list of users')
    kept = state.get('user_id')
    return next((u for u in users if isinstance(u, dict) and (u.get('Id') == kept or u.get('Name') == USER)), None)


def limited(policy, libraries):
    """The login's rights: no administrator, hidden from the sign-in page, only the film
    and show libraries, nothing deleted or changed. The rest of the policy as it was."""
    return {
        **policy,
        'IsAdministrator': False,
        'IsHidden': True,
        'IsDisabled': False,
        'EnableAllFolders': False,
        'EnabledFolders': libraries,
        'EnableContentDeletion': False,
        'EnableContentDeletionFromFolders': [],
        'EnableRemoteAccess': True,
        'EnableMediaPlayback': True,
        'EnableUserPreferenceAccess': False,
        'EnableRemoteControlOfOtherUsers': False,
        'EnableSharedDeviceControl': False,
    }


def ensure_user(client, state, libraries, log):
    """The addon's login, made when it is missing, with its rights set. Returns its id and,
    for a login made now, its password (for the first token), else None."""
    user = find_user(client, state)
    password = None
    if user is None:
        password = secrets.token_urlsafe(32)
        user = client.call('/Users/New', 'POST', {'Name': USER, 'Password': password})
        if not isinstance(user, dict) or not user.get('Id'):
            raise RuntimeError('jellyfin: the login for Stremio was not made')
        log(f'jellyfin: made the login Stremio signs in with ({USER}, not an administrator, hidden)')
    policy = user.get('Policy') if isinstance(user.get('Policy'), dict) else {}
    wanted = limited(policy, libraries)
    if wanted != policy:
        client.call(f'/Users/{user["Id"]}/Policy', 'POST', wanted)
    return user['Id'], password


def new_password(client, user_id):
    """A new made-up password for the addon's login (its earlier token stopped working)."""
    password = secrets.token_urlsafe(32)
    client.call(f'/Users/Password?userId={user_id}', 'POST', {'NewPw': password, 'ResetPassword': False})
    return password


def signed_in(password, factory=Client):
    """A fresh token for the addon's login. The client is never logged out after (that
    would end the token at once), only dropped."""
    client = factory('jellyfin')
    client.headers['Authorization'] = DEVICE
    try:
        auth = client.call('/Users/AuthenticateByName', 'POST', {'Username': USER, 'Pw': password})
    finally:
        client.headers.clear()
    token = auth.get('AccessToken') if isinstance(auth, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError('jellyfin: no token for the login Stremio uses')
    return token


def token_works(token, factory=Client):
    client = factory('jellyfin')
    client.headers['Authorization'] = DEVICE
    client.headers['X-Emby-Token'] = token
    try:
        client.call('/Users/Me')
        return True
    except RuntimeError:
        return False
    finally:
        client.headers.clear()


# ---- Setting it up (the step that connects the apps) --------------------------------------


def connect(client, root, apply, wanted=True, log=print, clock=None, sleep=None, factory=Client):
    """The rows for setup's report. `client`: Jellyfin, signed in as its administrator."""
    clock, sleep = clock or time.monotonic, sleep or time.sleep
    if not wanted:
        return [row(CHECK, 'pass', 'Switched off (onboarding.stremio)')]
    plugin = jellyfin_requests.installed(client, GUID)
    if plugin is None:
        if not apply:
            return [row(CHECK, 'needs_setup', 'Preview: Jellio, for Stremio, would be installed in Jellyfin')]
        plugin = jellyfin_requests.install(client, log, clock, sleep, NAME, GUID, REPOSITORY, WAITS)
    if plugin.get('Status') != 'Active':
        raise SetupRequired(
            f'Jellio is {plugin.get("Status") or "not active"} in Jellyfin (Dashboard, Plugins): {WAITS}'
        )
    if not apply:
        return [row(CHECK, 'pass')]
    state = read_state(root)
    libraries = film_and_show_libraries(client)
    user_id, password = ensure_user(client, state, libraries, log)
    token = state.get('token')
    if password is None and not (token and token_works(token, factory)):
        password = new_password(client, user_id)
    if password is not None:
        token = signed_in(password, factory)
    save_state(root, {**state, 'user_id': user_id, 'token': token, 'libraries': libraries})
    if not jellyfin_address(root):
        # A first setup: the private addresses come after the apps are connected, and
        # give_link makes the link then.
        return [row(CHECK, 'pass', 'Installed; its link for Stremio is made once the private addresses are')]
    return [row(CHECK, 'pass')]


# ---- The addon's link -----------------------------------------------------------------------


def jellyfin_address(root):
    """Jellyfin's private HTTPS address (Tailscale), or None before there is one."""
    try:
        links = json.loads((Path(root) / ADDRESSES).read_text()).get('links')
    except (OSError, ValueError, AttributeError):
        return None
    address = links.get('jellyfin') if isinstance(links, dict) else None
    if isinstance(address, str) and address.startswith('https://'):
        return address.rstrip('/')
    return None


def addon_settings(state, address, seerr=None):
    """What the link holds, named as Jellio reads it (Models/ConfigModel.cs: the names are
    matched exactly). `seerr`: Seerr's key, for the Request entries."""
    settings = {
        'ServerName': SERVER_NAME,
        'AuthToken': state['token'],
        'LibrariesGuids': [str(i) for i in state.get('libraries', [])],
        'PublicBaseUrl': address,
    }
    if seerr:
        # Jellio asks Seerr from inside Jellyfin's container, on the apps' own network.
        settings.update(
            {'JellyseerrEnabled': True, 'JellyseerrUrl': jellyfin_requests.SEERR, 'JellyseerrApiKey': seerr}
        )
    return settings


def addon_link(address, settings):
    """The addon's link: Jellyfin's address, then the settings as base64url JSON (no
    padding, as Jellio's own page writes it), then manifest.json."""
    encoded = base64.urlsafe_b64encode(json.dumps(settings, separators=(',', ':')).encode()).decode().rstrip('=')
    return f'{address}{ROUTE}/{encoded}/manifest.json'


def app_link(link):
    """The same link as one that opens Stremio's app to install it (stremio://)."""
    return 'stremio://' + link.split('://', 1)[1]


def our_links(address):
    """The start every link of ours has, whatever settings it holds."""
    return f'{address}{ROUTE}/'


def made_link(config):
    """The link as this server needs it now, saved with what setup keeps. None when there
    is nothing to link yet (no private address, or the plugin was never set up)."""
    root = config['data_mount']
    state = read_state(root)
    address = jellyfin_address(root)
    if not address or not state.get('token'):
        return None, state
    onboarding = config.get('onboarding', {})
    seerr = None
    if onboarding.get('stremio_requests', True) and 'seerr' in media_services(config):
        try:
            seerr = seerr_key(root)
        except SetupRequired:
            seerr = None  # Seerr not set up yet: the next run adds the Request entries
    link = addon_link(address, addon_settings(state, address, seerr))
    if state.get('link') != link:
        state = {**state, 'link': link}
        save_state(root, state)
    return link, state


def manifest(link, factory=Client):
    """The addon's manifest, read from Jellyfin on this PC (Stremio's account keeps a copy)."""
    path = '/' + link.split('://', 1)[1].split('/', 1)[1]  # the link without its address
    client = factory('jellyfin')
    try:
        found = client.call(path)
    finally:
        client.headers.clear()
    if not isinstance(found, dict) or not found.get('id'):
        raise RuntimeError('Jellio did not give its addon manifest')
    return found


# ---- Adding it to Stremio (after the private addresses are made) --------------------------

BY_HAND = (
    'Stremio: to add your films and shows to Stremio by hand, run  sudo python3 stremio-link.py  in the '
    'NekoServer folder (where install.sh is). It shows a QR code to scan, and can add it to your Stremio '
    'account with a code'
)
# How long setup waits for Stremio to hand over the key after "Yes, I approved it".
KEY_WAIT = 60


def approval_page(code):
    """The setup window's page for the code (guided_setup.checkpoint's `window`)."""
    return {
        'why': (
            'Setup adds your films and shows to your Stremio account, so every device signed in to Stremio '
            'shows them. Your Stremio password, or your Facebook, Google or Apple login, never reaches NekoServer.'
        ),
        'steps': [
            'Scan the code below with your phone, or open the link on a computer, where you are signed in to Stremio.',
            f'Check that the page shows the code {code}, then press "Approve".',
            'Come back here and press "Check again".',
        ],
    }


def account_key(ctx, state, link, stremio, clock=time.monotonic, sleep=time.sleep):
    """The Stremio account key, from the person approving a sign-in code, or None when
    they leave it (asked again only once the link changes)."""
    import guided_setup

    if not guided_setup.interactive(ctx) or state.get('stremio_left') == link:
        return None
    code = stremio.new_code()
    found = {}

    def approved():
        deadline = clock() + KEY_WAIT
        while clock() < deadline:
            key = stremio.approved_key(code['code'])
            if key:
                found['key'] = key
                return True
            sleep(3)
        return False

    done = guided_setup.checkpoint(
        ctx,
        'Add your films and shows to Stremio',
        [
            f'Open {code["link"]} on a phone or computer where you are signed in to Stremio.',
            f'Check that it shows the code {code["code"]}, then press Approve. It works with any Stremio '
            'login (email, Facebook, Google or Apple); your password never reaches NekoServer.',
            'Come back here and answer yes.',
        ],
        [('url', code['link'])],
        verify=approved,
        ask='stremio_approved',
        values={'code': code['code']},
        window=approval_page(code['code']),
    )
    if not done or not found.get('key'):
        save_state(ctx.config['data_mount'], {**state, 'stremio_left': link})
        return None
    return found['key']


def give_link(ctx, log=print, stremio=None, factory=Client):
    """After the private addresses are made: the addon's link made, and added to the
    person's Stremio account, with Torrentio beside it. Returns the link, or None when
    there is none yet. Never fails the step that calls it: what could not be done is
    said, and done by the next run (an upgrade runs it too)."""
    import stremio_account

    stremio = stremio or stremio_account
    config = ctx.config
    onboarding = config.get('onboarding', {})
    if not onboarding.get('stremio', True) or 'jellyfin' not in media_services(config):
        return None
    root = config['data_mount']
    # Torrentio is added once: one the person takes out of Stremio stays out.
    torrentio = onboarding.get('stremio_torrentio', True)
    try:
        link, state = made_link(config)
        if not link:
            return None
        if state.get('in_stremio') == link and (state.get('torrentio_added') or not torrentio):
            return link
        key = state.get('stremio_key') or account_key(ctx, state, link, stremio)
        if not key:
            log(BY_HAND)
            return link
        try:
            stremio.add(key, link, manifest(link, factory), our_links(jellyfin_address(root)))
            save_state(root, {**read_state(root), 'stremio_key': key, 'in_stremio': link})
            log('Stremio: your films and shows are in Stremio now, on every device signed in to your account')
            if torrentio and not state.get('torrentio_added'):
                if stremio.add_torrentio(key):
                    log('Stremio: Torrentio added too, for films and shows the server does not have')
                save_state(root, {**read_state(root), 'torrentio_added': True})
        except stremio.KeyRefused:
            save_state(root, {k: v for k, v in read_state(root).items() if k != 'stremio_key'})
            log('Stremio no longer takes the key setup kept for your account. ' + BY_HAND)
        return link
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        log(f'Stremio: your films and shows could not be added to Stremio yet ({exc}); setup tries again next time')
        return None
