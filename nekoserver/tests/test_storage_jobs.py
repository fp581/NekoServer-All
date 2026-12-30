"""Storage from the dashboard: the root jobs.

A move copies one kind of data while the apps run, stops them, copies what changed,
compares, then switches; the old copy stays until it is deleted. The journal says, before
each step, which side of the commit point (the settings write) the job is on: a power cut
before it is undone at the next start, one after it is finished. The copies, the stops and
setup are migrate.py's, faked here; the folders are real (a temporary folder per drive)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests.test_storage_refusals import TB4, disk, part, world  # noqa: E402

ID = '0123456789abcdef'
GB = 10**9
# Today's words of the promise a result may make only of drives left exactly as they were: the
# promise itself is its code (Jobs.promise_checked), and these words are held to it.
PROMISES = re.compile(r'Nothing was changed|Everything is as it was before', re.IGNORECASE)
# The words of today's results that name a power cut (Jobs.promise_checked holds power_cut_said to them).
POWER_CUT_WORDS = 'perhaps because your server restarted'
# The narrower promises, each by its code: their words come with their code and never without it.
NARROW_PROMISES = {
    'nothing_deleted': re.compile(r'Nothing was deleted|deleted nothing', re.IGNORECASE),
    'nothing_erased': re.compile(r'Nothing was erased|erased nothing', re.IGNORECASE),
}
# The programs that write to a disk when it is erased (storage_jobs.erase).
ERASE_WRITES = ('wipefs', 'sfdisk', 'mkfs.ext4')


def held_files(listing):
    """What a tree listing (foreign_files.tree_listing) holds, whatever the names: how many entries of
    each mode and contents (a file's bytes, a link's target); folders left out."""
    import collections
    import stat

    return collections.Counter((mode, content) for _path, mode, content in listing if not stat.S_ISDIR(mode))


def promises_nothing_changed(result):
    """Whether a result promises nothing was changed: its promise's code, never its words."""
    return result.get('promise') in storage_jobs.NOTHING_CHANGED_PROMISES


def last_result(root):
    """result.json of the jobs a test ran in `root` (the folder its drives are in)."""
    return storage_jobs.read_state('result.json', Path(root) / 'state')


def saved_journal(root):
    """journal.json there, or None once the job is done."""
    return storage_jobs.read_state('journal.json', Path(root) / 'state')


def copy(source, target, final=False, out=print, again=False, skip=(), only=None, keep_in=None, newest=False):
    """migrate.copy as rsync -a does it, without the last pass's delete (copy_deleting): files,
    folders and links (copied as links, never followed). Its command line is built and checked
    first exactly as the real copy's (migrate.copy_argv, migrate.check_copy), so an option set
    or a name the real copy refuses is refused here too (test_rsync_real runs every one of them
    with the real rsync). `only`: the names at the top copied; `keep_in`: a replaced file moved
    there under its path; `newest`: a newer file at the target left as it is. A folder at the
    target where the source has a file stops a pass that does not delete, as rsync does (23)."""
    listed = None if only is None else '/var/tmp/nekoserver-names-test'
    migrate.check_copy(
        final, skip, only, keep_in, migrate.copy_argv(source, target, final, again, skip, listed, keep_in, newest)
    )
    source, target = Path(source), Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob('*')):
        rel = path.relative_to(source)
        if rel.parts[0] in skip or (only is not None and rel.parts[0] not in only):
            continue
        there = target / rel
        folder = path.is_dir() and not path.is_symlink()
        if os.path.lexists(there):
            if folder and there.is_dir() and not there.is_symlink():
                continue
            if not folder and same_entry(path, there):
                continue
            if newest and not there.is_dir() and os.lstat(there).st_mtime > os.lstat(path).st_mtime:
                continue
            if there.is_dir() and not there.is_symlink() and any(there.iterdir()) and not final:
                raise migrate.CopyStopped(23, f'cannot delete non-empty directory: {rel}', target)
            if keep_in and not (there.is_dir() and not there.is_symlink()):
                (Path(keep_in) / rel).parent.mkdir(parents=True, exist_ok=True)
                os.rename(there, Path(keep_in) / rel)
            elif there.is_dir() and not there.is_symlink():
                shutil.rmtree(there)
            else:
                there.unlink()
        if folder:
            there.mkdir(parents=True)
        else:
            shutil.copy2(path, there, follow_symlinks=False)


def same_entry(path, there):
    """Whether `there` is already what `path` is (a link to the same place, or the same bytes)."""
    if path.is_symlink() or there.is_symlink():
        return path.is_symlink() and there.is_symlink() and os.readlink(path) == os.readlink(there)
    return there.is_file() and there.read_bytes() == path.read_bytes()


def copy_deleting(source, target, final=False, out=print, again=False, skip=(), only=None, keep_in=None, newest=False):
    """migrate.copy as it really is (rsync -a, with --delete on the last pass): the last pass
    also removes from `target` what `source` does not have (into `keep_in` when given), `skip` at
    its top left alone."""
    source, target = Path(source), Path(target)
    copy(source, target, final=final, skip=skip, only=only, keep_in=keep_in, newest=newest)
    if not final:
        return
    for path in sorted(target.rglob('*'), key=lambda p: -len(p.parts)):
        rel = path.relative_to(target)
        if rel.parts[0] not in skip and not os.path.lexists(source / rel):
            if keep_in and not (path.is_dir() and not path.is_symlink()):
                # As rsync's --backup with --delete: a deleted file is moved into the kept folder.
                (Path(keep_in) / rel).parent.mkdir(parents=True, exist_ok=True)
                os.rename(path, Path(keep_in) / rel)
            else:
                path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()


class Jobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ('ssd', 'media', 'drives/d3', 'state', 'run'):
            (self.root / name).mkdir(parents=True)
        self.config = {
            'data_mount': str(self.root / 'ssd'),
            'media_mount': str(self.root / 'media'),
            'storage': {'data_ssd': {'uuid': 'ssd-1'}, 'media_hdd': {'uuid': 'hdd-1'}, 'd3': {'uuid': 'd3-uuid'}},
            'locations': {},
        }
        self.settings = [self.root / 'config.json', self.root / 'my-config.json']
        self.started, self.setups = [], []
        self.differ = []
        self.arrays = []
        # Each drive is there while its folder is; a test unplugs one, or puts
        # another disk in its place, here.
        self.unplugged = {}
        for patch in (
            mock.patch('neko_common.mounted_uuid', self.mounted, create=True),
            mock.patch('neko_common.EXTRA_MOUNTS', self.root / 'drives'),
            mock.patch('neko_common.OPERATION_LOCK', self.root / 'operation.lock'),
            # The weekly USB copy's lock (a job waits for it), never /run's own here.
            mock.patch('modules.capacity.USB_LOCK', self.root / 'usb.lock'),
            mock.patch.object(storage_jobs, 'FACTS', {'min_bytes': 16 * GB}),
            mock.patch.object(storage_jobs, 'same_drive', lambda a, b: Path(a) == Path(b)),
            mock.patch.object(storage_jobs, 'free_bytes', return_value=100 * GB),
            mock.patch.object(storage_jobs, 'du', return_value=0),
            mock.patch.object(storage_jobs, 'steps_working', lambda config: []),
            # Nothing is backed up beside itself here (test_storage_beside_backups has the real one).
            mock.patch.object(storage_jobs, 'beside_backups', lambda config, kind, to: []),
            mock.patch.object(
                storage_jobs, 'setup_again', lambda job: self.setups.append(json.loads(json.dumps(job.config)))
            ),
            # As rsync: the last pass deletes at its target what the source does not have.
            mock.patch.object(migrate, 'copy', copy_deleting),
            mock.patch.object(migrate, 'differences', self.compared),
            mock.patch.object(migrate, 'stop_writers', self.stop_writers),
            mock.patch.object(migrate, 'start_again', lambda stopped, out=print: self.started.append(stopped)),
            mock.patch.object(migrate, 'server_check', return_value=None),
            mock.patch.object(migrate, 'nothing_at_work', return_value=None),
            mock.patch.object(storage_jobs, 'DRIVE_WAIT_SECONDS', 0),
            # The look written after a job reads the computer's disks: never in these tests.
            mock.patch.object(storage_jobs, 'look', lambda config, state=None: {'disks': []}),
            # The mirrors of this server: none unless a test puts one here (never the computer's).
            mock.patch.object(storage_jobs, 'mirror_arrays', return_value=self.arrays),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.promise_checked()

    def promise_checked(self):
        """Every job of every test that uses this harness: a result that promises nothing was changed
        (its promise's code: promises_nothing_changed) comes only with drives whose whole tree is as
        it was when the job's request was sent (also when it is finished or undone after a cut; a
        journal a test wrote by hand has no such moment and is not checked). A drive whose folder is
        gone (unplugged) is not compared. Checked when the test ends, so an error handler in the job
        can not swallow it. The flags are held to today's words too (PROMISES, POWER_CUT_WORDS), so
        a promise said without its code, or a code without its words, is caught: in the whole message,
        what it quotes included (setup's words, whose steps make promises of their own; the fake
        setup of test_storage_setup_refused ends every refusal with one)."""
        from tests.foreign_files import tree_listing

        drives = [self.root / name for name in ('ssd', 'media', 'drives')]
        # A test that writes as the owner or an app would in the middle of a job, other than with
        # files(), notes it here (self.began[job id] = tree_listing(*self.drives)).
        began, broken, flagged = {}, [], []
        self.began, self.drives, self.not_the_jobs = began, drives, set()
        # A test that says a power cut in other words on purpose clears what that flagged.
        self.flagged = flagged
        real_result = storage_jobs.Job.result
        real_run = storage_jobs.run_request

        def unplugged(path):
            """Whether `path` is on a drive whose folder is gone now (taken away to unplug it)."""
            rel = Path(path).relative_to(self.root).parts
            drive = self.root.joinpath(*rel[: 2 if rel[0] == 'drives' else 1])
            return len(rel) > (rel[0] == 'drives') and not drive.exists()

        def run_request(request, *given, **named):
            # A new request begins here, even one a test sends again with an id used before; Try
            # again and Cancel this change go on with the change that stopped (often its id here).
            if request.get('job') not in ('retry', 'give_up') or request['id'] not in began:
                began[request['id']] = tree_listing(*drives)
                erased[request['id']] = []
            at_work.append(request['id'])
            try:
                return real_run(request, *given, **named)
            finally:
                at_work.pop()

        # What wrote to a disk during each request (an erase's programs, run through storage_jobs.run).
        erased, at_work = {}, []
        real_command = storage_jobs.run

        def command(argv, *given, **named):
            if at_work and argv and argv[0] in ERASE_WRITES:
                erased.setdefault(at_work[-1], []).append(argv[0])
            return real_command(argv, *given, **named)

        def result(job, state, message, *given, **named):
            real_result(job, state, message, *given, **named)
            written = storage_jobs.read_state(storage_jobs.RESULT, job.state)
            words = written['message'] or ''
            # The flags say what today's words say (the words are read here only).
            if written['power_cut_said'] != (POWER_CUT_WORDS in words):
                flagged.append((words, f'power_cut_said {written["power_cut_said"]}'))
            if promises_nothing_changed(written) != bool(PROMISES.search(words)):
                flagged.append((words, f'promise {written["promise"]}'))
            for code, said in NARROW_PROMISES.items():
                if (written['promise'] == code) != bool(said.search(words)):
                    flagged.append((words, f'promise {written["promise"]}'))
            if state != 'working' and written['promise'] == 'nothing_deleted' and job.id in began:
                # Nothing deleted: every file there when the request was sent is still there, with the same
                # contents, under its own name or another (a delete renames before it deletes).
                gone = held_files(item for item in began[job.id] if not unplugged(item[0])) - held_files(
                    tree_listing(*drives)
                )
                if gone:
                    broken.append((message, sorted(gone.elements())[:5], []))
            if state != 'working' and written['promise'] == 'nothing_erased' and erased.get(job.id):
                broken.append((message, [f'the disk, written by {erased[job.id]}'], []))
            if state != 'working' and promises_nothing_changed(written) and job.id in began:
                before, now = began[job.id], tree_listing(*drives)
                before = {item for item in before if not unplugged(item[0])}
                # What the test wrote as the owner or an app (files, Sentinel.plant) is not the job's.
                now = {item for item in now if item not in self.not_the_jobs or item in before}
                if before != now:
                    broken.append((message, sorted(before - now)[:5], sorted(now - before)[:5]))

        real_waiting = storage_jobs.waiting_work

        def waiting_work(*given, **named):
            # Tidying that waited for a drive (storage_jobs.waiting_work) is not the job's change.
            ahead = tree_listing(*drives)
            done = real_waiting(*given, **named)
            after = tree_listing(*drives)
            self.not_the_jobs.update(after - ahead)
            for key in began:
                began[key] = (began[key] - (ahead - after)) | (after - ahead)
            return done

        for owner, name, replacement in (
            (storage_jobs, 'waiting_work', waiting_work),
            (storage_jobs.Job, 'result', result),
            (storage_jobs, 'run_request', run_request),
            (storage_jobs, 'run', command),
        ):
            patch = mock.patch.object(owner, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

        def none_broken():
            for message, went, came in broken:
                self.fail(f'said {message!r}, but the drives changed: gone {went}, new {came}')
            for message, flag in flagged:
                self.fail(f'said {message!r} with {flag}')

        self.addCleanup(none_broken)

    def compared(self, source, target, skip=()):
        """migrate.differences as it really is (every file compared), or what a test says differs
        (self.differ, a bad cable)."""
        if self.differ:
            return list(self.differ)
        migrate.excluded(skip)  # a name the real comparison would refuse
        found = []
        for side, other, extra in ((Path(source), Path(target), False), (Path(target), Path(source), True)):
            for path in sorted(side.rglob('*')):
                rel = path.relative_to(side)
                if rel.parts[0] in skip or (path.is_dir() and not path.is_symlink()):
                    continue
                twin = other / rel
                if extra:
                    if not os.path.lexists(twin):
                        found.append(f'*deleting {rel}')
                elif not os.path.lexists(twin) or (
                    os.readlink(twin) != os.readlink(path)
                    if path.is_symlink()
                    else twin.is_symlink() or twin.read_bytes() != path.read_bytes()
                ):
                    found.append(f'>f {rel}')
        return found

    def mounted(self, folder):
        state = self.unplugged.get(Path(folder))
        if state == 'missing' or not Path(folder).is_dir():
            return None
        return 'another-disk' if state == 'other' else ''

    def unplug(self, place, how='missing'):
        self.unplugged[storage_jobs.root_of(self.config, place)] = how

    def plug_in(self, place):
        self.unplugged.pop(storage_jobs.root_of(self.config, place), None)

    def stop_writers(self, out=print, note=None, own=()):
        note(['nekoserver-immich.service'])
        return ['nekoserver-immich.service']

    def files(self, folder, **named):
        from tests.foreign_files import owner_wrote

        for rel, text in named.items():
            (Path(folder) / rel).parent.mkdir(parents=True, exist_ok=True)
            (Path(folder) / rel).write_text(text)
            owner_wrote(self, Path(folder) / rel)

    def copy_id(self, kind, copy=ID):
        """The id the Drives page names the old copy of `kind` left by the move `copy` by now (it
        changes with what the old copy holds: storage_jobs.copy_id)."""
        found = [
            c
            for c in storage_jobs.old_copies(self.config, measure=lambda _p: 0)
            if (c['kind'], c['copy']) == (kind, copy)
        ]
        return found[0]['id'] if found else 'f' * 16

    def prove_old_copy(self, place, kind, copy):
        """The record a move writes of the old copy it leaves (storage_jobs.record_old_copy): every
        entry in it exactly as the move copied it, which Move back needs to go into it. A test that
        makes an old copy by hand writes it, as the move that made it would have."""
        old = storage_jobs.root_of(self.config, place) / storage_jobs.OLD_NAME.format(kind=kind, id=copy)
        folders = zip(storage_jobs.paths(self.config, kind, place, old), storage_jobs.kind_skips(kind))
        names = [
            {e.name: storage_jobs.entry_print(e) for e in storage_jobs.own_entries(f, skip)} if f.is_dir() else None
            for f, skip in folders
        ]
        record = storage_jobs.COPY_RECORD.format(kind=kind, id=copy)
        storage_jobs.write_state(record, {'path': str(old), 'names': names}, self.root / 'state')

    def request(self, job, **fields):
        return {'format': storage_jobs.FORMAT, 'id': ID, 'job': job, **fields}

    def run_job(self, job, **fields):
        return storage_jobs.run_request(
            self.request(job, **fields),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
            out=lambda *_: None,
        )

    def saved(self, index=-1):
        return json.loads(self.settings[index].read_text())

    def page_showed(self, *lsblk):
        """The look the page showed before an erase was pressed, of the disks `lsblk` as they are
        (an erase goes on only while the disk holds what it said: storage_jobs.as_shown)."""
        rows = storage_jobs.describe(dict(world(*lsblk), named={}))
        look = {'at': 1, 'disks': [storage_jobs.disk_entry(self.config, row, 0, []) for row in rows]}
        storage_jobs.write_state(storage_jobs.LOOK, look, self.root / 'state')


class MoveTests(Jobs):
    def test_photos_moved_to_the_media_drive_keep_an_old_copy_on_the_apps_drive(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'a/x.jpg': 'one', 'y.jpg': 'two'})
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 0)
        self.assertEqual((self.root / 'media/photos/immich-library/a/x.jpg').read_text(), 'one')
        old = self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/y.jpg'
        self.assertEqual(old.read_text(), 'two')
        self.assertFalse((self.root / 'ssd/photos/immich-library').exists())
        self.assertFalse((self.root / f'media/nekoserver-new-photos-{ID}').exists())
        for index in (0, 1):
            self.assertEqual(self.saved(index)['locations'], {'photos': 'media'})
        self.assertEqual(self.setups[0]['locations'], {'photos': 'media'})
        self.assertEqual(self.started, [['nekoserver-immich.service']])
        self.assertEqual(
            (last_result(self.root)['state'], last_result(self.root)['kind'], last_result(self.root)['to']),
            ('done', 'photos', 'media'),
        )
        self.assertIsNone(saved_journal(self.root))

    def test_a_copy_that_differs_changes_nothing_and_starts_the_apps_again(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.differ.extend(['x.jpg'])
        self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')
        self.assertEqual(list((self.root / 'media').iterdir()), [])
        self.assertFalse(self.settings[0].exists())
        self.assertEqual(self.started, [['nekoserver-immich.service']])
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertIn('not the same as the original', last_result(self.root)['message'])

    def test_a_place_that_is_not_allowed_is_refused_before_anything(self):
        self.assertEqual(self.run_job('move', kind='backups', to='ssd'), 1)
        self.assertEqual((last_result(self.root)['state'], self.started), ('failed', []))
        self.assertIn('must be on another drive', last_result(self.root)['message'])

    def test_another_job_at_work_is_said(self):
        import fcntl

        with open(self.root / 'operation.lock', 'a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')

    def test_backups_moved_to_an_extra_drive_leave_their_old_place_before_setup(self):
        self.files(self.root / 'media', **{'backups/host.tar': 'h', 'photos/archive/2020.zip': 'z'})
        with mock.patch.object(storage_jobs, 'setup_again', self.no_backups_left):
            self.assertEqual(self.run_job('move', kind='backups', to='d3'), 0)
        self.assertEqual((self.root / 'drives/d3/backups/host.tar').read_text(), 'h')
        self.assertTrue((self.root / f'media/nekoserver-old-backups-{ID}/photos/archive/2020.zip').exists())
        self.assertEqual(self.saved()['locations'], {'backups': 'd3'})

    def no_backups_left(self, job):
        self.assertFalse((self.root / 'media/backups').exists(), 'setup would refuse to mount over them')


class BackAndDeleteTests(Jobs):
    def moved(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.run_job('move', kind='photos', to='media')
        self.files(self.root / 'media/photos/immich-library', **{'new.jpg': 'since'})

    def test_photos_go_back_into_their_old_copy_with_what_changed_since(self):
        self.moved()
        self.assertEqual(self.run_job('back', kind='photos', copy=ID), 0)
        self.assertEqual((self.root / 'ssd/photos/immich-library/new.jpg').read_text(), 'since')
        self.assertTrue((self.root / f'media/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg').exists())
        self.assertFalse((self.root / f'ssd/nekoserver-old-photos-{ID}').exists())
        self.assertEqual(self.saved()['locations'], {'photos': 'ssd'})

    def test_a_way_back_that_differs_leaves_the_old_copy_as_it_was(self):
        self.moved()
        self.differ.extend(['new.jpg'])
        self.assertEqual(self.run_job('back', kind='photos', copy=ID), 1)
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg').exists())
        self.assertTrue((self.root / 'media/photos/immich-library/new.jpg').exists())
        self.assertEqual(self.saved()['locations'], {'photos': 'media'})

    def test_a_way_back_without_room_for_what_changed_is_refused_before_anything(self):
        self.moved()
        held = {'old': 60 * GB, 'now': 200 * GB}
        with mock.patch.object(storage_jobs, 'du', lambda found: held['old' if 'old' in str(found[0]) else 'now']):
            self.assertEqual(self.run_job('back', kind='photos', copy=ID), 1)
        self.assertIn('There is not enough room on', last_result(self.root)['message'])
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg').exists())
        self.assertEqual(self.saved()['locations'], {'photos': 'media'})

    def test_an_old_copy_is_deleted_only_with_its_words(self):
        self.moved()
        old = self.root / f'ssd/nekoserver-old-photos-{ID}'
        self.assertEqual(
            self.run_job('delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='delete it'),
            1,
        )
        self.assertTrue(old.exists())
        self.assertEqual(
            self.run_job(
                'delete_old', kind='photos', copy=self.copy_id('photos'), saved_ok=True, confirm='Delete  Photos'
            ),
            0,
        )
        self.assertFalse(old.exists())
        self.assertEqual([p.name for p in (self.root / 'ssd').iterdir() if p.name.startswith('nekoserver-')], [])


class PowerCutTests(Jobs):
    def cut(self, phase, committed, **undo):
        job = storage_jobs.Job(
            self.request('move', kind='photos', to='media'),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        staging = self.root / f'media/nekoserver-new-photos-{ID}'
        job.journal(phase, committed, staging=str(staging), here='ssd', to='media', **undo)
        return staging

    def resume(self, run=None):
        with mock.patch.object(storage_jobs, 'run', run or mock.Mock()):
            return storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')

    def test_a_cut_during_the_copy_removes_the_new_copy(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        staging = self.cut('copy', False)
        self.files(staging / 'photos/immich-library', **{'x.jpg': 'on'})
        self.assertEqual(self.resume(), 0)
        self.assertFalse(staging.exists())
        self.assertEqual((self.root / 'ssd/photos/immich-library/x.jpg').read_text(), 'one')
        self.assertEqual((last_result(self.root)['state'], last_result(self.root)['power_cut']), ('undone', True))
        self.assertIsNone(saved_journal(self.root))

    def test_the_result_says_whether_its_own_words_name_the_power_cut(self):
        """The page adds "It stopped half way, perhaps because your server restarted." only where the job's words do not say
        so: the result tells it (power_cut_said), in whatever words the job said it."""
        reworded = {'move': 'Le courant a été coupé pendant le changement. Tout est comme avant.'}
        # (The promise's words are another matter: PromiseByItsCode in test_storage_after_commit.)
        for words in (storage_jobs.UNDONE_WORDS, reworded):
            with self.subTest(words=words['move']), mock.patch.object(storage_jobs, 'UNDONE_WORDS', words):
                self.cut('copy', False)
                self.assertEqual(self.resume(), 0)
                result = last_result(self.root)
                self.assertEqual(result['message'], str(words['move']))
                self.assertEqual((result['power_cut'], result['power_cut_said']), (True, True))
                self.flagged.clear()  # the words that say it are not today's here, on purpose
        # Stopped by something else and finished at the start: no power cut, none said.
        self.cut('copy', False)
        stopped = dict(saved_journal(self.root), stopped='the copy stopped')
        storage_jobs.write_state(storage_jobs.JOURNAL, stopped, self.root / 'state')
        self.assertEqual(self.resume(), 0)
        result = last_result(self.root)
        self.assertEqual((result['power_cut'], result['power_cut_said']), (False, False))

    def test_a_cut_during_the_switch_puts_the_new_copy_out_of_the_way_again(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one'})
        self.cut('switch', False, placed=True)
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        print_ = storage_jobs.entry_print(self.root / 'media/photos/immich-library/x.jpg')
        storage_jobs.write_state(f'placed-{ID}.json', {'id': ID, 'placed': [{'x.jpg': print_}]}, self.root / 'state')
        self.assertEqual(self.resume(), 0)
        self.assertFalse((self.root / 'media/photos/immich-library').exists())
        self.assertEqual(last_result(self.root)['state'], 'undone')

    def test_a_cut_after_the_settings_were_written_is_finished_after_docker(self):
        self.cut('start', True)
        ran = mock.Mock()
        self.assertEqual(self.resume(ran), 0)
        argv = ran.call_args[0][0]
        self.assertEqual(
            argv[:4],
            ['systemd-run', '--no-block', '--unit=nekoserver-storage-finish', '--property=After=docker.service'],
        )
        self.assertEqual(argv[-3:], ['finish', f'--config={self.settings[0]}', f'--config={self.settings[1]}'])
        self.assertTrue(saved_journal(self.root)['committed'])

    def test_the_page_is_told_that_the_finish_is_at_work(self):
        self.cut('start', True)
        self.assertEqual(self.resume(), 0)
        result = last_result(self.root)
        self.assertEqual((result['state'], result['message']), ('working', storage_jobs.FINISHING))
        # A finish that could not be started is not said to be at work.
        self.assertEqual(self.resume(mock.Mock(side_effect=RuntimeError('no systemd-run'))), 1)
        self.assertEqual(last_result(self.root)['state'], 'failed')

    def test_the_finish_copies_again_what_was_written_meanwhile_and_retires_the_old_folders(self):
        self.files(self.root / 'ssd/photos/immich-library', **{'x.jpg': 'one', 'late.jpg': 'meanwhile'})
        self.files(self.root / 'media/photos/immich-library', **{'x.jpg': 'one'})
        # Cut after the journal's commit and before the settings were written: the settings
        # on disk still say "ssd"; the finish takes the change from the journal.
        self.cut('start', True, change=[['locations', 'photos', 'media']])
        self.assertEqual(storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run'), 0)
        self.assertEqual(self.setups[0]['locations'], {'photos': 'media'})
        self.assertEqual(self.saved(0)['locations'], {'photos': 'media'})
        self.assertTrue((self.root / 'media/photos/immich-library/x.jpg').exists())
        self.assertEqual((self.root / 'media/photos/immich-library/late.jpg').read_text(), 'meanwhile')
        self.assertTrue((self.root / f'ssd/nekoserver-old-photos-{ID}/photos/immich-library/x.jpg').exists())
        self.assertEqual(last_result(self.root)['state'], 'resumed')
        self.assertIsNone(saved_journal(self.root))

    def test_a_job_cut_before_its_switch_is_undone_without_a_drive_that_is_missing(self):
        self.config['storage']['d3']['uuid'] = 'd3-uuid'
        job = storage_jobs.Job(
            self.request('move', kind='photos', to='d3'),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        job.journal('copy', False, staging='x', here='ssd', to='d3')
        (self.root / 'drives/d3').rmdir()
        # Never held up by the drive; nothing is written on it, and the job is undone.
        self.assertEqual(self.resume(), 0)
        self.assertEqual(last_result(self.root)['state'], 'undone')
        self.assertIn('Extra drive d3 is not connected', last_result(self.root)['message'])
        self.assertIsNone(saved_journal(self.root))


class DriveTests(Jobs):
    def setUp(self):
        super().setUp()
        self.disk = disk('sdc', serial='S-AAAA', children=[part('sdc1', fstype='ext4', uuid='u-new', size=TB4)])
        patch = mock.patch.object(storage_jobs, 'world_now', return_value=world(self.disk))
        patch.start()
        self.addCleanup(patch.stop)

    def asked(self):
        shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
        return {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}

    def test_a_formatted_disk_is_taken_over_as_the_next_extra_drive(self):
        self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 0)
        self.assertEqual(self.saved()['storage']['d4'], {'uuid': 'u-new', 'fstype': 'ext4', 'added': True})
        self.assertEqual(len(self.setups), 1)
        # Nothing is mounted in this test: as with a disk unplugged while setup ran, the
        # job says so, not "ready to use".
        self.assertIn('Plug it in again, then run setup again on your server', last_result(self.root)['message'])

    def test_an_added_drive_whose_setup_fails_on_another_step_is_added(self):
        log = self.root / 'state' / f'setup-{ID}.log'

        def failed(passed):
            def setup(job):
                lines = ['PASS storage', 'PASS capacity', 'PASS docker' if passed else 'FAILED docker', 'FAILED media']
                log.write_text('\n'.join([*lines, 'Finished: 30 of 32 steps done']) + '\n')
                raise RuntimeError('the image download failed')

            return setup

        mounted = mock.patch.object(storage_jobs.os.path, 'ismount', return_value=True)
        with mounted, mock.patch.object(storage_jobs, 'setup_again', failed(True)):
            self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 1)
        self.assertEqual(last_result(self.root)['state'], 'problem')
        self.assertIn('is added and ready to use', last_result(self.root)['message'])
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('d4', self.saved()['storage'])
        # A drive step that failed keeps the job for the next start.
        del self.config['storage']['d4']
        with mounted, mock.patch.object(storage_jobs, 'setup_again', failed(False)):
            self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 1)
        self.assertIn('stopped after the switch', last_result(self.root)['message'])
        self.assertTrue(saved_journal(self.root)['committed'])

    def test_the_new_look_is_written_before_the_job_says_it_ended(self):
        """The page takes the look that is there when it sees the job's end, so the look is
        written before the result: otherwise, after a move, the page would show no "Move
        back" or "Delete the old copy" until Look again was pressed."""
        order = []
        real_result, real_write = storage_jobs.Job.result, storage_jobs.write_state

        def result(job, state, *more, **how):
            order.append('result ' + state)
            return real_result(job, state, *more, **how)

        def write(name, *more, **how):
            if name == storage_jobs.LOOK:
                order.append('look')
            return real_write(name, *more, **how)

        with (
            mock.patch.object(storage_jobs.Job, 'result', result),
            mock.patch.object(storage_jobs, 'write_state', write),
        ):
            self.assertEqual(self.run_job('use', how='take_over', disk=self.asked()), 0)
        self.assertEqual(order[-2:], ['look', 'result done'])
        # A look that can not be made never costs the job its result.
        with mock.patch.object(storage_jobs, 'look', side_effect=OSError('no lsblk')):
            self.assertEqual(self.run_job('release', drive='d4'), 0)
        self.assertEqual(last_result(self.root)['state'], 'done')

    def test_an_erase_needs_the_words_of_the_disk(self):
        with mock.patch.object(storage_jobs, 'erase') as erase:
            self.assertEqual(self.run_job('use', how='erase', disk=self.asked(), confirm='4 TB AAAB'), 1)
        erase.assert_not_called()
        self.assertIn('Type exactly: 4 TB AAAA', last_result(self.root)['advice'])
        self.assertFalse(self.settings[0].exists())

    def test_another_disk_than_the_page_showed_is_refused(self):
        asked = dict(self.asked(), serial='S-OTHER')
        self.assertEqual(self.run_job('use', how='take_over', disk=asked), 1)
        self.assertIn('not plugged in the way the page showed it', last_result(self.root)['message'])

    def test_an_erase_cut_after_the_format_adds_the_drive_only_with_the_ids_it_was_given(self):
        for there, state in ((False, 'undone'), (True, 'resumed')):
            job = storage_jobs.Job(
                self.request('use', how='erase', disk=self.asked()),
                self.config,
                self.settings,
                self.root / 'state',
                self.root / 'run',
            )
            job.journal('format', False, drive='d4', erased={'phase': 'format', 'uuid': 'u-made', 'partuuid': 'p'})
            with (
                mock.patch.object(storage_jobs, 'uuid_there', return_value=there),
                mock.patch.object(storage_jobs, 'run', mock.Mock()),
            ):
                storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')
            if there:
                self.assertTrue(saved_journal(self.root)['committed'])
                self.assertEqual(self.saved()['storage']['d4']['uuid'], 'u-made')
            else:
                self.assertEqual(last_result(self.root)['state'], state)
                self.assertIsNone(saved_journal(self.root))

    def test_a_drive_added_before_a_cut_is_not_called_finished_while_it_is_away(self):
        job = storage_jobs.Job(
            self.request('use', how='take_over', disk=self.asked()),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        job.journal('mount', True, drive='d4', change=[['storage', 'd4', {'uuid': 'u4', 'added': True}]])
        with mock.patch.object(storage_jobs.os.path, 'ismount', return_value=False):
            self.assertEqual(storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run'), 0)
        self.assertIn('Extra drive d4 is set up, but it is not connected now', last_result(self.root)['message'])

    def test_an_extra_drive_with_nothing_on_it_is_given_up(self):
        fstab = self.root / 'fstab'
        line = f'UUID=d3-uuid {self.root}/drives/d3 ext4 defaults,nofail 0 2\n'
        fstab.write_text('UUID=x / ext4 defaults 0 1\n' + line)
        with (
            mock.patch('modules.storage.FSTAB', fstab),
            mock.patch('modules.storage.own_line', lambda f: 'd3' in f[1]),
            mock.patch.object(storage_jobs, 'run', mock.Mock()),
            # Connected when the job looks, unmounted by it (the stand-in `run`) afterwards.
            mock.patch.object(storage_jobs.os.path, 'ismount', mock.Mock(side_effect=[True] + [False] * 20)),
        ):
            mount = self.root / 'drives' / 'd3'
            mount.mkdir(parents=True, exist_ok=True)
            for left in mount.iterdir():
                left.rmdir()
            self.assertEqual(self.run_job('release', drive='d3'), 0)
            self.assertFalse(mount.exists())  # its empty mount folder goes: the name is free again
            self.assertEqual(fstab.read_text(), 'UUID=x / ext4 defaults 0 1\n')
            self.assertNotIn('d3', self.saved()['storage'])
            # Setup runs again, without the drive, so the dashboard, the backups and
            # the checks forget it too (each keeps its own copy of the drives).
            self.assertEqual(['d3' in setup['storage'] for setup in self.setups], [False])
            self.assertEqual(last_result(self.root)['message'], 'Extra drive d3 is no longer used. You can unplug it.')
            # Setup's trouble is said; the drive is given up all the same.
            self.config['storage']['d3'] = {'uuid': 'd3-uuid', 'fstype': 'ext4', 'added': True}
            fstab.write_text('UUID=x / ext4 defaults 0 1\n' + line)

            def no_setup(job):
                raise RuntimeError('setup did not finish')

            with mock.patch.object(storage_jobs, 'setup_again', no_setup):
                self.assertEqual(self.run_job('release', drive='d3'), 1)
            self.assertEqual(last_result(self.root)['state'], 'problem')
            said = last_result(self.root)['message']
            self.assertIn(
                'is no longer used. NekoServer has forgotten it. Nothing on the drive was changed. NekoServer could not run setup again',
                said,
            )  # not connected here
            self.assertIn('sudo bash install.sh', last_result(self.root)['advice'])
            self.assertNotIn('d3', self.saved()['storage'])

    def test_only_the_newest_setup_logs_are_kept(self):
        folder = self.root / 'logs'
        folder.mkdir()
        for n in range(25):
            log = folder / f'setup-{n:02d}.log'
            log.write_text('x')
            os.utime(log, (1_800_000_000 + n, 1_800_000_000 + n))
        (folder / 'result.json').write_text('{}')
        storage_jobs.old_setup_logs_gone(folder)
        left = sorted(p.name for p in folder.iterdir())
        self.assertEqual(len(left), storage_jobs.SETUP_LOGS_KEPT + 1)
        self.assertIn('result.json', left)
        self.assertIn('setup-24.log', left)
        self.assertNotIn('setup-04.log', left)

    def test_a_drive_still_in_use_is_refused_before_anything_changes(self):
        with (
            mock.patch.object(storage_jobs, 'run', mock.Mock(side_effect=RuntimeError('umount: target is busy'))),
            mock.patch.object(storage_jobs.os.path, 'ismount', lambda folder: True),
        ):
            self.assertEqual(self.run_job('release', drive='d3'), 1)
        self.assertIn('It stopped before it changed anything', last_result(self.root)['message'])
        self.assertIsNone(saved_journal(self.root))
        self.assertIn('d3', self.config['storage'])

    def test_no_job_starts_while_an_app_update_is_not_finished(self):
        waits = 'An app update or the monthly check is not finished yet'
        with mock.patch.object(migrate, 'nothing_at_work', return_value=waits):
            self.assertEqual(self.run_job('move', kind='photos', to='media'), 1)
        self.assertEqual(last_result(self.root)['message'], f'{waits}. Nothing was changed.')
        self.assertEqual(last_result(self.root)['promise'], 'nothing_changed')
        self.assertEqual(self.setups, [])

    def test_a_drive_with_data_on_it_is_never_given_up(self):
        self.config['locations']['music'] = 'd3'
        self.assertEqual(self.run_job('release', drive='d3'), 1)
        self.assertIn(
            'Everything in Music is on this drive. First move it to another drive', last_result(self.root)['message']
        )

    def test_a_drive_with_a_media_folder_of_the_person_on_it_is_never_given_up(self):
        self.config['placement'] = {'movies': {'extra': [{'path': str(self.root / 'drives/d3/My films')}]}}
        self.assertEqual(self.run_job('release', drive='d3'), 1)
        self.assertIn('Media folders page', last_result(self.root)['message'])
        self.assertIn('d3', self.config['storage'])

    def test_an_added_drive_cut_before_its_settings_were_written_is_added_at_the_finish(self):
        job = storage_jobs.Job(
            self.request('use', how='take_over', disk=self.asked()),
            self.config,
            self.settings,
            self.root / 'state',
            self.root / 'run',
        )
        entry = {'uuid': 'u-new', 'fstype': 'ext4', 'added': True}
        job.journal('mount', True, drive='d4', change=[['storage', 'd4', entry]])
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            storage_jobs.resume(self.config, self.settings, self.root / 'state', self.root / 'run')
        self.assertEqual(self.saved(0)['storage']['d4'], entry)
        self.assertEqual(storage_jobs.finish(self.config, self.settings, self.root / 'state', self.root / 'run'), 0)
        self.assertEqual(self.setups[0]['storage']['d4'], entry)
        self.assertEqual(last_result(self.root)['state'], 'resumed')

    def test_a_device_of_a_mounted_pool_of_several_is_never_offered(self):
        first = disk('sdc', serial='S-AAAA', children=[part('sdc1', fstype='btrfs', uuid='pool', mountpoints=['/x'])])
        second = disk('sdd', serial='S-BBBB', children=[part('sdd1', fstype='btrfs', uuid='pool')])
        second['maj:min'], second['children'][0]['maj:min'] = '8:48', '8:49'
        rows = storage_jobs.describe(dict(world(first, second), named={}))
        self.assertEqual(storage_jobs.refusal(rows[1], 0)['code'], 'mounted')


class MirrorTests(Jobs):
    """Job D is mirror_add.py's: this file checks the disk and its words, then hands
    it the one erase and the journal."""

    def setUp(self):
        super().setUp()
        self.disk = disk('sdc', serial='S-AAAA', size=TB4)
        self.handed = []
        fake = mock.Mock()
        fake.Context = lambda **named: named
        fake.run_job = lambda request, ctx: (
            self.handed.append(ctx)
            or {
                'state': 'done',
                'message': 'The new drive is in the mirror.',
                'advice': None,
            }
        )
        for patch in (
            mock.patch.dict(sys.modules, mirror_add=fake),
            mock.patch.object(storage_jobs, 'world_now', return_value=world(self.disk)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def asked(self):
        shown = storage_jobs.describe(dict(world(self.disk), named={}))[0]
        return {k: shown[k] for k in ('by_id', 'serial', 'size_bytes')}

    def test_the_mirror_job_gets_the_one_erase_after_the_words_of_the_disk(self):
        self.page_showed(self.disk)
        self.assertEqual(self.run_job('mirror_add', array='md-md0', disk=self.asked(), confirm='4 tb aaaa'), 0)
        self.assertIs(self.handed[0]['refused'], storage_jobs.Refused)
        self.assertEqual(last_result(self.root)['state'], 'done')
        self.assertIsNone(saved_journal(self.root))

    def test_other_words_erase_nothing(self):
        self.assertEqual(self.run_job('mirror_add', array='md-md0', disk=self.asked(), confirm='4 TB'), 1)
        self.assertEqual(self.handed, [])


class ProtectTests(MirrorTests):
    """The media drive's second drive is chosen and confirmed as a mirror's replacement is."""

    def setUp(self):
        super().setUp()
        fake = mock.Mock()
        fake.Context = lambda **named: named
        fake.run_job = lambda row, ctx, tree, disks: (
            self.handed.append(ctx)
            or {'state': 'done', 'message': f'{row["serial"]} is the second drive.', 'advice': None}
        )
        patch = mock.patch.dict(sys.modules, mirror_make=fake)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_mirror_job_gets_the_one_erase_after_the_words_of_the_disk(self):
        self.page_showed(self.disk)
        self.assertEqual(self.run_job('protect', disk=self.asked(), confirm='4 tb aaaa'), 0)
        self.assertIs(self.handed[0]['refused'], storage_jobs.Refused)
        self.assertIs(self.handed[0]['refusal'], storage_jobs.refusal)
        self.assertIsNone(saved_journal(self.root))
        # A new look: the page no longer offers what is done (the harness's look shows no disk).
        self.assertEqual(storage_jobs.read_state(storage_jobs.LOOK, self.root / 'state')['disks'], [])

    def test_other_words_erase_nothing(self):
        self.page_showed(self.disk)
        self.assertEqual(self.run_job('protect', disk=self.asked(), confirm='4 TB'), 1)
        self.assertEqual((self.handed, last_result(self.root)['promise']), ([], 'nothing_erased'))

    def test_a_disk_that_holds_something_else_than_the_page_showed_is_left_alone(self):
        self.page_showed({**self.disk, 'children': [part('sdc1', fstype='ext4', uuid='new-files')]})
        self.assertEqual(self.run_job('protect', disk=self.asked(), confirm='4 TB AAAA'), 1)
        self.assertEqual(self.handed, [])


class SecondYesTests(Jobs):
    """The old media drive, named by the settings as the one to go back to, becomes the second copy
    only with its own record and its own words."""

    def setUp(self):
        super().setUp()
        self.disk = disk('sdc', serial='S-AAAA', size=TB4, children=[part('sdc1', fstype='ext4', uuid='old-1')])
        self.config['storage']['media_hdd']['previous_drive'] = {'uuid': 'old-1'}
        self.record, self.joined = {'old': {'uuid': 'old-1'}}, []
        done = {'state': 'done', 'message': 'On two drives.', 'advice': None}
        for patch in (
            mock.patch('mirror_copy.half_record', side_effect=lambda ctx: self.record),
            mock.patch('mirror_copy.second_yes', side_effect=lambda row, ctx: self.joined.append(row) or done),
            mock.patch.object(storage_jobs, 'world_now', return_value=world(self.disk)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def press(self, confirm='4 TB AAAA', job='protect_join'):
        self.page_showed(self.disk)
        asked = {'by_id': 'ata-WDC WD40EFRX_S-AAAA', 'serial': 'S-AAAA', 'size_bytes': TB4}
        return self.run_job(job, disk=asked, confirm=confirm)

    def test_with_its_record_and_its_words_it_joins(self):
        self.assertEqual(self.press(), 0)
        self.assertEqual(self.joined[0]['serial'], 'S-AAAA')

    def test_other_words_erase_nothing(self):
        self.assertEqual(self.press('4 TB BBBB'), 1)
        self.assertEqual((self.joined, last_result(self.root)['promise']), ([], 'nothing_erased'))

    def test_without_its_record_it_is_refused_as_ever(self):
        self.record = None
        self.assertEqual(self.press(), 1)
        self.assertEqual(self.joined, [])
        self.assertIn('Your files were moved off this drive', last_result(self.root)['message'])

    def test_no_other_job_takes_the_old_drive(self):
        for job in ('protect', 'mirror_add'):
            self.assertEqual(self.press(job=job), 1, job)
            self.assertIn('Your files were moved off this drive', last_result(self.root)['message'], job)


class OutOfTheWayTests(unittest.TestCase):
    """Old copies, new copies at work and copies being deleted sit at a drive's top, where
    no backup, snapshot, app or size check looks;
    only a whole-drive move copies a drive's top, and it waits for a Drives job."""

    # What the nightly and monthly snapshots, the backups and the apps read on a drive.
    READ = ('appdata', 'compose', 'installer', 'secrets', 'gateway', 'cards', 'nekoserver')

    def test_every_kind_of_copy_is_outside_every_folder_something_reads(self):
        from neko_common import LOCATIONS

        root = Path('/srv/nekoserver')
        read = [root / rel for rel in self.READ]
        read += [root / rel for _, rels in LOCATIONS.values() for rel in rels]
        read += [root / rel for rel in storage_jobs.kind_folders('backups')]
        for kind in storage_jobs.KINDS:
            for name in (storage_jobs.OLD_NAME, storage_jobs.NEW_COPY, storage_jobs.DELETING):
                copy = root / name.format(kind=kind, id=ID) / storage_jobs.kind_folders(kind)[0]
                self.assertEqual(copy.relative_to(root).parts[0][:11], 'nekoserver-')
                self.assertFalse([r for r in read if r == copy or r in copy.parents], copy)

    def test_a_folder_in_a_copy_is_never_one_of_the_persons_media_folders(self):
        import existing_media

        with tempfile.TemporaryDirectory() as tmp:
            config = {'data_mount': f'{tmp}/ssd', 'media_mount': f'{tmp}/media'}
            mine = Path(tmp) / 'd3/My films'
            old = Path(tmp) / f'd3/nekoserver-old-movies-{ID}/library/movies'
            for folder in (mine, old):
                folder.mkdir(parents=True)
            self.assertEqual(existing_media.checked_folder(config, str(mine)), str(mine))
            with self.assertRaises(existing_media.Refused) as refused:
                existing_media.checked_folder(config, str(old))
            self.assertEqual(refused.exception.code, 'own')
            with self.assertRaises(RuntimeError):
                existing_media.usable_saved_path(config, 'movies', str(old))

    def test_a_whole_drive_move_waits_for_a_drives_job_that_is_not_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'journal.json').write_text('{}')
            # Never this PC's own record of an unfinished monthly check (the test laptop's
            # answered first).
            with (
                mock.patch.object(storage_jobs, 'STATE', Path(tmp)),
                mock.patch.object(migrate, 'MAINTENANCE_JOURNAL', Path(tmp) / 'no-maintenance.json'),
            ):
                why = migrate.nothing_at_work(lock=Path(tmp) / 'setup.lock')
        self.assertEqual(
            why, 'A change on the Drives page is not finished yet (if it stopped half way, restart your server)'
        )

    def test_a_whole_drive_move_from_another_release_than_the_server_runs_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / 'nekoserver-dashboard.service'
            unit.write_text('ExecStart=/srv/nekoserver/installer/releases/v9.9.9/runtime\n')
            with (
                mock.patch.object(storage_jobs, 'STATE', Path(tmp)),
                mock.patch.object(migrate, 'MAINTENANCE_JOURNAL', Path(tmp) / 'no-maintenance.json'),
                mock.patch('upgrade.installed_units', return_value=[unit]),
            ):
                why = migrate.nothing_at_work(lock=Path(tmp) / 'setup.lock')
        self.assertIn('your server runs another version (nekoserver-dashboard.service shows it)', why)


class WhatTheToolReadsTests(unittest.TestCase):
    """The unit's arguments and the settings name the files the root tool reads: only the
    control service's own request file, and the cards' catalogue inside the apps drive."""

    def test_a_request_is_taken_away_when_its_job_ends_and_never_a_newer_one(self):
        """The control service counts a young request file as a job on its way, so a file
        left after the job would keep the page at "Working on it…" for up to a minute after
        a look that took a second."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'request.json'
            mine = {'format': storage_jobs.FORMAT, 'id': 'a' * 16, 'job': 'look'}
            path.write_text(json.dumps(mine))
            storage_jobs.request_done(str(path), mine)
            self.assertFalse(path.exists())
            storage_jobs.request_done(str(path), mine)  # gone already: nothing to do
            newer = {**mine, 'id': 'b' * 16}
            path.write_text(json.dumps(newer))
            storage_jobs.request_done(str(path), mine)
            self.assertEqual(json.loads(path.read_text()), newer)
            # However the job ends, a refusal and a failure too.
            path.write_text(json.dumps(mine))
            with (
                mock.patch.object(storage_jobs, 'REQUEST', path),
                mock.patch('neko_common.read_settings', return_value={}),
                mock.patch('neko_common.take_places'),
                mock.patch.object(storage_jobs, 'run_request', side_effect=RuntimeError('cut off')),
                # The dashboard's readings are asked of a stand-in, not this computer's systemd.
                mock.patch('neko_common.fresh_readings'),
                self.assertRaises(RuntimeError),
            ):
                storage_jobs.main(['run', '--config', 'x.json', '--request', str(path)])
            self.assertFalse(path.exists())

    def test_a_job_that_ends_asks_for_fresh_readings_for_the_page(self):
        """Otherwise the page shows the drives as they were before the job for up to a minute."""
        import neko_common

        ran = []
        neko_common.fresh_readings(lambda argv, **more: ran.append((argv, more)))
        self.assertEqual(ran[0][0], ['systemctl', 'start', '--no-block', 'nekoserver-dashboard-collect.service'])
        # Never a failure of the job: systemctl missing, or taking too long.
        for error in (OSError('no systemctl'), subprocess.TimeoutExpired('systemctl', 15)):
            neko_common.fresh_readings(mock.Mock(side_effect=error))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'request.json'
            path.write_text(json.dumps({'format': storage_jobs.FORMAT, 'id': 'a' * 16, 'job': 'look'}))
            with (
                mock.patch.object(storage_jobs, 'REQUEST', path),
                mock.patch('neko_common.read_settings', return_value={}),
                mock.patch('neko_common.take_places'),
                mock.patch.object(storage_jobs, 'run_request', return_value=0),
                mock.patch('neko_common.fresh_readings') as asked,
            ):
                self.assertEqual(storage_jobs.main(['run', '--config', 'x.json', '--request', str(path)]), 0)
            asked.assert_called_once_with()

    def test_only_the_control_services_request_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / 'request.json'
            with mock.patch.object(storage_jobs, 'REQUEST', own):
                self.assertEqual(storage_jobs.request_path(str(own)), os.path.realpath(own))
                for other in ('/etc/shadow', f'{tmp}/../request.json', f'{tmp}/other.json'):
                    with self.assertRaises(SystemExit):
                        storage_jobs.request_path(other)
                (Path(tmp) / 'link.json').symlink_to('/etc/hostname')
                with self.assertRaises(SystemExit):
                    storage_jobs.request_path(f'{tmp}/link.json')

    def test_the_cards_catalogue_is_read_only_inside_the_apps_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'ssd'
            folder = data / storage_jobs.SHARED['cards']['folder']
            folder.mkdir(parents=True)
            outside = Path(tmp) / 'elsewhere.sqlite'
            with sqlite3.connect(outside) as db:
                db.execute('CREATE TABLE volumes (filesystem_uuid TEXT)')
                db.execute("INSERT INTO volumes VALUES ('u-card')")
            catalogue = folder / storage_jobs.SHARED['cards']['catalogue']
            catalogue.symlink_to(outside)
            self.assertEqual(storage_jobs.card_uuids({'data_mount': str(data)}), set())
            catalogue.unlink()
            shutil.copy(outside, catalogue)
            self.assertEqual(storage_jobs.card_uuids({'data_mount': str(data)}), {'u-card'})
            for unsafe in ('', 'relative/ssd', f'{data}/../ssd', '/'):
                self.assertEqual(storage_jobs.card_uuids({'data_mount': unsafe}), set())


class PromiseWordsTests(unittest.TestCase):
    def test_the_promise_is_said_only_by_its_code(self):
        """The words that promise nothing was changed are written in one place, PROMISE_WORDS: a
        message that typed them itself would make the promise without its code, which no undo
        could take back."""
        import ast

        tree = ast.parse(Path(storage_jobs.__file__).read_text())
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        typed = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and PROMISES.search(node.value)
        ]
        # Besides, only the frozen forms by which a step's own promise is found in setup's words.
        found_by = storage_jobs.OLD_STEP_PROMISES.pattern
        self.assertEqual(
            sorted(typed),
            sorted([found_by, *(storage_jobs.PROMISE_WORDS[c] for c in storage_jobs.NOTHING_CHANGED_PROMISES)]),
        )

    def test_the_words_around_a_promise_are_joined_as_strings_are(self):
        said = 'The copy stopped.' + storage_jobs.AND_NOTHING_CHANGED
        self.assertEqual(str(said), 'The copy stopped. Nothing was changed.')
        trouble = storage_jobs.JobWords('A drive is full.', detail='[Errno 28] No space left on device')
        joined = said + ' ' + trouble
        self.assertEqual(
            str(joined),
            'The copy stopped. Nothing was changed. A drive is full. Technical detail: [Errno 28] No space left on device',
        )
        # More words go after the detail, as they would after a string; then() puts them before it.
        self.assertTrue(str(joined + ' More.').endswith('on device More.'))
        self.assertIn('A drive is full. More. Technical detail', str(joined.then(' More.')))
        self.assertEqual(str(joined.instead('settings_kept')).split('.')[1], ' Your settings were not changed')
        self.assertEqual(str(said.unpromised()), 'The copy stopped.')
        with self.assertRaises(ValueError):
            said + said  # noqa: B018

    def test_a_quoted_steps_promise_is_said_only_while_the_job_makes_it(self):
        """What setup said when it stopped may end with a step's own "Nothing was changed.": a
        job's words that quote it keep it while the job promises the same, and drop it as soon
        as the job's own promise is taken back or was never made, also from the detail."""
        JobWords, Quoted, quoting = storage_jobs.JobWords, storage_jobs.Quoted, storage_jobs.quoting
        quote = Quoted('its setup ended with a failed step (FAILED storage: No NAS. Nothing was changed.; the log: x)')
        promised = quoting(f'Setup stopped: {quote}.', quote) + storage_jobs.AND_NOTHING_CHANGED
        self.assertEqual(promised.promise, 'nothing_changed')
        self.assertEqual(str(promised).count('Nothing was changed'), 2)
        unsaid = 'Setup stopped: its setup ended with a failed step (FAILED storage: No NAS.; the log: x). '
        self.assertEqual(str(promised.instead('settings_kept')), unsaid + 'Your settings were not changed.')
        self.assertEqual(str(promised.unpromised()), unsaid.rstrip())
        self.assertEqual(str(quoting(f'It stopped: {quote}', quote)), 'It stopped: ' + quote.unpromised)
        # A detail that quotes it, and a quote whose last full stop the words left out.
        detailed = JobWords('The change stopped.', detail=f'{quote}', quoted=[quote])
        self.assertNotIn('Nothing was changed', str(detailed))
        why = Quoted('FAILED photos: the paths differ. Nothing was changed.')
        self.assertEqual(
            str(quoting(f'(Setup could not use them: {str(why).rstrip(".")}).', why)),
            '(Setup could not use them: FAILED photos: the paths differ).',
        )

    def test_the_examples_in_the_docstring_of_job_words(self):
        words = storage_jobs.JobWords('The disk is full. ', 'nothing_changed', '.')
        self.assertEqual(str(words), 'The disk is full. Nothing was changed.')
        kept = 'The disk is full. Your files are still where they were, and your settings were not changed.'
        self.assertEqual(str(words.instead('files_and_settings_kept')), kept)
        step = storage_jobs.Quoted('No NAS. Nothing was changed.')
        words = storage_jobs.JobWords(f'Setup stopped: {step} ', 'nothing_changed', '.', quoted=[step])
        self.assertEqual(str(words.instead('settings_kept')), 'Setup stopped: No NAS. Your settings were not changed.')

    def test_a_steps_promise_is_found_in_setups_plain_words_by_its_frozen_sentences(self):
        """Setup's reasons come back from its log as plain words (also an older release's, from a
        journal): each frozen form a step ends a reason with is taken out whole, and nothing else."""
        dropped = storage_jobs.old_step_promises_dropped
        for said, plain in (
            ('No NAS. Nothing was changed.', 'No NAS.'),
            ('Docker refuses it (x). Nothing was changed', 'Docker refuses it (x).'),
            ('Docker refuses it (x). Nothing was changed; the log: y', 'Docker refuses it (x).; the log: y'),
            ('It could not be read (x); nothing was changed. Try again.', 'It could not be read (x). Try again.'),
            ('Then try again (nothing was changed)', 'Then try again'),
            ('Undone. Everything is as it was before the job.', 'Undone.'),
            ('Nothing was changed yet: a backup runs.', 'Nothing was changed yet: a backup runs.'),
            ('so nothing was changed in it.', 'so nothing was changed in it.'),
        ):
            self.assertEqual(dropped(said), plain)


class UnitTests(unittest.TestCase):
    FACTS = {
        'unit': 'nekoserver-storage.service',
        'resume': 'nekoserver-storage-resume.service',
        'folder': '/run/nekoserver-control/storage',
        'request': 'request.json',
        'state': '/etc/nekoserver-backups/storage',
        'journal': 'journal.json',
    }

    def test_a_job_waits_for_a_docker_that_is_starting_but_not_for_ever(self):
        now = [0.0]
        starting = iter([True, True, False])
        clock = {'sleep': lambda s: now.__setitem__(0, now[0] + s), 'clock': lambda: now[0]}
        storage_jobs.docker_settled(lambda: next(starting), **clock)
        self.assertEqual(now[0], 4)
        storage_jobs.docker_settled(lambda: True, **clock)  # it waits for a missing drive
        self.assertEqual(now[0], 4 + storage_jobs.DOCKER_WAIT)

    def test_the_job_runs_this_release_with_both_settings_and_the_resume_comes_before_docker(self):
        from modules import dashboard

        with mock.patch.dict(dashboard.SHARED, storage_jobs=self.FACTS):
            units = dashboard.storage_units('/srv/nekoserver', '/home/neko/my-config.json')
        bundle = f'/srv/nekoserver/installer/releases/v{dashboard.VERSION}'
        job = units['nekoserver-storage.service']
        self.assertIn(
            f'ExecStart=/usr/bin/python3 -Es {bundle}/storage_jobs.py run --config {bundle}/config.json '
            '--config "/home/neko/my-config.json" --request /run/nekoserver-control/storage/request.json\n',
            job,
        )
        self.assertIn('TimeoutStartSec=infinity', job)
        # A scan runs also while Docker waits for a missing drive.
        self.assertNotIn('docker', job)
        self.assertNotIn('[Install]', job)
        resume = units['nekoserver-storage-resume.service']
        # Before the apps and the shared folders: nothing writes at a new place before an undo there.
        self.assertIn('Before=docker.service smb.service smbd.service nmb.service nmbd.service\n', resume)
        self.assertIn('ConditionPathExists=/etc/nekoserver-backups/storage/journal.json\n', resume)
        self.assertIn('storage_jobs.py resume --config', resume)
        self.assertIn('WantedBy=multi-user.target', resume)


if __name__ == '__main__':
    unittest.main()
