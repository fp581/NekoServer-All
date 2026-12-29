"""The Restore page's own program (restore_page.py): what it finds, what it shows before a
restore, every kind restored into a new folder, and what it never does: replace a file, run
beside a backup, or let a password or a file's name into the server's log."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_secrets  # noqa: E402
import migrate  # noqa: E402
import recovery_tools  # noqa: E402
import recovery_wizard as wizard  # noqa: E402
import restore_page  # noqa: E402
import snapshot_restore  # noqa: E402
from roomy import roomy_drive  # noqa: E402
from test_snapshot_restore import make  # noqa: E402
from test_usb_app_settings import NIGHT, seal  # noqa: E402

PASSWORD = 'correct horse'
APP_PASSWORD = b'Jellyfin password: s3cret-word\n'
OLD, NEW = '20261025T030000Z', '20261101T030000Z'
PHOTO = 'library/amy/2026/Birthday cake.jpg'
SETTINGS = {
    'appdata/jellyfin/system.xml': b'<jellyfin/>',
    'appdata/sonarr/config.xml': b'<sonarr/>',
    'compose/jellyfin/compose.yaml': b'services: {}\n',
}


def sha(body):
    return hashlib.sha256(body).hexdigest()


class Page(unittest.TestCase):
    """A server in a temporary folder, and the page's requests to it."""

    def setUp(self):
        roomy_drive(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media, self.data, self.usb = self.root / 'hdd', self.root / 'ssd', self.root / 'usb'
        for folder in (self.media, self.data / 'installer', self.usb, self.root / 'home'):
            folder.mkdir(parents=True)
        self.run_dir, self.state = self.root / 'run/restore', self.root / 'etc/restore'
        self.config = {
            'media_mount': str(self.media),
            'data_mount': str(self.data),
            'photos': {'archive_dir': 'photos/archive', 'external_backup_uuid': 'usb-1'},
            'nextcloud': {'enabled': True},
            'media': {'services': ['jellyfin', 'sonarr'], 'uid': os.getuid(), 'gid': os.getgid()},
        }
        self.settings = self.root / 'config.json'
        self.settings.write_text(json.dumps(self.config))
        self.printed = io.StringIO()
        real = snapshot_restore.restore

        def without_owners(*args, preserve_owners=False, **more):
            self.assertTrue(preserve_owners)  # the apps need their files' owners back
            return real(*args, **more)

        for patched in (
            mock.patch.object(wizard, 'PASSWORDS_HOME', self.root / 'home'),
            mock.patch.object(wizard, 'hdd_ready', return_value=True),
            mock.patch.object(wizard, 'ssd_ready', return_value=True),
            mock.patch.object(wizard.Usb, '__enter__', side_effect=lambda *_: self.usb),
            mock.patch.object(wizard.Usb, '__exit__', return_value=None),
            mock.patch.object(snapshot_restore, 'restore', side_effect=without_owners),
            mock.patch.object(restore_page, 'OPERATION_LOCK', self.root / 'operation.lock'),
            mock.patch.object(restore_page, 'SETUP_LOCK', self.root / 'setup.lock'),
            mock.patch.object(migrate, 'unfinished_job', return_value=None),
            mock.patch.object(recovery_tools, 'mounted_here', return_value=True),
            mock.patch.dict(os.environ, {'TZ': 'UTC', 'SUDO_UID': '', 'SUDO_GID': ''}),
        ):
            patched.start()
            self.addCleanup(patched.stop)
        time.tzset()
        self.addCleanup(time.tzset)

    def write(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def backup(self, root, runs, extra=()):
        """A backup of files as the weekly copy leaves it: `runs` {time: {path: content}}, each
        with its list and every content's checksum."""
        sums = {}
        for stamp, files in runs.items():
            for path, body in files.items():
                self.write(root / path, body)
                sums[path] = sha(body)
            entries = {p: {'copy': Path(p).name, 'sha256': sha(b)} for p, b in files.items()}
            listed = json.dumps({'format': 'neko-inventory-v2', 'files': entries}).encode()
            self.write(root / '.neko-inventory' / f'{stamp}.json.gz', gzip.compress(listed))
        for path, body in extra:
            self.write(root / path, body)
        ledger = {'format': 'neko-ledger-v1', 'entries': {path: {'sha256': found} for path, found in sums.items()}}
        (root / wizard.LEDGER_NAME).write_text(json.dumps(ledger))

    def photos(self, root):
        first = {PHOTO: b'cake', 'upload/amy/ab/cat.jpg': b'cat', 'upload/amy/ab/dog.jpg': b'dog'}
        self.backup(root, {OLD: first, NEW: {k: v for k, v in first.items() if 'dog' not in k}})

    def ask(self, job, **fields):
        """One request, as the control service hands it over; the job's answer."""
        self.run_dir.mkdir(parents=True, exist_ok=True)
        request = self.run_dir / 'request.json'
        request.write_text(json.dumps({'job': job, 'id': job + '-1', **fields}))
        request.chmod(0o600)
        with contextlib.redirect_stdout(self.printed), contextlib.redirect_stderr(self.printed):
            self.assertEqual(restore_page.run(self.settings, request, self.state), 0)
        self.assertFalse(request.exists())
        name = restore_page.JOBS[job][1]
        folder = self.state if name == 'result' else self.run_dir
        return json.loads((folder / f'{name}.json').read_text())

    def kinds(self):
        return {kind['kind']: kind for kind in self.ask('look')['kinds']}

    def restore(self, password='', **choice):
        """Checked, then restored: (the check, the result, the restore's folder)."""
        plan = self.ask('check', **choice)
        self.assertEqual(plan['state'], 'done', plan['message'])
        done = self.ask('restore', plan=plan['id'], password=password)
        return plan, done, Path(plan['target'])

    def files_in(self, folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class LookTests(Page):
    def test_a_server_without_backups_says_so_for_each_kind(self):
        kinds = self.kinds()
        self.assertEqual(set(kinds), {'photos', 'cloud', 'passwords', 'apps'})
        for name, kind in kinds.items():
            self.assertEqual(kind['places'], [])
            self.assertIn(restore_page.NONE_FOUND[name], kind['notes'])

    def test_photos_name_both_places_their_dates_and_the_newest(self):
        self.photos(self.media / 'photos/archive')
        self.backup(self.usb, {OLD: {PHOTO: b'cake'}})
        photos = self.kinds()['photos']
        hdd, usb = photos['places']
        self.assertEqual((hdd['place'], usb['place']), ('hdd', 'usb'))
        self.assertIn(str(self.media / 'photos/archive'), hdd['words'])
        self.assertEqual(
            [(b['id'], b['recommended']) for b in hdd['backups']],
            [(f'hdd:{NEW}.json.gz', True), ('hdd:everything', False), (f'hdd:{OLD}.json.gz', False)],
        )
        self.assertIn('2026-11-01 03:00 UTC', hdd['backups'][0]['words'])
        self.assertEqual(photos['newest'], 'The newest backup is on the media drive: 2026-11-01 03:00 UTC.')

    def test_a_backup_without_lists_offers_everything_it_saved(self):
        self.write(self.media / 'photos/archive' / PHOTO, b'cake')
        (place,) = self.kinds()['photos']['places']
        self.assertEqual([(b['id'], b['recommended']) for b in place['backups']], [('hdd:everything', True)])
        self.assertEqual(place['notes'], [wizard.NO_INVENTORY])

    def test_app_settings_name_the_apps_of_each_night(self):
        make(self.media / wizard.APP_NIGHTS / NIGHT, snapshot_restore.APPS, SETTINGS)
        (place,) = self.kinds()['apps']['places']
        (night,) = place['backups']
        self.assertEqual(
            (night['id'], night['apps'], night['password']), (f'hdd:{NIGHT}', ['jellyfin', 'sonarr'], False)
        )

    def test_the_usb_drive_in_use_is_said_and_the_media_drive_still_listed(self):
        self.photos(self.media / 'photos/archive')
        busy = RuntimeError('the weekly USB copy is using the USB backup drive right now')
        with mock.patch.object(wizard.Usb, '__enter__', side_effect=busy):
            found = self.ask('look')
        self.assertFalse(found['usb'])
        self.assertIn('the weekly USB copy is using', found['notes'][0])
        self.assertEqual([p['place'] for p in found['kinds'][0]['places']], ['hdd'])

    def test_a_restore_that_did_not_finish_is_named(self):
        cut = self.media / 'restored/photos-1'
        cut.mkdir(parents=True)
        wizard.incomplete_mark(cut).write_text('cut off')
        opened = self.media / 'restored/.apps-1-opening'
        opened.mkdir()
        whole = self.media / 'restored/photos-2'
        whole.mkdir()
        self.assertEqual(self.ask('look')['unfinished'], [str(cut), str(opened)])


class NamesTests(Page):
    def setUp(self):
        super().setUp()
        self.photos(self.media / 'photos/archive')
        self.choice = {'what': 'photos', 'backup': f'hdd:{NEW}.json.gz'}

    def test_folders_come_first_then_files_with_their_size(self):
        top = self.ask('names', **self.choice)
        self.assertEqual([(e['name'], e['type'], e['files']) for e in top['entries']], [
            ('library', 'folder', 1), ('upload', 'folder', 1)
        ])  # fmt: skip
        inside = self.ask('names', **self.choice, folder='upload/amy/ab')
        (cat,) = inside['entries']
        self.assertEqual((cat['name'], cat['path'], cat['bytes']), ('cat.jpg', 'upload/amy/ab/cat.jpg', 3))

    def test_each_date_lists_the_files_of_that_date(self):
        old = self.ask('names', what='photos', backup=f'hdd:{OLD}.json.gz', folder='upload/amy/ab')
        self.assertEqual([e['name'] for e in old['entries']], ['cat.jpg', 'dog.jpg'])

    def test_a_word_finds_files_in_every_folder(self):
        found = self.ask('names', **self.choice, find='CAKE')
        self.assertEqual([e['name'] for e in found['entries']], [PHOTO])

    def test_a_long_list_is_cut_and_says_so(self):
        with mock.patch.dict(restore_page.FACTS, {'names_limit': 1}):
            top = self.ask('names', **self.choice)
        self.assertEqual((len(top['entries']), top['more']), (1, True))

    def test_a_path_outside_the_backup_lists_nothing(self):
        self.write(self.root / 'secret.txt', b'secret')
        for folder in ('../..', '/', str(self.root)):
            self.assertEqual(self.ask('names', **self.choice, folder=folder)['entries'], [], folder)

    def test_a_name_that_is_not_text_is_counted_not_sent(self):
        self.write(self.media / 'photos/archive/upload/amy/ab' / os.fsdecode(b'\xff.jpg'), b'x')
        listed = self.ask('names', what='photos', backup='hdd:everything', folder='upload/amy/ab')
        self.assertEqual((len(listed['entries']), listed['not_shown']), (2, 1))


class RestoreFilesTests(Page):
    def test_photos_of_a_date_go_into_the_folder_the_check_named(self):
        self.photos(self.media / 'photos/archive')
        plan, done, target = self.restore(what='photos', backup=f'hdd:{NEW}.json.gz')
        self.assertEqual(target.parent, self.media / 'restored')
        rows = dict(plan['rows'])
        self.assertIn('2 files', rows['Which files'])
        self.assertIn('free space where it goes', rows['Size'])
        self.assertIn(str(target), rows['Into'])
        self.assertTrue(rows['Overwritten'].startswith('nothing.'))
        self.assertEqual(self.files_in(target), {PHOTO: b'cake', 'upload/amy/ab/cat.jpg': b'cat'})
        self.assertEqual((done['state'], done['files']), ('done', 2))
        self.assertEqual(done['message'], f'2 files were restored into {target}.')
        self.assertFalse(wizard.incomplete_mark(target).exists())

    def test_one_file_and_one_folder(self):
        self.photos(self.media / 'photos/archive')
        plan, _, target = self.restore(what='photos', backup='hdd:everything', path=PHOTO)
        self.assertEqual(self.files_in(target), {PHOTO: b'cake'})
        self.assertEqual(dict(plan['rows'])['Only'], PHOTO)
        _, _, target = self.restore(what='photos', backup=f'hdd:{OLD}.json.gz', path='upload/amy')
        self.assertEqual(set(self.files_in(target)), {'upload/amy/ab/cat.jpg', 'upload/amy/ab/dog.jpg'})

    def test_nextcloud_files_of_one_person_only(self):
        files = {'amy/files/Taxes 2026.pdf': b'taxes', 'bob/files/note.txt': b'bob'}
        self.backup(self.usb / 'nextcloud', {NEW: files})
        self.assertEqual(self.kinds()['cloud']['places'][0]['who'], ['amy', 'bob'])
        _, done, target = self.restore(what='cloud', who='amy', backup=f'usb:{NEW}.json.gz')
        self.assertEqual(self.files_in(target), {'files/Taxes 2026.pdf': b'taxes'})
        self.assertIn('Sign in as amy', ' '.join(done['next']))
        gone = self.ask('check', what='cloud', who='../amy', backup=f'usb:{NEW}.json.gz')
        self.assertEqual((gone['state'], gone['message']), ('refused', restore_page.GONE))

    def test_a_damaged_file_is_left_out_and_said(self):
        self.photos(self.media / 'photos/archive')
        self.write(self.media / 'photos/archive' / PHOTO, b'CAKE')
        _, done, target = self.restore(what='photos', backup='hdd:everything')
        self.assertEqual(done['state'], 'partial')
        self.assertIn(restore_page.NOT_ALL, done['notes'])
        self.assertEqual((target / wizard.DAMAGED_AS_IS / PHOTO).read_bytes(), b'CAKE')

    def test_no_file_name_reaches_the_log_or_the_answer_that_stays(self):
        self.photos(self.media / 'photos/archive')
        choice = {'what': 'photos', 'backup': f'hdd:{NEW}.json.gz'}
        self.ask('names', **choice, folder='upload/amy/ab')
        self.restore(**choice, path=PHOTO)
        kept = (self.state / 'result.json').read_text()
        for name in ('Birthday', 'cat.jpg'):
            self.assertNotIn(name, self.printed.getvalue())
            self.assertNotIn(name, kept)
        # The names listed for the page go once the restore is done.
        self.assertEqual(sorted(p.name for p in self.run_dir.iterdir()), ['found.json', 'lock'][1:])


class RefusalTests(Page):
    def setUp(self):
        super().setUp()
        self.photos(self.media / 'photos/archive')
        self.choice = {'what': 'photos', 'backup': f'hdd:{NEW}.json.gz'}

    def refused(self, plan='check-1'):
        done = self.ask('restore', plan=plan)
        self.assertEqual(done['state'], 'refused')
        self.assertFalse((self.media / 'restored').exists())
        return done['message']

    def test_no_room_is_said_with_both_numbers_before_anything_starts(self):
        small = shutil._ntuple_diskusage(total=10**12, used=10**12 - 2 * 10**9, free=2 * 10**9)
        with mock.patch('shutil.disk_usage', return_value=small):
            plan = self.ask('check', **self.choice)
        self.assertEqual(plan['state'], 'refused')
        self.assertIn('needs 7 bytes', plan['message'])
        self.assertIn('only 2.0 GB free', plan['message'])
        self.assertEqual(self.refused(), restore_page.NOT_CHECKED)

    def test_a_full_drive_since_the_check_stops_the_restore_too(self):
        self.ask('check', **self.choice)
        small = shutil._ntuple_diskusage(total=10**12, used=10**12, free=0)
        with mock.patch('shutil.disk_usage', return_value=small):
            self.assertIn('There is not enough free space', self.refused())

    def test_only_the_restore_that_was_checked_is_done(self):
        self.ask('check', **self.choice)
        self.assertEqual(self.refused(plan='another'), restore_page.NOT_CHECKED)
        self.assertEqual(self.refused(plan=''), restore_page.NOT_CHECKED)

    def test_it_waits_for_every_other_task(self):
        self.ask('check', **self.choice)
        with restore_page.hold_operation(restore_page.OPERATION_LOCK):
            self.assertIn(restore_page.OPERATION_BUSY, self.refused())
        with restore_page.hold_operation(restore_page.SETUP_LOCK):
            self.assertEqual(self.refused(), restore_page.SETUP_RUNNING)
        with restore_page.hold_operation(self.data / 'installer/recovery.lock'):
            self.assertEqual(self.refused(), restore_page.BACKUP_RUNNING)
        with mock.patch.object(migrate, 'unfinished_job', return_value='A drive move is not finished yet'):
            self.assertEqual(self.refused(), 'A drive move is not finished yet. Try again when it has finished.')

    def test_two_jobs_of_the_page_never_run_together(self):
        self.ask('look')
        with restore_page.one_at_a_time(self.run_dir):
            self.ask('look')
        self.assertIn(restore_page.FACTS['busy'], self.printed.getvalue())

    def test_a_folder_made_since_the_check_is_never_written_into(self):
        plan = self.ask('check', **self.choice)
        target = Path(plan['target'])
        self.write(target / 'mine.txt', b'mine')
        done = self.ask('restore', plan=plan['id'])
        self.assertEqual(done['state'], 'refused')
        self.assertIn('already exists', done['message'])
        self.assertEqual(self.files_in(target), {'mine.txt': b'mine'})

    def test_without_the_media_drive_nothing_is_restored(self):
        with mock.patch.object(wizard, 'hdd_ready', return_value=False):
            plan = self.ask('check', **self.choice)
        self.assertEqual(plan['message'], restore_page.MEDIA_AWAY)

    def test_a_request_anyone_else_could_write_is_not_used(self):
        self.run_dir.mkdir(parents=True)
        request = self.run_dir / 'request.json'
        request.write_text(json.dumps({'job': 'look', 'id': 'x'}))
        request.chmod(0o666)
        with contextlib.redirect_stdout(self.printed):
            restore_page.run(self.settings, request, self.state)
        self.assertFalse((self.run_dir / 'found.json').exists())


class CutOffTests(Page):
    def setUp(self):
        super().setUp()
        self.photos(self.media / 'photos/archive')
        self.plan = self.ask('check', what='photos', backup=f'hdd:{NEW}.json.gz')
        self.target = Path(self.plan['target'])

    def test_a_power_cut_leaves_a_marked_folder_and_an_answer_that_says_so(self):
        """Killed in the middle, nothing more can be written: what was written before says it."""
        with (
            mock.patch.object(wizard, 'copy_each', side_effect=SystemExit),
            self.assertRaises(SystemExit),
        ):
            self.ask('restore', plan=self.plan['id'])
        left = json.loads((self.state / 'result.json').read_text())
        self.assertEqual(left['state'], 'working')
        self.assertIn(str(self.target), left['cut_off'])
        self.assertIn('holds only part of the files', left['cut_off'])
        self.assertEqual(self.ask('look')['unfinished'], [str(self.target)])

    def test_a_failure_names_the_folder_and_keeps_its_mark(self):
        full = OSError(28, 'No space left on device', '/mnt/Birthday cake.jpg')
        with mock.patch.object(wizard, 'copy_checked_into', side_effect=full):
            done = self.ask('restore', plan=self.plan['id'])
        self.assertEqual(done['state'], 'failed')
        self.assertIn(f'The folder {self.target} holds only part of the files', done['message'])
        self.assertNotIn('Birthday', done['message'])
        self.assertTrue(wizard.incomplete_mark(self.target).exists())

    def test_a_restore_that_made_no_folder_leaves_no_mark(self):
        with mock.patch.object(wizard.Checked, 'begin', side_effect=RuntimeError('no')):
            done = self.ask('restore', plan=self.plan['id'])
        self.assertEqual(done['message'], 'no. Nothing was restored.')
        self.assertFalse(wizard.incomplete_mark(self.target).exists())

    def test_progress_counts_files_and_bytes(self):
        written = []
        page = mock.Mock(write=lambda *a, **k: written.append(k))
        clock = iter((0, 0.5, 2))
        progress = restore_page.Progress(page, 3, 30, clock=lambda: next(clock))
        for size in (10, 10, 10):
            progress(size)
        self.assertEqual([w['files_done'] for w in written], [1, 3])
        self.assertEqual((written[-1]['bytes_done'], written[-1]['bytes_total']), (30, 30))
        self.ask('restore', plan=self.plan['id'])
        self.assertFalse((self.run_dir / 'progress.json').exists())


class AppSettingsTests(Page):
    def setUp(self):
        super().setUp()
        self.night = self.media / wizard.APP_NIGHTS / NIGHT
        make(self.night, snapshot_restore.APPS, SETTINGS)

    def test_one_apps_settings_with_the_commands_that_put_them_in_place(self):
        with mock.patch.object(restore_page.backup_origin, 'restored_from') as released:
            plan, done, target = self.restore(what='apps', who='jellyfin', backup=f'hdd:{NIGHT}')
        got = self.files_in(target)
        got.pop(snapshot_restore.REPORT_NAME)
        self.assertEqual(got, {'appdata/jellyfin/system.xml': b'<jellyfin/>'})
        self.assertEqual((plan['files'], done['files']), (1, 1))
        live = self.data / 'appdata/jellyfin'
        self.assertEqual(done['commands'], [
            'sudo docker stop neko-jellyfin-jellyfin-1',
            f'sudo mv {live} {live}.before && sudo cp -a {target}/appdata/jellyfin {self.data}/appdata/',
            'sudo docker start neko-jellyfin-jellyfin-1',
        ])  # fmt: skip
        # The other apps of an old drive's backup are still only there, so it is kept.
        released.assert_not_called()

    def test_an_app_that_was_removed_is_put_in_place_without_its_container(self):
        choice = {'what': 'apps', 'who': 'jellyfin', 'backup': f'hdd:{NIGHT}'}
        live = self.data / 'appdata/jellyfin'
        live.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(restore_page.gateway_tools, 'installed', return_value=False):
            _, done, target = self.restore(**choice)
            kept = f'sudo mv {live} {live}.before && '
            copy = f'sudo cp -a {target}/appdata/jellyfin {self.data}/appdata/'
            self.assertEqual(done['commands'], [kept + copy])
            self.assertIn('Add apps page', ' '.join(done['next']))
            shutil.rmtree(live)
            self.assertEqual(restore_page.app_steps(self.config, 'jellyfin', target)[1], [copy])

    def test_every_apps_settings_let_an_old_drives_backup_go(self):
        with mock.patch.object(restore_page.backup_origin, 'restored_from') as released:
            _, done, target = self.restore(what='apps', backup=f'hdd:{NIGHT}')
        self.assertEqual(set(SETTINGS) - set(self.files_in(target)), set())
        self.assertEqual((done['commands'], done['next']), ([], [restore_page.APP_BY_HAND]))
        released.assert_called_once()

    def test_the_commands_are_the_guides(self):
        guide = (ROOT / 'APP-BACKUPS.md').read_text()
        for line in ('sudo docker stop neko-jellyfin-jellyfin-1', 'sudo docker start neko-jellyfin-jellyfin-1'):
            self.assertIn(line, guide)
        self.assertIn('sudo mv /srv/nekoserver/appdata/jellyfin /srv/nekoserver/appdata/jellyfin.before &&', guide)
        self.assertIn('sudo cp -a FOLDER/appdata/jellyfin /srv/nekoserver/appdata/', guide)
        self.assertIn('## Putting one app\'s settings back', guide)

    def test_an_app_the_night_does_not_hold_is_refused(self):
        plan = self.ask('check', what='apps', who='radarr', backup=f'hdd:{NIGHT}')
        self.assertEqual((plan['state'], plan['message']), ('refused', restore_page.NOTHING_IN_IT))

    def test_a_damaged_night_restores_nothing(self):
        self.write(self.night / 'payload/appdata/jellyfin/system.xml', b'<jellyfim/>')
        plan = self.ask('check', what='apps', who='jellyfin', backup=f'hdd:{NIGHT}')
        done = self.ask('restore', plan=plan['id'])
        self.assertEqual(done['state'], 'failed')
        self.assertTrue(done['message'].endswith('Nothing was restored.'), done['message'])


@unittest.skipUnless(shutil.which('openssl'), 'the openssl command is not installed')
class SealedTests(Page):
    """What opens only with the backup password: the password lists, and the app settings on
    the USB drive."""

    @classmethod
    def setUpClass(cls):
        cls.keys_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.keys_tmp.cleanup)
        cls.keys = Path(cls.keys_tmp.name) / 'keys'
        backup_secrets.create_key(PASSWORD, cls.keys)

    def password_list(self, folder):
        """One list as the runtime seals it: tar | openssl cms -encrypt."""
        accounts = self.root / 'plain/secrets/accounts/APP-CREDENTIALS.txt'
        self.write(accounts, APP_PASSWORD)
        folder.mkdir(parents=True)
        tar = ['tar', '--create', '--file', '-', '-C', str(self.root / 'plain'), 'secrets/accounts']
        archive = subprocess.run(tar, capture_output=True, check=True).stdout
        cert = self.keys / backup_secrets.CERT_NAME
        sealed = folder / backup_secrets.ARCHIVE_NAME
        seal_it = [
            'openssl',
            'cms',
            '-encrypt',
            '-binary',
            '-aes256',
            '-outform',
            'DER',
            '-out',
            str(sealed),
            str(cert),
        ]
        subprocess.run(seal_it, input=archive, check=True)
        for name in (backup_secrets.KEY_NAME, backup_secrets.CERT_NAME):
            shutil.copy(self.keys / name, folder / name)
        sums = {'secrets': sha(sealed.read_bytes())}
        (folder / 'manifest.json').write_text(json.dumps({'format': 'neko-maintenance-v1', 'sha256': sums}))

    def everything_written(self):
        """All the page's own files and output, where no secret may be."""
        kept = [p.read_text() for folder in (self.run_dir, self.state) for p in folder.rglob('*') if p.is_file()]
        return '\n'.join([*kept, self.printed.getvalue()])

    def test_the_password_list_goes_where_only_root_can_look_and_is_never_shown(self):
        self.password_list(self.media / wizard.PASSWORD_LISTS / '1792900000000000-1')
        (place,) = self.kinds()['passwords']['places']
        backup = place['backups'][0]
        self.assertTrue(backup['password'])
        plan = self.ask('check', what='passwords', backup=backup['id'])
        self.assertTrue(plan['password'])
        without = self.ask('restore', plan=plan['id'])
        self.assertEqual((without['state'], without['message']), ('refused', restore_page.NO_PASSWORD))
        wrong = self.ask('restore', plan=plan['id'], password='wrong-horse')
        self.assertEqual(wrong['state'], 'failed')
        self.assertIn('Nothing was restored.', wrong['message'])
        self.assertEqual(list((self.root / 'home').iterdir()), [])
        done = self.ask('restore', plan=plan['id'], password=PASSWORD)
        self.assertEqual(done['state'], 'done', done['message'])
        target = Path(plan['target'])
        self.assertEqual(target.parent, self.root / 'home')
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        listed = target / 'secrets/accounts/APP-CREDENTIALS.txt'
        self.assertEqual(listed.read_bytes(), APP_PASSWORD)
        self.assertEqual(done['commands'], [f'sudo cat {listed}'])
        for secret in (PASSWORD, 'wrong-horse', 's3cret-word'):
            self.assertNotIn(secret, self.everything_written())

    def test_the_usb_drives_app_settings_open_with_the_backup_password(self):
        night = self.root / 'night' / NIGHT
        make(night, snapshot_restore.APPS, SETTINGS)
        seal(night, self.usb / 'app-settings' / NIGHT, self.keys, self.root)
        (place,) = self.kinds()['apps']['places']
        # It is encrypted, so this server's own apps are offered (Bazarr comes with Sonarr).
        self.assertEqual(place['backups'][0]['apps'], ['bazarr', 'jellyfin', 'sonarr'])
        plan, done, target = self.restore(PASSWORD, what='apps', who='sonarr', backup=f'usb:{NIGHT}')
        self.assertTrue(plan['password'])
        self.assertEqual(done['state'], 'done', done['message'])
        self.assertEqual((target / 'appdata/sonarr/config.xml').read_bytes(), b'<sonarr/>')
        self.assertFalse((target / 'appdata/jellyfin').exists())
        # The opened copy is gone again.
        self.assertEqual([p.name for p in target.parent.iterdir()], [target.name])
        self.assertNotIn(PASSWORD, self.everything_written())


if __name__ == '__main__':
    unittest.main()
