"""Setup says at its start how well this Linux is supported, from the same table
SUPPORT.md shows (linux-support.json), so the two cannot drift apart."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import linux_support  # noqa: E402
import setup_gui  # noqa: E402
import wizard  # noqa: E402

DEBIAN_12 = {'ID': 'debian', 'VERSION_ID': '12', 'PRETTY_NAME': 'Debian GNU/Linux 12 (bookworm)'}
DEBIAN_13 = {'ID': 'debian', 'VERSION_ID': '13', 'PRETTY_NAME': 'Debian GNU/Linux 13 (trixie)'}
UBUNTU_24 = {'ID': 'ubuntu', 'ID_LIKE': 'debian', 'VERSION_ID': '24.04', 'PRETTY_NAME': 'Ubuntu 24.04.3 LTS'}
MINT = {'ID': 'linuxmint', 'ID_LIKE': 'ubuntu debian', 'VERSION_ID': '22', 'PRETTY_NAME': 'Linux Mint 22'}
FEDORA = {'ID': 'fedora', 'VERSION_ID': '45', 'PRETTY_NAME': 'Fedora Linux 45 (Server Edition)'}
CACHYOS = {'ID': 'cachyos', 'ID_LIKE': 'arch', 'PRETTY_NAME': 'CachyOS'}
ROCKY = {'ID': 'rocky', 'ID_LIKE': 'rhel centos fedora', 'VERSION_ID': '10.0', 'PRETTY_NAME': 'Rocky Linux 10.0'}
TUMBLEWEED = {'ID': 'opensuse-tumbleweed', 'ID_LIKE': 'opensuse suse', 'PRETTY_NAME': 'openSUSE Tumbleweed'}
UNKNOWN = {'ID': 'nobara', 'ID_LIKE': 'fedora', 'PRETTY_NAME': 'Nobara Linux 42'}


def support_rows():
    """(system, level) of each row of SUPPORT.md's Linux table, as written there."""
    text = (ROOT / 'SUPPORT.md').read_text(encoding='utf-8')
    section = text.split('\n## Linux\n', 1)[1].split('\n## ', 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if not line.startswith('|') or cells[0] == 'System' or set(cells[0]) <= set('-'):
            continue
        rows.append((cells[0], cells[1].strip('*')))
    return rows


class TableTests(unittest.TestCase):
    def test_support_md_and_the_table_setup_reads_say_the_same(self):
        table = json.loads((ROOT / 'linux-support.json').read_text(encoding='utf-8'))
        self.assertEqual(support_rows(), [(row['system'], row['level']) for row in table['linux']])

    def test_every_level_setup_can_name_has_its_meaning(self):
        table = json.loads((ROOT / 'linux-support.json').read_text(encoding='utf-8'))
        for row in table['linux']:
            if row.get('ids') or row.get('like'):
                self.assertIn(row['level'], table['meaning'])


class SaidTests(unittest.TestCase):
    def test_a_tested_linux_is_called_tested(self):
        for release in (DEBIAN_12, UBUNTU_24, FEDORA):
            said = linux_support.said(release)
            self.assertIn(release['PRETTY_NAME'], said)
            self.assertIn('How well NekoServer supports it: Tested, ', said)
            self.assertNotIn('experimental', said)

    def test_an_experimental_linux_is_called_experimental_with_what_to_do(self):
        # A newer release than the tested one, a derivative, the other families.
        for release in (DEBIAN_13, MINT, CACHYOS, ROCKY, TUMBLEWEED):
            said = linux_support.said(release)
            self.assertIn(
                'This server runs ' + release['PRETTY_NAME'] + '. How well NekoServer supports it: Experimental', said
            )
            self.assertIn('keep a backup elsewhere and test restoring from it', said)

    def test_a_linux_not_in_the_table_is_never_called_tested(self):
        said = linux_support.said(UNKNOWN)
        self.assertIn('Nobara Linux 42', said)
        self.assertIn('not in the list', said)
        self.assertNotIn('How well NekoServer supports it: Tested, ', said)
        self.assertIn('keep a backup elsewhere and test restoring from it', said)
        # A system that does not even say its name.
        self.assertTrue(linux_support.said({}).startswith('This server runs a Linux'))

    def test_one_line_in_plain_sentences(self):
        for release in (DEBIAN_12, TUMBLEWEED, UNKNOWN, {}):
            said = linux_support.said(release)
            self.assertNotIn('\n', said)
            self.assertTrue(said[0].isupper() and said.endswith('.'))
            self.assertIn('SUPPORT.md', said)


class StartTests(unittest.TestCase):
    """The line is said at the start: in the terminal's welcome and on the window's first page."""

    def test_the_terminal_welcome_says_it(self):
        with mock.patch.object(linux_support.host, 'os_release', return_value=TUMBLEWEED):
            for config in ({}, {'storage': {'media_hdd': {'uuid': 'x'}}}):
                lines = wizard.welcome(config)
                self.assertIn(linux_support.said(TUMBLEWEED), lines)

    def test_the_window_first_page_says_it(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / 'my-config.json'
            config = {'profiles': {'full': ['system']}}
            settings.write_text(json.dumps(config))
            with (
                mock.patch.object(linux_support.host, 'os_release', return_value=TUMBLEWEED),
                mock.patch.object(
                    setup_gui, 'family_packages', return_value={'names': lambda name: [name], 'vulkan': []}
                ),
            ):
                window = setup_gui.Window(settings, config, wizard.STEPS, ['system'])
                try:
                    self.assertEqual(window.state()['linux'], linux_support.said(TUMBLEWEED))
                finally:
                    window.stop()
        page = (ROOT / 'setup-gui' / 'setup.js').read_text(encoding='utf-8')
        self.assertTrue(re.search(r"\$\('linux'\)\.textContent = state\.linux", page))


if __name__ == '__main__':
    unittest.main()
