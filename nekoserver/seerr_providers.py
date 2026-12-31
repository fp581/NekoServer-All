"""Create missing standard Seerr request providers, preserving existing choices."""

import re
import time
import xml.etree.ElementTree as ET  # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml - only for the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
from pathlib import Path
from media_libraries import NOT_NEEDED, REQUEST_PROVIDERS, Client, SetupRequired, open_seerr, row
from neko_common import SHARED, app_port, safe_path
from translatable import as_given, counted, filled, technical

SPECS = {'sonarr': (app_port('sonarr'), '/data/tv'), 'radarr': (app_port('radarr'), '/data/movies')}


# The start of each Arr server's name in Seerr, by which the next run finds it: an
# identifier kept in Seerr, never reworded or translated (tests/test_names_in_other_apps.py pins it).
OUR_NAME = 'NekoServer '
# What each app's requests are for, as existing_media names the kinds.
KINDS = {'sonarr': 'tv', 'radarr': 'movies'}
# Each app's own name, as people and Seerr see it (also inside OUR_NAME's stored names: never changed).
APP_NAMES = {'sonarr': 'Sonarr', 'radarr': 'Radarr'}
# A person's own folder, as existing_media.container_path names it (/data/existing/movies,
# /data/existing/movies-new, /data/existing/movies-2 ...: the slots of shared.json).
OWN_FOLDER = re.compile(r'/data/existing/[a-z]+' + SHARED['media_folders']['slot_suffix'])


# ---- what the checks and changes below say: what happened, what it means for requests, and
# what to do. {app}: Sonarr or Radarr; {folder}: the library folder, as the apps see it.
IN_SEERR = 'Seerr (Settings, Services, {app})'
NO_KEY = (
    "{app}'s API key could not be read, so Seerr cannot send requests to it. Open {app}, finish its first sign-in, then "
    'run setup again.'
)
NO_PROFILE = (
    'There is no quality profile to use in {app}, so Seerr cannot send requests to it. Add one in {app} (Settings, '
    'Profiles), then run setup again.'
)
OTHER_RELEASE = (
    'NekoServer does not know this version of {app}, so setup did not connect Seerr to it, and requests do not reach it. '
    f'Connect it yourself in {IN_SEERR}.'
)
OTHER_BASE = (
    'NekoServer cannot use the URL base set in {app}, so setup did not connect Seerr to it, and requests do not reach it. '
    f'Connect it yourself in {IN_SEERR}, or clear the URL base in {{app}} (Settings, General) and run setup again.'
)
FOLDER_NOT_SEEN = (
    'Seerr reaches {app} but does not see its library folder {folder}, so requests cannot be saved there. Check that '
    '{app} lists it (Settings, Media Management, Root Folders), then run setup again.'
)
PROFILES_DIFFER = (
    'Seerr and {app} list different quality profiles, so setup did not connect them, and requests do not reach {app}. '
    'Wait a minute, then run setup again.'
)
FOLDER_OUT_OF_REACH = (
    '{app} cannot reach its library folder {folder}, so requests cannot be saved there. Check that the drive with your '
    'library is connected, then run setup again.'
)
NOT_CONNECTED = 'Seerr is not connected to {app}, so requests do not reach it. Run setup again to connect them.'
OTHERS_THERE = (
    "Seerr's connection to {app} is not the one setup makes, or there is more than one, so setup left it as it is. "
    'Requests may not reach {app}. In Seerr (Settings, Services), check that the default server for it is the {app} on '
    'this server.'
)
OLD_CHOICE = (
    "Seerr's connection to {app} names a folder or a quality profile that {app} does not have, so requests may not "
    f'arrive. Setup did not change it. Choose the root folder {{folder}} and a quality profile in {IN_SEERR}.'
)
OLD_LANGUAGE = (
    "Seerr's connection to {app} names a language profile that {app} does not have, so requests may not arrive. Setup "
    f'did not change it. Choose the language profile again in {IN_SEERR}.'
)
NO_SEARCH = (
    'Seerr does not tell {app} to search when something is requested, or NekoServer cannot tell, so a request may never '
    f'download. Setup did not change it. Switch on automatic search in {IN_SEERR}.'
)
CONNECTED_BEFORE = 'Seerr is connected to {app}, and the connection works. Setup did not change it.'
CONNECTED_NOW = 'Seerr is connected to {app} now, and the connection was tested.'
WOULD_CONNECT = 'Seerr can reach {app}. This run only looked, so they are not connected yet. Run setup to connect them.'
CHANGED_MEANWHILE = (
    "Seerr's settings for {app} changed while setup was working on them, so setup saved nothing there. Run setup again."
)
NOT_KEPT = (
    'Seerr did not keep its connection to {app} as setup saved it, so requests may not arrive. Check it in '
    f'{IN_SEERR}, then run setup again.'
)
NOT_WORKING_AFTER = (
    'Seerr saved its connection to {app}, but it did not pass the test afterwards, so requests may not arrive. Check that '
    '{app} is running, then run setup again.'
)
FOLDER_NOT_KEPT = (
    'Seerr did not keep the new folder for requests to {app}, so new ones may be saved in the old place. Choose the root '
    f'folder {{folder}} in {IN_SEERR}.'
)
NOT_CHECKED = (
    "NekoServer could not check Seerr's connection to {app}, so it cannot tell whether requests arrive. Check that Seerr "
    'and {app} are running, then run setup again.'
)
SEERR_NOT_CHECKED = (
    'Seerr did not answer as expected, so NekoServer could not check that requests reach Sonarr and Radarr. Check that '
    'Seerr is running, then run setup again.'
)


class ProviderProblem(RuntimeError):
    """A connection that did not come out right, in words for the person (the others are
    said as NOT_CHECKED)."""


def request_folders(config):
    """{app: the folder a request's files are saved in, as the apps see it}: the person's
    own folder where one was chosen for new films or shows ("save new ones here too",
    existing_media.new_files_folder), else the library's own."""
    import existing_media

    return {app: existing_media.new_files_folder(config, kind) for app, kind in KINDS.items()}


def wanted_folder(app, folder, standard, verify_only):
    """The folder the provider must save into. Told by the caller (`folder`), it is
    that one. A check that was not told (the readiness check) takes the folder the
    provider has when it is the library's own or a person's own folder."""
    library = SPECS[app][1]
    if folder:
        return folder
    has = str(standard[0].get('activeDirectory', '')).rstrip('/') if verify_only and standard else ''
    return has if OWN_FOLDER.fullmatch(has) else library


def app_key(root, app):
    path = safe_path(Path(root) / 'appdata' / app / 'config.xml')
    try:
        key = ET.parse(path).findtext('ApiKey')  # nosec B314  # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse - the media app's own config.xml on this server; Python's expat loads no external entities and limits entity expansion
    except (OSError, ET.ParseError):
        raise SetupRequired(filled(NO_KEY, app=APP_NAMES[app])) from None
    if not key:
        raise SetupRequired(filled(NO_KEY, app=APP_NAMES[app]))
    return key


def records(value):
    if not isinstance(value, list) or any(not isinstance(x, dict) for x in value):
        raise RuntimeError('Unsupported provider response')
    return value


def profiles(value, app):
    """The profiles `app` ('sonarr', 'radarr') or Seerr lists for it, each with its ID and name."""
    values = records(value)
    if not values or any(
        type(x.get('id')) is not int or x['id'] <= 0 or not isinstance(x.get('name'), str) or not x['name'].strip()
        for x in values
    ):
        raise SetupRequired(filled(NO_PROFILE, app=APP_NAMES[app]))
    if len({x['id'] for x in values}) != len(values):
        raise RuntimeError('Duplicate profile IDs')
    return values


# The request profiles setup picks for Seerr without asking, in this order, because
# nothing is asked after the one approval at the start; when the app has none of them,
# the first profile it lists. They can be changed in Seerr.
STANDARD_PROFILES = ('HD-1080p', 'HD - 720p/1080p', 'Any', 'English')


PROFILE_PICKED = 'Requests to {app} use the quality profile {profile}. You can choose another one in Seerr.'
LANGUAGE_PICKED = 'Requests to {app} use the language profile {profile}. You can choose another one in Seerr.'


def standard_profile(values, app, said=PROFILE_PICKED):
    """The profile setup picks for Seerr's requests, said in the log (`said`)."""
    names = {str(item['name']).casefold(): item for item in values}
    picked = next((names[n.casefold()] for n in STANDARD_PROFILES if n.casefold() in names), values[0])
    print(filled(said, app=APP_NAMES[app], profile=as_given(str(picked['name']))))
    return picked


def current_standard(values):
    values = records(values)
    if any(type(x.get('is4k')) is not bool for x in values):
        raise RuntimeError('Provider type missing')
    return [x for x in values if not x['is4k']]


def settings_of(app):
    """Seerr's settings page for one media manager (its list of providers for that app)."""
    return '/settings/' + app


def connection_matches(value, connection):
    return all(value.get(k, '' if k == 'baseUrl' else None) == v for k, v in connection.items())


# The check name of an app's request provider in Seerr.
PROVIDER = 'seerr:provider:'


def manager_release(manager, app):
    """(the major release, the base URL) of Sonarr or Radarr, as it reports them. Any
    release from 3 on (Sonarr 5 too): only Sonarr 3 has the separate language profiles;
    later releases keep the same provider settings."""
    status = manager.call('/system/status')
    if not isinstance(status, dict) or not isinstance(status.get('version'), str):
        raise RuntimeError('Media manager version missing')
    major = status['version'].split('.')[0]
    if not major.isdecimal() or int(major) < 3:
        raise SetupRequired(filled(OTHER_RELEASE, app=APP_NAMES[app]))
    base = status.get('urlBase', '')
    plain = isinstance(base, str) and (
        not base
        or (
            base.startswith('/')
            and not base.startswith('//')
            and not any(c in base for c in ('?', '#', ':', '\\'))
            and '..' not in base.split('/')
        )
    )
    if not plain:
        raise SetupRequired(filled(OTHER_BASE, app=APP_NAMES[app]))
    return int(major), base


def same_folder(found, directory):
    return str(found).rstrip('/') == directory


def tested_through_seerr(seerr, app, standard, connection, verify_only):
    """What Seerr's own container sees of the app: its profiles and root folders. A check
    reads the saved provider through Seerr; setup tests the connection, which saves no
    provider and requests no content."""
    if verify_only:
        if type(standard[0].get('id')) is not int or standard[0]['id'] < 0:
            raise RuntimeError('Provider ID missing')
        tested = seerr.call('/service/' + app + '/' + str(standard[0]['id']))
    else:
        tested = seerr.call(settings_of(app) + '/test', 'POST', connection)
    if not isinstance(tested, dict):
        raise RuntimeError('Unsupported connection test response')
    return tested


# Seerr keeps what Sonarr and Radarr told it (their root folders and quality profiles, for
# an hour) and answers from that; an answer older than ten seconds is given once more while
# Seerr asks the app again behind it. So the first test after a folder or a profile was
# added to the app may not show it yet. The app itself has it by then (checked before), so
# the test is asked again, a few seconds apart, before setup says the two do not agree.
SEERR_TRIES = 5
SEERR_WAIT = 3


def seen_through_seerr(seerr, app, standard, connection, verify_only, local_profiles, base, directory):
    """tested_through_seerr, asked again while Seerr's answer is not yet the app's own
    (agreed_profiles): Seerr's answer, and the profiles both report."""
    for tries in range(1, SEERR_TRIES + 1):
        tested = tested_through_seerr(seerr, app, standard, connection, verify_only)
        try:
            return tested, agreed_profiles(app, local_profiles, tested, base, directory)
        except SetupRequired:
            if tries == SEERR_TRIES:
                raise
        time.sleep(SEERR_WAIT)


def agreed_profiles(app, local_profiles, tested, base, directory):
    """The quality profiles the app and Seerr both report, once Seerr sees the app's
    folder for requests and its base URL."""
    remote_profiles = profiles(tested.get('profiles'), app)
    remote_roots = records(tested.get('rootFolders'))
    if tested.get('urlBase', base) != base or not any(same_folder(x.get('path', ''), directory) for x in remote_roots):
        raise SetupRequired(filled(FOLDER_NOT_SEEN, app=APP_NAMES[app], folder=technical(directory)))
    available = [
        x for x in local_profiles if any(p['id'] == x['id'] and p['name'] == x['name'] for p in remote_profiles)
    ]
    if len(available) != len(local_profiles) or len(remote_profiles) != len(local_profiles):
        raise SetupRequired(filled(PROFILES_DIFFER, app=APP_NAMES[app]))
    return available


def existing_verified(app, existing, folders, available, languages):
    """The provider that is there already, checked and kept as it is. `folders`: (the
    library's own folder, the folder requests are to be saved in)."""
    library, directory = folders
    has = str(existing.get('activeDirectory', '')).rstrip('/')
    if has == library and library != directory:
        # Chosen after the provider was made: its folder is the person's to change.
        raise SetupRequired(
            f'Requests are still saved in {library}. To save them in your own folder, open Seerr, Settings, '
            f'Services, {APP_NAMES[app]}, and choose the root folder {directory}.'
        )
    if has != directory and OWN_FOLDER.fullmatch(has):
        # The other way round: new files were to go to a folder of the person's, and the
        # settings no longer say so (the switch taken back, or another folder chosen for
        # them). That folder is read-only for the apps now, or not connected at all, so a
        # request would be downloaded and never reach the library.
        raise SetupRequired(
            f'Requests are still saved in {has}, the folder of yours that took new files before. The settings no '
            f'longer name it for them, so the apps can no longer save there and a request would not arrive. Open '
            f'Seerr, Settings, Services, {APP_NAMES[app]}, and choose the root folder {directory}.'
        )
    if has != directory or not any(p['id'] == existing.get('activeProfileId') for p in available):
        raise SetupRequired(filled(OLD_CHOICE, app=APP_NAMES[app], folder=technical(directory)))
    if languages and not any(p['id'] == existing.get('activeLanguageProfileId') for p in languages):
        raise SetupRequired(filled(OLD_LANGUAGE, app=APP_NAMES[app]))
    if existing.get('preventSearch') is not False:
        raise SetupRequired(filled(NO_SEARCH, app=APP_NAMES[app]))
    return row(PROVIDER + app, 'pass', filled(CONNECTED_BEFORE, app=APP_NAMES[app]))


def followed(seerr, app, existing, folders):
    """NekoServer's own provider, moved to the folder requests are saved in now, so a film
    asked for in Seerr lands where the Media folders page says new films go. The provider
    setup made ("NekoServer Radarr") follows when the folder it has is one of NekoServer's
    own (the library's, or a folder of the person's that took new files before): only its
    folder is changed. A provider the person made, or one given a folder NekoServer does
    not know, is theirs and is kept. Returns the provider as it is afterwards."""
    library, directory = folders
    has = str(existing.get('activeDirectory', '')).rstrip('/')
    ours = existing.get('name') == OUR_NAME + APP_NAMES[app]
    if not ours or has == directory or not (has == library or OWN_FOLDER.fullmatch(has)):
        return existing
    if type(existing.get('id')) is not int or existing['id'] < 0:
        return existing
    endpoint = settings_of(app)
    # (Seerr refuses a body that names the provider's own number: "id is read-only".)
    body = {key: value for key, value in existing.items() if key != 'id'}
    seerr.call(f"{endpoint}/{existing['id']}", 'PUT', {**body, 'activeDirectory': directory})
    kept = [x for x in records(seerr.call(endpoint)) if x.get('id') == existing['id']]
    if len(kept) != 1 or str(kept[0].get('activeDirectory', '')).rstrip('/') != directory:
        raise ProviderProblem(filled(FOLDER_NOT_KEPT, app=APP_NAMES[app], folder=technical(directory)))
    return kept[0]


def new_provider(app, connection, selected, directory, languages):
    """The provider setup makes for the app, as Seerr's settings take it."""
    payload = dict(
        connection,
        name=OUR_NAME + APP_NAMES[app],
        activeProfileId=selected['id'],
        activeProfileName=selected['name'],
        activeDirectory=directory,
        is4k=False,
        isDefault=True,
        syncEnabled=False,
        preventSearch=False,
    )
    if app != 'sonarr':
        payload['minimumAvailability'] = 'released'
        return payload
    payload['enableSeasonFolders'] = True
    if languages:
        payload['activeLanguageProfileId'] = standard_profile(languages, app, LANGUAGE_PICKED)['id']
    return payload


def saved_provider(seerr, app, initial, payload, connection):
    """The provider saved, read back, and tested once more through Seerr with the
    connection it kept (Docker's names and the API reached from Seerr's container)."""
    endpoint = settings_of(app)
    if records(seerr.call(endpoint)) != initial:
        raise SetupRequired(filled(CHANGED_MEANWHILE, app=APP_NAMES[app]))
    seerr.call(endpoint, 'POST', payload)
    saved = current_standard(seerr.call(endpoint))
    if len(saved) != 1 or any(saved[0].get(k) != v for k, v in payload.items()):
        raise ProviderProblem(filled(NOT_KEPT, app=APP_NAMES[app]))
    retained = seerr.call(endpoint + '/test', 'POST', {k: saved[0][k] for k in connection})
    if (
        not isinstance(retained, dict)
        or not any(p.get('id') == payload['activeProfileId'] for p in records(retained.get('profiles')))
        or not any(
            same_folder(p.get('path', ''), payload['activeDirectory']) for p in records(retained.get('rootFolders'))
        )
    ):
        raise ProviderProblem(filled(NOT_WORKING_AFTER, app=APP_NAMES[app]))
    return row(PROVIDER + app, 'pass', filled(CONNECTED_NOW, app=APP_NAMES[app]))


KEY_MADE_AGAIN = (
    "{app}'s API key was made again after Seerr was connected to it, so Seerr still has the old one. "
    "Copy {app}'s API key (in {app}: Settings, General), paste it in Seerr (Settings, Services, {app}) "
    'and press Save, then run setup again.'
)


def check_standard(standard, app, connection, routing, key):
    """The standard provider Seerr keeps (if any) is the one setup would make: one, the
    default, pointing at this app with its current key. Raises SetupRequired if not."""
    if len(standard) == 1 and connection_matches(standard[0], routing) and standard[0].get('apiKey') != key:
        # Made again in the app: Seerr's requests would fail with the one it keeps.
        raise SetupRequired(KEY_MADE_AGAIN.format(app=APP_NAMES[app]))
    if standard and (
        len(standard) != 1
        or standard[0].get('isDefault') is not True
        or not connection_matches(standard[0], connection)
    ):
        raise SetupRequired(filled(OTHERS_THERE, app=APP_NAMES[app]))


def kept_provider(seerr, app, existing, folders, available, languages, follow):
    """The report row for the provider Seerr has: verified, after it follows the folder
    for requests when `follow` (a real run)."""
    directory = folders[1]
    kept = followed(seerr, app, existing, folders) if follow else existing
    verified = existing_verified(app, kept, folders, available, languages)
    if kept is not existing:
        return row(PROVIDER + app, 'pass', f'Requests are saved in {directory} from now on. Nothing else was changed.')
    return verified


def provider(seerr, manager, root, app, apply, verify_only=False, folder=None):
    """Seerr's request provider for Sonarr or Radarr: the one that is there, verified
    and kept, or a new one made, saved and read back. `folder`: where requests are
    saved (request_folders); the library's own folder without it."""
    port, library = SPECS[app]
    initial = records(seerr.call(settings_of(app)))
    standard = current_standard(initial)
    directory = wanted_folder(app, folder, standard, verify_only)
    if verify_only and not standard:
        raise SetupRequired(filled(NOT_CONNECTED, app=APP_NAMES[app]))
    key = app_key(root, app)
    manager.headers['X-Api-Key'] = key
    major, base = manager_release(manager, app)
    connection = {'hostname': app, 'port': port, 'apiKey': key, 'useSsl': False, 'baseUrl': base}
    routing = {k: v for k, v in connection.items() if k != 'apiKey'}
    check_standard(standard, app, connection, routing, key)
    expected = [x for x in records(manager.call('/rootfolder')) if same_folder(x.get('path', ''), directory)]
    if len(expected) != 1 or expected[0].get('accessible') is not True:
        raise SetupRequired(filled(FOLDER_OUT_OF_REACH, app=APP_NAMES[app], folder=technical(directory)))
    local_profiles = profiles(manager.call('/qualityprofile'), app)
    tested, available = seen_through_seerr(
        seerr, app, standard, connection, verify_only, local_profiles, base, directory
    )
    languages = profiles(tested.get('languageProfiles'), app) if app == 'sonarr' and major == 3 else None
    if standard:
        follow = apply and not verify_only
        return kept_provider(seerr, app, standard[0], (library, directory), available, languages, follow)
    selected = standard_profile(available, app)
    payload = new_provider(app, connection, selected, directory, languages)
    if not apply:
        return row(PROVIDER + app, 'needs_setup', filled(WOULD_CONNECT, app=APP_NAMES[app]))
    return saved_provider(seerr, app, initial, payload, connection)


def configure(root, apply=False, apps=('seerr', 'sonarr', 'radarr'), factory=Client, verify_only=False, folders=None):
    """`folders`: where each app's requests are saved (request_folders); the library's own without it."""
    if verify_only and apply:
        raise ValueError('Read-only verification cannot apply changes')
    selected = [app for app in SPECS if app in apps]
    if 'seerr' not in apps:
        return [
            row(REQUEST_PROVIDERS, 'needs_setup', 'Seerr is not one of your apps, so there are no requests to connect.')
        ]
    if not selected:
        # Seerr kept without Sonarr and Radarr (both removed, say): nothing to connect.
        return [row(REQUEST_PROVIDERS, 'pass', NOT_NEEDED)]
    client = factory('seerr')
    try:
        try:
            open_seerr(client, root, "Seerr's first-run setup is not finished yet. Run setup again to finish it.")
        except SetupRequired as exc:
            return [row(REQUEST_PROVIDERS, 'needs_setup', str(exc))]
        except (RuntimeError, ValueError, TypeError, KeyError):
            return [row(REQUEST_PROVIDERS, 'fail', SEERR_NOT_CHECKED)]
        results = []
        for app in selected:
            manager = factory(app)
            try:
                try:
                    folder = (folders or {}).get(app)
                    results.append(provider(client, manager, root, app, apply, verify_only, folder))
                except SetupRequired as exc:
                    results.append(row(PROVIDER + app, 'needs_setup', str(exc)))
                except ProviderProblem as exc:
                    results.append(row(PROVIDER + app, 'fail', str(exc)))
                except (RuntimeError, ValueError, TypeError, KeyError, EOFError):
                    results.append(row(PROVIDER + app, 'fail', filled(NOT_CHECKED, app=APP_NAMES[app])))
            finally:
                manager.close()
        return results
    finally:
        client.close()


def made_here(value, app):
    """True for the request provider `provider` above makes (its name, and pointing at
    the app's own container): a provider someone renamed or pointed elsewhere is theirs."""
    port = SPECS[app][0]
    return (
        value.get('name') == OUR_NAME + APP_NAMES[app]
        and value.get('hostname') == app
        and value.get('port') == port
        and type(value.get('id')) is int
        and value['id'] >= 0
    )


def remove_stale(root, apps, apply=False, factory=Client):
    """Take away the request providers NekoServer made for Sonarr or Radarr once that app
    is out of media.services (its container is stopped, so Seerr would show errors and
    requests would fail). Only the providers `provider` made are removed; any other is
    kept and named. Rows for the report; [] when there is nothing to look at."""
    gone = [app for app in SPECS if app not in apps]
    if 'seerr' not in apps or not gone:
        return []
    client = factory('seerr')
    try:
        try:
            open_seerr(client, root, 'Seerr is not set up yet.')
        except SetupRequired:
            return []  # never set up, so it has no providers of ours
        return [stale_provider(client, app, apply) for app in gone]
    except (RuntimeError, ValueError, TypeError, KeyError):
        return [
            row(
                'seerr:removed_apps',
                'fail',
                "NekoServer could not read Seerr's connections, so one to an app you removed may still be there. Check them "
                'in Seerr (Settings, Services).',
            )
        ]
    finally:
        client.close()


def stale_provider(client, app, apply):
    name = APP_NAMES[app]
    providers = records(client.call(settings_of(app)))
    ours = [p for p in providers if made_here(p, app)]
    others = len(providers) - len(ours)
    for value in ours:
        if apply:
            client.call(settings_of(app) + '/' + str(value['id']), 'DELETE')
    if not ours:
        said = NONE_OF_OURS
    else:
        said = REMOVED if apply else WOULD_REMOVE
    kept = ' ' + counted(others, OTHERS_KEPT, app=name) if others else ''
    return row('seerr:removed:' + app, 'pass', filled(said, app=name) + kept)


NONE_OF_OURS = '{app} is not one of your apps, and Seerr has no connection to it that NekoServer made.'
REMOVED = '{app} is not one of your apps any more, so NekoServer removed its connection from Seerr.'
WOULD_REMOVE = (
    '{app} is not one of your apps any more. This run only looked, so the connection NekoServer made to it is still in '
    'Seerr.'
)
# Connections to a removed app that NekoServer did not make: the person's to remove.
OTHERS_KEPT = {
    'one': (
        'Seerr still has {count} connection to {app} that NekoServer did not make. Remove it in Seerr (Settings, '
        'Services) if you no longer use it.'
    ),
    'other': (
        'Seerr still has {count} connections to {app} that NekoServer did not make. Remove them in Seerr (Settings, '
        'Services) if you no longer use them.'
    ),
}
