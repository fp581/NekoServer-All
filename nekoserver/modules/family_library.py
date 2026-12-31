"""The family library: films, shows and music shared with family by streaming, through a
Tailscale machine of this server's own, "<server>-library".

This step starts that machine (compose/family-library.yaml) and writes what it passes
through, as a list of {app, port, target}: Jellyfin, Navidrome, and Seerr (for asking for
films, with Jellyfin). Everything after that is on the dashboard's Family Nest page, in the
control service (runtime/src/nest/library.rs): signing the machine in, keeping it passing
through exactly that list, and each family member's logins. FAMILY-NEST.md is the guide.

It runs only on a server that keeps family backups (Family Nest's host side, whose page
the library is on) and has Jellyfin or Navidrome; otherwise it stops the machine and
removes the list (the machine's Tailscale state is kept, so it comes back as the same
machine). It runs after the apps: the machine joins their Docker network."""

from translatable import filled, listed
import subprocess
from pathlib import Path

from modules import family_nest
from neko_common import (
    SHARED,
    app_port,
    atomic_json,
    atomic_write,
    compose_up,
    ensure_directory,
    media_services,
    mount_path,
    nest_enabled,
    safe_path,
)

DEPENDENCIES = ['family_nest', 'media']
DESCRIPTION = 'Family library: films, shows and music streamed to family over a Tailscale machine of its own'

TITLE = 'Family library'
NEST = SHARED['nest']
SETTINGS = Path(NEST['library_settings'])
PROJECT = NEST['library_project']
MANIFEST = 'compose.yaml'
# What the library machine may pass through, in this order, when the app is set up. Seerr
# only beside Jellyfin: it asks for films and shows for Jellyfin. Each app is reached by
# its Compose service name on the apps' network, which is its id (compose/<app>.yaml).
OFFERED = ('jellyfin', 'navidrome', 'seerr')


def passes(config):
    """[{app, port, target}]: the apps the library machine passes through on this server."""
    apps = [app for app in OFFERED if app in media_services(config)]
    if 'jellyfin' not in apps and 'seerr' in apps:
        apps.remove('seerr')
    return [{'app': app, 'port': app_port(app), 'target': f'{app}:{app_port(app)}'} for app in apps]


def folders(config):
    """(the project folder, the machine's Tailscale state folder) on the app SSD."""
    data = mount_path(config['data_mount'])
    return data / 'compose' / PROJECT, data / NEST['folder'] / 'library' / 'tailscale'


def compose(manifest):
    return ['docker', 'compose', '-f', str(manifest), '-p', PROJECT]


def wanted(config):
    """The passes when the library is set up here, else []: Family Nest on, keeping family
    backups (the page the library is on), and Jellyfin or Navidrome set up."""
    if not nest_enabled(config) or not family_nest.wanted_sides(config)[0]:
        return []
    found = passes(config)
    return found if any(p['app'] in ('jellyfin', 'navidrome') for p in found) else []


def start(ctx, found):
    """The library machine started, and the list of what it passes through written."""
    project, machine = folders(ctx.config)
    ensure_directory(project, 0o700)
    ensure_directory(machine, 0o700)
    template = (Path(__file__).resolve().parents[1] / 'compose' / 'family-library.yaml').read_text(encoding='utf-8')
    manifest = project / MANIFEST
    # The same ${NEKO_...} filling as the nest's own Compose file.
    atomic_write(manifest, family_nest.render(template, {'LIBRARY_TAILSCALE': str(machine)}), 0o600)
    compose_up(compose(manifest), TITLE, ctx.log)
    ensure_directory(SETTINGS.parent, 0o700)
    atomic_json(SETTINGS, {'passes': found})


def stop(ctx):
    """No library here (any more): the machine stopped and the list removed. Its Tailscale
    state and the family members' list are kept, so switching it back on needs no new
    sign-in; their logins stay in the apps until removed on the page."""
    manifest = folders(ctx.config)[0] / MANIFEST
    if manifest.exists():
        subprocess.run([*compose(manifest), 'down'], capture_output=True, timeout=300, check=False)
    settings = safe_path(SETTINGS)
    if settings.exists():
        settings.unlink()


NOT_SET_UP = (
    '{title}: not set up. It needs Family Nest with backups from family members kept here, and Jellyfin or Navidrome.'
)


def run(ctx):
    found = wanted(ctx.config)
    if not ctx.apply:
        ctx.log(
            filled(
                '{title}: gets a Tailscale machine of its own, which offers only {apps}.',
                title=TITLE,
                apps=listed([p['app'] for p in found]),
            )
            if found
            else filled(
                NOT_SET_UP,
                title=TITLE,
            )
        )
        return
    if not found:
        stop(ctx)
        ctx.log(filled(NOT_SET_UP, title=TITLE))
        return
    if family_nest.address_kept(family_nest.SETTINGS) is None:
        # Family Nest keeps family backups only once Tailscale gives this server an address.
        stop(ctx)
        ctx.log(f'{TITLE}: waiting for Tailscale. Connect this server to Tailscale, then run setup again.')
        return
    start(ctx, found)
    ctx.log(
        f"{TITLE}: installed. On the dashboard's Family Nest page, sign the library in to Tailscale and add family members "
        '(the page asks for your PIN).'
    )
