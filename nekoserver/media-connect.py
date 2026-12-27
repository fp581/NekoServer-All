#!/usr/bin/env python3
"""NekoServer media onboarding. Local API only; no secret persistence.

Loads provider schema from running apps. Does not download media or modify libraries.
"""

import argparse
import copy
import getpass
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml - only for the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
from pathlib import Path
from neko_common import (
    SOURCES_ADVICE,
    app_named,
    atomic_write,
    checked_run,
    compose_image_override,
    read_settings,
    LOCATIONS,
    app_ports,
    app_wanted,
    files_root,
    listed_media_apps,
    safe_path,
    local_opener,
    checked_settings,
    default_settings,
    music_library,
    remember_answer,
)
import custom_indexers
import existing_media
import qbit_setup
import questions
import account_store
import setup_progress
from neko_common import mounted_here
import translatable
from translatable import filled, technical

# The most one request to an app may take, its answer read whole: Prowlarr's catalogue,
# the biggest, comes in a few seconds; an app answering a byte at a time never ends.
REQUEST_TIME_LIMIT = 120
OPENER = local_opener(seconds=REQUEST_TIME_LIMIT)

PORTS = app_ports(('prowlarr', 'sonarr', 'radarr', 'lidarr'))
API_VERSIONS = {'prowlarr': 'v1', 'sonarr': 'v3', 'radarr': 'v3', 'lidarr': 'v1'}


def in_docker(app):
    """How the apps reach each other: by container name, inside Docker's own network on this
    computer. Nothing outside the server travels this way, so plain HTTP is right here (the
    apps offer nothing else there); what leaves the server goes through Tailscale's HTTPS."""
    return 'http' + '://' + app + ':' + str(PORTS[app])


PROWLARR_URL = in_docker('prowlarr')
APPLICATIONS = '/applications'
DOWNLOAD_CLIENTS = '/downloadclient'
TEST = '/test'  # an Arr app's or Prowlarr's check of a connection before it is saved
CLIENTS_STEP = 'download clients'  # the step's name in setup's messages


def app_key(app, root):
    config = safe_path(Path(root) / 'appdata' / app / 'config.xml')
    if not config.is_file() or config.is_symlink():
        raise RuntimeError(f'{app}: missing configuration at {config}; start its container first')
    try:
        key = ET.parse(config).findtext('ApiKey')  # nosec B314  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse - the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
    except (ET.ParseError, OSError):
        raise RuntimeError(f'{app}: configuration XML unreadable') from None
    if not key:
        raise RuntimeError(f'{app}: no API key found')
    return key


RESPONSE_LIMIT = 64_000_000
# The qBittorrent download-client field that holds the category, per app (one list,
# shared with the health audit).
CATEGORY_FIELDS = qbit_setup.CATEGORY_FIELDS


# How much of a refusal's body is read for its reason, and how much of the reason is shown.
REASON_READ = 65536
REASON_SHOWN = 300


def sent_values(payload):
    """Every text this request sent (a provider's key or password among them)."""
    if isinstance(payload, dict):
        return [value for item in payload.values() for value in sent_values(item)]
    if isinstance(payload, list):
        return [value for item in payload for value in sent_values(item)]
    return [payload] if isinstance(payload, str) and len(payload) >= 4 else []


def refused_because(exc, payload, key=''):
    """Why the app refused a request, in its own words: Prowlarr and the other apps answer
    a refused one with a list of {propertyName, errorMessage, attemptedValue} ("Unable to
    access eztvx.to, blocked by CloudFlare Protection."). Only the messages are kept,
    with any value the request sent (its API key too) cut out. Empty when the body says
    nothing usable."""
    try:
        rows = json.loads(exc.read(REASON_READ) or b'null')
    except (OSError, ValueError):
        return ''
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return ''
    said = [str(row['errorMessage']).strip() for row in rows if isinstance(row, dict) and row.get('errorMessage')]
    text = ' '.join(dict.fromkeys(line for line in said if line))
    for value in sent_values([payload, key]):
        text = text.replace(value, '(hidden)')
    return text[:REASON_SHOWN]


def request(app, key, endpoint, method='GET', payload=None, timeout=12):
    if app not in PORTS or not endpoint.startswith('/'):
        raise ValueError('Unknown application or unsafe endpoint')
    url = f"http://127.0.0.1:{PORTS[app]}/api/{API_VERSIONS[app]}{endpoint}"
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={'X-Api-Key': key, 'Content-Type': 'application/json', 'Accept': 'application/json'},
    )
    try:
        with OPENER.open(req, timeout=timeout) as response:
            # Prowlarr's indexer catalogue (/indexer/schema) is several MB and grows;
            # a cut-off answer is not JSON ("Expecting value: line 108710 ...").
            content = response.read(RESPONSE_LIMIT + 1)
            if len(content) > RESPONSE_LIMIT:
                raise RuntimeError(f'{app} {endpoint}: the answer is larger than {RESPONSE_LIMIT // 1_000_000} MB')
            try:
                return json.loads(content) if content.strip() else {}
            except ValueError:
                raise RuntimeError(ODD_ANSWER.format(app=app, endpoint=endpoint)) from None
    except urllib.error.HTTPError as exc:
        # The body is never printed as it is (a provider might echo a secret); only the
        # app's own words for why it refused, with what this request sent cut out of them.
        code = exc.code
        reason = refused_because(exc, payload, key)
        exc.close()
        raise RuntimeError(f'{app} {endpoint}: HTTP {code}' + (f': {reason}' if reason else '')) from None
    except urllib.error.URLError:
        raise RuntimeError(f'{app} {endpoint}: unavailable on localhost') from None
    except TimeoutError:
        raise RuntimeError(
            f'{app} {endpoint}: no whole answer within {min(timeout, REQUEST_TIME_LIMIT)} seconds. Check that {app} runs '
            f'(sudo docker ps shows it "healthy"), then run setup again'
        ) from None


ODD_ANSWER = (
    '{app} {endpoint}: the app answered with something that is not what its API gives (a web page, or another '
    'program on its port?); check that {app} runs and is up to date'
)


def listed(app, key, endpoint):
    """A list the app keeps (its download clients, its root folders...): a JSON list of
    objects. Anything else is said plainly, never as a Python error that stops setup."""
    items = request(app, key, endpoint)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise RuntimeError(ODD_ANSWER.format(app=app, endpoint=endpoint))
    return items


def field_set(fields, name, value):
    for field in fields:
        if field.get('name', '').lower() == name.lower():
            field['value'] = value
            return True
    return False


def prepared(selected, profiles):
    """A new indexer from Prowlarr's catalogue entry, ready to save: switched on, and in
    an app profile (the catalogue leaves the profile at 0, which Prowlarr refuses). The
    profile Prowlarr made itself ("Standard") is preferred, else the first one."""
    ids = [p for p in profiles if isinstance(p, dict) and isinstance(p.get('id'), int) and p['id'] > 0]
    if not ids:
        raise RuntimeError(
            'Prowlarr has no app profile to put the indexer in; open Prowlarr '
            '(Settings, Apps, Sync Profiles), add one, and run setup again'
        )
    profile = next((p for p in ids if p.get('name') == 'Standard'), ids[0])
    entry = copy.deepcopy(selected)
    entry['appProfileId'] = profile['id']
    entry['enable'] = True
    return entry


INDEXER_ADVICE = SOURCES_ADVICE
# The indexers NekoServer may offer as "Recommended": names from Prowlarr's own catalogue,
# kept as data, not code. Every name in it was approved by the person who ships
# NekoServer; one that Prowlarr no longer has is left out without a word.
RECOMMENDED_FILE = Path(__file__).resolve().parent / 'recommended-indexers.json'
# The values of an indexer that are a login: asked for hidden, and a reason to prepare
# the provider's account first.
AUTH_FIELDS = ('apikey', 'username', 'password', 'passkey', 'cookie')
SECRET_WORDS = ('password', 'key', 'cookie', 'pass')


def indexer_name(schema):
    return str(schema.get('name') or schema.get('implementationName') or schema.get('implementation'))


def indexer_note(schema):
    """What Prowlarr says about a catalogue entry, in a few words: public or private
    (needs an account), its language, torrents or Usenet. A definition NekoServer ships
    (custom_indexers.py) has its own one line."""
    own = custom_indexers.note(schema)
    if own:
        return own
    privacy = {'public': 'public', 'semiPrivate': 'needs a free account', 'private': 'private: needs an account'}
    words = [privacy.get(schema.get('privacy')), schema.get('language'), schema.get('protocol')]
    said = translatable.listed([str(word) for word in words if word], 'plain')
    described = str(schema.get('description') or '').strip()
    both = filled('{facts}. {about}', facts=said, about=described) if said and described else said or described
    return both[:200]


def recommended_names(path=RECOMMENDED_FILE):
    """The names in the recommended file, lower-cased; none when it is missing or broken."""
    try:
        listed = json.loads(Path(path).read_text()).get('indexers', [])
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(listed, list):
        return []
    return [str(name).casefold() for name in listed if isinstance(name, str) and name.strip()]


def recommended_among(schemas, names):
    """The numbers (from 1) of the catalogue entries that are recommended: an entry whose
    name or definition name is in the list. A listed name the catalogue lacks is left out."""
    wanted = set(names)
    return [
        number
        for number, schema in enumerate(schemas, 1)
        if indexer_name(schema).casefold() in wanted or str(schema.get('definitionName', '')).casefold() in wanted
    ]


def chosen_numbers(text, count, recommended=()):
    """The numbers a person typed, in order and once each: "1 4 7", "1,4,7", "1-5", or "r"
    for the recommended ones. None when a part of it is not a number from 1 to `count`."""
    found = []
    for part in text.replace(',', ' ').split():
        if part.lower() == 'r' and recommended:
            found += recommended
            continue
        first, dash, last = part.partition('-')
        if not first.isdecimal() or (dash and not last.isdecimal()):
            return None
        low, high = int(first), int(last) if dash else int(first)
        if not 1 <= low <= high <= count:
            return None
        found += range(low, high + 1)
    return list(dict.fromkeys(found))


def ticked_ones(matches, recommended, existing):
    """The rows ticked when the list opens: the
    recommended ones the live catalogue has, and the sources Prowlarr has already, so
    Continue (or Enter alone) accepts them."""
    have = {(row.get('implementation'), row.get('name')) for row in existing or []}
    there = [n for n, schema in enumerate(matches, 1) if (schema.get('implementation'), schema.get('name')) in have]
    return list(dict.fromkeys([*recommended, *there]))


def chosen_indexers(schemas, names, ask=None, attempts=3, existing=()):
    """The catalogue entries to add: several at once, once Prowlarr is running (after the
    install: like the Tailscale sign-in, the one question allowed then, as it needs
    Prowlarr). In the terminal, a filter by name, then the numbered list and numbers typed
    together ("1 4 7", "1-5", "r"); Enter alone takes the ones ticked: the recommended and
    the ones Prowlarr has (`existing`). In the setup window the same list is one page with
    a search box, a tick box on every row with those ticked, a count of the ticked ones,
    and one button for the recommended ones. Empty when none is chosen (Continue without
    sources, Ctrl+D)."""
    ask = ask or input
    query = questions.ask('source_filter', ask).strip().casefold()
    matches = [schema for schema in schemas if query in indexer_name(schema).casefold()]
    if not matches:
        print('No download source matches that name.')
        return []
    recommended = recommended_among(matches, names)
    ticked = ticked_ones(matches, recommended, existing)
    items = [{'label': indexer_name(schema), 'note': indexer_note(schema)} for schema in matches]
    show_indexers(items, recommended, ticked)
    page = setup_progress.page(
        'pick',
        {'choice': ''},
        what='Choose download sources',
        items=items,
        multiple=True,
        skip_label='Continue without sources',
        recommended=recommended,
        ticked=ticked,
        advice=INDEXER_ADVICE,
    )
    with page:
        setup_progress.page_asks('choice')
        return picked_indexers(matches, recommended, ticked, ask, attempts)


def show_indexers(items, recommended, ticked):
    """The numbered list of indexers, with the recommended and the ticked ones named."""
    for number, item in enumerate(items, 1):
        print(f" {number:3d}. {item['label']}" + (f"  ({item['note']})" if item['note'] else ''))
    if recommended:
        print(
            filled(
                'Recommended (r): {sources}',
                sources=translatable.listed([items[n - 1]['label'] for n in recommended], 'plain'),
            )
        )
    print(INDEXER_ADVICE)
    if ticked:
        print(
            filled(
                'Selected already (Enter alone takes them): {sources}',
                sources=translatable.listed([items[n - 1]['label'] for n in ticked], 'plain'),
            )
        )


def picked_indexers(matches, recommended, ticked, ask, attempts):
    """The numbers typed for chosen_indexers, as catalogue entries; empty on Ctrl+D."""
    question = PICK_QUESTIONS[(bool(recommended), bool(ticked))]
    for _ in range(attempts):
        try:
            answer = ask(question).strip()
        except EOFError:
            print()
            return []
        numbers = ticked if not answer else chosen_numbers(answer, len(matches), recommended)
        if numbers is not None:
            return [matches[number - 1] for number in numbers]
        print(filled('Type numbers from 1 to {last}, such as 1 4 7 or 1-5, or press Enter to skip.', last=len(matches)))
    return []


# The terminal's question for the list of sources, by (there are recommended ones, some
# are selected already): Enter alone takes the selected ones, or skips.
PICK_QUESTIONS = {
    (
        True,
        True,
    ): 'Numbers to add, such as 1 4 7 or 1-5, or r for the recommended ones (Enter alone takes the selected ones): ',
    (True, False): 'Numbers to add, such as 1 4 7 or 1-5, or r for the recommended ones (Enter alone skips): ',
    (False, True): 'Numbers to add, such as 1 4 7 or 1-5 (Enter alone takes the selected ones): ',
    (False, False): 'Numbers to add, such as 1 4 7 or 1-5 (Enter alone skips): ',
}


def asked_fields(entry):
    """The values an indexer asks a person for: the required ones and its login."""
    rows = []
    for field in entry.get('fields', []):
        name = field.get('name', '')
        if not name or field.get('hidden') or field.get('type') in ('tag',):
            continue
        if not field.get('required', False) and name.lower() not in ('baseurl', *AUTH_FIELDS):
            continue
        rows.append(
            {
                'key': name,
                'label': str(field.get('label') or name),
                'secret': any(word in name.lower() for word in SECRET_WORDS),
            }
        )
    return rows


def needs_login(entry):
    """The source asks for an account of its own (a user name, a password, a key)."""
    return any(row['key'].lower() in AUTH_FIELDS for row in asked_fields(entry))


def fill_fields(entry):
    """Ask for the indexer's values, each kept only when something was typed. In the setup
    window they are one small form (hidden fields for the login); in the terminal they
    are asked one after the other. EOFError when the form is left (Skip {source}, Ctrl+D):
    this indexer is skipped, the others are not."""
    rows = asked_fields(entry)
    if not rows:
        return
    name = indexer_name(entry)
    page = setup_progress.page(
        'fields',
        {row['key']: '' for row in rows},
        what=filled('{source} needs these details', source=name),
        rows=rows,
        skip_label=filled('Skip {source}', source=name),
    )
    with page:
        for row in rows:
            ask = getpass.getpass if row['secret'] else input
            value = setup_progress.page_field(row['key'], ask, f"{row['label']} (Enter alone keeps its default): ")
            if value:
                field_set(entry['fields'], row['key'], value)


def provider_account_ready(entry, config):
    """An indexer with a login of its own: the person gets the provider's account ready
    first (its site, its verification). False when they left that for later."""
    import guided_setup
    from types import SimpleNamespace

    if config is None or not needs_login(entry):
        return True
    ctx = SimpleNamespace(config=config, apply=True)
    done = guided_setup.checkpoint(
        ctx,
        'Prepare the selected provider account: ' + indexer_name(entry),
        [
            'In Prowlarr, read the selected provider definition and its own account requirements.',
            'If required, open that provider from its documented link, sign in/register on its own site, '
            'and finish any email verification or challenge there.',
            'Keep the required provider API key/credentials ready. After confirming here, '
            'enter the requested values (what you type is not shown).',
            INDEXER_ADVICE,
        ],
        [('url', 'http://127.0.0.1:9696/')],
        logins=['prowlarr'],
        ask='source_account_ready',
        values={'source': indexer_name(entry)},
    )
    return done or not guided_setup.interactive(ctx)


def finished_in_prowlarr(entry, key, config):
    """A rejected indexer finished by hand in Prowlarr's own page (a challenge, a field
    only its page has): True when Prowlarr has it afterwards."""
    import guided_setup
    from types import SimpleNamespace

    def present():
        return any(
            row.get('name') == entry.get('name') and row.get('implementation') == entry.get('implementation')
            for row in listed('prowlarr', key, INDEXERS)
        )

    return guided_setup.checkpoint(
        SimpleNamespace(config=config, apply=True),
        'Complete rejected provider setup in Prowlarr',
        [
            'Sign into Prowlarr, finish any provider fields/verification or challenge, '
            'test the provider connection and save this selected indexer.',
            'Return and confirm yes. The installer checks that the selected provider was saved. '
            'A real acquisition/import/playback still needs its separate test.',
        ],
        [('url', 'http://127.0.0.1:9696/')],
        verify=present,
        logins=['prowlarr'],
        ask='source_saved',
        values={'source': indexer_name(entry)},
    )


# Prowlarr's list of indexers, in its API.
INDEXERS = '/indexer'
# How often one rejected indexer is tried again before it is left for Prowlarr's own page.
INDEXER_RETRIES = 3


def add_indexer(selected, key, profiles, apply, config):
    """One chosen indexer: its values asked for, then created in Prowlarr. Returns
    ('added', its name), ('skipped', why) or ('rejected', Prowlarr's reason). A rejected
    one shows the reason with "Retry this step" (its values are asked for again, as a
    mistyped key is the usual cause), then can be finished in Prowlarr's own page."""
    import guided_setup

    name = indexer_name(selected)
    entry = prepared(selected, profiles)
    if apply and not provider_account_ready(entry, config):
        return 'skipped', 'its provider account is not ready yet'
    for tried in range(INDEXER_RETRIES + 1):
        outcome, reason = indexer_tried(entry, name, key, apply)
        if outcome:
            return outcome, reason
        row = {'answer': 'yes', 'title': name, 'reason': 'Prowlarr refused it: ' + reason, 'fix': None}
        if tried >= INDEXER_RETRIES or guided_setup.retry_question([row], leave='no') != 'yes':
            break
        entry = prepared(selected, profiles)  # its values are typed again
    print('Open Prowlarr UI if this indexer requires additional fields or challenge handling.')
    if config is not None and finished_in_prowlarr(entry, key, config):
        return 'added', name
    return 'rejected', reason


def indexer_tried(entry, name, key, apply):
    """One try of add_indexer: its values asked for, then the indexer created. Returns
    (outcome, said) when that ends it, or (None, Prowlarr's reason) when Prowlarr refused it."""
    try:
        fill_fields(entry)
    except EOFError:
        print()
        return 'skipped', 'left for later'
    print('Selected:', name, '| action:', 'create' if apply else 'PREVIEW ONLY')
    if not apply:
        return 'skipped', 'preview only'
    try:
        result = created_indexer(entry, name, key)
    except RuntimeError as exc:
        print('Rejected by Prowlarr:', str(exc))
        return None, str(exc)
    print('Created indexer:', result.get('name', '(unnamed)'))
    return 'added', str(result.get('name') or name)


def created_indexer(entry, name, key):
    """The indexer made in Prowlarr. A site Cloudflare guards ("blocked by CloudFlare
    Protection") is tried once more through Byparr, and added through it even when
    Cloudflare turns Byparr away this time. A source without a login of its own (so no
    key that could be wrong) that does not answer right now is added all the same too.
    Prowlarr tests a new source by visiting it (through Byparr, a browser's visit: half
    a minute or more), so the request may take that long."""
    try:
        return request('prowlarr', key, INDEXERS, 'POST', entry, REQUEST_TIME_LIMIT)
    except RuntimeError as exc:
        reason = exc
    cloudflare = blocked_by_cloudflare(str(reason))
    tag = cloudflare_tag(key) if cloudflare else None
    # Prowlarr's words when the source did not answer its test now (down, slow, or limiting).
    down = any(words in str(reason).lower() for words in ('unable to connect to indexer', 'too many requests'))
    if tag is None and (cloudflare or needs_login(entry) or not down):
        raise reason
    if tag is not None and tag not in entry.get('tags', []):
        print(f'{name}: Cloudflare guards this site; trying again through Byparr')
        entry['tags'] = [*entry.get('tags', []), tag]
        try:
            return request('prowlarr', key, INDEXERS, 'POST', entry, REQUEST_TIME_LIMIT)
        except RuntimeError as exc:
            reason = exc
    # The site did not answer now, or Cloudflare turned Byparr away (it is stricter with
    # some connections, and Byparr may still be starting); a site already opened through
    # Byparr comes here at once. The source is added all the same: Prowlarr tries it again
    # at every search, so it is not left to be added by hand.
    made = next((row for row in listed('prowlarr', key, INDEXERS) if already_there([row], entry)), None)
    if made is not None:
        return made  # Prowlarr finished saving it after all
    # Prowlarr tests a source it creates switched on, and refuses one that fails even
    # with forceSave; one created switched off is not tested, nor is switching it on
    # with forceSave (Prowlarr's ProviderControllerBase).
    made = request('prowlarr', key, INDEXERS, 'POST', {**entry, 'enable': False}, REQUEST_TIME_LIMIT)
    made = request(
        'prowlarr',
        key,
        f'{INDEXERS}/{made.get("id")}' + FORCE_SAVE,
        'PUT',
        {**entry, 'id': made.get('id'), 'enable': True},
    )
    how = ' through Byparr' if tag is not None else ''
    print(f'{name}: not reached{how} yet ({reason}); added anyway, and Prowlarr tries it again by itself')
    return made


# ---- Sites behind Cloudflare --------------------------------------------------------------
# Some download sites (EZTV, one of the recommended ones) answer only a real browser:
# Cloudflare shows anything else a challenge page, and Prowlarr gives up on the site.
# Byparr (compose/prowlarr.yaml, beside Prowlarr) opens such pages as a browser would.
# Prowlarr uses it as its "FlareSolverr" proxy, for the sources that carry the proxy's
# tag, so it is given only to the sites Cloudflare guards: every other site is reached
# directly. Sonarr, Radarr and Lidarr get their sources from Prowlarr, and
# Seerr asks Sonarr and Radarr, so this is the one place it is needed.

BYPARR_URL = 'http' + '://byparr:8191/'  # on Prowlarr and Byparr's own network (compose/prowlarr.yaml)
# The tag kept in Prowlarr that gives a source the proxy: found again by it on each run, so
# an identifier, never reworded or translated (tests/test_names_in_other_apps.py pins it).
CLOUDFLARE_TAG = 'cloudflare'
PROXIES = '/indexerproxy'
PROXY_KIND = 'FlareSolverr'  # Prowlarr's name for a proxy that answers as FlareSolverr does


# Saved even when Prowlarr's own test of it fails (its providers' API).
FORCE_SAVE = '?forceSave=true'


def blocked_by_cloudflare(reason):
    """Prowlarr's words for a site Cloudflare guards: "blocked by CloudFlare Protection",
    or, when Prowlarr already sent it to FlareSolverr (Byparr) by itself and Cloudflare
    turned that away, "Empty cookies returned by FlareSolverr" (The Pirate Bay, say)."""
    reason = reason.lower()
    return 'cloudflare' in reason or 'flaresolverr' in reason


# Byparr starts its browser after Prowlarr starts it: until then it answers Prowlarr's
# test of the proxy with "408 RequestTimeout", even with forceSave. Tried this often, this
# far apart (a minute in all), before the sites behind Cloudflare are left as they are:
# without it, one site can be left out while the next, a moment later, works.
BYPARR_TRIES = 5
BYPARR_WAIT = 15  # seconds
wait = time.sleep


def byparr_starting(reason):
    """Prowlarr's words when Byparr is not answering yet (its browser still starting)."""
    reason = reason.lower()
    return 'requesttimeout' in reason or 'unable to connect to proxy' in reason


def saved_proxy(key, proxy):
    """Prowlarr's proxy for Byparr, saved without Prowlarr's test of the sites
    (forceSave), and tried again while Byparr is still starting."""
    for attempt in range(1, BYPARR_TRIES + 1):
        try:
            return request('prowlarr', key, PROXIES + FORCE_SAVE, 'POST', proxy, REQUEST_TIME_LIMIT)
        except RuntimeError as exc:
            if attempt == BYPARR_TRIES or not byparr_starting(str(exc)):
                raise
            print(f'Prowlarr: Byparr is still starting; trying again in {BYPARR_WAIT} seconds')
            wait(BYPARR_WAIT)


def cloudflare_tag(key):
    """The tag that sends a source through Byparr, with Prowlarr's proxy for it made when
    there is none. A FlareSolverr proxy of the person's own is used as it is (its first
    tag). None when there is no proxy to send it to (Byparr not running: said why)."""
    try:
        proxies = [p for p in listed('prowlarr', key, PROXIES) if p.get('implementation') == PROXY_KIND]
        if proxies:
            tags = proxies[0].get('tags') or []
            return tags[0] if tags else None  # an untagged proxy is used for every site already
        tags = listed('prowlarr', key, '/tag')
        tag = next((t for t in tags if t.get('label') == CLOUDFLARE_TAG), None)
        if tag is None:
            tag = request('prowlarr', key, '/tag', 'POST', {'label': CLOUDFLARE_TAG})
        schema = next(s for s in listed('prowlarr', key, PROXIES + '/schema') if s.get('implementation') == PROXY_KIND)
        proxy = copy.deepcopy(schema)
        proxy['name'] = 'Byparr (sites behind Cloudflare)'
        proxy['tags'] = [tag['id']]
        if not field_set(proxy.get('fields', []), 'host', BYPARR_URL):
            raise RuntimeError('Prowlarr\'s FlareSolverr proxy has no "host" setting')
        saved_proxy(key, proxy)
        print('Prowlarr: sites behind Cloudflare are opened through Byparr from now on')
        return tag['id']
    except (RuntimeError, StopIteration, KeyError, TypeError) as exc:
        print(f'Prowlarr: Byparr could not be set up for sites behind Cloudflare ({exc}); they stay as they are')
        return None


# The sources an upgrade has tried once for Cloudflare (by name), so each is visited once.
CLOUDFLARE_CHECKED = ('appdata', 'prowlarr', 'nekoserver-cloudflare-checked.json')


def unblock_existing(key, existing, root=None):
    """Sources added before (a rerun, an upgrade) that Cloudflare turns away: the Byparr
    tag added. Tried: the ones Prowlarr marks as failing, and, once each, every one not
    tried yet (`root`'s record), so a site added by hand that has not failed a search yet
    is not left for Cloudflare to keep turning away."""
    try:
        failing = {row.get('indexerId') for row in listed('prowlarr', key, '/indexerstatus')}
    except RuntimeError:
        return
    record = safe_path(Path(root).joinpath(*CLOUDFLARE_CHECKED)) if root is not None else None
    try:
        checked = set(json.loads(record.read_text())) if record is not None else set()
    except (OSError, ValueError, TypeError):
        checked = set()
    tried = set()
    for entry in existing:
        name = str(entry.get('name'))
        if entry.get('id') not in failing and (record is None or name in checked):
            continue
        tag = sent_through_byparr(key, entry)
        if tag is False:
            break  # no Byparr to send it to: tried again on the next run
        tried.add(name)
    if record is not None and tried - checked:
        record.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(record, json.dumps(sorted(checked | tried)) + '\n', 0o600)


def sent_through_byparr(key, entry):
    """One source tried (Prowlarr's own test of it); when Cloudflare turns it away, the
    Byparr tag added. False when there is no Byparr to send it to."""
    try:
        request('prowlarr', key, INDEXERS + TEST, 'POST', entry, REQUEST_TIME_LIMIT)
        return None  # it works as it is
    except RuntimeError as exc:
        if not blocked_by_cloudflare(str(exc)):
            return None
    tag = cloudflare_tag(key)
    if tag is None:
        return False
    if tag in entry.get('tags', []):
        return tag
    try:
        request(
            'prowlarr',
            key,
            f'{INDEXERS}/{entry["id"]}' + FORCE_SAVE,
            'PUT',
            {**entry, 'tags': [*entry.get('tags', []), tag]},
            REQUEST_TIME_LIMIT,
        )
        print(f'{entry.get("name")}: Cloudflare guards this site; Prowlarr opens it through Byparr from now on')
    except RuntimeError as exc:
        print(f'{entry.get("name")}: could not be sent through Byparr ({exc}); it stays as it was')
    return tag


def already_there(existing, selected):
    return any(
        row.get('implementation') == selected.get('implementation') and row.get('name') == selected.get('name')
        for row in existing
    )


def sources_kept(existing):
    """The line said instead of the picker when Prowlarr has download sources already."""
    names = translatable.listed([str(row.get('name') or '(unnamed)') for row in existing])
    return filled(
        'Your download sources are kept ({sources}). To add more, open Prowlarr from the dashboard: '
        'Indexers, then Add Indexer.',
        sources=names,
    )


def configure_indexers(root, apply, config=None, picker=True, answer=None):
    """Prowlarr's download sources: chosen several at once from its own catalogue (no list
    of NekoServer's own, apart from the names marked recommended), then added one by one.
    The ones that need no login go in at once; each one that does gets its own small
    form and can be skipped; one Prowlarr refuses is said with its reason and can be
    tried again, and the rest still go in. `picker` False: the person kept last time's
    answer (setup run again), so the list is not shown; the recommended ones Prowlarr
    lacks are still offered. `answer`: 'yes' or 'no' given already (the dashboard's
    buttons), instead of the question."""
    key = app_key('prowlarr', root)
    schemas = listed('prowlarr', key, '/indexer/schema')
    existing = listed('prowlarr', key, INDEXERS)
    profiles = listed('prowlarr', key, '/appprofile')
    print(f'Prowlarr catalog: {len(schemas)} definitions; {len(existing)} configured indexers')
    added, rejected = [], []
    if existing or not picker:
        # Prowlarr has sources already (an update, a rerun), or the answer was kept: they
        # stay, and the picker is not shown; it comes only while there are none (an update
        # asks nothing after the approval). The recommended ones it lacks are
        # added either way.
        if existing:
            print(sources_kept(existing))
        if apply:
            unblock_existing(key, existing, root)
            ask = (lambda prompt: answer) if answer else None
            for name in recommended_added(root, key, schemas, existing, profiles, ask):
                existing.append({'name': name})
        if existing:
            remember_answer(root, 'indexers', ', '.join(str(row.get('name')) for row in existing))
        return
    for selected in chosen_indexers(schemas, recommended_names(), existing=existing):
        if already_there(existing, selected):
            print(filled('{source}: already in Prowlarr, so it is not added twice.', source=indexer_name(selected)))
            continue
        outcome, said = add_indexer(selected, key, profiles, apply, config)
        if outcome == 'added':
            added.append(said)
            existing.append({'name': selected.get('name'), 'implementation': selected.get('implementation')})
        elif outcome == 'rejected':
            rejected.append(indexer_name(selected))
        else:
            print(filled('{source}: not added ({reason})', source=indexer_name(selected), reason=said))
    remember_answer(root, 'indexers', ', '.join(added) if added else 'none chosen')
    if added:
        print(translatable.counted(len(added), SOURCES_ADDED, sources=translatable.listed(added)))
    if rejected:
        raise RuntimeError(filled(REFUSED, sources=translatable.listed(rejected)))


SOURCES_ADDED = {
    'one': 'Added {count} download source: {sources}.',
    'other': 'Added {count} download sources: {sources}.',
}
REFUSED = 'Prowlarr refused {sources}. The others were added.'


# The recommended sources setup offered to a Prowlarr that had sources already, so each
# is offered once: one the person said no to, or took out of Prowlarr, stays out.
RECOMMENDED_ADDED = ('appdata', 'prowlarr', 'nekoserver-recommended.json')
# The ones waiting for an answer when nobody was there to give it (an update started from
# the dashboard): the dashboard shows them with "Add them" and "No thanks", which run
# this step with that answer (nekoserver-recommended-sources@yes / @no).
RECOMMENDED_OFFER = ('reports', 'recommended-sources.json')


def offer_waiting(root, names):
    """The sources waiting for the dashboard's answer, or none (the file removed)."""
    path = safe_path(Path(root).joinpath(*RECOMMENDED_OFFER))
    if names:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps({'sources': names}) + '\n', 0o644)
    else:
        path.unlink(missing_ok=True)


def recommended_added(root, key, schemas, existing, profiles, ask=None):
    """An upgrade, or a rerun (Prowlarr has sources, or last time's answer was kept): the
    recommended sources it lacks are offered with one question, the ones that need no
    login only (RuTracker's is typed in Prowlarr, or in the picker of a first setup). Yes
    adds them all (through Byparr where Cloudflare guards the site); no, or nobody there
    to answer, leaves Prowlarr as it is. Either answer is kept, so each is offered once;
    a source that could not be added is not kept, so it is offered again next time.
    Returns the names added."""
    record = safe_path(Path(root).joinpath(*RECOMMENDED_ADDED))
    try:
        done = set(json.loads(record.read_text()))
    except (OSError, ValueError, TypeError):
        done = set()
    offered = [
        schemas[number - 1]
        for number in recommended_among(schemas, recommended_names())
        if indexer_name(schemas[number - 1]) not in done
        and not already_there(existing, schemas[number - 1])
        and not needs_login(schemas[number - 1])
    ]
    names = [indexer_name(schema) for schema in offered]
    if ask is None and not sys.stdin.isatty():
        offer_waiting(root, names)
        if names:
            print(
                filled(
                    'New recommended download sources ({sources}): the dashboard asks whether to add them.',
                    sources=translatable.listed(names),
                )
            )
        return []
    offer_waiting(root, [])
    if not offered:
        return []
    try:
        wanted = questions.yes_no('new_recommended_sources', ask, sources=translatable.listed(names))
    except EOFError:
        wanted = None
    if wanted is None:
        return []  # left for later: offered again next time
    added, failed = [], set()
    for schema, name in zip(offered, names) if wanted else ():
        try:
            created_indexer(prepared(schema, profiles), name, key)
        except RuntimeError as exc:
            print(f'{name}: not added ({exc}); it is offered again next time, or add it in Prowlarr')
            failed.add(name)
            continue
        print(f'{name}: added, a recommended download source')
        added.append(name)
    if not wanted:
        print('Prowlarr is left as it is; the new recommended sources can be added in Prowlarr')
    atomic_write(record, json.dumps(sorted(done | (set(names) - failed))) + '\n', 0o640)
    return added


def fields_match(entry, expected):
    actual = {f.get('name', '').lower(): f.get('value') for f in entry.get('fields', [])}
    return all(str(actual.get(k.lower(), '')).rstrip('/') == str(v).rstrip('/') for k, v in expected.items())


def existing_link_ok(app, found, app_api_key, pro_key, apply):
    """The link Prowlarr has to `app` already: it routes to the app and signs in."""
    # Prowlarr masks the stored key ("********") in its answers, so only the routing
    # fields can be compared; the key was checked when the link was made.
    routing = {'prowlarrUrl': PROWLARR_URL, 'baseUrl': in_docker(app)}
    if not (fields_match(found, routing) and found.get('syncLevel') in ('addOnly', 'fullSync')):
        print(f'{app}: existing connection differs; review in Prowlarr')
        return False
    if not signs_in(app, pro_key, found, app_api_key, apply):
        return False
    print(f'{app}: existing connection fields verified')
    return True


def new_link(app, match, app_api_key, pro_key, apply, existing):
    """A new link from Prowlarr to `app`, made from Prowlarr's own definition `match`."""
    entry = copy.deepcopy(match)
    entry['name'] = f'neko-{app}'
    entry['syncLevel'] = 'addOnly'  # additive sync; never remove existing indexers
    # Docker service DNS must be used for container-to-container access.
    fields = entry.get('fields', [])
    required = {'prowlarrUrl': PROWLARR_URL, 'baseUrl': in_docker(app), 'apiKey': app_api_key}
    for name, value in required.items():
        if not field_set(fields, name, value):
            print(f'{app}: missing provider field {name}; manual setup needed')
            return False
    print(f'{app}:', 'will link' if not apply else 'linking')
    if not apply:
        return True
    try:
        result = request('prowlarr', pro_key, APPLICATIONS, 'POST', entry)
    except RuntimeError as exc:
        print(f'{app}: could not link ({exc}); check Prowlarr UI')
        return False
    existing.append(result)
    print(f'{app}: linked')
    return True


def link_application(app, root, apply, pro_key, schemas, existing):
    """Prowlarr linked to `app` (Sonarr, Radarr or Lidarr): True when it is, or will be."""
    try:
        app_api_key = app_key(app, root)
        request(app, app_api_key, '/system/status')
    except RuntimeError as exc:
        print(f'{app}: not ready ({exc})')
        return False
    found = next((e for e in existing if str(e.get('name', '')).lower() == f'neko-{app}'), None)
    if found:
        return existing_link_ok(app, found, app_api_key, pro_key, apply)
    match = next((s for s in schemas if app in str(s.get('implementation', '')).lower()), None)
    if match is None:
        print(f'{app}: no matching Prowlarr application definition; manual setup needed')
        return False
    return new_link(app, match, app_api_key, pro_key, apply, existing)


def configure_applications(root, apply, apps=('sonarr', 'radarr', 'lidarr')):
    pro_key = app_key('prowlarr', root)
    schemas = listed('prowlarr', pro_key, APPLICATIONS + '/schema')
    existing = listed('prowlarr', pro_key, APPLICATIONS)
    failures = [app for app in apps if not link_application(app, root, apply, pro_key, schemas, existing)]
    if failures:
        raise RuntimeError(
            filled("Prowlarr couldn't connect to every app: {failures}.", failures=translatable.listed(failures))
        )


def signs_in(app, pro_key, found, key, apply):
    """The link Prowlarr keeps to `app` still signs in to it (Prowlarr tests it with the
    key it stores). An API key made again in the app (Settings, General) leaves Prowlarr
    with the old one: it is given the current one. False when a person needs to look."""
    try:
        request('prowlarr', pro_key, APPLICATIONS + TEST, 'POST', found)
        return True
    except RuntimeError:
        pass
    entry = copy.deepcopy(found)
    if type(entry.get('id')) is not int or not field_set(entry.get('fields', []), 'apiKey', key):
        print(f"{app}: Prowlarr cannot sign in to {app}; enter {app}'s API key in Prowlarr (Settings, Apps)")
        return False
    if not apply:
        print(f'{app}: Prowlarr has an old API key for {app}; setup would save the current one in it')
        return True
    try:
        request('prowlarr', pro_key, f'{APPLICATIONS}/{entry["id"]}', 'PUT', entry)
    except RuntimeError as exc:
        print(f"{app}: could not save {app}'s API key in Prowlarr ({exc}); enter it in Prowlarr (Settings, Apps)")
        return False
    print(f'{app}: Prowlarr had an old API key for {app} (made again in {app}); the current one is saved in it')
    return True


# The name of the download client setup makes in each Arr app, by which the next run finds
# it: an identifier kept in the apps, never reworded or translated (tests/test_names_in_other_apps.py pins it).
CLIENT = 'Neko-qBittorrent'


def existing_client(app, key, found, expected, login_checked, refused=None, apply=True):
    """The download client setup made earlier: its routing (host, port, category) is
    compared; servers mask passwords, so the login is tested through the app instead.
    With a login just checked against qBittorrent (`login_checked`), a client still
    holding an old one (the qBittorrent password changed with account-setup.py, say) is
    given the new login (only said, without `apply`). Never logs secrets. False when a
    person needs to look; a client qBittorrent still refuses after its new login is saved
    goes into `refused`."""
    routing = {k: v for k, v in expected.items() if k not in ('username', 'password')}
    if not (found.get('enable') and fields_match(found, routing)):
        print(f'{app}: existing client differs or is disabled; review in UI')
        return False
    if not login_checked:
        print(f'{app}: existing client routing verified; confirm stored credentials in UI')
        return True
    try:
        request(app, key, DOWNLOAD_CLIENTS + TEST, 'POST', found)
        print(f'{app}: existing client verified; it signs in to qBittorrent')
        return True
    except RuntimeError:
        pass
    if not apply:
        print(f'{app}: its download client does not sign in to qBittorrent; setup would save the current login in it')
        return True
    return new_login(app, key, found, expected['username'], expected['password'], refused)


def new_login(app, key, found, username, password, refused=None):
    """Save the current qBittorrent login in the client setup made, then test it. Its other
    settings stay as they are. The app tests a client before it saves it, and qBittorrent
    bans the address of an app that tried an old login too often (a server rebuilt with
    the old Sonarr's settings): that test is refused until the ban ends, so the
    save is forced (forceSave) and the test comes after it. A test refused for a ban or a
    login puts the client in `refused`, for clear_ban."""
    entry = copy.deepcopy(found)
    fields = entry.get('fields', [])
    if type(entry.get('id')) is not int or not (
        field_set(fields, 'username', username) and field_set(fields, 'password', password)
    ):
        print(
            f'{app}: its download client has an old qBittorrent login; enter the new one in {app} (Settings, Download Clients)'
        )
        return False
    try:
        request(app, key, f'{DOWNLOAD_CLIENTS}/{entry["id"]}?forceSave=true', 'PUT', entry)
    except RuntimeError as exc:
        print(
            f'{app}: could not save the new qBittorrent login ({exc}); run  sudo bash install.sh  again once {app} '
            'answers: setup saves it then'
        )
        return False
    print(f'{app}: its download client had an old qBittorrent login; the current one is saved in it')
    try:
        request(app, key, DOWNLOAD_CLIENTS + TEST, 'POST', entry)
    except RuntimeError as exc:
        if refused is not None and any(sign in str(exc).lower() for sign in REFUSED_SIGNS):
            refused.append((app, key, entry))
            return True  # decided by clear_ban, once for every app
        print(
            f'{app}: {app} cannot reach qBittorrent with it ({exc}); run  sudo bash install.sh  again once qBittorrent runs'
        )
        return False
    print(f'{app}: its download client signs in to qBittorrent with the current login')
    return True


# How Sonarr, Radarr and Lidarr say that qBittorrent refused their login ("Authentication
# failure"), which a ban on their address looks like too.
REFUSED_SIGNS = ('authentication', 'banned', 'forbidden')
# What qBittorrent is doing that a restart would cut off: moving finished files, checking
# them (also its resume data at start), making room for a new download.
CUT_OFF_BY_A_RESTART = ('moving', 'checkingDL', 'checkingUP', 'checkingResumeData', 'allocating')
STILL_REFUSED = (
    '{app}: the current qBittorrent login is saved in it, but qBittorrent still refuses {app} for now: it shut '
    "{app} out after the old server's login was tried too often. That ends by itself within an hour, and {app} "
    'then signs in with the current login; or run  sudo bash install.sh  again later (setup checks it again)'
)


def busy_torrents(login, client_factory=None):
    """How many downloads qBittorrent is moving or checking now, or None when it cannot say
    (setup signs in from this PC, which qBittorrent has not banned)."""
    qbit = (client_factory or qbit_setup.Client)()
    try:
        qbit.login(*login)
        listed_now = qbit.call('/torrents/info', json_result=True)
    except (RuntimeError, ValueError):
        return None
    finally:
        qbit.close()
    if not isinstance(listed_now, list):
        return None
    return sum(1 for t in listed_now if isinstance(t, dict) and t.get('state') in CUT_OFF_BY_A_RESTART)


def clear_ban(root, login, refused, client_factory=None):
    """qBittorrent still refuses these clients after their new login was saved: it banned
    their address, and keeps its bans in memory only. It is restarted (its container only)
    when no download is being moved or checked, then each client is tested again. Returns
    the apps still refused, each said with what works (waiting, or setup again)."""
    if not refused:
        return []
    busy = busy_torrents(login, client_factory)
    if busy != 0:
        if busy is None:
            why = 'it did not say what it is doing'
        elif busy == 1:
            why = '1 download is being moved or checked'
        else:
            why = f'{busy} downloads are being moved or checked'
        print(f'qBittorrent was not restarted to let the apps in again: {why}, which a restart would cut off')
        return still_refused(refused)
    manifest = Path(root) / 'compose' / 'qbittorrent' / 'compose.yaml'
    try:
        checked_run(
            [
                'docker',
                'compose',
                '-f',
                str(manifest),
                '-p',
                'neko-qbittorrent',
                *compose_image_override(manifest),
                'restart',
            ],
            300,
            'qBittorrent (restart)',
        )
    except (RuntimeError, OSError) as exc:
        print(f'qBittorrent was not restarted ({exc})')
        return still_refused(refused)
    print(
        filled(
            'qBittorrent was restarted to end the ban it put on {apps}.',
            apps=translatable.listed([app for app, _, _ in refused]),
        )
    )
    if not answers_again(login, client_factory):
        print('qBittorrent did not answer after its restart; run  sudo bash install.sh  again once it runs')
        return [app for app, _, _ in refused]
    left = []
    for app, key, entry in refused:
        try:
            request(app, key, DOWNLOAD_CLIENTS + TEST, 'POST', entry)
            print(f'{app}: its download client signs in to qBittorrent with the current login')
        except RuntimeError:
            left.append((app, key, entry))
    return still_refused(left)


def answers_again(login, client_factory=None, wait=90):
    """Waits (up to `wait` seconds) until qBittorrent takes setup's login again after its restart."""
    deadline = time.monotonic() + wait
    while True:
        qbit = (client_factory or qbit_setup.Client)()
        try:
            qbit.login(*login)
            return True
        except RuntimeError:
            if time.monotonic() > deadline:
                return False
        finally:
            qbit.close()
        time.sleep(3)


def still_refused(refused):
    for app, _, _ in refused:
        print(STILL_REFUSED.format(app=app))
    return [app for app, _, _ in refused]


def pass_on_login(root, apps, client_factory=None):
    """After the qBittorrent login changed (account-setup.py): the download clients setup
    made in Sonarr, Radarr and Lidarr get it too, or downloads would stop without a word.
    The saved login is checked against qBittorrent first; nothing in qBittorrent changes."""
    stored = account_store.get({'data_mount': str(root)}, 'qbittorrent', verified=True)
    if not stored:
        raise RuntimeError('No verified qBittorrent login is saved; run account-setup.py first')
    client = (client_factory or qbit_setup.Client)()
    try:
        client.login(stored['username'], stored['password'])
    finally:
        client.close()
    failures, refused = [], []
    for app in apps:
        try:
            key = app_key(app, root)
            found = next((x for x in listed(app, key, DOWNLOAD_CLIENTS) if x.get('name') == CLIENT), None)
            if found is None:
                print(f'{app}: no download client made by setup yet; the next setup run makes it')
                continue
            expected = {
                'host': 'qbittorrent',
                'port': 8080,
                'username': stored['username'],
                'password': stored['password'],
                CATEGORY_FIELDS[app]: {'sonarr': 'tv', 'radarr': 'movies', 'lidarr': 'music'}[app],
            }
            if not existing_client(app, key, found, expected, True, refused):
                failures.append(app)
        except RuntimeError as exc:
            problem(f'{app}: skipped ({exc})')
            failures.append(app)
    failures += clear_ban(root, (stored['username'], stored['password']), refused, client_factory)
    if failures:
        raise RuntimeError(
            filled(
                'The new qBittorrent login is not in every app yet: {failures}.', failures=translatable.listed(failures)
            )
        )


# The connections setup makes, recognised by name and by where they point: one a person
# renamed or pointed elsewhere is theirs and stays.
MANAGERS = ('sonarr', 'radarr', 'lidarr')


def remove(app, key, endpoint, apply, what):
    if apply:
        request(app, key, endpoint, 'DELETE')
    print(what + (': taken away' if apply else ': would be taken away (preview)'))


def stale_applications(root, selected, apply):
    """Prowlarr's links (neko-<app>) to a Sonarr, Radarr or Lidarr taken out of media.services."""
    gone = [app for app in MANAGERS if app not in selected]
    if 'prowlarr' not in selected or not gone:
        return
    key = app_key('prowlarr', root)
    for entry in listed('prowlarr', key, APPLICATIONS):
        app = next((a for a in gone if str(entry.get('name', '')).lower() == f'neko-{a}'), None)
        if app is None:
            continue
        ours = {'prowlarrUrl': PROWLARR_URL, 'baseUrl': in_docker(app)}
        if type(entry.get('id')) is not int or not fields_match(entry, ours):
            print(
                f'prowlarr: the link "{entry.get("name")}" was changed by hand, so it stays; remove it in Prowlarr (Settings, Apps) if you no longer use {app}'
            )
            continue
        remove(
            'prowlarr',
            key,
            f'{APPLICATIONS}/{entry["id"]}',
            apply,
            f'prowlarr: the link to {app} (not set up any more)',
        )


def stale_download_clients(root, selected, apply):
    """The download client setup made in each Arr app, once qBittorrent is out of media.services."""
    if 'qbittorrent' in selected:
        return
    failures = []
    for app in (a for a in MANAGERS if a in selected):
        try:
            stale_client(app, app_key(app, root), apply)
        except RuntimeError as exc:
            problem(f'{app}: skipped ({exc})')
            failures.append(app)
    if failures:
        raise RuntimeError(filled("Couldn't check {failures}.", failures=translatable.listed(failures)))


def stale_client(app, key, apply):
    for entry in listed(app, key, DOWNLOAD_CLIENTS):
        if entry.get('name') != CLIENT:
            continue
        if type(entry.get('id')) is not int or not fields_match(entry, {'host': 'qbittorrent', 'port': 8080}):
            print(
                f'{app}: the download client "{CLIENT}" was changed by hand, so it stays; remove it in {app} '
                '(Settings, Download Clients) if you no longer use it'
            )
            continue
        remove(
            app,
            key,
            f'{DOWNLOAD_CLIENTS}/{entry["id"]}',
            apply,
            f'{app}: its download client for qBittorrent (not set up any more)',
        )


def remove_stale(root, selected, apply):
    """Connections setup made to an app that is now out of media.services (its container
    is stopped): Prowlarr's link to it, the Arr apps' qBittorrent client, Seerr's request
    provider. Left in place, the apps would show errors about it for good. Putting the app
    back in the list makes them again on the next setup run."""
    import seerr_providers

    failures = []
    for label, step in (
        ('Prowlarr', lambda: stale_applications(root, selected, apply)),
        (CLIENTS_STEP, lambda: stale_download_clients(root, selected, apply)),
    ):
        try:
            step()
        except RuntimeError as exc:
            print(f'{label}: connections to removed apps not checked ({exc})')
            failures.append(label)
    for result in seerr_providers.remove_stale(root, selected, apply):
        print('seerr: ' + result.get('reason', ''))
        if result['status'] != 'pass':
            failures.append('Seerr')
    if failures:
        raise RuntimeError(
            filled(
                "Some connections to removed apps weren't checked: {failures}.", failures=translatable.listed(failures)
            )
        )


def qbittorrent_login(root):
    """qBittorrent's login: the one setup saved, or typed in."""
    stored = account_store.get({'data_mount': str(root)}, 'qbittorrent', verified=True)
    if stored:
        return stored['username'], stored['password']
    password = questions.ask('qbit_password', getpass.getpass)
    if not password:
        raise RuntimeError('No password supplied; download-client setup incomplete')
    user = questions.ask('qbit_user', input).strip() or 'admin'
    return user, password


def new_client(app, key, wanted, apply):
    """qBittorrent added to `app` as a new download client with the fields `wanted`."""
    candidates = listed(app, key, DOWNLOAD_CLIENTS + '/schema')
    schema = next((s for s in candidates if str(s.get('implementation', '')).lower() == 'qbittorrent'), None)
    if not schema:
        print(f'{app}: no qBittorrent provider schema')
        return False
    entry = copy.deepcopy(schema)
    entry['name'] = CLIENT
    entry['enable'] = True
    fields = entry.get('fields', [])
    for name, value in wanted.items():
        if not field_set(fields, name, value):
            print(f'{app}: unsupported schema field {name}; needs manual configuration')
            return False
    print(f'{app}:', 'will configure' if not apply else 'configuring', 'qBittorrent')
    if not apply:
        return True
    try:
        request(app, key, DOWNLOAD_CLIENTS, 'POST', entry)
    except RuntimeError as exc:
        print(f'{app}: rejected ({exc}); check credentials and WebUI settings')
        return False
    print(f'{app}: configured')
    return True


def download_client(app, category, root, login, apply, verify_qbit, refused=None):
    """qBittorrent as `app`'s download client: True when it is, or will be."""
    user, password = login
    # Each app names its qBittorrent category field after its own media.
    wanted = {
        'host': 'qbittorrent',
        'port': 8080,
        'username': user,
        'password': password,
        CATEGORY_FIELDS[app]: category,
    }
    try:
        key = app_key(app, root)
        existing = listed(app, key, DOWNLOAD_CLIENTS)
        found = next((x for x in existing if x.get('name') == CLIENT), None)
        if found:
            return existing_client(app, key, found, wanted, verify_qbit, refused, apply)
        return new_client(app, key, wanted, apply)
    except RuntimeError as exc:
        problem(f'{app}: skipped ({exc})')
        return False


def configure_download_clients(root, apply, apps=('sonarr', 'radarr', 'lidarr'), verify_qbit=True):
    login = qbittorrent_login(root)
    if verify_qbit:
        categories = tuple({'sonarr': 'tv', 'radarr': 'movies', 'lidarr': 'music'}[app] for app in apps)
        qbit_setup.configure(*login, apply, categories)
    refused = []
    failures = [
        app
        for app, category in [('sonarr', 'tv'), ('radarr', 'movies'), ('lidarr', 'music')]
        if app in apps and not download_client(app, category, root, login, apply, verify_qbit, refused)
    ]
    failures += clear_ban(root, login, refused)
    if failures:
        raise RuntimeError(
            filled(
                "The download app couldn't be connected to every app: {failures}.",
                failures=translatable.listed(failures),
            )
        )


ROOT_CATEGORY = {'sonarr': 'tv', 'radarr': 'movies', 'lidarr': 'music'}
ROOT_FOLDERS = '/rootfolder'  # the apps' API for their library folders


def library_host(category, root, media, music=None):
    """The folder on this PC an app's library is: music where setup put it (on the SSD or
    the media drive; Lidarr sees it as /data/music), films and shows on the media drive."""
    if category == 'music':
        return safe_path(Path(music) if music else Path(root) / LOCATIONS['music'][1][0])
    return safe_path(Path(media) / 'library' / category)


# The profile setup picks for Lidarr's music folder, without asking (nothing is asked
# after the one approval that does not need the running server). Its name in
# Lidarr; the first one when Lidarr has none of that name. It can be changed in Lidarr.
STANDARD_PROFILE = 'Standard'


def standard_profile(options):
    """The profile named Standard, else the first one Lidarr lists."""
    return next((o for o in options if str(o.get('name', '')).casefold() == STANDARD_PROFILE.casefold()), options[0])


def lidarr_profiles(app, key):
    """The quality and metadata profiles Lidarr's root folder needs: Standard (or the
    first one), picked without asking and said."""
    chosen = {}
    for endpoint, field in [
        ('/qualityprofile', 'defaultQualityProfileId'),
        ('/metadataprofile', 'defaultMetadataProfileId'),
    ]:
        options = listed(app, key, endpoint)
        if not options:
            raise RuntimeError('Lidarr has no configured profiles')
        profile = standard_profile(options)
        print(f"lidarr: {endpoint[1:]} {profile.get('name')} (change it in Lidarr when you want another)")
        chosen[field] = profile['id']
    return chosen


def kept(app, key, path):
    """The app lists the root folder, and can reach it."""
    return any(
        r.get('path', '').rstrip('/') == path and r.get('accessible') is not False
        for r in listed(app, key, ROOT_FOLDERS)
    )


# A library folder an app cannot use ({path}: as the app sees it; {folder}: as the server does).
FOLDER_OUT_OF_REACH = (
    '{app} cannot reach its library folder {path}, so it cannot save anything there. Check that the drive with your '
    'library is connected, then run setup again.'
)
FOLDER_NOT_KEPT = (
    '{app} did not keep the library folder {path} setup gave it, or cannot reach it, so it cannot save anything there. '
    'Check that the drive with your library is connected, then run setup again.'
)
FOLDER_MISSING = (
    'The library folder {folder} is missing on the server. Check that its drive is connected, then run setup again.'
)


def root_folder(app, root, media, apply, music=None, config=None, ready=existing_media.new_files_ready):
    """One app's library folders, made in the app when missing: NekoServer's own
    (/data/tv), and the person's folder for new files when one was chosen
    (/data/existing/tv; `config`: the settings that name it). The person's folder is added
    only while it is there: with its share away the app would make the folder inside the
    bare mount folder, so nothing is asked of the app then and the step says why."""
    category = ROOT_CATEGORY[app]
    path = '/data/' + category
    host = library_host(category, root, media, music)
    if not host.is_dir():
        raise RuntimeError(filled(FOLDER_MISSING, folder=technical(host)))
    key = app_key(app, root)
    one_root_folder(app, key, path, 'Neko Music', apply)
    yours = ready(config, category) if config else None
    if yours and yours != path:
        one_root_folder(app, key, yours, 'Neko Music (your folder)', apply)
    if config:
        forget_root_folders(app, key, category, config, apply)


# What each app keeps in its root folders (its API), to see whether one is still used.
KEPT_THERE = {'sonarr': '/series', 'radarr': '/movie', 'lidarr': '/artist'}


def forget_root_folders(app, key, category, config, apply):
    """The app's root folders at a place under /data/existing that no folder of the
    settings is connected at any more, taken off the app's list when nothing the app
    keeps is in them. Otherwise a folder taken away on the Media folders page stays in
    Sonarr as a folder to save new shows in, and what is saved there goes into the bare
    mount folder, which no app plays from. Taking a root folder
    off the list deletes no files. One the app still has films, shows or artists in is
    theirs to sort out and is kept; so is every folder elsewhere. Trouble here is said
    and never fails the step: the folders that are wanted are there by now."""
    used = {
        existing_media.container_path(e['holds'], e['slot'])
        for e in existing_media.extras(config)
        if e['holds'] == category
    }
    try:
        gone = [
            r
            for r in listed(app, key, ROOT_FOLDERS)
            if (place := str(r.get('path', '')).rstrip('/')).startswith(existing_media.CONTAINER + '/')
            and existing_media.is_slot(category, place[len(existing_media.CONTAINER) + 1 :])
            and place not in used
            and r.get('id') is not None
        ]
        if not gone:
            return
        kept_paths = [str(x.get('path', '')).rstrip('/') + '/' for x in listed(app, key, KEPT_THERE[app])]
        for found in gone:
            place = str(found['path']).rstrip('/')
            if any(path.startswith(place + '/') for path in kept_paths):
                print(f'{app}: root folder {place} is no longer connected, but {app} still keeps things in it; kept')
                continue
            print(
                f'{app}: root folder {place} is no longer connected; taken off the list',
                'APPLY' if apply else 'PREVIEW',
            )
            if apply:
                request(app, key, f"{ROOT_FOLDERS}/{int(found['id'])}", 'DELETE')
    except (RuntimeError, ValueError, TypeError, OSError, KeyError) as exc:
        print(f'{app}: a root folder no longer connected was left as it is ({exc})')


def one_root_folder(app, key, path, name, apply):
    """The root folder `path` in one app: left alone when it is there, else added."""
    found = next((r for r in listed(app, key, ROOT_FOLDERS) if r.get('path', '').rstrip('/') == path), None)
    if found:
        if found.get('accessible') is False:
            raise RuntimeError(filled(FOLDER_OUT_OF_REACH, app=app_named(app), path=technical(path)))
        print(f'{app}: root folder already present')
        return
    payload = {'path': path}
    if app == 'lidarr':
        payload.update(name=name, defaultTags=[], **lidarr_profiles(app, key))
    print(f'{app}: root folder {path}', 'APPLY' if apply else 'PREVIEW')
    if apply:
        request(app, key, ROOT_FOLDERS, 'POST', payload)
        if not kept(app, key, path):
            raise RuntimeError(filled(FOLDER_NOT_KEPT, app=app_named(app), path=technical(path)))


def configure_root_folders(root, media, apply, apps=('sonarr', 'radarr', 'lidarr'), music=None, config=None):
    failures = []
    for app in apps:
        try:
            root_folder(app, root, media, apply, music, config)
        except (RuntimeError, ValueError, OSError, KeyError) as exc:
            problem(filled('{app}: its library folder is not set up. {why}', app=app_named(app), why=str(exc)))
            failures.append(f'{app} ({exc})')
    if failures:
        raise RuntimeError(
            filled("Not every app's library folder could be set: {failures}.", failures=translatable.listed(failures))
        )


def chosen_actions(args, root, config, apps, selected):
    """[(label, action, the app it needs or None)] for the steps asked for on the command line, in
    their order."""
    actions = []
    if args.root_folders:
        actions.append(
            (
                'root folders',
                lambda: configure_root_folders(
                    root,
                    # The drive the films and shows are on: the media drive unless placed elsewhere.
                    args.media_root or str(files_root(config, 'movies')),
                    args.apply,
                    apps,
                    music_library(
                        {**config, 'data_mount': str(root), 'media_mount': args.media_root or config['media_mount']}
                    ),
                    config,
                ),
                None,
            )
        )
    if args.indexers:
        actions.append(
            (
                'indexers',
                lambda: configure_indexers(root, args.apply, config, not args.no_picker, args.answer_recommended),
                'prowlarr',
            )
        )
        if args.apply:
            # Jellyfin's streaming finds what it plays through the same sources, and is set up
            # here when an upgrade without a terminal connected nothing else (p2p_stream.py);
            # not installed for a dashboard answer, as that restarts Jellyfin.
            import p2p_stream

            actions.append(
                (
                    'indexers',
                    lambda: p2p_stream.refresh_sources(
                        {**config, 'data_mount': str(root)}, installs=not args.answer_recommended
                    ),
                    'prowlarr',
                )
            )
    if args.applications:
        actions.append(('applications', lambda: configure_applications(root, args.apply, apps), 'prowlarr'))
    if args.download_clients:
        actions.append((CLIENTS_STEP, lambda: configure_download_clients(root, args.apply, apps), 'qbittorrent'))
    if args.pass_on_login:
        actions.append((CLIENTS_STEP, lambda: pass_on_login(root, apps), 'qbittorrent'))
    if args.remove_stale:
        actions.append(('removed apps', lambda: remove_stale(root, selected, args.apply), None))
    return actions


def arguments():
    parser = argparse.ArgumentParser(description='NekoServer Prowlarr source and application connector')
    parser.add_argument('--config', type=checked_settings, default=default_settings(Path(__file__).parent))
    parser.add_argument('--data-root', default=None, help='The folder the apps drive is open at')
    parser.add_argument('--apply', action='store_true', help='Write configurations through application APIs')
    parser.add_argument('--indexers', action='store_true', help='Choose from Prowlarr live catalog')
    parser.add_argument(
        '--no-picker',
        action='store_true',
        help='With --indexers: no list of sources (the answer was kept); the new recommended ones are still offered',
    )
    parser.add_argument(
        '--answer-recommended',
        choices=('yes', 'no'),
        help='With --indexers: the answer to "add the new recommended sources?" (the dashboard\'s buttons)',
    )
    parser.add_argument('--applications', action='store_true', help='Link Sonarr/Radarr/Lidarr to Prowlarr')
    parser.add_argument('--root-folders', action='store_true')
    parser.add_argument(
        '--problems', help='A file in the temporary folder to write what could not be done in, as a JSON list of lines'
    )
    parser.add_argument('--media-root')
    parser.add_argument('--download-clients', action='store_true', help='Set qBittorrent in Sonarr/Radarr/Lidarr')
    parser.add_argument(
        '--pass-on-login',
        action='store_true',
        help='Give the download clients setup made the saved qBittorrent login (after it changed)',
    )
    parser.add_argument(
        '--remove-stale',
        action='store_true',
        help='Take away the connections setup made to apps no longer in media.services',
    )
    return parser


def mounted_ssd(parser, args, config):
    """The app SSD's folder, as a mounted drive: looked at only by its real path, and only
    when that is the path asked for (the settings name it; a link is not the drive)."""
    root = Path(args.data_root or config['data_mount'])
    if '\x00' in str(root):  # names no folder (realpath would raise on it)
        parser.error('The apps drive must be open at --data-root')
    real = os.path.realpath(root)
    if not real.startswith(os.sep) or real != os.path.abspath(root):
        parser.error('The apps drive must be open at --data-root (its real path: no links, no //)')
    if not os.path.isdir(real) or not mounted_here(real):
        parser.error('The apps drive must be open at --data-root')
    return Path(real)


# What an app could not have done, each line as it is said: also written as JSON to --problems,
# for the Media folders page (media_locations.root_folders), which shows them without
# looking for words in the output.
PROBLEMS = []


def problem(line):
    """`line` said, and kept as one of the problems (PROBLEMS)."""
    print(line)
    PROBLEMS.append(line)


def problems_file(parser, asked):
    """The file --problems names, by its real path, or None when none was asked for: only one
    in the system's temporary folder, where media_locations.root_folders makes it."""
    if not asked:
        return None
    temporary = os.path.realpath(tempfile.gettempdir())
    real = os.path.realpath(asked)
    if not real.startswith(temporary + os.sep):
        parser.error(f'The --problems file must be inside {temporary}')
    return real


def problems_written(path):
    """PROBLEMS written to `path` (problems_file), when one was given."""
    if path:
        with open(path, 'w', encoding='utf-8') as written:
            json.dump(PROBLEMS, written)


# Why a step that needs an app does not run when that app is not set up.
NOT_SELECTED = {
    'prowlarr': 'Prowlarr is not selected for deployment',
    'qbittorrent': 'qBittorrent is not selected for deployment',
}


def run_actions(actions, selected):
    """Each chosen step in turn; the labels of those that did not finish."""
    failures = []
    for label, action, needs in actions:
        try:
            if needs and needs not in selected:
                raise RuntimeError(NOT_SELECTED[needs])
            action()
        except (RuntimeError, ValueError, OSError, KeyboardInterrupt, EOFError) as exc:
            # Ctrl+C or Ctrl+D: nobody is answering any more, so stop asking.
            print(f'{label}: incomplete ({str(exc) or "stopped"})', file=sys.stderr)
            failures.append(label)
            if isinstance(exc, (KeyboardInterrupt, EOFError)):
                break
    return failures


def main(argv=None):
    parser = arguments()
    args = parser.parse_args(argv)
    problems = problems_file(parser, args.problems)
    try:
        config = read_settings(args.config)
    except RuntimeError as exc:
        print(f'Nothing was connected: {exc}', file=sys.stderr)
        return 2
    # The apps set up. One whose group is switched off (Movies and shows, say) is stopped by
    # the media step: there is nothing to connect it to, and the connections setup made to
    # it are taken away (--remove-stale) as for an app taken out of media.services.
    listed = config.get('media', {}).get('services', list(PORTS) + ['qbittorrent'])
    selected = listed_media_apps(config, [x for x in listed if app_wanted(config, x)])
    apps = tuple(x for x in ('sonarr', 'radarr', 'lidarr') if x in selected)
    root = mounted_ssd(parser, args, config)
    actions = chosen_actions(args, root, config, apps, selected)
    if not actions:
        parser.error(
            'Select one or more of --indexers, --applications, --download-clients, --pass-on-login, --remove-stale'
        )
    print('NekoServer media connector:', 'APPLY' if args.apply else 'PREVIEW (no writes)')
    failures = run_actions(actions, selected)
    problems_written(problems)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
