"""The dashboard's Restore page (dashboard/app.js): what it asks the server for, step by step,
and what it shows. The program behind it is in test_restore_page.py."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / 'lab'))

import real_restore_page  # noqa: E402
import restore_page  # noqa: E402
from test_dashboard_page import NODE, page  # noqa: E402

APP = (ROOT / 'dashboard/app.js').read_text()
NIGHT = 'hdd:snapshot-1792900000000000-1'


def backup(key, words, **more):
    return {'id': key, 'words': words, 'recommended': False, **more}


def place(name, words, date, *backups, **more):
    return {'place': name, 'words': words, 'date': date, 'who': [], 'notes': [], 'backups': list(backups), **more}


def found(**more):
    """What a look finds: photos in two places, two people's Nextcloud files, a password
    list and a night of the app settings."""
    photos = [
        place('hdd', 'The media drive: the photo copy', '2026-10-25 03:00 UTC', backup('hdd:a', 'October')),
        place(
            'usb',
            'The USB backup drive: the weekly USB copy',
            '2026-11-01 03:00 UTC',
            backup('usb:everything', 'Everything ever saved'),
            backup('usb:b', 'As of the last backup', recommended=True),
        ),
    ]
    cloud = [place('usb', 'The USB backup drive', '2026-11-01', backup('usb:b', 'November'), who=['amy', 'bob'])]
    lists = [place('hdd', 'The media drive', '2026-11-01', backup('hdd:monthly.1-1', 'November', password=True))]
    nights = [place('hdd', 'The media drive', '2026-11-01', backup(NIGHT, 'Last night', apps=['jellyfin', 'odd']))]
    kinds = {
        'photos': ('Photos and videos (Immich)', photos),
        'cloud': ('Nextcloud files', cloud),
        'passwords': ('The list of app passwords', lists),
        'apps': ('App settings, from a nightly backup', nights),
    }
    rows = [
        {'kind': kind, 'words': words, 'places': places, 'newest': '', 'notes': []}
        for kind, (words, places) in kinds.items()
    ]
    rows[0]['newest'] = 'The newest backup is on the USB backup drive: 2026-11-01 03:00 UTC.'
    return {'kinds': rows, 'notes': [], 'unfinished': [], **more}


def plan(**more):
    rows = [['Size', '7 bytes (free space where it goes: 1.0 TB)'], ['Into', '/mnt/m/restored/photos-1 (a new folder)']]
    return {'rows': rows, 'target': '/mnt/m/restored/photos-1', 'password': False, **more}


@unittest.skipUnless(NODE, 'node is not installed')
class RestorePageTests(unittest.TestCase):
    def flow(self, *steps, look=None, **more):
        answers = {'look': look or found(), 'check': plan(), **more.pop('answers', {})}
        (flow,) = page(('restoreFlow', {'answers': answers, 'steps': steps, **more}))
        return flow

    def jobs(self, flow):
        return [asked['job'] for asked in flow['asked']]

    def test_opening_the_page_looks_for_backups_and_offers_each_kind(self):
        flow = self.flow()
        self.assertEqual(flow['asked'], [{'job': 'look'}])
        for kind in restore_page.FACTS['kinds']:
            self.assertIn(f'restore-what:{kind}', flow['keys'])
        self.assertNotIn('restore-check', flow['keys'])  # nothing chosen yet

    def test_the_newest_place_and_its_recommended_date_are_chosen_first(self):
        flow = self.flow(['press', 'restore-what:photos'], ['press', 'restore-check'])
        self.assertIn('The newest backup is on the USB backup drive', flow['form'])
        asked = flow['asked'][-1]
        self.assertEqual(asked, {'job': 'check', 'what': 'photos', 'who': '', 'backup': 'usb:b', 'path': ''})

    def test_a_restore_is_checked_shown_and_only_then_done(self):
        flow = self.flow(['press', 'restore-what:photos'], ['press', 'restore-check'])
        self.assertIn('restore-plan:done', flow['parts'])
        self.assertIn('/mnt/m/restored/photos-1 (a new folder)', flow['form'])
        self.assertIn('free space where it goes', flow['form'])
        self.assertEqual(self.jobs(flow), ['look', 'check'])
        done = {'message': '2 files were restored into /mnt/m/restored/photos-1.', 'next': ['Open Immich'], 'at': 1}
        flow = self.flow(
            ['press', 'restore-what:photos'],
            ['press', 'restore-check'],
            ['press', 'restore-go'],
            answers={'restore': done},
        )
        self.assertEqual(flow['asked'][-1], {'job': 'restore', 'plan': 'job-2', 'password': ''})
        self.assertIn('restore-result:done', flow['parts'])
        self.assertIn('2 files were restored into', flow['now'])
        self.assertIn('Open Immich', flow['now'])

    def test_another_choice_takes_the_check_away(self):
        flow = self.flow(
            ['press', 'restore-what:photos'], ['press', 'restore-check'], ['pick', 'restore-date', 'usb:everything']
        )
        self.assertNotIn('restore-go', flow['keys'])
        self.assertNotIn('restore-plan:done', flow['parts'])

    def test_a_check_that_was_refused_says_why_and_offers_no_restore(self):
        no_room = {'state': 'refused', 'message': 'There is not enough free space. It needs 9 GB; 1 GB is free.'}
        flow = self.flow(['press', 'restore-what:photos'], ['press', 'restore-check'], answers={'check': no_room})
        self.assertIn('restore-plan:refused', flow['parts'])
        self.assertIn('It needs 9 GB; 1 GB is free.', flow['form'])
        self.assertNotIn('restore-go', flow['keys'])

    def test_one_file_is_picked_from_the_backups_own_list(self):
        choice = {'what': 'cloud', 'who': 'bob', 'backup': 'usb:b', 'path': ''}
        entries = [
            {'name': 'Letters', 'path': 'files/Letters', 'type': 'folder', 'files': 2},
            {'name': 'Taxes.pdf', 'path': 'files/Taxes.pdf', 'type': 'file', 'bytes': 2000},
        ]
        names = {'choice': choice, 'folder': 'files', 'find': '', 'entries': entries, 'more': False, 'not_shown': 1}
        steps = [
            ['press', 'restore-what:cloud'],
            ['pick', 'restore-who', 'bob'],
            ['press', 'restore-part:one'],
        ]
        flow = self.flow(*steps, answers={'names': names})
        self.assertIn(['restore-check', True], flow['controls'])  # off until one is chosen
        flow = self.flow(*steps, ['press', 'restore-show-files'], answers={'names': names})
        self.assertEqual(flow['asked'][-1], {'job': 'names', **choice, 'folder': '', 'find': ''})
        for words in ('Letters/', '2 files', 'Taxes.pdf', '1 name can’t be shown here'):
            self.assertIn(words, flow['form'])
        self.assertRegex(flow['form'], r'2\.0\sKB')
        found_one = self.flow(
            *steps, ['press', 'restore-show-files'], ['submit', 'restore-find', ' tax '], answers={'names': names}
        )
        self.assertEqual(found_one['asked'][-1], {'job': 'names', **choice, 'folder': '', 'find': 'tax'})

    def test_another_persons_list_is_not_shown_for_this_one(self):
        choice = {'what': 'cloud', 'who': 'amy', 'backup': 'usb:b', 'path': ''}
        entry = {'name': 'Diary.txt', 'path': 'files/Diary.txt', 'type': 'file', 'bytes': 1}
        names = {'choice': choice, 'folder': '', 'find': '', 'entries': [entry], 'more': False, 'not_shown': 0}
        flow = self.flow(
            ['press', 'restore-what:cloud'],
            ['press', 'restore-part:one'],
            ['press', 'restore-show-files'],
            ['pick', 'restore-who', 'bob'],
            answers={'names': names},
        )
        self.assertNotIn('Diary.txt', flow['form'])

    def test_the_backup_password_is_asked_sent_once_and_gone_from_the_box(self):
        steps = [['press', 'restore-what:passwords'], ['press', 'restore-check']]
        sealed = {'check': plan(password=True), 'restore': {'state': 'failed', 'message': 'Wrong password.', 'at': 1}}
        without = self.flow(*steps, ['press', 'restore-go'], answers=sealed)
        self.assertEqual(self.jobs(without), ['look', 'check'])
        self.assertIn('backup password', without['said'])
        flow = self.flow(*steps, ['pick', 'restore-password', 'correct horse'], ['press', 'restore-go'], answers=sealed)
        self.assertEqual(flow['asked'][-1], {'job': 'restore', 'plan': 'job-2', 'password': 'correct horse'})
        self.assertIn(['password', '', False], flow['boxes'])
        self.assertNotIn('correct horse', flow['now'] + flow['form'] + flow['said'])
        self.assertIn('Wrong password.', flow['now'])

    def test_one_app_or_every_app(self):
        flow = self.flow(['press', 'restore-what:apps'], ['press', 'restore-check'])
        self.assertEqual(flow['asked'][-1]['who'], '')
        self.assertIn('Every app', flow['form'])
        commands = {'state': 'done', 'message': 'In /r.', 'at': 1, 'commands': ['sudo docker stop x', 'sudo mv a b']}
        flow = self.flow(
            ['press', 'restore-what:apps'],
            ['pick', 'restore-who', 'odd'],
            ['press', 'restore-check'],
            ['press', 'restore-go'],
            answers={'restore': commands},
        )
        self.assertEqual(flow['asked'][-2]['who'], 'odd')
        self.assertIn('copy', self.keys_now(commands))

    def keys_now(self, result):
        (each,) = page(('marksOf', ['restoreFlow', {'answers': {'look': found()}, 'state': {'result': result}}]))
        return {key for node in each for key in node['keys']}

    def test_a_refusal_of_the_control_service_is_said_on_the_page(self):
        busy = {'ok': False, 'error': 'E47', 'message': 'Weekly USB copy is running now. Try again when it is done.'}
        flow = self.flow(
            ['press', 'restore-what:photos'],
            ['press', 'restore-check'],
            ['press', 'restore-go'],
            refused={'restore': busy},
        )
        self.assertIn('Weekly USB copy is running now.', flow['form'])

    def test_a_restore_at_work_shows_how_far_it_is_and_no_form(self):
        progress = {'files_done': 3, 'files_total': 10, 'bytes_done': 3000, 'bytes_total': 10000}
        at_work = {'working': True, 'restoring': True, 'progress': progress, 'found': found()}
        flow = self.flow(state=at_work)
        self.assertEqual(flow['asked'], [])  # a look would only be refused
        self.assertIn('restore-result:working', flow['parts'])
        self.assertIn('3 of 10 files copied', flow['now'])
        self.assertNotIn('restore-what:photos', flow['keys'])

    def test_a_restore_that_was_cut_off_and_its_folder_are_said(self):
        cut = {'state': 'failed', 'message': 'The restore stopped half way.', 'at': 1}
        flow = self.flow(look=found(unfinished=['/mnt/m/restored/photos-1']), state={'result': cut})
        self.assertIn('restore-result:failed', flow['parts'])
        self.assertIn('restore-unfinished', flow['parts'])
        self.assertIn('/mnt/m/restored/photos-1', flow['now'])

    def test_without_the_pin_nothing_is_asked_or_shown(self):
        flow = self.flow(access={'signed_in': False, 'pin_set': True})
        self.assertEqual((flow['asked'], flow['now']), ([], ''))
        self.assertEqual(flow['keys'], ['restore-unlock'])
        none = self.flow(access={'signed_in': False, 'pin_set': False})
        self.assertEqual(none['keys'], [])
        self.assertIn('this server has none yet', none['form'])

    def test_the_check_on_a_real_install_reads_the_same_answers(self):
        self.assertEqual(real_restore_page.ANSWER_OF, {job: name for job, (_, name) in restore_page.JOBS.items()})
        photo = real_restore_page.new_photo()
        self.assertTrue(photo.startswith(b'\x89PNG') and photo.endswith(b'IEND\xaeB`\x82'))
        self.assertNotEqual(photo, real_restore_page.new_photo())

    def test_the_check_on_a_real_install_chooses_the_pin_it_unlocks_with(self):
        """Setup answered with Enter leaves no PIN, so nothing saved could unlock the page."""
        from modules import dashboard

        with (
            mock.patch.object(dashboard, 'save_pin', return_value=True) as saved,
            mock.patch.object(dashboard, 'restart_control') as restarted,
            mock.patch('builtins.print') as said,
        ):
            pin = real_restore_page.choose_pin()
        self.assertRegex(pin, r'^\d{8}$')
        self.assertEqual(saved.call_args.args[2], pin)
        restarted.assert_called_once()
        self.assertNotIn(pin, str(said.call_args_list))

    def test_the_pin_is_tried_only_once_the_control_service_answers(self):
        """Just restarted, it refuses the right PIN too, and nothing after it would work."""
        away, locked = {'error': 'E21', 'ok': False}, {'error': 'E43', 'ok': False}

        def tried(*answers):
            asked, left = [], list(answers)
            page = real_restore_page.Page()

            def ask(name, **body):
                asked.append(name)
                if name != 'unlock':
                    return left.pop(0) if len(left) > 1 else left[0]
                return {'ok': True, 'token': 't'} if left == [locked] else away

            page.ask = ask
            with (
                mock.patch.object(real_restore_page, 'CONTROL_STARTS', 0.2),
                mock.patch('real_setup.time.sleep'),
                mock.patch.object(real_restore_page, 'check') as check,
            ):
                return real_restore_page.unlocked(page, '12345678', 'switch-off-prepare'), asked, check.call_args

        fine, asked, _ = tried(away, away, locked)
        self.assertTrue(fine)
        self.assertEqual(asked.index('unlock'), 4)
        # It never answers: said with the server's own answer.
        fine, _, said = tried(away)
        self.assertFalse(fine)
        self.assertEqual(said.args[2], away)

    def test_the_page_and_the_control_service_name_the_same_jobs(self):
        """Its fields are the ones restore.rs passes on, and its answers the tool's files."""
        answers = APP.split('const RESTORE_ANSWERS = {')[1].split('}')[0]
        for job, (_, name) in restore_page.JOBS.items():
            self.assertIn(f"{job}: '{name}'", answers)
        rust = (ROOT / 'runtime/src/restore.rs').read_text()
        fields = json.loads('[' + rust.split('pub const FIELDS: [&str; 9] = [')[1].split(']')[0].rstrip(', \n') + ']')
        sent = ['job', 'what', 'who', 'backup', 'path', 'folder', 'find', 'plan', 'password']
        self.assertEqual(sorted(fields), sorted(sent))
        self.assertIn("ANSWERS: [&str; 3] = [\"found\", \"names\", \"plan\"]", rust)


if __name__ == '__main__':
    unittest.main()
