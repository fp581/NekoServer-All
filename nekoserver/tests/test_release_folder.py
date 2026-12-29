"""install.sh looks for a newer NekoServer release than its folder holds, and offers to
get it (release_folder.py), so a folder never brought up to date still finds the update."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import release_folder
from neko_common import VERSION, release_rank


def release(tag, prerelease=False, draft=False):
    return {'tag_name': tag, 'prerelease': prerelease, 'draft': draft}


def bumped(by=1):
    major, minor, patch = release_rank(VERSION)[:3]
    return f'v{major}.{minor + by}.0'


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener(listed):
    def open_(request, timeout):
        assert request.full_url == release_folder.RELEASES
        if isinstance(listed, Exception):
            raise listed
        return Answer(json.dumps(listed).encode())

    return open_


class ChannelTests(unittest.TestCase):
    """The channel chosen on the dashboard ("Join the beta") wins over my-config.json."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.data = self.root / 'ssd'

    def settings(self, channel):
        saved = {'data_mount': str(self.data), 'maintenance': {'nekoserver_channel': channel}}
        (self.root / 'my-config.json').write_text(json.dumps(saved))

    def test_the_settings_decide_until_the_dashboard_chose(self):
        self.settings('beta')
        self.assertEqual(release_folder.channel(self.root), 'beta')
        self.settings('stable')
        self.assertEqual(release_folder.channel(self.root), 'stable')

    def test_joining_the_beta_on_the_dashboard_is_not_undone_by_the_folder(self):
        self.settings('stable')
        chosen = self.data / release_folder.CHOSEN_CHANNEL
        chosen.parent.mkdir(parents=True)
        chosen.write_text(json.dumps({'format': 'neko-release-channel-v1', 'channel': 'beta'}))
        self.assertEqual(release_folder.channel(self.root), 'beta')
        chosen.write_text(json.dumps({'channel': 'stable'}))
        self.settings('beta')
        self.assertEqual(release_folder.channel(self.root), 'stable')

    def test_a_1_2_4_server_on_the_beta_is_offered_the_numbered_beta(self):
        listed = [release('v2.0.0-beta.2', prerelease=True), release('v1.2.4')]
        self.assertEqual(release_folder.newest(listed, 'beta', '1.2.4'), 'v2.0.0-beta.2')
        self.assertIsNone(release_folder.newest(listed, 'stable', '1.2.4'))


class NewestTests(unittest.TestCase):
    def test_the_stable_channel_gets_the_newest_stable_release(self):
        listed = [release('v1.1.0'), release('v1.2.0'), release('v1.3.0-beta', prerelease=True)]
        self.assertEqual(release_folder.newest(listed, 'stable', '1.1.0'), 'v1.2.0')
        self.assertEqual(release_folder.newest(listed, 'beta', '1.1.0'), 'v1.3.0-beta')

    def test_nothing_newer_drafts_and_odd_tags_are_no_release(self):
        listed = [release('v1.1.0'), release('v9.0.0', draft=True), release('V9.1.0'), 'junk']
        self.assertIsNone(release_folder.newest(listed, 'stable', '1.1.0'))
        self.assertIsNone(release_folder.newest({'message': 'rate limited'}, 'stable', '1.1.0'))

    def test_the_stable_of_the_same_numbers_beats_its_beta(self):
        listed = [release('v1.2.0-beta', prerelease=True), release('v1.2.0')]
        self.assertEqual(release_folder.newest(listed, 'beta', '1.1.0'), 'v1.2.0')

    def test_a_release_marked_pre_release_is_not_stable(self):
        self.assertIsNone(release_folder.newest([release('v1.2.0', prerelease=True)], 'stable', '1.1.0'))


class CheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # As a clone is: .git at the top of NekoServer-All, beside the nekoserver folder.
        self.root = Path(tmp.name) / 'nekoserver'
        self.root.mkdir()
        (self.root.parent / '.git').mkdir()
        self.asked, self.ran = [], []

    def check(self, listed, answer='', pulled_to=None, code=0):
        def run(command, **kwargs):
            self.ran.append(command)
            if pulled_to:
                (self.root / 'neko_common.py').write_text(f"VERSION = '{pulled_to}'\n")
            return subprocess.CompletedProcess(command, code, '', 'fatal: unable to access the remote')

        def ask(prompt):
            self.asked.append(prompt)
            if answer is None:
                raise EOFError
            return answer

        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            result = release_folder.check(self.root, ask, opener(listed), run)
        return result, out.getvalue()

    def test_a_newer_release_is_checked_out_and_setup_starts_again(self):
        """Fetched and checked out, as the advice says: git pull fails for good in a folder
        that the advice left on an earlier release."""
        tag = bumped()
        result, said = self.check([release(tag)], pulled_to=tag[1:])
        self.assertEqual(result, release_folder.UPDATED)
        self.assertIn(f'NekoServer {tag} is out; this folder holds {VERSION}', said)
        self.assertEqual(
            [command[-4:] for command in self.ran],
            [[str(self.root), 'fetch', '--tags', '--quiet'], [str(self.root), 'checkout', '--quiet', tag]],
        )

    def test_no_means_setup_goes_on_with_this_folder(self):
        result, said = self.check([release(bumped())], answer='n')
        self.assertEqual((result, self.ran), (0, []))
        self.assertIn(f'goes on with {VERSION}', said)
        result, _ = self.check([release(bumped())], answer=None)  # Ctrl+D
        self.assertEqual((result, self.ran), (0, []))

    def test_a_release_put_back_on_this_server_is_said_and_taken_only_on_a_yes(self):
        tag = bumped()
        data = self.root.parent / 'ssd'
        (data / 'reports/jobs').mkdir(parents=True)
        (self.root / 'my-config.json').write_text(json.dumps({'data_mount': str(data)}))
        report = {'tag': tag, 'status': 'partial', 'missing': ['Nothing was lost: the check did not pass']}
        (data / 'reports/jobs/upgrade.json').write_text(json.dumps(report))
        result, said = self.check([release(tag)])  # Enter
        self.assertEqual((result, self.ran), (0, []))
        self.assertIn(
            f'{tag} was tried on this server and did not pass, so the server went back to its release. What it said: Nothing was lost',
            said,
        )
        self.assertIn('[y/N]', self.asked[-1])
        result, _ = self.check([release(tag)], answer='y', pulled_to=tag[1:])
        self.assertEqual(result, release_folder.UPDATED)
        # A try that changed nothing (refused before it began) was not put back.
        (data / 'reports/jobs/upgrade.json').write_text(json.dumps({**report, 'nothing_changed': True}))
        result, said = self.check([release(tag)], pulled_to=tag[1:])
        self.assertEqual(result, release_folder.UPDATED)
        self.assertNotIn('put back', said)

    def test_a_question_left_unanswered_stops_setup_after_the_hour(self):
        # install.sh holds setup's lock while this is asked; the wizard would wait another hour.
        started = time.monotonic()
        with (
            mock.patch.multiple(release_folder.setup_progress, FINISH_WAIT=1, unanswered=False),
            mock.patch('sys.stdout', io.StringIO()),
        ):
            result = release_folder.check(self.root, lambda _: time.sleep(5), opener([release(bumped())]), None)
        self.assertEqual(result, release_folder.UNANSWERED)
        self.assertLess(time.monotonic() - started, 2.5)

    def test_a_fetch_that_fails_is_said_and_setup_goes_on(self):
        tag = bumped()
        result, said = self.check([release(tag)], code=1)
        self.assertEqual((result, len(self.ran)), (0, 1))
        self.assertIn('fatal: unable to access', said)
        self.assertIn(f'git fetch --tags && git checkout {tag}', said)
        self.assertIn(release_folder.PAGE, said)

    def test_a_folder_without_git_is_told_where_to_download(self):
        (self.root.parent / '.git').rmdir()
        result, said = self.check([release(bumped())])
        self.assertEqual((result, self.asked), (0, []))
        self.assertIn('update it on the dashboard', said)
        self.assertIn(f'{release_folder.PAGE}/tag/{bumped()} and run  bash nekoserver-install.sh', said)

    def test_the_copy_kept_on_the_ssd_is_never_offered_a_newer_release(self):
        (self.root / 'release-manifest.json').write_text('{}')
        result, said = self.check([release(bumped())])
        self.assertEqual((result, self.asked, said), (0, [], ''))

    def test_up_to_date_asks_nothing_and_says_nothing(self):
        result, said = self.check([release(f'v{VERSION}')])
        self.assertEqual((result, self.asked, said), (0, [], ''))

    def test_no_internet_never_stops_setup(self):
        result, said = self.check(OSError('no route'))
        self.assertEqual((result, self.asked), (0, []))
        self.assertIn('GitHub did not answer. Check the internet connection.', said)
        self.assertIn('Setup goes on with the NekoServer in this folder', said)

    def test_githubs_request_limit_is_said_as_that_and_never_as_no_internet(self):
        ends = time.mktime((2026, 12, 27, 14, 5, 0, 0, 0, -1))
        for code, headers, words in (
            (403, {'x-ratelimit-remaining': '0', 'x-ratelimit-reset': str(int(ends))}, 'takes requests again at 14:05'),
            (429, {}, 'only so many requests an hour'),
            (403, {}, 'an error (HTTP 403)'),
            (502, {}, 'an error (HTTP 502)'),
        ):
            with self.subTest(code=code, headers=headers):
                answer = urllib.error.HTTPError(release_folder.RELEASES, code, 'no', headers, io.BytesIO())
                result, said = self.check(answer)
                self.assertEqual((result, self.asked), (0, []))
                self.assertIn(words, said)
                self.assertNotIn('internet connection.', said.replace('one internet connection, and', ''))
                self.assertIn('Setup goes on with the NekoServer in this folder', said)

    def test_a_beta_server_is_offered_betas(self):
        (self.root / 'my-config.json').write_text(json.dumps({'maintenance': {'nekoserver_channel': 'beta'}}))
        tag = bumped() + '-beta'
        result, said = self.check([release(tag, prerelease=True)], answer='n')
        self.assertIn(tag, said)


class InstallScriptTests(unittest.TestCase):
    def test_install_sh_asks_at_a_terminal_only_and_starts_again_after_an_update(self):
        script = (ROOT / 'install.sh').read_text()
        self.assertIn('python3 "$ROOT/release_folder.py"', script)
        self.assertIn('[[ -t 0 && -z "${NEKOSERVER_KEEP_SYSTEM:-}${NEKOSERVER_RELEASE_CHECKED:-}" ]]', script)
        self.assertIn('NEKOSERVER_RELEASE_CHECKED=1 exec bash "$ROOT/install.sh" "$@"', script)
        self.assertEqual(release_folder.UPDATED, 10)
        # Nobody answered: setup stops there.
        self.assertIn('if ((code == 11)); then\n      exit 0', script)
        self.assertEqual(release_folder.UNANSWERED, 11)

    def test_setup_never_puts_an_older_release_over_a_newer_one(self):
        units, root = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / 'nekoserver'
        root.mkdir()
        newer = bumped()
        for name in ('nekoserver-dashboard.service', 'nekoserver-backup.timer'):
            (units / name).write_text(f'ExecStart=/srv/installer/releases/{newer}/run\n')
        with mock.patch('sys.stderr', new_callable=io.StringIO) as said:
            self.assertEqual(release_folder.server_newer(root, units), 1)
        self.assertIn(f'already runs NekoServer {newer[1:]}', said.getvalue())
        # Unpacked by the install file: that release's own install file, not git.
        self.assertIn(f'{release_folder.PAGE}/tag/{newer}, then run  bash nekoserver-install.sh', said.getvalue())
        self.assertNotIn('git', said.getvalue().replace(release_folder.PAGE, ''))
        (root.parent / '.git').mkdir()
        self.addCleanup((root.parent / '.git').rmdir)
        with mock.patch('sys.stderr', new_callable=io.StringIO) as said:
            release_folder.server_newer(root, units)
        self.assertIn(f'git checkout {newer}', said.getvalue())
        # The copy kept on the SSD finishes a way back on purpose.
        (root / release_folder.BUNDLE_MANIFEST).write_text('{}')
        self.assertEqual(release_folder.server_newer(root, units), 0)
        # A server on this release or an older one is set up as usual.
        for name in ('nekoserver-dashboard.service', 'nekoserver-backup.timer'):
            (units / name).write_text(f'ExecStart=/srv/installer/releases/v{VERSION}/run\n')
        self.assertEqual(release_folder.server_newer(Path(tempfile.mkdtemp()), units), 0)
        script = (ROOT / 'install.sh').read_text()
        # Only with a Python that can run it: an older one means no NekoServer runs yet.
        self.assertIn(
            "python_new_enough &&\n    ! python3 \"$ROOT/release_folder.py\" server-newer; then\n    exit 1", script
        )

    def test_the_same_list_as_the_dashboard(self):
        rust = (ROOT / 'runtime/src/updates.rs').read_text()
        self.assertIn(release_folder.RELEASES, rust)


if __name__ == '__main__':
    unittest.main()
