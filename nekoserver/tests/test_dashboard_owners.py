"""Who may see the dashboard, changed from its Settings (dashboard_owners.py): the request the
control service writes, the settings saved in both places, and the answer the page shows."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import fcntl
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dashboard_owners  # noqa: E402

SAM, KIM = 'sam@example.com', 'kim@example.com'


class OwnersTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        self.kept, self.own = self.top / 'config.json', self.top / 'my-config.json'
        config = json.loads((ROOT / 'config.json').read_text())
        for path in (self.kept, self.own):
            path.write_text(json.dumps(config))
        self.told = []
        for name, value in (
            ('SETUP_LOCK', self.top / 'setup.lock'),
            ('OPERATION_LOCK', self.top / 'operation.lock'),
        ):
            patch = mock.patch.object(dashboard_owners, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(dashboard_owners.migrate, 'unfinished_job', return_value=None)
        self.unfinished = patch.start()
        self.addCleanup(patch.stop)

    def ask(self, tell=None, **asked):
        request = self.top / 'request.json'
        request.write_text(json.dumps({'id': 'abc', **asked}))
        tell = tell or (lambda config, _log: self.told.append(config['dashboard']['owners']))
        dashboard_owners.run(self.kept, request, self.own, tell)
        answer = json.loads((self.top / 'result.json').read_text())
        self.assertEqual(answer['id'], 'abc')
        return answer

    def saved(self):
        """The list in both copies of the settings, which always agree."""
        lists = [json.loads(p.read_text())['dashboard'].get('owners') for p in (self.kept, self.own)]
        self.assertEqual(lists[0], lists[1])
        return lists[0]

    def test_people_are_added_and_removed_in_both_copies_and_the_dashboard_is_told(self):
        self.assertIsNone(self.saved())
        self.assertEqual(self.ask(change='add', login=SAM)['state'], 'done')
        self.assertIn(KIM, self.ask(change='add', login=KIM)['message'])
        self.assertEqual(self.saved(), [SAM, KIM])
        self.ask(change='add', login='SAM@example.com')  # the same person, not a second one
        self.assertEqual(self.saved(), [KIM, 'SAM@example.com'])
        self.ask(change='remove', login=SAM)
        self.assertEqual(self.saved(), [KIM])
        self.assertEqual(self.told, [[SAM], [SAM, KIM], [KIM, 'SAM@example.com'], [KIM]])

    def test_only_me_is_a_choice_too(self):
        self.assertEqual(self.ask(change='only_me')['message'], dashboard_owners.ONLY_YOU)
        self.assertEqual(self.saved(), [])

    def test_what_setup_would_refuse_is_refused_and_nothing_is_saved(self):
        for asked in (
            {'change': 'add', 'login': 'sam'},
            {'change': 'add', 'login': 'sam@example.com\n'},
            {'change': 'add'},
            {'change': 'everyone', 'login': SAM},
            {},
        ):
            with self.subTest(asked=asked):
                self.assertEqual(self.ask(**asked)['state'], 'refused')
        self.assertIsNone(self.saved())

    def test_the_list_has_an_end(self):
        full = [f'p{n}@example.com' for n in range(dashboard_owners.dashboard.MOST_OWNERS)]
        with self.assertRaisesRegex(dashboard_owners.Refusal, 'full'):
            dashboard_owners.changed(full, {'change': 'add', 'login': SAM})
        self.assertEqual(len(dashboard_owners.changed(full, {'change': 'remove', 'login': full[0]})[0]), 19)

    def test_nothing_changes_while_setup_or_another_task_is_at_work(self):
        for name in ('setup.lock', 'operation.lock'):
            with self.subTest(name=name), open(self.top / name, 'a') as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                answer = self.ask(change='add', login=SAM)
                self.assertEqual(answer['state'], 'refused')
                self.assertIn('The list is as it was', answer['message'])
        self.unfinished.return_value = 'A NekoServer upgrade is not finished yet'
        self.assertIn('upgrade', self.ask(change='add', login=SAM)['message'])
        self.assertIsNone(self.saved())

    def test_a_dashboard_that_cannot_be_told_leaves_the_settings_as_they_were(self):
        def broken(_config, _log):
            raise RuntimeError('No room.')

        answer = self.ask(broken, change='add', login=SAM)
        self.assertEqual((answer['state'], answer['message']), ('refused', 'No room.'))
        self.assertIsNone(self.saved())


if __name__ == '__main__':
    unittest.main()
