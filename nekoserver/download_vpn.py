#!/usr/bin/env python3
"""Downloads through a VPN (DOWNLOAD-VPN.md).

Off unless switched on: on setup's first page ("Downloads through a VPN", offered with the
download apps), or on the dashboard's Apps page. Switched on, qBittorrent runs inside the
network of gluetun, a VPN container beside it in qBittorrent's own Compose project
(compose/gluetun.yaml, put there by modules/media.py): all of qBittorrent's traffic goes
through the VPN, and while the VPN is down gluetun's firewall lets none of it out (the
kill switch). Prowlarr's searches go through gluetun's HTTP proxy (Prowlarr's own proxy
setting, set here). Jellyfin, Immich, Nextcloud, Seerr, Sonarr, Radarr, Lidarr and the
dashboard are left as they are.

Any provider's standard WireGuard (.conf) or OpenVPN (.ovpn) file works. It is checked and
kept by the runtime (download_vpn.rs, `nekoserver-runtime download-vpn`, the same rules
as the dashboard's), root-only, in the app SSD's secrets; never in my-config.json.

Where it stands: "download_vpn" under "media" in the settings is setup's answer; the
dashboard's switch (choice.json beside the file) wins over it, as the release channel's
does, until the first page is answered again.

`download_vpn.py apply --config <settings>`: run by nekoserver-download-vpn.service once
the dashboard changed something: qBittorrent's Compose project set up again with or
without the VPN, Prowlarr's proxy set or taken away, and what was done written down
(reports/download-vpn.json) for the dashboard.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from bring_back_journal import BACK, VPN_NEEDED, Journal
from neko_common import (
    SETUP_LOCK,
    SHARED,
    app_port,
    atomic_json,
    checked_settings,
    default_settings,
    held_lock_reason,
    local_opener,
    media_group,
    media_services,
    read_settings,
    safe_path,
    with_stop,
)
from translatable import filled, technical

FACTS = SHARED['download_vpn']
SECTION, KEY = 'media', 'download_vpn'
# The VPN file's name in the secrets, by kind (modules/media.py binds it for gluetun).
KINDS = {'wireguard': FACTS['wireguard'], 'openvpn': FACTS['openvpn']}
PROXY_PORT = FACTS['proxy_port']
# Prowlarr reaches gluetun by its service name on the apps' network.
PROXY_HOST = 'gluetun'
# What Prowlarr asks without the proxy: the apps it talks to on this server (by their
# names on the apps' network), and this PC itself.
PROXY_BYPASS = 'localhost,127.0.0.1,byparr,sonarr,radarr,lidarr,qbittorrent'


def folder(data):
    return safe_path(Path(data) / FACTS['folder'])


def kept(data):
    """The kind of VPN file kept ('wireguard' or 'openvpn'), or None. Both kinds are there
    only while the newer one waits to be set up (download_vpn.rs keep): it is the one."""
    paths = [(folder(data) / name, kind) for kind, name in KINDS.items()]
    found = [(path.stat().st_mtime_ns, kind) for path, kind in paths if path.is_file() and not path.is_symlink()]
    return max(found)[1] if found else None


def has_login(data):
    """An OpenVPN login is kept beside the file."""
    return all((folder(data) / FACTS[key]).is_file() for key in ('user', 'password'))


def dashboard_choice(data):
    """The dashboard's switch (True or False), or None when it was never used."""
    try:
        value = json.loads((folder(data) / FACTS['choice']).read_text(encoding='utf-8'))
    except (OSError, ValueError, RuntimeError):
        return None
    on = value.get('on') if isinstance(value, dict) else None
    return on if isinstance(on, bool) else None


def setting(config):
    """Setup's answer: "download_vpn" under "media" (off unless true)."""
    section = config.get(SECTION)
    return isinstance(section, dict) and section.get(KEY) is True


def can_use(config):
    """There is something to download with: the download apps are on and qBittorrent is one
    of them, so the VPN can be switched on (in setup or on the dashboard)."""
    return bool(media_group(config, 'downloads')) and 'qbittorrent' in media_services(config)


def wanted(config, data=None):
    """Downloads through a VPN is switched on (the dashboard's switch first), and there is
    something to download with (can_use)."""
    if not can_use(config):
        return False
    choice = dashboard_choice(data) if data is not None else None
    return choice if choice is not None else setting(config)


def held(config):
    """qBittorrent is held back: its settings and downloads came back from an old server that
    downloaded through a VPN, and the VPN's file did not. Until a file is kept here, or the VPN is
    switched off on purpose, it would go on with the old downloads from the home address."""
    data = config['data_mount']
    journal = Journal(config)
    return (
        bool(journal.fact(VPN_NEEDED))
        and journal.state('qbittorrent') == BACK
        and kept(data) is None
        and dashboard_choice(data) is not False
    )


def forget_dashboard_choice(config):
    """The first page answered again: setup's answer counts from now on, so the dashboard's
    switch is taken away (when the app SSD is there to hold one)."""
    try:
        if dashboard_choice(config['data_mount']) is False and Journal(config).fact(VPN_NEEDED):
            Journal(config).note(**{VPN_NEEDED: False})  # switched off on purpose: never held back again
        (folder(config['data_mount']) / FACTS['choice']).unlink(missing_ok=True)
    except (OSError, KeyError, RuntimeError, TypeError):
        pass


def choose(data, on):
    """The switch kept as the dashboard keeps it (download_vpn.rs choose)."""
    target = folder(data)
    for made in (target.parent, target):  # the SSD's secrets, root's only, as the runtime makes them
        made.mkdir(mode=0o700, exist_ok=True)
    atomic_json(target / FACTS['choice'], {'format': 'neko-download-vpn-choice-v1', 'on': on, 'chosen_at': time.time()})


# ---- setup's question --------------------------------------------------------------------


def keep_file(config, path, login=None, ask_runtime=None):
    """The VPN file at `path` (and its login: (user, password)) checked and kept by the
    runtime, with the dashboard's own rules: (kind, None) or (None, why it was refused)."""
    import native_runtime

    project = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='neko-vpn-') as work:
        settings = Path(work) / 'settings.json'
        settings.write_text(json.dumps(native_runtime.storage_config(config)))
        args = ['download-vpn', '--config', str(settings), '--file', str(path)]
        if login is not None:
            both = Path(work) / 'login'
            both.touch(mode=0o600)
            both.write_text(f'{login[0]}\n{login[1]}\n')
            args += ['--login', str(both)]
        code, said = (ask_runtime or native_runtime.ask_runtime)(project, config, args)
    if code != 0:
        return None, native_runtime.reason_of(said, 'The file could not be saved.')
    return said.strip().splitlines()[-1], None


def needs_login(path):
    """The OpenVPN file asks for a username and password (auth-user-pass)."""
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return False
    return any(line.split()[:1] == ['auth-user-pass'] for line in lines)


def ask_login(path, ask):
    """The OpenVPN login the file at path needs, asked for, or None when it needs none."""
    if not needs_login(path):
        return None
    return ((ask('vpn_user') or '').strip(), ask('vpn_password', secret=True) or '')


# Said once a VPN file is saved, by its kind.
FILE_SAVED = {
    'wireguard': 'Downloads through a VPN: your WireGuard file is saved.',
    'openvpn': 'Downloads through a VPN: your OpenVPN file is saved.',
}


def offer_file(config, log, keep, path, login):
    """Keeps the file at path when it is a usable VPN file, and returns its kind, or None when it is not taken."""
    kind, why = keep(config, path, login)
    if kind:
        log(FILE_SAVED[kind] if kind in FILE_SAVED else FILE_SAVED['openvpn'])
        return kind
    log(filled('Downloads through a VPN: that file was not used. {why}', why=why))
    return None


def ask_for_file(config, log, ask=None, keep=None, variant='new'):
    """Asked during setup's media step while the VPN is on and no file is kept yet: the
    file's place (and an OpenVPN login), until one is kept or the question is skipped.
    Returns the kind kept, or None (skipped). `variant`: the question's words (questions.py)."""
    import getpass

    import questions

    ask = ask or (lambda key, secret=False: questions.ask(key, getpass.getpass if secret else input, variant=variant))
    keep = keep or keep_file
    while True:
        try:
            answer = (ask('vpn_file') or '').strip()
            if not answer:
                return None
            path = Path(answer).expanduser()
            if not path.is_file():
                log(
                    filled(
                        'Downloads through a VPN: there is no file at {path}. Type where the file you downloaded is.',
                        path=technical(str(path)),
                    )
                )
                continue
            login = ask_login(path, ask)
        except EOFError:
            return None
        kind = offer_file(config, log, keep, path, login)
        if kind:
            return kind


def for_setup(config, log, interactive=None, asked=None):
    """The VPN for setup's media step: the kind of file qBittorrent's project is set up
    with, or None (off). Switched on without a file, the file is asked for at a terminal;
    left without one, the VPN is switched off (the dashboard's switch says so too) rather
    than left waiting with qBittorrent stopped."""
    data = config['data_mount']
    if held(config):
        return for_old_downloads(config, log, interactive, asked)
    if not wanted(config, data):
        return None
    have = kept(data)
    if have is None and (sys.stdin.isatty() if interactive is None else interactive):
        have = (asked or ask_for_file)(config, log)
    if have is None:
        choose(data, False)
        log(
            'Downloads through a VPN: off, because no VPN file was given. qBittorrent downloads from your home address. To '
            "switch it on, add the file on the dashboard's Apps page, on the card Downloads through a VPN."
        )
        return None
    return have


HELD_SAID = (
    'qBittorrent is stopped. Your old server downloaded through a VPN, and its VPN file is not on this server. Add the '
    'file here, and qBittorrent starts again. To download without the VPN, switch the VPN off.'
)


def for_old_downloads(config, log, interactive=None, asked=None):
    """for_setup for a qBittorrent that is held back: its VPN file asked for, else whether to
    download without the VPN from now on. Left without either answer, it stays stopped."""
    import questions

    if sys.stdin.isatty() if interactive is None else interactive:
        have = (asked or (lambda config, log: ask_for_file(config, log, variant='back')))(config, log)
        if have:
            choose(config['data_mount'], True)
            return have
        if questions.yes_no('vpn_go_without'):
            choose(config['data_mount'], False)
            log('Downloads through a VPN: off, as you chose. qBittorrent downloads from your home address.')
            return None
    log('Downloads through a VPN: ' + HELD_SAID)
    return None


# ---- Prowlarr's proxy ---------------------------------------------------------------------


def prowlarr_key(data):
    import p2p_stream

    return p2p_stream.prowlarr_key(data)


def host_settings(key, method='GET', body=None, opener=None):
    """Prowlarr's General settings (its API's config/host), read or saved whole."""
    url = f'http://127.0.0.1:{app_port("prowlarr")}/api/v1/config/host'
    if method == 'PUT':
        url += f'/{body["id"]}'
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={'X-Api-Key': key, 'Content-Type': 'application/json', 'Accept': 'application/json'},
    )
    with (opener or local_opener(seconds=30)).open(request, timeout=30) as response:
        return json.loads(response.read(1_000_000) or b'{}')


def ours(current):
    """Prowlarr's proxy is the one NekoServer sets: gluetun's."""
    return current.get('proxyHostname') == PROXY_HOST and current.get('proxyPort') == PROXY_PORT


def proxy_settings(current, on):
    """Prowlarr's settings with the VPN's proxy put in (`on`), or taken out again; None when
    nothing is to change (a proxy of your own is never replaced or taken away)."""
    if on:
        if current.get('proxyEnabled') and not ours(current):
            return None
        wanted_values = {
            'proxyEnabled': True,
            'proxyType': 'http',
            'proxyHostname': PROXY_HOST,
            'proxyPort': PROXY_PORT,
            'proxyUsername': '',
            'proxyPassword': '',
            'proxyBypassFilter': PROXY_BYPASS,
            'proxyBypassLocalAddresses': True,
        }
    else:
        if not ours(current):
            return None
        wanted_values = {'proxyEnabled': False, 'proxyHostname': '', 'proxyBypassFilter': ''}
    if all(current.get(k) == v for k, v in wanted_values.items()):
        return None
    return {**current, **wanted_values}


# Said when Prowlarr's proxy could not be changed: the report marks it as not applied, so
# the card offers Try again and an alert says so (download_vpn.rs reading).
PROWLARR_LATER = (
    'NekoServer could not change Prowlarr now, because it does not answer. Once it runs, press Retry on the card Downloads '
    'through a VPN.'
)


PROWLARR_LATER_OFF = PROWLARR_LATER + ' Until then its searches fail, because they still go to the VPN, which is off.'


class ProxySaid(str):
    """What prowlarr_proxy says, and whether it says Prowlarr's proxy waits for Try again
    (`prowlarr_pending`): the card's report keeps that fact apart from the words."""

    def __new__(cls, words, prowlarr_pending=False):
        said = super().__new__(cls, words)
        said.prowlarr_pending = prowlarr_pending
        return said


def prowlarr_waits(said):
    """Whether `said` (prowlarr_proxy's answer) says Prowlarr's proxy waits for Try again."""
    return getattr(said, 'prowlarr_pending', False) is True


# Seconds Prowlarr is given to answer: setup and the weekly updates have often only just
# started it again, and a Prowlarr still starting is no reason to say it was not changed.
PROWLARR_WAIT = 180


def prowlarr_proxy(config, on, log=print, opener=None):
    """Prowlarr's searches sent through the VPN's proxy (on) or not (off). Returns what
    to say about it; nothing is raised: downloads go through the VPN either way."""
    if 'prowlarr' not in media_services(config):
        return ''
    if held(config):
        return HELD_SAID  # its searches wait for the VPN as well, as the old server sent them there
    key = prowlarr_key(config['data_mount'])
    if not key:
        # With the VPN off there is nothing to take away from a Prowlarr not set up yet.
        return 'Prowlarr is not set up yet. Its searches go through the VPN once setup has connected it.' if on else ''
    try:
        current = prowlarr_host_settings(key, opener)
        changed = proxy_settings(current, on)
        if changed is None:
            if on and current.get('proxyEnabled') and not ours(current):
                return (
                    'Prowlarr has a proxy of your own, so NekoServer left it as it is. Its searches do not use the VPN.'
                )
            return ''
        host_settings(key, 'PUT', changed, opener=opener)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return proxy_not_changed(config, on, exc, log)
    log(
        'Prowlarr: its searches go through the download VPN.' if on else 'Prowlarr: its searches no longer use the VPN.'
    )
    return ''


def prowlarr_host_settings(key, opener=None):
    """Prowlarr's host settings, asked again every five seconds for up to PROWLARR_WAIT
    seconds while it does not answer; the last OSError is raised."""
    deadline = time.monotonic() + PROWLARR_WAIT
    while True:
        try:
            return host_settings(key, opener=opener)
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(5)


# Prowlarr's proxy that could not be changed, by what was wanted.
PROXY_NOT_SET = 'Prowlarr: its searches could not be sent through the VPN. The error: {why}'
PROXY_NOT_REMOVED = 'Prowlarr: its searches could not be taken off the VPN. The error: {why}'


def proxy_not_changed(config, on, exc, log):
    """Prowlarr's proxy could not be changed (`exc`): logged, and what to say about it."""
    log(filled(PROXY_NOT_SET if on else PROXY_NOT_REMOVED, why=str(exc)))
    # With no VPN file ever kept, no proxy of NekoServer's can be there to take away.
    if not on and kept(config['data_mount']) is None:
        return ''
    return ProxySaid(PROWLARR_LATER if on else PROWLARR_LATER_OFF, prowlarr_pending=True)


# ---- what was set up ----------------------------------------------------------------------


def streaming_on(config):
    """Streaming in Jellyfin (P2P Stream) is part of this server (p2p_stream.py)."""
    onboarding = config.get('onboarding') if isinstance(config.get('onboarding'), dict) else {}
    return 'jellyfin' in media_services(config) and onboarding.get('streaming', True) is not False


def deployed(data):
    """qBittorrent is set up behind the VPN: its Compose file on the SSD says so. A start
    that failed after the old project was taken down leaves the new file there, and the
    old project's containers (the VPN's among them) are gone."""
    from modules.media import BEHIND_VPN

    root = os.path.realpath(data)
    path = os.path.realpath(os.path.join(root, 'compose/qbittorrent/compose.yaml'))
    # The SSD's path comes from the settings file: the file is read only once it is
    # proved to lie on the SSD with every link followed.
    try:
        return path.startswith(root + os.sep) and BEHIND_VPN in Path(path).read_text(encoding='utf-8')
    except OSError:
        return False


def report(config, on, message='', asked_at=None, unchanged=False, prowlarr_pending=None):
    """What was set up, for the dashboard's card (download_vpn.rs reading). `asked_at`: when
    the switch was read for it (now when not given). A switch pressed after that moment is
    newer than what was set up, so the card goes on saying it is changing. `unchanged`: the
    change asked for was not set up (the message says why), so a VPN file kept with it is
    not read by the VPN that runs. `prowlarr_pending`: Prowlarr's proxy waits for Try again
    (by default, as the message, prowlarr_proxy's answer, says it: prowlarr_waits)."""
    data = config['data_mount']
    atomic_json(
        safe_path(Path(data) / FACTS['report']),
        {
            'format': 'neko-download-vpn-v1',
            'on': on,
            'wanted': wanted(config, data),
            'kind': kept(data) if on else None,
            'applied_at': asked_at or time.time(),
            'streaming': streaming_on(config),
            'message': message,
            'prowlarr_pending': prowlarr_waits(message) if prowlarr_pending is None else prowlarr_pending,
            'unchanged': unchanged,
        },
    )


NOTHING_CHANGED = 'Nothing was changed'  # how the card's message starts when a change was not set up
# How a report written by 2.0.0-rc.13 or earlier, with no `unchanged` field, starts its
# message when the change was not set up. A file format now: never reworded.
OLD_NOTHING_CHANGED = 'Nothing was changed'


def card_report(data):
    """The report the card reads ({} when there is none)."""
    try:
        value = json.loads(safe_path(Path(data) / FACTS['report']).read_text(encoding='utf-8'))
    except (OSError, ValueError, RuntimeError):
        return {}
    return value if isinstance(value, dict) else {}


def change_waits(data):
    """The dashboard's last change was not set up (apply_once): a VPN file kept with it
    is not read by the VPN that runs."""
    value = card_report(data)
    if isinstance(value.get('unchanged'), bool):
        return value['unchanged']
    return unchanged_by_old_words(value)


def unchanged_by_old_words(value):
    """Whether a report written before the `unchanged` field says, in its words, that the
    change was not set up."""
    return str(value.get('message')).startswith(OLD_NOTHING_CHANGED)


def say_on_card(config, message):
    """What setup found about Prowlarr's proxy put on the dashboard's card, in the report
    the media step wrote (nothing when there is none). A new VPN file that still waits
    keeps its words: only the media step that sets it up may clear them."""
    if change_waits(config['data_mount']):
        return
    value = card_report(config['data_mount'])
    if value and value.get('message') != message:
        path = safe_path(Path(config['data_mount']) / FACTS['report'])
        atomic_json(path, {**value, 'message': message, 'prowlarr_pending': prowlarr_waits(message)})


class Step:
    """What modules/media.py's deploy needs of setup's step context."""

    def __init__(self, config, log):
        self.config, self.log, self.apply = config, log, True


# How long a change waits for a backup or monthly update that holds the shared lock, and
# how many times it is set up again for a change made while it was being set up: within
# the service's time limit (90 minutes, modules/maintenance.py).
LOCK_WAIT_SECONDS = 15 * 60
ROUNDS = 3


def asked(data):
    """What the dashboard asked for, as its files stand: the switch and the VPN file with
    its login, each by its time and size. A change made while one is set up shows here."""
    seen = []
    for name in (FACTS['choice'], *KINDS.values(), FACTS['user'], FACTS['password']):
        try:
            facts = (folder(data) / name).stat()
        except OSError:
            seen.append((name, None))
            continue
        seen.append((name, facts.st_mtime_ns, facts.st_size))
    return seen


def apply(config, log=print):
    """The dashboard's change set up (apply_once), and once more for each change made on
    the dashboard while it was being set up: the service is already running then, so the
    second press starts nothing of its own. Returns 0, or 1 when the last could not be
    set up (said in the report)."""
    data = config['data_mount']
    for _ in range(ROUNDS):
        seen = asked(data)
        code = apply_once(config, log)
        # A file gone now is the round's own clean-up of the other kind's file: the
        # dashboard only writes files, so only a file written since is a new press.
        if all(now == before or now[1] is None for now, before in zip(asked(data), seen)):
            break
        log('Downloads through a VPN: changed again on the dashboard meanwhile, so NekoServer sets it up once more.')
    return code


def apply_once(config, log):
    """qBittorrent's project set up again, with the VPN when it is switched on and a file
    is kept (or without it), then Prowlarr's proxy. A backup or monthly update holding the
    shared lock is waited for; when it takes too long, nothing is changed and the card says
    so. Returns 0, or 1 when qBittorrent could not be set up (said in the report)."""
    import migrate
    from modules import media
    from recovery_tools import lock

    data = config['data_mount']
    asked_at = time.time()
    if 'qbittorrent' not in media_services(config):
        report(config, False, 'qBittorrent is not one of the apps on this server.', asked_at)
        return 0
    try:
        # The switch was let through because no job was left unfinished. One can start (and
        # fail) while the lock is waited for: it is said in the words the switch uses,
        # instead of the lock's own advice for setup at a terminal.
        with lock(config, patient=True, limit=LOCK_WAIT_SECONDS, changes_apps=False):
            unfinished = migrate.unfinished_job()
            if unfinished:
                raise RuntimeError(filled('{busy}. Press Retry once it has finished.', busy=unfinished))
            vpn = kept(data) if wanted(config, data) else None  # as it stands once the wait is over
            waits = held(config)
            try:
                media.redeploy(Step(config, log), 'qbittorrent', vpn)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                not_set_up(config, vpn, exc, asked_at, log)
                return 1
            if vpn:
                forget_unbound_files(data, vpn)
    except RuntimeError as exc:  # the shared lock: busy, or an update left unfinished
        said = lock_not_taken(exc)
        report(config, deployed(data), said, asked_at, unchanged=True)
        log(f'Downloads through a VPN: {said}')
        return 1
    said = prowlarr_proxy(config, vpn is not None, log)
    report(config, vpn is not None, said, asked_at)
    if not waits:
        log('Downloads through a VPN: on.' if vpn else 'Downloads through a VPN: off.')
    return 0


NOT_SET_UP = (
    'NekoServer could not set qBittorrent up with this change, so it may not be running. Press Retry. The error: {why}'
)


def not_set_up(config, vpn, exc, asked_at, log):
    """qBittorrent could not be set up (`exc`): said on the card and logged."""
    # Docker taking longer than its time limit, or a file that could not be
    # written, is said on the card too, never left as a crash with no report.
    # Switching off stops the VPN whatever happens to qBittorrent, so Prowlarr
    # stops sending its searches to it all the same.
    said = '' if vpn else prowlarr_proxy(config, False, log)
    # Reported as its Compose file now stands (modules/media.py does the same).
    report(
        config,
        deployed(config['data_mount']),
        filled('{why} {said}', why=filled(NOT_SET_UP, why=with_stop(exc)), said=said).strip(),
        asked_at,
        prowlarr_pending=prowlarr_waits(said),
    )
    log(filled('Downloads through a VPN: {why}', why=filled(NOT_SET_UP, why=with_stop(exc))))


def forget_unbound_files(data, vpn):
    """The VPN files the `vpn` set up with no longer uses, removed."""
    # Set up with the new file: the other kind's, and the OpenVPN login once
    # WireGuard is used, are bound no more. One kept on the dashboard after
    # that file is the next change (apply sets it up): it stays, with its login.
    used = (folder(data) / KINDS[vpn]).stat().st_mtime_ns
    login = [FACTS['user'], FACTS['password']] if kept(data) == vpn == 'wireguard' else []
    for name in [name for kind, name in KINDS.items() if kind != vpn] + login:
        path = folder(data) / name
        if path.is_file() and path.stat().st_mtime_ns <= used:
            path.unlink()


def lock_not_taken(exc):
    """What the card says when the shared lock was not taken (`exc`): nothing was changed."""
    from recovery_tools import Busy

    # Setup (an app added, an upgrade, a run at a terminal) holds the shared lock too.
    holder = held_lock_reason([(SETUP_LOCK, 'setup (an app being added, an upgrade or a run at a terminal)')])
    if not isinstance(exc, Busy):
        return f'{NOTHING_CHANGED}: {exc}'
    minutes = LOCK_WAIT_SECONDS // 60
    if holder:
        return f'{NOTHING_CHANGED} yet: {holder} was still running after {minutes} minutes. Press Retry once it has finished.'
    return (
        f'{NOTHING_CHANGED} yet: a backup or an app update was still running after {minutes} minutes. Press Retry once it has '
        'finished. The Backups page shows it.'
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description='Downloads through a VPN (DOWNLOAD-VPN.md)')
    parser.add_argument('action', choices=['apply'])
    parser.add_argument('--config', type=checked_settings, default=default_settings(Path(__file__).resolve().parent))
    args = parser.parse_args(argv)
    return apply(read_settings(args.config))


if __name__ == '__main__':
    sys.exit(main())
