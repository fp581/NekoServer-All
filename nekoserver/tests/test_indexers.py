"""Adding download sources (Prowlarr's indexers) made easy. Several are
chosen at once ("1 4 7", "1-5", or ticked in the setup window's list, which has a search
box); the ones that need no login go in at once, each one that does gets a small form of
its own and can be skipped, and one Prowlarr refuses is said with its reason and can be
tried again while the rest still go in. A "Recommended" group comes from a data file
whose names the person who ships NekoServer approves."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup  # noqa: E402
import neko_common  # noqa: E402
import setup_progress  # noqa: E402

spec = importlib.util.spec_from_file_location('media_connect_indexers', ROOT / 'media-connect.py')
connect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connect)


def field(name, required=False, label=None):
    return {'name': name, 'label': label or name, 'required': required, 'value': None}


# Prowlarr's catalogue, as far as this needs it.
CATALOGUE = [
    {'name': 'Alpha', 'implementation': 'Cardigann', 'definitionName': 'alpha', 'privacy': 'public', 'language': 'en-US',
     'protocol': 'torrent', 'description': 'Open films', 'fields': [field('definitionFile')]},
    {'name': 'Beta', 'implementation': 'Cardigann', 'definitionName': 'beta', 'privacy': 'private', 'language': 'en-US',
     'protocol': 'torrent', 'fields': [field('baseUrl'), field('apiKey', True, 'API Key')]},
    {'name': 'Gamma', 'implementation': 'Cardigann', 'definitionName': 'gamma', 'privacy': 'public', 'fields': []},
    {'name': 'Delta', 'implementation': 'Newznab', 'definitionName': 'delta', 'privacy': 'semiPrivate', 'protocol': 'usenet',
     'fields': [field('username'), field('password')]},
    {'name': 'Epsilon', 'implementation': 'Cardigann', 'definitionName': 'epsilon', 'fields': []},
]  # fmt: skip
PROFILES = [{'id': 1, 'name': 'Standard'}]


class Prowlarr:
    """A stand-in for Prowlarr's API: the catalogue, what is configured, and which names
    it refuses (a name mapped to how many times it refuses before it accepts)."""

    def __init__(self, configured=(), refuses=None):
        self.configured = [dict(row) for row in configured]
        self.refuses = dict(refuses or {})
        self.posted = []

    def __call__(self, app, key, endpoint, method='GET', payload=None, timeout=12):
        if (method, endpoint) == ('POST', '/indexer/test'):
            return {}  # each source answers its test (Cloudflare: test_cloudflare_sites.py)
        if method == 'POST':
            self.posted.append(payload)
            name = payload['name']
            if self.refuses.get(name, 0) > 0:
                self.refuses[name] -= 1
                raise RuntimeError(f'HTTP 400: Invalid API Key for indexer {name}')
            self.configured.append({'name': name, 'implementation': payload['implementation']})
            return {'name': name}
        return {
            '/indexer/schema': CATALOGUE,
            '/indexer': list(self.configured),
            '/appprofile': PROFILES,
            '/indexerstatus': [],  # no source failing
        }[endpoint]


class ChoosingTests(unittest.TestCase):
    def test_numbers_typed_together(self):
        self.assertEqual(connect.chosen_numbers('1 4 7', 9), [1, 4, 7])
        self.assertEqual(connect.chosen_numbers('1,4, 7', 9), [1, 4, 7])
        self.assertEqual(connect.chosen_numbers('1-5', 9), [1, 2, 3, 4, 5])
        self.assertEqual(connect.chosen_numbers('3 1-2 3 2-4', 9), [3, 1, 2, 4])  # once each, in the order typed
        self.assertEqual(connect.chosen_numbers('', 9), [])
        self.assertEqual(connect.chosen_numbers('r 2', 9, [5, 7]), [5, 7, 2])
        for wrong in ('0', '10', '5-3', 'two', '1-', '-3', '1-x', 'r'):
            self.assertIsNone(connect.chosen_numbers(wrong, 9), wrong)

    def chosen(self, typed, names=(), existing=()):
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)
        answers, pages, said = iter(typed), [], []

        def ask(prompt):
            said.append(prompt)
            pages.append(setup_progress.page_shown())
            return next(answers)

        with mock.patch('builtins.print', side_effect=lambda *words: said.append(' '.join(map(str, words)))):
            found = connect.chosen_indexers(CATALOGUE, list(names), ask, existing=existing)
        return [row['name'] for row in found], pages, said

    def test_several_are_chosen_at_once_in_the_terminal(self):
        names, _, said = self.chosen(['', '1 3-4'])
        self.assertEqual(names, ['Alpha', 'Gamma', 'Delta'])
        self.assertIn('   1. Alpha  (public, en-US, torrent. Open films)', said)
        self.assertIn('   2. Beta  (private: needs an account, en-US, torrent)', said)
        self.assertIn('   4. Delta  (needs a free account, usenet)', said)
        self.assertIn('Numbers to add, such as 1 4 7 or 1-5 (Enter alone skips): ', said)
        self.assertIn(connect.INDEXER_ADVICE, said)
        # A wrong answer is asked again; Enter alone, or Ctrl+D, adds none.
        names, _, said = self.chosen(['', '9', '2'])
        self.assertEqual(names, ['Beta'])
        self.assertIn('Type numbers from 1 to 5, such as 1 4 7 or 1-5, or press Enter to skip.', said)
        self.assertEqual(self.chosen(['', ''])[0], [])
        self.assertEqual(self.chosen(['nothing like it'])[0], [])  # the filter matched none

    def test_the_filter_narrows_the_list_and_its_numbers(self):
        names, pages, _ = self.chosen(['a', '1-3'])  # Alpha, Beta, Gamma, Delta hold an "a"
        self.assertEqual(names, ['Alpha', 'Beta', 'Gamma'])
        self.assertEqual([item['label'] for item in pages[1]['items']], ['Alpha', 'Beta', 'Gamma', 'Delta'])

    def test_the_window_gets_the_whole_list_to_tick(self):
        _, pages, _ = self.chosen(['', '2'])
        self.assertEqual(pages[0]['title'], 'Looking for a download source by name?')  # the filter
        page = pages[1]
        self.assertEqual((page['form'], page['multiple'], page['asking']), ('pick', True, 'choice'))
        self.assertEqual((page['what'], page['skip_label']), ('Choose download sources', 'Continue without sources'))
        self.assertEqual(len(page['items']), 5)
        self.assertEqual(page['items'][1], {'label': 'Beta', 'note': 'private: needs an account, en-US, torrent'})
        self.assertEqual(page['recommended'], [])
        self.assertEqual(page['advice'], 'Use only providers and content you are authorized to access.')

    def test_the_recommended_ones_are_one_choice(self):
        names, pages, said = self.chosen(['', 'r'], names=['gamma', 'alpha', 'gone since'])
        self.assertEqual(names, ['Alpha', 'Gamma'])  # the one Prowlarr no longer has is left out
        self.assertEqual(pages[1]['recommended'], [1, 3])
        self.assertIn('Recommended (r): Alpha, Gamma', said)
        self.assertIn(
            'Numbers to add, such as 1 4 7 or 1-5, or r for the recommended ones (Enter alone takes the selected ones): ',
            said,
        )
        # Without a list there is no such choice.
        names, _, said = self.chosen(['', 'r', ''])
        self.assertEqual(names, [])
        self.assertFalse(any(line.startswith('Recommended') for line in said))


class RecommendedFileTests(unittest.TestCase):
    def test_the_file_is_data_with_a_list_of_names(self):
        value = json.loads(connect.RECOMMENDED_FILE.read_text())
        self.assertEqual(set(value), {'_about', 'indexers'})
        self.assertIsInstance(value['indexers'], list)
        for name in value['indexers']:
            self.assertTrue(isinstance(name, str) and name.strip() == name and name, name)
        self.assertEqual(len(value['indexers']), len({name.casefold() for name in value['indexers']}))
        self.assertIn('approved', value['_about'])

    def test_a_missing_or_broken_file_recommends_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'recommended-indexers.json'
            self.assertEqual(connect.recommended_names(path), [])
            for broken in ('{', '[]', '{"indexers": "all"}', '{"indexers": [7, "", "  ", "Alpha"]}'):
                path.write_text(broken)
                with self.subTest(broken=broken):
                    self.assertIn(connect.recommended_names(path), ([], ['alpha']))
            path.write_text('{"indexers": ["Alpha", "GAMMA"]}')
            self.assertEqual(connect.recommended_names(path), ['alpha', 'gamma'])
        self.assertEqual(connect.recommended_among(CATALOGUE, ['gamma', 'alpha', 'not in the catalogue']), [1, 3])

    def test_the_names_are_matched_by_name_or_definition(self):
        catalogue = [{'name': 'Internet Archive', 'definitionName': 'internetarchive'}, {'name': 'Other'}]
        self.assertEqual(connect.recommended_among(catalogue, ['internetarchive']), [1])
        self.assertEqual(connect.recommended_among(catalogue, ['internet archive']), [1])


class AddingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        setup_progress.enable()
        self.addCleanup(setup_progress.disable)

    def add(self, picked, prowlarr, typed=(), retry=(), finished=False):
        """configure_indexers with these catalogue entries chosen; `typed` answers the
        indexers' own fields, `retry` the "Retry this step" questions."""
        answers, retries, said, pages = iter(typed), iter(retry), [], []

        def ask(prompt):
            pages.append(setup_progress.page_shown())
            said.append(prompt)
            answer = next(answers)
            if answer is EOFError:
                raise EOFError
            return answer

        chosen = [row for row in CATALOGUE if row['name'] in picked]
        with (
            mock.patch.object(connect, 'app_key', return_value='k'),
            mock.patch.object(connect, 'request', prowlarr),
            mock.patch.object(connect, 'chosen_indexers', return_value=chosen),
            mock.patch.object(connect, 'provider_account_ready', return_value=True),
            mock.patch.object(connect, 'finished_in_prowlarr', return_value=finished) as by_hand,
            mock.patch.object(
                guided_setup,
                'retry_question',
                side_effect=lambda rows, leave='': (said.append(rows[0]), next(retries))[1],
            ),
            mock.patch('builtins.input', ask),
            mock.patch.object(connect.getpass, 'getpass', ask),
            mock.patch('builtins.print', side_effect=lambda *words: said.append(' '.join(map(str, words)))),
        ):
            try:
                connect.configure_indexers(Path(self.tmp.name), True, {'data_mount': self.tmp.name})
                error = None
            except RuntimeError as exc:
                error = str(exc)
        return error, said, pages, by_hand

    def remembered(self):
        return neko_common.optional_answers(self.tmp.name).get('indexers')

    def test_the_ones_that_need_no_login_go_in_at_once(self):
        prowlarr = Prowlarr()
        error, said, pages, _ = self.add(['Alpha', 'Gamma', 'Epsilon'], prowlarr)
        self.assertIsNone(error)
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['Alpha', 'Gamma', 'Epsilon'])
        self.assertTrue(all(entry['enable'] and entry['appProfileId'] == 1 for entry in prowlarr.posted))
        self.assertEqual(pages, [])  # nothing was asked
        self.assertIn('Added 3 download sources: Alpha, Gamma and Epsilon.', said)
        self.assertEqual(self.remembered(), 'Alpha, Gamma, Epsilon')

    def test_one_that_needs_a_login_gets_its_own_small_form(self):
        prowlarr = Prowlarr()
        key = 'typed-' + 'k' * 12
        error, said, pages, _ = self.add(['Alpha', 'Beta'], prowlarr, typed=['', key])
        self.assertIsNone(error)
        # Beta's two values, as one page in the window: its address plain, its key hidden.
        page = pages[0]
        self.assertEqual(
            (page['form'], page['what'], page['skip_label']), ('fields', 'Beta needs these details', 'Skip Beta')
        )
        self.assertEqual(
            page['rows'],
            [
                {'key': 'baseUrl', 'label': 'baseUrl', 'secret': False},
                {'key': 'apiKey', 'label': 'API Key', 'secret': True},
            ],
        )
        self.assertEqual(page['fields'], {'baseUrl': '', 'apiKey': ''})  # never the values
        beta = prowlarr.posted[1]
        self.assertEqual({f['name']: f['value'] for f in beta['fields']}, {'baseUrl': None, 'apiKey': key})
        self.assertNotIn(key, json.dumps(said))
        self.assertNotIn(key, json.dumps([{k: v for k, v in e.items() if k != 'at'} for e in setup_progress.events()]))

    def test_one_left_for_later_does_not_cost_the_others(self):
        prowlarr = Prowlarr()
        error, said, _, _ = self.add(['Beta', 'Alpha', 'Delta'], prowlarr, typed=[EOFError, 'user', 'pass-' + 'w' * 9])
        self.assertIsNone(error)
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['Alpha', 'Delta'])
        self.assertIn('Beta: not added (left for later)', said)
        self.assertEqual(self.remembered(), 'Alpha, Delta')

    def test_one_prowlarr_refuses_is_said_and_the_rest_still_go_in(self):
        prowlarr = Prowlarr(refuses={'Gamma': 9})
        error, said, _, by_hand = self.add(['Alpha', 'Gamma', 'Epsilon'], prowlarr, retry=['no'])
        self.assertEqual(error, 'Prowlarr refused Gamma. The others were added.')
        self.assertEqual([row['name'] for row in prowlarr.configured], ['Alpha', 'Epsilon'])
        row = next(line for line in said if isinstance(line, dict))
        self.assertEqual(row['title'], 'Gamma')
        self.assertIn('Prowlarr refused it: HTTP 400: Invalid API Key for indexer Gamma', row['reason'])
        by_hand.assert_called_once()  # then it can be finished in Prowlarr's own page
        self.assertEqual(self.remembered(), 'Alpha, Epsilon')

    def test_a_retry_asks_its_values_again_and_may_work(self):
        prowlarr = Prowlarr(refuses={'Beta': 1})
        error, said, _, by_hand = self.add(
            ['Beta'], prowlarr, typed=['', 'wrong-key-000', '', 'right-key-000'], retry=['yes']
        )
        self.assertIsNone(error)
        self.assertEqual(
            [f['value'] for entry in prowlarr.posted for f in entry['fields'] if f['name'] == 'apiKey'],
            ['wrong-key-000', 'right-key-000'],
        )
        by_hand.assert_not_called()
        self.assertEqual(self.remembered(), 'Beta')

    def test_a_refused_one_is_retried_three_times_at_most(self):
        prowlarr = Prowlarr(refuses={'Gamma': 9})
        error, _, _, by_hand = self.add(['Gamma'], prowlarr, retry=['yes', 'yes', 'yes'])
        self.assertEqual(len(prowlarr.posted), 4)  # the first try and three retries
        self.assertEqual(error, 'Prowlarr refused Gamma. The others were added.')
        # Finished by hand in Prowlarr afterwards: it counts as added.
        prowlarr = Prowlarr(refuses={'Gamma': 9})
        error, _, _, _ = self.add(['Gamma'], prowlarr, retry=['no'], finished=True)
        self.assertIsNone(error)
        self.assertEqual(self.remembered(), 'Gamma')

    def test_one_already_there_is_not_added_twice(self):
        prowlarr = Prowlarr()
        error, said, _, _ = self.add(['Alpha', 'Alpha', 'Gamma', 'Gamma'], prowlarr)
        self.assertIsNone(error)
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['Alpha', 'Gamma'])

    def test_sources_prowlarr_has_are_kept_and_the_picker_is_not_shown(self):
        # An update or a rerun asks nothing after the approval: with sources
        # there, one line says they are kept and how to add more.
        prowlarr = Prowlarr(configured=[{'name': 'Alpha', 'implementation': 'Cardigann'}])
        said = []
        with (
            mock.patch.object(connect, 'app_key', return_value='k'),
            mock.patch.object(connect, 'request', prowlarr),
            mock.patch.object(connect, 'chosen_indexers', side_effect=AssertionError('the picker was shown')),
            mock.patch('builtins.input', side_effect=AssertionError('asked')),
            mock.patch('builtins.print', side_effect=lambda *words: said.append(' '.join(map(str, words)))),
        ):
            connect.configure_indexers(Path(self.tmp.name), True, {'data_mount': self.tmp.name})
        self.assertIn(
            'Your download sources are kept (Alpha). To add more, open Prowlarr from the dashboard: Indexers, '
            'then Add Indexer.',
            said,
        )
        self.assertEqual(prowlarr.posted, [])
        self.assertEqual(self.remembered(), 'Alpha')

    def test_with_none_yet_the_picker_is_shown(self):
        with (
            mock.patch.object(connect, 'app_key', return_value='k'),
            mock.patch.object(connect, 'request', Prowlarr()),
            mock.patch.object(connect, 'chosen_indexers', return_value=[]) as picker,
            mock.patch('builtins.print'),
        ):
            connect.configure_indexers(Path(self.tmp.name), True, {'data_mount': self.tmp.name})
        picker.assert_called_once()

    def test_none_chosen_is_remembered_as_such(self):
        error, _, _, _ = self.add([], Prowlarr())
        self.assertIsNone(error)
        self.assertEqual(self.remembered(), 'none chosen')

    def test_a_provider_account_not_ready_skips_only_that_one(self):
        prowlarr = Prowlarr()
        with mock.patch.object(connect, 'chosen_indexers', return_value=[CATALOGUE[1], CATALOGUE[0]]):
            with (
                mock.patch.object(connect, 'app_key', return_value='k'),
                mock.patch.object(connect, 'request', prowlarr),
                mock.patch.object(
                    connect, 'provider_account_ready', side_effect=lambda entry, config: entry['name'] != 'Beta'
                ),
                mock.patch('builtins.print'),
            ):
                connect.configure_indexers(Path(self.tmp.name), True, {'data_mount': self.tmp.name})
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['Alpha'])

    def test_which_values_an_indexer_asks_for(self):
        entry = {
            'fields': [
                field('definitionFile'),  # not required, not a login: never asked
                field('baseUrl'),
                field('cookie'),
                field('sort', True, 'Sort by'),
                {'name': 'tags', 'type': 'tag', 'required': True},
                {'name': 'secret', 'hidden': True, 'required': True},
                {'name': ''},
            ]
        }
        self.assertEqual(
            connect.asked_fields(entry),
            [
                {'key': 'baseUrl', 'label': 'baseUrl', 'secret': False},
                {'key': 'cookie', 'label': 'cookie', 'secret': True},
                {'key': 'sort', 'label': 'Sort by', 'secret': False},
            ],
        )


if __name__ == '__main__':
    unittest.main()


class AfterTheInstallTests(unittest.TestCase):
    """The picker comes after the install, once
    Prowlarr runs (like the Tailscale sign-in); the recommended ones the live catalogue
    has are ticked, and so are the sources Prowlarr has, so Continue or Enter alone
    accepts them."""

    chosen = ChoosingTests.chosen

    def test_enter_alone_takes_the_recommended_ones(self):
        names, pages, said = self.chosen(['', ''], names=['alpha', 'gamma', 'not in the catalogue'])
        self.assertEqual(names, ['Alpha', 'Gamma'])
        self.assertEqual(pages[1]['ticked'], [1, 3])
        self.assertIn('Selected already (Enter alone takes them): Alpha, Gamma', said)

    def test_sources_prowlarr_has_are_shown_ticked(self):
        existing = [{'name': CATALOGUE[1]['name'], 'implementation': CATALOGUE[1].get('implementation')}]
        names, pages, _ = self.chosen(['', ''], names=['alpha'], existing=existing)
        self.assertEqual(pages[1]['ticked'], [1, 2])
        self.assertEqual(names, ['Alpha', 'Beta'])  # Beta is then skipped as already there

    def test_with_nothing_ticked_enter_alone_still_adds_none(self):
        names, pages, _ = self.chosen(['', ''])
        self.assertEqual((names, pages[1]['ticked']), ([], []))

    def test_the_window_ticks_them_when_the_list_opens(self):
        script = (ROOT / 'setup-gui' / 'setup.js').read_text()
        self.assertIn('for (const n of page.ticked || [])', script)


class RefusalReasonTests(unittest.TestCase):
    """A source Prowlarr refuses is shown with Prowlarr's own reason (Cloudflare, say), not
    only "prowlarr /indexer: HTTP 400", so the person can tell whether a retry can help.
    Nothing the request sent is ever shown."""

    def refused(self, body, payload, key='key'):
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 400, 'Bad Request', {}, io.BytesIO(body))

        with mock.patch.object(connect.OPENER, 'open', side_effect=opener):
            with self.assertRaises(RuntimeError) as raised:
                connect.request('prowlarr', key, '/indexer', 'POST', payload)
        return str(raised.exception)

    def test_prowlarrs_reason_is_shown(self):
        body = json.dumps([
            {'propertyName': '', 'errorMessage': 'Unable to access eztvx.to, blocked by CloudFlare Protection.',
             'attemptedValue': None, 'severity': 'error'},
        ]).encode()  # fmt: skip
        said = self.refused(body, {'name': 'EZTV', 'fields': []})
        self.assertEqual(
            said, 'prowlarr /indexer: HTTP 400: Unable to access eztvx.to, blocked by CloudFlare Protection.'
        )

    def test_a_value_the_request_sent_is_never_shown(self):
        body = json.dumps([
            {'propertyName': 'ApiKey', 'errorMessage': 'Invalid API key s3cret-key-123', 'attemptedValue': 's3cret-key-123'},
        ]).encode()  # fmt: skip
        said = self.refused(body, {'name': 'Beta', 'fields': [{'name': 'apiKey', 'value': 's3cret-key-123'}]})
        self.assertNotIn('s3cret-key-123', said)
        self.assertEqual(said, 'prowlarr /indexer: HTTP 400: Invalid API key (hidden)')

    def test_the_api_key_of_the_request_is_never_shown(self):
        body = json.dumps([{'errorMessage': 'Invalid API key key-abcdef'}]).encode()
        said = self.refused(body, None, key='key-abcdef')
        self.assertNotIn('key-abcdef', said)
        self.assertEqual(said, 'prowlarr /indexer: HTTP 400: Invalid API key (hidden)')

    def test_a_body_without_reasons_says_the_code_alone(self):
        for body in (b'', b'<html>Bad</html>', b'{"message": 1}', b'[1, 2]'):
            with self.subTest(body=body):
                self.assertEqual(self.refused(body, None), 'prowlarr /indexer: HTTP 400')


class UpgradeTests(unittest.TestCase):
    """A Prowlarr with sources already (an upgrade, a rerun): the recommended sources it
    lacks are offered with one question, the ones that need no
    login, each once."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.schemas = [
            {'name': 'YTS', 'implementation': 'Cardigann', 'definitionName': 'yts', 'fields': []},
            {'name': 'EZTV', 'implementation': 'Cardigann', 'definitionName': 'eztv', 'fields': []},
            {'name': 'RuTracker.org', 'implementation': 'RuTracker', 'definitionName': 'rutracker',
             'fields': [field('username'), field('password')]},
            {'name': 'Alpha', 'implementation': 'Cardigann', 'definitionName': 'alpha', 'fields': []},
        ]  # fmt: skip
        self.existing = [{'name': 'Alpha', 'implementation': 'Cardigann'}]

    def added(self, prowlarr, answers, tty=True):
        asked, said = [], []

        def ask(prompt):
            asked.append(prompt)
            return answers.pop(0)

        with (
            mock.patch.object(connect, 'request', prowlarr),
            mock.patch.object(connect, 'recommended_names', return_value=['yts', 'eztv', 'rutracker.org']),
            mock.patch.object(connect.sys.stdin, 'isatty', return_value=tty),
            mock.patch('builtins.input', ask),
            mock.patch('builtins.print', side_effect=lambda *words: said.append(' '.join(map(str, words)))),
        ):
            names = connect.recommended_added(Path(self.tmp.name), 'k', self.schemas, self.existing, PROFILES)
        return names, asked, said

    def test_yes_adds_the_ones_without_a_login_and_they_are_offered_once(self):
        prowlarr = Prowlarr()
        names, asked, said = self.added(prowlarr, ['yes'])
        self.assertEqual(names, ['YTS', 'EZTV'])
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['YTS', 'EZTV'])
        self.assertTrue(any('YTS and EZTV' in line for line in asked + said), (asked, said))  # named in the question
        self.assertEqual(len(asked), 1)
        # Taken out of Prowlarr afterwards: the next upgrade neither asks nor adds.
        self.assertEqual(self.added(Prowlarr(), [])[:2], ([], []))

    def test_no_leaves_prowlarr_as_it_is_and_is_not_asked_again(self):
        prowlarr = Prowlarr()
        self.assertEqual(self.added(prowlarr, ['no'])[0], [])
        self.assertEqual(prowlarr.posted, [])
        self.assertEqual(self.added(Prowlarr(), [])[:2], ([], []))

    def test_with_nobody_to_answer_the_dashboard_asks(self):
        # An update started from the dashboard: nothing is added, and the dashboard shows
        # the sources with "Add them" and "No thanks".
        prowlarr = Prowlarr()
        names, asked, said = self.added(prowlarr, [], tty=False)
        self.assertEqual((names, asked, prowlarr.posted), ([], [], []))
        offer = Path(self.tmp.name) / 'reports' / 'recommended-sources.json'
        self.assertEqual(json.loads(offer.read_text()), {'sources': ['YTS', 'EZTV']})
        self.assertTrue(any('the dashboard asks' in line for line in said))
        # Its "Add them": the same step, given the answer; the offer is then gone.
        with (
            mock.patch.object(connect, 'request', prowlarr),
            mock.patch.object(connect, 'recommended_names', return_value=['yts', 'eztv']),
            mock.patch.object(connect.sys.stdin, 'isatty', return_value=False),
            mock.patch('builtins.print'),
        ):
            added = connect.recommended_added(
                Path(self.tmp.name), 'k', self.schemas, self.existing, PROFILES, lambda prompt: 'yes'
            )
        self.assertEqual(added, ['YTS', 'EZTV'])
        self.assertFalse(offer.exists())

    def test_the_dashboards_no_thanks_adds_nothing_and_ends_the_offer(self):
        self.added(Prowlarr(), [], tty=False)
        prowlarr = Prowlarr()
        with (
            mock.patch.object(connect, 'request', prowlarr),
            mock.patch.object(connect, 'recommended_names', return_value=['yts', 'eztv']),
            mock.patch('builtins.print'),
        ):
            connect.recommended_added(Path(self.tmp.name), 'k', self.schemas, self.existing, PROFILES, lambda p: 'no')
        self.assertEqual(prowlarr.posted, [])
        self.assertFalse((Path(self.tmp.name) / 'reports' / 'recommended-sources.json').exists())
        self.assertEqual(self.added(Prowlarr(), [], tty=False)[0], [])  # not offered again

    def test_a_source_that_could_not_be_added_is_offered_again(self):
        # Prowlarr refuses YTS this time: EZTV is added and kept as dealt with, YTS is not.
        names, _, said = self.added(Prowlarr(refuses={'YTS': 1}), ['yes'])
        self.assertEqual(names, ['EZTV'])
        self.assertTrue(any('YTS: not added' in line for line in said), said)
        prowlarr = Prowlarr()
        names, asked, _ = self.added(prowlarr, ['yes'])
        self.assertEqual(len(asked), 1)
        self.assertEqual(names, ['YTS'])
        self.assertEqual([entry['name'] for entry in prowlarr.posted], ['YTS'])

    def test_one_prowlarr_has_is_not_offered(self):
        self.existing += [
            {'name': 'YTS', 'implementation': 'Cardigann'},
            {'name': 'EZTV', 'implementation': 'Cardigann'},
        ]
        self.assertEqual(self.added(Prowlarr(), [])[:2], ([], []))


class KeptAnswerTests(unittest.TestCase):
    """Setup run again with last time's answers kept (--no-picker): the picker is not
    shown, and the recommended sources are still offered, also to a Prowlarr with none
    yet: the step still runs, so no source has to be added by hand."""

    def test_an_empty_prowlarr_is_offered_the_recommended_ones(self):
        prowlarr = Prowlarr()
        with tempfile.TemporaryDirectory() as d:
            with (
                mock.patch.object(connect, 'app_key', return_value='k'),
                mock.patch.object(connect, 'request', prowlarr),
                mock.patch.object(connect, 'recommended_names', return_value=[CATALOGUE[0]['name'].casefold()]),
                mock.patch.object(connect.sys.stdin, 'isatty', return_value=True),
                mock.patch('builtins.input', return_value='yes'),
                mock.patch('builtins.print'),
            ):
                connect.configure_indexers(Path(d), True, {'data_mount': d}, picker=False)
        self.assertEqual([entry['name'] for entry in prowlarr.posted], [CATALOGUE[0]['name']])
        self.assertTrue(prowlarr.posted[0]['enable'])


class RealAppsTorrentioTests(unittest.TestCase):
    """lab/real_setup.py: a check that needs Torrentio itself is judged only when Torrentio
    answers this machine directly."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('real_setup', ROOT / 'lab' / 'real_setup.py')
        self.lab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.lab)

    def silent(self, answers):
        def opened(request, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(b'{"streams": []}')

        with (
            mock.patch.object(self.lab.urllib.request, 'urlopen', opened),
            mock.patch.object(self.lab.time, 'sleep'),
            mock.patch('builtins.print') as said,
        ):
            return self.lab.torrentio_silent(), str(said.call_args_list)

    def test_torrentio_limiting_requests_is_not_judged(self):
        limited = urllib.error.HTTPError(self.lab.TORRENTIO, 429, 'Too Many Requests', {}, io.BytesIO())
        why, said = self.silent([limited, limited, limited])
        self.assertIn('429', why)
        self.assertIn('NOT JUDGED: Torrentio does not answer from this machine', said)

    def test_torrentio_answering_after_a_wait_is_judged(self):
        limited = urllib.error.HTTPError(self.lab.TORRENTIO, 429, 'Too Many Requests', {}, io.BytesIO())
        why, said = self.silent([limited, None])
        self.assertIsNone(why)
        self.assertNotIn('NOT JUDGED', said)


class RealAppsPluginListTests(unittest.TestCase):
    """lab/real_sources.py: when setup could not get P2P Stream, streaming is judged only once
    the plugin's list on GitHub answers this machine directly."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('real_sources', ROOT / 'lab' / 'real_sources.py')
        self.lab = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, 'path', list(sys.path)):
            spec.loader.exec_module(self.lab)

    def set_up(self, outcomes, why):
        with (
            mock.patch.object(self.lab.p2p_stream, 'connect', side_effect=outcomes) as connect,
            mock.patch.object(self.lab, 'silent', return_value=why) as asked,
            mock.patch('builtins.print'),
        ):
            try:
                return self.lab.streaming_set_up(None, '/srv'), connect.call_count, asked.call_count
            finally:
                self.asked = asked.call_args

    def not_installed(self):
        return self.lab.PluginNotInstalled('no list')

    def test_a_list_that_does_not_answer_is_not_judged(self):
        self.assertEqual(self.set_up([self.not_installed()], 'HTTP Error 503'), (None, 1, 1))
        self.assertIn(self.lab.p2p_stream.REPOSITORY, self.asked.args)

    def test_a_list_that_answers_again_has_setup_try_once_more(self):
        self.assertEqual(self.set_up([self.not_installed(), ['row']], None), (['row'], 2, 1))

    def test_a_list_that_answers_without_a_build_counts_as_a_failure(self):
        outcomes = [self.not_installed(), self.not_installed()]
        with self.assertRaises(self.lab.PluginNotInstalled):
            self.set_up(outcomes, None)

    def test_a_setup_that_works_asks_nothing_more(self):
        self.assertEqual(self.set_up([['row']], None), (['row'], 1, 0))
