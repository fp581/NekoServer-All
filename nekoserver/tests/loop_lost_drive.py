"""A lost drive replaced and its photos brought back, on loop devices (root tier): the real erase, the
real mounts and the real copy, with the server stopped at each step. Setup and Docker are faked: the
fake setup only opens the new drive in its place, as setup's storage step does.

Run as root through tests/storage-loop-tests.sh (it sets NEKOSERVER_STORAGE_TEST=1, under which loop
devices are the only disks). Never part of the ordinary unit run: it makes loop devices."""

import contextlib
import functools
import gc
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import disk_contents  # noqa: E402
import lost_drive  # noqa: E402
import lost_files  # noqa: E402
import migrate  # noqa: E402
import recovery_wizard as wizard  # noqa: E402
import restoring_list  # noqa: E402
import storage_jobs  # noqa: E402
from neko_common import FILES_BACK, FILES_WAITING  # noqa: E402

MIB = 1024 * 1024
ROOT = os.name == 'posix' and os.geteuid() == 0 and os.environ.get(storage_jobs.TEST_FLAG) == '1'
RUN = '20261101T030000Z'
PHOTOS = {'upload/amy/ab/cat.jpg': b'cat' * 1000, 'library/amy/2026/dog.jpg': b'dog' * 1000}
USB = {'on': 'backup', 'id': 'usb:newest'}


class Cut(BaseException):
    """The server stops here: nothing after it runs."""


def sh(*argv, stdin=None):
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, check=True).stdout.strip()


@unittest.skipUnless(ROOT, 'makes loop devices: root, through tests/storage-loop-tests.sh')
class OnLoops(unittest.TestCase):
    def setUp(self):
        # Set again for each test: another one of this run takes it away (loop_storage_jobs.py).
        flag = mock.patch.dict(os.environ, {storage_jobs.TEST_FLAG: '1'})
        flag.start()
        self.addCleanup(flag.stop)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.by_id = self.work / 'by-id'
        self.by_id.mkdir()

    def loop(self, name, mib=512):
        # A name of its own: it is the disk's serial number here, and Linux may hold a loop device of an
        # earlier test a moment longer.
        name = f'{os.urandom(4).hex()}-{name}'
        image = self.work / name
        sh('truncate', '-s', f'{mib}M', str(image))
        device = sh('losetup', '-f', '-P', '--show', str(image))
        self.addCleanup(lambda: subprocess.run(['losetup', '-d', device], check=False))
        (self.by_id / f'test-{name}').symlink_to(device)
        return device

    def filled(self, device, fstype, files):
        """A filesystem on the whole of `device`, with `files` in it; its UUID."""
        sh(f'mkfs.{fstype}', device)
        with self.mounted(device) as top:
            for path, body in files.items():
                (top / path).parent.mkdir(parents=True, exist_ok=True)
                (top / path).write_bytes(body)
        self.noted_by_linux(device, fstype)
        return sh('blkid', '-s', 'UUID', '-o', 'value', device)

    def noted_by_linux(self, device, fstype):
        """udev hears of a new filesystem a moment after it was made: waited for, as a person's disk was
        connected long before."""
        until = time.monotonic() + 30
        while sh('lsblk', '-n', '-d', '-o', 'FSTYPE', device) != fstype:
            self.assertLess(time.monotonic(), until, f'udev never noted {fstype} on {device}')
            time.sleep(0.2)

    @contextlib.contextmanager
    def mounted(self, device):
        top = self.work / 'filling'
        top.mkdir(exist_ok=True)
        sh('mount', device, str(top))
        try:
            yield top
        finally:
            sh('umount', str(top))


class ContentsTests(OnLoops):
    def row(self, device, fstype):
        return {'path': device, 'filesystems': [{'path': device, 'fstype': fstype}]}

    def test_each_filesystem_is_looked_into_and_left_as_it_was(self):
        for fstype in ('ext4', 'xfs', 'btrfs', 'exfat', 'vfat'):
            with self.subTest(fstype):
                device = self.loop(f'{fstype}.img')
                self.filled(device, fstype, {})
                self.assertTrue(disk_contents.empty_linux_filesystem(self.row(device, fstype)['filesystems'][0]))
                self.assertFalse(disk_contents.disk_holds_backups(self.row(device, fstype)))
                with self.mounted(device) as top:
                    (top / '.neko-ledger.json').write_text('{}')
                before = self.image(device)
                self.assertFalse(disk_contents.empty_linux_filesystem(self.row(device, fstype)['filesystems'][0]))
                self.assertTrue(disk_contents.disk_holds_backups(self.row(device, fstype)))
                self.assertEqual(self.image(device), before)

    def image(self, device):
        sh('blockdev', '--flushbufs', device)
        with open(device, 'rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()

    def test_a_filesystem_linux_has_not_noted_is_found_on_the_disk_itself(self):
        whole, parted, blank = self.loop('whole.img'), self.loop('parted.img'), self.loop('empty.img')
        sh('mkfs.ext4', '-q', whole)
        sh('sfdisk', parted, stdin='label: gpt\n,\n')
        sh('udevadm', 'settle')
        sh('mkfs.ext4', '-q', f'{parted}p1')
        for device, found in ((whole, whole), (parted, f'{parted}p1')):
            looks_blank = {'path': device, 'filesystems': []}
            self.assertEqual(disk_contents.on_the_disk(looks_blank), [{'path': found, 'fstype': 'ext4'}])
            self.assertTrue(disk_contents.not_shown(looks_blank))
        self.assertFalse(disk_contents.not_shown({'path': blank, 'filesystems': []}))
        self.assertFalse(disk_contents.not_shown(self.row(whole, 'ext4')))

    def test_a_disk_without_a_filesystem_that_opens_is_neither(self):
        device = self.loop('blank.img')
        self.assertFalse(disk_contents.empty_linux_filesystem(self.row(device, 'ext4')['filesystems'][0]))
        self.assertFalse(disk_contents.disk_holds_backups(self.row(device, 'ext4')))


class LostMediaDrive(OnLoops):
    """The media drive is gone; its photos are on the USB backup drive, a loop device too."""

    def setUp(self):
        super().setUp()
        named = storage_jobs.by_id_names
        self.state, self.media = self.work / 'state', self.work / 'media'
        for folder in (
            self.state,
            self.media,
            self.work / 'ssd',
            self.work / 'run',
            self.work / 'usb',
            self.work / 'notes',
        ):
            folder.mkdir()
        self.addCleanup(self.closed)
        self.usb = self.loop('usb.img')
        uuid = self.filled(self.usb, 'ext4', self.photo_backup())
        self.linked(uuid, self.usb)
        self.config = {
            'data_mount': str(self.work / 'ssd'),
            'media_mount': str(self.media),
            'external_backup_mount': str(self.work / 'usb'),
            'storage': {'data_ssd': {}, 'media_hdd': {'uuid': 'gone-for-good', 'fstype': 'ext4'}},
            'locations': {'photos': 'media', 'cloud': 'media', 'music': 'ssd'},
            'photos': {'deploy_immich': True, 'external_backup_uuid': uuid, 'external_backup_fstype': 'ext4'},
            'nextcloud': {'enabled': False},
        }
        self.settings = [self.work / 'my-config.json']
        self.new = self.loop('new.img', 640)
        self.setups = 0
        for patch in (
            mock.patch.object(storage_jobs, 'by_id_names', lambda folder=None: named(self.by_id)),
            mock.patch.object(storage_jobs, 'erase', functools.partial(storage_jobs.erase, folder=self.by_id)),
            mock.patch.object(storage_jobs, 'setup_again', self.setup),
            mock.patch.object(storage_jobs, 'nightly_at_work', lambda config: None),
            mock.patch.object(storage_jobs, 'hand_to_finish'),
            mock.patch.object(storage_jobs, 'DRIVE_WAIT_SECONDS', 0),
            mock.patch.object(migrate, 'nothing_at_work', return_value=None),
            mock.patch('neko_common.OPERATION_LOCK', self.work / 'operation.lock'),
            mock.patch.object(wizard, 'USB_LOCK', self.work / 'usb.lock'),
            mock.patch.object(lost_drive, 'NOTES', self.work / 'notes'),
            mock.patch.object(lost_drive, 'smallest', return_value=16 * MIB),
            # A drive keeps 5 GB free after a restore: more than these loop devices have.
            mock.patch('neko_common.LEAST_KEPT_FREE', 16 * MIB),
            mock.patch.object(lost_files, 'docker'),
            mock.patch('modules.storage.containers_of', lambda app: []),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def closed(self):
        """The new drive let go. A copy that was "cut off" here left its folder open, as this process
        goes on: so it is closed for good only once nothing holds it."""
        gc.collect()
        subprocess.run(['umount', '--lazy', str(self.media)], capture_output=True, check=False)

    def photo_backup(self):
        def sha(body):
            return hashlib.sha256(body).hexdigest()

        entries = {path: {'copy': Path(path).name, 'sha256': sha(body)} for path, body in PHOTOS.items()}
        listed = gzip.compress(json.dumps({'format': 'neko-inventory-v2', 'files': entries}).encode())
        sums = {path: {'sha256': sha(body)} for path, body in PHOTOS.items()}
        ledger = json.dumps({'format': 'neko-ledger-v1', 'entries': sums}).encode()
        return {**PHOTOS, f'.neko-inventory/{RUN}.json.gz': listed, wizard.LEDGER_NAME: ledger}

    def linked(self, uuid, device):
        """udev's name for the filesystem, which some systems do not make for a loop device."""
        link = Path('/dev/disk/by-uuid') / uuid
        if not link.exists():
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(device)
            self.addCleanup(lambda: link.unlink(missing_ok=True))

    def setup(self, job):
        self.setups += 1
        if not os.path.ismount(self.media):
            sh('mount', sh('blkid', '-U', job.config['storage']['media_hdd']['uuid']), str(self.media))

    def given(self):
        return self.config, self.settings, self.state, self.work / 'run', lambda *_: None

    def replace(self):
        self.look()
        [row] = [r for r in storage_jobs.describe(storage_jobs.world_now(self.config)) if r['path'] == self.new]
        disk = {key: row[key] for key in ('by_id', 'serial', 'size_bytes')}
        return self.job(
            'replace_lost',
            place='media',
            uuid='gone-for-good',
            gone_ok=True,
            disk=disk,
            confirm=storage_jobs.confirm_words(row),
            copies={'photos': USB},
        )

    def look(self):
        rows = storage_jobs.describe(storage_jobs.world_now(self.config))
        looked = {'at': 1, 'disks': [storage_jobs.disk_entry(self.config, row, 0, []) for row in rows]}
        storage_jobs.write_state(storage_jobs.LOOK, looked, self.state)

    def job(self, name, **fields):
        request = {'format': storage_jobs.FORMAT, 'id': os.urandom(8).hex(), 'job': name, **fields}
        return storage_jobs.run_request(request, *self.given())

    def starts_again(self):
        storage_jobs.resume(*self.given())
        storage_jobs.finish(*self.given())

    def stopped_at(self, owner, name, when, work, after=False):
        """`work()` with the server stopped at the call of `name` for which `when(its first argument)`."""
        real = getattr(owner, name)

        def called(*given, **named):
            stops = when(given[0] if given else None)
            if stops and not after:
                raise Cut
            done = real(*given, **named)
            if stops:
                raise Cut
            return done

        with mock.patch.object(owner, name, called), self.assertRaises(Cut):
            work()

    def said(self):
        return (storage_jobs.read_state('result.json', self.state) or {}).get('message')

    def photos_state(self):
        return restoring_list.line_of('photos', self.state)['state']

    def restore_the_rest(self):
        storage_jobs.restore_next(*self.given())

    def assert_all_back(self):
        library = self.media / 'photos/immich-library'
        self.assertEqual(self.photos_state(), FILES_BACK, self.said())
        for path, body in PHOTOS.items():
            self.assertEqual((library / path).read_bytes(), body)
        self.assertEqual([p.name for p in self.media.iterdir() if p.name.startswith('nekoserver-')], [])
        self.assertEqual(sh('findmnt', '-n', '-o', 'FSTYPE', str(self.media)), 'ext4')

    def test_from_a_blank_disk_to_every_photo_back(self):
        self.assertEqual(self.replace(), 0, self.said())
        self.restore_the_rest()
        self.assert_all_back()
        self.assertEqual(self.config['replaced_drives']['gone-for-good']['place'], 'media')
        self.assertFalse(os.path.ismount(self.work / 'usb'), 'the USB backup drive is closed again')

    def test_a_cut_in_the_erase_before_the_filesystem_offers_the_disk_again(self):
        for program, after in (('wipefs', False), ('wipefs', True), ('sfdisk', True), ('mkfs.ext4', False)):
            with self.subTest(f'{program} {after}'):
                self.stopped_at(storage_jobs, 'run', lambda argv, p=program: argv[0] == p, self.replace, after)
                self.starts_again()
                self.assertEqual(self.config['storage']['media_hdd']['uuid'], 'gone-for-good')
                self.assertIsNone(storage_jobs.read_state('journal.json', self.state))
        self.assertEqual(self.replace(), 0, self.said())

    def test_a_cut_after_the_filesystem_was_made_never_erases_again(self):
        self.stopped_at(storage_jobs, 'run', lambda argv: argv[0] == 'mkfs.ext4', self.replace, after=True)
        with mock.patch.object(storage_jobs, 'erase', side_effect=AssertionError('erased twice')):
            self.starts_again()
        self.assertTrue(os.path.ismount(self.media), self.said())
        self.assertEqual(self.photos_state(), FILES_WAITING)

    def test_a_cut_in_setup_in_the_copy_and_in_the_rename(self):
        self.stopped_at(storage_jobs, 'setup_again', lambda job: True, self.replace)
        self.starts_again()
        self.assertTrue(os.path.ismount(self.media), self.said())
        self.stopped_at(wizard.Checked, 'write', lambda checked: checked.verified == 1, self.restore_the_rest)
        self.starts_again()
        self.assertEqual(self.photos_state(), FILES_WAITING)
        self.stopped_at(os, 'rename', lambda path: str(path).endswith('/files'), self.restore_the_rest)
        self.starts_again()
        self.assert_all_back()

    def test_an_empty_linux_filesystem_is_used_as_it_is(self):
        uuid = self.filled(self.new, 'xfs', {})
        self.assertEqual(self.replace(), 0, self.said())
        self.assertEqual(self.config['storage']['media_hdd'], {'uuid': uuid, 'fstype': 'xfs'})

    def test_an_earlier_usb_backup_drive_is_not_erased(self):
        uuid = self.filled(self.new, 'ext4', {**self.photo_backup(), 'nextcloud/amy/files/a.txt': b'a'})
        self.assertEqual(self.replace(), 1)
        self.assertIn('holds backups from a NekoServer server', self.said())
        self.assertEqual(sh('blkid', '-s', 'UUID', '-o', 'value', self.new), uuid)


if __name__ == '__main__':
    unittest.main()
