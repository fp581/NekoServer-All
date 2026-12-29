"""Odd drive paths in a hand-written settings file. Each path is checked where it is used,
and each odd one is still refused in plain words before anything runs."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import argparse
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import installer
import media_libraries
import native_runtime
import onboard

NUL = '/srv/nekoserver\x00x'


def load_connector():
    spec = importlib.util.spec_from_file_location('media_connect_odd_paths', ROOT / 'media-connect.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TwoSlashesTests(unittest.TestCase):
    def test_a_mounted_ssd_written_with_two_slashes_stops_setup_before_any_step(self):
        """ "//srv/nekoserver" is the mounted SSD under another name: the state is kept on it,
        and its first state write stops setup before any step runs. Keeping the state in the
        home folder instead would run the steps."""
        default = Path('/nonexistent/t4-default-state')
        args = argparse.Namespace(state_dir=str(default))
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', default),
            mock.patch.object(installer.os.path, 'ismount', lambda path: path == '/srv/nekoserver'),
        ):
            with self.assertRaises(RuntimeError) as caught:
                installer.state_folders(args, {'data_mount': '//srv/nekoserver'})
        self.assertEqual(str(caught.exception), 'Refusing symlink path: //srv/nekoserver/installer/state/state.json')

    def test_the_ssd_named_as_it_is_still_keeps_the_state(self):
        default = Path('/nonexistent/t4-default-state')
        args = argparse.Namespace(state_dir=str(default))
        with (
            mock.patch.object(installer, 'DEFAULT_STATE', default),
            mock.patch.object(installer.os.path, 'ismount', lambda path: path == '/srv/nekoserver'),
            mock.patch.object(installer.os.path, 'realpath', lambda path: os.path.abspath(path)),
        ):
            given, state_dir, on_the_ssd = installer.state_folders(args, {'data_mount': '/srv/nekoserver'})
        self.assertEqual((state_dir, on_the_ssd), (Path('/srv/nekoserver/installer/state'), True))


class SettingsCheckTests(unittest.TestCase):
    """The settings check refuses a drive folder written with two slashes at the start, so
    setup stops at once with what to write, not later on "Refusing symlink path"."""

    def test_two_slashes_at_the_start_are_refused_with_what_to_write(self):
        import json

        config = json.loads((ROOT / 'config.json').read_text())
        for key in ('data_mount', 'media_mount'):
            with self.subTest(key=key):
                with self.assertRaises(RuntimeError) as caught:
                    installer.validate_config({**config, key: '//srv/nekoserver-' + key})
                self.assertEqual(
                    str(caught.exception),
                    f'The drive folder //srv/nekoserver-{key} must have only one "/" at its start: write /srv/nekoserver-{key}.',
                )

    def test_one_slash_or_three_are_taken_as_before(self):
        import neko_common

        self.assertEqual(str(neko_common.mount_path('/srv/nekoserver')), '/srv/nekoserver')
        self.assertEqual(str(neko_common.mount_path('///srv/nekoserver')), '/srv/nekoserver')


class NulByteTests(unittest.TestCase):
    """A NUL byte names no folder: each check says so in its own words, instead of ending on
    "embedded null byte"."""

    def test_setup_keeps_the_state_in_the_folder_given(self):
        default = Path('/nonexistent/t4-default-state')
        args = argparse.Namespace(state_dir=str(default))
        with mock.patch.object(installer, 'DEFAULT_STATE', default):
            self.assertEqual(installer.state_folders(args, {'data_mount': NUL}), (default, default, False))

    def test_onboarding_says_the_two_drives_are_not_there(self):
        self.assertFalse(onboard.mount_ok(NUL))
        parser = onboard.arguments()
        a = parser.parse_args(['--config', 'settings.json'])
        with mock.patch('sys.stderr') as stderr, self.assertRaises(SystemExit) as caught:
            onboard.the_two_drives(parser, a, {'data_mount': NUL, 'media_mount': '/srv/media'})
        self.assertEqual(caught.exception.code, 2)
        said = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('Expected two distinct mounted data/media filesystems; refusing to proceed', said)

    def test_the_connector_says_the_ssd_is_not_mounted(self):
        connect = load_connector()
        parser = argparse.ArgumentParser(prog='media-connect.py')
        args = argparse.Namespace(data_root=None)
        with mock.patch('sys.stderr') as stderr, self.assertRaises(SystemExit) as caught:
            connect.mounted_ssd(parser, args, {'data_mount': NUL})
        self.assertEqual(caught.exception.code, 2)
        said = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('The apps drive must be open at --data-root', said)

    def test_no_release_folders_and_no_library_folder(self):
        self.assertEqual(native_runtime.release_folders(Path(NUL)), [])
        found, library_id, on_share = media_libraries.jellyfin_library(
            None, NUL, False, 'movies', 'Movies', 'movies', []
        )
        self.assertEqual(
            (found, library_id, on_share),
            (
                {
                    'check': 'jellyfin:movies',
                    'status': 'needs_setup',
                    'reason': 'The library folder on the media drive is missing. Check that the media drive is connected, then run setup again.',
                },
                None,
                False,
            ),
        )


if __name__ == '__main__':
    unittest.main()
