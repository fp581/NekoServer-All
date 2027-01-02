"""Setup puts a rebuilt server's photos back into Immich's library (photo_restore.py): the files
of the last backup, checked, from whichever backup has a good copy, never over a photo that is
there, and finished by the next run wherever a run was cut off."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import errno
import gzip
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_postgres import PowerCut  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import files_restore  # noqa: E402
import immich_restore  # noqa: E402
import neko_common  # noqa: E402
import photo_restore  # noqa: E402
import saved_files  # noqa: E402
from rebuilt_server import RebuiltServer, StoppingDrive, digest, unreadable  # noqa: E402
from roomy import roomy_drive  # noqa: E402

STAMP = '20261220T020000Z'
CHANGED = 1_600_000_000_000_000_000
PHOTOS = {
    'upload/ana/ab/beach.jpg': b'beach',
    'upload/ana/cd/party.mp4': b'party' * 50,
    'library/ben/2024/cat.jpg': b'cat',
}


class PhotoRestoreTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.new_server()

    def new_server(self, name='server'):
        self.server = RebuiltServer(Path(self.folder.name) / name)
        self.server.with_photos()
        self.config = self.server.config
        self.library = neko_common.photo_library(self.config)
        self.archive = photo_restore.media_copy(self.config)
        self.names = self.server.data / photo_restore.LIST_FILE

    def backup(self, root, files, listed=None):
        """A photo backup at `root`: its saved copies, their checksums, and the list of the files
        there were at the last backup (`listed`: {path: (saved copy's name, content)})."""
        for path, body in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(body)
        rows = {path: {'sha256': digest(body), 'mtime_ns': CHANGED} for path, body in files.items()}
        (root / neko_common.LEDGER_NAME).write_text(json.dumps({'format': 'neko-ledger-v1', 'entries': rows}))
        listed = listed or {path: (path.rsplit('/', 1)[1], body) for path, body in files.items()}
        entries = {path: {'copy': copy, 'sha256': digest(body)} for path, (copy, body) in listed.items()}
        folder = root / saved_files.INVENTORY_DIR
        folder.mkdir()
        with gzip.open(folder / f'{STAMP}.json.gz', 'wt') as out:
            json.dump({'format': 'neko-inventory-v2', 'files': entries}, out)

    def restore(self, until=float('inf')):
        with self.server.in_place():
            photo_restore.restore(
                self.config,
                self.server.said.append,
                lambda look: bring_back.on_usb(self.config, look),
                until,
                steps.Journal(self.config),
            )

    def restored(self):
        return {str(p.relative_to(self.library)): p.read_bytes() for p in self.library.rglob('*') if p.is_file()}

    def test_the_photos_of_the_media_drives_copy_come_back_in_their_places(self):
        self.backup(self.archive, PHOTOS)
        self.restore()
        self.assertEqual(self.restored(), PHOTOS)
        photo = self.library / 'library/ben/2024/cat.jpg'
        self.assertEqual((photo.stat().st_mode & 0o777, photo.stat().st_mtime_ns), (0o600, CHANGED))
        self.assertIn('your photos and videos are back (3 files)', self.server.said[-1])
        self.assertFalse(self.names.exists())

    def test_the_usb_drive_alone_brings_them_back(self):
        self.backup(self.server.usb, PHOTOS)
        with self.server.in_place():
            self.assertEqual(photo_restore.sources(self.config, lambda look: bring_back.on_usb(self.config, look)), [])
        self.server.plugged_in = True
        self.restore()
        self.assertEqual(self.restored(), PHOTOS)

    def test_only_the_files_of_the_last_backup_each_as_it_was_then(self):
        """A deleted photo stays deleted, and an edited one comes back in its newest version."""
        edited = 'upload/ana/ab/beach.neko-20261213T020000Z.jpg'
        saved = {**PHOTOS, 'upload/ana/ab/deleted.jpg': b'gone', edited: b'beach, edited'}
        listed = {path: (path.rsplit('/', 1)[1], body) for path, body in PHOTOS.items()}
        listed['upload/ana/ab/beach.jpg'] = (edited.rsplit('/', 1)[1], b'beach, edited')
        self.backup(self.archive, saved, listed)
        self.restore()
        self.assertEqual(self.restored(), {**PHOTOS, 'upload/ana/ab/beach.jpg': b'beach, edited'})

    def test_a_backup_without_a_list_gives_everything_it_saved(self):
        self.backup(self.archive, PHOTOS)
        next((self.archive / saved_files.INVENTORY_DIR).iterdir()).write_bytes(b'cut off')
        self.restore()
        self.assertEqual(self.restored(), PHOTOS)

    def test_with_backups_made_here_since_the_old_servers_list_is_the_one(self):
        """The old Immich takes the place of one that was used here: the newest list names only
        the new one's photos. Without that, a newer list than the database copy still counts."""
        self.backup(self.archive, PHOTOS)
        newer = self.archive / saved_files.INVENTORY_DIR / '20270103T020000Z.json.gz'
        only = {'upload/new/photo.jpg': {'copy': 'photo.jpg', 'sha256': digest(b'new')}}
        with gzip.open(newer, 'wt') as out:
            json.dump({'format': 'neko-inventory-v2', 'files': only}, out)
        sources = [(name, self.archive / name) for name in saved_files.ORIGINALS]
        made = saved_files.list_time(self.archive / f'{STAMP}.json.gz')
        journal = steps.Journal(self.config)
        journal.begin(True)
        until = files_restore.last_list(journal, made)
        found, _, _ = files_restore.files_at_last_backup(self.archive, sources, until)
        self.assertEqual({str(path) for _, path, _ in found}, set(PHOTOS))
        self.assertEqual(files_restore.files_at_last_backup(self.archive, sources, float('inf'))[1], list(only))

    def test_a_list_this_server_made_of_a_half_restored_library_is_never_the_one(self):
        """The restore was cut off, and a job then listed the files that were back by that time."""
        self.backup(self.archive, PHOTOS)
        journal = steps.Journal(self.config)
        journal.begin(True, [steps.PHOTOS, steps.IMMICH])
        journal.set(steps.PHOTOS, steps.PLACING)
        back = 'library/ben/2024/cat.jpg'
        (self.library / back).parent.mkdir(parents=True)
        (self.library / back).write_bytes(PHOTOS[back])
        later = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(time.time() + 60))
        with gzip.open(self.archive / saved_files.INVENTORY_DIR / f'{later}.json.gz', 'wt') as out:
            entry = {'copy': 'cat.jpg', 'sha256': digest(PHOTOS[back])}
            json.dump({'format': 'neko-inventory-v2', 'files': {back: entry}}, out)
        with self.server.in_place():
            self.assertTrue(immich_restore.photos_back(self.server.ctx, journal, self.library))
        self.assertEqual(self.restored(), PHOTOS)

    def test_a_damaged_list_of_checksums_does_not_keep_the_photos_away(self):
        self.backup(self.archive, PHOTOS)
        (self.archive / neko_common.LEDGER_NAME).write_text('cut off')
        self.restore()
        self.assertEqual(self.restored(), PHOTOS)

    def test_a_photo_that_is_there_is_never_written_over(self):
        self.backup(self.archive, PHOTOS)
        kept = self.library / 'library/ben/2024/cat.jpg'
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b'newer cat')
        self.restore()
        self.assertEqual(self.restored(), {**PHOTOS, 'library/ben/2024/cat.jpg': b'newer cat'})

    def test_what_one_backup_lost_comes_from_the_other(self):
        self.backup(self.archive, PHOTOS)
        self.backup(self.server.usb, PHOTOS)
        (self.archive / 'upload/ana/ab/beach.jpg').write_bytes(b'bleach')  # damaged
        (self.archive / 'library/ben/2024/cat.jpg').unlink()  # missing
        self.server.plugged_in = True
        self.restore()
        self.assertEqual(self.restored(), PHOTOS)

    def test_a_photo_no_backup_has_is_named_and_a_damaged_one_never_restored(self):
        self.backup(self.archive, PHOTOS)
        (self.archive / 'upload/ana/ab/beach.jpg').write_bytes(b'bleach')
        self.restore()
        self.assertNotIn('upload/ana/ab/beach.jpg', self.restored())
        self.assertEqual(
            (files_restore.names_in(self.config, photo_restore.LIST_FILE), self.names.read_text()),
            (1, 'upload/ana/ab/beach.jpg\n'),
        )
        self.assertIn('1 photo or video could not be brought back', self.server.said[-1])

    def test_a_list_of_names_that_leads_elsewhere_is_not_read(self):
        other = self.server.root / 'other'
        other.mkdir()
        (other / self.names.name).write_text('a\nb\n')
        self.names.parent.symlink_to(other)
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), 0)
        self.names.parent.unlink()
        self.names.parent.mkdir()
        self.names.symlink_to(other / self.names.name)
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), 0)
        self.assertEqual(files_restore.names_in(self.config, '../other/' + self.names.name), 0)

    def test_cut_off_at_any_file_the_next_run_goes_on_without_copying_twice(self):
        for point in ('utime', 'link', 'unlink'):
            for cut in range(1, 2 * len(PHOTOS) + 1 if point == 'unlink' else len(PHOTOS) + 1):
                self.new_server(f'{point}-{cut}')
                self.backup(self.archive, PHOTOS)
                self.cut_off(point, cut)
                whole = set(self.restored()) & set(PHOTOS)
                with mock.patch.object(files_restore, 'put', side_effect=files_restore.put) as put:
                    self.restore()
                self.assertEqual(self.restored(), PHOTOS, (point, cut))
                self.assertEqual({str(call.args[2]) for call in put.call_args_list}, set(PHOTOS) - whole)

    def bad_spots(self, *names):
        """Reading these saved copies fails, as on a drive with a bad spot."""
        real = Path.open

        def opened(path, *args, **kwargs):
            raw = real(path, *args, **kwargs)
            if path.name in names and str(path).startswith(str(self.server.media)):
                raw = mock.MagicMock(wraps=raw)
                raw.__enter__.return_value = raw
                raw.read.side_effect = OSError(errno.EIO, 'Input/output error')
            return raw

        return mock.patch.object(Path, 'open', opened)

    def test_a_file_the_drive_cannot_read_costs_that_file_only(self):
        self.backup(self.archive, PHOTOS)
        with self.bad_spots('beach.jpg'):
            self.restore()
        self.assertEqual(set(self.restored()), set(PHOTOS) - {'upload/ana/ab/beach.jpg'})
        self.assertEqual(self.names.read_text(), 'upload/ana/ab/beach.jpg\n')

    def test_a_write_error_still_stops_the_restore(self):
        self.backup(self.archive, PHOTOS)
        failing = mock.patch.object(files_restore, 'copy_checked_into', side_effect=OSError(errno.EIO, 'write'))
        with failing, self.assertRaises(OSError):
            self.restore()

    def try_with(self, *bad, late=0):
        """What a try says that it stopped for ('' when it did not), the drive stopping at each `bad`."""
        with StoppingDrive(self.archive, *bad, late=late).connected():
            try:
                self.restore()
            except RuntimeError as exc:
                return str(exc)
        return ''

    def lost(self, photos):
        return sorted(path[-6:] for path in set(photos) - set(self.restored()))

    def test_a_drive_that_stops_at_the_same_file_again_costs_that_file_only(self):
        photos = self.many(self.archive)
        self.assertEqual(self.try_with('03.jpg'), files_restore.DRIVE_GONE)
        self.assertEqual(len(self.restored()), 3)
        self.assertEqual(self.try_with('03.jpg'), '')  # read last, after all the others
        self.assertEqual(self.lost(photos), ['03.jpg'])
        self.assertEqual(self.names.read_text(), 'upload/ana/03.jpg\n')
        self.assertEqual(self.try_with('03.jpg'), '')  # left alone: the drive stays for what comes next

    def test_the_file_it_stopped_for_is_the_one_even_when_it_stops_a_little_later(self):
        photos = self.many(self.archive)
        for _ in range(5):
            if not self.try_with('03.jpg', late=1):
                break
        self.assertEqual(self.lost(photos), ['03.jpg'])

    def test_a_damaged_list_of_checksums_changes_nothing_about_that(self):
        """No saved copy is read only to find out which it is."""
        photos = self.many(self.archive)
        (self.archive / neko_common.LEDGER_NAME).write_text('cut off')
        self.assertEqual(self.try_with('03.jpg'), files_restore.DRIVE_GONE)
        self.assertEqual(self.try_with('03.jpg'), '')
        self.assertEqual(self.lost(photos), ['03.jpg'])

    def test_a_drive_that_stops_at_several_files_offers_the_choices_and_comes_to_an_end(self):
        photos = self.many(self.archive)
        said = [self.try_with('03.jpg', '07.jpg') for _ in range(4)]
        gone, drops = files_restore.DRIVE_GONE, files_restore.DRIVE_DROPS
        self.assertEqual(said, [gone, gone, drops, ''])
        self.assertEqual(self.lost(photos), ['03.jpg', '07.jpg'])

    def test_another_drive_is_asked_for_the_files_left_alone(self):
        photos = self.many(self.archive)
        for _ in range(2):
            self.try_with('03.jpg')
        self.server.drive = 'SERIAL-2'
        self.restore()
        self.assertEqual(self.restored(), photos)

    def test_a_drive_that_gives_nothing_at_all_offers_the_choices_at_once(self):
        photos = self.many(self.archive)
        said = self.try_with(*[path[-6:] for path in photos])
        self.assertEqual(said, files_restore.DRIVE_FAILED)
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), len(photos))

    def many(self, root, count=40):
        photos = {f'upload/ana/{number:02}.jpg': b'photo %d' % number for number in range(count)}
        self.backup(root, photos)
        return photos

    def test_files_in_a_folder_that_cannot_be_looked_at_are_unreadable_and_not_missing(self):
        photos = self.many(self.archive, 40)
        other = 'library/ben/cat.jpg'
        shutil.rmtree(self.archive / saved_files.INVENTORY_DIR)
        self.backup(self.archive, {**photos, other: b'cat'})
        with unreadable(self.archive / 'upload/ana'), self.assertRaises(files_restore.DriveFailing) as failing:
            self.restore()
        self.assertIn('failing', str(failing.exception))
        self.assertEqual(self.restored(), {other: b'cat'})
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), 40)

    def test_without_a_list_a_folder_that_cannot_be_read_is_never_called_whole(self):
        for place in ('upload/ana', 'upload', ''):  # '': the whole drive
            self.new_server(f'unlisted-{len(place)}')
            self.backup(self.archive, PHOTOS)
            lists = self.archive / saved_files.INVENTORY_DIR
            with unreadable(lists, self.archive / place), self.assertRaises(files_restore.DriveFailing) as failing:
                self.restore()
            self.assertEqual(str(failing.exception), files_restore.DRIVE_UNLISTED)
            self.assertNotIn('are back (', ' '.join(self.server.said))

    def test_a_newest_list_that_cannot_be_read_never_makes_an_older_one_do(self):
        """The photos since the older list would be missing without a word."""
        self.backup(self.archive, PHOTOS)
        older = self.archive / saved_files.INVENTORY_DIR / '20261213T020000Z.json.gz'
        only = {'library/ben/2024/cat.jpg': {'copy': 'cat.jpg', 'sha256': digest(b'cat')}}
        with gzip.open(older, 'wt') as out:
            json.dump({'format': 'neko-inventory-v2', 'files': only}, out)
        with mock.patch.object(saved_files.gzip, 'open', side_effect=self.newest_list_fails(gzip.open)):
            self.restore()
        self.assertEqual(self.restored(), PHOTOS)

    def newest_list_fails(self, real):
        def opened(path, *args, **kwargs):
            if STAMP in str(path):
                raise OSError(errno.EIO, 'Input/output error')
            return real(path, *args, **kwargs)

        return opened

    def test_a_drive_that_went_while_it_was_listed_is_not_taken_for_a_whole_copy(self):
        self.backup(self.archive, PHOTOS)
        with mock.patch.object(files_restore, 'files_at_last_backup', return_value=([], [], [])):
            with mock.patch.object(files_restore.Source, 'there', return_value=False):
                with self.assertRaisesRegex(RuntimeError, 'connected'):
                    self.restore()

    def test_a_bad_spot_over_many_neighbours_costs_only_those(self):
        photos = self.many(self.archive)
        bad = [f'{number:02}.jpg' for number in range(3, 15)]
        with self.bad_spots(*bad):
            self.restore()
        self.assertEqual(set(self.restored()), {path for path in photos if path[-6:] not in bad})

    def test_read_errors_all_over_the_drive_leave_the_photos_unfinished(self):
        photos = self.many(self.archive, 60)
        bad = [f'{number:02}.jpg' for number in range(1, 60, 2)]  # never two in a row
        few = bad[: files_restore.MOST_UNREADABLE]
        journal = steps.Journal(self.config)
        journal.begin(True, [steps.PHOTOS, steps.IMMICH])
        again = mock.patch.object(bring_back.questions, 'ask', return_value=bring_back.RETRY)
        with self.server.in_place(), self.bad_spots(*bad), again, self.assertRaises(bring_back.StoppedHere):
            immich_restore.photos_back(self.server.ctx, journal, self.library)
        self.assertIn(f"{len(bad)} files on it can't be read", self.server.said[-1])
        self.assertEqual(journal.state(steps.PHOTOS), steps.PLACING)
        self.assertEqual(len(self.restored()), len(photos) - len(bad))  # all the others are back
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), len(bad))
        with self.server.in_place(), self.bad_spots(*few):
            self.assertTrue(immich_restore.photos_back(self.server.ctx, journal, self.library))
        self.assertEqual(journal.state(steps.PHOTOS), steps.BACK)

    def test_what_a_failing_drive_lost_comes_from_another_backup_at_the_next_try(self):
        photos = self.many(self.archive)
        bad = [path[-6:] for path in photos if path[-6:] >= '03.jpg']
        with self.bad_spots(*bad), self.assertRaises(files_restore.DriveFailing):
            self.restore()
        self.assertEqual(files_restore.names_in(self.config, photo_restore.LIST_FILE), len(bad))
        self.backup(self.server.usb, photos)
        self.server.plugged_in = True
        with self.bad_spots(*bad):
            self.restore()
        self.assertEqual(self.restored(), photos)

    def cut_off(self, point, count):
        """The power goes right before the `count`th call of os.<point>."""
        real, left = getattr(os, point), [count]

        def counted(*args, **kwargs):
            left[0] -= 1
            if left[0] <= 0:
                raise PowerCut
            return real(*args, **kwargs)

        with mock.patch.object(os, point, counted), self.assertRaises(PowerCut):
            self.restore()

    def test_a_drive_that_fills_up_is_said_as_that_and_not_as_a_missing_usb_drive(self):
        self.backup(self.server.usb, PHOTOS)
        self.server.plugged_in = True
        with (
            mock.patch.object(files_restore, 'put', side_effect=OSError(28, 'No space left on device')),
            self.assertRaisesRegex(OSError, 'No space left'),
        ):
            self.restore()


if __name__ == '__main__':
    unittest.main()
