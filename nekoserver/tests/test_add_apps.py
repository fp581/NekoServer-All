"""The dashboard's Add apps page (add_apps.py): its list is setup's first page in the same
words, each Add switches on the key the first page saves and runs setup's own steps with
the profile the server is set up with, and nothing the add runs waits for a keyboard."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_store  # noqa: E402
import add_apps  # noqa: E402
import download_vpn  # noqa: E402
import explanations  # noqa: E402
import guided_setup  # noqa: E402
import installer  # noqa: E402
import upgrade  # noqa: E402
from modules import account_credentials, dashboard, heartbeat, notifications, tv  # noqa: E402
from neko_common import SHARED, media_group, media_services  # noqa: E402
from test_dashboard_page import page  # noqa: E402


def shipped():
    return json.loads((ROOT / 'config.json').read_text())


def no_terminal():
    return mock.patch.object(sys, 'stdin', mock.Mock(isatty=mock.Mock(return_value=False)))


class CatalogueTests(unittest.TestCase):
    def test_the_list_is_setups_first_page_in_its_own_words(self):
        listed = add_apps.catalogue(shipped())['items']
        self.assertEqual([i['id'] for i in listed], [e['id'] for e in explanations.shown()])
        for item in listed:
            extra = explanations.EXTRA_BY_ID[item['id']]
            self.assertEqual(item['title'], extra['title'])
            self.assertEqual(item['explanation'], extra['explanation'])
            self.assertEqual(item['requires'], extra['requires'])
            self.assertIn(item['way'], ('add', 'terminal', 'card'))
        # Every part says what it needs; the ones added here are the ones the control
        # service may start a unit for, and nothing else.
        self.assertTrue(all(e.get('requires') for e in explanations.EXTRAS))
        added = [e['id'] for e in explanations.EXTRAS if e.get('dashboard') == 'add']
        self.assertEqual(sorted(added), sorted(SHARED['add_apps']['items']))
        self.assertTrue(set(SHARED['add_apps']['choices']) <= set(added))

    def test_each_part_knows_its_apps_its_tick_and_what_it_needs_first(self):
        config = shipped()
        config['media_apps'] = {'movies': False, 'music': True, 'music_downloads': False, 'photos': True}
        listed = {
            i['id']: i for i in add_apps.catalogue(config, {'tv': add_apps.NotHere('No desktop on this PC')})['items']
        }
        self.assertEqual(listed['media_movies']['apps'], ['jellyfin'])
        self.assertEqual(listed['movies_downloads']['apps'], ['seerr', 'sonarr', 'radarr', 'bazarr'])
        self.assertEqual(listed['music_downloads']['apps'], ['lidarr'])
        self.assertEqual(listed['nextcloud']['apps'], ['nextcloud'])
        self.assertEqual(listed['tv']['apps'], [])
        self.assertFalse(listed['media_movies']['on'])
        self.assertTrue(listed['media_music']['on'])
        self.assertFalse(listed['music_downloads']['on'])
        self.assertEqual(listed['media_movies']['choice']['label'], 'Also find and download new ones')
        # A part on already starts from its saved tick (a Try again keeps downloads off);
        # one not on yet from the first page's default.
        self.assertFalse(listed['media_music']['choice']['default'])
        self.assertTrue(listed['media_movies']['choice']['default'])
        for big_picture in (True, False):
            config['tv'] = {'wanted': True, 'big_picture': big_picture}
            tv_tick = {i['id']: i for i in add_apps.catalogue(config)['items']}['tv']['choice']
            self.assertEqual(tv_tick['default'], big_picture)
        self.assertIn('Big Picture', listed['tv']['choice']['label'])
        self.assertIsNone(listed['nextcloud']['choice'])
        self.assertEqual(listed['tv']['not_here'], 'No desktop on this PC')
        self.assertEqual(listed['movies_downloads']['under'], 'media_movies')
        # Finding films waits for Films and shows; the VPN for finding anything.
        self.assertTrue(listed['movies_downloads']['needs'])
        self.assertTrue(listed['download_vpn']['needs'])
        self.assertEqual(listed['download_vpn']['way'], 'card')
        self.assertEqual(listed['notifications']['way'], 'terminal')
        self.assertTrue(listed['media_music']['guide'].endswith('/MUSIC.md'))
        self.assertIn('run setup again', add_apps.catalogue(config)['remove'])

    def test_the_dashboard_gets_the_list_with_why_a_part_cant_be_here(self):
        settings = dashboard.collector_settings(shipped(), 1800, 60, {'tv': add_apps.NotHere('No desktop', ('steam',))})
        listed = {i['id']: i for i in settings['add_apps']['items']}
        self.assertEqual(listed['tv']['not_here'], 'No desktop')
        self.assertEqual(listed['tv']['missing_packages'], ['steam'])
        self.assertIsNone(dashboard.collector_settings(shipped(), 1800)['add_apps']['items'][0]['not_here'])
        self.assertEqual(add_apps.not_here_reasons({}, lambda: add_apps.CAN_BE_HERE), {})
        no_desktop = add_apps.NotHere('No desktop')
        self.assertEqual(add_apps.not_here_reasons({}, lambda: no_desktop), {'tv': no_desktop})

    def test_steam_on_your_tv_is_not_offered_on_arch_before_its_packages_are_there(self):
        """An add never updates the system, and Arch installs new packages only with a full
        update: when any package the TV step installs is missing, the page sends the person
        to install.sh instead."""
        import host

        def arch(have, unoffered=()):
            return SimpleNamespace(
                name='arch',
                release={},
                installed=lambda p: p in have,
                available=lambda p: p not in unoffered,
                names=lambda p: [p],
            )

        everything = {'steam', 'steam-devices', 'vulkan-intel', 'lib32-vulkan-intel', 'bluez', 'bluez-utils'}
        with (
            mock.patch('modules.tv.has_desktop', return_value=True),
            mock.patch('modules.tv.desktop_user', return_value=('me', '/home/me')),
            mock.patch('modules.tv.graphics', return_value={'intel', 'nvidia'}),
            mock.patch('modules.tv.browser', return_value='/usr/bin/firefox'),
            mock.patch('modules.tv.flatpak_steam', return_value=None),
        ):
            with mock.patch.object(host, 'current', return_value=arch(everything)):
                self.assertIsNone(add_apps.tv_not_here({}).why)
            # Steam is there, but the Vulkan driver for the second graphics chip is not.
            with mock.patch.object(host, 'current', return_value=arch(everything - {'vulkan-intel'})):
                absent = add_apps.tv_not_here({})
                # The dashboard looks for these again: once they are installed, it offers Add.
                self.assertEqual(absent.packages, ('vulkan-intel',))
                reason = absent.why
                self.assertIn('vulkan-intel', reason)
                # The full update may bring a new kernel, and setup then waits for a restart.
                self.assertIn('asks you to restart the server', reason)
                self.assertIn('switch Steam on your TV on', reason)
            with mock.patch.object(host, 'current', return_value=arch(everything - {'bluez-utils'})):
                self.assertIn('bluez-utils', add_apps.tv_not_here({}).why)
                # Without Bluetooth the step does not install it.
                self.assertIsNone(add_apps.tv_not_here({'tv': {'bluetooth': False}}).why)
            # Without multilib pacman offers no Steam: the page says what to switch on, never Add.
            with mock.patch.object(
                host, 'current', return_value=arch(everything - {'steam'}, unoffered={'steam', 'lib32-vulkan-intel'})
            ):
                reason = add_apps.tv_not_here({}).why
                self.assertIn('To get steam: Switch on the multilib repository', reason)
                self.assertIn('sudo bash install.sh', reason)
            # Steam from Flathub is Steam: the TV step uses it.
            with (
                mock.patch.object(
                    host,
                    'current',
                    return_value=arch(everything - {'steam', 'steam-devices'}, unoffered={'steam', 'steam-devices'}),
                ),
                mock.patch('modules.tv.flatpak_steam', return_value='flatpak run com.valvesoftware.Steam'),
            ):
                self.assertIsNone(add_apps.tv_not_here({}).why)

    def test_steam_on_your_tv_never_asks_the_repositories_off_arch(self):
        """Off Arch an add installs what the TV step needs, and that step says what to switch
        on when the repositories lack Steam. Asking them here refreshed the package lists on
        every setup run, and an offline Fedora was told to enable RPM Fusion."""
        import host

        def asked(package):
            raise AssertionError(f'the repositories were asked for {package}')

        with (
            mock.patch('modules.tv.has_desktop', return_value=True),
            mock.patch('modules.tv.graphics', return_value={'intel'}),
            mock.patch('modules.tv.browser', return_value='/usr/bin/firefox'),
        ):
            for name in ('fedora', 'debian', 'opensuse'):
                family = SimpleNamespace(name=name, release={}, installed=lambda p: False, available=asked)
                with mock.patch.object(host, 'current', return_value=family):
                    self.assertIsNone(add_apps.tv_not_here({}).why, name)

    def test_an_add_refused_for_the_shared_lock_names_every_job_that_holds_it(self):
        """The download VPN switch, the TMDB key and the download sources hold the backups'
        lock too, and the Backups page never shows them: the refusal names them."""
        import fcntl

        import storage_jobs

        with tempfile.TemporaryDirectory() as tmp:
            config = {'data_mount': tmp}
            shared = Path(tmp) / 'installer/recovery.lock'
            shared.parent.mkdir()
            with (
                open(shared, 'a') as held,
                mock.patch.object(add_apps, 'SETUP_LOCK', Path(tmp) / 'setup.lock'),
                mock.patch.object(upgrade, 'MAINTENANCE_JOURNAL', Path(tmp) / 'none.json'),
                mock.patch.object(upgrade, 'MIGRATE_JOURNAL', Path(tmp) / 'none.json'),
                mock.patch.object(storage_jobs, 'STATE', Path(tmp)),
                mock.patch.object(upgrade, 'mount_path', side_effect=Path),
            ):
                fcntl.flock(held, fcntl.LOCK_EX)
                self.assertIn('the download VPN, the TMDB key or the download sources', add_apps.busy(config))

    def test_steam_on_your_tv_says_no_desktop_before_asking_for_steam_on_arch(self):
        """A server without a desktop is told so: installing Steam there would gain nothing."""
        import host
        from modules import tv

        with (
            mock.patch.object(host, 'current', return_value=SimpleNamespace(name='arch', release={})),
            mock.patch('modules.tv.has_desktop', return_value=False),
            mock.patch('modules.tv.desktop_user', side_effect=RuntimeError('no desktop account')),
        ):
            self.assertEqual(add_apps.tv_not_here({}), add_apps.NotHere(tv.NO_DESKTOP))

    def test_the_add_unit_runs_this_releases_add_with_both_settings_files(self):
        unit = dashboard.add_unit('/srv/nekoserver', '/home/me/NekoServer-All/nekoserver/my-config.json')
        self.assertIn('Type=oneshot', unit)
        self.assertIn('TimeoutStartSec=infinity', unit)
        self.assertIn('/add_apps.py run %i --config /srv/nekoserver/installer/releases/v', unit)
        self.assertIn('--also "/home/me/NekoServer-All/nekoserver/my-config.json"', unit)
        # Run from the kept settings themselves, or a name that is no word of a unit: no --also.
        self.assertNotIn('--also', dashboard.add_unit('/srv/nekoserver', None))
        self.assertNotIn('--also', dashboard.add_unit('/srv/nekoserver', '/a/"b".json'))
        units = dashboard.control_units(Path('/usr/local/lib/x'), False, data='/srv/nekoserver', proxyd='/p')
        self.assertIn('nekoserver-add@.service', units)

    def test_the_settings_word_the_dashboards_units_share(self):
        """The add, Media folders and Drives units name the file setup was run from the same
        way (dashboard.settings_word): one quoted word, or nothing."""
        bundle = Path('/srv/n/installer/releases/v1')
        word = dashboard.settings_word
        self.assertEqual(word(bundle, '/home/me/100%/my.json'), ' --also "/home/me/100%%/my.json"')
        self.assertEqual(word(bundle, Path('/a.json'), dashboard.CONFIG_FLAG), dashboard.CONFIG_FLAG + '"/a.json"')
        for nothing in (None, '', 7, bundle / 'config.json', '/a\\b.json', '/a"b.json', '/a\nb.json'):
            self.assertEqual(word(bundle, nothing), '', nothing)

    def test_a_setup_run_from_an_upgrade_download_keeps_your_own_settings_file(self):
        """An upgrade's setup runs from its download, which goes once it has passed: the add
        service keeps naming the file setup was run from before."""
        with tempfile.TemporaryDirectory() as tmp:
            installed = Path(tmp) / dashboard.ADD_UNIT
            installed.write_text(dashboard.add_unit('/srv/nekoserver', '/home/me/100%/my-config.json'))
            download = '/srv/nekoserver/installer/upgrades/v9.9.9/nekoserver/my-config.json'
            self.assertEqual(dashboard.setup_file('/srv/nekoserver', download, tmp), '/home/me/100%/my-config.json')
            mine = '/home/me/NekoServer-All/nekoserver/my-config.json'
            self.assertEqual(dashboard.setup_file('/srv/nekoserver', mine, tmp), mine)
            installed.unlink()
            self.assertIsNone(dashboard.setup_file('/srv/nekoserver', download, tmp))
            # An upgrade from 1.x: only the Media folders service names the file, and one
            # that names an earlier upgrade's download names none of the person's own.
            media = Path(tmp) / dashboard.MEDIA_FOLDERS
            media.write_text(dashboard.media_folders_unit('/srv/nekoserver', download))
            self.assertIsNone(dashboard.setup_file('/srv/nekoserver', download, tmp))
            media.write_text(dashboard.media_folders_unit('/srv/nekoserver', mine))
            self.assertEqual(dashboard.setup_file('/srv/nekoserver', download, tmp), mine)


class SwitchTests(unittest.TestCase):
    def test_each_item_is_switched_on_where_the_first_page_saves_it(self):
        for item in add_apps.ITEMS:
            config = shipped()
            for extra in explanations.EXTRAS:
                explanations.set_extra(config, extra, False)
            add_apps.switch_on(config, item, True)
            extra = explanations.EXTRA_BY_ID[item]
            self.assertIs(config[extra['section']][extra['key']], True, item)
            self.assertTrue(add_apps.switched_on(config, extra), item)

    def test_the_tick_is_saved_both_ways(self):
        config = add_apps.switch_on(shipped(), 'media_movies', False)
        self.assertTrue(media_group(config, 'movies'))
        self.assertFalse(media_group(config, 'movies_downloads'))
        self.assertNotIn('sonarr', media_services(config))
        self.assertIn('jellyfin', media_services(config))
        config = add_apps.switch_on(shipped(), 'media_music', True)
        self.assertIn('lidarr', media_services(config))
        self.assertIs(add_apps.switch_on(shipped(), 'tv', True)['tv']['big_picture'], True)
        self.assertIs(add_apps.switch_on(shipped(), 'tv', False)['tv']['big_picture'], False)
        # Immich switched off the older way (photos.deploy_immich alone): Photos is off,
        # so the page offers Add, and the add switches Immich back on.
        config = shipped()
        config['photos']['deploy_immich'] = False
        config['media_apps'] = {'photos': True}
        photos = explanations.EXTRA_BY_ID['media_photos']
        self.assertFalse(add_apps.switched_on(config, photos))
        self.assertTrue(add_apps.switched_on(add_apps.switch_on(config, 'media_photos'), photos))
        # A 1.x server that left Navidrome off media.services has no Music, whatever the
        # group says: the page offers Add, and the add puts Navidrome on the list.
        config = shipped()
        config['media']['services'].remove('navidrome')
        music = explanations.EXTRA_BY_ID['media_music']
        self.assertFalse(add_apps.switched_on(config, music))
        self.assertTrue(add_apps.switched_on(add_apps.switch_on(config, 'media_music'), music))
        # Finding and downloading switches its card on too.
        config = shipped()
        config['media_apps'] = {'music': False}
        add_apps.switch_on(config, 'music_downloads')
        self.assertTrue(media_group(config, 'music') and media_group(config, 'music_downloads'))

    def test_the_units_instance_names_only_what_the_page_can_add(self):
        self.assertEqual(add_apps.parse('media_music:downloads'), ('media_music', True))
        self.assertEqual(add_apps.parse('media_music'), ('media_music', False))
        self.assertEqual(add_apps.parse('tv:big_picture'), ('tv', True))
        self.assertEqual(add_apps.parse('family_nest'), ('family_nest', None))
        for wrong in ('notifications', 'download_vpn', 'tv:downloads', 'nextcloud:x', '', '../x'):
            with self.assertRaises(ValueError):
                add_apps.parse(wrong)
        for item in add_apps.ITEMS:
            for choice in (True, False):
                instance = add_apps.instance_of(item, choice)
                self.assertEqual(add_apps.parse(instance)[0], item)

    def test_the_switch_is_written_into_both_settings_files_keeping_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            kept, own = Path(tmp) / 'config.json', Path(tmp) / 'my-config.json'
            for path in (kept, own):
                path.write_text(json.dumps({**shipped(), 'mine': path.name}))
            add_apps.save_switch([kept, own, None], 'nextcloud', None, out=lambda _: None)
            for path in (kept, own):
                saved = json.loads(path.read_text())
                self.assertIs(saved['nextcloud']['enabled'], True)
                self.assertEqual(saved['mine'], path.name)


class StepsTests(unittest.TestCase):
    def setUp(self):
        self.modules = installer.load_modules(ROOT / 'modules')

    def test_the_recorded_profile_runs_and_full_when_it_leaves_the_item_out(self):
        config = shipped()
        with mock.patch.object(upgrade, 'setup_profile', return_value='full'):
            profile, plan = add_apps.profile_for(config, 'media_music', self.modules)
        self.assertEqual(profile, 'full')
        for step in ('media', 'accounts', 'onboarding', 'music', 'gateway_tailnet', 'app_backup', 'dashboard'):
            self.assertIn(step, plan)
        with mock.patch.object(upgrade, 'setup_profile', return_value='photos'):
            self.assertEqual(add_apps.profile_for(config, 'media_photos', self.modules)[0], 'photos')
            self.assertEqual(add_apps.profile_for(config, 'nextcloud', self.modules)[0], 'full')
        with mock.patch.object(upgrade, 'setup_profile', return_value=None):
            self.assertEqual(add_apps.profile_for(config, 'tv', self.modules)[0], 'full')

    def test_the_servers_own_profile_is_never_made_larger(self):
        for recorded, runs in (('media', 'media'), ('full', 'full'), (None, 'full')):
            with mock.patch.object(upgrade, 'setup_profile', return_value=recorded):
                profile, plan = add_apps.server_profile(shipped(), self.modules)
            self.assertEqual((profile, 'gateway_tailnet' in plan), (runs, runs == 'full'))

    def test_every_item_is_set_up_by_steps_of_the_full_profile(self):
        _, plan = add_apps.profile_for(shipped(), 'tv', self.modules)
        for item in add_apps.ITEMS:
            steps = add_apps.own_steps(item, plan)
            self.assertIn(explanations.EXTRA_BY_ID[item]['step'], steps, item)
            # An app is connected too: its addresses, its backup and the dashboard.
            if add_apps.item_apps(explanations.EXTRA_BY_ID[item]):
                self.assertTrue({'gateway_lan', 'app_backup', 'dashboard'} <= set(steps), item)

    def test_what_came_of_the_add_is_said_in_plain_words(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        (Path(folder) / 'compose/nextcloud').mkdir(parents=True)
        (Path(folder) / 'compose/nextcloud/compose.yaml').write_text('services: {}\n')
        config = {**shipped(), 'data_mount': folder}
        _, plan = add_apps.profile_for(config, 'tv', self.modules)
        done = {step: {'status': 'success'} for step in plan}
        status, said, _ = add_apps.outcome('tv', plan, done, config, True)
        self.assertEqual((status, said[0]), ('pass', 'Steam on your TV is added.'))
        waiting = {**done, 'tv': {'status': 'needs_setup', 'reason': 'Sign in to Steam on the TV'}}
        status, said, _ = add_apps.outcome('tv', plan, waiting, config, True)
        self.assertEqual(status, 'needs_you')
        self.assertIn('Steam on your TV: Sign in to Steam on the TV', said)
        # Its tests left for later (an add has no terminal to confirm them in): added, and said.
        later = {**done, 'tv': {**waiting['tv'], 'later': True}}
        status, said, _ = add_apps.outcome('tv', plan, later, config, True)
        self.assertEqual(status, 'pass')
        self.assertIn('Steam on your TV: Sign in to Steam on the TV', said)
        failed = {**done, 'music': {'status': 'failed', 'reason': 'Navidrome did not start'}}
        status, said, _ = add_apps.outcome('media_music', plan, failed, config, True)
        self.assertEqual(status, 'fail')
        self.assertIn('Music: Navidrome did not start', said)
        self.assertTrue(any('account-setup.py show' in line for line in said))
        # Tailscale not signed in: said, with where to sign it in.
        signed_out = {**done, 'tailscale': {'status': 'needs_setup', 'reason': 'not signed in'}}
        status, said, links = add_apps.outcome('family_nest', plan, signed_out, config, True)
        self.assertEqual(status, 'needs_you')
        self.assertTrue(any('sudo tailscale up' in line for line in said))
        # Its card has a Retry while its add waits: that is the way on, not a terminal.
        self.assertIn(add_apps.RETRY_HERE, said)
        self.assertFalse(any('sudo bash install.sh' in line for line in said))
        # Added, and only Tailscale is left: the card has no Retry then, so setup is the way.
        apart = {**signed_out, 'gateway_tailnet': {'status': 'success'}}
        status, said, _ = add_apps.outcome('nextcloud', plan, apart, config, True)
        self.assertEqual(status, 'pass')
        self.assertNotIn(add_apps.RETRY_HERE, said)
        self.assertIn(add_apps.TAILSCALE_THEN_SETUP, said)
        self.assertEqual(links[0]['url'], add_apps.TAILSCALE)
        # Family Nest's own step never ran (blocked behind Tailscale): it was not added.
        blocked = {
            **signed_out,
            'family_nest': {'status': 'blocked', 'reason': 'Waits for Tailscale to finish first'},
        }
        status, said, links = add_apps.outcome('family_nest', plan, blocked, config, True)
        self.assertEqual(status, 'fail')
        self.assertIn('Family Nest: Waits for Tailscale to finish first', said)
        self.assertTrue(any('sudo tailscale up' in line for line in said))
        # Steam on your TV skipped because the recovery step it needs failed: not added either.
        skipped = {**done, 'tv': {'status': 'blocked', 'reason': 'Waits for Recovery to finish first'}}
        self.assertEqual(add_apps.outcome('tv', plan, skipped, config, True)[0], 'fail')
        # A connecting step that waits behind another one still only waits.
        tile = {**done, 'dashboard': {'status': 'blocked', 'reason': 'Waits for the gateway'}}
        self.assertEqual(add_apps.outcome('nextcloud', plan, tile, config, True)[0], 'needs_you')
        # The phone's setup waited before the add as it waits now: not the add's doing.
        phone = {**done, 'gateway_tailnet': {'status': 'needs_setup', 'reason': 'phone'}}
        self.assertEqual(add_apps.outcome('nextcloud', plan, phone, config, True, phone)[0], 'pass')
        self.assertEqual(add_apps.outcome('nextcloud', plan, phone, config, True, done)[0], 'needs_you')
        # Logins left for Seerr before the add, as now, are not its doing; one for it is.
        seerr = {**done, 'accounts': {'status': 'needs_setup', 'reason': 'Account setup pending for: seerr'}}
        self.assertEqual(add_apps.outcome('nextcloud', plan, seerr, config, True, seerr)[0], 'pass')
        more = {**done, 'accounts': {'status': 'needs_setup', 'reason': 'Account setup pending for: nextcloud'}}
        self.assertEqual(add_apps.outcome('nextcloud', plan, more, config, True, seerr)[0], 'needs_you')

        # Told by the apps the step waits for, whatever its words say (a newer release's words
        # after an upgrade); a record of an older release, without the list, by its words.
        def waits_for(apps, words):
            return {**done, 'accounts': {'status': 'needs_setup', 'reason': words, 'apps_waiting': apps}}

        before, now = waits_for(['seerr'], 'Seerr waits.'), waits_for(['seerr'], 'Seerr is still waiting.')
        self.assertEqual(add_apps.outcome('nextcloud', plan, now, config, True, before)[0], 'pass')
        later = waits_for(['nextcloud', 'seerr'], 'Seerr waits.')
        self.assertEqual(add_apps.outcome('nextcloud', plan, later, config, True, before)[0], 'needs_you')
        # No USB drive chosen for the weekly photo copy: left for later, not waiting for you.
        (Path(folder) / 'compose/immich').mkdir()
        (Path(folder) / 'compose/immich/compose.yaml').write_text('services: {}\n')
        no_drive = {**done, 'photo_backup': {'status': 'needs_setup', 'reason': 'No drive yet', 'later': True}}
        self.assertEqual(add_apps.outcome('media_photos', plan, no_drive, config, True, done)[0], 'pass')
        # Setup never got to the steps: what it said instead.
        status, said, _ = add_apps.outcome('tv', plan, done, config, 'Another NekoServer installation is active')
        self.assertEqual(status, 'fail')
        self.assertIn('Another NekoServer installation is active', said[0])

    def test_the_step_record_keeps_the_apps_the_accounts_step_waits_for(self):
        import installer

        waits = {'status': 'needs_setup', 'reason': 'r', 'apps_waiting': ['seerr']}
        self.assertEqual(installer.outcome(waits, 'success')['apps_waiting'], ['seerr'])
        self.assertNotIn('apps_waiting', installer.outcome({**waits, 'apps_waiting': ['seerr', 5]}, 'success'))

    def test_an_extra_is_added_only_with_its_dashboard_page_and_on_this_pc(self):
        _, plan = add_apps.profile_for(shipped(), 'tv', self.modules)
        done = {step: {'status': 'success'} for step in plan}
        for item in ('tv', 'family_nest', 'backup_cards'):
            self.assertIn('dashboard', add_apps.own_steps(item, plan), item)
            # The dashboard's step failed, before the add as now: the extra's page is not there.
            page = {**done, 'dashboard': {'status': 'failed', 'reason': 'The web service did not start'}}
            self.assertEqual(add_apps.outcome(item, plan, page, shipped(), True, page)[0], 'fail', item)
        # Steam on your TV not available on this PC: it was not added.
        here = {**done, 'tv': {'status': 'unavailable', 'reason': 'Steam is not packaged for this Linux'}}
        status, said, _ = add_apps.outcome('tv', plan, here, shipped(), True)
        self.assertEqual(status, 'fail')
        self.assertIn('Steam on your TV: Steam is not packaged for this Linux', said)
        # Another step this PC can't have does not stop an add.
        no_backup = {**done, 'photo_backup': {'status': 'unavailable', 'reason': 'No backup drive'}}
        with mock.patch.object(add_apps, 'not_set_up', return_value=[]):
            self.assertEqual(add_apps.outcome('media_photos', plan, no_backup, shipped(), True)[0], 'pass')

    def test_a_pass_is_said_only_when_the_apps_are_really_set_up(self):
        # Every step ended well, but Navidrome got no Compose file: the add did not happen.
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        config = {**shipped(), 'data_mount': folder}
        _, plan = add_apps.profile_for(config, 'tv', self.modules)
        done = {step: {'status': 'success'} for step in plan}
        status, said, _ = add_apps.outcome('media_music', plan, done, config, True)
        self.assertEqual(status, 'fail')
        self.assertIn('navidrome', said[0])
        (Path(folder) / 'compose/navidrome').mkdir(parents=True)
        (Path(folder) / 'compose/navidrome/compose.yaml').write_text('services: {}\n')
        self.assertEqual(add_apps.outcome('media_music', plan, done, config, True)[0], 'pass')


class OwnAppListTests(unittest.TestCase):
    """Settings with their own list of apps ("services" under "media") get the added item's
    apps on it: that list wins over the switches."""

    def test_music_with_downloads_puts_its_apps_on_the_list(self):
        config = shipped()
        config['media']['services'] = ['qbittorrent']
        add_apps.switch_on(config, 'media_music', True)
        self.assertEqual(config['media']['services'], ['navidrome', 'lidarr', 'prowlarr', 'qbittorrent'])

    def test_music_alone_adds_navidrome_only(self):
        config = shipped()
        config['media']['services'] = ['qbittorrent']
        add_apps.switch_on(config, 'media_music', False)
        self.assertEqual(config['media']['services'], ['navidrome', 'qbittorrent'])

    def test_the_downloads_part_adds_its_finder_and_the_download_apps(self):
        config = shipped()
        config['media']['services'] = ['jellyfin']
        add_apps.switch_on(config, 'movies_downloads')
        self.assertEqual(
            config['media']['services'], ['jellyfin', 'sonarr', 'radarr', 'bazarr', 'prowlarr', 'seerr', 'qbittorrent']
        )

    def test_a_list_from_before_bazarr_still_has_finding_and_downloading_on(self):
        # 1.2.10 and the 2.0 release candidates listed no Bazarr: it comes with Sonarr and
        # Radarr all the same, so the page never offers to add what the server has.
        config = shipped()
        config['media']['services'] = [app for app in config['media']['services'] if app != 'bazarr']
        extra = add_apps.explanations.EXTRA_BY_ID['movies_downloads']
        self.assertIs(add_apps.switched_on(config, extra), True)
        self.assertIn('bazarr', media_services(config))

    def test_settings_without_a_list_get_none(self):
        config = shipped()
        config['media'].pop('services', None)
        add_apps.switch_on(config, 'media_music', True)
        self.assertNotIn('services', config['media'])


class AddRunTests(unittest.TestCase):
    """The whole add, with setup and the lock stood in for."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / 'ssd'
        self.data.mkdir()
        self.settings = Path(self.tmp.name) / 'config.json'
        self.settings.write_text(json.dumps({**shipped(), 'data_mount': str(self.data)}))
        for patch in (
            mock.patch.object(upgrade, 'mounted_here', return_value=True),
            mock.patch.object(upgrade, 'owner', return_value='me'),
            mock.patch.object(add_apps, 'busy', return_value=None),
            mock.patch.object(
                add_apps, 'hold_operation', side_effect=lambda _: open(Path(self.tmp.name) / 'lock', 'a')
            ),
            mock.patch.object(add_apps, 'profile_for', return_value=('full', ['system', 'tv'])),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def report(self):
        return json.loads((self.data / 'reports/jobs/add.json').read_text())

    def test_setup_runs_without_a_keyboard_and_the_report_says_how_it_ended(self):
        seen = {}

        def setup(project, settings, account, log_file, profile):
            seen.update(project=project, settings=settings, account=account, profile=profile)
            seen['switched'] = json.loads(Path(settings).read_text())['tv']
            seen['running'] = self.report()['status']
            state = self.data / 'installer/state'
            state.mkdir(parents=True)
            (state / 'state.json').write_text(
                json.dumps({'system': {'status': 'success'}, 'tv': {'status': 'success'}})
            )
            with open(log_file, 'a') as log:
                log.write('[2026-12-04T10:00:00+00:00] Finished: 2 of 2 steps done\n')
            return 0

        row = add_apps.add('tv', True, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(seen['profile'], 'full')
        self.assertEqual(seen['account'], 'me')
        self.assertEqual(seen['project'], add_apps.ROOT)
        self.assertEqual(seen['switched'], {**shipped().get('tv', {}), 'wanted': True, 'big_picture': True})
        self.assertEqual(seen['running'], 'running')
        self.assertEqual(row['status'], 'pass')
        saved = self.report()
        self.assertEqual(saved['status'], 'pass')
        self.assertEqual(saved['unit'], 'nekoserver-add@tv:big_picture.service')
        self.assertEqual(saved['plan'], [['system', 'System check'], ['tv', 'Steam on your TV']])
        self.assertEqual(saved['steps'], ['tv'])
        self.assertTrue(saved['guide'].endswith('/TV-SETUP.md'))

    def test_nothing_is_changed_while_something_else_is_at_work(self):
        with mock.patch.object(add_apps, 'busy', return_value='A backup or an app update is running'):
            row = add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
        self.assertEqual(row['status'], 'refused')
        self.assertIn('A backup or an app update is running', row['said'][0])
        self.assertNotIn('wanted', json.loads(self.settings.read_text()).get('tv', {}))
        with mock.patch.object(add_apps, 'hold_operation', return_value=None):
            row = add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
        self.assertIn(add_apps.OPERATION_BUSY, row['said'][0])
        # With no add at work (a drive move holds the lock), the refusal is the page's report.
        self.assertEqual(self.report()['status'], 'refused')

    def test_a_refused_try_again_keeps_the_failed_add_behind_it(self):
        # The failed add's card keeps its Try again (collect.rs reads "earlier"), through a
        # second refusal too; an add that ended well is no card state to keep.
        report = self.data / 'reports/jobs/add.json'
        report.parent.mkdir(parents=True)
        failed = {'item': 'nextcloud', 'status': 'fail', 'said': ['Home addresses: it failed']}
        report.write_text(json.dumps(failed))
        with mock.patch.object(add_apps, 'busy', return_value='A backup or an app update is running'):
            add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
            self.assertEqual((self.report()['status'], self.report()['earlier']), ('refused', failed))
            add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
            self.assertEqual(self.report()['earlier'], failed)
            report.write_text(json.dumps({'item': 'nextcloud', 'status': 'pass'}))
            add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
            self.assertIsNone(self.report()['earlier'])

    def test_a_try_again_that_fails_the_same_way_is_not_said_to_be_added(self):
        # The first add left Home addresses failed; the Try again fails it the same way. The
        # phone's setup already waited before the first add, so it is not the add's doing.
        state = self.data / 'installer/state'
        state.mkdir(parents=True)
        phone = {'status': 'needs_setup', 'reason': 'set up your phone'}
        steps = {'media': {'status': 'success'}, 'gateway_lan': {'status': 'failed', 'reason': 'no address'}}
        (state / 'state.json').write_text(json.dumps({**steps, 'gateway_tailnet': phone}))
        report = self.data / 'reports/jobs/add.json'
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({'item': 'media_music', 'status': 'fail', 'before': {'gateway_tailnet': phone}}))

        def setup(project, settings, account, log_file, profile):
            with open(log_file, 'a') as log:
                log.write('[2026-12-04T10:00:00+00:00] Finished: 1 of 2 steps done\n')
            return 0

        plan = ['media', 'gateway_lan', 'gateway_tailnet']
        with mock.patch.object(add_apps, 'profile_for', return_value=('full', plan)):
            row = add_apps.add('media_music', None, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['said'][0], 'Access at home: no address')
        self.assertFalse(any('phone' in line for line in row['said']))
        self.assertEqual(self.report()['before'], {'gateway_tailnet': phone})

    def test_a_step_an_items_own_add_left_failing_is_not_forgiven_after_another_add(self):
        # Photos' add leaves its home address failing; Nextcloud is added (that failure was
        # there before, so not Nextcloud's doing); Try again on Photos still fails it.
        state = self.data / 'installer/state'
        state.mkdir(parents=True)
        for item in ('media_photos', 'nextcloud'):
            for app in add_apps.item_apps(explanations.EXTRA_BY_ID[item]):
                (self.data / 'compose' / app).mkdir(parents=True, exist_ok=True)
                (self.data / 'compose' / app / 'compose.yaml').write_text('services: {}\n')
        (state / 'state.json').write_text(json.dumps({'gateway_lan': {'status': 'success'}}))
        failing = {'status': 'failed', 'reason': 'Caddy did not start'}

        def add(item, step):
            def setup(project, settings, account, log_file, profile):
                records = json.loads((state / 'state.json').read_text())
                (state / 'state.json').write_text(
                    json.dumps({**records, step: {'status': 'success'}, 'gateway_lan': failing})
                )
                Path(log_file).write_text('[2026-12-04T10:00:00+00:00] Finished: 1 of 2 steps done\n')
                return 0

            with mock.patch.object(add_apps, 'profile_for', return_value=('full', [step, 'gateway_lan'])):
                return add_apps.add(item, None, self.settings, out=lambda _: None, setup=setup)['status']

        self.assertEqual(add('media_photos', 'photos'), 'fail')
        self.assertEqual(add('nextcloud', 'nextcloud'), 'pass')
        self.assertEqual(add('media_photos', 'photos'), 'fail')
        # Nor by the collector once setup runs again: "before" never holds that step.
        self.assertNotIn('gateway_lan', self.report()['before'])

    def test_a_try_again_after_a_report_without_before_takes_it_from_the_records(self):
        # A report from an earlier release, or from an add that stopped before it kept its
        # "before": the phone's setup that waited already is still not the add's doing.
        state = self.data / 'installer/state'
        state.mkdir(parents=True)
        phone = {'status': 'failed', 'reason': 'set up your phone'}
        (state / 'state.json').write_text(json.dumps({'media': {'status': 'success'}, 'gateway_tailnet': phone}))
        report = self.data / 'reports/jobs/add.json'
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({'item': 'media_music', 'status': 'fail'}))

        def setup(project, settings, account, log_file, profile):
            with open(log_file, 'a') as log:
                log.write('[2026-12-04T10:00:00+00:00] Finished: 1 of 2 steps done\n')
            return 0

        with mock.patch.object(add_apps, 'profile_for', return_value=('full', ['media', 'gateway_tailnet'])):
            row = add_apps.add('media_music', None, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(self.report()['before']['gateway_tailnet'], phone)
        self.assertFalse(any('phone' in line for line in row['said']))
        # The item's own step is not kept: a later setup run that leaves it as it was does
        # not make the card look installed (the collector's last_add reads this).
        self.assertNotIn('media', self.report()['before'])

    def test_a_try_again_after_a_setup_run_takes_a_fresh_before(self):
        # The failed add's "before" is from before that add. A setup run since (the update
        # night) left the steps as they are now: a Tailscale address that fails since then
        # is not this Try again's doing.
        state = self.data / 'installer/state'
        state.mkdir(parents=True)
        expired = {'status': 'failed', 'reason': 'Tailscale is signed out'}
        (state / 'state.json').write_text(json.dumps({'media': {'status': 'success'}, 'gateway_tailnet': expired}))
        report = self.data / 'reports/jobs/add.json'
        report.parent.mkdir(parents=True)
        old = {'status': 'success', 'reason': None}
        report.write_text(
            json.dumps(
                {'item': 'media_music', 'status': 'fail', 'finished_at': 1000.0, 'before': {'gateway_tailnet': old}}
            )
        )

        def setup(project, settings, account, log_file, profile):
            Path(log_file).write_text('[2026-12-04T10:00:00+00:00] Finished: 1 of 2 steps done\n')
            return 0

        with mock.patch.object(add_apps, 'profile_for', return_value=('full', ['media', 'gateway_tailnet'])):
            row = add_apps.add('media_music', None, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(self.report()['before']['gateway_tailnet'], expired)
        self.assertFalse(any('signed out' in line for line in row['said']))

    def test_the_report_names_whose_add_left_a_shared_step_failing(self):
        # The collector keeps another item's failure off the cards that share its step
        # (collect.rs add_state), also after a later add that ended well.
        state = self.data / 'installer/state'
        state.mkdir(parents=True)

        def setup_leaving(steps):
            def setup(project, settings, account, log_file, profile):
                records = json.loads((state / 'state.json').read_text())
                (state / 'state.json').write_text(json.dumps({**records, **steps}))
                Path(log_file).write_text('[2026-12-04T10:00:00+00:00] Finished: 0 of 1 steps done\n')
                return 0

            return setup

        def added(item, step, steps):
            with mock.patch.object(add_apps, 'profile_for', return_value=('full', [step])):
                add_apps.add(item, None, self.settings, out=lambda _: None, setup=setup_leaving(steps))
            return self.report()['failed_by']

        failed = {'status': 'failed', 'reason': 'Docker did not start lidarr'}
        (state / 'state.json').write_text(json.dumps({'media': {'status': 'success'}}))
        self.assertEqual(added('media_music', 'media', {'media': failed}), {'media': ['media_music']})
        self.assertEqual(
            added('nextcloud', 'nextcloud', {'nextcloud': {'status': 'success'}}), {'media': ['media_music']}
        )
        # Another item's add that fails there too: both are its owners.
        self.assertEqual(
            added('movies_downloads', 'media', {'media': failed}), {'media': ['media_music', 'movies_downloads']}
        )
        # An add cut off part-way (a power cut) ended with the last line its setup run wrote
        # in the add's log: its own setup run keeps the owners, for a Try again or a refused
        # add after it, and a setup run after it does not.
        report = json.loads((self.data / 'reports/jobs/add.json').read_text())
        cut_off = {**report, 'status': 'running', 'finished_at': None}
        config = add_apps.read_settings(self.settings)
        os.utime(state / 'state.json', (report['started_at'] + 60,) * 2)
        os.utime(add_apps.log_path(config), (report['started_at'] + 61,) * 2)
        self.assertEqual(add_apps.failed_by(config, cut_off), {'media': ['media_music', 'movies_downloads']})
        # A power cut may have lost the log's last seconds: a minute past its last line is
        # still the add's own run.
        os.utime(state / 'state.json', (report['started_at'] + 100,) * 2)
        self.assertEqual(add_apps.failed_by(config, cut_off), {'media': ['media_music', 'movies_downloads']})
        os.utime(state / 'state.json', (report['started_at'] + 122,) * 2)
        self.assertEqual(add_apps.failed_by(config, cut_off), {})
        # A setup run since the last add (at the server, say) leaves a failure of its own.
        report = json.loads((self.data / 'reports/jobs/add.json').read_text())
        os.utime(state / 'state.json', (report['finished_at'] + 60,) * 2)
        # A refused add after that setup run keeps no owners either.
        with mock.patch.object(add_apps, 'busy', return_value='A backup is running'):
            add_apps.add('tv', True, self.settings, out=lambda _: None, setup=mock.Mock())
        self.assertEqual(self.report()['failed_by'], {})
        self.assertEqual(added('nextcloud', 'nextcloud', {'nextcloud': {'status': 'success'}}), {})
        self.assertEqual(added('nextcloud', 'nextcloud', {'media': {'status': 'success'}}), {})
        # The add ran the step again: a failure from before it (a Try again after a power
        # cut, a setup run at the server) is still its own.
        (state / 'state.json').write_text(json.dumps({'media': {'status': 'running'}}))
        (self.data / 'reports/jobs/add.json').write_text(json.dumps({'item': 'media_music', 'status': 'running'}))
        self.assertEqual(added('media_music', 'media', {'media': failed}), {'media': ['media_music']})

    def test_an_add_that_ends_asks_for_fresh_readings_for_the_page(self):
        """Otherwise the page went on saying "Step 25 of 36" for up to a minute after setup's end,
        however the add ended."""
        endings = ((None, 0), (RuntimeError('cut off'), 1))
        for problem, code in endings:
            with (
                self.subTest(problem=problem),
                mock.patch.object(add_apps.os, 'geteuid', return_value=0),
                mock.patch.object(add_apps, 'add', side_effect=problem),
                mock.patch.object(add_apps, 'fresh_readings') as asked,
            ):
                self.assertEqual(add_apps.main(['run', 'media_music', '--config', str(ROOT / 'config.json')]), code)
                asked.assert_called_once_with()

    def test_a_second_request_while_an_add_runs_leaves_its_report_alone(self):
        seen = {}

        def setup(project, settings, account, log_file, profile):
            # Another Add pressed meanwhile: its service finds the lock held.
            with mock.patch.object(add_apps, 'hold_operation', return_value=None):
                seen['second'] = add_apps.add('nextcloud', None, self.settings, out=lambda _: None, setup=mock.Mock())
            seen['report'] = self.report()
            state = self.data / 'installer/state'
            state.mkdir(parents=True)
            (state / 'state.json').write_text(
                json.dumps({'system': {'status': 'success'}, 'tv': {'status': 'success'}})
            )
            with open(log_file, 'a') as log:
                log.write('[2026-12-04T10:00:00+00:00] Finished: 2 of 2 steps done\n')
            return 0

        add_apps.add('tv', True, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(seen['second']['status'], 'refused')
        self.assertEqual((seen['report']['item'], seen['report']['status']), ('tv', 'running'))
        self.assertEqual((self.report()['item'], self.report()['status']), ('tv', 'pass'))

    def test_a_refused_add_leaves_the_report_of_the_add_at_work(self):
        # Music is being added (it holds the lock): pressing Add for Steam is refused, and
        # the page goes on showing the Music add, not the refusal.
        report = self.data / 'reports/jobs/add.json'
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({'item': 'media_music', 'status': 'running'}))
        said = []
        with mock.patch.object(add_apps, 'hold_operation', return_value=None):
            row = add_apps.add('tv', True, self.settings, out=said.append, setup=mock.Mock())
        self.assertEqual(row['status'], 'refused')
        self.assertEqual(self.report(), {'item': 'media_music', 'status': 'running'})
        self.assertIn('adding or removing an app', said[0])

    def test_setup_stopped_after_six_hours_says_the_step_it_was_on(self):
        def setup(project, settings, account, log_file, profile):
            state = self.data / 'installer/state'
            state.mkdir(parents=True)
            (state / 'state.json').write_text(
                json.dumps({'system': {'status': 'success'}, 'tv': {'status': 'running'}})
            )
            raise subprocess.TimeoutExpired('install.sh', upgrade.SETUP_LONGEST)

        row = add_apps.add('tv', False, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(row['status'], 'fail')
        self.assertIn('more than six hours', row['said'][0])
        self.assertIn('Steam on your TV: It did not finish.', row['said'])
        self.assertFalse(any('did not get to the steps' in line for line in row['said']))

    def test_setup_that_never_reaches_its_steps_is_a_failure_with_its_words(self):
        def setup(project, settings, account, log_file, profile):
            Path(log_file).write_text('Another NekoServer installation is active\n')
            return 2

        row = add_apps.add('tv', False, self.settings, out=lambda _: None, setup=setup)
        self.assertEqual(row['status'], 'fail')
        self.assertIn('Another NekoServer installation is active', row['said'][0])

    def test_setup_is_given_no_input_and_no_system_update(self):
        run = mock.Mock(return_value=SimpleNamespace(returncode=0))
        log = Path(self.tmp.name) / 'add.log'
        add_apps.run_setup('/x', '/x/config.json', 'me', log, 'full', run=run)
        args, kwargs = run.call_args
        self.assertEqual(
            args[0], ['bash', '/x/install.sh', '--profile', 'full', '--apply', '--config', '/x/config.json']
        )
        self.assertIs(kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(kwargs['env']['NEKOSERVER_KEEP_SYSTEM'], '1')
        self.assertEqual(kwargs['env']['SUDO_USER'], 'me')
        self.assertEqual(kwargs['timeout'], upgrade.SETUP_LONGEST)
        # Setup's own lines reach the log as they are written, not in blocks at the end.
        self.assertEqual(kwargs['env']['PYTHONUNBUFFERED'], '1')


class WithoutAKeyboardTests(unittest.TestCase):
    """Each step an add runs, without a terminal: it takes its default or stops with
    needs setup and a plain reason, and asks nothing."""

    def test_steam_takes_the_saved_big_picture_answer_and_otherwise_no(self):
        asked = mock.Mock(side_effect=AssertionError('asked'))
        with no_terminal(), mock.patch.object(tv.questions, 'ask', asked):
            ctx = SimpleNamespace(apply=True, config={'tv': {}})
            self.assertFalse(tv.big_picture(ctx))
            self.assertNotIn('big_picture', ctx.config['tv'])
            ctx = SimpleNamespace(apply=True, config={'tv': {'big_picture': True}})
            self.assertTrue(tv.big_picture(ctx))

    def test_guided_parts_and_retries_are_never_offered(self):
        with no_terminal():
            self.assertFalse(guided_setup.interactive(SimpleNamespace(apply=True, config={})))
            self.assertFalse(installer.retry_now('tv', 'reason', 0, print))
            self.assertIsNone(guided_setup.wanted(SimpleNamespace(apply=True, config={}), 'tv', 'Steam?'))

    def test_new_apps_get_strong_logins_and_apps_with_data_need_you(self):
        config = {'data_mount': '/srv/nekoserver'}
        self.assertEqual(account_credentials.without_you(config, ['jellyfin'], first=True)['status'], 'needs_setup')
        with mock.patch.object(account_store, 'fresh', return_value=True):
            self.assertIsNone(account_credentials.without_you(config, ['navidrome', 'lidarr'], first=False))
        with mock.patch.object(account_store, 'fresh', return_value=False):
            waiting = account_credentials.without_you(config, ['navidrome'], first=False)
        self.assertEqual(waiting['status'], 'needs_setup')
        self.assertIn('Navidrome administrator already has data of its own', waiting['reason'])

    def test_made_for_you_saves_a_strong_login_for_each_new_app(self):
        saved = {'format': 1, 'mode': 'custom', 'apps': {'jellyfin': {'username': 'me'}}}
        with (
            mock.patch.object(account_store, 'load', return_value=saved),
            mock.patch.object(account_store, 'save') as save,
        ):
            account_store.made_for_you({}, ['jellyfin', 'lidarr'], output=lambda _: None)
        self.assertEqual(saved['apps']['jellyfin'], {'username': 'me'})  # kept as it was
        lidarr = saved['apps']['lidarr']
        self.assertTrue(lidarr['username'].startswith('neko_'))
        self.assertEqual(len(lidarr['password']), 32)
        self.assertEqual((lidarr['state'], lidarr['allow_create'], lidarr['source']), ('planned', True, 'generate'))
        save.assert_called_once()

    def test_the_credentials_step_makes_them_without_asking(self):
        ctx = SimpleNamespace(apply=True, config={'data_mount': '/srv/nekoserver'}, plan=('media',), log=print)
        with (
            no_terminal(),
            mock.patch.object(account_credentials, 'verify_storage'),
            mock.patch.object(account_store, 'enabled', return_value=True),
            mock.patch.object(account_store, 'selected', return_value=['jellyfin', 'lidarr']),
            mock.patch.object(account_store, 'load', return_value={'apps': {'jellyfin': {}}}),
            mock.patch.object(account_store, 'fresh', return_value=True),
            mock.patch.object(account_store, 'made_for_you') as made,
            mock.patch.object(account_store, 'collect', side_effect=AssertionError('asked')),
        ):
            self.assertIsNone(account_credentials.run(ctx))
        made.assert_called_once_with(ctx.config, ['lidarr'], output=print)

    def test_the_first_app_of_a_server_set_up_without_any_gets_a_strong_login(self):
        """No logins saved yet, but setup finished this server before (its dashboard step is
        done): the first app added from the dashboard gets a strong login made for it."""

        def run(previous):
            ctx = SimpleNamespace(
                apply=True, config={'data_mount': '/srv/nekoserver'}, plan=('media',), log=print, previous=previous
            )
            with (
                no_terminal(),
                mock.patch.object(account_credentials, 'verify_storage'),
                mock.patch.object(account_store, 'enabled', return_value=True),
                mock.patch.object(account_store, 'selected', return_value=['jellyfin']),
                mock.patch.object(account_store, 'load', return_value={'apps': {}}),
                mock.patch.object(account_store, 'fresh', return_value=True),
                mock.patch.object(account_store, 'made_for_you') as made,
                mock.patch.object(account_store, 'collect', side_effect=AssertionError('asked')),
            ):
                return account_credentials.run(ctx), made

        result, made = run({'storage': {'status': 'success'}, 'dashboard': {'status': 'success'}})
        self.assertIsNone(result)
        made.assert_called_once_with({'data_mount': '/srv/nekoserver'}, ['jellyfin'], output=print)
        # A first installation (no earlier run finished it) still chooses at a terminal.
        for previous in ({}, {'dashboard': {'status': 'failed'}}):
            result, made = run(previous)
            self.assertEqual(result['status'], 'needs_setup')
            self.assertIn('in a terminal on the server', result['reason'])
            made.assert_not_called()

    def test_the_vpn_without_its_file_stays_off_and_says_where_to_add_it(self):
        said = []
        with (
            mock.patch.object(download_vpn, 'wanted', return_value=True),
            mock.patch.object(download_vpn, 'kept', return_value=None),
            mock.patch.object(download_vpn, 'choose') as choose,
        ):
            found = download_vpn.for_setup({'data_mount': '/srv/nekoserver'}, said.append, interactive=False)
        self.assertIsNone(found)
        choose.assert_called_once_with('/srv/nekoserver', False)
        self.assertIn('on the card Downloads through a VPN', said[0])

    def test_alerts_and_outage_warnings_wait_for_setup_in_a_terminal(self):
        ctx = SimpleNamespace(apply=True, config={'notifications': {'wanted': True}}, log=print)
        with no_terminal():
            self.assertEqual(notifications.first_destination(ctx), ('', ''))
            self.assertEqual(heartbeat.asked_if_needed(ctx, Path('/nonexistent'), ''), '')
        self.assertEqual(notifications.set_up_later()['status'], 'needs_setup')
        self.assertEqual(heartbeat.set_up_later()['status'], 'needs_setup')


@unittest.skipUnless(shutil.which('node'), 'needs node')
class SwitchedOffPageTests(unittest.TestCase):
    """The pages of Family Nest and Backup cards while they are switched off: they send the
    person to Add apps only when that page has a button that adds them."""

    @staticmethod
    def pages(state, way='add'):
        items = [{'id': item, 'state': state, 'way': way} for item in ('family_nest', 'backup_cards')]
        status = {'nest': {}, 'cards': {}, 'add_apps': {'items': items}}
        return page(('nestPage', {'status': status}), ('cardsPageOff', status))

    def test_they_point_to_add_apps_when_it_can_add_them(self):
        for state in ('addable', 'unfinished'):
            for said in self.pages(state):
                self.assertIn('on the Add apps page', said['words'])
                self.assertEqual(said['links'], ['#add'])

    def test_they_name_setup_when_add_apps_has_no_button_for_them(self):
        for state, way in (('not_here', 'add'), ('terminal', 'terminal')):
            for said in self.pages(state, way):
                self.assertIn('run setup again on your server', said['words'])
                self.assertEqual(said['links'], [])


if __name__ == '__main__':
    unittest.main()
