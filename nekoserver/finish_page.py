"""The finishing page of the setup window.

The terminal ends with a summary in lines. The window shows the same facts as a page: a
heading that says the run's one outcome (wizard.judge, as the terminal's headline does), a
card for each app (its address at home and away, each with what was checked from here, how
it stands, how signing in to it stands, "Open" and "Show login", and the test a person can
try in it, which can also be left for later), the app menu at home, what is left to do with
a "Try this step again" where setup can, the backups as each last ran, and the dashboard's
address. Where the terminal types a command the window has a button; the two commands for
coming back later are at the bottom only, as what to type another day.

The facts are finish_states.summary's; the words are the terminal's (wizard.py), so the
two never say different things.
"""

from urllib.parse import urlsplit

import finish_guides
import guided_setup
import phone_guide
import wizard
from finish_states import STEP_ID, tailscale_report
from neko_common import JOB_NAMES, with_stop
from translatable import filled, technical


def state_shown(label, found):
    """One state as the page shows it: its label, the state itself (for its mark) and
    the same words the terminal says."""
    return {'label': label, 'state': found.get('state', ''), 'words': wizard.state_said(found)}


def test_shown(test):
    """A test a person can try: its question and the answers the page offers for it in the
    test's own words (wizard.test_asked), and how it stands."""
    return {
        'id': test['id'],
        'title': wizard.test_title(test['id']),
        **wizard.test_asked(test['id']),
        'state': test.get('state', ''),
        'words': TEST_SAID.get(test.get('reason')) or TEST_SAID.get(test.get('state'), ''),
    }


NOT_TESTED_YET = 'Not tested yet.'
# How a test stands, a line of its own under its question: by its reason, else its state.
TEST_SAID = {
    'nobody_tried_yet': NOT_TESTED_YET,
    'you_chose_later': NOT_TESTED_YET,
    'not_installed_yet': 'You can test it once it is installed.',
    'empty_library': 'Not tested yet. Your library is empty: add a video or a song you own, then test it.',
    'you_said_it_did_not_work': "You said it didn't work.",
    'done': 'You said it works.',
    'failed': "You said it didn't work.",
    'not_tested': NOT_TESTED_YET,
    'waiting': NOT_TESTED_YET,
}


# Each address of an app, apart: (its key in the summary, its state, its label).
ADDRESSES = tuple((key + '_url', key, label) for key, label in wizard.ADDRESS_STATES)
# What opening an address from this server can tell, and what it cannot.
REACH_NOTE = (
    'NekoServer tests these addresses on the server only. '
    "It can't tell whether your phone or another computer reaches them."
)
# Phones and TVs: the apps there are signed in by the person, with the login on demand.
DEVICES_SAID = 'Sign in separately on each phone or TV. Select Show login to see the details.'
# An address's state in words, by its reason (finish_states.answered_here, address_shown).
# "Worked" only for an address the server itself opened and got an answer from.
ADDRESS_SAID = {
    'answered_here': 'This address worked on the server. Try opening it on your phone or another computer.',
    'no_answer_here': "This address didn't answer when the server opened it.",
    'not_checked_from_here': NOT_TESTED_YET,
    'address_not_set_up': 'Not set up.',
}


def address_shown(app, key, where, label):
    """One address of an app with its own state: answered when opened here, not checked
    from here, or not set up."""
    found = app['states'].get(where) or {'state': 'not_tested', 'reason': 'address_not_set_up'}
    return {'label': label, 'url': app.get(key) or '', 'state': found.get('state', ''), 'words': reach_said(found)}


def reach_said(found):
    """An address's state in words: what was checked from here, never more."""
    return ADDRESS_SAID.get(found.get('reason')) or wizard.state_said(found)


# How signing in to an app stands, part by part: (its key in the summary, its label, its
# label when it is done). The account is "available" whenever NekoServer signed in to it:
# setup keeps no record of whether this run created it or found it. Firefox is "signed in"
# only for a sign-in seen during this setup.
SIGNIN_PARTS = (
    ('account', 'Account', 'Account available'),
    ('login', 'Login details', 'Login details verified'),
    ('browser', 'Firefox on the server', 'Firefox on the server is signed in'),
)


def signin_part(key, label, done, found):
    """One part of signing in as the page shows it: its label alone when it is done, else
    its label and how it stands (the account and the browser by their reason alone)."""
    if found.get('state') == 'done':
        return {'label': done, 'state': 'done', 'words': ''}
    words = wizard.REASONS.get(found.get('reason')) if key != 'login' else None
    return {**state_shown(label, found), **({'words': words} if words else {})}


def signin_shown(app):
    """How signing in to the app stands, each part as far as it was checked: its account,
    the saved login tried against the app, this PC's Firefox, and phones and TVs."""
    states = app['states']
    shown = [signin_part(key, label, done, states[key]) for key, label, done in SIGNIN_PARTS if key in states]
    has_login = app['id'] in phone_guide.LOGIN and states.get('login', {}).get('reason') != 'no_login_kept'
    return {'states': shown, 'devices': DEVICES_SAID if has_login else ''}


# Said when the page is seen on another computer and something opens on the server only:
# the SSH command that brings it to that computer, then its address there.
ON_SERVER_ONLY = (
    '{name} opens on the server only. To open it on this computer, connect to the server again with  {tunnel}'
    '  and then open http://127.0.0.1:{port} here.'
)


def opened_here(app, elsewhere):
    """(the address the app's card opens, the words said instead of it). Seen on another
    computer (`elsewhere`, through the SSH tunnel), an address on the server itself
    (127.0.0.1) would open that computer: it is said in words, with the tunnel for it."""
    url = app.get('url') or app.get('local_url') or ''
    port = urlsplit(url).port if url else None
    if not (elsewhere and port and urlsplit(url).hostname == '127.0.0.1'):
        return url, ''
    return '', ON_SERVER_ONLY.format(name=app['name'], tunnel=wizard.tunnel(port), port=port)


def app_shown(config, app, tests, elsewhere=False):
    """An app's card: where it opens (at home, away), how it stands, how signing in to it
    stands, the login its button shows and the test a person can try in it (None when it
    has none). `elsewhere`: the page is seen on another computer (opened_here)."""
    states = [
        state_shown(label, app['states'][key]) for key, label in wizard.APP_STATES if key in ('installed', 'address')
    ]
    url, reach = opened_here(app, elsewhere)
    return {
        'id': app['id'],
        'name': app['name'],
        'url': url,
        'reach': reach,
        'addresses': [address_shown(app, *address) for address in ADDRESSES],
        'states': states,
        'signin': signin_shown(app),
        'login': phone_guide.login_of(config, app['id']) if app['id'] in phone_guide.LOGIN else '',
        'test': tests.get(app.get('test')),
    }


# What is left to do, by the action finish_states names for it, in plain words.
TODO_SAID = {
    'finish_step': (
        'This step needs something only you can do. To continue, press Try this step again: setup asks you for what '
        'it needs.'
    ),
    'retry_step': "Press Try this step again. If it doesn't finish, its reason says what to check first.",
    'restart_app': 'Restart the app on the dashboard, then check again in a minute.',
    'restore_photos': (
        "Immich's photos are not on the drive it uses now. Restore them first: run  sudo bash install.sh --recover , "
        'choose "Restore something from a backup", then "Photos and videos (Immich)", and copy them back as it says. '
        'Then run  sudo bash install.sh  again, and Immich starts.'
    ),
    'enter_login': "Run setup again: it asks for this app's login and checks it.",
    'run_backup': 'It runs at its usual time. To run it now, run setup again: its first checkup makes a backup.',
    'open_backups': "The dashboard's Backups page shows what happened.",
    'open_again': ("Open the address again in a minute. If it still doesn't answer, open Alerts on the dashboard."),
    'check_again': (
        "Setup couldn't check whether the app is running, because Docker (the program that runs the apps) "
        "didn't answer. Wait a few minutes, then run setup again. It checks the apps again, and finished steps "
        'stay finished.'
    ),
}
# The two actions that run a step of setup: its own reason says what is missing (step_todo).
STEP_ACTIONS = ('finish_step', 'retry_step')
CONTINUE_HERE = '{why} To continue now, press Try this step again.'
# The action for a reason that came without one.
ACTION_FOR = {
    'step_waits_for_you': 'finish_step',
    'account_step_not_finished': 'finish_step',
    'step_did_not_finish': 'retry_step',
    'container_missing': 'retry_step',
    'container_not_running': 'restart_app',
    'saved_login_refused': 'enter_login',
    'no_answer': 'restart_app',
    'no_answer_here': 'open_again',
}
# Said once over the list, when something in it has no button and no next step of its own.
RUN_SETUP_AGAIN = (
    'To continue with something that has no button here, run setup again, as "Coming back later" on this page explains. '
    'Setup then asks you for what it needs.'
)
# What is left that runs or waits without the person (no action of theirs is needed): the
# finishing page lists it apart from what the person must do (pending_split).
RUNS_BY_ITSELF = ('step_waits_for_another', 'still_starting', 'running_now', 'has_not_run_yet', 'not_on_this_drive')


def step_todo(do, why, has_button):
    """What to do about a step: its own reason (`why`, what is missing), and its button when
    it has one here. Without a button the list says once how to continue (RUN_SETUP_AGAIN)."""
    if not has_button:
        return with_stop(why) if why else ''
    return filled(CONTINUE_HERE, why=with_stop(why)) if why else TODO_SAID[do]


def item_shown(item, names, retryable=(), reasons=None):
    """Something that still waits or needs fixing: its name, how it stands in the
    terminal's words, what is left to do, and the step "Try this step again" runs (None
    when setup cannot run it from here). `reasons`: each step's own reason in words."""
    item_id = str(item.get('id', ''))
    name = item_name(item_id, names)
    action = item.get('action') or {}
    do = action.get('do') or ACTION_FOR.get(item.get('reason'))
    step = (action.get('step') or item_id.partition('step:')[2]) if do in STEP_ACTIONS else None
    retry = step if step in retryable else None
    # A step that waits for the person stands under "Action required": its name says the rest.
    named_only = item.get('reason') == 'step_waits_for_you'
    todo = step_todo(do, (reasons or {}).get(step), bool(retry)) if step else TODO_SAID.get(do, '')
    return {
        'text': name if named_only else filled('{name}: {state}', name=name, state=wizard.state_said(item)),
        'todo': todo,
        'retry': retry,
        'run_setup': not retry and (bool(step) or not todo),
    }


def list_note(items):
    """How to continue with the steps of a list that have no button, said once; else ''."""
    return RUN_SETUP_AGAIN if any(item.get('run_setup') for item in items) else ''


# What is left, named by its kind (item_name): a step, a backup, the app menu, an app's
# address; anything else is the app itself ('login:prowlarr'). A backup's id is its report's
# name (finish_states.BACKUPS).
ITEM_NAMES = {
    'step': wizard.title,
    'backup': lambda what: JOB_NAMES[what],
    'portal': lambda _: 'The app menu at home',
}
ADDRESS_NAMES = {'home': "{app}'s home address", 'remote': "{app}'s Tailscale address"}


def item_name(item_id, names):
    """The name of something left to do, from its id ('step:media', 'home:jellyfin')."""
    kind, _, what = item_id.partition(':')
    if kind in ITEM_NAMES:
        return ITEM_NAMES[kind](what)
    return filled(ADDRESS_NAMES.get(kind, '{app}'), app=names.get(what, what))


def later_shown(config):
    """How to come back another day: setup run again, and the passwords seen safely."""
    data = {'data_mount': str(wizard.data_folder(config))}
    return [
        filled(
            'To run setup again later, open a terminal in the NekoServer folder ({folder}) and enter: '
            'sudo bash install.sh. Finished steps stay finished, and setup continues with what is left.',
            folder=technical(str(wizard.ROOT)),
        ),
        # Show login first: the command is for when this window is closed.
        filled(
            'To see a password, press Show login on this page. After you close this window, enter this in a '
            "terminal on your server, with the app's name in place of <app>: {command}",
            command=technical(guided_setup.login_command(data)),
        ),
    ]


def dashboard_shown(config, pin_set, elsewhere=False):
    """The dashboard's address and where it opens, and what its PIN is for, in plain words.
    Seen on another computer (`elsewhere`): its Tailscale address when it has one, else
    how to bring it there (it listens on the server itself only)."""
    port = wizard.dashboard_port(config)
    if not port:
        return None
    pin = (
        'Your dashboard has a PIN. With it, you can restart apps and change fans and lights from the dashboard.'
        if pin_set
        else "Your dashboard has no PIN yet, so it can only show information: it can't restart apps or change fans "
        'and lights. To set a PIN, run setup again.'
    )
    if not elsewhere:
        return {'url': f'http://127.0.0.1:{port}', 'where': 'It opens on this server.', 'pin': pin}
    away = tailscale_dashboard(config)
    if away:
        return {'url': away, 'where': 'It opens on any computer or phone signed in to your Tailscale.', 'pin': pin}
    words = ON_SERVER_ONLY.format(name='The dashboard', tunnel=wizard.tunnel(port), port=port)
    return {'url': '', 'where': words, 'pin': pin}


def tailscale_dashboard(config):
    """The dashboard's Tailscale address, as the Tailscale step wrote it, or ''."""
    report = tailscale_report(wizard.data_folder(config))
    links = report.get('links') if report.get('status') == 'configured' else None
    found = links.get('dashboard') if isinstance(links, dict) else None
    return found if isinstance(found, str) and found.startswith('https://') else ''


def backups_shown(summary):
    """Each backup as its last run went, said as that: a backup that has not run is not
    verified, and a restore nobody tried says nothing about one that ran."""
    found = summary.get('backups') or []
    shown = [state_shown(JOB_NAMES[backup['id']], backup) for backup in found]
    for item, backup in zip(shown, found):
        item['words'] = wizard.backup_said(backup)
    if not found:
        shown = [state_shown('Backup', summary.get('server', {}).get('backup', {}))]
    restore = summary.get('server', {}).get('restore', {})
    return shown + [{**state_shown(wizard.RESTORE_TEST, restore), 'words': wizard.restore_said(restore)}]


def page(config, summary, pin_set=False, judged=None, retryable=(), elsewhere=False, reasons=None):
    """The finishing page from the judged facts (finish_states.summary); None without them.
    `judged`: the run's one outcome (wizard.judge), which the heading says; `retryable`:
    the steps setup can try again from this page; `elsewhere`: it is seen on another
    computer (through the SSH tunnel), where an address on the server itself does not open;
    `reasons`: {step: why it did not finish, in its own words}."""
    if not summary:
        return None
    tests = {test['id']: test_shown(test) for test in summary.get('tests', [])}
    apps = [app_shown(config, app, tests, elsewhere) for app in summary.get('apps', [])]
    in_apps = {app['test']['id'] for app in apps if app['test']}
    names = {app['id']: app['name'] for app in summary.get('apps', [])}
    heading, subheading = wizard.finish_heading(summary, judged)
    waiting, running, optional = pending_split(summary.get('pending', []))
    portal = summary.get('portal')

    def shown(items):
        return [item_shown(item, names, retryable, reasons) for item in items]

    attention, waits = shown(summary.get('attention', [])), shown(waiting)
    return {
        'heading': heading,
        'subheading': subheading,
        'outcome': (judged or {}).get('outcome') or summary.get('outcome', 'pending'),
        'apps': apps,
        'reach_note': REACH_NOTE,
        'portal': {'url': portal['url'], 'state': portal['state'], 'words': reach_said(portal)} if portal else None,
        'backups': backups_shown(summary),
        # The tests that belong to no app's card (the TV, a restore).
        'tests': [test for name, test in tests.items() if name not in in_apps],
        'attention': attention,
        'attention_note': list_note(attention),
        # What waits for the person, and what a rebuilt server does not have as before
        # (wizard.after_a_rebuild); apart from it, what finishes without them.
        'waiting_note': list_note(waits),
        'waiting': waits + [{'text': line, 'todo': '', 'retry': None} for line in wizard.after_a_rebuild(config)],
        'running': shown(running),
        # The optional extras left over: listed below, they hold nothing up.
        'optional': shown(optional),
        'dashboard': dashboard_shown(config, pin_set, elsewhere),
        'guides': guides_shown(config, steps_left(summary)),
        # The server's own secrets chosen on the accounts page, each with Show login.
        'secrets': secrets_shown(config),
        'later': later_shown(config),
    }


def steps_left(summary):
    """The setup steps that did not finish."""
    items = [*summary.get('attention', []), *summary.get('pending', [])]
    return {item['id'].removeprefix(STEP_ID) for item in items if item['id'].startswith(STEP_ID)}


def guides_shown(config, left):
    """The short guides to what comes after setup (finish_guides.py)."""
    guide = finish_guides.family_nest(config, left)
    return [guide] if guide else []


def pending_split(pending):
    """(what waits for the person, what finishes without them, the optional extras left):
    the pending items in the three lists the page shows them in."""
    needed = [item for item in pending if not item.get('optional')]
    return (
        [item for item in needed if item.get('reason') not in RUNS_BY_ITSELF],
        [item for item in needed if item.get('reason') in RUNS_BY_ITSELF],
        [item for item in pending if item.get('optional')],
    )


def retries(shown):
    """The steps the page has a "Try this step again" button for."""
    if not isinstance(shown, dict):
        return set()
    items = [
        *shown.get('attention', []),
        *shown.get('waiting', []),
        *shown.get('running', []),
        *shown.get('optional', []),
    ]
    return {item['retry'] for item in items if isinstance(item, dict) and item.get('retry')}


def secrets_shown(config):
    """The dashboard PIN and the shared folders' password the account store keeps."""
    import account_store

    return [
        {'name': name, 'login': key} for key, name in account_store.OTHERS.items() if account_store.other(config, key)
    ]


def offered(shown):
    """(the logins, the tests) this page has a button for; nothing else is answered."""
    if not isinstance(shown, dict):
        return set(), set()
    apps = shown.get('apps', [])
    tests = [app['test']['id'] for app in apps if app.get('test')] + [test['id'] for test in shown.get('tests', [])]
    logins = {app['login'] for app in apps if app.get('login')} | {s['login'] for s in shown.get('secrets', [])}
    return logins, set(tests)
