"""Your Stremio account, reached the way Stremio's own apps reach it (README.md, "Stremio").

Setup adds Jellio's addon (jellio_plugin.py) to the person's Stremio account, so every
device signed in to that account shows their films and shows, with nothing to paste.

Setup never sees a Stremio password. It asks Stremio for a short code, the way Stremio's
TV app signs in: the person opens the code's page on a phone or computer where they are
already signed in to Stremio (with an email, Facebook, Google or Apple, it makes no
difference) and presses Approve. Stremio then hands setup a key for that account. The
key is kept in a root-only file next to Jellyfin's settings, so a later run (an upgrade,
a new private address) can put the new addon link in its place without asking again.

These are the calls Stremio's apps make (github.com/Stremio/stremio-core,
src/types/api): link.stremio.com for the code, api.strem.io for the list of addons.
Every answer is {"result": ...} or {"error": ...}.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from neko_common import NoRedirect

LINK_API = 'https://link.stremio.com/api/v2'
ACCOUNT_API = 'https://api.strem.io/api'
# How long one call to Stremio may take, and the most of an answer that is read.
TIMEOUT = 20
MOST = 4_000_000


class StremioError(RuntimeError):
    """Stremio could not be reached, or said no."""


class KeyRefused(StremioError):
    """Stremio no longer takes the saved key (the person signed out everywhere, say)."""


OPENER = urllib.request.build_opener(NoRedirect())


def answered(request, opener=None):
    """What Stremio gave back for `request`: the value under "result"."""
    try:
        with (opener or OPENER).open(request, timeout=TIMEOUT) as response:
            body = json.loads(response.read(MOST) or b'null')
    except urllib.error.HTTPError as exc:
        exc.close()
        raise StremioError(f'Stremio answered HTTP {exc.code}') from None
    except (OSError, ValueError) as exc:
        raise StremioError(f'Stremio could not be reached ({exc.__class__.__name__})') from None
    if not isinstance(body, dict):
        raise StremioError('Stremio gave an answer setup does not understand')
    if body.get('error'):
        error = body['error']
        message = error.get('message') if isinstance(error, dict) else str(error)
        raise StremioError(f'Stremio said: {message}')
    return body.get('result')


def link_call(what, opener=None, **query):
    url = f'{LINK_API}/{what}?' + urllib.parse.urlencode({'type': what.capitalize(), **query})
    return answered(urllib.request.Request(url, headers={'Accept': 'application/json'}), opener)


def account_call(what, body, opener=None):
    request = urllib.request.Request(
        f'{ACCOUNT_API}/{what}',
        data=json.dumps(body).encode(),
        method='POST',
        headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
    )
    return answered(request, opener)


def new_code(opener=None):
    """A sign-in code: {'code': 'ABCD', 'link': page to open and approve on}."""
    found = link_call('create', opener)
    if not isinstance(found, dict) or not found.get('code') or not str(found.get('link', '')).startswith('https://'):
        raise StremioError('Stremio did not give a sign-in code')
    return {'code': str(found['code']), 'link': str(found['link'])}


def approved_key(code, opener=None):
    """The account key once the person pressed Approve for `code`, else None."""
    try:
        found = link_call('read', opener, code=code)
    except StremioError:
        return None  # not approved yet: Stremio answers the code with an error until then
    key = found.get('authKey') if isinstance(found, dict) else None
    return key if isinstance(key, str) and key else None


def addons(key, opener=None):
    """The addons on the account, as Stremio keeps them (each {transportUrl, manifest, flags})."""
    try:
        found = account_call(
            'addonCollectionGet', {'type': 'AddonCollectionGet', 'authKey': key, 'update': True}, opener
        )
    except StremioError as exc:
        if 'session' in str(exc).lower() or 'auth' in str(exc).lower():
            raise KeyRefused(str(exc)) from None
        raise
    listed = found.get('addons') if isinstance(found, dict) else None
    if not isinstance(listed, list):
        raise StremioError('Stremio gave a list of addons setup does not understand')
    return listed


def with_addon(listed, url, manifest, ours):
    """The account's addons with ours at `url`: an earlier link of ours (one whose address
    starts with `ours`) is taken out, every other addon is kept as it was."""
    kept = [a for a in listed if not str((a or {}).get('transportUrl', '')).startswith(ours)]
    return [*kept, {'transportUrl': url, 'manifest': manifest, 'flags': {}}]


def add(key, url, manifest, ours, opener=None):
    """Our addon on the account at `url`. True when the account changed (it had another
    link of ours, or none)."""
    listed = addons(key, opener)
    if any((a or {}).get('transportUrl') == url for a in listed):
        return False
    wanted = with_addon(listed, url, manifest, ours)
    account_call('addonCollectionSet', {'type': 'AddonCollectionSet', 'authKey': key, 'addons': wanted}, opener)
    return True


# Torrentio (torrentio.strem.fun): streams films and shows the server does not have,
# from torrents, on the device that plays them. Added beside Jellio when the person
# wants it (onboarding.stremio_torrentio); a Torrentio of their own (with a debrid
# service in its link, say) is kept as it is.
TORRENTIO_SITE = 'https://torrentio.strem.fun/'
TORRENTIO = TORRENTIO_SITE + 'manifest.json'


def manifest_at(url, opener=None):
    """An addon's manifest, read from its own site."""
    try:
        with (opener or OPENER).open(
            urllib.request.Request(url, headers={'Accept': 'application/json'}), timeout=TIMEOUT
        ) as r:
            found = json.loads(r.read(MOST) or b'null')
    except (OSError, ValueError) as exc:
        raise StremioError(f'{url} could not be read ({exc.__class__.__name__})') from None
    if not isinstance(found, dict) or not found.get('id'):
        raise StremioError(f'{url} is not an addon manifest')
    return found


def add_torrentio(key, opener=None):
    """Torrentio on the account, unless one is there already. True when it was added."""
    listed = addons(key, opener)
    if any(str((a or {}).get('transportUrl', '')).startswith(TORRENTIO_SITE) for a in listed):
        return False
    wanted = [*listed, {'transportUrl': TORRENTIO, 'manifest': manifest_at(TORRENTIO, opener), 'flags': {}}]
    account_call('addonCollectionSet', {'type': 'AddonCollectionSet', 'authKey': key, 'addons': wanted}, opener)
    return True
