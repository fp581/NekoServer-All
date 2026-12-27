"""Each backup and update has one name, in every place a person reads it: "job_names" in
runtime/src/shared.json. Setup's steps, both lists of the finishing page, the first backups,
the times page and the glossary take it from there; so do the dashboard, the server check
(which says the dashboard's names) and the phone alerts, through the runtime."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import finish_page  # noqa: E402
import finish_states  # noqa: E402
import first_checkup  # noqa: E402
import guided_setup  # noqa: E402
import wizard  # noqa: E402
from neko_common import JOB_NAMES  # noqa: E402

COLLECT = (ROOT / 'runtime/src/collect.rs').read_text(encoding='utf-8')
NOTIFY = (ROOT / 'runtime/src/notify.rs').read_text(encoding='utf-8')
# Names earlier releases gave the same jobs, one per place.
EARLIER = (
    'App backup',
    'Photo database copy',
    'Photo archive backup',
    'Music library backup',
    'Weekly photo copy',
    'Nightly app snapshot (media apps and Nextcloud)',
    'Monthly check and snapshot',
    'Daily check for app updates',
)


def table(source, name):
    """The text of one Rust table (`const NAME ... ];`)."""
    return re.search(rf'\b{name}\b[^=]*= .*?\n\];', source, re.DOTALL)[0]


class JobNameTests(unittest.TestCase):
    def test_every_monitored_job_has_a_name(self):
        jobs = re.findall(r'^    \(\s*"(\w+)",', table(COLLECT, 'JOB_SERVICES'), re.MULTILINE)
        self.assertEqual(sorted([*jobs, 'cards']), sorted(JOB_NAMES))
        self.assertEqual(len(set(JOB_NAMES.values())), len(JOB_NAMES), 'two jobs share a name')

    def test_the_photo_and_database_copies_claim_no_schedule(self):
        # Their schedule is a setting ("backup_schedule" under "photos"): not always weekly.
        for job in ('archive', 'database'):
            self.assertNotRegex(JOB_NAMES[job], r'(?i)weekly|daily|nightly')

    def test_setups_steps_are_named_after_their_backup(self):
        for step, job in {**dict(finish_states.BACKUPS), 'photo_preservation': 'archive'}.items():
            with self.subTest(step=step):
                self.assertEqual(wizard.title(step), JOB_NAMES[job])

    def test_both_lists_of_the_finishing_page_say_the_same_name(self):
        rows = [{'id': job, 'step': step, 'state': 'done'} for step, job in finish_states.BACKUPS]
        summary = {'backups': rows, 'server': {'restore': {'state': 'not_tested'}}}
        listed = [row['label'] for row in finish_page.backups_shown(summary)][:-1]
        left = [finish_page.item_name('backup:' + job, {}) for _, job in finish_states.BACKUPS]
        self.assertEqual(listed, [JOB_NAMES[job] for _, job in finish_states.BACKUPS])
        self.assertEqual(left, listed)

    def test_the_first_backups_are_named_the_same(self):
        for _unit, label, job in first_checkup.JOBS:
            if job:
                with self.subTest(job=job):
                    self.assertTrue(label.startswith(JOB_NAMES[job]), label)

    def test_the_times_page_takes_the_name_of_the_weekly_copy(self):
        page = (ROOT / 'setup-gui/setup.js').read_text(encoding='utf-8')
        self.assertIn('row(page.weekly_name,', page)
        self.assertIn("weekly_name=JOB_NAMES['external']", (ROOT / 'guided_setup.py').read_text(encoding='utf-8'))

    def test_a_sentence_of_the_times_page_says_the_same_names(self):
        for job, words in guided_setup.THE_JOBS.items():
            with self.subTest(job=job):
                self.assertEqual(words.lower(), 'the ' + JOB_NAMES[job].lower())

    def test_the_runtime_takes_every_name_from_the_table(self):
        self.assertIn('common::job_name(id)', COLLECT)
        self.assertIn('common::job_name(key)', NOTIFY)
        for source in (COLLECT, NOTIFY):
            for name in EARLIER:
                with self.subTest(name=name):
                    self.assertNotIn(f'"{name}"', source)

    def test_the_glossary_has_each_name(self):
        glossary = (ROOT / 'WRITING-GLOSSARY.md').read_text(encoding='utf-8').lower()
        for job in ('music', 'archive', 'database', 'external', 'applications', 'host', 'maintenance'):
            with self.subTest(job=job):
                self.assertIn('| ' + JOB_NAMES[job].lower() + ' |', glossary)


if __name__ == '__main__':
    unittest.main()
