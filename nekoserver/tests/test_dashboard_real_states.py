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

    def test_an_app_stopped_by_a_job_says_this_may_be_expected(self):
        # While a job that stops or restarts the apps runs (the update night, the backups, the
        # monthly check, an upgrade), an app's alert says this may be expected, not only
        # "Jellyfin needs attention: restart it".
        alert = {'id': 'app:jellyfin', 'level': 'warning', 'title': 'Jellyfin needs attention', 'detail': 'Restart it.'}
        for job, said in (
            ('updates', True),
            ('applications', True),
            ('maintenance', True),
            ('upgrade', True),
            ('music', False),
        ):
            with self.subTest(job=job):
                backups = [{'id': job, 'name': job, 'status': 'running'}]
                issues = page(('issueDetails', status(alerts=[alert], backups=backups)))[0]
                detail = next(i['detail'] for i in issues if i['id'] == 'app:jellyfin')
                self.assertEqual('this may be expected' in detail, said, detail)
                # Restart app is refused while the job runs: its advice is left out then.
                self.assertEqual('Restart' not in detail, said, detail)

    def test_a_job_that_pauses_one_app_plays_down_only_that_apps_alert(self):
        # The Immich database copy pauses only Immich, the weekly USB copy only Nextcloud.
        for job, app in (('database', 'immich'), ('external', 'nextcloud')):
            alerts = [{'id': f'app:{a}', 'level': 'warning', 'title': a, 'detail': 'x'} for a in (app, 'jellyfin')]
            backups = [{'id': job, 'name': job, 'status': 'running'}]
            issues = page(('issueDetails', status(alerts=alerts, backups=backups)))[0]
            said = {i['id']: 'this may be expected' in i['detail'] for i in issues}
            self.assertEqual((said[f'app:{app}'], said['app:jellyfin']), (True, False), job)


if __name__ == '__main__':
    unittest.main()
