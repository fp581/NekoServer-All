"""The weekly look for new major versions (.github/app_majors.py): one issue for each, and
nothing NekoServer installs left out of its list."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GITHUB = ROOT.parent / '.github'
spec = importlib.util.spec_from_file_location('app_majors', GITHUB / 'app_majors.py')
app_majors = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app_majors)

APP = {'name': 'Jellyfin', 'repo': 'jellyfin/jellyfin', 'major': 12}
DATABASE = {'name': 'PostgreSQL', 'repo': 'postgres/postgres', 'tags': 'REL_', 'major': 17}


class FakeGitHub:
    """What gh answers: the newest tag of each repository, and the issues open now."""

    def __init__(self, latest, tags=(), issues=()):
        self.latest, self.tags, self.issues = latest, tags, list(issues)

    def __call__(self, *args):
        if args[:2] == ('issue', 'create'):
            self.issues.append(args[args.index('--title') + 1])
        elif args[:2] == ('issue', 'list'):
            return json.dumps([{'title': issue} for issue in self.issues])
        elif args[0] == 'api' and '/matching-refs/' in args[1]:
            return json.dumps([{'ref': 'refs/tags/' + tag} for tag in self.tags])
        elif args[0] == 'api':
            repo = args[1].removeprefix('repos/').removesuffix('/releases/latest')
            if repo not in self.latest:
                raise subprocess.CalledProcessError(1, 'gh')
            return json.dumps({'tag_name': self.latest[repo]})
        return ''


def look(github, *parts):
    return app_majors.look(parts, github, log=lambda line: None)


class NewMajorTests(unittest.TestCase):
    def test_a_new_major_opens_one_issue_however_often_it_looks(self):
        github = FakeGitHub({APP['repo']: 'v13.0'})
        self.assertEqual((look(github, APP), look(github, APP)), ([], []))
        self.assertEqual(github.issues, ['New major version: Jellyfin 13 (NekoServer supports 12)'])

    def test_a_fix_or_an_older_major_opens_none(self):
        for tag in ('v12.4.1', 'v11.0.9'):
            with self.subTest(tag=tag):
                github = FakeGitHub({APP['repo']: tag})
                self.assertEqual((look(github, APP), github.issues), ([], []))

    def test_a_maker_without_releases_is_read_from_its_tags_and_test_versions_are_left_out(self):
        self.assertEqual(app_majors.newest_major(DATABASE, FakeGitHub({}, ['REL_17_9', 'REL_18_2', 'REL_19_RC2'])), 18)

    def test_each_makers_way_of_writing_a_version_is_read(self):
        for tag, major in (('release-5.3.2', 5), ('4.0.20.3014', 4), ('0.71.0.0', 0)):
            self.assertEqual(app_majors.newest_major(APP, FakeGitHub({APP['repo']: tag})), major)

    def test_one_that_cannot_be_looked_up_is_named_and_the_others_still_are(self):
        away, odd = {**APP, 'name': 'Away', 'repo': 'a/way'}, {**APP, 'name': 'Odd', 'repo': 'o/dd'}
        github = FakeGitHub({APP['repo']: 'v13.0', 'o/dd': 'nightly'})
        self.assertEqual(look(github, away, odd, APP), ['Away', 'Odd'])
        self.assertEqual(len(github.issues), 1)


class ListTests(unittest.TestCase):
    """The list against what NekoServer installs."""

    def setUp(self):
        self.parts = {part['name']: part for part in app_majors.parts()}
        self.images = {image: part for part in self.parts.values() for image in part['images']}

    def installed(self):
        """Every image NekoServer's own Compose files and Nextcloud's name, with its tag."""
        files = [*(ROOT / 'compose').glob('*.yaml'), ROOT / 'modules/nextcloud.py']
        named = re.compile(r"""^\s*'?image'?: *'?([a-z0-9./-]+):([A-Za-z0-9._-]+)""", re.M)
        found = [image for path in files for image in named.findall(path.read_text())]
        self.assertGreater(len(found), 15)
        return found

    def test_every_image_nekoserver_installs_is_on_the_list(self):
        self.assertEqual({image for image, _ in self.installed()} - set(self.images), set())

    def test_every_monitored_app_and_jellyfin_plugin_is_on_the_list(self):
        shared = json.loads(app_majors.SHARED.read_text())
        self.assertLessEqual({app['name'] for app in shared['apps']}, set(self.parts))
        repos = {part['repo'].lower() for part in self.parts.values()}
        for plugin in ('p2p_stream.py', 'streamyfin_plugin.py', 'jellyfin_requests.py'):
            text = (ROOT / plugin).read_text().lower()
            self.assertTrue(any(repo in text for repo in repos), plugin)

    def test_a_major_pinned_in_a_compose_file_is_the_one_on_the_list(self):
        pinned = {image: re.match(r'v?(\d+)', tag) for image, tag in self.installed()}
        checked = {image: int(tag[1]) for image, tag in pinned.items() if tag}
        self.assertLessEqual({'postgres', 'redis', 'qmcgaw/gluetun'}, set(checked))
        for image, major in checked.items():
            self.assertEqual(self.images[image]['major'], major, image)

    def test_immichs_major_is_the_one_the_runtime_supports(self):
        shared = json.loads(app_majors.SHARED.read_text())
        self.assertEqual(self.parts['Immich']['major'], shared['immich_major']['supported'])


if __name__ == '__main__':
    unittest.main()
