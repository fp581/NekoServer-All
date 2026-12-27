"""Drive identity: the system disk is recognised from every place it is mounted, only a
whole drive (or a Btrfs subvolume) is taken as the SSD or HDD, setup asks the runtime's
drive check (check-drives) instead of keeping its own, Docker's start guard must run on this
Linux, the space check leaves a busy USB drive alone, and a failed restore says why."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import fcntl
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import neko_common
import snapshot_restore
from modules import capacity, docker, photo_backup, storage
from roomy import roomy_drive  # noqa: E402


def disk(name, *children):
    return {'name': name, 'type': 'disk', 'size': '1T', 'children': list(children)}


def part(name, fstype, uuid, mountpoint=None, mountpoints=None):
    return {
        'name': name,
        'type': 'part',
        'fstype': fstype,
        'uuid': uuid,
        'size': '500G',
        'mountpoint': mountpoint,
        'mountpoints': mountpoints if mountpoints is not None else [mountpoint],
    }


class SystemDiskTests(unittest.TestCase):
    def test_a_btrfs_system_partition_shown_at_home_is_still_the_system_disk(self):
        # lsblk's MOUNTPOINT shows one of the subvolume mounts; MOUNTPOINTS has them all.
        inventory = {
            'blockdevices': [
                disk(
                    'nvme0n1',
                    part('nvme0n1p1', 'vfat', 'EF-01', '/efi'),
                    part('nvme0n1p2', 'btrfs', 'root-uuid-1', '/home', ['/home', '/', '/.snapshots']),
                    part('nvme0n1p3', 'ext4', 'spare-uuid-1'),
                ),
                disk('sdb', part('sdb1', 'ext4', 'ssd-uuid-01')),
            ]
        }
        self.assertEqual([v['uuid'] for v in storage.discover_filesystems(inventory)], ['ssd-uuid-01'])

    def test_an_efi_partition_at_efi_marks_the_system_disk(self):
        inventory = {
            'blockdevices': [
                disk('sda', part('sda1', 'vfat', 'EF-01', '/efi'), part('sda2', 'ext4', 'other-uuid-1')),
                disk('sdb', part('sdb1', 'ext4', 'ssd-uuid-01')),
            ]
        }
        self.assertEqual([v['uuid'] for v in storage.discover_filesystems(inventory)], ['ssd-uuid-01'])
        self.assertTrue(storage.holds_system(inventory['blockdevices'][0]))
        self.assertFalse(storage.holds_system(inventory['blockdevices'][1]))
        # Its FAT boot partition is not named as a drive to reformat.
        import drive_table

        message = drive_table.none_usable(drive_table.rows(inventory, {}), 'data_ssd', {})
        self.assertNotIn('sda1', message)
        self.assertIn('/efi', photo_backup.SYSTEM_MOUNTS)

    def test_lsblk_is_asked_for_every_mountpoint(self):
        with mock.patch.object(storage, 'call', return_value='{"blockdevices": []}') as call:
            storage.inventory_now()
        columns = call.call_args[0][0][-1].split(',')
        self.assertIn('MOUNTPOINTS', columns)
        self.assertIn('MOUNTPOINT', columns)


class FolderMountTests(unittest.TestCase):
    def test_a_folder_of_an_ext4_drive_mounted_there_is_refused_not_saved_as_a_subvolume(self):
        sources = {'/srv/nekoserver': '/dev/sdb1[/old-share]'}
        with (
            mock.patch.object(storage, 'findmnt', side_effect=lambda column, target, *a, **k: sources[str(target)]),
            mock.patch.object(
                storage, 'mounted_filesystem', side_effect=[('aaaa-1111', 'ext4'), ('aaaa-1111', 'btrfs')]
            ),
            mock.patch.object(storage.Path, 'mkdir'),
            mock.patch.object(storage.Path, 'exists', return_value=True),
            mock.patch.object(storage.Path, 'resolve', lambda self, strict=False: self),
        ):
            with self.assertRaisesRegex(RuntimeError, 'Only the folder /old-share of the drive is open'):
                storage.mount_and_check('aaaa-1111', '/srv/nekoserver', None, 'ext4')
            # A Btrfs subvolume there is what it looks like, and is returned to be saved.
            self.assertEqual(storage.mount_and_check('aaaa-1111', '/srv/nekoserver', None, 'btrfs'), '/old-share')

    def test_mount_all_saves_no_subvolume_for_an_ext4_drive(self):
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/srv/media',
            'storage': {
                'data_ssd': {'uuid': 'aaaa-1111', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'bbbb-2222', 'fstype': 'ext4'},
            },
        }
        sources = {'/srv/nekoserver': '/dev/sdb1[/old-share]', '/srv/media': '/dev/sdc1'}
        devices = {'/srv/nekoserver': ('aaaa-1111', 'ext4'), '/srv/media': ('bbbb-2222', 'ext4')}
        context = mock.Mock(config=config, log=lambda *_: None)
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(storage, 'findmnt', side_effect=lambda column, target, *a, **k: sources[str(target)]),
            mock.patch.object(storage, 'call', return_value=''),
            mock.patch.object(storage, 'mounted_filesystem', side_effect=devices.get),
            mock.patch.object(storage.Path, 'mkdir'),
            mock.patch.object(storage.Path, 'exists', return_value=True),
            mock.patch.object(storage.Path, 'resolve', lambda self, strict=False: self),
        ):
            (Path(d) / 'fstab').write_text('UUID=root / ext4 defaults 0 1\n')
            specs, fstab = storage.mount_specs(config), Path(d) / 'fstab'
            with self.assertRaisesRegex(RuntimeError, 'not the whole drive'):
                storage.mount_all(context, specs, fstab)
        self.assertNotIn('subvolume', config['storage']['data_ssd'])
        context.persist_config.assert_not_called()


class DrivesFolderTests(unittest.TestCase):
    """/mnt/nekoserver-drives, the folder of the Extra drives' mount points, is root's and
    0755 like /mnt, even when setup runs inside a Drives job (the unit's UMask=0077): a 0700
    folder would shut out the apps' account, Samba, NFS and the person's login. Setup says
    so when it opens a closed one."""

    # The folder it is in, /mnt, gives the mode and owner; here /usr, root's 0755 on
    # every Linux (SonarCloud S2612: no mode written in the code).
    LIKE = Path('/usr')

    def specs(self, top, *names):
        return [(name, f'{name}-uuid-0001', 'ext4', str(top / name), None) for name in names]

    def like(self):
        seen = self.LIKE.stat()
        self.assertTrue(seen.st_mode & stat.S_IXOTH, '/usr can be passed by anyone')
        return stat.S_IMODE(seen.st_mode), (seen.st_uid, seen.st_gid)

    def test_a_closed_drives_folder_is_opened_once_and_said(self):
        with tempfile.TemporaryDirectory() as d:
            top = Path(d) / 'drives'
            top.mkdir(mode=0o700)
            top.chmod(0o700)
            if os.geteuid() == 0:
                os.chown(top, 1000, 1000)
            said = []
            storage.drives_folder_open(self.specs(top, 'd4'), said.append, top, self.LIKE)
            seen = top.stat()
            mode, owner = self.like()
            self.assertEqual(stat.S_IMODE(seen.st_mode), mode)
            if os.geteuid() == 0:
                seen_owner = (seen.st_uid, seen.st_gid)
                self.assertEqual(seen_owner, owner)
            self.assertEqual(len(said), 1)
            self.assertIn(
                f'{top}, where NekoServer opens your extra drives, was closed to other accounts (mode 0700)', said[0]
            )
            storage.drives_folder_open(self.specs(top, 'd4'), said.append, top, self.LIKE)
            self.assertEqual(len(said), 1, 'said once: the next run finds it open')

    def test_a_new_drives_folder_is_made_open_and_none_is_made_without_an_extra_drive(self):
        with tempfile.TemporaryDirectory() as d:
            top = Path(d) / 'drives'
            said = []
            storage.drives_folder_open(
                [('data_ssd', 'aaaa-1111', 'ext4', str(Path(d) / 'ssd'), None)], said.append, top
            )
            self.assertFalse(top.exists(), 'nothing changes for a server without one')
            old = os.umask(0o077)  # as inside the storage unit
            try:
                storage.drives_folder_open(self.specs(top, 'd3', 'one'), said.append, top, self.LIKE)
            finally:
                os.umask(old)
            self.assertEqual(stat.S_IMODE(top.stat().st_mode), self.like()[0])
            self.assertEqual(said, [])


class DrivesFolderLikeMntTests(unittest.TestCase):
    def test_the_mode_and_owner_are_those_of_the_folder_it_is_in(self):
        # Without `like`, the folder it is in (/mnt on a server) gives them.
        with tempfile.TemporaryDirectory() as d:
            top = Path(d) / 'drives'
            storage.drives_folder_open([('d3', 'u', 'ext4', str(top / 'd3'), None)], [].append, top)
            self.assertEqual(stat.S_IMODE(top.stat().st_mode), stat.S_IMODE(Path(d).stat().st_mode))


def findmnt_answer(text):
    return lambda argv, **_: mock.Mock(returncode=0, stdout=text)


SUBVOLUME_CONFIG = {
    'data_mount': '/srv/nekoserver',
    'media_mount': '/srv/media',
    'storage': {
        'data_ssd': {'uuid': 'aaaa-1111', 'fstype': 'btrfs', 'subvolume': '/@data'},
        'media_hdd': {'uuid': 'bbbb-2222', 'fstype': 'ext4'},
    },
}
MOUNTED = {'/srv/nekoserver': 'aaaa-1111 btrfs /dev/sdb1[/@data]', '/srv/media': 'bbbb-2222 ext4 /dev/sdc1'}


class SubvolumeCheckTests(unittest.TestCase):
    """Setup's drive check is the runtime's (check-drives, backup.rs): the UUID, filesystem
    and Btrfs subvolume of each drive, the NAS disk's WWN and a copy left connected are
    checked there once, and tested there (startup.rs: LVM snapshots, Btrfs pools, RAID
    members; backup.rs: the subvolume). Setup only asks, so there is no second copy of those
    rules to disagree with the runtime's."""

    CONFIG = SUBVOLUME_CONFIG

    def test_setup_asks_the_runtime_with_the_drives_it_chose(self):
        asked = []

        def ask(project, config, args):
            settings = json.loads(Path(args[args.index('--config') + 1]).read_text())
            asked.append((args[0], args[args.index('--drives') + 1], settings))
            return 0, 'ok'

        neko_common.verify_storage(self.CONFIG, ask=ask)
        neko_common.verify_storage(self.CONFIG, keys=('data_ssd',), ask=ask)
        self.assertEqual([a[:2] for a in asked], [('check-drives', 'data_ssd,media_hdd'), ('check-drives', 'data_ssd')])
        given = asked[0][2]
        self.assertEqual(
            {k: given[k] for k in ('data_mount', 'media_mount', 'storage')},
            {k: self.CONFIG[k] for k in ('data_mount', 'media_mount', 'storage')},
        )
        # Also the USB drive's identity (check-drives "usb"), never the rest of the settings.
        self.assertEqual(set(given), {'data_mount', 'media_mount', 'external_backup_mount', 'storage', 'photos'})

    def test_a_refusal_says_the_runtimes_own_reason(self):
        said = 'NekoServer runtime failed: Drive check failed: two drives look the same. No success recorded.'
        with self.assertRaisesRegex(RuntimeError, r'^Drive check failed: two drives look the same\.$'):
            neko_common.verify_storage(self.CONFIG, ask=lambda *a: (1, said))
        with self.assertRaisesRegex(RuntimeError, 'Exit code 2'):
            neko_common.verify_storage(self.CONFIG, ask=lambda *a: (2, ''))

    def test_a_drive_not_connected_names_its_fix_by_its_id(self):
        import known_fixes

        said = 'NekoServer runtime reason id: drive_missing\nNekoServer runtime failed: Reworded. No success recorded.'
        with self.assertRaises(known_fixes.KnownFailure) as refused:
            neko_common.verify_storage(self.CONFIG, ask=lambda *a: (1, said))
        self.assertEqual((str(refused.exception), refused.exception.reason_id), ('Reworded.', 'drive_missing'))
        import native_runtime

        self.assertEqual(native_runtime.REASON_ID_LINE, 'NekoServer runtime reason id: ')  # a format
        # The USB drive not plugged in shares that fix.
        self.assertEqual(known_fixes.fix_for('Reworded', 'usb_missing')['id'], 'drive_missing')
        # An id setup does not know is no known fix: the words, as before.
        unknown = said.replace('drive_missing', 'later_kind')
        with self.assertRaises(RuntimeError) as plain:
            neko_common.verify_storage(self.CONFIG, ask=lambda *a: (1, unknown))
        self.assertNotIsInstance(plain.exception, known_fixes.KnownFailure)

    def test_the_tree_is_read_as_the_runtime_reads_it(self):
        with mock.patch.object(neko_common, 'findmnt', return_value='u btrfs /dev/sdb1[/]'):
            self.assertEqual(neko_common.mounted_identity('/x'), ('u', 'btrfs', ''))
        with mock.patch.object(neko_common, 'findmnt', return_value=None):
            self.assertIsNone(neko_common.mounted_identity('/x'))


class GuardRunsHereTests(unittest.TestCase):
    def test_a_start_guard_that_does_not_run_here_is_never_installed(self):
        config = {'data_mount': '/srv/nekoserver', 'media_mount': '/srv/media', 'storage': {}}
        with tempfile.TemporaryDirectory() as d:
            dropin = Path(d) / 'docker.service.d/10-nekoserver-storage.conf'
            with (
                mock.patch.object(docker, 'mount_path', return_value=Path(d) / 'ssd'),
                mock.patch.object(docker, 'DOCKER_STORAGE_DROPIN', dropin),
                mock.patch.object(docker.native_runtime, 'deploy', return_value=Path(d) / 'ssd/guard'),
                mock.patch.object(docker.native_runtime, 'runs_here', return_value=False),
                mock.patch.object(docker, 'call') as call,
                self.assertRaisesRegex(RuntimeError, 'does not start on this Linux.*sudo bash install.sh'),
            ):
                docker.install_storage_guard(config)
            self.assertFalse(dropin.exists())
            call.assert_not_called()


class BusyUsbTests(unittest.TestCase):
    def test_a_usb_drive_the_weekly_copy_holds_is_not_measured(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / 'photo-backup.lock'
            held = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(held, fcntl.LOCK_EX)
            try:
                with (
                    mock.patch.object(capacity.Path, 'exists', return_value=True),
                    mock.patch.object(capacity, 'measure_usb') as measure,
                ):
                    self.assertIsNone(capacity.usb_room('aaaa-1111', [], 'ext4', lock=lock))
                    measure.assert_not_called()
            finally:
                os.close(held)
            with (
                mock.patch.object(capacity.Path, 'exists', return_value=True),
                mock.patch.object(capacity, 'measure_usb', return_value=(1, 2)) as measure,
            ):
                self.assertEqual(capacity.usb_room('aaaa-1111', [], 'ext4', lock=lock), (1, 2))


class RestoreReasonTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)

    def snapshot(self, root):
        snap = root / 'snap'
        (snap / 'payload/appdata/x').mkdir(parents=True)
        (snap / 'payload/appdata/x/a.txt').write_text('hello')
        rows = [
            {'path': 'appdata', 'kind': 'directory', 'uid': 0, 'gid': 0, 'mode': 0o755, 'size': 0},
            {'path': 'appdata/x', 'kind': 'directory', 'uid': 0, 'gid': 0, 'mode': 0o755, 'size': 0},
            {
                'path': 'appdata/x/a.txt',
                'kind': 'file',
                'uid': 0,
                'gid': 0,
                'mode': 0o644,
                'size': 5,
                'sha256': hashlib.sha256(b'hello').hexdigest(),
            },
        ]
        (snap / 'manifest.json').write_text(json.dumps({'format': 'neko-media-snapshot-v1', 'files': rows}))
        return snap

    def run_main(self, argv):
        said = io.StringIO()
        with redirect_stderr(said):
            code = snapshot_restore.main(snapshot_restore.APPS, '', argv)
        return code, said.getvalue()

    def test_a_full_drive_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            snap = self.snapshot(Path(d))
            full = RuntimeError('not enough free space: the restore needs 900.0 GB and 3.0 GB is free on that drive')
            with mock.patch.object(snapshot_restore, 'ensure_room', side_effect=full):
                code, said = self.run_main(['restore', '--snapshot', str(snap), '--destination', str(Path(d) / 'new')])
        self.assertEqual(code, 1)
        self.assertIn("Your apps' files were not changed. Reason: not enough free space", said)
        self.assertNotIn('kept in', said)

    def test_a_cut_off_restore_names_the_folder_it_leaves(self):
        with tempfile.TemporaryDirectory() as d:
            snap = self.snapshot(Path(d))
            target = Path(d) / 'new'
            with mock.patch.object(
                snapshot_restore, 'copy_row', side_effect=OSError(28, 'No space left on device', 'a.txt')
            ):
                code, said = self.run_main(['restore', '--snapshot', str(snap), '--destination', str(target)])
            self.assertTrue(target.is_dir())
        self.assertEqual(code, 1)
        self.assertIn('Reason: No space left on device (a.txt)', said)
        self.assertIn('kept in ' + str(target) + ' (incomplete)', said)

    def test_an_existing_folder_is_said_and_not_called_left_behind(self):
        with tempfile.TemporaryDirectory() as d:
            snap = self.snapshot(Path(d))
            _code, said = self.run_main(['restore', '--snapshot', str(snap), '--destination', d])
        self.assertIn(
            'Reason: The folder to restore into must be new, and given as a full path (starting with /)', said
        )
        self.assertNotIn('kept in', said)


if __name__ == '__main__':
    unittest.main()


POOL_MOUNT = {'TARGET': '/srv/nekoserver', 'SOURCE': '/dev/sdb', 'UUID,FSTYPE,SOURCE': 'pool-uuid btrfs /dev/sdb'}


class PoolMountTests(unittest.TestCase):
    """A Btrfs pool over two drives: findmnt names the member with the lowest device ID
    as the mount's source, while /dev/disk/by-uuid may point at the other one. Setup reads
    the UUID rather than comparing those two paths, which would refuse the right pool."""

    def findmnt(self, answers):
        return mock.patch.object(storage, 'findmnt', side_effect=lambda column, target, *a, **k: answers.get(column))

    def test_the_pool_mounted_from_its_other_member_passes(self):
        # by-uuid names the second member (/dev/sdc): it is not read at all.
        by_uuid = {'pool-uuid': Path('/dev/sdc')}
        with (
            self.findmnt(POOL_MOUNT),
            mock.patch.object(storage.Path, 'mkdir'),
            mock.patch.object(storage.Path, 'resolve', lambda self, strict=False: by_uuid.get(self.name, self)),
        ):
            self.assertIsNone(storage.mount_and_check('pool-uuid', '/srv/nekoserver', None, 'btrfs'))
            with self.assertRaisesRegex(RuntimeError, 'is not the one your settings name'):
                storage.mount_and_check('other-uuid', '/srv/nekoserver', None, 'btrfs')
            with self.assertRaisesRegex(RuntimeError, 'is not the one your settings name'):
                storage.mount_and_check('pool-uuid', '/srv/nekoserver', None, 'ext4')

    def test_an_empty_uuid_column_is_read_from_the_mounted_device(self):
        answers = {**POOL_MOUNT, 'UUID,FSTYPE,SOURCE': 'btrfs /dev/sdb[/@data]'}
        with self.findmnt(answers), mock.patch.object(storage, 'call', return_value='pool-uuid') as call:
            self.assertEqual(storage.mounted_filesystem('/srv/nekoserver'), ('pool-uuid', 'btrfs'))
        self.assertEqual(call.call_args[0][0][-1], '/dev/sdb')

    def test_a_rerun_with_the_pool_mounted_goes_on(self):
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/srv/media',
            'storage': {
                'data_ssd': {'uuid': 'pool-uuid', 'fstype': 'btrfs'},
                'media_hdd': {'uuid': 'hdd-uuid-1', 'fstype': 'ext4'},
            },
        }
        context = mock.Mock(config=config, apply=True, log=lambda *_: None)
        mounts = {
            '/srv/nekoserver': POOL_MOUNT,
            '/srv/media': {'SOURCE': '/dev/sdd1', 'UUID,FSTYPE,SOURCE': 'hdd-uuid-1 ext4 /dev/sdd1'},
        }
        with (
            mock.patch.object(
                storage, 'findmnt', side_effect=lambda column, target, *a, **k: mounts[target].get(column)
            ),
            mock.patch.object(storage, 'inventory_now', return_value={'blockdevices': []}),
            mock.patch.object(storage, 'resolve_storage_identity'),
            mock.patch.object(storage, 'remember_subvolumes'),
            mock.patch.object(storage, 'validate_device'),
            mock.patch.object(storage, 'save_storage'),
            mock.patch.object(storage, 'mount_all') as mount_all,
            mock.patch.object(storage, 'choose_usb'),
            mock.patch.object(storage.os, 'geteuid', return_value=0),
            mock.patch.object(storage.shutil, 'which', return_value='/usr/bin/x'),
        ):
            storage.run(context)
            mount_all.assert_called_once()
            mounts['/srv/nekoserver'] = {'SOURCE': '/dev/sde', 'UUID,FSTYPE,SOURCE': 'else-uuid btrfs /dev/sde'}
            with self.assertRaisesRegex(RuntimeError, r'Another drive \(/dev/sde\) is already open at /srv/nekoserver'):
                storage.run(context)

    def test_the_second_device_of_a_btrfs_system_pool_is_the_system_disk(self):
        inventory = {
            'blockdevices': [
                disk('sda', part('sda1', 'btrfs', 'root-uuid-1', '/')),
                disk('sdb', part('sdb1', 'btrfs', 'root-uuid-1'), part('sdb2', 'ext4', 'spare-uuid-1')),
                disk('sdc', part('sdc1', 'ext4', 'ssd-uuid-01')),
            ]
        }
        self.assertEqual(
            [v['uuid'] for v in storage.discover_filesystems(inventory, lambda name: None)], ['ssd-uuid-01']
        )

    def test_a_root_pool_named_by_another_device_is_still_the_os_filesystem(self):
        answers = {'SOURCE': '/dev/sda1', 'UUID': 'root-uuid-1'}
        with (
            self.findmnt(answers),
            mock.patch.object(storage, 'call', return_value='btrfs'),
            mock.patch.object(storage.Path, 'exists', return_value=True),
            self.assertRaisesRegex(RuntimeError, 'as if it were a drive of its own'),
        ):
            storage.validate_device('root-uuid-1', 'btrfs')


ENCRYPTED_INVENTORY = {
    'blockdevices': [
        disk('sda', part('sda1', 'ext4', 'os-uuid-001', '/')),
        disk(
            'sdb',
            {
                'name': 'sdb1',
                'type': 'part',
                'fstype': 'crypto_LUKS',
                'uuid': 'luks-outer-1',
                'children': [
                    {'name': 'secret', 'type': 'crypt', 'fstype': 'ext4', 'uuid': 'ssd-uuid-01', 'size': '1T'}
                ],
            },
        ),
        disk('sdc', part('sdc1', 'ext4', 'hdd-uuid-01')),
    ]
}


class SavedEncryptedDriveTests(unittest.TestCase):
    """A drive already in the settings (reused after a reinstall) goes through the same
    boot-unlock check as a newly chosen one."""

    def resolve(self, crypttab_text):
        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/srv/media',
            'storage': {'data_ssd': {'uuid': 'ssd-uuid-01'}, 'media_hdd': {'uuid': 'hdd-uuid-01'}},
        }
        real = storage.boot_unlock_problem
        with tempfile.TemporaryDirectory() as d:
            crypttab = Path(d) / 'crypttab'
            crypttab.write_text(crypttab_text)
            with mock.patch.object(
                storage, 'boot_unlock_problem', side_effect=lambda dev: real(dev, crypttab)
            ) as check:
                try:
                    return storage.resolve_storage_identity(config, ENCRYPTED_INVENTORY, apply=True)
                finally:
                    self.assertIn('secret', [c.args[0]['name'] for c in check.call_args_list])

    def test_a_saved_encrypted_drive_opened_by_hand_is_refused(self):
        for text in ('other UUID=1 none\n', 'secret UUID=2 /root/key luks,noauto\n'):
            with self.assertRaisesRegex(RuntimeError, '/dev/mapper/secret.*/etc/crypttab'):
                self.resolve(text)

    def test_a_saved_encrypted_drive_unlocked_at_start_passes(self):
        self.assertEqual(self.resolve('secret UUID=2 /root/key luks\n')['data_ssd']['fstype'], 'ext4')
