"""A mistyped settings key ("media.servics", "typo_key") is named, with the key it was
probably meant to be, not taken silently while that setting stays at its default."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import installer

TEMPLATE = json.loads((ROOT / 'config.json').read_text())


class MistypedSettingsTests(unittest.TestCase):
    def check(self, settings):
        """installer --check with these settings: what it printed."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'my-config.json'
            path.write_text(json.dumps(settings))
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                code = installer.main(
                    ['--check', '--profile', 'foundation', '--config', str(path), '--state-dir', tmp + '/state']
                )
        self.assertEqual(code, 0)
        return printed.getvalue()

    def test_a_mistyped_key_is_named_with_the_one_meant(self):
        settings = json.loads(json.dumps(TEMPLATE))
        settings['media']['servics'] = ['jellyfin']
        settings['dashbord'] = {'port': 8090}
        settings['typo_key'] = 1
        said = self.check(settings)
        lines = said.splitlines()
        knows = 'in my-config.json is not a setting NekoServer knows, so it does nothing.'
        self.assertIn(f'Warning: "media.servics" {knows} Did you mean "media.services"? Check its spelling.', lines)
        self.assertIn(f'Warning: "dashbord" {knows} Did you mean "dashboard"? Check its spelling.', lines)
        self.assertIn(f'Warning: "typo_key" {knows} Check its spelling.', lines)

    def test_the_template_and_setups_own_notes_say_nothing(self):
        settings = json.loads(json.dumps(TEMPLATE))
        settings.update(
            {
                '_comment': 'mine',
                'retention_reviewed': True,
                'existing_media_asked': True,
                'locations': {'photos': 'ssd'},
                'replaced_drives': {'x': {'place': 'media'}},
            }
        )
        settings['tv']['wanted'] = True  # an answer setup saved (guided_setup.wanted)
        settings['storage']['usb'] = {'uuid': 'x'}  # drives are names of yours
        self.assertNotIn('Warning', self.check(settings))


class JobTimeTests(unittest.TestCase):
    def test_a_job_time_is_hours_and_minutes_of_a_day(self):
        import config_checks

        for good in ('00:00', '07:30', '23:59'):
            config_checks._time({'backup_time': good}, 'backup_time', '03:00')
        for bad in ('24:00', '7:30', '07:60', '07:30:00', '٠٧:٣٠', 730, None):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(RuntimeError, '"backup_time" under "photos" .* a time of day as HH:MM'),
            ):
                config_checks._time({'backup_time': bad}, 'backup_time', '03:00')


if __name__ == '__main__':
    unittest.main()
