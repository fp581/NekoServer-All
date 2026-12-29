"""The report for a helper (runtime/src/report.rs) is deny-first: what may be in it is a list.

These tests hold that list still. What the filter leaves of made-up private lines, and that a
made-up server's secrets never come out, is tested where the code is (report_filter.rs and
report.rs, `cargo test`)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

import neko_common
import wizard

ROOT = Path(__file__).resolve().parents[1]
LIST = neko_common.SHARED['diagnostic_report']
# Every field that may be in the report, as "kind field". Add one here only after asking what
# it can hold on someone's server: a name, an address or a file of theirs must never fit in it.
FIELDS = {
    'about': [
        'time made_at',
        'zone time_zone',
        'time readings_at',
        'note not_read',
    ],
    'nekoserver': [
        'version version',
        'word channel',
        'version newest_release',
        'time release_checked_at',
        'job unfinished_job',
        'text unfinished_at',
        'count steps_done',
        'step step',
        'text step_reason',
    ],
    'computer': [
        'model linux',
        'model kernel',
        'model processor',
        'size memory',
        'percent memory_used',
        'celsius temperature',
        'duration uptime',
        'version docker',
        'word docker_storage',
        'count containers_ours',
        'count containers_other',
        'version tailscale',
        'word tailscale_state',
    ],
    'drives': [
        'word drive_state',
        'size size',
        'percent used',
        'yes_no read_only',
        'count fs_errors',
        'word health',
        'celsius drive_temperature',
        'word holds',
        'word mirror',
        'word nas',
        'word drive_job',
        'yes_no drive_job_unfinished',
    ],
    'apps': [
        'word app_state',
        'word app_health',
        'yes_no answers',
        'count restarts',
        'version app_version',
        'version waiting_version',
        'time waiting_since',
        'time last_update_at',
        'word last_update',
    ],
    'checks': [
        'finding alert_now',
        'finding app_check',
        'finding server_check',
        'text server_check_detail',
        'unit failed_unit',
    ],
    'system': [
        'time system_checked_at',
        'count system_waiting',
        'word restart',
    ],
    'backups': [
        'word job_state',
        'time job_started',
        'time job_finished',
        'time job_success',
        'text job_stage',
        'text job_reason',
        'count job_missing',
        'time copy_checked',
        'count copy_damaged',
        'count copy_missing',
        'count copy_unchecked',
        'word nest_state',
        'time nest_success',
        'yes_no backup_password',
    ],
    'alerts': [
        'alert alert_seen',
        'word phone',
        'word phone_reason',
        'time phone_success',
    ],
    'logs': [
        'log log_setup',
        'log log_job',
        'log log_failed',
    ],
}


def program(name):
    """The Rust file without its tests."""
    return (ROOT / 'runtime/src' / name).read_text().split('#[cfg(test)]')[0]


class TheListTests(unittest.TestCase):
    def test_a_new_field_is_put_on_the_list_on_purpose(self):
        listed = {s['id']: [f'{f["kind"]} {f["id"]}' for f in s['fields']] for s in LIST['sections']}
        self.assertEqual(listed, FIELDS)

    def test_the_program_fills_in_every_field_and_no_other(self):
        source = program('report.rs')
        ids = {field.split()[1] for fields in FIELDS.values() for field in fields}
        for field in ids:
            self.assertIn(f'"{field}"', source)
        put = set(re.findall(r'\.put\(\s*(?:part|"[a-z]+"),\s*[^,]+,\s*"([a-z_]+)"', source))
        put |= set(re.findall(r'\.put_log\([^,]+,\s*"([a-z_]+)"', source))
        self.assertGreater(len(put), 60)
        self.assertLessEqual(put, ids)

    def test_every_step_of_setup_can_be_named(self):
        self.assertLessEqual(set(wizard.STEPS), set(LIST['steps']))

    def test_free_text_only_reaches_the_report_through_the_filter(self):
        source = program('report.rs')
        # The one line of `shown` for free text, and the one of `put_log`.
        self.assertEqual(len(re.findall(r'filter\s*\.line\(', source)), 2)
        self.assertEqual(source.count('self.lines.push('), 1)
        text = source[source.index('"text" => {') :]
        self.assertIn('.line(', text[: text.index('_ => None')])


class WhatIsNeverReadTests(unittest.TestCase):
    def test_the_report_opens_no_place_that_holds_secrets(self):
        source = program('report.rs')
        for place in (
            'secrets/',
            '.env',
            'config.php',
            'nekoserver-control',
            'secrets-key',
            'nekoserver-notifications/config',
            'nest/private',
            'nekoserver-passwords',
        ):
            self.assertNotIn(place, source)

    def test_an_apps_own_log_and_the_whole_of_docker_inspect_are_never_asked_for(self):
        source = program('report.rs')
        self.assertNotRegex(source, r'"docker",\s*"logs"')
        for asked in re.findall(r'"docker",\s*"inspect",\s*("[^"]+")', source):
            self.assertEqual(asked, '"--format"')

    def test_the_report_is_not_sent_anywhere(self):
        for name in ('report.rs', 'report_filter.rs'):
            self.assertNotRegex(program(name), r'TcpStream|UdpSocket|std::net|"curl"|"wget"')


if __name__ == '__main__':
    unittest.main()
