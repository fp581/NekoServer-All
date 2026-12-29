"""dashboard/app.js run in Node against a stand-in page (skipped without Node): what the
page lists as needing attention, how it reads backup checksums and app states."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent / 'dashboard_harness.mjs'
ROOT = HARNESS.parents[1]
NODE = shutil.which('node')


def page(*calls, zone=None):
    """Answers of the page's own functions, one per (name, argument) call; `zone` is the
    time zone the stand-in browser is in."""
    env = {**os.environ, 'TZ': zone} if zone else None
    result = subprocess.run(
        [NODE, str(HARNESS), json.dumps(calls)], capture_output=True, text=True, timeout=60, check=True, env=env
    )
    return json.loads(result.stdout)


def marks(name, argument):
    """The keys of the controls and the fixed names of the parts that one page call shows,
    all together: what a test checks in place of the words, so a rewording keeps the check."""
    (each,) = page(('marksOf', [name, argument]))
    return {mark for node in each for mark in node['keys'] + node['parts']}


def marks_each(name, argument):
    """As marks, one set for each element the call showed, in the order it showed them."""
    (each,) = page(('marksOf', [name, argument]))
    return [set(node['keys'] + node['parts']) for node in each]


def status(**parts):
    return {
        'format': 'neko-dashboard-v1',
        'generated_at': time.time(),
        'version': 'x',
        'acceptance': {'status': 'complete'},
        **parts,
    }


@unittest.skipUnless(NODE, 'node is not installed')
class DashboardPageTests(unittest.TestCase):
    def test_the_lights_panel_says_why_there_is_nothing_to_set(self):
        off = {'status': 'disabled', 'devices': []}
        no_openrgb = {'status': 'not_available', 'missing': 'openrgb', 'devices': []}
        no_proxy = {'status': 'not_available', 'missing': 'systemd-socket-proxyd', 'devices': []}
        switched_off, fans_off, debian, no_systemd_proxy = page(
            ['lightState', {'lights': off, 'fans': {'enabled': True}}],
            ['lightState', {'lights': off, 'fans': {'enabled': False}}],
            ['lightState', {'lights': no_openrgb, 'fans': {'enabled': True}}],
            ['lightState', {'lights': no_proxy, 'fans': {'enabled': True}}],
        )
        self.assertEqual(switched_off[1], 'Off')
        self.assertIn('switched off in setup', switched_off[2])
        self.assertIn('"rgb": false', switched_off[2])
        # Lighting needs fan control: with that off, the setting to change is the other one.
        self.assertIn('"fan_control": false', fans_off[2])
        self.assertNotIn('"rgb"', fans_off[2])
        self.assertEqual(debian[1], 'Not available')
        self.assertEqual(
            debian[2],
            'RGB lighting is switched on in setup, but this server’s Linux doesn’t offer OpenRGB, the program that '
            'controls the lights. So there is nothing to set here.',
        )
        self.assertIn('systemd-socket-proxyd', no_systemd_proxy[2])

    def test_the_system_tab_says_which_system_updates_nekoserver_installs(self):
        both, weekly, monthly, none, unknown = page(
            ('systemUpdatesNote', {'security_weekly': True, 'all_monthly': True}),
            ('systemUpdatesNote', {'security_weekly': True, 'all_monthly': False}),
            ('systemUpdatesNote', {'security_weekly': False, 'all_monthly': True}),
            ('systemUpdatesNote', {'security_weekly': False, 'all_monthly': False}),
            ('systemUpdatesNote', {}),
        )
        self.assertTrue(both.startswith('NekoServer installs security updates on the weekly update night, and all'))
        self.assertIn('"system_updates_monthly": false', weekly)
        self.assertIn('"security_updates": false', monthly)
        self.assertTrue(none.startswith('NekoServer does not install Linux updates'))
        self.assertEqual(unknown, both, 'on unless switched off, as the nights decide')
        for said in (both, weekly, monthly):
            self.assertNotIn('later release', said)

    def test_the_system_tab_says_a_whole_system_linux_has_no_weekly_security_updates(self):
        # On Arch or openSUSE Tumbleweed the weekly night installs nothing, and the monthly
        # one only after a snapshot the boot menu can start.
        on = {'security_weekly': True, 'all_monthly': True, 'rolling': True}
        rolling, rolling_off, no_menu = page(
            ('systemUpdatesNote', {**on, 'boot_snapshots': True}),
            ('systemUpdatesNote', {**on, 'all_monthly': False, 'boot_snapshots': True}),
            ('systemUpdatesNote', on),
        )
        self.assertTrue(rolling.startswith('This Linux only updates as a whole'))
        self.assertNotIn('installs security updates', rolling)
        self.assertIn('snapshot of the system drive', rolling)
        self.assertIn('does not install Linux updates', rolling_off)
        # The boot-menu snapshot is the way back after a bad system update, and is said.
        self.assertIn('OS recovery backup: that snapshot, taken before each month’s Linux updates', rolling)
        self.assertIn('OS recovery backup: NekoServer has not made one yet', rolling_off)
        # Without a snapshot the boot menu can start, none is taken, and none is promised.
        self.assertIn('OS recovery backup: NekoServer has not made one yet', no_menu)

    def test_the_system_tab_says_centos_stream_gets_its_security_fixes_monthly(self):
        centos, centos_off = page(
            ('systemUpdatesNote', {'security_weekly': True, 'all_monthly': True, 'centos': True}),
            ('systemUpdatesNote', {'security_weekly': True, 'all_monthly': False, 'centos': True}),
        )
        self.assertNotIn('installs security updates on the weekly', centos)
        self.assertIn('security fixes included, on the monthly night', centos)
        self.assertIn('Update Linux yourself', centos_off)

    def test_each_waiting_version_says_when_it_really_installs(self):
        # The update night installs one version: the one you chose, else the newest that
        # has waited long enough. Only that one says it installs, and never on a past date.
        now, day = 1_800_000_000, 86400
        old = {'version': '10.11.2', 'first_seen': now - 9 * day, 'installs_from': now - 2 * day}
        older = {'version': '10.11.1', 'first_seen': now - 12 * day, 'installs_from': now - 5 * day}
        new = {'version': '10.11.3', 'first_seen': now - 2 * day, 'installs_from': now + 5 * day}
        said = page(
            ('waitingWhen', {'waiting': [new, old, older], 'now': now}),
            ('waitingWhen', {'waiting': [{**new, 'approved': True}, old], 'now': now}),
        )
        self.assertEqual(said[0][1], 'has waited long enough: installs at the next update night')
        self.assertEqual(said[0][2], 'a newer version that has waited long enough installs instead')
        self.assertTrue(said[0][0].startswith('installs from '))
        self.assertEqual(
            said[1],
            [
                'installs at the next update night (you chose it)',
                'won’t install automatically (you chose another version for the next update night)',
            ],
        )
        self.assertIn(
            'updating or upgrading your apps and NekoServer needs your PIN', (ROOT / 'dashboard/app.js').read_text()
        )
        # A new major version never installs by itself: the newest one of the same major does.
        major = {**old, 'version': '11.0.0', 'first_seen': now - 8 * day, 'major': True}
        [said] = page(('waitingWhen', {'waiting': [major, old], 'now': now}))
        self.assertEqual(
            said,
            [
                'a new major version: it installs only when you choose it (read What changed first)',
                'has waited long enough: installs at the next update night',
            ],
        )

    def test_a_part_beside_the_apps_has_no_snapshot_and_no_update_now(self):
        # Tailscale, rest-server and Ollama are checked and put back to their previous
        # image (maintenance/parts.rs): no snapshot is taken, and Update now is not offered.
        waiting = {'version': '1.106.6', 'sig': 'ab12cd34ef56ab78', 'first_seen': 1, 'installs_from': 2}
        part, app = page(
            ('updateCard', {'app': 'tailscale', 'installed': '1.104.7', 'waiting': [waiting], 'history': {}}),
            ('updateCard', {'app': 'jellyfin', 'installed': '10.11.2', 'waiting': [waiting], 'history': {}}),
        )
        self.assertIn('Tailscale (Family Nest’s machines)', part)
        # Waited long enough: it installs that night anyway, so that choice is not offered again.
        self.assertNotIn('Install at the next update night', part)
        self.assertNotIn('Install at the next update night', app)
        self.assertNotIn('Update now', part)
        self.assertNotIn('snapshot', part)
        self.assertIn('Update now', app)
        self.assertIn('No snapshot yet', app)
        # The same by the button's key and the line's part, whatever their words.
        tailscale = {'app': 'tailscale', 'installed': '1.104.7', 'waiting': [waiting], 'history': {}}
        jellyfin = {'app': 'jellyfin', 'installed': '10.11.2', 'waiting': [waiting], 'history': {}}
        self.assertFalse({'update-now:tailscale', 'last-snapshot'} & marks('updateCard', tailscale))
        self.assertLessEqual({'update-now:jellyfin', 'last-snapshot'}, marks('updateCard', jellyfin))

    def test_the_temperatures_badge_counts_the_temperatures_shown(self):
        # The count above the temperatures counts temperatures only (not fans or voltages),
        # and a probe with no reading is not listed on the Fans page.
        one = [{'kind': 'temperature', 'label': 'CPU', 'value': 45}]
        said = page(
            ('sensorBadge', {'live': {'generated_at': 1}, 'temps': one, 'fresh': True}),
            ('temperatureName', {'label': 'AUXTIN', 'chip': 'nct6798', 'value': None}),
            ('temperatureName', {'label': 'CPUTIN', 'chip': 'nct6798', 'value': 45.5}),
        )
        self.assertEqual(said[0], ['neutral', '1 temperature'])
        self.assertEqual(said[1:], ['AUXTIN · nct6798 (no reading)', 'CPUTIN · nct6798'])
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("sensorBadge({ live, temps, fresh: liveFresh() })", source)

    def test_one_of_something_is_said_in_the_singular(self):
        # Counts are worded in the singular for one: "1 day ago", "1 output".
        now = time.time()
        one = {'fans': {'inventory': {'outputs': [{'id': 'a'}]}}}
        two = {'fans': {'inventory': {'outputs': [{'id': 'a'}, {'id': 'b'}]}}}
        said = page(
            ('ago', now - 86400 - 600),
            ('ago', now - 3 * 86400),
            ('outputsBadge', one),
            ('outputsBadge', two),
        )
        self.assertEqual(said, ['1 day ago', '3 days ago', ['neutral', '1 output'], ['neutral', '2 outputs']])
        source = (ROOT / 'dashboard/app.js').read_text()
        for counted in ("' threads'", "' lights'"):
            self.assertNotIn(counted, source)  # counted with plural() too

    def test_lists_of_words_are_shown_not_dropped(self):
        # Lists of words go through `words`, not `list`: `list` keeps objects (rows) only,
        # so a restart's reasons (such as an update that restarts Docker) would vanish.
        answers = page(
            ('words', ['Docker (every app restarts)', 3, '', {'x': 1}, None]),
            ('words', None),
            ('arrayShown', {'name': 'md0', 'holds_names': ['Apps drive', 'Media drive']}),
        )
        self.assertEqual(answers, [['Docker (every app restarts)'], [], 'md0 (Apps drive, Media drive)'])
        source = (ROOT / 'dashboard/app.js').read_text()
        for field in ('sys.restart_reasons', 'u.restarts', 'a.holds', 'a.holds_names'):
            self.assertIn(f'words({field})', source)
            self.assertNotIn(f'list({field})', source)

    def test_the_page_uses_nothing_newer_than_the_browsers_it_runs_in(self):
        # The page's floor is Object.hasOwn (Chrome 93, Firefox 92) and <dialog> for the PIN
        # (Firefox 98). Anything newer, such as findLast (Chrome 97, Firefox 104), would
        # break Ask Neko in the browsers between, where the page loads but sends nothing.
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('Object.hasOwn(', source)  # what the page needs to load at all
        for newer in (
            '.findLast(',
            '.findLastIndex(',
            '.toSorted(',
            '.toReversed(',
            '.toSpliced(',
            'Object.groupBy(',
            'Map.groupBy(',
            'Promise.withResolvers(',
            'Array.fromAsync(',
            '.union(',
            '.intersection(',
        ):
            self.assertNotIn(newer, source)

    def test_the_updates_page_links_each_apps_own_release_notes(self):
        answers = page(
            ('releaseNotes', {'app': 'immich', 'version': 'v2.3.1'}),
            ('releaseNotes', {'app': 'immich', 'version': 'new build of 2026-11-01'}),
            ('releaseNotes', {'app': 'jellyfin', 'version': '10.11.2'}),
            ('releaseNotes', {'app': 'unknown', 'version': 'x'}),
        )
        self.assertEqual(answers[0], 'https://github.com/immich-app/immich/releases/tag/v2.3.1')
        self.assertEqual(answers[1], 'https://github.com/immich-app/immich/releases')
        self.assertEqual(answers[2], 'https://github.com/jellyfin/jellyfin/releases')
        self.assertEqual(answers[3], '')
        # What the server sends is kept, the waiting versions listed per app.
        shown = page(('validStatus', status(waiting_updates={'settle_days': 7, 'apps': [{'app': 'immich'}, 'bad']})))
        self.assertEqual(shown[0]['waiting_updates'], {'settle_days': 7, 'apps': [{'app': 'immich'}]})
        # The buttons call the background update service, never a pull of an image.
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("appAction('update-run', { app, sig }", source)
        self.assertNotIn('docker pull', source)

    def test_app_states_come_from_health_checks_never_just_running(self):
        cases = [
            ({'state': 'exited'}, 'exited'),
            ({}, 'unknown'),
            ({'state': 'running', 'health': 'unhealthy'}, 'unhealthy'),
            ({'state': 'running', 'health': 'starting'}, 'starting'),
            ({'state': 'running', 'responding': False}, 'unresponsive'),
            ({'state': 'running', 'health': 'healthy'}, 'healthy'),
            ({'state': 'running', 'responding': True}, 'healthy'),
            ({'state': 'running'}, 'running'),
        ]
        answers = page(*[('appState', app) for app, _ in cases])
        self.assertEqual(answers, [want for _, want in cases])

    def test_checksums_match_only_with_a_recent_full_check_and_no_damage(self):
        now = time.time()
        recent = {'id': 'usb', 'full_at': now - 86400}
        answers = page(
            ('filesIntact', []),
            ('filesIntact', [recent]),
            ('filesIntact', [{**recent, 'damaged': 2, 'missing': 1}]),
            ('filesIntact', [recent, {'id': 'nas'}]),
            ('filesIntact', [{**recent, 'full_at': now - 40 * 86400}]),
            ('filesIntact', [{**recent, 'unverified': 4}]),
            ('filesIntact', [{**recent, 'full_at': now + 86400}]),
        )
        self.assertEqual(
            answers,
            [
                ['unknown', 'Not checked yet'],
                ['pass', 'All checked files match'],
                ['fail', '3 files failed the check'],
                ['unknown', '1 of 2 copies passed'],
                ['stale', 'File check overdue'],
                ['unknown', '4 files still need checking'],
                ['unknown', 'Not checked yet'],
            ],
        )

    def test_issues_list_urgent_first_and_keep_every_server_alert(self):
        [issues] = page(
            (
                'collectIssues',
                status(
                    alerts=[
                        {'id': 'backup:weekly', 'title': 'Weekly copy failed', 'level': 'warning'},
                        {'id': 'tailscale:login', 'title': 'Signed out', 'level': 'critical'},
                    ],
                    storage=[
                        {'id': 'media', 'name': 'Media', 'status': 'missing'},
                        {'id': 'ssd', 'name': 'SSD', 'status': 'mounted', 'used_percent': 95},
                    ],
                    applications=[
                        {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'running', 'health': 'unhealthy'},
                        {'id': 'immich', 'state': 'running', 'responding': True},
                    ],
                    backups=[
                        {'id': 'music', 'status': 'disabled', 'timer': {'installed': True}},
                        {'id': 'weekly', 'name': 'Weekly', 'status': 'fail'},
                    ],
                    integrity=[{'id': 'usb', 'name': 'USB', 'damaged': 1}],
                ),
            )
        )
        ids = [i['id'] for i in issues]
        levels = [i['level'] for i in issues]
        self.assertEqual(levels, sorted(levels, key=lambda level: level != 'critical'), issues)
        for wanted in ('tailscale:login', 'mount:media', 'space:ssd', 'app:jellyfin', 'integrity:usb', 'job:weekly'):
            self.assertIn(wanted, ids)
        # A server alert about a backup and the page's own finding are listed once.
        self.assertEqual(ids.count('job:weekly'), 1)
        self.assertEqual(next(i for i in issues if i['id'] == 'job:weekly')['title'], 'Weekly copy failed')
        # A switched-off backup, a working app and a finished server check need nothing.
        self.assertFalse([i for i in ids if 'music' in i or 'immich' in i or i == 'acceptance'], ids)
        self.assertEqual(
            next(i for i in issues if i['id'] == 'app:jellyfin')['title'], 'Jellyfin · Health check failed'
        )

    def test_the_upgrade_has_no_schedule_to_be_off(self):
        """The upgrade runs only when you choose it ("scheduled": false), so it is never
        listed as a switched-off schedule, never keeps the Backups page at "Not all checked",
        and its finishing is not celebrated as a backup copy."""
        off = {'installed': False, 'active': False}
        on = {'installed': True, 'active': True}
        upgrade = {
            'id': 'upgrade',
            'name': 'NekoServer upgrade',
            'status': 'pass',
            'last_success': 1000.0,
            'timer': off,
        }
        weekly = {'id': 'weekly', 'name': 'Weekly', 'status': 'pass', 'last_success': 1000.0}
        said, old, stopped = page(
            ('collectIssues', status(backups=[{**upgrade, 'scheduled': False}])),
            ('collectIssues', status(backups=[upgrade])),  # an earlier release's readings
            ('collectIssues', status(backups=[{**weekly, 'timer': off}])),
        )
        self.assertEqual(said, [])
        self.assertEqual([i['id'] for i in old], ['timer:upgrade'])
        self.assertEqual([i['id'] for i in stopped], ['timer:weekly'])  # a real schedule still is
        ok, unchecked = page(
            ('recentCopies', [{**upgrade, 'scheduled': False}, {**weekly, 'timer': on}]),
            ('recentCopies', [{**upgrade, 'scheduled': False}, {**weekly, 'timer': off}]),
        )
        self.assertEqual(ok[1], 'All recent backups worked')
        self.assertTrue(unchecked[1].startswith('Automatic backups are off for Weekly. '), unchecked)
        done = lambda at: status(backups=[{**upgrade, 'scheduled': False, 'last_success': at}])  # noqa: E731
        self.assertEqual(page(('newlyFinished', [done(1000.0), done(2000.0)])), [[None, None]])
        # The server's side of it: the row of a job with no schedule says so.
        source = (ROOT / 'runtime/src/collect.rs').read_text()
        self.assertIn('row["scheduled"] = json!(false)', source)

    def test_a_stopped_schedule_is_one_alert_not_two(self):
        """The collector calls a backup whose schedule is off "stale", with the way to switch
        it back on (collect.rs schedule_stopped): that is one problem, said once. A run that
        failed is a problem of its own, said beside it."""
        off = {'installed': True, 'active': False}
        stale = {
            'id': 'weekly',
            'name': 'Weekly',
            'status': 'stale',
            'last_success': 1000.0,
            'reason': 'Run setup again to switch its schedule back on.',
            'timer': off,
        }
        stopped, failed, late = page(
            ('issueDetails', status(backups=[stale])),
            ('issueDetails', status(backups=[{**stale, 'status': 'fail', 'reason': 'The disk is full.'}])),
            ('issueDetails', status(backups=[{**stale, 'timer': {'installed': True, 'active': True}}])),
        )
        self.assertEqual([i['id'] for i in stopped], ['timer:weekly'])
        self.assertEqual(
            stopped[0]['detail'],
            'Its schedule is missing or stopped, so no new backups are made. Run setup again to switch its schedule '
            'back on.',
        )
        self.assertEqual(sorted(i['id'] for i in failed), ['job:weekly', 'timer:weekly'])
        self.assertEqual([i['id'] for i in late], ['job:weekly'])  # overdue with its schedule on

    def test_a_schedule_paused_by_a_change_to_the_drives_is_not_off(self):
        """A change to the drives stops every schedule and starts it again at its end: the
        collector says so ("paused"), and no page calls the schedule off."""
        off = {'installed': True, 'active': False, 'known': True}
        weekly = {'id': 'weekly', 'name': 'Weekly', 'status': 'pass', 'last_success': 1000.0, 'timer': off}
        paused, stopped = page(
            ('collectIssues', status(backups=[{**weekly, 'paused': True}])),
            ('collectIssues', status(backups=[weekly])),
        )
        self.assertEqual([i['id'] for i in paused], [])
        self.assertEqual([i['id'] for i in stopped], ['timer:weekly'])

    def test_a_timer_systemd_was_too_busy_to_tell_about_is_not_off(self):
        """When systemd answers too slowly, the collector sends the timer as not known
        ("known": false). Home then lists no "schedule is off", Backups stays "All OK" and the card
        says its next run is not known, not "No schedule"."""
        unknown = {'installed': False, 'active': False, 'known': False}
        weekly = {'id': 'weekly', 'name': 'Weekly', 'status': 'pass', 'last_success': 1000.0, 'timer': unknown}
        issues, copies, card = page(
            ('collectIssues', status(backups=[weekly])), ('recentCopies', [weekly]), ('nextRun', unknown)
        )
        self.assertEqual([i['id'] for i in issues], [])
        self.assertEqual(copies[1], 'All recent backups worked')
        self.assertEqual(card, 'Next run: not known right now')

    def test_an_app_card_names_its_update_still_waiting_to_be_put_back(self):
        """An update its journal still names (left broken, tried again each hour) is the
        card's last one, not the older update before it."""
        said = page(('lastUpdate', {'result': 'unfinished', 'at': 1000.0}), ('lastUpdate', {}))
        self.assertTrue(said[0].startswith('Last update stopped half way, started '), said[0])
        self.assertEqual(said[1], '')

    def test_the_updates_page_says_a_jobs_state_in_the_pages_words(self):
        """An update night that has not run yet is said to be still to come, not "unknown"
        or "No recorded successful run"."""
        said = page(
            (
                'jobLine',
                ['Update night', {'id': 'updates', 'status': 'unknown', 'reason': 'No recorded successful run'}],
            ),
            ('jobLine', ['Last upgrade', {'id': 'upgrade', 'status': 'pass', 'last_success': 1000.0}]),
            (
                'jobLine',
                ['Last upgrade', {'id': 'upgrade', 'status': 'partial', 'last_success': 1.0, 'reason': 'Put back'}],
            ),
            ('jobLine', ['Update night', {'id': 'updates', 'status': 'fail', 'reason': 'Docker is not running'}]),
            ('jobLine', ['Last upgrade', None]),
        )
        self.assertEqual(
            said,
            [
                'Update night: not run yet',
                'Last upgrade: Completed',
                'Last upgrade: Incomplete (Put back)',
                'Update night: Failed (Docker is not running)',
                '',
            ],
        )

    def test_only_backups_in_use_say_whether_your_copies_are_fine(self):
        """Home's backup verdict counts only jobs that copy something: the update night not
        having run yet, or the music backup switched off, never keeps it from saying all
        is fine."""
        on = {'installed': True, 'active': True}
        good = {'id': 'applications', 'name': 'Apps', 'status': 'pass', 'last_success': 1000.0, 'timer': on}
        rows = [
            good,
            {'id': 'music', 'name': 'Music', 'status': 'disabled', 'timer': {'installed': False}},
            {'id': 'updates', 'name': 'Weekly app updates', 'status': 'unknown', 'timer': on},
            {'id': 'update_check', 'name': 'Daily update check', 'status': 'pass', 'last_success': 1.0, 'timer': on},
        ]
        summary, copies, issues = page(
            ('backupSummary', status(backups=rows)),
            ('recentCopies', rows),
            ('collectIssues', status(backups=rows)),
        )
        self.assertEqual((summary, copies[1]), ('All recent backups worked', 'All recent backups worked'))
        self.assertEqual(issues, [])
        # A failed update night is listed; a backup that has not run yet is not a problem.
        first = {**good, 'status': 'unknown', 'last_success': None}
        failed = {'id': 'updates', 'name': 'Weekly app updates', 'status': 'fail', 'timer': on}
        summary, issues = page(
            ('backupSummary', status(backups=[first, failed])),
            ('collectIssues', status(backups=[first, failed])),
        )
        self.assertEqual(summary, 'First backup still to come')
        self.assertEqual(sorted(i['id'] for i in issues), ['job:updates'])

    def test_a_new_server_is_getting_started_not_in_need_of_a_look(self):
        """On a new server, backups not run yet and a server check not done yet are a
        "Getting started" note, not items to review: Home stays green and the Backups tile
        says when the first run is due."""
        on = {'installed': True, 'active': True}
        new = [
            {'id': job, 'name': name, 'status': 'unknown', 'timer': {**on, 'next_run_at': at}}
            for job, name, at in (
                ('applications', 'Apps', 1_800_003_600.0),
                ('host', 'Host', 1_800_000_000.0),
                ('maintenance', 'Monthly check', 1_802_500_000.0),
            )
        ]
        fresh = status(backups=new, acceptance={'status': 'unknown'})
        issues, start, tile, copies, words = page(
            ('collectIssues', fresh),
            ('gettingStarted', fresh),
            ('backupSummary', fresh),
            ('recentCopies', new),
            ('companionWords', ['resting', fresh, []]),
        )
        self.assertEqual(issues, [])
        self.assertEqual(len(start), 2)
        self.assertTrue(start[0].startswith('Your first backups start '), start)
        self.assertEqual(start[1], 'Finish the server check in Help.')
        self.assertTrue(tile.startswith('First backup '), tile)
        self.assertEqual(copies[1], tile, 'the Backups page says what Home says')
        self.assertEqual(words[0], 'Getting started')
        self.assertEqual(words[1], 'Setup complete')
        self.assertEqual(words[2], ' '.join(start))
        # Once the backups have run and the check is done, the note goes away.
        done = status(backups=[{**j, 'status': 'pass', 'last_success': 1.0} for j in new])
        start, words = page(('gettingStarted', done), ('companionWords', ['resting', done, []]))
        self.assertEqual((start, words[:2]), ([], ['', 'No active alerts']))

    def test_both_looks_say_the_same_and_only_the_cat_look_greets(self):
        """A status reads the same in every look (WRITING.md): the hero's words are the same in
        the cat look and in Professional; only the cat look's greeting and picture are its own.
        With alerts, the most urgent one leads by its own title and the rest are counted."""
        done = status(backups=[{'name': 'app-backup', 'status': 'pass', 'last_success': 1.0}])
        issue = {'level': 'warning', 'title': 'The USB backup drive is not connected', 'detail': 'Plug it in.'}
        urgent = {'level': 'critical', 'title': 'Media drive is not connected', 'detail': 'Check it.'}
        for mood, s, issues in (
            ('resting', done, []),
            ('curious', None, []),
            ('curious', done, []),
            ('afraid', done, [issue]),
            ('afraid', done, [issue, urgent, issue]),
        ):
            cat, plain = page(('wordsIn', ['neko', mood, s, issues]), ('wordsIn', ['professional', mood, s, issues]))
            self.assertEqual(cat, plain, mood)
            self.assertFalse(any('Neko' in w for w in plain), plain)
        calm, one, three = page(
            ('wordsIn', ['professional', 'resting', done, []]),
            ('wordsIn', ['professional', 'afraid', done, [issue]]),
            ('wordsIn', ['professional', 'afraid', done, [issue, urgent, issue]]),
        )
        self.assertEqual(calm[1], 'No active alerts')
        self.assertEqual(one[1:4], ['The USB backup drive is not connected', 'Plug it in.', 'View alerts'])
        self.assertEqual(three[:4], ['Urgent', 'Media drive is not connected', '2 more alerts', 'View alerts'])
        html = (ROOT / 'dashboard/index.html').read_text()
        self.assertIn('id="hero-greeting">Welcome home.<', html)
        app = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("$('hero-greeting').hidden = professional();", app)

    def test_the_backups_page_says_that_own_folders_are_not_backed_up(self):
        html = ' '.join((ROOT / 'dashboard/index.html').read_text().split())
        self.assertIn(
            'folders you made yourself on a drive are not backed up, unless you chose them for a backup', html
        )

    def test_the_usb_copy_says_the_app_settings_come_back_too(self):
        """The weekly USB copy carries the newest app settings; its card on the Backups page
        says what the USB drive brings back after losing both drives."""
        usb, nightly = page(('backupHolds', {'id': 'external'}), ('backupHolds', {'id': 'applications'}))
        newer, comes_back = usb
        self.assertIn('the newest app settings', comes_back)
        self.assertIn('the list of app passwords', comes_back)
        self.assertIn('open with your backup password', comes_back)
        # The copy is as old as its last good run: the card says so, before anyone unplugs the drive.
        self.assertEqual(
            newer, 'Photos and files added since the last good backup are not on the USB backup drive yet.'
        )
        self.assertEqual(nightly, [])

    def test_once_backups_have_run_the_one_still_to_run_is_no_first_run(self):
        """Once backups have passed, a check still to come (such as the monthly one) does not
        make the Backups tile say "First run ..."."""
        on = {'installed': True, 'active': True}
        ran = [
            {'id': job, 'name': job, 'status': 'pass', 'last_success': 1000.0, 'timer': on}
            for job in ('archive', 'database', 'external', 'applications', 'host')
        ]
        monthly = {
            'id': 'maintenance',
            'name': 'Monthly',
            'status': 'unknown',
            'timer': {**on, 'next_run_at': 1_800_000_000.0},
        }
        s = status(backups=ran + [monthly], acceptance={'status': 'complete'})
        tile, copies, start, issues = page(
            ('backupSummary', s), ('recentCopies', ran + [monthly]), ('gettingStarted', s), ('collectIssues', s)
        )
        self.assertEqual(tile, 'Recent backups worked · 1 not run yet')
        self.assertEqual(copies, ['pass', tile])
        self.assertEqual((start, issues), ([], []))

    def test_a_server_check_still_to_do_is_no_problem_but_a_failed_one_is(self):
        for still in ('pending', 'unknown', 'outdated'):
            [issues] = page(('collectIssues', status(acceptance={'status': still})))
            self.assertEqual(issues, [], still)
        [issues] = page(('collectIssues', status(acceptance={'status': 'failed'})))
        self.assertEqual(issues, [{'id': 'acceptance', 'level': 'warning', 'title': 'Your server check failed'}])

    def test_the_fixed_speed_slider_starts_at_the_never_slower_than_floor(self):
        # The control service clamps a fixed speed to "Never slower than" (and 20 %), so the
        # slider never offers a speed the fan would not really get.
        floors = page(['fixedFloor', {'min': 35}], ['fixedFloor', {'min': 5}], ['fixedFloor', {}])
        self.assertEqual(floors, [35, 20, 20])
        raised, kept = page(['raiseFixed', {'min': 40, 'fixed': 30}], ['raiseFixed', {'min': 40, 'fixed': 60}])
        self.assertEqual(raised, {'min': 40, 'value': 40, 'fixed': 40})
        self.assertEqual(kept, {'min': 40, 'value': 60, 'fixed': 60})

    def test_a_point_is_added_where_the_chart_is_clicked_and_the_picked_one_is_removed(self):
        # "− Point" takes away the point you picked, not always the second-to-last one.
        curve = [[30, 20], [60, 60], [80, 100]]
        added, taken, same_temperature, full, picked, too_few, none = page(
            ('insertPoint', [curve, [45, 30]]),
            ('withoutPoint', [curve, 0]),
            ('insertPoint', [curve, [60, 10]]),
            ('insertPoint', [[[t, 50] for t in range(20, 100, 10)], [25, 50]]),
            ('withoutPoint', [curve, 2]),
            ('withoutPoint', [[[30, 20], [80, 100]], 0]),
            ('withoutPoint', [curve, -1]),
        )
        self.assertEqual(added, {'points': [[30, 20], [45, 30], [60, 60], [80, 100]], 'index': 1})
        self.assertEqual(taken, [[60, 60], [80, 100]])
        self.assertEqual(picked, [[30, 20], [60, 60]])
        self.assertEqual((same_temperature, full, too_few, none), (None, None, None, None))

    def test_a_curve_follows_the_hottest_temperature_and_none_when_one_is_unread(self):
        temps = [{'id': 'cpu', 'value': 55}, {'id': 'gpu', 'value': 71.5}, {'id': 'gone', 'value': None}]
        hottest, unread, one = page(
            ('curveTemperature', [['cpu', 'gpu'], temps]),
            ('curveTemperature', [['cpu', 'gone'], temps]),
            ('curveTemperature', [['cpu'], temps]),
        )
        self.assertEqual((hottest, unread, one), (71.5, None, 55))

    def test_a_saved_curve_keeps_its_sensors_and_a_save_never_sends_fan_links(self):
        # A save never sends fan links: links taken when the card was drawn would undo a
        # later Detect fans run.
        temps = [{'id': 'cpu', 'value': 50}, {'id': 'gpu', 'value': 60}]
        saved = {
            'mode': 'curve',
            'sensors': ['gpu'],
            'hysteresis': 0,
            'points': [[30, 20], [80, 100]],
            'fans': ['f1'],
            'min': 30,
        }
        [draft, new] = page(('draftFrom', [saved, temps]), ('draftFrom', [None, temps]))
        self.assertEqual((draft['sensors'], draft['hysteresis']), (['gpu'], 0))
        self.assertNotIn('fans', draft)
        self.assertEqual((new['sensors'], new['hysteresis'], new['mode']), (['cpu'], 2, 'auto'))
        draft['sensors'] = ['gpu', 'cpu']
        [setting] = page(('settingFrom', draft))
        self.assertEqual(setting['sensors'], ['gpu', 'cpu'])
        self.assertNotIn('sensor', setting)
        self.assertNotIn('fans', setting)

    def fans(self):
        return {
            'inventory': {
                'outputs': [
                    {'id': 'a', 'label': 'pwm1', 'chip': 'nct'},
                    {'id': 'b', 'label': 'pwm2', 'chip': 'nct'},
                    {'id': 'c', 'label': 'pwm3', 'chip': 'nct'},
                ],
                'fans': [{'id': 'f1', 'label': 'fan1', 'value': 900}, {'id': 'f2', 'label': 'fan2', 'value': 1200}],
                'temps': [{'id': 'cpu', 'value': 50}],
            },
            'settings': {'a': {'mode': 'fixed', 'fixed': 50, 'name': 'Front', 'fans': ['f1']}, 'c': {'name': 'Pump'}},
            'groups': {'g1': {'name': 'Case', 'outputs': ['a', 'b'], 'setting': {'mode': 'fixed', 'fixed': 50}}},
            'fan_names': {'f2': 'Rear exhaust'},
        }

    def test_groups_get_one_card_and_their_outputs_none_of_their_own(self):
        fans = self.fans()
        targets, free, own = page(
            ('fanTargets', fans), ('groupableOutputs', [fans, None]), ('groupableOutputs', [fans, 'g1'])
        )
        self.assertEqual(targets, [{'kind': 'group', 'id': 'g1'}, {'kind': 'output', 'id': 'c'}])
        self.assertEqual((free, own), (['c'], ['a', 'b', 'c']))
        states = page(
            ('groupState', ['auto', 'controlled']), ('groupState', ['controlled', 'stuck']), ('groupState', [])
        )
        self.assertEqual(states, ['controlled', 'stuck', 'auto'])

    def test_a_group_saves_for_all_its_outputs_and_copies_keep_each_name(self):
        fans = self.fans()
        draft = {
            'mode': 'fixed',
            'fixed': 70,
            'min': 25,
            'name': ' Case fans ',
            'sensors': ['cpu'],
            'points': [],
            'hysteresis': 2,
        }
        [[op, body]] = page(('saveRequest', [{'kind': 'group', 'id': 'g1'}, fans, draft]))
        self.assertEqual(op, 'fan-group')
        self.assertEqual((body['group'], body['name'], body['outputs']), ('g1', 'Case fans', ['a', 'b']))
        self.assertEqual((body['setting']['fixed'], body['setting']['name']), (70, ''))
        targets, requests = page(
            ('copyTargets', [fans, {'kind': 'output', 'id': 'c'}]),
            (
                'copyRequests',
                [fans, {'mode': 'fixed', 'fixed': 40, 'min': 20, 'name': 'Pump'}, ['group:g1', 'output:c']],
            ),
        )
        self.assertEqual(targets, [['group:g1', 'Group: Case']], 'grouped outputs are copied to through their group')
        self.assertEqual(requests[0][0], 'fan-group')
        self.assertEqual((requests[0][1]['name'], requests[0][1]['setting']['name']), ('Case', ''))
        self.assertEqual(
            requests[1], ['fan', {'output': 'c', 'setting': {'mode': 'fixed', 'fixed': 40, 'min': 20, 'name': 'Pump'}}]
        )

    def test_every_fan_is_listed_with_its_name_and_its_output(self):
        rows = page(('fanRows', {'fans': self.fans()}))[0]
        self.assertEqual([r['name'] for r in rows], ['Fan 1', 'Rear exhaust'])
        self.assertEqual(rows[0]['on'], 'On Front')
        self.assertEqual(rows[1]['on'], 'Not linked to an output yet. Use Detect fans to find it.')
        self.assertEqual((rows[1]['own'], rows[1]['board']), ('Rear exhaust', 'Fan 2'))

    def test_a_fan_that_can_only_be_read_needs_no_driver_and_nothing_to_do(self):
        """A laptop's fan, or a Mac's without a readable range: Linux reads it, nothing can set it."""
        fan = {'id': 'applesmc-fan1', 'chip': 'applesmc', 'label': 'Exhaust', 'value': 2000}
        none, one, both = (
            {'enabled': True, 'inventory': {'fans': fans, 'outputs': outputs, 'temps': []}}
            for fans, outputs in (([], []), ([fan], []), ([fan], [{'id': 'pwm1', 'label': 'pwm1'}]))
        )
        said = page(('noOutputsSaid', none), ('noOutputsSaid', one))
        self.assertIn('sensor driver', said[0])
        self.assertNotIn('driver', said[1])
        self.assertIn('can read this server’s fan but can’t control it', said[1])
        self.assertIn('You don’t need to do anything', said[1])
        self.assertEqual(page(*(('fansOnlyRead', fans) for fans in (none, one, both))), [False, True, False])
        rows = page(('fanRows', {'fans': one}), ('fanRows', {'fans': both}))
        self.assertEqual(rows[0][0]['on'], 'NekoServer reads its speed only.')
        self.assertIn('Use Detect fans', rows[1][0]['on'])


@unittest.skipUnless(NODE, 'node is not installed')
class MacFanTests(unittest.TestCase):
    """The Fans page on an Intel Mac: the fan's own range, and another program that sets it."""

    TAKE = 'Let NekoServer control this fan'

    def control(self, live, program=None, setting=None, access=None):
        """The control service's answer for one fan of a Mac."""
        output = {
            'id': 'applesmc@/x/pwm1',
            'label': 'Exhaust',
            'chip': 'applesmc',
            'value': 95,
            'rpm': {'min': 2000, 'max': 6200},
            'fan': 'applesmc@/x/fan1',
            'floor': 0,
        }
        return {
            'access': access or {'local': True, 'unlocked': True, 'signed_in': True, 'pin_set': True},
            'fans': {
                'inventory': {
                    'outputs': [output],
                    'fans': [{'id': output['fan'], 'label': 'Exhaust', 'value': 5975}],
                    'temps': [
                        {'id': 'bat', 'chip': 'BAT0', 'value': 30},
                        {'id': 'cpu', 'chip': 'coretemp', 'value': 60},
                    ],
                },
                'settings': {output['id']: setting} if setting else {},
                'state': {output['id']: live},
                'groups': {},
                'fan_names': {},
                'program': program,
            },
        }

    def mbpfan(self, state='active', can_stop=True):
        return {'name': 'mbpfan', 'unit': 'mbpfan.service', 'state': state, 'can_stop': can_stop}

    def test_a_macs_fan_is_said_as_the_macs_with_its_speed(self):
        free, driven, stuck = page(
            ('fanCard', self.control({'mode': 'auto'})),
            ('fanCard', self.control({'mode': 'controlled', 'percent': 40}, None, {'mode': 'fixed', 'fixed': 40})),
            ('fanCard', self.control({'mode': 'stuck', 'note': 'why'})),
        )
        self.assertEqual((free['title'], free['badge']), ('Exhaust', 'Mac’s own control'))
        self.assertEqual(free['now'], 'Now 95% · Exhaust 5975 RPM')
        self.assertEqual((free['note'], free['other'], free['controls']), ('', [], True))
        self.assertEqual(driven['badge'], 'Controlled by NekoServer')
        self.assertEqual((stuck['badge'], stuck['note']), ('Couldn’t return fan control to the Mac', 'why'))

    def test_the_card_names_the_program_that_controls_the_fan(self):
        active, at_start, returning, own_unit, checking = page(
            ('fanCard', self.control({'mode': 'program'}, self.mbpfan())),
            ('fanCard', self.control({'mode': 'auto'}, self.mbpfan('at_start'))),
            ('fanCard', self.control({'mode': 'auto'}, self.mbpfan('returning', False))),
            ('fanCard', self.control({'mode': 'program'}, self.mbpfan(can_stop=False))),
            ('fanCard', self.control({'mode': 'auto', 'why': 'checking'})),
        )
        self.assertEqual(active['badge'], 'Controlled by mbpfan')
        # One clear choice: no speed controls beside it.
        self.assertEqual((active['offers'], active['controls']), ([self.TAKE], False))
        self.assertEqual((at_start['badge'], at_start['offers']), ('Mac’s own control', [self.TAKE]))
        self.assertIn('starts with the server', at_start['other'][0])
        self.assertEqual((returning['offers'], returning['controls']), ([], True))
        self.assertIn('keeps trying', returning['other'][0])
        self.assertEqual(own_unit['offers'], [])
        self.assertIn('sudo systemctl disable --now mbpfan.service', own_unit['other'][0])
        self.assertIn('is checking', checking['other'][0])

    def test_a_program_started_again_is_said_and_the_setting_stays_in_reach(self):
        live = {'mode': 'auto', 'why': 'program_waits'}
        (card,) = page(('fanCard', self.control(live, self.mbpfan(), {'mode': 'fixed', 'fixed': 40})))
        self.assertIn(
            'mbpfan is running, so NekoServer doesn’t set this fan. The Mac controls it for now.', card['other'][0]
        )
        self.assertIn('sudo systemctl restart mbpfan.service', card['other'][0])
        # "Mac's own control" can still be chosen there, which puts mbpfan back.
        self.assertEqual((card['offers'], card['controls']), ([self.TAKE], True))

    def test_letting_nekoserver_control_the_fan_says_what_happens_and_sends_a_curve(self):
        (done,) = page(('takeFanOver', self.control({'mode': 'program'}, self.mbpfan())))
        self.assertEqual(done['title'], self.TAKE)
        said = ' '.join(done['said'])
        self.assertIn('stops mbpfan and keeps it from starting', said)
        self.assertIn('puts mbpfan back as it was', said)
        [[path, body]] = done['sent']
        self.assertEqual(path, '/api/control/fan-take-over')
        self.assertEqual(body['output'], 'applesmc@/x/pwm1')
        self.assertEqual((body['setting']['mode'], body['setting']['sensors']), ('curve', ['cpu']))
        self.assertEqual(body['setting']['min'], 0)
        # A setting already on the card is the one that is used.
        fixed = {'mode': 'fixed', 'fixed': 40}
        (kept,) = page(('takeFanOver', self.control({'mode': 'program'}, self.mbpfan(), fixed)))
        self.assertEqual((kept['sent'][0][1]['setting']['mode'], kept['sent'][0][1]['setting']['fixed']), ('fixed', 40))

    def test_the_pin_is_asked_first_on_the_server_too(self):
        access = {'local': True, 'unlocked': True, 'signed_in': False, 'pin_set': True}
        (asked,) = page(('takeFanOver', self.control({'mode': 'program'}, self.mbpfan(), access=access)))
        self.assertEqual((asked['title'], asked['sent']), ('Enter your dashboard PIN', []))
        self.assertIn('Switching off mbpfan needs the PIN', ' '.join(asked['said']))

    def test_a_speed_is_said_in_percent_and_rpm(self):
        mac = {'min': 2000, 'max': 6200}
        said = page(*[('speedText', {'range': mac, 'percent': p}) for p in (0, 40, 100)])
        self.assertEqual(said, ['0% · 2000 RPM', '40% · 3680 RPM', '100% · 6200 RPM'])
        self.assertEqual(page(('speedText', {'range': None, 'percent': 40})), ['40%'])

    def test_a_group_with_a_motherboards_fan_keeps_its_floor(self):
        mac, board = {'rpm': {'min': 1, 'max': 2}, 'floor': 0}, {'id': 'b'}
        self.assertEqual(
            page(('cardRange', [mac]), ('cardRange', [mac, mac]), ('cardRange', [mac, board]), ('cardRange', [])),
            [
                {'mac': True, 'floor': 0, 'rpm': mac['rpm']},
                {'mac': True, 'floor': 0, 'rpm': None},
                {'mac': False, 'floor': 20, 'rpm': None},
                {'mac': False, 'floor': 20, 'rpm': None},
            ],
        )

    def test_a_macs_fan_needs_no_detection(self):
        (rows,) = page(('fanRows', self.control({'mode': 'auto'})))
        self.assertEqual((rows[0]['name'], rows[0]['on']), ('Exhaust', ''))
        # A second fan that has no output of its own is only read, and Detect fans won't find it.
        control = self.control({'mode': 'auto'})
        control['fans']['inventory']['fans'].append({'id': 'applesmc@/x/fan2', 'label': 'Left', 'value': 2000})
        (rows,), said, only_read = (
            page(('fanRows', control)),
            page(('nothingToDetect', control['fans']))[0],
            page(('fansOnlyRead', control['fans']))[0],
        )
        self.assertEqual(rows[1]['on'], 'NekoServer reads its speed only.')
        self.assertEqual((said, only_read), (True, False))


HDD_AWAY = 'The media drive is not connected, so this backup can’t run until it is connected again.'


def hdd_missing():
    """The user panel's "HDD missing" scene, as the collector reports it."""
    now = time.time()
    names = {'jellyfin': 'Jellyfin', 'immich': 'Immich', 'nextcloud': 'Nextcloud'}
    return status(
        storage=[
            {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted'},
            {'id': 'media_hdd', 'name': 'Media drive', 'status': 'missing'},
        ],
        alerts=[
            {
                'id': 'mount:media_hdd',
                'level': 'critical',
                'title': 'Media drive is not connected',
                'detail': 'Connect it again. Stopped until it is connected again: Jellyfin, Immich, Nextcloud.',
            }
        ],
        applications=[{'id': app, 'name': name, 'state': 'exited', 'held': True} for app, name in names.items()],
        backups=[
            {
                'id': job,
                'name': job,
                'status': 'pass',
                'last_success': now - 3600,
                'blocked': HDD_AWAY,
                'timer': {'installed': True, 'active': True},
            }
            for job in ('archive', 'applications', 'maintenance')
        ],
        integrity=[
            {'id': 'archive', 'name': 'Photo copy on the media drive', 'full_at': now - 86400, 'blocked': 'away'},
            {'id': 'usb_photos', 'name': 'USB photo copy', 'full_at': now - 86400},
        ],
    )


@unittest.skipUnless(NODE, 'node is not installed')
class UserPanelFindingsTests(unittest.TestCase):
    """What the dashboard says while a drive is missing, and how it shows refusals and waits."""

    def test_a_job_you_start_yourself_is_not_said_to_run_again_by_itself(self):
        # With a drive missing, the upgrade's card does not use the backups' words ("so this
        # backup can't run", "Runs again once the drive is back"): an upgrade is started by you.
        away = 'The media drive is not connected, so NekoServer can’t be upgraded until it is connected again.'
        upgrade, nightly = page(
            ('blockedNext', {'id': 'upgrade', 'scheduled': False, 'blocked': away}),
            ('blockedNext', {'id': 'archive', 'blocked': HDD_AWAY}),
        )
        self.assertEqual(upgrade, 'You can start it once the drive is connected again.')
        self.assertEqual(nightly, 'It runs once the drive is connected again.')

    def test_a_missing_hdd_never_shows_backups_as_ok_and_raises_one_alert(self):
        # No "All recent copies OK" or "Checksums match" while the HDD is missing, and the
        # apps it stopped are not listed as items of their own.
        scene = hdd_missing()
        summary, recent, intact, archive, usb, issues = page(
            ('backupSummary', scene),
            ('recentCopies', scene['backups']),
            ('filesIntact', scene['integrity']),
            ('integrityResult', scene['integrity'][0]),
            ('integrityResult', scene['integrity'][1]),
            ('issueDetails', scene),
        )
        self.assertEqual(summary, '3 backups can’t run: a drive is not connected')
        self.assertEqual(recent, ['warning', summary])
        self.assertEqual(intact, ['warning', '1 of 2 copies passed'])
        self.assertEqual((archive['state'], archive['label']), ('warning', 'Drive not connected'))
        self.assertEqual(archive['words'], scene['integrity'][0]['blocked'], 'the warning is the missing drive')
        self.assertEqual(usb['label'], 'Passed', 'the USB copy is on its own drive')
        self.assertEqual([i['id'] for i in issues], ['mount:media_hdd'], issues)
        # With the drive back, a stopped app is an item again.
        back = hdd_missing()
        back['storage'][1]['status'] = 'mounted'
        back['alerts'] = []
        for app in back['applications']:
            app['held'] = False  # the collector no longer holds them
        for job in back['backups']:
            del job['blocked']
        [issues] = page(('collectIssues', back))
        self.assertIn('app:jellyfin', [i['id'] for i in issues])

    def test_an_app_paused_by_a_drive_move_an_add_or_a_media_change_may_be_expected(self):
        alert = {'id': 'app:jellyfin', 'level': 'critical', 'title': 'Jellyfin needs attention', 'detail': 'x'}
        details = [
            issues[0]['detail']
            for [issues] in (
                page(('issueDetails', status(alerts=[alert], backups=[], **parts)))
                for parts in (
                    {},
                    {'storage_job': {'working': True}},
                    {'add_apps': {'job': {'status': 'running'}}},
                    {'media_change': {'state': 'working'}},
                )
            )
        ]
        self.assertNotIn('may be expected', details[0])
        for detail in details[1:]:
            self.assertIn('may be expected', detail)

    def test_a_rolled_back_update_is_a_warning_that_opens_the_updates_guide(self):
        # The collector marks it "partial" with rolled_back; the page says so.
        job = {
            'id': 'updates',
            'name': 'Weekly app updates',
            'status': 'partial',
            'rolled_back': True,
            'last_success': time.time() - 8 * 86400,
            'timer': {'installed': True, 'active': True},
            'reason': 'The update was undone: your apps are back on their previous version and work as before.',
        }
        issues, guide = page(('issueDetails', status(backups=[job])), ('guideFor', 'job:updates'))
        self.assertEqual(
            issues,
            [
                {
                    'id': 'job:updates',
                    'level': 'warning',
                    'guide': 'updates',
                    'title': 'Weekly app updates · Update undone',
                    'detail': job['reason'],
                }
            ],
        )
        self.assertEqual(guide, 'updates')

    def test_long_reasons_are_shortened_at_a_sentence_never_mid_word(self):
        # The start stays whole; "Show more" (longText) gives the rest.
        sentence = 'Backup copies failed their checksum check: 1 Nextcloud file no longer matches. '
        long = sentence + 'To settle it, run sudo bash install.sh --recover and choose the repair option ' * 3
        short, words, kept = page(('shortText', long), ('shortText', 'word ' * 80), ('shortText', 'Short.'))
        self.assertEqual(short, sentence.strip())
        self.assertTrue(words.endswith('word…'), words)
        self.assertEqual(kept, 'Short.')

    def test_settings_show_who_can_see_the_dashboard_and_let_people_be_added_and_removed(self):
        state = {
            'ok': True,
            'chosen': False,
            'tailscale': True,
            'account': {'login': 'amy@example.com', 'name': 'Amy'},
            'owners': [{'login': 'kid@example.com', 'name': ''}],
            'people': [{'login': 'sam@example.com', 'name': 'Sam'}],
        }
        after = {**state, 'chosen': True, 'people': [], 'message': 'Said.'}
        add, typed, remove, only_me, tagged, refused = page(
            ('ownersFlow', {'state': state, 'press': 'owner-add-sam@example.com', 'answer': after}),
            ('ownersFlow', {'state': state, 'typed': ' new@example.com ', 'answer': after}),
            ('ownersFlow', {'state': state, 'press': 'owner-remove-kid@example.com', 'answer': after}),
            ('ownersFlow', {'state': state, 'press': 'owners-only-me', 'answer': after}),
            ('ownersFlow', {'state': {**state, 'account': None}}),
            (
                'ownersFlow',
                {
                    'state': state,
                    'press': 'owner-add-sam@example.com',
                    'answer': {'ok': False, 'error': 'E47', 'message': 'Not now.'},
                },
            ),
        )
        first = add['first']
        for words in (
            'Amy (amy@example.com): your own account, which always works',
            'kid@example.com',
            'Add Sam (sam@example.com)',
            'someone else’s Tailscale network',
            'Tailscale tag',
            'Keep it only for me',
        ):
            self.assertIn(words, first)
        self.assertNotIn('owner-remove-amy@example.com', first)
        self.assertEqual(add['question'][0], 'Let Sam (sam@example.com) see this dashboard?')
        change = '/api/control/owners-change'
        self.assertEqual(add['sent'][-1], [change, {'change': 'add', 'login': 'sam@example.com'}])
        self.assertEqual(add['said'], 'Said.')
        self.assertNotIn('Keep it only for me', add['after'])  # chosen: not asked again
        self.assertEqual(typed['sent'][-1], [change, {'change': 'add', 'login': 'new@example.com'}])
        self.assertEqual(remove['sent'][-1], [change, {'change': 'remove', 'login': 'kid@example.com'}])
        self.assertEqual(only_me['sent'][-1], [change, {'change': 'only_me'}])
        self.assertIn('Add yourself here', tagged['first'])
        self.assertEqual(refused['said'], 'Not now. (E47)')

    def test_a_page_that_is_no_longer_the_owners_loads_again(self):
        # Its readings then leave the screen; any other refusal leaves the page as it is.
        self.assertEqual(page(('reloadsAfter', 'E49'), ('reloadsAfter', 'E20')), [1, 0])

    def test_pin_refusals_say_the_tries_left_and_until_when_to_wait(self):
        """A refusal is composed from what the control service sends with it: the tries
        left, or whose wrong PINs it waits for (lockout) and until when (wait_seconds, as a
        local time). The time is on the sentence it belongs to, never after another one,
        and no delay is written into the page. An older answer is said as it was sent."""
        noon = 1793534400000  # 2026-11-01 12:00 UTC
        time = r'(14:05|0?2:05\s?PM)'  # 12:05 UTC in Israel, as the browser's language writes times
        wait = {'wait_seconds': 300, 'message': 'Words the page does not repeat'}
        tries, device, wrong, shared, server, old, bare = page(
            ('pinRefusal', {'answer': {'error': 'E44', 'message': 'Wrong PIN. 3 left', 'tries_left': 3}}),
            ('pinRefusal', {'answer': {'error': 'E45', 'lockout': 'device', **wait}, 'now': noon}),
            ('pinRefusal', {'answer': {'error': 'E44', 'lockout': 'device', **wait}, 'now': noon}),
            ('pinRefusal', {'answer': {'error': 'E45', 'lockout': 'shared', **wait}, 'now': noon}),
            ('pinRefusal', {'answer': {'error': 'E44', 'lockout': 'server', **wait}, 'now': noon}),
            (
                'pinRefusal',
                {
                    'answer': {
                        'error': 'E45',
                        'wait_seconds': 300,
                        'message': 'Too many wrong PINs. You can try again on this device in 5 minutes',
                    },
                    'now': noon,
                },
            ),
            ('pinRefusal', {'answer': {'error': 'E44'}}),
            zone='Asia/Jerusalem',
        )
        self.assertEqual(tries, 'Incorrect PIN. You have 3 attempts left on this device. (E44)')
        self.assertRegex(device, rf'^Too many incorrect PINs on this device. You can try again at {time}. \(E45\)$')
        self.assertRegex(
            wrong, rf'^Incorrect PIN. Too many incorrect PINs on this device. You can try again at {time}.'
        )
        # The other devices' shared tries: the time is when they may try, and the server can still unlock.
        self.assertRegex(
            shared,
            rf'^Too many incorrect PINs from other devices. Phones, tablets and other computers can try again at '
            rf'{time}. You can still unlock on the server itself. \(E45\)$',
        )
        self.assertRegex(server, rf'on the server itself. It can try again at {time}. Phones, tablets')
        for said in (tries, device, wrong, shared, server):
            self.assertNotIn('Words the page does not repeat', said)
            self.assertNotIn('Each device counts alone', said)
        self.assertRegex(
            old,
            rf'^Too many wrong PINs. You can try again on this device in 5 minutes \(until {time}\). \(E45\)$',
        )
        self.assertEqual(bare, 'Incorrect PIN. (E44)')

    def test_the_pin_dialog_shows_its_own_refusals(self):
        # A toast sits under the modal dialog's backdrop, so the refusal is written
        # inside the dialog, and any toast moves into an open dialog.
        app = (ROOT / 'dashboard/app.js').read_text()
        unlock = app[app.index('function unlockDialog(') : app.index('function lockAgain(')]
        self.assertIn('said.textContent = pinRefusal(answer)', unlock)
        self.assertNotIn('toast(controlMessage(answer))', unlock)
        self.assertIn("said.setAttribute('role', 'alert')", unlock)
        self.assertIn("$('dialog').open ? $('dialog') : document.body", app)

    def test_next_runs_are_shown_in_the_households_time(self):
        # 03:00 UTC is 05:00 in Israel; the systemd text is only a fallback.
        at = 1793502000  # Sun 2026-11-01 03:00:00 UTC
        local, fallback = page(
            ('nextRun', {'installed': True, 'next_run': 'Sun 2026-11-01 03:00:00 UTC', 'next_run_at': at}),
            ('nextRun', {'installed': True, 'next_run': 'Sun 2026-11-01 03:00:00 UTC'}),
            zone='Asia/Jerusalem',
        )
        self.assertIn('05:00', local)
        self.assertNotIn('UTC', local)
        self.assertEqual(fallback, 'Next run: Sun 2026-11-01 03:00:00 UTC')

    def test_apps_setup_never_reached_are_not_set_up_yet(self):
        # One item to finish setup, not "try opening it" for each app.
        apps = [
            {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'not_set_up'},
            {'id': 'immich', 'name': 'Immich', 'state': 'not_set_up'},
        ]
        scene = status(applications=apps)
        issues, summary, partly = page(
            ('issueDetails', scene),
            ('appsSummary', scene),
            ('appsSummary', status(applications=[apps[0], {'id': 'immich', 'state': 'running'}])),
        )
        self.assertEqual(
            [(i['id'], i['title'], i['guide']) for i in issues],
            [('setup-unfinished', 'Setup isn’t finished yet', 'setup')],
        )
        self.assertIn('Jellyfin and Immich are not set up yet', issues[0]['detail'])
        self.assertNotIn('Try opening the app', issues[0]['detail'])
        self.assertEqual(summary, 'Not set up')
        self.assertEqual(partly, '1 of 1 running · 1 not set up')


@unittest.skipUnless(NODE, 'node is not installed')
class RoundTwoTests(unittest.TestCase):
    """App cards set up by the TV step, and the dashboard's layout and contrast."""

    def test_counts_agree_with_their_noun(self):
        now = time.time()
        one = {'id': 'usb', 'full_at': now - 86400, 'damaged': 1}
        jobs = [{'id': 'archive', 'status': 'fail', 'last_success': now, 'timer': {'installed': True, 'active': True}}]
        intact, result, recent, summary = page(
            ('filesIntact', [one]),
            ('integrityResult', one),
            ('recentCopies', jobs),
            ('backupSummary', status(backups=jobs)),
        )
        self.assertEqual(intact, ['fail', '1 file failed the check'])
        self.assertEqual(result['words'], '1 file is damaged or missing. The repair guide says what to do.')
        self.assertEqual(recent, ['fail', '1 backup failed'])
        self.assertEqual(summary, '1 backup failed')
        [two] = page(('filesIntact', [{**one, 'damaged': 2}]))
        self.assertEqual(two, ['fail', '2 files failed the check'])

    def test_steam_is_offered_only_where_the_tv_was_set_up(self):
        # collect.rs says whether the TV step set Steam up; older readings don't say.
        shown = page(
            ('shownApps', status(tv={'set_up': False})),
            ('shownApps', status(tv={'set_up': True})),
            ('shownApps', status()),
        )
        self.assertEqual([('steam' in ids) for ids in shown], [False, True, True])

    def test_apps_not_set_up_have_nothing_to_open_or_restart(self):
        # No "Open" link and no ⋯ restart menu (nor right-click) on such a card.
        app = (ROOT / 'dashboard/app.js').read_text()
        card = app[app.index('function appCard(') : app.index('function noAppsMessage(')]
        self.assertIn(
            "const notSetUp = appState(app) === 'not_set_up',\n    controls = !spec.shortcut && !notSetUp;", card
        )
        self.assertIn("...(controls ? [menuButton(", card)
        self.assertIn('if (!notSetUp) {\n    bottom.append(openControl(app, spec));\n  }', card)
        self.assertIn("if (controls) {\n    card.addEventListener('contextmenu'", card)


class PhoneLayoutTests(unittest.TestCase):
    def test_the_app_filter_chips_wrap_on_a_phone(self):
        # The navigation wraps: a side-scrolling row with a hidden scrollbar would hide
        # "Management".
        css = (ROOT / 'dashboard/style.css').read_text()
        phone = css[css.index('@media (max-width: 700px)') :]
        self.assertNotIn('.chips { flex-wrap: nowrap', phone)

    def test_the_vpn_cards_fields_fit_a_phone(self):
        # In one column of the two on a phone, its file and login fields were cut off.
        css = (ROOT / 'dashboard/style.css').read_text()

        def rule(selector):
            return css.split('\n' + selector + ' {')[1].split('}')[0]

        cards = ':is(.streaming-key, .download-vpn)'
        self.assertIn('grid-column: 1 / -1;', rule('.app-grid ' + cards))
        self.assertIn('min-width: 0;', rule(cards + ' .field'))
        self.assertIn('max-width: 100%;', rule(cards + ' .field input'))

    def test_a_greyed_out_menu_items_note_stays_readable(self):
        # Every disabled button is half see-through, which leaves a note under it too faint to
        # read (2.3:1 in Lamplight). The note says what to do, so only the item's label is dimmed.
        css = (ROOT / 'dashboard/style.css').read_text()

        def rule(selector):
            body = css[css.index('\n' + selector + ' {') :]
            return body[: body.index('}')]

        self.assertIn('opacity: 1;', rule('.menu-item:disabled'))
        self.assertIn('opacity: 0.5;', rule('.menu-item:disabled > span'))

    def test_a_long_address_in_an_alerts_title_wraps_on_a_phone(self):
        # An alert's title wraps like its detail, so a long share name on a 390 px phone
        # screen never runs off the screen or makes the page scroll sideways.
        css = (ROOT / 'dashboard/style.css').read_text()
        for selector in ('.issue h3', '.issue p'):
            rule = css[css.index('\n' + selector + ' {') :]
            self.assertIn('overflow-wrap: anywhere;', rule[: rule.index('}')], selector)

    def test_the_fans_page_says_the_same_heat_rule_as_the_code_and_docs(self):
        # Five minutes above 95 °C (fans.rs EMERGENCY_C, HOT_FOR), 105 °C at once.
        page_text = (ROOT / 'dashboard/index.html').read_text()
        fans = (ROOT / 'runtime/src/fans.rs').read_text()
        self.assertIn('const EMERGENCY_C: f64 = 95.0;', fans)
        self.assertIn('const EMERGENCY_NOW_C: f64 = 105.0;', fans)
        self.assertIn('after five minutes above 95 °C, at once at 105 °C', page_text)
        self.assertNotIn('full speed at 95 °C', page_text)
        self.assertIn('after five minutes above 95 °C', (ROOT / 'DASHBOARD.md').read_text())


@unittest.skipUnless(NODE, 'node is not installed')
class CatCompanionTests(unittest.TestCase):
    """The cat theme: the cat shows the server's state in a fixed order and never decides
    it; each panel's cat follows that panel's own information."""

    def readings(self, **job):
        backup = {
            'id': 'app-backup',
            'name': 'Nightly app backup',
            'status': 'pass',
            'last_success': 1000.0,
            'timer': {'installed': True, 'active': True},
        }
        return status(
            backups=[{**backup, **job}],
            storage=[{'id': 'media_hdd', 'name': 'Media drive', 'status': 'mounted', 'used_percent': 40}],
        )

    def test_a_real_problem_comes_first_then_old_readings_then_a_job_then_a_success(self):
        failed, running, calm = self.readings(status='fail'), self.readings(status='running'), self.readings()
        moods = page(
            ('companionMood', {'status': None, 'stale': False, 'done': False}),
            ('companionMood', {'status': failed, 'stale': True, 'done': True}),
            ('companionMood', {'status': calm, 'stale': True, 'done': True}),
            ('companionMood', {'status': running, 'stale': False, 'done': True}),
            ('companionMood', {'status': calm, 'stale': False, 'done': True}),
            ('companionMood', {'status': calm, 'stale': False, 'done': False}),
        )
        self.assertEqual(moods, ['curious', 'afraid', 'curious', 'playful', 'happy', 'resting'])

    def moods(self, readings, **now):
        return page(('panelMoods', {'status': readings, 'now': now}))[0]

    # The cat placement package (placement-map.json), by route: all eleven pages.
    PACKAGE = {
        'home': 'happy',
        'ask': 'listening',
        'apps': 'curious',
        'backups': 'sleeping',
        'hardware': 'resting',
        'sensors': 'listening',
        'cooling': 'breezy',
        'processes': 'playful',
        'health': 'grooming',
        'updates': 'grooming',
        'attention': 'happy',
        'help': 'curious',
    }

    def test_each_page_has_its_own_cat_while_all_is_well(self):
        self.assertEqual(self.moods(self.readings()), self.PACKAGE)

    def test_each_page_names_one_cat_where_the_package_puts_it(self):
        """Each page names one cat, on its own route, in the section the package says: Home
        does not borrow the cats of panels it shares, and every page has one."""
        html = (ROOT / 'dashboard/index.html').read_text()
        named = dict(re.findall(r'data-cat="([a-z]+)">\s*<div>\s*(?:<h2[^>]*>([^<]*)</h2>)?', html))
        self.assertEqual(sorted(named), sorted(self.PACKAGE))
        self.assertEqual(named['health'], 'Health checks')
        self.assertEqual(named['help'], 'Guides')
        self.assertLessEqual(set(named), set(re.findall(r'data-route="([a-z]+)"', html)))
        app = (ROOT / 'dashboard/app.js').read_text()
        draw = app[app.index('function renderCats()') : app.index('/* ---------- apps ---------- */')]
        self.assertIn(
            "key === state.route || (state.route === 'home' && key === 'attention' && issues.length > 0)", draw
        )

    def test_needs_attention_is_worried_only_beside_real_issues(self):
        self.assertEqual(self.moods(self.readings())['attention'], 'happy')
        failed = self.moods(self.readings(status='fail'))
        self.assertEqual((failed['backups'], failed['attention']), ('afraid', 'afraid'))

    def test_a_page_keeps_its_cat_and_a_problem_outlines_its_panel(self):
        """A page's cat is its identity, not a verdict. A problem marks the panel (and the
        issue says what is wrong); a reading that can't be fetched (fan control away) keeps
        the breeze cat beside its error."""
        gone = self.readings()
        gone['storage'][0]['status'] = 'missing'
        self.assertEqual(self.moods(gone)['health'], 'grooming')
        # The drives' own panel is outlined, by the alert's id; the health checks' only for theirs.
        outlined = page(('panelAlerts', gone))[0]
        self.assertEqual([outlined[k] for k in ('drives', 'startup', 'health')], [True, False, False])
        for alert, panel in (
            ('startup:docker.service:failed', 'startup'),
            ('media-failure', 'health'),
            ('heartbeat:delivery', 'health'),
            ('smart:media_hdd', 'drives'),
            ('array-lost:md0', 'drives'),
        ):
            told = {**self.readings(), 'alerts': [{'id': alert, 'level': 'warning', 'title': 'x', 'detail': 'y'}]}
            outlined = page(('panelAlerts', told))[0]
            self.assertEqual([k for k in ('drives', 'startup', 'health') if outlined[k]], [panel], alert)
        unreachable = self.moods(self.readings(), cooling=True, processes=True)
        self.assertEqual((unreachable['cooling'], unreachable['processes']), ('breezy', 'playful'))
        # The backup cat plays while a job runs and is happy once it has finished.
        self.assertEqual(self.moods(self.readings(status='running'))['backups'], 'playful')
        self.assertEqual(self.moods(self.readings(), done=True)['backups'], 'happy')
        self.assertEqual(self.moods(self.readings(status='running'), stale=True)['backups'], 'sleeping')

    def test_a_missing_animation_tries_the_same_cats_other_size_before_its_still(self):
        app = (ROOT / 'dashboard/app.js').read_text()
        show = app[app.index('function showCat(') : app.index('function noteFinished(')]
        self.assertIn("[...new Set([file, 'cat-' + mood + '.webp', 'cat-' + mood + '.png'])]", show)
        self.assertIn('img.dataset.catRequest === file', show)
        for mood in set(self.PACKAGE.values()) | {'afraid'}:
            for name in (f'cat-{mood}.webp', f'cat-{mood}-small.webp', f'cat-{mood}.png'):
                self.assertTrue((ROOT / 'dashboard' / name).is_file(), name)

    def test_the_theme_switch_is_its_own_and_set_on_the_root(self):
        """The theme switch uses an attribute name of its own and sets the colour scheme on
        the root itself, so it works inside a host page that keeps its own data-theme."""
        app = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('document.documentElement.dataset.nekoTheme = shown', app)
        self.assertIn('document.documentElement.style.colorScheme = shown', app)
        for name in ('dashboard/app.js', 'dashboard/style.css', 'dashboard/theme.css', 'dashboard/index.html'):
            self.assertNotIn('data-theme=', (ROOT / name).read_text().replace('data-neko-theme=', ''), name)

    def test_a_finished_job_is_celebrated_once_and_never_on_the_first_look(self):
        first, same, newer, again = (
            self.readings(last_success=1000.0),
            self.readings(last_success=1000.0),
            self.readings(last_success=2000.0),
            self.readings(last_success=2000.0),
        )
        self.assertEqual(page(('newlyFinished', [first, same, newer, again])), [[None, None, 'app-backup', None]])

    def test_a_first_good_copy_is_celebrated_and_jobs_that_are_not_backups_never_are(self):
        """A backup's very first good copy is celebrated; the daily update check finishing
        is not celebrated as a backup."""
        never, first = self.readings(last_success=None), self.readings(last_success=1000.0)
        self.assertEqual(page(('newlyFinished', [never, first])), [[None, 'app-backup']])
        check = lambda at: status(
            backups=[{'id': 'update_check', 'name': 'Daily update check', 'status': 'pass', 'last_success': at}]
        )  # noqa: E731
        self.assertEqual(page(('newlyFinished', [check(1000.0), check(2000.0)])), [[None, None]])

    def test_an_apps_name_and_ports_are_the_ones_the_server_sends(self):
        """The apps' names, descriptions and ports come from each app's row, so the page
        words them as setup does."""
        row = {'id': 'jellyfin', 'name': 'Jellyfin', 'description': 'Movies & shows', 'port': 8096, 'tailnet': 8443}
        spec, odd, shortcut = page(
            ('appSpec', {'id': 'jellyfin', 'app': row}),
            ('appSpec', {'id': 'jellyfin', 'app': {**row, 'port': 99999, 'tailnet': 'x'}}),
            ('appSpec', {'id': 'youtube'}),
        )
        self.assertEqual(
            {k: spec[k] for k in ('name', 'description', 'port', 'tailnet', 'icon')},
            {'name': 'Jellyfin', 'description': 'Movies & shows', 'port': 8096, 'tailnet': 8443, 'icon': '▶'},
        )
        self.assertEqual((odd['port'], odd['tailnet']), (None, None))
        self.assertEqual(shortcut['name'], 'YouTube')

    def test_apps_held_by_the_nas_check_are_one_alert_not_one_per_app(self):
        """The collector decides which apps are held (`held`) and says the hold once; the
        page shows that, with no "Stopped, try opening it" item per held app."""
        held = self.readings()
        held['storage'][0].update(network=True, held_by_nas_watch=True)
        held['applications'] = [
            {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'exited', 'held': True},
            {'id': 'seerr', 'name': 'Seerr', 'state': 'exited', 'held': False},
        ]
        held['alerts'] = [
            {'id': 'nas:hold', 'level': 'critical', 'title': 'Your apps are paused', 'detail': 'Paused apps: Jellyfin.'}
        ]
        issues = page(('collectIssues', held))[0]
        self.assertEqual([i['id'] for i in issues], ['nas:hold', 'app:seerr'])
        self.assertTrue(page(('panelAlerts', held))[0]['drives'])
        # The page no longer works the hold out itself: without the collector's word, a
        # stopped app is an item of its own.
        held['applications'][0]['held'] = False
        held['alerts'] = []
        self.assertIn('app:jellyfin', [i['id'] for i in page(('collectIssues', held))[0]])

    def test_an_upgrade_started_here_shows_at_once_until_the_next_reading(self):
        """Right after Upgrade is pressed, the NekoServer tab does not offer the button again
        while it waits for the next reading to say an upgrade is at work."""
        before, started, newer, said = page(
            ('upgradeAtWork', [{}, {'generated_at': 100}, None]),
            ('upgradeAtWork', [{}, {'generated_at': 100}, 100]),
            ('upgradeAtWork', [{}, {'generated_at': 160}, 100]),
            ('upgradeAtWork', [{'upgrading': True}, {'generated_at': 160}, None]),
        )
        self.assertEqual([before, started, newer, said], [False, True, False, True])
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('if (upgradeAtWork(r, s, state.upgradeAsked))', source)

    def test_an_upgrade_at_work_shows_its_stage_and_the_crates_compiled(self):
        """1.2.8: an upgrade from here took about 13 minutes, most of it compiling, with no
        word of how far it was."""

        def at(phase, runtime=None):
            return {'phase': phase, 'to': 'v1.2.9', 'runtime': runtime}

        downloading, preparing, compiling, too_many, set_up, checking, going_back, none = page(
            ('upgradeStage', at('downloading')),
            ('upgradeStage', at('installing')),
            ('upgradeStage', at('installing', {'state': 'building', 'crates_done': 20, 'crates_total': 40})),
            ('upgradeStage', at('installing', {'state': 'building', 'crates_done': 45, 'crates_total': 40})),
            ('upgradeStage', at('installing', {'state': 'ready', 'source': 'downloaded'})),
            ('upgradeStage', at('verifying')),
            ('upgradeStage', at('going_back')),
            ('upgradeStage', None),
        )
        self.assertEqual([s['step'] for s in (downloading, preparing, compiling, set_up, checking)], [1, 2, 2, 3, 4])
        self.assertIn('20 of 40 parts built', compiling['words'])
        self.assertEqual(compiling['percent'], 5 + 65 // 2)
        self.assertIn('40 of 40', too_many['words'])  # never past the whole
        self.assertEqual(too_many['percent'], 70)
        percents = [s['percent'] for s in (downloading, preparing, compiling, too_many, set_up, checking)]
        self.assertEqual(percents, sorted(percents))
        self.assertIsNone(going_back)  # the way back has no bar: the callout says it
        self.assertIsNone(none)
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('upgradeProgress(r.upgrade_progress)', source)
        self.assertIn('shown["upgrade_progress"]', (ROOT / 'runtime/src/collect.rs').read_text())

    def test_add_apps_cards_say_installed_addable_or_why_not_here(self):
        def item(state, **more):
            return {
                'id': 'media_music',
                'title': 'Music - Navidrome',
                'explanation': 'Stream your music collection.',
                'requires': 'Room on the apps drive for your music.',
                'state': state,
                'way': 'add',
                **more,
            }

        choice = {'label': 'Also find and download new ones', 'default': True}
        short = {'alerts': [{'id': 'memory-pressure', 'title': 'Your server is low on memory'}]}
        installed, addable, busy, not_here, terminal, card, vpn_on, needs_you, unfinished, nest, starved, done = page(
            ('addCard', [item('installed', choice=choice), {}, False]),
            ('addCard', [item('addable', choice=choice), {}, False]),
            ('addCard', [item('addable'), {}, True]),
            ('addCard', [item('not_here', reason='No desktop on this PC'), {}, False]),
            (
                'addCard',
                [
                    item('terminal', id='notifications', way='terminal', why='Setup asks for your alerts topic.'),
                    {},
                    False,
                ],
            ),
            ('addCard', [item('card', id='download_vpn', way='card', why='Use the card on Your apps.'), {}, False]),
            ('addCard', [item('card', id='download_vpn', way='card'), {'download_vpn': {'on': True}}, False]),
            ('addCard', [item('needs_you', reason='Sign in to Steam on the TV'), {}, False]),
            ('addCard', [item('unfinished', reason='restic did not install'), {}, False]),
            ('addCard', [item('addable', id='family_nest'), {'tailscale': {'state': 'NeedsLogin'}}, False]),
            ('addCard', [item('addable'), short, False]),
            ('addCard', [item('installed'), short, False]),
        )
        self.assertEqual((installed['label'], installed['action'], installed['choice']), ('Installed', None, None))
        self.assertEqual(installed['state'], 'installed')
        self.assertNotIn('Needs: Room on the apps drive for your music.', installed['lines'])
        self.assertEqual(addable['action']['label'], 'Add')
        self.assertEqual((addable['action']['kind'], addable['action']['again']), ('add', False))
        self.assertFalse(addable['action']['disabled'])
        self.assertEqual(addable['choice']['label'], 'Also find and download new ones')
        self.assertIn('Needs: Room on the apps drive for your music.', addable['lines'])
        self.assertTrue(busy['action']['disabled'])  # one add at a time
        self.assertEqual(not_here['label'], 'Not on this server')
        self.assertEqual(not_here['state'], 'not_here')
        self.assertIsNone(not_here['action'])
        self.assertIn('No desktop on this PC', not_here['lines'][-1])
        self.assertIsNone(terminal['action'])
        self.assertTrue(any('sudo bash install.sh' in line for line in terminal['lines']))
        self.assertEqual(card['action'], {'kind': 'open', 'label': 'Open Apps', 'href': '#apps', 'disabled': False})
        self.assertEqual(vpn_on['state'], 'installed')
        self.assertEqual(needs_you['label'], 'Action required')
        self.assertEqual(needs_you['action']['label'], 'Retry')
        self.assertEqual((needs_you['state'], needs_you['action']['again']), ('needs_you', True))
        self.assertIn('Still to do: Sign in to Steam on the TV.', needs_you['lines'])
        self.assertEqual(unfinished['action']['label'], 'Retry')
        self.assertIs(unfinished['action']['again'], True)
        self.assertTrue(any('sudo tailscale up' in line for line in nest['lines']))
        self.assertEqual(nest['links'][0]['url'], 'https://login.tailscale.com/admin/machines')
        # A server already short of memory is told so before an add, not after it stalled.
        short_said = [line for line in starved['lines'] if 'low on memory right now' in line]
        self.assertEqual(len(short_said), 1, starved['lines'])
        self.assertFalse(any('low on memory right now' in line for line in addable['lines'] + done['lines']))
        # The alert it names is the one the runtime raises, word for word.
        quoted = re.search(r'the alert “?"?([^"”]+)"?”?\)', short_said[0]).group(1)
        self.assertIn('"' + quoted + '"', (ROOT / 'runtime' / 'src' / 'collect.rs').read_text())

    def test_back_up_now_on_a_second_nest_is_sent_while_the_first_is_on_its_way(self):
        # A second press on the same nest is still dropped (one request at a time); so is
        # Save for one family member, but never another member's.
        self.assertEqual(page(('nestTwoAsks', None))[0], ['grandma', 'uncle', 'amy', 'ben'])

    def test_many_titles_are_shared_in_turn_and_a_refusal_reads_the_picker_again(self):
        whole, stopped = page(
            ('libraryMarkMany', {'count': 45, 'refuseAt': 0}), ('libraryMarkMany', {'count': 45, 'refuseAt': 2})
        )
        self.assertEqual(whole, {'carried': [20, 20, 5], 'read': 1})
        # Stopped part-way: the ticks are read again, so the page shows what was changed.
        self.assertEqual(stopped, {'carried': [20, 20], 'read': 1})

    def test_all_off_sends_the_lights_one_after_another(self):
        # The control service changes one light at a time: sent at once, the later ones
        # would wait past the page's time limit and be shown as failed.
        self.assertEqual(page(('lightsInTurn', None))[0], {'most': 1, 'sent': ['ram', 'board', 'strip']})

    def test_a_try_again_after_a_reload_keeps_the_tick_its_add_was_started_with(self):
        def item(state):
            return {
                'id': 'media_movies',
                'title': 'Films and shows',
                'state': state,
                'way': 'add',
                'choice': {'label': 'Also find and download new ones', 'default': True},
            }

        def reading(choice, status='stopped', of='media_movies'):
            return {'add_apps': {'job': {'item': of, 'choice': choice, 'status': status}}}

        unticked, ticked, other, fresh = page(
            ('addRetry', {'item': item('unfinished'), 's': reading(False)}),
            ('addRetry', {'item': item('unfinished'), 's': reading(True, 'fail')}),
            ('addRetry', {'item': item('unfinished'), 's': reading(False, of='media_music')}),
            ('addRetry', {'item': item('addable'), 's': reading(False)}),
        )
        self.assertFalse(unticked['ticked'])
        self.assertEqual(unticked['sent'], [['/api/control/app-add', {'item': 'media_movies', 'option': False}]])
        self.assertTrue(ticked['ticked'])
        self.assertEqual(ticked['sent'][0][1]['option'], True)
        # Another item's add, or a first Add, starts with the tick's own default.
        self.assertTrue(other['ticked'])
        self.assertTrue(fresh['ticked'])
        self.assertEqual(fresh['sent'][0][1]['option'], True)

    REMOVAL = {
        'name': 'Films and shows - Jellyfin',
        'apps': ['Jellyfin', 'Seerr', 'Sonarr'],
        'needed_by': ['Seerr', 'Sonarr'],
        'stops': ['Downloads through a VPN'],
        'folders': [{'what': 'Your films', 'path': '/mnt/media/library/movies'}],
    }

    def removable(self, state, **more):
        return {
            'id': 'media_movies',
            'title': 'Films and shows - Jellyfin',
            'state': state,
            'way': 'add',
            'removal': self.REMOVAL,
            **more,
        }

    def test_only_an_app_that_is_here_has_a_remove_button(self):
        """The parts that are no apps (Steam, Family Nest, backup cards) come without a
        removal; the dashboard, the backups and Tailscale are not on the page at all."""
        here, needs_you, unfinished, addable, failed, extra, busy = page(
            ('addCard', [self.removable('installed'), {}, False]),
            ('addCard', [self.removable('needs_you'), {}, False]),
            ('addCard', [self.removable('unfinished'), {}, False]),
            ('addCard', [self.removable('addable', kept=True), {}, False]),
            (
                'addCard',
                [self.removable('remove_unfinished', kept=True, reason='Jellyfin is not removed yet.'), {}, False],
            ),
            ('addCard', [self.removable('installed', removal=None), {}, False]),
            ('addCard', [self.removable('installed'), {}, True]),
        )
        for card in (here, needs_you, unfinished):
            self.assertEqual((card['remove']['label'], card['remove']['disabled']), ('Remove', False))
        self.assertTrue(busy['remove']['disabled'])  # one job at a time
        self.assertIsNone(extra['remove'])
        # Removed: it can be added again, and its data is said to be there, and where.
        self.assertIsNone(addable['remove'])
        self.assertEqual(addable['action']['label'], 'Add')
        self.assertTrue(any('Its data is still on your server' in line for line in addable['lines']))
        self.assertIn('Your films: /mnt/media/library/movies', addable['lines'])
        # Not finished: its only button is the removal's own Retry.
        self.assertIsNone(failed['action'])
        self.assertEqual((failed['label'], failed['remove']['label']), ('Stopped half way', 'Retry'))
        self.assertIn('Removing it stopped half way: Jellyfin is not removed yet.', failed['lines'])

    def test_the_question_before_a_removal_says_what_goes_and_what_stays(self):
        alone = {
            **self.REMOVAL,
            'name': 'Personal files - Nextcloud',
            'apps': ['Nextcloud'],
            'needed_by': [],
            'stops': [],
        }
        together, one, inside = page(
            ('removeApp', {'item': self.removable('installed')}),
            ('removeApp', {'item': self.removable('installed', id='nextcloud', removal=alone)}),
            (
                'removeApp',
                {
                    'item': self.removable('installed'),
                    'inner': [self.removable('installed', id='movies_downloads', under='media_movies', removal=alone)],
                    'of': 'movies_downloads',
                },
            ),
        )
        self.assertEqual(together['title'], 'Remove Films and shows - Jellyfin and the apps that need it?')
        for words in (
            'Jellyfin, Seerr and Sonarr stop.',
            'Seerr and Sonarr need Films and shows - Jellyfin, so they are removed too.',
            'Downloads through a VPN stops too.',
            'All its data stays on your server',
            'Your films: /mnt/media/library/movies',
            'No backup is deleted by this.',
        ):
            self.assertIn(words, together['said'])
        self.assertEqual(together['go'], 'Remove them all')
        self.assertEqual(together['sent'], [['/api/control/app-remove', {'item': 'media_movies', 'option': True}]])
        self.assertEqual(
            (one['title'], one['go']), ('Remove Personal files - Nextcloud?', 'Remove Personal files - Nextcloud')
        )
        self.assertIn('Nextcloud stops.', one['said'])
        self.assertEqual(one['sent'], [['/api/control/app-remove', {'item': 'nextcloud', 'option': False}]])
        self.assertEqual(inside['sent'][0][1]['item'], 'movies_downloads')

    def test_a_removal_at_work_and_its_end_are_told_apart_from_an_add(self):
        def job(status, **more):
            return {'action': 'remove', 'title': 'Personal files - Nextcloud', 'status': status, **more}

        running, done, failed, refused, stopped = page(
            ('addProgress', job('running', step={'index': 3, 'count': 30, 'title': 'Nextcloud (files)'})),
            ('addProgress', job('pass', said=['Its data is still on your server.'])),
            ('addProgress', job('fail')),
            ('addProgress', job('refused')),
            ('addProgress', job('stopped')),
        )
        self.assertEqual(
            (running['heading'], running['bar']), ('Removing Personal files - Nextcloud', 'Removal progress')
        )
        self.assertEqual(done['heading'], 'Personal files - Nextcloud is removed')
        self.assertEqual(failed['heading'], 'Couldn’t finish removing Personal files - Nextcloud')
        self.assertEqual(refused['heading'], 'Personal files - Nextcloud was not removed')
        self.assertIn('finishes the removal by itself', stopped['lines'][0])

    def test_a_part_the_page_does_not_add_shows_its_own_way_when_not_finished(self):
        terminal, vpn = page(
            (
                'addCard',
                [{'id': 'notifications', 'title': 'Phone alerts', 'state': 'unfinished', 'way': 'terminal'}, {}, False],
            ),
            (
                'addCard',
                [
                    {'id': 'download_vpn', 'title': 'Downloads through a VPN', 'state': 'unfinished', 'way': 'card'},
                    {},
                    False,
                ],
            ),
        )
        self.assertIsNone(terminal['action'])
        self.assertIn(
            'To finish it, run setup again in a terminal on the server: sudo bash install.sh', terminal['lines']
        )
        self.assertIn('To finish it, use the Downloads through a VPN card on Apps.', vpn['lines'])
        self.assertEqual(vpn['action'], {'kind': 'open', 'label': 'Open Apps', 'href': '#apps', 'disabled': False})

    def test_no_part_outside_the_add_list_can_show_an_add_or_try_again_button(self):
        sys.path.insert(0, str(ROOT))
        import explanations

        listed = json.loads((ROOT / 'runtime/src/shared.json').read_text())['add_apps']['items']
        # The collector turns way "add" into "terminal" for every part outside the list
        # (collect.rs add_apps), so the page never gets "add" for one.
        collect = (ROOT / 'runtime/src/collect.rs').read_text()
        self.assertIn(
            'if item["way"] == "add" && !listed {\n                shown["way"] = json!("terminal");', collect
        )
        others = [e for e in explanations.EXTRAS if e['id'] not in listed]
        self.assertTrue(others)
        states = ['installed', 'needs_you', 'unfinished', 'addable', 'card', 'terminal', 'needs_first', 'not_here', 'x']
        calls = [
            (
                'addCard',
                [{'id': e['id'], 'title': e['title'], 'state': st, 'way': way, 'choice': {'label': 't'}}, {}, False],
            )
            for e in others
            for st in states
            for way in ('terminal', 'card', None)
        ]
        for call, card in zip(calls, page(*calls)):
            self.assertNotEqual((card['action'] or {}).get('kind'), 'add', call)
            self.assertIsNone(card['choice'], call)

    def test_add_apps_shows_the_step_setup_is_on_and_how_the_add_ended(self):
        running, starting, needs_you, stopped, failed, none = page(
            (
                'addProgress',
                {
                    'title': 'Music - Navidrome',
                    'status': 'running',
                    'step': {'index': 9, 'count': 35, 'title': 'Media apps'},
                    'log': ['[..] START media'],
                    'links': [{'label': 'x', 'url': 'javascript:alert(1)'}],
                },
            ),
            ('addProgress', {'title': 'Music - Navidrome', 'status': 'running'}),
            (
                'addProgress',
                {
                    'title': 'Steam on your TV',
                    'status': 'needs_you',
                    'said': ['Steam on your TV: Sign in to Steam on the TV'],
                    'guide': 'https://github.com/fp581/NekoServer-All/blob/main/nekoserver/TV-SETUP.md',
                },
            ),
            ('addProgress', {'title': 'Family Nest', 'status': 'stopped'}),
            ('addProgress', {'title': 'Nextcloud', 'status': 'fail', 'said': ['Nextcloud (files): it did not start']}),
            ('addProgress', None),
        )
        self.assertEqual(running['heading'], 'Adding Music - Navidrome')
        self.assertEqual(running['step'], 'Step 9 of 35: Media apps')
        self.assertEqual(running['percent'], 100 * 8 // 35)
        self.assertEqual(running['log'], ['[..] START media'])
        self.assertEqual(running['links'], [])  # only https links
        self.assertEqual((starting['step'], starting['percent']), ('Getting setup ready', 0))
        self.assertEqual(needs_you['heading'], 'Finish setting up Steam on your TV')
        self.assertEqual(needs_you['lines'], ['Steam on your TV: Sign in to Steam on the TV'])
        self.assertTrue(needs_you['guide'].endswith('TV-SETUP.md'))
        self.assertIn('Select Retry', stopped['lines'][0])
        self.assertEqual(failed['heading'], 'Couldn’t add Nextcloud')
        self.assertIsNone(none)
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("appAction('app-add'", source)
        self.assertIn('result["add_apps"] = add_apps(', (ROOT / 'runtime/src/collect.rs').read_text())

    def test_the_nekoserver_tab_shows_the_channel_and_stable_when_none_is_read(self):
        # "stable" is the default channel; a reading with none says so, not "beta".
        def reading(release):
            return status(nekoserver_release=release, backups=[])

        beta, unread = page(
            ('nekoserverWords', reading({'channel': 'beta', 'checked_at': None})),
            ('nekoserverWords', reading({})),
        )
        self.assertIn('Channel: beta', beta)
        self.assertIn('Channel: stable', unread)
        # The same by the button each channel offers: leave the beta, or join it.
        self.assertIn('beta-leave', marks('nekoserverWords', reading({'channel': 'beta', 'checked_at': None})))
        self.assertIn('beta-join', marks('nekoserverWords', reading({})))

    def test_a_release_whose_upgrade_was_put_back_is_not_said_to_install_by_itself(self):
        def reading(put_back):
            available = {'tag': 'v9.0.0', 'first_seen': time.time()}
            release = {'available': available, 'auto_upgrade': True, 'settle_days': 7, 'put_back': put_back}
            return status(nekoserver_release=release, backups=[])

        due, skipped = page(('nekoserverWords', reading(False)), ('nekoserverWords', reading(True)))
        self.assertIn('Installs automatically', due)
        self.assertNotIn('Installs automatically', skipped)
        self.assertIn('installs-by-itself', marks('nekoserverWords', reading(False)))
        self.assertNotIn('installs-by-itself', marks('nekoserverWords', reading(True)))
        self.assertIn('failed, so it won’t install automatically', skipped)
        self.assertIn('shown["put_back"]', (ROOT / 'runtime/src/collect.rs').read_text())

    def test_a_way_back_that_failed_says_what_to_run_not_that_an_upgrade_is_at_work(self):
        def reading(phase, tries=0, **more):
            progress = {'phase': phase, 'to': 'v9.0.0', 'previous': '/srv/nekoserver/v8.0.0', 'tries': tries}
            release = {'upgrading': True, 'upgrade_progress': progress}
            report = {'id': 'upgrade', 'status': 'fail', 'reason': 'restart the computer, and the way back finishes'}
            return status(nekoserver_release=release, backups=[report], **more)

        going_back, back_failed, back_waits = page(
            ('nekoserverWords', reading('going_back')),
            ('nekoserverWords', reading('back_failed')),
            ('nekoserverWords', reading('back_waits')),
        )
        self.assertIn('An upgrade is running', going_back)
        self.assertNotIn('An upgrade is running', back_failed)
        # Both failed: what is paused, then the one command, by its full path (an ordinary
        # account cannot open the folder it is in).
        self.assertIn('App updates and the monthly check are paused', back_failed)
        self.assertIn(
            'run this in a terminal on your server:  sudo bash /srv/nekoserver/v8.0.0/install.sh', back_failed
        )
        # And what still works: the apps that run in this reading, and no other.
        apps = [
            {'id': 'jellyfin', 'name': 'Jellyfin', 'state': 'running'},
            {'id': 'sonarr', 'name': 'Sonarr', 'state': 'exited'},
        ]
        some, none = page(
            ('nekoserverWords', reading('back_failed', applications=apps)),
            ('nekoserverWords', reading('back_failed', applications=[])),
        )
        self.assertIn('Running now: Jellyfin. App updates', some)
        self.assertIn('The Apps page shows how your apps are.', none)
        # The last try by itself is said while it runs, and only then.
        for phase, tries, said in (('going_back', 1, False), ('going_back', 2, True), ('back_failed', 2, False)):
            self.assertEqual('second-try' in marks('nekoserverWords', reading(phase, tries)), said, (phase, tries))
        self.assertIn('upgrade-stopped', marks('nekoserverWords', reading('back_failed')))
        # Waiting for a restart (or for stuck services to be stopped): what to do, not "at work".
        self.assertNotIn('An upgrade is running', back_waits)
        at_work = [
            'upgrade-at-work' in marks('nekoserverWords', reading(phase))
            for phase in ('going_back', 'back_failed', 'back_waits')
        ]
        self.assertEqual(at_work, [True, False, False])
        # Waiting: the upgrade's own reason (here a restart), never setup's command.
        self.assertIn('needs another step: restart the computer, and the way back finishes', back_waits)
        self.assertNotIn('/install.sh', back_waits)
        # The general update error keeps the command out.
        self.assertNotIn('/install.sh', going_back)

    def test_the_nekoserver_tab_distinguishes_first_check_from_no_release_listed(self):
        unchecked, checked = page(
            ('nekoserverWords', status(nekoserver_release={}, backups=[])),
            ('nekoserverWords', status(nekoserver_release={'checked_at': time.time()}, backups=[])),
        )
        self.assertIn('NekoServer has not finished a release check yet.', unchecked)
        self.assertNotIn('Up to date.', unchecked)
        self.assertIn('There is no newer release on this channel.', checked)

    def test_each_cat_has_its_animation_and_the_page_serves_every_one(self):
        files = page(
            ('catFile', {'mood': 'afraid', 'small': False}),
            ('catFile', {'mood': 'breezy', 'small': True}),
        )
        self.assertEqual(files, ['cat-afraid.webp', 'cat-breezy-small.webp'])
        from modules import dashboard

        for mood in dashboard.CAT_PAGES:
            self.assertIn(f'cat-{mood}-small.webp', dashboard.ASSETS)
            self.assertIn(f'cat-{mood}.png', dashboard.ASSETS)


@unittest.skipUnless(NODE, 'node is not installed')
class AskNekoPageTests(unittest.TestCase):
    """The Ask Neko page (ASSISTANT.md): only on a server with the assistant, its answers
    shown without the ACTION line, a bug report the person reads and copies."""

    def test_it_is_there_only_when_the_assistant_is_set_up(self):
        said = page(
            ('assistantSetUp', status(assistant={'set_up': True, 'model': 'qwen3.5:4b'})),
            ('assistantSetUp', status(assistant={'set_up': False})),
            ('assistantSetUp', status(assistant={'set_up': None})),
            ('assistantSetUp', status()),
        )
        self.assertEqual(said, [True, False, False, False])
        html = (ROOT / 'dashboard/index.html').read_text()
        self.assertIn('id="nav-ask" hidden', html)
        nav = re.findall(r'data-route="([a-z]+)"', html)
        self.assertEqual(nav[:2], ['home', 'ask'])  # right under Home
        app = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("$('nav-ask').hidden = !assistantSetUp(s);", app)
        self.assertIn("if (id === 'ask' && !assistantSetUp())", app)

    def test_an_attention_item_asks_about_itself(self):
        said = page(
            ('askItem', {'id': 'job:host', 'title': 'Server settings backup failed'}),
            ('askItem', {'id': 'app:jellyfin', 'title': 'Jellyfin needs attention'}),
        )
        self.assertEqual(said[0]['item'], 'backup:host')
        self.assertEqual(said[1]['item'], 'app:jellyfin')
        self.assertEqual(said[0]['question'], 'What does “Server settings backup failed” mean, and what should I do?')

    def test_the_answer_is_shown_without_its_action_line_and_bug_report(self):
        answer = 'The disk is full.\nFree some space.\nACTION: run_job:host\nBUG REPORT: the cleanup never ran'
        self.assertEqual(page(('shownAnswer', answer))[0], 'The disk is full.\nFree some space.')
        # Dressed up in Markdown, as a small model writes it.
        dressed = '**ACTION: restart_app:jellyfin:**  \nJellyfin stopped; restart it.'
        self.assertEqual(page(('shownAnswer', dressed))[0], 'Jellyfin stopped; restart it.')

    def test_markdown_marks_are_not_shown(self):
        """The page shows text as it is, and a small model writes Markdown."""
        answer = (
            'Jellyfin is **running too slow**.\n\n## What to do\n*   Restart it\n- Run `sudo bash install.sh`\n'
            '2 * 3 is 6, and __pycache__ stays.\n\n**BUG REPORT:**\n*   **What failed:** the check'
        )
        self.assertEqual(
            page(('shownAnswer', answer))[0],
            'Jellyfin is running too slow.\n\nWhat to do\n• Restart it\n• Run sudo bash install.sh\n'
            '2 * 3 is 6, and __pycache__ stays.',
        )
        report = page(('bugReport', {'question': 'q', 'answer': answer}))[0]
        self.assertTrue(report.endswith('Neko’s report:\nWhat failed: the check'), report)
        app = (ROOT / 'dashboard/app.js').read_text()
        # Copying refused by the browser: the report is selected, and the page says so.
        self.assertIn("toast('Your browser could not copy it, so the report is selected. Copy it from there.')", app)

    def test_a_bug_report_names_the_version_the_question_and_the_redacted_excerpt(self):
        entry = {
            'question': 'Why did it fail?',
            'answer': 'It failed.\nBUG REPORT: the retention step removes the newest copy.',
            'excerpt': 'Server settings backup: failed\n<removed> written',
        }
        report = page(('bugReport', entry))[0]
        self.assertIn('NekoServer ', report)
        self.assertIn('Question (known passwords and keys removed): Why did it fail?', report)
        # A cut-off answer has no whole report to copy.
        self.assertIsNone(page(('bugReport', {**entry, 'error': 'the answer was cut off'}))[0])
        self.assertIn('What the server showed (known passwords and keys removed):', report)
        self.assertIn('<removed> written', report)
        self.assertIn('the retention step removes the newest copy.', report)
        self.assertIsNone(page(('bugReport', {'question': 'q', 'answer': 'no report here'}))[0])

    def test_copy_says_so_when_the_browser_has_no_clipboard(self):
        """Over plain http there is no Clipboard API: Copy on a bug report then selects the
        text and says so."""
        self.assertEqual(page(('copied', 'works'), ('copied', 'missing'), ('copied', 'refuses')), [True, False, False])
        app = (ROOT / 'dashboard/app.js').read_text()
        self.assertNotIn('navigator.clipboard?.writeText(report)', app)
        self.assertIn("button('Copy report', () => copyReport(area))", app)
        copy = app[app.index('async function copyReport(area)') :][:400]
        self.assertIn('if (await copied(area.value)) {', copy)
        self.assertIn('area.select();', copy)
        # The other Copy button (a command to run) goes the same way.
        self.assertEqual(app.count('navigator.clipboard.writeText('), 1, 'only inside copied()')
        self.assertIn('(await copied(value))', app)

    def test_without_the_assistant_the_page_says_so(self):
        self.assertIn('not set up on your server', page(('askIntro', {'status': status()}))[0])

    def test_before_the_first_readings_the_page_does_not_say_the_assistant_is_missing(self):
        # In a server's first minute, before /api/status has a reading, Ask Neko makes no
        # claim that the assistant is not set up.
        self.assertEqual(page(('askIntro', {}))[0], 'Waiting for your server’s status…')

    def test_without_a_pin_the_page_says_so_instead_of_asking_for_one(self):
        ready = status(assistant={'set_up': True, 'model': 'qwen3.5:4b', 'memory': '5g', 'cpus': '2'})
        said = page(
            ('askIntro', {'status': ready, 'control': {'access': {'pin_set': False}}}),
            ('askIntro', {'status': ready, 'control': {'access': {'pin_set': True}}}),
            ('askIntro', {'status': ready}),
        )
        self.assertEqual(
            said[0],
            'Ask Neko needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.',
        )
        self.assertTrue(said[1].startswith('Neko uses qwen3.5:4b'), said[1])
        self.assertTrue(said[2].startswith('Neko uses qwen3.5:4b'), said[2])  # not known yet: no claim
        app = (ROOT / 'dashboard/app.js').read_text()
        # The send button stays off, and no PIN dialog opens that could never succeed.
        self.assertIn('|| askNeedsPin();', app)
        unlock = app[app.index('function askUnlock(') : app.index('async function askNeko(')]
        self.assertLess(unlock.index('askNeedsPin()'), unlock.index('unlockDialog('))
        self.assertIn('toast(ASK_NO_PIN)', unlock)

    def test_asking_needs_the_pin_and_nothing_is_kept(self):
        app = (ROOT / 'dashboard/app.js').read_text()
        ask = app[app.index('async function askNeko(') : app.index('function askProgress(')]
        # An app action: the PIN on every device, the server too (control.rs signed_in).
        self.assertIn('if (!signedIn())', ask)
        self.assertNotIn('canChange()', ask)
        self.assertIn('askUnlock(', ask)
        self.assertIn("started.error === 'E43'", ask)
        # Asked through the PIN-checked control path; the answer is polled with the same session.
        self.assertIn("postControl('ask',", ask)
        self.assertIn("getJson('/api/ask/' + encodeURIComponent(id), 8000, tokenHeader())", ask)
        self.assertIn('ASK_POLL', ask)
        for kept in ('localStorage', 'sessionStorage.setItem', 'indexedDB'):
            self.assertNotIn(
                kept,
                app[
                    app.index('/* ---------- Ask Neko ---------- */') : app.index('/* ---------- backups ---------- */')
                ],
            )
        # A repair runs only from its Approve button, after the server checked it.
        self.assertIn("button('Run this fix', () => approveRepair(entry)", app)

    # The four tests below run the page's own code on a page that keeps what is put on it
    # (dashboard_harness.mjs: askFlow, approveFlow, cutOffEntry, bugBoxCopy), instead of
    # looking for the lines in app.js.

    def test_a_question_waiting_for_the_pin_stays_in_its_box(self):
        # A question typed during a PIN lockout (five wrong PINs, then Ask) stays in the box.
        [flow] = page(('askSignedOut', 'Why did the weekly backup fail?'))
        self.assertEqual(flow, {'box': 'Why did the weekly backup fail?', 'dialog': True, 'sent': []})
        # Once it is sent (signed in), the box is emptied as before.
        [asked] = page(('askFlow', {'typed': 'Why?', 'kept': 'Why?', 'answer': 'Because.'}))
        self.assertEqual(asked['sent'][0], ['/api/control/ask', {'question': 'Why?'}])

    def test_a_follow_up_is_sent_with_the_question_and_answer_before_it(self):
        """Each question is sent with the conversation before it, so Neko knows what "that"
        means in "How do I fix that?"."""
        why = 'Why did the backup fail?'
        said = 'The Server settings backup failed: the HDD is full.'
        first, second, third = page(
            (
                'askInTurn',
                {'questions': [why, 'How do I fix that?'], 'answers': [{'text': said}, {'text': 'Free space.'}]},
            ),
            # An answer that failed is not taken back.
            (
                'askInTurn',
                {'questions': [why, 'And now?'], 'answers': [{'failed': 'Neko is not available'}, {'text': 'x'}]},
            ),
            # A long answer in Hebrew, with emoji: cut to what the web service takes, never
            # inside a character.
            (
                'askInTurn',
                {'questions': ['מה?', 'ואז?'], 'answers': [{'text': 'א\U0001f431' * 1500}, {'text': 'x'}]},
            ),
        )
        self.assertEqual(first[0], {'question': why})
        self.assertEqual(first[1], {'question': 'How do I fix that?', 'before': {'question': why, 'answer': said}})
        self.assertNotIn('before', second[1])
        body = json.dumps(third[1], ensure_ascii=False).encode()
        self.assertLessEqual(len(body), 4096 - 256)
        answer = third[1]['before']['answer']
        self.assertGreater(len(answer), 200)
        self.assertTrue(('א\U0001f431' * 1500).startswith(answer), 'cut at a whole character')

    def test_a_long_question_and_an_empty_one_are_said(self):
        """A pasted question over 500 characters is not cut silently by the box, and Ask with
        only spaces in the box says why nothing was sent."""
        long = 'Why did the backup fail? ' + 'x' * 600
        [cut] = page(('askTyped', {'typed': long, 'limit': 500}))
        self.assertIn(f'Your question is {len(long)} characters long. Neko reads only the first 500', cut['typing'])
        self.assertEqual(cut['sent'][0], ['/api/control/ask', {'question': long}])  # the server cuts it
        self.assertIn('Neko read only the start of this question.', cut['shown'])
        self.assertEqual(cut['note'], '')  # sent: the box and its note are empty again
        [blank] = page(('askTyped', {'typed': '   \n  ', 'limit': 500}))
        self.assertEqual(blank['sent'], [])
        self.assertIn('Type a question first.', blank['note'])
        [fits] = page(('askTyped', {'typed': 'Why?', 'limit': 500}))
        self.assertEqual((fits['typing'], fits['note']), ('', ''))
        self.assertNotIn('only the start', fits['shown'])
        # The box itself never cuts a paste short; the server's number is the one limit.
        html = (ROOT / 'dashboard/index.html').read_text()
        self.assertNotIn('maxlength', re.search(r'<textarea id="ask-input"[^>]*>', html).group(0))

    def test_the_page_keeps_and_shows_the_servers_copy_of_the_question(self):
        """A password typed into a question never reaches the bug report: the page keeps the
        server's copy of the question (secrets removed)."""
        typed = 'Jellyfin refuses ' + '-'.join(('Blue', 'Horse', '77')) + ': why?'
        kept = 'Jellyfin refuses <removed> why?'
        flow = page(('askFlow', {'typed': typed, 'kept': kept, 'answer': 'It is a bug.\nBUG REPORT: the login step.'}))[
            0
        ]
        # The question goes to the server as typed, once, through the PIN-checked path.
        self.assertEqual(flow['sent'][0], ['/api/control/ask', {'question': typed}])
        self.assertEqual(flow['sent'][1][0], '/api/ask/abc')
        # From then on the page has only the server's copy: in its history and the report.
        self.assertEqual(flow['question'], kept)
        self.assertIn(kept, flow['shown'])
        self.assertIn('Question (known passwords and keys removed): ' + kept, flow['report'])
        for where in ('shown', 'report'):
            self.assertNotIn('Blue-Horse-77', flow[where], where)

    def test_approve_sends_the_cards_version_and_a_changed_one_makes_the_card_again(self):
        """Approve runs the version shown on the card, not whatever is newest when pressed."""
        shown, newer = 'a' * 16, 'b' * 16
        # A newer version arrived since the card was shown.
        flow = page(('approveFlow', {'shown': shown, 'waiting': newer}))[0]
        first = flow['first']
        self.assertEqual(first['sent'][0], ['/api/control/assist-run', {'action': 'update_app:jellyfin', 'sig': shown}])
        self.assertEqual(first['sent'][1], ['/api/control/assist-check', {'action': 'update_app:jellyfin'}])
        # Nothing ran: the card is there again, for the new version, and says why.
        self.assertEqual((first['state'], first['sig']), ('offered', newer))
        self.assertIn('Updates Jellyfin to 10.9.2 now.', first['card'])
        self.assertNotIn('10.9.1', first['card'])
        self.assertIn('A newer version arrived in the meantime', first['card'])
        # Approve on that card sends the new version's signature, and it runs.
        second = flow['second']
        self.assertEqual(second['sent'], [['/api/control/assist-run', {'action': 'update_app:jellyfin', 'sig': newer}]])
        self.assertEqual(second['state'], 'done')
        self.assertIn('Jellyfin: updating now.', second['card'])
        # Unchanged: the first press runs it.
        same = page(('approveFlow', {'shown': shown, 'waiting': shown}))[0]['first']
        self.assertEqual(same['state'], 'done')
        self.assertEqual(len(same['sent']), 1)

    def test_an_answer_that_failed_part_way_is_marked_and_offers_nothing(self):
        """An answer cut off part-way is shown as cut off, not as complete."""
        text = 'Restart it.\nACTION: restart_app:jellyfin\nBUG REPORT: the retention st'
        failed = "Neko's answer was cut off: it stopped before the end. Ask again"
        # Even if a repair came with it, a failed answer never offers one.
        cut = page(('cutOffEntry', {'text': text, 'done': False, 'failed': failed, 'repair': 'restart_app:jellyfin'}))[
            0
        ]
        self.assertEqual(cut['sent'], [], 'the server is not asked about a repair')
        self.assertIsNone(cut['repair'])
        self.assertIsNone(cut['report'])
        self.assertIn('Restart it.', cut['shown'])
        self.assertIn('The answer stops here. It was cut off before the end.', cut['shown'])
        self.assertIn(failed, cut['shown'])
        for absent in ('Neko suggests a fix', 'A bug report to share'):
            self.assertNotIn(absent, cut['shown'])
        # The same answer, whole: its repair is checked with the server and offered, its report made.
        whole = page(
            ('cutOffEntry', {'text': text + 'ep.', 'done': True, 'failed': None, 'repair': 'restart_app:jellyfin'})
        )[0]
        self.assertEqual(whole['sent'], [['/api/control/assist-check', {'action': 'restart_app:jellyfin'}]])
        self.assertIn('the retention step.', whole['report'])
        self.assertNotIn('cut off', whole['shown'])

    def test_copy_on_a_bug_report_selects_it_when_the_browser_cannot_copy(self):
        """Without a Clipboard API, Copy selects the text and says so."""
        works, missing, refuses = page(('bugBoxCopy', 'works'), ('bugBoxCopy', 'missing'), ('bugBoxCopy', 'refuses'))
        self.assertEqual((works['selected'], works['said']), (False, 'Report copied.'))
        for cannot in (missing, refuses):
            self.assertEqual(
                (cannot['selected'], cannot['said']),
                (True, 'Your browser could not copy it, so the report is selected. Copy it from there.'),
            )
        # The box says what is removed and asks the person to read it first.
        self.assertIn('Known passwords and keys are removed. Read it before you share it.', works['lines'])
        self.assertIn('Question: why?', works['lines'])


@unittest.skipUnless(NODE, 'node is not installed')
class WhatShouldIDoTests(unittest.TestCase):
    """Each alert's "What should I do?" link, with a reading that holds every kind of alert
    the collector raises."""

    def test_each_alert_opens_the_guide_about_it(self):
        """A setup step, Tailscale and a shared folder each open their own guide, not the
        general one, and the update night's alert does not open "Check a backup"."""
        ids = {
            'setup:photos': 'setup',
            'setup:notifications': 'setup',
            'setup:media': 'setup',
            'tailscale:login': 'remote',
            'tailscale:off': 'remote',
            'tailscale:expiry': 'remote',
            'share:music': 'storage',
            'job:updates': 'updates',
            'job:update_check': 'updates',
            'job:upgrade': 'updates',
            'job:maintenance': 'updates',
            'job:archive': 'backup',
            'mount:media_hdd': 'storage',
            'notifications:delivery': 'notifications',
        }
        answers = page(*(('guideFor', i) for i in ids))
        self.assertEqual(dict(zip(ids, answers)), ids)

    def test_the_monthly_check_is_never_called_a_backup(self):
        done = time.time() - 3600
        check, never, backup = page(
            ('lastCompleted', {'id': 'maintenance', 'last_success': done}),
            ('lastCompleted', {'id': 'maintenance'}),
            ('lastCompleted', {'id': 'archive', 'last_success': done}),
        )
        self.assertTrue(check.startswith('Last completed run: '), check)
        self.assertEqual(never, 'No run has completed yet.')
        self.assertTrue(backup.startswith('Last completed backup: '), backup)

    def test_an_overdue_app_check_is_one_item(self):
        """The server's "media-stale" alert and the page's own item for the same overdue
        check are listed once."""
        reading = status(
            alerts=[{'id': 'media-stale', 'level': 'warning', 'title': 'App checks are out of date', 'detail': 'x'}],
            media={'status': 'stale', 'checks': []},
        )
        (issues,) = page(('collectIssues', reading))
        self.assertEqual([i['id'] for i in issues if 'media' in i['id']], ['media-stale'])

    def test_help_named_in_a_guide_is_a_help_card(self):
        """The general guide names a Help card that exists."""
        source = (ROOT / 'dashboard' / 'app.js').read_text(encoding='utf-8')
        cards = set(re.findall(r"^  \['[a-z]+', '([^']+)',", source, re.M))
        named = re.findall(r'follow “([^”]+)” in Help', source)
        self.assertTrue(named)
        for title in named:
            self.assertIn(title, cards)


def media_result(**parts):
    """media_locations.py's answer for the page (result.json), with one folder of films."""
    films = {
        'kind': 'movies',
        'words': 'films',
        'library': '/mnt/nekoserver-media/library/movies',
        'downloads': True,
        'target': 'movies',
        'folders': [
            {
                'slot': 'movies',
                'use': 'in_place',
                'path': '/mnt/nas/films',
                'new_files': True,
                'ready': True,
                'reason': None,
            },
        ],
        'copies': [],
        'room': 7,
        'full': None,
    }
    music = {
        'kind': 'music',
        'words': 'music',
        'library': '/srv/nekoserver/library/music',
        'downloads': False,
        'target': None,
        'folders': [
            {
                'slot': 'music',
                'use': 'in_place',
                'path': '/mnt/usb/music',
                'new_files': False,
                'ready': False,
                'reason': 'Your music in /mnt/usb/music are not there now (/dev/sdd1 is not connected).',
            }
        ],
        'copies': [],
        'room': 7,
        'full': None,
    }
    return {
        'format': 'neko-media-folders-v1',
        'state': 'done',
        'message': '',
        'notes': [],
        'next': [],
        'kinds': [films, music],
        **parts,
    }


@unittest.skipUnless(NODE, 'node is not installed')
class MediaFoldersPageTests(unittest.TestCase):
    """The Media folders page (dashboard_harness.mjs: mediaFlow, mediaSignedOut)."""

    def test_a_look_that_does_not_reach_the_server_is_tried_again(self):
        """One failed look at a change at work (a network hiccup) does not stop the page
        looking, so it never says "Working on it" for ever."""
        (flow,) = page(('mediaHiccup', {}))
        self.assertIn('Working on it', flow['during'])
        self.assertTrue(flow['looksAgain'])
        self.assertIn('Your films are connected.', flow['after'])
        self.assertNotIn('Working on it', flow['after'])
        during, after = marks_each('mediaHiccup', {})
        self.assertIn('media-outcome:working', during)
        self.assertIn('media-outcome:done', after)
        self.assertNotIn('media-outcome:working', after)

    def test_the_page_looks_then_shows_each_kind_with_its_folders_and_where_downloads_go(self):
        (flow,) = page(('mediaFlow', {'result': media_result(message='Your films are connected.')}))
        # A look is asked for (root does it), then its answer is read.
        self.assertEqual(
            flow['looked'],
            [['/api/control/media-change', {'change': 'look'}], ['/api/control/media-state', {}]],
        )
        shown = flow['page']
        for words in (
            'Done',
            'Your films are connected.',
            'Films',
            'NekoServer library',
            '/mnt/nekoserver-media/library/movies',
            '/mnt/nas/films',
            'Used where it is',
            'New downloads go here',
            'Send new downloads here',  # back to the library
            'Disconnect folder',
            'Music',
            'Not ready',
            '/dev/sdd1 is not connected',
            'This server does not download new music',
        ):
            self.assertIn(words, shown)
        # Where the films' new downloads go is said once, at the folder that takes them.
        self.assertEqual(shown.count('New downloads go here'), 1)
        self.assertIn('Add a folder', flow['form'])
        self.assertIn('Pick a folder', flow['form'])
        page_marks, form_marks = marks_each('mediaFlow', {'result': media_result(message='Your films are connected.')})
        self.assertLessEqual({'media-add-form', 'media-pick'}, form_marks)
        self.assertIn('media-outcome:done', page_marks)
        self.assertIn('Nothing in the folder is copied, moved or changed', flow['form'])
        # A kind with all its folders: the form says so, in the server's (and setup's) words.
        full = media_result()
        full['kinds'][0] = {**full['kinds'][0], 'room': 0, 'full': 'Your films have 8 folders connected already.'}
        (flow,) = page(('mediaFlow', {'result': full}))
        self.assertIn('Your films have 8 folders connected already.', flow['form'])

    def test_the_form_sends_the_folder_how_and_whether_new_downloads_go_there(self):
        (flow,) = page(
            ('mediaFlow', {'result': media_result(), 'add': {'path': '  /mnt/nas/new films ', 'downloads': True}})
        )
        self.assertEqual(
            flow['formSent'][-1],
            {'change': 'add', 'kind': 'movies', 'path': '/mnt/nas/new films', 'how': 'in_place', 'downloads': True},
        )
        # A slash at the end (as a terminal completes a folder) names the same folder: the
        # server must not refuse it as "Type the folder as a full path, starting with /".
        (slash,) = page(
            ('mediaFlow', {'result': media_result(), 'add': {'path': '/mnt/nas/films//', 'downloads': False}})
        )
        self.assertEqual(slash['formSent'][-1]['path'], '/mnt/nas/films')
        # A folder that is copied takes no new downloads: the box goes off with it.
        (copy,) = page(
            ('mediaFlow', {'result': media_result(), 'add': {'path': '/mnt/old', 'downloads': True, 'how': 'copy'}})
        )
        self.assertEqual(copy['formSent'][-1]['how'], 'copy')
        self.assertIs(copy['formSent'][-1]['downloads'], False)

    def test_a_refusal_and_the_next_steps_are_said_in_the_servers_words(self):
        refused = media_result(state='refused', message='No drive or share is open at /mnt/nas now.')
        (flow,) = page(('mediaFlow', {'result': refused}))
        self.assertIn('Not done', flow['page'])
        self.assertIn('media-outcome:refused', marks('mediaFlow', {'result': refused}))
        self.assertIn('No drive or share is open at /mnt/nas now.', flow['page'])
        steps = media_result(next=['Seerr: Open Seerr, Settings, Services, Radarr, and choose /data/existing/movies'])
        (flow,) = page(('mediaFlow', {'result': steps}))
        self.assertIn('What to do next', flow['page'])
        self.assertIn('choose /data/existing/movies', flow['page'])
        said = page(
            ('mediaOutcome', {'working': True, 'result': {'state': 'working', 'message': 'Telling the apps…'}}),
            ('mediaOutcome', {'working': False, 'result': {'state': 'failed', 'message': 'It stopped.'}}),
            ('mediaOutcome', {'working': False, 'result': None}),
            (
                'mediaOutcome',
                {'working': False, 'result': {'state': 'partial', 'message': 'Connected. Not every step.'}},
            ),
        )
        self.assertEqual(
            said,
            [
                ['starting', 'Working on it…', 'Telling the apps…'],
                ['fail', 'Failed', 'It stopped.'],
                None,
                ['warning', 'Partly done', 'Connected. Not every step.'],
            ],
        )
        # A step that did not finish is named under What to do next.
        jellyfin = "Jellyfin's library was not updated: it did not answer. Check that Jellyfin runs (Your apps)."
        (flow,) = page(('mediaFlow', {'result': media_result(state='partial', next=[jellyfin])}))
        self.assertIn('Partly done', flow['page'])
        self.assertIn(jellyfin, flow['page'])
        self.assertIn('media-outcome:partial', marks('mediaFlow', {'result': media_result(state='partial')}))

    def test_opening_the_page_looks_afresh_and_still_says_a_change_that_failed(self):
        # A copy into the library failed overnight: opening the page looks again (a drive
        # may have moved since), and the look's answer still says how the copy ended.
        failed = {'state': 'failed', 'message': 'The copy stopped.', 'next': ['Free some room'], 'asked': {}}
        looked = media_result(asked={'change': 'look'}, last_change=failed)
        (flow,) = page(('mediaFlow', {'result': looked}))
        self.assertIn(['/api/control/media-change', {'change': 'look'}], flow['looked'])
        self.assertIn('Failed', flow['page'])
        self.assertIn('Free some room', flow['page'])
        self.assertIn('media-outcome:failed', marks('mediaFlow', {'result': looked}))
        # A change that ended well is not said again after a look.
        (flow,) = page(('mediaFlow', {'result': media_result(asked={'change': 'look'}, last_change=media_result())}))
        self.assertNotIn('Last change', flow['page'])
        well = media_result(asked={'change': 'look'}, last_change=media_result())
        self.assertFalse({m for m in marks('mediaFlow', {'result': well}) if m.startswith('media-outcome:')})
        # The last answer being a change's (the Drives page's "Use for films, shows or
        # music" waits for a look after it) still sends a look.
        (flow,) = page(('mediaFlow', {'result': media_result(asked={'change': 'add'})}))
        self.assertIn(['/api/control/media-change', {'change': 'look'}], flow['looked'])

    def test_a_look_the_server_refuses_is_said_never_shown_as_no_media(self):
        # With the app SSD unplugged the look is refused: the page says the SSD is away,
        # never "This server plays no films, shows or music" or every folder Ready.
        ssd = {
            'ok': False,
            'error': 'E47',
            'message': 'Your apps drive is not connected, so your media folders cannot change now.',
        }
        (first, later, busy) = page(
            ('mediaFlow', {'result': None, 'look': ssd}),
            ('mediaFlow', {'result': media_result(), 'look': ssd}),
            # Refused only because a change is at work: the page follows that change.
            ('mediaFlow', {'result': media_result(state='working'), 'look': ssd, 'working': True}),
        )
        self.assertIn('apps drive is not connected', first['page'])
        self.assertIn('Not checked', first['page'])
        self.assertNotIn('plays no films', first['page'])
        self.assertIn('apps drive is not connected', later['page'])
        self.assertIn('from the last check', later['page'])
        self.assertNotIn('Not checked', busy['page'])
        self.assertIn('Working', busy['page'])
        self.assertIn('media-not-looked', marks('mediaFlow', {'result': None, 'look': ssd}))
        working = marks('mediaFlow', {'result': media_result(state='working'), 'look': ssd, 'working': True})
        self.assertNotIn('media-not-looked', working)
        self.assertIn('media-outcome:working', working)

    def test_the_folders_stay_shown_while_a_change_is_at_work(self):
        # While a change is at work (a copy into the library takes hours) the page still
        # shows the folders, not only "Looking at your folders…".
        working = {'format': 'neko-media-folders-v1', 'state': 'working', 'message': 'Copying… Telling the apps…'}
        before = {'ok': True, 'working': False, 'result': media_result()}
        (flow,) = page(('mediaFlow', {'result': working, 'working': True, 'before': before}))
        self.assertIn('Copying… Telling the apps…', flow['page'])
        self.assertIn('/mnt/nas/films', flow['page'])
        self.assertNotIn('Looking at your folders', flow['page'])

    def test_music_used_where_it_is_is_asked_about_the_backup_in_setups_words(self):
        # The backup question setup asks, with its words (sent by
        # the server: existing_page.backup_question), and the answer sent with the folder.
        sys.path.insert(0, str(ROOT))
        import existing_page
        import questions

        asked = existing_page.backup_question()
        result = media_result()
        result['kinds'] = [{**result['kinds'][1], 'backup_question': asked}]
        result['kinds'][0]['folders'][0]['backup_said'] = existing_page.BACKED_UP[False]
        (yes, no, copied) = page(
            ('mediaFlow', {'result': result, 'add': {'path': '/mnt/nas/music', 'downloads': False}}),
            ('mediaFlow', {'result': result, 'add': {'path': '/mnt/nas/music', 'downloads': False, 'backup': False}}),
            ('mediaFlow', {'result': result, 'add': {'path': '/mnt/nas/music', 'downloads': False, 'how': 'copy'}}),
        )
        self.assertEqual(asked['title'], questions.Q['existing_backup']['title'])
        # For a folder made on an Extra drive the server sends the words the page made before
        # (2.0.0-rc.13 replaced the share's place in them itself).
        self.assertEqual(asked['hint_made'], asked['hint'].replace('on the network share', 'in the new folder'))
        self.assertNotEqual(asked['hint_made'], asked['hint'])
        for words in (asked['title'], asked['choices'][0]['label'], asked['choices'][1]['label']):
            self.assertIn(words, yes['form'])
        self.assertIn('Backup: not backed up by NekoServer.', yes['page'])
        self.assertIs(yes['formSent'][-1]['backup'], True)  # Enter's answer in setup
        self.assertIs(no['formSent'][-1]['backup'], False)
        self.assertNotIn('backup', copied['formSent'][-1])  # a copy is in the library's backup
        # Films are never asked.
        (films,) = page(('mediaFlow', {'result': media_result(), 'add': {'path': '/mnt/nas/f', 'downloads': False}}))
        self.assertNotIn('backup', films['formSent'][-1])

    def test_a_copy_at_work_shows_how_far_it_is_and_that_backups_wait(self):
        # The copy's progress comes from the server (the
        # job's own file), so a reload or a second browser shows the same.
        said = 'Copying /mnt/nas/shows into the library. Backups and monthly updates wait until the copy is done.'
        working = {'format': 'neko-media-folders-v1', 'state': 'working', 'message': said}
        progress = {'files_done': 3, 'files_total': 10, 'bytes_done': 3_000_000_000, 'bytes_total': 12_500_000_000}
        (flow, none) = page(
            ('mediaFlow', {'result': working, 'working': True, 'progress': progress}),
            ('mediaFlow', {'result': working, 'working': True, 'progress': None}),
        )
        self.assertIn('Backups and monthly updates wait until the copy is done.', flow['page'])
        self.assertIn('3 of 10 files copied (3.0\xa0GB of 12.5\xa0GB)', flow['page'])
        self.assertNotIn('files copied', none['page'])

    def test_without_the_pin_nothing_is_asked_or_shown(self):
        (out,) = page(('mediaSignedOut', None))
        self.assertEqual(out['sent'], [])
        self.assertEqual(out['form'], 0)
        self.assertIn('Unlock media folders', out['page'])
        self.assertIn('media-unlock', marks('mediaSignedOut', None))


@unittest.skipUnless(NODE, 'node is not installed')
class MonitorCardTests(unittest.TestCase):
    def test_a_check_in_switched_off_shows_not_set_up_not_its_old_result(self):
        # A heartbeat switched off in setup leaves its last result in /run (collect.rs reads
        # it with the timer gone); Server health must not show "Passed" beside "Not set up".
        gone = {'status': 'pass', 'timer': {'installed': False, 'active': False}}
        off = {'status': 'fail', 'timer': {'installed': True, 'active': False}}  # setup: wanted false
        on = {'status': 'fail', 'timer': {'installed': True, 'active': True}}
        # systemd too busy to answer (collect.rs timer_of): not known to be off.
        busy = {'status': 'pass', 'timer': {'installed': True, 'active': False, 'known': False}}
        said = page(('monitorBadge', gone), ('monitorBadge', off), ('monitorBadge', on), ('monitorBadge', busy))
        self.assertEqual(said, [['neutral', 'Not set up'], ['neutral', 'Off'], ['fail'], ['pass']])


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(NODE, 'node is not installed')
class DownloadVpnCardTests(unittest.TestCase):
    """The Downloads through a VPN card on the Apps page (DOWNLOAD-VPN.md)."""

    def card(self, vpn, **asked):
        return page(['vpnCard', {'status': status(download_vpn=vpn), **asked}])[0]

    def test_up_it_says_so_with_the_address_it_shows_outside(self):
        said = self.card({'state': 'up', 'on': True, 'wanted': True, 'file': 'wireguard', 'address': '185.159.157.9'})
        words = said['words']
        self.assertIn('Connected', words)
        self.assertEqual(said['parts'], ['vpn:connected'])
        self.assertIn('your downloads come from 185.159.157.9, not your home address.', words)
        self.assertIn('VPN file: WireGuard.', words)
        self.assertIn('Free VPN plans usually forbid', words)
        self.assertIn('Switch VPN off', words)
        self.assertIn('Use this file', words)

    def test_down_it_says_downloads_are_stopped_and_nothing_leaves_from_home(self):
        said = self.card({'state': 'down', 'on': True, 'wanted': True, 'file': 'openvpn'})
        words = said['words']
        self.assertIn('Not connected', words)
        self.assertEqual(said['parts'], ['vpn:down'])
        self.assertIn('Downloads are stopped until it connects', words)
        self.assertIn('nothing goes out from your home address', words)

    def test_streaming_in_jellyfin_is_said_to_use_the_home_address_with_how_to_switch_it_off(self):
        words = self.card({'state': 'up', 'on': True, 'wanted': True, 'file': 'wireguard', 'streaming': True})['words']
        self.assertIn('does not use this VPN. What it streams still comes from your home address', words)
        self.assertIn('P2P Stream and choose Disable', words)
        self.assertIn('"streaming": false under "onboarding"', words)
        self.assertNotIn('P2P Stream', self.card({'state': 'off', 'file': None})['words'])

    def test_off_without_a_file_it_offers_only_the_file(self):
        said = self.card({'state': 'off', 'on': False, 'wanted': False, 'file': None})
        self.assertIn('Off', said['words'])
        self.assertEqual(said['parts'], ['vpn:off'])
        self.assertIn('qBittorrent downloads from your home address.', said['words'])
        self.assertIn('No VPN file saved yet.', said['words'])
        self.assertNotIn('Switch VPN on', said['words'])
        self.assertIn('Use this file and switch VPN on', said['words'])
        self.assertEqual(said['keys'], ['vpn-file'], 'no switch without a file, only the file')

    def test_no_card_without_qbittorrent_and_no_buttons_with_the_drive_away(self):
        self.assertIsNone(page(['vpnCard', {'status': status()}])[0])
        said = self.card({'state': 'unknown'})
        self.assertIn('NekoServer can’t tell while the apps drive is not connected.', said['words'])
        self.assertNotIn('Use this file', said['words'])
        self.assertEqual(said['keys'], [])

    def test_docker_not_answering_keeps_the_buttons(self):
        said = self.card({'state': 'no_answer', 'on': True, 'wanted': True, 'file': 'wireguard'})
        words = said['words']
        self.assertIn('Docker did not answer just now', words)
        self.assertNotIn('apps drive is not connected', words)
        self.assertIn('Switch VPN off', words)
        self.assertIn('Use this file', words)
        self.assertEqual(said['keys'], ['vpn-switch', 'vpn-file'])

    def test_the_switch_sends_on_or_off(self):
        said = self.card({'state': 'off', 'wanted': False, 'file': 'wireguard'}, press='vpn-switch')
        self.assertEqual(said['sent'][0], ['/api/control/download-vpn', {'switch': 'on'}])
        said = self.card({'state': 'up', 'wanted': True, 'file': 'wireguard'}, press='vpn-switch')
        self.assertEqual(said['sent'][0], ['/api/control/download-vpn', {'switch': 'off'}])

    def test_a_new_file_is_sent_with_its_login_and_the_password_is_cleared(self):
        text = 'client\nremote 1.2.3.4 1194\nauth-user-pass\n'
        said = self.card(
            {'state': 'off', 'wanted': False, 'file': None},
            file={'text': text},
            user='me',
            password='secret',
        )
        self.assertEqual(
            said['sent'][0],
            ['/api/control/download-vpn', {'file': text, 'switch': 'on', 'user': 'me', 'password': 'secret'}],
        )
        self.assertEqual(said['password'], '')
        # No login typed: none is sent (the one kept before is used).
        said = self.card({'state': 'up', 'wanted': True, 'file': 'wireguard'}, file={'text': '[Interface]\n'})
        self.assertEqual(said['sent'][0][1], {'file': '[Interface]\n', 'switch': 'on'})

    def test_no_file_or_one_too_big_is_said_and_nothing_sent(self):
        said = self.card({'state': 'off', 'file': None}, file={})
        self.assertEqual(said['sent'], [])
        self.assertIn('Choose the file you downloaded', said['said'])
        said = self.card({'state': 'off', 'file': None}, file={'text': 'x', 'size': 40000})
        self.assertEqual(said['sent'], [])
        self.assertIn('too big to be a VPN file', said['said'])
        # The page says it in the very words the server would.
        self.assertIn(said['said'], (ROOT / 'runtime' / 'src' / 'download_vpn.rs').read_text())

    def test_a_change_that_did_not_take_effect_is_said_with_a_way_to_try_again(self):
        vpn = {'state': 'off', 'on': False, 'wanted': True, 'file': 'wireguard', 'not_applied': True}
        said = self.card({**vpn, 'message': 'Nothing was changed yet: a backup was still running.'})
        self.assertIn('Not switched on yet', said['words'])
        self.assertEqual(said['parts'], ['vpn:not_on_yet'])
        self.assertIn('qBittorrent is stopped, still downloads from your home address', said['words'])
        self.assertIn('a backup was still running', said['words'])
        said = self.card(vpn, press='vpn-again')
        self.assertEqual(said['sent'][0], ['/api/control/download-vpn', {'switch': 'on'}])
        off = self.card({'state': 'up', 'on': True, 'wanted': False, 'file': 'wireguard', 'not_applied': True})
        self.assertIn('Not switched off yet', off['words'])
        self.assertNotIn('Connected', off['words'])
        self.assertEqual(off['parts'], ['vpn:not_off_yet'])
        applied = self.card({'state': 'up', 'on': True, 'wanted': True, 'file': 'wireguard', 'not_applied': False})
        self.assertNotIn('Retry', applied['words'])
        self.assertNotIn('vpn-again', applied['keys'])

    def test_its_alert_opens_the_vpns_own_guide(self):
        alert = {'id': 'download-vpn:down', 'level': 'warning', 'title': 'Downloads stopped', 'detail': 'x'}
        issues = page(['issueDetails', status(alerts=[alert])])[0]
        self.assertEqual([i['guide'] for i in issues if i['id'] == 'download-vpn:down'], ['vpn'])


class StreamingKeyAlertTests(unittest.TestCase):
    """Streaming in Jellyfin without its TMDB key: Needs attention lists it, and its
    guide leads to the card on Your apps that takes the key."""

    def test_its_alert_opens_a_guide_that_leads_to_the_card(self):
        alert = {
            'id': 'jellyfin:streaming-key',
            'level': 'warning',
            'title': 'Streaming in Jellyfin needs a free TMDB key',
            'detail': 'x',
        }
        issues = page(['issueDetails', status(alerts=[alert])])[0]
        shown = [i for i in issues if i['id'] == 'jellyfin:streaming-key']
        self.assertEqual([(i['guide'], i['level']) for i in shown], [('streaming', 'warning')])
        self.assertEqual(shown[0]['title'], 'Streaming in Jellyfin needs a free TMDB key')
        source = (ROOT / 'dashboard/app.js').read_text()
        guide = source[source.index('  streaming: {') : source.index('  startup: {')]
        for said in ('themoviedb.org', 'Settings, then API', 'Open Apps', '“Streaming in Jellyfin needs a TMDB key”'):
            self.assertIn(said, guide)
        # The card's own heading is the one the guide names.
        self.assertIn("el('strong', '', 'Streaming in Jellyfin needs a TMDB key')", source)

    def test_a_refused_key_stays_in_the_field(self):
        # A refusal (a Drives move at work, say) must not make the person paste it again.
        source = (ROOT / 'dashboard/app.js').read_text()
        card = source[source.index('function streamingKeyCard(') :]
        self.assertLess(card.index("appAction('app-streaming-key'"), card.index("input.value = ''"))

    @unittest.skipUnless(NODE, 'node is not installed')
    def test_the_card_says_why_the_key_pasted_last_was_not_taken(self):
        why = 'Streaming in Jellyfin could not take the key yet (Jellyfin is restarting). It is kept.'
        said, plain = page(
            ['streamingKeyCard', status(streaming_key_needed=True, streaming_key_why=why)],
            ['streamingKeyCard', status(streaming_key_needed=True)],
        )
        self.assertIn(why, said)
        self.assertIn('Streaming in Jellyfin needs a TMDB key', plain)
        self.assertNotIn('could not take the key', plain)


@unittest.skipUnless(NODE, 'node is not installed')
class LateAnswerTests(unittest.TestCase):
    """Two looks of a page on their way, the newer answered first: the page keeps the newer
    one (the audit's C5 and C6), and a reading asked for after a change is never dropped
    because another was on its way (C7)."""

    def test_an_older_answer_never_replaces_a_newer_one(self):
        for which in ('nest', 'drives', 'media'):
            with self.subTest(which=which):
                self.assertEqual(page(('lateAnswers', which)), [2])

    def test_the_folder_picker_shows_the_folder_opened_last(self):
        self.assertEqual(page(('lateAnswers', 'browse')), ['/mnt/2'])

    def test_a_reading_asked_for_while_one_is_on_its_way_follows_it(self):
        self.assertEqual(page(('loadAgain', {})), [[1, 2]])


@unittest.skipUnless(NODE, 'node is not installed')
class UpdatesSettingsTests(unittest.TestCase):
    """The settle days and the auto-upgrade switch setup now gives the dashboard (529724cf),
    and an update night's failures that Update now on another app leaves standing."""

    def test_the_nekoserver_tab_says_when_upgrades_by_itself_are_off(self):
        def reading(auto):
            available = {'tag': 'v9.0.0', 'first_seen': time.time()}
            release = {'available': available, 'auto_upgrade': auto, 'settle_days': 14, 'checked_at': time.time()}
            return status(nekoserver_release=release, backups=[])

        off, on = page(('nekoserverWords', reading(False)), ('nekoserverWords', reading(True)))
        self.assertIn('Automatic upgrades: off', off)
        self.assertNotIn('Installs automatically', off)
        self.assertIn('Upgrades automatically after a release has waited 14 days', on)
        self.assertIn('Installs automatically', on)
        self.assertNotIn('installs-by-itself', marks('nekoserverWords', reading(False)))
        self.assertIn('installs-by-itself', marks('nekoserverWords', reading(True)))

    def test_the_apps_tab_says_the_settle_days_chosen(self):
        [words] = page(('appsTabWords', status(waiting_updates={'settle_days': 14, 'apps': []}, backups=[])))
        self.assertIn('Each one waits 14 days', words)

    def test_the_nights_other_failures_stay_after_update_now(self):
        # Update now on Jellyfin after a night where Sonarr's update failed: the report is
        # done in part with Sonarr's line (maintenance.rs standing_failures), and its alert stays.
        sonarr = 'Sonarr 4.1: it did not start; undone, sonarr runs its previous version'
        job = {
            'id': 'updates',
            'name': 'Update night',
            'status': 'partial',
            'reason': sonarr,
            'last_success': time.time(),
        }
        alert = {'id': 'backup:updates', 'level': 'warning', 'title': 'Update night needs attention', 'detail': sonarr}
        reading = status(waiting_updates={'settle_days': 7, 'apps': []}, backups=[job], alerts=[alert])
        words, issues = page(('appsTabWords', reading), ('issueDetails', reading))
        self.assertIn(sonarr, words)
        self.assertIn(('job:updates', sonarr), [(i['id'], i['detail']) for i in issues])
