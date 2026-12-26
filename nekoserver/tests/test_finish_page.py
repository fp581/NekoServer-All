"""The wizard's finishing page says how things stand for each app,
kept apart: installed, signed in, opens, tried by you; and for the server: a backup made,
a restore tried. Nothing is summed into one "all done". A test nobody tried, an empty
library included, is said as that and holds nothing up.

What each state is decided from is finish_states's (tests/test_finish_states.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import finish_states  # noqa: E402
import wizard  # noqa: E402


def state(word, reason=None):
    return {'state': word, 'reason': reason, 'action': None}


SUMMARY = {
    'outcome': 'pending',
    'apps': [
        {
            'id': 'jellyfin',
            'name': 'Jellyfin',
            'states': {
                'installed': state('done'),
                'login': state('done'),
                'address': state('done'),
                'tried': state('not_tested', 'empty_library'),
            },
        },
        {
            'id': 'sonarr',
            'name': 'Sonarr',
            'states': {
                'installed': state('done'),
                'login': state('failed', 'saved_login_refused'),
                'address': state('waiting', 'still_starting'),
            },
        },
    ],
    'server': {'backup': state('not_tested', 'has_not_run_yet'), 'restore': state('not_tested', 'nobody_tried_yet')},
    'tests': [
        {'id': 'play_video', **state('not_tested', 'empty_library')},
        {'id': 'phone_photo', **state('done')},
        {'id': 'tv_sound', **state('waiting', 'you_chose_later')},
    ],
}


class FinishPageTests(unittest.TestCase):
    def test_each_apps_states_are_said_apart(self):
        lines = wizard.states_lines(SUMMARY)
        self.assertIn("How things stand: Setup isn't finished yet. What is left is listed below.", lines)
        jellyfin = lines.index('  Jellyfin:')
        self.assertEqual(
            lines[jellyfin + 1 : jellyfin + 5],
            [
                '    - Installed: done',
                '    - Login details verified: done',
                '    - Opens on the server: done',
                '    - Tested by you: not tested yet (your library is empty. Add a video or a song you own, then test it)',
            ],
        )
        # An app without a test has no "tried" at all; a failed and a waiting state say why.
        sonarr = lines.index('  Sonarr:')
        self.assertEqual(
            lines[sonarr + 1 : sonarr + 4],
            [
                '    - Installed: done',
                "    - Login details verified: failed (NekoServer couldn't sign in with the saved login)",
                '    - Opens on the server: waiting (it is still starting; check again in a minute)',
            ],
        )
        backups = lines.index('  Backups:')
        self.assertEqual(
            lines[backups + 1 : backups + 3],
            [
                "    - Backup: not tested yet (this backup hasn't run yet)",
                '    - Restore test: not tested yet (nobody has tested this yet)',
            ],
        )

    def test_open_tests_are_listed_and_hold_nothing_up(self):
        lines = wizard.states_lines(SUMMARY)
        self.assertIn(wizard.OPEN_TESTS, lines)
        self.assertIn(
            '  - Play a video in Jellyfin: not tested yet (your library is empty. Add a video or a song you own, then '
            'test it)',
            lines,
        )
        # Put off with Test later: not tested yet, and nothing says anyone is reminded of it.
        self.assertIn('  - Sound comes from the TV: not tested yet', lines)
        self.assertFalse([line for line in lines if 'A photo taken on the phone' in line])  # done: not listed
        # Nothing to try: no such list.
        self.assertFalse(
            [line for line in wizard.states_lines({**SUMMARY, 'tests': []}) if 'whenever you like' in line]
        )

    def test_no_line_sums_everything_into_one_word(self):
        said = ' '.join(wizard.states_lines({**SUMMARY, 'outcome': 'ready'})).lower()
        for word in ('all done', 'everything works', 'all passed', 'fully'):
            self.assertNotIn(word, said)
        self.assertEqual(
            (wizard.OUTCOMES['ready'], wizard.OUTCOMES['ready_unscheduled'], wizard.OUTCOMES['attention']),
            (
                'Setup complete. Backups and updates are scheduled.',
                'Setup complete.',
                "Setup isn't finished yet. Something failed: it is listed below.",
            ),
        )

    def test_every_reason_and_state_the_judge_can_give_has_its_words(self):
        source = (ROOT / 'finish_states.py').read_text()
        import re

        reasons = set(re.findall(r"row\([A-Z_]+, '([a-z_]+)'", source))
        self.assertTrue(reasons)
        self.assertEqual(reasons - set(wizard.REASONS) - set(wizard.WHOLE_STATES), set())
        self.assertEqual(set(wizard.STATE_WORDS), {'done', 'failed', 'not_tested', 'waiting'})
        self.assertEqual({test for test, *_ in finish_states.APP_TESTS} - set(wizard.TEST_TITLES), set())
        self.assertEqual(set(finish_states.TV_TESTS) - set(wizard.TEST_TITLES), set())

    def test_the_screen_shows_them_and_a_server_that_cannot_be_read_says_nothing(self):
        said = []
        with (
            mock.patch.object(wizard, 'show_end'),
            mock.patch.object(wizard, 'planned', return_value=(['system'], {'system': {'status': 'success'}})),
        ):
            wizard.finishing_screen({'data_mount': '/srv/nekoserver'}, {}, output=said.append, summary=SUMMARY)
            self.assertIn('    - Installed: done', said[said.index('  Jellyfin:') + 1 :])
            said.clear()
            wizard.finishing_screen({'data_mount': '/srv/nekoserver'}, {}, output=said.append)
            self.assertFalse([line for line in said if 'How things stand' in str(line)])
        # A PC where no app was installed is not probed at all: nothing to check, nothing said.
        with mock.patch.object(finish_states, 'collect', side_effect=AssertionError('probed')):
            self.assertEqual(wizard.read_states({'data_mount': '/nonexistent/neko-test'}, ['system']), (None, None))

    def test_final_checks_that_could_not_run_are_never_called_ready(self):
        # The apps are there, but their final checks stopped: "not finished yet", said in
        # the terminal (and so in the window, which shows its lines) with what to do.
        with (
            mock.patch.object(wizard.Path, 'is_dir', return_value=True),
            mock.patch.object(finish_states, 'collect', side_effect=OSError('no app drive')),
        ):
            summary, unchecked = wizard.read_states({'data_mount': '/nonexistent/neko-test'}, ['system'])
        self.assertIsNone(summary)
        self.assertIn('could not finish its last checks of the apps', unchecked)
        self.assertIn('sudo bash install.sh', unchecked)
        self.assertEqual(wizard.judge(left(), True, None, unchecked)['outcome'], 'pending')
        said = []
        with (
            mock.patch.object(wizard, 'show_end'),
            mock.patch.object(wizard, 'planned', return_value=(['system'], {'system': {'status': 'success'}})),
        ):
            wizard.finishing_screen(
                {'data_mount': '/srv/nekoserver'}, {}, output=said.append, checkup=True, unchecked=unchecked
            )
        text = '\n'.join(map(str, said))
        self.assertNotIn(wizard.ready_said(0), text)
        self.assertIn(wizard.headline({'outcome': 'pending', 'optional': 0}, 1, 1, 0), text)
        self.assertIn(unchecked, text)


def left(**groups):
    """The run's steps by how they ended (wizard.step_groups), every step done but these."""
    return {'plan': ['system', 'docker'], 'broken': [], 'waiting': [], 'blocked': [], 'optional': [], **groups}


class OneOutcomeTests(unittest.TestCase):
    """The terminal's headline, the window's heading, its badge and its label say one
    outcome, never "Ready" beside "Setup is incomplete", or "FINISHED" whatever happened."""

    READY = {'outcome': 'ready', 'pending': [], 'scheduled': True}
    OPTIONAL = {
        'outcome': 'ready',
        'pending': [{'id': 'step:assistant', 'optional': True, **state('failed', 'step_did_not_finish')}],
    }
    CASES = (
        # (what, the steps, the first checkup, the summary, the outcome, optional left)
        ('every check passed', left(), True, READY, 'ready', 0),
        ('an optional extra failed', left(optional=['assistant']), True, OPTIONAL, 'ready', 1),
        ('a needed step failed', left(broken=['docker']), None, {'outcome': 'attention'}, 'attention', 0),
        ('a needed step waits', left(waiting=['tailscale']), None, {'outcome': 'pending'}, 'pending', 0),
        ('a step waits for another', left(blocked=['gateway_tailnet']), None, READY, 'pending', 0),
        ('the first checkup failed', left(), False, READY, 'attention', 0),
        ('a check of the server is still to come', left(), True, {'outcome': 'pending'}, 'pending', 0),
        ('a check of the server failed', left(), True, {'outcome': 'attention'}, 'attention', 0),
        ('nothing is known of the steps', left(plan=[]), None, None, 'attention', 0),
        ('every step done, nothing read', left(), True, None, 'ready', 0),
    )

    def test_one_outcome_for_each_case(self):
        for what, steps, checkup, summary, outcome, optional in self.CASES:
            with self.subTest(what):
                self.assertEqual(wizard.judge(steps, checkup, summary), {'outcome': outcome, 'optional': optional})

    def test_every_part_of_the_screen_says_that_outcome(self):
        for what, steps, checkup, summary, outcome, _ in self.CASES:
            with self.subTest(what):
                judged = wizard.judge(steps, checkup, summary)
                said = wizard.headline(judged, 9, 10, len(steps['broken']) + len(steps['waiting']))
                heading = wizard.finish_heading(summary or {}, judged)[0]
                badge, label = wizard.OUTCOME_BADGE[outcome]
                ready = outcome == 'ready'
                # Ready is told by the outcome's own words (wizard.ready_said, OUTCOMES), not by
                # looking for "ready" in them: reworded, the check still holds.
                self.assertEqual(said.startswith(wizard.ready_said(0)), ready, said)
                ready_headings = (wizard.OUTCOMES['ready'], wizard.OUTCOMES['ready_unscheduled'])
                self.assertEqual(heading in ready_headings or heading.startswith(wizard.ready_said(0)), ready, heading)
                self.assertEqual((badge == 'Complete', label == 'Setup complete'), (ready, ready))
        self.assertEqual(wizard.OUTCOME_BADGE['attention'], ('Action required', 'Something failed'))

    def test_an_optional_extra_left_is_said_and_counted(self):
        judged = wizard.judge(left(optional=['assistant']), True, self.OPTIONAL)
        # Said, and named on the page's Optional list (not counted in the heading).
        self.assertEqual(judged['optional'], 1)
        self.assertEqual(wizard.headline(judged, 9, 10, 0), 'Setup complete. You can finish these steps later.')
        self.assertEqual(
            wizard.finish_heading(self.OPTIONAL, judged)[0], 'Setup complete. You can finish these steps later.'
        )
        two = wizard.judge(left(optional=['assistant', 'tv']), True, self.READY)
        self.assertEqual(two['optional'], 2)
        self.assertEqual(wizard.headline(two, 9, 10, 0), 'Setup complete. You can finish these steps later.')
        # Without the run's outcome the page says the summary's own, as before.
        self.assertEqual(wizard.finish_heading({'outcome': 'pending'})[0], wizard.OUTCOMES['pending'])

    def test_the_screen_says_the_summarys_outcome_too(self):
        """Every step finished and the checkup passed, but a saved login was refused: the
        terminal must not say "NekoServer is ready!" or "Installation complete"."""
        said = []
        with (
            mock.patch.object(wizard, 'show_end'),
            mock.patch.object(wizard, 'planned', return_value=(['system'], {'system': {'status': 'success'}})),
        ):
            complete = wizard.finishing_screen(
                {'data_mount': '/srv/nekoserver'}, {}, output=said.append, checkup=True, summary=SUMMARY
            )
        text = '\n'.join(said)
        self.assertTrue(complete)  # every step finished: the exit code is as before
        self.assertIn(wizard.headline({'outcome': 'pending', 'optional': 0}, 1, 1, 0), text)
        self.assertNotIn(wizard.ready_said(0), text)
        self.assertNotIn(wizard.OUTCOMES['ready'], text)
        self.assertIn('Look at "How things stand" above', text)


if __name__ == '__main__':
    unittest.main()
