"""The step that brings a rebuilt server's apps back (bring_back.py): one question, then the
logins, the download VPN and every app from the same night; a run cut off anywhere is finished
without asking again; nothing happens with nobody at the terminal."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import account_store  # noqa: E402
import backup_secrets  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import download_vpn  # noqa: E402
import installer  # noqa: E402
import questions  # noqa: E402
import recovery_tools  # noqa: E402
import snapshot_restore  # noqa: E402
from modules import nextcloud as nextcloud_step  # noqa: E402
from rebuilt_server import DAY, LAST_NIGHT, NEW, OLD, PASSWORD, RebuiltServer  # noqa: E402
from roomy import roomy_drive  # noqa: E402

HELD = {'sonarr/sonarr.db': b'shows', 'radarr/radarr.db': b'films', 'jellyfin/data/jellyfin.db': b'users'}
VPN_FILE = f'{download_vpn.FACTS["folder"]}/{download_vpn.FACTS["wireguard"]}'
APPS = ('jellyfin', 'sonarr', 'radarr')


class PowerCut(BaseException):
    """The computer stops: nothing in the code under test may catch it and go on."""


def store(*apps):
    """The old server's saved logins of these apps, as its store keeps them."""
    entry = {'username': 'mary', 'state': 'verified', 'allow_create': False}
    logins = {app: {**entry, 'password': f'the-old-{app}'} for app in apps}
    return json.dumps({'format': 1, 'mode': 'custom', 'apps': logins})


OLD_LIST = {
    str(account_store.STORE): store(*APPS),
    str(account_store.STORE.with_name(account_store.NEWER_LOGINS)): store('bazarr'),
    VPN_FILE: '[Interface]\n',
}


@unittest.skipUnless(shutil.which('openssl'), 'the openssl command is not installed')
class StepTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.interactive = True
        self.answers = {'bring_back': True}
        self.passwords = [PASSWORD]
        self.asked, self.variants = [], []
        self.logins = {}
        real_stat = Path.stat
        stand_ins = (
            (snapshot_restore.os, 'geteuid', lambda: 0),
            (bring_back, 'verify_storage', lambda config: None),
            (recovery_tools, 'lock', lambda config: contextlib.nullcontext()),
            (bring_back.guided_setup, 'interactive', lambda ctx: self.interactive),
            (questions, 'yes_no', self.yes_no),
            (questions, 'ask', self.ask),
            (account_store, 'enabled', lambda config: True),
            (account_store, 'selected', lambda config, plan: [*APPS, 'bazarr']),
            (account_store, 'private', lambda path, directory=False: real_stat(path)),
            (account_store, 'load', lambda config: json.loads(json.dumps(self.logins))),
            (account_store, 'save', lambda config, value: self.logins.update(value)),
            (download_vpn, 'keep_file', self.keep_file),
        )
        for target, name, stand_in in stand_ins:
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(bring_back.GIVEN.clear)
        self.new_server()

    def new_server(self, name='server'):
        self.server = RebuiltServer(Path(self.folder.name) / name, keys=Path(self.folder.name) / 'keys')
        self.config, self.said = self.server.config, self.server.said
        new = {'username': 'neko_1', 'password': 'made-here-just-now', 'state': 'planned', 'allow_create': True}
        self.logins.update(format=1, mode='generate', apps={app: dict(new) for app in [*APPS, 'bazarr']})

    def with_backups(self, held=None):
        self.server.night(held or HELD)
        self.server.password_list(OLD_LIST)

    def yes_no(self, key, *args, **values):
        self.asked.append(key)
        self.variants.append(values.get('variant'))
        questions.words(key, **values)  # every value its words name is given
        return self.answers.get(key)

    def ask(self, key, *args, **values):
        self.asked.append(key)
        questions.words(key, **values)
        return self.passwords.pop(0) if self.passwords else ''

    def keep_file(self, config, path, login=None):
        folder = download_vpn.folder(config['data_mount'])
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, folder / path.name)
        return 'wireguard', None

    def run_step(self):
        """One setup run's step: a new run knows no password and reads the journal from the drive."""
        bring_back.GIVEN.clear()
        self.asked.clear()
        with self.server.in_place():
            return bring_back.run(self.server.ctx)

    def states(self):
        return steps.Journal(self.config).parts()

    def assert_everything_is_back(self):
        for app in APPS:
            held = {name.partition('/')[2]: body for name, body in HELD.items() if name.startswith(app + '/')}
            self.assertEqual(self.server.settings(app), held)
            self.assertEqual(self.logins['apps'][app]['password'], f'the-old-{app}')
            self.assertFalse(self.logins['apps'][app]['allow_create'])
        self.assertEqual(self.logins['apps']['bazarr']['password'], 'the-old-bazarr')
        self.assertTrue(self.logins['apps']['bazarr']['allow_create'])  # it starts empty
        self.assertIs(download_vpn.dashboard_choice(self.config['data_mount']), True)
        self.assertEqual(len(list(self.server.home.iterdir())), 1)  # one opened list
        self.assertFalse((self.server.data / bring_back.app_restore.STAGING).exists())

    def test_one_question_and_the_old_password_bring_everything_back(self):
        self.with_backups()
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, ['bring_back', 'old_backup_password'])
        self.assert_everything_is_back()
        self.assertEqual(self.states()['bazarr'], steps.NOT_HELD)
        # Not even the journal knows the password.
        self.assertNotIn(PASSWORD, (self.server.data / steps.FILE).read_text())
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, [])

    def test_a_run_cut_off_after_any_line_of_the_journal_is_finished_without_asking_again(self):
        for cut in range(1, 100):
            self.new_server(f'cut-{cut}')
            self.with_backups()
            self.passwords = [PASSWORD]
            whole = not self.cut_off_after(cut)
            answered = steps.Journal(self.config).answer
            self.passwords = [PASSWORD]
            self.assertIsNone(self.run_step())
            self.assertEqual('bring_back' in self.asked, answered is None, cut)
            self.assert_everything_is_back()
            if whole:
                break
        self.assertGreater(cut, 10)

    def cut_off_after(self, count):
        left, save = [count], steps.Journal.save

        def counted(journal):
            save(journal)
            left[0] -= 1
            if left[0] == 0:
                raise PowerCut

        with mock.patch.object(steps.Journal, 'save', counted):
            try:
                self.run_step()
            except PowerCut:
                return True
        return False

    def test_starting_with_empty_apps_is_remembered(self):
        self.with_backups()
        self.answers['bring_back'] = False
        self.assertIsNone(self.run_step())
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, [])
        self.assertEqual(self.server.settings('sonarr'), {})
        self.assertEqual(self.logins['apps']['sonarr']['username'], 'neko_1')

    def test_with_nobody_there_nothing_is_restored_and_the_apps_wait(self):
        self.with_backups()
        self.interactive = False
        self.assertEqual(self.run_step()['status'], 'needs_setup')
        self.assertEqual((self.asked, self.states()), ([], {}))
        self.interactive = True
        self.answers['bring_back'] = None  # Ctrl+D: not decided
        self.assertEqual(self.run_step()['status'], 'needs_setup')
        self.assertIsNone(steps.Journal(self.config).answer)

    def test_an_app_added_from_the_dashboard_of_a_working_server_is_not_held_up(self):
        self.with_backups()
        for app in ('jellyfin', 'sonarr'):
            (self.server.data / 'appdata' / app).mkdir(parents=True)
            (self.server.data / 'appdata' / app / 'app.db').write_text('in use')
        self.interactive = False
        self.assertIsNone(self.run_step())
        self.assertIn('Radarr', ' '.join(self.said))
        self.assertEqual(self.server.settings('radarr'), {})

    def healthy_and_never_marked(self):
        """A server from a release that recorded no drive, with a new, empty Radarr: its own nights
        are newer than its apps drive, and name none."""
        for name in ('jellyfin', 'sonarr', 'bazarr'):
            (self.server.data / 'appdata' / name).mkdir(parents=True)
            (self.server.data / 'appdata' / name / 'app.db').write_text('in use')
        self.server.night(HELD, origin=None)
        self.server.password_list(OLD_LIST, origin=None)
        self.seal_on_usb(self.server.night(HELD, origin=None, folder=self.server.root / 'made'), origin=None)
        self.server.plugged_in = True

    def test_a_healthy_server_without_a_drive_record_gets_no_question_and_no_line(self):
        self.healthy_and_never_marked()
        with mock.patch.object(bring_back.backup_origin, 'born', return_value=float(LAST_NIGHT - 100 * DAY)):
            for self.interactive in (False, True):
                self.assertIsNone(self.run_step())
                self.assertEqual((self.asked, self.said), ([], []))
        self.assertFalse((self.server.data / steps.FILE).exists())

    def test_a_rebuild_is_noticed_when_the_drive_is_older_than_its_backups_or_says_nothing(self):
        """The backups name no drive. Asked only at the keyboard, and only with nothing here yet."""
        self.server.night(HELD, origin=None)
        self.server.password_list(OLD_LIST, origin=None)
        for made in (float(LAST_NIGHT - DAY), 0.0):
            with mock.patch.object(bring_back.backup_origin, 'born', return_value=made):
                self.interactive = False
                self.assertIsNone(self.run_step())
                self.assertEqual((self.asked, self.said), ([], []))
                self.interactive, self.answers['bring_back'] = True, None  # left for the next run
                self.run_step()
                self.assertEqual(self.asked, ['bring_back'])
                self.assertEqual(self.variants.pop(), 'perhaps')
        here = self.server.data / 'appdata/sonarr/app.db'
        here.parent.mkdir(parents=True)
        here.write_text('in use')
        with mock.patch.object(bring_back.backup_origin, 'born', return_value=0.0):
            self.assertIsNone(self.run_step())
            self.assertEqual(self.asked, [])
            shutil.rmtree(here.parent)
            self.answers['bring_back'] = True
            self.assertIsNone(self.run_step())
        self.assert_everything_is_back()

    def test_first_apps_on_a_healthy_server_start_empty_after_a_no(self):
        self.server.night(HELD, origin=None)
        self.answers['bring_back'] = False
        with mock.patch.object(bring_back.backup_origin, 'born', return_value=0.0):
            self.assertIsNone(self.run_step())
            self.assertEqual(self.asked, ['bring_back'])
            self.assertIsNone(self.run_step())
            self.assertEqual(self.asked, [])
        self.assertEqual(self.server.settings('sonarr'), {})

    def test_a_record_that_cannot_be_read_is_said_and_never_written_over(self):
        record = self.server.data / steps.FILE
        record.write_text('{"format": "neko-br')
        self.assertIsNone(self.run_step())
        self.assertIn(str(record), self.said[-1])
        bring_back.settle(self.config)
        self.assertEqual(record.read_text(), '{"format": "neko-br')
        self.with_backups()  # an app that is not back yet would start empty
        with self.assertRaisesRegex(RuntimeError, 'delete that file'):
            self.run_step()
        self.assertEqual(self.asked, [])
        record.unlink()
        self.assertIsNone(self.run_step())
        self.assert_everything_is_back()

    def test_after_a_no_the_next_question_waits_until_the_drive_is_marked(self):
        self.healthy_and_never_marked()  # but on a drive made after those nights
        self.answers['bring_back'] = False
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, ['bring_back'])
        self.server.drive_id()
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, ['bring_back_replace'])

    def test_a_server_without_backups_is_asked_nothing(self):
        self.assertIsNone(self.run_step())
        self.assertEqual((self.asked, self.said), ([], []))
        self.assertFalse((self.server.data / steps.FILE).exists())

    def test_without_the_password_the_settings_still_come_back(self):
        self.with_backups()
        self.passwords = ['wrong one', 'wrong two', 'wrong three', 'never asked']
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked.count('old_backup_password'), bring_back.PASSWORD_TRIES)
        self.assertEqual(self.server.settings('sonarr'), {'sonarr.db': b'shows'})
        self.assertEqual(self.states()[steps.LOGINS], steps.WITHOUT)
        # Its accounts are the old ones: setup asks for the login instead of making one.
        sonarr = self.logins['apps']['sonarr']
        self.assertEqual((sonarr['allow_create'], sonarr['restored']), (False, True))
        self.assertIsNone(download_vpn.dashboard_choice(self.config['data_mount']))

    def test_an_app_that_cannot_come_back_is_never_started_empty_unasked(self):
        self.with_backups()
        damaged = next((self.server.media / 'backups/media-applications').rglob('radarr.db'))
        damaged.write_bytes(b'filmz')
        self.answers['bring_back_without'] = False
        with self.assertRaisesRegex(RuntimeError, 'Radarr'):
            self.run_step()
        self.assertEqual(self.server.settings('sonarr'), {'sonarr.db': b'shows'})
        damaged.write_bytes(b'films')  # the cause is gone: the next run goes on
        self.assertIsNone(self.run_step())
        self.assert_everything_is_back()
        self.assertNotIn('bring_back', self.asked)

    def test_going_on_without_a_damaged_app_is_remembered_with_its_reason(self):
        self.with_backups()
        next((self.server.media / 'backups/media-applications').rglob('radarr.db')).write_bytes(b'filmz')
        self.answers['bring_back_without'] = True
        self.assertIsNone(self.run_step())
        journal = steps.Journal(self.config)
        self.assertEqual(journal.state('radarr'), steps.WITHOUT)
        self.assertIn('checksum', journal.why('radarr'))
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, [])

    def test_the_usb_drives_copy_is_opened_once_and_restored_from_the_apps_drive(self):
        night = self.server.night(HELD, folder=self.server.root / 'made')
        self.seal_on_usb(night)
        self.server.password_list(OLD_LIST, folder=self.server.usb / 'passwords')
        self.server.plugged_in = True
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, ['bring_back', 'old_backup_password'])  # one password for both
        self.assert_everything_is_back()

    def test_an_app_in_the_usb_drives_night_that_was_not_chosen_is_named(self):
        """What that night holds shows only once it is opened."""
        self.seal_on_usb(self.server.night({**HELD, 'lidarr/lidarr.db': b'music'}, folder=self.server.root / 'made'))
        self.server.password_list(OLD_LIST, folder=self.server.usb / 'passwords')
        self.server.plugged_in = True
        self.run_step()
        self.assertEqual(steps.Journal(self.config).fact('not_chosen'), ['lidarr'])

    def seal_on_usb(self, night, origin=OLD):
        """The weekly copy's app settings: the night, encrypted as usb_app_settings.rs does it."""
        copy = self.server.usb / 'app-settings' / night.name
        copy.mkdir(parents=True)
        secret = self.server.root / 'secret'
        secret.mkdir()
        (secret / 'archive-password').write_text('00ff')
        packed = subprocess.run(
            ['tar', '--create', '--file', '-', '-C', str(night), 'manifest.json', 'payload'],
            capture_output=True,
            check=True,
        ).stdout
        subprocess.run(
            [
                'openssl',
                'enc',
                *backup_secrets.APP_ENC_ARGS,
                '-pass',
                'pass:00ff',
                '-out',
                str(copy / 'settings.tar.enc'),
            ],
            input=packed,
            check=True,
        )
        self.server.seal_file(secret / 'archive-password', copy / backup_secrets.APP_ARCHIVE_KEY)
        names = {
            'archive': backup_secrets.APP_ARCHIVE,
            'archive_key': backup_secrets.APP_ARCHIVE_KEY,
            'secrets_key': backup_secrets.KEY_NAME,
            'secrets_cert': backup_secrets.CERT_NAME,
        }
        sums = {key: backup_secrets.sha256(copy / name) for key, name in names.items()}
        manifest = {'format': backup_secrets.USB_APP_SETTINGS_FORMAT, 'sha256': sums, 'origin': origin}
        (copy / 'manifest.json').write_text(json.dumps(manifest))

    def test_backups_made_since_the_rebuild_are_never_the_source(self):
        self.with_backups()
        self.server.night({'sonarr/sonarr.db': b'empty'}, made=LAST_NIGHT + 2 * DAY, origin=NEW)
        self.server.drive_id()
        self.run_step()
        self.assertEqual(self.server.settings('sonarr'), {'sonarr.db': b'shows'})


class OrderTests(unittest.TestCase):
    def test_the_step_runs_before_every_app_and_after_the_nests_restore(self):
        modules = installer.load_modules(ROOT / 'modules')
        profiles = json.loads((ROOT / 'config.json').read_text())['profiles']
        for profile in ('full', 'media', 'photos', 'cloud', 'music'):
            plan = installer.ordered(modules, profiles[profile])
            step = plan.index('bring_back')
            self.assertLess(plan.index('account_credentials'), step, profile)
            for later in {'media', 'photos', 'nextcloud', 'accounts'} & set(plan):
                self.assertLess(step, plan.index(later), (profile, later))
            if 'family_nest' in plan:
                self.assertLess(plan.index('family_nest'), step)

    def test_an_older_release_put_back_after_a_failed_upgrade_knows_every_step(self):
        """The settings file names no new step: 2.0.0 stops at a profile with one it lacks."""
        self.assertNotIn('bring_back', (ROOT / 'config.json').read_text())


class NextcloudTests(unittest.TestCase):
    def step_ends(self, server, installed_at=None, here=True):
        """The Nextcloud step to its end, without Docker. `here`: its Compose files are there."""
        folder = server.data / nextcloud_step.DEFINITION
        names = (nextcloud_step.COMPOSE_FILE, '.env', 'managed.json')

        def files(*_):
            folder.mkdir(parents=True, exist_ok=True)
            for name in names:
                (folder / name).write_text('{"image": "nextcloud:31-apache"}')

        if here:
            files()
        quiet = ('refuse_shared_env', 'adopt_admin', 'brought_up_to_date', 'verify_storage', 'command', 'compose_up')
        quiet += ('finish_install', 'account_folders', 'files_folder_to_give_back', 'restore_pieces')
        with (
            mock.patch.multiple(nextcloud_step, **{name: mock.Mock(return_value=None) for name in quiet}),
            mock.patch.object(nextcloud_step, 'first_install', files),
            mock.patch.object(nextcloud_step.account_store, 'enabled', return_value=False),
            mock.patch.object(nextcloud_step.nextcloud_restore, 'offered', return_value=(False, None)),
            mock.patch.object(nextcloud_step.nextcloud_restore, 'installed_at', return_value=installed_at),
            mock.patch.object(nextcloud_step.nextcloud_restore, 'earlier_left'),
        ):
            self.assertIsNone(nextcloud_step.installed(server.ctx, {'image': 'x'}, folder))
        return steps.Journal(server.config).state(steps.NEXTCLOUD)

    def test_every_end_of_the_step_ends_the_waiting(self):
        """The backup jobs wait as long as the part does."""
        later = time.time() + 60
        for name, how, end in (
            ('moved away', {'here': False}, steps.WITHOUT),  # its files moved away, and a new one made
            ('cut off', {'installed_at': 1.0}, steps.BACK),  # the old one was in its place already
            ('not said', {'installed_at': None}, steps.BACK),
            ('new, cut off', {'installed_at': later}, steps.WITHOUT),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                server = RebuiltServer(folder)
                steps.Journal(server.config).begin(True, [steps.NEXTCLOUD], made=LAST_NIGHT)
                self.assertEqual(self.step_ends(server, **how), end)

    def test_an_app_switched_off_is_not_waited_for(self):
        with tempfile.TemporaryDirectory() as folder:
            server = RebuiltServer(folder)
            bring_back.settle(server.config)
            self.assertFalse((server.data / steps.FILE).exists())
            steps.Journal(server.config).begin(True, [steps.PHOTOS, steps.IMMICH, steps.NEXTCLOUD])
            bring_back.settle(server.config)
            off = steps.Journal(server.config).fact(steps.SWITCHED_OFF)
            self.assertEqual(off, [steps.IMMICH, steps.NEXTCLOUD])
            server.with_photos()
            bring_back.settle(server.config)
            self.assertEqual(steps.Journal(server.config).fact(steps.SWITCHED_OFF), [steps.NEXTCLOUD])

    def test_the_answer_and_the_password_serve_nextclouds_own_question(self):
        with tempfile.TemporaryDirectory() as folder:
            server = RebuiltServer(folder)
            self.assertFalse(bring_back.nextcloud_given(server.config))
            steps.Journal(server.config).begin(True, [steps.NEXTCLOUD])
            self.assertTrue(bring_back.nextcloud_given(server.config))
            bring_back.nextcloud_back(server.config)
            self.assertFalse(bring_back.nextcloud_given(server.config))
            self.assertEqual(steps.Journal(server.config).state(steps.NEXTCLOUD), steps.BACK)
            opened = mock.Mock(return_value='opened')
            with (
                mock.patch.dict(bring_back.GIVEN, {'password': PASSWORD}),
                mock.patch.object(backup_secrets, 'restore', opened),
                mock.patch.object(backup_secrets, 'asked_restore') as asked,
            ):
                self.assertEqual(bring_back.open_for_nextcloud(server.ctx, 'run', 'into'), 'opened')
                self.assertEqual(opened.call_args.args[2], PASSWORD)
                asked.assert_not_called()
                opened.side_effect = backup_secrets.WrongPassword('another one')
                bring_back.open_for_nextcloud(server.ctx, 'run', 'into')
                asked.assert_called_once()


if __name__ == '__main__':
    unittest.main()
