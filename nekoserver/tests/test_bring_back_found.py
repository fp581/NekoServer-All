"""What setup finds in the backups for a server built again on a new apps drive
(bring_back.found): the newest night from before the change, and only for apps that have
nothing on this drive yet."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_secrets  # noqa: E402
import bring_back  # noqa: E402
from rebuilt_server import DAY, LAST_NIGHT, NEW, OLD, RebuiltServer  # noqa: E402

SHOWS = {'sonarr/config.xml': b'<x/>', 'sonarr/sonarr.db': b'shows'}
FILMS = {'radarr/radarr.db': b'films'}


class FoundTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = RebuiltServer(folder.name)
        held = self.server.in_place()
        held.__enter__()
        self.addCleanup(held.__exit__, None, None, None)

    def found(self):
        return bring_back.found(self.server.config)

    def test_a_server_with_no_backups_has_nothing_to_bring_back(self):
        self.assertFalse(self.found().anything)

    def test_the_newest_night_of_the_old_drive_is_taken(self):
        self.server.night(SHOWS, made=LAST_NIGHT - DAY)
        newest = self.server.night({**SHOWS, **FILMS})
        found = self.found()
        self.assertEqual((found.night.path, found.made), (newest, LAST_NIGHT))
        self.assertEqual(found.apps, ('sonarr', 'radarr'))
        self.assertEqual(found.not_in_night, ('jellyfin', 'bazarr'))  # Bazarr comes with Sonarr and Radarr

    def test_a_night_made_since_the_change_is_never_the_one(self):
        good = self.server.night(SHOWS)
        self.server.night(SHOWS, made=LAST_NIGHT + 2 * DAY, origin=NEW)
        self.server.drive_id()
        self.assertEqual(self.found().night.path, good)

    def test_a_working_server_is_offered_nothing(self):
        """Its own nights are of this drive, also for an app added today."""
        self.server.night({**SHOWS, **FILMS}, origin=NEW)
        self.server.drive_id(since=0.0)
        self.assertFalse(self.found().anything)

    def test_an_app_with_data_here_is_left_as_it_is(self):
        self.server.night({**SHOWS, **FILMS})
        kept = self.server.data / 'appdata/sonarr/sonarr.db'
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b'newer')
        self.assertEqual(self.found().apps, ('radarr',))

    def test_an_app_in_the_backup_that_was_not_chosen_now_is_named(self):
        self.server.night({**SHOWS, 'lidarr/lidarr.db': b'albums'})
        self.assertEqual(self.found().not_chosen, ('lidarr',))

    def test_the_usb_drive_is_looked_at_only_for_what_the_media_drive_lacks(self):
        copy = self.server.usb / 'app-settings' / f'snapshot-{LAST_NIGHT * 1_000_000}-7'
        copy.mkdir(parents=True)
        (copy / backup_secrets.APP_ARCHIVE).write_bytes(b'sealed')
        (copy / 'manifest.json').write_text(json.dumps({'origin': OLD}))
        self.assertIsNone(self.found().night)  # not connected
        self.server.plugged_in = True
        found = self.found()
        self.assertTrue(found.night.on_usb)
        self.assertEqual(found.night.path, copy.relative_to(self.server.usb))
        on_the_media_drive = self.server.night(SHOWS)
        self.assertEqual(self.found().night.path, on_the_media_drive)

    @unittest.skipUnless(shutil.which('openssl'), 'the openssl command is not installed')
    def test_the_newest_password_list_of_the_old_drive_comes_with_the_apps(self):
        self.server.night(SHOWS)
        self.server.password_list({'secrets/accounts/credentials.json': '{}'}, made=LAST_NIGHT - DAY)
        newest = self.server.password_list({'secrets/accounts/credentials.json': '{}'})
        self.server.password_list({'secrets/accounts/credentials.json': '{}'}, made=LAST_NIGHT + 2 * DAY, origin=NEW)
        self.server.drive_id()
        self.assertEqual(self.found().password_list.path, newest)

    def test_immich_comes_back_only_into_an_empty_database(self):
        copy = self.server.immich_copy()
        self.assertIsNone(self.found().immich)  # Immich is not one of the apps chosen
        self.server.with_photos()
        self.assertEqual((self.found().immich.path, self.found().immich.version), (copy, 'v3.4.3'))
        database = self.server.data / 'appdata/immich/postgres/PG_VERSION'
        database.parent.mkdir(parents=True)
        database.write_text('14')
        self.assertIsNone(self.found().immich)

    def test_a_usb_drive_that_cannot_be_read_is_said(self):
        run = bring_back.Run(Path('app-settings/snapshot-1-1'), 1.0, on_usb=True)
        with self.assertRaisesRegex(RuntimeError, 'USB backup drive'):
            bring_back.read_from(self.server.config, run, lambda folder: folder)
        self.server.plugged_in = True
        self.assertEqual(
            bring_back.read_from(self.server.config, run, lambda folder: folder), self.server.usb / run.path
        )


if __name__ == '__main__':
    unittest.main()
