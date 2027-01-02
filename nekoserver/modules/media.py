"""Deploy isolated media Compose projects with guarded SSD/HDD mounts."""

from neko_common import compose_image_override
import bazarr_setup
from status_checks import DOCKER_ANSWERS
from translatable import filled, listed, technical
import custom_indexers
import hashlib
import os
import re
import time
import shutil
from stat import S_IMODE, S_IRWXG, S_ISDIR, S_ISGID
import subprocess
import sys
from pathlib import Path
from neko_common import (
    NEEDS_ROOT,
    app_named,
    command_failed,
    Fact,
    APP_PORTS,
    SUBTITLES,
    SUBTITLE_APP,
    files_root,
    DASHBOARD_DEFAULT_PORT,
    compose_up,
    findmnt,
    safe_path,
    ensure_directory,
    verify_storage,
    atomic_write,
    host_timezone,
    media_services,
    music_downloads,
    music_library,
    pull_images,
    services_to_pull,
)


# Its logins are chosen, and a rebuilt server's settings are back, before it first starts.
DEPENDENCIES = ['docker', 'account_credentials', 'bring_back']
DESCRIPTION = 'Install the apps for films, shows and music'
SERVICES = ('jellyfin', 'navidrome', 'sonarr', 'radarr', 'bazarr', 'lidarr', 'prowlarr', 'seerr', 'qbittorrent')


OPEN_THE_DRIVES = 'Check that the drive is connected, then run setup again: its drives step opens it.'


def check_mount(path):
    if not shutil.which('findmnt'):
        raise RuntimeError(
            'The program findmnt, which setup needs to check the drives, is not installed. Install util-linux, then run '
            'setup again.'
        )
    p = Path(path)
    if not p.is_absolute() or not p.is_dir() or p.is_symlink():
        raise RuntimeError(f'The folder {p}, where a drive opens, is not there or is a link. {OPEN_THE_DRIVES}')
    if findmnt('TARGET', p) != str(p):
        raise RuntimeError(f'The drive for {p} is not open, so setup does not start the apps. {OPEN_THE_DRIVES}')
    return findmnt('SOURCE', p)


def run_cmd(cmd, timeout=120):
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(command_failed(cmd, result.stderr[-500:].strip()))
    return result.stdout.strip()


GPU_DEVICE_BLOCK = '    devices:\n      - /dev/dri:/dev/dri\n'
GPU_DEVICE = Path('/dev/dri')


QBIT_WEBUI_LINE = '      - "127.0.0.1:8080:8080"\n'
QBIT_ENV_LINE = '      WEBUI_PORT: "8080"\n'
RESERVED_PORTS = {*APP_PORTS, DASHBOARD_DEFAULT_PORT}

# Downloads through a VPN (download_vpn.py): qBittorrent's own port and network give way
# to gluetun's, whose service (compose/gluetun.yaml) goes into qBittorrent's project.
QBIT_PORTS = '    ports:\n' + QBIT_WEBUI_LINE
QBIT_NETWORKS = '    networks:\n      - neko-media\n'
QBITTORRENT_TEMPLATE = 'compose/qbittorrent.yaml'
BEHIND_VPN = '    network_mode: "service:gluetun"\n'
TOP_NETWORKS = '\nnetworks:\n'
SHARED_NETWORK = '  neko-media:\n    external: true\n    name: nekoserver-media\n'
# qBittorrent held back until its VPN is here (download_vpn.held): made, never started, and on a
# network of its own with no way out, so that nothing it is started by can download around the VPN.
NO_WAY_OUT = '    networks:\n      - no-way-out\n'
CLOSED_NETWORK = '  no-way-out:\n    internal: true\n'
VPN_SERVICE = '  gluetun:\n'
VPN_ENV_MARK = '      # VPN_TYPE and where the VPN file is: modules/media.py, for the file kept.\n'
VPN_FILE_MARK = '      # The VPN file kept (and its login): modules/media.py.\n'
# Where gluetun reads each file (its own documentation: the custom provider).
VPN_TARGETS = {
    'wireguard': '/gluetun/wireguard/wg0.conf',
    'openvpn': '/gluetun/custom.ovpn',
    'user': '/run/secrets/openvpn_user',
    'password': '/run/secrets/openvpn_password',
}


TEMPLATE_CHANGED = (
    'The file {file} in the NekoServer folder is not the one this release came with, so setup cannot set up qBittorrent with '
    'it. Download this NekoServer release again, then run setup again.'
)


def torrent_port(settings):
    """Optional qBittorrent peer port (``media.torrent_port``); None keeps it closed."""
    port = settings.get('torrent_port')
    if port is None:
        return None
    if type(port) is not int or not 1024 <= port <= 65535 or port in RESERVED_PORTS:
        raise RuntimeError(
            '"torrent_port" under "media" in my-config.json must be null or a port from 1024 to 65535 that nothing else on '
            'the server uses. Setup stops until it is fixed.'
        )
    return port


def vpn_bind(source, target):
    """One of the VPN's files, bound read-only (and never made by Docker when missing)."""
    return (
        f'      - type: bind\n        source: "{source}"\n        target: {target}\n        read_only: true\n'
        '        bind:\n          create_host_path: false\n'
    )


def vpn_service(gluetun, data, vpn):
    """gluetun's service from its rendered template, given the VPN file kept (`vpn`:
    download_vpn.kept and whether an OpenVPN login is kept beside it)."""
    import download_vpn

    kind, login = vpn
    start = gluetun.index(VPN_SERVICE)
    block = gluetun[start : gluetun.index(TOP_NETWORKS) + 1]
    files = download_vpn.folder(data)
    env = f'      VPN_TYPE: {kind}\n'
    binds = vpn_bind(files / download_vpn.KINDS[kind], VPN_TARGETS[kind])
    if kind == 'openvpn':
        env += f'      OPENVPN_CUSTOM_CONFIG: {VPN_TARGETS["openvpn"]}\n'
        if login:
            for key in ('user', 'password'):
                binds += vpn_bind(files / download_vpn.FACTS[key], VPN_TARGETS[key])
    if VPN_ENV_MARK not in block or VPN_FILE_MARK not in block:
        raise RuntimeError(filled(TEMPLATE_CHANGED, file=technical('compose/gluetun.yaml')))
    return block.replace(VPN_ENV_MARK, env).replace(VPN_FILE_MARK, binds)


def behind_vpn(text, service):
    """qBittorrent's manifest with its traffic sent through the VPN: it runs in gluetun's
    network (no port or network of its own: gluetun publishes its page), and gluetun's
    `service` is put beside it."""
    if QBIT_ENV_LINE + QBIT_PORTS not in text or QBIT_NETWORKS not in text or text.count(TOP_NETWORKS) != 1:
        raise RuntimeError(filled(TEMPLATE_CHANGED, file=technical(QBITTORRENT_TEMPLATE)))
    text = text.replace(QBIT_PORTS, '').replace(QBIT_NETWORKS, BEHIND_VPN)
    return text.replace(TOP_NETWORKS, '\n' + service + 'networks:\n')


def without_vpn(text):
    """behind_vpn undone (for recognising our own output whatever the VPN's state)."""
    if BEHIND_VPN not in text or VPN_SERVICE not in text:
        return text
    start = text.index(VPN_SERVICE)
    text = text[:start] + text[text.index(TOP_NETWORKS, start) + 1 :]
    return text.replace(BEHIND_VPN, QBIT_NETWORKS, 1).replace(QBIT_ENV_LINE, QBIT_ENV_LINE + QBIT_PORTS, 1)


def without_way_out(text):
    """qBittorrent's manifest for one that is held back (NO_WAY_OUT)."""
    if QBIT_NETWORKS not in text or TOP_NETWORKS + SHARED_NETWORK not in text:
        raise RuntimeError(filled(TEMPLATE_CHANGED, file=technical(QBITTORRENT_TEMPLATE)))
    return text.replace(QBIT_NETWORKS, NO_WAY_OUT).replace(SHARED_NETWORK, CLOSED_NETWORK)


def adapt_to_host(name, text, gpu_present=None, peer_port=None, vpn=None):
    """Fit a rendered manifest to this host and the chosen options.

    Jellyfin: drop GPU passthrough on hosts without /dev/dri. Docker refuses to
    create a container whose device does not exist, so on a PC without integrated
    graphics (or a VM) Jellyfin would never start; it transcodes in software instead.
    qBittorrent: with the download VPN (`vpn`: gluetun's service, vpn_service), all of its
    traffic goes through it. Otherwise the optional peer port is published so other
    peers can connect in; through the VPN it would lead nowhere (the VPN's own address
    takes no connections in for it), so it is left out then.
    """
    if gpu_present is None:
        gpu_present = GPU_DEVICE.is_dir()
    if name == 'jellyfin' and not gpu_present:
        return text.replace(GPU_DEVICE_BLOCK, '')
    if name == 'qbittorrent' and vpn is not None:
        return behind_vpn(text, vpn)
    if name == 'qbittorrent' and peer_port is not None:
        if QBIT_WEBUI_LINE not in text or QBIT_ENV_LINE not in text:
            raise RuntimeError(filled(TEMPLATE_CHANGED, file=technical(QBITTORRENT_TEMPLATE)))
        text = text.replace(QBIT_ENV_LINE, QBIT_ENV_LINE + f'      TORRENTING_PORT: "{peer_port}"\n')
        text = text.replace(
            QBIT_WEBUI_LINE,
            QBIT_WEBUI_LINE + f'      - "{peer_port}:{peer_port}/tcp"\n      - "{peer_port}:{peer_port}/udp"\n',
        )
    return text


def without_host_adaptations(text):
    """A manifest with every adapt_to_host change undone, for recognising our own output."""
    text = without_vpn(text).replace(GPU_DEVICE_BLOCK, '')
    text = text.replace(NO_WAY_OUT, QBIT_NETWORKS).replace(CLOSED_NETWORK, SHARED_NETWORK)
    text = re.sub(r' {6}TORRENTING_PORT: "\d+"\n', '', text)
    return re.sub(r' {6}- "(\d+):\1/(?:tcp|udp)"\n', '', text)


TIMEZONE_LINE = re.compile(r'^( +TZ: )"[^"\n]*"$', re.MULTILINE)
# The checksum of the manifest this step last wrote, next to it: a later run then
# knows its own unedited file whatever setting changed since (media.uid, a drive, the
# PC's timezone), and replaces it after keeping a copy.
WRITTEN = '.neko-written'


def checksum(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def written_by_us(dest, current):
    record = dest.parent / WRITTEN
    if record.is_symlink() or not record.is_file():
        return False
    return record.read_text(encoding='utf-8').strip() == checksum(current)


def remember(dest, content):
    atomic_write(safe_path(dest.parent / WRITTEN), checksum(content) + '\n', 0o640)


def app_user(text):
    """The uid:gid a rendered manifest runs its app as (PUID/PGID or user:)."""
    found = re.search(r'PUID: "(\d+)"\n +PGID: "(\d+)"', text) or re.search(r'user: "(\d+):(\d+)"', text)
    return ':'.join(found.groups()) if found else None


def same_user(current, rendered):
    """Navidrome and Seerr run as media.uid:gid and can't read settings and music that
    belong to someone else, so another user is never switched to on a rerun."""
    before, after = app_user(current), app_user(rendered)
    if before != after:
        raise RuntimeError(
            f'my-config.json tells the apps to run as account {after}, but their settings and library belong to {before}, so '
            'they could not read them. This part of setup stops here. Put "uid" and "gid" under "media" back as they were in '
            'my-config.json, then run setup again.'
        )


def same_but_host(current, rendered):
    """Our own output for this template before a host, option or timezone change (the
    GPU appeared or vanished, the peer port opened or closed, the PC's timezone was
    set). Servers set up before the checksum record are recognised this way."""

    def plain(text):
        return TIMEZONE_LINE.sub(r'\1""', without_host_adaptations(text))

    return plain(current) == plain(rendered)


def replacement(dest, rendered):
    """(backup file, current text) when the manifest at ``dest`` is an unedited one of
    ours that may be replaced; raises when it was edited by someone."""
    current = dest.read_text(encoding='utf-8')
    if written_by_us(dest, current):
        same_user(current, rendered)
    elif not same_but_host(current, rendered):
        raise RuntimeError(
            f'{dest} was changed by hand, so setup leaves it as it is and this part of setup stops here. To let setup write a new one from '
            'your settings, rename that file, for example to compose.mine.yaml, and run setup again. Your copy stays '
            'beside it.'
        )
    backup = safe_path(dest.parent / f'compose.before-{int(time.time())}.yaml')
    if backup.exists() and backup.read_text() != current:
        raise RuntimeError(
            f'Setup keeps a copy of {dest} before it changes it, but another copy, {backup}, already has that name. It leaves '
            'both as they are and this part of setup stops here. Run setup again.'
        )
    return backup, current


def render(template, data, media, uid, gid, tz, bind, music=None):
    """A template with this server's values. `music`: the drive that holds the music and
    its downloads (setup's choice, neko_common.files_root); the SSD when not given."""
    substitutions = {
        'DATA': str(data),
        'MEDIA': str(media),
        'UID': str(uid),
        'GID': str(gid),
        'TZ': tz,
        'BIND': bind,
        'MUSIC': str(music or data),
    }
    output = template
    for key, value in substitutions.items():
        output = output.replace('${NEKO_' + key + '}', value)
    if re.search(r'\$\{NEKO_', output):
        raise RuntimeError(
            'A settings file of an app in the NekoServer folder (compose) asks for a value setup does not know, so the app '
            'cannot be set up. Download this NekoServer release again, then run setup again.'
        )
    return output


def app_folder(configs, target, uid, gid):
    """An app's settings folder, made the app's. One left root's and empty (by a run cut off
    before handing it over) is handed over: the app could never write its settings there."""
    if not target.exists():
        ensure_directory(configs, 0o755)
        ensure_directory(target, 0o750, uid, gid)
    elif target.is_dir() and not target.is_symlink() and target.stat().st_uid == 0 and not any(target.iterdir()):
        os.chown(target, uid, gid, follow_symlinks=False)


def docker_made(folder, root=0):
    """Docker made this folder and no file was put in it since. Docker starts an app whose
    folder is missing by making it: root's and closed to the apps. Folders may be in it
    (the downloads folder holds the music downloads' own, which setup hands over first)."""
    info = folder.lstat()
    if not (S_ISDIR(info.st_mode) and info.st_uid == root and S_IMODE(info.st_mode) == 0o755):
        return False
    return all(S_ISDIR(inside.lstat().st_mode) for inside in folder.rglob('*'))


def library_folder(target, uid, gid, log=print, root=0):
    """A folder of the library, the apps' to write in. One Docker made first (root's, when
    the apps start on a new media drive before setup runs) is handed over, or the apps
    could never write their films, shows or downloads. A folder with anything in
    it keeps the owner and access it has."""
    if not target.exists():
        ensure_directory(target, 0o2775, uid, gid)
    elif not target.is_symlink() and docker_made(target, root):
        os.chown(target, uid, gid, follow_symlinks=False)
        # Group write and setgid added (as setup makes these folders); the rest kept as Docker made it.
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - group write and setgid on a library folder handed to the apps' group, as setup makes them
        os.chmod(target, S_IMODE(target.lstat().st_mode) | S_IRWXG | S_ISGID)
        log(f'{target} was closed to the apps, because Docker had made it. Setup opened it to them.')


SAME_DRIVE = (
    'The apps drive and the media drive are open as one and the same, so this part of setup stops here. Check that both are '
    'connected and that "data_mount" and "media_mount" in my-config.json name two folders, then run setup again.'
)


def mounts_checked(context, data, media):
    """The SSD and the media drive are mounted, each a drive of its own, and the folders
    of the person's own are mounted before any app starts."""
    src_data, src_media = check_mount(data), check_mount(media)
    # Folders of the person's own, used where they are: mounted before any app starts.
    import existing_page

    existing_page.mount(context)
    if src_data == src_media:
        raise RuntimeError(SAME_DRIVE)
    verify_storage(context.config)
    context.log(f'The apps drive ({src_data}) and the media drive ({src_media}) are open.')


def checked_ids(config, settings):
    """(uid, gid, time zone, bind address) the apps run with, each checked."""
    uid, gid = int(settings.get('uid', 1000)), int(settings.get('gid', 1000))
    tz, bind = host_timezone(config), settings.get('bind_ip', '127.0.0.1')
    if uid <= 0 or gid <= 0 or not re.fullmatch(r'[A-Za-z0-9_+./-]+', tz):
        raise RuntimeError(
            '"uid" and "gid" under "media" in my-config.json must be numbers above 0, and "timezone" a time zone such as '
            'Europe/London. Setup stops until they are fixed.'
        )
    if bind != '127.0.0.1':
        raise RuntimeError(
            '"bind_ip" under "media" in my-config.json must be 127.0.0.1. Setup stops until it is fixed. (Your phones and '
            'computers reach the apps through the secure addresses NekoServer makes.)'
        )
    return uid, gid, tz, bind


IS_A_LINK = (
    '{path} is a link to another place, and setup never writes through a link, so this part of setup stops here. Replace the link with a '
    'real file or folder, then run setup again.'
)


def template(name):
    return (Path(__file__).resolve().parents[1] / 'compose' / f'{name}.yaml').read_text(encoding='utf-8')


def prepared_manifests(selected, compose_dir, values, settings, vpn=None, held=False):
    """Every app's Compose file as this server needs it, and the unedited copies of ours
    that it replaces: ({app: (file, content)}, {app: (backup, previous content)}).
    Nothing is written. `values`: what the templates are filled in with. `vpn`: the
    download VPN's file kept ('wireguard' or 'openvpn'), when it is switched on;
    `held`: qBittorrent is held back until it has one (download_vpn.held)."""
    import download_vpn

    data = values[0]
    gluetun = None
    if vpn is not None:
        gluetun = vpn_service(render(template('gluetun'), *values), data, (vpn, download_vpn.has_login(data)))
    manifests = {}
    migrations = {}
    for name in selected:
        dest = compose_dir / name / 'compose.yaml'
        safe_path(dest)
        if dest.is_symlink():
            raise RuntimeError(filled(IS_A_LINK, path=technical(str(dest))))
        rendered = render(template(name), *values)
        desired = adapt_to_host(name, rendered, peer_port=torrent_port(settings), vpn=gluetun)
        if name == 'qbittorrent' and held:
            desired = without_way_out(rendered)
        if dest.exists() and dest.read_text(encoding='utf-8') != desired:
            # Replace only an unedited copy of ours.
            migrations[name] = replacement(dest, rendered)
        manifests[name] = (dest, desired)
    return manifests, migrations


def refuse_linked_folders(selected, configs, compose_dir):
    """No app's settings folder or Compose folder is a link."""
    for name in selected:
        for path in (configs / name, compose_dir / name):
            safe_path(path)
            if path.is_symlink():
                raise RuntimeError(filled(IS_A_LINK, path=technical(str(path))))


def library_folders(context, drives, uid, gid):
    """The library folders of the films and shows and of the music (`drives`: the drive
    of each), made where they are missing, never a link."""
    films, music = drives
    ensure_directory(films / 'library', 0o755)
    ensure_directory(music / 'library', 0o755)
    # Where the person's own folders are mounted (existing_media.py): there before the apps
    # start, since their Compose files never let Docker make a missing folder.
    for drive in dict.fromkeys((films, music)):
        ensure_directory(drive / 'library' / 'existing', 0o755)
    # The music folders setup decided (neko_common, from shared.json's locations).
    for target in (music_library(context.config), music_downloads(context.config)):
        library_folder(safe_path(target), uid, gid, context.log)
    # streaming: what Jellyfin streams and does not keep (p2p_stream.py).
    for folder in ('movies', 'tv', 'downloads', 'streaming'):
        target = films / 'library' / folder
        safe_path(target)
        if target.is_symlink():
            raise RuntimeError(filled(IS_A_LINK, path=technical(str(target))))
        library_folder(target, uid, gid, context.log)


def app_folders(selected, configs, uid, gid, log):
    """Each app's settings folder, made for the configured user."""
    # No recursive chown: preserve existing users and files. Create fresh appdata owned by configured user.
    for name in selected:
        target = configs / name
        app_folder(configs, target, uid, gid)
        safe_path(target)
        if target.is_symlink():
            raise RuntimeError(filled(IS_A_LINK, path=technical(str(target))))
        if name == 'seerr':
            adopt_seerr_folder(target, uid, gid, log)
        if name == SUBTITLE_APP and bazarr_setup.seed(target, uid, gid):
            log(SEEDED)


def chosen_services(config, settings):
    """The apps asked for (media.services), then those whose group is on. The list may
    be empty (photos alone, or no media group at all), and then nothing is set up."""
    asked = settings.get('services', list(SERVICES))
    if not isinstance(asked, list) or any(x not in SERVICES for x in asked):
        raise RuntimeError(
            filled(
                '"services" under "media" in my-config.json must be a list of apps NekoServer has: {apps}. Setup stops until '
                'it is fixed.',
                apps=listed([technical(app) for app in SERVICES]),
            )
        )
    return media_services({**config, 'media': {**settings, 'services': asked}})


def checked_host(context):
    """Checks the data and media drives and Docker before anything is set up, and returns the data drive."""
    data = Path(context.config['data_mount'])
    media = Path(context.config['media_mount'])
    if data == media or str(data) == '/' or str(media) == '/':
        raise RuntimeError(SAME_DRIVE)
    mounts_checked(context, data, media)
    if not shutil.which('docker'):
        raise RuntimeError(
            'Docker, which runs the apps, is not installed. Run setup again: its Docker step installs it.'
        )
    # Docker gets up to two minutes to answer, as the photos step gives it: a PC still busy
    # right after building the runtime (a small VM, say) can take longer than 20 seconds.
    run_cmd(['docker', 'info', '--format', '{{.ServerVersion}}'], timeout=120)
    return data


def media_network():
    """Makes sure the apps' shared Docker network is there, and creates it when it is not."""
    if network_exists():
        run_cmd(['docker', 'network', 'inspect', 'nekoserver-media'], timeout=DOCKER_ANSWERS)
    else:
        run_cmd(['docker', 'network', 'create', 'nekoserver-media'], timeout=DOCKER_ANSWERS)


def deploy_manifests(context, manifests, migrations, new_definitions):
    """Starts every app's Compose project, and returns why each one that did not start
    failed ({app: reason})."""
    failed = {}
    for name, (dest, content) in manifests.items():
        problem = deployed(context, name, (dest, content), migrations.get(name), new_definitions)
        if problem is not None:
            failed[name] = problem
    if getattr(context, 'existing_mounts_changed', False):
        restart_for_own_folders(manifests, failed, context.log)
    return failed


def download_vpn_settled(context, data, manifests, failed):
    """After the apps start: qBittorrent restarted when a new VPN file is still waiting,
    Prowlarr's proxy set when an app failed, and the download VPN's state reported. A
    restart that fails is added to failed ({app: reason})."""
    import download_vpn

    if download_vpn.held(context.config):
        download_vpn.report(context.config, False, download_vpn.HELD_SAID)
        return
    # As its Compose file now stands: not set up again, it runs as before; stopped and
    # then not started again, it runs as the new file says once it starts.
    on = download_vpn.deployed(data)
    waits = on and download_vpn.change_waits(data)
    if waits and 'qbittorrent' not in failed:
        # The dashboard's new VPN file (or login) waited too long for the lock, and the
        # running VPN still reads the one before. Another app that did not start does
        # not hold it up, and a restart that fails is said with it.
        try:
            restarted(context, 'qbittorrent', manifests['qbittorrent'][0])
            waits = False
        except (RuntimeError, subprocess.SubprocessError) as exc:
            failed['qbittorrent'] = f'qBittorrent did not restart, so it still uses the VPN file from before. {exc}'
    # Failed, the connecting step that sets Prowlarr's proxy does not run: it is set here.
    said = download_vpn.prowlarr_proxy(context.config, on, context.log) if failed else ''
    pending = download_vpn.prowlarr_waits(said)
    if waits:
        # The report keeps the change waiting, so the next setup run restarts the VPN.
        # A failed start may have taken qBittorrent and its VPN down: neither is said to run.
        not_read = 'qBittorrent did not start with the new VPN file, so that file is not in use yet. Press Retry.'
        said = f'{download_vpn.NOTHING_CHANGED} yet: {not_read} {said}'.strip()
    download_vpn.report(context.config, on, said, unchanged=waits, prowlarr_pending=pending)


def _run(context):
    settings = context.config.get('media', {})
    if not context.apply:
        context.log('This run only looked: no app was installed or changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    selected = chosen_services(context.config, settings)
    if not selected:
        return left_out(context)
    data = checked_host(context)
    uid, gid, tz, bind = checked_ids(context.config, settings)
    compose_dir = data / 'compose'
    # The drive that holds the films, the shows and their downloads ("locations": the
    # media drive unless placed elsewhere): what the apps are given as their library.
    films = files_root(context.config, 'movies')
    # The drive that holds the music and its downloads, as setup chose it ("locations").
    music = files_root(context.config, 'music')
    configs = data / 'appdata'
    # Check ALL destinations first; never clobber previously customized manifests.
    values = (data, films, uid, gid, tz, bind, music)
    # Downloads through a VPN, when it is switched on (asked for its file if none is kept).
    import download_vpn

    held = 'qbittorrent' in selected and download_vpn.held(context.config)
    vpn = download_vpn.for_setup(context.config, context.log) if 'qbittorrent' in selected and not held else None
    manifests, migrations = prepared_manifests(selected, compose_dir, values, settings, vpn, held)
    refuse_linked_folders(selected, configs, compose_dir)
    context.log('The settings files of the apps are ready.')
    library_folders(context, (films, music), uid, gid)
    # Folders the person chose to copy into the library: now that its folders are there.
    # Only at a terminal: a big copy can take hours, and an unattended run (an upgrade, the
    # update night) has a time limit and holds the lock the backups wait for.
    import existing_page

    if sys.stdin.isatty():
        existing_page.copy(context)
    elif context.config.get(existing_page.COPIES):
        context.log(
            'The folders you chose to copy into the library are not copied yet. Setup copies them the next time you run it '
            'in a terminal on the server.'
        )
    app_folders(selected, configs, uid, gid, context.log)
    subtitles_settled(context, selected, data)
    # The download sources NekoServer adds to Prowlarr's catalogue (Torrentio), in its
    # custom definitions folder before it starts; Prowlarr reads that folder only then.
    new_definitions = custom_indexers.install(data, uid, gid, context.log) if 'prowlarr' in selected else []
    media_network()
    failed = deploy_manifests(context, manifests, migrations, new_definitions)
    stop_unselected(compose_dir, selected, context.log)
    if 'qbittorrent' in selected:
        download_vpn_settled(context, data, manifests, failed)
    if failed:
        raise RuntimeError(not_started(failed))
    context.log('The apps for films, shows and music are running. The next steps connect them to each other.')


def subtitles_settled(context, selected, data, run=None):
    """With Bazarr: its languages saved in the settings (SUBTITLES.md) and its guard
    started before it first starts (bazarr_setup.GUARD). Without it: the guard removed."""
    run = run or subprocess.run
    if SUBTITLE_APP not in selected:
        bazarr_setup.drop_guard(run, context.log)
        return
    import subtitles

    if subtitles.remember_languages(context.config):
        context.persist_config()
        languages = subtitles.languages_said(context.config[SUBTITLES]['languages'])
        context.log(
            filled(
                LANGUAGES_SAVED,
                languages=languages,
                setting=technical('"languages" under "subtitles"'),
                guide=technical('SUBTITLES.md'),
            )
        )
    bazarr_setup.keep_guard(data, run)


# Said once the subtitle languages are chosen and saved in the settings.
LANGUAGES_SAVED = (
    'Subtitles: Bazarr looks for {languages} subtitles. To change the languages, change {setting} in my-config.json. '
    '{guide} says how.'
)
# Said when Bazarr's settings file is written before its first start.
SEEDED = 'Bazarr: setup made its settings file and its API key.'


def redeploy(context, name, vpn, run=None):
    """One app's Compose project set up again as it is now (the download VPN switched on or
    off on the dashboard, download_vpn.py apply): the same checks and steps as setup's,
    for that app alone. With the VPN on and its file the same as before, the project is
    restarted: a new VPN file (or login) in the same place is read only by a new start.
    Raises RuntimeError with why it did not start."""
    import download_vpn

    settings = context.config.get('media', {})
    data = Path(context.config['data_mount'])
    uid, gid, tz, bind = checked_ids(context.config, settings)
    values = (data, files_root(context.config, 'movies'), uid, gid, tz, bind, files_root(context.config, 'music'))
    manifests, migrations = prepared_manifests(
        [name], data / 'compose', values, settings, vpn, download_vpn.held(context.config)
    )
    dest, content = manifests[name]
    unchanged = dest.exists() and dest.read_text(encoding='utf-8') == content
    problem = deployed(context, name, manifests[name], migrations.get(name), [])
    if problem is not None:
        raise RuntimeError(problem)
    if vpn is not None and unchanged:
        restarted(context, name, dest, run)


def restarted(context, name, dest, run=None):
    """The app's Compose project started again: a VPN file (or login) replaced in the same
    place is read only by a new start."""
    (run or run_cmd)(
        ['docker', 'compose', '-f', str(dest), '-p', f'neko-{name}', *compose_image_override(dest), 'restart'],
        timeout=300,
    )
    context.log(f'{app_named(name)} restarted with the VPN file you saved.')


def vpn_changed(previous, content):
    """The manifest goes into the download VPN, or out of it."""
    return (BEHIND_VPN in previous) != (BEHIND_VPN in content)


def stopped_before_change(context, name, dest, content, run=None):
    """qBittorrent's project stopped (with its current file) before it is set up with the
    VPN or without it (`content`: the new file): one of its containers (the VPN's) comes or
    goes, and its page moves from one to the other, which Docker can't do while the old one
    still holds the port. The VPN's image is downloaded first, while the old project still
    runs: a download that is refused or slow leaves qBittorrent running as it was."""
    run = run or run_cmd
    with_vpn = BEHIND_VPN in content
    if with_vpn:
        staged = dest.with_name('compose.next.yaml')
        atomic_write(staged, content, 0o640)
        try:
            base = ['docker', 'compose', '-f', str(staged), '-p', f'neko-{name}', *compose_image_override(staged)]
            named = services_to_pull(base, name)
            if named:
                pull_images([*base, 'pull', '--quiet', *named], name, context.log)
        finally:
            staged.unlink(missing_ok=True)
    run(
        ['docker', 'compose', '-f', str(dest), '-p', f'neko-{name}', *compose_image_override(dest), 'down'], timeout=300
    )
    words = '{app} is stopped, and starts again with the download VPN.'
    if not with_vpn:
        words = '{app} is stopped, and starts again without the download VPN.'
    context.log(filled(words, app=app_named(name)))


def without_vpn_pin(folder):
    """The weekly updates' image pins (maintenance-images.json, by service) without the VPN
    container's once the VPN is off: a pin of a service no longer there would make Docker
    start a container of that image alone, with none of its settings."""
    pins = safe_path(folder / 'maintenance-images.json')
    if not pins.is_file():
        return
    import json

    value = json.loads(pins.read_text(encoding='utf-8'))
    services = value.get('services') if isinstance(value, dict) else None
    if isinstance(services, dict) and services.pop('gluetun', None) is not None:
        atomic_write(pins, json.dumps(value) + '\n', 0o600)


def compose_file_written(context, name, manifest, migration):
    """The app's Compose file in its place: written when it is new, or when it replaces an unedited
    copy of ours (`migration`). Why it could not be, or None."""
    dest, content = manifest
    ensure_directory(dest.parent, 0o750)
    # Rerun is permitted only for identical manifests. Never overwrite local edits.
    if migration is not None:
        backup, previous = migration
        if not backup.exists():
            atomic_write(backup, previous, 0o640)
        if vpn_changed(previous, content):
            try:
                stopped_before_change(context, name, dest, content)
            except RuntimeError as exc:
                return f'{app_named(name)}: {exc}'
        atomic_write(dest, content, 0o640)
    if not dest.exists():
        atomic_write(dest, content, 0o640)
    if BEHIND_VPN not in content:
        without_vpn_pin(dest.parent)
    remember(dest, content)
    return None


def deployed(context, name, manifest, migration, new_definitions):
    """One app started from its Compose file (`migration`: as for compose_file_written); why it did
    not start, or None."""
    problem = compose_file_written(context, name, manifest, migration)
    if problem:
        return problem
    dest, content = manifest
    try:
        base = ['docker', 'compose', '-f', str(dest), '-p', f'neko-{name}', *compose_image_override(dest)]
        run_cmd([*base, 'config', '-q'], timeout=30)
        verify_storage(context.config)
        if NO_WAY_OUT in content:
            made_not_started(base, name, context.log)
            return None
        compose_up(base, name, context.log)
        if name == 'prowlarr' and new_definitions:
            # Already running from an earlier run: it sees a new definition only after a restart.
            run_cmd([*base, 'restart'], timeout=120)
        context.log(f'{app_named(name)} is running.')
    except Exception as exc:
        context.log(f'{app_named(name)} did not start. Setup goes on with the other apps. {exc}')
        said = str(exc)
        return said if said.startswith((name, app_named(name))) else f'{app_named(name)}: {said}'
    return None


def made_not_started(base, name, log):
    """The app's container made from its Compose file and left stopped: the nightly backup saves
    its settings as it is, and starts no app that did not run."""
    named = services_to_pull(base, name)
    if named:
        pull_images([*base, 'pull', '--quiet', *named], name, log)
    run_cmd([*base, 'stop'], timeout=300)
    run_cmd([*base, 'create'], timeout=300)
    log(f'{app_named(name)} is set up and not started.')


def not_started(failed):
    """Why some apps did not start ({app: reason}), for the finishing screen too, not only
    the log."""
    return filled(
        'Some apps did not start. The other apps keep running. Fix the problem named here, then run setup again. {reasons}',
        reasons=' | '.join(failed.values()),
    )


# The place in the apps where the person's own folders are seen (existing_media.CONTAINER).
OWN_FOLDERS = '/data/existing'
NOT_RESTARTED = (
    '{app} did not restart, so it does not see the change to your own folders yet. Restart it on the Apps page of the '
    'dashboard. {why}'
)


def restart_for_own_folders(manifests, failed, log, run=None):
    """Setup connected, disconnected or remounted one of the person's own folders while
    the apps run. A folder reaches an app that is running through its rslave bind, but
    as Linux copies it: read-write, whatever the PC's own mount says (a folder connected
    read-only, or switched back to read-only, stays writable for Sonarr, Radarr, Lidarr
    and qBittorrent). An app started anew takes the
    folders as the PC has them, so each app that sees them is restarted, but not one in
    `failed` (the apps that did not start). Returns the apps restarted."""
    run = run or run_cmd
    restarted = []
    for name, (dest, content) in manifests.items():
        if OWN_FOLDERS not in content or name in failed:
            continue
        base = ['docker', 'compose', '-f', str(dest), '-p', f'neko-{name}', *compose_image_override(dest)]
        try:
            run([*base, 'restart'], timeout=300)
        except RuntimeError as exc:
            log(Fact(Fact.NOT_RESTARTED, filled(NOT_RESTARTED, app=app_named(name), why=str(exc))))
            continue
        restarted.append(name)
    if restarted:
        log(
            filled(
                'Your own folders changed, so setup restarted the apps that use them: {apps}. The apps can change files '
                'only in a folder where new files are saved.',
                apps=listed([app_named(app) for app in restarted]),
            )
        )
    return restarted


def left_out(context, run=None):
    """The media apps left out (every group switched off): none is set
    up, and any that were (a server answering no later) are stopped as an app taken out
    of media.services is, with their settings, data and media kept."""
    compose_dir = Path(context.config['data_mount']) / 'compose'
    stopped = stop_unselected(compose_dir, [], context.log, run, LEFT_OUT)
    bazarr_setup.drop_guard(run or subprocess.run, context.log)
    if not stopped:
        context.log('Films, shows and music: switched off, and none of their apps is installed.')


# What the log says of an app stopped because the media apps were left out.
LEFT_OUT = (
    '{app} is stopped, because its group of apps is switched off. Its settings, its data and your files stay. To start it '
    "again, run  sudo bash install.sh  and switch the group on again on setup's first page."
)
# ... and of one taken out of media.services.
TAKEN_OUT = (
    '{app} is stopped, because it is no longer one of your apps: its group is switched off, or it was taken out of '
    '"services" under "media" in my-config.json. Its settings, its data and your files stay. Switch it on again to start it.'
)


def stop_unselected(compose_dir, selected, log, run=None, said=TAKEN_OUT):
    """A media app taken out of media.services is stopped: its containers are removed
    (`docker compose down`, never with its volumes), its settings, data and Compose file
    stay. Otherwise it would go on running, and changing files, without the dashboard,
    the nightly backup or the monthly update looking after it. Putting it back in the
    list starts it again with everything as it was. Returns the apps stopped."""
    run = run or run_cmd
    stopped = []
    for name in SERVICES:
        dest = compose_dir / name / 'compose.yaml'
        if name in selected or not dest.is_file() or dest.is_symlink():
            continue
        run(
            ['docker', 'compose', '-f', str(dest), '-p', f'neko-{name}', *compose_image_override(dest), 'down'],
            timeout=300,
        )
        log(filled(said, app=app_named(name)))
        stopped.append(name)
    return stopped


def adopt_seerr_folder(folder, uid, gid, log=print):
    """Seerr runs as media.uid:gid. Older releases made its folder for 1000:1000 (and ran
    Seerr itself as 1000:1000), so with another user it could not read or write its own
    settings. Hand that folder, and only it, to the
    configured user. Symlinks are never followed."""
    stat = folder.lstat()
    if (stat.st_uid, stat.st_gid) == (uid, gid) or (stat.st_uid, stat.st_gid) != (1000, 1000):
        return False
    for root, dirs, files in os.walk(folder, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            if path.lstat().st_uid == 1000:
                os.chown(path, uid, gid, follow_symlinks=False)
    os.chown(folder, uid, gid, follow_symlinks=False)
    log(f'Seerr: its settings folder now belongs to the account it runs as ({uid}:{gid}).')
    return True


def network_exists():
    return (
        subprocess.run(
            ['docker', 'network', 'inspect', 'nekoserver-media'],
            capture_output=True,
            timeout=DOCKER_ANSWERS,
            check=False,
        ).returncode
        == 0
    )


def run(context):
    from recovery_tools import guarded

    if context.apply and 'qbittorrent' in media_services(context.config):
        import download_vpn

        # The VPN file is asked for before the shared lock is taken: a person who leaves
        # that question open must not hold up the nightly backups. The step then finds the
        # file kept (or the VPN switched off) and asks nothing.
        download_vpn.for_setup(context.config, context.log)
    return guarded(context, _run)
