"""Immich's database put back on a rebuilt server before Immich first starts
(immich_restore.py): only with its photos there, only over an empty database, all of it or
nothing, and finished by the next run wherever a run was cut off."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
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
import bring_back_summary  # noqa: E402
import immich_restore  # noqa: E402
import photo_restore  # noqa: E402
import postgres_copy  # noqa: E402
import recovery_tools  # noqa: E402
from fake_postgres import FakePostgres, PowerCut  # noqa: E402
from neko_common import photo_library  # noqa: E402
from rebuilt_server import LAST_NIGHT, RebuiltServer, failing_drive  # noqa: E402
from roomy import roomy_drive  # noqa: E402

VERSION = 'v3.4.3'
EMPTY_PATH, PUBLIC_PATH = recovery_tools.SEARCH_PATH_EMPTY + b'\n', recovery_tools.SEARCH_PATH_PUBLIC + b'\n'
# An album's description may hold the very same text: a row is never changed.
SQL = b'SET x;\n' + EMPTY_PATH + b'CREATE TABLE asset;\nCREATE TABLE album;\nCOPY album FROM stdin;\n' + EMPTY_PATH
SQL += b'\\.\n'
BASE = ['docker', 'compose', '-p', 'neko-immich']


class ImmichRestoreTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, name, stand_in in (
            (immich_restore.nextcloud_restore, 'downloaded', mock.Mock()),
            (postgres_copy, 'checked_run', mock.Mock()),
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
        self.postgres = FakePostgres()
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

    def on_a_failing_drive(self, *answers):
        """A run whose USB backup drive reads one photo and not the other."""
        self.new_server('-'.join(['failing', *filter(None, answers)]), photos=False)
        self.server.plugged_in = True
        for name in ('beach.jpg', 'cat.jpg'):
            photo = self.server.usb / 'upload/ana' / name
            photo.parent.mkdir(parents=True, exist_ok=True)
            photo.write_bytes(b'photo')
        with failing_drive({'cat.jpg'}, answers) as questions_asked:
            try:
                return self.run_once(), questions_asked
            finally:
                self.journal = steps.Journal(self.config)
                self.assertEqual(len(questions_asked), len(answers))
                self.assertIn("1 files on it can't be read", ' '.join(self.server.said))  # whatever is chosen
                self.assertEqual(self.asked.call_count, 0)

    def test_an_immich_is_brought_back_without_the_photos_nobody_can_read(self):
        outcome, asked = self.on_a_failing_drive('x', '2')
        self.assertEqual(outcome, (None, steps.BACK))
        self.assertTrue(asked[0]['first'])
        self.assert_back()
        self.assertEqual(self.journal.state(steps.PHOTOS), steps.BACK)
        self.assertEqual(self.journal.fact(bring_back.LOSSES), [steps.IMMICH])
        self.assertTrue((self.upload / 'upload/ana/beach.jpg').exists())
        names = self.server.data / photo_restore.LIST_FILE
        self.assertEqual(names.read_text(), 'upload/ana/cat.jpg\n')
        self.assertIn(str(names), asked[0]['hint'])
        self.journal.note(made=LAST_NIGHT)
        said = ' '.join(bring_back_summary.lines(self.config))
        self.assertIn('1 photo or video could not be brought back', said)

    def test_first_of_all_setup_stops_to_try_another_backup(self):
        for answer in ('1', ''):
            with self.assertRaises(bring_back.StoppedHere):
                self.on_a_failing_drive(answer)
            states = self.journal.state(steps.PHOTOS), self.journal.state(steps.IMMICH)
            self.assertEqual(states, (steps.PLACING, steps.WAITING))
            self.assertEqual(self.run_once(), (None, steps.BACK))  # the drive reads it now
            self.assertTrue((self.upload / 'upload/ana/cat.jpg').exists())
            self.assertIsNone(steps.Journal(self.config).fact(bring_back.LOSSES))

    def test_the_old_immich_can_be_left_out_as_before(self):
        outcome, _ = self.on_a_failing_drive('3')
        self.assertEqual(outcome, (None, steps.WITHOUT))
        self.assertEqual(self.postgres.calls, 0)

    def test_photos_wait_for_nothing_once_immich_starts(self):
        """The backup jobs wait as long as the photos do."""
        for state, end in (
            (steps.WITHOUT, steps.WITHOUT),
            (steps.HAS_DATA, steps.WITHOUT),
            (steps.BACK, steps.BACK),
            (steps.ASIDE, steps.PLACING),
        ):
            journal = steps.Journal(self.config)
            journal.set(steps.IMMICH, state)
            journal.set(steps.PHOTOS, steps.PLACING)
            self.assertEqual(self.run_once(), (None, state))
            self.assertEqual(steps.Journal(self.config).state(steps.PHOTOS), end)

    def test_a_library_that_is_only_partly_back_never_gets_its_albums(self):
        """The USB drive was unplugged half way: the next run waits for it again."""
        self.new_server('unplugged', photos=False)
        steps.Journal(self.config).set(steps.PHOTOS, steps.PLACING)
        self.photos_back()
        waiting, state = self.run_once()
        self.assertEqual((waiting['status'], state, self.postgres.calls), ('needs_setup', steps.WAITING, 0))
        self.assertTrue(immich_restore.waits_for_photos(self.config))

    def test_photos_a_nest_brought_back_are_enough_for_an_immich_that_is_replaced(self):
        self.new_server('replaced')
        journal = steps.Journal(self.config)
        journal.extend({steps.PHOTOS: steps.WAITING}, **{immich_restore.app_replace.REPLACING: [steps.IMMICH]})
        person = '11111111-2222-3333-4444-555555555555'
        (self.upload / 'upload' / person).mkdir()
        copy = self.server.immich_copy(SQL + person.encode())
        journal.note(**{immich_restore.COPY: {**journal.fact(immich_restore.COPY), 'name': copy.name}})
        self.assertEqual(self.run_once(), (None, steps.BACK))
        self.assertEqual(steps.Journal(self.config).unfinished(), [])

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
