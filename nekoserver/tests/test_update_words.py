"""On a server set up already, setup does not say a first install's words: "Nothing is
installed yet", "Apps to install", "a PIN you choose", "about an hour", and the welcome's
list of what a first install does."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import explanations  # noqa: E402
import neko_common  # noqa: E402

SETTINGS = {'media_apps': {'photos': True, 'movies': True, 'music': True}, 'photos': {'deploy_immich': True}}


def sections(exists):
    with mock.patch.object(neko_common, 'server_exists', return_value=exists):
        return dict(explanations.review(SETTINGS))


class UpdateWordsTests(unittest.TestCase):
    def test_a_first_install_keeps_its_words(self):
        first = sections(False)
        self.assertIn('Apps to install', first)
        # The PIN is chosen (or made) on the accounts page, which comes before the review.
        self.assertIn('The dashboard, with the PIN from the accounts page', first['Always set up'])
        self.assertNotIn('PIN you choose', ' '.join(first['Always set up']))
        self.assertTrue(first['What happens next'][0].startswith('Setup takes about an hour'))

    def test_an_update_says_what_is_there_and_kept(self):
        update = sections(True)
        self.assertIn('Apps on this server', update)
        self.assertNotIn('Apps to install', update)
        self.assertIn('The dashboard, with the PIN it has', update['Always set up'])
        self.assertIn('Your accounts, settings and files stay as they are.', update['What happens next'][0])

    def test_the_update_welcome_is_short_and_says_nothing_changes_before_the_approval(self):
        import wizard

        said = ' '.join(wizard.UPDATE_WELCOME)
        self.assertIn('nothing changes until you approve', said)
        self.assertNotIn('Have ready', said)

    def test_a_first_install_has_no_settings_yet_and_gets_the_full_welcome(self):
        # A fresh install has no settings yet (None): the welcome must not stop on that.
        import wizard

        # (Each ends with the line on this Linux's support: tests/test_linux_support.py.)
        with mock.patch.object(neko_common, 'server_exists', return_value=False) as exists:
            self.assertEqual(wizard.welcome(None)[: len(wizard.WELCOME)], wizard.WELCOME)
        exists.assert_called_once_with({})
        with mock.patch.object(neko_common, 'server_exists', return_value=True):
            said = wizard.welcome({'data_mount': '/srv/nekoserver'})
            self.assertEqual(said[: len(wizard.UPDATE_WELCOME)], wizard.UPDATE_WELCOME)


class SourcesSaidTests(unittest.TestCase):
    def test_the_review_says_the_sources_are_asked_once_prowlarr_runs(self):
        asked = sections(False)['Setup stops to ask you']
        self.assertIn('Which download sources to add (the recommended ones are ticked), once Prowlarr runs', asked)
        none = {**SETTINGS, 'media_apps': {'photos': True, 'movies': False, 'music': False}}
        with mock.patch.object(neko_common, 'server_exists', return_value=False):
            asked = dict(explanations.review(none))['Setup stops to ask you']
        self.assertFalse([line for line in asked if 'download sources' in line])

    def test_a_first_install_says_the_backup_password_is_asked(self):
        """The monthly-backup step stops for the backup password after the approval, and the
        welcome says so."""
        line = 'Choose a password to encrypt your saved app logins. Enter it twice'
        self.assertIn(line, sections(False)['Setup stops to ask you'])
        self.assertNotIn(line, sections(True)['Setup stops to ask you'])


if __name__ == '__main__':
    unittest.main()


class SecondRunWindowWordsTests(unittest.TestCase):
    """Run again on an installed server ("Change apps or settings"), the setup window says
    what the terminal says ("Nothing changes until you approve"), not "Nothing is installed
    yet" or "Nothing has been installed yet": the words come with the review, as the title
    does."""

    def review(self, exists):
        import threading
        import types

        import setup_gui

        window = types.SimpleNamespace(lock=threading.Lock(), config=SETTINGS, storage_lines=[])
        with mock.patch.object(neko_common, 'server_exists', return_value=exists):
            return setup_gui.Window._review(window)

    def test_an_installed_server_is_not_told_nothing_is_installed(self):
        again = self.review(True)
        self.assertEqual(again['title'], 'Review your changes')
        self.assertEqual(again['intro'], explanations.REVIEW_INTRO_AGAIN)
        self.assertEqual(again['note'], explanations.CHOOSE_NOTE_AGAIN)
        self.assertNotIn('installed yet', again['intro'] + again['note'])

    def test_a_first_install_names_the_next_page_and_when_apps_are_set_up(self):
        first = self.review(False)
        self.assertEqual(
            first['intro'],
            'The programs setup needs are installed. Setup installs the apps you chose after you approve. Check your choices first.',
        )
        self.assertEqual(
            first['note'],
            'The programs setup needs are installed. Setup installs the apps you chose after you approve. Next, you choose where to store your apps and files.',
        )
