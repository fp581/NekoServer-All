"""Whether a disk is proven empty (empty_drive.py): every doubt is "not empty". The disks are
pictures of what lsblk, the tools and a read say: no test opens a disk or starts a tool."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import empty_drive
import storage_jobs
from empty_drive import MIB, Traces
from tests.test_storage_refusals import disk, part, world

GB = 10**9
MINIMUM = 20 * GB
NOTHING = Traces(blkid=2, wipefs=[], others=(1, 1))
SIZE = 4 * 2**30  # the disks that are "read": past the first gigabyte, with room for the samples


def bare(**extra):
    """A new drive as lsblk shows it: nothing on it, and it can be written to."""
    return disk(**{'ro': False, **extra})


def judged(shown, traces=NOTHING, written=None, minimum=MINIMUM, **around):
    """The whole rule, over one lsblk row."""
    [row] = storage_jobs.describe(world(shown, **around))
    return empty_drive.why_not_empty(row, traces, written, minimum)


class FakeDisk:
    """What reading a disk gives: `fill` everywhere, but for what is written at some places."""

    def __init__(self, size=SIZE, fill=b'\x00', written=None, broken=()):
        self.size, self.fill, self.broken = size, fill, broken
        self.written = {(at if at >= 0 else size + at): data for at, data in (written or {}).items()}
        self.reads = []

    def read(self, start, length):
        self.reads.append((start, length))
        if any(start <= at < start + length for at in self.broken):
            raise OSError(errno.EIO, 'Input/output error')
        found = bytearray(self.fill * min(length, self.size - start))
        for at, data in self.written.items():
            for n, byte in enumerate(data):
                if start <= at + n < start + length:
                    found[at + n - start] = byte
        return bytes(found)

    def why(self, **named):
        return empty_drive.why_written(self.read, self.size, **named)


class RuleTests(unittest.TestCase):
    def test_no_partition_table_and_no_signature_is_empty(self):
        self.assertIsNone(judged(bare()))
        for tran in ('sata', 'nvme', 'usb', 'virtio', None):
            self.assertIsNone(judged(bare(tran=tran)), tran)

    def test_a_partition_table_without_partitions(self):
        """lsblk shows nothing at all of an empty table: only the tools do."""
        for traces in (NOTHING._replace(blkid=0), NOTHING._replace(wipefs=[{'type': 'gpt', 'offset': '0x200'}])):
            self.assertEqual(judged(bare(), traces), empty_drive.WRITTEN)

    def test_a_stick_as_its_maker_formatted_it(self):
        for fstype in ('exfat', 'ntfs', 'vfat'):
            on_a_part = bare(tran='usb', children=[part('sdc1', fstype=fstype, label='My Passport')])
            self.assertEqual(judged(on_a_part), empty_drive.FORMATTED, fstype)
            self.assertEqual(judged(bare(tran='usb', fstype=fstype)), empty_drive.FORMATTED, fstype)

    def test_any_filesystem_or_signature_linux_shows(self):
        for fstype in ('ext4', 'xfs', 'btrfs', 'apfs', 'hfsplus', 'iso9660', 'swap', 'bcache', 'BitLocker', 'new-one'):
            self.assertEqual(judged(bare(fstype=fstype)), empty_drive.FORMATTED, fstype)

    def test_members_of_a_set_and_encrypted_drives(self):
        for fstype in storage_jobs.SET_SIGNATURES:
            self.assertEqual(judged(bare(fstype=fstype)), empty_drive.SET, fstype)
            self.assertEqual(judged(bare(children=[part('sdc1', fstype=fstype)])), empty_drive.SET, fstype)

    def test_a_disk_a_running_mirror_uses(self):
        member = bare(children=[part('sdc1', fstype='linux_raid_member')])
        self.assertEqual(judged(member, holders={'sdc1': ['md0']}), empty_drive.SET)
        # Its notes wiped, or not known to lsblk: Linux still says what holds it.
        self.assertEqual(judged(bare(), holders={'sdc': ['md0']}), empty_drive.IN_USE)

    def test_partitions_without_a_filesystem(self):
        self.assertEqual(judged(bare(children=[part('sdc1')])), empty_drive.DIVIDED)

    def test_a_mounted_partition_and_swap(self):
        mounted = bare(children=[part('sdc1', fstype='ext4', mountpoints=['/media/x'])])
        self.assertEqual(judged(mounted), empty_drive.IN_USE)
        self.assertEqual(judged(bare(), mounted={'8:32'}), empty_drive.IN_USE, 'mounted in a container')
        self.assertEqual(judged(bare(), swaps={'/dev/sdc'}), empty_drive.IN_USE)

    def test_the_system_disk(self):
        system = bare(children=[part('sdc1', fstype='ext4', mountpoints=['/'])])
        self.assertEqual(judged(system), empty_drive.IN_USE)

    def test_a_disk_smaller_than_the_minimum(self):
        self.assertEqual(judged(bare(size=MINIMUM - 1)), empty_drive.SMALL)
        self.assertIsNone(judged(bare(size=MINIMUM)))
        # A card reader without a card is a disk of no size.
        self.assertEqual(judged(bare(size=0, tran='usb', rm=True)), empty_drive.SMALL)

    def test_a_disk_that_cannot_be_written_to_or_does_not_say(self):
        for shown in (True, 1, '1', None, 'maybe'):
            self.assertEqual(judged(bare(ro=shown)), empty_drive.READ_ONLY, shown)
        for shown in (False, 0, '0'):
            self.assertIsNone(judged(bare(ro=shown)), shown)

    def test_a_disk_over_the_network_and_one_connected_some_unknown_way(self):
        for tran in ('iscsi', 'fc', 'fcoe', 'nbd', 'something-new'):
            self.assertEqual(judged(bare(tran=tran)), empty_drive.NETWORK, tran)

    def test_a_memory_card(self):
        self.assertEqual(judged(bare(kname='mmcblk0', tran='')), empty_drive.CARD)

    def test_a_disk_without_a_serial_number_of_its_own(self):
        self.assertEqual(judged(bare(serial='')), empty_drive.UNKNOWN)
        twins = storage_jobs.describe(world(bare(), bare(kname='sdd')))
        for row in twins:
            self.assertEqual(empty_drive.why_not_empty(row, NOTHING, None, MINIMUM), empty_drive.UNKNOWN)

    def test_a_description_with_something_missing(self):
        [row] = storage_jobs.describe(world(bare()))
        for key in ('read_only', 'filesystems', 'partitions', 'by_id', 'serial', 'unique', 'size_bytes'):
            less = {k: v for k, v in row.items() if k != key}
            self.assertIsNotNone(empty_drive.why_not_empty(less, NOTHING, None, MINIMUM), key)

    def test_a_tool_that_found_something_or_gave_no_clear_answer(self):
        for blkid in (0, 1, 4, 8, None):
            self.assertEqual(judged(bare(), NOTHING._replace(blkid=blkid)), empty_drive.WRITTEN, blkid)
        for wipefs in (None, [{'type': 'ext4'}]):
            self.assertEqual(judged(bare(), NOTHING._replace(wipefs=wipefs)), empty_drive.WRITTEN)
        for others in ((0,), (1, 0), (1, None), (4, 1)):
            self.assertEqual(judged(bare(), NOTHING._replace(others=others)), empty_drive.WRITTEN, others)
        self.assertIsNone(judged(bare(), NOTHING._replace(others=())), 'neither second opinion is installed')

    def test_what_reading_it_said_counts(self):
        for written in (empty_drive.WRITTEN, empty_drive.UNREADABLE, empty_drive.SLOW, empty_drive.IN_USE):
            self.assertEqual(judged(bare(), written=written), written)


# Where each kind of disk has its sign (from the end, when negative), as those formats are defined.
SIGNS = {
    'MBR': (510, b'\x55\xaa'),
    'GPT': (512, b'EFI PART'),
    'GPT, only the second table': (-512, b'EFI PART'),
    'ext4': (0x438, b'\x53\xef'),
    'ext4, its first sign wiped': (128 * MIB + 0x38, b'\x53\xef'),
    'XFS': (0, b'XFSB'),
    'Btrfs': (0x10040, b'_BHRfS_M'),
    'NTFS': (3, b'NTFS    '),
    'exFAT': (3, b'EXFAT   '),
    'FAT': (82, b'FAT32   '),
    'APFS': (32, b'NXSB'),
    'HFS+': (1024, b'H+'),
    'LUKS': (0, b'LUKS\xba\xbe'),
    'BitLocker': (3, b'-FVE-FS-'),
    'LVM': (512, b'LABELONE'),
    'RAID 0.90': (-(64 * 2**10), b'\xfc\x4e\x2b\xa9'),
    'RAID 1.0': (-(8 * 2**10), b'\xfc\x4e\x2b\xa9'),
    'RAID 1.1': (0, b'\xfc\x4e\x2b\xa9'),
    'RAID 1.2': (4096, b'\xfc\x4e\x2b\xa9'),
    'Intel RAID': (-1024, b'Intel Raid ISM Cfg Sig. '),
    'DDF RAID': (-512, b'\xde\x11\xde\x11'),
    'ZFS': (128 * 2**10, b'\x0c\xb1\xba'),
    'ZFS, only its last notes': (-(256 * 2**10), b'\x0c\xb1\xba'),
    'swap': (4086, b'SWAPSPACE2'),
    'bcache': (4096 + 24, b'\xc6\x85\x73\xf6'),
}


class ReadingTests(unittest.TestCase):
    def test_a_disk_of_zeros_is_empty_and_so_is_one_of_ones(self):
        self.assertIsNone(FakeDisk().why())
        self.assertIsNone(FakeDisk(fill=b'\xff').why())

    def test_zeros_and_ones_together_or_any_other_pattern_are_not_empty(self):
        self.assertEqual(FakeDisk(written={-MIB: b'\xff' * 4096}).why(), empty_drive.WRITTEN)
        self.assertEqual(FakeDisk(fill=b'\xa5').why(), empty_drive.WRITTEN)

    def test_every_known_sign_is_not_empty(self):
        for name, (at, sign) in SIGNS.items():
            with self.subTest(name):
                self.assertEqual(FakeDisk(written={at: sign}).why(), empty_drive.WRITTEN)

    def test_one_byte_in_the_first_gigabyte_or_the_last_64_mb_is_not_empty(self):
        for at in (0, 2**30 - 1, 700 * MIB + 7, -1, -(64 * MIB)):
            with self.subTest(at=at):
                self.assertEqual(FakeDisk(written={at: b'\x01'}).why(), empty_drive.WRITTEN)

    def test_files_further_on_are_found_by_the_samples(self):
        """The first gigabyte zeroed, one percent of the rest still full: seen wherever the samples fall."""
        full = b'\x01' * (32 * MIB)
        for moved in (0.0, 0.5, 0.999):
            found = FakeDisk(written={2 * 2**30: full[:MIB]})
            found.read = self.reader(2 * 2**30, 32 * MIB)
            self.assertEqual(found.why(moved=moved), empty_drive.WRITTEN)

    @staticmethod
    def reader(start_of_files, length_of_files):
        def read(start, length):
            full = start_of_files <= start < start_of_files + length_of_files
            return (b'\x01' if full else b'\x00') * length

        return read

    def test_what_is_read(self):
        for size in (512 * MIB, 2**30 + 5 * MIB, SIZE, SIZE + 4096 * 3):
            for moved in (0.0, 0.7, 2047 / 2048):
                parts = list(empty_drive.parts_to_read(size, moved))
                self.assertTrue(all(start >= 0 and start + length <= size for start, length in parts), size)
                self.assertTrue(all(start % 4096 == 0 for start, _ in parts), 'read past the cache: at whole blocks')
                read = set()
                for start, length in parts:
                    if start < 2**30 or start + length > size - 64 * MIB:
                        read.update(range(start // 4096, (start + length) // 4096))
                wanted = {*range(min(size, 2**30) // 4096), *range(max(0, size - 64 * MIB) // 4096, size // 4096)}
                self.assertTrue(wanted <= read, 'both ends are read whole')
        self.assertEqual(len(list(empty_drive.parts_to_read(SIZE, 0))), 1024 + 64 + 2048)

    def test_a_place_that_cannot_be_read_or_gives_less_than_asked(self):
        self.assertEqual(FakeDisk(broken=(5 * MIB,)).why(), empty_drive.UNREADABLE)
        short = FakeDisk()
        self.assertEqual(empty_drive.why_written(short.read, SIZE + 8 * MIB), empty_drive.UNREADABLE)
        self.assertEqual(FakeDisk(size=0).why(), empty_drive.UNREADABLE, 'nothing read, nothing known')

    def test_a_disk_that_takes_too_long(self):
        ticks = iter([False, False, True])
        self.assertEqual(FakeDisk().why(late=lambda: next(ticks)), empty_drive.SLOW)


class LookTests(unittest.TestCase):
    def look(self, shown, traces=NOTHING, written=None):
        [row] = storage_jobs.describe(world(shown))
        with (
            mock.patch.object(empty_drive, 'traces_on', return_value=traces) as asked,
            mock.patch.object(empty_drive, 'written_on', return_value=written) as read,
        ):
            return empty_drive.look(row, MINIMUM), asked.called, read.called

    def test_a_disk_is_opened_only_when_nothing_before_said_no(self):
        self.assertEqual(self.look(bare()), (None, True, True))
        self.assertEqual(self.look(bare(fstype='ext4')), (empty_drive.FORMATTED, False, False))
        self.assertEqual(self.look(bare(tran='iscsi')), (empty_drive.NETWORK, False, False))
        self.assertEqual(self.look(bare(), NOTHING._replace(blkid=0)), (empty_drive.WRITTEN, True, False))
        self.assertEqual(self.look(bare(), written=empty_drive.SLOW), (empty_drive.SLOW, True, True))

    def test_the_answers_of_the_tools(self):
        self.assertEqual(empty_drive.signatures(0, ''), [])
        self.assertEqual(empty_drive.signatures(0, '{"signatures": []}'), [])
        self.assertEqual(empty_drive.signatures(0, '{"signatures": [{"type": "gpt"}]}'), [{'type': 'gpt'}])
        for code, said in ((1, ''), (None, ''), (0, 'wipefs: warning'), (0, '[]'), (0, '{"signatures": null}')):
            self.assertIsNone(empty_drive.signatures(code, said), (code, said))

    def test_a_tool_that_is_missing_or_never_answers_gives_no_answer(self):
        for error in (FileNotFoundError(), empty_drive.subprocess.TimeoutExpired('blkid', 60)):
            with mock.patch.object(empty_drive.subprocess, 'run', side_effect=error):
                self.assertEqual(empty_drive.answer(['blkid']), (None, ''))

    def test_the_tools_are_only_asked_to_look(self):
        asked = []

        def answer(argv):
            asked.append(argv)
            return (2, '') if argv[0] == 'blkid' else (0, '') if argv[0] == 'wipefs' else (1, '')

        with mock.patch.object(empty_drive, 'answer', answer), mock.patch('shutil.which', return_value='/x'):
            self.assertEqual(empty_drive.traces_on('/dev/sdc'), NOTHING)
        self.assertEqual(
            asked,
            [
                ['blkid', '--probe', '/dev/sdc'],
                ['wipefs', '--no-act', '--json', '/dev/sdc'],
                ['mdadm', '--examine', '/dev/sdc'],
                ['cryptsetup', 'isLuks', '/dev/sdc'],
            ],
        )

    def test_a_disk_held_by_another_program_or_without_a_disc_in_it(self):
        for number, code in ((errno.EBUSY, empty_drive.IN_USE), (errno.ENOMEDIUM, empty_drive.UNREADABLE)):
            with mock.patch.object(empty_drive.os, 'open', side_effect=OSError(number, 'no')) as opened:
                self.assertEqual(empty_drive.written_on('/dev/sdc', SIZE), code)
            self.assertEqual(opened.call_args[0][1], os.O_RDONLY | os.O_EXCL | os.O_DIRECT | os.O_CLOEXEC)

    def test_a_file_read_the_way_a_disk_is(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / 'disk.img'
            with image.open('wb') as handle:
                handle.truncate(3 * MIB)
            try:
                os.close(os.open(image, os.O_RDONLY | os.O_DIRECT))
            except OSError:
                self.skipTest('this filesystem has no O_DIRECT')
            self.assertIsNone(empty_drive.written_on(str(image), 3 * MIB))
            self.assertEqual(empty_drive.written_on(str(image), 4 * MIB), empty_drive.UNREADABLE)
            with image.open('r+b') as handle:
                handle.seek(2 * MIB + 9)
                handle.write(b'x')
            self.assertEqual(empty_drive.written_on(str(image), 3 * MIB), empty_drive.WRITTEN)

    def test_the_module_never_opens_a_disk_to_write(self):
        source = (Path(__file__).resolve().parents[1] / 'empty_drive.py').read_text()
        names = {node.attr for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute)}
        self.assertFalse(names & {'O_WRONLY', 'O_RDWR', 'O_CREAT', 'write', 'pwrite', 'pwritev'})


if __name__ == '__main__':
    unittest.main()
