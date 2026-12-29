"""Imports that a container can't redirect with a symlink,
connections to a removed app taken away, a changed qBittorrent password passed on to the
download apps, and qBittorrent's automatic mode switched on only for Lidarr."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import importlib.util
import json
import errno
import shutil
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import source_import


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def roomy(path):
    return SimpleNamespace(free=1 << 40, total=1 << 41)


class SymlinkSafeImportTests(unittest.TestCase):
    """A download client's folder (a source) and the library folders can be changed by the
    apps' containers while a copy runs. A file or folder swapped for a symlink after the
    checks must not make the copy read outside the source or write outside the library."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.source, self.media, self.outside = base / 'downloads', base / 'hdd', base / 'private'
        (self.source / 'Album').mkdir(parents=True)
        (self.source / 'Album/track.flac').write_bytes(b'track')
        self.outside.mkdir()
        # As long as the track and dated the same: only the symlink tells them apart.
        (self.outside / 'secret.txt').write_bytes(b'SECRT')
        for name in ('Album/track.flac',):
            os.utime(self.source / name, ns=(1_000_000_000, 2_000_000_000))
        os.utime(self.outside / 'secret.txt', ns=(1_000_000_000, 2_000_000_000))
        self.media.mkdir()
        self.entry = {'type': 'local', 'path': str(self.source), 'category': 'music'}

    def tearDown(self):
        self.tmp.cleanup()

    def copy_with_swap(self, swap):
        """Copy, with `swap` run after the files were checked and before they are copied."""

        def checked_then_swapped(path):
            swap()
            return roomy(path)

        with mock.patch.object(source_import.shutil, 'disk_usage', side_effect=checked_then_swapped):
            return source_import.copy_source(self.entry, self.media, apply=True)

    def copied(self):
        library = self.media / 'library'
        return sorted(p.read_bytes() for p in library.rglob('*') if p.is_file() and not p.is_symlink())

    def test_a_file_swapped_for_a_symlink_is_not_copied(self):
        def swap():
            (self.source / 'Album/track.flac').unlink()
            (self.source / 'Album/track.flac').symlink_to(self.outside / 'secret.txt')

        with self.assertRaises((RuntimeError, OSError)):
            self.copy_with_swap(swap)
        self.assertNotIn(b'SECRT', self.copied())

    def test_a_source_folder_swapped_for_a_symlink_is_not_followed(self):
        (self.outside / 'track.flac').write_bytes(b'SECRT')
        os.utime(self.outside / 'track.flac', ns=(1_000_000_000, 2_000_000_000))

        def swap():
            (self.source / 'Album').rename(self.source / 'Album.old')
            (self.source / 'Album').symlink_to(self.outside)

        with self.assertRaises((RuntimeError, OSError)):
            self.copy_with_swap(swap)
        self.assertNotIn(b'SECRT', self.copied())

    def test_a_library_folder_swapped_for_a_symlink_is_not_written_through(self):
        """Lidarr (or anything with the library folder) swaps the album's folder in the
        library for a symlink right after NekoServer opened it: the copy still lands in
        the folder that was opened, never in the symlink's target."""
        album = self.media / 'library/music/Album'
        album.mkdir(parents=True)
        swapped, outside = [], self.outside

        class Guard:
            """The drive check, used here as the moment between opening the folder and
            writing into it (the second check, by name or by handle)."""

            calls = 0

            def check(self, path):
                self.swap_on_second()

            def check_fd(self, fd):
                self.swap_on_second()

            def swap_on_second(self):
                Guard.calls += 1
                if Guard.calls == 2 and not swapped:
                    album.rename(album.with_name('Album.moved'))
                    album.symlink_to(outside)
                    swapped.append(True)

        entries = source_import.planned_copies(self.source, self.media / 'library/music')
        for current, dest, stat in entries:
            source_import.import_file(current, dest, stat, None, None, Guard())
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ['secret.txt'])
        self.assertEqual((album.with_name('Album.moved') / 'track.flac').read_bytes(), b'track')

    def test_a_missing_library_folder_is_made_without_following_symlinks(self):
        (self.media / 'library/music').mkdir(parents=True)
        (self.media / 'library/music/Album').symlink_to(self.outside)
        current = self.source / 'Album/track.flac'
        target, checked = self.media / 'library/music/Album/track.flac', current.lstat()
        with self.assertRaises((RuntimeError, OSError)):
            source_import.import_file(current, target, checked, None, None)
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ['secret.txt'])

    def test_a_plain_import_still_copies_and_keeps_the_date(self):
        result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(result['copied'], 1)
        dest = self.media / 'library/music/Album/track.flac'
        self.assertEqual(dest.read_bytes(), b'track')
        self.assertEqual(dest.stat().st_mtime_ns, 2_000_000_000)
        # Owner and group may write; others may read because the original was readable.
        self.assertEqual(
            oct(dest.stat().st_mode & 0o777),
            oct(0o660 | (self.source.joinpath('Album/track.flac').stat().st_mode & 0o004)),
        )
        self.assertFalse(any(p.name.endswith('.neko-part') for p in self.media.rglob('*')))
        # A second run finds the copy and makes none.
        self.assertEqual(source_import.copy_source(self.entry, self.media, apply=True)['copied'], 0)

    def test_a_file_still_being_downloaded_is_named_with_how_to_copy_it_later(self):
        # qBittorrent's .!qB (and .part) files are downloads not finished yet: the source is
        # not recorded as imported, or the finished download would never be copied.
        (self.source / 'Album/track2.flac.!qB').write_bytes(b'half')
        (self.source / 'Other.part').write_bytes(b'half')
        result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(result['copied'], 1)
        self.assertEqual(result['still_downloading'], 2)
        self.assertIn('Album/track2.flac.!qB', result['reason'])
        self.assertIn('Other.part', result['reason'])
        self.assertIn(source_import.AGAIN, result['reason'])
        self.assertFalse((self.media / 'library/music/Album/track2.flac.!qB').exists())

    def test_a_file_with_two_names_is_counted_once_and_kept_as_a_link(self):
        # A hard-linked file (a download that Sonarr or Radarr linked into another folder) is
        # counted once for room and copied once.
        (self.source / 'Seeding').mkdir()
        os.link(self.source / 'Album/track.flac', self.source / 'Seeding/track.flac')
        with mock.patch.object(source_import, 'stable_inodes', return_value=True):
            preview = source_import.copy_source(self.entry, self.media, apply=False)
            self.assertEqual((preview['new_files'], preview['bytes'], preview['hard_links']), (2, 5, 1))
            self.assertIn('takes up space only once', preview['reason'])
            result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual((result['copied'], result['bytes'], result['hard_links']), (2, 5, 1))
        first, second = (self.media / 'library/music' / name for name in ('Album/track.flac', 'Seeding/track.flac'))
        self.assertEqual(second.read_bytes(), b'track')
        self.assertEqual(first.stat().st_ino, second.stat().st_ino, 'one file under two names, as in the source')
        self.assertEqual(second.stat().st_mtime_ns, 2_000_000_000)
        self.assertNotEqual(first.stat().st_ino, (self.source / 'Album/track.flac').stat().st_ino)
        with mock.patch.object(source_import, 'stable_inodes', return_value=True):
            # A second run finds both; a name added later links to the copy made earlier.
            self.assertEqual(source_import.copy_source(self.entry, self.media, apply=True)['copied'], 0)
            os.link(self.source / 'Album/track.flac', self.source / 'Third.flac')
            later = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual((later['copied'], later['bytes'], later['hard_links']), (1, 0, 1))
        self.assertEqual((self.media / 'library/music/Third.flac').stat().st_ino, first.stat().st_ino)

    def test_a_second_name_is_copied_where_it_cannot_be_linked(self):
        (self.source / 'Seeding').mkdir()
        os.link(self.source / 'Album/track.flac', self.source / 'Seeding/track.flac')
        # A library drive without hard links (exFAT answers "not permitted").
        refused = OSError(errno.EPERM, 'Operation not permitted')
        with (
            mock.patch.object(source_import, 'stable_inodes', return_value=True),
            mock.patch.object(source_import.os, 'link', side_effect=refused),
            mock.patch.object(
                source_import,
                'rename_at',
                side_effect=lambda folder, old, new: os.rename(old, new, src_dir_fd=folder, dst_dir_fd=folder),
            ),
        ):
            result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual(result['copied'], 2)
        self.assertEqual(self.copied(), [b'track', b'track'])
        # Where inode numbers are not kept (FAT, SMB) two names are never taken for one file.
        (self.media / 'library/music/Seeding/track.flac').unlink()
        with mock.patch.object(source_import, 'stable_inodes', return_value=False):
            plain = source_import.copy_source(self.entry, self.media, apply=False)
        self.assertNotIn('hard_links', plain)
        self.assertEqual(plain['bytes'], 5)

    def test_a_second_name_the_drive_cannot_link_is_counted_for_room(self):
        """On a library drive without hard links each second name is copied as a file of its
        own, so the room is counted for both copies, and the report never says the second
        name "takes up space only once"."""
        (self.source / 'Seeding').mkdir()
        os.link(self.source / 'Album/track.flac', self.source / 'Seeding/track.flac')
        refused = OSError(errno.EPERM, 'Operation not permitted')
        moved = lambda folder, old, new: os.rename(old, new, src_dir_fd=folder, dst_dir_fd=folder)  # noqa: E731
        with (
            mock.patch.object(source_import, 'stable_inodes', return_value=True),
            mock.patch.object(source_import.os, 'link', side_effect=refused),
            mock.patch.object(source_import, 'rename_at', side_effect=moved),
        ):
            preview = source_import.copy_source(self.entry, self.media, apply=False)
            self.assertEqual(preview['bytes'], 10)  # both copies of the 5-byte file
            self.assertNotIn('takes up space only once', preview['reason'])
            self.assertIn('so it was copied twice', preview['reason'])
            # Room for one copy only: nothing is copied, and the report says how much is missing.
            room = shutil._ntuple_diskusage(total=100, used=93, free=7)
            with mock.patch.object(source_import.shutil, 'disk_usage', return_value=room):
                with self.assertRaisesRegex(source_import.NotCopied, 'Nothing was copied'):
                    source_import.copy_source(self.entry, self.media, apply=True)
            self.assertEqual(self.copied(), [])
            result = source_import.copy_source(self.entry, self.media, apply=True)
        self.assertEqual((result['copied'], result['bytes'], result['copied_twice']), (2, 10, 1))
        self.assertIn('copied twice', result['reason'])

    def test_a_download_programs_own_leftover_is_not_imported_as_media(self):
        # qBittorrent keeps the pieces of files you did not choose in a hidden
        # ".<torrent>.parts" file beside the download: it is never copied into the library.
        leftover = 'Album/.0123456789abcdef0123456789abcdef01234567.parts'
        (self.source / leftover).write_bytes(b'pieces')
        for apply in (False, True):
            result = source_import.copy_source(self.entry, self.media, apply=apply)
            self.assertEqual(result['new_files'], 1, 'only the track is planned')
            self.assertEqual(result['bytes'], 5)
            self.assertEqual(result['download_leftovers'], 1)
            self.assertIn(leftover, result['reason'])
            # Not "still being downloaded": it never finishes, and nothing is left to do.
            self.assertNotIn('still_downloading', result)
            self.assertNotIn(source_import.AGAIN, result['reason'])
        self.assertEqual(result['copied'], 1)
        self.assertEqual(self.copied(), [b'track'])
        self.assertEqual(result['status'], 'copied')


class FakeArr:
    """Prowlarr and the Arr apps' API, as media-connect.py's request() sees it."""

    def __init__(self, data, test_ok=True):
        self.data = data  # {(app, endpoint): rows}
        self.calls = []
        self.test_ok = test_ok

    def __call__(self, app, key, endpoint, method='GET', payload=None, timeout=12):
        self.calls.append((app, endpoint, method, payload))
        if method == 'GET':
            return self.data[(app, endpoint)]
        if endpoint == '/downloadclient/test' and not self.test_ok:
            raise RuntimeError(f'{app} {endpoint}: HTTP 400')
        if method == 'PUT' and endpoint.startswith('/downloadclient/'):
            self.test_ok = True  # the client holds the current login now
        return {}

    def sent(self, method):
        return [(app, endpoint) for app, endpoint, m, _ in self.calls if m == method]


def neko_link(app, port, name=None, base=None):
    return {
        'id': 7,
        'name': name or f'neko-{app}',
        'fields': [
            {'name': 'prowlarrUrl', 'value': 'http://prowlarr:9696'},
            {'name': 'baseUrl', 'value': base or f'http://{app}:{port}'},
            {'name': 'apiKey', 'value': '********'},
        ],
    }


def neko_client(category_field, category, host='qbittorrent', username='old'):
    return {
        'id': 3,
        'name': 'Neko-qBittorrent',
        'enable': True,
        'fields': [
            {'name': 'host', 'value': host},
            {'name': 'port', 'value': 8080},
            {'name': 'username', 'value': username},
            {'name': 'password', 'value': '********'},
            {'name': category_field, 'value': category},
        ],
    }


class RemovedAppConnectionTests(unittest.TestCase):
    """An app taken out of media.services: the connections setup made to it go, the
    ones a person made or changed stay."""

    def setUp(self):
        self.connect = load('media_connect_removed', 'media-connect.py')

    def test_prowlarrs_link_to_a_removed_app_is_taken_away_and_a_changed_one_kept(self):
        fake = FakeArr(
            {
                ('prowlarr', '/applications'): [
                    neko_link('sonarr', 8989),  # setup's, Sonarr removed
                    dict(neko_link('lidarr', 8686, base='http://192.168.1.5:8686'), id=8),  # re-pointed by hand
                    dict(neko_link('radarr', 7878), id=9),  # Radarr still selected
                    {'id': 10, 'name': 'My Sonarr', 'fields': []},
                ]
            }
        )  # the user's own
        with (
            mock.patch.object(self.connect, 'request', fake),
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch('builtins.print') as said,
        ):
            self.connect.stale_applications('/srv', ['prowlarr', 'radarr'], apply=True)
        self.assertEqual(fake.sent('DELETE'), [('prowlarr', '/applications/7')])
        self.assertIn('changed by hand', ' '.join(str(c.args[0]) for c in said.call_args_list))

    def test_a_preview_removes_nothing(self):
        fake = FakeArr({('prowlarr', '/applications'): [neko_link('sonarr', 8989)]})
        with (
            mock.patch.object(self.connect, 'request', fake),
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch('builtins.print'),
        ):
            self.connect.stale_applications('/srv', ['prowlarr'], apply=False)
        self.assertEqual(fake.sent('DELETE'), [])

    def test_the_arr_download_clients_go_with_qbittorrent(self):
        fake = FakeArr(
            {
                ('sonarr', '/downloadclient'): [
                    neko_client('tvCategory', 'tv'),
                    {'id': 4, 'name': 'My Transmission', 'fields': []},
                ],
                ('radarr', '/downloadclient'): [neko_client('movieCategory', 'movies', host='10.0.0.2')],
            }
        )
        with (
            mock.patch.object(self.connect, 'request', fake),
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch('builtins.print'),
        ):
            self.connect.stale_download_clients('/srv', ['sonarr', 'radarr'], apply=True)
            self.assertEqual(fake.sent('DELETE'), [('sonarr', '/downloadclient/3')])
            fake.calls.clear()
            self.connect.stale_download_clients('/srv', ['sonarr', 'qbittorrent'], apply=True)
        self.assertEqual(fake.calls, [])  # qBittorrent still selected: nothing looked at

    def test_seerrs_provider_for_a_removed_app_is_taken_away(self):
        import seerr_providers as sp

        seerr = mock.Mock(headers={})
        ours = {'id': 0, 'name': 'NekoServer Sonarr', 'hostname': 'sonarr', 'port': sp.SPECS['sonarr'][0]}
        mine = {'id': 1, 'name': 'Sonarr 4K', 'hostname': 'sonarr', 'port': sp.SPECS['sonarr'][0]}
        seerr.call.side_effect = lambda endpoint, method='GET', payload=None: (
            [ours, mine] if endpoint == '/settings/sonarr' else {}
        )
        with mock.patch.object(sp, 'open_seerr'):
            rows = sp.remove_stale('/srv', ('seerr', 'radarr'), apply=True, factory=lambda app: seerr)
        self.assertIn(mock.call('/settings/sonarr/0', 'DELETE'), seerr.call.call_args_list)
        self.assertNotIn(mock.call('/settings/sonarr/1', 'DELETE'), seerr.call.call_args_list)
        self.assertEqual(rows[0]['status'], 'pass')
        self.assertIn('1 connection to Sonarr that NekoServer did not make', rows[0]['reason'])
        self.assertEqual(sp.remove_stale('/srv', ('seerr', 'sonarr', 'radarr'), True, factory=lambda app: seerr), [])

    def test_setup_takes_them_away_only_for_an_app_it_had_set_up(self):
        from modules import onboarding

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'compose/sonarr').mkdir(parents=True)
            (Path(d) / 'compose/sonarr/compose.yaml').write_text('services: {}\n')
            ctx = mock.Mock(config={'data_mount': d, 'media': {'services': ['jellyfin', 'radarr', 'qbittorrent']}})
            with mock.patch.object(onboarding.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
                onboarding.remove_stale(ctx, Path(d) / 'release', Path(d) / 'config.json')
                self.assertIn('--remove-stale', run.call_args.args[0])
                (Path(d) / 'compose/sonarr/compose.yaml').unlink()
                run.reset_mock()
                onboarding.remove_stale(ctx, Path(d) / 'release', Path(d) / 'config.json')
                run.assert_not_called()

    def test_seerr_taken_out_names_what_jellyfin_still_points_at(self):
        from modules import onboarding

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'compose/seerr').mkdir(parents=True)
            (Path(d) / 'compose/seerr/compose.yaml').write_text('services: {}\n')
            ctx = mock.Mock(config={'data_mount': d, 'media': {'services': ['jellyfin']}}, log=mock.Mock())
            with mock.patch.object(onboarding, 'seerr_let_go', return_value=False):
                onboarding.remove_stale(ctx, Path(d) / 'release', Path(d) / 'config.json')
            said = ' '.join(str(call.args[0]) for call in ctx.log.call_args_list)
            self.assertIn('Seerr is no longer one of your apps', said)
            self.assertIn('Streamyfin plugin', said)
            # Setup took both connections away itself: nothing is left for the person.
            ctx.log.reset_mock()
            with mock.patch.object(onboarding, 'seerr_let_go', return_value=True):
                onboarding.remove_stale(ctx, Path(d) / 'release', Path(d) / 'config.json')
            ctx.log.assert_not_called()

    def test_jellyfin_is_told_by_itself_that_seerr_is_gone(self):
        """Signed in with Jellyfin's saved login; a Jellyfin that does not answer, or no saved
        login, leaves it to the person."""
        import account_store
        import jellyfin_requests
        import media_libraries
        import streamyfin_plugin
        from modules import onboarding

        ctx = mock.Mock(config={'data_mount': '/srv/n'}, log=mock.Mock())
        client = mock.Mock()
        with (
            mock.patch.object(account_store, 'get', return_value={'username': 'a', 'password': 'b'}) as login,
            mock.patch.object(media_libraries, 'sign_in'),
            mock.patch.object(jellyfin_requests, 'disconnect', return_value=True) as disconnect,
            mock.patch.object(streamyfin_plugin, 'clear_address', return_value=False),
        ):
            self.assertTrue(onboarding.seerr_let_go(ctx, lambda app: client))
            self.assertIn('no longer sends requests to Seerr', ctx.log.call_args.args[0])
            client.close.assert_called_once()
            ctx.log.reset_mock()
            disconnect.return_value = False  # nothing left to take away: nothing said
            self.assertTrue(onboarding.seerr_let_go(ctx, lambda app: client))
            disconnect.side_effect = RuntimeError('Jellyfin did not answer')
            self.assertFalse(onboarding.seerr_let_go(ctx, lambda app: client))
            login.return_value = None
            self.assertFalse(onboarding.seerr_let_go(ctx, lambda app: client))
            ctx.log.assert_not_called()

    def test_an_app_whose_group_was_switched_off_counts_as_taken_out(self):
        """Music switched off at a later setup run: Lidarr is stopped but stays in
        media.services. It counts as taken out, so Prowlarr's link to it goes, or Prowlarr
        warns for good."""
        from modules import onboarding

        every = ['jellyfin', 'navidrome', 'sonarr', 'radarr', 'lidarr', 'prowlarr', 'seerr', 'qbittorrent']
        music_off = {'media': {'services': every}, 'media_apps': {'movies': True, 'music': False}}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'compose/lidarr').mkdir(parents=True)
            (Path(d) / 'compose/lidarr/compose.yaml').write_text('services: {}\n')
            ctx = mock.Mock(config={'data_mount': d, **music_off}, log=mock.Mock())
            with mock.patch.object(onboarding.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
                onboarding.remove_stale(ctx, Path(d) / 'release', Path(d) / 'config.json')
            self.assertIn('--remove-stale', run.call_args.args[0])
            ctx.log.assert_any_call('Removing the connections setup made to apps you no longer have: Lidarr.')
        # media-connect itself (what that command runs) leaves Lidarr out of the apps set up.
        with (
            tempfile.NamedTemporaryFile('w', suffix='.json') as settings,
            mock.patch.object(self.connect, 'read_settings', return_value={'data_mount': '/srv', **music_off}),
            mock.patch.object(self.connect.os.path, 'ismount', return_value=True),
            mock.patch.object(self.connect, 'remove_stale') as removing,
            mock.patch('builtins.print'),
        ):
            settings.write('{}')
            settings.flush()
            argv = ['--config', settings.name, '--remove-stale', '--apply', '--data-root', '/']
            self.assertEqual(self.connect.main(argv), 0)
        root, selected, apply = removing.call_args.args
        self.assertNotIn('lidarr', selected)
        self.assertNotIn('navidrome', selected)
        self.assertIn('prowlarr', selected)


class QbittorrentLoginPassedOnTests(unittest.TestCase):
    """The qBittorrent login changed with account-setup.py (c): the download clients setup
    made in the Arr apps get the new one, instead of failing every download."""

    def setUp(self):
        self.connect = load('media_connect_login', 'media-connect.py')
        self.stored = {'username': 'admin2', 'password': 'new-secret', 'state': 'verified'}

    def run_pass_on(self, fake):
        qbit = mock.Mock()
        with (
            mock.patch.object(self.connect, 'request', fake),
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch.object(self.connect.account_store, 'get', return_value=self.stored),
            mock.patch('builtins.print'),
        ):
            self.connect.pass_on_login('/srv', ('sonarr',), client_factory=lambda: qbit)
        qbit.login.assert_called_once_with('admin2', 'new-secret')
        return fake

    def test_a_client_with_the_old_login_gets_the_new_one(self):
        fake = self.run_pass_on(
            FakeArr({('sonarr', '/downloadclient'): [neko_client('tvCategory', 'tv')]}, test_ok=False)
        )
        puts = [payload for app, endpoint, method, payload in fake.calls if method == 'PUT']
        self.assertEqual(fake.sent('PUT'), [('sonarr', '/downloadclient/3?forceSave=true')])
        fields = {f['name']: f['value'] for f in puts[0]['fields']}
        self.assertEqual((fields['username'], fields['password'], fields['tvCategory']), ('admin2', 'new-secret', 'tv'))

    def test_a_client_that_still_signs_in_is_left_as_it_is(self):
        fake = self.run_pass_on(FakeArr({('sonarr', '/downloadclient'): [neko_client('tvCategory', 'tv')]}))
        self.assertEqual(fake.sent('PUT'), [])

    def test_a_client_pointed_elsewhere_is_not_touched(self):
        fake = FakeArr(
            {('sonarr', '/downloadclient'): [neko_client('tvCategory', 'tv', host='10.0.0.2')]}, test_ok=False
        )
        with self.assertRaises(RuntimeError):
            self.run_pass_on(fake)
        self.assertEqual(fake.sent('PUT'), [])

    def test_the_normal_setup_run_passes_it_on_too(self):
        fake = FakeArr({('sonarr', '/downloadclient'): [neko_client('tvCategory', 'tv')]}, test_ok=False)
        with (
            mock.patch.object(self.connect, 'request', fake),
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch.object(self.connect.account_store, 'get', return_value=self.stored),
            mock.patch.object(self.connect.qbit_setup, 'configure'),
            mock.patch('builtins.print'),
        ):
            self.connect.configure_download_clients('/srv', True, ('sonarr',))
        self.assertEqual(fake.sent('PUT'), [('sonarr', '/downloadclient/3?forceSave=true')])

    def test_account_setup_passes_a_changed_login_on(self):
        setup = load('account_setup_cli', 'account-setup.py')
        config = {'media': {'services': ['sonarr', 'qbittorrent']}}
        before = {'username': 'admin2', 'password': 'old-secret'}
        held = []

        @contextlib.contextmanager
        def lock(config):
            held.append(True)
            yield
            held.pop()

        # It runs inside the lock that backups, app updates and drive jobs hold.
        run = mock.Mock(side_effect=lambda *a, **k: mock.Mock(returncode=0 if held else 9))
        with (
            mock.patch.object(setup.account_store, 'get', return_value=self.stored),
            mock.patch.object(setup, 'lock', lock),
            mock.patch('builtins.print'),
        ):
            self.assertTrue(setup.pass_on_qbittorrent('/c.json', config, ['qbittorrent'], before, run=run))
            self.assertIn('--pass-on-login', run.call_args.args[0])
            run.side_effect = None
            run.reset_mock()
            same = {'username': 'admin2', 'password': 'new-secret'}
            self.assertTrue(setup.pass_on_qbittorrent('/c.json', config, ['qbittorrent'], same, run=run))
            run.assert_not_called()
            run.return_value = mock.Mock(returncode=1)
            self.assertFalse(setup.pass_on_qbittorrent('/c.json', config, ['qbittorrent'], before, run=run))


class QbitAutomaticModeOnlyForLidarrTests(unittest.TestCase):
    """Automatic mode is needed only for Lidarr's music; without Lidarr a choice of
    manual mode in qBittorrent stays."""

    def configure(self, categories, automatic):
        import qbit_setup

        prefs = {'save_path': '/data/downloads', 'auto_tmm_enabled': automatic}
        saved, said = [], []

        def call(endpoint, form=None, json_result=False):
            if endpoint == '/app/preferences':
                return dict(prefs)
            if endpoint == '/app/setPreferences':
                saved.append(json.loads(form['json']))
                prefs.update(saved[-1])
            if endpoint == '/torrents/categories':
                return {c: {'savePath': '/data/downloads/' + c} for c in categories}
            return {}

        fake = mock.Mock(call=call)
        qbit_setup.configure('u', 'p', apply=True, categories=categories, client=fake, output=said.append)
        return saved, said

    def test_manual_mode_stays_without_lidarr(self):
        saved, said = self.configure(('tv', 'movies'), False)
        self.assertEqual(saved, [])
        self.assertFalse(any('automatic mode' in line for line in said))

    def test_with_lidarr_it_is_switched_on_and_said(self):
        saved, said = self.configure(('tv', 'music'), False)
        self.assertEqual(saved, [{'auto_tmm_enabled': True}])
        self.assertTrue(any('Lidarr needs it' in line and 'manual mode' in line for line in said))


class CopyModeTests(unittest.TestCase):
    def test_a_copy_is_never_more_open_than_its_original(self):
        # No copy may give other accounts more than read, and only when the original did.
        for original, copied in ((0o644, 0o664), (0o640, 0o660), (0o600, 0o660), (0o777, 0o664), (0o606, 0o664)):
            with self.subTest(oct(original)):
                self.assertEqual(source_import.copy_mode(SimpleNamespace(st_mode=0o100000 | original)), copied)


class QuotedReasonTests(unittest.TestCase):
    def test_a_reason_quoted_inside_a_sentence_gives_one_full_stop(self):
        from neko_common import without_stop

        for reason, quoted in (
            ('Run setup again.', 'Run setup again'),
            ('no answer', 'no answer'),
            ('waiting...', 'waiting...'),
            (RuntimeError('It failed.'), 'It failed'),
            ('', ''),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(without_stop(reason), quoted)


if __name__ == '__main__':
    unittest.main()
