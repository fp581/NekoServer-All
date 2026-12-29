"""Family Nest's Tailscale help, as the dashboard draws it (dashboard_harness.mjs).

The nest's slot card says how the family member reaches the nest: share the nest's own
machine (or, for a slot made before it, this server and an access rule with its Copy
button), which they must accept, with links to Tailscale's admin console. The backing-up
server's card says how to accept the share and links to Machines. Both use each server's
own names, never an example name."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import time
import unittest
from pathlib import Path

from test_dashboard_page import marks, page

RULE = '{"grants":[{"src":["amy@example.org"],"dst":["100.64.0.9/32"],"ip":["tcp:8765"]}]}'
EXAMPLES = ('Gran', 'Dana')


@unittest.skipUnless(shutil.which('node'), 'needs node')
class TailscaleHelpTests(unittest.TestCase):
    def test_the_slot_card_says_both_steps_in_the_slot_s_own_names(self):
        [help_] = page(
            (
                'nestReach',
                {
                    'host': {'host_name': 'nest-box'},
                    'slot': {'name': 'Amy', 'login': 'amy@example.org', 'policy': RULE, 'usage': {'used': 18e6}},
                },
            )
        )
        words = help_['words']
        self.assertIn("Let Amy reach your server (Tailscale)", words)
        self.assertIn('Share your server with Amy', words)
        # The name the Machines list shows, not the full address.
        self.assertIn('find nest-box,', words)
        self.assertNotIn('ts.net', words)
        self.assertIn('amy@example.org', words)
        self.assertIn('They must accept it in their own Tailscale account', words)
        self.assertIn(RULE, words)
        self.assertIn('Copy', words)
        reach = {
            'host': {'host_name': 'nest-box'},
            'slot': {'name': 'Amy', 'login': 'amy@example.org', 'policy': RULE, 'usage': {'used': 18e6}},
        }
        self.assertLessEqual({'copy', 'reach:server'}, marks('nestReach', reach))
        self.assertEqual(
            help_['links'],
            ['https://login.tailscale.com/admin/machines', 'https://login.tailscale.com/admin/acls/file'],
        )
        # Open while the slot is still empty.
        self.assertTrue(help_['open'])
        for example in EXAMPLES:
            self.assertNotIn(example, words)

    def test_a_slot_without_a_login_says_what_to_put_in_the_rule(self):
        [help_] = page(('nestReach', {'host': {}, 'slot': {'name': 'Amy', 'policy': '{}', 'usage': {'used': 5e9}}}))
        self.assertIn('put their Tailscale email address in place of family-member@example.com', help_['words'])
        # Folded away once backups have come in.
        self.assertFalse(help_['open'])

    def test_the_backing_up_card_says_how_to_accept_the_share(self):
        nest = {'from': 'The Levi house', 'host_name': 'nest-box.tail4772a4.ts.net'}
        quiet, missing = page(
            ('nestShare', {'nest': nest, 'check': {'result': 'ok'}}),
            ('nestShare', {'nest': nest, 'check': {'result': 'not_shared'}}),
        )
        words = quiet['words']
        self.assertIn('Reaching The Levi house over Tailscale', words)
        self.assertIn('accept the share', words)
        self.assertIn('nest-box is in your Machines list', words)
        self.assertEqual(quiet['links'], ['https://login.tailscale.com/admin/machines'])
        self.assertFalse(quiet['open'])
        # Open when the test found a step missing.
        self.assertTrue(missing['open'])
        for example in EXAMPLES:
            self.assertNotIn(example, words)

    def test_no_names_gives_neutral_words_that_start_sentences_well(self):
        [help_] = page(('nestShare', {'nest': {}, 'check': {}}))
        self.assertIn('Reaching the nest over Tailscale', help_['words'])
        self.assertIn('The nest’s owner shares their server', help_['words'])
        [slot] = page(('nestReach', {'host': {}, 'slot': {'policy': '{}', 'usage': {}}}))
        self.assertIn('Share your server with the family member', slot['words'])
        self.assertIn('They must accept it', slot['words'])


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(shutil.which('node'), 'needs node')
class LastBackupTests(unittest.TestCase):
    """The nest's slot card says when the last backup came in, and warns once a family
    member's backups have stopped for the server's limit (3 days)."""

    def test_a_recent_backup_is_said_and_no_warning(self):
        now = time.time()
        [lines] = page(
            ('nestLast', {'host': {'late_after': 259200}, 'slot': {'name': 'Amy', 'last_backup': now - 3600}})
        )
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('Last backup received: '))

    def test_backups_that_stopped_are_said_with_the_name(self):
        now = time.time()
        [lines] = page(
            ('nestLast', {'host': {'late_after': 259200}, 'slot': {'name': 'Amy', 'last_backup': now - 4 * 86400}})
        )
        self.assertIn('No backup from Amy since', lines[1])
        self.assertIn('The backups already stored here are not affected', lines[1])

    def test_a_slot_never_used_is_late_after_the_limit_since_it_was_made(self):
        now = time.time()
        fresh, old = page(
            ('nestLast', {'host': {}, 'slot': {'name': 'Amy', 'created': now - 3600}}),
            ('nestLast', {'host': {}, 'slot': {'name': '', 'created': now - 5 * 86400}}),
        )
        self.assertEqual(fresh, ['No backup received yet.'])
        self.assertIn('No backup from the family member yet', old[1])

    def test_a_slot_not_mounted_says_nothing_here(self):
        [lines] = page(('nestLast', {'host': {}, 'slot': {'usage': {'mounted': False}, 'created': 1}}))
        self.assertEqual(lines, [])

    def test_a_slot_not_mounted_is_never_shown_in_use(self):
        # Backups to it fail while it is not mounted: its badge says so, not a green In use.
        [card] = page(
            ('nestSlot', {'host': {}, 'slot': {'id': 's1', 'name': 'Amy', 'usage': {'mounted': False}, 'created': 1}})
        )
        self.assertIn('Its drive is not connected', card)
        self.assertNotIn('In use', card)
        slot = {'id': 's1', 'name': 'Amy', 'usage': {'mounted': False}, 'created': 1}
        self.assertIn('slot:away', marks('nestSlot', {'host': {}, 'slot': slot}))
        self.assertNotIn('slot:in_use', marks('nestSlot', {'host': {}, 'slot': slot}))
        self.assertIn('no backup from Amy can arrive', card)

    def test_a_space_without_a_backup_is_ready_and_shows_the_size_that_was_chosen(self):
        """A new 20 GB space said "In use, 17.9 MB of 19.5 GB used" beside "No backup received yet":
        its file system's own few MB, and its own share of the 20 GB."""
        usage = {'mounted': True, 'used': 17.9e6, 'total': 19.5e9, 'percent': 0.1}
        empty = {'id': 's1', 'name': 'Amy', 'quota_gb': 20, 'usage': usage, 'created': time.time()}
        used = {**empty, 'usage': {**usage, 'used': 5e9, 'percent': 25.6}, 'last_backup': time.time()}
        new, later = page(('nestSlot', {'host': {}, 'slot': empty}), ('nestSlot', {'host': {}, 'slot': used}))
        for said in ('Ready', '20 GB is set aside for Amy.', 'No backup received yet.'):
            self.assertIn(said, new)
        for wrong in ('In use', '17.9 MB', '19.5'):
            self.assertNotIn(wrong, new)
        self.assertIn('slot:ready', marks('nestSlot', {'host': {}, 'slot': empty}))
        # Once a backup is there: what it takes, of the same size.
        self.assertIn('In use', later)
        self.assertIn('5.0\xa0GB of 20.0\xa0GB used', later)

    def test_a_slot_left_copy_on_write_says_to_make_a_new_one(self):
        slot = {'id': 's1', 'name': 'Amy', 'usage': {'mounted': True}, 'created': 1}
        [plain, old] = page(
            ('nestSlot', {'host': {}, 'slot': slot}),
            ('nestSlot', {'host': {}, 'slot': {**slot, 'copy_on_write': True}}),
        )
        self.assertNotIn('copy-on-write', plain)
        self.assertIn('copy-on-write on this Btrfs drive', old)
        self.assertIn('Make a new space for Amy', old)

    def test_a_copy_on_write_slot_never_asks_for_a_new_slot_the_drive_would_refuse(self):
        # host.rs create refuses a slot bigger than the room: the advice says what can be done.
        slot = {'id': 's1', 'name': 'Amy', 'usage': {'mounted': True}, 'quota_gb': 1500, 'copy_on_write': True}
        [full, roomy] = page(
            ('nestSlot', {'host': {'room_gb': 1000}, 'slot': slot}),
            ('nestSlot', {'host': {'room_gb': 1500}, 'slot': slot}),
        )
        self.assertNotIn('Make a new space for Amy', full)
        self.assertIn('does not fit beside it now (1000 GB free)', full)
        self.assertIn('its backups are then lost', full)
        # A remade slot has a new login, so the old invite is refused until the new one is pasted.
        self.assertIn('send Amy the new space’s invite', full)
        self.assertIn('Make a new space for Amy', roomy)


class GuideNamesTests(unittest.TestCase):
    """The guides call the two sides by their role (the nest, the family member), never by
    made-up names a reader could take for someone real."""

    def test_the_family_nest_guide_uses_no_example_names(self):
        guide = (Path(__file__).resolve().parents[1] / 'FAMILY-NEST.md').read_text()
        for example in EXAMPLES:
            self.assertNotRegex(guide, rf'\b{example}\b')


@unittest.skipUnless(shutil.which('node'), 'needs node')
class WhatTheNestSeesTests(unittest.TestCase):
    """The backing-up card says what the person keeping the nest can see, as honestly as
    FAMILY-NEST.md does: sizes and dates, not files, and the two keys that open the backups."""

    def test_it_names_them_and_says_the_key_plainly(self):
        [words] = page(('nestVisible', {'from': 'The Levi house', 'quota_gb': 50}))
        self.assertIn('What The Levi house can see', words)
        self.assertIn('how big your space is (50 GB)', words)
        self.assertIn('the time of each backup', words)
        self.assertIn('They can’t see your files', words)
        # The invite holds the key, and the person keeping the nest sees it when they send it.
        self.assertNotIn('can’t browse or open them', words)
        self.assertIn('is in the invite, which The Levi house sees once', words)
        self.assertIn('choose a nest you trust', words)

    def test_the_page_and_the_guide_say_the_same_about_the_key(self):
        guide = (Path(__file__).resolve().parents[1] / 'FAMILY-NEST.md').read_text()
        flat = ' '.join(guide.split())
        said = 'Their server also stores a key of its own, to delete your old backups. Either key opens your backups'
        self.assertIn(said, flat)
        [words] = page(('nestVisible', {}))
        self.assertIn(said, words)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class NestMachineTests(unittest.TestCase):
    """The nest as its own Tailscale machine (docs/family-sharing-design.md idea 1): signed in once
    from its card, then a slot invited there needs one step, sharing that machine."""

    ON = {'state': 'on', 'name': 'nekotest-nest-1', 'address': '100.110.79.102'}

    def test_a_nest_not_signed_in_offers_the_sign_in_and_then_tailscale_s_link(self):
        asked, linked = page(
            ('nestMachine', {'machine': {'state': 'sign_in'}}),
            ('nestMachine', {'machine': {'state': 'sign_in', 'link': 'https://login.tailscale.com/a/abc'}}),
        )
        self.assertIn('Sign the nest in to Tailscale', asked['words'])
        self.assertEqual(asked['links'], [])
        self.assertEqual(linked['links'], ['https://login.tailscale.com/a/abc'])
        self.assertIn('press Connect', linked['words'])

    def test_a_signed_in_nest_names_the_machine_tailscale_gave_it(self):
        [card] = page(('nestMachine', {'machine': self.ON}))
        self.assertIn('reach this nest at nekotest-nest-1,', card['words'])
        self.assertIn('Its Tailscale address is 100.110.79.102.', card['words'])
        self.assertIn('runs only the backup service', card['words'])

    def test_disable_key_expiry_is_asked_for_only_until_it_is_off(self):
        ask = 'choose Disable key expiry'

        def machines(suffix='nest', **login):
            return [{'suffix': suffix, 'login': {'state': 'Running', **login}}]

        off, on, other, unknown = page(
            *(
                ('nestMachine', {'machine': self.ON, 'machines': said})
                for said in (
                    machines(days_left=None),
                    machines(days_left=170),
                    machines('library', days_left=None),
                    None,
                )
            )
        )
        self.assertNotIn(ask, off['words'])
        self.assertIn('Its key expiry is switched off, so it stays signed in.', off['words'])
        for card in (on, other, unknown):
            self.assertIn(ask, card['words'])

    def test_a_slot_invited_at_the_nest_machine_needs_one_step(self):
        slot = {'name': 'Amy', 'login': 'amy@example.org', 'policy': RULE, 'own_machine': True, 'usage': {}}
        [help_] = page(('nestReach', {'host': {'machine': self.ON, 'host_name': 'nekotest'}, 'slot': slot}))
        words = help_['words']
        self.assertIn('Share nekotest-nest-1 with Amy', words)
        self.assertIn('They must accept it in their own Tailscale account', words)
        self.assertIn('nothing else on your server is shared', words)
        self.assertNotIn('2. ', words)  # no second step
        self.assertIn('Only if your Tailscale policy is strict', words)

    def test_a_slot_invited_at_the_nest_machine_keeps_its_step_while_the_machine_is_not_on(self):
        slot = {'name': 'Amy', 'login': 'amy@example.org', 'policy': RULE, 'own_machine': True, 'usage': {}}
        [help_] = page(('nestReach', {'host': {'machine': {'state': 'off'}, 'host_name': 'nekotest'}, 'slot': slot}))
        self.assertIn('Share the nest machine with Amy', help_['words'])
        self.assertNotIn('Share this server', help_['words'])
        shared = marks('nestReach', {'host': {'machine': {'state': 'off'}, 'host_name': 'nekotest'}, 'slot': slot})
        self.assertIn('reach:nest-machine', shared)
        self.assertNotIn('reach:server', shared)
        self.assertNotIn('policy is strict', help_['words'])  # its rule would name this server

    def test_a_slot_invited_before_keeps_the_two_steps_and_says_what_the_share_opens(self):
        slot = {'name': 'Amy', 'policy': RULE, 'usage': {}}
        [help_] = page(('nestReach', {'host': {'machine': self.ON, 'host_name': 'nekotest'}, 'slot': slot}))
        words = help_['words']
        self.assertIn('1. Share your server with Amy', words)
        self.assertIn('2. In Access controls, add this rule', words)
        # Under Tailscale's default policy the rule limits nothing: the card says so.
        self.assertNotIn('Let only Amy', words)
        self.assertIn('only if your Tailscale policy is strict', words)
        self.assertIn('make a new space for Amy', words)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class BringBackOneFileTests(unittest.TestCase):
    """A restore point looked through folder by folder, and one file brought back into a
    new folder of its own (docs/family-sharing-design.md idea 4)."""

    POINT = {'id': 'ab12', 'paths': ['/srv/photos']}
    LISTED = {
        'snapshot': 'ab12',
        'path': '/srv/photos/2025',
        'entries': [
            {'name': 'trip', 'type': 'dir', 'path': '/srv/photos/2025/trip'},
            {'name': 'a b.jpg', 'type': 'file', 'path': '/srv/photos/2025/a b.jpg', 'size': 2048},
        ],
    }

    def sent(self, answer):
        return [call for call in answer['sent'] if call[0] != '/api/control/nest-state']

    def test_look_inside_starts_at_the_backed_up_folder(self):
        [answer] = page(
            ('nestBrowse', {'browse': {}, 'point': self.POINT, 'target': '/srv/r', 'click': 'nest-look-inside'})
        )
        self.assertEqual(
            self.sent(answer), [['/api/control/nest-browse', {'snapshot': 'ab12', 'path': '/srv/photos', 'nest': ''}]]
        )

    def test_a_file_comes_back_into_a_new_folder_of_its_own(self):
        [answer] = page(
            (
                'nestBrowse',
                {'browse': self.LISTED, 'point': self.POINT, 'target': '/srv/r/', 'click': 'Bring back a copy'},
            )
        )
        self.assertIn('trip/', answer['words'])
        self.assertIn('a b.jpg · 2.0\xa0KB', answer['words'])  # sizes never wrap
        self.assertIn('Nothing is overwritten', answer['words'])
        self.assertEqual(
            self.sent(answer),
            [
                [
                    '/api/control/nest-restore',
                    {'snapshot': 'ab12', 'target': '/srv/r-a-b.jpg', 'paths': ['/srv/photos/2025/a b.jpg'], 'nest': ''},
                ]
            ],
        )

    def test_only_the_slashes_at_the_end_of_the_folder_are_left_out(self):
        # A long run of slashes that does not end the path is kept, and answered at once.
        long_run = '/srv' + '/' * 50000 + 'r'
        answers = page(
            ('withoutTrailingSlashes', '/srv/r///'),
            ('withoutTrailingSlashes', '/srv/r'),
            ('withoutTrailingSlashes', '///'),
            ('withoutTrailingSlashes', ''),
            ('withoutTrailingSlashes', long_run),
        )
        self.assertEqual(answers, ['/srv/r', '/srv/r', '', '', long_run])

    def test_a_restore_folder_s_number_is_read_at_once_from_any_path(self):
        name = '/srv/Restored from Family Nest 2026-01-02'
        long_run = name + '/' * 100000 + 'r'
        paths = (name, name + '//', name + ' 3', name + ' 3/', name + ' x', '/srv/other', '', long_run)
        started = time.monotonic()
        answers = page(*(('restoreNumber', [path, name]) for path in paths))
        self.assertEqual(answers, [1, 1, 3, 3, 0, 0, 0, 0])
        # /\/+$/ took 16 seconds on the long run; the time here is Node starting.
        self.assertLess(time.monotonic() - started, 5)

    def test_a_second_nest_s_card_says_which_nest(self):
        # docs/family-sharing-design.md idea 5: each nest's cards send its id ("" for the first).
        [answer] = page(
            (
                'nestBrowse',
                {'browse': {}, 'point': self.POINT, 'target': '/srv/r', 'click': 'nest-look-inside', 'id': 'n2'},
            )
        )
        self.assertEqual(self.sent(answer)[0][1]['nest'], 'n2')

    def test_a_look_that_was_cut_off_is_never_called_an_empty_folder(self):
        # The mark page.rs settle_cut_off_jobs leaves: no entries, no error, a message.
        cut = {
            'snapshot': 'ab12',
            'path': '/srv/photos',
            'running': False,
            'state': 'failed',
            'message': 'This stopped half way, perhaps because your server restarted. Try again.',
        }
        [answer] = page(
            ('nestBrowse', {'browse': cut, 'point': self.POINT, 'target': '/srv/r', 'click': 'Refresh folder'})
        )
        self.assertNotIn('Nothing in this folder', answer['words'])
        self.assertIn('This stopped half way', answer['words'])
        self.assertEqual(self.sent(answer)[0][1]['path'], '/srv/photos')

    def test_up_goes_to_the_folder_above_but_never_above_the_backed_up_one(self):
        [inside] = page(('nestBrowse', {'browse': self.LISTED, 'point': self.POINT, 'target': '/srv/r', 'click': 'Up'}))
        self.assertEqual(self.sent(inside)[0][1]['path'], '/srv/photos')
        top = {**self.LISTED, 'path': '/srv/photos'}
        [at_top] = page(('nestBrowse', {'browse': top, 'point': self.POINT, 'target': '/srv/r'}))
        self.assertNotIn('\nUp\n', '\n' + at_top['words'] + '\n')

    def nest_with_ab12_listed(self):
        points = [
            {'id': 'ab12', 'time': 0, 'paths': ['/srv/photos']},
            {'id': 'cd34', 'time': 0, 'paths': ['/srv/photos']},
        ]
        return {'id': '', 'snapshots': {'snapshots': points}, 'browse': self.LISTED}

    def test_another_restore_point_chosen_hides_what_was_listed_for_the_first(self):
        # A file is brought back only from the restore point shown: the folder listed for
        # ab12 is not shown (nor offered) once cd34 is chosen.
        [answer] = page(('nestRestoreAfterPick', {'c': self.nest_with_ab12_listed(), 'choose': 'cd34'}))
        self.assertFalse(answer['offered'])
        self.assertNotIn('a b.jpg', answer['words'])
        self.assertIn('Look inside', answer['words'])
        offered = marks('nestRestoreAfterPick', {'c': self.nest_with_ab12_listed(), 'choose': 'cd34'})
        self.assertIn('nest-look-inside', offered)
        self.assertEqual(answer['sent'], [])

    def test_a_bring_back_pressed_after_another_point_was_chosen_sends_nothing(self):
        [answer] = page(('nestRestoreAfterPick', {'c': self.nest_with_ab12_listed(), 'choose': 'cd34', 'early': True}))
        self.assertEqual(answer['sent'], [])
        # The point listed still chosen: the file comes back from it.
        [same] = page(('nestRestoreAfterPick', {'c': self.nest_with_ab12_listed(), 'choose': 'ab12'}))
        self.assertEqual([body['snapshot'] for _, body in same['sent']], ['ab12'])

    def test_the_bring_back_request_names_the_point_the_listing_is_of(self):
        entry = self.LISTED['entries'][1]
        asked, other, none = page(
            ('bringBackRequest', ['ab12', self.LISTED, '/srv/r', entry]),
            ('bringBackRequest', ['cd34', self.LISTED, '/srv/r', entry]),
            ('bringBackRequest', ['ab12', {}, '/srv/r', entry]),
        )
        self.assertEqual(asked, {'snapshot': 'ab12', 'target': '/srv/r-a-b.jpg', 'paths': ['/srv/photos/2025/a b.jpg']})
        self.assertEqual((other, none), (None, None))


@unittest.skipUnless(shutil.which('node'), 'needs node')
class EachNestTests(unittest.TestCase):
    def test_the_first_nest_takes_a_new_invite_once_paired(self):
        # Its owner made the slot again: every message says to paste the new invite, and
        # it must go to the first nest, not become a second one.
        [answer] = page(('nestPair', {'c': {'paired': True, 'id': '', 'nest': {'from': 'Gran'}}, 'invite': 'NEST1-x'}))
        self.assertIn('If Gran made your space again', answer['words'])
        self.assertEqual(answer['sent'], [['/api/control/nest-pair', {'invite': 'NEST1-x', 'nest': ''}]])
        app = (Path(__file__).resolve().parents[1] / 'dashboard' / 'app.js').read_text()
        self.assertIn('nestKitCard(c), nestPairCard(c)', app)

    def test_the_page_looks_again_while_a_later_nest_is_at_work(self):
        busy, idle = page(
            ('nestBusy', {'client': {}, 'more_nests': [{'id': 'n2', 'status': {'state': 'uploading'}}]}),
            ('nestBusy', {'client': {}, 'more_nests': [{'id': 'n2', 'status': {'state': 'completed'}}]}),
        )
        self.assertEqual((busy, idle), (True, False))
        # A look inside a restore point is followed until its answer comes, for a quarter
        # of an hour at most.
        looking, given_up = page(
            ('nestBusy', {'client': {'browse': {'running': True, 'at': time.time() - 120}}}),
            ('nestBusy', {'client': {'browse': {'running': True, 'at': time.time() - 1000}}}),
        )
        self.assertEqual((looking, given_up), (True, False))

    def test_a_save_pressed_right_after_typing_is_not_lost_to_a_redraw(self):
        # Drawn again only once the pointer is let go, after Save's click.
        [drawn] = page(('nestTypedSave', {}))
        self.assertEqual(drawn, [False, True])

    def test_a_restore_that_left_folders_out_is_not_shown_as_a_full_restore(self):
        def card(left_out):
            return {'id': '', 'restore': {'state': 'completed', 'message': 'Restored into /srv.', 'left_out': left_out}}

        part, whole = page(('nestRestore', card(['/home/anna/Documents'])), ('nestRestore', card([])))
        self.assertIn('Restore completed in part', part)
        self.assertNotIn('Restore completed in part', whole)
        self.assertIn('restore:in_part', marks('nestRestore', card(['/home/anna/Documents'])))
        self.assertIn('restore:completed', marks('nestRestore', card([])))

    def test_a_second_restore_of_a_day_is_offered_a_new_folder(self):
        def card(last):
            point = {'id': 'a1', 'time': '2026-12-15T08:35:00Z', 'paths': ['/srv/Photos']}
            return {'id': '', 'restore': {'state': 'completed', 'target': last}, 'snapshots': {'snapshots': [point]}}

        base = '/srv/Restored from Family Nest 2026-12-15'
        offered = page(*[('nestRestore', card(last)) for last in ('', base, base + ' 2', '/srv/Elsewhere')])
        wanted = [base, base + ' 2', base + ' 3', base]
        self.assertEqual(
            [[line for line in shown.split('\n') if line.startswith(base)] for shown in offered], [[w] for w in wanted]
        )

    def test_a_restore_point_chosen_on_one_nest_is_not_taken_to_another(self):
        def nest(id_, *points):
            return {'id': id_, 'snapshots': {'snapshots': [{'id': p, 'time': 0, 'paths': ['/srv']} for p in points]}}

        [shown] = page(('nestRestorePick', {'first': nest('', 'a1', 'a2'), 'second': nest('n2', 'b1'), 'choose': 'a2'}))
        self.assertEqual(shown, ['a2', 'b1'])


def restore_nest(*point_ids, restore=None, id_=''):
    """A nest as nest-state gives it, with these restore points listed (each holds two folders)."""
    points = [
        {'id': p, 'time': f'2026-12-1{i}T08:00:00Z', 'paths': ['/srv/Photos', '/srv/Documents']}
        for i, p in enumerate(point_ids)
    ]
    return {'id': id_, 'restore': restore or {}, 'snapshots': {'snapshots': points}}


@unittest.skipUnless(shutil.which('node'), 'needs node')
class RestoreChoiceTests(unittest.TestCase):
    """The Restore card keeps what the person chose while the page is drawn again (every 3
    seconds during an upload), never turns "all ticked" into the whole restore point, and
    never swaps a restore point that went for another one (the audit's C1 and C2)."""

    def flow(self, cards, steps, **more):
        [answer] = page(('nestRestoreFlow', {'cards': cards, 'steps': steps, **more}))
        return answer

    def test_a_folder_unticked_stays_unticked_after_the_page_is_drawn_again(self):
        nest = restore_nest('a1', 'a2')
        answer = self.flow([nest, nest], [['untick', '/srv/Documents'], ['redraw', 1], ['restore']])
        self.assertEqual([body['paths'] for body in answer['sent']], [['/srv/Photos']])
        self.assertNotIn('everything', answer['sent'][0])

    def test_every_folder_ticked_names_them_and_is_never_the_whole_restore_point(self):
        nest = restore_nest('a1')
        answer = self.flow([nest], [['restore']])
        self.assertEqual(
            answer['sent'],
            [
                {
                    'snapshot': 'a1',
                    'target': answer['sent'][0]['target'],
                    'paths': ['/srv/Photos', '/srv/Documents'],
                    'nest': '',
                }
            ],
        )

    def test_the_whole_restore_point_is_sent_only_when_chosen(self):
        nest = restore_nest('a1')
        answer = self.flow([nest, nest], [['everything'], ['redraw', 1], ['restore']])
        [body] = answer['sent']
        self.assertEqual((body['paths'], body['everything']), ([], True))
        # Chosen, then changed back: the folders again.
        answer = self.flow([nest], [['everything'], ['folders'], ['untick', '/srv/Photos'], ['restore']])
        self.assertEqual([b['paths'] for b in answer['sent']], [['/srv/Documents']])

    def test_the_folder_typed_stays_after_the_page_is_drawn_again(self):
        nest = restore_nest('a1')
        answer = self.flow([nest, nest], [['type', '/srv/Back from Gran'], ['redraw', 1], ['restore']])
        self.assertEqual(answer['sent'][0]['target'], '/srv/Back from Gran')

    def test_the_choice_of_one_point_is_not_taken_to_another(self):
        # Change your mind: a folder unticked on a2, then a1 chosen: a1 starts with every folder.
        nest = restore_nest('a1', 'a2')
        answer = self.flow([nest], [['choose', 'a2'], ['untick', '/srv/Photos'], ['choose', 'a1'], ['restore']])
        self.assertEqual(
            [(b['snapshot'], b['paths']) for b in answer['sent']], [('a1', ['/srv/Photos', '/srv/Documents'])]
        )

    def test_a_restore_point_the_nest_removed_is_said_and_restore_waits_for_another(self):
        before, after = restore_nest('a1', 'a2'), restore_nest('a2')
        answer = self.flow([before, after], [['choose', 'a1'], ['redraw', 1], ['restore']])
        self.assertEqual(answer['sent'], [])
        self.assertTrue(answer['off'])
        self.assertIn('is no longer at the nest', answer['words'])
        # Another one chosen: Restore works again, with that one.
        answer = self.flow([before, after], [['choose', 'a1'], ['redraw', 1], ['choose', 'a2'], ['restore']])
        self.assertEqual([b['snapshot'] for b in answer['sent']], ['a2'])

    def test_a_restore_point_gone_at_the_nest_is_said_in_the_nest_s_words(self):
        gone = (
            'That backup is no longer at the nest: the nest’s clean-up deleted it. Look again and choose another backup'
        )
        nest = restore_nest('a1')
        answer = self.flow([nest], [['restore']], answer={'ok': False, 'error': 'E21', 'message': gone})
        self.assertIn(gone, answer['said'])
        self.assertIn(gone, answer['words'])

    def test_nothing_ticked_sends_nothing(self):
        nest = restore_nest('a1')
        answer = self.flow([nest], [['untick', '/srv/Photos'], ['untick', '/srv/Documents'], ['restore']])
        self.assertEqual(answer['sent'], [])
        self.assertIn('Tick at least one folder', answer['said'])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class NestWhileRestoringTests(unittest.TestCase):
    def test_stop_backing_up_and_pairing_again_wait_for_a_restore_from_that_nest(self):
        running = {'state': 'running', 'message': 'Restoring 40%'}
        pair, idle = page(
            (
                'nestPair',
                {'c': {'paired': True, 'id': '', 'nest': {'from': 'Gran'}, 'restore': running}, 'invite': 'NEST1-x'},
            ),
            ('nestPair', {'c': {'paired': True, 'id': '', 'nest': {'from': 'Gran'}}, 'invite': 'NEST1-x'}),
        )
        self.assertEqual(pair['sent'], [])
        self.assertIn('Files are being restored from this nest', pair['words'])
        self.assertEqual(len(idle['sent']), 1)
        app = (Path(__file__).resolve().parents[1] / 'dashboard' / 'app.js').read_text()
        forget = app[app.index('function nestForgetCard(') :]
        self.assertIn("object(m.restore).state === 'running'", forget[: forget.index('\n}\n')])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class DryRunTests(unittest.TestCase):
    """ "The next tidy-up removes exactly these" only for the keep numbers saved now and a dry
    run less than 6 hours old (host.rs current_preview acts on it only then)."""

    def card(self, retention, preview):
        host = {'late_after': 3 * 86400}
        slot = {
            'id': 's1',
            'name': 'Amy',
            'usage': {'used': 1e9, 'total': 2e9},
            'retention': retention,
            'preview': preview,
        }
        return page(('nestSlot', {'host': host, 'slot': slot}))[0]

    def preview(self, policy, age):
        removed = [{'time': '2026-11-01T02:00:00Z', 'short_id': 'old1'}]
        return {'at': time.time() - age, 'policy': policy, 'keep': [], 'remove': removed, 'future': []}

    def test_a_dry_run_for_the_numbers_saved_now_says_exactly_these(self):
        shown = self.card(
            {'daily': 7, 'weekly': 4, 'monthly': 6}, self.preview({'daily': 7, 'weekly': 4, 'monthly': 6}, 60)
        )
        self.assertIn('deletes exactly these', shown)
        # The server's own defaults for a slot with no numbers saved (host.rs DEFAULT_RETENTION).
        shown = self.card(None, self.preview({'daily': 7, 'weekly': 4, 'monthly': 6}, 60))
        self.assertIn('deletes exactly these', shown)

    def test_a_dry_run_for_other_numbers_or_hours_old_is_said_to_be_out_of_date(self):
        for retention, age in (
            ({'daily': 3, 'weekly': 4, 'monthly': 6}, 60),
            ({'daily': 7, 'weekly': 4, 'monthly': 6}, 7 * 3600),
        ):
            with self.subTest(retention=retention, age=age):
                shown = self.card(retention, self.preview({'daily': 7, 'weekly': 4, 'monthly': 6}, age))
                self.assertNotIn("exactly these", shown)
                self.assertIn('out of date', shown)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class SlotSaveTests(unittest.TestCase):
    def test_a_save_on_one_slot_is_not_dropped_while_another_slot_saves(self):
        [sent] = page(('nestSlotSaves', {}))
        # Slot b goes at once; slot a's new numbers go once its first save has answered; the
        # same numbers pressed again are one request.
        self.assertEqual(sorted(map(tuple, sent)), [('a', 7), ('a', 9), ('b', 7)])
        self.assertLess(sent.index(['b', 7]), sent.index(['a', 9]))
