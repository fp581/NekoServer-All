"""The install file (release/nekoserver-install.sh) and the script that makes it
(release/build_installer.py): run for real against a made-up release, with a stand-in for
every program that would reach the internet or ask for administrator rights."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from test_integration import RELEASES

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'release')]

import build_installer  # noqa: E402
import native_runtime  # noqa: E402

RELEASE = '9.8.7'
UBUNTU = 'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\n'
SETUP = '#!/usr/bin/env bash\necho "SETUP $PWD" >> "$LOG"\n'
# The real programs the install file uses; every other one is a stand-in or is not there.
REAL_TOOLS = 'bash tar gzip sha256sum mktemp rm mv mkdir chmod cut sort uniq tr grep readlink cp'.split()
STAND_INS = {
    'uname': 'echo "${MACHINE:-x86_64}"',
    # Root once the stand-in for sudo started it.
    'id': 'if [ "$1" = -un ]; then echo amy; else echo "${ACCOUNT:-1000}"; fi',
    'sudo': 'echo "SUDO $*" >> "$LOG"\nACCOUNT=0 exec "$@"',
    # What curl is asked for comes from $SERVED; without it there is no internet.
    'curl': (
        'echo "CURL $*" >> "$LOG"\n'
        'while [ "$1" != --output ]; do shift; done\n'
        '[ -n "$SERVED" ] || { echo "curl: (6) Could not resolve host: github.com" >&2; exit 6; }\n'
        'cp "$SERVED" "$2"'
    ),
}
WGET = (
    'echo "WGET $*" >> "$LOG"\n'
    'for word; do case "$word" in --output-document=*) cp "$SERVED" "${word#*=}" ;; *) ;; esac; done'
)


def git(repository, *words):
    subprocess.run(
        ['git', '-C', str(repository), '-c', 'user.name=t', '-c', 'user.email=t@example.org', *words],
        check=True,
        capture_output=True,
    )


def made_up_release(folder):
    """A small repository that says it is RELEASE, with the real install file's template."""
    for name, text in {
        '.gitattributes': 'nekoserver/release export-ignore\n',
        'nekoserver/neko_common.py': f"VERSION = '{RELEASE}'\n",
        'nekoserver/install.sh': SETUP,
        'nekoserver/release/nekoserver-install.sh': (ROOT / 'release/nekoserver-install.sh').read_text(),
    }.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(folder, 'init', '--quiet')
    git(folder, 'add', '.')
    git(folder, '-c', 'commit.gpgsign=false', 'commit', '--quiet', '-m', 'A release')
    return folder


class Folder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.repository = made_up_release(Path(folder.name) / 'repository')
        cls.built = Path(folder.name) / 'built'
        cls.runtime = Path(folder.name) / 'nekoserver-runtime'
        cls.runtime.write_bytes(b'the program')
        build_installer.build('v' + RELEASE, cls.runtime, cls.built, cls.repository)
        cls.archive = cls.built / f'nekoserver-{RELEASE}.tar.gz'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class BuildTests(Folder):
    def test_the_same_commit_gives_the_same_bytes(self):
        build_installer.build('v' + RELEASE, self.runtime, self.root, self.repository)
        for path in self.built.iterdir():
            self.assertEqual((self.root / path.name).read_bytes(), path.read_bytes(), path.name)
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_the_install_file_holds_the_release_and_the_archives_checksum(self):
        text = (self.built / 'nekoserver-install.sh').read_text()
        self.assertIn(f"readonly RELEASE='{RELEASE}'\n", text)
        checksum = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.assertIn(f"readonly ARCHIVE_SHA256='{checksum}'\n", text)
        self.assertNotRegex(text, r'@[A-Z0-9_]+@')

    def test_the_checksum_file_is_the_install_files(self):
        own = hashlib.sha256((self.built / 'nekoserver-install.sh').read_bytes()).hexdigest()
        said = (self.built / 'nekoserver-install.sh.sha256').read_text()
        self.assertEqual(said, f'{own}  nekoserver-install.sh\n')

    def test_the_archive_holds_the_release_and_no_developer_files(self):
        with tarfile.open(self.archive) as bundle:
            names = bundle.getnames()
            self.assertFalse([m.name for m in bundle.getmembers() if m.mode & 0o022])
        self.assertIn(f'NekoServer-{RELEASE}/nekoserver/install.sh', names)
        self.assertFalse([name for name in names if '/release/' in name])

    def test_the_archive_pins_the_background_program_where_setup_looks(self):
        with tarfile.open(self.archive) as bundle:
            bundle.extractall(self.root, filter='data')
        root = self.root / f'NekoServer-{RELEASE}/nekoserver/runtime'
        self.assertEqual(native_runtime.pinned_checksum(root), hashlib.sha256(b'the program').hexdigest())
        self.assertEqual(build_installer.RUNTIME, native_runtime.RELEASE_BINARY)

    def test_a_tag_of_another_release_is_refused(self):
        with self.assertRaisesRegex(SystemExit, 'the tag is v9.8.8, but the files say they are 9.8.7'):
            build_installer.build('v9.8.8', self.runtime, self.root, self.repository)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_what_is_not_committed_is_left_out(self):
        changed = self.root / 'repository'
        shutil.copytree(self.repository, changed)
        (changed / 'nekoserver/install.sh').write_text('changed\n')
        build_installer.build('v' + RELEASE, self.runtime, self.root / 'out', changed)
        self.assertEqual((self.root / 'out' / self.archive.name).read_bytes(), self.archive.read_bytes())


class InstallFileTests(Folder):
    def setUp(self):
        super().setUp()
        self.log = self.root / 'log'
        self.log.touch()
        self.opt = self.root / 'opt/nekoserver'
        self.services = self.root / 'services'
        self.temporary = self.root / 'tmp'
        for folder in ('bin', 'services', 'tmp'):
            (self.root / folder).mkdir()
        for name in REAL_TOOLS:
            (self.root / 'bin' / name).symlink_to(shutil.which(name))
        for name, body in STAND_INS.items():
            self.stand_in(name, body)
        self.use(UBUNTU)
        self.file = self.root / 'nekoserver-install.sh'
        self.file.write_text(self.moved((self.built / self.file.name).read_text()))

    def stand_in(self, name, body):
        path = self.root / 'bin' / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def use(self, os_release):
        (self.root / 'os-release').write_text(os_release)

    def moved(self, text):
        """The install file with this test's own folders in place of the system's."""
        for old, new in (
            ('FOLDER="/opt/nekoserver/', f'FOLDER="{self.opt}/'),
            ('OS_RELEASE=/etc/os-release', f'OS_RELEASE={self.root}/os-release'),
            ('SERVICES=/etc/systemd/system', f'SERVICES={self.services}'),
        ):
            self.assertIn(old, text)
            text = text.replace(old, new)
        return text

    def runs_release(self, *releases):
        for number, release in enumerate(releases):
            unit = f'ExecStart=/srv/nekoserver/installer/runtime/v{release}/nekoserver-runtime a\n' * 2
            (self.services / f'nekoserver-{number}.service').write_text(unit)

    def run_file(self, *words, served=None, typed='', **env):
        served = self.archive if served is None else served
        result = subprocess.run(
            [str(self.root / 'bin/bash'), *(words or (str(self.file),))],
            input=typed,
            capture_output=True,
            text=True,
            timeout=60,
            cwd=self.root,
            env={
                'PATH': str(self.root / 'bin'),
                'LOG': str(self.log),
                'SERVED': str(served),
                'TMPDIR': str(self.temporary),
                **env,
            },
        )
        return result, self.log.read_text()

    def refused(self, words, result):
        """It stopped with these words, setup did not start, and nothing was left behind."""
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(words, result.stderr)
        self.assertNotIn('SETUP', self.log.read_text())
        self.assertFalse(self.opt.exists())
        self.assertEqual(list(self.temporary.iterdir()), [])

    def test_the_right_file_is_unpacked_and_its_setup_started(self):
        result, log = self.run_file()
        self.assertEqual(result.returncode, 0, result.stderr)
        folder = self.opt / RELEASE / 'nekoserver'
        self.assertEqual(
            [line.split()[0] for line in log.splitlines()],
            ['SUDO', 'CURL', 'SETUP'],
        )
        self.assertTrue(log.endswith(f'SETUP {folder}\n'), log)
        self.assertIn(
            f'https://github.com/fp581/NekoServer-All/releases/download/v{RELEASE}/nekoserver-{RELEASE}.tar.gz\n', log
        )
        self.assertIn(f'sudo bash {folder}/install.sh', result.stdout)
        # Anyone may look at the files; only their owner (root) may change them.
        self.assertEqual((self.opt / RELEASE).stat().st_mode & 0o777, 0o755)
        self.assertEqual([path.name for path in self.opt.iterdir()], [RELEASE])
        self.assertEqual(list(self.temporary.iterdir()), [])

    def test_wget_is_used_when_there_is_no_curl(self):
        (self.root / 'bin/curl').unlink()
        self.stand_in('wget', WGET)
        result, log = self.run_file()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('WGET', log)
        self.assertIn('SETUP', log)

    def test_another_checksum_is_refused(self):
        other = self.root / 'other.tar.gz'
        other.write_bytes(self.archive.read_bytes() + b'x')
        self.refused('is not the file that belongs to NekoServer 9.8.7', self.run_file(served=other)[0])

    def test_a_download_that_was_cut_off_is_refused(self):
        short = self.root / 'short.tar.gz'
        short.write_bytes(self.archive.read_bytes()[:-100])
        self.refused('It may have been cut off or altered on the way', self.run_file(served=short)[0])

    def test_without_the_internet_it_says_so(self):
        result, _ = self.run_file(SERVED='')
        self.refused('Check the internet connection, then try again.', result)
        self.assertIn('Could not resolve host', result.stderr)

    def test_a_computer_nekoserver_does_not_support_is_refused_before_the_password(self):
        self.refused('This one is aarch64.', self.run_file(MACHINE='aarch64')[0])
        for os_release, words in (
            ('ID=alpine\nPRETTY_NAME="Alpine Linux"\n', 'NekoServer does not support Alpine Linux.'),
            ('ID=ubuntu\nVERSION_ID="22.04"\nPRETTY_NAME="Ubuntu 22.04"\n', 'Ubuntu 22.04 is too old'),
        ):
            with self.subTest(words):
                self.use(os_release)
                self.refused(words, self.run_file()[0])
        (self.root / 'os-release').unlink()
        self.refused('does not say which Linux it has', self.run_file()[0])
        self.assertEqual(self.log.read_text(), '')

    def test_it_accepts_the_systems_setup_accepts(self):
        for family, os_release in RELEASES:
            with self.subTest(os_release.splitlines()[0]):
                self.use(os_release)
                self.assertEqual(self.run_file()[0].returncode, 1 if family is None else 0)

    def test_the_oldest_versions_are_setups(self):
        setup = (ROOT / 'install.sh').read_text()
        text = self.file.read_text()
        for linux, said in (
            ('debian', r'needs Debian (\d+) or newer'),
            ('ubuntu', r'or Ubuntu (\d+)\.04 or newer'),
            ('fedora', r'needs Fedora (\d+) or newer'),
            ('rhel | rocky | almalinux | centos', r'needs version (\d+) or newer'),
            ('opensuse-leap', r'needs openSUSE Leap (\d+) or newer'),
        ):
            with self.subTest(linux):
                self.assertIn(f'    {linux}) echo {re.search(said, setup)[1]} ;;\n', text)

    def test_a_server_that_runs_another_release_is_left_alone(self):
        # Most services name 9.8.6; the ones that finish a monthly update may name a newer one.
        self.runs_release('9.8.6', '9.8.6', RELEASE)
        result, log = self.run_file()
        self.refused(f'This server already runs NekoServer 9.8.6, and this file installs {RELEASE}.', result)
        self.assertIn('/releases/tag/v9.8.6', result.stderr)
        self.assertEqual(log, '')

    def test_a_server_that_runs_this_release_gets_its_own_setup(self):
        self.runs_release(RELEASE, RELEASE, '9.9.0')
        result, log = self.run_file()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('SETUP', log)

    def test_a_second_run_starts_the_same_setup_without_a_download(self):
        self.run_file()
        settings = self.opt / RELEASE / 'nekoserver/my-config.json'
        settings.write_text('{}')
        self.log.write_text('')
        result, log = self.run_file(SERVED='')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('CURL', log)
        self.assertIn('SETUP', log)
        self.assertEqual(settings.read_text(), '{}')

    def test_a_missing_program_is_named(self):
        (self.root / 'bin/sudo').unlink()
        result, _ = self.run_file()
        self.refused('this computer has no sudo', result)
        self.assertIn(f'SUDO_USER=amy bash {self.file}', result.stderr)
        (self.root / 'bin/curl').unlink()
        self.refused('This needs curl or wget', self.run_file()[0])
        (self.root / 'bin/tar').unlink()
        self.refused('This needs the program tar', self.run_file()[0])

    def test_it_runs_only_as_a_saved_file_and_without_options(self):
        text = self.file.read_text()
        self.refused('Save this file first', self.run_file('-s', typed=text)[0])
        self.refused('This file takes no options', self.run_file(str(self.file), '--help')[0])

    def test_an_install_file_that_was_cut_off_does_nothing(self):
        lines = self.file.read_text().splitlines(keepends=True)
        cut = self.root / 'cut.sh'
        for end in range(len(lines)):
            cut.write_text(''.join(lines[:end]))
            _, log = self.run_file(str(cut))
            self.assertEqual(log, '', f'cut off after line {end}')
            self.assertFalse(self.opt.exists())


class WorkflowTests(unittest.TestCase):
    """.github/workflows/release-files.yml adds files to a draft release; it never makes,
    publishes or changes one, and the job that may write runs nothing of the repository's."""

    def setUp(self):
        self.text = (ROOT.parent / '.github/workflows/release-files.yml').read_text()
        self.start, self.runtime, self.installer, self.attach = re.split(
            r'\n  (?:runtime|installer|attach):\n', self.text
        )

    def test_it_only_adds_files(self):
        self.assertEqual(set(re.findall(r'gh release (\w+)', self.text)), {'view', 'upload'})
        self.assertNotIn('gh api', self.text)
        self.assertNotIn('--clobber', self.text)

    def test_only_the_job_without_the_repository_may_write(self):
        for job in (self.start, self.runtime, self.installer):
            self.assertNotIn(': write', job)
        self.assertNotIn('actions/checkout', self.attach)
        self.assertNotIn('python', self.attach)

    def test_the_program_is_built_before_the_archive_that_pins_it(self):
        self.assertIn('needs: runtime\n', self.installer)
        self.assertIn('needs: [runtime, installer]\n', self.attach)
        # The very bytes that job built, not what lies on the release page.
        self.assertIn('actions/download-artifact', self.installer)
        self.assertNotIn('gh release', self.installer)

    def test_only_a_person_starts_it(self):
        # A published release takes no more files, and a draft fires no event.
        triggers = self.start.split('\non:\n')[1].split('\npermissions:')[0]
        self.assertEqual(re.findall(r'(?m)^  (\w+):', triggers), ['workflow_dispatch'])

    FILES = ('runtime/program', 'runtime/program.build.json', 'installer/nekoserver-install.sh')

    def guard(self, answer):
        """The step before the signing, run for real with `answer` as gh's (a shell script)."""
        name = '      - name: Check that the release is a draft without these files\n        run: |\n'
        before, after = self.attach.split(name)
        self.assertNotIn('actions/attest@', before)
        script = re.match(r'(?:          .*\n)+', after)[0]
        with tempfile.TemporaryDirectory() as folder:
            for file in self.FILES:
                path = Path(folder, file)
                path.parent.mkdir(exist_ok=True)
                path.touch()
            gh = Path(folder, 'gh')
            gh.write_text('#!/bin/sh\n' + answer)
            gh.chmod(0o755)
            return subprocess.run(
                ['bash', '-e', '-c', script],
                cwd=folder,
                capture_output=True,
                text=True,
                env={'PATH': f'{folder}:{os.environ["PATH"]}', 'TAG': 'v9.8.7', 'REPO': 'someone/else'},
            )

    @staticmethod
    def release(draft, *names):
        listed = ' '.join(names)
        return f'case "$*" in *isDraft*) echo {draft} ;; *) printf "%s\\n" {listed} ;; esac\n'

    def test_a_draft_without_the_files_gets_them(self):
        for names in ((), ('notes.txt', 'nekoserver-install.sh.old')):
            result = self.guard(self.release('true', *names))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('gh release upload "$TAG" runtime/* installer/* --repo "$REPO"', self.attach)

    def test_a_published_release_stops_it(self):
        result = self.guard(self.release('false'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('::error::v9.8.7 is published already', result.stdout)

    def test_a_draft_that_has_one_of_the_files_stops_it(self):
        for file in self.FILES:
            name = file.split('/')[1]
            result = self.guard(self.release('true', 'notes.txt', name))
            self.assertEqual(result.returncode, 1)
            self.assertIn(f'::error::The draft v9.8.7 already has {name}.', result.stdout)

    def test_no_release_stops_it(self):
        result = self.guard('echo "release not found" >&2\nexit 1\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('release not found', result.stderr)


if __name__ == '__main__':
    unittest.main()
