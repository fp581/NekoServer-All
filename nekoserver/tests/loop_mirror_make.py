"""Add protection on loop devices (root tier): the media drive's filesystem, with files in it,
becomes a mirror of two drives where it stands, and every file is the same by its checksum.

Run as root through tests/mirror-loop-tests.sh (NEKOSERVER_STORAGE_TEST=1: loop devices are the
only disks, and the only ones erase may write to). The real mdadm, btrfs, mkfs and Linux's own md
and Btrfs do the work; only the apps and the settings are stand-ins.

The cuts: the job stops before each step that touches a drive, as if the power failed there. Both
drives are then taken away and connected again (new loop devices, as after a restart), first the
media drive ALONE, which must open with every file, then both, and the job's own resume and finish
go on. What it cannot show is a disk that loses what its own cache held: that needs real ones."""

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mirror_add  # noqa: E402
import mirror_make  # noqa: E402
import storage_jobs  # noqa: E402
from tests.loop_mirror_add import MD_SKIP, ROOT, WSL, sh  # noqa: E402
from tests.loop_storage_jobs import MIB  # noqa: E402

run = storage_jobs.ran  # a program that is not installed answers too, as on a server
UUID = '5d6e7f80-1111-4222-8333-944445555666'
MD_MIB = 700  # 128 of them are the unused end
BTRFS_MIB = 1536
FILES = 24
# md's own brake (KiB a second), so a copy can be cut in its middle.
MD_SPEED = Path('/proc/sys/dev/raid')
BRAKE = 40000


# More than the job has steps: a job that never ends well fails the test, and does not run for ever.
MOST_CUTS = 80


class PowerCut(BaseException):
    """The power fails here: nothing after it runs, no clean-up either."""


class Folder(mirror_make.Media):
    """The media drive's folder. There is no line in /etc/fstab for it: it is opened by its UUID,
    which is what that line names, so Linux itself must find the array and not the disk under it."""

    def __init__(self, record, mount, step):
        super().__init__(record, mount)
        self.step = step

    def close(self):
        self.step('close')
        return super().close()

    def open(self, inside):
        self.step('open')
        run(['mount', f'UUID={self.record["uuid"]}', self.mount])


class Server(mirror_make.Context):
    def has_md(self):
        return self.has('mdadm')  # the mirror-start timer is setup's


@unittest.skipUnless(ROOT, 'makes loop devices: root, through tests/mirror-loop-tests.sh')
class ProtectCase(unittest.TestCase):
    size = MD_MIB
    fstype = 'ext4'

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.by_id = self.work / 'dev/disk/by-id'
        self.by_id.mkdir(parents=True)
        self.mount = self.work / 'media'
        self.mount.mkdir()
        self.addCleanup(self.all_away)
        self.addCleanup(self.brake, None)
        self.new_run()
        self.connect('old.img', self.size)
        self.connect('new.img', self.size)
        self.written = {}
        self.prepare()

    def new_run(self, cut=None):
        """A server that just started: nothing noted, and the power failing before step `cut`."""
        self.steps, self.cut, self.dead, self.progressed = [], cut, False, []
        self.stop_at = None  # the share of md's copy at which the power fails

    # ---- the drives -------------------------------------------------------------------------

    def connect(self, name, mib=None):
        image = self.work / name
        if mib:
            sh('truncate', '-s', f'{mib}M', str(image))
        device = sh('losetup', '-f', '-P', '--show', str(image))
        link = self.by_id / f'test-{name}'
        link.unlink(missing_ok=True)
        link.symlink_to(device)
        part = self.by_id / f'test-{name}-part1'
        part.unlink(missing_ok=True)
        part.symlink_to(f'{device}p1')
        sh('udevadm', 'settle')
        return device

    def device(self, name):
        return os.path.realpath(self.by_id / f'test-{name}')

    def part(self, name):
        return self.device(name) + 'p1'

    def all_away(self):
        """Everything closed and both drives gone, whatever state a cut left them in."""
        if self.fstype == 'btrfs':
            # A balance at work holds the folder open. Paused, it is on the drive as a power cut
            # leaves it, and Btrfs goes on with it when the filesystem is opened again.
            run(['btrfs', 'balance', 'pause', str(self.mount)])
        for folder in (self.mount, self.work / 'check'):
            while run(['mountpoint', '-q', str(folder)])[0] == 0:
                self.assertEqual(run(['umount', str(folder)])[0], 0, f'{folder} stays open')
        for array in self.arrays():
            run(['mdadm', '--stop', array])
        for name in ('old.img', 'new.img'):
            link = self.by_id / f'test-{name}'
            if link.is_symlink():
                run(['losetup', '-d', os.path.realpath(link)])
                link.unlink()
                (self.by_id / f'test-{name}-part1').unlink()
        run(['udevadm', 'settle'])
        run(['btrfs', 'device', 'scan', '--forget'])

    def arrays(self):
        """Every array that holds one of the two drives."""
        parts = {
            Path(self.part(name)).name for name in ('old.img', 'new.img') if (self.by_id / f'test-{name}').is_symlink()
        }
        found = [p for part in parts for p in Path('/sys/block').glob(f'md*/md/dev-{part}')]
        return sorted({f'/dev/{p.parents[1].name}' for p in found})

    def started(self, *names):
        """The computer starts with these drives: Linux puts its arrays together drive by drive,
        what waits for a missing one is started after a while (server_os.mirror_units), and the
        drives of /etc/fstab are opened."""
        self.all_away()
        for name in names:
            self.connect(name)
        for name in names:
            if Path(self.part(name)).exists():
                run(['mdadm', '--incremental', self.part(name)])
        if shutil.which('mdadm'):
            run(['mdadm', '--incremental', '--run', '--scan'])
        run(['udevadm', 'settle'])
        run(['btrfs', 'device', 'scan'])
        run(['mount', f'UUID={UUID}', str(self.mount)])

    def fresh_drives(self):
        """A new pair of drives, the media drive prepared and filled again."""
        self.all_away()
        for name in ('old.img', 'new.img'):
            (self.work / name).unlink()
            self.connect(name, self.size)
        self.new_run()
        self.prepare()

    def is_open(self):
        return run(['mountpoint', '-q', str(self.mount)])[0] == 0

    def brake(self, speed):
        """md's copy held at `speed` KiB a second, or None: as fast as it can."""
        for name, usual in (('speed_limit_min', 1000), ('speed_limit_max', 200000)):
            limit = MD_SPEED / name
            if limit.exists():
                limit.write_text(f'{speed or usual}\n')

    # ---- the media drive and its files --------------------------------------------------------

    def prepare(self):
        """The media drive as NekoServer prepared it: by the one erase, with its unused end."""
        part = self.erase(*self.old_disk(), uuid=UUID)
        self.open_and_fill(part)

    def open_and_fill(self, part):
        # Asked to look again: udev may not have noticed yet what mkfs just made.
        sh('udevadm', 'trigger', '--action=change', f'--name-match={part}')
        sh('udevadm', 'settle')
        run(['mount', part, str(self.mount)])
        self.fill()

    def fill(self):
        for n in range(FILES):
            folder = self.mount / ('movies' if n % 2 else 'nekoserver/backups')
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'file-{n}.bin').write_bytes(os.urandom(6 * MIB + n))
        self.assertTrue(self.is_open(), 'the files went into the folder and not onto the drive')
        self.written = self.checksums(self.mount)
        self.assertEqual(len(self.written), FILES)

    def checksums(self, folder):
        sh('sync')
        Path('/proc/sys/vm/drop_caches').write_text('3\n')  # read from the drive, not from memory
        lines = sh('sh', '-c', f'cd {folder} && find . -type f -exec sha256sum {{}} +').splitlines()
        return {name: found for found, name in (line.split(None, 1) for line in lines)}

    def every_file(self, why):
        self.assertTrue(self.is_open(), f'{why}: the media drive is not open')
        self.assertEqual(self.checksums(self.mount), self.written, why)

    # ---- the job --------------------------------------------------------------------------------

    def step(self, name):
        """Each thing the job does to a drive or an app comes by here first."""
        if self.dead or len(self.steps) == self.cut:
            self.dead = True
            raise PowerCut(name)
        self.steps.append(name)

    def old_disk(self):
        return 'test-old.img', 'old.img', (self.work / 'old.img').stat().st_size

    def erase(self, by_id, serial, size_bytes, **more):
        given = {'folder': self.by_id, 'minimum_bytes': 64 * MIB, 'config': {}, **more}
        return storage_jobs.erase(by_id, serial, size_bytes, **given)

    def world(self):
        config = {'storage': {'media_hdd': {'uuid': UUID, 'fstype': self.fstype}}}
        world = dict(storage_jobs.world_now(config), by_id=storage_jobs.by_id_names(self.by_id))
        return config, world

    def context(self, journal):
        def noted(phase, committed=False, undo=None):
            self.step(f'note {phase}, {"for good" if committed else "can be undone"}')
            journal.update(phase=phase, committed=committed, undo={**journal.get('undo', {}), **(undo or {})})

        def ran(argv, timeout=None):
            self.step(' '.join(argv))
            return run(argv, timeout)

        def progress(step, **counts):
            self.progressed.append((step, counts))
            total = counts.get('bytes_total')
            if self.stop_at is not None and total and counts['bytes_done'] >= total * self.stop_at:
                self.dead = True
                raise PowerCut(f'{self.stop_at:.0%} of the copy')

        def stop_apps(note):
            self.step('stop the apps')
            note(['docker.service'])
            return ['docker.service']

        def start_apps(stopped):
            self.step('start the apps')
            return []

        return Server(
            media=Folder({'uuid': UUID, 'fstype': self.fstype}, self.mount, self.step),
            config=self.world()[0],
            refusal=storage_jobs.refusal,
            stop_apps=stop_apps,
            start_apps=start_apps,
            noted=lambda: {**journal['undo'], 'phase': journal['phase']},
            check_folder=str(self.work / 'check'),
            run=ran,
            erase=self.erase,
            refused=storage_jobs.Refused,
            journal=noted,
            progress=progress,
            clear=journal.clear,
            dev=str(self.work / 'dev'),
            sleep=lambda seconds: time.sleep(0.2),
        )

    def protect(self, journal):
        """The job from the page, its erase's own commands counted as steps too."""
        config, world = self.world()
        tree, disks = world['lsblk'], storage_jobs.describe(world)
        chosen = next(d for d in disks if d['by_id'] == 'test-new.img')
        real = storage_jobs.run

        def erasing(argv, **given):
            self.step(' '.join(argv))
            return real(argv, **given)

        with mock.patch.object(storage_jobs, 'run', erasing):
            return mirror_make.run_job(chosen, self.context(journal), tree, disks)

    def protect_until_cut(self, journal):
        try:
            return self.protect(journal)
        except PowerCut:
            return None

    def go_on(self, journal):
        """What NekoServer does after the start: the resume before the apps, the finish after."""
        self.new_run()
        if not journal:
            return None  # the power failed before the job had noted anything, or after it was done
        ended = None if journal['committed'] else mirror_make.resume(journal, self.context(journal))
        return ended or mirror_make.finish(journal, self.context(journal))

    def each_drive_alone(self):
        """Either drive is enough: every file is on each of them."""
        for name in ('old.img', 'new.img'):
            self.started(name)
            if self.fstype == 'btrfs':
                sh('mount', '-o', 'degraded,ro', self.part(name), str(self.mount))
            self.every_file(f'only {name} is connected')

    def cut_before_each_step(self, after_cut):
        """The job run again and again, the power failing one step later each time."""
        for cut in range(MOST_CUTS):
            self.fresh_drives()
            self.new_run(cut)
            journal = {}
            done = self.protect_until_cut(journal)
            if done:
                self.assertEqual(done['state'], 'done', done)
                self.assertGreater(cut, 5, 'the cuts reached no step of the job')
                return
            why = f'power failed before step {cut} (after: {(self.steps or ["-"])[-1]})'
            print(why, flush=True)
            after_cut(journal, why)
        self.fail(f'the job has more than {MOST_CUTS} steps: {self.steps}')

    def ended_well(self, ended, why):
        """Undone (one drive, as before) or protected; never anything between."""
        self.every_file(why)
        if ended and ended['state'] == 'done':
            self.each_drive_alone()
        elif ended:
            self.assertEqual(ended['state'], 'undone', f'{why}: {ended}')


@unittest.skipIf(WSL, MD_SKIP)
@unittest.skipUnless(shutil.which('mdadm'), 'mdadm is not installed')
class EndOfTheDriveTests(ProtectCase):
    """ext4 (and XFS, below) with unused room at the end: way MD."""

    def test_the_drive_becomes_a_mirror_with_every_file_the_same(self):
        ids = [sh('blkid', '-s', tag, '-o', 'value', self.part('old.img')) for tag in ('PARTUUID', 'UUID')]
        table = sh('sfdisk', '--dump', self.device('old.img'))
        journal = {}
        ended = self.protect(journal)
        self.assertEqual(ended['state'], 'done', ended)
        self.assertEqual(journal, {}, 'no note is left')
        self.every_file('protected')
        # The media drive was not divided again, and its filesystem is the one it had.
        self.assertEqual(sh('sfdisk', '--dump', self.device('old.img')), table)
        self.assertEqual(sh('blkid', '-s', 'PARTUUID', '-o', 'value', self.part('old.img')), ids[0])
        self.assertEqual(sh('findmnt', '-n', '-o', 'UUID', str(self.mount)), ids[1])
        (array,) = self.arrays()
        self.assertIn('Raid Devices : 2', sh('mdadm', '--detail', array))
        # What is written now is on both, and nothing is offered any more.
        (self.mount / 'later.bin').write_bytes(os.urandom(MIB))
        self.written = self.checksums(self.mount)
        _config, world = self.world()
        self.assertIsNone(mirror_make.offer(self.context(journal), world['lsblk'], storage_jobs.describe(world)))
        self.each_drive_alone()

    def test_the_apps_stop_only_until_the_drive_is_open_again(self):
        self.assertEqual(self.protect({})['state'], 'done')
        stopped, started = self.steps.index('stop the apps'), self.steps.index('start the apps')
        added = next(n for n, step in enumerate(self.steps) if '--add' in step)
        erased = next(n for n, step in enumerate(self.steps) if step.startswith('sfdisk'))
        self.assertLess(erased, stopped)
        self.assertLess(started, added)
        self.assertFalse([s for s in self.steps if 'assume-clean' in s])

    def test_the_power_fails_before_each_step(self):
        def after_cut(journal, why):
            self.started('old.img')
            self.every_file(f'{why}, the media drive alone')
            self.started('old.img', 'new.img')
            self.ended_well(self.go_on(journal), why)

        self.cut_before_each_step(after_cut)

    def test_the_power_fails_in_the_middle_of_the_copy(self):
        for share in (0.1, 0.5, 0.9):
            with self.subTest(share=share):
                self.fresh_drives()
                self.brake(BRAKE)
                self.stop_at = share
                journal = {}
                self.assertIsNone(self.protect_until_cut(journal), 'the copy was over before the cut')
                self.assertEqual((journal['phase'], journal['committed']), ('copy', True))
                self.started('old.img')
                self.every_file(f'{share:.0%}, the media drive alone')
                # The new drive alone holds a part of the files: nothing may open it as the media drive.
                self.started('new.img')
                self.assertFalse(self.is_open(), 'a half copy was opened as the media drive')
                self.started('old.img', 'new.img')
                self.brake(None)
                ended = self.go_on(journal)
                self.assertEqual(ended['state'], 'done', ended)
                self.ended_well(ended, f'{share:.0%}')

    def test_the_new_drive_fails_during_the_copy(self):
        self.brake(BRAKE)
        journal, failed = {}, []
        context = self.context(journal)
        real = context.progress

        def progress(step, **counts):
            real(step, **counts)
            if counts.get('bytes_done') and not failed:
                failed.append(sh('mdadm', self.arrays()[0], '--fail', self.part('new.img')))

        with mock.patch.object(self, 'context', return_value=context):
            context.progress = progress
            ended = self.protect(journal)
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_make.NEW_DRIVE_GONE), ended)
        self.assertEqual(journal, {}, 'the mirror card of the page goes on from here')
        self.every_file('the new drive failed')
        self.brake(None)
        self.started('old.img')
        self.every_file('the server started without the new drive')
        # The page's way for a mirror that lost a drive takes it from here.
        array = mirror_add.md_array('/sys/block', Path(self.arrays()[0]).name)
        self.assertTrue(array['degraded'] and mirror_add.why_not(array) is None, array)

    def test_a_drive_a_little_smaller_is_enough(self):
        run(['losetup', '-d', self.device('new.img')])
        (self.work / 'new.img').unlink()
        self.connect('new.img', self.size - 100)
        ended = self.protect({})
        self.assertEqual(ended['state'], 'done', ended)
        self.each_drive_alone()

    def test_after_a_bigger_second_drive_one_as_big_as_the_first_can_replace_either(self):
        run(['losetup', '-d', self.device('new.img')])
        (self.work / 'new.img').unlink()
        self.connect('new.img', self.size * 2)
        self.assertEqual(self.protect({})['state'], 'done')
        self.started('new.img')
        self.every_file('only the bigger drive is left')
        array = mirror_add.md_array('/sys/block', Path(self.arrays()[0]).name)
        self.assertLessEqual(array['min_bytes'], self.size * MIB)

    def test_a_drive_too_small_is_refused_before_anything_is_written(self):
        run(['losetup', '-d', self.device('new.img')])
        (self.work / 'new.img').unlink()
        self.connect('new.img', self.size - 200)
        sh('mkfs.ext4', '-q', '-L', 'keep-me', self.device('new.img'))
        ended = self.protect({})
        self.assertEqual((ended['state'], ended['promise']), ('failed', 'nothing_erased'))
        self.assertIn('too small', ended['message'])
        self.assertEqual(sh('blkid', '-s', 'LABEL', '-o', 'value', self.device('new.img')), 'keep-me')
        self.every_file('refused')

    def test_a_filesystem_that_reaches_the_end_never_gets_an_array(self):
        """It is moved to the new drive first instead (loop_mirror_copy.py)."""
        sh('resize2fs', self.part('old.img'))
        _config, world = self.world()
        offer = mirror_make.offer(self.context({}), world['lsblk'], storage_jobs.describe(world))
        self.assertEqual(offer['way'], mirror_make.COPY)

    def test_a_mirror_of_one_drive_an_earlier_try_left_is_joined(self):
        self.protect({})
        cut = next(n for n, step in enumerate(self.steps) if '--add' in step)
        self.fresh_drives()
        self.new_run(cut)
        self.assertIsNone(self.protect_until_cut({}))
        self.started('old.img', 'new.img')  # its note is lost: the page offers the rest again
        self.new_run()
        _config, world = self.world()
        offer = mirror_make.offer(self.context({}), world['lsblk'], storage_jobs.describe(world))
        self.assertEqual(offer['way'], mirror_make.JOIN)
        self.assertEqual(self.protect({})['state'], 'done')
        self.assertNotIn('stop the apps', self.steps)
        self.each_drive_alone()


@unittest.skipUnless(shutil.which('mkfs.xfs'), 'xfsprogs is not installed')
class XfsEndTests(ProtectCase):
    """XFS made smaller than its partition: the same way as ext4."""

    fstype = 'xfs'
    size = 900

    def prepare(self):
        part = self.erase(*self.old_disk())
        sh('mkfs.xfs', '-q', '-f', '-m', f'uuid={UUID}', '-d', f'size={self.size - 200}m', part)
        self.open_and_fill(part)

    @unittest.skipIf(WSL, MD_SKIP)
    def test_the_drive_becomes_a_mirror_with_every_file_the_same(self):
        ended = self.protect({})
        self.assertEqual(ended['state'], 'done', ended)
        self.every_file('protected')
        self.each_drive_alone()


@unittest.skipUnless(shutil.which('mkfs.btrfs'), 'btrfs-progs is not installed')
class BtrfsTests(ProtectCase):
    """A Btrfs filesystem on one drive: way BTRFS, with the drive open the whole time."""

    fstype = 'btrfs'
    size = BTRFS_MIB

    def setUp(self):
        room = mock.patch.object(mirror_make, 'UNALLOCATED_NEEDED', 256 * MIB)
        room.start()
        self.addCleanup(room.stop)
        super().setUp()

    def prepare(self):
        part = self.erase(*self.old_disk(), layout='mirror_second')
        sh('mkfs.btrfs', '-q', '-f', '-U', UUID, part)
        self.open_and_fill(part)

    def test_what_the_installed_btrfs_says_is_read(self):
        usage = ['btrfs', 'filesystem', 'usage', '--raw', str(self.mount)]
        free, used, profiles = mirror_make.btrfs_usage(run, str(self.mount))
        self.assertTrue(free and used and profiles, run(usage))
        self.assertEqual(
            mirror_make.btrfs_errors(run, str(self.mount)), 0, run(['btrfs', 'device', 'stats', str(self.mount)])
        )
        _config, world = self.world()
        self.assertTrue(mirror_make.holding(world['lsblk'], UUID), world['lsblk'])

    def test_the_drive_becomes_a_mirror_with_every_file_the_same(self):
        journal = {}
        ended = self.protect(journal)
        self.assertEqual(ended['state'], 'done', ended)
        self.assertEqual(journal, {})
        self.assertNotIn('stop the apps', self.steps)
        self.every_file('protected')
        self.assertEqual(sh('btrfs', 'scrub', 'start', '-B', str(self.mount)).count('no errors found'), 1)
        self.each_drive_alone()

    def test_the_power_fails_before_each_step(self):
        def after_cut(journal, why):
            pool = any('device add' in step for step in self.steps)
            self.started('old.img')
            if pool:  # as the drive-return service opens a pool that misses a drive
                run(['mount', '-o', 'degraded,ro', self.part('old.img'), str(self.mount)])
            self.every_file(f'{why}, the media drive alone')
            self.started('old.img', 'new.img')
            self.ended_well(self.go_on(journal), why)

        self.cut_before_each_step(after_cut)

    def test_the_old_drive_away_in_the_middle_keeps_the_filesystem_closed(self):
        """What is not copied yet is on the media drive only, so the new one alone must not be
        opened for the apps to write to."""
        self.protect({})
        cut = next(n for n, step in enumerate(self.steps) if 'balance start' in step)
        self.fresh_drives()
        self.new_run(cut)
        journal = {}
        self.assertIsNone(self.protect_until_cut(journal))
        self.started('new.img')
        run(['mount', '-o', 'degraded', self.part('new.img'), str(self.mount)])
        self.assertFalse(self.is_open(), 'opened without the drive that holds the files')
        self.started('old.img', 'new.img')
        ended = self.go_on(journal)
        self.assertEqual(ended['state'], 'done', ended)
        self.ended_well(ended, 'the media drive was away')

    def test_a_drive_without_room_to_mirror_is_refused(self):
        with mock.patch.object(mirror_make, 'UNALLOCATED_NEEDED', 10**12):
            ended = self.protect({})
            self.assertEqual(ended['message'], mirror_make.why_words('no_room'))
        self.assertFalse([step for step in self.steps if 'device add' in step or 'wipefs' in step])


if __name__ == '__main__':
    unittest.main()
