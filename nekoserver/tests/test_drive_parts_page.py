"""The Drives page's cards with each app's files drive by drive, drawn by the page itself from what
the root tool's look really writes (drive_parts.look, part_jobs.rows): which buttons there are, what
their windows say, and exactly what is sent."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import drive_parts  # noqa: E402
import part_jobs  # noqa: E402
from test_dashboard_page import NODE, page  # noqa: E402
from tests.test_part_jobs import ID, PartJobs  # noqa: E402

GB = 10**9
NOW = 1_800_000_000
NEW_DISK = {
    'by_id': 'ata-WDC_WD80EFZX_VK4T2K',
    'model': 'WDC WD80EFZX',
    'serial': 'VGH4T2K',
    'size_bytes': 8 * 10**12,
    'offer': 'erase',
    'blank': True,
    'confirm_words': '8 TB 4T2K',
}


@unittest.skipUnless(NODE, 'node is not installed')
class PartsPageTests(PartJobs):
    def setUp(self):
        super().setUp()
        self.filled()
        self.files(self.root / 'drives/d3/media/movies', **{'Old/old.mkv': 'old'})

    def look(self, disks=()):
        measure = lambda paths: 5 * GB if any(Path(p).exists() for p in paths) else 0  # noqa: E731
        return {
            'disks': list(disks),
            'away': [],
            'parts': drive_parts.look(self.config, measure),
            'deleted': part_jobs.rows(self.config, self.root / 'state'),
            'others': drive_parts.others_look(self.config, measure),
        }

    def shown(self, *steps, kinds=('movies',), disks=(), looked=None, reply=None, **kind):
        rows = [
            {
                'kind': name,
                'words': drive_parts.NAMES[name],
                'place': 'media',
                'place_words': 'Media drive',
                'bytes': 5 * GB,
                'measured_at': NOW,
                'old_copies': [],
                'targets': [],
                **kind,
            }
            for name in kinds
        ]
        answer = {'ok': True, 'looked_at': NOW, 'look': looked or self.look(disks), 'storage_job': {}}
        fresh = {**answer, 'looked_at': NOW + 5}
        flow = {
            'status': {'generated_at': NOW, 'disks': [], 'data_kinds': rows, 'arrays': []},
            'answer': answer,
            'steps': [['answer', fresh], *map(list, steps)],
            **({'reply': reply} if reply else {}),
        }
        [said] = page(('drivesFlow', flow))
        return said

    def test_each_drive_has_its_own_line_and_buttons_and_the_first_explanation(self):
        said = self.shown()
        self.assertIn('Films: 5.0\xa0GB', said['page'])
        self.assertIn('Deletes every film, every show and their downloads on this drive: 5.0 GB.', said['page'])
        self.assertIn('They wait 7 days first, so you can still bring them back.', said['page'])
        keys = dict(said['controls'])
        self.assertEqual(keys['delete-part:movies:library'], False)
        self.assertEqual(keys['delete-part:movies:movies-2'], False)
        self.assertEqual(keys['replace:movies:movies-2'], False, 'Extra drive d4 can take it')
        self.assertEqual(keys['replace:movies:library'], True, 'no drive has room')
        self.assertEqual(keys['add-drive:movies'], False)

    def test_a_persons_own_folder_has_no_button_at_all(self):
        entry = self.config['placement']['movies']['extra'][0]
        entry['made'] = None
        said = self.shown()
        self.assertIn('Your own folder', said['page'])
        self.assertIn('NekoServer never deletes files here.', said['page'])
        self.assertFalse([key for key, _ in said['controls'] if 'movies-2' in key])

    def test_the_delete_window_says_everything_and_sends_the_drive_it_showed(self):
        ask = [('press', 'delete-part:movies:library')]
        said = self.shown(*ask)
        self.assertEqual(said['title'], 'Delete all films and shows on Media drive?')
        for line in ('What is deleted', 'Can it be brought back?', 'What stays', 'What else happens',
                     'After that, no. Films and shows are not in any of your backups.'):  # fmt: skip
            self.assertIn(line, said['window'])
        self.assertIn(['Keep them', False], said['windowButtons'])
        self.assertIn(['Delete all films and shows', True], said['windowButtons'], 'nothing typed yet')
        typed = [*ask, ('type', 'drive-confirm', 'delete all films and shows'), ('type', 'drive-pin', '1234')]
        self.assertIn(['Delete all films and shows', True], self.shown(*typed)['windowButtons'], 'no tick yet')
        done = self.shown(
            *typed, ('tick', 'I understand that these files are gone for good after 7 days.'), ('submit',)
        )
        self.assertEqual(done['sent'], [['/api/control/part-delete', {
            'kind': 'movies', 'part': 'library', 'uuid': 'hdd-1', 'confirm': 'delete all films and shows',
            'pin': '1234', 'sure': True}]])  # fmt: skip

    def test_photos_say_to_remove_immich_first(self):
        self.files(self.root / 'media/photos/immich-library', **{'a.jpg': 'a'})
        self.config['media_apps']['photos'] = True
        said = self.shown(kinds=('photos',))
        self.assertIn('first remove Immich on the Add apps page', said['page'])
        self.assertNotIn('delete-part:photos:library', [key for key, _ in said['controls']])
        self.config['media_apps']['photos'] = False
        said = self.shown(kinds=('photos',))
        self.assertIn('Immich is removed', said['page'])
        self.assertIn(['delete-part:photos:library', False], said['controls'])

    def test_deleted_files_can_be_brought_back_or_deleted_now(self):
        self.delete()
        said = self.shown()
        self.assertIn('They go for good on 22 January 2027.', said['page'])
        back = self.shown(('press', f'deleted-back:{ID}'), ('press', 'dialog-go'))
        self.assertEqual(back['sent'], [['/api/control/deleted-back', {'kind': 'movies', 'copy': ID}]])
        now = self.shown(
            ('press', f'deleted-now:{ID}'),
            ('type', 'drive-confirm', 'delete all films and shows'),
            ('type', 'drive-pin', '1234'),
            ('submit',),
        )
        self.assertEqual(now['sent'], [['/api/control/deleted-now', {
            'kind': 'movies', 'copy': ID, 'confirm': 'delete all films and shows', 'pin': '1234'}]])  # fmt: skip
        part_jobs.save_entry(self.root / 'state', {**self.waiting()[0], 'state': part_jobs.GOING})
        self.assertIn([f'deleted-back:{ID}', True], self.shown()['controls'])

    def test_a_folder_on_an_extra_drive_moves_by_its_own_name(self):
        said = self.shown(('press', 'replace:movies:movies-2'))
        self.assertEqual(said['title'], 'Move Films to another drive?')
        done = self.shown(('press', 'replace:movies:movies-2'), ('press', 'Move to Extra drive d4'))
        self.assertEqual(done['sent'], [['/api/control/part-move', {'kind': 'movies', 'part': 'movies-2', 'to': 'd4'}]])

    def test_a_disk_not_in_use_is_erased_and_moved_to_in_one_go(self):
        ask = [('press', 'replace:movies:library')]
        said = self.shown(*ask, disks=[NEW_DISK])
        self.assertIn('Not in use. It is erased first. Serial number ending 4T2K.', said['window'])
        done = self.shown(
            *ask,
            ('press', 'Erase it and move Films and shows there'),
            ('type', 'drive-confirm', '8 TB 4T2K'),
            ('type', 'drive-pin', '1234'),
            ('submit',),
            disks=[NEW_DISK],
        )
        self.assertEqual(done['sent'], [['/api/control/drive-use', {
            'disk': NEW_DISK['by_id'], 'serial': 'VGH4T2K', 'size_bytes': 8 * 10**12, 'kind': 'movies',
            'part': 'library', 'how': 'erase', 'confirm': '8 TB 4T2K', 'pin': '1234'}]])  # fmt: skip

    def test_the_move_window_says_what_stays_on_the_drive(self):
        said = self.shown(('press', 'replace:movies:library'), kinds=('movies', 'photos', 'music'), disks=[NEW_DISK])
        self.assertIn('Only Films and shows moves. These stay on this drive: Photos and Music.', said['window'])

    def test_add_a_drive_lists_the_extra_drives_and_the_disks_not_in_use(self):
        said = self.shown(('press', 'add-drive:movies'), disks=[NEW_DISK])
        buttons = [name for name, _ in said['windowButtons']]
        self.assertIn('Use Extra drive d4', buttons)
        self.assertIn('Erase and prepare', buttons)

    def test_the_folders_nekoserver_does_not_look_after(self):
        (self.root / 'media/Holiday').mkdir()
        said = self.shown()
        self.assertIn('This drive also holds 1 folder that NekoServer does not look after.', said['page'])
        add = ('press', f'add-to-backup:{self.root / "media/Holiday"}')
        alone = self.shown(add, reply={'ok': True, 'client': {'paired': False}})
        self.assertIn('Only Family Nest can back up a folder of your own.', alone['window'])
        nest = {
            'ok': True,
            'client': {'paired': True, 'nest': {'from': 'Amy'}, 'settings': {'folders': ['/x'], 'time': '03:00'}},
        }
        done = self.shown(add, ('press', 'dialog-go'), reply=nest)
        self.assertEqual(done['sent'][-1], ['/api/control/nest-settings', {
            'nest': '', 'folders': ['/x', str(self.root / 'media/Holiday')], 'time': '03:00', 'limit_mbps': 0}])  # fmt: skip

    def test_a_look_of_an_older_release_keeps_the_kinds_own_button(self):
        said = self.shown(
            looked={'disks': [], 'away': []}, targets=[{'to': 'd3', 'words': 'Extra drive d3', 'ok': True}]
        )
        self.assertIn(['replace:movies:library', False], said['controls'])
        self.assertFalse([key for key, _ in said['controls'] if key.startswith('delete-part')])


if __name__ == '__main__':
    unittest.main()
