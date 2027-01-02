"""Bazarr, the app that finds subtitles for the films and shows Sonarr and Radarr keep
(SUBTITLES.md): its first settings file, its link to Sonarr and Radarr, its languages and
its sources, and the guard that stops it when an older release is put back.

Bazarr is set up through its own settings API (POST /api/system/settings, form fields
"settings-<section>-<key>"), with the API key NekoServer wrote into its settings file
before its first start. The first run sends everything; a later run sends only the link to
Sonarr and Radarr (NekoServer's own: their addresses and keys), so what the person changes
in Bazarr's own page is kept. The languages are sent again only when the owner changed
them in NekoServer's settings ("languages" under "subtitles").

Facts about Bazarr 1.6.3 that only a run with the real app proves are each kept in one
small function below, with the assumption said in its comment; the real-apps check
(lab/real_apps.py, set_up_bazarr) checks every one of them.
"""

import json
import os
import re
import secrets
import time
from pathlib import Path

import subtitles
from media_libraries import SetupRequired, row
from neko_common import (
    MANAGED_UNIT,
    RECOVERY,
    SOURCES_ADVICE,
    SUBTITLE_APP,
    SUBTITLE_SOURCES,
    SYSTEMD_UNITS,
    app_port,
    atomic_json,
    atomic_write,
    check_units,
    ensure_directory,
    safe_path,
    write_units,
)
from translatable import as_given, counted, filled, listed, number, technical

PORT = app_port(SUBTITLE_APP)
# Bazarr's settings file, inside its data folder (the container's /config).
SETTINGS_FOLDER = 'config'
SETTINGS_FILE = 'config.yaml'
SETTINGS_LIMIT = 256_000
# NekoServer's own record of what it sent Bazarr, beside Bazarr's data (and backed up with it).
RECORD = 'nekoserver-connected.json'
RECORD_FORMAT = 'neko-bazarr-connected-v1'
# Bazarr's API key: 16 random bytes in hex, as Bazarr makes its own (bazarr/app/config.py).
KEY = re.compile(r'[0-9a-f]{32}')
KEY_BYTES = 16
# The name of the language profile NekoServer makes in Bazarr: an identifier kept in
# Bazarr, never reworded or translated (tests/test_names_in_other_apps.py pins it).
PROFILE_NAME = 'NekoServer'
# The subtitle sources that need no account: Wizdom (Hebrew), the subtitles already inside the
# video file, Subvault (English, shows) and YIFY (films, many languages). Sources behind
# Cloudflare are left out.
PROVIDERS = ('wizdom', 'embeddedsubtitles', 'subvault', 'yifysubtitles')
# The only names Bazarr's page is opened under: its port is published on 127.0.0.1 alone
# (compose/bazarr.yaml). With the list empty, Bazarr answers under any name and says so in
# its health list (bazarr/app/host_check.py).
PAGE_NAMES = ('127.0.0.1', 'localhost')
# Bazarr's own weekly backup of its settings and database is switched off: NekoServer's
# nightly app backup and the monthly snapshot copy its whole data folder already
# (APP-BACKUPS.md), so its zips would only be a third copy on the same SSD.
BACKUPS_OFF = 'Manually'
# The report's rows (onboard.py): the link, and Bazarr's own health list (reported only).
CHECK = 'bazarr:connected'
HEALTH_CHECK = 'bazarr:health'
SETTINGS_API = '/api/system/settings'
PROFILES_API = '/api/system/languages/profiles'
HEALTH_API = '/api/system/health'
STATUS_API = '/api/system/status'
NOT_STARTED = (
    "Bazarr hasn't written its settings file yet ({path}), so it can't be connected to Sonarr and Radarr. "
    'Bazarr writes the file when it first starts. Run setup again once Bazarr is running.'
)
NO_KEY = (
    "Bazarr's settings file has no API key NekoServer can read ({setting} in {path}), so Bazarr can't be "
    'connected to Sonarr and Radarr. Run setup again. If this keeps happening, open Bazarr, go to Settings, '
    'General, generate a new API key, then run setup again.'
)
NOT_KEPT = (
    "Bazarr didn't keep a setting NekoServer sent ({setting} was different when read back), so it may not find "
    'subtitles for new films and shows. Open Bazarr on the server, check Settings, Sonarr and Settings, Radarr, '
    'then run setup again.'
)
# Said once Bazarr is connected: what it does now, and where more sources are added.
FINDS = (
    'Bazarr finds {languages} subtitles for your films and shows by itself, from sources that need no account. '
    'To add more sources, open Bazarr from Apps on the dashboard; {guide} says how.'
)
ODD_ANSWER = (
    "Bazarr's answer at {endpoint} isn't in a form NekoServer recognises, so it can't be checked. Run setup "
    'again. If this keeps happening, update Bazarr on the Apps page, then run setup again.'
)
LINK_FAILED = "Couldn't connect Bazarr to Sonarr and Radarr. New subtitles aren't found until it is connected. {reason}"
STILL_STARTING = 'Bazarr is still starting, so it is not connected to Sonarr and Radarr yet. Wait a few minutes, then run setup again.'
# Seconds between the tries: a Bazarr that has just started gives no answer, or an error of its
# own, while it reads the settings and updates its database.
RETRY_AFTER = (5, 10, 20, 30)
PREVIEW = 'Preview: Bazarr would be connected to Sonarr and Radarr.'
# Bazarr's own list of problems, in its own words (each "<what>: <problem>").
PROBLEMS = {
    'one': 'Bazarr reports a problem: {problems}',
    'other': 'Bazarr reports {count} problems: {problems}',
}
PROBLEM = '{what}: {problem}'


def yes(value):
    """A switch as Bazarr's settings form takes it."""
    return 'true' if value else 'false'


# ---- Its first settings file --------------------------------------------------------------


def seed(folder, uid, gid, make_key=secrets.token_hex):
    """Bazarr's settings file, holding only its API key, written before its first start,
    so NekoServer knows the key without starting Bazarr first. Bazarr fills in its own
    defaults around it and keeps the key. A file that is there already (Bazarr's own, or
    the person's) is never touched. True when it was written now.
    Assumption, checked by the real-apps run: Bazarr 1.6.3 starts with such a file and
    keeps its key (bazarr/app/config.py reads config/config.yaml and makes a key only when
    "auth.apikey" is empty)."""
    settings = safe_path(Path(folder) / SETTINGS_FOLDER / SETTINGS_FILE)
    if settings.exists() or settings.is_symlink():
        return False
    ensure_directory(settings.parent, 0o750, uid, gid)
    atomic_write(settings, f'auth:\n  apikey: {make_key(KEY_BYTES)}\n', 0o600)
    os.chown(settings, uid, gid, follow_symlinks=False)
    return True


def auth_key(text):
    """The API key under "auth" in Bazarr's settings file (YAML, as Bazarr writes it: a
    section name at the line's start, its keys indented below), or None. Only the
    "apikey" of the "auth" section counts: the "sonarr" and "radarr" sections hold one too."""
    inside = False
    for line in text.splitlines():
        if line and not line[0].isspace():
            inside = line.rstrip() == 'auth:'
            continue
        found = re.fullmatch(r'\s+apikey:\s*([\'"]?)([0-9a-f]{32})\1\s*', line) if inside else None
        if found:
            return found.group(2)
    return None


def bazarr_key(root):
    """Bazarr's API key, read from its settings file on the SSD."""
    path = safe_path(Path(root) / 'appdata' / SUBTITLE_APP / SETTINGS_FOLDER / SETTINGS_FILE)
    if not path.is_file() or path.is_symlink():
        raise SetupRequired(filled(NOT_STARTED, path=technical(str(path))))
    with open(path, encoding='utf-8', errors='replace') as kept:
        key = auth_key(kept.read(SETTINGS_LIMIT))
    if key is None:
        raise RuntimeError(filled(NO_KEY, setting=technical('auth.apikey'), path=technical(str(path))))
    return key


# ---- What is sent ---------------------------------------------------------------------------


def source_fields(apps, keys):
    """Bazarr's link to Sonarr and Radarr: each one set up is reached by its name on the
    apps' network (as Prowlarr reaches them), with its API key (`keys`: {app: key});
    one not set up is switched off in Bazarr."""
    fields = []
    for app in SUBTITLE_SOURCES:
        here = app in apps
        fields.append((f'settings-general-use_{app}', yes(here)))
        if here:
            fields += [
                (f'settings-{app}-ip', app),
                (f'settings-{app}-port', str(app_port(app))),
                (f'settings-{app}-base_url', '/'),
                (f'settings-{app}-ssl', yes(False)),
                (f'settings-{app}-apikey', keys[app]),
            ]
    return fields


def first_fields():
    """What the first run sends besides: the sources that need no account, the names its page
    answers under, and Bazarr's own weekly backup switched off (BACKUPS_OFF). Never on a
    later run: a person may reach Bazarr under a name of their own by then."""
    return [
        *(('settings-general-enabled_providers', name) for name in PROVIDERS),
        *(('settings-general-allowed_hosts', name) for name in PAGE_NAMES),
        ('settings-backup-frequency', BACKUPS_OFF),
    ]


def profile(profile_id, languages):
    """NekoServer's language profile: each language searched for, the first one first.
    Assumption, checked by the real-apps run: Bazarr 1.6.3 takes a profile in this form
    (the form its own Settings, Languages page sends: bazarr/api/system/settings.py)."""
    items = [
        {
            'id': place,
            'language': code,
            'audio_exclude': 'False',
            'audio_only_include': 'False',
            'hi': 'False',
            'forced': 'False',
        }
        for place, code in enumerate(languages, 1)
    ]
    return {
        'profileId': profile_id,
        'name': PROFILE_NAME,
        'cutoff': None,
        'items': items,
        'mustContain': [],
        'mustNotContain': [],
        'originalFormat': False,
        'tag': None,
    }


def checked_profiles(value):
    """Bazarr's language profiles as its API lists them: a list of objects, each with a
    whole-number profileId and a list of items."""
    if not isinstance(value, list) or not all(
        isinstance(p, dict) and type(p.get('profileId')) is int and isinstance(p.get('items'), list) for p in value
    ):
        raise RuntimeError(filled(ODD_ANSWER, endpoint=technical(PROFILES_API)))
    return value


def our_profile_id(profiles, record):
    """The id of NekoServer's profile: the one it made before (its record, or its name when a try
    was cut off before the record), else a new one."""
    if record is not None:
        return record['profile']
    made = [p['profileId'] for p in profiles if p.get('name') == PROFILE_NAME]
    return made[0] if made else max((p['profileId'] for p in profiles), default=0) + 1


def language_fields(profiles, profile_id, languages):
    """The languages, NekoServer's profile and that profile for every film and show, also
    the ones Sonarr and Radarr have already: a title Bazarr has not seen yet is given the
    default profile when Bazarr first reads it from them. The person's own profiles are
    sent back as they are (Bazarr deletes a profile a save leaves out), and the languages
    they use stay switched on."""
    kept = [p for p in profiles if p['profileId'] != profile_id]
    used = [item.get('language') for p in kept for item in p['items'] if isinstance(item, dict)]
    enabled = dict.fromkeys([*languages, *(code for code in used if isinstance(code, str))])
    fields = [('languages-enabled', code) for code in enabled]
    fields.append(('languages-profiles', json.dumps([*kept, profile(profile_id, languages)])))
    for kind in ('serie', 'movie'):
        fields += [
            (f'settings-general-{kind}_default_enabled', yes(True)),
            (f'settings-general-{kind}_default_profile', str(profile_id)),
        ]
    return fields


# ---- Talking to Bazarr ----------------------------------------------------------------------


def client_for(key, factory=None):
    """A client of Bazarr's API on this computer, with its key."""
    from account_setup import Client

    client = (factory or Client)(SUBTITLE_APP, PORT)
    client.headers['X-API-KEY'] = key
    return client


def send_settings(client, fields):
    """Saves the fields through Bazarr's settings API. It answers 204 when it took them,
    and refuses a wrong value with 400 or 406 (raised by the client)."""
    client.call(SETTINGS_API, 'POST', form=fields, raw=True)


def settings_now(client):
    """Bazarr's settings as its API gives them: {section: {key: value}}."""
    value = client.call(SETTINGS_API)
    if not isinstance(value, dict) or not all(isinstance(value.get(s), dict) for s in ('general', *SUBTITLE_SOURCES)):
        raise RuntimeError(filled(ODD_ANSWER, endpoint=technical(SETTINGS_API)))
    return value


def differs(settings, apps, keys):
    """The first link setting Bazarr does not have as sent, or None. Assumption, checked
    by the real-apps run: Bazarr 1.6.3 gives back the switches as true or false, the port
    as a number and the API keys unmasked."""
    for app in SUBTITLE_SOURCES:
        if settings['general'].get(f'use_{app}') is not (app in apps):
            return f'general.use_{app}'
        if app not in apps:
            continue
        section = settings[app]
        wanted = {'ip': app, 'port': app_port(app), 'apikey': keys[app]}
        for name, value in wanted.items():
            if section.get(name) != value:
                return f'{app}.{name}'
    return None


def read_record(root):
    """What NekoServer last sent Bazarr (RECORD), or None when nothing was sent yet."""
    path = safe_path(Path(root) / 'appdata' / SUBTITLE_APP / RECORD)
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get('format') != RECORD_FORMAT:
        return None
    return value if type(value.get('profile')) is int and isinstance(value.get('languages'), list) else None


def write_record(root, profile_id, languages):
    """What this run sent Bazarr, for the next run (read_record)."""
    atomic_json(
        safe_path(Path(root) / 'appdata' / SUBTITLE_APP / RECORD),
        {'format': RECORD_FORMAT, 'profile': profile_id, 'languages': languages},
    )


def fields_to_send(client, record, apps, keys, languages):
    """(the fields this run sends, the profile id), as the module's top says: the link
    always, the sources on the first run, the languages on the first run and when the
    owner changed them since."""
    fields = source_fields(apps, keys)
    if record is None:
        fields += first_fields()
    if record is not None and record.get('languages') == languages:
        return fields, record['profile']
    profiles = checked_profiles(client.call(PROFILES_API))
    profile_id = our_profile_id(profiles, record)
    return fields + language_fields(profiles, profile_id, languages), profile_id


def connect(client, root, apps, config, key_of):
    """Bazarr linked to Sonarr and Radarr (and, the first time, given its languages and
    sources), read back. Returns the languages it was given."""
    keys = {app: key_of(root, app) for app in SUBTITLE_SOURCES if app in apps}
    languages = subtitles.subtitle_languages(config)
    record = read_record(root)
    fields, profile_id = fields_to_send(client, record, apps, keys, languages)
    send_settings(client, fields)
    wrong = differs(settings_now(client), apps, keys)
    if wrong:
        raise RuntimeError(filled(NOT_KEPT, setting=technical(wrong)))
    write_record(root, profile_id, languages)
    return languages


def connect_when_ready(connecting, pause=time.sleep):
    """`connecting`, tried again while Bazarr gives no answer or a server error; SetupRequired when
    it still does after the last try."""
    from account_setup import HTTPFailure, answered

    for seconds in (*RETRY_AFTER, None):
        try:
            return connecting()
        except HTTPFailure as exc:
            if answered(exc):
                raise
            if seconds is None:
                raise SetupRequired(STILL_STARTING) from exc
        pause(seconds)


# ---- Health ---------------------------------------------------------------------------------


def health_rows(client):
    """Bazarr's own list of problems, as a row the report shows but never counts
    (media_readiness.REPORTED_ONLY): a subtitle not found is not one of them, and a
    problem Bazarr lists (a source paused for a while) never holds setup up. Bazarr's
    own words are shown as they are. Assumption, checked by the real-apps run: Bazarr
    1.6.3 answers {"data": [{"object": ..., "issue": ...}]}."""
    value = client.call(HEALTH_API)
    issues = value.get('data') if isinstance(value, dict) else None
    if not isinstance(issues, list):
        return [row(HEALTH_CHECK, 'needs_setup', filled(ODD_ANSWER, endpoint=technical(HEALTH_API)))]
    said = [
        filled(PROBLEM, what=as_given(str(item.get('object'))), problem=as_given(str(item.get('issue'))))
        for item in issues
        if isinstance(item, dict)
    ]
    if not said:
        return [row(HEALTH_CHECK, 'pass')]
    reported = counted(len(said), PROBLEMS, count=number(len(said)), problems=listed(said, 'plain'))
    return [row(HEALTH_CHECK, 'needs_setup', reported[:600])]


# ---- The connecting step (onboard.py) ------------------------------------------------------


def configure(root, apply, apps, config, factory=None, key_of=None):
    """Bazarr's rows for the connecting step's report: linked to Sonarr and Radarr,
    and its health. Nothing is sent without `apply` (a look only)."""
    if SUBTITLE_APP not in apps:
        return []
    from seerr_providers import app_key

    client = None
    try:
        client = client_for(bazarr_key(root), factory)
        if not apply:
            return [row(CHECK, 'needs_setup', PREVIEW)]
        languages = connect_when_ready(lambda: connect(client, root, apps, config, key_of or app_key))
        print(filled(FINDS, languages=subtitles.languages_said(languages), guide=technical('SUBTITLES.md')))
        print(SOURCES_ADVICE)
        return [row(CHECK, 'pass'), *health_rows(client)]
    except SetupRequired as exc:
        return [row(CHECK, 'needs_setup', str(exc))]
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        return [row(CHECK, 'fail', filled(LINK_FAILED, reason=str(exc)))]
    finally:
        if client is not None:
            client.close()


# ---- The way back to an older release ------------------------------------------------------

# A release from before Bazarr does not know it: put back after a failed upgrade, it would
# leave Bazarr's container running with nothing looking after it (no backup, no update, no
# card). Every release's way back (upgrade.py go_back, the same since 1.2.5) first writes
# "going_back" into the upgrade's record, then switches off every NekoServer service the
# newer release added (added_units). This guard is such a service: switched off then, it
# stops Bazarr. At any other stop (a shutdown, a restart) the record does not say so, and
# Bazarr is left alone.
GUARD = 'nekoserver-subtitles-guard.service'
NOT_PLAIN = (
    "The apps drive's folder ({folder}) has characters the subtitles guard can't use, so it isn't set up. "
    'Use a folder name made of letters, numbers, dots, dashes and underscores, then run setup again.'
)
UPGRADE_RECORD = RECOVERY['upgrade'][0]
PLAIN_PATH = re.compile(r'/[A-Za-z0-9/._-]+')


def guard_unit(data):
    """The guard's unit file, for the app SSD at `data`."""
    compose = Path(data) / 'compose' / SUBTITLE_APP / 'compose.yaml'
    if not PLAIN_PATH.fullmatch(str(compose)) or not PLAIN_PATH.fullmatch(str(UPGRADE_RECORD)):
        raise RuntimeError(filled(NOT_PLAIN, folder=technical(str(data))))
    stop = (
        f"grep -qsE 'phase.: *.going_back' {UPGRADE_RECORD} && "
        f'exec docker compose -f {compose} -p neko-{SUBTITLE_APP} down'
    )
    return (
        f'{MANAGED_UNIT}subtitles: stops Bazarr when an older release is put back\n'
        'After=docker.service\n'
        '[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/true\n'
        f'ExecStop=-/bin/sh -c "{stop}"\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )


def keep_guard(data, run):
    """The guard written and started (setup runs as root), before Bazarr first starts."""
    units = {GUARD: guard_unit(data)}
    check_units(units, 'subtitles guard')
    write_units(units)
    for command in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', GUARD]):
        run(command, check=True, capture_output=True, text=True, timeout=60)


def drop_guard(run, log=print):
    """The guard removed, with Bazarr left out (the subtitles switched off)."""
    from modules._schedules import remove

    remove([SYSTEMD_UNITS / GUARD], run, log)
