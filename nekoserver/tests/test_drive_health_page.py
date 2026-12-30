"""Server health's drive cards: a drive's health in words, its test of itself, what its counters
did, and the buttons "Test this drive now" and "I checked the cable" (runtime drive_care.rs and
drive_test.rs give the rows)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import time
import unittest

from test_dashboard_page import NODE, page, status

ID = '0123456789abcdef'
MARCH = 1_772_539_200  # 3 March 2026, noon
TEST = 'drive-test-media_hdd'
CABLE = 'cable-' + ID


def smart(test=None, **more):
    details = {
        'since': MARCH,
        'hours': 20_440,
        'unreadable': {'count': 0, 'new': 0},
        'replaced': {'count': 8, 'new': 0},
        'cable': {'count': 12, 'new': 5},
    }
    test = {'whole': True, 'minutes': 480, 'last': {'at': MARCH, 'passed': True}, **(test or {})}
    return {'status': 'pass', 'reason': 'passed', 'id': ID, 'details': details, 'self_test': test, **more}


def shown(health, alerts=(), on_alerts=False, **more):
    drive = {'id': 'media_hdd', 'name': 'Media drive', 'status': 'mounted', 'total': 4e12, 'used': 1e12}
    # Readings older than any press, so that the page goes by what the press did.
    reading = status(storage=[{**drive, 'smart': health}], alerts=list(alerts), generated_at=time.time() - 100)
    [said] = page(('healthFlow', {'status': reading, 'alerts': on_alerts, **more}))
    # The day is written as this computer's language has it.
    return {**said, 'page': said['page'].replace('Mar 3', '3 Mar')}


def keys(said):
    return [key for key, _ in said['controls']]


@unittest.skipUnless(NODE, 'node is not installed')
class HealthWordsTests(unittest.TestCase):
    def test_a_healthy_drive_says_so_with_its_last_test_and_its_counters(self):
        said = shown(smart())['page']
        for words in (
            'Health: good',
            'Last self-test: 3 Mar, passed.',
            'About this drive’s health',
            'Self-test: the next one starts next month.',
            'Places the drive could not read: none.',
            'Worn places it replaced with spare ones: 8. No new ones since NekoServer began counting on 3 Mar.',
            'Errors on the cable: 12. New ones since NekoServer began counting on 3 Mar: 5.',
            'Running for more than 2 years in all.',
            'A drive can still fail without any warning.',
        ):
            self.assertIn(words, said)

    def test_each_state_of_the_test_is_said(self):
        for test, words in (
            ({'running': True, 'percent': 60}, 'Self-test: 60% done. NekoServer tests this drive a little each night'),
            ({'running': True, 'asked': True, 'percent': 5}, 'Self-test: 5% done. It stops by itself when a backup'),
            ({'asked': True, 'percent': 5}, 'Self-test: 5% done. It waits until another task is done'),
            ({'last': {'at': MARCH, 'passed': False}}, 'Last self-test: 3 Mar, not passed.'),
            ({'waiting': True, 'percent': 30}, 'Self-test: 30% of this month’s test is done.'),
            ({'waiting': True, 'percent': 70, 'late': True}, 'this drive needs longer than a month'),
            ({'last': None}, 'it waits for a quiet hour at night'),
            ({'cannot': 'no_tests'}, 'This drive can’t test itself.'),
            ({'cannot': 'old_tool'}, 'Install the newest Linux updates'),
            ({'own_schedule': True}, 'your Linux tests this drive on a schedule of its own'),
            ({'remark': 'usb_short'}, 'The USB case stops this drive’s long test'),
            ({'remark': 'usb_cut'}, 'The USB case stops this drive’s self-test.'),
            ({'remark': 'no_end'}, 'This drive does not finish its self-test.'),
        ):
            with self.subTest(test=test):
                self.assertIn(words, shown(smart(test))['page'])

    def test_a_drive_that_says_nothing_is_neither_good_nor_failing(self):
        why = 'The USB case it is in passes no health information on.'
        said = shown({'status': 'unknown', 'reason_code': 'silent_usb', 'reason': why})
        self.assertIn('Health: this drive doesn’t say.', said['page'])
        self.assertIn(why, said['page'])
        for words in ('good', 'failing', 'About this drive', 'Self-test'):
            self.assertNotIn(words, said['page'])
        self.assertEqual(keys(said), [])

    def test_a_drive_without_a_history_says_why(self):
        said = shown({'status': 'pass', 'reason': 'passed', 'no_history': 'twins'})
        self.assertIn('can’t tell this drive from others by its serial number', said['page'])
        self.assertNotIn(TEST, keys(said))

    def test_one_drive_with_two_roles_is_one_alert(self):
        failing = {'status': 'fail', 'reason': 'x'}
        rows = [
            {'id': 'os', 'name': 'System drive', 'status': 'mounted', 'smart': failing},
            {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted', 'smart': {**failing, 'said_by': 'os'}},
            {
                'id': 'media_hdd',
                'name': 'Media drive',
                'status': 'mounted',
                'smart': {**failing, 'level': 'replace', 'in_mirror': 'btrfs-x'},
            },
        ]
        [issues] = page(('collectIssues', status(storage=rows, alerts=[])))
        self.assertEqual([issue['id'] for issue in issues], ['smart:os'])


@unittest.skipUnless(NODE, 'node is not installed')
class DriveButtonTests(unittest.TestCase):
    def test_a_test_is_asked_about_started_and_stopped(self):
        asked = shown(smart(), steps=[['press', TEST]])
        self.assertEqual(asked['title'], 'Test this drive now?')
        self.assertIn('It takes about 8 hours.', asked['window'])
        self.assertIn('Your files are not changed', asked['window'])
        self.assertEqual(asked['sent'], [])
        started = shown(smart(), steps=[['press', TEST], ['press', 'Test this drive']])
        self.assertEqual(started['sent'], [['drive-test', {'drive': ID}]])
        self.assertIn('Self-test: it starts now.', started['page'])
        self.assertIn('Stop this test', started['page'])
        running = shown(smart({'running': True, 'percent': 5}), steps=[['press', TEST]])
        self.assertEqual(running['sent'], [['drive-test-stop', {'drive': ID}]])
        self.assertIn('Self-test: stopped.', running['page'])
        self.assertIn('Test this drive now', running['page'])

    def test_an_ssd_says_its_short_time(self):
        asked = shown(smart({'whole': False, 'minutes': 2}), steps=[['press', TEST]])
        self.assertIn('It takes about 2 minutes.', asked['window'])

    def test_no_test_is_offered_where_none_can_start(self):
        for health in (
            smart({'cannot': 'no_tests'}),
            smart({'own_schedule': True}),
            smart(status='fail', reason='x'),
        ):
            self.assertNotIn(TEST, keys(shown(health)))

    def test_a_refused_test_is_said_and_changes_nothing(self):
        refused = {'ok': False, 'error': 'E47', 'message': 'A backup is running.'}
        said = shown(smart(), steps=[['press', TEST], ['press', 'Test this drive']], reply=refused)
        self.assertIn('A backup is running.', said['said'])
        self.assertNotIn('Self-test: it starts now.', said['page'])

    def test_the_cable_is_checked_off_on_the_card_and_at_the_alert(self):
        health = smart(cable=214)
        alert = {
            'id': 'cable:media_hdd',
            'level': 'warning',
            'title': 'Check the cable of the Media drive',
            'detail': 'x',
        }
        card = shown(health, steps=[['press', CABLE]])
        self.assertIn('The connection to this drive made 214 errors in the last 7 days.', card['page'])
        self.assertEqual(card['sent'], [['drive-cable-checked', {'drive': ID}]])
        self.assertIn([CABLE, True], card['controls'])
        at_alert = shown(health, [alert], on_alerts=True, steps=[['press', CABLE]])
        self.assertEqual(at_alert['sent'], [['drive-cable-checked', {'drive': ID}]])
        # A drive in a mirror has no card of its own: its alert names it by its id.
        member = shown(smart(), [{**alert, 'id': 'cable:fedcba9876543210'}], on_alerts=True)
        self.assertIn('cable-fedcba9876543210', keys(member))
        self.assertEqual(page(('guideFor', 'cable:media_hdd')), ['drive_cable'])


if __name__ == '__main__':
    unittest.main()
