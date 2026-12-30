"""Plain words for the setup window: what each step does, what each package is for, and
the optional parts a person can switch on or off before setup starts.

The step titles themselves live in wizard.STEPS (the terminal shows them too); this
module adds the one-line explanation under each."""

from translatable import counted, filled, listed, technical

# What each step does, in one line a person who never ran a server can follow.
STEP_EXPLANATIONS = {
    'system': 'Checks this server: processor, memory, Python, Docker, firewall and the Linux it runs. Where SELinux is on, adds NekoServer\'s rules to it.',
    'network_storage': 'Connects the drives on your NAS, over iSCSI or NFS, when you switched that on.',
    'storage': 'Asks which drives hold your apps, your media and the backups (one drive is enough), and opens them for use.',
    'capacity': 'Makes sure each drive has room for what will go on it.',
    'recovery': 'Saves a copy of NekoServer and your settings on the apps drive, so a reinstall can find them.',
    'account_credentials': 'Prepares a username and password for every app (random, or ones you choose).',
    'server_os': 'Stops this server from going to sleep and keeps its logs from growing without end.',
    'docker': 'Installs Docker, which runs each app in its own container, with its data on the apps drive.',
    'recovery_checkpoint': 'Saves a note of how Docker is set up, so a reinstall can connect your apps again.',
    'media': 'Installs Jellyfin (films and shows), Navidrome (music), Seerr, Sonarr, Radarr, Bazarr (subtitles), Lidarr, Prowlarr and qBittorrent.',
    'photos': 'Installs Immich, your own photo backup and gallery, with an archive copy of every original.',
    'photo_preservation': 'Schedules a weekly copy of the photo originals and the photo database to the media drive.',
    'photo_backup': 'Copies the app settings and the password list, and photos and files when set up, '
    'to the USB backup drive each week (no photo or file is deleted from it).',
    'nextcloud': 'Installs Nextcloud, your private cloud drive for files.',
    'accounts': 'Creates your account in each app and finishes their first-run setup for you.',
    'hardware_video': "Lets Jellyfin and Immich use the graphics chip, so video plays smoothly.",
    'onboarding': 'Connects the apps to each other: libraries, download paths, sources and requests.',
    'music': 'Checks music playback and puts Navidrome on the desktop.',
    'assistant': 'Installs the AI assistant you chose for the dashboard\'s Ask Neko page, with its model running on this server.',
    'gateway_lan': 'Gives your apps one address at home, with HTTPS, through the Caddy gateway.',
    'tailscale': 'Installs Tailscale: a private network between your own devices, so the apps work from anywhere.',
    'gateway_tailnet': 'Gives each app a private Tailscale address and walks you through setting up your phone.',
    'samba': 'Shares your media folders on the home network, for Windows, Mac and the TV.',
    'media_monitor': 'Schedules an hourly check that the apps are still connected to each other.',
    'dashboard': 'Installs the NekoServer dashboard: apps, backups, drives, temperatures and fans in one page.',
    'tv': 'Installs Steam with controller and graphics support, Bluetooth and a YouTube shortcut for the TV.',
    'desktop': 'Puts shortcuts for the dashboard, the browser and each app on the desktop.',
    'app_backup': 'Schedules a nightly backup of every app and its settings.',
    'notifications': 'Sends a message to your phone (through ntfy) when something fails.',
    'heartbeat': 'Lets an outside service notice when the server goes offline and tell you.',
    'host_backup': 'Schedules a nightly backup of the settings of this server, NekoServer, Samba and Steam, and of the extra folders '
    'you list.',
    'maintenance': 'Schedules weekly app updates, each with a snapshot first and undone if a check fails, and a '
    'monthly backup check that tests bringing files back.',
    'backup_cards': 'Schedules a nightly copy of your photos and documents onto your backup cards, when one is plugged in.',
    'family_nest': "Installs restic and the Family Nest's schedule. Saves room for a family member's backups, reachable on Tailscale addresses only.",
    'family_library': 'Gives your films, shows and music a Tailscale machine of their own, to share what you choose with family.',
}

# What each system package is for (NekoServer's names; a family may call them differently).
PACKAGES = {
    'docker': 'Runs each app in its own container, apart from the rest of the server',
    'docker-compose': "Starts each app's containers together from one description",
    'tailscale': 'A private network between your own devices: your apps from anywhere, no open ports',
    'caddy': 'The home gateway: one address with HTTPS for all your apps',
    'samba': 'Shared folders on your home network',
    'hdparm': 'Lets the media drive spin down when nothing uses it',
    'mdadm': 'Keeps the second copy of the media drive, when you add protection to it',
    'smartmontools': "Reads the drives' own health reports (SMART)",
    'qrencode': 'Draws the QR codes you scan with your phone',
    'xdg-utils': 'Opens pages in your browser during setup',
    'openrgb': 'Controls the RGB lighting from the dashboard',
    'intel-media-driver': 'Video decoding on Intel graphics',
    'libva-mesa-driver': 'Video decoding on AMD graphics',
    'libva-utils': 'Checks that video decoding on the graphics chip works',
    'steam': 'Steam, for Big Picture on the TV and Remote Play from your gaming PC',
    'steam-devices': 'Lets Steam use game controllers',
    'vulkan-intel': 'Graphics driver for games on Intel chips',
    'lib32-vulkan-intel': 'The same driver for 32-bit games (Intel)',
    'vulkan-radeon': 'Graphics driver for games on AMD chips',
    'lib32-vulkan-radeon': 'The same driver for 32-bit games (AMD)',
    'firefox': 'A web browser for the TV shortcuts',
    'bluez': 'Bluetooth, for controllers and headphones',
    'bluez-utils': 'The Bluetooth command-line tools',
    'python3': 'The language setup is written in',
    'open-iscsi': "Connects this server to the disks on your NAS (iSCSI)",
    'nfs-utils': 'Opens the folders your NAS shares (NFS)',
    'restic': 'Makes the encrypted Family Nest backups, and restores them',
    'openssl': 'Encrypts the Family Nest Recovery Kit on a USB key',
    'needs-restarting': 'Tells the Updates page when this server needs a restart after an update',
}

# Setup's first page, "What would you like this server to do?": every part a person can
# leave out, chosen once, here. No step asks about one of them again.
# `section`/`key` is where the choice is saved in my-config.json. `part` is the heading it
# is listed under (PARTS). `on_default` is what a server set up before has when nothing
# was saved; `new_default` what a new server is offered (an extra is an opt-in there).
# The dashboard's Add apps page (add_apps.py) lists the same parts in the same words, with
# what each one needs (`requires`) and how it is added there (`dashboard`): "add" (its Add
# button runs setup for it), "terminal" (setup asks something only a person at the server
# can answer) or "card" (another card of the dashboard takes what it needs), said in
# `dashboard_why`. `guide` is the guide that comes with it, beside setup.
PAGE_TITLE = 'What would you like this server to do?'
PAGE_HINT = (
    'Backups, the dashboard and access through your private Tailscale network are always set up. '
    'If you switch something off later, it stops, and its data stays saved.'
)
# Where the guides are read on the web (the same files are beside setup on the server).
GUIDES = 'https://github.com/fp581/NekoServer-All/blob/main/nekoserver/'
READ_SHORT_GUIDE = 'Read the short guide'  # the dashboard's Family Nest page says the same
PARTS = (
    ('apps', 'Apps'),
    ('extras', 'Optional extras'),
    ('storage', 'Storage'),
)
# The small switch inside the Movies and shows card and the Music card (`under`): off
# leaves Jellyfin, or Navidrome, alone. Offered while its card is on (`needs`).
FINDING_SWITCH = {
    group: {
        'id': group + '_downloads',
        'section': 'media_apps',
        'key': group + '_downloads',
        'group': True,
        'part': 'apps',
        'under': 'media_' + group,
        'needs': ('media_' + group,),
        'on_default': True,
        'step': 'media',
        'title': 'Also find and download new ones',
        'explanation': explanation,
        'requires': 'Room for what is downloaded. You choose the download sources in Prowlarr.',
        'dashboard': 'add',
        'installs': (),
    }
    for group, explanation in (
        (
            'movies',
            'Finds and downloads films and shows you are entitled to, and adds them to your library. You choose '
            'where it searches later.',
        ),
        (
            'music',
            'Finds and downloads music you are entitled to, and adds it to your library. You choose where it '
            'searches later.',
        ),
    )
}
EXTRAS = (
    # The media apps (neko_common.MEDIA_GROUPS): each a switch of its own, saved under
    # "media_apps". `group` marks them: one with no answer follows the one yes/no of
    # before ("wanted"), which extra_state reads through neko_common.media_group.
    {
        'id': 'media_photos',
        'section': 'media_apps',
        'key': 'photos',
        'group': True,
        'part': 'apps',
        'on_default': True,
        'step': 'photos',
        'title': 'Photos and phone backup - Immich',
        'explanation': 'Store and browse your photos and back them up from your phone.',
        'requires': 'Room on the apps drive for your photos, and the free Immich app on your phone.',
        'dashboard': 'add',
        'installs': (),
    },
    {
        'id': 'media_movies',
        'section': 'media_apps',
        'key': 'movies',
        'group': True,
        'part': 'apps',
        'on_default': True,
        'step': 'media',
        'title': 'Films and shows - Jellyfin',
        'explanation': 'Watch your films and shows.',
        'small': 'Jellyfin. With finding and downloading: Seerr, Sonarr, Radarr, Bazarr (subtitles), Prowlarr and qBittorrent.',
        'requires': 'Room on the media drive for your films and shows.',
        'dashboard': 'add',
        'installs': (),
    },
    {
        'id': 'media_music',
        'section': 'media_apps',
        'key': 'music',
        'group': True,
        'part': 'apps',
        'on_default': True,
        'step': 'music',
        'title': 'Music - Navidrome',
        'explanation': 'Stream your music collection.',
        'small': 'Navidrome. With finding and downloading: Lidarr, Prowlarr and qBittorrent.',
        'requires': 'Room on the apps drive for your music.',
        'dashboard': 'add',
        'guide': 'MUSIC.md',
        'installs': (),
    },
    {
        'id': 'nextcloud',
        'section': 'nextcloud',
        'key': 'enabled',
        'part': 'apps',
        'on_default': True,
        'step': 'nextcloud',
        'title': 'Personal files - Nextcloud',
        'explanation': 'Access your files from your devices.',
        'requires': 'Room on the media drive for your files.',
        'dashboard': 'add',
        'guide': 'NEXTCLOUD.md',
        'installs': (),
    },
    # Drawn inside their cards (`under`); listed here after the cards themselves.
    FINDING_SWITCH['movies'],
    FINDING_SWITCH['music'],
    {
        'id': 'tv',
        'section': 'tv',
        'key': 'wanted',
        'part': 'extras',
        'on_default': True,
        'new_default': False,
        'step': 'tv',
        'title': 'Steam on your TV',
        'explanation': 'For a TV plugged into this server: Steam with controller and graphics support, Remote Play from your '
        'gaming PC, Bluetooth for a controller and a YouTube shortcut. Leave it off if this server has no TV.',
        'requires': 'A TV plugged into this server, and a desktop (a graphical session) on it. A controller is optional.',
        'dashboard': 'add',
        'guide': 'TV-SETUP.md',
        'installs': ('steam', 'steam-devices', 'vulkan-intel', 'lib32-vulkan-intel', 'firefox', 'bluez'),
    },
    {
        'id': 'notifications',
        'section': 'notifications',
        'key': 'wanted',
        'part': 'extras',
        'on_default': True,
        'new_default': False,
        'step': 'notifications',
        'title': 'Send alerts to my phone',
        'explanation': 'A message on your phone, through the free ntfy app, when a backup or an app fails.',
        'requires': 'The free ntfy app on your phone, and the address of your alerts topic.',
        'dashboard': 'terminal',
        'dashboard_why': 'Setup asks for the address of your alerts topic, so phone alerts are added by running '
        'setup again in a terminal on the server.',
        'guide': 'NOTIFICATIONS.md',
        'installs': (),
    },
    {
        'id': 'heartbeat',
        'section': 'heartbeat',
        'key': 'wanted',
        'part': 'extras',
        'on_default': True,
        'new_default': False,
        'step': 'heartbeat',
        'title': 'Warn me if the server stops checking in',
        'explanation': 'This server checks in with an outside service you choose (Healthchecks.io, say). When the '
        'check-ins stop, after a power cut for example, that service warns you.',
        'requires': 'A free account at an outside check-in service (Healthchecks.io, say), and its check-in address.',
        'dashboard': 'terminal',
        'dashboard_why': 'Setup asks for the check-in address of the outside service, so outage warnings are added '
        'by running setup again in a terminal on the server.',
        'guide': 'HEARTBEAT.md',
        'installs': (),
    },
    {
        'id': 'assistant',
        'section': 'assistant',
        'key': 'wanted',
        'part': 'extras',
        'on_default': False,
        'step': 'assistant',
        'title': 'Add a local AI assistant',
        'explanation': 'Ask Neko, in the dashboard: it explains what the dashboard shows and what to do about a '
        'problem. It can suggest a fix, and the fix runs only when you say so. Its model runs on this server. Setup '
        'shows how much memory each model needs before you choose one.',
        'requires': 'Several GB of free memory for its model, and room for it on the apps drive.',
        'dashboard': 'terminal',
        'dashboard_why': 'Setup shows how much memory each model needs and asks which one to use, so the assistant '
        'is added by running setup again in a terminal on the server.',
        'guide': 'ASSISTANT.md',
        'installs': (),
    },
    # Downloads through a VPN (download_vpn.py): off until switched on, also on a server
    # set up before. Offered with the download apps only; the dashboard can switch it too.
    {
        'id': 'download_vpn',
        'section': 'media',
        'key': 'download_vpn',
        'part': 'extras',
        'on_default': False,
        'needs': ('movies_downloads', 'music_downloads'),
        # The two it needs have the same title: said once, with the cards they are in.
        'needs_said': 'Also find and download new ones (in Films and shows, or in Music)',
        'step': 'media',
        'title': 'Downloads through a VPN',
        'explanation': "qBittorrent's downloads and Prowlarr's searches go through your VPN provider instead of your "
        'home address. When the VPN is down, qBittorrent downloads nothing. Your other apps do not change. Setup asks '
        "for your provider's WireGuard or OpenVPN file.",
        'small': 'Free VPN plans usually forbid torrents. Streaming in Jellyfin still uses your home address.',
        'requires': "A paid VPN plan that allows torrents, and your provider's WireGuard (.conf) or OpenVPN (.ovpn) file.",
        'dashboard': 'card',
        'dashboard_why': 'Switch it on with your VPN file on the Downloads through a VPN card, on the Apps page.',
        'guide': 'DOWNLOAD-VPN.md',
        'installs': (),
    },
    # Family Nest: read everywhere through neko_common.nest_enabled. Off until
    # switched on, also on a server set up before (an upgrade changes nothing).
    {
        'id': 'family_nest',
        'section': 'family_nest',
        'key': 'enabled',
        'part': 'extras',
        'on_default': False,
        'step': 'family_nest',
        'title': 'Family Nest - backups with family',
        'explanation': 'Back up the folders you choose to a family member\'s NekoServer in another house, and keep '
        'room here for theirs. Backups are encrypted and travel over Tailscale only. The server that stores them '
        'cleans up old ones. You set it up on the dashboard.',
        # modules/family_library.py sets the second part up, on a server with either app.
        'small': 'No ports are opened on your router. If this server has Jellyfin or Navidrome, Share your library '
        'comes with it, so you can let family stream the films, shows and music you choose. Family Nest and Share '
        'your library each get their own Tailscale machine. Nothing is shared until you set it up on the dashboard.',
        'requires': 'This server signed in to Tailscale, and a family member who runs NekoServer too.',
        'dashboard': 'add',
        'guide': 'FAMILY-NEST.md',
        # Beside its switch: the window links the section, the terminal says where it is.
        'short_guide': 'FAMILY-NEST.md#the-short-guide',
        'short_guide_said': 'The steps are in FAMILY-NEST.md, "The short guide". The dashboard\'s Family Nest page links to it.',
        'installs': ('restic', 'openssl'),
    },
    {
        'id': 'network_storage',
        'section': 'network_storage',
        'key': 'wanted',
        'part': 'storage',
        'on_default': False,
        'step': 'network_storage',
        'title': 'My media and backup drives are in a NAS (a storage device on my home network)',
        'explanation': 'For a NAS that offers iSCSI disks (a WD My Cloud EX, Synology, QNAP...) or shares folders '
        'over NFS. The apps drive stays on this server. Setup asks for the NAS\'s address, sees which of '
        'the two it offers, and asks which disks or folders to use. It never formats one, and it tests a shared '
        'folder before using it. '
        'This is new: it was tested in a lab, not yet on many real NAS boxes (SUPPORT.md).',
        'requires': 'A NAS on your home network that offers iSCSI disks or NFS shared folders.',
        'dashboard': 'terminal',
        'dashboard_why': "Setup asks for the NAS's address and which of its disks or folders to use, so a NAS is "
        'added by running setup again in a terminal on the server.',
        'guide': 'STORAGE.md',
        # One of the two, by what the NAS offers.
        'installs': ('open-iscsi', 'nfs-utils'),
    },
    # Backup cards: read everywhere through neko_common.cards_enabled, which
    # takes this entry, so the switch is defined here only. Off until switched on, also
    # on a server set up before (an upgrade changes nothing).
    {
        'id': 'backup_cards',
        'section': 'cards',
        'key': 'enabled',
        'part': 'storage',
        'on_default': False,
        'step': 'backup_cards',
        'title': 'Backup cards',
        'explanation': 'Copy your photos and documents onto SD cards or USB sticks you keep somewhere else. '
        'Each night a card is plugged in, NekoServer adds what is new. When a card is full, it asks for the '
        'next one. You choose the cards on the dashboard. The copies are not encrypted, so keep the cards somewhere safe.',
        'small': "What is copied: Immich's original photos and videos, and Nextcloud's files. NekoServer never formats a card.",
        'requires': 'SD cards or USB sticks, formatted ext4 or exFAT.',
        'dashboard': 'add',
        'guide': 'BACKUP-CARDS.md',
        'installs': (),
    },
)
EXTRA_BY_ID = {extra['id']: extra for extra in EXTRAS}


def shown():
    """The extras in the order a list shows them: each card followed by the switches inside it."""
    inside = [extra for extra in EXTRAS if extra.get('under')]
    order = []
    for extra in EXTRAS:
        if not extra.get('under'):
            order.append(extra)
            order += [sub for sub in inside if sub['under'] == extra['id']]
    return order


def short_guide_link(extra):
    """The link to an extra's short guide, {'label', 'url'}, or None when it has none."""
    page = extra.get('short_guide')
    return {'label': READ_SHORT_GUIDE, 'url': GUIDES + page} if page else None


def extra_chosen(config, extra):
    """Whether this extra has a saved answer (from the first page, or by hand in the settings)."""
    section = config.get(extra['section'])
    own = isinstance(section, dict) and isinstance(section.get(extra['key']), bool)
    if extra.get('group') and not extra.get('needs'):
        from neko_common import media_group_chosen

        return media_group_chosen(config, extra['key'])
    return own


def extra_state(config, extra, server=None):
    """Whether this extra is on: its saved answer; with none, what a server set up
    before has (`on_default`), or what a new server is offered (`new_default`). The
    download VPN: the dashboard's switch, when it was used, wins (download_vpn.py).
    `server`: whether a server is set up here already (None: looked at on this PC)."""
    import neko_common

    if extra['id'] == 'download_vpn':
        import download_vpn

        choice = download_vpn.dashboard_choice(config['data_mount']) if config.get('data_mount') else None
        if choice is not None:
            return choice
    chosen = extra_chosen(config, extra)
    here = neko_common.server_exists(config) if server is None else server
    if not chosen and not here and not extra.get('new_default', extra['on_default']):
        return False
    if extra.get('group'):
        return neko_common.media_group(config, extra['key'])
    return config[extra['section']][extra['key']] if chosen else extra['on_default']


def set_extra(config, extra, on):
    config.setdefault(extra['section'], {})[extra['key']] = bool(on)


def states(config):
    """Every extra with what it is now: {id: on or off}."""
    return {extra['id']: extra_state(config, extra) for extra in EXTRAS}


def counts(now, extra_id):
    """The extra counts as on for another that needs it: switched on, and what it needs
    itself on too (finding and downloading films counts only with Movies and shows on)."""
    extra = EXTRA_BY_ID[extra_id]
    return now[extra_id] and (not extra.get('needs') or any(counts(now, other) for other in extra['needs']))


def settle(config):
    """Every extra saved as it stands (the first page was gone through): from here on
    each one has an answer, so no step asks about it."""
    now = states(config)
    for extra in EXTRAS:
        # A switch inside a card keeps its own answer while its card is off: it counts
        # again when the card is switched back on.
        needed = not extra.get('under') and extra.get('needs')
        set_extra(
            config, extra, now[extra['id']] and (not needed or any(counts(now, other) for other in extra['needs']))
        )


def offered(config, extra):
    """The extra can be switched on: what it needs (one of them) is on."""
    now = states(config)
    return not extra.get('needs') or any(counts(now, other) for other in extra['needs'])


# ---- the review before anything is installed ("Review your installation")
REVIEW_TITLE = 'Review your installation'
REVIEW_TITLE_AGAIN = 'Review your changes'
# Under the review's title. A first install's says what is installed already and what is
# not (said once on each page: here, and beside Continue on the page before). On a server
# that is set up already its apps are there: what holds is that nothing changes before the button.
REVIEW_INTRO = 'Your selected apps are installed when you press Install selected apps. Check your choices first.'
REVIEW_INTRO_AGAIN = 'Check your choices. Setup makes these changes when you press Apply these changes.'
# Said once, on the first page of a first install (and of setup started again from saved
# answers): setup has installed its own tools by then, and none of the apps.
SETUP_TOOLS_READY = "Setup tools installed. Your selected apps haven't been installed yet."
CHOOSE_NOTE = (
    SETUP_TOOLS_READY
    + " Next, choose where to store your apps and files. You'll review your choices before installation."
)
CHOOSE_NOTE_AGAIN = (
    'Setup makes your changes after you approve them. Press Continue to check your drives and other settings.'
)
STORAGE_HEADING = 'Where your apps and files are stored'
INSTALL = 'Install selected apps'
APPLY = 'Apply these changes'
ALWAYS = (
    # The accounts page, before the review, has made or been given the PIN already.
    'The dashboard, with the PIN from the accounts page',
    'Backups of your apps and settings, weekly app updates and a monthly backup check',
    'Tailscale: reach your server over the internet through your private Tailscale network. Your server stays closed to the public internet',
    'Shared folders on your home network',
)
# Until each of these has its own page before the review, setup asks about it when it
# gets there (this list shrinks as each gets a page of its own).
# The drives are not among them any more: the storage page comes before the review.
ASKED_DURING = {
    'notifications': 'The address of your alerts topic in ntfy, where your phone gets its alerts',
    'heartbeat': 'The check-in address of the outside service that sends outage warnings',
    'assistant': 'Which AI model to use',
    'download_vpn': "Where your VPN provider's file is, if none is saved yet (and its login, if it needs one)",
    'phone': 'Signing in to Tailscale, and setting up your phone',
    # Asked right after Tailscale and the drives, when the step's own rule says so (asked_during).
    'family_nest': 'Whether to restore your folders from a Family Nest (with its Recovery Kit and passphrase)',
}
# The phone's line on a server already signed in to Tailscale: only the phone is asked.
PHONE_ONLY = 'Setting up your phone'


SOURCES_ASKED = 'Which download sources to add (the recommended ones are selected), once Prowlarr runs'
# The monthly-backup step asks for it on a first install (modules/maintenance.py), unless
# it was chosen on the accounts page before the review (account_store.ask_ahead).
BACKUP_PASSWORD_ASKED = 'A password to encrypt your saved app logins, entered twice'


def apps_to_install(config, now):
    """The apps the switches as they stand (`now`) install, each with what it is for."""
    import neko_common

    apps = []
    wanted = {**config, 'media_apps': {**_section(config, 'media_apps')}}
    for extra in EXTRAS:
        if extra.get('group'):
            wanted['media_apps'][extra['key']] = now[extra['id']] and offered(config, extra)
    # The photos step's own rule: a settings file without "deploy_immich" (taken out by
    # hand) sets no Immich up, so the review does not promise one.
    if neko_common.immich_wanted(wanted):
        apps.append('Immich: your photos, with a backup from your phone')
    for app in neko_common.media_services(wanted):
        name, role, _port = neko_common.APPS[app]
        apps.append(f'{name}: {role[0].lower()}{role[1:]}')
    if now['nextcloud']:
        apps.append('Nextcloud: your files on your own devices')
    return apps


def review(config):
    """What pressing Install will do, as headed lists, from the settings as they stand:
    [(heading, [line])]. The same in the window and in the terminal."""
    import neko_common

    now = states(config)
    apps = apps_to_install(config, now)
    # A server set up already (an update): its apps are there, its PIN chosen.
    again = neko_common.server_exists(config)
    extras = [
        extra['title']
        for extra in EXTRAS
        if extra['part'] in ('extras', 'storage') and now[extra['id']] and offered(config, extra)
    ]
    left_out = left_out_titles(now)
    asked = [asked_words(key) for key in ASKED_DURING if asked_during(config, now, key)]
    if neko_common.media_group(config, 'downloads'):
        # Only with the download apps: asking for sources needs Prowlarr running.
        asked.append(SOURCES_ASKED)
    if not again and not backup_chosen_ahead():
        asked.append(BACKUP_PASSWORD_ASKED)
    sections = [('Apps on this server' if again else 'Apps to install', apps or ['None: only what is always set up'])]
    if extras:
        sections.append(('Extras', extras))
    if left_out:
        sections.append(('Left out', [filled(LEFT_OUT, app=title) for title in left_out]))
    sections += kept_or_made(again, drives_changed(config))
    sections.append(('Setup stops to ask you', asked))
    return sections


LEFT_OUT = '{app} (if this server has it, it stops and its data stays saved)'


def asked_during(config, now, key):
    """Setup stops to ask about this part, with the switches as they stand (`now`)."""
    if key in now and not counts(now, key):
        return False
    if key == 'family_nest':
        from modules import family_nest

        return family_nest.restore_asked(config, new_apps_drive=APPS_DRIVE_ROLE in drives_changed(config))
    return True


def asked_words(key):
    """What setup stops to ask for this part: the phone's line names Tailscale's sign-in only
    while this server is not signed in to Tailscale."""
    if key == 'phone' and tailscale_signed_in():
        return PHONE_ONLY
    return ASKED_DURING[key]


# How long an answer of tailscale_signed_in is used again: the setup window asks for the
# review every second while its first pages are open.
SIGNED_IN_SECONDS = 30
_signed_in = {'at': None, 'value': False}


def tailscale_signed_in(now=None):
    """This server is signed in to Tailscale now (tailscale status says Running). False when
    Tailscale is not installed yet or cannot be asked."""
    import shutil
    import time

    now = time.monotonic() if now is None else now
    if _signed_in['at'] is not None and now - _signed_in['at'] < SIGNED_IN_SECONDS:
        return _signed_in['value']
    value = False
    if shutil.which('tailscale'):
        import phone_status

        status = phone_status.read_status()
        value = status is not None and status['BackendState'] == 'Running'
    _signed_in.update(at=now, value=value)
    return value


def backup_chosen_ahead():
    """The backup password was typed on the accounts page, before this review."""
    import account_store

    return bool(account_store.AHEAD.get('backup'))


# What the review says is always set up and what happens next: a first install's words,
# or those of a server set up already (an update).
UPDATE_HAPPENS = 'This takes a few minutes, longer when new app versions need downloading.'
UPDATE_KEEPS = 'Your accounts, settings and files stay as they are.'
FIRST_HAPPENS = 'Setup takes about an hour. It installs the apps, makes an account in each one and connects them.'


RECOVER_COMMAND = 'sudo bash install.sh --recover'
# Said instead of UPDATE_KEEPS when the storage page chose another drive for a role that had one:
# setup never copies between drives, so what was on the old one is not on it.
APPS_DRIVE_ROLE = 'data_ssd'
NEW_DRIVE_HAPPENS = {
    APPS_DRIVE_ROLE: (
        'The apps drive is a different one now, and setup copies nothing to it from the old one: the apps start with new '
        'accounts and settings. To restore the old ones after setup, open the recovery menu:  {command}'
    ),
    'media_hdd': (
        'The media drive is a different one now, and setup copies nothing to it from the old one. Files and backups that '
        'were on the old drive are not on this one. To restore what was backed up, open the recovery menu after setup:  '
        '{command}'
    ),
}
OTHER_DRIVES_KEEP = 'What is on your other drives stays as it is.'


def drives_changed(config):
    """The roles (data_ssd, media_hdd) that had a drive in these settings and got another one on
    the storage page of this run."""
    import drive_table

    saved = _section(config, 'storage')
    had = {key: _section(saved, key).get('uuid') for key in NEW_DRIVE_HAPPENS}
    return [key for key, uuid in had.items() if uuid and drive_table.ROLES_ASKED.get(key, uuid) != uuid]


def left_out_titles(now):
    """The first page's app cards switched off (not the switches inside a card)."""
    return [
        extra['title']
        for extra in EXTRAS
        if extra['part'] == 'apps' and not extra.get('under') and not now[extra['id']]
    ]


def kept_or_made(again, changed=()):
    """The review's "Always set up" and "What happens next" sections. `changed`: the roles that
    got another drive (drives_changed)."""
    always = list(ALWAYS)
    if again:
        always[0] = 'The dashboard, with the PIN it has'
    happens = [UPDATE_HAPPENS if again else FIRST_HAPPENS]
    if changed:
        happens += [filled(NEW_DRIVE_HAPPENS[key], command=technical(RECOVER_COMMAND)) for key in changed]
        happens.append(OTHER_DRIVES_KEEP)
    elif again:
        happens.append(UPDATE_KEEPS)
    return [
        ('Always set up', always),
        ('What happens next', [*happens, drives_promise()]),
    ]


NOTHING_FORMATTED = 'Setup never formats a drive that has anything on it, and never deletes your files.'
DRIVES_PREPARED = {
    'one': 'Setup prepares {count} new, empty drive: {drives}. It formats no other drive and never deletes your files.',
    'other': (
        'Setup prepares {count} new, empty drives: {drives}. It formats no other drive and never deletes your files.'
    ),
}


def drives_promise():
    """What setup does to the drives: which new ones it prepares, chosen on the storage page
    (new_drives.confirmed), and that it formats no other."""
    import drive_table

    drives = [new['drive'] for new in drive_table.PREPARE_ASKED]
    return counted(len(drives), DRIVES_PREPARED, drives=listed(drives)) if drives else NOTHING_FORMATTED


def _section(config, name):
    value = config.get(name)
    return value if isinstance(value, dict) else {}
