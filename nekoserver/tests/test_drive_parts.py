"""What the Drives page lists of each app's files, drive by drive (drive_parts.py, known_copies.py):
which folders those are, what a delete takes, what is said before it, and the folders on a drive
that NekoServer does not look after."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drive_parts  # noqa: E402
import known_copies  # noqa: E402
import storage_jobs  # noqa: E402
from tests.test_part_jobs import PartJobs  # noqa: E402

GB = 10**9
DAY = 86400


class PartsTests(PartJobs):
    def shown(self, kind):
        return [(p['id'], p['type'], p['place'], p['what']) for p in drive_parts.parts(self.config, kind)]

    def test_the_parts_come_from_the_settings_alone(self):
        own = {**self.entry('d4', 'tv', 'tv'), 'path': str(self.root / 'nas/shows'), 'made': None}
        self.config['placement']['movies']['extra'].append(own)
        # A folder with the right name that the settings do not name is never listed.
        (self.root / 'drives/d4/media/movies').mkdir(parents=True)
        self.assertEqual(
            self.shown('movies'),
            [
                ('library', 'library', 'media', 'movies'),
                ('movies-2', 'made', 'd3', 'only_films'),
                ('tv', 'own', None, 'only_shows'),
            ],
        )
        self.assertEqual(self.shown('photos'), [('library', 'library', 'media', 'photos')])

    def test_a_folder_nekoserver_made_is_its_own_only_with_the_mark_and_the_path(self):
        good = self.entry('d3', 'movies', 'movies-2')
        for changed, drive in (
            ({}, 'd3'),
            ({'made': None}, None),
            ({'made': 'd4'}, None),
            ({'made': 'd9'}, None),
            ({'path': good['path'] + '/mine'}, None),
        ):
            with self.subTest(changed=changed):
                self.assertEqual(drive_parts.made_on(self.config, {**good, **changed}), drive)

    def test_a_delete_takes_exactly_these_folders(self):
        """The golden table: a folder joins a delete only by a change to it here."""
        self.config['locations']['movies'] = 'd4'
        taken = {}
        for kind in drive_parts.KINDS:
            for part in drive_parts.parts(self.config, kind):
                taken[kind, part['id']] = [
                    (str(Path(f['path']).relative_to(self.root)), f['skip'], f['leave'], f['whole'])
                    for f in drive_parts.to_delete(self.config, part)
                ]
        self.assertEqual(
            taken,
            {
                ('photos', 'library'): [
                    ('media/photos/immich-library', [], True, True),
                    ('ssd/appdata/immich', [], False, True),
                    ('ssd/compose/immich', [], False, True),
                ],
                ('movies', 'library'): [
                    ('drives/d4/library/movies', [], True, False),
                    ('drives/d4/library/tv', [], True, False),
                    ('drives/d4/library/downloads', ['music'], True, False),
                ],
                ('movies', 'movies-2'): [('drives/d3/media/movies', [], True, False)],
                ('music', 'library'): [
                    ('media/library/music', [], True, False),
                    ('media/library/downloads/music', [], True, False),
                ],
                ('cloud', 'library'): [
                    ('media/cloud/files', [], True, True),
                    ('ssd/appdata/nextcloud', [], False, True),
                    ('ssd/compose/nextcloud', [], False, True),
                ],
            },
        )

    def test_the_typed_words_are_never_those_of_an_old_copy(self):
        for what in drive_parts.CONFIRM_WHAT:
            words = drive_parts.confirm_words(what)
            self.assertTrue(words.startswith('delete all '))
            for kind in storage_jobs.KINDS:
                self.assertFalse(storage_jobs.same_words(words, storage_jobs.delete_words(kind)))
                self.assertFalse(storage_jobs.same_words(words, storage_jobs.delete_words(kind, kept=True)))


class WindowTests(PartJobs):
    def look(self):
        return drive_parts.look(self.config, lambda paths: 7 * GB if any(Path(p).exists() for p in paths) else 0)

    def row(self, kind, id_='library'):
        return next(row for row in self.look()[kind]['rows'] if row['id'] == id_)

    def test_the_window_for_films_and_shows(self):
        self.filled()
        self.config['placement']['movies']['extra'].append(
            {**self.entry('d4', 'tv', 'tv'), 'path': str(self.root / 'nas/shows'), 'made': None}
        )
        window = self.row('movies')['delete']
        self.assertEqual(window['title'], 'Delete all films and shows on Media drive?')
        self.assertEqual(
            window['deleted'][0], '7.0 GB on Media drive: 2 films, 1 show and everything in their downloads folder.'
        )
        self.assertEqual(window['back'][1], 'After that, no. Films and shows are not in any of your backups.')
        self.assertTrue(window['no_copy'])
        self.assertEqual(window['stays'][1], f'These stay too: Films on Extra drive d3 and {self.root / "nas/shows"}.')
        self.assertIn('Radarr and Sonarr stop looking', window['else'][1])
        self.assertEqual((window['confirm_words'], window['uuid']), ('delete all films and shows', 'hdd-1'))
        self.assertIn('They wait 7 days first', window['explained'][1])

    def test_what_has_no_delete_button_says_why(self):
        self.filled()
        self.files(self.root / 'media/photos/immich-library', **{'a.jpg': 'a'})
        self.config['media_apps']['photos'] = True
        photos = self.row('photos')
        self.assertIsNone(photos['delete'])
        self.assertIn('first remove Immich', photos['delete_why_not'])
        self.assertIsNone(self.look()['photos']['app_removed'])
        self.config['media_apps']['photos'] = False
        self.assertEqual(self.look()['photos']['app_removed'], 'Immich is removed')
        self.assertIsNotNone(self.row('photos')['delete'])
        self.assertEqual(self.row('cloud')['delete_why_not'], None, 'nothing there: nothing to say')
        self.assertIsNone(self.look()['cloud']['app_removed'])
        self.unplug('media')
        self.assertIsNone(self.row('movies')['delete'])
        self.assertIn('Media drive is not connected', self.row('movies')['delete_why_not'])

    def test_a_folder_on_an_extra_drive_says_where_it_may_go(self):
        self.files(self.root / 'drives/d3/media/movies', **{'Old/old.mkv': 'old'})
        self.assertEqual(self.row('movies', 'movies-2')['targets'], [
            {'to': 'd4', 'words': 'Extra drive d4', 'ok': True, 'why_not': None}])  # fmt: skip

    def test_the_drives_a_folder_can_be_added_on(self):
        add = {row['drive'] for row in self.look()['movies']['add']}
        self.assertEqual(add, {'d3', 'd4'}, 'd3 has no folder for shows yet')
        self.assertIsNone(self.look()['photos']['add'])

    def test_settings_that_can_not_be_read_cost_only_the_cards_they_are_about(self):
        self.config['placement']['movies']['extra'][0]['use'] = 'nonsense'
        self.assertEqual(sorted(self.look()), ['cloud', 'photos'])


class KnownCopiesTests(PartJobs):
    """A copy is called checked only when it can be read now; every other one says what is known."""

    def copies(self, kind='photos', place='media'):
        folder = self.root / 'media/photos/immich-library'
        return known_copies.copies_of(self.config, kind, place, str(folder), storage_jobs.place_words)

    def written(self, rel, value):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def test_none_known(self):
        self.assertEqual(self.copies(), [])
        part = drive_parts.part_named(self.config, 'photos', 'library')
        self.assertEqual(drive_parts.back_words(self.config, part)[0][1], drive_parts.NO_COPY)

    def test_the_archive_on_the_same_drive_and_the_usb_drive_that_is_away(self):
        self.written('media/photos/archive/.neko-inventory/last-run.json', {'at': '20261227T120000Z'})
        self.written('ssd/reports/jobs/external.json', {'last_success': 1_798_372_800})
        self.config['photos']['external_backup_uuid'] = 'usb-1'
        with mock.patch.object(known_copies, 'BY_UUID', self.root / 'by-uuid'):
            archive, usb = self.copies()
        self.assertEqual((archive['checked'], usb['checked']), (True, False))
        self.assertEqual(archive['words'], 'on Media drive, the copy of 27 December 2026 (it is on this same drive)')
        self.assertIn('it is not connected, so NekoServer cannot check it now', usb['words'])

    def test_a_backup_on_a_drive_that_is_away_is_not_promised(self):
        self.written('media/photos/archive/.neko-inventory/last-run.json', {'at': '20261227T120000Z'})
        self.unplug('media')
        self.assertEqual(self.copies(), [])

    def test_the_newest_night_of_the_music(self):
        nights = self.root / 'media/backups/music/snapshots'
        for name in ('1798300000000000-1.json', '1798372800000000-2.json', '.1798999900000000-3', 'notes'):
            self.written(f'media/backups/music/snapshots/{name}', {})
        self.assertTrue(nights.is_dir())
        (found,) = self.copies('music', 'd3')
        self.assertEqual((found['at'], found['checked']), (1_798_372_800, True))
        self.assertIn('the music backup of', found['words'])

    def test_a_nests_backup_counts_only_with_this_folder_in_it(self):
        photos = str(self.root / 'media/photos')
        self.written('ssd/nest/private/client.json', {'from': 'Amy', 'key': 'secret'})
        self.written('ssd/nest/client/snapshots.json', {'snapshots': [
            {'time': '2026-12-20T02:00:00.123456789Z', 'paths': [photos]},
            {'time': '2026-12-27T02:00:00Z', 'paths': ['/somewhere/else']},
            {'time': '2099-01-01T02:00:00Z', 'paths': [photos], 'future': True},
        ]})  # fmt: skip
        (found,) = self.copies()
        self.assertIn('in the Family Nest of Amy, last copied on 20 December 2026', found['words'])
        self.assertNotIn('secret', json.dumps(found))
        self.assertEqual(len(self.copies('movies')), 1, 'films can be in a nest too')

    def test_damaged_records_are_no_copies(self):
        self.written('media/photos/archive/.neko-inventory/last-run.json', {'at': 5})
        self.written('ssd/reports/jobs/external.json', {'last_success': 'yesterday'})
        self.written('ssd/nest/private/client.json', [])
        self.written('ssd/nest/client/snapshots.json', {'snapshots': [5, {'time': 'x', 'paths': None}]})
        self.assertEqual(self.copies(), [])


class NotLookedAfterTests(PartJobs):
    def test_only_folders_nekoserver_did_not_make_and_that_are_not_connected(self):
        media = self.root / 'media'
        for name in ('library', 'photos', 'backups', 'cloud', 'cards', 'nekoserver', 'lost+found', 'nekoserver-old-x',
                     '.Trash-1000', 'Holiday films', 'tax'):  # fmt: skip
            (media / name).mkdir(exist_ok=True)
        (media / 'note.txt').write_text('a file')
        (media / 'link').symlink_to(media / 'tax')
        for name in ('media', 'my films'):
            (self.root / 'drives/d3' / name).mkdir()
        self.config['placement']['movies']['extra'].append(
            {**self.entry('d3', 'tv', 'tv'), 'path': str(self.root / 'drives/d3/my films'), 'made': None}
        )
        found = drive_parts.others_look(self.config, lambda paths: 5)
        self.assertEqual([(row['place'], [f['name'] for f in row['folders']]) for row in found], [
            ('media', ['Holiday films', 'tax'])])  # fmt: skip
        self.assertEqual(found[0]['words'], 'This drive also holds 2 folders that NekoServer does not look after.')
        self.assertEqual(found[0]['folders'][0]['path'], str(media / 'Holiday films'))

    def test_a_drive_that_is_away_is_not_looked_at(self):
        (self.root / 'media/tax').mkdir()
        self.unplug('media')
        self.assertEqual(drive_parts.others_look(self.config, lambda paths: 5), [])


if __name__ == '__main__':
    unittest.main()
