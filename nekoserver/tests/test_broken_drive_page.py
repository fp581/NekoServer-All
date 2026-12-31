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
            'Connect a new drive with at least 1.4 TB of room, then press Scan for drives.',
        )
        places = [said.index(words) for words in order]
        self.assertEqual(places, sorted(places))
        self.assertIn('Music (Extra drive d3)', said)
        self.assertNotIn('sees this drive', said)

    def test_no_button_changes_a_drive_before_a_disk_is_chosen(self):
        said = shown(lost(), extra(apps=['Immich']), status={'backups': [{'id': 'external', 'status': 'pass'}]})
        allowed = (
            'broken-look',
            'broken-scan',
            'broken-restore',
            'broken-drives',
            'broken-media',
            'broken-nest',
            'copy',
        )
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
        self.assertNotIn('Connect that drive', checked)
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
        self.assertNotIn('restore my files', said)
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
        # A replaced drive's files are brought back from the nest's own page when they were not here.
        self.assertIn('broken-nest', keys(shown(lost(state='replaced', kinds=[kind('photos', 'Photos', nest)]))))

    def test_the_restore_page_opens_with_the_kind_chosen(self):
        said = shown(lost(apps=['Jellyfin']), steps=['broken-restore:cloud'])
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
            apps_back=[
                {'app': 'Immich', 'at': NOW - 86400, 'drive': 'Media drive'},
                {'app': 'Nextcloud', 'at': None, 'drive': 'Media drive'},
            ],
            safe=[{'words': 'Photos', 'drive': 'Media drive'}],
            reports=False,
        )
        said = shown(apps)
        for words in (
            'Your apps cannot run without this drive.',
            'Immich: settings, logins and database from',
            'Nextcloud: NekoServer finds no backup of it on Media drive.',
            'It has not looked into them',
            'so they are still there: Photos (Media drive).',
            'because its records are on the Apps drive.',
            'You use Immich, so read the guide below before you run setup.',
            'pause the sync in the Nextcloud app’s menu',
            'it asks whether to bring Nextcloud back',
        ):
            self.assertIn(words, said['page'])
        self.assertNotIn(CHECK, said['page'])
        self.assertIn('broken-restore:passwords', keys(said))
        self.assertFalse([key for key in keys(said) if key.startswith(('broken-replace', 'broken-scan'))])
        self.assertNotIn(NO_COPY, said['page'])

    def test_an_extra_drive_with_apps_settings_is_replaced_in_setup(self):
        old = {'on': 'old', 'at': NOW - WEEK, 'drive': 'Media drive'}
        said = shown(extra(kinds=[kind('photos', 'Photos', old)], apps=['Immich']))['page']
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


BLANK = {'by_id': 'ata-NEW', 'serial': 'WD-NEW4T2K', 'size_bytes': 8e12, 'model': 'WDC WD80EFZX', 'role': 'none'}
SCANNED = {
    **{key: BLANK[key] for key in ('by_id', 'serial', 'size_bytes', 'model')},
    'offer': 'erase',
    'refused': None,
    'blank': True,
    'on_it': 'Nothing: the disk is blank.',
    'confirm_words': '8 TB 4T2K',
}
USB_BACKUPS = {
    'place': 'usb',
    'date': '2026-12-27 03:10',
    'backups': [
        {'id': 'usb:20261227T030000Z.json.gz', 'words': 'As of the last backup'},
        {'id': 'usb:20261220T030000Z.json.gz', 'words': 'As of the backup of 2026-12-20 03:10'},
    ],
}
NEST = {'on': 'nest', 'nest': 'n2', 'snapshot': 'ab12', 'at': NOW - WEEK, 'from': 'Mum'}


def answer(disks=(SCANNED,), job=None, **more):
    """storage-state's answer."""
    look = {'disks': list(disks), 'away': []}
    return {'ok': True, 'looked_at': NOW, 'look': look, 'storage_job': job or {}, **more}


@unittest.skipUnless(NODE, 'node is not installed')
class NewDriveTests(unittest.TestCase):
    """The new drive put in from the page: which disks, which backups, and what is confirmed."""

    def page(self, row=None, disks=(SCANNED,), found=None, steps=(), **more):
        row = row or lost(uuid='u-hdd')
        status = {'disks': [BLANK], **more.pop('status', {})}
        return shown(row, status=status, drives=answer(disks), found=found, steps=list(steps), **more)

    BOTH = looked({'kind': 'photos', 'places': [USB_BACKUPS]}, {'kind': 'cloud', 'places': [USB_BACKUPS]})
    CONFIRMED = (
        ['tick', 'The old drive is broken or lost for good.'],
        ['type', 'drive-confirm', '8 tb 4t2k'],
        ['type', 'drive-pin', '123456'],
        ['submit'],
    )

    def test_the_new_drive_is_erased_and_the_newest_backups_come_back(self):
        said = self.page(found=self.BOTH, steps=['broken-replace:ata-NEW'])
        self.assertEqual(said['title'], 'Permanently erase WDC WD80EFZX, 8.0\xa0TB, and use it as the new Media drive?')
        for words in (
            'This permanently erases everything on this disk. You cannot undo it.',
            'Then NekoServer brings back Photos and Nextcloud files.',
            'Keep the USB backup drive connected until your files are back.',
            'The old drive is not used any more, even if you connect it again. NekoServer changes nothing on it.',
        ):
            self.assertIn(words, said['window'])
        self.assertIn('Erase and restore', [words for words, _ in said['windowButtons']])
        [[path, body]] = self.page(found=self.BOTH, steps=['broken-replace:ata-NEW', *self.CONFIRMED])['sent']
        self.assertEqual(path, '/api/control/drive-replace-lost')
        usb = {'on': 'backup', 'id': 'usb:20261227T030000Z.json.gz'}
        self.assertEqual(
            {key: body[key] for key in ('place', 'uuid', 'disk', 'serial', 'copies', 'gone_ok', 'confirm', 'pin')},
            {
                'place': 'media',
                'uuid': 'u-hdd',
                'disk': 'ata-NEW',
                'serial': 'WD-NEW4T2K',
                'copies': {'photos': usb, 'cloud': usb},
                'gone_ok': True,
                'confirm': '8 tb 4t2k',
                'pin': '123456',
            },
        )
        self.assertNotIn('plain_ok', body)

    def test_nothing_is_sent_without_the_tick_the_words_and_the_pin(self):
        for left_out in range(3):
            steps = [step for n, step in enumerate(self.CONFIRMED) if n != left_out]
            said = self.page(found=self.BOTH, steps=['broken-replace:ata-NEW', *steps])
            self.assertEqual(said['sent'], [], self.CONFIRMED[left_out])

    def test_another_backup_or_none_can_be_chosen(self):
        older = 'backup · usb:20261220T030000Z.json.gz'
        steps = [['broken-copy:photos', older], ['broken-copy:cloud', ''], 'broken-replace:ata-NEW', *self.CONFIRMED]
        [[_, body]] = self.page(found=self.BOTH, steps=steps)['sent']
        self.assertEqual(body['copies'], {'photos': {'on': 'backup', 'id': 'usb:20261220T030000Z.json.gz'}})

    def test_without_the_usb_drive_it_is_used_without_restoring_yet(self):
        said = self.page()
        self.assertIn('Erase it and use it without restoring yet', said['page'])
        self.assertNotIn('Erase it and restore my files', said['page'])
        self.assertIn('Connect that drive and press Check these backups', said['page'])
        [[_, body]] = self.page(steps=['broken-replace:ata-NEW', *self.CONFIRMED])['sent']
        self.assertEqual(body['copies'], {})

    def test_from_a_family_nest(self):
        row = lost(uuid='u-hdd', kinds=[kind('photos', 'Photos', NEST)])
        said = self.page(row, steps=['broken-replace:ata-NEW'])
        self.assertIn('so that can take a day or more', said['window'])
        [[_, body]] = self.page(row, steps=['broken-replace:ata-NEW', *self.CONFIRMED])['sent']
        self.assertEqual(body['copies'], {'photos': {'on': 'nest', 'nest': 'n2', 'snapshot': 'ab12'}})

    def test_the_nightly_music_backup(self):
        music = kind('music', 'Music', {'on': 'server', 'at': NOW - 86400, 'drive': 'Media drive'})
        row = extra(uuid='u-d3', kinds=[music])
        [[_, body]] = self.page(row, steps=['broken-replace:ata-NEW', *self.CONFIRMED])['sent']
        self.assertEqual((body['place'], body['copies']), ('d3', {'music': {'on': 'backup', 'id': 'hdd:newest'}}))

    def test_an_encrypted_drive_and_one_replaced_earlier_have_ticks_of_their_own(self):
        row, disk = lost(uuid='u-hdd', encrypted=True), {**SCANNED, 'replaced': {'place': 'd3', 'at': NOW}}
        press = 'broken-replace:ata-NEW'
        self.assertEqual(self.page(row, [disk], steps=[press, *self.CONFIRMED])['sent'], [])
        ticks = [
            ['tick', 'I understand that the new drive will not be encrypted.'],
            ['tick', 'This is a drive I replaced.'],
        ]
        [[_, body]] = self.page(row, [disk], steps=[press, *ticks, *self.CONFIRMED])['sent']
        self.assertEqual((body['plain_ok'], body['replaced_ok']), (True, True))

    def test_a_disk_that_may_not_be_used_says_why_and_has_no_button(self):
        refused = {**SCANNED, 'refused': {'code': 'offline_backup', 'words': 'It is your USB backup drive.'}}
        said = self.page(disks=[refused])
        self.assertIn('It is your USB backup drive.', said['page'])
        self.assertNotIn('broken-replace:ata-NEW', keys(said))
        self.assertIn('has not scanned this disk yet', self.page(disks=[])['page'])

    def test_signed_out_no_disk_is_offered(self):
        said = self.page(signedIn=False)
        self.assertNotIn('broken-replace:ata-NEW', keys(said))
        self.assertIn('Unlock drives', said['page'])

    def test_nothing_is_offered_while_a_change_is_at_work(self):
        said = shown(lost(uuid='u'), status={'disks': [BLANK]}, drives=answer(job={'working': True, 'result': {}}))
        self.assertIn(['broken-replace:ata-NEW', True], said['controls'])


def line(name, state, words='Photos', **more):
    return {'kind': name, 'state': state, 'words': words, 'copy': {'on': 'backup', 'id': 'usb:newest'}, **more}


@unittest.skipUnless(NODE, 'node is not installed')
class ComingBackTests(unittest.TestCase):
    """The list of what comes back, after the drive was replaced."""

    def page(self, *lines, job=None, names=None, steps=(), found=None, **more):
        restoring = more.pop('restoring', {'lines': list(lines)})
        drives = answer(job=job, restoring=restoring, not_restored=names or {})
        row = lost(state='replaced', replaced_at=NOW, uuid='u')
        return shown(row, drives=drives, steps=list(steps), found=found, status={'restoring': restoring}, **more)

    def test_each_line_says_how_far_it_is(self):
        progress = {'bytes_done': 214e9, 'bytes_total': 590e9}
        said = self.page(
            line('photos', 'copying'),
            line('cloud', 'waiting', 'Nextcloud files'),
            job={'working': True, 'result': {'id': 'a'}, 'progress': progress},
        )
        for words in (
            'Your files are coming back',
            '214 GB of 590 GB',
            'Immich cannot start before its photos are back. That is expected.',
            'Nextcloud stays closed until its files are back',
            'Next',
            'You can close this page.',
        ):
            self.assertIn(words, said['page'])
        # The steps to do it by hand are not said beside it.
        self.assertNotIn('Bring back what was on the old drive', said['page'])
        self.assertFalse([key for key in keys(said) if key.startswith('broken-again')])

    def test_the_end_says_what_is_back_and_what_is_missing(self):
        done = line('photos', 'done', message='48,102 photos and videos are back, each one checked.', left_out=1)
        said = self.page(done, names={'photos': ['upload/amy/cat.jpg']})
        for words in (
            'Your new drive is ready',
            '48,102 photos',
            'upload/amy/cat.jpg',
            'no backup on the new drive yet',
        ):
            self.assertIn(words, said['page'])
        self.assertIn('broken-backups', keys(said))
        signed_out = self.page(done, signedIn=False)['page']
        self.assertNotIn('cat.jpg', signed_out)
        self.assertIn('Unlock with your PIN to see which files are missing.', signed_out)

    def test_one_that_stopped_says_why_and_is_tried_again(self):
        advice = 'Connect the USB backup drive again, then press Retry.'
        stopped = line('photos', 'failed', message='The USB backup drive was disconnected.', advice=advice)
        said = self.page(stopped)
        self.assertIn(advice, said['page'])
        [[path, body]] = self.page(stopped, steps=['broken-again:photos'])['sent']
        self.assertEqual((path, body), ('/api/control/lost-files-restore', {'kind': 'photos'}))

    def test_a_backup_is_chosen_later(self):
        waits = line('photos', 'waiting', copy=None)
        self.assertNotIn('broken-again:photos', keys(self.page(waits)))
        found = looked({'kind': 'photos', 'places': [USB_BACKUPS]})
        [[_, body]] = self.page(waits, found=found, steps=['broken-again:photos'])['sent']
        self.assertEqual(body['copy'], {'on': 'backup', 'id': 'usb:20261227T030000Z.json.gz'})

    def test_nextcloud_is_started_without_its_files_only_after_the_warning_and_the_pin(self):
        waits = line('cloud', 'waiting', 'Nextcloud files', copy=None)
        said = self.page(waits, steps=['broken-without'])
        self.assertIn('pause the sync on each computer', said['window'])
        self.assertIn('may delete its own copies', said['window'])
        steps = ['broken-without', ['type', 'drive-pin', '123456'], ['submit']]
        [[path, body]] = self.page(waits, steps=steps)['sent']
        self.assertEqual((path, body), ('/api/control/cloud-without-files', {'pin': '123456'}))

    def test_a_damaged_list_still_has_the_way_to_open_nextcloud(self):
        said = self.page(restoring={'unreadable': True})
        self.assertIn('is damaged', said['page'])
        self.assertIn('broken-without', keys(said))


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
