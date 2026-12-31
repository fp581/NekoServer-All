"""Steam on your TV: the Big Picture question, asked once and saved, and the login
autostart entry it adds or takes away, never one of someone else's or one reached
through a link."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import pwd
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup  # noqa: E402
import questions  # noqa: E402
from modules import tv  # noqa: E402

STEAM = '/usr/bin/steam'
OURS = tv.desktop_entry('Steam Big Picture', STEAM + ' -gamepadui', 'steam')


class Ctx:
    def __init__(self, config):
        self.config, self.apply, self.logs, self.saved = config, True, [], 0

    def log(self, message):
        self.logs.append(message)

    def persist_config(self):
        self.saved += 1


def typed(*values):
    """A terminal where these answers are typed, one after the other."""
    given = iter(values)
    return lambda question='': next(given)


class BigPictureQuestionTests(unittest.TestCase):
    def test_asked_once_saved_and_enter_alone_means_yes(self):
        ctx = Ctx({'tv': {'wanted': True}})
        asked = []

        def prompt(question=''):
            asked.append(question)
            return ''

        with mock.patch.object(guided_setup, 'interactive', return_value=True):
            self.assertTrue(tv.big_picture(ctx, prompt, output=lambda line: None))
            self.assertEqual(ctx.config['tv'], {'wanted': True, 'big_picture': True})
            self.assertEqual(ctx.saved, 1)
            self.assertIn('Open Steam in Big Picture mode when this server starts?', asked[0])
            self.assertIn('Enter alone means yes', asked[0])
            # A later run takes the saved answer and asks nothing.
            self.assertTrue(tv.big_picture(ctx, typed(), output=lambda line: None))
        self.assertEqual((len(asked), ctx.saved), (1, 1))

    def test_no_is_saved_and_kept(self):
        ctx = Ctx({})
        said = []
        with mock.patch.object(guided_setup, 'interactive', return_value=True):
            self.assertFalse(tv.big_picture(ctx, typed('maybe', 'no'), output=said.append))
            self.assertFalse(tv.big_picture(ctx, typed(), output=said.append))
        self.assertEqual(ctx.config['tv'], {'big_picture': False})
        self.assertEqual(said, ['Please type yes or no.'])

    def test_not_asked_without_a_keyboard(self):
        ctx = Ctx({'tv': {}})
        with mock.patch.object(guided_setup, 'interactive', return_value=False):
            self.assertFalse(tv.big_picture(ctx, typed()))
            self.assertEqual((ctx.config['tv'], ctx.saved), ({}, 0))
            # A saved answer still counts.
            ctx.config['tv']['big_picture'] = True
            self.assertTrue(tv.big_picture(ctx, typed()))

    def test_left_for_later_is_no_and_not_saved(self):
        ctx = Ctx({})

        def leave(question=''):
            raise EOFError

        with mock.patch.object(guided_setup, 'interactive', return_value=True):
            self.assertFalse(tv.big_picture(ctx, leave, output=lambda line: None))
        self.assertEqual((ctx.config['tv'], ctx.saved), ({}, 0))

    def test_the_setup_window_shows_it_with_yes_as_its_main_button(self):
        page = questions.window('tv_big_picture')
        self.assertEqual(page['title'], 'Open Steam in Big Picture mode when this server starts?')
        self.assertIn("Big Picture is Steam's full-screen view", page['hint'])
        self.assertEqual([choice['answer'] for choice in page['choices']], ['yes', 'no'])
        self.assertEqual(page['main'], 'yes')

    def test_on_only_when_answered_yes_and_the_tv_is_not_switched_off(self):
        self.assertFalse(tv.big_picture_on({}))
        self.assertFalse(tv.big_picture_on({'tv': {'big_picture': False}}))
        self.assertTrue(tv.big_picture_on({'tv': {'big_picture': True}}))
        self.assertFalse(tv.big_picture_on({'tv': {'big_picture': True, 'wanted': False}}))


class AutostartTests(unittest.TestCase):
    """The TV step run with everything but its launchers and its report left out."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'home'
        self.home.mkdir()
        self.root = Path(tmp.name) / 'ssd'
        (self.root / 'reports').mkdir(parents=True)
        me = pwd.getpwuid(os.getuid())
        self.user = mock.Mock(pw_uid=me.pw_uid, pw_gid=me.pw_gid, pw_name=me.pw_name)
        self.autostart = self.home / tv.AUTOSTART

    def run_step(self, big_picture, rows=()):
        opts = {'wanted': True, 'big_picture': big_picture, 'desktop_shortcuts': False}
        ctx = Ctx({'tv': {**opts, 'bluetooth': False, 'keep_awake': False}})
        with (
            mock.patch.object(tv, 'not_possible', return_value=None),
            mock.patch.object(tv.host, 'current', return_value=mock.Mock()),
            mock.patch.object(tv, 'checked_places', return_value=(self.user, self.home, self.root)),
            mock.patch.object(tv, 'flatpak_steam', return_value=None),
            mock.patch.object(tv, 'expected_programs', return_value=(STEAM, '/usr/bin/firefox')),
            mock.patch.object(tv, 'graphics', return_value=['intel']),
            mock.patch.object(tv, 'packages_installed', return_value=None),
            mock.patch.object(tv, 'find_program', return_value=None),
            mock.patch.object(tv, 'browser', return_value=None),
            mock.patch.object(tv, 'programs_are_there'),
            mock.patch.object(tv, 'confirmed_rows', return_value=list(rows)),
            mock.patch.object(guided_setup, 'interactive', return_value=False),
        ):
            self.result = tv.run(ctx)
        return ctx

    def recorded(self):
        return json.loads((self.root / tv.REPORT).read_text())['launchers_sha256']

    def test_written_when_on_and_recorded_for_the_uninstaller(self):
        self.run_step(True)
        self.assertEqual(self.autostart.read_text(), OURS)
        self.assertIn('X-NekoServer-Managed=true', OURS)
        self.assertTrue(os.access(self.autostart, os.X_OK))
        self.assertIn(tv.AUTOSTART, self.recorded())

    def test_tests_not_confirmed_are_left_for_later(self):
        # An add from the dashboard has no terminal to confirm the tests in: the step's own
        # work is done, and the tests wait for the person (no Try again can do them).
        self.run_step(False, [{'check': 'tv:steam', 'status': 'needs_setup'}])
        self.assertIs(self.result['later'], True)
        self.assertIn('sudo bash install.sh', self.result['reason'])

    def test_taken_away_when_off(self):
        self.run_step(True)
        ctx = self.run_step(False)
        self.assertFalse(self.autostart.exists())
        self.assertNotIn(tv.AUTOSTART, self.recorded())
        self.assertTrue(any('no longer starts in Big Picture' in line for line in ctx.logs))
        # The menu's own Big Picture shortcut stays.
        self.assertTrue((self.home / '.local/share/applications/nekoserver-steam.desktop').is_file())

    def test_one_of_someone_elses_is_kept_when_off_and_refused_when_on(self):
        self.autostart.parent.mkdir(parents=True)
        theirs = '[Desktop Entry]\nExec=steam -bigpicture\n'
        self.autostart.write_text(theirs)
        self.autostart.chmod(0o755)
        self.run_step(False)
        self.assertEqual(self.autostart.read_text(), theirs)
        with self.assertRaisesRegex(RuntimeError, 'Setup leaves your shortcut as it is'):
            self.run_step(True)
        self.assertEqual(self.autostart.read_text(), theirs)

    def test_never_through_a_link(self):
        elsewhere = self.home / 'elsewhere.desktop'
        elsewhere.write_text(OURS)
        self.autostart.parent.mkdir(parents=True)
        self.autostart.symlink_to(elsewhere)
        self.run_step(False)
        self.assertTrue(self.autostart.is_symlink())
        self.assertEqual(elsewhere.read_text(), OURS)
        with self.assertRaisesRegex(RuntimeError, 'is a link to another place'):
            self.run_step(True)
        self.assertTrue(self.autostart.is_symlink())
        # A link on the way there (the autostart folder itself) is refused too.
        self.autostart.unlink()
        self.autostart.parent.rmdir()
        (self.home / 'theirs').mkdir()
        self.autostart.parent.symlink_to(self.home / 'theirs')
        with self.assertRaisesRegex(RuntimeError, 'is a link to another place'):
            self.run_step(True)
        self.assertEqual(list((self.home / 'theirs').iterdir()), [])


if __name__ == '__main__':
    unittest.main()


class SwitchedOffTests(unittest.TestCase):
    def test_switched_off_is_skipped_by_choice_even_without_a_desktop(self):
        # An upgrade checks that every step that worked before still works: a switched-off
        # option must stay "done" (skipped), never become "not available on this system".
        ctx = Ctx({'tv': {'wanted': False}})
        with mock.patch.object(tv, 'not_possible', side_effect=AssertionError('checked a desktop')):
            self.assertIsNone(tv.run(ctx))
        self.assertIn('Steam on your TV: skipped, because it is switched off in setup.', ctx.logs)

    def test_switched_on_still_checks_the_pc(self):
        ctx = Ctx({'tv': {'wanted': True}})
        unavailable = {'status': 'unavailable', 'reason': 'No desktop on this PC'}
        with mock.patch.object(tv, 'not_possible', return_value=unavailable):
            self.assertEqual(tv.run(ctx), unavailable)
