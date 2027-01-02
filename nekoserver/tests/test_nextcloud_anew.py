"""Nextcloud brought back onto a rebuilt server whose Nextcloud files are gone too
(nextcloud_anew.py): the same major version, everyone's files from the USB backup drive and the
old database, finished by the next run wherever a run was cut off."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import gzip
import inspect
import json
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import bring_back_summary  # noqa: E402
import nextcloud_anew  # noqa: E402
import nextcloud_restore  # noqa: E402
import postgres_copy  # noqa: E402
import saved_files  # noqa: E402
from fake_postgres import FakePostgres, PowerCut  # noqa: E402
from modules import nextcloud as nextcloud_step  # noqa: E402
from neko_common import cloud_files  # noqa: E402
from rebuilt_server import DAY, LAST_NIGHT, RebuiltServer, StoppingDrive, digest, failing_drive, unreadable  # noqa: E402
from roomy import roomy_drive  # noqa: E402

SQL = b'CREATE TABLE oc_users;\nCREATE TABLE oc_calendars;\nCREATE TABLE oc_share;\n'
FILES = {'ana/files/letter.odt': b'letter', 'ana/files/trip/map.pdf': b'map', 'ben/files/list.txt': b'list'}
BASE = ['docker', 'compose', '-p', 'neko-nextcloud']


class NextcloudAnewTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.given = []
        for target, name, stand_in in (
            (postgres_copy, 'checked_run', mock.Mock()),
            (nextcloud_anew, 'checked_run', mock.Mock()),
            (nextcloud_anew, 'compose_up', mock.Mock()),
            (nextcloud_anew.os, 'chown', lambda path, uid, gid, **how: self.given.append((str(path), uid))),
            (nextcloud_anew.account_store, 'enabled', mock.Mock(return_value=True)),
            (nextcloud_anew.account_store, 'mark_restored', mock.Mock()),
        ):
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.new_server()

    def new_server(self, name='server'):
        self.server = RebuiltServer(Path(self.folder.name) / name)
        self.config = self.server.config
        self.config['nextcloud']['enabled'] = True
        self.server.plugged_in = True
        for path, body in FILES.items():
            (self.server.usb / 'nextcloud' / path).parent.mkdir(parents=True, exist_ok=True)
            (self.server.usb / 'nextcloud' / path).write_bytes(body)
        self.dump(self.server.usb / 'nextcloud-database')
        self.postgres = FakePostgres('nextcloud')

    def dump(self, folder, sql=SQL, version='31.0.8', made=LAST_NIGHT, stamp='20261220T020000Z'):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'nextcloud-{stamp}.sql'
        path.write_bytes(sql)
        note = {'nextcloud_version': version, 'created_at': made, 'sha256': digest(sql)}
        (folder / f'{path.name}.json').write_text(json.dumps(note))
        return path

    def found(self):
        with self.server.in_place():
            return bring_back.found(self.config)

    def installed(self):
        """The journal after a yes, and a new Nextcloud as setup has just installed it."""
        steps.Journal(self.config).begin(
            True, [steps.NEXTCLOUD], made=LAST_NIGHT, **{nextcloud_anew.COPY: self.found().nextcloud_copy}
        )
        config_php = self.server.data / nextcloud_restore.CONFIG_PHP
        config_php.parent.mkdir(parents=True)
        config_php.write_text("<?php $CONFIG = array('dbuser' => 'oc_admin');")
        version = self.server.data / nextcloud_restore.VERSION_PHP
        version.write_text("<?php $OC_VersionString = '31.0.12';")
        cloud_files(self.config).mkdir(parents=True)

    def run_once(self, answer=None):
        ready = {'installed': True, 'maintenance': False, 'needsDbUpgrade': False}
        with (
            self.server.in_place(),
            mock.patch.object(nextcloud_anew.guided_setup, 'interactive', return_value=True),
            mock.patch.object(bring_back.questions, 'yes_no', return_value=answer),
        ):
            self.waiting = nextcloud_anew.bring_back_into(self.server.ctx, BASE, lambda base: ready, self.postgres)
        return steps.Journal(self.config).state(steps.NEXTCLOUD)

    def assert_back(self):
        files = cloud_files(self.config)
        self.assertEqual({str(p.relative_to(files)): p.read_bytes() for p in files.rglob('*') if p.is_file()}, FILES)
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 3})
        self.assertFalse((self.server.data / bring_back.app_restore.STAGING).exists())

    def test_the_copy_is_found_only_where_nothing_of_nextcloud_is(self):
        copy = self.found().nextcloud_copy
        self.assertEqual((copy['version'], copy['on_usb'], self.found().made), ('31.0.8', True, LAST_NIGHT))
        cloud_files(self.config).mkdir(parents=True)
        (cloud_files(self.config) / 'someone.txt').write_text('x')
        self.assertIsNone(self.found().nextcloud_copy)

    def test_the_newest_good_copy_on_the_media_drive_comes_first(self):
        folder = self.server.media / nextcloud_restore.DUMPS_DIR
        good = self.dump(folder, made=LAST_NIGHT - DAY, stamp='20261219T020000Z')
        self.dump(folder).write_bytes(b'damaged')
        copy = self.found().nextcloud_copy
        self.assertEqual((copy['name'], copy['folder'], copy['on_usb']), (good.name, str(folder), False))

    def test_the_same_major_version_is_installed(self):
        self.assertEqual(nextcloud_anew.image(self.config, 'auto'), 'auto')
        self.installed()
        self.assertEqual(nextcloud_anew.image(self.config, 'auto'), 'nextcloud:31-apache')
        self.assertEqual(nextcloud_anew.image(self.config, 'nextcloud:32-apache'), 'nextcloud:32-apache')

    def test_files_and_accounts_come_back_and_computers_keep_theirs(self):
        self.installed()
        self.assertEqual(self.run_once(), steps.BACK)
        self.assert_back()
        self.assertEqual(self.postgres.owners['nextcloud_restoring'], 'oc_admin')
        self.assertIn(('letter.odt', nextcloud_restore.WWW_DATA), self.given)
        commands = [command for command in self.postgres.others if ' occ ' in command]
        order = ['occ upgrade', 'occ maintenance:data-fingerprint', 'occ files:scan --all']
        self.assertEqual([next(o for o in order if o in command) for command in commands], order)
        # Upgraded, and told what changed, before anyone's computer can reach it.
        self.assertTrue(all(' run --rm ' in command for command in commands[:2]), commands)
        nextcloud_anew.account_store.mark_restored.assert_called_with(self.config, 'nextcloud')

    def test_cut_off_after_any_command_the_next_run_finishes(self):
        for cut in range(1, 100):
            self.new_server(f'cut-{cut}')
            self.installed()
            self.postgres.cut_at = cut
            with contextlib.suppress(PowerCut):
                self.run_once()
            whole = self.postgres.calls < cut
            self.assertEqual(self.run_once(), steps.BACK, cut)
            self.assert_back()
            if whole:
                break
        self.assertGreater(cut, 10)

    def test_a_list_this_server_made_of_half_the_files_is_never_the_one(self):
        """The restore was cut off, and the weekly copy then listed the files back by that time."""
        self.installed()
        lists = self.server.usb / 'nextcloud' / saved_files.INVENTORY_DIR
        lists.mkdir()
        for made, listed in ((LAST_NIGHT, FILES), (time.time() + 60, ['ben/files/list.txt'])):
            entries = {name: {'copy': Path(name).name, 'sha256': digest(FILES[name])} for name in listed}
            with gzip.open(lists / time.strftime('%Y%m%dT%H%M%SZ.json.gz', time.gmtime(made)), 'wt') as out:
                json.dump({'format': 'neko-inventory-v2', 'files': entries}, out)
        self.assertEqual(self.run_once(), steps.BACK)
        self.assert_back()

    def test_it_is_brought_back_without_the_files_nobody_can_read(self):
        self.installed()
        with failing_drive({'map.pdf'}, ['2']) as asked:
            self.postgres.cut_at = 3  # the power goes while the database loads
            with contextlib.suppress(PowerCut):
                self.run_once()
            self.assertEqual(self.run_once(), steps.BACK)
        self.assertEqual(len(asked), 1)  # remembered over the power cut
        self.assertEqual(steps.Journal(self.config).fact(bring_back.LOSSES), [steps.NEXTCLOUD])
        self.assertTrue((cloud_files(self.config) / 'ana/files/letter.odt').exists())
        self.assertIn('ana/files/trip/map.pdf', (self.server.data / nextcloud_anew.LIST_FILE).read_text())
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 3})

    def test_a_drive_whose_folders_cannot_be_read_is_never_taken_for_an_empty_one(self):
        self.installed()
        stop = mock.patch.object(bring_back.questions, 'ask', return_value=bring_back.RETRY)
        with unreadable(self.server.usb / 'nextcloud'), stop, self.assertRaises(bring_back.StoppedHere):
            self.run_once()
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 0})

    def test_a_drive_that_went_since_is_not_taken_for_an_empty_one(self):
        self.dump(self.server.media / nextcloud_restore.DUMPS_DIR)
        self.installed()
        with (
            mock.patch.object(nextcloud_anew, 'wait_for_files', return_value=None),
            self.assertRaises(bring_back.StoppedHere),
        ):
            self.server.plugged_in = False
            self.run_once()
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 0})

    def test_a_file_at_which_the_drive_stops_is_got_past(self):
        """Nothing reads the files before their copying does."""
        self.dump(self.server.media / nextcloud_restore.DUMPS_DIR)
        for number in range(20):
            (self.server.usb / f'nextcloud/ana/files/{number:02}.odt').write_bytes(b'text')
        self.installed()
        stop = mock.patch.object(bring_back.questions, 'ask', return_value=bring_back.RETRY)
        for tries in range(1, 4):
            with StoppingDrive(self.server.usb, '03.odt').connected(), stop:
                with contextlib.suppress(bring_back.StoppedHere):
                    self.run_once()
            if steps.Journal(self.config).state(steps.NEXTCLOUD) == steps.BACK:
                break
        self.assertEqual(tries, 2)
        self.assertEqual(len(list((cloud_files(self.config) / 'ana/files').glob('*.odt'))), 20)

    def test_a_failing_drive_can_be_tried_again_or_left_out(self):
        self.installed()
        with failing_drive({'map.pdf'}, ['1', '3']), self.assertRaises(bring_back.StoppedHere):
            self.run_once()
        self.assertEqual(steps.Journal(self.config).state(steps.NEXTCLOUD), steps.WAITING)
        with failing_drive({'map.pdf'}, ['3']):
            self.assertEqual(self.run_once(), steps.WITHOUT)
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 0})

    def test_with_nobody_there_the_new_nextcloud_is_stopped_and_not_left_running(self):
        """People would add to it what the old database then replaces."""
        self.assertIsNone(nextcloud_anew.nobody_there(self.server.ctx, BASE, self.postgres))  # nothing waits
        self.installed()
        with (
            mock.patch.object(nextcloud_anew.app_replace, 'stopped') as stopped,
            mock.patch.object(nextcloud_anew.guided_setup, 'interactive', return_value=False) as interactive,
        ):
            for base in (BASE, None):
                self.assertEqual(
                    nextcloud_anew.nobody_there(self.server.ctx, base, self.postgres)['status'], 'needs_setup'
                )
            self.assertEqual(stopped.call_args_list, [mock.call('nextcloud')] * 2)
            interactive.return_value = True
            self.assertIsNone(nextcloud_anew.nobody_there(self.server.ctx, BASE, self.postgres))
        step = inspect.getsource(nextcloud_step.run)
        self.assertLess(step.index('nobody_there(ctx, base)'), step.index('or_put_back('))

    def test_with_nobody_there_a_nextcloud_people_use_goes_on(self):
        self.installed()
        self.postgres.people = 1
        with (
            mock.patch.object(nextcloud_anew.app_replace, 'stopped') as stopped,
            mock.patch.object(nextcloud_anew.guided_setup, 'interactive', return_value=False),
        ):
            silent = mock.Mock(side_effect=OSError('docker does not answer'))
            self.assertEqual(nextcloud_anew.nobody_there(self.server.ctx, BASE, silent)['status'], 'needs_setup')
            self.assertIsNone(nextcloud_anew.nobody_there(self.server.ctx, BASE, self.postgres))
        stopped.assert_not_called()
        self.assertEqual(steps.Journal(self.config).state(steps.NEXTCLOUD), steps.HAS_DATA)
        self.assertIn(nextcloud_anew.IN_USE, self.server.said)

    def test_a_new_nextcloud_people_use_is_never_replaced(self):
        self.installed()
        self.postgres.people = 1
        self.run_once()
        self.assertEqual(steps.Journal(self.config).state(steps.NEXTCLOUD), steps.HAS_DATA)
        self.assertEqual(self.postgres.databases, {'postgres': 0, 'nextcloud': 0})
        self.assertEqual(list(cloud_files(self.config).iterdir()), [])

    def test_without_the_usb_drive_it_waits_for_the_files(self):
        """The database copy is on the media drive: loaded alone, it would lose its files' list and
        every share."""
        self.dump(self.server.media / nextcloud_restore.DUMPS_DIR)
        self.server.plugged_in = False
        self.installed()
        self.assertEqual(self.run_once(), steps.WAITING)
        self.assertEqual((self.waiting['status'], self.postgres.databases['nextcloud']), ('needs_setup', 0))
        self.assertTrue(nextcloud_anew.waits_for_files(self.config))
        self.assertIn(nextcloud_anew.FILES_FIRST, ' '.join(bring_back_summary.lines(self.config)))
        self.assertEqual(self.run_once(answer=False), steps.WAITING)
        self.server.plugged_in = True
        self.assertEqual(self.run_once(), steps.BACK)
        self.assert_back()

    def test_files_that_are_gone_are_waited_for_only_once(self):
        self.dump(self.server.media / nextcloud_restore.DUMPS_DIR)
        self.server.plugged_in = False
        self.installed()
        self.run_once(answer=True)  # the first run asks nothing
        self.assertEqual(self.postgres.databases['nextcloud'], 0)
        self.assertEqual(self.run_once(answer=True), steps.BACK)
        self.assertEqual(self.postgres.databases['nextcloud'], 3)

    def with_keys(self, secret, salt):
        return f"<?php $CONFIG = array(\n  'passwordsalt' => '{salt}',\n  'secret' => '{secret}',\n  'dbuser' => 'oc_admin',\n);"

    def test_the_old_servers_own_keys_come_with_its_database(self):
        """Two-step sign-in, the devices' sign-ins and saved passwords are locked with them."""
        self.installed()
        new = self.server.data / nextcloud_restore.CONFIG_PHP
        new.write_text(self.with_keys('new/secret', 'newsalt'))
        opened = self.server.home / 'nekoserver-passwords-1' / nextcloud_restore.CONFIG_PHP
        opened.parent.mkdir(parents=True)
        opened.write_text(self.with_keys(r"old\\1+/sec\'ret", 'oldsalt'))
        steps.Journal(self.config).note(opened_list=str(self.server.home / 'nekoserver-passwords-1'))
        self.assertEqual(self.run_once(), steps.BACK)
        self.assertEqual(new.read_text(), opened.read_text())
        self.assertNotIn('own keys', ' '.join(bring_back_summary.lines(self.config)))

    def test_keys_that_cannot_be_had_are_said_with_what_that_means(self):
        self.installed()
        new = self.server.data / nextcloud_restore.CONFIG_PHP
        new.write_text(self.with_keys('new', 'newsalt'))
        self.assertEqual(self.run_once(), steps.BACK)
        self.assertEqual(new.read_text(), self.with_keys('new', 'newsalt'))
        rows = dict(bring_back_summary.said(self.config)[1])
        self.assertIn('backup code', rows[bring_back_summary.NEXTCLOUD_KEYS])

    def test_a_nightly_backup_that_is_not_sealed_gives_them_too(self):
        night = self.server.media / nextcloud_restore.NIGHTLY_DIR / 'snapshot-1-1'
        (night / 'tree/appdata/nextcloud/html/config').mkdir(parents=True)
        (night / 'tree' / nextcloud_restore.CONFIG_PHP).write_text(self.with_keys('old', 'oldsalt'))
        with tarfile.open(night / 'data.tar', 'w') as tar:
            tar.add(night / 'tree/appdata', 'appdata')
        (night / 'nextcloud.sql').write_bytes(SQL)
        sums = {'data': digest((night / 'data.tar').read_bytes()), 'database': digest(SQL)}
        paths = {'data': ['appdata/nextcloud/html', 'compose/nextcloud']}
        manifest = {'format': 'neko-maintenance-v1', 'kind': 'nextcloud-nightly', 'apps': ['nextcloud'], 'paths': paths}
        (night / 'manifest.json').write_text(json.dumps({**manifest, 'created_at': 1.0, 'sha256': sums}))
        copy = {'folder': str(night), 'name': 'nextcloud.sql', 'on_usb': False}
        old = nextcloud_anew.old_settings(steps.Journal(self.config), copy)
        self.assertEqual(nextcloud_anew.own_keys(old), {'secret': b'old', 'passwordsalt': b'oldsalt'})

    def test_stopping_to_try_again_leaves_it_stopped(self):
        """Also when the versions differ, which shows before anything is loaded."""
        self.installed()
        (self.server.data / nextcloud_restore.VERSION_PHP).write_text("$OC_VersionString = '32.0.3';")
        nextcloud_anew.checked_run.reset_mock()
        with self.assertRaises(RuntimeError):
            self.run_once(answer=False)
        self.assertIn('stop', nextcloud_anew.checked_run.call_args.args[0])

    def test_a_copy_that_does_not_load_leaves_the_new_nextcloud_as_it_was(self):
        self.installed()
        self.postgres.refuses_the_copy = True
        with self.assertRaises(RuntimeError):
            self.run_once(answer=False)
        self.assertEqual(self.postgres.databases['nextcloud'], 0)
        self.assertEqual(self.run_once(answer=True), steps.WITHOUT)

    def test_a_copy_of_another_major_version_is_not_loaded(self):
        """The person's settings named another image than the one the copy needs."""
        self.installed()
        (self.server.data / nextcloud_restore.VERSION_PHP).write_text("$OC_VersionString = '32.0.3';")
        self.assertEqual(self.run_once(answer=True), steps.WITHOUT)
        self.assertIn('31.0.8', steps.Journal(self.config).why(steps.NEXTCLOUD))
        self.assertEqual(self.postgres.databases['nextcloud'], 0)

    def test_files_nextcloud_encrypted_are_said_and_left(self):
        for path in FILES:
            if path.startswith('ana/'):
                (self.server.usb / 'nextcloud' / path).write_bytes(b'HBEGIN:cipher')
        self.installed()
        self.run_once()
        self.assertEqual([p for p in (cloud_files(self.config) / 'ana').rglob('*') if p.is_file()], [])
        self.assertTrue((cloud_files(self.config) / 'ben/files/list.txt').is_file())
        self.assertTrue(any('ana' in line and 'encrypted' in line for line in self.server.said))


if __name__ == '__main__':
    unittest.main()
