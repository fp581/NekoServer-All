"""Authenticated library setup. No account creation, resets or secret persistence."""

import getpass
from http import HTTPStatus
import account_store
from translatable import as_given, counted, filled
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from neko_common import (
    app_named,
    NETWORK_FILESYSTEMS,
    VERSION,
    app_ports,
    atomic_write,
    findmnt,
    local_opener,
    mount_path,
    safe_path,
    upgrade_unfinished,
)

PORTS = app_ports(('jellyfin', 'seerr', 'sonarr', 'radarr'))
# Jellyfin's libraries setup makes: (folder, name, Jellyfin's kind). The names are kept in
# Jellyfin, where a library of the person's with the same name is told apart by them:
# never reworded or translated (tests/test_names_in_other_apps.py pins them).
LIBRARIES = (('movies', 'Movies', 'movies'), ('tv', 'TV Shows', 'tvshows'))


class SetupRequired(RuntimeError):
    pass


# Seerr knows one Jellyfin by its ID; setup never changes that choice. A Jellyfin whose
# settings came back from a backup has the old server's ID, a Seerr made since a new one
# (after a rebuild): the two match again once their settings are from the same night.
SEERR_OTHER_JELLYFIN = (
    'Seerr is linked to another Jellyfin server than this one, which setup leaves as it is. '
    "After putting app settings back from a backup, put Seerr's, Sonarr's and Radarr's back too, from the same "
    "night as Jellyfin's "
    '(APP-BACKUPS.md, step 2), then run setup again.'
)
# A Seerr not linked to any Jellyfin yet (its first run not finished) is told that, not the above.
SEERR_NOT_LINKED = (
    'Seerr is not linked to a Jellyfin server yet. Open Seerr, sign in with Jellyfin and finish the steps it shows, then run '
    'setup again.'
)


def seerr_server_id(settings):
    """The ID of the Jellyfin Seerr is linked to (its /settings/jellyfin), or '' for none."""
    if not isinstance(settings, dict):
        return ''
    found = settings.get('serverId', settings.get('serverID'))
    return found if isinstance(found, str) else ''


def jellyfin_headers(app, headers):
    """Jellyfin 12 no longer takes a key or session token from the X-Emby-Token
    header alone (401): it wants it in the MediaBrowser Authorization header, as
    Token="...". Other apps' headers are returned as they are."""
    if app != 'jellyfin' or not headers.get('X-Emby-Token'):
        return headers
    sent = dict(headers)
    authorization = sent.get(
        'Authorization', 'MediaBrowser Client="NekoServer", Device="Installer", DeviceId="nekoserver-installer"'
    )
    if 'Token=' not in authorization:
        sent['Authorization'] = authorization + ', Token="' + sent['X-Emby-Token'] + '"'
    return sent


# What a call's trouble says (AppHTTPError, AppUnavailable); callers test the kind and
# the status, never these words.
HTTP_ERROR = '{app} answered with an error (HTTP {status}).'
UNAVAILABLE = '{app} does not answer, or gave an answer setup cannot read.'


class AppHTTPError(RuntimeError):
    """An app's API answered a call with an HTTP error `status`."""

    def __init__(self, app, status):
        super().__init__(HTTP_ERROR.format(app=app_named(app), status=status))
        self.app, self.status = app, status


class AppUnavailable(RuntimeError):
    """An app's API did not answer a call in time, or not with JSON."""

    def __init__(self, app):
        super().__init__(filled(UNAVAILABLE, app=app_named(app)))
        self.app = app


def http_status(exc):
    """The HTTP status an app answered a call with (`exc`), or None."""
    return exc.status if isinstance(exc, AppHTTPError) else None


class Client:
    def __init__(self, app):
        self.app = app
        self.base = f'http://127.0.0.1:{PORTS[app]}'
        self.headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
        if app == 'jellyfin':
            # A device of its own per run: Jellyfin signs out the user's other sessions on the
            # same device, so a shared one would throw out a setup and the TMDB key service
            # running side by side.
            self.headers['Authorization'] = (
                f'MediaBrowser Client="NekoServer", Device="Installer", '
                f'DeviceId="nekoserver-installer-{os.getpid()}", Version="{VERSION}"'
            )
        # Local credentials must never follow redirects or environment proxies.
        self.opener = local_opener()

    def call(self, endpoint, method='GET', payload=None):
        if not endpoint.startswith('/') or endpoint.startswith('//'):
            raise ValueError('Invalid local endpoint')
        prefix = {'seerr': '/api/v1', 'sonarr': '/api/v3', 'radarr': '/api/v3'}.get(self.app, '')
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            self.base + prefix + endpoint, data=body, method=method, headers=jellyfin_headers(self.app, self.headers)
        )
        try:
            with self.opener.open(req, timeout=12) as res:
                data = res.read(3_000_001)
                if len(data) > 3_000_000:
                    raise RuntimeError('An app gave a much larger answer than expected, so setup did not use it.')
                return json.loads(data) if data.strip() else {}
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise AppHTTPError(self.app, code) from None
        except (OSError, ValueError):
            raise AppUnavailable(self.app) from None

    def close(self):
        if self.app == 'jellyfin' and self.headers.get('X-Emby-Token'):
            try:
                self.call('/Sessions/Logout', 'POST')
            except RuntimeError:
                pass
        self.headers.clear()


def row(check, status, reason=None):
    result = {'check': check, 'status': status}
    if reason:
        result['reason'] = reason
    return result


NO_LIBRARIES_READ = 'Jellyfin gave no answer setup can read about its libraries.'


def folders(client):
    values = client.call('/Library/VirtualFolders')
    if not isinstance(values, list) or any(
        not isinstance(x, dict) or not isinstance(x.get('Locations'), list) for x in values
    ):
        raise RuntimeError(NO_LIBRARIES_READ)
    return values


def matching(values, category, name, kind):
    path = '/data/' + category
    matches = [x for x in values if path in [str(p).rstrip('/') for p in x['Locations']]]
    if len(matches) > 1 or any(x.get('CollectionType') != kind for x in matches):
        raise SetupRequired(
            'A library in Jellyfin already uses the folder NekoServer needs, but for another kind of media, so setup leaves it '
            'as it is. In Jellyfin, open Dashboard, Libraries and take that folder out of it, then run setup again.'
        )
    if matches:
        if not matches[0].get('ItemId'):
            raise RuntimeError(NO_LIBRARIES_READ)
        return matches[0]
    if any(str(x.get('Name', '')).casefold() == name.casefold() for x in values):
        raise SetupRequired(
            filled(
                'A library named "{name}" in Jellyfin uses another folder than NekoServer, so setup leaves it as it is and adds '
                'none. Rename that library in Jellyfin (Dashboard, Libraries), then run setup again.',
                name=name,
            )
        )
    return None


# Jellyfin sees a new file at once only with its library's "real time monitoring" on. A
# library made through Jellyfin's API has it off (LibraryOptions' own default, unlike
# Jellyfin's Add Library page), and its library scan runs every 12 hours: a film Radarr
# puts in the library would stay out of Jellyfin, and "requested" in Seerr, for up to half
# a day. Libraries setup makes get it on; one made by an earlier setup is switched on
# (said in the log).
WATCHED = {'EnableRealtimeMonitor': True}

# Real time monitoring waits for the kernel's notices of new files, which a network share
# (NETWORK_FILESYSTEMS) does not give for files another computer puts on the NAS
# (Jellyfin's own troubleshooting page says so). So setup never promises "as soon as they
# arrive" for a library on a share.
# How often Jellyfin's "Scan Media Library" runs when a library is on a share (Jellyfin's
# own is every 12 hours), in its ticks of 100 ns.
HOURLY_TICKS = 60 * 60 * 10_000_000


def on_a_share(path):
    """Whether the folder at `path` (on this PC) is on a network share."""
    return (findmnt('FSTYPE', str(path), '--target') or '') in NETWORK_FILESYSTEMS


def scan_every_hour(client, log=print):
    """On a server with a library on a share: Jellyfin's library scan every hour, unless it
    already runs at least as often. Files put on the NAS from another computer then appear
    within the hour instead of within 12. Jellyfin's other triggers for that task (a daily
    time, say) are kept."""
    tasks = client.call('/ScheduledTasks')
    task = next((x for x in tasks or [] if isinstance(x, dict) and x.get('Key') == 'RefreshLibrary'), None)
    if not task or not task.get('Id'):
        return
    triggers = [x for x in task.get('Triggers') or [] if isinstance(x, dict)]
    intervals = [x.get('IntervalTicks') for x in triggers if x.get('Type') == 'IntervalTrigger']
    if any(isinstance(ticks, int) and 0 < ticks <= HOURLY_TICKS for ticks in intervals):
        return
    kept = [x for x in triggers if x.get('Type') != 'IntervalTrigger']
    client.call(
        f"/ScheduledTasks/{task['Id']}/Triggers",
        'POST',
        kept + [{'Type': 'IntervalTrigger', 'IntervalTicks': HOURLY_TICKS}],
    )
    log(
        'Jellyfin: it now looks for new files every hour instead of every 12 hours, because a library is on a shared folder: '
        'Jellyfin is not told when another computer puts a file there.'
    )


def new_library_options():
    """The body of Jellyfin's "add a library" call: real time monitoring on."""
    return {'LibraryOptions': dict(WATCHED)}


# How long Jellyfin may take to add a library while it is busy (below).
ADDING_WAIT = 120
# A library setup asked an app for that is not in its list, and one that is not asked for yet
# (a run that only looks). Also said by existing_media.py.
LIBRARY_NOT_KEPT = (
    '{app} did not keep the library setup made, so the files in it do not show in {app} yet. Run setup again.'
)
LIBRARY_NOT_MADE = 'This library is not there yet. Run setup again to add it.'
NOT_ADDED_IN_TIME = {
    'one': 'Jellyfin did not finish adding the library "{name}" within {count} minute. Run setup again.',
    'other': 'Jellyfin did not finish adding the library "{name}" within {count} minutes. Run setup again.',
}


def ask_for_library(client, asked, added):
    """Jellyfin's "add a library" call (`asked`: its query, "name" among it). A busy
    Jellyfin (starting again, or scanning the library made just before) can take longer
    than a call is waited for (12 seconds) and goes on adding it, so `added()` is asked
    until it finds the library."""
    try:
        client.call('/Library/VirtualFolders?' + urllib.parse.urlencode(asked), 'POST', new_library_options())
    except AppUnavailable:
        deadline = time.monotonic() + ADDING_WAIT
        while not found_yet(added):
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    counted(ADDING_WAIT // 60, NOT_ADDED_IN_TIME, name=as_given(asked['name']))
                ) from None
            time.sleep(5)


def found_yet(added):
    """added(), or None while Jellyfin is too busy to say. Listed while still being added,
    a library has no ID yet, which is refused too."""
    try:
        return added()
    except RuntimeError:
        return None


def add_library(client, category, name, kind):
    """Add the library and return it as Jellyfin lists it."""
    asked = {'name': name, 'collectionType': kind, 'paths': '/data/' + category, 'refreshLibrary': 'true'}
    ask_for_library(client, asked, lambda: matching(folders(client), category, name, kind))
    existing = matching(folders(client), category, name, kind)
    if not existing:
        raise RuntimeError(filled(LIBRARY_NOT_KEPT, app=app_named('jellyfin')))
    return existing


def scan_new_library(client, library, log=print):
    """Jellyfin looks through a library setup has just made, so the files already in it
    are listed now. Adding a library starts a library scan only when none is running
    (Jellyfin 12.4, LibraryManager.StartScanInBackground: "an active scan already
    handles library structure changes"); but a scan already running, of the library
    made just before or Jellyfin's own, read the list of libraries before this one was
    added and passes it over until the next scheduled scan, 12 hours later. A refresh of
    the library itself (POST /Items/{id}/Refresh) goes in Jellyfin's refresh queue, apart
    from the scan, and looks through its folder (ProviderManager.RefreshCollectionFolderChildren)."""
    query = urllib.parse.urlencode(
        {
            'metadataRefreshMode': 'Default',
            'imageRefreshMode': 'Default',
            'replaceAllMetadata': 'false',
            'replaceAllImages': 'false',
        }
    )
    try:
        client.call(f'/Items/{urllib.parse.quote(str(library["ItemId"]))}/Refresh?' + query, 'POST')
    except RuntimeError:
        log(
            f'Jellyfin: the files of the new library "{library.get("Name", "")}" appear when Jellyfin next looks for new files. '
            'To see them now, open Dashboard, Libraries in Jellyfin and scan it.'
        )


WATCHED_HERE = 'Jellyfin: new films and episodes in the library "{library}" now appear as soon as they arrive.'
WATCHED_SHARE = 'Jellyfin: the library "{library}" is on a shared folder, so a new film or episode there can take up to an hour to appear.'


def watch_library(client, library, log=print, on_share=False):
    """Switch real time monitoring on in a library setup made, when Jellyfin says it is
    off. A library whose options Jellyfin does not give is left as it is. `on_share`: the
    library's folder is on a network share, where it can't be counted on (scan_every_hour)."""
    options = library.get('LibraryOptions')
    if not isinstance(options, dict) or options.get('EnableRealtimeMonitor') is not False:
        return
    payload = {'Id': library['ItemId'], 'LibraryOptions': {**options, **WATCHED}}
    client.call('/Library/VirtualFolders/LibraryOptions', 'POST', payload)
    log(filled(WATCHED_SHARE if on_share else WATCHED_HERE, library=as_given(library.get('Name', ''))))


# The report's row of the libraries whose subtitles Bazarr finds (reported only).
SUBTITLES_ROW = 'jellyfin:subtitles'
LEFT_TO_BAZARR = 'Jellyfin: the library "{library}" leaves its subtitles to Bazarr, so Jellyfin downloads none there.'
NOT_LEFT_TO_BAZARR = (
    "Jellyfin's subtitle downloads couldn't be checked, so Jellyfin and Bazarr may both look for subtitles for "
    'the same films. Run setup again. {reason}'
)


def subtitles_left_to_bazarr(client, log=print):
    """In the films and shows libraries setup made, whose files Sonarr and Radarr keep,
    Bazarr finds the subtitles: Jellyfin is given no subtitle languages to download there
    (its SubtitleDownloadLanguages emptied), so the two never fetch for the same film. The
    person's own folders (Add existing libraries) are not Bazarr's and are left as they
    are. Its row, reported only (media_readiness.REPORTED_ONLY): without a subtitle plugin
    Jellyfin downloads none anyway."""
    try:
        listed = folders(client)
        for category, name, kind in LIBRARIES:
            library = matching(listed, category, name, kind)
            options = library.get('LibraryOptions') if library else None
            if not isinstance(options, dict) or not options.get('SubtitleDownloadLanguages'):
                continue
            payload = {'Id': library['ItemId'], 'LibraryOptions': {**options, 'SubtitleDownloadLanguages': []}}
            client.call('/Library/VirtualFolders/LibraryOptions', 'POST', payload)
            log(filled(LEFT_TO_BAZARR, library=as_given(name)))
    except (RuntimeError, ValueError, TypeError, KeyError) as exc:
        return [row(SUBTITLES_ROW, 'needs_setup', filled(NOT_LEFT_TO_BAZARR, reason=str(exc)))]
    return [row(SUBTITLES_ROW, 'pass')]


def sign_in(client, user, secret):
    """Sign the client in as a Jellyfin administrator (the password is not kept)."""
    if not secret:
        raise SetupRequired('No password for the Jellyfin administrator was given. Run setup again and type it.')
    try:
        auth = client.call('/Users/AuthenticateByName', 'POST', {'Username': user, 'Pw': secret})
    except RuntimeError as exc:
        if http_status(exc) != HTTPStatus.UNAUTHORIZED:
            raise
        # A typing mistake: something to do again, not a broken Jellyfin.
        raise SetupRequired(
            'Jellyfin did not accept that administrator username and password. Run  sudo bash install.sh  again and type them as '
            'you set them in Jellyfin.'
        ) from None
    if not isinstance(auth, dict) or not isinstance(auth.get('AccessToken'), str) or not auth['AccessToken']:
        raise SetupRequired('Jellyfin did not confirm the administrator sign-in. Run setup again.')
    client.headers['X-Emby-Token'] = auth['AccessToken']
    if 'Authorization' in client.headers:
        client.headers['Authorization'] += ', Token="' + auth['AccessToken'] + '"'
    user_info = auth.get('User')
    policy = user_info.get('Policy') if isinstance(user_info, dict) else None
    if not isinstance(policy, dict) or policy.get('IsAdministrator') is not True:
        raise SetupRequired('Jellyfin did not confirm the administrator sign-in. Run setup again.')


JELLYFIN_ROW = 'jellyfin:'  # a Jellyfin library's row: jellyfin:movies, jellyfin:tv
SEERR_LIBRARY_ROW = 'seerr:library:'  # a library's row in Seerr, by its Jellyfin id


def jellyfin_library(client, media, apply, category, name, kind):
    """One of Jellyfin's libraries (films or shows), found or made on its folder of the
    media drive: (its row, its id once it is there, whether it is on a network share)."""
    try:
        host = safe_path(Path(media) / 'library' / category)
        if '\x00' in str(host):  # names no folder (realpath would raise on it)
            raise SetupRequired(
                'The library folder on the media drive is missing. Check that the media drive is connected, then run setup again.'
            )
        # The settings name the media drive: the folder is looked at only by its real path,
        # and only when that is the path asked for (safe_path refused links on the way).
        real = os.path.realpath(host)
        if not real.startswith(os.sep) or real != os.path.abspath(host) or not os.path.isdir(real):
            raise SetupRequired(
                'The library folder on the media drive is missing. Check that the media drive is connected, then run setup again.'
            )
        on_share = on_a_share(Path(real))
    except SetupRequired as exc:
        return row(JELLYFIN_ROW + category, 'needs_setup', str(exc)), None, False
    except (RuntimeError, ValueError, TypeError, KeyError):
        return row(JELLYFIN_ROW + category, 'fail', LIBRARY_CHECK_FAILED), None, False
    try:
        existing = matching(folders(client), category, name, kind)
        if not existing and not apply:
            return (
                row(JELLYFIN_ROW + category, 'needs_setup', LIBRARY_NOT_MADE),
                None,
                on_share,
            )
        if not existing:
            existing = add_library(client, category, name, kind)
            scan_new_library(client, existing)
        if apply:
            watch_library(client, existing, on_share=on_share)
        return row(JELLYFIN_ROW + category, 'pass'), str(existing['ItemId']), on_share
    except SetupRequired as exc:
        return row(JELLYFIN_ROW + category, 'needs_setup', str(exc)), None, on_share
    except (RuntimeError, ValueError, TypeError, KeyError):
        return row(JELLYFIN_ROW + category, 'fail', LIBRARY_CHECK_FAILED), None, on_share


LIBRARY_CHECK_FAILED = 'NekoServer could not check Jellyfin\'s libraries, so it left their settings as they are. Check that Jellyfin is running, then run setup again.'


def jellyfin(client, media, apply, username, password):
    info = client.call('/System/Info/Public')
    if not isinstance(info, dict) or not info.get('Id'):
        raise RuntimeError('Jellyfin gave no answer setup can read.')
    if info.get('StartupWizardCompleted') is not True:
        raise SetupRequired(
            'Finish Jellyfin\'s first-start setup (its administrator account) at http://127.0.0.1:8096, then run setup again.'
        )
    user = username('Jellyfin administrator username (Enter alone skips): ').strip()
    if not user:
        raise SetupRequired('Jellyfin\'s administrator sign-in was skipped, so its libraries were not checked.')
    sign_in(client, user, password('Jellyfin administrator password: '))
    results = [row('jellyfin:administrator', 'pass')]
    ids = []
    shared = False
    for category, name, kind in LIBRARIES:
        result, library_id, on_share = jellyfin_library(client, media, apply, category, name, kind)
        results.append(result)
        if library_id is not None:
            ids.append(library_id)
        shared = shared or on_share
    if apply and shared:
        try:
            scan_every_hour(client)
        except (RuntimeError, ValueError, TypeError, KeyError):
            results.append(row('jellyfin:scan', 'needs_setup', SCAN_NOT_SET))
    return results, info['Id'], ids


SCAN_NOT_SET = (
    'A library is on a network share, where Jellyfin is not told of new files, and its library scan could not be '
    'set to every hour. In Jellyfin open Dashboard, Scheduled tasks, Scan media library and add a trigger every hour.'
)


def seerr_key(root):
    # Read the app's key, never write its settings file or duplicate it in logs.
    path = safe_path(Path(root) / 'appdata' / 'seerr' / 'settings.json')
    if not path.is_file():
        raise SetupRequired(
            'Finish Seerr\'s first-run setup in its web page (sign in with Jellyfin there), then run setup again.'
        )
    try:
        key = json.loads(path.read_text()).get('main', {}).get('apiKey')
    except (ValueError, OSError, AttributeError):
        raise SetupRequired(
            'Seerr\'s settings could not be read. Finish its first-run setup in its web page, then run setup again.'
        ) from None
    if not isinstance(key, str) or not key:
        raise SetupRequired(
            'Seerr has no key for NekoServer yet. Finish its first-run setup in its web page, then run setup again.'
        )
    return key


def open_seerr(client, root, unfinished):
    """Sign the client in to Seerr; SetupRequired(unfinished) until its first-run
    wizard is done."""
    client.headers['X-Api-Key'] = seerr_key(root)
    public = client.call('/settings/public')
    if not isinstance(public, dict) or public.get('initialized') is not True:
        raise SetupRequired(unfinished)


def seerr(client, root, server_id, library_ids, apply, apps=('sonarr', 'radarr')):
    client.headers['X-Api-Key'] = seerr_key(root)
    settings = client.call('/settings/jellyfin')
    linked = seerr_server_id(settings)
    if not linked:
        raise SetupRequired(SEERR_NOT_LINKED)
    if linked != server_id:
        raise SetupRequired(SEERR_OTHER_JELLYFIN)
    if len(library_ids) != len(LIBRARIES):
        raise SetupRequired(
            'Seerr waits until Jellyfin\'s films and shows libraries are checked; it switches them on then.'
        )
    results = [row('seerr:jellyfin_link', 'pass')]
    if apply:
        client.call('/settings/jellyfin/library/sync', 'POST')
    values = client.call('/settings/jellyfin/library')
    if not isinstance(values, list):
        raise RuntimeError('Seerr gave no answer setup can read about its libraries.')
    results += [seerr_library(client, values, lib_id, apply) for lib_id in library_ids]
    results.append(request_providers_row(apps))
    return results


def seerr_library(client, values, lib_id, apply):
    """The row for one Jellyfin library in Seerr (`values`: Seerr's list of them), switched
    on there with --apply."""
    matches = [x for x in values if isinstance(x, dict) and str(x.get('id')) == lib_id]
    if len(matches) != 1:
        return row(
            SEERR_LIBRARY_ROW + lib_id,
            'needs_setup',
            'Seerr does not see one of Jellyfin\'s films and shows libraries yet. Run setup again.',
        )
    if matches[0].get('enabled') is True or not apply:
        return row(SEERR_LIBRARY_ROW + lib_id, 'pass' if matches[0].get('enabled') is True else 'needs_setup')
    client.call('/settings/jellyfin/library/' + urllib.parse.quote(lib_id, safe=''), 'PUT', {'enabled': True})
    saved = client.call('/settings/jellyfin/library')
    if not isinstance(saved, list) or not any(
        isinstance(x, dict) and str(x.get('id')) == lib_id and x.get('enabled') is True for x in saved
    ):
        raise RuntimeError('Seerr did not keep the libraries setup switched on. Run setup again.')
    return row(SEERR_LIBRARY_ROW + lib_id, 'pass')


REQUEST_PROVIDERS = 'seerr:request_providers'
NOT_NEEDED = 'Not needed: without Sonarr or Radarr, Seerr has no app to send requests to.'


def request_providers_row(apps):
    """Seerr sends requests to Sonarr and Radarr. Without either there is nothing to
    connect (both can be removed and Seerr kept), so the row is not a step left to do."""
    if not set(apps) & {'sonarr', 'radarr'}:
        return row(REQUEST_PROVIDERS, 'pass', NOT_NEEDED)
    return row(
        REQUEST_PROVIDERS,
        'needs_setup',
        'Not tested yet: ask for a film on this server, let it download and be imported, then play it.',
    )


# The name of NekoServer's own API key in Jellyfin: how it finds that key again on the next
# run. A name stored in another app, so an identifier, never reworded or translated (tests/test_names_in_other_apps.py pins it).
READINESS_APP = 'NekoServer readiness'


def readiness_key_path(root):
    """Private (root-only) file holding Jellyfin's API key for NekoServer's own checks."""
    return safe_path(mount_path(str(root)) / 'secrets/jellyfin-readiness.key')


def ensure_readiness_key(client, root, log=print):
    """While signed in as administrator: make sure the key kept for NekoServer's read-only
    library check is one Jellyfin still accepts, so the check does not depend on Seerr
    (which may not be installed). A kept key that was revoked or replaced (it is no longer
    among Jellyfin's active NekoServer keys) is renewed; one still active is kept as is.
    Only setup does this: scheduled checks report a rejected key and never change it."""
    path = readiness_key_path(root)
    try:
        kept = path.read_text().strip()
    except OSError:
        kept = ''

    def active():
        keys = client.call('/Auth/Keys')
        items = keys.get('Items', []) if isinstance(keys, dict) else []
        return [
            k['AccessToken']
            for k in items
            if isinstance(k, dict)
            and k.get('AppName') == READINESS_APP
            and isinstance(k.get('AccessToken'), str)
            and k['AccessToken']
        ]

    tokens = active()
    if kept and kept in tokens:
        return
    if not tokens:
        client.call('/Auth/Keys?' + urllib.parse.urlencode({'app': READINESS_APP}), 'POST', {})
        tokens = active()
    if not tokens:
        raise RuntimeError('Jellyfin did not make a key for NekoServer. Run setup again.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write(path, tokens[0] + '\n', 0o600)
    if kept:
        log("Jellyfin: NekoServer's key there was deleted or replaced, so setup saved the new one.")


def search_and_request_rows(jellyfin, root, apply, wanted):
    """Jellyfin Enhanced's rows (jellyfin_requests.py): a step left for later or one that
    failed is said with why; never one that stops the rest of setup."""
    import jellyfin_requests

    try:
        return jellyfin_requests.connect(jellyfin, root, apply, wanted)
    except SetupRequired as exc:
        return [row(jellyfin_requests.CHECK, 'needs_setup', str(exc))]
    except (RuntimeError, ValueError, TypeError, KeyError) as exc:
        return [
            row(
                jellyfin_requests.CHECK,
                'fail',
                f'Setup could not set up Jellyfin Enhanced, for searching and asking for new films in Jellyfin. {exc}',
            )
        ]


def streamyfin_rows(jellyfin, root, apply, wanted, with_seerr):
    """The Streamyfin plugin's rows (streamyfin_plugin.py), said as Jellyfin Enhanced's are."""
    import streamyfin_plugin

    try:
        return streamyfin_plugin.connect(jellyfin, root, apply, wanted, with_seerr)
    except SetupRequired as exc:
        return [row(streamyfin_plugin.CHECK, 'needs_setup', str(exc))]
    except (RuntimeError, ValueError, TypeError, KeyError) as exc:
        return [row(streamyfin_plugin.CHECK, 'fail', f'Setup could not set up the Streamyfin plugin. {exc}')]


def streaming_rows(jellyfin, root, apply, wanted, with_prowlarr):
    """P2P Stream's rows (p2p_stream.py): streaming in Jellyfin what the server does not have.
    `with_prowlarr`: Prowlarr is one of the apps, so its download sources are used."""
    import p2p_stream

    try:
        return p2p_stream.connect(jellyfin, root, apply, wanted, with_prowlarr)
    except SetupRequired as exc:
        return [row(p2p_stream.CHECK, 'needs_setup', str(exc))]
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        return [row(p2p_stream.CHECK, 'fail', f'Setup could not set up streaming in Jellyfin. {exc}')]


def configure(
    root,
    media,
    apply=False,
    apps=('jellyfin', 'seerr'),
    factory=Client,
    username=input,
    password=getpass.getpass,
    more=None,
    search_and_request=True,
    streamyfin=True,
    streaming=True,
    plugins=True,
):
    """`more`: called with Jellyfin's signed-in client for further libraries (the
    person's own folders, existing_page.libraries); its rows are added to the results.
    `search_and_request`: Jellyfin Enhanced set up and connected to Seerr once Seerr is
    linked (jellyfin_requests.py; onboarding.search_and_request_in_jellyfin).
    `streaming`: P2P Stream set up, to stream what the server does not have
    (p2p_stream.py; onboarding.streaming).
    `plugins`: False changes the libraries only and leaves Seerr's link and Jellyfin's
    plugins as they are (the Media folders page, which must not restart Jellyfin)."""
    if 'jellyfin' not in apps:
        return [row('media_libraries', 'needs_setup', 'The libraries need Jellyfin, which is not one of your apps.')]
    stored = account_store.get({'data_mount': str(root)}, 'jellyfin', verified=True)
    if stored:
        username = lambda _: stored['username']
        password = lambda _: stored['password']
    jf = factory('jellyfin')
    try:
        try:
            results, server_id, ids = jellyfin(jf, media, apply, username, password)
            if more is not None:
                results += more(jf)
            if apply:
                ensure_readiness_key(jf, root)
            # Not during an upgrade: a release put back after it has no Bazarr, and would leave
            # Jellyfin without the subtitles it fetched before.
            if apply and 'bazarr' in apps and not upgrade_unfinished():
                results += subtitles_left_to_bazarr(jf)
        except SetupRequired as exc:
            return [row('jellyfin:setup', 'needs_setup', str(exc))]
        except (RuntimeError, ValueError, TypeError, KeyError, EOFError):
            return [
                row(
                    'jellyfin:setup',
                    'fail',
                    'NekoServer could not set up Jellyfin\'s libraries. Check that Jellyfin is running, then run setup again.',
                )
            ]
        if not plugins:
            return results
        if 'seerr' in apps:
            sr = factory('seerr')
            try:
                try:
                    results += seerr(sr, root, server_id, ids, apply, apps)
                except SetupRequired as exc:
                    results.append(row('seerr:setup', 'needs_setup', str(exc)))
                except (RuntimeError, ValueError, TypeError, KeyError):
                    results.append(
                        row(
                            'seerr:setup',
                            'fail',
                            'NekoServer could not check Seerr\'s link to Jellyfin. Check that Seerr is running, then run setup again.',
                        )
                    )
            finally:
                sr.close()
            results += search_and_request_rows(jf, root, apply, search_and_request)
        # Streamyfin's plugin needs Jellyfin alone; Seerr's address only with Seerr.
        results += streamyfin_rows(jf, root, apply, streamyfin, 'seerr' in apps)
        results += streaming_rows(jf, root, apply, streaming, 'prowlarr' in apps)
        return results
    finally:
        jf.close()
