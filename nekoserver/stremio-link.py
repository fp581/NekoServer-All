#!/usr/bin/env python3
"""Show the link that adds your films and shows to Stremio, and add it to your account.

Setup makes the link and adds it to your Stremio account by itself (jellio_plugin.py).
This is for when that was left for later, or for a device of its own: it shows the link
with a QR code, then offers to add it to your Stremio account with a code you approve
in Stremio (any Stremio login works; your password never reaches NekoServer).

The link holds a sign-in token for your films and shows (and Seerr's key, for Stremio's
Request buttons): give it to no one, as you would a password.
"""

import argparse
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import guided_setup
import jellio_plugin
from neko_common import SETTINGS_HELP, checked_settings, default_settings, read_settings, verify_storage


def main(argv=None, output=print, qr=guided_setup.terminal_qr):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('Run it with sudo: the link is kept in a file only root may read')
    try:
        config = read_settings(args.config)
        verify_storage(config)
    except RuntimeError as exc:
        print(f'Stopped: {exc}. Nothing was changed.', file=sys.stderr)
        return 2
    link, state = jellio_plugin.made_link(config)
    if not link:
        print(
            'There is no Stremio link yet. It is made once Jellio is installed and the private (Tailscale) '
            'addresses are set up: run  sudo bash install.sh  and finish its steps first.',
            file=sys.stderr,
        )
        return 1
    output('The link for Stremio (keep it private, like a password):\n')
    output(link + '\n')
    output('To open it in Stremio on this device: ' + jellio_plugin.app_link(link) + '\n')
    picture = qr(jellio_plugin.app_link(link))
    if picture:
        output('Or scan this with a phone that has Stremio and Tailscale:\n')
        output(picture)
    if state.get('in_stremio') == link:
        output('It is in your Stremio account already, on every device signed in to it.')
        return 0
    if not sys.stdin.isatty():
        return 0
    ctx = SimpleNamespace(config=config, apply=True)
    # Asked again here even when it was left in setup: running this is asking for it.
    config_state = {k: v for k, v in state.items() if k != 'stremio_left'}
    jellio_plugin.save_state(config['data_mount'], config_state)
    jellio_plugin.give_link(ctx, output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
