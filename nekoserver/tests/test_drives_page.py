"""The dashboard's Drives page (storage from the dashboard): what the last storage job's end
says, the line each disk is shown with, and the typed confirm compared as the server
compares it."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

from test_dashboard_page import NODE, page

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(NODE, 'node is not installed')
class DrivesPageTests(unittest.TestCase):
    def test_the_last_job_is_said_in_its_own_words_for_every_end(self):
        said = page(
            ('driveOutcome', {'working': True, 'step_words': 'Copying your photos while the apps keep running'}),
            ('driveOutcome', {'working': False, 'result': {'state': 'done', 'message': 'Your photos are on d3.'}}),
            ('driveOutcome', {'working': False, 'result': {'state': 'failed', 'message': 'Not enough room.'}}),
            ('driveOutcome', {'working': False, 'result': {'state': 'problem', 'message': 'Moved, but setup failed.'}}),
            (
                'driveOutcome',
                {'working': False, 'result': {'state': 'undone', 'message': 'Put back.', 'power_cut': True}},
            ),
            (
                'driveOutcome',
                {'working': False, 'result': {'state': 'resumed', 'message': 'Moved.', 'power_cut': True}},
            ),
            # The job's own words already name the power cut: it is said once.
            (
                'driveOutcome',
                {
                    'working': False,
                    'result': {
                        'state': 'resumed',
                        'message': 'The power went off during the job; it was finished at the start.',
                        'power_cut': True,
                    },
                },
            ),
            ('driveOutcome', {'working': False, 'unfinished': True, 'result': {'state': 'working'}}),
            ('driveOutcome', {'working': False, 'result': {'state': 'working', 'message': 'Copying'}}),
            ('driveOutcome', {'working': False, 'result': None}),
            ('driveOutcome', None),
        )
        cut = ' The power went off during it.'
        self.assertEqual(
            said,
            [
                ['starting', 'Working on it…', 'Copying your photos while the apps keep running'],
                ['pass', 'Done', 'Your photos are on d3.'],
                ['fail', 'Not done', 'Not enough room.'],
                ['warning', 'Done, with a problem', 'Moved, but setup failed.'],
                ['warning', 'Put back as it was', 'Put back.' + cut],
                ['pass', 'Finished after a restart', 'Moved.' + cut],
                [
                    'pass',
                    'Finished after a restart',
                    'The power went off during the job; it was finished at the start.',
                ],
                [
                    'warning',
                    'Not finished yet',
                    'A change was cut off. It is finished or put back at the next start, or now with Try again.',
                ],
                # A run that ended without saying how is never "working" for ever.
                ['fail', 'Not done', 'It stopped before it had finished. Nothing else was changed.'],
                None,
                None,
            ],
        )

    def test_the_typed_confirm_ignores_case_and_runs_of_spaces_as_the_server_does(self):
        said = page(
            ('confirmMatches', ['4 TB 4567', '4 TB 4567']),
            ('confirmMatches', ['  4  tb   4567 ', '4 TB 4567']),
            ('confirmMatches', ['4 TB 4568', '4 TB 4567']),
            ('confirmMatches', ['4TB 4567', '4 TB 4567']),
            ('confirmMatches', ['', '']),
            ('confirmMatches', ['anything', None]),
            ('confirmMatches', ['Delete photos', 'delete photos']),
        )
        self.assertEqual(said, [True, True, False, False, False, False, True])

    def test_the_page_looks_again_by_itself_when_its_look_is_not_of_these_disks(self):
        """The page asks for a fresh look at the disks when the disks shown are not the ones looked
        at, and when the look is from before the server started (once for each reason): a disk
        plugged in while the server was off must not be offered as an older look found it."""
        hdd = {'by_id': 'ata-HDD_1', 'serial': 'S1', 'size_bytes': 4000}
        new = {'by_id': 'usb-NEW_2', 'serial': 'S2', 'size_bytes': 8000}
        now = 1_800_000_000

        def shown(disks, uptime=3600):
            return {'generated_at': now, 'metrics': {'uptime_seconds': uptime}, 'disks': disks}

        def look(disks, at=now - 60):
            return {'ok': True, 'looked_at': at, 'look': {'disks': disks}}

        said = page(
            ('drivesLookStale', [shown([hdd]), look([dict(hdd, offer=None)])]),  # the same disks, a fresh look
            ('drivesLookStale', [shown([hdd, new]), look([hdd])]),  # one plugged in since
            ('drivesLookStale', [shown([hdd]), look([hdd, new])]),  # one taken out since
            ('drivesLookStale', [shown([dict(hdd, size_bytes=9000)]), look([hdd])]),  # another disk in its place
            ('drivesLookStale', [shown([hdd], uptime=30), look([hdd])]),  # looked at before this start
            ('drivesLookStale', [shown([hdd]), {'ok': True, 'looked_at': None}]),  # never: the first look's own rule
            ('drivesLookStale', [shown([]), look([hdd])]),  # no status yet says nothing about the disks
            ('drivesLookStale', [{}, look([hdd])]),
        )
        self.assertEqual([bool(why) for why in said], [False, True, True, True, True, False, False, False])
        self.assertTrue(said[1].startswith('disks:') and said[4].startswith('start:'))
        self.assertNotEqual(said[1], said[2])  # each its own reason, so each is looked at once
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('stale !== DRIVES.lookedFor', source)

    def test_the_media_folders_are_looked_at_again_each_time_their_page_is_come_to(self):
        """Films and shows moved on the Drives page are shown in their new place on Media folders
        without loading the page again."""
        source = (ROOT / 'dashboard/app.js').read_text()
        route = source[source.index('function route() {') :]
        route = route[: route.index('\n}\n')]
        self.assertRegex(route, r"state\.route === 'media' && before !== 'media'\) \{[^}]*MEDIA\.asked = false;")

    def test_a_drives_own_button_opens_the_form_for_that_drive(self):
        """A drive's own button opens the form for that drive: a kind it can take is kept, and when
        the form's kind already has a folder there another kind is chosen, never another drive
        without a word."""
        d4, d5 = {'drive': 'd4', 'words': 'Extra drive d4'}, {'drive': 'd5', 'words': 'Extra drive d5'}
        kinds = [
            {'kind': 'movies', 'drives': [d5]},  # d4 has a films folder already
            {'kind': 'tv', 'drives': [d4, d5]},
            {'kind': 'music', 'drives': [d4]},
        ]
        form = {'kind': 'movies', 'how': 'in_place', 'drive': 'd4', 'asked': 'd4', 'path': ''}
        (said, left), (kept, music), (none, other), (nothing, untouched) = page(
            ('mediaAskedDrive', [kinds, form]),
            # A kind the drive can take is kept as it was chosen.
            ('mediaAskedDrive', [kinds, {**form, 'kind': 'music'}]),
            # Nothing more to make on it: said, and never another drive in its place.
            ('mediaAskedDrive', [[{'kind': 'movies', 'drives': [d5]}], form]),
            # The form opened from the menu: left as it is.
            ('mediaAskedDrive', [kinds, {**form, 'asked': ''}]),
        )
        # A drive made a minute ago is in no earlier look: the form waits for the look the
        # button asked for, and what was asked is kept.
        ((waiting, kept_form),) = page(('mediaAskedDrive', [[{'kind': 'movies', 'drives': []}], form, False]))
        self.assertEqual((waiting, kept_form['asked']), ('Looking at what that drive can be used for…', 'd4'))
        self.assertEqual((said, left['kind'], left['how'], left['drive'], left['asked']), ('', 'tv', 'made', 'd4', ''))
        self.assertEqual((kept, music['kind'], music['drive']), ('', 'music', 'd4'))
        self.assertIn('can take no new folder for films, shows or music now', none)
        self.assertEqual((other['how'], other['drive']), ('in_place', 'd4'))
        self.assertEqual((nothing, untouched['kind'], untouched['how']), ('', 'movies', 'in_place'))
        # The button is off while a change of the drives is at work, as the others are.
        app = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')
        self.assertIn('media.disabled = busy;', app)

    def test_a_new_drive_is_used_one_of_three_ways_each_with_what_it_means(self):
        """Extra room (the old drive is filled first), continue on this drive (new ones there from
        now on, the old ones stay), or replace the old drive (everything is copied). Each choice
        has an (i) that says what it means."""
        films, music, none = page(
            ('mediaWays', [{'kind': 'movies', 'words': 'films', 'downloads': True}]),
            ('mediaWays', [{'kind': 'music', 'words': 'music', 'downloads': True}]),
            ('mediaWays', [{'kind': 'tv', 'words': 'shows', 'downloads': False}]),
        )
        self.assertEqual(
            [(way, label) for way, label, _ in films],
            [
                ('room', 'Add as extra room'),
                ('continue', 'Continue on this drive'),
                ('replace', 'Replace the old drive'),
            ],
        )
        room, on, replace = (means for _, _, means in films)
        self.assertIn('until it is nearly full (less than 10 GB free)', room)
        self.assertIn('Nothing is moved', room)
        self.assertIn('saved on this drive from now on', on)
        self.assertIn('stays on the old drive and keeps playing', on)
        self.assertIn('All your films and shows are copied to this drive', replace)  # kept together
        self.assertIn('stays until you delete it', replace)
        self.assertIn('All your music is copied to this drive, and the apps use it there', music[2][2])
        # A server that downloads none of that kind has no "new ones" to send anywhere.
        self.assertEqual([way for way, _, _ in none], ['own', 'replace'])
        self.assertIn('does not download new shows', none[0][2])
        app = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')
        # The (i): opened by a press, and by the pointer resting on it for three seconds.
        self.assertIn('const INFO_HOVER = 3000;', app)
        self.assertIn("press.setAttribute('aria-describedby', box.id);", app)
        self.assertIn("box.setAttribute('role', 'tooltip');", app)
        # Extra room is sent as its own choice, never together with "from now on".
        self.assertIn("downloads: f.way === 'continue'", app)
        self.assertIn('body.when_full = true;', app)
        # The 10 GB the words name is the server's own number.
        import json

        shared = json.loads((ROOT / 'runtime/src/shared.json').read_text())
        self.assertEqual(shared['media_folders']['full_below_gb'], 10)

    def test_a_disk_is_one_line_of_what_it_is(self):
        said = page(
            (
                'diskLine',
                {'model': 'WDC WD40EFRX', 'size_bytes': 4000787030016, 'transport': 'sata', 'rotational': True},
            ),
            ('diskLine', {'model': 'Samsung 990', 'size_bytes': 1e12, 'transport': 'nvme', 'rotational': False}),
            ('diskLine', {'size_bytes': 16e9, 'transport': 'usb'}),
            ('diskLine', {}),
        )
        self.assertEqual(
            said,
            # bytes() keeps the number and its unit together (a no-break space).
            ['WDC WD40EFRX · 4.0 TB · SATA HDD', 'Samsung 990 · 1.0 TB · NVMe SSD', 'Disk · 16.0 GB · USB', 'Disk · —'],
        )

    def test_a_move_says_all_apps_pause_for_its_last_step_and_how_long_that_took_last_time(self):
        said = page(
            ('moveWords', ['photos', None]),
            ('moveWords', ['photos', {'state': 'done', 'paused_seconds': None}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': 42}]),
            ('moveWords', ['films', {'state': 'undone', 'paused_seconds': 1}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': -3}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': '9'}]),
            ('moveWords', ['music', None]),
        )
        plain = (
            'are copied while the apps keep running. For the last step all apps pause and start again by themselves.'
        )
        self.assertEqual(
            said,
            [
                f'Your photos {plain}',
                f'Your photos {plain}',
                f'Your films {plain} Last time that took 42 seconds.',
                f'Your films {plain} Last time that took 1 second.',
                f'Your films {plain}',
                f'Your films {plain}',
                'Your music is' + plain[3:],  # not "Your music are"
            ],
        )

    def test_a_short_e21_while_a_job_works_keeps_the_page_and_its_last_answer(self):
        # Setup's own dashboard step restarts the control service for 1-2 s in every run, a
        # Drives job's too; the page keeps what it showed instead of saying E21 alone.
        self.assertEqual(
            page(
                ('drivesReach', [True, None, False]),
                ('drivesReach', [True, 'E21', True]),
                ('drivesReach', [True, 'E21', False]),
                ('drivesReach', [False, None, True]),
            ),
            [
                {'keep': True, 'draw': True, 'ask': True},
                {'keep': True, 'draw': True, 'ask': False},
                {'keep': True, 'draw': False, 'ask': False},
                {'keep': False, 'draw': False, 'ask': False},
            ],
        )

    def test_a_kind_backed_up_on_its_own_drive_says_same_drive(self):
        said = page(
            ('kindPlace', {'kind': 'photos', 'place_words': 'Extra drive d3', 'same_drive': True}),
            ('kindPlace', {'kind': 'photos', 'place_words': 'Extra drive d3', 'same_drive': False}),
            ('kindPlace', {}),
            ('kindPlace', {'kind': 'music', 'place_words': 'Extra drive d3', 'same_drive': True}),
        )
        # The badge names the drive only (a badge does not wrap, and would run past a phone's
        # edge).
        self.assertEqual(said[0][:2], ['warning', 'Extra drive d3'])
        self.assertTrue(said[0][2].startswith('Same drive as its backup: '), said[0][2])
        self.assertIn('not against losing that drive', said[0][2])
        self.assertIn('weekly copy on the USB drive is on another drive', said[0][2])
        self.assertEqual(said[1], ['pass', 'Extra drive d3', None])
        self.assertEqual(said[2], ['pass', 'Not known', None])
        # The weekly USB copy holds no music.
        self.assertIn('Music is not in the weekly USB copy', said[3][2])

    def test_a_stuck_job_names_its_drives_and_which_is_away(self):
        # "Try again" once every drive it needs is there; "Give it up" when one is away (or the
        # job names none).
        needs = [
            {'place': 'media', 'words': 'Media and backups drive', 'away': None},
            {'place': 'd3', 'words': 'Extra drive d3', 'away': 'missing'},
            {'place': 'd4', 'words': 'Extra drive d4', 'away': 'other'},
        ]
        said = page(('stuckNeeds', {'needs': needs}), ('stuckNeeds', None))
        self.assertEqual(
            said[0],
            {
                'lines': [
                    'Media and backups drive: connected',
                    'Extra drive d3: not connected',
                    'Extra drive d4: another disk is in its place',
                ],
                'away': ['Extra drive d3', 'Extra drive d4'],
                'named': True,
            },
        )
        self.assertEqual(said[1], {'lines': [], 'away': [], 'named': False})
        # Give it up for a job that names no drive is not about a lost drive.
        lost, let_go, again = page(
            ('stuckWords', ['data-give-up', True]),
            ('stuckWords', ['data-give-up', False]),
            ('stuckWords', ['data-retry', False]),
        )
        self.assertIn('Only for a drive that is lost for good.', lost)
        self.assertEqual(let_go, 'The change is let go: what is done stays, and the result says what is left.')
        self.assertTrue(again.startswith('The change is finished now'), again)
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("'data-retry'", source)
        self.assertIn("'data-give-up'", source)

    def test_a_move_beside_the_backups_needs_its_own_tick(self):
        said = page(
            ('besideTick', {'beside': ['photos']}),
            ('besideTick', {'beside': []}),
            ('besideTick', {}),
        )
        self.assertEqual(said, [True, False, False])
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('beside_ok: true', source)

    def test_an_old_copy_is_not_offered_for_deletion_while_the_files_now_are_out_of_reach(self):
        why = 'Media and backups drive is not connected. Your photos are on it, so the old copy may be the only copy.'
        said = page(
            ('oldCopyWhyNot', {'copy': 'a', 'delete_why_not': why}),
            ('oldCopyWhyNot', {'copy': 'a', 'delete_why_not': None}),
            ('oldCopyWhyNot', {'copy': 'a'}),
            ('oldCopyWhyNot', None),
        )
        self.assertEqual(said, [why, None, None, None])
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn('gone.disabled = busy || !!whyNot;', source)

    def test_a_move_back_promises_what_changed_since_only_when_it_can_copy_it(self):
        k = {'kind': 'photos', 'words': 'Photos', 'place_words': 'Extra drive d3'}
        away = 'Extra drive d3 is not connected (nothing is mounted at /mnt/nekoserver-drives/d3).'
        there, gone = page(
            ('moveBackWords', [k, {'copy': 'a', 'place_words': 'Apps drive', 'here_away': None}]),
            ('moveBackWords', [k, {'copy': 'a', 'place_words': 'Apps drive', 'here_away': away}]),
        )
        self.assertIn('with what changed since copied over first', there)
        self.assertTrue(gone.startswith(away), gone)
        self.assertNotIn('copied over', gone)
        self.assertIn('what was added or changed in your photos after the move is not in it', gone)
        self.assertIn('stays on the Extra drive d3, if it comes back', gone)

    def test_a_move_back_beside_the_backups_needs_the_same_tick_as_a_move_there(self):
        # The look gives each old copy the "beside" of a move back to its drive
        # (storage_jobs.py look); the job refuses the move back without the tick.
        said = page(
            ('besideTick', {'copy': 'a', 'beside': ['photos'], 'beside_words': 'Your photos would then be…'}),
            ('besideTick', {'copy': 'a', 'beside': [], 'beside_words': None}),
        )
        self.assertEqual(said, [True, False])
        source = (ROOT / 'dashboard/app.js').read_text()
        move_back = source[source.index('function moveBack(') : source.index('function deleteOld(')]
        self.assertIn('besideTick(copy)', move_back)
        self.assertIn('go({ beside_ok: true })', move_back)

    def test_a_change_that_could_not_be_finished_offers_try_again_and_give_it_up(self):
        said = page(
            ('stuckActions', {'working': False, 'unfinished': True, 'result': {'state': 'failed'}}),
            ('stuckActions', {'working': True, 'unfinished': True}),
            ('stuckActions', {'working': False, 'unfinished': False}),
            (
                'driveOutcome',
                {'working': False, 'unfinished': True, 'result': {'state': 'failed', 'message': 'Setup stopped.'}},
            ),
        )
        self.assertEqual(said[:3], [True, False, False])
        self.assertEqual(said[3], ['fail', 'Not finished', 'Setup stopped.'])
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("'data-retry'", source)
        self.assertIn("'data-give-up'", source)

    def test_the_page_is_in_the_menu_and_needs_the_control_service(self):
        html = (ROOT / 'dashboard/index.html').read_text(encoding='utf-8')
        nav = re.findall(r'data-route="([a-z]+)"', html)
        self.assertEqual(nav[nav.index('media') + 1], 'drives')  # beside Media folders
        self.assertIn('data-page="drives"', html)
        self.assertIn('<div id="drives-page"></div>', html)
        self.assertEqual(html.count('id="drives"'), 1)  # Server health's drive cards keep theirs
        app = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')
        for named in ('CONTROL_ROUTES', 'NEEDS_CONTROL'):
            (line,) = re.findall(named + r' = new Set\(\[([^\]]*)\]\)', app)
            self.assertIn("'drives'", line, named)
        # Every change goes through the contract's routes; the page names no command.
        for route in ('storage-state', 'storage-look', 'drive-use', 'drive-release', 'data-move'):
            self.assertIn("'" + route + "'", app)
        for route in ('data-move-back', 'data-delete-old', 'mirror-add'):
            self.assertIn("'" + route + "'", app)
        self.assertNotIn('/dev/sd', app)


if __name__ == '__main__':
    unittest.main()
