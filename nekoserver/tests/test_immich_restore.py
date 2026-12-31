"""Immich's database put back on a rebuilt server before Immich first starts
(immich_restore.py): only with its photos there, only over an empty database, all of it or
nothing, and finished by the next run wherever a run was cut off."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import account_setup  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import immich_restore  # noqa: E402
import recovery_tools  # noqa: E402
from neko_common import photo_library  # noqa: E402
from rebuilt_server import RebuiltServer  # noqa: E402
from roomy import roomy_drive  # noqa: E402

VERSION = 'v3.4.3'
EMPTY_PATH, PUBLIC_PATH = recovery_tools.SEARCH_PATH_EMPTY + b'\n', recovery_tools.SEARCH_PATH_PUBLIC + b'\n'
# An album's description may hold the very same text: a row is never changed.
SQL = b'SET x;\n' + EMPTY_PATH + b'CREATE TABLE asset;\nCREATE TABLE album;\nCOPY album FROM stdin;\n' + EMPTY_PATH
SQL += b'\\.\n'
BASE = ['docker', 'compose', '-p', 'neko-immich']


class PowerCut(BaseException):
    """The computer stops: nothing in the code under test may catch it and go on."""


class Postgres:
    """Immich's database container: {database: how many tables}, and what psql does to them."""

    def __init__(self):
        self.databases = {'postgres': 0, 'immich': 0}
        self.loaded = b''
        self.calls = 0
        self.cut_at = None
        self.refuses_the_copy = False

    def __call__(self, argv, stdin=None, **kwargs):
        said = b''
        if 'psql' in argv:
            database = argv[argv.index('-d') + 1]
            commands = [argv[n + 1] for n, word in enumerate(argv) if word == '-c']
            try:
                said = '\n'.join(filter(None, (self.command(sql, database) for sql in commands))).encode()
                if not commands:
                    self.load(database, stdin.read())
            except ValueError as exc:
                return subprocess.CompletedProcess(argv, 3, b'', f'ERROR:  {exc}'.encode())
        self.calls += 1
        if self.calls == self.cut_at:
            raise PowerCut
        return subprocess.CompletedProcess(argv, 0, said, b'')

    def load(self, database, sql):
        if self.refuses_the_copy:
            raise ValueError('type "vector" does not exist')
        self.loaded = sql
        self.databases[database] = sql.count(b'CREATE TABLE')

    def command(self, sql, database):
        if sql.startswith('SELECT datname'):
            return '\n'.join(self.databases)
        if sql.startswith('SELECT count'):
            return str(self.databases[database])
        if made := re.fullmatch(r'CREATE DATABASE (\w+)', sql):
            self.databases[made[1]] = 0
        elif dropped := re.fullmatch(r'DROP DATABASE IF EXISTS (\w+)', sql):
            self.databases.pop(dropped[1], None)
        elif renamed := re.fullmatch(r'ALTER DATABASE (\w+) RENAME TO (\w+)', sql):
            if renamed[2] in self.databases:
                raise ValueError(f'database "{renamed[2]}" already exists')
            self.databases[renamed[2]] = self.databases.pop(renamed[1])
        else:
            raise AssertionError(sql)
        return ''


class ImmichRestoreTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, name, stand_in in (
            (immich_restore.nextcloud_restore, 'downloaded', mock.Mock()),
            (immich_restore, 'checked_run', mock.Mock()),
            (immich_restore.account_store, 'enabled', mock.Mock(return_value=True)),
            (immich_restore.account_store, 'mark_restored', mock.Mock()),
        ):
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.new_server()

    def new_server(self, name='server', photos=True):
        self.server = RebuiltServer(Path(self.folder.name) / name)
        self.server.with_photos()
        self.config = self.server.config
        self.upload = photo_library(self.config)
        (self.upload / 'upload').mkdir(parents=True)
        (self.upload / 'upload/.immich').write_text('')
        if photos:
            self.photos_back()
        self.server.immich_copy(SQL)
        self.postgres = Postgres()
        found = bring_back.found(self.config).immich
        parts = [steps.IMMICH] if photos else [steps.PHOTOS, steps.IMMICH]
        steps.Journal(self.config).begin(True, parts, **{immich_restore.COPY: immich_restore.to_load(found)})

    def photos_back(self):
        (self.upload / 'upload/beach.jpg').write_bytes(b'photo')

    def run_once(self, installed=VERSION, interactive=True, answer=None):
        """The photos step's part: (what it returns, the state in the journal afterwards)."""
        real = immich_restore.load
        with (
            self.server.in_place(),
            mock.patch.object(immich_restore.guided_setup, 'interactive', return_value=interactive),
            mock.patch.object(immich_restore, 'load', lambda *args: real(*args, run=self.postgres)),
            mock.patch.object(immich_restore.questions, 'yes_no', return_value=answer) as self.asked,
        ):
            waiting = immich_restore.before_first_start(self.server.ctx, BASE, self.upload, installed)
        return waiting, steps.Journal(self.config).state(steps.IMMICH)

    def assert_back(self):
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'immich': 2})
        self.assertFalse((self.server.data / immich_restore.app_restore.STAGING).exists())

    def test_the_copy_takes_the_place_of_the_empty_database(self):
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assert_back()
        # The one line Immich needs changed is changed, once, and nothing else.
        self.assertEqual(self.postgres.loaded, SQL.replace(EMPTY_PATH, PUBLIC_PATH, 1))
        immich_restore.account_store.mark_restored.assert_called_with(self.config, 'immich')

    def test_cut_off_after_any_command_the_next_run_finishes(self):
        for cut in range(1, 100):
            self.new_server(f'cut-{cut}')
            self.postgres.cut_at = cut
            with contextlib.suppress(PowerCut):
                self.run_once()
            whole = self.postgres.calls < cut
            self.assertEqual(self.run_once(), (None, steps.BACK), cut)
            self.assert_back()
            if whole:
                break
        self.assertGreater(cut, 8)

    def test_a_database_that_was_used_is_never_replaced(self):
        self.postgres.databases['immich'] = 5
        self.assertEqual(self.run_once(), (None, steps.HAS_DATA))
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'immich': 5})

    def test_without_a_backup_of_its_photos_immich_waits_and_nothing_is_loaded(self):
        self.new_server('no-photos', photos=False)
        waiting, state = self.run_once()
        self.assertEqual((waiting['status'], state), ('needs_setup', steps.WAITING))
        self.assertIn('Connect your USB backup drive', waiting['reason'])
        self.assertFalse(self.asked.called)
        self.assertEqual(self.postgres.calls, 0)
        self.assertTrue(account_setup.immich_waits_for_its_photos(self.config))
        self.assertEqual(account_setup.photos_first(self.config), immich_restore.PHOTOS_FIRST)
        self.photos_back()  # by hand
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assertFalse(immich_restore.waits_for_photos(self.config))

    def test_its_photos_are_brought_back_first_and_then_its_albums(self):
        self.new_server('usb-photos', photos=False)
        self.server.plugged_in = True
        photo = self.server.usb / 'upload/ana/beach.jpg'
        photo.parent.mkdir(parents=True)
        photo.write_bytes(b'photo')
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assertEqual((self.upload / 'upload/ana/beach.jpg').read_bytes(), b'photo')
        self.assertEqual(steps.Journal(self.config).state(steps.PHOTOS), steps.BACK)
        self.assert_back()

    def test_a_library_that_is_only_partly_back_never_gets_its_albums(self):
        """The USB drive was unplugged half way: the next run waits for it again."""
        self.new_server('unplugged', photos=False)
        steps.Journal(self.config).set(steps.PHOTOS, steps.PLACING)
        self.photos_back()
        waiting, state = self.run_once()
        self.assertEqual((waiting['status'], state, self.postgres.calls), ('needs_setup', steps.WAITING, 0))
        self.assertTrue(immich_restore.waits_for_photos(self.config))

    def test_a_later_run_offers_to_start_without_the_photos(self):
        self.new_server('never', photos=False)
        self.run_once()
        self.assertEqual(self.run_once(answer=False)[1], steps.WAITING)
        self.assertEqual(self.run_once(answer=True), (None, steps.WITHOUT))

    def test_nothing_is_restored_with_nobody_there(self):
        waiting, state = self.run_once(interactive=False)
        self.assertEqual((waiting['status'], state, self.postgres.calls), ('needs_setup', steps.WAITING, 0))

    def test_a_copy_that_does_not_load_changes_nothing_and_can_be_tried_again(self):
        self.postgres.refuses_the_copy = True
        with self.assertRaisesRegex(RuntimeError, 'nothing starts empty'):
            self.run_once(answer=False)
        self.assertIn('type "vector" does not exist', ' '.join(self.server.said))
        self.assertEqual(self.postgres.databases['immich'], 0)
        self.postgres.refuses_the_copy = False
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assert_back()

    def test_going_on_without_it_is_remembered(self):
        self.postgres.refuses_the_copy = True
        self.assertEqual(self.run_once(answer=True), (None, steps.WITHOUT))
        self.run_once()
        self.assertFalse(self.asked.called)

    def test_a_copy_of_another_version_or_a_changed_one_is_not_loaded(self):
        self.assertEqual(self.run_once(installed='v3.5.0', answer=True)[1], steps.WITHOUT)
        self.assertIn(VERSION, steps.Journal(self.config).why(steps.IMMICH))
        self.new_server('changed')
        self.server.immich_copy(SQL).write_bytes(SQL + b'more')
        self.assertEqual(self.run_once(answer=True)[1], steps.WITHOUT)
        self.assertIn('checksum', steps.Journal(self.config).why(steps.IMMICH))
        self.assertEqual(self.postgres.databases['immich'], 0)

    def test_the_copy_on_the_usb_drive_is_read_from_there(self):
        self.new_server('usb')
        for path in (self.server.media / 'backups/immich-database').iterdir():
            path.unlink()
        self.server.immich_copy(SQL, folder=self.server.usb / 'immich-database')
        self.server.plugged_in = True
        with self.server.in_place():
            copy = bring_back.found(self.config).immich
        self.assertTrue(copy.on_usb)
        steps.Journal(self.config).note(**{immich_restore.COPY: immich_restore.to_load(copy)})
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assert_back()


if __name__ == '__main__':
    unittest.main()
