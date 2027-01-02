"""Every question NekoServer asks, in one place, in the words a person is asked it.

Each question has what the setup window shows (a short question as its title, one plain
line under it when that helps, and buttons or choices that say what they do) and what the
terminal asks: the same question in the same words, then one short line on how to answer.

The window never says "type", "Enter", "number" or "yes/no": a choice is a button, a
password is a password box, and something that can wait has a skip button that says what
skipping does there ("Continue without a VPN", "Finish this step later"). The terminal's
last line says how to answer there.

A question is asked through `ask` (or `yes_no`, `confirm`): the calling code reads the
answer itself ("yes", "2", an address), so nothing about what an answer does is decided
here. Only the words are.

The golden file tests/golden/questions.txt lists every question read from the source, so
a change to one shows in review.
"""

import contextlib

import setup_progress

# How to answer in the terminal, said under the question.
HOW = {
    'yesno': 'Type yes or no, then press Enter.',
    'choice': 'Type the number of your choice, then press Enter.',
    'text': 'Type it, then press Enter.',
    'secret': 'Type it, then press Enter. It is not shown while you type.',
}
OPTIONAL = ' Press Enter alone to skip this.'
# The skip button of a step's own question, which leaves the step for the next run of setup
# (shown with leave=True, as Ctrl+D in the terminal), when the question has no label of its own.
FINISH_LATER = 'Finish this step later'
# The same on a question about one app's login: the app keeps running, and the next run asks again.
LEAVE_LOGIN = 'Leave this login for later'
LEAVE_LOGIN_HOW = ' Ctrl+D leaves this login for later.'

# Words several questions share: the screens they come on and their answers.
NAS = 'A NAS (a storage device on your home network)'
FIRST_OF_TWO = 'Type 1 or 2, then press Enter. Enter alone takes the first.'
USE_FOLDER = 'Use this folder'
TRY_SAVED_LOGIN = 'Try the saved login again'
REFRESH_USB_KEYS = 'Refresh USB keys'  # the button on the dashboard's Family Nest page says the same
LOGINS = 'Logins for your apps'
# The no of a step's own question: the step's instructions are shown again (guided_setup.checkpoint).
NOT_YET = 'Not yet, show the steps again'
PHONE = 'Reaching the server from your phone'
CONNECTING = 'Connecting your apps'
ALERTS = 'Alerts on your phone'
YOUR_MEDIA = 'Media you already have'
NEST = 'Family Nest'
BRING_BACK = 'Your apps from before'
VPN = 'Downloads through a VPN'
STEAM = 'Steam on your TV'

# The questions. For each:
#   title   the question itself
#   hint    one plain line under it (optional)
#   kind    yesno, choice, text or secret
#   yes/no  what the two buttons say (yesno)
#   choices [(the answer the code reads, what the button says)] for a fixed choice
#   send    what the button that sends a typed answer says (text, secret)
#   skip    the answer the skip button gives, when the question can wait ('' is Enter alone)
#   skip_label  what that button says: what skipping does here
#   how     the terminal's line on how to answer, when the usual one does not fit
#   first   Enter alone takes the first choice (FIRST_OF_TWO says so in the terminal)
#   example values for the {names} in the words, for tests that show the question
#   above   the question is about what setup listed just before it: the window shows that list too
#   screen  where in setup it comes
#   variants  {case: the fields above for it}: the question written whole for each case
#           (a kind of media, say), chosen by the value `variant`
#   main    the answer the window shows as its main button, when it is not "yes": the
#           terminal's default, or the safe answer (a drive lost for good, a restore)
Q = {
    # ---- before setup starts
    'keep_fewer': {
        'screen': 'Starting setup',
        'title': 'Keep fewer old backups from now on?',
        'hint': 'This server keeps the newest {old} {what}. New servers keep {new}, which saves drive space.',
        'kind': 'yesno',
        'yes': 'Keep the newest {new}',
        'no': 'Keep {old} as now',
        'example': {'old': 30, 'new': 7, 'what': 'app backups'},
    },
    # ---- the optional questions of a rerun
    'ask_again': {
        'screen': 'Setup run again',
        'title': 'Change any of these answers?',
        'hint': 'Your answers from last time are listed above. "Keep them" (in the terminal: no) goes straight on.',
        'kind': 'yesno',
        'above': True,
        'yes': 'Ask me again',
        'no': 'Keep them',
    },
    # ---- the media apps
    'install_group': {
        'screen': 'What to install',
        'title': 'Install {group}?',
        'hint': '{about}',
        'kind': 'yesno',
        'yes': 'Install',
        'no': 'Leave it out',
        'example': {
            'group': 'Photos (Immich)',
            'about': 'Immich is your own photo backup and gallery. You can add it later.',
        },
    },
    # ---- drives
    'drive_space': {
        'screen': 'Your drives',
        'title': 'Continue with {which}?',
        'hint': 'It meets the minimum, so setup can go on. It fills up sooner than a drive of the recommended size.',
        'kind': 'yesno',
        'above': True,
        'yes': 'Continue with this drive',
        'no': 'Stop setup to change the drive',
        'example': {'which': 'this drive'},
    },
    'install_drive_lost': {
        'screen': 'Your drives',
        'title': 'Is this drive permanently unavailable?',
        'hint': (
            'The drive that {apps} are installed on is not connected. If it is temporarily disconnected, reconnect it '
            'instead, then run setup again. If it is permanently unavailable, setup installs these apps again on the '
            'apps drive with empty settings, and the recovery menu '
            '(sudo bash install.sh --recover) can bring their settings back from a backup.'
        ),
        # The safe answer stands out: "lost" sets the apps up again with empty settings.
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'It is lost: set them up again',
        'no': "No, I'll connect it",
        'example': {'apps': 'Navidrome, Lidarr', 'uuid': '2ed112dc-0000-4000-8000-000000000000'},
    },
    # ---- a NAS
    'nas_address': {
        'screen': NAS,
        'title': 'What is the address of your NAS?',
        'hint': 'Use its IP address or network name, such as 192.168.1.20 or nas.home. Leave out http://, https:// and any path.',
        'kind': 'text',
        'send': 'Find my NAS',
    },
    'nas_kind': {
        'screen': NAS,
        'title': 'How should NekoServer use your NAS?',
        'hint': 'It offers both ways. If you are not sure, take the first.',
        'kind': 'choice',
        'choices': [
            ('1', 'As a disk of its own (only this server can use it)'),
            ('2', 'As a shared folder (the files stay visible on the NAS)'),
        ],
        'how': FIRST_OF_TWO,
        'first': True,
    },
    'nas_disks': {
        'screen': NAS,
        'title': 'Which of these disks are for NekoServer?',
        'hint': 'The NAS offers the disks listed above. Choose only the ones you made for this server.',
        'kind': 'text',
        'above': True,
        'send': 'Use these',
        'how': 'Type their numbers with commas between them (such as 1,2), then press Enter. Enter alone stops setup here.',
    },
    'nas_login_needed': {
        'screen': NAS,
        'title': 'Does your NAS ask for a user name and password for this disk?',
        'hint': 'Most do not: only if you gave this disk a password on the NAS (the NAS calls it CHAP). The disk is {iqn}.',
        # As the terminal: Enter alone means no (most disks have no password).
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Yes, it has a password',
        'no': 'This disk does not require a login.',
        'how': 'Type yes or no, then press Enter. Enter alone means no.',
        'example': {'iqn': 'iqn.2000-01.com.synology:nas.Target-1'},
    },
    'nas_login_user': {
        'screen': NAS,
        'title': 'What is the user name for that disk?',
        'kind': 'text',
        'send': 'Next',
    },
    'nas_folder': {
        'screen': NAS,
        'title': 'Which shared folder is for {words}?',
        'hint': 'The folders the NAS shares are listed above.',
        'kind': 'text',
        'above': True,
        'send': USE_FOLDER,
        'skip': '',
        'skip_label': 'Use a drive on this server instead',
        'how': 'Type its number or its name, then press Enter. Enter alone uses a drive on this server instead.',
        'example': {'words': 'your films, shows and backups'},
    },
    # ---- logins for the apps
    'logins_who': {
        'screen': LOGINS,
        'title': 'How would you like to set up your app accounts?',
        'hint': 'Each app you chose has its own account. NekoServer saves each login privately, so it can connect '
        'the apps and check them.',
        'kind': 'choice',
        'choices': [('1', 'Create strong passwords for me (recommended)'), ('2', 'Choose my own logins')],
        'how': FIRST_OF_TWO,
        'first': True,
    },
    'login_name': {
        'screen': LOGINS,
        'title': 'What user name do you want for {app}?',
        'kind': 'text',
        'send': 'Next',
        'example': {'app': 'Jellyfin'},
    },
    'login_email': {
        'screen': LOGINS,
        'title': 'What email address do you want to sign in to {app} with?',
        'hint': 'This is the name of your account. Whether {app} can send you email, such as a password reset, depends on its own settings.',
        'kind': 'text',
        'send': 'Next',
        'example': {'app': 'Immich'},
    },
    'login_retry': {
        'screen': LOGINS,
        'title': "NekoServer couldn't sign in to {app} with its saved login. What now?",
        'hint': 'If you changed the password in {app} yourself, tell NekoServer the new one.',
        'kind': 'choice',
        'choices': [('', TRY_SAVED_LOGIN), ('c', 'I changed it: here is the new one')],
        'how': 'Press Enter alone to try again, or type c and press Enter to enter the new login.' + LEAVE_LOGIN_HOW,
        'skip_label': LEAVE_LOGIN,
        'example': {'app': 'Jellyfin'},
    },
    # The list of app passwords restored from a backup has a login for the app that has not
    # been tried (account_store.listed_login).
    'login_from_list': {
        'screen': LOGINS,
        'title': "NekoServer couldn't sign in to {app} with its saved login. What now?",
        'hint': 'The list of app passwords you restored has a login for {app}. You do not need to type it.',
        'kind': 'choice',
        'choices': [
            ('c', 'Use the login from the list of app passwords you restored (recommended)'),
            ('', TRY_SAVED_LOGIN),
        ],
        'main': 'c',
        'how': 'Type c and press Enter to use the login from the list, or press Enter alone to try the saved login again.'
        + LEAVE_LOGIN_HOW,
        'skip_label': LEAVE_LOGIN,
        'example': {'app': 'Jellyfin'},
    },
    # After setup brought the app back from its backup (account_store.mark_restored).
    'login_restored': {
        'screen': LOGINS,
        'title': 'Which login did {app} have before?',
        'hint': 'Setup brought {app} back from its backup, with the accounts it had then. Setup does not change them.',
        'kind': 'choice',
        'choices': [('c', 'Enter the login it had before (recommended)'), ('', TRY_SAVED_LOGIN)],
        'main': 'c',
        'how': 'Type c and press Enter to enter the login it had before, or press Enter alone to try the saved login again.'
        + LEAVE_LOGIN_HOW,
        'skip_label': LEAVE_LOGIN,
        'example': {'app': 'Nextcloud'},
    },
    'app_signed_in': {
        'screen': LOGINS,
        'title': 'Could you sign in to {app}?',
        'hint': 'Sign in to {app} on its page in your browser. "Show login" on this page gives you its user name and password.',
        'kind': 'yesno',
        'yes': 'Yes, I am in',
        'no': NOT_YET,
        'example': {'app': 'Jellyfin'},
    },
    # ---- Tailscale
    'tailscale_connected': {
        'screen': PHONE,
        'title': 'Is this server connected to Tailscale?',
        'hint': 'The Tailscale page in your browser says so once you have signed in and pressed Connect.',
        'kind': 'yesno',
        'yes': 'Yes, it is connected',
        'no': NOT_YET,
    },
    'tailscale_https': {
        'screen': PHONE,
        'title': 'Did you switch on both settings in Tailscale?',
        'hint': 'On the Tailscale DNS page, "MagicDNS" and "HTTPS Certificates" must both be on. They give each app a safe address.',
        'kind': 'yesno',
        'yes': 'Yes, both are on',
        'no': NOT_YET,
    },
    'phone_ready': {
        'screen': PHONE,
        'title': 'Is your phone set up?',
        'hint': 'Yes when the apps open on the phone, also with Wi-Fi off.',
        'kind': 'yesno',
        'yes': 'Yes, it works',
        'no': NOT_YET,
    },
    # ---- connecting the media apps
    'source_filter': {
        'screen': CONNECTING,
        'title': 'Looking for a download source by name?',
        'hint': 'A few letters of its name shorten the list.',
        'kind': 'text',
        'send': 'Show matching sources',
        'skip': '',
        'skip_label': 'Show all sources',
        'how': 'Type part of a name and press Enter. Enter alone shows them all.',
    },
    'source_account_ready': {
        'screen': CONNECTING,
        'title': 'Do you have your account at {source} ready?',
        'hint': '{source} needs an account of its own. Have its user name and password, or its key, at hand.',
        'kind': 'yesno',
        'yes': 'Yes, I have it',
        'no': NOT_YET,
        'example': {'source': 'ExampleTracker'},
    },
    'source_saved': {
        'screen': CONNECTING,
        'title': 'Is {source} saved in Prowlarr now?',
        'hint': 'Prowlarr opened in your browser. Fill in what it asks for {source}, press Test, then Save.',
        'kind': 'yesno',
        'yes': 'Yes, it is saved',
        'no': NOT_YET,
        'example': {'source': 'ExampleTracker'},
    },
    'qbit_user': {
        'screen': CONNECTING,
        'title': 'What is the user name of your download app (qBittorrent)?',
        'hint': 'It is "admin" unless you changed it.',
        'kind': 'text',
        'send': 'Next',
        'skip': '',
        'skip_label': 'Use admin',
        'how': 'Type it and press Enter. Enter alone means admin.',
    },
    'qbit_password': {
        'screen': CONNECTING,
        'title': 'What is the password of your download app (qBittorrent)?',
        # Not "is not kept": the apps that download keep it, as their way to the download app.
        'hint': 'Sonarr, Radarr and Lidarr save it in their own settings, to reach the download app. '
        'NekoServer saves no copy of it.',
        'kind': 'secret',
        'send': 'Connect',
    },
    'new_recommended_sources': {
        'screen': CONNECTING,
        'title': 'Add the new recommended download sources to Prowlarr?',
        'hint': 'This version of NekoServer recommends {sources}. Prowlarr does not have them yet. '
        'The sites that Cloudflare guards are opened through Byparr. Your own sources stay as they are.',
        'kind': 'yesno',
        'yes': 'Add them',
        'no': 'Leave Prowlarr as it is',
        'example': {'sources': 'Torrentio, YTS and EZTV'},
    },
    'tmdb_key': {
        'screen': CONNECTING,
        'title': 'Paste your TMDB API key, to stream what the server does not have',
        'hint': 'Jellyfin looks up films and shows you do not have at TMDB, a free film database. '
        'Make an account at themoviedb.org, then open Settings, API, and copy the API key. '
        'Jellyfin saves it in its own settings.',
        'kind': 'secret',
        'send': 'Save this key',
        'skip': '',
        'skip_label': 'Continue without a TMDB key',
    },
    # ---- downloads through a VPN (download_vpn.py)
    'vpn_file': {
        'screen': VPN,
        'title': 'Where is the file from your VPN provider?',
        'hint': 'On your VPN provider\'s website, download a WireGuard file (.conf) or an OpenVPN file (.ovpn) '
        'for one server, save it on this server, and enter where it is, for example /home/you/Downloads/vpn.conf. '
        'Setup saves a copy that only the system can read. Without a file, the VPN stays off. You can add '
        'the file on the dashboard later.',
        'kind': 'text',
        'send': 'Use this file',
        'skip': '',
        'skip_label': 'Continue without a VPN',
        'variants': {
            'new': {},
            # A rebuilt server whose old one used a VPN (download_vpn.held).
            'back': {
                'hint': 'Your old server downloaded through a VPN, and the backup does not hold its file. On your VPN '
                'provider\'s website, download a WireGuard file (.conf) or an OpenVPN file (.ovpn) for one server, save it '
                'on this server, and enter where it is, for example /home/you/Downloads/vpn.conf. Without it, '
                'qBittorrent stays stopped.',
                'skip_label': 'I do not have the file now',
            },
        },
    },
    'vpn_go_without': {
        'screen': VPN,
        'title': 'Download without the VPN from now on?',
        'hint': 'qBittorrent came back with the downloads of your old server. Without the VPN it goes on with them from your '
        'home address, which others can see. If you keep it stopped, you can add the VPN file later on the Apps page of '
        'the dashboard.',
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Download without the VPN',
        'no': 'Keep qBittorrent stopped',
    },
    'vpn_user': {
        'screen': VPN,
        'title': 'What is the username for this VPN file?',
        'hint': 'Your OpenVPN file asks for a username and password. Many providers give special ones for this '
        '(called "service credentials" or "manual setup"), not the ones you sign in to their website with.',
        'kind': 'text',
        'send': 'Next',
    },
    'vpn_password': {
        'screen': VPN,
        'title': 'What is the password for this VPN file?',
        'hint': 'Setup saves it with the VPN file, where only the system can read it.',
        'kind': 'secret',
        'send': 'Save password',
    },
    # ---- alerts
    'alert_arrived': {
        'screen': ALERTS,
        'title': 'Did the test message arrive on your phone?',
        'hint': '{said} Look at your phone now: a message called "NekoServer test" should be there.',
        'kind': 'yesno',
        'yes': 'Yes, it arrived',
        'no': NOT_YET,
        'example': {'said': 'The alert server accepted the test message.'},
    },
    'alerts_token': {
        'screen': ALERTS,
        'title': 'Does your alerts topic have an access token? Paste it here',
        'hint': 'Only private topics have one.',
        'kind': 'secret',
        'send': 'Save token',
        'skip': '',
        'skip_label': 'Continue without a token',
    },
    'alerts_switch': {
        'screen': ALERTS,
        'title': 'Send alerts to the new topic?',
        'hint': 'Your settings name a different alerts topic from the one alerts go to now.',
        'kind': 'yesno',
        'yes': 'Use the new one',
        'no': 'Keep the old one',
    },
    # ---- the outage monitor
    # ---- the assistant
    'existing_media': {
        'screen': YOUR_MEDIA,
        'title': 'Do you already have films, shows or music that this server should use?',
        'hint': 'On this server, on another drive, or on a NAS (a storage device on your home network) whose folder is connected to '
        'this server. '
        'Nothing in your folder is changed.',
        'kind': 'yesno',
        'yes': 'Yes, I have some',
        'no': 'No, start empty',
    },
    # The questions about one kind (variant: movies, tv or music), each written whole for it.
    'existing_folder': {
        'screen': YOUR_MEDIA,
        'kind': 'text',
        'send': USE_FOLDER,
        'skip': '',
        'how': 'Type the folder, then press Enter. Enter alone when you have none.',
        'variants': {
            'movies': {
                'title': 'Which folder holds your films?',
                'hint': 'The folder as this server sees it, such as /mnt/tank/films. For a NAS that is where its shared '
                'folder is connected here, not its network address.',
                'skip_label': 'I have no films',
            },
            'tv': {
                'title': 'Which folder holds your shows?',
                'hint': 'The folder as this server sees it, such as /mnt/tank/shows. For a NAS that is where its shared '
                'folder is connected here, not its network address.',
                'skip_label': 'I have no shows',
            },
            'music': {
                'title': 'Which folder holds your music?',
                'hint': 'The folder as this server sees it, such as /mnt/tank/music. For a NAS that is where its shared '
                'folder is connected here, not its network address.',
                'skip_label': 'I have no music',
            },
        },
        'example': {'variant': 'movies'},
    },
    'existing_more_folder': {
        'screen': YOUR_MEDIA,
        'kind': 'text',
        'send': USE_FOLDER,
        'skip': '',
        'skip_label': 'Done adding folders',
        'how': 'Type the folder, then press Enter. Enter alone when there are no more.',
        'variants': {
            'movies': {
                'title': 'Do you have films in another folder?',
                'hint': 'Your films can be in up to {cap} folders, each one used where it is. Nothing in them is '
                'changed.',
            },
            'tv': {
                'title': 'Do you have shows in another folder?',
                'hint': 'Your shows can be in up to {cap} folders, each one used where it is. Nothing in them is '
                'changed.',
            },
            'music': {
                'title': 'Do you have music in another folder?',
                'hint': 'Your music can be in up to {cap} folders, each one used where it is. Nothing in them is '
                'changed.',
            },
        },
        'example': {'variant': 'movies', 'cap': 8},
    },
    'existing_use': {
        'screen': YOUR_MEDIA,
        'hint': 'Your folder stays as it is either way.',
        'kind': 'choice',
        'choices': [
            ('1', 'Use the files where they are (nothing is copied)'),
            ('2', 'Copy them into the NekoServer library'),
        ],
        'how': FIRST_OF_TWO,
        'first': True,
        'variants': {
            'movies': {'title': 'How should this server use your films?'},
            'tv': {'title': 'How should this server use your shows?'},
            'music': {'title': 'How should this server use your music?'},
        },
        'example': {'variant': 'movies'},
    },
    'existing_backup': {
        'screen': YOUR_MEDIA,
        'title': 'Back this up too?',
        'kind': 'choice',
        'choices': [('1', 'Yes, back it up (recommended)'), ('2', 'No, I keep my own copy')],
        'how': FIRST_OF_TWO,
        'first': True,
        # Asked of music on a NAS share; the dashboard's Media folders page asks it of a
        # folder made on an Extra drive too (variant "made").
        'variants': {
            'share': {
                'hint': "Your music on the network share can be copied each night with the music backup, onto the "
                "backups' drive. That needs as much room there as the folder takes. Nothing in your folder is "
                'changed.',
            },
            'made': {
                'hint': "Your music in the new folder can be copied each night with the music backup, onto the "
                "backups' drive. That needs as much room there as the folder takes. Nothing in your folder is "
                'changed.',
            },
        },
        'example': {'variant': 'share'},
    },
    'existing_new_files': {
        'screen': YOUR_MEDIA,
        'hint': 'New downloads go into this folder. The files already there stay where they are.',
        'kind': 'yesno',
        'yes': 'Yes, save new ones here',
        'no': 'No, in the NekoServer library',
        'variants': {
            'movies': {'title': 'Save new films here too?'},
            'tv': {'title': 'Save new shows here too?'},
            'music': {'title': 'Save new music here too?'},
        },
        'example': {'variant': 'movies'},
    },
    'existing_new_place': {
        'screen': YOUR_MEDIA,
        'kind': 'choice',
        'choices': [('1', 'In the NekoServer library'), ('2', 'In another folder of mine')],
        'how': FIRST_OF_TWO,
        'first': True,
        'variants': {
            'movies': {'title': 'Where should new films be saved?'},
            'tv': {'title': 'Where should new shows be saved?'},
            'music': {'title': 'Where should new music be saved?'},
        },
        'example': {'variant': 'movies'},
    },
    'existing_new_folder': {
        'screen': YOUR_MEDIA,
        'hint': 'The folder as this server sees it. The apps must be able to write there.',
        'kind': 'text',
        'send': USE_FOLDER,
        'skip': '',
        'skip_label': 'Save them in the NekoServer library',
        'how': 'Type the folder, then press Enter. Enter alone saves them in the NekoServer library.',
        'variants': {
            'movies': {'title': 'Which folder should new films be saved in?'},
            'tv': {'title': 'Which folder should new shows be saved in?'},
            'music': {'title': 'Which folder should new music be saved in?'},
        },
        'example': {'variant': 'movies'},
    },
    'assistant_model': {
        'screen': 'Ask Neko, the AI assistant',
        'title': 'Which AI assistant do you want?',
        'hint': 'Larger models may give more detailed answers, but use more memory and can respond more slowly. '
        'The list above says what each needs.',
        'kind': 'choice',
        'how': 'Type its number, then press Enter. Enter alone chooses {default}.',
        'example': {'default': 'no assistant'},
    },
    # ---- Steam on your TV
    'tv_big_picture': {
        'screen': STEAM,
        'title': 'Open Steam in Big Picture mode when this server starts?',
        'hint': "Big Picture is Steam's full-screen view, made for a TV and a controller.",
        'kind': 'yesno',
        'yes': 'Open automatically',
        'no': "I'll open Steam myself",
        'how': 'Type yes or no, then press Enter. Enter alone means yes.',
    },
    'tv_worked': {
        'screen': STEAM,
        'title': 'Did everything work on the TV?',
        'hint': 'Steam, the controller, and the picture and sound.',
        'kind': 'yesno',
        'yes': 'Yes, all of it',
        'no': NOT_YET,
    },
    # ---- the first checkup's tests
    'test_passed': {
        'screen': 'Checking the finished server',
        'title': 'Did this test work: {name}?',
        'hint': 'Answer yes only if you saw it work yourself.',
        'kind': 'yesno',
        'yes': 'Yes, I saw it work',
        'no': NOT_YET,
        'example': {'name': 'A photo taken on the phone appears in Immich'},
    },
    # ---- a server built again: its apps brought back from the backups (bring_back.py)
    'bring_back': {
        'screen': BRING_BACK,
        'title': 'Bring your apps back as they were on {date}?',
        'hint': 'Setup found a backup of your old server on {place}. It holds {held}. Setup puts everything in place '
        'before the apps start. The backup is not changed. If you start with empty apps, setup does not ask again.',
        'kind': 'yesno',
        'yes': 'Bring everything back',
        'no': 'Start with empty apps',
        'example': {
            'date': '2026-12-30 04:15 CET',
            'place': 'the media drive',
            'held': "the settings and lists of Jellyfin and Sonarr, Immich's albums and people, and your app logins, and "
            'the download VPN if you used it',
        },
        'variants': {
            'old': {},
            # Backups that name no drive, on a server with nothing on it yet (bring_back.perhaps_found).
            'perhaps': {
                'hint': "Setup found a backup on {place}, but it can't tell which server made it. It holds {held}. Choose "
                '"Bring everything back" if you built your server again or gave it a new apps drive. If you have only just '
                'chosen your first apps, choose "Start with empty apps": you lose nothing. The backup is not changed.',
            },
        },
    },
    'old_backup_password': {
        'screen': BRING_BACK,
        'title': 'What is the backup password of your old server?',
        'hint': "You chose it when you set that server up. It opens your app logins. It is not the dashboard PIN or an app's "
        'password.',
        'kind': 'secret',
        'send': 'Open the backup',
        'skip': '',
        'skip_label': 'Go on without the logins',
        'variants': {
            'logins': {},
            'usb': {
                'hint': 'You chose it when you set that server up. The app settings on the USB backup drive open only with '
                "it. It is not the dashboard PIN or an app's password.",
                'skip_label': 'Go on without the app settings',
            },
        },
    },
    'bring_back_without': {
        'screen': BRING_BACK,
        'title': 'Go on without {parts}?',
        'hint': 'Setup could not bring this back; the reason is above. Going on starts it empty, and setup does not '
        'offer to bring it back again. The backup stays, and RECOVERY.md says how to use it by hand.',
        # The safe answer stands out: nothing starts empty while it can still be tried again.
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'above': True,
        'yes': 'Go on without it',
        'no': 'Stop here, to try again',
        'example': {'parts': 'Sonarr'},
        'variants': {
            'empty': {},
            'kept': {
                'hint': 'Setup could not bring this back; the reason is above. Going on keeps what it has on this server now, '
                'and setup does not offer to bring the old one back again. The backup stays, and RECOVERY.md says how to '
                'use it by hand.',
            },
        },
    },
    'bring_back_with_losses': {
        'screen': BRING_BACK,
        'title': "What should setup do about the files it can't read?",
        'hint': 'Setup can still bring {app} back with everything that can be read. The names of the other files are in '
        '{names} . The old backups stay until you delete them.',
        'kind': 'choice',
        'above': True,
        'first': True,
        'how': 'Type 1, 2 or 3, then press Enter. Enter alone takes the first.',
        'choices': [],
        'example': {'app': 'Immich', 'names': '/srv/nekoserver/reports/photos-not-restored.txt'},
        'variants': {
            'empty': {
                'choices': [
                    ('1', 'Stop here, to connect another backup and try again'),
                    ('2', 'Bring back everything else, without these files'),
                    ('3', 'Go on without the old {app}: it starts empty'),
                ],
            },
            'kept': {
                'choices': [
                    ('1', 'Stop here, to connect another backup and try again'),
                    ('2', 'Bring back everything else, without these files'),
                    ('3', 'Go on without the old {app}: the one here stays'),
                ],
            },
        },
    },
    'bring_back_replace': {
        'screen': BRING_BACK,
        'title': 'Put your old apps in the place of the ones here?',
        'hint': 'Setup found a backup of your old server, from {date}, with apps that already have data on this server: '
        '{apps}. Yes puts the old ones back. What you added to these apps on this server is then no longer in them: '
        'setup sets it aside in a folder of its own and deletes nothing. The backup is not changed.',
        # The safe answer stands out: what the apps have now goes on.
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Put the old apps back',
        'no': 'Keep the apps as they are',
        'example': {'date': '2026-12-30 04:15 CET', 'apps': 'Sonarr and Immich'},
    },
    'immich_without_photos': {
        'screen': BRING_BACK,
        'title': 'Start Immich empty, without your old albums?',
        'hint': "Immich's albums and people are in the backup, but its photos are not on this server yet. Choose this "
        'only if you do not have the photos any more. The backup stays.',
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Start Immich empty',
        'no': 'Wait for the photos',
    },
    'immich_replace_without_photos': {
        'screen': BRING_BACK,
        'title': 'Put your old Immich back without a backup of its photos?',
        'hint': 'Setup found neither the old photos on this server nor a backup of them. Albums and people come back, and '
        'every photo that is not here shows as missing. The Immich here is set aside, and nothing is deleted.',
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Put it back without them',
        'no': 'Wait for the USB drive',
    },
    'nextcloud_without_files': {
        'screen': BRING_BACK,
        'title': 'Bring Nextcloud back without its files?',
        'hint': "Nextcloud's accounts, calendars and contacts are in the backup, but no connected USB backup drive holds its "
        'files. Choose this only if the files are gone. The links people shared to their files are then gone too.',
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Bring it back without files',
        'no': 'Wait for the USB drive',
    },
    # ---- Family Nest: restoring this home's folders on a new server (modules/family_nest.py)
    'nest_restore': {
        'screen': NEST,
        'title': 'Is this server replacing one backed up to Family Nest?',
        'hint': "Then you can restore its folders from the family member's server. You need the Recovery Kit of "
        'the server that was backed up: the USB key it was saved on, or the kit\'s text.',
        # Most homes are new: a restore is chosen on purpose.
        'main': setup_progress.ANSWER_NO,
        'kind': 'yesno',
        'yes': 'Restore from Family Nest',
        'no': 'Continue without restoring',
    },
    'nest_switch_off': {
        'screen': NEST,
        'title': 'Switch off Family Nest?',
        'hint': 'This server keeps Family Nest backups for other homes: {slots}. If you switch it off, its backup service '
        'stops. They can then no longer back up here or restore from here until you switch it on again, so they '
        'cannot reach their copy away from home. Their backups stay on the media drive. Tell them first. Type switch off to go on. Anything else keeps Family Nest on.',
        'kind': 'text',
        'example': {'slots': 'Amy (500 GB)'},
    },
    'nest_kit_where': {
        'screen': NEST,
        'title': 'Where is your Recovery Kit?',
        'hint': 'Choose the USB key it was saved on, or type the kit\'s text (it starts with NEST1-). '
        f'A USB key plugged in just now shows after "{REFRESH_USB_KEYS}".',
        'kind': 'choice',
    },
    'nest_kit_passphrase': {
        'screen': NEST,
        'title': 'What is the passphrase of the Recovery Kit?',
        'hint': 'The passphrase you chose when you saved the kit (12 characters or more), not the dashboard PIN.',
        'kind': 'secret',
        'send': 'Open the kit',
    },
    'nest_kit_text': {
        'screen': NEST,
        'title': 'Paste the Recovery Kit',
        'hint': 'The text that starts with NEST1-, from the Family Nest page of the server that was backed up.',
        'kind': 'secret',
        'send': 'Connect',
    },
    'nest_restore_point': {
        'screen': NEST,
        'title': 'Which backup should come back?',
        'hint': 'The newest is first, each with the folders it brings back. Choose one whose folders you know. '
        'Each folder comes back to its own place. A file already there stays as it is and is never overwritten.',
        'kind': 'choice',
    },
    # ---- recovery
    # Section 2, "Review this restore": the one approval of a restore, asked under the
    # review of what was chosen (recovery_wizard.review). Nothing is written before it.
    'restore_approve': {
        'screen': 'Recovery',
        'title': 'Restore these items now?',
        'hint': 'Nothing has been changed so far. "Go back" restores nothing.',
        'kind': 'yesno',
        'yes': 'Restore selected items',
        'no': 'Go back',
        'how': 'Type yes to restore, or no to go back, then press Enter. Enter alone does nothing.',
        'above': True,
    },
    # Asked only when a monthly snapshot's app versions are not all on this PC (worked
    # out from what the snapshot holds and what Docker has, never asked).
    'restore_app_versions': {
        'screen': 'Recovery',
        'title': 'Put the app versions saved in this snapshot back on this server too?',
        'hint': '{found} The settings and databases in the snapshot were made with exactly these versions, so a '
        'rebuilt server needs them. They are added to the program that runs the apps (Docker) and take '
        '{size} there. No app is started or replaced.',
        'kind': 'yesno',
        'yes': 'Yes, put them back too',
        'no': 'No, only unpack the settings and databases',
        'example': {
            'found': '3 of the 9 app versions this snapshot was made with are not on this server.',
            'size': '6.2 GB',
        },
    },
    # Section 3, "Check or repair a drive". The check and the repair are two actions.
    'check_drive': {
        'screen': 'Recovery',
        'title': 'Stop every app and check this drive now?',
        'hint': 'The check only looks: it changes nothing on the drive. The apps are off until it has finished.',
        'kind': 'yesno',
        'yes': 'Check it now',
        'no': 'Not now',
        'how': 'Type yes to check, or no to leave everything as it is, then press Enter. Enter alone does nothing.',
        'above': True,
    },
    'repair_drive': {
        'screen': 'Recovery',
        'title': 'Stop every app and repair this drive now?',
        'hint': 'A repair changes the drive and cannot be undone. You approve it with the drive\'s name: {name}',
        'kind': 'text',
        'send': 'Repair this drive',
        'how': 'Type {name} and press Enter to repair. Anything else, or Enter alone, leaves the drive as it is.',
        'above': True,
        'example': {'name': 'sdb1'},
    },
    'fix_copies': {
        'screen': 'Recovery',
        'title': 'Fix these backup copies now?',
        'hint': 'Only the backup drives change. NekoServer moves a damaged copy aside on its drive and never deletes it.',
        'kind': 'yesno',
        'yes': 'Fix them',
        'no': 'Not now',
        'how': 'Type yes to fix them, or no to leave them as they are, then press Enter. Enter alone does nothing.',
        'above': True,
    },
}


def words(key, **values):
    """A question's own words with its values put in: {'title', 'hint', ...}. A question
    written whole for each of several cases (`variants`) takes the words of the one
    named by the value `variant`."""
    entry = {**Q[key], **Q[key].get('variants', {}).get(values.get('variant'), {})}

    def filled(text):
        return text.format(**values) if values and isinstance(text, str) else text

    found = {name: filled(entry.get(name, '')) for name in ('title', 'hint', 'yes', 'no', 'send', 'skip_label')}
    found['kind'] = entry['kind']
    found['choices'] = [(answer, filled(label)) for answer, label in entry.get('choices', ())]
    found['how'] = filled(entry.get('how')) or HOW[entry['kind']] + (OPTIONAL if 'skip' in entry else '')
    found['skip'] = entry.get('skip')
    return found


def terminal(key, choices=None, **values):
    """What the terminal asks: the question, its hint, its choices by number, and how to answer."""
    asked = words(key, **values)
    lines = ['', asked['title']]
    if asked['hint']:
        lines.append(asked['hint'])
    for answer, label in choices if choices is not None else asked['choices']:
        lines.append(f'  {answer or "Enter"}) {label}')
    return '\n'.join(lines) + '\n' + asked['how'] + ' '


def window(key, choices=None, **values):
    """What the setup window shows for the question: its page."""
    asked = words(key, **values)
    choices = choices if choices is not None else asked['choices']
    page = {
        'title': asked['title'],
        'hint': asked['hint'],
        'kind': asked['kind'],
        'choices': [{'answer': answer, 'label': label} for answer, label in choices],
        'send': asked['send'] or 'Save',
        'above': bool(Q[key].get('above')),
        'skip': asked['skip'],
        'skip_label': asked['skip_label'],
        # Enter alone takes the first in the terminal: the window shows it as the main button.
        'first': Q[key].get('first') is True,
        # The answer shown as the main button: "yes" unless the question names another
        # (where the terminal's default, or the safe answer, is no).
        'main': Q[key].get('main', setup_progress.ANSWER_YES if asked['kind'] == 'yesno' else None),
    }
    if asked['kind'] == 'yesno':
        page['choices'] = [
            {'answer': setup_progress.ANSWER_YES, 'label': asked['yes']},
            {'answer': setup_progress.ANSWER_NO, 'label': asked['no']},
        ]
    return page


@contextlib.contextmanager
def shown(key, choices=None, leave=False, extra=None, **values):
    """While this is active the setup window shows the question in its own words, whatever
    the terminal is asked with. `leave`: the question may be left for later (a step the
    person confirms): the window has "Finish this step later", which does what Ctrl+D does.
    `extra`: more the page shows (a step's links and its "Open again": guided_setup.handoff)."""
    page = window(key, choices, **values)
    if leave and not page['skip_label']:
        page['skip_label'] = FINISH_LATER
    with setup_progress.page('ask', {'answer': ''}, leave=leave, **page, **(extra or {})):
        setup_progress.page_asks('answer')
        yield


def ask(key, prompt=None, choices=None, leave=False, **values):
    """Ask the question in both places and return what was answered, as typed: the window's
    buttons give the same answers the terminal takes. `choices`: [(answer, label)] for a
    list made at run time (the connections of this PC, the drives). `leave`: as for shown.
    EOFError when the question was left (Ctrl+D, or the window's button for it)."""
    prompt = prompt or input
    with shown(key, choices, leave=leave, **values):
        return prompt(terminal(key, choices, **values))


def yes_no(key, prompt=None, output=None, leave=False, others=(), extra=None, **values):
    """A yes/no question: True, False, or None when it was left (Ctrl+D). `others`: more
    words it takes, returned as they are (guided_setup.yes_no); `extra`: as for shown."""
    import guided_setup

    asked = words(key, **values)
    text = '\n' + asked['title'] + ('\n' + asked['hint'] if asked['hint'] else '')
    with shown(key, leave=leave, extra=extra, **values):
        return guided_setup.yes_no(text, prompt, output, how='\n' + asked['how'] + ' ', others=others)
