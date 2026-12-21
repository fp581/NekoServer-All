"""The dashboard's RESTORE TRIED answer needs a witnessed restore test for every kind of
data the server backs up (photos, Nextcloud files, music, app state, host settings),
read from each backup row's own list (collect.rs restore_tests, the one place that says
which restore tests each backup needs)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NODE = shutil.which('node')


def restore_tried(backups, passed, said=None, nests=()):
    """Run the dashboard's own restoreTried on a status with these rows, each test in
    `passed` said "seen" by the collector (collect.rs restore_said) and the others as in
    `said`. The acceptance checklist's own status says nothing: it is "unknown" here."""
    app = (ROOT / 'dashboard/app.js').read_text()
    helpers = '\n'.join(
        re.search(rf'^const {name} = .*$', app, re.MULTILINE).group(0) for name in ('list', 'values', 'object')
    )
    names = re.search(r'^const RESTORE_NAMES = \{.*?\};', app, re.MULTILINE | re.DOTALL).group(0)
    how = '\n'.join(
        re.search(rf'^const {name} =\n.*?;$', app, re.MULTILINE | re.DOTALL).group(0)
        for name in ('RESTORE_HOW', 'NEST_RESTORE_HOW')
    )
    func = re.search(r'^function restoreTried\(s\) \{.*?^\}', app, re.MULTILINE | re.DOTALL).group(0)
    status = {
        'backups': backups,
        'acceptance': {'status': 'unknown', 'manual_checks': []},
        'restore_said': {**{i: 'seen' for i in passed}, **(said or {})},
        'nest': {'backups': [{'id': n} for n in nests]},
    }
    script = f'{helpers}\n{names}\n{how}\n{func}\nconsole.log(JSON.stringify(restoreTried({json.dumps(status)})));'
    return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)


def row(key, restore):
    """A backup row as the collector writes it (collect.rs backups)."""
    return {'id': key, 'status': 'pass', 'restore': restore}


def rust_restore_tests():
    """Every restore test the collector can ask for (collect.rs restore_tests)."""
    source = (ROOT / 'runtime/src/collect.rs').read_text()
    start = source.index('fn restore_tests(')
    return set(re.findall(r'"([a-z_]+_restore)"', source[start : source.index('\n}\n', start)]))


@unittest.skipUnless(NODE, 'node is not installed')
class RestoreTriedTests(unittest.TestCase):
    def test_nextcloud_only_asks_for_a_nextcloud_restore_not_photos(self):
        backups = [row('external', ['cloud_restore'])]
        result = restore_tried(backups, [])
        self.assertIn('Nextcloud files', result['words'])
        self.assertNotIn('photos', result['words'])
        self.assertEqual(restore_tried(backups, ['cloud_restore'])['result'], ['pass', 'Yes'])

    def test_not_yet_says_how_to_try_a_restore_and_record_it(self):
        # The words say how to try a restore, and that one done with the recovery menu counts
        # only once it is recorded.
        backups = [row('archive', ['independent_restore']), row('external', ['independent_restore', 'cloud_restore'])]
        for passed in ([], ['independent_restore']):
            words = restore_tried(backups, passed)['words']
            self.assertIn('sudo bash install.sh --recover', words)
            self.assertIn('acceptance.py --profile full --save --manual', words)

    def test_music_backup_needs_its_own_restore_test(self):
        backups = [row('music', ['music_restore'])]
        self.assertEqual(restore_tried(backups, [])['result'][0], 'needs_setup')
        self.assertIn('music', restore_tried(backups, [])['words'])

    def test_photos_and_nextcloud_on_one_usb_need_both(self):
        backups = [
            row('external', ['independent_restore', 'cloud_restore']),
            row('archive', ['independent_restore']),
            row('database', ['independent_restore']),
        ]
        partly = restore_tried(backups, ['independent_restore'])
        self.assertEqual(partly['result'], ['warning', '1 of 2'])
        self.assertIn('Not tested yet: Nextcloud files', partly['words'])
        self.assertEqual(restore_tried(backups, ['independent_restore', 'cloud_restore'])['result'], ['pass', 'Yes'])

    def test_a_restore_that_did_not_work_shows_as_failed_and_says_so(self):
        backups = [row('archive', ['independent_restore']), row('applications', ['app_restore'])]
        result = restore_tried(backups, ['independent_restore'], {'app_restore': 'not_working'})
        self.assertEqual(result['result'][0], 'fail')
        self.assertIn('did not work: apps', result['words'])
        self.assertIn('Tested: photos', result['words'])

    def test_later_or_nothing_said_is_not_tested_yet(self):
        backups = [row('archive', ['independent_restore'])]
        for said in ({'independent_restore': 'later'}, {'independent_restore': None}, {}):
            with self.subTest(said=said):
                self.assertEqual(restore_tried(backups, [], said)['result'][0], 'needs_setup')

    def test_a_paired_family_nest_is_a_restore_to_try_of_its_own(self):
        backups = [row('archive', ['independent_restore'])]
        # Not paired: nothing to try at a nest.
        self.assertEqual(restore_tried(backups, ['independent_restore'])['result'], ['pass', 'Yes'])
        waiting = restore_tried(backups, ['independent_restore'], nests=['first'])
        self.assertEqual(waiting['result'], ['warning', '1 of 2'])
        self.assertIn('Not tested yet: Family Nest', waiting['words'])
        self.assertIn('Restore files card on the Family Nest page', waiting['words'])
        tried = restore_tried(backups, ['independent_restore', 'nest_restore'], nests=['first'])
        self.assertEqual(tried['result'], ['pass', 'Yes'])
        self.assertIn('Family Nest', tried['words'])
        failed = restore_tried(backups, ['independent_restore'], {'nest_restore': 'not_working'}, nests=['first'])
        self.assertEqual(failed['result'][0], 'fail')
        self.assertIn('did not work: Family Nest', failed['words'])
        # Only a nest paired, no other backup: still something to try.
        self.assertEqual(restore_tried([], [], nests=['first'])['result'][0], 'needs_setup')

    def test_every_restore_test_is_on_the_checklist(self):
        import acceptance

        modules = {'photos', 'photo_backup', 'music_backup', 'app_backup', 'host_backup', 'nextcloud'}
        listed = {
            row['id']
            for row in acceptance.manual_tests(
                modules, {'photos': {'deploy_immich': True}, 'nextcloud': {'enabled': True}}
            )
        }
        wanted = rust_restore_tests()
        self.assertGreaterEqual(len(wanted), 5)
        self.assertLessEqual(wanted, listed)


@unittest.skipUnless(NODE, 'node is not installed')
class BackupIssuesTests(unittest.TestCase):
    def issues(self, backups, units=False):
        app = (ROOT / 'dashboard/app.js').read_text()
        pieces = [
            re.search(rf'^const {name} = .*$', app, re.MULTILINE).group(0)
            for name in ('numeric', 'list', 'values', 'object', 'text', 'severity', 'COPIES_NOTHING')
        ]
        for name in ('JOB_UNITS', 'LABELS'):
            pieces.append(re.search(rf'^const {name} = \{{.*?\}};', app, re.MULTILINE | re.DOTALL).group(0))
        for name in ('backupIssues', 'backupJobIssues', 'backupScheduleOff', 'jobUnit', 'onDemand'):
            pieces.append(re.search(rf'^function {name}\(.*?^\}}', app, re.MULTILINE | re.DOTALL).group(0))
        script = (
            f'const units = {json.dumps(units)};\n'
            + '\n'.join(pieces)
            + f'''
const jobLabel = () => '', guideFor = () => '';
const rows = []; backupIssues({{backups: {json.dumps(backups)}}}, (id, title, d, g, l, unit) => rows.push(units ? [id, unit] : id));
console.log(JSON.stringify(rows));'''
        )
        return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)

    def test_a_switched_off_backup_is_not_an_issue(self):
        rows = [
            {
                'id': 'archive',
                'name': 'Photo archive',
                'status': 'disabled',
                'last_success': 1.0,
                'timer': {'installed': False, 'active': False},
            }
        ]
        self.assertEqual(self.issues(rows), [])
        rows[0]['status'] = 'pass'
        self.assertEqual(self.issues(rows), ['timer:archive'])

    def test_the_log_commands_name_the_service_that_ran(self):
        """With weekly photo backups the archive job runs as the database copy's service, and
        an upgrade as nekoserver-upgrade@<release>: the page names the service that really
        ran, so its log commands show the right logs."""
        failed = {'status': 'fail', 'timer': {}, 'last_success': 1.0}
        rows = [
            {**failed, 'id': 'archive', 'unit': 'nekoserver-immich-db-backup.service'},
            {**failed, 'id': 'upgrade', 'unit': 'nekoserver-upgrade@v0.45.8Beta.service'},
            {**failed, 'id': 'updates'},
            {**failed, 'id': 'host', 'unit': 'ssh.service; reboot'},
        ]
        self.assertEqual(
            [row for row in self.issues(rows, units=True) if row[0].startswith('job:')],
            [
                ['job:archive', 'nekoserver-immich-db-backup.service'],
                ['job:upgrade', 'nekoserver-upgrade@v0.45.8Beta.service'],
                ['job:updates', 'nekoserver-updates.service'],
                ['job:host', 'nekoserver-host-backup.service'],
            ],
        )

    def test_the_system_updates_are_no_backup(self):
        """The system updates copy nothing: their failure is no backup to look at, their guide
        is the updates one, and while they run an app that stops may be expected."""
        app = (ROOT / 'dashboard/app.js').read_text()
        pieces = [
            re.search(rf'^const {name} = .*?;$', app, re.MULTILINE | re.DOTALL).group(0)
            for name in (
                'STORAGE_ISSUE',
                'UPDATE_JOBS',
                'ALERT_GUIDES',
                'APP_STOPPING_JOBS',
                'NOT_BACKUPS',
                'COPIES_NOTHING',
            )
        ]
        for name in ('guideFor', 'copyJobs'):
            pieces.append(re.search(rf'^function {name}\(.*?^\}}', app, re.MULTILINE | re.DOTALL).group(0))
        script = (
            '\n'.join(pieces)
            + """
const job = {id: 'system_updates', status: 'fail'};
console.log(JSON.stringify([guideFor('job:system_updates'), copyJobs([job]).length,
  NOT_BACKUPS.has(job.id), APP_STOPPING_JOBS.has(job.id)]));"""
        )
        out = subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ['updates', 0, True, True])


def backup_badge(job):
    """Run the dashboard's own backupBadge on one backup row (badge and the label stubbed)."""
    app = (ROOT / 'dashboard/app.js').read_text()
    func = re.search(r'^function backupBadge\(job, fresh\) \{.*?^\}', app, re.MULTILINE | re.DOTALL).group(0)
    stubs = (
        "const badge = (s, l) => [s, l];\nconst numeric = v => typeof v === 'number';\nconst jobLabel = j => 'Failed';"
    )
    script = f'{stubs}\n{func}\nconsole.log(JSON.stringify(backupBadge({json.dumps(job)}, true)));'
    return json.loads(subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(NODE, 'node is not installed')
class UsbAwayCardTests(unittest.TestCase):
    """The USB drive left unplugged for the weekly copy is a warning saying so (collect.rs
    usb_away), on the alert and on the backup's card alike, never an urgent "Failed"."""

    def test_the_card_says_the_usb_drive_was_not_plugged_in(self):
        away = {'id': 'external', 'status': 'fail', 'usb_away': True, 'timer': {'installed': True}}
        self.assertEqual(backup_badge(away), ['warning', 'USB drive not plugged in'])
        other = {'id': 'external', 'status': 'fail', 'timer': {'installed': True}}
        self.assertEqual(backup_badge(other), ['fail', 'Failed'])

    def test_a_job_without_a_timer_says_how_its_first_run_went(self):
        # An upgrade has no timer and no success yet: running or failed is said, not "Not set up".
        self.assertEqual(backup_badge({'id': 'upgrade', 'status': 'fail'}), ['fail', 'Failed'])
        self.assertEqual(backup_badge({'id': 'upgrade', 'status': 'unknown'}), ['unknown', 'Not set up'])


if __name__ == '__main__':
    unittest.main()
