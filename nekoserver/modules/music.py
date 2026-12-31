"""Finish Navidrome listener setup (its desktop shortcut comes from modules/desktop.py)."""

from pathlib import Path
import sys

import existing_page
import music_client
import setup_progress
from translatable import filled, technical
from neko_common import VERSION, atomic_json, media_group, media_services, music_library

DEPENDENCIES = ['media', 'recovery', 'music_backup']
DESCRIPTION = 'Set up Navidrome to play your music, and check your listening account'


def options(config):
    opts = config.get('music', {})
    # create_desktop_shortcut: whether the desktop step adds a Music shortcut.
    if not isinstance(opts, dict) or type(opts.get('create_desktop_shortcut', True)) is not bool:
        raise RuntimeError(
            '"create_desktop_shortcut" under "music" in my-config.json must be true or false. Setup stops until it is fixed.'
        )
    return opts


PLAYS = 'Navidrome plays the music in {folder}. It only reads that folder. Your phone setup page has its address.'
PLAYS_WITH_LIDARR = (
    'Navidrome plays the music in {folder}. It only reads that folder, and Lidarr puts new music in it. Your phone setup '
    'page has its address.'
)


def run(ctx):
    options(ctx.config)
    if not media_group(ctx.config, 'music'):
        ctx.log('Music: switched off, so there is no music player to set up.')
        return
    if 'navidrome' not in media_services(ctx.config):
        # A server without the music player (taken out of media.services): nothing to do
        # here, and the rest of setup goes ahead. The music backup still keeps Lidarr's music.
        ctx.log(
            'Music: Navidrome is not among your apps ("services" under "media" in my-config.json), so there is no music player '
            'to set up.'
        )
        return
    if not ctx.apply:
        ctx.log('This run only looked: the music player was not changed.')
        return
    from neko_common import verify_storage

    verify_storage(ctx.config)
    result = music_client.check(ctx.config)
    if result['status'] != 'pass' and sys.stdin.isatty():
        release = Path(ctx.config['data_mount']) / 'installer/releases' / ('v' + VERSION)
        # Inside setup's own process: its two questions are asked in the setup window too.
        code = setup_progress.run_program(release / 'music-setup.py', ['--config', ctx.config_path, '--configure'])
        if code == 2:
            raise RuntimeError(
                'Setup could not make your listening account in Navidrome, so your music does not play with it yet. Its '
                'login stays saved. Run setup again to try once more.'
            )
        result = music_client.check(ctx.config)
    atomic_json(Path(ctx.config['data_mount']) / 'reports/music-setup.json', result)
    # Lidarr is named only while it is set up.
    words = PLAYS_WITH_LIDARR if 'lidarr' in media_services(ctx.config) else PLAYS
    ctx.log(filled(words, folder=technical(str(music_library(ctx.config)))))
    left = own_folder(ctx)
    if result['status'] != 'pass':
        return {
            'status': 'needs_setup',
            'reason': 'Your listening account in Navidrome is not ready yet. To finish it, run  sudo bash install.sh  in a '
            'terminal on the server.',
        }
    if left:
        return {'status': 'needs_setup', 'reason': left}


OWN_FOLDER = 'Your own music folder is not in Navidrome yet. {why}'


def own_folder(ctx):
    """Navidrome's library for the music folder the person already had, used where it is:
    made here, by the step that runs whenever Navidrome is set up. Returns why it is not
    there yet, or None. Made here, not with Jellyfin's libraries, so a server with Movies
    and shows switched off gets it too."""
    rows = existing_page.music_libraries(ctx.config, True)
    for row in rows:
        ctx.log('Music: your own music folder in Navidrome: ' + row['status'])
    missing = next((row for row in rows if row['status'] != 'pass'), None)
    return filled(OWN_FOLDER, why=missing.get('reason') or 'Navidrome did not take the folder.') if missing else None
