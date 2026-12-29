"""Streamyfin, the phone app for watching (README.md, "Your phone"), and its server side.

Streamyfin (github.com/streamyfin/streamyfin) plays what Jellyfin has, and its own search
also finds films and shows the server does not have and asks Seerr for them. For that
the app must know where Seerr is. Its companion plugin for Jellyfin
(github.com/streamyfin/jellyfin-plugin-streamyfin) hands settings to every phone that
signs in: set up here with Jellyfin's API, as Jellyfin Enhanced is (jellyfin_requests.py):
its repository added, the plugin installed and Jellyfin restarted for it, then Seerr's
address for phones written to its settings. That address is Seerr's private address
(gateway_tailnet), so it is known only once the private addresses are: the plugin is
installed when the apps are connected, and given the address when there is one.

Nothing else of the plugin's settings is changed: they are read whole, the one value
set, and written back. Switched off (onboarding.streamyfin: false), the plugin is
neither installed nor changed.
"""

import json
import re
import time
from pathlib import Path

import jellyfin_requests
from media_libraries import SetupRequired, row
from neko_common import SHARED

NAME = 'Streamyfin'
# The plugin's own ID and repository (its manifest and its README's "Install").
GUID = '1e9e5d38-6e67-4615-8719-e98a5c34f004'
REPOSITORY = 'https://raw.githubusercontent.com/streamyfin/jellyfin-plugin-streamyfin/main/manifest.json'
CHECK = 'jellyfin:streamyfin'
# The plugin's setting for Seerr's address, as it stores it (the app reads this name).
SEERR_URL = 'jellyseerrServerUrl'
# The Tailscale port of Seerr's private address.
SEERR_PORT = next(app['tailnet'] for app in SHARED['apps'] if app['id'] == 'seerr')
WAITS = 'Until then you cannot search in Streamyfin for films you do not have. It plays your own films as before'
# Where the private addresses are kept once they are made (modules/gateway_tailnet.py).
ADDRESSES = 'reports/gateway-tailnet.json'


def seerr_address(root):
    """Seerr's address for phones (its private address), or None before there is one."""
    try:
        links = json.loads((Path(root) / ADDRESSES).read_text()).get('links')
    except (OSError, ValueError, AttributeError):
        return None
    address = links.get('seerr') if isinstance(links, dict) else None
    if isinstance(address, str) and address.startswith('https://'):
        return address.rstrip('/')
    return None


def stored(client):
    """The plugin's settings as it keeps them, whole (its backup; an administrator's)."""
    backup = client.call('/streamyfin/v1/backup')
    config = backup.get('config') if isinstance(backup, dict) else None
    if not isinstance(config, dict):
        raise RuntimeError('jellyfin: unsupported Streamyfin settings')
    return config


def address_kept(config):
    value = (config.get('settings') or {}).get(SEERR_URL)
    return value.get('value') if isinstance(value, dict) else None


def write_address(client, config, address):
    """`address` as Seerr's in the plugin's settings (`config`, as it keeps them now), then
    read back. '' leaves the plugin without a Seerr."""
    settings = dict(config.get('settings') or {})
    earlier = settings.get(SEERR_URL)
    locked = bool(earlier.get('locked')) if isinstance(earlier, dict) else False
    settings[SEERR_URL] = {'locked': locked, 'value': address}
    # The plugin takes its whole settings as one YAML document; JSON is YAML.
    answer = client.call('/streamyfin/config/yaml', 'POST', {'Value': json.dumps({**config, 'settings': settings})})
    if not isinstance(answer, dict) or answer.get('Error') is not False or address_kept(stored(client)) != address:
        raise RuntimeError("Jellyfin did not keep Seerr's address for its Streamyfin plugin. Run setup again.")


# Seerr's private address, as the Tailscale gateway makes it.
OUR_SEERR = re.compile(r'https://[A-Za-z0-9.-]+\.ts\.net:' + str(SEERR_PORT))


def clear_address(client):
    """Seerr is no longer one of the apps: the address NekoServer gave the plugin is cleared,
    so the phones stop searching an app that is gone. An address someone typed there
    stays. True when it was cleared."""
    plugin = jellyfin_requests.installed(client, GUID)
    if plugin is None or plugin.get('Status') != 'Active':
        return False
    config = stored(client)
    if not OUR_SEERR.fullmatch(str(address_kept(config) or '')):
        return False
    write_address(client, config, '')
    return True


def set_address(client, address, log=print):
    """Seerr's address in the plugin's settings; everything else as it was. True when it
    was changed. A lock the person put on the setting is kept."""
    config = stored(client)
    if address_kept(config) == address:
        return False
    write_address(client, config, address)
    log('Jellyfin: Streamyfin on your phones finds Seerr by itself now. Search there, then choose "Discover".')
    return True


def connect(client, root, apply, wanted=True, with_seerr=True, log=print, clock=None, sleep=None):
    """The rows for setup's report. `client`: Jellyfin, signed in as its administrator.
    `with_seerr`: Seerr is one of this server's apps."""
    clock, sleep = clock or time.monotonic, sleep or time.sleep
    if not wanted:
        return [row(CHECK, 'pass', 'Switched off in my-config.json ("streamyfin" under "onboarding").')]
    plugin = jellyfin_requests.installed(client, GUID)
    if plugin is None:
        if not apply:
            return [row(CHECK, 'needs_setup', 'Not installed yet. Setup installs the Streamyfin plugin in Jellyfin.')]
        plugin = jellyfin_requests.install(client, log, clock, sleep, NAME, GUID, REPOSITORY, WAITS)
    if plugin.get('Status') != 'Active':
        raise SetupRequired(
            f'The Streamyfin plugin is not active in Jellyfin. {WAITS}. In Jellyfin, open Dashboard, Plugins to see why, then '
            f'run setup again. (Its state there: {plugin.get("Status") or "none"}.)'
        )
    if not with_seerr:
        return [row(CHECK, 'pass')]
    address = seerr_address(root)
    if not address:
        # A first setup: the private addresses are made after the apps are connected
        # (modules/gateway_tailnet.py gives the plugin the address then).
        return [row(CHECK, 'pass', "Installed. Setup adds Seerr's address once the secure addresses are made.")]
    if address_kept(stored(client)) != address:
        if not apply:
            return [row(CHECK, 'needs_setup', "Setup gives Streamyfin Seerr's address.")]
        set_address(client, address, log)
    return [row(CHECK, 'pass')]


def give_address(config, log=print, factory=None):
    """After the private addresses are made: the address given to the plugin, signed in
    with Jellyfin's saved login. Never fails the step that calls it: what could not be
    done is said, and done by the next run that connects the apps."""
    import account_store
    import media_libraries

    root = config['data_mount']
    if not config.get('onboarding', {}).get('streamyfin', True):
        return None
    address = seerr_address(root)
    if not address:
        return None
    client = None
    try:
        login = account_store.get(config, 'jellyfin', verified=True)
        if not login:
            return None
        client = (factory or media_libraries.Client)('jellyfin')
        media_libraries.sign_in(client, login['username'], login['password'])
        if jellyfin_requests.installed(client, GUID) is None:
            return None  # installed by the step that connects the apps, with the address
        return set_address(client, address, log)
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        log(f"Streamyfin: its plugin does not have Seerr's address yet. Setup tries again the next time it runs. {exc}")
        return None
    finally:
        if client is not None:
            client.close()
