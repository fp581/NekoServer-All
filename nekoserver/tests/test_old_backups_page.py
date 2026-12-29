"""The Backups page's backups kept from before a drive change (collect.rs old_backups), as
the dashboard draws them (dashboard_harness.mjs backupsFlow): what is kept, by kind, and
"Old backups may go", which asks for the PIN again and sends exactly the origins shown
(control.rs app_old_backups_go)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import time
import unittest
from pathlib import Path

from test_dashboard_page import page

import explanations

ROOT = Path(__file__).resolve().parents[1]
A = 'a' * 32
B = 'b' * 32
WORDS = (
    '4 backups from before the apps drive was replaced (3.0 GB) are still stored next to the new ones. They stay '
    'until you restore from them or choose to delete them. They take room on the backup drives, and nothing '
    'deletes them before then.'
)
REFUSED = 'Which old backups? Reload the page and try again. Nothing was changed.'


def held(**kinds):
    return {
        'count': sum(k['count'] for k in kinds.values()),
        'bytes': sum(k['bytes'] for k in kinds.values()),
        'words': WORDS,
        'kinds': kinds,
    }


def kind(n, size, *origins):
    return {'count': n, 'bytes': size, 'folders': {'/srv/backups/apps': n}, 'origins': list(origins)}


KEPT = held(apps=kind(3, 2e9, A), nextcloud=kind(1, 1e9, A, B))


def status(old):
    return {
        'format': 'neko-dashboard-v1',
        'generated_at': time.time(),
        'version': 'x',
        'acceptance': {'status': 'complete'},
        'backups': [],
        'old_backups': old,
    }


def backups(old=KEPT, steps=(), reply=None, held_answers=False):
    flow = {'status': status(old), 'steps': [list(s) for s in steps], 'held': held_answers}
    if reply:
        flow['reply'] = reply
    [said] = page(('backupsFlow', flow))
    return said


GO = [('press', 'old-backups-go'), ('type', 'drive-pin', '123456'), ('submit',)]


@unittest.skipUnless(shutil.which('node'), 'needs node')
class OldBackupsTests(unittest.TestCase):
    def test_nothing_kept_shows_nothing(self):
        said = backups({'count': 0})
        self.assertEqual(said['page'], '')
        self.assertEqual(said['buttons'], [])
        self.assertEqual(said['controls'], [])

    def test_what_is_kept_is_said_by_kind_with_the_warning_before_the_button(self):
        said = backups()
        self.assertIn(WORDS, said['page'])
        self.assertIn('App settings and databases: 3 backups, 2.0\xa0GB', said['page'])
        self.assertIn('Nextcloud files: 1 backup, 1.0\xa0GB', said['page'])
        self.assertIn(
            'First bring back anything you need. Once you choose to delete them, each new backup deletes the oldest of them.',
            said['page'],
        )
        self.assertEqual(said['buttons'], [['Delete old backups', False]])
        self.assertEqual(said['controls'], [['old-backups-go', False]])

    def test_the_button_asks_for_the_pin_and_sends_exactly_the_origins_shown(self):
        opened = backups(steps=GO[:1])
        self.assertEqual(opened['title'], 'Delete the old backups?')
        self.assertIn(['Delete old backups', True], opened['windowButtons'])
        self.assertIn(['dialog-go', True], opened['windowControls'], 'waits for the PIN')
        done = backups(
            steps=GO, reply={'ok': True, 'message': 'The backups from before the drive change can now be deleted.'}
        )
        self.assertEqual(
            done['sent'], [['old-backups-go', {'pin': '123456', 'origins': {'apps': [A], 'nextcloud': [A, B]}}]]
        )
        self.assertEqual(done['said'], 'The backups from before the drive change can now be deleted.')
        self.assertIsNone(done['window'])
        # Until the server has read them again, the button is not offered a second time.
        self.assertNotIn(['Delete old backups', False], done['buttons'])
        self.assertNotIn(['old-backups-go', False], done['controls'])
        self.assertIn('You chose to delete these', done['page'])

    def test_a_refusal_is_said_and_nothing_is_taken_as_done(self):
        said = backups(steps=GO, reply={'ok': False, 'error': 'E42', 'message': REFUSED})
        self.assertIn(REFUSED, said['window'])
        self.assertIn(['Delete old backups', False], said['buttons'])
        self.assertIn(['old-backups-go', False], said['controls'])

    def test_pressing_twice_while_the_answer_is_held_sends_once(self):
        said = backups(steps=[*GO, ('submit',), ('release',)], held_answers=True)
        self.assertEqual(len(said['sent']), 1)

    def test_a_list_that_changed_under_the_open_dialog_sends_what_was_shown(self):
        more = held(apps=kind(3, 2e9, A), nextcloud=kind(1, 1e9, A, B), host=kind(2, 5e8, B))
        said = backups(steps=[GO[0], ('status', status(more)), *GO[1:]])
        [[_, body]] = said['sent']
        self.assertEqual(body['origins'], {'apps': [A], 'nextcloud': [A, B]})
        # The page drawn again shows the new kind, and offers the button for it.
        self.assertIn('Server settings (with Samba, Steam and any extra folders): 2 backups', said['page'])

    def test_the_alert_opens_a_guide_of_its_own_that_links_the_fitting_section(self):
        guide, said = page(('guideFor', 'backups:old-kept'), ('guideShown', 'old_backups'))
        self.assertEqual(guide, 'old_backups')
        self.assertIn('select Delete old backups', said['words'])
        self.assertEqual(said['links'], [explanations.GUIDES + 'RECOVERY.md#backups-from-before-a-new-drive'])
        self.assertIn('\n### Backups from before a new drive\n', (ROOT / 'RECOVERY.md').read_text())

    def test_the_alert_names_the_button_the_page_shows(self):
        source = shutil.os.path.dirname(__file__) + '/../runtime/src/collect.rs'
        with open(source, encoding='utf-8') as f:
            collect = f.read()
        self.assertIn('press Delete old backups on the Backups page', collect)
        self.assertIn('Delete old backups', backups()['page'] + str(backups()['buttons']))


if __name__ == '__main__':
    unittest.main()
