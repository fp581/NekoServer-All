"""The dashboard's Media folders page, as root does it (media_locations.py): a request
the control service wrote is read, the change is made by setup's own code
(existing_media.py, existing_page.py), and the answer is written for the page.

End to end on folders of its own: a stand-in PC with an app SSD, a media drive and a
NAS share, and stand-ins on PATH for findmnt, mount, umount, systemctl and docker (they
keep what is mounted in a small state file and a mount table of their own). The apps'
APIs (Jellyfin, Navidrome, Sonarr/Radarr/Lidarr, Seerr) are stand-in steps that note
what they were asked. No root, no real mounts, no Docker, no network."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import fcntl
import functools
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import existing_media  # noqa: E402
import existing_page  # noqa: E402
import media_locations  # noqa: E402
import migrate  # noqa: E402
import source_import  # noqa: E402

# The real look, before the stand-in every test uses replaces it.
UNFINISHED_JOB = migrate.unfinished_job

# One stand-in for findmnt, mount, umount, systemctl and docker: what it is called as
# decides what it does. State: {"mounts": {folder: [source, type, uuid?]}, "bound": {point:
# source}, "busy": [points an app holds open]}; every call is noted in calls.log.
STAND_IN = r'''#!/usr/bin/env python3
import json, os, re, sys
state_path = os.environ['NEKO_STAND_IN']
state = json.load(open(state_path))
me, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(os.path.join(os.path.dirname(state_path), 'calls.log'), 'a') as log:
    log.write(' '.join([me, *args]) + '\n')
def save():
    json.dump(state, open(state_path, 'w'))
    with open(state['table'], 'w') as table:
        for n, (point, source) in enumerate(sorted(state['bound'].items())):
            table.write('%d 1 0:%d / %s rw - none %s rw\n' % (100 + n, n, point.replace(' ', '\\040'), source))
def unescaped(field):
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), field)
if me == 'findmnt':
    columns, by, path = args[2], args[3], args[4]
    mounts = state['mounts']
    if by == '--target':
        held = [m for m in mounts if path == m or path.startswith(m.rstrip('/') + '/')]
        if not held:
            sys.exit(1)
        point = max(held, key=len)
    elif path in mounts:
        point = path
    else:
        sys.exit(1)
    # A mount's UUID is its third field, when the test gives one (neko_common.drive_away).
    said = {'TARGET': point, 'SOURCE': mounts[point][0], 'FSTYPE': mounts[point][1], 'UUID': (mounts[point] + [''])[2]}
    print(' '.join(said[c] for c in columns.split(',')))
elif me == 'mount':
    point = args[-1]
    if args[0] == '-o':
        state.setdefault('remounts', []).append([point, args[1]])
    else:
        for line in open(state['fstab']):
            fields = line.split()
            if len(fields) > 3 and not line.startswith('#') and unescaped(fields[1]) == point:
                state['bound'][point] = unescaped(fields[0])
                break
        else:
            sys.exit('mount: %s: not in fstab' % point)
    save()
elif me == 'umount':
    if args[-1] in state['busy']:
        sys.exit('umount: %s: target is busy.' % args[-1])
    state['bound'].pop(args[-1], None)
    save()
elif me == 'systemctl':
    pass
elif me == 'docker':
    pass
'''


# A problem media-connect.py writes for root_folders, in words that are not looked for.
REWORDED_PROBLEM = 'Radarr: no answer, so its folder was not set'


class PC:
    """A stand-in PC: the app SSD, the media drive, and a NAS share (mounted, in
    /etc/fstab) with films, shows and music on it; NekoServer's settings in both places
    setup keeps them (the copy on the SSD, and the folder setup was run from)."""

    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory(prefix='neko-media-locations-')
        case.addCleanup(tmp.cleanup)
        self.case = case
        self.top = top = Path(os.path.realpath(tmp.name))
        self.ssd, self.media, self.nas = top / 'ssd', top / 'media', top / 'nas'
        self.films, self.shows = self.nas / 'films', self.nas / 'shows'
        for folder in (
            self.films / 'Alien (1979)',
            self.shows / 'Bluey' / 'Season 1',
            self.nas / 'music' / 'Abba',
            self.ssd / 'installer',
            self.media / 'library' / 'movies',
            self.media / 'library' / 'tv',
            self.ssd / 'library' / 'music',
        ):
            folder.mkdir(parents=True)
        (self.films / 'Alien (1979)' / 'Alien.mkv').write_bytes(b'film' * 100)
        (self.shows / 'Bluey' / 'Season 1' / 'Bluey S01E01.mkv').write_bytes(b'show' * 50)
        for app in ('jellyfin', 'radarr', 'navidrome'):
            compose = self.ssd / 'compose' / app / 'compose.yaml'
            compose.parent.mkdir(parents=True)
            compose.write_text(f'services:\n  {app}:\n    volumes:\n      - /x/library/existing:/data/existing\n')
        self.fstab = top / 'fstab'
        self.fstab.write_text(f'UUID=1 / ext4 defaults 0 1\nnas:/tank {self.nas} nfs4 hard,nofail 0 0\n')
        self.table = top / 'mountinfo'
        self.table.write_text('')
        self.state_file = top / 'stand-in.json'
        self.state = {
            'mounts': {
                '/': ['/dev/sda1', 'ext4'],
                str(self.nas): ['nas:/tank', 'nfs4'],
                str(self.media): ['/dev/sdb1', 'ext4'],
                str(self.ssd): ['/dev/sdc1', 'ext4'],
            },
            'bound': {},
            'busy': [],
            'fstab': str(self.fstab),
            'table': str(self.table),
        }
        self.save_state()
        bin_dir = top / 'bin'
        bin_dir.mkdir()
        script = bin_dir / 'stand-in'
        script.write_text(STAND_IN)
        script.chmod(0o755)
        for name in ('findmnt', 'mount', 'umount', 'systemctl', 'docker'):
            (bin_dir / name).symlink_to(script)
        uid, gid = os.getuid() or 1000, os.getgid() or 1000
        self.config = {
            'data_mount': str(self.ssd),
            'media_mount': str(self.media),
            'media': {
                'uid': uid,
                'gid': gid,
                'services': ['jellyfin', 'navidrome', 'radarr', 'sonarr', 'lidarr', 'seerr', 'qbittorrent'],
            },
            'storage': {
                'data_ssd': {'uuid': 'ssd-uuid', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'hdd-uuid', 'fstype': 'ext4'},
            },
        }
        self.kept = self.ssd / 'installer' / 'releases' / 'v1' / 'config.json'
        self.own = top / 'project' / 'my-config.json'
        for path in (self.kept, self.own):
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(self.config))
        self.control = top / 'control' / 'media-folders'
        self.control.mkdir(parents=True, mode=0o700)
        self.locks = top / 'locks'
        self.locks.mkdir()
        # What the apps' account could not do, by folder: {'read': .., 'write': ..}.
        self.refusals = {}
        self.told = []  # the apps' steps, as they were asked
        self.jobs = []  # the music folders the jobs' settings were brought up to date with
        original = existing_media.check
        patches = [
            mock.patch.dict(
                os.environ, {'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'NEKO_STAND_IN': str(self.state_file)}
            ),
            mock.patch.object(existing_media, 'FSTAB', self.fstab),
            mock.patch.object(source_import, 'MOUNT_TABLE', self.table),
            mock.patch.object(existing_media, 'same_folder', self.same_folder),
            mock.patch.object(existing_media, 'check', functools.partial(self.checked, original)),
            mock.patch.object(media_locations, 'verify_storage', return_value=None),
            mock.patch.object(media_locations, 'SETUP_LOCK', self.locks / 'setup.lock'),
            mock.patch.object(media_locations, 'OPERATION_LOCK', self.locks / 'operation.lock'),
            # This PC's own unfinished jobs never answer for the stand-in's.
            mock.patch.object(migrate, 'unfinished_job', return_value=None),
        ]
        for patch in patches:
            patch.start()
            case.addCleanup(patch.stop)

    def save_state(self):
        self.state_file.write_text(json.dumps(self.state))

    def load_state(self):
        self.state = json.loads(self.state_file.read_text())
        return self.state

    def same_folder(self, point, path):
        return self.load_state()['bound'].get(str(point)) == str(path)

    def checked(self, original, config, category, folder, new_files=False, **how):
        """existing_media.check, with the apps' account answering from `refusals`."""

        def as_user(uid, gid, path, write=False):
            return self.refusals.get(str(path), {}).get('write' if write else 'read', '')

        return original(config, category, folder, new_files, as_user=as_user, **how)

    def steps(self):
        """setup's own steps for the folders, the apps' API steps as stand-ins."""

        def noted(name):
            return lambda config, *rest: self.told.append((name, existing_media.new_files_folder(config, 'movies')))

        return {
            **media_locations.STEPS,
            'jellyfin': noted('jellyfin'),
            'navidrome': noted('navidrome'),
            'root_folders': noted('root folders'),
            'seerr': noted('seerr'),
            'jobs': lambda config, out: self.jobs.append(existing_media.backed_up(config)),
        }

    def ask(self, **request):
        """The control service's request (root's file, 0600), and one run of the unit."""
        path = self.control / 'request.json'
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump({'id': '0123456789abcdef', **request}, stream)
        code = media_locations.run(self.kept, path, self.own, steps=self.steps(), lock=self.no_backup)
        self.case.assertEqual(code, 0)
        return json.loads((self.control / 'result.json').read_text())

    @contextlib.contextmanager
    def no_backup(self, config):
        yield

    def settings(self, which=None):
        return json.loads((which or self.kept).read_text())

    def calls(self):
        log = self.top / 'calls.log'
        return log.read_text().splitlines() if log.exists() else []

    def point(self, kind='movies', slot=None):
        return str(self.media / 'library' / 'existing' / (slot or kind))


def tree(folder):
    """Every name under a folder with its size, date and permissions."""
    return {
        str(p): (p.stat().st_size, p.stat().st_mtime_ns, stat.S_IMODE(p.stat().st_mode))
        for p in [Path(folder), *sorted(Path(folder).rglob('*'))]
    }


class CopyProgressTests(unittest.TestCase):
    """The page's "Copy into the library" shows how far the copy has got."""

    def test_the_import_says_files_and_bytes_done_after_each_file(self):
        with tempfile.TemporaryDirectory() as top:
            source, media = Path(top) / 'old-tv', Path(top) / 'hdd'
            (source / 'Show A').mkdir(parents=True)
            (source / 'Show A' / 'e1.mkv').write_bytes(b'x' * 300)
            (source / 'Show A' / 'e2.mkv').write_bytes(b'y' * 700)
            media.mkdir()
            told = []
            entry = {'type': 'local', 'path': str(source), 'category': 'tv'}
            result = source_import.copy_source(entry, media, apply=True, progress=lambda *now: told.append(now))
        self.assertEqual(result['copied'], 2)
        self.assertEqual(told[0], (0, 0, 2, 1000))
        self.assertEqual(told[-1], (2, 1000, 2, 1000))
        self.assertEqual(len(told), 3)

    def test_progress_is_written_beside_the_result_at_most_once_a_second(self):
        with tempfile.TemporaryDirectory() as folder:
            now, said = [100.0], []
            progress = media_locations.CopyProgress(folder, '0123456789abcdef', said.append, clock=lambda: now[0])
            told = progress('tv', '/mnt/nas/shows')
            self.assertEqual(said, [media_locations.COPYING.format(source='/mnt/nas/shows')])
            self.assertIn('Backups, updates and the monthly check wait for the copy', said[0])
            path = Path(folder) / 'progress.json'
            told(0, 0, 10, 1000)
            written = json.loads(path.read_text())
            self.assertEqual(
                written,
                {
                    'format': 'neko-media-folders-v1',
                    'id': '0123456789abcdef',
                    'kind': 'tv',
                    'source': '/mnt/nas/shows',
                    'files_done': 0,
                    'files_total': 10,
                    'bytes_done': 0,
                    'bytes_total': 1000,
                },
            )
            told(1, 100, 10, 1000)  # within the second: not written
            self.assertEqual(json.loads(path.read_text())['files_done'], 0)
            now[0] += 1.5
            told(2, 200, 10, 1000)
            self.assertEqual(json.loads(path.read_text())['files_done'], 2)
            told(10, 1000, 10, 1000)  # the end is always written
            self.assertEqual(json.loads(path.read_text())['files_done'], 10)
            progress.done()
            self.assertFalse(path.exists())


class GuideTests(unittest.TestCase):
    def test_the_guides_say_the_limit_shared_json_sets(self):
        cap = existing_media.FOLDERS_PER_KIND
        for guide, said in (
            ('DASHBOARD.md', f'Each kind can have up to {cap} folders of yours connected'),
            ('STORAGE.md', f'Each kind (films, shows, music) can have up to {cap} such folders'),
            ('GUIDED-SETUP.md', f'up to {cap}; in the window, **Done adding folders**'),
        ):
            self.assertIn(said, (ROOT / guide).read_text(encoding='utf-8'), guide)
        self.assertNotIn('one folder used where it is, and one more', (ROOT / 'DASHBOARD.md').read_text())


class RequestPathTests(unittest.TestCase):
    def test_only_a_json_request_is_read_and_its_folder_is_where_it_really_is(self):
        """The request's path comes from the command line, and the lock and the result are
        written beside it."""
        with self.assertRaises(SystemExit) as caught:
            media_locations.run('/nowhere/my-config.json', '/etc/passwd')
        self.assertIn('must be a .json file', str(caught.exception))


class MediaFoldersTests(unittest.TestCase):
    def setUp(self):
        self.pc = PC(self)

    def add(self, folder=None, kind='movies', downloads=True, how='in_place'):
        return self.pc.ask(change='add', kind=kind, path=str(folder or self.pc.films), how=how, downloads=downloads)

    def kind(self, answer, kind='movies'):
        return next(k for k in answer['kinds'] if k['kind'] == kind)

    def test_a_folder_added_on_the_page_is_connected_as_setup_connects_it(self):
        before = tree(self.pc.nas)
        answer = self.add()
        self.assertEqual(answer['state'], 'done', answer)
        self.assertEqual(answer['id'], '0123456789abcdef')
        self.assertIn(f'Your films in {self.pc.films} are connected', answer['message'])
        self.assertIn('New films are saved there from now on', answer['message'])
        # Saved as setup saves the choice, in both copies of the settings.
        for which in (self.pc.kept, self.pc.own):
            saved = self.pc.settings(which)
            extra = saved['placement']['movies']['extra']
            self.assertEqual(
                [(e['path'], e['use'], e['new_files'], e['share']) for e in extra],
                [(str(self.pc.films), 'in_place', True, 'nas:/tank')],
            )
            self.assertIn('movies', saved[existing_page.ANSWERED])  # setup won't ask about films again
        # Bound into the library read-write (new files go there), now and at every start.
        fstab = self.pc.fstab.read_text()
        self.assertIn(existing_media.BEGIN, fstab)
        self.assertIn(f'{self.pc.films} {self.pc.point()} none bind,rw,nofail', fstab)
        self.assertEqual(self.pc.load_state()['bound'], {self.pc.point(): str(self.pc.films)})
        # The apps that see the folders were restarted, and told about the folder.
        calls = self.pc.calls()
        self.assertIn('systemctl daemon-reload', calls)
        restarted = sorted(c.split(' -p ')[1].split()[0] for c in calls if c.startswith('docker compose'))
        self.assertEqual(restarted, ['neko-jellyfin', 'neko-navidrome', 'neko-radarr'])
        self.assertEqual(
            self.pc.told, [(app, '/data/existing/movies') for app in ('jellyfin', 'root folders', 'seerr')]
        )
        # The page shows it ready, and the place for new films.
        films = self.kind(answer)
        self.assertEqual(films['target'], 'movies')
        self.assertEqual(
            films['folders'],
            [
                {
                    'slot': 'movies',
                    'use': 'in_place',
                    'path': str(self.pc.films),
                    'new_files': True,
                    'ready': True,
                    'reason': None,
                    'backup': None,
                    'backup_said': None,
                    'made': None,
                    'when_full': False,
                }
            ],
        )
        self.assertEqual(films['library'], str(self.pc.media / 'library' / 'movies'))
        self.assertEqual((films['room'], films['full']), (existing_media.FOLDERS_PER_KIND - 1, None))
        self.assertEqual(tree(self.pc.nas), before, 'nothing of the person was changed')
        self.assertFalse((self.pc.control / 'request.json').exists(), 'the request was taken')

    def test_a_folder_that_cannot_be_used_is_refused_in_its_own_words_and_nothing_changes(self):
        self.pc.refusals[str(self.pc.films)] = {'read': 'read Permission denied'}
        answer = self.add()
        self.assertEqual(answer['state'], 'refused')
        self.assertIn("The apps' account", answer['message'])
        self.assertIn('cannot read', answer['message'])
        self.assertIn('On the NAS, give this server', answer['message'])
        self.assertNotIn('placement', self.pc.settings())
        self.assertNotIn(existing_media.BEGIN, self.pc.fstab.read_text())
        self.assertEqual(self.pc.calls(), [c for c in self.pc.calls() if c.startswith('findmnt')])
        # The page still shows the kinds as they are.
        self.assertEqual(self.kind(answer)['folders'], [])
        # A folder that is not there at all, and a request field that is not plain.
        missing = self.add(self.pc.top / 'nowhere')
        self.assertIn('is not a folder on this server', missing['message'])
        odd = self.pc.ask(change='add', kind='movies', path='/mnt/../etc', how='in_place', downloads=False)
        self.assertEqual(odd['state'], 'refused')
        self.assertIn('full path', odd['message'])

    def test_settings_that_could_not_be_saved_in_one_copy_are_changed_in_neither(self):
        """When the copy of the settings on the SSD cannot be saved, neither copy changes:
        otherwise the page says "nothing was changed" and the next setup run makes the
        change anyway from the copy that has it."""
        import installer

        saved = installer.atomic_json
        before = {which: which.read_bytes() for which in (self.pc.kept, self.pc.own)}

        def ssd_full(path, payload):
            if Path(path) == self.pc.kept:
                raise OSError(28, 'No space left on device')
            saved(path, payload)

        with mock.patch.object(installer, 'atomic_json', ssd_full):
            answer = self.add()
        self.assertEqual(answer['state'], 'refused', answer)
        self.assertIn('nothing was changed', answer['message'])
        for which, content in before.items():
            self.assertEqual(which.read_bytes(), content, which)

    def test_a_folder_inside_or_around_a_connected_one_is_refused(self):
        # A folder inside one already connected (or around it) is refused: bound on its
        # own too, every film in it would show twice.
        self.add(downloads=False)
        before = self.pc.settings()
        words = {'other': str(self.pc.films), 'other_words': 'films'}
        for path, kind, said in (
            (self.pc.nas, 'movies', media_locations.HAS_INSIDE),
            (self.pc.films / 'Alien (1979)', 'movies', media_locations.INSIDE),
            (self.pc.films / 'Alien (1979)', 'tv', media_locations.INSIDE),
            (self.pc.films, 'tv', media_locations.OTHER_KIND),
        ):
            answer = self.add(path, kind=kind, downloads=False)
            wanted = said.format(path=path, words=media_locations.WORDS[kind], **words)
            self.assertEqual((answer['state'], answer['message']), ('refused', wanted), path)
            self.assertEqual(self.pc.settings(), before, path)
        # A folder beside it is fine.
        self.assertEqual(self.add(self.pc.shows, kind='tv', downloads=False)['state'], 'done')

    def test_a_share_that_does_not_answer_is_refused_without_waiting_for_it(self):
        # A share that stopped answering holds every look at its folders, so the run would
        # wait in the kernel for good, holding the lock the nightly backups take. Each look
        # is asked of a child with a time limit.
        self.add(downloads=False)
        looked = []

        def no_answer(argv, seconds):
            looked.append((argv, seconds))
            return None  # the child did not end in time

        on_nas = functools.partial(lambda nas, path: str(path).startswith(str(nas)), self.pc.nas)
        with (
            mock.patch.object(media_locations, 'on_a_share', on_nas),
            mock.patch.object(media_locations, 'answered_within', no_answer),
        ):
            before = self.pc.settings()
            for asked in (
                {'change': 'add', 'kind': 'tv', 'path': str(self.pc.shows), 'how': 'in_place', 'downloads': False},
                {'change': 'add', 'kind': 'tv', 'path': str(self.pc.shows), 'how': 'copy', 'downloads': False},
                {'change': 'target', 'kind': 'movies', 'target': 'movies'},
            ):
                with self.subTest(asked=asked):
                    answer = self.pc.ask(**asked)
                    self.assertEqual((answer['state'], answer['message']), ('refused', media_locations.AWAY))
                    self.assertEqual(self.pc.settings(), before)
        self.assertEqual(looked[-1], (['test', '-d', f'{self.pc.films}/.'], media_locations.LOOK_SECONDS))
        self.assertEqual(len(looked), 3)

    def big_drive(self, *names):
        """Folders of films on another drive of this PC (mounted, in /etc/fstab)."""
        big = self.pc.top / 'big'
        if str(big) not in self.pc.load_state()['mounts']:
            self.pc.state['mounts'][str(big)] = ['/dev/sdd1', 'ext4']
            self.pc.save_state()
            with open(self.pc.fstab, 'a') as fstab:
                fstab.write(f'UUID=4 {big} ext4 defaults,nofail 0 2\n')
        for name in names:
            (big / name).mkdir(parents=True)
        return [big / name for name in names]

    def settings_of_0_51_3(self):
        """The films used in place (read-only) and a folder only for new films, saved in
        the older form without a "slot", and connected. Returns that folder."""
        (new,) = self.big_drive('new-films')
        self.add(downloads=False)
        old = {'mount': str(self.pc.top / 'big'), 'share': '/dev/sdd1', 'fstype': 'ext4'}
        for which in (self.pc.kept, self.pc.own):
            saved = self.pc.settings(which)
            films = saved['placement']['movies']['extra']
            films[0].pop('slot')
            films.append({'path': str(new), 'holds': 'movies', 'use': 'new_files', 'new_files': True, **old})
            which.write_text(json.dumps(saved))
        return new

    def test_settings_saved_by_0_51_3_are_shown_and_kept_as_they_were(self):
        # Settings in the older form, with no "slot": both folders keep the place they
        # have, and a third folder changes neither.
        new = self.settings_of_0_51_3()
        before = self.pc.settings()
        look = self.pc.ask(change='look')
        self.assertEqual(
            [(f['slot'], f['use'], f['new_files']) for f in self.kind(look)['folders']],
            [('movies', 'in_place', False), ('movies-new', 'new_files', True)],
        )
        self.assertEqual(self.kind(look)['target'], 'movies-new')
        self.assertEqual(self.pc.settings(), before, 'a look changes nothing')
        (third,) = self.big_drive('more-films')
        added = self.add(third, downloads=False)
        self.assertEqual(added['state'], 'done', added)
        extra = self.pc.settings()['placement']['movies']['extra']
        self.assertEqual(extra[:2], before['placement']['movies']['extra'], 'the two of 0.51.3 are as they were')
        self.assertEqual(extra[2]['slot'], 'movies-2')
        self.assertEqual(self.pc.load_state()['bound'][self.pc.point(slot='movies-2')], str(third))
        fstab = self.pc.fstab.read_text()
        self.assertIn(f'{self.pc.films} {self.pc.point()} none bind,ro,nofail', fstab)
        self.assertIn(f'{new} {self.pc.point(slot="movies-new")} none bind,rw,nofail', fstab)

    def test_a_folder_only_for_new_downloads_stays_connected_when_they_go_elsewhere(self):
        # The folder for new downloads stays connected, used where it is and read-only:
        # disconnecting it would take the films the apps saved there out of the library.
        new = self.settings_of_0_51_3()
        self.pc.load_state()['bound'][self.pc.point(slot='movies-new')] = str(new)  # connected by an older version
        self.pc.save_state()
        to_library = self.pc.ask(change='target', kind='movies', target='library')
        self.assertEqual(to_library['state'], 'done', to_library)
        films = self.kind(to_library)
        self.assertEqual(
            [(f['slot'], f['use'], f['new_files']) for f in films['folders']],
            [('movies', 'in_place', False), ('movies-new', 'in_place', False)],
        )
        self.assertEqual(films['target'], 'library')
        stays = existing_media.STAYS.format(path=new, what='films')
        self.assertIn(stays, to_library['notes'])
        self.assertIn(f'{new} {self.pc.point(slot="movies-new")} none bind,ro,nofail', self.pc.fstab.read_text())
        self.assertEqual(self.pc.load_state()['bound'][self.pc.point(slot='movies-new')], str(new))
        self.assertNotIn(f'umount {self.pc.point(slot="movies-new")}', self.pc.calls())
        self.assertIn([self.pc.point(slot='movies-new'), 'remount,bind,ro'], self.pc.load_state()['remounts'])
        # It is an ordinary folder now: new downloads can be sent back to it, or taken away.
        back = self.pc.ask(change='target', kind='movies', target='movies-new')
        self.assertEqual(back['state'], 'done', back)
        self.assertEqual(self.kind(back)['target'], 'movies-new')

    def test_a_folder_only_for_new_downloads_stays_when_another_folder_takes_them(self):
        new = self.settings_of_0_51_3()
        moved = self.pc.ask(change='target', kind='movies', target='movies')
        self.assertEqual(moved['state'], 'done', moved)
        self.assertEqual(
            [(f['slot'], f['use'], f['new_files']) for f in self.kind(moved)['folders']],
            [('movies', 'in_place', True), ('movies-new', 'in_place', False)],
        )
        self.assertIn(existing_media.STAYS.format(path=new, what='films'), moved['notes'])
        # A folder added with new downloads does the same.
        (more,) = self.big_drive('more-films')
        self.pc.ask(change='target', kind='movies', target='library')
        added = self.add(more, downloads=True)
        self.assertEqual([f['new_files'] for f in self.kind(added)['folders']], [False, False, True])

    def test_music_on_a_nas_is_asked_about_the_backup_as_setup_asks_and_saved_the_same(self):
        # Music added on the page is offered the nightly backup, as setup offers it.
        music = self.pc.nas / 'music'
        look = self.pc.ask(change='look')
        self.assertEqual(self.kind(look, 'music')['backup_question'], existing_page.backup_question())
        self.assertIsNone(self.kind(look)['backup_question'])
        no = self.pc.ask(change='add', kind='music', path=str(music), how='in_place', downloads=False, backup=False)
        self.assertEqual(no['state'], 'done', no)
        (entry,) = self.pc.settings()['placement']['music']['extra']
        self.assertIs(entry['backup'], False)
        self.assertIn('NekoServer does not back up your music in this folder.', no['notes'])
        self.assertEqual(self.kind(no, 'music')['folders'][0]['backup_said'], 'not backed up by NekoServer.')
        self.assertEqual(self.pc.jobs[-1], [])
        self.pc.ask(change='remove', kind='music', slot='music')
        # Yes (as Enter in setup): saved as setup saves it, and the music backup's own
        # settings are brought up to date to copy it from the next night.
        yes = self.pc.ask(change='add', kind='music', path=str(music), how='in_place', downloads=False, backup=True)
        (entry,) = self.pc.settings()['placement']['music']['extra']
        self.assertIs(entry['backup'], True)
        self.assertIn('Your music in this folder is copied each night with the music backup.', yes['notes'])
        self.assertEqual([f['slot'] for f in self.pc.jobs[-1]], ['music'])
        # A music folder on a drive of this PC is not a NAS's: not asked, not backed up.
        (local,) = self.big_drive('music')
        self.pc.ask(change='add', kind='music', path=str(local), how='in_place', downloads=False, backup=True)
        self.assertNotIn('backup', self.pc.settings()['placement']['music']['extra'][1])
        # A changed "where new downloads go" keeps the answer.
        self.pc.ask(change='target', kind='music', target='music')
        self.assertIs(self.pc.settings()['placement']['music']['extra'][0]['backup'], True)

    def test_the_jobs_settings_are_brought_up_to_date_only_where_installed(self):
        import native_runtime
        from modules import app_backup, host_backup, server_os

        top = self.pc.top / 'etc'
        storage, drives, hdd = top / 'storage.json', top / 'drives.json', top / 'hdd.json'
        top.mkdir()
        storage.write_text('{}')
        config = self.pc.config
        out = {'log': []}
        with (
            mock.patch.object(native_runtime, 'BACKUP_GUARD', storage),
            mock.patch.object(server_os, 'DRIVE_SETTINGS', drives),
            mock.patch.object(server_os, 'HDD_GUARD', hdd),
            mock.patch.object(app_backup, 'refresh') as apps,
            mock.patch.object(host_backup, 'refresh') as host,
            mock.patch.object(media_locations, 'music_schedule') as music,
            mock.patch('modules.dashboard.refresh') as page,
            mock.patch.object(server_os, 'refresh_drive_unit') as waited,
        ):
            media_locations.jobs(config, out)
        self.assertEqual(json.loads(storage.read_text()), native_runtime.storage_config(config))
        self.assertFalse(drives.exists() or hdd.exists(), 'a job that is not installed gets no settings')
        apps.assert_called_once()
        host.assert_called_once()
        music.assert_called_once()  # the nightly music copy follows the settings too
        page.assert_called_once()  # the dashboard's own copy too (a drive it now watches)
        waited.assert_called_once()  # and the drives drive-return waits for
        self.assertIn('Backups: brought up to date.', out['log'])

    def test_the_hourly_media_check_gets_the_new_folders_at_once(self):
        """The hourly check of the apps gets the new settings at once; with its own old copy
        it would report a download folder changed on the page (Seerr's, say) as wrong."""
        import native_runtime
        from modules import app_backup, host_backup, server_os

        config = self.pc.config
        monitor = Path(config['data_mount']) / 'scripts' / 'config.json'
        monitor.parent.mkdir(parents=True, exist_ok=True)
        monitor.write_text('{"placement": "as it was before the change"}')  # the check is installed
        out = {'log': []}
        missing = self.pc.top / 'not-installed.json'
        with (
            mock.patch.object(native_runtime, 'BACKUP_GUARD', missing),
            mock.patch.object(server_os, 'DRIVE_SETTINGS', missing),
            mock.patch.object(server_os, 'HDD_GUARD', missing),
            mock.patch.object(app_backup, 'refresh'),
            mock.patch.object(host_backup, 'refresh'),
            mock.patch.object(media_locations, 'music_schedule'),
            mock.patch('modules.dashboard.refresh'),
            mock.patch.object(server_os, 'refresh_drive_unit'),
        ):
            media_locations.jobs(config, out)
        self.assertEqual(json.loads(monitor.read_text()), config)
        self.assertIn('App health checks: brought up to date.', out['log'])

    def test_a_drive_holding_only_a_made_folder_is_one_the_jobs_and_the_dashboard_watch(self):
        """An Extra drive with only a films folder on it is watched: pulled and plugged in
        again, it is mounted again and its apps restarted. The runtime watches the drives
        named in "placement" (common.rs drives_watched), so the folder must be named there."""
        import native_runtime
        import neko_common
        from modules import dashboard

        made = {'path': '/mnt/nekoserver-drives/d4/media/movies', 'holds': 'movies', 'use': 'in_place', 'made': 'd4'}
        own = {'path': '/mnt/tank/films', 'holds': 'movies', 'use': 'in_place'}
        config = {
            **self.pc.config,
            'storage': {**self.pc.config.get('storage', {}), 'd4': {'uuid': 'u4', 'fstype': 'ext4', 'added': True}},
            'placement': {'movies': {'install': 'ssd', 'extra': [own, made, {**made, 'made': 'd9'}]}},
        }
        wanted = {'movies': {'extra': [{'path': made['path'], 'made': 'd4'}]}}  # the made one, on a drive there is
        self.assertEqual(neko_common.made_folders(config), wanted)
        self.assertEqual(neko_common.made_folders(self.pc.config), {})
        with (
            mock.patch.object(native_runtime, 'saved_paths', return_value={}),
            mock.patch.object(existing_media, 'backed_up', return_value=[]),
            mock.patch.object(native_runtime, 'shared_folders', return_value=[]),
        ):
            self.assertEqual(native_runtime.storage_config(config)['placement'], wanted)
            self.assertNotIn('placement', native_runtime.storage_config(self.pc.config))
        source = (ROOT / 'modules/dashboard.py').read_text()
        self.assertIn("clean['placement'] = made", source)
        self.assertTrue(callable(dashboard.refresh))
        # drive-return is started when that drive appears: its unit is written again, once.
        from modules import server_os

        unit = self.pc.top / 'nekoserver-drive-return.service'
        escaped = lambda argv, **how: mock.Mock(stdout='dev-' + argv[-1].rsplit('/', 1)[1] + '.device\n')
        before = {**config, 'placement': {}}
        before['storage'] = {**config['storage'], 'data_ssd': {'uuid': 'u1'}, 'media_hdd': {'uuid': 'u2'}}
        after = {**before, 'placement': config['placement']}
        unit.write_text(server_os.drive_unit('/opt/x/nekoserver-runtime', server_os.drive_devices(before, escaped)))
        ran, said = [], []

        def run(argv, **how):
            ran.append(argv[:3])
            return escaped(argv, **how) if argv[0] == 'systemd-escape' else mock.Mock(stdout='')

        self.assertTrue(server_os.refresh_drive_unit(after, said.append, run, unit))
        self.assertIn('WantedBy=dev-u1.device dev-u2.device dev-u4.device\n', unit.read_text())
        self.assertIn('ExecStart=/opt/x/nekoserver-runtime drive-return ', unit.read_text())
        self.assertIn(['systemctl', 'reenable', server_os.DRIVE_UNIT], ran)
        ran.clear()
        self.assertFalse(server_os.refresh_drive_unit(after, said.append, run, unit))  # as it is already
        self.assertNotIn(['systemctl', 'daemon-reload'], ran)
        unit.write_text('[Unit]\nDescription=Someone else\'s\n')
        self.assertFalse(server_os.refresh_drive_unit(after, said.append, run, unit))  # not NekoServer's: left alone
        # What the runtime reads there: the row's "extra" entries and their "made".
        rust = (ROOT / 'runtime/src/common.rs').read_text()
        self.assertIn('cfg["placement"]', rust)
        self.assertIn('entry["made"]', rust)

    def test_the_apps_restarted_are_waited_for_before_they_are_told(self):
        """Each app is waited for after its restart before it is asked anything: Jellyfin
        asked while still starting refuses, and the change would end "Partly done"."""
        waited = []
        wait = lambda apps, seconds: waited.append((apps, seconds))
        media_locations.answering_again({'restarted': ['jellyfin', 'navidrome']}, ['jellyfin'], wait)
        self.assertEqual(waited, [(['jellyfin'], media_locations.ANSWER_WAIT)])
        # An app that was not restarted answers already: nothing is waited for.
        for out in ({'restarted': ['navidrome']}, {'restarted': []}, {}):
            media_locations.answering_again(out, ['jellyfin'], wait)
        self.assertEqual(len(waited), 1)
        # Jellyfin's first page answers while Jellyfin still starts (its API says 503): its
        # API is asked. Any other app's sign-in redirect is an answer.
        import urllib.error

        def opener(answer):
            def open_(url, timeout=None):
                asked.append(url)
                if isinstance(answer, int) and answer >= 300:
                    raise urllib.error.HTTPError(url, answer, 'x', {}, io.BytesIO(b''))
                if answer is None:
                    raise OSError('refused')
                reply = mock.MagicMock(status=answer)
                reply.__enter__.return_value = reply
                return reply

            return mock.Mock(open=open_)

        asked = []
        self.assertTrue(media_locations.really_answers('jellyfin', opener(200)))
        self.assertTrue(asked[0].endswith(':8096/System/Info/Public'))
        self.assertFalse(media_locations.really_answers('jellyfin', opener(503)))
        self.assertFalse(media_locations.really_answers('jellyfin', opener(302)))
        self.assertFalse(media_locations.really_answers('jellyfin', opener(None)))
        self.assertTrue(media_locations.really_answers('navidrome', opener(302)))
        self.assertFalse(media_locations.really_answers('navidrome', opener(502)))
        # Each step that talks to an app waits for its own.
        source = (ROOT / 'media_locations.py').read_text()
        for asked in ("['jellyfin']", "['navidrome']", 'list(ARR.values())', "['seerr', 'sonarr', 'radarr']"):
            self.assertIn(f'answering_again(out, {asked})', source)

    def test_the_nightly_music_copy_is_switched_on_with_the_folders_answer(self):
        """With the music backup off, "Yes, back it up" for a music folder switches the
        backup on at once, so the page's "copied each night" is true."""
        config = json.loads(json.dumps(self.pc.config))
        config.setdefault('music', {})['backup_enabled'] = False
        asked = {**config, 'placement': {'music': {'extra': [{'backup': True}]}}}
        ran, log = [], []
        step = lambda ctx: ran.append((ctx.config is asked or ctx.config is config, ctx.apply))
        # Wanted and not on: setup's own step runs, for real.
        media_locations.music_schedule(asked, log.append, on=lambda unit: False, setup_step=step)
        self.assertEqual((ran, log), ([(True, True)], ['Music backup: switched on, each night']))
        # The answer taken back (the folder taken away): switched off again.
        media_locations.music_schedule(config, log.append, on=lambda unit: True, setup_step=step)
        self.assertEqual((len(ran), log[-1]), (2, 'Music backup: switched off'))
        # As the settings say already: nothing is run.
        media_locations.music_schedule(asked, log.append, on=lambda unit: True, setup_step=step)
        media_locations.music_schedule(config, log.append, on=lambda unit: False, setup_step=step)
        self.assertEqual(len(ran), 2)
        # systemd's own word decides whether the timer is on.
        said = lambda out, code: lambda *a, **k: mock.Mock(returncode=code, stdout=out)
        self.assertTrue(media_locations.timer_on('x.timer', run=said('enabled\n', 0)))
        for out, code in (('disabled\n', 1), ('static\n', 0), ('', 4)):
            self.assertFalse(media_locations.timer_on('x.timer', run=said(out, code)))

    def test_a_change_that_half_fails_names_the_step_and_what_to_do(self):
        # A mount step that fails after the settings are saved says what was done and what
        # was not, never "Not changed".
        def broken(why):
            def step(*args):
                raise RuntimeError(why)

            return step

        steps = self.pc.steps()
        self.pc.steps = lambda: {**steps, 'jellyfin': broken('Jellyfin did not answer (HTTP 503).')}
        answer = self.add(downloads=False)
        self.assertEqual(answer['state'], 'partial', answer)
        self.assertIn('are connected, used where they are', answer['message'])
        self.assertIn(media_locations.PARTLY, answer['message'])
        self.assertEqual(
            answer['next'],
            [
                "Jellyfin's library was not updated. Check that Jellyfin runs on the Apps "
                'page, then run setup again. The error: Jellyfin did not answer (HTTP 503)'
            ],
        )
        self.assertEqual(answer['failed'], ['jellyfin'])
        # The others were still told, and nothing was undone.
        self.assertEqual([app for app, _ in self.pc.told], ['root folders', 'seerr'])
        self.assertEqual(len(self.pc.settings()['placement']['movies']['extra']), 1)
        # The folders not connected: said as such, never as "Not changed".
        self.pc.steps = lambda: {**steps, 'mount': broken('mount: /x: special device does not exist')}
        (other,) = self.big_drive('other-films')
        mounted = self.add(other, downloads=False)
        self.assertEqual(mounted['state'], 'partial', mounted)
        self.assertIn('The error: mount: /x', mounted['next'][0])
        self.assertIn('Run setup again, or restart the server: both connect them', mounted['next'][0])
        self.assertEqual(len(self.pc.settings()['placement']['movies']['extra']), 2)

    def test_a_folder_change_leaves_jellyfins_plugins_alone(self):
        # Installing a plugin restarts Jellyfin, and P2P Stream set up without Prowlarr loses its sources.
        import media_libraries

        def untouched(*_):
            raise AssertionError('a plugin was touched')

        login = {'username': 'a', 'password': 'b'}
        with (
            mock.patch.object(media_locations.account_store, 'get', return_value=login),
            mock.patch.object(media_libraries.account_store, 'get', return_value=login),
            mock.patch.object(media_libraries, 'jellyfin', return_value=([], 'server', {})),
            mock.patch.object(media_libraries, 'ensure_readiness_key'),
            mock.patch.object(existing_page, 'libraries', return_value=lambda jf: []),
            mock.patch.object(media_locations, 'answering_again'),
            mock.patch.object(media_libraries, 'streamyfin_rows', untouched),
            mock.patch.object(media_libraries, 'streaming_rows', untouched),
        ):
            out = {'next': [], 'failed': []}
            media_locations.jellyfin({'data_mount': '/srv/x', 'media_mount': '/srv/m'}, out)
        self.assertEqual(out, {'next': [], 'failed': []})

    def test_a_seerr_whose_login_setup_still_makes_is_left_to_setup(self):
        # Finished by hand in Seerr's own first-run page, its login could never be verified.
        import seerr_providers
        from modules import onboarding

        with (
            mock.patch.object(onboarding, 'logins_not_verified', return_value=['seerr']),
            mock.patch.object(seerr_providers, 'configure', side_effect=AssertionError('Seerr was asked')),
        ):
            out = {'next': [], 'failed': []}
            media_locations.seerr({'data_mount': '/srv/x'}, out)
        self.assertEqual(out['next'], ['Seerr: its login is not made yet; run setup again to finish Seerr.'])

    def test_the_apps_that_answer_a_failure_are_named_with_their_reason(self):
        out = {'next': [], 'failed': []}
        rows = [
            {'check': 'jellyfin:existing:movies', 'status': 'fail', 'reason': 'Library API/path check failed'},
            {'check': 'jellyfin:existing:tv', 'status': 'needs_setup', 'reason': 'Remove "Shows (your folder)"'},
        ]
        media_locations.app_rows(rows, out, 'Jellyfin', 'jellyfin')
        self.assertEqual(
            out['next'],
            [
                "Jellyfin's library was not updated. Check that Jellyfin runs on the Apps "
                'page, then run setup again. The error: Library API/path check failed',
                'Jellyfin: Remove "Shows (your folder)"',
            ],
        )

        def done(argv, **named):
            # The problems as media-connect.py writes them; its output is not read.
            Path(argv[argv.index('--problems') + 1]).write_text(json.dumps([REWORDED_PROBLEM]))
            return mock.Mock(returncode=1, stdout='Another words line.\n')

        media_locations.root_folders({}, '/x/my-config.json', out, run=done)
        self.assertIn(
            f'The folder for new downloads in Sonarr, Radarr or Lidarr was not updated. Check that they run '
            f'on the Apps page, then run setup again. The error: {REWORDED_PROBLEM}',
            out['next'][-1],
        )
        self.assertEqual(out['failed'], ['jellyfin', 'root folders'])
        self.assertEqual(
            set(media_locations.STEP_FAILED), {*media_locations.STEPS} - {'root_folders'} | {'root folders'}
        )

    def test_a_kind_takes_more_folders_used_where_they_are_up_to_its_limit(self):
        self.add(downloads=False)
        cap = existing_media.FOLDERS_PER_KIND
        others = self.big_drive(*(f'films-{n}' for n in range(2, cap + 2)))
        added = self.add(others[0], downloads=False)
        self.assertEqual(added['state'], 'done', added)
        films = self.kind(added)
        self.assertEqual(
            [(f['slot'], f['use'], f['new_files']) for f in films['folders']],
            [('movies', 'in_place', False), ('movies-2', 'in_place', False)],
        )
        self.assertEqual(self.pc.load_state()['bound'][self.pc.point(slot='movies-2')], str(others[0]))
        self.assertIn(f'{others[0]} {self.pc.point(slot="movies-2")} none bind,ro,nofail', self.pc.fstab.read_text())
        # New downloads to the second: the first stays as it is, read-only.
        downloads = self.pc.ask(change='target', kind='movies', target='movies-2')
        self.assertEqual(downloads['state'], 'done', downloads)
        self.assertEqual(self.kind(downloads)['target'], 'movies-2')
        self.assertIn(('root folders', '/data/existing/movies-2'), self.pc.told)
        for other in others[1 : cap - 1]:
            self.assertEqual(self.add(other, downloads=False)['state'], 'done')
        films = self.kind(self.pc.ask(change='look'))
        self.assertEqual((len(films['folders']), films['room']), (cap, 0))
        self.assertEqual(films['full'], existing_media.full_words('movies'))
        # One more is refused in the words setup says too, and nothing changes.
        before = self.pc.settings()
        full = self.add(others[-1], downloads=False)
        self.assertEqual((full['state'], full['message']), ('refused', existing_media.full_words('movies')))
        self.assertEqual(self.pc.settings(), before)
        # Taking one away moves no other folder: each keeps its slot, and its place in the apps.
        taken = self.pc.ask(change='remove', kind='movies', slot='movies')
        self.assertEqual(taken['state'], 'done', taken)
        slots = [f['slot'] for f in self.kind(taken)['folders']]
        self.assertEqual(slots, [f'movies-{n}' for n in range(2, cap + 1)])
        self.assertEqual(self.kind(taken)['target'], 'movies-2')

    def test_where_new_downloads_go_is_changed_and_the_folder_follows(self):
        self.add(downloads=True)
        to_library = self.pc.ask(change='target', kind='movies', target='library')
        self.assertEqual(to_library['state'], 'done', to_library)
        self.assertIn('saved in the NekoServer library', to_library['message'])
        self.assertFalse(self.pc.settings()['placement']['movies']['extra'][0]['new_files'])
        self.assertIn(f'{self.pc.films} {self.pc.point()} none bind,ro,nofail', self.pc.fstab.read_text())
        # Switched to read-only where it is connected, and the apps restarted to see it so.
        self.assertIn([self.pc.point(), 'remount,bind,ro'], self.pc.load_state()['remounts'])
        self.assertEqual(self.kind(to_library)['target'], 'library')
        self.assertEqual(self.pc.told[-2:], [('root folders', '/data/movies'), ('seerr', '/data/movies')])
        # Back: checked for writing as the apps' account first.
        self.pc.refusals[str(self.pc.films)] = {'write': 'write Read-only file system'}
        refused = self.pc.ask(change='target', kind='movies', target='movies')
        self.assertEqual(refused['state'], 'refused')
        self.assertIn('read-only here', refused['message'])
        self.pc.refusals.clear()
        back = self.pc.ask(change='target', kind='movies', target='movies')
        self.assertEqual(back['state'], 'done', back)
        self.assertEqual(self.kind(back)['target'], 'movies')
        self.assertIn([self.pc.point(), 'remount,bind,rw'], self.pc.load_state()['remounts'])
        same = self.pc.ask(change='target', kind='movies', target='movies')
        self.assertIn('already go there', same['message'])

    def test_the_extra_room_timer_leaves_a_waiting_copy_for_a_setup_someone_watches(self):
        self.add(downloads=True)
        self.pc.ask(change='target', kind='movies', target='library')
        waiting = [{'holds': 'tv', 'path': str(self.pc.shows)}]
        for path in (self.pc.kept, self.pc.own):
            path.write_text(json.dumps({**self.pc.settings(path), existing_page.COPIES: waiting}))
        copied = []
        with mock.patch.object(existing_media, 'copy_now', lambda *a, **k: copied.append(a)):
            switched = self.pc.ask(change='target', kind='movies', target='movies', full=True)
        self.assertEqual(switched['state'], 'done', switched)
        self.assertEqual(copied, [])
        self.assertEqual(self.pc.settings()[existing_page.COPIES], waiting)
        self.assertEqual(self.pc.told[-1][0], 'seerr')

    def test_downloads_sent_elsewhere_say_what_the_apps_already_have_keeps_its_folder(self):
        # Downloads moved to a new drive (the old one is full): Sonarr must be told too, or
        # it goes on saving each new episode of a show it has into the show's old folder.
        added = self.add(self.pc.shows, kind='tv', downloads=True)
        self.assertEqual(added['state'], 'done', added)
        moved = [n for n in added['notes'] if n.startswith('Sonarr keeps')]
        self.assertEqual(
            moved,
            [
                'Sonarr keeps saving the shows it already has in their folders in /data/tv. For example, a new '
                'episode of a show you follow still goes there. To move them to /data/existing/tv too, open Sonarr, press Select, tick '
                'them, press Edit, choose /data/existing/tv as the Root Folder and answer yes to moving the files.'
            ],
        )
        # Back to the library: the folder they went to is read-only now, and that is said.
        back = self.pc.ask(change='target', kind='tv', target='library')
        (said,) = [n for n in back['notes'] if n.startswith('Sonarr keeps')]
        self.assertIn('in /data/existing/tv. For example, a new episode', said)
        self.assertIn('but that folder is read-only now, so Sonarr cannot save it there until they are moved', said)
        self.assertIn('choose /data/tv as the Root Folder', said)
        # A folder connected without new downloads changes nothing in Radarr: nothing said.
        films = self.add(downloads=False)
        self.assertFalse([n for n in films['notes'] if 'keeps the' in n], films['notes'])

    def test_a_page_left_open_on_another_device_never_changes_the_folder_added_since(self):
        # A page showing an old list (another device changed it since) must not act on a
        # different folder that now has the same slot: the path is checked too.
        self.add(downloads=False)
        self.pc.ask(change='remove', kind='movies', slot='movies')
        (new,) = self.big_drive('films')
        self.assertEqual(self.add(new, downloads=False)['state'], 'done')
        before = self.pc.settings()
        for request in (
            {'change': 'remove', 'kind': 'movies', 'slot': 'movies', 'path': str(self.pc.films)},
            {'change': 'target', 'kind': 'movies', 'target': 'movies', 'path': str(self.pc.films)},
        ):
            stale = self.pc.ask(**request)
            self.assertEqual(stale['state'], 'refused', stale)
            self.assertEqual(stale['message'], media_locations.CHANGED.format(path=self.pc.films))
            self.assertEqual(self.pc.settings(), before)
        # The folder the page shows is the one changed.
        taken = self.pc.ask(change='remove', kind='movies', slot='movies', path=str(new))
        self.assertEqual(taken['state'], 'done', taken)
        odd = self.pc.ask(change='remove', kind='movies', slot='movies', path='/mnt/../etc')
        self.assertIn('Which folder?', odd['message'])

    def test_a_folder_taken_away_is_disconnected_and_its_files_are_never_touched(self):
        self.add(downloads=True)
        before = tree(self.pc.nas)
        answer = self.pc.ask(change='remove', kind='movies', slot='movies')
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn('is disconnected from your films', answer['message'])
        self.assertIn('did not touch the files in', answer['message'])
        self.assertIn('New films are saved in the NekoServer library', ' '.join(answer['notes']))
        self.assertEqual(self.pc.settings()['placement']['movies']['extra'], [])
        self.assertEqual(self.pc.settings(self.pc.own)['placement']['movies']['extra'], [])
        # The last folder: NekoServer's lines go, and what they connected is disconnected.
        self.assertNotIn(existing_media.BEGIN, self.pc.fstab.read_text())
        self.assertIn(f'umount {self.pc.point()}', self.pc.calls())
        self.assertEqual(self.pc.load_state()['bound'], {})
        self.assertEqual(tree(self.pc.nas), before)
        self.assertEqual(self.kind(answer)['folders'], [])
        again = self.pc.ask(change='remove', kind='movies', slot='movies')
        self.assertIn('not connected for your films', again['message'])

    def test_a_folder_an_app_holds_open_says_a_restart_is_needed(self):
        self.add(downloads=True)
        self.pc.load_state()
        self.pc.state['busy'] = [self.pc.point()]
        self.pc.save_state()
        answer = self.pc.ask(change='remove', kind='movies', slot='movies')
        self.assertEqual(answer['state'], 'done')
        # Said where the page shows the next steps, not only in the log.
        (step,) = answer['next']
        self.assertIn('still connected', step)
        self.assertIn('Restart the server', step)
        # Closed to new files meanwhile: nothing more is saved in a folder taken away.
        self.assertIn([self.pc.point(), 'remount,bind,ro'], self.pc.load_state()['remounts'])

    def test_only_the_page_lock_held_leaves_the_answer_to_the_run_at_work(self):
        """Known by the refusal's kind, not its words: any words of the page lock's refusal leave
        the answer alone, and another refusal that happens to say the same is written."""
        out = {'log': []}
        nowhere = self.pc.top / 'nowhere.json'
        self.assertFalse(
            media_locations.refusal_said(media_locations.PageBusy('Other words.'), out, False, nowhere, ())
        )
        said_alike = media_locations.Refusal(media_locations.BUSY)
        self.assertTrue(media_locations.refusal_said(said_alike, out, False, nowhere, ()))
        self.assertEqual((out['state'], out['message']), ('refused', media_locations.BUSY))

    def test_a_second_change_while_one_is_at_work_is_already_working_on_it(self):
        with open(self.pc.control / 'lock', 'a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            path = self.pc.control / 'request.json'
            path.write_text(json.dumps({'id': 'abcdef0123456789', 'change': 'look'}))
            path.chmod(0o600)
            self.assertEqual(media_locations.run(self.pc.kept, path, self.pc.own, steps=self.pc.steps()), 0)
        # The run at work answers; this one wrote nothing and left the request.
        self.assertFalse((self.pc.control / 'result.json').exists())
        self.assertTrue(path.exists())
        # Setup running: no change is made, and the page says why.
        with open(self.pc.locks / 'setup.lock', 'a') as setup:
            fcntl.flock(setup, fcntl.LOCK_EX)
            answer = self.add()
            # Refused before the settings are read, which the job at work may be writing.
            with mock.patch.object(media_locations, 'read_settings', side_effect=OSError('being written')):
                self.assertEqual(self.add()['message'], media_locations.SETUP_RUNNING)
        self.assertEqual(answer['state'], 'refused')
        self.assertEqual(answer['message'], media_locations.SETUP_RUNNING)
        self.assertNotIn('placement', self.pc.settings())
        # A backup at work holds the apps: refused in the page's words.
        import recovery_tools

        busy = mock.Mock(side_effect=recovery_tools.Busy(recovery_tools.BUSY))
        path.write_text(
            json.dumps(
                {
                    'id': 'abcdef0123456789',
                    'change': 'add',
                    'kind': 'movies',
                    'path': str(self.pc.films),
                    'how': 'in_place',
                    'downloads': False,
                }
            )
        )
        path.chmod(0o600)  # the control service's own file, never group-writable
        media_locations.run(self.pc.kept, path, self.pc.own, steps=self.pc.steps(), lock=busy)
        said = json.loads((self.pc.control / 'result.json').read_text())
        self.assertEqual(said['message'], media_locations.BACKUP_RUNNING)

    def test_a_request_not_written_by_the_control_service_is_not_used(self):
        path = self.pc.control / 'request.json'
        path.write_text(json.dumps({'id': '0123456789abcdef', 'change': 'look'}))
        path.chmod(0o666)
        media_locations.run(self.pc.kept, path, self.pc.own, steps=self.pc.steps())
        said = json.loads((self.pc.control / 'result.json').read_text())
        self.assertEqual(said['state'], 'refused')
        self.assertIn('not written by the control service', said['message'])

    def test_a_look_shows_every_kind_with_its_library(self):
        answer = self.pc.ask(change='look')
        self.assertEqual(answer['state'], 'done')
        self.assertEqual([k['kind'] for k in answer['kinds']], ['movies', 'tv', 'music'])
        music = self.kind(answer, 'music')
        self.assertEqual(music['library'], str(self.pc.ssd / 'library' / 'music'))
        self.assertEqual((music['target'], music['downloads']), ('library', True))
        self.assertEqual(self.pc.told, [])  # nothing changed, so no app is told anything

    def test_a_look_keeps_how_the_last_change_ended(self):
        # The page looks each time it is opened: a change that failed overnight is still
        # said beside the fresh folders, through any number of looks.
        (self.pc.control / 'result.json').write_text(
            json.dumps({'state': 'failed', 'message': 'The copy stopped.', 'asked': {'change': 'add'}, 'kinds': []})
        )
        self.pc.ask(change='look')
        kept = self.pc.ask(change='look')['last_change']
        self.assertEqual((kept['state'], kept['message']), ('failed', 'The copy stopped.'))
        self.assertNotIn('kinds', kept)
        # A change cut off part-way (left "working") is said as stopped.
        (self.pc.control / 'result.json').write_text(json.dumps({'state': 'working', 'asked': {'change': 'add'}}))
        self.assertEqual(self.pc.ask(change='look')['last_change']['state'], 'failed')

    def test_the_apps_are_restarted_only_when_a_folder_they_see_changed(self):
        # A folder left as it was is not a change: remounting it would restart every media
        # app (Jellyfin in the middle of a film).
        self.add(downloads=True)
        restarts = [c for c in self.pc.calls() if c.startswith('docker compose')]
        self.assertTrue(restarts, 'connecting a folder restarts the apps that see it')
        with mock.patch.object(existing_media, 'copy_now', lambda *a, **k: {'status': 'copied', 'copied': 1}):
            answer = self.add(self.pc.shows, kind='tv', downloads=False, how='copy')
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn(f'mount -o remount,bind,rw {self.pc.point()}', self.pc.calls())
        self.assertEqual([c for c in self.pc.calls() if c.startswith('docker compose')], restarts)
        # Switched to read-only is a change the apps must be restarted for.
        self.pc.ask(change='target', kind='movies', target='library')
        self.assertGreater(len([c for c in self.pc.calls() if c.startswith('docker compose')]), len(restarts))

    def test_an_app_that_could_not_be_restarted_is_said_not_done(self):
        """A folder switched to read-only stays writable for an app until it is restarted,
        so a restart that fails is said on the page, never only in the log."""
        from modules import media

        def refused(command, **_):
            raise RuntimeError('docker: the daemon did not answer')

        def restart_refused(found, failed, log):
            return media.restart_for_own_folders(found, failed, log, refused)

        own = self.pc.steps

        def steps():
            return {**own(), 'restart': restart_refused}

        with mock.patch.object(self.pc, 'steps', steps):
            answer = self.add(downloads=False)
        self.assertEqual(answer['state'], 'partial', answer)
        self.assertIn('restart', answer['failed'])
        said = ' '.join(answer['next'])
        self.assertIn('were not restarted', said)
        self.assertIn('the daemon did not answer', said)
        self.assertIn('Restart the server, or run setup again.', said)

    def test_an_app_not_restarted_is_said_whatever_the_words(self):
        """The restart step says which app was not restarted as a fact of its own: other
        words for it still make the change partial, never done."""
        from modules import media

        def refused(command, **_):
            raise RuntimeError('docker: the daemon did not answer')

        own = self.pc.steps

        def steps():
            return {
                **own(),
                'restart': lambda found, failed, log: media.restart_for_own_folders(found, failed, log, refused),
            }

        with (
            mock.patch.object(self.pc, 'steps', steps),
            mock.patch.object(media, 'NOT_RESTARTED', 'App {name} kept running as before ({why})'),
        ):
            answer = self.add(downloads=False)
        self.assertEqual(answer['state'], 'partial', answer)
        self.assertIn('restart', answer['failed'])

    def test_a_folder_still_connected_is_a_next_step_whatever_the_words(self):
        self.add(downloads=True)
        self.pc.load_state()
        self.pc.state['busy'] = [self.pc.point()]
        self.pc.save_state()
        with mock.patch.object(existing_media, 'STILL_CONNECTED', 'Made-up words for {point}. {written}'):
            answer = self.pc.ask(change='remove', kind='movies', slot='movies')
        (step,) = answer['next']
        self.assertIn('Made-up words for', step)

    def test_a_backup_holding_the_lock_is_said_whatever_its_words(self):
        """The shared lock's refusal is known by its kind, not its words."""
        import recovery_tools

        path = self.pc.control / 'request.json'
        request = {'id': 'abcdef0123456789', 'change': 'add', 'kind': 'movies', 'path': str(self.pc.films)}
        path.write_text(json.dumps({**request, 'how': 'in_place', 'downloads': False}))
        path.chmod(0o600)
        busy = mock.Mock(side_effect=recovery_tools.Busy('Made-up words for a busy lock'))
        media_locations.run(self.pc.kept, path, self.pc.own, steps=self.pc.steps(), lock=busy)
        said = json.loads((self.pc.control / 'result.json').read_text())
        self.assertEqual(said['message'], media_locations.BACKUP_RUNNING)

    def test_copy_into_the_library_is_setups_copy_with_the_folder_kept(self):
        copied, seen = [], []

        def copy_now(config, kind, path, **how):
            copied.append((kind, path))
            # While it copies: how far it is beside the result, and the page told backups wait.
            how['progress'](1, 4, 2, 10)
            control = self.pc.control
            seen.append(
                (json.loads((control / 'progress.json').read_text()), json.loads((control / 'result.json').read_text()))
            )
            # The nightly jobs give way to a change that holds the operation lock.
            held = media_locations.held_lock_reason([(media_locations.OPERATION_LOCK, 'held')])
            self.assertEqual(held, 'held')
            return {'status': 'copied', 'copied': 1}

        with mock.patch.object(existing_media, 'copy_now', copy_now):
            answer = self.add(self.pc.shows, kind='tv', downloads=False, how='copy')
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn('are copied into the library', answer['message'])
        self.assertEqual(copied, [('tv', str(self.pc.shows))])
        ((progress, result),) = seen
        self.assertEqual((progress['id'], progress['files_done'], progress['bytes_total']), (answer['id'], 1, 10))
        self.assertEqual(result['state'], 'working')
        self.assertIn('Backups, updates and the monthly check wait for the copy', result['message'])
        self.assertFalse((self.pc.control / 'progress.json').exists(), 'gone once the copy ended')
        self.assertNotIn(existing_page.COPIES, self.pc.settings(), 'copied: off the list')
        self.assertNotIn(existing_media.BEGIN, self.pc.fstab.read_text(), 'a copy connects nothing')


class DriveFolderTests(unittest.TestCase):
    """The page's "a folder on this Extra drive for films/shows/music". NekoServer
    makes <drive>/media/<kind>, the apps' own, and connects it as a folder used where it
    is, recorded as NekoServer's folder on that drive."""

    def setUp(self):
        import neko_common

        self.pc = PC(self)
        self.drives = self.pc.top / 'drives'
        self.d4 = self.drives / 'd4'
        self.d4.mkdir(parents=True)
        for patch in (
            mock.patch.object(neko_common, 'EXTRA_MOUNTS', self.drives),
            mock.patch.object(existing_media, 'EXTRA_MOUNTS', self.drives),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.pc.state['mounts'][str(self.d4)] = ['/dev/sdd1', 'ext4', 'd4-uuid']
        self.pc.save_state()
        with self.pc.fstab.open('a') as fstab:
            fstab.write(f'UUID=d4-uuid {self.d4} ext4 defaults,nofail 0 2\n')
        self.pc.config['storage']['d4'] = {'uuid': 'd4-uuid', 'fstype': 'ext4'}
        for path in (self.pc.kept, self.pc.own):
            path.write_text(json.dumps(self.pc.config))

    def make(self, kind='movies', drive='d4', downloads=True, **more):
        return self.pc.ask(change='make', kind=kind, drive=drive, downloads=downloads, **more)

    def kind(self, answer, kind='movies'):
        return next(k for k in answer['kinds'] if k['kind'] == kind)

    def uid_gid(self):
        return self.pc.config['media']['uid'], self.pc.config['media']['gid']

    def test_the_folder_is_made_for_the_apps_and_connected_as_nekoservers_own(self):
        look = self.pc.ask(change='look')
        offered = self.kind(look)['drives']
        self.assertEqual(
            offered, [{'drive': 'd4', 'words': 'Extra drive d4', 'path': str(self.d4 / 'media' / 'movies')}]
        )
        answer = self.make()
        self.assertEqual(answer['state'], 'done', answer)
        made = self.d4 / 'media' / 'movies'
        self.assertIn(f'A folder for your films on Extra drive d4 is ready: {made}', answer['message'])
        self.assertIn('New films are saved there from now on', answer['message'])
        self.assertEqual(stat.S_IMODE((self.d4 / 'media').stat().st_mode), 0o755)
        seen = made.stat()
        self.assertEqual((stat.S_IMODE(seen.st_mode), seen.st_uid, seen.st_gid), (0o2775, *self.uid_gid()))
        extra = self.pc.settings()['placement']['movies']['extra']
        self.assertEqual(
            [(e['path'], e['use'], e['new_files'], e['made']) for e in extra], [(str(made), 'in_place', True, 'd4')]
        )
        # Connected as any folder used where it is: bound into the library, the apps told.
        self.assertIn(f'{made} {self.pc.point()} none bind,rw,nofail', self.pc.fstab.read_text())
        self.assertEqual(
            self.pc.told, [(app, '/data/existing/movies') for app in ('jellyfin', 'root folders', 'seerr')]
        )
        films = self.kind(answer)
        self.assertEqual(films['folders'][0]['made'], 'd4')
        self.assertEqual(films['drives'], [], 'films have their folder on d4 now')
        self.assertEqual(self.kind(answer, 'tv')['drives'][0]['path'], str(self.d4 / 'media' / 'tv'))
        # Known to the Drives page: "Stop using this drive" waits for it.
        import storage_jobs

        said = storage_jobs.release_problem(self.pc.settings(), 'd4', [])
        self.assertIn('Press Disconnect folder for it on the Media folders page first', said)
        # Asked again: said, nothing changed.
        before = self.pc.settings()
        again = self.make()
        self.assertEqual(again['state'], 'refused')
        self.assertIn('already', again['message'])
        self.assertEqual(self.pc.settings(), before)

    def test_extra_room_takes_new_films_only_once_their_drive_is_full(self):
        """With "Add as extra room", the drive new films go to is filled first, then they
        go to the folder on the Extra drive, by themselves."""
        answer = self.make(downloads=False, when_full=True)
        self.assertEqual(answer['state'], 'done', answer)
        made = self.d4 / 'media' / 'movies'
        self.assertIn('It takes new films by itself once the drive they go to now is full', answer['message'])
        self.assertIn(str(self.pc.media / 'library' / 'movies'), answer['message'])
        films = self.kind(answer)
        self.assertEqual((films['target'], films['folders'][0]['when_full']), ('library', True))
        self.assertTrue(self.pc.settings()['placement']['movies']['extra'][0]['when_full'])
        config = self.pc.settings()
        gb = 1024**3
        room = {str(made): 500 * gb}
        free = lambda path: room.get(path, 200 * gb)
        # With room on the drive they go to, nothing is due, and the timer's run does nothing.
        self.assertEqual(media_locations.overflow_due(config, free), [])
        ran = []
        media_locations.overflow(self.pc.kept, due=lambda config: [], run_change=lambda *a, **k: ran.append(a))
        self.assertEqual(ran, [])
        # Less than 10 GB left there: the extra room is due, for films only.
        room[str(self.pc.media / 'library' / 'movies')] = 9 * gb
        self.assertEqual(media_locations.overflow_due(config, free), [('movies', 'movies')])
        # An extra room that is full itself, or away, is passed over.
        for left in (5 * gb, None):
            room[str(made)] = left
            self.assertEqual(media_locations.overflow_due(config, free), [])
        # The switch is the page's own "Send new downloads here", said as what it is.
        downloads = self.pc.media / 'library' / 'downloads'
        downloads.mkdir(parents=True, exist_ok=True)
        switched = self.pc.ask(change='target', kind='movies', target='movies', full=True)
        self.assertEqual(switched['state'], 'done', switched)
        # qBittorrent's downloads stay on the full drive (one drive here): said, not hidden.
        self.assertIn(media_locations.DOWNLOADS_ON_FULL.format(downloads=downloads), switched['notes'])
        self.assertIn('The drive your new films were saved on is full (less than 10 GB free)', switched['message'])
        self.assertIn(f'New films are saved in {made} now', switched['message'])
        entry = self.pc.settings()['placement']['movies']['extra'][0]
        self.assertEqual((entry['new_files'], 'when_full' in entry), (True, False))
        self.assertEqual(self.kind(switched)['target'], 'movies')
        self.assertEqual(media_locations.overflow_due(self.pc.settings(), free), [])  # done once

    def test_an_extra_room_switch_the_apps_were_not_all_told_of_is_made_again(self):
        """The timer's switch with Radarr restarting: the settings are put back, so the
        next timer run finds the drive full again and makes the switch once more."""
        self.assertEqual(self.make(downloads=False, when_full=True)['state'], 'done')
        before = self.pc.settings()

        def restarting(*args):
            raise RuntimeError('Radarr did not answer (HTTP 503).')

        steps = self.pc.steps()
        self.pc.steps = lambda: {**steps, 'root_folders': restarting}
        switched = self.pc.ask(change='target', kind='movies', target='movies', full=True)
        self.assertEqual(switched['state'], 'partial', switched)
        self.assertIn('tries the switch again in ten minutes', switched['message'])
        self.assertEqual(self.pc.settings(), before)
        # Only the backups' own list not brought up to date: the apps were told, so the
        # switch stays (put back, it would be made again for good).
        self.pc.steps = lambda: {**steps, 'jobs': restarting}
        switched = self.pc.ask(change='target', kind='movies', target='movies', full=True)
        self.assertEqual(switched['state'], 'partial', switched)
        self.assertNotEqual(self.pc.settings(), before)

    def test_a_folder_nekoserver_made_stays_open_to_the_apps_when_new_films_go_elsewhere(self):
        """Choosing "Continue on this drive" on a second Extra drive keeps the first one's
        made folder writable, so Sonarr can still save new episodes of shows it keeps there. A folder of
        the person's own goes read-only as before."""
        self.assertEqual(self.make(downloads=True)['state'], 'done')
        (line,) = existing_media.fstab_lines(self.pc.settings())
        self.assertIn('bind,rw,nofail', line)
        back = self.pc.ask(change='target', kind='movies', target='library')
        self.assertEqual(back['state'], 'done', back)
        config = self.pc.settings()
        (entry,) = existing_media.extras(config)
        self.assertEqual((entry['new_files'], entry['made']), (False, 'd4'))
        (line,) = existing_media.fstab_lines(config)
        self.assertIn('bind,rw,nofail', line)
        self.assertNotIn('read-only', back['message'])
        self.assertFalse(existing_media.open_to_the_apps({**entry, 'made': None}))
        self.assertTrue(existing_media.open_to_the_apps({**entry, 'made': None, 'new_files': True}))

    def test_extra_room_and_new_downloads_now_are_one_choice_not_both(self):
        both = self.make(downloads=True, when_full=True)
        self.assertEqual(both['state'], 'refused')
        self.assertIn('Choose one', both['message'])
        self.assertFalse((self.d4 / 'media').exists())
        self.assertEqual(self.make(downloads=False, when_full='yes')['state'], 'refused')

    def test_the_timers_run_sends_the_pages_own_change(self):
        sent = []
        with tempfile.TemporaryDirectory() as folder:
            media_locations.overflow(
                self.pc.kept, 'also.json', folder, due=lambda config: [('tv', 'tv')],
                run_change=lambda *a, **k: sent.append((a, json.loads(Path(a[1]).read_text()))),
            )  # fmt: skip
        ((args, request),) = sent
        self.assertEqual((args[0], Path(args[1]).name, args[2]), (self.pc.kept, 'overflow-request.json', 'also.json'))
        self.assertEqual({k: v for k, v in request.items() if k != 'id'},
                         {'change': 'target', 'kind': 'tv', 'target': 'tv', 'full': True})  # fmt: skip
        self.assertRegex(request['id'], r'^[0-9a-f]{16}$')

    def test_two_kinds_switched_in_one_timer_run_end_in_one_answer_with_the_worst_state(self):
        """Films end "partial" (Radarr not told), then shows "done": each run writes the one
        answer the page reads, so the films' trouble must not be written over."""
        said = {
            'movies': ('partial', 'Not every app could be told about the extra room.', ['root_folders']),
            'tv': ('done', 'New shows are saved in the extra room now.', []),
        }
        with tempfile.TemporaryDirectory() as folder:

            def ran(settings, request, also, quiet=False):
                asked = json.loads(Path(request).read_text())
                state, message, failed = said[asked['kind']]
                answer = {'id': asked['id'], 'asked': asked, 'state': state, 'message': message, 'failed': failed}
                media_locations.write_result(folder, {**answer, 'notes': [], 'log': []})
                return 0

            due = lambda config: [('movies', 'movies'), ('tv', 'tv')]  # noqa: E731
            media_locations.overflow(self.pc.kept, None, folder, due=due, run_change=ran)
            answer = json.loads((Path(folder) / media_locations.FACTS['result']).read_text())
        self.assertEqual(answer['state'], 'partial')
        self.assertIn('Films: Not every app could be told about the extra room.', answer['message'])
        self.assertIn('Shows: New shows are saved in the extra room now.', answer['message'])
        self.assertEqual(answer['failed'], ['root_folders'])

    def test_a_change_waits_for_an_unfinished_update_or_drives_job_and_so_does_the_timer(self):
        """A change restarts the media apps and writes into their settings: never while an
        app update waits to be undone, or a Drives change stopped part-way. The timer's
        switch says so on the page (and so in an alert): that can last for days."""
        self.assertEqual(self.make(downloads=False, when_full=True)['state'], 'done')
        before = self.pc.settings()
        restarts = [c for c in self.pc.calls() if c.startswith('docker compose')]
        words = 'A change on the Drives page is not finished yet (if it stopped half way, restart your server)'
        with mock.patch.object(migrate, 'unfinished_job', return_value=words):
            answer = self.pc.ask(change='add', kind='movies', path=str(self.pc.films), how='in_place', downloads=True)
            self.assertEqual(answer['state'], 'refused')
            self.assertEqual(answer['message'], words + '. Try again once it has finished.')
            request = self.pc.control / 'overflow-request.json'
            request.write_text(json.dumps({'change': 'target', 'id': 'fedcba9876543210', 'kind': 'movies',
                                           'target': 'movies', 'full': True}))  # fmt: skip
            self.assertEqual(media_locations.run(self.pc.kept, request, self.pc.own, quiet=True), 0)
        said = json.loads((self.pc.control / 'result.json').read_text())
        self.assertEqual(said['state'], 'partial')
        self.assertIn('A change on the Drives page is not finished yet', said['message'])
        self.assertEqual(self.pc.settings(), before)
        self.assertEqual([c for c in self.pc.calls() if c.startswith('docker compose')], restarts)

    def test_an_update_of_an_app_outside_the_media_apps_is_waited_for_too(self):
        """A failed Immich update waiting to be undone holds back a change as any app update
        does: the backups' shared lock, which the change takes, waits for every one. The page
        is refused at once in plain words, and the timer's switch says it waits."""
        import storage_jobs

        self.assertEqual(self.make(downloads=False, when_full=True)['state'], 'done')
        before = self.pc.settings()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / 'maintenance.json'
            journal.write_text(json.dumps({'models': {'immich': {}}}))
            with (
                mock.patch.object(migrate, 'MAINTENANCE_JOURNAL', journal),
                mock.patch.object(migrate, 'UPGRADE_JOURNAL', Path(tmp) / 'none'),
                mock.patch.object(migrate, 'JOURNAL', Path(tmp) / 'none'),
                mock.patch.object(storage_jobs, 'STATE', Path(tmp) / 'none'),
                mock.patch.object(migrate, 'unfinished_job', UNFINISHED_JOB),
            ):
                answer = self.pc.ask(
                    change='add', kind='movies', path=str(self.pc.films), how='in_place', downloads=True
                )
                request = self.pc.control / 'overflow-request.json'
                request.write_text(json.dumps({'change': 'target', 'id': 'fedcba9876543210', 'kind': 'movies',
                                               'target': 'movies', 'full': True}))  # fmt: skip
                self.assertEqual(media_locations.run(self.pc.kept, request, self.pc.own, quiet=True), 0)
        self.assertEqual(answer['state'], 'refused', answer)
        self.assertTrue(answer['message'].startswith('An app update or the monthly check is not finished'), answer)
        said = json.loads((self.pc.control / 'result.json').read_text())
        self.assertEqual(said['state'], 'partial', said)
        self.assertIn('An app update or the monthly check is not finished yet', said['message'])
        self.assertEqual(self.pc.settings(), before)

    def test_the_timers_run_refused_leaves_the_persons_last_answer_on_the_page(self):
        """The timer's switch, refused while a backup runs, never writes its "Try again once
        it has finished" over the person's own last answer: they did not ask for it."""
        self.assertEqual(self.make(downloads=False, when_full=True)['state'], 'done')
        shown = (self.pc.control / 'result.json').read_bytes()
        import recovery_tools

        @contextlib.contextmanager
        def backup_at_work(config):
            raise recovery_tools.Busy(recovery_tools.BUSY)
            yield

        request = self.pc.control / 'overflow-request.json'
        request.write_text(json.dumps({'change': 'target', 'id': 'fedcba9876543210', 'kind': 'movies',
                                       'target': 'movies', 'full': True}))  # fmt: skip
        code = media_locations.run(self.pc.kept, request, self.pc.own, lock=backup_at_work, quiet=True)
        self.assertEqual(code, 0)
        self.assertEqual((self.pc.control / 'result.json').read_bytes(), shown)
        self.assertFalse(self.pc.settings()['placement']['movies']['extra'][0]['new_files'])

    def test_a_folder_on_a_drive_that_is_gone_can_still_be_taken_away(self):
        """The page's "Take away" works with the drive dead: the drive check is made with the settings
        as they will be without the folder, or there would be no way out (the drive cannot
        be given up while the folder is on it). Every other change checks the drive."""
        from neko_common import drives_watched

        self.make()
        config = self.pc.settings()
        self.assertIn('d4', drives_watched(config))
        made = str(self.d4 / 'media' / 'movies')
        asked = {'change': 'remove', 'kind': 'movies', 'slot': 'movies', 'path': made}
        after = media_locations.leaving(config, asked)
        self.assertNotIn('d4', drives_watched(after))
        self.assertIn('d4', after['storage'])  # the drive itself is still one of the server's
        self.assertIn('d4', drives_watched(config))  # the settings themselves are not changed here
        for other in (
            {'change': 'target', 'kind': 'movies', 'target': 'movies'},
            {'change': 'remove', 'kind': 'movies', 'slot': 'movies-2'},
            {'change': 'make', 'kind': 'tv', 'drive': 'd4'},
        ):
            self.assertIs(media_locations.leaving(config, other), config, other)
        checked = []
        with mock.patch.object(
            media_locations, 'verify_storage', lambda config: checked.append(drives_watched(config))
        ):
            removed = self.pc.ask(**asked)
        self.assertEqual(removed['state'], 'done', removed)
        self.assertNotIn('d4', checked[0])

    def test_a_folder_taken_away_and_made_again_is_used_as_it_is(self):
        self.make(downloads=False)
        made = self.d4 / 'media' / 'movies'
        (made / 'Alien (1979)').mkdir()
        removed = self.pc.ask(change='remove', kind='movies', slot='movies', path=str(made))
        self.assertEqual(removed['state'], 'done', removed)
        self.assertTrue((made / 'Alien (1979)').is_dir(), 'its files are never touched')
        again = self.make(downloads=False)
        self.assertEqual(again['state'], 'done', again)
        self.assertTrue((made / 'Alien (1979)').is_dir())
        # It has files now: connected as the person's, never counted as NekoServer's.
        self.assertNotIn('made', self.pc.settings()['placement']['movies']['extra'][0])

    def test_a_folder_of_the_persons_already_there_is_connected_as_theirs_not_as_made(self):
        # A taken-over drive's own media/movies, full of the person's films, is never saved
        # as NekoServer's ("Made by NekoServer"): later jobs could treat it as ours.
        made = self.d4 / 'media' / 'movies'
        (made / 'Alien (1979)').mkdir(parents=True)
        made.chmod(0o750)
        answer = self.make(downloads=False)
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn(f'Your films in {made} are connected, used where they are.', answer['message'])
        self.assertIn(media_locations.THEIRS.format(path=made), answer['notes'])
        self.assertNotIn('made', self.pc.settings()['placement']['movies']['extra'][0])
        self.assertIsNone(self.kind(answer)['folders'][0]['made'])
        self.assertEqual(stat.S_IMODE(made.stat().st_mode), 0o750, "the person's folder keeps its modes")

    def test_extra_room_on_a_drive_with_the_persons_films_on_it_is_still_extra_room(self):
        """Choosing "Add as extra room" on a drive whose media/movies has films in it keeps
        the choice, so new films go there once the drive they are saved on is full."""
        made = self.d4 / 'media' / 'movies'
        (made / 'Alien (1979)').mkdir(parents=True)
        answer = self.make(downloads=False, when_full=True)
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn(media_locations.THEIRS.format(path=made), answer['notes'])
        self.assertIn('It takes new films by itself once the drive they go to now is full', answer['message'])
        entry = self.pc.settings()['placement']['movies']['extra'][0]
        self.assertEqual((entry.get('when_full'), 'made' in entry), (True, False))
        self.assertTrue(self.kind(answer)['folders'][0]['when_full'])

    def test_extra_room_is_refused_for_a_kind_this_server_downloads_none_of(self):
        self.pc.config['media_apps'] = {'music_downloads': False}
        for path in (self.pc.kept, self.pc.own):
            path.write_text(json.dumps(self.pc.config))
        answer = self.make('music', downloads=False, when_full=True)
        self.assertEqual(answer['state'], 'refused', answer)
        self.assertIn('does not find and download new music', answer['message'])
        self.assertFalse((self.d4 / 'media' / 'music').exists())
        self.assertEqual(self.make('music', downloads=False)['state'], 'done')  # its own music there: as before

    def test_nekoservers_own_folders_on_an_extra_drive_are_never_media_folders(self):
        # A drive the Drives page moved photos to (or left an old copy on) is refused as a
        # films folder: the apps would list NekoServer's own files twice.
        self.pc.config['locations'] = {'photos': 'd4'}
        for path in (self.pc.kept, self.pc.own):
            path.write_text(json.dumps(self.pc.config))
        photos = self.d4 / 'photos' / 'immich-library'
        (photos / 'upload').mkdir(parents=True)
        old = self.d4 / 'nekoserver-old-music-0123456789abcdef'
        (old / 'Abba').mkdir(parents=True)
        (self.d4 / 'films').mkdir()
        before = self.pc.settings()
        for path, said in (
            (self.d4, f"{self.d4} holds NekoServer's own folders ({photos}: your photos)"),
            (self.d4 / 'photos', f"{self.d4 / 'photos'} holds NekoServer's own folders ({photos}: your photos)"),
            (photos, f"{photos} is inside NekoServer's own folders ({photos})"),
            (photos / 'upload', f"{photos / 'upload'} is inside NekoServer's own folders ({photos})"),
            (old / 'Abba', f"{old / 'Abba'} is inside NekoServer's own folders ({old})"),
        ):
            answer = self.pc.ask(change='add', kind='movies', path=str(path), how='in_place', downloads=False)
            self.assertEqual(answer['state'], 'refused', path)
            self.assertIn(said, answer['message'])
            self.assertEqual(self.pc.settings(), before, path)
        # An old copy alone is said as one.
        self.pc.config['locations'] = {}
        for path in (self.pc.kept, self.pc.own):
            path.write_text(json.dumps(self.pc.config))
        answer = self.pc.ask(change='add', kind='movies', path=str(self.d4), how='in_place', downloads=False)
        self.assertIn(f"({old}: an old copy the Drives page keeps after a move)", answer['message'])
        # A folder of the person's beside them, and a folder made on the drive, are fine.
        self.assertEqual(
            self.pc.ask(change='add', kind='movies', path=str(self.d4 / 'films'), how='in_place', downloads=False)[
                'state'
            ],
            'done',
        )
        self.assertEqual(self.make('tv', downloads=False)['state'], 'done')

    def test_music_there_is_asked_about_the_backup_as_on_a_nas_and_yes_unless_no(self):
        look = self.pc.ask(change='look')
        self.assertEqual(self.kind(look, 'music')['backup_question'], existing_page.backup_question())
        yes = self.make('music', downloads=False)
        self.assertEqual(yes['state'], 'done', yes)
        entry = self.pc.settings()['placement']['music']['extra'][0]
        self.assertIs(entry['backup'], True)
        self.assertIn('Your music in this folder is copied each night with the music backup.', yes['notes'])
        existing = str(self.pc.ssd / 'library' / 'existing' / 'music')
        self.assertEqual(self.pc.jobs[-1], [{'slot': 'music', 'path': existing}])
        import backup_plan

        rows = []
        backup_plan.music_row(self.pc.settings(), {'music': '03:00'}, 'media', lambda *a, **k: rows.append(a[1]))
        self.assertEqual(rows, ['Your music (the library and your own music folder on Extra drive d4)'])
        self.pc.ask(change='remove', kind='music', slot='music', path=entry['path'])
        no = self.make('music', downloads=False, backup=False)
        self.assertIs(self.pc.settings()['placement']['music']['extra'][0]['backup'], False)
        self.assertEqual(self.kind(no, 'music')['folders'][0]['backup_said'], 'not backed up by NekoServer.')
        # Films are never asked: a backup answer for them is not kept.
        films = self.make(downloads=False, backup=True)
        self.assertEqual(films['state'], 'done', films)
        self.assertNotIn('backup', self.pc.settings()['placement']['movies']['extra'][0])

    def test_new_music_is_saved_there_not_are(self):
        # The wording of the message for a folder made for music with downloads.
        answer = self.make('music', downloads=True)
        self.assertEqual(answer['state'], 'done', answer)
        self.assertIn('New music is saved there from now on', answer['message'])
        made = self.d4 / 'media' / 'music'
        (made / 'a.flac').write_text('song')
        self.pc.ask(change='remove', kind='music', slot='music', path=str(made))
        theirs = self.make('music', downloads=False)
        self.assertIn(f'Your music in {made} is connected, used where it is.', theirs['message'])

    def test_a_folder_on_d4_with_another_disk_in_its_place_is_refused(self):
        # drive_away's "other" covers a folder made on an Extra drive too.
        answer = self.make('music', downloads=True)
        self.assertEqual(answer['state'], 'done', answer)
        made = self.d4 / 'media' / 'music'
        self.pc.ask(change='remove', kind='music', slot='music', path=str(made))
        before = self.pc.settings()
        self.pc.state['mounts'][str(self.d4)] = ['/dev/sde1', 'ext4', 'another-uuid']
        self.pc.save_state()
        other = self.make('music', downloads=False)
        self.assertEqual(other['state'], 'refused', other)
        self.assertIn(f'{made} is on Extra drive d4, which is not connected now', other['message'])
        self.assertEqual(self.pc.settings(), before)

    def test_a_drive_that_is_not_an_extra_drive_or_not_there_is_refused_and_nothing_is_made(self):
        before = self.pc.settings()
        for drive in ('d9', 'media'):
            answer = self.make(drive=drive)
            self.assertEqual(answer['state'], 'refused', drive)
            self.assertIn(f'{drive} is not an Extra drive of this server', answer['message'])
        del self.pc.state['mounts'][str(self.d4)]
        self.pc.save_state()
        away = self.make()
        self.assertEqual(away['state'], 'refused')
        self.assertIn('Extra drive d4 is not connected', away['message'])
        self.assertEqual(self.kind(away)['drives'], [], 'not offered while it is away')
        self.assertFalse((self.d4 / 'media').exists())
        self.assertEqual(self.pc.settings(), before)
        # A link where the folder would be is not followed.
        self.pc.state['mounts'][str(self.d4)] = ['/dev/sdd1', 'ext4', 'd4-uuid']
        self.pc.save_state()
        (self.d4 / 'media').symlink_to(self.pc.nas)
        linked = self.make()
        self.assertEqual(linked['state'], 'refused')
        self.assertIn('NekoServer cannot make the folder', linked['message'])
        self.assertFalse((self.pc.nas / 'movies').exists())
        self.assertEqual(self.pc.settings(), before)

    def test_a_request_with_an_odd_drive_or_answer_is_refused(self):
        base = {'change': 'make', 'id': '0123456789abcdef', 'kind': 'music'}
        for raw in (
            {'drive': '../d4', 'downloads': True},
            {'drive': 'D4', 'downloads': True},
            {'downloads': True},
            {'drive': 'd4'},
            {'drive': 'd4', 'downloads': 'yes'},
            {'drive': 'd4', 'downloads': True, 'backup': 'no'},
        ):
            with self.subTest(raw=raw), self.assertRaises(media_locations.Refusal):
                media_locations.checked_request({**base, **raw})
        asked = media_locations.checked_request({**base, 'drive': 'd4', 'downloads': False, 'backup': False})
        self.assertEqual(asked, {**base, 'drive': 'd4', 'downloads': False, 'backup': False})


if __name__ == '__main__':
    unittest.main()
