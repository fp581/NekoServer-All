"""Family Nest needs restic 0.17.0 or newer (its restores leave SELinux labels alone with
--exclude-xattr). A distribution's older restic (Debian 12 has 0.14.0) would let setup say
"ready" while the dashboard refuses every slot, so setup installs restic's official release
instead, checked against its checksum."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import bz2
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import host  # noqa: E402
from modules import family_nest  # noqa: E402
from test_host import FakePacman  # noqa: E402

PROGRAM = b'#!/bin/sh\necho restic 0.18.1 compiled with go1.25 on linux/amd64\n'
PACKED = bz2.compress(PROGRAM)


def says(versions):
    """A `run` where each program path answers `restic version` with versions[path]."""

    def run(argv, **_):
        return SimpleNamespace(stdout=versions.get(argv[0], ''))

    return run


class ResticTests(unittest.TestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.kept = folder / 'nest' / 'restic'
        self.release = {
            'version': '0.18.1',
            'url': 'https://example.invalid/restic.bz2',
            'sha256': hashlib.sha256(PACKED).hexdigest(),
            'path': str(self.kept),
        }
        self.fetched = []

    def fetch(self, url):
        self.fetched.append(url)
        return PACKED

    def program(self, versions):
        return family_nest.restic_program(
            lambda _line: None, run=says(versions), fetch=self.fetch, release=self.release, system='/usr/bin/restic'
        )

    def test_an_add_on_arch_leaves_a_missing_restic_to_the_download(self):
        """An add from the dashboard installs no new package on Arch, so the step refused there and
        the person had to install restic first, while setup can download it."""
        dashboard_add = mock.patch.dict(os.environ, {'NEKOSERVER_KEEP_SYSTEM': '1'})
        without, with_it = (host.Arch(FakePacman(installed=there)) for there in ({'openssl'}, {'openssl', 'restic'}))
        # The test's computer need not have pacman: here it counts as there.
        pacman_there = mock.patch.object(host.shutil, 'which', return_value='/usr/bin/pacman')
        with dashboard_add, pacman_there:
            self.assertEqual(family_nest.packages(without), ['openssl'])
            self.assertEqual(family_nest.packages(with_it), ['restic', 'openssl'])
            without.install(family_nest.packages(without))  # refuses nothing: nothing new is asked for
        # In a terminal, setup installs the system's own.
        with mock.patch.dict(os.environ):
            os.environ.pop('NEKOSERVER_KEEP_SYSTEM', None)
            self.assertEqual(family_nest.packages(without), ['restic', 'openssl'])

    def test_a_new_enough_system_restic_is_used_and_nothing_is_downloaded(self):
        # Fedora 45's restic 0.19.1.
        chosen = self.program({'/usr/bin/restic': 'restic 0.19.1 compiled with go1.25'})
        self.assertEqual(chosen, '/usr/bin/restic')
        self.assertEqual(self.fetched, [])

    def test_debian_12s_restic_is_replaced_by_the_checked_release(self):
        installed = {'/usr/bin/restic': 'restic 0.14.0 compiled with go1.19'}

        def run(argv, **_):
            if argv[0] == str(self.kept) and self.kept.exists():
                return SimpleNamespace(stdout='restic 0.18.1 compiled with go1.25')
            return SimpleNamespace(stdout=installed.get(argv[0], ''))

        chosen = family_nest.restic_program(
            lambda _line: None, run=run, fetch=self.fetch, release=self.release, system='/usr/bin/restic'
        )
        self.assertEqual(chosen, str(self.kept))
        self.assertEqual(self.kept.read_bytes(), PROGRAM)
        self.assertEqual(self.kept.stat().st_mode & 0o777, 0o755)
        self.assertEqual(len(self.fetched), 1)
        # The next setup finds it kept and downloads nothing again.
        again = family_nest.restic_program(
            lambda _line: None, run=run, fetch=self.fetch, release=self.release, system='/usr/bin/restic'
        )
        self.assertEqual(again, str(self.kept))
        self.assertEqual(len(self.fetched), 1)

    def test_a_download_that_is_not_the_published_one_is_never_used(self):
        self.release['sha256'] = '0' * 64
        with self.assertRaisesRegex(RuntimeError, 'checksum differs'):
            self.program({'/usr/bin/restic': 'restic 0.14.0 compiled with go1.19'})
        self.assertFalse(self.kept.exists())

    def test_the_release_named_in_shared_json_is_the_one_ci_tests_with(self):
        workflow = (ROOT.parent / '.github/workflows/ci.yml').read_text()
        self.assertIn(f"--branch v{family_nest.RELEASE['version']} https://github.com/restic/restic", workflow)
        self.assertIn(f"v{family_nest.RELEASE['version']}/", family_nest.RELEASE['url'])


if __name__ == '__main__':
    unittest.main()
