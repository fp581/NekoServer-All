"""A mirror that lost a drive, or is being rebuilt, is named before files are moved onto or off
it, and a disk it could take as its replacement is not made an Extra drive without the owner's
word (the page offers that disk on the mirror's card too)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage_jobs  # noqa: E402
from tests import test_storage_jobs as base  # noqa: E402
from tests.test_storage_jobs import last_result, promises_nothing_changed  # noqa: E402
from tests.test_storage_refusals import TB4, disk, part, world  # noqa: E402


def pool(mount, rebuilding=False):
    """A Btrfs pool that lost a drive, mounted at `mount` (degraded while rebuilt too)."""
    return {
        'id': 'btrfs-0123abcd-4567',
        'kind': 'btrfs',
        'dev': None,
        'degraded': True,
        'rebuilding': rebuilding,
        'devid': 2,
        'like': '/dev/sda',
        'mount': str(mount),
        'min_bytes': 2 * 10**12,
    }


class ReplacementDiskTests(base.Jobs):
    def setUp(self):
        super().setUp()
        self.disk = disk('sdc', serial='S-AAAA', children=[part('sdc1', fstype='ext4', uuid='u-new', size=TB4)])
        patch = mock.patch.object(storage_jobs, 'world_now', return_value=world(self.disk))
        patch.start()
        self.addCleanup(patch.stop)

    def asked(self):
        shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
        return {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}

    def test_a_disk_a_mirror_could_take_is_erased_for_an_extra_drive_only_with_the_owners_tick(self):
        self.arrays.append(pool(self.root / 'media'))
        erase = dict(how='erase', disk=self.asked(), confirm=storage_jobs.confirm_words(self.row()))
        with mock.patch.object(storage_jobs, 'erase', side_effect=storage_jobs.Refused('x', 'Erased here.')) as erased:
            self.assertEqual(self.run_job('use', **erase), 1)
            said = last_result(self.root)['message']
            self.assertIn('Add the replacement drive', said)
            self.assertIn('Nothing was changed', said)
            self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')
            erased.assert_not_called()
            self.page_showed(self.disk)
            self.run_job('use', **erase, extra_ok=True)
            erased.assert_called_once()
        # Taken over as it is, it keeps its files: never pointed at the mirror's erase.
        self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 0)

    def row(self):
        return storage_jobs.describe(dict(world(self.disk), named={}))[0]

    def test_a_mirror_being_rebuilt_already_or_too_big_does_not_hold_the_disk(self):
        self.arrays.append(pool(self.root / 'media', rebuilding=True))
        self.arrays.append(dict(pool(self.root / 'media'), id='btrfs-big', min_bytes=10**15))
        erase = dict(how='erase', disk=self.asked(), confirm=storage_jobs.confirm_words(self.row()))
        self.page_showed(self.disk)
        with mock.patch.object(storage_jobs, 'erase', side_effect=storage_jobs.Refused('x', 'Erased here.')):
            self.run_job('use', **erase)
        self.assertIn('Erased here.', last_result(self.root)['message'])


class MoveTests(base.Jobs):
    def test_a_move_onto_a_mirror_being_rebuilt_says_it_made_the_rebuild_slower(self):
        self.arrays.append(pool(self.root / 'media', rebuilding=True))
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        said = last_result(self.root)['message']
        self.assertIn('Media and backups drive is a mirror that is being rebuilt', said)
        self.assertIn('made its rebuild slower', said)

    def test_the_look_names_the_mirror_before_a_move_onto_or_off_it(self):
        weak = storage_jobs.weak_mirrors(self.config, [pool(self.root / 'media')])
        self.assertEqual(weak, {'media': 'has lost a drive'})
        self.config['locations'] = {'music': 'media'}
        targets = {t['to']: t for t in storage_jobs.targets(self.config, 'music', 0, weak)}
        self.assertIn('is a mirror that has lost a drive', targets['d3']['mirror_words'])  # off it
        self.assertIsNone(storage_jobs.targets(self.config, 'photos', 0, {})[0]['mirror_words'])


if __name__ == '__main__':
    unittest.main()
