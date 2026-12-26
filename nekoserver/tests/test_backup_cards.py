"""Backup cards, the setup side: the switch on setup's first page, what it tells
the runtime's jobs and the dashboard, and that a server set up before is left exactly as
it was until the switch is turned on."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import pwd
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import explanations  # noqa: E402
import native_runtime  # noqa: E402
import neko_common  # noqa: E402
from modules import backup_cards, dashboard  # noqa: E402

SSD_UUID = '1a2b3c4d-0001-4000-8000-00000000aaaa'
HDD_UUID = '1a2b3c4d-0002-4000-8000-00000000bbbb'


def settings_0513():
    """A settings file from before backup cards: the shipped one with drives chosen, Immich
    and Nextcloud on, and no word about backup cards."""
    cfg = json.loads((ROOT / 'config.json').read_text())
    cfg['storage'] = {
        'data_ssd': {'uuid': SSD_UUID, 'fstype': 'ext4'},
        'media_hdd': {'uuid': HDD_UUID, 'fstype': 'ext4'},
    }
    cfg['photos']['deploy_immich'] = True
    cfg['nextcloud']['enabled'] = True
    cfg.pop('cards', None)
    return cfg


def switched_on(cfg):
    cfg = json.loads(json.dumps(cfg))
    explanations.set_extra(cfg, explanations.EXTRA_BY_ID['backup_cards'], True)
    return cfg


class SwitchTests(unittest.TestCase):
    def test_the_switch_is_on_the_first_page_under_storage_and_off_until_chosen(self):
        extra = explanations.EXTRA_BY_ID['backup_cards']
        self.assertEqual(dict(explanations.PARTS)[extra['part']], 'Storage')
        self.assertTrue(extra['explanation'].startswith('Copy your photos and documents onto SD cards or USB sticks'))
        for exists in (True, False):  # a server set up before, and a new one
            with mock.patch.object(neko_common, 'server_exists', return_value=exists):
                self.assertIs(explanations.states({})['backup_cards'], False)
                self.assertIs(neko_common.cards_enabled({}), False)
        cfg = switched_on({})
        self.assertEqual(cfg, {'cards': {'enabled': True}})
        with mock.patch.object(neko_common, 'server_exists', return_value=True):
            self.assertIs(neko_common.cards_enabled(cfg), True)
            self.assertIn('Backup cards', [line for _, lines in explanations.review(cfg) for line in lines])
            # The same by the extra's own title, whatever its words.
            self.assertIn(extra['title'], [line for _, lines in explanations.review(cfg) for line in lines])

    def test_a_saved_switch_is_a_setting_setup_knows(self):
        from config_checks import unknown_settings

        template = json.loads((ROOT / 'config.json').read_text())
        self.assertEqual(unknown_settings(switched_on(settings_0513()), template), [])


class UpgradeTests(unittest.TestCase):
    """Settings from before backup cards: nothing NekoServer writes for its jobs or the dashboard
    changes until the switch is turned on."""

    def written(self, cfg):
        with mock.patch.object(neko_common, 'server_exists', return_value=True):
            guard = native_runtime.storage_config(cfg)
            collector = dashboard.collector_settings(cfg, 1800)
        return guard, collector

    def test_settings_from_0513_write_the_same_files_as_before(self):
        guard, collector = self.written(settings_0513())
        self.assertNotIn('cards', guard)
        self.assertNotIn('cards', collector)
        off = settings_0513()
        off['cards'] = {'enabled': False}
        self.assertEqual(self.written(off), (guard, collector))

    def test_switched_on_the_jobs_and_the_dashboard_are_told_what_to_copy(self):
        guard, collector = self.written(switched_on(settings_0513()))
        self.assertEqual(guard['cards'], {'enabled': True, 'immich': True, 'nextcloud': True})
        self.assertEqual(collector['cards'], guard['cards'])
        without_nextcloud = switched_on(settings_0513())
        without_nextcloud['nextcloud']['enabled'] = False
        self.assertIs(self.written(without_nextcloud)[0]['cards']['nextcloud'], False)


class Ctx:
    def __init__(self, config, apply=False):
        self.config, self.apply, self.said = config, apply, []

    def log(self, line):
        self.said.append(line)


class ScheduleTests(unittest.TestCase):
    """The nightly run: an hour after the other nightly jobs, the job's own service (which
    the dashboard's "Write to the card now" starts too), nothing while switched off."""

    def test_the_cards_go_an_hour_after_the_last_nightly_job(self):
        cfg = switched_on(settings_0513())
        times = neko_common.job_times(cfg)
        self.assertEqual(cfg['backup_times']['daily'], '04:15')
        self.assertEqual((times['host'], times['cards']), ('05:15', '06:15'))
        units = backup_cards.definitions(cfg, '/rt/nekoserver-runtime', '/etc/nekoserver-backups/storage.json')
        self.assertEqual(set(units), {'nekoserver-cards.service', 'nekoserver-cards.timer'})
        self.assertIn('OnCalendar=*-*-* 06:15:00 ', units['nekoserver-cards.timer'])
        self.assertIn(
            'ExecStart=/rt/nekoserver-runtime cards --config /etc/nekoserver-backups/storage.json',
            units['nekoserver-cards.service'],
        )
        # An older settings file where each job has its own time: after this PC's settings.
        old = switched_on(settings_0513())
        del old['backup_times']
        old['host_backup']['time'] = '23:30'
        self.assertEqual(neko_common.job_times(old)['cards'], '00:30')

    def test_switched_off_nothing_is_written_and_an_old_schedule_is_retired(self):
        ctx = Ctx(settings_0513(), apply=True)
        with mock.patch('os.geteuid', return_value=0), mock.patch('modules._schedules.retire') as retire:
            backup_cards.run(ctx)
        retired = [p.name for p in retire.call_args[0][0]]
        self.assertEqual(retired, ['nekoserver-cards.timer', 'nekoserver-cards.service'])
        self.assertIn('Backup cards: off', ctx.said[0])
        dry = Ctx(switched_on(settings_0513()))
        backup_cards.run(dry)
        self.assertIn('every night at 06:15', dry.said[0])

    def test_a_server_from_0513_gets_the_step_which_does_nothing_until_switched_on(self):
        from config_checks import merge_profiles

        template = json.loads((ROOT / 'config.json').read_text())
        old = settings_0513()
        old['profiles']['full'].remove('backup_cards')  # the profile as saved before backup cards
        old['profile_steps_known'] = {'full': list(old['profiles']['full'])}
        lines, _ = merge_profiles(old, template)
        self.assertTrue(any('backup_cards' in line for line in lines), lines)
        self.assertIn('backup_cards', old['profiles']['full'])
        with mock.patch.object(neko_common, 'server_exists', return_value=True):
            self.assertIs(neko_common.cards_enabled(old), False)


class ControlUnitTests(unittest.TestCase):
    """The control service enrols the cards: with the switch on it may write the set's
    folder and the places a card is mounted, and has the restore tool beside it."""

    def test_the_control_service_is_as_before_until_the_switch_is_on(self):
        code = Path('/usr/local/lib/nekoserver-dashboard/v' + neko_common.VERSION)
        before = dashboard.control_units(code, False, True, '/srv/nekoserver')[dashboard.CONTROL]
        self.assertNotIn('/media', before)
        on = dashboard.control_units(code, False, True, '/srv/nekoserver', cards=True)[dashboard.CONTROL]
        self.assertIn(' -/srv/nekoserver/cards -/media -/run/media -/mnt\n', on)
        self.assertEqual(on.replace(' -/srv/nekoserver/cards -/media -/run/media -/mnt', ''), before)


HARNESS = ROOT / 'tests' / 'dashboard_harness.mjs'
NODE = shutil.which('node')


def page(*calls):
    done = subprocess.run(
        [NODE, str(HARNESS), json.dumps(calls)], capture_output=True, text=True, timeout=60, check=True
    )
    return json.loads(done.stdout)


def a_set(now):
    return {
        'format': 'neko-cards-v1',
        'updated_at': now,
        'set_name': 'NekoServer cards',
        'cards': [
            {'number': 1, 'state': 'in_use', 'plugged': False, 'files': 1200, 'full': True},
            {'number': 2, 'state': 'in_use', 'plugged': True, 'files': 34, 'full': False},
        ],
        'files_on_cards': 1234,
        'files_waiting': 1,
        'last_write_at': now - 2 * 86400,
        'full_card': None,
        'next_number': 3,
    }


@unittest.skipUnless(NODE, 'node is not installed')
class PageTests(unittest.TestCase):
    def test_the_page_says_which_card_is_in_and_what_waits(self):
        now = time.time()
        full = {**a_set(now), 'full_card': 2, 'cards': [{'number': 2, 'plugged': False, 'files': 3, 'full': True}]}
        said = page(
            ('cardsSummary', a_set(now)),
            ('cardsSummary', full),
            ('cardsSummary', {}),
            ('cardLine', a_set(now)['cards'][0]),
            ('cardsOn', {'cards': {'enabled': True}}),
            ('cardsOn', {}),
        )
        self.assertEqual(said[0][0], 'Card 2 is plugged in.')
        self.assertEqual(said[0][1], '1234 files are on the cards.')
        self.assertEqual(said[0][2], '1 file is waiting for a card.')
        self.assertTrue(said[0][3].startswith('A card was last written to '))
        self.assertEqual(said[1][0], 'None of your backup cards is plugged in. You have 1 card.')
        self.assertEqual(said[1][-1], 'Card 2 is full. Plug in a new card: it becomes card 3.')
        self.assertTrue(said[2][0].startswith('No backup card is set up yet.'))
        self.assertEqual(said[3], 'Card 1 · not plugged in · 1200 files · full')
        self.assertEqual(said[4:], [True, False])

    def test_no_drive_ready_is_said_with_why_one_plugged_in_may_not_be_listed(self):
        # The list holds only drives the server has opened, never its own drives (cards/page.rs
        # list): the empty list says so, and a drive that is listed but refused says why.
        refused = {'mount': '/media/x', 'label': 'PHOTOS', 'size': 64e9, 'why': 'This card already holds files.'}
        none, one = page(
            ('cardsTakeBack', {'drives': [], 'answer': {'ok': True}}),
            ('cardsTakeBack', {'drives': [refused], 'answer': {'ok': True}}),
        )
        self.assertIn('No SD card or USB stick is ready for backup.', none['before'])
        self.assertIn('once your server has opened it', none['before'])
        self.assertIn('such as the USB backup drive, are never listed', none['before'])
        self.assertIn('This card already holds files.', one['before'])
        self.assertNotIn('ready for backup', one['before'])

    def test_a_task_is_said_in_a_line_while_it_runs_and_after(self):
        said = page(
            ('cardsTaskLine', a_task('check', True, 1, 4)),
            ('cardsTaskLine', a_task('check', True)),
            ('cardsTaskLine', a_task('take_back', True, 10, 52)),
            ('cardsTaskLine', a_task('check', False, 4, 4, True, 'Card 2 is checked. All 4 copies are fine.')),
            ('cardsTaskLine', a_task('take_back', False, 3, 52, False, '')),
            ('cardsTaskLine', None),
            ('cardsTaskLine', {'kind': 'format', 'running': True}),
        )
        self.assertEqual(said[0], {'line': 'Checking card 2: 1 of 4 files…', 'running': True, 'failed': False})
        self.assertEqual(said[1]['line'], 'Checking card 2…')
        self.assertEqual(said[2]['line'], 'Reading the cards so your server can use them again: 10 of 52 files…')
        self.assertEqual(
            said[3], {'line': 'Card 2 is checked. All 4 copies are fine.', 'running': False, 'failed': False}
        )
        self.assertEqual(
            said[4], {'line': 'Reading the cards stopped before it finished.', 'running': False, 'failed': True}
        )
        self.assertEqual(said[5:], [None, None])

    def test_a_card_of_the_set_can_be_checked_and_one_of_an_older_set_taken_back(self):
        unsaid = {k: v for k, v in OLDER_CARDS[1].items() if k != 'why'}
        said = page(('driveOffer', OUR_CARD), ('driveOffer', OLDER_CARDS[1]), ('driveOffer', unsaid))
        self.assertEqual(said[0]['check'], 2)
        self.assertIsNone(said[0]['action'])
        self.assertEqual(said[1]['older'], 2)
        self.assertIsNone(said[1]['action'])
        self.assertEqual(said[1]['said'], 'This card belongs to another backup set.')  # the server's words
        self.assertTrue(said[2]['said'].startswith('Card 2 of your earlier backup cards, made on '), said[2])
        self.assertIn('2023', said[2]['said'])  # the set's year: 1700000000 is November 2023

    def test_each_drive_is_offered_only_as_the_server_judged_it(self):
        empty = {'label': 'CARD', 'size': 64e9, 'fstype': 'exfat', 'usable': True}
        theirs = {'label': 'OLD', 'fstype': 'ext4', 'usable': False, 'why': 'This card belongs to another backup set.'}
        ours = {'label': 'C1', 'fstype': 'ext4', 'card': 1}
        said = page(('driveOffer', empty), ('driveOffer', theirs), ('driveOffer', ours))
        # driveOffer(d, next) with next missing: the harness passes one argument.
        self.assertIn('Use as backup card', said[0]['action'])
        self.assertIsNotNone(said[0]['action'], 'an empty drive is offered as a card')
        self.assertEqual(
            said[1], {'name': 'OLD · ext4', 'said': 'This card belongs to another backup set.', 'action': None}
        )
        self.assertEqual(said[2]['said'], 'This is backup card 1.')

    def test_a_card_s_state_is_said_in_plain_words(self):
        def line(state):
            return {'number': 3, 'plugged': False, 'files': 5, 'state': state}

        said = page(*[('cardLine', line(s)) for s in ('identity_conflict', 'unavailable', 'retired', 'lost')])
        self.assertNotIn('identity conflict', said[0])
        self.assertIn('another card has the same name', said[0])
        self.assertIn('can’t be read right now', said[1])
        self.assertIn('no longer written to', said[2])
        self.assertIn('marked as lost', said[3])

    def test_use_these_cards_again_names_the_set_and_the_cards_shown(self):
        # The server takes back only the set and the cards the page showed (cards/tasks.rs
        # not_as_shown): the request names them.
        [answer] = page(('cardsTakeBack', {'drives': OLDER_CARDS, 'answer': {'ok': True, 'message': 'Started.'}}))
        self.assertIn('Your server made these cards before it was set up again.', answer['before'])
        self.assertEqual(answer['title'], 'Use these cards again?')
        self.assertIn('cards 1 and 2', answer['dialog'])
        self.assertEqual(answer['sent'], [{'set': 'set-from-before', 'numbers': [1, 2]}])

    def test_use_these_cards_again_pressed_twice_sends_once(self):
        [answer] = page(
            ('cardsTakeBack', {'drives': OLDER_CARDS, 'answer': {'ok': True, 'message': 'Started.'}, 'twice': True})
        )
        self.assertEqual(len(answer['sent']), 1)

    def test_other_cards_plugged_in_since_are_refused_in_the_servers_words_and_looked_at_again(self):
        refused = (
            'The cards plugged in now are not the ones this page showed. Look at the list again, '
            'then press Use these cards again.'
        )
        only_one = OLDER_CARDS[:1]
        [answer] = page(
            (
                'cardsTakeBack',
                {'drives': OLDER_CARDS, 'answer': {'ok': False, 'error': 'E21', 'message': refused}, 'after': only_one},
            )
        )
        self.assertIn(refused, answer['said'])
        self.assertNotIn('OLD2', answer['after'])  # the list shows what is plugged in now

    def test_cards_of_two_older_sets_are_not_offered_together(self):
        other = {**OLDER_CARDS[1], 'older_set': {**OLDER_CARDS[1]['older_set'], 'set': 'another-set'}}
        [answer] = page(('cardsTakeBack', {'drives': [OLDER_CARDS[0], other], 'answer': {'ok': True}}))
        self.assertFalse(answer['offered'])
        self.assertIn('two different groups of backup cards', answer['before'])

    def test_an_unlock_that_ran_out_while_a_dialog_was_open_asks_the_pin_and_sends_again(self):
        # Use this as card N, and a fan dialog: E43 opens Unlock changes, never a bare code.
        enrol, rename = page(('unlockRanOut', 'enrol'), ('unlockRanOut', 'rename'))
        self.assertEqual(enrol['asked'], 'Enter your dashboard PIN')
        self.assertEqual(
            enrol['sent'][:3], ['/api/control/cards-enrol', '/api/control/unlock', '/api/control/cards-enrol']
        )
        self.assertEqual(rename['asked'], 'Enter your dashboard PIN')
        self.assertEqual(rename['sent'], ['/api/control/fan-name', '/api/control/unlock', '/api/control/fan-name'])


RUNTIME = ROOT / 'runtime/bin/nekoserver-runtime'
BROWSER = ROOT / 'tests' / 'dashboard_browser.mjs'


def playwright_works():
    if not NODE or not RUNTIME.is_file() or os.geteuid() == 0:
        return False
    probe = "require('playwright').chromium.launch().then(b => b.close())"
    try:
        return subprocess.run([NODE, '-e', probe], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


OUR_CARD = {'mount': '/run/media/amy/C2', 'label': 'C2', 'size': 64e9, 'fstype': 'exfat', 'card': 2, 'usable': False}
OLDER_CARDS = [
    {
        'mount': f'/run/media/amy/OLD{n}',
        'label': f'OLD{n}',
        'size': 32e9,
        'fstype': 'exfat',
        'usable': False,
        'why': 'This card belongs to another backup set.',
        'older_set': {'made': 1700000000, 'number': n, 'set': 'set-from-before'},
    }
    for n in (1, 2)
]


def a_task(kind, running, done=0, total=0, ok=True, message=''):
    card = 2 if kind == 'check' else None
    return {'kind': kind, 'card': card, 'running': running, 'done': done, 'total': total, 'ok': ok, 'message': message}


class StandInControl(socketserver.StreamRequestHandler):
    """The control service as the page sees it: signed in, one empty card plugged in.
    For a check or a take-back: `drives` (None: that empty card), `plan` (the tasks
    cards-list hands out, one per look, the last one kept), `after_start` (the plan a
    start sets), `start` (the answer to a start; None: started)."""

    asked = []
    drives = None
    plan = []
    after_start = []
    task = None
    start = None
    fail_look = None  # which look after a start fails (as when Wi-Fi drops for a moment)
    gone = False  # a refused start: the card was taken out before the press
    looks = 0

    STARTED = {
        'cards_check': 'Checking card 2. Leave it in until the check has finished.',
        'cards_take_back': 'Reading the cards so you can use them again…',
    }
    PLUGGED = [
        {'mount': '/run/media/amy/CARD', 'label': 'CARD', 'size': 64e9, 'fstype': 'exfat', 'usable': True},
        {
            'mount': '/media/amy/WIN',
            'label': 'WIN',
            'size': 32e9,
            'fstype': 'ntfs',
            'usable': False,
            'why': 'This card is formatted as ntfs. Backup cards must be ext4 or exFAT.',
        },
    ]

    def handle(self):
        request = json.loads(self.rfile.readline())
        StandInControl.asked.append(request)
        op = request.get('op')
        if op == 'status':
            access = {'local': True, 'pin_set': True, 'unlocked': True, 'signed_in': True}
            answer = {'ok': True, 'format': 'neko-control-v1', 'fans': {}, 'lights': {}, 'access': access}
            answer['apps'] = {'available': True, 'actions': []}
        elif op == 'cards_list':
            answer = self.cards_list()
        elif op in self.STARTED:
            answer = self.started(op)
        elif op == 'cards_enrol' and request.get('acknowledged') is True:
            answer = {'ok': True, 'number': 2, 'message': 'Card 2 is ready. Write “2” on it.'}
        else:
            answer = {'ok': False, 'error': 'E42', 'message': 'Tick that you understand first.'}
        self.wfile.write((json.dumps(answer) + '\n').encode())

    @staticmethod
    def cards_list():
        drives = StandInControl.PLUGGED if StandInControl.drives is None else StandInControl.drives
        shown = a_set(time.time())
        if drives is OLDER_CARDS:
            shown = {**shown, 'cards': [], 'files_on_cards': 0, 'next_number': 1}
        StandInControl.looks += 1
        if StandInControl.looks == StandInControl.fail_look:
            return {'ok': False, 'error': 'E01'}
        if len(StandInControl.plan) > 1:
            StandInControl.task = StandInControl.plan.pop(0)
        elif StandInControl.plan:
            StandInControl.task = StandInControl.plan[0]
        return {'ok': True, 'set': shown, 'drives': drives, 'next_number': 2, 'task': StandInControl.task}

    @staticmethod
    def started(op):
        if StandInControl.start:
            if StandInControl.gone:
                StandInControl.drives = None
            return StandInControl.start
        StandInControl.plan, StandInControl.looks = list(StandInControl.after_start), 0
        return {'ok': True, 'message': StandInControl.STARTED[op]}


@unittest.skipUnless(playwright_works(), 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class PageInBrowserTests(unittest.TestCase):
    """The page in Chromium, served by the runtime's own web server, with a stand-in for
    the control service behind it."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        here = Path(cls.folder.name)
        now = time.time()
        snapshot = {
            'format': 'neko-dashboard-v1',
            'generated_at': now,
            'late_after': 630,
            'version': 'x',
            'acceptance': {'status': 'complete'},
            'applications': [],
            'storage': [],
            'backups': [
                {
                    'id': 'cards',
                    'name': 'Backup cards',
                    'status': 'pass',
                    'last_success': now - 2 * 86400,
                    'timer': {'installed': True, 'active': True},
                    'unit': 'nekoserver-cards.service',
                }
            ],
            'integrity': [],
            'alerts': [],
            'startup': [],
            'cards': {'enabled': True, 'set': a_set(now)},
        }
        (here / 'status.json').write_text(json.dumps(snapshot))
        cls.control = socketserver.ThreadingUnixStreamServer(str(here / 'control.sock'), StandInControl)
        threading.Thread(target=cls.control.serve_forever, daemon=True).start()
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        command = [str(RUNTIME), 'serve', '--assets', str(ROOT / 'dashboard'), '--status', str(here / 'status.json')]
        command += ['--port', str(port), '--control', str(here / 'control.sock')]
        cls.server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.address = f'http://127.0.0.1:{port}/'
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.control.shutdown()
        cls.folder.cleanup()

    def test_the_backups_page_shows_the_set_with_the_cards_job(self):
        done = subprocess.run(
            [NODE, str(BROWSER), self.address, json.dumps([('pageText', {'route': 'backups', 'id': 'backups'})])],
            capture_output=True,
            text=True,
            timeout=180,
            check=True,
        )
        shown = json.loads(done.stdout)[0]
        self.assertIn('Backup cards', shown)
        self.assertIn('Card 2 is plugged in.', shown)
        self.assertIn('1234 files are on the cards.', shown)
        self.assertIn('1 file is waiting for a card.', shown)
        self.assertIn('Write to the card now', shown)
        done = subprocess.run(
            [NODE, str(BROWSER), self.address, json.dumps([('pageKeys', {'route': 'backups', 'id': 'backups'})])],
            capture_output=True,
            text=True,
            timeout=180,
            check=True,
        )
        self.assertIn('backup-cards-write', json.loads(done.stdout)[0])

    def test_a_card_is_found_and_enrolled_through_the_page(self):
        for width in (1280, 390):
            StandInControl.asked.clear()
            done = subprocess.run(
                [NODE, str(BROWSER), self.address, json.dumps([('cardsPage', {'width': width})])],
                capture_output=True,
                text=True,
                timeout=180,
                check=True,
            )
            seen = json.loads(done.stdout)[0]
            with self.subTest(width=width):
                self.assertTrue(seen['nav'])
                self.assertIn('Card 2 is plugged in.', seen['set'])
                self.assertIn('Write to the card now', seen['set'])
                self.assertIn('cards-write', seen['setKeys'])
                self.assertIn('Empty. It can become backup card 2.', seen['drives'][0])
                self.assertIn('formatted as ntfs', seen['drives'][1])
                self.assertEqual(seen['dialog'], 'Use this as backup card 2?')
                self.assertEqual(seen['toast'], 'Card 2 is ready. Write “2” on it.')
                enrol = [r for r in StandInControl.asked if r['op'] == 'cards_enrol']
                self.assertEqual(enrol[0]['mount'], '/run/media/amy/CARD')
                self.assertEqual((enrol[0]['number'], enrol[0]['acknowledged']), (2, True))
                self.assertLessEqual(seen['widths'][0], seen['widths'][1], 'no sideways scrolling')


@unittest.skipUnless(playwright_works(), 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class CardTasksInBrowserTests(unittest.TestCase):
    """ "Check this card" and "Use these cards again" in Chromium, in both themes, against
    the stand-in: each start, its progress lines, its result, a refusal and the PIN."""

    setUpClass = classmethod(PageInBrowserTests.setUpClass.__func__)
    tearDownClass = classmethod(PageInBrowserTests.tearDownClass.__func__)

    RUNNING_CHECK = [a_task('check', True, 1, 4), a_task('check', True, 3, 4)]
    CHECKED = 'Card 2 is checked. 3 copies fine, 1 damaged (u1/2024/IMG_1.jpg).'

    def setUp(self):
        StandInControl.asked.clear()
        StandInControl.drives, StandInControl.plan, StandInControl.after_start = None, [], []
        StandInControl.task, StandInControl.start, StandInControl.fail_look, StandInControl.gone = (
            None,
            None,
            None,
            False,
        )

    tearDown = setUp

    def run_task(self, **wanted):
        done = subprocess.run(
            [NODE, str(BROWSER), self.address, json.dumps([('cardsTask', wanted)])],
            capture_output=True,
            text=True,
            timeout=180,
            check=True,
        )
        return json.loads(done.stdout)[0]

    def test_a_card_of_the_set_is_checked_through_the_page(self):
        for look in ('neko', 'professional'):
            for width in (1280, 390):
                with self.subTest(look=look, width=width):
                    self.setUp()
                    StandInControl.drives = [OUR_CARD]
                    StandInControl.after_start = [*self.RUNNING_CHECK, a_task('check', False, 4, 4, True, self.CHECKED)]
                    seen = self.run_task(look=look, width=width, start='cards-check:2', go='dialog-go')
                    self.assertIn(['Check this card', True], seen['offered'])
                    self.assertIn(['Write to the card now', True], seen['offered'])
                    self.assertNotIn('Use these cards again', [b[0] for b in seen['offered']])
                    self.assertIn(['cards-check:2', True], seen['keys'])
                    self.assertIn(['cards-write', True], seen['keys'])
                    self.assertNotIn('cards-take-back', [key for key, _ in seen['keys']])
                    self.assertEqual(seen['dialog'][:2], ['BACKUP CARDS', 'Check card 2?'])
                    self.assertIn('Nothing on the card is changed or erased.', seen['dialog'][2])
                    self.assertEqual(seen['toast'], 'Checking card 2. Leave it in until the check has finished.')
                    self.assertEqual(seen['lines'][0], ['Checking card 2: 1 of 4 files…', False, True])
                    self.assertIn(['Checking card 2: 3 of 4 files…', False, True], seen['lines'])
                    self.assertEqual(seen['lines'][-1], [self.CHECKED, False, False])
                    check = [r for r in StandInControl.asked if r['op'] == 'cards_check']
                    self.assertEqual((check[0]['mount'], check[0]['number']), ('/run/media/amy/C2', 2))
                    self.assertEqual(seen['errors'], [])
                    self.assertLessEqual(seen['widths'][0], seen['widths'][1], 'no sideways scrolling')

    def test_cards_of_an_older_set_are_taken_back_through_the_page(self):
        for look in ('neko', 'professional'):
            with self.subTest(look=look):
                self.setUp()
                StandInControl.drives = OLDER_CARDS
                taken = 'Cards 1 and 2 are in use again. Your server knows the 52 files on them again.'
                StandInControl.after_start = [
                    a_task('take_back', True, 10, 52),
                    a_task('take_back', False, 52, 52, True, taken),
                ]
                seen = self.run_task(look=look, width=390, start='cards-take-back', go='dialog-go')
                self.assertIn(['Use these cards again', True], seen['offered'])
                self.assertNotIn('Check this card', [b[0] for b in seen['offered']])
                self.assertIn(['cards-take-back', True], seen['keys'])
                self.assertFalse([key for key, _ in seen['keys'] if key.startswith('cards-check:')])
                self.assertEqual(seen['dialog'][:2], ['BACKUP CARDS', 'Use these cards again?'])
                self.assertIn('cards 1 and 2', seen['dialog'][2])
                self.assertIn('Only do this with your own cards', seen['dialog'][3])
                self.assertEqual(seen['toast'], 'Reading the cards so you can use them again…')
                self.assertEqual(
                    seen['lines'][0],
                    ['Reading the cards so your server can use them again: 10 of 52 files…', False, True],
                )
                self.assertEqual(seen['lines'][-1], [taken, False, False])
                self.assertEqual([r['op'] for r in StandInControl.asked].count('cards_take_back'), 1)
                self.assertEqual(seen['errors'], [])
                self.assertLessEqual(seen['widths'][0], seen['widths'][1], 'no sideways scrolling')

    def test_a_check_that_ends_badly_says_so_as_a_failure(self):
        StandInControl.drives = [OUR_CARD]
        out = 'Card 2 was unplugged or stopped answering during the check. Nothing was changed. Plug it in again and press the button again.'
        StandInControl.after_start = [self.RUNNING_CHECK[0], a_task('check', False, 1, 4, False, out)]
        seen = self.run_task(look='neko', width=1280, start='cards-check:2', go='dialog-go')
        self.assertEqual(seen['lines'][-1], [out, True, False])

    def test_a_look_that_fails_mid_check_is_tried_again(self):
        # One failed look (Wi-Fi gone for a moment) must not stop the page looking and leave
        # "Checking card 2: 1 of 4 files…" with every button off.
        StandInControl.drives, StandInControl.fail_look = [OUR_CARD], 2
        StandInControl.after_start = [*self.RUNNING_CHECK, a_task('check', False, 4, 4, True, self.CHECKED)]
        seen = self.run_task(look='neko', width=1280, start='cards-check:2', go='dialog-go')
        self.assertEqual(seen['lines'][-1], [self.CHECKED, False, False])

    def test_a_refused_start_says_why_and_shows_no_progress(self):
        StandInControl.drives = [OUR_CARD]
        why = 'The nightly run is still running: try again when it has finished.'
        StandInControl.start = {'ok': False, 'error': 'E42', 'message': why}
        seen = self.run_task(look='professional', width=1280, start='cards-check:2', go='dialog-go')
        self.assertEqual(seen['toast'], 'E42 · ' + why)
        self.assertEqual((seen['asked'], seen['lines']), ([], []))

    def test_a_card_taken_out_before_the_press_is_gone_from_the_list_after(self):
        # The refusal says "look for cards again", so the page no longer offers the card that
        # was taken out.
        StandInControl.drives, StandInControl.gone = [OUR_CARD], True
        why = "This is not one of your server's backup cards, or it was unplugged. Look for cards again."
        StandInControl.start = {'ok': False, 'error': 'E42', 'message': why}
        seen = self.run_task(look='neko', width=390, start='cards-check:2', go='dialog-go')
        self.assertEqual(seen['toast'], 'E42 · ' + why)
        self.assertEqual(len(seen['after']), 2, seen['after'])
        self.assertFalse([a for a in seen['after'] if 'Check this card' in a], seen['after'])
        self.assertNotIn('cards-check:2', seen['afterKeys'])

    def test_the_pin_is_asked_for_when_this_device_is_not_signed_in(self):
        StandInControl.drives = OLDER_CARDS
        StandInControl.start = {'ok': False, 'error': 'E43', 'message': 'Enter your PIN to change this'}
        seen = self.run_task(look='neko', width=1280, start='cards-take-back', go='dialog-go')
        self.assertEqual(seen['asked'], ['BACKUP CARDS', 'Enter your dashboard PIN'])
        self.assertEqual(seen['lines'], [])

    def test_while_a_task_runs_nothing_else_can_be_started(self):
        for drives, start, key in (
            ([OUR_CARD], 'Check this card', 'cards-check:2'),
            (OLDER_CARDS, 'Use these cards again', 'cards-take-back'),
        ):
            with self.subTest(start=start):
                StandInControl.drives, StandInControl.plan = drives, [self.RUNNING_CHECK[0]]
                seen = self.run_task(look='neko', width=1280)
                self.assertIn([start, False], seen['offered'])
                self.assertIn(['Write to the card now', False], seen['offered'])
                self.assertIn(['Refresh card list', True], seen['offered'])
                self.assertIn([key, False], seen['keys'])
                self.assertIn(['cards-write', False], seen['keys'])
                self.assertIn(['cards-look', True], seen['keys'])


class RecoveryMenuTests(unittest.TestCase):
    """The recovery menu's "From backup cards": the card plugged in, read with the
    release's copy of the tool every card carries, into a new folder."""

    def setUp(self):
        import recovery_wizard
        import test_neko_restore

        self.wizard = recovery_wizard
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        card = test_neko_restore.Card(self.tmp / 'card')
        card.add('2001/beach.jpg', b'sand and sea')
        card.add('2002/cake.jpg', b'candles')
        self.mounts = self.tmp / 'mounts'
        self.mounts.write_text(f'/dev/sdb1 {self.tmp}/card exfat rw 0 0\n/dev/sda1 / ext4 rw 0 0\n')
        self.config = {
            'data_mount': str(self.tmp / 'ssd'),
            'media_mount': str(self.tmp / 'hdd'),
            'cards': {'enabled': True},
        }
        roots = mock.patch('neko_restore.CARD_ROOTS', (str(self.tmp) + '/',))
        roots.start()
        self.addCleanup(roots.stop)

    def run_tool(self, card, *args, capture=True):
        """The tool in this process (its card places are the test's folder)."""
        import neko_restore

        said = []
        status = neko_restore.main(['--card', str(card), *args], say=said.append)
        return status, '\n'.join(said)

    def test_it_is_offered_while_cards_are_on_and_restores_the_card_plugged_in(self):
        with mock.patch.object(neko_common, 'server_exists', return_value=True):
            self.assertIn('cards', dict(self.wizard.menu(self.config)))
            self.assertNotIn('cards', dict(self.wizard.menu({**self.config, 'cards': {'enabled': False}})))
        self.assertEqual(self.wizard.MENU[-1][1].split(':')[0], 'From backup cards')
        self.assertEqual(self.wizard.plugged_cards(self.mounts), [str(self.tmp / 'card')])
        target = self.tmp / 'restored'
        said = []
        answers = iter(['beach', 'yes'])
        with (
            mock.patch.object(self.wizard, 'card_tool', self.run_tool),
            mock.patch.object(self.wizard, 'restore_target', return_value=target),
            mock.patch.object(self.wizard, 'asked', side_effect=lambda *a, **k: next(answers) == 'yes'),
        ):
            self.wizard.restore_from_cards(self.config, lambda q='': next(answers), said.append, self.mounts)
        self.assertEqual((target / '2001/beach.jpg').read_bytes(), b'sand and sea')
        self.assertFalse((target / '2002/cake.jpg').exists(), 'only what was asked for')
        text = '\n'.join(said)
        self.assertIn('Example set - 001', text)
        self.assertIn(f'Done: the files are in {target}.', text)

    def test_the_restored_files_are_handed_to_the_desktop_user(self):
        """The tool runs as root into a folder only root may open, so the card restore gives
        it to your account as a photo restore does; otherwise "Done" is said over files the
        desktop user cannot open."""
        target = self.tmp / 'restored'
        said, given = [], []
        answers = iter(['', 'yes'])
        uid, gid = os.getuid(), os.getgid()
        with (
            mock.patch.object(self.wizard, 'card_tool', self.run_tool),
            mock.patch.object(self.wizard, 'restore_target', return_value=target),
            mock.patch.object(self.wizard, 'asked', side_effect=lambda *a, **k: next(answers) == 'yes'),
            mock.patch.object(self.wizard, 'owner', return_value=(uid, gid)),
            mock.patch.object(self.wizard, 'give_to', side_effect=lambda *a: given.append(a[:3])),
        ):
            self.wizard.restore_from_cards(self.config, lambda q='': next(answers), said.append, self.mounts)
        self.assertEqual(given, [(target, uid, gid)])
        name = pwd.getpwuid(uid).pw_name
        self.assertIn(f'The folder and its files now belong to {name}', '\n'.join(said))

    def test_no_card_plugged_in_says_how_to_connect_one(self):
        said = []
        self.wizard.restore_from_cards(self.config, lambda q='': '', said.append, self.tmp / 'none')
        self.assertTrue(said[0].startswith('No backup card is plugged in and open.'))
        self.assertIn('sudo mount -o ro', said[1])


if __name__ == '__main__':
    unittest.main()
