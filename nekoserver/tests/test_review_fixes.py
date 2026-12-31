"""Checks of many setup steps: compose files, timezones, media imports, app logins, Docker,
the gateway, Nextcloud and restores."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import hashlib
import io
import http.cookiejar
import json
import subprocess
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import neko_common  # noqa: E402
import saved_files  # noqa: E402
from modules import media  # noqa: E402

try:
    import yaml  # only these tests read YAML; CI installs it (.github/ci-requirements.txt)
except ImportError:
    yaml = None
NO_YAML = 'PyYAML is not installed (CI installs it from .github/ci-requirements.txt)'


def render(name, uid=1234, gid=2345, tz='Europe/London'):
    template = (ROOT / 'compose' / name).read_text()
    return media.render(template, '/srv/nekoserver', '/mnt/nekoserver-media', uid, gid, tz, '127.0.0.1')


class TimezoneTests(unittest.TestCase):
    def setUp(self):
        # Pretend every zone is installed unless a test says otherwise.
        self.zoneinfo = tempfile.TemporaryDirectory()
        for zone in ('Asia/Jerusalem', 'Europe/London', 'America/New_York', 'UTC'):
            path = Path(self.zoneinfo.name) / zone
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('')
        patcher = mock.patch.object(neko_common, 'ZONEINFO', Path(self.zoneinfo.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.zoneinfo.cleanup)

    def test_top_level_key_wins_over_legacy_keys(self):
        cfg = {
            'timezone': 'Europe/London',
            'media': {'timezone': 'Asia/Jerusalem'},
            'maintenance': {'timezone': 'America/New_York'},
        }
        self.assertEqual(neko_common.host_timezone(cfg), 'Europe/London')

    def test_legacy_media_then_maintenance_keys(self):
        self.assertEqual(neko_common.host_timezone({'media': {'timezone': 'America/New_York'}}), 'America/New_York')
        self.assertEqual(neko_common.host_timezone({'maintenance': {'timezone': 'Europe/London'}}), 'Europe/London')

    def test_falls_back_to_host_localtime_then_utc(self):
        with mock.patch.object(os, 'readlink', return_value='../usr/share/zoneinfo/America/New_York'):
            self.assertEqual(neko_common.host_timezone({}), 'America/New_York')
        # No link and no /etc/timezone either: UTC.
        with mock.patch.object(neko_common, 'local_timezone', return_value=None):
            self.assertEqual(neko_common.host_timezone({}), 'UTC')

    def test_rejects_invalid_or_uninstalled_zones(self):
        for bad in ('../../etc/passwd', 'Europe/London\nExecStart=/bin/sh', 'Mars/Olympus', 5):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                neko_common.host_timezone({'timezone': bad})

    def test_no_hardcoded_zone_in_code(self):
        offenders = [
            str(p.relative_to(ROOT))
            for p in [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py'), *ROOT.glob('runtime/src/*.rs')]
            if 'Asia/Jerusalem' in p.read_text()
        ]
        self.assertEqual(offenders, [])

    def test_music_backup_timer_uses_configured_zone(self):
        from modules import music_backup

        units = music_backup.definitions(
            {'timezone': 'Europe/London', 'data_mount': '/srv/nekoserver', 'media_mount': '/mnt/nekoserver-media'},
            '/bin/rt',
            '/etc/guard',
        )
        self.assertIn('OnCalendar=*-*-* 03:45:00 Europe/London\n', units['nekoserver-music-backup.timer'])


class ComposeTests(unittest.TestCase):
    def test_seerr_uses_configured_ids(self):
        self.assertIn('user: "1234:2345"', render('seerr.yaml'))

    def test_no_hardcoded_ids_in_any_compose_file(self):
        for path in (ROOT / 'compose').glob('*.yaml'):
            with self.subTest(path=path.name):
                self.assertNotIn('1000:1000', path.read_text())

    @staticmethod
    def drive_binds(name):
        """(source, target) of each bind of the app's files: never one Docker would make."""
        text = render(name)
        found = []
        for volume in yaml.safe_load(text)['services'][name.split('.')[0]]['volumes']:
            if isinstance(volume, dict) and volume['source'] != '/srv/nekoserver/appdata/' + name.split('.')[0]:
                assert volume['bind']['create_host_path'] is False, volume
                found.append((volume['source'], volume['target']))
        return text, found

    @unittest.skipUnless(yaml, 'PyYAML is not installed')
    def test_lidarr_has_single_ssd_mount_for_downloads_and_library(self):
        text, binds = self.drive_binds('lidarr.yaml')
        self.assertIn(('/srv/nekoserver/library', '/data'), binds)
        # No nested bind mounts: they split downloads and library across mount points (EXDEV on import).
        self.assertNotIn('/data/downloads/music', [target for _, target in binds])
        self.assertNotIn('/data/music', [target for _, target in binds])
        self.assertNotIn('/mnt/nekoserver-media', text)

    @unittest.skipUnless(yaml, 'PyYAML is not installed')
    def test_qbittorrent_sees_only_the_downloads_on_the_hdd_and_the_ssd(self):
        # The one container that talks to strangers can't touch the library itself.
        _, binds = self.drive_binds('qbittorrent.yaml')
        self.assertIn(('/mnt/nekoserver-media/library/downloads', '/data/downloads'), binds)
        self.assertIn(('/srv/nekoserver/library/downloads/music', '/data/downloads/music'), binds)
        self.assertNotIn(('/mnt/nekoserver-media/library', '/data'), binds)


class JellyfinGpuTests(unittest.TestCase):
    def test_gpu_block_kept_when_device_present(self):
        text = render('jellyfin.yaml')
        self.assertEqual(media.adapt_to_host('jellyfin', text, gpu_present=True), text)
        self.assertIn(media.GPU_DEVICE_BLOCK, text)

    @unittest.skipIf(yaml is None, NO_YAML)
    def test_gpu_block_removed_without_device_and_compose_stays_valid(self):
        adapted = media.adapt_to_host('jellyfin', render('jellyfin.yaml'), gpu_present=False)
        service = yaml.safe_load(adapted)['services']['jellyfin']
        self.assertNotIn('devices', service)
        self.assertEqual(service['restart'], 'unless-stopped')

    def test_other_services_untouched(self):
        text = render('sonarr.yaml')
        self.assertEqual(media.adapt_to_host('sonarr', text, gpu_present=False), text)


class TorrentPortTests(unittest.TestCase):
    def test_closed_by_default(self):
        self.assertIsNone(media.torrent_port({}))
        text = render('qbittorrent.yaml')
        self.assertEqual(media.adapt_to_host('qbittorrent', text, peer_port=None), text)

    def test_invalid_or_reserved_ports_refused(self):
        for bad in (80, 8080, 8443, 2283, 70000, '6881', True):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                media.torrent_port({'torrent_port': bad})

    @unittest.skipIf(yaml is None, NO_YAML)
    def test_opened_port_is_published_and_set_in_qbittorrent(self):
        text = media.adapt_to_host('qbittorrent', render('qbittorrent.yaml'), peer_port=51413)
        service = yaml.safe_load(text)['services']['qbittorrent']
        self.assertEqual(service['environment']['TORRENTING_PORT'], '51413')
        self.assertEqual(service['ports'], ['127.0.0.1:8080:8080', '51413:51413/tcp', '51413:51413/udp'])

    def test_any_earlier_variant_is_recognised_as_ours(self):
        base = render('qbittorrent.yaml')
        for port in (6881, 51413):
            opened = media.adapt_to_host('qbittorrent', base, peer_port=port)
            self.assertEqual(media.without_host_adaptations(opened), base)
        jellyfin = render('jellyfin.yaml')
        self.assertEqual(
            media.without_host_adaptations(jellyfin), media.adapt_to_host('jellyfin', jellyfin, gpu_present=False)
        )

    def test_acceptance_allows_only_the_configured_peer_port(self):
        import acceptance

        inspect = {'Config': {'Env': ['PUID=1000', 'TORRENTING_PORT=51413']}}
        self.assertEqual(acceptance.peer_port(inspect), 51413)
        config = {'media': {'torrent_port': 51413}}
        self.assertEqual(acceptance.peer_bindings(51413, config), {'51413/tcp', '51413/udp'})
        # Container claims a port the config did not choose: nothing is exempt.
        self.assertEqual(acceptance.peer_bindings(51413, {'media': {'torrent_port': None}}), set())
        self.assertEqual(acceptance.peer_bindings(None, config), set())


class MediaManifestRewriteTests(unittest.TestCase):
    """The media step replaces its own unedited manifests after a settings or timezone
    change, instead of failing every later setup run; a hand-edited one is left alone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / 'sonarr' / 'compose.yaml'
        self.dest.parent.mkdir()
        self.template = (ROOT / 'compose' / 'sonarr.yaml').read_text()

    def values(self, uid=1000, tz='UTC'):
        return ('/srv/nekoserver', '/mnt/nekoserver-media', uid, 1000, tz, '127.0.0.1')

    def test_a_written_manifest_is_replaced_after_a_settings_change(self):
        old = media.render(self.template, *self.values())
        self.dest.write_text(old)
        media.remember(self.dest, old)
        moved = ('/srv/neko-ssd', '/mnt/nekoserver-media', 1000, 1000, 'Asia/Jerusalem', '127.0.0.1')
        backup, current = media.replacement(self.dest, media.render(self.template, *moved))
        self.assertEqual((backup.parent, current), (self.dest.parent, old))
        self.assertRegex(backup.name, r'^compose\.before-\d+\.yaml$')

    def test_another_app_user_is_refused_with_what_to_do(self):
        for name in ('sonarr', 'seerr'):  # PUID/PGID and user:
            with self.subTest(name=name):
                template = (ROOT / 'compose' / f'{name}.yaml').read_text()
                old = media.render(template, *self.values())
                self.dest.write_text(old)
                media.remember(self.dest, old)
                values = self.values(uid=1500)
                new = media.render(template, *values)
                with self.assertRaisesRegex(
                    RuntimeError, 'as account 1500:1000, .* belong to 1000:1000.*Put .uid. and .gid. under .media.'
                ):
                    media.replacement(self.dest, new)

    def test_a_manifest_from_before_the_record_is_recognised_after_a_timezone_change(self):
        self.dest.write_text(media.render(self.template, *self.values()))
        new = media.render(self.template, *self.values(tz='Asia/Jerusalem'))
        self.assertIn('TZ: "Asia/Jerusalem"', new)
        self.assertTrue(media.replacement(self.dest, new))

    def test_a_hand_edited_manifest_is_left_alone(self):
        old = media.render(self.template, *self.values())
        media.remember(self.dest, old)
        self.dest.write_text(old.replace('restart: unless-stopped', 'restart: always'))
        values = self.values(tz='Asia/Jerusalem')
        new = media.render(self.template, *values)
        with self.assertRaisesRegex(RuntimeError, 'changed by hand.*rename that file'):
            media.replacement(self.dest, new)


class NotificationTopicTests(unittest.TestCase):
    """A topic set in my-config.json gets its token asked; a change of topic is confirmed
    instead of failing the step on every run."""

    NEW, OLD = 'https://ntfy.sh/new-topic', 'https://ntfy.sh/old-topic'

    def ctx(self, interactive):
        from types import SimpleNamespace

        return SimpleNamespace(apply=interactive, config={'guided_setup': {'enabled': True}})

    def switch(self, interactive, current, answers=('yes',)):
        from modules import notifications

        replies = iter(answers)
        with mock.patch('sys.stdin.isatty', return_value=interactive), mock.patch('builtins.print'):
            return notifications.switch(
                self.ctx(interactive),
                self.NEW,
                current,
                'tk_old',
                prompt=lambda _: next(replies),
                ask=lambda _: 'tk_new',
            )

    def test_a_first_topic_from_the_settings_gets_its_token(self):
        self.assertEqual(self.switch(True, ''), (self.NEW, 'tk_new'))
        self.assertEqual(self.switch(False, ''), (self.NEW, 'tk_old'))  # nobody to ask

    def test_a_change_of_topic_is_confirmed(self):
        self.assertEqual(self.switch(True, self.OLD, ('yes',)), (self.NEW, 'tk_new'))
        kept = self.switch(True, self.OLD, ('no',))
        self.assertEqual(kept['status'], 'needs_setup')
        self.assertIn('run setup again and answer yes when it asks', kept['reason'])
        self.assertNotIn('my-config.json', kept['reason'])  # never "edit the file"
        unattended = self.switch(False, self.OLD)
        self.assertEqual(unattended['status'], 'needs_setup')
        self.assertIn('--module notifications --apply', unattended['reason'])


class SourceWizardTests(unittest.TestCase):
    """A typed "yes" adds a source and copies it; it never silently counts as no."""

    def wizard(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location('source_wizard', ROOT / 'source-wizard.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def collect(self, answers):
        replies = iter(answers)
        with mock.patch('builtins.print'):
            return self.wizard().collect({}, lambda _: next(replies))['sources']

    def test_yes_is_yes(self):
        sources = self.collect(['yes', 'movies', 'local', 'Old films', '/mnt/old/films', 'YES', 'no'])
        self.assertEqual(
            sources,
            [
                {
                    'category': 'movies',
                    'type': 'local',
                    'name': 'Old films',
                    'path': '/mnt/old/films',
                    'copy_to_library': True,
                }
            ],
        )

    def test_an_unclear_answer_is_asked_again_and_enter_means_no(self):
        sources = self.collect(['sure', 'y', 'tv', 'local', 'Shows', '/mnt/shows', '', ''])
        self.assertEqual([s['copy_to_library'] for s in sources], [False])

    def test_ctrl_d_keeps_the_sources_added_so_far(self):
        def answers():
            yield from ['y', 'music', 'local', 'Songs', '/mnt/songs', 'n']
            raise EOFError

        replies = answers()
        with mock.patch('builtins.print'):
            sources = self.wizard().collect({}, lambda _: next(replies))['sources']
        self.assertEqual([s['name'] for s in sources], ['Songs'])

    def test_a_damaged_source_list_is_said_and_kept(self):
        """A damaged media-sources.json (not JSON, or "sources" not a list) says what to do
        and writes nothing, in the wizard and in the import: never a traceback."""
        with tempfile.TemporaryDirectory() as d:
            settings = Path(d) / 'settings.json'
            settings.write_text(json.dumps({**json.loads((ROOT / 'config.json').read_text()), 'data_mount': d}))
            target = Path(d) / 'media-sources.json'
            for damaged in ('{"sources": [', '{"sources": "abc"}', '{"sources": ["abc"]}'):
                target.write_text(damaged)
                argv = ['source-wizard.py', '--config', str(settings), '--output', str(target)]
                wizard = self.wizard()
                with (
                    mock.patch.object(sys, 'argv', argv),
                    mock.patch('builtins.input', return_value='no'),
                    mock.patch('builtins.print'),
                    self.assertRaises(SystemExit) as stopped,
                ):
                    wizard.main()
                self.assertIn('list of your media folders', str(stopped.exception.code))
                self.assertEqual(target.read_text(), damaged)
                import source_import

                error = io.StringIO()
                with mock.patch('sys.stderr', error):
                    code = source_import.main(['--config', str(settings), '--sources', str(target), '--selected-only'])
                self.assertEqual(code, 2)
                self.assertIn('list of your media folders', error.getvalue())

    def test_nothing_is_written_while_the_data_ssd_is_not_mounted(self):
        """With the SSD away its folder is a plain one on the system disk: the wizard stops
        before it writes config/media-sources.json (or the kept answer) there."""
        with tempfile.TemporaryDirectory() as d:
            settings = Path(d) / 'settings.json'
            settings.write_text(json.dumps({**json.loads((ROOT / 'config.json').read_text()), 'data_mount': d}))
            wizard = self.wizard()
            with (
                mock.patch.object(sys, 'argv', ['source-wizard.py', '--config', str(settings)]),
                mock.patch('builtins.input', return_value='no'),
                mock.patch('builtins.print'),
                self.assertRaises(SystemExit) as stopped,
            ):
                wizard.main()
            self.assertIn('the apps drive is not open at', str(stopped.exception.code))
            self.assertFalse((Path(d) / 'config').exists())


class AlreadyCopiedTests(unittest.TestCase):
    def test_another_file_of_the_same_size_and_date_is_not_the_copy(self):
        """A file in the library with its original's size and date is not "already copied"
        until its contents are compared; otherwise the source counts as imported and a later
        run skips it."""
        import source_import

        with tempfile.TemporaryDirectory() as d:
            film, copy = Path(d) / 'film.mkv', Path(d) / 'library.mkv'
            film.write_bytes(b'a' * 3_000_000)
            for other in (b'a' * 2_999_999 + b'b', b'b' + b'a' * 2_999_999, b'a' * 1_500_000 + b'b' + b'a' * 1_499_999):
                copy.write_bytes(other)
                os.utime(copy, ns=(film.stat().st_atime_ns, film.stat().st_mtime_ns))
                self.assertFalse(source_import.already_copied(film, copy))
            copy.write_bytes(film.read_bytes())
            os.utime(copy, ns=(film.stat().st_atime_ns, film.stat().st_mtime_ns))
            self.assertTrue(source_import.already_copied(film, copy))

    def test_a_source_changed_outside_the_compared_pieces_is_not_already_imported(self):
        """A film edited after its copy was made (a tag or subtitle track rewritten in the
        middle, its old date put back by the program) is not "already imported": comparing
        three 1 MiB pieces is not enough."""
        import source_import

        with tempfile.TemporaryDirectory() as d:
            film, copy = Path(d) / 'film.mkv', Path(d) / 'library.mkv'
            film.write_bytes(b'a' * 9_000_000)
            copy.write_bytes(film.read_bytes())
            os.utime(copy, ns=(film.stat().st_atime_ns, film.stat().st_mtime_ns))
            self.assertTrue(source_import.already_copied(film, copy))
            date = film.stat().st_mtime_ns
            time.sleep(0.01)  # the edit comes after the copy, as it does in real life
            with film.open('r+b') as edited:
                edited.seek(2_000_000)  # outside the start, middle and end pieces
                edited.write(b'b')
            os.utime(film, ns=(date, date))
            self.assertFalse(source_import.already_copied(film, copy, apply=True))

    def test_a_copy_damaged_outside_the_compared_pieces_is_not_already_imported(self):
        """A copy damaged on the library drive (a failing disk, a flipped bit) is copied again
        even when the source is untouched since. Damage leaves the copy's date and change time
        as they were: only reading it whole can see it."""
        import source_import

        with tempfile.TemporaryDirectory() as d:
            film, copy = Path(d) / 'film.mkv', Path(d) / 'library.mkv'
            film.write_bytes(b'a' * 9_000_000)
            copy.write_bytes(b'a' * 2_000_000 + b'b' + b'a' * 6_999_999)
            os.utime(copy, ns=(film.stat().st_atime_ns, film.stat().st_mtime_ns))
            # The copy was written last, as a copy made after its source is: the source
            # looks untouched since.
            self.assertGreater(copy.stat().st_ctime_ns, film.stat().st_ctime_ns)
            self.assertTrue(source_import.same_samples(film, copy, 9_000_000))
            self.assertFalse(source_import.already_copied(film, copy, apply=True))
            # A preview (a terabyte over a home network, three times before a copy is tried
            # again) takes the quick look alone; the copy itself reads both whole.
            self.assertTrue(source_import.already_copied(film, copy))


class RehearsalSqlTests(unittest.TestCase):
    def test_only_the_dumps_own_statement_is_swapped_never_saved_text(self):
        """The restore rehearsal replaces pg_dump's search_path statement only where pg_dump
        wrote it, never the same text inside a saved row (an album's description)."""
        import recovery_tools

        statement = recovery_tools.SEARCH_PATH_EMPTY
        dump = [
            statement + b'\n',
            b'COPY public.album (id, description) FROM stdin;\n',
            b'1\t' + statement + b'\n',
            statement + b'\n',  # a row that is that text alone
            b'\\.\n',
            b"INSERT INTO album VALUES (2, 'see " + statement.replace(b"'", b"''") + b"');\n",
            statement + b'\n',
        ]
        staged = list(recovery_tools.staged_sql(dump))
        self.assertEqual(staged[0], recovery_tools.SEARCH_PATH_PUBLIC + b'\n')
        self.assertEqual(staged[1:6], dump[1:6])
        self.assertEqual(staged[6], recovery_tools.SEARCH_PATH_PUBLIC + b'\n')


class SourceListPathTests(unittest.TestCase):
    def test_only_a_json_file_is_read_as_the_source_list(self):
        """source_import reads only a .json file named with --sources, by its real path: no
        path traversal from the command line."""
        import source_import

        with tempfile.TemporaryDirectory() as d:
            other = Path(d) / 'passwd'
            other.write_text('{"sources": []}')
            with self.assertRaises(ValueError) as caught:
                source_import.source_list(other)
            self.assertIn('must be a .json file', str(caught.exception))
            listed = Path(d) / 'media-sources.json'
            listed.write_text('{"sources": [{"name": "Films"}]}')
            self.assertEqual(source_import.source_list(listed), [{'name': 'Films'}])


class JellyfinLibraryLoginTests(unittest.TestCase):
    """A mistyped Jellyfin password is something to do again, not a failed step."""

    def test_a_refused_password_needs_setup(self):
        import media_libraries

        class Refusing:
            def __init__(self):
                self.headers = {}

            def call(self, endpoint, method='GET', payload=None):
                if endpoint == '/System/Info/Public':
                    return {'Id': 'server', 'StartupWizardCompleted': True}
                if endpoint == '/Users/AuthenticateByName':
                    raise media_libraries.AppHTTPError('jellyfin', 401)
                raise AssertionError(endpoint)

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            rows = media_libraries.configure(
                Path(d),
                Path(d),
                True,
                ('jellyfin',),
                factory=lambda app: Refusing(),
                username=lambda _: 'admin',
                password=lambda _: 'typo',
            )
        self.assertEqual([r['status'] for r in rows], ['needs_setup'])
        self.assertIn('did not accept that administrator username and password', rows[0]['reason'])


class ConnectorChoiceTests(unittest.TestCase):
    """The connector stopped by Ctrl+D is a step left, not a crash."""

    def test_ctrl_d_stops_the_connector_cleanly(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location('media_connect', ROOT / 'media-connect.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / 'config.json'
            config.write_text(json.dumps({'data_mount': d, 'media_mount': d, 'media': {'services': ['prowlarr']}}))
            with (
                mock.patch.object(module.os.path, 'ismount', return_value=True),
                mock.patch.object(module, 'configure_indexers', side_effect=EOFError),
                mock.patch('builtins.print') as shown,
            ):
                self.assertEqual(module.main(['--config', str(config), '--indexers']), 1)
        self.assertIn('indexers: incomplete (stopped)', str(shown.call_args_list))

    def test_the_full_setup_is_not_refused(self):
        import installer
        from config_checks import validate
        from modules import music

        config = json.loads((ROOT / 'config.json').read_text())
        config['media']['services'].remove('navidrome')
        plan = installer.ordered(installer.load_modules(ROOT / 'modules'), config['profiles']['full'])
        self.assertIn('music', plan)
        validate(config, plan)
        logged = []
        ctx = mock.Mock(config=config, apply=True, log=logged.append)
        self.assertIsNone(music.run(ctx))
        self.assertIn('Navidrome is not among your apps', logged[0])


class RecoveryCheckpointReasonTests(unittest.TestCase):
    def test_the_reason_is_shown(self):
        from modules import recovery_checkpoint

        logged = []
        ctx = mock.Mock(apply=True, config={}, log=logged.append)
        with mock.patch.object(recovery_checkpoint, 'checkpoint', side_effect=RuntimeError('Docker is not running')):
            result = recovery_checkpoint.run(ctx)
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('Docker is not running', result['reason'])
        self.assertIn('Docker is not running', logged[0])
        # The tool by its full path: its folder on the SSD is root's alone, so "cd" into it
        # fails for a normal user.
        self.assertIn('sudo python3 /srv/nekoserver/installer/releases/v', logged[0])


class ExistingDockerTests(unittest.TestCase):
    """Docker already used on this PC: a message that says what to do, never a move."""

    def test_another_data_root_points_to_the_guide(self):
        from modules import docker

        with tempfile.TemporaryDirectory() as d:
            daemon = Path(d) / 'daemon.json'
            daemon.write_text(json.dumps({'data-root': '/home/docker-data'}))
            target = Path('/srv/nekoserver/docker-engine')
            with self.assertRaisesRegex(RuntimeError, 'keeps its data in /home/docker-data.*STORAGE.md'):
                docker.prepare_daemon_config(daemon, target)
            self.assertEqual(json.loads(daemon.read_text()), {'data-root': '/home/docker-data'})  # untouched
        self.assertIn('## If Docker is already used on the server', (ROOT / 'STORAGE.md').read_text())

    def test_an_earlier_installs_store_after_a_reinstall_points_to_reattach(self):
        from modules import docker

        with tempfile.TemporaryDirectory() as d:
            ssd = Path(d)
            (ssd / 'docker-engine/overlay2').mkdir(parents=True)
            default = ssd / 'var-lib-docker'  # this PC's own Docker store: empty, as after a reinstall
            with mock.patch.object(
                docker, 'Path', side_effect=lambda p: default if p == '/var/lib/docker' else Path(p)
            ):
                with self.assertRaisesRegex(
                    RuntimeError,
                    'already holds Docker data that this setup did not make. Setup never takes over or deletes',
                ):
                    docker.check_existing_docker(ssd / 'docker-engine')
                (ssd / 'installer').mkdir()
                (ssd / 'installer/host-checkpoint.json').write_text('{}')
                with self.assertRaisesRegex(
                    RuntimeError, r'earlier NekoServer install.*RECOVERY\.md.*recover\.py reattach'
                ):
                    docker.check_existing_docker(ssd / 'docker-engine')
        self.assertIn('## Replace the OS and reattach the existing store', (ROOT / 'RECOVERY.md').read_text())

    def test_a_docker_with_nothing_in_it_is_taken_over_one_with_something_is_not(self):
        # Docker makes its folder tree on its first start: an empty tree (the package just
        # installed, or NekoServer uninstalled) is not "Docker already used on this PC".
        from modules import docker

        with tempfile.TemporaryDirectory() as d:
            default = Path(d) / 'var-lib-docker'
            for sub in ('containers', 'volumes', 'image/overlay2/imagedb/content/sha256', 'network', 'overlay2', 'tmp'):
                (default / sub).mkdir(parents=True)
            (default / 'volumes/metadata.db').write_bytes(b'')
            (default / 'volumes/backingFsBlockDev').write_bytes(b'')
            self.assertFalse(docker.store_in_use(default))
            with mock.patch.object(
                docker, 'Path', side_effect=lambda p: default if p == '/var/lib/docker' else Path(p)
            ):
                docker.check_existing_docker(Path(d) / 'docker-engine')  # no complaint
            (default / 'containers/0123abcd').mkdir()
            self.assertTrue(docker.store_in_use(default))
            with mock.patch.object(
                docker, 'Path', side_effect=lambda p: default if p == '/var/lib/docker' else Path(p)
            ):
                with self.assertRaisesRegex(RuntimeError, 'keeps its data in'):
                    docker.check_existing_docker(Path(d) / 'docker-engine')
        # A running Docker: by its own count.
        answers = {
            ('docker', 'info', '--format', '{{.Containers}} {{.Images}}'): '0 0',
            ('docker', 'volume', 'ls', '-q'): '',
        }
        self.assertFalse(docker.active_store_in_use(call=lambda argv, timeout=120: answers[tuple(argv)]))
        answers[('docker', 'volume', 'ls', '-q')] = 'myvolume'
        self.assertTrue(docker.active_store_in_use(call=lambda argv, timeout=120: answers[tuple(argv)]))
        answers[('docker', 'volume', 'ls', '-q')] = ''
        answers[('docker', 'info', '--format', '{{.Containers}} {{.Images}}')] = '0 3'
        self.assertTrue(docker.active_store_in_use(call=lambda argv, timeout=120: answers[tuple(argv)]))

    def test_a_reinstalled_linux_may_bring_a_newer_docker_never_an_older_one(self):
        import recovery_tools

        ok = recovery_tools.docker_new_enough
        self.assertTrue(ok('Docker version 29.9.2, build a82e528', '29.9.2'))
        self.assertTrue(ok('Docker version 30.1.0, build 1234567', '29.9.2'))
        self.assertTrue(ok('Docker version 29.10.0, build 1234567', '29.9.2'))  # 10 > 9, not text order
        self.assertTrue(ok('30.1.0', '29.9.2'))  # the running daemon's own answer
        self.assertFalse(ok('Docker version 29.8.5, build 1234567', '29.9.2'))
        self.assertFalse(ok('Docker version 28.0.0, build 1234567', '29.9.2'))
        self.assertTrue(ok('Docker version 26.1.5+dfsg1, build a72d7cd', '26.1.5+dfsg1'))  # Debian's own package
        self.assertTrue(ok('Docker version dev, build x', 'dev'))
        self.assertFalse(ok('Docker version dev, build x', '29.9.2'))
        # A version that can't be read must match exactly.
        self.assertFalse(ok('', '29.9.2'))

    def test_the_checkpoint_takes_a_docker_version_with_a_package_suffix(self):
        # openSUSE's Docker says "29.7.2_ce": it is a version, or the recovery checkpoint
        # would stay under "Still needs you" for good.
        import recovery_tools

        config = {
            'data_mount': '/srv/nekoserver',
            'media_mount': '/mnt/nekoserver-media',
            'storage': {'data_ssd': {'uuid': 'a'}, 'media_hdd': {'uuid': 'b'}},
            'media': {'uid': 1000, 'gid': 1000},
        }

        def info(version):
            return {
                'ServerVersion': version,
                'DockerRootDir': '/srv/nekoserver/docker-engine',
                'Driver': 'overlay2',
                'DriverStatus': [['Backing Filesystem', 'extfs']],
            }

        with (
            mock.patch.object(recovery_tools, 'mounts'),
            mock.patch.object(recovery_tools, 'json_command', return_value=info('29.7.2_ce')),
        ):
            self.assertEqual(recovery_tools.checkpoint(config)['docker_version'], '29.7.2_ce')
        with (
            mock.patch.object(recovery_tools, 'mounts'),
            mock.patch.object(recovery_tools, 'json_command', return_value=info('unknown')),
        ):
            with self.assertRaisesRegex(
                RuntimeError, r'overlay2 Docker on the apps drive only \(found: driver overlay2.*version unknown\)'
            ):
                recovery_tools.checkpoint(config)


class BrowserLaunchTests(unittest.TestCase):
    """Opening a setup page never installs a browser (Firefox on Ubuntu is a snap)."""

    def test_xdg_open_is_used_and_nothing_is_installed(self):
        import guided_setup

        ctx = mock.Mock(apply=True, config={})
        which = {'xdg-open': '/usr/bin/xdg-open'}.get  # Chromium user: no firefox binary
        child = mock.Mock()
        child.wait.return_value = 0
        with (
            mock.patch.object(guided_setup, 'interactive', return_value=True),
            mock.patch.object(guided_setup, 'desktop_command', side_effect=lambda config, argv: argv),
            mock.patch.object(guided_setup.shutil, 'which', side_effect=which),
            mock.patch.object(guided_setup.host, 'current') as family,
            mock.patch.object(guided_setup.subprocess, 'Popen', return_value=child) as started,
        ):
            self.assertTrue(guided_setup.launch(ctx, 'https://login.tailscale.com/a/1'))
        family.assert_not_called()
        self.assertEqual(started.call_args[0][0], ['/usr/bin/xdg-open', 'https://login.tailscale.com/a/1'])


class GatewayCommandReasonTests(unittest.TestCase):
    def test_a_failed_command_says_what_and_why(self):
        import gateway_tools

        failed = mock.Mock(returncode=1, stdout='', stderr='warning: x\nserve config denied: HTTPS not enabled\n')
        with (
            mock.patch.object(gateway_tools.subprocess, 'run', return_value=failed),
            self.assertRaisesRegex(
                RuntimeError, r'tailscale serve\..* tailscale said: serve config denied: HTTPS not enabled'
            ),
        ):
            gateway_tools.command(['tailscale', 'serve', '--bg', '--https=8443', 'off'])


class TailscaleStartReasonTests(unittest.TestCase):
    def test_the_service_error_is_shown(self):
        from modules import tailscale

        failed = mock.Mock(
            returncode=1, stdout='', stderr='Failed to enable unit: Unit file tailscaled.service does not exist.\n'
        )
        with (
            mock.patch.object(tailscale.subprocess, 'run', return_value=failed),
            self.assertRaisesRegex(
                RuntimeError, 'systemctl enable --now tailscaled.service failed: Failed to enable unit'
            ),
        ):
            tailscale.run_cmd(['systemctl', 'enable', '--now', 'tailscaled.service'])

    def test_the_sign_in_link_is_taken_from_the_status_when_the_cli_gave_up_first(self):
        # The control server answered after tailscale up's own timeout; the daemon
        # keeps the flow and its status names the link, so the person still gets it.
        from modules import tailscale

        link = 'https://login.tailscale.com/a/g17550712efaf1e2a'
        gave_up = mock.Mock(returncode=1, stdout='{"BackendState":"NoState"}\n', stderr='timeout waiting\n')
        status = mock.Mock(returncode=0, stdout=json.dumps({'BackendState': 'NeedsLogin', 'AuthURL': link}))
        nothing_yet = mock.Mock(returncode=0, stdout='{"BackendState":"NoState"}')
        with mock.patch.object(tailscale.subprocess, 'run', side_effect=[nothing_yet, gave_up, status]) as run:
            self.assertEqual(tailscale.login_targets(), [('url', link)])
        # The status first (a link already there is used without asking again),
        # then tailscale up, then the status once more.
        self.assertEqual(run.call_args_list[0][0][0], ['tailscale', 'status', '--json'])
        self.assertEqual(run.call_args_list[1][0][0][:3], ['tailscale', 'up', '--json'])
        self.assertEqual(run.call_args_list[2][0][0], ['tailscale', 'status', '--json'])

    def test_a_link_tailscale_already_holds_is_used_without_asking_again(self):
        # "Not yet" must not run tailscale up again: that is up to 45 silent seconds each time.
        from modules import tailscale

        link = 'https://login.tailscale.com/a/g17550712efaf1e2a'
        status = mock.Mock(returncode=0, stdout=json.dumps({'BackendState': 'NeedsLogin', 'AuthURL': link}))
        with mock.patch.object(tailscale.subprocess, 'run', return_value=status) as run:
            self.assertEqual(tailscale.login_targets(), [('url', link)])
        self.assertEqual([call[0][0][1] for call in run.call_args_list], ['status'])

    def test_a_link_from_tailscale_up_itself_is_used_at_once(self):
        from modules import tailscale

        link = 'https://login.tailscale.com/a/1d88c76401334e'
        printed = '{"BackendState":"NoState"}\n{"BackendState":"NeedsLogin","AuthURL":"%s"}\n' % link
        nothing_yet = mock.Mock(returncode=0, stdout='{"BackendState":"NoState"}')
        with mock.patch.object(
            tailscale.subprocess, 'run', side_effect=[nothing_yet, mock.Mock(returncode=1, stdout=printed)]
        ) as run:
            self.assertEqual(tailscale.login_targets(), [('url', link)])
        self.assertEqual(run.call_count, 2)  # the status (no link yet), then tailscale up
        # Only Tailscale's own sign-in host is trusted as a link.
        self.assertEqual(tailscale.login_url_in('{"AuthURL":"https://evil.example/a/1"}'), '')


class OldReleaseCleanupTests(unittest.TestCase):
    """Each release deploys its own runtime copies; earlier ones are removed once no
    service uses them. The current release and anything still referenced stay."""

    def test_unused_copies_and_old_bundles_go(self):
        import native_runtime

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            lib, units, data = root / 'lib', root / 'units', root / 'ssd'
            for home in ('nekoserver-dashboard', 'nekoserver-os'):
                for version in ('v0.28.8', 'v0.28.9', 'v' + neko_common.VERSION):
                    (lib / home / version).mkdir(parents=True)
                    (lib / home / version / 'nekoserver-runtime').write_bytes(b'x')
            for version in ('v0.28.7', 'v0.28.8', 'v0.28.9', 'v' + neko_common.VERSION):
                (data / 'installer/runtime' / version).mkdir(parents=True)
                (data / 'installer/guards' / version).mkdir(parents=True)
                (data / 'installer/releases' / version).mkdir(parents=True)
            (data / 'installer/releases/notes').mkdir()
            units.mkdir()
            # The heartbeat's service still runs 0.28.9's copy, so that copy stays.
            (units / 'nekoserver-heartbeat.service').write_text(
                f'ExecStart={lib}/nekoserver-os/v0.28.9/nekoserver-runtime heartbeat\n'
            )
            logged = []
            removed = native_runtime.retire_old(data, logged.append, lib=lib, units=units)
            self.assertEqual(
                sorted(p.name for p in removed if 'nekoserver-dashboard' in str(p)), ['v0.28.8', 'v0.28.9']
            )
            self.assertEqual(sorted(p.name for p in removed if 'nekoserver-os' in str(p)), ['v0.28.8'])  # 0.28.9 in use
            self.assertTrue((lib / 'nekoserver-os/v0.28.9').is_dir())
            self.assertTrue((lib / 'nekoserver-dashboard' / ('v' + neko_common.VERSION)).is_dir())
            for home in ('installer/runtime', 'installer/guards'):
                self.assertEqual(sorted(p.name for p in (data / home).iterdir()), ['v' + neko_common.VERSION])
            self.assertEqual(
                sorted(p.name for p in (data / 'installer/releases').iterdir()),
                sorted(['notes', 'v0.28.9', 'v' + neko_common.VERSION]),
            )
            self.assertIn('earlier NekoServer releases', logged[0])
            # Nothing more to do the second time.
            self.assertEqual(native_runtime.retire_old(data, logged.append, lib=lib, units=units), [])

    def test_the_docker_start_guard_named_in_a_drop_in_stays(self):
        # A setup run without the Docker step (only the shared folders, say) after a new
        # release was downloaded: docker.service.d still names the previous release's guard,
        # and Docker does not start without it.
        import native_runtime

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            lib, units, data = root / 'lib', root / 'units', root / 'ssd'
            for version in ('v0.28.9', 'v' + neko_common.VERSION):
                (data / 'installer/guards' / version).mkdir(parents=True)
            (units / 'docker.service.d').mkdir(parents=True)
            (units / 'docker.service.d/10-nekoserver-storage.conf').write_text(
                f'[Service]\nExecStartPre={data}/installer/guards/v0.28.9/nekoserver-runtime storage-guard\n'
            )
            self.assertEqual(native_runtime.retire_old(data, lambda m: None, lib=lib, units=units), [])
            self.assertTrue((data / 'installer/guards/v0.28.9').is_dir())

    def test_versions_sort_by_number_not_text(self):
        import native_runtime

        self.assertLess(native_runtime.release_number('v0.28.9'), native_runtime.release_number('v0.28.11'))
        self.assertIsNone(native_runtime.release_number('notes'))


class TvUserTests(unittest.TestCase):
    """The TV stays set up for the first person, whoever runs setup later."""

    def test_the_report_decides_on_later_runs(self):
        from modules import tv

        with tempfile.TemporaryDirectory() as d:
            config = {'data_mount': d, 'tv': {'user': 'auto'}}
            self.assertIsNone(tv.previous_user(config))
            (Path(d) / 'reports').mkdir()
            (Path(d) / tv.REPORT).write_text(json.dumps({'user': 'neko', 'checks': []}))
            self.assertEqual(tv.previous_user(config), 'neko')
            (Path(d) / tv.REPORT).write_text(json.dumps({'user': '../root'}))
            self.assertIsNone(tv.previous_user(config))
            self.assertIsNone(tv.previous_user({**config, 'data_mount': d + '/missing'}))

    def test_an_account_that_does_not_exist_is_a_plain_message(self):
        """A typo in tv.user, or the account the report names deleted since: what to
        set, not Python's "getpwnam(): name not found" (a KeyError the step showed)."""
        from modules import tv

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'reports').mkdir()
            (Path(d) / tv.REPORT).write_text(json.dumps({'user': 'nekogone', 'checks': []}))
            for config in ({'tv': {'user': 'nekotypo'}}, {'data_mount': d, 'tv': {'user': 'auto'}}):
                with self.assertRaises(RuntimeError) as caught:
                    tv.desktop_user(config)
                self.assertIn('no account', str(caught.exception))
                self.assertIn('"user" in "tv"', str(caught.exception))
                self.assertNotIn('getpwnam', str(caught.exception))


class SetupDownloadTests(unittest.TestCase):
    """A download setup needs (Immich's or Nextcloud's release, Immich's compose file)
    fails with a plain reason, not "<urlopen error ...>"."""

    def failing(self, error):
        def opener(request, timeout=0):
            raise error

        return opener

    def test_offline_limited_and_gone(self):
        import urllib.error

        api = 'https://api.github.com/repos/immich-app/immich/releases/latest'
        offline = self.failing(urllib.error.URLError('Temporary failure in name resolution'))
        with self.assertRaisesRegex(
            RuntimeError,
            'Finding the current Immich release did not work: .*connected to the internet.*Temporary failure',
        ):
            neko_common.fetch(api, 'Finding the current Immich release', 1000, opener=offline)
        limited = self.failing(urllib.error.HTTPError(api, 403, 'rate limit exceeded', {}, io.BytesIO()))
        with self.assertRaisesRegex(RuntimeError, 'GitHub limits how often.*Wait an hour'):
            neko_common.fetch(api, 'Finding the current Immich release', 1000, opener=limited)
        gone = 'https://github.com/immich-app/immich/releases/download/v9.9.9/docker-compose.yml'
        missing = self.failing(urllib.error.HTTPError(gone, 404, 'Not Found', {}, io.BytesIO()))
        with self.assertRaisesRegex(RuntimeError, r'answered with an error \(HTTP 404\)'):
            neko_common.fetch(gone, 'Downloading Immich v9.9.9\'s compose file', 1000, opener=missing)

    def test_a_limited_api_finds_the_latest_release_on_the_web_page(self):
        import urllib.error

        from modules import nextcloud, photos

        def opener(request, timeout=0):
            if 'api.github.com' in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 403, 'rate limit exceeded', {}, io.BytesIO())
            self.assertEqual(request.get_method(), 'HEAD')
            project = request.full_url.split('github.com/')[1].split('/releases')[0]
            landed = mock.MagicMock()
            tag = 'v3.0.3' if project == 'immich-app/immich' else 'v32.0.3'
            landed.__enter__.return_value.geturl.return_value = f'https://github.com/{project}/releases/tag/{tag}'
            return landed

        self.assertEqual(photos.resolve_immich_version('auto', opener), 'v3.0.3')
        with mock.patch('urllib.request.urlopen', opener):
            self.assertEqual(nextcloud.resolve_image('auto'), 'nextcloud:32-apache')

    def test_a_good_answer_is_returned_with_a_user_agent(self):
        seen = []

        def opener(request, timeout=0):
            seen.append(request.get_header('User-agent'))
            return io.BytesIO(b'{"tag_name": "v1.2.3"}')  # read as a web answer is: once, then nothing

        self.assertEqual(
            neko_common.fetch('https://api.github.com/x', 'x', 100, opener=opener), b'{"tag_name": "v1.2.3"}'
        )
        self.assertEqual(seen, ['NekoServer-installer'])


class AccountSetupReasonTests(unittest.TestCase):
    """An app login that could not be verified says why (never the password)."""

    def test_the_reason_is_in_the_log(self):
        import account_setup

        class Client:
            def __init__(self):
                self.headers = {}

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'planned', 'allow_create': False}
        logged = []
        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update'),
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait', side_effect=account_setup.HTTPFailure(503)),
        ):
            pending = account_setup.provision(
                {'data_mount': '/srv/x'}, ['jellyfin'], output=logged.append, client_factory=lambda app: Client()
            )
        self.assertEqual(pending, ['jellyfin'])
        # Said as what it is (the app is not ready), with the answer's number kept.
        self.assertIn(
            'Jellyfin administrator: login details not verified: it stopped answering half way through', logged[-1]
        )
        self.assertIn('(HTTP 503: it may be starting again', logged[-1])
        self.assertNotIn('hunter2', ' '.join(logged))

    def test_an_app_that_restarts_part_way_through_is_waited_for_and_tried_again(self):
        """Jellyfin answered, then restarted in the middle of its step (an upgrade restarts
        it): it is waited for again and tried again, not left "needs setup"."""
        import account_setup

        class Client:
            def __init__(self):
                self.headers = {}

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'verified', 'allow_create': False}
        # No answer, or the app's own error while it is busy: each is said as what it is.
        for code, said in ((0, 'it stopped answering half way through'), (500, 'it answered with a server error')):
            answers = iter([account_setup.HTTPFailure(code), 'verified again'])

            def step(*args, **kwargs):
                answer = next(answers)
                if isinstance(answer, Exception):
                    raise answer
                return None

            logged, waited = [], []
            with (
                mock.patch.object(account_setup.store, 'get', return_value=entry),
                mock.patch.object(account_setup.store, 'update'),
                mock.patch.object(account_setup, 'verify_project'),
                mock.patch.object(account_setup, 'wait', side_effect=lambda *a: waited.append(a[0])),
                mock.patch.object(account_setup, 'account_step', side_effect=step),
            ):
                pending = account_setup.provision(
                    {'data_mount': '/srv/x'}, ['jellyfin'], output=logged.append, client_factory=lambda app: Client()
                )
            self.assertEqual(pending, [])
            self.assertEqual(waited, ['jellyfin', 'jellyfin'])  # waited for before each try
            self.assertIn(f'Jellyfin administrator: {said}. Waiting for it, then trying again.', logged)
            self.assertEqual(logged[-1], 'Jellyfin administrator: login details verified')

    def test_an_app_docker_says_is_not_running_while_it_restarts_is_waited_for(self):
        """Jellyfin answered 503 part-way through, then for a moment Docker listed no running
        container (it is mid-restart): the next try waits for it to run again, then verifies."""
        import account_setup

        class Client:
            def __init__(self):
                self.headers = {}

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'verified', 'allow_create': False}
        steps = iter([account_setup.HTTPFailure(503), None])
        found = iter([None, account_setup.NotRunning('Jellyfin is not running'), None])

        def step(*args, **kwargs):
            answer = next(steps)
            if answer:
                raise answer

        def verify(*args, **kwargs):
            answer = next(found)
            if answer:
                raise answer
            return 8096

        logged, looked = [], []
        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update'),
            mock.patch.object(account_setup, 'verify_project', side_effect=verify),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup, 'account_step', side_effect=step),
            mock.patch.object(account_setup.time, 'sleep', side_effect=looked.append),
        ):
            pending = account_setup.provision(
                {'data_mount': '/srv/x'}, ['jellyfin'], output=logged.append, client_factory=lambda app: Client()
            )
        self.assertEqual(pending, [])
        self.assertEqual(looked, [account_setup.RESTART_LOOK])  # looked for again once
        self.assertEqual(logged[-1], 'Jellyfin administrator: login details verified')

    def test_an_app_not_running_on_the_first_try_is_said_not_waited_for(self):
        import account_setup

        class Client:
            def __init__(self):
                self.headers = {}

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'verified', 'allow_create': False}
        looks, logged = [], []

        def verify(*args, **kwargs):
            looks.append(1)
            raise account_setup.NotRunning('Jellyfin is not running: the step that starts it did not finish')

        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update'),
            mock.patch.object(account_setup, 'verify_project', side_effect=verify),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup.time, 'sleep', side_effect=AssertionError('waited')),
        ):
            pending = account_setup.provision(
                {'data_mount': '/srv/x'}, ['jellyfin'], output=logged.append, client_factory=lambda app: Client()
            )
        self.assertEqual(pending, ['jellyfin'])
        self.assertEqual(len(looks), 1)
        self.assertIn('is not running', logged[-1])

    def test_a_refused_login_is_not_tried_again(self):
        """A wrong password is an answer, not a restart: it is said at once, tried only once."""
        import account_setup

        class Client:
            def __init__(self):
                self.headers = {}

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'verified', 'allow_create': False}
        tries = []

        def step(*args, **kwargs):
            tries.append(1)
            raise account_setup.HTTPFailure(401)

        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update'),
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup, 'account_step', side_effect=step),
        ):
            pending = account_setup.provision(
                {'data_mount': '/srv/x'}, ['jellyfin'], output=lambda line: None, client_factory=lambda app: Client()
            )
        self.assertEqual(pending, ['jellyfin'])
        self.assertEqual(len(tries), 1)

    def test_a_reply_of_another_shape_is_not_verified_and_said_in_words(self):
        import account_setup

        class Client:
            headers = {}

            def call(self, *args, **kwargs):
                return ['not', 'a', 'record']  # where Navidrome answers a sign-in with a record

            def close(self):
                pass

        entry = {'username': 'admin', 'password': 'hunter2hunter2', 'state': 'planned', 'allow_create': False}
        logged, updates = [], []
        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update', side_effect=lambda *a, **k: updates.append(k)),
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait'),
        ):
            pending = account_setup.provision(
                {'data_mount': '/srv/x'}, ['navidrome'], output=logged.append, client_factory=lambda app: Client()
            )
        self.assertEqual(pending, ['navidrome'])
        self.assertEqual(updates[-1], {'state': 'needs_setup'})
        self.assertIn('login details not verified: the app answered in a form setup does not know', logged[-1])
        self.assertNotIn('hunter2', ' '.join(logged))


class PortClashTests(unittest.TestCase):
    """Another program on an app's port (a Jellyfin installed beside NekoServer's, say):
    setup names it before Docker fails with a networking error."""

    def setUp(self):
        import socket

        self.holder = socket.socket()
        self.addCleanup(self.holder.close)
        self.holder.bind(('127.0.0.1', 0))
        self.holder.listen()
        self.port = self.holder.getsockname()[1]
        self.config = {
            'services': {
                'jellyfin': {
                    'image': 'jellyfin/jellyfin:10',
                    'ports': [
                        {
                            'mode': 'ingress',
                            'host_ip': '127.0.0.1',
                            'target': 8096,
                            'published': str(self.port),
                            'protocol': 'tcp',
                        }
                    ],
                }
            }
        }

    def compose(self, ps=''):
        calls = []

        def run(argv, timeout, what):
            if argv[-3:] == ['config', '--format', 'json']:
                return mock.Mock(stdout=json.dumps(self.config))
            if argv[-3:] == ['ps', '--format', 'json']:
                return mock.Mock(stdout=ps)
            calls.append(argv[argv.index('compose') + 5 :])
            return mock.Mock(stdout='')

        real_run = subprocess.run

        def system(argv, **kwargs):  # the image is on this PC; the port check is real
            if argv[1:3] == ['image', 'inspect']:
                return mock.Mock(returncode=0)
            return real_run(argv, **kwargs)

        with (
            mock.patch.object(neko_common, 'checked_run', side_effect=run),
            mock.patch.object(neko_common.subprocess, 'run', side_effect=system),
        ):
            neko_common.compose_up(['docker', 'compose', '-p', 'neko-jellyfin', '-f', 'c.yaml'], 'jellyfin')
        return calls

    def test_a_program_on_the_port_is_named_and_nothing_starts(self):
        with self.assertRaises(RuntimeError) as caught:
            self.compose()
        message = str(caught.exception)
        self.assertIn(f'jellyfin cannot start: port {self.port} (127.0.0.1) is in use by ', message)
        self.assertIn('stop that program', message)

    def test_the_apps_own_running_container_holds_its_port(self):
        for ps in (
            '[{"Service": "jellyfin", "State": "running"}]',  # an older Compose
            '{"Service": "jellyfin", "State": "running"}\n',
        ):  # a newer one
            with self.subTest(ps=ps):
                # Running and on this PC already: started again as it is, not updated.
                self.assertEqual(self.compose(ps), [['up', '-d']])

    def test_a_port_moved_to_another_of_the_apps_services_is_still_its_own(self):
        # A new release publishes the port on another service (Family Nest's moved from
        # rest-server to its Tailscale container): the old container still holds it.
        ps = json.dumps(
            {
                'Service': 'old-part',
                'State': 'running',
                'Publishers': [{'URL': '127.0.0.1', 'PublishedPort': self.port}],
            }
        )
        self.assertEqual(self.compose(ps + '\n'), [['up', '-d']])
        # A port the app's containers do not publish is still another program's.
        other = json.dumps({'Service': 'old-part', 'State': 'running', 'Publishers': [{'PublishedPort': 1}]})
        with self.assertRaises(RuntimeError):
            self.compose(other + '\n')

    def test_another_docker_container_on_the_port_is_named(self):
        def run(argv, **kwargs):
            if argv[0] == 'ss':
                return mock.Mock(
                    stdout=f'LISTEN 0 4096 127.0.0.1:{self.port} 0.0.0.0:* users:(("docker-proxy",pid=4242,fd=7))\n'
                )
            return mock.Mock(stdout='my-old-jellyfin\n')

        with mock.patch.object(neko_common.subprocess, 'run', side_effect=run):
            self.assertEqual(neko_common.port_holder(self.port), 'the Docker container my-old-jellyfin')

    def test_a_free_port_is_free(self):
        self.holder.close()
        self.assertFalse(neko_common.port_taken('127.0.0.1', self.port))

    def test_a_container_left_without_its_network_is_recreated(self):
        # After a start that failed on a port in use, Docker can start Jellyfin with no
        # network at all: it runs, but nothing can reach it.
        self.holder.close()
        ps = '{"Service": "jellyfin", "State": "running", "ID": "9d7d354bcebf"}\n'
        logged = []

        def run(argv, timeout, what):
            if argv[-3:] == ['config', '--format', 'json']:
                return mock.Mock(stdout=json.dumps(self.config))
            if argv[-3:] == ['ps', '--format', 'json']:
                return mock.Mock(stdout=ps)
            calls.append(argv[argv.index('compose') + 5 :])
            return mock.Mock(stdout='')

        calls = []
        networks = mock.Mock(returncode=0, stdout='0 bridge\n')
        with (
            mock.patch.object(neko_common, 'checked_run', side_effect=run),
            mock.patch.object(neko_common.subprocess, 'run', return_value=networks) as inspect,
        ):
            neko_common.compose_up(
                ['docker', 'compose', '-p', 'neko-jellyfin', '-f', 'c.yaml'], 'jellyfin', logged.append
            )
        self.assertEqual(calls[-1], ['up', '-d', '--force-recreate', '--no-deps', 'jellyfin'])
        self.assertIn('jellyfin was running without its network', logged[-1])
        self.assertEqual(
            inspect.call_args[0][0][-3:],
            ['--format', '{{len .NetworkSettings.Networks}} {{.HostConfig.NetworkMode}}', '9d7d354bcebf'],
        )
        # With its network, nothing is recreated; nor in another container's network (qBittorrent
        # behind the download VPN runs in gluetun's).
        for shown in ('1 bridge\n', '0 container:4f1c2a\n'):
            calls.clear()
            networks.stdout = shown
            with (
                mock.patch.object(neko_common, 'checked_run', side_effect=run),
                mock.patch.object(neko_common.subprocess, 'run', return_value=networks),
            ):
                neko_common.compose_up(['docker', 'compose', '-p', 'neko-jellyfin', '-f', 'c.yaml'], 'jellyfin')
            self.assertEqual(calls, [['up', '-d']], shown)


class DamagedImageTests(unittest.TestCase):
    """A power loss during the download can leave an image listed as complete while the
    files of its last layer are lost: the container then restarts for ever with "exec /init:
    exec format error". compose_up notices, downloads the image anew and starts the app again."""

    def compose(self, states, logs='exec /init: exec format error', fail_twice=False):
        """compose_up against a fake docker whose `ps` answers `states` in turn (lists of
        (service, state)); every other command is recorded. Returns the recorded calls."""
        calls = []
        shown = iter(states)

        def run(argv, timeout, what):
            if argv[-3:] == ['config', '--format', 'json']:
                return mock.Mock(
                    stdout=json.dumps({'services': {'jellyfin': {'image': 'lscr.io/linuxserver/jellyfin:latest'}}})
                )
            if argv[-3:] == ['ps', '--format', 'json']:
                rows = next(shown)
                return mock.Mock(
                    stdout='\n'.join(json.dumps({'Service': s, 'State': st, 'ID': 'c1'}) for s, st in rows)
                )
            calls.append(argv[argv.index('compose') + 5 :] if 'compose' in argv else argv)
            return mock.Mock(stdout='')

        def docker(argv, **kwargs):
            if argv[1] == 'logs':
                return mock.Mock(returncode=0, stdout='', stderr=logs)
            return mock.Mock(returncode=0, stdout='1')  # image present; network there

        said = []
        with (
            mock.patch.object(neko_common, 'checked_run', side_effect=run),
            mock.patch.object(neko_common.subprocess, 'run', side_effect=docker),
            mock.patch.object(
                neko_common, 'pull_images', side_effect=lambda argv, what, log=None: calls.append(argv[-3:])
            ),
            mock.patch.object(neko_common.time, 'sleep'),
        ):
            neko_common.compose_up(
                ['docker', 'compose', '-p', 'neko-jellyfin', '-f', 'c.yaml'], 'jellyfin', said.append
            )
        return calls, said

    def test_a_container_that_cannot_run_its_program_gets_its_image_downloaded_again(self):
        running, broken = [('jellyfin', 'running')], [('jellyfin', 'restarting')]
        # ps is asked after the start (the network check), then for the damaged look, and
        # once more after the new start.
        calls, said = self.compose([broken, broken, running])
        self.assertEqual(
            calls,
            [
                ['up', '-d'],
                ['rm', '-sf', 'jellyfin'],
                ['docker', 'image', 'rm', '-f', 'lscr.io/linuxserver/jellyfin:latest'],
                ['pull', '--quiet', 'jellyfin'],
                ['up', '-d', '--force-recreate', '--no-deps', 'jellyfin'],
            ],
        )
        self.assertEqual(len(said), 1)
        self.assertIn('jellyfin cannot start because its downloaded image is damaged', said[0])
        self.assertIn('downloading it again', said[0])

    def test_a_running_app_costs_no_extra_look(self):
        calls, said = self.compose([[('jellyfin', 'running')]] * 3)
        self.assertEqual(calls, [['up', '-d']])
        self.assertEqual(said, [])

    def test_a_container_still_starting_is_given_a_moment(self):
        # Not running yet, nothing said in its log: looked at once more, then left alone.
        created = [('jellyfin', 'created')]
        calls, said = self.compose([created, created, created, [('jellyfin', 'running')]], logs='')
        self.assertEqual(calls, [['up', '-d']])
        self.assertEqual(said, [])

    def test_an_image_still_broken_after_the_new_download_fails_the_step_in_plain_words(self):
        broken = [('jellyfin', 'restarting')]
        with self.assertRaises(RuntimeError) as caught:
            self.compose([broken, broken, broken, broken])
        self.assertIn(
            'jellyfin (exec /init: exec format error) still cannot start after its image was downloaded again',
            str(caught.exception),
        )
        self.assertIn('Check the drive the images are on', str(caught.exception))

    def test_other_reasons_for_a_stopped_container_are_not_taken_for_a_damaged_image(self):
        exited = [('jellyfin', 'exited')]
        calls, said = self.compose([exited] * 4, logs='Fatal: config file not found')
        self.assertEqual(calls, [['up', '-d']])
        self.assertEqual(said, [])


class ImageDownloadTests(unittest.TestCase):
    """Images are downloaded before an app is started, with hours for a slow connection."""

    def compose(self, config, missing=()):
        """compose_up against a fake docker: records the pull and up calls. `missing`: the
        images not on this PC yet (every other one is)."""
        calls = []

        def run(argv, timeout, what):
            if argv[-3:] == ['config', '--format', 'json']:
                return mock.Mock(stdout=json.dumps(config))
            if argv[-3:] == ['ps', '--format', 'json']:
                return mock.Mock(stdout='')  # nothing running yet
            calls.append((argv[argv.index('compose') + 5 :] if 'compose' in argv else argv, timeout, what))
            return mock.Mock(stdout='')

        with (
            mock.patch.object(neko_common, 'checked_run', side_effect=run),
            mock.patch.object(
                neko_common.subprocess,
                'run',
                side_effect=lambda argv, **kwargs: mock.Mock(returncode=1 if argv[-1] in missing else 0),
            ),
        ):
            neko_common.compose_up(['docker', 'compose', '-p', 'neko-immich', '-f', 'c.yaml'], 'Immich', timeout=1200)
        return calls

    def test_pull_comes_first_with_a_long_limit(self):
        calls = self.compose(
            {'services': {'server': {'image': 'ghcr.io/immich-app/immich-server:v3'}, 'redis': {'image': 'valkey:8'}}},
            missing={'ghcr.io/immich-app/immich-server:v3', 'valkey:8'},
        )
        self.assertEqual(
            calls,
            [
                (['pull', '--quiet', 'redis', 'server'], 4 * 3600, 'Immich (docker compose pull)'),
                (['up', '-d'], 1200, 'Immich (docker compose up)'),
            ],
        )

    def test_images_pinned_by_the_monthly_update_are_not_pulled(self):
        pinned = {'services': {'server': {'image': 'sha256:' + 'a' * 64}, 'redis': {'image': 'sha256:' + 'b' * 64}}}
        self.assertEqual(self.compose(pinned), [(['up', '-d'], 1200, 'Immich (docker compose up)')])
        mixed = {'services': {'server': {'image': 'sha256:' + 'a' * 64}, 'redis': {'image': 'valkey:8'}}}
        self.assertEqual(self.compose(mixed, missing={'valkey:8'})[0][0], ['pull', '--quiet', 'redis'])
        with self.assertRaisesRegex(RuntimeError, 'an app update chose for redis .* is no longer on this server'):
            self.compose(pinned, missing={'sha256:' + 'b' * 64})

    def test_an_app_already_on_this_pc_is_not_updated_by_setup(self):
        # Setup run again (to add the backup app, say) must not download a newer
        # lscr.io/...:latest: only the monthly update, with its snapshot to roll back to,
        # updates an app (MONTHLY-MAINTENANCE.md). A new app's image is still downloaded.
        config = {'services': {'jellyfin': {'image': 'lscr.io/linuxserver/jellyfin:latest'}, 'new': {'image': 'new:1'}}}
        self.assertEqual(self.compose(config, missing={'new:1'})[0][0], ['pull', '--quiet', 'new'])
        self.assertEqual(self.compose(config), [(['up', '-d'], 1200, 'Immich (docker compose up)')])

    def test_a_busy_registry_is_tried_again_after_a_wait(self):
        answers = iter(
            [
                RuntimeError(
                    'x (docker compose pull) failed: Error response from daemon: toomanyrequests: '
                    'retry-after: 351.19µs, allowed: 44000/minute'
                ),
                RuntimeError('x failed: TLS handshake timeout'),
                'ok',
            ]
        )
        slept, logged = [], []

        def run(argv, timeout, what):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(neko_common, 'checked_run', side_effect=run):
            result = neko_common.pull_images(['docker', 'compose', 'pull'], 'Immich', logged.append, sleep=slept.append)
        self.assertEqual(result, 'ok')
        self.assertEqual(slept, [30, 60])
        self.assertEqual(len(logged), 2)
        self.assertIn('tries again in 30 seconds (attempt 1 of 5)', logged[0])
        self.assertIn('toomanyrequests', logged[0])  # the registry's own reason is shown

    def test_a_registry_that_drops_the_connection_is_tried_again(self):
        # GitHub's registry closing the connection: Docker's message ends with ": EOF".
        dropped = RuntimeError(
            'seerr (docker compose pull) failed: seerr Error Get "https://ghcr.io/v2/": EOF\n'
            'Error response from daemon: Get "https://ghcr.io/v2/": EOF'
        )
        for error in (dropped, RuntimeError('x failed: 502 Bad Gateway'), RuntimeError('x failed: 504')):
            answers = iter([error, 'ok'])

            def run(argv, timeout, what):
                answer = next(answers)
                if isinstance(answer, Exception):
                    raise answer
                return answer

            slept = []
            with mock.patch.object(neko_common, 'checked_run', side_effect=run):
                self.assertEqual(neko_common.pull_images(['docker', 'compose', 'pull'], 'x', sleep=slept.append), 'ok')
            self.assertEqual(slept, [30], str(error))
        # A word merely containing "eof" is not a dropped connection.
        with mock.patch.object(neko_common, 'checked_run', side_effect=RuntimeError('x failed: manifest unknown')):
            with self.assertRaises(RuntimeError):
                neko_common.pull_images(['docker', 'compose', 'pull'], 'x', sleep=lambda s: None)

    def test_other_pull_failures_and_a_registry_that_stays_busy_still_fail(self):
        with mock.patch.object(
            neko_common, 'checked_run', side_effect=RuntimeError('x failed: no space left on device')
        ):
            with self.assertRaises(RuntimeError):
                neko_common.pull_images(['docker', 'compose', 'pull'], 'Immich', sleep=lambda s: None)
        slept = []
        with mock.patch.object(neko_common, 'checked_run', side_effect=RuntimeError('x failed: toomanyrequests')):
            with self.assertRaises(RuntimeError):
                neko_common.pull_images(['docker', 'compose', 'pull'], 'Immich', sleep=slept.append)
        self.assertEqual(slept, [30, 60, 120, 240, 480])

    def test_a_failure_message_is_cut_at_a_line_not_mid_word(self):
        output = 'Image a Pulling\n' + 'x' * 600 + '\nError response from daemon: toomanyrequests: retry-after: 1ms\n'
        words = neko_common.last_words(output)
        self.assertTrue(words.startswith('Error response from daemon'))
        self.assertEqual(neko_common.last_words(''), 'no details')
        self.assertEqual(neko_common.last_words('one\n\ntwo\n'), 'one\ntwo')


class GatewayPortTests(unittest.TestCase):
    """A home-address port another program has is replaced by a free spare, kept for
    later runs and used everywhere the address is built."""

    def config(self):
        return {
            'data_mount': '/nonexistent',
            'gateway': {'lan_ip': '127.0.0.1', 'lan_cidr': '127.0.0.0/8', 'services': ['jellyfin', 'nextcloud']},
        }

    def setUp(self):
        import gateway_tools

        patcher = mock.patch.object(
            gateway_tools, 'selected', side_effect=lambda config: list(config['gateway']['services'])
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def choose(self, config, busy):
        import gateway_tools

        saved, logged = [], []
        ctx = mock.Mock(config=config, log=logged.append, persist_config=lambda: saved.append(dict(config['gateway'])))
        with (
            mock.patch.object(gateway_tools, 'lan', return_value=('127.0.0.1', '127.0.0.0/8')),
            mock.patch.object(gateway_tools, 'owned_listeners', return_value=set()),
            mock.patch.object(gateway_tools, 'port_free', side_effect=lambda ip, port: port not in busy),
        ):
            ports = gateway_tools.choose_lan_ports(ctx)
        return ports, saved, logged

    def test_an_app_taken_out_keeps_its_port_so_its_address_never_opens_another(self):
        config = self.config()
        config['gateway']['services'] = ['jellyfin']
        config['gateway']['lan_ports'] = {'seerr': 8450}  # Seerr had a spare, then was taken out
        ports, _, _ = self.choose(config, busy={8443})
        self.assertEqual(ports['jellyfin'], 8451)  # not Seerr's 8450
        self.assertEqual(config['gateway']['lan_ports']['seerr'], 8450)
        config['gateway']['services'] = ['jellyfin', 'seerr']  # back: its own address again
        ports, _, _ = self.choose(config, busy={8443})
        self.assertEqual((ports['seerr'], ports['jellyfin']), (8450, 8451))

    def test_a_port_just_closed_by_the_gateway_is_free(self):
        import socket

        import gateway_tools

        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('127.0.0.1', 0))
        port = server.getsockname()[1]
        server.listen()
        client = socket.create_connection(('127.0.0.1', port))
        accepted, _ = server.accept()
        self.assertFalse(gateway_tools.port_free('127.0.0.1', port))  # listening: taken
        accepted.close()  # the server side closes first: TIME_WAIT
        server.close()
        client.close()
        self.assertTrue(gateway_tools.port_free('127.0.0.1', port))

    def test_usual_ports_when_free(self):
        config = self.config()
        ports, saved, logged = self.choose(config, busy=set())
        self.assertEqual(ports, {'portal': 8442, 'jellyfin': 8443, 'nextcloud': 8447})
        self.assertEqual((saved, logged), ([], []))
        self.assertNotIn('lan_ports', config['gateway'])

    def test_a_taken_port_gets_a_spare_that_is_kept_and_used_everywhere(self):
        import gateway_tools

        config = self.config()
        ports, saved, logged = self.choose(config, busy={8442, 8447, 8450})
        self.assertEqual(ports, {'portal': 8451, 'jellyfin': 8443, 'nextcloud': 8452})
        self.assertEqual(config['gateway']['lan_ports'], ports)
        self.assertEqual(len(saved), 1)
        self.assertIn('another program on this server uses port 8447, so Nextcloud uses port 8452', logged[1])
        # The next run keeps the choice even though 8447 is free again.
        ports2, saved2, _ = self.choose(config, busy=set())
        self.assertEqual((ports2, saved2), (ports, []))
        # The app menu page, the gateway's listeners and the report use the chosen ports.
        self.assertIn('https://192.168.1.20:8452/', gateway_tools.portal(config, '192.168.1.20'))
        with mock.patch.object(gateway_tools, 'lan', return_value=('192.168.1.20', '192.168.1.0/24')):
            listens = {
                name: server['listen']
                for name, server in gateway_tools.lan_model(config, Path('/web'))['apps']['http']['servers'].items()
            }
        self.assertEqual(
            listens,
            {'portal': ['192.168.1.20:8451'], 'jellyfin': ['192.168.1.20:8443'], 'nextcloud': ['192.168.1.20:8452']},
        )

    def test_settings_are_checked(self):
        import gateway_tools

        config = self.config()
        config['gateway']['lan_ports'] = {'portal': 8443}  # same as Jellyfin's
        with self.assertRaisesRegex(RuntimeError, 'Two apps have the same port'):
            gateway_tools.lan_ports(config)
        config['gateway']['lan_ports'] = {'portal': '8450'}
        with self.assertRaisesRegex(RuntimeError, 'must be a port number'):
            gateway_tools.lan_ports(config)


class GatewayConfirmationTests(unittest.TestCase):
    """Logins the accounts step verified need no second, manual sign-in check."""

    def configure(self, verified, interactive):
        import gateway_tools

        config = {'gateway': {'services': ['jellyfin', 'immich']}, 'accounts': {'enabled': True}}
        saved = []
        self.said = []
        ctx = mock.Mock(
            config=config,
            apply=True,
            log=self.said.append,
            persist_config=lambda: saved.append(dict(config['gateway'])),
        )
        entry = {'state': 'verified'} if verified else None
        with (
            mock.patch.object(gateway_tools, 'selected', return_value=['jellyfin', 'immich']),
            mock.patch('account_store.get', return_value=entry),
            mock.patch('sys.stdin.isatty', return_value=interactive),
            mock.patch('builtins.input', side_effect=AssertionError('asked')),
        ):
            return gateway_tools.configure(ctx, 'tailnet'), config['gateway'].get('confirmed_services')

    def test_verified_logins_confirm_the_apps_by_themselves(self):
        self.assertEqual(self.configure(verified=True, interactive=False), (True, ['jellyfin', 'immich']))

    def test_unverified_logins_keep_the_addresses_off_and_nobody_is_asked_to_vouch(self):
        """No person confirms a login by hand: one that is not verified is not safe, so the
        apps get no address, with the reason; the addresses made before (the other apps') are
        left as they were, and the reason says so."""
        import gateway_tools
        import guided_setup
        import questions

        for interactive in (False, True):
            self.assertEqual(self.configure(verified=False, interactive=interactive), (False, None))
            self.assertIn(
                'No app address was added. The addresses made before stay as they were. Setup could not sign in to '
                'Jellyfin and Immich',
                self.said[-1],
            )
            self.assertNotIn('stay off', self.said[-1])
        self.assertFalse(hasattr(guided_setup, 'app_security'))
        for gone in ('access_checked', 'apps_signed_in'):
            self.assertNotIn(gone, questions.Q)
        source = (Path(gateway_tools.__file__).parent / 'gateway_tools.py').read_text()
        self.assertNotIn('SECURED', source)
        # A server that does not keep the logins says so, and how to vouch in the settings.
        off = {'accounts': {'enabled': False}}
        self.assertIn('"confirmed_services" under "gateway"', gateway_tools.unverified_said(off, ['jellyfin']))
        self.assertIn('The addresses made before stay as they were', gateway_tools.unverified_said(off, ['jellyfin']))


class StackedMountTests(unittest.TestCase):
    """Two mounts on one folder: the one in effect (listed last) is what counts."""

    def test_the_last_line_is_the_mount_in_effect(self):
        def run(argv, **kw):
            return mock.Mock(returncode=0, stdout='/dev/sdb1\n/dev/sdc1\n')

        self.assertEqual(neko_common.findmnt('SOURCE', '/srv/x', run=run), '/dev/sdc1')
        self.assertIsNone(
            neko_common.findmnt('SOURCE', '/srv/x', run=lambda argv, **kw: mock.Mock(returncode=1, stdout=''))
        )
        self.assertIsNone(neko_common.findmnt('SOURCE', '/srv/x', run=mock.Mock(side_effect=OSError)))
        from modules import storage

        self.assertEqual(
            storage.mounted_subvolume(
                '/srv/x', run=lambda argv, **kw: mock.Mock(returncode=0, stdout='/dev/sdb1\n/dev/sdb1[/@data]\n')
            ),
            '/@data',
        )


class SleepMaskRecordTests(unittest.TestCase):
    """The server-OS step writes down which sleep targets were masked before it, once."""

    def test_masks_from_before_are_recorded_and_an_older_install_counts_as_ours(self):
        from modules import server_os

        with tempfile.TemporaryDirectory() as d:
            units, etc = Path(d) / 'units', Path(d) / 'etc'
            units.mkdir()
            (units / 'hibernate.target').symlink_to('/dev/null')
            dropin = etc / 'sleep.conf.d/90-nekoserver.conf'
            definitions = {str(dropin): 'x'}
            record = etc / 'masks.json'
            server_os.remember_masks(definitions, record, units)
            self.assertEqual(json.loads(record.read_text())['masked_before'], ['hibernate.target'])
            (units / 'sleep.target').symlink_to('/dev/null')
            server_os.remember_masks(definitions, record, units)  # written once: not overwritten
            self.assertEqual(json.loads(record.read_text())['masked_before'], ['hibernate.target'])
            record.unlink()
            dropin.parent.mkdir(parents=True)
            dropin.write_text(server_os.MARKER + '[Sleep]\n')  # an install from before the record
            server_os.remember_masks(definitions, record, units)
            self.assertEqual(json.loads(record.read_text())['masked_before'], [])


class NextcloudImageTests(unittest.TestCase):
    def test_new_major_waits_for_early_fixes(self):
        from modules import nextcloud

        pick = lambda tag: nextcloud.image_for_release({'tag_name': tag})
        self.assertEqual(pick('v32.0.0'), 'nextcloud:31-apache')
        self.assertEqual(pick('v32.0.1'), 'nextcloud:31-apache')
        self.assertEqual(pick('v32.0.2'), 'nextcloud:32-apache')
        self.assertEqual(pick('v32.1.0'), 'nextcloud:32-apache')
        for bad in ({'tag_name': 'v32.0.3', 'prerelease': True}, {'tag_name': 'nightly'}):
            with self.assertRaises(RuntimeError):
                nextcloud.image_for_release(bad)

    def test_an_answer_that_is_no_release_is_said_plainly(self):
        # Nextcloud's release lookup: a list, null, a web page or nothing is said plainly,
        # never a traceback or "Expecting value: line 1 column 1 (char 0)".
        from modules import nextcloud

        for body in (b'[{"tag_name": "v32.0.3"}]', b'null', b'<html>sign in</html>', b''):
            with (
                self.subTest(body=body),
                mock.patch.object(nextcloud, 'fetch', return_value=body),
                self.assertRaises(RuntimeError) as said,
            ):
                nextcloud.resolve_image('auto')
            self.assertEqual(
                str(said.exception),
                'Setup could not find out which Nextcloud release is current, because GitHub gave no usable answer. Run '
                'setup again later.',
            )


class ModuleDependencyTests(unittest.TestCase):
    def test_monthly_updates_do_not_need_the_usb_drive(self):
        import installer
        from modules import maintenance

        self.assertNotIn('photo_backup', maintenance.DEPENDENCIES)
        modules = installer.load_modules(ROOT / 'modules')
        self.assertNotIn('photo_backup', installer.ordered(modules, ['maintenance']))


class OnboardingCompletionTests(unittest.TestCase):
    """Witnessed playback never blocks setup; it is recorded or shown as pending."""

    def test_only_automatic_checks_decide_the_onboarding_result(self):
        import onboard

        rows = [
            {'check': 'jellyfin:current_libraries', 'status': 'pass'},
            {'check': 'end_to_end_media', 'status': 'needs_setup'},
            {'check': 'navidrome:authenticated_playback_or_transfer', 'status': 'needs_setup'},
        ]
        self.assertEqual(onboard.readiness_exit(rows), 0)
        self.assertEqual(
            onboard.readiness_exit(rows + [{'check': 'seerr:current_libraries', 'status': 'needs_setup'}]), 1
        )
        self.assertEqual(onboard.readiness_exit(rows + [{'check': 'x', 'status': 'fail'}]), 2)

    def test_apps_with_nothing_to_connect_still_finish_onboarding(self):
        """Only Navidrome, or only qBittorrent: setup asks for --configure as always, and
        onboarding checks their accounts and readiness instead of stopping."""
        import onboard

        for apps in (['navidrome'], ['qbittorrent']):
            with self.subTest(apps=apps), tempfile.TemporaryDirectory() as d:
                root, media = Path(d) / 'ssd', Path(d) / 'hdd'
                root.mkdir()
                media.mkdir()
                config = Path(d) / 'config.json'
                config.write_text(
                    json.dumps({'data_mount': str(root), 'media_mount': str(media), 'media': {'services': apps}})
                )
                with (
                    mock.patch.object(onboard, 'mount_ok', return_value=True),
                    mock.patch.object(onboard, 'report', return_value=[{'check': apps[0], 'status': 'pass'}]),
                    mock.patch.object(onboard, 'run_program') as call,
                    mock.patch.object(onboard.media_readiness, 'check', return_value=[]),
                    mock.patch('builtins.print'),
                ):
                    result = onboard.main(['--config', str(config), '--configure', '--apply'])
                self.assertEqual(result, 0)
                call.assert_not_called()  # no connector program for apps without connections
                saved = json.loads((root / 'reports/onboarding.json').read_text())
                self.assertNotIn('connector', json.dumps(saved))

    def test_films_on_a_drive_of_their_own_are_looked_for_there(self):
        """Films and shows placed on another drive: Jellyfin's libraries, and Sonarr's and
        Radarr's root folders, are looked for on that drive, not on the media drive."""
        import onboard

        with tempfile.TemporaryDirectory() as d:
            root, media = Path(d) / 'ssd', Path(d) / 'hdd'
            root.mkdir()
            media.mkdir()
            config = Path(d) / 'config.json'
            settings = {
                'data_mount': str(root),
                'media_mount': str(media),
                'media': {'services': list(onboard.APPS)},
                'storage': {'films': {'uuid': '0f0f'}},
                'locations': {'movies': 'films'},
            }
            config.write_text(json.dumps(settings))
            with (
                mock.patch.object(onboard, 'mount_ok', return_value=True),
                mock.patch.object(onboard, 'report', return_value=[]),
                mock.patch.object(onboard, 'run_program', return_value=0) as call,
                mock.patch.object(onboard.media_readiness, 'check', return_value=[]),
                mock.patch.object(onboard.media_libraries, 'configure', return_value=[]) as libraries,
                mock.patch('existing_page.libraries'),
                mock.patch('existing_page.music_libraries', return_value=[]),
                mock.patch('builtins.print'),
            ):
                onboard.main(['--config', str(config), '--configure', '--libraries', '--apply'])
            films = onboard.files_root(settings, 'movies')
            self.assertNotEqual(films, media)
            self.assertEqual(libraries.call_args.args[1], films)
            connector = next(c.args[1] for c in call.call_args_list if c.args[0].name == 'media-connect.py')
            self.assertIn('--root-folders', connector)
            self.assertNotIn('--media-root', connector)  # it finds each drive itself

    def test_apps_whose_group_is_off_are_not_checked_or_connected(self):
        """A music-only server (Films and shows off) keeps the full media.services list, with
        Jellyfin, Seerr, Sonarr and Radarr stopped. Onboarding checks only the apps in use and
        asks the connector for no Sonarr or Radarr folders, or the step never finishes."""
        import importlib.util

        import onboard

        with tempfile.TemporaryDirectory() as d:
            root, media = Path(d) / 'ssd', Path(d) / 'hdd'
            root.mkdir()
            media.mkdir()
            config = Path(d) / 'config.json'
            settings = {
                'data_mount': str(root),
                'media_mount': str(media),
                'media': {'services': list(onboard.APPS)},
                'media_apps': {'photos': False, 'movies': False, 'music': True},
            }
            config.write_text(json.dumps(settings))
            with (
                mock.patch.object(onboard, 'mount_ok', return_value=True),
                mock.patch.object(onboard, 'report', return_value=[]) as checked,
                mock.patch.object(onboard, 'run_program', return_value=0),
                mock.patch.object(onboard.media_readiness, 'check', return_value=[]),
                mock.patch('builtins.print'),
            ):
                onboard.main(['--config', str(config), '--configure', '--apply'])
            self.assertEqual(checked.call_args.args[3], ('navidrome', 'lidarr', 'prowlarr', 'qbittorrent'))
            connector = ROOT / 'media-connect.py'
            spec = importlib.util.spec_from_file_location('media_connect_groups', connector)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with (
                mock.patch.object(module.os.path, 'ismount', return_value=True),
                mock.patch.object(module, 'chosen_actions', return_value=[]) as chosen,
                mock.patch('builtins.print'),
                self.assertRaises(SystemExit),
            ):
                module.main(['--config', str(config), '--root-folders'])
            self.assertEqual(chosen.call_args.args[3], ('lidarr',))

    def test_the_playback_test_is_not_asked_during_the_run_and_is_only_noted(self):
        """ "Play something in Jellyfin" is not asked during the run, so it never holds up a
        usable server: it is noted as not tried yet, as a skip is, and the finishing screen says
        how to try it until someone says it played."""
        import finish_states
        import wizard
        from modules import onboarding

        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            logs = []
            ctx = mock.Mock(config={'data_mount': d, 'media': {'services': ['jellyfin']}}, log=logs.append)
            with (
                mock.patch.object(onboarding.guided_setup, 'checkpoint', side_effect=AssertionError('asked')),
                mock.patch('builtins.input', side_effect=AssertionError('asked')),
            ):
                onboarding.witness_playback(ctx)
            self.assertFalse(onboarding.playback_record(ctx.config).exists())
            self.assertIn('Playing a film or show is not tested yet', logs[-1])
            self.assertIn('play one in Jellyfin', logs[-1])
            self.assertEqual(neko_common.optional_answers(d), {'playback': 'skipped'})  # as a skip was
            out = []
            states = {'onboarding': {'status': 'success'}}
            config = {'data_mount': d, 'profiles': {'full': ['onboarding']}, 'media': {'services': ['jellyfin']}}
            wizard.finishing_screen(config, states, output=out.append)
            text = '\n'.join(out)
            self.assertIn('  Setup complete\n', text)
            self.assertIn('Playback not tested yet', text)
            self.assertIn('Play a film or show in Jellyfin once.', text)
            # "It worked" on the finishing page ends it, as a yes given during an earlier run does.
            finish_states.record_test(config, 'play_video', finish_states.SEEN)
            out = []
            wizard.finishing_screen(config, states, output=out.append)
            self.assertNotIn('Playback not tested yet', '\n'.join(out))


class DashboardFingerprintTests(unittest.TestCase):
    def test_settings_chosen_after_the_dashboard_step_reach_its_collector(self):
        from acceptance_summary import scope_digest
        from modules import dashboard

        with tempfile.TemporaryDirectory() as d, mock.patch('add_apps.not_here_reasons', return_value={}):
            cfg = {
                'data_mount': d,
                'media_mount': d,
                'external_backup_mount': d,
                'storage': {},
                'media': {'services': ['jellyfin']},
                'tv': {'wanted': False},
            }
            target = Path(d) / 'collector.json'
            logs = []
            self.assertFalse(dashboard.refresh(cfg, logs.append, target))  # not installed: nothing
            neko_common.atomic_json(target, dashboard.collector_settings(cfg, 1800))
            cfg['tv'] = {'wanted': True}  # answered later in setup
            self.assertTrue(dashboard.refresh(cfg, logs.append, target))
            import json

            self.assertEqual(json.loads(target.read_text())['acceptance_scope'], scope_digest(cfg))
            self.assertFalse(dashboard.refresh(cfg, logs.append, target))  # already current


class JellyfinOnlyReadinessTests(unittest.TestCase):
    def test_jellyfin_without_seerr_uses_its_own_key(self):
        import media_libraries
        import media_readiness

        class Fake:
            def __init__(self, app):
                self.headers = {}

            def call(self, endpoint, method='GET', payload=None):
                if endpoint == '/System/Info/Public':
                    return {'Id': 'srv', 'StartupWizardCompleted': True}
                assert self.headers.get('X-Emby-Token') == 'own-key'
                return [
                    {'Name': n, 'CollectionType': k, 'ItemId': n, 'Locations': ['/data/' + c]}
                    for c, n, k in media_libraries.LIBRARIES
                ]

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            cfg = {'data_mount': d, 'media_mount': d, 'media': {'services': ['jellyfin']}}
            rows = media_readiness.check(cfg, factory=Fake)
            first = next(r for r in rows if r['check'] == 'jellyfin:current_libraries')
            self.assertEqual(first['status'], 'needs_setup')
            self.assertNotIn('Seerr', first['reason'])
            key = media_libraries.readiness_key_path(d)
            key.parent.mkdir(parents=True)
            key.write_text('own-key\n')
            with mock.patch.object(
                media_libraries, 'matching', lambda values, c, n, k: next(v for v in values if v['Name'] == n)
            ):
                with mock.patch.object(
                    media_readiness, 'matching', lambda values, c, n, k: next(v for v in values if v['Name'] == n)
                ):
                    rows = media_readiness.check(cfg, factory=Fake)
            self.assertEqual(next(r for r in rows if r['check'] == 'jellyfin:current_libraries')['status'], 'pass')

    def test_jellyfin_key_matches_the_shared_fixture(self):
        """The Rust runtime runs the same cases (media.rs jellyfin_key_matches_the_shared_fixture)."""
        import json

        import media_libraries
        import media_readiness

        cases = json.loads((Path(__file__).parent / 'fixtures/jellyfin_key_cases.json').read_text())
        for case in cases:
            with self.subTest(case['name']), tempfile.TemporaryDirectory() as d:
                if case['own_key'] is not None:
                    key = media_libraries.readiness_key_path(d)
                    key.parent.mkdir(parents=True)
                    key.write_text(case['own_key'])
                if case['expected'] is None:
                    with self.assertRaises(media_readiness.SetupRequired):
                        media_readiness.jellyfin_key(d, case['settings'], case['server_id'])
                else:
                    self.assertEqual(
                        media_readiness.jellyfin_key(d, case['settings'], case['server_id']), case['expected']
                    )

    def test_the_key_is_created_once_while_signed_in(self):
        import media_libraries

        calls = []

        class Admin:
            keys = []

            def call(self, endpoint, method='GET', payload=None):
                calls.append((method, endpoint))
                if method == 'POST':
                    Admin.keys.append({'AppName': media_libraries.READINESS_APP, 'AccessToken': 'new-key'})
                    return {}
                return {'Items': list(Admin.keys)}

        with tempfile.TemporaryDirectory() as d:
            media_libraries.ensure_readiness_key(Admin(), d)
            path = media_libraries.readiness_key_path(d)
            self.assertEqual(path.read_text().strip(), 'new-key')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            media_libraries.ensure_readiness_key(Admin(), d)  # still active: kept, no second key
            self.assertEqual(sum(1 for m, _ in calls if m == 'POST'), 1)
            self.assertEqual(path.read_text().strip(), 'new-key')

    def test_a_revoked_or_replaced_key_is_renewed_by_setup(self):
        import media_libraries

        logs, posts = [], []

        class Admin:
            def __init__(self, keys):
                self.keys = keys

            def call(self, endpoint, method='GET', payload=None):
                if method == 'POST':
                    posts.append(endpoint)
                    self.keys.append({'AppName': media_libraries.READINESS_APP, 'AccessToken': 'fresh-key'})
                    return {}
                return {'Items': list(self.keys)}

        with tempfile.TemporaryDirectory() as d:
            path = media_libraries.readiness_key_path(d)
            path.parent.mkdir(parents=True)
            path.write_text('revoked-key\n')
            # Replaced: Jellyfin has another active NekoServer key; that one is saved, none created.
            media_libraries.ensure_readiness_key(
                Admin(
                    [
                        {'AppName': media_libraries.READINESS_APP, 'AccessToken': 'other-key'},
                        {'AppName': 'Seerr', 'AccessToken': 'revoked-key'},
                    ]
                ),
                d,
                logs.append,
            )
            self.assertEqual(path.read_text().strip(), 'other-key')
            self.assertEqual(posts, [])
            # Revoked with no NekoServer key left: a new one is created and saved.
            media_libraries.ensure_readiness_key(Admin([]), d, logs.append)
            self.assertEqual(path.read_text().strip(), 'fresh-key')
            self.assertEqual(len(posts), 1)
            self.assertIn('deleted or replaced', logs[0])

    def test_a_rejected_key_is_reported_not_changed_by_checks(self):
        import media_libraries
        import media_readiness

        class Jellyfin:
            def __init__(self, app):
                self.headers = {}

            def call(self, endpoint, method='GET', payload=None):
                if endpoint == '/System/Info/Public':
                    return {'Id': 'srv', 'StartupWizardCompleted': True}
                raise media_libraries.AppHTTPError('jellyfin', 401)

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            path = media_libraries.readiness_key_path(d)
            path.parent.mkdir(parents=True)
            path.write_text('revoked-key\n')
            rows = media_readiness.check(
                {'data_mount': d, 'media_mount': d, 'media': {'services': ['jellyfin']}}, factory=Jellyfin
            )
            first = next(r for r in rows if r['check'] == 'jellyfin:current_libraries')
            self.assertEqual(first['status'], 'needs_setup')
            self.assertIn('Run  sudo bash install.sh  again to renew it', first['reason'])
            self.assertEqual(path.read_text(), 'revoked-key\n')  # untouched


class DockerLogTests(unittest.TestCase):
    def test_log_limits_are_added_without_overriding_your_choices(self):
        from modules import docker

        self.assertEqual(docker.bound_logs({})['log-opts'], {'max-size': '10m', 'max-file': '3'})
        self.assertEqual(
            docker.bound_logs({'log-opts': {'max-size': '50m'}})['log-opts'], {'max-size': '50m', 'max-file': '3'}
        )
        self.assertNotIn('log-opts', docker.bound_logs({'log-driver': 'journald'}))
        with tempfile.TemporaryDirectory() as d:
            daemon = Path(d) / 'daemon.json'
            daemon.write_text('{"log-driver": "local"}')
            content = docker.prepare_daemon_config(daemon, Path(d) / 'docker-engine')
            self.assertEqual(content['log-driver'], 'local')
            self.assertNotIn('log-opts', content)

    def test_containers_without_a_log_limit_are_listed(self):
        from modules import docker

        inspected = [
            {'Name': '/neko-jellyfin', 'HostConfig': {'LogConfig': {'Type': 'json-file', 'Config': {}}}},
            {'Name': '/neko-sonarr', 'HostConfig': {'LogConfig': {'Type': 'json-file', 'Config': {'max-size': '10m'}}}},
            {'Name': '/neko-immich', 'HostConfig': {'LogConfig': {'Type': 'journald', 'Config': {}}}},
        ]
        self.assertEqual(docker.unbounded_logs(inspected), ['neko-jellyfin'])


class StrictImportTests(unittest.TestCase):
    """An unreadable folder in a media source makes the import incomplete."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.source, self.media = root / 'music-source', root / 'library-root'
        (self.source / 'Album').mkdir(parents=True)
        (self.source / 'single.flac').write_bytes(b'single')
        (self.source / 'Album/track.flac').write_bytes(b'track')
        (self.source / 'still-downloading.flac.part').write_bytes(b'partial')
        self.media.mkdir()

    def walk_failing_at(self, name):
        real = os.walk

        def walk(top, onerror=None, **kw):
            for folder, dirs, files in real(top, **kw):
                if name in dirs:
                    dirs.remove(name)
                    if onerror:  # without a handler os.walk drops it silently
                        onerror(PermissionError(13, 'Permission denied', str(Path(folder) / name)))
                yield folder, dirs, files

        return mock.patch.object(neko_common.os, 'walk', walk)

    def test_an_unreadable_album_stops_the_import_and_is_named(self):
        import source_import

        with self.walk_failing_at('Album'):
            with self.assertRaises(source_import.IncompleteSource) as caught:
                source_import.copy_source(
                    {'type': 'local', 'path': str(self.source), 'category': 'music'}, self.media, apply=True
                )
        self.assertEqual(caught.exception.paths, ['Album'])
        self.assertFalse((self.media / 'library').exists())  # nothing copied
        self.assertEqual((self.source / 'Album/track.flac').read_bytes(), b'track')  # originals untouched
        # The report says what could not be read, relative to the source only.
        with self.walk_failing_at('Album'), mock.patch.object(source_import.os.path, 'ismount', return_value=True):
            config = {'media_mount': str(self.media), 'data_mount': str(self.media), 'media': {}}
            self.assertEqual(
                source_import.run(config, [{'type': 'local', 'path': str(self.source), 'category': 'music'}]), 1
            )
        import json

        row = json.loads((self.media / 'reports/source-import.json').read_text())['sources'][0]
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('Album', row['reason'])
        self.assertNotIn(str(self.source), row['reason'])

    def test_a_readable_source_is_copied_without_temporary_files(self):
        import source_import

        result = source_import.copy_source(
            {'type': 'local', 'path': str(self.source), 'category': 'music'}, self.media, apply=True
        )
        self.assertEqual(result['copied'], 2)
        copied = sorted(p.name for p in Path(result['destination']).rglob('*') if p.is_file())
        self.assertEqual(copied, ['single.flac', 'track.flac'])

    def mount_table(self, mount_id=40, mounted=True):
        """A stand-in for the kernel's mount table (/proc/self/mountinfo)."""
        point = str(self.media).replace(' ', '\\040')
        table = Path(self.tmp.name) / 'mountinfo'
        table.write_text(
            '22 1 8:1 / / rw - ext4 /dev/sda1 rw\n'
            + (f'{mount_id} 22 8:17 / {point} rw - ext4 /dev/sdb1 rw\n' if mounted else '')
        )
        return table

    def test_an_unmounted_drive_stops_the_import_before_the_next_file(self):
        """The drive drops out after the first file: nothing more is written into the
        folder underneath (the system disk), and the whole import stops."""
        import source_import

        real_publish = source_import.publish_at

        def publish_then_unmount(*args):
            real_publish(*args)
            self.mount_table(mounted=False)  # the USB cable is pulled, say

        with (
            mock.patch.object(source_import, 'MOUNT_TABLE', self.mount_table()),
            mock.patch.object(source_import.os.path, 'ismount', return_value=True),
            mock.patch.object(source_import, 'publish_at', side_effect=publish_then_unmount),
            mock.patch.object(source_import.os, 'geteuid', return_value=0),
            mock.patch.object(source_import.os, 'fchown') as fchown,
        ):
            # The owner change is only recorded: as a normal user, or as root in a
            # container without the right to change owners, it could not be made.
            owner = {'uid': 1000, 'gid': 1000}
            config = {'media_mount': str(self.media), 'data_mount': str(self.media), 'media': owner}
            source = {'type': 'local', 'path': str(self.source), 'category': 'music'}
            with self.assertRaises(source_import.DriveGone):
                source_import.run(config, [source, source], apply=True)
        copied = list((self.media / 'library').rglob('*.flac'))
        self.assertEqual(len(copied), 1)
        self.assertFalse(any(p.name.endswith('.neko-part') for p in self.media.rglob('*')))
        self.assertEqual({call.args[1:] for call in fchown.call_args_list}, {(1000, 1000)})

    def test_another_drive_mounted_in_its_place_is_noticed(self):
        import source_import

        with mock.patch.object(source_import, 'MOUNT_TABLE', self.mount_table(40)):
            guard = source_import.DriveGuard(self.media)
            guard.check(self.media)
            self.mount_table(41)  # unplugged and plugged in again, or another drive
            with self.assertRaises(source_import.DriveGone):
                guard.check(self.media)
            self.mount_table(mounted=False)
            with self.assertRaises(source_import.DriveGone):
                source_import.DriveGuard(self.media)


class OnboardingFailureTests(unittest.TestCase):
    def test_a_failed_onboarding_says_why(self):
        # The reason is said, not only the error's type ("RuntimeError").
        import onboard

        self.assertEqual(
            onboard.failure(RuntimeError('Account store must be private')), 'Account store must be private'
        )
        self.assertEqual(
            onboard.failure(PermissionError(13, 'Permission denied', '/srv/x')), 'Permission denied: /srv/x'
        )
        self.assertIn('media_mount', onboard.failure(KeyError('media_mount')))


class LibraryScanTests(unittest.TestCase):
    def test_the_new_libraries_are_scanned_once_all_are_added(self):
        """Jellyfin 12.4 on a 4-core computer gives a new library its ID only once a running
        scan is done. So no scan starts between Movies and TV Shows, and one starts after
        them: files already there would otherwise wait up to 12 hours for the scheduled one."""
        import media_libraries

        made, posted = [], []

        class Jellyfin:
            def __init__(self):
                self.headers = {}

            def call(self, endpoint, method='GET', payload=None):
                path, _, query = endpoint.partition('?')
                asked = dict(urllib.parse.parse_qsl(query))
                if path == '/System/Info/Public':
                    return {'Id': 'server', 'StartupWizardCompleted': True}
                if path == '/Users/AuthenticateByName':
                    return {'AccessToken': 't', 'User': {'Policy': {'IsAdministrator': True}}}
                if method == 'POST':
                    posted.append((path, asked.get('name'), asked.get('refreshLibrary')))
                if path == '/Library/VirtualFolders' and method == 'POST':
                    made.append(asked)
                    return {}
                if path == '/Library/VirtualFolders':
                    return [
                        {
                            'Name': m['name'],
                            'Locations': [m['paths']],
                            'CollectionType': m['collectionType'],
                            'ItemId': 'id-' + m['name'],
                        }
                        for m in made
                    ]
                return {}

        def run(media):
            return media_libraries.jellyfin(Jellyfin(), media, True, lambda _: 'admin', lambda _: 'pw')

        with tempfile.TemporaryDirectory() as media:
            for category in ('movies', 'tv'):
                (Path(media) / 'library' / category).mkdir(parents=True)
            results, _, ids = run(media)
            self.assertEqual(ids, ['id-Movies', 'id-TV Shows'], results)
            self.assertEqual(
                posted,
                [
                    ('/Library/VirtualFolders', 'Movies', 'false'),
                    ('/Library/VirtualFolders', 'TV Shows', 'false'),
                    ('/Library/Refresh', None, None),
                ],
            )
            posted.clear()
            run(media)  # both there already: nothing added, nothing scanned
            self.assertEqual(posted, [])

    def test_a_scan_jellyfin_refuses_is_said_and_stops_nothing(self):
        import media_libraries

        client, said = mock.Mock(), []
        client.call.side_effect = media_libraries.AppUnavailable('jellyfin')
        media_libraries.scan_new_libraries(client, said.append)
        self.assertEqual(said, [media_libraries.NEW_FILES_LATER])

    def test_a_library_jellyfin_is_slow_to_add_is_waited_for(self):
        """While Jellyfin 12.4 scans, adding a library can take longer than setup waits for a
        call (12 seconds); Jellyfin still adds it, so setup must not call it failed."""
        import media_libraries

        made, clock = [], {'now': 0.0}

        class Jellyfin:
            def __init__(self):
                self.headers = {}

            def call(self, endpoint, method='GET', payload=None):
                path, _, query = endpoint.partition('?')
                asked = dict(urllib.parse.parse_qsl(query))
                if path == '/System/Info/Public':
                    return {'Id': 'server', 'StartupWizardCompleted': True}
                if path == '/Users/AuthenticateByName':
                    return {'AccessToken': 't', 'User': {'Policy': {'IsAdministrator': True}}}
                if path == '/Library/VirtualFolders' and method == 'POST':
                    made.append({**asked, 'listed_at': clock['now'] + (20 if asked['name'] == 'TV Shows' else 0)})
                    if asked['name'] == 'TV Shows':
                        raise media_libraries.AppUnavailable('jellyfin')  # timed out
                    return {}
                if path == '/Library/VirtualFolders':
                    # Listed at once (as the real Jellyfin 12.4 did), its ID only once added.
                    return [
                        {
                            'Name': m['name'],
                            'Locations': [m['paths']],
                            'CollectionType': m['collectionType'],
                            **({'ItemId': m['name']} if m['listed_at'] <= clock['now'] else {}),
                        }
                        for m in made
                    ]
                return {}

        def sleep(seconds):
            clock['now'] += seconds

        with (
            tempfile.TemporaryDirectory() as media,
            mock.patch('time.monotonic', side_effect=lambda: clock['now']),
            mock.patch('time.sleep', sleep),
        ):
            for category in ('movies', 'tv'):
                (Path(media) / 'library' / category).mkdir(parents=True)
            results, _, ids = media_libraries.jellyfin(Jellyfin(), media, True, lambda _: 'admin', lambda _: 'pw')
        self.assertEqual([r['status'] for r in results], ['pass'] * 3, results)
        self.assertEqual(ids, ['Movies', 'TV Shows'])


class ImportLayoutTests(unittest.TestCase):
    """Imports land in the library folder itself, never in a folder per source (which
    Jellyfin would read as one TV show with the real shows as its seasons). A rerun reads no
    file twice, and an unplugged source does not nag for ever."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.source, self.media = root / 'old-tv', root / 'hdd'
        (self.source / 'Show A/Season 01').mkdir(parents=True)
        (self.source / 'Show A/Season 01/e1.mkv').write_bytes(b'episode one')
        (self.source / 'Show B').mkdir()
        (self.source / 'Show B/e1.mkv').write_bytes(b'b one')
        self.media.mkdir()
        self.entry = {'type': 'local', 'path': str(self.source), 'category': 'tv'}

    def test_each_show_lands_in_the_tv_library_itself(self):
        import source_import

        result = source_import.copy_source(self.entry, self.media, apply=True)
        tv = self.media / 'library/tv'
        self.assertEqual(Path(result['destination']), tv)
        self.assertEqual(sorted(p.name for p in tv.iterdir()), ['Show A', 'Show B'])
        self.assertEqual((tv / 'Show A/Season 01/e1.mkv').read_bytes(), b'episode one')

    def test_an_earlier_import_in_its_own_folder_is_moved_up(self):
        import source_import

        legacy = source_import.legacy_target(self.source, self.media, 'tv')
        (legacy / 'Show A/Season 01').mkdir(parents=True)
        (legacy / 'Show A/Season 01/e1.mkv').write_bytes(b'episode one')
        result = source_import.copy_source(self.entry, self.media, apply=True)
        tv = self.media / 'library/tv'
        self.assertFalse(legacy.exists())
        self.assertEqual(sorted(p.name for p in tv.iterdir()), ['Show A', 'Show B'])
        self.assertEqual(result['copied'], 1)  # Show A was there already; only Show B is new

    def test_a_name_already_in_the_library_is_left_for_a_person(self):
        import source_import

        legacy = source_import.legacy_target(self.source, self.media, 'tv')
        (legacy / 'Show A').mkdir(parents=True)
        (legacy / 'Show A/e1.mkv').write_bytes(b'old copy')
        (self.media / 'library/tv/Show A').mkdir(parents=True)
        result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(result['status'], 'needs_setup')
        self.assertIn('Show A', result['reason'])
        self.assertTrue((legacy / 'Show A/e1.mkv').exists())  # nothing lost

    def test_a_rerun_copies_nothing_it_copied_before(self):
        """A rerun (--again) copies nothing already there. It reads those files whole to say
        so (already_copied): a copy damaged on the library drive is only seen that way."""
        import source_import

        source_import.copy_source(self.entry, self.media, apply=True)
        result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(result['copied'], 0)
        self.assertEqual(result.get('kept_library_version', 0), 0)

    def test_a_different_file_of_the_same_name_is_never_replaced(self):
        import source_import

        (self.media / 'library/tv/Show B').mkdir(parents=True)
        (self.media / 'library/tv/Show B/e1.mkv').write_bytes(b'someone else')
        # Kept as it is and named; the rest of the source is still copied.
        result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual((self.media / 'library/tv/Show B/e1.mkv').read_bytes(), b'someone else')
        self.assertEqual((self.media / 'library/tv/Show A/Season 01/e1.mkv').read_bytes(), b'episode one')
        self.assertEqual(result['kept_library_version'], 1)
        self.assertIn('Show B/e1.mkv', result['reason'])

    def test_a_copy_from_before_takes_its_originals_date_once_it_matches(self):
        import source_import

        copy = self.media / 'library/tv/Show B/e1.mkv'
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b'b one')  # made by an earlier release, its own date
        source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(copy.stat().st_mtime_ns, (self.source / 'Show B/e1.mkv').stat().st_mtime_ns)
        again = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(again['copied'], 0)

    def test_an_earlier_import_moves_up_with_its_drive_unplugged(self):
        import shutil

        import source_import

        legacy = source_import.legacy_target(self.source, self.media, 'tv')
        (legacy / 'Show A').mkdir(parents=True)
        (legacy / 'Show A/e1.mkv').write_bytes(b'x')
        shutil.rmtree(self.source)
        finished = {}
        row = source_import.import_one(self.entry, self.media, True, (None, None), None, finished)
        self.assertEqual(row['status'], 'imported_earlier')  # copied before, not "not found"
        self.assertIn(source_import.source_key(self.entry), finished)
        self.assertTrue((self.media / 'library/tv/Show A/e1.mkv').is_file())
        self.assertFalse(legacy.exists())

    def test_a_finished_import_is_not_copied_again_unless_asked(self):
        # Sonarr may have renamed those files since; a second copy brings originals back.
        import source_import

        finished = {source_import.source_key(self.entry): 'tv'}
        row = source_import.import_one(self.entry, self.media, True, (None, None), None, dict(finished))
        self.assertEqual(row['status'], 'imported_earlier')
        self.assertFalse((self.media / 'library/tv').exists())
        row = source_import.import_one(self.entry, self.media, True, (None, None), None, dict(finished), again=True)
        self.assertEqual(row['status'], 'copied')

    def test_a_copy_asked_again_brings_back_nothing_the_apps_renamed_or_deleted(self):
        import source_import

        finished, files = {}, {}
        (self.source / 'loose.mkv').write_bytes(b'loose')  # lying in the chosen folder itself
        source_import.import_one(self.entry, self.media, True, (None, None), None, finished, files=files)
        (self.media / 'library/tv/Show B/e1.mkv').rename(self.media / 'library/tv/Show B/Show B - e1.mkv')
        (self.media / 'library/tv/Show A/Season 01/e1.mkv').unlink()
        (self.media / 'library/tv/loose.mkv').unlink()
        (self.source / 'Show B/e2.mkv').write_bytes(b'b two')  # new on the drive since
        row = source_import.import_one(self.entry, self.media, True, (None, None), None, finished, True, files=files)
        self.assertEqual(row['copied'], 1)
        self.assertTrue((self.media / 'library/tv/Show B/e2.mkv').is_file())
        self.assertFalse((self.media / 'library/tv/Show B/e1.mkv').exists())
        self.assertFalse((self.media / 'library/tv/Show A/Season 01/e1.mkv').exists())
        self.assertFalse((self.media / 'library/tv/loose.mkv').exists())
        # A new, empty library drive (setup makes the library folder again): everything is copied in again.
        shutil.rmtree(self.media / 'library/tv')
        (self.media / 'library/tv').mkdir()
        row = source_import.import_one(self.entry, self.media, True, (None, None), None, finished, True, files=files)
        self.assertTrue((self.media / 'library/tv/loose.mkv').is_file())
        self.assertTrue((self.media / 'library/tv/Show B/e1.mkv').is_file())
        self.assertTrue((self.media / 'library/tv/Show A/Season 01/e1.mkv').is_file())

    def test_a_second_folder_copied_again_into_a_new_library_brings_back_its_loose_files(self):
        import source_import

        other = Path(self.tmp.name) / 'other-tv'
        other.mkdir()
        (other / 'second.mkv').write_bytes(b'second')
        second = {**self.entry, 'path': str(other)}
        (self.source / 'first.mkv').write_bytes(b'first')
        finished, files = {}, {}
        for entry in (self.entry, second):
            source_import.import_one(entry, self.media, True, (None, None), None, finished, files=files)
        # A new library drive: the first folder is copied in again before the second.
        shutil.rmtree(self.media / 'library/tv')
        (self.media / 'library/tv').mkdir()
        for entry in (self.entry, second):
            source_import.import_one(entry, self.media, True, (None, None), None, finished, True, files=files)
        self.assertTrue((self.media / 'library/tv/first.mkv').is_file())
        self.assertTrue((self.media / 'library/tv/second.mkv').is_file())

    def test_moving_up_never_replaces_what_appeared_meanwhile(self):
        import neko_common

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a').mkdir()
            (Path(d) / 'b').mkdir()  # an empty folder os.rename would replace
            with self.assertRaises(FileExistsError):
                neko_common.rename_no_replace(Path(d) / 'a', Path(d) / 'b')
            neko_common.rename_no_replace(Path(d) / 'a', Path(d) / 'c')
            self.assertTrue((Path(d) / 'c').is_dir())

    def test_a_source_unplugged_after_its_import_is_not_a_step_left(self):
        import source_import

        config = {'media_mount': str(self.media), 'data_mount': str(self.media), 'media': {'uid': 1000, 'gid': 1000}}
        with (
            mock.patch.object(source_import.os.path, 'ismount', return_value=True),
            mock.patch.object(source_import.os, 'geteuid', return_value=0),
            mock.patch.object(source_import.os, 'fchown'),
            mock.patch.object(source_import, 'DriveGuard'),
        ):
            self.assertEqual(source_import.run(config, [self.entry], apply=True), 0)
            import shutil

            shutil.rmtree(self.source)
            self.assertEqual(source_import.run(config, [self.entry], apply=True), 0)
            row = json.loads((self.media / 'reports/source-import.json').read_text())['sources'][0]
            self.assertEqual(row['status'], 'imported_earlier')
            never = {'type': 'local', 'path': str(self.media / 'nowhere'), 'category': 'movies'}
            self.assertEqual(source_import.run(config, [never], apply=True), 1)

    def test_a_full_drive_and_a_share_only_noted_say_why(self):
        """Both were "Source inaccessible, unmounted, overlapping, changed, unsafe or
        conflicting": a library drive without room for the source, and a network share
        the wizard noted without a folder it is mounted on ("blank to defer")."""
        import source_import

        def reason(source):
            return source_import.import_one(source, self.media, False, (None, None), None, {})['reason']

        tiny = mock.Mock(free=4, total=0)
        with mock.patch.object(source_import.shutil, 'disk_usage', return_value=tiny):
            full = reason(self.entry)
        self.assertIn('the library drive has 0 bytes for them', full)
        # Sizes that round alike still say how much is missing.
        alike = mock.Mock(free=1_499_000_000 + 5 * 1024**3, total=0)
        with mock.patch.object(source_import.shutil, 'disk_usage', return_value=alike):
            with mock.patch.object(
                source_import, 'planned_copies', return_value=[(None, None, mock.Mock(st_size=1_503_000_000))]
            ):
                said = reason(self.entry)
        self.assertIn('the files need 1.5 GB, and the library drive has 1.5 GB for them', said)
        self.assertIn('(4.0 MB too little)', said)
        # The drive filling up part-way (downloads write there too) is said as that, not as
        # a problem with the person's folder.
        full_now = OSError(28, 'No space left on device')
        with mock.patch.object(source_import, 'copy_source', side_effect=full_now):
            self.assertIn('Copying stopped half way, because the library drive is full', reason(self.entry))
        noted = reason({'type': 'remote', 'uri': 'nfs://nas/films', 'category': 'movies'})
        self.assertIn('this server has no folder where it opens', noted)
        for said in (full, noted):
            self.assertNotIn(str(self.source), said)


class ClockAndUsbPrivacyTests(unittest.TestCase):
    def test_exfat_backup_drives_are_mounted_for_root_only(self):
        self.assertEqual(neko_common.usb_mount_options('ext4', True), 'rw,nosuid,nodev,noexec')
        options = neko_common.usb_mount_options('exfat', True)
        self.assertIn('fmask=0177', options)
        self.assertTrue(neko_common.private_mount_options(options, 'exfat'))
        readable = 'rw,nosuid,nodev,relatime,uid=0,gid=0,fmask=0022,dmask=0022,iocharset=utf8'
        self.assertFalse(neko_common.private_mount_options(readable, 'exfat'))
        self.assertFalse(neko_common.private_mount_options('rw,uid=1000,gid=1000,fmask=0177,dmask=0077', 'exfat'))
        self.assertTrue(neko_common.private_mount_options('rw,relatime', 'ext4'))

    def test_an_exfat_drive_is_mounted_with_linuxs_own_driver(self):
        """With Arch's fuse-exfat installed, "mount" uses its FUSE helper, whose mount options
        never show who may read the drive. Linux's own driver is used, so the drive is not
        refused as readable by everyone."""
        command = neko_common.usb_mount_command('exfat', False, '/dev/sdc1', Path('/mnt/usb'))
        self.assertEqual(command[:4], ['mount', '-i', '-t', 'exfat'])
        self.assertEqual(command[-2:], ['/dev/sdc1', '/mnt/usb'])
        self.assertIn('fmask=0177', command[5])
        self.assertEqual(
            neko_common.usb_mount_command('ext4', True, 'UUID=u', '/mnt/usb'),
            ['mount', '-o', 'rw,nosuid,nodev,noexec', 'UUID=u', '/mnt/usb'],
        )

    def test_the_restore_helper_refuses_a_readable_exfat_mount(self):
        import recovery_wizard

        with tempfile.TemporaryDirectory() as d:
            config = {
                'external_backup_mount': d,
                'photos': {'external_backup_uuid': 'AB-CD', 'external_backup_fstype': 'exfat'},
            }

            def run(argv, **kw):
                out = (
                    'AB-CD rw,relatime,uid=0,gid=0,fmask=0022,dmask=0022 /dev/sdx1'
                    if 'UUID,OPTIONS,SOURCE' in argv
                    else ''
                )
                return mock.Mock(returncode=0, stdout=out)

            with (
                mock.patch.object(recovery_wizard, 'USB_LOCK', Path(d) / 'lock'),
                mock.patch.object(recovery_wizard.subprocess, 'run', run),
                mock.patch.object(neko_common.subprocess, 'run', run),
            ):
                with self.assertRaisesRegex(RuntimeError, 'other accounts'):
                    with recovery_wizard.Usb(config, writable=True):
                        pass

            def private(argv, **kw):
                out = (
                    'AB-CD rw,relatime,uid=0,gid=0,fmask=0177,dmask=0077 /dev/sdx1'
                    if 'UUID,OPTIONS,SOURCE' in argv
                    else ''
                )
                return mock.Mock(returncode=0, stdout=out)

            with (
                mock.patch.object(recovery_wizard, 'USB_LOCK', Path(d) / 'lock'),
                mock.patch.object(recovery_wizard.subprocess, 'run', private),
            ):
                with recovery_wizard.Usb(config) as usb:
                    self.assertEqual(usb, Path(d))


class SonarRefactorTests(unittest.TestCase):
    """Helpers split out for Sonar keep their behaviour."""

    def test_docker_rows_before_and_after_install(self):
        import capabilities

        rows = {r['name']: r['found'] for r in capabilities.docker_rows('', '', False)}
        self.assertEqual(
            rows,
            {'docker': 'not installed yet (setup installs it)', 'compose': 'not installed yet (setup installs it)'},
        )
        rows = {r['name']: r['found'] for r in capabilities.docker_rows('', '', True)}
        self.assertIn('not started yet', rows['docker'])
        self.assertEqual(rows['compose'], 'checked once Docker runs')
        rows = capabilities.docker_rows('27.1', '2.29', True)
        self.assertEqual([(r['found'], r['ok']) for r in rows], [('27.1', True), ('2.29', True)])

    def test_run_jobs_lists_only_backups_that_did_not_pass(self):
        import first_checkup

        jobs = [('a', 'A', 'a.json'), ('b', 'B', 'b.json'), ('c', 'C', 'c.json')]
        results = {'a.json': ('pass', ''), 'b.json': ('partial', 'one folder skipped')}
        lines = []
        with (
            mock.patch.object(first_checkup, 'JOBS', jobs),
            mock.patch.object(first_checkup, 'scheduled', return_value=True),
            mock.patch.object(first_checkup, 'start', side_effect=lambda unit, run: unit != 'c'),
            mock.patch.object(first_checkup, 'outcome', side_effect=lambda config, report: results[report]),
        ):
            failed = first_checkup.run_jobs({}, lines.append, None)
        self.assertEqual(failed, ['b', 'c'])
        self.assertIn('    finished, but left something out: one folder skipped', lines)
        self.assertTrue(any('journalctl -u c.service' in line for line in lines))


class ConnectorQbittorrentLoginTests(unittest.TestCase):
    """The connector's qBittorrent client accepts qBittorrent 5's empty reply and
    QBT_SID cookie as a good login, and still refuses "Fails."."""

    def client_answering(self, reply, cookie=None):
        import qbit_setup

        client = qbit_setup.Client()

        def call(endpoint, form=None, json_result=False):
            if cookie:
                client.jar.set_cookie(
                    http.cookiejar.Cookie(
                        0,
                        cookie,
                        'x',
                        None,
                        False,
                        '127.0.0.1',
                        False,
                        False,
                        '/',
                        True,
                        False,
                        None,
                        False,
                        None,
                        None,
                        {},
                    )
                )
            return reply

        client.call = call
        return client

    def test_qbittorrent_5_login(self):
        self.client_answering('', 'QBT_SID_8080').login('u', 'p')
        self.client_answering('Ok.', 'SID').login('u', 'p')

    def test_a_refused_login_still_fails(self):
        refusing = self.client_answering('Fails.')
        with self.assertRaises(RuntimeError):
            refusing.login('u', 'p')
        silent = self.client_answering('', None)
        with self.assertRaises(RuntimeError):
            silent.login('u', 'p')


def load_connector():
    import importlib.util

    spec = importlib.util.spec_from_file_location('media_connect', ROOT / 'media-connect.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ConnectorRerunTests(unittest.TestCase):
    """Setup run again: a Prowlarr link made earlier is kept although Prowlarr masks
    the stored key in its answers, and the download client is set with each app's
    own category field."""

    def test_a_link_with_a_masked_key_is_verified_by_its_addresses(self):
        connect = load_connector()
        existing = [
            {
                'name': 'neko-sonarr',
                'syncLevel': 'addOnly',
                'fields': [
                    {'name': 'prowlarrUrl', 'value': 'http://prowlarr:9696'},
                    {'name': 'baseUrl', 'value': 'http://sonarr:8989'},
                    {'name': 'apiKey', 'value': '********'},
                ],
            }
        ]
        answers = {
            ('prowlarr', '/applications/schema'): [],
            ('prowlarr', '/applications'): existing,
            ('prowlarr', '/applications/test'): {},
            ('sonarr', '/system/status'): {},
        }
        with (
            mock.patch.object(connect, 'app_key', side_effect=lambda app, root: 'k-' + app),
            mock.patch.object(
                connect, 'request', side_effect=lambda app, key, endpoint, *a, **k: answers[(app, endpoint)]
            ),
            mock.patch('builtins.print') as shown,
        ):
            self.assertIsNone(connect.configure_applications(Path('/x'), True, apps=('sonarr',)))
        self.assertIn('existing connection fields verified', str(shown.call_args_list))

    def test_a_link_whose_app_key_was_made_again_gets_the_current_key(self):
        # Sonarr's API key made again by hand (Settings, General): the link's addresses still
        # match, but Prowlarr can no longer sign in to Sonarr: the link gets the current key.
        connect = load_connector()
        found = {
            'id': 3,
            'name': 'neko-sonarr',
            'syncLevel': 'addOnly',
            'fields': [
                {'name': 'prowlarrUrl', 'value': 'http://prowlarr:9696'},
                {'name': 'baseUrl', 'value': 'http://sonarr:8989'},
                {'name': 'apiKey', 'value': '********'},
            ],
        }
        sent = []
        refused = {'/applications/test'}  # Prowlarr's test with the old key it stores

        def request(app, key, endpoint, method='GET', payload=None, **more):
            sent.append((method, endpoint, payload))
            if endpoint in refused:
                raise RuntimeError(f'prowlarr {endpoint}: HTTP 400')
            answers = {'/applications/schema': [], '/applications': [found], '/system/status': {}}
            return answers.get(endpoint, {})

        def configure():
            with (
                mock.patch.object(connect, 'app_key', side_effect=lambda app, root: 'k-' + app),
                mock.patch.object(connect, 'request', side_effect=request),
                mock.patch('builtins.print') as shown,
            ):
                connect.configure_applications(Path('/x'), True, apps=('sonarr',))
            return str(shown.call_args_list)

        said = configure()
        saved = [payload for method, endpoint, payload in sent if method == 'PUT']
        self.assertEqual(len(saved), 1)
        self.assertIn({'name': 'apiKey', 'value': 'k-sonarr'}, saved[0]['fields'])
        self.assertIn('the current one is saved in it', said)
        # Prowlarr refusing the current key too is said, and setup reports the link.
        refused.add('/applications/3')
        root = Path('/x')
        with (
            mock.patch('builtins.print') as shown,
            mock.patch.object(connect, 'app_key', side_effect=lambda app, root: 'k-' + app),
            mock.patch.object(connect, 'request', side_effect=request),
        ):
            with self.assertRaisesRegex(RuntimeError, 'sonarr'):
                connect.configure_applications(root, True, apps=('sonarr',))
        self.assertIn('enter it in Prowlarr (Settings, Apps)', str(shown.call_args_list))

    def test_a_link_to_another_address_is_still_reported(self):
        connect = load_connector()
        existing = [
            {
                'name': 'neko-sonarr',
                'syncLevel': 'addOnly',
                'fields': [
                    {'name': 'prowlarrUrl', 'value': 'http://prowlarr:9696'},
                    {'name': 'baseUrl', 'value': 'http://elsewhere:8989'},
                    {'name': 'apiKey', 'value': '********'},
                ],
            }
        ]
        answers = {
            ('prowlarr', '/applications/schema'): [],
            ('prowlarr', '/applications'): existing,
            ('sonarr', '/system/status'): {},
        }
        with (
            mock.patch.object(connect, 'app_key', side_effect=lambda app, root: 'k-' + app),
            mock.patch.object(
                connect, 'request', side_effect=lambda app, key, endpoint, *a, **k: answers[(app, endpoint)]
            ),
            mock.patch('builtins.print'),
        ):
            with self.assertRaises(RuntimeError) as caught:
                connect.configure_applications(Path('/x'), True, apps=('sonarr',))
        self.assertIn('sonarr', str(caught.exception))

    def test_each_app_gets_its_own_category_field(self):
        connect = load_connector()
        self.assertEqual(
            connect.CATEGORY_FIELDS, {'sonarr': 'tvCategory', 'radarr': 'movieCategory', 'lidarr': 'musicCategory'}
        )
        schema = {
            'implementation': 'QBittorrent',
            'fields': [
                {'name': n}
                for n in ('host', 'port', 'useSsl', 'username', 'password', 'tvCategory', 'tvImportedCategory')
            ],
        }
        posted = []

        def request(app, key, endpoint, method='GET', payload=None, **k):
            if method == 'POST':
                posted.append(payload)
                return payload
            return {'/downloadclient': [], '/downloadclient/schema': [schema]}[endpoint]

        with (
            mock.patch.object(connect.account_store, 'get', return_value={'username': 'u', 'password': 'p'}),
            mock.patch.object(connect, 'app_key', return_value='k'),
            mock.patch.object(connect, 'request', side_effect=request),
            mock.patch('builtins.print'),
        ):
            self.assertIsNone(connect.configure_download_clients(Path('/x'), True, apps=('sonarr',), verify_qbit=False))
        fields = {f['name']: f.get('value') for f in posted[0]['fields']}
        self.assertEqual((fields['tvCategory'], fields['host'], fields['username']), ('tv', 'qbittorrent', 'u'))

    def test_a_typed_qbittorrent_password_is_saved_in_the_apps_and_the_question_says_so(self):
        """The question says the password is kept: it is saved in Sonarr, Radarr and Lidarr
        (their download client), which is how they reach qBittorrent from then on."""
        import questions

        connect = load_connector()
        schema = {
            'implementation': 'QBittorrent',
            'fields': [{'name': n} for n in ('host', 'port', 'username', 'password', 'tvCategory')],
        }
        posted = []

        def request(app, key, endpoint, method='GET', payload=None, **k):
            if method == 'POST':
                posted.append(payload)
                return payload
            return {'/downloadclient': [], '/downloadclient/schema': [schema]}[endpoint]

        typed = {'qbit_password': 'typed-secret', 'qbit_user': ''}
        with (
            mock.patch.object(connect.account_store, 'get', return_value=None),
            mock.patch.object(connect.questions, 'ask', side_effect=lambda key, prompt=None: typed[key]),
            mock.patch.object(connect, 'app_key', return_value='k'),
            mock.patch.object(connect, 'request', side_effect=request),
            mock.patch('builtins.print'),
        ):
            connect.configure_download_clients(Path('/x'), True, apps=('sonarr',), verify_qbit=False)
        saved = {f['name']: f.get('value') for f in posted[0]['fields']}
        self.assertEqual(saved['password'], 'typed-secret')  # kept, in Sonarr
        hint = questions.Q['qbit_password']['hint']
        self.assertNotIn('not kept', hint)
        self.assertIn('Sonarr, Radarr and Lidarr save it', hint)
        self.assertIn('NekoServer saves no copy', hint)


class JellyfinKeyHeaderTests(unittest.TestCase):
    """Jellyfin 12 wants the key in the MediaBrowser Authorization header (Token="..."),
    not in X-Emby-Token alone."""

    def test_a_key_set_as_x_emby_token_is_also_sent_as_the_authorization_token(self):
        import media_libraries

        client = media_libraries.Client('jellyfin')
        client.headers['X-Emby-Token'] = 'key123'
        sent = media_libraries.jellyfin_headers('jellyfin', client.headers)
        self.assertTrue(sent['Authorization'].startswith('MediaBrowser Client="NekoServer"'))
        self.assertIn(', Token="key123"', sent['Authorization'])
        self.assertNotIn('Token=', client.headers['Authorization'])  # the client's own headers are untouched

    def test_a_token_already_in_the_authorization_header_is_kept_once(self):
        import media_libraries

        headers = {'Authorization': 'MediaBrowser Client="x", Token="abc"', 'X-Emby-Token': 'abc'}
        self.assertEqual(media_libraries.jellyfin_headers('jellyfin', headers)['Authorization'].count('Token='), 1)
        self.assertEqual(media_libraries.jellyfin_headers('seerr', {'X-Emby-Token': 'x'}), {'X-Emby-Token': 'x'})


class IndexerProfileTests(unittest.TestCase):
    """Prowlarr's catalogue gives a new indexer app profile 0, which it then refuses
    (HTTP 400): every indexer chosen in the terminal was rejected."""

    def load(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location('media_connect', ROOT / 'media-connect.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_a_chosen_indexer_goes_into_prowlarrs_own_profile_switched_on(self):
        connect = self.load()
        schema = {'name': 'Example', 'appProfileId': 0, 'enable': False, 'fields': []}
        entry = connect.prepared(schema, [{'id': 3, 'name': 'Mine'}, {'id': 1, 'name': 'Standard'}])
        self.assertEqual((entry['appProfileId'], entry['enable']), (1, True))
        self.assertEqual(schema['appProfileId'], 0)  # the catalogue entry is left as it was
        self.assertEqual(connect.prepared(schema, [{'id': 7, 'name': 'Only'}])['appProfileId'], 7)

    def test_no_profile_says_what_to_do(self):
        connect = self.load()
        with self.assertRaisesRegex(RuntimeError, 'Sync Profiles'):
            connect.prepared({'fields': []}, [{'id': 0}])


class ConnectorAnswerSizeTests(unittest.TestCase):
    """The connector reads Prowlarr's multi-MB indexer catalogue whole and names an
    answer that is larger than its limit instead of failing to parse a cut-off one."""

    def load(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location('media_connect', ROOT / 'media-connect.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_a_catalogue_of_several_megabytes_is_parsed(self):
        connect = self.load()
        payload = json.dumps([{'name': 'x' * 100}] * 40000).encode()  # ~4.4 MB
        self.assertGreater(len(payload), 3_000_000)

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return payload[:n]

        with mock.patch.object(connect.OPENER, 'open', return_value=Response()):
            self.assertEqual(len(connect.request('prowlarr', 'k', '/indexer/schema')), 40000)

    def test_an_oversized_answer_is_named(self):
        connect = self.load()

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b'[' + b'1,' * (n // 2)

        with mock.patch.object(connect.OPENER, 'open', return_value=Response()):
            with self.assertRaises(RuntimeError) as caught:
                connect.request('prowlarr', 'k', '/indexer/schema')
        self.assertIn('larger than', str(caught.exception))


class DriveReturnTests(unittest.TestCase):
    """When the SSD or HDD comes back after it disappeared, systemd runs the runtime's
    drive-return, which renews the mount and starts the apps again."""

    config = {
        'data_mount': '/srv/nekoserver',
        'media_mount': '/mnt/nekoserver-media',
        'storage': {
            'data_ssd': {'uuid': 'aaaa-1111', 'fstype': 'ext4'},
            'media_hdd': {'uuid': 'bbbb-2222', 'fstype': 'ext4'},
        },
    }

    def test_the_unit_runs_when_either_drive_appears_after_boot_mounts(self):
        from modules import server_os

        escaped = lambda argv, **_: mock.Mock(
            stdout='dev-disk-by\\x2duuid-' + argv[-1].rsplit('/', 1)[1].replace('-', '\\x2d') + '.device\n'
        )
        devices = server_os.drive_devices(self.config, run=escaped)
        self.assertEqual(
            devices, ['dev-disk-by\\x2duuid-aaaa\\x2d1111.device', 'dev-disk-by\\x2duuid-bbbb\\x2d2222.device']
        )
        text = server_os.drive_unit(Path('/usr/local/lib/nekoserver-os/v1/nekoserver-runtime'), devices)
        self.assertTrue(text.startswith('[Unit]\nDescription=NekoServer '))  # recognised as NekoServer's own
        self.assertIn('After=local-fs.target\n', text)
        self.assertIn(
            'ExecStart=/usr/local/lib/nekoserver-os/v1/nekoserver-runtime drive-return --config /etc/nekoserver-os/drives.json\n',
            text,
        )
        self.assertIn('WantedBy=' + ' '.join(devices) + '\n', text)

    def test_install_writes_the_settings_and_enables_the_unit(self):
        from modules import server_os

        calls, written = [], {}
        run = lambda argv, **_: calls.append(argv) or mock.Mock(stdout='dev-x.device\n', returncode=0)
        with (
            mock.patch.object(server_os.native_runtime, 'deploy', return_value=Path('/rt/nekoserver-runtime')),
            mock.patch.object(server_os, 'check_units'),
            mock.patch.object(server_os, 'safe_path', side_effect=lambda p: Path(p)),
            mock.patch.object(
                server_os, 'atomic_json', side_effect=lambda path, value: written.update({str(path): value})
            ),
            mock.patch.object(server_os, 'write_units', side_effect=lambda units: written.update(units)),
        ):
            server_os.install_drive_return(self.config, Path('/project'), run=run)
        self.assertEqual(written[str(server_os.DRIVE_SETTINGS)]['storage'], self.config['storage'])
        self.assertIn('drive-return', written[server_os.DRIVE_UNIT])
        self.assertIn(['systemctl', 'reenable', server_os.DRIVE_UNIT], calls)


class HddPolicyTests(unittest.TestCase):
    """A media drive that is not an internal spinning SATA disk (a USB case, an SSD)
    keeps its own power settings: setup says so and goes on, instead of "needs you" for
    good with a red alert on the dashboard."""

    def said(self, journal, marker):
        from modules import server_os

        return server_os.hdd_service_said(marker, run=lambda argv, **_: mock.Mock(stdout=journal))

    def test_what_the_service_did_is_shown(self):
        journal = (
            'Starting NekoServer verified media HDD standby policy...\n'
            'Drive power settings: left to the drive itself, as it is connected by USB\n'
        )
        self.assertEqual(
            self.said(journal, 'Drive power settings:'), 'left to the drive itself, as it is connected by USB'
        )
        self.assertEqual(self.said(journal, 'runtime failed'), '')
        # Failures keep their reason, with or without a stage named.
        self.assertEqual(
            self.said(
                'NekoServer runtime failed: HDD standby command refused. No success recorded.\n', 'runtime failed'
            ),
            'HDD standby command refused. No success recorded',
        )
        self.assertEqual(
            self.said('NekoServer runtime failed while checking: Media device changed.\n', 'runtime failed'),
            'while checking: Media device changed',
        )
        from modules import server_os

        def broken(argv, **_):
            raise OSError('no journalctl')

        self.assertEqual(server_os.hdd_service_said('runtime failed', run=broken), '')

    def test_what_the_service_did_is_read_from_its_line_for_programs(self):
        from modules import server_os

        def result(journal):
            return server_os.hdd_result(run=lambda argv, **_: mock.Mock(stdout=journal))

        journal = (
            'Drive power settings: reworded\n'
            'NekoServer HDD policy result: {"applied": false, "said": "left to the drive itself, as it is connected by USB"}\n'
        )
        self.assertEqual(
            result(journal), {'applied': False, 'said': 'left to the drive itself, as it is connected by USB'}
        )
        # A runtime of 2.0.0-rc.13 or earlier writes no such line: none is made up.
        self.assertIsNone(result('Drive power settings: left to the drive itself, as it is connected by USB\n'))
        self.assertIsNone(result('NekoServer HDD policy result: not json\n'))
        self.assertEqual(server_os.HDD_RESULT, 'NekoServer HDD policy result: ')


class GatewayStateOwnerTests(unittest.TestCase):
    """After Linux is reinstalled, its caddy account gets another number: the gateway's
    certificates on the SSD are handed over when NekoServer itself gave them the old one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state, self.ledger = root / 'caddy-state', root / 'lan-managed.json'
        (self.state / 'caddy/pki').mkdir(parents=True)
        (self.state / 'caddy/pki/root.crt').write_text('ca')
        self.me = os.stat(self.state)
        self.caddy = mock.Mock(pw_uid=995, pw_gid=989)

    def test_an_earlier_installs_files_are_taken_over(self):
        import gateway_tools

        self.ledger.write_text(json.dumps({'uid': self.me.st_uid, 'gid': self.me.st_gid}))
        changed = []
        with (
            mock.patch.object(gateway_tools.pwd, 'getpwuid', side_effect=KeyError),
            mock.patch.object(
                gateway_tools.os,
                'chown',
                side_effect=lambda p, u, g, follow_symlinks=True: changed.append((Path(p).name, u, g)),
            ),
        ):
            said = gateway_tools.adopt_state(self.state, self.caddy, self.ledger)
        self.assertIn('the certificate from before Linux was reinstalled is used again', said)
        self.assertEqual({name for name, _, _ in changed}, {'caddy-state', 'caddy', 'pki', 'root.crt'})
        self.assertEqual({(u, g) for _, u, g in changed}, {(995, 989)})

    def test_the_old_number_now_another_accounts_changes_nothing(self):
        """The SSD moved to a reinstalled PC where the old caddy number belongs to some other
        package's account (Fedora: "unbound"): the record proves the files are NekoServer's."""
        import gateway_tools

        self.ledger.write_text(json.dumps({'uid': self.me.st_uid, 'gid': self.me.st_gid}))
        changed = []
        with (
            mock.patch.object(gateway_tools.pwd, 'getpwuid', return_value=mock.Mock(pw_name='unbound')),
            mock.patch.object(
                gateway_tools.os,
                'chown',
                side_effect=lambda p, u, g, follow_symlinks=True: changed.append(Path(p).name),
            ),
        ):
            gateway_tools.adopt_state(self.state, self.caddy, self.ledger)
        self.assertEqual(set(changed), {'caddy-state', 'caddy', 'pki', 'root.crt'})

    def test_files_of_an_owner_never_recorded_stay(self):
        import gateway_tools

        with mock.patch.object(gateway_tools.os, 'chown') as chown:
            # NekoServer never gave them that owner: whether or not an account has the number here.
            self.ledger.write_text(json.dumps({'uid': self.me.st_uid + 1, 'gid': self.me.st_gid}))
            with (
                mock.patch.object(gateway_tools.pwd, 'getpwuid', return_value=mock.Mock(pw_name='alice')),
                self.assertRaisesRegex(RuntimeError, 'another account .alice..*chown -R caddy:caddy'),
            ):
                gateway_tools.adopt_state(self.state, self.caddy, self.ledger)
            with (
                mock.patch.object(gateway_tools.pwd, 'getpwuid', side_effect=KeyError),
                self.assertRaisesRegex(RuntimeError, 'belong to another account'),
            ):
                gateway_tools.adopt_state(self.state, self.caddy, self.ledger)
            # One file inside was given to someone else since.
            self.ledger.write_text(json.dumps({'uid': self.me.st_uid, 'gid': self.me.st_gid}))
            real = os.lstat

            def given_away(path, *a, **k):
                found = real(path, *a, **k)
                if Path(path).name != 'root.crt':
                    return found
                return mock.Mock(st_uid=found.st_uid + 1, st_gid=found.st_gid, st_mode=found.st_mode)

            with (
                mock.patch.object(gateway_tools.os, 'lstat', side_effect=given_away),
                mock.patch.object(gateway_tools.pwd, 'getpwuid', side_effect=KeyError),
                self.assertRaisesRegex(RuntimeError, 'belong to another account'),
            ):
                gateway_tools.adopt_state(self.state, self.caddy, self.ledger)
        chown.assert_not_called()


class GatewayRecordOnTheSystemDiskTests(unittest.TestCase):
    """The SSD broke and was replaced (RECOVERY.md): the gateway's files on the system disk
    are still the ones NekoServer wrote, and the copy of its record there proves it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.file = root / 'lan.json'
        self.file.write_text('old settings')
        self.ssd, self.copy = root / 'ssd/lan-managed.json', root / 'etc/lan-managed.json'
        self.copy.parent.mkdir()
        self.copy.write_text(json.dumps({'sha256': {str(self.file): hashlib.sha256(b'old settings').hexdigest()}}))

    def test_a_new_ssd_leaves_the_files_rewritable(self):
        import gateway_tools

        gateway_tools.preflight({self.file: 'new settings'}, self.ssd, self.copy)
        self.assertEqual(gateway_tools.managed(self.ssd, self.copy), json.loads(self.copy.read_text()))

    def test_the_ssds_own_record_comes_first_and_a_strangers_file_still_stops(self):
        import gateway_tools

        self.ssd.parent.mkdir()
        self.ssd.write_text(json.dumps({'sha256': {str(self.file): 'not it'}, 'uid': 5, 'gid': 5}))
        self.assertEqual(gateway_tools.managed(self.ssd, self.copy)['uid'], 5)
        with self.assertRaisesRegex(RuntimeError, 'no record of writing them.*sudo rm'):
            gateway_tools.preflight({self.file: 'new settings'}, self.ssd, self.copy)
        self.copy.unlink()
        with self.assertRaisesRegex(RuntimeError, 'no record of writing them.*sudo rm'):
            gateway_tools.preflight({self.file: 'new settings'}, self.ssd / 'none', self.copy)

    def test_a_file_under_nekoservers_own_name_is_set_aside_and_rewritten(self):
        """An earlier install's unit or settings with no record anywhere (Linux reinstalled,
        or the SSD replaced): NekoServer's by name, kept beside itself and written anew instead
        of stopping setup with a sudo rm to type."""
        import gateway_tools

        own = Path(self.tmp.name) / 'etc/nekoserver-gateway/lan.json'
        own.parent.mkdir()
        own.write_text('an earlier release wrote this')
        unit = Path(self.tmp.name) / 'systemd/nekoserver-gateway-lan.service'
        unit.parent.mkdir()
        unit.write_text('[Unit]\nold\n')
        self.copy.unlink()
        aside = gateway_tools.preflight(
            {own: 'new settings', unit: '[Unit]\nnew\n', self.file: 'old settings'}, self.ssd / 'none', self.copy
        )
        self.assertEqual(aside, [str(own), str(unit)])
        kept = Path(self.tmp.name) / 'kept-units'
        notes = gateway_tools.set_aside(aside, stamp='20261101T001000', units=unit.parent, kept_units=kept)
        self.assertEqual(own.with_name('lan.json.before-20261101T001000').read_text(), 'an earlier release wrote this')
        # A unit's copy is never kept in systemd's folder: there it would name an old
        # release, and the upgrade's check would fail on it.
        self.assertEqual((kept / 'nekoserver-gateway-lan.service.before-20261101T001000').read_text(), '[Unit]\nold\n')
        self.assertEqual([p.name for p in unit.parent.iterdir()], ['nekoserver-gateway-lan.service'])
        self.assertEqual(len(notes), 2)
        self.assertIn('a copy of the one before is at ' + str(own) + '.before-20261101T001000', notes[0])
        # A file of someone else's (outside NekoServer's name) still stops setup, by name.
        with self.assertRaisesRegex(RuntimeError, f'no record of writing them: {re.escape(str(self.file))}\\. '):
            gateway_tools.preflight({own: 'newer', self.file: 'new settings'}, self.ssd / 'none', self.copy)


class NextcloudFirstInstallTests(unittest.TestCase):
    """Nextcloud's image installs it on its first start only; when its database was out of
    reach then, setup finishes the install instead of leaving it "not installed" for good."""

    BASE = ['docker', 'compose', '-p', 'neko-nextcloud']

    def fake(self, installed, logs):
        calls = []
        state = {'installed': installed}

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[-3:] == ['occ', 'status', '--output=json']:
                return mock.Mock(
                    returncode=0, stdout='{"installed":' + ('true' if state['installed'] else 'false') + '}'
                )
            if 'logs' in argv:
                return mock.Mock(returncode=0, stdout=logs)
            return mock.Mock(returncode=0, stdout='')

        return run, calls, state

    def test_an_installed_nextcloud_is_left_alone(self):
        from modules import nextcloud

        run, calls, _ = self.fake(True, '')
        with mock.patch.object(nextcloud, 'checked_run') as checked:
            self.assertFalse(nextcloud.finish_install(self.BASE, lambda m: None, run=run))
        checked.assert_not_called()

    def test_a_given_up_first_install_is_finished_with_the_images_own_settings(self):
        from modules import nextcloud

        run, calls, state = self.fake(False, 'Retrying install...\nInstalling of nextcloud failed!\n')
        logged = []
        with mock.patch.object(
            nextcloud, 'checked_run', side_effect=lambda argv, *a: state.update(installed=True)
        ) as checked:
            self.assertTrue(nextcloud.finish_install(self.BASE, logged.append, run=run, sleep=lambda s: None))
        argv = checked.call_args[0][0]
        self.assertEqual(argv[:9], self.BASE + ['exec', '-T', '-u', 'www-data', 'nextcloud'])
        self.assertIn('maintenance:install', argv[-1])
        self.assertIn('"$NEXTCLOUD_ADMIN_PASSWORD"', argv[-1])  # from the container, never on our command line
        self.assertIn('trusted_domains', argv[-1])
        self.assertIn('Setup finishes it now', logged[0])

    def test_a_password_starting_with_a_dash_reaches_occ_as_the_options_own_value(self):
        # A password starting with "-" after a separate --admin-pass is read by occ as an
        # option ("--admin-pass option requires a value"), and Nextcloud never installs. Here
        # the install line runs in a real sh, with a php that writes down its arguments, on a
        # server whose image gave up installing and started Apache ("resuming normal operations").
        import shutil

        from modules import nextcloud

        if not shutil.which('sh'):
            self.skipTest('needs sh')
        values = {
            'NEXTCLOUD_ADMIN_USER': '-admin',
            'NEXTCLOUD_ADMIN_PASSWORD': '-pw_1',
            'POSTGRES_DB': '-db',
            'POSTGRES_USER': '-dbuser',
            'POSTGRES_PASSWORD': '--dbpw',
            'POSTGRES_HOST': '-host',
            'NEXTCLOUD_TRUSTED_DOMAINS': 'localhost -name',
        }
        run, _, state = self.fake(False, 'AH00094: Command line: apache2 -D FOREGROUND\nresuming normal operations\n')
        with tempfile.TemporaryDirectory() as tmp:
            php, said = Path(tmp) / 'php', Path(tmp) / 'said'
            php.write_text(
                '#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done >> "$SAID"\nprintf "end\\n" >> "$SAID"\n'
            )
            php.chmod(0o755)
            env = {'PATH': tmp + os.pathsep + os.environ.get('PATH', ''), 'SAID': str(said), **values}

            def install(argv, *args):
                subprocess.run(['sh', '-c', argv[-1]], env=env, check=True, timeout=30)
                state.update(installed=True)

            with mock.patch.object(nextcloud, 'checked_run', side_effect=install):
                self.assertTrue(nextcloud.finish_install(self.BASE, lambda m: None, run=run, sleep=lambda s: None))
            calls = [c.split('\n')[:-1] for c in said.read_text().split('end\n')[:-1]]
        setup = calls[0]
        self.assertEqual(setup[:2], ['occ', 'maintenance:install'])
        for option, name in [
            ('--admin-user', 'NEXTCLOUD_ADMIN_USER'),
            ('--admin-pass', 'NEXTCLOUD_ADMIN_PASSWORD'),
            ('--database-name', 'POSTGRES_DB'),
            ('--database-user', 'POSTGRES_USER'),
            ('--database-pass', 'POSTGRES_PASSWORD'),
            ('--database-host', 'POSTGRES_HOST'),
        ]:
            self.assertIn(option + '=' + values[name], setup)  # one argument: never read as an option
            self.assertNotIn(option, setup)
        self.assertEqual(
            calls[1:],
            [
                ['occ', 'config:system:set', 'trusted_domains', '0', '--value=localhost'],
                ['occ', 'config:system:set', 'trusted_domains', '1', '--value=-name'],
            ],
        )

    def test_an_install_still_running_is_waited_for_then_named(self):
        from modules import nextcloud

        clock = iter(range(0, 10000, 100))
        run, _, _ = self.fake(False, 'Initializing nextcloud 33.0.10.1 ...\n')  # the image is still installing
        with (
            mock.patch.object(nextcloud, 'checked_run') as checked,
            self.assertRaisesRegex(RuntimeError, 'did not finish installing within 15 minutes.*docker logs'),
        ):
            nextcloud.finish_install(self.BASE, lambda m: None, run=run, sleep=lambda s: None, now=lambda: next(clock))
        checked.assert_not_called()

    def test_a_status_or_log_read_that_hangs_while_it_starts_is_waited_through(self):
        import subprocess

        from modules import nextcloud

        answered = self.fake(True, '')[0]
        hung = iter([True, True, False])  # the first status read, then its log read, hang

        def run(argv, **kwargs):
            if next(hung, False):
                raise subprocess.TimeoutExpired(argv, kwargs.get('timeout'))
            return answered(argv, **kwargs)

        with mock.patch.object(nextcloud, 'checked_run') as checked:
            self.assertFalse(nextcloud.finish_install(self.BASE, lambda m: None, run=run, sleep=lambda s: None))
        checked.assert_not_called()


class NextcloudReinstalledLinuxTests(unittest.TestCase):
    """Linux reinstalled and the SSD kept, the settings made anew: Nextcloud's administrator
    (named by the account store on the SSD) is taken back, so the install is not refused."""

    def test_the_installed_administrator_is_taken_back_into_the_settings(self):
        from modules import nextcloud

        owned = {'settings': {'admin_user': 'neko_12ab', 'image': 'nextcloud:33-apache'}}
        chosen = {'username': 'neko_12ab'}
        saved, said = [], []
        opts = {'enabled': True, 'admin_user': 'admin'}
        self.assertTrue(nextcloud.adopt_admin(opts, owned, chosen, lambda: saved.append(1), said.append))
        self.assertEqual(opts['admin_user'], 'neko_12ab')
        self.assertEqual(saved, [1])
        self.assertIn('Setup put that name in it', said[0])
        # A name the person chose themselves, or an installed name the store does not know, is left to the check.
        for opts, chosen in (
            ({'admin_user': 'alice'}, {'username': 'neko_12ab'}),
            ({}, {'username': 'other'}),
            ({}, None),
            ({'admin_user': 'neko_12ab'}, {'username': 'neko_12ab'}),  # already the installed one
        ):
            self.assertFalse(nextcloud.adopt_admin(opts, owned, chosen, lambda: saved.append(2), said.append))
        self.assertEqual(saved, [1])

    def test_a_name_setup_made_up_for_an_earlier_server_is_replaced_too(self):
        # A PC whose settings came from its earlier server, given the SSD of another one: the
        # settings name that earlier server's generated administrator, the installed Nextcloud
        # has this SSD's, and the store on the SSD confirms the installed one.
        from modules import nextcloud

        owned = {'settings': {'admin_user': 'neko_6d72bdeaa6a2', 'image': 'nextcloud:33-apache'}}
        opts = {'admin_user': 'neko_ca69ea7c1642'}
        saved = []
        self.assertTrue(
            nextcloud.adopt_admin(
                opts, owned, {'username': 'neko_6d72bdeaa6a2'}, lambda: saved.append(1), lambda m: None
            )
        )
        self.assertEqual(opts['admin_user'], 'neko_6d72bdeaa6a2')
        self.assertEqual(saved, [1])

    def test_an_empty_files_folder_on_a_new_hdd_is_given_back_to_nextcloud(self):
        # A replaced HDD whose cloud/files is root's: Nextcloud (www-data) cannot write and
        # answers 503, so the folder is given back to it instead of waiting 15 minutes.
        from modules import nextcloud

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(nextcloud.os, 'chown') as chown:
            config = {'media_mount': tmp}
            said = []
            self.assertTrue(nextcloud.files_folder_given_back(config, said.append))
            files = Path(tmp) / 'cloud/files'
            for marker in nextcloud.DATA_MARKERS:
                self.assertIn('Nextcloud data directory', (files / marker).read_text())
            self.assertEqual(chown.call_args_list[-1].args, (files, nextcloud.WWW_DATA, nextcloud.WWW_DATA))
            self.assertIn('--recover', said[0])
            # A folder with files in it (the same HDD as before) is left exactly as it is.
            (files / 'alice').mkdir()
            chown.reset_mock()
            self.assertFalse(nextcloud.files_folder_given_back(config, said.append))
            chown.assert_not_called()

    def test_the_accounts_get_their_folders_on_the_new_hdd_and_the_old_listing_is_dropped(self):
        # With the folder given back, Nextcloud's database still lists the old HDD's folders:
        # without its `files` folder made again an account refuses every upload ("Could not
        # create path"), the monthly check's test file too. "Mary Smith" and "o'brien" are
        # accounts too.
        from modules import nextcloud

        table = (
            'Starting scan for user 1 out of 1 ({name})\n'
            '+---------+-------+-----+---------+---------+--------+--------------+\n'
            '| Folders | Files | New | Updated | Removed | Errors | Elapsed time |\n'
            '+---------+-------+-----+---------+---------+--------+--------------+\n'
            '| 3       | 5     | 0   | 0       | 0       | {errors}      | 00:00:01     |\n'
        )
        listed = json.dumps({'neko_6d72bdeaa6a2': 'x', 'alice': 'Alice', 'Mary Smith': 'Mary', "o'brien": 'O'})
        errors = {}
        scans = []

        def run(argv, **kw):
            if 'user:list' in argv:
                return mock.Mock(returncode=0, stdout=listed, stderr='')
            scans.append(argv[-3:])
            if 'maintenance:data-fingerprint' in argv and errors.get('fingerprint'):
                return mock.Mock(returncode=1, stdout='', stderr='')
            # occ files:scan ends with 0 even when its table counts errors.
            return mock.Mock(returncode=0, stdout=table.format(name=argv[-1], errors=errors.get(argv[-1], 0)))

        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp) / 'cloud/files'
            with mock.patch.object(
                nextcloud, 'ensure_directory', lambda path, *a: path.mkdir(parents=True, exist_ok=True)
            ):
                said = []
                self.assertEqual(nextcloud.account_folders_given_back(['compose'], files, said.append, run=run), 4)
                self.assertTrue((files / 'Mary Smith/files').is_dir() and (files / "o'brien/files").is_dir())
                # Each account scanned on its own, its name one argument after "--".
                self.assertIn(['files:scan', '--', 'Mary Smith'], scans)
                self.assertIn('4 accounts', said[0])
                self.assertIn('so uploads work', said[0])
                # Synced computers are told once to keep their files, before the first scan drops
                # the lost files from the list. When that fails, no list is touched.
                told = ['php', 'occ', 'maintenance:data-fingerprint']
                self.assertEqual((scans[0], scans.count(told)), (told, 1))
                errors['fingerprint'] = 1
                scans.clear()
                with self.assertRaisesRegex(RuntimeError, 'files on your synced computers \\(error 1\\)'):
                    nextcloud.account_folders_given_back(['compose'], files, said.append, run=run)
                self.assertEqual(scans, [told])
                del errors['fingerprint']
                # A scan that counts errors (exit code 0): not done, and said which.
                errors["o'brien"] = 2
                with self.assertRaisesRegex(RuntimeError, "o'brien \\(its file scan found 2 errors\\)"):
                    nextcloud.account_folders_given_back(['compose'], files, said.append, run=run)
        # A name Nextcloud would not accept is named, not left out.
        listed = json.dumps({'alice': 'Alice', '../evil': 'x'})
        with self.assertRaisesRegex(RuntimeError, "not valid account names: '../evil'"):
            nextcloud.listed_accounts(['compose'], run)
        self.assertIsNone(nextcloud.scan_errors('Scanned nothing\n'))

    def test_accounts_the_restored_database_lists_get_their_missing_folders(self):
        # A whole-server restore onto new drives, Nextcloud's database copy put back
        # (RECOVERY.md): the new HDD's files folder is not empty, yet a restored account may
        # have no `files` folder, and Nextcloud then refuses every upload (PUT 403). Setup's
        # Nextcloud step makes each missing folder and scans that account; a folder that is
        # there is never touched or scanned.
        from modules import nextcloud

        table = (
            '| Folders | Files | New | Updated | Removed | Errors | Elapsed time |\n'
            '| 1       | 0     | 0   | 0       | 0       | 0      | 00:00:01     |\n'
        )
        # occ user:list --info, as Nextcloud 35 answers: carol never signed in (dave neither,
        # as an older Nextcloud says it).
        listed = json.dumps(
            {
                'alice': {'display_name': 'Alice', 'last_seen': '2026-11-20T10:00:00+00:00'},
                'neko_530a354d3d6b': {'display_name': 'x', 'last_seen': '2026-11-01T09:00:00+00:00'},
                'bob': {'display_name': 'Bob', 'last_seen': '2026-11-02T09:00:00+00:00'},
                'carol': {'display_name': 'Carol', 'last_seen': 'never'},
                'dave': {'display_name': 'Dave', 'last_seen': '1970-01-01T00:00:00+00:00'},
            }
        )
        scans = []

        def run(argv, **kw):
            if 'user:list' in argv:
                self.assertIn('--info', argv)
                return mock.Mock(returncode=0, stdout=listed, stderr='')
            scans.append(argv[-1])
            return mock.Mock(returncode=0, stdout=table)

        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp) / 'cloud/files'
            (files / 'alice/files').mkdir(parents=True)
            (files / 'alice/files/note.txt').write_text('mine')
            (files / 'neko_530a354d3d6b/cache').mkdir(parents=True)  # what a new HDD may hold
            made = []

            def ensure(path, mode, uid, gid):
                made.append((path, mode, uid, gid))
                path.mkdir(parents=True, exist_ok=True)

            said = []
            with mock.patch.object(nextcloud, 'ensure_directory', ensure):
                self.assertEqual(nextcloud.account_folders_missing(['compose'], files, said.append, run=run), 2)
                self.assertEqual(scans, ['maintenance:data-fingerprint', 'neko_530a354d3d6b', 'bob'])
                self.assertEqual([m[0] for m in made], [files / 'neko_530a354d3d6b/files', files / 'bob/files'])
                self.assertTrue(all(m[1:] == (0o755, nextcloud.WWW_DATA, nextcloud.WWW_DATA) for m in made))
                self.assertEqual((files / 'alice/files/note.txt').read_text(), 'mine')
                self.assertIn('2 accounts', said[0])
                # Every folder there (an ordinary run): nothing made, scanned or said, and synced
                # computers are told nothing.
                scans.clear(), said.clear()
                self.assertEqual(nextcloud.account_folders_missing(['compose'], files, said.append, run=run), 0)
                self.assertEqual((scans, said), ([], []))
                # Never signed in (carol, dave): no folder made, so Nextcloud gives the account
                # its welcome files at the first sign-in.
                self.assertFalse((files / 'carol').exists() or (files / 'dave').exists())

        # It runs on every setup run, an unattended upgrade too: occ failing is said and the
        # step goes on (the given-back repair still raises, see the test below).
        said = []

        def failing(argv, **kw):
            return mock.Mock(returncode=1, stdout='', stderr='')

        self.assertEqual(nextcloud.account_folders_missing(['compose'], Path('/nonexistent'), said.append, failing), 0)
        self.assertIn('could not check that every account has its folder', said[0])
        self.assertIn('ended with error 1', said[0])

        # The step: a first install makes no folders and tells synced computers of an earlier
        # server to keep their files; a given-back files folder makes them all;
        # any later run makes the missing ones.
        with (
            mock.patch.object(nextcloud, 'finish_files_folder') as given,
            mock.patch.object(nextcloud, 'account_folders_missing') as missing,
            mock.patch.object(nextcloud.nextcloud_restore, 'computers_keep_their_files') as told,
            mock.patch.object(nextcloud, 'cloud_files', return_value='/nonexistent/cloud/files'),
            tempfile.TemporaryDirectory() as d,
        ):
            folder, note = Path(d), Path(d) / nextcloud.NEW_NOTE
            note.touch()
            # Telling them failed: said, and the note stays, so the next run tells them.
            told.side_effect, said = RuntimeError('error 1'), []
            nextcloud.account_folders(['compose'], {}, folder, False, said.append)
            self.assertEqual((said, note.exists()), ([nextcloud.NEW_NOT_TOLD], True))
            told.reset_mock(side_effect=True)
            nextcloud.account_folders(['compose'], {}, folder, False, print)
            self.assertEqual((given.call_count, missing.call_count, told.call_count), (0, 0, 1))
            self.assertFalse(note.exists())
            note.touch()
            nextcloud.account_folders(['compose'], {}, folder, True, print)
            self.assertEqual((given.call_count, missing.call_count, note.exists()), (1, 0, False))
            nextcloud.account_folders(['compose'], {}, folder, False, print)
            self.assertEqual((given.call_count, missing.call_count, told.call_count), (1, 1, 1))
        source = Path(nextcloud.__file__).read_text()
        self.assertIn('account_folders(base, config, folder, given_back, ctx.log)', source)

    def test_an_interrupted_recovery_finishes_at_the_next_setup_run(self):
        # Setup stopped between giving the folder back and making the accounts' folders (occ
        # timed out, say): the next run sees .ncdata/.ocdata, and only the note tells it the
        # folders are still to be made, or uploads stay refused.
        from modules import nextcloud

        hdd = ('hdd-uuid', 'ext4', '')
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(nextcloud.os, 'chown'),
            mock.patch.object(nextcloud, 'mounted_identity', return_value=hdd),
        ):
            config, note, said = {'media_mount': tmp}, Path(tmp) / 'ssd-note.json', []
            self.assertTrue(nextcloud.files_folder_given_back(config, said.append, note))
            self.assertEqual(json.loads(note.read_text())['filesystem'], list(hdd))
            # Setup stops here. At the next run the folder is no longer empty, but the note says
            # the accounts' folders are still to be made, on this same HDD.
            self.assertFalse(nextcloud.files_folder_given_back(config, said.append, note))
            self.assertTrue(nextcloud.recovery_pending(config, note, said.append))
            self.assertIn("stopped before it had made the accounts' folders", said[-1])

    def test_a_note_about_another_hdd_is_dropped(self):
        from modules import nextcloud

        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp) / 'note.json'
            note.write_text(json.dumps({'format': nextcloud.RECOVERY_FORMAT, 'filesystem': ['old-uuid', 'ext4', '']}))
            with mock.patch.object(nextcloud, 'mounted_identity', return_value=('new-uuid', 'ext4', '')):
                self.assertFalse(nextcloud.recovery_pending({'media_mount': tmp}, note, self.fail))
            self.assertFalse(note.exists())
            self.assertFalse(nextcloud.recovery_pending({'media_mount': tmp}, note, self.fail))  # no note: nothing

    def test_the_note_goes_only_once_the_folders_are_made_and_the_list_refreshed(self):
        # The note is removed only after account_folders_given_back, which raises on any
        # failure, so a failed listing or scan keeps it for the next run.
        from modules import nextcloud

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / nextcloud.RECOVERY_NOTE).write_text('{}')
            config = {'media_mount': tmp}
            with (
                mock.patch.object(nextcloud, 'account_folders_given_back', side_effect=RuntimeError('scan failed')),
                self.assertRaises(RuntimeError),
            ):
                nextcloud.finish_files_folder(['compose'], config, folder, self.fail)
            self.assertTrue((folder / nextcloud.RECOVERY_NOTE).exists())  # kept for the next run
            with mock.patch.object(nextcloud, 'account_folders_given_back', return_value=1):
                nextcloud.finish_files_folder(['compose'], config, folder, self.fail)
            self.assertFalse((folder / nextcloud.RECOVERY_NOTE).exists())

    def test_accounts_that_cannot_be_listed_are_an_error_never_none(self):
        # A failed occ user:list is a failure, not "no accounts": setup must not say the
        # folders of its 0 account(s) were made.
        from modules import nextcloud

        def answering(code=0, out=''):
            return lambda argv, **kw: mock.Mock(returncode=code, stdout=out, stderr='')

        def timing_out(argv, **kw):
            raise subprocess.TimeoutExpired('occ', 120)

        cases = (
            ('ended with error 1', answering(code=1)),
            ('not a list of accounts', answering(out='PHP Fatal error: database is locked')),
            ('not a list of accounts', answering(out='"alice"')),
            ('did not answer within 2 minutes', timing_out),
        )
        for why, run in cases:
            with self.subTest(why), mock.patch.object(nextcloud, 'checked_run') as scanned:
                said = []
                with self.assertRaisesRegex(
                    RuntimeError, f'did not say which accounts it has \\(.*{why}.*install\\.sh'
                ):
                    nextcloud.account_folders_given_back(['compose'], Path('/nonexistent'), said.append, run=run)
                scanned.assert_not_called()
                self.assertEqual(said, [])

    def test_occ_answers_with_php_warnings_around_them_are_read(self):
        """PHP prints its warnings on occ's output, before the JSON answer (with a
        "{closure}" of their own) or after it: status() read no answer then, and setup
        waited 15 minutes for Nextcloud to finish installing, then failed."""
        from modules import nextcloud

        warning = (
            'PHP Deprecated:  Creation of dynamic property in {closure}() in '
            '/var/www/html/lib/private/AppFramework/Utility/SimpleContainer.php on line 108\n'
        )
        answer = '{"installed":true,"version":"31.0.4.1","maintenance":false}'
        for out in (
            warning + answer + '\n',
            answer + '\nPHP Warning:  Undefined array key "x" in /var/www/html/config/config.php on line 5\n',
            warning + '  ' + answer + '\n' + warning,
        ):
            with self.subTest(out=out[:30]):
                run = lambda argv, **kw: mock.Mock(returncode=0, stdout=out)  # noqa: E731
                self.assertEqual(nextcloud.status(['compose'], run), json.loads(answer))
        self.assertIsNone(nextcloud.status(['compose'], lambda argv, **kw: mock.Mock(returncode=0, stdout=warning)))

    def test_accounts_named_only_with_digits_are_listed(self):
        """occ user:list answers {name: display name}; PHP writes one whose names are
        exactly "0", "1"... as a JSON list of the display names, which was read as no list
        of accounts, so their folders were never made."""
        from modules import nextcloud

        for out, names in (
            ('["Mary Smith","Bob"]\n', ['0', '1']),
            ('{"1":"One","2":"Two"}\n', ['1', '2']),
            ('PHP Notice:  in {closure}()\n{"alice":"Alice","0":"Zero"}\nPHP Warning:  x\n', ['alice', '0']),
        ):
            with self.subTest(out=out):
                run = lambda argv, **kw: mock.Mock(returncode=0, stdout=out)  # noqa: E731
                self.assertEqual(nextcloud.listed_accounts(['compose'], run), names)

    def test_the_refusal_names_what_differs(self):
        from modules import nextcloud

        recorded = {
            'image': 'nextcloud:33-apache',
            'admin_user': 'alice',
            'trusted_hosts': ['localhost'],
            'public_url': '',
        }
        self.assertEqual(nextcloud.settings_changed(recorded, dict(recorded)), '')
        self.assertEqual(
            nextcloud.settings_changed(recorded, {**recorded, 'admin_user': 'bob', 'public_url': 'https://x'}),
            "admin_user: 'alice' is now 'bob', public_url: '' is now 'https://x'",
        )


class RestoreListChoiceTests(unittest.TestCase):
    """After a new HDD the weekly copy's newest list names no files: the menu says so and
    recommends the last backup that lists files."""

    @staticmethod
    def inventory(folder, stamp, files):
        import gzip

        path = folder / saved_files.INVENTORY_DIR / f'{stamp}.json.gz'
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {'format': 'neko-inventory-v2', 'files': {k: {'copy': k, 'sha256': '0' * 64} for k in files}}
        with gzip.open(path, 'wt') as stream:
            json.dump(payload, stream)
        return path

    def test_the_last_backup_with_files_is_recommended_over_an_empty_newest_one(self):
        wizard = recovery_wizard_module()
        with tempfile.TemporaryDirectory() as tmp:
            empty = self.inventory(Path(tmp), '20261101T120000Z', [])
            full = self.inventory(Path(tmp), '20261025T120000Z', ['a.txt', 'b.txt'])
            listed = wizard.inventories(tmp)
            self.assertEqual([p for p, _ in listed], [empty, full])
            said = []
            scope = wizard.restore_scope(listed, lambda _: '1', said.append)
            self.assertEqual(scope[:2], ('as_of', full))
            self.assertIn('lists no files', '\n'.join(said))
            self.assertIn('(recommended)', next(line for line in said if 'As of the backup of' in line))
            # With files in the newest list, the last backup is recommended as before.
            self.inventory(Path(tmp), '20261101T130000Z', ['a.txt'])
            said.clear()
            scope = wizard.restore_scope(wizard.inventories(tmp), lambda _: '1', said.append)
            self.assertEqual(scope[0], 'as_of')
            self.assertTrue(any('As of the last backup' in line and '(recommended)' in line for line in said))


def recovery_wizard_module():
    import recovery_wizard

    return recovery_wizard


class RecoveryMenuStopTests(unittest.TestCase):
    def test_a_terminal_closed_ends_the_menu_the_way_ctrl_c_does(self):
        # A restore from the USB drive cut off by a kill must not leave the drive mounted
        # read-only, or every weekly copy after it fails to mount the drive.
        import signal

        import recovery_wizard

        before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        try:
            recovery_wizard.stop_on_sigterm()
            for s in before:
                handler = signal.getsignal(s)
                with self.assertRaises(KeyboardInterrupt):
                    handler(s, None)
        finally:
            for s, handler in before.items():
                signal.signal(s, handler)


class NextcloudUpgradeTests(unittest.TestCase):
    """A new release may change how Nextcloud's containers are run; with the same settings
    in my-config.json that is applied, not taken for a changed setting."""

    def test_settings_are_read_back_from_an_older_install(self):
        from modules import nextcloud

        config = {
            'data_mount': '/srv/x',
            'media_mount': '/mnt/x',
            'nextcloud': {'trusted_hosts': ['localhost', 'nas.home'], 'public_url': 'https://nas.home:8447'},
        }
        older = {
            'format': 'neko-nextcloud-v1',
            'image': 'nextcloud:31-apache',
            'model': nextcloud.model(config, 'nextcloud:31-apache'),
        }
        older['model']['services']['cron'].pop('init')  # as an earlier release wrote it
        self.assertEqual(nextcloud.settings_of(older), nextcloud.settings(config, 'nextcloud:31-apache'))
        changed = dict(config, nextcloud={'trusted_hosts': ['localhost']})
        self.assertNotEqual(nextcloud.settings_of(older), nextcloud.settings(changed, 'nextcloud:31-apache'))
        recorded = dict(older, settings=nextcloud.settings(config, 'nextcloud:31-apache'))
        self.assertEqual(nextcloud.settings_of(recorded), nextcloud.settings(config, 'nextcloud:31-apache'))


class NextcloudCronStopTests(unittest.TestCase):
    """Nextcloud's cron container runs behind an init process, so a stop signal reaches
    crond (as PID 1 it would ignore it and be killed after 60 s, exit 137)."""

    def test_the_cron_service_has_an_init_process(self):
        from modules import nextcloud

        config = {'data_mount': '/srv/x', 'media_mount': '/mnt/x', 'nextcloud': {}}
        services = nextcloud.model(config, 'nextcloud:31')['services']
        self.assertIs(services['cron']['init'], True)
        self.assertEqual(services['cron']['stop_signal'], 'SIGTERM')  # the Apache image's own is SIGWINCH
        self.assertEqual(services['cron']['entrypoint'], '/cron.sh')


class IsolatedRestoreNetworkTests(unittest.TestCase):
    """The restore test's network must let this PC reach the published port (Docker
    publishes nothing on an "internal" network) while the restored app has no way out."""

    def test_the_test_network_publishes_but_does_not_masquerade(self):
        import recovery_tools

        model = {
            'services': {
                'immich-server': {'image': 'immich', 'environment': {'IMMICH_VERSION': 'v3'}},
                'database': {'image': 'pg', 'environment': {}},
            }
        }
        meta = {'source_upload': '/x/upload', 'source_database': '/x/db'}
        with mock.patch.object(recovery_tools, 'validate_model'):
            isolated = recovery_tools.isolated_model(model, meta, Path('/w'), 2284)
        network = isolated['networks']['default']
        self.assertNotIn('internal', network)
        self.assertEqual(
            network['driver_opts'],
            {
                'com.docker.network.bridge.enable_ip_masquerade': 'false',
                'com.docker.network.bridge.name': 'neko-rt-2284',  # named, for the firewall rules
            },
        )
        self.assertEqual(
            isolated['services']['immich-server']['ports'],
            [{'target': 2283, 'published': '2284', 'host_ip': '127.0.0.1', 'protocol': 'tcp'}],
        )

    def test_the_restored_app_can_not_reach_this_pc_or_the_network(self):
        # Without these rules the test container reaches a service on this PC (at the
        # bridge's address and the PC's own); with them it reaches neither, and the published
        # port still answers.
        import recovery_tools

        rules = []

        def run(argv):
            rules.append(argv)
            if argv[1] == '-C':
                raise RuntimeError('no such rule')

        recovery_tools.isolate_host('neko-rt-2284', run)
        inserted = [r for r in rules if r[1] == '-I']
        self.assertEqual([r[2] for r in inserted], ['INPUT', 'DOCKER-USER'])
        for rule in inserted:
            self.assertEqual(rule[3:5], ['-i', 'neko-rt-2284'])
            self.assertIn('ESTABLISHED,RELATED', rule)
            self.assertEqual(rule[-2:], ['-j', 'DROP'])
        # With bridge netfilter on (as Docker sets it) the rule would also drop Immich's
        # connections to its own database: traffic that stays on the bridge passes.
        self.assertEqual(inserted[1][5:8], ['!', '-o', 'neko-rt-2284'])
        self.assertNotIn('-o', inserted[0])
        # Already there: kept, not added twice.
        rules.clear()

        def present(argv):
            rules.append(argv)
            if argv[1] == '-D':
                raise RuntimeError('no such rule')

        recovery_tools.isolate_host('neko-rt-2284', present)
        self.assertEqual([r[1] for r in rules], ['-C', '-C', '-D'])
        # An earlier release's rule (without "! -o") left beside the right one keeps the test's
        # apps from reaching each other: each copy is removed, after the right rules are in.
        old = recovery_tools.firewall_rule('DOCKER-USER', 'neko-rt-2284', within_passes=False)
        self.assertNotIn('-o', old)
        copies = [2]
        rules.clear()

        def legacy(argv):
            rules.append(argv)
            if argv[1] == '-C':
                raise RuntimeError('no such rule')
            if argv[1] == '-D':
                self.assertEqual(argv[2:], old)
                if not copies[0]:
                    raise RuntimeError('no such rule')
                copies[0] -= 1

        recovery_tools.isolate_host('neko-rt-2284', legacy)
        self.assertEqual([r[1] for r in rules], ['-C', '-I', '-C', '-I', '-D', '-D', '-D'])
        self.assertEqual(copies, [0])

        # Not possible: nothing starts.
        def broken(argv):
            raise RuntimeError('iptables is not there')

        with self.assertRaisesRegex(RuntimeError, 'The restore test was not started'):
            recovery_tools.isolate_host('neko-rt-2284', broken)
        # In place before the first service starts.
        source = (ROOT / 'recovery_tools.py').read_text()
        body = source[source.index('def restore_test(') :]
        self.assertLess(body.index('isolate_host(test_bridge(port))'), body.index("'up', '-d'"))


class RestoreTestPortTests(unittest.TestCase):
    """A restore test is left running for a person to check; a second one on the same port
    names the first and the exact command that stops it."""

    def test_an_earlier_restore_test_is_named_with_its_stop_command(self):
        import recovery_tools

        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / 'recovery-tests' / 'first'
            work.mkdir(parents=True)
            (work / 'restore-report.json').write_text(json.dumps({'project': 'neko-restore-0123456789ab'}))
            shown = mock.Mock(stdout='neko-restore-0123456789ab\n')
            message = recovery_tools.port_in_use(
                {'data_mount': d, 'media_mount': '/nonexistent'}, 2284, run=lambda *a, **k: shown
            )
        self.assertIn('earlier restore test (neko-restore-0123456789ab)', message)
        self.assertIn(f'-f {work}/compose.json down', message)  # down: its network goes too
        self.assertIn('--port', message)

    def test_another_program_on_the_port_is_said_plainly(self):
        import recovery_tools

        message = recovery_tools.port_in_use(
            {'data_mount': '/x', 'media_mount': '/y'}, 2284, run=lambda *a, **k: mock.Mock(stdout='')
        )
        self.assertIn('already in use by another program', message)


class RestoreTestWaitTests(unittest.TestCase):
    """The isolated restore's HTTP wait is bounded by time (10 minutes), not by a count of
    tries, and ends as soon as the app answers."""

    def opener(self, answers):
        import urllib.error

        replies = iter(answers)

        class Response:
            def __init__(self, status):
                self.status = status

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, url, timeout=0):
                code = next(replies)
                if code is None:
                    raise OSError('refused')
                if code != 200:
                    raise urllib.error.HTTPError(url, code, 'x', {}, io.BytesIO())
                return Response(200)

        return Opener()

    def test_an_app_that_answers_late_still_passes_within_the_deadline(self):
        import recovery_tools

        now = {'t': 0}
        with mock.patch.object(recovery_tools, 'local_opener', return_value=self.opener([None, 503, 200])):
            self.assertTrue(
                recovery_tools.http_ready(
                    2284, seconds=600, clock=lambda: now['t'], sleep=lambda s: now.update(t=now['t'] + 100)
                )
            )

    def test_the_wait_gives_up_after_the_deadline(self):
        import recovery_tools

        now = {'t': 0}
        tries = []
        with mock.patch.object(recovery_tools, 'local_opener', return_value=self.opener([None] * 1000)):
            self.assertFalse(
                recovery_tools.http_ready(
                    2284,
                    seconds=600,
                    clock=lambda: now['t'],
                    sleep=lambda s: (tries.append(s), now.update(t=now['t'] + 150)),
                )
            )
        self.assertEqual(len(tries), 4)


class OnboardingProbeTests(unittest.TestCase):
    """The onboarding probes follow no redirects: an app that sends its front page to
    its sign-in page (302) or asks for a login (401) is up, not "unavailable"."""

    def answers(self, code):
        import io
        import urllib.error

        def opener(url, timeout=0):
            raise urllib.error.HTTPError(url, code, 'x', {}, io.BytesIO(b''))

        return opener

    def test_a_sign_in_redirect_counts_as_the_app_answering(self):
        import onboard

        with mock.patch.object(onboard.OPENER, 'open', side_effect=self.answers(302)):
            self.assertEqual(onboard.wait_ready(['sonarr', 'jellyfin'], 1, clock=lambda: 0, sleep=lambda s: None), [])
        with mock.patch.object(onboard.OPENER, 'open', side_effect=self.answers(503)):
            self.assertEqual(onboard.wait_ready(['sonarr'], 0, clock=lambda: 0, sleep=lambda s: None), ['sonarr'])

    def test_the_report_marks_a_redirecting_app_as_up(self):
        import onboard

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'appdata' / 'sonarr').mkdir(parents=True)
            with mock.patch.object(onboard.OPENER, 'open', side_effect=self.answers(302)):
                rows = {r['check']: r['status'] for r in onboard.report(root, root, apps=('sonarr',))}
            self.assertEqual(rows['http:sonarr'], 'pass')
            with mock.patch.object(onboard.OPENER, 'open', side_effect=self.answers(502)):
                rows = {r['check']: r['status'] for r in onboard.report(root, root, apps=('sonarr',))}
            self.assertEqual(rows['http:sonarr'], 'fail')


class FinishingScreenPinTests(unittest.TestCase):
    """The PIN file lives in a root-only folder: without root, the finishing screen says
    the answer is unknown instead of crashing with PermissionError."""

    def test_an_unreadable_pin_folder_does_not_stop_the_finishing_screen(self):
        import wizard

        class Unreadable:
            def exists(self):
                raise PermissionError(13, 'Permission denied')

        lines = []
        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            wizard.show_dashboard({}, lines.append, pin_file=Unreadable())
        self.assertTrue(any(line.startswith('Dashboard PIN:') and 'unknown' in line for line in lines))


class FakeCookie:
    def __init__(self, name):
        self.name = name


class FakeClient:
    """Answers each endpoint from a table; records every call. `jar` holds the cookies
    a sign-in sets, as the real cookie jar would."""

    def __init__(self, answers, cookie_on_login=None):
        self.answers, self.cookie_on_login = answers, cookie_on_login
        self.headers, self.jar, self.calls = {}, [], []

    def call(self, endpoint, method='GET', payload=None, form=None, raw=False, headers=None):
        import account_setup

        self.calls.append((method, endpoint))
        if endpoint in ('/login', '/api/v2/auth/login') and self.cookie_on_login:
            self.jar.append(FakeCookie(self.cookie_on_login))
        answer = self.answers.get((method, endpoint), self.answers.get(endpoint))
        if callable(answer):
            answer = answer(payload or form)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            raise account_setup.HTTPFailure(answer)
        return answer


class MediaManagerLoginTests(unittest.TestCase):
    """Sonarr, Radarr, Lidarr and Prowlarr: the login is proved on the page the app loads
    after sign-in (the API wants its key even with a session, since Sonarr v4), and a
    freshly set login is applied only after the app restarts."""

    def setUp(self):
        import account_setup

        self.account_setup = account_setup
        self.tmp = tempfile.TemporaryDirectory()
        appdata = Path(self.tmp.name) / 'appdata' / 'sonarr'
        appdata.mkdir(parents=True)
        (appdata / 'config.xml').write_text('<Config><ApiKey>key123</ApiKey></Config>')
        self.config = {'data_mount': self.tmp.name}
        self.entry = {'username': 'neko_a', 'password': 'pw', 'allow_create': True}

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_app_is_restarted_after_its_login_is_set_and_the_session_is_proved(self):
        host = {
            'authenticationMethod': 'none',
            'authenticationRequired': 'disabledForLocalAddresses',
            'username': '',
            'password': '',
        }
        state = {'host': dict(host)}

        def put(payload):
            state['host'] = dict(payload)
            return {}

        client = FakeClient(
            {
                ('GET', '/api/v3/config/host'): lambda _: state['host'],
                ('PUT', '/api/v3/config/host'): put,
                '/api/v3/system/status': b'{}',
                '/login': b'<html>',
                '/initialize.json': b'{"apiRoot": "/api/v3", "apiKey": "key123"}',
            },
            cookie_on_login='SonarrAuth',
        )
        with mock.patch.object(
            self.account_setup, 'restart_container', lambda app: client.calls.append(('restart', app))
        ):
            self.account_setup.arr(client, self.entry, self.config, 'sonarr')
        methods = [c for c in client.calls]
        put_at = methods.index(('PUT', '/api/v3/config/host'))
        restart_at = methods.index(('restart', 'sonarr'))
        login_at = methods.index(('POST', '/login'))
        self.assertLess(put_at, restart_at)
        self.assertLess(restart_at, login_at)
        self.assertEqual(methods[-1], ('GET', '/initialize.json'))
        self.assertEqual(state['host']['username'], 'neko_a')
        self.assertNotIn('X-Api-Key', client.headers)

    def test_the_container_is_restarted_never_the_app_through_its_own_api(self):
        # Sonarr, asked through its API, left a second copy of itself holding the port, and
        # the copy its container starts stopped and started without end.
        ran = []

        def docker(args, timeout=60):
            ran.append(args)
            return 'abc123\n' if args[0] == 'ps' else ''

        with mock.patch.object(self.account_setup, 'docker', docker):
            self.account_setup.restart_container('sonarr')
        self.assertIn('label=com.docker.compose.project=neko-sonarr', ran[0])
        self.assertEqual(ran[1:], [['restart', '-t', '30', 'abc123']])

    def test_an_app_with_no_running_container_is_not_restarted(self):
        with (
            mock.patch.object(self.account_setup, 'docker', return_value='') as docker,
            self.assertRaises(self.account_setup.NotRunning) as refused,
        ):
            self.account_setup.restart_container('sonarr')
        docker.assert_called_once()
        # What happened, what it means and what to look at.
        said = str(refused.exception)
        for part in ('Sonarr stopped running', 'works with the saved login only after a restart', 'sudo docker ps -a'):
            self.assertIn(part, said)

    def test_an_app_that_sends_the_session_to_its_sign_in_page_is_not_verified(self):
        host = {
            'authenticationMethod': 'forms',
            'authenticationRequired': 'enabled',
            'username': 'neko_a',
            'password': 'x',
        }
        client = FakeClient(
            {'/api/v3/config/host': host, '/login': b'<html>', '/initialize.json': b'<html>sign in</html>'},
            cookie_on_login='SonarrAuth',
        )
        with self.assertRaises(RuntimeError):
            self.account_setup.arr(client, self.entry, self.config, 'sonarr')
        self.assertNotIn(('PUT', '/api/v3/config/host'), client.calls)

    def test_basic_sign_in_chosen_in_the_app_is_proved_with_the_password(self):
        # "Basic (Browser Popup)" picked in the app's own first-run box: the page the app
        # loads first is asked with the saved login, and it proves the password.
        host = {'authenticationMethod': 'basic', 'authenticationRequired': 'enabled', 'username': 'neko_a'}
        client = FakeClient({'/api/v3/config/host': host})
        client.answers['/initialize.json'] = lambda _: b'{"apiKey": "key123"}' if client.headers else 401
        self.assertIsNone(self.account_setup.arr(client, self.entry, self.config, 'sonarr'))
        self.assertEqual(client.headers['Authorization'], 'Basic bmVrb19hOnB3')  # neko_a:pw
        self.assertNotIn(('POST', '/login'), client.calls)

    def test_basic_sign_in_that_lets_home_computers_in_is_not_taken_as_proof(self):
        # "Disabled for Local Addresses": setup comes in through Docker and is never asked.
        host = {'authenticationMethod': 'basic', 'authenticationRequired': 'disabledForLocalAddresses'}
        client = FakeClient({'/api/v3/config/host': {**host, 'username': 'neko_a'}})
        client.answers['/initialize.json'] = b'{"apiKey": "key123"}'
        self.assertEqual(
            self.account_setup.arr(client, self.entry, self.config, 'sonarr'), self.account_setup.NOT_TRIED_LET_IN
        )

    def test_a_page_with_another_apps_key_is_not_verified(self):
        host = {
            'authenticationMethod': 'forms',
            'authenticationRequired': 'enabled',
            'username': 'neko_a',
            'password': 'x',
        }
        client = FakeClient(
            {'/api/v3/config/host': host, '/login': b'<html>', '/initialize.json': b'{"apiKey": "other"}'},
            cookie_on_login='SonarrAuth',
        )
        with self.assertRaises(RuntimeError):
            self.account_setup.arr(client, self.entry, self.config, 'sonarr')


class SeerrLoginTests(unittest.TestCase):
    """Seerr linked to Jellyfin by an earlier run refuses the Jellyfin address again
    ("Jellyfin hostname already configured", HTTP 500): the Jellyfin login alone signs
    that user in, and the rest of the account setup goes on."""

    def test_a_linked_seerr_is_signed_into_without_the_address(self):
        import account_setup

        entry = {'username': 'neko_s@server.invalid', 'password': 'pw', 'allow_create': True}
        jellyfin = {'username': 'neko_j', 'password': 'jpw', 'state': 'verified'}
        bodies = []

        def jellyfin_login(body):
            bodies.append(body)
            if 'hostname' in body:
                return account_setup.HTTPFailure(500)
            # Seerr 3.5: no email in the answer, the linked Jellyfin user instead.
            return {'id': 1, 'jellyfinUsername': 'neko_j', 'username': None}

        state = {'has_password': False, 'initialized': False}
        client = FakeClient(
            {
                ('POST', '/api/v1/auth/local'): lambda _: (
                    account_setup.HTTPFailure(403)
                    if not state['has_password']
                    else {'id': 1, 'email': 'neko_s@server.invalid'}
                ),
                ('GET', '/api/v1/settings/public'): lambda _: {'initialized': state['initialized']},
                ('POST', '/api/v1/auth/jellyfin'): jellyfin_login,
                ('GET', '/api/v1/auth/me'): {'id': 1, 'email': 'Neko_S@server.invalid', 'jellyfinUsername': 'neko_j'},
                ('GET', '/api/v1/user/1/settings/password'): lambda _: {'hasPassword': state['has_password']},
                ('POST', '/api/v1/user/1/settings/password'): lambda _: state.update(has_password=True) or {},
                ('POST', '/api/v1/auth/logout'): {},
                ('POST', '/api/v1/settings/initialize'): lambda _: state.update(initialized=True) or {},
            }
        )
        account_setup.seerr(client, entry, jellyfin)
        self.assertEqual([('hostname' in b) for b in bodies], [True, False])
        self.assertNotIn('hostname', bodies[1])
        self.assertTrue(state['has_password'] and state['initialized'])
        self.assertIn(('GET', '/api/v1/auth/me'), client.calls)

    def test_a_seerr_finished_by_hand_gets_the_saved_password(self):
        # The person finished Seerr's own first-run page (Jellyfin sign-in): Seerr is
        # initialized and user 1, with the saved email, has no password yet.
        import account_setup

        entry = {'username': 'neko_s@server.invalid', 'password': 'pw', 'allow_create': True}
        jellyfin = {'username': 'neko_j', 'password': 'jpw', 'state': 'verified'}
        state = {'has_password': False}
        client = FakeClient(
            {
                ('POST', '/api/v1/auth/local'): lambda _: (
                    {'id': 1} if state['has_password'] else account_setup.HTTPFailure(401)
                ),
                ('GET', '/api/v1/settings/public'): {'initialized': True},
                ('POST', '/api/v1/auth/jellyfin'): lambda body: (
                    account_setup.HTTPFailure(500) if 'hostname' in body else {'id': 1}
                ),
                ('GET', '/api/v1/auth/me'): {'id': 1, 'email': 'neko_s@server.invalid'},
                ('GET', '/api/v1/user/1/settings/password'): lambda _: {'hasPassword': state['has_password']},
                ('POST', '/api/v1/user/1/settings/password'): lambda _: state.update(has_password=True) or {},
                ('POST', '/api/v1/auth/logout'): {},
            }
        )
        account_setup.seerr(client, entry, jellyfin)
        self.assertTrue(state['has_password'])

    def test_a_session_for_another_user_is_not_verified(self):
        import account_setup

        entry = {'username': 'neko_s@server.invalid', 'password': 'pw', 'allow_create': False}
        client = FakeClient(
            {
                ('POST', '/api/v1/auth/local'): {'id': 1, 'displayName': 'x'},
                ('GET', '/api/v1/auth/me'): {'id': 1, 'email': 'someone@else.invalid'},
            }
        )
        with self.assertRaises(RuntimeError):
            account_setup.seerr(client, entry, None)

    def test_another_jellyfin_sign_in_failure_is_not_retried(self):
        import account_setup

        entry = {'username': 'neko_s@server.invalid', 'password': 'pw', 'allow_create': True}
        jellyfin = {'username': 'neko_j', 'password': 'jpw', 'state': 'verified'}
        client = FakeClient(
            {
                ('POST', '/api/v1/auth/local'): account_setup.HTTPFailure(403),
                ('GET', '/api/v1/settings/public'): {'initialized': False},
                ('POST', '/api/v1/auth/jellyfin'): account_setup.HTTPFailure(401),
            }
        )
        with self.assertRaises(account_setup.HTTPFailure):
            account_setup.seerr(client, entry, jellyfin)
        self.assertEqual(sum(1 for c in client.calls if c == ('POST', '/api/v1/auth/jellyfin')), 1)


class QbittorrentLoginTests(unittest.TestCase):
    """qBittorrent 5 answers a good login with an empty 204 (4 said "Ok."); the SID cookie
    is the proof either way."""

    def setUp(self):
        import account_setup

        self.account_setup = account_setup
        self.entry = {'username': 'neko_q', 'password': 'pw', 'allow_create': True}
        self.preferences = {
            'web_ui_username': 'neko_q',
            'bypass_local_auth': False,
            'bypass_auth_subnet_whitelist_enabled': False,
        }

    def test_an_empty_reply_with_a_session_cookie_is_a_good_login(self):
        client = FakeClient(
            {'/api/v2/auth/login': b'', '/api/v2/app/preferences': self.preferences, '/api/v2/auth/logout': b''},
            cookie_on_login='QBT_SID_8080',
        )
        self.account_setup.qbittorrent(client, self.entry)
        self.assertEqual(client.calls[0], ('POST', '/api/v2/auth/login'))
        self.assertNotIn(('POST', '/api/v2/app/setPreferences'), client.calls)

    def test_ok_with_a_session_cookie_is_still_a_good_login(self):
        client = FakeClient(
            {'/api/v2/auth/login': b'Ok.', '/api/v2/app/preferences': self.preferences, '/api/v2/auth/logout': b''},
            cookie_on_login='SID',
        )
        self.account_setup.qbittorrent(client, self.entry)

    def test_a_refused_login_falls_back_to_the_temporary_password(self):
        answers = iter([b'Fails.', b'', b''])  # saved login refused; admin+temporary accepted; new login accepted
        client = FakeClient(
            {
                '/api/v2/auth/login': lambda _: next(answers),
                '/api/v2/app/preferences': lambda _: (
                    {'web_ui_username': 'admin'} if len(client.calls) < 5 else self.preferences
                ),
                '/api/v2/app/setPreferences': b'',
                '/api/v2/auth/logout': b'',
            },
            cookie_on_login='SID',
        )
        logs = 'The WebUI administrator password was not set. A temporary password is provided for this session: tmpPass1\n'
        with mock.patch.object(
            self.account_setup, 'docker', side_effect=lambda args, *_: 'abcdef123456\n' if args[0] == 'ps' else logs
        ):
            self.account_setup.qbittorrent(client, self.entry)
        self.assertIn(('POST', '/api/v2/app/setPreferences'), client.calls)
        self.assertEqual(
            [c for c in client.calls if c == ('POST', '/api/v2/auth/login')], [('POST', '/api/v2/auth/login')] * 3
        )


if __name__ == '__main__':
    unittest.main()


class OwnerChangeTests(unittest.TestCase):
    def test_root_never_changes_an_owner_through_a_link(self):
        # Root never changes an owner by path in a folder another account owns: a link swapped
        # in meanwhile (to /etc/shadow, say) would be followed.
        import re

        found = []
        for path in sorted(ROOT.glob('*.py')) + sorted((ROOT / 'modules').glob('*.py')):
            for n, line in enumerate(path.read_text().splitlines(), 1):
                if re.search(r'\bos\.chown\(', line) and 'follow_symlinks=False' not in line:
                    found.append(f'{path.name}:{n}')
        # neko_common chowns its own private temporary file and the folders it just made;
        # snapshot_restore inside the restore's new root-only folder (symlinks restored as text).
        self.assertEqual(
            [f for f in found if not f.startswith(('neko_common.py', 'snapshot_restore.py', 'recovery_wizard.py'))], []
        )


class PlainRefusalTests(unittest.TestCase):
    """The strict path checks say in one line what to change."""

    def load(self, name, filename):
        import importlib.util

        spec = importlib.util.spec_from_file_location(name, ROOT / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_account_setup_apply_names_the_json_rule(self):
        """Run as a command, the reason is said, not only "Account setup incomplete"."""
        module = self.load('account_setup_cli', 'account-setup.py')
        with tempfile.TemporaryDirectory() as d:
            settings = Path(d) / 'settings.conf'
            settings.write_text('{"data_mount": "/srv/ssd"}')
            said = io.StringIO()
            with (
                mock.patch.object(sys, 'argv', ['account-setup.py', '--apply', '--config', str(settings)]),
                mock.patch.object(module.os, 'geteuid', return_value=0, create=True),
                mock.patch.object(sys.stdin, 'isatty', return_value=True),
                mock.patch.object(module, 'verify_storage', side_effect=AssertionError('read the file')),
                mock.patch('sys.stderr', said),
            ):
                self.assertEqual(module.main(), 2)
        self.assertEqual(
            said.getvalue(), f'Nothing was set up: The settings file must be a .json file, and {settings} is not one.\n'
        )

    def apply_said(self, **patches):
        """What `account-setup.py --apply` says on its error output, and its exit code."""
        module = self.load('account_setup_cli', 'account-setup.py')
        with tempfile.TemporaryDirectory() as d:
            settings = Path(d) / 'my-config.json'
            settings.write_text('{"data_mount": "/srv/ssd"}')
            said = io.StringIO()
            with contextlib.ExitStack() as stack:
                stack.enter_context(
                    mock.patch.object(sys, 'argv', ['account-setup.py', '--apply', '--config', str(settings)])
                )
                stack.enter_context(mock.patch.object(module.os, 'geteuid', return_value=0, create=True))
                stack.enter_context(mock.patch.object(sys.stdin, 'isatty', return_value=True))
                stack.enter_context(mock.patch('sys.stderr', said))
                for name, value in patches.items():
                    stack.enter_context(mock.patch.object(module, name, value))
                code = module.main()
        return code, said.getvalue()

    def test_account_setup_apply_says_the_drives_are_not_there(self):
        """With the SSD not mounted it says so, not only "Account setup incomplete"."""
        refused = mock.Mock(side_effect=RuntimeError('the app SSD (data_ssd) is not connected.'))
        self.assertEqual(
            self.apply_said(verify_storage=refused),
            (
                2,
                'Nothing was set up: the app SSD (data_ssd) is not connected.\n',
            ),
        )

    def test_account_setup_apply_says_the_saved_logins_could_not_be_read(self):
        store = mock.Mock()
        store.get.side_effect = RuntimeError('Invalid private account store; contents preserved')
        code, said = self.apply_said(
            verify_storage=mock.Mock(), deployed_apps=mock.Mock(return_value=['jellyfin']), account_store=store
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            said,
            'Nothing was set up: the saved app logins could not be read (Invalid private account store; contents '
            'preserved). They are left as they are. To put back the list from a backup:  sudo bash install.sh '
            '--recover , then "Restore something from a backup" and "The list of app passwords".\n',
        )

    def test_media_connect_says_a_link_in_the_data_root_is_the_cause(self):
        module = self.load('media_connect_cli', 'media-connect.py')
        parser = mock.Mock()
        parser.error.side_effect = SystemExit(2)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'real' / 'ssd').mkdir(parents=True)
            (Path(d) / 'link').symlink_to(Path(d) / 'real')
            args = mock.Mock(data_root=str(Path(d) / 'link' / 'ssd'))
            with self.assertRaises(SystemExit):
                module.mounted_ssd(parser, args, {})
        parser.error.assert_called_once_with(
            'The apps drive must be open at --data-root (its real path: no links, no //)'
        )


class AccountHintTests(unittest.TestCase):
    """What a refused login says to do must work as said."""

    def test_an_app_with_its_own_account_names_the_command_that_asks_c(self):
        """`sudo python3 account-setup.py` alone only prints "Read-only: use --apply ..."; setup
        run again asks about each login the app did not take, and c types the real one."""
        import account_setup

        with self.assertRaises(RuntimeError) as caught:
            account_setup.allowed({'allow_create': False})
        said = str(caught.exception)
        self.assertIn('Run  sudo bash install.sh  again and choose c when it asks about this app', said)
        self.assertNotIn('account-setup.py', said)
