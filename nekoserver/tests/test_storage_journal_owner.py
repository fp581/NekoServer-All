"""A job's journal is its own. A Btrfs rebuild followed by a run that let go of the operation lock
must not be given up meanwhile, must never remove or write over another job's journal or result,
and a journal that lacks what a finish needs ends with the apps started and plain words, never
with the same error at every start."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage_jobs  # noqa: E402
from neko_common import hold_operation  # noqa: E402
from tests.test_storage_jobs import ID, Jobs, last_result, promises_nothing_changed, saved_journal  # noqa: E402

MIRROR = 'fedcba9876543210'


class FollowedRebuild(Jobs):
    def setUp(self):
        super().setUp()
        self.mirror = storage_jobs.Job(
            dict(self.request('mirror_add', array='btrfs-x'), id=MIRROR),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        self.mirror.journal('rebuild', True, array='btrfs-x', member='by-id-x')
        follower = hold_operation(self.root / 'run' / storage_jobs.MIRROR_LOCK)  # the run following it
        self.addCleanup(follower.close)

    def test_give_up_is_refused_while_the_rebuild_is_followed(self):
        self.assertEqual(self.run_job('give_up'), 1)
        self.assertEqual(saved_journal(self.root)['id'], MIRROR)
        message = last_result(self.root)['message']
        self.assertIn('goes on by itself', message)
        self.assertIn('Nothing was changed', message)
        self.assertTrue(promises_nothing_changed(last_result(self.root)), 'by its code too')

    def test_the_rebuild_never_removes_another_jobs_journal(self):
        move = storage_jobs.Job(
            self.request('move', kind='photos', to='media'),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        move.journal('copy', False, here='ssd', to='media')
        storage_jobs.mirror_context(self.mirror).clear()
        self.assertEqual(saved_journal(self.root)['id'], ID)
        storage_jobs.mirror_result(self.mirror, {'state': 'done', 'message': 'The mirror is whole again.'})
        self.assertNotEqual((last_result(self.root) or {}).get('id'), MIRROR)

    def test_the_rebuild_removes_its_own_journal(self):
        storage_jobs.mirror_context(self.mirror).clear()
        self.assertIsNone(saved_journal(self.root))
        storage_jobs.mirror_result(self.mirror, {'state': 'done', 'message': 'The mirror is whole again.'})
        self.assertEqual(last_result(self.root)['id'], MIRROR)


class IncompleteJournal(Jobs):
    def damaged(self):
        self.config['locations'] = {'photos': 'media'}
        job = storage_jobs.Job(
            self.request('move', kind='photos', to='media'),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        # A journal written from an empty record: committed, without its places.
        job.journal('start', True, stopped=['nekoserver-immich.service'])

    def test_the_finish_starts_the_apps_and_says_where_the_files_are_once(self):
        self.damaged()
        self.assertEqual(storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run'), 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'problem')
        self.assertIn(
            'Everything in Photos is on Media and backups drive, where your settings keep it', result['message']
        )
        self.assertIn(['nekoserver-immich.service'], self.started)
        self.assertIsNone(saved_journal(self.root), 'the same error would come at every start')

    def test_the_start_before_docker_does_the_same(self):
        self.damaged()
        with mock.patch.object(storage_jobs, 'run', mock.Mock()) as tools:
            self.assertEqual(storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run'), 0)
        tools.assert_not_called()
        self.assertEqual(last_result(self.root)['state'], 'problem')
        self.assertIsNone(saved_journal(self.root))
