"""The report for a helper from a terminal (sudo bash install.sh --report, help_report.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import datetime
import errno
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import help_report
import installer
from modules import dashboard

NOW = datetime.datetime(2026, 12, 29, 14, 32)
NAME = 'nekoserver-report-2026-12-29-1432'
TEXT = 'NekoServer report\nFormat: neko-diagnostic-v1\n\n== Apps ==\nJellyfin\n  Temperature: 38 °C\n'


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def names(self):
        return sorted(path.name for path in self.folder.iterdir())


class SaveTests(Folder):
    def test_the_file_is_whole_and_only_its_owners(self):
        path = help_report.save(TEXT, self.folder, NOW, (os.getuid(), os.getgid()))
        self.assertEqual(self.names(), [NAME + '.txt'])
        self.assertEqual(path.read_text(), TEXT)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_file_that_is_there_is_never_touched(self):
        (self.folder / (NAME + '.txt')).write_text('mine')
        (self.folder / (NAME + '-2.txt')).symlink_to('/nowhere')
        path = help_report.save(TEXT, self.folder, NOW)
        self.assertEqual(path.name, NAME + '-3.txt')
        self.assertEqual((self.folder / (NAME + '.txt')).read_text(), 'mine')
        self.assertFalse(Path('/nowhere').exists())

    def test_only_a_temporary_file_of_our_own_is_cleared(self):
        ours = self.folder / '.nekoserver-report-aaaa.tmp'
        ours.write_text(TEXT[:40])  # cut off half way
        foreign = self.folder / '.nekoserver-report-bbbb.tmp'
        foreign.write_text('a note of mine\n')
        link = self.folder / '.nekoserver-report-cccc.tmp'
        link.symlink_to(foreign)
        help_report.save(TEXT, self.folder, NOW)
        self.assertEqual(self.names(), [foreign.name, link.name, NAME + '.txt'])

    def test_a_full_drive_leaves_nothing_behind(self):
        full = OSError(errno.ENOSPC, 'No space left on device')
        for fails in ('fsync', 'replace'):
            with self.subTest(fails=fails), mock.patch.object(help_report.os, fails, side_effect=full):
                with self.assertRaises(OSError):
                    help_report.save(TEXT, self.folder, NOW)
                self.assertEqual(self.names(), [])


class ProgramTests(Folder):
    def test_the_newest_installed_program_is_asked_first_then_this_folders(self):
        for version in ('v2.0.0-rc.9', 'v2.0.0', 'v2.0.0-rc.16', 'notes'):
            (self.folder / version).mkdir()
        found = help_report.programs(Path('/release'), self.folder)
        self.assertEqual([path.parent.name for path in found], ['v2.0.0', 'v2.0.0-rc.16', 'v2.0.0-rc.9', 'bin'])

    def test_a_program_that_cannot_make_it_is_passed_over(self):
        old, new, broken = (self.folder / name for name in ('old', 'new', 'broken'))
        for program in (old, new, broken):
            program.write_text('')
        answers = {
            str(old): mock.Mock(returncode=1, stdout=''),
            str(new): mock.Mock(returncode=0, stdout=TEXT),
        }

        def run(command, **_):
            if command[0] == str(broken):
                raise subprocess.TimeoutExpired(command, 60)
            self.assertEqual(command[1:3], ['diagnostic-report', '--config'])
            return answers[command[0]]

        gone = self.folder / 'gone'
        with mock.patch.object(help_report, 'programs', return_value=[gone, broken, old, new]):
            self.assertEqual(help_report.full_report(run), TEXT)
        with mock.patch.object(help_report, 'programs', return_value=[gone, broken, old]):
            self.assertIsNone(help_report.full_report(run))

    def test_it_agrees_with_the_program_and_the_dashboard(self):
        source = (Path(help_report.ROOT) / 'runtime/src/report.rs').read_text()
        self.assertIn(f'const HEADING: &str = "{help_report.HEADING}";', source)
        self.assertEqual(help_report.DASHBOARD_SETTINGS, dashboard.COLLECTOR_SETTINGS)

    def test_install_sh_hands_the_option_on_and_installs_nothing_for_it(self):
        script = (Path(help_report.ROOT) / 'install.sh').read_text()
        options = script[script.index('for arg in "$@"; do') : script.index('if "$apply" && "$readonly_mode"')]
        self.assertNotIn('--report', options)  # no option it does not know sets apply
        self.assertIn('*) ;; # the other arguments go to installer.py as they are', options)
        self.assertTrue(script.rstrip().endswith('exec python3 "$ROOT/installer.py" "$@"'))


class ShortReportTests(Folder):
    def test_it_holds_fixed_fields_and_nothing_private(self):
        state = self.folder / 'state.json'
        state.write_text(
            json.dumps(
                {
                    'docker': {'status': 'success'},
                    'photos': {'status': 'failed', 'reason': 'could not read /home/marigold/Pictures'},
                    'accounts': {'status': 'marigold'},
                    'marigold': {'status': 'failed'},
                    'media': 'marigold',
                }
            )
        )
        release = self.folder / 'os-release'
        release.write_text('NAME=x\nPRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n')
        with (
            mock.patch.object(help_report, 'setup_steps', lambda: STEPS(state)),
            mock.patch.object(help_report, 'linux_name', lambda: LINUX(release)),
        ):
            said = help_report.short_report(NOW)
        self.assertNotIn('marigold', said.lower())
        self.assertTrue(said.startswith(help_report.HEADING + '\n'))
        for line in (
            'Made: 2026-12-29 14:32',
            'Linux: Debian GNU/Linux 12 (bookworm)',
            'Setup step: docker: success',
            'Setup step: photos: failed',
            'Setup step: accounts: unknown',
        ):
            self.assertIn(line + '\n', said)
        release.write_text('PRETTY_NAME="Marigold’s <server>"\n')
        self.assertEqual(LINUX(release), 'unknown')

    def test_no_record_of_setup_is_no_error(self):
        self.assertEqual(STEPS(self.folder / 'none.json'), [])
        self.assertEqual(LINUX(self.folder / 'none'), 'unknown')


STEPS, LINUX = help_report.setup_steps, help_report.linux_name


class CommandTests(Folder):
    def report(self, full=TEXT, root=True, saves=True):
        out, err = io.StringIO(), io.StringIO()
        save = help_report.save if saves else mock.Mock(side_effect=OSError(errno.ENOSPC, 'No space left on device'))
        with (
            mock.patch.object(help_report, 'full_report', return_value=full),
            mock.patch.object(help_report, 'setup_steps', return_value=[]),
            mock.patch.object(help_report.os, 'geteuid', return_value=0 if root else 1000),
            mock.patch.object(help_report.Path, 'cwd', return_value=self.folder),
            mock.patch.object(help_report, 'save', save),
            mock.patch.dict(os.environ, {'SUDO_UID': str(os.getuid()), 'SUDO_GID': str(os.getgid())}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = installer.main(['--report'])
        return code, out.getvalue(), err.getvalue()

    def test_the_text_shown_is_the_text_saved(self):
        code, out, _ = self.report()
        self.assertEqual(code, 0)
        [saved] = self.folder.iterdir()
        self.assertEqual(saved.read_text(), TEXT)
        self.assertIn(TEXT, out)
        self.assertIn('Read it before you send it.', out)
        self.assertIn(f'Saved as {saved}', out)

    def test_without_the_program_a_shorter_one_says_so(self):
        code, out, _ = self.report(full=None)
        self.assertEqual(code, 0)
        self.assertIn(help_report.SHORT, out)

    def test_a_drive_that_is_full_is_said(self):
        code, out, err = self.report(saves=False)
        self.assertEqual(code, 1)
        self.assertIn(TEXT, out)
        self.assertIn('Could not save the report here: No space left on device.', err)

    def test_it_needs_sudo(self):
        code, _, err = self.report(root=False)
        self.assertEqual(code, 1)
        self.assertIn('sudo bash install.sh --report', err)
        self.assertEqual(self.names(), [])


if __name__ == '__main__':
    unittest.main()
