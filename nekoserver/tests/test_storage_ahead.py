"""The storage page before the approval (modules/storage.choose_ahead): the drives
are chosen on a copy of the settings before anything is installed, written only once the
person approves, and the storage step of the same run then asks nothing again."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import copy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import drive_table  # noqa: E402
import existing_page  # noqa: E402
import setup_gui  # noqa: E402
from modules import storage  # noqa: E402


def settings(**more):
    return {
        'data_mount': '/srv/nekoserver-test-apps',
        'media_mount': '/mnt/nekoserver-test-media',
        'storage': {},
        'photos': {},
        **more,
    }


class ChangesTests(unittest.TestCase):
    def test_the_windows_drives_page_has_no_terminal_text_above_it(self):
        """The window's drives page has its own heading, not "A QUESTION" with the
        terminal's whole drive list above its own lists. It says itself which drives cannot
        be used and how to make them usable."""
        page = (ROOT / 'setup-gui/setup.js').read_text()
        self.assertIn(
            "['pick', 'retry', 'logins', 'drives', 'part', 'storage', 'backup_times', 'accounts'].includes(page?.form)",
            page,
        )
        self.assertIn("page?.form === 'storage' ? 'Your drives' : 'Question'", page)
        self.assertIn('rows.push(...unusableDrives(page), ', page)
        self.assertIn("text: 'Cannot be used yet:'", page)

    def test_only_what_the_page_changed_is_kept(self):
        before = settings(photos={'deploy_immich': True, 'external_backup_network': 'old'})
        after = copy.deepcopy(before)
        after['storage']['data_ssd'] = {'uuid': 'u1', 'fstype': 'ext4'}
        after['photos'].update(external_backup_uuid='u9', external_backup_fstype='ext4')
        del after['photos']['external_backup_network']
        after[existing_page.ASKED] = True
        after[existing_page.COPIES] = [{'holds': 'movies', 'path': '/mnt/tank/films'}]
        self.assertEqual(
            storage.section_changes(before, after),
            {
                'storage': ({'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}}, []),
                'photos': (
                    {'external_backup_uuid': 'u9', 'external_backup_fstype': 'ext4'},
                    ['external_backup_network'],
                ),
                existing_page.ASKED: True,
                existing_page.COPIES: [{'holds': 'movies', 'path': '/mnt/tank/films'}],
            },
        )
        self.assertEqual(storage.section_changes(before, copy.deepcopy(before)), {})

    def test_they_go_into_the_settings_as_they_are_at_the_approval(self):
        """The first page's switches were saved meanwhile: they stay as saved."""
        self.addCleanup(drive_table.PLACES_AHEAD.clear)
        now = settings(photos={'deploy_immich': False, 'external_backup_network': 'old'}, tv={'wanted': True})
        chosen = {
            'settings': {
                'storage': ({'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}}, []),
                'photos': ({'external_backup_wanted': False}, ['external_backup_network']),
                existing_page.ASKED: True,
                existing_page.COPIES: [{'holds': 'music', 'path': '/mnt/tank/music'}],
            },
            'places': {'photos': 'ssd'},
            'lines': [],
        }
        storage.keep_ahead(now, chosen)
        self.assertEqual(now['storage'], {'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}})
        self.assertEqual(now['photos'], {'deploy_immich': False, 'external_backup_wanted': False})
        self.assertEqual(now['tv'], {'wanted': True})
        self.assertIs(now[existing_page.ASKED], True)
        self.assertEqual(now[existing_page.COPIES], [{'holds': 'music', 'path': '/mnt/tank/music'}])
        self.assertEqual(drive_table.PLACES_AHEAD, {'photos': 'ssd'})

    def test_a_drive_chosen_in_this_run_is_not_said_as_chosen_last_time(self):
        # A first install's storage step must not say "Last time you chose drive 2 ... as the
        # app SSD. It is used again." of the drive picked a minute before.
        self.addCleanup(drive_table.ROLES_AHEAD.clear)
        table = [{'number': 2, 'uuid': 'u1'}]
        now = settings()
        chosen = {'settings': {'storage': ({'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}}, [])}, 'places': {}}
        storage.keep_ahead(now, chosen)
        said = []
        with mock.patch.object(drive_table, 'brief', return_value='drive 2 (Samsung SSD 870)'):
            storage.said_last_time(table, 'u1', 'data_ssd', said.append)
            self.assertEqual(said, ['As chosen before the approval, drive 2 (Samsung SSD 870) is the apps drive.'])
            # A rerun whose page kept the saved drives: chosen at an earlier run.
            storage.keep_ahead(now, {'settings': {}, 'places': {}})
            storage.said_last_time(table, 'u1', 'data_ssd', said.append)
        self.assertEqual(said[1], 'Last time you chose drive 2 (Samsung SSD 870) as the apps drive. It is used again.')


class AskedAheadTests(unittest.TestCase):
    def setUp(self):
        # The drives here; the backups and accounts pages asked with them are tested in
        # tests/test_accounts_ahead.py.
        others = mock.patch.object(storage, 'others_ahead')
        others.start()
        self.addCleanup(others.stop)
        existing = mock.patch.object(storage, 'existing_ahead')
        self.existing = existing.start()
        self.addCleanup(existing.stop)

    def test_with_the_drives_known_the_films_question_is_still_before_the_approval(self):
        # On an update too, "Do you already have films...?" is asked before the approval.
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'page_fields', return_value={}),
        ):
            storage.choose_ahead(settings(), print)
        self.existing.assert_called_once()

    def test_the_films_answer_made_ahead_goes_into_the_settings(self):
        import existing_page

        def answered(context, output=print):
            context.config[existing_page.ASKED] = True
            return True

        self.existing.side_effect = lambda draft, log: answered(mock.Mock(config=draft))
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'page_fields', return_value={}),
        ):
            chosen = storage.choose_ahead(settings(), print)
        self.assertIs(chosen['settings'][existing_page.ASKED], True)

    def test_nothing_is_asked_with_nobody_there_or_nothing_left_to_ask(self):
        nothing = {'settings': {}, 'places': {}, 'lines': []}
        with mock.patch.object(storage, 'inventory_now', side_effect=AssertionError('looked at the drives')):
            with mock.patch.object(storage.sys.stdin, 'isatty', return_value=False):
                self.assertEqual(storage.choose_ahead(settings(), print), nothing)
            with (
                mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
                mock.patch.object(storage, 'page_fields', return_value={}),
            ):
                self.assertEqual(storage.choose_ahead(settings(), print), nothing)

    def test_the_choices_are_made_on_a_copy_and_nothing_is_mounted(self):
        config = settings()
        before = copy.deepcopy(config)

        def roles(draft, inventory, **how):
            draft['storage']['data_ssd'] = {'uuid': 'u1', 'fstype': 'ext4'}
            draft['storage']['media_hdd'] = {'uuid': 'u2', 'fstype': 'ext4'}

        def offline(context, inventory):
            context.config['photos']['external_backup_wanted'] = False

        said = []
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'inventory_now', return_value={'blockdevices': []}),
            mock.patch.object(storage, 'storage_page', return_value=mock.MagicMock()),
            mock.patch.object(storage, 'resolve_storage_identity', side_effect=roles),
            mock.patch.object(storage, 'wished_places', return_value={'photos': 'media'}),
            mock.patch.object(storage, 'choose_usb', side_effect=offline),
            mock.patch.object(existing_page, 'ask', return_value=False),
            mock.patch.object(storage, 'mount_all', side_effect=AssertionError('mounted')),
            mock.patch.object(storage, 'save_storage', side_effect=AssertionError('saved')),
        ):
            chosen = storage.choose_ahead(config, said.append)
        self.assertEqual(config, before)  # the settings themselves are as they were
        self.assertEqual(sorted(chosen['settings']), ['photos', 'storage'])
        self.assertEqual(chosen['places'], {'photos': 'media'})
        self.assertEqual(
            chosen['lines'],
            [
                'Apps drive: the drive chosen before',
                'Media drive: the drive chosen before',
                "Immich's photos and videos: on the media drive. " + storage.SAME_DRIVE_AS_BACKUP,
                'USB backup drive: none for now',
            ],
        )

    def test_the_page_is_made_again_from_the_drives_as_they_are_when_asked_to_look_again(self):
        """A drive formatted while the storage page is open is seen without running setup
        again: r in the terminal (Look again in the window) drops what the page had asked and
        makes it again from a new look."""
        import setup_progress

        config = settings()
        looks = [{'blockdevices': []}, {'blockdevices': [{'name': 'sdb'}]}]
        seen, pages = [], []

        def roles(draft, inventory, **how):
            seen.append((inventory, copy.deepcopy(draft['storage'])))
            draft['storage']['data_ssd'] = {'uuid': 'u-first-look' if len(seen) == 1 else 'u1', 'fstype': 'ext4'}
            if len(seen) == 1:
                raise setup_progress.LookAgain

        def page(context, inventory, again=False):
            pages.append((inventory, again))
            return mock.MagicMock()

        said = []
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'inventory_now', side_effect=looks),
            mock.patch.object(storage, 'storage_page', side_effect=page),
            mock.patch.object(storage, 'resolve_storage_identity', side_effect=roles),
            mock.patch.object(storage, 'wished_places', return_value={}),
            mock.patch.object(storage, 'choose_usb'),
            mock.patch.object(existing_page, 'ask', return_value=False),
            mock.patch.object(drive_table, 'forget_shown') as forgotten,
            mock.patch.object(drive_table, 'say_look_again', wraps=drive_table.say_look_again) as tip,
        ):
            chosen = storage.choose_ahead(config, said.append)
        # The tip is said as a terminal line (the window has its own button for it).
        tip.assert_called_once_with(said.append)
        # Asked twice: the second time from the new look, and from the settings as they
        # were (nothing the first page had chosen is left in them).
        self.assertEqual(seen, [(looks[0], {}), (looks[1], {})])
        self.assertEqual(pages, [(looks[0], True), (looks[1], True)])
        self.assertEqual(chosen['settings']['storage'], ({'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}}, []))
        forgotten.assert_called_once()  # the list is printed again
        self.assertIn(drive_table.LOOK_AGAIN_SAID, said)
        self.assertIn('\nLooking at the drives again...', said)

    def test_after_an_hour_without_an_answer_the_page_is_not_made_again_for_ever(self):
        """The 'Drive space' question left at once gives LookAgain each time: setup stops."""
        import setup_progress

        with (
            mock.patch.object(setup_progress, 'unanswered', True),
            mock.patch.object(storage, 'inventory_now', return_value={'blockdevices': []}),
            mock.patch.object(storage, 'storage_page', return_value=mock.MagicMock()),
            mock.patch.object(storage, 'resolve_storage_identity'),
            mock.patch.object(storage, 'wished_places', return_value={}),
            mock.patch.object(storage, 'wished_installs', return_value={}),
            mock.patch.object(storage, 'choose_usb'),
            mock.patch.object(existing_page, 'ask', return_value=False),
            mock.patch('modules.capacity.ask_ahead', side_effect=[False, False, True]) as asked,
            mock.patch.object(storage, 'settled'),
            mock.patch.object(storage, 'lost_ahead'),
        ):
            wished = settings()
            with self.assertRaises(EOFError):
                storage.drives_ahead(wished, {}, [].append)
        self.assertEqual(asked.call_count, 1)

    def test_the_drives_chosen_before_back_are_kept_for_the_page_asked_again(self):
        """Back on the review starts the storage page with the person's choices, not setup's own."""
        self.addCleanup(drive_table.BEFORE_BACK.clear)
        chosen = {
            'settings': {
                'storage': ({'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}, 'media_hdd': {'uuid': ' u2 '}}, []),
                'photos': ({'external_backup_uuid': 'u9', 'external_backup_fstype': 'ext4'}, []),
            },
            'places': {},
        }
        storage.chosen_before(chosen)
        self.assertEqual(drive_table.BEFORE_BACK, {'data_ssd': 'u1', 'media_hdd': 'u2', 'usb': 'u9'})
        # Where each app keeps its files is kept too, and is what Enter takes when asked again.
        row = {'number': 7, 'uuid': 'u7'}
        storage.chosen_before({**chosen, 'places': {'photos': 'ssd', 'music': row, 'cloud': {'number': 1}}})
        self.assertEqual(drive_table.BEFORE_BACK['places'], {'photos': 'ssd', 'music': {'uuid': 'u7'}})
        self.assertEqual(storage.place_before('photos', ['media', 'ssd'], [row]), (2, 'ssd'))
        self.assertEqual(storage.place_before('music', ['media', 'ssd'], [row]), (3, row))
        self.assertIsNone(storage.place_before('music', ['media', 'ssd'], []))  # that drive is gone
        self.assertIsNone(storage.place_before('movies', ['media', 'ssd'], [row]))
        self.assertEqual(storage.window_place_before('music', [row]), 'drive:7')
        self.assertEqual(storage.window_place_before('photos', []), 'ssd')
        context = mock.Mock()
        with mock.patch.object(drive_table, 'field', return_value='') as asked:
            self.assertEqual(storage.place_asked(context, (['media', 'ssd'], [row]), None, 'photos'), 'ssd')
            self.assertEqual(asked.call_args.args[2], 'Number (Enter for 2, as you chose before): ')
            self.assertEqual(storage.place_asked(context, (['media', 'ssd'], [row]), None, 'cloud'), 'media')
        with mock.patch.object(drive_table, 'field', return_value='1'):
            self.assertEqual(storage.place_asked(context, (['media', 'ssd'], [row]), None, 'photos'), 'media')
        # r looks again at a place's question too, where the page offers it; elsewhere it is no number.
        import setup_progress

        with mock.patch.object(drive_table, 'field', return_value=' R '):
            with setup_progress.page('storage', {'photos': ''}, again=True):
                with self.assertRaises(setup_progress.LookAgain):
                    storage.place_asked(context, (['media', 'ssd'], [row]), None, 'photos')
            self.assertEqual(storage.place_asked(context, (['media', 'ssd'], []), None, 'cloud'), 'media')
        # Setup starts or stops: forgotten. A page that chose nothing leaves nothing.
        storage.chosen_before(None)
        self.assertEqual(drive_table.BEFORE_BACK, {})
        storage.chosen_before({'settings': {'photos': ({'external_backup_wanted': False}, [])}, 'places': {}})
        self.assertEqual(drive_table.BEFORE_BACK, {})

    def test_on_one_drive_the_review_names_that_drive_not_the_drive_of_the_backups(self):
        """With the apps and the backups on one drive, the review says the photos are on that
        one place, as the page offered it, not "on the drive of the backups"."""
        config = settings(
            storage={
                key: {'uuid': 'one-1', 'fstype': 'ext4', 'folder': storage.SHARED_FOLDERS[key]}
                for key in ('data_ssd', 'media_hdd')
            }
        )
        self.assertTrue(storage.one_place(config))
        for place in ('ssd', 'media'):
            with self.subTest(place=place):
                lines = storage.ahead_lines(config, {'blockdevices': []}, {'photos': place})
                line = next(line for line in lines if line.startswith("Immich's"))
                self.assertEqual(
                    line, "Immich's photos and videos: " + storage.ONE_PLACE_SAID + '. ' + storage.SAME_DRIVE_AS_BACKUP
                )

    def test_no_drive_that_can_be_the_offline_backup_is_said(self):
        """With no drive that could be the offline backup, the review still has an
        offline-backup line saying so."""
        config = settings(photos={'deploy_immich': True}, nextcloud={'enabled': False})
        lines = storage.ahead_lines(config, {'blockdevices': []}, {})
        self.assertIn(
            'USB backup drive: not set up, because no drive connected now can be one. To add one, connect a drive you '
            'can unplug and run  sudo bash install.sh  again',
            lines,
        )
        # Without Immich and Nextcloud too: the password list and the app settings still go.
        config = settings(photos={'deploy_immich': False}, nextcloud={'enabled': False})
        self.assertIn(storage.OFFLINE_NONE_YET, storage.ahead_lines(config, {'blockdevices': []}, {}))

    def test_the_review_says_what_happens_to_folders_of_the_persons_own(self):
        own = {'path': '/mnt/tank/films', 'holds': 'movies', 'use': 'in_place', 'new_files': True}
        new = {'path': '/mnt/big/shows', 'holds': 'tv', 'use': 'new_files', 'new_files': True}
        config = settings(**{existing_page.COPIES: [{'holds': 'music', 'path': '/mnt/tank/music'}]})
        with mock.patch('existing_media.extras', return_value=[own, new]):
            lines = storage.ahead_lines(config, {'blockdevices': []}, {})
        self.assertEqual(
            lines[-3:],
            [
                'Your films in /mnt/tank/films: used where they are, and new ones are saved there',
                'New shows are saved in /mnt/big/shows',
                'Your music in /mnt/tank/music: copied into the NekoServer library. Your folder stays as it is',
            ],
        )

    def test_the_room_of_a_drive_that_is_not_open_comes_from_the_list(self):
        config = settings(storage={'data_ssd': {'uuid': 'u1', 'fstype': 'ext4'}, 'media_hdd': {'uuid': 'u2'}})
        table = [
            {'uuid': 'u1', 'size': '100G', 'full': 25, 'new': None},
            {'uuid': 'u2', 'size': '1T', 'full': None, 'new': None},
        ]
        with mock.patch.object(storage, 'findmnt', return_value=None):
            room = storage.room_ahead(config, table)
        self.assertEqual(room, {'ssd': 80, 'media': 1099})
        self.assertEqual(storage.free_on(None), 0)


class StepTests(unittest.TestCase):
    """The storage step of the run that asked ahead."""

    def setUp(self):
        self.addCleanup(drive_table.PLACES_AHEAD.clear)

    def context(self, config):
        context = mock.Mock(config=config, apply=True)
        context.log = self.said.append
        return context

    def places(self, config, kept=(), before=False):
        self.said = []
        with (
            mock.patch.object(storage, 'free_gb', return_value=100),
            mock.patch.object(storage, 'kept_location', return_value=list(kept)),
            mock.patch.object(storage, 'set_up_before', return_value=before),
            mock.patch.object(storage, 'asked_where', side_effect=lambda config, what: what in ('photos', 'movies')),
        ):
            storage.choose_locations(
                self.context(config), input_fn=mock.Mock(side_effect=AssertionError('asked')), interactive=True
            )
        return config.get('locations', {})

    def test_a_place_chosen_ahead_is_not_asked_again(self):
        drive_table.PLACES_AHEAD.update(photos='ssd', movies='media')
        self.assertEqual(self.places(settings()), {'photos': 'ssd', 'movies': 'media'})
        self.assertIn("Immich's photos and videos: on the apps drive", self.said)

    def test_files_found_on_the_mounted_drive_stay_where_they_are(self):
        """A drive from an earlier server: the choice made before it was open gives way."""
        drive_table.PLACES_AHEAD.update(photos='ssd')
        self.assertEqual(self.places(settings(), kept=['media'], before=True), {'photos': 'media'})
        self.assertIn("Immich's photos and videos: kept on the media drive, where the files already are", self.said)

    def test_the_step_opens_no_page_for_what_was_chosen_ahead(self):
        config = settings(
            storage={'data_ssd': {'uuid': 'u1'}, 'media_hdd': {'uuid': 'u2'}},
            photos={'external_backup_wanted': False},
        )
        with (
            mock.patch.object(storage, 'set_up_before', return_value=False),
            mock.patch.object(storage, 'asked_where', side_effect=lambda config, what: what == 'photos'),
        ):
            self.assertEqual(storage.page_fields(config), {'photos': ''})
            drive_table.PLACES_AHEAD.update(photos='ssd')
            self.assertEqual(storage.page_fields(config), {})


class WindowStageTests(unittest.TestCase):
    """The window follows the wizard through the pages before setup starts."""

    def window(self):
        window = setup_gui.Window.__new__(setup_gui.Window)
        window.lock = __import__('threading').Lock()
        window.frozen, window.stage, window.button, window.storage_lines = False, 'apps', None, []
        window.revision = 0
        return window

    def test_a_button_counts_only_on_its_own_page_and_once(self):
        window = self.window()
        self.assertFalse(window.press('back'))  # the first page has no Back
        self.assertTrue(window.press('continue'))
        self.assertEqual((window.pressed(), window.pressed()), ('continue', None))
        window.show('review', ['USB backup drive: none for now'])
        self.assertFalse(window.press('continue'))
        self.assertTrue(window.press('back'))
        window.show('apps')
        self.assertIsNone(window.pressed())  # a press of the page before is forgotten
        self.assertEqual(window.storage_lines, [])
        window.frozen = True
        self.assertFalse(window.press('continue'))  # setup has started

    def test_the_drive_questions_are_shown_as_a_page_of_their_own(self):
        window = self.window()
        window.menu, window.started = None, mock.Mock(is_set=lambda: False)
        self.assertEqual(window._phase(None, []), 'choose')
        window.show('storage')
        self.assertEqual(window._phase(None, []), 'running')
        window.show('review')
        self.assertEqual(window._phase(None, []), 'choose')


if __name__ == '__main__':
    unittest.main()


class AskedOnceTests(unittest.TestCase):
    """ "Change any of these answers?" is asked once, before the approval, not again by the
    onboarding step after it."""

    def test_the_answer_before_the_approval_stands_for_the_steps_after_it(self):
        import guided_setup

        self.addCleanup(guided_setup.OPTIONAL_AGAIN.clear)
        guided_setup.OPTIONAL_AGAIN['again'] = False
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'secrets').mkdir()
            ctx = types.SimpleNamespace(config={'data_mount': folder}, log=lambda _: None)
            import neko_common

            with mock.patch.object(neko_common, 'optional_answers', return_value={'backup_times': 'daily 04:15'}):
                kept = guided_setup.optional_kept(ctx, ['backup_times'], prompt=mock.Mock(side_effect=AssertionError))
        self.assertEqual(kept, ['backup_times'])
