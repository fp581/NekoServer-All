"""The family library on the Family Nest page (docs/family-sharing-design.md idea 6), as the dashboard
draws it (dashboard_harness.mjs): the library machine's sign-in, a family member's card
with the steps in their own names, adding one (their login shown once), and picking
their films and shows. Never an example name: the machine's and the member's own."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import unittest

from test_dashboard_page import marks, page

ON = {'state': 'on', 'name': 'nekotest-library', 'address': '100.101.1.2'}
APPS = [{'app': 'jellyfin', 'port': 8096}, {'app': 'navidrome', 'port': 4533}, {'app': 'seerr', 'port': 5055}]
CHOICES = {
    'jellyfin': [{'id': 'f1', 'name': 'Films'}, {'id': 's1', 'name': 'Shows'}],
    'navidrome': [{'id': '1', 'name': 'Music'}],
}
LIB = {
    'machine': ON,
    'apps': APPS,
    'seerr': True,
    'quality_cap': True,
    'choices': CHOICES,
    'members': [],
    'problems': [],
}
AMY = {
    'id': 'm-1',
    'name': 'Amy',
    'email': 'amy@example.org',
    'login': 'amy',
    'jellyfin': 'u1',
    'navidrome': '7',
    'seerr': 4,
    'libraries': [
        {'app': 'jellyfin', 'id': 'f1', 'name': 'Films'},
        {'app': 'jellyfin', 'id': 's1', 'name': 'Shows'},
        {'app': 'navidrome', 'id': '1', 'name': 'Music'},
    ],
    'way': 'picked',
    'marked': [],
    'streams': 2,
    'quality_mbps': 8,
    'movies_week': 5,
    'seasons_week': 3,
}
EXAMPLES = ('Gran', 'Dana', 'example.com')


@unittest.skipUnless(shutil.which('node'), 'needs node')
class LibraryMachineTests(unittest.TestCase):
    def test_not_signed_in_it_offers_the_sign_in_then_tailscale_s_link(self):
        asked, linked = page(
            ('libraryMachine', {**LIB, 'machine': {'state': 'sign_in'}}),
            ('libraryMachine', {**LIB, 'machine': {'state': 'sign_in', 'link': 'https://login.tailscale.com/a/x'}}),
        )
        self.assertIn('Sign the library in to Tailscale', asked['words'])
        self.assertIn('offers only Jellyfin, Navidrome and Seerr', asked['words'])
        self.assertEqual(linked['links'], ['https://login.tailscale.com/a/x'])

    def test_signed_in_it_names_the_machine_tailscale_gave_it(self):
        [card] = page(('libraryMachine', LIB))
        self.assertIn('Family members stream from nekotest-library,', card['words'])
        self.assertIn('Its Tailscale address is 100.101.1.2.', card['words'])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class MemberCardTests(unittest.TestCase):
    def test_the_steps_use_the_machine_s_and_the_member_s_own_names(self):
        [card] = page(('libraryMember', {'lib': LIB, 'member': AMY}))
        words = card['words']
        self.assertIn('find nekotest-library,', words)
        self.assertIn('send the share to amy@example.org', words)
        self.assertIn('They accept the share', words)
        self.assertIn('adds the server http://nekotest-library:8096 and signs in as amy', words)
        self.assertIn('http://nekotest-library:4533', words)
        self.assertIn('Seerr at http://nekotest-library:5055', words)
        self.assertIn('You approve every request', words)
        self.assertIn('Can ask in Seerr for 5 films and 3 seasons a week', words)
        self.assertIn('https://login.tailscale.com/admin/machines', card['links'])
        for example in EXAMPLES:
            self.assertNotIn(example, words)

    def test_the_card_says_plainly_which_way_is_in_use(self):
        cards = page(
            ('libraryMember', {'lib': LIB, 'member': AMY}),
            ('libraryMember', {'lib': LIB, 'member': {**AMY, 'marked': ['a'] * 12}}),
            ('libraryMember', {'lib': LIB, 'member': {**AMY, 'way': 'except', 'marked': ['a'] * 3}}),
            ('libraryMember', {'lib': LIB, 'member': {**AMY, 'way': 'all'}}),
        )
        shares = [card['shares'] for card in cards]
        self.assertEqual(
            shares,
            [
                'No films or shows chosen yet · Music: Music',
                '12 titles chosen · Music: Music',
                'Films and Shows, except 3 hidden titles · Music: Music',
                'Everything in Films and Shows · Music: Music',
            ],
        )
        # Nothing to pick for a member who sees everything.
        self.assertNotIn('Choose their films and shows', cards[3]['words'])
        self.assertIn('Choose their films and shows', cards[0]['words'])
        self.assertIn('Hide films or shows from them', cards[2]['words'])

    def test_devices_are_called_devices_and_a_cap_not_in_force_says_so(self):
        capped, uncapped = page(
            ('libraryMember', {'lib': LIB, 'member': AMY}),
            ('libraryMember', {'lib': {**LIB, 'quality_cap': False}, 'member': AMY}),
        )
        self.assertIn('2 devices signed in at once', capped['words'])
        self.assertIn('Medium (up to 8 Mbps)', capped['words'])
        self.assertNotIn('not in force', capped['words'])
        self.assertIn('Medium (up to 8 Mbps) (not active yet)', uncapped['words'])

    def test_switched_off_a_member_can_only_be_removed(self):
        [card] = page(('libraryMember', {'lib': {**LIB, 'apps': [], 'machine': {'state': 'off'}}, 'member': AMY}))
        self.assertIn('Remove Amy', card['words'])
        self.assertNotIn('Change what Amy gets', card['words'])
        self.assertNotIn('Choose their films and shows', card['words'])
        # The same by the button's key and the form's part, whatever their words.
        switched_off = {'lib': {**LIB, 'apps': [], 'machine': {'state': 'off'}}, 'member': AMY}
        self.assertIn('library-remove', marks('libraryMember', switched_off))
        self.assertNotIn('library-change', marks('libraryMember', switched_off))
        self.assertIn('library-change', marks('libraryMember', {'lib': LIB, 'member': AMY}))

    def test_an_app_that_did_not_answer_keeps_the_member_s_libraries_in_the_form(self):
        # Without its ticks, a Save would take the member's music away while Navidrome is slow.
        silent = {'jellyfin': CHOICES['jellyfin'], 'unanswered': {'navidrome': 'Navidrome did not answer'}}
        [card] = page(('libraryMember', {'lib': {**LIB, 'choices': silent}, 'member': AMY}))
        self.assertIn('Music (Navidrome)', card['words'])
        self.assertIn('Films (Jellyfin)', card['words'])

    def test_a_machine_not_signed_in_is_never_given_a_made_up_address(self):
        [card] = page(('libraryMember', {'lib': {**LIB, 'machine': {'state': 'sign_in'}}, 'member': AMY}))
        self.assertIn('Sign the library in to Tailscale above first.', card['words'])
        self.assertNotIn('http://', card['words'])


@unittest.skipUnless(shutil.which('node'), 'needs node')
class AddTests(unittest.TestCase):
    ADDED = {'id': 'm-2', 'name': 'Amy', 'login': 'amy', 'password': '3f9a-0c41-77be-d2e8'}

    def test_nothing_is_shared_by_default_and_the_choice_is_sent(self):
        [done] = page(
            (
                'libraryAdd',
                {
                    'lib': LIB,
                    'name': 'Amy',
                    'email': 'amy@example.org',
                    'tick': ['Films (Jellyfin)', 'Music (Navidrome)'],
                    'answer': {'ok': True, 'added': self.ADDED, 'notes': []},
                },
            )
        )
        [[_, body]] = done['sent']
        self.assertEqual(body['libraries'], ['jellyfin:f1', 'navidrome:1'])
        self.assertEqual(body['way'], 'picked')
        self.assertEqual((body['streams'], body['quality_mbps']), (2, 8))
        self.assertEqual((body['movies_week'], body['seasons_week']), (5, 5))
        self.assertEqual(body['email'], 'amy@example.org')
        self.assertEqual(done['added']['password'], '3f9a-0c41-77be-d2e8')

    def test_the_login_is_shown_once_with_what_did_not_work(self):
        [words] = page(('libraryAdded', {**self.ADDED, 'notes': ['Requests in Seerr are not set up for them: x']}))
        self.assertIn('Password: 3f9a-0c41-77be-d2e8', words)
        self.assertIn('won’t show it again', words)
        self.assertIn('Requests in Seerr are not set up', words)


@unittest.skipUnless(shutil.which('node'), 'needs node')
class PickTests(unittest.TestCase):
    FOUND = {
        'ok': True,
        'items': [
            {'id': 'aa', 'name': 'Star Wars', 'year': 1977, 'kind': 'Movie', 'marked': True},
            {'id': 'bb', 'name': 'Bluey', 'year': 2018, 'kind': 'Series', 'marked': False},
        ],
        'genres': ['Animation'],
        'ratings': ['PG'],
        'most': 200,
    }

    def test_picked_titles_are_ticked_and_ticking_one_shares_it(self):
        [done] = page(
            ('libraryPick', {'lib': LIB, 'member': AMY, 'found': self.FOUND, 'untick': 'Bluey · 2018 · series'})
        )
        self.assertIn('Ticked: shared with them.', done['words'])
        self.assertIn('Share all shown', done['words'])
        picked = {'lib': LIB, 'member': AMY, 'found': self.FOUND, 'untick': 'Bluey · 2018 · series'}
        self.assertIn('library-share-shown', marks('libraryPick', picked))
        self.assertEqual(done['sent'], [{'member': 'm-1', 'items': ['bb'], 'mark': True}])

    def test_with_everything_except_unticking_one_hides_it(self):
        member = {**AMY, 'way': 'except'}
        [done] = page(
            ('libraryPick', {'lib': LIB, 'member': member, 'found': self.FOUND, 'untick': 'Bluey · 2018 · series'})
        )
        self.assertIn('Unticked: hidden from them.', done['words'])
        # Bluey was seen (not marked), so it was ticked; unticking hides it.
        self.assertEqual(done['sent'], [{'member': 'm-1', 'items': ['bb'], 'mark': True}])


if __name__ == '__main__':
    unittest.main()
