"""Two screens never contradict each other, and none contradicts the state (owner brief,
section 8): one state is said by one function, which every screen that shows it uses.
Each test walks the states a screen can be in and checks that Home, the menu, the page
of its own and the alert say the same true thing, with exact counts."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import itertools
import shutil
import time
import unittest

from test_dashboard_page import page, status

NODE = shutil.which('node')
ON = {'installed': True, 'active': True}
OFF = {'installed': True, 'active': False}


def drive(state, **more):
    return {'id': 'media_hdd', 'name': 'Media drive', 'status': state, **more}


def job(kind, name='Weekly', **more):
    """A backup row as the collector writes it, in one of the states a job can be in."""
    now = time.time()
    rows = {
        'pass': {'status': 'pass', 'last_success': now - 3600, 'timer': ON},
        'fail': {'status': 'fail', 'last_success': now - 86400, 'timer': ON},
        'partial': {'status': 'partial', 'last_success': now - 86400, 'timer': ON},
        'stale': {'status': 'stale', 'last_success': now - 9 * 86400, 'timer': ON},
        'running': {'status': 'running', 'last_success': now - 86400, 'timer': ON},
        'first': {'status': 'unknown', 'timer': ON},
        'blocked': {'status': 'pass', 'last_success': now - 3600, 'timer': ON, 'blocked': 'A drive is away.'},
        'off': {'status': 'stale', 'last_success': now - 9 * 86400, 'timer': OFF},
        'usb_away': {'status': 'fail', 'last_success': now - 86400, 'timer': ON, 'usb_away': True},
        'no_answer': {'status': 'unknown', 'last_success': now - 86400, 'timer': {'known': False}},
    }
    return {'id': 'job-' + name, 'name': name, **rows[kind], **more}


@unittest.skipUnless(NODE, 'node is not installed')
class DrivesTests(unittest.TestCase):
    def test_home_and_server_health_say_the_same_of_a_drive(self):
        """A different drive in the expected one's place is not "not connected", nor is a
        drive that is there but did not answer the space check (collect.rs UNANSWERED)."""
        cases = [
            (drive('wrong_drive'), 'Different drive detected'),
            (drive('unavailable'), 'Drive not responding'),
            (drive('missing'), 'Not connected'),
            (drive('mounted', waiting=True, network=True), 'Waiting for the NAS'),
        ]
        for disk, words in cases:
            with self.subTest(disk=disk):
                home, health = page(('freeSpace', disk), ('driveState', disk))
                self.assertEqual(home, words)
                self.assertEqual(health[1], words)
        fine = drive('mounted', total=2_000_000_000_000, used=500_000_000_000)
        home, health = page(('freeSpace', fine), ('driveState', fine))
        self.assertEqual((home, health), ('1.5\xa0TB free', ['pass', 'Connected']))

    def test_the_pages_own_drive_alert_says_what_the_drive_is(self):
        """Without an alert from the server, the page's own: a different drive and a drive
        that does not answer are each said as what they are. The server's alert, when there
        is one, is kept as it is."""
        wrong, quiet, away = page(
            ('issueDetails', status(storage=[drive('wrong_drive')])),
            ('issueDetails', status(storage=[drive('unavailable')])),
            ('issueDetails', status(storage=[drive('missing')])),
        )
        self.assertEqual(wrong[0]['title'], 'Media drive: different drive detected')
        self.assertIn('sudo bash install.sh', wrong[0]['detail'])
        self.assertEqual(quiet[0]['title'], 'Media drive is not responding')
        self.assertNotIn('not connected', quiet[0]['detail'])
        self.assertEqual(away[0]['title'], 'Media drive is not connected')
        server = {'id': 'mount:media_hdd', 'level': 'critical', 'title': 'Media drive: another drive is in its place'}
        [kept] = page(('issueDetails', status(storage=[drive('wrong_drive')], alerts=[server])))
        self.assertEqual([i['title'] for i in kept], [server['title']])

    def test_the_storage_tile_names_the_drive_whose_space_it_shows(self):
        apps = {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted', 'total': 500, 'used': 100}
        media = drive('mounted', total=2_000_000_000_000, used=1_000_000_000_000)
        with_media, without = page(
            ('storageTile', status(storage=[apps, media])), ('storageTile', status(storage=[apps]))
        )
        self.assertEqual(with_media, ['Media drive', '1.0\xa0TB free'])
        self.assertEqual(without, ['Apps drive', '400\xa0B free'])


@unittest.skipUnless(NODE, 'node is not installed')
class BackupsTests(unittest.TestCase):
    KINDS = ('pass', 'fail', 'partial', 'stale', 'running', 'first', 'blocked', 'off', 'usb_away', 'no_answer')

    def said(self, *jobs):
        """[Home's Backups tile, the Backups page's RECENT BACKUPS badge] for these jobs."""
        return page(('backupSummary', status(backups=list(jobs))), ('recentCopies', list(jobs)))

    def test_home_and_the_backups_page_agree_for_every_pair_of_states(self):
        pairs = list(itertools.combinations_with_replacement(self.KINDS, 2))
        calls = []
        for a, b in pairs:
            jobs = [job(a, 'First'), job(b, 'Second')]
            calls += [('backupSummary', status(backups=jobs)), ('recentCopies', jobs), ('backupsVerdict', jobs)]
        answers = page(*calls)
        for n, (a, b) in enumerate(pairs):
            home, badge, shared = answers[3 * n : 3 * n + 3]
            with self.subTest(states=(a, b)):
                self.assertEqual(home, badge[1])
                self.assertEqual(badge, shared)
                if 'fail' in (a, b):
                    self.assertRegex(home, r'failed|need attention')
                if 'running' in (a, b):
                    self.assertIn('running', home)

    def test_a_failed_backup_is_never_hidden_behind_a_running_one(self):
        cases = [
            ((job('fail', 'Photos'), job('running', 'Apps')), '1 backup failed · 1 running'),
            ((job('fail', 'Photos'), job('fail', 'Apps')), '2 backups failed'),
            ((job('fail', 'Photos'), job('partial', 'Apps')), '2 backups need attention'),
            ((job('stale', 'Photos'),), '1 backup needs attention'),
            ((job('running', 'Photos'),), '1 backup running'),
            ((job('running', 'Photos'), job('running', 'Apps')), '2 backups running'),
            ((job('fail', 'Photos'),), '1 backup failed'),
        ]
        for jobs, words in cases:
            with self.subTest(words=words):
                home, badge = self.said(*jobs)
                self.assertEqual((home, badge[1]), (words, words))
        _, badge = self.said(job('fail'), job('running'))
        self.assertEqual(badge[0], 'fail')

    def test_each_kind_of_trouble_is_said_as_itself(self):
        blocked, _ = self.said(job('blocked', 'Photos'), job('blocked', 'Apps'))
        self.assertEqual(blocked, '2 backups can’t run: a drive is not connected')
        off, _ = self.said(job('off', 'Weekly'), job('pass', 'Nightly'))
        self.assertTrue(off.startswith('Automatic backups are off for Weekly. Last successful backup: '), off)
        two_off, _ = self.said(job('off', 'Weekly'), job('off', 'Nightly'))
        self.assertEqual(two_off, 'Automatic backups are off for 2 backups')
        unknown, badge = self.said(job('no_answer'), job('pass', 'Nightly'))
        self.assertEqual((unknown, badge[0]), ('Backup status incomplete', 'unknown'))

    def test_backups_not_set_up_or_not_known_are_told_apart(self):
        """Only jobs that copy nothing (the update night): the collector always lists the
        copy jobs, so with none listed the status is incomplete; with them listed but none
        in use yet (placeholders), no backup is set up."""
        updates = {'id': 'updates', 'name': 'Update night', 'status': 'pass', 'last_success': 1.0, 'timer': ON}
        placeholder = {'id': 'host', 'name': 'Host', 'status': 'unknown', 'timer': {'installed': False}}
        unknown, not_set_up = page(
            ('backupSummary', status(backups=[updates])),
            ('backupSummary', status(backups=[updates, placeholder])),
        )
        self.assertEqual((unknown, not_set_up), ('Backup status unavailable', 'No backups set up'))

    def test_first_backups_are_counted_with_the_right_form(self):
        one, two = self.said(job('first')), self.said(job('first', 'A'), job('first', 'B'))
        self.assertEqual(one[0], 'First backup still to come')
        self.assertEqual(two[0], 'First backups still to come')

    def test_the_two_file_check_counts_are_never_combined(self):
        now = time.time()
        recent = {'id': 'usb', 'full_at': now - 86400}
        damaged, one_damaged, unverified, one_unverified, away = page(
            ('filesIntact', [{**recent, 'damaged': 2, 'missing': 1, 'unverified': 4}]),
            ('filesIntact', [{**recent, 'damaged': 1}]),
            ('filesIntact', [{**recent, 'unverified': 4}]),
            ('filesIntact', [{**recent, 'unverified': 1}]),
            ('filesIntact', [{**recent, 'blocked': 'The USB drive is away.'}]),
        )
        self.assertEqual(damaged, ['fail', '3 files failed the check'])
        self.assertEqual(one_damaged, ['fail', '1 file failed the check'])
        self.assertEqual(unverified, ['unknown', '4 files still need checking'])
        self.assertEqual(one_unverified, ['unknown', '1 file still needs checking'])
        self.assertEqual(away, ['warning', 'Connect the drive to check its files'])


@unittest.skipUnless(NODE, 'node is not installed')
class MenuAndHomeTests(unittest.TestCase):
    def chrome(self, issues=(), route='home', failed=None, s=None):
        [said] = page(('chromeWords', [s or status(), list(issues), route, failed or {}]))
        return said

    def test_the_menu_and_home_count_alerts_alike(self):
        warning, urgent = {'level': 'warning', 'title': 'A'}, {'level': 'critical', 'title': 'B'}
        cases = [
            ([warning], ['warning', '1 alert']),
            ([warning, warning], ['warning', '2 alerts']),
            ([urgent], ['critical', '1 urgent alert']),
            ([urgent, urgent], ['critical', '2 urgent alerts']),
            ([urgent, warning, warning], ['critical', '3 alerts, 1 urgent']),
            ([urgent, urgent, warning], ['critical', '3 alerts, 2 urgent']),
        ]
        for issues, said in cases:
            with self.subTest(said=said):
                words = self.chrome(issues)
                self.assertEqual(words['overall'], said)
                self.assertEqual(words['hero'], said)
        calm = self.chrome()
        self.assertEqual((calm['overall'], calm['hero'][0]), (['pass', 'All good'], 'pass'))

    def test_unreachable_controls_are_not_old_readings(self):
        """E21 on a page that needs the control service, with current readings: the menu
        says the controls are unavailable, Home does not call the readings old."""
        said = self.chrome(route='cooling', failed={'control': 'E21'})
        self.assertEqual(said['code'], 'E21')
        self.assertEqual(said['overall'], ['warning', 'Controls unavailable'])
        self.assertEqual(said['hero'][0], 'pass')
        [line] = page(('codeLine', 'E21'))
        self.assertNotIn('not running', line)
        # Readings that really are old are said so, first.
        old = self.chrome(route='cooling', failed={'control': 'E21'}, s=status(generated_at=time.time() - 3600))
        self.assertEqual((old['code'], old['overall'][1]), ('E12', 'Status out of date'))
        # An alert is not hidden behind the controls.
        alert = self.chrome([{'level': 'critical', 'title': 'B'}], route='cooling', failed={'control': 'E21'})
        self.assertEqual(alert['overall'], ['critical', '1 urgent alert'])


@unittest.skipUnless(NODE, 'node is not installed')
class ProcessesTests(unittest.TestCase):
    ROWS = [
        {'pid': 1, 'name': 'busy', 'state': 'R'},
        {'pid': 2, 'name': 'paused', 'state': 'T'},
        {'pid': 3, 'name': 'done', 'state': 'Z'},
    ]

    def said(self, processes, error=None, query=''):
        [answer] = page(('processWords', [processes, error, query]))
        return answer

    def test_every_process_is_counted_as_a_process_not_as_running(self):
        badge, _ = self.said({'rows': self.ROWS, 'count': 3})
        self.assertEqual(badge, '3 processes')
        badge, _ = self.said({'rows': self.ROWS[:1], 'count': 1})
        self.assertEqual(badge, '1 process')

    def test_running_and_paused_are_counted_from_the_servers_count_by_state(self):
        """The server counts each state before the list is cut (live.rs by_state): the badge says
        how many run and how many are paused beside the total, and nothing more without it."""
        counts = {'R': 1, 'S': 1, 'T': 1, 'Z': 1}
        badge, _ = self.said({'rows': self.ROWS, 'count': 4, 'by_state': counts})
        self.assertEqual(badge, '4 processes · 1 running · 1 paused')
        badge, _ = self.said({'rows': self.ROWS, 'count': 3, 'by_state': {'S': 3}})
        self.assertEqual(badge, '3 processes · 0 running')
        badge, _ = self.said({'rows': self.ROWS, 'count': 3, 'by_state': {'R': 2}}, query='busy')
        self.assertEqual(badge, '1 match · 3 processes · 2 running')

    def test_a_search_shows_its_matches_beside_the_total(self):
        badge, _ = self.said({'rows': self.ROWS, 'count': 3}, query='pause')
        self.assertEqual(badge, '1 match · 3 processes')
        badge, empty = self.said({'rows': self.ROWS, 'count': 3}, query='nothing like it')
        self.assertEqual((badge, empty), ('0 matches · 3 processes', 'No matching processes.'))

    def test_an_empty_table_says_why(self):
        _, capped = self.said({'rows': self.ROWS, 'count': 9000, 'truncated': True}, query='nothing like it')
        self.assertEqual(capped, 'No matches among the 3 listed processes')
        _, empty = self.said({'rows': [], 'count': 0})
        self.assertEqual(empty, 'No processes to display')
        _, skipped = self.said({'rows': [], 'count': 0, 'skipped': 1})
        self.assertEqual(skipped, 'No processes to display. Some process details were unavailable.')
        _, failed = self.said({'rows': [], 'count': 0}, error='E01')
        self.assertTrue(failed.endswith(' (E01)'), failed)
        _, loading = self.said(None)
        self.assertEqual(loading, 'Loading…')


if __name__ == '__main__':
    unittest.main()
