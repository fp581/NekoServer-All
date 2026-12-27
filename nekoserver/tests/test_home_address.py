"""The server's address on the home network changes (a new router, another address after
a restart, a move to another home) and NekoServer moves to it by itself, without anyone
running setup in a terminal."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import home_address  # noqa: E402
from modules import gateway_lan  # noqa: E402

SAVED = {'data_mount': '/srv/x', 'gateway': {'lan_ip': '192.168.1.35', 'lan_cidr': '192.168.1.0/24'}}


class MoveTests(unittest.TestCase):
    """When the address really changed is the runtime's look (runtime/src/home_address.rs,
    tested there); this is the setup run it starts, and the exit code it reads."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = {**SAVED, 'data_mount': tmp.name}
        self.said, self.setups, self.fails = [], [], False

    def move(self, lock=None):
        def setup(config, settings, log, out=print):
            self.setups.append((settings, Path(log).name))
            if self.fails:
                raise RuntimeError('setup ended with a failed step')

        with mock.patch('neko_common.read_settings', return_value=self.config):
            return home_address.move(
                'kept.json', '192.168.31.11', self.said.append, setup, lock or (lambda out, work: work())
            )

    def test_setup_runs_again_from_the_settings_kept_with_the_release(self):
        self.assertEqual(self.move(), 0)
        self.assertEqual(self.setups, [('kept.json', home_address.LOG_NAME)])
        self.assertIn('are at 192.168.31.11 now', self.said[-1])

    def test_setup_that_does_not_finish_is_said_with_its_log(self):
        self.fails = True
        self.assertEqual(self.move(), 1)
        self.assertIn('setup did not finish (setup ended with a failed step)', self.said[-1])
        self.assertIn(home_address.LOG_NAME, self.said[-1])

    def steps(self, **statuses):
        state = Path(self.config['data_mount']) / 'installer/state/state.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({name: {'status': status} for name, status in statuses.items()}))

    def test_addresses_that_did_not_follow_are_tried_again_though_the_step_had_failed_before(self):
        # Setup's own verdict leaves out a step that had failed before it ran.
        self.steps(gateway_lan='failed', samba='success')
        self.assertEqual(self.move(), 1)
        self.assertIn('the home addresses or the shared folders are not set up yet', self.said[-1])
        self.assertIn('tried again later', self.said[-1])

    def test_a_gateway_still_at_the_old_address_is_not_done(self):
        """Whatever setup said (a step waiting for a login, say): the gateway's own settings tell."""
        import gateway_tools

        folder = Path(self.config['data_mount'])
        listen = {'apps': {'http': {'servers': {'portal': {'listen': ['192.168.1.35:8442']}}}}}
        (folder / 'lan.json').write_text(json.dumps(listen))
        (folder / 'on').symlink_to('/nowhere')
        self.steps(gateway_lan='needs_setup', samba='success')
        with (
            mock.patch.object(gateway_tools, 'LAN_CONFIG', folder / 'lan.json'),
            mock.patch.object(home_address, 'GATEWAY_ON', folder / 'on'),
        ):
            self.assertEqual(home_address.served(), '192.168.1.35')
            self.assertEqual(self.move(), 1)
            (folder / 'lan.json').write_text(json.dumps(listen).replace('192.168.1.35', '192.168.31.11'))
            self.assertEqual(self.move(), 0)
            (folder / 'on').unlink()
            self.assertIsNone(home_address.served())
        rust = (ROOT / 'runtime/src/home_address.rs').read_text()
        self.assertIn(f'"{home_address.GATEWAY_ON}"', rust)
        self.assertIn(f'"{gateway_tools.LAN_CONFIG}"', rust)

    def test_nothing_runs_when_a_setup_since_then_finished_the_move(self):
        self.config['gateway'] = {'lan_ip': '192.168.31.11', 'lan_cidr': '192.168.31.0/24'}
        self.steps(gateway_lan='success', samba='success')
        self.assertEqual((self.move(), self.setups), (0, []))
        self.steps(gateway_lan='failed', samba='success')
        self.assertEqual((self.move(), len(self.setups)), (1, 1))

    def test_an_upgrade_or_a_drive_move_at_work_is_waited_out(self):
        self.assertEqual(self.move(lock=lambda out, work: home_address.BUSY), home_address.BUSY)
        self.assertIn('looked at again afterwards', self.said[-1])
        self.assertEqual(self.setups, [])

    def test_the_runtime_reads_the_same_exit_codes(self):
        source = (ROOT / 'runtime/src/home_address.rs').read_text()
        self.assertIn(f'const BUSY: i32 = {home_address.BUSY};', source)
        self.assertIn('.args(["move", "--to", new, "--config"])', source)
        self.assertIn('folder.join("home_address.py")', source)


class SetupTests(unittest.TestCase):
    def test_setup_runs_with_the_systems_umask_and_waits_for_a_backup(self):
        """The job's unit keeps its own files private (UMask=0077); setup makes folders the
        apps use, so it must not run with that (as a drive change from the dashboard)."""
        import os

        import storage_jobs
        import upgrade

        seen, said = {}, []

        def setup(run, bundle, settings, account, log, failing, subject):
            seen['umask'], seen['subject'] = os.umask(0o077), subject
            os.umask(seen['umask'])
            # upgrade.run_setup's launch tells setup to wait for the backups' lock.
            seen['setup'] = run
            return None

        before = os.umask(0o077)
        try:
            with (
                mock.patch.object(upgrade, 'kept_release', return_value=Path('/srv/x/r')),
                mock.patch.object(upgrade, 'owner', return_value='ana'),
                mock.patch.object(upgrade, 'setup_problem', setup),
                mock.patch.object(storage_jobs, 'system_umask', return_value=0o022),
            ):
                home_address.setup_again({'data_mount': '/srv/x'}, 'kept.json', 'log', out=said.append)
                self.assertEqual(os.umask(0o077), 0o077)  # the job's own again afterwards
        finally:
            os.umask(before)
        self.assertEqual(seen, {'umask': 0o022, 'setup': upgrade.run_setup, 'subject': 'setup'})
        self.assertIn('Some apps may restart briefly', said[0])

    def test_a_step_failing_before_the_run_does_not_fail_it(self):
        """A step that already failed (an image that cannot be downloaded) failing again is
        not the drive change's doing: setup passes, or a drive move stays stuck for good."""
        import installer
        import migrate
        import upgrade

        def setup(project, settings, account, log_file):
            lines = ('START storage', 'FAILED shows: the image could not be pulled', 'Finished: 1 of 2 steps done')
            with Path(log_file).open('a') as log:
                log.writelines(f'[t] {line}\n' for line in lines)
            return installer.STEP_FAILED

        states = {'storage': {'status': 'success'}, 'shows': {'status': 'failed'}}
        with (
            mock.patch.object(upgrade, 'kept_release', return_value=Path('/srv/x/r')),
            mock.patch.object(upgrade, 'owner', return_value='ana'),
            mock.patch.object(upgrade, 'run_setup', setup),
            mock.patch.object(upgrade, 'step_records', return_value=states),
            tempfile.TemporaryDirectory() as tmp,
        ):
            migrate.setup_again({'data_mount': tmp}, 'kept.json', Path(tmp) / 'log', out=lambda line: None)
            # A Drives page job counts it: its refused_place reads the failed steps. The words name
            # it "setup", where an upgrade's name the release's ("its setup").
            with self.assertRaisesRegex(RuntimeError, '^setup ended with a failed step \\(FAILED shows'):
                migrate.setup_again({'data_mount': tmp}, 'kept.json', Path(tmp) / 'log', lambda line: None, strict=True)
            states['shows'] = {'status': 'success'}
            with self.assertRaisesRegex(RuntimeError, 'FAILED shows'):
                migrate.setup_again({'data_mount': tmp}, 'kept.json', Path(tmp) / 'log', out=lambda line: None)


class UnitTests(unittest.TestCase):
    def test_the_job_runs_the_gateways_runtime_with_the_settings_kept_with_the_release(self):
        units = gateway_lan.move_units('/srv/n')
        service, timer = (units[name] for name in gateway_lan.MOVE_UNITS)
        bundle = f'/srv/n/installer/releases/v{gateway_lan.VERSION}'
        runtime = f'/usr/local/lib/nekoserver-gateway/v{gateway_lan.VERSION}/nekoserver-runtime'
        self.assertIn(f'ExecStart={runtime} home-address --config {bundle}/config.json\n', service)
        self.assertNotIn('python3', service)
        self.assertIn('OnBootSec=2min', timer)
        self.assertIn('OnUnitInactiveSec=5min', timer)
        for text in units.values():
            self.assertTrue(text.startswith('[Unit]\nDescription=NekoServer '))  # one of NekoServer's own

    def test_setup_replaces_the_job_that_ran_python(self):
        """A server set up by an earlier release has the job that started home_address.py
        every five minutes: setup writes the runtime's in its place (NekoServer's own unit)."""
        from neko_common import MANAGED_UNIT

        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            old = folder / gateway_lan.MOVE_UNITS[0]
            old.write_text(
                '[Unit]\nDescription=NekoServer follows this server to a new address on the home network\n'
                '[Service]\nExecStart=/usr/bin/python3 -Es /srv/n/installer/releases/v1.2.8/home_address.py run\n'
            )
            self.assertTrue(old.read_text().startswith(MANAGED_UNIT))
            ran = []
            ctx = mock.Mock(config={'data_mount': '/srv/n'})
            with (
                mock.patch('neko_common.SYSTEMD_UNITS', folder),
                mock.patch('neko_common.TIMER_STAMPS', folder / 'stamps'),
            ):
                gateway_lan.follow_moves(ctx, lambda argv, **how: ran.append(argv))
            self.assertIn(' home-address --config /srv/n/installer/releases/', old.read_text())
            self.assertNotIn('python3', old.read_text())
            self.assertIn(['systemctl', 'daemon-reload'], ran)

    def test_the_job_is_taken_away_without_stopping_the_service_setup_may_run_in(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name, text in gateway_lan.move_units('/srv/n').items():
                (folder / name).write_text(text)
            (folder / 'other.service').write_text('[Unit]\nDescription=Someone else\n')
            ran = []
            with mock.patch.object(gateway_lan, 'SYSTEMD_UNITS', folder):
                gateway_lan.forget_moves(lambda argv, **how: ran.append(argv))
                self.assertEqual([p.name for p in folder.iterdir()], ['other.service'])
                self.assertEqual(ran[0], ['systemctl', 'disable', '--now', gateway_lan.MOVE_UNITS[1]])
                self.assertFalse(any('stop' in argv for argv in ran))
                ran.clear()
                gateway_lan.forget_moves(lambda argv, **how: ran.append(argv))  # nothing there: nothing run
                self.assertEqual(ran, [])


if __name__ == '__main__':
    unittest.main()
