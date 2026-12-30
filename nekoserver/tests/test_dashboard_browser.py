"""The dashboard in a real browser: the runtime's own web server (runtime/bin) serves
dashboard/ and a stand-in snapshot, and Chromium (Playwright) opens it. Skipped where
Node, Playwright, Chromium or a built runtime is missing, and as root (the web server
refuses to run as root)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BROWSER = Path(__file__).resolve().parent / 'dashboard_browser.mjs'
RUNTIME = ROOT / 'runtime/bin/nekoserver-runtime'
NODE = shutil.which('node')


def playwright_works():
    if not NODE or not RUNTIME.is_file() or os.geteuid() == 0:
        return False
    probe = "require('playwright').chromium.launch().then(b => b.close())"
    try:
        return subprocess.run([NODE, '-e', probe], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# Asked once: each ask starts Chromium, and one that timed out on a busy machine skipped a
# whole class (which CI's run.sh counts as a failure).
BROWSER_WORKS = playwright_works()


def snapshot():
    """A server with ten apps, two drives (one nearly full, with a SMART warning) and an
    app update waiting: enough for every page to have its cards and buttons."""
    now = time.time()
    names = ['Jellyfin', 'Immich', 'Navidrome', 'Nextcloud', 'Seerr', 'Sonarr', 'Radarr', 'Lidarr', 'Prowlarr']
    apps = [{'id': n.lower(), 'name': n, 'state': 'running', 'responding': True} for n in names]
    return {
        'format': 'neko-dashboard-v1',
        'generated_at': now,
        'late_after': 630,
        'version': '0.51.2',
        'acceptance': {'status': 'complete'},
        'applications': apps,
        'storage': [
            {'id': 'data_ssd', 'name': 'Apps drive', 'status': 'mounted', 'total': 1e12, 'used': 4e11},
            {
                'id': 'media_hdd',
                'name': 'Media drive',
                'status': 'mounted',
                'total': 8e12,
                'used': 7.7e12,
                'used_percent': 96,
                'smart': {'status': 'warning', 'reason': 'Reallocated sectors: 8'},
            },
        ],
        'heartbeat': {'status': 'pass'},
        'notifications': {'status': 'pass'},
        'startup': [{'unit': 'docker.service', 'name': 'Docker', 'enabled': False}],
        'waiting_updates': {
            'settle_days': 7,
            'apps': [
                {
                    'app': 'jellyfin',
                    'installed': '10.11.1',
                    'waiting': [
                        {'version': '10.11.2', 'first_seen': now - 9 * 86400, 'installs_from': now - 2 * 86400},
                        {'version': '10.11.3', 'first_seen': now - 86400, 'installs_from': now + 6 * 86400},
                    ],
                }
            ],
        },
    }


def media_answer():
    """media_locations.py's last answer, as the stand-in control service hands it over."""
    films = {
        'kind': 'movies',
        'words': 'films',
        'library': '/mnt/nekoserver-media/library/movies',
        'downloads': True,
        'target': 'library',
        'folders': [
            {
                'slot': 'movies',
                'use': 'in_place',
                'path': '/mnt/nas/a-very-long-shared-folder-name-from-the-nas/films',
                'new_files': False,
                'ready': False,
                'reason': 'Your films are not there now (nas:/volume1/a-very-long-shared-folder-name is not connected).',
                'made': None,
            }
        ],
        # The Extra drives a folder can be made on.
        'drives': [{'drive': 'd4', 'words': 'Extra drive d4', 'path': '/mnt/nekoserver-drives/d4/media/movies'}],
        'copies': [],
        'room': 7,
        'full': None,
    }
    shows = {**films, 'kind': 'tv', 'words': 'shows', 'folders': [], 'room': 8}
    result = {'format': 'neko-media-folders-v1', 'state': 'done', 'message': 'Done.', 'notes': [], 'next': []}
    return {'ok': True, 'working': False, 'result': {**result, 'kinds': [films, shows]}}


def drives_snapshot():
    """The snapshot with where the data is (collect.rs data_kinds): the photos backed up on
    the drive they are on, and the music, on the Apps drive, movable onto the backups'
    drive (which needs the move window's tick)."""
    beside = (
        'Your music would then be backed up on the drive it is on. That backup protects you from a mistake '
        '(a file deleted or changed), not from losing that drive. Music is not in the weekly USB copy: losing '
        'that drive loses your music and its backup.'
    )
    kinds = [
        {
            'kind': 'photos',
            'words': 'Photos',
            'place': 'media',
            'place_words': 'Media drive',
            'bytes': 4e11,
            'measured_at': time.time() - 600,
            'old_copies': [],
            'same_drive': True,
            'targets': [{'to': 'ssd', 'words': 'Apps drive', 'ok': True, 'beside': [], 'beside_words': None}],
        },
        {
            'kind': 'music',
            'words': 'Music',
            'place': 'ssd',
            'place_words': 'Apps drive',
            'bytes': 3e10,
            'measured_at': time.time() - 600,
            'old_copies': [],
            'same_drive': False,
            'targets': [
                {
                    'to': 'media',
                    'words': 'Media drive',
                    'ok': True,
                    'beside': ['music'],
                    'beside_words': beside,
                }
            ],
        },
    ]
    return {**snapshot(), 'data_kinds': kinds, 'storage_job': {'working': False, 'unfinished': False}}


def drives_to_press():
    """The snapshot and the look for a Drives page with every button on it: a disk whose
    files can be kept, one that must be erased, an Extra drive that holds nothing, and
    music moved to the Apps drive with its old copy still on the media drive."""
    disk = lambda dev, by_id, role, **more: {
        'dev': dev, 'by_id': by_id, 'role': role, 'role_words': 'Not in use', 'drive': None, 'drive_words': None,
        'model': 'WDC WD5000', 'serial': 'S-' + dev, 'size_bytes': 5e11, 'transport': 'sata', 'rotational': True,
        **more,
    }  # fmt: skip
    disks = [
        disk('sdc', 'ata-KEEP_0001', 'none'),
        disk('sdd', 'ata-ERASE_0002', 'none', model='Windows disk'),
        disk('sde', 'ata-EXTRA_0004', 'extra', drive='d4', drive_words='Extra drive d4', role_words='Extra drive'),
    ]
    look = [
        {'by_id': 'ata-KEEP_0001', 'offer': 'take_over', 'model': 'WDC WD5000', 'serial': 'S-sdc', 'size_bytes': 5e11},
        {'by_id': 'ata-ERASE_0002', 'offer': 'erase', 'model': 'Windows disk', 'serial': 'S-0002', 'size_bytes': 5e11,
         'on_it': 'an NTFS filesystem', 'fs': {'type': 'ntfs', 'label': 'DATA', 'used_bytes': 1e9},
         'confirm_words': '500 GB 0002'},
        {'by_id': 'ata-EXTRA_0004', 'can_release': True},
    ]  # fmt: skip
    music = {
        'kind': 'music', 'words': 'Music', 'place': 'ssd', 'place_words': 'Apps drive', 'bytes': 3e10,
        'measured_at': time.time() - 600, 'same_drive': False, 'targets': [],
        'old_copies': [{'copy': '70d5306d30f68726', 'id': '1a2b3c4d5e6f7081', 'place': 'media',
                        'place_words': 'Media drive', 'bytes': 3e10, 'at': time.time() - 3600,
                        'delete_words': 'delete music'}],
    }  # fmt: skip
    status = {
        **snapshot(),
        'disks': disks,
        'data_kinds': [music],
        'storage_job': {'working': False, 'unfinished': False},
    }
    return status, look


class StandInControl(threading.Thread):
    """The control service, signed in, answering the Media folders page; every request
    it was given is kept in `asked`."""

    BROWSE = {
        '': {
            'ok': True,
            'path': None,
            'parent': None,
            'more': False,
            'folders': [{'name': '/mnt/nas', 'path': '/mnt/nas', 'mount': True, 'share': True}],
        },
        '/mnt/nas': {
            'ok': True,
            'path': '/mnt/nas',
            'parent': '/mnt',
            'more': False,
            'folders': [{'name': 'films', 'path': '/mnt/nas/films', 'mount': False}],
        },
    }

    def __init__(self, path):
        super().__init__(daemon=True)
        self.asked = []
        # The unlock ran out on the service (12 hours, or it restarted) while the page last
        # read this device as signed in: every app change is refused, as the service does.
        self.run_out = False
        # This device not signed in (the Media folders page then offers to unlock).
        self.signed_out = False
        # The Drives page's job, as storage-state answers it (None: nothing at work).
        self.storage_job = None
        # What the last look found for each disk (storage-state's look.disks).
        self.look_disks = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(16)

    def answer(self, request):
        op = request.get('op')
        if op == 'status':
            signed = not self.signed_out
            access = {'local': True, 'pin_set': True, 'unlocked': signed, 'signed_in': signed}
            return {
                'ok': True,
                'format': 'neko-control-v1',
                'fans': {'enabled': False, 'outputs': []},
                'lights': {'status': 'disabled', 'devices': []},
                'access': access,
                'apps': {'available': True, 'actions': []},
            }
        if self.run_out and op.startswith('app_'):
            return {'ok': False, 'error': 'E43', 'message': 'Enter your PIN to change this'}
        if op == 'app_media_state':
            return media_answer()
        if op == 'app_storage_state':
            job = self.storage_job or {'working': False, 'unfinished': False, 'result': None}
            look = {'at': time.time() - 60, 'disks': self.look_disks}
            return {'ok': True, 'looked_at': time.time() - 60, 'look': look, 'storage_job': job}
        if op == 'app_media_browse':
            return self.BROWSE.get(request.get('path') or '', {'ok': False, 'error': 'E42', 'message': 'No.'})
        return {'ok': True, 'id': 'abc', 'message': 'Working on it.'}

    def run(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            with connection, connection.makefile('rw') as stream:
                request = json.loads(stream.readline())
                self.asked.append(request)
                stream.write(json.dumps(self.answer(request)) + '\n')
                stream.flush()


def serve(status_file, control):
    """The runtime's web server for the page, on a free port: (process, address)."""
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    command = [str(RUNTIME), 'serve', '--assets', str(ROOT / 'dashboard'), '--status', str(status_file)]
    command += ['--port', str(port), '--control', str(control)]
    server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(('127.0.0.1', port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.05)
    return server, f'http://127.0.0.1:{port}/'


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class DashboardInBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(snapshot()))
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        command = [str(RUNTIME), 'serve', '--assets', str(ROOT / 'dashboard'), '--status', str(status)]
        command += ['--port', str(port), '--control', str(Path(cls.folder.name) / 'no-control.sock')]
        cls.server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.address = f'http://127.0.0.1:{port}/'
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.folder.cleanup()

    def browse(self, *checks):
        result = subprocess.run(
            [NODE, str(BROWSER), self.address, json.dumps(checks)],
            capture_output=True,
            text=True,
            timeout=180,
            check=True,
        )
        return json.loads(result.stdout)

    def test_keyboard_focus_stays_put_when_the_page_refreshes(self):
        # The page redraws itself every few seconds (Your apps every 3 s, Updates every 15 s):
        # a keyboard user who Tabbed to an app's ⋯ or an update's button keeps that focus.
        checks = [
            ('apps', 'Actions for Sonarr', 'control'),
            ('home', 'Actions for Immich', 'control'),
            ('updates', 'Install at the next update night', 'status'),
            ('updates', 'Check for updates', 'status'),
        ]
        answers = self.browse(*[('focusAfterRefresh', {'route': r, 'label': l, 'reload': k}) for r, l, k in checks])
        for (route, label, _), answer in zip(checks, answers):
            with self.subTest(route=route, label=label):
                self.assertEqual(answer, {'before': label, 'after': label})

    def test_a_page_whose_work_needs_the_control_service_says_its_controls_are_unavailable(self):
        # No control service here (E21): every page whose work needs it says so at once,
        # instead of offering to unlock or asking for the PIN first.
        routes = ['cooling', 'media', 'drives', 'updates', 'ask', 'home', 'apps']
        answers = self.browse(*[('pageText', {'route': r, 'id': 'problem'}) for r in routes])
        for route, said in zip(routes, answers):
            with self.subTest(route=route):
                if route in ('home', 'apps'):  # their own work goes on without it
                    self.assertNotIn('E21', said)
                else:
                    # Its title first; the code after it, for searching and for Help.
                    away = 'Fan and lighting controls' if route == 'cooling' else 'Server controls'
                    self.assertTrue(said.startswith(away + ' are unavailable. '), said)
                    self.assertIn('Can’t reach the control service.', said)
                    self.assertTrue(said.endswith('Help with E21'), said)
        (media,) = self.browse(('pageText', {'route': 'media', 'id': 'media-folders'}))
        self.assertIn('E21', media)
        self.assertNotIn('Unlock', media)
        (keys,) = self.browse(('pageKeys', {'route': 'media', 'id': 'media-folders'}))
        self.assertNotIn('media-unlock', keys)

    def test_the_menu_never_hides_alerts_and_help(self):
        # With every extra's page in it: all of it in a window 900 pixels high; in a lower one,
        # or on a tablet's narrow menu, the last two stay at its foot.
        (whole, low, tablet) = self.browse(
            ('menuInSight', {'width': 1280, 'height': 900}),
            ('menuInSight', {'width': 1280, 'height': 620}),
            ('menuInSight', {'width': 1000, 'height': 700}),
        )
        self.assertEqual(len(whole), 19)
        for seen in (low, tablet):
            self.assertEqual(seen[-2:], ['attention', 'help'])

    def test_a_phone_at_200_percent_zoom_needs_no_sideways_scrolling(self):
        # A 390 px phone at 200% zoom is 195 CSS pixels wide: the cards' badges ("Won't start
        # after a restart", "Not checked yet") stay inside their cards, and no page scrolls
        # sideways.
        routes = [
            'home',
            'apps',
            'backups',
            'restore',
            'hardware',
            'sensors',
            'cooling',
            'processes',
            'health',
            'updates',
        ]
        routes += ['media', 'drives', 'attention', 'help']
        for width in (390, 320, 195):
            answers = self.browse(*[('pageWidth', {'route': r, 'width': width}) for r in routes])
            for route, (scroll, window, overlap) in zip(routes, answers):
                with self.subTest(route=route, width=width):
                    self.assertLessEqual(scroll, window)
                    self.assertFalse(overlap, "the title of the page is under its buttons")


def long_labels_snapshot():
    """The snapshot after the media drive was replaced: the USB backup drive was away for the
    weekly copy, and six backups are not on the new drive yet. That gives a long label in the
    Backups page's top tiles and on every card."""
    now = time.time()
    timer = {'installed': True, 'active': True, 'known': True}
    away = {'id': 'usb', 'name': 'Weekly USB copy', 'status': 'fail', 'usb_away': True, 'last_success': now - 9e5}
    names = ('Immich database backup', 'Nightly app backup', 'Server settings backup', 'Music backup')
    names += ('Photo copy to the media drive', 'Nextcloud files backup')
    elsewhere = [
        {'id': f'copy-{n}', 'name': name, 'status': 'unknown', 'earlier': {'at': now - 9e5, 'replaced': True}}
        for n, name in enumerate(names)
    ]
    checks = [
        {'id': 'archive', 'name': 'Photo copy to the media drive', 'at': None, 'full_at': None, 'elsewhere': True},
        {'id': 'apps', 'name': 'Nightly app backup', 'at': now, 'full_at': now - 9e6, 'damaged': 0, 'unverified': 3},
    ]
    backups = [{**job, 'timer': timer} for job in [away, *elsewhere]]
    return {**snapshot(), 'backups': backups, 'backups_listed': True, 'integrity': checks}


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class LongLabelsInBrowserTests(unittest.TestCase):
    LONGEST = '1 backup needs attention · 6 backups are not on the drive in use yet'

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(long_labels_snapshot()))
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'no-control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.folder.cleanup()

    browse = DashboardInBrowserTests.browse

    def test_a_long_label_wraps_inside_its_tile_and_a_short_one_stays_on_one_line(self):
        (words,) = self.browse(('pageText', {'route': 'backups', 'id': 'protection'}))
        self.assertIn(self.LONGEST, words)
        wanted = [(route, width) for route in ('backups', 'home') for width in (1280, 1000, 390, 360, 320, 195)]
        answers = self.browse(*[('labelsInside', {'route': r, 'width': w}) for r, w in wanted])
        for (route, width), seen in zip(wanted, answers):
            with self.subTest(route=route, width=width):
                self.assertEqual(seen['out'], [])
                self.assertFalse(seen['wide'])
                if route == 'backups':
                    latest, *others = seen['lines']
                    self.assertGreater(latest, 1)
                    if width > 300:  # below that, a phone at 200% zoom, every label wraps
                        self.assertEqual(others, [1, 1])


def lost_drive_snapshot():
    """The snapshot with the media drive gone, as broken_drive.rs gives it, with long names."""
    now = time.time()
    nest = {'on': 'nest', 'at': now - 9e5, 'from': 'Grandmother-in-the-mountains'}
    usb = {'on': 'usb', 'at': now - 9e5, 'here': False}
    photos = {'kind': 'photos', 'words': 'Photos', 'bytes': 6e11, 'measured_at': now - 9e5, 'copies': [usb, nest]}
    folder = '/mnt/nekoserver-drives/d3/media/a-very-long-folder-name-for-films-and-shows'
    films = {'kind': 'movies', 'words': 'Films and shows', 'made': True, 'folder': folder, 'copies': []}
    disk = {'model': 'WDC-WD40EFRX-68N32N0-LONG', 'serial': 'WD-WCC7K1234567-0123456789', 'size_bytes': 4e12}
    row = {'id': 'media_hdd', 'name': 'Media drive', 'state': 'missing', 'since': now - 3600, 'disks': [disk]}
    row |= {'kinds': [photos, films], 'apps': ['Immich'], 'app_copies': [usb], 'reports': True}
    row['safe'] = [{'words': 'Music', 'drive': 'Extra drive d3'}]
    found = snapshot()
    found['storage'][1]['status'] = 'missing'
    return {**found, 'lost_drives': [row]}


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class LostDriveInBrowserTests(unittest.TestCase):
    """The page about a broken or missing drive, without the PIN and the control service."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(lost_drive_snapshot()))
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'no-control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.folder.cleanup()

    browse = DashboardInBrowserTests.browse

    def test_the_page_is_read_at_phone_width_without_sideways_scrolling(self):
        (words,) = self.browse(('pageText', {'route': 'broken', 'id': 'broken-page'}))
        self.assertIn('First, check that it is really broken', words)
        self.assertIn('Put in a new drive', words)
        for route in ('broken', 'drives', 'attention'):
            for width in (390, 320, 195):
                with self.subTest(route=route, width=width):
                    ((scroll, window, overlap),) = self.browse(('pageWidth', {'route': route, 'width': width}))
                    self.assertLessEqual(scroll, window)
                    self.assertFalse(overlap, 'the title of the page is under its buttons')

    def test_the_alert_and_the_drives_card_lead_to_it(self):
        # The page's own alert: this snapshot has none of the server's.
        (alert,) = self.browse(('pageKeys', {'route': 'attention', 'id': 'attention-list'}))
        self.assertIn('open-mount:media_hdd', alert)
        (card,) = self.browse(('pageKeys', {'route': 'drives', 'id': 'drives-page'}))
        self.assertIn('broken:media_hdd', card)


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class MediaFoldersInBrowserTests(unittest.TestCase):
    """The Media folders page, signed in (a stand-in control service answers it)."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(snapshot()))
        cls.control = StandInControl(Path(cls.folder.name) / 'control.sock')
        cls.control.start()
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.control.server.close()
        cls.folder.cleanup()

    browse = DashboardInBrowserTests.browse

    def test_a_folder_is_picked_and_added_with_the_keyboard_alone(self):
        (answer,) = self.browse(('mediaKeyboard', {'width': 390}))
        self.assertEqual(answer['picked'], '/mnt/nas')
        self.assertEqual(
            answer['steps'],
            ['media-pick', 'Open /mnt/nas', 'media-use', 'media-path', 'media-downloads', 'Connect folder'],
        )
        sent = [r for r in self.control.asked if r.get('op') == 'app_media_change' and r.get('change') == 'add']
        self.assertEqual(
            {k: sent[-1][k] for k in ('kind', 'path', 'how', 'downloads')},
            {'kind': 'movies', 'path': '/mnt/nas/new films', 'how': 'in_place', 'downloads': True},
        )

    def test_a_new_folder_on_an_extra_drive_is_asked_for_by_the_drive_alone(self):
        # The Drives page's "Use for films, shows or music" opens the form
        # with the drive chosen; no path is typed or sent.
        (answer,) = self.browse(('mediaMake', {'width': 390}))
        self.assertEqual(answer['errors'], [])
        self.assertEqual(
            answer['shown'],
            {
                'how': True,
                'drive': 'd4',
                'path': True,
                'note': 'NekoServer makes /mnt/nekoserver-drives/d4/media/movies for the apps. '
                'Nothing else on the drive changes.',
                'button': 'Make the folder',
            },
        )
        sent = [r for r in self.control.asked if r.get('op') == 'app_media_change' and r.get('change') == 'make']
        # The drive is used one of three ways, each with an (i) that says what it means.
        ways = answer['ways']
        self.assertEqual(ways['labels'], ['Add as extra room', 'Continue on this drive', 'Replace the old drive'])
        self.assertEqual(ways['chosen'], 1)  # "Continue on this drive" until another is chosen
        self.assertTrue(ways['open'] and ways['closed'] and ways['inside'], ways)
        self.assertIn('until it is nearly full (less than 10 GB free)', ways['means'])
        self.assertTrue(ways['oldBox'], 'the one tick it had is the three choices now')
        # "Add as extra room" was chosen and sent: not "from now on", and marked as waiting.
        self.assertEqual(
            {
                k: sent[-1].get(k)
                for k in ('change', 'kind', 'drive', 'downloads', 'when_full', 'path', 'how', 'backup')
            },
            {
                'change': 'make',
                'kind': 'movies',
                'drive': 'd4',
                'downloads': False,
                'when_full': True,
                'path': None,
                'how': None,
                'backup': None,
            },
        )

    def test_the_page_fits_a_phone(self):
        for width in (390, 320):
            (scroll, window, overlap) = self.browse(('pageWidth', {'route': 'media', 'width': width}))[0]
            with self.subTest(width=width):
                self.assertLessEqual(scroll, window)
                self.assertFalse(overlap)


# Built-ins newer than what the page needs. All of it works from Chrome 98, Firefox 98 and
# Safari 15.4 (structuredClone, for a fan curve, and <dialog>, for the PIN); Ask Neko from
# Chrome 93 (Object.hasOwn). Taken out, the page must work the same.
NEWER_BUILTINS = [
    'Array.prototype.findLast',
    'Array.prototype.findLastIndex',
    'Array.prototype.toSorted',
    'Array.prototype.toReversed',
    'Array.prototype.toSpliced',
    'Array.prototype.with',
    'Array.fromAsync',
    'Object.groupBy',
    'Map.groupBy',
    'Promise.withResolvers',
    'String.prototype.isWellFormed',
    'String.prototype.toWellFormed',
    'Set.prototype.union',
    'Set.prototype.intersection',
    'Set.prototype.difference',
]


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class DrivesInBrowserTests(unittest.TestCase):
    """The Drives page, signed in (a stand-in control service answers it)."""

    snapshot = staticmethod(drives_snapshot)

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(cls.snapshot()))
        cls.control = StandInControl(Path(cls.folder.name) / 'control.sock')
        cls.control.start()
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.control.server.close()
        cls.folder.cleanup()

    browse = DashboardInBrowserTests.browse

    def test_a_move_beside_the_backups_is_ticked_first_in_both_looks_at_phone_width(self):
        # The tick before "Move Music to Media drive", the card's "same drive as its backup", and the tick
        # reaching the job through serve.rs.
        for look in ('neko', 'professional'):
            for width in (390, 320):
                with self.subTest(look=look, width=width):
                    self.control.asked.clear()
                    (answer,) = self.browse(('drivesBeside', {'width': width, 'look': look}))
                    self.assertEqual(answer['errors'], [])
                    self.assertEqual(answer['wide'], [], 'nothing wider than the phone')
                    photos, music = answer['cards']
                    self.assertEqual(photos['badge'], 'Media drive')
                    self.assertIn(
                        'Its backup is on this same drive. That backup protects you from a mistake, but not from '
                        'losing the drive. Only the weekly USB copy is on a different drive.',
                        photos['hints'],
                    )
                    self.assertEqual(music['badge'], 'Apps drive')
                    self.assertIn(
                        'Your music would then be backed up on the drive it is on.', answer['before']['words']
                    )
                    self.assertEqual(
                        answer['before']['tick'], 'I understand that the backup will be on the same drive.'
                    )
                    self.assertIs(answer['before']['off'], True, 'the move waits for the tick')
                    self.assertIs(answer['on'], True)
                    sent = [r for r in self.control.asked if r.get('op') == 'app_data_move']
                    self.assertEqual(len(sent), 1, self.control.asked)
                    self.assertEqual(
                        {k: sent[0].get(k) for k in ('kind', 'to', 'beside_ok')},
                        {'kind': 'music', 'to': 'media', 'beside_ok': True},
                    )


STUCK_JOB = {
    'working': False,
    'unfinished': True,
    'result': {
        'state': 'failed',
        'job': 'move',
        'kind': 'photos',
        'message': 'The job is finished when its drives are back. Extra drive d3 is not connected '
        '(nothing is mounted at /mnt/nekoserver-drives/d3).',
        'advice': 'It is finished at the next start, or now with "Try again" (once its drives are back), or '
        '"Finish without that drive" (only for a drive you have lost for good): what is done stays, and the rest is said.',
    },
    'stuck': {
        'job': 'move',
        'kind': 'photos',
        'committed': True,
        'needs': [
            {'place': 'media', 'words': 'Media drive', 'away': None},
            {'place': 'd3', 'words': 'Extra drive d3', 'away': 'missing'},
        ],
    },
}


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class DrivesButtonsInBrowserTests(DrivesInBrowserTests):
    """Every button of the Drives page pressed in a real browser."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status_file = Path(cls.folder.name) / 'status.json'
        status, look = drives_to_press()
        status_file.write_text(json.dumps(status))
        cls.control = StandInControl(Path(cls.folder.name) / 'control.sock')
        cls.control.look_disks = look
        cls.control.start()
        cls.server, cls.address = serve(status_file, Path(cls.folder.name) / 'control.sock')

    def test_a_move_beside_the_backups_is_ticked_first_in_both_looks_at_phone_width(self):
        """Not here: this page's music has no drive to move to."""

    def test_every_button_opens_its_dialog_and_sends_its_change(self):
        for look, width in (('professional', 1280), ('neko', 390)):
            with self.subTest(look=look, width=width):
                self.control.asked.clear()
                (answer,) = self.browse(('drivesButtons', {'width': width, 'look': look}))
                self.assertEqual(answer['errors'], [])
                for name in ('Use this drive', 'Erase and prepare', 'Use for films, shows or music',
                             'Stop using this drive', 'Switch Music back to Media drive', 'Delete old copy'):  # fmt: skip
                    self.assertIn(name, answer['buttons'])
                self.assertEqual(answer['use'], {'title': 'Use WDC WD5000?', 'typed': False, 'wide': False})
                self.assertEqual(
                    answer['erase'], {'title': 'Permanently erase Windows disk?', 'typed': True, 'wide': False}
                )
                self.assertIn('S-0002', answer['eraseFacts'])
                # The button waits for the server's own words; case and runs of spaces do not matter.
                self.assertEqual((answer['eraseOffWrong'], answer['eraseOffRight']), (True, False))
                self.assertEqual(answer['release']['title'], 'Stop using Extra drive d4?')
                self.assertEqual(answer['back']['title'], 'Switch Music back to Media drive?')
                self.assertEqual(
                    answer['remove'],
                    {
                        'title': 'Permanently delete the old copy of Music on Media drive?',
                        'typed': True,
                        'wide': False,
                    },
                )
                sent = {r['op']: r for r in self.control.asked if r.get('op', '').startswith(('app_drive', 'app_data'))}
                self.assertEqual(
                    sorted(sent), ['app_data_delete_old', 'app_data_move_back', 'app_drive_release', 'app_drive_use']
                )
                asked = [r for r in self.control.asked if r.get('op') == 'app_drive_use']
                self.assertEqual([r.get('how') for r in asked], ['take_over', 'erase'])
                self.assertEqual((asked[0].get('disk'), asked[1].get('disk')), ('ata-KEEP_0001', 'ata-ERASE_0002'))
                self.assertEqual((asked[1].get('pin'), sent['app_data_delete_old'].get('pin')), ('2468', '2468'))
                self.assertEqual(sent['app_drive_release'].get('drive'), 'd4')
                self.assertEqual(sent['app_data_move_back'].get('copy'), '70d5306d30f68726')
                # The delete names the old copy by the id that changes with what it holds.
                self.assertEqual(sent['app_data_delete_old'].get('copy'), '1a2b3c4d5e6f7081')
                # The Extra drive's own button lands on the form for that drive.
                self.assertEqual(answer['media']['route'], '#media')
                self.assertEqual((answer['media']['how'], answer['media']['drive']), (True, 'd4'))


def failed_drive_snapshot():
    """The snapshot of a mirror that lost a drive, with names longer than most."""
    drive = lambda model, serial: {'model': model, 'serial': serial, 'size_bytes': 4e12, 'by_id': 'ata-' + serial}  # fmt: skip
    mirror = {
        'id': 'md-md0', 'name': 'RAID1 array md0', 'holds': ['media_hdd'], 'holds_names': ['Media drive'],
        'status': 'degraded', 'layout': 'raid1', 'reason': 'Media drive lost a drive.',
        'failed': [{**drive('Samsung_SSD_870_EVO_4TB_WITH_A_LONG_NAME', 'S6PJNL0W123456789012345678901234'), 'answers': True}],
        'working': [{**drive('ST4000VN008-2DR166', 'ZDH0ABCDEFGHIJKLMNOPQRSTUVWXYZ012345'), 'failing': True}],
        'blink': {'number': 3, 'on': True, 'ask': True},
    }  # fmt: skip
    return {**drives_snapshot(), 'arrays': [mirror]}


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class FailedDriveInBrowserTests(DrivesInBrowserTests):
    """The Drives page of a mirror that lost a drive."""

    snapshot = staticmethod(failed_drive_snapshot)

    def test_a_move_beside_the_backups_is_ticked_first_in_both_looks_at_phone_width(self):
        """Not here: this page is about the mirror."""

    def test_the_failed_drive_and_its_light_fit_a_phone(self):
        for width in (390, 320):
            with self.subTest(width=width):
                ((scroll, window, _),) = self.browse(('pageWidth', {'route': 'drives', 'width': width}))
                self.assertLessEqual(scroll, window)
        (keys,) = self.browse(('pageKeys', {'route': 'drives', 'id': 'drives-page'}))
        self.assertIn('drive-blink-stop-off', keys)


class DrivesStuckInBrowserTests(DrivesInBrowserTests):
    """The Drives page with a job a journal waits with, its drive away."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.control.storage_job = STUCK_JOB

    def test_a_move_beside_the_backups_is_ticked_first_in_both_looks_at_phone_width(self):
        """Not here: every button but this job's waits while it is stuck."""

    def test_a_stuck_job_is_given_up_with_the_pin_in_both_looks_at_phone_width(self):
        for look in ('neko', 'professional'):
            for width in (390, 320):
                with self.subTest(look=look, width=width):
                    self.control.asked.clear()
                    (answer,) = self.browse(('drivesStuck', {'width': width, 'look': look}))
                    self.assertEqual(answer['errors'], [])
                    shown = answer['shown']
                    self.assertEqual(shown['title'], 'Stopped half way')
                    self.assertEqual(shown['needs'], ['Media drive: connected', 'Extra drive d3: not connected'])
                    self.assertEqual(shown['buttons'], [['Retry', True], ['Finish without that drive', False]])
                    self.assertEqual(shown['keys'], [['data-retry', True], ['data-give-up', False]])
                    self.assertFalse(shown['wide'], shown['out'])
                    self.assertEqual(answer['dialog'], {'typed': False, 'focused': 'drive-pin', 'wide': False})
                    sent = [r for r in self.control.asked if r.get('op') == 'app_data_give_up']
                    self.assertEqual(len(sent), 1, self.control.asked)
                    self.assertEqual(sent[0].get('pin'), '2468')

    def test_a_pin_dialog_whose_unlock_ran_out_asks_to_unlock_first(self):
        """The dialog's PIN is only the second check: with this device's unlock gone, the
        dialog gives way to Unlock changes instead of repeating E43."""
        (answer,) = self.browse(('drivesStuck', {'width': 390, 'look': 'neko', 'runOut': True}))
        self.assertEqual(answer['errors'], [])
        self.assertEqual(answer['after'], 'Enter your dashboard PIN')


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class OlderBrowserTests(unittest.TestCase):
    """The page in a browser that lacks the newest built-ins, signed in, with the assistant set up."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        assistant = {'set_up': True, 'model': 'qwen3:4b', 'memory': '6g', 'cpus': 2}
        status.write_text(json.dumps({**snapshot(), 'assistant': assistant}))
        cls.control = StandInControl(Path(cls.folder.name) / 'control.sock')
        cls.control.start()
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.control.server.close()
        cls.folder.cleanup()

    browse = DashboardInBrowserTests.browse
    maxDiff = None

    def test_ask_neko_sends_the_question_without_array_find_last(self):
        # Ask Neko does not need Array findLast (Chrome 97, Firefox 104): without it, in
        # Chrome 93-96 and Firefox 98-103, pressing Ask would empty the box and send nothing.
        (answer,) = self.browse(('askSent', {'missing': ['Array.prototype.findLast']}))
        self.assertEqual(answer['errors'], [])
        self.assertEqual(
            answer['sent'],
            [
                {'question': 'Is my server fine?'},
                {
                    'question': 'And how do I check?',
                    'before': {'question': 'Is my server fine?', 'answer': 'An answer.'},
                },
            ],
        )

    def test_no_page_needs_a_built_in_newer_than_the_page_does(self):
        routes = ['home', 'ask', 'apps', 'backups', 'hardware', 'sensors', 'cooling', 'processes', 'health']
        routes += ['updates', 'media', 'drives', 'cards', 'attention', 'help']
        (errors,) = self.browse(('pageErrors', {'routes': routes, 'missing': NEWER_BUILTINS}))
        self.assertEqual(errors, {route: [] for route in routes})


@unittest.skipUnless(BROWSER_WORKS, 'no browser here (Node, Playwright, Chromium or a built runtime missing)')
class PinInBrowserTests(unittest.TestCase):
    """When the page asks for the PIN, signed in (a stand-in control service answers)."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        status = Path(cls.folder.name) / 'status.json'
        status.write_text(json.dumps(snapshot()))
        cls.control = StandInControl(Path(cls.folder.name) / 'control.sock')
        cls.control.start()
        cls.server, cls.address = serve(status, Path(cls.folder.name) / 'control.sock')

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.control.server.close()
        cls.folder.cleanup()

    def setUp(self):
        self.control.run_out = False
        self.control.asked.clear()

    browse = DashboardInBrowserTests.browse

    def test_focus_stays_on_unlock_media_folders_when_the_page_refreshes(self):
        # The Media folders page offers to unlock only when the control service answers and
        # this device is not signed in; the focus stays on that button when the page redraws.
        self.control.signed_out = True
        try:
            (answer,) = self.browse(
                ('focusAfterRefresh', {'route': 'media', 'label': 'Unlock media folders', 'reload': 'control'})
            )
        finally:
            self.control.signed_out = False
        self.assertEqual(answer, {'before': 'Unlock media folders', 'after': 'Unlock media folders'})

    def test_updates_knows_this_device_is_signed_in(self):
        # Updates reads the control service, so a device signed in with its PIN is not asked
        # for it again by every button there.
        (answer,) = self.browse(('pinAsked', {'route': 'updates', 'clicks': [['button', 'Check for updates']]}))
        self.assertEqual(answer, {'dialog': '', 'toast': 'Looking for new versions…'})
        self.assertIn('app_update_check', [r.get('op') for r in self.control.asked])

    def test_an_unlock_that_ran_out_is_asked_for_in_the_words_of_an_app_change(self):
        # An app change refused because the unlock ran out asks for the PIN in the app
        # changes' words, not the fans and lights ones ("only needed on phones, tablets and
        # other computers"): app changes need it on the server too.
        self.control.run_out = True
        clicks = [['button', 'Actions for Sonarr'], ['menuitem', 'Restart app'], ['button', 'Restart Sonarr']]
        (answer,) = self.browse(('pinAsked', {'route': 'apps', 'clicks': clicks}))
        self.assertEqual(answer['dialog'], ['APP CONTROLS', 'Enter your dashboard PIN'])
