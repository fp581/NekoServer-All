#!/usr/bin/env python3
"""Configure/check the local music listener; passwords never enter command arguments."""

import argparse
import getpass
import os
from pathlib import Path
import sys

import music_client
import setup_progress
from translatable import filled, technical
from neko_common import (
    SETTINGS_HELP,
    read_settings,
    atomic_json,
    verify_storage,
    checked_settings,
    default_settings,
    media_services,
    music_library,
    without_stop,
)


# The listener's login, asked in the setup window's words.
LISTENER_ASKED = 'Listener username'
PASSWORD_ASKED = 'Listener password (this saves only a token made from it, not the password)'
# The music check's result, in words (main): signed in and working, action required, or failed.
RESULT_WORDS = {
    'pass': 'Music check: the listener login works, and the music library answers.',
    'needs_setup': 'Music check: action required.',
    'fail': 'Music check: failed.',
}


EMPTY_LIBRARY = 'The music library is empty. Copy your music into {folder}, and Navidrome finds it there.'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    parser.add_argument(
        '--configure',
        action='store_true',
        help='Ask for the login the music check signs in with and save it (without it: only check)',
    )
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error("Run it with sudo: only the administrator may change the music check's saved token.")
    try:
        config = read_settings(args.config)
        verify_storage(config)
    except RuntimeError as exc:  # a drive not connected, or the runtime not built yet
        print(filled('Music setup stopped: {reason}. Nothing was changed.', reason=without_stop(exc)), file=sys.stderr)
        return 2
    if 'navidrome' not in media_services(config):
        parser.error(
            'Navidrome is not part of this server. To add it, switch on Music on the first page of setup '
            '(sudo bash install.sh).'
        )
    if args.configure:
        if not sys.stdin.isatty():
            parser.error('Saving the listener login needs someone at a terminal on this server.')
        print(
            'Open http://127.0.0.1:4533 on the server. Create your administrator, then a separate non-admin listener account.'
        )
        with setup_progress.asked_as('text', LISTENER_ASKED):
            user = input(LISTENER_ASKED + ': ').strip()
        with setup_progress.asked_as('secret', PASSWORD_ASKED):
            password = getpass.getpass(PASSWORD_ASKED + ': ')
        value = music_client.credential(user, password)
        del password
        try:
            result = music_client.save(config, value)
        except RuntimeError as exc:
            # The check's own words say what to change (they hold no secret).
            print(filled("The listener login didn't work: {reason}. Nothing was saved.", reason=without_stop(exc)))
            return 2
        except (OSError, ValueError):
            print(
                "The listener login didn't work, and nothing was saved. Check the listener account in Navidrome, "
                'and that Navidrome is running.'
            )
            return 2
    else:
        result = music_client.check(config)
    atomic_json(Path(config['data_mount']) / 'reports/music-setup.json', result)
    print(RESULT_WORDS.get(result['status'], RESULT_WORDS['fail']))
    if result.get('reason'):
        print(result['reason'])
    if result.get('library_empty'):
        print(filled(EMPTY_LIBRARY, folder=technical(str(music_library(config)))))
    print('Phone: Amperfy (Subsonic/Navidrome). Desktop: Feishin or the built-in browser player.')
    print(
        'On a phone or another computer, use the music address that starts with https:// (port 8446 unless '
        'another program had it; the phone setup page lists it), not localhost.'
    )
    if result['status'] == 'pass':
        return 0
    return 1 if result['status'] == 'needs_setup' else 2


if __name__ == '__main__':
    raise SystemExit(main())
