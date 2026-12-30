"""Deleting one app's files on real filesystems (root tier): the renames, the way back and the
delete for good on ext4, XFS and Btrfs, and what must stop them: a Btrfs subvolume, another drive or
a bind mount inside, a drive that takes no new files.

Run as root through tests/part-loop-tests.sh. Never part of the ordinary unit run: it makes and
mounts loop devices, all of them in a temporary folder of its own."""

import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drive_parts  # noqa: E402
import part_jobs  # noqa: E402
import storage_jobs  # noqa: E402

READY = os.geteuid() == 0 and os.environ.get(storage_jobs.TEST_FLAG) == '1'
FILESYSTEMS = {'ext4': ['mkfs.ext4', '-q'], 'xfs': ['mkfs.xfs', '-q'], 'btrfs': ['mkfs.btrfs', '-q']}
ID = '0123456789abcdef'
FILES = {
    'library/movies/Up/up.mkv': 200_000,
    'library/movies/Cars/cars.mkv': 100_000,
    'library/tv/Lost/s01.mkv': 50_000,
    'library/downloads/up.part': 10,
    'library/downloads/music/abba.part': 11,
    'library/music/abba.flac': 12,
    'photos/archive/a.jpg': 13,
}


def sh(*argv):
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()


@unittest.skipUnless(READY, 'mounts loop devices: root, through tests/part-loop-tests.sh')
class DeleteOnRealFilesystems(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        (self.work / 'ssd').mkdir()
        self.count = 0

    def drive(self, kind, folder):
        """A new filesystem of this kind on a loop device, mounted at `folder`; its UUID."""
        self.count += 1
        image = self.work / f'{self.count}.img'
        sh('truncate', '-s', '512M', str(image))
        device = sh('losetup', '-f', '--show', str(image))
        self.addCleanup(lambda: subprocess.run(['losetup', '-d', device], check=False))
        sh(*FILESYSTEMS[kind], device)
        folder.mkdir(parents=True, exist_ok=True)
        sh('mount', device, str(folder))
        self.addCleanup(lambda: subprocess.run(['umount', '-R', str(folder)], check=False))
        return sh('blkid', '-s', 'UUID', '-o', 'value', device)

    def server(self, kind):
        self.media = self.work / f'media-{kind}'
        uuid = self.drive(kind, self.media)
        self.config = {
            'data_mount': str(self.work / 'ssd'),
            'media_mount': str(self.media),
            'storage': {'media_hdd': {'uuid': uuid}},
            'locations': {'music': 'media'},
            'media_apps': {'movies': True, 'music': True, 'photos': False},
        }

    def fill(self):
        for rel, size in FILES.items():
            path = self.media / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(os.urandom(size))
        film, download = self.media / 'library/movies/Up/up.mkv', self.media / 'library/downloads/up-again.mkv'
        if film.stat().st_dev == download.parent.stat().st_dev:  # no hard link leaves a subvolume
            os.link(film, download)
        os.chmod(self.media / 'library/movies', 0o2775)
        os.chown(self.media / 'library/movies', 1000, 1000)

    def entry(self):
        part = drive_parts.part_named(self.config, 'movies', 'library')
        job = types.SimpleNamespace(id=ID, config=self.config)
        return part_jobs.new_entry(job, part, drive_parts.to_delete(self.config, part))

    def tree(self):
        found = {}
        for path in sorted(self.media.rglob('*')):
            held = path.lstat()
            content = path.read_bytes() if path.is_file() and not path.is_symlink() else None
            found[str(path.relative_to(self.media))] = (held.st_mode, held.st_uid, held.st_gid, held.st_ino, content)
        return found

    def refused(self):
        before = self.tree()
        with self.assertRaises(storage_jobs.Stop) as stopped:
            part_jobs.refuse_other_drives(self.entry())
        self.assertEqual(self.tree(), before)
        return str(stopped.exception.said)

    def test_there_and_back_and_then_gone_on_every_filesystem(self):
        for kind in FILESYSTEMS:
            with self.subTest(filesystem=kind):
                self.server(kind)
                self.fill()
                before = self.tree()
                entry = self.entry()
                part_jobs.refuse_other_drives(entry)
                part_jobs.refuse_read_only(entry)
                part_jobs.set_aside(entry)
                movies = (self.media / 'library/movies').stat()
                self.assertEqual((movies.st_mode & 0o7777, movies.st_uid, movies.st_gid), (0o2775, 1000, 1000))
                self.assertEqual(list((self.media / 'library/movies').iterdir()), [])
                self.assertEqual(part_jobs.put_back(entry), [])
                self.assertEqual(self.tree(), before, 'the same files, not copies of them')
                part_jobs.set_aside(entry)
                state = self.work / f'state-{kind}'
                part_jobs.save_entry(state, entry)
                part_jobs.empty_out(self.config, state, entry)
                left = {rel for rel, held in self.tree().items() if held[-1] is not None}
                self.assertEqual(
                    left, {'library/downloads/music/abba.part', 'library/music/abba.flac', 'photos/archive/a.jpg'}
                )
                self.assertEqual(part_jobs.entries(state), [])

    def test_a_btrfs_subvolume_is_never_renamed_or_crossed(self):
        self.server('btrfs')
        (self.media / 'library').mkdir()
        sh('btrfs', 'subvolume', 'create', str(self.media / 'library/movies'))
        self.fill()
        self.assertIn(str(self.media / 'library/movies'), self.refused())
        sh('btrfs', 'subvolume', 'create', str(self.media / 'library/tv/inner'))
        (self.media / 'library/movies').rename(self.media / 'library/mine')
        (self.media / 'library/movies').mkdir()
        self.assertIn(str(self.media / 'library/tv/inner'), self.refused())

    def test_another_drive_inside_stops_the_delete_and_the_delete_for_good(self):
        self.server('ext4')
        self.fill()
        inside = self.media / 'library/movies/usb'
        self.drive('ext4', inside)
        (inside / 'theirs.txt').write_text('on another drive')
        self.assertIn(str(inside), self.refused())
        sh('umount', str(inside))
        entry = self.entry()
        part_jobs.set_aside(entry)
        # Connected into what waits, by hand: a bind mount is the same filesystem, seen twice.
        waits = Path(entry['items'][0]['to']) / 'usb'
        sh('mount', '--bind', str(self.media / 'photos'), str(waits))
        with self.assertRaises(storage_jobs.Stop):
            part_jobs.empty_out(self.config, self.work / 'state', entry)
        self.assertTrue((self.media / 'photos/archive/a.jpg').is_file())
        sh('umount', str(waits))
        part_jobs.empty_out(self.config, self.work / 'state', entry)
        self.assertTrue((self.media / 'photos/archive/a.jpg').is_file())

    def test_a_drive_that_takes_no_new_files_is_refused(self):
        self.server('ext4')
        self.fill()
        entry = self.entry()
        sh('mount', '-o', 'remount,ro', str(self.media))
        with self.assertRaises(storage_jobs.Stop) as stopped:
            part_jobs.refuse_read_only(entry)
        self.assertIn('cannot be written to right now', str(stopped.exception.said))

    def test_a_link_inside_is_deleted_and_never_followed(self):
        self.server('xfs')
        self.fill()
        (self.media / 'library/movies/link').symlink_to(self.media / 'photos')
        entry = self.entry()
        part_jobs.set_aside(entry)
        part_jobs.empty_out(self.config, self.work / 'state', entry)
        self.assertTrue((self.media / 'photos/archive/a.jpg').is_file())


if __name__ == '__main__':
    unittest.main()
