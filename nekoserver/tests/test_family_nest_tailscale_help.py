"""Family Nest's Tailscale help, as the dashboard draws it (dashboard_harness.mjs).

The nest's slot card says the two Tailscale steps (share this server with the family
member's login, which they must accept; add the access rule, with its Copy button) and
links to Tailscale's admin console. The backing-up server's card says how to accept the
share and links to Machines. Both use each server's own names, never an example name."""

import shutil
import unittest

from test_dashboard_page import page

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
        self.assertIn("Let Amy reach this server (Tailscale)", words)
        self.assertIn('Share this server with Amy', words)
        # The name the Machines list shows, not the full address (seen on the VMs).
        self.assertIn('find nest-box,', words)
        self.assertNotIn('ts.net', words)
        self.assertIn('amy@example.org', words)
        self.assertIn('Amy must accept it', words)
        self.assertIn(RULE, words)
        self.assertIn('Copy', words)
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
        self.assertIn('put their Tailscale email in place of family-member@example.com', help_['words'])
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
        self.assertIn('The family member must accept it', slot['words'])


if __name__ == '__main__':
    unittest.main()
