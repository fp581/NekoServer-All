"""The media apps' settings brought back from one night (app_restore.py): checked first, one
app at a time, never over data that is there, and finished by the next run wherever a run was
cut off."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import account_store  # noqa: E402
import app_restore  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import snapshot_restore  # noqa: E402
from rebuilt_server import RebuiltServer  # noqa: E402
from roomy import roomy_drive  # noqa: E402

APPS = ('sonarr', 'radarr', 'prowlarr')
HELD = {
    'sonarr/config.xml': b'<sonarr/>',
    'sonarr/logs/old.txt': b'log',
    'sonarr/sonarr.db': b'shows',
    'radarr/config.xml': b'<radarr/>',
    'radarr/radarr.db': b'films',
    'prowlarr/prowlarr.db': b'sources',
}


class PowerCut(BaseException):
    """The computer stops: nothing in the code under test may catch it and go on."""


def of(app):
    return {name.partition('/')[2]: body for name, body in HELD.items() if name.startswith(app + '/')}


class AppRestoreTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.held = tempfile.TemporaryDirectory()
        self.addCleanup(self.held.cleanup)
        root = mock.patch.object(snapshot_restore.os, 'geteuid', return_value=0)
        root.start()
        self.addCleanup(root.stop)
        self.new_server()

    def new_server(self, name='server'):
        self.server = RebuiltServer(Path(self.held.name) / name, services=APPS)
        self.config = self.server.config
        self.night = self.server.night(HELD)
        steps.Journal(self.config).begin(True, APPS)

    def run_once(self):
        """One setup run's part, with the journal read from the drive as a new run reads it."""
        journal = steps.Journal(self.config)
        failed = app_restore.restore_apps(self.config, journal, APPS, self.night, self.server.said.append)
        return failed, steps.Journal(self.config).parts()

    def assert_all_back(self):
        for app in APPS:
            self.assertEqual(self.server.settings(app), of(app))
        self.assertFalse((self.server.data / app_restore.STAGING).exists())

    def test_every_app_gets_its_own_settings_back(self):
        failed, states = self.run_once()
        self.assertEqual((failed, states), ({}, dict.fromkeys(APPS, steps.BACK)))
        self.assert_all_back()
        folder = self.server.data / 'appdata/sonarr'
        self.assertEqual(folder.stat().st_mode & 0o777, 0o750)
        self.assertEqual((folder / 'sonarr.db').stat().st_mode & 0o777, 0o640)
        self.assertIn('Sonarr: its settings and lists are back.', self.server.said)

    def test_cut_off_after_any_step_the_next_run_finishes(self):
        """The power goes after every single move and every single line of the journal, in turn:
        the next run asks nothing, and each app ends with exactly the files of the backup."""
        for point in ('rename', 'journal'):
            for after in range(1, 100):
                self.new_server(f'{point}-{after}')
                if not self.cut_off_after(point, after):
                    break
                self.assertTrue(steps.Journal(self.config).answer)
                failed, states = self.run_once()
                self.assertEqual((failed, states), ({}, dict.fromkeys(APPS, steps.BACK)), (point, after))
                self.assert_all_back()
            self.assertGreater(after, len(APPS), point)  # each app was cut at least once

    def cut_off_after(self, point, count):
        """Whether the run was cut off right after its `count`th move or journal line."""
        left = [count]
        real = {'rename': os.rename, 'journal': steps.Journal.save}[point]

        def counted(*args, **kwargs):
            done = real(*args, **kwargs)
            left[0] -= 1
            if left[0] == 0:
                raise PowerCut
            return done

        owner = app_restore.os if point == 'rename' else steps.Journal
        with mock.patch.object(owner, 'save' if point == 'journal' else 'rename', counted):
            try:
                self.run_once()
            except PowerCut:
                return True
        return False

    def test_a_second_run_changes_nothing(self):
        self.run_once()
        used = self.server.data / 'appdata/sonarr/sonarr.db'
        used.write_bytes(b'shows and more')
        failed, _ = self.run_once()
        self.assertEqual((failed, used.read_bytes()), ({}, b'shows and more'))

    def test_an_app_with_data_is_left_as_it_is(self):
        newer = self.server.data / 'appdata/radarr/radarr.db'
        newer.parent.mkdir(parents=True)
        newer.write_bytes(b'newer films')
        failed, states = self.run_once()
        self.assertEqual((failed, states['radarr'], states['sonarr']), ({}, steps.HAS_DATA, steps.BACK))
        self.assertEqual(self.server.settings('radarr'), {'radarr.db': b'newer films'})

    def test_a_damaged_app_is_never_put_in_place_and_holds_no_other_up(self):
        (self.night / 'payload/appdata/radarr/radarr.db').write_bytes(b'filmz')
        failed, states = self.run_once()
        self.assertEqual(list(failed), ['radarr'])
        self.assertIn('checksum', failed['radarr'])
        self.assertEqual(states, {'sonarr': steps.BACK, 'radarr': steps.WAITING, 'prowlarr': steps.BACK})
        self.assertEqual(self.server.settings('radarr'), {})

    def test_an_app_the_backup_does_not_hold_is_said_to_be_missing(self):
        steps.Journal(self.config).begin(True, ['jellyfin'])
        journal = steps.Journal(self.config)
        self.assertEqual(
            app_restore.restore_apps(self.config, journal, ['jellyfin'], self.night, self.server.said.append), {}
        )
        self.assertEqual(journal.state('jellyfin'), steps.NOT_HELD)

    def test_an_app_on_a_drive_of_its_own_comes_back_onto_that_drive(self):
        """Its folder there is mounted at the apps drive's place: it is filled, never replaced."""
        own = self.server.root / 'big/nekoserver/appdata/sonarr'
        own.mkdir(parents=True)
        inode = own.stat().st_ino
        with mock.patch.object(account_store, 'kept_elsewhere', lambda config, app: own if app == 'sonarr' else None):
            self.assertEqual(self.run_once()[0], {})
        self.assertEqual({p.name for p in own.iterdir()}, {'config.xml', 'logs', 'sonarr.db'})
        self.assertEqual(own.stat().st_ino, inode)
        self.assertEqual(self.server.settings('sonarr'), {})  # nothing written on the apps drive
        self.assertFalse((own.parents[1] / app_restore.STAGING).exists())

    def test_the_files_go_to_the_account_the_apps_run_as_here(self):
        """The old server's apps ran as 1000; here they run as 1001. Root's files stay root's."""
        folder = self.server.root / 'staged'
        (folder / 'logs').mkdir(parents=True)
        for name in ('app.db', 'logs/root.txt'):
            (folder / name).write_text('x')
        real = Path.lstat
        given = {}

        def owned(path):
            values = list(real(path))
            values[4:6] = (0, 0) if path.name == 'root.txt' else (1000, 1000)
            return os.stat_result(values)

        with (
            mock.patch.object(Path, 'lstat', owned),
            mock.patch.object(
                app_restore.os, 'chown', lambda path, uid, gid, follow_symlinks: given.update({path.name: (uid, gid)})
            ),
        ):
            app_restore.handed_over(folder, 1001, 1002)
        self.assertEqual(given.pop('root.txt'), (0, 0))
        self.assertEqual(given, dict.fromkeys(('staged', 'logs', 'app.db'), (1001, 1002)))


class JournalTests(unittest.TestCase):
    def test_an_unreadable_record_is_as_none(self):
        with tempfile.TemporaryDirectory() as folder:
            server = RebuiltServer(folder)
            (server.data / steps.FILE).write_text('{"format": "neko-bring')
            journal = steps.Journal(server.config)
            self.assertIsNone(journal.answer)
            self.assertEqual(journal.unfinished(), [])


if __name__ == '__main__':
    unittest.main()
