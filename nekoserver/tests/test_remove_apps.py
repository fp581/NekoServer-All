"""The Add apps page's Remove (remove_apps.py): it switches the app off as setup's first page
does and runs setup, keeps every file of the app, names the apps that need it before it
takes them along, says truthfully how it ended, and is carried on after a power cut."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import add_apps  # noqa: E402
import explanations  # noqa: E402
import finish_states  # noqa: E402
import gateway_tools  # noqa: E402
import neko_common  # noqa: E402
import remove_apps  # noqa: E402
import upgrade  # noqa: E402
from modules import app_backup, dashboard, media, nextcloud, photo_backup, photos  # noqa: E402
from neko_common import immich_wanted, media_group, media_services, nextcloud_enabled  # noqa: E402

FINISHED = '[2026-12-04T10:00:00+00:00] Finished: 2 of 2 steps done\n'
EVERY_MEDIA_APP = ['jellyfin', 'navidrome', 'sonarr', 'radarr', 'bazarr', 'lidarr', 'prowlarr', 'seerr', 'qbittorrent']


SERVER_PROFILE = add_apps.server_profile  # OnAServer stands in for it


def shipped():
    return json.loads((ROOT / 'config.json').read_text())


def quiet(_):
    """Setup's lines, which these tests do not read."""


def every_app(config):
    """The apps the settings have set up."""
    return set(media_services(config)) | {
        app for app, on in (('immich', immich_wanted(config)), ('nextcloud', nextcloud_enabled(config))) if on
    }


class WhatGoesTests(unittest.TestCase):
    def test_every_app_and_no_other_part_has_a_removal(self):
        apps = [item for item in add_apps.ITEMS if add_apps.item_apps(explanations.EXTRA_BY_ID[item])]
        self.assertEqual(sorted(remove_apps.ITEMS), sorted(apps))
        listed = {i['id']: i['removal'] for i in add_apps.catalogue(shipped())['items']}
        self.assertEqual(sorted(item for item, removal in listed.items() if removal), sorted(apps))

    def test_each_family_is_switched_off_alone_and_back_on(self):
        gone = {
            'media_photos': {'immich'},
            'media_movies': {'jellyfin', 'seerr', 'sonarr', 'radarr', 'bazarr'},
            'movies_downloads': {'seerr', 'sonarr', 'radarr', 'bazarr'},
            'media_music': {'navidrome', 'lidarr'},
            'music_downloads': {'lidarr'},
            'nextcloud': {'nextcloud'},
        }
        self.assertEqual(sorted(gone), sorted(remove_apps.ITEMS))
        for item, apps in gone.items():
            with self.subTest(item=item):
                config = shipped()
                before = every_app(config)
                self.assertEqual(set(remove_apps.leaving(config, item)), apps)
                remove_apps.switch_off(config, item)
                self.assertEqual(before - every_app(config), apps)
                self.assertFalse(add_apps.switched_on(config, explanations.EXTRA_BY_ID[item]))
                add_apps.switch_on(config, item, True)
                self.assertEqual(every_app(config), before)

    def test_the_last_kind_of_downloads_takes_the_shared_apps_and_the_vpn_along(self):
        config = shipped()
        config['media']['download_vpn'] = True
        self.assertEqual(remove_apps.removal(config, 'music_downloads')['stops'], [])
        remove_apps.switch_off(config, 'movies_downloads')
        last = remove_apps.removal(config, 'music_downloads')
        self.assertEqual(last['apps'], ['Lidarr', 'Prowlarr', 'qBittorrent'])
        self.assertEqual(last['stops'], ['Downloads through a VPN'])
        remove_apps.switch_off(config, 'music_downloads')
        # Its own switch stays: downloads added again never start without the VPN.
        self.assertIs(config['media']['download_vpn'], True)

    def test_the_page_is_told_what_needs_the_app_and_where_its_data_is(self):
        config = shipped()
        films = remove_apps.removal(config, 'media_movies')
        self.assertEqual(films['needed_by'], ['Seerr', 'Sonarr', 'Radarr', 'Bazarr'])
        self.assertEqual(films['folders'][0]['path'], '/srv/nekoserver/appdata/jellyfin')
        self.assertIn('/mnt/nekoserver-media/library/movies', [f['path'] for f in films['folders']])
        photos_kept = [f['path'] for f in remove_apps.removal(config, 'media_photos')['folders']]
        self.assertEqual(photos_kept, ['/srv/nekoserver/appdata/immich', '/srv/nekoserver/photos/immich-library'])
        finding = remove_apps.removal(config, 'movies_downloads')
        self.assertEqual(finding['name'], 'Finding and downloading films and shows')
        self.assertEqual(finding['needed_by'], [])
        # Without the switch inside its card nothing needs Jellyfin.
        remove_apps.switch_off(config, 'movies_downloads')
        self.assertEqual(remove_apps.removal(config, 'media_movies')['needed_by'], [])
        # Files put on another drive are said where they are.
        config['locations'] = {'photos': 'media'}
        self.assertIn(
            '/mnt/nekoserver-media/photos/immich-library',
            [f['path'] for f in remove_apps.removal(config, 'media_photos')['folders']],
        )

    def test_a_list_of_addresses_of_ones_own_follows_the_apps(self):
        """Setup stops at a "services" list under "gateway" that names an app that is gone."""
        config = shipped()
        config['gateway']['services'] = ['immich', 'jellyfin']
        remove_apps.switch_off(config, 'media_photos')
        self.assertEqual(config['gateway']['services'], ['jellyfin'])
        gateway_tools.selected(config)
        add_apps.switch_on(config, 'media_photos')
        self.assertEqual(config['gateway']['services'], ['jellyfin', 'immich'])
        # An app the person left off the list stays off it.
        self.assertNotIn('seerr', config['gateway']['services'])
        # The shipped list follows the apps by itself and stays as it is; so does one
        # that would be left empty.
        for services in (list(gateway_tools.DEFAULT_SERVICES), ['nextcloud']):
            config = shipped()
            config['gateway']['services'] = services
            remove_apps.switch_off(config, 'nextcloud')
            self.assertEqual(config['gateway']['services'], list(gateway_tools.DEFAULT_SERVICES))

    def test_no_backup_job_goes_on_asking_for_an_app_that_is_gone(self):
        config = shipped()
        for item in ('media_photos', 'media_movies', 'nextcloud'):
            remove_apps.switch_off(config, item)
        self.assertEqual(photo_backup.copies(config), (False, False))
        config['cards'] = {'enabled': True}
        cards = neko_common.cards_settings(config)
        self.assertEqual((cards['immich'], cards['nextcloud']), (False, False))
        with mock.patch.object(app_backup.native_runtime, 'storage_config', return_value={}):
            nightly = app_backup.guard_config(config)
        self.assertNotIn('jellyfin', nightly['media']['services'])
        self.assertFalse(nightly['nextcloud'])
        shown = dashboard.collector_settings(config, 1800)
        self.assertNotIn('sonarr', shown['media']['services'])
        self.assertFalse(shown['photos']['deploy_immich'] or shown['nextcloud']['enabled'])

    def test_the_nightly_backup_is_on_while_nextcloud_is_all_that_is_left(self):
        config = shipped()
        for item in ('media_photos', 'media_movies', 'media_music'):
            remove_apps.switch_off(config, item)
        self.assertEqual(every_app(config), {'nextcloud'})
        self.assertNotIn('app_backup', finish_states.switched_off(config))
        remove_apps.switch_off(config, 'nextcloud')
        self.assertIn('app_backup', finish_states.switched_off(config))


class InstanceTests(unittest.TestCase):
    def test_only_a_removal_of_an_app_is_read_as_one(self):
        self.assertEqual(remove_apps.parse('nextcloud:remove'), ('nextcloud', False))
        self.assertEqual(remove_apps.parse('media_movies:remove-together'), ('media_movies', True))
        for other in ('nextcloud', 'media_movies:downloads', 'tv:remove', 'dashboard:remove', 'x:remove', ''):
            self.assertIsNone(remove_apps.parse(other), other)

    def test_the_service_runs_the_job_its_instance_names(self):
        args = SimpleNamespace(action='run', instance='nextcloud:remove', config=Path('/c.json'))
        with mock.patch.object(remove_apps, 'remove') as remove, mock.patch.object(add_apps, 'add') as add:
            add_apps.job_of(args, None)()
            remove.assert_called_once_with('nextcloud', False, Path('/c.json'), None)
            args.instance = 'media_music:downloads'
            add_apps.job_of(args, None)()
            add.assert_called_once_with('media_music', True, Path('/c.json'), None)
            args.instance = 'tv:remove'
            with self.assertRaises(ValueError):
                add_apps.job_of(args, None)

    def test_the_resume_service_waits_for_its_journal_and_holds_up_no_start(self):
        unit = dashboard.remove_resume_unit('/srv/nekoserver')
        self.assertIn('ConditionPathExists=/srv/nekoserver/installer/adds/removing.json', unit)
        self.assertIn('Type=exec', unit)
        self.assertIn('/add_apps.py resume --config /srv/nekoserver/installer/releases/v', unit)
        self.assertIn('WantedBy=multi-user.target', unit)


class OnAServer(unittest.TestCase):
    """A server on a temporary drive, with setup, the locks and Docker stood in for."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data, self.media = self.root / 'ssd', self.root / 'hdd'
        self.data.mkdir()
        self.media.mkdir()
        self.settings = self.root / 'config.json'
        self.mine = self.root / 'my-config.json'
        for path in (self.settings, self.mine):
            path.write_text(
                json.dumps(
                    {**shipped(), 'data_mount': str(self.data), 'media_mount': str(self.media), 'mine': path.name}
                )
            )
        self.running = {}
        for patch in (
            mock.patch.object(upgrade, 'mounted_here', return_value=True),
            mock.patch.object(upgrade, 'owner', return_value='me'),
            mock.patch.object(add_apps, 'busy', return_value=None),
            mock.patch.object(add_apps, 'hold_operation', side_effect=lambda _: open(self.root / 'lock', 'a')),
            mock.patch.object(
                add_apps, 'server_profile', return_value=('full', ['media', 'photos', 'nextcloud', 'dashboard'])
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def config(self):
        return add_apps.read_settings(self.settings)

    def report(self):
        return json.loads((self.data / 'reports/jobs/add.json').read_text())

    def journal(self):
        return self.data / 'installer/adds/removing.json'

    def records(self, **steps):
        state = self.data / 'installer/state'
        state.mkdir(parents=True, exist_ok=True)
        (state / 'state.json').write_text(json.dumps(steps))

    def setup_leaving(self, said=FINISHED, **steps):
        def setup(project, settings, account, log_file, profile):
            self.records(**steps)
            Path(log_file).write_text(said)
            return 0

        return setup

    def remove(self, item, together=False, setup=None, **more):
        return remove_apps.remove(
            item,
            together,
            self.settings,
            self.mine,
            out=quiet,
            setup=setup or self.setup_leaving(media={'status': 'success'}),
            docker=lambda app: self.running.get(app, []),
            **more,
        )


class RemovalTests(OnAServer):
    def test_a_removal_switches_the_app_off_in_both_files_and_says_its_data_stays(self):
        seen = {}

        def setup(project, settings, account, log_file, profile):
            seen.update(settings=settings, journal=self.journal().exists(), running=self.report()['status'])
            return self.setup_leaving(nextcloud={'status': 'success'})(project, settings, account, log_file, profile)

        row = self.remove('nextcloud', setup=setup)
        self.assertEqual((row['status'], row['action']), ('pass', 'remove'))
        self.assertEqual(row['unit'], 'nekoserver-add@nextcloud:remove.service')
        self.assertIn('is removed. Its data is still on your server.', row['said'][0])
        self.assertIn('select Add', row['said'][1])
        self.assertEqual(seen, {'settings': self.mine, 'journal': True, 'running': 'running'})
        self.assertFalse(self.journal().exists())
        for path in (self.settings, self.mine):
            saved = json.loads(path.read_text())
            self.assertIs(saved['nextcloud']['enabled'], False)
            self.assertEqual(saved['mine'], path.name)

    def test_an_app_others_need_goes_with_them_only_when_the_person_says_so(self):
        setup = mock.Mock()
        row = self.remove('media_movies', setup=setup)
        self.assertEqual(row['status'], 'refused')
        self.assertIn('is needed by Seerr, Sonarr, Radarr and Bazarr. Nothing was changed.', row['said'][0])
        setup.assert_not_called()
        self.assertIn('jellyfin', media_services(self.config()))
        row = self.remove('media_movies', together=True)
        self.assertEqual(row['status'], 'pass')
        left = self.config()
        self.assertFalse(media_group(left, 'movies') or media_group(left, 'movies_downloads'))
        self.assertEqual(media_services(left), ['navidrome', 'lidarr', 'prowlarr', 'qbittorrent'])

    def test_a_removal_that_did_not_finish_says_what_is_left_and_how_to_go_on(self):
        self.running = {'immich': ['abc']}
        failed = {'status': 'failed', 'reason': 'Setup could not stop Immich'}
        row = self.remove('media_photos', setup=self.setup_leaving(photos=failed))
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['said'][0], 'Immich is not removed yet.')
        self.assertTrue(any('Setup could not stop Immich' in line for line in row['said']))
        self.assertIn(remove_apps.STAYS, row['said'])
        self.assertEqual(row['said'][-1], add_apps.RETRY_HERE)
        self.assertEqual(self.report()['failed_by'], {'photos': ['media_photos']})
        self.assertFalse(self.journal().exists())
        # Retry, with the settings switched off already, finishes it.
        self.running = {}
        self.assertEqual(self.remove('media_photos')['status'], 'pass')

    def test_a_server_with_a_smaller_profile_gets_no_new_steps(self):
        """Music plays with the media steps alone. A removal that ran the full profile set up
        the shared folders and the addresses too, and failed on the Tailscale ones."""
        ran = []

        def setup(project, settings, account, log_file, profile):
            ran.append(profile)
            return self.setup_leaving(media={'status': 'success'})(project, settings, account, log_file, profile)

        with (
            mock.patch.object(add_apps, 'server_profile', SERVER_PROFILE),
            mock.patch.object(upgrade, 'setup_profile', return_value='media'),
        ):
            row = self.remove('media_music', together=True, setup=setup)
        self.assertEqual((row['status'], ran), ('pass', ['media']))
        self.assertEqual(row['steps'], ['media', 'accounts', 'onboarding', 'app_backup'])

    def test_an_app_docker_still_has_is_never_said_to_be_removed(self):
        self.running = {'nextcloud': ['abc']}
        row = self.remove('nextcloud')
        self.assertEqual((row['status'], row['said'][0]), ('fail', 'Nextcloud is not removed yet.'))

        def no_answer(app):
            raise subprocess.TimeoutExpired('docker', 60)

        with mock.patch.object(remove_apps, 'containers', no_answer):
            row = remove_apps.remove(
                'nextcloud', False, self.settings, out=quiet, setup=self.setup_leaving(media={'status': 'success'})
            )
        self.assertEqual((row['status'], row['said'][0]), ('fail', remove_apps.NOT_KNOWN))

    def test_a_step_that_failed_before_is_not_the_removals_doing(self):
        old = {'status': 'failed', 'reason': 'no address'}
        self.records(dashboard=old)
        self.assertEqual(self.remove('nextcloud', setup=self.setup_leaving(dashboard=old))['status'], 'pass')
        new = {'status': 'failed', 'reason': 'the page did not start'}
        row = self.remove('nextcloud', setup=self.setup_leaving(dashboard=new))
        self.assertEqual(row['status'], 'fail')
        self.assertIn('is stopped, but a part of your server may still list it.', row['said'][0])

    def test_setup_that_never_got_to_its_steps_is_a_failed_removal(self):
        self.running = {'nextcloud': ['abc']}
        row = self.remove('nextcloud', setup=self.setup_leaving(said='No internet\n'))
        self.assertEqual(row['status'], 'fail')
        self.assertIn('Setup did not get to the steps. What setup said last: No internet', row['said'])

    def test_it_does_not_start_while_something_else_is_at_work(self):
        setup = mock.Mock()
        with mock.patch.object(add_apps, 'busy', return_value='A backup or an app update is running'):
            row = self.remove('nextcloud', setup=setup)
        self.assertEqual(row['status'], 'refused')
        self.assertIn('A backup or an app update is running. Nothing was changed.', row['said'][0])
        with mock.patch.object(add_apps, 'hold_operation', return_value=None):
            self.assertIn(add_apps.OPERATION_BUSY, self.remove('nextcloud', setup=setup)['said'][0])
        setup.assert_not_called()
        self.assertTrue(nextcloud_enabled(self.config()))

    def test_a_crash_is_reported_and_never_left_running(self):
        with mock.patch.object(add_apps, 'change_settings', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.remove('nextcloud')
        self.assertEqual(self.report()['status'], 'fail')
        self.assertIn('disk full', self.report()['said'][0])
        self.assertIn('Its data is still on your server', self.report()['said'][0])


class PowerCutTests(OnAServer):
    """A removal cut off is carried on at the next start, in the service it ran in."""

    unit = 'nekoserver-add@nextcloud:remove.service'

    def cut_off(self):
        """The power goes while setup runs: nothing after it is done."""

        class PowerCut(BaseException):
            pass

        def setup(project, settings, account, log_file, profile):
            Path(log_file).write_text('[2026-12-04T10:00:00+00:00] START nextcloud\n')
            self.records(nextcloud={'status': 'running'})
            raise PowerCut

        with mock.patch.object(remove_apps, 'forget_journal'), self.assertRaises(PowerCut):
            self.remove('nextcloud', setup=setup)

    def resume(self, **more):
        self.started = []
        return remove_apps.resume(
            self.settings, out=quiet, run=lambda argv, **_: self.started.append(argv), sleep=mock.Mock(), **more
        )

    def test_it_is_started_again_and_finished(self):
        self.cut_off()
        self.assertEqual(self.report()['status'], 'running')
        self.assertTrue(self.resume())
        self.assertEqual(self.started, [['systemctl', 'start', '--no-block', self.unit]])
        self.assertEqual(self.remove(*remove_apps.parse('nextcloud:remove'))['status'], 'pass')
        self.assertFalse(self.journal().exists())
        self.assertFalse(self.resume())
        self.assertEqual(self.started, [])

    def test_one_cut_off_before_anything_changed_is_carried_on_too(self):
        # Setup ran long ago; the add's log is an earlier add's.
        self.cut_off()
        began = self.report()['started_at']
        os.utime(add_apps.log_path(self.config()), (began - 9000,) * 2)
        os.utime(self.data / 'installer/state/state.json', (began - 5000,) * 2)
        self.assertTrue(self.resume())

    def test_a_setup_run_since_has_finished_it(self):
        self.cut_off()
        later = self.report()['started_at'] + 9000
        os.utime(self.data / 'installer/state/state.json', (later,) * 2)
        self.assertFalse(self.resume())
        self.assertFalse(self.journal().exists())

    def test_it_waits_for_the_jobs_of_the_start_and_not_for_ever(self):
        self.cut_off()
        with mock.patch.object(add_apps, 'busy', side_effect=['A backup is running', None]):
            self.assertTrue(self.resume())
        times = iter([0, remove_apps.RESUME_WAIT + 1])
        with mock.patch.object(add_apps, 'busy', return_value='A backup is running'):
            self.assertFalse(self.resume(clock=lambda: next(times)))
        self.assertTrue(self.journal().exists())  # the next start, or Retry, finishes it

        def finished_meanwhile(config):
            remove_apps.forget_journal(config)

        with mock.patch.object(add_apps, 'busy', side_effect=finished_meanwhile):
            self.assertFalse(self.resume())
        self.assertEqual(self.started, [])

    def test_a_journal_that_names_anything_else_starts_nothing(self):
        self.journal().parent.mkdir(parents=True)
        for unit in ('ssh.service', 'nekoserver-add@tv.service', 'nekoserver-add@../x:remove.service', 7, None):
            self.journal().write_text(json.dumps({'format': remove_apps.JOURNAL_FORMAT, 'unit': unit}))
            self.assertFalse(self.resume(), unit)
        self.journal().write_text('{"format":')
        self.assertFalse(self.resume())
        self.assertEqual(self.started, [])

    def test_an_add_afterwards_ends_the_removal(self):
        self.cut_off()
        add_apps.add(
            'nextcloud', None, self.settings, out=quiet, setup=self.setup_leaving(nextcloud={'status': 'success'})
        )
        self.assertFalse(self.journal().exists())


class DataKeptTests(OnAServer):
    """Setup's own steps, with Docker stood in for, take each app away and bring it back: every
    file under both drives is the same afterwards, and the app is started from it."""

    def setUp(self):
        super().setUp()
        self.docker = []

    def put(self, path, text='x'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def files(self):
        """The apps' and the person's files on both drives, with what is in them."""
        kept = [self.data / 'appdata', self.data / 'compose', self.data / 'photos', self.data / 'library', self.media]
        return {p: p.read_bytes() for top in kept for p in sorted(top.rglob('*')) if p.is_file()}

    def ctx(self):
        return mock.Mock(apply=True, log=quiet, config=self.config(), persist_config=quiet)

    def media_step(self, *_):
        patches = (
            mock.patch.object(media.os, 'geteuid', return_value=0),
            mock.patch.object(media, 'check_mount', side_effect=lambda p: '/dev/' + Path(p).name),
            mock.patch.object(media, 'verify_storage'),
            mock.patch.object(media.os, 'chown'),
            mock.patch.object(media, 'host_timezone', return_value='UTC'),
            mock.patch.object(media.shutil, 'which', return_value='/usr/bin/docker'),
            mock.patch.object(media, 'network_exists', return_value=True),
            mock.patch.object(media, 'run_cmd', side_effect=lambda argv, timeout=120: self.docker.append(argv) or ''),
            mock.patch.object(media, 'compose_up', side_effect=lambda base, *a, **k: self.docker.append([*base, 'up'])),
            mock.patch.object(media, 'subtitles_settled'),
            mock.patch.object(media.custom_indexers, 'install', return_value=[]),
            mock.patch.object(media.bazarr_setup, 'seed', return_value=False),
            mock.patch.object(media.bazarr_setup, 'drop_guard'),
            mock.patch.object(media.sys.stdin, 'isatty', return_value=False),
        )
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            media._run(self.ctx())

    def did(self, verb):
        """The apps Docker was told to `verb` since it was last asked."""
        apps = {argv[argv.index('-p') + 1].removeprefix('neko-') for argv in self.docker if argv[-1] == verb}
        self.docker.clear()
        return apps

    def through_setup(self, step):
        """Setup as the removal and the add run it, with this step of it for real."""

        def setup(project, settings, account, log_file, profile):
            step()
            self.records(media={'status': 'success'})
            Path(log_file).write_text(FINISHED)
            return 0

        return setup

    def test_the_media_apps_leave_and_come_back_with_every_file(self):
        self.media_step()
        self.assertEqual(self.did('up'), set(EVERY_MEDIA_APP))
        for app in EVERY_MEDIA_APP:
            self.put(self.data / 'appdata' / app / 'database.db', app)
        self.put(self.media / 'library/movies/Film (2020)/Film.mkv')
        self.put(self.data / 'library/music/song.flac')
        before = self.files()
        for item in ('media_movies', 'media_music', 'movies_downloads', 'music_downloads'):
            with self.subTest(item=item):
                gone = set(remove_apps.leaving(self.config(), item))
                row = self.remove(item, together=True, setup=self.through_setup(self.media_step))
                self.assertEqual(row['status'], 'pass')
                self.assertEqual(self.did('down'), gone)
                self.assertEqual(self.files(), before)
                add_apps.add(item, True, self.settings, self.mine, out=quiet, setup=self.through_setup(self.media_step))
                self.assertTrue(gone <= self.did('up'))
                self.assertEqual(self.files(), before)

    def test_no_command_a_removal_gives_docker_takes_volumes_away(self):
        self.media_step()
        self.docker.clear()
        self.remove('media_movies', together=True, setup=self.through_setup(self.media_step))
        self.assertTrue(self.docker)
        for argv in self.docker:
            self.assertFalse({'-v', '--volumes', '--rmi', 'rm'} & set(argv), argv)

    def test_immich_leaves_and_its_photos_database_and_settings_stay(self):
        folder = self.data / 'compose/immich'
        self.put(folder / 'compose.yaml', 'services: {}\n')
        self.put(folder / '.env', 'DB_PASSWORD=x\n')
        self.put(self.data / 'appdata/immich/postgres/PG_VERSION', '14')
        self.put(self.data / 'photos/immich-library/upload/a.jpg')
        before = self.files()

        def docker(argv, **_):
            self.docker.append(argv)
            return SimpleNamespace(returncode=0, stdout='', stderr='')

        def photos_step():
            photos.switch_off(self.ctx(), folder, run=docker, journal=self.root / 'none.json')

        row = self.remove('media_photos', setup=self.through_setup(photos_step))
        self.assertEqual(row['status'], 'pass')
        self.assertIn('down', self.docker[0])
        self.assertNotIn('-v', self.docker[0])
        self.assertEqual(self.files(), before)
        # Added again, setup finds it as an app that is set up, never as a new one.
        add_apps.switch_on(config := self.config(), 'media_photos')
        self.assertTrue(immich_wanted(config))
        self.assertTrue(neko_common.app_installed(config, 'immich'))

    def test_nextcloud_leaves_and_its_files_and_database_stay(self):
        folder = self.data / 'compose/nextcloud'
        self.put(folder / 'compose.yaml', '{}')
        self.put(folder / '.env', 'DB_PASSWORD=x\n')
        self.put(self.data / 'appdata/nextcloud/postgres/PG_VERSION', '16')
        self.put(self.media / 'cloud/files/me/files/letter.odt')
        before = self.files()

        def nextcloud_step():
            nextcloud.stop_installed(
                self.ctx(),
                self.docker.append,
                hold=lambda _: contextlib.nullcontext(),
                journal=self.root / 'none.json',
            )

        row = self.remove('nextcloud', setup=self.through_setup(nextcloud_step))
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(self.docker[0][-1], 'down')
        self.assertEqual(self.files(), before)
        add_apps.switch_on(config := self.config(), 'nextcloud')
        self.assertTrue(nextcloud_enabled(config))
        self.assertTrue(neko_common.app_installed(config, 'nextcloud'))


class RealRemoveTests(OnAServer):
    """lab/real_remove.py, which .github/workflows/real-apps.yml runs against real apps."""

    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location('lab_real_remove', ROOT / 'lab/real_remove.py')
        self.lab = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, 'path', list(sys.path)):
            spec.loader.exec_module(self.lab)

    def test_the_workflow_removes_apps_that_can_be_removed(self):
        workflow = (ROOT.parent / '.github/workflows/real-apps.yml').read_text()
        asked = re.findall(r'lab/real_remove\.py (\w+)', workflow)
        self.assertEqual(sorted(asked), ['media_music', 'media_photos'])
        self.assertTrue(set(asked) <= set(remove_apps.ITEMS))

    def test_it_sees_a_lost_file_and_not_what_an_app_writes_of_its_own(self):
        config = self.config()
        settings = self.data / 'appdata/navidrome'
        kept = [settings / 'navidrome.db', self.data / 'library/music/song.flac']
        for path in [*kept, settings / 'navidrome.db-wal', settings / 'cache/images/1']:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x')
        self.assertEqual(self.lab.files_of(config, 'media_music', ['navidrome']), {str(p) for p in kept})
        marks = self.lab.mark_files(config, 'media_music', ['navidrome'])
        self.assertTrue(all(mark.is_file() for mark in marks))

    def test_added_again_may_wait_for_tailscale_alone(self):
        """A runner has no Tailscale account, so its addresses wait for the sign-in."""
        done, blocked = {'status': 'success'}, {'status': 'blocked'}
        steps = ['media', 'gateway_tailnet']
        for status, media, tailnet, fine in (
            ('pass', done, done, True),
            ('needs_you', done, blocked, True),
            ('pass', done, blocked, False),
            ('needs_you', blocked, done, False),
            ('fail', done, blocked, False),
            ('fail', done, done, False),
        ):
            with self.subTest(status=status, media=media, tailnet=tailnet):
                row = {'status': status, 'steps': steps}
                self.assertIs(self.lab.added_again(row, {'media': media, 'gateway_tailnet': tailnet}), fine)

    def test_only_an_app_is_taken(self):
        with self.assertRaisesRegex(SystemExit, 'Give one of'):
            self.lab.main('tailscale')


if __name__ == '__main__':
    unittest.main()
