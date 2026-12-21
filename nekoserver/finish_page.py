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

import guided_setup
import phone_guide
import wizard
from install_state import below, read_object


def state_shown(label, found):
    """One state as the page shows it: its label, the state itself (for its mark) and
    the same words the terminal says."""
    return {'label': label, 'state': found.get('state', ''), 'words': wizard.state_said(found)}


def test_shown(test):
    """A test a person can try, with the answers the page offers for it."""
    title = wizard.test_title(test['id'])
    return {'id': test['id'], 'title': title, 'state': test.get('state', ''), 'words': wizard.state_said(test)}


# Each address of an app, apart: (its key in the summary, its state, its label).
ADDRESSES = tuple((key + '_url', key, label) for key, label in wizard.ADDRESS_STATES)
# What opening an address from this server can tell, and what it cannot.
REACH_NOTE = (
    'NekoServer checked these addresses from this server only. '
    'It cannot tell from here whether a phone or another computer reaches them.'
)
# Phones and TVs: the apps there are signed in by the person, with the login on demand.
DEVICES_SAID = 'Phones and TVs: you sign in there yourself. Show login gives you the login when you need it.'


def address_shown(app, key, where, label):
    """One address of an app with its own state: answered when opened here, not checked
    from here, or not set up."""
    found = app['states'].get(where) or {'state': 'not_tested', 'reason': 'address_not_set_up'}
    return {'label': label, 'url': app.get(key) or '', 'state': found.get('state', ''), 'words': reach_said(found)}


def reach_said(found):
    """An address's state in words: what was checked from here, never more."""
    return wizard.REASONS.get(found.get('reason')) or wizard.state_said(found)


def signin_shown(app):
    """How signing in to the app stands, each part as far as it was checked: its account,
    the saved login tried against the app, this PC's Firefox, and phones and TVs. The
    account and the browser are said by their reason alone ("signed in by an earlier
    setup; not checked now"), which says more than a word for the state."""
    states = app['states']
    shown = [
        {**state_shown(label, states[key]), **({'words': reach_said(states[key])} if key != 'login' else {})}
        for key, label in (('account', 'Account'), ('login', 'Saved login'), ('browser', 'Firefox on this PC'))
        if key in states
    ]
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
        'This waits for something only you can do. Try it again here, or run setup again later. '
        'Setup then asks you for what it needs.'
    ),
    'retry_step': 'Try this step again. If it still does not finish, the reason says what to look at first.',
    'restart_app': 'Restart the app on the dashboard, then look again in a minute.',
    'enter_login': "Run setup again: it asks you for this app's login and checks it.",
    'run_backup': 'It runs by itself at its usual time. To run it now, run setup again. Its first checkup makes a backup.',
    'open_backups': "The dashboard's Backups page says what went wrong.",
    'open_again': (
        "Open the address again in a minute. If it still does not answer, look at the dashboard's Needs attention."
    ),
    'check_again': (
        'Setup could not check whether the app is running, because Docker (the program that runs the apps) '
        'did not answer. Wait a few minutes, then run setup again. It checks the apps again, and what is done stays done.'
    ),
}


def item_shown(item, names, retryable=()):
    """Something that still waits or needs fixing: its name, how it stands in the
    terminal's words, what is left to do, and the step "Try this step again" runs (None
    when setup cannot run it from here)."""
    name = item_name(str(item.get('id', '')), names)
    action = item.get('action') or {}
    step = action.get('step') if action.get('do') in ('retry_step', 'finish_step') else None
    return {
        'text': f'{name}: {wizard.state_said(item)}',
        'todo': TODO_SAID.get(action.get('do'), ''),
        'retry': step if step in retryable else None,
    }


# What is left, named by its kind (item_name): a step, a backup, the app menu, an app's
# address; anything else is the app itself ('login:prowlarr').
ITEM_NAMES = {
    'step': wizard.title,
    'backup': lambda what: 'Backup: ' + what.replace('_', ' '),
    'portal': lambda _: 'The app menu at home',
}
ADDRESS_NAMES = {'home': "{}'s home address", 'remote': "{}'s Tailscale address"}


def item_name(item_id, names):
    """The name of something left to do, from its id ('step:media', 'home:jellyfin')."""
    kind, _, what = item_id.partition(':')
    if kind in ITEM_NAMES:
        return ITEM_NAMES[kind](what)
    app = names.get(what, what.capitalize())
    return ADDRESS_NAMES.get(kind, '{}').format(app)


def later_shown(config):
    """How to come back another day: setup run again, and the passwords seen safely."""
    data = {'data_mount': str(wizard.data_folder(config))}
    return [
        (
            f'To run setup again later, open a terminal in the NekoServer folder ({wizard.ROOT}) and type: '
            'sudo bash install.sh. What is done stays done, and setup goes on with what is left.'
        ),
        # Show login first: the command is for when this window is closed.
        'To see a password, press Show login on this page. After you close this window, type this in a '
        'terminal on your server, with the app\'s name in place of <app>: ' + guided_setup.login_command(data),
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
        else 'Your dashboard has no PIN yet, so phones can only look. To choose one, run setup again.'
    )
    if not elsewhere:
        return {'url': f'http://127.0.0.1:{port}', 'where': 'It opens on this PC.', 'pin': pin}
    away = tailscale_dashboard(config)
    if away:
        return {'url': away, 'where': 'It opens on any computer or phone signed in to your Tailscale.', 'pin': pin}
    words = ON_SERVER_ONLY.format(name='The dashboard', tunnel=wizard.tunnel(port), port=port)
    return {'url': '', 'where': words, 'pin': pin}


def tailscale_dashboard(config):
    """The dashboard's Tailscale address, as the Tailscale step wrote it, or ''."""
    report = read_object(below(wizard.data_folder(config), 'reports', 'gateway-tailnet.json'))
    links = report.get('links') if report.get('status') == 'configured' else None
    found = links.get('dashboard') if isinstance(links, dict) else None
    return found if isinstance(found, str) and found.startswith('https://') else ''


def backups_shown(summary):
    """Each backup as its last run went, said as that: a backup that has not run is not
    verified, and a restore nobody tried says nothing about one that ran."""
    found = summary.get('backups') or []
    shown = [state_shown(wizard.title(backup['step']), backup) for backup in found]
    for item, backup in zip(shown, found):
        item['words'] = wizard.backup_said(backup)
    if not found:
        shown = [state_shown('Backup made', summary.get('server', {}).get('backup', {}))]
    restore = summary.get('server', {}).get('restore', {})
    return shown + [{**state_shown('Restore tried', restore), 'words': wizard.restore_said(restore)}]


def page(config, summary, pin_set=False, judged=None, retryable=(), elsewhere=False):
    """The finishing page from the judged facts (finish_states.summary); None without them.
    `judged`: the run's one outcome (wizard.judge), which the heading says; `retryable`:
    the steps setup can try again from this page; `elsewhere`: it is seen on another
    computer (through the SSH tunnel), where an address on the server itself does not open."""
    if not summary:
        return None
    tests = {test['id']: test_shown(test) for test in summary.get('tests', [])}
    apps = [app_shown(config, app, tests, elsewhere) for app in summary.get('apps', [])]
    in_apps = {app['test']['id'] for app in apps if app['test']}
    names = {app['id']: app['name'] for app in summary.get('apps', [])}
    heading, subheading = wizard.finish_heading(summary, judged)
    pending = summary.get('pending', [])
    portal = summary.get('portal')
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
        'attention': [item_shown(item, names, retryable) for item in summary.get('attention', [])],
        # And each group set up again with empty settings on the drive that replaced its lost one.
        'waiting': [item_shown(item, names, retryable) for item in pending if not item.get('optional')]
        + [{'text': line, 'todo': '', 'retry': None} for line in wizard.started_empty_lines()],
        # The optional extras left over: listed below, they hold nothing up.
        'optional': [item_shown(item, names, retryable) for item in pending if item.get('optional')],
        'dashboard': dashboard_shown(config, pin_set, elsewhere),
        # The server's own secrets chosen on the accounts page, each with Show login.
        'secrets': secrets_shown(config),
        'later': later_shown(config),
    }


def retries(shown):
    """The steps the page has a "Try this step again" button for."""
    if not isinstance(shown, dict):
        return set()
    items = [*shown.get('attention', []), *shown.get('waiting', []), *shown.get('optional', [])]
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
