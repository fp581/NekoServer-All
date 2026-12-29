"""How the finished server stands, for setup's last page ("ready", and the tasks that remain).

For every app that was chosen, "installed" to "tried" are kept apart, and for the server
"backup" and "restore", because they are different kinds of knowledge:

    installed   its setup step finished and its container runs        (a program checked)
    login       NekoServer signed in to it with the saved login       (a program checked)
    address     the app answers at its address on this PC             (a program checked)
    home        it answers at its home-network address, opened here   (a program checked)
    remote      it answers at its Tailscale address, opened here      (a program checked)
    account     its account was made by the accounts step             (a program recorded)
    browser     this PC's Firefox was signed in to it, this run       (a program checked)
    tried       a person used it and said it worked                   (a person said so)
    backup      each backup that is set up has run and passed         (a program checked)
    restore     a person restored from a backup and said it worked    (a person said so)

Each is one of: done, failed, not_tested, waiting. Nothing a person has not tried is ever
"done": an empty library is not a failed playback test and not a passed one, and a backup
that exists is not a restore that was tried. There is no single "all passed".

The home and remote addresses are opened from this server only: that a phone, at home
or away, reaches them is never known here, and is never said to be.

`summary` judges facts and reads nothing. `collect` reads the facts from the server.
`record_test` keeps what a person said about a test ("it worked", "it did not", "later").
"Later" never replaces a real answer: a test that failed stays failed until it works.
"""

import os
import time
from pathlib import Path

from neko_common import (
    OPTIONAL_STEPS,
    nextcloud_enabled,
    APPS,
    app_port,
    atomic_json,
    immich_wanted,
    media_group,
    media_services,
    mount_path,
    music_backed_up,
)
from install_state import below, read_object, step_states

DONE, FAILED, NOT_TESTED, WAITING = 'done', 'failed', 'not_tested', 'waiting'
READY, PENDING, ATTENTION = 'ready', 'pending', 'attention'
# What a person can say about a test, and what is kept (record_test).
SEEN, NOT_WORKING, LATER = 'seen', 'not_working', 'later'

# The setup step that installs each app (every media app comes with the "media" step).
STEP_OF = {'immich': 'photos', 'nextcloud': 'nextcloud'}
# The one thing a person tries in each app: (test, the app it belongs to, whether an
# empty library means there is nothing to try yet).
APP_TESTS = (
    ('play_video', 'jellyfin', True),
    ('play_song', 'navidrome', True),
    ('phone_photo', 'immich', False),
    ('cloud_file', 'nextcloud', False),
)
# Steam on your TV: each test seen on its own, never "everything worked".
TV_TESTS = ('tv_picture', 'tv_sound', 'tv_controller', 'tv_steam')
# A witnessed test of the acceptance checklist that shows the same thing (acceptance.manual_tests).
SAME_AS = {
    'play_video': 'media_workflow',
    'play_song': 'music_playback',
    'cloud_file': 'cloud_client',
    **dict.fromkeys(TV_TESTS, 'tv_session'),  # the TV's picture, sound, controller and Steam
}
# Each backup's step, and its report in reports/jobs (first_checkup.JOBS).
BACKUPS = (
    ('app_backup', 'applications'),
    ('host_backup', 'host'),
    ('music_backup', 'music'),
    ('photo_preservation', 'database'),
    ('photo_backup', 'external'),
)
# The restores a person can try, each with the backup step it reads from (acceptance.restore_tests).
RESTORES = (
    ('app_restore', 'app_backup'),
    ('host_restore', 'host_backup'),
    ('music_restore', 'music_backup'),
    ('independent_restore', 'photo_preservation'),
    ('cloud_restore', 'photo_backup'),
)
# A restore test of one app's data, offered only where that app is chosen: the USB copy
# runs without Nextcloud too, and then holds no Nextcloud files to restore.
RESTORE_APP = {'cloud_restore': 'nextcloud'}
TESTS_FILE = ('reports', 'setup', 'person-tests.json')
# Written by the TV step only when it set the TV up (modules/tv.REPORT).
TV_REPORT = ('reports', 'tv-setup.json')
RUNNING_STATES = ('running',)
STEP_ID = 'step:'  # a setup step's item id: 'step:' + its name
BROKEN_STEP = ('failed', 'blocked', 'running', 'missing')
# A backup row's reasons that come from its setup step, not from a run (backup_rows).
STEP_REASONS = ('step_waits_for_you', 'step_did_not_finish')


def row(state, reason=None, **action):
    """One state: what it is, why (a word, never free text), and the named next action."""
    return {'state': state, 'reason': reason, 'action': action or None}


def step_of(app):
    return STEP_OF.get(app, 'media')


def step_state(facts, step):
    return facts['steps'].get(step, 'missing')


def installed(facts, app):
    """The app's setup step finished and its container runs."""
    step = step_of(app)
    state = step_state(facts, step)
    if state == 'needs_setup':
        return row(WAITING, 'step_waits_for_you', do='finish_step', step=step)
    if state != 'success':
        return row(FAILED, 'step_did_not_finish', do='retry_step', step=step)
    if app in facts.get('waits_for_files', ()):
        # It starts over and over until its files are back: waiting never helps.
        return row(WAITING, 'waits_for_its_photos', do='restore_photos')
    if facts['containers'] is None:
        return row(NOT_TESTED, 'docker_did_not_answer', do='check_again')
    container, health = facts['containers'].get(app, ('missing', 'unknown'))
    if container in RUNNING_STATES and health == 'starting':
        return row(WAITING, 'still_starting')
    if container in RUNNING_STATES and health != 'unhealthy':
        return row(DONE)
    if container == 'missing':
        return row(FAILED, 'container_missing', do='retry_step', step=step)
    return row(FAILED, 'container_not_running', do='restart_app', app=app)


def login(facts, app, is_installed):
    """NekoServer signed in to the app with the login it keeps for it."""
    if not is_installed:
        return row(WAITING, 'not_installed_yet')
    state = facts['logins'].get(app)
    if state == 'verified':
        return row(DONE, 'saved_login_worked')
    if state == 'needs_setup':
        return row(FAILED, 'saved_login_refused', do='enter_login', app=app)
    if state in ('planned', 'started'):
        return row(WAITING, 'account_step_not_finished', do='finish_step', step='accounts')
    return row(NOT_TESTED, 'no_login_kept')


def address(facts, app, is_installed):
    """The app answers at its address on this PC."""
    if not is_installed:
        return row(WAITING, 'not_installed_yet')
    answer = facts['answers'].get(app)
    if answer is True:
        return row(DONE)
    if answer is False:
        return row(FAILED, 'no_answer', do='restart_app', app=app)
    return row(NOT_TESTED, 'not_asked')


def reached(facts, where, app, is_installed):
    """The app answers at its home-network ('home') or Tailscale ('remote') address when
    this server opens it. Not set up, not checked and checked are three different things."""
    if not app.get(where + '_url'):
        return row(NOT_TESTED, 'address_not_set_up')
    if not is_installed:
        return row(WAITING, 'not_installed_yet')
    return answered_here(facts.get('reach', {}).get(where, {}).get(app['id']))


def answered_here(answer):
    """An address opened from this server: it answered, it did not, or it was not opened."""
    if answer is True:
        return row(DONE, 'answered_here')
    if answer is False:
        return row(FAILED, 'no_answer_here', do='open_again')
    return row(NOT_TESTED, 'not_checked_from_here')


def portal_row(facts):
    """The at-home app menu (the gateway's own page), when the home addresses are set up."""
    url = facts.get('portal')
    if not url:
        return None
    return {'url': url, **answered_here(facts.get('reach', {}).get('home', {}).get('portal'))}


def account(facts, app):
    """The app's account, as the accounts step recorded it. A saved login the app refused
    leaves unknown whether the account is there (made by hand since, say)."""
    state = facts['logins'].get(app)
    if state == 'verified':
        return row(DONE, 'account_made')
    if state == 'needs_setup':
        return row(NOT_TESTED, 'account_not_confirmed')
    if state in ('planned', 'started'):
        return row(WAITING, 'account_step_not_finished')
    return row(NOT_TESTED, 'no_login_kept')


# browser_signin.FIREFOX_OPEN, as the browser sign-in report's reason_codes say it.
FIREFOX_OPEN = 'firefox_open'
# What a report written up to 2.0.0-rc.13 says instead, as the app's reason: those
# reports have no reason_codes. Frozen: never reworded.
OLD_FIREFOX_OPEN = 'Firefox is open'


def signin_reason_code(report, app):
    """Why the browser sign-in left `app` out, as a code: the report's reason_codes, else
    (a report from before them) its words, read as the release that wrote them worded them."""
    codes = report.get('reason_codes')
    if isinstance(codes, dict):
        code = codes.get(app)
        return code if isinstance(code, str) else None
    return FIREFOX_OPEN if (report.get('reasons') or {}).get(app) == OLD_FIREFOX_OPEN else None


def browser(facts, app):
    """This PC's Firefox and the app, from the browser sign-in report: signed in and seen
    so in this run; signed in by an earlier run and not looked at now; or not signed in."""
    report = facts.get('browser') or {}
    state = (report.get('apps') or {}).get(app)
    if state == 'signed_in':
        if app in (report.get('checked_now') or ()):
            return row(DONE, 'browser_signed_in_now')
        return row(NOT_TESTED, 'browser_signed_in_earlier')
    if state == 'not_signed_in':
        if signin_reason_code(report, app) == FIREFOX_OPEN:
            return row(WAITING, 'browser_waits_for_firefox_closed')
        return row(NOT_TESTED, 'browser_not_signed_in')
    return row(NOT_TESTED, 'browser_not_tried_here')


def said(facts, test, checklist=None):
    """What a person said about a test (seen, not_working, later), or None. A result given
    both on this page and in the acceptance checklist (as `checklist`) is the newer of the
    two, so a test that worked once and failed since is not shown as fine; a failure counts
    when it is not known which came first. Without a result of their own on this page: a
    failure in the checklist, else a yes in the TV step, else a pass in the checklist, else
    "later" (which is no result)."""
    own = facts['person'].get(test)
    recorded = {'pass': SEEN, 'fail': NOT_WORKING}.get(facts['witnessed'].get(checklist))
    if own in (SEEN, NOT_WORKING) and recorded:
        return newer_word(facts, own, test, recorded, checklist)
    if own in (SEEN, NOT_WORKING):
        return own
    if recorded == NOT_WORKING:
        return NOT_WORKING
    if test in facts.get('tv_confirmed', ()):
        return SEEN  # said "yes" to it in the TV step
    return recorded or (LATER if own == LATER else None)


def newer_word(facts, own, test, recorded, checklist):
    """The later of two results for one test: this page's (`own`) and the checklist's."""
    if own == recorded:
        return own
    times = facts.get('said_at') or {}
    own_at = (times.get('person') or {}).get(test)
    recorded_at = (times.get('checklist') or {}).get(checklist)
    if own_at is None or recorded_at is None or own_at == recorded_at:
        return NOT_WORKING
    return own if own_at > recorded_at else recorded


def tried(facts, test, app=None, needs_library=False, usable=True):
    """A person used it and said it worked. Only their word makes it done or failed."""
    word = said(facts, test, SAME_AS.get(test))
    if word == SEEN:
        return row(DONE)
    if word == NOT_WORKING:
        action = {'do': 'open_app', 'app': app} if app else {}
        return row(FAILED, 'you_said_it_did_not_work', **action)
    if not usable:
        return row(WAITING, 'not_installed_yet')
    if needs_library and facts['library'].get(app) == 0:
        # Nothing to play yet: not a failure of the installation, and not a passed test.
        return row(
            NOT_TESTED, 'empty_library', do='add_media', app=app, also=['open_app', 'choose_test_file', 'test_later']
        )
    if word == LATER:
        return row(WAITING, 'you_chose_later', do='try', test=test)
    return row(NOT_TESTED, 'nobody_tried_yet', do='try', test=test)


def app_rows(facts):
    """Every chosen app with each of its states, and the test a person can try in it."""
    tests = {app: (test, needs_library) for test, app, needs_library in APP_TESTS}
    found = []
    for app in facts['apps']:
        is_installed = installed(facts, app['id'])
        # Docker not answering says nothing about the app itself: it is still signed in to
        # and opened, so one that does not answer is not hidden as "not installed yet".
        ready = is_installed['state'] == DONE or is_installed['reason'] == 'docker_did_not_answer'
        states = {
            'installed': is_installed,
            'login': login(facts, app['id'], ready),
            'address': address(facts, app['id'], ready),
            'home': reached(facts, 'home', app, ready),
            'remote': reached(facts, 'remote', app, ready),
            'account': account(facts, app['id']),
            'browser': browser(facts, app['id']),
        }
        if app['id'] in tests:
            test, needs_library = tests[app['id']]
            states['tried'] = tried(facts, test, app['id'], needs_library, ready)
        found.append({**app, 'test': tests.get(app['id'], (None,))[0], 'states': states})
    return found


def backup_rows(facts):
    """Each backup that this server's setup has, with whether it ran and passed."""
    found = []
    for step, report in BACKUPS:
        state = facts['steps'].get(step)
        if state in (None, 'unavailable') or step in facts.get('off', ()):
            continue  # not part of this server
        if state == 'needs_setup':
            made = row(WAITING, 'step_waits_for_you', do='finish_step', step=step)
        elif state != 'success':
            made = row(FAILED, 'step_did_not_finish', do='retry_step', step=step)
        else:
            made = backup_run(facts['jobs'].get(report), report, facts.get('elsewhere') or {})
        found.append({'id': report, 'step': step, **made})
    return found


def backup_run(status, report, elsewhere):
    if report in elsewhere and status in ('pass', 'partial', None):
        # Its last run's copy is not on the drive in use now (drive_facts): owed again.
        made = row(NOT_TESTED, 'not_on_this_drive', do='run_backup', backup=report)
        return {**made, 'next_run': elsewhere[report]}
    if status == 'pass':
        return row(DONE)
    if status == 'running':
        return row(WAITING, 'running_now')
    if status == 'partial':
        return row(FAILED, 'left_something_out', do='open_backups', backup=report)
    if status == 'fail':
        return row(FAILED, 'did_not_finish', do='open_backups', backup=report)
    return row(NOT_TESTED, 'has_not_run_yet', do='run_backup', backup=report)


def together(rows):
    """Several backups as one state: failed if any failed; not tested if any was never
    run; done only when at least one is done and none is failed or untested; else waiting.
    A backup that waits is an optional one put off (the USB drive not chosen yet) or one
    running now: it does not stop the others counting as done."""
    states = [r['state'] for r in rows]
    for state in (FAILED, NOT_TESTED):
        if state in states:
            return state
    if DONE in states:
        return DONE
    return WAITING if states else NOT_TESTED


def every_one(rows):
    """Several tests as one state, done only when every one is done: failed if any failed;
    else not tested if any was never tried; else waiting (one put off for later). A test
    put off is not one that worked."""
    states = {r['state'] for r in rows}
    for state in (FAILED, NOT_TESTED, WAITING):
        if state in states:
            return state
    return DONE if states else NOT_TESTED


def restore_row(restores):
    """The server's one restore row (every_one): done only when every restore worked. With
    it, how many worked ('tested' of 'needed'), and the ones that did not work ('failed')
    or are still to try ('left'), so the page can say how far it is."""
    if not restores:
        return row(NOT_TESTED, 'no_backup_to_restore_from')
    return {
        **row(every_one(restores)),
        'tested': sum(r['state'] == DONE for r in restores),
        'needed': len(restores),
        'failed': [r['id'] for r in restores if r['state'] == FAILED],
        'left': [r['id'] for r in restores if r['state'] in (NOT_TESTED, WAITING)],
    }


def restore_rows(facts):
    """Each restore a person can try on this server. A backup that exists says nothing here."""
    found = []
    chosen = {app['id'] for app in facts['apps']}
    for test, step in RESTORES:
        # A backup step that is switched off finishes too, with nothing to restore from.
        if facts['steps'].get(step) != 'success' or step in facts.get('off', ()):
            continue
        if test in RESTORE_APP and RESTORE_APP[test] not in chosen:
            continue
        # The checklist keeps a restore test under its own name (acceptance.restore_tests).
        word = said(facts, test, test)
        if word == SEEN and test in facts.get('untested_here', ()):
            word = None  # what it opened is not on the drive in use now (drive_facts)
        if word == SEEN:
            tried_it = row(DONE)
        elif word == NOT_WORKING:
            tried_it = row(FAILED, 'you_said_it_did_not_work', do='open_recovery')
        elif word == LATER:
            tried_it = row(WAITING, 'you_chose_later', do='try_restore', test=test)
        else:
            tried_it = row(NOT_TESTED, 'nobody_tried_yet', do='try_restore', test=test)
        found.append({'id': test, **tried_it})
    return found


def tv_rows(facts):
    """Picture, sound, controller and Steam on the TV, each seen on its own: only on a
    server whose TV was set up (the TV step also finishes when it is left out or skipped)."""
    if facts['steps'].get('tv') != 'success' or not facts.get('tv', True):
        return []
    return [{'id': test, **tried(facts, test)} for test in TV_TESTS]


def waits_for_the_person_before(facts, step):
    """A step earlier in the plan than `step` waits for the person (a step is blocked
    only by the ones it comes after; one left later in the plan explains nothing)."""
    earlier = facts['plan'][: facts['plan'].index(step)]
    return any(step_state(facts, other) == 'needs_setup' for other in earlier)


def step_items(facts):
    """(what makes the server need attention, what is only still pending), from the
    setup steps: a step that did not finish is the first unless it is optional; one
    that waits for the person is always the second."""
    attention, pending = [], []
    for step in facts['plan']:
        state = step_state(facts, step)
        # An optional extra is marked as one: it is listed, and stops nothing (outcome).
        optional = {'optional': True} if step in OPTIONAL_STEPS or step in facts.get('later', ()) else {}
        if state == 'needs_setup':
            item = {'id': STEP_ID + step, **optional, **row(WAITING, 'step_waits_for_you', do='finish_step', step=step)}
            pending.append(item)
        elif state == 'blocked' and waits_for_the_person_before(facts, step):
            # It waits for a step that waits for the person, and runs by itself once that one
            # is done: nothing failed here, so a Tailscale sign-in left for later does not make
            # the page say "Setup needs attention". (One blocked with no such step before it is
            # still a fault: nothing says what it waits for.)
            pending.append({'id': STEP_ID + step, **optional, **row(WAITING, 'step_waits_for_another')})
        elif state in BROKEN_STEP:
            item = {'id': STEP_ID + step, **optional, **row(FAILED, 'step_did_not_finish', do='retry_step', step=step)}
            (pending if optional else attention).append(item)
    return attention, pending


# An app's checks that decide the outcome (app_items), and the ones among them whose
# failure needs attention: the app itself is not there or does not answer on this PC.
APP_CHECKS = ('installed', 'address', 'login', 'home', 'remote')
APP_BROKEN = ('installed', 'address')


def app_items(apps):
    """(attention, pending) from the apps: one that is not installed or does not answer
    needs attention; a login NekoServer could not use, a home or Tailscale address that
    did not answer when this server opened it, an app still starting, or one whose
    container could not be checked (Docker did not answer) is pending. An address that is
    not set up, or was not opened, holds nothing up."""
    attention, pending = [], []
    for app in apps:
        for name in (name for name in APP_CHECKS if name in app['states']):
            state = app['states'][name]
            item = {'id': f"{name}:{app['id']}", **state}
            if state['state'] == FAILED:
                (attention if name in APP_BROKEN else pending).append(item)
            elif (state['state'] == WAITING and state['reason'] != 'not_installed_yet') or (
                name == 'installed' and state['state'] == NOT_TESTED
            ):
                pending.append(item)
    return attention, pending


def portal_items(portal):
    """(attention, pending) from the at-home app menu: pending when it did not answer
    when this server opened it, as an app's home address is (app_items)."""
    failed = portal is not None and portal['state'] == FAILED
    return [], ([{**portal, 'id': 'portal:home'}] if failed else [])


def backup_items(backups, plan):
    """(attention, pending) from the backups' runs. A backup whose step did not finish is
    already listed as that step (step_items), marked optional when it is: listed again
    here, the USB drive's weekly copy, optional until a drive is chosen, would hold a
    ready server back as "not finished yet"."""
    ran = [b for b in backups if b['step'] not in plan or b['reason'] not in STEP_REASONS]
    attention = [{**b, 'id': 'backup:' + b['id']} for b in ran if b['state'] == FAILED]
    pending = [{**b, 'id': 'backup:' + b['id']} for b in ran if b['state'] in (WAITING, NOT_TESTED)]
    return attention, pending


def outcome(attention, pending):
    """The page's heading: something needed failed; else something needed is still to do;
    else ready (an optional extra left over does not make a usable server look unfinished)."""
    if attention:
        return ATTENTION
    return PENDING if [item for item in pending if not item.get('optional')] else READY


def counted(rows):
    """How many rows are in each state."""
    return {state: sum(r['state'] == state for r in rows) for state in (DONE, FAILED, NOT_TESTED, WAITING)}


def summary(facts):
    """The finished server, judged:

    {'outcome': ready | pending | attention,
     'ready': True unless something the server needs failed (pending tasks leave it True),
     'optional_left': how many optional extras did not finish (the outcome leaves them out),
     'portal': None, or {'url', state...} for the at-home app menu,
     'apps': [{'id', 'name', 'url', 'local_url', 'home_url', 'remote_url', 'test',
               'states': {'installed', 'login', 'address', 'home', 'remote', 'account',
                          'browser', 'tried' (when the app has a test)}}],
     'server': {'backup': one state for all backups, 'restore': one for all restores (restore_row)},
     'backups': [{'id', 'step', state...}], 'restores': [{'id', state...}], 'tv': [{'id', state...}],
     'attention': what failed and is needed, 'pending': what waits or was put off,
     'tests': every test a person can try, with its state,
     'checked': counts of what programs checked, 'tried': counts of what people tried}

    A state is {'state': done | failed | not_tested | waiting, 'reason': a word or None,
    'action': None or {'do': ..., and what it is done to}}.
    """
    apps = app_rows(facts)
    backups, restores, tv = backup_rows(facts), restore_rows(facts), tv_rows(facts)
    portal = portal_row(facts)
    attention, pending = [], []
    checked = (step_items(facts), app_items(apps), portal_items(portal), backup_items(backups, facts['plan']))
    for found in checked:
        attention += [item for item in found[0] if item['id'] not in {a['id'] for a in attention}]
        pending += found[1]
    tests = [{'id': app['test'], 'app': app['id'], **app['states']['tried']} for app in apps if app['test']]
    tests += tv + restores
    machine = [app['states'][name] for app in apps for name in ('installed', 'login', 'address')] + backups
    return {
        'outcome': outcome(attention, pending),
        'ready': not attention,
        # The optional extras still left (they never hold the outcome back).
        'optional_left': sum(bool(item.get('optional')) for item in pending),
        # The at-home app menu: its address and whether it answered when opened here.
        'portal': portal,
        # The updates and every backup of this server set up (the heading's "scheduled").
        'scheduled': facts['steps'].get('maintenance') == 'success'
        and bool(backups)
        and all(facts['steps'].get(found['step']) == 'success' for found in backups),
        'apps': apps,
        'server': {
            'backup': row(together(backups), None if backups else 'no_backup_set_up'),
            'restore': restore_row(restores),
        },
        'backups': backups,
        'restores': restores,
        'tv': tv,
        'attention': attention,
        'pending': pending,
        'tests': tests,
        'checked': counted(machine),
        'tried': counted(tests),
    }


# ---- reading the facts from the server -------------------------------------------------


def app_drive(config):
    """The app drive's folder as the settings name it, every link followed."""
    return Path(os.path.realpath(mount_path(config['data_mount'])))


def chosen_apps(config, links=None, home=None):
    """The apps this server is meant to have, each with its address on this PC, its
    home-network address and its Tailscale address (None where that is not set up), and
    the one a phone uses ('url': the Tailscale one when there is one)."""
    links = links if isinstance(links, dict) else {}
    home = home if isinstance(home, dict) else {}
    selected = list(media_services(config))
    if immich_wanted(config):
        selected.append('immich')
    if nextcloud_enabled(config):
        selected.append('nextcloud')
    found = []
    for app in (a for a in APPS if a in selected):
        local = f'http://127.0.0.1:{app_port(app)}/'
        url = links.get(app) if isinstance(links.get(app), str) else None
        found.append(
            {
                'id': app,
                'name': APPS[app][0],
                'url': url or local,
                'local_url': local,
                'home_url': home.get(app),
                'remote_url': url,
            }
        )
    return found


def tailscale_report(data):
    """The Tailscale step's report of the apps' addresses; {} while this Linux has not finished
    joining Tailscale, as after installing Linux again: the report is then the old Linux's."""
    if step_states(data, None).get('tailscale', 'success') != 'success':
        return {}
    return read_object(below(data, 'reports', 'gateway-tailnet.json'))


def home_links(config, report):
    """{app: its home-network address, 'portal': the at-home app menu's} from the home
    gateway's report: only when it says it is set up, and only at a home-network address."""
    from urllib.parse import urlsplit

    import gateway_tools

    if (
        not isinstance(report, dict)
        or report.get('status') != 'configured'
        or not isinstance(report.get('portal'), str)
    ):
        return {}
    host = urlsplit(report['portal']).hostname
    if not gateway_tools.home_address(host):
        return {}
    try:
        ports = gateway_tools.lan_ports(config)
    except (RuntimeError, KeyError, TypeError, ValueError):
        return {}
    services = report.get('services') if isinstance(report.get('services'), list) else []
    found = {app: f'https://{host}:{port}/' for app, port in ports.items() if app in services}
    return {**found, 'portal': report['portal']}


def app_backup_off(config):
    """The nightly app backup is of the media apps and Nextcloud: off when none of them is
    set up (the dashboard's rule too: collect.rs retired)."""
    if nextcloud_enabled(config):
        return False
    services = config.get('media', {}).get('services')
    none_listed = isinstance(services, list) and not media_services(config)
    return none_listed or not (media_group(config, 'movies') or media_group(config, 'music'))


def offline_backup_off(config):
    """No removable drive was chosen for the offline copy."""
    photos = config.get('photos', {})
    return photos.get('external_backup_wanted') is False and not photos.get('external_backup_uuid')


def switched_off(config):
    """The backup steps that finish with nothing to do, as their app or switch is off
    (the dashboard's backups page says "Switched off" for the same ones: collect.rs retired)."""
    off = {
        'app_backup': app_backup_off(config),
        'music_backup': not music_backed_up(config),
        'photo_preservation': not immich_wanted(config),
        'photo_backup': offline_backup_off(config),
    }
    return sorted(step for step, is_off in off.items() if is_off)


def tv_set_up(config, data):
    """The TV step set the TV up: the TV was not turned down, and the step wrote its report."""
    if config.get('tv', {}).get('wanted') is False:
        return False
    report = below(data, *TV_REPORT)
    return report is not None and report.is_file()


def steps_for_later(data):
    """The steps whose own work is done and whose rest is for the person, whenever they
    like (installer.outcome's `later`: the phone, the drive for the offline copy)."""
    states = read_object(below(data, 'installer', 'state', 'state.json'))
    return sorted(str(name) for name, state in states.items() if isinstance(state, dict) and state.get('later') is True)


def job_statuses(data):
    """How each backup's last run ended, from its own report (reports/jobs)."""
    found = {}
    for _, report in BACKUPS:
        status = read_object(below(data, 'reports', 'jobs', report + '.json')).get('status')
        found[report] = status if status in ('pass', 'partial', 'fail', 'running') else None
    return found


def drive_facts(config, ask=None):
    """What the runtime knows of the backups' drive (collect.rs job_states), so this page and
    the dashboard judge alike: 'elsewhere', the backups whose last copy is not on the drive in
    use now ({report: when it runs next, or None}), and 'untested_here', the restore tests
    whose backup is not on it. Both empty when the runtime can't be asked."""
    import acceptance

    states = (ask or acceptance.job_states)(config)[0] or {}
    jobs = [job for job in states.get('backups') or [] if isinstance(job.get('earlier'), dict)]
    return {
        'elsewhere': {job['id']: (job.get('timer') or {}).get('next_run_at') for job in jobs},
        'untested_here': [test for test in states.get('untested_here') or [] if isinstance(test, str)],
    }


def checklist_rows(data):
    """The acceptance checklist's tests a person recorded as passed or failed, as saved."""
    report = read_object(below(data, 'reports', 'acceptance', 'latest.json'))
    rows = report.get('manual') if isinstance(report.get('manual'), list) else []
    return [
        r
        for r in rows
        if isinstance(r, dict)
        and isinstance(r.get('id'), str)
        and r.get('status') in ('pass', 'fail')
        and r.get('evidence') == 'user_reported'
    ]


def witnessed_tests(data):
    """The acceptance checklist's tests a person recorded as passed or failed."""
    return {r['id']: r['status'] for r in checklist_rows(data)}


def a_time(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def said_times(data):
    """When each answer was given, in the checklist ('checklist') and on this page
    ('person'), so the newer of two answers to one test counts (newer_word)."""
    saved = read_object(below(data, *TESTS_FILE)).get('tests')
    saved = saved if isinstance(saved, dict) else {}
    return {
        'checklist': {r['id']: r['confirmed_at'] for r in checklist_rows(data) if a_time(r.get('confirmed_at'))},
        'person': {
            str(test): entry['at']
            for test, entry in saved.items()
            if isinstance(entry, dict) and a_time(entry.get('at'))
        },
    }


def tv_confirmed(data):
    """The TV tests (tv_picture ...) a person said worked in the TV step: the tries its
    report keeps as confirmed, each standing for the tests modules/tv.HANDOFF_TESTS names."""
    from modules.tv import HANDOFF_TESTS

    rows = read_object(below(data, *TV_REPORT)).get('checks')
    confirmed = {
        row.get('check')
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and row.get('status') == 'user_confirmed'
    }
    return sorted(
        'tv_' + test for handoff, tests in HANDOFF_TESTS.items() if 'tv:' + handoff in confirmed for test in tests
    )


def person_tests(data):
    """What a person said on this page about each test (record_test)."""
    saved = read_object(below(data, *TESTS_FILE)).get('tests')
    saved = saved if isinstance(saved, dict) else {}
    return {
        str(test): entry['said']
        for test, entry in saved.items()
        if isinstance(entry, dict) and entry.get('said') in (SEEN, NOT_WORKING, LATER)
    }


def login_states(config):
    """Each app's saved login as the accounts step left it (verified, needs_setup, ...):
    the state only, never the login itself."""
    try:
        import account_store

        apps = account_store.load(config).get('apps', {})
    except (RuntimeError, OSError, ValueError, KeyError, ImportError):
        return {}
    return {app: entry.get('state') for app, entry in apps.items() if isinstance(entry, dict)}


def container_states(config):
    """{app: (state, health)} from Docker, or None when Docker did not answer."""
    try:
        import status_checks

        found = status_checks.applications(config)
    except (RuntimeError, OSError, ValueError, ImportError):
        return None
    if found and all(app['state'] == 'unknown' for app in found):
        return None
    return {app['id']: (app['state'], app['health']) for app in found}


def waiting_for_files(config, containers):
    """The apps that can't start until their files are restored: Immich, when its photos are not
    on the drive in use now (account_setup.immich_waits_for_its_photos, which setup's own
    account step goes by too)."""
    state, health = (containers or {}).get('immich', ('missing', 'unknown'))
    if state == 'missing' or (state in RUNNING_STATES and health == 'healthy'):
        return []
    try:
        import account_setup

        return ['immich'] if account_setup.immich_waits_for_its_photos(config) else []
    except (RuntimeError, OSError, ValueError, KeyError, ImportError):
        return []


# Opening an address from this server. On a slow PC an app's first page after setup can take
# many seconds, and it answered all the same. All of them are asked at once, so the
# finishing screen waits no longer than this altogether.
REACH_SECONDS = 20


def each_at_once(ask, asked):
    """{key: ask(value)} for each of `asked`'s, all asked at the same time."""
    from concurrent.futures import ThreadPoolExecutor

    if not asked:
        return {}
    with ThreadPoolExecutor(max_workers=len(asked)) as workers:
        return dict(zip(asked, workers.map(ask, asked.values())))


def page_answers(opener, url, timeout=REACH_SECONDS):
    """Whether an address answers: an error page of the app counts (it is there), a server
    error and no connection do not."""
    import urllib.error

    try:
        with opener.open(url, timeout=timeout):
            return True
    except urllib.error.HTTPError as answer:
        answer.close()
        return answer.code < 500
    except (OSError, ValueError):
        return False


def answering(apps, opener=None):
    """Whether each app answers at its address on this PC."""
    from neko_common import local_opener

    opener = opener or local_opener()
    return each_at_once(lambda url: page_answers(opener, url), {app['id']: app['local_url'] for app in apps})


def home_answers(config, urls):
    """{app: True | False} for each home-network address, opened from this server with the
    home gateway's own certificate trusted (as the acceptance check does); no proxy and no
    redirect is followed, so nothing but this server's own address is opened. {} when the
    certificate cannot be read: then nothing is said to be checked."""
    import ssl
    import urllib.request

    from neko_common import local_opener, safe_path

    try:
        ca = safe_path(app_drive(config) / 'gateway/caddy-state/caddy/pki/authorities/local/root.crt')
        context = ssl.create_default_context(cafile=str(ca))
    except (OSError, RuntimeError, ValueError):  # ssl.SSLError is an OSError
        return {}
    opener = local_opener(urllib.request.HTTPSHandler(context=context))
    return each_at_once(lambda url: page_answers(opener, url), urls)


def remote_answers(urls):
    """{app: True | False} for each Tailscale address, opened at this server's own Tailscale
    address (never wherever a name points), its certificate checked. {} when this server's
    Tailscale address is not known: then nothing is said to be checked."""
    from urllib.parse import urlsplit

    import gateway_tools

    address = gateway_tools.tailscale_address(gateway_tools.tailscale_status())
    if not address:
        return {}

    def opened(url):
        part = urlsplit(url)
        try:
            return gateway_tools.https_answers(part.hostname, part.port or 443, address, timeout=REACH_SECONDS)
        except (OSError, ValueError, TypeError):
            return False

    return each_at_once(opened, urls)


def reaching(config, apps, portal=None):
    """{'home': {...}, 'remote': {...}}: each address of each app (and the app menu at
    home) opened from this server. Only addresses that are set up are opened."""
    home = {app['id']: app['home_url'] for app in apps if app.get('home_url')}
    if portal:
        home['portal'] = portal
    remote = {app['id']: app['remote_url'] for app in apps if app.get('remote_url')}
    try:
        return {
            'home': home_answers(config, home) if home else {},
            'remote': remote_answers(remote) if remote else {},
        }
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError):
        return {'home': {}, 'remote': {}}


def browser_report(data, since=None):
    """The browser sign-in report (modules/desktop.SIGNIN_REPORT) as it bears on this run:
    'checked_now' keeps only the apps it looked at during this run (written at or after
    `since`, when this run's plan was made). No password is in it."""
    report = read_object(below(data, 'reports', 'browser-signin.json'))
    at = report.get('at')
    fresh = since is not None and isinstance(at, (int, float)) and at >= since
    checked = report.get('checked') if isinstance(report.get('checked'), list) else []
    found = {
        'apps': report.get('apps') if isinstance(report.get('apps'), dict) else {},
        'reasons': report.get('reasons') if isinstance(report.get('reasons'), dict) else {},
        'checked_now': [app for app in checked if isinstance(app, str)] if fresh else [],
    }
    # Missing from a report an earlier release wrote: its reasons' words are read instead.
    if isinstance(report.get('reason_codes'), dict):
        found['reason_codes'] = report['reason_codes']
    return found


def collect(config, plan, read=None, since=None):
    """The facts `summary` judges, read from the server. `plan`: the steps this server's
    setup runs (wizard.planned). `read`: stand-ins for the parts that ask a program
    ('containers', 'logins', 'answers', 'library', 'reach'), each a function of (config,
    apps). `since`: when this run began (its plan), so a browser sign-in seen by an
    earlier run is not said to be seen now."""
    read = read or {}
    data = app_drive(config)
    home = home_links(config, read_object(below(data, 'reports', 'gateway-lan.json')))
    links = tailscale_report(data).get('links')
    apps = chosen_apps(config, links, home)

    def asked(name, default):
        return read[name](config, apps) if name in read else default()

    containers = asked('containers', lambda: container_states(config))

    return {
        'apps': apps,
        'plan': list(plan),
        'steps': step_states(data, None),
        'later': steps_for_later(data),
        'off': switched_off(config),
        'tv': tv_set_up(config, data),
        'containers': containers,
        'waits_for_files': waiting_for_files(config, containers),
        'logins': asked('logins', lambda: login_states(config)),
        'answers': asked('answers', lambda: answering(apps)),
        'portal': home.get('portal'),
        'reach': asked('reach', lambda: reaching(config, apps, home.get('portal'))),
        'browser': browser_report(data, since),
        'library': asked('library', dict),
        'jobs': job_statuses(data),
        **asked('drive', lambda: drive_facts(config)),
        **answers(data),
    }


def answers(data):
    """What people said about the tests: in the acceptance checklist, on the finishing
    page, and in the TV step, with when (said_times)."""
    return {
        'witnessed': witnessed_tests(data),
        'person': person_tests(data),
        'said_at': said_times(data),
        'tv_confirmed': tv_confirmed(data),
    }


def answered_since(config, facts):
    """`facts` (collect) with what people said about the tests read again, so the page
    shows an answer given after setup looked; the rest is as setup found it."""
    return {**facts, **answers(app_drive(config))}


def known_tests():
    return {test for test, *_ in APP_TESTS} | set(TV_TESTS) | {test for test, _ in RESTORES}


def real_answer(entry):
    """The last real answer (SEEN or NOT_WORKING) a saved entry holds, with its time when
    that is a time, or {} when it holds none (nothing, or LATER as rc.13 saved it)."""
    if not isinstance(entry, dict) or entry.get('said') not in (SEEN, NOT_WORKING):
        return {}
    return {'said': entry['said'], **({'at': entry['at']} if a_time(entry.get('at')) else {})}


def answered(entry, word, at):
    """A test's entry after a person's answer at `at`. A real answer replaces the last one.
    LATER keeps the last real answer and notes only when the test was put off ('later_at'),
    so putting a test off never hides that it failed, or that it worked since. Without a
    real answer, LATER is kept as rc.13 kept it."""
    kept = real_answer(entry) if word == LATER else {}
    if kept:
        return {**kept, 'later_at': at}
    return {'said': word, 'at': at}


def record_test(config, test, word, now=None):
    """Keep what a person said about a test: SEEN, NOT_WORKING or LATER (answered). Only a
    test this page has, and only one of the three words; anything else is refused."""
    if test not in known_tests() or word not in (SEEN, NOT_WORKING, LATER):
        raise ValueError('That is not a test on this page, or not an answer to one, so nothing was saved.')
    data = app_drive(config)
    path = below(data, *TESTS_FILE)
    if path is None or not data.is_dir():
        raise RuntimeError(
            'The apps drive is not where the settings say, so your answer was not saved. Check that the apps drive '
            'is connected, then answer again.'
        )
    saved = read_object(path)
    tests = saved.get('tests') if isinstance(saved.get('tests'), dict) else {}
    tests[test] = answered(tests.get(test), word, time.time() if now is None else now)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_json(path, {'format': 'neko-person-tests-v1', 'tests': tests})
    return tests[test]
