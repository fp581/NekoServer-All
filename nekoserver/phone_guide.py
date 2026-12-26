"""Phone setup for each everyday app, and a local page with QR codes for their addresses.

Used by the installer's guided phone steps. Usernames come from the private account
store; passwords are never printed or written to the page.
"""

import html
from pathlib import Path
import shlex
import shutil
import subprocess

from guided_setup import PAGE_ROOT
import host
from neko_common import VERSION, atomic_write, navidrome_login
from translatable import as_given, filled, technical

PAGE = PAGE_ROOT / 'phone-setup.html'
SHOW_TOOL = 'account-setup.py'


def show_command(config, app):
    """The command that puts one app's login on the PC's screen (text and QR code), from
    the copy of this release kept on the SSD, so it still works once the downloaded
    folder is gone. Typing a 32-letter password read from a file is where phones fail."""
    tool = Path(config.get('data_mount', '/srv/nekoserver')) / 'installer/releases' / ('v' + VERSION) / SHOW_TOOL
    return technical(filled(SHOW_LOGIN, tool=shlex.quote(str(tool)), login=login_of(config, app)))


SHOW_LOGIN = 'sudo python3 {tool} show {login}'  # a command: never reworded or translated
TAILSCALE_DOWNLOAD = 'https://tailscale.com/download'

# Which login each app uses on the phone (account_store keys). Navidrome's is the
# administrator on a server set up with 0.50.0 or later, and the non-admin "listener" on
# one set up before (login_of, neko_common.navidrome_login).
LOGIN = {
    'jellyfin': 'jellyfin',
    'seerr': 'seerr',
    'immich': 'immich',
    'navidrome': 'navidrome_listener',
    'nextcloud': 'nextcloud',
}


def login_of(config, app):
    """The saved login the person signs in to `app` with."""
    return navidrome_login(config) if app == 'navidrome' else LOGIN[app]


OPEN_APP = 'Install the app and open it.'
# Navidrome's sign-in step on a server set up before 0.50.0, which has two logins.
MUSIC_SIGN_IN_BEFORE = (
    'Sign in with your Navidrome music account, the "listener". This server has two Navidrome logins: the '
    'listener, which is not an administrator and which phones set up so far use, and the administrator, for '
    'managing Navidrome in a browser ({administrator}). Playlists and favourites belong to the login that made '
    'them, so a phone that moves to the administrator starts without them.'
)

# Where each phone app is, in the phone's own store: the setup window and the phone page
# show a QR code of it, one for an iPhone and one for an Android phone.
APP_STORE = 'https://apps.apple.com/app/'
GOOGLE_PLAY = 'https://play.google.com/store/apps/details?id='
TAILSCALE_STORES = {
    'iphone': ('Tailscale', APP_STORE + 'tailscale/id1470499037'),
    'android': ('Tailscale', GOOGLE_PLAY + 'com.tailscale.ipn'),
}

APPS = {
    # Streamyfin is the app for watching: it plays what Jellyfin has, and its own
    # search finds films and shows the server does not have yet and asks Seerr for them
    # (streamyfin_plugin gives every phone Seerr's address). Jellyfin's own phone app
    # still works with the same address and login.
    'jellyfin': {
        'title': 'Jellyfin: films and shows',
        'iphone': 'Streamyfin (App Store)',
        'android': 'Streamyfin (Google Play)',
        'stores': {
            'iphone': ('Streamyfin', APP_STORE + 'streamyfin/id6593660679'),
            'android': ('Streamyfin', GOOGLE_PLAY + 'com.fredrikburmester.streamyfin'),
        },
        'sign_in': 2,  # the step that signs in: the login is said just before it
        'steps': [
            OPEN_APP,
            'Enter {address} as the server URL and tap "Connect".',
            'Sign in with your Jellyfin username and password.',
            'Play a short video to check it works.',
            'A film or show you do not have yet: open Search and choose "Discover", find it and tap "Request". '
            'It downloads by itself and appears in the app. (No "Discover" there? In Streamyfin open Settings > '
            'Plugins > Seerr and sign in.)',
        ],
    },
    'seerr': {
        'title': 'Seerr: request films and shows',
        'iphone': 'No app needed: use Safari',
        'android': 'No app needed: use Chrome',
        'sign_in': 1,
        'steps': [
            'Open {address} in your phone\'s browser.',
            'Sign in with your Seerr email address and password.',
            'Add it to your home screen: in Safari tap Share > "Add to Home Screen"; '
            'in Chrome tap the menu > "Add to Home screen".',
        ],
    },
    'immich': {
        'title': 'Immich: photo and video backup',
        'iphone': 'Immich (App Store)',
        'android': 'Immich (Google Play)',
        'stores': {
            'iphone': ('Immich', APP_STORE + 'immich/id1613945652'),
            'android': ('Immich', GOOGLE_PLAY + 'app.alextran.immich'),
        },
        'sign_in': 2,
        'steps': [
            OPEN_APP,
            'In "Server Endpoint URL" enter {address} and tap "Next".',
            'Sign in with your Immich email address and password.',
            'Allow access to your photos when the phone asks.',
            'Tap the cloud icon at the top, choose the albums to back up (e.g. Recents), '
            'and turn backup on. Optionally allow backup on mobile data.',
            # The phone decides when an app may work in the background (Immich's
            # "Automatic backup" page): a first backup of thousands of photos left to the
            # background crawls or stops, and a battery-saving Android never runs it.
            'Keep Immich open, on Wi-Fi and charging, until the first backup is done (thousands of photos take '
            'hours). For later backups in the background: iPhone, Settings > General > Background App Refresh, on '
            'for Immich; Android, Settings > Apps > Immich > Battery, "Unrestricted".',
        ],
    },
    'navidrome': {
        'title': 'Navidrome: music',
        'iphone': 'Amperfy (App Store)',
        'android': 'Substreamer or Ultrasonic (Google Play)',
        'stores': {
            'iphone': ('Amperfy', APP_STORE + 'amperfy-music/id1530145038'),
            'android': ('Substreamer', GOOGLE_PLAY + 'com.ghenry22.substream2'),
        },
        'sign_in': 2,
        'steps': [
            OPEN_APP,
            'Add a server: enter {address} as the server URL.',
            'Sign in with your Navidrome username and password.',
            'Play a song to check it works.',
        ],
    },
    'nextcloud': {
        'title': 'Nextcloud: your files',
        'iphone': 'Nextcloud (App Store)',
        'android': 'Nextcloud (Google Play)',
        'stores': {
            'iphone': ('Nextcloud', APP_STORE + 'nextcloud/id1125420102'),
            'android': ('Nextcloud', GOOGLE_PLAY + 'com.nextcloud.client'),
        },
        'sign_in': 2,
        'steps': [
            'Install the app and tap "Log in".',
            'Enter {address} and continue.',
            'A login page opens: sign in with your Nextcloud username and password, then tap "Grant access".',
            'Optional: turn on "Auto upload" for your camera folder.',
        ],
    },
    'dashboard': {
        'title': 'Dashboard: how your server is doing',
        'iphone': 'Safari (no app needed)',
        'android': 'Chrome (no app needed)',
        'steps': [
            'Open {address} in the phone browser.',
            'Add it to your home screen (Share, then "Add to Home Screen"; or the menu, then "Add to home screen").',
            'It shows drives, apps, backups and alerts. Changing fans and lights, or restarting an app, asks for the dashboard PIN you chose in setup.',
        ],
    },
}


def steps_of(config, app):
    """The app's steps on the phone. Navidrome's sign-in step names both logins on a
    server set up before 0.50.0, where the phone's login is not the administrator."""
    steps = list(APPS[app]['steps'])
    if app == 'navidrome' and login_of(config, app) != 'navidrome':
        tool = show_command(config, app).rsplit(' ', 1)[0]
        steps[2] = MUSIC_SIGN_IN_BEFORE.format(administrator=tool + ' navidrome')
    return steps


def username(config, app):
    """The saved username for an app's phone login, or None if not set up yet."""
    try:
        import account_store

        entry = account_store.get(config, login_of(config, app))
        return entry['username'] if entry else None
    except (ImportError, OSError, RuntimeError, KeyError):
        return None


def login_lines(config, app, page=False):
    """Where this app's login comes from: the username, and the command that shows the
    password on the PC's screen. The password itself is never printed here or put on
    the page (the page is readable by every account on this PC)."""
    if app not in LOGIN:
        return []
    user = username(config, app)
    command = show_command(config, app)
    if page:
        named = filled(PAGE_USERNAME, user=as_given(user)) if user else PAGE_NO_USERNAME
        return [named, filled(PAGE_PASSWORD, command=command)]
    if user:
        return [filled(TERMINAL_LOGIN, user=as_given(user), command=command)]
    return [filled(TERMINAL_PASSWORD, command=command)]


# Where an app's login comes from (login_lines): on the phone page, and in the terminal.
PAGE_USERNAME = 'Username: {user}'
PAGE_NO_USERNAME = 'Username and password: shown by the command below.'
PAGE_PASSWORD = (
    "Password: on the server, open a terminal (Ctrl+Alt+T) and run  {command}  It shows the password on the server's "
    'screen, with a QR code to scan.'
)
TERMINAL_LOGIN = (
    "Your login is {user}. To see the password on the server's screen (with a QR code you can scan), open a second "
    'terminal on the server (Ctrl+Alt+T) and run:  {command}'
)
TERMINAL_PASSWORD = (
    "To see the password on the server's screen (with a QR code you can scan), open a second terminal on the server "
    '(Ctrl+Alt+T) and run:  {command}'
)


def with_login(steps, login, app):
    """The login lines go just before the step that signs in (the app's `sign_in`), so they
    are read first; after the steps of an app with none."""
    at = APPS[app].get('sign_in', len(steps))
    return [*steps[:at], *login, *steps[at:]]


# Where a step says the app's address ({address} in its words): the terminal names it there,
# the phone page shows it above the steps with its QR code.
ADDRESS_HERE = 'this server address: '
ADDRESS_ABOVE = 'the address above'


def with_address(steps, address):
    """The steps with `address` where they say the app's address."""
    return [step.replace('{address}', address) for step in steps]


def instructions(config, app, url, asks=True):
    """Console steps for one app on the phone. `asks`: the step ends in a question of its
    own (it does not when the phone steps are one part with one question at the end)."""
    info = APPS[app]
    steps = with_address(steps_of(config, app), ADDRESS_HERE + url)
    lines = [
        filled(PHONE_APPS, iphone=info['iphone'], android=info['android']),
        'On the phone, make sure Tailscale is on.',
        *with_login(steps, login_lines(config, app), app),
    ]
    return lines + (['Return here and answer yes once it works on the phone.'] if asks else [])


def window_step(config, app, url):
    """An app's phone step as the setup window shows it: which app to install on the
    phone, then its address (with a QR code) and a Show login button, which the window
    adds itself. No command: the window has a button for what the terminal types."""
    info = APPS[app]
    return {
        'lines': [install_line(info), 'Open it, enter the address below (or scan its code), and sign in.'],
        'address': url,
        'login': login_of(config, app) if app in LOGIN else '',
        'stores': stores_shown(info.get('stores')),
    }


PHONES = (('iphone', 'iPhone'), ('android', 'Android'))
# Which app each kind of phone uses, said before an app's steps.
PHONE_APPS = 'Phone app: iPhone: {iphone}. Android: {android}.'


def install_line(info):
    """Which app to put on the phone, in the window's words: one name when both kinds of
    phone have the same app."""
    stores = info.get('stores') or {}
    names = {stores[phone][0] for phone, _ in PHONES if phone in stores}
    if len(names) == 1 and len(stores) == 2:
        return filled(
            'Install {app} on the phone (iPhone or Android): scan the code for your phone below.', app=names.pop()
        )
    return filled(
        'Install on the phone: {iphone} (iPhone), {android} (Android).', iphone=info['iphone'], android=info['android']
    )


def stores_shown(stores):
    """[{'phone', 'app', 'url'}] of an app's pages in the phone stores, iPhone first; none
    for an app that needs no phone app (Seerr, the dashboard: the phone's browser)."""
    return [
        {'phone': title, 'phone_id': phone, 'app': stores[phone][0], 'url': stores[phone][1]}
        for phone, title in PHONES
        if stores and phone in stores
    ]


def qr_svg(text):
    """An inline SVG QR code, or '' if qrencode is unavailable."""
    if not shutil.which('qrencode'):
        return ''
    try:
        result = subprocess.run(
            ['qrencode', '-t', 'SVG', '-m', '1', '-o', '-', '--', text],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    out = result.stdout
    if result.returncode or '<svg' not in out:
        return ''
    return out[out.index('<svg') :]


def ensure_qrencode():
    if shutil.which('qrencode') or not host.supported():
        return
    try:
        host.current().install(['qrencode'], timeout=600)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        pass


# Each QR code on the page says what scanning it does (the setup window's say the same).
STORE_CAPTIONS = {'iphone': 'Install {app} on an iPhone', 'android': 'Install {app} on an Android phone'}
ADDRESS_CODE = 'Scan to open the server address'


def store_codes(stores, qr):
    """The app in each phone store, as a link and a QR code to scan with that phone, each
    labelled by what it does."""
    tiles = ''
    for store in stores_shown(stores):
        code = qr(store['url'])
        caption = filled(STORE_CAPTIONS[store['phone_id']], app=store['app'])
        tiles += filled(
            STORE_HTML,
            url=html.escape(store['url']),
            code=filled(STORE_QR_HTML, qr=code) if code else '',
            caption=html.escape(caption),
        )
    return filled(STORES_HTML, tiles=tiles) if tiles else ''


# The page's parts (store_codes, card, page_html): markup, with the values put in escaped.
STORE_HTML = '<a class="store" href="{url}">{code}<span>{caption}</span></a>'
STORE_QR_HTML = '<span class="qr">{qr}</span>'
STORES_HTML = '<div class="stores">{tiles}</div>'
CODE_HTML = '<figure class="qr-code"><div class="qr">{qr}</div><figcaption>{scan}</figcaption></figure>'
CARD_HTML = (
    '<section><div class="text"><h2>{title}</h2><p class="url"><a href="{url}">{url}</a></p>{lead}<ol>{items}'
    '</ol></div>{code}</section>'
)
PAGE_HTML = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width,initial-scale=1">'
    '<title>{title}</title><style>{style}</style></head><body><main><h1>{heading}</h1><p>{intro}</p>{cards}'
    '</main></body></html>\n'
)
PAGE_TITLE = 'Phone setup'
PAGE_HEADING = 'Set up your phone'
PAGE_INTRO = (
    "Do these in order. Each code says what scanning it with your phone camera does. Each app's card says how to "
    "see its password: a command you run in a terminal on the server shows it on the server's screen, one app at a time, "
    'with a QR code. Passwords are never on this page.'
)
CARD_TITLE = '{number}. {title}'


def card(title, url, lines, qr, intro='', stores='', scan=ADDRESS_CODE):
    """One step of the page: its title, its address, its lines, and the QR code of its
    address labelled by what scanning it does (`scan`)."""
    items = ''.join(filled('<li>{line}</li>', line=html.escape(line)) for line in lines)
    code = filled(CODE_HTML, qr=qr, scan=html.escape(scan)) if qr else ''
    lead = (filled('<p>{intro}</p>', intro=html.escape(intro)) if intro else '') + stores
    return filled(CARD_HTML, title=html.escape(title), url=html.escape(url), lead=lead, items=items, code=code)


def page_html(config, links, qr=qr_svg):
    """The phone setup page: Tailscale first, then one card per app."""
    cards = [
        card(
            '1. Tailscale: connect your phone to your server',
            TAILSCALE_DOWNLOAD,
            [
                'Scan the code for your phone with its camera, or search for "Tailscale" in the app store.',
                'Open Tailscale, allow the VPN, and sign in with the same account as this server.',
                'Turn Tailscale on. Leave it on whenever you want to use your apps.',
            ],
            qr(TAILSCALE_DOWNLOAD),
            stores=store_codes(TAILSCALE_STORES, qr),
            scan='Scan to open the Tailscale download page',
        )
    ]
    for number, (app, url) in enumerate(((a, links[a]) for a in APPS if a in links), 2):
        info = APPS[app]
        steps = with_address(steps_of(config, app), ADDRESS_ABOVE)
        lines = with_login(steps, login_lines(config, app, page=True), app)
        intro = filled(PHONE_APPS, iphone=info['iphone'], android=info['android'])
        cards.append(
            card(
                filled(CARD_TITLE, number=number, title=info['title']),
                url,
                lines,
                qr(url),
                intro,
                store_codes(info.get('stores'), qr),
            )
        )
    style = (
        'body{margin:0;background:#11101b;color:#f3efff;font:17px/1.5 system-ui,sans-serif}'
        'main{max-width:900px;margin:0 auto;padding:24px 16px}h1{font-size:1.6em}'
        'section{display:flex;gap:20px;align-items:flex-start;background:#1d1b2d;'
        'border-radius:14px;padding:18px;margin:16px 0}.text{flex:1;min-width:0}'
        'h2{margin:0 0 6px;font-size:1.15em}.url a{color:#b9a7ff;word-break:break-all}'
        '.qr{flex:0 0 170px;background:#fff;border-radius:10px;padding:8px}'
        '.qr-code{margin:0;flex:0 0 170px;display:grid;gap:6px;font-size:.85em;color:#b9a7ff;text-align:center}'
        '.qr svg{width:100%;height:auto;display:block}code{word-break:break-all}'
        '.stores{display:flex;flex-wrap:wrap;gap:16px;margin:8px 0}'
        '.store{display:grid;gap:4px;justify-items:center;color:#b9a7ff;font-size:.85em;text-decoration:none}'
        '.store .qr{display:block;width:110px;padding:6px}'
        '@media(max-width:600px){section{flex-direction:column}.qr{flex-basis:auto;width:170px}}'
    )
    return filled(
        PAGE_HTML,
        title=PAGE_TITLE,
        style=style,
        heading=PAGE_HEADING,
        intro=html.escape(PAGE_INTRO),
        cards=''.join(cards),
    )


def write_page(config, links, root=PAGE_ROOT):
    """Write the page where the desktop user can open it; returns its path."""
    ensure_qrencode()
    root = Path(root)
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    root.chmod(0o755)
    path = root / PAGE.name
    atomic_write(path, page_html(config, links), 0o644)
    return path
