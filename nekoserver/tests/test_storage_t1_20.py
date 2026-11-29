"""T1-20 (1.0.1 drill 5): after d4 was dropped from the settings with its mount left, a new
disk was named d4 and its setup failed "Wrong filesystem already mounted at
/mnt/nekoserver-drives/d4" at every start, and every job was refused (E47) for good. A new
drive's name is free of a mount folder, an fstab line and the record; a finish that can
not succeed is shown with "Try again" and "Give it up", and giving up an added drive takes
it out of the settings."""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import neko_common  # noqa: E402
import storage_jobs  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, last_result, saved_journal  # noqa: E402


class NameTests(Jobs):
    def setUp(self):
        super().setUp()
        self.fstab = self.root / 'fstab'
        self.fstab.write_text('UUID=root / ext4 defaults 0 1\n')
        self.record = self.root / 'state/places.json'

    def name(self):
        return storage_jobs.next_drive(self.config, fstab=self.fstab, record=self.record)

    def test_a_job_made_by_another_job_writes_the_servers_own_record(self):
        """1.1.0, on a real server: a job given up (or finished after a cut) is made by
        another job, which handed it the server's state folder. That counted as "a test's
        own folder", so the record was written beside the journal and the real one kept the
        drive given up: the next setup put it back and stopped at "Drive UUID … not found"."""
        request = {'id': '0123456789abcdef', 'job': 'look'}
        first = storage_jobs.Job(request, {}, [])
        self.assertIsNone(first.record)  # None: the record on the OS disk (neko_common.PLACES_RECORD)
        made_by_it = storage_jobs.Job(request, {}, [], first.state, first.folder)
        self.assertIsNone(made_by_it.record)
        own = storage_jobs.Job(request, {}, [], self.root / 'state')
        self.assertEqual(own.record, self.root / 'state/places.json')
        self.assertEqual(storage_jobs.Job(request, {}, [], own.state).record, own.record)

    def test_the_next_name_after_the_drives_of_the_settings(self):
        self.assertEqual(self.name(), 'd4')

    def test_a_name_whose_mount_folder_is_there_is_not_used_again(self):
        (self.root / 'drives/d4').mkdir()
        self.assertEqual(self.name(), 'd5')

    def test_a_name_in_fstab_is_not_used_again(self):
        line = f'UUID=x {self.root}/drives/d4 ext4 nofail 0 2\n'
        self.fstab.write_text(self.fstab.read_text() + line)
        self.assertEqual(self.name(), 'd5')

    def test_a_name_in_the_record_is_not_used_again(self):
        config = json.loads(json.dumps(self.config))
        config['storage']['d4'] = {'uuid': 'old-d4'}
        neko_common.write_places(config, self.record)
        self.assertEqual(self.name(), 'd5')


def use_journal(root, phase='mount'):
    storage_jobs.write_state(
        'journal.json',
        {
            'id': ID,
            'job': 'use',
            'phase': phase,
            'committed': True,
            'boot': 'before',
            'started_at': 1.0,
            'request': {'format': storage_jobs.FORMAT, 'id': ID, 'job': 'use', 'how': 'erase'},
            'undo': {
                'drive': 'd5',
                'change': [['storage', 'd5', {'uuid': 'new-uuid', 'fstype': 'ext4', 'added': True}]],
            },
        },
        Path(root) / 'state',
    )


class StuckAddTests(Jobs):
    def setUp(self):
        super().setUp()
        self.config['storage']['d5'] = {'uuid': 'new-uuid', 'fstype': 'ext4', 'added': True}
        for path in self.settings:
            path.write_text(json.dumps(self.config))
        use_journal(self.root)

    def test_a_drive_whose_setup_fails_at_every_start_is_shown_with_a_way_on(self):
        with mock.patch.object(
            storage_jobs, 'setup_again', side_effect=RuntimeError('Wrong filesystem already mounted')
        ):
            code = storage_jobs.finish(
                self.config, self.settings, self.root / 'state', self.root / 'run', out=print, sleep=lambda s: None
            )
        self.assertEqual(code, 1)
        result = last_result(self.root)
        self.assertIn('Try again', result['advice'])
        self.assertIn('Give it up', result['advice'])

    def test_giving_up_an_added_drive_takes_it_out_of_the_settings(self):
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIsNone(saved_journal(self.root))
        self.assertNotIn('d5', self.saved()['storage'])
        self.assertIn('not added', last_result(self.root)['message'])

    def test_trying_again_finishes_it(self):
        self.assertEqual(self.run_job('retry'), 0)
        self.assertIsNone(saved_journal(self.root))
        self.assertEqual(self.saved()['storage']['d5']['uuid'], 'new-uuid')


class MirrorTests(Jobs):
    """T2's job D (57eb40c): mirror_add.Context asks away(folder) of the mirror's mount
    folder before the erase, the add and a cut-off finish; storage_jobs wires the drive
    check (T1-18) into it."""

    def test_the_mirror_job_is_given_the_drive_check(self):
        import mirror_add

        given = {}

        def context(**named):
            given.update(named)

        with mock.patch.object(mirror_add, 'Context', context):
            job = storage_jobs.Job(
                {'id': ID, 'job': 'mirror_add'}, self.config, self.settings, self.root / 'state', self.root / 'run'
            )
            storage_jobs.mirror_context(job)
        self.assertIsNone(given['away'](self.root / 'drives/d3/pool'))
        self.unplug('d3')
        self.assertEqual(given['away'](self.root / 'drives/d3'), 'missing')
        self.assertIsNone(given['away']('/nowhere'))

    def test_a_mirror_job_that_takes_no_drive_check_fails_loudly(self):
        import mirror_add

        def context(*, run, erase, refused, journal, progress, clear):
            raise AssertionError('never built without the drive check')

        with mock.patch.object(mirror_add, 'Context', context):
            job = storage_jobs.Job(
                {'id': ID, 'job': 'mirror_add'}, self.config, self.settings, self.root / 'state', self.root / 'run'
            )
            with self.assertRaises(TypeError):
                storage_jobs.mirror_context(job)


def mirror_journal(root, array):
    storage_jobs.write_state(
        'journal.json',
        {
            'id': ID,
            'job': 'mirror_add',
            'phase': 'rebuild',
            'committed': True,
            'boot': 'before',
            'started_at': 1.0,
            'request': {'format': storage_jobs.FORMAT, 'id': ID, 'job': 'mirror_add'},
            'undo': {'array': array, 'member': '/dev/sdc1', 'runs': 3},
        },
        Path(root) / 'state',
    )


class MirrorGiveUpTests(Jobs):
    """T5, review of T2's 6940d3f: a cut-off rebuild whose pool never comes back has only
    "Give it up"; it is taken (cut_places has no drive for it) and says where to go on."""

    def test_a_btrfs_rebuild_given_up_points_to_the_recovery_page(self):
        mirror_journal(self.root, 'btrfs-0123abcd-4567')
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIsNone(saved_journal(self.root))
        said = last_result(self.root)['message']
        self.assertIn('RECOVERY.md', said)
        self.assertIn('A drive of a Btrfs pool failed', said)
        self.assertNotIn('Run setup again', said)
        # Coordinator: what it leaves and what to do next. The replace was started (the
        # journal is committed only then), so it goes on in the kernel by itself.
        self.assertNotIn('not made part', said)
        self.assertIn('goes on by itself', said)
        self.assertIn('"sudo btrfs replace status"', said)
        self.assertIn('"sudo btrfs filesystem show"', said)
        self.assertNotIn('  ', said, 'no command set off by two spaces: the page shows one')

    def test_an_md_rebuild_given_up_points_to_the_raid_row(self):
        mirror_journal(self.root, 'md-md0')
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertIsNone(saved_journal(self.root))
        said = last_result(self.root)['message']
        self.assertIn('A drive of a RAID array failed', said)
        self.assertIn('"cat /proc/mdstat"', said)
        self.assertNotIn('  ', said)
        self.assertNotIn('not made part', said)


if __name__ == '__main__':
    unittest.main()
