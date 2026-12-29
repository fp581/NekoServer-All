"""Selected-app HTTPS gateways; never publish Funnel or change Docker bindings."""

import native_runtime
import permission_checks
import selinux_policy
import datetime as dt, hashlib, html, ipaddress, json, os, pwd, re, shutil, socket, ssl, subprocess, tempfile, time
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
import status_checks as health
import recovery_tools
from network_access import lan, verify_lan, choose_lan, save_settings
import host
import known_fixes
from translatable import counted, filled, technical
from translatable import listed as listing  # this file's own listed() reads a settings list
from neko_common import (
    command_failed,
    nextcloud_enabled,
    SHARED,
    VERSION,
    safe_path,
    atomic_write,
    atomic_json,
    ensure_directory,
    local_opener,
    app_port,
    SYSTEMD_UNITS,
    dashboard_port,
    immich_wanted,
    media_services,
)

LOOPBACK = 'http://127.0.0.1:'
# (name on the phone page, local port, private Tailscale port)
# (shared.json: the apps with a "tailnet" port are the ones the gateway can publish.)
PHONE_NAMES = {'navidrome': 'Music'}
APPS = {
    app['id']: (PHONE_NAMES.get(app['id'], app['name']), app_port(app['id']), app['tailnet'])
    for app in SHARED['apps']
    if 'tailnet' in app
}
ROOT = Path(__file__).resolve().parent
# The home addresses' usual ports (the app menu, then the apps as in APPS). When another
# program on the PC has one, setup takes the next free one of the spares instead and
# keeps the choice in the settings ("lan_ports" under "gateway").
LAN_DEFAULTS = {'portal': 8442, **{app: APPS[app][2] for app in APPS}}
SPARE_PORTS = range(8450, 8500)


def lan_ports(config):
    """{app: port} for the home addresses of the app menu ('portal') and the selected
    apps: the usual ports, or the ones setup chose instead."""
    chosen = config.get('gateway', {}).get('lan_ports', {})
    out = {}
    if not isinstance(chosen, dict):
        chosen = None
    if chosen is None:
        raise RuntimeError(
            '"lan_ports" under "gateway" in my-config.json must be a group of settings, {...}. Setup stops until it is fixed.'
        )
    for app in ['portal', *selected(config)]:
        port = chosen.get(app, LAN_DEFAULTS[app])
        if type(port) is not int or not 1024 <= port <= 65535:
            raise RuntimeError(
                f'"{app}" in "lan_ports" under "gateway" in my-config.json must be a port number from 1024 to 65535. Setup '
                'stops until it is fixed.'
            )
        out[app] = port
    if len(set(out.values())) != len(out):
        raise RuntimeError(
            'Two apps have the same port in "lan_ports" under "gateway" in my-config.json. Setup stops until it is fixed.'
        )
    return out


def owned_listeners(config):
    """ip:port pairs the running NekoServer home gateway itself listens on (its own ports
    are not "taken")."""
    path = LAN_CONFIG
    ledger = managed(Path(config['data_mount']) / 'gateway/lan-managed.json')
    old = health.read_json(path)
    rc, _ = health.run(['systemctl', 'is-active', '--quiet', GATEWAY_LAN_UNIT])
    owned = set()
    if (
        rc == 0
        and path.is_file()
        and ledger.get('sha256', {}).get(str(path)) == hashlib.sha256(path.read_bytes()).hexdigest()
    ):
        for server in old.get('apps', {}).get('http', {}).get('servers', {}).values():
            owned.update(server.get('listen', []))
    return owned


def port_free(ip, port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            # Connections the gateway closed a moment ago (TIME_WAIT) do not make its own
            # port look taken; a program listening on it still does.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((ip, port))
    except OSError:
        return False
    return True


def choose_lan_ports(ctx):
    """The home addresses' ports: the usual ones, except where another program on this PC
    already has one, which gets the next free spare instead (saved for later runs, so an
    address never changes once given out)."""
    config = ctx.config
    ip, _ = lan(config)
    ports = lan_ports(config)
    owned = owned_listeners(config)
    # Ports given out before stay with their app, also while it is not selected: its old
    # address never opens another app, and it gets the same one back.
    saved = {k: v for k, v in config.get('gateway', {}).get('lan_ports', {}).items() if type(v) is int}
    taken = set(ports.values()) | set(saved.values())
    changed = []
    for app, port in ports.items():
        if ip + ':' + str(port) in owned or port_free(ip, port):
            continue
        spare = next((p for p in SPARE_PORTS if p not in taken and port_free(ip, p)), None)
        if spare is None:
            raise RuntimeError(
                f'Another program on this server uses port {port} at {ip}, and the spare ports {SPARE_PORTS.start} to '
                f'{SPARE_PORTS.stop - 1} are in use too, so the apps get no home addresses. Stop a program that uses one of '
                'them, then run setup again.'
            )
        taken.add(spare)
        ports[app] = spare
        changed.append((app, port, spare))
    for app, port, spare in changed:
        ctx.log(
            f'Home addresses: another program on this server uses port {port}, so '
            f'{APPS[app][0] if app in APPS else "the page that lists the apps"} uses port {spare}.'
        )
    if changed:
        config.setdefault('gateway', {})['lan_ports'] = {**saved, **ports}
        save_settings(ctx)
    return ports


LAN_CONFIG = Path('/etc/nekoserver-gateway/lan.json')  # the home gateway's Caddy settings
GATEWAY_LAN_UNIT = 'nekoserver-gateway-lan.service'  # the home gateway's service
# Each gateway's report on the apps drive: the addresses it gives out.
LAN_REPORT = 'reports/gateway-lan.json'
TAILNET_REPORT = 'reports/gateway-tailnet.json'
# The record of the files the gateway step wrote (their checksums, caddy's account) lives on
# the SSD beside the certificates; a copy stays on the system disk beside the files
# themselves, so a replaced SSD (RECOVERY.md) does not make setup refuse them as someone else's.
LAN_RECORD = Path('/etc/nekoserver-gateway/lan-managed.json')


def managed(ledger, copy=LAN_RECORD):
    """What the gateway step wrote last time: the SSD's record, or its copy on the system
    disk when the SSD is new (replaced after it broke; the files it describes are still here)."""
    saved = health.read_json(ledger)
    return saved if saved.get('sha256') else health.read_json(copy)


HTTPS = 'https://'
OCC_GET, OCC_SET, OCC_DELETE = 'config:system:get', 'config:system:set', 'config:system:delete'


class CommandFailed(RuntimeError):
    """A gateway command that ran and exited with an error: its exit code and what it
    printed (so a caller can tell one answer, such as occ's "not set", from a failure)."""

    def __init__(self, message, code, stdout, stderr):
        super().__init__(message)
        self.code, self.stdout, self.stderr = code, stdout or '', stderr or ''


# A Tailscale address that did not finish setting up in time. What is known is only that
# the command did not finish; the most likely reason (HTTPS Certificates off in the Tailscale
# account: tailscale serve then waits for them) is named as the thing to check, not as the cause.
SERVE_TIMED_OUT = (
    'Tailscale did not finish setting up an app address within {seconds} seconds, so the secure addresses of your apps may '
    'not open. First check that HTTPS certificates are on in your Tailscale account: open {page} , turn on MagicDNS, scroll '
    'to "HTTPS Certificates" and choose "Enable HTTPS". Then run  sudo bash install.sh  again. (The command that did not '
    'finish: tailscale serve)'
)


def command(args, timeout=health.DOCKER_ANSWERS, env=None):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env, check=False)
    except OSError:
        raise RuntimeError(command_failed(args, 'nothing, because it could not start')) from None
    except subprocess.TimeoutExpired:
        if args[0] == 'tailscale' and 'serve' in args[1:2]:  # (not a list: test_spec_t25 reads those as commands)
            raise RuntimeError(filled(SERVE_TIMED_OUT, seconds=timeout, page=technical(DNS_PAGE))) from None
        raise RuntimeError(command_failed(args, f'nothing within {timeout} seconds')) from None
    if p.returncode:
        # The command's own last error line says what to fix (no values are in it), not
        # tailscale's "try `tailscale serve --help`" under it, which would hide the reason.
        lines = [line.strip() for line in p.stderr.splitlines() if line.strip()]
        last = next((line for line in reversed(lines) if not line.startswith('try `')), None)
        last = last or (lines[-1] if lines else 'nothing')
        raise CommandFailed(command_failed(args, last[-300:]), p.returncode, p.stdout, p.stderr)
    return p.stdout


# The gateway list as config.json ships it; a list that still reads like this follows
# the apps you set up (Immich off means no Immich address), while a list you changed
# yourself is taken as it is, and an app in it that isn't set up stops setup.
DEFAULT_SERVICES = ('jellyfin', 'seerr', 'immich', 'navidrome', 'nextcloud')


def installed(config, app):
    if app == 'nextcloud':
        return nextcloud_enabled(config)
    if app == 'immich':
        return immich_wanted(config)
    return app in media_services(config)


NO_APP_SAID = (
    'No app that you open from other devices is set up on this server, so there are no app addresses to make. To get them, '
    'switch such an app on in setup.'
)


def no_apps(config):
    """The gateway list is the default one and none of its apps is set up (every group
    off): the address steps have nothing to do, and are done."""
    apps = config.get('gateway', {}).get('services', list(APPS))
    return list(apps) == list(DEFAULT_SERVICES) and not any(installed(config, a) for a in apps)


def selected(config):
    apps = config.get('gateway', {}).get('services', list(APPS))
    if not isinstance(apps, list) or not apps or len(apps) != len(set(apps)) or not set(apps) <= set(APPS):
        raise RuntimeError(
            filled(
                '"services" under "gateway" in my-config.json must be a list of apps, each named once, out of {apps}. Setup '
                'stops until it is fixed.',
                apps=listing([technical(app) for app in APPS]),
            )
        )
    if list(apps) == list(DEFAULT_SERVICES):
        apps = [a for a in apps if installed(config, a)]
        if not apps:
            raise RuntimeError(NO_APP_SAID)
        return apps
    for app in apps:
        if not installed(config, app):
            raise RuntimeError(
                f'"services" under "gateway" in my-config.json lists {app}, but that app is not set up on this server, so '
                'this part of setup stops here. Take it out of the list, or switch the app on, then run setup again.'
            )
    return apps


def logins_verified(config, apps):
    """Every one of these apps has a saved login the accounts step verified (and, for
    Seerr and Jellyfin, their first-run setup done with it)."""
    import account_store

    try:
        if not account_store.enabled(config):
            return False
        return all(account_store.get(config, app, verified=True) for app in apps)
    except (OSError, RuntimeError, KeyError, ValueError):
        return False


def unverified(config, apps):
    """The apps among these whose saved login the accounts step has not verified."""
    import account_store

    try:
        if not account_store.enabled(config):
            return list(apps)
        return [app for app in apps if not account_store.get(config, app, verified=True)]
    except (OSError, RuntimeError, KeyError, ValueError):
        return list(apps)


def waiting_said(config):
    """Why a gateway step waits, for the finishing screen: the logins that could not be
    verified, or the home network not chosen yet."""
    apps = selected(config)
    if config.get('gateway', {}).get('confirmed_services') != apps and not logins_verified(config, apps):
        return unverified_said(config, apps)
    return 'This server is not connected to a home network yet, so the apps have no address there. Connect it, then run setup again.'


# What a gateway step that waits for a login does: it applies no routes, so no app gets a
# new address and the ones made before keep working.
KEPT = 'No app address was added. The addresses made before stay as they were.'


def unverified_said(config, apps):
    """Why no app address is added, and what to do about it."""
    import account_store

    names = listing([APPS[app][0] for app in unverified(config, apps) if app in APPS] or list(apps))
    if not account_store.enabled(config):
        return (
            f'{KEPT} NekoServer does not save the logins on this server ("accounts" is switched off in my-config.json), so it '
            'cannot check that strangers stay out of each app. Switch "accounts" on and run setup again. Or check each app '
            'yourself, and list the ones you checked as "confirmed_services" under "gateway" in my-config.json.'
        )
    return (
        f'{KEPT} Setup could not sign in to {names}, so it cannot tell that strangers stay out. Run  sudo bash install.sh  '
        'again: the step App accounts checks the logins, and says what is wrong with one that does not work.'
    )


def configure(ctx, kind):
    cfg = ctx.config
    apps = selected(cfg)
    opts = cfg.setdefault('gateway', {})
    changed = False
    if 'services' not in opts:
        opts['services'] = list(apps)
        changed = True
    # The same choice as LAN folder sharing (Samba), asked once by whichever runs first.
    if kind == 'lan' and not choose_lan(ctx):
        return False
    if opts.get('confirmed_services') != apps:
        if logins_verified(cfg, apps):
            # The accounts step signed into every one of these apps with its saved login
            # a moment ago (their first-run setup done, no public sign-up): nothing is
            # left to check by hand.
            ctx.log(
                filled(
                    'The logins of {apps} work, so these apps can get their addresses.',
                    apps=listing([APPS[app][0] if app in APPS else app for app in apps]),
                )
            )
        else:
            # Not verified is not safe: nobody's word stands in for the check. No address
            # is added, and the reason says which apps and what to do.
            ctx.log(unverified_said(cfg, apps))
            return False
        opts['confirmed_services'] = list(apps)
        changed = True
    if changed:
        save_settings(ctx)
    return True


# The apps whose first-run setup must be finished before they get a home address:
# (app, the address that says so, the field that is true once it is).
# Each app's own word that its first account exists, checked before it is published: an
# app reset or restored empty would otherwise let whoever opens it first become its admin.
ONBOARDING = (
    ('jellyfin', '/System/Info/Public', 'StartupWizardCompleted'),
    ('seerr', '/api/v1/settings/public', 'initialized'),
    ('immich', '/api/server/config', 'isInitialized'),
    ('nextcloud', '/status.php', 'installed'),
)
# Navidrome says it in its page: firstTime is true until its first account is made.
NAVIDROME_FIRST_TIME = re.compile(r'firstTime\\?"\s*:\s*true')


class NoAccount(RuntimeError):
    """The app says its first account is not made yet."""


class NoAnswer(RuntimeError):
    """The app gave no answer on this server."""


def no_answer(app, error):
    """NoAnswer for an app that gave `error` instead of an answer."""
    return NoAnswer(
        filled(
            '{app} does not answer on this server, so it got no new address. Wait until it opens, then run setup '
            'again. The error for {address}: {error}',
            app=APPS[app][0],
            address=technical(LOOPBACK + str(APPS[app][1])),
            error=getattr(error, 'reason', error),
        )
    )


def onboarded(opener, app, endpoint, key):
    """The app answers on this PC and says its first-run setup is finished."""
    try:
        with opener.open(LOOPBACK + str(APPS[app][1]) + endpoint, timeout=5) as r:
            value = json.loads(r.read(64000))
    except (OSError, ValueError) as exc:
        raise no_answer(app, exc) from None
    if not isinstance(value, dict) or value.get(key) is not True:
        raise NoAccount(incomplete(app))


def incomplete(app):
    return (
        f'{APPS[app][0]} has no account yet, so it got no new address: whoever opened it first would become its '
        f'administrator. On the server, open {LOOPBACK}{APPS[app][1]}/ , finish the steps the app shows, then run setup again.'
    )


def navidrome_onboarded(opener):
    """Navidrome has its first account (its page no longer says firstTime)."""
    try:
        with opener.open(LOOPBACK + str(APPS['navidrome'][1]) + '/app/', timeout=5) as r:
            page = r.read(200000).decode('utf-8', 'replace')
    except OSError as exc:
        raise no_answer('navidrome', exc) from None
    if NAVIDROME_FIRST_TIME.search(page):
        raise NoAccount(incomplete('navidrome'))


def first_account_made(opener, app):
    """The app answers and has its first account; NoAnswer or NoAccount when not."""
    if app == 'navidrome':
        navidrome_onboarded(opener)
    for name, endpoint, key in ONBOARDING:
        if name == app:
            onboarded(opener, app, endpoint, key)


# Immich's part that recognises faces and things in photos (a row of acceptance.containers).
# It gets no address, and Immich keeps and shows photos without it, so its state does not
# hold Immich's address back. Immich's database and Redis do: Immich does not work without them.
HELPERS = ('container:immich-machine-learning',)


def unverified_containers(config, app):
    """The check rows (acceptance.item) of this app's own containers whose mounts, networks
    or ports are not the ones setup made, or whose health check has not passed. A container
    beside another app (Byparr, Prowlarr's helper) is never among them."""
    from acceptance import containers

    if app == 'immich':
        checked = containers(config, photos=True)
    elif app == 'nextcloud':
        from cloud_checks import check

        checked = check(config)
    else:
        checked = containers({**config, 'media': {**config.get('media', {}), 'services': [app]}})
    return [r for r in checked if r['status'] != 'pass' and r['id'] not in HELPERS]


class NotReady(NamedTuple):
    """Why an app gets no new address (`reason`); whether its containers are the ones setup
    made, so an address it has already is safe to keep (`itself`); whether it may get
    ready by itself in a moment (`waits`); and the reason's kind, when known_fixes has a fix
    for it (`reason_id`)."""

    reason: str
    itself: bool
    waits: bool
    reason_id: str | None = None


# How long the gateway step waits for an app that may still get ready by itself.
STARTING_WAIT = 120
WAIT_MINUTES = STARTING_WAIT // 60


# An app whose containers do not use the drives, networks and ports setup made (app_trouble).
NOT_VERIFIED = {
    'one': (
        '{app} got no new address, because one part of it is not running as setup set it up: {parts}. Run  sudo docker ps -a  '
        'to see its state, then run setup again.'
    ),
    'other': (
        '{app} got no new address, because these parts of it are not running as setup set them up: {parts}. Run  sudo docker '
        'ps -a  to see their state, then run setup again.'
    ),
}
# One whose parts are as setup made them, and whose health checks did not pass in the wait.
NOT_WELL = {
    'one': (
        '{app} got no new address, because one health check of it did not pass within {minutes} minutes: {parts}. Run setup '
        'again in a few minutes.'
    ),
    'other': (
        '{app} got no new address, because these health checks of it did not pass within {minutes} minutes: {parts}. Run '
        'setup again in a few minutes.'
    ),
}
DOCKER_SILENT = '{app} got no new address, because Docker did not answer when setup asked how it runs. Run setup again in a few minutes.'


def app_trouble(config, app, opener):
    """Why this app may not get an address now (NotReady), or None when it may."""
    from acceptance import may_settle

    silent = None
    try:
        first_account_made(opener, app)
    except NoAccount as exc:
        return NotReady(str(exc), itself=False, waits=False)
    except NoAnswer as exc:
        silent = str(exc)
    failed = unverified_containers(config, app)
    if not failed and not silent:
        return None
    # A container Docker said nothing about does not count as the one setup made.
    unknown = [row for row in failed if row.get('no_answer') is True]
    wrong = [row for row in failed if not may_settle(row) and row not in unknown]
    if silent:
        said = silent
    elif unknown and not wrong:
        said = filled(DOCKER_SILENT, app=APPS[app][0])
    else:
        shown = wrong or failed
        parts = listing([technical(row.get('name') or row.get('id', '?')) for row in shown])
        words = NOT_VERIFIED if wrong else NOT_WELL
        said = counted(len(shown), words, app=APPS[app][0], parts=parts, minutes=WAIT_MINUTES)
    return NotReady(said, itself=not wrong and not unknown, waits=not wrong, reason_id='app_silent' if silent else None)


def readiness(config, sleep=time.sleep, clock=time.monotonic):
    """{app: NotReady} for the selected apps that may not get an address now: {} when every
    one may. RuntimeError with why when none may, so nothing is changed."""
    apps = selected(config)
    if config.get('gateway', {}).get('confirmed_services') != apps:
        raise RuntimeError(unverified_said(config, apps))
    # A snap's Docker takes over Docker's socket: every container would look missing.
    if host.snap_docker():
        raise RuntimeError(host.SNAP_DOCKER)
    opener = local_opener()
    # Docker may have started the apps a moment ago (a drive came back, a step before this
    # one), and setup itself keeps a slow server busy: a health check then says "starting"
    # or "unhealthy" for a while. Such an app is waited for, not failed at once.
    deadline = clock() + STARTING_WAIT
    trouble = {app: app_trouble(config, app, opener) for app in apps}
    while clock() < deadline and any(found and found.waits for found in trouble.values()):
        sleep(10)
        for app, found in trouble.items():
            if found and found.waits:
                trouble[app] = app_trouble(config, app, opener)
    left = {app: found for app, found in trouble.items() if found}
    if len(left) == len(apps):
        raise known_fixes.failure_of(reasons(left))
    return left


def reasons(left):
    """Why each of these apps got no new address (readiness), each reason once, with the
    first kind among them that has a fix (known_fixes.KnownReason)."""
    said = ' '.join(dict.fromkeys(found.reason for found in left.values()))
    return known_fixes.KnownReason(said, next((found.reason_id for found in left.values() if found.reason_id), None))


def with_addresses(config, left, had):
    """`config` listing only the apps that get an address on this gateway. An app that is
    not ready gets none, except that one that is still itself keeps the address it has
    already (`had`: the apps with one), so a busy moment takes nothing away."""
    if not left:
        return config
    apps = [app for app in selected(config) if app not in left or (left[app].itself and app in had)]
    return {**config, 'gateway': {**config['gateway'], 'services': apps}}


# Said after why some apps got no new address (reasons), by the step that gave the others theirs.
OTHERS_READY = 'The addresses of your other apps are ready.'
SWITCHED_OFF = {
    'one': 'The address {apps} had before is switched off until then.',
    'other': 'The addresses {apps} had before are switched off until then.',
}


def left_out(left, had, config, report):
    """`report`, with what to say about the apps that got no new address ("left_out") when
    there are any: the step fails with it once everything else is done. `config` lists the
    apps with an address now (with_addresses), `had` those with one before."""
    if not left:
        return report
    why = reasons(left)
    said = [why]
    off = [APPS[app][0] for app in left if app in had and app not in selected(config)]
    if off:
        said.append(counted(len(off), SWITCHED_OFF, apps=listing(off)))
    words = ' '.join([*said, OTHERS_READY])
    return {**report, 'left_out': known_fixes.KnownReason(words, known_fixes.reason_id_of(why))}


PORTAL_STYLE = (
    ':root{color-scheme:light dark}'
    'body{margin:0;background:var(--bg);color:var(--text);font:18px system-ui}'
    'main{max-width:850px;margin:8vh auto;padding:30px}svg{width:96px;height:96px}'
    'h1{font-size:42px;margin-bottom:8px}p{color:var(--muted);line-height:1.6}'
    'nav{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px;margin:40px 0}'
    'a{padding:35px;border:1px solid var(--line);border-radius:20px;background:var(--surface);'
    'color:var(--purple);text-decoration:none;font-weight:600}'
    'a:hover,a:focus-visible{outline:2px solid var(--purple);background:var(--raised)}'
    'a span{float:right;color:var(--pink)}small{color:var(--muted)}'
)


def portal(config, host):
    apps = selected(config)
    ports = lan_ports(config)
    cards = ''.join(f'<a href="https://{host}:{ports[a]}/">{html.escape(APPS[a][0])} <span>↗</span></a>' for a in apps)
    logo = (ROOT / 'dashboard/logo.svg').read_text()
    # The dashboard's own colours (dashboard/theme.css, written once), following the
    # device's light or dark setting, so this page matches the dashboard.
    theme = (ROOT / 'dashboard/theme.css').read_text()
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NekoServer · Apps</title><style>'
        + theme
        + PORTAL_STYLE
        + '</style><main>'
        + logo
        + '<h1>Apps</h1><p>Welcome home. Choose an app and sign in with its own account.</p><nav aria-label="Apps">'
        + cards
        + '</nav><small>This page lists only the apps you chose to open from other devices.</small></main></html>'
    )


def lan_model(config, portal_root):
    ip, net = lan(config)
    servers = {}
    ports = lan_ports(config)
    for app in ['portal', *selected(config)]:
        port = ports[app]
        handler = (
            {'handler': 'file_server', 'root': str(portal_root), 'hide': ['.*']}
            if app == 'portal'
            else {'handler': 'reverse_proxy', 'upstreams': [{'dial': '127.0.0.1:' + str(APPS[app][1])}]}
        )
        match = {'host': [ip], 'remote_ip': {'ranges': [net]}}
        if app == 'portal':
            match['path'] = ['/', '/index.html']
        servers[app] = {
            'listen': [ip + ':' + str(port)],
            'protocols': ['h1', 'h2'],
            'automatic_https': {'disable_redirects': True},
            'routes': [
                {'match': [match], 'handle': [handler], 'terminal': True},
                {'handle': [{'handler': 'static_response', 'status_code': 403}], 'terminal': True},
            ],
        }
    return {
        'admin': {'disabled': True},
        'apps': {
            'pki': {'certificate_authorities': {'local': {'install_trust': False}}},
            'tls': {
                'automation': {'policies': [{'subjects': [ip], 'issuers': [{'module': 'internal', 'ca': 'local'}]}]}
            },
            'http': {'servers': servers},
        },
    }


# How long the start check waits for the home-network address to appear (shared.json).
ADDRESS_WAIT = SHARED['gateway_start']['address_wait_seconds']
GATEWAY_TRIES = 6


def unit(config, code, state):
    data = config['data_mount']
    media = config['media_mount']
    guard = str(code / 'nekoserver-runtime') + ' gateway-guard'
    # Each try may wait ADDRESS_WAIT for the address, then 10 s before the next one: the
    # limit's window holds all the tries, so they still end.
    window = GATEWAY_TRIES * (ADDRESS_WAIT + 60)
    return (
        '[Unit]\nDescription=NekoServer LAN HTTPS gateway\nWants=network-online.target\nAfter=network-online.target\n'
        # A refusal of the start check (ExecStartPre) is a failure Restart= retries, and
        # RestartPreventExitStatus= looks only at the main process: retrying every 10 s
        # stays under systemd's own limit (5 in 10 s) and would go on for ever. So: six
        # tries, then it shows as failed on the dashboard (Starts by itself). Drive return,
        # the NAS check and setup start it again.
        f'StartLimitIntervalSec={window}s\nStartLimitBurst={GATEWAY_TRIES}\nRequiresMountsFor='
        + data
        + ' '
        + media
        # The start check waits for the home-network address (after a power cut the router
        # answers minutes after the PC is up): it is given that long, and a little more.
        + f'\n[Service]\nTimeoutStartSec={ADDRESS_WAIT + 60}s\nUser=caddy\nGroup=caddy\nEnvironment=XDG_DATA_HOME='
        + str(state)
        + '\nEnvironment=XDG_CONFIG_HOME='
        + str(state)
        + '\nExecStartPre=+'
        + guard
        + ' --config /etc/nekoserver-gateway/storage.json\nExecStart=/usr/bin/caddy run --config /etc/nekoserver-gateway/lan.json\nRestart=on-failure\nRestartSec=10s\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\nPrivateDevices=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\nReadWritePaths='
        + str(state)
        + '\nInaccessiblePaths=-/run/docker.sock -/var/run/docker.sock '
        + data
        + '/appdata '
        + data
        + '/docker-engine '
        + media
        + '\nRestrictAddressFamilies=AF_INET AF_UNIX AF_NETLINK\n[Install]\nWantedBy=multi-user.target\n'
    )


def hashes(payloads):
    return {str(p): hashlib.sha256(v if isinstance(v, bytes) else v.encode()).hexdigest() for p, v in payloads.items()}


def own_by_name(path):
    """A file NekoServer's by its name: its own systemd unit, or anything inside a folder
    named nekoserver-* (its settings, its web page, its runtime). Nobody else puts files
    under NekoServer's name."""
    return any(part.startswith('nekoserver-') for part in Path(path).parts)


def preflight(payloads, ledger, copy=LAN_RECORD):
    """Every gateway file already on this PC is as setup would write it, or one setup wrote
    before (its record says so). A file that differs with no record is an earlier install's
    (Linux reinstalled, the SSD replaced by an older release) or changed by hand:
    one under NekoServer's own name is set aside and rewritten (the list returned, for
    the log); a file of someone else's is never overwritten."""
    previous = managed(ledger, copy).get('sha256', {})
    strangers, aside = [], []
    for path, content in payloads.items():
        p = safe_path(path)
        desired = content if isinstance(content, bytes) else content.encode()
        if (
            p.exists()
            and p.read_bytes() != desired
            and hashlib.sha256(p.read_bytes()).hexdigest() != previous.get(str(p))
        ):
            (aside if own_by_name(p) else strangers).append(str(p))
    if strangers:
        names = ' '.join(strangers)
        raise RuntimeError(
            f'These files for the home addresses are already there, and NekoServer has no record of writing them: {names}. '
            'Setup never overwrites a file it did not write, so this part of setup stops here. If they come from an earlier NekoServer on '
            f'this server, or you do not need them, delete them with  sudo rm {names} , then run setup again.'
        )
    return aside


# Where the copy of a unit file is kept: never beside it. A copy in systemd's folder
# would name an old release beside the units that run the new one.
KEPT_UNITS = Path('/etc/nekoserver-backups/units-before')


def set_aside(paths, stamp=None, units=SYSTEMD_UNITS, kept_units=KEPT_UNITS):
    """A copy of each file beside it (name.before-<time>) before setup rewrites it: what an
    earlier install, or a hand, put there is kept to look at. A unit file's copy goes to
    KEPT_UNITS instead. The log lines."""
    stamp = stamp or time.strftime('%Y%m%dT%H%M%S')
    notes = []
    for path in paths:
        p = safe_path(path)
        kept = p.with_name(p.name + '.before-' + stamp)
        if p.parent == Path(units):
            ensure_directory(kept_units, 0o700)
            kept = Path(kept_units) / kept.name
        shutil.copy2(p, kept)
        notes.append(
            f'Home addresses: {p} was from an earlier installation or was changed by hand. Setup wrote it anew, and a copy of '
            f'the one before is at {kept}.'
        )
    return notes


def port_preflight(config):
    """Every home-address port is free or already this gateway's own (choose_lan_ports
    picked them a moment ago; a program started since is the only way this fails)."""
    ip, _ = lan(config)
    owned = owned_listeners(config)
    for port in lan_ports(config).values():
        if ip + ':' + str(port) in owned or port_free(ip, port):
            continue
        raise RuntimeError(
            f'Another program took port {port} at {ip} just now, so the home addresses are not set up. Run setup again: it '
            'picks a free port.'
        )


def adopt_state(state, user, ledger):
    """The gateway's TLS state on the SSD (its certificate authority, which phones trust)
    owned by another account than this PC's caddy. Handed to caddy only when NekoServer
    itself gave it that owner, every file of it (its ledger says so): Linux was reinstalled,
    or Caddy's package was, and caddy got another number (the old number may belong to
    some other account now; the files are still the ones NekoServer gave to caddy).
    Anything else is left as it is, for a person to look at. Returns a line for the log."""
    owner = state.stat()
    try:
        recorded = json.loads(ledger.read_text()) if ledger.is_file() else {}
    except (OSError, ValueError):
        recorded = {}

    def account(uid):
        try:
            return pwd.getpwuid(uid).pw_name
        except KeyError:
            return None

    held = account(owner.st_uid)
    found = {(owner.st_uid, owner.st_gid)}
    for root, folders, files in os.walk(state):
        for name in folders + files:
            item = os.lstat(os.path.join(root, name))
            found.add((item.st_uid, item.st_gid))
    if found != {(recorded.get('uid'), recorded.get('gid'))}:
        raise RuntimeError(
            filled(
                'The certificate files of the home addresses, in {folder}, belong to another account ({account}), so this part of setup '
                'stops here. Give them back with  sudo chown -R caddy:caddy {folder} , then run setup again.',
                folder=technical(str(state)),
                account=technical(held or owner.st_uid),
            )
        )
    for root, folders, files in os.walk(state):
        for name in folders + files:
            os.chown(os.path.join(root, name), user.pw_uid, user.pw_gid, follow_symlinks=False)
    os.chown(state, user.pw_uid, user.pw_gid, follow_symlinks=False)
    return (
        'Home addresses: the certificate from before Linux was reinstalled is used again, so devices that trusted it still '
        'do.'
    )


def caddy_account():
    """Caddy installed from the system's packages, and the unprivileged account it runs as."""
    if not shutil.which('caddy'):
        if not recovery_tools.host_supported():
            raise RuntimeError(
                'The home addresses need the program Caddy, and setup cannot install it on this Linux. Install Caddy yourself, '
                'then run setup again.'
            )
        family = host.current()
        if not family.available('caddy'):
            raise RuntimeError(
                'The home addresses need the program Caddy, and this Linux does not offer it. Install Caddy yourself, then run '
                'setup again.'
            )
        family.install(['caddy'])
    user = pwd.getpwnam('caddy')
    if user.pw_uid == 0 or user.pw_gid == 0:
        raise RuntimeError(
            'Caddy, the program for the home addresses, is set to run with full rights (as root) on this server, which is not '
            'safe, so this part of setup stops here. Install Caddy again from the packages of your Linux, then run setup again.'
        )
    return user


def check_caddy_can_reach(public, user):
    """Caddy's account can go through each of the gateway's folders (or the nearest part of
    it there is yet), and read the folders themselves."""
    for folder in public:
        safe_path(folder)
        existing = folder
        while not existing.exists():
            existing = existing.parent
        if not permission_checks.access(existing, user.pw_uid, {user.pw_gid}, 5 if existing == folder else 1):
            raise RuntimeError(
                f'Caddy, the program for the home addresses, cannot open the folder {existing}, so this part of setup stops here. Open it '
                f'with  sudo chmod o+rx {existing} , then run setup again.'
            )


def validate_caddy(caddy_settings):
    """Caddy's own check of the new settings, on a copy in a fresh temporary folder (its own
    name, nothing from the settings in the path)."""
    with tempfile.TemporaryDirectory(prefix='neko-caddy-validate-') as folder:
        test = Path(folder, 'lan.json')
        test.write_text(caddy_settings)
        command(
            ['caddy', 'validate', '--config', str(test)],
            env={**os.environ, 'XDG_DATA_HOME': folder, 'XDG_CONFIG_HOME': folder},
        )


def start_lan_gateway():
    """The home gateway's service started again with its new settings (stopped when it
    cannot start)."""
    command(['systemctl', 'daemon-reload'])
    # Enabled only: a restart below starts it. `enable --now` would join a start still
    # waiting for an old home-network address (minutes) and time out; restart replaces it.
    command(['systemctl', 'enable', GATEWAY_LAN_UNIT])
    try:
        # Waiting at boot for a home address that changed, it may have failed over and
        # over and used up its start limit; systemd would then refuse this restart for 30
        # minutes, so the failed state is cleared first.
        command(['systemctl', 'reset-failed', GATEWAY_LAN_UNIT])
        command(['systemctl', 'restart', GATEWAY_LAN_UNIT])
    except RuntimeError:
        command(['systemctl', 'stop', GATEWAY_LAN_UNIT])
        raise


def apps_at_home(config):
    """The apps that have a home address now, at this server's present address."""
    ip, _ = lan(config)
    owned = owned_listeners(config)
    return {app for app, port in lan_ports(config).items() if ip + ':' + str(port) in owned}


def _apply_lan(config):
    recovery_tools.require_root()
    recovery_tools.mounts(config)
    verify_lan(config)
    left = readiness(config)
    had = apps_at_home(config) if left else set()
    config = with_addresses(config, left, had)
    data = Path(config['data_mount'])
    state = safe_path(data / 'gateway/caddy-state')
    code = safe_path(Path('/usr/local/lib/nekoserver-gateway') / ('v' + VERSION))
    web = Path('/usr/local/share/nekoserver-gateway/lan')
    ledger = data / 'gateway/lan-managed.json'
    caddy_settings = json.dumps(lan_model(config, web), indent=2) + '\n'
    payloads = {
        LAN_CONFIG: caddy_settings,
        SYSTEMD_UNITS / GATEWAY_LAN_UNIT: unit(config, code, state),
        web / 'index.html': portal(config, lan(config)[0]),
    }
    payloads[code / native_runtime.NAME] = native_runtime.payload(ROOT, config)
    aside = preflight(payloads, ledger)
    port_preflight(config)
    user = caddy_account()
    adopted = None
    if state.exists() and (state.stat().st_uid != user.pw_uid or state.stat().st_gid != user.pw_gid):
        adopted = adopt_state(state, user, ledger)
    # Package Caddy runs without root credentials. Fresh public ancestors must
    # survive a private installer umask; existing restrictive paths are preserved.
    public = (data / 'gateway', code.parent, code, web.parent, web, Path('/etc/nekoserver-gateway'))
    check_caddy_can_reach(public, user)
    validate_caddy(caddy_settings)
    # Configuration validity is checked before replacing managed files or restarting our service.
    recovery_tools.mounts(config)
    verify_lan(config)
    for folder in public:
        ensure_directory(folder, 0o755)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chown(state, user.pw_uid, user.pw_gid, follow_symlinks=False)
    notes = set_aside(aside)
    for p, content in payloads.items():
        atomic_write(p, content, 0o750 if p.name == native_runtime.NAME else 0o644)
    selinux_policy.relabel([code / native_runtime.NAME, state])
    clean = {k: config[k] for k in ('data_mount', 'media_mount', 'storage')}
    clean['gateway'] = {k: config['gateway'][k] for k in ('lan_ip', 'lan_cidr')}
    atomic_json(Path('/etc/nekoserver-gateway/storage.json'), clean)
    record = {'sha256': hashes(payloads), 'uid': user.pw_uid, 'gid': user.pw_gid}
    atomic_json(ledger, record)
    atomic_json(LAN_RECORD, record)
    configure_cloud_origin(config, lan(config)[0], lan_ports(config).get('nextcloud', 8447))
    if 'jellyfin' in lan_ports(config):
        said = seerr_play_links(config, HTTPS + lan(config)[0] + ':' + str(lan_ports(config)['jellyfin']), 'lan')
        notes += [said] if said else []
    start_lan_gateway()
    report = {
        'format': 'neko-gateway-v1',
        'mode': 'lan',
        'portal': HTTPS + lan(config)[0] + ':' + str(lan_ports(config)['portal']) + '/',
        'services': selected(config),
        'status': 'configured',
        'client_acceptance': 'needs_setup',
        'reason': 'Trust the private LAN CA on each client, then verify login, uploads, streaming and forbidden-source access.',
    }
    atomic_json(data / LAN_REPORT, report)
    if adopted:
        notes.insert(0, adopted)
    if notes:
        report['notes'] = notes
    return left_out(left, had, config, report)


def canonical(value):
    if not isinstance(value, dict):
        raise RuntimeError(
            'Tailscale gave no answer setup can read about its addresses, so setup did not change them. Run setup again.'
        )
    funnel = value.get('AllowFunnel') or {}
    if not isinstance(funnel, dict) or any(type(v) is not bool for v in funnel.values()):
        raise RuntimeError(
            'Tailscale gave no answer setup can read about its public addresses (Funnel), so setup did not change any '
            'address. Run setup again.'
        )
    if (
        any(k not in ('TCP', 'Web', 'AllowFunnel', 'Foreground', 'Services', 'ETag') for k in value)
        or value.get('Foreground')
        or value.get('Services')
        or any(funnel.values())
    ):
        raise RuntimeError(
            'Tailscale on this server already has addresses of another kind (Funnel, a service, or one started in a '
            'terminal), which could open your apps to the internet. Setup leaves them as they are and this part of setup stops here. Look at them '
            'with  sudo tailscale serve status , switch them off, then run setup again.'
        )
    return {k: value.get(k) or {} for k in ('TCP', 'Web')}


DASHBOARD_PORT = 8448  # private dashboard over Tailscale; changes need its PIN (see serve.rs PUBLIC_PORT)

# Installed by the dashboard step; the phone is only sent to a dashboard that exists.
DASHBOARD_UNIT = SYSTEMD_UNITS / 'nekoserver-dashboard.service'


def dashboard_target(config):
    """The local dashboard for the Tailscale route, or None when turned off or not
    installed (a "remote access" setup without the dashboard step)."""
    opts = config.get('dashboard', {})
    if opts.get('remote', True) is not True or not DASHBOARD_UNIT.is_file():
        return None
    port = dashboard_port(config)
    return LOOPBACK + str(port) if port else None


def desired(host, apps, dashboard=None):
    ports = {str(APPS[a][2]): LOOPBACK + str(APPS[a][1]) for a in apps}
    if dashboard:
        ports[str(DASHBOARD_PORT)] = dashboard
    return {
        'TCP': {p: {'HTTPS': True} for p in ports},
        'Web': {host + ':' + p: {'Handlers': {'/': {'Proxy': target}}} for p, target in ports.items()},
    }


def serve_state():
    return canonical(json.loads(command(['tailscale', 'serve', 'status', '--json'])))


TAILNODE_NOT_READY = (
    'This server is not signed in to Tailscale yet, or MagicDNS is off in your Tailscale account, so your apps have no address '
    'there. Run  sudo bash install.sh  again: it helps you with both.'
)
# Where MagicDNS and HTTPS certificates are switched on for the Tailscale account.
DNS_PAGE = 'https://login.tailscale.com/admin/dns'
# Said when setup runs without anyone to answer (the dashboard's Run setup again, an
# upgrade) and they are off: tailscale serve would only wait for them to be switched on.
HTTPS_OFF = (
    'The secure addresses of your apps need MagicDNS and HTTPS certificates, and one of the two is off in your Tailscale '
    f'account. Open {DNS_PAGE} , turn on MagicDNS, scroll to "HTTPS Certificates" and choose "Enable HTTPS". Then run  '
    'sudo bash install.sh  again.'
)


def own_device(status):
    """The "Self" part of `tailscale status --json`, or {} when it is missing or not an
    object: Tailscale writes "Self": null while it is still starting or signed out."""
    own = status.get('Self') if isinstance(status, dict) else None
    return own if isinstance(own, dict) else {}


def tailnode():
    """This server's Tailscale name. An answer that is not what a signed-in Tailscale
    writes (not signed in, still starting, no MagicDNS name, not JSON) is the same
    RuntimeError, never a Python error: callers catch RuntimeError to wait and try again."""
    try:
        v = json.loads(command(['tailscale', 'status', '--json']))
    except ValueError:
        raise RuntimeError(TAILNODE_NOT_READY) from None
    name = own_device(v).get('DNSName')
    name = name.rstrip('.') if isinstance(name, str) else ''
    running = isinstance(v, dict) and v.get('BackendState') == 'Running'
    if not running or not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+\.ts\.net', name):
        raise RuntimeError(TAILNODE_NOT_READY)
    return name


def https_ready():
    """True when MagicDNS and HTTPS certificates are already on for this tailnet."""
    try:
        v = json.loads(command(['tailscale', 'status', '--json']))
        host = v.get('Self', {}).get('DNSName', '').rstrip('.')
        return bool(
            v.get('BackendState') == 'Running'
            and host
            and (v.get('CurrentTailnet') or {}).get('MagicDNSEnabled') is True
            and host in (v.get('CertDomains') or [])
        )
    except (RuntimeError, ValueError, AttributeError, TypeError):
        return False


# Tailscale fetches an address's HTTPS certificate (from Let's Encrypt) on the first
# connection to it, which can take a minute: setup tries for up to CERT_WAIT seconds, each
# connection for up to CERT_TRY, CERT_PAUSE apart. Routes in place and HTTPS switched on
# for the tailnet are not enough: without the certificate every address hangs at the TLS
# handshake and the phone shows a blank page (Let's Encrypt's weekly limit can cause this).
CERT_WAIT = 90
CERT_TRY = 15
CERT_PAUSE = 5
# tailscaled's log line when Let's Encrypt refuses another certificate for the same name.
RATE_LIMITED = re.compile(
    r'rateLimited: too many certificates \((\d+)\).*?retry after (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC'
)


def https_answers(name, port, address=None, timeout=CERT_TRY):
    """True when https://name:port/ answers HTTP over TLS with a certificate this PC trusts
    (the system's trust store, the name checked), whatever the HTTP status. It connects to
    this PC's Tailscale address when one is given, so its own DNS settings do not matter."""
    request = f'HEAD / HTTP/1.1\r\nHost: {name}:{port}\r\nConnection: close\r\n\r\n'
    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((address or name, int(port)), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=name) as tls,
        ):
            tls.sendall(request.encode())
            return tls.recv(64).startswith(b'HTTP/')
    except (OSError, ValueError):
        return False


def tailscale_status():
    """tailscale status --json as it is now, or {} when it cannot be read."""
    try:
        value = json.loads(command(['tailscale', 'status', '--json']))
    except (RuntimeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def tailscale_address(status):
    """This PC's Tailscale address (IPv4 first), or None."""
    listed = own_device(status).get('TailscaleIPs')
    found = [ip for ip in listed if isinstance(ip, str)] if isinstance(listed, list) else []
    return next((ip for ip in found if '.' in ip), found[0] if found else None)


def tailscale_log():
    """tailscaled's recent log lines (journalctl only reads), or '' when they cannot be read."""
    try:
        return command(['journalctl', '-u', host.service('tailscale'), '-n', '500', '--no-pager', '-o', 'cat'], 15)
    except RuntimeError:
        return ''


def rate_limit_why(name, log, now):
    """Let's Encrypt's weekly limit for this name with the time it ends, as tailscaled's
    log last gave it, while that time is still to come; '' otherwise."""
    retry = None
    for line in log.splitlines():
        if 'cert("' + name + '")' in line:
            found = RATE_LIMITED.search(line)
            retry = found.groups() if found else retry
    if not retry:
        return ''
    try:
        when = dt.datetime.strptime(retry[1], '%Y-%m-%d %H:%M:%S').replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return ''
    if when <= now:
        return ''
    return (
        f"Let's Encrypt gives a machine name at most {retry[0]} certificates a week; "
        f'it allows the next one after {retry[1]} UTC.'
    )


def certificate_why(name, status, log, now):
    """Why Tailscale has no certificate for this name, as far as it says so itself: Let's
    Encrypt's weekly limit with the time it ends, else Tailscale's own health message
    about it; '' when nothing says."""
    why = rate_limit_why(name, log, now)
    if why:
        return why
    for note in status.get('Health') or []:
        if isinstance(note, str) and re.search(r'certificate|\bTLS\b|\bACME\b', note, re.I):
            return 'Tailscale says: ' + ' '.join(note.split()).rstrip('.') + '.'
    return ''


CERT_SOON = 'The first one can take a few minutes.'


def no_certificate_yet(name, status, log, now):
    """Why the HTTPS addresses do not open yet, with its kind (known_fixes.KnownReason): Let's
    Encrypt's weekly limit when its time is still to come, else a certificate still to come."""
    first = f'Tailscale has not got the HTTPS certificate for {name} yet, so the app addresses do not open on the phone'
    why = certificate_why(name, status, log, now)
    kind = known_fixes.RATE_LIMITED if rate_limit_why(name, log, now) else 'tailscale_certificate'
    words = filled(
        '{first}. {why} Run  sudo bash install.sh  again later: it checks again.', first=first, why=why or CERT_SOON
    )
    return known_fixes.KnownReason(words, kind, first)


def https_problem(links, wait=CERT_WAIT, sleep=time.sleep, clock=time.monotonic, probe=https_answers, now=None):
    """None when the private HTTPS addresses really answer, with a trusted certificate (one
    is tried: the dashboard's, else the first app's; again for up to `wait` seconds), else
    a reason a person can act on. Setup and the acceptance check both use this one."""
    parts = [urlsplit(url) for url in links.values()]
    if not parts:
        return None
    name = parts[0].hostname
    ports = sorted({p.port for p in parts}, key=lambda p: (p != DASHBOARD_PORT, p))
    address = tailscale_address(tailscale_status())
    deadline = clock() + wait
    while not probe(name, ports[0], address):
        if clock() >= deadline:
            return no_certificate_yet(
                name, tailscale_status(), tailscale_log(), now or dt.datetime.now(dt.timezone.utc)
            )
        sleep(CERT_PAUSE)
    return None


def tailnet_links(host, routes):
    """The addresses of these Tailscale routes, as the report lists them."""
    return {port: HTTPS + host + ':' + port + '/' for port in routes['TCP']}


def tailnet_routes(config, host):
    """The private Tailscale routes this server should have: the selected apps plus the
    dashboard (changes on it need its PIN). Installation and the acceptance check both use this one."""
    return desired(host, selected(config), dashboard_target(config))


def tailnet_ports():
    """Every Tailscale port NekoServer may use: one per app and the dashboard's."""
    return {str(v[2]) for v in APPS.values()} | {str(DASHBOARD_PORT)}


def valid_owned(owned):
    """The routes in the ownership journal have the shape NekoServer writes: HTTPS on its
    own ports, each to a service on this PC. The host name and the local port are not
    compared: the server may have been renamed, the dashboard moved to another port."""
    if (
        not isinstance(owned, dict)
        or set(owned) != {'TCP', 'Web'}
        or not all(isinstance(owned[k], dict) for k in owned)
    ):
        return False
    if not set(owned['TCP']) <= tailnet_ports() or any(v != {'HTTPS': True} for v in owned['TCP'].values()):
        return False
    for key, value in owned['Web'].items():
        proxy = value.get('Handlers', {}).get('/', {}).get('Proxy') if isinstance(value, dict) else None
        if key.rpartition(':')[2] not in owned['TCP'] or not isinstance(proxy, str) or not proxy.startswith(LOOPBACK):
            return False
    return True


def handlers(web, port):
    """The handlers of every host name on this Serve port."""
    return [value for key, value in web.items() if key.rpartition(':')[2] == port]


def https(port):
    """tailscale serve's --https= argument for a port: a number from 1 to 65535 (it comes
    from Tailscale's own state and the journal, so it is checked before it is used)."""
    number = int(port)
    if not 0 < number < 65536:
        raise ValueError('Not a Tailscale port: ' + str(port))
    return '--https=' + str(number)


def ours(state, owned):
    """The Serve ports still exactly as NekoServer set them (its journal), whatever host
    name they were set under. Any other port, or one changed since, is someone else's."""
    mine = set()
    for port, value in state['TCP'].items():
        recorded = handlers(owned.get('Web', {}), port)
        found = handlers(state['Web'], port)
        if owned.get('TCP', {}).get(port) == value and recorded and found and all(h == recorded[0] for h in found):
            mine.add(port)
    return mine


def only(state, ports):
    """The part of a Serve state on these ports."""
    return {
        'TCP': {p: v for p, v in state['TCP'].items() if p in ports},
        'Web': {k: v for k, v in state['Web'].items() if k.rpartition(':')[2] in ports},
    }


def here(state, ports, host):
    """The part of a Serve state on these ports under this server's current name. Routes
    set under its old name stay in Tailscale's state after a rename, and tailscale serve
    can neither change nor remove them any more (it looks under the current name only);
    nothing reaches them, as the old name is no longer this server's."""
    part = only(state, ports)
    return {'TCP': part['TCP'], 'Web': {k: v for k, v in part['Web'].items() if k.rpartition(':')[0] == host}}


def route_off(port):
    """tailscale serve's route on this port switched off. One that is not there under the
    current name (set under an old name) is off already: "handler does not exist"."""
    try:
        command(['tailscale', 'serve', '--bg', https(port), 'off'])
    except CommandFailed as exc:
        if 'handler does not exist' not in exc.stderr:
            raise


def set_tailnet_routes(state, mine, target, host):
    """Tailscale's routes made as `target` says, from how they are (`state`): NekoServer's
    own routes (`mine`) that are no longer wanted go first, then each one not yet as wanted."""
    for port in sorted(mine):
        # Ours but no longer wanted, or set differently: off first.
        if port not in target['TCP'] or here(state, {port}, host) != only(target, {port}):
            route_off(port)
    for port in target['TCP']:
        if here(state, {port}, host) == only(target, {port}):
            continue
        command(
            ['tailscale', 'serve', '--bg', https(port), target['Web'][host + ':' + port]['Handlers']['/']['Proxy']],
            45,
        )


# Tailscale ports NekoServer needs that already carry a route of the person's own.
PORT_TAKEN = {
    'one': (
        'You already use Tailscale port {ports} for an address of your own, and NekoServer needs that port, so this part of setup stops '
        'here. Free it with  {command} , set your address up on another port, then run  sudo bash install.sh  again.'
    ),
    'other': (
        'You already use Tailscale ports {ports} for addresses of your own, and NekoServer needs those ports, so this part of setup stops '
        'here. Free each one (the first with  {command} ), set your addresses up on other ports, then run  sudo bash '
        'install.sh  again.'
    ),
}


def _apply_tailnet(config):
    recovery_tools.require_root()
    recovery_tools.mounts(config)
    left = readiness(config)
    host = tailnode()
    board = dashboard_target(config)
    state = serve_state()
    ledger = safe_path(Path(config['data_mount']) / 'gateway/tailnet-owned.json')
    saved = health.read_json(ledger)
    owned = saved.get('owned', {'TCP': {}, 'Web': {}})
    if ledger.exists() and (
        saved.get('format') != 'neko-tailnet-owned-v1'
        or saved.get('status') not in ('pending', 'configured')
        or not valid_owned(owned)
    ):
        raise RuntimeError(
            f"NekoServer's note of the Tailscale addresses it made, {ledger}, is damaged, so setup cannot tell its addresses "
            'from yours and this part of setup stops here. If you made no Tailscale address yourself, delete that file, then run setup again.'
        )
    # NekoServer's routes are recognised by port and handler, so a renamed server, a
    # dashboard on another port or a route of your own on another port changes nothing.
    # A route exactly as NekoServer sets it now (the same port, to the same app on this
    # PC) is its own too: its journal is on the app SSD, which a replaced SSD loses.
    # Taking such a route over changes nothing in it.
    mine = ours(state, owned) | ours(state, tailnet_routes(config, host))
    had = {app for app in APPS if str(APPS[app][2]) in mine}
    config = with_addresses(config, left, had)
    apps = selected(config)
    target = tailnet_routes(config, host)
    theirs = set(state['TCP']) - mine
    needed = sorted(theirs & set(target['TCP']))
    if needed:
        raise RuntimeError(
            counted(
                len(needed),
                PORT_TAKEN,
                ports=listing(needed),
                command=technical(f'sudo tailscale serve --https={needed[0]} off'),
            )
        )
    configure_cloud_origin(config, host, 8447)
    # Journal ownership before requests; interrupted/partly completed configuration remains identifiable.
    union = {k: {**only(owned, mine)[k], **target[k]} for k in ('TCP', 'Web')}
    atomic_json(ledger, {'format': 'neko-tailnet-owned-v1', 'host': host, 'owned': union, 'status': 'pending'})
    try:
        set_tailnet_routes(state, mine, target, host)
        if here(serve_state(), set(target['TCP']), host) != target:
            raise RuntimeError('Tailscale did not set the addresses up as setup asked.')
    except (RuntimeError, ValueError, TypeError) as exc:
        # Fail closed for our routes (only those) when they are still recognisable.
        for port in sorted(ours(serve_state(), union)):
            route_off(port)
        raise RuntimeError(
            f'The secure addresses of your apps are not set up, and setup switched them all off. Run setup again. {exc}'
        ) from None
    atomic_json(ledger, {'format': 'neko-tailnet-owned-v1', 'host': host, 'owned': target, 'status': 'configured'})
    result = {
        'format': 'neko-gateway-v1',
        'mode': 'tailnet',
        'status': 'configured',
        'client_acceptance': 'needs_setup',
        'services': apps,
        'links': {
            **{a: HTTPS + host + ':' + str(APPS[a][2]) + '/' for a in apps},
            **({'dashboard': HTTPS + host + ':' + str(DASHBOARD_PORT) + '/'} if board else {}),
        },
        'reason': 'Restrict tailnet policy to intended users/devices and verify each application login and streaming/upload from a client.',
    }
    atomic_json(Path(config['data_mount']) / TAILNET_REPORT, result)
    said = (
        seerr_play_links(config, HTTPS + host + ':' + str(APPS['jellyfin'][2]), 'tailnet')
        if 'jellyfin' in apps
        else None
    )
    if said:
        result['notes'] = [said]
    return left_out(left, had, config, result)


def refresh_dashboard_route(config, log):
    """The dashboard moved to another port (or was switched off for remote use) after the
    Tailscale addresses were set up: only its route is brought up to date, when it is
    still NekoServer's. True when it changed."""
    ledger = safe_path(Path(config['data_mount']) / 'gateway/tailnet-owned.json')
    saved = health.read_json(ledger)
    owned = saved.get('owned')
    if saved.get('format') != 'neko-tailnet-owned-v1' or saved.get('status') != 'configured' or not valid_owned(owned):
        return False
    port = str(DASHBOARD_PORT)
    host = tailnode()
    state = serve_state()
    board = dashboard_target(config)
    if port not in owned['TCP'] or port not in ours(state, owned):
        return False
    if handlers(here(state, {port}, host)['Web'], port) == [{'Handlers': {'/': {'Proxy': board}}}]:
        return False
    route_off(port)
    if board:
        command(['tailscale', 'serve', '--bg', https(port), board], 45)
    kept = only(owned, set(owned['TCP']) - {port})
    mine = desired(host, [], board) if board else {'TCP': {}, 'Web': {}}
    atomic_json(ledger, {**saved, 'host': host, 'owned': {k: {**kept[k], **mine[k]} for k in ('TCP', 'Web')}})
    if board:
        log(filled('Dashboard: its Tailscale address works with its new port ({address}).', address=technical(board)))
    else:
        log('Dashboard: its Tailscale address is off, because opening it from other devices is switched off.')
    return True


def forget_app_routes(config, log):
    """The last app with a Tailscale address was switched off: every app's route NekoServer
    made is switched off, so no address leads to an app that is gone. The dashboard's own
    route stays (the person may be on it now), and so does every route of theirs. True when
    a route was taken away."""
    ledger = safe_path(Path(config['data_mount']) / 'gateway/tailnet-owned.json')
    saved = health.read_json(ledger)
    owned = saved.get('owned')
    if saved.get('format') != 'neko-tailnet-owned-v1' or not valid_owned(owned):
        return False
    dashboard = {str(DASHBOARD_PORT)}
    if set(owned['TCP']) <= dashboard:
        return False
    with recovery_tools.lock(config):
        for port in sorted(ours(serve_state(), owned) - dashboard):
            route_off(port)
        atomic_json(ledger, {**saved, 'owned': only(owned, dashboard)})
        forget_app_links(Path(config['data_mount']) / TAILNET_REPORT)
    log('The Tailscale addresses of your apps are off, because no app is left that has one.')
    return True


def forget_app_links(path):
    """The Tailscale report left with the dashboard's address alone."""
    report = health.read_json(path)
    links = report.get('links')
    if not isinstance(links, dict):
        return
    kept = {name: url for name, url in links.items() if name == 'dashboard'}
    atomic_json(path, {**report, 'services': [], 'links': kept})


def apply_lan(config):
    recovery_tools.require_root()
    recovery_tools.mounts(config)
    with recovery_tools.lock(config):
        return _apply_lan(config)


def apply_tailnet(config):
    recovery_tools.require_root()
    recovery_tools.mounts(config)
    with recovery_tools.lock(config):
        return _apply_tailnet(config)


def home_address(host):
    """`host` is an address on a home network (a private IPv4 address, not this PC's own)."""
    import ipaddress

    try:
        address = ipaddress.ip_address(host)
    except (ValueError, TypeError):
        return False
    return address.version == 4 and address.is_private and not address.is_loopback


def configure_cloud_origin(config, host, port):
    """Make Nextcloud answer on this gateway host without breaking any other gateway.

    Each gateway (LAN, tailnet) only adds its host to trusted_domains. Caddy passes
    the client's Host header through, and says it used https (X-Forwarded-Proto), so
    Nextcloud builds links for whichever address and protocol the client used. A single overwritehost would force every client onto
    one address, so it is never set here, and a value an earlier release set for a
    gateway is removed. The proxy hop is trusted so client addresses are preserved.
    """
    if 'nextcloud' not in selected(config):
        return
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', host):
        raise RuntimeError(
            f'"{host}" is not an address Nextcloud can answer on, so Nextcloud got no address. Run setup again.'
        )
    from neko_common import compose_image_override

    folder = Path(config['data_mount']) / 'compose/nextcloud'
    compose = [
        'docker',
        '--host',
        'unix:///var/run/docker.sock',
        'compose',
        '-p',
        'neko-nextcloud',
        '-f',
        str(folder / 'compose.yaml'),
        '--env-file',
        str(folder / '.env'),
        *compose_image_override(folder / 'compose.yaml'),
    ]
    base = compose + ['exec', '-T', '--user', 'www-data', 'nextcloud', 'php', 'occ']

    def get(key):
        return occ_value(base, key)

    values, free = listed(get('trusted_domains'))
    if values is None:
        raise RuntimeError(
            'Nextcloud gave no answer setup can read about the addresses it trusts, so setup did not add one. Check that '
            'Nextcloud runs, then run setup again.'
        )
    if host not in values:
        command(base + [OCC_SET, 'trusted_domains', str(free), '--value=' + host])
    # Both gateways tell Nextcloud the client used https (X-Forwarded-Proto, from a
    # trusted proxy), so it builds https links for them and plain ones on this PC itself
    # (http://127.0.0.1:8088). A forced protocol (set by older releases) would send this
    # PC's own browser to https on that port, which fails: it is removed.
    if get('overwriteprotocol') == 'https':
        command(base + [OCC_DELETE, 'overwriteprotocol'])
    previous = get('overwritehost')
    if isinstance(previous, str) and previous.endswith(':' + str(port)):
        command(base + [OCC_DELETE, 'overwritehost'])
    # The address Nextcloud's background jobs put in links: the first gateway's, kept
    # while it is still one of its gateway addresses (whatever that gateway's port).
    cli = get('overwrite.cli.url')
    known = urlsplit(cli).hostname if isinstance(cli, str) and cli.startswith(HTTPS) else None
    # An earlier home address of this server (it moved to another home network): the old
    # address stays a trusted host, so without this the links of background jobs would
    # name it for good. The home gateway's new address takes its place.
    moved = home_address(known) and home_address(host) and known != host
    if known not in [*values, host] or known in ('localhost', '127.0.0.1') or moved:
        command(base + [OCC_SET, 'overwrite.cli.url', '--value=https://' + host + ':' + str(port)])
    trust_gateway_proxies(base, get('trusted_proxies'), cloud_proxies(compose))


# A Jellyfin address Seerr's "External URL" holds that a gateway put there: a Tailscale
# one, or a home one (any private address: the server's may have changed since).
TAILNET_JELLYFIN = re.compile(r'https://[A-Za-z0-9.-]+\.ts\.net:' + str(APPS['jellyfin'][2]))
HOME_JELLYFIN = re.compile(r'https://(\d+\.\d+\.\d+\.\d+):\d+')


def seerr_play_links(config, url, kind, client=None):
    """Seerr's "Play on Jellyfin" buttons (and its push alerts' links) lead to Seerr's
    Jellyfin "External URL"; left empty, they lead to the address Seerr itself uses,
    http://jellyfin:8096 inside Docker, which no phone can open (Seerr's Media.ts). Set
    to this gateway's Jellyfin address: the Tailscale one, which phones use, over a home
    one; a home one only while there is none (or the home address changed). An address
    someone typed there is kept. Returns a note when it could not be set, else None."""
    import media_libraries

    if not (installed(config, 'seerr') and 'jellyfin' in selected(config)):
        return None
    try:
        if client is None:
            client = media_libraries.Client('seerr')
            client.headers['X-Api-Key'] = media_libraries.seerr_key(config['data_mount'])
        current = client.call('/settings/jellyfin')
    except RuntimeError:  # SetupRequired included
        return None  # Seerr not set up yet: its Jellyfin link is made later, by account setup
    if not isinstance(current, dict) or not current.get('serverId'):
        return None  # not linked to Jellyfin yet
    now = current.get('externalHostname') or ''
    home = HOME_JELLYFIN.fullmatch(now)
    ours = not now or TAILNET_JELLYFIN.fullmatch(now) or (home and ipaddress.ip_address(home[1]).is_private)
    if now == url or not ours or (kind == 'lan' and TAILNET_JELLYFIN.fullmatch(now)):
        return None
    try:
        client.call('/settings/jellyfin', 'POST', {'externalHostname': url})
    except RuntimeError as exc:
        return (
            f'Seerr: setup could not set the address its "Play on Jellyfin" buttons open. In Seerr, open Settings, Jellyfin, '
            f'and type {url} under "External URL". The error: {exc}'
        )
    return None


NOT_READ = (
    "Setup could not read Nextcloud's setting {key}, so it did not change that setting. Check that Nextcloud runs, then run "
    'setup again. {why}'
)


def occ_value(base, key):
    """A Nextcloud setting as occ shows it, or None when it is not set: occ exits 1 with
    nothing printed. Anything else (a timeout, another exit code even with nothing said,
    such as 137 for a killed process, an error occ explains, output that is not JSON, such
    as a PHP warning before it) raises: a setting that could not be read is never taken
    for an empty one, which would overwrite the trusted domains' first entry."""
    try:
        return json.loads(command(base + [OCC_GET, key, '--output=json'], timeout=60))
    except CommandFailed as exc:
        if exc.code == 1 and not exc.stdout.strip() and not exc.stderr.strip():
            return None
        raise RuntimeError(filled(NOT_READ, key=technical(key), why=str(exc))) from None
    except RuntimeError as exc:
        raise RuntimeError(filled(NOT_READ, key=technical(key), why=str(exc))) from None
    except ValueError:
        raise RuntimeError(filled(NOT_READ, key=technical(key), why='occ gave no answer setup can read.')) from None


def trust_gateway_proxies(base, saved, wanted):
    """The gateway's proxies added to Nextcloud's trusted_proxies after the person's own
    (another reverse proxy of theirs, say), never over them."""
    proxies, free = listed(saved)
    proxies = proxies or []
    for proxy in wanted:
        if proxy not in proxies:
            command(base + [OCC_SET, 'trusted_proxies', str(free), '--value=' + proxy])
            proxies.append(proxy)
            free += 1


def listed(value):
    """A Nextcloud list setting as occ shows it: (its values, the next free position), or
    (None, 0) when it is not one. occ shows a list whose positions have a gap (one taken
    out in the middle) as an object of position: value; unset, as nothing."""
    if value is None:
        return [], 0
    if isinstance(value, list):
        return list(value), len(value)
    if isinstance(value, dict) and all(str(k).isdecimal() for k in value):
        return list(value.values()), max((int(k) for k in value), default=-1) + 1
    return None, 0


# Docker's own default range for the networks it makes (172.17.0.0/16 to 172.31.0.0/16).
# Trusted as a whole, so a Nextcloud network made again later (with another number)
# still trusts the hop. 192.168.0.0/16, Docker's other default range, is not trusted as a
# whole: it is the usual home network range too.
DOCKER_RANGE = '172.16.0.0/12'


def cloud_proxies(compose):
    """The addresses that relay the gateway's connections to Nextcloud (Docker's network
    gateway): Docker's default range, plus a gateway outside it (192.168.x.1 once Docker has
    used up its 172 networks) by itself. With only the one gateway trusted, Nextcloud's
    network made again with another number (taken down and up) would no longer trust the
    hop and would make http links behind the https gateways, which breaks signing in."""
    ids = command(compose + ['ps', '-q', 'nextcloud']).split()
    if len(ids) != 1:
        raise RuntimeError(
            'Nextcloud is not running, so setup could not set its address. Check it with  sudo docker ps -a , then run setup again.'
        )
    try:
        info = json.loads(command(['docker', '--host', 'unix:///var/run/docker.sock', 'inspect', ids[0]]))[0]
    except (ValueError, IndexError, KeyError):
        raise RuntimeError(
            'Docker gave no answer setup can read about the network of Nextcloud, so its address is not set. Run setup again.'
        ) from None
    out = []
    for network in (info.get('NetworkSettings', {}).get('Networks') or {}).values():
        try:
            gateway = ipaddress.ip_address(network.get('Gateway', ''))
        except ValueError:
            continue
        if gateway.is_private and str(gateway) not in out:
            out.append(str(gateway))
    if not out:
        raise RuntimeError('Nextcloud has no Docker network of its own, so its address is not set. Run setup again.')
    docker = ipaddress.ip_network(DOCKER_RANGE)
    return [DOCKER_RANGE, *(g for g in out if ipaddress.ip_address(g) not in docker)]
