"""Stream films and shows you do not have, inside Jellyfin (README.md, "Stream what you don't have, in Jellyfin").

P2P Stream (github.com/rejectedwaffle/jellyfin-plugin-p2pstream) is a plugin for Jellyfin
with a torrent engine of its own. Jellyfin's search also finds films and shows the server
does not have; pressing play on one finds a release, starts the torrent, and plays it while
the rest comes in, in any Jellyfin app (the TV apps too). Nothing has to be downloaded
first and nothing is kept after: what is being watched waits in a cache on the media drive
(library/streaming, at most MAX_DISK_GB), and goes once nobody watches it. To keep a film,
ask for it in Seerr as before: Radarr or Sonarr download it into the library.

It finds releases through Prowlarr, as Sonarr and Radarr do: each of Prowlarr's download
sources is one of its Torznab indexers (Prowlarr's own address for that source), Torrentio
among them (prowlarr-definitions/torrentio.yml), and the sites behind Cloudflare through
Byparr. Its own built-in sources are left as the plugin has them.

What it needs that setup cannot make: a free TMDB API key (themoviedb.org, Settings, API),
for looking titles up. When Jellyfin already has a key of yours (its TMDb plugin's settings),
that one is used; otherwise setup asks for it once, at a terminal. It is kept in the plugin's
own settings in Jellyfin.

The torrents go out from this server's home connection, as qBittorrent's do. The plugin
can send them through a VPN only (its settings page, Network): setup leaves that as it is.

Set up with Jellyfin's API the way Streamyfin's plugin is (streamyfin_plugin.py): its
repository added, the plugin installed and Jellyfin restarted for it, then its settings
read whole, NekoServer's values put in, and written back. Switched off
(onboarding.streaming: false), the plugin is neither installed nor changed.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml - only for the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
from pathlib import Path

import jellyfin_requests
from translatable import counted
from media_libraries import SetupRequired, ask_for_library, folders, row
from neko_common import SHARED, app_port, atomic_write, local_opener, media_services, read_settings, safe_path

NAME = 'P2P Stream'
# The plugin's own ID and repository (its manifest.json; it needs Jellyfin 12.4 or later).
GUID = 'fb38a8c4-7fa6-48e6-9c52-c093e7263aff'
REPOSITORY = 'https://raw.githubusercontent.com/rejectedwaffle/jellyfin-plugin-p2pstream/main/manifest.json'
CHECK = 'jellyfin:streaming'
WAITS = 'Until then you cannot stream films and shows you do not have. Your own films and shows play as before'

# Where Jellyfin's container sees the cache of what is being watched (compose/jellyfin.yaml:
# library/streaming on the films' drive) and how much of it may be used.
CACHE = '/data/streaming'
MAX_DISK_GB = 30
# The .strm files of what search and catalogs add: small, with Jellyfin's settings
# (appdata/jellyfin/p2pstream on the SSD).
CATALOG = '/config/p2pstream'
CATALOG_ON_SSD = ('appdata', 'jellyfin', 'p2pstream')
# The two folders in CATALOG the plugin puts search results in (its own defaults), and the
# Jellyfin library made for each, so what is found has somewhere to appear.
LIBRARIES = (('P2P Movies', 'movies', 'Streaming films'), ('P2P Shows', 'tvshows', 'Streaming shows'))

# Prowlarr as Jellyfin's container reaches it, on the apps' own network (compose/*.yaml),
# and as this PC reaches it.
PROWLARR = 'http' + '://prowlarr:9696'
PROWLARR_HERE = f'http://127.0.0.1:{app_port("prowlarr")}'
TMDB_QUESTION = 'tmdb_key'  # its words are in questions.py
# A server with no TMDB key says so to the dashboard, which asks for it (its card on the
# Apps page). The key pasted there waits in a folder of its own in the SSD's secrets,
# readable by root only (shared.json "streaming_key"), for nekoserver-streaming-key.service,
# which gives it to the plugin and removes it then (or once TMDB refuses it). A key that
# could not be given yet stays there for the next setup or upgrade. KEY_OLD is where
# earlier releases put it: a key left there (by hand, or by an older release) is taken too.
NEEDS_KEY = ('reports', 'streaming-needs-key.json')
KEY_FOLDER = tuple(SHARED['streaming_key']['folder'].split('/'))
KEY_WAITING = (*KEY_FOLDER, SHARED['streaming_key']['file'])
KEY_OLD = tuple(SHARED['streaming_key']['old'].split('/'))


def wanted(config):
    """Streaming in Jellyfin is set up: Jellyfin is one of the apps, and it is not switched
    off (onboarding.streaming)."""
    return config.get('onboarding', {}).get('streaming', True) is not False and 'jellyfin' in media_services(config)


# ---- Prowlarr's download sources ------------------------------------------------------------


def prowlarr_key(root):
    """Prowlarr's API key, from its own settings file; None when there is none yet."""
    path = safe_path(Path(root) / 'appdata' / 'prowlarr' / 'config.xml')
    try:
        return ET.parse(path).findtext('ApiKey') or None  # nosec B314  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse - the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
    except (OSError, ET.ParseError):
        return None


def prowlarr_sources(key, opener=None):
    """Prowlarr's download sources that are switched on: [{id, name}]."""
    request = urllib.request.Request(
        PROWLARR_HERE + '/api/v1/indexer', headers={'X-Api-Key': key, 'Accept': 'application/json'}
    )
    try:
        with (opener or local_opener()).open(request, timeout=30) as answer:
            listed = json.loads(answer.read(64_000_000) or b'[]')
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise RuntimeError(
            f'Prowlarr did not say which download sources it has. The error: {exc.__class__.__name__}'
        ) from None
    if not isinstance(listed, list):
        raise RuntimeError('Prowlarr gave no answer setup can read about its download sources.')
    return [
        {'id': s['id'], 'name': str(s.get('name') or s['id'])}
        for s in listed
        if isinstance(s, dict) and isinstance(s.get('id'), int) and s.get('enable', True)
    ]


# What P2P Stream lists each of Prowlarr's sources as (found again by its address, ours();
# the lab's check of real sources reads it, lab/real_sources.py).
INDEXER_NAME = 'Prowlarr: {source}'


def ours(indexer):
    return str((indexer or {}).get('Url', '')).startswith(PROWLARR + '/')


def wanted_indexers(current, sources, key):
    """The plugin's Torznab indexers: one for each of Prowlarr's sources, at Prowlarr's
    own Torznab address for it; any of the person's own (another address) kept as it is."""
    kept = [i for i in current or [] if isinstance(i, dict) and not ours(i)]
    made = [
        {
            'Name': INDEXER_NAME.format(source=s['name']),
            'Url': f'{PROWLARR}/{s["id"]}/api',
            'ApiKey': key,
            'Enabled': True,
        }
        for s in sources
    ]
    return kept + made


# ---- The plugin's settings ------------------------------------------------------------------


def settings_endpoint():
    return f'/Plugins/{GUID}/Configuration'


def wanted_settings(current, sources, key, tmdb=None):
    """The settings with NekoServer's values in, the rest as they were."""
    wanted = {
        **current,
        'DownloadPath': CACHE,
        'CatalogPath': CATALOG,
        # No key (Prowlarr's settings not readable yet): the sources stay as they are. An
        # empty key (Prowlarr switched off): the sources setup made are taken out.
        'Indexers': wanted_indexers(current.get('Indexers'), sources, key)
        if key is not None
        else current.get('Indexers', []),
    }
    # The person's own limit is kept; a new plugin's is set (its own default is the same).
    wanted.setdefault('MaxDiskGb', MAX_DISK_GB)
    if tmdb:
        wanted['TmdbApiKey'] = tmdb
    return wanted


# Jellyfin's own TMDb plugin (built in): a key the person gave it in its settings
# (Dashboard, Plugins, TMDb) is theirs, and streaming uses it rather than asking again.
JELLYFIN_TMDB = 'b8715ed1-6c47-4528-9ad3-f72deb539cd4'


def own_tmdb_key(client):
    """A TMDB key of the person's that Jellyfin already has, or None. Only the person's
    own: Jellyfin's and Seerr's built-in keys belong to those projects, and TMDB gives
    each app its own key, so they are never taken."""
    try:
        settings = client.call(f'/Plugins/{JELLYFIN_TMDB}/Configuration')
    except (RuntimeError, OSError, ValueError):
        return None  # an older Jellyfin, or that plugin taken out
    key = settings.get('TmdbApiKey') if isinstance(settings, dict) else None
    return key.strip() if isinstance(key, str) and key.strip() else None


def ask_tmdb_key(ask=None):
    """The TMDB key, typed in once at a terminal; None when it was left for later."""
    import getpass
    import questions
    import sys

    if ask is False or (ask is None and not sys.stdin.isatty()):
        return None
    try:
        key = (questions.ask(TMDB_QUESTION, ask or getpass.getpass) or '').strip() or None
    except EOFError:
        return None
    # Typed unseen, a wrong paste is caught here: refused, the dashboard keeps asking.
    if key and tmdb_check(key) == REFUSED:
        print(NOT_ACCEPTED)
        return None
    return key


# ---- The libraries its search results go into ----------------------------------------------


def catalog_folders(root):
    """The plugin's two search folders on the SSD, made for Jellyfin's account (the owner of
    Jellyfin's settings folder) when missing."""
    top = safe_path(Path(root).joinpath(*CATALOG_ON_SSD))
    owner = Path(root).joinpath('appdata', 'jellyfin').stat()
    for folder in (top, *(top / name for name, _, _ in LIBRARIES)):
        if not folder.exists():
            folder.mkdir(mode=0o750)
            os.chown(folder, owner.st_uid, owner.st_gid, follow_symlinks=False)


def ensure_libraries(client, root, log):
    """A Jellyfin library for each search folder, when no library has that folder yet.

    Jellyfin skips a library folder that is empty when it scans, and a library made empty
    has no folder of its own in Jellyfin until it is scanned with something in it; the
    plugin's quick scan then never reaches the titles it writes there. So once a library
    was made here, or one lists nothing while its folder holds titles, Jellyfin scans every
    library once (what its "Scan All Libraries" does)."""
    known = {str(path).rstrip('/'): f for f in folders(client) for path in f['Locations']}
    scan = False
    for folder, kind, name in LIBRARIES:
        path = f'{CATALOG}/{folder}'
        if path in known:
            scan = scan or (lists_nothing(client, known[path]) and holds_titles(root, folder))
            continue
        asked = {'name': name, 'collectionType': kind, 'paths': path, 'refreshLibrary': 'false'}
        ask_for_library(client, asked, lambda path=path: library_at(client, path))
        log(f'Jellyfin: setup made the library "{name}" for what you find and stream.')
        scan = True
    if scan:
        client.call('/Library/Refresh', 'POST')
        log('Jellyfin: it looks through its libraries now, so what you find and stream appears in them.')


def library_at(client, path):
    """Jellyfin's library with the folder `path`, once it is added (it has its ID then)."""
    return next((f for f in folders(client) if path in f['Locations'] and f.get('ItemId')), None)


def lists_nothing(client, library):
    """Jellyfin lists no item at all in the library (one without an ID yet: not known)."""
    if not library.get('ItemId'):
        return False
    query = urllib.parse.urlencode({'ParentId': library['ItemId'], 'Recursive': 'true', 'Limit': 0})
    found = client.call('/Items?' + query)
    return isinstance(found, dict) and found.get('TotalRecordCount') == 0


def holds_titles(root, folder):
    """The plugin's search folder on the SSD holds a title (a film's or a show's folder)."""
    place = safe_path(Path(root).joinpath(*CATALOG_ON_SSD, folder))
    return place.is_dir() and any(entry.is_dir() for entry in place.iterdir())


# ---- Setting it up (the step that connects the apps) ----------------------------------------


USES_SOURCES = {
    'one': "Jellyfin: its plugin P2P Stream uses {count} download source of Prowlarr's.",
    'other': "Jellyfin: its plugin P2P Stream uses {count} download sources of Prowlarr's.",
}


def connect(
    client, root, apply, wanted=True, with_prowlarr=True, ask=None, log=print, clock=None, sleep=None, given=None
):
    """The rows for setup's report. `client`: Jellyfin, signed in as its administrator.
    `with_prowlarr`: Prowlarr is one of the apps; a Prowlarr switched off keeps its key
    file, but is never asked.
    `ask`: how the TMDB key is asked (a terminal's getpass when None, and only at one;
    False: never).
    `given`: a TMDB key the person just gave on the dashboard, which replaces any key
    the plugin has. A key pasted there that could not be given then (KEY_WAITING) is
    given here."""
    clock, sleep = clock or time.monotonic, sleep or time.sleep
    if not wanted:
        return switched_off(root, apply)
    plugin = active_plugin(client, apply, log, clock, sleep)
    if plugin is None:
        return [row(CHECK, 'needs_setup', 'Not installed yet. Setup installs P2P Stream in Jellyfin.')]
    if not apply:
        return [row(CHECK, 'pass')]
    current = client.call(settings_endpoint())
    if not isinstance(current, dict):
        raise RuntimeError('Jellyfin gave no answer setup can read about the settings of its plugin P2P Stream.')
    key = prowlarr_key(root) if with_prowlarr else ''
    sources = prowlarr_sources(key) if key else []
    waiting = usable_waiting_key(root, given, log)
    # Asked only when no key is known: P2P Stream's own, then one the person gave Jellyfin.
    tmdb = given or waiting or (None if current.get('TmdbApiKey') else own_tmdb_key(client) or ask_tmdb_key(ask))
    wanted_now = wanted_settings(current, sources, key, tmdb)
    if wanted_now != current:
        client.call(settings_endpoint(), 'POST', wanted_now)
        if with_prowlarr:
            log(counted(len(sources), USES_SOURCES))
    if waiting:
        forget_key(root)
    catalog_folders(root)
    ensure_libraries(client, root, log)
    key_needed(root, not wanted_now.get('TmdbApiKey'))
    return set_up_rows(wanted_now, with_prowlarr, sources)


def switched_off(root, apply):
    """The row of streaming switched off."""
    if apply:
        key_needed(root, False)  # the dashboard stops asking for a key it does not need
    return [row(CHECK, 'pass', 'Switched off in my-config.json ("streaming" under "onboarding").')]


def active_plugin(client, apply, log, clock, sleep):
    """P2P Stream as Jellyfin has it, installed first when `apply`; None in a preview
    that would install it. A plugin that is not active stops the step."""
    plugin = jellyfin_requests.installed(client, GUID)
    if plugin is None:
        if not apply:
            return None
        plugin = jellyfin_requests.install(client, log, clock, sleep, NAME, GUID, REPOSITORY, WAITS)
    if plugin.get('Status') != 'Active':
        raise SetupRequired(
            f'The plugin P2P Stream is not active in Jellyfin. {WAITS}. In Jellyfin, open Dashboard, Plugins to see why, then '
            f'run setup again. (Its state there: {plugin.get("Status") or "none"}.)'
        )
    return plugin


def usable_waiting_key(root, given, log):
    """The TMDB key pasted on the dashboard that could not be given then, unless a key
    was just `given`; one TMDB refuses is said and forgotten."""
    waiting = None if given else waiting_key(root)
    if waiting and tmdb_check(waiting) == REFUSED:
        log(NOT_ACCEPTED)
        forget_key(root)
        waiting = None
    return waiting


def set_up_rows(wanted_now, with_prowlarr, sources):
    """The row once P2P Stream's settings are written."""
    if not wanted_now.get('TmdbApiKey'):
        return [row(CHECK, 'needs_setup', NO_TMDB)]
    if not with_prowlarr:
        return [
            row(CHECK, 'pass', 'Installed. It uses only its own sources, because the download apps are switched off.')
        ]
    if not sources:
        return [row(CHECK, 'pass', 'Installed. It finds films and shows once Prowlarr has download sources.')]
    return [row(CHECK, 'pass')]


NO_TMDB = (
    'Streaming in Jellyfin needs a free key from themoviedb.org (TMDB). Make an account there, then open Settings, API. '
    'Paste the key on the Apps page of the dashboard, or run  sudo bash install.sh  in a terminal and paste it when setup '
    'asks.'
)


def key_needed(root, needed, why=''):
    """Tells the dashboard whether to ask for the TMDB key (NEEDS_KEY), and why the key
    pasted last was not taken."""
    report = safe_path(Path(root).joinpath(*NEEDS_KEY))
    if needed:
        report.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(report, json.dumps({'needed': True, **({'why': why} if why else {})}) + '\n', 0o644)
    else:
        report.unlink(missing_ok=True)


def signed_in(config, factory=None):
    """Jellyfin signed in with its saved administrator login, or None before there is one."""
    import account_store
    import media_libraries

    login = account_store.get(config, 'jellyfin', verified=True)
    if not login:
        return None
    client = (factory or media_libraries.Client)('jellyfin')
    try:
        media_libraries.sign_in(client, login['username'], login['password'])
    except BaseException:
        client.close()
        raise
    return client


def refresh_sources(config, log=print, factory=None, installs=True):
    """After download sources were added in Prowlarr (the indexers step): streaming set up
    as the step that connects Jellyfin sets it up (installed when missing, its two search
    libraries made, the sources brought up to date), signed in with Jellyfin's saved login.
    An upgrade without a terminal (the dashboard's, the update night's) connects nothing
    else, so this is where it gets done there. The TMDB key is never asked here: the step
    that connects Jellyfin asks it at a terminal, and the dashboard otherwise. Never fails
    the step that calls it: what could not be done is said, and done by the next run.
    `installs` False (a dashboard answer, in the middle of the day): a plugin that is
    missing is left to the next setup run, as installing it restarts Jellyfin."""
    root = config['data_mount']
    if not wanted(config):
        key_needed(root, False)
        return
    client = None
    try:
        client = signed_in(config, factory) if prowlarr_key(root) else None
        if client is None or not (installs or jellyfin_requests.installed(client, GUID)):
            return
        with_prowlarr = 'prowlarr' in media_services(config)
        for result in connect(client, root, True, with_prowlarr=with_prowlarr, ask=False, log=log):
            if result.get('status') != 'pass':
                log(f'Streaming in Jellyfin: {result.get("reason")}')
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:  # SetupRequired included
        log(f'Streaming in Jellyfin is not set up yet. Setup tries again the next time it runs. {exc}')
    finally:
        if client is not None:
            client.close()


# One read-only TMDB request that answers 401 for a key TMDB does not know. The short API
# Key goes in its address; the long API Read Access Token (it starts with "eyJ") is
# refused there, and goes in the Authorization header instead.
TMDB_CHECK = 'https://api.themoviedb.org/3/configuration'
REFUSED, ACCEPTED, UNCHECKED = 'refused', 'accepted', 'unchecked'


def tmdb_check(key, send=None):
    """What TMDB says of the key: REFUSED when it does not know it, ACCEPTED, or UNCHECKED
    when it could not be asked (no internet, TMDB busy). An unchecked key is still given,
    and that is said."""
    import outside_request

    if key.startswith('eyJ'):
        happened, status = (send or outside_request.send)(TMDB_CHECK, headers={'Authorization': f'Bearer {key}'})
    else:
        happened, status = (send or outside_request.send)(TMDB_CHECK + '?api_key=' + urllib.parse.quote(key, safe=''))
    if happened == outside_request.ACCEPTED:
        return ACCEPTED
    return REFUSED if happened == outside_request.REFUSED and status == 401 else UNCHECKED


NOT_ACCEPTED = (
    'TMDB did not accept that key, so it was not saved. Copy it again from themoviedb.org (Settings, API, "API Key") and '
    'paste it on the dashboard.'
)
# How often the pasted key is tried while Jellyfin or Prowlarr is busy (restarting, or
# scanning), and the seconds between tries: within the service's time limit (15 minutes).
TRIES, BETWEEN_TRIES = 3, 120


def key_places(root):
    return [safe_path(Path(root).joinpath(*place)) for place in (KEY_WAITING, KEY_OLD)]


def waiting_key(root):
    """The TMDB key pasted on the dashboard (KEY_WAITING, else one left at KEY_OLD), or ''."""
    for place in key_places(root):
        if place.is_file():
            key = place.read_text().strip()
            if key:
                return key
    return ''


def forget_key(root):
    """The pasted key's files removed, once the key is given or TMDB refused it."""
    for place in key_places(root):
        place.unlink(missing_ok=True)


def give_key(config, log=print, factory=None, sleep=None):
    """The TMDB key pasted on the dashboard given to P2P Stream, which is installed first
    when it is not. It is removed once it is given or TMDB refuses it. While Jellyfin or
    Prowlarr is busy it is tried again a few times; after that it is kept, for the next
    setup or upgrade to give, and the dashboard says why. Returns 0 when streaming has its
    key."""
    root = config['data_mount']
    if not wanted(config):
        # Switched off (or Jellyfin taken out): nothing is installed, and nothing is asked.
        forget_key(root)
        key_needed(root, False)
        log('Streaming in Jellyfin is switched off, so the key was not used.')
        return 1
    key = waiting_key(root)
    if not key:
        log('There is no TMDB key to use. Paste it on the dashboard again.')
        return 1
    for attempt in range(TRIES):
        if attempt:
            (sleep or time.sleep)(BETWEEN_TRIES)
        # Read on each try: a key pasted again while Jellyfin was busy is the one given. Gone
        # meanwhile, another job (setup, an upgrade) gave it: it is given again, never ''.
        key = waiting_key(root) or key
        checked, why = given_once(config, root, key, log, factory)
        if checked == REFUSED:
            forget_key(root)
            key_needed(root, True, NOT_ACCEPTED)
            log(NOT_ACCEPTED)
            return 1
        if why is None:
            break
        log(f'Streaming in Jellyfin could not take the key yet. {why}')
    else:
        key_needed(
            root,
            True,
            'Streaming in Jellyfin could not take the key yet. The key is saved, and the next setup or upgrade tries again. To '
            f'try sooner, paste it again in a few minutes. {why}',
        )
        return 1
    forget_key(root)
    if checked == UNCHECKED:
        log(
            'The key is saved, but not checked, because NekoServer could not reach TMDB. If films you do not have never play, '
            'copy the key again from themoviedb.org and paste it again.'
        )
    log('Streaming in Jellyfin has its TMDB key. Try it: search in Jellyfin for a film you do not have.')
    return 0


def given_once(config, root, key, log, factory):
    """One try at giving the key: (what TMDB said of it, None when it was given, else why not)."""
    client = None
    checked = None
    try:
        client = signed_in(config, factory)
        if client is None:
            raise SetupRequired("Jellyfin's login is not saved yet. Run  sudo bash install.sh  first.")
        checked = tmdb_check(key)
        if checked == REFUSED:
            return checked, None
        rows = connect(client, root, True, with_prowlarr='prowlarr' in media_services(config), log=log, given=key)
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:  # SetupRequired included
        return checked, str(exc)
    finally:
        if client is not None:
            client.close()
    left = [str(r.get('reason')) for r in rows if r.get('status') != 'pass']
    return checked, ' '.join(left) or None


if __name__ == '__main__':
    import argparse
    import sys

    parser = argparse.ArgumentParser(description='Streaming in Jellyfin (P2P Stream)')
    parser.add_argument('action', choices=['set-key'], help='give P2P Stream the TMDB key pasted on the dashboard')
    parser.add_argument('--config', required=True)
    sys.exit(give_key(read_settings(parser.parse_args().config)))
