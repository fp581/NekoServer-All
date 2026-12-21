"""Private, durable installer credentials; never put secrets in public reports."""

import contextlib
import getpass
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import string

import setup_progress
import questions
from neko_common import (
    nextcloud_enabled,
    APPS as CATALOG,
    SHARED,
    atomic_json,
    atomic_write,
    ensure_directory,
    immich_wanted,
    media_services,
    safe_path,
)

# Each account: (what it is, the app's local port).
ADMIN = ' administrator'
APPS = {
    account: (CATALOG[app][0] + role, CATALOG[app][2])
    for account, app, role in (
        ('jellyfin', 'jellyfin', ADMIN),
        ('navidrome', 'navidrome', ADMIN),
        ('navidrome_listener', 'navidrome', ' listener (non-admin)'),
        *(
            (app, app, ADMIN)
            for app in (
                'sonarr',
                'radarr',
                'bazarr',
                'lidarr',
                'prowlarr',
                'qbittorrent',
                'seerr',
                'immich',
                'nextcloud',
            )
        ),
    )
}
# The private store of every login, on the SSD. Its place is shared.json's, so that Ask Neko
# (assist.rs known_secrets) reads the same file to keep each login out of what its model sees.
STORE = PurePosixPath(SHARED['secrets']['accounts'])
CREDENTIALS = STORE.name
EMAIL_LOGINS = {'immich', 'seerr'}
STATES = {'planned', 'started', 'verified', 'needs_setup'}
# Secrets of the server itself, chosen on the accounts page with the app logins:
# made for you, or typed, and shown again with "Show login". {key: what it is}. Ask Neko
# keeps every value under "others" out of what its model sees, a new one too.
# smbpasswd -s reads each line into 255 bytes: a longer password is cut, the two halves
# differ, and it says only "Mismatch - password unchanged" (tried with Samba 4.19).
SAMBA_LONGEST = 254
OTHERS = {'dashboard_pin': 'Dashboard PIN', 'shared_folders': 'Shared folders password'}
# The accounts page asked before the one approval (ask_ahead), for the steps of the same
# run: {'mode', 'apps': {app: entry}, 'others': {key: value}, and 'backup': the backup
# password}. Written to the store once the app drive is mounted (collect), never before;
# the backup password never: it is kept in memory for the monthly backups step only.
AHEAD = {}
# The backup password's row on the accounts page. It is always chosen by the person,
# also with passwords made for you: it
# is the one thing needed to open the saved app logins in a backup on a new or rebuilt
# server, so one made for you, kept only on this server, would be lost with it.
BACKUP_KEY = 'backup_password'
BACKUP_NAME = 'Backup password'
BACKUP_NOTE = (
    'You choose this one yourself: you need it to open the saved app logins in your backups on a new or '
    'rebuilt server, and it cannot be recovered or shown again, so write it down.'
)
BACKUP_LATER = 'not chosen yet; it is asked at the end of setup.'


def enabled(config):
    opts = config.get('accounts', {})
    if not isinstance(opts, dict) or type(opts.get('enabled', False)) is not bool:
        raise RuntimeError('accounts.enabled must be a boolean')
    return opts.get('enabled', False)


# Said when a folder worked out from the settings' data_mount does not lie on the SSD.
OUTSIDE = 'Account storage must lie on the app SSD'


def folder(config):
    return safe_path(Path(config['data_mount']) / STORE.parent)


def check_parent(root):
    parent = safe_path(root.parent)
    if parent.exists():
        info = parent.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError('Account storage parent must be root-owned and not writable by other users')


def private(path, directory=False):
    path = safe_path(path)
    info = path.stat()
    expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not expected or info.st_uid != 0 or info.st_mode & 0o077 or (not directory and info.st_nlink != 1):
        raise RuntimeError('Account storage must be private, root-owned and free of linked files')


def control(text):
    return any(ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in text)


def existing_name_ok(app, username):
    """A login you already have in the app (NekoServer only signs in with it): the names
    the apps themselves allow, such as `mary.smith`, `Mary Smith`, `1stuser` or Immich's
    `admin@localhost`. Still refused: control characters, spaces at either end, and for
    Nextcloud a character its own names can't have (such as `:`, which would split the
    HTTP sign-in) or a leading `-` (Nextcloud's command line would read it as an option)."""
    if not 1 <= len(username) <= 128 or control(username) or username != username.strip():
        return False
    if app in EMAIL_LOGINS:
        return bool(re.fullmatch(r'[^\s@]+@[^\s@]+', username))
    # Nextcloud's own rule for a name (modules/nextcloud.py ACCOUNT_NAME), and never a
    # leading "-" (its command line would read it as an option).
    return app != 'nextcloud' or bool(re.fullmatch(r"[a-zA-Z0-9 _.@'-]+", username) and username[0] != '-')


def name_ok(app, username, existing):
    """An existing login is taken as the app has it; one NekoServer creates follows its
    own stricter pattern."""
    if existing and isinstance(username, str):
        return existing_name_ok(app, username)
    if app in EMAIL_LOGINS:
        return bool(re.fullmatch(r'[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', username)) and len(username) <= 128
    return bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}', username))


def validate_login(app, username, password, existing=False):
    valid = name_ok(app, username, existing)
    if not valid and existing:
        raise ValueError(
            'Enter the login exactly as the app has it (1-128 characters, no control characters'
            + (
                "; for Nextcloud only letters, digits, spaces and _ . @ ' -, not starting with -"
                if app == 'nextcloud'
                else ''
            )
            + ')'
        )
    if not valid:
        raise ValueError(
            'Enter a valid email login'
            if app in EMAIL_LOGINS
            else 'Username: start with a letter; use 1-32 letters, digits, underscores or hyphens'
        )
    least = 1 if existing else 12  # a login the app has already may be as short as the app allows
    if (
        not isinstance(password, str)
        or not least <= len(password) <= 128
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in password)
    ):
        raise ValueError(f'Password must contain {least}-128 characters and no control characters')


def generate_other(key):
    """A PIN of 8 digits, or a password of 32 letters and digits."""
    if key == 'dashboard_pin':
        return ''.join(secrets.choice(string.digits) for _ in range(8))
    return generate('shared')[1]


# Said when a PIN being chosen is one anyone tries first.
EASY_PIN = 'That PIN is easy to guess (a digit or group repeated, or a run like 123456): choose another'


def easy_pin(pin):
    """True for a PIN anyone tries first: a digit or a short group repeated (000000,
    121212, 123123) or a straight run up or down (123456, 987654). Only a PIN being
    chosen is refused for it; one already saved keeps working."""
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    return steps in ({1}, {-1}) or any(pin[n:] == pin[:-n] for n in range(1, len(pin) // 2 + 1))


def validate_other(key, value):
    """The dashboard PIN: 6 to 8 digits (0-9), or nothing (no PIN). The shared folders'
    password: 12 to 128 characters and no control characters."""
    if key == 'dashboard_pin':
        if value and not re.fullmatch(r'\d{6,8}', value, re.ASCII):
            raise ValueError('A PIN is 6 to 8 digits (0-9)')
        return
    if not isinstance(value, str) or not 12 <= len(value) <= 128 or control(value):
        raise ValueError('Password must contain 12-128 characters and no control characters')
    if key == 'shared_folders' and len(value.encode()) > SAMBA_LONGEST:
        raise ValueError('That password is too long for Samba: use fewer letters with accents or emoji')


def other(config, key):
    """A server secret chosen on the accounts page: in this run's answers, else in the
    store; None when there is none."""
    if key in AHEAD.get('others', {}):
        return AHEAD['others'][key] or None
    try:
        return load(config).get('others', {}).get(key) or None
    except (RuntimeError, OSError, KeyError):
        return None


def generate(app):
    username = 'neko_' + secrets.token_hex(6)
    if app in EMAIL_LOGINS:
        username += '@server.invalid'
    first = string.ascii_letters + string.digits
    alphabet = first + '-_'
    while True:
        # Never '-' or '_' first: a command line reads a value starting with '-' as an
        # option (Nextcloud's install would stop on one).
        password = secrets.choice(first) + ''.join(secrets.choice(alphabet) for _ in range(31))
        if all(
            any(ch in group for ch in password)
            for group in (string.ascii_lowercase, string.ascii_uppercase, string.digits)
        ):
            break
    return username, password


def drop_unfinished(root):
    """Remove the unfinished write a cut-off first save left (".credentials.json-xxxx",
    from atomic_write): it was never the store, and it may hold passwords."""
    for item in root.iterdir():
        if (
            item.name.startswith(('.credentials.json-', '.APP-CREDENTIALS.txt-'))
            and item.is_file()
            and not item.is_symlink()
        ):
            item.unlink()


def load(config):
    root = folder(config)
    # The SSD's path comes from the settings file: the store is read only once its folder
    # is proved to lie on the SSD with every link followed.
    if not os.path.realpath(root).startswith(os.path.realpath(config['data_mount']) + os.sep):
        raise RuntimeError(OUTSIDE)
    check_parent(root)
    if not root.exists():
        return {'format': 1, 'mode': 'per-app', 'apps': {}}
    private(root, directory=True)
    path = root / CREDENTIALS
    if not path.exists():
        drop_unfinished(root)
        if any(root.iterdir()):
            raise RuntimeError('Incomplete account store; preserve files and inspect before retrying')
        return {'format': 1, 'mode': 'per-app', 'apps': {}}
    private(path)
    if path.stat().st_size > 128_000:
        raise RuntimeError('Account store exceeds expected size')
    try:
        value = json.loads(path.read_text())
        check_store(value)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeError('Invalid private account store; contents preserved') from None
    return value


def check_store(value):
    """The account store as read from its file, checked entry by entry (ValueError,
    KeyError, TypeError or AttributeError when it is not one setup wrote)."""
    if (
        value.get('format') != 1
        or value.get('mode') not in ('generate', 'custom', 'per-app')
        or not isinstance(value.get('apps'), dict)
    ):
        raise ValueError
    others = value.get('others', {})
    if not isinstance(others, dict) or any(key not in OTHERS for key in others):
        raise ValueError
    for key, secret in others.items():
        validate_other(key, secret)
    for app, entry in value['apps'].items():
        if (
            app not in APPS
            or not isinstance(entry, dict)
            or entry.get('state') not in STATES
            or type(entry.get('allow_create')) is not bool
        ):
            raise ValueError
        validate_login(app, entry['username'], entry['password'], existing=not entry['allow_create'])


def save(config, value):
    root = folder(config)
    # As in load: written only to a folder proved to lie on the SSD.
    if not os.path.realpath(root).startswith(os.path.realpath(config['data_mount']) + os.sep):
        raise RuntimeError(OUTSIDE)
    check_parent(root)
    if root.exists():
        private(root, directory=True)
    else:
        ensure_directory(root, 0o700)
    for name in (CREDENTIALS, 'APP-CREDENTIALS.txt'):
        if (root / name).exists():
            private(root / name)
        safe_path(root / name)
    # A login another run saved since `value` was read (an app added on the dashboard, an
    # upgrade, while account-setup.py waits on a question) is kept, not written over.
    value['apps'] = {**load(config)['apps'], **value['apps']}
    atomic_json(root / CREDENTIALS, value)
    lines = [
        'NEKOSERVER APP CREDENTIALS',
        'Sensitive plaintext - root only. Keep any offline copy private.',
        'Only VERIFIED entries have passed an authenticated account check.',
        'Generated @server.invalid logins cannot receive email recovery messages.',
        '',
    ]
    for app in APPS:
        if app not in value['apps']:
            continue
        entry = value['apps'][app]
        lines.extend(
            [
                f'=== {APPS[app][0]} ===',
                f'Local URL: http://127.0.0.1:{APPS[app][1]}',
                f'Status: {entry["state"].upper()}',
                f'Username: {entry["username"]}',
                f'Password: {entry["password"]}',
                '',
            ]
        )
    for key, secret in value.get('others', {}).items():
        if secret:
            lines.extend([f'=== {OTHERS[key]} ===', f'Secret: {secret}', ''])
    atomic_write(root / 'APP-CREDENTIALS.txt', '\n'.join(lines) + '\n', 0o600)


def get(config, app, verified=False):
    """An app's saved login; for a server secret (OTHERS) its value as the password."""
    if app in OTHERS:
        secret = other(config, app)
        return {'username': '', 'password': secret, 'state': 'verified'} if secret else None
    entry = load(config)['apps'].get(app)
    if entry and (not verified or entry['state'] == 'verified'):
        return entry
    return None


def update(config, app, **changes):
    value = load(config)
    value['apps'][app].update(changes)
    save(config, value)


def selected(config, plan):
    result = []
    if 'media' in plan:
        result.extend(media_services(config))
        if 'navidrome' in result:
            result.insert(result.index('navidrome') + 1, 'navidrome_listener')
    if 'photos' in plan and immich_wanted(config):
        result.append('immich')
    if 'nextcloud' in plan and nextcloud_enabled(config):
        result.append('nextcloud')
    return [app for app in APPS if app in result]


# The accounts page's fields of one row: its user name, its password and that password again.
NAME_KEY = 'user:'
TYPED_KEY = 'pass:'
AGAIN_KEY = 'again:'


def typed_login(app, name, prompt, password_prompt, on_page):
    """One try at an app's login: the user name (or email), the password and the password
    again, as typed."""
    key = 'login_email' if app in EMAIL_LOGINS else 'login_name'
    if on_page:
        username = setup_progress.page_field(NAME_KEY + app, prompt, questions.terminal(key, app=name)).strip()
        password = setup_progress.page_field(
            TYPED_KEY + app, password_prompt, f'Password for {name} (it is not shown while you type): '
        )
        confirmation = setup_progress.page_field(AGAIN_KEY + app, password_prompt, 'The same password once more: ')
        return username, password, confirmation
    username = questions.ask(key, prompt, app=name).strip()
    # In the setup window the password and its second entry are one page.
    with setup_progress.password_page(name + ': password'):
        password = setup_progress.page_field(
            'password', password_prompt, f'Password for {name} (it is not shown while you type): '
        )
        confirmation = setup_progress.page_field('again', password_prompt, 'The same password once more: ')
    return username, password, confirmation


def ask_login(app, existing, value, prompt, password_prompt, output, on_page=False):
    """A login typed in: the user name (or email), the password and the password again.
    `on_page`: the accounts page is open (accounts_page), where the window shows every
    app's row at once and sends them together; alone, each entry is a page of its own."""
    name = APPS[app][0]
    while True:
        username, password, confirmation = typed_login(app, name, prompt, password_prompt, on_page)
        try:
            validate_login(app, username, password, existing=existing)
            if app == 'navidrome_listener' and value['apps'].get('navidrome', {}).get('username') == username:
                raise ValueError('The music listener must have a different username from the administrator')
            if password != confirmation:
                raise ValueError('Passwords did not match; try again')
        except ValueError as exc:
            output(str(exc))
            if on_page:
                setup_progress.page_set('problem', f'{name}: {exc}')  # said on the page, beside its rows
            continue
        return username, password


PAGE_TITLE = 'How would you like to set up your app accounts?'
PAGE_HINT = (
    'Each app you chose has its own account. NekoServer saves each login privately, so it can connect the apps '
    'and check them.'
)
EXISTING = (
    'This app already has data. Enter its current login. NekoServer does not change or reset the account in the app.'
)


def fresh(config, app):
    """The app has no data yet, so its first account is made by setup. With data there
    already, the login of the account it has is entered instead. Its data is looked for
    on the SSD and, for an app installed on a drive of its own (placement), on that drive
    too: the accounts page is asked before setup mounts that drive's folder at the SSD's
    place, and an app whose settings were kept there (the SSD replaced, say) must never be
    given a login it does not know."""
    actual_app = 'navidrome' if app == 'navidrome_listener' else app
    data = safe_path(Path(config['data_mount']) / 'appdata' / actual_app)
    # Looked at only once it is proved to lie on the SSD (its path comes from the settings).
    if not os.path.realpath(data).startswith(os.path.realpath(config['data_mount']) + os.sep):
        raise RuntimeError(OUTSIDE)
    kept = kept_elsewhere(config, actual_app)
    places = [data] + ([kept] if kept else [])
    return all(not place.exists() or (place.is_dir() and not any(place.iterdir())) for place in places)


def kept_elsewhere(config, app):
    """Where an app installed on a drive of its own keeps its settings on that drive
    (<drive>/nekoserver/appdata/<app>, which setup mounts at the SSD's place), or None for
    an app on the SSD. Checked to lie on that drive."""
    import placement
    from neko_common import drive_folder

    drive = placement.apps_elsewhere(config).get(app)
    if not drive:
        return None
    root = os.path.realpath(drive_folder(config, drive))
    folder = os.path.realpath(os.path.join(root, 'nekoserver', 'appdata', app))
    if not folder.startswith(root + os.sep):
        raise RuntimeError(OUTSIDE)
    return Path(folder)


# Where the recovery menu unpacks a list of app passwords ("The list of app passwords"):
# a new folder of root's, /root/nekoserver-passwords-<time>.
RESTORED = Path('/root')
RESTORED_GLOB = 'nekoserver-passwords-*/secrets/accounts/credentials.json'


def restored_login(app, root=RESTORED):
    """The login `app` had in the newest list of app passwords the recovery menu restored
    (root's own and private), as (username, password); None without one."""
    try:
        lists = sorted(root.glob(RESTORED_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in lists:
        try:
            private(path)
            entry = json.loads(path.read_text()).get('apps', {}).get(app)
            if isinstance(entry, dict):
                validate_login(app, entry['username'], entry['password'], existing=True)
                return entry['username'], entry['password']
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            continue  # a list that can't be read, or without this app: the next one
    return None


LIST_IN_BACKUP = (
    '  A list of your app passwords is in a backup: to look this login up, run  sudo bash install.sh --recover  '
    'and choose "The list of app passwords"; run setup again after that, and the login is taken from it.'
)


def existing_login(config, app, value, prompt, password_prompt, output, on_page=False, refused=None):
    """The login an app with data already has: from a list of app passwords the recovery
    menu restored, when it holds this app; otherwise typed, after saying where a backup's
    list is when there is one. Never one made up: the app would not know it. A restored
    login the same as `refused` (the saved one the app did not take) is not used: the
    login is typed instead."""
    found = restored_login(app)
    if found and found == refused:
        output(
            '  The list of app passwords you restored (in /root/nekoserver-passwords-<time>) has the same login '
            f'{APPS[app][0]} refused, so it is not used. Type the login it has now. To stop setup looking in that '
            'list, remove that folder.'
        )
    elif found:
        output(f'  Its login is taken from the list of app passwords you restored: username {found[0]}.')
        return found
    elif password_lists(config):
        output(LIST_IN_BACKUP)
    return ask_login(app, True, value, prompt, password_prompt, output, on_page=on_page)


# Where the backups keep the lists of app passwords on the HDD (recovery_wizard.py
# MONTHLY_DIR and PASSWORD_LISTS: each list is <run>/secrets.tar.cms). Only looked at here:
# the recovery menu itself is started by  install.sh --recover  alone.
PASSWORD_LIST_FOLDERS = ('backups/monthly', 'backups/password-lists')


def password_lists(config):
    """There is a list of app passwords in a backup on the HDD, for the recovery menu to open."""
    try:
        media = Path(config['media_mount'])
        return any(any(media.joinpath(folder).glob('*/secrets.tar.cms')) for folder in PASSWORD_LIST_FOLDERS)
    except (OSError, KeyError, TypeError):
        return False


def accounts_page(config, apps, others=(), backup=False):
    """While this is active, the logins of these apps are one page in the setup window:
    the one choice (strong passwords made for you, or your own logins) and a row for
    each app, typed in only where the choice or the app needs it. The window sends them
    together; the terminal is asked one at a time. No password is ever in an event: the
    page's fields carry no values."""
    fields = {'mode': '', 'problem': ''}
    rows = []
    for app in apps:
        fields.update({NAME_KEY + app: '', TYPED_KEY + app: '', AGAIN_KEY + app: ''})
        rows.append({'id': app, 'name': APPS[app][0], 'email': app in EMAIL_LOGINS, 'existing': not fresh(config, app)})
    for key in others:
        # A secret of the server: a password (or a PIN) and nothing else to type.
        fields.update({NAME_KEY + key: '', TYPED_KEY + key: '', AGAIN_KEY + key: ''})
        rows.append({'id': key, 'name': OTHERS[key], 'secret_only': True, 'pin': key == 'dashboard_pin'})
    if backup:
        # Typed in with either choice (`always`): a backup password is never made for you.
        fields.update({TYPED_KEY + BACKUP_KEY: '', AGAIN_KEY + BACKUP_KEY: ''})
        rows.append(
            {
                'id': BACKUP_KEY,
                'name': BACKUP_NAME,
                'secret_only': True,
                'always': True,
                'least': backup_least(),
                'note': BACKUP_NOTE,
            }
        )
    return setup_progress.page(
        'accounts',
        fields,
        title=PAGE_TITLE,
        hint=PAGE_HINT,
        choices=[list(choice) for choice in questions.Q['logins_who']['choices']],
        apps=rows,
        existing=EXISTING,
    )


def collect(config, apps, prompt=input, password_prompt=getpass.getpass, output=print, allow_corrections=True):
    """Persist each answer before deployment; retain saved answers on retry."""
    value = load(config)
    asking = (prompt, password_prompt, output)
    if allow_corrections:
        for app in apps:
            entry = value['apps'].get(app)
            if entry and entry['state'] == 'needs_setup':
                correct_unverified(config, app, entry, value, asking)
    if AHEAD.get('others'):
        take_others_ahead(value)
    missing = take_logins_ahead(config, value, [app for app in apps if app not in value['apps']])
    if not missing:
        save(config, value)  # Repair a missing human-readable export from JSON.
        return
    # The first time: one page for the choice and every app's row (accounts_page). The
    # choice made on the accounts page before the approval is not asked again.
    first = not value['apps']
    chosen = AHEAD.get('mode') in ('generate', 'custom')
    if first and chosen:
        value['mode'] = AHEAD['mode']
    with accounts_page(config, missing) if first else contextlib.nullcontext():
        if first and not chosen:
            value['mode'] = asked_mode(prompt, output)
        for app in missing:
            value['apps'][app] = new_login(config, app, value, asking, on_page=first)
            save(config, value)
    output('Account choices saved privately; passwords are not printed or written to installer logs.')


def made_for_you(config, apps, output=print):
    """Logins for apps added without a keyboard (the dashboard's Add apps page), made as
    "Create strong passwords for me" makes them, whatever was chosen before: nobody is at
    the server to type one. Only for apps with no data yet (account_credentials checks
    that first), so each account is made by setup with this login."""
    value = load(config)
    for app in apps:
        if app in value['apps']:
            continue
        username, password = generate(app)
        value['apps'][app] = {
            'username': username,
            'password': password,
            'state': 'planned',
            'allow_create': True,
            'source': 'generate',
        }
        save(config, value)
        output(
            f'{APPS[app][0]}: made a login with a strong password (username {username}). It is saved with your '
            'other app logins (ACCOUNT-SETUP.md says where).'
        )


def correct_unverified(config, app, entry, value, asking):
    """A saved login the app did not take: kept (Enter alone), or replaced by the login
    the app really has (c), which is then saved."""
    prompt, password_prompt, output = asking
    output(APPS[app][0] + ': saved login was not verified.')
    if entry['allow_create']:
        # Making the account did not finish. Files in the app's folder do not show that it
        # has an account (every app writes its own as soon as it starts), so c is only
        # for an account the person knows the app has.
        # How to answer in the terminal: the window has its own buttons for it.
        setup_progress.say_as(
            setup_progress.TERMINAL,
            output,
            '  Press Enter to let setup try to make its account again. Choose c only if it already had an '
            'account (its settings were kept from before), or you finished its setup yourself with a different '
            'login, and enter that login (the account in the app is not changed or reset).',
        )
    while True:
        answer = questions.ask('login_retry', prompt, app=APPS[app][0]).strip().lower()
        if answer in ('', 'c'):
            break
        setup_progress.say_as(setup_progress.TERMINAL, output, 'Press Enter alone, or type c.')
    if answer == 'c':
        refused = (entry.get('username'), entry.get('password'))
        username, password = existing_login(config, app, value, prompt, password_prompt, output, refused=refused)
        entry.update(
            username=username, password=password, state='planned', source='custom-existing', allow_create=False
        )
        save(config, value)


def take_others_ahead(value):
    """The PIN and the shared folders' password chosen on the page before the approval.
    One asked for and left empty takes the kept one away: it was asked because the
    server has none now (the PIN file removed to choose a new one, say), so the one
    kept from before opens nothing, and "Show login" would still show it."""
    others = value.setdefault('others', {})
    for key, chosen in AHEAD['others'].items():
        if chosen:
            others[key] = chosen
        else:
            others.pop(key, None)


def take_logins_ahead(config, value, missing):
    """The logins chosen on the accounts page before the approval, saved in `value` with
    its choice; returns the apps that still have none. A login made there for an app
    found since to have data of its own (its drive mounted by the storage step meanwhile)
    is not one the app knows: it is asked."""
    ahead = {
        app: AHEAD['apps'][app]
        for app in missing
        if app in AHEAD.get('apps', {}) and not (AHEAD['apps'][app]['allow_create'] and not fresh(config, app))
    }
    if not ahead:
        return missing
    value['mode'] = AHEAD.get('mode', value['mode'])
    value['apps'].update(ahead)
    return [app for app in missing if app not in ahead]


def new_login(config, app, value, asking, on_page):
    """One app's login, as the choice says: made for you, or typed in; the current login
    of an app that has data already."""
    prompt, password_prompt, output = asking
    output(APPS[app][0])
    is_fresh = fresh(config, app)
    # One choice for all of them ("per-app", an older answer that asked app by app, reads as your own).
    mode = 'generate' if value['mode'] == 'generate' else 'custom'
    if not is_fresh:
        output('  Existing app data: enter the current login; it will not be reset.')
        mode = 'custom'
    if mode == 'generate':
        username, password = generate(app)
        output(
            f'  Made and saved: username {username}, with a strong password. Wherever setup asks you to '
            'sign in, "Show login" shows it (in the setup window, or as a question in the terminal).'
        )
    elif not is_fresh:
        username, password = existing_login(config, app, value, prompt, password_prompt, output, on_page=on_page)
    else:
        username, password = ask_login(app, False, value, prompt, password_prompt, output, on_page=on_page)
    return {'username': username, 'password': password, 'state': 'planned', 'allow_create': is_fresh, 'source': mode}


def shares_account(config):
    """The account the shared folders belong to, worked out as the shared folders step
    does (samba.samba_account): the one named in the settings, else the one the shares
    already have, else the person who ran sudo. Asking Samba about the person at the
    keyboard instead would find no password whenever the shares are someone else's (a
    second administrator, "samba_user" in the settings), and every run would make a new
    password that "Show login" shows and Samba never gets."""
    from modules import samba

    settings = config.get('networking')
    return samba.samba_account(settings if isinstance(settings, dict) else {}) or 'neko'


def others_wanted(config):
    """The server secrets this server has not chosen yet: the dashboard PIN (none set) and
    the shared folders' password (the shared folders switched on and no password yet)."""
    import shutil
    import subprocess

    wanted = []
    if not Path('/etc/nekoserver-control/pin.json').exists():
        wanted.append('dashboard_pin')
    from modules import samba

    # Asked only where the shared folders step will share something: there is no
    # "samba" section, and reading one asked every server for a password, also one with
    # nothing to share (only Nextcloud chosen), at every run, for nothing.
    if samba.anything_to_share(config):
        user = shares_account(config)
        known = ''
        if shutil.which('pdbedit'):
            try:
                known = subprocess.run(['pdbedit', '-L', '-u', user], capture_output=True, text=True, timeout=15).stdout
            except (OSError, subprocess.SubprocessError):
                known = ''  # it could not be told: the password is asked for, as with none set
        if not any(line.startswith(user + ':') for line in known.splitlines()):
            wanted.append('shared_folders')
    return wanted


def asked_other(key, mode, password_prompt, output):
    """A server secret on the accounts page: made for you, or typed twice (a PIN may be
    left empty: no PIN)."""
    if mode == 'generate':
        output(f'  {OTHERS[key]}: made and saved for you; "Show login" shows it.')
        return generate_other(key)
    for _ in range(3):
        value = setup_progress.page_field(
            TYPED_KEY + key, password_prompt, f'{OTHERS[key]} (it is not shown while you type): '
        )
        again = setup_progress.page_field(AGAIN_KEY + key, password_prompt, 'The same once more: ')
        try:
            validate_other(key, value)
            if key == 'dashboard_pin' and value and easy_pin(value):
                raise ValueError(EASY_PIN)
            if value != again:
                raise ValueError('The two did not match; try again')
        except ValueError as exc:
            output(str(exc))
            setup_progress.page_set('problem', f'{OTHERS[key]}: {exc}')
            continue
        return value
    output(f'  {OTHERS[key]}: {LEFT_FOR_LATER[key]}')
    return ''


# Said when a server secret was typed wrong three times on the accounts page.
LEFT_FOR_LATER = {
    'dashboard_pin': 'left without a PIN for now. Run setup again to choose one.',
    'shared_folders': 'not chosen yet; the shared folders step asks for it.',
}


def ask_ahead(config, prompt=input, password_prompt=getpass.getpass, output=print):
    """The accounts page, asked before the one approval (nothing is typed after it but
    what needs the running server): the choice, each new app's login and the server's
    own secrets, kept in AHEAD for collect(). Nothing is written. A server whose apps all
    have their logins asks only for a secret it lacks."""
    if not enabled(config):
        return
    try:
        stored = load(config)
    except RuntimeError:
        return  # a store that cannot be read is said by the accounts step itself
    apps = [app for app in selected(config, ('media', 'photos', 'nextcloud')) if app not in stored['apps']]
    others = others_wanted(config)
    backup = backup_wanted()
    if not apps and not others and not backup:
        return
    AHEAD.clear()
    AHEAD.update(mode=stored['mode'], apps={}, others={})
    with accounts_page(config, apps, others, backup):
        if not stored['apps']:
            AHEAD['mode'] = asked_mode(prompt, output)
        mode = 'generate' if AHEAD['mode'] == 'generate' else 'custom'
        for app in apps:
            # The rows typed above on this page count too (the music listener's username
            # must differ from the Navidrome administrator's typed just before it).
            known = {**stored, 'apps': {**stored['apps'], **AHEAD['apps']}}
            AHEAD['apps'][app] = login_ahead(config, app, mode, known, prompt, password_prompt, output)
        for key in others:
            AHEAD['others'][key] = asked_other(key, mode, password_prompt, output)
        if backup:
            chosen = asked_backup(password_prompt, output)
            if chosen:
                AHEAD['backup'] = chosen


def backup_wanted():
    """This server has no backup key yet, so its backup password is to be chosen (the
    monthly backups step makes the key with it). One that cannot be told is left to that
    step, which asks for it itself."""
    import backup_secrets

    try:
        return not backup_secrets.configured()
    except OSError:
        return False


def backup_least():
    import backup_secrets

    return backup_secrets.MIN_LENGTH


def asked_backup(password_prompt, output):
    """The backup password on the accounts page: typed twice, with either choice. None
    after three tries that did not match (the backups step then asks for it)."""
    least = backup_least()
    output(f'{BACKUP_NAME}: {BACKUP_NOTE}')
    for _ in range(3):
        value = setup_progress.page_field(
            TYPED_KEY + BACKUP_KEY,
            password_prompt,
            f'{BACKUP_NAME} (at least {least} characters; it is not shown while you type): ',
        )
        again = setup_progress.page_field(AGAIN_KEY + BACKUP_KEY, password_prompt, 'The same once more: ')
        if len(value) < least or control(value):
            problem = f'Use at least {least} characters, and no line breaks'
        elif value != again:
            problem = 'The two did not match; try again'
        else:
            return value
        output(problem)
        setup_progress.page_set('problem', f'{BACKUP_NAME}: {problem}')
    output(f'  {BACKUP_NAME}: {BACKUP_LATER}')
    return None


def asked_mode(prompt, output):
    """The one choice of the accounts page: strong passwords made for you, or your own."""
    while True:
        answer = setup_progress.page_field('mode', prompt, questions.terminal('logins_who')).strip()
        # Enter alone takes the first, the recommended one.
        if answer in ('', '1', '2'):
            return 'custom' if answer == '2' else 'generate'
        output('Type 1 or 2.')


def login_ahead(config, app, mode, stored, prompt, password_prompt, output):
    """One new app's row of the accounts page: its login made, or typed in, as AHEAD keeps it."""
    output(APPS[app][0])
    is_fresh = fresh(config, app)
    if mode == 'generate' and is_fresh:
        username, password = generate(app)
        output(f'  Made: username {username}, with a strong password. "Show login" shows it.')
    elif not is_fresh:
        username, password = existing_login(config, app, stored, prompt, password_prompt, output, on_page=True)
    else:
        username, password = ask_login(app, False, stored, prompt, password_prompt, output, on_page=True)
    return {
        'username': username,
        'password': password,
        'state': 'planned',
        'allow_create': is_fresh,
        'source': mode if is_fresh else 'custom',
    }
