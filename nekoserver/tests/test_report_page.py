"""The Help page's report for a helper, as the dashboard draws it (dashboard_harness.mjs
reportFlow): it is asked for behind the PIN, and what is saved and copied is the text shown."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import shutil
import unittest
from pathlib import Path

from test_dashboard_page import page

ROOT = Path(__file__).resolve().parents[1]
TEXT = 'NekoServer report\n\n== Apps ==\nJellyfin\n  State: running — 38 °C\n'
NAME = 'nekoserver-report-2026-12-29-1432.txt'
MADE = {'ok': True, 'text': TEXT, 'name': NAME}


def report(*press, reply=MADE, **more):
    [said] = page(('reportFlow', {'reply': reply, 'press': list(press), **more}))
    return said


@unittest.skipUnless(shutil.which('node'), 'needs node')
class ReportPageTests(unittest.TestCase):
    def test_the_whole_report_is_shown_before_it_is_saved(self):
        said = report()
        self.assertEqual(said['sent'], [['/api/control/diagnostic-report', {}]])
        self.assertTrue(said['working'])
        self.assertFalse(said['stillWorking'])
        self.assertEqual(said['shown'], TEXT)
        self.assertIn('Read it before you send it.', said['said'])
        self.assertEqual(said['saved'], [])

    def test_what_is_saved_and_copied_is_the_text_shown(self):
        said = report('report-save', 'report-copy')
        self.assertEqual(said['saved'], [[NAME, said['shown']]])
        self.assertEqual(said['copied'], said['shown'])
        self.assertEqual(len(said['sent']), 1, 'nothing is asked for again')

    def test_close_and_lock_take_the_report_off_the_page(self):
        for press in (['report-close'], ['lock'], ['late']):
            with self.subTest(press=press):
                said = report(*press)
                self.assertIsNone(said['shown'])
                self.assertFalse(said['stillWorking'])

    def test_the_pin_is_asked_first_on_the_server_too(self):
        said = report(access={'local': True, 'signed_in': False, 'pin_set': True})
        self.assertEqual(said['sent'], [])
        self.assertIn('PIN', said['asksPin'])
        self.assertIsNone(said['shown'])

    def test_a_refusal_shows_no_report_and_says_why(self):
        said = report(reply={'ok': False, 'error': 'E42', 'message': 'The report is switched off on this server.'})
        self.assertIsNone(said['shown'])
        self.assertFalse(said['stillWorking'])
        self.assertIn('The report is switched off on this server.', said['toast'])

    def test_the_old_summary_is_gone(self):
        for name in ('app.js', 'index.html'):
            self.assertNotRegex((ROOT / 'dashboard' / name).read_text(), r'support-v2|Download summary|id="export"')


if __name__ == '__main__':
    unittest.main()
