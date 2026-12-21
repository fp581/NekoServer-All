"""dashboard/app.js with its own words changed, as a rewording or a translation would
change them (skipped without Node): what the page does must not depend on what it says.
Each test runs the page once as it is and once with the words that used to decide
something replaced by made-up ones, and expects the same behaviour both times."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent / 'dashboard_harness.mjs'
ROOT = HARNESS.parents[1]
NODE = shutil.which('node')


def page(*calls, reword=None):
    """Answers of the page's own functions, one per (name, argument) call, with the page's
    quoted texts named in `reword` ({text: other text}) changed first."""
    result = subprocess.run(
        [NODE, str(HARNESS), json.dumps(calls), json.dumps(reword or {})],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(result.stdout)


def both(*calls, reword):
    """The answers of the page as it is, then of the page reworded."""
    return page(*calls), page(*calls, reword=reword)


@unittest.skipUnless(NODE, 'node is not installed')
class AddAppsTryAgainTests(unittest.TestCase):
    """A Try again after a reload starts with the tick its add was started with (A2)."""

    @staticmethod
    def item(state):
        return {
            'id': 'media_movies',
            'title': 'Movies and shows',
            'state': state,
            'way': 'add',
            'choice': {'label': 'Also find and download new ones', 'default': True},
        }

    @staticmethod
    def reading(choice):
        return {'add_apps': {'job': {'item': 'media_movies', 'choice': choice, 'status': 'stopped'}}}

    def test_the_tick_does_not_depend_on_the_button_words(self):
        calls = (
            ('addRetry', {'item': self.item('unfinished'), 's': self.reading(False)}),
            ('addRetry', {'item': self.item('unfinished'), 's': self.reading(True)}),
            ('addRetry', {'item': self.item('addable'), 's': self.reading(False)}),
        )
        for answers in both(*calls, reword={'Try again': 'Have another go'}):
            unticked, ticked, fresh = answers
            self.assertFalse(unticked['ticked'], 'a tick taken off stays off')
            self.assertEqual(unticked['sent'][0][1]['option'], False)
            self.assertTrue(ticked['ticked'])
            # A first Add after a reload starts with the tick's own default.
            self.assertTrue(fresh['ticked'])
            self.assertEqual(fresh['sent'][0][1]['option'], True)

    def test_the_offer_says_whether_it_is_a_try_again(self):
        again, first = page(
            ('addCard', [self.item('unfinished'), {}, False]), ('addCard', [self.item('addable'), {}, False])
        )
        self.assertIs(again['action']['again'], True)
        self.assertIs(first['action']['again'], False)


@unittest.skipUnless(NODE, 'node is not installed')
class SensorGroupTests(unittest.TestCase):
    """The page finds the processor's temperatures, and puts drive temperatures together, by
    the group id the live service sends (A3, B2), and by the group names an older live
    service sends instead (OLD_SENSOR_GROUP_IDS)."""

    @staticmethod
    def sensor(value, group, group_id=None, label='Tctl', chip='k10temp'):
        reading = {'kind': 'temperature', 'value': value, 'group': group, 'label': label, 'chip': chip}
        return {**reading, 'group_id': group_id} if group_id else reading

    def test_the_processor_temperature_is_found_by_its_group_id(self):
        cpu_now, cpu_old, none = page(
            # A live service that sends ids: the group's name may be in any words.
            ('processorTemperature', {'sensors': [self.sensor(61, 'Prozessor', 'cpu'), self.sensor(90, 'GPU', 'gpu')]}),
            # One from before the ids (2.0.0-rc.14 and earlier) sends the English name only.
            ('processorTemperature', {'sensors': [self.sensor(58, 'Processor'), self.sensor(90, 'Graphics')]}),
            ('processorTemperature', {'sensors': [self.sensor(90, 'Graphics', 'gpu')]}),
        )
        self.assertEqual(cpu_now, 61)
        self.assertEqual(cpu_old, 58)
        self.assertEqual(none, 40, 'no processor sensor: the collector\'s reading')

    def test_drive_temperatures_share_one_card_and_show_their_chip(self):
        live = [
            self.sensor(40, 'Laufwerke', 'drives', label='Composite', chip='nvme'),
            self.sensor(50, 'Prozessor', 'cpu'),
            self.sensor(30, 'Andere', 'other', label='temp1', chip='mystery'),
        ]
        smart = {'kind': 'temperature', 'value': 35, 'group_id': 'drives', 'label': 'Media drive', 'chip': 'check'}
        old = [self.sensor(40, 'Drives', label='Composite', chip='nvme'), self.sensor(50, 'Processor')]
        now, before = page(('temperatureGroups', live + [smart]), ('temperatureGroups', old + [smart]))
        self.assertEqual(
            now,
            [
                {'id': 'drives', 'name': 'Drives', 'labels': ['Composite · nvme', 'Media drive · check']},
                {'id': 'cpu', 'name': 'Processor', 'labels': ['Tctl']},
                {'id': 'other', 'name': 'Other', 'labels': ['temp1 · mystery']},
            ],
        )
        self.assertEqual(
            before,
            [
                {'id': 'drives', 'name': 'Drives', 'labels': ['Composite · nvme', 'Media drive · check']},
                {'id': 'cpu', 'name': 'Processor', 'labels': ['Tctl']},
            ],
        )

    def test_a_group_the_page_does_not_know_keeps_the_name_the_live_service_gave(self):
        (shown,) = page(('temperatureGroups', [self.sensor(45, 'Battery', 'battery', label='BAT0', chip='acpi')]))
        self.assertEqual(shown, [{'id': 'battery', 'name': 'Battery', 'labels': ['BAT0']}])


@unittest.skipUnless(NODE, 'node is not installed')
class ArrayMemberTests(unittest.TestCase):
    """A drive array member the kernel marks faulty shows a failed badge, whatever words its
    state is shown in (A4): the runtime's `faulty`, or md's own state word from a runtime
    that does not send it."""

    def test_a_faulty_member_is_found_by_its_flag(self):
        flagged, worded, old, old_fine, flagged_fine = page(
            ('memberBadge', {'device': 'sdb1', 'state': 'faulty', 'faulty': True}),
            ('memberBadge', {'device': 'sdb1', 'state': 'Failed', 'faulty': True}),
            ('memberBadge', {'device': 'sdb1', 'state': 'faulty,write_mostly'}),
            ('memberBadge', {'device': 'sda1', 'state': 'in_sync'}),
            ('memberBadge', {'device': 'sda1', 'state': 'in_sync', 'faulty': False}),
        )
        for said in (flagged, worded, old):
            self.assertEqual(said['look'], 'badge fail', said)
        self.assertEqual(worded['words'], 'Failed')
        for said in (old_fine, flagged_fine):
            self.assertEqual(said['look'], 'badge pass', said)


# A process as the live service lists it.
PROCESS = {'pid': 4242, 'start': 99, 'name': 'jellyfin', 'state': 'S', 'cpu': 2.5, 'memory': 1000}


@unittest.skipUnless(NODE, 'node is not installed')
class ProcessTableTests(unittest.TestCase):
    """The Processes table puts each row's ⋯ menu (the keyboard's way to Restart and Close)
    in its first column, and aligns its number columns, by column, not by the column's
    words (B3)."""

    def test_each_row_keeps_its_menu_with_the_column_words_changed(self):
        reword = {'Process': 'Program', 'App': 'Application', 'Number': 'PID'}
        for (cells,) in both(('processCells', PROCESS), reword=reword):
            self.assertEqual([c['menu'] for c in cells], [True, False, False, False, False])
            self.assertEqual([c['look'] for c in cells], ['', '', 'num', 'num', 'num'])
        (cells,) = page(('processCells', PROCESS))
        self.assertEqual([c['label'] for c in cells], ['Process', 'App', 'Processor', 'Memory', 'Number'])


@unittest.skipUnless(NODE, 'node is not installed')
class FanPresetTests(unittest.TestCase):
    """The fan curve presets are found by id, never by their buttons' names (B4)."""

    def test_each_preset_has_an_id_beside_its_name(self):
        (presets,) = page(('fanPresets', None))
        self.assertEqual(
            presets['buttons'],
            [['preset:silent', 'Silent'], ['preset:balanced', 'Balanced'], ['preset:performance', 'Performance']],
        )
        # A curve set up afresh starts as Balanced.
        self.assertEqual(presets['start'], presets['curves'][1])
        self.assertEqual(len({json.dumps(c) for c in presets['curves']}), 3)


@unittest.skipUnless(NODE, 'node is not installed')
class ThemesRememberedTests(unittest.TestCase):
    """Who the Themes page says a theme is kept for: the browser on the server itself is
    known by the server's `local`, not by the name it shows for it (B10)."""

    ON_SERVER = 'Your theme is saved for the browser on the server itself.'

    def said(self, **answer):
        return page(('themesKept', [{'ok': True, 'kept': True, 'preferences': None, **answer}]))[0][1]

    def test_the_server_itself_is_known_by_its_flag(self):
        self.assertEqual(self.said(who='the box in the cupboard', local=True), self.ON_SERVER)
        self.assertEqual(
            self.said(who='amy@example.com', local=False),
            'Your theme is saved for amy@example.com, on every device where you open the dashboard through Tailscale.',
        )

    def test_a_server_that_sends_no_flag_is_read_by_its_old_name(self):
        # The runtime of 2.0.0-rc.14 and earlier answers with the name only.
        self.assertEqual(self.said(who='this server'), self.ON_SERVER)
        self.assertIn('for amy@example.com,', self.said(who='amy@example.com'))


class FrozenMarkerTests(unittest.TestCase):
    """Texts that are a format or a protocol, not words for people: each is one named
    constant, pinned here byte for byte, and never reworded or translated."""

    APP = (ROOT / 'dashboard' / 'app.js').read_text()

    def constant(self, name):
        found = re.search(rf"^const {name} = ('[^'\n]*');$", self.APP, re.MULTILINE)
        self.assertIsNotNone(found, name)
        return found.group(1)[1:-1]

    def test_the_ask_neko_markers_are_the_ones_the_model_is_told_to_write(self):
        # runtime/src/assist.rs tells the model to write them and reads ACTION: itself.
        assist = (ROOT / 'runtime' / 'src' / 'assist.rs').read_text()
        self.assertEqual(self.constant('ASK_BUG_REPORT'), 'BUG REPORT:')
        self.assertEqual(self.constant('ASK_ACTION'), 'ACTION:')
        self.assertIn('const BUG_REPORT_MARKER: &str = "BUG REPORT:";', assist)
        self.assertIn('const ACTION_MARKER: &str = "ACTION:";', assist)
        self.assertIn('starts \\"{BUG_REPORT_MARKER}\\"', assist)
        self.assertIn('exactly one line \\"{ACTION_MARKER} <id>\\"', assist)
        self.assertIn('.strip_prefix(ACTION_MARKER)', assist)
        # Used through the constants only.
        self.assertEqual(self.APP.count("'BUG REPORT:'"), 1)
        self.assertEqual(self.APP.count("'ACTION:'"), 1)

    def test_the_access_rule_s_placeholder_is_the_one_the_nest_writes(self):
        host = (ROOT / 'runtime' / 'src' / 'nest' / 'host.rs').read_text()
        self.assertEqual(self.constant('POLICY_PLACEHOLDER'), 'family-member@example.com')
        self.assertIn('"family-member@example.com"', host)

    def test_the_support_report_s_lights_value_is_fixed(self):
        self.assertEqual(self.constant('LIGHTS_NOT_CHECKED'), 'not checked')
        self.assertIn('lights: text(state.control?.lights?.status, LIGHTS_NOT_CHECKED)', self.APP)

    def test_tailscale_s_own_state_word_is_read_as_tailscale_writes_it(self):
        # The collector passes Tailscale's BackendState on unchanged (collect.rs login_state).
        collect = (ROOT / 'runtime' / 'src' / 'collect.rs').read_text()
        self.assertIn('let state = chars(status["BackendState"]', collect)
        self.assertEqual(self.constant('TAILSCALE_RUNNING'), 'Running')
        self.assertIn('text(s.tailscale.state) !== TAILSCALE_RUNNING', self.APP)


@unittest.skipUnless(NODE, 'node is not installed')
class RestoreFolderTests(unittest.TestCase):
    """The folder a Family Nest restore is offered is a real folder on the server, and the
    next restore of the same day reads its number back from the last one's path (B13)."""

    BASE = '/srv/Restored from Family Nest 2026-12-15'

    def offered(self, last):
        point = {'id': 'a1', 'time': '2026-12-15T08:35:00Z', 'paths': ['/srv/Photos']}
        nest = {'id': '', 'restore': {'state': 'completed', 'target': last}, 'snapshots': {'snapshots': [point]}}
        (shown,) = page(('nestRestore', nest))
        return [line for line in shown.split('\n') if line.startswith(self.BASE)]

    def test_the_folder_name_is_a_frozen_format(self):
        self.assertEqual(FrozenMarkerTests().constant('RESTORE_FOLDER'), 'Restored from Family Nest ')

    def test_the_number_is_read_back_only_from_a_folder_of_that_name(self):
        self.assertEqual(self.offered(self.BASE + '/'), [self.BASE + ' 2'])
        self.assertEqual(self.offered(self.BASE + ' 4/'), [self.BASE + ' 5'])
        # A folder whose name only starts the same way is another folder.
        self.assertEqual(self.offered(self.BASE + ' notes'), [self.BASE])
        self.assertEqual(self.offered(self.BASE + ' 2/Photos'), [self.BASE])


# A close at work, as the control service lists it.
CLOSING = {'key': 'desktop:a', 'kind': 'desktop', 'state': 'running', 'pid': 10, 'label': 'Firefox'}


@unittest.skipUnless(NODE, 'node is not installed')
class DesktopProgramTests(unittest.TestCase):
    """A program opened on the desktop is matched with its close at work by the app's own
    path (B6), and its menu says whether it belongs to another app by the live service's
    flag (B5); a live service without those fields is read by the app's name, as before."""

    FIREFOX_A = '/user.slice/user-1000.slice/user@1000.service/app.slice/app-firefox-1.scope'
    FIREFOX_B = '/user.slice/user-1000.slice/user@1000.service/app.slice/app-firefox-2.scope'

    def test_a_close_at_work_is_found_by_the_app_s_path(self):
        closing = {**CLOSING, 'target': self.FIREFOX_A}
        same, other, old = page(
            (
                'desktopAction',
                {'actions': [closing], 'row': {'pid': 11, 'desktop': 'Firefox', 'desktop_path': self.FIREFOX_A}},
            ),
            (
                'desktopAction',
                {'actions': [closing], 'row': {'pid': 12, 'desktop': 'Firefox', 'desktop_path': self.FIREFOX_B}},
            ),
            # A live service of 2.0.0-rc.14 or earlier sends the app's name only.
            ('desktopAction', {'actions': [closing], 'row': {'pid': 12, 'desktop': 'Firefox'}}),
        )
        self.assertEqual(same, 'desktop:a')
        self.assertIsNone(other, 'another window of an app with the same name')
        self.assertEqual(old, 'desktop:a')

    def test_the_menu_says_whether_a_program_belongs_to_another_app(self):
        own, started, old_own, old_started = page(
            ('desktopMenu', [{'desktop': 'Files', 'desktop_own': True}, 'dolphin']),
            ('desktopMenu', [{'desktop': 'Konsole', 'desktop_own': False}, 'konsole']),
            ('desktopMenu', [{'desktop': 'Firefox'}, 'firefox']),
            ('desktopMenu', [{'desktop': 'Konsole'}, 'htop']),
        )
        self.assertEqual(own, 'Files')
        self.assertEqual(started, 'konsole · belongs to Konsole')
        self.assertEqual(old_own, 'Firefox')
        self.assertEqual(old_started, 'htop · belongs to Konsole')


@unittest.skipUnless(NODE, 'node is not installed')
class MediaBackupHintTests(unittest.TestCase):
    """The music backup question names a network share; for a folder made on an Extra drive
    the page shows the server's own words for that folder (B11), or, from a server that
    does not send them, its share words with the share's place replaced."""

    SHARE = 'Your music on the network share can be copied each night with the music backup.'

    def test_the_new_folder_s_words_come_from_the_server(self):
        asked = {'title': 'Back it up?', 'hint': 'Deine Musik auf der Freigabe.', 'hint_made': 'Deine Musik im Ordner.'}
        ((share, made),) = page(('mediaBackupSaid', asked))
        self.assertEqual((share, made), ('Deine Musik auf der Freigabe.', 'Deine Musik im Ordner.'))

    def test_a_server_without_them_has_its_share_words_changed(self):
        ((share, made),) = page(('mediaBackupSaid', {'title': 'Back it up?', 'hint': self.SHARE}))
        self.assertEqual(share, self.SHARE)
        self.assertEqual(made, 'Your music in the new folder can be copied each night with the music backup.')


@unittest.skipUnless(NODE, 'node is not installed')
class KeyedControlTests(unittest.TestCase):
    """A control whose words change with what it does keeps one key (B18), so a refresh
    gives the keyboard focus back to it, and tests find it without its words."""

    def vpn(self, wanted, **asked):
        reading = {'state': 'up' if wanted else 'down', 'on': wanted, 'wanted': wanted, 'file': 'wireguard'}
        return page(['vpnCard', {'status': {'format': 'neko-dashboard-v1', 'download_vpn': reading}, **asked}])[0]

    def test_the_vpn_switch_keeps_its_key_whichever_way_it_switches(self):
        on, off = self.vpn(True), self.vpn(False)
        self.assertIn('Switch VPN off', on['words'])
        self.assertIn('Switch VPN on', off['words'])
        for card in (on, off):
            self.assertEqual(card['keys'], ['vpn-switch', 'vpn-file'])

    def test_the_switch_is_pressed_by_its_key(self):
        sent = self.vpn(True, press='vpn-switch')['sent']
        self.assertEqual(sent[-1][1], {'switch': 'off'})


# Each command or setting the page quotes, by its constant's name.
COMMANDS = {
    'SETUP_COMMAND': 'sudo bash install.sh',
    'TAILSCALE_UP_COMMAND': 'sudo tailscale up',
    'SENSORS_DETECT_COMMAND': 'sudo sensors-detect',
    'ACCEPTANCE_COMMAND': 'sudo python3 acceptance.py --profile full --save',
    'ENABLE_SERVICE_COMMAND': 'sudo systemctl enable --now <name>',
    'MY_CONFIG': 'my-config.json',
    'ONBOARDING_KEY': '"onboarding"',
    'STREAMING_OFF': '"streaming": false',
    'RGB_OFF': '"rgb": false',
    'FAN_CONTROL_OFF': '"fan_control": false',
    'SECURITY_UPDATES_KEY': '"security_updates"',
    'MONTHLY_UPDATES_OFF': '"system_updates_monthly": false',
    'MAINTENANCE_KEY': 'maintenance',
    'HEALTH_WAIT_KEY': 'health_wait_seconds',
}


class QuotedCommandTests(unittest.TestCase):
    """Commands and settings the page quotes inside its sentences (A7) are constants the
    sentences take in, exactly as a person must type them, and the ones setup reads."""

    APP = FrozenMarkerTests.APP

    def test_each_is_pinned_and_quoted_through_its_constant_only(self):
        for name, wanted in COMMANDS.items():
            self.assertEqual(FrozenMarkerTests().constant(name), wanted, name)
            self.assertGreaterEqual(len(re.findall(rf'\b{name}\b', self.APP)), 2, name + ' is used')
        self.assertIn("const RECOVER_COMMAND = SETUP_COMMAND + ' --recover';", self.APP)
        self.assertIn("const SECURITY_UPDATES_OFF = SECURITY_UPDATES_KEY + ': false';", self.APP)
        # No sentence holds them in its own words any more (each appears once: its constant).
        for wanted in ('sudo bash install.sh', 'sudo tailscale up', 'sensors-detect', '"rgb": false', 'my-config.json'):
            self.assertEqual(self.APP.count(wanted), 1, wanted)

    def test_the_recovery_menu_choices_are_the_menu_s_own(self):
        menu = json.loads((ROOT / 'runtime' / 'src' / 'shared.json').read_text())['recovery_menu']
        quoted = {'MENU_DRIVES': 'drive_section', 'MENU_CHECK_DRIVE': 'check_drive', 'MENU_FIX_COPIES': 'fix_copies'}
        for name, key in quoted.items():
            self.assertEqual(FrozenMarkerTests().constant(name), menu[key], name)
            self.assertEqual(self.APP.count(menu[key]), 1, name + ' is quoted through its constant only')

    def test_they_are_what_setup_and_its_tools_take(self):
        def source(name):
            return (ROOT / name).read_text()

        self.assertIn('--recover)', source('install.sh'))
        for flag in ("'--profile'", "'--save'", "'--manual'"):
            self.assertIn(flag, source('acceptance.py'))
        self.assertIn("'streaming'", source('config_checks.py'))
        self.assertIn("for key in ('fan_control', 'rgb'):", source('modules/dashboard.py'))
        maintenance = source('modules/maintenance.py')
        self.assertIn("for key in ('security_updates', 'system_updates_monthly'):", maintenance)
        self.assertIn("('health_wait_seconds', 300, 30, 1800)", maintenance)


# Two cards of an earlier backup set, as cards-list gives them.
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


@unittest.skipUnless(NODE, 'node is not installed')
class HarnessByKeyTests(unittest.TestCase):
    """The test harness presses the page's controls by their keys, so a flow still runs, and
    sends the same, with the words on its buttons changed."""

    def test_use_these_cards_again_is_found_by_its_key(self):
        call = ('cardsTakeBack', {'drives': OLDER_CARDS, 'answer': {'ok': True, 'message': 'Started.'}})
        for (answer,) in both(call, reword={'Use these cards again': 'Take these cards back'}):
            self.assertEqual(answer['sent'], [{'set': 'set-from-before', 'numbers': [1, 2]}])

    def test_a_family_member_is_added_by_the_fields_keys(self):
        lib = {'state': 'ready', 'members': [], 'apps': {'jellyfin': True}}
        call = (
            'libraryAdd',
            {'lib': lib, 'name': 'Amy', 'email': 'amy@example.com', 'tick': [], 'answer': {'ok': True, 'added': {}}},
        )
        reword = {'Their name': 'Name', 'Add the family member': 'Add them'}
        for (answer,) in both(call, reword=reword):
            self.assertEqual(answer['sent'][0][1]['name'], 'Amy')
            self.assertEqual(answer['sent'][0][1]['email'], 'amy@example.com')


@unittest.skipUnless(NODE, 'node is not installed')
class ProcessSearchTests(unittest.TestCase):
    """The Processes page's search finds an app's programs by the app's id too, so a
    person who types the app's usual name still finds them when its shown name is
    translated (B19)."""

    def test_a_program_is_found_by_its_app_s_id_whatever_the_app_is_called(self):
        row = {'name': 'ffmpeg', 'app': 'jellyfin', 'pid': 7}
        for name in ('Jellyfin', 'Jellyfín'):  # as the server names the app, then translated
            with self.subTest(name=name):
                apps = [{'id': 'jellyfin', 'name': name}]
                answers = page(
                    ('processMatches', [row, 'jellyfin', apps]),
                    ('processMatches', [row, name.lower(), apps]),
                    ('processMatches', [row, 'sonarr', apps]),
                )
                self.assertEqual(answers, [True, True, False])


if __name__ == '__main__':
    unittest.main()
