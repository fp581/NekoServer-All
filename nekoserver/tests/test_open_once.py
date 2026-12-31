"""A step's page is opened in the browser once per setup.

guided_setup.checkpoint does not open its page again on every "Not yet", "Retry this
step" or rerun of setup: that would give a new tab of the Tailscale sign-in each time,
and with `tailscale up` run again, a new sign-in link among old ones. Setup keeps
a record of what it launched (in memory, and in a small file beside its state on the apps
drive), launches a new address only, and "Open again" (open, in the terminal) launches it
once more on request. The record holds no address, only its site and a fingerprint: a
sign-in link carries its code in its path. All of it simulated: no browser is started."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup  # noqa: E402
import questions  # noqa: E402
import setup_gui  # noqa: E402
import setup_progress  # noqa: E402

SIGN_IN = 'https://login.tailscale.com/a/c0de5ecret77'
JELLYFIN = 'http://127.0.0.1:8096/'
REAL_LAUNCHED_FILE = guided_setup.launched_file  # the tests below put the record in a folder of their own


class Answers:
    """The person at the terminal: each answer in turn; Ctrl+D once they run out. Each
    question's window page is kept, as the window would show it."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.pages = []

    def __call__(self, text):
        self.pages.append(setup_progress.page_shown())
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


class OpenOnceTests(unittest.TestCase):
    def setUp(self):
        guided_setup._launched.clear()
        self.addCleanup(guided_setup._launched.clear)
        folder = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(folder.cleanup)
        self.record = Path(folder.name) / guided_setup.LAUNCHED_FILE
        self.launched = []
        self.said = []
        for patch in (
            mock.patch.object(guided_setup, 'interactive', return_value=True),
            mock.patch.object(guided_setup, 'show_logins'),
            mock.patch.object(guided_setup, 'launched_file', side_effect=lambda config: self.record),
            mock.patch.object(guided_setup, 'qr_image', return_value='data:image/svg+xml;base64,AAAA'),
            mock.patch.object(
                guided_setup, 'launch', side_effect=lambda ctx, target, kind='url': self.launched.append(target) or True
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def step(self, answers, targets=((('url', SIGN_IN),)), **more):
        person = Answers(answers)
        ctx = SimpleNamespace(config={}, apply=True)
        done = guided_setup.checkpoint(
            ctx,
            'Tailscale: connect this server',
            ['Sign in.'],
            list(targets),
            prompt=person,
            output=self.said.append,
            **more,
        )
        return done, person

    def test_not_yet_three_times_opens_the_page_once(self):
        done, _ = self.step(['no', 'no', 'no', 'yes'])
        self.assertTrue(done)
        self.assertEqual(self.launched, [SIGN_IN])
        self.assertIn('Setup opened this page earlier, so it does not open it again: ' + SIGN_IN, self.said)
        # The terminal says the address and the word that opens it again, with every ask.
        self.assertEqual(self.said.count('Besides yes and no: type open to open the page again.'), 4)
        self.assertEqual(self.said.count('The page for this step: ' + SIGN_IN), 4)

    def test_a_retry_of_the_step_does_not_open_it_again(self):
        """ "Retry this step" runs the step again in the same run: the record in memory holds."""
        self.assertFalse(self.step(['no'])[0])  # left for later (Ctrl+D)
        self.assertTrue(self.step(['yes'])[0])
        self.assertEqual(self.launched, [SIGN_IN])

    def test_a_rerun_of_setup_with_the_record_does_not_open_it_again(self):
        self.step([])  # left for later at once
        self.assertTrue(self.record.exists())
        guided_setup._launched.clear()  # a new run: nothing in memory, the file stays
        self.step(['yes'])
        self.assertEqual(self.launched, [SIGN_IN])

    def test_a_record_of_an_earlier_setup_opens_it_again(self):
        self.step([])
        guided_setup._launched.clear()
        later = guided_setup.seconds_now() + guided_setup.ONE_SETUP + 60
        with mock.patch.object(guided_setup, 'seconds_now', return_value=later):
            self.step([])
        self.assertEqual(self.launched, [SIGN_IN, SIGN_IN])

    def test_a_new_sign_in_link_or_another_page_is_opened(self):
        """Not yet runs `tailscale up` again (prepare): the link it gives now is a new one."""
        links = iter(['https://login.tailscale.com/a/first111', 'https://login.tailscale.com/a/second22'])
        self.step(['no', 'yes'], targets=(), prepare=lambda: [('url', next(links))])
        self.assertEqual(
            self.launched, ['https://login.tailscale.com/a/first111', 'https://login.tailscale.com/a/second22']
        )
        self.launched.clear()
        self.step(['yes'], targets=[('url', JELLYFIN)])  # another app's page
        self.assertEqual(self.launched, [JELLYFIN])

    def test_open_again_opens_it_exactly_once_more(self):
        prepared = []
        done, person = self.step(['open', 'yes'], targets=(), prepare=lambda: prepared.append(1) or [('url', SIGN_IN)])
        self.assertTrue(done)
        self.assertEqual(self.launched, [SIGN_IN, SIGN_IN])
        self.assertEqual(prepared, [1])  # open neither runs the preparation again nor repeats the step
        self.assertEqual(self.said.count("Here is what to do, once more."), 0)

    def test_check_again_runs_the_check_and_opens_nothing(self):
        checks = iter([False, True])
        prepared = []
        done, _ = self.step(
            ['check', 'check'],
            targets=(),
            prepare=lambda: prepared.append(1) or [('url', SIGN_IN)],
            verify=lambda: next(checks),
        )
        self.assertTrue(done)
        self.assertEqual((self.launched, prepared), ([SIGN_IN], [1]))
        self.assertIn(
            'Setup checked this step, and it is not done yet. Look at the step again, then try once more.', self.said
        )
        self.assertIn(
            'Besides yes and no: type open to open the page again, or check to check again without opening anything.',
            self.said,
        )

    def test_nothing_secret_is_written_to_the_record(self):
        link = SIGN_IN + '?token=t0ken5ecret'
        self.step([], targets=[('url', link)])
        written = self.record.read_text()
        for secret in ('c0de5ecret77', 't0ken5ecret', '/a/'):
            self.assertNotIn(secret, written)
        [row] = json.loads(written)['opened']
        self.assertEqual(row['site'], 'https://login.tailscale.com')
        self.assertEqual(row['fingerprint'], guided_setup.fingerprint(link))
        self.assertEqual(oct(self.record.stat().st_mode & 0o777), '0o600')
        # In memory the full address is compared: the same site with another code is new.
        self.assertTrue(guided_setup.launched_before({}, 'url', link, guided_setup.seconds_now()))
        self.assertFalse(guided_setup.launched_before({}, 'url', SIGN_IN + '?token=other', guided_setup.seconds_now()))

    def test_a_step_that_is_done_leaves_the_record(self):
        self.step(['yes'])
        self.assertEqual(json.loads(self.record.read_text())['opened'], [])
        self.assertEqual(guided_setup._launched, {})

    def test_a_record_that_cannot_be_written_or_read_is_harmless(self):
        self.record.parent.chmod(0o500)
        self.addCleanup(self.record.parent.chmod, 0o700)
        self.assertTrue(self.step(['no', 'yes'])[0])
        self.assertEqual(self.launched, [SIGN_IN])  # the record of this run, in memory
        self.assertFalse(self.record.exists())
        self.record.parent.chmod(0o700)
        self.record.write_text('not json')
        self.assertEqual(guided_setup.read_launched(self.record), {})
        self.assertIsNone(REAL_LAUNCHED_FILE({'data_mount': self.record.parent.as_posix()}))  # not a mount

    def test_the_window_page_has_the_steps_the_link_and_both_buttons(self):
        _, person = self.step(
            ['yes'],
            ask='tailscale_connected',
            verify=lambda: True,
            window={'steps': ['One.', 'Two.'], 'why': 'Because.'},
        )
        [page] = person.pages
        self.assertEqual(page['form'], 'ask')
        handoff = page['handoff']
        self.assertEqual((handoff['steps'], handoff['why']), (['One.', 'Two.'], 'Because.'))
        self.assertEqual(handoff['links'], [{'url': SIGN_IN, 'qr': 'data:image/svg+xml;base64,AAAA'}])
        self.assertEqual((handoff['open'], handoff['check']), (True, True))
        # Without the step's own words there is no QR code, and no Check again without a check.
        _, person = self.step(['yes'], targets=[('url', JELLYFIN)])
        self.assertEqual(person.pages[0]['form'], guided_setup.CONFIRM_STEP)
        self.assertEqual(person.pages[0]['handoff']['links'], [{'url': JELLYFIN}])
        self.assertFalse(person.pages[0]['handoff']['check'])

    def test_the_window_buttons_answer_as_the_terminal_words(self):
        """The window's Open again and Check again send "open" and "check", which the question takes."""
        self.assertEqual(questions.yes_no('tailscale_connected', lambda text: 'open', print, others=('open',)), 'open')
        said = []
        typed = iter(['maybe', 'no'])
        self.assertFalse(guided_setup.yes_no('Done?', lambda text: next(typed), said.append, others=('open',)))
        self.assertEqual(said, ['Please type yes, no or open.'])


class SignInPageLoginTests(unittest.TestCase):
    """The app sign-in check's page says "Show login" gives the login, so it has that button."""

    def test_the_question_page_offers_its_steps_login(self):
        window = setup_gui.Window.__new__(setup_gui.Window)
        window.config = {}
        page = {'form': 'ask', 'handoff': {'logins': [{'id': 'jellyfin', 'title': 'Jellyfin', 'username': 'neko'}]}}
        entry = {'username': 'neko', 'password': 'pw-' + os.urandom(6).hex()}
        with (
            mock.patch.object(setup_progress, 'pending_question', return_value={'page': page}),
            mock.patch.object(window, '_saved', return_value={}),
            mock.patch.object(window, '_finish_offers', return_value=([], [])),
            mock.patch('account_store.get', return_value=entry),
        ):
            code, body, _ = window.login('jellyfin')
            self.assertEqual((code, json.loads(body)['password']), (200, entry['password']))
            self.assertEqual(window.login('immich')[0], 403)  # only the login the page names

    def test_the_sign_in_step_puts_its_saved_login_on_the_question_page(self):
        rows = [{'id': 'jellyfin', 'title': 'Jellyfin', 'username': 'neko'}]
        with mock.patch.object(guided_setup, 'saved_logins', return_value=rows):
            shown = guided_setup.handoff({}, [('url', JELLYFIN)], None, ['jellyfin'], None)
        self.assertEqual(shown['logins'], rows)
        self.assertNotIn('password', json.dumps(shown))
        self.assertIn('"Show login" on this page', questions.words('app_signed_in', app='Jellyfin')['hint'])


class WindowHandoffTests(unittest.TestCase):
    """setup.js in Node against a stand-in page (skipped without Node)."""

    def page(self, page, **changes):
        import shutil
        import subprocess

        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        state = {
            'version': 'x',
            'phase': 'running',
            'extras': [],
            'steps': [],
            'current': None,
            'done': 0,
            'total': 1,
            'finish': [],
            'complete': False,
            'question': {'seq': 9, 'text': 'Done?', 'secret': False, 'kind': 'yesno', 'context': [], 'page': page},
            **changes,
        }
        result = subprocess.run(
            [node, str(ROOT / 'tests' / 'setup_window_harness.mjs'), json.dumps([state]), ''],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)

    HANDOFF = {
        'links': [{'url': SIGN_IN, 'qr': 'data:image/svg+xml;base64,AAAA'}],
        'open': True,
        'check': True,
        'logins': [],
        'steps': ['Sign in.', 'Press Connect.'],
        'why': 'So your phone reaches the server.',
    }

    def asked(self, **more):
        page = {'form': 'ask', 'fields': {'answer': ''}, 'asking': 'answer', 'leave': True}
        page.update(questions.window('tailscale_connected'), handoff=self.HANDOFF)
        return self.page(page, **more)

    def test_the_page_says_everything_and_links_the_address(self):
        seen = self.asked()
        self.assertFalse(seen['handoff']['hidden'])
        tags = [part[0] for part in seen['handoff']['parts']]
        self.assertEqual(tags, ['p', 'ol', 'div', 'div'])
        # The address as text to copy, never a link made from setup's answer.
        self.assertEqual(seen['handoff']['parts'][2][2:], ['', SIGN_IN])
        self.assertIn('Open page again | Check again', seen['handoff']['parts'][3][1])

    def test_open_again_and_check_again_send_their_words(self):
        seen = self.asked(handoff='open')
        self.assertEqual(seen['posts'], [['api/answer', {'seq': 9, 'text': 'open'}]])
        self.assertEqual(seen['note'], 'Opening the page again…')
        seen = self.asked(handoff='check')
        self.assertEqual(seen['posts'], [['api/answer', {'seq': 9, 'text': 'check'}]])

    def test_a_question_without_a_page_to_open_has_no_such_part(self):
        seen = self.page({'form': 'confirm_step', 'fields': {'answer': ''}, 'asking': 'answer'})
        self.assertTrue(seen['handoff']['hidden'])


if __name__ == '__main__':
    unittest.main()
