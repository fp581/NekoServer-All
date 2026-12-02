"""The acceptance check reads what the runtime decides (the review of 0.47.1): the drive
check every job makes, and the backups', the outage monitor's and the phone alerts'
states as the dashboard shows them. It kept copies of both, which already disagreed."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acceptance  # noqa: E402
import status_checks  # noqa: E402

TIMER = {'installed': True, 'active': True}


def config(root):
    cfg = json.loads((ROOT / 'config.json').read_text())
    cfg.update(data_mount=str(root / 'data'), media_mount=str(root / 'media'), external_backup_mount=str(root / 'usb'))
    cfg['storage'] = {
        'data_ssd': {'uuid': 'ssd-uuid', 'fstype': 'ext4'},
        'media_hdd': {'uuid': 'hdd-uuid', 'fstype': 'ext4'},
    }
    cfg.setdefault('photos', {})['deploy_immich'] = True
    return cfg


def inspect(states=None, problem=lambda keys: None):
    """The automatic checks of a full inspection, by id, with the runtime's answers."""
    with tempfile.TemporaryDirectory() as tmp:
        with (
            mock.patch.object(acceptance, 'drive_problem', side_effect=lambda cfg, keys: problem(keys)),
            mock.patch.object(acceptance, 'job_states', return_value=(states, None if states else 'no runtime')),
            mock.patch.object(acceptance, 'save'),
        ):
            report = acceptance.inspect(config(Path(tmp)), 'full')
    return {c['id']: c for c in json.loads(json.dumps(report))['automatic']}


def setUpModule():
    """Seen on the rig: a full inspection asked the real Docker, systemd and Tailscale
    (some 70 calls per module). On a server whose Docker could not start each call waited
    out its time limit and the suite took over half an hour; on a running server the
    results read its live state, and the media check's own service was started on it.
    Every command answers as on a PC without them; a test that needs an answer patches
    it itself."""
    absent = subprocess.CompletedProcess([], 1, '', 'not on this test machine')
    for patcher in (
        mock.patch.object(status_checks, 'run', return_value=(None, '')),
        # The media check's own service (it would be started for real) and Tailscale.
        mock.patch.object(subprocess, 'run', return_value=absent),
    ):
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


class JobStatesTests(unittest.TestCase):
    def test_a_backup_the_runtime_calls_failed_fails_here_too(self):
        """A worker systemd could not start writes no report, so its last report still
        says "pass": the runtime marks it failed, and the old copy here passed it."""
        now = time.time()
        rows = [
            {
                'id': 'applications',
                'name': 'App snapshot',
                'status': 'fail',
                'last_success': now - 3600,
                'timer': TIMER,
            },
            {'id': 'host', 'name': 'Host snapshot', 'status': 'pass', 'last_success': now - 3600, 'timer': TIMER},
        ]
        checks = inspect({'backups': rows})
        self.assertEqual(checks['backup:applications']['status'], 'fail')
        self.assertEqual(checks['backup:host']['status'], 'pass')

    def test_the_outage_monitor_and_phone_alerts_are_the_runtimes_answer(self):
        now = time.time()
        states = {
            'backups': [],
            'heartbeat': {'status': 'stale', 'last_success': now - 9000, 'timer': TIMER},
            'notifications': {'status': 'pass', 'last_success': now - 60, 'timer': TIMER},
        }
        checks = inspect(states)
        self.assertEqual(checks['heartbeat:delivery']['status'], 'fail')
        self.assertEqual(checks['notifications:delivery']['status'], 'pass')
        self.assertEqual(checks['notifications:timer']['status'], 'pass')

    def test_without_the_runtimes_answer_no_backup_passes(self):
        checks = inspect(None)
        self.assertEqual(checks['backup:states']['status'], 'blocked')
        self.assertFalse(any(c['status'] == 'pass' for k, c in checks.items() if k.startswith('backup:')))

    def test_the_runtime_is_asked_and_its_line_of_json_read(self):
        said = []

        def ask(project, cfg, args):
            said.append(args)
            assert Path(args[args.index('--config') + 1]).is_file()
            return 0, 'a warning on stderr\n{"backups": [], "heartbeat": {}}\nanother line'

        states, why = acceptance.job_states({'data_mount': '/srv/x'}, ask=ask)
        self.assertEqual(said[0][0], 'job-states')
        self.assertEqual((states, why), ({'backups': [], 'heartbeat': {}}, None))
        refused = acceptance.job_states({}, ask=lambda *a: (1, 'NekoServer runtime failed: Run it as root'))
        self.assertEqual(refused, (None, 'Run it as root'))

    def test_setup_keeps_no_copy_of_the_job_rules(self):
        for name in ('JOBS', 'backups', 'job_row', 'retired', 'heartbeat_status', 'notification_status'):
            self.assertFalse(hasattr(status_checks, name), name)


class MonthlyJobCheckTests(unittest.TestCase):
    def test_the_monthly_jobs_settings_are_compared_with_what_setup_writes(self):
        """Seen on a real server (1.1.0): the check compared the job's settings file with
        the settings as they are, and setup writes them with the monthly time resolved and
        the folders it decided, so the check could not pass on any server."""
        import native_runtime
        from modules import maintenance

        config = {'data_mount': '/srv/x', 'maintenance': {'update_day': 'Wed'}}
        written = {**config, 'maintenance': {'update_day': 'Wed', 'time': '02:30'}, 'paths': {'music': '/m'}}
        private = mock.Mock()
        private.stat.return_value = mock.Mock(st_uid=0, st_mode=0o100600)
        binary = '/opt/x/nekoserver-runtime'
        loaded = ' --config ' + str(private)
        health = mock.Mock()
        health.read_json.return_value = written
        health.run.return_value = (0, f'{binary} maintenance-resume --config {private}')
        job = ('nekoserver-maintenance.service', binary, 'maintenance', False)
        with (
            mock.patch.object(native_runtime, 'safe_path', return_value=private),
            mock.patch.object(maintenance, 'guard_settings', return_value=written),
        ):
            self.assertTrue(native_runtime.maintenance_ok(True, job, loaded, config, health))
            # Another settings file than setup would write now: not passed.
            health.read_json.return_value = {**written, 'paths': {'music': '/elsewhere'}}
            self.assertFalse(native_runtime.maintenance_ok(True, job, loaded, config, health))
            health.read_json.return_value = config
            self.assertFalse(native_runtime.maintenance_ok(True, job, loaded, config, health))


class DriveCheckTests(unittest.TestCase):
    def test_no_backup_report_is_read_past_a_refused_drive(self):
        """The review of 0.47.2: the SSD's identity was refused, yet its backup reports
        were read and passed."""
        now = time.time()
        rows = [{'id': 'host', 'name': 'Host snapshot', 'status': 'pass', 'last_success': now - 60, 'timer': TIMER}]
        refused = 'Drive check failed: /srv/nekoserver is mounted with another Btrfs subvolume'
        checks = inspect({'backups': rows}, problem=lambda keys: refused if 'data_ssd' in keys else None)
        self.assertEqual(checks['mount:data_ssd']['status'], 'fail')
        self.assertNotEqual(checks['backup:host']['status'] if 'backup:host' in checks else None, 'pass')
        self.assertEqual(checks['backup:states']['status'], 'blocked')
        self.assertIn('drive verification', checks['backup:states']['detail'])
        # The runtime itself reads them only from drives that pass the check every job makes.
        source = (ROOT / 'runtime/src/collect.rs').read_text()
        states = source[source.index('pub fn job_states(') : source.index('pub fn run(a: &Args)')]
        self.assertIn('crate::backup::checked_drive(', states)
        self.assertNotIn('mount_info(', states)

    def test_a_drive_the_runtime_refuses_is_not_passed(self):
        """A copied LUN has the right UUID and filesystem: the old check here passed it,
        and every backup refused it."""
        nas = 'Drive check failed: /mnt/m has the right UUID but is on another NAS disk (0x2, not 0x1)'
        checks = inspect({'backups': []}, problem=lambda keys: nas if keys == ('media_hdd',) else None)
        self.assertEqual(checks['mount:data_ssd']['status'], 'pass')
        self.assertEqual(checks['mount:media_hdd']['status'], 'fail')
        self.assertIn('another NAS disk', checks['mount:media_hdd']['detail'])
        # Nothing private is read past a drive that is not the right one.
        self.assertEqual(checks['bundle']['status'], 'blocked')

    def test_two_drives_that_are_one_filesystem_fail_together(self):
        both = 'The SSD and the HDD must be two different filesystems'
        checks = inspect({'backups': []}, problem=lambda keys: both if len(keys) == 2 else None)
        self.assertEqual(checks['mount:distinct']['status'], 'fail')
        self.assertEqual(checks['mount:distinct']['detail'], both)

    def test_the_usb_drive_is_the_nas_disk_setup_chose(self):
        """The review of 0.47.2's sweep: the USB backup drive passed on its UUID alone, so a
        restored or copied NAS LUN mounted in its place passed too."""
        other = 'Drive check failed: /mnt/usb has the right UUID but is on another NAS disk (0x2, not 0x1)'
        with mock.patch.object(acceptance.health, 'mount_info', return_value={'status': 'mounted'}):
            checks = inspect({'backups': []}, problem=lambda keys: other if keys == ('usb',) else None)
        self.assertEqual(checks['external:identity']['status'], 'fail')
        self.assertIn('another NAS disk', checks['external:identity']['detail'])
        with mock.patch.object(acceptance.health, 'mount_info', return_value={'status': 'mounted'}):
            self.assertEqual(inspect({'backups': []})['external:identity']['status'], 'pass')

    def test_the_drive_check_is_given_the_usb_drives_settings(self):
        import neko_common

        asked = []
        cfg = {'data_mount': '/srv/x', 'media_mount': '/mnt/m', 'external_backup_mount': '/mnt/usb', 'storage': {},
               'photos': {'external_backup_uuid': 'u1', 'external_backup_fstype': 'exfat',
                          'external_backup_network': {'wwn': '0x1'}, 'deploy_immich': True}}  # fmt: skip

        def ask(project, config, args):
            asked.append(json.loads(Path(args[args.index('--config') + 1]).read_text()))
            return 0, 'ok'

        neko_common.verify_storage(cfg, ('usb',), ask=ask)
        self.assertEqual(asked[0]['external_backup_mount'], '/mnt/usb')
        self.assertEqual(asked[0]['photos']['external_backup_network'], {'wwn': '0x1'})
        self.assertNotIn('deploy_immich', asked[0]['photos'])

    def test_the_runtimes_drive_check_is_the_one_asked(self):
        with mock.patch.object(acceptance, 'verify_storage', side_effect=RuntimeError('wrong subvolume')) as asked:
            self.assertEqual(acceptance.drive_problem({}, ('data_ssd',)), 'wrong subvolume')
        asked.assert_called_once_with({}, ('data_ssd',), writable=True)

    def test_the_ssd_and_the_hdd_must_take_new_files(self):
        """Deep check 431 (seen with the real runtime and a loop drive mounted read-only):
        the drive setup chose, turned read-only by Linux after write errors, passed as
        mounted. The USB drive is judged by its identity alone."""
        asked = []

        def ask(project, config, args):
            asked.append(args)
            return 0, 'ok'

        with mock.patch('native_runtime.ask_runtime', side_effect=ask):
            for keys in (('data_ssd',), ('media_hdd',), ('data_ssd', 'media_hdd'), ('usb',)):
                self.assertIsNone(acceptance.drive_problem(config(Path('/tmp/x')), keys))
        self.assertEqual(['--writable' in args for args in asked], [True, True, True, False])


class ShownUnitsTests(unittest.TestCase):
    def test_a_mount_unit_with_a_dash_is_read_as_either_systemd_prints_it(self):
        """Seen on the rig (systemd 262): `systemctl show` quotes a name with an escaped
        dash, so the Docker guard of the usual media drive (/mnt/nekoserver-media) never
        matched and the acceptance check failed."""
        unit = r'mnt-nekoserver\x2dmedia.mount'
        older = 'srv-nekoserver.mount ' + unit
        newer = r'srv-nekoserver.mount "mnt-nekoserver\\x2dmedia.mount"'
        for shown in (older, newer):
            self.assertLessEqual({'srv-nekoserver.mount', unit}, acceptance.shown_units(shown))
        self.assertNotIn(unit, acceptance.shown_units('srv-nekoserver.mount'))
        self.assertEqual(acceptance.shown_units('a.mount "b'), {'a.mount', '"b'})  # not closed: as printed


class ImmichContainerTests(unittest.TestCase):
    """Seen on the rig (0.47.3): the check of Immich's running containers read a list that
    0.47.1 had removed (recovery_tools.IMMICH_BINDINGS). The error was taken for a bad
    container, so every Immich container failed, and with it the home addresses' step
    (gateway_lan) on every server with Immich."""

    def checked(self, server_target, database_target, read_only=()):
        """`read_only`: the services whose folder Docker mounted read-only."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            binds = {
                'immich-server': (str(acceptance.photo_library(cfg)), server_target),
                'database': (cfg['data_mount'] + '/appdata/immich/postgres', database_target),
            }
            asked = []

            def docker(argv, timeout):
                if 'ps' in argv:
                    asked.append(argv[-1].rsplit('=', 1)[1])
                    return 0, 'a' * 12 + '\n'
                service = asked[-1]
                labels = {'com.docker.compose.project': 'neko-immich', 'com.docker.compose.service': service}
                mounts = [{'Type': 'bind', 'Source': s, 'Destination': t, 'RW': service not in read_only} for s, t in [binds[service]]] if service in binds else []  # fmt: skip
                ports = (
                    {'2283/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '2283'}]} if service == 'immich-server' else {}
                )
                state = {'Status': 'running', 'Health': {'Status': 'healthy'}}
                container = {'Config': {'Labels': labels}, 'State': state, 'Mounts': mounts}
                return 0, json.dumps([{**container, 'NetworkSettings': {'Ports': ports, 'Networks': {}}}])

            with mock.patch.object(acceptance.health, 'run', side_effect=docker):
                return {r['id']: r['status'] for r in acceptance.containers(cfg, photos=True)}

    def test_immichs_running_containers_pass_where_the_snapshot_looks(self):
        for server in ('/data', '/usr/src/app/upload'):  # the newer and the older image
            states = self.checked(server, '/var/lib/postgresql/data')
            self.assertEqual(set(states.values()), {'pass'}, states)
        self.assertEqual(len(states), 4)

    def test_photos_bound_somewhere_else_still_fail(self):
        states = self.checked('/photos', '/var/lib/postgresql/data')
        self.assertEqual(states['container:immich-server'], 'fail')
        self.assertEqual(states['container:database'], 'pass')

    def test_photos_or_a_database_immich_cannot_write_to_fail(self):
        """Review of 0.51.2: the folders were the right ones, so a read-only mount passed."""
        for service in ('immich-server', 'database'):
            states = self.checked('/data', '/var/lib/postgresql/data', read_only=(service,))
            self.assertEqual(states.pop('container:' + service), 'fail')
            self.assertEqual(set(states.values()), {'pass'}, states)


class AppDataContainerTests(unittest.TestCase):
    """Review of 0.51.2: Jellyfin's settings and Navidrome's database are written by the
    app: their folder mounted read-only passed the container check, on its path alone."""

    def checked(self, read_only=()):
        """Jellyfin's and Navidrome's containers as setup makes them; `read_only`: the
        apps whose own data folder Docker mounted read-only."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            cfg['media']['services'] = ['jellyfin', 'navidrome']
            films = acceptance.files_root(cfg, 'movies') / 'library'
            music = acceptance.files_root(cfg, 'music') / 'library'
            # (folder, where the app sees it, writable)
            binds = {
                'jellyfin': [
                    (cfg['data_mount'] + '/appdata/jellyfin', '/config', 'jellyfin' not in read_only),
                    (str(films / 'movies'), '/data/movies', True),
                    (str(films / 'tv'), '/data/tv', True),
                ],
                'navidrome': [
                    (cfg['data_mount'] + '/appdata/navidrome', '/data', 'navidrome' not in read_only),
                    (str(music / 'music'), '/music', False),
                ],
            }
            asked = []

            def docker(argv, timeout):
                if 'ps' in argv:
                    asked.append(argv[-1].rsplit('=', 1)[1])
                    return 0, 'a' * 12 + '\n'
                app = asked[-1]
                port = str(acceptance.health.APPS[app][2])
                container = {
                    'Config': {
                        'Labels': {'com.docker.compose.project': 'neko-' + app, 'com.docker.compose.service': app}
                    },
                    'State': {'Status': 'running', 'Health': {'Status': 'healthy'}},
                    'Mounts': [{'Type': 'bind', 'Source': s, 'Destination': t, 'RW': rw} for s, t, rw in binds[app]],
                    'NetworkSettings': {
                        'Ports': {port + '/tcp': [{'HostIp': '127.0.0.1', 'HostPort': port}]},
                        'Networks': {'nekoserver-media': {}},
                    },
                }
                return 0, json.dumps([container])

            with mock.patch.object(acceptance.health, 'run', side_effect=docker):
                return {r['id']: r['status'] for r in acceptance.containers(cfg)}

    def test_app_data_the_app_cannot_write_to_fails(self):
        self.assertEqual(self.checked(), {'container:jellyfin': 'pass', 'container:navidrome': 'pass'})
        self.assertEqual(
            self.checked(read_only=('jellyfin',)), {'container:jellyfin': 'fail', 'container:navidrome': 'pass'}
        )
        self.assertEqual(
            self.checked(read_only=('navidrome',)), {'container:jellyfin': 'pass', 'container:navidrome': 'fail'}
        )


class LibraryWriterContainerTests(unittest.TestCase):
    """Deep check 426: Sonarr, Radarr, Lidarr and qBittorrent import, rename and download
    into the library, but their library mounted read-only passed the container check on
    its path alone. A monthly update checks them that way, and they stay that way when it
    cannot open them up again (an app slow to answer) until its resume does."""

    def checked(self, read_only=()):
        """The four apps' containers as setup makes them; `read_only`: the apps whose
        library (or, for qBittorrent, its music downloads) Docker mounted read-only."""
        apps = ['sonarr', 'radarr', 'lidarr', 'qbittorrent']
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            cfg['media']['services'] = apps
            films = acceptance.files_root(cfg, 'movies') / 'library'
            music = acceptance.files_root(cfg, 'music') / 'library'
            binds = {
                app: [
                    (cfg['data_mount'] + '/appdata/' + app, '/config', True),
                    (
                        str(music if app == 'lidarr' else films / 'downloads' if app == 'qbittorrent' else films),
                        '/data/downloads' if app == 'qbittorrent' else '/data',
                        not (app in read_only and app != 'qbittorrent'),
                    ),
                ]
                for app in apps
            }
            downloads = str(acceptance.music_downloads(cfg))
            binds['qbittorrent'].append((downloads, '/data/downloads/music', 'qbittorrent' not in read_only))
            asked = []

            def docker(argv, timeout):
                if 'ps' in argv:
                    asked.append(argv[-1].rsplit('=', 1)[1])
                    return 0, 'a' * 12 + '\n'
                app = asked[-1]
                port = str(acceptance.health.APPS[app][2])
                container = {
                    'Config': {
                        'Labels': {'com.docker.compose.project': 'neko-' + app, 'com.docker.compose.service': app}
                    },
                    'State': {'Status': 'running', 'Health': {'Status': 'healthy'}},
                    'Mounts': [{'Type': 'bind', 'Source': s, 'Destination': t, 'RW': rw} for s, t, rw in binds[app]],
                    'NetworkSettings': {
                        'Ports': {port + '/tcp': [{'HostIp': '127.0.0.1', 'HostPort': port}]},
                        'Networks': {'nekoserver-media': {}},
                    },
                }
                return 0, json.dumps([container])

            with mock.patch.object(acceptance.health, 'run', side_effect=docker):
                return {r['id']: r['status'] for r in acceptance.containers(cfg)}

    def test_a_library_the_app_cannot_write_to_fails(self):
        self.assertEqual(set(self.checked().values()), {'pass'})
        for app in ('sonarr', 'radarr', 'lidarr', 'qbittorrent'):
            states = self.checked(read_only=(app,))
            self.assertEqual(states.pop('container:' + app), 'fail', app)
            self.assertEqual(set(states.values()), {'pass'}, states)


if __name__ == '__main__':
    unittest.main()
