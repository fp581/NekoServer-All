"""After the review is approved, setup runs without stopping for what could be
asked before the approval or can wait until the server is usable. The backup password
and the drive space question are asked before the approval, a PIN left empty there is
an answer, and the playback test is left to the finishing page. Each step during the
run still asks when nothing was answered ahead (an older install run again, no window
and no accounts page). All of it simulated: no drive is opened and no key is made for
real here, except in a folder of the test's own."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import copy
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_store  # noqa: E402
import backup_secrets  # noqa: E402
import bring_back_journal  # noqa: E402
import drive_table  # noqa: E402
import existing_page  # noqa: E402
import explanations  # noqa: E402
import setup_progress  # noqa: E402
from modules import capacity, dashboard, maintenance, onboarding, storage  # noqa: E402

CHOSEN = 'my own backup words'
BACKUP_WANTED = account_store.backup_wanted
GIB = capacity.GIB


def settings(folder, **more):
    return {
        'data_mount': folder,
        'media_mount': folder + '-media',
        'accounts': {'enabled': True},
        'media_apps': {'photos': True, 'movies': False, 'music': False},
        'photos': {'deploy_immich': True},
        'nextcloud': {'enabled': False},
        **more,
    }


def typed(*answers):
    it = iter(answers)
    return lambda prompt='': next(it)


class BackupPasswordAheadTests(unittest.TestCase):
    """The backup password on the accounts page, before the approval."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.addCleanup(account_store.AHEAD.clear)
        self.said = []
        for patch in (
            mock.patch.object(account_store, 'others_wanted', return_value=['dashboard_pin']),
            mock.patch.object(account_store, 'backup_wanted', return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_with_passwords_made_for_you_it_is_still_typed_twice(self):
        """A backup password made for you would be kept only on this server, and lost with
        it: the one thing needed to open the backups on a rebuilt server. So it is typed."""
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        account_store.ask_ahead(settings(self.folder), typed('1'), typed(CHOSEN, CHOSEN), self.said.append)
        self.assertEqual(account_store.AHEAD['mode'], 'generate')
        self.assertEqual(account_store.AHEAD['backup'], CHOSEN)
        self.assertNotIn('backup_password', account_store.AHEAD['others'])  # never put in the store
        self.assertIn(f'Backup password: {account_store.BACKUP_NOTE}', self.said)
        self.assertNotIn(CHOSEN, json.dumps(self.said) + json.dumps(setup_progress.events()))
        self.assertFalse((Path(self.folder) / 'secrets').exists())  # nothing written before the approval

    def test_with_your_own_logins_it_is_asked_the_same_way(self):
        pins = typed('', '', CHOSEN, CHOSEN)
        account_store.ask_ahead(settings(self.folder), typed('2', 'neko@example.org'), self.own(pins), self.said.append)
        self.assertEqual(account_store.AHEAD['backup'], CHOSEN)
        self.assertEqual(account_store.AHEAD['others'], {'dashboard_pin': ''})

    @staticmethod
    def own(rest):
        """Immich's password typed twice, then what follows."""
        first = iter(['p' * 12, 'p' * 12])
        return lambda prompt='': next(first, None) or rest(prompt)

    def test_too_short_or_different_is_said_and_three_misses_leave_it_to_the_backups_step(self):
        asked = typed('short', 'short', CHOSEN, CHOSEN + 'x', 'abc', 'abc')
        got = account_store.asked_backup(asked, self.said.append)
        self.assertIsNone(got)
        self.assertIn('Use at least 8 characters, and no line breaks.', self.said)
        self.assertIn("The two passwords don't match. Try again.", self.said)
        self.assertIn(account_store.BACKUP_LATER, self.said)

    def test_the_window_shows_it_typed_in_with_either_choice_and_why(self):
        with account_store.accounts_page(settings(self.folder), [], ['dashboard_pin'], backup=True):
            page = setup_progress.page_shown()
        row = next(row for row in page['apps'] if row['id'] == 'backup_password')
        self.assertEqual(
            (row['secret_only'], row['always'], row['least'], row['note']),
            (True, True, 8, account_store.BACKUP_NOTE),
        )
        self.assertIn('pass:backup_password', page['fields'])
        self.assertEqual(page['fields']['pass:backup_password'], '')  # no value is ever on the page
        js = (ROOT / 'setup-gui/setup.js').read_text()
        self.assertIn('row.app.existing || row.app.always', js)

    def test_a_server_with_a_backup_key_is_not_asked(self):
        with (
            mock.patch.object(account_store, 'backup_wanted', return_value=False),
            mock.patch.object(account_store, 'others_wanted', return_value=[]),
            mock.patch.object(
                account_store, 'load', return_value={'format': 1, 'mode': 'generate', 'apps': {'immich': {}}}
            ),
        ):
            account_store.ask_ahead(settings(self.folder), mock.Mock(side_effect=AssertionError('asked')))
        self.assertEqual(account_store.AHEAD, {})

    def test_wanted_only_without_a_backup_key(self):
        with mock.patch.object(backup_secrets, 'configured', return_value=True):
            self.assertFalse(BACKUP_WANTED())
        with mock.patch.object(backup_secrets, 'configured', return_value=False):
            self.assertTrue(BACKUP_WANTED())
        with mock.patch.object(backup_secrets, 'configured', side_effect=PermissionError):
            self.assertFalse(BACKUP_WANTED())  # left to the step, which asks

    def test_the_review_no_longer_lists_it_once_chosen(self):
        config = json.loads((ROOT / 'config.json').read_text())
        with mock.patch('neko_common.server_exists', return_value=False):
            asked = dict(explanations.review(config))['Setup stops to ask you']
            self.assertIn(explanations.BACKUP_PASSWORD_ASKED[0].upper() + explanations.BACKUP_PASSWORD_ASKED[1:], asked)
            account_store.AHEAD['backup'] = CHOSEN
            asked = dict(explanations.review(config))['Setup stops to ask you']
        self.assertFalse([line for line in asked if 'encrypt your saved app logins' in line])

    def test_the_store_never_gets_it(self):
        config = settings(self.folder)
        account_store.AHEAD.update(mode='generate', apps={}, others={'dashboard_pin': '12345678'}, backup=CHOSEN)
        never = mock.Mock(side_effect=AssertionError('asked'))
        with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
            account_store.collect(config, [], never, never, self.said.append)
        for name in ('credentials.json', 'APP-CREDENTIALS.txt'):
            self.assertNotIn(CHOSEN, (Path(self.folder) / 'secrets/accounts' / name).read_text())


class BackupKeyStepTests(unittest.TestCase):
    """During the run: the monthly backups step makes the key with the answer given
    ahead and asks nothing; with none it asks, as before."""

    def setUp(self):
        self.addCleanup(account_store.AHEAD.clear)
        self.logs = []
        self.ctx = types.SimpleNamespace(log=self.logs.append)
        keys = tempfile.TemporaryDirectory()
        self.addCleanup(keys.cleanup)
        self.keys = Path(keys.name) / 'keys'
        patch = mock.patch.object(backup_secrets, 'configured', side_effect=lambda key_dir=self.keys: False)
        patch.start()
        self.addCleanup(patch.stop)

    def first_step(self):
        from modules import system

        with mock.patch.object(system.selinux_policy, 'setup'):
            system.run(types.SimpleNamespace(config={}, apply=True, log=self.logs.append))

    def test_the_password_chosen_ahead_makes_the_key_without_a_question(self):
        account_store.AHEAD['backup'] = CHOSEN
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        with (
            mock.patch.object(backup_secrets, 'create_key') as made,
            mock.patch('setup_progress.password_page', side_effect=AssertionError('asked')),
            mock.patch.object(maintenance.sys.stdin, 'isatty', return_value=False),  # no terminal needed
        ):
            maintenance.backup_key(self.ctx)
        made.assert_called_once_with(CHOSEN, backup_secrets.KEY_DIR)
        self.assertEqual(self.logs, [backup_secrets.MADE_AHEAD])
        self.assertNotIn('backup', account_store.AHEAD)  # not kept once used
        self.assertNotIn(CHOSEN, json.dumps(self.logs) + json.dumps(setup_progress.events()))

    def test_the_first_step_makes_the_key_so_a_run_that_stops_later_does_not_ask_again(self):
        account_store.AHEAD['backup'] = CHOSEN
        with mock.patch.object(backup_secrets, 'create_key') as made:
            self.first_step()
            self.first_step()
        made.assert_called_once_with(CHOSEN, backup_secrets.KEY_DIR)
        self.assertEqual(self.logs.count(backup_secrets.MADE_AHEAD), 1)
        self.logs.clear()
        # The monthly backups step of the same run does not call it a password from before.
        with mock.patch.object(backup_secrets, 'configured', return_value=True):
            maintenance.backup_key(self.ctx)
        self.assertEqual(self.logs, [])

    def test_a_key_the_first_step_cannot_make_is_left_to_the_backups_step(self):
        account_store.AHEAD['backup'] = CHOSEN
        with mock.patch.object(backup_secrets, 'create_key', side_effect=RuntimeError('openssl')):
            account_store.make_backup_key(self.ctx.log)
        self.assertEqual((account_store.AHEAD['backup'], self.logs), (CHOSEN, []))

    def test_a_key_made_ahead_really_opens_with_that_password(self):
        said = []
        backup_secrets.setup(ask=mock.Mock(side_effect=AssertionError('asked')), out=said.append,
                             key_dir=self.keys, chosen=CHOSEN)  # fmt: skip
        self.assertTrue(backup_secrets.unlocks(CHOSEN, self.keys / backup_secrets.KEY_NAME))
        self.assertEqual(said, [backup_secrets.MADE_AHEAD])

    def test_with_nothing_chosen_ahead_it_still_asks_in_a_terminal(self):
        with (
            mock.patch.object(backup_secrets, 'setup') as asked,
            mock.patch.object(maintenance.sys.stdin, 'isatty', return_value=True),
        ):
            maintenance.backup_key(self.ctx)
        asked.assert_called_once_with(out=self.ctx.log, chosen=None)
        with (
            mock.patch.object(backup_secrets, 'setup') as asked,
            mock.patch.object(maintenance.sys.stdin, 'isatty', return_value=False),
        ):
            maintenance.backup_key(self.ctx)
        asked.assert_not_called()
        self.assertIn('There is no backup password yet', self.logs[-1])


class PinLeftEmptyTests(unittest.TestCase):
    """No PIN, chosen on the accounts page, is an answer the run does not ask again."""

    def setUp(self):
        self.addCleanup(account_store.AHEAD.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(dashboard, 'CONTROL_CONFIG', Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_left_empty_ahead_is_not_asked_again(self):
        account_store.AHEAD.update(others={'dashboard_pin': ''})
        logs = []
        with (
            mock.patch.object(dashboard.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(dashboard.setup_progress, 'password_page', side_effect=AssertionError('asked')),
            mock.patch.object(dashboard, 'save_pin', side_effect=AssertionError('saved')),
        ):
            self.assertFalse(
                dashboard.choose_pin(Path('/x/runtime'), logs.append, ask=mock.Mock(side_effect=AssertionError))
            )
        self.assertEqual(logs, [dashboard.NO_PIN_AHEAD])

    def test_with_no_accounts_page_it_is_still_asked(self):
        asked = []

        def page(*a, **k):
            asked.append(a)
            raise EOFError

        with (
            mock.patch.object(dashboard.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(dashboard.setup_progress, 'password_page', side_effect=page),
            mock.patch('builtins.print'),
            self.assertRaises(EOFError),
        ):
            dashboard.choose_pin(Path('/x/runtime'), lambda line: None)
        self.assertEqual(asked, [('Dashboard PIN',)])

    def test_the_saved_format_is_the_same(self):
        """An old store with a PIN, and one with none: read as before; an empty PIN is
        still only left out of the store, never kept as ''."""
        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder}
            never = mock.Mock(side_effect=AssertionError('asked'))
            with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
                account_store.save(
                    config, {'format': 1, 'mode': 'per-app', 'apps': {}, 'others': {'dashboard_pin': '123456'}}
                )
                self.assertEqual(account_store.load(config)['others'], {'dashboard_pin': '123456'})
                account_store.AHEAD.update(mode='custom', apps={}, others={'dashboard_pin': ''})
                account_store.collect(config, [], never, never, lambda line: None)
                self.assertEqual(account_store.load(config)['others'], {})

    def test_a_login_saved_by_another_run_meanwhile_is_kept(self):
        # account-setup.py read the store, then waited on a question while an app added on
        # the dashboard saved its login.
        with tempfile.TemporaryDirectory() as folder:
            config = {'data_mount': folder}
            username, password = account_store.generate('jellyfin')
            login = {'username': username, 'password': password, 'state': 'verified', 'allow_create': True}
            with mock.patch.object(account_store, 'check_parent'), mock.patch.object(account_store, 'private'):
                account_store.save(config, {'format': 1, 'mode': 'generate', 'apps': {'jellyfin': dict(login)}})
                older = account_store.load(config)
                account_store.made_for_you(config, ['immich'], lambda line: None)
                older['apps']['jellyfin']['state'] = 'planned'
                account_store.save(config, older)
                saved = account_store.load(config)['apps']
        self.assertEqual(sorted(saved), ['immich', 'jellyfin'])
        self.assertEqual(saved['jellyfin']['state'], 'planned')


def ahead_settings(folder):
    return {
        'data_mount': folder + '/apps',
        'media_mount': folder + '/media',
        'storage': {'data_ssd': {'uuid': 'ssd-1', 'fstype': 'ext4'}, 'media_hdd': {'uuid': 'hdd-1', 'fstype': 'ext4'}},
        'photos': {'deploy_immich': True},
        'media_apps': {'photos': True, 'movies': True, 'music': False},
        'nextcloud': {'enabled': False},
    }


# Free space before the drives are opened: the SSD has 60 GB (less than the 100 GB
# recommended), the HDD 2 TB.
FREE = {'ssd-1': 60 * GIB, 'hdd-1': 2000 * GIB}


class DriveSpaceAheadTests(unittest.TestCase):
    """The drive space question on the storage page, from the drives chosen there."""

    def setUp(self):
        self.addCleanup(capacity.ACCEPTED.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.said = []

    def ask(self, answer, config=None, free=FREE):
        return capacity.ask_ahead(config or ahead_settings(self.folder), typed(answer), self.said.append, free.get)

    def test_a_warning_is_asked_on_the_storage_page_and_go_on_is_kept(self):
        self.assertTrue(self.ask('yes'))
        self.assertIn('\n=== Drive space ===', self.said)
        self.assertTrue(any('The apps drive has 60 GB free' in line for line in self.said), self.said)
        self.assertEqual(capacity.ACCEPTED['warned'], {'apps'})

    def test_stop_shows_the_drives_again_and_nothing_is_kept(self):
        self.assertFalse(self.ask('no'))
        self.assertEqual(capacity.ACCEPTED, {})
        self.assertIn('Choose another drive, or free up space on this one and look at the drives again.', self.said)

    def test_nothing_is_asked_with_enough_room_or_when_it_cannot_be_told(self):
        never = mock.Mock(side_effect=AssertionError('asked'))
        config = ahead_settings(self.folder)
        self.assertTrue(
            capacity.ask_ahead(config, never, self.said.append, {'ssd-1': 500 * GIB, 'hdd-1': 2000 * GIB}.get)
        )
        self.assertTrue(capacity.ask_ahead(config, never, self.said.append, lambda uuid: None))
        self.assertEqual(capacity.ACCEPTED, {})

    def run_step(self, config, free, answer=None):
        """The step during the run, with the drives open (`free` by folder)."""
        logs, said = [], []
        ctx = types.SimpleNamespace(apply=True, config=config, log=logs.append)
        prompt = mock.Mock(side_effect=AssertionError('asked')) if answer is None else typed(answer)
        with (
            mock.patch.object(
                capacity.shutil, 'disk_usage', side_effect=lambda path: types.SimpleNamespace(free=free[str(path)])
            ),
            mock.patch.object(capacity, 'same_filesystem', return_value=False),
            mock.patch.object(capacity.guided_setup, 'interactive', return_value=True),
        ):
            result = capacity.run(ctx, prompt, said.append)
        return result, logs, said

    def test_the_run_goes_on_without_asking_when_answered_ahead_for_the_same_drives(self):
        config = ahead_settings(self.folder)
        self.assertTrue(self.ask('yes', config))
        # Measured again with the drives open: a little less free, the same warning.
        free = {config['data_mount']: 59 * GIB, config['media_mount']: 2000 * GIB}
        result, logs, _ = self.run_step(config, free)
        self.assertIsNone(result)
        self.assertIn('Drive space: you chose on the storage page to go on with this.', logs)

    def test_the_run_asks_when_nothing_was_answered_ahead_or_something_else_is_found(self):
        config = ahead_settings(self.folder)
        free = {config['data_mount']: 59 * GIB, config['media_mount']: 2000 * GIB}
        result, _, said = self.run_step(config, free, answer='no')  # nothing answered ahead
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('\n=== Drive space ===', said)
        # Answered ahead for the SSD; the HDD turns out short too once open: asked.
        self.assertTrue(self.ask('yes', config))
        free[config['media_mount']] = 100 * GIB
        result, _, said = self.run_step(config, free, answer='yes')
        self.assertIsNone(result)
        self.assertIn('\n=== Drive space ===', said)
        # Answered ahead for other drives: asked.
        self.assertTrue(self.ask('yes', config))
        other = copy.deepcopy(config)
        other['storage']['data_ssd']['uuid'] = 'ssd-2'
        result, _, said = self.run_step(other, {other['data_mount']: 59 * GIB, other['media_mount']: 2000 * GIB}, 'yes')
        self.assertIn('\n=== Drive space ===', said)

    def test_two_roles_on_one_drive_are_counted_once(self):
        config = ahead_settings(self.folder)
        config['storage']['media_hdd']['uuid'] = 'ssd-1'
        named = []
        warn = capacity.warnings_ahead(config, named, {'ssd-1': 300 * GIB}.get)
        self.assertEqual(named, ['one'])
        self.assertEqual(len(warn), 1)

    def test_free_space_is_read_without_opening_the_drive(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[0] == 'findmnt':
                return types.SimpleNamespace(returncode=1, stdout='')
            header = 'Block count:              1000\nFree blocks:              900\nReserved block count:     50\nBlock size:               4096\n'
            return types.SimpleNamespace(returncode=0, stdout=header)

        self.assertEqual(capacity.free_before_mount('u1', run), 850 * 4096)
        self.assertEqual([argv[0] for argv in calls], ['findmnt', 'dumpe2fs'])
        self.assertNotIn('mount', [argv[0] for argv in calls])
        unreadable = lambda argv, **kwargs: types.SimpleNamespace(returncode=1, stdout='')  # noqa: E731
        self.assertIsNone(capacity.free_before_mount('u1', unreadable))
        self.assertIsNone(capacity.free_before_mount('', run))

    def test_old_settings_without_the_new_parts_still_work(self):
        """A settings file of an earlier release (no "storage" or "photos" section, say):
        nothing is asked ahead, and the step during the run asks as it always did."""
        old = {'data_mount': self.folder + '/apps', 'media_mount': self.folder + '/media'}
        self.assertEqual(
            capacity.chosen_drives(old), {'data_ssd': (None, None), 'media_hdd': (None, None), 'usb': (None, None)}
        )
        self.assertTrue(capacity.ask_ahead(old, mock.Mock(side_effect=AssertionError('asked')), self.said.append))
        free = {old['data_mount']: 59 * GIB, old['media_mount']: 2000 * GIB}
        result, _, said = self.run_step(old, free, answer='yes')
        self.assertIsNone(result)
        self.assertIn('\n=== Drive space ===', said)

    def test_the_storage_page_shows_the_drives_again_on_stop(self):
        config = {
            'data_mount': '/srv/nekoserver-test-apps',
            'media_mount': '/mnt/test-media',
            'storage': {},
            'photos': {},
        }
        looks = []

        def page(context, inventory, again=False):
            looks.append(inventory)
            return mock.MagicMock()

        self.addCleanup(drive_table.TAKEN_AHEAD.clear)
        with (
            mock.patch.object(storage.sys.stdin, 'isatty', return_value=True),
            mock.patch.object(storage, 'others_ahead'),
            mock.patch.object(storage, 'page_fields', return_value={'x': 1}),
            mock.patch.object(storage, 'inventory_now', side_effect=[{'n': 1}, {'n': 2}]),
            mock.patch.object(storage, 'storage_page', side_effect=page),
            mock.patch.object(storage, 'resolve_storage_identity'),
            mock.patch.object(storage, 'wished_places', return_value={}),
            mock.patch.object(storage, 'wished_installs', return_value={}),
            mock.patch.object(storage, 'choose_usb'),
            mock.patch.object(storage, 'settled'),
            mock.patch.object(storage, 'ahead_lines', return_value=[]),
            mock.patch.object(storage, 'disk_line', return_value=''),
            mock.patch.object(storage, 'lost_ahead'),
            mock.patch.object(existing_page, 'ask', return_value=False),
            mock.patch.object(drive_table, 'forget_shown'),
            mock.patch.object(capacity, 'ask_ahead', side_effect=[False, True]) as asked,
        ):
            storage.choose_ahead(config, self.said.append)
        self.assertEqual(asked.call_count, 2)
        self.assertEqual(looks, [{'n': 1}, {'n': 2}])


class PlaybackLaterTests(unittest.TestCase):
    """The playback test is never asked during the run; the finishing page has it."""

    def test_it_is_not_asked_and_the_finishing_page_offers_it(self):
        import finish_states

        with tempfile.TemporaryDirectory() as folder:
            logs = []
            ctx = types.SimpleNamespace(
                config={'data_mount': folder, 'media': {'services': ['jellyfin']}}, log=logs.append
            )
            with (
                mock.patch.object(onboarding.guided_setup, 'checkpoint', side_effect=AssertionError('asked')),
                mock.patch('builtins.input', side_effect=AssertionError('asked')),
            ):
                onboarding.witness_playback(ctx)
            self.assertEqual(logs, [onboarding.PLAYBACK_LATER])
        # The finishing page's row for Jellyfin's test, with nobody's word on it yet: Try it.
        facts = {'person': {}, 'witnessed': {}, 'library': {'jellyfin': 3}}
        self.assertEqual(
            finish_states.tried(facts, 'play_video', 'jellyfin', needs_library=True),
            finish_states.row(finish_states.NOT_TESTED, 'nobody_tried_yet', do='try', test='play_video'),
        )

    def test_no_download_sources_are_offered_when_prowlarr_came_back_with_its_own(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'installer').mkdir()
            said = []
            config = {'data_mount': folder, 'media': {'services': ['sonarr', 'prowlarr']}}
            ctx = mock.Mock(config=config, log=said.append)
            asked = []
            with (
                mock.patch.object(onboarding.guided_setup, 'optional_kept', return_value=[]),
                mock.patch.object(onboarding.setup_progress, 'run_program', lambda script, args: asked.append(args)),
                mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            ):
                onboarding.connected_with_you(ctx, {}, ['python3', 'onboard.py'])
                journal = bring_back_journal.Journal(config)
                journal.begin(True, ['prowlarr'])
                journal.set('prowlarr', bring_back_journal.BACK)
                onboarding.connected_with_you(ctx, {}, ['python3', 'onboard.py'])
            self.assertEqual(['--indexers' in args for args in asked], [True, False])
            self.assertEqual(said, [onboarding.SOURCES_BACK])

    def test_a_rerun_is_not_asked_whether_to_ask_it_again(self):
        """With only the playback test kept from before (a server without Prowlarr),
        "Change any of these answers?" is not asked for it alone."""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'config').mkdir()
            (Path(folder) / 'config/onboarding-answers.json').write_text(json.dumps({'playback': 'skipped'}))
            ctx = mock.Mock(config={'data_mount': folder, 'onboarding': {}, 'media': {'services': ['jellyfin']}})
            del ctx.ask_optional_again
            with (
                mock.patch.object(onboarding.guided_setup, 'OPTIONAL_AGAIN', {}),
                mock.patch('questions.yes_no', side_effect=AssertionError('asked')),
                mock.patch.object(onboarding.setup_progress, 'run_program', return_value=0),
                mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            ):
                onboarding.connected_with_you(ctx, {}, ['python3', 'onboard.py'])
            self.assertEqual(ctx.optional_kept, [])


if __name__ == '__main__':
    unittest.main()
