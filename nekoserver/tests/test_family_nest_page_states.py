"""The Family Nest page's states that rc.13's services added, as the dashboard draws them
(dashboard_harness.mjs nestFlow): a nest that holds this home's backups from before
(nest/client.rs pairing), the Recovery Kit kept off a USB key (nest/page.rs kit_kept),
restore points' sizes and dates, the slot's use, what every backup always carries, and a
backup that could not read its files."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import time
import unittest
from pathlib import Path

from test_dashboard_page import page

import add_apps

ROOT = Path(__file__).resolve().parents[1]
NOW = int(time.time())
FOUND = {'count': 4, 'newest': '2026-11-02T03:00:00Z', 'id': 'ab' * 32}


def nest(**more):
    """A paired nest as nest-state gives it (nest/page.rs client_state)."""
    return {
        'paired': True,
        'id': '',
        'nest': {'from': 'Gran', 'host_name': 'gran-box', 'quota_gb': 100},
        'settings': {'folders': ['/srv/nekoserver/shares/Photos'], 'time': '02:00'},
        'status': {},
        'check': {},
        'snapshots': {},
        'restore': {},
        'kit': {},
        'kit_result': {},
        'pairing': {'at': NOW - 86400 * 3, 'old_points': 'none'},
        **more,
    }


PHOTOS = {'id': 'photos', 'path': '/srv/nekoserver/photos/immich-library', 'chosen': True}
CLOUD = {'id': 'cloud', 'path': '/mnt/nekoserver-media/cloud/files', 'chosen': True}
HELD = {'at': NOW - 3600, 'old_points': 'held', 'found': FOUND}


def flow(card, c, steps=(), routes=(), reply=None, held=False):
    call = {'card': card, 'c': c, 'steps': [list(s) for s in steps], 'routes': list(routes), 'held': held}
    if reply:
        call['reply'] = reply
    [said] = page(('nestFlow', call))
    return said


@unittest.skipUnless(shutil.which('node'), 'needs node')
class HeldBackupsTests(unittest.TestCase):
    def test_a_nest_holding_older_backups_says_so_and_does_not_offer_back_up_now(self):
        said = flow('nestBackupCard', nest(pairing=HELD))
        self.assertIn('This nest has older backups of your home', said['page'])
        self.assertIn('It has 4 backups of your home from before your server was connected', said['page'])
        self.assertIn('New backups to this nest are paused', said['page'])
        self.assertIn(['Back up now', True], said['buttons'])
        self.assertIn('Back up now is paused too', said['page'])
        self.assertIn(['Restore', False], said['buttons'])
        self.assertIn(['Start new backups', False], said['buttons'])
        self.assertEqual(
            [c for c in said['controls'] if c[0] in ('nest-backup', 'nest-restore-from', 'nest-start-new')],
            [['nest-restore-from', False], ['nest-start-new', False], ['nest-backup', True]],
        )
        self.assertIn('nest-state:held', said['parts'])
        # Not held: no banner, and Back up now works.
        plain = flow('nestBackupCard', nest())
        self.assertNotIn('from before', plain['page'])
        self.assertIn(['Back up now', False], plain['buttons'])
        self.assertIn(['nest-backup', False], plain['controls'])
        self.assertNotIn('nest-start-new', [key for key, _ in plain['controls']])

    def test_start_new_backups_asks_for_the_tick_and_says_what_is_lost(self):
        opened = flow('nestBackupCard', nest(pairing=HELD), [('press', 'nest-start-new')])
        self.assertIn('Over the coming weeks and months', opened['window'])
        self.assertIn('can’t be restored', opened['window'])
        self.assertIn(['Start new backups', True], opened['windowButtons'])
        self.assertIn(['dialog-go', True], opened['windowControls'], 'waits for the tick')
        steps = [('press', 'nest-start-new'), ('tick', 'I understand'), ('press', 'dialog-go')]
        done = flow('nestBackupCard', nest(pairing=HELD), steps, ['nest-start-new-backups'])
        self.assertEqual(done['sent'], [['nest-start-new-backups', {'confirm': True, 'nest': ''}]])

    def test_start_new_backups_pressed_twice_while_the_answer_is_held_is_sent_once(self):
        steps = [
            ('press', 'nest-start-new'),
            ('tick', 'I understand'),
            ('press', 'dialog-go'),
            ('press', 'nest-start-new'),
            ('tick', 'I understand'),
            ('press', 'dialog-go'),
            ('release',),
        ]
        said = flow('nestBackupCard', nest(pairing=HELD), steps, ['nest-start-new-backups'], held=True)
        self.assertEqual(len(said['sent']), 1)

    def test_the_hold_ended_under_the_open_dialog_sends_nothing_new_and_says_the_refusal(self):
        refused = {
            'ok': False,
            'error': 'E47',
            'message': 'Backups to this nest are not waiting for older restore points',
        }
        steps = [
            ('press', 'nest-start-new'),
            ('redraw', nest(pairing={**HELD, 'old_points': 'restored'})),
            ('tick', 'I understand'),
            ('press', 'dialog-go'),
        ]
        said = flow('nestBackupCard', nest(pairing=HELD), steps, ['nest-start-new-backups'], refused)
        self.assertIn(refused['message'], said['said'])
        self.assertNotIn('This nest has older backups of your home', said['page'])

    def test_restore_opens_the_restore_card_on_the_newest_point_from_before(self):
        points = [
            {'id': 'cd' * 32, 'time': '2026-12-19T02:00:00Z', 'paths': ['/a'], 'since_pairing': True},
            {'id': FOUND['id'], 'time': FOUND['newest'], 'paths': ['/a'], 'since_pairing': False},
        ]
        c = nest(pairing=HELD, snapshots={'snapshots': points})
        said = flow('nestBackupCard', c, [('press', 'nest-restore-from')], ['nest-snapshots'])
        self.assertEqual(said['picked'], {'': {'id': FOUND['id'], 'time': FOUND['newest']}})
        self.assertEqual(said['sent'], [])  # listed already: nothing to ask the nest
        # Not listed yet: the nest is asked for its restore points.
        unlisted = flow('nestBackupCard', nest(pairing=HELD), [('press', 'nest-restore-from')], ['nest-snapshots'])
        self.assertEqual(unlisted['sent'], [['nest-snapshots', {'nest': ''}]])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class PageUnlockTests(unittest.TestCase):
    STATUS = {'nest': {'enabled': True}}
    LOCKED = {'ok': False, 'error': 'E43', 'message': 'Enter your dashboard PIN'}

    def look(self, *looks):
        [said] = page(('nestPage', {'status': self.STATUS, 'looks': [list(each) for each in looks]}))
        return said['words']

    def test_a_page_never_unlocked_asks_for_the_pin_and_says_nothing_ran_out(self):
        said = self.look((False, self.LOCKED))
        self.assertIn('This page needs your PIN', said)
        self.assertNotIn('run out', said)

    def test_a_page_that_showed_the_nest_says_the_unlock_ran_out(self):
        opened = {'ok': True, 'client': None, 'host': None}
        self.assertIn('Your unlock has run out', self.look((False, opened), (True, self.LOCKED)))


class ShortGuideTests(unittest.TestCase):
    def test_the_page_links_the_short_guide_which_is_there(self):
        page_top = (
            (ROOT / 'dashboard/index.html').read_text().split('<!-- FAMILY NEST -->')[1].split('id="nest-page"')[0]
        )
        self.assertIn(f'href="{add_apps.GUIDES}FAMILY-NEST.md#the-short-guide"', page_top)
        self.assertIn('\n## The short guide\n', (ROOT / 'FAMILY-NEST.md').read_text())


@unittest.skipUnless(shutil.which('node'), 'needs node')
class KitTests(unittest.TestCase):
    def test_each_way_of_keeping_the_kit_is_said_with_its_day(self):
        cases = {
            'Saved on a USB key': {'saved_at': NOW - 60},
            'that you keep it on paper': {'kept_elsewhere_at': NOW - 60, 'how': 'paper'},
            'that you keep it in a password manager': {'kept_elsewhere_at': NOW - 60, 'how': 'password_manager'},
            'Your server was restored with it': {'kept_elsewhere_at': NOW - 60, 'how': 'used_to_restore'},
        }
        for words, kit in cases.items():
            with self.subTest(words):
                shown = flow('nestKitCard', nest(kit=kit))
                said = shown['page']
                self.assertIn(words, said)
                self.assertNotIn('Out of date', said)
                self.assertIn(shown['parts'], (['kit:saved'], ['kit:kept']))

    def test_an_outdated_kit_says_to_save_a_new_one(self):
        shown = flow('nestKitCard', nest(kit={'outdated_at': NOW - 86400 * 40}))
        said = shown['page']
        self.assertIn('Out of date', said)
        self.assertEqual(shown['parts'], ['kit:outdated'])
        self.assertIn('from before you connected again', said)
        self.assertIn('Save a new kit for your current space', said)

    def test_the_kept_buttons_answer_the_alert_and_say_where(self):
        none = flow('nestKitCard', nest())
        self.assertIn('Until then, an alert reminds you', none['page'])
        for label, how in (('I keep it on paper', 'paper'), ('I keep it in a password manager', 'password_manager')):
            with self.subTest(how):
                said = flow('nestKitCard', nest(), [('press', label)], ['nest-kit-kept'])
                self.assertEqual(said['sent'], [['nest-kit-kept', {'how': how, 'nest': ''}]])
        twice = flow(
            'nestKitCard',
            nest(),
            [('press', 'I keep it on paper'), ('press', 'I keep it on paper')],
            ['nest-kit-kept'],
            held=True,
        )
        self.assertEqual(len(twice['sent']), 1)

    def test_the_alert_and_the_card_name_the_same_buttons(self):
        collect = shutil.os.path.dirname(__file__) + '/../runtime/src/collect.rs'
        with open(collect, encoding='utf-8') as f:
            source = f.read()
        self.assertIn('keep it on paper or in a password manager and say so there', source)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class PointsAndUsageTests(unittest.TestCase):
    def test_restore_points_show_their_size_and_whether_they_are_from_before_or_dated_ahead(self):
        points = [
            {
                'id': 'a1',
                'time': '2026-12-19T02:00:00Z',
                'paths': ['/p'],
                'files': 1200,
                'bytes': 3.2e9,
                'since_pairing': True,
            },
            {
                'id': 'b2',
                'time': '2026-11-02T02:00:00Z',
                'paths': ['/p'],
                'files': 900,
                'bytes': 2e9,
                'since_pairing': False,
            },
            {'id': 'c3', 'time': '2031-01-01T02:00:00Z', 'paths': ['/p'], 'future': True, 'since_pairing': True},
        ]
        said = flow('nestRestoreCard', nest(snapshots={'snapshots': points}))['page']
        self.assertIn('1200 files', said)
        self.assertIn('3.2\xa0GB', said)
        self.assertIn('since your server was connected', said)
        self.assertIn('from before your server was connected', said)
        self.assertIn('dated in the future, check your server’s clock', said)
        self.assertLess(said.index('from before your server was connected'), said.index('dated in the future'))

    def test_a_completed_restore_says_where_in_the_new_folder_the_files_are(self):
        where = 'each file is under its full old path'
        done = {'state': 'completed', 'target': '/srv/Restored', 'message': 'Restore completed.'}
        self.assertIn(where, flow('nestRestoreCard', nest(restore=done))['page'])
        for other in ({**done, 'original': True}, {'state': 'running'}, {'state': 'failed'}, {}):
            self.assertNotIn(where, flow('nestRestoreCard', nest(restore=other))['page'], other)

    def test_the_slot_use_says_at_least_and_full_never_a_bare_percentage(self):
        at_least = {'bytes': 45e9, 'quota_gb': 100, 'percent': 45.0, 'nearly_full': False, 'at_least': True}
        said = flow('nestBackupCard', nest(status={'usage': at_least}))['page']
        self.assertIn('at least 45%', said)
        nearly = {**at_least, 'percent': 91.0, 'bytes': 91e9, 'nearly_full': True}
        self.assertIn('nearly full (90% or more)', flow('nestBackupCard', nest(status={'usage': nearly}))['page'])
        full = flow('nestBackupCard', nest(status={'usage': {'quota_gb': 100, 'full': True}}))['page']
        self.assertIn('Your space is full. The last backup did not fit', full)
        self.assertNotIn('choose less', full)  # the earlier backups keep their space all the same
        self.assertNotIn('%', full.split('Full:')[0].split('Last successful backup')[-1])

    def test_a_full_space_is_said_once_on_the_card(self):
        """The message of the backup that did not fit says all of it; the meter stays."""
        status = {
            'state': 'failed',
            'error_kind': 'storage_full',
            'message': 'Your space at the nest is full. Ask Gran for a bigger space.',
            'usage': {'bytes': 97e9, 'quota_gb': 100, 'percent': 97.0, 'nearly_full': True, 'full': True},
            'always_saved': {'at': NOW - 60, 'snapshot': 's1'},
        }
        said = flow('nestBackupCard', nest(status=status))['page']
        self.assertIn('97.0\xa0GB of 100 GB used', said)
        self.assertEqual(said.lower().count('space at the nest is full') + said.count('Your space is full'), 1)
        self.assertNotIn('too full for everything', said)
        # While the next backup runs, its own message says nothing of it: the card does.
        again = {**status, 'state': 'uploading', 'message': 'Sending the backup to the nest.'}
        self.assertIn('Your space is full', flow('nestBackupCard', nest(status=again))['page'])

    def test_always_included_is_listed_with_sizes_and_a_slot_that_took_only_that_is_said(self):
        always = [{'path': '/srv/nekoserver/appdata', 'what': 'Your apps and their settings', 'bytes': 2.5e9}]
        settings = flow('nestSettingsCard', nest(status={'always_included': always}))['page']
        self.assertIn('Always included', settings)
        self.assertIn('Your apps and their settings', settings)
        self.assertIn('2.5\xa0GB', settings)
        self.assertIn('counts toward your space', settings)
        status = {'always_saved': {'at': NOW - 60, 'snapshot': 's1'}, 'last_success': {'at': NOW - 86400}}
        self.assertIn('saved only what your apps need', flow('nestBackupCard', nest(status=status))['page'])

    def test_the_apps_files_are_ticked_and_shown_only_for_apps_the_server_has(self):
        both = flow('nestSettingsCard', nest(app_folders=[PHOTOS, CLOUD]))['page']
        self.assertIn('Photos (Immich)', both)
        self.assertIn('Nextcloud files', both)
        self.assertIn('Other folders on this server, one per line', both)
        self.assertIn('the next backup reads every file again, so it takes longer', both)
        self.assertNotIn('not in this backup', both)
        self.assertNotIn('not in this backup', flow('nestBackupCard', nest(app_folders=[PHOTOS, CLOUD]))['page'])
        self.assertNotIn('Nextcloud files', flow('nestSettingsCard', nest(app_folders=[PHOTOS]))['page'])
        neither = flow('nestSettingsCard', nest())['page']
        self.assertNotIn('Photos (Immich)', neither)
        self.assertNotIn('Other folders', neither)

    def test_unticked_files_are_said_on_both_cards(self):
        no_photos, no_cloud = {**PHOTOS, 'chosen': False}, {**CLOUD, 'chosen': False}
        for apps, words in (
            ([no_photos, CLOUD], 'Your photos are not in this backup.'),
            ([PHOTOS, no_cloud], 'Your Nextcloud files are not in this backup.'),
            ([no_photos, no_cloud], 'Your photos and Nextcloud files are not in this backup.'),
        ):
            for card in ('nestBackupCard', 'nestSettingsCard'):
                with self.subTest(card=card, words=words):
                    self.assertIn(words, flow(card, nest(app_folders=apps))['page'])

    def test_save_sends_what_is_unticked_and_never_an_app_s_folder_on_the_list(self):
        typed = {'folders': [PHOTOS['path'], '/srv/nekoserver/shares/Family'], 'time': '02:00'}
        saved = {'steps': [['press', 'Save settings']], 'routes': ['nest-settings']}
        [[_, body]] = flow('nestSettingsCard', nest(settings=typed, app_folders=[PHOTOS, CLOUD]), **saved)['sent']
        self.assertEqual(body['folders'], ['/srv/nekoserver/shares/Family'])
        self.assertEqual(body['opted_out'], [])
        apps = [{**PHOTOS, 'chosen': False}, CLOUD]
        [[_, body]] = flow('nestSettingsCard', nest(settings=typed, app_folders=apps), **saved)['sent']
        self.assertEqual(body['opted_out'], ['photos'])
        # With no tick shown, nothing is said of them, so the server keeps what it has.
        [[_, body]] = flow('nestSettingsCard', nest(settings=typed), **saved)['sent']
        self.assertNotIn('opted_out', body)

    def test_a_backup_that_could_not_read_its_files_is_a_failure_with_what_to_check(self):
        status = {
            'state': 'failed',
            'error_kind': 'unreadable',
            'message': 'The backup reached the nest, but 900 of 1000 files and folders could not be read.',
            'unreadable': {'count': 900, 'items': ['/srv/x']},
        }
        shown = flow('nestBackupCard', nest(status=status))
        said = shown['page']
        self.assertIn('Failed', said)
        self.assertIn('nest-state:failed', shown['parts'])
        self.assertIn('could not be read, so this backup does not count', said)
        self.assertIn('/srv/x', said)
        self.assertNotIn('skipped', said)

    def test_a_slot_not_found_says_the_service_s_words(self):
        words = 'The nest does not have this home\'s slot right now: it was removed, or the drive it is kept on is not connected.'
        check = {'result': 'slot_not_found', 'message': words, 'at': NOW - 60}
        self.assertIn(words, flow('nestBackupCard', nest(check=check))['page'])


def slot(**more):
    """A slot of this nest as nest-state gives it (nest/page.rs host slots)."""
    return {
        'id': 'nest-ab12',
        'name': 'Amy',
        'usage': {'used': 5e9, 'total': 100e9, 'percent': 5.0, 'mounted': True},
        'retention': {'daily': 7, 'weekly': 4, 'monthly': 6},
        **more,
    }


def slot_card(s):
    return flow('nestSlotCard', [{'slots': [s]}, s])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class HostSlotTests(unittest.TestCase):
    def test_the_last_check_says_how_far_it_has_read_and_damage_in_its_words(self):
        ok = {
            'at': NOW - 3600,
            'result': 'ok',
            'part': '3/12',
            'next': 4,
            'parts': 12,
            'message': 'The backups read back as they were saved.',
        }
        said = slot_card(slot(check=ok))['page']
        self.assertIn('Last check of these backups', said)
        self.assertIn('slot-check:ok', slot_card(slot(check=ok))['parts'])
        self.assertIn('section 3 of 12 read back exactly as it was saved', said)
        damaged = {
            **ok,
            'result': 'damaged',
            'message': 'Part of the backups could not be read back as it was saved: pack 1 is damaged',
        }
        said = slot_card(slot(check=damaged))['page']
        self.assertIn('found damage', said)
        self.assertIn(damaged['message'], said)
        self.assertIn('Tell Amy today', said)
        late = {
            'at': NOW - 60,
            'result': 'unfinished',
            'message': 'The check stopped at its time limit; this part is read again tomorrow.',
        }
        self.assertIn(late['message'], slot_card(slot(check=late))['page'])
        self.assertNotIn('Last check', slot_card(slot())['page'])
        self.assertIn('slot-check:damaged', slot_card(slot(check=damaged))['parts'])
        self.assertIn('slot-check:unfinished', slot_card(slot(check=late))['parts'])
        self.assertFalse([part for part in slot_card(slot())['parts'] if part.startswith('slot-check:')])

    def test_restore_points_dated_in_the_future_are_named_in_the_preview(self):
        preview = {
            'at': NOW - 60,
            'policy': {'daily': 7, 'weekly': 4, 'monthly': 6},
            'keep': [{'id': 'k', 'short_id': 'k1', 'time': '2026-12-19T02:00:00Z'}],
            'remove': [],
            'future': [{'id': 'f', 'short_id': 'f00d', 'time': '2031-01-01T02:00:00Z'}],
        }
        said = slot_card(slot(preview=preview))['page']
        self.assertIn('Dated in the future', said)
        self.assertIn('f00d', said)
        self.assertIn('deletes nothing from this space', said)

    def test_a_tidy_up_that_removed_nothing_for_them_says_why(self):
        message = (
            'Nothing was removed: 1 restore point is of this slot dated in the future (the newest says 2031-01-01).'
        )
        done = {'result': 'done', 'at': NOW - 60, 'message': message, 'future': {'count': 1, 'newest': '2031-01-01'}}
        self.assertIn(message, slot_card(slot(maintenance=done))['page'])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class LabelTests(unittest.TestCase):
    """The labels the owner approved on 2026-12-20: each button says what will happen."""

    def test_the_slot_s_delete_button_names_the_slot_and_still_wants_its_name_typed(self):
        removing = slot(name='Amy')
        said = slot_card(removing)
        label = 'Delete Amy’s space and backups'
        self.assertIn([label, False], said['buttons'])
        self.assertNotIn('Remove the slot', str(said['buttons']))
        for guess in (' her ', ' his ', ' her’s', ' his’'):
            self.assertNotIn(guess, said['page'] + str(said['buttons']))
        typed = flow(
            'nestSlotCard',
            [{'slots': [removing]}, removing],
            [('press', label)],
            ['nest-slot-change'],
            {'ok': False, 'error': 'E47', 'message': 'Type the slot’s name to remove it'},
        )
        self.assertEqual(
            typed['sent'], [['nest-slot-change', {'slot': 'nest-ab12', 'change': 'remove', 'confirm': ''}]]
        )
        self.assertIn('Its drive is not connected', slot_card(slot(usage={'mounted': False}))['page'])

    def test_the_nest_s_cards_say_what_their_buttons_do(self):
        host = {'slots': [], 'maintenance_time': '13:00', 'room_gb': 500}
        [new, keeper] = [flow('nestNewSlotCard', host), flow('nestHostCard', host)]
        self.assertIn('Store a family member’s backups here', new['page'])
        self.assertIn(['Make room for their backups', False], new['buttons'])
        self.assertNotIn('New slot', new['page'])
        self.assertIn('When old backups are deleted', keeper['page'])
        self.assertIn(['Delete old backups now', False], keeper['buttons'])
        self.assertIn('Deletes the backups beyond the numbers to keep, in every space.', keeper['page'])

    def test_a_new_space_is_offered_a_modest_size_and_said_never_to_shrink(self):
        rooms = {None: 100, 1000: 100, 149: 74, 1: 1, 0: 1}
        self.assertEqual(page(*(('newSpaceSize', room) for room in rooms)), list(rooms.values()))
        for host in ({'slots': []}, {'slots': [], 'room_gb': 149}):
            self.assertIn('bigger later, but not smaller', flow('nestNewSlotCard', host)['page'])

    def test_pairing_says_connect_and_use_the_new_invite(self):
        [first, again] = page(
            ('nestPair', {'c': {}, 'invite': 'NEST1-x'}), ('nestPair', {'c': nest(), 'invite': 'NEST1-x'})
        )
        self.assertIn('Connect to this nest', first['words'])
        self.assertIn('Use the new invite', again['words'])
        self.assertNotIn('Pair with', first['words'] + again['words'])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class AlertPlaceTests(unittest.TestCase):
    def test_each_alert_about_these_states_opens_the_card_with_its_buttons(self):
        cases = {
            'nest:kit:first': ['nest', 'nest-kit-first', 'Open the Family Nest page'],
            'nest:backup:n2': ['nest', 'nest-backups-n2', 'Open the Family Nest page'],
            'nest:full:first': ['nest', 'nest-backups-first', 'Open the Family Nest page'],
            'nest:dated:first': ['nest', 'nest-restore-first', 'Open the Family Nest page'],
            'nest:check:nest-ab12': ['nest', 'nest-slot-nest-ab12', 'Open the Family Nest page'],
            'nest:future:nest-ab12': ['nest', 'nest-slot-nest-ab12', 'Open the Family Nest page'],
            'backups:old-kept': ['backups', 'old-backups', 'Open the Backups page'],
            'app:immich': None,
        }
        said = page(*[('issuePlace', alert) for alert in cases])
        self.assertEqual(dict(zip(cases, said)), cases)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class SpaceAndStopWordsTests(unittest.TestCase):
    def test_a_family_member_s_full_space_is_said_as_theirs_with_what_the_owner_can_do(self):
        # The host's card once said "Your space is nearly full. Ask for a bigger space": words
        # for the family member, shown to the person who keeps their backups.
        nearly = slot(usage={'used': 96e9, 'total': 100e9, 'percent': 96.0, 'mounted': True, 'nearly_full': True})
        said = slot_card(nearly)['page']
        self.assertIn('Amy’s space is nearly full (95% or more)', said)
        self.assertIn('Make it bigger under Change size or delete', said)
        self.assertNotIn('Your space', said)
        mine = flow('nestBackupCard', nest(status={'usage': {'bytes': 96e9, 'percent': 96, 'nearly_full': True}}))
        self.assertIn('Your space is nearly full (95% or more). Ask the nest’s owner for a bigger space', mine['page'])

    def test_a_check_of_one_section_never_says_all_of_it_was_read(self):
        ok = {'at': NOW - 3600, 'result': 'ok', 'part': '3/12', 'message': 'Fine.'}
        said = slot_card(slot(check=ok))['page']
        self.assertNotIn('they read back exactly', said)
        self.assertIn('all of them are read every 12 weeks', said)

    def test_the_upload_limit_says_when_a_change_applies_and_whom_it_spares(self):
        said = flow('nestSettingsCard', nest())['page']
        self.assertIn('A changed limit applies from the next backup', said)
        self.assertIn('easier on a small or old computer that stores your backups', said)

    def test_stopping_a_nest_says_what_stays_what_goes_and_what_continues(self):
        more = nest(id='n2', nest={'from': 'Aunt May', 'quota_gb': 50})
        card = flow('nestForgetCard', more)
        self.assertIn(['Stop sending backups', False], card['buttons'])
        opened = flow('nestForgetCard', more, [('press', 'Stop sending backups')])
        self.assertEqual(opened['title'], 'Stop sending backups to Aunt May?')
        # What stays, that this server can no longer open them without the kit, and that other
        # backups go on: each part true of page.rs forget.
        self.assertIn('stay there until its owner deletes your space', opened['window'])
        self.assertIn('you need the Recovery Kit you saved for this nest', opened['window'])
        self.assertIn('Your other backups, to other nests or anywhere else, continue as before.', opened['window'])
        done = flow(
            'nestForgetCard', more, [('press', 'Stop sending backups'), ('press', 'dialog-go')], ['nest-forget']
        )
        self.assertEqual(done['sent'], [['nest-forget', {'nest': 'n2'}]])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class RestoreProgressTests(unittest.TestCase):
    """How far a running restore is (nest/client.rs restore_progress)."""

    def said(self, state='running', **more):
        progress = {'percent': 0.349, 'bytes_done': 2.1e9, 'total_bytes': 6.1e9, 'part': 1, 'parts': 1, **more}
        restore = {'state': state, 'message': 'Restoring.', 'progress': progress}
        # A size never breaks from its unit: the space between them is a hard one.
        return page(('nestRestore', nest(restore=restore)))[0].replace('\xa0', ' ')

    def test_a_running_restore_says_how_much_is_restored(self):
        said = self.said()
        self.assertIn('2.1 GB of 6.1 GB restored (34%).', said)
        self.assertNotIn('Part ', said)

    def test_a_restore_in_parts_names_the_part_its_figure_is_for(self):
        self.assertIn('Part 2 of 2:', self.said(part=2, parts=2))

    def test_once_all_is_restored_it_says_the_files_are_checked(self):
        said = self.said(percent=1, bytes_done=6.1e9)
        self.assertIn('All 6.1 GB restored. Checking the files now.', said)
        self.assertNotIn('%', said)

    def test_no_figure_before_there_is_one_or_after_the_end(self):
        self.assertNotIn('restored', self.said(percent=None))
        self.assertNotIn('2.1 GB', self.said(state='failed'))


if __name__ == '__main__':
    unittest.main()
