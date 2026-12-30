"""The files of a lost drive brought back into their place on the new one (lost_files.py, the job
"restore_lost"): every kind, what is damaged in a backup, a power cut at each step, and what it never
does: replace a file, write on the backup, or open Nextcloud before its files are back."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import errno
import json
import os
import shutil
import stat
import unittest
from pathlib import Path
from unittest import mock

import lost_files
import recovery_wizard as wizard
import restoring_list
import storage_jobs
from neko_common import FILES_BACK, FILES_COPYING, FILES_FAILED, FILES_PLACED, FILES_WAITING
from tests.lost_drives import NEW_RUN, OLD_RUN, LostDrive, PowerCut, sha

ID = '0123456789abcdef'
USB, HDD = {'on': 'backup', 'id': 'usb:newest'}, {'on': 'backup', 'id': 'hdd:newest'}
CAT, DOG, OLD = 'upload/amy/ab/cat.jpg', 'library/amy/2026/dog.jpg', 'upload/amy/ab/deleted.jpg'
PHOTOS = {CAT: b'cat', DOG: b'dog'}
CLOUD = {'amy/files/diary.txt': b'dear', 'amy/files/Work/plan.txt': b'plan', 'ben/files/a.txt': b'a'}


class Restores(LostDrive):
    """The drive is replaced already: these files are awaited on the new one."""

    KIND, COPY = 'photos', USB

    def setUp(self):
        super().setUp()
        self.plug_in('media')
        self.media = self.root / 'media'
        self.backup(self.usb, {OLD_RUN: {**PHOTOS, OLD: b'old'}, NEW_RUN: PHOTOS})
        self.backup(self.usb / 'nextcloud', {OLD_RUN: {**CLOUD, 'amy/files/gone.txt': b'gone'}, NEW_RUN: CLOUD})
        self.awaits((self.KIND, self.COPY))

    def awaits(self, *lines):
        self.list_file.unlink(missing_ok=True)
        restoring_list.begin('9' * 16, 'media', [restoring_list.new_line(*line) for line in lines], self.state)

    @property
    def list_file(self):
        return self.state / 'restoring.json'

    @property
    def place(self):
        return lost_files.place_for(self.config, self.KIND)

    def restore(self, **fields):
        return self.run_job('restore_lost', kind=self.KIND, **fields)

    def restore_the_rest(self):
        storage_jobs.restore_next(self.config, self.settings, self.state, self.root / 'run', out=lambda *_: None)

    def held(self, folder=None):
        folder = folder or self.place
        return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}

    def leftovers(self, folder=None):
        return [p.name for p in (folder or self.media).iterdir() if p.name.startswith('nekoserver-restoring-')]

    def setup_runs(self, job):
        super().setup_runs(job)
        self.at_setup = self.held() if self.place.exists() else None


class PhotosTests(Restores):
    def test_the_photos_of_the_last_backup_are_in_their_place_before_setup_runs(self):
        self.assertEqual(self.restore(), 0)
        # As of the last backup: a photo deleted long ago stays deleted.
        self.assertEqual(self.at_setup, PHOTOS)
        self.assertEqual(self.lists, [{'photos': FILES_PLACED}])
        line = self.line('photos')
        self.assertEqual((line['state'], line['files'], line['bytes'], line['lacking']), (FILES_BACK, 2, 6, 0))
        self.assertEqual(self.result()['message'], '2 photos and videos are back, each one checked.')
        self.assertEqual(self.leftovers(), [])
        # Immich held its old folder open: it is stopped while the folder is changed.
        self.assertEqual([words[0] for words in self.docker], ['stop', 'start'])
        self.assertEqual(stat.S_IMODE((self.place / 'upload').stat().st_mode), 0o750)
        self.assertEqual(stat.S_IMODE((self.place / CAT).stat().st_mode), 0o640)

    def test_the_backup_the_person_chose(self):
        older = {'on': 'backup', 'id': f'usb:{OLD_RUN}.json.gz'}
        self.assertEqual(self.restore(copy=older), 0)
        self.assertIn(OLD, self.held())

    def test_nothing_is_written_on_the_backup(self):
        before = self.held(self.usb)
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.held(self.usb), before)

    def test_a_damaged_or_missing_copy_comes_from_the_other_backup(self):
        self.backup(self.media / 'photos/archive', {NEW_RUN: PHOTOS})
        (self.usb / CAT).write_bytes(b'c@t')
        (self.usb / DOG).unlink()
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, PHOTOS)
        self.assertEqual(self.line('photos')['lacking'], 0)

    def test_what_no_backup_has_whole_is_named_and_never_stops_the_rest(self):
        self.backup(self.media / 'photos/archive', {NEW_RUN: {CAT: b'cat, edited since'}})
        (self.usb / CAT).write_bytes(b'c@t')
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, {DOG: b'dog'})
        line = self.line('photos')
        self.assertEqual((line['files'], line['lacking'], line['not_restored']), (1, 1, [CAT]))
        self.assertIn('1 file could not be brought back', self.result()['message'])
        self.assertNotIn('cat.jpg', json.dumps(self.result()))

    def test_a_backup_without_lists_gives_back_all_it_has(self):
        for listed in (self.usb / '.neko-inventory').iterdir():
            listed.write_bytes(b'damaged')
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, {**PHOTOS, OLD: b'old'})

    def test_an_empty_folder_setup_made_counts_as_nothing(self):
        (self.place / 'thumbs/amy').mkdir(parents=True)
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, PHOTOS)

    def test_a_file_that_is_there_is_never_replaced(self):
        self.write(self.place / 'upload/amy/new.jpg', b'new')
        self.assertEqual(self.restore(), 1)
        self.assertEqual(self.held(), {'upload/amy/new.jpg': b'new'})
        self.assertIn(str(self.place), self.result()['message'])
        self.assertEqual((self.line('photos')['state'], self.leftovers(), self.setups), (FILES_FAILED, [], []))

    def test_a_file_that_appeared_during_the_copy_is_never_replaced(self):
        real = lost_files.given_to

        def meanwhile(folder, access):
            real(folder, access)
            self.write(self.place / 'upload/new.jpg', b'new')

        with mock.patch.object(lost_files, 'given_to', meanwhile):
            self.assertEqual(self.restore(), 1)
        self.assertEqual(self.held(), {'upload/new.jpg': b'new'})
        self.assertEqual((self.line('photos')['state'], self.leftovers()), (FILES_FAILED, []))
        self.assertEqual([words[0] for words in self.docker], ['stop', 'start'])

    def test_no_room_is_said_before_the_copy(self):
        with mock.patch.object(storage_jobs, 'free_bytes', return_value=6):
            self.assertEqual(self.restore(), 1)
        self.assertIn('Media drive is full', self.result()['message'])
        self.assertEqual((self.line('photos')['state'], self.leftovers()), (FILES_FAILED, []))

    def test_the_usb_drive_not_there_and_then_connected_again(self):
        self.usb_there = False
        self.assertEqual(self.restore(), 1)
        self.assertEqual(self.line('photos')['state'], FILES_FAILED)
        # It does not start by itself: only Retry starts it again.
        self.assertEqual(restoring_list.next_kinds(self.state), [])
        self.usb_there = True
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.line('photos')['message'], self.result()['message'])

    def test_the_usb_drive_pulled_during_the_copy(self):
        with mock.patch.object(wizard.Checked, 'copy', side_effect=OSError(errno.EIO, 'Input/output error', '/x/cat')):
            self.assertEqual(self.restore(), 1)
        line = self.line('photos')
        self.assertIn('The USB backup drive was disconnected', line['message'])
        self.assertEqual(line['advice'], 'Connect the USB backup drive again, then press Retry.')
        self.assertNotIn('cat', line['message'])
        self.assertEqual(self.leftovers(), [])

    def test_a_setup_that_fails_leaves_the_files_and_retry_only_runs_setup(self):
        self.setup_fails = 'Immich did not start'
        self.assertEqual(self.restore(), 1)
        self.assertEqual((self.line('photos')['state'], self.held()), (FILES_PLACED, PHOTOS))
        self.assertEqual(self.result()['state'], 'problem')
        self.setup_fails, self.usb_there = None, False
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.line('photos')['state'], FILES_BACK)

    def test_what_is_not_awaited_is_not_restored(self):
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.restore(), 1)
        self.assertIn('not waiting for these files', self.result()['message'])
        self.awaits(('photos', None))
        self.assertEqual(self.restore(), 1)
        self.assertIn('No backup is chosen', self.result()['message'])


class CloudTests(Restores):
    KIND = 'cloud'

    def test_every_account_is_back_with_nextclouds_own_marks(self):
        self.assertEqual(self.restore(), 0)
        marks = {name: b'# Nextcloud data directory\n' for name in ('.ncdata', '.ocdata')}
        self.assertEqual(self.at_setup, {**CLOUD, **marks})
        self.assertEqual(self.lists, [{'cloud': FILES_PLACED}], 'setup opens it with its files in place')
        self.assertEqual(self.line('cloud')['files'], 3)
        self.assertIn('Nextcloud is open again.', self.result()['message'])

    def test_an_account_whose_files_are_all_damaged_does_not_stop_the_others(self):
        (self.usb / 'nextcloud/ben/files/a.txt').write_bytes(b'?')
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.line('cloud')['not_restored'], ['ben/files/a.txt'])

    def test_files_nextcloud_encrypted_are_not_put_in_place(self):
        with mock.patch.object(wizard, 'encrypted_by_nextcloud', return_value=True):
            self.assertEqual(self.restore(), 1)
        self.assertFalse(self.place.exists())
        self.assertIn('encrypted by Nextcloud', self.line('cloud')['message'])

    def test_started_without_its_files_on_request(self):
        half = self.media / f'nekoserver-restoring-cloud-{ID}'
        self.write(half / 'files/amy/files/diary.txt', b'dear')
        restoring_list.mark('cloud', FILES_FAILED, self.state, folder=str(half))
        awaited = []
        with mock.patch.object(storage_jobs, 'told_every_service', lambda *_: awaited.append(self.line('cloud'))):
            self.assertEqual(self.run_job('open_without'), 0)
        self.assertEqual((awaited, self.leftovers()), ([None], []))
        self.assertIn('without the files that were on the lost drive', self.result()['message'])
        self.assertEqual(self.run_job('open_without'), 1)

    def test_a_cut_while_it_starts_without_them_is_finished(self):
        for owner, name in ((restoring_list, 'drop'), (storage_jobs, 'told_every_service')):
            self.awaits(('cloud', USB))
            with mock.patch.object(owner, name, side_effect=PowerCut), self.assertRaises(PowerCut):
                self.run_job('open_without')
            self.assertEqual(self.resume(), 0)
            self.assertIsNone(self.line('cloud'), name)


class MusicTests(Restores):
    KIND, COPY = 'music', HDD
    SONGS = {'Band/one.flac': b'one', 'Band/two.flac': b'two'}

    def setUp(self):
        super().setUp()
        self.lost = 'd3'
        backup = self.media / 'backups/music'
        rows = []
        for path, body in {**self.SONGS, 'your-own/x.mp3': b'mine'}.items():
            self.write(backup / 'objects' / sha(body)[:2] / sha(body), body)
            rows.append({'path': path, 'sha256': sha(body), 'size': len(body), 'mtime': 1_700_000_000})
        night = {'format': 'neko-music-backup-v1', 'files': rows}
        self.write(backup / 'snapshots/1793500000000000-1.json', json.dumps(night).encode())

    def test_the_library_is_back_without_the_persons_own_folders(self):
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, self.SONGS)
        self.assertEqual(self.place, self.root / 'drives/d3/library/music')
        self.assertEqual(int((self.place / 'Band/one.flac').stat().st_mtime), 1_700_000_000)
        self.assertEqual(stat.S_IMODE((self.place / 'Band').stat().st_mode), 0o2775)

    def test_a_damaged_song_is_named_and_the_others_come_back(self):
        damaged = self.media / 'backups/music/objects' / sha(b'two')[:2] / sha(b'two')
        damaged.write_bytes(b'tw0')
        self.assertEqual(self.restore(), 0)
        self.assertEqual(self.at_setup, {'Band/one.flac': b'one'})
        self.assertEqual(self.line('music')['not_restored'], ['Band/two.flac'])


class PowerCutTests(Restores):
    """The server stops at each step, then starts again."""

    def cut(self, owner, name):
        with mock.patch.object(owner, name, side_effect=PowerCut), self.assertRaises(PowerCut):
            self.restore()

    def test_before_the_rename_the_copy_is_thrown_away_and_starts_again(self):
        self.backup(self.media / 'photos/archive', {NEW_RUN: PHOTOS})
        (self.usb / CAT).write_bytes(b'c@t')
        for owner, name in (
            (wizard.Checked, 'copy'),
            (lost_files, 'lacking_after'),
            (lost_files, 'given_to'),
            (storage_jobs, 'sync_drives'),
        ):
            with self.subTest(name):
                self.cut(owner, name)
                self.assertEqual(self.line('photos')['state'], FILES_COPYING)
                self.assertEqual(len(self.leftovers()), 1)
                self.resume()
                self.assertEqual((self.line('photos')['state'], self.leftovers()), (FILES_WAITING, []))
                self.assertFalse(self.place.exists())
                self.assertEqual(restoring_list.next_kinds(self.state), ['photos'], 'it goes on by itself')
        self.restore_the_rest()
        self.assertEqual(self.at_setup, PHOTOS)
        self.assertEqual(self.line('photos')['state'], FILES_BACK)

    def test_from_the_rename_on_it_goes_on(self):
        for owner, name in (
            (lost_files, 'put_in_place'),
            (os, 'rename'),
            (restoring_list, 'mark'),
            (storage_jobs, 'setup_again'),
        ):
            with self.subTest(name):
                self.usb_there = True
                self.awaits(('photos', USB))
                self.cut_once_committed(owner, name)
                self.usb_there = False  # the backup is not needed any more
                self.assertEqual(self.resume(), 0)
                self.assertEqual((self.at_setup, self.leftovers()), (PHOTOS, []))
                self.assertEqual(self.line('photos')['state'], FILES_BACK)
                self.place.rename(self.root / f'done-{name}')  # the next one starts without them

    def cut_once_committed(self, owner, name):
        real = getattr(owner, name)

        def stops(*given, **named):
            if (storage_jobs.read_state('journal.json', self.state) or {}).get('committed'):
                raise PowerCut
            return real(*given, **named)

        with mock.patch.object(owner, name, stops), self.assertRaises(PowerCut):
            self.restore()

    def test_a_cancelled_restore_does_not_start_again_by_itself(self):
        self.cut(lost_files, 'given_to')
        self.run_job('give_up')
        self.assertEqual(self.line('photos')['state'], FILES_FAILED)
        self.assertEqual((restoring_list.next_kinds(self.state), self.leftovers()), ([], []))
        self.assertEqual(self.restore(), 0)

    def test_only_a_folder_of_its_own_on_a_drive_is_ever_deleted(self):
        """Which folder would be deleted, with the delete itself taken away."""
        own = self.media / f'nekoserver-restoring-photos-{ID}'
        others = (
            self.media / 'photos',
            self.media / 'nekoserver-restoring-photos-short',
            self.root / f'nekoserver-restoring-photos-{ID}',  # on none of the drives
        )
        for path in (own, *others):
            path.mkdir()
        link = self.media / f'nekoserver-restoring-cloud-{ID}'
        link.symlink_to(self.media / 'photos')
        with mock.patch.object(shutil, 'rmtree') as deleted:
            for path in (*others, link, self.media, None, ''):
                lost_files.half_filled_gone(self.config, path and str(path))
                deleted.assert_not_called()
            lost_files.half_filled_gone(self.config, str(own))
            deleted.assert_called_once_with(own)


class OneAfterAnotherTests(Restores):
    def test_after_the_new_drive_each_kind_comes_back_by_itself(self):
        self.lose('media')
        self.list_file.unlink()
        self.assertEqual(self.replace(copies={'photos': USB, 'cloud': USB}), 0)
        self.restore_the_rest()
        self.assertEqual(
            self.lists,
            [
                {'photos': FILES_WAITING, 'cloud': FILES_WAITING},
                {'photos': FILES_PLACED, 'cloud': FILES_WAITING},
                {'photos': FILES_BACK, 'cloud': FILES_PLACED},
            ],
        )
        self.assertEqual({line['state'] for line in restoring_list.read(self.state)['lines']}, {FILES_BACK})

    def test_one_that_fails_does_not_stop_the_next(self):
        self.awaits(('photos', USB), ('cloud', USB))
        self.write(self.place / 'upload/new.jpg', b'new')
        self.restore_the_rest()
        self.assertEqual((self.line('photos')['state'], self.line('cloud')['state']), (FILES_FAILED, FILES_BACK))

    def test_a_change_that_stopped_half_way_comes_first(self):
        storage_jobs.write_state('journal.json', {'id': 'c' * 16, 'job': 'move'}, self.state)
        self.restore_the_rest()
        self.assertEqual(self.line('photos')['state'], FILES_WAITING)

    def test_at_a_start_the_restore_goes_on_after_docker(self):
        given = (self.config, self.settings, self.state, self.root / 'run')
        with mock.patch.object(storage_jobs, 'hand_to_finish') as handed:
            storage_jobs.resume(*given, out=lambda *_: None)
            handed.assert_called_once_with(self.settings)
        with (
            mock.patch.object(storage_jobs, 'REQUEST', self.root / 'run/request.json'),
            mock.patch.object(storage_jobs, 'run') as ran,
        ):
            storage_jobs.restore_goes_on(self.state)
        ran.assert_called_once_with(['systemctl', 'start', '--no-block', 'nekoserver-storage.service'])
        asked = storage_jobs.read_request(self.root / 'run/request.json')
        self.assertEqual((asked['job'], asked['kind']), ('restore_lost', 'photos'))


class NestTests(Restores):
    KIND = 'photos'
    COPY = {'on': 'nest', 'nest': 'n2', 'snapshot': None}

    def setUp(self):
        super().setUp()
        from modules import family_nest

        self.nest = family_nest
        self.client = family_nest.client_folder(family_nest.nest_folder(self.config), 'n2')
        self.points(
            {'id': 'cc33', 'paths': ['/srv/other']},
            {'id': 'bb22', 'paths': [str(self.media / 'photos'), str(self.media / 'cloud/files')]},
            {'id': 'aa11', 'paths': [str(self.place)]},
        )
        self.started = []

    def points(self, *points):
        self.write(self.client / 'snapshots.json', json.dumps({'snapshots': points}).encode())

    def ends(self, **ended):
        """The nest's own job, which writes the files and ends so."""

        def started(folder, point, nest):
            self.started.append((point, nest))
            for path, body in PHOTOS.items():
                self.write(self.place / path, body)

        return (
            mock.patch.object(self.nest, 'start_restore', started),
            mock.patch.object(self.nest, 'wait_for_restore', return_value={'bytes': 6, **ended}),
        )

    def test_only_the_lost_folder_comes_back_from_the_newest_backup_that_has_it(self):
        start, wait = self.ends(state='completed', left_out=[])
        with start, wait:
            self.assertEqual(self.restore(), 0)
        self.assertEqual(self.started, [({'id': 'bb22', 'paths': [str(self.place)]}, 'n2')])
        self.assertEqual(self.at_setup, PHOTOS)
        self.assertEqual((self.line('photos')['files'], self.line('photos')['state']), (2, FILES_BACK))
        self.assertEqual([words[0] for words in self.docker], ['stop', 'start'], 'Immich waits for all of it')

    def test_one_that_did_not_finish_or_left_a_folder_out_is_not_back(self):
        for ended in ({'state': 'failed'}, {'state': 'completed', 'left_out': ['x']}):
            start, wait = self.ends(**ended)
            with start, wait:
                self.assertEqual(self.restore(), 1)
            self.assertEqual(self.line('photos')['state'], FILES_FAILED)
            self.assertEqual(self.held(), PHOTOS, 'what came back stays, and it goes on from there')

    def test_a_cut_starts_it_again(self):
        start, _ = self.ends()
        with start, mock.patch.object(self.nest, 'wait_for_restore', side_effect=PowerCut), self.assertRaises(PowerCut):
            self.restore()
        self.resume()
        self.assertEqual((self.line('photos')['state'], self.held()), (FILES_WAITING, PHOTOS))

    def test_a_backup_that_is_not_listed(self):
        for copy in ({**self.COPY, 'snapshot': 'dd44'}, {**self.COPY, 'nest': ''}):
            self.assertEqual(self.restore(copy=copy), 1)
            self.assertIn('has no backup of these files', self.result()['message'])

    def test_which_folders_of_a_backup_are_asked_for(self):
        folder = Path('/mnt/m/library/movies')
        for paths, wanted in (
            (['/mnt/m/library/movies'], ['/mnt/m/library/movies']),
            (['/mnt/m/library'], ['/mnt/m/library/movies']),
            (['/mnt/m/library/movies/Kids', '/mnt/m/library/tv'], ['/mnt/m/library/movies/Kids']),
            (['/mnt/m/library/movies-old', 5], []),
        ):
            self.assertEqual(lost_files.held_of(paths, folder), wanted)
        ahead = {'id': 'aa', 'paths': [str(folder)], 'future': True}
        self.assertIsNone(lost_files.nest_point([ahead], [folder], {}))


if __name__ == '__main__':
    unittest.main()
