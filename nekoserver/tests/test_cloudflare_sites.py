"""Download sites behind Cloudflare are reached through Byparr, beside Prowlarr.

Prowlarr refuses a site Cloudflare guards ("blocked by CloudFlare Protection"). Setup then
makes Prowlarr's FlareSolverr proxy point at Byparr, with a tag of its own, and gives that
tag to the site alone: every other site is still reached directly. A source added before
(an upgrade) that Prowlarr marks as failing for the same reason gets the tag too.
"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_file_location('media_connect_cloudflare', ROOT / 'media-connect.py')
connect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connect)

BLOCKED = 'prowlarr /indexer: HTTP 400: Unable to access eztvx.to, blocked by CloudFlare Protection.'
PROXY_SCHEMA = {
    'implementation': 'FlareSolverr',
    'name': '',
    'tags': [],
    'fields': [{'name': 'host', 'value': 'http://localhost:8191/'}, {'name': 'requestTimeout', 'value': 60}],
}


class Prowlarr:
    """Prowlarr's API as far as this needs it. `guarded`: the sites Cloudflare guards,
    which go in only with the proxy's tag."""

    def __init__(self, guarded=(), proxies=(), sources=(), failing=(), stubborn=()):
        self.guarded, self.proxies, self.sources = set(guarded), list(proxies), [dict(s) for s in sources]
        self.failing, self.tags, self.calls = set(failing), [], []
        # Sites Cloudflare turns away through Byparr too (it does from some networks).
        self.stubborn = set(stubborn)
        self.stubborn_reason = 'prowlarr /indexer: HTTP 400: Empty cookies returned by FlareSolverr.'

    def through_byparr(self, entry):
        ours = [t['id'] for t in self.tags if t['label'] == 'cloudflare']
        return bool(set(entry.get('tags', [])) & set(ours))

    def __call__(self, app, key, endpoint, method='GET', payload=None, timeout=12):
        self.calls.append((method, endpoint))
        forced = endpoint.endswith('?forceSave=true')
        endpoint = endpoint.removesuffix('?forceSave=true')
        if (method, endpoint) == ('GET', '/indexer'):
            return self.sources
        if (method, endpoint) == ('GET', '/indexerproxy'):
            return self.proxies
        if (method, endpoint) == ('GET', '/indexerproxy/schema'):
            return [PROXY_SCHEMA]
        if (method, endpoint) == ('POST', '/indexerproxy'):
            self.proxies.append(payload)
            return payload
        if (method, endpoint) == ('GET', '/tag'):
            return self.tags
        if (method, endpoint) == ('POST', '/tag'):
            self.tags.append({'id': 7, 'label': payload['label']})
            return self.tags[-1]
        if (method, endpoint) == ('GET', '/indexerstatus'):
            return [{'indexerId': i} for i in self.failing]
        # As Prowlarr does: a source switched on is tested before it is created, forceSave
        # or not; one created switched off is not, nor one switched on by a forced PUT.
        tested = payload is not None and payload.get('enable') is not False and not (method == 'PUT' and forced)
        if tested and endpoint.split('/')[1] == 'indexer' and method in ('POST', 'PUT'):
            if payload['name'] in self.guarded and not self.through_byparr(payload):
                raise RuntimeError(BLOCKED)
            if payload['name'] in self.stubborn:
                raise RuntimeError(self.stubborn_reason)
        if endpoint in ('/indexer', '/indexer/test') and method == 'POST':
            if endpoint == '/indexer':
                payload = {**payload, 'id': len(self.sources) + 1}
                self.sources.append(payload)
            return payload
        if method == 'PUT' and endpoint.startswith('/indexer/'):
            self.sources = [payload if s.get('id') == payload['id'] else s for s in self.sources]
            return payload
        raise AssertionError((method, endpoint))


def quiet():
    return mock.patch('builtins.print')


class NewSourceTests(unittest.TestCase):
    def test_a_site_behind_cloudflare_goes_in_through_byparr(self):
        prowlarr = Prowlarr(guarded={'EZTV'})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            made = connect.created_indexer({'name': 'EZTV', 'tags': []}, 'EZTV', 'k')
        self.assertEqual(made['tags'], [7])
        [proxy] = prowlarr.proxies
        self.assertEqual(proxy['name'], 'Byparr (sites behind Cloudflare)')
        self.assertEqual(proxy['tags'], [7])
        self.assertIn({'name': 'host', 'value': 'http://byparr:8191/'}, proxy['fields'])

    def test_one_cloudflare_turns_away_through_byparr_too_is_added_all_the_same(self):
        # Cloudflare may refuse a site through Byparr too (1337x, EZTV, The Pirate Bay from
        # some networks): it is still added, not left to be added by hand.
        prowlarr = Prowlarr(guarded={'EZTV'}, stubborn={'EZTV'})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            made = connect.created_indexer({'name': 'EZTV', 'tags': []}, 'EZTV', 'k')
        self.assertEqual(made['tags'], [7])  # through Byparr, which Prowlarr tries at each search
        self.assertEqual([(s['name'], s['enable']) for s in prowlarr.sources], [('EZTV', True)])
        self.assertIn(('PUT', '/indexer/1?forceSave=true'), prowlarr.calls)
        # The proxy itself is saved without Prowlarr's test (Byparr may still be starting).
        self.assertIn(('POST', '/indexerproxy?forceSave=true'), prowlarr.calls)

    def test_a_site_prowlarr_sent_to_byparr_by_itself_is_added_all_the_same(self):
        # A site refused at once with "Empty cookies returned by FlareSolverr" (The Pirate
        # Bay, say) is still added, not left to be added by hand.
        prowlarr = Prowlarr(stubborn={'The Pirate Bay'})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            made = connect.created_indexer({'name': 'The Pirate Bay', 'tags': []}, 'The Pirate Bay', 'k')
        self.assertEqual((made['tags'], made['enable']), ([7], True))
        self.assertIn(('PUT', '/indexer/1?forceSave=true'), prowlarr.calls)

    def test_a_site_already_sent_through_byparr_is_added_without_a_second_try(self):
        prowlarr = Prowlarr(stubborn={'EZTV'})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            connect.cloudflare_tag('k')
            made = connect.created_indexer({'name': 'EZTV', 'tags': [7]}, 'EZTV', 'k')
        self.assertEqual(made['tags'], [7])
        # Its one try, then it is created switched off and switched on: no second try.
        self.assertEqual(len([c for c in prowlarr.calls if c == ('POST', '/indexer')]), 2)

    def test_a_site_that_does_not_answer_now_is_added_all_the_same(self):
        # Torrentio down or limiting requests: added, as the sites behind Cloudflare are.
        down = 'prowlarr /indexer: HTTP 400: Unable to connect to indexer, check the log for more details'
        prowlarr = Prowlarr(stubborn={'Torrentio'})
        prowlarr.stubborn_reason = down
        with mock.patch.object(connect, 'request', prowlarr), quiet() as said:
            made = connect.created_indexer({'name': 'Torrentio', 'tags': []}, 'Torrentio', 'k')
        self.assertEqual(made['tags'], [])  # reached directly, not through Byparr
        self.assertEqual([s['name'] for s in prowlarr.sources], ['Torrentio'])
        self.assertIn('Torrentio: not reached yet', str(said.call_args_list))
        # One with a login of its own may have a wrong key: refused, so it is asked again.
        login = {'name': 'Private', 'tags': [], 'fields': [{'name': 'apiKey', 'required': True}]}
        prowlarr = Prowlarr(stubborn={'Private'})
        prowlarr.stubborn_reason = down
        with mock.patch.object(connect, 'request', prowlarr), quiet(), self.assertRaises(RuntimeError):
            connect.created_indexer(login, 'Private', 'k')
        self.assertEqual(prowlarr.sources, [])

    def test_other_sites_are_reached_directly(self):
        prowlarr = Prowlarr(guarded={'EZTV'})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            made = connect.created_indexer({'name': 'YTS', 'tags': []}, 'YTS', 'k')
        self.assertEqual(made['tags'], [])
        self.assertEqual(prowlarr.proxies, [])

    def test_another_refusal_is_not_retried(self):
        prowlarr = Prowlarr()

        def refusing(app, key, endpoint, method='GET', payload=None, timeout=12):
            if endpoint == '/indexer':
                raise RuntimeError('prowlarr /indexer: HTTP 400: check the API key')
            return prowlarr(app, key, endpoint, method, payload)

        with mock.patch.object(connect, 'request', refusing), quiet():
            with self.assertRaisesRegex(RuntimeError, 'API key'):
                connect.created_indexer({'name': 'Beta', 'tags': []}, 'Beta', 'k')
        self.assertEqual(prowlarr.proxies, [])

    def test_a_flaresolverr_proxy_of_your_own_is_used_as_it_is(self):
        mine = {'implementation': 'FlareSolverr', 'name': 'Mine', 'tags': [3], 'fields': []}
        prowlarr = Prowlarr(guarded={'EZTV'}, proxies=[mine])
        prowlarr.tags = [{'id': 3, 'label': 'cloudflare'}]
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            made = connect.created_indexer({'name': 'EZTV', 'tags': []}, 'EZTV', 'k')
        self.assertEqual(made['tags'], [3])
        self.assertEqual(prowlarr.proxies, [mine])

    def test_without_byparr_the_refusal_is_said_as_before(self):
        prowlarr = Prowlarr(guarded={'EZTV'})

        def no_byparr(app, key, endpoint, method='GET', payload=None, timeout=12):
            if (method, endpoint) == ('POST', '/indexerproxy?forceSave=true'):
                raise RuntimeError('prowlarr /indexerproxy: HTTP 400: Unable to reach byparr')
            return prowlarr(app, key, endpoint, method, payload)

        with mock.patch.object(connect, 'request', no_byparr), quiet():
            with self.assertRaisesRegex(RuntimeError, 'CloudFlare'):
                connect.created_indexer({'name': 'EZTV', 'tags': []}, 'EZTV', 'k')

    def test_byparr_still_starting_is_waited_for(self):
        prowlarr = Prowlarr(guarded={'1337x'})
        refused = []

        def starting(app, key, endpoint, method='GET', payload=None, timeout=12):
            if (method, endpoint) == ('POST', '/indexerproxy?forceSave=true') and len(refused) < 2:
                refused.append(endpoint)
                raise RuntimeError(
                    'prowlarr /indexerproxy?forceSave=true: HTTP 400: Unable to connect to proxy: '
                    'HTTP request failed: [408:RequestTimeout] [POST] at [http://byparr:8191/v1]'
                )
            return prowlarr(app, key, endpoint, method, payload)

        waited = []
        with (
            mock.patch.object(connect, 'request', starting),
            mock.patch.object(connect, 'wait', waited.append),
            quiet(),
        ):
            made = connect.created_indexer({'name': '1337x', 'tags': []}, '1337x', 'k')
        self.assertEqual(len(refused), 2)
        self.assertEqual(waited, [connect.BYPARR_WAIT, connect.BYPARR_WAIT])
        self.assertEqual(made['tags'], [7])

    def test_byparr_that_never_answers_is_given_up_on(self):
        prowlarr = Prowlarr(guarded={'1337x'})

        def never(app, key, endpoint, method='GET', payload=None, timeout=12):
            if (method, endpoint) == ('POST', '/indexerproxy?forceSave=true'):
                raise RuntimeError('prowlarr /indexerproxy: HTTP 400: [408:RequestTimeout]')
            return prowlarr(app, key, endpoint, method, payload)

        waited = []
        with mock.patch.object(connect, 'request', never), mock.patch.object(connect, 'wait', waited.append), quiet():
            with self.assertRaisesRegex(RuntimeError, 'CloudFlare'):
                connect.created_indexer({'name': '1337x', 'tags': []}, '1337x', 'k')
        self.assertEqual(len(waited), connect.BYPARR_TRIES - 1)


class EarlierSourceTests(unittest.TestCase):
    def test_a_failing_source_behind_cloudflare_gets_the_tag(self):
        sources = [{'id': 1, 'name': 'EZTV', 'tags': []}, {'id': 2, 'name': 'YTS', 'tags': []}]
        prowlarr = Prowlarr(guarded={'EZTV'}, sources=sources, failing={1})
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            connect.unblock_existing('k', prowlarr.sources)
        self.assertEqual([s['tags'] for s in prowlarr.sources], [[7], []])

    def test_sources_that_work_are_not_visited(self):
        sources = [{'id': 1, 'name': 'EZTV', 'tags': []}]
        prowlarr = Prowlarr(guarded={'EZTV'}, sources=sources, failing=())
        with mock.patch.object(connect, 'request', prowlarr), quiet():
            connect.unblock_existing('k', prowlarr.sources)
        self.assertNotIn(('POST', '/indexer/test'), prowlarr.calls)
        self.assertEqual(prowlarr.proxies, [])

    def test_an_upgrade_tries_each_earlier_source_once(self):
        # Sites added by hand that have not failed a search yet are tried once at an upgrade,
        # so one Cloudflare turns away gets the proxy's tag too.
        sources = [{'id': 1, 'name': '1337x', 'tags': []}, {'id': 2, 'name': 'YTS', 'tags': []}]
        prowlarr = Prowlarr(guarded={'1337x'}, sources=sources, failing=())
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(connect, 'request', prowlarr), quiet():
                connect.unblock_existing('k', prowlarr.sources, root)
            self.assertEqual([s['tags'] for s in prowlarr.sources], [[7], []])
            self.assertIn(('PUT', '/indexer/1?forceSave=true'), prowlarr.calls)
            tests = len([c for c in prowlarr.calls if c == ('POST', '/indexer/test')])
            self.assertEqual(tests, 2)
            with mock.patch.object(connect, 'request', prowlarr), quiet():
                connect.unblock_existing('k', prowlarr.sources, root)
            self.assertEqual(len([c for c in prowlarr.calls if c == ('POST', '/indexer/test')]), tests)

    def test_without_byparr_nothing_is_recorded_so_the_next_run_tries_again(self):
        sources = [{'id': 1, 'name': 'EZTV', 'tags': []}]
        prowlarr = Prowlarr(guarded={'EZTV'}, sources=sources)
        with tempfile.TemporaryDirectory() as root:
            with (
                mock.patch.object(connect, 'request', prowlarr),
                mock.patch.object(connect, 'cloudflare_tag', return_value=None),
                quiet(),
            ):
                connect.unblock_existing('k', prowlarr.sources, root)
            self.assertFalse((Path(root) / 'appdata/prowlarr/nekoserver-cloudflare-checked.json').exists())


class ComposeTests(unittest.TestCase):
    def test_byparr_runs_beside_prowlarr_and_publishes_nothing(self):
        text = (ROOT / 'compose' / 'prowlarr.yaml').read_text()
        byparr = text[text.index('  byparr:') : text.index('\nnetworks:')]
        self.assertIn('image: ghcr.io/thephaseless/byparr:latest', byparr)
        self.assertNotIn('ports:', byparr)
        self.assertIn('no-new-privileges=true', byparr)
        # Not on the apps' shared network: only Prowlarr, on a network of their own, reaches it.
        self.assertNotIn('- neko-media', byparr)

    def test_byparr_says_it_is_healthy_soon_after_a_start(self):
        # Its image looks every 15 minutes: the monthly check and the update night, which
        # wait 5 minutes for every container to be healthy, failed on it after every restart.
        text = (ROOT / 'compose' / 'prowlarr.yaml').read_text()
        byparr = text[text.index('  byparr:') : text.index('\nnetworks:')]
        self.assertIn('healthcheck:', byparr)
        self.assertIn('interval: 30s', byparr)
        self.assertIn('"http://127.0.0.1:8191/"', byparr)

    def test_byparrs_health_check_never_opens_a_browser(self):
        # Byparr's /health and /v1 each start a browser and load a page (its src/endpoints.py):
        # every 30 seconds, that keeps a slow server busy all the time.
        text = (ROOT / 'compose' / 'prowlarr.yaml').read_text()
        test = next(line for line in text.splitlines() if 'http://127.0.0.1:8191' in line)
        self.assertNotRegex(test, '8191/(health|v1)')


if __name__ == '__main__':
    unittest.main()
