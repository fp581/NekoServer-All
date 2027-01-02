"""The recovery menu after a drive change (backup_origin.py): the backups from before it
are marked, so a person in a disaster does not pick a copy of the new, empty apps, and a
restore from one lets that kind's old backups go (the runtime keeps them until then,
origin.rs)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backup_origin  # noqa: E402
import recovery_wizard  # noqa: E402

OLD, NEW = 'a' * 32, 'b' * 32


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.config = {'data_mount': str(root / 'ssd'), 'media_mount': str(root / 'hdd')}
        (root / 'ssd/installer').mkdir(parents=True)
        self.nights = root / 'hdd/backups/media-applications'

    def drive(self, origin, since=0.0):
        record = Path(self.config['data_mount']) / backup_origin.APPS_RECORD
        record.write_text(json.dumps({'format': 'neko-origin-v1', 'id': origin, 'since': since}))

    def night(self, micros, origin=None):
        folder = self.nights / f'snapshot-{micros}-1'
        folder.mkdir(parents=True)
        manifest = {'format': 'neko-media-snapshot-v1', **({'origin': origin} if origin else {})}
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        return folder

    def test_when_a_drive_was_made_is_asked_only_of_a_folder_it_may_open_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive, link = Path(tmp) / 'drive', Path(tmp) / 'link'
            drive.mkdir()
            link.symlink_to(drive)
            began = time.time()
            self.assertLessEqual(backup_origin.born(drive), began + 1)
            with mock.patch.object(backup_origin.subprocess, 'run') as run:
                run.return_value.stdout = '123'
                self.assertEqual(backup_origin.born(drive), 123.0)
                self.assertNotIn(str(drive), ' '.join(run.call_args.args[0]))
                run.reset_mock()
                for refused in (link, drive / 'gone', f'{drive}/../drive', '--help', '/'):
                    self.assertEqual(backup_origin.born(refused), 0.0, refused)
                run.assert_not_called()

    def test_the_nights_from_before_a_new_drive_are_marked_and_the_new_ones_too(self):
        good = self.night(1_700_000_000_000_000, OLD)
        rc12 = self.night(1_600_000_000_000_000)  # made before origins were recorded
        empty = self.night(1_800_000_000_000_000, NEW)
        self.drive(NEW, since=1_650_000_000.0)
        shown = dict(recovery_wizard.nights_shown(self.config, 'apps', 'backups/media-applications', []))
        self.assertTrue(shown[good].endswith(backup_origin.BEFORE_DRIVE), shown)
        self.assertTrue(shown[rc12].endswith(backup_origin.BEFORE_DRIVE), shown)
        self.assertTrue(shown[empty].endswith(backup_origin.SINCE), shown)
        # Newest first, as before: the new drive's night is first, and says so.
        self.assertEqual(list(shown)[0], empty)

    def test_setup_counts_the_nights_from_before_a_new_drive(self):
        self.night(1_700_000_000_000_000, OLD)
        self.night(1_800_000_000_000_000, NEW)
        # Before the first backup on the new drive wrote its id, nothing is known.
        self.assertEqual(backup_origin.nights_from_before(self.config, self.nights), 0)
        self.drive(NEW)
        self.assertEqual(backup_origin.nights_from_before(self.config, self.nights), 1)

    def test_the_count_does_not_read_the_labels(self):
        """The nights from before are counted as found, not by the words added to their label."""
        self.night(1_700_000_000_000_000, OLD)
        self.drive(NEW)
        with mock.patch.dict(backup_origin.BEFORE, {'apps': ' - made-up words for an older night'}):
            self.assertEqual(backup_origin.nights_from_before(self.config, self.nights), 1)

    def test_nothing_is_marked_without_a_drive_change(self):
        self.drive(NEW)
        one = self.night(1_700_000_000_000_000, NEW)
        rc12 = self.night(1_600_000_000_000_000)
        shown = dict(recovery_wizard.nights_shown(self.config, 'apps', 'backups/media-applications', []))
        self.assertEqual(
            set(shown.values()),
            {recovery_wizard.when(1_700_000_000_000_000), recovery_wizard.when(1_600_000_000_000_000)},
        )
        self.assertIn(one, shown)
        self.assertIn(rc12, shown)

    def test_a_restore_from_before_lets_that_kinds_old_backups_go(self):
        self.drive(NEW)
        good = self.night(1_700_000_000_000_000, OLD)
        backup_origin.restored_from(self.config, 'apps', good, 1_700_000_000.0)
        path, let_go = backup_origin.released(self.config, 'apps')
        self.assertEqual(let_go, {OLD})
        self.assertEqual(json.loads(path.read_text())['format'], 'neko-old-backups-v1')
        self.assertEqual(backup_origin.released(self.config, 'host')[1], set())
        # Let go: no longer marked.
        shown = recovery_wizard.nights_shown(self.config, 'apps', 'backups/media-applications', [])
        self.assertFalse(any(label.endswith(backup_origin.BEFORE_DRIVE) for _, label in shown))
        # A restore of this drive's own backup lets nothing go.
        mine = self.night(1_800_000_000_000_000, NEW)
        backup_origin.restored_from(self.config, 'passwords', mine, 1_800_000_000.0)
        self.assertEqual(backup_origin.released(self.config, 'passwords')[1], set())

    def test_a_monthly_snapshot_from_before_is_marked_and_a_restore_lets_the_old_ones_go(self):
        self.drive(NEW)
        run = Path(self.config['media_mount']) / recovery_wizard.MONTHLY_DIR / '1700000000000000-1'
        run.mkdir(parents=True)
        (run / 'manifest.json').write_text(json.dumps({'origin': OLD, 'apps': ['sonarr']}))
        (run / 'restore-tests.json').write_text('{}')
        for finished, let_go in ((False, set()), (True, {OLD})):
            labels = []

            def pick(question, runs, *_, labels=labels):
                labels.extend(label for _, label in runs)
                return runs[0][0]

            with (
                self.subTest(finished=finished),
                mock.patch.object(recovery_wizard, 'choose', side_effect=pick),
                mock.patch.object(recovery_wizard, 'restore_target', return_value=Path(self.tmp.name) / 'restored/x'),
                mock.patch.object(recovery_wizard, 'app_versions', return_value=(False, 'none')),
                mock.patch.object(recovery_wizard, 'review', return_value=True),
                mock.patch.object(recovery_wizard, 'make_home'),
                mock.patch.object(recovery_wizard, 'tool', return_value=finished),
            ):
                recovery_wizard.restore_monthly(self.config, None, lambda *_: None)
            self.assertTrue(labels[0].endswith(backup_origin.BEFORE_DRIVE), labels)
            self.assertEqual(backup_origin.released(self.config, 'monthly')[1], let_go)

    def test_the_host_origin_is_the_runtimes(self):
        machine = Path(self.tmp.name) / 'machine-id'
        machine.write_text('0123456789abcdef0123456789abcdef\n')
        # The same value as origin.rs's test the_host_origin_is_the_machine_id_scrambled.
        self.assertEqual(backup_origin.system_now(machine), ('ac0f91af13ff973baee76c1e5eb32129', None))

    def test_the_terminal_lets_go_only_what_it_showed_after_a_yes(self):
        reports = Path(self.config['data_mount']) / 'reports/jobs'
        reports.mkdir(parents=True)
        row = {'count': 2, 'bytes': 2_000_000_000, 'origins': [OLD]}
        report = {'old_backups': {'apps': {'/hdd/x': row}, 'host': {'/hdd/y': {**row, 'origins': ['c' * 32]}}}}
        (reports / 'applications.json').write_text(json.dumps(report))
        found, count, _ = backup_origin.kept(self.config)
        self.assertEqual((found, count), ({'apps': {OLD}, 'host': {'c' * 32}}, 4))
        said = []
        with mock.patch('neko_common.read_settings', return_value=self.config):
            self.assertEqual(backup_origin.main(['--release'], ask=lambda _: 'no', out=said.append), 1)
            self.assertEqual(backup_origin.kept(self.config)[1], 4)
            self.assertEqual(backup_origin.main(['--release'], ask=lambda _: 'yes', out=said.append), 0)
        self.assertEqual(backup_origin.kept(self.config)[1], 0)
        self.assertTrue(said[0].startswith('4 backups from before the drive change (4.0 GB) are kept'), said)
        self.assertIn('Nothing was changed.', said)
        self.assertNotIn(backup_origin.IMMICH_STAYS, said)

    def test_the_terminal_says_that_a_restore_never_ends_the_stay_of_immichs_copies(self):
        reports = Path(self.config['data_mount']) / 'reports/jobs'
        reports.mkdir(parents=True)
        row = {'count': 1, 'bytes': 1_000_000_000, 'origins': [OLD]}
        (reports / 'database.json').write_text(json.dumps({'old_backups': {'immich': {'/hdd/x': row}}}))
        said = []
        with mock.patch('neko_common.read_settings', return_value=self.config):
            self.assertEqual(backup_origin.main([], out=said.append), 0)
        self.assertIn(backup_origin.IMMICH_STAYS, said)


if __name__ == '__main__':
    unittest.main()
