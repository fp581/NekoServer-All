"""A drive move goes on with an earlier copy on the new drive only when it can prove the copy
is its own and nothing else is there.

The move refuses a new drive that is not empty, except for its own earlier copy (a move that
stopped, say because a backup was at work, can go on with what it copied). Here a stopped move
is followed by the owner putting files on the new drive, as they may once told the old drive is
unchanged, and then by the same move started again: the owner's files must stay, whatever step
the first move stopped at. Real rsync on temporary folders; mounting is faked."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
from tests import foreign_files  # noqa: E402

OLD = {'uuid': 'OLD-UUID-1', 'fstype': 'ext4'}
NEW = {'uuid': 'NEW-UUID-1', 'fstype': 'ext4'}


@unittest.skipUnless(shutil.which('rsync'), 'rsync is not installed')
class OwnCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.journal = self.dir / 'etc/migrate.json'
        self.said = []
        real_run = migrate.run

        def run(argv, timeout=None, check=True, capture=True, errors=False):
            if argv[0] in ('mount', 'umount'):
                self.mounted = argv[0] == 'mount'
                return subprocess.CompletedProcess(argv, 0, '', '')
            return real_run(argv, timeout, check, capture, errors)

        def mount_staging(uuid, fstype, staging=None):
            self.mounted = True
            return self.new

        for name, value in (
            ('run', run),
            ('mount_staging', mount_staging),
            ('mounted_identity', lambda folder: (NEW['uuid'], 'ext4', '') if self.at_staging(folder) else None),
            ('same_drives', lambda *args: None),
            ('drive_not_back', lambda saved: None),
            ('start_again', lambda stopped, out=print: []),
            ('stop_writers', lambda journal=None, **kwargs: migrate.record(journal, phase='stopped', stopped=[])),
        ):
            patch = mock.patch.object(migrate, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def at_staging(self, folder):
        return self.mounted and Path(folder) == self.new

    def scene(self):
        """A fresh world: the old drive with the library, an empty new drive, no record."""
        for name in ('old', 'new', 'etc', 'outside'):
            shutil.rmtree(self.dir / name, ignore_errors=True)
            (self.dir / name).mkdir()
        self.old, self.new, self.mounted = self.dir / 'old', self.dir / 'new', False
        (self.old / 'films').mkdir()
        (self.old / 'films/movie.mkv').write_text('the library')
        (self.old / 'notes.txt').write_text('notes')
        sentinel = foreign_files.Sentinel(self, self.dir / 'outside')
        sentinel.plant([self.old])  # the old drive is only ever read
        self.old_tree = foreign_files.tree_hash(self.old)
        return sentinel

    def attempt(self):
        """move_held's copy and its stop: 0 when the copy is done, else stopped_safely's code."""
        migrate.record(self.journal, phase='checking', drive='media_hdd', mount=str(self.old), old=OLD, new=NEW)
        try:
            migrate.copy_to_new(
                self.journal, 'media_hdd', OLD, NEW, (self.old, self.new, 'the new HDD'), self.said.append
            )
        except (RuntimeError, OSError) as exc:
            return migrate.stopped_safely(exc, 'media drive', self.journal, self.new, self.said.append)
        return 0

    def power_back(self):
        """The computer starts again (nothing mounted at the staging folder), then resume."""
        self.mounted = False
        migrate.resume_held(None, self.said.append, self.journal, self.new, None)

    def owner_uses_the_new_drive(self, sentinel):
        sentinel.plant([self.new], colliding=['films'])

    def steps(self):
        return foreign_files.Steps(
            (migrate, 'copy'), (migrate, 'stop_writers'), (migrate, 'differences'), (migrate, 'same_drives')
        )

    def test_the_owners_files_put_on_the_new_drive_after_a_stopped_move_survive_the_move_started_again(self):
        def retry():
            code = self.attempt()
            foreign_files.assert_unchanged_when_said(
                self, self.said[-1], self.old_tree, foreign_files.tree_hash(self.old)
            )
            self.assertEqual(code, 1)
            self.assertIn('is not empty', self.said[-1])

        foreign_files.every_step(
            self, self.steps(), self.scene, self.attempt, retry, self.power_back, self.owner_uses_the_new_drive
        )

    def test_a_move_stopped_at_any_step_goes_on_with_its_own_copy_when_nothing_was_added(self):
        def retry():
            self.assertEqual(self.attempt(), 0, self.said[-1:])
            self.assertEqual(migrate.differences(self.old, self.new), [])

        foreign_files.every_step(self, self.steps(), self.scene, self.attempt, retry, modes=('failure',))

    def test_a_copy_cut_off_by_the_power_is_not_taken_for_the_moves_own_and_the_refusal_says_what_to_do(self):
        self.scene()
        with self.steps().failing_at(4, foreign_files.PowerCut()), self.assertRaises(foreign_files.PowerCut):
            self.attempt()
        self.power_back()
        self.assertEqual(self.attempt(), 1)
        said = self.said[-1]
        self.assertIn('the new HDD is not empty. It holds films, notes.txt, owner-', said)
        self.assertIn('Nothing on the drive was changed', said)
        self.assertIn('empty it', said)
        # The note proves a copy of this same move was cut off: the refusal says what that leaves.
        self.assertIn('stopped half way', said)
        self.assertIn(f'sudo ls {self.old}', said)
        self.assertTrue((self.new / 'films/movie.mkv').exists())

    def test_a_stopped_move_of_one_drive_keeps_its_note_while_another_drive_is_moved(self):
        self.scene()
        ssd = migrate.copy_note(self.journal, 'data_ssd')
        ssd.write_text(json.dumps({'drive': 'data_ssd', 'old': 'ssd-1', 'new': 'X-1', 'contents': 'abc'}))
        self.assertEqual(self.attempt(), 0)  # the media drive's move
        self.assertEqual(json.loads(ssd.read_text())['drive'], 'data_ssd')
        self.assertEqual(json.loads(migrate.copy_note(self.journal, 'media_hdd').read_text())['drive'], 'media_hdd')


if __name__ == '__main__':
    unittest.main()
