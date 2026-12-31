"""The setup driver: stopping with Ctrl+C, a settings file missing what it needs, and
the log kept from before the SSD was mounted; the boot-time drive lines."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import argparse
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guided_setup
import installer
from modules import app_backup, heartbeat, maintenance, notifications, storage

STEP = '''DEPENDENCIES = []
def run(ctx):
    raise KeyboardInterrupt
'''


class InstallerFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'modules').mkdir()
        (self.root / 'modules' / 'stopper.py').write_text(STEP)
        config = json.loads((ROOT / 'config.json').read_text())
        for key in ('data_mount', 'media_mount', 'external_backup_mount'):
            config[key] = str(self.root / key)
        config['docker'] = {**config.get('docker', {}), 'persistent_root': config['data_mount']}
        self.config = self.root / 'settings.json'
        self.config.write_text(json.dumps(config))
        self.state = self.root / 'state'

    def args(self, **extra):
        return argparse.Namespace(
            **{
                'all': False,
                'profile': None,
                'module': 'stopper',
                'retry_failed': False,
                'apply': True,
                'check': False,
                'dry_run': False,
                'config': str(self.config),
                'state_dir': str(self.state),
                **extra,
            }
        )

    def test_setup_records_the_profile_it_ran_and_a_single_step_never_changes_it(self):
        """The upgrade reads this record (upgrade.setup_profile) to run the same steps, not
        "full" for everyone."""
        settings = json.loads(self.config.read_text())
        settings['profiles'] = {**settings['profiles'], 'tiny': ['stopper']}
        self.config.write_text(json.dumps(settings))
        record = self.state / installer.PROFILE_FILE
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'):
            for args in (self.args(profile='tiny', module=None), self.args()):  # then --module stopper
                with self.assertRaises(KeyboardInterrupt):
                    installer._execute(args, self.root)
                self.assertEqual(
                    json.loads(record.read_text()), {'format': installer.PROFILE_FORMAT, 'profile': 'tiny'}
                )

    def test_a_narrower_run_keeps_the_profile_the_server_was_set_up_with(self):
        """A repair with --profile foundation on a full installation does not record
        "foundation", or the next upgrade would set up the foundation alone and leave the
        installed apps out."""
        settings = json.loads(self.config.read_text())
        settings['profiles'] = {**settings['profiles'], 'tiny': ['stopper'], 'wide': ['stopper', 'storage']}
        self.config.write_text(json.dumps(settings))
        self.state.mkdir(parents=True, exist_ok=True)
        record = self.state / installer.PROFILE_FILE
        record.write_text(json.dumps({'format': installer.PROFILE_FORMAT, 'profile': 'wide'}))
        (self.state / 'state.json').write_text(json.dumps({'storage': {'status': 'success'}}))
        printed = []
        args = self.args(profile='tiny', module=None)
        with mock.patch('config_checks.validate'), mock.patch('builtins.print', printed.append):
            with self.assertRaises(KeyboardInterrupt):
                installer._execute(args, self.root)
        self.assertEqual(json.loads(record.read_text())['profile'], 'wide')
        self.assertTrue(
            any('recorded setup profile is kept' in line and 'storage' in line for line in printed), printed
        )
        # A run that covers every step done is recorded (a server set up by hand, then "full").
        (self.state / 'state.json').write_text(json.dumps({'stopper': {'status': 'failed'}}))
        args = self.args(profile='tiny', module=None)
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'):
            with self.assertRaises(KeyboardInterrupt):
                installer._execute(args, self.root)
        self.assertEqual(json.loads(record.read_text())['profile'], 'tiny')

    def test_the_state_folder_on_the_ssd_must_lie_on_it(self):
        """The SSD's path comes from the settings file: a state folder that leads out of
        the SSD through a link is refused, and nothing is made or read where it leads."""
        data = self.root / 'data_mount'
        elsewhere = self.root / 'elsewhere'
        data.mkdir()
        elsewhere.mkdir()
        (data / 'installer').symlink_to(elsewhere)
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', self.state),
            mock.patch.object(installer.os.path, 'ismount', return_value=True),
            mock.patch('config_checks.validate'),
            mock.patch('builtins.print'),
        ):
            args = self.args()
            with self.assertRaisesRegex(installer.InstallerError, 'must lie on the apps drive'):
                installer._execute(args, self.root)
            self.assertEqual(list(elsewhere.iterdir()), [])
            self.assertFalse(self.state.exists())
            # Without the link the state is kept on the SSD.
            (data / 'installer').unlink()
            args = self.args()
            with self.assertRaises(KeyboardInterrupt):
                installer._execute(args, self.root)
        kept = json.loads((data / 'installer' / 'state' / 'state.json').read_text())
        self.assertEqual(kept['stopper']['status'], 'failed')
        self.assertFalse(self.state.exists())

    def test_ctrl_c_records_the_step_and_ends_without_a_traceback(self):
        args = self.args()
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'), self.assertRaises(KeyboardInterrupt):
            installer._execute(args, self.root)
        state = json.loads((self.state / 'state.json').read_text())
        stopped = state['stopper']
        self.assertEqual((stopped['status'], stopped['reason']), ('failed', 'Stopped with Ctrl+C'))
        # It keeps its start: an add cut off by a restart is seen as cut off (collect.rs).
        self.assertTrue(stopped['started_at'])
        # The next run (or --retry-failed) starts that step again.
        printed = []
        with (
            mock.patch.object(installer, 'execute', side_effect=KeyboardInterrupt),
            mock.patch('builtins.print', side_effect=lambda *a, **k: printed.append(' '.join(map(str, a)))),
        ):
            code = installer.main(['--module', 'stopper', '--config', str(self.config)])
        self.assertEqual(code, 130)
        self.assertIn('continues where it stopped', printed[-1])
        self.assertNotIn('--recover', printed[-1])
        # Stopped during recovery: the way back in is recovery, not setup.
        recovery = mock.Mock(run=mock.Mock(side_effect=KeyboardInterrupt))
        with (
            mock.patch.dict(sys.modules, recovery_wizard=recovery),
            mock.patch('builtins.print', side_effect=lambda *a, **k: printed.append(' '.join(map(str, a)))),
        ):
            self.assertEqual(installer.main(['--recover', '--config', str(self.config)]), 130)
        self.assertIn('sudo bash install.sh --recover', printed[-1])

    def test_ctrl_c_at_retry_this_step_keeps_why_the_step_failed(self):
        """Ctrl+C (or a dropped SSH connection) at "Retry this step now?" after a failed step
        records the failure and its reason, not "running", so the next run and the dashboard
        can say what went wrong."""

        def fails(ctx):
            raise RuntimeError('the drive is busy')

        modules = {'photos': {'object': mock.Mock(run=fails)}}
        self.state.mkdir(parents=True)
        state = self.state / 'state.json'
        log = mock.Mock(path=self.root / 'setup.log')
        with (
            mock.patch.object(guided_setup, 'retry_question', side_effect=KeyboardInterrupt),
            mock.patch.object(installer.sys.stdin, 'isatty', return_value=True),
            self.assertRaises(KeyboardInterrupt),
        ):
            installer.tried_step('photos', modules, mock.Mock(), {}, state, log, True)
        self.assertEqual(json.loads(state.read_text())['photos'], {'status': 'failed', 'reason': 'the drive is busy'})

    def test_a_run_ended_by_an_unfinished_update_records_the_step_as_failed(self):
        def ended(ctx):
            raise SystemExit('A monthly update did not finish')

        modules = {'photos': {'object': mock.Mock(run=ended)}}
        self.state.mkdir(parents=True)
        state = self.state / 'state.json'
        with self.assertRaises(SystemExit):
            installer.tried_step('photos', modules, mock.Mock(), {}, state, mock.Mock(), True)
        recorded = json.loads(state.read_text())['photos']
        self.assertEqual((recorded['status'], recorded['reason']), ('failed', 'A monthly update did not finish'))

    def test_a_closed_terminal_stops_setup_as_ctrl_c_does(self):
        """A closed terminal or dropped SSH connection (SIGHUP), and a `kill` or the PC shutting
        down (SIGTERM), still run what a step tidies in a finally block (such as unmounting a
        USB drive mounted to measure it). Run as a program of its own, since the signal ends
        the whole Python, with the step stood in for."""
        import signal
        import subprocess

        program = (
            'import os, signal, sys, time\n'
            f'sys.path.insert(0, {str(ROOT)!r})\n'
            'import installer\n'
            'def step(args):\n'
            '    print("mounted", flush=True)\n'
            '    try:\n'
            '        os.kill(os.getpid(), getattr(signal, sys.argv[1]))\n'
            '        time.sleep(30)\n'
            '    finally:\n'
            '        print("unmounted", flush=True)\n'
            'installer.execute = step\n'
            'installer.settings_for = lambda args, parser: None\n'
            'code = installer.main(["--all"])\n'
            'print("handlers back:", signal.getsignal(signal.SIGHUP) is signal.SIG_DFL, flush=True)\n'
            'sys.exit(code)\n'
        )
        for name in ('SIGHUP', 'SIGTERM'):
            with self.subTest(name):
                # SIGHUP is not ignored here, as it is not at a terminal (nohup would hand it on ignored).
                ran = subprocess.run(
                    [sys.executable, '-c', program, name],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                    preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL),
                )
                self.assertEqual(ran.returncode, 130, ran.stderr)
                self.assertEqual(ran.stdout.splitlines(), ['mounted', 'unmounted', 'handlers back: True'])
                self.assertIn('continues where it stopped', ran.stderr)
                self.assertNotIn('Traceback', ran.stderr)

    def test_a_slip_in_setups_own_code_says_what_to_do(self):
        """An unexpected error is recorded as a plain sentence with its type and place, not a
        bare KeyError text such as "'data_ssd'"."""
        (self.root / 'modules' / 'slip.py').write_text("DEPENDENCIES = []\ndef run(ctx):\n    return {}['data_ssd']\n")
        with (
            mock.patch('config_checks.validate'),
            mock.patch('builtins.print'),
            mock.patch.object(installer, 'retry_now', return_value=False),
        ):
            installer._execute(self.args(module='slip'), self.root)
        reason = json.loads((self.state / 'state.json').read_text())['slip']['reason']
        self.assertIn('unexpected problem', reason)
        self.assertIn("KeyError 'data_ssd' in slip.py, line 3", reason)  # kept for a bug report
        self.assertIn('Run setup again', reason)
        self.assertIn(str(self.state / 'install.log'), reason)

    def test_the_exit_code_tells_a_failed_step_from_one_that_waits_for_you(self):
        """The upgrade reads it (upgrade.setup_problem): a failed step must not pass for one
        that only waits for you."""
        (self.root / 'modules' / 'breaker.py').write_text(
            'DEPENDENCIES = []\ndef run(ctx):\n    raise RuntimeError("the image could not be pulled")\n'
        )
        (self.root / 'modules' / 'waiter.py').write_text(
            "DEPENDENCIES = []\ndef run(ctx):\n    return {'status': 'needs_setup', 'reason': 'Sign in first'}\n"
        )
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'):
            self.assertEqual(installer._execute(self.args(module='waiter'), self.root), installer.WAITING)
            self.assertEqual(installer._execute(self.args(module='breaker'), self.root), installer.STEP_FAILED)
        self.assertEqual(installer.WAITING, 1)  # as before, so nothing that reads a waiting run changes
        self.assertNotIn(installer.STEP_FAILED, (0, 1, 2, 3, 4, 130))  # install.sh's own codes, and Ctrl+C

    def test_the_log_markers_are_a_frozen_protocol_between_releases(self):
        """The upgrade of one release reads the log the other release's installer writes:
        the markers (pinned in test_installer_log_format.py), the exit codes and the refusal
        sentences never change."""
        import host
        import upgrade

        self.assertEqual((installer.WAITING, installer.STEP_FAILED, upgrade.NEEDS_TERMINAL), (1, 5, 4))
        self.assertIn('\n      exit 4\n', (ROOT / 'install.sh').read_text())  # install.sh's NEEDS_TERMINAL
        self.assertEqual(host.ARCH_NEW_PACKAGES, upgrade.OLD_ARCH_NEW_PACKAGES)
        # A run as this installer logs it is read by the upgrade.
        (self.root / 'modules' / 'breaker.py').write_text(
            'DEPENDENCIES = []\ndef run(ctx):\n    raise RuntimeError("the image could not be pulled")\n'
        )
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'):
            installer._execute(self.args(module='breaker'), self.root)
        said = (self.state / 'install.log').read_text()
        self.assertEqual(upgrade.FAILED_LINE.findall(said), ['FAILED breaker: the image could not be pulled'])
        self.assertTrue(upgrade.FINISHED_LINE.search(said) and upgrade.STARTED_LINE.search(said))

    def test_a_drive_under_home_is_refused_before_anything_is_installed(self):
        import neko_common

        # ProtectHome=yes in the services' units hides /home, /root and /run/user.
        for bad in ('/home/neko/app-ssd', '/run/user/1000/ssd'):
            with self.assertRaisesRegex(RuntimeError, 'cannot see folders under /home'):
                neko_common.mount_path(bad)
        self.assertEqual(str(neko_common.mount_path('/srv/nekoserver')), '/srv/nekoserver')
        self.assertEqual(str(neko_common.mount_path('/mnt/homeserver')), '/mnt/homeserver')  # only a similar name
        config = json.loads(self.config.read_text())
        config['data_mount'] = '/home/neko/app-ssd'
        with self.assertRaisesRegex(RuntimeError, 'cannot see folders under /home'):
            installer.validate_config(config)

    def test_a_settings_file_without_its_drives_says_which_is_missing(self):
        config = json.loads(self.config.read_text())
        del config['media_mount']
        with self.assertRaisesRegex(installer.InstallerError, '"media_mount" .where the media drive is mounted.'):
            installer.validate_config(config)

    def test_a_media_app_mistyped_by_hand_is_named(self):
        # The message names the mistyped app, not only that the list is wrong.
        config = json.loads(self.config.read_text())
        for services, said in (
            (['jellyfin', 'jelyfin'], 'names an app NekoServer does not have: jelyfin'),
            (['sonarr', 'sonarr'], 'names an app twice: sonarr'),
            (None, 'The settings file has no "services" line under "media"'),
            ([], 'must list at least one app'),
        ):
            config['media']['services'] = services
            if services is None:
                del config['media']['services']
            with self.assertRaises(installer.InstallerError) as caught:
                installer.validate_config(copy.deepcopy(config))
            self.assertIn(said, str(caught.exception))
            self.assertIn('jellyfin, seerr, navidrome', str(caught.exception))

    def test_the_first_log_moves_to_the_ssd_once(self):
        STEP_OK = 'DEPENDENCIES = []\ndef run(ctx):\n    ctx.log("hello from the step")\n'
        (self.root / 'modules' / 'storage.py').write_text(STEP_OK)
        default = self.root / 'default-state'
        data = self.root / 'data_mount'
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', default),
            mock.patch('config_checks.validate'),
            mock.patch.object(installer.os.path, 'ismount', return_value=False),
            mock.patch('builtins.print'),
        ):
            for _ in range(2):
                installer._execute(self.args(module='storage', state_dir=str(default)), self.root)
        log = (data / 'installer/state/install.log').read_text()
        self.assertEqual(log.count('START storage'), 2, log)
        self.assertFalse((default / 'install.log').exists())

    def test_a_drives_step_that_fails_after_mounting_the_ssd_keeps_this_runs_records_there(self):
        """The end of setup reads the SSD's step records once the SSD is mounted: a
        Drives step that mounted it and then failed must leave this run's records there,
        not the last good run's, or the finishing screen counts every step as done."""
        mounted = self.root / 'mounted'
        step = f'DEPENDENCIES = []\ndef run(ctx):\n    open({str(mounted)!r}, "w").close()\n    raise RuntimeError("no backup times")\n'
        (self.root / 'modules' / 'storage.py').write_text(step)
        default = self.root / 'default-state'
        on_ssd = self.root / 'data_mount/installer/state/state.json'
        on_ssd.parent.mkdir(parents=True)
        on_ssd.write_text(json.dumps({'storage': {'status': 'success'}}))  # the last good run
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', default),
            mock.patch.object(installer, 'mounted_here', side_effect=lambda path: mounted.exists()),
            mock.patch('config_checks.validate'),
            mock.patch('builtins.print'),
        ):
            installer._execute(self.args(module='storage', state_dir=str(default)), self.root)
        self.assertEqual(json.loads(on_ssd.read_text())['storage']['status'], 'failed')

    def test_a_retried_drives_step_keeps_this_setups_records_over_the_ssds_older_ones(self):
        """A new system disk with the old SSD: Tailscale waits on this system, so the SSD's
        "done" from the earlier system must not come back when a retry of Drives passes."""
        (self.root / 'modules' / 'storage.py').write_text('DEPENDENCIES = []\ndef run(ctx):\n    pass\n')
        default = self.root / 'default-state'
        default.mkdir(mode=0o700)
        waiting = {'status': 'needs_setup', 'reason': 'Sign in to Tailscale'}
        (default / 'state.json').write_text(
            json.dumps({'tailscale': waiting, 'storage': {'status': 'failed', 'reason': 'slow drive'}})
        )
        ssd_state = self.root / 'data_mount' / 'installer' / 'state'
        ssd_state.mkdir(parents=True, mode=0o700)
        (ssd_state / 'state.json').write_text(json.dumps({'tailscale': {'status': 'success'}}))
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', default),
            mock.patch('config_checks.validate'),
            mock.patch.object(installer.os.path, 'ismount', return_value=False),
            mock.patch('builtins.print'),
        ):
            installer._execute(self.args(module=None, retry_step='storage', state_dir=str(default)), self.root)
        moved = json.loads((ssd_state / 'state.json').read_text())
        self.assertEqual(moved['storage']['status'], 'success')
        self.assertEqual(moved['tailscale'], waiting)

    def test_the_setup_log_starts_anew_past_its_size_and_keeps_the_one_before(self):
        """install.log gets a run's lines from every upgrade and "Run setup again", so it is
        kept to a size limit."""
        STEP_OK = 'DEPENDENCIES = []\ndef run(ctx):\n    ctx.log("hello from the step")\n'
        (self.root / 'modules' / 'storage.py').write_text(STEP_OK)
        self.state.mkdir(mode=0o700)
        log = self.state / 'install.log'
        log.write_text('[old run] line\n' * 200_000)  # 3 MB: years of runs
        with mock.patch('config_checks.validate'), mock.patch('builtins.print'):
            installer._execute(self.args(module='storage'), self.root)
            self.assertLess(log.stat().st_size, 10_000)
            self.assertIn('START storage', log.read_text())
            self.assertTrue((self.state / 'install.log.1').read_text().startswith('[old run] line'))
            # A small log is added to.
            installer._execute(self.args(module='storage'), self.root)
        self.assertEqual(log.read_text().count('START storage'), 2)

    def run_setup_unattended(self):
        """One setup run with --apply and nobody at the keyboard (a dashboard upgrade);
        what it said, and the settings it saved."""
        (self.root / 'modules' / 'storage.py').write_text('DEPENDENCIES = []\ndef run(ctx):\n    pass\n')
        said = []
        with (
            mock.patch('config_checks.validate'),
            mock.patch.object(installer.os.path, 'ismount', return_value=False),
            mock.patch.object(installer.sys.stdin, 'isatty', return_value=False),
            mock.patch('builtins.print', side_effect=lambda *a, **k: said.append(' '.join(map(str, a)))),
        ):
            installer._execute(self.args(module='storage'), self.root)
        return '\n'.join(said), json.loads(self.config.read_text())

    def test_the_release_channel_in_the_settings_is_kept(self):
        # "stable" is the template's; a "beta" the owner chose stays, run after run.
        self.assertEqual(json.loads((ROOT / 'config.json').read_text())['maintenance']['nekoserver_channel'], 'stable')
        config = json.loads(self.config.read_text())
        config['maintenance']['nekoserver_channel'] = 'beta'
        self.config.write_text(json.dumps(config))
        for _ in range(2):
            said, saved = self.run_setup_unattended()
            self.assertEqual(saved['maintenance']['nekoserver_channel'], 'beta')

    def test_backup_counts_at_an_earlier_default_are_never_lowered_without_asking(self):
        # An older settings file may hold 14 nightly backups and 8 weekly database copies,
        # which may be someone's choice: without anyone at the keyboard they stay, run after run.
        template = json.loads((ROOT / 'config.json').read_text())
        self.assertEqual(
            (
                template['app_backup']['keep_snapshots'],
                template['host_backup']['keep_snapshots'],
                template['photos']['database_keep'],
                template['maintenance']['keep_snapshots'],
            ),
            (3, 3, 7, 3),  # 3 nightly backups of each kind, 1 to 7 at most
        )
        config = json.loads(self.config.read_text())
        config.pop('backup_counts_reviewed', None)  # an older settings file
        config['app_backup']['keep_snapshots'] = 14
        config['host_backup']['keep_snapshots'] = 14
        config['photos']['database_keep'] = 8
        self.config.write_text(json.dumps(config))
        (self.root / 'modules' / 'storage.py').write_text('DEPENDENCIES = []\ndef run(ctx):\n    pass\n')
        logged = []
        for _ in range(2):
            # Nobody at the keyboard, also when the suite itself runs in a terminal.
            with (
                mock.patch('config_checks.validate'),
                mock.patch.object(installer.os.path, 'ismount', return_value=False),
                mock.patch.object(installer.sys.stdin, 'isatty', return_value=False),
                mock.patch('builtins.print', side_effect=lambda *a, **k: logged.append(' '.join(map(str, a)))),
            ):
                installer._execute(self.args(module='storage'), self.root)
            saved = json.loads(self.config.read_text())
            self.assertEqual(
                (
                    saved['app_backup']['keep_snapshots'],
                    saved['host_backup']['keep_snapshots'],
                    saved['photos']['database_keep'],
                ),
                (14, 14, 8),
            )
            # Marked as the earlier setting, so the jobs keep to it; still to be asked about.
            self.assertIs(saved['app_backup']['keep_snapshots_earlier'], True)
            self.assertNotIn('backup_counts_reviewed', saved)
        self.assertIn('the newest 14 nightly app backups are still kept', '\n'.join(logged))
        self.assertIn('the newest 8 Immich database copies are still kept', '\n'.join(logged))

    def test_the_four_weekly_database_copies_become_a_week_of_nightly_ones_once(self):
        """Four copies reached back four weeks, and would reach back four days now."""

        def reviewed(**photos):
            config = {'photos': photos}
            lines, changed = installer.keep_a_week_of_database_copies(config)
            self.assertTrue(changed)
            return config, lines

        config, lines = reviewed(database_keep=4)
        self.assertEqual(config['photos']['database_keep'], 7)
        self.assertIn('every night now, not once a week, and the newest 7 copies are kept, not 4', lines[0])
        # A 4 written after that is someone's choice.
        config['photos']['database_keep'] = 4
        self.assertEqual(installer.keep_a_week_of_database_copies(config), ([], False))
        self.assertEqual(config['photos']['database_keep'], 4)
        # Any other count was chosen, and the older schedule made a copy every night already.
        for photos in ({'database_keep': 2}, {'database_keep': 4, 'backup_schedule': 'legacy'}, {}):
            with self.subTest(photos):
                config, lines = reviewed(**photos)
                self.assertEqual((config['photos'], lines), (photos, []))

    def test_the_earlier_defaults_are_asked_about_once_and_the_answer_kept(self):
        config = {
            'app_backup': {'keep_snapshots': 14},
            'host_backup': {'keep_snapshots': 14},
            'photos': {'database_keep': 8},
        }
        answers = iter([True])  # fewer database copies (the nightly counts: review_backup_counts)
        _, changed = installer.retire_old_defaults(config, ask=lambda question: next(answers))
        self.assertTrue(changed)
        self.assertEqual(
            (
                config['app_backup']['keep_snapshots'],
                config['host_backup']['keep_snapshots'],
                config['photos']['database_keep'],
            ),
            (14, 14, 7),
        )
        self.assertTrue(config[installer.RETENTION_REVIEWED])
        # Reviewed: an 8 seen later is a choice, never asked about or changed again.
        config['photos']['database_keep'] = 8
        self.assertEqual(installer.retire_old_defaults(config, ask=lambda q: self.fail('asked again')), ([], False))
        self.assertEqual(config['photos']['database_keep'], 8)
        # Nothing at an earlier default: marked as reviewed without a question.
        fresh = {'app_backup': {'keep_snapshots': 7}}
        self.assertEqual(installer.retire_old_defaults(fresh, ask=lambda q: self.fail('asked')), ([], True))
        self.assertTrue(fresh[installer.RETENTION_REVIEWED])


SPECS = [('data_ssd', 'aaa', 'ext4', '/srv/nekoserver', None), ('media_hdd', 'bbb', 'ext4', '/srv/media', None)]
OLD = 'UUID=aaa /srv/nekoserver ext4 defaults,nofail,x-systemd.device-timeout=15s 0 2\n'


class SettingsFileTests(unittest.TestCase):
    """`install.sh --check --config <file>` names the file and says in plain words that it
    is not JSON or is not there, never a bare parser or Errno message."""

    def test_an_unreadable_settings_file_is_named_with_what_is_wrong(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad, missing = Path(tmp) / 'bad.json', Path(tmp) / 'missing.json'
            bad.write_text('not json {')
            for path, said in ((bad, 'is not valid JSON (line 1, column 1)'), (missing, 'is not there')):
                with self.assertRaises(installer.InstallerError) as caught:
                    installer.read_json(path)
                self.assertIn(str(path.resolve()), str(caught.exception))
                self.assertIn(said, str(caught.exception))
                self.assertIn('--config', str(caught.exception))
            with self.assertRaises(installer.InstallerError) as caught:
                installer.require_settings([1, 2])
            self.assertIn('holds no settings', str(caught.exception))


class FstabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fstab = Path(self.tmp.name) / 'fstab'
        self.backup = Path(self.tmp.name) / 'fstab.nekoserver.bak'

    def test_drives_wait_long_enough_for_a_slow_hard_drive(self):
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\n')
        self.assertTrue(storage.install_fstab(SPECS, self.fstab))
        lines = self.fstab.read_text().splitlines()
        self.assertEqual(lines[0], 'UUID=root / ext4 defaults 0 1')
        self.assertIn('x-systemd.device-timeout=90s', lines[2])
        self.assertEqual(self.backup.read_text(), 'UUID=root / ext4 defaults 0 1\n')
        self.assertFalse(storage.install_fstab(SPECS, self.fstab))

    def test_a_line_from_an_older_version_is_updated_and_the_first_backup_kept(self):
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\n' + OLD)
        self.backup.write_text('the fstab from before NekoServer\n')
        self.assertTrue(storage.install_fstab(SPECS, self.fstab))
        text = self.fstab.read_text()
        self.assertNotIn('15s', text)
        self.assertEqual(text.count('/srv/nekoserver'), 1)
        self.assertEqual(self.backup.read_text(), 'the fstab from before NekoServer\n')

    def test_a_line_you_wrote_yourself_is_shown_with_what_to_do(self):
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\nUUID=bbb /mnt/films ext4 defaults 0 2\n')
        with self.assertRaises(RuntimeError) as caught:
            storage.install_fstab(SPECS, self.fstab)
        message = str(caught.exception)
        self.assertIn('    UUID=bbb /mnt/films ext4 defaults 0 2', message)
        self.assertIn('Take that line out of /etc/fstab', message)
        self.assertEqual(self.fstab.read_text().count('\n'), 2)  # nothing written

    def test_a_btrfs_subvolume_is_kept_so_a_restart_mounts_the_same_tree(self):
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\n')
        specs = [
            ('data_ssd', 'aaa', 'btrfs', '/srv/nekoserver', '/@data'),
            ('media_hdd', 'bbb', 'btrfs', '/srv/media', None),
        ]
        storage.install_fstab(specs, self.fstab)
        lines = self.fstab.read_text().splitlines()
        self.assertEqual(
            lines[1], 'UUID=aaa /srv/nekoserver btrfs defaults,nofail,x-systemd.device-timeout=90s,subvol=/@data 0 2'
        )
        self.assertNotIn('subvol', lines[2])  # the filesystem's default tree
        # Unchanged on the next run; an older line for that drive (shorter timeout) is upgraded.
        self.assertFalse(storage.install_fstab(specs, self.fstab))
        self.fstab.write_text(
            'UUID=aaa /srv/nekoserver btrfs defaults,nofail,x-systemd.device-timeout=15s,subvol=/@data 0 2\n'
        )
        self.assertTrue(storage.install_fstab(specs[:1], self.fstab))
        self.assertIn('90s,subvol=/@data', self.fstab.read_text())
        # A line for the same drive with another subvolume is someone else's choice.
        self.fstab.write_text(
            'UUID=aaa /srv/nekoserver btrfs defaults,nofail,x-systemd.device-timeout=90s,subvol=/@other 0 2\n'
        )
        with self.assertRaisesRegex(RuntimeError, 'did not write'):
            storage.install_fstab(specs[:1], self.fstab)

    def test_an_already_mounted_subvolume_is_remembered(self):
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/srv/media',
            'storage': {
                'data_ssd': {'uuid': 'ssd-uuid-0001', 'fstype': 'btrfs'},
                'media_hdd': {'uuid': 'hdd-uuid-0001', 'fstype': 'ext4'},
            },
        }
        answers = {'/srv/nekoserver': '/dev/sdb1[/@data]\n', '/srv/media': '/dev/sdc1\n'}
        storage.remember_subvolumes(config, run=lambda argv, **_: mock.Mock(returncode=0, stdout=answers[argv[-1]]))
        self.assertEqual(config['storage']['data_ssd']['subvolume'], '/@data')
        self.assertNotIn('subvolume', config['storage']['media_hdd'])
        self.assertEqual([s[4] for s in storage.mount_specs(config)], ['/@data', None])
        # The top level of the filesystem is its default: nothing to remember.
        config['storage']['data_ssd'].pop('subvolume')
        storage.remember_subvolumes(config, run=lambda argv, **_: mock.Mock(returncode=0, stdout='/dev/sdb1[/]\n'))
        self.assertNotIn('subvolume', config['storage']['data_ssd'])
        config['storage']['data_ssd']['subvolume'] = 'bad name'
        with self.assertRaisesRegex(RuntimeError, 'subvolume'):
            storage.mount_specs(config)

    def test_a_btrfs_default_subvolume_is_saved_on_the_first_mount_and_kept_on_a_retry(self):
        # The drive's default subvolume is /@data (btrfs subvolume set-default); nothing saved.
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\n')
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/srv/media',
            'storage': {
                'data_ssd': {'uuid': 'ssd-uuid-0001', 'fstype': 'btrfs'},
                'media_hdd': {'uuid': 'hdd-uuid-0001', 'fstype': 'ext4'},
            },
        }
        mounted, logged, saved = {}, [], []
        sources = {'/srv/nekoserver': '/dev/sdb1[/@data]', '/srv/media': '/dev/sdc1'}

        def findmnt(column, target, *more, run=None):
            if target not in mounted:
                return None
            return target if column == 'TARGET' else sources[target]

        def call(argv, timeout=30):
            if argv[0] == 'mount':
                mounted[argv[1]] = True
            return ''

        context = mock.Mock(config=config, log=logged.append, persist_config=lambda: saved.append(json.dumps(config)))
        devices = {'/srv/nekoserver': ('ssd-uuid-0001', 'btrfs'), '/srv/media': ('hdd-uuid-0001', 'ext4')}
        with (
            mock.patch.object(storage, 'findmnt', side_effect=findmnt),
            mock.patch.object(storage, 'call', side_effect=call),
            mock.patch.object(storage, 'mounted_filesystem', side_effect=devices.get),
            mock.patch.object(storage.Path, 'mkdir'),
            mock.patch.object(storage.Path, 'exists', return_value=True),
            mock.patch.object(storage.Path, 'resolve', lambda self: self),
        ):
            storage.mount_all(context, storage.mount_specs(config), self.fstab)
            self.assertEqual(config['storage']['data_ssd']['subvolume'], '/@data')
            self.assertIn('/@data', saved[-1])
            self.assertIn('default Btrfs subvolume is /@data', '\n'.join(logged))
            lines = self.fstab.read_text().splitlines()
            self.assertTrue(lines[1].endswith('device-timeout=90s,subvol=/@data 0 2'), lines)
            self.assertNotIn('subvol', lines[2])
            # A retry from scratch: the drive mounted from the earlier run's line without
            # subvol= (as a run cut off before pinning it would leave it) is still ours.
            self.fstab.write_text(
                'UUID=root / ext4 defaults 0 1\n'
                'UUID=ssd-uuid-0001 /srv/nekoserver btrfs defaults,nofail,x-systemd.device-timeout=90s 0 2\n'
            )
            storage.remember_subvolumes(
                config, run=lambda argv, **_: mock.Mock(returncode=0, stdout=sources[argv[-1]] + '\n')
            )
            storage.mount_all(context, storage.mount_specs(config), self.fstab)
            self.assertIn('device-timeout=90s,subvol=/@data 0 2', self.fstab.read_text())
            self.assertEqual(self.fstab.read_text().count('ssd-uuid-0001'), 1)

    def test_a_line_someone_else_wrote_still_stops_setup(self):
        original = 'UUID=aaa /srv/nekoserver ext4 defaults,noatime 0 2\n'
        self.fstab.write_text(original)
        with self.assertRaisesRegex(RuntimeError, 'did not write'):
            storage.install_fstab(SPECS, self.fstab)
        self.assertEqual(self.fstab.read_text(), original)


class PrivateEntryTests(unittest.TestCase):
    def entry(self, answers, valid):
        typed, shown = iter(answers), []
        value = guided_setup.private_entry('URL: ', valid, 'try again', ask=lambda _: next(typed), output=shown.append)
        return value, shown

    def test_a_typo_is_asked_again_and_a_copied_slash_dropped(self):
        value, shown = self.entry(['htps://hc-ping.com/abc', ' https://hc-ping.com/abc-123/ '], heartbeat.endpoint)
        self.assertEqual(value, 'https://hc-ping.com/abc-123')
        self.assertEqual(shown, ['try again'])

    def test_three_typos_leave_the_step_waiting_instead_of_failing(self):
        value, shown = self.entry(['nope'] * 3, notifications.endpoint)
        self.assertEqual((value, len(shown)), ('', 3))

    def test_blank_and_ctrl_d_defer(self):
        self.assertEqual(self.entry([''], notifications.endpoint)[0], '')

        def eof(_):
            raise EOFError

        self.assertEqual(guided_setup.private_entry('URL: ', notifications.endpoint, '', ask=eof), '')

    def test_tokens(self):
        self.assertTrue(notifications.valid_token(''))
        self.assertTrue(notifications.valid_token('tk_abc.123-x'))
        self.assertFalse(notifications.valid_token('tk abc'))
        self.assertFalse(notifications.valid_token('a' * 513))


class CheckpointKeysTests(unittest.TestCase):
    """A step that waits for the person says what each key does: Ctrl+D leaves it pending,
    Ctrl+C stops setup."""

    def run_step(self, key):
        shown = []

        def press(_):
            raise key

        ctx = mock.Mock(apply=True, config={})
        with mock.patch('sys.stdin', mock.Mock(isatty=lambda: True)):
            try:
                return guided_setup.checkpoint(ctx, 'Phone', ['Do it.'], prompt=press, output=shown.append), shown
            except KeyboardInterrupt:
                return 'stopped', shown

    def test_ctrl_d_leaves_the_step_pending_and_ctrl_c_stops_setup(self):
        done, shown = self.run_step(EOFError)
        self.assertIs(done, False)  # pending; setup goes on
        self.assertIn('Ctrl+D leaves it for later and setup goes on. Ctrl+C stops setup.', '\n'.join(shown))
        self.assertEqual(self.run_step(KeyboardInterrupt)[0], 'stopped')

    def test_a_step_left_for_later_says_how_to_finish_it_in_plain_words(self):
        # Plain words, never "Reapply this profile to resume".
        shown = '\n'.join(self.run_step(EOFError)[1])
        self.assertIn(
            'This step is left for later. To finish it, run  sudo bash install.sh  again. Your answers stay saved.',
            shown,
        )
        self.assertNotIn('profile', shown)

    def test_the_playback_test_stops_nothing_during_the_run(self):
        # The playback test is only noted for later; it never waits for an answer.
        from modules import onboarding

        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(onboarding.guided_setup, 'checkpoint', side_effect=AssertionError('asked')),
        ):
            ctx = mock.Mock(config={'data_mount': d, 'media': {'services': ['jellyfin']}})
            onboarding.witness_playback(ctx)
        ctx.log.assert_called_once_with(onboarding.PLAYBACK_LATER)


class SettingsFollowTheAppsTests(unittest.TestCase):
    """An app added later (setup run again with  --module media ) reaches the backups
    that are already installed, not only the dashboard."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = json.loads((ROOT / 'config.json').read_text())
        self.config['media']['services'] = ['jellyfin']

    def test_the_nightly_backup_and_monthly_update_cover_an_added_app(self):
        logs = []
        nightly, monthly = self.root / 'applications.json', self.root / 'maintenance.json'
        nightly.write_text(json.dumps(app_backup.guard_config(self.config)))
        monthly.write_text(json.dumps(self.config))
        self.config['media']['services'] = ['jellyfin', 'sonarr']
        self.assertTrue(app_backup.refresh(self.config, logs.append, nightly))
        self.assertTrue(maintenance.refresh(self.config, logs.append, monthly))
        # Bazarr comes with Jellyfin and Sonarr (neko_common.media_services).
        self.assertEqual(json.loads(nightly.read_text())['media']['services'], ['jellyfin', 'sonarr', 'bazarr'])
        self.assertEqual(json.loads(monthly.read_text())['media']['services'], ['jellyfin', 'sonarr'])
        # Nothing changed: nothing written again.
        self.assertFalse(app_backup.refresh(self.config, logs.append, nightly))

    def test_a_backup_that_is_not_installed_stays_not_installed(self):
        self.assertFalse(app_backup.refresh(self.config, lambda m: None, self.root / 'missing.json'))
        self.assertFalse((self.root / 'missing.json').exists())

    def test_the_installer_refreshes_them_after_every_run(self):
        self.assertIn('app_backup', installer.REFRESHED)
        self.assertIn('maintenance', installer.REFRESHED)


class SteamLeftOpenTests(unittest.TestCase):
    """Steam's folders are marked, so a night Steam is open saves everything else."""

    def test_only_steam_folders_are_marked(self):
        from modules import host_backup

        config = json.loads((ROOT / 'config.json').read_text())
        user = mock.Mock(pw_uid=1000, pw_name='neko')
        steam = [Path('/home/neko/.local/share/Steam') / n for n in ('config', 'userdata', 'steamapps/compatdata')]
        with (
            mock.patch.object(host_backup, 'choose_user', return_value=user),
            mock.patch.object(host_backup, 'owned_home', return_value=Path('/home/neko')),
            mock.patch.object(host_backup, 'steam_paths', return_value=steam),
            mock.patch.object(host_backup.native_runtime, 'storage_config', return_value={}),
        ):
            rows = host_backup.guard(config)['host_backup']['sources']
        marked = [r['path'] for r in rows if r.get('steam')]
        self.assertEqual(marked, [str(p) for p in steam])
        self.assertTrue(any(r['path'] == '/etc/samba' and not r.get('steam') for r in rows))

    def test_the_runtime_leaves_steam_out_instead_of_failing(self):
        source = (ROOT / 'runtime/src/host_snapshot.rs').read_text()
        self.assertIn('copied_now(all, steam_out.is_some())', source)
        self.assertNotIn('fn idle(', source)


class TimezoneTests(unittest.TestCase):
    def test_a_copied_localtime_falls_back_to_etc_timezone(self):
        import neko_common

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'zoneinfo/Asia').mkdir(parents=True)
            (root / 'zoneinfo/Asia/Jerusalem').write_bytes(b'TZif2')
            (root / 'localtime').write_bytes(b'TZif2')  # a copy, not a link
            (root / 'timezone').write_text('Asia/Jerusalem\n')
            self.assertEqual(
                neko_common.local_timezone(root / 'localtime', root / 'timezone', root / 'zoneinfo'), 'Asia/Jerusalem'
            )
            (root / 'timezone').write_text('Mars/Olympus\n')  # not installed: not trusted
            self.assertIsNone(neko_common.local_timezone(root / 'localtime', root / 'timezone', root / 'zoneinfo'))
            (root / 'link').symlink_to(root / 'zoneinfo/Asia/Jerusalem')
            self.assertEqual(
                neko_common.local_timezone(root / 'link', root / 'missing', root / 'zoneinfo'), 'Asia/Jerusalem'
            )

    def test_one_word_zones_are_accepted(self):
        import neko_common

        for zone in ('Japan', 'CET', 'UTC', 'Europe/London', 'America/Argentina/Buenos_Aires'):
            self.assertTrue(neko_common.TIMEZONE_PATTERN.fullmatch(zone), zone)
        for zone in ('', '../etc', 'Europe/Lon don'):
            self.assertFalse(neko_common.TIMEZONE_PATTERN.fullmatch(zone), zone)


class UsbDriveSkipTests(unittest.TestCase):
    def test_enter_skips_for_now_as_offered(self):
        from modules import photo_backup

        inventory = {
            'blockdevices': [
                {
                    'name': 'sdd',
                    'type': 'disk',
                    'children': [
                        {'name': 'sdd1', 'type': 'part', 'uuid': 'usb-uuid-0001', 'fstype': 'ext4', 'mountpoint': None}
                    ],
                }
            ]
        }
        config = {'external_backup_mount': '/mnt/nekoserver-photos', 'storage': {}}
        self.assertIsNone(photo_backup.select_external(config, inventory, input_fn=lambda q: '', out_fn=lambda s: None))
        self.assertNotIn('external_backup_uuid', config.get('photos', {}))

        def eof(q):
            raise EOFError

        self.assertIsNone(photo_backup.select_external(config, inventory, input_fn=eof, out_fn=lambda s: None))


class ReasonsReachTheLogTests(unittest.TestCase):
    def test_a_failed_command_says_why(self):
        import neko_common

        with self.assertRaisesRegex(
            RuntimeError, r'Immich \(docker compose up\) did not work.*port is already allocated'
        ):
            neko_common.checked_run(
                ['sh', '-c', 'echo "port is already allocated" >&2; exit 1'], 10, 'Immich (docker compose up)'
            )
        self.assertEqual(neko_common.checked_run(['true'], 10).returncode, 0)

    def test_a_command_that_failed_with_check_true_says_its_own_words(self):
        import subprocess

        failed = subprocess.CalledProcessError(
            1,
            ['systemctl', 'enable', '--now', 'smbd.service'],
            stderr='Failed to enable unit: Unit file smbd.service does not exist.\n',
        )
        self.assertEqual(
            installer.failure_reason(failed),
            'systemctl enable --now smbd.service failed: Failed to enable unit: Unit file smbd.service does not exist.',
        )
        quiet = subprocess.CalledProcessError(2, ['docker', 'info'])  # output not captured
        self.assertEqual(installer.failure_reason(quiet), 'docker info failed (exit status 2, no details)')
        slow = subprocess.TimeoutExpired(['docker', 'compose', 'up'], 900)
        self.assertEqual(installer.failure_reason(slow), 'docker compose up did not finish within 900 seconds')

    def test_the_settings_file_keeps_its_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'my-config.json'
            path.write_text('{}')
            # Read from the file as {}; the run then sets "a" (only a change is saved).
            ctx = installer.Context({'a': 1}, lambda m: None, apply=True, config_path=path, saved={})
            chowned = []
            with (
                mock.patch('os.geteuid', return_value=0),
                mock.patch('os.chown', side_effect=lambda p, u, g, **kw: chowned.append((u, g))),
            ):
                ctx.persist_config()
            self.assertEqual(chowned, [(path.stat().st_uid, path.stat().st_gid)])
            self.assertEqual(json.loads(path.read_text()), {'a': 1})


if __name__ == '__main__':
    unittest.main()
