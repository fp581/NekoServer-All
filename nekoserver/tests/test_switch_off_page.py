"""Prepare to switch off on the dashboard (app.js, "switch off"), run in Node against a
stand-in page: what the page that covers the dashboard says in every phase, its buttons at
home and away from it, and the message on Home after the next start. The server's side is
tested in runtime/src/switch_off/."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import unittest

from test_dashboard_page import NODE, page

NOW = 1_800_000_000
TASK = 'The weekly USB copy is running now.'
MEDIA = {
    'words': 'Media drive',
    'needed': True,
    'there': False,
    'connected': False,
    'disk': {'model': 'WD Red Plus', 'serial': 'WD-X7K2L', 'size_bytes': 4_000_000_000_000},
}
APPS_DRIVE = {'words': 'Apps drive', 'needed': True, 'there': True, 'connected': True, 'disk': None}


def at(phase, **more):
    return {'id': 'ab', 'phase': phase, 'stopped': False, 'timers_stopped': True, 'apps': [], **more}


def ready(**more):
    apps = ['Jellyfin', 'Immich', 'Nextcloud']
    return at('ready', apps=apps, ends=7300.5, seconds_left=7200, writing=True, **more)


def says(now, status=None):
    (answer,) = page(('switchOffSays', [now, status, NOW]))
    return answer


def after(**last):
    (answer,) = page(('afterStartSays', {'boot': 'b', 'id': 'ab', **last}))
    return answer


@unittest.skipUnless(NODE, 'node is not installed')
class CoverTests(unittest.TestCase):
    def test_while_it_waits_the_task_is_named_and_only_a_way_back_is_offered(self):
        said = says(at('waiting', downloads_closed=True, waits={'said': TASK, 'since': NOW - 60}))
        self.assertEqual([step[0] for step in said['steps']], ['done', 'done', 'now', 'next', 'next'])
        self.assertEqual(said['steps'][2][2], TASK)
        self.assertEqual(said['strong'], 'Don’t switch off yet.')
        self.assertEqual(said['buttons'], ['start'])
        self.assertEqual(said['lines'], [])

    def test_a_task_that_keeps_the_downloads_is_what_happens_now(self):
        said = says(at('waiting', downloads_closed=False, waits={'said': TASK, 'since': NOW}))
        self.assertEqual([step[0] for step in said['steps']], ['done', 'next', 'now', 'next', 'next'])

    def test_a_long_wait_says_that_it_can_take_hours(self):
        said = says(at('waiting', downloads_closed=True, waits={'said': TASK, 'since': NOW - 3660}))
        self.assertIn('1h 1m', said['lines'][0])
        self.assertIn('hours', said['lines'][0])

    def test_every_phase_has_exactly_one_step_at_work(self):
        phases = [
            at('waiting', timers_stopped=False),
            at('waiting'),
            at('waiting', downloads_closed=True),
            at('closing', downloads_closed=True),
            at('closing', writing=True),
        ]
        for now, place in zip(phases, (0, 1, 2, 3, 4)):
            marks = [step[0] for step in says(now)['steps']]
            self.assertEqual(marks, ['done'] * place + ['now'] + ['next'] * (4 - place), now)

    def test_ready_says_how_to_go_on_and_when_the_apps_come_back(self):
        said = says(ready())
        self.assertEqual(said['title'], 'It is safe to switch off now')
        self.assertIn('All 3 apps are closed', said['lines'][0])
        self.assertIn('unplug the power cable', ' '.join(said['lines']))
        self.assertIn('your apps start again at', said['strong'])
        self.assertEqual(said['buttons'], ['off', 'restart', 'start', 'longer'])
        self.assertNotIn('outage', ' '.join(said['lines']).lower())

    def test_ready_with_notes_still_says_safe_and_names_them(self):
        status = {
            'heartbeat': {'timer': {'installed': True}},
            'arrays': [{'status': 'rebuilding'}],
            'storage': [{'id': 'media_hdd', 'network': True}],
        }
        now = ready(forced=['Sonarr'], unplugged=['Media drive'], family='A backup from Amy is still running.')
        said = says(now, status)
        self.assertEqual(said['title'], 'Safe to switch off, with a note')
        words = ' '.join(said['lines'])
        for part in ('Sonarr did not close', 'Media drive', 'Amy', 'mirror', 'outage warnings', 'network storage box'):
            self.assertIn(part, words)

    def test_nothing_can_be_pressed_once_it_goes_or_starts(self):
        for now in (at('going', asked='poweroff'), at('going', asked='reboot'), at('starting')):
            self.assertEqual(says(now)['buttons'], [], now)
        off, restart = says(at('going', asked='poweroff')), says(at('going', asked='reboot'))
        self.assertIn('switching off', off['title'])
        self.assertIn('restarting', restart['title'])
        # Gone with its server while it switches off: that is no failure of the program.
        self.assertEqual(says(at('going', asked='poweroff', stopped=True)), off)

    def test_without_its_program_only_the_way_back_is_offered_in_every_phase(self):
        for phase in ('waiting', 'closing', 'ready', 'starting'):
            said = says(at(phase, stopped=True))
            self.assertEqual((said['buttons'], said['strong']), (['start'], 'Don’t switch off yet.'), phase)

    def test_the_dashboard_is_covered_only_while_it_is_at_work(self):
        nothing, waiting, left = page(
            ('switchFlow', {}), ('switchFlow', {'now': at('waiting')}), ('switchFlow', {'now': at('left')})
        )
        self.assertEqual([one['covered'] for one in (nothing, waiting, left)], [False, True, False])


@unittest.skipUnless(NODE, 'node is not installed')
class ButtonTests(unittest.TestCase):
    def flow(self, **asked):
        (answer,) = page(('switchFlow', asked))
        return answer

    def test_on_the_server_itself_one_press_switches_it_off(self):
        seen = self.flow(now=ready(), press=['switch-off'])
        self.assertEqual(seen['sent'], [['/api/control/switch-off-now', {'id': 'ab'}]])

    def test_from_another_device_it_is_asked_once_more(self):
        for key, op in (('switch-off', 'switch-off-now'), ('switch-restart', 'restart-now')):
            asked = self.flow(now=ready(), access={'local': False}, press=[key])
            self.assertEqual(asked['sent'], [], key)
            self.assertIn('another device', asked['dialogs'][0][1])
            sent = self.flow(now=ready(), access={'local': False}, press=[key, 'dialog-go'])['sent']
            self.assertEqual(sent, [['/api/control/' + op, {'id': 'ab', 'away_ok': True}]])

    def test_two_more_hours_name_the_end_the_page_showed(self):
        seen = self.flow(now=ready(), press=['switch-longer'])
        self.assertEqual(seen['sent'], [['/api/control/switch-off-longer', {'id': 'ab', 'ends': 7300.5}]])

    def test_without_the_pin_the_press_asks_for_it_and_sends_nothing(self):
        for key in ('switch-off', 'switch-restart', 'switch-start', 'switch-longer'):
            seen = self.flow(now=ready(), access={'signed_in': False}, press=[key])
            self.assertEqual(seen['sent'], [], key)
            self.assertIn('PIN', seen['dialogs'][0][0], key)

    def test_a_refusal_is_said_in_the_servers_words(self):
        refused = {'ok': False, 'error': 'E47', 'message': 'A restore from a backup is running right now.'}
        seen = self.flow(now=ready(), press=['switch-off'], answers={'switch-off-now': refused})
        self.assertIn('A restore from a backup is running right now.', seen['said'])

    def test_the_question_says_what_runs_and_who_is_connected(self):
        look = {'ok': True, 'busy': TASK, 'shares_in_use': True, 'refused': None}
        seen = self.flow(prepare=True, answers={'switch-off-look': look}, press=['dialog-go'])
        words = '\n'.join(page(('prepareLines', look))[0])
        self.assertIn(TASK, words)
        self.assertIn('shared folders', words)
        self.assertEqual([one[0].split('/')[-1] for one in seen['sent']], ['switch-off-look', 'switch-off-prepare'])
        quiet = '\n'.join(page(('prepareLines', {'ok': True, 'busy': None, 'shares_in_use': False}))[0])
        self.assertNotIn('Right now', quiet)
        self.assertNotIn('shared folders', quiet)

    def test_what_cannot_start_now_is_said_instead_of_the_question(self):
        look = {'ok': True, 'refused': 'NekoServer is upgrading right now. Try again when it is done.'}
        seen = self.flow(prepare=True, answers={'switch-off-look': look})
        self.assertIn('upgrading', seen['dialog'][1])
        self.assertEqual(len(seen['sent']), 1)


@unittest.skipUnless(NODE, 'node is not installed')
class AfterStartTests(unittest.TestCase):
    def test_nothing_is_said_without_a_last_one(self):
        self.assertEqual(
            page(('afterStartSays', {}), ('afterStartSays', {'state': 'running', 'why': '?'})), [None, None]
        )

    def test_a_missing_drive_is_named_by_what_is_printed_on_it(self):
        for state in ('checking', 'drive_missing'):
            words = ' '.join(after(state=state, planned=True, drives=[APPS_DRIVE, MEDIA])['lines'])
            self.assertIn(
                'One drive is missing: Media drive (WD Red Plus, 4.0\xa0TB, serial number ending 7K2L).', words
            )
            self.assertIn('push in both cables', words)

    def test_a_drive_that_is_there_and_does_not_open_is_no_loose_cable(self):
        words = ' '.join(after(state='running', planned=True, drives=[{**MEDIA, 'connected': True}])['lines'])
        self.assertIn('can’t open it', words)
        self.assertNotIn('push in both cables', words)

    def test_everything_running_says_how_long_it_was_off(self):
        said = after(
            state='running',
            planned=True,
            drives=[APPS_DRIVE],
            apps={'running': 14, 'total': 14},
            off_seconds=47 * 60,
        )
        self.assertEqual((said['title'], said['level']), ('Everything is running again', 'pass'))
        words = ' '.join(said['lines'])
        self.assertIn('Apps running: 14 of 14.', words)
        self.assertIn('0h 47m', words)
        # Not known: not said.
        self.assertNotIn('was off for', ' '.join(after(state='running', planned=True)['lines']))

    def test_a_new_drive_a_lost_copy_and_a_bad_cable_are_said(self):
        disk = {'model': 'IronWolf', 'serial': 'S0PQ9', 'size_bytes': 8e12}
        for key, part in (('new_disks', 'new drive'), ('lost_disks', 'mirror'), ('cables', 'cable')):
            said = after(state='running', planned=True, drives=[APPS_DRIVE], **{key: [disk]})
            self.assertIn(part, ' '.join(said['lines']))
            self.assertIn('0PQ9', ' '.join(said['lines']))
            self.assertEqual(said['level'], 'warning')

    def test_each_end_without_a_restart_has_its_own_words(self):
        titles = {
            why: after(state='running', planned=False, why=why, reason='Docker couldn’t close Jellyfin')['title']
            for why in ('asked', 'time_up', 'too_long', 'failed', 'still_on', 'note_damaged')
        }
        self.assertEqual(titles['time_up'], 'Your apps are running again')
        self.assertEqual(titles['failed'], 'Your server isn’t ready to switch off')
        self.assertEqual(titles['still_on'], 'Your server did not switch off')
        failed = after(state='running', planned=False, why='failed', reason='Docker couldn’t close Jellyfin')
        self.assertIn('Docker couldn’t close Jellyfin.', ' '.join(failed['lines']))

    def test_apps_left_behind_have_the_button(self):
        for planned in (True, False):
            said = after(state='left', planned=planned, why='asked', left=['Immich', 'Sonarr'])
            self.assertTrue(said['start'])
            self.assertIn('Immich and Sonarr', said['lines'][0])


if __name__ == '__main__':
    unittest.main()
