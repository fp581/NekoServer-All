"""The answer to a restore test, as setup's finishing page judges it (finish_states.said)
and as the dashboard's collector does (collect.rs restore_said): the same table of cases,
tests/fixtures/restore_said_cases.json, is read by this test and by the Rust test
the_restore_answers_follow_setups_rule, so the two can never judge apart."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import finish_states  # noqa: E402

CASES = json.loads((Path(__file__).parent / 'fixtures' / 'restore_said_cases.json').read_text())


class RestoreAnswerSharedRule(unittest.TestCase):
    def test_each_case_is_judged_as_the_dashboard_judges_it(self):
        for case in CASES:
            with self.subTest(case['name']), tempfile.TemporaryDirectory() as folder:
                data = Path(folder)
                if case['checklist'] is not None:
                    report = data / 'reports' / 'acceptance' / 'latest.json'
                    report.parent.mkdir(parents=True)
                    report.write_text(json.dumps({'manual': case['checklist']}))
                if case['person'] is not None:
                    tests = data / 'reports' / 'setup' / 'person-tests.json'
                    tests.parent.mkdir(parents=True)
                    tests.write_text(json.dumps({'tests': case['person']}))
                facts = {
                    'person': finish_states.person_tests(data),
                    'witnessed': finish_states.witnessed_tests(data),
                    'said_at': finish_states.said_times(data),
                }
                self.assertEqual(finish_states.said(facts, case['test'], case['test']), case['expected'])


if __name__ == '__main__':
    unittest.main()
