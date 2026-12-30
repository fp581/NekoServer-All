"""Deleting, bringing back and moving one app's files on one drive (part_jobs.py).

The harness is the Drives jobs' own (test_storage_jobs.Jobs): real folders, a temporary one per
drive, with the copies, the stops and setup faked, and every result that promises that nothing was
deleted or changed held against the drives' whole tree. The apps that look for new files are a
small stand-in (Finders), which keeps what is "monitored" as the real ones do."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app_searches  # noqa: E402
import drive_parts  # noqa: E402
import existing_media  # noqa: E402
import migrate  # noqa: E402
import part_jobs  # noqa: E402
import storage_jobs  # noqa: E402
from tests.test_storage_jobs import GB, ID, Jobs, last_result, saved_journal  # noqa: E402

UNIT = 'nekoserver-immich.service'
DAY = part_jobs.DAY


class PowerCut(BaseException):
    """The power goes: nothing after it runs, no undo and no result either."""


class Finders:
    """Radarr, Sonarr and Lidarr as app_searches asks them, and qBittorrent's list."""

    def __init__(self):
        self.rows = {
            'radarr': [
                {'id': 1, 'path': '/data/movies/Up', 'monitored': True},
                {'id': 2, 'path': '/data/movies/Cars', 'monitored': False},
                {'id': 3, 'path': '/data/existing/movies-2/Old', 'monitored': True},
            ],
            'sonarr': [{'id': 7, 'path': '/data/tv/Lost', 'monitored': True}],
            'lidarr': [{'id': 9, 'path': '/data/music/Abba', 'monitored': True}],
        }
        self.silent, self.forgot = set(), []

    def asked(self, _config, app, endpoint, method='GET', payload=None):
        if app in self.silent:
            raise app_searches.NotAnswering(app, 'connection refused')
        if method == 'GET':
            return [dict(row) for row in self.rows[app]]
        ids = next(value for key, value in payload.items() if key.endswith('Ids'))
        for row in self.rows[app]:
            if row['id'] in ids:
                row['monitored'] = payload['monitored']
        return {}

    def wanted(self):
        return {app: [row['id'] for row in rows if row['monitored']] for app, rows in self.rows.items()}

    def forget(self, _config, folders, skip=()):
        self.forgot.append((list(folders), list(skip)))
        return 0


class PartJobs(Jobs):
    def setUp(self):
        super().setUp()
        (self.root / 'drives/d4').mkdir()
        self.config['storage']['d4'] = {'uuid': 'd4-uuid'}
        self.config['media'] = {'services': ['jellyfin', 'radarr', 'sonarr', 'lidarr', 'qbittorrent']}
        self.config['media_apps'] = {'movies': True, 'music': True, 'photos': False}
        self.config['photos'] = {'deploy_immich': True}
        self.config['nextcloud'] = {'enabled': False}
        self.config['locations'] = {'music': 'media', 'photos': 'media'}
        self.config['placement'] = {'movies': {'extra': [self.entry('d3', 'movies', 'movies-2')]}}
        self.finders = Finders()
        self.containers = {}
        self.now = 1_800_000_000.0
        self.bound = []
        for patch in (
            mock.patch.object(app_searches, 'asked', self.finders.asked),
            mock.patch.object(app_searches, 'wait_for', lambda apps, seconds=0: None),
            mock.patch.object(app_searches, 'forget_downloads', self.finders.forget),
            mock.patch('remove_apps.containers', lambda app: self.containers.get(app, [])),
            mock.patch('media_locations.drive_there', lambda config, drive: True),
            mock.patch.object(existing_media, 'check', self.checked),
            mock.patch.object(existing_media, 'use_in_place', self.use_in_place),
            mock.patch.object(part_jobs.time, 'time', lambda: self.now),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.library = self.root / 'media/library'
        self.films = {
            'movies/Up/up.mkv': 'up',
            'movies/Cars/cars.mkv': 'cars',
            'tv/Lost/s01.mkv': 'lost',
            'downloads/movies/up.part': 'part',
            'downloads/music/abba.part': 'the music downloads',
            'music/Abba/a.flac': 'abba',
        }

    def anew(self):
        """Drives as they were at the start of the test, for the next of its cuts."""
        self.doCleanups()
        self.setUp()

    def entry(self, drive, holds, slot, **more):
        return {
            'path': str(self.root / 'drives' / drive / 'media' / holds),
            'holds': holds,
            'use': 'in_place',
            'new_files': False,
            'mount': str(self.root / 'drives' / drive),
            'share': '',
            'fstype': 'ext4',
            'slot': slot,
            'made': drive,
            **more,
        }

    def checked(self, config, category, folder, new_files=False, **_how):
        place = Path(folder).parent.parent
        return {'path': folder, 'mount': str(place), 'share': '', 'fstype': 'ext4',
                'new_files': {'ok': True} if new_files else None}  # fmt: skip

    def use_in_place(self, config, *_given, **_named):
        rows = [{'slot': e['slot'], 'mounted': Path(e['path']).is_dir()} for e in existing_media.extras(config)]
        self.bound.append([e['path'] for e in existing_media.extras(config)])
        return rows

    def filled(self):
        self.files(self.library, **self.films)

    def delete(self, kind='movies', part='library', **fields):
        what = next(p['what'] for p in drive_parts.parts(self.config, kind) if p['id'] == part)
        place = next(p['place'] for p in drive_parts.parts(self.config, kind) if p['id'] == part)
        asked = {
            'kind': kind,
            'part': part,
            'uuid': drive_parts.uuid_of(self.config, place),
            'confirm': drive_parts.confirm_words(what),
            'sure': True,
            **fields,
        }
        return self.run_job('delete_part', **asked)

    def tree(self, *tops):
        """{path: text} of every file on the drives (or under `tops`)."""
        found = {}
        for top in tops or ('ssd', 'media', 'drives'):
            for path in sorted((self.root / top).rglob('*')):
                if path.is_file() and not path.is_symlink():
                    found[str(path.relative_to(self.root))] = path.read_text()
        return found

    def waiting(self):
        return part_jobs.entries(self.root / 'state')

    def message(self):
        return last_result(self.root)['message']

    def resume(self):
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            code = storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual(code, 0, last_result(self.root))
        return code

    def finish(self):
        return storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run')

    def cut_at(self, target, name, times=1, after=False):
        """The power cut at the call number `times` of target.name: before it does anything, or
        `after` it did."""
        real, seen = getattr(target, name), []

        def cut(*given, **named):
            seen.append(1)
            if len(seen) == times and not after:
                raise PowerCut
            done = real(*given, **named)
            if len(seen) == times:
                raise PowerCut
            return done

        return mock.patch.object(target, name, cut)

    def power_cut(self, job, *patches):
        """`job()` with the power cut where `patches` say: nothing it does about an error runs."""
        none = [
            mock.patch.object(part_jobs, 'stopped_delete', lambda *_: None),
            mock.patch.object(part_jobs, 'undone_after', lambda *_: None),
        ]
        with contextlib.ExitStack() as held:
            for patch in (*none, *patches):
                held.enter_context(patch)
            with self.assertRaises(PowerCut):
                job()
        (self.root / 'operation.lock').unlink(missing_ok=True)


class DeleteTests(PartJobs):
    def test_the_files_are_set_aside_on_their_own_drive_and_nothing_is_deleted(self):
        self.filled()
        before = self.tree()
        self.assertEqual(self.delete(), 0)
        aside = f'media/nekoserver-deleted-movies-{ID}/'
        after = self.tree()
        self.assertEqual(sorted(before.values()), sorted(after.values()), 'not one file is gone')
        self.assertEqual(
            {k for k in after if k.startswith(aside)},
            {aside + 'library/' + rel for rel in self.films if 'music' not in rel},
        )
        for folder in ('movies', 'tv', 'downloads'):
            self.assertTrue((self.library / folder).is_dir(), 'the apps find an empty folder')
        self.assertEqual(self.started, [[UNIT]])
        self.assertIn('They go for good on 22 January 2027. Until then, press Bring them back.', self.message())
        self.assertIsNone(saved_journal(self.root))

    def test_the_music_and_its_downloads_stay_when_the_films_go(self):
        self.filled()
        self.delete()
        self.assertEqual((self.library / 'downloads/music/abba.part').read_text(), 'the music downloads')
        self.assertEqual((self.library / 'music/Abba/a.flac').read_text(), 'abba')
        self.assertEqual(self.finders.forgot, [(['/data/downloads'], ['/data/downloads/music'])])

    def test_an_empty_folder_keeps_the_permissions_the_apps_need(self):
        self.filled()
        os.chmod(self.library / 'movies', 0o2775)
        self.delete()
        self.assertEqual((self.library / 'movies').stat().st_mode & 0o7777, 0o2775)

    def test_a_link_inside_is_set_aside_as_a_link_and_never_followed(self):
        self.filled()
        outside = self.root / 'ssd/mine'
        self.files(outside, **{'keep.txt': 'mine'})
        (self.library / 'movies/link').symlink_to(outside)
        self.began.clear()
        self.delete()
        self.now += 30 * DAY
        self.expire(times=2)
        self.assertEqual((outside / 'keep.txt').read_text(), 'mine')
        self.assertFalse(list((self.root / 'media').glob('nekoserver-*')))

    def expire(self, times=1):
        for _ in range(times):
            part_jobs.expire(self.config, self.root / 'state', out=lambda *_: None)
            self.now += DAY

    def test_radarr_and_sonarr_stop_looking_first_and_only_for_these_files(self):
        self.filled()
        self.delete()
        self.assertEqual(self.finders.wanted(), {'radarr': [3], 'sonarr': [], 'lidarr': [9]})
        self.assertEqual(self.waiting()[0]['searches'], {'radarr': [1], 'sonarr': [7]})

    def test_with_an_app_not_answering_nothing_is_deleted(self):
        self.filled()
        before = self.tree()
        self.finders.silent.add('sonarr')
        self.assertEqual(self.delete(), 1)
        self.assertEqual(self.tree(), before)
        self.assertIn('Sonarr did not answer', self.message())
        self.assertIn('Nothing was deleted.', self.message())
        self.assertEqual(self.started, [], 'no app was paused')
        self.assertEqual(self.finders.wanted()['radarr'], [1, 3])

    def test_an_app_that_falls_silent_half_way_is_told_later(self):
        self.filled()
        before = self.tree()
        real = self.finders.asked

        def asked(config, app, endpoint, method='GET', payload=None):
            if app == 'sonarr' and method == 'PUT':
                self.finders.silent.add('sonarr')
            return real(config, app, endpoint, method, payload)

        with mock.patch.object(app_searches, 'asked', asked):
            self.assertEqual(self.delete(), 1)
        self.assertEqual(self.tree(), before)
        self.assertIn('NekoServer tells it again later', self.message())
        self.assertEqual(self.finders.wanted()['radarr'], [1, 3], 'Radarr looks for its films again')
        self.assertEqual([w['job'] for w in storage_jobs.waiting(self.root / 'state')], ['look_again'])
        self.finders.silent.clear()
        storage_jobs.waiting_work(self.config, self.root / 'state', lambda *_: None)
        self.assertEqual(self.finders.wanted()['sonarr'], [7])
        self.assertEqual(storage_jobs.waiting(self.root / 'state'), [])

    def refused(self, said, kind='movies', part='library', **fields):
        before = self.tree()
        self.assertEqual(self.delete(kind, part, **fields), 1)
        self.assertEqual(self.tree(), before)
        self.assertIn(said, self.message())
        self.assertIn('Nothing was deleted.', self.message())
        self.assertEqual((self.started, self.waiting()), ([], []))

    def test_every_check_of_the_request_is_made_again_here(self):
        self.filled()
        self.refused('The words you typed do not match.', confirm='delete films and shows')
        self.refused('The box that says you understand is not ticked.', sure=None)
        self.refused('Media drive is not the drive the page showed.', uuid='another')

    def test_a_part_that_moved_since_the_page_was_drawn_is_refused(self):
        self.filled()
        self.config['locations']['movies'] = 'd3'
        self.refused('Extra drive d3 is not the drive the page showed.', uuid='hdd-1')
        before = self.tree()
        self.assertEqual(
            self.run_job('delete_part', kind='movies', part='movies-9', uuid='', confirm='x', sure=True), 1
        )
        self.assertIn('These files are not where the page showed them any more.', self.message())
        self.assertEqual(self.tree(), before)

    def test_a_persons_own_folder_is_never_deleted_whatever_its_path(self):
        """The mark in the settings counts, never the path or the name."""
        for changed in ({'made': None}, {'path': str(self.root / 'drives/d3/media/films')}, {'made': 'd4'}):
            with self.subTest(changed=changed):
                entry = {**self.entry('d3', 'movies', 'movies-2'), **changed}
                self.config['placement']['movies']['extra'] = [entry]
                self.files(entry['path'], **{'Old/old.mkv': 'mine'})
                before = self.tree()
                asked = {'kind': 'movies', 'part': 'movies-2', 'uuid': 'd3-uuid', 'confirm': 'delete all films'}
                self.assertEqual(self.run_job('delete_part', **asked, sure=True), 1)
                self.assertEqual(self.tree(), before)

    def test_another_disk_in_the_place_of_the_drive_is_never_touched(self):
        self.filled()
        before = self.tree()
        self.unplug('media', 'other')
        self.assertEqual(self.delete(), 1)
        self.assertEqual(self.tree(), before)
        self.assertIn('a different drive is connected in its place', self.message())
        self.assertEqual((self.started, self.waiting()), ([], []))

    def test_another_drive_connected_inside_is_never_crossed(self):
        self.filled()
        inside = self.library / 'movies/Cars'
        with mock.patch.object(storage_jobs, 'drive_inside', lambda f: inside if Path(f) in inside.parents else None):
            self.refused('NekoServer cannot set')
        self.assertIn(str(inside), self.message())

    def test_a_drive_that_takes_no_new_files_is_refused_before_the_apps_pause(self):
        self.filled()
        with mock.patch.object(part_jobs.os, 'statvfs', lambda _p: types.SimpleNamespace(f_flag=os.ST_RDONLY)):
            self.refused('Media drive cannot be written to right now.')

    def test_a_rename_that_fails_half_way_puts_everything_back(self):
        self.filled()
        before = self.tree()
        real = storage_jobs.move_folder

        def fails(source, target, skip=()):
            if Path(source).name == 'tv':
                raise OSError(30, 'Read-only file system', str(source))
            real(source, target, skip)

        with mock.patch.object(storage_jobs, 'move_folder', fails):
            self.assertEqual(self.delete(), 1)
        self.assertEqual(self.tree(), before)
        self.assertFalse(list((self.root / 'media').glob('nekoserver-*')))
        self.assertIn('Nothing was deleted.', self.message())
        self.assertEqual((self.started, self.finders.wanted()['radarr']), ([[UNIT]], [1, 3]))
        self.assertIsNone(saved_journal(self.root))

    def test_a_drive_pulled_half_way_keeps_the_journal_and_the_next_start_puts_the_files_back(self):
        self.filled()
        before = self.tree()
        real = storage_jobs.move_folder

        def pulled(source, target, skip=()):
            if Path(source).name == 'tv':
                self.unplug('media')
                raise OSError(5, 'Input/output error', str(source))
            real(source, target, skip)

        with mock.patch.object(storage_jobs, 'move_folder', pulled):
            self.assertEqual(self.delete(), 1)
        self.assertNotIn('Everything is as it was before', self.message())
        self.assertIn('Nothing was deleted: the files are in', self.message())
        self.flagged.clear()  # that sentence is this one's own, with no promise of its own
        self.assertEqual(self.started, [[UNIT]], 'the other apps run again')
        self.assertFalse(saved_journal(self.root)['committed'])
        # The next start without the drive: it waits for it, and holds nothing else up.
        self.assertEqual(self.resume(), 0)
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('When that drive is connected again, NekoServer puts the files back', self.message())
        self.plug_in('media')
        storage_jobs.waiting_work(self.config, self.root / 'state', lambda *_: None)
        self.assertEqual(self.tree(), before)

    def test_a_folder_nekoserver_made_goes_and_the_library_stays(self):
        self.filled()
        self.files(self.root / 'drives/d3/media/movies', **{'Old/old.mkv': 'old'})
        self.assertEqual(self.delete(part='movies-2'), 0)
        self.assertEqual(
            self.tree('drives'), {f'drives/d3/nekoserver-deleted-movies-{ID}/media/movies/Old/old.mkv': 'old'}
        )
        self.assertTrue((self.library / 'movies/Up/up.mkv').is_file())
        self.assertEqual(self.finders.wanted(), {'radarr': [1], 'sonarr': [7], 'lidarr': [9]})
        self.assertEqual(self.finders.forgot, [], 'no downloads are in that folder')

    def test_a_shared_folder_of_a_nas_is_not_emptied_from_here(self):
        self.filled()
        self.config['storage']['media_hdd'] = {'network': {'export': 'nas:/tank'}}
        self.refused('shared folder on your NAS')


class RemovedAppTests(PartJobs):
    """Photos and Nextcloud files go only once their app was removed, with its database."""

    def setUp(self):
        super().setUp()
        self.photos = {
            'media/photos/immich-library/upload/a.jpg': 'a',
            'ssd/appdata/immich/postgres/db': 'albums',
            'ssd/compose/immich/.env': 'secret',
        }
        self.others = {'media/photos/archive/a.jpg': 'the copy', 'ssd/appdata/jellyfin/x': 'jellyfin'}
        self.files(self.root, **self.photos, **self.others)

    def test_the_photos_and_the_database_go_together_and_the_archive_stays(self):
        self.assertEqual(self.delete('photos'), 0)
        left = {k: v for k, v in self.tree().items() if 'nekoserver-deleted' not in k}
        self.assertEqual(left, self.others)
        self.assertTrue((self.root / 'media/photos/immich-library').is_dir())
        self.assertFalse((self.root / 'ssd/appdata/immich').exists(), 'Immich added again starts new')
        self.assertFalse((self.root / 'ssd/compose/immich').exists())

    def test_with_the_app_there_nothing_is_deleted(self):
        before = self.tree()
        self.config['media_apps']['photos'] = True
        self.assertEqual(self.delete('photos'), 1)
        self.assertIn('first remove Immich on the Add apps page', self.message())
        self.config['media_apps']['photos'] = False
        self.containers['immich'] = ['c1']
        self.assertEqual(self.delete('photos'), 1)
        self.assertIn('Immich is not completely removed yet', self.message())
        with mock.patch('remove_apps.containers', side_effect=OSError('no docker')):
            self.assertEqual(self.delete('photos'), 1)
        self.assertIn('Docker did not answer', self.message())
        self.assertEqual(self.tree(), before)

    def test_nextcloud_needs_its_app_removed_for_the_families_computers(self):
        self.files(self.root, **{'media/cloud/files/amy/x.txt': 'x', 'ssd/appdata/nextcloud/html/y': 'y'})
        self.config['nextcloud'] = {'enabled': True}
        before = self.tree()
        self.assertEqual(self.delete('cloud'), 1)
        self.assertEqual(self.tree(), before)
        self.config['nextcloud'] = {'enabled': False}
        self.assertEqual(self.delete('cloud'), 0)
        self.assertFalse((self.root / 'ssd/appdata/nextcloud').exists())

    def test_they_come_back_with_their_database_only_while_the_app_is_removed(self):
        before = self.tree()
        self.delete('photos')
        self.config['media_apps']['photos'] = True
        self.assertEqual(self.run_job('bring_back', kind='photos', copy=ID), 1)
        self.assertIn('Immich is on your server again', self.message())
        self.config['media_apps']['photos'] = False
        # A new Immich had been added and removed again: its files are never mixed with the old ones.
        self.files(self.root / 'ssd/appdata/immich', **{'postgres/db': 'new'})
        self.assertEqual(self.run_job('bring_back', kind='photos', copy=ID), 1)
        self.assertIn('New files are in', self.message())
        import shutil

        shutil.rmtree(self.root / 'ssd/appdata/immich')
        self.assertEqual(self.run_job('bring_back', kind='photos', copy=ID), 0)
        self.assertEqual(self.tree(), before)


class BringBackTests(PartJobs):
    def deleted(self):
        self.filled()
        before = self.tree()
        self.delete()
        return before

    def back(self):
        return self.run_job('bring_back', kind='movies', copy=ID)

    def test_everything_goes_back_and_is_looked_for_again(self):
        before = self.deleted()
        self.assertEqual(self.back(), 0)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.finders.wanted(), {'radarr': [1, 3], 'sonarr': [7], 'lidarr': [9]})
        self.assertEqual((self.waiting(), saved_journal(self.root)), ([], None))
        self.assertFalse(list((self.root / 'media').glob('nekoserver-*')))
        self.assertIn('Your films and shows are back on Media drive.', self.message())

    def test_a_name_taken_since_is_never_replaced_and_what_is_left_is_listed(self):
        self.deleted()
        self.files(self.library, **{'movies/Up/up.mkv': 'a new one', 'movies/New/new.mkv': 'new'})
        self.assertEqual(self.back(), 0)
        self.assertEqual((self.library / 'movies/Up/up.mkv').read_text(), 'a new one')
        self.assertEqual((self.library / 'movies/Cars/cars.mkv').read_text(), 'cars')
        kept = storage_jobs.kept_entries(self.root / 'state')
        self.assertEqual(
            [(Path(e['path']).name, e['step']) for e in kept], [(f'nekoserver-deleted-movies-{ID}', 'not_back')]
        )
        self.assertEqual((Path(kept[0]['path']) / 'library/movies/Up/up.mkv').read_text(), 'up')
        self.assertIn('under Set-aside files', self.message())

    def test_files_whose_place_moved_since_are_left_where_they_are_and_said(self):
        self.deleted()
        before = self.tree()
        self.config['locations']['movies'] = 'd3'
        self.assertEqual(self.back(), 1)
        self.assertEqual(self.tree(), before)
        self.assertIn('are on another drive now', self.message())
        self.assertIn(f'nekoserver-deleted-movies-{ID}', last_result(self.root)['advice'])

    def test_a_drive_that_is_away_is_said_and_nothing_changes(self):
        self.deleted()
        self.unplug('media')
        self.assertEqual(self.back(), 1)
        self.assertIn('Media drive is not connected', self.message())
        self.assertEqual(self.waiting()[0]['state'], part_jobs.WAITING)

    def test_a_cut_at_every_rename_is_finished_by_the_next_start(self):
        # Three folders: the films, the shows, and what is in the downloads beside the music's.
        for times, after in ((1, False), (1, True), (2, False), (3, False), (3, True)):
            with self.subTest(rename=times, after=after):
                self.anew()
                before = self.deleted()
                self.power_cut(self.back, self.cut_at(part_jobs.os, 'rename', times, after))
                self.assertEqual(self.resume(), 0)
                self.assertEqual(self.tree(), before)
                self.assertEqual((self.waiting(), saved_journal(self.root)), ([], None))
                storage_jobs.waiting_work(self.config, self.root / 'state', lambda *_: None)
                self.assertEqual(self.finders.wanted()['radarr'], [1, 3])


class WaitTests(PartJobs):
    """The seven days, the timer and Delete now."""

    def setUp(self):
        super().setUp()
        self.filled()
        self.delete()
        self.kept = {k: v for k, v in self.tree().items() if 'nekoserver-deleted' not in k}

    def expire(self):
        part_jobs.expire(self.config, self.root / 'state', out=lambda *_: None)

    def there(self):
        return (self.root / f'media/nekoserver-deleted-movies-{ID}').is_dir()

    def test_nothing_goes_before_the_seventh_day(self):
        for hours in range(0, 7 * 24, 6):
            self.now = 1_800_000_000.0 + hours * 3600
            self.expire()
            self.assertTrue(self.there(), hours)
        self.now = 1_800_000_000.0 + 7 * DAY + 60
        self.expire()
        self.assertFalse(self.there())
        self.assertEqual(self.tree(), self.kept, 'everything else is as it was')
        self.assertEqual(self.waiting(), [])

    def test_a_clock_that_is_wrong_at_the_start_deletes_nothing(self):
        right = self.now
        self.now = right + 3000 * DAY  # a flat battery on the board
        self.expire()
        self.assertTrue(self.there())
        self.now = right + 3600  # the network has set the clock since
        self.expire()
        self.now = right + 3 * DAY
        self.expire()
        self.assertTrue(self.there())

    def test_the_steps_of_the_timer(self):
        until = 100 * DAY
        entry = {'state': part_jobs.WAITING, 'until': until}
        noted = {**entry, 'due_noted': until - DAY / 2}
        for given, now, step in (
            (entry, until - DAY, None),
            (entry, until - 1, 'note'),
            (entry, until + 1, 'note'),
            (noted, until - 1, None),
            (noted, until + 1, 'go'),
            ({**entry, 'due_noted': until + DAY}, until + 1, 'note'),
            ({**entry, 'due_noted': until + DAY}, until - 3 * DAY, 'forget'),
            ({**entry, 'state': part_jobs.GOING}, 0, 'go'),
            ({**entry, 'state': part_jobs.COMING}, until + 9 * DAY, None),
        ):
            with self.subTest(given=given, now=now):
                self.assertEqual(part_jobs.due(given, now), step)

    def test_the_timer_waits_for_a_drive_and_for_other_work(self):
        self.now += 8 * DAY
        self.unplug('media')
        self.expire()
        self.now += DAY
        self.expire()
        self.plug_in('media')
        self.assertTrue(self.there())
        self.expire()  # its time is noted now
        self.now += DAY
        storage_jobs.write_state(storage_jobs.JOURNAL, {'id': 'x'}, self.root / 'state')
        self.expire()
        self.assertTrue(self.there(), 'a change waits to be finished')
        (self.root / 'state/journal.json').unlink()
        with mock.patch.object(migrate, 'nothing_at_work', return_value='An upgrade is not finished yet'):
            self.expire()
        self.assertTrue(self.there())
        self.expire()
        self.assertFalse(self.there())

    def now_deleted(self, **fields):
        return self.run_job('delete_now', kind='movies', copy=ID, **{'confirm': 'delete all films and shows', **fields})

    def test_delete_now_needs_its_words_and_deletes_only_what_waited(self):
        self.assertEqual(self.now_deleted(confirm='yes'), 1)
        self.assertTrue(self.there())
        self.assertIn('Nothing was deleted.', self.message())
        free = [100 * GB, 160 * GB]
        self.config_bytes(100 * GB)
        with mock.patch.object(storage_jobs, 'free_bytes', side_effect=lambda _f: free.pop(0)):
            self.assertEqual(self.now_deleted(), 0)
        self.assertEqual(self.tree(), self.kept)
        self.assertEqual(self.message(), 'The deleted files are gone for good. 100 GB is free again on Media drive.')

    def config_bytes(self, size):
        entry = self.waiting()[0]
        part_jobs.save_entry(self.root / 'state', {**entry, 'bytes': size})

    def test_room_that_does_not_come_back_is_said(self):
        self.config_bytes(100 * GB)
        self.assertEqual(self.now_deleted(), 0)
        self.assertIn('did not grow by as much', self.message())

    def test_a_cut_in_the_delete_is_finished_after_the_next_start(self):
        for times in (1, 2, 3):
            with self.subTest(removed=times):
                self.anew()
                self.power_cut(self.now_deleted, self.cut_at(part_jobs.shutil, 'rmtree', times))
                self.assertEqual(self.waiting()[0]['state'], part_jobs.GOING)
                # Before Docker nothing long is done: the finish after it goes on.
                self.assertEqual(self.resume(), 0)
                self.assertEqual(self.finish(), 0)
                self.assertEqual((self.tree(), self.waiting()), (self.kept, []))
                self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_drive_pulled_in_the_delete_is_waited_for_and_holds_nothing_else_up(self):
        self.power_cut(self.now_deleted, self.cut_at(part_jobs.shutil, 'rmtree', 2))
        self.unplug('media')
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertIn('once its drives are connected again', self.message())
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIn('deletes the rest of these files once their drive is connected again', self.message())
        self.assertIsNone(saved_journal(self.root))
        self.expire()
        self.assertEqual(self.waiting()[0]['state'], part_jobs.GOING)
        self.plug_in('media')
        self.expire()
        self.assertEqual((self.tree(), self.waiting()), (self.kept, []))

    def test_half_deleted_files_are_never_offered_back(self):
        part_jobs.save_entry(self.root / 'state', {**self.waiting()[0], 'state': part_jobs.GOING})
        row = part_jobs.rows(self.config, self.root / 'state')[0]
        self.assertEqual((row['can_back'], row['words']), (False, part_jobs.ROW_GOING))
        self.assertEqual(self.run_job('bring_back', kind='movies', copy=ID), 1)

    def test_a_drive_connected_inside_what_waits_is_never_deleted_across(self):
        inside = self.root / 'media/other'
        with mock.patch.object(storage_jobs, 'drive_inside', lambda _f: inside):
            self.assertEqual(self.now_deleted(), 1)
        self.assertTrue(self.there())
        self.assertIn('Another drive is connected inside this folder', self.message())

    def test_a_record_naming_another_folder_never_deletes_it(self):
        for top in (self.library, self.root / 'media', self.root / 'media/photos', Path('/')):
            with self.subTest(top=top):
                self.assertIsNone(part_jobs.own_top(self.config, str(top)))
        link = self.root / 'media' / f'nekoserver-deleted-music-{ID}'
        link.symlink_to(self.library)
        self.assertIsNone(part_jobs.own_top(self.config, str(link)))

    def test_an_extra_drive_with_files_that_wait_is_not_given_up(self):
        (self.root / f'drives/d4/nekoserver-deleted-movies-{ID}').mkdir()
        self.assertIn('can still be brought back', storage_jobs.release_problem(self.config, 'd4', []))


class DeleteCutTests(PartJobs):
    """The power cut at every step of a delete: all back, or all set aside. Never half a library."""

    CUTS = (
        ('before the apps are told', app_searches, 'set_looking', 1, False),
        ('after the apps were told', app_searches, 'set_looking', 1, True),
        ('while the apps pause', migrate, 'stop_writers', 1, True),
        ('before the first folder', storage_jobs, 'move_folder', 1, False),
        ('after the first folder', storage_jobs, 'move_folder', 1, True),
        ('after the second folder', storage_jobs, 'move_folder', 2, True),
        ('in the third folder', storage_jobs, 'move_folder', 3, False),
        ('before the drives are synced', storage_jobs, 'sync_drives', 1, False),
    )

    def test_before_the_commit_point_everything_is_back(self):
        for said, target, name, times, after in self.CUTS:
            with self.subTest(cut=said):
                self.anew()
                self.filled()
                before = self.tree()
                self.power_cut(self.delete, self.cut_at(target, name, times, after))
                self.assertFalse(saved_journal(self.root)['committed'])
                self.assertEqual(self.resume(), 0)
                self.assertEqual(self.tree(), before)
                self.assertFalse(list((self.root / 'media').glob('nekoserver-*')))
                self.assertEqual((saved_journal(self.root), self.waiting()), (None, []))
                self.assertIn('Nothing was deleted.', self.message())
                storage_jobs.waiting_work(self.config, self.root / 'state', lambda *_: None)
                self.assertEqual(self.finders.wanted(), {'radarr': [1, 3], 'sonarr': [7], 'lidarr': [9]})

    def test_after_it_the_files_wait_and_can_be_brought_back(self):
        for said, target, name in (
            ('before the record', part_jobs, 'save_entry'),
            ('before the apps start', migrate, 'start_again'),
        ):
            with self.subTest(cut=said):
                self.anew()
                self.filled()
                before = self.tree()
                self.power_cut(self.delete, self.cut_at(target, name))
                self.assertTrue(saved_journal(self.root)['committed'])
                self.assertEqual(self.resume(), 0)
                self.assertEqual(len(self.waiting()), 1)
                self.assertEqual(last_result(self.root)['state'], 'resumed')
                self.assertEqual(self.run_job('bring_back', kind='movies', copy=ID), 0)
                self.assertEqual(self.tree(), before)

    def test_try_again_starts_the_apps_and_cancel_puts_the_files_back(self):
        self.filled()
        before = self.tree()
        self.power_cut(self.delete, self.cut_at(storage_jobs, 'move_folder', 2))
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            self.assertEqual(self.run_job('retry'), 0)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.started[-1], [UNIT])

    def test_a_journal_of_a_job_this_release_does_not_know_is_left_alone(self):
        """As a 2.1 server that finds this release's journal: the change waits, nothing is touched."""
        self.filled()
        before = self.tree()
        journal = {'id': ID, 'job': 'from_the_future', 'phase': 'x', 'committed': False, 'undo': {}, 'request': {
            'id': ID, 'job': 'from_the_future'}}  # fmt: skip
        storage_jobs.write_state(storage_jobs.JOURNAL, journal, self.root / 'state')
        self.assertEqual(self.delete(), 1)
        self.assertEqual(self.tree(), before)


class MovePartTests(PartJobs):
    def setUp(self):
        super().setUp()
        self.old = self.root / 'drives/d3/media/movies'
        self.new = self.root / 'drives/d4/media/movies'
        self.files(self.old, **{'Old/old.mkv': 'old', 'Up/up.mkv': 'up'})
        self.config['placement']['movies'].update(data='media', install='ssd')

    def move(self, **fields):
        return self.run_job('move_part', **{'kind': 'movies', 'part': 'movies-2', 'to': 'd4', **fields})

    def named(self):
        return [(e['path'], e['made'], e['slot']) for e in existing_media.extras(self.config)]

    def test_the_folder_moves_and_keeps_the_name_the_apps_know(self):
        self.assertEqual(self.move(), 0)
        self.assertEqual(self.tree('drives/d4'), {
            'drives/d4/media/movies/Old/old.mkv': 'old', 'drives/d4/media/movies/Up/up.mkv': 'up'})  # fmt: skip
        self.assertEqual(self.named(), [(str(self.new), 'd4', 'movies-2')])
        self.assertEqual(self.saved()['placement']['movies']['install'], 'ssd', 'the rest of the row stays')
        aside = self.root / f'drives/d3/nekoserver-oldpart-movies-{ID}'
        self.assertEqual((aside / 'Old/old.mkv').read_text(), 'old')
        self.assertEqual((len(self.setups), self.started), (1, [[UNIT]]))
        self.assertIn('Films are on Extra drive d4 now.', self.message())
        self.assertTrue(self.message().endswith(storage_jobs.THEN_FREE), 'nothing else is on Extra drive d3')

    def test_a_copy_that_differs_changes_nothing(self):
        before = self.tree()
        self.differ.append('>f Old/old.mkv')
        self.assertEqual(self.move(), 1)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.named(), [(str(self.old), 'd3', 'movies-2')])
        self.assertIn('is not the same as the original', self.message())

    def test_a_folder_that_can_not_be_connected_leaves_the_old_one_in_use(self):
        real, calls = self.use_in_place, []

        def fails_first(config, **named):
            calls.append(1)
            return [] if len(calls) == 1 else real(config)

        before = self.tree()
        with mock.patch.object(existing_media, 'use_in_place', fails_first):
            self.assertEqual(self.move(), 1)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.named(), [(str(self.old), 'd3', 'movies-2')])
        self.assertEqual(self.started, [[UNIT]])

    def test_the_drives_it_may_go_to(self):
        part = drive_parts.part_named(self.config, 'movies', 'movies-2')
        self.assertIsNone(drive_parts.part_target_problem(self.config, part, 'd4', 1))
        self.files(self.new, **{'mine.txt': 'mine'})
        self.assertIn('already holds files', drive_parts.part_target_problem(self.config, part, 'd4', 1))
        self.assertEqual(self.move(), 1)
        self.config['placement']['movies']['extra'].append(self.entry('d4', 'movies', 'movies-3'))
        self.assertIn('does not join two folders', drive_parts.part_target_problem(self.config, part, 'd4', 1))
        self.assertEqual(self.move(to='d3'), 1)

    def test_the_old_copy_is_deleted_only_when_every_file_is_in_the_new_folder(self):
        self.move()
        state = self.root / 'state'

        def asked():
            entry = storage_jobs.kept_entries(state)[0]
            return {'kind': 'movies', 'copy': storage_jobs.kept_id(entry, storage_jobs.kept_print(entry)),
                    'confirm': 'delete kept films and shows'}  # fmt: skip

        (self.new / 'Up/up.mkv').unlink()
        self.began.clear()
        self.assertEqual(self.run_job('delete_old', **asked()), 1)
        self.assertIn('is missing from Films and shows now', self.message())
        self.files(self.new, **{'Up/up.mkv': 'up'})
        self.unplug('d4')
        self.assertEqual(self.run_job('delete_old', **asked()), 1)
        self.plug_in('d4')
        self.assertEqual(self.run_job('delete_old', **asked()), 0)
        self.assertEqual(self.tree('drives/d3'), {})
        self.assertEqual(len(self.tree('drives/d4')), 2)

    def test_a_cut_before_the_settings_are_written_takes_the_new_copy_away(self):
        for said, target, name, times, after in (
            ('in the copy', migrate, 'copy', 1, True),
            ('in the last copy', migrate, 'copy', 2, False),
            ('in the comparison', migrate, 'differences', 1, False),
            ('before the new folder has its name', part_jobs.os, 'rename', 1, False),
            ('before the settings', part_jobs, 'changed_row', 1, False),
        ):
            with self.subTest(cut=said):
                self.anew()
                before = self.tree()
                self.power_cut(self.move, self.cut_at(target, name, times, after))
                self.assertEqual(self.resume(), 0)
                self.assertEqual(self.tree(), before)
                self.assertFalse((self.root / 'drives/d4/media').exists())
                self.assertEqual(self.named(), [(str(self.old), 'd3', 'movies-2')])

    def test_a_cut_after_them_is_finished_with_the_new_folder_connected_before_docker(self):
        for said, target, name in (
            ('before it is connected', part_jobs, 'connect'),
            ('before setup', storage_jobs, 'setup_again'),
            ('before the old folder is set aside', part_jobs, 'retire_part'),
        ):
            with self.subTest(cut=said):
                self.anew()
                self.power_cut(self.move, self.cut_at(target, name))
                self.assertEqual(self.resume(), 0)
                self.assertTrue(saved_journal(self.root)['undo']['connected'])
                self.assertEqual(self.finish(), 0)
                self.assertEqual(self.named(), [(str(self.new), 'd4', 'movies-2')])
                self.assertEqual((self.new / 'Old/old.mkv').read_text(), 'old')
                self.assertFalse(self.old.exists())

    def test_files_the_power_cut_lost_turn_the_switch_round(self):
        self.power_cut(self.move, self.cut_at(part_jobs, 'connect'))
        (self.new / 'Old/old.mkv').unlink()
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.named(), [(str(self.old), 'd3', 'movies-2')])
        self.assertEqual((self.old / 'Old/old.mkv').read_text(), 'old')
        self.assertIsNone(saved_journal(self.root))

    def test_the_new_drive_lost_for_good_gives_the_old_folder_back(self):
        self.power_cut(self.move, self.cut_at(storage_jobs, 'setup_again'))
        self.unplug('d4')
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual(last_result(self.root)['state'], 'failed')
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertEqual(self.named(), [(str(self.old), 'd3', 'movies-2')])
        self.assertIn('Your apps use the folder on Extra drive d3 again', self.message())

    def test_a_deleted_or_moved_folder_is_never_one_of_the_persons_media_folders(self):
        for name in (storage_jobs.DELETED, storage_jobs.OLD_PART):
            path = self.root / 'drives/d3' / name.format(kind='movies', id=ID) / 'library'
            self.assertTrue(existing_media.drives_copies(path), name)


class NewDiskTests(PartJobs):
    """ "Erase it and move Films and shows there": two jobs, each with its own journal."""

    ROW = {'size_bytes': 8 * 10**12, 'model': 'WDC WD80EFZX'}

    def use(self, **fields):
        def used(job):
            storage_jobs.add_settings(job, 'd5', 'd5-uuid', 'ext4')
            (self.root / 'drives/d5').mkdir(exist_ok=True)
            return 'Extra drive d5 is ready to use.'

        asked = {'disk': {}, 'how': 'erase', 'then': {'kind': 'movies', 'part': 'library'}, **fields}
        with mock.patch.dict(storage_jobs.WORK, use=used):
            return self.run_job('use', **asked)

    def test_the_move_follows_once_the_drive_is_ready(self):
        self.filled()
        self.assertEqual(self.use(), 0)
        self.assertEqual(self.config['locations']['movies'], 'd5')
        self.assertEqual(last_result(self.root)['job'], 'move')
        self.assertTrue((self.root / 'drives/d5/library/movies/Up/up.mkv').is_file())

    def test_a_folder_on_an_extra_drive_moves_to_the_new_disk_too(self):
        self.files(self.root / 'drives/d3/media/movies', **{'Old/old.mkv': 'old'})
        self.config['placement']['movies'].update(data='media')
        self.assertEqual(self.use(then={'kind': 'movies', 'part': 'movies-2'}), 0)
        self.assertTrue((self.root / 'drives/d5/media/movies/Old/old.mkv').is_file())

    def test_a_move_that_does_not_go_through_still_says_the_drive_is_ready(self):
        self.filled()
        self.differ.append('>f x')
        self.assertEqual(self.use(), 1)
        self.assertTrue(self.message().startswith('Extra drive d5 is ready. '), self.message())
        self.assertNotIn('movies', self.config['locations'])
        self.assertIn('d5', self.config['storage'])

    def test_a_cut_between_the_two_says_what_is_left_to_press(self):
        self.filled()
        before = self.tree('media')
        self.power_cut(self.use, self.cut_at(part_jobs, 'move_after'))
        self.assertEqual(self.tree('media'), before)
        self.assertIsNone(saved_journal(self.root))
        self.assertIn(
            'Everything in Films and shows is still where it was. To move it, press Replace this drive… and choose '
            'Extra drive d5.',
            self.message(),
        )

    def test_a_disk_too_small_is_refused_before_it_is_erased(self):
        job = types.SimpleNamespace(request={'then': {'kind': 'movies', 'part': 'library'}}, config=self.config)
        with mock.patch.object(storage_jobs, 'du', return_value=7 * 10**12):
            part_jobs.refuse_too_small(job, {'size_bytes': 8 * 10**12})
            with self.assertRaises(storage_jobs.Stop) as stopped:
                part_jobs.refuse_too_small(job, {'size_bytes': 4 * 10**12})
        self.assertIn('That disk is too small', str(stopped.exception.said))


if __name__ == '__main__':
    unittest.main()
