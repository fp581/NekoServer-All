"""The finishing page ("ready / remaining tasks"): finish_states keeps apart, for each chosen
app, installed / login verified / address answering / tried by a person, and for the server
backup made / restore tried, each as done, failed, not tested or waiting with a reason and a
named next action. An empty library is neither a failure nor a passed playback test; no
single "all passed" covers what nobody tested; and a task put off leaves the server ready
and stays in the list."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import finish_states  # noqa: E402
import finish_guides  # noqa: E402
import finish_page  # noqa: E402
import wizard  # noqa: E402
from finish_states import ATTENTION, DONE, FAILED, LATER, NOT_TESTED, NOT_WORKING, PENDING, READY, SEEN, WAITING  # noqa: E402

TEMPLATE = json.loads((ROOT / 'config.json').read_text())
PLAN = TEMPLATE['profiles']['full']
APPS = ('jellyfin', 'navidrome', 'immich', 'nextcloud', 'sonarr')
PLANTED = 'planted-' + 'x' * 20  # stands for a password; must never come back


def facts(**changes):
    """A server where every program's check passed and no person has tried anything."""
    found = {
        'apps': [
            {'id': a, 'name': a.title(), 'url': f'https://{a}.example.ts.net/', 'local_url': f'http://127.0.0.1/{a}'}
            for a in APPS
        ],
        'plan': list(PLAN),
        # Every step of the full setup, and the music backup the music step brings with it.
        'steps': {step: 'success' for step in [*PLAN, *(step for step, _ in finish_states.BACKUPS)]},
        'containers': {a: ('running', 'healthy') for a in APPS},
        'logins': {a: 'verified' for a in APPS},
        'answers': {a: True for a in APPS},
        'library': {},
        'jobs': {report: 'pass' for _, report in finish_states.BACKUPS},
        'witnessed': {},
        'person': {},
    }
    for key, value in changes.items():
        found[key] = {**found[key], **value} if isinstance(value, dict) and isinstance(found.get(key), dict) else value
    return found


# The states that decide the outcome, and the person's try; the addresses at home and
# away, the account and the browser are told apart further down (ReachTests, SigninTests).
CORE = ('installed', 'login', 'address', 'tried')


def states_of(result, app, keys=CORE):
    found = next(a for a in result['apps'] if a['id'] == app)['states']
    return {name: s['state'] for name, s in found.items() if name in keys}


class SummaryTests(unittest.TestCase):
    def test_what_programs_checked_and_what_people_tried_are_kept_apart(self):
        result = finish_states.summary(facts())
        self.assertEqual((result['outcome'], result['ready']), (READY, True))
        self.assertEqual(
            states_of(result, 'jellyfin'), {'installed': DONE, 'login': DONE, 'address': DONE, 'tried': NOT_TESTED}
        )
        # Every program's check passed, and still nothing says a person tried anything.
        self.assertEqual(result['checked'][DONE], 3 * len(APPS) + len(finish_states.BACKUPS))
        self.assertEqual(result['tried'][DONE], 0)
        self.assertEqual(result['tried'][NOT_TESTED], len(result['tests']))
        self.assertGreater(len(result['tests']), 4)
        self.assertEqual(result['server']['backup']['state'], DONE)
        self.assertEqual(result['server']['restore']['state'], NOT_TESTED)
        # Nothing in the answer sums the two kinds up as one "all passed".
        self.assertFalse([key for key in result if 'all' in key or 'pass' in key])

    def test_an_app_without_a_test_of_its_own_has_no_tried_state(self):
        result = finish_states.summary(facts())
        self.assertNotIn('tried', states_of(result, 'sonarr'))
        self.assertEqual(
            {t['app'] for t in result['tests'] if 'app' in t}, {'jellyfin', 'navidrome', 'immich', 'nextcloud'}
        )

    def test_an_empty_library_is_neither_a_failure_nor_a_passed_test(self):
        result = finish_states.summary(facts(library={'jellyfin': 0, 'navidrome': 0}))
        self.assertEqual((result['outcome'], result['ready']), (READY, True))
        for app in ('jellyfin', 'navidrome'):
            tried = next(a for a in result['apps'] if a['id'] == app)['states']['tried']
            self.assertEqual((tried['state'], tried['reason']), (NOT_TESTED, 'empty_library'))
            self.assertEqual(tried['action']['do'], 'add_media')
            self.assertIn('test_later', tried['action']['also'])
            self.assertEqual(states_of(result, app)['installed'], DONE)
        self.assertEqual(result['attention'], [])
        # A library with something in it is simply not tried yet.
        full = finish_states.summary(facts(library={'jellyfin': 12}))
        tried = next(a for a in full['apps'] if a['id'] == 'jellyfin')['states']['tried']
        self.assertEqual(
            (tried['state'], tried['reason'], tried['action']['do']), (NOT_TESTED, 'nobody_tried_yet', 'try')
        )

    def test_only_a_persons_word_makes_a_test_done_or_failed(self):
        result = finish_states.summary(
            facts(person={'play_video': SEEN, 'play_song': NOT_WORKING, 'phone_photo': LATER, 'tv_sound': SEEN})
        )
        self.assertEqual(states_of(result, 'jellyfin')['tried'], DONE)
        self.assertEqual(states_of(result, 'navidrome')['tried'], FAILED)
        self.assertEqual(states_of(result, 'immich')['tried'], WAITING)
        self.assertEqual(states_of(result, 'nextcloud')['tried'], NOT_TESTED)
        # The TV: sound was seen; picture, controller and Steam were not, each on its own.
        self.assertEqual({t['id']: t['state'] for t in result['tv']}['tv_sound'], DONE)
        self.assertEqual({t['id']: t['state'] for t in result['tv']}['tv_picture'], NOT_TESTED)
        self.assertEqual(result['tried'][DONE], 2)
        # A test a person failed, or put off, does not make the server unready.
        self.assertEqual((result['outcome'], result['ready']), (READY, True))

    def test_a_test_passed_in_the_acceptance_checklist_counts_as_tried(self):
        result = finish_states.summary(facts(witnessed={'media_workflow': 'pass', 'cloud_client': 'fail'}))
        self.assertEqual(states_of(result, 'jellyfin')['tried'], DONE)
        self.assertEqual(states_of(result, 'nextcloud')['tried'], FAILED)

    def test_a_backup_that_exists_is_not_a_restore_that_was_tried(self):
        result = finish_states.summary(facts())
        self.assertEqual(result['server']['backup']['state'], DONE)
        self.assertEqual(result['server']['restore']['state'], NOT_TESTED)
        self.assertEqual({r['state'] for r in result['restores']}, {NOT_TESTED})
        self.assertEqual({r['action']['do'] for r in result['restores']}, {'try_restore'})
        every = {test: 'pass' for test, _ in finish_states.RESTORES}
        self.assertEqual(finish_states.summary(facts(witnessed=every))['server']['restore']['state'], DONE)
        one_failed = {**every, 'app_restore': 'fail'}
        self.assertEqual(finish_states.summary(facts(witnessed=one_failed))['server']['restore']['state'], FAILED)
        some = {'app_restore': 'pass'}
        self.assertEqual(finish_states.summary(facts(witnessed=some))['server']['restore']['state'], NOT_TESTED)

    def test_each_backup_says_whether_it_ran(self):
        result = finish_states.summary(facts(jobs={'music': None, 'host': 'running'}))
        by_id = {b['id']: b for b in result['backups']}
        self.assertEqual((by_id['music']['state'], by_id['music']['action']['do']), (NOT_TESTED, 'run_backup'))
        self.assertEqual(by_id['host']['state'], WAITING)
        self.assertEqual(result['server']['backup']['state'], NOT_TESTED)
        self.assertEqual((result['outcome'], result['ready']), (PENDING, True))
        failed = finish_states.summary(facts(jobs={'applications': 'fail'}))
        self.assertEqual(failed['server']['backup']['state'], FAILED)
        self.assertEqual((failed['outcome'], failed['ready']), (ATTENTION, False))
        partial = finish_states.summary(facts(jobs={'external': 'partial'}))
        self.assertEqual({b['id']: b['reason'] for b in partial['backups']}['external'], 'left_something_out')
        self.assertEqual(partial['outcome'], ATTENTION)

    def test_a_task_put_off_leaves_the_server_ready_and_stays_in_the_list(self):
        result = finish_states.summary(
            facts(steps={'notifications': 'needs_setup', 'photo_backup': 'needs_setup', 'assistant': 'failed'})
        )
        self.assertEqual((result['outcome'], result['ready']), (PENDING, True))
        self.assertEqual(result['attention'], [])
        ids = {item['id']: item for item in result['pending']}
        for step in ('notifications', 'photo_backup', 'assistant'):
            self.assertIn('step:' + step, ids)
        self.assertEqual(ids['step:notifications']['action'], {'do': 'finish_step', 'step': 'notifications'})
        self.assertEqual(ids['step:assistant']['action'], {'do': 'retry_step', 'step': 'assistant'})
        # The offline backup that waits for a drive is listed as waiting, not as failed.
        self.assertEqual({b['id']: b['state'] for b in result['backups']}['external'], WAITING)
        self.assertEqual(result['server']['backup']['state'], DONE)

    def test_a_core_step_that_failed_needs_attention(self):
        result = finish_states.summary(facts(steps={'media': 'failed'}))
        self.assertEqual((result['outcome'], result['ready']), (ATTENTION, False))
        jellyfin = next(a for a in result['apps'] if a['id'] == 'jellyfin')['states']
        self.assertEqual(jellyfin['installed']['action'], {'do': 'retry_step', 'step': 'media'})
        # What depends on it waits; it is not counted as failed a second time.
        self.assertEqual(
            (WAITING,) * 3, (jellyfin['login']['state'], jellyfin['address']['state'], jellyfin['tried']['state'])
        )
        self.assertEqual(states_of(result, 'immich')['installed'], DONE)
        self.assertIn('step:media', {item['id'] for item in result['attention']})
        missing = finish_states.summary(facts(steps={'docker': 'blocked'}))
        self.assertEqual(missing['outcome'], ATTENTION)
        never_ran = facts()
        del never_ran['steps']['nextcloud']
        self.assertEqual(finish_states.summary(never_ran)['outcome'], ATTENTION)

    def test_a_container_tells_installed_apart_from_running(self):
        cases = (
            (('exited', 'unknown'), FAILED, 'restart_app'),
            (('missing', 'unknown'), FAILED, 'retry_step'),
            (('running', 'unhealthy'), FAILED, 'restart_app'),
            (('running', 'starting'), WAITING, None),
            (('running', 'not_defined'), DONE, None),
        )
        for container, state, action in cases:
            result = finish_states.summary(facts(containers={'navidrome': container}))
            found = next(a for a in result['apps'] if a['id'] == 'navidrome')['states']['installed']
            self.assertEqual(found['state'], state, container)
            self.assertEqual((found['action'] or {}).get('do'), action, container)
            self.assertEqual(result['ready'], state != FAILED, container)
        unread = finish_states.summary(facts(containers=None))
        self.assertEqual(states_of(unread, 'jellyfin')['installed'], NOT_TESTED)
        # Login and address are still checked; only "installed" is not known.
        self.assertEqual(unread['checked'][DONE], 2 * len(APPS) + len(finish_states.BACKUPS))
        self.assertEqual(unread['outcome'], PENDING)

    def test_login_and_address_are_states_of_their_own(self):
        result = finish_states.summary(
            facts(
                logins={'jellyfin': 'needs_setup', 'immich': 'started', 'sonarr': None},
                answers={'navidrome': False, 'nextcloud': None},
            )
        )
        self.assertEqual(
            states_of(result, 'jellyfin'), {'installed': DONE, 'login': FAILED, 'address': DONE, 'tried': NOT_TESTED}
        )
        self.assertEqual(states_of(result, 'immich')['login'], WAITING)
        self.assertEqual(states_of(result, 'sonarr')['login'], NOT_TESTED)
        self.assertEqual(states_of(result, 'navidrome')['address'], FAILED)
        self.assertEqual(states_of(result, 'nextcloud')['address'], NOT_TESTED)
        # An app that does not answer needs attention; a login to enter again is a task.
        self.assertEqual(result['outcome'], ATTENTION)
        self.assertEqual([item['id'] for item in result['attention']], ['address:navidrome'])
        self.assertIn('login:jellyfin', {item['id'] for item in result['pending']})
        login_only = finish_states.summary(facts(logins={'jellyfin': 'needs_setup'}))
        self.assertEqual((login_only['outcome'], login_only['ready']), (PENDING, True))

    def test_a_server_without_a_tv_or_a_backup_has_no_rows_for_them(self):
        result = finish_states.summary(facts(steps={'tv': 'unavailable', 'music_backup': 'unavailable'}))
        self.assertEqual(result['tv'], [])
        self.assertNotIn('music', {b['id'] for b in result['backups']})
        self.assertNotIn('music_restore', {r['id'] for r in result['restores']})
        none = finish_states.summary(facts(steps={step: 'unavailable' for step, _ in finish_states.BACKUPS}))
        self.assertEqual(
            (none['server']['backup']['state'], none['server']['backup']['reason']), (NOT_TESTED, 'no_backup_set_up')
        )


class Opener:
    """Answers for the apps' addresses: a number is an answer, an error is no connection."""

    def __init__(self, answers):
        self.answers = answers

    def open(self, url, timeout=None):
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        if answer >= 400:
            raise urllib.error.HTTPError(url, answer, 'no', {}, io.BytesIO())
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class CollectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name) / 'ssd'
        self.data.mkdir()
        self.config = {**json.loads(json.dumps(TEMPLATE)), 'data_mount': str(self.data)}
        self.config['nextcloud'] = {**self.config.get('nextcloud', {}), 'enabled': True}
        self.read = {
            'containers': lambda config, apps: {a['id']: ('running', 'healthy') for a in apps},
            'logins': lambda config, apps: {a['id']: 'verified' for a in apps},
            'answers': lambda config, apps: {a['id']: True for a in apps},
        }

    def write(self, parts, value):
        path = self.data.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def test_the_facts_are_read_from_the_servers_own_records(self):
        self.write(
            ('installer', 'state', 'state.json'), {'media': {'status': 'success', 'reason': PLANTED}, 'tv': 'odd'}
        )
        self.write(('reports', 'jobs', 'applications.json'), {'status': 'pass', 'reason': PLANTED})
        self.write(('reports', 'jobs', 'music.json'), {'status': 'something else'})
        self.write(
            ('reports', 'acceptance', 'latest.json'),
            {
                'manual': [
                    {'id': 'app_restore', 'status': 'pass', 'evidence': 'user_reported'},
                    {'id': 'host_restore', 'status': 'pass'},  # not a person's word
                    {'id': 'music_restore', 'status': 'needs_setup', 'evidence': 'user_reported'},
                ]
            },
        )
        self.write(('reports', 'gateway-tailnet.json'), {'links': {'jellyfin': 'https://jellyfin.example.ts.net/'}})
        found = finish_states.collect(self.config, PLAN, self.read)
        self.assertEqual(found['steps'], {'media': 'success'})
        self.assertEqual(
            (found['jobs']['applications'], found['jobs']['music'], found['jobs']['host']), ('pass', None, None)
        )
        self.assertEqual(found['witnessed'], {'app_restore': 'pass'})
        by_id = {a['id']: a for a in found['apps']}
        self.assertIn('nextcloud', by_id)
        self.assertEqual(by_id['jellyfin']['url'], 'https://jellyfin.example.ts.net/')
        self.assertTrue(by_id['nextcloud']['url'].startswith('http://127.0.0.1:'))
        self.assertNotIn(PLANTED, json.dumps(found))
        self.assertNotIn(PLANTED, json.dumps(finish_states.summary(found)))

    def test_an_earlier_linuxs_tailscale_addresses_are_not_given(self):
        address = 'https://neko.example.ts.net:8448/'
        report = {'status': 'configured', 'links': {'jellyfin': address, 'dashboard': address}}
        self.write(('reports', 'gateway-tailnet.json'), report)
        self.write(('installer', 'state', 'state.json'), {'tailscale': {'status': 'needs_setup'}})
        found = finish_states.collect(self.config, PLAN, self.read)
        self.assertEqual([app['remote_url'] for app in found['apps'] if app['remote_url']], [])
        self.assertEqual(finish_guides.tailscale_dashboard(self.config), '')
        self.write(('installer', 'state', 'state.json'), {'tailscale': {'status': 'success'}})
        self.assertEqual(finish_guides.tailscale_dashboard(self.config), address)

    def test_immich_waiting_for_its_photos_is_never_called_still_starting(self):
        """A new media drive: Immich starts over and over until its photos are restored, and the
        page said "still starting, look again in a minute"."""
        found = facts(containers={'immich': ('running', 'starting')}, waits_for_files=['immich'])
        judged = finish_states.summary(found)
        self.assertEqual(states_of(judged, 'immich', ['installed'])['installed'], WAITING)
        self.assertNotIn('installed:immich', [item['id'] for item in judged['attention']])
        item = next(item for item in judged['pending'] if item['id'] == 'installed:immich')
        self.assertEqual(item['reason'], 'waits_for_its_photos')
        self.assertEqual(wizard.state_said(item), "waiting (it can't start until its photos are restored)")
        self.assertIn('sudo bash install.sh --recover', finish_page.TODO_SAID[item['action']['do']])
        self.assertNotIn(item['reason'], finish_page.RUNS_BY_ITSELF)
        # Without that, a container still starting is said as before.
        judged = finish_states.summary(facts(containers={'immich': ('running', 'starting')}))
        item = next(item for item in judged['pending'] if item['id'] == 'installed:immich')
        self.assertEqual(item['reason'], 'still_starting')

    def test_a_backup_that_is_not_on_the_drive_in_use_is_owed_again(self):
        """The media drive was replaced by an empty one: the reports still say "pass", for copies
        that are not on it. The runtime says which (collect.rs job_states)."""
        for report in ('applications', 'host'):
            self.write(('reports', 'jobs', report + '.json'), {'status': 'pass'})
        steps = {'app_backup': {'status': 'success'}, 'host_backup': {'status': 'success'}}
        self.write(('installer', 'state', 'state.json'), steps)
        finish_states.record_test(self.config, 'app_restore', SEEN)
        states = {
            'backups': [
                {'id': 'applications', 'earlier': {'at': 5, 'replaced': True}, 'timer': {'next_run_at': 1.8e9}},
                {'id': 'host', 'timer': {}},
            ],
            'untested_here': ['app_restore'],
        }
        read = {**self.read, 'drive': lambda config, apps: finish_states.drive_facts(config, lambda _: (states, None))}
        judged = finish_states.summary(finish_states.collect(self.config, PLAN, read))
        made = {row['id']: row for row in judged['backups']}
        self.assertEqual(made['applications']['state'], NOT_TESTED)
        self.assertEqual(made['applications']['reason'], 'not_on_this_drive')
        self.assertEqual(made['host']['state'], DONE)
        self.assertEqual(judged['restores'][0], {'id': 'app_restore', **judged['restores'][0], 'state': NOT_TESTED})
        labels = dict(wizard.backup_states(judged))
        self.assertNotIn(wizard.BACKUPS_DONE, labels)
        said = wizard.backup_said(made['applications'])
        self.assertRegex(said, r'^not made on this drive yet; the next one is due on 2027-01-1\d \d\d:\d\d$')
        self.assertEqual(wizard.backup_said({**made['applications'], 'next_run': None}), 'not made on this drive yet')
        # The runtime could not be asked: the reports are all there is.
        self.assertEqual(
            finish_states.drive_facts(self.config, lambda _: (None, 'why')), {'elsewhere': {}, 'untested_here': []}
        )

    def test_a_yes_in_the_tv_step_counts_as_tried(self):
        """The TV step asks the person to try Steam, the controller, picture and sound and
        keeps their yes (tv-setup.json): the finishing page counts those tests as tried, and a
        "no" said on the page still wins."""
        checks = [{'check': 'tv:packages', 'status': 'pass'}, {'check': 'tv:controller', 'status': 'needs_setup'}]
        checks += [
            {'check': 'tv:' + c, 'status': 'user_confirmed'}
            for c in ('display_audio_playback', 'steam_login_remote_play')
        ]
        self.write(('reports', 'tv-setup.json'), {'user': 'neko', 'checks': checks})
        self.write(('installer', 'state', 'state.json'), {'tv': {'status': 'success'}})
        found = finish_states.collect(self.config, PLAN, self.read)
        tv = {row['id']: row['state'] for row in finish_states.summary(found)['tv']}
        self.assertEqual(tv, {'tv_picture': DONE, 'tv_sound': DONE, 'tv_controller': NOT_TESTED, 'tv_steam': DONE})
        finish_states.record_test(self.config, 'tv_sound', NOT_WORKING)
        found = finish_states.collect(self.config, PLAN, self.read)
        self.assertEqual({row['id']: row['state'] for row in finish_states.summary(found)['tv']}['tv_sound'], FAILED)

    def test_what_a_person_said_is_kept_and_read_back(self):
        kept = finish_states.record_test(self.config, 'play_video', SEEN, now=123.0)
        self.assertEqual(kept, {'said': SEEN, 'at': 123.0})
        finish_states.record_test(self.config, 'phone_photo', LATER)
        finish_states.record_test(self.config, 'play_video', NOT_WORKING)  # they tried again
        found = finish_states.collect(self.config, PLAN, self.read)
        self.assertEqual(found['person'], {'play_video': NOT_WORKING, 'phone_photo': LATER})
        for test, word in (('not_a_test', SEEN), ('play_video', 'pass'), ('play_video', PLANTED)):
            with self.assertRaises(ValueError):
                finish_states.record_test(self.config, test, word)
        self.assertEqual(finish_states.collect(self.config, PLAN, self.read)['person']['play_video'], NOT_WORKING)

    def test_an_answer_is_not_kept_outside_the_app_drive(self):
        outside = self.data.parent / 'elsewhere'
        outside.mkdir()
        (self.data / 'reports').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(RuntimeError):
            finish_states.record_test(self.config, 'play_video', SEEN)
        self.assertEqual(list(outside.iterdir()), [])
        gone = {**self.config, 'data_mount': str(self.data.parent / 'unplugged')}
        with self.assertRaises(RuntimeError):
            finish_states.record_test(gone, 'play_video', SEEN)

    def test_an_app_answers_when_anything_of_it_answers(self):
        apps = [{'id': a, 'local_url': 'http://127.0.0.1/' + a} for a in ('up', 'login_page', 'broken', 'down')]
        opener = Opener(
            {
                'http://127.0.0.1/up': 200,
                'http://127.0.0.1/login_page': 401,
                'http://127.0.0.1/broken': 502,
                'http://127.0.0.1/down': ConnectionRefusedError(),
            }
        )
        self.assertEqual(
            finish_states.answering(apps, opener), {'up': True, 'login_page': True, 'broken': False, 'down': False}
        )

    def test_the_saved_logins_come_back_as_states_only(self):
        import account_store

        stored = {'apps': {'jellyfin': {'username': 'me', 'password': PLANTED, 'state': 'verified'}}}
        real, account_store.load = account_store.load, lambda config: stored
        self.addCleanup(setattr, account_store, 'load', real)
        self.assertEqual(finish_states.login_states(self.config), {'jellyfin': 'verified'})

        def refused(config):
            raise RuntimeError('Invalid private account store; contents preserved')

        account_store.load = refused
        self.assertEqual(finish_states.login_states(self.config), {})


class PutOffTests(unittest.TestCase):
    """Pressing "Test later" on the finishing page puts a test off and never erases the last
    real answer: a test that failed stays failed until a person says it worked, and one that
    worked stays done."""

    setUp = CollectTests.setUp
    write = CollectTests.write

    def checklist(self, test, status, at):
        """The acceptance checklist with one witnessed answer."""
        row = {'id': test, 'status': status, 'evidence': 'user_reported', 'confirmed_at': at}
        self.write(('reports', 'acceptance', 'latest.json'), {'manual': [row]})

    def shown(self):
        """How the finishing page shows the app restore and the Jellyfin playback test."""
        found = finish_states.collect(self.config, PLAN, self.read)
        found.update(steps={**found['steps'], 'app_backup': 'success', 'media': 'success'}, off=[])
        result = finish_states.summary(found)
        restore = {r['id']: r for r in result['restores']}['app_restore']
        return restore['state'], states_of(result, 'jellyfin')['tried']

    def test_a_failed_restore_stays_failed_after_test_later(self):
        self.checklist('app_restore', 'pass', 100.0)  # 1. the checklist says it worked
        finish_states.record_test(self.config, 'app_restore', NOT_WORKING, now=200.0)  # 2. it did not, since
        self.assertEqual(self.shown()[0], FAILED)  # 3. the page shows the failure
        finish_states.record_test(self.config, 'app_restore', LATER, now=300.0)  # 4. Test later
        self.assertEqual(self.shown()[0], FAILED)  # 5. still failed: no new test worked
        finish_states.record_test(self.config, 'app_restore', SEEN, now=400.0)  # tried again, and it worked
        self.assertEqual(self.shown()[0], DONE)

    def test_a_failed_app_test_stays_failed_after_test_later(self):
        self.checklist('media_workflow', 'pass', 100.0)
        finish_states.record_test(self.config, 'play_video', NOT_WORKING, now=200.0)
        finish_states.record_test(self.config, 'play_video', LATER, now=300.0)
        self.assertEqual(self.shown()[1], FAILED)

    def test_a_newer_pass_stays_done_after_test_later(self):
        self.checklist('app_restore', 'fail', 100.0)
        finish_states.record_test(self.config, 'app_restore', SEEN, now=200.0)
        kept = finish_states.record_test(self.config, 'app_restore', LATER, now=300.0)
        self.assertEqual(kept, {'said': SEEN, 'at': 200.0, 'later_at': 300.0})
        self.assertEqual(self.shown()[0], DONE)

    def test_later_with_no_answer_before_is_kept_as_rc13_kept_it(self):
        kept = finish_states.record_test(self.config, 'app_restore', LATER, now=300.0)
        self.assertEqual(kept, {'said': LATER, 'at': 300.0})
        self.assertEqual(self.shown()[0], WAITING)

    def test_a_file_from_rc13_holding_later_is_read_as_put_off(self):
        tests = {'app_restore': {'said': LATER, 'at': 100.0}, 'play_video': {'said': LATER, 'at': 100.0}}
        self.write(finish_states.TESTS_FILE, {'format': 'neko-person-tests-v1', 'tests': tests})
        self.assertEqual(self.shown(), (WAITING, WAITING))
        self.checklist('app_restore', 'fail', 50.0)  # a failure in the checklist still counts
        self.assertEqual(self.shown()[0], FAILED)
        finish_states.record_test(self.config, 'play_video', LATER, now=200.0)
        self.assertEqual(self.shown()[1], WAITING)
        finish_states.record_test(self.config, 'play_video', NOT_WORKING, now=300.0)
        self.assertEqual(self.shown()[1], FAILED)

    def test_a_damaged_entry_is_checked_before_it_is_kept(self):
        tests = {'app_restore': {'said': SEEN, 'at': 'yesterday'}, 'play_video': {'said': PLANTED, 'at': 1.0}}
        self.write(finish_states.TESTS_FILE, {'format': 'neko-person-tests-v1', 'tests': tests})
        kept = finish_states.record_test(self.config, 'app_restore', LATER, now=300.0)
        self.assertEqual(kept, {'said': SEEN, 'later_at': 300.0})
        kept = finish_states.record_test(self.config, 'play_video', LATER, now=300.0)
        self.assertEqual(kept, {'said': LATER, 'at': 300.0})


class RestoreRowTests(unittest.TestCase):
    """The server's one Restore tried row is done only when every restore a person can try
    on this server worked; otherwise it says how far it is and what is left."""

    def restore(self, person):
        # The apps' and the host's backups only: two restores to try.
        gone = dict.fromkeys(('music_backup', 'photo_preservation', 'photo_backup'), 'unavailable')
        result = finish_states.summary(facts(person=person, steps=gone))
        return result['server']['restore']

    def test_one_worked_and_one_put_off_is_not_done(self):
        import wizard

        found = self.restore({'app_restore': SEEN, 'host_restore': LATER})
        self.assertEqual(found['state'], WAITING)
        self.assertEqual((found['tested'], found['needed'], found['left']), (1, 2, ['host_restore']))
        self.assertEqual(
            wizard.restore_said(found), '1 of 2 tests passed. Not tested yet: Restore from the server settings backup.'
        )
        # Left unanswered instead, it is not tried yet, as before.
        self.assertEqual(self.restore({'app_restore': SEEN})['state'], NOT_TESTED)

    def test_one_that_did_not_work_is_named(self):
        import wizard

        found = self.restore({'app_restore': SEEN, 'host_restore': NOT_WORKING})
        self.assertEqual(found['state'], FAILED)
        self.assertEqual(
            wizard.restore_said(found), '1 of 2 tests passed. Failed: Restore from the server settings backup.'
        )

    def test_every_one_worked_is_done_and_said_as_before(self):
        import wizard

        found = self.restore({'app_restore': SEEN, 'host_restore': SEEN})
        self.assertEqual((found['state'], wizard.restore_said(found)), (DONE, 'done'))

    def test_one_restore_alone_is_said_as_before(self):
        import wizard

        found = finish_states.restore_row([{'id': 'app_restore', **finish_states.row(WAITING, 'you_chose_later')}])
        self.assertEqual(wizard.restore_said(found), 'waiting')

    def test_a_backup_put_off_still_leaves_the_backups_done(self):
        """The backups' own row keeps its rule: a USB copy put off holds nothing up."""
        rows = [finish_states.row(DONE), finish_states.row(WAITING, 'step_waits_for_you')]
        self.assertEqual(finish_states.together(rows), DONE)
        self.assertEqual(finish_states.every_one(rows), WAITING)


class FailedAddressTests(unittest.TestCase):
    """A home or Tailscale address, or the app menu at home, that did not answer when setup's
    last checks opened it keeps the page from saying the installation is complete; one not
    set up, or not opened, holds nothing up."""

    def summary(self, reach, portal=None):
        apps = [
            {**app, 'home_url': 'https://192.168.1.20:8096/', 'remote_url': 'https://neko.example.ts.net:8442/'}
            if app['id'] == 'jellyfin'
            else app
            for app in facts()['apps']
        ]
        return finish_states.summary(facts(apps=apps, reach=reach, portal=portal))

    def test_a_home_address_that_did_not_answer_is_left_to_do(self):
        self.assertEqual(self.summary({'home': {'jellyfin': True}, 'remote': {'jellyfin': True}})['outcome'], READY)
        for where in ('home', 'remote'):
            with self.subTest(where=where):
                result = self.summary({where: {'jellyfin': False}})
                self.assertEqual((result['outcome'], result['attention']), (PENDING, []))
                item = next(item for item in result['pending'] if item['id'] == where + ':jellyfin')
                self.assertEqual((item['state'], item['reason']), (FAILED, 'no_answer_here'))
                self.assertFalse(item.get('optional'))

    def test_the_app_menu_that_did_not_answer_is_left_to_do(self):
        result = self.summary({'home': {'portal': False}}, portal='https://192.168.1.20/')
        self.assertEqual(result['outcome'], PENDING)
        self.assertIn('portal:home', {item['id'] for item in result['pending']})
        self.assertEqual(self.summary({'home': {'portal': True}}, portal='https://192.168.1.20/')['outcome'], READY)

    def test_an_address_not_set_up_or_not_opened_holds_nothing_up(self):
        self.assertEqual(finish_states.summary(facts(reach={'home': {'jellyfin': False}}))['outcome'], READY)
        self.assertEqual(self.summary({})['outcome'], READY)

    def test_the_page_and_the_terminal_name_it(self):
        import finish_page
        import wizard

        result = self.summary({'home': {'jellyfin': False, 'portal': False}}, portal='https://192.168.1.20/')
        names = {app['id']: app['name'] for app in result['apps']}
        shown = [finish_page.item_shown(item, names) for item in result['pending']]
        self.assertIn(
            {
                'text': "Jellyfin's home address: failed (it didn't answer when the server opened it)",
                'todo': "Open the address again in a minute. If it still doesn't answer, open Alerts on the dashboard.",
                'retry': None,
                'run_setup': False,
            },
            shown,
        )
        self.assertIn('The app menu at home: failed', ' '.join(item['text'] for item in shown))
        lines = ' '.join(wizard.states_lines(result))
        self.assertIn("At home: failed (it didn't answer when the server opened it)", lines)


class OptionalOutcomeTests(unittest.TestCase):
    """One outcome: an optional extra that did not finish is counted and listed, and a
    usable server stays ready; a needed step that waits is never ready."""

    def test_the_outcome_for_each_kind_of_leftover(self):
        cases = (
            ('every check passed', {}, READY, 0),
            ('an optional extra failed', {'steps': {'assistant': 'failed'}}, READY, 1),
            ('an optional extra waits', {'steps': {'assistant': 'needs_setup'}}, READY, 1),
            ('a needed step failed', {'steps': {'media': 'failed'}}, ATTENTION, 0),
            ('a needed step waits for you', {'steps': {'notifications': 'needs_setup'}}, PENDING, 0),
            ('a backup has not run yet', {'jobs': {'music': None}}, PENDING, 0),
        )
        for name, changes, expected, optional in cases:
            with self.subTest(name):
                result = finish_states.summary(facts(**changes))
                self.assertEqual((result['outcome'], result['optional_left']), (expected, optional))
        self.assertIn('assistant', PLAN)
        left = finish_states.summary(facts(steps={'assistant': 'failed'}))
        self.assertEqual([item.get('optional') for item in left['pending']], [True])


class ReachTests(unittest.TestCase):
    """Each app's home-network and Tailscale addresses, apart: answered when this server
    opened it, did not answer, not checked from here, or not set up."""

    APP = {'id': 'jellyfin', 'home_url': 'https://192.168.1.20:8096/', 'remote_url': None}

    def test_set_up_checked_and_not_checked_are_told_apart(self):
        cases = (
            ({'home': {'jellyfin': True}}, DONE, 'answered_here'),
            ({'home': {'jellyfin': False}}, FAILED, 'no_answer_here'),
            ({}, NOT_TESTED, 'not_checked_from_here'),
        )
        for reach, state, reason in cases:
            found = finish_states.reached({'reach': reach}, 'home', self.APP, True)
            self.assertEqual((found['state'], found['reason']), (state, reason), reach)
        away = finish_states.reached({'reach': {}}, 'remote', self.APP, True)
        self.assertEqual((away['state'], away['reason']), (NOT_TESTED, 'address_not_set_up'))
        waits = finish_states.reached({'reach': {'home': {'jellyfin': True}}}, 'home', self.APP, False)
        self.assertEqual(waits['state'], WAITING)

    def test_the_summary_has_both_addresses_and_the_app_menu(self):
        apps = [{**a, 'home_url': f'https://192.168.1.20/{a["id"]}', 'remote_url': a['url']} for a in facts()['apps']]
        result = finish_states.summary(
            facts(apps=apps, portal='https://192.168.1.20:8442/', reach={'home': {'portal': True, 'jellyfin': True}})
        )
        jellyfin = next(a for a in result['apps'] if a['id'] == 'jellyfin')['states']
        self.assertEqual((jellyfin['home']['state'], jellyfin['remote']['state']), (DONE, NOT_TESTED))
        self.assertEqual(jellyfin['remote']['reason'], 'not_checked_from_here')
        self.assertEqual((result['portal']['url'], result['portal']['state']), ('https://192.168.1.20:8442/', DONE))
        # An address answering here is not a phone reaching it: the outcome does not count them.
        self.assertEqual(result['outcome'], READY)
        self.assertIsNone(finish_states.summary(facts())['portal'])

    def test_home_addresses_come_from_the_gateways_own_report(self):
        config = {'data_mount': '/srv/nekoserver', 'media': {'services': ['jellyfin']}}
        report = {'status': 'configured', 'portal': 'https://192.168.1.20:8442/', 'services': ['jellyfin']}
        with mock.patch('gateway_tools.lan_ports', return_value={'portal': 8442, 'jellyfin': 8096}):
            self.assertEqual(
                finish_states.home_links(config, report),
                {'jellyfin': 'https://192.168.1.20:8096/', 'portal': 'https://192.168.1.20:8442/'},
            )
            # Not set up (yet), or at an address that is not on a home network: none.
            self.assertEqual(finish_states.home_links(config, {**report, 'status': 'needs_setup'}), {})
            self.assertEqual(finish_states.home_links(config, {**report, 'portal': 'https://8.8.8.8:8442/'}), {})
            self.assertEqual(finish_states.home_links(config, {}), {})

    def test_only_this_servers_own_addresses_are_opened(self):
        # Without this server's Tailscale address nothing is opened, so nothing is "checked".
        with (
            mock.patch('gateway_tools.tailscale_status', return_value={}),
            mock.patch('gateway_tools.https_answers', side_effect=AssertionError('opened')),
        ):
            self.assertEqual(finish_states.remote_answers({'jellyfin': 'https://neko.example.ts.net:8443/'}), {})
        with (
            mock.patch('gateway_tools.tailscale_status', return_value={}),
            mock.patch('gateway_tools.tailscale_address', return_value='100.64.0.7'),
            mock.patch('gateway_tools.https_answers', return_value=True) as opened,
        ):
            found = finish_states.remote_answers({'jellyfin': 'https://neko.example.ts.net:8443/'})
        self.assertEqual(found, {'jellyfin': True})
        opened.assert_called_once_with('neko.example.ts.net', 8443, '100.64.0.7', timeout=finish_states.REACH_SECONDS)
        # Without the home gateway's certificate the home addresses are not opened either.
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(finish_states.home_answers({'data_mount': folder}, {'jellyfin': 'https://x/'}), {})


class SigninTests(unittest.TestCase):
    """Signing in, each part as far as it was checked: the account, the saved login tried
    against the app, and this PC's Firefox in this run or only in an earlier one."""

    def test_the_account_is_what_the_accounts_step_recorded(self):
        cases = {
            'verified': (DONE, 'account_made'),
            'needs_setup': (NOT_TESTED, 'account_not_confirmed'),
            'started': (WAITING, 'account_step_not_finished'),
            None: (NOT_TESTED, 'no_login_kept'),
        }
        for state, expected in cases.items():
            found = finish_states.account({'logins': {'jellyfin': state}}, 'jellyfin')
            self.assertEqual(expected, (found['state'], found['reason']), state)

    def test_the_browser_is_signed_in_now_only_when_this_run_saw_it(self):
        report = {
            'apps': {
                'jellyfin': 'signed_in',
                'navidrome': 'signed_in',
                'sonarr': 'not_signed_in',
                'seerr': 'not_signed_in',
            },
            'reasons': {'sonarr': 'Firefox is open', 'seerr': 'no page'},
            'checked_now': ['jellyfin'],
        }
        expected = {
            'jellyfin': (DONE, 'browser_signed_in_now'),
            'navidrome': (NOT_TESTED, 'browser_signed_in_earlier'),
            'sonarr': (WAITING, 'browser_waits_for_firefox_closed'),
            'seerr': (NOT_TESTED, 'browser_not_signed_in'),
            'immich': (NOT_TESTED, 'browser_not_tried_here'),
        }
        for app, states in expected.items():
            found = finish_states.browser({'browser': report}, app)
            self.assertEqual(states, (found['state'], found['reason']), app)

    def test_firefox_open_is_read_by_its_code_and_an_old_reports_words(self):
        """The report's reason_codes say Firefox was open, whatever the reason's words; a
        report an earlier release wrote has only the words, frozen in OLD_FIREFOX_OPEN."""
        coded = {
            'apps': {'sonarr': 'not_signed_in', 'seerr': 'not_signed_in'},
            'reasons': {'sonarr': 'Reworded words', 'seerr': 'Firefox is open'},
            'reason_codes': {'sonarr': 'firefox_open'},
        }
        old = {'apps': {'sonarr': 'not_signed_in'}, 'reasons': {'sonarr': 'Firefox is open'}}
        for report, app, reason in (
            (coded, 'sonarr', 'browser_waits_for_firefox_closed'),
            (coded, 'seerr', 'browser_not_signed_in'),  # a code is there: the words are not read
            (old, 'sonarr', 'browser_waits_for_firefox_closed'),
            ({**old, 'reason_codes': ['bad']}, 'sonarr', 'browser_waits_for_firefox_closed'),
        ):
            self.assertEqual(finish_states.browser({'browser': report}, app)['reason'], reason, app)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'reports').mkdir()
            (Path(folder) / 'reports' / 'browser-signin.json').write_text(json.dumps(coded))
            read = finish_states.browser_report(Path(folder))
        self.assertEqual(
            finish_states.browser({'browser': read}, 'sonarr')['reason'], 'browser_waits_for_firefox_closed'
        )

    def test_a_report_from_before_this_run_says_nothing_was_seen_now(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / 'reports').mkdir()
            saved = {'apps': {'jellyfin': 'signed_in'}, 'checked': ['jellyfin'], 'at': 1000.0}
            (data / 'reports/browser-signin.json').write_text(json.dumps(saved))
            self.assertEqual(finish_states.browser_report(data, since=900.0)['checked_now'], ['jellyfin'])
            self.assertEqual(finish_states.browser_report(data, since=1100.0)['checked_now'], [])
            self.assertEqual(finish_states.browser_report(data)['checked_now'], [])  # when the run began is not known
            # An older report says nothing of what it checked.
            (data / 'reports/browser-signin.json').write_text(json.dumps({'apps': {'jellyfin': 'signed_in'}}))
            self.assertEqual(finish_states.browser_report(data, since=0)['checked_now'], [])


class OneListOfOptionalStepsTests(unittest.TestCase):
    def test_the_window_and_the_terminal_agree_on_what_a_finished_server_waits_for(self):
        """A failed optional step (wizard.OPTIONAL) is optional in the terminal and the window
        alike; every other failed step needs you in both."""
        import wizard

        for step in ('tv', 'notifications', 'heartbeat', 'assistant', 'media'):
            attention, pending = finish_states.step_items({'plan': [step], 'steps': {step: 'failed'}})
            self.assertEqual(bool(pending), step in wizard.OPTIONAL, step)
            self.assertEqual(bool(attention), step not in wizard.OPTIONAL, step)
        self.assertEqual(wizard.OPTIONAL, {'assistant'})


class NewestWordTests(unittest.TestCase):
    """A test answered twice, once in the acceptance checklist and once on this page: the
    newer answer counts, so a restore that worked once and then failed is never shown as
    fine. When it is not known which came first, the failure counts."""

    def test_a_newer_failed_restore_beats_an_older_passed_one(self):
        older_pass = facts(
            witnessed={'app_restore': 'pass'},
            person={'app_restore': NOT_WORKING},
            said_at={'checklist': {'app_restore': 100.0}, 'person': {'app_restore': 200.0}},
        )
        result = finish_states.summary(older_pass)
        self.assertEqual({r['id']: r['state'] for r in result['restores']}['app_restore'], FAILED)
        self.assertEqual(result['server']['restore']['state'], FAILED)
        # The other way round: a restore that failed and then worked is done.
        newer_pass = facts(
            witnessed={'app_restore': 'pass'},
            person={'app_restore': NOT_WORKING},
            said_at={'checklist': {'app_restore': 300.0}, 'person': {'app_restore': 200.0}},
        )
        self.assertEqual(
            {r['id']: r['state'] for r in finish_states.summary(newer_pass)['restores']}['app_restore'], DONE
        )
        # Without times the failure counts.
        unknown = facts(witnessed={'app_restore': 'pass'}, person={'app_restore': NOT_WORKING})
        self.assertEqual(
            {r['id']: r['state'] for r in finish_states.summary(unknown)['restores']}['app_restore'], FAILED
        )

    def test_a_newer_failure_in_the_checklist_beats_an_older_yes_on_this_page(self):
        result = finish_states.summary(
            facts(
                person={'play_video': SEEN},
                witnessed={'media_workflow': 'fail'},
                said_at={'person': {'play_video': 100.0}, 'checklist': {'media_workflow': 200.0}},
            )
        )
        self.assertEqual(states_of(result, 'jellyfin')['tried'], FAILED)

    def test_the_times_are_read_from_both_records(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            config = {**json.loads(json.dumps(TEMPLATE)), 'data_mount': str(data)}
            (data / 'reports' / 'acceptance').mkdir(parents=True)
            (data / 'reports' / 'acceptance' / 'latest.json').write_text(
                json.dumps(
                    {
                        'manual': [
                            {'id': 'app_restore', 'status': 'pass', 'evidence': 'user_reported', 'confirmed_at': 100.0}
                        ]
                    }
                )
            )
            finish_states.record_test(config, 'app_restore', NOT_WORKING, now=200.0)
            read = {
                'containers': lambda config, apps: {},
                'logins': lambda config, apps: {},
                'answers': lambda config, apps: {},
                'reach': lambda config, apps: {},
            }
            found = finish_states.collect(config, PLAN, read)
            self.assertEqual(found['said_at'], {'checklist': {'app_restore': 100.0}, 'person': {'app_restore': 200.0}})
            found.update(steps={'app_backup': 'success'}, off=[])
            restores = {r['id']: r['state'] for r in finish_states.summary(found)['restores']}
            self.assertEqual(restores['app_restore'], FAILED)


class OptionalDriveTests(unittest.TestCase):
    """The USB backup drive is optional: a server without one yet is listed once, as an
    optional extra, and is ready; the weekly copy's backup row does not list it again as
    something needed."""

    def test_no_usb_drive_yet_is_one_optional_extra_and_the_server_is_ready(self):
        result = finish_states.summary(facts(steps={'photo_backup': 'needs_setup'}, later=['photo_backup']))
        self.assertEqual((result['outcome'], result['optional_left']), (READY, 1))
        self.assertEqual([item['id'] for item in result['pending']], ['step:photo_backup'])
        # The backup itself is still shown as waiting for its drive.
        self.assertEqual({b['id']: b['state'] for b in result['backups']}['external'], WAITING)

    def test_the_terminal_counts_it_once_too(self):
        import wizard

        result = finish_states.summary(facts(steps={'photo_backup': 'needs_setup'}, later=['photo_backup']))
        left = {'plan': ['photo_backup'], 'broken': [], 'waiting': [], 'blocked': [], 'optional': ['photo_backup']}
        self.assertEqual(wizard.judge(left, True, result), {'outcome': 'ready', 'optional': 1})

    def test_a_backup_step_that_failed_is_listed_once(self):
        result = finish_states.summary(facts(steps={'app_backup': 'failed'}))
        self.assertEqual([item['id'] for item in result['attention']], ['step:app_backup'])


class RestoreOfferedTests(unittest.TestCase):
    """A restore test is offered only for what this server keeps: no Nextcloud restore
    test where Nextcloud is switched off, though the USB copy is set up."""

    def test_no_nextcloud_restore_test_without_nextcloud(self):
        apps = [a for a in facts()['apps'] if a['id'] != 'nextcloud']
        result = finish_states.summary(facts(apps=apps))
        self.assertNotIn('cloud_restore', {r['id'] for r in result['restores']})
        self.assertNotIn('cloud_restore', {t['id'] for t in result['tests']})
        # The USB copy's other restores are still offered.
        self.assertIn('app_restore', {r['id'] for r in result['restores']})
        with_nextcloud = finish_states.summary(facts())
        self.assertIn('cloud_restore', {r['id'] for r in with_nextcloud['restores']})


class CouldNotAskTests(unittest.TestCase):
    """A check that could not be made is never a passed one: Docker not answering at the
    end of setup leaves the server not ready, and an app that does not answer at its
    address still needs attention."""

    def test_docker_silent_and_jellyfin_unreachable_is_not_ready(self):
        result = finish_states.summary(facts(containers=None, answers={'jellyfin': False}))
        self.assertEqual((result['outcome'], result['ready']), (ATTENTION, False))
        self.assertIn('address:jellyfin', {item['id'] for item in result['attention']})

    def test_docker_silent_alone_leaves_the_server_not_ready_yet(self):
        result = finish_states.summary(facts(containers=None))
        self.assertEqual(result['outcome'], PENDING)
        waiting = {item['id']: item for item in result['pending']}
        self.assertEqual(waiting['installed:jellyfin']['action'], {'do': 'check_again'})
        self.assertEqual(states_of(result, 'jellyfin')['address'], DONE)
        # The finishing page says what to do about it, in words.
        import finish_page

        shown = finish_page.item_shown(waiting['installed:jellyfin'], {'jellyfin': 'Jellyfin'})
        self.assertIn('run setup again', shown['todo'])

    def test_docker_timing_out_is_not_asked(self):
        """Docker that times out marks every app unknown: that is no answer, not a fault."""
        with mock.patch('status_checks.container_records', return_value=(None, [])):
            self.assertIsNone(finish_states.container_states({**TEMPLATE, 'nextcloud': {'enabled': False}}))


if __name__ == '__main__':
    unittest.main()
