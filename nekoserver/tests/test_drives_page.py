"""The dashboard's Drives page (storage from the dashboard): what the last storage job's end
says, the line each disk is shown with, and the typed confirm compared as the server
compares it."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path

from test_dashboard_page import NODE, page

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import storage_jobs  # noqa: E402


@unittest.skipUnless(NODE, 'node is not installed')
class DrivesPageTests(unittest.TestCase):
    def test_a_missing_media_drive_is_named_with_what_to_do(self):
        """In the drill the page showed only the new disk, "Not in use", and never that the
        media drive was missing."""
        rows = [
            {'id': 'os', 'name': 'System drive', 'status': 'mounted'},
            {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted'},
            {'id': 'media_hdd', 'name': 'Media drive', 'status': 'missing'},
            {'id': 'd3', 'name': 'Extra drive d3', 'status': 'missing'},  # has its own card and button
        ]
        away, missing, wrong, silent = page(
            ('mainDrivesAway', {'storage': rows}),
            ('mainDriveAwayWords', rows[2]),
            ('mainDriveAwayWords', {**rows[2], 'status': 'wrong_drive'}),
            ('mainDriveAwayWords', {**rows[2], 'status': 'unavailable'}),
        )
        self.assertEqual([row['name'] for row in away], ['Media drive'])
        self.assertEqual(missing[:2], ['fail', 'Not connected'])
        self.assertIn('choose it in setup', missing[2])
        self.assertIn('sudo bash install.sh', missing[2])
        self.assertEqual((wrong[1], silent[1]), ('Different drive detected', 'Drive not responding'))
        self.assertIn('Another drive is connected in its place', wrong[2])
        source = (ROOT / 'dashboard/app.js').read_text()
        drawn = source[source.index('function renderDrives()') :]
        self.assertIn('mainDrivesAway(s)', drawn[: drawn.index('\n}\n')])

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
            # The job's own words already say it was cut off: it is said once.
            (
                'driveOutcome',
                {
                    'working': False,
                    'result': {
                        'state': 'resumed',
                        'message': 'The change stopped half way, perhaps because your server restarted. NekoServer '
                        'finished it when your server started again.',
                        'power_cut': True,
                        'power_cut_said': True,
                    },
                },
            ),
            ('driveOutcome', {'working': False, 'unfinished': True, 'result': {'state': 'working'}}),
            ('driveOutcome', {'working': False, 'result': {'state': 'working', 'message': 'Copying'}}),
            ('driveOutcome', {'working': False, 'result': None}),
            ('driveOutcome', None),
        )
        # Never "the power went off": the cause of a cut-off is not known.
        cut = ' It stopped half way, perhaps because your server restarted.'
        self.assertEqual(
            said,
            [
                ['starting', 'Working on it…', 'Copying your photos while the apps keep running'],
                ['pass', 'Done', 'Your photos are on d3.'],
                ['fail', 'Failed', 'Not enough room.'],
                ['warning', 'Done, with a problem', 'Moved, but setup failed.'],
                ['warning', 'Undone', 'Put back.' + cut],
                ['pass', 'Finished after stopping half way', 'Moved.' + cut],
                [
                    'pass',
                    'Finished after stopping half way',
                    'The change stopped half way, perhaps because your server restarted. NekoServer finished it when '
                    'your server started again.',
                ],
                [
                    'warning',
                    'Stopped half way',
                    'A change to your drives stopped half way. NekoServer finishes it, or undoes it, when your server next starts. You can also press Retry now.',
                ],
                # A run that ended without saying how is never "working" for ever, and promises nothing.
                [
                    'warning',
                    'Result unknown',
                    'The change ended without saying how. Press Scan for drives to see your drives as they are now.',
                ],
                None,
                None,
            ],
        )

    def test_the_power_cut_is_said_once_by_the_results_flag_in_whatever_words(self):
        """Whether the job's words name the power cut is its result's power_cut_said, never the
        words; a result an older release wrote (no flag) is read by its words."""
        cut = ' It stopped half way, perhaps because your server restarted.'
        reworded = 'Le courant a été coupé pendant le changement. Tout est comme avant.'

        def outcome(message, **flag):
            result = {'state': 'undone', 'message': message, 'power_cut': True, **flag}
            return ('driveOutcome', {'working': False, 'result': result})

        said = page(
            outcome(reworded, power_cut_said=True),
            outcome('Put back.', power_cut_said=False),
            outcome('The power went off during the change. Everything is as it was before.'),
            outcome('Put back.'),
        )
        self.assertEqual(
            [words for _, _, words in said],
            [
                reworded,
                'Put back.' + cut,
                'The power went off during the change. Everything is as it was before.',
                'Put back.' + cut,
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

    def test_the_page_and_the_server_compare_the_typed_words_the_same_way(self):
        """One table, run through the page's confirmMatches and the server's same_words: they agree
        on every line, also on letters whose lower case differs between Python and JavaScript."""
        table = [
            ('4 TB 4567', '4 TB 4567', True),
            ('  4  tb\t4567 ', '4 TB 4567', True),
            ('4\u00a0TB 4567', '4 TB 4567', True),  # a space that does not break, as a phone may type
            ('DELETE kept FILMS and shows', 'delete kept films and shows', True),
            ('4TB 4567', '4 TB 4567', False),
            ('4 TB 4568', '4 TB 4567', False),
            ('STRASSE', 'straße', False),  # ß is only ss in Python's casefold
            ('İ', 'i\u0307', False),  # the dotted capital I
            ('Ǆ', 'ǆ', False),  # a letter beyond A to Z keeps its case on both sides
            ('4\u2003TB 4567', '4 TB 4567', False),  # an em space is no space here
            ('', '', False),  # no words asked for are never typed
        ]
        page_said = page(*(('confirmMatches', [typed, wanted]) for typed, wanted, _ in table))
        server_said = [storage_jobs.same_words(typed, wanted) for typed, wanted, _ in table]
        self.assertEqual(page_said, [expected for _, _, expected in table])
        self.assertEqual(server_said, page_said)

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

    def test_a_disk_formatted_since_the_look_is_looked_at_again_whatever_words_the_look_used(self):
        """Whether the look found a disk blank is its `blank`, never the words it shows: a disk
        formatted on another PC since a look found it blank is looked at again, also when the look
        says it in other words; a look an older release wrote (no `blank`) is read by its words."""
        hdd = {'by_id': 'ata-HDD_1', 'serial': 'S1', 'size_bytes': 4000}
        now = 1_800_000_000
        status = {'generated_at': now, 'metrics': {'uptime_seconds': 3600}}

        def stale(fstype, **row):
            answer = {'ok': True, 'looked_at': now - 60, 'look': {'disks': [dict(hdd, **row)]}}
            return ('drivesLookStale', [dict(status, disks=[dict(hdd, fstype=fstype)]), answer])

        said = page(
            stale('ext4', blank=True, on_it='Rien : le disque est vide.'),  # formatted since, the look reworded
            stale('', blank=True, on_it='Rien : le disque est vide.'),  # still blank
            stale('ntfs', blank=False, on_it='Nothing NekoServer can read'),  # not blank, words like the old ones
            stale('ext4', on_it='Nothing: the disk is blank.'),  # an older release's look, formatted since
            stale('', on_it='Nothing: the disk is blank.'),  # an older release's look, still blank
        )
        self.assertEqual([bool(why) for why in said], [True, False, False, True, False])
        self.assertTrue(said[0].startswith('contents:'))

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
        self.assertIn('cannot take a new folder for films, shows or music right now', none)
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
        self.assertIn('stays on the old drive until you delete it', replace)
        self.assertIn('All your music is copied to this drive, and from then on the apps use it there', music[2][2])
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
            ('pauseWords', [None]),
            ('pauseWords', [{'state': 'done', 'paused_seconds': None}]),
            ('pauseWords', [{'state': 'done', 'paused_seconds': 42}]),
            ('pauseWords', [{'state': 'undone', 'paused_seconds': 1}]),
            ('pauseWords', [{'state': 'done', 'paused_seconds': -3}]),
            ('pauseWords', [{'state': 'done', 'paused_seconds': '9'}]),
        )
        # Never "briefly": the pause can be long, and the apps start again by themselves.
        plain = (
            'All your apps stop for the last copy and the switch, then start again by themselves. Nobody can use them '
            'during that pause, which can take a long time for a large folder.'
        )
        self.assertEqual(
            said,
            [
                plain,
                plain,
                f'{plain} Last time, the pause took 42 seconds.',
                f'{plain} Last time, the pause took 1 second.',
                plain,
                plain,
            ],
        )

    def test_the_media_folders_replace_says_the_move_s_pause_in_its_own_words(self):
        """moveWords, kept for the Media folders page's "Replace the old drive" (that page's own words)."""
        said = page(
            ('moveWords', ['photos', None]),
            ('moveWords', ['photos', {'state': 'done', 'paused_seconds': None}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': 42}]),
            ('moveWords', ['films', {'state': 'undone', 'paused_seconds': 1}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': -3}]),
            ('moveWords', ['films', {'state': 'done', 'paused_seconds': '9'}]),
            ('moveWords', ['music', None]),
        )
        plain = 'while your apps keep running. For the last step, all apps pause and then start again by themselves.'
        self.assertEqual(
            said,
            [
                f'NekoServer copies your photos {plain}',
                f'NekoServer copies your photos {plain}',
                f'NekoServer copies your films {plain} Last time, that pause took 42 seconds.',
                f'NekoServer copies your films {plain} Last time, that pause took 1 second.',
                f'NekoServer copies your films {plain}',
                f'NekoServer copies your films {plain}',
                f'NekoServer copies your music {plain}',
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
        self.assertTrue(said[0][2].startswith('Its backup is on this same drive. '), said[0][2])
        self.assertIn('not from losing the drive', said[0][2])
        self.assertIn('weekly USB copy is on a different drive', said[0][2])
        self.assertEqual(said[1], ['pass', 'Extra drive d3', None])
        self.assertEqual(said[2], ['pass', 'Not known', None])
        # The weekly USB copy holds no music.
        self.assertIn('Music is not in the weekly USB copy', said[3][2])

    def test_a_stuck_job_names_its_drives_and_which_is_away(self):
        # "Try again" once every drive it needs is there; "Finish without that drive" when one is away (or the
        # job names none).
        needs = [
            {'place': 'media', 'words': 'Media drive', 'away': None},
            {'place': 'd3', 'words': 'Extra drive d3', 'away': 'missing'},
            {'place': 'd4', 'words': 'Extra drive d4', 'away': 'other'},
            {'place': 'd5', 'words': 'Extra drive d5', 'away': 'restart'},
        ]
        said = page(('stuckNeeds', {'needs': needs}), ('stuckNeeds', None))
        self.assertEqual(
            said[0],
            {
                'lines': [
                    'Media drive: connected',
                    'Extra drive d3: not connected',
                    'Extra drive d4: a different drive is connected in its place',
                    'Extra drive d5: connected again, but your server can’t use it until you restart it',
                ],
                'away': ['Extra drive d3', 'Extra drive d4'],
                'restart': ['Extra drive d5'],
                'named': True,
            },
        )
        self.assertEqual(said[1], {'lines': [], 'away': [], 'restart': [], 'named': False})
        # "Cancel this change" for a job that names no drive is not about a lost drive.
        lost, let_go, again = page(
            ('stuckWords', ['data-give-up', True]),
            ('stuckWords', ['data-give-up', False]),
            ('stuckWords', ['data-retry', False]),
        )
        self.assertTrue(lost.startswith('Do this only if you have lost that drive for good.'), lost)
        self.assertTrue(let_go.startswith('NekoServer stops trying to finish this change.'), let_go)
        self.assertNotIn('drive', let_go)
        self.assertTrue(again.startswith('NekoServer finishes the change now'), again)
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
        why = 'Media drive is not connected. Your photos are on it, so the old copy may be the only copy.'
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
        self.assertIn('NekoServer copies what changed in Photos since the move, from Extra drive d3', there[0])
        self.assertEqual(gone[0], away)
        self.assertNotIn('copies what changed', ' '.join(gone))
        self.assertIn('Files added to Photos or changed since the move are not in that copy', gone[1])
        self.assertIn('they stay on Extra drive d3, in case it is connected again', gone[1])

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
        self.assertEqual(said[3], ['fail', 'Stopped half way', 'Setup stopped.'])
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


OLD = '0123456789abcdef'
MOVE_BACK = 'Switch Photos back to Extra drive d3'
INSTEAD = 'Move Photos to Extra drive d3'
KEPT_DELETE = 'Delete set-aside files'
NOW = 1_800_000_000


def kind_row(old_copy=None, targets=()):
    """Photos on the media drive, as /api/status's data_kinds gives them."""
    return {
        'kind': 'photos',
        'words': 'Photos',
        'place': 'media',
        'place_words': 'Media drive',
        'bytes': 1e9,
        'measured_at': NOW,
        'old_copies': [] if old_copy is None else [old_copy],
        'targets': list(targets),
        'same_drive': False,
    }


def an_old_copy(**more):
    return {
        'kind': 'photos',
        'copy': OLD,
        'id': 'feedfacefeedface',
        'place': 'd3',
        'place_words': 'Extra drive d3',
        'bytes': 2e9,
        'at': NOW,
        'delete_words': 'delete photos',
        'delete_why_not': None,
        'back_why_not': None,
        'here_away': None,
        'beside': [],
        'beside_words': None,
        **more,
    }


def kept_row(**more):
    """An older version a finish after a power cut kept aside, as the look gives it (kept_rows)."""
    import storage_jobs

    path = '/mnt/nekoserver-drives/d3/nekoserver-kept-photos-' + OLD + '-1'
    return {
        'id': 'feedfacefeedface',
        'kind': 'photos',
        'place': 'd3',
        'place_words': 'Extra drive d3',
        'path': path,
        'names': None,
        'bytes': 3e6,
        'words': storage_jobs.KEPT_WORDS_OF['finish'],
        'where_words': f'It is not in a shared folder; on the server it is {path}.',
        'delete_words': 'delete kept photos',
        'delete_why_not': None,
        **more,
    }


def drives(status=None, look=None, steps=(), reply=None, held=False):
    """The Drives page drawn from these, then `steps` (dashboard_harness.mjs drivesFlow; `held`: a
    change's answer waits for a ('release',) step)."""
    base = {'generated_at': NOW, 'disks': [], 'data_kinds': [], 'arrays': []}
    answer = {'ok': True, 'looked_at': NOW, 'look': {'disks': [], 'away': [], **(look or {})}, 'storage_job': {}}
    flow = {'status': {**base, **(status or {})}, 'answer': answer, 'steps': [list(s) for s in steps], 'held': held}
    if reply:
        flow['reply'] = reply
    [said] = page(('drivesFlow', flow))
    return said


@unittest.skipUnless(NODE, 'node is not installed')
class DrivesNewWordsTests(unittest.TestCase):
    """What the look now says about old copies, drives that are away, mirrors and job ends
    (storage_jobs.py look), shown before a button is pressed and sent with its tick."""

    def test_a_move_back_the_server_would_refuse_is_not_offered_and_says_why(self):
        why = (
            'This old copy is on Extra drive d3, the drive your photos are on now, so there is nowhere to move '
            'them back from. Delete the old copy if you no longer need it.'
        )
        said = drives({'data_kinds': [kind_row(an_old_copy(back_why_not=why))]})
        self.assertNotIn(MOVE_BACK, [label for label, _ in said['buttons']])
        self.assertIn(why, said['page'])
        self.assertIn(['Delete old copy', False], said['buttons'])
        self.assertIn(['delete-old:feedfacefeedface', False], said['controls'])

    def test_an_old_copy_on_a_drive_that_is_away_says_so_once_and_offers_nothing(self):
        why = 'Extra drive d3 is not connected. Plug Extra drive d3 in, then press Scan for drives.'
        copy = an_old_copy(drive_away=True, back_why_not=why, delete_why_not=why)
        said = drives({'data_kinds': [kind_row(copy)]})
        self.assertEqual(said['page'].count(why), 1)
        self.assertNotIn(MOVE_BACK, [label for label, _ in said['buttons']])
        self.assertIn(['Delete old copy', True], said['buttons'])
        self.assertIn(['delete-old:feedfacefeedface', True], said['controls'])
        self.assertIn('not connected', said['page'].split('Old copy on')[1].split('\n')[0])

    def test_stop_using_a_drive_that_is_away_with_an_old_copy_needs_the_tick_and_sends_it(self):
        words = (
            'The old copy of your photos is on it (what was left there when they were moved). Plug it in, then '
            'delete the old copy or move it back first.'
        )
        row = {'drive': 'd3', 'drive_words': 'Extra drive d3', 'can_release': True, 'why_not': None}
        away = [{**row, 'old_copy_words': words}]
        opened = drives(look={'away': away}, steps=[('press', 'release:d3')])
        self.assertIn(words, opened['window'])
        self.assertIn(['Stop using this drive', True], opened['windowButtons'])
        self.assertIn(['dialog-go', True], opened['windowControls'], 'waits for the tick')
        done = drives(
            look={'away': away},
            steps=[('press', 'release:d3'), ('tick', 'I understand'), ('press', 'dialog-go')],
        )
        self.assertEqual(done['sent'], [['/api/control/drive-release', {'drive': 'd3', 'old_copy_ok': True}]])
        # Nothing on it: no tick, and none sent.
        plain = drives(
            look={'away': [{**row, 'old_copy_words': None}]},
            steps=[('press', 'release:d3'), ('press', 'dialog-go')],
        )
        self.assertEqual(plain['sent'], [['/api/control/drive-release', {'drive': 'd3'}]])

    def test_a_move_onto_a_mirror_that_lost_a_drive_says_so_in_the_move_window(self):
        slower = 'Extra drive d3 is on a mirror that has lost a drive: a move onto it makes its rebuild slower.'
        target = {
            'to': 'd3',
            'words': 'Extra drive d3',
            'ok': True,
            'why_not': None,
            'mirror_words': slower,
            'beside': [],
        }
        said = drives({'data_kinds': [kind_row(targets=[target])]}, steps=[('press', 'Move to…')])
        self.assertIn(slower, said['window'])

    def disk(self):
        status = {'by_id': 'ata-WD_S1', 'model': 'WD Red', 'serial': 'S1', 'size_bytes': 4e12, 'role': 'none'}
        looked = {**status, 'offer': 'erase', 'on_it': 'Nothing: the disk is blank.', 'confirm_words': '4 TB S1'}
        return status, looked

    def test_the_blank_disk_hint_follows_the_looks_blank_and_never_its_words(self):
        status, looked = self.disk()
        hints = {
            'reworded': dict(looked, blank=True, on_it='Rien : le disque est vide.'),
            'not blank': dict(looked, blank=False, on_it='Nothing NekoServer can read'),
            'older look': looked,
        }
        shown = {name: drives({'disks': [status]}, {'disks': [row]})['page'] for name, row in hints.items()}
        blank = 'This disk is blank. Erase and prepare makes it ready for NekoServer.'
        self.assertIn(blank, shown['reworded'])
        self.assertIn(blank, shown['older look'])
        self.assertNotIn(blank, shown['not blank'])
        self.assertIn(
            'NekoServer can use this disk only after erasing it, which permanently deletes what is on it: Nothing '
            'NekoServer can read.',
            shown['not blank'],
        )

    def test_erasing_a_disk_a_mirror_could_take_points_to_the_mirror_and_needs_a_tick(self):
        status, looked = self.disk()
        look = {'disks': [looked], 'mirror_offers': {'md0': [{'by_id': 'ata-WD_S1', 'ok': True}]}}
        typed = [('type', 'drive-confirm', '4 TB S1'), ('type', 'drive-pin', '1234')]
        untucked = drives({'disks': [status]}, look, [('press', 'Erase and prepare'), *typed, ('submit',)])
        self.assertEqual(untucked['sent'], [])
        self.assertIn('could replace', untucked['window'])
        # The disk's model, size and serial number come last, right above the confirmation.
        window = untucked['window']
        self.assertLess(window.index('could replace'), window.index('Check that this is the right disk'))
        self.assertLess(window.index('Check that this is the right disk'), window.index('Serial number'))
        self.assertIn('permanently erases everything on this disk', window)
        ticked = drives(
            {'disks': [status]},
            look,
            [('press', 'Erase and prepare'), *typed, ('tick', 'I want this disk as an Extra drive'), ('submit',)],
        )
        [[route, body]] = ticked['sent']
        self.assertEqual((route, body['how'], body['extra_ok']), ('/api/control/drive-use', 'erase', True))
        # No mirror wants it: no tick, and none sent.
        plain = drives({'disks': [status]}, {'disks': [looked]}, [('press', 'Erase and prepare'), *typed, ('submit',)])
        [[_, body]] = plain['sent']
        self.assertNotIn('extra_ok', body)

    def test_an_old_copy_holding_newer_files_needs_a_tick_before_it_is_deleted(self):
        newer = 'This old copy also holds what the apps wrote after the move back, before a power cut undid it.'
        copy = an_old_copy(newer_words=newer)
        typed = [('type', 'drive-confirm', 'delete photos'), ('type', 'drive-pin', '1234')]
        steps = [('press', 'Delete old copy'), *typed, ('submit',)]
        untucked = drives({'data_kinds': [kind_row(copy)]}, steps=steps)
        self.assertEqual(untucked['sent'], [])
        self.assertIn(newer, untucked['window'])
        ticked = drives({'data_kinds': [kind_row(copy)]}, steps=[*steps[:-1], ('tick', 'I have saved'), ('submit',)])
        self.assertEqual([route for route, _ in ticked['sent']], ['/api/control/data-delete-old'])
        # Named by the id that changes with what it holds, with the tick the server checks itself.
        [[_, body]] = ticked['sent']
        self.assertEqual((body['copy'], body['saved_ok']), ('feedfacefeedface', True))
        plain = drives({'data_kinds': [kind_row(an_old_copy())]}, steps=steps)
        [[_, body]] = plain['sent']
        self.assertEqual(body['copy'], 'feedfacefeedface')
        self.assertNotIn('saved_ok', body)

    def test_every_old_copy_of_a_kind_has_its_own_row_and_delete(self):
        rows = [an_old_copy(), an_old_copy(copy='fedcba9876543210', id='0011223344556677', place_words='Apps drive')]
        row = kind_row()
        row['old_copies'] = rows
        page = drives({'data_kinds': [row]})
        self.assertIn('Old copy on Extra drive d3', page['page'])
        self.assertIn('Old copy on Apps drive', page['page'])
        self.assertEqual(page['page'].count('Delete old copy'), 2)

    def test_each_reason_s_newer_words_are_said_before_delete_and_before_move_back(self):
        import storage_jobs

        for why, newer in storage_jobs.NEWER_WORDS.items():
            with self.subTest(why):
                copy = an_old_copy(newer_words=newer)
                row = drives({'data_kinds': [kind_row(copy)]})
                self.assertIn(newer, row['page'])
                back = drives({'data_kinds': [kind_row(copy)]}, steps=[('press', MOVE_BACK)])
                self.assertIn(newer, back['window'])
                gone = drives({'data_kinds': [kind_row(copy)]}, steps=[('press', 'Delete old copy')])
                self.assertIn(newer, gone['window'])

    def test_with_the_files_drive_away_the_switch_back_uses_the_older_copy_and_says_what_it_lacks(self):
        away = 'Media drive is not connected: your server finds nothing at /srv/media.'
        use = 'Use the older copy on Extra drive d3'
        said = drives({'data_kinds': [kind_row(an_old_copy(here_away=away))]}, steps=[('press', use)])
        self.assertEqual(said['title'], use + '?')
        self.assertIn(away, said['window'])
        self.assertIn('Files added to Photos or changed since the move are not in that copy', said['window'])
        self.assertIn([use, False], said['windowButtons'])
        self.assertNotIn(MOVE_BACK, said['window'])

    def test_move_back_never_promises_to_merge_into_the_old_copy(self):
        said = drives({'data_kinds': [kind_row(an_old_copy())]}, steps=[('press', MOVE_BACK)])
        self.assertNotIn('deletes nothing', said['window'])
        self.assertNotIn('keeps both', said['window'])

    def test_an_old_copy_move_back_may_not_go_into_offers_the_ordinary_move_with_the_reason(self):
        import storage_jobs

        found = {'kind': 'photos', 'place': 'd3', 'path': '/mnt/nekoserver-drives/d3/nekoserver-old-photos-' + OLD}
        why = storage_jobs.unproven_words(found, 'changed')
        copy = an_old_copy(back_why_not=why, instead='d3')
        target = {'to': 'd3', 'words': 'Extra drive d3', 'ok': True, 'why_not': None, 'beside': []}
        row = kind_row(copy, targets=[target])
        said = drives({'data_kinds': [row]})
        self.assertNotIn(MOVE_BACK, [label for label, _ in said['buttons']])
        self.assertIn(why, said['page'])
        self.assertNotIn('so you can switch back to it', said['page'])
        self.assertIn([INSTEAD, False], said['buttons'])
        opened = drives({'data_kinds': [row]}, steps=[('press', INSTEAD)])
        self.assertEqual(opened['title'], 'Move Photos to Extra drive d3?')
        self.assertIn('The old copy already on Extra drive d3 stays as it is', opened['window'])
        done = drives({'data_kinds': [row]}, steps=[('press', INSTEAD), ('press', INSTEAD)])
        self.assertEqual(done['sent'], [['/api/control/data-move', {'kind': 'photos', 'to': 'd3'}]])
        # A drive with no room for them: the button is off and says why.
        full = {**target, 'ok': False, 'why_not': 'Not enough room: needs 2 GB, 1 GB free.'}
        said = drives({'data_kinds': [kind_row(copy, targets=[full])]})
        self.assertIn([INSTEAD, True], said['buttons'])
        self.assertIn('Not enough room: needs 2 GB, 1 GB free.', said['page'])

    def test_what_a_job_kept_aside_is_listed_with_its_words_size_and_place(self):
        row = kept_row()
        said = drives(look={'kept': [row]})
        self.assertIn('Set-aside files', said['page'])
        for words in (row['words'], row['where_words'], '3.0', 'Extra drive d3'):
            self.assertIn(words, said['page'])
        self.assertIn([KEPT_DELETE, False], said['buttons'])
        self.assertNotIn('Set-aside files', drives(look={'kept': []})['page'])
        self.assertIn('drives-kept', said['parts'])
        self.assertIn(['delete-kept:' + row['id'], False], said['controls'])
        self.assertNotIn('drives-kept', drives(look={'kept': []})['parts'])

    def test_named_kept_entries_say_their_names(self):
        said = drives(look={'kept': [kept_row(names=['Up (2009)', 'Cars [2006]'])]})
        self.assertIn('Up (2009), Cars [2006]', said['page'])

    def test_kept_files_are_deleted_after_the_words_the_tick_and_the_pin_and_sent_once(self):
        row = kept_row()
        typed = [('type', 'drive-confirm', 'delete kept photos'), ('type', 'drive-pin', '1234')]
        steps = [('press', KEPT_DELETE), *typed, ('tick', 'I have looked'), ('submit',), ('submit',), ('release',)]
        done = drives(look={'kept': [row]}, steps=steps, held=True)
        body = {'kind': 'photos', 'copy': row['id'], 'confirm': 'delete kept photos', 'pin': '1234', 'saved_ok': True}
        self.assertEqual(done['sent'], [['/api/control/data-delete-old', body]])
        untucked = drives(look={'kept': [row]}, steps=[('press', KEPT_DELETE), *typed, ('submit',)])
        self.assertEqual(untucked['sent'], [])
        self.assertIn(row['path'], untucked['window'])

    def test_a_moves_kept_copy_is_deleted_without_the_tick_and_the_server_checks_it(self):
        """The fifth review (D2c): a move's new copy kept by its undo has no tick; the server compares
        its contents before it deletes."""
        row = kept_row(needs_tick=False)
        typed = [('type', 'drive-confirm', 'delete kept photos'), ('type', 'drive-pin', '1234')]
        done = drives(look={'kept': [row]}, steps=[('press', KEPT_DELETE), *typed, ('submit',)])
        [[_, body]] = done['sent']
        self.assertNotIn('saved_ok', body)

    def test_files_found_and_not_recorded_are_shown_without_any_button(self):
        """The fifth review (908): what NekoServer merely finds is information only."""
        found = {
            'kind': 'movies', 'place': 'd3', 'place_words': 'Extra drive d3', 'path': '/mnt/x/library/movies',
            'names': ['Kept (2026)'], 'words': 'Your films and shows are not on this drive now. NekoServer does not use them.',
        }  # fmt: skip
        said = drives(look={'found': [found]})
        self.assertIn('NekoServer does not use them', said['page'])
        self.assertIn('Kept (2026)', said['page'])
        self.assertEqual([b for b in said['buttons'] if 'Delete' in b[0]], [])
        self.assertEqual([key for key, _ in said['controls'] if key.startswith('delete')], [])

    def test_kept_files_that_may_not_be_deleted_now_say_why_and_offer_no_delete(self):
        why = 'These files changed after NekoServer set them aside, so NekoServer no longer offers to delete it.'
        said = drives(look={'kept': [kept_row(delete_why_not=why)]})
        self.assertIn([KEPT_DELETE, True], said['buttons'])
        self.assertIn(why, said['page'])

    def test_a_long_result_naming_kept_files_is_shortened_with_show_more_not_cut(self):
        long = (
            'Put back as it was. The old copy was brought partly up to date before the power went off. '
            + 'Where a file differed, both were kept: the one from the new drive is named '
            + 'IMG_0001.nekoserver-kept-0123456789abcdef.jpg. ' * 6
            + 'What the apps wrote on the new drive stays on it while it is unplugged.'
        )
        outcome = page(('driveOutcome', {'working': False, 'result': {'state': 'undone', 'message': long}}))[0]
        self.assertEqual(outcome[2], long)
        [short] = page(('shortText', long))
        self.assertLess(len(short), len(long))
        self.assertTrue(long.startswith(short.rstrip('…')))

    def test_move_back_names_the_kind_and_the_drive_in_its_button_and_window(self):
        said = drives({'data_kinds': [kind_row(an_old_copy())]}, steps=[('press', MOVE_BACK)])
        self.assertEqual(said['title'], 'Switch Photos back to Extra drive d3?')
        self.assertIn([MOVE_BACK, False], said['windowButtons'])
        done = drives({'data_kinds': [kind_row(an_old_copy())]}, steps=[('press', MOVE_BACK), ('press', MOVE_BACK)])
        self.assertEqual(done['sent'], [['/api/control/data-move-back', {'kind': 'photos', 'copy': OLD}]])

    def test_a_stuck_job_offers_finish_without_that_drive_only_for_a_lost_drive(self):
        stuck = {
            'working': False,
            'unfinished': True,
            'result': {'state': 'failed', 'message': 'Not finished.'},
            'stuck': {'job': 'move', 'needs': [{'place': 'd3', 'words': 'Extra drive d3', 'away': 'missing'}]},
        }
        answer = {'ok': True, 'looked_at': NOW, 'look': {'disks': [], 'away': []}, 'storage_job': stuck}
        flow = {'status': {'generated_at': NOW, 'disks': [], 'data_kinds': [], 'arrays': []}, 'answer': answer,
                'steps': [['press', 'data-give-up']]}  # fmt: skip
        [said] = page(('drivesFlow', flow))
        self.assertIn('only if you have lost that drive for good', said['page'])
        self.assertEqual(said['title'], 'Finish without that drive?')
        self.assertIn(['Finish without that drive', True], said['windowButtons'])  # waits for the PIN
        self.assertIn(['dialog-go', True], said['windowControls'])
        self.assertIn(['data-retry', True], said['controls'], 'Try again waits for the drive')
        self.assertTrue(said['window'].startswith('Do this only if you have lost that drive for good.'))

    def test_a_change_the_server_is_finishing_itself_is_said_so_without_a_retry(self):
        finishing = {
            'working': False,
            'unfinished': True,
            'result': {'state': 'working', 'message': storage_jobs.FINISHING},
            'stuck': {'job': 'move', 'needs': [{'place': 'd3', 'words': 'Extra drive d3', 'away': None}]},
        }
        answer = {'ok': True, 'looked_at': NOW, 'look': {'disks': [], 'away': []}, 'storage_job': finishing}
        flow = {'status': {'generated_at': NOW, 'disks': [], 'data_kinds': [], 'arrays': []}, 'answer': answer,
                'steps': []}  # fmt: skip
        [said] = page(('drivesFlow', flow))
        self.assertIn('Finishing now', said['page'])
        self.assertIn('NekoServer is finishing or undoing it now', said['page'])
        self.assertNotIn('when your server next starts', said['page'])
        self.assertNotIn('data-retry', [key for key, _ in said['controls']])

    def test_a_drive_pulled_and_connected_again_asks_for_a_restart(self):
        """Linux holds the old connection until a restart, so neither a Retry nor plugging the drive in
        helps, and the drive is not lost."""
        needs = [{'place': 'd3', 'words': 'Extra drive d3', 'away': 'restart'}]
        waiting = {
            'working': False,
            'unfinished': True,
            'result': {'state': 'failed', 'message': 'Not finished.'},
            'stuck': {'job': 'move', 'needs': needs},
        }
        answer = {'ok': True, 'looked_at': NOW, 'look': {'disks': [], 'away': []}, 'storage_job': waiting}
        flow = {'status': {'generated_at': NOW, 'disks': [], 'data_kinds': [], 'arrays': []}, 'answer': answer,
                'steps': []}  # fmt: skip
        [said] = page(('drivesFlow', flow))
        self.assertIn('Restart your server, so it can use Extra drive d3 again.', said['page'])
        self.assertNotIn('back in', said['page'])
        self.assertNotIn('Finish without that drive', said['page'])

    def test_cancel_this_change_comes_once_a_try_again_failed_with_every_drive_here(self):
        """The fourth review (903): a change that fails the same way every time (an app that never
        stops) has a way out while every drive is there, once Try again could not finish it."""
        needs = [{'place': 'd3', 'words': 'Extra drive d3', 'away': None}]
        for tried, offered in ((False, False), (True, True)):
            with self.subTest(tried=tried):
                stuck = {
                    'working': False,
                    'unfinished': True,
                    'result': {'state': 'failed', 'message': 'Not finished.'},
                    'stuck': {'job': 'move', 'needs': needs, 'tried_again': tried},
                }
                answer = {'ok': True, 'looked_at': NOW, 'look': {'disks': [], 'away': []}, 'storage_job': stuck}
                flow = {'status': {'generated_at': NOW, 'disks': [], 'data_kinds': [], 'arrays': []},
                        'answer': answer, 'steps': [['press', 'data-let-go']] if offered else []}  # fmt: skip
                [said] = page(('drivesFlow', flow))
                self.assertEqual('Cancel this change' in said['page'], offered)
                self.assertNotIn('Finish without that drive', said['page'])
                keys = [key for key, _ in said['controls']]
                self.assertEqual('data-let-go' in keys, offered)
                self.assertNotIn('data-give-up', keys)
                if offered:
                    self.assertEqual(said['title'], 'Cancel this change?')

    def test_the_page_and_the_job_send_a_mirror_s_disk_to_the_same_button(self):
        import storage_jobs

        same = 'press Erase and use as the replacement beside this disk, under Add the replacement drive on the mirror'
        page_source = (ROOT / 'dashboard/app.js').read_text()
        job_source = ' '.join(Path(storage_jobs.__file__).read_text().replace("'\n            '", '').split())
        self.assertIn(same, page_source)
        self.assertIn(same, job_source)
        self.assertIn("'Erase and use as the replacement'", page_source)

    def test_a_result_that_cannot_be_read_is_said_as_a_warning_with_its_words(self):
        said = (
            'Your server cannot tell how the last change to your drives ended, because its note is damaged or too big.'
        )
        [outcome] = page(
            ('driveOutcome', {'working': False, 'result': {'state': 'unreadable', 'path': '/run/x', 'message': said}})
        )
        self.assertEqual(outcome[0], 'warning')
        self.assertEqual(outcome[2], said)


NOT_ENOUGH = 'It is too small. It needs at least 4 TB.'


@unittest.skipUnless(NODE, 'node is not installed')
class ProtectPageTests(unittest.TestCase):
    """Add protection: the offer, the choice of the drive, the confirmation, and what the page says
    while the second copy is made (the look's `protect`, mirror_make.offer)."""

    def look(self, **more):
        row = {'by_id': 'ata-WD_S1', 'serial': 'S1', 'size_bytes': 4e12, 'model': 'WD Red Plus'}
        shown = {**row, 'confirm_words': '4 TB S1', 'on_it': 'exFAT "Holiday" (1.2 TB used)', 'blank': False}
        offer = {'way': 'md', 'why_not': None, 'min_bytes': 4e12, 'seconds': 7.4 * 3600}
        offer['disks'] = [{'by_id': 'ata-WD_S1', 'ok': True, 'words': None, 'notes': ['It is on USB.']}]
        return {'disks': [shown], 'protect': {**offer, **more}}

    def test_the_drive_is_chosen_confirmed_and_sent(self):
        steps = [('press', 'drives-protect'), ('press', 'Choose this drive')]
        opened = drives(look=self.look(), steps=steps[:1])
        self.assertIn('Which drive should hold the second copy?', opened['title'])
        self.assertIn('Holiday', opened['window'])
        self.assertIn('It is on USB.', opened['window'])
        typed = [('type', 'drive-confirm', '4 TB S1'), ('type', 'drive-pin', '1234'), ('submit',)]
        said = drives(look=self.look(), steps=[*steps, *typed])
        [[route, body]] = said['sent']
        self.assertEqual(route, '/api/control/mirror-make')
        self.assertEqual((body['disk'], body['confirm'], body['pin']), ('ata-WD_S1', '4 TB S1', '1234'))

    def test_the_confirmation_says_the_pause_the_time_and_when_the_files_are_protected(self):
        steps = [('press', 'drives-protect'), ('press', 'Choose this drive')]
        for way, pauses in (('md', True), ('btrfs', False), ('join', False)):
            window = drives(look=self.look(way=way), steps=steps)['window']
            self.assertEqual('pause for about 5 minutes' in window, pauses, way)
            self.assertIn('about 7 hours', window)
            self.assertIn('protected only when the copy is done', window)
            self.assertIn('nothing on the Media drive is erased', window)

    def test_a_move_to_the_new_drive_says_each_step_its_time_and_what_can_be_undone(self):
        steps = [('press', 'drives-protect'), ('press', 'Choose this drive')]
        hours = {'pause_seconds': 4 * 3600, 'join_seconds': 7 * 3600, 'bytes': 2.1e12, 'long': False}
        window = drives(look=self.look(way='copy', copy=hours), steps=steps)['window']
        for said in (
            'while your apps keep running. That takes about 7 hours',
            'your apps pause for about 4 hours',
            'when you say so, the old drive is erased and becomes the second copy',
            'protected only when this step is done',
            'so you can go back to it',
            'Backups and updates wait until your apps use the new drive',
        ):
            self.assertIn(said, window)
        self.assertNotIn('nothing on the Media drive is erased', window)
        window = drives(look=self.look(way='copy', copy={**hours, 'long': True}), steps=steps)['window']
        self.assertIn('Backups pause for about 11 hours, and updates wait too', window)

    def half(self, **more):
        old = {'by_id': 'ata-OLD', 'serial': 'S-OLD', 'size_bytes': 4e12, 'model': 'Toshiba P300'}
        shown = {**old, 'confirm_words': '4 TB -OLD', 'on_it': '1 partition: ext4', 'blank': False}
        half = {**old, 'why_not': None, 'can_go_back': True, 'moved_at': 1.7e9, 'seconds': 7.4 * 3600, **more}
        look = self.look(way='join', half=half)
        return {**look, 'disks': [*look['disks'], shown]}

    def test_between_the_steps_the_old_drive_joins_only_after_its_words_and_the_pin(self):
        said = drives(look=self.half())
        self.assertIn('Half done: your media drive has moved to the new drive', said['page'])
        self.assertIn('Look around for a day', said['page'])
        self.assertIn(['drives-join', False], said['controls'])
        self.assertNotIn('drives-protect', [key for key, _ in said['controls']])
        steps = [('press', 'drives-join')]
        window = drives(look=self.half(), steps=steps)['window']
        self.assertIn('You can no longer go back to the old drive', window)
        self.assertIn('Until it is done, your files are on one drive only', window)
        typed = [('type', 'drive-confirm', '4 TB -OLD'), ('type', 'drive-pin', '1234'), ('submit',)]
        [[route, body]] = drives(look=self.half(), steps=[*steps, *typed])['sent']
        self.assertEqual(route, '/api/control/mirror-join')
        self.assertEqual((body['disk'], body['confirm'], body['pin']), ('ata-OLD', '4 TB -OLD', '1234'))

    def test_going_back_says_what_stays_on_the_new_drive(self):
        steps = [('press', 'drives-go-back')]
        window = drives(look=self.half(), steps=steps)['window']
        self.assertIn('stays on the new drive', window)
        self.assertIn('Nothing is erased', window)
        [[route, _body]] = drives(look=self.half(), steps=[*steps, ('press', 'dialog-go')])['sent']
        self.assertEqual(route, '/api/control/mirror-back')

    def test_an_old_drive_that_cannot_join_says_why_and_another_one_can(self):
        said = drives(look=self.half(why_not='The old drive is not connected.', can_go_back=False))
        self.assertIn('The old drive is not connected.', said['page'])
        for control in (['drives-join', True], ['drives-go-back', True], ['drives-protect', False]):
            self.assertIn(control, said['controls'])

    def test_without_a_drive_that_fits_the_button_is_off_and_says_what_to_connect(self):
        refused = [{'by_id': 'ata-WD_S1', 'ok': False, 'words': NOT_ENOUGH, 'notes': []}]
        for disks in ([], refused):
            said = drives(look=self.look(disks=disks))
            self.assertIn(['drives-protect', True], said['controls'])
            self.assertIn('Connect a second drive of at least 4', said['page'])

    def test_a_drive_that_cannot_be_protected_says_why_and_has_no_button(self):
        said = drives(look={'protect': {'way': None, 'why_not': 'It is encrypted.', 'disks': []}})
        self.assertIn('It is encrypted.', said['page'])
        self.assertNotIn('drives-protect', [key for key, _ in said['controls']])

    def test_a_mirror_already_there_is_offered_nothing(self):
        self.assertNotIn('Protect your media drive', drives(look={'protect': None})['page'])

    def test_not_now_moves_the_offer_to_the_media_drives_own_card(self):
        media = {'by_id': 'ata-WD_OLD', 'drive': 'media_hdd', 'role': 'media', 'drive_words': 'Media drive'}
        said = drives({'disks': [media]}, self.look(), steps=[('press', 'Not now')])
        self.assertNotIn('Protect your media drive', said['page'])
        self.assertIn(['drives-protect', False], said['controls'])

    def test_while_it_is_made_the_page_says_not_protected_and_no_lost_drive(self):
        reason = 'The second copy is being made. Your files here are not protected.'
        array = {'id': 'md-md127', 'name': 'RAID1 array md127', 'status': 'building', 'progress': 41, 'reason': reason}
        said = drives({'arrays': [array]}, self.look())
        self.assertIn(reason, said['page'])
        self.assertNotIn('A mirror lost a drive', said['page'])
        self.assertNotIn('Protect your media drive', said['page'], 'not offered a second time')
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("a.status === 'degraded' || a.status === 'rebuilding'", source)

    def test_the_time_left_is_said_once_it_is_measured(self):
        for seconds, words in ((600, '10 minutes'), (7200, '2 hours'), (3600 * 72, '3 days'), (30, '5 minutes')):
            [said] = page(('aboutTime', seconds))
            self.assertEqual(said, 'about ' + words)


if __name__ == '__main__':
    unittest.main()
