"""The encrypted list of app passwords on the media drive is made on every server that has a
backup password, with or without a USB backup drive: Family Nest takes it from there, and a
home that has only its nest left needs it to sign in to its apps again."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_store  # noqa: E402
import backup_secrets  # noqa: E402
import installer  # noqa: E402
import recovery_wizard  # noqa: E402

BIN = Path('/srv/nekoserver/installer/runtime/v2/nekoserver-runtime')
GUARD = Path('/etc/nekoserver-backups/storage.json')
UP_TO_DATE = 'The password list on the media drive is up to date.'


class SealTests(unittest.TestCase):
    def setUp(self):
        # Settings with no USB backup drive in them.
        self.config = {'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media', 'photos': {}}
        self.logged = []
        self.addCleanup(mock.patch.stopall)
        self.key = mock.patch.object(backup_secrets, 'configured', return_value=True).start()
        self.drives = mock.patch.object(backup_secrets, 'verify_storage').start()
        native = backup_secrets.native_runtime
        self.deploy = mock.patch.object(native, 'deploy_on_ssd', return_value=BIN).start()
        self.guard = mock.patch.object(native, 'backup_guard', return_value=GUARD).start()
        self.run_ = mock.patch.object(backup_secrets.subprocess, 'run').start()
        self.run_.return_value = mock.Mock(returncode=0, stdout=f'Backups: 2 kept\n{UP_TO_DATE}\n', stderr='')

    def seal(self, **given):
        backup_secrets.seal_password_list(self.config, self.logged.append, **given)

    def test_it_is_made_without_a_usb_backup_drive(self):
        self.seal()
        self.assertEqual(self.run_.call_args.args[0], [str(BIN), 'seal-passwords', '--config', str(GUARD)])
        self.assertEqual(self.logged, [UP_TO_DATE])

    def test_a_drives_file_given_is_used_as_it_is(self):
        self.seal(guard=Path('/saved.json'))
        self.assertEqual(self.run_.call_args.args[0][-1], '/saved.json')
        self.guard.assert_not_called()

    def test_without_a_backup_password_nothing_is_made(self):
        self.key.return_value = False
        self.seal()
        self.deploy.assert_not_called()
        self.run_.assert_not_called()
        self.assertEqual(self.logged, [])

    def test_with_the_apps_drive_away_nothing_is_written_in_its_place(self):
        self.drives.side_effect = RuntimeError('The apps drive is not connected')
        self.seal()
        self.deploy.assert_not_called()
        self.assertIn('The apps drive is not connected', self.logged[0])

    def test_a_failure_is_said_and_stops_nothing(self):
        refused = 'NekoServer runtime failed: The drive is full. No success recorded.'
        self.run_.return_value = mock.Mock(returncode=1, stdout='', stderr=refused)
        self.seal()
        self.run_.side_effect = subprocess.TimeoutExpired('seal', backup_secrets.SEAL_SECONDS)
        self.seal()
        self.assertEqual(len(self.logged), 2)
        for line in self.logged:
            self.assertIn('could not bring the encrypted list of app passwords up to date', line)
        self.assertTrue(self.logged[0].endswith('The error: The drive is full.'), self.logged[0])


class SetupRunTests(unittest.TestCase):
    """Every setup run (an upgrade's too) that has the drives in place ends with the list."""

    def after(self, apply=True, storage='success'):
        states = {'storage': {'status': storage}, 'photo_backup': {'status': 'needs_setup'}}
        with (
            mock.patch.object(installer, 'note_unfinished'),
            mock.patch.object(installer, 'tidy_old_releases'),
            mock.patch.object(installer, 'settle_upgrade'),
            mock.patch.object(installer.backup_secrets, 'seal_password_list') as sealed,
        ):
            installer.after_the_steps(mock.Mock(apply=apply), {}, states, print)
        return sealed.called

    def test_with_no_usb_backup_drive_chosen_the_list_is_made(self):
        self.assertTrue(self.after())

    def test_not_in_a_run_that_only_looks_nor_without_the_drives(self):
        self.assertFalse(self.after(apply=False))
        self.assertFalse(self.after(storage='failed'))


class BroughtBackTests(unittest.TestCase):
    def test_a_list_a_nest_restore_put_back_is_found_by_setup_and_the_recovery_menu(self):
        """The nest's restore puts the list back in backups/password-lists on the media
        drive: the folder the recovery menu and setup's question for a login look in."""
        with tempfile.TemporaryDirectory() as media:
            config = {'media_mount': media}
            self.assertFalse(account_store.password_lists(config))
            run = Path(media) / 'backups/password-lists/1767312000000000-0'
            run.mkdir(parents=True)
            for name in ('manifest.json', 'secrets.tar.cms'):
                (run / name).write_text('{}')
            self.assertTrue(account_store.password_lists(config))
            self.assertEqual([path for path, _ in recovery_wizard.password_snapshots(config)], [run])


if __name__ == '__main__':
    unittest.main()
