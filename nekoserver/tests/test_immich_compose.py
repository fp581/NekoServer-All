"""The downloaded Immich release's Compose file is checked before setup starts it, with
the same rules as the monthly update (maintenance.rs valid_model): an altered file gets
no more of this PC than NekoServer gives Immich."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import copy
import io
import json
import os
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules import photos  # noqa: E402

UPLOAD, DB = Path('/srv/nekoserver/photos/immich-library'), Path('/srv/nekoserver/appdata/immich/postgres')
ENV = {'DB_PASSWORD': 'x', 'DB_USERNAME': 'postgres', 'DB_DATABASE_NAME': 'immich'}
# Immich's own file as `docker compose config --format json` shows it (trimmed).
MODEL = {
    'services': {
        'immich-server': {
            'image': 'ghcr.io/immich-app/immich-server:v2.1.0',
            'environment': dict(ENV),
            'volumes': [
                {'type': 'bind', 'source': str(UPLOAD), 'target': '/data'},
                {'type': 'bind', 'source': '/etc/localtime', 'target': '/etc/localtime', 'read_only': True},
            ],
            'ports': [{'mode': 'ingress', 'host_ip': '127.0.0.1', 'target': 2283, 'published': '2283'}],
        },
        'immich-machine-learning': {
            'image': 'ghcr.io/immich-app/immich-machine-learning:v2.1.0',
            'volumes': [{'type': 'volume', 'source': 'model-cache', 'target': '/cache'}],
        },
        'redis': {'image': 'docker.io/valkey/valkey:8'},
        'database': {
            'image': 'ghcr.io/immich-app/postgres:14',
            'environment': {'POSTGRES_PASSWORD': 'x', 'POSTGRES_USER': 'postgres', 'POSTGRES_DB': 'immich'},
            'volumes': [{'type': 'bind', 'source': str(DB), 'target': '/var/lib/postgresql/data'}],
        },
    },
    'volumes': {'model-cache': {'name': 'neko-immich_model-cache'}},
}


# A server's settings as setup keeps them: the drives are named under "storage".
CONFIG = {
    'data_mount': '/srv/nekoserver',
    'media_mount': '/mnt/nekoserver-media',
    'storage': {
        'data_ssd': {'uuid': '11111111-2222-3333-4444-555555555555', 'fstype': 'ext4'},
        'media_hdd': {'uuid': '66666666-7777-8888-9999-000000000000', 'fstype': 'ext4'},
    },
}
BINARY = ROOT / 'runtime/bin/nekoserver-runtime'


# A stand-in for Docker: the volumes that exist now (NEKO_TEST_VOLUMES, as `docker volume
# inspect` shows them), so the check of existing volumes runs without a Docker daemon.
FAKE_DOCKER = """#!/usr/bin/env python3
import json, os, sys
volumes = json.loads(os.environ.get('NEKO_TEST_VOLUMES', '[]'))
args = [a for a in sys.argv[1:] if not a.startswith('--host') and not a.startswith('unix:')]
if args[:2] == ['volume', 'ls']:
    print('\\n'.join(v['Name'] for v in volumes))
elif args[:2] == ['volume', 'inspect']:
    print(json.dumps([v for v in volumes if v['Name'] == args[2]]))
else:
    sys.exit(1)
"""


def runtime(project, config, args, volumes=()):
    """The runtime built from these sources (as CI builds it), asked directly."""
    with tempfile.TemporaryDirectory() as bin_dir:
        docker = Path(bin_dir) / 'docker'
        docker.write_text(FAKE_DOCKER)
        docker.chmod(0o755)
        env = {
            **os.environ,
            'PATH': f'{bin_dir}:{os.environ.get("PATH", "")}',
            'NEKO_TEST_VOLUMES': json.dumps(volumes),
        }
        done = subprocess.run([str(BINARY), *args], capture_output=True, text=True, timeout=60, check=False, env=env)
    return done.returncode, (done.stdout + done.stderr).strip()


def volume(**labels):
    """A volume as `docker volume inspect` shows it."""
    return {'Name': 'neko-immich_model-cache', 'Driver': 'local', 'Options': None, 'Labels': labels or None}


OURS = {'com.docker.compose.project': 'neko-immich', 'com.docker.compose.volume': 'model-cache'}


@unittest.skipUnless(BINARY.is_file(), 'the runtime is not built (python3 runtime/build.py)')
class ImmichComposeTests(unittest.TestCase):
    """The rules live once, in the runtime (check-compose); these tests run the real one."""

    def check(self, change, volumes=()):
        model = copy.deepcopy(MODEL)
        change(model)
        photos.checked_model(model, UPLOAD, DB, CONFIG, ask=lambda *a: runtime(*a, volumes=volumes))

    def refused(self, change, volumes=()):
        with self.assertRaisesRegex(RuntimeError, 'asks for more access to the server than NekoServer gives Immich'):
            self.check(change, volumes)

    def test_keys_that_give_more_access_are_refused(self):
        """Docker's own socket, lifecycle hooks with every right, and secrets or configs read
        from this PC's files are refused by both checks."""
        server = lambda **kw: lambda m: m['services']['immich-server'].update(**kw)  # noqa: E731
        for change in (
            server(use_api_socket=True),
            server(post_start=[{'command': 'sh -c id', 'user': 'root', 'privileged': True}]),
            server(pre_stop=[{'command': 'sh', 'privileged': True}]),
            server(secrets=[{'source': 'key', 'target': 'key'}]),
            lambda m: m.update(secrets={'key': {'file': '/root/.ssh/id_ed25519'}}),
            lambda m: m.update(configs={'shadow': {'file': '/etc/shadow'}}),
        ):
            self.refused(change)

    def test_only_a_volume_compose_made_for_immich_is_used(self):
        """Compose uses an existing volume of a given name as it is (another app's files, or a
        bind of this PC's folders), so only a volume Compose made for Immich passes."""
        self.check(lambda m: None)  # not there yet: Compose makes it
        self.check(lambda m: None, [volume(**OURS)])
        self.refused(lambda m: None, [volume()])  # made by hand
        bound = {**volume(**OURS), 'Options': {'type': 'none', 'o': 'bind', 'device': '/root'}}
        self.refused(lambda m: None, [bound])
        self.refused(lambda m: m['volumes']['model-cache'].update(name='someone-elses-files'))

    def test_photos_moved_to_an_extra_drive_pass(self):
        """Photos moved to an Extra drive from the Drives page are on a drive the settings
        name, so their folder passes."""
        upload = Path('/mnt/nekoserver-drives/d3/photos/immich-library')
        config = copy.deepcopy(CONFIG)
        config['storage']['d3'] = {'uuid': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'fstype': 'ext4', 'added': True}
        config['locations'] = {'photos': 'd3'}
        model = copy.deepcopy(MODEL)
        for volume_ in model['services']['immich-server']['volumes']:
            if volume_.get('source') == str(UPLOAD):
                volume_['source'] = str(upload)
        photos.checked_model(model, upload, DB, config, ask=lambda *a: runtime(*a))

    def test_immichs_own_file_and_the_graphics_chip_pass(self):
        self.check(lambda m: None)
        self.check(lambda m: m['services']['immich-server'].update(devices=['/dev/dri:/dev/dri']))
        self.check(
            lambda m: m['services']['immich-server'].update(
                devices=[{'source': '/dev/dri', 'target': '/dev/dri', 'permissions': 'rwm'}]
            )
        )
        self.check(lambda m: m['services']['redis'].update(security_opt=['no-new-privileges:true']))
        # Rights taken away pass, and the linuxserver images' own given back after that.
        self.check(lambda m: m['services']['redis'].update(cap_drop=['ALL'], read_only=True))
        self.check(lambda m: m['services']['redis'].update(cap_drop=['ALL'], cap_add=['CHOWN', 'SETUID']))

    def test_a_volume_bound_to_this_pcs_files_is_refused(self):
        """A named volume defined as a bind of this PC's folders (such as /) is refused."""
        for definition in (
            {'driver_opts': {'type': 'none', 'o': 'bind', 'device': '/'}},
            {'driver': 'local', 'driver_opts': {'device': '/etc', 'o': 'bind'}},
            {'driver': 'sshfs'},
            {'external': True, 'name': 'someone-elses'},
        ):
            self.refused(lambda m: m['volumes'].update({'model-cache': definition}))

    def test_devices_beyond_the_chip_and_wider_rights_are_refused(self):
        server = lambda **kw: lambda m: m['services']['immich-server'].update(**kw)  # noqa: E731
        for change in (
            server(devices=['/dev/sda:/dev/sda']),
            server(devices=['/dev/dri:/dev/mem']),
            server(devices=['/dev/kmsg']),
            server(device_cgroup_rules=['a *:* rwm']),
            server(cap_add=['SYS_ADMIN']),
            server(cap_add=['NET_ADMIN']),
            server(cap_add=['CHOWN', 'NET_RAW']),
            server(security_opt=['apparmor:unconfined']),
            server(runtime='nvidia'),
            server(gpus='all'),
            server(ports=[{'host_ip': '0.0.0.0', 'target': 2283, 'published': '2283'}]),
            server(privileged=True),
            lambda m: m['services']['redis'].update(devices=['/dev/dri:/dev/dri']),
            lambda m: m['services']['immich-server']['volumes'].append(
                {'type': 'bind', 'source': '/', 'target': '/host'}
            ),
        ):
            self.refused(change)

    def test_a_file_the_update_takes_is_one_the_snapshot_takes(self):
        """Setup and the update share the runtime's rules (check-compose, snapshot_ok), so a
        file such as one with `privileged: false` is taken by both or by neither."""
        import recovery_tools

        plain = copy.deepcopy(MODEL)
        plain['services']['redis']['privileged'] = False
        self.assertEqual(set(recovery_tools.validate_model(plain, UPLOAD, DB)), set(MODEL['services']))
        moved = copy.deepcopy(MODEL)
        moved['services']['database']['volumes'][0]['source'] = '/srv/elsewhere'
        with self.assertRaisesRegex(RuntimeError, 'not in the folders its snapshot copies'):
            recovery_tools.validate_model(moved, UPLOAD, DB)

    def test_the_snapshot_check_and_the_runtime_agree(self):
        """The update and the snapshot check take the same files; otherwise a later setup
        run or snapshot fails."""
        import recovery_tools

        unconfined = copy.deepcopy(MODEL)
        unconfined['services']['redis']['security_opt'] = ['seccomp=unconfined']
        with self.assertRaises(RuntimeError):
            recovery_tools.validate_model(unconfined, UPLOAD, DB)
        self.refused(lambda m: m['services']['redis'].update(security_opt=['seccomp=unconfined']))
        # Immich running as another user, or its photos bound elsewhere: refused by both.
        self.refused(lambda m: m['services']['immich-server'].update(user='1000:1000'))
        self.refused(lambda m: m['services']['immich-server']['volumes'][0].update(target='/photos'))
        # Immich 4's cache folder: taken in its own place only.
        cache = {'type': 'bind', 'source': str(DB.with_name('cache')), 'target': '/cache'}
        elsewhere = {**cache, 'source': '/srv/nekoserver/compose/immich/cache'}
        self.check(lambda m: m['services']['immich-server']['volumes'].append(cache))
        self.refused(lambda m: m['services']['immich-server']['volumes'].append(elsewhere))
        # A cache volume of its own for redis: taken by both.
        cache = lambda m: (  # noqa: E731
            m['services']['redis'].update(volumes=[{'type': 'volume', 'source': 'redis-data', 'target': '/data'}]),
            m['volumes'].update({'redis-data': {'name': 'neko-immich_redis-data'}}),
        )
        self.check(cache)

    def test_a_restore_tests_left_network_is_cleared_before_the_next(self):
        """A network a failed restore test left (neko-rt-<port>) is cleared first, since Docker
        refuses a second network of the same bridge name."""
        import recovery_tools

        calls = []
        left = json.dumps([{'Options': {'com.docker.network.bridge.name': 'neko-rt-2284'},
                            'Labels': {'com.docker.compose.project': 'neko-restore-0123456789ab'}}])  # fmt: skip
        answers = {'ls': 'net1\n', 'inspect': left, 'ps': ''}

        def run(argv):
            calls.append(argv[3:])
            if argv[3:5] == ['ps', '-a']:
                return 'c1\nc2\n'
            return answers.get(argv[4] if argv[3] == 'network' else argv[3], '')

        self.assertEqual(recovery_tools.clear_left_bridge(2284, run), ['neko-restore-0123456789ab'])
        self.assertIn(['rm', 'c1', 'c2'], calls)
        self.assertIn(['network', 'rm', 'net1'], calls)
        # Another port's network, or one still running, is left alone.
        self.assertEqual(recovery_tools.clear_left_bridge(2290, run), [])
        answers['ps'] = 'running1\n'
        with self.assertRaisesRegex(RuntimeError, 'still runs'):
            recovery_tools.clear_left_bridge(2284, run)

    def test_a_restore_test_clears_a_left_network_only_while_it_holds_the_lock(self):
        """Clearing happens only under the lock: otherwise a second test started at the same
        moment could remove the first one's new network and containers (made, not yet
        started) as if a stopped test had left them."""
        import contextlib
        import socket
        from unittest import mock

        import recovery_tools

        order = []

        @contextlib.contextmanager
        def held(config):
            order.append('lock')
            yield

        def stop(argv, *more):
            raise RuntimeError('stop here')

        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        meta = {'database_bytes': 0}
        with contextlib.ExitStack() as stack:
            for name, value in {
                'mounts': lambda config: None,
                'verify_snapshot': lambda path: (meta, {}),
                'new_folder': lambda config, path, kind: Path('/nonexistent/recovery-tests/t'),
                'within': lambda a, b: False,
                'enough_space': lambda path, size: None,
                'regular_files': lambda path: [],
                'isolated_model': lambda *a: {'services': {}},
                'require_root': lambda: None,
                'lock': held,
                'clear_left_bridge': lambda port: order.append('clear'),
                'command': stop,
            }.items():
                stack.enter_context(mock.patch.object(recovery_tools, name, value))
            with self.assertRaises(RuntimeError):
                recovery_tools.restore_test(
                    {}, '/nonexistent/snapshot', '/nonexistent/t', port, apply=True, confirm='RESTORE-ISOLATED'
                )
        self.assertEqual(order, ['lock', 'clear'])

    def test_setup_checks_the_file_before_starting_it(self):
        source = (ROOT / 'modules/photos.py').read_text()
        self.assertNotIn('def chip_only', source)  # no second copy of the rules
        self.assertLess(
            source.index('checked_model(json.loads(shown.stdout), upload, db, cfg)'),
            source.index("compose_up(base, 'Immich', ctx.log, 1200)"),
        )


class ImmichReleaseTests(unittest.TestCase):
    """Against a stand-in for GitHub's API: what setup does with each
    answer its "latest release" lookup can get."""

    def setUp(self):
        self.asked, self.said = [], []

    def answer(self, body):
        # Read as a web answer is: once, then nothing.
        return photos.resolve_immich_version('auto', lambda request, timeout: io.BytesIO(body.encode()))

    def chosen(self, latest, tags):
        """What setup installs while `latest` is GitHub's latest release and Immich has `tags`."""

        def github(request, timeout):
            wanted = request.full_url.split('/immich/')[1]
            self.asked.append(wanted)
            if wanted == 'releases/latest':
                return io.BytesIO(json.dumps({'tag_name': latest, 'prerelease': False}).encode())
            prefix = wanted.removeprefix('git/matching-refs/tags/')
            refs = [{'ref': 'refs/tags/' + t} for t in tags if t.startswith(prefix)]
            return io.BytesIO(json.dumps(refs).encode())

        return photos.resolve_immich_version('auto', github, self.said.append)

    def test_only_a_stable_release_is_taken_and_any_other_answer_is_said_plainly(self):
        self.assertEqual(self.answer(json.dumps({'tag_name': 'v4.3.1', 'prerelease': False})), 'v4.3.1')
        for body in (
            json.dumps({'tag_name': 'v4.4.1', 'prerelease': True}),  # as the monthly update refuses it
            json.dumps({'tag_name': 'v4.4.1', 'draft': True}),
            json.dumps([{'tag_name': 'v4.3.1'}]),  # a list (the releases page), not one release
            'null',
            '<html>sign in to the network</html>',  # a captive portal's page, not JSON
            '',
        ):
            with self.subTest(body=body[:30]), self.assertRaises(RuntimeError) as said:
                self.answer(body)
            self.assertEqual(
                str(said.exception),
                'Setup could not find out which Immich release to install, because GitHub gave no usable answer. Run setup '
                'again later.',
            )

    def test_a_fix_release_of_immich_4_is_installed_with_one_question(self):
        self.assertEqual(self.chosen('v4.0.1', []), 'v4.0.1')
        self.assertEqual((self.asked, self.said), (['releases/latest'], []))

    def test_a_release_without_fixes_waits_for_its_first_one(self):
        """v4.1.0 is out and has no fix release yet: the newest one that has is installed."""
        tags = ['v4.0.0', 'v4.0.1', 'v4.0.2', 'v4.0.10', 'v4.1.0', 'v4.1.1-rc.1', 'v4.0.11_1-dev']
        self.assertEqual(self.chosen('v4.1.0', tags), 'v4.0.10')
        self.assertIn('Immich v4.1.0 is out, but it has no fix release yet, so setup installs v4.0.10', self.said[0])

    def test_immich_3_is_installed_while_immich_4_has_no_fix_release(self):
        self.assertEqual(self.chosen('v4.0.0', ['v4.0.0', 'v3.4.3', 'v3.4.2']), 'v3.4.3')
        self.assertEqual(self.asked, ['releases/latest', 'git/matching-refs/tags/v4.', 'git/matching-refs/tags/v3.'])

    def test_a_fix_for_immich_3_published_last_does_not_hide_immich_4(self):
        self.assertEqual(self.chosen('v3.4.4', ['v3.4.4', 'v4.0.0', 'v4.0.1']), 'v4.0.1')
        self.assertEqual(self.said, [])

    def test_a_newer_major_than_nekoserver_supports_installs_the_newest_supported_one(self):
        self.assertEqual(photos.IMMICH_MAJOR, 4)
        self.assertEqual(self.chosen('v5.0.1', ['v4.0.1', 'v4.2.3', 'v5.0.1']), 'v4.2.3')
        self.assertIn(
            'Immich v5.0.1 is out, but this NekoServer release supports Immich 4, so setup installs v4.2.3',
            self.said[0],
        )
        # A release pinned by hand of a major NekoServer does not support is refused in words.
        with self.assertRaisesRegex(RuntimeError, 'asks for Immich 5 .* does not support yet'):
            photos.resolve_immich_version('v5.0.0')


class ImmichCacheTests(unittest.TestCase):
    """Immich 4's cache folder is on the apps drive, made by NekoServer."""

    LINES = 'services:\n  immich-server:\n    volumes:\n      - ${UPLOAD_LOCATION}:/data\n'
    CACHE_LINE = '      - ./cache:/cache\n'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.cache = self.data / 'appdata/immich/cache'

    def test_the_cache_line_of_immich_4_names_nekoservers_folder(self):
        text = photos.localize_cache(self.LINES + self.CACHE_LINE, 'v4.0.1')
        self.assertEqual(text, self.LINES + '      - ${IMMICH_CACHE_LOCATION}:/cache\n')
        self.assertEqual(photos.localize_cache(self.LINES, 'v3.4.3'), self.LINES)

    def test_a_file_laid_out_another_way_is_refused(self):
        for text, release in (
            (self.LINES, 'v4.0.1'),
            (self.LINES + self.CACHE_LINE * 2, 'v4.0.1'),
            (self.LINES + self.CACHE_LINE.replace('./cache', './other'), 'v4.0.1'),
            (self.LINES + self.CACHE_LINE, 'v3.4.3'),
        ):
            with self.subTest(text=text, release=release), self.assertRaisesRegex(RuntimeError, 'not laid out'):
                photos.localize_cache(text, release)

    def test_the_settings_name_the_cache_only_when_there_is_one(self):
        upload, db = Path('/u'), Path('/d')
        self.assertIn(
            f'\nIMMICH_CACHE_LOCATION={self.cache}\n', photos.new_env((upload, db, self.cache), 'v4.0.1', 'UTC')
        )
        self.assertNotIn('CACHE', photos.new_env((upload, db, None), 'v3.4.3', 'UTC'))

    def test_a_folder_with_someone_elses_files_is_never_used(self):
        photos.make_cache_folder(self.data)
        (self.cache / 'places.bin').write_text('x')
        photos.make_cache_folder(self.data)  # NekoServer's own, used again
        (self.cache / '.nekoserver-cache').unlink()
        with self.assertRaisesRegex(RuntimeError, 'files NekoServer did not put there'):
            photos.make_cache_folder(self.data)


class ImmichFoldersAfterANewDriveTests(unittest.TestCase):
    """After a dead HDD with the photos on it, Immich's database (on the SSD) still knows
    its folders, but a photo restore brings back only `upload` and `library`: setup makes
    the others again, or Immich does not start ("Failed to read (/data/encoded-video/.immich)")."""

    OTHERS = ('thumbs', 'encoded-video', 'profile', 'backups')

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ['rm', '-rf', str(self.root)])
        self.library = self.root / 'hdd/photos/immich-library'
        self.db = self.root / 'ssd/appdata/immich/postgres'
        self.db.mkdir(parents=True)
        (self.db / 'PG_VERSION').write_text('14')  # this Immich's database
        self.said = []

    def restored(self, *names):
        """The folders a photo restore copies back with `cp -a`, each with its marker."""
        for name in names:
            (self.library / name).mkdir(parents=True)
            (self.library / name / '.immich').write_bytes(b'')

    def test_a_new_drive_after_a_photo_restore_gets_immichs_other_folders(self):
        self.restored('upload', 'library')
        (self.library / 'upload').chmod(0o750)
        made = photos.immich_folders_back(self.library, self.db, self.said.append)
        self.assertEqual(made, list(self.OTHERS))
        upload = (self.library / 'upload').stat()
        for name in self.OTHERS:
            folder, marker = self.library / name, self.library / name / '.immich'
            with self.subTest(name=name):
                self.assertTrue(folder.is_dir() and marker.is_file())
                self.assertEqual(marker.read_bytes(), b'')
                self.assertEqual(oct(folder.stat().st_mode & 0o7777), oct(0o750))  # as upload
                # Its owner alone (Immich reads it as root); others get no access.
                self.assertEqual(oct(marker.stat().st_mode & 0o7777), oct(0o600))
                for item in (folder, marker):
                    self.assertEqual((item.stat().st_uid, item.stat().st_gid), (upload.st_uid, upload.st_gid))
        self.assertEqual(len(self.said), 1)
        self.assertIn('thumbs, encoded-video, profile and backups', self.said[0])

    def test_folders_and_markers_that_are_there_are_left_as_they_are(self):
        self.restored('upload', 'library', 'thumbs', 'encoded-video', 'backups')
        (self.library / 'thumbs').chmod(0o700)
        (self.library / 'thumbs/.immich').write_bytes(b'kept')
        (self.library / 'thumbs/.immich').chmod(0o600)
        (self.library / 'encoded-video/.immich').unlink()  # a folder without its marker
        (self.library / 'encoded-video/clip.mp4').write_bytes(b'video')
        before = {
            item: (item.stat().st_mode, item.stat().st_mtime_ns)
            for item in (self.library / 'thumbs', self.library / 'thumbs/.immich', self.library / 'upload/.immich')
        }
        made = photos.immich_folders_back(self.library, self.db, self.said.append)
        self.assertEqual(made, ['encoded-video/.immich', 'profile'])
        self.assertEqual({item: (item.stat().st_mode, item.stat().st_mtime_ns) for item in before}, before)
        self.assertEqual((self.library / 'thumbs/.immich').read_bytes(), b'kept')
        self.assertEqual((self.library / 'encoded-video/clip.mp4').read_bytes(), b'video')
        # Run again: everything is there, so nothing is made and nothing is said.
        self.assertEqual(photos.immich_folders_back(self.library, self.db, self.said.append), [])
        self.assertEqual(len(self.said), 1)

    def test_a_new_immich_or_an_empty_drive_gets_nothing(self):
        self.restored('upload')
        empty = self.root / 'new-db'
        empty.mkdir()
        # A new Immich (its database empty) makes its own folders.
        self.assertEqual(photos.immich_folders_back(self.library, empty, self.said.append), [])
        missing = self.root / 'not-mounted/photos/immich-library'
        self.assertEqual(photos.immich_folders_back(missing, self.db, self.said.append), [])
        self.assertFalse(missing.exists())
        self.assertEqual(sorted(p.name for p in self.library.iterdir()), ['upload'])
        self.assertEqual(self.said, [])

    def test_a_media_drive_that_is_not_mounted_stays_an_error_and_nothing_is_made(self):
        from types import SimpleNamespace
        from unittest import mock

        data, media = self.root / 'ssd', self.root / 'hdd'
        self.restored('upload', 'library')  # on the mount point's own folder, the drive not mounted
        config = {
            'data_mount': str(data),
            'media_mount': str(media),
            'locations': {'photos': 'media'},
            'photos': {'deploy_immich': True},
        }
        mounted = lambda key, target: str(target) if Path(target) == data else ('/' if key == 'TARGET' else 'rootfs')
        with (
            mock.patch.object(photos.os, 'geteuid', return_value=0),
            mock.patch.object(photos, 'immich_wanted', return_value=True),
            mock.patch.object(photos, 'findmnt', mounted),
            self.assertRaises(RuntimeError) as said,
        ):
            photos._run(SimpleNamespace(config=config, apply=True, log=self.said.append))
        self.assertIn('is not open, so', str(said.exception))
        self.assertEqual(sorted(p.name for p in self.library.iterdir()), ['library', 'upload'])

    def test_setup_makes_them_after_the_drives_are_checked_and_before_immich_starts(self):
        source = (ROOT / 'modules/photos.py').read_text()
        run = source[source.index('def _run(ctx):') :]
        self.assertLess(run.index('checked_mount(media)'), run.index('immich_folders_back(upload, db, ctx.log)'))
        self.assertLess(run.rindex('verify_storage(cfg)'), run.index('immich_folders_back(upload, db, ctx.log)'))
        self.assertLess(run.index('immich_folders_back(upload, db, ctx.log)'), run.index("compose_up(base, 'Immich'"))


if __name__ == '__main__':
    unittest.main()
