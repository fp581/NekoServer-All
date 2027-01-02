"""A rebuilt server installs the Immich version its newest database copy was made with: a
copy goes back only into that version, and nobody has to edit a settings file for it."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bring_back_journal  # noqa: E402
import immich_copies  # noqa: E402
from modules import capacity, photos  # noqa: E402

OLDER, NEWER, FUTURE = '20261213T020000Z', '20261220T020000Z', '29991220T020000Z'
LATEST = 'v3.9.9'  # what GitHub names as the newest release


class CopiesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        self.media, self.usb = self.top / 'media/backups/immich-database', self.top / 'usb/immich-database'
        self.config = {
            'data_mount': str(self.top / 'ssd'),
            'media_mount': str(self.top / 'media'),
            'photos': {'external_backup_uuid': 'usb-1234'},
        }
        self.said = []
        self.plugged_in = None  # the USB drive's folder, when it can be opened
        for target, name, value in (
            (capacity, 'look_on_usb', lambda uuid, fstype, look: self.plugged_in and look(self.plugged_in)),
            (photos, 'resolve_immich_version', lambda wanted, log: LATEST if wanted == 'auto' else wanted),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def copy(self, folder, stamp, version, **note):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'immich-{stamp}.sql'
        path.write_text(stamp)
        made = {'format': 'neko-immich-dump-v1', 'immich_version': version}
        sha256 = hashlib.sha256(stamp.encode()).hexdigest()
        path.with_name(path.name + '.json').write_text(json.dumps({**made, 'sha256': sha256, **note}))
        return path

    def installed(self, wanted='auto'):
        """The version setup installs, with no Immich there yet."""
        ctx = SimpleNamespace(config=self.config, log=self.said.append)
        return photos.immich_release(ctx, self.top / '.env', wanted, (self.top, self.top))

    def test_the_newest_copy_on_the_media_drive_names_the_version(self):
        self.copy(self.media, OLDER, 'v3.1.0')
        self.copy(self.media, NEWER, 'v3.4.3')
        self.assertEqual(self.installed(), 'v3.4.3')
        self.assertIn('setup installs v3.4.3, the version that made your newest Immich database copy', self.said[0])
        self.assertIn('2026-12-20', self.said[0])
        self.assertIn('To choose another version, set "immich_version"', self.said[0])

    def test_with_new_drives_the_usb_backup_drive_names_it(self):
        self.copy(self.usb, NEWER, 'v3.4.3')
        self.assertEqual(self.installed(), LATEST)  # not plugged in
        self.plugged_in = self.usb.parent
        self.assertEqual(self.installed(), 'v3.4.3')

    def test_a_version_the_person_set_wins(self):
        self.copy(self.media, NEWER, 'v3.4.3')
        self.assertEqual(self.installed('v3.2.0'), 'v3.2.0')
        self.assertFalse([line for line in self.said if 'database copy' in line])
        settings = json.loads((ROOT / 'config.json').read_text())
        self.assertEqual(settings['photos']['immich_version'], 'auto')  # so any other value is the person's

    def test_a_copy_that_cannot_be_trusted_is_passed_over(self):
        self.copy(self.media, OLDER, 'v3.1.0')
        for bad in (
            {'sha256': 'changed'},
            {'format': 'other'},
            {'immich_version': 'latest'},
            {'immich_version': 'v4.0.0'},
        ):
            with self.subTest(bad=bad):
                self.copy(self.media, NEWER, 'v3.4.3', **bad)
                self.assertEqual(self.installed(), 'v3.1.0')
        self.copy(self.media, FUTURE, 'v3.4.3')
        self.assertEqual(self.installed(), 'v3.1.0')

    def test_without_a_note_or_a_readable_drive_it_is_as_before(self):
        self.assertEqual(self.installed(), LATEST)
        self.copy(self.media, NEWER, 'v3.4.3').with_name(f'immich-{NEWER}.sql.json').unlink()
        self.assertEqual(self.installed(), LATEST)
        with mock.patch.object(immich_copies, 'newest_in', side_effect=OSError('unplugged')):
            self.assertEqual(self.installed(), LATEST)

    def test_the_names_are_the_ones_the_backup_writes(self):
        backup = (ROOT / 'runtime/src/backup.rs').read_text()
        self.assertIn(f'"format":"{immich_copies.NOTE_FORMAT}"', backup)
        self.assertIn(f'media.join("backups/{immich_copies.FOLDER}")', backup)


class EarlierImmichLeftTests(unittest.TestCase):
    """The Family Nest answered only after setup had made a new, empty Immich: the photo files
    came back beside it, and setup says why Immich shows none of them, and what to do."""

    OLD, NEW = '2026-03-01 10:00:00.5+00', '2026-12-28 12:30:00+02'  # when each Immich was set up
    OLD_DRIVE, NEW_DRIVE = 'a' * 32, 'b' * 32

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        self.config = {'data_mount': str(self.top / 'data'), 'media_mount': str(self.top / 'media')}
        self.folder = self.top / 'media/backups/immich-database'
        self.folder.mkdir(parents=True)
        self.said = []

    def copy(self, stamp, since, origin):
        path = self.folder / f'immich-{stamp}.sql'
        rows = f'0b1e\t2026-12-29 09:00:00+00\tv3.4.3\n0a7c\t{since}\tv3.1.0\n' if since else ''
        path.write_text(
            'COPY public.asset (id, "createdAt") FROM stdin;\n0c2d\t2001-01-01 00:00:00+00\n\\.\n'
            f'COPY public.version_history (id, "createdAt", version) FROM stdin;\n{rows}\\.\n'
            'COPY public.zzz (id, "createdAt") FROM stdin;\n0c2d\t2001-01-01 00:00:00+00\n\\.\n'
        )
        note = {'format': immich_copies.NOTE_FORMAT, 'immich_version': 'v3.4.3', 'origin': origin}
        path.with_name(path.name + '.json').write_text(json.dumps(note))
        return path

    def drive_noted(self):
        """The first backup on the new apps drive has written the drive's id."""
        record = self.top / 'data' / immich_copies.backup_origin.APPS_RECORD
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({'format': 'neko-origin-v1', 'id': self.NEW_DRIVE, 'since': 0}))

    def left(self, running, code=0):
        answer = subprocess.CompletedProcess([], code, f'{running}\n', '')
        self.said.clear()
        immich_copies.earlier_left(self.config, ['compose'], '/photos', self.said.append, lambda *a, **kw: answer)
        return self.said

    def test_the_newest_copy_of_the_earlier_immich_is_named(self):
        self.copy(OLDER, self.OLD, self.OLD_DRIVE)
        newest = self.copy(NEWER, self.OLD, self.OLD_DRIVE)
        for _ in ('before the first backup on the new drive', 'after it'):
            (said,) = self.left(self.NEW)
            self.assertIn(f'with this copy: {newest} .', said)
            self.assertIn('does not show your earlier photos, albums and people yet', said)
            self.assertIn('from 2026-12-20, made by Immich v3.4.3', said)
            self.assertIn('are in /photos', said)
            if not (self.top / 'data').exists():
                self.drive_noted()
                self.copy('20261229T013000Z', self.NEW, self.NEW_DRIVE)
        self.assertIn('### Rebuild Immich from the USB drive', (ROOT / 'RECOVERY.md').read_text())
        # Loaded by hand: the running Immich is the earlier one now.
        self.assertEqual(self.left(self.OLD), [])

    def test_it_says_what_setup_does_about_it_and_nothing_while_it_comes_back(self):
        self.copy(NEWER, self.OLD, self.OLD_DRIVE)
        journal = bring_back_journal.Journal(self.config)
        self.assertIn(bring_back_journal.ASKS_ABOUT_IT, *self.left(self.NEW))
        journal.begin(False)
        journal.note(**{bring_back_journal.REPLACE_ASKED: True})
        self.assertIn(bring_back_journal.ASKED_ALREADY, *self.left(self.NEW))
        for coming in (bring_back_journal.ASIDE, bring_back_journal.WAITING):
            journal.set(bring_back_journal.IMMICH, coming)
            self.assertEqual(self.left(self.NEW), [])

    def test_nothing_is_said_when_it_cannot_be_told_or_was_let_go(self):
        immich_copies.earlier_left(self.config, ['compose'], '/photos', self.said.append, self.fail)  # no copies
        self.assertEqual(self.said, [])
        self.drive_noted()
        self.copy(NEWER, None, self.OLD_DRIVE)
        self.assertEqual(self.left(self.NEW), [])
        self.copy(OLDER, self.OLD, self.OLD_DRIVE)
        self.assertEqual(self.left('no time'), [])
        self.assertEqual(self.left(self.NEW, code=1), [])
        self.assertEqual(len(self.left(self.NEW)), 1)
        immich_copies.backup_origin.let_go(self.config, {'immich': {self.OLD_DRIVE}})
        self.assertEqual(self.left(self.NEW), [])


if __name__ == '__main__':
    unittest.main()
