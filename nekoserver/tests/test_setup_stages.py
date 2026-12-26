"""Where the person is in setup: the six stages (terminal and window), the steps under a
few headings with one status each, and the card a step that did not finish shows."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import failure_card  # noqa: E402
import guided_setup  # noqa: E402
import installer  # noqa: E402
import setup_gui  # noqa: E402
import setup_progress  # noqa: E402
import setup_stages  # noqa: E402
import wizard  # noqa: E402


class GroupTableTests(unittest.TestCase):
    """wizard.STEP_GROUPS is the one place the headings are kept: every step under one."""

    def test_every_step_has_exactly_one_heading(self):
        profiles = json.loads((ROOT / 'config.json').read_text())['profiles']
        modules = {path.stem for path in (ROOT / 'modules').glob('*.py') if not path.name.startswith('_')}
        every = set(wizard.STEPS) | modules | {step for steps in profiles.values() for step in steps}
        named = [step for _, steps in wizard.STEP_GROUPS for step in steps]
        self.assertEqual(sorted(set(named)), sorted(named), 'a step is under two headings')
        self.assertEqual(sorted(every - set(named)), [], 'a step has no heading in wizard.STEP_GROUPS')
        self.assertEqual(sorted(set(named) - every), [], 'a heading names a step setup does not have')

    def test_the_headings_are_plain_words(self):
        for title, _ in wizard.STEP_GROUPS:
            self.assertNotIn('—', title)
            self.assertNotRegex(title, r'(?i)docker|port|compose|systemd')


class GroupStatusTests(unittest.TestCase):
    CASES = (
        # (the steps' statuses, the step asking a question, the group's state)
        (['success', 'success'], None, 'success'),
        (['success', 'unavailable'], None, 'success'),
        (['unavailable', 'unavailable'], None, 'unavailable'),
        (['pending', 'pending'], None, 'pending'),
        (['success', 'pending'], None, 'pending'),
        (['success', 'running', 'pending'], None, 'running'),
        (['success', 'running'], 'b', 'needs_setup'),  # its step asks a question now
        (['success', 'needs_setup', 'pending'], None, 'needs_setup'),
        (['blocked', 'success'], None, 'pending'),
        (['failed', 'running'], None, 'failed'),  # a failure is never hidden by the next step
        (['failed', 'needs_setup'], None, 'failed'),
        (['success', 'blocked', 'failed'], None, 'failed'),
    )

    def test_one_status_for_a_group(self):
        for statuses, asking, expected in self.CASES:
            steps = [{'id': 'abc'[i], 'status': status} for i, status in enumerate(statuses)]
            self.assertEqual(setup_stages.group_status(steps, asking), expected, statuses)

    def test_an_optional_step_that_failed_does_not_fail_its_group(self):
        # Nor is it "completed": the terminal lists it under "Needs a look".
        steps = [{'id': 'media', 'status': 'success'}, {'id': 'assistant', 'status': 'failed', 'optional': True}]
        self.assertEqual(setup_stages.group_status(steps), 'needs_setup')
        steps[1]['optional'] = False
        self.assertEqual(setup_stages.group_status(steps), 'failed')

    def test_a_groups_state_is_a_key_and_its_words_are_apart(self):
        # The window takes the group's mark, colour and words from `state`, never from the
        # words; `status` carries the frozen words a window of 2.0.0-rc.14 reads its state from.
        steps = [{'id': 'a', 'status': 'success'}, {'id': 'b', 'status': 'failed'}]
        groups = setup_stages.grouped((('Ready', ('a', 'b')),), steps)
        self.assertEqual(
            [(g['id'], g['state'], g['status'], g['open']) for g in groups], [('a', 'failed', 'failed', True)]
        )
        self.assertEqual(setup_stages.OLD_STATUS_WORDS['needs_setup'], 'needs you')

    def test_the_groups_in_order_and_which_is_open(self):
        table = (('Ready', ('system', 'docker')), ('Apps', ('media',)), ('Checks', ('heartbeat',)))
        steps = [
            {'id': 'system', 'status': 'success'},
            {'id': 'docker', 'status': 'success'},
            {'id': 'media', 'status': 'running'},
            {'id': 'mystery', 'status': 'pending'},  # no heading: under the last, never left out
        ]
        groups = setup_stages.grouped(table, steps)
        self.assertEqual(
            [(g['title'], g['state'], g['status'], g['open'], g['steps']) for g in groups],
            [
                ('Ready', 'success', 'completed', False, ['system', 'docker']),
                ('Apps', 'running', 'running', True, ['media']),
                ('Checks', 'pending', 'waiting', False, ['mystery']),
            ],
        )


class StageTests(unittest.TestCase):
    def test_the_stage_for_each_kind_of_page(self):
        cases = (
            ({'page': 'apps'}, 'choose'),
            ({'page': 'storage'}, 'storage'),
            ({'page': 'review'}, 'review'),
            ({}, 'install'),
            ({'form': 'ask', 'step': 'media'}, 'install'),
            ({'form': 'storage', 'step': None}, 'storage'),
            ({'form': 'drives', 'step': 'storage'}, 'storage'),
            ({'form': 'ask', 'step': 'storage'}, 'storage'),  # the media already on a drive
            ({'form': 'backup_times', 'step': 'storage'}, 'access'),
            ({'form': 'accounts', 'step': 'account_credentials'}, 'access'),
            ({'form': 'new_password', 'step': 'dashboard'}, 'access'),
            ({'finished': True}, 'ready'),
            ({'finished': True, 'stopped': True}, None),
        )
        for kind, expected in cases:
            self.assertEqual(setup_stages.stage_of(**kind), expected, kind)

    def test_how_each_stage_stands(self):
        rows = setup_stages.stage_rows('access', {'choose', 'storage', 'review', 'install', 'access'})
        self.assertEqual(
            [(row['number'], row['title'], row['state']) for row in rows],
            [
                (1, 'Choose what you want', 'done'),
                (2, 'Choose storage', 'done'),
                (3, 'Set up access', 'now'),
                (4, 'Review', 'done'),
                (5, 'Install', 'active'),  # still under way while it asks for a password
                (6, 'Ready', 'later'),
            ],
        )
        rows = setup_stages.stage_rows('choose', {'choose'})
        self.assertEqual([row['state'] for row in rows], ['now'] + ['later'] * 5)

    def test_the_terminal_says_each_stage_once_as_it_begins(self):
        said = []
        setup_stages.announce('install', said.append)
        self.assertEqual(said, [])  # setup's pages have not begun (a recovery menu, say)
        setup_stages.begin()
        self.addCleanup(setup_stages.end)
        setup_stages.announce('install', said.append)
        setup_stages.announce('install', said.append)
        setup_stages.page_opened('ask', said.append)
        setup_stages.page_opened('accounts', said.append)
        setup_stages.page_opened('new_password', said.append)
        self.assertEqual(said, ['', '--- Stage 5 of 6: Install ---', '', '--- Stage 3 of 6: Set up access ---'])

    def test_the_wizards_pages_say_their_stage(self):
        setup_stages.begin()
        self.addCleanup(setup_stages.end)
        said = []
        window = mock.Mock()
        wizard.show_stage(window, 'apps', output=said.append)
        wizard.show_stage(window, 'apps', output=said.append)  # the page shown anew: said anew
        wizard.show_stage(window, 'storage', output=said.append)
        wizard.show_stage(window, 'review', ['Apps: the SSD'], said.append)
        self.assertEqual(
            [line for line in said if line],
            [
                '--- Stage 1 of 6: Choose what you want ---',
                '--- Stage 1 of 6: Choose what you want ---',
                '--- Stage 2 of 6: Choose storage ---',
                '--- Stage 4 of 6: Review ---',
            ],
        )
        window.show.assert_called_with('review', ['Apps: the SSD'])


def title(name):
    return {'system': 'System check', 'docker': 'Docker', 'media': 'Movie apps', 'accounts': 'App accounts'}.get(
        name, name.capitalize()
    )


class FailureCardTests(unittest.TestCase):
    NEEDS = {'system': [], 'docker': ['system'], 'media': ['docker'], 'accounts': ['media'], 'samba': ['system']}
    PLAN = ['system', 'docker', 'media', 'accounts', 'samba']

    def card(self, reason, states=None, **more):
        states = states or {'system': {'status': 'success'}, 'docker': {'status': 'failed', 'reason': reason}}
        return failure_card.card(
            'docker',
            states['docker'],
            states,
            title,
            needs=self.NEEDS,
            plan=self.PLAN,
            log_path='/x/install.log',
            **more,
        )

    def lines(self, card):
        return dict(card['lines'])

    def test_a_step_that_waits_for_the_person_is_not_said_to_have_failed(self):
        """A step left for later and a drive not chosen are not listed under "These steps did not
        finish", and a card never lists finished steps by name."""
        import failure_card

        states = {
            'system': {'status': 'success'},
            'phone': {
                'status': 'needs_setup',
                'later': True,
                'reason': 'Setting up your phone is left for when you want it',
            },
        }
        card = failure_card.card('phone', states['phone'], states, str, plan=['system', 'phone'])
        said = dict(card['lines'])
        self.assertEqual(said['What is left'], 'Setting up your phone is left for when you want it.')
        self.assertIn('The one step already finished is not affected', said['What still works'])
        self.assertIn('This step is optional', said['What still works'])
        self.assertIn('Do it now, here. Or leave it for later', said[failure_card.CAN_DO])
        self.assertTrue(card['optional'])

    def test_a_known_fix_is_what_you_can_do(self):
        card = self.card('Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is it running?')
        lines = self.lines(card)
        self.assertEqual(
            [label for label, _ in card['lines']],
            ['What failed', 'What still works', 'What you can do', 'Is it safe to try again'],
        )
        self.assertEqual(
            lines['What failed'],
            "Couldn't finish Docker: Cannot connect to the Docker daemon at unix:///var/run/docker.sock.",
        )
        self.assertEqual(card['fix']['id'], 'docker_down')
        self.assertIn('Docker, which runs the apps, is not running', lines[failure_card.CAN_DO])
        self.assertIn('Do what usually fixes it first', lines[failure_card.SAFE_TO_RETRY])
        # The whole reason and the log stay with it.
        self.assertIn('Is it running?', card['reason'])
        self.assertEqual(card['log'], '/x/install.log')

    def test_an_unknown_failure_says_what_to_do_in_general(self):
        lines = self.lines(self.card('the wobbler wobbled'))
        self.assertIn('Setup asks whether to try it again. Or try later', lines[failure_card.CAN_DO])
        self.assertIn('sudo bash install.sh', lines[failure_card.CAN_DO])
        self.assertTrue(
            lines[failure_card.SAFE_TO_RETRY].startswith('Yes. Trying again runs only this step and the 2 steps')
        )
        self.assertIn('Finished steps stay finished', lines[failure_card.SAFE_TO_RETRY])

    def test_what_still_works_is_worked_out_from_the_run(self):
        states = {
            'system': {'status': 'success'},
            'docker': {'status': 'failed', 'reason': 'x'},
        }
        works = self.lines(self.card('x', states))['What still works']
        self.assertEqual(
            works,
            "The one step already finished is not affected. Setup continues with the one step that doesn't need it. "
            'Waiting for this step: Movie apps and App accounts.',
        )
        # At the end of the run: the steps that waited are recorded as waiting for it.
        states.update(
            media={'status': 'blocked', 'waiting_for': ['docker']},
            accounts={'status': 'blocked', 'waiting_for': ['docker']},
            samba={'status': 'success'},
        )
        card = failure_card.card('docker', states['docker'], states, title, plan=self.PLAN)
        works = self.lines(card)['What still works']
        self.assertEqual(
            works, 'The 2 steps already finished are not affected. Waiting for this step: Movie apps and App accounts.'
        )
        self.assertEqual(card['waiting'], ['Movie apps', 'App accounts'])
        # Nothing waits, nothing done.
        alone = failure_card.card('system', {'status': 'failed', 'reason': 'x'}, {}, title)
        self.assertEqual(
            self.lines(alone)['What still works'], 'No other step has finished yet. No other step waits for this one.'
        )
        self.assertEqual(
            self.lines(alone)[failure_card.SAFE_TO_RETRY],
            'Yes. Trying again runs only this step. Finished steps stay finished.',
        )

    def test_a_step_tried_three_times_says_so(self):
        lines = self.lines(self.card('x', tried_out=3))
        self.assertIn("Setup tried it 3 times and it still doesn't finish", lines[failure_card.CAN_DO])
        self.assertIn('Run  sudo bash install.sh  again later', lines[failure_card.CAN_DO])

    def test_a_retry_that_cannot_work_yet_is_not_promised(self):
        reason = (
            'Tailscale has not got the HTTPS certificate for neko yet. Let\'s Encrypt gives a machine name at most 5 '
            'certificates a week; it allows the next one after 2026-12-01 10:00:00 UTC.'
        )
        lines = self.lines(self.card(reason))
        self.assertNotIn('Yes.', lines[failure_card.SAFE_TO_RETRY])
        self.assertIn("can't work before the time named", lines[failure_card.SAFE_TO_RETRY])

    def test_an_optional_part_says_so(self):
        works = self.lines(self.card('x', optional=True))['What still works']
        self.assertTrue(works.startswith('This step is optional'))

    def test_the_terminal_shows_each_on_its_own_line(self):
        shown = failure_card.lines(self.card('Docker is not running'))
        self.assertTrue(shown[0].startswith("    What failed: Couldn't finish Docker"))
        self.assertTrue(shown[1].startswith('    What still works: '))
        self.assertTrue(shown[2].startswith('    What you can do: '))
        self.assertTrue(shown[3].startswith('      1. '))  # the known fix's steps under it
        self.assertTrue(any(line.startswith('    Is it safe to try again: Yes.') for line in shown))
        self.assertEqual(shown[-2:], ['    Details: Docker is not running', '    The full log: /x/install.log'])

    def test_the_fix_goes_under_its_line_whatever_the_headings_say(self):
        card = self.card('Docker is not running')
        card['lines'] = [(f'Heading {n}', text) for n, (_, text) in enumerate(card['lines'])]
        shown = failure_card.lines(card)
        self.assertTrue(shown[2].startswith('    Heading 2: '))
        self.assertTrue(shown[3].startswith('      1. '))

    def test_no_em_dashes_for_people(self):
        for reason in ('x', 'Docker is not running', 'No space left on device'):
            for _, text in self.card(reason)['lines']:
                self.assertNotIn('—', text)

    def test_the_retry_question_shows_the_card(self):
        card = self.card('Docker is not running')
        said = []
        row = {'answer': 'yes', 'title': 'Docker', 'reason': 'Docker is not running', 'fix': card['fix'], 'card': card}
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        answer = guided_setup.retry_question([row], 'no', lambda prompt: 'no', said.append)
        self.assertEqual(answer, 'no')
        self.assertEqual(said[:4], failure_card.lines(card)[:4])
        self.assertTrue(said[0].startswith("    What failed: Couldn't finish Docker"))
        # In the list at the end, the first line has the step's number.
        said.clear()
        rows = [{**row, 'answer': '1'}, {**row, 'answer': '2'}]
        guided_setup.retry_question(rows, '', lambda prompt: '', said.append)
        self.assertTrue(said[0].startswith("  1) What failed: Couldn't finish Docker"))
        self.assertIn("  2) What failed: Couldn't finish Docker: Docker is not running.", said)

    def test_the_installer_gives_the_card_and_says_when_a_step_is_tried_out(self):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        asked = mock.Mock(return_value='yes')
        card = self.card('x')
        self.assertTrue(installer.retry_now('docker', 'x', 0, lambda line: None, True, asked, card=card))
        self.assertIs(asked.call_args.args[0][0]['card'], card)
        self.assertFalse(installer.retry_now('docker', 'x', installer.MOST_RETRIES, lambda line: None, True, asked))
        self.assertEqual(setup_progress.last('tried_out')['name'], 'docker')


class WindowStateTests(unittest.TestCase):
    """What setup's little server tells the window: the stages, the groups, the cards."""

    def setUp(self):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = {'profiles': {'full': ['system', 'docker', 'media', 'assistant', 'heartbeat']}}
        settings = Path(tmp.name) / 'my-config.json'
        settings.write_text(json.dumps(self.config))
        self.window = setup_gui.Window(
            settings, self.config, wizard.STEPS, self.config['profiles']['full'], groups=wizard.STEP_GROUPS
        )
        self.addCleanup(self.window.stop)

    def stage(self):
        return next(row['id'] for row in self.window.state()['stages'] if row['state'] == 'now')

    def test_the_stage_follows_the_pages_and_the_questions(self):
        self.assertEqual(self.stage(), 'choose')
        self.window.show('storage')
        self.assertEqual(self.stage(), 'storage')
        self.window.show('review')
        self.assertEqual(self.stage(), 'review')
        self.window.freeze()
        self.assertEqual(self.stage(), 'install')
        setup_progress.step('docker', 'running')
        with setup_progress.page('backup_times', {}):
            setup_progress.question('Daily backup at [03:00]: ')
            self.assertEqual(self.stage(), 'access')
            stages = {row['id']: row['state'] for row in self.window.state()['stages']}
            self.assertEqual((stages['review'], stages['install']), ('done', 'active'))
            setup_progress.answered()
        self.assertEqual(self.stage(), 'install')
        setup_progress.event('finished', lines=[], complete=True, title='Ready')
        self.assertEqual(self.stage(), 'ready')

    def test_back_on_the_review_starts_the_stages_over(self):
        self.window.show('storage')
        self.window.show('review')
        self.window.show('apps')
        states = [row['state'] for row in self.window.state()['stages']]
        self.assertEqual(states, ['now', 'later', 'later', 'later', 'later', 'later'])

    def test_a_menu_of_its_own_has_no_stages(self):
        menu = setup_gui.Window(self.window.config_path, self.config, {}, [], session='NekoServer recovery')
        self.addCleanup(menu.stop)
        self.assertIsNone(menu.state()['stages'])

    def test_the_groups_and_the_card_of_a_failed_step(self):
        self.window.freeze()
        setup_progress.event(
            'plan',
            steps=self.config['profiles']['full'],
            needs={'system': [], 'docker': ['system'], 'media': ['docker'], 'assistant': ['docker'], 'heartbeat': []},
        )
        setup_progress.event('log', path='/srv/neko/installer/state/install.log')
        setup_progress.step('system', 'running')
        setup_progress.step('system', 'success')
        setup_progress.step('docker', 'running')
        setup_progress.note('Downloading the Docker packages')
        setup_progress.step('docker', 'failed', 'Docker is not running')
        state = self.window.state()
        groups = {g['title']: (g['status'], g['open'], g['steps']) for g in state['groups']}
        self.assertEqual(
            groups,
            {
                'Getting this server ready': ('failed', True, ['system', 'docker']),
                'Your apps': ('waiting', False, ['media', 'assistant']),
                'Checks': ('waiting', False, ['heartbeat']),
            },
        )
        steps = {s['id']: s for s in state['steps']}
        card = dict(steps['docker']['card']['lines'])
        self.assertIn('The one step already finished is not affected', card['What still works'])
        self.assertIn('Waiting for this step: Movie, TV and music apps and AI assistant', card['What still works'])
        self.assertEqual(steps['docker']['card']['log'], '/srv/neko/installer/state/install.log')
        self.assertEqual(state['log'], '/srv/neko/installer/state/install.log')
        self.assertTrue(steps['assistant']['optional'])
        self.assertNotIn('card', steps['system'])
        # Tried three times: the window says so on the card, as the terminal does.
        setup_progress.event('tried_out', name='docker', times=3)
        card = dict({s['id']: s for s in self.window.state()['steps']}['docker']['card']['lines'])
        self.assertIn('Setup tried it 3 times', card[failure_card.CAN_DO])
        # Offered again at the end of the run: the card offers the retry anew.
        setup_progress.step('docker', 'running')
        setup_progress.step('docker', 'failed', 'Docker is not running')
        card = dict({s['id']: s for s in self.window.state()['steps']}['docker']['card']['lines'])
        self.assertNotIn('tried 3 times', card[failure_card.CAN_DO])


class WindowPageTests(unittest.TestCase):
    """setup.js in Node (skipped without Node): the stages, the groups, the details, the cards."""

    def page(self, states):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        here = Path(__file__).resolve().parent
        result = subprocess.run(
            [node, str(here / 'setup_window_harness.mjs'), json.dumps(states)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)

    @staticmethod
    def state(phase, **more):
        return {
            'version': 'x',
            'phase': phase,
            'extras': [],
            'steps': [],
            'current': None,
            'done': 0,
            'total': 0,
            'question': None,
            'finish': [],
            'title': '',
            'complete': False,
            **more,
        }

    CARD = {
        'lines': [
            ['What failed', 'Docker did not finish: Docker is not running.'],
            ['What still works', 'The one part already set up is not affected.'],
            ['What you can do', 'What usually fixes it: Docker is not running. Do the steps below, then try again.'],
            ['Is it safe to try again', 'Yes. Trying again runs only this step. Finished steps stay finished.'],
        ],
        'fix': {'id': 'docker_down', 'title': 'Docker is not running', 'steps': ['Start it.', 'Then retry.']},
        'reason': 'Docker is not running',
        'log': '/x/install.log',
        'optional': False,
        'waiting': [],
    }

    def test_the_stages_are_shown_on_the_first_page(self):
        stages = [row for row in setup_stages.stage_rows('choose', {'choose'})]
        seen = self.page([self.state('choose', stages=stages)])
        self.assertEqual(
            seen['stages'],
            [
                ['stage now', 'Choose what you want'],
                ['stage later', 'Choose storage'],
                ['stage later', 'Set up access'],
                ['stage later', 'Review'],
                ['stage later', 'Install'],
                ['stage later', 'Ready'],
            ],
        )
        self.assertIsNone(self.page([self.state('running', stages=None)])['stages'])

    def running(self):
        steps = [
            {'id': 'system', 'title': 'System check', 'status': 'success', 'reason': ''},
            {
                'id': 'docker',
                'title': 'Docker',
                'status': 'failed',
                'reason': 'Docker is not running',
                'card': self.CARD,
            },
            {
                'id': 'media',
                'title': 'Movie apps',
                'status': 'running',
                'reason': '',
                'explanation': 'The apps.',
                'packages': [],
                'notes': ['raw line 1', 'raw line 2'],
            },
            {'id': 'assistant', 'title': 'AI assistant', 'status': 'pending', 'reason': '', 'optional': True},
        ]
        groups = [
            {'title': 'Getting this server ready', 'status': 'failed', 'open': True, 'steps': ['system', 'docker']},
            {'title': 'Your apps', 'status': 'running', 'open': True, 'steps': ['media', 'assistant']},
        ]
        return self.state('running', steps=steps, groups=groups, current='media', total=4, done=1, log='/x/install.log')

    def test_the_steps_under_their_headings(self):
        seen = self.page([self.running()])
        self.assertEqual(
            [group[:5] for group in seen['groups']],
            [
                [
                    'group group-failed',
                    'Getting this server ready',
                    'Failed',
                    True,
                    ['System check: Completed', 'Docker: Failed'],
                ],
                [
                    'group group-running',
                    'Your apps',
                    'Running',
                    True,
                    ['Movie apps: Running', 'AI assistant (optional): Waiting'],
                ],
            ],
        )
        # The failed step's card in the list: its four lines, the fix, the details.
        card = seen['groups'][0][5][0]
        self.assertEqual([line[0] for line in card['lines']], [label for label, _ in self.CARD['lines']])
        self.assertEqual(card['fix'], ['Start it.', 'Then retry.'])
        self.assertEqual(card['details'], ['Show details', 'Docker is not running', 'The full log: /x/install.log'])

    def test_a_groups_mark_comes_from_its_state_and_not_its_words(self):
        # The words are for people and may change; the mark, the colour and the words shown
        # follow the state key (the old words a window of 2.0.0-rc.14 read are not shown).
        state = self.running()
        state['groups'] = [
            {
                'id': 'system',
                'title': 'PC',
                'state': 'failed',
                'status': 'stopped short',
                'open': True,
                'steps': ['docker'],
            },
            {
                'id': 'media',
                'title': 'Apps',
                'state': 'success',
                'status': 'all done',
                'open': False,
                'steps': ['media'],
            },
        ]
        seen = self.page([state])
        self.assertEqual(
            [group[:3] for group in seen['groups']],
            [['group group-failed', 'PC', 'Failed'], ['group group-success', 'Apps', 'Completed']],
        )

    def test_a_group_from_an_earlier_setup_is_marked_by_its_words(self):
        # A window of this release on the setup of 2.0.0-rc.14 or earlier (an upgrade, or its
        # way back): the group comes with its words alone, and those words still mark it.
        words = {
            'completed': 'success',
            'needs you': 'needs_setup',
            'not on this PC': 'unavailable',
            'waiting': 'pending',
        }
        state = self.running()
        state['groups'] = [
            {'title': word, 'status': word, 'open': False, 'steps': ['media']} for word in [*words, 'failed', 'running']
        ]
        seen = self.page([state])
        self.assertEqual(
            [group[0] for group in seen['groups']],
            ['group group-' + kind for kind in [*words.values(), 'failed', 'running']],
        )

    def test_a_group_opened_by_the_person_stays_open_when_its_title_changes(self):
        state = self.running()
        state['groups'] = [
            {
                'id': 'system',
                'title': 'PC',
                'state': 'success',
                'status': 'completed',
                'open': False,
                'steps': ['docker'],
            }
        ]
        renamed = {**state, 'groups': [{**state['groups'][0], 'title': 'This PC'}]}
        seen = self.page([{**state, 'toggleGroup': 1}, renamed])
        self.assertEqual([group[1:4] for group in seen['groups']], [['This PC', 'Completed', True]])

    def test_the_raw_lines_are_folded_under_show_details(self):
        seen = self.page([self.running()])
        self.assertEqual(seen['now'][1:3], ['Movie apps', 'The apps.'])
        self.assertEqual(
            seen['nowDetails'], [False, False, ['raw line 1', 'raw line 2'], 'The full log is in /x/install.log']
        )

    def test_the_retry_card_says_the_four_things(self):
        step = {'answer': 'yes', 'title': 'Docker', 'reason': 'Docker is not running', 'fix': None, 'card': self.CARD}
        page = {'form': 'retry', 'fields': {'answer': ''}, 'asking': 'answer', 'steps': [step], 'leave': 'no'}
        question = {
            'seq': 9,
            'text': 'Retry this step now? [yes/no]: ',
            'secret': False,
            'kind': 'yesno',
            'context': [],
            'page': page,
        }
        seen = self.page([self.state('running', question=question)])
        self.assertEqual(len(seen['retryCards']), 1)
        shown = seen['retryCards'][0]
        self.assertEqual(shown['title'], 'Docker')
        self.assertEqual(shown['card']['lines'], self.CARD['lines'])
        self.assertEqual(shown['card']['details'][1:], ['Docker is not running', 'The full log: /x/install.log'])
        self.assertEqual(shown['button'], 'Retry this step')


if __name__ == '__main__':
    unittest.main()
