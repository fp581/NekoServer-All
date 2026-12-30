"""Add protection by a move to the new drive first (mirror_copy.py), on loop devices (root tier): a
media drive whose filesystem reaches its end is copied to a new mirror of one drive, and joins it
after the second yes. Every file is the same by its checksum at every point.

Run through tests/mirror-loop-tests.sh, on the drives and with the cuts of loop_mirror_make.py. The
real mdadm, mkfs, rsync and mount do the work, and migrate.py's real move: only the apps, setup and
the server's check are stand-ins, and the lines of /etc/fstab are in a file of the test's own."""

import json
import os
import shutil
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

import migrate
import mirror_copy
import mirror_make
import storage_jobs
from tests.loop_mirror_add import MD_SKIP, WSL, sh
from tests.loop_mirror_make import BRAKE, UUID, PowerCut, ProtectCase, run
from tests.loop_storage_jobs import MIB

COPY_MIB = 500  # 128 of them stay unused in the mirror
SMALL_FILES = 12
# What only reads is no step: a cut before it is the same as one after the step before it.
READS = ('findmnt', 'lsblk', 'systemctl')


@unittest.skipIf(WSL, MD_SKIP)
@unittest.skipUnless(shutil.which('mdadm') and shutil.which('rsync'), 'mdadm or rsync is not installed')
class CopyCase(ProtectCase):
    size = COPY_MIB

    def setUp(self):
        self.boot, self.before_run = 1, None
        self.real_run, self.real_copy = migrate.run, migrate.copy
        for name, stand_in in (
            ('run', self.moving),
            ('record', self.noted_by_the_move(migrate.record)),
            ('switch_fstab', self.stepped('switch fstab', migrate.switch_fstab)),
            ('set_drive', self.stepped('switch the settings', migrate.set_drive)),
            ('load_settings', lambda path: (Path(path), json.loads(Path(path).read_text()))),
            ('mount_path', Path),
            ('nothing_at_work', lambda **given: None),
            ('setup_would_refuse', lambda inventory, uuid: None),  # it refuses every loop device
            ('steps_working', lambda config: []),
            ('stop_writers', self.apps_stopped),
            ('start_again', lambda stopped, out=print: self.step('start the apps') or []),
            ('setup_again', lambda *given: self.step('setup again')),
            ('server_check', lambda config, before: self.step('check the server')),
            ('active', lambda units: []),
            ('this_boot', lambda: f'start {self.boot}'),
        ):
            patch = mock.patch.object(migrate, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()

    # ---- the move's stand-ins ------------------------------------------------------------------

    def moving(self, argv, timeout=None, **given):
        """migrate.run, each program that changes something a step; the drive's own folder is opened
        by the line in the test's fstab."""
        if argv[0] not in READS:
            if self.before_run:
                self.before_run(argv)
            self.step(' '.join(argv))
        if argv in (['mount', str(self.mount)], ['mount', '--', str(self.mount)]):
            argv = ['mount', '-T', str(self.fstab), str(self.mount)]
        return self.real_run(argv, timeout, **given)

    def stepped(self, name, real):
        def stand_in(*given, **named):
            self.step(name)
            return real(*given, **named)

        return stand_in

    def noted_by_the_move(self, real):
        def record(journal, **fields):
            self.step(f'the move notes {fields.get("phase")}')
            return real(journal, **fields)

        return record

    def apps_stopped(self, journal, own=()):
        migrate.record(journal, phase='stopped', stopped=['docker.service'])
        self.step('stop the apps')
        return ['docker.service']

    # ---- the drives and the settings --------------------------------------------------------------

    def prepare(self):
        """A media drive as somebody formatted it by hand: its filesystem reaches the end."""
        for name in ('state', 'staging'):
            shutil.rmtree(self.work / name, ignore_errors=True)
            (self.work / name).mkdir()
        for left in self.work.glob('migrate*'):
            left.unlink()
        self.fstab, self.settings = self.work / 'fstab', self.work / 'my-config.json'
        old = {'uuid': UUID, 'fstype': 'ext4'}
        self.settings.write_text(
            json.dumps(
                {
                    'data_mount': str(self.work / 'ssd'),
                    'media_mount': str(self.mount),
                    'storage': {'data_ssd': {'uuid': 'apps', 'fstype': 'ext4'}, 'media_hdd': old},
                }
            )
        )
        self.fstab.write_text(migrate.line_for('media_hdd', old, self.mount) + '\n')
        part = storage_jobs.erase(
            *self.old_disk(), folder=self.by_id, minimum_bytes=64 * MIB, config={}, layout='data', uuid=UUID
        )
        sh('resize2fs', part)
        self.open_and_fill(part)

    def fill(self):
        for n in range(SMALL_FILES):
            folder = self.mount / ('movies' if n % 2 else 'nekoserver/backups')
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'file-{n}.bin').write_bytes(os.urandom(MIB + n))
        self.assertTrue(self.is_open(), 'the files went into the folder and not onto the drive')
        self.written = self.checksums(self.mount)
        self.assertEqual(len(self.written), SMALL_FILES)

    def config(self):
        return json.loads(self.settings.read_text())

    def media_uuid(self):
        return self.config()['storage']['media_hdd']['uuid']

    def world(self):
        config = self.config()
        return config, dict(storage_jobs.world_now(config), by_id=storage_jobs.by_id_names(self.by_id))

    def erase(self, by_id, serial, size_bytes, **more):
        return super().erase(by_id, serial, size_bytes, **{'config': self.config(), **more})

    def all_away(self):
        while run(['mountpoint', '-q', str(self.work / 'staging')])[0] == 0:
            self.assertEqual(run(['umount', str(self.work / 'staging')])[0], 0, 'the staging folder stays open')
        super().all_away()

    def started(self, *names):
        """As ever, and then the media drive opened by its line in the fstab as it is now."""
        self.boot += 1
        super().started(*names)
        while self.is_open():
            sh('umount', str(self.mount))
        run(['mount', '-T', str(self.fstab), str(self.mount)])

    # ---- the jobs ------------------------------------------------------------------------------------

    def context(self, journal):
        ctx = super().context(journal)
        ctx.media.record = self.config()['storage']['media_hdd']
        ctx.protection = mirror_copy.Protection(self.work / 'state')
        places = self.work / 'migrate.json', self.work / 'staging', self.fstab
        ctx.moves = mirror_copy.Moves(self.settings, lambda config: None, places=places, umask=nullcontext)
        return ctx

    def record(self):
        return mirror_copy.Protection(self.work / 'state').read()

    def steps_of_the_erase(self):
        real = storage_jobs.run

        def erasing(argv, **given):
            if argv[0] not in READS:
                self.step(' '.join(argv))
            return real(argv, **given)

        return mock.patch.object(storage_jobs, 'run', erasing)

    def second_yes(self, journal):
        config, world = self.world()
        disks = storage_jobs.describe(dict(world, named=storage_jobs.settings_uuids(config)))
        old = next(d for d in disks if d['by_id'] == 'test-old.img')
        with self.steps_of_the_erase():
            return mirror_copy.second_yes(old, self.context(journal))

    def half(self):
        config, world = self.world()
        disks = storage_jobs.describe(dict(world, named=storage_jobs.settings_uuids(config)))
        return mirror_copy.half_done(self.context({}), disks)

    def moved(self):
        self.new_run()
        ended = self.protect({})
        self.assertEqual((ended['state'], ended['message']), ('done', mirror_copy.MOVED_WORDS), ended)
        self.new_run()

    def until_cut(self, job, journal):
        try:
            return job(journal)
        except PowerCut:
            return None

    # ---- what must be true --------------------------------------------------------------------------

    def old_drive_is_whole(self, why):
        """The old drive, alone and on its own, has every file: it was only read."""
        self.all_away()
        self.connect('old.img')
        sh('mount', '-o', 'ro', self.part('old.img'), str(self.mount))
        self.every_file(f'{why}: the old drive alone')

    def moved_or_as_before(self, why):
        """In use now: the new drive, with the way back; or the old one, and the new one is free."""
        self.every_file(why)
        if self.media_uuid() != UUID:
            self.assertEqual(self.record()['step'], mirror_copy.MOVED, why)
            self.assertTrue(self.half()['can_go_back'], why)
            return
        self.assertIsNone(self.record(), why)
        self.assertEqual(self.arrays(), [], f'{why}: its half-made mirror is left')
        _config, world = self.world()
        offer = mirror_make.offer(self.context({}), world['lsblk'], storage_jobs.describe(world))
        usable = [d['by_id'] for d in offer['disks'] if d['ok']]
        self.assertIn('test-new.img', usable, f'{why}: {offer}')


class MoveTests(CopyCase):
    def test_the_whole_way_with_every_file_the_same(self):
        self.moved()
        self.assertNotEqual(self.media_uuid(), UUID)
        self.every_file('moved')
        (array,) = self.arrays()
        self.assertIn('Raid Devices : 1', sh('mdadm', '--detail', array))
        self.assertEqual(self.config()['storage']['media_hdd']['previous_drive']['uuid'], UUID)
        (self.mount / 'later.bin').write_bytes(os.urandom(MIB))
        self.written = self.checksums(self.mount)
        # A restart between the steps, then the second yes.
        self.started('old.img', 'new.img')
        self.every_file('started again')
        journal = {}
        ended = self.second_yes(journal)
        self.assertEqual((ended['state'], journal), ('done', {}), ended)
        self.assertEqual(self.record()['step'], mirror_copy.WHOLE)
        self.assertNotIn('previous_drive', self.config()['storage']['media_hdd'])
        self.assertIn('Raid Devices : 2', sh('mdadm', '--detail', self.arrays()[0]))
        _config, world = self.world()
        self.assertIsNone(mirror_make.offer(self.context({}), world['lsblk'], storage_jobs.describe(world)))
        self.each_drive_alone()

    def test_the_old_drive_can_join_whichever_drive_is_the_bigger_one(self):
        for new in (self.size - 100, self.size * 2):
            with self.subTest(new=new):
                self.fresh_drives()
                run(['losetup', '-d', self.device('new.img')])
                (self.work / 'new.img').unlink()
                self.connect('new.img', new)
                self.moved()
                self.assertEqual(self.second_yes({})['state'], 'done')
                self.each_drive_alone()

    def test_the_power_fails_before_each_step(self):
        def after_cut(journal, why):
            self.old_drive_is_whole(why)
            self.started('old.img', 'new.img')
            self.every_file(f'{why}, before the move is finished or undone')
            ended = self.go_on(journal)
            self.assertIn((ended or {}).get('state'), (None, 'undone', 'done'), f'{why}: {ended}')
            self.moved_or_as_before(why)

        self.cut_before_each_step(after_cut)

    def test_the_power_fails_in_the_middle_of_the_copy(self):
        def half_a_copy(source, target, **given):
            self.real_copy(source, target, only=['movies'])
            raise PowerCut('in the middle of the copy')

        journal = {}
        with mock.patch.object(migrate, 'copy', half_a_copy):
            self.assertIsNone(self.until_cut(self.protect, journal))
        self.old_drive_is_whole('half copied')
        self.started('old.img', 'new.img')
        self.assertEqual(self.go_on(journal)['state'], 'undone')
        self.moved_or_as_before('half copied')
        self.assertEqual(self.media_uuid(), UUID)
        self.moved()  # and it can be started again at once
        self.every_file('moved at the second try')

    def test_a_new_drive_that_keeps_other_bytes_is_not_used(self):
        def spoiled(argv):
            """One file changed on the new drive, with its size and time as they were, right before it
            is closed to be read back."""
            found = self.work / 'staging/movies/file-1.bin'
            if argv[0] == 'umount' and found.exists():
                was = found.stat()
                with open(found, 'r+b') as there:
                    there.write(b'other bytes')
                os.utime(found, ns=(was.st_atime_ns, was.st_mtime_ns))

        self.before_run = spoiled
        ended = self.protect({})
        self.before_run = None
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_copy.NEW_DAMAGED), ended)
        self.moved_or_as_before('read back wrong')
        self.assertEqual(self.media_uuid(), UUID)


class SecondYesTests(CopyCase):
    def test_the_power_fails_before_each_step(self):
        def after_cut(journal, why):
            self.started('new.img')
            self.every_file(f'{why}, the new drive alone')
            self.started('old.img', 'new.img')
            self.new_run()
            if journal and journal['committed']:
                ended = mirror_copy.join_finished(journal['undo'], self.context(journal))
            else:
                if journal:
                    self.assertEqual(mirror_copy.join_undone(self.context(journal))['state'], 'undone')
                self.every_file(why)
                # The erase was not repeated by itself; the page offers it, and it works.
                self.assertIsNone(self.half()['why_not'], why)
                ended = self.second_yes({})
            self.assertEqual(ended['state'], 'done', f'{why}: {ended}')
            self.each_drive_alone()

        self.cut_before_each_second_step(after_cut)

    def cut_before_each_second_step(self, after_cut):
        """As cut_before_each_step, from a drive moved already."""
        for cut in range(80):
            self.fresh_drives()
            self.moved()
            self.new_run(cut)
            journal = {}
            done = self.until_cut(self.second_yes, journal)
            if done:
                self.assertEqual(done['state'], 'done', done)
                self.assertGreater(cut, 5, 'the cuts reached no step of the job')
                return
            why = f'power failed before step {cut} (after: {(self.steps or ["-"])[-1]})'
            print(why, flush=True)
            after_cut(journal, why)
        self.fail(f'the job has too many steps: {self.steps}')

    def test_the_power_fails_while_the_old_drive_is_filled(self):
        for share in (0.1, 0.5, 0.9):
            with self.subTest(share=share):
                self.fresh_drives()
                self.moved()
                self.brake(BRAKE)
                self.stop_at = share
                journal = {}
                self.assertIsNone(self.until_cut(self.second_yes, journal), 'the copy was over before the cut')
                self.started('old.img')
                self.assertFalse(self.is_open(), 'a half copy was opened as the media drive')
                self.started('old.img', 'new.img')
                self.brake(None)
                self.new_run()
                ended = mirror_copy.join_finished(journal['undo'], self.context(journal))
                self.assertEqual(ended['state'], 'done', ended)
                self.each_drive_alone()

    def test_without_its_record_or_with_the_new_drive_away_the_old_drive_is_kept(self):
        self.moved()
        record = self.record()
        mirror_copy.Protection(self.work / 'state').gone()
        self.assertEqual(self.second_yes({})['message'], mirror_copy.NOTHING_HALF_DONE)
        mirror_copy.Protection(self.work / 'state').write(**record)
        self.started('old.img')
        self.assertEqual(self.second_yes({})['message'], mirror_copy.NOT_FROM_NEW)
        self.assertFalse([step for step in self.steps if 'wipefs' in step or 'sfdisk' in step])
        self.old_drive_is_whole('refused')


class BackTests(CopyCase):
    def test_the_power_fails_before_each_step_of_the_way_back(self):
        for cut in range(40):
            self.fresh_drives()
            self.moved()
            self.new_run(cut)
            journal = {}
            done = self.until_cut(lambda note: mirror_copy.gone_back(self.context(note)), journal)
            why = f'the way back, power failed before step {cut} (after: {(self.steps or ["-"])[-1]})'
            if not done:
                print(why, flush=True)
                self.old_drive_is_whole(why)
                self.started('old.img', 'new.img')
                self.every_file(why)
                self.go_on(journal)
            self.every_file(why)
            back = self.media_uuid() == UUID
            self.assertEqual(self.record() is None, back, why)
            if done:
                self.assertEqual((done['message'], back), (mirror_copy.BACK_WORDS, True))
                self.assertGreater(cut, 5, 'the cuts reached no step of the way back')
                return
        self.fail(f'the way back has too many steps: {self.steps}')


if __name__ == '__main__':
    unittest.main()
