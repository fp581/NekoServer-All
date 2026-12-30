"""Whether a disk is proven empty, and a new drive prepared, on loop devices (root tier).

Run as root through tests/storage-loop-tests.sh, as loop_storage_jobs.py is: with
NEKOSERVER_STORAGE_TEST=1 loop devices are the only disks. The real blkid, wipefs, mkfs and
the others are asked, on real devices: tests/test_empty_drive.py proves the rule itself."""

import functools
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import empty_drive  # noqa: E402
import new_drives  # noqa: E402
import storage_jobs  # noqa: E402
from tests.loop_storage_jobs import MIB, ROOT, sh  # noqa: E402

SMALLEST = 16 * MIB
# Every way to fill a disk that a tool here can do: (the program, its arguments before the disk).
FILLED = {
    'ext4': ('mkfs.ext4', '-q', '-F'),
    'XFS': ('mkfs.xfs', '-q', '-f'),
    'Btrfs': ('mkfs.btrfs', '-q', '-f'),
    'FAT': ('mkfs.vfat', '-I', '-F', '32'),
    'exFAT': ('mkfs.exfat',),
    'NTFS': ('mkfs.ntfs', '-Q', '-F'),
    'swap': ('mkswap', '-q'),
    'LVM': ('pvcreate', '-q', '-f'),
    **{
        f'RAID {kind}': ('mdadm', '--create', '/dev/md/neko-loop', '--run', '--force', '--level=1', '--raid-devices=1')
        + (f'--metadata={kind}',)
        for kind in ('0.90', '1.0', '1.1', '1.2')
    },
}


@unittest.skipUnless(ROOT, 'makes loop devices: root, through tests/storage-loop-tests.sh')
class LoopCase(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.by_id = self.work / 'by-id'
        self.by_id.mkdir()

    def loop(self, name, mib=512):
        image = self.work / name
        sh('truncate', '-s', f'{mib}M', str(image))
        device = sh('losetup', '-f', '-P', '--show', str(image))
        self.addCleanup(lambda: subprocess.run(['losetup', '-d', device], check=False))
        (self.by_id / f'test-{name}').symlink_to(device)
        return image, device

    def described(self, device):
        world = {**storage_jobs.world_now({}), 'by_id': storage_jobs.by_id_names(self.by_id)}
        return next(row for row in storage_jobs.describe(world) if row['path'] == device)

    def look(self, device):
        sh('udevadm', 'settle')
        return empty_drive.look(self.described(device), SMALLEST)


class LookOnLoopTests(LoopCase):
    def test_a_disk_never_written_is_empty_at_every_size(self):
        for mib in (17, 512, 1025, 3000):
            _, device = self.loop(f'blank-{mib}.img', mib)
            self.assertIsNone(self.look(device), mib)

    def test_a_disk_of_ones_is_empty(self):
        image, device = self.loop('ones.img', 32)
        image.write_bytes(b'\xff' * 32 * MIB)
        sh('blockdev', '--flushbufs', device)
        self.assertIsNone(self.look(device))

    def test_every_filled_disk_is_not_empty_and_still_not_with_its_signs_wiped(self):
        tried = []
        for name, (tool, *arguments) in FILLED.items():
            if not shutil.which(tool):
                continue
            tried.append(name)
            with self.subTest(name):
                _, device = self.loop(f'{name}.img'.replace(' ', '-'))
                sh(tool, *arguments, device)
                if tool == 'mdadm':
                    subprocess.run(['mdadm', '--stop', '/dev/md/neko-loop'], check=True, capture_output=True)
                self.assertIsNotNone(self.look(device))
                sh('wipefs', '--all', '--force', device)
                if name in ('ext4', 'XFS', 'Btrfs', 'FAT', 'exFAT', 'NTFS'):
                    self.assertEqual(self.look(device), empty_drive.WRITTEN)
        print('filled with:', ', '.join(tried))
        self.assertIn('ext4', tried)

    @unittest.skipUnless(shutil.which('cryptsetup'), 'cryptsetup is not installed')
    def test_an_encrypted_disk(self):
        _, device = self.loop('luks.img')
        quick = ('--pbkdf', 'pbkdf2', '--pbkdf-force-iterations', '1000')
        sh('cryptsetup', 'luksFormat', '-q', *quick, device, '-', stdin='a password')
        self.assertEqual(self.look(device), empty_drive.SET)

    def test_an_empty_partition_table_and_a_partition_with_nothing_on_it(self):
        for label in ('gpt', 'dos'):
            _, device = self.loop(f'{label}.img')
            sh('sfdisk', device, stdin=f'label: {label}\n')
            self.assertIsNotNone(self.look(device), label)
            sh('sfdisk', device, stdin=f'label: {label}\n,,\n')
            self.assertEqual(self.look(device), empty_drive.DIVIDED, label)

    def test_a_few_bytes_anywhere_that_is_read_whole(self):
        for at in (0, 300 * MIB + 5, 512 * MIB - 1):
            image, device = self.loop(f'byte-{at}.img')
            with open(device, 'r+b') as disk:
                disk.seek(at)
                disk.write(b'x')
            self.assertEqual(self.look(device), empty_drive.WRITTEN, at)

    def test_a_disk_in_use_and_one_that_is_write_protected(self):
        _, device = self.loop('held.img')
        row = self.described(device)
        held = os.open(device, os.O_RDONLY | os.O_EXCL)
        self.assertIsNotNone(empty_drive.look(row, SMALLEST))
        os.close(held)
        # Linux keeps it for the next image on the same loop device.
        self.addCleanup(lambda: sh('blockdev', '--setrw', device))
        sh('blockdev', '--setro', device)
        self.assertEqual(self.look(device), empty_drive.READ_ONLY)


class PrepareOnLoopTests(LoopCase):
    def setUp(self):
        super().setUp()
        erase = functools.partial(storage_jobs.erase, folder=self.by_id)
        for patch in (
            mock.patch.object(storage_jobs, 'STATE', self.work / 'state'),
            mock.patch.object(storage_jobs, 'erase', erase),
            mock.patch.object(new_drives, 'smallest', return_value=SMALLEST),
            mock.patch.object(new_drives, 'disks_now', side_effect=lambda config: self.disks()),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def disks(self):
        world = {**storage_jobs.world_now({}), 'by_id': storage_jobs.by_id_names(self.by_id)}
        return {row['dev']: row for row in storage_jobs.describe(world)}

    def new(self, device):
        row = self.described(device)
        ids = {'uuid': sh('uuidgen'), 'partuuid': sh('uuidgen')}
        plan = new_drives.to_prepare({'name': row['dev']}, row, ids)['new']
        return {**plan, 'roles': ['media_hdd'], 'drive': 'a test drive'}

    def stopped_after(self, phase, new):
        """The preparation cut off as it notes `phase`, before that phase writes."""
        write = storage_jobs.write_state

        def cut(name, fields):
            write(name, fields)
            if fields['phase'] == phase:
                raise KeyboardInterrupt

        with mock.patch.object(storage_jobs, 'write_state', cut), self.assertRaises(KeyboardInterrupt):
            new_drives.prepare(new, {}, print)

    def assert_ready(self, new, device):
        shown = sh('blkid', '-o', 'export', f'{device}p1')
        self.assertIn(f'UUID={new["uuid"]}', shown)
        self.assertIn('LABEL=neko-media', shown)
        self.assertTrue(new_drives.whole(f'{device}p1'))

    def test_a_bare_disk_is_prepared_with_the_ids_made_up_before(self):
        _, device = self.loop('new.img')
        new = self.new(device)
        new_drives.prepare(new, {}, print)
        self.assert_ready(new, device)
        # Tried again, it is used as it is.
        new_drives.prepare(new, {}, print)
        self.assert_ready(new, device)

    def test_a_stop_at_each_moment_is_finished_and_only_on_the_noted_disk(self):
        for number, phase in enumerate(('erase', 'partition', 'format')):
            with self.subTest(phase):
                _, device = self.loop(f'cut{number}.img')  # (a name with "-part" in it is a partition's)
                new = self.new(device)
                self.stopped_after(phase, new)
                sh('udevadm', 'settle')
                row, note = self.described(device), new_drives.noted()
                self.assertEqual(new_drives.begun(row, note), phase == 'format')
                if phase != 'format':
                    self.assertIsNone(self.look(device), 'nothing was written yet')
                new_drives.prepare(new, {}, print)
                self.assert_ready(new, device)

    def test_a_disk_written_to_since_it_was_chosen_stays_bit_for_bit_as_it_is(self):
        image, device = self.loop('meanwhile.img')
        new = self.new(device)
        with open(device, 'r+b') as disk:
            disk.seek(200 * MIB)
            disk.write(b'a photo')
        sh('blockdev', '--flushbufs', device)
        before = hashlib.sha256(image.read_bytes()).digest()
        with self.assertRaisesRegex(RuntimeError, 'no longer proven empty'):
            new_drives.prepare(new, {}, print)
        sh('blockdev', '--flushbufs', device)
        self.assertEqual(hashlib.sha256(image.read_bytes()).digest(), before)
        self.assertIsNone(new_drives.noted())


if __name__ == '__main__':
    unittest.main()
