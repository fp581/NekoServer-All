"""A new drive in the place of a lost one (lost_drive.py, the job "replace_lost"): what it refuses, what
it writes and when, and a power cut at each step. The erase is storage_jobs.erase, faked here
(tests/loop_storage_jobs.py runs the real one)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import unittest
from pathlib import Path
from unittest import mock

import lost_drive
import neko_common
import restoring_list
import storage_jobs
from tests.lost_drives import LostDrive, PowerCut, disk, part

USB_COPY = {'on': 'backup', 'id': 'usb:newest'}
OLD_UUID = 'hdd-1'


class RefusedTests(LostDrive):
    """Nothing is erased, and the settings stay as they are."""

    def refused(self, *words, **fields):
        with mock.patch.object(storage_jobs, 'erase', side_effect=AssertionError('erased')):
            self.assertEqual(self.replace(**fields), 1)
        result = self.result()
        self.assertEqual(result['state'], 'failed', result)
        for word in words:
            self.assertIn(word, result['message'] + ' ' + (result['advice'] or ''))
        self.assertEqual(self.config['storage']['media_hdd'], {'uuid': OLD_UUID})
        self.assertEqual((restoring_list.read(self.state)['lines'], self.setups), ([], []))
        self.assertIsNone(storage_jobs.read_state('journal.json', self.state))
        return result

    def test_without_the_tick(self):
        self.refused('First tick that the old drive is broken or lost for good.', gone_ok=False)

    def test_a_drive_that_is_open_in_its_place(self):
        self.plug_in('media')
        self.refused('Your server can see Media drive now, so it is not lost.')

    def test_a_drive_whose_id_is_on_any_connected_disk(self):
        """Connected again, and not opened yet: with its cable in another port, say."""
        self.others = [disk('sdf', serial='WD-OLD1', children=[part('sdf1', fstype='ext4', uuid=OLD_UUID)])]
        self.refused('so it is not lost')

    def test_the_lost_drive_itself_as_the_new_one(self):
        """It answers again, and nothing on it can be read: it looks blank."""
        self.known(serial=self.new['serial'])
        self.refused('That disk is the drive you said is lost.')

    def test_a_page_drawn_for_another_drive(self):
        self.refused('not in your settings any more', uuid='other')
        self.refused('not in your settings any more', place='d9', uuid='x')

    def test_the_apps_drive_a_network_storage_box_and_a_folder_of_the_system_drive(self):
        self.refused('runs from the Apps drive', place='ssd', uuid='ssd-1')
        for record, words in (
            ({'network': {'transport': 'iscsi'}}, 'network storage box'),
            ({'folder': '/var/lib/nekoserver/media'}, 'the drive Linux runs from'),
        ):
            self.config['storage']['media_hdd'] = {'uuid': OLD_UUID, **record}
            with self.subTest(words), mock.patch.object(self, 'assertEqual'):
                self.replace()
            self.assertIn(words, self.result()['message'])

    def test_the_wrong_words(self):
        self.refused('The words you typed do not match the disk.', '8 TB 4T2K', confirm='8 TB AAAA')

    def test_another_disk_than_the_page_showed(self):
        self.refused('not plugged in the way the page showed it', disk={**self.asked(), 'serial': 'OTHER'})

    def test_a_disk_changed_since_the_page_showed_it(self):
        self.page_showed(self.new)
        self.new = {**self.new, 'children': [part('sde1', fstype='ntfs', uuid='n')]}
        with mock.patch.object(self, 'page_showed'):
            self.refused('What is on that disk has changed')

    def test_a_disk_linux_shows_as_blank_with_a_filesystem_on_it(self):
        """lsblk repeats what udev noted: the disk itself is read before anything is erased."""
        self.on_the_disk = [{'path': '/dev/sde1', 'fstype': 'ext4'}]
        self.refused('What is on that disk has changed', 'Press Scan for drives.')
        self.assertEqual(self.noted_again, ['/dev/sde'], 'the next scan shows it')

    def test_a_disk_in_use_or_the_usb_backup_drive(self):
        self.new = {**self.new, 'children': [part('sde1', fstype='ext4', uuid='usb-1')]}
        self.refused('It is your USB backup drive.')
        self.new = {**self.new, 'children': [part('sde1', mountpoints=['/media/x'])]}
        self.refused('It is in use')

    def test_a_disk_too_small_for_what_comes_back(self):
        """The room is known before the erase: the files, the 5% that stays free, and what the
        filesystem takes for itself. So the restore never finds the drive too small."""
        most = int(self.new['size'] * 0.95 / 1.07)
        self.note('lost.json', {'drives': [self.kinds(cloud=most + 10**6)]})
        self.refused('It is too small.')
        self.note('lost.json', {'drives': [self.kinds(cloud=most - 10**6)]})
        self.assertEqual(self.replace(), 0)
        self.assertEqual((lost_drive.disk_for(0), lost_drive.disk_for(10**9) > 6 * 10**9), (0, True))

    def kinds(self, **sizes):
        kinds = [{'kind': kind, 'bytes': size} for kind, size in sizes.items()]
        return {'id': 'media_hdd', 'uuid': OLD_UUID, 'kinds': kinds}

    def test_an_earlier_usb_backup_drive_the_settings_do_not_name(self):
        self.new = {**self.new, 'children': [part('sde1', fstype='exfat', uuid='E-1')]}
        for sign in ('.neko-ledger.json', 'nextcloud/.neko-ledger.json', 'backups/monthly'):
            folder = self.root / 'on-it' / sign.replace('/', '-')
            self.write(folder / sign, b'{}')
            self.inside = {'/dev/sde1': folder}
            self.refused('This disk holds backups from a NekoServer server.', 'Keep it')

    def test_an_encrypted_drive_needs_its_own_tick(self):
        self.known(encrypted=True)
        self.refused('the new one will not be')
        self.assertEqual(self.replace(plain_ok=True), 0)

    def test_a_drive_that_holds_apps_settings_is_replaced_in_setup(self):
        self.lose('d3')
        self.config['install'] = {'photos': 'd3'}
        self.config['media_apps'] = {'photos': True}
        self.refused('Immich', 'sudo bash install.sh', place='d3')

    def test_a_chosen_backup_that_cannot_be_read_now(self):
        self.usb_there = False
        self.refused('NekoServer cannot read the backup chosen for Photos', copies={'photos': USB_COPY})


class ReplacedTests(LostDrive):
    def test_the_new_drive_takes_the_place_and_the_lost_one_is_noted(self):
        self.known()
        self.config['storage']['media_hdd'] |= {'fstype': 'btrfs', 'subvolume': '/@data'}
        self.assertEqual(self.replace(), 0)
        new = {'uuid': 'new-uuid', 'fstype': 'ext4'}
        for settings in (self.config, self.saved(0), self.saved(1)):
            self.assertEqual(settings['storage']['media_hdd'], new)
            [(uuid, gone)] = settings['replaced_drives'].items()
            self.assertEqual((uuid, gone['place'], gone['by']), (OLD_UUID, 'media', new))
            self.assertEqual(gone['disks'], [{'model': 'WDC WD40EFRX', 'serial': 'WD-OLD1'}])
        record = json.loads((self.state / 'places.json').read_text())
        self.assertEqual(record['replaced_drives'], self.config['replaced_drives'])
        self.assertIn('Media drive is new and ready to use: WDC WD40EFRX, 8.0 TB.', self.result()['message'])
        self.assertEqual(self.result()['state'], 'done')

    def test_the_list_is_there_before_setup_runs(self):
        """Setup reads it: Nextcloud stays closed."""
        self.photos_on_usb()
        self.assertEqual(self.replace(copies={'photos': USB_COPY}), 0)
        self.assertEqual(self.lists, [{'photos': 'waiting', 'cloud': 'waiting'}])
        self.assertEqual((self.line('photos')['copy'], self.line('cloud')['copy']), (USB_COPY, None))
        self.assertIn('Your files come back next.', self.result()['message'])

    def photos_on_usb(self):
        self.backup(self.usb, {'20261101T030000Z': {'upload/amy/cat.jpg': b'cat'}})

    def test_what_has_no_backup_is_not_waited_for(self):
        """Films are in no backup, and without a USB backup drive nothing may still have the rest: so
        Nextcloud is not kept closed for good."""
        del self.config['photos']['external_backup_uuid']
        self.assertEqual(self.replace(), 0)
        self.assertEqual(restoring_list.read(self.state)['lines'], [])
        self.assertNotIn('come back', self.result()['message'])

    def test_an_extra_drive_keeps_its_name(self):
        self.plug_in('media')
        self.lose('d3')
        self.config['storage']['d3']['added'] = True
        self.assertEqual(self.replace('d3'), 0)
        self.assertEqual(self.config['storage']['d3'], {'uuid': 'new-uuid', 'fstype': 'ext4', 'added': True})
        self.assertEqual(self.config['locations']['music'], 'd3')

    def test_an_empty_linux_filesystem_is_used_as_it_is(self):
        self.new = {**self.new, 'children': [part('sde1', fstype='xfs', uuid='x-1', size=8 * 10**12)]}
        empty = self.root / 'empty'
        (empty / 'lost+found').mkdir(parents=True)
        self.inside = {'/dev/sde1': empty}
        with mock.patch.object(storage_jobs, 'erase', side_effect=AssertionError('erased')):
            self.assertEqual(self.replace(), 0)
        self.assertEqual(self.config['storage']['media_hdd'], {'uuid': 'x-1', 'fstype': 'xfs'})

    def test_a_linux_filesystem_with_files_or_that_does_not_open_is_erased(self):
        self.new = {**self.new, 'children': [part('sde1', fstype='ext4', uuid='x-1', size=8 * 10**12)]}
        self.write(self.root / 'full/a.txt', b'a')
        self.inside = {'/dev/sde1': self.root / 'full'}
        self.assertEqual(self.replace(), 0)
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-uuid')

    def test_what_was_kept_for_the_lost_drive_is_forgotten(self):
        """A new disk with its name never gets it."""
        media, state = self.root / 'media', self.state
        old = str(media / 'nekoserver-old-music-aaaaaaaaaaaaaaaa')
        other = str(self.root / 'ssd/nekoserver-old-music-bbbbbbbbbbbbbbbb')
        storage_jobs.wait_for(state, {'job': 'retire', 'kind': 'music', 'here': 'media', 'id': 'a' * 16})
        storage_jobs.wait_for(state, {'job': 'retire', 'kind': 'photos', 'here': 'd3', 'id': 'b' * 16})
        storage_jobs.kept_save(state, [{'path': old}, {'path': other}])
        for path in (old, other):
            storage_jobs.note_newer(state, path)
            storage_jobs.write_state(f'old-music-{path[-16:]}.json', {'path': path, 'names': []}, state)
        self.write(Path(other) / 'a.mp3', b'a')
        self.unplug('d3')
        self.assertEqual(self.replace(), 0)
        self.assertEqual([e['here'] for e in storage_jobs.waiting(state)], ['d3'])
        self.assertEqual([e['path'] for e in storage_jobs.kept_entries(state)], [other])
        self.assertEqual(storage_jobs.newer_copies(state), {other})
        self.assertEqual([p.name for p in state.glob('old-*.json')], ['old-music-bbbbbbbbbbbbbbbb.json'])

    def test_media_folders_made_on_it_are_made_again(self):
        self.lose('d3')
        path = self.root / 'drives/d3/media/tv'
        inside = self.root / 'new-disk'
        inside.mkdir()
        self.inside = {'/dev/disk/by-uuid/new-uuid': inside}
        with (
            mock.patch('existing_media.extras', return_value=[{'path': str(path), 'made': 'd3'}, {'path': '/mnt/x'}]),
            mock.patch.object(lost_drive, 'ensure_directory', lambda folder, *_: folder.mkdir(exist_ok=True)),
        ):
            self.assertEqual(self.replace('d3'), 0)
        self.assertTrue((inside / 'media/tv').is_dir())

    def test_a_setup_step_that_waits_for_the_files_does_not_stop_it(self):
        self.setup_fails = 'Immich did not start'
        self.passed('storage', 'capacity', 'docker')
        self.assertEqual(self.replace(), 0)
        self.assertEqual(self.result()['state'], 'done')

    def test_setup_that_does_not_open_the_new_drive_waits_for_retry(self):
        self.setup_fails = 'The drive did not open. Nothing was changed.'
        self.assertEqual(self.replace(), 1)
        self.assertEqual(self.result()['state'], 'failed')
        self.assertTrue(storage_jobs.read_state('journal.json', self.state)['committed'])
        self.setup_fails = None
        self.assertEqual(self.resume(), 0)
        self.assertEqual(self.result()['state'], 'resumed')

    def passed(self, *steps):
        lines = [f'{storage_jobs.PASSED} {step}' for step in steps] + [storage_jobs.LOG_FINISHED]
        (self.state / 'setup-0123456789abcdef.log').write_text('\n'.join(lines))


class StoppedMoveTests(LostDrive):
    """A move stopped half way because its drive went, and the drive is then lost for good."""

    def stopped_move(self, here, to):
        journal = {
            'id': 'c' * 16,
            'job': 'move',
            'phase': 'copy',
            'committed': False,
            'request': {'id': 'c' * 16, 'job': 'move', 'kind': 'music', 'to': to},
            'undo': {'here': here, 'to': to, 'staging': str(self.root / 'media/nekoserver-new-music-cccccccccccccccc')},
        }
        storage_jobs.write_state('journal.json', journal, self.state)

    def test_one_button_ends_the_move_and_replaces_the_drive(self):
        self.stopped_move('d3', 'media')
        self.assertEqual(self.replace(), 0)
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-uuid')
        self.assertIsNone(storage_jobs.read_state('journal.json', self.state))

    def test_it_is_not_ended_for_a_request_that_is_refused(self):
        self.stopped_move('d3', 'media')
        self.assertEqual(self.replace(gone_ok=False), 1)
        self.assertEqual(storage_jobs.read_state('journal.json', self.state)['job'], 'move')

    def test_a_change_that_does_not_need_the_lost_drive_is_finished_first(self):
        self.stopped_move('ssd', 'd3')
        self.assertEqual(self.replace(), 1)
        self.assertIn('not finished yet', self.result()['message'])
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], OLD_UUID)


class PowerCutTests(LostDrive):
    def cut(self, at, **fields):
        self.cut_at = at
        with self.assertRaises(PowerCut):
            self.replace(**fields)
        self.cut_at = None

    def test_before_the_filesystem_was_made_the_disk_is_offered_again(self):
        for at in ('erase', 'partition', 'before mkfs'):
            with self.subTest(at):
                self.cut(at)
                self.resume()
                self.assertEqual(self.result()['state'], 'undone')
                self.assertIn('choose it again', self.result()['message'])
                self.assertEqual(self.config['storage']['media_hdd'], {'uuid': OLD_UUID})
                self.assertEqual(restoring_list.read(self.state)['lines'], [])
        self.assertEqual(self.replace(), 0)

    def test_after_it_was_made_the_drive_takes_its_place_and_is_never_erased_again(self):
        self.known()
        self.cut('format')
        with mock.patch.object(storage_jobs, 'erase', side_effect=AssertionError('erased twice')):
            self.assertEqual(self.resume(), 0)
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-uuid')
        self.assertEqual(self.config['replaced_drives'][OLD_UUID]['disks'][0]['serial'], 'WD-OLD1')
        self.assertEqual(self.lists, [{'photos': 'waiting', 'cloud': 'waiting'}])

    def test_in_the_commit_in_the_list_and_in_setup_it_is_finished(self):
        for owner, name in (
            (storage_jobs.Job, 'save_settings'),
            (restoring_list, 'begin'),
            (lost_drive, 'forget'),
            (storage_jobs, 'setup_again'),
        ):
            with self.subTest(name):
                self.config['storage']['media_hdd'] = {'uuid': OLD_UUID}
                self.lose('media')
                self.lists.clear()
                with mock.patch.object(owner, name, side_effect=PowerCut), self.assertRaises(PowerCut):
                    self.replace()
                self.assertEqual(self.resume(), 0)
                self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-uuid')
                self.assertEqual(self.lists, [{'photos': 'waiting', 'cloud': 'waiting'}])
                self.assertIsNone(storage_jobs.read_state('journal.json', self.state))


class OldDriveTests(LostDrive):
    """The old drive connected again, after its place was taken."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.replace(), 0)
        self.new = disk('sdf', serial='WD-OLD4T2K', size=self.new['size'], children=[self.filesystem()])

    def filesystem(self):
        return part('sdf1', fstype='ext4', uuid=OLD_UUID, size=4 * 10**12)

    def entry(self):
        [row] = storage_jobs.describe(dict(self.world(), named=storage_jobs.settings_uuids(self.config)))
        return storage_jobs.disk_entry(self.config, row, 0, [])

    def use(self, how, **fields):
        self.page_showed(self.new)
        row = storage_jobs.describe(dict(self.world(), named={}))[0]
        asked = {key: row[key] for key in ('by_id', 'serial', 'size_bytes')}
        return self.run_job('use', how=how, disk=asked, **fields)

    def test_its_card_knows_it_and_offers_it_as_an_extra_drive(self):
        entry = self.entry()
        self.assertEqual((entry['replaced']['place'], entry['offer']), ('media', 'take_over'))
        self.assertEqual(self.use('take_over'), 0)
        self.assertEqual(self.config['storage']['d4']['uuid'], OLD_UUID)
        self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'new-uuid')
        self.assertIsNone(self.entry()['replaced'], 'an Extra drive in use is said as that')

    def test_erasing_it_needs_one_more_tick(self):
        confirm = storage_jobs.confirm_words({'size_bytes': self.new['size'], 'serial': 'WD-OLD4T2K'})
        self.assertEqual(self.use('erase', confirm=confirm), 1)
        self.assertIn('This is a drive you replaced', self.result()['message'])
        # Its backups do not stop it: the tick is about them too.
        self.write(self.root / 'old/backups/monthly/x', b'x')
        self.inside = {'/dev/sdf1': self.root / 'old'}
        with mock.patch.object(storage_jobs, 'erase', self.any_erase):
            self.assertEqual(self.use('erase', confirm=confirm, replaced_ok=True), 0)

    def any_erase(self, *_, journal, **__):
        journal({'phase': 'format', 'uuid': 'fresh', 'partuuid': 'p'})

    def test_an_older_settings_file_never_brings_it_back_into_its_place(self):
        record = self.state / 'places.json'
        older = {**self.config, 'storage': {**self.config['storage'], 'media_hdd': {'uuid': OLD_UUID}}}
        del older['replaced_drives']
        now, line = neko_common.current_places(older, record)
        self.assertEqual(now['storage']['media_hdd'], {'uuid': 'new-uuid', 'fstype': 'ext4'})
        self.assertIn('leaves the old one alone', line)
        self.assertEqual(neko_common.current_places(now, record), (now, None))

    def test_replaced_twice_the_newest_drive_is_the_one(self):
        third = {'uuid': 'third', 'fstype': 'ext4'}
        replaced = {**self.config['replaced_drives'], 'new-uuid': {'place': 'media', 'by': third}}
        older = {'storage': {'media_hdd': {'uuid': OLD_UUID}, 'data_ssd': {'uuid': 'ssd-1'}}}
        now = neko_common.with_replaced_drives(older, replaced)
        self.assertEqual(now['storage']['media_hdd'], third)
        # The same old drive chosen for the apps since: its place there is its own.
        apps = {'storage': {'media_hdd': third, 'data_ssd': {'uuid': OLD_UUID}}}
        self.assertEqual(neko_common.with_replaced_drives(apps, replaced)['storage']['data_ssd']['uuid'], OLD_UUID)

    def test_chosen_again_in_setup_it_is_no_replaced_drive_any_more(self):
        neko_common.taken_back(self.config, OLD_UUID)
        self.assertEqual(self.config['replaced_drives'], {})
        self.assertNotIn('replaced_drives', neko_common.places_of(self.config))


if __name__ == '__main__':
    unittest.main()
