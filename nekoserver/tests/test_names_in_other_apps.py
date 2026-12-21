"""The names NekoServer gives things inside other apps are identifiers, not prose: the next
setup run finds its own API key, download client, Seerr servers, Prowlarr tag and
libraries again by them. Reworded, a second one would be made beside the first (a new
API key each run, a second download client), and a library setup made would no longer be
known as its own. These tests pin their bytes; they are never reworded or translated."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bazarr_setup  # noqa: E402
import existing_media  # noqa: E402
import media_libraries  # noqa: E402
import seerr_providers  # noqa: E402


def media_connect():
    spec = importlib.util.spec_from_file_location('media_connect_names', ROOT / 'media-connect.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NamesInOtherAppsTests(unittest.TestCase):
    def test_the_names_kept_in_the_apps_keep_their_bytes(self):
        connect = media_connect()
        self.assertEqual(media_libraries.READINESS_APP, 'NekoServer readiness')
        self.assertEqual(connect.CLIENT, 'Neko-qBittorrent')
        self.assertEqual(connect.CLOUDFLARE_TAG, 'cloudflare')
        self.assertEqual(seerr_providers.OUR_NAME, 'NekoServer ')
        self.assertEqual(media_libraries.LIBRARIES, (('movies', 'Movies', 'movies'), ('tv', 'TV Shows', 'tvshows')))
        # Bazarr's language profile (found again by the id NekoServer records) and the
        # subtitle sources it switches on, by Bazarr's own ids.
        self.assertEqual(bazarr_setup.PROFILE_NAME, 'NekoServer')
        self.assertEqual(bazarr_setup.PROVIDERS, ('wizdom', 'embeddedsubtitles', 'subvault', 'yifysubtitles'))

    def test_the_library_names_of_your_folders_keep_their_bytes(self):
        names = {
            existing_media.library_name({'holds': kind, 'slot': slot, **more})
            for kind, slot, more in (
                ('movies', 'movies', {}),
                ('tv', 'tv-2', {}),
                ('music', 'music-new', {}),
                ('movies', 'movies-3', {'made': 'd4'}),
            )
        }
        self.assertEqual(
            names,
            {'Movies (your folder)', 'TV Shows (your folder 2)', 'Music (new, your folder)', 'Movies (Extra drive d4)'},
        )
        self.assertTrue(existing_media.made_on_a_drive('tv', 'TV Shows (Extra drive d12)'))


if __name__ == '__main__':
    unittest.main()
