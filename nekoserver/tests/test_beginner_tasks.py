"""Whole tasks a beginner does, followed only by the docs and the product's own messages
("I deleted a movie by mistake", "I forgot the backup password")."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_secrets  # noqa: E402
import outside_request  # noqa: E402
import recovery_wizard  # noqa: E402
from modules import notifications  # noqa: E402
import test_outside_tests  # noqa: E402


def doc(name):
    return (ROOT / name).read_text()


def answers(*values):
    it = iter(values)
    return lambda question='': next(it)


class DeletedPhotoTests(unittest.TestCase):
    """A photo taken on Tuesday and deleted on Thursday is not in the weekly backups yet (the
    photo archive runs on Sundays): the guide and the recovery menu first point to Immich's
    Trash, which keeps it for 30 days."""

    def said(self, config):
        out = []
        recovery_wizard.restore_section(config, answers('0'), out.append)
        return '\n'.join(out)

    def test_the_restore_list_says_to_look_in_the_apps_trash_first(self):
        said = self.said({'media_mount': '/nonexistent/hdd', 'data_mount': '/nonexistent/ssd'})
        self.assertIn('Look in the app\'s own trash first', said)
        self.assertIn('"Trash"', said)
        self.assertIn('"Deleted files"', said)
        self.assertLess(said.index('trash first'), said.index('What would you like to restore?'))

    def test_a_server_without_immich_or_nextcloud_is_not_told_about_their_trash(self):
        config = {
            'media_mount': '/nonexistent/hdd',
            'data_mount': '/nonexistent/ssd',
            'media_apps': {'photos': False, 'movies': True, 'music': False},
            'nextcloud': {'enabled': False},
        }
        self.assertNotIn('trash first', self.said(config))

    def test_recovery_md_sends_a_deleted_photo_to_the_trash_first(self):
        table = doc('RECOVERY.md').split('## Which situation are you in?')[1].split('\n## ')[0]
        for words, trash in (('deleted photos', "Immich's Trash"), ('lost files in Nextcloud', 'Deleted files')):
            row = next(line for line in table.splitlines() if words in line)
            self.assertLess(row.index(trash), row.index('Recovery menu'), row)


class FamilyLoginTests(unittest.TestCase):
    """The guides say how to give each person an Immich login of their own (so their photos
    are not all in the owner's library) and how to keep a child's Jellyfin login to what
    they may see."""

    def test_the_readme_says_how_to_add_someone_in_each_app(self):
        part = doc('README.md').split('**Someone else in the family.**')[1].split('\n**')[0]
        self.assertIn('Create user', part)  # Immich
        self.assertIn('their own library', part)
        self.assertIn('Accounts', part)  # Nextcloud
        self.assertIn('Parental control', part)  # Jellyfin, for a child
        self.assertIn('Seerr', part)

    def test_the_readme_says_what_to_do_when_someone_forgot_their_password(self):
        """A forgotten Immich or Jellyfin password: neither app sends a reset email from a
        home server, so the guide says the administrator sets a new one, and where."""
        part = doc('README.md').split('**Someone forgot their password.**')[1].split('\n**')[0]
        for app, where in (
            ('Immich', '**Reset password**'),
            ('Jellyfin', '*Users* → the person → *Password*'),
            ('Nextcloud', '**Edit**'),
        ):
            self.assertIn(f'In {app}:', part)
            self.assertIn(where, part)
        self.assertIn('account-setup.py show', part)

    def test_the_readme_says_what_to_remove_when_a_phone_is_lost(self):
        """A lost phone with Tailscale and the apps signed in: the guide says what to remove,
        starting with the Tailscale console, so the phone loses the server's addresses."""
        part = doc('README.md').split('**A phone was lost or stolen.**')[1].split('\n**')[0]
        self.assertIn('Tailscale admin console', part)
        self.assertIn('**Remove**', part)
        self.assertLess(part.index('Tailscale'), part.index('Immich'))
        for where in ('*Authorized devices*', '*Devices & sessions*', '*Dashboard* → *Devices*'):
            self.assertIn(where, part)


class LoginsAfterARestoreTests(unittest.TestCase):
    """After a new SSD, setup makes new logins for the new, empty apps; putting a database
    copy (or an app's settings from a night) back brings back the old accounts and passwords.
    The guides say so, and what to answer when setup's account check then fails."""

    def test_immich_s_rebuild_says_which_login_to_use_and_to_tell_setup(self):
        part = doc('RECOVERY.md').split('### Rebuild Immich from the USB drive')[1].split('\n### ')[0]
        step = part[part.index('4. Start Immich') :]
        self.assertIn('Sign in with the Immich login you had before', step)
        self.assertIn('The list of app passwords', step)
        self.assertIn('choose **c** at Immich', step)
        self.assertIn("couldn't sign in to Immich with the saved credentials", step)

    def test_nextcloud_s_database_restore_says_setup_asks_for_the_old_login(self):
        part = doc('RECOVERY.md').split("### Nextcloud's database")[1].split('\n### ')[0]
        step = part[part.index('5. Start Nextcloud') :]
        # The words of setup's own question (questions.py login_retry).
        self.assertIn("couldn't sign in to {app} with the saved credentials", doc('questions.py'))
        self.assertIn("couldn't sign in to Nextcloud with the saved credentials", step)
        self.assertIn('choose **c** at Nextcloud', step)

    def test_an_app_s_settings_put_back_say_its_passwords_are_that_night_s(self):
        part = doc('APP-BACKUPS.md').split("## Putting one app's settings back")[1].split('\n## ')[0]
        self.assertIn('Its logins come back as they were that night', part)
        self.assertIn('choose **c** at that app', part)


class DeletedFilmTests(unittest.TestCase):
    """A film deleted by mistake: the recovery menu and RECOVERY.md's "Which situation are
    you in?" say plainly that films are not in the backups, so nobody looks for a line that
    is never there."""

    def said(self, config):
        out = []
        recovery_wizard.restore_section(config, answers('0'), out.append)
        return '\n'.join(out)

    def test_the_restore_list_says_films_and_music_are_not_backed_up(self):
        said = self.said({'media_mount': '/nonexistent/hdd', 'data_mount': '/nonexistent/ssd'})
        self.assertIn('Films, shows and music are not backed up, so they are not in this list.', said)
        self.assertIn('Radarr or Sonarr', said)
        # Said before the list, where it is read.
        self.assertLess(said.index('not backed up'), said.index('What would you like to restore?'))

    def test_a_server_without_films_or_music_is_not_told_about_them(self):
        config = {
            'media_mount': '/nonexistent/hdd',
            'data_mount': '/nonexistent/ssd',
            'media_apps': {'photos': True, 'movies': False, 'music': False},
        }
        self.assertNotIn('Films, shows and music', self.said(config))

    def test_recovery_md_has_a_row_for_a_deleted_film(self):
        table = doc('RECOVERY.md').split('## Which situation are you in?')[1].split('\n## ')[0]
        row = next(line for line in table.splitlines() if 'deleted a film' in line)
        self.assertIn('not backed up', row)


@unittest.skipUnless(shutil.which('openssl'), 'the openssl command is not installed')
class ForgottenBackupPasswordTests(unittest.TestCase):
    """A forgotten backup password: a wrong one says what to do next, the docs explain it,
    and a command chooses a new one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.keys = Path(self.tmp.name) / 'keys'
        self.out = []
        backup_secrets.setup(ask=answers('first password', 'first password'), out=self.out.append, key_dir=self.keys)

    def test_a_wrong_password_says_what_to_do_when_it_is_forgotten(self):
        with self.assertRaises(RuntimeError) as caught:
            backup_secrets.opening_key(
                self.keys / backup_secrets.KEY_NAME, self.keys / backup_secrets.CERT_NAME, 'guess', False, self.tmp.name
            )
        said = str(caught.exception)
        self.assertIn('nothing was restored', said)
        self.assertIn('account-setup.py show', said)
        self.assertIn('--new-password', said)

    def test_a_new_backup_password_keeps_the_old_key_beside_it(self):
        old = (self.keys / backup_secrets.KEY_NAME).read_bytes()
        typed = answers('second password', 'second password')
        backup_secrets.new_password(typed, self.out.append, self.keys, 'T', usb_copy=lambda: True)
        self.assertTrue(backup_secrets.unlocks('second password', self.keys / backup_secrets.KEY_NAME))
        self.assertEqual((self.keys / (backup_secrets.KEY_NAME + '.before-T')).read_bytes(), old)
        self.assertTrue((self.keys / (backup_secrets.CERT_NAME + '.before-T')).is_file())
        self.assertIn('sudo bash install.sh', self.out[-1])

    def test_the_key_in_use_stays_in_place_while_the_new_password_is_asked(self):
        """The key stays in place while the new password is typed: a backup running meanwhile
        must still find it, or it keeps the passwords unencrypted."""
        old = (self.keys / backup_secrets.KEY_NAME).read_bytes()
        seen = []

        def typed(prompt=''):
            seen.append(
                backup_secrets.configured(self.keys) and (self.keys / backup_secrets.KEY_NAME).read_bytes() == old
            )
            return 'second password'

        backup_secrets.new_password(typed, self.out.append, self.keys, 'T', usb_copy=lambda: True)
        self.assertEqual(seen, [True, True])
        self.assertTrue(backup_secrets.unlocks('second password', self.keys / backup_secrets.KEY_NAME))
        self.assertEqual([p.name for p in self.keys.iterdir() if p.name.startswith('.new-key')], [])

    def test_without_a_usb_copy_setup_is_not_said_to_make_a_new_list(self):
        """Only the weekly USB copy's step seals a password list at setup, so a server without
        one is sent to the next monthly backup, not to setup."""
        typed = answers('second password', 'second password')
        backup_secrets.new_password(typed, self.out.append, self.keys, 'T', usb_copy=lambda: False)
        self.assertNotIn('install.sh', self.out[-1])
        self.assertIn('next monthly backup', self.out[-1])

    def test_no_new_password_confirmed_leaves_the_old_one(self):
        old = (self.keys / backup_secrets.KEY_NAME).read_bytes()
        typed = answers('new password', 'typo', 'short', 'x')
        with self.assertRaisesRegex(RuntimeError, 'nothing changed'):
            backup_secrets.new_password(typed, self.out.append, self.keys, 'T')
        self.assertEqual((self.keys / backup_secrets.KEY_NAME).read_bytes(), old)
        self.assertEqual(
            sorted(p.name for p in self.keys.iterdir()), [backup_secrets.KEY_NAME, backup_secrets.CERT_NAME]
        )

    def test_the_guide_says_what_to_do(self):
        step = doc('GUIDED-SETUP.md').split('### 14. The backup password')[1].split('\n### ')[0]
        self.assertIn('Forgot it?', step)
        self.assertIn('sudo python3 backup_secrets.py --new-password', step)


class WhereTheDocsSayItTests(unittest.TestCase):
    """The docs cover a move to a new PC, a friend watching your films and a new name for the
    server (its name is in every app address)."""

    def situations(self):
        return doc('RECOVERY.md').split('## Which situation are you in?')[1].split('\n## ')[0]

    def test_moving_to_a_new_pc_has_its_row(self):
        row = next(line for line in self.situations().splitlines() if 'new PC' in line)
        self.assertIn('#replace-the-os-and-reattach-the-existing-store', row)
        self.assertIn('Tailscale', row)

    def test_a_friend_and_a_new_name_are_in_the_readme(self):
        use = doc('README.md').split('## Using your server')[1].split('\n## ')[0]
        friend = use.split('**A friend should see your films.**')[1].split('\n\n')[0]
        for words in ('Users', 'administrator', 'Share', ':8443'):
            self.assertIn(words, friend)
        rename = use.split('**Renaming the server.**')[1].split('\n\n')[0]
        self.assertIn('sudo bash install.sh', rename)


class AlertsStoppedTests(unittest.TestCase):
    """The phone stopped getting alerts (the access token was taken back in ntfy). Setup run
    again tests the address and token, and asks again when the alert server refuses them,
    rather than keeping both without a word."""

    # The faked system parts of the finishing screen's retry tests, borrowed as they are.
    save = test_outside_tests.FinishRetryTests.save
    retry = test_outside_tests.FinishRetryTests.retry

    def setUp(self):
        test_outside_tests.FinishRetryTests.setUp(self)
        self.delivery = self.folder / 'delivery.json'
        patch = mock.patch.object(notifications, 'DELIVERY', str(self.delivery))
        patch.start()
        self.addCleanup(patch.stop)
        notifications.guided_setup.interactive.return_value = True
        # Set up, tested and seen on the phone, weeks ago.
        self.save(notifications.PRIVATE_CONFIG, {'endpoint': self.topic, 'token': self.token})
        alerts = self.files[notifications.PRIVATE_CONFIG]
        outside_request.mark_tested(alerts, 'accepted')
        outside_request.mark_seen(alerts, True)

    def failing(self):
        self.delivery.write_text(json.dumps({'format': 'neko-delivery-v1', 'status': 'fail'}))

    def test_delivering_alerts_ask_nothing_and_send_nothing(self):
        self.delivery.write_text(json.dumps({'format': 'neko-delivery-v1', 'status': 'pass'}))
        with mock.patch.object(notifications, 'alerts_form') as form:
            state, server = self.retry(notifications, 401)
        form.assert_not_called()
        self.assertEqual((server.requests, state['status']), ([], 'complete'))

    def test_a_refused_token_is_asked_again_and_the_new_one_tested(self):
        self.failing()
        _, new_topic, new_token = test_outside_tests.a_topic()
        with (
            mock.patch.object(notifications, 'alerts_form', return_value=(new_topic, new_token)) as form,
            mock.patch.object(
                notifications, 'send_test', side_effect=[{'server': 'wrong_token'}, {'server': 'accepted'}]
            ),
            mock.patch.object(notifications.questions, 'yes_no', return_value=True),
        ):
            state, _ = self.retry(notifications, 200)
        form.assert_called_once()
        self.assertEqual(state['status'], 'complete')
        self.assertEqual(json.loads(self.files[notifications.PRIVATE_CONFIG].read_text())['token'], new_token)

    def test_a_network_problem_is_said_and_the_step_waits(self):
        self.failing()
        with mock.patch.object(notifications, 'alerts_form') as form:
            state, server = self.retry(notifications, ConnectionRefusedError)
        form.assert_not_called()
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(state['status'], 'needs_setup')
        self.assertIn('could not reach the alert server', state['reason'])


class NextcloudOffTests(unittest.TestCase):
    """Nextcloud switched off: setup says where its files and database are kept and that the
    weekly USB copy stops taking them, and the recovery menu still offers "Nextcloud files"
    so the copies on the USB drive can be restored."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = {
            'data_mount': str(self.root / 'ssd'),
            'media_mount': str(self.root / 'hdd'),
            'nextcloud': {'enabled': False},
        }

    def set_up_before(self):
        manifest = self.root / 'ssd/compose/nextcloud/compose.yaml'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('services: {}')

    def offered(self):
        return [key for key, _ in recovery_wizard.menu(self.config)]

    def test_a_nextcloud_switched_off_after_it_was_set_up_can_still_be_restored(self):
        self.assertNotIn('cloud', self.offered())  # never set up: nothing to restore
        self.set_up_before()
        self.assertIn('cloud', self.offered())

    def test_turning_it_off_says_what_is_kept_and_what_stops(self):
        from modules import nextcloud

        self.set_up_before()
        logs = []
        ctx = mock.Mock(config=self.config, apply=True, log=logs.append)
        nextcloud.stop_installed(ctx, run_command=mock.Mock(), hold=mock.MagicMock(), journal=self.root / 'none')
        said = logs[-1]
        self.assertIn(str(self.root / 'hdd/cloud/files'), said)
        self.assertIn('USB', said)
        self.assertIn('first page', said)


class NoDesktopTests(unittest.TestCase):
    """A server set up over SSH has no browser. With a stand-in for sshd's forwarding (a
    forwarder running as the account that ran sudo), the setup window lets that account in,
    so an SSH tunnel works, and another account is still refused."""

    def test_no_window_says_the_terminal_is_enough_and_how_to_tunnel(self):
        import wizard

        said = wizard.no_window_said('http://127.0.0.1:40123/t/AbC/', 'alex')
        self.assertIn('nothing is missing', said)
        self.assertIn('ssh -L 40123:127.0.0.1:40123 alex@', said)
        self.assertIn('http://127.0.0.1:40123/t/AbC/', said)

    def test_the_readme_says_so(self):
        self.assertIn('ssh -L 40123:127.0.0.1:40123', doc('README.md'))


class SecondDriveTests(unittest.TestCase):
    """Adding a second HDD for movies: STORAGE.md matches what setup asks (four
    places, the films too) and says what to do once the server is set up."""

    def test_storage_md_says_what_setup_asks_and_what_to_do_later(self):
        import importlib

        storage = importlib.import_module('modules.storage')
        part = doc('STORAGE.md').split('## Where each app keeps your files')[1].split('\n## ')[0]
        self.assertIn(f'where {["one", "two", "three", "four"][len(storage.WHERE) - 1]} things go', part)
        self.assertIn('the films and shows', part)
        later = part.split('**Adding a drive later**')[1]
        self.assertIn('migrate.py', later)
        self.assertIn('#moving-to-a-bigger-drive', later)


class SlowServerTests(unittest.TestCase):
    """A PC that got slow has a Help guide: the Processes page alone does not say what is
    normal."""

    def test_help_has_a_guide_for_a_slow_server(self):
        page = (ROOT / 'dashboard/app.js').read_text()
        cards = page.split('const HELP_CARDS = [')[1].split('];')[0]
        self.assertIn("['slow', 'The server is slow'", cards)
        guide = page.split('  slow: {')[1].split('\n  },')[0]
        for words in ('Processes', 'Immich', 'Jellyfin', 'Restart app', '8 GB'):
            self.assertIn(words, guide)


if __name__ == '__main__':
    unittest.main()
