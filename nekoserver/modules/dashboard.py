"""Local visual health dashboard with a privileged collector and unprivileged web server."""

import native_runtime
from translatable import filled, technical
from acceptance_summary import scope_digest
import getpass, grp, json, os, platform, re, shutil, socket, subprocess, sys, time
from pathlib import Path
import host
import selinux_policy
import setup_progress
from neko_common import (
    NEEDS_ROOT,
    OWN_FILE_MARK,
    cards_enabled,
    cards_settings,
    nest_enabled,
    nextcloud_enabled,
    SHARED,
    immich_wanted,
    media_apps_wanted,
    media_group,
    FINDING,
    MEDIA_GROUPS,
    media_services,
    music_backed_up,
    photo_schedule,
    verify_storage,
    APP_PORTS,
    DASHBOARD_DEFAULT_PORT,
    MANAGED_UNIT,
    SERVICE_SANDBOX,
    SYSTEMD_UNITS,
    VERSION,
    atomic_json,
    ensure_directory,
    atomic_write,
    check_units,
    chosen_timezone,
    host_timezone,
    mount_path,
    safe_path,
    write_units,
)

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Install the dashboard: your apps, backups, drives and alerts on one page'
# The cat's moods (runtime/src/shared.json, which the runtime serves from too): Home's own
# cat has a big animation for each of its moods; each page's cat a small one and a still.
CAT_HOME = tuple(SHARED['cats']['home'])
CAT_PAGES = tuple(SHARED['cats']['pages'])
# The page's files; runtime/src/serve.rs serves exactly these (checked by a test).
ASSETS = (
    'index.html',
    'theme.css',
    'style.css',
    # The Professional theme: its look and its font (ATKINSON-LICENSE.txt beside them).
    'professional.css',
    'atkinson-latin.woff2',
    'atkinson-latin-ext.woff2',
    'app.js',
    'sw.js',
    'logo.svg',
    'manifest.webmanifest',
    'icon-192.png',
    'icon-512.png',
    'apple-touch-icon.png',
    # The cat: the big animations for Home's own cat, and a small animation and a still
    # picture (for reduced motion) for each page's cat.
    *(f'cat-{mood}.webp' for mood in CAT_HOME),
    *(f'cat-{mood}{kind}' for mood in CAT_PAGES for kind in ('-small.webp', '.png')),
)
# Opens the dashboard in its own window from the desktop's app menu.
LAUNCHER = Path('/usr/local/bin/nekoserver-dashboard')
DESKTOP_ENTRY = Path('/usr/share/applications/nekoserver-dashboard.desktop')
# A format (how NekoServer knows its own file, in every release): never reworded or
# translated (tests/test_ownership_marks.py pins it).
MANAGED = 'X-NekoServer-Managed=true'
SERVICE = 'nekoserver-dashboard.service'
# Its port, opened by systemd at the start of the computer and handed to it, so no other
# program can take the port first (serve.rs listener).
SOCKET = 'nekoserver-dashboard.socket'
EXEC_START = 'ExecStart='
SERVICE_UNIT = SYSTEMD_UNITS / SERVICE
# Fan and lighting changes: the only root part, reached by the web server over a socket.
CONTROL = 'nekoserver-control.service'
# How long the control service may take to stop: it first lets an app restart finish
# (apps.rs LONGEST_CHANGE_SECS, 510 s), then hands every fan back. Setup waits a minute
# longer than that whenever it stops or restarts the service.
CONTROL_STOP_SECONDS = 600
CONTROL_WAIT = CONTROL_STOP_SECONDS + 60
# Longer than it waits for the drives at the start (startup.rs LONGEST_WAIT, 75 s).
CONTROL_START_SECONDS = 120
CONTROL_GROUP = 'nekoserver-control'
CONTROL_CONFIG = Path('/etc/nekoserver-control')  # wizard.PIN_FILE is its pin.json
OPENRGB = 'nekoserver-openrgb.service'
OPENRGB_BINARY = Path('/usr/bin/openrgb')
# The control service reaches OpenRGB through this root-only socket: systemd's socket
# proxy, inside OpenRGB's private network, passes it on (see control_units).
PROXY_SOCKET = 'nekoserver-openrgb-proxy.socket'
PROXY = 'nekoserver-openrgb-proxy.service'
OPENRGB_SOCKET = '/run/nekoserver-openrgb/openrgb.sock'  # runtime/src/openrgb.rs SOCKET
# Where systemd keeps its socket proxy: /usr/lib/systemd on Arch, Fedora, AlmaLinux and
# openSUSE, and on Debian and Ubuntu too (/lib is the same folder there); /lib/systemd on
# a Debian that still keeps /lib apart. Looked up when setup runs.
PROXYD_PLACES = (Path('/usr/lib/systemd/systemd-socket-proxyd'), Path('/lib/systemd/systemd-socket-proxyd'))
# Lighting's units, in the order they are started.
LIGHTING_UNITS = (OPENRGB, PROXY_SOCKET, PROXY)
# Memory and motherboard lighting is reached over i2c (SMBus).
I2C_MODULES = Path('/etc/modules-load.d/nekoserver-i2c.conf')


# A Tailscale login: an e-mail address, or a name at the service it signs in with
# (amy@github).
TAILSCALE_LOGIN = re.compile(r'[A-Za-z0-9._+-]{1,100}@[A-Za-z0-9.-]{1,99}')
MOST_OWNERS = SHARED['dashboard_owners']['most']


def owner_logins(cfg):
    """The Tailscale logins that may see the dashboard beside the server's own account
    ("owners" under "dashboard")."""
    logins = cfg.get('dashboard', {}).get('owners', [])
    good = isinstance(logins, list) and len(logins) <= MOST_OWNERS
    if not good or not all(isinstance(login, str) and TAILSCALE_LOGIN.fullmatch(login) for login in logins):
        raise RuntimeError(
            f'"owners" under "dashboard" in my-config.json must be a list of up to {MOST_OWNERS} Tailscale logins, such as '
            '["sam@example.com"]. Setup stops until it is fixed.'
        )
    return logins


def options(cfg):
    values = cfg.get('dashboard', {})
    owner_logins(cfg)  # refused before anything is changed
    port = values.get('port', DASHBOARD_DEFAULT_PORT)
    interval = values.get('interval_seconds', 60)
    smart = values.get('smart_interval_seconds', 1800)
    if (
        type(port) is not int
        or not 1024 <= port <= 65535
        or port in APP_PORTS
        or port == cfg.get('media', {}).get('torrent_port')
    ):
        raise RuntimeError(
            f'"port" under "dashboard" in my-config.json is {port}, which an app uses or which is not allowed. Choose a port from '
            '1024 to 65535 that no app uses (Nextcloud uses 8088, Jellyfin 8096, Immich 2283). Setup stops until it is fixed.'
        )
    if type(interval) is not int or not 30 <= interval <= 300 or type(smart) is not int or not 300 <= smart <= 86400:
        raise RuntimeError(
            'Under "dashboard" in my-config.json, "interval_seconds" must be from 30 to 300 and "smart_interval_seconds" from '
            '300 to 86400. Setup stops until they are fixed.'
        )
    if 'install_smartmontools' in values and type(values['install_smartmontools']) is not bool:
        raise RuntimeError(
            '"install_smartmontools" under "dashboard" in my-config.json must be true or false. Setup stops until it is fixed.'
        )
    for key in ('fan_control', 'rgb'):
        if key in values and type(values[key]) is not bool:
            raise RuntimeError(
                f'"{key}" under "dashboard" in my-config.json must be true or false. Setup stops until it is fixed.'
            )
    return port, interval, smart


SPARE_PORTS = range(8788, 8800)


def port_free(port):
    """No program listens on the port. Connections closed a moment ago (TIME_WAIT: the
    page's, when the dashboard was stopped just before) do not make it look taken."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1', port))
    except OSError:
        return False
    return True


def own_port(unit):
    """The port the installed dashboard service already listens on (None without one)."""
    for line in (unit or '').split('\n'):
        words = line.split()
        if line.startswith(EXEC_START) and 'serve' in words and '--port' in words[:-1]:
            return int(words[words.index('--port') + 1]) if words[words.index('--port') + 1].isdecimal() else None
    return None


def socket_port(unit):
    """The port the installed dashboard socket listens on (None without one)."""
    for line in (unit or '').split('\n'):
        if line.startswith('ListenStream=127.0.0.1:'):
            value = line.rpartition(':')[2].strip()
            return int(value) if value.isdecimal() else None
    return None


def unit_active(unit):
    return subprocess.run(['systemctl', 'is-active', '--quiet', unit], check=False, timeout=30).returncode == 0


def running_port():
    """The port the dashboard already holds itself: its socket's while the socket is on
    (systemd keeps the port then even while the service is down, and a repair must not
    take it for another program's), otherwise its running service's."""
    if unit_active(SOCKET):
        try:
            held = socket_port((SYSTEMD_UNITS / SOCKET).read_text())
        except OSError:
            held = None
        if held is not None:
            return held
    return own_port(installed_unit()) if unit_active(SERVICE) else None


def choose_port(ctx, port, running=None):
    """The dashboard's port: the one in the settings, unless another program on this PC
    has it, then the next free spare (saved, so the address stays the same later). The
    dashboard's own socket and service are not "another program"."""
    if running is None:
        running = running_port()
    if port == running or port_free(port):
        return port
    taken = {*APP_PORTS, ctx.config.get('media', {}).get('torrent_port')}
    spare = next((p for p in SPARE_PORTS if p not in taken and (p == running or port_free(p))), None)
    if spare is None:
        raise RuntimeError(
            f'Another program on this server uses port {port}, and the spare ports {SPARE_PORTS.start} to {SPARE_PORTS.stop - 1} are '
            'in use too, so the dashboard has no address and this part of setup stops here. Set "port" under "dashboard" in my-config.json '
            'to a free port, then run setup again.'
        )
    ctx.log(
        f'Dashboard: another program on this server uses port {port}, so the dashboard uses port {spare}. Setup saved that, so '
        'the address stays the same from now on.'
    )
    ctx.config.setdefault('dashboard', {})['port'] = spare
    if hasattr(ctx, 'persist_config'):
        ctx.persist_config()
    return spare


def answers(port, attempts=30, sleep=time.sleep):
    """The dashboard page is up (a start that fails keeps restarting without a word)."""
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(attempts):
        try:
            with opener.open(f'http://127.0.0.1:{port}/api/status', timeout=3) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        sleep(1)
    return False


def control_options(cfg):
    """(fan and light control on, OpenRGB lighting on). Lighting needs control."""
    values = cfg.get('dashboard', {})
    control = values.get('fan_control', True)
    return control, control and values.get('rgb', True)


def tailnet_name(cfg, known=None):
    """This server's Tailscale name, so the dashboard also answers its private Tailscale
    address (your devices only). None when remote access is switched off. When Tailscale
    can't be asked right now (not connected yet, restarting), the name already in use
    (`known`) is kept: a passing failure must not take the phone's access away."""
    if cfg.get('dashboard', {}).get('remote', True) is not True:
        return None
    try:
        import gateway_tools

        return gateway_tools.tailnode()
    except (RuntimeError, OSError, ValueError, KeyError):
        return known


def public_host_of(unit):
    """The Tailscale name a web service definition answers (None without one)."""
    for line in (unit or '').split('\n'):
        words = line.split()
        if line.startswith(EXEC_START) and 'serve' in words and '--public-host' in words[:-1]:
            return words[words.index('--public-host') + 1]
    return None


def installed_unit():
    try:
        return SERVICE_UNIT.read_text()
    except OSError:
        return None


def socket_proxyd(places=None):
    """systemd's socket proxy on this system, or None when it has none."""
    return next((p for p in places or PROXYD_PLACES if p.is_file() and os.access(p, os.X_OK)), None)


# Where the app updates keep what they found and what you chose (updates.rs FOLDER).
UPDATES_FOLDER = 'backups/updates'


# Every unit that starts with the computer, and the settings flag the units pass.
INSTALL_MULTI_USER = '[Install]\nWantedBy=multi-user.target\n'
CONFIG_FLAG = ' --config '


def control_units(
    code,
    lighting,
    fans=True,
    data=None,
    proxyd=None,
    settings=None,
    cards=False,
    nest=False,
    vpn=False,
    streaming=False,
    lights_missing=None,
):
    """The root control service (fans, lights, and restarting or closing apps from the
    dashboard) and, with lighting, OpenRGB's server and the link to it. The control
    service runs whenever the dashboard is installed: with fan control switched off it
    leaves every fan to the motherboard. It stays on the computer's own network: after
    restarting an app it checks that the app answers on 127.0.0.1 (a private network
    of its own would have its own 127.0.0.1, where no app ever answers).
    OpenRGB runs as root and changes hardware, so only the control service may reach it.
    OpenRGB runs in a private network of its own (PrivateNetwork=), which no program on
    the computer can connect to. The control service reaches it through a Unix socket
    only root may open (mode 0600): systemd holds that socket and, on the first
    connection, starts its socket proxy inside OpenRGB's private network
    (JoinsNamespaceOf=, as systemd-socket-proxyd's manual shows), which passes the bytes
    on to 127.0.0.1:6742 there. The control service does not share a namespace with
    OpenRGB, so it shares no /tmp with it either; OpenRGB shares /tmp with the proxy
    only, which never uses it.
    `lights_missing`: the program lighting needs that this Linux does not offer, which the
    page then says."""
    binary = str(code / "nekoserver-runtime")
    # Never after Docker, nor after a drive's mount: Docker waits for its drives, and every
    # program that asks for Docker starts that wait again, so with the media drive missing
    # this service would not start at all, just when the Drives page is needed. Docker may
    # come up later: each request asks it anew.
    after = 'After=systemd-modules-load.service' + (
        ' ' + OPENRGB + ' ' + PROXY_SOCKET + '\nWants=' + OPENRGB + ' ' + PROXY_SOCKET if lighting else ''
    )
    found = {
        CONTROL: '[Unit]\nDescription=NekoServer fan, light and app control\n'
        + after
        + '\nStartLimitIntervalSec=0\n[Service]\nType=simple\n'
        # The drives' folders this service may write in are opened as it starts, so an
        # ordinary start waits for the drives, for a limited time (startup.rs await_drives).
        # One that comes later has it started again (drive_return.rs refresh_commands).
        + (f'ExecStartPre={binary} control --await-drives{CONFIG_FLAG}{COLLECTOR_SETTINGS}\n' if data else '')
        + f'TimeoutStartSec={CONTROL_START_SECONDS}\n'
        # Lighting off: the service never reads, asks or changes any lighting. Fan control
        # off: it never takes a fan over. The settings say which apps may be restarted.
        + f'ExecStart={binary} control'
        + ('' if lighting else ' --no-lights')
        + (f' --lights-missing {lights_missing}' if lights_missing else '')
        + ('' if fans else ' --no-fans')
        + CONFIG_FLAG
        + str(COLLECTOR_SETTINGS)
        + '\n'
        # Whenever it stops (a crash too), every fan goes back to the motherboard.
        f'ExecStopPost={binary} control --restore\n'
        # An app being restarted from the dashboard is stopped and started again
        # before the service ends, so it is never left half stopped.
        f'TimeoutStopSec={CONTROL_STOP_SECONDS}\n'
        'Restart=always\nRestartSec=3\nGroup=' + CONTROL_GROUP + '\nUMask=0077\n'
        'RuntimeDirectory=nekoserver-control\nRuntimeDirectoryMode=0750\nRuntimeDirectoryPreserve=yes\n'
        # Docker's command-line tool keeps its own settings here, not in root's home.
        'Environment=DOCKER_CONFIG=/run/nekoserver-control/docker\n'
        # The shared lock that backups and monthly updates hold (an app restart waits for none),
        # and the version you choose with "Install at the next update night" (approved.json):
        # the only folders on the SSD it may write to. The Family Nest page checks the
        # folders typed in (often under /home) and a restore's target, so it sees /home.
        'NoNewPrivileges=yes\nProtectHome='
        + ('read-only' if nest else 'yes')
        + '\nProtectSystem=strict\nReadWritePaths='
        + str(CONTROL_CONFIG)
        + data_write_paths(data, cards, nest, vpn, streaming)
        + '\nPrivateTmp=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\n'
        # Not ProtectKernelTunables: the fans are set by writing to /sys.
        + SERVICE_SANDBOX
        # CAP_KILL: closing an app someone opened on the desktop (their own user's process).
        # The computer's own loopback only: the apps answer there; nothing else is reached.
        + 'CapabilityBoundingSet=CAP_CHOWN CAP_FOWNER CAP_DAC_OVERRIDE CAP_KILL\nRestrictAddressFamilies=AF_UNIX AF_INET\nIPAddressDeny=any\nIPAddressAllow=localhost\n'
        + INSTALL_MULTI_USER
    }
    if lighting:
        found.update(lighting_units(proxyd or socket_proxyd() or PROXYD_PLACES[0]))
    if data:
        found[ADD_UNIT] = add_unit(data, settings)
        found[REMOVE_RESUME] = remove_resume_unit(data)
        found[MEDIA_FOLDERS] = media_folders_unit(data, settings)
        found[OWNERS] = owners_unit(data, settings)
        found.update(media_overflow_units(data, settings))
        found.update(storage_units(data, settings) if 'storage_jobs' in SHARED else {})
        found[RESTORE_PAGE] = restore_unit(data)
    return found


def data_write_paths(data, cards, nest, vpn, streaming):
    """The control service's writable folders on the app SSD, after its own settings
    folder: none without `data`, else the installer's and the updates' folders and those
    of each page switched on."""
    if not data:
        return ''
    return (
        ' -'
        + str(Path(data) / 'installer')
        + ' -'
        + str(Path(data) / UPDATES_FOLDER)
        + (cards_paths(data) if cards else '')
        + (nest_paths(data, cards) if nest else '')
        + (vpn_paths(data) if vpn else '')
        + (streaming_paths(data) if streaming else '')
    )


# The dashboard's Add apps page (add_apps.py): an app or an extra added by this one-off
# service, which the control service starts with the item as its instance (control.rs).
ADD_UNIT = SHARED['add_apps']['unit'] + '.service'


def add_unit(data, settings=None):
    """The service that adds an app or an extra (%i: the item, add_apps.parse reads it):
    this release's add_apps.py, kept on the SSD with the settings, given the file setup was
    run from too, which it switches the item on in and runs setup with. Never cut off by a
    time limit: it ends when setup ends."""
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    also = settings_word(bundle, settings)
    return (
        '[Unit]\nDescription=NekoServer add %i (from the dashboard)\n'
        + f'RequiresMountsFor={data}\nAfter=docker.service\n'
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/add_apps.py run %i --config {bundle}/config.json{also}\n'
    )


# A removal from the same page (remove_apps.py) that a power cut or a restart stopped.
REMOVE_RESUME = SHARED['add_apps']['remove']['resume_unit']
REMOVE_AFTER = (
    'docker.service',
    'nekoserver-app-resume.service',
    'nekoserver-host-resume.service',
    'nekoserver-maintenance-resume.service',
    'nekoserver-upgrade-resume.service',
)


def remove_resume_unit(data):
    """The service that carries a cut-off removal on as the server starts: only while the
    removal's journal is there. It waits for the jobs that finish their own cut-off work
    first, and no part of the start waits for it (Type=exec)."""
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    journal = Path(data) / SHARED['add_apps']['remove']['journal']
    return (
        '[Unit]\nDescription=NekoServer finish removing an app a power cut stopped\n'
        + f'RequiresMountsFor={data}\nAfter='
        + ' '.join(REMOVE_AFTER)
        + f'\nConditionPathExists={journal}\n'
        + '[Service]\nType=exec\nUMask=0077\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/add_apps.py resume --config {bundle}/config.json\n'
        + INSTALL_MULTI_USER
    )


# The dashboard's Media folders page (media_locations.py): its changes are made as root by
# this one-off service, which the control service starts (control.rs, shared.json).
MEDIA_FOLDERS = SHARED['media_folders']['unit']


def setup_file(data, settings, units=SYSTEMD_UNITS):
    """The settings file setup was run from, which the dashboard's services save into too.
    A setup run from NekoServer's own folders on the SSD (an upgrade's download, which goes
    once the upgrade has passed, or a kept release) keeps the file the installed add service
    names instead, so the person's own file stays the one kept up to date. Before 2.0 there
    is no add service: the Media folders service, which 1.x also gave the file, names it
    then. A file under installer/ is never the person's own (a 1.x upgrade's download)."""
    if not data or not isinstance(settings, (str, Path)) or Path(data) / 'installer' not in Path(settings).parents:
        return settings
    for unit in (ADD_UNIT, MEDIA_FOLDERS):
        try:
            found = re.search(r' --also "([^"]*)"', (Path(units) / unit).read_text())
        except OSError:
            continue
        if found and Path(data) / 'installer' not in Path(found.group(1)).parents:
            return found.group(1).replace('%%', '%')
    return None


def unit_word(value):
    """A path as one word of a unit's ExecStart (quoted; systemd's % doubled)."""
    return '"' + str(value).replace('%', '%%') + '"'


def settings_word(bundle, settings, flag=' --also '):
    """`flag` and the settings file setup was run from, as one word of a unit's ExecStart;
    '' when it is the release's own config.json, or when its name can't be one word of a
    unit (a quote, a backslash or a control character in it)."""
    settings = settings if isinstance(settings, (str, Path)) else None
    plain = settings and not any(c in str(settings) for c in '"\\') and str(settings).isprintable()
    return flag + unit_word(settings) if plain and Path(settings) != bundle / 'config.json' else ''


def media_folders_command(data, settings=None):
    """(the program, its --config, its --also) for media_locations.py, as both of its units
    run it: this release's copy, kept on the SSD with the settings, the code setup uses for
    the same choice. `settings`: the settings file setup was run from, saved too, so the
    next setup run has the same folders (left out when its name can't be one word of a
    unit: a quote, a backslash or a control character in it)."""
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    also = settings_word(bundle, settings)
    return f'/usr/bin/python3 -Es {bundle}/media_locations.py', f'--config {bundle}/config.json', also


def media_folders_unit(data, settings=None):
    """The one-off service that makes a change of the Media folders page
    (media_folders_command)."""
    facts = SHARED['media_folders']
    request = Path(facts['folder']) / facts['request']
    program, config, also = media_folders_command(data, settings)
    return (
        '[Unit]\nDescription=NekoServer change your media folders (from the dashboard)\n'
        + f'RequiresMountsFor={data}\nAfter=docker.service\n'
        # A copy into the library takes as long as the files are big: never cut off.
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
        + f'ExecStart={program} run {config} --request {request}{also}\n'
    )


# "Who can see this dashboard" in the dashboard's Settings (dashboard_owners.py).
OWNERS = SHARED['dashboard_owners']['unit']


def owners_unit(data, settings=None):
    """The one-off service that adds or removes someone who may see the dashboard: this
    release's dashboard_owners.py, given the settings kept with it and the file setup was
    run from."""
    facts = SHARED['dashboard_owners']
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    request = Path(facts['folder']) / facts['request']
    also = settings_word(bundle, settings)
    return (
        '[Unit]\nDescription=NekoServer change who can see the dashboard (from the dashboard)\n'
        + f'RequiresMountsFor={data}\n'
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=100\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/dashboard_owners.py --config {bundle}/config.json --request {request}{also}\n'
    )


MEDIA_OVERFLOW = SHARED['media_folders']['overflow_unit']
MEDIA_OVERFLOW_TIMER = SHARED['media_folders']['overflow_timer']


def media_overflow_units(data, settings=None):
    """Extra room: every ten minutes, a kind whose drive for new downloads is full
    is switched to the folder made as its extra room on another drive
    (media_locations.overflow; nothing is done while no drive is full)."""
    program, config, also = media_folders_command(data, settings)
    return {
        MEDIA_OVERFLOW: '[Unit]\nDescription=NekoServer send new downloads to the extra room when a drive is full\n'
        + f'RequiresMountsFor={data}\nAfter=docker.service\n'
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=30min\n'
        + f'ExecStart={program} overflow {config}{also}\n',
        MEDIA_OVERFLOW_TIMER: '[Unit]\nDescription=NekoServer send new downloads to the extra room when a drive is full\n'
        + f'[Timer]\nOnBootSec=5min\nOnUnitInactiveSec=10min\nUnit={MEDIA_OVERFLOW}\n'
        + '[Install]\nWantedBy=timers.target\n',
    }


# The dashboard's Drives page (storage_jobs.py): its jobs run as root in this
# one-off service, which the control service starts; a job a power cut stopped is undone
# or finished by the second as the computer starts, before Docker.


RESUME_BEFORE_SHARES = ('smb.service', 'smbd.service', 'nmb.service', 'nmbd.service')


def storage_units(data, settings=None):
    """The Drives page's two units: this release's storage_jobs.py, given the settings kept
    with it and the file setup was run from (both written when a job changes them)."""
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    facts = SHARED['storage_jobs']
    request = Path(facts['folder']) / facts['request']
    configs = f'--config {bundle}/config.json' + settings_word(bundle, settings, CONFIG_FLAG)
    run = f'ExecStart=/usr/bin/python3 -Es {bundle}/storage_jobs.py'
    return {
        # Not after Docker, which may be waiting for a missing drive: a scan must run then
        # too. A job that needs Docker waits for it itself (storage_jobs.docker_settled).
        facts['unit']: '[Unit]\nDescription=NekoServer change your drives (from the dashboard)\n'
        + f'RequiresMountsFor={data}\n'
        # A copy onto another drive takes as long as the files are big: never cut off.
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
        + f'{run} run {configs} --request {request}\n',
        facts['resume']: '[Unit]\nDescription=NekoServer finish or undo a drives change a power cut stopped\n'
        + f'RequiresMountsFor={data}\nAfter=local-fs.target nekoserver-mirror-start.service\n'
        # Before every writer NekoServer starts: the apps (Docker) and the shared folders
        # (Samba, named smb on Arch and Fedora, smbd on Debian and Ubuntu). A save over a share
        # at the new place before an undo there has run is then never possible.
        + f'Before=docker.service {" ".join(RESUME_BEFORE_SHARES)}\nConditionPathExists='
        + str(Path(facts['state']) / facts['journal'])
        + '\n[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=30min\n'
        + f'{run} resume {configs}\n'
        + INSTALL_MULTI_USER,
    }


# The dashboard's Restore page (restore_page.py): its jobs run as root in this one-off
# service, which the control service starts (restore.rs, shared.json).
RESTORE_PAGE = SHARED['restore_page']['unit']


def restore_unit(data):
    """The one-off service that does what the Restore page asks for: this release's
    restore_page.py, with the settings kept beside it."""
    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    facts = SHARED['restore_page']
    request = Path(facts['folder']) / facts['request']
    return (
        '[Unit]\nDescription=NekoServer restore from a backup (from the dashboard)\n'
        + f'RequiresMountsFor={data}\n'
        # A restore takes as long as the files are big: never cut off.
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/restore_page.py run --config {bundle}/config.json --request {request}\n'
    )


def cards_paths(data):
    """With backup cards on, the Backup cards page enrols a card through this
    service: the set's folder on the SSD, and the folders a card is mounted under (a
    desktop mounts one under /run/media or /media, a person under /mnt), each only if
    it is there. Without the switch the unit stays as it was."""
    folder = Path(data) / SHARED['cards']['folder']
    return ' -' + str(folder) + ' -/media -/run/media -/mnt'


def nest_paths(data, cards):
    """With Family Nest on, the Family Nest page writes its requests and settings
    in the nest folder on the SSD, and saves the Recovery Kit onto a USB key (mounted
    where backup cards are, which list those folders already when they are on)."""
    folder = Path(data) / SHARED['nest']['folder']
    return ' -' + str(folder) + ('' if cards else ' -/media -/run/media -/mnt')


def vpn_paths(data):
    """With the download apps on, the Apps page keeps the download VPN's file through this
    service: its own private folder on the SSD, and nothing else of the secrets folder."""
    return ' -' + str(vpn_folder(data))


def vpn_folder(data):
    """The private folder the download VPN's file is kept in (download_vpn.rs)."""
    return Path(data) / SHARED['download_vpn']['folder']


def downloads_on(cfg):
    """The download apps are set up with qBittorrent, so the download VPN can be switched on."""
    import download_vpn

    return download_vpn.can_use(cfg)


def streaming_paths(data):
    """With streaming in Jellyfin set up, the Apps page keeps the TMDB key pasted there
    through this service: its own private folder on the SSD, and nothing else of the
    secrets folder."""
    return ' -' + str(streaming_key_folder(data))


def streaming_key_folder(data):
    """The private folder the pasted TMDB key waits in (control.rs, p2p_stream.py)."""
    return Path(data) / SHARED['streaming_key']['folder']


def streaming_on(cfg):
    """Streaming in Jellyfin is set up, so the Apps page may ask for its TMDB key."""
    import p2p_stream

    return p2p_stream.wanted(cfg)


def lighting_units(proxyd):
    """OpenRGB in its own private network, and the socket (root only) and proxy that
    lead into it. Both OpenRGB and the proxy set PrivateNetwork= and PrivateTmp=, so
    whichever of the two starts first creates the private namespaces they share."""
    private = 'PrivateNetwork=yes\nPrivateTmp=yes\nIPAddressDeny=any\nIPAddressAllow=localhost\n'
    return {
        OPENRGB: (
            '[Unit]\nDescription=NekoServer lighting (OpenRGB server)\nAfter=systemd-modules-load.service\nJoinsNamespaceOf='
            + PROXY
            + '\nStartLimitIntervalSec=0\n[Service]\nType=simple\n'
            f'ExecStart={OPENRGB_BINARY} --server --server-port 6742\n'
            'Environment=QT_QPA_PLATFORM=offscreen HOME=/var/lib/nekoserver-openrgb XDG_CONFIG_HOME=/var/lib/nekoserver-openrgb\nStateDirectory=nekoserver-openrgb\n'
            'Restart=on-failure\nRestartSec=10\nNoNewPrivileges=yes\nProtectHome=yes\n'
            # It reads and writes only its own folder, and of the devices only the ones the
            # lights are on: the SMBus (i2c), USB light controllers (hidraw, usb_device).
            'ProtectSystem=strict\nProtectKernelModules=yes\nProtectControlGroups=yes\n'
            'CapabilityBoundingSet=CAP_SYS_RAWIO CAP_DAC_OVERRIDE\nDevicePolicy=closed\n'
            'DeviceAllow=char-i2c rw\nDeviceAllow=char-hidraw rw\nDeviceAllow=char-usb_device rw\n'
            + private
            + INSTALL_MULTI_USER
        ),
        PROXY_SOCKET: (
            '[Unit]\nDescription=NekoServer lighting link (the socket only the control service may use)\n[Socket]\n'
            f'ListenStream={OPENRGB_SOCKET}\nSocketUser=root\nSocketGroup=root\nSocketMode=0600\nDirectoryMode=0700\n'
            '[Install]\nWantedBy=sockets.target\n'
        ),
        # Started by its socket on the first connection; it stops with OpenRGB.
        PROXY: (
            '[Unit]\nDescription=NekoServer lighting link (passes the control service\'s requests to OpenRGB)\n'
            'BindsTo='
            + OPENRGB
            + '\nRequires='
            + PROXY_SOCKET
            + '\nAfter='
            + OPENRGB
            + ' '
            + PROXY_SOCKET
            + '\nJoinsNamespaceOf='
            + OPENRGB
            + '\n[Service]\nType=notify\n'
            f'ExecStart={proxyd} 127.0.0.1:6742\n'
            'DynamicUser=yes\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateDevices=yes\nCapabilityBoundingSet=\n'
            'RestrictAddressFamilies=AF_UNIX AF_INET\n' + private
        ),
    }


PREFS = 'nekoserver-dashboard-prefs'  # where the dashboard keeps each person's theme


# What a service that only reads the computer is kept from.
READS_ONLY = 'NoNewPrivileges=yes\nProtectHome=yes\nProtectSystem=strict\nPrivateTmp=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\n'

# Each drive's test of itself, when nothing else is at work (runtime drive_test.rs).
DRIVE_TEST = SHARED['drive_test']
DRIVE_TEST_TIMER = DRIVE_TEST['timer']
# Tried at these times, in the household's time zone; a missed night is not caught up by day.
DRIVE_TEST_TIMES = '*-*-* 00..06:10,40:00'


def drive_test_units(code, config, zone):
    """The night's test of the drives and its timer, and the test somebody asked for on the
    dashboard. Whenever one of them ends, the drive's own test is stopped if it still runs."""
    program = str(code / 'nekoserver-runtime') + ' drive-test' + CONFIG_FLAG + str(config)

    def service(head, limit, request=''):
        return (
            head
            + f'[Service]\nType=oneshot\nUMask=0077\nExecStart={program}{request}\nExecStopPost={program} --abort\n'
            f'TimeoutStartSec={limit}\nTimeoutStopSec=3min\n'
            # The drives' histories and the tests' note, on the system drive.
            'StateDirectory=nekoserver-drives\nStateDirectoryMode=0700\n'
            + READS_ONLY
            + 'RestrictAddressFamilies=AF_UNIX\nIPAddressDeny=any\n'
            + SERVICE_SANDBOX
            # smartctl's commands to a drive (as the collector's), and a look at which program
            # holds a backup's lock or has a film open, which are other programs' own files.
            + 'CapabilityBoundingSet=CAP_SYS_RAWIO CAP_SYS_ADMIN CAP_DAC_READ_SEARCH CAP_SYS_PTRACE\n'
        )

    return {
        DRIVE_TEST['unit']: service('[Unit]\nDescription=NekoServer monthly test of each drive\n', '4h'),
        DRIVE_TEST['now_unit']: service(
            '[Unit]\nDescription=NekoServer test a drive now (from the dashboard)\n',
            'infinity',
            ' --request ' + DRIVE_TEST['request'],
        ),
        DRIVE_TEST_TIMER: '[Unit]\nDescription=NekoServer monthly test of each drive\n[Timer]\n'
        + f'OnCalendar={DRIVE_TEST_TIMES} {zone}\nPersistent=false\nUnit={DRIVE_TEST["unit"]}\n'
        + '[Install]\nWantedBy=timers.target\n',
    }


def units(data, code, config, port, interval, public=None, control=False):
    serve = str(code / "nekoserver-runtime") + " serve"
    collect = str(code / "nekoserver-runtime") + " collect"
    return {
        'nekoserver-dashboard-collect.service': '[Unit]\nDescription=NekoServer dashboard collection\n[Service]\nType=oneshot\nRuntimeDirectory=nekoserver-dashboard\nRuntimeDirectoryMode=0755\nRuntimeDirectoryPreserve=yes\nExecStart='
        + collect
        + CONFIG_FLAG
        + str(config)
        + ' --output /run/nekoserver-dashboard/status.json --state '
        + str(data / 'dashboard-state')
        # Its note of the drives' names, on the system drive: it must be there when the apps
        # drive is the one that is gone (known_drives.rs).
        + '\nStateDirectory=nekoserver-drives\nStateDirectoryMode=0700'
        + '\nTimeoutStartSec=180\n'
        + READS_ONLY
        + 'ReadWritePaths=/run/nekoserver-dashboard -'
        + str(data / 'dashboard-state')
        # AF_NETLINK: `ip` lists this PC's addresses, so a home-network address the router
        # took away is said on the page (collect.rs home_network) instead of "unknown".
        # Without CAP_NET_ADMIN that socket can only read: no link or address is changed.
        # AF_INET, to the computer's own loopback only: the VPN card's outside address is
        # read from gluetun's control server on 127.0.0.1 (download_vpn.rs outside_address).
        + '\nRestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET\nIPAddressDeny=any\nIPAddressAllow=localhost\n'
        + SERVICE_SANDBOX
        # Only what its readings need: the drives' SMART health (smartctl: raw commands to
        # a disk, and NVMe's admin commands), Btrfs's error counts (an admin call), and
        # the alerts' delivery record, which their own user keeps private.
        + 'CapabilityBoundingSet=CAP_SYS_RAWIO CAP_SYS_ADMIN CAP_DAC_READ_SEARCH\n',
        'nekoserver-dashboard-collect.timer': f'[Unit]\nDescription=NekoServer periodic dashboard collection\n[Timer]\nOnBootSec=15s\nOnUnitInactiveSec={interval}s\nUnit=nekoserver-dashboard-collect.service\n[Install]\nWantedBy=timers.target\n',
        SOCKET: '[Unit]\nDescription=NekoServer local dashboard port\n[Socket]\n'
        f'ListenStream=127.0.0.1:{port}\nAccept=no\nNoDelay=yes\n[Install]\nWantedBy=sockets.target\n',
        # Starts with the computer and comes back by itself if it ever stops.
        SERVICE: '[Unit]\nDescription=NekoServer local dashboard\nRequires='
        + SOCKET
        + '\nWants=nekoserver-dashboard-collect.service\nAfter=network.target '
        + SOCKET
        + ' nekoserver-dashboard-collect.service\nStartLimitIntervalSec=0\n[Service]\nType=simple\nDynamicUser=yes\nExecStart='
        + serve
        + ' --assets '
        + str(code / 'dashboard')
        # Each person's theme (the Themes page; preferences.rs): the one folder this
        # service may write in, systemd's own for it (under DynamicUser it is in
        # /var/lib/private, and the name in /var/lib is a link to it). Before --port: the
        # line ends with the port and the phone's address, which setup reads back.
        + f' --prefs /var/lib/private/{PREFS}'
        + f' --status /run/nekoserver-dashboard/status.json --port {port}'
        + (' --public-host ' + public if public else '')
        + f'\nStateDirectory={PREFS}\nStateDirectoryMode=0700'
        + '\nRestart=always\nRestartSec=3\n'
        + READS_ONLY
        + 'PrivateDevices=yes\nRestrictAddressFamilies=AF_INET AF_UNIX\nInaccessiblePaths=-/run/docker.sock -/var/run/docker.sock '
        + str(data)
        + ' '
        + str(config.parent)
        + ' -'
        + str(CONTROL_CONFIG)
        + '\n'
        # Only the control service's socket: changes are passed on, never made here.
        + ('SupplementaryGroups=' + CONTROL_GROUP + '\n' if control else '')
        + INSTALL_MULTI_USER,
    }


def control_group():
    try:
        grp.getgrnam(CONTROL_GROUP)
    except KeyError:
        subprocess.run(['groupadd', '--system', CONTROL_GROUP], capture_output=True, check=True, timeout=30)


def install_openrgb(log):
    """OpenRGB from Arch's own repository, plus the i2c driver it uses for memory and
    motherboard lights. False (lighting skipped) when it can't be installed."""
    if not OPENRGB_BINARY.exists():
        family = host.current()
        if not family.available('openrgb'):
            log('Lighting: this Linux does not offer OpenRGB, so the dashboard cannot control RGB lighting.')
            return False
        family.install(['openrgb'])
    if write_managed(
        I2C_MODULES,
        OWN_FILE_MARK + ': lets OpenRGB reach memory and motherboard lighting.\ni2c-dev\n',
        0o644,
        log,
    ):
        subprocess.run(['modprobe', 'i2c-dev'], capture_output=True, timeout=30, check=False)
    return True


# Said when the PIN was left empty on the accounts page before the approval.
NO_PIN_AHEAD = (
    'Dashboard: no PIN, as you chose. Fans and lights can be changed only on the server itself, and apps cannot be changed '
    'from the dashboard. To choose a PIN later, run setup again.'
)
NO_PIN_NOW = (
    'Dashboard: no PIN chosen. Fans and lights can be changed only on the server itself, and nothing about the apps can be '
    'changed from the dashboard: no restarts, updates, Ask Neko, media folders or backup cards. To choose a PIN, run  sudo '
    'bash install.sh  in a terminal on the server.'
)


def choose_pin(binary, log, ask=getpass.getpass):
    """Phones and tablets need a PIN to change fans and lights (the server itself
    doesn't), and app changes (restart or close, updates, Ask Neko, media folders, backup
    cards) need it everywhere (control.rs). Asked once; skipped
    without a keyboard. The control service keeps only a slow salted hash (a PIN from the
    accounts page is also in the account store)."""
    if (CONTROL_CONFIG / 'pin.json').exists():
        return False
    import account_store

    ahead = account_store.AHEAD.get('others', {})
    chosen = ahead.get('dashboard_pin')
    if chosen:
        # Chosen on the accounts page before the approval: set, nothing is asked.
        return save_pin(binary, log, chosen)
    if 'dashboard_pin' in ahead:
        # Left empty on the accounts page (no PIN is an answer there): not asked again in
        # the same setup. The next setup run offers it again on that page.
        log(NO_PIN_AHEAD)
        return False
    if not sys.stdin.isatty():
        log(NO_PIN_NOW)
        return False
    print(
        '\nChoose a PIN for the dashboard: 6 to 8 digits, not an easy one like 123456.\n'
        'With it you can change fans and lights from your phone or tablet, and change apps on any device: add, remove, restart or close them, '
        'install their updates, use Ask Neko, restore from backups, delete old backups, change media folders, drives and backup cards, and choose who can see the dashboard.\n'
        'Press Enter to go on without a PIN. Fans and lights can then be changed only on the server itself, and none of those '
        'app changes can be made on the dashboard.'
    )
    # In the setup window the PIN and its second entry are one page (hidden, checked to
    # match before they are sent); the terminal is asked twice.
    with setup_progress.password_page('Dashboard PIN', least=6, most=8, digits=True, optional=True):
        return asked_pin(binary, log, ask)


def asked_pin(binary, log, ask):
    """The PIN asked for and saved (choose_pin): True once one is saved."""
    import account_store

    for _ in range(3):
        pin = setup_progress.page_field('password', ask, 'PIN: ').strip()
        if not pin:
            log(NO_PIN_NOW)
            return False
        # The digits 0-9 only, as the control service accepts them (without re.ASCII,
        # \d and str.isdigit also take other scripts' digits, which it would refuse).
        if not re.fullmatch(r'\d{6,8}', pin, re.ASCII):
            print('A PIN is 6 to 8 digits (0-9).')
            continue
        if account_store.easy_pin(pin):
            print(account_store.EASY_PIN + '.')
            continue
        if setup_progress.page_field('again', ask, 'Confirm PIN: ').strip() != pin:
            print("The two PINs don't match. Try again.")
            continue
        if save_pin(binary, log, pin, said=print):
            return True
    log(NO_PIN_NOW)
    return False


def save_pin(binary, log, pin, said=None):
    """The PIN handed to the control service, which keeps only its slow salted hash: True
    once saved. A refusal is said (`said`, else the log)."""
    saved = subprocess.run(
        [str(binary), 'control', '--set-pin'],
        input=pin + '\n',
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )
    if saved.returncode:
        why = saved.stderr.strip() or 'no reason given'
        (said or log)(filled('That PIN was not accepted, so no PIN is saved. {why}', why=why))
        return False
    log('Dashboard: your PIN is saved.')
    return True


def runtime_binary():
    """The control program this release's dashboard step installs (it saves the PIN)."""
    return Path('/usr/local/lib/nekoserver-dashboard') / ('v' + VERSION) / native_runtime.NAME


def launcher(port):
    """A command that opens the dashboard: in Firefox when it is installed, because setup
    signs Firefox in to the apps (browser_signin), so an app opened from the dashboard is
    signed in; otherwise in its own window, without tabs or bars, in a Chromium-family
    browser's app mode; otherwise in the default browser."""
    import browser_signin

    url = f'http://127.0.0.1:{port}/'
    return (
        f'#!/bin/sh\n{OWN_FILE_MARK}: opens the dashboard.\n'
        f'url={url}\n'
        f'for browser in {" ".join(browser_signin.FIREFOXES)}; do\n'
        '  if command -v "$browser" >/dev/null 2>&1; then exec "$browser" --new-window "$url"; fi\n'
        'done\n'
        'for browser in chromium google-chrome-stable google-chrome brave microsoft-edge-stable vivaldi-stable; do\n'
        '  if command -v "$browser" >/dev/null 2>&1; then exec "$browser" --app="$url" --class=NekoServer; fi\n'
        'done\n'
        'exec xdg-open "$url"\n'
    )


def desktop_entry(code):
    return (
        '[Desktop Entry]\nType=Application\nName=NekoServer Dashboard\nComment=Your home server: apps, backups, hardware and sensors\n'
        f'Exec={LAUNCHER}\nIcon={code / "dashboard" / "icon-512.png"}\nTerminal=false\nCategories=System;Monitor;\nStartupWMClass=NekoServer\n{MANAGED}\n'
    )


# The ownership mark's words found anywhere in a file NekoServer wrote (a launcher's or a module
# file's comment line, after other lines): a format, as OWN_FILE_MARK.
OWN_MARK_WORDS = OWN_FILE_MARK.removeprefix('# ')


def write_managed(path, text, mode, log):
    """Write a file NekoServer owns; one someone else made at that place is kept."""
    path = safe_path(path)
    if (
        path.exists()
        and OWN_MARK_WORDS not in path.read_text(errors='replace')
        and MANAGED not in path.read_text(errors='replace')
    ):
        log(f'Dashboard: {path} is your own file, so setup leaves it as it is.')
        return False
    if not path.exists() or path.read_text() != text:
        atomic_write(path, text, mode)
    return True


COLLECTOR_SETTINGS = Path('/etc/nekoserver-dashboard/config.json')


def placed_on_other_drives(cfg):
    """What the collector is told of a drive beyond the two that something is placed on:
    which kinds of files and which apps are on it, so the drive has a card of
    its own. Nothing on a server with no such drive, which keeps the file it had."""
    from neko_common import drives_in_use

    if not drives_in_use(cfg):
        return {}
    import placement

    return {
        'locations': {k: v for k, v in (cfg.get('locations') or {}).items() if isinstance(v, str)},
        'installed': placement.apps_elsewhere(cfg),
    }


# What the dashboard's collector and control service read of the settings' "maintenance",
# with setup's defaults (modules/maintenance.py): the weekly update night's day, which
# "Install at the next update night" names (control.rs update_night); which system updates
# the nights install by themselves, said on the Updates page's System tab (system_update.rs
# wanted); how many days an update waits before the night installs it, which the Updates
# page counts its "installs from" dates with, and whether the night upgrades NekoServer by
# itself (updates.rs settle_days, auto_upgrade). A key left out here is read as its
# default, whatever the owner chose.
COLLECTOR_MAINTENANCE = {
    'update_day': 'Wed',
    'security_updates': True,
    'system_updates_monthly': True,
    'settle_days': 7,
    'nekoserver_auto_upgrade': True,
}


def own_archive_folder(cfg):
    """{'archive_dir': the photo archive's folder} when the settings name one of their own: the
    page looks there for the photo copies (runtime backup_here.rs). Else nothing."""
    folder = cfg.get('photos', {}).get('archive_dir', native_runtime.ARCHIVE_DIR)
    return {} if folder == native_runtime.ARCHIVE_DIR else {'archive_dir': folder}


def collector_settings(cfg, smart, interval=60, not_here=None):
    """What the dashboard collector reads, including the fingerprint of the settings an
    acceptance report must match. `not_here`: the parts of setup's first page this PC
    can't have, with why (add_apps.not_here_reasons, each an add_apps.NotHere), for the Add apps page."""
    clean = {k: cfg[k] for k in ('data_mount', 'media_mount', 'external_backup_mount', 'storage')}
    clean.update(placed_on_other_drives(cfg))
    # Where each kind of files is, with two drives too: the Drives page shows it from here
    # (storage.rs data_kinds). A server with no places of its own keeps the file it had.
    places = {k: v for k, v in (cfg.get('locations') or {}).items() if isinstance(v, str)}
    if places:
        clean['locations'] = places
    from neko_common import made_folders

    made = made_folders(cfg)
    if made:
        # A drive holding only a folder the Media folders page made has a card of its own
        # too, and is said when it is away (collect.rs: common::drives_watched).
        clean['placement'] = made
    clean['media'] = {'services': media_services(cfg)}
    # Whether any media group is on, and each group once one has an answer of its own (a
    # server with none keeps the file it had: "wanted" alone says it all).
    clean['media_apps'] = {'wanted': media_apps_wanted(cfg)}
    own = cfg.get('media_apps') if isinstance(cfg.get('media_apps'), dict) else {}
    if any(isinstance(own.get(group), bool) for group in MEDIA_GROUPS):
        clean['media_apps'].update({group: media_group(cfg, group) for group in MEDIA_GROUPS})
    for switch in FINDING.values():
        if isinstance(own.get(switch), bool):
            clean['media_apps'][switch] = own[switch]  # "Also find and download new ones", switched by hand
    clean['photos'] = {
        'deploy_immich': immich_wanted(cfg),
        'archive_interval_minutes': cfg.get('photos', {}).get('archive_interval_minutes', 60),
        'backup_schedule': photo_schedule(cfg),
        # The USB drive now: checksum results made on another one are not shown as its own.
        'external_backup_uuid': cfg.get('photos', {}).get('external_backup_uuid', ''),
    }
    if cfg.get('photos', {}).get('external_backup_wanted') is False:
        clean['photos']['external_backup_wanted'] = False  # the weekly copy left out by choice
    clean['photos'].update(own_archive_folder(cfg))
    # Whether the nightly music backup runs, by the rule its schedule is made by: the page would
    # call it off from the switch alone while music on a drive of its own, or a folder of the
    # person's, is copied each night.
    clean['music'] = {'backup_enabled': music_backed_up(cfg)}
    clean['monitoring'] = {
        'enabled': cfg.get('monitoring', {}).get('enabled', True),
        'interval_minutes': cfg.get('monitoring', {}).get('interval_minutes', 60),
    }
    clean['dashboard'] = {'smart_interval_seconds': smart, 'interval_seconds': interval}
    # Who may see the dashboard beside the server's own account (runtime owners.rs). No
    # "owners" at all means that the owner has not chosen yet, which the page asks about.
    if 'owners' in cfg.get('dashboard', {}):
        clean['dashboard']['owners'] = owner_logins(cfg)
    if cfg.get('dashboard', {}).get('remote', True) is not True:
        clean['dashboard']['remote'] = False
    maintenance = cfg.get('maintenance') if isinstance(cfg.get('maintenance'), dict) else {}
    clean['maintenance'] = {key: maintenance.get(key, default) for key, default in COLLECTOR_MAINTENANCE.items()}
    clean['heartbeat'] = {'interval_seconds': cfg.get('heartbeat', {}).get('interval_seconds', 300)}
    clean['runtime'] = {'backend': cfg.get('runtime', {}).get('backend')}
    clean['gateway'] = {k: cfg.get('gateway', {}).get(k) for k in ('services', 'lan_ip', 'lan_cidr')}
    clean['nextcloud'] = {'enabled': nextcloud_enabled(cfg)}
    cards = cards_settings(cfg)
    if cards:
        clean['cards'] = cards  # backup cards switched on: the Backups page shows the set
    if nest_enabled(cfg):
        clean['nest'] = {'enabled': True}  # Family Nest switched on: the page is shown
    # The TV step's choice (guided_setup.wanted saves it as tv.wanted): with its report on the
    # SSD, it decides whether the page offers Steam Big Picture.
    clean['tv'] = {'wanted': cfg.get('tv', {}).get('wanted')}
    # The AI assistant's choice (also guided_setup.wanted): its tile is shown only when wanted.
    assistant = cfg.get('assistant', {})
    clean['assistant'] = {'wanted': assistant.get('wanted') is True if isinstance(assistant, dict) else False}
    clean['acceptance_scope'] = scope_digest(cfg)
    # The Add apps page: setup's first page in its own words, and what each part needs.
    import add_apps

    clean['add_apps'] = add_apps.catalogue(cfg, not_here)
    # The zone the schedules were written in, and whether it is this PC's own ("auto"): the
    # page says so when this PC's zone was changed since.
    clean['timezone'] = {'zone': host_timezone(cfg), 'follows_this_pc': chosen_timezone(cfg) is None}
    # The profiles an acceptance run may name (config.json), for the collector to check.
    clean['acceptance_profiles'] = sorted(
        name for name in cfg.get('profiles', {}) if re.fullmatch(r'[a-z_]{1,40}', name)
    )
    return clean


def with_public_host(unit, public):
    """The web service's definition with its Tailscale name set (or removed)."""
    lines = unit.split('\n')
    for i, line in enumerate(lines):
        if line.startswith(EXEC_START) and ' serve ' in line:
            plain = re.sub(r' --public-host \S+', '', line)
            lines[i] = plain + (' --public-host ' + public if public else '')
    return '\n'.join(lines)


def refresh_public_host(cfg, log, unit_path=None):
    """Remote access set up after the dashboard: the web service must also answer its
    Tailscale name, or the phone gets E41. Rewritten and restarted only on a change."""
    unit_path = unit_path or SERVICE_UNIT
    if not unit_path.is_file():
        return False
    current = unit_path.read_text()
    if not current.startswith(MANAGED_UNIT):
        return False
    wanted = with_public_host(current, tailnet_name(cfg, public_host_of(current)))
    if wanted == current:
        return False
    atomic_write(unit_path, wanted, 0o644)
    systemctl('daemon-reload', timeout=30)
    systemctl('restart', SERVICE)
    log('Dashboard: its Tailscale address works now too.')
    return True


def refresh(cfg, log, target=None):
    """After every setup step: settings chosen after the dashboard step (TV, heartbeat,
    remote access, ...) are part of its fingerprint, so its collector settings are
    written again from the final configuration, and the web service learns a Tailscale
    name set up later. Nothing happens when the dashboard is not installed."""
    target = target or COLLECTOR_SETTINGS
    if not target.is_file():
        return False
    refresh_public_host(cfg, log)
    _port, interval, smart = options(cfg)
    import add_apps

    wanted = collector_settings(cfg, smart, interval, add_apps.not_here_reasons(cfg))
    try:
        current = json.loads(target.read_text())
    except (OSError, ValueError):
        current = None
    if current == wanted:
        return False
    atomic_json(target, wanted)
    log('Dashboard: brought up to date with your choices.')
    return True


def replaceable(path, payloads):
    """The runtime copy NekoServer put here itself (its build record beside it names exactly
    that build), and that record: a runtime built again from other sources replaces them,
    as native_runtime.deploy does for every other copy. A record beside a copy that is
    this release's runtime already is refreshed too. Any other file that differs is
    someone's own change and stays."""
    runtime = path.parent / native_runtime.NAME
    if path.name == native_runtime.NAME:
        return native_runtime.recorded_copy(path)
    if path.name != native_runtime.NAME + native_runtime.RECORD_SUFFIX:
        return False
    return (
        not runtime.exists() or runtime.read_bytes() == payloads.get(runtime) or native_runtime.recorded_copy(runtime)
    )


def record_payload(project):
    """The runtime's build record, installed beside the dashboard's copy as beside every
    copy native_runtime.deploy makes."""
    return (Path(project) / 'runtime/build.json').read_bytes()


CLOSED_TO_DASHBOARD = (
    'The account the dashboard runs as cannot open {path}, so the dashboard cannot start and this part of setup stops here. Open it with  '
    'sudo chmod o+rx {path} , then run setup again.'
)


def check_payloads(payloads):
    for path, payload in payloads.items():
        safe_path(path)
        if not path.exists():
            continue
        if path.read_bytes() != payload and not replaceable(path, payloads):
            raise RuntimeError(
                f'The installed dashboard has another copy of {path} than this release has, though both are the same version. '
                'Setup does not overwrite it, so this part of setup stops here. If you do not need that copy, move its folder away with  '
                f'sudo mv {path.parent} {path.parent}.old , then run setup again.'
            )
        if path.name == native_runtime.NAME and path.stat().st_mode & 0o005 != 0o005:
            raise RuntimeError(filled(CLOSED_TO_DASHBOARD, path=technical(str(path))))


def check_folders(folders):
    for folder in folders:
        safe_path(folder)
        if folder.exists() and (not folder.is_dir() or folder.stat().st_mode & 0o005 != 0o005):
            raise RuntimeError(filled(CLOSED_TO_DASHBOARD, path=technical(str(folder))))


def check_existing(payloads, definitions, folders):
    """Stop before changing anything when files, units or folders someone else changed
    are in the way."""
    check_payloads(payloads)
    check_units(definitions, 'dashboard')
    check_folders(folders)


def install_smart(cfg):
    if not cfg.get('dashboard', {}).get('install_smartmontools', True) or shutil.which('smartctl'):
        return
    family = host.current()
    if not family.available('smartmontools'):
        raise RuntimeError(
            'Your Linux does not offer smartmontools now, which NekoServer needs to watch the health of your drives. Update the '
            'system as usual, then run setup again.'
        )
    family.install(['smartmontools'])


def lights_need(log):
    """The program RGB lighting needs that this Linux does not offer, by its name, or None
    when all it needs is there (OpenRGB is installed for it)."""
    if not socket_proxyd():
        log(
            'Lighting: this Linux lacks systemd-socket-proxyd, which NekoServer needs to keep other programs away from OpenRGB, '
            'so the dashboard cannot control RGB lighting.'
        )
        return 'systemd-socket-proxyd'
    return None if install_openrgb(log) else 'openrgb'


def prepare_control(
    code,
    definitions,
    lighting,
    log,
    fans=True,
    data=None,
    settings=None,
    cards=False,
    nest=False,
    vpn=False,
    streaming=False,
):
    """The control group and OpenRGB; lighting is left out when OpenRGB, or systemd's
    socket proxy that leads to it, can't be had. Returns whether lighting is on."""
    control_group()
    missing = lights_need(log) if lighting else None
    if not missing:
        return lighting
    for unit in LIGHTING_UNITS:
        definitions.pop(unit, None)
    definitions.update(
        control_units(
            code,
            False,
            fans,
            data,
            settings=settings,
            cards=cards,
            nest=nest,
            vpn=vpn,
            streaming=streaming,
            lights_missing=missing,
        )
    )
    return False


def write_files(folders, payloads, definitions):
    for folder in folders:
        if not folder.exists():
            folder.mkdir(parents=True, mode=0o755)
            folder.chmod(0o755)
    for path, payload in payloads.items():
        if not path.exists() or (path.read_bytes() != payload and replaceable(path, payloads)):
            atomic_write(path, payload, 0o755 if path.name == native_runtime.NAME else 0o644)
    selinux_policy.relabel([path for path in payloads if path.name == native_runtime.NAME])
    write_units(definitions)


def systemctl(*args, timeout=60):
    subprocess.run(['systemctl', *args], capture_output=True, check=True, timeout=timeout)


# Fans NekoServer took over but couldn't hand back are recorded here (kept on stop).
CONTROL_JOURNALS = (
    Path('/run/nekoserver-control/originals.json'),
    Path('/run/nekoserver-control/originals-detect.json'),
)


def stop_control(units):
    """Fan and light control (or just lighting) switched off: the services must really
    stop, and when fan control stops every fan must be back with the motherboard,
    before setup carries on."""
    result = subprocess.run(
        ['systemctl', 'disable', '--now', *units], capture_output=True, text=True, timeout=CONTROL_WAIT, check=False
    )
    if result.returncode:
        raise RuntimeError(
            filled(
                'Setup could not switch off fan and light control, so this part of setup stops here. To see why, run  {command} , '
                'then run setup again. systemctl said: {said}',
                command=technical('systemctl status ' + ' '.join(units)),
                said=technical((result.stderr or '').strip()[:200]),
            )
        )
    for unit in units:
        if subprocess.run(['systemctl', 'is-active', '--quiet', unit], timeout=30, check=False).returncode == 0:
            raise RuntimeError(
                f'{unit} is still running after setup switched it off, so this part of setup stops here. To see why, run  '
                f'systemctl status {unit} , then run setup again.'
            )
    # Fan records are only left over when the fan service itself stopped: while it runs
    # (lighting switched off on its own) they belong to the fans it still controls.
    if CONTROL in units and any(p.exists() for p in CONTROL_JOURNALS):
        raise RuntimeError(
            'Fan control stopped, but the motherboard did not take back control of some fans. Check that the fans turn, '
            'then run  sudo systemctl start nekoserver-control.service , which keeps trying to hand them back, or restart '
            'the server.'
        )


def fans_handed_back(wait=15):
    """True once no fan record is left (the service removes each record as the fan goes
    back to the motherboard); checked for up to `wait` seconds."""
    for _ in range(wait * 2):
        if not any(p.exists() for p in CONTROL_JOURNALS):
            return True
        time.sleep(0.5)
    return False


def network_of(pid):
    """The network namespace a process is in (None when it can't be told)."""
    try:
        return os.readlink(f'/proc/{pid}/ns/net')
    except OSError:
        return None


def main_pid(unit):
    result = subprocess.run(
        ['systemctl', 'show', '--property=MainPID', '--value', unit],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    value = (result.stdout or '').strip()
    return int(value) if result.returncode == 0 and value.isdecimal() and value != '0' else None


def openrgb_private(wait=10, sleep=time.sleep):
    """False only when OpenRGB runs and is still in the computer's own network after a
    few seconds (systemd moves it into its private one just after starting it)."""
    for _ in range(wait):
        pid = main_pid(OPENRGB)
        own = network_of(pid) if pid else None
        if own is None or own != network_of(1):
            return True
        sleep(0.5)
    return False


def check_openrgb_private(log):
    """OpenRGB must be in its own network, never the computer's: there any program
    could reach it (and skip the PIN). If it is not, it is stopped."""
    if openrgb_private():
        return True
    subprocess.run(['systemctl', 'stop', PROXY_SOCKET, PROXY, OPENRGB], capture_output=True, timeout=60, check=False)
    log(
        'Lighting: OpenRGB did not get a private network of its own, so it was stopped and lighting is off for now. '
        'Restart this server and run setup again; if this stays, set "rgb": false under "dashboard" in my-config.json'
    )
    return False


def make_control_folders(data, cards=False, nest=False):
    """The folders on the SSD the control service writes to, made before it starts: the
    version chosen with "Install at the next update night", the backup cards' set and the
    Family Nest page's requests and settings. systemd leaves out of ReadWritePaths a folder
    that is not there when the service starts, and the service can't write there until it
    starts again, so each is made first (the daily update check, the Backup cards page and
    the Family Nest step would make them only later)."""
    names = ['backups', UPDATES_FOLDER] + [
        SHARED[part]['folder'] for part, on in (('cards', cards), ('nest', nest)) if on
    ]
    for name in names:
        safe_path(Path(data) / name).mkdir(mode=0o700, exist_ok=True)


def restart_control(log):
    """The control service started again, when it runs, so that what changed after it
    started counts: a folder made since becomes one it may write to (ReadWritePaths), and
    a PIN chosen since is read. Returns whether it was; a server whose dashboard is not set
    up yet has no control service to restart."""
    if not (SYSTEMD_UNITS / CONTROL).exists():
        return False
    result = subprocess.run(
        ['systemctl', 'try-restart', CONTROL], capture_output=True, text=True, timeout=CONTROL_WAIT, check=False
    )
    if result.returncode:
        log(
            "Setup could not restart the dashboard's control service, so the dashboard does not know yet what setup changed. "
            f'Run  sudo systemctl restart {CONTROL} . systemctl said: {(result.stderr or "").strip()[:200]}'
        )
        return False
    return True


def start_control(started, log):
    """Stop the control service and lighting together, then start them in order:
    OpenRGB (it creates its private network), the socket that leads to it, then the
    control service. Restarting them one at a time could leave an old namespace in use
    (OpenRGB on the computer's own network, or the control service in OpenRGB's) until
    the computer restarts. Stopping the control service
    waits for an app restart it is in the middle of."""
    systemctl('stop', *[u for u in (CONTROL, *LIGHTING_UNITS) if u in started], timeout=CONTROL_WAIT)
    for unit in (OPENRGB, PROXY_SOCKET, CONTROL):
        if unit in started:
            systemctl('enable', '--now', unit)
    if OPENRGB in started:
        check_openrgb_private(log)


def start_services(definitions, code, control, log, fans=True):
    systemctl('daemon-reload', timeout=30)
    systemctl('start', 'nekoserver-dashboard-collect.service', timeout=190)
    started = [u for u in (*LIGHTING_UNITS, CONTROL) if u in definitions]
    stopped = [
        u for u in (CONTROL, PROXY_SOCKET, PROXY, OPENRGB) if u not in definitions and (SYSTEMD_UNITS / u).exists()
    ]
    if stopped:
        stop_control(stopped)
    if control:
        CONTROL_CONFIG.mkdir(mode=0o700, exist_ok=True)
        choose_pin(code / native_runtime.NAME, log)
    # The port first (a changed port needs the socket made again, with the dashboard off).
    systemctl('stop', SERVICE)
    systemctl('enable', SOCKET)
    systemctl('restart', SOCKET)
    for unit in ('nekoserver-dashboard-collect.timer', SERVICE):
        systemctl('enable', '--now', unit)
    if MEDIA_OVERFLOW_TIMER in definitions:
        systemctl('enable', '--now', MEDIA_OVERFLOW_TIMER)
    if DRIVE_TEST_TIMER in definitions:
        systemctl('enable', '--now', DRIVE_TEST_TIMER)
    if started:
        start_control(started, log)
    resume = SHARED.get('storage_jobs', {}).get('resume')
    for unit in (resume, REMOVE_RESUME):
        if unit in definitions:
            systemctl('enable', unit)
    systemctl('restart', SERVICE)
    # Fan control switched off: the restart handed every fan back (or the service keeps
    # trying, at full speed meanwhile). Setup says so instead of carrying on. The service
    # hands them back as it starts, so it gets a moment to do so.
    if CONTROL in started and not fans and not fans_handed_back():
        raise RuntimeError(
            'Fan control is switched off, but the motherboard did not take back control of some fans. NekoServer keeps trying. '
            'Check that the fans turn, then run  sudo systemctl restart nekoserver-control.service , or restart the server.'
        )


def asset_payloads(project, code):
    """The dashboard page's files from a release folder (this one, or the copy preserved
    on the SSD for reinstalling), keyed by where they are installed."""
    return {code / 'dashboard' / name: (project / 'dashboard' / name).read_bytes() for name in ASSETS}


# Where fan curves (and lighting, when it is on) are set.
FANS_AND_LIGHTS = 'Fans & lights: set fan curves and RGB lighting on the dashboard\'s "Fans & lights" page.'
FANS_ONLY = 'Fans & lights: set fan curves on the dashboard\'s "Fans & lights" page.'


def run(ctx):
    port, interval, smart = options(ctx.config)
    if not ctx.apply:
        ctx.log('This run only looked: the dashboard was not installed or changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    if not shutil.which('systemctl') or platform.system() != 'Linux':
        raise RuntimeError('This Linux does not run systemd (systemctl is missing), and the dashboard needs it.')
    cfg = ctx.config
    data = mount_path(cfg['data_mount'])
    project = Path(__file__).resolve().parents[1]
    port = choose_port(ctx, port)
    verify_storage(cfg)
    code = safe_path(Path('/usr/local/lib/nekoserver-dashboard') / ('v' + VERSION))
    config = safe_path(COLLECTOR_SETTINGS)
    payloads = asset_payloads(project, code)
    payloads[code / native_runtime.NAME] = native_runtime.payload(project, cfg)
    payloads[code / (native_runtime.NAME + native_runtime.RECORD_SUFFIX)] = record_payload(project)
    cards = cards_enabled(cfg)
    if cards:
        # The release's restore tool, beside the control service: enrolment writes it
        # onto every backup card (runtime cards/page.rs).
        payloads[code / SHARED['cards']['restore_tool']] = (project / 'neko_restore.py').read_bytes()
    public = tailnet_name(cfg, public_host_of(installed_unit()))
    control, lighting = control_options(cfg)
    # The control service always runs: app controls need it even with fan control off.
    definitions = units(data, code, config, port, interval, public, True)
    # The settings file setup runs from (the Media folders page saves its changes there too).
    settings = setup_file(data, getattr(ctx, 'original_config_path', None))
    nest = nest_enabled(cfg)
    vpn = bool(data) and downloads_on(cfg)
    if vpn:
        # Made here, private to root: systemd lets the service write only to a folder that
        # is there when it starts.
        ensure_directory(vpn_folder(data), 0o700)
    streaming = bool(data) and streaming_on(cfg)
    if streaming:
        # The same for the folder the pasted TMDB key waits in.
        ensure_directory(streaming_key_folder(data), 0o700)
    definitions.update(
        control_units(
            code, lighting, control, data, settings=settings, cards=cards, nest=nest, vpn=vpn, streaming=streaming
        )
    )
    definitions.update(drive_test_units(code, config, host_timezone(cfg)))
    folders = (code.parent, code, code / 'dashboard')
    check_existing(payloads, definitions, folders)
    install_smart(cfg)
    lighting = prepare_control(
        code, definitions, lighting, ctx.log, control, data, settings, cards, nest, vpn, streaming
    )
    write_files(folders, payloads, definitions)
    import add_apps

    atomic_json(config, collector_settings(cfg, smart, interval, add_apps.not_here_reasons(cfg)))
    safe_path(data / 'dashboard-state').mkdir(mode=0o700, exist_ok=True)
    make_control_folders(data, cards, nest)
    start_services(definitions, code, True, ctx.log, fans=control)
    if not answers(port):
        raise RuntimeError(
            f'The dashboard did not start (no answer on port {port}). Your apps are not affected. Run setup again. If this comes '
            f'back, its log says why:  sudo journalctl -u {SERVICE} -n 30'
        )
    write_managed(LAUNCHER, launcher(port), 0o755, ctx.log)
    write_managed(DESKTOP_ENTRY, desktop_entry(code), 0o644, ctx.log)
    ctx.log(f'The dashboard is running. On this server it opens at http://127.0.0.1:{port}/ .')
    if control:
        ctx.log(FANS_AND_LIGHTS if lighting else FANS_ONLY)
    ctx.log(
        'On the dashboard, right-click an app on the Apps page, or a program on the Processes page, to restart or close it. It '
        'asks for your PIN.'
    )
    ctx.log(
        'To open it in a window of its own, choose NekoServer Dashboard in the app menu. On a phone or tablet, use "Install '
        'app" or "Add to Home Screen" in the browser menu.'
    )
    if public:
        ctx.log(f'The dashboard on your phone, with Tailscale on: https://{public}:8448/')
