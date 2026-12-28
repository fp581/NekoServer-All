"""A failed step's kind travels as an id beside its words (known_fixes.KnownFailure), so
the fix, the bug-report advice and "cannot work before the time named" never depend on
how the reason is worded. A step that failed before an upgrade keeps only its words in
setup's saved state: those are still read, by the frozen words of the release that wrote
them (known_fixes.id_from_words)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import failure_card  # noqa: E402
import gateway_tools  # noqa: E402
import installer  # noqa: E402
import known_fixes  # noqa: E402
from modules import gateway_lan, gateway_tailnet, onboarding, storage  # noqa: E402

REWORDED = 'Something else entirely, said in other words. And a second sentence.'
OWN_CODE_OLD = (
    "Setup stopped on an unexpected problem in its own code (KeyError 'data_ssd' in modules/storage.py, line 3). "
    'Run setup again: it starts this step over. If it stops here again, send the setup log with a bug report.'
)
RATE_LIMIT_OLD = (
    'Tailscale has not got the HTTPS certificate for neko.tail1234.ts.net yet, so the app addresses on the phone '
    "do not open. Let's Encrypt gives a machine name at most 5 certificates a week; it allows the next one after "
    '2026-11-12 08:15:00 UTC. Run  sudo bash install.sh  again later; it checks again.'
)


def lines(card):
    return dict(card['lines'])


def failed(step, exc):
    """The state tried_step records for a step whose run raised `exc`."""
    states = {}
    module = SimpleNamespace(run=mock.Mock(side_effect=exc))
    with tempfile.TemporaryDirectory() as folder:
        log = mock.Mock(path=Path(folder) / 'install.log')
        installer.tried_step(step, {step: {'object': module}}, None, states, Path(folder) / 'state.json', log, False)
    return states[step]


class RecordedIdTests(unittest.TestCase):
    def test_a_known_failure_keeps_its_id_in_the_saved_state(self):
        record = failed('storage', known_fixes.KnownFailure(REWORDED, 'drive_missing'))
        self.assertEqual(record['reason'], REWORDED)
        self.assertEqual(record['reason_id'], 'drive_missing')
        self.assertEqual(json.loads(json.dumps(record)), record)

    def test_the_fix_comes_from_the_id_whatever_the_words(self):
        """The key test: reworded words, the same fix and the same advice."""
        for reason_id in ('drive_missing', 'docker_down', 'download_timeout', 'no_internet'):
            with self.subTest(reason_id):
                record = failed('docker', known_fixes.KnownFailure(REWORDED, reason_id))
                card = failure_card.card('docker', record, {'docker': record}, str)
                self.assertEqual(card['fix']['id'], reason_id)
                first = 'Do what usually fixes it first' in lines(card)['Is it safe to try again']
                self.assertEqual(first, reason_id in failure_card.FIRST)
                self.assertIn(card['fix']['title'], lines(card)['What you can do'])
                self.assertEqual(known_fixes.fix_of(record)['id'], reason_id)

    def test_a_slip_in_setups_own_code_asks_for_a_bug_report_whatever_the_words(self):
        record = failed('docker', KeyError('data_ssd'))
        self.assertEqual(record['reason_id'], known_fixes.OWN_CODE)
        reworded = {**record, 'reason': REWORDED}
        said = lines(failure_card.card('docker', reworded, {'docker': reworded}, str))
        self.assertIn('send the setup log with a bug report', said['What you can do'])

    def test_lets_encrypts_limit_is_not_called_safe_to_retry_now_whatever_the_words(self):
        record = {'status': 'failed', 'reason': REWORDED, 'reason_id': known_fixes.RATE_LIMITED}
        card = failure_card.card('gateway_tailnet', record, {'gateway_tailnet': record}, str)
        self.assertIn("can't work before the time named", lines(card)['Is it safe to try again'])
        self.assertEqual(card['fix']['id'], 'tailscale_certificate')

    def test_a_download_that_ran_too_long_is_a_download_timeout(self):
        for argv in (
            ['docker', '--host', 'unix:///var/run/docker.sock', 'compose', 'pull', '--quiet'],
            ['docker', 'compose', 'up', '-d', '--pull', 'missing'],
            ['/usr/bin/apt-get', '-o', 'DPkg::Lock::Timeout=600', 'update'],
            ['dnf', 'install', '-y', 'samba'],
            ['zypper', '--non-interactive', 'install', 'samba'],
            ['pacman', '-S', '--needed', '--noconfirm', 'samba'],
        ):
            with self.subTest(argv):
                record = failed('docker', subprocess.TimeoutExpired(argv, 1800))
                self.assertEqual(record['reason_id'], 'download_timeout')

    def test_any_other_command_that_ran_too_long_gets_the_advice_for_a_slow_server(self):
        for argv in (
            ['systemctl', 'enable', '--now', 'nekoserver-dashboard.service'],
            ['docker', 'compose', 'up', '-d'],
            ['apt-get', '-s', 'install', 'samba'],  # only tried out: nothing is downloaded
            ['pacman', '-Q', 'samba'],
            'update-grub',
        ):
            with self.subTest(argv):
                record = failed('dashboard', subprocess.TimeoutExpired(argv, 60))
                self.assertEqual(record['reason_id'], 'server_slow')
                steps = ' '.join(known_fixes.fix_of(record)['steps'])
                self.assertIn('short of memory', steps)
                self.assertNotIn('download', steps)

    def test_an_unknown_id_on_file_is_not_trusted(self):
        record = {'status': 'failed', 'reason': 'Docker is not running', 'reason_id': 'rm -rf'}
        self.assertEqual(known_fixes.recorded_id(record), 'docker_down')
        self.assertIsNone(known_fixes.recorded_id({'reason': 'the wobbler wobbled', 'reason_id': ['x']}))

    def test_the_dashboard_and_the_retry_question_get_the_fix_by_id(self):
        record = {'status': 'failed', 'reason': REWORDED, 'reason_id': 'disk_full'}
        asked = mock.Mock(return_value='no')
        installer.retry_now('docker', REWORDED, 0, print, interactive=True, asked=asked, reason_id='disk_full')
        self.assertEqual(asked.call_args.args[0][0]['fix']['id'], 'disk_full')
        self.assertEqual(known_fixes.fix_of(record)['id'], 'disk_full')


class RaisedWithIdTests(unittest.TestCase):
    """Each place NekoServer raises a failure it knows a fix for names that fix."""

    def assertId(self, raised, reason_id):
        self.assertEqual(known_fixes.reason_id_of(raised), reason_id)

    def test_a_drive_that_is_not_connected(self):
        with mock.patch.object(storage.Path, 'exists', return_value=False):
            with self.assertRaises(RuntimeError) as stopped:
                storage.validate_device('1a2b-3c4d', 'ext4')
        self.assertId(stopped.exception, 'drive_missing')

    def silent_app(self):
        """Immich's NotReady when it resets the connection, as setup saw it on a slow server."""
        opener = mock.Mock()
        opener.open.side_effect = ConnectionResetError(104, 'Connection reset by peer')
        with mock.patch.object(gateway_tools, 'unverified_containers', return_value=[]):
            return gateway_tools.app_trouble({}, 'immich', opener)

    def assertSaysToWaitForImmich(self, record):
        self.assertIn('Immich does not answer on this server', record['reason'])
        self.assertIn('http://127.0.0.1:2283: [Errno 104] Connection reset by peer', record['reason'])
        self.assertNotIn('step above', record['reason'])
        self.assertEqual(record['reason_id'], 'app_silent')
        steps = ' '.join(known_fixes.fix_of(record)['steps'])
        self.assertIn('Wait until it opens', steps)
        self.assertIn('an alert about that app', steps)
        self.assertNotIn('download', steps)

    def test_an_app_that_does_not_answer_yet_is_no_download_that_was_cut_off(self):
        no_account = gateway_tools.NotReady('Jellyfin has no account yet.', itself=False, waits=False)
        only = {'immich': self.silent_app()}
        for left in (only, {'jellyfin': no_account, **only}):
            with self.subTest(list(left)):
                config = {'gateway': {'services': list(left), 'confirmed_services': list(left)}}
                with (
                    mock.patch.object(gateway_tools, 'selected', return_value=list(left)),
                    mock.patch.object(gateway_tools.host, 'snap_docker', return_value=False),
                    mock.patch.object(gateway_tools, 'app_trouble', lambda config, app, opener: left[app]),
                    self.assertRaises(RuntimeError) as stopped,
                ):
                    gateway_tools.readiness(config, sleep=lambda _: None, clock=mock.Mock(side_effect=[0, 999]))
                self.assertSaysToWaitForImmich(failed('gateway_lan', stopped.exception))

    def test_both_address_steps_say_it_once_the_other_apps_have_their_addresses(self):
        with mock.patch.object(gateway_tools, 'selected', return_value=['jellyfin']):
            report = gateway_tools.left_out({'immich': self.silent_app()}, set(), {}, {'portal': 'https://x/'})
        ctx = SimpleNamespace(config={'gateway': {'lan_ip': '192.168.1.5'}}, apply=True, log=lambda line: None)
        for step in (gateway_lan, gateway_tailnet):
            with (
                self.subTest(step.__name__),
                mock.patch.multiple(
                    gateway_tools,
                    no_apps=mock.Mock(return_value=False),
                    selected=mock.Mock(),
                    configure=mock.Mock(return_value=True),
                    choose_lan_ports=mock.Mock(),
                    apply_lan=mock.Mock(return_value=dict(report)),
                ),
                mock.patch.object(gateway_lan, 'follow_moves'),
                mock.patch.multiple(
                    gateway_tailnet,
                    confirmed_links=mock.Mock(),
                    keep_confirmed=mock.Mock(),
                    secure_addresses=mock.Mock(return_value=dict(report)),
                ),
                self.assertRaises(RuntimeError) as stopped,
            ):
                step.run(ctx)
            record = failed('gateway_lan', stopped.exception)
            self.assertSaysToWaitForImmich(record)
            self.assertIn('The addresses of your other apps are ready.', record['reason'])

    def test_docker_that_is_down(self):
        down = mock.Mock(return_value=SimpleNamespace(returncode=1, stdout='', stderr='Cannot connect'))
        with self.assertRaises(RuntimeError) as stopped:
            onboarding.docker_running(down)
        self.assertId(stopped.exception, 'docker_down')

    def certificate_problem(self, log):
        now = dt.datetime(2026, 11, 10, tzinfo=dt.timezone.utc)
        with (
            mock.patch.object(gateway_tools, 'tailscale_address', return_value='100.64.0.1'),
            mock.patch.object(gateway_tools, 'tailscale_status', return_value={}),
            mock.patch.object(gateway_tools, 'tailscale_log', return_value=log),
        ):
            return gateway_tools.https_problem(
                {'dashboard': 'https://neko.tail1234.ts.net:8442'}, wait=0, probe=lambda *_: False, now=now
            )

    def test_a_certificate_still_to_come_and_lets_encrypts_limit(self):
        self.assertId(self.certificate_problem(''), 'tailscale_certificate')
        limited = (
            'cert("neko.tail1234.ts.net"): getCertPEM: 429 urn:ietf:params:acme:error:rateLimited: too many '
            'certificates (5) already issued for this exact set of domains in the last 168 hours: '
            'neko.tail1234.ts.net, retry after 2026-11-12 08:15:00 UTC'
        )
        self.assertId(self.certificate_problem(limited), known_fixes.RATE_LIMITED)

    def test_a_needs_setup_result_keeps_its_id(self):
        said = known_fixes.KnownReason(REWORDED, 'tailscale_certificate')
        record = installer.outcome({'status': 'needs_setup', 'reason': said}, 'success')
        self.assertEqual(record['reason_id'], 'tailscale_certificate')
        self.assertEqual(json.loads(json.dumps(record))['reason'], REWORDED)


class OldRecordTests(unittest.TestCase):
    """Records an earlier release wrote: their words alone, read as before."""

    def card(self, reason):
        record = {'status': 'failed', 'reason': reason}
        return failure_card.card('docker', record, {'docker': record}, str)

    def test_own_code_words_ask_for_a_bug_report(self):
        self.assertIn('send the setup log with a bug report', lines(self.card(OWN_CODE_OLD))['What you can do'])
        self.assertEqual(known_fixes.id_from_words(OWN_CODE_OLD), known_fixes.OWN_CODE)

    def test_the_weekly_limit_words_say_not_before_the_time(self):
        card = self.card(RATE_LIMIT_OLD)
        self.assertIn("can't work before the time named", lines(card)['Is it safe to try again'])
        self.assertEqual(card['fix']['id'], 'tailscale_certificate')

    def test_own_reasons_of_earlier_releases_still_find_their_fix(self):
        for reason, wanted in (
            ('The drive with ID 1a2b is not connected. Plug it in', 'drive_missing'),
            ('Docker is not running', 'docker_down'),
            ('Installing samba did not finish within 15 minutes', 'download_timeout'),
            ('docker compose pull did not finish within 1800 seconds', 'download_timeout'),
            (
                'systemctl enable --now nekoserver-dashboard.service did not finish within 60 seconds',
                'server_slow',
            ),
            ("Could not reach download.docker.com (Docker's site) (timed out).", 'no_internet'),
        ):
            with self.subTest(reason):
                self.assertEqual(self.card(reason)['fix']['id'], wanted)


class ShortTests(unittest.TestCase):
    """The "What failed" line: the producer's own first sentence when it gave one."""

    def test_a_given_first_sentence_is_used_as_it_is(self):
        record = failed(
            'docker', known_fixes.KnownFailure('Docker stopped. Start it.', 'docker_down', 'Docker stopped')
        )
        self.assertEqual(record['short'], 'Docker stopped')
        record['short'] = 'It stopped, for example. See above'
        said = lines(failure_card.card('docker', record, {'docker': record}, str))
        self.assertEqual(said['What failed'], "Couldn't finish docker: It stopped, for example. See above.")

    def test_the_visible_line_is_as_before(self):
        record = failed('docker', KeyError('data_ssd'))
        before = failure_card.short(record['reason'])
        said = lines(failure_card.card('docker', record, {'docker': record}, str))
        self.assertEqual(said['What failed'], f"Couldn't finish docker: {before}.")
        down = mock.Mock(return_value=SimpleNamespace(returncode=1, stdout='', stderr=''))
        with self.assertRaises(RuntimeError) as stopped:
            onboarding.docker_running(down)
        self.assertEqual(stopped.exception.short, failure_card.short(str(stopped.exception)))


if __name__ == '__main__':
    unittest.main()
