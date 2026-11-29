"""Torrentio as a download source NekoServer adds to Prowlarr's catalogue itself
(prowlarr-definitions/torrentio.yml, custom_indexers.py).

Prowlarr is not run here. The definition is read as YAML, and its paths and fields are
worked out with the few rules of Prowlarr's Cardigann engine it uses (flat "if ... else
... end", "or", plain variables; the "split" and "regexp" filters; a magnet link made
from the info hash of a public definition), so a mistake in the templates shows here."""

import hashlib
import importlib.util
import os
import re
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import custom_indexers  # noqa: E402

try:
    import yaml  # only these tests and test_review_fixes read YAML; CI installs it
except ImportError:  # pragma: no cover
    yaml = None

DEFINITION = ROOT / 'prowlarr-definitions' / 'torrentio.yml'
SITE = 'https://torrentio.strem.fun/'


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---- the few rules of Prowlarr's templates the definition uses ----------------------------


def value(name, variables):
    """A variable's value; None and "" both count as not set (as in Prowlarr)."""
    return variables.get(name) or None


def condition(text, variables):
    """`.Name` or `or .A .B`: whether it is set."""
    parts = text.split()
    if parts[0] == 'or':
        return any(value(name, variables) for name in parts[1:])
    if parts[0] == 'and':
        return all(value(name, variables) for name in parts[1:])
    return value(parts[0], variables) is not None


IF_BLOCK = re.compile(r'{{\s*if\s+(.+?)\s*}}(.*?){{\s*else\s*}}(.*?){{\s*end\s*}}')
VARIABLE = re.compile(r'{{\s*(\.[A-Za-z.]+)\s*}}')


def render(template, variables):
    """A template as Prowlarr's engine makes it: each flat if/else/end block, then the
    plain variables. A nested "if" would be cut wrongly here, as it is in Prowlarr."""
    text = IF_BLOCK.sub(lambda m: m[2] if condition(m[1], variables) else m[3], str(template))
    if '{{' in VARIABLE.sub('', text):
        raise AssertionError('Something in the template Prowlarr would not understand: ' + text)
    return VARIABLE.sub(lambda m: value(m[1], variables) or '', text)


def query(imdb=None, season=None, ep=None, keywords='', categories=()):
    """The variables Prowlarr gives a search, and the categories it asks for. `.Query.Q` is
    what was typed; `.Query.Keywords` adds a TV search's episode ("S02E05", "S02"), so it
    is set for every search with a season (seen with Prowlarr 2.7.0)."""
    episode = (f'S{int(season):02d}' + (f'E{int(ep):02d}' if ep else '')) if season else ''
    said = f'{keywords} {episode}'.strip()
    variables = {
        '.Query.IMDBID': imdb,
        '.Query.Season': season,
        '.Query.Ep': ep,
        '.Query.Q': keywords,
        '.Query.Keywords': said,
        '.Keywords': said,
        '.Config.sitelink': SITE,
        '.True': 'True',
        '.False': None,
    }
    return variables, set(categories)


def asked(definition, variables, categories):
    """The one address Prowlarr asks for a search: the first path whose categories the
    search asks for (every path, when it asks for none). The paths of a search share one
    paging loop that stops at the first page that is not full, and Torrentio's answer never
    fills one, so the later paths are never asked (Prowlarr 2.7.0, HttpIndexerBase); its
    test when the indexer is added asks only the first request too."""
    names = {m['id']: m['cat'] for m in definition['caps']['categorymappings']}
    for path in definition['search']['paths']:
        wanted = {names[c] for c in path.get('categories', [])}
        if wanted and categories and not wanted & categories:
            continue
        return SITE + render(path['path'], variables)
    return None


def run_filter(text, step):
    if step['name'] == 'split':
        separator, index = step['args']
        return text.split(separator[0])[int(index)]
    if step['name'] == 'regexp':
        found = re.search(step['args'], text)
        return found[1] if found else ''
    raise AssertionError('A filter these tests do not know: ' + step['name'])


def releases(definition, answer, variables):
    """The releases Prowlarr would make of one answer of Torrentio's."""
    found = []
    rows = answer[definition['search']['rows']['selector']]
    for row in rows:
        result = dict(variables)
        release = {}
        for name, field in definition['search']['fields'].items():
            text = row.get(field['selector'], '') if 'selector' in field else render(field['text'], result)
            for step in field.get('filters', []):
                text = run_filter(text, step)
            release[name] = text
            result['.Result.' + name] = text
        # Prowlarr: a public definition's release with an info hash and no link of its own
        # gets a magnet link made from the hash and the title.
        if definition['type'] == 'public' and release.get('infohash') and 'magnet' not in release:
            release['magnet'] = (
                'magnet:?xt=urn:btih:' + release['infohash'] + '&dn=' + urllib.parse.quote(release['title'])
            )
        found.append(release)
    return found


def stream(title, seeders, size, source='EZTV'):
    """A stream as Torrentio gives it; its info hash made up from its title."""
    return {
        'name': 'Torrentio\n1080p',
        'title': f'{title}\n\U0001f464 {seeders} \U0001f4be {size} ⚙️ {source}',
        'infoHash': hashlib.sha1(title.encode()).hexdigest(),
        'fileIdx': 0,
        'behaviorHints': {'bingeGroup': 'torrentio|1080p'},
        'sources': ['tracker:udp://tracker.example:1337/announce'],
    }


@unittest.skipUnless(yaml, 'PyYAML is not installed')
class DefinitionTests(unittest.TestCase):
    def setUp(self):
        self.definition = yaml.safe_load(DEFINITION.read_text(encoding='utf-8'))

    def test_it_is_a_public_definition_searched_by_imdb_number(self):
        d = self.definition
        self.assertEqual((d['id'], d['name'], d['type']), ('torrentio', 'Torrentio', 'public'))
        self.assertEqual(d['links'], [SITE])
        self.assertEqual(d['settings'], [], 'no account, no key')
        self.assertGreaterEqual(d['requestDelay'], 1)
        modes = d['caps']['modes']
        self.assertEqual(modes['search'], ['q'])
        # IMDb numbers only, so Sonarr asks with imdbid (it prefers tvdbid when offered).
        self.assertIn('imdbid', modes['tv-search'])
        self.assertNotIn('tvdbid', modes['tv-search'])
        self.assertIn('imdbid', modes['movie-search'])
        self.assertEqual({m['cat'] for m in d['caps']['categorymappings']}, {'Movies', 'TV'})
        # The note the catalogue shows is the one the picker gives.
        self.assertIn('never offers new releases on its own', d['description'])
        # Prowlarr makes the magnet link itself: an info hash, and no link of its own.
        fields = d['search']['fields']
        self.assertEqual(fields['infohash'], {'selector': 'infoHash'})
        self.assertNotIn('magnet', fields)
        self.assertNotIn('download', fields)

    def test_a_film_is_asked_for_by_its_imdb_number(self):
        # Radarr asks for Movies (2000): the film path, alone.
        variables, categories = query('tt0133093', categories=['Movies'])
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/movie/tt0133093.json')

    def test_an_episode_and_a_season_are_asked_for_as_torrentio_names_them(self):
        # Sonarr asks for TV (5000): the series path, although Keywords carries "S02E05".
        variables, categories = query('tt0903747', season='2', ep='5', categories=['TV'])
        self.assertEqual(variables['.Query.Keywords'], 'S02E05')
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/series/tt0903747:2:5.json')
        # A whole season: episode 1, whose answer also lists the season's packs.
        variables, categories = query('tt0903747', season='2', categories=['TV'])
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/series/tt0903747:2:1.json')

    def test_each_search_finds_its_own_path_first(self):
        # Only the first path that applies is ever asked: a film path first would answer
        # every TV search with nothing, so the categories must send Sonarr past it.
        paths = self.definition['search']['paths']
        self.assertEqual([p.get('categories') for p in paths], [['movie'], ['series']])
        # A TV search that names no category (Jellyfin's P2P Stream asks so) reaches the
        # first path, which asks for the episode all the same.
        variables, categories = query('tt0903747', season='2', ep='5')
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/series/tt0903747:2:5.json')

    def test_a_search_by_name_alone_finds_nothing_and_never_guesses_an_id(self):
        # Torrentio answers ANY "tt" number with streams, so none may be made up.
        for cats in ([], ['Movies'], ['TV']):
            variables, categories = query(keywords='the matrix', categories=cats)
            url = asked(self.definition, variables, categories)
            self.assertIn(url, (SITE + 'stream/movie/none.json', SITE + 'stream/series/none:1:1.json'))
            self.assertNotIn('tt', url.rsplit('/', 1)[1])

    def test_prowlarrs_empty_test_search_gets_one_known_title(self):
        # Prowlarr refuses an indexer whose empty test search returns nothing; its test
        # names no category and asks only the first request. RSS (no query) asks the same.
        variables, categories = query()
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/movie/tt0111161.json')
        variables, categories = query(categories=['TV'])
        self.assertEqual(asked(self.definition, variables, categories), SITE + 'stream/series/tt0903747:1:1.json')

    def test_magnet_links_are_made_from_the_streams(self):
        answer = {
            'streams': [
                stream('Some.Show.S02E05.1080p.WEB.h264', 352, '1.45 GB'),
                stream('Some Show Season 2 Complete 720p', 12, '9.8 GB', 'TorrentGalaxy'),
            ]
        }
        variables, _ = query('tt0903747', season='2', ep='5')
        first, second = releases(self.definition, answer, variables)
        self.assertEqual(first['title'], 'Some.Show.S02E05.1080p.WEB.h264')
        self.assertEqual((first['size'], first['seeders']), ('1.45 GB', '352'))
        self.assertEqual((second['size'], second['seeders']), ('9.8 GB', '12'))
        self.assertEqual(first['category'], 'series')
        self.assertEqual(first['imdbid'], 'tt0903747')
        for release, row in zip((first, second), answer['streams']):
            self.assertEqual(release['infohash'], row['infoHash'])
            self.assertTrue(release['magnet'].startswith('magnet:?xt=urn:btih:' + row['infoHash'] + '&dn='))
            # Each release is told apart by its hash (Prowlarr's guid is the details link).
            self.assertEqual(release['details'], SITE + '?btih=' + row['infoHash'])
        self.assertIn('dn=Some%20Show%20Season%202%20Complete%20720p', second['magnet'])
        variables, _ = query('tt0133093')
        (film,) = releases(self.definition, {'streams': [stream('A.Film.1999.2160p', 7, '18.45 GB')]}, variables)
        self.assertEqual(film['category'], 'movie')

    def test_the_file_reads_as_one_document_with_nekoservers_mark_first(self):
        text = custom_indexers.shipped_text('torrentio.yml')
        self.assertTrue(text.startswith(custom_indexers.MARK))
        self.assertEqual(yaml.safe_load(text), self.definition)


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        (self.data / 'appdata' / 'prowlarr').mkdir(parents=True)
        self.custom = self.data / 'appdata' / 'prowlarr' / 'Definitions' / 'Custom'
        self.target = self.custom / 'torrentio.yml'
        self.owners = []
        # Folders are given away by name in their open parent, the file by its open handle.
        noted = lambda name, uid, gid, dir_fd=None, follow_symlinks=True: self.owners.append(  # noqa: E731
            (name, uid, gid, follow_symlinks)
        )
        for name, fake in (('chown', noted), ('fchown', lambda fd, uid, gid: self.owners.append(('file', uid, gid)))):
            patch = mock.patch.object(custom_indexers.os, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.said = []

    def install(self):
        return custom_indexers.install(self.data, 1000, 1001, self.said.append)

    def test_the_definition_goes_into_prowlarrs_custom_folder_owned_by_prowlarrs_account(self):
        self.assertEqual(self.install(), ['torrentio.yml'])
        self.assertEqual(self.target.read_text(encoding='utf-8'), custom_indexers.shipped_text('torrentio.yml'))
        self.assertIn(('file', 1000, 1001), self.owners)
        self.assertIn(('Custom', 1000, 1001, False), self.owners)  # never through a link
        self.assertIn(('Definitions', 1000, 1001, False), self.owners)
        self.assertIn('Torrentio'.lower(), self.said[0])
        # Again: nothing written, so Prowlarr is not restarted for nothing.
        self.assertEqual(self.install(), [])
        # A newer NekoServer ships a changed definition: it replaces its own old one.
        self.target.write_text(custom_indexers.MARK + 'id: torrentio\n', encoding='utf-8')
        self.assertEqual(self.install(), ['torrentio.yml'])

    def test_a_definition_someone_put_there_is_never_replaced_or_removed(self):
        self.custom.mkdir(parents=True)
        self.target.write_text('id: torrentio\nname: My own Torrentio\n', encoding='utf-8')
        self.assertEqual(self.install(), [])
        self.assertIn('put there by someone else', self.said[-1])
        self.assertEqual(custom_indexers.remove(self.data, self.said.append), [])
        self.assertIn('My own Torrentio', self.target.read_text(encoding='utf-8'))

    def test_a_link_is_never_followed(self):
        self.custom.mkdir(parents=True)
        outside = self.data / 'elsewhere.yml'
        outside.write_text('x', encoding='utf-8')
        self.target.symlink_to(outside)
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertEqual(outside.read_text(encoding='utf-8'), 'x')
        # Prowlarr's folder itself a link out of the app SSD: refused.
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        (self.data / 'appdata' / 'prowlarr').rename(self.data / 'appdata' / 'old')
        (self.data / 'appdata' / 'prowlarr').symlink_to(other.name)
        with self.assertRaises(RuntimeError):
            custom_indexers.custom_folder(self.data)

    def test_a_folder_swapped_for_a_link_while_writing_is_never_followed(self):
        """The deep check: Prowlarr's account owns Definitions/Custom, and root wrote by path
        after checking it, so the folder swapped for a link in that gap put root's file
        (given to Prowlarr's account) in a folder Prowlarr may not write to. It is now
        written through the folder opened once, without links."""
        self.install()
        self.target.write_text(custom_indexers.MARK + 'id: older\n', encoding='utf-8')
        elsewhere = self.data / 'root-only'
        elsewhere.mkdir()
        flush = os.fsync

        def swap_then_sync(fd):
            # The moment the new file is written, before it is put in place.
            if not self.custom.is_symlink():
                self.custom.rename(self.custom.parent / 'kept')
                self.custom.symlink_to(elsewhere)
            flush(fd)

        with mock.patch.object(os, 'fsync', swap_then_sync):
            try:
                self.install()
            except (OSError, RuntimeError):
                pass  # refusing is right too
        self.assertEqual(list(elsewhere.iterdir()), [])
        # The definition went into the folder that was opened (Prowlarr's own, moved).
        self.assertEqual(
            (self.custom.parent / 'kept/torrentio.yml').read_text(encoding='utf-8'),
            custom_indexers.shipped_text('torrentio.yml'),
        )
        # Asked again with the link still there: refused, said plainly, nothing written.
        with self.assertRaises(RuntimeError) as refused:
            self.install()
        self.assertIn('is a link or not a folder now', str(refused.exception))
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_remove_takes_out_only_nekoservers_file(self):
        self.install()
        mine = self.custom / 'my-tracker.yml'
        mine.write_text('id: mine\n', encoding='utf-8')
        self.assertEqual(custom_indexers.remove(self.data, self.said.append), [self.target])
        self.assertFalse(self.target.exists())
        self.assertTrue(mine.exists())
        self.assertEqual(custom_indexers.remove(self.data, self.said.append), [])


class AtomicWriteTests(unittest.TestCase):
    def test_a_folder_swapped_for_a_link_after_the_check_is_not_followed(self):
        """neko_common.atomic_write checked the path, then made and renamed the file by
        path: a folder swapped for a link in between was followed (the file made where the
        link led, or the rename lost). Now the folder opened once is written in."""
        import neko_common

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / 'app-owned'
            folder.mkdir()
            elsewhere = Path(d) / 'root-only'
            elsewhere.mkdir()
            flush = os.fsync

            def swap_then_sync(fd):
                if not folder.is_symlink():
                    folder.rename(Path(d) / 'kept')
                    folder.symlink_to(elsewhere)
                flush(fd)

            with mock.patch.object(os, 'fsync', swap_then_sync):
                neko_common.atomic_write(folder / 'settings.json', '{}')
            self.assertEqual(list(elsewhere.iterdir()), [])
            self.assertEqual((Path(d) / 'kept/settings.json').read_text(), '{}')
            self.assertEqual(sorted(p.name for p in (Path(d) / 'kept').iterdir()), ['settings.json'])


class UninstallerTests(unittest.TestCase):
    def setUp(self):
        self.uninstaller = load('uninstaller_torrentio', 'uninstaller.py')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / 'srv' / 'nekoserver'
        (self.data / 'appdata' / 'prowlarr').mkdir(parents=True)
        with mock.patch.object(custom_indexers.os, 'chown'), mock.patch.object(custom_indexers.os, 'fchown'):
            custom_indexers.install(self.data, 1000, 1000, lambda line: None)
        self.file = self.data / 'appdata/prowlarr/Definitions/Custom/torrentio.yml'
        self.plan = SimpleNamespace(
            data='/srv/nekoserver',
            identified={'data': True},
            at=lambda path: self.root / str(path).lstrip('/'),
        )

    def test_it_goes_with_the_apps_even_when_their_data_stays(self):
        said = []
        self.uninstaller._remove_definitions(self.plan, {'server', 'apps'}, said.append)
        self.assertFalse(self.file.exists())
        self.assertEqual(said, ['  Removed ' + str(self.file)])

    def test_with_the_apps_data_it_goes_with_that_folder_and_on_another_drive_nothing_is_touched(self):
        self.uninstaller._remove_definitions(self.plan, {'apps', 'data'}, print)
        self.assertTrue(self.file.exists(), 'removed with appdata by the data choice')
        self.plan.identified = {'data': False}
        self.uninstaller._remove_definitions(self.plan, {'apps'}, print)
        self.assertTrue(self.file.exists())

    def test_the_removal_is_part_of_taking_out_the_apps(self):
        # One parent records both, in the order they were called.
        calls = mock.Mock(containers=mock.Mock(return_value=None), definitions=mock.Mock(return_value=None))
        with (
            mock.patch.object(self.uninstaller, '_remove_containers', calls.containers),
            mock.patch.object(self.uninstaller, '_remove_definitions', calls.definitions),
        ):
            self.plan.docker_root = lambda: None
            self.uninstaller._remove_docker_parts(self.plan, {'apps'}, '/', None, print)
            self.uninstaller._remove_docker_parts(self.plan, {'server'}, '/', None, print)
        self.assertEqual([name for name, _args, _kwargs in calls.mock_calls], ['containers', 'definitions'])


class PickerTests(unittest.TestCase):
    def setUp(self):
        self.connect = load('media_connect_torrentio', 'media-connect.py')
        self.schemas = [
            {'name': 'The Pirate Bay', 'definitionName': 'thepiratebay', 'privacy': 'public', 'protocol': 'torrent'},
            {
                'name': 'Torrentio',
                'definitionName': 'torrentio',
                'privacy': 'public',
                'protocol': 'torrent',
                'language': 'en-US',
                'description': 'from the file',
            },
        ]

    def test_torrentio_is_offered_with_its_one_line_and_ticked(self):
        self.assertEqual(
            self.connect.indexer_note(self.schemas[1]),
            'Finds only the films and shows Sonarr and Radarr search for; it never offers new releases on its own',
        )
        self.assertEqual(self.connect.indexer_note(self.schemas[0]), 'public, torrent')
        # Recommended since 1.2.0 (Jellyfin's P2P Stream finds what it plays through it),
        # so it is ticked with the others.
        names = self.connect.recommended_names()
        self.assertIn('torrentio', names)
        self.assertEqual(self.connect.recommended_among(self.schemas, names), [1, 2])

    def test_after_the_install_enter_takes_the_ticked_ones_and_typing_adds_more(self):
        # 0.50.0's picker comes after the install with the recommended ones ticked: Enter
        # alone adds those (here The Pirate Bay alone), another one only when it is typed
        # (or Prowlarr has it already).
        recommended = self.connect.recommended_among(self.schemas, {'thepiratebay'})
        ticked = self.connect.ticked_ones(self.schemas, recommended, existing=())
        self.assertEqual(ticked, [1])
        typed = iter(['', '1 2'])
        with mock.patch('builtins.print'):
            enter = self.connect.picked_indexers(self.schemas, recommended, ticked, lambda q: next(typed), 3)
            both = self.connect.picked_indexers(self.schemas, recommended, ticked, lambda q: next(typed), 3)
        self.assertEqual([schema['name'] for schema in enter], ['The Pirate Bay'])
        self.assertEqual([schema['name'] for schema in both], ['The Pirate Bay', 'Torrentio'])
        there = [{**schema, 'implementation': 'Cardigann'} for schema in self.schemas]
        added = [{'implementation': 'Cardigann', 'name': 'Torrentio'}]
        self.assertEqual(self.connect.ticked_ones(there, recommended, existing=added), [1, 2])

    def test_the_definition_is_shipped_with_every_release(self):
        recovery = load('recovery_torrentio', 'modules/recovery.py')
        self.assertIn(DEFINITION, recovery.bundle_files(ROOT))


class MediaStepTests(unittest.TestCase):
    def test_prowlarr_is_restarted_only_when_a_definition_was_written(self):
        text = (ROOT / 'modules' / 'media.py').read_text(encoding='utf-8')
        install = text.index("custom_indexers.install(data, uid, gid, context.log) if 'prowlarr' in selected")
        start = text.index('compose_up(base, name, context.log)')
        restart = text.index("if name == 'prowlarr' and new_definitions:")
        self.assertLess(install, start, 'the file is there before Prowlarr first starts')
        self.assertLess(start, restart)
        self.assertIn("run_cmd([*base, 'restart'], timeout=120)", text[restart : restart + 300])


if __name__ == '__main__':
    unittest.main()
