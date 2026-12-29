"""The Updates page and Immich's next major version, which upgrades the photo database
(maintenance/immich_upgrade.rs): what the owner reads before choosing it, that it cannot be
chosen without the room it needs, and what the page says while it runs and afterwards."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import unittest

from test_dashboard_page import marks, page, status

GB = 1_000_000_000
SIG = 'ab12cd34ef56ab78'


def version(apps_free=61 * GB, **more):
    drives = [
        {'drive': 'data', 'needed': 14 * GB, 'free': apps_free},
        {'drive': 'media', 'needed': 9 * GB, 'free': 820 * GB},
    ]
    return {
        'version': 'v4.0.1',
        'sig': SIG,
        'first_seen': 1,
        'installs_from': 2,
        'major': True,
        'needs': {'minutes': 25, 'drives': drives},
        **more,
    }


def window(chosen, press=None):
    (seen,) = page(('immichUpgrade', {'installed': 'v3.4.3', 'version': chosen, 'press': press}))
    seen['said'] = seen['said'].replace('\xa0', ' ')  # a size never breaks across lines
    return seen


def apps_tab(waiting, record=None):
    app = {'app': 'immich', 'installed': 'v3.4.3', 'waiting': waiting, 'history': {}}
    return status(waiting_updates={'settle_days': 7, 'apps': [app], 'immich_upgrade': record}, backups=[])


def said_of(record):
    (words,) = page(('appsTabWords', apps_tab([], {'version': 'v4.0.1', **record})))
    return words


class ImmichUpgradePageTests(unittest.TestCase):
    def test_the_card_offers_the_explanation_before_any_button_that_installs(self):
        shown = marks('appsTabWords', apps_tab([version()]))
        self.assertIn('about-immich', shown)
        self.assertNotIn('update-now:immich', shown)
        fix = {'version': 'v3.4.4', 'sig': 'cd12cd34ef56ab78', 'first_seen': 1, 'installs_from': 2}
        self.assertLessEqual({'about-immich', 'update-now:immich'}, marks('appsTabWords', apps_tab([version(), fix])))

    def test_the_window_says_what_changes_how_long_and_how_much_room(self):
        said = window(version())['said']
        for words in (
            'Immich 4 changes how your photo database is stored, and Immich 3 can’t read it after that',
            'Your photos and videos are not changed',
            'unavailable for about 25 minutes',
            'Your apps drive needs 14.0 GB free, and 61.0 GB is free.',
            'Your media drive needs 9.0 GB free, and 820 GB is free.',
            'you can’t go back to Immich 3 without losing what was added since',
            'What changed',
            'Install at the next update night',
        ):
            self.assertIn(words, said)

    def test_each_button_sends_its_own_choice(self):
        for key, op in (('immich-now', 'update-run'), ('immich-next-night', 'update-now')):
            with self.subTest(key=key):
                sent = window(version(), press=key)['sent']
                self.assertEqual(sent, [['/api/control/' + op, {'app': 'immich', 'sig': SIG}]])

    def test_without_room_both_buttons_are_off_and_the_window_says_what_to_free(self):
        full = version(apps_free=9 * GB)
        seen = window(full, press='immich-now')
        self.assertEqual(dict(seen['controls']), {'immich-next-night': True, 'immich-now': True})
        self.assertEqual(seen['sent'], [])
        self.assertIn('Free up 5.0 GB more on it, then select Check for updates.', seen['said'])
        self.assertEqual(dict(window(version())['controls']), {'immich-next-night': False, 'immich-now': False})

    def test_a_version_chosen_for_the_night_can_be_taken_back(self):
        (words,) = page(('appsTabWords', apps_tab([version(approved=True)])))
        self.assertIn('Don’t install it', words)
        self.assertIn('installs at the next update night (you chose it)', words)
        (words,) = page(('appsTabWords', apps_tab([version()])))
        self.assertNotIn('Don’t install it', words)

    def test_the_steps_show_how_far_it_is(self):
        words = said_of({'state': 'running', 'step': 'upgrade'})
        self.assertIn('Updating to Immich 4', words)
        self.assertIn('Upgrading the database', words)
        self.assertIn('If anything fails, the previous Immich comes back by itself', words)

    def test_the_end_is_said_with_the_photos_checked_only_when_they_were(self):
        checked = 'Your photos were checked: all 48,213 files are there and unchanged.'
        done = said_of({'state': 'installed', 'files': 48213, 'photos_same': None, 'reason': ''})
        self.assertIn('Immich 4 is running.', done)
        self.assertIn(checked, done)
        undone = {'state': 'undone', 'files': 48213, 'photos_same': True, 'reason': 'the apps drive is full'}
        words = said_of(undone)
        self.assertIn('so the previous Immich is back, as it was before.', words)
        self.assertIn(checked, words)
        self.assertIn('The reason: the apps drive is full.', words)
        self.assertIn('NekoServer does not try again by itself', words)
        self.assertNotIn(checked, said_of({**undone, 'photos_same': None}))
        stopped = said_of({'state': 'stopped', 'reason': 'x', 'files': None, 'photos_same': None})
        self.assertIn('Nothing was changed.', stopped)
        broken = said_of({'state': 'broken', 'reason': 'x', 'files': 48213, 'photos_same': None})
        self.assertNotIn('is back', broken)
        self.assertNotIn(checked, broken)
        self.assertNotIn('immich-upgrade', marks('appsTabWords', apps_tab([], None)))


if __name__ == '__main__':
    unittest.main()
