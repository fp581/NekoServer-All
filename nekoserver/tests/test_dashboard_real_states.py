"""The dashboard in the states a real server is in, as the real collector describes them (each case
below is the shape it writes with loop drives and stand-in systemctl/docker/smartctl), read by
the page's own code in Node."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import unittest

from test_dashboard_page import ROOT, page, status

NODE = shutil.which('node')
APPS = [('jellyfin', 'Jellyfin'), ('immich', 'Immich'), ('seerr', 'Seerr')]


@unittest.skipUnless(NODE, 'node is not installed')
class RealStatesTests(unittest.TestCase):
    def test_apps_down_with_docker_say_docker_does_not_respond(self):
        # With Docker stopped or not answering, every app card says so, never "Not checked yet".
        app = {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'docker_down', 'health': 'unknown', 'held': True}
        self.assertEqual(page(('appMenu', app)), ['Docker not responding'])
        apps = [{'id': i, 'name': n, 'state': 'docker_down', 'health': 'unknown', 'held': True} for i, n in APPS]
        alert = {'id': 'startup:docker.service:failed', 'level': 'critical', 'title': 'Apps (Docker) has stopped'}
        issues = page(('collectIssues', status(applications=apps, alerts=[alert])))[0]
        self.assertEqual([i['id'] for i in issues], ['startup:docker.service:failed'])

    def test_a_failing_drive_opens_the_drive_health_guide(self):
        # A failing drive opens the drive health guide, not "Check a drive or free up space".
        smart = {'status': 'fail', 'reason': 'Pending or uncorrectable sectors'}
        drive = {'id': 'media_hdd', 'name': 'Media drive', 'status': 'mounted', 'smart': smart}
        alert = {'id': 'smart:media_hdd', 'level': 'critical', 'title': 'Media drive is failing', 'detail': 'x'}
        for alerts in ([alert], []):  # the collector's alert, and the page's own
            with self.subTest(alerts=bool(alerts)):
                issues = page(('issueDetails', status(storage=[drive], alerts=alerts)))[0]
                self.assertEqual([(i['id'], i['guide']) for i in issues], [('smart:media_hdd', 'health')])
        source = (ROOT / 'dashboard/app.js').read_text()
        guide = source.split('  health: {')[1].split('\n  },')[0]
        for words in ('migrate.py list', 'Replace the OS and reattach the existing store', 'Backups'):
            self.assertIn(words, guide)

    def test_a_hot_drive_is_not_called_failing(self):
        # Heat has its own alert and its own guide, beside a health check that passed.
        smart = {'status': 'pass', 'reason': 'passed', 'too_hot': True, 'temperature': 84}
        drive = {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted', 'smart': smart}
        alert = {'id': 'heat:data_ssd', 'level': 'warning', 'title': 'Apps drive is too hot', 'detail': 'x'}
        for alerts in ([alert], []):  # the collector's alert, and the page's own
            with self.subTest(alerts=bool(alerts)):
                issues = page(('issueDetails', status(storage=[drive], alerts=alerts)))[0]
                self.assertEqual([(i['id'], i['guide']) for i in issues], [('heat:data_ssd', 'drive_heat')])
                self.assertEqual(issues[0]['title'], 'Apps drive is too hot')

    def test_an_alert_of_an_app_a_task_pauses_says_this_may_be_expected(self):
        # The collector says which apps a backup, an update or a drive change at work may stop
        # (task_pauses). Their alerts leave out the advice to restart the app, which is refused
        # meanwhile; another app's alert keeps it.
        alerts = [
            {'id': f'app:{a}', 'level': 'warning', 'title': a, 'detail': 'Restart it.'} for a in ('immich', 'jellyfin')
        ]
        apps = [
            {'id': i, 'name': n, 'state': 'restarting', 'health': 'unknown', 'task_pauses': i == 'immich'}
            for i, n in APPS[:2]
        ]
        issues = page(('issueDetails', status(alerts=alerts, applications=apps)))[0]
        said = {i['id']: i['detail'] for i in issues}
        self.assertIn('this may be expected', said['app:immich'])
        self.assertNotIn('Restart', said['app:immich'])
        self.assertEqual(said['app:jellyfin'], 'Restart it.')

    def test_an_app_a_task_has_stopped_is_no_issue(self):
        # The page adds nothing of its own for it, as the collector raises no alert.
        app = {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'exited', 'health': 'unknown', 'task_pauses': True}
        during, after = page(
            ('issueDetails', status(applications=[{**app, 'stopped_by_task': True}])),
            ('issueDetails', status(applications=[{**app, 'task_pauses': False, 'stopped_by_task': False}])),
        )
        self.assertEqual(during, [])
        self.assertEqual([i['id'] for i in after], ['app:jellyfin'])

    def test_how_long_the_space_lasts_is_under_the_drives_bar(self):
        lasts = {'state': 'lasts', 'said': 'Media drive is 78% full. Five months.', 'left': 'Five months.'}
        early = {'state': 'early', 'said': 'Not enough history yet.', 'left': None}
        none = {'state': 'no_room', 'said': '', 'left': None}
        drives = [
            {'id': id, 'name': id, 'status': 'mounted', 'smart': {'status': 'pass'}, 'forecast': forecast}
            for id, forecast in (('media_hdd', lasts), ('data_ssd', early), ('os', none), ('d3', None))
        ]
        media, apps, system, extra = page(('spaceShown', status(storage=drives)))[0]['cards']
        meaning = 'NekoServer counts until the room that backups and updates need would be used up'
        self.assertIn(lasts['said'], media)
        self.assertIn(meaning, media)
        self.assertIn(early['said'], apps)
        for card in (apps, system, extra):  # what "full" means is said only beside a time
            self.assertNotIn(meaning, card)

    def test_what_takes_the_space_and_the_room_for_the_next_tasks(self):
        sizes = {
            'said': 'Measured on Sunday, 3 January.',
            'drives': [
                {
                    'name': 'Media drive',
                    'rows': [
                        {'name': 'Films and shows', 'size': 2.1e12, 'said': 'grew 38 GB'},
                        {'name': 'Backups', 'size': None, 'said': 'not measured this week'},
                    ],
                    'fastest': 'Films and shows',
                    'estimated': True,
                }
            ],
        }
        tasks = [{'said': 'The check has room.', 'enough': True}, {'said': 'The night has none.', 'enough': False}]
        shown, planned, new = page(
            ('spaceShown', status(space={'sizes': sizes, 'next': tasks})),
            ('spaceShown', status(space={'sizes': sizes, 'next': []})),
            ('spaceShown', status()),
        )
        self.assertEqual(shown['measured'], sizes['said'])
        for words in (
            '2.1\u00a0TB · grew 38 GB',
            'not measured this week',
            'Growing fastest: Films and shows.',
            'estimates',
        ):
            self.assertIn(words, shown['sizes'])
        self.assertEqual(
            shown['next'].split('\n'), ['The check has room.', 'Enough', 'The night has none.', 'Not enough']
        )
        self.assertIn('No monthly check', planned['next'])
        # Before the first measurement each panel says when there will be one.
        self.assertIn('Not measured yet', new['measured'])
        self.assertIn('Not known yet', new['next'])

    def test_the_alerts_about_space_open_the_storage_guide(self):
        alerts = [
            {'id': f'{kind}:media_hdd', 'level': 'warning', 'title': kind, 'detail': 'x'}
            for kind in ('space-soon', 'room-next')
        ]
        issues = page(('issueDetails', status(alerts=alerts)))[0]
        self.assertEqual([i['guide'] for i in issues], ['storage', 'storage'])


if __name__ == '__main__':
    unittest.main()
