"""Read-only gateway transport/configuration checks; client acceptance is separate."""

import ssl, urllib.request, urllib.error
from pathlib import Path
import gateway_tools as g
import status_checks as health
from neko_common import app_named, safe_path, local_opener
from translatable import filled

# The answers that show an app's listener was reached over trusted HTTPS (a sign-in page, a redirect).
REACHED = (200, 201, 204, 301, 302, 303, 307, 308, 401, 403)


def check(config, kind):
    def row(key, name, status, detail):
        return {'id': 'gateway:' + kind + ':' + key, 'name': name, 'status': status, 'detail': detail}

    if kind == 'tailnet':
        return [tailnet_row(config, row)]
    return lan_rows(config, row)


AWAY_NAME = 'Addresses of the apps through Tailscale'


def tailnet_row(config, row):
    """The Tailscale gateway's one row: the private routes setup owns are the ones it
    saved, for this server's apps, and their HTTPS certificate is there."""
    try:
        node = g.tailnode()
        expected = g.tailnet_routes(config, node)
        saved = health.read_json(Path(config['data_mount']) / 'gateway/tailnet-owned.json')
        valid = (
            saved.get('format') == 'neko-tailnet-owned-v1'
            and saved.get('host') == node
            and saved.get('status') == 'configured'
            and saved.get('owned') == expected
            and g.here(g.serve_state(), set(expected['TCP']), node) == expected
        )
        # Matching routes are not enough: without Tailscale's certificate every
        # address hangs at the TLS handshake (one try here, no wait).
        problem = g.https_problem(g.tailnet_links(node, expected), wait=0) if valid else None
        if problem:
            state = 'needs_setup'
        else:
            state = 'pass' if valid else 'fail'
        said = 'Each app you chose has its secure address, open only to devices in your Tailscale account.'
        if not valid:
            said = 'The Tailscale addresses are not the ones setup made for your apps. Run setup again: it makes them.'
        return row('routes', AWAY_NAME, state, problem or said)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return row(
            'routes',
            AWAY_NAME,
            'needs_setup',
            'The addresses could not be checked. This server may not be signed in to Tailscale. Run setup again.',
        )


APPS_PAGE = 'the page that lists the apps'


def lan_rows(config, row):
    """The home gateway's rows: its configuration, then each app's listener over HTTPS
    trusted by the gateway's own certificate authority."""
    out = []
    try:
        match = lan_files_match(config)
        out.append(
            row(
                'configuration',
                'Settings of the home addresses',
                'pass' if match else 'fail',
                'The home addresses are set up for this network and the apps you chose.'
                if match
                else 'The home addresses are not set up for this network and the apps you chose. Run setup again.',
            )
        )
        ca = safe_path(Path(config['data_mount']) / 'gateway/caddy-state/caddy/pki/authorities/local/root.crt')
        context = ssl.create_default_context(cafile=str(ca))
        opener = local_opener(urllib.request.HTTPSHandler(context=context))
        host = g.lan(config)[0]
        for app in ['portal', *g.selected(config)]:
            port = g.lan_ports(config)[app]
            good = answered(opener, 'https://' + host + ':' + str(port) + '/') in REACHED
            out.append(
                row(
                    app,
                    filled('Home address: {app}', app=APPS_PAGE if app == 'portal' else app_named(app)),
                    'pass' if good else 'fail',
                    'This address answers on the server. Opening it from another device is a test of its own.'
                    if good
                    else 'This address does not answer. Check that the app runs, then run setup again.',
                )
            )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        out.append(
            row(
                'setup',
                'Settings of the home addresses',
                'needs_setup',
                'The home addresses could not be checked, so they may not be set up. Run setup again.',
            )
        )
    return out


def lan_files_match(config):
    """The gateway's settings are the ones setup would write now, and every file setup
    wrote for it still has the checksum setup saved."""
    g.verify_lan(config)
    saved = g.managed(Path(config['data_mount']) / 'gateway/lan-managed.json')
    expected = g.lan_model(config, Path('/usr/local/share/nekoserver-gateway/lan'))
    actual = health.read_json('/etc/nekoserver-gateway/lan.json')
    valid = actual == expected and bool(saved.get('sha256'))
    for name, digest in saved.get('sha256', {}).items():
        if g.hashes({safe_path(name): safe_path(name).read_bytes()})[name] != digest:
            valid = False
    return valid


def answered(opener, url):
    """The HTTP status an address answered with; None when it did not answer."""
    code = None
    try:
        with opener.open(url, timeout=health.PAGE_ANSWERS) as response:
            code = response.status
            response.read(1024)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
    except OSError:
        pass  # no answer, or cut off after its status: what it said is kept
    return code
