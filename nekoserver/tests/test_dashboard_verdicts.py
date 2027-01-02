"""The dashboard's own verdicts (dashboard/app.js), run in node: a checksum result rests
on the monthly full check, a complete server check stays complete when it is a day old,
and the fan speed slider never goes below the control service's floor."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import subprocess
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
APP = (ROOT / 'dashboard/app.js').read_text() if (ROOT / 'dashboard/app.js').exists() else ''


def words_block():
    """The page's "words for people" helpers (filled, counted, listed ...), as one piece."""
    start = APP.index('/* ---------- words for people ----------')
    return APP[start : APP.index('/* ---------- end of words for people ---------- */')]


def pieces(consts=(), objects=(), functions=()):
    found = [words_block()]
    found += [re.search(rf'^const {name} = .*$', APP, re.MULTILINE).group(0) for name in consts]
    found += [re.search(rf'^const {name} = \{{.*?\}};', APP, re.MULTILINE | re.DOTALL).group(0) for name in objects]
    found += [function(name) for name in functions]
    return '\n'.join(found)


def function(name):
    """The whole function, by counting braces from its start."""
    start = re.search(rf'^function {name}\(', APP, re.MULTILINE).start()
    depth = 0
    for at in range(APP.index('{', start), len(APP)):
        depth += {'{': 1, '}': -1}.get(APP[at], 0)
        if depth == 0:
            return APP[start : at + 1]
    raise ValueError(name)


def run(code):
    prelude = 'const nowSeconds = () => Date.now() / 1000;\nconst ago = at => String(at);\n'
    return json.loads(subprocess.run([NODE, '-e', prelude + code], capture_output=True, text=True, check=True).stdout)


def file_check_code():
    """The page's own code for a copy's file check and for the tile that sums them up."""
    functions = ('integrityBad', 'checkDated', 'checkOverdue', 'sentences', 'localTime', 'usbCheckWhen')
    standings = APP[APP.index('/* Where one copy') : APP.index('/* Each backup row names the witnessed')]
    return '\n'.join(
        [
            pieces(('numeric', 'count', 'text', 'INTEGRITY_MAX_AGE'), ('LABELS',), functions),
            standings,
            pieces(objects=('FILE_CHECK_RESULTS',), functions=('integrityResult',)).removeprefix(words_block()),
        ]
    )


@unittest.skipUnless(NODE, 'node is not installed')
class ChecksumVerdictTests(unittest.TestCase):
    def verdicts(self, row):
        return run(
            file_check_code()
            + f'\nconst row = {json.dumps(row)};\nconsole.log(JSON.stringify([filesIntact([row]), integrityResult(row).label]));'
        )

    def test_a_copy_on_another_drive_is_not_checked_yet(self):
        row = {'id': 'archive', 'at': None, 'full_at': None, 'damaged': 0, 'unverified': 0, 'elsewhere': True}
        self.assertEqual(self.verdicts(row), [['unknown', 'Not checked yet'], 'Not checked yet'])

    def test_a_backup_that_is_not_on_the_drive_in_use_is_never_shown_as_completed(self):
        """The media drive was replaced: the collector says the last backup is elsewhere, and the
        card, the tile and Getting started say it, never "Completed" nor "Not run yet"."""
        timer = {'installed': True, 'active': True, 'known': True, 'next_run_at': time.time() + 3600}
        job = {'id': 'host', 'name': 'Server settings backup', 'status': 'unknown', 'last_success': None}
        job |= {'timer': timer, 'earlier': {'at': 5, 'replaced': True}}
        code = (
            pieces(
                (
                    'numeric',
                    'text',
                    'object',
                    'list',
                    'NOT_RUN_YET',
                    'NOT_ON_THIS_DRIVE',
                    'WORST_FIRST',
                    'COPIES_NOTHING',
                ),
                ('LABELS',),
                ('firstOf', 'joined', 'backupElsewhere', 'jobLabel', 'lastElsewhere', 'lastCompleted', 'firstRun')
                + ('noCopyYet', 'copyJobs', 'jobStanding', 'backupScheduleOff', 'onDemand', 'copyJobListed')
                + ('backupsVerdict', 'backupTroubles', 'quietBackups', 'scheduleOffWords'),
            )
            + '\n'
            + APP[APP.index('const JOB_STANDINGS = [') : APP.index('function jobStanding(')]
            + f'\nconst job = {json.dumps(job)};\n'
            + 'console.log(JSON.stringify([jobLabel(job), lastCompleted(job), firstRun(job), noCopyYet([job]), '
            + "backupsVerdict([job, job]), lastCompleted({ ...job, earlier: { at: 5, replaced: false } })]));"
        )
        self.assertEqual(
            run(code),
            [
                'No backup on this drive yet',
                'The last completed backup was 5, on a drive that is no longer in use.',
                False,
                False,
                ['warning', '2 backups are not on the drive in use yet'],
                'The last completed backup was 5, but it is not on this drive.',
            ],
        )

    def test_a_quick_run_alone_is_not_shown_as_matching(self):
        now = time.time()
        row = {
            'id': 'usb_photos',
            'at': now,
            'full_at': None,
            'damaged': 0,
            'both_damaged': 0,
            'disagree': 0,
            'missing': 0,
            'unverified': 0,
        }
        intact, label = self.verdicts(row)
        self.assertEqual(intact[0], 'unknown')
        self.assertNotEqual(label, 'Passed')

    def test_matches_rests_on_the_full_check_date(self):
        now = time.time()
        row = {
            'id': 'archive',
            'at': now,
            'full_at': now - 3 * 86400,
            'damaged': 0,
            'both_damaged': 0,
            'disagree': 0,
            'missing': 0,
            'unverified': 0,
        }
        self.assertEqual(self.verdicts(row), [['pass', 'All checked files match'], 'Passed'])
        # One that passed beside one never checked: the tile says how many, not "none yet".
        code = file_check_code() + f'\nconst row = {json.dumps(row)};\nconst never = {{...row, full_at: null}};'
        both = run(code + '\nconsole.log(JSON.stringify(filesIntact([row, never])));')
        self.assertEqual(both, ['unknown', '1 of 2 copies passed'])
        # A fresh quick run does not hide that the last full check is two months old.
        row['full_at'] = now - 60 * 86400
        self.assertEqual(self.verdicts(row)[0][0], 'stale')

    def words(self, row, monthly_at):
        return run(
            file_check_code()
            + f'\nconsole.log(JSON.stringify(integrityResult({json.dumps(row)}, {json.dumps(monthly_at)}).words));'
        )

    def test_a_usb_drive_plugged_in_only_for_the_weekly_copy_is_told_when_to_plug_it_in(self):
        """A USB drive plugged in only for the weekly copy is never there for the monthly full
        check, so its row is overdue after 35 days. The advice names the next run itself,
        since "the night of the 1st" reads as the evening, while the check runs early that
        morning (02:30 by default)."""
        now = time.time()
        row = {'id': 'usb_photos', 'at': now, 'full_at': now - 40 * 86400, 'unverified': 0}
        at = now + 5 * 86400
        said = self.words(row, at)
        self.assertNotIn('night of the 1st', said)
        expected = run(pieces(functions=('localTime',)) + f'\nconsole.log(JSON.stringify(localTime({at})));')
        self.assertIn('only if it is connected when the monthly check runs. The next one is on ' + expected + '.', said)
        # No timer to read: the day and part of the day are said.
        self.assertIn('early on the 1st of each month.', self.words(row, None))
        # Never checked yet: the same advice. The HDD's own copy needs none.
        self.assertIn('The next one is on', self.words(dict(row, full_at=None), at))
        self.assertNotIn('USB', self.words(dict(row, id='archive'), at))


@unittest.skipUnless(NODE, 'node is not installed')
class ServerCheckIssueTests(unittest.TestCase):
    def issues(self, acceptance):
        code = pieces(consts=('ACCEPTANCE_RECHECK', 'CHECK_TO_DO'), functions=('acceptanceIssue',))
        return run(
            code + f'\nconst rows = []; acceptanceIssue({json.dumps(acceptance)}, (id, title) => rows.push(title));'
            '\nconsole.log(JSON.stringify(rows));'
        )

    def test_a_complete_check_a_day_old_needs_nothing(self):
        self.assertEqual(self.issues({'status': 'stale', 'generated_at': time.time() - 2 * 86400}), [])
        self.assertEqual(self.issues({'status': 'complete', 'generated_at': time.time()}), [])

    def test_a_recheck_is_suggested_after_a_month(self):
        self.assertEqual(
            self.issues({'status': 'stale', 'generated_at': time.time() - 40 * 86400}), ['Time to recheck your server']
        )

    def test_a_failed_check_asks_to_finish_one_still_to_do_is_getting_started(self):
        # A check not done yet is Home's "Getting
        # started" note (gettingStarted), not an item to review.
        self.assertEqual(self.issues({'status': 'failed'}), ['Your server check failed'])
        for status in ('pending', 'unknown', 'outdated'):
            self.assertEqual(self.issues({'status': status}), [], status)


@unittest.skipUnless(NODE, 'node is not installed')
class AppIssueTests(unittest.TestCase):
    def test_an_unanswered_reading_or_a_starting_app_needs_no_look(self):
        code = pieces(consts=('APP_OK',), functions=('appState', 'appStateLabel', 'stoppedOnPurpose', 'appIssues'))
        stubs = (
            "const text = (v, d) => v || d; const LABELS = {}; const severity = c => c;\n"
            'const serverApps = s => s.apps; const appSpec = (id, app) => ({name: app.name});\n'
        )
        apps = [
            {'id': 'immich', 'name': 'Immich', 'state': 'unknown'},
            {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'running', 'health': 'starting'},
            {'id': 'seerr', 'name': 'Seerr', 'state': 'exited'},
            # It waits for the person: its one alert, from the server, says what for.
            {'id': 'qbittorrent', 'name': 'qBittorrent', 'state': 'created', 'waits_for': 'vpn', 'held': True},
        ]
        rows = run(
            stubs + code + f'\nconst rows = []; appIssues({{apps: {json.dumps(apps)}}}, id => rows.push(id));'
            '\nconsole.log(JSON.stringify(rows));'
        )
        self.assertEqual(rows, ['app:seerr'])


@unittest.skipUnless(NODE, 'node is not installed')
class FanSliderTests(unittest.TestCase):
    def test_a_fixed_speed_is_never_shown_below_the_floor(self):
        code = pieces(
            consts=('numeric', 'list', 'values', 'object', 'text', 'MAX_CURVE_SENSORS', 'FAN_FLOOR'),
            objects=('PRESETS',),
            functions=('firstOf', 'clamp', 'curveSensors', 'savedHysteresis', 'draftFrom'),
        )
        result = run(code + "\nconsole.log(JSON.stringify(draftFrom({mode: 'fixed', fixed: 5}, []).fixed));")
        self.assertEqual(result, 20)
        # The slider starts at the fan's floor or "Never slower than", whichever is higher
        # (test_dashboard_page checks fixedFloor and raiseFixed themselves).
        self.assertIn("rangeField(\n    'Speed',\n    fixedFloor(card.draft, card.floor),\n    100,", APP)


if __name__ == '__main__':
    unittest.main()
