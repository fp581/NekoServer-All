"""The end of setup on a rebuilt server (bring_back_summary.py): what came back and from when,
what did not and what to do about it; and when the old server's backups may go (settle)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import account_store  # noqa: E402
import backup_origin  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import bring_back_summary  # noqa: E402
import photo_restore  # noqa: E402
import snapshot_restore  # noqa: E402
import still_working  # noqa: E402
from neko_common import SHARED  # noqa: E402
from rebuilt_server import DAY, LAST_NIGHT, NEW, OLD, RebuiltServer  # noqa: E402
from roomy import roomy_drive  # noqa: E402

SHOWS = {'sonarr/sonarr.db': b'shows'}


class SummaryTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = RebuiltServer(folder.name)
        self.config = self.server.config
        self.addCleanup(steps.WORKED_ON.clear)

    def journal(self, parts, **facts):
        journal = steps.Journal(self.config)
        journal.begin(True, parts, made=LAST_NIGHT, **facts)
        for part, (state, *why) in parts.items():
            journal.set(part, state, *why)
        return journal

    def test_nothing_is_said_on_a_server_that_was_not_rebuilt(self):
        self.assertEqual(bring_back_summary.lines(self.config), [])
        self.assertEqual(bring_back_summary.for_page(self.config), [])

    def test_the_runtime_reads_the_journal_setup_writes(self):
        """A name that the Rust file no longer has fails too: nothing found is never a match."""
        rust = (ROOT / 'runtime/src/waiting_apps.rs').read_text().partition('#[cfg(test)]')[0]
        consts = dict(re.findall(r'^const (\w+): [^=]+ = (.+);$', rust, re.M))
        self.assertEqual(json.loads(consts['RECORD']), steps.FILE)
        self.assertEqual(json.loads(consts['FORMAT']), steps.FORMAT)
        self.assertEqual(set(json.loads(consts['TO_BRING_BACK'])), steps.UNFINISHED)
        self.assertIn(f'state == "{steps.BACK}"', rust)
        self.assertIn(f'!= "{steps.ASIDE}"', rust)
        facts = (
            steps.VPN_NEEDED,
            bring_back_summary.immich_restore.WAITED,
            bring_back_summary.nextcloud_anew.WAITED,
            bring_back_summary.nextcloud_anew.WITHOUT_FILES,
        )
        for name in (steps.SWITCHED_OFF, *facts):
            self.assertIn(f'"{name}"', rust)

    def test_what_came_back_is_said_with_its_date(self):
        self.journal({steps.LOGINS: [steps.BACK], steps.VPN: [steps.BACK], 'sonarr': [steps.BACK]})
        self.assertEqual(
            bring_back_summary.lines(self.config),
            [
                f'Brought back from {bring_back.shown(LAST_NIGHT)}: your app logins, the download VPN and Sonarr.',
            ],
        )

    def test_it_is_said_once_and_a_later_run_says_only_what_still_waits(self):
        """Also while an app that was not chosen keeps the old backups."""
        parts = {steps.LOGINS: [steps.BACK], 'sonarr': [steps.BACK], 'radarr': [steps.WITHOUT, 'it is damaged']}
        self.journal(parts, not_chosen=['lidarr'], done=True)
        self.assertEqual(len(bring_back_summary.lines(self.config)), 4)
        steps.WORKED_ON.clear()  # another run
        self.settled()
        self.assertEqual(bring_back_summary.lines(self.config), [])
        self.journal({**parts, steps.NEXTCLOUD: [steps.WAITING]})
        steps.WORKED_ON.clear()
        self.assertEqual(
            [row for row, _ in bring_back_summary.said(self.config)[1]], ['Nextcloud: Its own step says why.']
        )

    def test_what_did_not_come_back_is_said_with_its_reason_and_one_next_step(self):
        self.journal(
            {
                steps.LOGINS: [steps.BACK],
                'sonarr': [steps.BACK],
                'radarr': [steps.WITHOUT, 'its copy is damaged'],
                'jellyfin': [steps.HAS_DATA],
                'bazarr': [steps.NOT_HELD],
                steps.NEXTCLOUD: [steps.WAITING],
            },
            not_chosen=['lidarr'],
        )
        rows = dict(bring_back_summary.said(self.config)[1])
        self.assertEqual(
            rows['Radarr: It was not brought back, because its copy is damaged.'], bring_back_summary.BY_HAND
        )
        self.assertEqual(rows[f'Jellyfin: {bring_back_summary.APP_HAS_DATA}'], bring_back_summary.ASKS_NEXT)
        self.assertEqual(rows[f'Bazarr: {bring_back_summary.NEW_APP}'], '')
        self.assertEqual(rows['Nextcloud: Its own step says why.'], bring_back_summary.RUN_AGAIN)
        self.assertEqual(rows[f'Lidarr: {bring_back_summary.APP_NOT_CHOSEN}'], bring_back_summary.ADD_IT_FIRST)
        back, missing = bring_back_summary.for_page(self.config)
        self.assertEqual((back['title'], len(missing['items'])), ('Your apps from before', len(rows)))

    def test_photos_no_backup_had_are_counted_with_the_list_of_their_names(self):
        self.journal({steps.LOGINS: [steps.BACK], steps.PHOTOS: [steps.BACK], steps.IMMICH: [steps.BACK]})
        listed = self.server.data / photo_restore.LIST_FILE
        listed.parent.mkdir(parents=True)
        listed.write_text('upload/a.jpg\nupload/b.jpg\n')
        back, missing = bring_back_summary.said(self.config)
        self.assertIn('your photos and videos and Immich', back)
        self.assertTrue(missing[0][0].startswith('2 photos or videos could not be brought back'), missing)
        self.assertIn(str(listed), missing[0][0])

    def test_immich_without_its_photos_says_how_to_go_on(self):
        self.server.with_photos()
        self.journal({steps.LOGINS: [steps.BACK], steps.IMMICH: [steps.WAITING]})
        self.assertIn('Immich waits for its photos', ' '.join(bring_back_summary.lines(self.config)))

    def test_a_missing_download_vpn_is_said_only_where_it_may_have_been_used(self):
        self.journal({steps.LOGINS: [steps.BACK], steps.VPN: [steps.NOT_HELD]})
        self.assertEqual(bring_back_summary.said(self.config)[1], [])
        with mock.patch.object(bring_back_summary.download_vpn, 'wanted', return_value=True):
            self.assertIn('The download VPN', bring_back_summary.said(self.config)[1][0][0])

    def test_apps_started_before_the_backups_came_are_named_with_what_to_do(self):
        """The Family Nest answered only after setup had started the apps empty (#196)."""
        for app in ('sonarr', 'jellyfin'):
            (self.server.data / 'appdata' / app).mkdir(parents=True)
            (self.server.data / 'appdata' / app / 'app.db').write_text('new')
        self.server.night(SHOWS)
        self.server.drive_id()
        rows = bring_back_summary.said(self.config)[1]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][0].startswith('Sonarr already has data on this server'), rows)
        self.assertIn('sudo bash install.sh', rows[0][1])
        self.assertEqual(self.server.settings('sonarr'), {'app.db': b'new'})

    def settled(self, state='verified'):
        login = {'username': 'm', 'password': 'p', 'state': state, 'allow_create': False}
        with (
            self.server.in_place(),
            mock.patch.object(account_store, 'enabled', return_value=True),
            mock.patch.object(account_store, 'selected', return_value=['sonarr']),
            mock.patch.object(account_store, 'load', return_value={'apps': {'sonarr': login}}),
        ):
            bring_back.settle(self.config)
        folder = self.server.data / SHARED['old_backups']['folder']
        return {path.stem: json.loads(path.read_text())['released'] for path in folder.glob('*.json')}

    def test_the_old_backups_may_go_only_once_everything_is_back_and_works(self):
        self.server.plugged_in = True
        source = {'folder': str(self.server.night(SHOWS)), 'made': LAST_NIGHT, 'on_usb': False, 'origin': OLD}
        journal = self.journal({'sonarr': [steps.PLACING]}, night=source, password_list=source)
        self.server.drive_id(NEW, since=float(LAST_NIGHT + DAY))
        self.assertEqual(self.settled(), {})  # the step is not done
        journal.note(done=True)
        journal.set('sonarr', steps.WITHOUT, 'damaged')
        self.assertEqual(self.settled(), {})  # an app is not back
        journal.set('sonarr', steps.BACK)
        self.assertEqual(self.settled('needs_setup'), {})  # its login does not work
        self.assertEqual(self.settled(), {'apps': [OLD], 'passwords': [OLD]})

    def everything_back(self):
        """The step done and its one app back, with the nights there are on the drives."""
        self.server.plugged_in = True
        night = self.server.night(SHOWS)
        source = {'folder': str(night), 'name': night.name, 'made': LAST_NIGHT, 'on_usb': False, 'origin': OLD}
        self.journal({'sonarr': [steps.BACK], 'bazarr': [steps.NOT_HELD]}, night=source, password_list=None, done=True)
        self.server.drive_id(NEW, since=float(LAST_NIGHT + DAY))

    def test_an_older_night_with_an_app_that_is_not_back_keeps_them_all(self):
        """The newest night did not hold Bazarr, and one before it does."""
        self.everything_back()
        older = self.server.night({**SHOWS, 'bazarr/bazarr.db': b'subtitles'}, made=LAST_NIGHT - DAY)
        self.assertEqual(self.settled(), {})
        shutil.rmtree(older)
        self.assertEqual(self.settled(), {'apps': [OLD]})

    def test_a_night_on_the_usb_drive_nobody_opened_keeps_them_too(self):
        self.everything_back()
        copy = self.server.usb / 'app-settings' / f'snapshot-{(LAST_NIGHT - DAY) * 1_000_000}-7'
        copy.mkdir(parents=True)
        (copy / 'settings.tar.enc').write_bytes(b'sealed')
        (copy / 'manifest.json').write_text(json.dumps({'origin': OLD}))
        self.server.plugged_in = True
        self.assertEqual(self.settled(), {})
        self.assertFalse(steps.Journal(self.config).fact(steps.SETTLED))

    def test_lost_files_come_with_the_way_to_get_them_from_another_backup(self):
        guide = (ROOT / 'RECOVERY.md').read_text()
        section = 'Get the missing files from another backup'
        self.assertIn(f'### {section}\n', guide)
        self.journal({steps.PHOTOS: [steps.BACK], steps.IMMICH: [steps.BACK], steps.NEXTCLOUD: [steps.BACK]})
        for module in (bring_back_summary.photo_restore, bring_back_summary.nextcloud_anew):
            bring_back_summary.files_restore.write_names(self.server.data / module.LIST_FILE, ['a.jpg'])
            self.assertIn(module.LIST_FILE, guide)
        told = [todo for why, todo in bring_back_summary.said(self.config)[1] if 'could not be brought back' in why]
        self.assertEqual([section in todo for todo in told], [True, True])

    def test_files_nobody_could_read_keep_the_old_backups(self):
        self.everything_back()
        journal = steps.Journal(self.config)
        journal.note(**{steps.LOSSES: [steps.IMMICH]})
        self.assertEqual(self.settled(), {})
        journal.note(**{steps.LOSSES: []})
        self.assertEqual(self.settled(), {'apps': [OLD]})

    def test_a_usb_drive_that_is_not_connected_keeps_them_until_it_was_looked_at(self):
        self.everything_back()
        self.server.plugged_in = False
        self.assertEqual(self.settled(), {})
        self.server.plugged_in = True
        self.assertEqual(self.settled(), {'apps': [OLD]})

    def test_a_server_without_a_usb_drive_does_not_wait_for_one(self):
        self.everything_back()
        self.server.plugged_in = False
        self.config['photos']['external_backup_uuid'] = ''
        self.assertEqual(self.settled(), {'apps': [OLD]})

    def test_nothing_is_let_go_before_this_drive_has_its_own_id(self):
        source = {'folder': str(self.server.night(SHOWS)), 'made': LAST_NIGHT, 'on_usb': False, 'origin': OLD}
        self.journal({'sonarr': [steps.BACK]}, night=source, password_list=None, done=True)
        self.assertEqual(self.settled(), {})
        self.assertFalse(steps.Journal(self.config).fact(steps.SETTLED))
        self.assertEqual(backup_origin.from_before(self.config, 'apps', [], None), set())


class ProgressTests(unittest.TestCase):
    def test_a_long_job_says_it_is_still_at_work(self):
        said = []
        with still_working.said_while(said.append, lambda: 'still', every=0.01):
            time.sleep(0.2)
        self.assertGreater(len(said), 2)
        count = len(said)
        time.sleep(0.05)
        self.assertEqual(len(said), count)

    def test_a_restore_counts_its_bytes_up_to_the_end(self):
        with tempfile.TemporaryDirectory() as folder:
            roomy_drive(self)
            server = RebuiltServer(folder)
            night = server.night({'sonarr/a.db': b'x' * 30, 'sonarr/b.db': b'x' * 70, 'radarr/r.db': b'x' * 999})
            told = []
            snapshot_restore.restore(
                snapshot_restore.APPS,
                night,
                server.root / 'new',
                within='appdata/sonarr',
                progress=lambda done, total: told.append((done, total)),
            )
        self.assertEqual({total for _, total in told}, {200})
        self.assertEqual([done for done, _ in told], sorted(done for done, _ in told))
        self.assertEqual((told[-1][0], 100 in dict(told)), (200, True))
        progress = still_working.Progress()
        self.assertEqual(progress.percent, 0)
        progress(50, 200)
        self.assertEqual(progress.percent, 25)


if __name__ == '__main__':
    unittest.main()
