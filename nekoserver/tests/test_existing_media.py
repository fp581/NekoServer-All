"""Media a person already has, used where it is (existing_media.py, and the setup page that
asks for it). Everything here runs on folders of its own with stand-ins for
findmnt, the apps' account, mount and the apps' APIs: no Docker, no network."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import existing_media  # noqa: E402
import media_libraries  # noqa: E402
import placement  # noqa: E402
import source_import  # noqa: E402
from existing_media import Away, Refused  # noqa: E402


class Server:
    """A stand-in PC: an app SSD, a media drive, and a NAS share mounted at <top>/nas
    that holds films. `mounts` is what findmnt would say: {mount folder: (what, type)}."""

    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        self.ssd, self.media, self.nas = self.top / 'ssd', self.top / 'media', self.top / 'nas'
        self.films = self.nas / 'films'
        (self.films / 'Alien (1979)').mkdir(parents=True)
        (self.films / 'Alien (1979)' / 'Alien.mkv').write_bytes(b'film' * 100)
        (self.films / 'Brazil (1985)').mkdir()
        (self.films / 'Brazil (1985)' / 'Brazil.mkv').write_bytes(b'film' * 50)
        for folder in (self.ssd, self.media / 'library' / 'movies'):
            folder.mkdir(parents=True)
        self.fstab = self.top / 'fstab'
        self.fstab.write_text(f'UUID=1 / ext4 defaults 0 1\nnas:/tank {self.nas} nfs4 hard,nofail 0 0\n')
        self.mounts = {
            '/': ('/dev/sda1', 'ext4'),
            str(self.nas): ('nas:/tank', 'nfs4'),
            str(self.media): ('/dev/sdb1', 'ext4'),
            str(self.ssd): ('/dev/sdc1', 'ext4'),
        }
        self.uuids = {}  # {mount folder: its filesystem's UUID}, where a test needs one
        self.bound = {}  # mount points bound by "mount", as the kernel's table would have them
        # What each bound point is bound to, where it is not the folder the settings name.
        self.bound_from = {}
        patcher = mock.patch.object(
            existing_media, 'same_folder', lambda point, path: self.bound_from.get(str(point), str(path)) == str(path)
        )
        patcher.start()
        case.addCleanup(patcher.stop)
        self.config = {
            'data_mount': str(self.ssd),
            'media_mount': str(self.media),
            'media': {'uid': 1000, 'gid': 1000},
            'storage': {
                'data_ssd': {'uuid': 'ssd-uuid', 'fstype': 'ext4'},
                'media_hdd': {'uuid': 'hdd-uuid', 'fstype': 'ext4'},
            },
        }

    def holding(self, path):
        return max((m for m in self.mounts if existing_media.within(str(path), m)), key=len)

    def find(self, column, path, by='--mountpoint'):
        mount = self.holding(path)
        said = {'TARGET': mount, 'SOURCE': self.mounts[mount][0], 'FSTYPE': self.mounts[mount][1]}
        return {**said, 'UUID': self.uuids.get(mount)}[column]

    def kind(self, path):
        return self.find('FSTYPE', path)

    def how(self):
        return {'find': self.find, 'kind': self.kind, 'mounted': lambda point: self.bound.get(str(point))}

    def check(self, folder=None, new_files=False, said=None, flags=0, category='movies'):
        """check() with the apps' account answering `said` ({'read': .., 'write': ..})."""
        asked = []

        def as_user(uid, gid, path, write=False):
            asked.append((uid, gid, path, write))
            return (said or {}).get('write' if write else 'read', '')

        found = existing_media.check(
            self.config,
            category,
            str(folder or self.films),
            new_files,
            as_user=as_user,
            find=self.find,
            kind=self.kind,
            fstab=self.fstab,
            statvfs=lambda path: SimpleNamespace(f_flag=flags),
        )
        return found, asked

    def chosen(self, new_files=False, category='movies'):
        """The settings after the films folder was chosen to be used where it is."""
        found, _ = self.check(new_files=new_files, category=category)
        return existing_media.with_choice(self.config, existing_media.entry_for(category, found, new_files))


def tree(folder):
    """Every name under a folder with its size, date, owner and permissions."""
    seen = {}
    for path in [Path(folder), *sorted(Path(folder).rglob('*'))]:
        info = path.lstat()
        seen[str(path)] = (info.st_size if path.is_file() else None, info.st_mtime_ns, info.st_uid, info.st_mode)
    return seen


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.pc = Server(self)

    def refusal(self, **how):
        with self.assertRaises(Refused) as caught:
            self.pc.check(**how)
        return caught.exception

    def test_a_folder_on_a_mounted_share_is_read_as_the_apps_account(self):
        found, asked = self.pc.check()
        self.assertEqual(found['path'], str(self.pc.films))
        self.assertEqual((found['mount'], found['share'], found['fstype']), (str(self.pc.nas), 'nas:/tank', 'nfs4'))
        self.assertTrue(found['persistent'])
        self.assertIsNone(found['add_to_fstab'])
        self.assertIsNone(found['new_files'], 'not asked, so not tried')
        # Read as the account the apps' containers run as (media.uid), and nothing written.
        self.assertEqual(asked, [(1000, 1000, str(self.pc.films), False)])

    def test_a_share_that_is_not_mounted_is_an_empty_folder_not_the_films(self):
        del self.pc.mounts[str(self.pc.nas)]  # the NAS is off: its folder is on the system disk
        refused = self.refusal()
        self.assertEqual(refused.code, 'not_mounted')
        self.assertIn(f'No drive or share is open at {self.pc.nas} now', str(refused))
        self.assertIn('not your films', str(refused))
        # A share mounted on first use that did not connect.
        self.pc.mounts[str(self.pc.nas)] = ('systemd-1', 'autofs')
        self.assertEqual(self.refusal().code, 'not_mounted')

    def test_a_bare_folder_where_drives_are_mounted_is_refused(self):
        self.pc.fstab.write_text('UUID=1 / ext4 defaults 0 1\n')
        del self.pc.mounts[str(self.pc.nas)]
        with mock.patch.object(existing_media, 'MOUNT_PARENTS', (str(self.pc.top),)):
            self.assertEqual(self.refusal().code, 'bare_mount_folder')

    def test_a_mount_that_would_be_gone_after_a_restart(self):
        self.pc.fstab.write_text('UUID=1 / ext4 defaults 0 1\n')  # mounted by hand
        # An NFS share: setup can make it permanent itself, with the line it would write.
        found, _ = self.pc.check()
        self.assertFalse(found['persistent'])
        self.assertEqual(found['add_to_fstab'].split()[:3], ['nas:/tank', str(self.pc.nas), 'nfs'])
        self.assertIn('nofail', found['add_to_fstab'])
        # A USB drive the desktop mounted: said, with what to do.
        self.pc.mounts[str(self.pc.nas)] = ('/dev/sdd1', 'ext4')
        refused = self.refusal()
        self.assertEqual(refused.code, 'not_permanent')
        self.assertIn('only until the next restart', str(refused))

    def test_films_on_the_drive_chosen_as_the_media_hdd_are_not_sent_to_fstab(self):
        # The HDD just chosen as the media drive, opened by the desktop (udisks) at
        # /media/<account>/media with the films on it: not in /etc/fstab. No advice to make
        # that mount permanent: a line for the drive would then stop the storage step
        # ("/etc/fstab already has a line for this drive").
        desktop = self.pc.top / 'desktop-media'
        films = desktop / 'Movies'
        (films / 'Alien (1979)').mkdir(parents=True)
        self.pc.mounts[str(desktop)] = ('/dev/sdb1', 'ext4')
        self.pc.uuids[str(desktop)] = 'hdd-uuid'  # the media drive's, as the storage page saved it
        refused = self.refusal(folder=films)
        self.assertEqual(refused.code, 'nekoserver_drive')
        said = str(refused)
        self.assertIn('the drive you chose as the media drive', said)
        self.assertNotIn('Mount at system startup', said)
        self.assertIn('Press Enter here for now', said)
        media = self.pc.media
        self.assertIn(f'sudo mv "{media}/Movies"/* "{media}/library/movies"/', said)
        self.assertIn('needs no room', said)
        # Shows go to their own library folder; music to the music library (on the SSD here).
        self.assertIn(f'"{media}/library/tv"/', str(self.refusal(folder=films, category='tv')))
        self.pc.config['locations'] = {'music': 'ssd'}
        music = str(self.refusal(folder=films, category='music'))
        self.assertIn(f'"{self.pc.ssd}/library/music"/', music)
        self.assertNotIn('needs no room', music)
        # Another drive the desktop opened is the person's own: what to do about that.
        self.pc.uuids[str(desktop)] = 'their-own'
        self.assertEqual(self.refusal(folder=films).code, 'not_permanent')

    def test_a_folder_the_apps_account_cannot_read_says_who_and_where_to_fix_it(self):
        refused = self.refusal(said={'read': 'read Permission denied'})
        self.assertEqual(refused.code, 'unreadable')
        self.assertIn("The apps' account (1000:1000) cannot read", str(refused))
        self.assertIn('Permission denied', str(refused))
        self.assertIn('never changes the permissions of your folder', str(refused))
        self.assertIn('On the NAS', str(refused))

    def test_new_files_need_a_write_by_the_apps_account(self):
        found, asked = self.pc.check(new_files=True)
        self.assertTrue(found['new_files']['ok'])
        # No hard link is promised: the download is copied in, and needs room twice meanwhile.
        self.assertFalse(found['hardlinks'])
        note = found['new_files']['note']
        self.assertIn(f"downloaded to {self.pc.media / 'library' / 'downloads'} first", note)
        self.assertIn(f'then copied into {self.pc.films}', note)
        self.assertIn('needs room in both places', note)
        self.assertEqual([write for *_, write in asked], [False, True])

    def test_a_read_only_folder_is_still_used_but_takes_no_new_files(self):
        found, asked = self.pc.check(new_files=True, flags=os.ST_RDONLY)
        self.assertTrue(found['read_only'])
        self.assertEqual(found['new_files']['code'], 'read_only')
        self.assertIn('is read-only here (nas:/tank', found['new_files']['reason'])
        self.assertIn('Choose another folder for new films', found['new_files']['reason'])
        self.assertEqual([write for *_, write in asked], [False], 'no write is tried on a read-only mount')
        # Exported read-only by the NAS though mounted for writing: the write says so.
        found, _ = self.pc.check(new_files=True, said={'write': 'write Read-only file system'})
        self.assertEqual(found['new_files']['code'], 'read_only')
        with self.assertRaises(RuntimeError):
            existing_media.entry_for('movies', found, new_files=True)
        self.assertFalse(existing_media.entry_for('movies', found)['new_files'])

    def test_no_write_access_and_a_squashed_owner_are_told_apart(self):
        found, _ = self.pc.check(new_files=True, said={'write': 'write Permission denied'}, category='tv')
        self.assertEqual(found['new_files']['code'], 'no_write')
        self.assertIn('may read', found['new_files']['reason'])
        self.assertIn('choose another folder for new shows', found['new_files']['reason'])
        found, _ = self.pc.check(new_files=True, said={'write': 'owner 65534:65534'})
        self.assertEqual(found['new_files']['code'], 'owner')
        self.assertIn('belongs to 65534:65534', found['new_files']['reason'])

    def test_a_drive_from_windows_is_told_to_set_its_owner_when_mounted(self):
        # An exFAT drive through FUSE (NTFS through ntfs-3g mounts the same way, as fuseblk):
        # every file belongs to root, whoever wrote it. Neither "the NAS maps every account"
        # nor, for NTFS through the kernel's driver (files root's, 755), "add the account to
        # the folder's group" can work: the owner is set when it is mounted.
        self.pc.fstab.write_text(f'UUID=1 / ext4 defaults 0 1\nUUID=AB12 {self.pc.nas} ntfs nofail 0 0\n')
        for fstype in ('fuseblk', 'ntfs3', 'exfat', 'vfat'):
            self.pc.mounts[str(self.pc.nas)] = ('/dev/sdd1', fstype)
            for said, code in (('owner 0:0', 'owner'), ('write Permission denied', 'no_write')):
                found, _ = self.pc.check(new_files=True, said={'write': said})
                reason = found['new_files']['reason']
                self.assertEqual(found['new_files']['code'], code)
                self.assertNotIn('NAS', reason, fstype)
                self.assertNotIn('group', reason, fstype)
                self.assertIn('formatted for Windows', reason)
                self.assertIn('uid=1000,gid=1000  to its mount options', reason)
                self.assertIn('choose another folder for new films', reason)
            refused = self.refusal(said={'read': 'read Permission denied'})
            self.assertIn('uid=1000,gid=1000  to its mount options', str(refused))
        # A Linux drive keeps its own advice.
        self.pc.mounts[str(self.pc.nas)] = ('/dev/sdd1', 'ext4')
        found, _ = self.pc.check(new_files=True, said={'write': 'write Permission denied'})
        self.assertIn("add it to the folder's group", found['new_files']['reason'])
        # A closed folder of the person's on a drive of this PC (an Extra drive taken over
        # with its own modes, say) is the person's to open, and the words say how.
        refused = self.refusal(said={'read': 'read Permission denied'})
        self.assertIn(existing_media.FIX_LOCAL.format(uid=1000, gid=1000), str(refused))

    def test_the_systems_and_nekoservers_own_folders_are_never_media(self):
        for folder, code in (
            ('films', 'not_a_folder'),
            ('/etc', 'unsafe'),
            ('/', 'unsafe'),
            (self.pc.media / 'library' / 'movies', 'own'),
            (self.pc.top, 'own'),  # holds NekoServer's drives
            (self.pc.nas / 'nothing-here', 'not_a_folder'),
            (str(self.pc.films) + '\n/etc', 'not_a_folder'),
        ):
            self.assertEqual(self.refusal(folder=folder).code, code, folder)

    def test_a_link_is_checked_as_the_folder_it_names(self):
        link = self.pc.top / 'my-films'
        link.symlink_to(self.pc.films)
        self.assertEqual(self.pc.check(folder=link)[0]['path'], str(self.pc.films))
        (self.pc.top / 'to-etc').symlink_to('/etc')
        self.assertEqual(self.refusal(folder=self.pc.top / 'to-etc').code, 'unsafe')

    def test_a_drive_top_with_its_lost_and_found_folder_is_readable(self):
        # A music drive's top holds root's lost+found (mode 700), listed before "music": the
        # whole folder is still readable, not "read Permission denied".
        with tempfile.TemporaryDirectory() as d:
            top = Path(d)
            (top / 'lost+found').mkdir(mode=0o700)
            (top / 'music/abba').mkdir(parents=True)
            (top / 'music/abba/1.mp3').write_bytes(b'ID3')
            (top / 'zz-loop').symlink_to(top)  # a link back up is never followed
            if os.geteuid() == 0:
                os.chown(top / 'lost+found', 0, 0)
                user = (65534, 65534)  # the apps' account stands in: root may enter any folder
                for folder in (top, top / 'music', top / 'music/abba'):
                    os.chmod(folder, 0o755)
            else:
                (top / 'lost+found').chmod(0o000)
                user = (os.getuid(), os.getgid())
            self.assertEqual(existing_media.as_app(*user, top), '')
            # A folder the apps cannot open at all is still said.
            (top / 'music').chmod(0o000 if os.geteuid() else 0o700)
            (top / 'zz-loop').unlink()
            said = existing_media.as_app(*user, top / 'music')
            for folder in (top / 'music', top / 'lost+found'):
                folder.chmod(0o755)  # so the folder can be removed
            self.assertEqual(said, 'read Permission denied')

    @unittest.skipUnless(os.geteuid() == 0, 'switching to the apps\' account needs root')
    def test_the_apps_account_really_tries_and_leaves_the_folder_as_it_was(self):
        for folder in (self.pc.top, self.pc.nas):
            os.chmod(folder, 0o755)
        os.chmod(self.pc.films, 0o700)  # root's own: the apps' account may not enter
        self.assertTrue(existing_media.as_app(1000, 1000, self.pc.films).startswith('read '))
        os.chmod(self.pc.films, 0o755)
        for inside in self.pc.films.rglob('*'):
            os.chmod(inside, 0o755 if inside.is_dir() else 0o644)
        before = tree(self.pc.films)
        self.assertEqual(existing_media.as_app(1000, 1000, self.pc.films), '')
        # Readable, not writable: said as a write that was refused; nothing left behind.
        self.assertTrue(existing_media.as_app(1000, 1000, self.pc.films, write=True).startswith('write '))
        self.assertEqual(tree(self.pc.films), before)
        # Writable by the apps' account: its own test file is written and removed again.
        os.chown(self.pc.films, 1000, 1000)
        owned = tree(self.pc.films)
        self.assertEqual(existing_media.as_app(1000, 1000, self.pc.films, write=True), '')
        after = tree(self.pc.films)
        self.assertEqual(sorted(after), sorted(owned), 'no test file left')
        self.assertEqual(
            {path: seen[2:] for path, seen in after.items()}, {path: seen[2:] for path, seen in owned.items()}
        )


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.pc = Server(self)

    def test_the_choice_is_saved_in_the_groups_row_of_the_placement_table(self):
        changed = self.pc.chosen()
        self.assertEqual(
            changed['placement']['movies']['extra'],
            [
                {
                    'path': str(self.pc.films),
                    'holds': 'movies',
                    'use': 'in_place',
                    'new_files': False,
                    'mount': str(self.pc.nas),
                    'share': 'nas:/tank',
                    'fstype': 'nfs4',
                    'slot': 'movies',
                }
            ],
        )
        self.assertNotIn('placement', self.pc.config, 'the settings given are not changed')
        # The table is still one placement.py accepts, with every row it had.
        self.assertEqual(placement.table(changed)['movies']['data'], placement.table(self.pc.config)['movies']['data'])
        self.assertEqual(existing_media.extras(changed)[0]['path'], str(self.pc.films))
        self.assertEqual(existing_media.extras(self.pc.config), [])

    def test_a_kind_has_several_folders_each_under_a_slot_of_its_own(self):
        (self.pc.nas / 'shows').mkdir()
        self.pc.config = self.pc.chosen()
        found, _ = self.pc.check(folder=self.pc.nas / 'shows', new_files=True, category='tv')
        both = existing_media.with_choice(self.pc.config, existing_media.entry_for('tv', found, True))
        self.assertEqual([e['holds'] for e in existing_media.extras(both)], ['movies', 'tv'])
        (self.pc.nas / 'more-films').mkdir()
        found, _ = self.pc.check(folder=self.pc.nas / 'more-films')
        again = existing_media.with_choice(both, existing_media.entry_for('movies', found))
        # A second films folder does not take the first one's place: both stay.
        self.assertEqual(
            [(e['holds'], Path(e['path']).name, e['slot']) for e in existing_media.extras(again)],
            [('movies', 'films', 'movies'), ('tv', 'shows', 'tv'), ('movies', 'more-films', 'movies-2')],
        )
        self.assertEqual(
            [line.split()[1] for line in existing_media.fstab_lines(again)],
            [str(self.pc.media / 'library/existing' / name) for name in ('movies', 'tv', 'movies-2')],
        )
        # The same folder chosen again is changed where it is, under its own slot.
        found, _ = self.pc.check(folder=self.pc.nas / 'more-films', new_files=True)
        writable = existing_media.with_choice(again, existing_media.entry_for('movies', found, True))
        self.assertEqual(
            [(e['slot'], e['new_files']) for e in existing_media.extras(writable)],
            [('movies', False), ('tv', True), ('movies-2', True)],
        )
        self.assertEqual(existing_media.new_files_folder(writable, 'movies'), '/data/existing/movies-2')
        fewer = existing_media.without_choice(again, 'tv')
        self.assertEqual([e['holds'] for e in existing_media.extras(fewer)], ['movies', 'movies'])
        # Where new files go, as the apps see it: the existing folder only when chosen.
        self.assertEqual(existing_media.new_files_folder(again, 'tv'), '/data/existing/tv')
        self.assertEqual(existing_media.new_files_folder(again, 'movies'), '/data/movies')
        self.assertEqual(existing_media.new_files_folder(self.pc.config, 'music'), '/data/music')
        left_out = existing_media.not_backed_up(self.pc.config)
        self.assertEqual([row[:2] for row in left_out], [('movies', str(self.pc.films))])

    def folder(self, name):
        """Another folder of films on the share, checked and ready to be added."""
        (self.pc.nas / name).mkdir(exist_ok=True)
        return self.pc.check(folder=self.pc.nas / name)[0]

    def settings_of_0_51_3(self):
        """Settings as 0.51.3 saved them: films used in place, read-only, and a folder of
        their own for new films; no "slot" in either entry."""
        config = dict(self.pc.config)
        (self.pc.nas / 'new-films').mkdir()
        old = {'mount': str(self.pc.nas), 'share': 'nas:/tank', 'fstype': 'nfs4'}
        table = placement.table(config)
        table['movies']['extra'] = [
            {'path': str(self.pc.films), 'holds': 'movies', 'use': 'in_place', 'new_files': False, **old},
            {'path': str(self.pc.nas / 'new-films'), 'holds': 'movies', 'use': 'new_files', 'new_files': True, **old},
        ]
        config['placement'] = table
        return config

    def test_settings_saved_by_0_51_3_keep_their_folders_where_the_apps_have_them(self):
        config = self.settings_of_0_51_3()
        library = self.pc.media / 'library' / 'existing'
        # Read as 0.51.3 read them: the same mount points, the same paths in the apps.
        self.assertEqual([e['slot'] for e in existing_media.extras(config)], ['movies', 'movies-new'])
        self.assertEqual(
            [line.split()[1] for line in existing_media.fstab_lines(config)],
            [str(library / 'movies'), str(library / 'movies-new')],
        )
        self.assertEqual(existing_media.new_files_folder(config, 'movies'), '/data/existing/movies-new')
        self.assertEqual(
            [existing_media.library_name(e) for e in existing_media.extras(config)],
            ['Movies (your folder)', 'Movies (new, your folder)'],
        )
        # A third folder gets a slot of its own; the two keep theirs.
        more = existing_media.with_choice(config, existing_media.entry_for('movies', self.folder('old-films')))
        self.assertEqual([e['slot'] for e in existing_media.extras(more)], ['movies', 'movies-new', 'movies-2'])
        self.assertEqual(existing_media.library_name(existing_media.extras(more)[2]), 'Movies (your folder 2)')
        # A folder NekoServer made on an Extra drive is not "your folder".
        made = {**existing_media.extras(more)[2], 'made': 'd4'}
        self.assertEqual(existing_media.library_name(made), 'Movies (Extra drive d4)')
        self.assertEqual(
            existing_media.library_name({'holds': 'tv', 'slot': 'tv', 'made': 'd12'}), 'TV Shows (Extra drive d12)'
        )
        self.assertEqual(existing_media.new_files_folder(more, 'movies'), '/data/existing/movies-new')
        # Taking the first away moves no other folder: the apps' libraries stay valid.
        fewer = existing_media.without_choice(more, 'movies', 'movies')
        self.assertEqual([e['slot'] for e in existing_media.extras(fewer)], ['movies-new', 'movies-2'])
        self.assertEqual(
            [line.split()[1] for line in existing_media.fstab_lines(fewer)],
            [str(library / 'movies-new'), str(library / 'movies-2')],
        )
        # The next folder takes the first free slot (the kind's own again), never one in use.
        again = existing_media.with_choice(fewer, existing_media.entry_for('movies', self.folder('films-3')))
        self.assertEqual([e['slot'] for e in existing_media.extras(again)], ['movies-new', 'movies-2', 'movies'])

    def test_a_kind_has_at_most_the_folders_shared_json_says(self):
        cap = existing_media.SHARED['media_folders']['folders_per_kind']
        self.assertEqual(existing_media.FOLDERS_PER_KIND, cap)
        config = self.pc.config
        for number in range(cap):
            self.assertFalse(existing_media.is_full(config, 'movies'))
            config = existing_media.with_choice(config, existing_media.entry_for('movies', self.folder(f'f{number}')))
        self.assertTrue(existing_media.is_full(config, 'movies'))
        self.assertFalse(existing_media.is_full(config, 'tv'))
        self.assertEqual(len({e['slot'] for e in existing_media.extras(config)}), cap)
        one_too_many = existing_media.entry_for('movies', self.folder('one-too-many'))
        with self.assertRaises(RuntimeError) as caught:
            existing_media.with_choice(config, one_too_many)
        self.assertIn(f'more than {cap}', str(caught.exception))
        said = existing_media.full_words('movies')
        self.assertIn(f'{cap} folders connected already', said)
        self.assertIn('Take one away first', said)

    def test_a_slot_or_a_folder_given_twice_is_refused(self):
        config = existing_media.with_choice(self.pc.chosen(), existing_media.entry_for('movies', self.folder('more')))
        first, second = config['placement']['movies']['extra']
        for changed in (
            [first, {**second, 'slot': 'movies'}],  # one slot for two folders
            [first, {**second, 'path': first['path']}],  # one folder twice
            [first, {**second, 'slot': 'tv-2'}],  # another kind's
            [first, {**second, 'slot': '../movies'}],
            [first, {**second, 'slot': 'movies-0'}],
            [first, {**second, 'slot': 'movies-100'}],
        ):
            bad = existing_media.without_choice(config, 'movies')
            bad['placement']['movies']['extra'] = changed
            with self.assertRaises(RuntimeError, msg=changed):
                existing_media.extras(bad)
        for name in ('movies', 'movies-new', 'movies-2', 'movies-99'):
            self.assertTrue(existing_media.is_slot('movies', name), name)
        with self.assertRaises(RuntimeError):
            existing_media.mount_point(config, 'movies', 'in_place')

    def test_what_the_settings_file_says_is_not_trusted(self):
        good = self.pc.chosen()
        link = self.pc.top / 'link'
        link.symlink_to('/etc')

        def with_entry(**changes):
            bad = existing_media.without_choice(good, 'movies')
            bad['placement']['movies']['extra'] = [{**good['placement']['movies']['extra'][0], **changes}]
            return bad

        for changes in (
            {'path': '/etc/cron.d'},
            {'path': str(link)},  # not the real folder it names
            {'path': str(self.pc.films) + '/../../ssd'},
            {'path': str(self.pc.ssd / 'secrets')},
            {'path': 'films'},
            {'holds': 'music'},  # not this row's
            {'holds': 'photos'},
            {'use': 'copy'},
            {'new_files': 'yes'},
            {'mount': None},
        ):
            wrong = with_entry(**changes)
            with self.assertRaises(RuntimeError, msg=changes):
                existing_media.extras(wrong)
            with self.assertRaises(RuntimeError, msg=changes):
                existing_media.fstab_lines(wrong)
        twice = existing_media.without_choice(good, 'movies')
        twice['placement']['movies']['extra'] = good['placement']['movies']['extra'] * 2
        with self.assertRaises(RuntimeError):
            existing_media.extras(twice)

    def test_the_mount_point_is_under_the_groups_own_drive(self):
        self.assertEqual(
            existing_media.mount_point(self.pc.config, 'tv'), self.pc.media / 'library' / 'existing' / 'tv'
        )
        self.assertEqual(
            existing_media.mount_point(self.pc.config, 'music'), self.pc.ssd / 'library' / 'existing' / 'music'
        )
        self.assertEqual(existing_media.container_path('movies'), '/data/existing/movies')
        # A link planted where the mount point goes cannot lead it elsewhere.
        (self.pc.media / 'library' / 'existing').mkdir()
        (self.pc.media / 'library' / 'existing' / 'movies').symlink_to('/etc')
        with self.assertRaises(RuntimeError):
            existing_media.mount_point(self.pc.config, 'movies')


class MountTests(unittest.TestCase):
    def setUp(self):
        self.pc = Server(self)
        self.ran = []
        self.busy = set()  # mount points an app holds open: umount fails there
        self.written = set()  # ... and those an app is writing a file in: not made read-only either

    def run_tool(self, argv, timeout):
        self.ran.append(argv)
        if argv[0] == 'mount' and '-o' not in argv:
            self.pc.bound[argv[-1]] = '77'
        if argv[:2] == ['mount', '-o'] and argv[2].endswith(',ro') and argv[-1] in self.written:
            raise RuntimeError('mount failed: mount point is busy')
        if argv[0] == 'umount':
            if argv[-1] in self.busy:
                raise RuntimeError('umount failed: target is busy')
            self.pc.bound.pop(argv[-1], None)
            self.pc.bound_from.pop(argv[-1], None)

    def use(self, config, permanent=()):
        how = self.pc.how()
        return existing_media.use_in_place(
            config, permanent, run=self.run_tool, fstab=self.pc.fstab, log=lambda line: None, **how
        )

    def test_the_line_binds_read_only_and_waits_for_the_share(self):
        point = self.pc.media / 'library' / 'existing' / 'movies'
        (line,) = existing_media.fstab_lines(self.pc.chosen())
        fields = line.split()
        self.assertEqual(fields[:3], [str(self.pc.films), str(point), 'none'])
        options = fields[3].split(',')
        self.assertEqual(options[:3], ['bind', 'ro', 'nofail'])
        self.assertIn(f'x-systemd.requires-mounts-for={self.pc.films}', options)
        self.assertIn(f'x-systemd.requires-mounts-for={self.pc.media}', options)
        # New files go there: writable, and only then.
        (line,) = existing_media.fstab_lines(self.pc.chosen(new_files=True))
        self.assertEqual(line.split()[3].split(',')[:3], ['bind', 'rw', 'nofail'])

    def test_a_folder_with_a_space_in_its_name(self):
        spaced = self.pc.nas / 'TV Shows'
        spaced.mkdir()
        found, _ = self.pc.check(folder=spaced, category='tv')
        config = existing_media.with_choice(self.pc.config, existing_media.entry_for('tv', found))
        (line,) = existing_media.fstab_lines(config)
        self.assertEqual(len(line.split()), 6)
        self.assertEqual(existing_media.unescaped(line.split()[0]), str(spaced))
        self.assertEqual(existing_media.fstab_mounts(line)[str(self.pc.media / 'library/existing/tv')], str(spaced))

    def test_setup_mounts_it_now_and_at_every_start_and_touches_nothing_of_the_persons(self):
        config = self.pc.chosen()
        before = tree(self.pc.films)
        earlier = self.pc.fstab.read_text()
        rows = self.use(config)
        point = self.pc.media / 'library' / 'existing' / 'movies'
        mounted = {
            'holds': 'movies',
            'use': 'in_place',
            'slot': 'movies',
            'path': str(self.pc.films),
            'mounted': True,
            'reason': None,
        }
        self.assertEqual(rows, [mounted])
        self.assertEqual(self.ran, [['systemctl', 'daemon-reload'], ['mount', str(point)]])
        written = self.pc.fstab.read_text()
        self.assertTrue(written.startswith(earlier), 'the lines that were there stay, in order')
        self.assertEqual(
            written[len(earlier) :].splitlines(),
            [existing_media.BEGIN, *existing_media.fstab_lines(config), existing_media.END],
        )
        # The mount point is root's and closed: nothing can be written into the bare folder.
        self.assertEqual(point.stat().st_mode & 0o777, 0o500)
        self.assertEqual(list(point.iterdir()), [])
        # Nothing of the person's was copied, moved, renamed, chowned or chmodded.
        self.assertEqual(tree(self.pc.films), before)
        self.assertEqual(sorted(p.name for p in (self.pc.media / 'library' / 'movies').iterdir()), [])
        # Run again: nothing to write; an option that changed is applied to the mount.
        self.ran.clear()
        self.use(config)
        self.assertEqual(self.ran, [['mount', '-o', 'remount,bind,ro', str(point)]])
        self.assertEqual(self.pc.fstab.read_text(), written)
        self.ran.clear()
        self.use(self.pc.chosen(new_files=True))
        self.assertEqual(self.ran, [['systemctl', 'daemon-reload'], ['mount', '-o', 'remount,bind,rw', str(point)]])
        # The choice taken back: the block goes, the other lines stay.
        self.use(self.pc.config)
        self.assertEqual(self.pc.fstab.read_text(), earlier)

    def test_a_changed_folder_replaces_the_one_connected_before(self):
        """With the folder changed, setup disconnects the old folder and connects the new one,
        not just remounts the mount point with new options: otherwise the folder chosen before
        stays in the library while the settings and the checks name the new one, and imports
        reach the wrong one."""
        config = self.pc.chosen()
        self.use(config)
        point = str(self.pc.media / 'library' / 'existing' / 'movies')
        self.pc.bound_from[point] = str(self.pc.nas / 'old films')  # what is really bound there
        # The check no longer calls it ready because something is mounted there.
        (row,) = existing_media.available(config, **self.pc.how())
        self.assertFalse(row['ready'])
        self.assertIn('the folder chosen before is still connected', row['reason'])
        how = self.pc.how()
        with self.assertRaises(existing_media.Away):
            existing_media.guard(config, 'movies', **how)
        # Setup disconnects the old folder and connects the new one.
        self.ran.clear()
        (row,) = self.use(config)
        self.assertEqual(self.ran, [['umount', point], ['mount', point]])
        self.assertTrue(row['mounted'])
        self.assertTrue(existing_media.available(config, **self.pc.how())[0]['ready'])
        # An app holds the old one open: it is left, said, and nothing counts as connected.
        self.pc.bound_from[point] = str(self.pc.nas / 'old films')
        self.busy.add(point)
        self.ran.clear()
        (row,) = self.use(config)
        self.assertEqual(self.ran, [['umount', point], ['mount', '-o', 'remount,bind,ro', point]])
        self.assertFalse(row['mounted'])
        self.assertIn('Restart the server, then run setup again', row['reason'])

    def test_a_folder_that_stays_connected_is_closed_to_new_files(self):
        """A folder that took new files, replaced or taken back while an app holds it open,
        stays connected but is remounted read-only, so the apps cannot keep saving into it.
        "Nothing new is written there" is said only when the mount really is read-only."""
        point = str(self.pc.media / 'library' / 'existing' / 'movies')
        said = []

        def use(config):
            how = self.pc.how()
            return existing_media.use_in_place(config, run=self.run_tool, fstab=self.pc.fstab, log=said.append, **how)

        closed = ['mount', '-o', 'remount,bind,ro', point]
        use(self.pc.chosen(new_files=True))
        self.pc.bound_from[point] = str(self.pc.nas / 'old films')  # the folder was changed since
        self.busy.add(point)
        self.ran.clear()
        (row,) = use(self.pc.chosen())
        self.assertEqual(self.ran[-2:], [['umount', point], closed])
        self.assertIn(
            'is still connected to the library, because an app has a file in it open. Nothing new is written there.',
            row['reason'],
        )
        # Taken back instead: the same.
        self.ran.clear()
        use(self.pc.config)
        self.assertEqual(self.ran[-2:], [['umount', point], closed])
        self.assertIn('has a file in it open. Nothing new is written there. Restart the server', said[-1])
        # An app is writing a file there this moment: said as it is, never promised.
        use(self.pc.chosen(new_files=True))
        self.written.add(point)
        (row,) = use(self.pc.chosen())
        self.assertNotIn('Nothing new is written there', row['reason'])
        self.assertIn('until the restart, new files may still be saved in it', row['reason'])
        # The check says what the mount itself says, not what was hoped.
        for writable, words in ((True, 'new files may still be saved in it'), (False, 'Nothing new is written there.')):
            with mock.patch.object(existing_media, 'takes_new_files', return_value=writable):
                (state,) = existing_media.available(self.pc.chosen(), **self.pc.how())
            self.assertFalse(state['ready'])
            self.assertIn(words, state['reason'])

    def test_a_folder_taken_back_is_disconnected(self):
        config = self.pc.chosen()
        self.use(config)
        point = str(self.pc.media / 'library' / 'existing' / 'movies')
        self.ran.clear()
        self.use(self.pc.config)
        self.assertIn(['umount', point], self.ran)
        self.assertNotIn(point, self.pc.bound)

    def test_a_block_without_its_end_line_stops_before_any_line_is_lost(self):
        mine = 'UUID=7 /mnt/my-backups ext4 defaults 0 2'
        broken = '\n'.join(['UUID=1 / ext4 defaults 0 1', existing_media.BEGIN, 'old line', mine]) + '\n'
        self.pc.fstab.write_text(broken)
        chosen = self.pc.chosen()
        with self.assertRaisesRegex(RuntimeError, 'did not change the file'):
            self.use(chosen)
        self.assertEqual(self.pc.fstab.read_text(), broken, "the person's own mount is still there")
        self.assertEqual(self.ran, [])

    def test_a_share_made_permanent_is_added_once_outside_the_block(self):
        self.pc.fstab.write_text('UUID=1 / ext4 defaults 0 1\n')
        found, _ = self.pc.check()
        config = existing_media.with_choice(self.pc.config, existing_media.entry_for('movies', found))
        for _ in range(2):
            self.use(config, [found['add_to_fstab']])
        lines = self.pc.fstab.read_text().splitlines()
        self.assertEqual(lines.count(found['add_to_fstab']), 1)
        self.assertLess(lines.index(found['add_to_fstab']), lines.index(existing_media.BEGIN))
        self.use(self.pc.config)
        self.assertIn(found['add_to_fstab'], self.pc.fstab.read_text(), 'the share stays mounted at start')

    def test_a_share_that_is_away_is_not_mounted_and_nothing_is_written_in_its_place(self):
        config = self.pc.chosen(new_files=True)
        del self.pc.mounts[str(self.pc.nas)]  # the NAS is off: its folder is the bare one
        rows = self.use(config)
        self.assertIs(rows[0]['mounted'], False)
        self.assertIn('are not there now (nas:/tank is not connected)', rows[0]['reason'])
        self.assertNotIn(['mount', str(self.pc.media / 'library/existing/movies')], self.ran)
        # Another share mounted at the same place is not the one that was chosen either.
        self.pc.mounts[str(self.pc.nas)] = ('other:/films', 'nfs4')
        self.assertFalse(self.use(config)[0]['mounted'])
        (state,) = existing_media.available(config, **self.pc.how())
        self.assertFalse(state['ready'])
        how = self.pc.how()
        with self.assertRaises(Away):
            existing_media.guard(config, 'movies', **how)
        existing_media.guard(config, 'tv', **self.pc.how())  # no existing folder for shows

    def test_a_local_drive_given_another_device_name_is_still_there(self):
        # /etc/fstab mounts it by UUID; the next start may call /dev/sdd1 /dev/sde1.
        self.pc.fstab.write_text(f'UUID=1 / ext4 defaults 0 1\nUUID=2 {self.pc.nas} ext4 nofail 0 0\n')
        self.pc.mounts[str(self.pc.nas)] = ('/dev/sdd1', 'ext4')
        config = self.pc.chosen()
        self.pc.mounts[str(self.pc.nas)] = ('/dev/sde1', 'ext4')
        self.assertIs(self.use(config)[0]['mounted'], True)
        (state,) = existing_media.available(config, **self.pc.how())
        self.assertTrue(state['ready'], state.get('reason'))

    def test_a_share_that_does_not_answer_is_away_and_never_looked_at_here(self):
        config = self.pc.chosen()
        self.use(config)
        looked = []
        with (
            mock.patch.object(existing_media, 'folder_answers', return_value=False),
            mock.patch.object(existing_media.os.path, 'isdir', side_effect=looked.append),
            mock.patch.object(existing_media.Path, 'is_dir', side_effect=lambda *a: looked.append(a)),
        ):
            (state,) = existing_media.available(config, **self.pc.how())
            rows = self.use(config)
        self.assertFalse(state['ready'])
        self.assertIn('are not there now (nas:/tank is not connected)', state['reason'])
        self.assertFalse(rows[0]['mounted'])
        self.assertEqual(looked, [], 'nothing of the share, or of the folder it is bound to, is looked at')

    def test_a_look_that_does_not_end_is_given_up_and_its_child_is_not_waited_for(self):
        import neko_common

        class Stuck:
            killed = False

            def poll(self):
                return None

            def kill(self):
                Stuck.killed = True

        clock = iter(range(100))
        got = neko_common.answered_within(['x'], 15, start=lambda *a, **k: Stuck(), now=lambda: next(clock), sleep=id)
        self.assertIsNone(got)
        self.assertTrue(Stuck.killed)
        self.assertTrue(neko_common.folder_answers(self.pc.films))
        self.assertFalse(neko_common.folder_answers(self.pc.films / 'not-there'))

    def test_a_saved_folder_whose_share_does_not_answer_is_still_listed_by_its_words(self):
        config = self.pc.chosen()
        with mock.patch.object(existing_media, 'real_path', return_value=None):
            (entry,) = existing_media.extras(config)
            self.assertEqual(entry['path'], str(self.pc.films))
            # Its words are still checked: a path that leaves its folder is refused.
            config['placement']['movies']['extra'][0]['path'] = str(self.pc.films) + '/../../ssd'
            with self.assertRaises(RuntimeError):
                existing_media.extras(config)
        import neko_common

        self.assertEqual(neko_common.real_path(self.pc.films), os.path.realpath(self.pc.films))

    def test_only_a_path_on_a_share_is_asked_aside_and_its_answer_is_kept(self):
        import neko_common

        table = self.pc.top / 'mountinfo'
        table.write_text(
            '22 1 8:1 / / rw - ext4 /dev/sda1 rw\n'
            '40 22 0:50 / /mnt/my\\040tank rw - nfs4 nas:/tank rw\n'
            '41 22 0:51 / /mnt/auto rw - autofs systemd-1 rw\n'
        )
        self.assertEqual(neko_common.network_mounts(table), ['/mnt/my tank', '/mnt/auto'])
        self.assertTrue(neko_common.on_a_share('/mnt/my tank/films', table))
        self.assertTrue(neko_common.on_a_share('/mnt/auto', table))
        self.assertFalse(neko_common.on_a_share('/mnt/my tanker', table))
        self.assertTrue(neko_common.on_a_share('/x', self.pc.top / 'no-such-table'))  # can't be told: aside
        asked = []

        def ask(argv, seconds):
            asked.append(argv)
            return None  # the share does not answer

        self.addCleanup(neko_common._ASKED.clear)
        neko_common._ASKED.clear()
        local = neko_common.real_path(self.pc.films, table=table, ask=ask)
        self.assertEqual((local, asked), (os.path.realpath(self.pc.films), []), 'a folder of this PC: no child')
        self.assertIsNone(neko_common.real_path('/mnt/my tank/films', table=table, ask=ask))
        self.assertIsNone(neko_common.real_path('/mnt/my tank/films', table=table, ask=ask))
        self.assertEqual(len(asked), 1, 'away: not asked again at once')
        got = neko_common.real_path('/mnt/my tank/music', table=table, ask=lambda argv, s: (0, '/mnt/tank2\n'))
        self.assertEqual(got, '/mnt/tank2')
        self.assertEqual(neko_common.real_path('/mnt/my tank/music', table=table, ask=ask), got, 'kept for the run')
        self.assertEqual(len(asked), 1)
        self.assertFalse(neko_common.folder_answers('/mnt/my tank/films', table=table), 'still away')

    def test_ready_only_when_the_share_is_there_and_bound_into_the_library(self):
        config = self.pc.chosen()
        (state,) = existing_media.available(config, **self.pc.how())
        self.assertEqual((state['ready'], state['container']), (False, '/data/existing/movies'))
        self.assertIn('not connected to the library yet', state['reason'])
        self.use(config)
        (state,) = existing_media.available(config, **self.pc.how())
        self.assertEqual((state['ready'], state['reason']), (True, None))
        existing_media.guard(config, 'movies', **self.pc.how())


SCAN_ALL = '/Library/Refresh'


class Jellyfin:
    """Jellyfin's library API, as far as it is used."""

    def __init__(self, libraries=()):
        self.libraries, self.calls = list(libraries), []

    def call(self, endpoint, method='GET', payload=None):
        self.calls.append((method, endpoint))
        if method == 'GET':
            return self.libraries
        if endpoint == SCAN_ALL:
            return {}
        query = {name: values[0] for name, values in urllib.parse.parse_qs(endpoint.split('?')[1]).items()}
        made = {'Name': query['name'], 'Locations': [query['paths']], 'ItemId': '9'}
        self.libraries.append({**made, 'CollectionType': query['collectionType']})
        return {}


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.pc = Server(self)
        self.config = self.pc.chosen()
        self.pc.bound[str(self.pc.media / 'library/existing/movies')] = '77'

    def libraries(self, client, apply=True, config=None):
        return existing_media.jellyfin_libraries(client, config or self.config, apply, **self.pc.how())

    def test_jellyfin_gets_a_library_at_the_folder_as_it_sees_it(self):
        ours = {'Name': 'Movies', 'Locations': ['/data/movies'], 'CollectionType': 'movies', 'ItemId': '1'}
        client = Jellyfin([ours])
        self.assertEqual(self.libraries(client), [{'check': 'jellyfin:existing:movies', 'status': 'pass'}])
        # Added without a scan, which would hold up the next one; scanned after.
        posted, scan = [endpoint for method, endpoint in client.calls if method == 'POST']
        self.assertIn('refreshLibrary=false', posted)
        self.assertEqual(scan, SCAN_ALL)
        self.assertIn('paths=%2Fdata%2Fexisting%2Fmovies', posted)
        self.assertIn('collectionType=movies', posted)
        self.assertIn('name=Movies+%28your+folder%29', posted)
        # NekoServer's own library is as it was, and still found by its own check.
        self.assertEqual(media_libraries.matching(client.libraries, 'movies', 'Movies', 'movies'), ours)
        # Run again: there already, nothing made twice.
        client.calls.clear()
        self.assertEqual(self.libraries(client)[0]['status'], 'pass')
        self.assertEqual({method for method, _ in client.calls}, {'GET'})

    def test_a_library_jellyfin_adds_slowly_is_waited_for(self):
        class Slow(Jellyfin):
            def call(self, endpoint, method='GET', payload=None):
                super().call(endpoint, method, payload)
                if method == 'POST' and endpoint != SCAN_ALL:
                    raise media_libraries.AppUnavailable('jellyfin')  # it goes on adding it
                return self.libraries

        self.assertEqual(self.libraries(Slow()), [{'check': 'jellyfin:existing:movies', 'status': 'pass'}])

    def test_a_library_jellyfin_does_not_keep_is_not_passed(self):
        class Forgets(Jellyfin):
            def call(self, endpoint, method='GET', payload=None):
                return [] if endpoint == '/Library/VirtualFolders' else None

        (row,) = self.libraries(Forgets())
        self.assertEqual((row['status'], row['reason']), ('fail', existing_media.API_FAILED))
        (row,) = self.libraries(Forgets(), apply=False)
        self.assertEqual((row['status'], row['reason']), ('needs_setup', media_libraries.LIBRARY_NOT_MADE))

    def test_the_folder_in_a_library_of_another_kind_is_not_passed(self):
        """A library of the wrong kind (the films folder in a music library) does not pass on
        its path alone."""
        for kind, said in (('music', 'which is for music, not for films'), (None, 'which is for mixed content')):
            mine = {'Name': 'Mine', 'Locations': ['/data/existing/movies/'], 'CollectionType': kind, 'ItemId': '4'}
            client = Jellyfin([mine])
            (row,) = self.libraries(client)
            self.assertEqual(row['status'], 'needs_setup', kind)
            self.assertIn(said, row['reason'])
            self.assertIn('remove "Mine" (this deletes no files)', row['reason'])
            self.assertEqual(client.libraries, [mine])  # theirs: left as it is
        # Of the right kind (the person's own library for films): passed as before.
        client = Jellyfin([{**mine, 'CollectionType': 'movies'}])
        self.assertEqual(self.libraries(client), [{'check': 'jellyfin:existing:movies', 'status': 'pass'}])

    def test_a_library_left_from_a_folder_taken_back_is_said(self):
        """The folder taken back (or copied into the library instead) after Jellyfin got its
        library: setup disconnects the folder, and says that Jellyfin still lists its films,
        none of which play."""
        client = Jellyfin()
        self.assertEqual(self.libraries(client), [{'check': 'jellyfin:existing:movies', 'status': 'pass'}])
        taken_back = existing_media.without_choice(self.config, 'movies')
        client.calls.clear()
        (row,) = self.libraries(client, config=taken_back)
        self.assertEqual((row['check'], row['status']), ('jellyfin:existing:movies', 'needs_setup'))
        self.assertIn('Jellyfin still has the library "Movies (your folder)"', row['reason'])
        self.assertIn('remove "Movies (your folder)" (this deletes no files)', row['reason'])
        self.assertEqual(len(client.libraries), 1)  # the library is the person's to remove
        self.assertEqual({method for method, _ in client.calls}, {'GET'})
        # Removed in Jellyfin: nothing left to say. A library elsewhere is nobody's business.
        client.libraries[:] = [{'Name': 'Mine', 'Locations': ['/data/movies', '/media/films'], 'ItemId': '2'}]
        self.assertEqual(self.libraries(client, config=taken_back), [])

    def test_an_empty_library_nekoserver_made_is_removed_and_one_with_films_is_kept(self):
        """A folder made on an Extra drive and taken away again leaves no empty library in
        Jellyfin for the person to remove: a library that lists nothing holds nothing watched,
        so setup removes it."""

        class Counting(Jellyfin):
            listed = 0

            def call(self, endpoint, method='GET', payload=None):
                if endpoint.startswith('/Items?'):
                    self.calls.append((method, endpoint))
                    return {'Items': [], 'TotalRecordCount': self.listed}
                if method == 'DELETE':
                    self.calls.append((method, endpoint))
                    name = urllib.parse.parse_qs(endpoint.split('?')[1])['name'][0]
                    self.libraries[:] = [x for x in self.libraries if x['Name'] != name]
                    return {}
                return super().call(endpoint, method, payload)

        taken_back = existing_media.without_choice(self.config, 'movies')
        client = Counting()
        self.libraries(client)
        self.assertEqual(self.libraries(client, config=taken_back), [])
        self.assertEqual(client.libraries, [])
        self.assertIn(('DELETE', '/Library/VirtualFolders?name=Movies+%28your+folder%29'), client.calls)
        # So is the library of a folder made on an Extra drive, under its own name.
        on_drive = {'Name': 'Movies (Extra drive d4)', 'Locations': ['/data/existing/movies/'], 'ItemId': '9'}
        client = Counting([on_drive])
        self.assertEqual(self.libraries(client, config=taken_back), [])
        self.assertEqual(client.libraries, [])
        # With films in it, a look without apply, a library of another name, or one with a
        # second folder: kept and said, as before.
        ours = {'Name': 'Movies (your folder)', 'Locations': ['/data/existing/movies'], 'ItemId': '9'}
        for library, listed, apply in (
            (ours, 3, True),
            (ours, 0, False),
            ({**ours, 'Name': 'Mine'}, 0, True),
            ({**ours, 'Locations': ['/data/existing/movies', '/media/films']}, 0, True),
            ({**ours, 'ItemId': None}, 0, True),
        ):
            client = Counting([dict(library)])
            client.listed = listed
            (row,) = self.libraries(client, apply=apply, config=taken_back)
            self.assertEqual(row['status'], 'needs_setup', library)
            self.assertEqual(len(client.libraries), 1, library)
            self.assertNotIn('DELETE', {method for method, _ in client.calls})

    def test_the_library_step_is_reached_once_every_folder_is_taken_back(self):
        import existing_page

        taken_back = existing_media.without_choice(self.config, 'movies')
        self.assertIsNone(existing_page.libraries(taken_back))  # never asked: nothing to look for
        taken_back[existing_page.ANSWERED] = ['movies']
        client = Jellyfin([{'Name': 'Movies (your folder)', 'Locations': ['/data/existing/movies'], 'ItemId': '9'}])
        (row,) = existing_page.libraries(taken_back, apply=True)(client)
        self.assertEqual(row['status'], 'needs_setup')

    def test_a_preview_and_a_share_that_is_away_make_nothing(self):
        client = Jellyfin()
        self.assertEqual(self.libraries(client, apply=False)[0]['status'], 'needs_setup')
        del self.pc.mounts[str(self.pc.nas)]
        (row,) = self.libraries(client)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('are not there now', row['reason'])
        self.assertEqual(client.libraries, [])
        self.assertNotIn('POST', [method for method, _ in client.calls])

    def test_a_library_of_that_name_for_another_folder_is_left_alone(self):
        client = Jellyfin([{'Name': 'movies (your folder)', 'Locations': ['/somewhere'], 'ItemId': '3'}])
        (row,) = self.libraries(client)
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('already has a library called', row['reason'])
        self.assertEqual(len(client.libraries), 1)

    def test_navidrome_gets_a_second_music_folder(self):
        (self.pc.nas / 'music').mkdir()
        found, _ = self.pc.check(folder=self.pc.nas / 'music', category='music')
        config = existing_media.with_choice(self.config, existing_media.entry_for('music', found))
        self.pc.bound[str(self.pc.ssd / 'library/existing/music')] = '78'
        have, calls = [{'id': 1, 'name': 'Music Library', 'path': '/music'}], []

        def call(method, endpoint, payload):
            calls.append((method, endpoint, payload))
            if method == 'POST':
                have.append({'id': 2, **payload})
            return have

        rows = existing_media.navidrome_library(call, config, True, **self.pc.how())
        self.assertEqual(rows, [{'check': 'navidrome:existing:music', 'status': 'pass'}])
        self.assertIn(('POST', '/api/library', {'name': 'Music (your folder)', 'path': '/data/existing/music'}), calls)
        calls.clear()
        existing_media.navidrome_library(call, config, True, **self.pc.how())
        self.assertEqual([method for method, *_ in calls], ['GET'])
        # No music folder chosen: Navidrome is not asked anything.
        self.assertEqual(existing_media.navidrome_library(call, self.config, True, **self.pc.how()), [])

        # A Navidrome too old for a second folder: a step left, said plainly.
        def old(method, endpoint, payload):
            raise LookupError('404')

        (row,) = existing_media.navidrome_library(old, config, True, **self.pc.how())
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('0.58', row['reason'])

    def test_the_apps_compose_files_mount_the_place_the_folders_are_bound_to(self):
        for app, drive in (('jellyfin', 'MEDIA'), ('navidrome', 'MUSIC')):
            text = (ROOT / 'compose' / f'{app}.yaml').read_text()
            block = text[text.index('      - type: bind') :]
            self.assertIn(f'        source: "${{NEKO_{drive}}}/library/existing"\n', block, app)
            self.assertIn('        target: /data/existing\n', block, app)
            self.assertIn('        read_only: true\n', block, app)
            # A share that comes back after the app started is seen without a restart.
            self.assertIn('          propagation: rslave\n', block, app)


class CopyTests(unittest.TestCase):
    def setUp(self):
        self.pc = Server(self)

    def preview(self, free=10**10):
        return existing_media.copy_preview(
            self.pc.config,
            'movies',
            str(self.pc.films),
            find=self.pc.find,
            kind=self.pc.kind,
            fstab=self.pc.fstab,
            usage=lambda root: SimpleNamespace(free=free, total=0),
        )

    def test_the_preview_says_size_room_and_conflicts_and_copies_nothing(self):
        library = self.pc.media / 'library' / 'movies'
        (library / 'Brazil (1985)').mkdir()
        (library / 'Brazil (1985)' / 'Brazil.mkv').write_bytes(b'another cut')
        before, had = tree(self.pc.films), tree(library)
        shown = self.preview()
        self.assertEqual((shown['files'], shown['bytes']), (1, 400))
        self.assertEqual(shown['conflicts'], ['Brazil (1985)/Brazil.mkv'])
        self.assertEqual((shown['source'], shown['destination']), (str(self.pc.films), str(library)))
        self.assertEqual((shown['free'], shown['fits'], shown['source_kept']), (10**10, True, True))
        self.assertEqual((tree(self.pc.films), tree(library)), (before, had), 'a preview writes nothing')
        # Too little room is said in the preview, not found out half-way.
        self.assertFalse(self.preview(free=399)['fits'])
        # The drive keeps 5 GB (or 5% of it) free for downloads, imports and streaming.
        self.assertFalse(self.preview(free=5 * 1024**3 + 399)['fits'])
        self.assertTrue(self.preview(free=5 * 1024**3 + 400)['fits'])
        # What goes into the source list for source_import (which keeps the source).
        self.assertEqual(
            shown['entry'],
            {'type': 'remote', 'category': 'movies', 'copy_to_library': True, 'mounted_path': str(self.pc.films)},
        )
        self.assertEqual(source_import.configured_folder(shown['entry']), self.pc.films)

    def test_a_share_that_is_away_is_refused_before_any_preview(self):
        del self.pc.mounts[str(self.pc.nas)]
        with self.assertRaises(Refused) as caught:
            self.preview()
        self.assertEqual(caught.exception.code, 'not_mounted')


class ImportReadbackTests(unittest.TestCase):
    """The import's check of its copy reads the drive, not Linux's memory."""

    def test_the_copy_is_read_back_from_the_drive(self):
        """The copy is dropped from Linux's memory before it is read back, as
        neko_common.copy_checked_into does: read from memory, a drive that did not keep the
        bytes would pass, and the originals could then be deleted."""
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / 'film.mkv', Path(tmp) / 'copy.mkv'
            src.write_bytes(b'a film' * 1000)
            reader = os.open(src, os.O_RDONLY)
            writer = os.open(dst, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            dropped, real = [], os.posix_fadvise

            def noted(fd, offset, length, advice):
                """posix_fadvise as it is, each call written down."""
                dropped.append((fd, offset, length, advice))
                return real(fd, offset, length, advice)

            try:
                with mock.patch.object(source_import.os, 'posix_fadvise', side_effect=noted):
                    source_import.copy_into(reader, writer, os.fstat(reader))
            finally:
                os.close(reader)
                os.close(writer)
            self.assertIn((writer, 0, 0, os.POSIX_FADV_DONTNEED), dropped)
            self.assertEqual(dst.read_bytes(), src.read_bytes())


class NewFilesTests(unittest.TestCase):
    """ "Save new ones here too": the place new films, shows and music are saved."""

    def setUp(self):
        self.pc = Server(self)
        self.new = self.pc.nas / 'new-films'
        self.new.mkdir()

    def both(self):
        """The films used in place (read-only), and a folder of its own for the new ones."""
        config = self.pc.chosen()
        found, _ = self.pc.check(folder=self.new, new_files=True)
        entry = existing_media.entry_for('movies', found, use=existing_media.NEW)
        return existing_media.with_choice(config, entry)

    def test_a_read_only_folder_is_kept_and_new_files_get_a_folder_of_their_own(self):
        config = self.both()
        self.assertEqual(
            [(e['use'], Path(e['path']).name, e['new_files']) for e in existing_media.extras(config)],
            [('in_place', 'films', False), ('new_files', 'new-films', True)],
        )
        # The apps are given the folder for new files; the films' own stays read-only.
        self.assertEqual(existing_media.new_files_folder(config, 'movies'), '/data/existing/movies-new')
        self.assertEqual(existing_media.new_files_folder(config, 'tv'), '/data/tv')
        library = self.pc.media / 'library' / 'existing'
        first, second = (line.split() for line in existing_media.fstab_lines(config))
        self.assertEqual((first[1], first[3].split(',')[1]), (str(library / 'movies'), 'ro'))
        self.assertEqual((second[:2], second[3].split(',')[1]), ([str(self.new), str(library / 'movies-new')], 'rw'))

    def test_there_is_one_place_for_new_files(self):
        config = self.both()
        # The films' folder made writable after all: it takes the new files. The folder
        # that took only the new ones stays connected, used where it is and read-only, under
        # its own slot, so the films in it stay in the library.
        self.assertEqual(existing_media.download_only(config, 'movies')['path'], str(self.new))
        again = self.pc.chosen(new_files=True)['placement']['movies']['extra'][0]
        one = existing_media.with_choice(config, again)
        self.assertEqual(
            [(e['use'], e['new_files'], e['slot']) for e in existing_media.extras(one)],
            [('in_place', True, 'movies'), ('in_place', False, 'movies-new')],
        )
        self.assertIsNone(existing_media.download_only(one, 'movies'))
        self.assertEqual(existing_media.new_files_folder(one, 'movies'), '/data/existing/movies')
        library = self.pc.media / 'library' / 'existing'
        self.assertIn(f'{self.new} {library / "movies-new"} none bind,ro,nofail', existing_media.fstab_lines(one)[1])
        said = existing_media.stays_words(existing_media.download_only(config, 'movies'))
        self.assertIn('stays connected, used where it is (read-only)', said)
        self.assertIn('the films in it stay in your library', said)
        # And back: a folder of their own takes them from the films' folder, in its place.
        found, _ = self.pc.check(folder=self.new, new_files=True)
        back = existing_media.with_choice(one, existing_media.entry_for('movies', found, use=existing_media.NEW))
        self.assertEqual(
            [(e['use'], e['new_files'], e['slot']) for e in existing_media.extras(back)],
            [('in_place', False, 'movies'), ('new_files', True, 'movies-new')],
        )
        # New files to the library: both stay connected, read-only.
        library_only = existing_media.without_new_files(back, 'movies')
        self.assertEqual(
            [(e['use'], e['new_files'], e['slot']) for e in existing_media.extras(library_only)],
            [('in_place', False, 'movies'), ('in_place', False, 'movies-new')],
        )
        self.assertEqual(existing_media.new_files_folder(library_only, 'movies'), '/data/movies')
        only = existing_media.without_choice(back, 'movies', 'movies-new')
        self.assertEqual([e['use'] for e in existing_media.extras(only)], ['in_place'])
        self.assertEqual(existing_media.new_files_folder(only, 'movies'), '/data/movies')

    def test_a_folder_that_cannot_be_written_never_becomes_the_place_for_new_files(self):
        found, _ = self.pc.check(folder=self.new, new_files=True, flags=os.ST_RDONLY)
        with self.assertRaises(RuntimeError):
            existing_media.entry_for('movies', found, use=existing_media.NEW)
        found, _ = self.pc.check(folder=self.new)  # not even tried
        with self.assertRaises(RuntimeError):
            existing_media.entry_for('movies', found, use=existing_media.NEW)
        # Nor by a settings file changed by hand.
        config = self.both()
        entries = config['placement']['movies']['extra']
        for changed in (
            [{**entries[0], 'new_files': True}, entries[1]],  # two places
            [entries[0], {**entries[1], 'new_files': False}],
            [entries[0], {**entries[1], 'use': 'anything'}],
            [entries[1], entries[1]],
        ):
            bad = existing_media.without_choice(config, 'movies')
            bad['placement']['movies']['extra'] = changed
            with self.assertRaises(RuntimeError, msg=changed):
                existing_media.extras(bad)

    def test_the_apps_are_told_only_while_the_folder_is_there(self):
        config = self.both()
        how = self.pc.how()
        self.assertIsNone(existing_media.new_files_ready(self.pc.config, 'movies', **how))
        with self.assertRaises(Away):  # chosen, not mounted into the library yet
            existing_media.new_files_ready(config, 'movies', **how)
        for name in ('movies', 'movies-new'):
            self.pc.bound[str(existing_media.mount_point(config, 'movies', name))] = '80'
        self.assertEqual(existing_media.new_files_ready(config, 'movies', **how), '/data/existing/movies-new')
        del self.pc.mounts[str(self.pc.nas)]  # the share goes away
        with self.assertRaises(Away) as caught:
            existing_media.new_files_ready(config, 'movies', **how)
        self.assertIn('Nothing is written in their place', str(caught.exception))

    def test_jellyfin_gets_a_library_for_the_new_ones_too(self):
        config = self.both()
        for name in ('movies', 'movies-new'):
            self.pc.bound[str(existing_media.mount_point(config, 'movies', name))] = '80'
        client = Jellyfin()
        rows = existing_media.jellyfin_libraries(client, config, True, **self.pc.how())
        self.assertEqual(
            [(row['check'], row['status']) for row in rows],
            [('jellyfin:existing:movies', 'pass'), ('jellyfin:existing:movies-new', 'pass')],
        )
        self.assertEqual(
            sorted((x['Name'], x['Locations'][0]) for x in client.libraries),
            [
                ('Movies (new, your folder)', '/data/existing/movies-new'),
                ('Movies (your folder)', '/data/existing/movies'),
            ],
        )

    def test_the_download_and_import_apps_see_the_same_path(self):
        for app, drive in (('sonarr', 'MEDIA'), ('radarr', 'MEDIA'), ('lidarr', 'MUSIC')):
            text = (ROOT / 'compose' / f'{app}.yaml').read_text()
            block = text[text.index('      - type: bind') :]
            self.assertIn(f'        source: "${{NEKO_{drive}}}/library/existing"\n', block, app)
            self.assertIn('        target: /data/existing\n', block, app)
            self.assertIn('          propagation: rslave\n', block, app)
            # They write there when the mount allows it: not read-only in the app itself.
            self.assertNotIn('read_only', block, app)


def load(name, file):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RootFolderTests(unittest.TestCase):
    """media-connect.py --root-folders: Sonarr, Radarr and Lidarr are given the person's
    folder for new files as a library folder of theirs, through their API."""

    def setUp(self):
        self.pc = Server(self)
        self.connect = load('media_connect_existing', 'media-connect.py')
        (self.pc.media / 'library' / 'tv').mkdir()
        self.music = self.pc.ssd / 'library' / 'music'
        self.music.mkdir(parents=True)
        self.folders = {'sonarr': [], 'radarr': [], 'lidarr': []}
        self.posted = []

    def request(self, app, key, endpoint, method='GET', payload=None):
        if endpoint != '/rootfolder':
            return [{'id': 1, 'name': 'Any'}]  # Lidarr's profiles
        if method == 'POST':
            self.posted.append((app, payload['path'], payload.get('name')))
            self.folders[app].append({**payload, 'accessible': True})
        return self.folders[app]

    def configure(self, config, apps=('sonarr', 'radarr', 'lidarr')):
        real = existing_media.available

        def available(settings, **how):
            return real(settings, **self.pc.how())

        with (
            mock.patch.object(self.connect, 'app_key', return_value='k'),
            mock.patch.object(self.connect, 'request', self.request),
            mock.patch.object(existing_media, 'available', available),
            mock.patch('builtins.print'),
        ):
            self.connect.configure_root_folders(self.pc.ssd, self.pc.media, True, apps, self.music, config)

    def chosen(self):
        """New films in the films' own folder, new music in a folder of the person's."""
        config = self.pc.chosen(new_files=True)
        (self.pc.nas / 'music').mkdir(exist_ok=True)
        found, _ = self.pc.check(folder=self.pc.nas / 'music', new_files=True, category='music')
        config = existing_media.with_choice(config, existing_media.entry_for('music', found, True))
        for entry in existing_media.extras(config):
            self.pc.bound[str(existing_media.mount_point(config, entry['holds'], entry['slot']))] = '81'
        return config

    def test_each_app_gets_the_persons_folder_beside_nekoservers_own(self):
        self.configure(self.chosen())
        self.assertEqual(
            self.posted,
            [
                ('sonarr', '/data/tv', None),  # nothing chosen for shows
                ('radarr', '/data/movies', None),
                ('radarr', '/data/existing/movies', None),
                ('lidarr', '/data/music', 'Neko Music'),
                ('lidarr', '/data/existing/music', 'Neko Music (your folder)'),
            ],
        )
        # Run again: both are there, nothing is added twice.
        self.posted.clear()
        self.configure(self.chosen())
        self.assertEqual(self.posted, [])

    def test_without_a_folder_of_the_persons_it_is_as_before(self):
        self.configure(self.pc.config)
        self.assertEqual([path for _, path, _ in self.posted], ['/data/tv', '/data/movies', '/data/music'])

    def test_a_share_that_is_away_is_not_handed_to_the_app(self):
        config = self.chosen()
        del self.pc.mounts[str(self.pc.nas)]
        with self.assertRaises(RuntimeError) as caught:
            self.configure(config)
        self.assertIn('are not there now', str(caught.exception))
        self.assertIn('radarr', str(caught.exception))
        # NekoServer's own folders are still given; the person's are not, so no app makes
        # a folder in the bare mount point.
        self.assertEqual([path for _, path, _ in self.posted], ['/data/tv', '/data/movies', '/data/music'])

    def test_a_folder_taken_away_leaves_the_apps_list_unless_the_app_keeps_things_there(self):
        """A folder for shows taken away on the Media folders page does not stay in Sonarr as
        a place to save new shows in."""
        deleted = []
        kept = {'sonarr': [], 'radarr': [{'path': '/data/existing/movies-2/A Film (2020)'}]}
        self.folders['sonarr'] = [
            {'id': 4, 'path': '/data/existing/tv-2', 'accessible': True},  # taken away, nothing in it
            {'id': 5, 'path': '/mnt/own/tv', 'accessible': True},  # the person's own: not NekoServer's business
            {'id': 6, 'path': '/data/existing/movies', 'accessible': True},  # not a place for shows
        ]
        self.folders['radarr'] = [
            {'id': 7, 'path': '/data/existing/movies-2/', 'accessible': True},  # taken away, a film still there
            {'id': 8, 'path': '/data/existing/movies-3', 'accessible': True},  # taken away, nothing in it
        ]
        answer = self.request

        def request(app, key, endpoint, method='GET', payload=None):
            if method == 'DELETE':
                deleted.append((app, endpoint))
                return {}
            if endpoint in ('/series', '/movie', '/artist'):
                return kept.get(app, [])
            return answer(app, key, endpoint, method, payload)

        self.request = request
        self.configure(self.chosen())
        self.assertEqual(deleted, [('sonarr', '/rootfolder/4'), ('radarr', '/rootfolder/8')])
        # The folder that is connected (films, /data/existing/movies) is never one of them,
        # and without the settings (setup's first connecting run) nothing is looked for.
        deleted.clear()
        self.configure(None)
        self.assertEqual(deleted, [])


class Answer:
    def __init__(self, value):
        self.data = __import__('json').dumps(value).encode()

    def read(self, limit=None):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *left):
        return False


class Navidrome:
    """Navidrome's sign-in and library API, as a stand-in opener."""

    def __init__(self, admin=True, libraries=True):
        self.admin, self.libraries, self.seen = admin, libraries, []
        self.have = [{'id': 1, 'name': 'Music Library', 'path': '/music'}]
        # Its users, and the libraries each one who is not an administrator may play
        # ({user id: [library ids]}); `stuck`: a Navidrome that refuses to change them.
        self.users, self.may_play, self.stuck = [], {}, False

    def user_libraries(self, asked, user, body):
        import urllib.error

        if asked.get_method() == 'PUT':
            if self.stuck or next(x for x in self.users if x['id'] == user)['isAdmin']:
                raise urllib.error.HTTPError(asked.full_url, 400, 'no', {}, io.BytesIO())
            self.may_play[user] = body['libraryIds']
        return Answer([x for x in self.have if x['id'] in self.may_play.get(user, [])])

    def open(self, asked, timeout=None):
        import json
        import urllib.error

        path = asked.full_url.split('4533', 1)[1]
        body = json.loads(asked.data) if asked.data else None
        self.seen.append((asked.get_method(), path, body, asked.get_header('X-nd-authorization')))
        if path == '/auth/login':
            if body['password'] != 'right':
                raise urllib.error.HTTPError(asked.full_url, 401, 'no', {}, io.BytesIO())
            return Answer({'token': 'tok', 'isAdmin': self.admin})
        if not self.libraries:
            raise urllib.error.HTTPError(asked.full_url, 404, 'no', {}, io.BytesIO())
        if path == '/api/user':
            return Answer(self.users)
        if path.startswith('/api/user/'):
            return self.user_libraries(asked, path.split('/')[3], body)
        if asked.get_method() == 'POST':
            self.have.append({'id': 2, **body})
        return Answer(self.have)


class MusicTests(unittest.TestCase):
    """An existing music folder, played by Navidrome from where it is."""

    def setUp(self):
        self.pc = Server(self)
        (self.pc.nas / 'music').mkdir()
        found, _ = self.pc.check(folder=self.pc.nas / 'music', category='music')
        self.config = existing_media.with_choice(self.pc.config, existing_media.entry_for('music', found))
        self.pc.bound[str(self.pc.ssd / 'library/existing/music')] = '78'

    def libraries(self, navidrome, saved, config=None, listener=None):
        def api(username, password):
            return existing_media.navidrome_api(username, password, 'http://127.0.0.1:4533', navidrome)

        def logins(config, app, verified=False):
            return listener if app == 'navidrome_listener' else saved

        with mock.patch.object(existing_media.account_store, 'get', side_effect=logins) as asked:
            rows = existing_media.music_libraries(config or self.config, True, api, **self.pc.how())
        return rows, asked

    def with_users(self):
        """A Navidrome with the administrator, NekoServer's listener (given the one
        library there was when setup made it) and a user the person made themselves."""
        navidrome = Navidrome()
        navidrome.users = [
            {'id': 'a', 'userName': 'neko', 'isAdmin': True},
            {'id': 'b', 'userName': 'listener', 'isAdmin': False},
            {'id': 'c', 'userName': 'guest', 'isAdmin': False},
        ]
        navidrome.may_play = {'b': [1], 'c': [1]}
        return navidrome

    def test_a_library_navidrome_does_not_keep_is_not_passed(self):
        class Forgets(Navidrome):
            def open(self, asked, timeout=None):
                answer = super().open(asked, timeout)
                self.have = self.have[:1]
                return answer

        call = existing_media.navidrome_api('neko', 'right', opener=Forgets())
        (row,) = existing_media.navidrome_library(call, self.config, True, **self.pc.how())
        self.assertEqual((row['status'], row['reason']), ('fail', existing_media.API_FAILED))

    def test_the_listener_may_play_a_folder_added_after_it_was_made(self):
        """Navidrome shows a user who is not an administrator only the libraries given to
        them, so a new music folder is given to the listener too: otherwise the music check
        (and a phone signed in as the listener) never sees it."""
        navidrome = self.with_users()
        admin, listener = {'username': 'neko', 'password': 'right'}, {'username': 'listener', 'password': 'x'}
        rows, _ = self.libraries(navidrome, admin, listener=listener)
        self.assertEqual(rows, [{'check': 'navidrome:existing:music', 'status': 'pass'}])
        self.assertIn(('PUT', '/api/user/b/library', {'libraryIds': [1, 2]}, 'Bearer tok'), navidrome.seen)
        # Only the login NekoServer keeps: the administrator sees everything anyway, and a
        # user the person made is theirs to decide about.
        self.assertEqual(navidrome.may_play, {'b': [1, 2], 'c': [1]})
        # Run again, as on a server that already had the library without it: nothing is
        # changed twice; a listener that lost it gets it back.
        navidrome.seen.clear()
        self.libraries(navidrome, admin, listener=listener)
        self.assertNotIn('PUT', [method for method, *_ in navidrome.seen])
        navidrome.may_play['b'] = [1]
        self.libraries(navidrome, admin, listener=listener)
        self.assertEqual(navidrome.may_play['b'], [1, 2])

    def test_the_login_the_music_check_uses_may_play_it_too(self):
        navidrome = self.with_users()
        saved = existing_media.music_client.credential_path(self.config)
        saved.parent.mkdir(parents=True)
        saved.write_text('{"user": "guest"}')
        self.libraries(navidrome, {'username': 'neko', 'password': 'right'})
        self.assertEqual(navidrome.may_play, {'b': [1], 'c': [1, 2]})

    def test_a_listener_navidrome_would_not_change_is_a_step_left_with_what_to_do(self):
        navidrome = self.with_users()
        navidrome.stuck = True
        login = {'username': 'neko', 'password': 'right'}
        (row,), _ = self.libraries(navidrome, login, listener={'username': 'listener', 'password': 'x'})
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('the login "listener" could not be allowed to play it', row['reason'])
        self.assertIn('tick the library "Music (your folder)"', row['reason'])

    def test_navidrome_is_signed_in_to_as_its_administrator_and_given_the_folder(self):
        navidrome = Navidrome()
        rows, asked = self.libraries(navidrome, {'username': 'neko', 'password': 'right'})
        self.assertEqual(rows, [{'check': 'navidrome:existing:music', 'status': 'pass'}])
        asked.assert_any_call(self.config, 'navidrome', verified=True)
        self.assertEqual(navidrome.seen[0], ('POST', '/auth/login', {'username': 'neko', 'password': 'right'}, None))
        added = {'name': 'Music (your folder)', 'path': '/data/existing/music'}
        self.assertIn(('POST', '/api/library', added, 'Bearer tok'), navidrome.seen)
        # Every request after the sign-in carries the token, never the password.
        self.assertTrue(all(token == 'Bearer tok' for *_, token in navidrome.seen[1:]))
        self.assertEqual([x['path'] for x in navidrome.have], ['/music', '/data/existing/music'])
        # The folder is mounted read-only for Navidrome: one line, at the music drive.
        (line,) = existing_media.fstab_lines(self.config)
        self.assertEqual(line.split()[1], str(self.pc.ssd / 'library/existing/music'))
        self.assertEqual(line.split()[3].split(',')[1], 'ro')

    def test_what_is_in_the_way_is_a_step_left_with_its_reason(self):
        for navidrome, saved, said in (
            (Navidrome(), None, 'no saved administrator login yet'),
            (Navidrome(), {'username': 'neko', 'password': 'wrong'}, 'did not accept its saved administrator login'),
            (Navidrome(admin=False), {'username': 'neko', 'password': 'right'}, "is not an administrator's"),
            (Navidrome(libraries=False), {'username': 'neko', 'password': 'right'}, 'version 0.58'),
        ):
            (row,), _ = self.libraries(navidrome, saved)
            self.assertEqual(row['status'], 'needs_setup', said)
            self.assertIn(said, row['reason'])
            self.assertEqual(len(navidrome.have), 1, 'nothing was added')

    def test_no_music_folder_and_navidrome_is_not_asked_anything(self):
        navidrome = Navidrome()
        rows, asked = self.libraries(navidrome, {'username': 'neko', 'password': 'right'}, self.pc.config)
        self.assertEqual((rows, navidrome.seen), ([], []))
        asked.assert_not_called()

    def test_a_share_that_is_away_makes_no_library(self):
        del self.pc.mounts[str(self.pc.nas)]
        navidrome = Navidrome()
        (row,), _ = self.libraries(navidrome, {'username': 'neko', 'password': 'right'})
        self.assertEqual(row['status'], 'needs_setup')
        self.assertIn('are not there now', row['reason'])
        self.assertEqual(len(navidrome.have), 1)


class CopyNowTests(unittest.TestCase):
    """Copy instead of use in place: after the preview, the copy, the source kept."""

    def setUp(self):
        self.pc = Server(self)
        self.runs = []

    def run_import(self, config, sources, apply=False, verify=None, again=False):
        import json

        self.runs.append((sources, apply, again))
        verify()
        report = self.pc.ssd / 'reports'
        report.mkdir(exist_ok=True)
        row = {'source_number': 1, 'category': 'movies', 'status': 'copied', 'copied': 2, 'bytes': 600}
        (report / 'source-import.json').write_text(json.dumps({'apply': apply, 'sources': [row]}))
        return 0

    def copy(self, free=10**10):
        verified = []
        result = existing_media.copy_now(
            self.pc.config,
            'movies',
            str(self.pc.films),
            run=self.run_import,
            verify=verified.append,
            find=self.pc.find,
            kind=self.pc.kind,
            fstab=self.pc.fstab,
            usage=lambda root: SimpleNamespace(free=free, total=0),
        )
        return result, verified

    def test_the_copy_is_the_imports_own_with_this_one_folder(self):
        import json

        result, verified = self.copy()
        entry = {'type': 'remote', 'category': 'movies', 'copy_to_library': True, 'mounted_path': str(self.pc.films)}
        self.assertEqual(self.runs, [([entry], True, False)])
        self.assertEqual(verified, [self.pc.config], 'the drives are checked as the import asks')
        self.assertEqual((result['status'], result['copied']), ('copied', 2))
        self.assertEqual((result['source'], result['source_kept']), (str(self.pc.films), True))
        # The folder is in the source list, once, however often it is copied.
        self.copy()
        saved = json.loads((self.pc.ssd / 'config' / 'media-sources.json').read_text())
        self.assertEqual(saved, {'schema_version': 1, 'sources': [entry]})

    def test_too_little_room_is_said_with_the_sizes_before_anything_is_copied(self):
        with self.assertRaises(RuntimeError) as caught:
            self.copy(free=599)
        self.assertIn('needs 600 bytes', str(caught.exception))
        self.assertIn('has 599 bytes free, of which 5 GB or 5% of the drive stays free', str(caught.exception))
        self.assertEqual(self.runs, [])
        self.assertFalse((self.pc.ssd / 'config').exists())
        self.assertEqual(existing_media.size_words(1_500_000_000), '1.5 GB')

    def test_a_share_that_is_away_is_refused_and_nothing_runs(self):
        del self.pc.mounts[str(self.pc.nas)]
        with self.assertRaises(Refused):
            self.copy()
        self.assertEqual(self.runs, [])

    @unittest.skipUnless(os.geteuid() == 0, 'the copy hands the files to the apps\' account: root')
    def test_the_real_copy_keeps_the_source_and_the_librarys_own_files(self):
        self.pc.mounts[str(self.pc.nas)] = ('/dev/sdd1', 'ext4')  # a local drive: read as a folder
        self.pc.fstab.write_text(f'UUID=9 {self.pc.nas} ext4 defaults 0 2\n')
        library = self.pc.media / 'library' / 'movies'
        (library / 'Brazil (1985)').mkdir()
        (library / 'Brazil (1985)' / 'Brazil.mkv').write_bytes(b'another cut')
        before = tree(self.pc.films)
        shown = existing_media.copy_preview(
            self.pc.config, 'movies', str(self.pc.films), find=self.pc.find, kind=self.pc.kind, fstab=self.pc.fstab
        )
        row = source_import.copy_source(shown['entry'], self.pc.media, True, 1000, 1000)
        self.assertEqual((row['status'], row['copied'], row['bytes']), ('copied', shown['files'], shown['bytes']))
        self.assertEqual(row['kept_library_version'], 1)
        self.assertEqual((library / 'Alien (1979)' / 'Alien.mkv').read_bytes(), b'film' * 100)
        self.assertEqual((library / 'Brazil (1985)' / 'Brazil.mkv').read_bytes(), b'another cut')
        self.assertEqual(tree(self.pc.films), before, 'the source is as it was')


if __name__ == '__main__':
    unittest.main()
