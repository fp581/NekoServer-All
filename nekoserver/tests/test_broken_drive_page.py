"""The page about a broken or missing drive (app.js renderBroken; broken_drive.rs gives
`lost_drives`): the harmless steps first, what was on it, only copies NekoServer knows of,
and the ways on to setup, the Restore page, the recovery menu and Family Nest."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import time
import unittest

from test_dashboard_page import NODE, page
from test_drives_page import drives
from test_failed_drive_page import RED, mirror

NOW = time.time()
WEEK = 7 * 86400
BUTTON = 'This drive is broken or lost…'
CHECK = 'Check these backups'
USB = {'on': 'usb', 'at': NOW - WEEK, 'here': False}
NO_COPY = 'NekoServer knows of no copy of these files.'
SETUP = 'sudo bash install.sh'


def kind(name, words, *copies, **more):
    return {
        'kind': name,
        'words': words,
        'bytes': 612e9,
        'measured_at': NOW - WEEK,
        'folder': '/mnt/nekoserver-media/' + name,
        'copies': list(copies),
        **more,
    }


PHOTOS, CLOUD = kind('photos', 'Photos', USB), kind('cloud', 'Nextcloud files', USB)
FILMS, BACKUPS = kind('movies', 'Films and shows'), kind('backups', 'Backups')


def lost(**more):
    """The media drive gone, with photos, Nextcloud's files, films and the backups on it."""
    return {
        'id': 'media_hdd',
        'name': 'Media drive',
        'state': 'missing',
        'since': NOW - 3600,
        'disks': [RED],
        'kinds': [PHOTOS, CLOUD, FILMS, BACKUPS],
        'apps': [],
        'app_copies': [],
        'safe': [{'words': 'Music', 'drive': 'Extra drive d3'}],
        'reports': True,
        **more,
    }


def extra(**more):
    return lost(**{'id': 'd3', 'name': 'Extra drive d3', 'kinds': [PHOTOS], **more})


def shown(*rows, found=None, status=None, **more):
    reading = {'generated_at': NOW, 'storage': [], 'arrays': [], 'backups': [], **(status or {}), 'lost_drives': rows}
    [said] = page(('brokenFlow', {'status': reading, 'found': found, **more}))
    # A size keeps its unit on its line (bytes in app.js).
    return {**said, 'page': said['page'].replace(' ', ' ')}


def keys(said):
    return [key for key, _ in said['controls']]


def looked(*kinds, usb=True):
    """What the Restore page's own look found."""
    return {'state': 'done', 'at': time.time() - 120, 'usb': usb, 'kinds': list(kinds)}


@unittest.skipUnless(NODE, 'node is not installed')
class LostMediaDriveTests(unittest.TestCase):
    def test_the_harmless_steps_come_before_anything_about_a_new_drive(self):
        said = shown(lost())['page']
        order = (
            'Media drive is not connected',
            'WDC WD40EFRX, 4.0 TB, serial number WD-WCC7K1234567',
            'First, check that it is really broken',
            'This does not mean that your files are gone.',
            'Shut your server down.',
            'your apps start by themselves, and you do not have to restore anything.',
            'A repair company may still be able to read it.',
            'What was on it, and what can come back',
            'Put in a new drive',
            'Only do this when the old drive is broken or lost for good.',
            'Setup never erases a drive.',
            'Get your files back',
            'A restore never replaces a file you have now.',
        )
        places = [said.index(words) for words in order]
        self.assertEqual(places, sorted(places))
        self.assertIn('Music (Extra drive d3)', said)
        self.assertNotIn('sees this drive', said)

    def test_no_button_of_the_page_changes_a_drive(self):
        said = shown(lost(), extra(apps=['Immich']), status={'backups': [{'id': 'external', 'status': 'pass'}]})
        allowed = ('broken-look', 'broken-restore', 'broken-drives', 'broken-media', 'broken-nest', 'copy')
        for key in keys(said):
            self.assertTrue(key.startswith(allowed), key)
        # The one request it can make is the Restore page's look, which only reads.
        pressed = shown(lost(), steps=['broken-look:media_hdd'])
        self.assertEqual(pressed['asked'], [{'job': 'look'}])

    def test_a_backup_is_said_by_its_record_until_it_was_looked_at(self):
        said = shown(lost())['page']
        self.assertIn('The weekly copy to the USB backup drive last finished on', said)
        self.assertIn('Connect that drive, so NekoServer can look on it.', said)
        self.assertIn('Phones may still have them.', said)
        self.assertNotIn('Checked', said)
        here = shown(lost(kinds=[kind('photos', 'Photos', {**USB, 'here': True})]))['page']
        self.assertIn('NekoServer has not looked on it yet.', here)

        photos = {'kind': 'photos', 'places': [{'place': 'usb', 'date': '2026-12-27 03:10'}]}
        found = looked(photos, {'kind': 'cloud', 'places': []})
        checked = shown(lost(), found=found)['page']
        self.assertIn('Checked 2 min ago: the newest backup on the USB backup drive is from 2026-12-27 03:10.', checked)
        self.assertIn('the USB backup drive holds no backup of these files.', checked)
        self.assertNotIn('last finished on', checked)
        # The names of a look are for the person with the PIN, and a look without the USB
        # backup drive says nothing of it.
        self.assertNotIn('Checked', shown(lost(), found=found, signedIn=False)['page'])
        away = shown(lost(), found=looked(usb=False))['page']
        self.assertNotIn('Checked', away)
        self.assertIn('last finished on', away)

    def test_what_has_no_copy_is_said_so_and_a_repair_company_is_named_for_photos(self):
        said = shown(lost(kinds=[FILMS]))['page']
        self.assertIn(NO_COPY, said)
        self.assertNotIn('ask a repair company', said)
        self.assertIn('NekoServer knows of no backup to restore here.', said)
        said = shown(lost(kinds=[kind('photos', 'Photos')]))['page']
        self.assertIn(NO_COPY + ' Before you give this drive up, ask a repair company', said)
        self.assertNotIn('Photos and videos (Immich)', said)

    def test_each_kind_of_copy_is_said_as_far_as_it_is_known(self):
        nest = {'on': 'nest', 'at': NOW - WEEK, 'from': 'Mum'}
        cards = {'on': 'cards', 'at': NOW - WEEK}
        archive = {'on': 'server', 'at': None, 'drive': 'Extra drive d4'}
        said = shown(lost(kinds=[kind('photos', 'Photos', archive, nest, cards)]))
        for words in (
            'The weekly photo copy on Extra drive d4 was last updated on a date NekoServer does not know.',
            'The Family Nest of Mum has a backup of this folder from',
            'so it can take a day or more',
            'NekoServer cannot tell which of these files are on them.',
            'then “From backup cards”',
        ):
            self.assertIn(words, said['page'])
        self.assertIn('broken-nest', keys(said))

    def test_the_restore_page_opens_with_the_kind_chosen(self):
        said = shown(lost(), steps=['broken-restore:cloud'])
        self.assertEqual((said['led'], said['chosen']), ('#restore', 'cloud'))

    def test_the_page_is_read_without_the_pin_and_without_the_control_service(self):
        signed_out = shown(lost(), signedIn=False)
        self.assertIn('Put in a new drive', signed_out['page'])
        away = shown(lost(), controlError='E21')
        self.assertIn('Put in a new drive', away['page'])
        self.assertNotIn('broken-look:media_hdd', keys(away))

    def test_a_drive_that_was_never_noted_is_not_named(self):
        said = shown(lost(disks=[]))['page']
        self.assertIn('NekoServer did not note the make and serial number of this drive', said)
        self.assertNotIn('printed on the drive’s label', said)

    def test_a_drive_the_server_sees_is_checked_before_it_is_replaced(self):
        said = shown(lost(disks=[{**RED, 'answers': True}]))['page']
        self.assertIn('Your server sees this drive, but cannot open the files on it.', said)
        self.assertIn('The check changes nothing on the drive.', said)


@unittest.skipUnless(NODE, 'node is not installed')
class OtherLostDrivesTests(unittest.TestCase):
    def test_the_apps_drive_says_what_cannot_be_told_without_it(self):
        nightly = {'on': 'server', 'at': NOW - 86400, 'drive': 'Media drive'}
        apps = lost(
            id='data_ssd',
            name='Apps drive',
            kinds=[],
            apps=['Immich', 'Nextcloud'],
            app_copies=[nightly],
            reports=False,
        )
        said = shown(apps)
        for words in (
            'The newest nightly backup of the app settings on Media drive is from',
            'because its records are on the Apps drive.',
            'You use Immich, so read the guide below before you run setup.',
            'pause the sync in the Nextcloud app’s menu',
            'it asks whether to bring Nextcloud back',
        ):
            self.assertIn(words, said['page'])
        self.assertNotIn(CHECK, said['page'])
        self.assertIn('broken-restore:passwords', keys(said))
        self.assertNotIn(NO_COPY, said['page'])

    def test_an_extra_drive_with_files_is_replaced_in_setup(self):
        old = {'on': 'old', 'at': NOW - WEEK, 'drive': 'Media drive'}
        said = shown(extra(kinds=[kind('photos', 'Photos', old)]))['page']
        self.assertIn('NekoServer uses it as before', said)
        self.assertIn('An older copy, left by a move, is on Media drive.', said)
        self.assertIn('There may be a quicker way', said)
        self.assertIn('Setup says that the old drive is not connected', said)

    def test_an_extra_drive_with_only_made_folders_is_given_up_on_the_dashboard(self):
        folder = '/mnt/nekoserver-drives/d3/media/music'
        made = {'kind': 'music', 'words': 'Music', 'made': True, 'folder': folder, 'copies': []}
        said = shown(extra(kinds=[made]))
        self.assertIn('Music in ' + folder, said['page'])
        self.assertIn('only if you chose to back it up.', said['page'])
        self.assertIn('press Disconnect folder for each folder', said['page'])
        self.assertNotIn('Setup says', said['page'])
        self.assertIn('broken-media', keys(said))

    def test_a_drive_in_a_network_storage_box_is_not_replaced_from_here(self):
        said = shown(lost(state='nas'))['page']
        self.assertIn('This drive is in your network storage box', said)
        self.assertNotIn('Shut your server down', said)
        self.assertNotIn('Put in a new drive', said)

    def test_a_replaced_drive_keeps_the_way_to_its_files(self):
        said = shown(lost(state='replaced', replaced_at=NOW - 86400))
        self.assertIn('Bring back what was on the old drive (Media drive)', said['page'])
        self.assertIn('NekoServer stopped using this drive on', said['page'])
        for words in ('Shut your server down', 'Put in a new drive', 'Do this once the new drive is set up'):
            self.assertNotIn(words, said['page'])
        self.assertIn('broken-restore:cloud', keys(said))

    def test_two_lost_drives_are_taken_one_after_the_other(self):
        said = shown(lost(), extra())['page']
        self.assertIn('More than one drive is not connected.', said)
        self.assertLess(said.index('Media drive is not connected'), said.index('Extra drive d3 is not connected'))

    def test_what_is_not_lost_is_said_so(self):
        status = {
            'arrays': [mirror(failed=[RED])],
            'storage': [{'id': 'd3', 'name': 'Extra drive d3', 'status': 'mounted', 'smart': {'status': 'fail'}}],
            'backups': [{'id': 'external', 'status': 'pass'}],
        }
        said = shown(status=status)['page']
        for words in (
            'There is nothing to do here.',
            'Your files are still there, on the drives that work.',
            'This drive still works, but it is failing. Copy your files off it now.',
            'Your files on the server are not affected.',
        ):
            self.assertIn(words, said)


@unittest.skipUnless(NODE, 'node is not installed')
class WaysToThePageTests(unittest.TestCase):
    """The button on the drive's card, without the PIN too; and none while nothing is lost."""

    def test_the_media_drives_card_leads_to_it(self):
        storage = [{'id': 'media_hdd', 'name': 'Media drive', 'status': 'missing'}]
        self.assertIn('broken:media_hdd', keys(drives({'storage': storage, 'lost_drives': [lost()]})))
        self.assertNotIn('broken:media_hdd', keys(drives({'storage': storage})))

    def test_an_extra_drives_card_leads_to_it_in_place_of_a_move_that_cannot_be_made(self):
        why = 'Everything in Photos is on this drive.'
        away = [{'drive': 'd3', 'drive_words': 'Extra drive d3', 'can_release': False, 'why_not': why}]
        said = drives({'lost_drives': [extra()]}, {'away': away})
        self.assertIn('broken:d3', keys(said))
        self.assertNotIn(why, said['page'])
        self.assertIn(why, drives(look={'away': away})['page'])

    def test_files_spread_without_a_second_copy_lead_to_it(self):
        row = mirror(failed=[RED], no_copies=True)
        said = drives({'arrays': [row], 'lost_drives': [lost(state='array', array='md-md0')]})
        self.assertIn('broken:media_hdd', keys(said))
        self.assertNotIn('broken:media_hdd', keys(drives({'arrays': [row]})))

    def test_a_replaced_drive_has_a_card_of_its_own(self):
        said = drives({'lost_drives': [lost(state='replaced', replaced_at=NOW)]})
        self.assertIn('broken:replaced-media_hdd', keys(said))
        self.assertNotIn('broken:media_hdd', keys(said))


if __name__ == '__main__':
    unittest.main()
