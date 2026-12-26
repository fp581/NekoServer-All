"""An app's account check that could not try the saved password (the app lets this PC in
without one, has password sign-in off, or wants two-factor) says so by a code, never by
the sentence the setup log shows: reworded, such a login still never counts as signed in."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_setup  # noqa: E402

ENTRY = {'username': 'neko_a', 'password': 'pw', 'allow_create': False}


class LetInClient:
    """An app in Basic sign-in that hands its page to anyone (no password asked)."""

    def __init__(self):
        self.headers = {}
        self.jar = mock.Mock()

    def call(self, path, *_, **__):
        return b'{"apiKey": "key123"}'


def signs_in(app, check, note):
    with (
        mock.patch.object(account_setup.store, 'get', return_value=dict(ENTRY)),
        mock.patch.object(account_setup, 'verify_project', return_value=8989),
        mock.patch.object(account_setup, 'wait'),
        mock.patch.object(account_setup, check, return_value=note),
    ):
        return account_setup.signs_in({}, app, client_factory=lambda *_: mock.Mock())


class NotTriedTests(unittest.TestCase):
    def test_a_login_let_in_without_a_password_is_never_signed_in_whatever_the_words(self):
        """The key test: the note the check gives, with its words reworded since."""
        note = account_setup.arr_password_proved(LetInClient(), ENTRY, 'basic', 'key123')
        with mock.patch.object(account_setup, 'ARR_LET_IN', 'Reworded: not tried, the app lets home computers in.'):
            self.assertIsNone(signs_in('sonarr', 'arr', note))

    def test_each_not_tried_note_is_not_known_and_none_is_signed_in(self):
        for app, check, note in (
            ('sonarr', 'arr', account_setup.NOT_TRIED_LET_IN),
            ('qbittorrent', 'qbittorrent', account_setup.NOT_TRIED_LET_IN),
            ('seerr', 'seerr', account_setup.NOT_TRIED_PASSWORD_OFF),
            ('nextcloud', 'nextcloud', account_setup.NOT_TRIED_TWO_FACTOR),
        ):
            with self.subTest(app):
                self.assertIsNone(signs_in(app, check, note))
                self.assertTrue(signs_in(app, check, None))

    def test_the_setup_log_says_the_same_words_as_before(self):
        for app, note, words in (
            ('sonarr', account_setup.NOT_TRIED_LET_IN, account_setup.ARR_LET_IN),
            ('qbittorrent', account_setup.NOT_TRIED_LET_IN, account_setup.QBITTORRENT_LET_IN),
            ('seerr', account_setup.NOT_TRIED_PASSWORD_OFF, account_setup.SEERR_PASSWORD_OFF),
            ('nextcloud', account_setup.NOT_TRIED_TWO_FACTOR, account_setup.NEXTCLOUD_TWO_FACTOR),
            ('jellyfin', None, account_setup.LOGIN_VERIFIED),
        ):
            with self.subTest(app):
                self.assertEqual(account_setup.note_words(app, note), words)


if __name__ == '__main__':
    unittest.main()
