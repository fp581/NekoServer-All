"""A settings file cut short (a full disk, a power cut while it was saved) is said in
plain words that name the file, by every command that reads it: never a Python
traceback, never a hang."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import neko_common

# Each command, with what it is asked to do. Run as if by root (os.geteuid faked), so the
# commands that need sudo get as far as reading the settings.
COMMANDS = (
    ('media-connect.py',),
    ('music-setup.py',),
    ('migrate.py', 'list'),
    ('onboard.py',),
    ('source-wizard.py', '--list'),
    ('upgrade.py', 'resume'),
    ('recover.py', 'check'),
)
AS_ROOT = 'import os, runpy, sys; os.geteuid = lambda: 0; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name="__main__")'


class CutSettingsTests(unittest.TestCase):
    def run_command(self, command, settings):
        script, *rest = command
        return subprocess.run(
            [sys.executable, '-c', AS_ROOT, str(ROOT / script), *rest, '--config', str(settings)],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_every_command_names_a_cut_off_settings_file(self):
        template = (ROOT / 'config.json').read_bytes().rstrip()
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / 'my-config.json'
            for cut in (0, 1, 300, len(template) - 1):
                settings.write_bytes(template[:cut])
                for command in COMMANDS:
                    with self.subTest(command=command[0], cut=cut):
                        done = self.run_command(command, settings)
                        said = done.stdout + done.stderr
                        self.assertNotIn('Traceback', said)
                        self.assertNotEqual(done.returncode, 0)
                        self.assertIn(str(settings), said)
                        self.assertIn('is not valid JSON', said)

    def test_a_setting_of_the_wrong_kind_is_named(self):
        """A setting of the wrong kind ("media": null, "data_mount": []) is named, never a
        traceback (AttributeError, TypeError) from media-connect.py, onboard.py or
        source-wizard.py."""
        template = json.loads((ROOT / 'config.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / 'my-config.json'
            for key, value in (('media', None), ('media', 'x'), ('data_mount', []), ('data_mount', 10**400)):
                settings.write_text(json.dumps({**template, key: value}))
                for command in (('media-connect.py',), ('onboard.py',), ('source-wizard.py', '--list')):
                    with self.subTest(key=key, value=value, command=command[0]):
                        done = self.run_command(command, settings)
                        said = done.stdout + done.stderr
                        self.assertNotIn('Traceback', said)
                        self.assertIn(f'{settings} is damaged: "{key}" should be', said)
            settings.write_text(json.dumps(template))
            self.assertEqual(neko_common.read_settings(settings), template)

    def test_settings_that_are_not_an_object_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Path(tmp) / 'my-config.json'
            for text in ('[]', 'null', '"x"', '1e400'):
                settings.write_text(text)
                with self.subTest(text=text), self.assertRaises(RuntimeError) as said:
                    neko_common.read_settings(settings)
                self.assertIn(str(settings), str(said.exception))
            settings.unlink()
            with self.assertRaises(RuntimeError) as said:
                neko_common.read_settings(settings)
            self.assertIn('is not there', str(said.exception))


if __name__ == '__main__':
    unittest.main()


class JsonObjectTests(unittest.TestCase):
    """neko_common.json_object, the reader of the files whose loss only means "nothing kept
    yet" (reports, records, notes): a missing, cut, odd or unreadable file is {}."""

    def test_a_damaged_or_odd_file_is_an_empty_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'record.json'
            self.assertEqual(neko_common.json_object(path), {})
            for text in (b'', b'{"cut": ', b'["a list"]', b'"text"', b'\xff\xfe not text'):
                path.write_bytes(text)
                self.assertEqual(neko_common.json_object(path), {}, text)
            path.write_text(json.dumps({'format': 'x', 'n': 1}))
            self.assertEqual(neko_common.json_object(str(path)), {'format': 'x', 'n': 1})
            self.assertEqual(neko_common.json_object(folder), {})  # a folder, not a file
            self.assertIsNone(neko_common.read_journal(path, 'y'))
            self.assertEqual(neko_common.read_journal(path, 'x'), {'format': 'x', 'n': 1})
