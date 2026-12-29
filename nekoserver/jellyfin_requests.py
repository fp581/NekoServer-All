"""Search and request in Jellyfin (README.md, "Search and request in Jellyfin").

Jellyfin's own search also finds films and shows the server does not have: they come from
Seerr, with a button to ask for them, and Seerr has them downloaded. This is the Jellyfin
Enhanced plugin (github.com/n00bcodr/Jellyfin-Enhanced), set up here with Jellyfin's API:
its repository added, the plugin installed and Jellyfin restarted for it, then its Seerr
connection made (Seerr on the apps' own network, with Seerr's key, each Jellyfin user
added to Seerr the first time they search). It works in Jellyfin in a browser and in the
official phone apps, not in TV apps (the plugin's own FAQ).

A step that only checks (setup without --apply) says what it would do and changes
nothing. Switched off (onboarding.search_and_request_in_jellyfin: false), the plugin is
neither installed nor changed; one installed before stays as it is, for the person to
remove in Jellyfin (Dashboard, Plugins).
"""

from translatable import counted, filled, technical
from http import HTTPStatus
import time
import urllib.parse

from media_libraries import AppHTTPError, AppUnavailable, SetupRequired, row, seerr_key

NAME = 'Jellyfin Enhanced'
# The plugin's own ID (its manifest): it is installed and found by this, never by a name
# another plugin could also have.
GUID = 'f69e946a-4b3c-4e9a-8f0a-8d7c1b2c4d9b'
# The plugin's repository: one list for Jellyfin 12 and 10.11, from which Jellyfin takes
# the build made for itself (the plugin's installation guide).
REPOSITORY = 'https://raw.githubusercontent.com/n00bcodr/jellyfin-plugins/main/manifest.json'
# Seerr as Jellyfin's container reaches it: by its name on the apps' network
# (compose/*.yaml: nekoserver-media), as Seerr reaches Jellyfin.
SEERR = 'http://seerr:5055'
CHECK = 'jellyfin:search_and_request'
# How long Jellyfin may take to install the plugin, and to start again after.
WAIT = 180


def same_id(a, b):
    return str(a or '').replace('-', '').lower() == b.replace('-', '').lower()


def installed(client, guid=GUID):
    """The plugin as Jellyfin lists it ({Id, Version, Status, ...}), or None."""
    plugins = client.call('/Plugins')
    if not isinstance(plugins, list):
        raise RuntimeError('jellyfin: unsupported list of plugins')
    return next((p for p in plugins if isinstance(p, dict) and same_id(p.get('Id'), guid)), None)


def wait_for(late, check, clock, sleep):
    """check() until it gives something, for up to WAIT seconds; `late`: what is said when
    it never does (a whole sentence)."""
    deadline = clock() + WAIT
    while True:
        try:
            found = check()
        except RuntimeError:  # Jellyfin starting again does not answer for a while
            found = None
        if found:
            return found
        if clock() >= deadline:
            raise SetupRequired(late)
        sleep(5)


class PluginNotInstalled(SetupRequired):
    """Jellyfin could not get a plugin from GitHub, however often it was asked."""


# Jellyfin answers 404 both when the plugin's list on GitHub could not be read and when the
# list has no version for this Jellyfin, so neither is claimed.
NOT_FOUND = (
    'Jellyfin could not find {name} in the plugin list on GitHub. The list could not be read just now, or it has no '
    'version for this Jellyfin yet. {waits}. Setup tries again when it runs next.'
)
WAITS = 'Until then you cannot search and ask for new films in Jellyfin. Seerr itself works as before'
NOT_DOWNLOADED = 'Jellyfin could not download {name} from GitHub. {waits}. Setup tries again when it runs next.'
# What Jellyfin answers when it could not get the plugin from GitHub, and what is said once
# asking again did not help. Both can pass by themselves: GitHub refused or cut off the
# download (500) in 2 of 3 CI runs on 2026-12-01, and answered the list with "503
# Backend.max_conn reached" (404) on 2026-12-26, with the same Jellyfin and plugins as
# runs that passed.
NOT_FROM_GITHUB = {HTTPStatus.NOT_FOUND: NOT_FOUND, HTTPStatus.INTERNAL_SERVER_ERROR: NOT_DOWNLOADED}
# What install says while it waits, by the seconds or minutes.
INSTALL_AGAIN = {
    'one': 'Jellyfin: {name} could not be installed yet. Setup tries again in {count} second.',
    'other': 'Jellyfin: {name} could not be installed yet. Setup tries again in {count} seconds.',
}
NOT_INSTALLED_IN_TIME = {
    'one': 'Jellyfin did not install {name} within {count} minute. Run setup again.',
    'other': 'Jellyfin did not install {name} within {count} minutes. Run setup again.',
}
NOT_STARTED_IN_TIME = {
    'one': 'Jellyfin did not start again with {name} within {count} minute. Run setup again.',
    'other': 'Jellyfin did not start again with {name} within {count} minutes. Run setup again.',
}
INSTALL_TRIES = 3
INSTALL_PAUSE = 30  # seconds between the tries


def ask_to_install(client, endpoint, name, waits, log, sleep):
    """Jellyfin asked to install the plugin, and again after a pause while it cannot get
    it from GitHub. An install slower than one call is waited for goes on in Jellyfin."""
    for tries_left in reversed(range(INSTALL_TRIES)):
        try:
            client.call(endpoint, 'POST')
            return
        except AppUnavailable:
            return  # install() looks for the plugin until it is there
        except AppHTTPError as exc:
            if exc.status not in NOT_FROM_GITHUB:
                raise
            if not tries_left:
                raise PluginNotInstalled(filled(NOT_FROM_GITHUB[exc.status], name=name, waits=waits)) from None
        log(counted(INSTALL_PAUSE, INSTALL_AGAIN, name=name))
        sleep(INSTALL_PAUSE)


def install(client, log, clock, sleep, name=NAME, guid=GUID, repository=REPOSITORY, waits=WAITS):
    """The plugin's repository added (the person's own repositories are kept), the
    plugin installed, and Jellyfin restarted for it. Returns the plugin as listed.
    (Jellyfin Enhanced unless another plugin is named: streamyfin_plugin.py.)"""
    repositories = client.call('/Repositories')
    if not isinstance(repositories, list):
        raise RuntimeError('Jellyfin gave no answer setup can read about its plugins.')
    if not any(isinstance(r, dict) and r.get('Url') == repository for r in repositories):
        client.call('/Repositories', 'POST', [*repositories, {'Name': name, 'Url': repository, 'Enabled': True}])
    query = urllib.parse.urlencode({'assemblyGuid': guid, 'repositoryUrl': repository})
    ask_to_install(client, f'/Packages/Installed/{urllib.parse.quote(name)}?{query}', name, waits, log, sleep)
    wait_for(counted(WAIT // 60, NOT_INSTALLED_IN_TIME, name=name), lambda: installed(client, guid), clock, sleep)
    log(filled('Jellyfin: {name} is installed. Jellyfin restarts for it, which takes about a minute.', name=name))
    client.call('/System/Restart', 'POST')
    sleep(10)  # it stops answering first

    def loaded():
        """The plugin once Jellyfin has started again with it (no longer waiting for it)."""
        plugin = installed(client, guid)
        return plugin if plugin and plugin.get('Status') != 'Restart' else None

    return wait_for(counted(WAIT // 60, NOT_STARTED_IN_TIME, name=name), loaded, clock, sleep)


def wanted_settings(root):
    """The plugin's settings for Seerr, as its configuration names them."""
    return {
        'JellyseerrEnabled': True,
        'JellyseerrShowSearchResults': True,
        'JellyseerrUrls': SEERR,
        'JellyseerrApiKey': seerr_key(root),
        'JellyseerrAutoImportUsers': True,
    }


# Jellyfin's own page, in its container. The plugin adds its script to the page as it
# is sent, but Jellyfin goes on naming the page by the file's date: a browser (or the
# Jellyfin phone app) that opened Jellyfin before the plugin was there asks "changed
# since?", is told no (HTTP 304), and keeps the page without the plugin for good, so its
# search finds nothing new (the plugin's own advice is Ctrl+F5 on every device). Giving the
# file today's date makes every device fetch the page once more, with the plugin in it.
WEB_PAGE = '/usr/share/jellyfin/web/index.html'
JELLYFIN_CONTAINER = (
    'label=com.docker.compose.project=neko-jellyfin',
    'label=com.docker.compose.service=jellyfin',
)
OLD_PAGE = (
    'Jellyfin: a browser or phone app that opened Jellyfin before today may still show its old page. If its search finds '
    'nothing new, reload the page there (Ctrl+F5, or close the app and open it again).'
)


def refresh_page(log=print, docker=None):
    """Every browser fetches Jellyfin's page again. True when done; a failure is said
    (with what to do on the device instead) and never stops setup."""
    import subprocess

    if docker is None:
        import account_setup

        docker = account_setup.docker
    try:
        ids = docker(['ps', '-q', '--filter', JELLYFIN_CONTAINER[0], '--filter', JELLYFIN_CONTAINER[1]]).split()
        if len(ids) != 1:
            raise RuntimeError('Jellyfin\'s container was not found')
        docker(['exec', ids[0], 'touch', WEB_PAGE])
    except (RuntimeError, OSError, subprocess.SubprocessError):
        log(OLD_PAGE)
        return False
    return True


def save_settings(client, endpoint, settings, changes, wanted_values):
    """The plugin's settings saved with `changes`, then read back: all of `wanted_values` kept."""
    client.call(endpoint, 'POST', {**settings, **changes})
    kept = client.call(endpoint)
    if not isinstance(kept, dict) or any(kept.get(k) != v for k, v in wanted_values.items()):
        raise RuntimeError('Jellyfin did not keep the Seerr settings of its plugin Jellyfin Enhanced. Run setup again.')


# Jellyfin Enhanced installed but not active (NotSupported, Malfunctioned, Disabled: said as they are).
PLUGIN_STATUS = (
    'The plugin Jellyfin Enhanced is not active in Jellyfin (its state there: {status}), so you cannot search and ask for '
    'new films in Jellyfin yet. Seerr itself works as before. In Jellyfin, open Dashboard, Plugins to see why.'
)
PLUGIN_NOT_ACTIVE = (
    'The plugin Jellyfin Enhanced is not active in Jellyfin, so you cannot search and ask for new films in Jellyfin yet. '
    'Seerr itself works as before. In Jellyfin, open Dashboard, Plugins to see why.'
)


def plugin_settings(client, plugin):
    """(where the plugin's settings are, the settings as Jellyfin keeps them)."""
    endpoint = f'/Plugins/{plugin["Id"]}/Configuration'
    settings = client.call(endpoint)
    if not isinstance(settings, dict):
        raise RuntimeError('Jellyfin gave no answer setup can read about the settings of its plugin Jellyfin Enhanced.')
    return endpoint, settings


def disconnect(client):
    """Seerr is no longer one of the apps: the plugin's Seerr search is switched off, or
    Jellyfin would go on asking an app that is gone. Only a connection to NekoServer's own
    Seerr; the plugin and its other settings stay. True when it was switched off."""
    plugin = installed(client)
    if plugin is None or plugin.get('Status') != 'Active':
        return False
    endpoint, settings = plugin_settings(client, plugin)
    if settings.get('JellyseerrEnabled') is not True or settings.get('JellyseerrUrls') != SEERR:
        return False
    off = {'JellyseerrEnabled': False}
    save_settings(client, endpoint, settings, off, off)
    return True


def connect(client, root, apply, wanted=True, log=print, clock=None, sleep=None):
    """The rows for setup's report. `client`: Jellyfin, signed in as its administrator.
    `clock`, `sleep`: time.monotonic and time.sleep unless a test gives its own."""
    clock, sleep = clock or time.monotonic, sleep or time.sleep
    if not wanted:
        return [
            row(CHECK, 'pass', 'Switched off in my-config.json ("search_and_request_in_jellyfin" under "onboarding").')
        ]
    plugin = installed(client)
    if plugin is None and not apply:
        return [
            row(CHECK, 'needs_setup', 'Not installed yet. Setup installs Jellyfin Enhanced and connects it to Seerr.')
        ]
    plugin = plugin or install(client, log, clock, sleep)
    if plugin.get('Status') != 'Active':
        # NotSupported: no build for this Jellyfin yet; Malfunctioned, Disabled: said as they are.
        status = plugin.get('Status')
        if status:
            raise SetupRequired(filled(PLUGIN_STATUS, status=technical(status)))
        raise SetupRequired(PLUGIN_NOT_ACTIVE)
    endpoint, settings = plugin_settings(client, plugin)
    wanted_values = wanted_settings(root)
    changes = {k: v for k, v in wanted_values.items() if settings.get(k) != v}
    if changes and not apply:
        return [row(CHECK, 'needs_setup', 'Not connected yet. Setup connects Jellyfin Enhanced to Seerr.')]
    if changes:
        save_settings(client, endpoint, settings, changes, wanted_values)
        log('Jellyfin: you can search and ask for new films there now. (Jellyfin Enhanced is connected to Seerr.)')
    if apply:
        # On every run, not only the one that installs it: a server may have the plugin
        # already, and browsers that still hold the page from before it.
        refresh_page(log)
    return [row(CHECK, 'pass')]
