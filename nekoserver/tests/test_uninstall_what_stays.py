"""How a removal ends when something the person chose to delete is still there: each drive that
was not connected is named, with what to do about it, and the end never says the removal is
complete then. The folders the recovery menu made are named too."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import neko_common  # noqa: E402
import uninstaller  # noqa: E402
from modules import storage  # noqa: E402
from test_uninstaller import REAL_REMOVE, SETTINGS, FakeSystem  # noqa: E402

MEDIA, USB, APPS = '/mnt/nekoserver-media', '/mnt/nekoserver-photos', '/srv/nekoserver'
D3 = '/mnt/nekoserver-drives/d3'
ONE = '/mnt/nekoserver-drives/one'
FILM = MEDIA + '/library/movies/film.mkv'
PASSWORDS = '/root/nekoserver-passwords-20261227-101500'
ALL = 'all'
KEEP_FILES = ''
COMPLETE = uninstaller.REMOVAL_COMPLETE + ' ' + uninstaller.PACKAGES_LEFT
NOTHING_HERE = 'nothing of this is on this server'


class EndTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.system = FakeSystem(tmp.name).populate()
        self.settings = copy.deepcopy(SETTINGS)
        self.settings_after = self.settings  # what the uninstaller would find, run again

    def disconnect(self, folder):
        """The drive is not there: nothing is mounted at its folder, which is empty."""
        self.system.drives.pop(folder, None)
        (self.system.root / folder.lstrip('/')).rename(self.system.root / 'unplugged')
        self.system.write(folder + '/.closed')
        (self.system.root / folder.lstrip('/') / '.closed').unlink()

    def connect(self, folder, uuid):
        place = self.system.root / folder.lstrip('/')
        place.rmdir()
        (self.system.root / 'unplugged').rename(place)
        self.system.drives[folder] = uuid

    def exists(self, path):
        return (self.system.root / path.lstrip('/')).exists()

    def call(self, argv, timeout=0):
        """FakeSystem's, but an unmounted drive takes its files with it, as a real one does."""
        if argv[0] == 'umount':
            place = self.system.root / argv[1].lstrip('/')
            place.rename(self.system.root / ('unmounted-' + place.name))
            place.mkdir()
        return self.system.call(argv, timeout)

    def remove(self, plan, chosen, out):
        return REAL_REMOVE(
            plan,
            chosen,
            run=self.system.run,
            out=out,
            root=self.system.root,
            call=self.call,
            sleep=lambda seconds: None,
            reconcile=lambda: None,
        )

    def end(self, *switched):
        """The lines after the removal itself: the person switches these choices, then confirms."""
        plan = self.system.plan(settings=self.settings)
        answers = [*switched, '', 'yes']
        shown = []

        def ask(prompt=''):
            if answers:
                return answers.pop(0)
            return prompt.split('Type exactly  ')[1].split('  to go on')[0]

        def removed(plan, chosen, out):
            left = self.remove(plan, chosen, out)
            shown.clear()  # what comes after this is the end
            return left

        with (
            mock.patch.object(uninstaller.shutil, 'which', return_value='/usr/bin/x'),
            mock.patch.object(uninstaller, 'call', self.call),
            mock.patch.object(uninstaller, 'remove', removed),
            mock.patch.object(uninstaller, 'find_settings', return_value=(self.settings_after, 'the settings')),
            mock.patch('builtins.input', ask),
            mock.patch('builtins.print', lambda *a, sep=' ', **k: shown.extend(sep.join(map(str, a)).splitlines())),
        ):
            self.assertEqual(uninstaller.removal(plan), 0)
        return [line for line in shown if line]

    # ---- a drive that was not connected
    def test_a_missing_media_drive_is_named_when_its_files_were_chosen(self):
        self.disconnect(MEDIA)
        end = self.end(ALL)
        self.assertEqual(
            end[:5],
            [
                'NekoServer is removed from this server, but not everything you chose was deleted.',
                "This drive was not connected during the removal. NekoServer's files on it were not deleted, so they "
                'are still on that drive:',
                f'   - Media drive ({MEDIA})',
                'Before you give the drive away, erase it with the disk tool of your Linux (GNOME Disks, for example). '
                'That deletes everything on it, so first copy what you want to keep.',
                uninstaller.PACKAGES_LEFT,
            ],
        )
        self.assertNotIn(uninstaller.REMOVAL_COMPLETE, '\n'.join(end))
        self.assertTrue(self.exists('/unplugged/library/movies/film.mkv'))

    def test_a_missing_drive_is_no_matter_when_its_files_are_kept(self):
        self.disconnect(MEDIA)
        end = self.end()
        self.assertEqual(end[0], COMPLETE)
        self.assertNotIn(MEDIA, '\n'.join(end))

    def test_only_a_drive_that_holds_what_was_chosen_is_named(self):
        self.disconnect(MEDIA)
        self.assertEqual(self.end('3')[0], COMPLETE)  # the apps' data is on the apps drive

    def test_the_end_stays_as_it_was_with_every_drive_connected(self):
        self.assertEqual(
            self.end(ALL),
            [COMPLETE, f'This folder ({ROOT}) is yours to delete.'],
        )

    def test_several_missing_drives_are_all_named(self):
        self.settings['storage']['d3'] = {'uuid': 'eeee-5555', 'fstype': 'ext4'}
        self.settings['locations'] = {'movies': 'd3'}
        del self.system.drives[USB]
        end = self.end(ALL)
        self.assertEqual(end[1], uninstaller.FILES_NOT_DELETED[uninstaller.AWAY]['other'])
        self.assertEqual(end[2:4], [f'   - USB backup drive ({USB})', f'   - Extra drive d3 ({D3})'])
        self.assertEqual(end[4], uninstaller.ERASE_DRIVE['other'])

    def test_a_drive_that_is_connected_but_not_open_is_not_called_missing(self):
        del self.system.drives[USB]
        self.system.write('/dev/disk/by-uuid/dddd-4444')
        end = self.end(ALL)
        self.assertEqual(end[1], uninstaller.FILES_NOT_DELETED[uninstaller.CLOSED]['one'])
        self.assertEqual(end[2], f'   - USB backup drive ({USB})')

    def test_a_drive_the_settings_do_not_name_is_said(self):
        self.settings['photos'] = {}  # the record a fresh download reads has no USB drive
        end = self.end(ALL)
        self.assertEqual(end[0], uninstaller.REMOVAL_FILES_LEFT)
        self.assertEqual(end[1], uninstaller.FILES_NOT_DELETED[uninstaller.UNNAMED]['one'])

    def test_something_else_left_keeps_the_word_incomplete(self):
        self.disconnect(MEDIA)
        self.system.failing[('systemctl', 'unmask')] = (1, 'Access denied')
        end = self.end(ALL)
        self.assertIn(uninstaller.REMOVAL_INCOMPLETE, end)
        self.assertIn(f'   - Media drive ({MEDIA})', end)

    # ---- running the removal again
    def test_the_removal_can_run_again_while_the_drive_still_opens_at_start(self):
        self.disconnect(MEDIA)
        self.assertIn(uninstaller.CONNECT_AND_RUN_AGAIN['one'], self.end('5'))
        # And that is true: connected again, with NekoServer gone, its films go.
        self.connect(MEDIA, 'bbbb-2222')
        self.assertTrue(self.exists(FILM))
        self.assertEqual(self.end('5')[0], COMPLETE)
        self.assertFalse(self.exists(FILM))

    def test_it_is_not_offered_when_the_settings_went_with_nekoserver(self):
        self.disconnect(MEDIA)
        self.settings_after = {**self.settings, 'storage': {}}
        self.assertIn(uninstaller.ERASE_DRIVE['one'], self.end('5'))

    # ---- files that are not on a drive to erase
    def test_a_shared_folder_of_a_nas_is_never_a_drive_to_erase(self):
        self.settings['storage']['media_hdd']['network'] = {'transport': 'nfs', 'export': 'nas:/neko'}
        self.disconnect(MEDIA)
        end = self.end(ALL)
        self.assertIn('If the files in nas:/neko should go too, delete them on the NAS.', end)
        self.assertNotIn(uninstaller.ERASE_DRIVE['one'], end)

    def test_the_system_drive_is_never_one_to_erase(self):
        kept_in = storage.SYSTEM_FOLDERS['media_hdd']
        self.settings['storage']['media_hdd']['folder'] = kept_in
        self.disconnect(MEDIA)
        self.assertEqual(self.end(ALL)[0], COMPLETE)  # no such folder: nothing of it is left
        self.system = FakeSystem(tempfile.mkdtemp(dir=self.system.root)).populate()
        self.disconnect(MEDIA)
        self.system.write(kept_in + '/library/movies/film.mkv')
        end = self.end(ALL)
        self.assertIn(f'   - System drive ({kept_in})', end)
        self.assertIn(uninstaller.filled(uninstaller.DELETE_ON_SYSTEM_DRIVE, folder=kept_in), end)
        self.assertNotIn(uninstaller.ERASE_DRIVE['one'], end)

    def test_the_folders_on_the_system_drive_are_the_ones_setup_uses(self):
        self.assertEqual(list(uninstaller.ROLE_ON_SYSTEM.values()), list(storage.SYSTEM_FOLDERS.values()))
        self.assertEqual(set(uninstaller.LOCATION_DRIVES), set(neko_common.DRIVE_KEYS))

    def test_the_one_drive_of_both_roles_is_named_once(self):
        for key, folder in storage.SHARED_FOLDERS.items():
            self.settings['storage'][key].update(uuid='aaaa-1111', folder=folder)
        self.system.drives.pop(APPS)
        self.system.drives.pop(MEDIA)
        end = self.end(ALL)
        self.assertEqual(
            [line for line in end if 'both' in line], [f'   - Drive for both the apps and the media ({ONE})']
        )

    # ---- the plan
    def test_the_plan_says_the_drive_is_not_connected(self):
        self.disconnect(MEDIA)
        for key in ('photos', 'media', 'cloud'):
            said = self.system.plan(settings=self.settings).describe({key})
            self.assertIn(f'   - Media drive ({MEDIA}): not connected, so its files stay', said, key)
            self.assertNotIn(NOTHING_HERE, said, key)

    def test_the_plan_still_says_when_there_is_nothing(self):
        self.assertIn(NOTHING_HERE, self.system.plan(settings=self.settings).describe({'old'}))

    def test_a_dry_run_says_it_and_has_no_ending(self):
        self.disconnect(MEDIA)
        self.system.write(PASSWORDS + '/secrets/accounts/APP-CREDENTIALS.txt')
        shown = []
        plan = self.system.plan(settings=self.settings)
        self.assertEqual(uninstaller.dry_run({}, 'the settings', plan_of=lambda _: plan, out=shown.append), 0)
        text = '\n'.join(shown)
        self.assertIn(f'Media drive ({MEDIA}): not connected, so its files stay', text)
        for words in (uninstaller.REMOVAL_FILES_LEFT, uninstaller.REMOVAL_COMPLETE, uninstaller.RECOVERY_LEFT):
            self.assertNotIn(words, text)

    # ---- what the recovery menu made
    def test_the_restored_folders_are_named_and_stay(self):
        self.system.write(PASSWORDS + '/secrets/accounts/APP-CREDENTIALS.txt')
        self.system.write('/root/nekoserver-passwords-20261227-101500-INCOMPLETE.txt')
        self.system.write(MEDIA + '/restored/photos-20261227-101500/a.jpg')
        end = self.end(ALL)
        self.assertEqual(end[0], COMPLETE)
        start = end.index(uninstaller.RECOVERY_LEFT)
        self.assertEqual(
            end[start + 1 : start + 4],
            [
                f'   - {PASSWORDS}: a list of your app passwords, restored from a backup',
                f'   - {MEDIA}/restored, on the media drive: files restored from a backup',
                f'This folder ({ROOT}) is yours to delete.',
            ],
        )
        self.assertTrue(self.exists(PASSWORDS + '/secrets/accounts/APP-CREDENTIALS.txt'))
        self.assertTrue(self.exists('/unmounted-nekoserver-media/restored/photos-20261227-101500/a.jpg'))

    def test_nothing_is_said_without_such_folders(self):
        self.assertNotIn(uninstaller.RECOVERY_LEFT, self.end())


if __name__ == '__main__':
    unittest.main()
