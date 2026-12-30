"""One-command guided setup: `sudo bash install.sh`.

Creates the settings file on first run, explains what will happen, runs the full
installation (with every guided pause, including Tailscale and the phone), then
shows a finishing screen. Running it again continues where it stopped.
"""

import argparse
import builtins
import datetime as dt
import json
import os
from pathlib import Path
import pwd
import re
import select
import sys
import termios

import download_vpn
import drive_table
import explanations
import guided_setup
import linux_support
import neko_common
import setup_gui
import setup_progress
import setup_stages
from neko_common import (
    JOB_NAMES,
    VERSION,
    atomic_json,
    dashboard_port,
    media_services,
    mount_path,
    release_rank,
    safe_path,
    settings_path,
)
from translatable import counted, filled, listed, technical

ROOT = Path(__file__).resolve().parent
SETTINGS = 'my-config.json'
TEMPLATE = 'config.json'  # the settings template; also the name of the copy on the SSD

STEPS = {
    'system': 'System check',
    'network_storage': 'Drives on the NAS',
    'storage': 'Drives',
    'capacity': 'Drive space',
    'recovery': 'Recovery copy of NekoServer',
    'account_credentials': 'App passwords',
    'server_os': 'No-sleep and log limits',
    'docker': 'Docker',
    'recovery_checkpoint': 'Recovery checkpoint',
    'media': 'Media apps',
    'photos': 'Immich (photos)',
    'photo_preservation': JOB_NAMES['archive'],
    'photo_backup': JOB_NAMES['external'],
    'nextcloud': 'Nextcloud (files)',
    'accounts': 'App accounts',
    'hardware_video': 'Video using the graphics chip',
    'onboarding': 'Connecting the apps together',
    'music': 'Music',
    'assistant': 'AI assistant',
    'gateway_lan': 'Access at home',
    'tailscale': 'Tailscale',
    'gateway_tailnet': 'Access from anywhere and phone setup',
    'samba': 'Shared folders',
    'media_monitor': 'App health checks',
    'dashboard': 'Dashboard',
    'tv': 'Steam on your TV',
    'desktop': 'Desktop shortcuts',
    'app_backup': JOB_NAMES['applications'],
    'notifications': 'Phone alerts',
    'heartbeat': 'Outage warnings',
    'host_backup': JOB_NAMES['host'],
    'maintenance': 'Weekly app updates and a monthly backup check',
    'backup_cards': 'Backup cards',
    'family_nest': 'Family Nest',
    'family_library': 'Family library',
}

# The headings the steps are shown under while setup runs (setup_stages.grouped), in
# this order. Every step belongs to exactly one (tests/test_setup_stages.py checks it):
# a step added to STEPS or to a profile needs its line here too.
STEP_GROUPS = (
    ('Getting this server ready', ('system', 'server_os', 'docker', 'recovery', 'recovery_checkpoint')),
    ('Drives and storage', ('network_storage', 'storage', 'capacity')),
    (
        'Your apps',
        (
            'account_credentials',
            'media',
            'photos',
            'nextcloud',
            'accounts',
            'hardware_video',
            'onboarding',
            'music',
            'assistant',
            'tv',
            'desktop',
            'dashboard',
        ),
    ),
    # (A step's place in its group's tuple does not matter: the steps are shown in the
    # run's order. Tailscale is last: tests/test_spec_t25_tailscale.py reads a list with
    # 'tailscale' among its first two words as one of its commands.)
    ('Access from your devices', ('gateway_lan', 'gateway_tailnet', 'samba', 'tailscale')),
    (
        'Backups and upkeep',
        (
            'photo_preservation',
            'photo_backup',
            'app_backup',
            'music_backup',
            'host_backup',
            'maintenance',
            'backup_cards',
            'family_nest',
            'family_library',
        ),
    ),
    ('Checks', ('media_monitor', 'heartbeat', 'notifications')),
)

WELCOME = [
    f'Welcome to NekoServer {VERSION}.',
    '',
    'The setup tools are installed (on Arch, the whole system was updated first, as Arch needs).',
    'Next, setup will:',
    '  1. Connect this server to Tailscale, so you can use your apps from anywhere, privately.',
    '  2. Ask which drives hold the apps, your media and the backups (one drive is enough), and check the space.',
    '  3. Install the apps you choose below and create an account for each one.',
    '  4. Connect the apps to each other.',
    '  5. Give each app a private Tailscale address and walk you through it on your phone.',
    '  6. Schedule backups, weekly app updates and a monthly backup check, then run a first checkup and backup.',
    '',
    'Have ready:',
    '  - the drives you want to use, plugged in: new and empty, or already formatted. One drive is enough,',
    '    or about 70 GB free on the system drive (the drive Linux runs from);',
    '  - a USB drive of 16 GB or more for the weekly USB copy, which you can unplug and keep elsewhere (optional);',
    '  - your phone, and about an hour.',
    'Setup pauses whenever it needs you and explains what to do. It never deletes your files.',
    drive_table.ONLY_NEW_DRIVES,
    'You can stop with Ctrl+C and run it again later: it continues where it stopped.',
]


# The same on a server that is set up already (an update or a change).
UPDATE_WELCOME = [
    f'Welcome to NekoServer {VERSION}.',
    '',
    'NekoServer is set up on this server. Your apps, accounts, settings and files are kept: the pages',
    'that follow show your saved answers, and no app is changed until you approve. You can stop with',
    'Ctrl+C and run it again later: it continues where it stopped.',
]


def welcome(config):
    """The welcome: a first install's, or the short one of a server set up already. Both
    end with how well this Linux is supported (SUPPORT.md promises setup says it)."""
    lines = UPDATE_WELCOME if neko_common.server_exists(config or {}) else WELCOME
    return [*lines, '', linux_support.said()]


def sudo_account():
    name = os.environ.get('SUDO_USER', '')
    if not name or name == 'root':
        return None
    try:
        return pwd.getpwnam(name)
    except KeyError:
        return None


# Setup started as root, with no account of the template's user ID (prepare_settings).
WHOSE_ACCOUNT = (
    "Setup doesn't know whose account this server is for: it was started as root, not with sudo from your own "
    'account, and this server has no account with user ID {uid}. Run it from your own account with  sudo bash '
    'install.sh , or as root name your account:  SUDO_USER=<your account name> bash install.sh'
)


def prepare_settings(root=ROOT, account=None):
    """Use my-config.json, creating it from the template the first time."""
    path = Path(root) / SETTINGS
    if path.exists():
        return path, False
    settings = json.loads((Path(root) / TEMPLATE).read_text())
    if account is not None:
        settings.setdefault('media', {}).update(uid=account.pw_uid, gid=account.pw_gid)
    else:
        # Started as root, not with sudo from someone's account (Debian with a root password
        # and no sudo, say): the template's user ID is kept only when an account has it.
        # Otherwise the apps' files would belong to nobody and the shared folder could not
        # be set up, so setup stops before anything is written and says how to name yours.
        uid = settings.get('media', {}).get('uid', 1000)
        try:
            pwd.getpwuid(int(uid))
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(filled(WHOSE_ACCOUNT, uid=technical(str(uid)))) from None
    atomic_json(path, settings)
    if account is not None:
        # Readable and editable by the person who ran sudo, nobody else.
        os.chown(path, account.pw_uid, account.pw_gid, follow_symlinks=False)
    os.chmod(path, 0o600)
    return path, True


def release_version(name, prefix=''):
    """The rank (neko_common.release_rank) of a folder named prefix + 'v1.2.3' (or
    'v2.0.0-beta.2'), else None."""
    rest = name[len(prefix) :] if name.startswith(prefix) else ''
    return release_rank(rest) if rest.startswith('v') else None


def earlier_candidates(root=ROOT):
    """The settings files of the server already set up on this PC, for a release folder
    without settings yet: the person's own files first, newest release first, then
    setup's copies on the SSD, newest first. Older releases each had a folder named for
    their version, so `git pull` left my-config.json (git does not track it) in the
    earlier one; setup also keeps a copy on the SSD with the release it ran."""
    root = Path(root)
    own, kept = [], []
    for folder in root.parent.iterdir() if root.parent.is_dir() else ():
        version = release_version(folder.name, 'nekoserver-')
        if version and folder != root and (folder / SETTINGS).is_file():
            own.append((version, folder / SETTINGS))
    releases = data_folder(read_json(root / TEMPLATE)) / 'installer/releases'
    for folder in releases.iterdir() if releases.is_dir() else ():
        version = release_version(folder.name)
        if version and (folder / TEMPLATE).is_file():
            kept.append((version, folder / TEMPLATE))
    return [path for _, path in sorted(own, reverse=True)] + [path for _, path in sorted(kept, reverse=True)]


UNREADABLE_SETTINGS = "The settings at {path} can't be read (not a settings file, or damaged), so they are not used."


def earlier_settings(root=ROOT, output=None):
    """The newest of earlier_candidates that can be read, or None. A newer one that cannot
    be read is named through output rather than passed over silently."""
    for path in earlier_candidates(root):
        if read_json(path):
            return path
        if output is not None:
            output(filled(UNREADABLE_SETTINGS, path=technical(str(path))))
    return None


def take_earlier_settings(root=ROOT, account=None, output=print):
    """The settings earlier_settings finds, copied in as my-config.json; True when they
    were. Without them an update would set the server up from the start. Not asked
    about here: the page before it (existing_installation) says what was found and
    takes the person's choice."""
    source = earlier_settings(root, output)
    if source is None:
        return False
    output(filled('The settings of this server are in {path}.', path=technical(str(source))))
    path = Path(root) / SETTINGS
    atomic_json(path, read_json(source))
    if account is not None:
        os.chown(path, account.pw_uid, account.pw_gid, follow_symlinks=False)
    output(filled('Copied them to {path}.', path=technical(str(path))))
    return True


WINDOW_OPENED = (
    '\nA setup window opened in your browser: it explains each step as it happens. Put it where you like.'
    '\nClosed it by mistake? Open  {url}  again in a browser on this server, from this account.'
)


# The window of the check of this computer (readiness_page.py) is still open.
WINDOW_GOES_ON = (
    '\nSetup goes on in the window that is open in your browser. '
    '\nClosed it by mistake? Open  {url}  again in a browser on this server, from this account.'
)


def setup_window(path, output):
    """The setup window beside the terminal (see setup_gui), or None when it cannot be
    served; when it cannot be opened on a desktop, its address is printed instead."""
    config = read_json(path)
    if not config:
        return None
    handed = setup_gui.handed_on()
    plan = config.get('profiles', {}).get('full', [])
    try:
        window = setup_gui.Window(path, config, STEPS, plan, groups=STEP_GROUPS, handed=handed)
    except (OSError, RuntimeError, ValueError):
        return None
    if handed:
        setup_progress.window_shown()
        output(filled(WINDOW_GOES_ON, url=technical(window.url)))
    elif setup_gui.open_window(config, window.url):
        setup_progress.window_shown()
        output(filled(WINDOW_OPENED, url=technical(window.url)))
    else:
        output(no_window_said(window.url))
    return window


def no_window_said(url, user=None):
    """No window could be opened here (a server without a desktop, set up over SSH, say):
    the terminal is enough, and another computer can show the window through an SSH
    tunnel, which reaches it as this PC itself and as the account that ran sudo. Never
    tell the person to open a browser on this PC: it may have none."""
    port = url.split(':')[2].split('/')[0]
    return (
        '\nNo window could be opened on this server. Every question is asked here in the terminal; nothing is '
        f'missing. To answer in a browser on another computer instead, connect from it with  {tunnel(port, user)}'
        f'  and open  {url}  there (or open it in a browser on this server, if it has one).'
    )


def tunnel(port, user=None):
    """The SSH command that brings a port of this server to another computer, as the
    account that ran sudo (the setup window lets that account in)."""
    user = user or os.environ.get('SUDO_USER') or 'you'
    return f"ssh -L {port}:127.0.0.1:{port} {user}@<this server's address>"


WINDOW_FETCHES_END = setup_gui.PAGE_FETCHES  # how long an open window may take to fetch how setup ended
STARTED = object()  # the window's Install button was pressed while the terminal waited for a line
CONTINUED = object()  # its Continue button, on the first page
BACK = object()  # its Back button, on the review
# The buttons of the check of this computer (readiness_page.py): the answers it knows them by.
GO_ON_TO_SETUP, CHECK_AGAIN, STOP_HERE = 'go_on', 'again', 'stop'
CHECK_BUTTONS = {GO_ON_TO_SETUP: 'Go on to setup', CHECK_AGAIN: 'Check again', STOP_HERE: 'Stop here, change nothing'}
PRESSED_SAID = {STARTED: 'yes', CONTINUED: 'Continue', BACK: 'Back', **CHECK_BUTTONS}


def window_pressed(window):
    """The button pressed in the setup window since the terminal last looked, or None."""
    if window.started.is_set():
        return STARTED
    button = window.pressed()
    return button if button in CHECK_BUTTONS else {'continue': CONTINUED, 'back': BACK}.get(button)


def typed_line(stdin, output, wait=0.5):
    """(a line typed in the terminal, True), (None, True) for Ctrl+D or Ctrl+C,
    (None, False) when nothing was typed in this half second. OSError or ValueError:
    the terminal cannot be watched."""
    try:
        readable, _, _ = select.select([stdin], [], [], wait)
    except KeyboardInterrupt:
        output('')
        return None, True
    if not readable:
        return None, False
    line = stdin.readline()
    if not line:  # Ctrl+D
        output('')
        return None, True
    return line, True


def line_or_start(question, prompt, output, window, stdin=None):
    """One line typed in the terminal; STARTED, CONTINUED or BACK when that button of the
    setup window was pressed meanwhile; None for Ctrl+D or Ctrl+C."""
    setup_progress.an_hour_to_answer()
    if window is None or prompt is not builtins.input:
        try:
            return prompt(question)
        except (EOFError, KeyboardInterrupt):
            output('')
            return None
    stdin = sys.stdin if stdin is None else stdin
    sys.stdout.write(question)
    sys.stdout.flush()
    pressed = window_pressed(window)
    while pressed is None:
        try:
            line, answered = typed_line(stdin, output)
        except (OSError, ValueError):
            return line_or_start('', prompt, output, None)
        if answered:
            return line
        pressed = window_pressed(window)
    # A line half-typed in the terminal meanwhile would be read as the next answer.
    try:
        termios.tcflush(stdin, termios.TCIFLUSH)
    except (termios.error, OSError, ValueError):
        pass
    output(PRESSED_SAID[pressed] + ' (pressed in the setup window)')
    return pressed


MORE = ('m', 'more')  # typed on the first page: show (or fold again) what is under "More options"


def show_first_page(config, output, more=False):
    """Setup's first page as the terminal shows it: every part that can be left out on
    a numbered line with its mark. Returns the extras in the order of their numbers.

    The apps are shown; what comes after them (the optional extras, the storage extras) is
    one line, "More options", until `more`: unfolded, their switches and paragraphs fill
    two screens before the first question. The window folds them the same way.
    Each keeps its number either way, and what is switched on among them is named."""
    output('')
    setup_progress.say_as(setup_progress.HEADING, output, '=== ' + explanations.PAGE_TITLE + ' ===')
    output(explanations.PAGE_HINT)
    now = explanations.states(config)
    part = None
    first_part = explanations.shown()[0]['part'] if explanations.shown() else None
    folded = []
    for number, extra in enumerate(explanations.shown(), 1):
        on = now[extra['id']] and explanations.offered(config, extra)
        if not more and extra['part'] != first_part:
            folded.append((number, extra, on))
            continue
        if extra['part'] != part:
            part = extra['part']
            output('')
            output(dict(explanations.PARTS)[part])
        # A switch inside a card (finding and downloading) is listed under it, set in.
        indent = '     ' if extra.get('under') else ''
        output(f"{indent} [{'x' if on else ' '}] {number:2d}. {extra['title']}")
        output(indent + '        ' + extra['explanation'])
        if extra.get('short_guide_said'):
            output(indent + '        ' + extra['short_guide_said'])
    if folded:
        output('')
        chosen = [extra['title'] for _, extra, on in folded if on]
        output(
            filled(
                'More options ({first} to {last}): Steam on your TV, phone alerts, outage warnings, an AI '
                'assistant, downloads through a VPN, a Family Nest, a NAS, backup cards. Type m to see them.',
                first=folded[0][0],
                last=folded[-1][0],
            )
        )
        output(filled('  Switched on: {extras}.', extras=listed(chosen)) if chosen else '  Switched on: none.')
    return explanations.shown()


def show_review(config, storage_lines, output):
    """The review: what will be installed, where the apps and files are kept (as just
    chosen), and what setup still stops to ask."""
    output('')
    title = explanations.REVIEW_TITLE_AGAIN if neko_common.server_exists(config) else explanations.REVIEW_TITLE
    setup_progress.say_as(setup_progress.HEADING, output, '=== ' + title + ' ===')
    sections = explanations.review(config)
    if storage_lines:
        sections = [*sections, (explanations.STORAGE_HEADING, storage_lines)]
    for heading, lines in sections:
        output(heading + ':')
        for line in lines:
            output('  - ' + line)


def switched(config, extras, answer, output):
    """The switches a typed line changes: {id: on} for its numbers ("2", "2 5"), or None
    when it is not numbers of the list (said)."""
    changes = {}
    now = explanations.states(config)
    for token in answer.replace(',', ' ').split():
        if not token.isdecimal() or not 1 <= int(token) <= len(extras):
            output(
                filled(
                    'Type the number of a line (1 to {last}), press Enter to go on, or type no to stop.',
                    last=len(extras),
                )
            )
            return None
        extra = extras[int(token) - 1]
        if not explanations.offered(config, extra):
            names = extra.get('needs_said') or listed([e['title'] for e in extras if e['id'] in extra['needs']], 'or')
            output(
                filled('"{extra}" needs one of these switched on first: {names}.', extra=extra['title'], names=names)
            )
            return None
        changes[extra['id']] = not now[extra['id']]
    return changes


def save_choices(path, window, changes, settle=False):
    """The switches saved: through the setup window when there is one (it holds the
    settings and shows them), else straight to the settings file."""
    if window is not None:
        return window.choose(changes, start=settle) is True
    config = read_json(path)
    if not config:
        return False
    setup_gui.save_choices(path, config, changes, settle)
    return True


APPROVED, STOPPED = 'approved', 'stopped'
GO_ON = 'go_on'
SHOW_MORE = 'show_more'  # first_answer: the line under "More options" was asked for (or to fold it)


def first_answer(config, extras, question, asking):
    """One answer on the first page: GO_ON (Enter, or Continue in the window), STOPPED,
    the switches it changes, or None for an answer that is none of these (said)."""
    prompt, output, window, stdin = asking
    line = line_or_start(question, prompt, output, window, stdin)
    if line in (CONTINUED, STARTED):
        return GO_ON
    if line is BACK:
        return {}
    answer = '' if line is None else line.strip().lower()
    if line is None or answer in ('no', 'n'):
        return STOPPED
    if answer in ('', 'yes', 'y'):
        return GO_ON
    if answer in MORE:
        return SHOW_MORE
    return switched(config, extras, answer, output)


def first_page_question(path, window):
    """The question under the first page."""
    # On a server that is set up already (an update) its apps are installed:
    # what this page holds is that nothing changes before the approval.
    if neko_common.server_exists(read_json(path) or {}):
        first = 'Nothing changes until you say yes.'
    else:
        first = 'The programs setup needs are installed. Setup installs the apps you chose after you approve.'
    # Only where the window is really open: a PC without a desktop was told to use one.
    window_too = ' (or use the setup window)' if window is not None and setup_progress.has_window() else ''
    return (
        f'\n{first} Type the number of a line to switch it on or off, press Enter to go on, '
        f'or type no to stop{window_too}: '
    )


def first_page(path, asking):
    """The first page, shown until the person goes on: a number switches that line on
    or off (saved at once) and shows the page again. False when setup is to stop."""
    _, output, window, _ = asking
    question = first_page_question(path, window)
    more = False
    while True:
        config = read_json(path) or {}
        show_stage(window, 'apps', output=output)
        extras = show_first_page(config, output, more)
        answer = None
        while answer is None:
            answer = first_answer(config, extras, question, asking)
        if answer == SHOW_MORE:
            more = not more
            continue
        if answer in (GO_ON, STOPPED):
            return answer == GO_ON
        # A switch under "More options" was changed by its number: they are shown from now
        # on, so the person sees what they switched.
        apps = {extra['id'] for extra in extras if extra['part'] == extras[0]['part']}
        more = more or any(changed not in apps for changed in answer)
        if answer and not save_choices(path, window, answer):
            output('That could not be saved: the settings file cannot be read right now.')


def review_answer(path, config, question, asking):
    """One answer on the review: APPROVED, STOPPED, BACK, or None for an answer that
    is none of these (said). Approved is what was read."""
    prompt, output, window, stdin = asking
    line = line_or_start(question, prompt, output, window, stdin)
    if line is STARTED:
        return APPROVED
    if line is BACK or line is CONTINUED:
        # The window's Back (or a Continue left over from the first page): a button, not text.
        return BACK
    answer = '' if line is None else line.strip().lower()
    if line is None or answer in ('no', 'n'):
        return STOPPED
    if answer in ('back', 'b'):
        return BACK
    if answer in ('yes', 'y'):
        if explanations.states(read_json(path) or {}) != explanations.states(config):
            # A switch changed since the review was read (another window): shown first.
            output('A choice was changed in the setup window meanwhile. Here they are as they stand now.')
            return BACK
        # False when the window's button was pressed in the same moment: it saved them.
        save_choices(path, window, {}, settle=True)
        return APPROVED
    output('Type yes, back or no. Enter alone does nothing here.')
    return None


# The review's one question in the terminal (review_page), with the window open or not.
REVIEW_ASKED = '\n{install}? Type yes to go on, back to change your choices, or no to stop: '
REVIEW_ASKED_WITH_WINDOW = (
    '\n{install}? Type yes to go on, back to change your choices, or no to stop (or use the setup window): '
)


def review_page(path, chosen, asking):
    """The review and the one approval: yes in the terminal, or Install pressed in the
    setup window. APPROVED, STOPPED or BACK (to the first page)."""
    _, output, window, _ = asking
    config = read_json(path) or {}
    show_stage(window, 'review', chosen['lines'], output)
    show_review(config, chosen['lines'], output)
    install = explanations.APPLY if neko_common.server_exists(config) else explanations.INSTALL
    beside = window is not None and setup_progress.has_window()
    question = filled(REVIEW_ASKED_WITH_WINDOW if beside else REVIEW_ASKED, install=install)
    answer = None
    while answer is None:
        answer = review_answer(path, config, question, asking)
    return answer


def show_stage(window, stage, storage_lines=(), output=None):
    """A page before the approval: shown in the window, and its stage's heading said in
    the terminal (again each time the page is shown anew, as the page itself is)."""
    if output is not None:
        setup_stages.announce(setup_stages.PAGE_STAGES[stage], output, again=True)
    if window is not None:
        window.show(stage, storage_lines)


def said_stopped(reason, output, title, lines):
    """Setup stopped for `reason`: said in the terminal, and on the setup window's
    stopped page with the reason and what to do."""
    output(filled('\nSetup stopped: {reason}', reason=reason))
    setup_progress.event('finished', title=title, lines=lines, complete=False, stopped=True)


NOTHING_AHEAD = {'settings': {}, 'places': {}, 'lines': []}


def choose_storage(path, output):
    """Setup's storage page, before the review (modules/storage.choose_ahead): asked in
    the terminal and in the setup window. Nothing is mounted or saved. None when setup
    cannot go on, with the reason said."""
    from modules import storage

    try:
        with setup_progress.watching_prompts():
            return storage.choose_ahead(read_json(path) or {}, output)
    except RuntimeError as problem:
        # The same stopped page the setup window shows when setup stops before it starts.
        said_stopped(problem, output, setup_gui.STOPPED_TITLE, setup_gui.stop_lines(str(problem)))
        return None
    except (EOFError, KeyboardInterrupt):
        output('')
        return None


def keep_storage(path, chosen):
    """The storage page's choices written to the settings file, now that they are approved."""
    if not chosen['settings'] and not chosen['places'] and not chosen.get('installs') and not chosen.get('lost'):
        return
    from modules import storage

    config = read_json(path)
    if config:
        storage.keep_ahead(config, chosen)
        setup_gui.save_choices(path, config, {})


def remember_drives_for_back(answer, chosen):
    """Back on the review: the storage page asked again starts from the drives chosen on
    this one. Forgotten once setup starts or stops."""
    from modules import storage as storage_step

    storage_step.chosen_before(None if answer in (APPROVED, STOPPED) else chosen)


def wait_to_start(path, prompt, output, window, stdin=None, storage=None):
    """Setup's pages before anything is installed: the first page, the storage page
    (`storage`: choose_storage; nothing is asked without it), then the review and the
    one approval. Back on the review starts over at the first page. True when setup is
    to start: the switches are then saved as they stand, each with an answer, and the
    drives as chosen, so no step asks about them again. Stopped before the approval, the
    settings file is put back as it was: the first page saves each switch at once (the
    window reads them from the file), and nothing is to change until the approval."""
    asking = (prompt, output, window, stdin)
    before, approved = read_json(path), False
    # Pressing the VPN switch takes the dashboard's choice away (setup_gui.save_choices):
    # stopped, it is put back with the settings, unchanged: a newer time would make the
    # dashboard's VPN card say "Changing" until setup next applies the VPN.
    data = before.get('data_mount') if before else None
    choice = download_vpn.folder(data) / download_vpn.FACTS['choice'] if data else None
    kept_choice = read_json(choice) if choice else {}
    try:
        while True:
            if not first_page(path, asking):
                return False
            show_stage(window, 'storage', output=output if storage else None)
            chosen = storage(path, output) if storage else NOTHING_AHEAD
            if chosen is None:
                return False
            answer = review_page(path, chosen, asking)
            if storage:
                remember_drives_for_back(answer, chosen)
            if answer == APPROVED:
                keep_storage(path, chosen)
                approved = True
                return True
            if answer == STOPPED:
                return False
    finally:
        # Stopped (Ctrl+C too): the switches saved meanwhile are put back, and the
        # dashboard's VPN choice too, even when the presses left the file as it was.
        if not approved and before:
            if read_json(path) != before:
                setup_gui.save_choices(path, before, {})
            if kept_choice and download_vpn.dashboard_choice(data) is None:
                atomic_json(choice, kept_choice)


def checked_path(value):
    """An absolute path with no '..' and no symlinks along it, or ValueError."""
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or '\x00' in str(path):
        raise ValueError('Expected an absolute path without ".."')
    return safe_path(path)


def read_json(path):
    """A JSON object from a validated path, or {} if missing or unreadable."""
    try:
        value = json.loads(checked_path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RuntimeError):
        return {}


def data_folder(config):
    """The configured data SSD mount, validated like the installer does."""
    try:
        return mount_path(config.get('data_mount', '/srv/nekoserver'))
    except (RuntimeError, ValueError, TypeError):
        return Path('/srv/nekoserver')


def state_file(config, default_state):
    persistent = data_folder(config) / 'installer/state/state.json'
    return persistent if persistent.exists() else checked_path(default_state) / 'state.json'


def title(name):
    """A step's title (a step another one needs but with no title of its own, such as
    music_backup, in words: "Music backup")."""
    return STEPS.get(name) or setup_gui.step_title(name)


def show_steps(heading, names, states, fallback, output):
    if names:
        output('\n' + heading)
        for name in names:
            output(f'  - {title(name)}: {states[name].get("reason", fallback)}')


# The step names in quotes in a blocked step's reason: all that a record written before
# 0.40.2 says of the steps it waits for (later ones have 'waiting_for'). Frozen.
OLD_WAITED_FOR = re.compile(r"'([a-z0-9_]+)'")


def waited_for(record):
    """The steps a blocked step's record waits for: the installer's own list, or in a record
    written before 0.40.2, the step names its reason quotes."""
    named = record.get('waiting_for')
    return named if isinstance(named, list) else OLD_WAITED_FOR.findall(str(record.get('reason', '')))


def causes(name, states, seen=()):
    """The steps that stop a blocked step: the first ones up its chain that are not
    blocked themselves (Docker, say, for the apps waiting on the recovery checkpoint)."""
    record = states.get(name) or {}
    if record.get('status') != 'blocked' or name in seen:
        return [name]
    # (A step finished since, in a later run, holds nothing up any more.)
    found = [
        cause
        for dep in waited_for(record)
        if (states.get(dep) or {}).get('status') not in ('success', 'unavailable')
        for cause in causes(dep, states, (*seen, name))
    ]
    return list(dict.fromkeys(found)) or [name]


# The terminal's count of finished steps, and a line of steps that wait for others.
STEPS_DONE = {'one': '\nDone: {done} of {count} step.', 'other': '\nDone: {done} of {count} steps.'}
WAITING_LINE = '  - After {steps}: {waiting}'


def show_waiting(names, states, output):
    """The blocked steps, by what they wait for: one line for everything Docker holds up,
    say, in the steps' own titles (never a list of step names)."""
    groups = {}
    for name in names:
        groups.setdefault(tuple(causes(name, states)), []).append(title(name))
    if groups:
        output('\nWaiting for another step (these run automatically once it is done):')
    for waited, titles in groups.items():
        output(filled(WAITING_LINE, steps=listed([title(n) for n in waited]), waiting=listed(titles)))


# The finishing screen's titles (headline). "Setup complete" only when every step that is
# needed finished and nothing checked failed; optional extras left over are named below it.
SETUP_COMPLETE = 'Setup complete'
OPTIONAL_LEFT = 'Setup complete. You can finish these steps later.'
NOT_FINISHED = "Setup isn't finished yet"
SOMETHING_FAILED = "Setup isn't finished yet: something failed"
STEPS_STOP_IT = {
    'one': 'Setup stopped: {count} step needs attention',
    'other': 'Setup stopped: {count} steps need attention',
}


def headline(judged, done, total, problems):
    """The finishing screen's title, from the one outcome (judge): complete (with the
    optional extras left said), something failed, not finished yet, or (fewer than half
    the steps done) how many steps stop it, so the screen does not call 1 of 30 nearly done."""
    if judged['outcome'] == 'ready':
        return ready_said(judged['optional'])
    if problems and done * 2 < total:
        return counted(problems, STEPS_STOP_IT)
    return SOMETHING_FAILED if judged['outcome'] == 'attention' else NOT_FINISHED


def ready_said(optional):
    """Complete; with optional extras that did not finish, that they can be finished
    later (they stop nothing, and the page lists them by name)."""
    return OPTIONAL_LEFT if optional else SETUP_COMPLETE


# The window's badge for each outcome, only where it adds to the headline: "Setup complete" and
# "Setup isn't finished yet" say it all by themselves ('': no badge).
OUTCOME_BADGE = {'ready': '', 'pending': '', 'attention': 'Action required'}


def judge(left, checkup, summary, unchecked=None):
    """The one outcome of a run, which the terminal's headline, the window's heading and its
    badge all say: {'outcome': ready | pending | attention, 'optional': how
    many optional extras did not finish}. `left`: the steps by how they ended
    (step_groups); `checkup`: the first checkup's verdict (None: it did not run);
    `summary`: what finish_states found, or None; `unchecked`: why it could not look
    (read_states), which leaves the run pending at best.

    Ready only when every step that is needed finished, the first checkup found nothing
    and what finish_states checked passed. A needed step that failed, or a failed
    checkup, needs attention; one that waits for the person, or a check still to come,
    is pending. An optional extra left over is counted, and changes none of it."""
    judged = (summary or {}).get('outcome')
    if not left['plan'] or left['broken'] or checkup is False or judged == 'attention':
        outcome = 'attention'
    elif left['waiting'] or left['blocked'] or judged == 'pending' or unchecked:
        outcome = 'pending'
    else:
        outcome = 'ready'
    optional = set(left['optional'])
    optional |= {
        str(item.get('id', '')).partition(':')[2] for item in (summary or {}).get('pending', []) if item.get('optional')
    }
    return {'outcome': outcome, 'optional': len(optional)}


# Where the dashboard's PIN is kept (modules/dashboard.py CONTROL_CONFIG).
PIN_FILE = Path('/etc/nekoserver-control/pin.json')


def show_dashboard(config, output, pin_file=PIN_FILE):
    port = dashboard_port(config)
    if port:
        output(f'Dashboard:          http://127.0.0.1:{port}  (on this server)')
        output(PIN_SAID[pin_chosen(pin_file)])


def pin_chosen(pin_file=PIN_FILE):
    """Whether the dashboard has a PIN; None when that is unknown: its folder is root-only, and
    the finishing screen is still shown without root."""
    try:
        return pin_file.exists()
    except OSError:
        return None


PIN_SET = 'Dashboard PIN:      set'
PIN_UNKNOWN = 'Dashboard PIN:      unknown (only an administrator can see it: sudo bash install.sh)'
PIN_NOT_SET = (
    "Dashboard PIN:      not set. The dashboard can only show information: it can't restart apps or change fans "
    'and lights. To set a PIN, run  sudo bash install.sh  again.'
)
PIN_SAID = {True: PIN_SET, False: PIN_NOT_SET, None: PIN_UNKNOWN}


# In place of the Tailscale addresses while the Tailscale step has not finished: what is left to do.
NO_TAILSCALE_YET = '  Anywhere: not yet. {reason}'


def show_addresses(data, output, no_tailscale=''):
    """The apps' addresses. `no_tailscale`: why the Tailscale step has not finished ('' when it
    has); the addresses an earlier Linux had are then not shown, as they do not work now."""
    lan = read_json(data / 'reports/gateway-lan.json').get('portal')
    found = read_json(data / 'reports/gateway-tailnet.json').get('links') or {}
    # The dashboard's own is in the guide to other devices, further down (show_guides).
    links = {app: url for app, url in found.items() if app != 'dashboard'}
    if not (lan or links):
        return
    output('\nYour apps:')
    if lan:
        output(f'  At home (app menu):  {lan}')
    if no_tailscale:
        output(filled(NO_TAILSCALE_YET, reason=no_tailscale))
    elif links:
        output('  Anywhere, with Tailscale on:')
        for app, url in links.items():
            output(f'    {app_name(app):<10} {url}')


def app_name(app):
    """An app's own name ("Jellyfin") from its id, or the id where NekoServer has no app by it."""
    return neko_common.APPS[app][0] if app in neko_common.APPS else app


# The heading of the steps this server has no use for: nothing here can use them, or you left
# them out.
NOT_USED_HERE = 'Not used on this server'
NEXT_DONE = [
    '  Setup complete. The nightly backups, the weekly app updates and the monthly backup check',
    '  are scheduled. The dashboard shows how they are doing.',
]
# Every step done, but the backups or the updates are not available on this system.
NEXT_DONE_UNSCHEDULED = [
    '  Every step finished, but the backups or the updates are not used on this server (see',
    f'  "{NOT_USED_HERE}" above).',
]
# The steps that schedule them: the updates, and at least one backup.
SCHEDULES = 'maintenance'
# The list of steps that stop setup (show_steps), named by its heading.
ACTION_REQUIRED = 'Action required (fix these first; the steps that wait for them then run automatically):'
NEXT_PENDING = [
    '  1. Fix the first item under "Action required" (its line says how).',
    '  2. Then run  sudo bash install.sh  again: it continues where it stopped, and finished steps stay finished.',
]
# Every step done and the checkup passed, but a check of the finished server did not (a
# saved login an app refused, a backup that has not run yet): "How things stand" says which.
NEXT_REVIEW = [
    '  1. Look at "How things stand" above: each line that is not done says what is left.',
    '  2. Run  sudo bash install.sh  again any time: it checks again, and finished steps stay finished.',
]
# Every step done, but the first checkup and backup found something. There is no "Action
# required" list here, so the screen must not point at one.
NEXT_CHECKUP = [
    '  1. Look at the items under "First checkup and backup" above; the checklist on the dashboard explains each one.',
    '  2. Backups, weekly app updates and the monthly backup check are scheduled. Run  sudo bash install.sh  again '
    'any time to repeat the checkup.',
]


def finished(plan, by_status, checkup):
    """Nothing left to do: every step done (or not available here) and the first checkup
    and backup (first_checkup.run; None when it didn't run) found nothing."""
    return bool(plan) and not by_status['waiting'] and not by_status['broken'] and checkup is not False


def show_checkup(checkup, output):
    if checkup is False:
        output(
            '\nFirst checkup and backup: something needs attention (listed above, under "First checkup and backup").'
        )


# Steps that never count against "every step finished": the optional AI assistant, whose
# step turns anything that goes wrong (a download cut off, too little memory) into "needs
# a look". It is still listed with its reason; the first checkup, the exit code and the
# headline do not wait for it (as upgrade.works_on leaves it out).
OPTIONAL = neko_common.OPTIONAL_STEPS


def planned(config, states, ran=()):
    """(the steps this installation is meant to run, each one's record). Judged against
    the template's full profile, not only the steps that left a state behind: missing or
    unreadable state must never read as "ready". A settings file from an earlier release
    may lack steps added since; the steps you took out stay out, your own stay in."""
    from config_checks import expected_steps

    expected = [n for n in expected_steps(config, read_json(ROOT / TEMPLATE)) if n in STEPS]
    plan = list(dict.fromkeys([*ran, *expected])) or [name for name in STEPS if name in states]
    records = {
        n: states.get(n)
        if isinstance(states.get(n), dict)
        else {'status': 'missing', 'reason': 'did not run (no record of this step)'}
        for n in plan
    }
    return plan, records


def only_optional_left(config, states, ran=()):
    """Every step is done (or not available here) except optional ones: the installer's
    exit code says "not everything finished", yet nothing that matters is left."""
    plan, records = planned(config, states, ran)
    left = {n for n in plan if records[n].get('status') not in ('success', 'unavailable')}
    can_wait = OPTIONAL | {n for n in left if records[n].get('later') is True}
    return bool(plan) and bool(left) and left <= can_wait


def sorted_steps(plan, states):
    """The steps by how they ended: done, waiting for you, not available here, did not
    finish (failed, stopped, or never ran), and waiting for another step."""
    by_status = {
        status: [n for n in plan if states[n].get('status') in group]
        for status, group in (
            ('done', ('success',)),
            ('waiting', ('needs_setup',)),
            ('unavailable', ('unavailable',)),
            ('blocked', ('blocked',)),
            ('broken', ('failed', 'running', 'missing')),
        )
    }
    sorted_out = {n for names in by_status.values() for n in names}
    by_status['broken'] += [n for n in plan if n not in sorted_out]
    return by_status


# ---- the finishing page's states ------------------------------------------------------------
# What is so for each app, kept apart: installed, signed in, opens, tried by a person;
# and for the server: a backup made, a restore tried. Nothing here sums them into one
# "all done" (finish_states.py judges; these are the words).
NOT_TESTED_YET = 'not tested yet'
STATE_WORDS = {'done': 'done', 'failed': 'failed', 'not_tested': NOT_TESTED_YET, 'waiting': 'waiting'}
APP_STATES = (
    ('installed', 'Installed'),
    ('login', 'Login details verified'),
    ('address', 'Opens on the server'),
    ('tried', 'Tested by you'),
)
# An app's home and Tailscale addresses, each with its label (the finishing page's too).
ADDRESS_STATES = (('home', 'At home'), ('remote', 'Away, with Tailscale'))
REASONS = {
    'step_did_not_finish': "its step of setup didn't finish",
    'step_waits_for_you': 'only you can finish it',
    'step_waits_for_another': 'waiting for another step to finish; it then runs automatically',
    'container_missing': "it wasn't installed",
    'container_not_running': "it is installed but isn't running",
    'still_starting': 'it is still starting; check again in a minute',
    'waits_for_its_photos': "it can't start until its photos are restored",
    'docker_did_not_answer': "Docker, the program that runs the apps, didn't answer",
    'saved_login_refused': "NekoServer couldn't sign in with the saved login",
    'saved_login_worked': 'NekoServer signed in with the saved login',
    'account_step_not_finished': "its account isn't created yet",
    'no_login_kept': 'NekoServer has no saved login for this app',
    'not_installed_yet': 'tested once it is installed',
    'no_answer': "it didn't answer when the server opened it",
    'not_asked': "the server hasn't opened it yet",
    'empty_library': 'your library is empty. Add a video or a song you own, then test it',
    'you_said_it_did_not_work': "you said it didn't work",
    'has_not_run_yet': "this backup hasn't run yet",
    'not_on_this_drive': 'the drive holds no backup from this task yet',
    'did_not_finish': "the last run didn't finish",
    'left_something_out': 'the last run left something out',
    'no_backup_set_up': 'no backup is set up',
    'no_backup_to_restore_from': 'there is no backup to restore from yet',
    'running_now': 'it is running now',
    # The home and remote addresses, opened from this server only (finish_states.reached).
    'address_not_set_up': 'not set up',
    'answered_here': 'it answered when the server opened it',
    'no_answer_here': "it didn't answer when the server opened it",
    # The account and this PC's browser (finish_states.account, finish_states.browser).
    'account_made': 'NekoServer signed in to it',
    'account_not_confirmed': "the app didn't accept the saved login, so its account isn't confirmed",
    'browser_signed_in_now': 'Firefox on the server is signed in (checked during this setup)',
    'browser_signed_in_earlier': (
        "an earlier setup signed Firefox on the server in. It wasn't checked this time, because Firefox was open"
    ),
    'browser_waits_for_firefox_closed': 'Firefox was open. NekoServer signs it in once you close Firefox for a minute',
    'browser_not_signed_in': "Firefox on the server isn't signed in, so the app asks for its login when you open it",
    'browser_not_tried_here': "setup didn't sign Firefox on the server in",
}
# A reason whose words say the whole state: a test put off ("Test later") is not tested
# yet, and nothing implies that anyone is reminded of it; a step that waits for the person
# is "action required", and one that waits for another step is not called that.
WHOLE_STATES = {
    'you_chose_later': NOT_TESTED_YET,
    'nobody_tried_yet': NOT_TESTED_YET,
    'not_checked_from_here': NOT_TESTED_YET,
    'step_waits_for_you': 'action required (only you can finish it)',
    'step_waits_for_another': 'waiting for another step to finish (it then runs automatically)',
}
TEST_TITLES = {
    'play_video': 'Play a video in Jellyfin',
    'play_song': 'Play a song in Navidrome',
    'phone_photo': 'A photo taken on the phone appears in Immich',
    'cloud_file': 'Open a file in Nextcloud',
    'tv_picture': 'The TV shows the picture',
    'tv_sound': 'Sound comes from the TV',
    'tv_controller': 'The controller works',
    'tv_steam': 'Steam Big Picture opens',
    'app_restore': 'Restore from the app backup',
    'host_restore': 'Restore from the server settings backup',
    'music_restore': 'Restore from the music backup',
    'independent_restore': 'Restore from the photo database copy',
    'cloud_restore': 'Restore from the weekly USB copy',
}
# Each test as the finishing page asks it, with answer buttons that say what they record
# (yes: it worked; no: it didn't). A test with none of its own is asked by its title.
TEST_ASKED = {
    'play_video': ('Play a video in Jellyfin. Does it play?', 'Yes, it plays', "No, it doesn't play"),
    'play_song': ('Play a song in Navidrome. Does it play?', 'Yes, it plays', "No, it doesn't play"),
    'phone_photo': ('Take a photo on your phone. Does it appear in Immich?', 'Yes, I see it', "No, it's missing"),
    'cloud_file': ('Open a file in Nextcloud. Does it open?', 'Yes, it opens', "No, it doesn't open"),
    'tv_picture': ('Does the TV show the picture?', 'Yes', 'No'),
    'tv_sound': ('Can you hear sound from the TV?', 'Yes', 'No'),
    'tv_controller': ('Does the controller work?', 'Yes', 'No'),
    'tv_steam': ('Does Steam Big Picture open?', 'Yes', 'No'),
}
TEST_ASKED_ANY = ('{test}: did it work?', 'Yes, it worked', "No, it didn't work")


def test_asked(test):
    """A test as the finishing page asks it: {'question', 'yes', 'no'}."""
    question, yes, no = TEST_ASKED.get(test, TEST_ASKED_ANY)
    return {'question': filled(question, test=test_title(test)), 'yes': yes, 'no': no}


# The finishing page's heading (finish_heading): `ready` only when nothing failed or waits
# and the backups and the updates are scheduled (finish_states.summary's "scheduled");
# ready without them keeps `ready_unscheduled`.
OUTCOMES = {
    'ready': 'Setup complete. Backups and updates are scheduled.',
    'ready_unscheduled': 'Setup complete.',
    # Neutral on purpose: the terminal's headline above it already says how many steps stop
    # setup, and a second verdict here could contradict it.
    'pending': "Setup isn't finished yet. What is left is listed below.",
    'attention': "Setup isn't finished yet. Something failed: it is listed below.",
}
READY_MORE = 'The checks below show what NekoServer has tested and what you can still try.'
# The backups on the finishing page: one line when every first backup passed, else each one.
BACKUPS_DONE = 'Initial backups completed'


def finish_heading(summary, judged=None):
    """(the finishing page's heading, the line under it ('' for none)) for a summary.
    `judged`: the run's one outcome (judge), which the heading then says; without it, the
    summary's own."""
    judged = judged or {'outcome': summary.get('outcome'), 'optional': summary.get('optional_left', 0)}
    outcome = judged['outcome']
    if outcome == 'ready' and judged.get('optional'):
        return ready_said(judged['optional']), READY_MORE
    if outcome == 'ready':
        if summary.get('scheduled'):
            return OUTCOMES['ready'], READY_MORE
        return OUTCOMES['ready_unscheduled'], ''
    return OUTCOMES.get(outcome, OUTCOMES['pending']), ''


def backup_states(summary):
    """The finishing page's backups as [(label, state)]: "Initial backups completed" when
    every first backup passed; otherwise each backup by its step's name, with its own result."""
    backups = summary.get('backups') or []
    if backups and all(found.get('state') == 'done' for found in backups):
        return [(BACKUPS_DONE, {'state': 'done', 'reason': None})]
    if backups:
        return [(title(found['step']), found) for found in backups]
    return [('Backup', summary.get('server', {}).get('backup', {}))]


# A backup's state in the window's words: one that has not run is not verified.
BACKUP_WORDS = {'done': 'its last run completed', 'not_tested': "it hasn't run yet"}


# A backup whose last copy is not on the drive in use now (finish_states.drive_facts).
NOT_ON_THIS_DRIVE = 'not made on this drive yet'
NOT_ON_THIS_DRIVE_NEXT = 'not made on this drive yet; the next one is due on {when}'


def not_on_this_drive_said(found):
    """That a backup is still to be made on this drive, with when it runs next when known."""
    at = found.get('next_run')
    if not isinstance(at, (int, float)):
        return NOT_ON_THIS_DRIVE
    when = dt.datetime.fromtimestamp(at).strftime('%Y-%m-%d %H:%M')
    return filled(NOT_ON_THIS_DRIVE_NEXT, when=when)


def backup_said(found):
    """A backup's state in words: its last run, or that it has not run yet."""
    if found.get('reason') == 'not_on_this_drive':
        return not_on_this_drive_said(found)
    return BACKUP_WORDS.get(found.get('state')) or state_said(found)


def test_title(test):
    """A test's name on the finishing page: its title, else its id as it is (a test of a newer
    release that this one has no title for)."""
    return TEST_TITLES.get(test, technical(str(test)))


# Several restore tests, some not passed yet: how many passed, then each one that failed or
# is not tested yet, by name (each a sentence of its own).
TESTS_PASSED = {'one': '{passed} of {count} test passed.', 'other': '{passed} of {count} tests passed.'}
TESTS_FAILED = 'Failed: {tests}.'
TESTS_LEFT = 'Not tested yet: {tests}.'


def restore_said(found):
    """The server's restore test in words (finish_states.restore_row): as state_said, and
    when some of several restores are not passed yet, how many passed, which failed and
    which are not tested yet."""
    if found.get('state') == 'done' or found.get('needed', 0) < 2:
        return state_said(found)
    failed, left = found.get('failed') or [], found.get('left') or []
    said = [counted(found['needed'], TESTS_PASSED, passed=found.get('tested', 0))]
    if failed:
        said.append(filled(TESTS_FAILED, tests=listed([test_title(test) for test in failed])))
    if left:
        said.append(filled(TESTS_LEFT, tests=listed([test_title(test) for test in left])))
    return ' '.join(said)


def state_said(found):
    """One state in words, with its reason when it has one."""
    if found.get('reason') == 'not_on_this_drive':
        return not_on_this_drive_said(found)
    if found.get('reason') in WHOLE_STATES:
        return WHOLE_STATES[found['reason']]
    word = STATE_WORDS.get(found.get('state'), 'unknown')
    reason = REASONS.get(found.get('reason'))
    return filled('{state} ({reason})', state=word, reason=reason) if reason else word


def states_lines(summary, judged=None):
    """The finishing page's states as lines: each app, the server's backups and
    restores, and the tests a person can still try (which never hold anything up).
    `judged`: the run's one outcome, which the first line then says."""
    heading, more = finish_heading(summary, judged)
    lines = ['', filled('How things stand: {heading}', heading=heading)] + ([more] if more else [])
    for app in summary.get('apps', []):
        states = app['states']
        said = [(label, states[key]) for key, label in APP_STATES if key in states]
        # An address only when it did not answer: one not set up is no news here.
        said += [(label, states[key]) for key, label in ADDRESS_STATES if states.get(key, {}).get('state') == 'failed']
        lines.append(filled('  {app}:', app=app['name']))
        lines += [filled(STATE_LINE, label=label, state=state_said(found)) for label, found in said]
    server = summary.get('server', {})
    if server:
        lines.append('  Backups:')
        lines += [filled(STATE_LINE, label=label, state=state_said(found)) for label, found in backup_states(summary)]
        lines.append(filled(STATE_LINE, label=RESTORE_TEST, state=restore_said(server.get('restore', {}))))
    open_tests = [test for test in summary.get('tests', []) if test.get('state') != 'done']
    if open_tests:
        lines.append(OPEN_TESTS)
        for test in open_tests:
            lines.append(filled('  - {test}: {state}', test=test_title(test['id']), state=state_said(test)))
    return lines


STATE_LINE = '    - {label}: {state}'
OPEN_TESTS = 'Tests you can try whenever you like (nothing waits for them):'
RESTORE_TEST = 'Restore test'


# Said when the final checks of the apps could not run: the run is "not finished yet".
UNCHECKED = (
    'Setup could not finish its last checks of the apps ({why}), so it does not call NekoServer ready yet. '
    'Wait a few minutes, then run  sudo bash install.sh  again: it checks them then.'
)


def read_facts(config, plan, since=None):
    """(the facts finish_states reads from this server, why it could not look). (None,
    None) where no app was ever installed: nothing to check. (None, the words) when the
    checks stopped: the outcome is then never "ready", as nothing says the apps work.
    `since`: when this run began."""
    import finish_states

    # Nothing to ask where no app was ever installed (Docker's folder is not on the app
    # drive): the checks would only wait for programs that are not there.
    try:
        if not (data_folder(config) / 'docker-engine').is_dir():
            return None, None
        return finish_states.collect(config, plan, since=since), None
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        return None, UNCHECKED.format(why=str(exc)[:200] or type(exc).__name__)


def read_states(config, plan, since=None):
    """(what finish_states finds on this server, why it could not look), as read_facts."""
    facts, unchecked = read_facts(config, plan, since)
    return summary_of(facts), unchecked


def summary_of(facts):
    """finish_states.summary of the facts, None without them."""
    import finish_states

    return finish_states.summary(facts) if facts else None


def finishing_screen(config, states, page=None, output=print, checkup=None, ran=(), summary=None, unchecked=None):
    """The summary shown at the end. Returns True when nothing is left to do. `ran`: the
    steps the installer ran this time (its plan, with the steps the others need), so the
    count is the one the log and the window give. `summary`: what finish_states found
    (read_states), shown as each app's states; `unchecked`: why it could not look, said."""
    data = data_folder(config)
    left = step_groups(config, states, ran)
    plan, states, by_status = left['plan'], left['states'], left['by_status']
    optional, blocked = left['optional'], left['blocked']
    complete = finished(plan, {'waiting': by_status['waiting'], 'broken': by_status['broken'] + blocked}, checkup)
    judged = judge(left, checkup, summary, unchecked)
    total = len(plan) - len(by_status['unavailable'])
    line = '=' * 64
    setup_progress.say_as(setup_progress.RULE, output, '\n' + line)
    said = headline(judged, len(by_status['done']), total, len(by_status['broken']) + len(by_status['waiting']))
    setup_progress.say_as(setup_progress.TITLE, output, '  ' + said)
    setup_progress.say_as(setup_progress.RULE, output, line)
    output(counted(total, STEPS_DONE, done=len(by_status['done'])))
    show_steps(ACTION_REQUIRED, by_status['broken'] + by_status['waiting'], states, 'stopped before finishing', output)
    show_waiting(blocked, states, output)
    show_steps(
        'Optional, to finish later (everything else works without it):', optional, states, "didn't finish", output
    )
    show_steps(NOT_USED_HERE + ':', by_status['unavailable'], states, 'not used here', output)
    show_checkup(checkup, output)
    for said in after_a_rebuild(config):
        output('\n' + said)
    if summary:
        for text in states_lines(summary, judged):
            output(text)
    if unchecked:
        output('\n' + unchecked)
    show_end(config, data, plan, states, page, output)
    output('\nWhat next:')
    steps_done = not (by_status['broken'] or by_status['waiting'] or blocked)
    ready = judged['outcome'] == 'ready'
    if complete and ready and scheduled(plan, states):
        what_next = NEXT_DONE
    elif complete and ready:
        what_next = NEXT_DONE_UNSCHEDULED
    elif complete:
        what_next = NEXT_REVIEW  # every step done; a check of "How things stand" is not
    elif steps_done:
        what_next = NEXT_CHECKUP
    else:
        what_next = NEXT_PENDING
    for text in what_next:
        output(text)
    output('  If something goes wrong later:  sudo bash install.sh --recover')
    setup_progress.say_as(setup_progress.RULE, output, line + '\n')
    return complete


def step_groups(config, states, ran=()):
    """The run's steps by how they ended, as the finishing screen sorts them: {'plan',
    'states', 'by_status', 'optional': the optional ones that did not finish, 'blocked':
    the ones that wait for another step}. A step blocked by nothing known waits for you;
    an optional one stops nothing."""
    plan, states = planned(config, states, ran)
    by_status = sorted_steps(plan, states)
    by_status['waiting'] += [n for n in by_status['blocked'] if causes(n, states) == [n]]  # waits for nothing known
    # What can wait: an optional extra, and a step whose own work is done and whose rest
    # is for the person whenever they like (`later`: the phone, the offline drive). Neither
    # makes a server whose apps all work read "Setup is incomplete".
    later = {n for n in by_status['waiting'] if states[n].get('later') is True}
    optional = [n for n in by_status['broken'] + by_status['waiting'] if n in OPTIONAL or n in later]
    for group in ('broken', 'waiting'):
        by_status[group] = [n for n in by_status[group] if n not in OPTIONAL and n not in later]
    blocked = [n for n in by_status['blocked'] if n not in by_status['waiting']]
    return {
        'plan': plan,
        'states': states,
        'by_status': by_status,
        'optional': optional,
        'blocked': blocked,
        'broken': by_status['broken'],
        'waiting': by_status['waiting'],
    }


def scheduled(plan, states):
    """The updates and at least one backup were set up by this run's plan."""
    import finish_states

    done = {step for step in plan if states.get(step, {}).get('status') == 'success'}
    return SCHEDULES in done and any(step in done for step, _ in finish_states.BACKUPS)


# The finishing screen's lines for the logins and the phone page (show_end).
PASSWORDS_LINE = "\nPasswords:          {command}  (an app's login, with a QR code)"
PHONE_PAGE_LINE = 'Phone setup page:   {page}  (open it in a browser on this server)'


def show_end(config, data, plan, states, page, output):
    """Where everything is: the apps' addresses, the passwords, the phone page, the dashboard."""

    def waiting(step):
        # A step this run set out to do that has not worked yet: what it makes (the
        # dashboard, the passwords command) isn't there, so the screen does not point at it.
        return step in plan and states.get(step, {}).get('status') != 'success'

    show_addresses(data, output, states['tailscale'].get('reason', '') if waiting('tailscale') else '')
    if not waiting('account_credentials'):
        output(filled(PASSWORDS_LINE, command=technical(guided_setup.login_command({'data_mount': str(data)}))))
    if page and Path(page).exists():
        output(filled(PHONE_PAGE_LINE, page=technical(str(page))))
    if not waiting('dashboard'):
        show_dashboard(config, output)
    show_guides(config, {step for step in plan if waiting(step)}, output)
    # Only where there is a player (modules/onboarding.witness_playback), and never asked
    # during the run: said here with how to try it, until someone says it played.
    if (
        'onboarding' in plan
        and states['onboarding'].get('status') == 'success'
        and 'jellyfin' in media_services(config)
        and not played(data)
    ):
        output('\nPlayback not tested yet: the apps are set up and their automatic checks passed, but nobody has')
        output('played a video yet. Play a film or show in Jellyfin once. Then, in the setup window, answer')
        output(filled('"{question}" on the finishing page.', question=test_asked('play_video')['question']))


def show_guides(config, left, output):
    """The short guides to what comes after setup; `left`: the steps that did not finish."""
    import finish_guides

    # Without a PIN, the line above says so already (PIN_NOT_SET).
    pin = finish_guides.pin_step(config, finish_guides.PIN_IN_TERMINAL) if pin_chosen() else ''
    for guide in finish_guides.guides(config, left, pin):
        for line in finish_guides.lines(guide):
            output(line)


def played(data):
    """Someone said a video played: in the run of an earlier release, or on the
    finishing page ("It worked" for "Play a video in Jellyfin")."""
    import finish_states

    if (data / 'reports/onboarding/playback.json').exists():
        return True
    return finish_states.person_tests(data).get('play_video') == finish_states.SEEN


# ---- NekoServer is already on this PC ------------------------------------------------------
# Shown only when something of a server, or saved answers, is found (install_state.py):
# what it is, and the choices that apply. Never on a PC with nothing on it.
EXISTING_TITLE = 'NekoServer was found on this server. What would you like to do?'
JOBS_CUT_OFF = {
    'upgrade': 'A NekoServer upgrade stopped half way. It must finish before anything else can change.',
    'drive_move': 'Moving NekoServer to another drive stopped half way. It must finish before anything else can change.',
}


MISSING_SAID = {
    'data_ssd': 'The drive that held the apps is not connected.',
    'media_hdd': 'The drive that held the media files and the backups is not connected.',
}
MISSING_NEXT = (
    'If it is only unplugged, connect it and run setup again. If you replaced it, choose the new one: '
    'setup asks for it on the storage page.'
)


# The finishing page's line for a group set up again on the drive that replaced its lost
# one (modules/storage.settings_start_empty).
STARTED_EMPTY_SAID = (
    '{what}: set up again on the drive that replaced the lost one, with empty settings. To bring their settings '
    'back from a backup: sudo bash install.sh --recover, then "App settings, from a nightly backup".'
)


def started_empty_lines():
    """The groups this run set up again with empty settings, in words."""
    return [STARTED_EMPTY_SAID.format(what=said['what']) for said in drive_table.STARTED_EMPTY.values()]


# The nightly music backup is off, but the backups' drive has music backups, as after installing
# Linux again without the old settings file, which had it switched on.
MUSIC_BACKUP_NOW_OFF = (
    'Music backup: off, but there are music backups from before. New music is not backed up. To switch the nightly '
    'music backup on, set "backup_enabled": true under "music" in my-config.json, then run  sudo bash install.sh  '
    'again.'
)
MUSIC_BACKUP_LISTS = 'backups/music/snapshots'  # one file for each run (recovery_wizard.py MUSIC_BACKUP)


def music_backup_now_off(config):
    """Music is on this server and its nightly backup is not, though earlier ones are there."""
    if not neko_common.media_group(config, 'music') or neko_common.music_backed_up(config):
        return False
    try:
        return any(Path(config['media_mount']).joinpath(MUSIC_BACKUP_LISTS).glob('*.json'))
    except (OSError, KeyError, TypeError):
        return False


def after_a_rebuild(config):
    """What the end of setup says of a rebuilt server: groups set up again with empty settings,
    and a music backup that is not on any more."""
    return started_empty_lines() + ([MUSIC_BACKUP_NOW_OFF] if music_backup_now_off(config) else [])


def found_said(found):
    """The lines under the title: what is on this PC. A drive of the settings that is not
    connected comes first, so a replaced drive is noticed."""
    missing = [MISSING_SAID[key] for key in found.get('missing') or () if key in MISSING_SAID]
    # A drive of a group's own: named by what it holds.
    missing += [
        filled('The drive for {what} is not connected.', what=words)
        for words in (found.get('missing_groups') or {}).values()
    ]
    if missing:
        missing.append(MISSING_NEXT)
    return missing + what_found(found)


def installed_found(found):
    """What setup says of a NekoServer that is set up here: its version, where its apps
    and files are (not when the drive mounted there is not connected), what still waits."""
    version = found.get('version')
    said = [filled('NekoServer {version} is set up on this server.', version=version) if version else SET_UP_HERE]
    if found.get('location') and 'data_ssd' not in (found.get('missing') or ()):
        said.append(filled('Its apps and files are on {place}.', place=technical(found['location'])))
    lines = [' '.join(said)]
    waiting = found.get('waiting') or []
    if waiting:
        lines.append(counted(len(waiting), STEPS_WAIT_FOR_YOU, steps=listed([title(step) for step in waiting])))
    return lines


SET_UP_HERE = 'NekoServer is set up on this server.'
STEPS_WAIT_FOR_YOU = {
    'one': 'Action required for {count} step: {steps}.',
    'other': 'Action required for {count} steps: {steps}.',
}
# How many earlier steps are finished, and how many of them were looked at just now.
OTHERS_DONE = {'one': '{count} other step is finished.', 'other': '{count} other steps are finished.'}
ALL_CHECKED = {
    'one': '{count} other step is finished and was checked just now.',
    'other': '{count} other steps are finished and were checked just now.',
}
SOME_CHECKED = {'one': '{count} of them was checked just now.', 'other': '{count} of them were checked just now.'}


def done_said(job):
    """How many earlier parts are done, and how many of them were looked at just now
    (only those with a look: resume_checks.CHECKS)."""
    done, checked = job.get('done') or 0, job.get('checked') or 0
    if not done:
        return []
    if checked == done:
        return [counted(done, ALL_CHECKED)]
    return [counted(done, OTHERS_DONE)] + ([counted(checked, SOME_CHECKED)] if checked else [])


def stopped_said(job):
    """Where a setup that did not finish stopped, and that Continue picks up there. A
    step left "running" was cut off mid-way (the PC restarted, setup was closed): said
    so, and that nothing done is lost. A finished step that runs again is said too."""
    if not job.get('step'):
        return ['Setup was started here and stopped before it finished.']
    said = filled(CUT_OFF if job.get('cut') else STOPPED_AT, step=title(job['step']))
    lines = [' '.join([said, *done_said(job)])]
    import resume_checks

    for step, (state, words) in (job.get('again') or {}).items():
        kept = resume_checks.CHECKS.get(step, (None, ''))[1]
        lines.append(' '.join([filled(CONTINUE_SETS_UP[state], what=words), *([kept] if kept else [])]))
    return lines


# Where a setup that did not finish stopped (stopped_said).
CUT_OFF = (
    'Setup was cut off while it worked on {step} (the server was restarted, or setup was closed). Finished steps '
    'stay finished. Continue picks up there.'
)
STOPPED_AT = 'Setup stopped at {step}. Continue picks up there.'
# A finished step that runs again, by what the look found (resume_checks: gone or new).
CONTINUE_SETS_UP = {'gone': '{what}: Continue sets it up again.', 'new': '{what}: Continue sets it up.'}


def what_found(found):
    """What kind of NekoServer is on this PC, in words."""
    kind, job = found['kind'], found.get('job') or {}
    if kind == 'unfinished' and job.get('kind') in JOBS_CUT_OFF:
        return [JOBS_CUT_OFF[job['kind']]]
    if kind == 'unfinished':
        return stopped_said(job)
    if kind == 'installed':
        return installed_found(found)
    if kind == 'older_folder':
        older = found.get('settings_from')
        return [filled(OLDER_COPY_FROM, release=older) if older else OLDER_COPY]
    return [
        filled(
            'Your answers from an earlier start of setup are saved here. {tools}', tools=explanations.SETUP_TOOLS_READY
        )
    ]


# A release folder with no settings, beside an earlier one that has them (what_found).
OLDER_COPY_FROM = (
    'An earlier copy of NekoServer ({release}) on this server still has your settings. Nothing is installed from this '
    'copy yet.'
)
OLDER_COPY = (
    'An earlier copy of NekoServer on this server still has your settings. Nothing is installed from this copy yet.'
)
UPGRADE_FROM_TO = 'From {old} to {new}. You see what changes before anything is installed.'
RUNS_AGAIN = 'Shows your saved answers again first, then runs setup once more. Finished steps stay finished.'
RUNS_AGAIN_FROM = (
    'Shows your saved answers again first, then runs setup once more (it stopped at "{step}"). Finished steps '
    'stay finished.'
)


def choice_said(found, choice):
    """(what a choice is called, the line under it)."""
    job = found.get('job') or {}
    if choice == 'continue' and job.get('kind') in JOBS_CUT_OFF:
        return 'Finish what was cut off', 'Nothing else can be changed until this is finished.'
    if choice == 'continue' and not goes_straight_on(found, choice):
        # The usual way (run): the first page, the drives and the review come first, then
        # every step again. The line says so, so it does not read as going straight to the
        # step where it stopped.
        said = filled(RUNS_AGAIN_FROM, step=title(job['step'])) if job.get('step') else RUNS_AGAIN
        return 'Continue unfinished setup', said
    if choice == 'continue':
        return 'Continue unfinished setup', 'Continues with what was left. Finished steps stay finished.'
    if choice == 'update':
        return (
            'Review this NekoServer upgrade',
            filled(UPGRADE_FROM_TO, old=found.get('version'), new=found.get('this_version')),
        )
    if choice == 'change' and found['kind'] in ('settings_only', 'older_folder'):
        return (
            'Use these saved answers',
            'Shows them first. You can change any of them before anything is installed.',
        )
    if choice == 'change':
        return 'Change apps or settings', 'Shows your saved answers. You change only what you want, and the rest stays.'
    return (
        'Restore from a backup',
        'Brings files or settings back from a backup. Nothing is restored before you approve it.',
    )


# The menu's question in the window, which has a button for each choice (the terminal's
# words say how to type it there).
EXISTING_ASKED = 'Choose what to do'
TRIES_ON_THE_MENU = 3  # answers not on the list before the menu of a found NekoServer stops setup


def existing_installation(found, prompt=input, output=print):
    """The page: what was found, and the choices that apply, by number. Returns the
    choice ('continue', 'update', 'change', 'restore'), or None when the person stops
    (no, Ctrl+D). Enter alone takes the first, which is said."""
    choices = found.get('choices') or []
    output('')
    setup_progress.say_as(setup_progress.HEADING, output, '=== ' + EXISTING_TITLE + ' ===')
    for line in found_said(found):
        output(line)
    if not choices:
        return 'change'
    named = [choice_said(found, choice) for choice in choices]
    for number, (name, under) in enumerate(named, 1):
        setup_progress.say_as(setup_progress.CHOICE, output, f'  {number}) {name}')
        output('       ' + under)
    first = named[0][0]
    menu = [(number, name) for number, (name, _) in enumerate(named, 1)]
    question = filled('Type its number, or no to stop (Enter alone: 1, {first}): ', first=first)
    for _ in range(TRIES_ON_THE_MENU):
        try:
            with setup_progress.asked_as('choice', EXISTING_ASKED, menu, default=f'1, {first}'):
                answer = prompt(question).strip().lower()
        except (EOFError, KeyboardInterrupt):
            output('')
            return None
        if answer in ('no', 'n'):
            return None
        if not answer:
            return choices[0]
        if answer.isdecimal() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        output(filled('Type a number from 1 to {last}, or no.', last=len(choices)))
    # Said, so setup does not end after the third typo with only "Your apps and settings were not changed".
    output(
        filled('None of the {tries} answers was a number from the list, so setup stops here.', tries=TRIES_ON_THE_MENU)
    )
    return None


def what_is_here(root, config, default_state):
    """install_state.found for this run, or None when the PC cannot be read (setup then
    goes on as on a new PC, and says nothing it does not know)."""
    import install_state
    import resume_checks

    def recheck(settings, states):
        # Only reads, and gives up within seconds: what could not be looked at is not counted.
        return resume_checks.looked(settings, states, list(states))

    try:
        return install_state.found(root=root, settings=config, default_state=default_state, recheck=recheck)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return None


def settings_for_run(config, root, output):
    """(path, created) of the settings this run uses, or None when a file named with
    --config is missing. `created`: made in this run, from the template or from the
    settings of the server on this PC."""
    if config:
        path = settings_path(config)
        if not path.is_file():
            output(filled('Settings file not found: {path}', path=technical(str(path))))
            return None
        return path, False
    copied = not (Path(root) / SETTINGS).exists() and take_earlier_settings(root, sudo_account(), output)
    path, created = prepare_settings(root, sudo_account())
    return path, created or copied


def unfinished(states, plan):
    """The steps of the run a person can try again: the ones that failed or wait for
    the person. A step that only waits for another one runs with that one."""
    return [name for name in plan if (states.get(name) or {}).get('status') in ('failed', 'needs_setup')]


def settled(states, plan):
    """Every step of the run is done (or is not available on this PC)."""
    return all((states.get(name) or {}).get('status') in ('success', 'unavailable') for name in plan)


def failure_card_of(name, states, ran, plan, tried_out=0):
    """The step's failure card (failure_card.py), from the run's own plan: what each step
    needs, and where the log is now."""
    import failure_card

    logged = setup_progress.last('log')
    return failure_card.card(
        name,
        states.get(name),
        states,
        title,
        needs=(ran or {}).get('needs') or {},
        plan=plan,
        log_path=(logged or {}).get('path', ''),
        tried_out=tried_out,
        optional=name in neko_common.OPTIONAL_STEPS,
    )


def retry_unfinished(execute, args, code, default_state, asked=None, output=print, most=3):
    """After the run, while setup still holds its lock: every step that did not finish,
    with its reason, the fix setup knows (known_fixes.py) and "Retry this step". A retry
    runs that step and the steps that waited for it, nothing that is done; then the list
    is shown again. Each step is retried at most `most` times here. Returns the run's exit
    code: 0 once every step is done."""
    tried = {}
    while code != 0:
        states = read_json(state_file(read_json(args.config), default_state))
        ran = setup_progress.last('plan')
        plan = ran['steps'] if ran else list(states)
        if settled(states, plan):
            return 0
        names = still_to_retry(states, plan, tried, most)
        if not names:
            break
        output('\nThese steps did not finish. You can try each one again now:')
        rows = [retry_row(number, name, states, ran, plan) for number, name in enumerate(names, 1)]
        with setup_progress.waiting_at_most_an_hour(output):
            answer = (asked or guided_setup.retry_question)(rows)
        if not answer:
            break
        name = names[int(answer) - 1]
        # That step and the steps that waited for it; the run's code only says how those went.
        result = retried(execute, args, name, output)
        if result is None:
            continue  # refused before it ran: not a try, and the list comes again
        tried[name] = tried.get(name, 0) + 1
        code = result or 1
        if tried[name] >= most:
            say_if_tried_out(name, read_json(state_file(read_json(args.config), default_state)), most, output)
    return code


def still_to_retry(states, plan, tried, most):
    """The unfinished steps the list offers to try again: each at most `most` times. A step
    left for later (the phone, the offline drive) was just left on purpose: it is on the
    finishing page with its own button, and is not asked about again here."""
    return [
        name for name in unfinished(states, plan) if tried.get(name, 0) < most and states[name].get('later') is not True
    ]


def retried(execute, args, step, output):
    """`step` and the steps that waited for it, run again; the run's code, or None when
    the retry was refused before it ran (an app update running right now, say). A refusal
    is said in the terminal and on the step's card, which keeps the status it had, and
    setup goes on to its list or finishing page instead of stopping."""
    try:
        return execute(argparse.Namespace(**{**vars(args), 'profile': None, 'retry_step': step}))
    except Exception as refused:
        reason = filled("Setup didn't retry it: {reason}", reason=str(refused))
        output(f'\n{title(step)}: {reason}')
        states = read_json(state_file(read_json(args.config), args.state_dir))
        setup_progress.step(step, (states.get(step) or {}).get('status', 'failed'), reason)
        return None


def retry_row(number, name, states, ran, plan):
    """One line of the list of steps to retry, with its reason, known fix and card."""
    import known_fixes

    return {
        'answer': str(number),
        'title': title(name),
        'reason': states[name].get('reason', 'no reason recorded'),
        'fix': known_fixes.fix_of(states[name]),
        'card': failure_card_of(name, states, ran, plan),
    }


TRIED_OUT = (
    "\n{step} was retried {times} times and still doesn't finish. To try it again, run  sudo bash install.sh  "
    'later. Finished steps stay finished.'
)


def say_if_tried_out(name, states, most, output):
    """A step tried `most` times that still did not finish is said, here and on its card."""
    if (states.get(name) or {}).get('status') == 'success':
        return
    # The window says it on the step's card too, not only the terminal.
    setup_progress.event('tried_out', name=name, times=most)
    output(filled(TRIED_OUT, step=title(name), times=most))


def after_setup(code, path, default_state, output, window, retry=None):
    """The first checkup when everything finished, then the finishing screen (in the
    window too). The exit code: 0 only when every step is done. `retry`: runs one step
    again and returns the run's code; with it, a step the window's finishing page offers
    to try again is run, and the finishing screen comes again after it."""
    setup_stages.announce('ready', output)
    ran = setup_progress.last('plan')
    steps = ran['steps'] if ran else ()
    since = ran['at'] if ran else None
    checked = {}  # the first checkup's verdict: it runs once per setup, not after each retry
    while True:
        result, again = finish_once(code, path, default_state, output, window, (steps, since), checked)
        if not (again and retry):
            return result
        # The window goes back to the steps while that one runs (setup_gui.state).
        setup_progress.event('again', step=again)
        window.delivered.clear()
        retry(again)
        # The retry's own code says only how that step went: the run's is every step's.
        states = read_json(state_file(read_json(path), default_state))
        code = 0 if settled(states, steps or list(states)) else 1


def finish_once(code, path, default_state, output, window, ran, checked):
    """The first checkup (when every step finished), the finishing screen and the window's
    finishing page. Returns (the exit code, the step the window asked to try again or None).
    `ran`: (the run's steps, when it began). `checked`: the first checkup's verdict once it
    ran in this setup ({'verdict': ...}), so a step tried again does not run it again."""
    steps, since = ran
    config = read_json(path)
    states = read_json(state_file(config, default_state))
    # The optional assistant needing a look is not "a step did not finish".
    finished_all = code == 0 or (bool(config) and only_optional_left(config, states, steps))
    if finished_all and config and 'verdict' not in checked:
        checked['verdict'] = first_checkup_now(config, output)
    checkup = checked.get('verdict') if finished_all else None
    try:
        import phone_guide

        page = phone_guide.PAGE
    except ImportError:
        page = None
    lines, kinds = [], []

    def shown(line=''):
        lines.append(str(line))
        kinds.append(setup_progress.line_kind())
        output(line)

    facts, unchecked = read_facts(config, planned(config, states, steps)[0], since)
    summary = summary_of(facts)
    complete = finishing_screen(config, states, page, shown, checkup, steps, summary, unchecked)
    if window is None:
        return (0 if complete and finished_all else 1), None
    judged = judge(step_groups(config, states, steps), checkup, summary, unchecked)
    # The window makes its page again after a test is answered there, or when it is
    # opened again, so a refreshed page never shows an answer as not given.
    window.answered_page = (lambda: answered_page(config, facts, judged, (states, steps))) if facts else None
    # The window shows the same summary; give it a moment to fetch it.
    heading = next((text.strip() for text, kind in zip(lines, kinds) if kind == setup_progress.TITLE), '')
    shown_page = window_finish_page(config, summary, judged, (states, steps))
    setup_progress.event(
        'finished',
        lines=lines,
        kinds=kinds,
        complete=complete,
        title=heading,
        page=shown_page,
        outcome={**judged, 'badge': OUTCOME_BADGE[judged['outcome']]},
    )
    window.delivered.wait(3)
    import finish_page

    # Only where a window is open: on this PC, or in a browser that fetched it through the
    # SSH tunnel setup suggested (window.opened). Otherwise there is no window to keep open
    # and no reason to wait for an Enter.
    shown_anywhere = setup_progress.has_window() or window.opened
    again = keep_window_open(output, retries=finish_page.retries(shown_page)) if shown_anywhere else None
    return (0 if complete and finished_all else 1), again


def first_checkup_now(config, output):
    """Every step finished: back up and check now rather than waiting for the night. The
    checkup's verdict, or None when it was stopped."""
    import first_checkup

    try:
        return first_checkup.run(config, output)
    except KeyboardInterrupt:
        # Ctrl+C, as the checkup says it may be stopped: the finishing screen still comes.
        output(
            '\nFirst checkup stopped. The backups run at their usual times; to run the checkup now, '
            'run  sudo bash install.sh  again.'
        )
        return None


def window_finish_page(config, summary, judged=None, run=None):
    """The finishing page for the setup window (finish_page.py); None when it cannot be
    made, and the window shows the terminal's summary instead. `run`: (the step records,
    the run's steps), for the steps its page can offer to try again."""
    try:
        import finish_page

        retryable = unfinished(run[0], planned(config, run[0], run[1])[0]) if run else ()
        reasons = {step: record.get('reason') for step, record in run[0].items()} if run else {}
        # No window on this PC: the page is seen on another computer, through the tunnel.
        elsewhere = not setup_progress.has_window()
        return finish_page.page(config, summary, PIN_FILE.exists(), judged, retryable, elsewhere, reasons)
    except (ImportError, OSError, RuntimeError, KeyError, TypeError, ValueError):
        return None


def answered_page(config, facts, judged, run):
    """The finishing page made again with the tests' answers as they are now (one given on
    the page since, say); everything else as setup found it. None when it cannot be made."""
    import finish_states

    try:
        summary = summary_of(finish_states.answered_since(config, facts))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return None
    return window_finish_page(config, summary, judged, run)


# Said under the finishing screen while the window is open for its buttons.
STAY_SAID = (
    'The setup window stays open for its buttons for up to an hour. Until then, upgrades, Add apps and '
    'reconnecting a drive wait for setup. Press Enter here when you are done with it.'
)


def keep_window_open(output, stdin=None, retries=(), ask=None):
    """The setup window's buttons (Show login, the answers to a test, Try again) are
    answered by setup itself, so setup stays until the person is done with the page:
    Enter in the terminal ends it, and so does an hour passing. With nobody at the
    terminal, or after a question went unanswered for an hour, it ends at once.
    `retries`: the steps the page offers to try again; returns the one its button chose
    (the window answers the same question as the terminal), else None."""
    stdin = sys.stdin if stdin is None else stdin
    try:
        if not stdin.isatty() or setup_progress.unanswered:
            return None
        output('')
        output(STAY_SAID)
        with setup_progress.waiting_at_most_an_hour(output):
            if not retries:
                stdin.readline()
                return None
            answer = (ask or asked_in_window)('')
    except (OSError, ValueError, KeyboardInterrupt, EOFError):
        return None
    return answer if answer in retries else None


def asked_in_window(prompt):
    """A line from the terminal or the window's answer, whichever comes first."""
    with setup_progress.watching_prompts():
        return setup_progress.asking_input(prompt)


def chosen_here(found, prompt, output):
    """The choice on the "NekoServer was found on this PC" page ('change' when it is not
    shown); None, said, when the person stops; 'restore', said: restoring is a route of
    its own, never a turn inside setup (install.sh --recover starts it)."""
    if not (found and found.get('show')):
        return 'change'
    with setup_progress.waiting_at_most_an_hour(output):
        choice = existing_installation(found, prompt, output)
    if choice is None:
        output('Setup stopped. Your apps and settings were not changed. Run  sudo bash install.sh  when you are ready.')
    elif choice == 'restore':
        output('To restore from a backup, run:  sudo bash install.sh --recover')
        output('Your apps and settings were not changed.')
    return choice


def goes_straight_on(found, choice):
    """Setup goes on with the steps left, asking nothing first: "Continue unfinished setup"
    on a server whose last run finished with steps waiting for the person (the Tailscale
    sign-in, say). A run that was cut off goes the usual way: the steps after the cut have
    no state yet, and a cut-off update or drive move has a way of its own."""
    return choice == 'continue' and bool(found.get('waiting')) and not found.get('job')


def run_steps(execute, path, default_state, straight, asking):
    """The setup run itself, once it is approved (run): the steps, the retries of the
    ones that did not finish, then the finishing page. `straight`: only the steps left.
    `asking`: (prompt, output, the setup window or None). Returns the exit code."""
    prompt, output, window = asking
    if window is not None:
        window.freeze()
    setup_stages.announce('install', output)
    default_state = checked_path(default_state)
    args = argparse.Namespace(
        all=False,
        profile=None if straight else 'full',
        module=None,
        retry_failed=straight,
        apply=True,
        check=False,
        dry_run=False,
        config=str(path),
        state_dir=str(default_state),
    )

    def retry(step):
        # A step the finishing page's "Try this step again" chose, and the steps that waited for it.
        with setup_progress.watching_prompts():
            return retried(execute, args, step, output)

    try:
        with setup_progress.watching_prompts():
            code = execute(args)
            if prompt is builtins.input:
                code = retry_unfinished(execute, args, code, default_state, output=output)
        return after_setup(code, path, default_state, output, window, retry if window is not None else None)
    except setup_progress.RunEnds as stop:
        # The shared lock could not be taken back after a question (a monthly update
        # started meanwhile and did not finish): the reason says what to run.
        said_stopped(stop, output, 'Setup stopped', [str(stop), '', 'The steps finished so far are kept.'])
        return 2
    except Exception as refused:
        # Refused after the approval (a restart an update asked for meanwhile, say): the
        # window, where the person approved, says why. The terminal prints it as ERROR.
        said_stopped(
            refused, lambda _line: None, 'Setup stopped', [str(refused), '', 'The steps finished so far are kept.']
        )
        raise


SETTINGS_AT = '\nYour settings are in {path}.'
SETTINGS_CREATED = "\nYour settings are in {path} (just created for you; you don't need to edit it)."
GOING_ON = 'Continuing with what was left: {steps}.'
# Setup stopped before the approval (run): what that changed and what did not.
STOPPED_JOB_CUT_OFF = (
    'Setup stopped before installing or changing any app. What was cut off earlier is still not finished, so '
    'your apps may be stopped. Run  sudo bash install.sh  again to finish it.'
)
STOPPED_APPS_DRIVE_AWAY = (
    'Setup stopped before installing or changing any app. {missing} Connect it, then run  sudo bash install.sh  again.'
)
STOPPED_SERVER_KEPT = 'Setup stopped before installing or changing any app. Your apps keep running as they are.'
# Only Arch updates the whole system first (install.sh); the others only install packages.
STOPPED_NOTHING_SET_UP = (
    'No apps were set up. Only the setup tools were installed (on Arch, the whole system was updated first). '
    'Run  sudo bash install.sh  when you are ready.'
)


def run(execute, default_state, prompt=input, output=print, root=ROOT, config=None):
    """`execute` is installer.execute; injected so this module stays testable.
    `config`: a settings file chosen with --config; otherwise my-config.json here."""
    if os.geteuid() != 0:
        output('Run it with sudo:  sudo bash install.sh')
        return 2
    # Something of NekoServer on this PC already: said first, with the choices that apply.
    found = what_is_here(root, config, default_state) or {}  # not found out: as on a new PC
    choice = chosen_here(found, prompt, output)
    if choice in (None, 'restore'):
        return 0
    settings = settings_for_run(config, root, output)
    if settings is None:
        return 2
    path, created = settings
    for line in welcome(read_json(path)):
        output(line)
    output(filled(SETTINGS_CREATED if created else SETTINGS_AT, path=technical(str(path))))
    setup_progress.enable()
    setup_stages.begin()
    window = setup_window(path, output) if prompt is builtins.input else None
    # "Continue unfinished setup" goes straight to the steps left, without the first page,
    # the drive questions or "Change any of these answers?" again.
    straight = goes_straight_on(found, choice)
    if straight:
        output(filled(GOING_ON, steps=listed([title(step) for step in found.get('waiting') or []])))
    go = False
    try:
        try:
            with setup_progress.waiting_at_most_an_hour(output):
                go = straight or wait_to_start(
                    path, prompt, output, window, storage=choose_storage if prompt is builtins.input else None
                )
        except EOFError:  # left unanswered (the window's wait passes it on)
            go = False
        if go:
            exit_code = run_steps(execute, path, default_state, straight, (prompt, output, window))
        else:
            if setup_progress.unanswered:
                # The window, where the person left setup, says why it ended, not only "Setup ended".
                said_stopped(
                    'No answer for an hour.',
                    output,
                    setup_gui.STOPPED_TITLE,
                    setup_gui.stop_lines('No answer for an hour. Run  sudo bash install.sh  when you are ready.'),
                )
            # A cut-off update or drive move leaves the apps stopped, and with the apps drive
            # away none can run, so "keep running" would be wrong there.
            if (found.get('job') or {}).get('kind') in JOBS_CUT_OFF:
                output(STOPPED_JOB_CUT_OFF)
            elif 'data_ssd' in (found.get('missing') or ()):
                output(filled(STOPPED_APPS_DRIVE_AWAY, missing=MISSING_SAID['data_ssd']))
            elif neko_common.server_exists(read_json(path) or {}):
                # A server set up before: its apps were not touched and keep running, so
                # "No apps were set up" would be wrong.
                output(STOPPED_SERVER_KEPT)
            else:
                output(STOPPED_NOTHING_SET_UP)
            exit_code = 0
    finally:
        if window is not None:
            if setup_progress.last('finished'):
                # A page that says how setup ended (it stopped at the storage page, say)
                # is fetched before the window's server goes; an open window asks every second.
                window.delivered.wait(WINDOW_FETCHES_END)
            window.stop()
        setup_progress.disable()
        setup_stages.end()
        if created and not go:
            # Stopped before the approval, a hung-up terminal too: the next run copies the
            # settings again, with what the dashboard changed meanwhile, not this copy.
            path.unlink(missing_ok=True)
    return exit_code
