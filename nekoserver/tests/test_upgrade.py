"""upgrade.py: NekoServer upgraded from the dashboard. It downloads the release, checks it
is that release, runs its setup without questions and without a system update, checks
the result, and puts the previous release back when anything fails."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import datetime
import inspect
import io
import itertools
import json
import os
import shutil
import subprocess
import sys
import tarfile
import types
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import host  # noqa: E402
import storage_jobs  # noqa: E402
import upgrade  # noqa: E402
from neko_common import VERSION, Fact, hold_operation, release_name, release_rank  # noqa: E402

NEWER = 'v{}.{}.{}Beta'.format(*[n + (1 if i == 1 else 0) for i, n in enumerate(release_rank(VERSION)[:3])])
FINISHED = 'Finished: 2 of 3 steps done. Failed, waiting or not finished: 1.'  # the installer's last line


def release(tag, version=None, extra=None):
    """A release archive as GitHub serves it: one top folder with nekoserver/ inside."""
    buffer = io.BytesIO()
    top = 'NekoServer-All-' + tag.lstrip('v')
    version = version or release_name(upgrade.numbers(tag))
    files = {
        f'{top}/nekoserver/install.sh': b'#!/bin/bash\n',
        f'{top}/nekoserver/neko_common.py': f"VERSION = '{version}'\n".encode(),
        **(extra or {}),
    }
    with tarfile.open(fileobj=buffer, mode='w:gz') as bundle:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            bundle.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.data = self.dir / 'ssd'
        self.previous = self.data / 'installer/releases' / ('v' + VERSION)
        self.previous.mkdir(parents=True)
        (self.previous / 'install.sh').write_text('#!/bin/bash\n')
        (self.data / 'installer/state').mkdir(parents=True)
        self.state({'storage': 'success', 'photos': 'success', 'tailscale': 'needs_setup'})
        self.settings = self.dir / 'my-config.json'
        self.settings.write_text(json.dumps({'data_mount': str(self.data)}))
        self.journal = self.dir / 'etc/upgrade.json'
        self.said = []
        self.ran = []
        # The check after putting the previous release back (verify): what it answers,
        # and what it was asked.
        self.back_problem, self.verified = None, []
        self.units = self.dir / 'systemd'
        self.units.mkdir()
        patched = mock.patch.object(upgrade, 'UNITS', self.units)
        patched.start()
        self.addCleanup(patched.stop)
        # Docker, the package tools and the wait for a quiet computer (test_back_blockers.py).
        self.cleared = []
        for name, value in (
            ('names_now', lambda: ['neko-jellyfin/jellyfin']),
            ('clear', lambda before: self.cleared.append(before) or ['Something in the way was cleared']),
        ):
            stand_in = mock.patch.object(upgrade.back_blockers, name, value)
            stand_in.start()
            self.addCleanup(stand_in.stop)
        waits = mock.patch.object(upgrade, 'restart_pending', return_value=None)
        waits.start()
        self.addCleanup(waits.stop)
        for target, value in (
            ('verify', lambda config, tag, before: self.verified.append((tag, sorted(before))) or self.back_problem),
            ('settings_path', lambda p: Path(p)),
            ('owner', lambda config: 'neko'),
            ('MAINTENANCE_JOURNAL', str(self.dir / 'none.json')),
            ('MIGRATE_JOURNAL', self.dir / 'no-move.json'),
            ('OPERATION_LOCK', self.dir / 'operation.lock'),
            ('forget_failure', mock.Mock()),
        ):
            patcher = mock.patch.object(upgrade, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        drives = mock.patch.object(storage_jobs, 'STATE', self.dir / 'drives')
        drives.start()
        self.addCleanup(drives.stop)

    def state(self, steps):
        (self.data / 'installer/state/state.json').write_text(
            json.dumps({name: {'status': status} for name, status in steps.items()})
        )

    def cut_off(self, **saved):
        """An upgrade cut off while its setup ran: the record says "installing", and the
        installer recorded a step after it (it writes its state as each step starts)."""
        at = upgrade.record('installing', self.journal, **saved)['at']
        os.utime(self.data / upgrade.STEPS, (at + 1, at + 1))

    def setup(self, *codes):
        """Stand-in setup runs, answering with `codes` in turn (the new release, then the
        old, whose second try answers as its first unless given one more), each ending its log as the installer does (upgrade.setup_problem reads it)."""
        answers = itertools.chain(codes, itertools.repeat(codes[-1]) if codes else ())

        def run(project, settings, account, log_file):
            self.ran.append((Path(project).name, account, self.journal_phase()))
            self.installer_wrote(log_file, FINISHED)
            return next(answers)

        return run

    @staticmethod
    def installer_wrote(log_file, *lines):
        """Lines in setup's log as the installer writes them (a time stamp first)."""
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, 'a') as log:
            log.writelines(f'[2026-01-01T00:00:00+00:00] {line}\n' for line in lines)

    def journal_phase(self):
        return json.loads(self.journal.read_text())['phase'] if self.journal.exists() else None

    def upgrade(self, setup, check=lambda: None, payload=None, tag=NEWER, **more):
        return upgrade.upgrade(
            tag,
            self.settings,
            out=self.said.append,
            get=lambda url, what, limit, timeout: payload or release(tag),
            setup=setup,
            check=check,
            journal=self.journal,
            lock=self.dir / 'setup.lock',
            **more,
        )

    def test_a_beta_tag_is_read_either_way_it_is_written(self):
        """A tag such as v0.46.1-beta is still read as a release, whatever its spelling."""
        self.assertEqual(upgrade.numbers('v0.46.1-beta'), (0, 46, 1, 2, 0))
        self.assertEqual(upgrade.numbers('v0.46.1Beta'), (0, 46, 1, 2, 0))
        self.assertIsNone(upgrade.numbers('v0.46.1-bata'))
        # Tags without the "v" or with "Beta" count too. The runtime reads the same rule (updates.rs).
        self.assertEqual(upgrade.numbers('0.47.4-beta'), (0, 47, 4, 2, 0))
        self.assertEqual(upgrade.numbers('v0.47.0-Beta'), (0, 47, 0, 2, 0))
        # Numbered betas and release candidates rank in that order, before the release.
        ranks = [upgrade.numbers(t) for t in ('v2.0.0-beta.1', 'v2.0.0-beta.2', 'v2.0.0-rc.1', 'v2.0.0')]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(len(set(ranks)), 4)
        for typo in ('V0.47.4', 'v0.47', '0.47.4-beta x', 'v0.47.4beta2', 'v0.47.4\n'):
            self.assertIsNone(upgrade.numbers(typo), typo)
        self.assertIn('release_tag', (ROOT / 'runtime/src/updates.rs').read_text())

    def test_a_kept_copy_of_a_unit_is_not_a_service_behind(self):
        """A kept `.before-<time>` copy of a unit names an old release; counting it would fail
        every upgrade's check and every way back."""
        (self.units / 'nekoserver-gateway-lan.service').write_text(f'ExecStart=/usr/local/lib/x/v{VERSION}/y\n')
        (self.units / 'nekoserver-gateway-lan.service.before-20261104').write_text(
            'ExecStart=/usr/local/lib/x/v0.45.0/y\n'
        )
        self.assertEqual(upgrade.services_behind(VERSION, self.units), [])

    def test_going_back_removes_the_units_the_newer_release_added(self):
        """The older setup rewrites only its own units, so the way back must remove a unit the
        newer release added, or it keeps running the newer program."""
        (self.units / 'nekoserver-dashboard.service').write_text('old\n')
        added = self.units / 'nekoserver-foo.timer'

        def setup_adding(project, settings, account, log_file):
            if 'nekoserver' in str(project):
                added.write_text('ExecStart=/usr/local/lib/x/v9.9.9/y\n')
            return self.installer_wrote(log_file, 'START storage') or 2  # a step began

        ran = []

        def systemctl(argv, **k):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            self.upgrade(setup_adding)
        self.assertFalse(added.exists())
        self.assertTrue((self.units / 'nekoserver-dashboard.service').exists())
        self.assertIn(['systemctl', 'disable', '--now', 'nekoserver-foo.timer'], ran)

    def test_going_back_removes_a_folder_watch_and_timer_the_newer_release_added(self):
        """The newer release's streaming watch and its timer are switched off before their
        service and removed, so the older release keeps no watcher for a removed service."""
        (self.units / 'nekoserver-dashboard.service').write_text('old\n')
        added = [self.units / f'nekoserver-streaming-sync.{kind}' for kind in ('service', 'path', 'timer')]

        def setup_adding(project, settings, account, log_file):
            if 'nekoserver' in str(project):
                for unit in added:
                    unit.write_text('[Unit]\nDescription=NekoServer x\n')
            return self.installer_wrote(log_file, 'START storage') or 2  # a step began

        ran = []

        def systemctl(argv, **k):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            self.upgrade(setup_adding)
        for unit in added:
            self.assertFalse(unit.exists(), unit.name)
        off = [argv[3] for argv in ran if argv[:3] == ['systemctl', 'disable', '--now']]
        self.assertEqual(
            off,
            ['nekoserver-streaming-sync.path', 'nekoserver-streaming-sync.timer', 'nekoserver-streaming-sync.service'],
        )
        self.assertTrue((self.units / 'nekoserver-dashboard.service').exists())

    def test_a_newer_service_that_does_not_stop_keeps_the_way_back_from_passing(self):
        """A newer service that does not stop keeps its unit file and fails the way back, so
        the way back never claims success while that service still runs."""
        (self.units / 'nekoserver-dashboard.service').write_text('old\n')
        added = self.units / 'nekoserver-foo.service'

        def setup_adding(project, settings, account, log_file):
            if 'nekoserver' in str(project):
                added.write_text('ExecStart=/usr/local/lib/x/v9.9.9/y\n')
                return self.installer_wrote(log_file, 'START storage') or 2  # a step began
            return 0  # the older release's setup works

        def systemctl(argv, **k):
            return subprocess.CompletedProcess(argv, 1 if 'disable' in argv else 0, '', 'Failed to stop')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            code = self.upgrade(setup_adding)
        self.assertEqual(code, 2)
        self.assertTrue(added.exists())
        self.assertTrue(
            any('nekoserver-foo.service' in line and 'did not stop' in line for line in self.said), self.said
        )

    def test_the_older_setup_never_runs_beside_a_newer_service_still_at_work(self):
        """The way back stops the newer services before it runs the older setup, and does not
        run it at all while one of them still runs."""
        added = self.units / 'nekoserver-foo.service'
        ran = []

        def setup_adding(project, settings, account, log_file):
            ran.append(Path(project).name)
            if 'nekoserver' in str(project):
                added.write_text('ExecStart=/usr/local/lib/x/v9.9.9/y\n')
                return self.installer_wrote(log_file, 'START storage') or 2  # a step began
            return 0

        def systemctl(argv, **k):
            return subprocess.CompletedProcess(argv, 1 if 'disable' in argv else 0, '', 'Failed to stop')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            self.assertEqual(self.upgrade(setup_adding), 2)
        self.assertNotIn(self.previous.name, ran)  # only the newer release's setup ran
        self.assertEqual(self.journal_phase(), 'back_waits')  # it waits for you; resume tries again
        resume = f'run  sudo python3 {self.previous}/upgrade.py resume  to finish'
        self.assertTrue(any(resume in line for line in self.said), self.said)

    def test_setup_runs_the_profile_this_server_is_set_up_with(self):
        """An upgrade runs the profile this server was set up with, so it never adds apps a
        smaller installation does not have."""
        import installer

        profiles = {'full': ['storage', 'photos', 'nextcloud'], 'media': ['storage']}
        config = {'data_mount': str(self.data), 'profiles': profiles}
        modules = {name: {'object': None, 'deps': []} for name in ('storage', 'photos', 'nextcloud')}
        record = self.data / 'installer/state' / installer.PROFILE_FILE
        record.write_text(json.dumps({'format': installer.PROFILE_FORMAT, 'profile': 'media'}))
        self.assertEqual(upgrade.setup_profile(config, modules), 'media')
        record.write_text(json.dumps({'format': installer.PROFILE_FORMAT, 'profile': None}))
        self.assertIsNone(upgrade.setup_profile(config, modules))
        # No profile recorded (an older server): the smallest profile covering the steps done.
        record.unlink()
        self.state({'storage': 'success'})
        self.assertEqual(upgrade.setup_profile(config, modules), 'media')
        self.state({'storage': 'success', 'photos': 'success'})
        self.assertEqual(upgrade.setup_profile(config, modules), 'full')
        # And the command setup runs with it.
        self.settings.write_text(json.dumps(config))
        record.write_text(json.dumps({'format': installer.PROFILE_FORMAT, 'profile': 'media'}))
        project = self.dir / 'project'
        project.mkdir()
        seen = []
        upgrade.run_setup(
            project,
            self.settings,
            'neko',
            self.dir / 'log',
            run=lambda argv, **k: seen.append(argv) or mock.Mock(returncode=0),
        )
        self.assertEqual(seen[0][2:], ['--profile', 'media', '--apply'])
        record.write_text(json.dumps({'format': installer.PROFILE_FORMAT, 'profile': None}))
        upgrade.run_setup(
            project,
            self.settings,
            'neko',
            self.dir / 'log',
            run=lambda argv, **k: seen.append(argv) or mock.Mock(returncode=0),
        )
        self.assertEqual(seen[1][2:], ['--apply'])

    def test_a_finished_upgrade_leaves_only_its_newest_logs(self):
        """A finished upgrade removes its download, unpacked release and build folder, so they
        do not fill the SSD."""
        work = self.data / 'installer/upgrades'
        (work / 'v9.9.9/nekoserver/runtime/target').mkdir(parents=True)
        (work / 'v9.9.9.tar.gz').write_text('x')
        (work / 'mine.txt').write_text('someone\'s own')
        (work / 'elsewhere').mkdir()
        (work / 'v9.9.8').symlink_to(work / 'elsewhere')
        for n in range(12):
            log = work / f'v9.9.{n}.log'
            log.write_text('log')
            upgrade.os.utime(log, (1000 + n, 1000 + n))
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.journal.write_text('{}')
        self.assertEqual(upgrade.tidy(work, self.journal), [])  # unfinished: nothing goes
        self.journal.unlink()
        removed = upgrade.tidy(work, self.journal)
        self.assertIn('v9.9.9', removed)
        self.assertIn('v9.9.9.tar.gz', removed)
        self.assertFalse((work / 'v9.9.9').exists())
        self.assertEqual(sorted(p.name for p in work.glob('*.log')), sorted(f'v9.9.{n}.log' for n in range(2, 12)))
        self.assertTrue((work / 'mine.txt').exists())
        self.assertTrue((work / 'v9.9.8').is_symlink() and (work / 'elsewhere').is_dir())
        # A finished upgrade tidies by itself.
        (work / 'v9.9.9').mkdir()
        self.assertEqual(self.upgrade(self.setup(0)), 0)
        self.assertFalse((work / 'v9.9.9').exists())

    def test_a_template_unit_the_newer_release_added_is_switched_off_with_its_instances(self):
        """A template (x@.service) cannot be stopped by its own name: its instances are stopped
        by pattern, so the way back can pass and nothing of the newer release runs on."""
        (self.units / 'nekoserver-dashboard.service').write_text('old\n')
        added = self.units / 'nekoserver-foo@.service'

        def setup_adding(project, settings, account, log_file):
            if 'nekoserver' in str(project):
                added.write_text('ExecStart=/usr/local/lib/x/v9.9.9/y %i\n')
                return self.installer_wrote(log_file, 'START storage') or 2  # a step began
            return 0

        ran = []

        def systemctl(argv, **k):
            ran.append(argv)
            # systemd: a template's own name can't be stopped ("missing the instance name").
            refused = '--now' in argv and argv[-1].endswith('@.service')
            return subprocess.CompletedProcess(argv, 1 if refused else 0, '', '')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            code = self.upgrade(setup_adding)
        self.assertEqual(code, 1, self.said)
        self.assertFalse(added.exists())
        self.assertIn(['systemctl', 'stop', 'nekoserver-foo@*.service'], ran)

    def test_an_upgrade_waits_for_a_pending_restart(self):
        """Setup stops at once when a restart waits (exit 3), the older release's too, so an
        upgrade does not start until the restart is done."""
        with mock.patch.object(upgrade, 'restart_pending', return_value='This computer waits for a restart'):
            self.assertEqual(self.upgrade(self.setup(0)), 2)
        self.assertEqual(self.ran, [])
        self.assertFalse(self.journal.exists())
        self.assertIn('waits for a restart', self.said[-1])

    def unfinished_monthly_update(self, finished):
        """A monthly update left unfinished (its record there), and a stand-in for the
        newer release's  install.sh --finish-update  that finishes it, or not."""
        monthly = self.dir / 'maintenance-resume.json'
        monthly.write_text('{}')
        patched = mock.patch.object(upgrade, 'MAINTENANCE_JOURNAL', str(monthly))
        patched.start()
        self.addCleanup(patched.stop)
        asked = []

        def finish(argv, cwd, **kwargs):
            asked.append((argv[2:], Path(cwd).name, kwargs['env'].get('NEKOSERVER_KEEP_SYSTEM'), self.journal_phase()))
            if finished:
                monthly.unlink()
            return subprocess.CompletedProcess(argv, 0 if finished else 2)

        return finish, asked

    def test_an_unfinished_monthly_update_is_finished_by_the_newer_release_first(self):
        """1.2.4's monthly update could never finish (Byparr's health check), and the
        upgrade to the release with the fix was refused while it was unfinished: the
        server stayed stuck until --finish-update was run by hand (a real server, 1.2.8)."""
        finish, asked = self.unfinished_monthly_update(finished=True)
        downloads = []
        get = lambda url, what, limit, timeout: downloads.append(url) or release(NEWER)  # noqa: E731
        code = upgrade.upgrade(
            NEWER,
            self.settings,
            out=self.said.append,
            get=get,
            setup=self.setup(0),
            check=lambda: None,
            journal=self.journal,
            lock=self.dir / 'setup.lock',
            finish_run=finish,
        )
        self.assertEqual(code, 0)
        # Finished from the newer release's own folder, before the upgrade's record, so
        # app updates and the way back of the monthly update never wait for it.
        self.assertEqual(asked, [(['--finish-update'], 'nekoserver', '1', None)])
        self.assertEqual(self.ran, [('nekoserver', 'neko', 'installing')])
        self.assertEqual(len(downloads), 1)  # the same download goes on: its runtime is built once
        self.assertIn(f'NekoServer {NEWER} is installed and checked', self.said)
        # Both ways to install: a clone, and a folder without git.
        self.assertIn(f'git fetch --tags && git checkout {NEWER}', self.said[-1])
        self.assertIn(f'/releases/tag/{NEWER} and run  bash nekoserver-install.sh', self.said[-1])

    def test_a_monthly_update_the_newer_release_cannot_finish_stops_the_upgrade(self):
        from modules.maintenance import FINISHING

        finish, asked = self.unfinished_monthly_update(finished=False)

        def run(argv, cwd, **kwargs):
            for name in FINISHING:  # the newer release's finish points them at its runtime
                (self.units / name).write_text('ExecStart=/srv/installer/runtime/v99.0.0/neko\n')
            return finish(argv, cwd, **kwargs)

        self.assertEqual(self.upgrade(self.setup(0), finish_run=run), 2)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.ran, [])
        self.assertFalse(self.journal.exists())
        self.assertIn('could not be finished', self.said[-1])
        # A drive move (migrate.py) still sees this server run this release.
        self.assertEqual(upgrade.services_behind(VERSION, self.units), [])

    def test_a_setup_refused_after_the_finish_leaves_no_service_behind(self):
        """The newer release's finish points the services that finish a monthly update at
        its own runtime; its setup then refused (a package missing, say), those services
        do not make this server look like it runs another release."""
        from modules.maintenance import FINISHING

        finish, asked = self.unfinished_monthly_update(finished=True)
        for name in FINISHING:
            (self.units / name).write_text(f'ExecStart=/srv/installer/runtime/v{VERSION}/neko\n')

        def run(argv, cwd=None, **kwargs):
            if argv[0] == 'systemctl':
                asked.append(argv)
                return subprocess.CompletedProcess(argv, 0)
            for name in FINISHING:
                (self.units / name).write_text('ExecStart=/srv/installer/runtime/v99.0.0/neko\n')
            return finish(argv, cwd, **kwargs)

        def refused(project, settings, account, log_file):
            self.installer_wrote(log_file, 'This release needs a package this system does not have yet')
            return 4

        self.assertEqual(self.upgrade(refused, finish_run=run), 2)
        self.assertEqual(upgrade.services_behind(VERSION, self.units), [])
        self.assertIn(
            f'{NEWER} finished the app update that had stopped half way, and nothing else was changed', self.said[-1]
        )
        # Only setup run in a terminal can clear this refusal: it says so, with the command.
        self.assertIn('needs setup run in a terminal first', self.said[-1])
        self.assertIn('run  sudo bash install.sh  in a terminal', self.said[-1])

    def test_a_lock_taken_after_the_first_look_never_skips_the_finish(self):
        # The second look asked nothing_at_work again: a lock taken in between came first
        # in its answer, and the upgrade went on over the unfinished monthly update.
        finish, asked = self.unfinished_monthly_update(finished=True)
        looks = iter([None, (upgrade.SHARED_LOCK, 'The backups are at work')])
        with mock.patch.object(upgrade, 'work_at_hand', side_effect=lambda **kw: next(looks, None)):
            self.assertEqual(self.upgrade(self.setup(0), finish_run=finish), 0)
        self.assertEqual(len(asked), 1)

    def test_the_backups_lock_the_update_night_hands_over_is_waited_for(self):
        # The night lets go of it once this run holds the operation lock; a backup taking it
        # then gives way. A backup still holding it after a minute refuses the upgrade.
        held = (upgrade.SHARED_LOCK, upgrade.SHARED_LOCK_HELD)
        for looks, refused in (([held, held, None], False), ([held] * 20, True)):
            with self.subTest(refused=refused):
                answers = iter(looks)
                with (
                    mock.patch.object(upgrade, 'room_short', return_value=None),
                    mock.patch.object(upgrade, 'restart_pending', return_value=None),
                    mock.patch.object(upgrade, 'work_at_hand', side_effect=lambda **kw: next(answers)),
                    mock.patch.object(upgrade.time, 'sleep') as slept,
                ):
                    reason = upgrade.refusal_before_start(NEWER, {}, None, None, None)
                self.assertEqual(reason is not None, refused)
                self.assertEqual(slept.call_count, 12 if refused else 2)

    def test_the_backups_lock_is_waited_for_by_its_code_not_its_words(self):
        """What holds the upgrade back is told by a code: other words for the backups' lock
        are still waited for, a minute at most."""
        answers = iter([(upgrade.SHARED_LOCK, 'Made-up words for the backups at work')] * 2 + [None])
        with (
            mock.patch.object(upgrade, 'room_short', return_value=None),
            mock.patch.object(upgrade, 'restart_pending', return_value=None),
            mock.patch.object(upgrade, 'work_at_hand', side_effect=lambda **kw: next(answers)),
            mock.patch.object(upgrade.time, 'sleep') as slept,
        ):
            self.assertIsNone(upgrade.refusal_before_start(NEWER, {}, None, None, None))
        self.assertEqual(slept.call_count, 2)

    def test_the_backups_lock_held_is_said_in_its_words_and_named_by_its_code(self):
        import fcntl

        with tempfile.TemporaryDirectory() as folder, open(Path(folder) / 'recovery.lock', 'a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            free = Path(folder) / 'setup.lock'
            with (
                mock.patch.object(upgrade, 'MIGRATE_JOURNAL', Path(folder) / 'migrate.json'),
                mock.patch.object(upgrade.storage_jobs, 'STATE', Path(folder)),
            ):
                looks = dict(lock=free, journal=Path(folder) / 'j', recovery=Path(folder) / 'recovery.lock')
                found = upgrade.work_at_hand(**looks, monthly=False)
                said = upgrade.nothing_at_work(**looks, monthly=False)
        self.assertEqual(found, (upgrade.SHARED_LOCK, upgrade.SHARED_LOCK_HELD))
        self.assertEqual(said, upgrade.SHARED_LOCK_HELD)

    def test_setup_at_work_is_waited_for_before_a_monthly_update_is_finished(self):
        finish, asked = self.unfinished_monthly_update(finished=True)
        with mock.patch.object(upgrade, 'restart_pending', return_value='This computer waits for a restart'):
            self.assertEqual(self.upgrade(self.setup(0), finish_run=finish), 2)
        self.assertEqual(asked, [])

    def test_a_good_release_is_set_up_and_checked(self):
        self.assertEqual(self.upgrade(self.setup(1)), 0)  # 1: a step still waits for you
        self.assertEqual(self.ran, [('nekoserver', 'neko', 'installing')])
        self.assertFalse(self.journal.exists())
        self.assertIn(f'NekoServer {NEWER} is installed and checked', self.said)

    def test_a_failed_setup_or_check_puts_the_release_you_had_back(self):
        self.assertEqual(self.upgrade(self.setup(2, 0)), 1)
        self.assertEqual([r[0] for r in self.ran], ['nekoserver', 'v' + VERSION])
        self.assertEqual(self.ran[1][2], 'going_back')
        self.assertFalse(self.journal.exists())
        self.ran.clear()
        self.assertEqual(self.upgrade(self.setup(0, 0), check=lambda: 'the dashboard does not answer'), 1)
        self.assertIn('the dashboard does not answer', ' '.join(self.said))
        # The last line is the one the dashboard shows: what happened, why, and how the server is now.
        self.assertEqual(
            self.said[-1],
            f'The upgrade to {NEWER} was not installed: this server went back to {VERSION} and passed its check. '
            "Try the upgrade again when you're ready; this note goes away once one succeeds. "
            'The upgrade did not pass: the dashboard does not answer',
        )
        # Putting it back failing too: it says what to run, and keeps the record.
        self.ran.clear()
        self.assertEqual(self.upgrade(self.setup(2, 2)), 2)
        self.assertTrue(self.journal.exists())
        self.assertIn(f'run  sudo bash {self.previous}/install.sh  (', self.said[-1])

    def test_a_failed_step_and_a_refusal_by_install_sh_are_failed_setups(self):
        """Exit code 1 can mean a step that only waits for you, a failed step (older releases)
        or install.sh refusing before the installer ran (the setup lock, its preflight). The
        log tells them apart: the installer's FAILED lines, and its Finished line, which a
        refusal never reaches."""
        import installer

        log_file = self.data / 'installer/upgrades/test.log'
        log_file.parent.mkdir()

        def problem(code, *lines):
            def run(project, settings, account, log):
                with open(log, 'a') as written:
                    written.write('\n'.join(lines) + '\n')
                return code

            return upgrade.setup_problem(run, self.previous, self.settings, 'neko', log_file)

        stamped = '[2026-01-01T00:00:00+00:00] '
        failed_photos = stamped + 'FAILED photos: the compose file is wrong'
        self.assertIsNone(problem(0, stamped + FINISHED))
        self.assertIsNone(problem(installer.WAITING, stamped + 'NEEDS SETUP tailscale: Sign in', stamped + FINISHED))
        found = problem(installer.STEP_FAILED, failed_photos, stamped + FINISHED)
        self.assertIn('FAILED photos: the compose file is wrong', found)
        self.assertTrue(found.startswith('its setup ended with a failed step'), found)
        # An older release ends with 1 for a failed step as well: its log says so.
        self.assertIn('FAILED photos', problem(1, failed_photos, stamped + FINISHED))
        # install.sh's own refusal: no installer line at all; its last words are the reason.
        refused = 'Another NekoServer setup is running. Let it finish, then run  sudo bash install.sh  again.'
        found = problem(1, refused)
        self.assertIn(refused, found)
        self.assertTrue(found.startswith('its setup stopped before any step ran'), found)
        restart = 'Restart the PC now (sudo reboot), then run  sudo bash install.sh  again.'
        self.assertTrue(problem(3, restart).startswith(upgrade.REFUSED + ' (' + restart))
        # The installer itself stopped after a step began: not a refusal.
        self.assertIn('exit code 1', problem(1, stamped + 'START photos', 'Traceback'))
        # Only what this run wrote counts: the failed step above belongs to an earlier run.
        self.assertIsNone(problem(installer.WAITING, stamped + FINISHED))

    def refused_for_a_terminal(self, code, line):
        """The upgrade's report after the new release's setup refused with `code` and `line`
        (install.sh's or the installer's last words): whether the update night tries it again."""

        def refused(project, settings, account, log_file):
            with open(log_file, 'a') as log:
                log.write(line + '\n')
            return code

        self.assertEqual(self.upgrade(refused), 2)
        row = upgrade.ended_report({'finished_at': 1}, 2, self.said[-1], self.journal)
        return row['nothing_changed']

    def test_a_refusal_only_a_terminal_clears_is_not_tried_again_whatever_its_words(self):
        """install.sh ends with NEEDS_TERMINAL (4) when only a run in a terminal can set the
        release up (Arch's new packages, openSUSE's Python): known by that code."""
        self.assertIs(self.refused_for_a_terminal(4, 'Made-up words: run setup in a terminal'), False)

    def test_an_older_releases_refusal_for_a_terminal_is_known_by_its_frozen_words(self):
        """host.py's sentence, as 2.0.0-rc.13 and earlier end setup with it (exit code 2)."""
        words = (
            'ERROR: NekoServer needs packages this system does not have yet (samba). On Arch new packages come only '
            'with a full system update, which the dashboard never does. Run  sudo bash install.sh  in a terminal: it '
            'updates the system first.'
        )
        self.assertIs(self.refused_for_a_terminal(2, words), False)
        self.assertIs(self.refused_for_a_terminal(1, 'Another NekoServer setup is running.'), True)

    def test_a_setup_refused_before_any_step_ran_changes_nothing_and_runs_no_older_setup(self):
        """The new release's install.sh refused (a restart waiting): nothing was changed, so
        the older setup is not run, and the record goes."""
        restart = 'Restart the PC now (sudo reboot), then run  sudo bash install.sh  again.'

        def refused(project, settings, account, log_file):
            self.ran.append(Path(project).name)
            Path(log_file).write_text(restart + '\n')
            return 3

        self.assertEqual(self.upgrade(refused), 2)
        self.assertEqual(self.ran, ['nekoserver'])
        self.assertFalse(self.journal.exists())
        self.assertIn('Nothing was changed; this server stays on ' + VERSION, self.said[-1])

    def test_a_new_step_that_failed_puts_the_release_you_had_back(self):
        """A failed step that is new in the release puts the previous release back, although
        the check after the upgrade looks only at the steps done before it."""
        import installer

        answers = iter([(installer.STEP_FAILED, 'FAILED shows: the image could not be pulled'), (0,)])

        def run(project, settings, account, log_file):
            code, *lines = next(answers)
            self.installer_wrote(log_file, *lines, FINISHED)
            self.ran.append(Path(project).name)
            return code

        self.assertEqual(self.upgrade(run), 1)
        self.assertEqual(self.ran, ['nekoserver', 'v' + VERSION])
        self.assertIn('FAILED shows: the image could not be pulled', ' '.join(self.said))
        self.assertEqual(self.verified, [('v' + VERSION, ['photos', 'storage'])])  # only the way back was checked
        self.assertFalse(self.journal.exists())

    def test_the_old_release_guard_lets_the_way_back_run_its_setup(self):
        """An upgrade that wrote its unit files and then failed leaves the services pointing at
        the newer runtime. install.sh's old-release guard must still let the way back run the
        previous release's setup, or the record stays open with everything waiting."""
        import io

        import capabilities

        runtime = self.data / 'installer/runtime'
        newer = NEWER.removesuffix('Beta')  # the runtime's copies are named by number alone
        for name in ('v' + VERSION, newer):
            (runtime / name).mkdir(parents=True)
        (self.units / 'nekoserver-dashboard.service').write_text(
            f'ExecStart={runtime}/{newer}/nekoserver-runtime serve\n'
        )
        (self.previous / 'my-config.json').write_text(json.dumps({'data_mount': str(self.data)}))
        guard = []
        answers = iter([2])  # the newer release's setup fails after it wrote its units

        def setup(project, settings, account, log_file):
            code = next(answers, None)
            if code is None:  # the way back: install.sh's own guard, as it runs in that folder
                out = io.StringIO()
                code = capabilities.preflight([], out, root=project, units=self.units, journal=self.journal)
                guard.append(out.getvalue())
            self.ran.append((Path(project).name, account, self.journal_phase()))
            self.installer_wrote(log_file, 'START storage')
            return code

        self.assertEqual(self.upgrade(setup), 1)
        self.assertEqual([r[0] for r in self.ran], ['nekoserver', 'v' + VERSION])
        self.assertEqual(guard, [''], 'the guard let the way back run')
        self.assertFalse(self.journal.exists())
        # A person's own setup from a downloaded folder is still stopped: with no record,
        # and with a record that names the SSD copy being put back.
        download = self.dir / 'download'
        download.mkdir()
        (download / 'my-config.json').write_text(json.dumps({'data_mount': str(self.data)}))
        out = io.StringIO()
        self.assertEqual(capabilities.preflight([], out, root=download, units=self.units, journal=self.journal), 1)
        self.assertIn('this server already runs', out.getvalue())
        record = {'format': 'neko-upgrade-v1', 'phase': 'going_back', 'previous': str(self.previous)}
        self.journal.write_text(json.dumps(record))
        self.assertEqual(
            capabilities.preflight([], io.StringIO(), root=download, units=self.units, journal=self.journal), 1
        )
        self.assertEqual(
            capabilities.preflight([], io.StringIO(), root=self.previous, units=self.units, journal=self.journal), 0
        )
        # A way back that waits for a restart is finished by that setup too.
        self.journal.write_text(json.dumps({**record, 'phase': 'back_waits'}))
        self.assertEqual(
            capabilities.preflight([], io.StringIO(), root=self.previous, units=self.units, journal=self.journal), 0
        )
        # A record from a download that was cut off never lifts the guard.
        self.journal.write_text(json.dumps({**record, 'phase': 'downloading'}))
        self.assertEqual(
            capabilities.preflight([], io.StringIO(), root=self.previous, units=self.units, journal=self.journal), 1
        )

    def test_a_copy_hidden_when_the_power_was_cut_is_put_back(self):
        """A 1.2 release's way back hides the newer runtime copy behind a link at its own
        name; show_hidden gives it the name back and leaves every other copy alone."""
        runtime = self.data / 'installer/runtime'
        newer = NEWER.removesuffix('Beta')
        aside = runtime / ('.' + newer + upgrade.HIDDEN)
        aside.mkdir(parents=True)
        (runtime / newer).symlink_to(aside.name)
        (runtime / ('v' + VERSION)).mkdir()
        upgrade.show_hidden(runtime)
        self.assertTrue((runtime / newer).is_dir() and not (runtime / newer).is_symlink())
        self.assertFalse(aside.exists())
        self.assertEqual(sorted(p.name for p in runtime.iterdir()), sorted(['v' + VERSION, newer]))

    def test_a_setup_that_runs_out_of_time_is_put_back_at_once(self):
        def timed_out(project, settings, account, log_file):
            self.ran.append((Path(project).name, account, self.journal_phase()))
            if len(self.ran) == 1:
                raise subprocess.TimeoutExpired('install.sh', 6 * 3600)
            return 0

        self.assertEqual(self.upgrade(timed_out), 1)
        self.assertEqual([r[0] for r in self.ran], ['nekoserver', 'v' + VERSION])
        self.assertIn('more than six hours', ' '.join(self.said))
        self.assertFalse(self.journal.exists())

        # The way back failing the same way keeps the record, with why.
        def never_starts(project, settings, account, log_file):
            raise OSError('bash is not there')

        self.assertEqual(self.upgrade(never_starts), 2)
        saved = json.loads(self.journal.read_text())
        self.assertEqual((saved['phase'], 'bash is not there' in saved['problem']), ('back_failed', True))

    def test_opensuse_python_repair_never_updates_the_system_during_an_upgrade(self):
        script = (ROOT / 'install.sh').read_text()
        block = ''.join(
            script[script.index(f'\n{name}() {{') : script.index('\n}\n', script.index(f'\n{name}() {{')) + 3]
            for name in ('python_parts_load', 'update_suse_python')
        )
        start = script.index('if "$apply" && [[ "$family" == suse ]] && ! python_parts_load')
        block += script[start : script.index('\nfi\n', start) + 4]
        bin_dir = self.dir / 'bin'
        bin_dir.mkdir()
        for name, body in (('python3', 'exit 1'), ('zypper', 'echo zypper "$@" >> "$CALLS"')):
            (bin_dir / name).write_text('#!/bin/sh\n' + body + '\n')
            (bin_dir / name).chmod(0o755)
        calls = self.dir / 'calls'
        program = 'zypper_run() { zypper "$@"; }\napply=true\nfamily=suse\nID=opensuse-leap\n' + block + '\n'

        def run(**more):
            env = {'PATH': f'{bin_dir}:/usr/bin:/bin', 'CALLS': str(calls), **more}
            return subprocess.run(['bash', '-c', program], env=env, capture_output=True, text=True, check=False)

        kept = run(NEKOSERVER_KEEP_SYSTEM='1')
        self.assertEqual(kept.returncode, 4)
        self.assertIn('does not update the system', kept.stderr)
        self.assertFalse(calls.exists())  # zypper never ran
        # Setup started by hand still brings Leap up to date.
        run()
        self.assertIn('zypper update --no-recommends', calls.read_text())

    def test_a_download_or_check_cut_off_part_way_never_leaves_the_record_behind(self):
        # A short archive (EOFError) or a connection closed early (IncompleteRead) ends the
        # upgrade cleanly and removes its record; a record left behind would keep app updates
        # and the monthly check waiting until the next restart.
        import http.client

        # Nothing was changed (2), never "put back" (1): the update night tries it again.
        for error in (
            EOFError('Compressed file ended before the end-of-stream marker was reached'),
            http.client.IncompleteRead(b'x', 10),
        ):
            with self.subTest(type(error).__name__), mock.patch.object(upgrade, 'download', side_effect=error):
                self.said.clear()
                self.assertEqual(self.upgrade(self.setup(0)), 2)
                self.assertFalse(self.journal.exists())
                self.assertIn('this server stays on', self.said[-1])

        # A check that fails itself is a failed check: the release you had is put back.
        def broken():
            raise http.client.BadStatusLine('half a reply')

        self.assertEqual(self.upgrade(self.setup(0, 0), check=broken), 1)
        self.assertIn('the check could not be made', ' '.join(self.said))
        self.assertFalse(self.journal.exists())

    def test_a_download_that_does_not_fit_on_the_ssd_says_so(self):
        # A nearly full SSD: the message names the drive and what to do, never "[Errno 28]".
        import errno

        full = OSError(errno.ENOSPC, 'No space left on device')
        with mock.patch.object(upgrade, 'download', side_effect=full):
            self.assertEqual(self.upgrade(self.setup(0)), 2)
        self.assertFalse(self.journal.exists())
        said = self.said[-1]
        self.assertIn('The apps drive is full, so the download of', said)
        self.assertIn('Make room on the apps drive, then start the upgrade again', said)
        self.assertNotIn('Errno', said)

    def test_a_download_that_is_not_that_release_changes_nothing(self):
        for payload in (release(NEWER, version='0.0.1'), b'not an archive', release('v0.0.1Beta')):
            with self.subTest(payload=payload[:20]):
                self.said.clear()
                self.assertEqual(self.upgrade(self.setup(), payload=payload), 2)
                self.assertFalse(self.journal.exists())
                self.assertIn('this server stays on ' + VERSION, self.said[-1])
        self.assertEqual(self.ran, [])
        # A link out of the folder is refused by the unpacking itself.
        bad = io.BytesIO()
        with tarfile.open(fileobj=bad, mode='w:gz') as bundle:
            info = tarfile.TarInfo('NekoServer-All-x/escape')
            info.type, info.linkname = tarfile.SYMTYPE, '/etc/passwd'
            bundle.addfile(info)
        self.assertEqual(self.upgrade(self.setup(), payload=bad.getvalue()), 2)

    def test_a_python_without_extraction_filters_unpacks_and_refuses_the_same(self):
        # Python 3.11.0 to 3.11.3 (Debian 12 has 3.11.2) has no tarfile extraction filters.
        # Such a Python is stood in for here: the upgrade must still unpack and refuse the same.
        plain = tarfile.TarFile.extractall

        def without_filter(bundle, path='.', members=None, *, numeric_owner=False, **more):
            if more:
                raise TypeError(f"TarFile.extractall() got an unexpected keyword argument '{next(iter(more))}'")
            return plain(bundle, path, members, numeric_owner=numeric_owner)

        # The filters are hidden from upgrade.py's view of tarfile only: tarfile itself uses
        # data_filter by default from Python 3.14, so taking it out of the module breaks it.
        old_tarfile = types.ModuleType('tarfile')
        old_tarfile.__dict__.update(
            {name: value for name, value in vars(tarfile).items() if name not in ('data_filter', 'FilterError')}
        )
        with (
            mock.patch.object(upgrade, 'tarfile', old_tarfile),
            mock.patch.object(tarfile.TarFile, 'extractall', without_filter),
        ):
            self.assertEqual(self.upgrade(self.setup(1)), 0)
            self.assertIn(f'NekoServer {NEWER} is installed and checked', self.said)
            for name, kind, link in (
                ('NekoServer-All-x/escape', tarfile.SYMTYPE, '/etc/passwd'),
                ('NekoServer-All-x/../outside', tarfile.REGTYPE, ''),
                ('/NekoServer-All-x/absolute', tarfile.REGTYPE, ''),
                ('NekoServer-All-x/device', tarfile.CHRTYPE, ''),
            ):
                with self.subTest(name):
                    bad = io.BytesIO()
                    with tarfile.open(fileobj=bad, mode='w:gz') as bundle:
                        info = tarfile.TarInfo(name)
                        info.type, info.linkname = kind, link
                        bundle.addfile(info)
                    self.said.clear()
                    self.assertEqual(self.upgrade(self.setup(), payload=bad.getvalue()), 2)
                    self.assertIn('not a NekoServer release', ' '.join(self.said))
                    self.assertEqual(list(self.dir.rglob('outside')), [])

    def test_a_cut_off_or_damaged_download_is_said_in_plain_words(self):
        # A download cut half-way, an HTML page or nothing at all: one plain sentence, never
        # tarfile's ReadError list or "IncompleteRead(...)".
        import http.client

        whole = release(NEWER)

        def closed(*args, **kwargs):
            raise http.client.IncompleteRead(whole[:100])

        for name, get in (
            ('half', lambda *a, **k: whole[: len(whole) // 2]),
            ('html', lambda *a, **k: b'<html>Not here</html>'),
            ('empty', lambda *a, **k: b''),
            ('closed', closed),
        ):
            with self.subTest(name):
                with self.assertRaises(RuntimeError) as said:
                    upgrade.download(NEWER, self.dir / 'work', get)
                self.assertIn('was cut off or is damaged', str(said.exception))
                self.assertNotIn('ReadError', str(said.exception))
                self.assertNotIn('\n', str(said.exception))

    def test_nothing_starts_while_something_else_is_at_work_or_for_an_older_release(self):
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text('{}')
        self.assertEqual(self.upgrade(self.setup()), 2)
        self.assertIn('already at work', self.said[-1])
        self.journal.unlink()
        (self.dir / 'none.json').write_text('{}')  # an app update not finished
        self.assertEqual(self.upgrade(self.setup()), 2)
        (self.dir / 'none.json').unlink()
        (self.dir / 'drives').mkdir()
        (self.dir / 'drives/journal.json').write_text('{}')  # a Drives page change cut off
        self.assertEqual(self.upgrade(self.setup()), 2)
        self.assertIn('Drives page is not finished', self.said[-1])
        (self.dir / 'drives/journal.json').unlink()
        self.assertEqual(self.upgrade(self.setup(), tag='v0.0.1Beta'), 2)
        self.assertEqual(self.upgrade(self.setup(), tag='v9.9.9Bata'), 2)
        self.assertEqual(self.ran, [])

    def test_step_records_read_nothing_from_a_missing_or_damaged_state(self):
        """The one reader of setup's step records (Add apps needs whole records, the upgrade
        their status): a missing, damaged or odd file is no record at all."""
        config = {'data_mount': str(self.data)}
        state = self.data / 'installer/state/state.json'
        state.write_text(json.dumps({'tv': {'status': 'running', 'reason': 'r'}, 'odd': 'x'}))
        self.assertEqual(upgrade.step_records(config), {'tv': {'status': 'running', 'reason': 'r'}})
        self.assertEqual(upgrade.step_states(config), {'tv': 'running'})
        for text in ('', '{not json', '["tv"]'):
            state.write_text(text)
            self.assertEqual(upgrade.step_records(config), {})
        state.unlink()
        self.assertEqual(upgrade.step_states(config), {})
        self.assertEqual(upgrade.step_records({}), {})

    def test_the_check_finds_a_step_that_stopped_working(self):
        # The status looked for must be the one the installer writes, or no lost step is found.
        self.assertEqual(upgrade.DONE, 'success')
        self.assertIn("complete_status = 'success' if args.apply", (ROOT / 'installer.py').read_text())
        before = upgrade.steps_done({'data_mount': str(self.data)})
        self.assertEqual(before, {'storage', 'photos'})
        self.state({'storage': 'success', 'photos': 'failed', 'tailscale': 'needs_setup'})
        wanted = release_name(upgrade.numbers(NEWER))
        config = {'data_mount': str(self.data)}
        answers = lambda v: wanted  # noqa: E731
        found = upgrade.works_on(config, NEWER, before, answers, lambda v: [])
        self.assertIn('photos', found)
        self.state({'storage': 'success', 'photos': 'success'})
        self.assertIsNone(upgrade.works_on(config, NEWER, before, answers, lambda v: []))
        # A step that now only waits for you (Tailscale signed out, a step waiting on it) is not lost.
        self.state({'storage': 'needs_setup', 'photos': 'blocked'})
        self.assertIsNone(upgrade.works_on(config, NEWER, before, answers, lambda v: []))
        self.assertIn('dashboard', upgrade.works_on(config, NEWER, before, lambda v: VERSION, lambda v: []))
        behind = upgrade.works_on(config, NEWER, before, answers, lambda v: ['nekoserver-app-backup.service'])
        self.assertIn('nekoserver-app-backup.service', behind)

    def test_putting_the_release_back_is_checked_before_it_is_called_done(self):
        # Its setup ends with 1 and its log says a step only waits for you: the check decides.
        self.back_problem = 'these steps worked before and do not now: photos'
        self.assertEqual(self.upgrade(self.setup(2, 1)), 2)
        self.assertTrue(self.journal.exists())  # app updates and the monthly check keep waiting
        self.assertIn('was tried 2 times and failed too', self.said[-1])
        self.assertIn('Why: these steps worked before and do not now: photos.', self.said[-1])
        # Both failed: a command an ordinary account can paste, which cannot open that folder.
        self.assertIn(f'run  sudo bash {self.previous}/install.sh  (', self.said[-1])
        # The check is of the previous release, against the steps that worked before.
        self.assertEqual(self.verified[-1], ('v' + VERSION, ['photos', 'storage']))
        self.journal.unlink()
        self.back_problem = None
        self.assertEqual(self.upgrade(self.setup(2, 1)), 1)
        self.assertFalse(self.journal.exists())
        self.assertIn('passed its check', self.said[-1])
        # After a restart too, with the steps the upgrade noted before it began.
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(1), self.journal), 2)
        self.assertEqual(self.verified[-1], ('v' + VERSION, ['storage']))
        self.assertTrue(self.journal.exists())

    def test_the_dashboard_is_asked_on_the_port_that_release_uses(self):
        config = {'data_mount': str(self.data), 'dashboard': {'port': 8787}}
        kept = self.data / 'installer/releases' / ('v' + VERSION) / 'config.json'
        kept.write_text(json.dumps({'dashboard': {'port': 8790}}))  # setup found 8787 taken
        self.assertEqual(upgrade.dashboard_port_of(config, VERSION), 8790)
        self.assertEqual(upgrade.dashboard_port_of(config, '9.9.9'), 8787)  # no copy kept: the settings
        self.assertEqual(upgrade.dashboard_port_of({'data_mount': str(self.data)}, '9.9.9'), 8787)

    def test_every_installed_service_must_run_the_new_release(self):
        units = self.dir / 'units'
        units.mkdir()
        (units / 'nekoserver-dashboard.service').write_text('ExecStart=/usr/local/lib/nekoserver-dashboard/v1.2.3/x\n')
        (units / 'nekoserver-app-backup.service').write_text(
            'ExecStart=/srv/n/installer/runtime/v1.2.2/x app-snapshot\n'
        )
        (units / 'nekoserver-heartbeat.timer').write_text('[Timer]\nOnCalendar=hourly\n')  # no release in it
        (units / 'docker.service').write_text('ExecStart=/v0.0.1/dockerd\n')  # not NekoServer's
        self.assertEqual(upgrade.services_behind('1.2.3', units), ['nekoserver-app-backup.service'])
        self.assertEqual(upgrade.services_behind('1.2.2', units), ['nekoserver-dashboard.service'])

    def test_the_upgrade_folder_is_tidied_when_the_way_back_removed_the_settings(self):
        """upgrade.py resume runs from the newer release's copy on the SSD, and the previous
        release's setup may remove that copy and its settings file. The tidy after it must
        still clear the download and the build folder from installer/upgrades."""
        work = self.data / upgrade.UPGRADES
        leftover = work / NEWER / 'NekoServer-All' / 'nekoserver'
        leftover.mkdir(parents=True)
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])

        def setup(project, settings, account, log_file):
            self.ran.append(Path(project).name)
            Path(self.settings).unlink()  # the previous release's cleanup removed the newer copy
            return 0

        self.assertEqual(upgrade.resume(self.settings, self.said.append, setup, self.journal), 1)
        self.assertFalse(any('could not be tidied' in line for line in self.said), self.said)
        self.assertFalse((work / NEWER).exists())

    def test_a_cut_off_upgrade_is_put_right_at_the_next_start(self):
        upgrade.record('downloading', self.journal, to=NEWER, previous=str(self.previous))
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 2)
        self.assertFalse(self.journal.exists())
        # Cut off while install.sh still fetched or compiled the program: no step was recorded
        # since, so nothing was set up, and the older setup is not run.
        at = upgrade.record('installing', self.journal, to=NEWER, previous=str(self.previous))['at']
        os.utime(self.data / upgrade.STEPS, (at - 5, at - 5))
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 2)
        self.assertEqual((self.ran, self.journal.exists()), ([], False))
        self.assertIn(f'The upgrade to {NEWER} was cut off before its setup began', self.said[-1])
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual(self.ran[-1][0], 'v' + VERSION)
        self.assertFalse(self.journal.exists())
        # The last line is the one the dashboard shows: it says what was put right.
        self.assertEqual(
            self.said[-1],
            f'The upgrade to {NEWER} was not installed: this server went back to {VERSION} and passed its check. '
            "Try the upgrade again when you're ready; this note goes away once one succeeds. "
            'The upgrade was cut off before it was checked',
        )
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 0)

    def test_a_step_that_failed_before_the_upgrade_fails_neither_the_upgrade_nor_the_way_back(self):
        """A step already failing before the upgrade (phone alerts, an outside site down)
        failing again is not the release's doing: the upgrade passes, and a way back put in
        motion by another failure passes too, instead of leaving the server needing you. A
        step only cut off before (left "running") failing in the new release does count."""
        import installer

        self.state({'storage': 'success', 'notifications': 'failed', 'shows': 'running'})
        alerts = (installer.STEP_FAILED, 'FAILED notifications: the push site does not answer')

        def run(*answers):
            answers = iter(answers)

            def setup(project, settings, account, log_file):
                code, *lines = next(answers)
                self.installer_wrote(log_file, *lines, FINISHED)
                return code

            return setup

        self.assertEqual(self.upgrade(run(alerts)), 0)
        new_step = (installer.STEP_FAILED, 'FAILED shows: the image could not be pulled', alerts[1])
        self.assertEqual(self.upgrade(run(new_step, alerts)), 1)
        self.assertFalse(self.journal.exists())
        # The previous release failing that cut-off step again does not fail the way back.
        self.assertEqual(self.upgrade(run(new_step, new_step)), 1)
        self.assertFalse(self.journal.exists())
        # A step only a newer release has, failed and put back, failing again counts.
        self.state({'storage': 'success', 'notifications': 'failed', 'foo': 'failed'})
        newer_step = (installer.STEP_FAILED, 'FAILED foo: it does not work', alerts[1])
        self.assertEqual(self.upgrade(run(newer_step, alerts)), 1)
        # At a start, an open record leaves that step out of the unfinished ones too.
        self.state({'storage': 'success', 'notifications': 'failed'})
        upgrade.record(
            'back_failed', self.journal, to='v' + VERSION, previous=str(self.previous), failing=['notifications']
        )
        self.assertEqual(upgrade.resume(self.settings, self.said.append, run(), self.journal), 0)

    def test_a_step_waiting_before_the_upgrade_fails_neither_the_upgrade_nor_the_way_back(self):
        """Tailscale signed out before the upgrade (its steps waiting for you), signed in
        again meanwhile: its step now runs for real and may fail for reasons of its own.
        That is no more the release's doing than a step that failed before."""
        import installer

        self.state({'storage': 'success', 'tailscale': 'needs_setup', 'gateway_tailnet': 'blocked'})
        tailnet = (installer.STEP_FAILED, 'FAILED tailscale: the certificate request timed out')

        def run(*answers):
            answers = iter(answers)

            def setup(project, settings, account, log_file):
                code, *lines = next(answers)
                self.installer_wrote(log_file, *lines, FINISHED)
                return code

            return setup

        self.assertEqual(self.upgrade(run(tailnet)), 0)
        other = (installer.STEP_FAILED, 'FAILED storage: the drive is full', tailnet[1])
        self.assertEqual(self.upgrade(run(other, tailnet)), 1)
        self.assertFalse(self.journal.exists())

    def test_the_log_is_named_by_a_release_tag_only_and_stays_in_the_upgrades_folder(self):
        """The record's `to` is read back from a file at a start: only a release tag names
        the log, anything else gets resume.log, and a link at the log's name to a file
        outside the folder is refused (never written to or read through)."""
        work = self.data / upgrade.UPGRADES
        work.mkdir()
        self.assertEqual(upgrade.upgrade_log(work, NEWER), work / (NEWER + '.log'))
        for odd in ('../../etc/passwd', 'resume', '', None, 'v1.2', 'v1.2.3.log'):
            self.assertEqual(upgrade.upgrade_log(work, odd), work / 'resume.log')
        self.cut_off(to='../../etc/passwd', previous=str(self.previous), before=[])
        logs = []

        def setup(project, settings, account, log_file):
            logs.append(Path(log_file))
            return 0

        self.assertEqual(upgrade.resume(self.settings, self.said.append, setup, self.journal), 1)
        self.assertEqual(logs, [work / 'resume.log'])
        (work / 'resume.log').symlink_to(self.dir / 'elsewhere.log')
        with self.assertRaises(RuntimeError):
            upgrade.upgrade_log(work, 'resume')
        found = upgrade.setup_problem(setup, self.previous, self.settings, 'neko', work / 'resume.log')
        self.assertIn('a link to a file outside', found)
        self.assertEqual(len(logs), 1)  # setup was not run

    def test_a_way_back_cut_off_is_finished_not_closed_on_the_newer_release(self):
        # A way back cut off (a power cut) may already have removed the newer release's
        # services: the next start finishes it rather than closing the record on the newer release.
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        (older / 'install.sh').write_text('#!/bin/bash\n')
        for phase in ('going_back', 'back_waits'):  # cut off, or waiting for a restart
            upgrade.record(phase, self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
            self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
            self.assertEqual(self.ran[-1][0], 'v0.1.0')
            self.assertFalse(self.journal.exists())

    def test_the_way_back_gives_the_older_setup_its_own_settings_file(self):
        # The resume service runs from the newer release with that release's settings file;
        # the older setup gets the one in its own folder.
        (self.previous / self.settings.name).write_text(self.settings.read_text())
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        given = []

        def setup(project, settings, account, log_file):
            given.append(Path(settings))
            return 0

        self.assertEqual(upgrade.resume(self.settings, self.said.append, setup, self.journal), 1)
        self.assertEqual(given, [self.previous / self.settings.name])
        # A release folder with no settings file of that name: the file given.
        self.assertEqual(upgrade.settings_of(self.dir / 'elsewhere', self.settings), self.settings)

    def test_a_way_back_that_ended_without_passing_says_so_in_its_record(self):
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 2)
        self.assertEqual(upgrade.read(self.journal)['phase'], 'back_failed')

    def test_a_way_back_refused_for_a_restart_owed_waits_for_the_restart(self):
        # A system update during the upgrade asked for a restart: the older setup refuses
        # before any step until then, and the resume service at the next start finishes it.
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])

        def refused(project, settings, account, log_file):
            self.installer_wrote(log_file, 'An earlier system update needs a restart first')
            return 3

        with mock.patch.object(upgrade, 'restart_pending', return_value='This computer waits for a restart'):
            self.assertEqual(upgrade.resume(self.settings, self.said.append, refused, self.journal), 2)
        self.assertEqual(upgrade.read(self.journal)['phase'], 'back_waits')
        self.assertIn('Restart this server. Going back then finishes by itself', self.said[-1])
        # A restart is all it waits for: it never tells you to set the server up again.
        self.assertNotIn('install.sh', self.said[-1])

    def test_the_way_back_needs_nothing_more_from_a_folder_the_older_setup_deleted(self):
        # An older release's setup may delete the newer release's folder as a spare: the
        # check and the report after it must not load anything more from that folder.
        copy = self.dir / 'release'
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns('tests'))
        script = (
            'import shutil, sys\n'
            f'sys.path.insert(0, {str(copy)!r})\n'
            'import upgrade\n'
            f'shutil.rmtree({str(copy)!r})\n'
            "upgrade.services_behind('1', units=[])\n"
            f'upgrade.restart_pending({str(self.dir)!r})\n'
            "upgrade.ended_report({'finished_at': 'now'}, 1, 'put back', upgrade.Path('/nonexistent'))\n"
        )
        done = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_release_installed_by_hand_over_a_failed_upgrade_is_not_put_back(self):
        """After a failed upgrade, the person may set up the newer release by hand. A server
        that runs the release the upgrade was for, whole, is done: the resume service must not
        put the older release back over it."""
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        upgrade.record('back_failed', self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 0)
        self.assertEqual((self.ran, self.verified), ([], [('v' + VERSION, ['storage'])]))
        self.assertFalse(self.journal.exists())
        self.assertIn(f'this server runs {VERSION} and passed its check', self.said[-1])
        # Not whole (the check fails): the release it had is put back.
        self.cut_off(to='v' + VERSION, previous=str(older), before=['storage'])
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 2)
        self.assertEqual(self.ran[-1][0], 'v0.1.0')

    def test_a_failed_way_back_that_removed_the_newer_services_is_finished_not_closed(self):
        """A way back removed the newer release's services, then the older setup was refused.
        At the next start the newer release passes its check without them, so the way back
        is finished instead of the upgrade closed as passed."""
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        (older / 'install.sh').write_text('#!/bin/bash\n')
        self.cut_off(to='v' + VERSION, previous=str(older), units=[], before=['storage'])
        (self.units / 'nekoserver-foo.timer').write_text('[Unit]\nDescription=nekoserver-foo timer\n')
        self.back_problem = 'its setup stopped before any step ran'
        stopped = lambda argv, **k: subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')
        with mock.patch.object(upgrade.subprocess, 'run', side_effect=stopped):
            self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 2)
        self.assertEqual(upgrade.read(self.journal)['removed'], ['nekoserver-foo.timer'])
        self.back_problem = None
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual([run[0] for run in self.ran], ['v0.1.0', 'v0.1.0'])

    def test_a_failed_upgrade_whose_way_back_was_cut_off_is_put_back_at_the_next_start(self):
        """The upgrade's setup failed on a step new in its release, and the way back was cut
        off (a power cut) before the older setup rewrote the resume service, so the next start
        runs the resume from the new release's copy. Its check sees only the steps done before
        the upgrade and would pass, so the record must not be closed: the release the server
        had is put back."""
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        (older / 'install.sh').write_text('#!/bin/bash\n')
        upgrade.record('failed', self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
        upgrade.record('going_back', self.journal, problem='FAILED shows: the new step could not start')
        self.state({'storage': 'success', 'photos': 'success', 'new_step': 'failed'})
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual(self.ran[-1][0], 'v0.1.0')
        self.assertFalse(any('passed its check. App updates' in line for line in self.said), self.said)
        self.assertIn('The upgrade to v' + VERSION + ' was not installed', self.said[-1])
        self.assertIn('The upgrade did not pass: FAILED shows', self.said[-1])
        # Cut off part-way through a step (left "running"): the same.
        self.cut_off(to='v' + VERSION, previous=str(older), before=['storage'])
        self.state({'storage': 'success', 'new_step': 'running'})
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual(self.ran[-1][0], 'v0.1.0')
        # Cut off while it was checked, after its setup had ended: a step that was failing
        # before the upgrade (an optional one waiting for the person) puts nothing back.
        upgrade.record('verifying', self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
        self.state({'storage': 'success', 'tv': 'failed'})
        ran = len(self.ran)
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 0)
        self.assertEqual(len(self.ran), ran, 'nothing was put back')
        # A person's own setup run that just ended closes it all the same (settle_after_setup).
        upgrade.record('going_back', self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
        self.state({'storage': 'success', 'new_step': 'failed'})
        with mock.patch.object(upgrade, 'keep_report'):
            self.assertTrue(
                upgrade.settle_after_setup(json.loads(self.settings.read_text()), self.said.append, self.journal)
            )

    def hidden_by_a_cut_off_way_back(self, linked):
        """What a way back to an older release leaves when it is cut off while the older
        setup is still in its preamble: this release's runtime copy under its hidden name,
        the link at its own name (or nothing there: cut between the rename and the link),
        and the record in phase going_back. Returns the copy's own path."""
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        runtime = self.data / 'installer/runtime'
        copy, aside = runtime / ('v' + VERSION), runtime / ('.v' + VERSION + upgrade.HIDDEN)
        aside.mkdir(parents=True)
        (aside / 'nekoserver-runtime').write_text('the runtime')
        if linked:
            copy.symlink_to(aside.name)
        upgrade.record('going_back', self.journal, to='v' + VERSION, previous=str(older), before=['storage'])
        return copy

    def assert_own_name_back(self, copy):
        self.assertFalse(self.journal.exists())
        self.assertTrue(copy.is_dir() and not copy.is_symlink())
        self.assertEqual((copy / 'nekoserver-runtime').read_text(), 'the runtime')
        self.assertEqual([p.name for p in copy.parent.iterdir()], [copy.name])  # no link, no hidden copy left

    def test_a_copy_hidden_by_a_cut_off_way_back_gets_its_name_back_when_the_record_is_closed(self):
        """A 1.2 release's way back hides this release's runtime copy while the older setup
        runs. Cut off before the older setup marked a step running (a power cut, systemctl
        stop), the way back is finished at the next start, and the copy gets its name back;
        a link left at the copy's name would make every later setup of this release refuse
        it ("Refusing symlink path")."""
        copy = self.hidden_by_a_cut_off_way_back(linked=True)
        (copy.parent.parent / 'releases/v0.1.0/install.sh').write_text('#!/bin/bash\n')
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual(self.ran[-1][0], 'v0.1.0')
        self.assert_own_name_back(copy)

    def test_a_copy_left_with_nothing_at_its_name_gets_it_back_after_setup_by_hand(self):
        """Cut between the rename and the link: nothing is at the copy's name. A setup run
        by hand that closes the record (settle_after_setup) gives it back too."""
        copy = self.hidden_by_a_cut_off_way_back(linked=False)
        config = json.loads(self.settings.read_text())
        self.assertTrue(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.assert_own_name_back(copy)

    def test_setup_run_by_hand_closes_the_record_of_an_upgrade_that_did_not_finish(self):
        """A setup run that settles the upgrade closes its record, so app updates and the
        monthly check do not wait until the next start, or for ever."""
        config = json.loads(self.settings.read_text())
        upgrade.record('going_back', self.journal, to=NEWER, previous=str(self.previous), before=['storage'])
        # The upgrade's own setup run (it holds the operation lock): never.
        with upgrade.hold_operation(upgrade.OPERATION_LOCK):
            self.assertFalse(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.back_problem = 'these services do not run it'
        self.assertFalse(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.assertTrue(self.journal.exists())
        # The release it had, put back by hand and whole (what a failed way back asks for).
        self.back_problem = None
        with mock.patch.object(upgrade, 'keep_report') as kept:
            self.assertTrue(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.assertFalse(self.journal.exists())
        # The report ends too, or the dashboard goes on saying the upgrade needs you.
        path, row = kept.call_args.args
        self.assertEqual((path, row['status']), (self.data / 'reports/jobs/upgrade.json', 'partial'))
        self.assertEqual(row['tag'], NEWER)  # the update night does not try it again
        self.assertEqual(row['missing'], [self.said[-1]])
        upgrade.forget_failure.assert_called_once_with()  # nor does its service's old failure say so
        self.assertFalse(upgrade.settle_after_setup(config, self.said.append, self.journal))  # none left
        # Cut off before its setup began, and set up again by hand on the release it had:
        # nothing of it was installed, so the update night still tries it. Once a step had
        # started (its START line in the upgrade's log), it does not.
        upgrade.record('installing', self.journal, to=NEWER, previous=str(self.previous), before=['storage'])
        with mock.patch.object(upgrade, 'keep_report') as kept:
            self.assertTrue(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.assertTrue(kept.call_args.args[1]['nothing_changed'])
        at = upgrade.record('installing', self.journal, to=NEWER, previous=str(self.previous), before=['storage'])['at']
        log = upgrade.upgrade_log(self.data / upgrade.UPGRADES, NEWER)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f'[{datetime.datetime.fromtimestamp(at, datetime.UTC).isoformat()}] START storage\n')
        with mock.patch.object(upgrade, 'keep_report') as kept:
            self.assertTrue(upgrade.settle_after_setup(config, self.said.append, self.journal))
        self.assertFalse(kept.call_args.args[1]['nothing_changed'])
        # Some other release than the two the record names: left for the resume service.
        older = self.data / 'installer/releases/v0.1.0'
        upgrade.record('failed', self.journal, to=NEWER, previous=str(older))
        self.assertFalse(upgrade.settle_after_setup(config, self.said.append, self.journal))
        # At a start, the release it had is set up again even when it looks whole: the
        # new one may be half set up.
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)
        self.assertEqual(self.ran[-1][0], 'v' + VERSION)

    def older_runs(self):
        return [run[0] for run in self.ran if run[0] == self.previous.name]

    def test_a_failed_way_back_is_tried_once_more_after_what_is_in_the_way_is_cleared(self):
        cleared_before_run = []

        def setup(project, settings, account, log_file):
            self.ran.append((Path(project).name, account, self.journal_phase()))
            cleared_before_run.append(len(self.cleared))
            if len(self.ran) == 3:
                return self.installer_wrote(log_file, FINISHED) or 0
            return self.installer_wrote(log_file, 'START nest', 'FAILED nest: port 8765 is in use', FINISHED) or 2

        self.assertEqual(self.upgrade(setup), 1)
        self.assertEqual(self.older_runs(), [self.previous.name] * 2)
        # Nothing is cleared before the first try; what the record listed is, before the second.
        self.assertEqual(cleared_before_run, [0, 0, 1])
        self.assertEqual(self.cleared, [['neko-jellyfin/jellyfin']])
        self.assertFalse(self.journal.exists())
        self.assertIn('Going back worked on try 2', self.said)
        self.assertIn('passed its check', self.said[-1])

    def test_the_older_setup_never_runs_more_often_than_the_constant(self):
        """However it fails, and however often the server starts again afterwards."""
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(self.upgrade(self.setup(2, 0)), 2)
        self.assertEqual(len(self.older_runs()), upgrade.BACK_ATTEMPTS)
        for _ in range(3):  # each start runs the resume service, as the record is still there
            self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 2)
        self.assertEqual(len(self.older_runs()), upgrade.BACK_ATTEMPTS)
        self.assertEqual(self.journal_phase(), 'back_failed')
        self.assertIn(f'run  sudo bash {self.previous}/install.sh  (', self.said[-1])

    def test_a_try_cut_off_by_a_restart_counts(self):
        """The count is in the record before a try starts, so a server that goes down in every
        try does not try for ever."""

        def power_cut(project, settings, account, log_file):
            self.ran.append((Path(project).name, account, self.journal_phase()))
            raise KeyboardInterrupt

        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        for _ in range(upgrade.BACK_ATTEMPTS):
            with self.assertRaises(KeyboardInterrupt):
                upgrade.resume(self.settings, self.said.append, power_cut, self.journal)
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(upgrade.resume(self.settings, self.said.append, power_cut, self.journal), 2)
        self.assertEqual(len(self.older_runs()), upgrade.BACK_ATTEMPTS)
        self.assertIn('Why: the last try was cut off when the server stopped.', self.said[-1])

    def test_a_server_that_became_ready_after_the_last_try_is_closed_without_another(self):
        self.back_problem = 'the dashboard does not answer'
        self.assertEqual(self.upgrade(self.setup(2, 0)), 2)
        self.back_problem = None
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(), self.journal), 1)
        self.assertEqual(len(self.older_runs()), upgrade.BACK_ATTEMPTS)
        self.assertFalse(self.journal.exists())

    def test_the_record_holds_every_try_and_its_reason(self):
        problems = iter(['photos did not start', 'the dashboard does not answer'])
        with mock.patch.object(upgrade, 'verify', lambda *_: next(problems)):
            self.assertEqual(self.upgrade(self.setup(2, 0)), 2)
        saved = json.loads(self.journal.read_text())
        self.assertEqual(saved['containers'], ['neko-jellyfin/jellyfin'])
        self.assertEqual(
            [(row['number'], row.get('cleared'), row['problem']) for row in saved['attempts']],
            [
                (1, None, 'photos did not start'),
                (2, ['Something in the way was cleared'], 'the dashboard does not answer'),
            ],
        )
        self.assertIn('Why: the dashboard does not answer.', self.said[-1])

    def test_a_try_that_waits_for_a_restart_does_not_count(self):
        """Its older setup did not run, so the next start still has it."""
        self.cut_off(to=NEWER, previous=str(self.previous), before=['storage'])
        answers = iter([2, 3])

        def setup(project, settings, account, log_file):
            code = next(answers)
            self.installer_wrote(log_file, FINISHED) if code == 2 else None
            return code

        with mock.patch.object(upgrade, 'restart_pending', return_value='a restart is owed'):
            self.back_problem = 'photos did not start'
            self.assertEqual(upgrade.resume(self.settings, self.said.append, setup, self.journal), 2)
        saved = json.loads(self.journal.read_text())
        self.assertEqual((saved['phase'], len(saved['attempts'])), ('back_waits', 1))
        self.back_problem = None
        self.assertEqual(upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal), 1)

    def test_a_service_that_stops_late_is_stopped_by_the_second_try(self):
        added = self.units / 'nekoserver-foo.service'
        tries = []

        def setup(project, settings, account, log_file):
            self.ran.append((Path(project).name, account, self.journal_phase()))
            if Path(project).name == self.previous.name:
                return 0
            added.write_text('ExecStart=/usr/local/lib/x/v9.9.9/y\n')
            return self.installer_wrote(log_file, 'START storage') or 2

        def systemctl(argv, **k):
            if 'disable' in argv:
                tries.append(argv)
                if len(tries) == 1:
                    raise subprocess.TimeoutExpired(argv, 120)
            return subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            self.assertEqual(self.upgrade(setup), 1)
        self.assertFalse(added.exists())
        # The older setup never ran beside it.
        self.assertEqual(self.older_runs(), [self.previous.name])

    def test_a_nearly_full_apps_drive_loses_only_the_newer_releases_download(self):
        work = self.data / 'installer/upgrades'
        (self.data / 'appdata').mkdir()
        (self.data / 'appdata/kept').write_text('yours')
        config = json.loads(self.settings.read_text())
        way = mock.Mock(config=config, out=self.said.append)
        for name in ('v9.9.9.tar.gz', 'v9.9.9.log', 'mine.txt'):
            work.mkdir(parents=True, exist_ok=True)
            (work / name).write_text('x')
        (work / 'v9.9.9').mkdir()
        with mock.patch.object(upgrade, 'room_short', return_value=None):
            self.assertNotIn(upgrade.DOWNLOAD_REMOVED, upgrade.clear_blockers(way, {}))
        self.assertTrue((work / 'v9.9.9').exists())
        with mock.patch.object(upgrade, 'room_short', return_value='The apps drive has 0.1 GB free'):
            self.assertIn(upgrade.DOWNLOAD_REMOVED, upgrade.clear_blockers(way, {}))
        self.assertEqual(sorted(p.name for p in work.iterdir()), ['mine.txt', 'v9.9.9.log'])
        self.assertTrue((self.data / 'appdata/kept').exists())

    def test_the_stop_says_what_failed_what_goes_on_and_one_command_within_the_report(self):
        """The report keeps 300 characters of the reason: the command is among them."""
        self.assertEqual(self.upgrade(self.setup(2, 2)), 2)
        said = self.said[-1].replace(str(self.previous), '/srv/nekoserver/installer/releases/v' + VERSION)
        kept = said[:300]
        for part in (
            f'The upgrade to {NEWER} failed.',
            f'Going back to v{VERSION} was tried 2 times and failed too.',
            'App updates and the monthly check are paused.',
            f'run  sudo bash /srv/nekoserver/installer/releases/v{VERSION}/install.sh  (',
        ):
            self.assertIn(part, kept)

    def test_going_back_removes_the_newer_dashboard_socket_by_the_records_list(self):
        """Going back removes the units that were not there before the upgrade (its record's
        list), or the newer dashboard socket would hold the port against the older dashboard.
        A record without the list removes nothing."""
        older = self.data / 'installer/releases/v0.1.0'
        older.mkdir()
        for name in ('nekoserver-dashboard.service', 'nekoserver-dashboard.socket'):
            (self.units / name).write_text(f'[Unit]\nDescription=NekoServer {name}\n')
        self.assertEqual(upgrade.units_before({'units': ['a.timer']}), {'a.timer'})
        self.assertEqual(len(upgrade.units_before({'to': NEWER}, self.units)), 2)
        upgrade.record('failed', self.journal, to=NEWER, previous=str(older), units=['nekoserver-dashboard.service'])
        ran = []

        def systemctl(argv, **k):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')

        with mock.patch.object(upgrade.subprocess, 'run', side_effect=systemctl):
            upgrade.resume(self.settings, self.said.append, self.setup(0), self.journal)
        self.assertEqual([p.name for p in self.units.iterdir()], ['nekoserver-dashboard.service'])
        self.assertIn(['systemctl', 'disable', '--now', 'nekoserver-dashboard.socket'], ran)

    def test_going_back_keeps_a_unit_added_meanwhile_that_is_not_nekoservers(self):
        """Only units recognisably NekoServer's are the newer release's: one someone else
        wrote under a nekoserver- name while the upgrade ran stays, and is named."""
        units = {
            'nekoserver-new.service': '[Unit]\nDescription=nekoserver-new\n[Service]\nExecStart=/bin/true\n',
            'nekoserver-runs.service': '[Service]\nExecStart=/srv/nekoserver/installer/releases/v9.0.0/x\n',
            'nekoserver-mine.service': '[Unit]\nDescription=My own helper\n[Service]\nExecStart=/usr/local/bin/x\n',
        }
        for name, text in units.items():
            (self.units / name).write_text(text)
        run = lambda argv, **k: subprocess.CompletedProcess(argv, 3 if 'is-active' in argv else 0, '', '')  # noqa: E731
        removed, stuck, kept = upgrade.added_units(set(), self.units, run)
        self.assertEqual(sorted(removed), ['nekoserver-new.service', 'nekoserver-runs.service'])
        self.assertEqual((stuck, kept), ([], ['nekoserver-mine.service']))
        self.assertEqual([p.name for p in self.units.iterdir()], ['nekoserver-mine.service'])

    def test_setup_launch_without_an_account_and_its_failures_reach_the_caller(self):
        """The launch shared with Add apps: no SUDO_USER without an account, and a run past
        its time or one that cannot start is raised for the caller to judge."""
        project = self.dir / 'project'
        project.mkdir()
        seen = {}

        def run(argv, **kwargs):
            seen.update(argv=argv, **kwargs)
            return mock.Mock(returncode=3)

        with mock.patch.dict(upgrade.os.environ, {}, clear=False):
            upgrade.os.environ.pop('SUDO_USER', None)
            upgrade.os.environ.pop('PYTHONUNBUFFERED', None)
            old_mask = os.umask(0o022)
            try:
                code = upgrade.launch_setup(project, ['--finish'], None, self.dir / 'log', run)
            finally:
                os.umask(old_mask)
        self.assertEqual(code, 3)
        # The log is private from its first line, whatever the umask of whoever started it.
        self.assertEqual((self.dir / 'log').stat().st_mode & 0o777, 0o600)
        self.assertEqual(seen['argv'], ['bash', str(project / 'install.sh'), '--finish'])
        self.assertEqual(seen['cwd'], project)
        self.assertEqual(seen['timeout'], upgrade.SETUP_LONGEST)
        self.assertNotIn('SUDO_USER', seen['env'])
        # The environment an upgrade's setup had before the launch was shared: Add apps'
        # unbuffered output is its own (add_apps.run_setup).
        self.assertNotIn('PYTHONUNBUFFERED', seen['env'])
        self.assertEqual(upgrade.launch_setup(project, [], 'me', self.dir / 'log', run, {'X': '1'}), 3)
        self.assertEqual((seen['env']['X'], seen['env']['SUDO_USER']), ('1', 'me'))
        for failure in (subprocess.TimeoutExpired('install.sh', 1), OSError('no bash')):
            with self.assertRaises(type(failure)):
                upgrade.launch_setup(project, [], 'neko', self.dir / 'log', mock.Mock(side_effect=failure))

    def test_setup_runs_without_questions_and_without_a_system_update(self):
        project = self.dir / 'project'
        project.mkdir()
        seen = {}

        def run(argv, **kwargs):
            seen.update(argv=argv, **kwargs)
            return mock.Mock(returncode=0)

        upgrade.run_setup(project, self.settings, 'neko', self.dir / 'log', run=run)
        self.assertEqual(seen['argv'][2:], ['--profile', 'full', '--apply'])
        self.assertIs(seen['stdin'], upgrade.subprocess.DEVNULL)
        self.assertEqual(seen['env']['NEKOSERVER_KEEP_SYSTEM'], '1')
        # It waits for the backups' lock like a Drives job: a nightly job giving way holds it
        # for a moment, and a setup that did not wait would fail a step.
        self.assertEqual(seen['env']['NEKOSERVER_LOCK_WAIT'], str(upgrade.SETUP_LOCK_WAIT))
        self.assertEqual(seen['env']['SUDO_USER'], 'neko')
        self.assertEqual((project / 'my-config.json').read_text(), self.settings.read_text())
        # install.sh and host.py honour it: no "pacman -Syu", no new package on Arch.
        script = (ROOT / 'install.sh').read_text()
        self.assertIn('elif [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then', script)
        kept = script.index('elif [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then\n      # An upgrade')
        self.assertLess(kept, script.rindex('  update_arch\n'))
        import host

        arch = host.Arch()
        with mock.patch.dict(upgrade.os.environ, {'NEKOSERVER_KEEP_SYSTEM': '1'}):
            with self.assertRaisesRegex(RuntimeError, 'full system update'):
                arch._install(['samba'], 60)


class UpgradeReportTests(unittest.TestCase):
    """The report the dashboard's "last upgrade" line reads (reports/jobs/upgrade.json): every
    upgrade, failed or not, writes it, so the line never shows "unknown"."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(['rm', '-rf', str(self.dir)]))
        self.config = {'data_mount': str(self.dir / 'ssd')}
        self.journal = self.dir / 'upgrade.json'
        self.path = self.dir / 'ssd' / upgrade.REPORT
        clock = iter(range(100, 200))
        self.now = lambda: next(clock)
        mounted = mock.patch.object(upgrade.os.path, 'ismount', lambda p: Path(p) == self.dir / 'ssd')
        mounted.start()
        self.addCleanup(mounted.stop)

    def report(self, code, said='done', journal=False, unit='nekoserver-upgrade@' + NEWER):
        seen = []

        def work(out):
            seen.append(json.loads(self.path.read_text()))
            if journal:
                self.journal.write_text('{}')
            out(said)
            return code

        got = upgrade.reported(self.config, unit, work, journal=self.journal, now=self.now, out=lambda line: None)
        self.assertEqual(got, code)
        self.assertEqual(seen[0]['status'], 'running')
        self.assertEqual(seen[0]['unit'], unit)
        return json.loads(self.path.read_text())

    def test_each_ending_is_reported_as_the_dashboard_reads_it(self):
        passed = self.report(0, 'NekoServer is installed and checked')
        self.assertEqual((passed['status'], passed['last_success']), ('pass', passed['finished_at']))
        refused = self.report(2, 'not newer; nothing was changed')
        self.assertEqual(refused['status'], 'partial')
        # Refused or not downloaded: nothing changed, so the update night tries it again.
        self.assertTrue(refused['nothing_changed'])
        back = self.report(1, 'This server runs 0.45.7 again')
        self.assertEqual((back['status'], back['missing']), ('partial', ['This server runs 0.45.7 again']))
        # The last success is kept from the run before.
        self.assertEqual(back['last_success'], passed['last_success'])
        # Put back: the update night does not try that release again (updates.rs release_due).
        self.assertFalse(back['nothing_changed'])
        # The Upgrade button refused afterwards (a backup at work, the SSD short of room):
        # the report gives this refusal's reason and still says the release was put back,
        # so the update night still leaves it.
        again = self.report(2, 'a backup is at work; nothing was changed')
        self.assertEqual(again['missing'], ['a backup is at work; nothing was changed'])
        self.assertGreater(again['finished_at'], back['finished_at'])
        self.assertTrue(again['put_back_before'])
        self.assertFalse(back['put_back_before'])
        # Refused until setup runs in a terminal (Arch's new packages): never tried again
        # by the update night, which would be refused the same way every time.
        said = 'its setup stopped before any step ran (ERROR: ' + host.ARCH_NEW_PACKAGES + ')'
        terminal = self.report(2, Fact(Fact.NEEDS_TERMINAL, said))
        self.assertFalse(terminal['nothing_changed'])
        # Refused for another release: that one is tried again.
        self.assertTrue(self.report(2, 'not newer', unit='nekoserver-upgrade@v999.0.0')['nothing_changed'])
        stuck = self.report(2, 'Putting it back did not pass either', journal=True)
        self.assertEqual((stuck['status'], stuck['reason']), ('fail', 'Putting it back did not pass either'))

    def test_an_upgrade_needs_room_on_the_ssd_first(self):
        config = {'data_mount': '/srv/nekoserver'}
        self.assertIsNone(upgrade.room_short(config, free=upgrade.UPGRADE_ROOM))
        said = upgrade.room_short(config, free=2 * 1000**3)
        self.assertIn('2.0 GB free', said)
        self.assertIn('nothing was changed', said)

    def test_a_second_start_refused_leaves_the_running_upgrade_s_report_alone(self):
        # The update night upgrading to one release, the Upgrade button pressed for another:
        # the second start is refused by the lock and must not write "fail" over the running
        # one's report.
        running = self.report(0, 'started')  # stands for the report of the one at work
        self.journal.write_text(json.dumps({'format': upgrade.FORMAT, 'to': NEWER}))
        other = 'nekoserver-upgrade@v999.0.0'
        got = upgrade.reported(
            self.config, other, lambda out: 2, journal=self.journal, now=self.now, out=lambda line: None
        )
        self.assertEqual(got, 2)
        self.assertEqual(json.loads(self.path.read_text()), running)

    def test_the_service_fails_only_when_the_upgrade_needs_you(self):
        """An upgrade put back at the next start ends its service well: a failed service would
        show as urgent on the dashboard in place of the report's "This server runs ... again"."""
        for code in (0, 1, 2):  # upgraded, put back, refused: the report says which
            self.assertEqual(upgrade.service_code(code, self.journal), 0)
        self.journal.write_text('{}')  # the record is still there: it needs you
        self.assertEqual(upgrade.service_code(2, self.journal), 2)
        self.assertIn('return service_code(code)', (ROOT / 'upgrade.py').read_text())

    def test_an_upgrade_that_passed_looks_for_app_updates_once(self):
        """An app the release brought (Bazarr) was missing on the Updates page until the next daily
        check. Put back or refused, no app is new, and nothing more is started."""
        started = []
        for code in (1, 2):
            upgrade.look_for_app_updates(code, started.append)
        self.assertEqual(started, [])
        upgrade.look_for_app_updates(0, started.append)
        self.assertEqual(started, ['nekoserver-update-check.service'])
        # Only once the report is written and the upgrade's record is gone.
        main = inspect.getsource(upgrade.main)
        self.assertLess(main.index('upgrade(args.tag'), main.index('look_for_app_updates(code)'))

    def test_an_upgrade_cut_off_while_it_downloaded_is_not_reported_as_passed(self):
        """A record left at "downloading" (a restart during the download), then
        nekoserver-upgrade-resume at the next start: the report must not say "pass" or give a
        new last success while the server still runs the release it had."""
        earlier = self.report(0, 'NekoServer is installed and checked')
        upgrade.record('downloading', self.journal, to=NEWER)
        row = upgrade.reported(
            self.config,
            upgrade.RESUME_UNIT,
            lambda out: upgrade.resume_held(None, out, None, self.journal),
            journal=self.journal,
            now=self.now,
            out=lambda line: None,
        )
        self.assertEqual(row, 2)
        report = json.loads(self.path.read_text())
        self.assertEqual(report['status'], 'partial')
        # Nothing changed: the update night tries that release again.
        self.assertEqual((report['tag'], report['nothing_changed']), (NEWER, True))
        self.assertEqual(report['last_success'], earlier['last_success'])
        self.assertIn(f'The upgrade to {NEWER} was cut off before its setup began', report['missing'][0])
        self.assertIn(f'still runs {VERSION}', report['missing'][0])
        # Its service still ends well: nothing needs you.
        self.assertEqual(upgrade.service_code(row, self.journal), 0)

    def test_a_retry_of_a_put_back_release_cut_off_by_a_restart_still_says_put_back(self):
        """The Upgrade button retries a put-back release and the power goes while it
        downloads: the resume at the next start must not lose the put-back, or the update
        night installs the failed release again by itself."""
        self.report(1, 'This server runs 0.45.7 again')
        self.report(0, 'started')  # the retry's "running" report stands at the power cut
        self.path.write_text(json.dumps(dict(json.loads(self.path.read_text()), status='running')))
        upgrade.record('downloading', self.journal, to=NEWER)
        upgrade.reported(
            self.config,
            upgrade.RESUME_UNIT,
            lambda out: upgrade.resume_held(None, out, None, self.journal),
            journal=self.journal,
            now=self.now,
            out=lambda line: None,
        )
        report = json.loads(self.path.read_text())
        self.assertEqual((report['nothing_changed'], report['put_back_before']), (True, True))

    def test_a_release_put_back_at_a_restart_keeps_its_tag(self):
        """The resume service (no tag in its name) puts the release back: the report still
        names it, so the update night does not try it again (updates.rs release_due)."""
        self.journal.write_text(json.dumps({'format': upgrade.FORMAT, 'to': NEWER, 'phase': 'back_failed'}))

        def put_back(out):
            self.journal.unlink()
            out('This server runs 0.45.7 again')
            return 1

        upgrade.reported(self.config, upgrade.RESUME_UNIT, put_back, journal=self.journal, now=self.now, out=print)
        report = json.loads(self.path.read_text())
        self.assertEqual((report['status'], report['tag'], report['nothing_changed']), ('partial', NEWER, False))

    def test_an_error_still_ends_the_report(self):
        self.journal.write_text('{}')

        def work(out):
            raise OSError('disk full')

        with self.assertRaises(OSError):
            upgrade.reported(self.config, 'nekoserver-upgrade-resume', work, journal=self.journal, now=self.now)
        row = json.loads(self.path.read_text())
        self.assertEqual(row['status'], 'fail')
        self.assertIn('disk full', row['reason'])

    def test_nothing_is_written_while_the_ssd_is_not_mounted(self):
        self.config['data_mount'] = str(self.dir / 'gone')
        self.assertEqual(upgrade.reported(self.config, 'x', lambda out: 0, journal=self.journal, now=self.now), 0)
        self.assertFalse((self.dir / 'gone').exists())


class SetupByHandDuringAnUpgrade(unittest.TestCase):
    """install.sh run by hand while an upgrade is at work or cut off stops before it touches
    anything: otherwise it would take the setup lock the upgrade's own run needs, and neither
    the new release nor the way back could be set up. The upgrade's own runs pass
    NEKOSERVER_KEEP_SYSTEM."""

    FACTS = json.loads((ROOT / 'runtime/src/shared.json').read_text())
    SHARED = FACTS['recovery']['upgrade']

    def guard(self):
        """install.sh's check of the upgrade record, as it stands in the script."""
        lines = (ROOT / 'install.sh').read_text().splitlines()
        start = next(i for i, line in enumerate(lines) if 'upgrade.json' in line and line.lstrip().startswith('if '))
        end = next(i for i in range(start, len(lines)) if lines[i].strip() == 'fi')
        return '\n'.join(lines[start : end + 1])

    def run_guard(self, journal, lock, **env):
        guard = self.guard().replace(self.SHARED['journal'], str(journal))
        guard = guard.replace(self.FACTS['operation_lock'], str(lock))
        script = 'recover=false\n' + guard + '\necho went-on\n'
        return subprocess.run(
            ['bash', '-c', script], capture_output=True, text=True, env={'PATH': '/usr/bin:/bin', **env}, check=False
        )

    def test_a_setup_by_hand_stops_while_an_upgrade_is_at_work(self):
        with tempfile.TemporaryDirectory() as folder:
            journal, lock = Path(folder) / 'upgrade.json', Path(folder) / 'operation.lock'
            self.assertIn('went-on', self.run_guard(journal, lock).stdout)
            journal.write_text('{"format": "neko-upgrade-v1", "phase": "installing"}')
            # The upgrade (or the service putting a cut-off one right) holds the operation lock.
            with hold_operation(lock):
                stopped = self.run_guard(journal, lock)
                self.assertEqual(stopped.returncode, 1)
                self.assertNotIn('went-on', stopped.stdout)
                self.assertIn('upgrade is running', stopped.stderr)
                # The upgrade's own setup (and its way back) goes on.
                self.assertIn('went-on', self.run_guard(journal, lock, NEKOSERVER_KEEP_SYSTEM='1').stdout)

    def test_a_setup_by_hand_goes_on_when_the_upgrade_left_the_server_to_you(self):
        """A way back that did not pass says to run the older release's own setup, and
        settle_after_setup closes the record after it. Nothing holds the lock then, so that run
        goes on; stopping it would leave the record there for good."""
        with tempfile.TemporaryDirectory() as folder:
            journal, lock = Path(folder) / 'upgrade.json', Path(folder) / 'operation.lock'
            journal.write_text('{"format": "neko-upgrade-v1", "phase": "going_back", "problem": "x"}')
            self.assertIn('went-on', self.run_guard(journal, lock).stdout)


if __name__ == '__main__':
    unittest.main()
