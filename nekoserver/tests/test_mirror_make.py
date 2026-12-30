"""Add protection (mirror_make.py): which media drive can get a second drive and how, what is
refused with which words, and what a job cut off at each phase goes on with.

On a stand-in server (Server): its /sys and /dev folders, and a runner that answers as mdadm,
btrfs and the others do and notes every command. No disk is touched here; the real programs run
in tests/loop_mirror_make.py, which also cuts the power before every step."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import itertools
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mirror_make  # noqa: E402
import storage_jobs  # noqa: E402
from mirror_make import BTRFS, COPY, JOIN, MD, Layout  # noqa: E402
from tests.test_storage_refusals import disk, part, world  # noqa: E402

GB, TB = 10**9, 10**12
MEDIA, APPS = 'media-1', 'apps-1'
BLOCK = 4096
PARTITION = 4 * TB // BLOCK * BLOCK
ROOM = 128 * 2**20
OLD, NEW = 'ata-WDC WD40EFRX_S-OLD', 'ata-WDC WD40EFRX_S-NEW'


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{text}\n')


class Stand(mirror_make.Media):
    """The media drive's folder: open from `at`, or closed (None)."""

    def __init__(self, server, record):
        super().__init__(record, '/media')
        self.server = server

    def names(self):
        return sorted(os.listdir(self.server.check))

    def close(self):
        self.server.asked.append('close')
        self.server.at = None
        return []

    def open(self, inside):
        self.server.asked.append('open')
        array = self.server.array()
        self.server.at = '/dev/md127' if array else '/dev/sda1'
        if self.server.opens is False:
            self.server.at = None

    def identity(self):
        return (MEDIA, 'ext4', '') if self.server.at else None

    def source(self):
        return self.server.at


class Server:
    """The computer: the media drive sda, the new drive sdc, and md as /sys shows it. `says`: what
    a program answers instead ({the start of its command: (exit code, words)})."""

    def __init__(self, root, fstype='ext4', says=None, spare=ROOM):
        self.root, self.fstype, self.says, self.spare = Path(root), fstype, says or {}, spare
        self.asked, self.journals, self.journal, self.steps = [], [], {}, []
        self.at, self.opens, self.started, self.apps_stop = '/dev/sda1', None, [], None
        self.notes = False  # md's notes are on the media drive's partition
        self.balance, self.profiles = [], ['single', 'raid1']
        self.time = itertools.count(0, 300)
        self.sys, self.dev, self.check = self.root / 'sys', self.root / 'dev', self.root / 'check'
        for name, kname in ((OLD, 'sda'), (NEW, 'sdc')):
            for suffix, number in (('', ''), ('-part1', '1')):
                link = self.dev / 'disk/by-id' / (name + suffix)
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(f'../../{kname}{number}')
        self.check.mkdir()
        (self.check / 'movies').mkdir()
        self.erase_refused = None

    # ---- the array ----------------------------------------------------------------------------

    def array(self):
        md = self.sys / 'md127/md'
        return md if md.is_dir() else None

    def makes_array(self, slots=1, **members):
        md = self.sys / 'md127/md'
        write(md / 'level', 'raid1')
        write(md / 'raid_disks', slots)
        write(md / 'component_size', (PARTITION - ROOM) // 1024)
        write(md / 'metadata_version', '1.0')
        write(md / 'array_state', 'clean')
        write(md / 'degraded', slots - sum('in_sync' in state for state in members.values()))
        write(md / 'sync_action', 'idle')
        for kname, state in members.items():
            write(md / f'dev-{kname}' / 'state', state)
        self.notes = True

    def filled(self):
        """md's copy is done."""
        self.makes_array(2, sda1='in_sync', sdc1='in_sync')

    # ---- what the job is given ------------------------------------------------------------------

    def run(self, argv, timeout=None):
        said = ' '.join(argv)
        self.asked.append(said)
        for start, answer in self.says.items():
            if said.startswith(start):
                return answer
        return self.answer(argv, said)

    def answer(self, argv, said):
        if argv[0] == 'dumpe2fs':
            blocks = (PARTITION - self.spare) // BLOCK
            return (
                0,
                f'Filesystem state:         clean\nBlock count:              {blocks}\nBlock size:               {BLOCK}\n',
            )
        if argv[0] == 'blockdev':
            return 0, f'{PARTITION}\n'
        if said.startswith('smartctl --test'):
            return 4, ''  # a drive that takes no test (SelfTestTests has those that do)
        if argv[0] == 'smartctl':
            return 0, json.dumps({'smart_status': {'passed': True}})
        if said.startswith('mdadm --create'):
            self.makes_array(1, sda1='in_sync')
        elif said.startswith('mdadm --stop'):
            shutil.rmtree(self.sys / 'md127')
        elif said.startswith('mdadm --zero-superblock'):
            self.notes = False
        elif said.startswith('mdadm --examine'):
            return (0 if self.notes else 1), ''
        elif said.startswith('mdadm --grow'):
            self.makes_array(2, sda1='in_sync', sdc1='recovering')
        elif said.startswith('btrfs filesystem usage'):
            profile = self.profiles.pop(0) if len(self.profiles) > 1 else self.profiles[0]
            return 0, (
                f'Overall:\n    Device unallocated:\t\t {TB}\n    Used:\t\t\t {TB}\n\n'
                f'Data,{profile}: Size:1, Used:1 (1%)\nMetadata,{profile}: Size:1\nSystem,{profile}: Size:1\n'
            )
        elif said.startswith('btrfs device stats'):
            return 0, '[/dev/sda1].write_io_errs    0\n[/dev/sda1].corruption_errs  0\n'
        elif said.startswith('btrfs balance status'):
            return 0, self.balance.pop(0) if self.balance else "No balance found on '/media'"
        elif said.startswith('btrfs filesystem show'):
            return 0, self.pool
        return 0, ''

    pool = '\tdevid    1 size 1 used 1 path /dev/sda1\n\tdevid    2 size 1 used 1 path /dev/sdc1\n'

    def erase(self, by_id, serial, size_bytes, layout, part_size, minimum_bytes):
        self.asked.append(f'erase {by_id} as {layout}')
        if self.erase_refused:
            raise storage_jobs.Refused('busy', self.erase_refused)
        return '/dev/sdc1'

    def note(self, phase, committed=False, undo=None):
        self.journal = {
            'phase': phase,
            'committed': committed,
            'undo': {**self.journal.get('undo', {}), **(undo or {})},
        }
        self.journals.append((phase, committed))

    def stop_apps(self, noted):
        self.asked.append('stop the apps')
        noted(['docker.service'])
        if self.apps_stop:
            raise RuntimeError(self.apps_stop)
        return ['docker.service']

    def start_apps(self, stopped):
        self.asked.append('start the apps')
        self.started.append(list(stopped))
        return []

    def sleep(self, seconds):
        if len(self.asked) > 400:
            raise AssertionError('still waiting')
        self.asked.append('wait')

    def context(self):
        record = {'uuid': MEDIA, 'fstype': self.fstype}
        ctx = mirror_make.Context(
            media=Stand(self, record),
            config={'storage': {'media_hdd': record, 'data_ssd': {'uuid': APPS}}},
            refusal=storage_jobs.refusal,
            stop_apps=self.stop_apps,
            start_apps=self.start_apps,
            noted=lambda: {**self.journal['undo'], 'phase': self.journal['phase']},
            clock=lambda: next(self.time),
            check_folder=str(self.check),
            run=self.run,
            erase=self.erase,
            refused=storage_jobs.Refused,
            journal=self.note,
            progress=lambda step, **counts: self.steps.append((step, counts)),
            clear=lambda: self.journal.clear(),
            sys_block=str(self.sys),
            dev=str(self.dev),
            sleep=self.sleep,
        )
        ctx.has = lambda program: True
        return ctx

    def did(self, start):
        return [said for said in self.asked if said.startswith(start)]


def holds(kname, fstype, uuid, *mounts):
    return part(kname, fstype=fstype, uuid=uuid, mountpoints=list(mounts))


def old_disk(fstype='ext4', uuid=MEDIA, **more):
    held = holds('sda1', fstype, uuid, '/media')
    return disk('sda', serial='S-OLD', size=4 * TB, children=[{**held, **more}])


def new_disk(size=4 * TB, **more):
    return {**disk('sdc', serial='S-NEW', size=size), **more}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def server(self, **given):
        self.made = getattr(self, 'made', 0) + 1
        root = self.root / str(self.made)
        root.mkdir()
        return Server(root, **given)

    def seen(self, *disks):
        """(lsblk's rows, storage_jobs.describe's rows) of these disks."""
        named = {MEDIA: 'role', APPS: 'role'}
        shown = dict(world(*disks), named=named)
        return shown['lsblk'], storage_jobs.describe(shown)

    def survey(self, server, *disks):
        return mirror_make.survey(server.context(), *self.seen(*disks))

    def offer(self, server, *disks):
        return mirror_make.offer(server.context(), *self.seen(*disks))

    def job(self, server, *disks):
        tree, rows = self.seen(*(disks or (old_disk(server.fstype), new_disk())))
        chosen = next(row for row in rows if row['dev'] == 'sdc')
        return mirror_make.run_job(chosen, server.context(), tree, rows)


class WayTests(unittest.TestCase):
    """The whole rule, on what was read alone."""

    def test_each_layout_gets_its_way(self):
        btrfs = Layout(fstype='btrfs', unallocated=TB, errors=0)
        room = Layout(spare=ROOM)
        for layout, way in (
            (room, (MD, None)),
            (room._replace(fstype='xfs'), (MD, None)),
            (room._replace(spare=mirror_make.END_NEEDED - 1), (COPY, None)),
            (room._replace(spare=0), (COPY, None)),
            (room._replace(spare=0, fstype='xfs'), (COPY, None)),
            (room._replace(spare=0, alone=False), (None, 'not_alone')),
            (room._replace(alone=False), (MD, None)),
            (room._replace(spare=None), (None, 'unread')),
            (room._replace(clean=False), (None, 'errors')),
            (room._replace(program=False), (None, 'program')),
            (room._replace(spare=0, program=False), (None, 'program')),
            (btrfs, (BTRFS, None)),
            (btrfs._replace(unallocated=mirror_make.UNALLOCATED_NEEDED - 1), (None, 'no_room')),
            (btrfs._replace(unallocated=None), (None, 'unread')),
            (btrfs._replace(errors=None), (None, 'unread')),
            (btrfs._replace(errors=3), (None, 'errors')),
            (btrfs._replace(program=False), (None, 'btrfs_program')),
            (btrfs._replace(drives=2), (None, 'already')),
            (Layout(kind='raid1', drives=1), (JOIN, None)),
            (Layout(kind='raid1', drives=2), (None, 'already')),
            (Layout(kind='raid0', drives=1), (None, 'already')),
            (Layout(kind='crypt', spare=ROOM), (None, 'locked')),
            (Layout(kind='lvm', spare=ROOM), (None, 'locked')),
            (room._replace(network=True), (None, 'network')),
            (room._replace(shared=True), (None, 'shared')),
            (room._replace(failing=True), (None, 'failing')),
            (btrfs._replace(failing=True), (None, 'failing')),
            (Layout(fstype='ntfs', spare=ROOM), (None, 'unread')),
        ):
            with self.subTest(layout=layout):
                self.assertEqual(mirror_make.way_of(layout), way)

    def test_every_refusal_has_its_words_and_says_what_to_do(self):
        for why in mirror_make.WHY_NOT:
            words = mirror_make.why_words(why)
            self.assertNotRegex(words, r'[{}]')
            self.assertGreater(words.count('.'), 1, words)


class SurveyTests(Case):
    def test_an_ext4_drive_with_room_at_its_end_is_measured(self):
        found = self.survey(self.server(), old_disk())
        self.assertEqual((found.way, found.path, found.member), (MD, '/dev/sda1', OLD + '-part1'))
        self.assertEqual(found.filesystem, PARTITION - ROOM)
        # A drive smaller than this one by most of the unused end still fits.
        self.assertLess(found.need, PARTITION - ROOM // 2)
        self.assertGreater(found.need, PARTITION - ROOM)
        self.assertAlmostEqual(found.seconds / 3600, 7.4, 1)
        # The new drive's partition is no bigger than that, on a bigger drive too.
        self.assertLess(found.part_size, found.need)

    def test_a_drive_shared_with_the_apps_or_linux_is_refused_and_no_program_asked(self):
        beside_apps = disk('sda', serial='S-OLD', children=[holds('sda1', 'ext4', MEDIA), holds('sda2', 'ext4', APPS)])
        beside_linux = disk(
            'sda', serial='S-OLD', children=[holds('sda1', 'ext4', MEDIA), holds('sda2', 'ext4', 'r', '/')]
        )
        for shared in (beside_apps, beside_linux):
            server = self.server()
            self.assertEqual(self.survey(server, shared).why, 'shared')
            self.assertEqual(server.asked, [])

    def test_a_mirror_or_a_pool_of_two_drives_is_offered_nothing(self):
        pool = [old_disk('btrfs'), disk('sdb', serial='S-B', children=[holds('sdb1', 'btrfs', MEDIA)])]
        self.assertIsNone(self.offer(self.server(fstype='btrfs'), *pool, new_disk()))
        server = self.server()
        server.filled()
        self.assertIsNone(self.offer(server, self.mirrored(), new_disk()))

    def mirrored(self):
        md = {**holds('md127', 'ext4', MEDIA, '/media'), 'type': 'raid1', 'path': '/dev/md127'}
        return old_disk('linux_raid_member', 'array-1', children=[md])

    def test_a_mirror_of_one_drive_takes_the_second_without_a_pause(self):
        server = self.server()
        server.makes_array(1, sda1='in_sync')
        self.assertEqual(self.survey(server, self.mirrored()).way, JOIN)
        server.says['mdadm --grow'] = (0, '')
        server.sleep = lambda seconds: server.filled()
        self.assertEqual(self.job(server, self.mirrored(), new_disk())['state'], 'done')
        self.assertEqual(server.did('mdadm --create') + server.did('stop') + server.did('close'), [])

    def test_a_failing_old_drive_is_refused(self):
        server = self.server(says={'smartctl --json --health /dev/sda': (8, '{"smart_status": {"passed": false}}')})
        self.assertEqual(self.survey(server, old_disk()).why, 'failing')
        context = self.server().context()
        context.media_failing = lambda: True  # what the dashboard's last reading says
        self.assertEqual(mirror_make.survey(context, *self.seen(old_disk())).why, 'failing')

    def test_a_drive_that_is_not_there_is_unread(self):
        self.assertEqual(self.survey(self.server(), new_disk()).why, 'unread')

    def test_an_xfs_header_is_read(self):
        blocks = (PARTITION - ROOM) // BLOCK
        said = {'xfs_db': (0, f'dblocks = {blocks}\nblocksize = {BLOCK}\n')}
        found = self.survey(self.server(fstype='xfs', says=said), old_disk('xfs'))
        self.assertEqual((found.way, found.filesystem), (MD, PARTITION - ROOM))


class SelfTestTests(Case):
    """A drive's health and its own short test, before anything is erased for it."""

    def answers(self, *logs, started=0):
        """What `untrusted` says of a drive whose log reads `logs`, one after the other."""
        server, logs = self.server(), list(logs)
        real = server.run

        def run(argv, timeout=None):
            if '--log=selftest' in argv:
                return 0, json.dumps(logs.pop(0) if len(logs) > 1 else logs[0])
            return (started, '') if '--test=short' in argv else real(argv, timeout)

        server.run = run
        return mirror_make.untrusted(server.context(), '/dev/sdc')

    def test_a_drive_is_waited_for_and_then_judged(self):
        def sata(value):
            return {'ata_smart_data': {'self_test': {'status': {'value': value}}}}

        def nvme(running, result):
            table = [{'self_test_result': {'value': result}}]
            return {'nvme_self_test_log': {'current_self_test_operation': {'value': running}, 'table': table}}

        def sas(value):
            return {'scsi_self_test_0': {'result': {'value': value}}}

        good, damaged, cut_short = None, mirror_make.DAMAGED, mirror_make.TEST_CUT_SHORT
        for logs, said in (
            ([sata(0xF9), sata(0xF1), sata(0)], good),
            ([sata(0xF9), sata(0x74)], damaged),
            ([sata(0x21)], cut_short),
            ([sata(0xF9)], cut_short),  # never ends
            ([nvme(1, 0), nvme(0, 0)], good),
            ([nvme(0, 7)], damaged),
            ([nvme(0, 2)], cut_short),
            ([sas(15), sas(0)], good),
            ([sas(5)], damaged),
        ):
            with self.subTest(logs=logs):
                self.assertEqual(self.answers(*logs), said)

    def test_a_drive_that_hides_its_health_is_not_refused(self):
        self.assertIsNone(self.answers({}, started=4))
        self.assertIsNone(self.answers({'smartctl': {}}))

    def test_a_new_drive_with_errors_is_not_erased(self):
        server = self.server()
        failed = {'ata_smart_data': {'self_test': {'status': {'value': 0x70}}}}
        server.says = {'smartctl --test': (0, ''), 'smartctl --json --cap': (0, json.dumps(failed))}
        ended = self.job(server)
        self.assertEqual((ended['message'], ended['promise']), (mirror_make.DAMAGED, 'nothing_erased'))
        self.assertEqual(server.did('erase'), [])


class SecondDriveTests(Case):
    def rows(self, *disks, server=None):
        shown = self.offer(server or self.server(), old_disk(), *disks)
        return {row['by_id']: row for row in shown['disks']}

    def test_the_media_drive_is_not_in_the_list_and_a_good_drive_is(self):
        rows = self.rows(new_disk())
        self.assertEqual(list(rows), [NEW])
        self.assertEqual((rows[NEW]['ok'], rows[NEW]['notes']), (True, []))

    def test_a_drive_too_small_a_stick_and_a_card_say_why(self):
        self.assertIn('too small', self.rows(new_disk(3 * TB))[NEW]['words'])
        server = self.server()
        write(server.sys / 'sdc/removable', 1)
        self.assertEqual(self.rows(new_disk(tran='usb'), server=server)[NEW]['words'], mirror_make.STICK)

    def test_a_slow_usb_socket_is_refused_and_a_fast_one_has_a_note(self):
        for speed, ok in ((480, False), (5000, True), (20000, True)):
            server = self.server()
            real = server.root / 'devices/usb1/1-4/1-4:1.0/host6/block/sdc'
            write(real / 'removable', 0)
            write(server.root / 'devices/usb1/1-4/speed', speed)
            server.sys.mkdir()
            (server.sys / 'sdc').symlink_to(real)
            row = self.rows(new_disk(tran='usb'), server=server)[NEW]
            self.assertEqual(row['ok'], ok, speed)
            self.assertEqual(row['notes'], [mirror_make.ON_USB] if ok else [])
            server.says['smartctl'] = (1, 'Unknown USB bridge')
            if ok:
                hidden = self.rows(new_disk(tran='usb'), server=server)[NEW]
                self.assertEqual(hidden['notes'], [mirror_make.ON_USB, mirror_make.HEALTH_HIDDEN])
            self.assertEqual(row['words'], None if ok else mirror_make.SLOW_USB)

    def test_a_new_drive_that_is_failing_is_refused(self):
        server = self.server(says={'smartctl --json --health /dev/sdc': (8, '{"smart_status": {"passed": false}}')})
        self.assertEqual(self.rows(new_disk(), server=server)[NEW]['words'], mirror_make.DAMAGED)

    def test_two_sizes_and_an_ssd_beside_a_hard_drive_are_said(self):
        server = self.server()
        write(server.sys / 'sda/queue/rotational', 1)
        write(server.sys / 'sdc/queue/rotational', 0)
        notes = self.rows(new_disk(8 * TB), server=server)[NEW]['notes']
        self.assertEqual(notes[0], mirror_make.SSD_BESIDE_HDD)
        self.assertIn('Together they hold', notes[1])


class MirrorOfOneTests(Case):
    """Way MD, from the page to the end."""

    def done(self, server):
        server.sleep = lambda seconds: server.filled()
        return self.job(server)

    def test_the_steps_in_their_order(self):
        server = self.server()
        self.assertEqual(self.done(server)['state'], 'done')
        order = ['erase', 'stop the apps', 'close', 'mdadm --create', 'mount -o ro', 'umount', 'open']
        order += ['start the apps', 'mdadm /dev/md127 --add /dev/sdc1', 'mdadm --grow /dev/md127 --raid-devices=2']
        at = [next(n for n, said in enumerate(server.asked) if said.startswith(step)) for step in order]
        self.assertEqual(at, sorted(at), server.asked)
        self.assertEqual(
            server.journals,
            [('erase', False), ('pause', False), ('pause', False), ('mark', False), ('mark', False)]
            + [('copy', True), ('copy', True)],
        )
        self.assertEqual(server.journal, {})

    def test_the_one_array_command_names_the_media_drive_alone_and_its_end(self):
        server = self.server()
        self.done(server)
        (made,) = server.did('mdadm --create')
        self.assertIn('--metadata=1.0', made)
        self.assertIn('--raid-devices=1 ', made + ' ')
        self.assertTrue(made.endswith(' /dev/sda1'))
        size = int(re.search(r'--size=(\d+)', made)[1]) * 1024
        self.assertGreaterEqual(size, PARTITION - ROOM)
        self.assertLessEqual(size, PARTITION - mirror_make.END_NEEDED)

    def test_no_command_uses_assume_clean_or_two_drives_at_once(self):
        source = Path(mirror_make.__file__).read_text().split('"""', 2)[2]
        self.assertNotIn('assume-clean', source)
        self.assertEqual(source.count("'--create'"), 1)

    def undone(self, server):
        """The job did not work: the drive is open as it was, no note is left, the apps run."""
        ended = self.job(server)
        self.assertEqual(ended['state'], 'failed', ended)
        self.assertEqual((server.at, server.array(), server.notes), ('/dev/sda1', None, False))
        self.assertEqual(server.started, [['docker.service']])
        self.assertEqual(server.journal, {})
        self.assertIn('Your files are on the Media drive as before', ended['message'])
        self.assertEqual(server.did('mdadm --grow') + [s for s in server.asked if '--add' in s], [])
        return ended

    def test_the_array_smaller_than_the_filesystem_is_taken_away_again(self):
        server = self.server(says={'blockdev --getsize64 /dev/md127': (0, str(PARTITION - ROOM - 1))})
        self.undone(server)
        self.assertEqual(server.did('mdadm --zero-superblock'), ['mdadm --zero-superblock /dev/sda1'])

    def test_a_drive_that_shows_other_folders_through_the_array_is_put_back(self):
        server = self.server()
        real = server.run

        def run(argv, timeout=None):
            if argv[:3] == ['mount', '-o', 'ro']:
                (server.check / 'strange').mkdir()
            return real(argv, timeout)

        server.run = run
        self.undone(server)

    def test_mdadm_that_refuses_changes_nothing(self):
        self.assertIn('busy', self.undone(self.server(says={'mdadm --create': (1, 'mdadm: busy')}))['advice'])

    def test_apps_that_do_not_stop_leave_the_drive_alone(self):
        server = self.server()
        server.apps_stop = 'A backup is still running'
        self.undone(server)
        self.assertEqual(server.did('close') + server.did('mdadm'), [])

    def test_a_drive_that_does_not_open_again_keeps_its_note_and_the_apps_stopped(self):
        server = self.server()
        server.opens = False
        ended = self.job(server)
        self.assertEqual((ended['state'], server.started), ('failed', []))
        self.assertEqual(server.journal['phase'], 'mark')

    def test_a_drive_refused_by_the_erase_changes_nothing_else(self):
        server = self.server()
        server.erase_refused = 'Linux is using the disk right now.'
        self.assertEqual(self.job(server)['message'], 'Linux is using the disk right now.')
        self.assertEqual(server.did('stop') + server.did('mdadm'), [])
        self.assertEqual(server.journal, {})


class CopyTests(Case):
    """Protected is said only when both drives hold everything."""

    def test_protected_is_said_only_when_both_drives_are_in_sync(self):
        server = self.server()
        for slots, members, whole in (
            (2, {'sda1': 'in_sync', 'sdc1': 'in_sync'}, True),
            (2, {'sda1': 'in_sync,write_mostly', 'sdc1': 'in_sync'}, True),
            (2, {'sda1': 'in_sync', 'sdc1': 'spare'}, False),
            (2, {'sda1': 'in_sync'}, False),
            (1, {'sda1': 'in_sync'}, False),
        ):
            shutil.rmtree(server.sys, ignore_errors=True)
            server.makes_array(slots, **members)
            self.assertEqual(mirror_make.in_sync(server.array()), whole, members)

    def test_the_copy_is_followed_with_its_time_once_it_is_measured(self):
        server, looks = self.server(), itertools.count(1)

        def sleep(seconds):
            n = next(looks)
            write(server.array() / 'sync_completed', f'{n * 1000} / 10000')
            if n == 9:
                server.filled()

        server.sleep = sleep
        self.assertEqual(self.job(server)['state'], 'done')
        shown = [counts for step, counts in server.steps if step == 'second_copy']
        self.assertEqual(shown[0], {'bytes_done': 512000, 'bytes_total': 5120000, 'slow': False})
        # 1000 sectors in 300 seconds: said after ten minutes, and called slow.
        self.assertEqual((shown[2]['seconds_left'], shown[2]['slow']), (2100, True))

    def test_a_new_drive_that_fails_or_goes_leaves_the_files_and_the_mirror_card(self):
        for state in ('faulty', 'spare'):  # failed, and one md copies nothing onto
            server = self.server()
            server.says['mdadm --grow'] = (0, '')
            server.sleep = lambda seconds, s=server, state=state: s.makes_array(2, sda1='in_sync', sdc1=state)
            ended = self.job(server)
            self.assertEqual((ended['state'], ended['message']), ('failed', mirror_make.NEW_DRIVE_GONE))
            self.assertEqual(server.journal, {})
            self.assertEqual(server.started, [['docker.service']])

    def test_a_drive_md_does_not_take_back_is_taken_as_new(self):
        server = self.server()
        real, tries = server.run, []

        def run(argv, timeout=None):
            if '--add' in argv:
                tries.append(argv)
                return (1, 'mdadm: not performing --add') if len(tries) == 1 else (0, '')
            return real(argv, timeout)

        server.run = run
        server.sleep = lambda seconds: server.filled()
        self.assertEqual(self.job(server)['state'], 'done')
        self.assertEqual(server.did('mdadm --zero-superblock'), ['mdadm --zero-superblock /dev/sdc1'])

    def test_btrfs_gets_one_balance_for_every_kind_of_piece_and_the_apps_run(self):
        server = self.server(fstype='btrfs')
        server.profiles = ['single', 'single', 'raid1']
        server.balance = ['No balance found', '3 out of about 10 chunks balanced (5 considered),  70% left']
        self.assertEqual(self.job(server)['message'], mirror_make.DONE)
        (started,) = server.did('btrfs balance start')
        self.assertIn('-dconvert=raid1,soft -mconvert=raid1,soft', started)
        self.assertEqual(server.did('stop'), [])
        self.assertIn(('second_copy', {'percent': 30.0}), server.steps)
        self.assertEqual(server.journals, [('erase', False), ('add', False), ('copy', True)])

    def test_btrfs_pieces_left_on_one_drive_are_never_called_protected(self):
        server = self.server(fstype='btrfs')
        server.profiles = ['single']
        ended = self.job(server)
        self.assertEqual((ended['state'], ended['message']), ('failed', mirror_make.BALANCE_STOPPED))
        self.assertEqual(len(server.did('btrfs balance start')), mirror_make.BALANCE_STARTS)
        self.assertEqual(server.journal['committed'], True, 'the page goes on saying that it is not finished')

    def test_btrfs_that_does_not_take_the_drive_is_as_before(self):
        server = self.server(fstype='btrfs', says={'btrfs device add': (1, 'ERROR: too small')})
        self.assertEqual(self.job(server)['advice'], 'ERROR: too small')
        self.assertEqual((server.journal, server.did('btrfs balance')), ({}, []))


class CutOffTests(Case):
    """Every cut ends in one of two states: undone, or going on to the end."""

    def cut(self, phase, committed=False, fstype='ext4', **undo):
        server = self.server(fstype=fstype)
        way = BTRFS if fstype == 'btrfs' else MD
        noted = {'way': way, 'old': OLD + '-part1', 'new': NEW + '-part1', **undo}
        server.journal = {'phase': phase, 'committed': committed, 'undo': noted}
        return server

    def resumed(self, server):
        return mirror_make.resume(json.loads(json.dumps(server.journal)), server.context())

    def test_before_the_media_drive_is_touched_there_is_nothing_to_put_back(self):
        for phase in ('erase', 'pause'):
            server = self.cut(phase, stopped=['docker.service'])
            self.assertEqual(self.resumed(server)['state'], 'undone', phase)
            self.assertEqual(server.did('mdadm') + server.did('close'), [])
            self.assertEqual(server.started, [['docker.service']])
            self.assertEqual(server.journal, {})

    def test_a_whole_mirror_of_one_drive_goes_on(self):
        for at in ('/dev/md127', None):  # open already, or not yet
            server = self.cut('mark')
            server.makes_array(1, sda1='in_sync')
            server.at = at
            self.assertIsNone(self.resumed(server))
            self.assertEqual((server.journal['phase'], server.journal['committed']), ('copy', True))
            self.assertEqual(server.did('mdadm --stop'), [])

    def test_half_of_one_is_taken_away_and_the_drive_opens_as_before(self):
        server = self.cut('mark')
        server.notes, server.at = True, None  # its notes are written, and no array started
        self.assertEqual(self.resumed(server)['state'], 'undone')
        self.assertEqual((server.notes, server.at), (False, '/dev/sda1'))

    def test_closed_with_nothing_written_yet_only_opens(self):
        server = self.cut('mark')
        server.at = None
        self.assertEqual(self.resumed(server)['state'], 'undone')
        self.assertEqual((server.did('mdadm --zero-superblock'), server.at), ([], '/dev/sda1'))

    def test_a_mirror_of_two_drives_is_never_taken_apart(self):
        server = self.cut('mark')
        server.filled()
        self.assertEqual(self.resumed(server)['state'], 'failed')
        self.assertEqual(server.did('mdadm --stop') + server.did('mdadm --zero'), [])

    def test_a_drive_btrfs_took_goes_on_and_one_it_did_not_is_undone(self):
        server = self.cut('add', fstype='btrfs')
        self.assertIsNone(self.resumed(server))
        server = self.cut('add', fstype='btrfs')
        server.pool = '\tdevid    1 size 1 used 1 path /dev/sda1\n'
        self.assertEqual(self.resumed(server)['state'], 'undone')

    def finished(self, server):
        return mirror_make.finish(json.loads(json.dumps(server.journal)), server.context())

    def test_the_copy_goes_on_from_wherever_it_stopped(self):
        for members, slots, adds, grows in (
            ({'sda1': 'in_sync'}, 1, 1, 1),
            ({'sda1': 'in_sync', 'sdc1': 'spare'}, 1, 0, 1),
            ({'sda1': 'in_sync', 'sdc1': 'spare'}, 2, 0, 0),
            ({'sda1': 'in_sync'}, 2, 1, 0),
        ):
            with self.subTest(members=members, slots=slots):
                server = self.cut('copy', True)
                server.makes_array(slots, **members)
                server.sleep = lambda seconds, s=server: s.filled()
                self.assertEqual(self.finished(server)['state'], 'done')
                self.assertEqual(len([s for s in server.asked if '--add' in s]), adds)
                self.assertEqual(len(server.did('mdadm --grow')), grows)

    def test_without_the_media_drive_the_copy_waits_and_its_note_stays(self):
        server = self.cut('copy', True)
        server.at = None
        self.assertEqual(self.finished(server)['message'], mirror_make.WAITS_FOR_DRIVE)
        self.assertEqual(server.journal['phase'], 'copy')
        self.assertEqual(server.did('mdadm'), [])

    def test_cancel_undoes_before_the_commit_point_and_only_stops_watching_after_it(self):
        server = self.cut('pause')
        self.assertEqual(mirror_make.give_up(server.journal, server.context()), mirror_make.UNDONE_ERASED)
        for fstype, words in (('ext4', mirror_make.GIVEN_UP_MD), ('btrfs', mirror_make.GIVEN_UP_BTRFS)):
            server = self.cut('copy', True, fstype=fstype)
            self.assertEqual(mirror_make.give_up(server.journal, server.context()), words)
            self.assertEqual(server.asked, [])


class SetupTests(Case):
    def test_setup_installs_mdadm_only_for_an_ext4_or_xfs_drive_of_its_own(self):
        for record, wanted in (
            ({'fstype': 'ext4'}, True),
            ({'fstype': 'xfs'}, True),
            ({'fstype': 'btrfs'}, False),
            ({'fstype': 'ext4', 'network': {'transport': 'iscsi'}}, False),
            ({'fstype': 'ext4', 'folder': '/var/lib/nekoserver/media'}, False),
            ({}, False),
        ):
            self.assertEqual(mirror_make.wants_mdadm(record), wanted, record)

    def test_a_program_that_cannot_be_installed_never_stops_setup(self):
        from unittest import mock

        from modules import server_os

        config = {'media_mount': '/media', 'storage': {'media_hdd': {'fstype': 'ext4'}}}

        def refuses(names):
            raise RuntimeError('no network')

        for wanted, tried in ((True, 1), (False, 0)):
            said = []
            family = types.SimpleNamespace(install=mock.Mock(side_effect=refuses))
            with (
                mock.patch.object(server_os.shutil, 'which', return_value=None),
                mock.patch.object(server_os.host, 'current', return_value=family),
                mock.patch.object(mirror_make, 'wants_mdadm', return_value=wanted),
            ):
                server_os.install_mirror_program(config, said.append)
            self.assertEqual((family.install.call_count, len(said)), (tried, tried))


if __name__ == '__main__':
    unittest.main()
