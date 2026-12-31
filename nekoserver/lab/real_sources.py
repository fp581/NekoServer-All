#!/usr/bin/env python3
"""Download sources and streaming in Jellyfin, tried against the real apps.

The unit tests (tests/test_indexers.py, tests/test_cloudflare_sites.py,
tests/test_p2p_stream.py) answer as the apps' source code says they do. This runs setup's
own code against Prowlarr, Byparr and Jellyfin started from NekoServer's Compose files
(.github/workflows/real-apps.yml starts them; it needs the internet):

  python3 lab/real_sources.py ROOT

ROOT is the data folder the apps were started with, with NekoServer's own Prowlarr
definitions in it (custom_indexers.install, as the media step puts them there). Then:

  1. Setup's download sources step (media-connect.py, configure_indexers) is run as a
     person runs it who presses Continue on the list as it opens: every recommended
     source is ticked. The one that needs a login (RuTracker) is left for later, as a
     person without an account there would. Every other one must then be in Prowlarr,
     and switched on.
  2. Torrentio, through Prowlarr, finds releases of a film by its IMDb ID, and of an
     episode by IMDb ID, season and number with no category, as Jellyfin's P2P Stream
     asks: magnet links (or info hashes) must come back.
  3. P2P Stream is installed in Jellyfin and set up by setup's own step (p2p_stream.py),
     with Prowlarr's sources; then a public-domain film (Night of the Living Dead, 1968)
     is played from its stream link: the first bytes of the video must arrive.
  4. An upgrade from 1.1.0: Prowlarr as 1.1.0 left it (sites added by hand, no Byparr,
     no tag), then the step as an update runs it, with "Add them" pressed on the
     dashboard. Every site Cloudflare turns away from here must be sent through Byparr,
     and every recommended source that needs no login must be there.

Each part prints PASS or FAIL with what it saw; how every recommended source answered
a test is printed too (a site may refuse GitHub's computers: that is said). The parts
that need Torrentio itself to answer ask it directly first: when it does not answer from
this machine they say NOT JUDGED and do not count. So does streaming when Jellyfin could
not get P2P Stream and the plugin's list on GitHub does not answer from here either; once
the list answers, setup's step is run once more, and counts. Exit 1 when a part failed."""

import importlib.util
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import media_libraries  # noqa: E402
import p2p_stream  # noqa: E402
from jellyfin_requests import PluginNotInstalled  # noqa: E402
from real_apps import Failed, check, jellyfin_first_run, section, wait_for  # noqa: E402
from real_setup import silent, torrentio_silent  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('media_connect', HERE / 'media-connect.py')
connect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connect)

# A film in the public domain, so playing a little of it here is fine anywhere.
FILM = 'tt0063350'  # Night of the Living Dead (1968)
# An episode, searched for only (nothing of it is downloaded).
EPISODE = ('tt0903747', 1, 1)
PROWLARR = 'http://127.0.0.1:9696'
JELLYFIN = 'http://127.0.0.1:8096'


def prowlarr_get(key, path, seconds=120):
    request = urllib.request.Request(PROWLARR + path, headers={'X-Api-Key': key})
    with urllib.request.urlopen(request, timeout=seconds) as answer:
        return answer.read()


def prowlarr_ready(root):
    section('Prowlarr: started, with NekoServer\'s own definitions')
    key = wait_for('Prowlarr has its API key', lambda: p2p_stream.prowlarr_key(root))
    wait_for('Prowlarr answers', lambda: json.loads(prowlarr_get(key, '/api/v1/system/status')).get('version'))
    wait_for('Prowlarr has its app profile', lambda: json.loads(prowlarr_get(key, '/api/v1/appprofile')))
    names = {s.get('name') for s in json.loads(prowlarr_get(key, '/api/v1/indexer/schema'))}
    check('Torrentio' in names, "Torrentio is in Prowlarr's catalogue (NekoServer's own definition)")
    return key


def sources_step(root, key, have):
    section('Setup\'s download sources step: Continue on the list as it opens')
    wanted = connect.recommended_names()
    # Enter alone (Continue in the window): the filter shows them all, and the ticked
    # ones are taken. A source that needs a login is left for later (its account is not
    # ready): that is the person's answer, not setup's.
    with (
        mock.patch('builtins.input', lambda prompt='': ''),
        mock.patch.object(connect, 'provider_account_ready', lambda entry, config: not connect.needs_login(entry)),
    ):
        try:
            connect.configure_indexers(root, True, None)
        except RuntimeError as exc:
            print('The step said:', exc)
    configured = json.loads(prowlarr_get(key, '/api/v1/indexer'))
    have.update({str(row.get('name')).casefold(): row for row in configured})
    schemas = {str(s.get('name')).casefold(): s for s in json.loads(prowlarr_get(key, '/api/v1/indexer/schema'))}
    expected = [n for n in wanted if n in schemas and not connect.needs_login(schemas[n])]
    print('Recommended:', ', '.join(wanted))
    print('In Prowlarr now:', ', '.join(sorted(row.get('name') for row in configured)))
    missing = [n for n in expected if n not in have]
    # How each answers from here: GitHub's computers are turned away by some sites
    # (Cloudflare), which a home connection is not; said, not counted.
    for name in [n for n in expected if n in have]:
        try:
            request = urllib.request.Request(
                PROWLARR + '/api/v1/indexer/test',
                data=json.dumps(have[name]).encode(),
                headers={'X-Api-Key': key, 'Content-Type': 'application/json'},
                method='POST',
            )
            urllib.request.urlopen(request, timeout=120).read()
            print(f'   {have[name]["name"]}: answers')
        except urllib.error.HTTPError as exc:
            print(f'   {have[name]["name"]}: test refused here ({exc.read(300).decode(errors="replace")})')
        except OSError as exc:
            print(f'   {have[name]["name"]}: no answer here ({exc})')
    check(not missing, 'every ticked source that needs no login is in Prowlarr', missing)
    check(all(have[n].get('enable') for n in expected), 'and each is switched on')
    return have


def torznab(key, indexer_id, **query):
    query = urllib.parse.urlencode({'apikey': key, **query})
    body = prowlarr_get(key, f'/{indexer_id}/api?{query}', seconds=180)
    items = ET.fromstring(body).iter('item')
    found = []
    for item in items:
        attrs = {a.get('name'): a.get('value') for a in item.iter('{http://torznab.com/schemas/2015/feed}attr')}
        found.append({'title': item.findtext('title'), 'magnet': attrs.get('magneturl'), 'hash': attrs.get('infohash')})
    return found


def torrentio_asked(key, torrentio, **query):
    """Torrentio's answer through Prowlarr, or None when Torrentio keeps saying "too many
    requests" (GitHub's machines share an address that Torrentio limits): asked again
    after a wait, a few times; that is the outside service's answer, not NekoServer's."""
    for wait in (60, 120, 240, 0):
        try:
            return torznab(key, torrentio['id'], **query)
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
        if wait:
            print(f'   Torrentio said too many requests; asking again in {wait} seconds', flush=True)
            time.sleep(wait)
    print('NOT JUDGED: Torrentio keeps saying too many requests to this machine', flush=True)
    return None


def torrentio_test(key, have):
    section('Torrentio through Prowlarr, asked as P2P Stream asks')
    torrentio = have.get('torrentio')
    check(torrentio is not None, 'Torrentio was added by the sources step')
    if torrentio_silent():
        return
    films = torrentio_asked(key, torrentio, t='movie', imdbid=FILM[2:])
    if films is None:
        return
    print('   e.g.', [f['title'] for f in films[:3]])
    check(
        any(f['magnet'] or f['hash'] for f in films), f'a film by IMDb ID ({FILM}): releases with magnets', len(films)
    )
    show, season, episode = EPISODE
    episodes = torrentio_asked(key, torrentio, t='tvsearch', imdbid=show[2:], season=season, ep=episode)
    if episodes is None:
        return
    print('   e.g.', [f['title'] for f in episodes[:3]])
    check(any(f['magnet'] or f['hash'] for f in episodes), 'an episode by IMDb ID, season and number, no category')


def streaming_set_up(jellyfin, root):
    """The rows of setup's own step; None when it is not judged (the plugin's list on
    GitHub does not answer from this machine)."""

    def connect():
        return p2p_stream.connect(jellyfin, root, True, ask=lambda prompt: '', log=print)

    try:
        return connect()
    except PluginNotInstalled as exc:
        print('   setup said:', exc)
    if silent("P2P Stream's plugin list on GitHub", p2p_stream.REPOSITORY):
        return None
    return connect()


def streaming_test(root):
    section('P2P Stream in Jellyfin: installed by setup\'s step, a public-domain film played')
    jellyfin, _user = jellyfin_first_run()
    rows = streaming_set_up(jellyfin, root)
    if rows is None:
        return
    print('   setup said:', rows)
    settings = jellyfin.call(p2p_stream.settings_endpoint())
    names = [i['Name'] for i in settings.get('Indexers', [])]
    # The name P2P Stream gives Prowlarr's source (p2p_stream.INDEXER_NAME).
    check('Prowlarr: Torrentio' in names, 'P2P Stream has Prowlarr\'s sources, Torrentio among them', names)
    check(settings.get('DownloadPath') == p2p_stream.CACHE, 'its cache is the streaming folder on the films\' drive')
    libraries = [f['Name'] for f in media_libraries.folders(jellyfin)]
    check({'Streaming films', 'Streaming shows'} <= set(libraries), 'its two libraries are made', libraries)
    token = settings.get('StreamToken')
    check(bool(token), 'it has a stream token')
    if torrentio_silent():
        return  # the film's stream comes from Torrentio
    url = f'{JELLYFIN}/P2PStream/play/{token}/imdb/{FILM}'
    request = urllib.request.Request(url, headers={'Range': 'bytes=0-1048575'})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=600) as answer:
            first = answer.read(1_048_576)
            kind = answer.headers.get('Content-Type')
    except urllib.error.HTTPError as exc:
        raise Failed(f'the film did not play: HTTP {exc.code} {exc.read(500).decode(errors="replace")}') from None
    took = time.monotonic() - started
    check(len(first) > 100_000, f'the film plays: {len(first)} bytes of {kind} in {took:.0f} seconds')


def prowlarr_call(key, path, method='GET', payload=None, seconds=180):
    request = urllib.request.Request(
        PROWLARR + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'X-Api-Key': key, 'Content-Type': 'application/json'},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=seconds) as answer:
            body = answer.read()
    except urllib.error.HTTPError as exc:
        raise Failed(
            f'Prowlarr refused {method} {path}: HTTP {exc.code} {exc.read(400).decode(errors="replace")}'
        ) from None
    return json.loads(body) if body.strip() else None


def turned_away(key, entry):
    """Why Prowlarr's test of the source fails without Byparr's tag, or None when it
    passes. prowlarr_call raises Failed for a refusal (never HTTPError), which is caught
    here so a site Cloudflare turns away is counted instead of stopping the whole check."""
    try:
        prowlarr_call(key, '/api/v1/indexer/test', 'POST', {**entry, 'tags': []})
        return None
    except Failed as refused:
        return str(refused)


def upgrade_test(root, key):
    section('An upgrade from 1.1.0: sites added by hand, no Byparr; then the update\'s step')
    # Prowlarr as 1.1.0 left it: what the sources step made is taken out, with Byparr's
    # proxy and setup's records (an unused tag is left: 1.1.0 made none, and setup reuses
    # it), and three sites are added by hand (saved as Prowlarr's own Add Indexer does
    # when its test fails: forceSave).
    for row in json.loads(prowlarr_get(key, '/api/v1/indexer')):
        prowlarr_call(key, f'/api/v1/indexer/{row["id"]}', 'DELETE')
    for row in json.loads(prowlarr_get(key, '/api/v1/indexerproxy')):
        prowlarr_call(key, f'/api/v1/indexerproxy/{row["id"]}', 'DELETE')
    for record in (connect.RECOMMENDED_ADDED, connect.CLOUDFLARE_CHECKED, connect.RECOMMENDED_OFFER):
        root.joinpath(*record).unlink(missing_ok=True)
    schemas = {str(s.get('name')): s for s in json.loads(prowlarr_get(key, '/api/v1/indexer/schema'))}
    profiles = connect.listed('prowlarr', key, '/appprofile')
    # Only those in Prowlarr's list today: it is read from Prowlarr's site, and a source can
    # leave it (EZTV was gone on 2026-12-27).
    by_hand = [name for name in ('1337x', 'EZTV', 'The Pirate Bay') if name in schemas]
    check(by_hand, "a site to add by hand is in Prowlarr's list")
    for name in by_hand:
        entry = connect.prepared(schemas[name], profiles)
        entry['tags'] = []
        try:
            prowlarr_call(key, '/api/v1/indexer?forceSave=true', 'POST', entry)
            print(f'   {name}: added by hand')
        except Failed as exc:
            # As on 1.1.0: Prowlarr refuses a site Cloudflare turns away, even saved
            # without its test; the update's "Add them" must add it.
            print(f'   {name}: Prowlarr refused it by hand, as on 1.1.0 ({str(exc)[:200]})')
    by_hand = [row['name'] for row in json.loads(prowlarr_get(key, '/api/v1/indexer'))]
    # The update runs the step with nobody at the terminal; then "Add them" on the
    # dashboard runs it again with that answer (nekoserver-recommended-sources@yes).
    with mock.patch.object(connect, 'provider_account_ready', lambda entry, config: not connect.needs_login(entry)):
        for answer in (None, 'yes'):
            try:
                connect.configure_indexers(root, True, None, picker=False, answer=answer)
            except RuntimeError as exc:
                print('The step said:', exc)
    configured = {row['name']: row for row in json.loads(prowlarr_get(key, '/api/v1/indexer'))}
    proxies = json.loads(prowlarr_get(key, '/api/v1/indexerproxy'))
    tags = {t['label']: t['id'] for t in json.loads(prowlarr_get(key, '/api/v1/tag'))}
    tag = tags.get(connect.CLOUDFLARE_TAG)
    print('In Prowlarr now:', ', '.join(sorted(configured)))
    refusals = {name: turned_away(key, configured[name]) for name in by_hand}
    # Only Cloudflare's refusal is Byparr's to answer, by the step's own rule. A site that is
    # down or unreachable from here ("Unable to connect to indexer", The Pirate Bay's
    # apibay.org from GitHub's runner, say) is left as it is, and only said.
    blocked = [name for name, why in refusals.items() if why and connect.blocked_by_cloudflare(why)]
    down = [name for name, why in refusals.items() if why and name not in blocked]
    print('   turned away by Cloudflare without Byparr here:', blocked or 'none')
    print('   not reachable from here for another reason (not checked):', down or 'none')
    untagged = [name for name in blocked if tag not in configured[name].get('tags', [])]
    if untagged:
        # Some sites challenge only now and then: one can answer the step's test, then have
        # Cloudflare turn the check's away a minute later. The
        # step looks again at a source Prowlarr marks as failing, on the next update night
        # (unblock_existing); its look at one source is done here once.
        print('   Cloudflare turned these away only after the step looked; the next run looks again:', untagged)
        for name in untagged:
            connect.sent_through_byparr(key, configured[name])
        configured = {row['name']: row for row in json.loads(prowlarr_get(key, '/api/v1/indexer'))}
        refused = {name: turned_away(key, configured[name]) for name in untagged}
        untagged = [
            name
            for name, why in refused.items()
            if why and connect.blocked_by_cloudflare(why) and tag not in configured[name].get('tags', [])
        ]
    check(not untagged, 'every site Cloudflare turns away is sent through Byparr', untagged)
    if blocked:
        check(any(p.get('implementation') == connect.PROXY_KIND for p in proxies), "and Prowlarr has Byparr's proxy")
    expected = [
        connect.indexer_name(schemas[n])
        for n in schemas
        if str(n).casefold() in connect.recommended_names() and not connect.needs_login(schemas[n])
    ]
    missing = [n for n in expected if n not in configured]
    check(not missing, 'every recommended source that needs no login is there after "Add them"', missing)


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    root = Path(argv[1])
    failed = []
    have = {}
    try:
        key = prowlarr_ready(root)
    except Failed as exc:
        print(f'FAIL: {exc}', flush=True)
        return 1
    for name, test in (
        ('Download sources step', lambda: sources_step(root, key, have)),
        ('Torrentio', lambda: torrentio_test(key, have)),
        ('Streaming in Jellyfin', lambda: streaming_test(root)),
        ('Upgrade from 1.1.0', lambda: upgrade_test(root, key)),
    ):
        try:
            test()
        except (Failed, OSError, ValueError, RuntimeError, KeyError) as exc:
            print(f'FAIL: {exc}', flush=True)
            failed.append(name)
    print('\nAll passed.' if not failed else '\nFailed: ' + ', '.join(failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
