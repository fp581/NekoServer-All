"""The sixth outside review of the drive jobs (bug ledger rows 917 to 924), each finding run with the
REAL rsync (test_storage_real_rsync's harness), as the reviewer's scripts ran it:

- 917: Delete without the tick proves everything the delete removes is somewhere else, also what is
  outside the kind's folders (at the copy's top, in another folder, in another kind's folder); what
  can not be proven (a comparison that stopped, any rsync exit code but 0, a missing or empty
  current place) is never read as "all there".
- 918, 919: a kept new copy that holds what is not the job's, or that failed its check, needs the
  tick, on the page and on the server.
- 920: what is saved into a copy while it is compared is never deleted unchecked.
- 921: a delete never crosses onto another drive connected inside what it deletes.
- 922: Move back refuses before anything when the folders it moves into are not empty.
- 923: the words (Try again, NekoServer's own notes, one file, a Move back that set files aside).
- 924: the safety checks no test held before (M1, M2, M4, M5, M6, M14, M15, M20, M21)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ctypes
import errno
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402
from tests.foreign_files import PowerCut, tree_listing  # noqa: E402
from tests.test_storage_jobs import ID, last_result, promises_nothing_changed, saved_journal  # noqa: E402
from tests.test_storage_real_rsync import ID2, ID3, ID4  # noqa: E402
from tests.test_storage_review4 import UP  # noqa: E402
from tests.test_storage_review5 import Review5  # noqa: E402

KEPT_WORDS = 'delete kept films and shows'
# Names a family's files really have, and names that break careless code.
ODD = {
    'two\nlines.txt': 'a name with a line break',
    '-rf --delete.txt': 'a name like an option',
    'bad \udcff byte.txt': 'a name that is not text',
    'with spaces in it.txt': 'a name with spaces',
}


class Review6(Review5):
    def versions(self):
        """Every file's bytes on every drive (a version is kept while its bytes are somewhere)."""
        found = set()
        for name in ('ssd', 'media', 'drives'):
            for path in (self.root / name).rglob('*'):
                if path.is_file() and not path.is_symlink():
                    found.add(path.read_bytes())
        return found

    def drives_now(self):
        return tree_listing(*(self.root / name for name in ('ssd', 'media', 'drives')))

    def old_copy(self):
        return self.root / 'media' / storage_jobs.OLD_NAME.format(kind='movies', id=ID)

    def row(self):
        [copy_] = self.look_rows()[0]
        return copy_

    def delete(self, row, **fields):
        return self.job('delete_old', ID2, kind='movies', copy=row['id'], confirm=row['delete_words'], **fields)

    def nothing_deleted(self, before, code):
        """A refused delete: its words say nothing was deleted, and the drives are exactly as they were."""
        result = last_result(self.root)
        self.assertEqual(code, 1, result)
        self.assertIn('deleted nothing', result['message'].replace('Nothing was deleted', 'deleted nothing'))
        self.assertEqual(result['promise'], 'nothing_deleted', 'by its code too')
        self.assertEqual(self.drives_now(), before)
        self.assertIsNone(saved_journal(self.root))

    def kept_copy(self, written=None):
        """An undo after the switch (setup refused d3): the films stay on the media drive, and the new
        copy on d3 is kept and listed (a move's new copy: its delete without the tick checks it)."""
        self.files(self.root / 'media', **UP, **{'library/movies/Old (1990)/o.mkv': 'old film, only once'})
        self.refused(written=written or {'library/movies/New (2026)/n.mkv': 'written by Radarr after the switch'})
        self.config = self.saved()
        [row] = [r for r in self.look_rows()[1] if r['path'].endswith(f'nekoserver-new-movies-{ID}')]
        return row

    def kept_row(self, path):
        [row] = [r for r in self.look_rows()[1] if r['path'] == path]
        return row


class OutsideTheKindsFolders(Review6):
    """917: what is outside the kind's folders is never deleted unchecked."""

    def plant_outside(self):
        old = self.old_copy()
        self.files(old, **{'my-notes.txt': 'notes kept only here', 'library/extras/home video.mkv': 'only here'})
        self.files(old, **{f'library/{name}': text for name, text in ODD.items()})
        self.files(old, **{'library/downloads/music/album.flac': 'a song download, only here'})
        os.symlink('my-notes.txt', old / 'a link')
        (old / 'an empty folder/deeper').mkdir(parents=True)
        os.link(old / 'library/movies/Up (2009)/Up.mkv', old / 'a hard link.mkv')

    def test_the_page_asks_for_the_tick_and_the_delete_without_it_deletes_nothing(self):
        self.moved()
        self.plant_outside()
        row = self.row()
        self.assertEqual(row['newer_words'], storage_jobs.NEWER_WORDS['outside'])
        self.assertIsNone(row['back_why_not'])  # Move back never moves these, so it stays offered
        before = self.drives_now()
        self.nothing_deleted(before, self.delete(row))
        message = last_result(self.root)['message']
        self.assertIn(
            '9 files in this old copy are missing from Films and shows now, or differ from the versions there, for '
            'example',
            message,
        )
        self.assertIn('only_here', json.dumps(storage_jobs.newer_why(self.state)))

    def test_each_outside_entry_alone_stops_the_delete(self):
        self.moved()
        old = self.old_copy()
        plants = {
            'top': lambda: self.files(old, **{'note.txt': 'only here'}),
            'other folder': lambda: self.files(old, **{'library/extras/x.mkv': 'only here'}),
            'other kind': lambda: self.files(old, **{'library/downloads/music/a.flac': 'only here'}),
            'link': lambda: os.symlink('/nowhere', old / 'link'),
            'link to a folder': lambda: os.symlink('library', old / 'folder link'),
            'odd name': lambda: self.files(old, **{'bad \udcff\nname': 'only here'}),
        }
        for what, plant in plants.items():
            with self.subTest(what=what):
                plant()
                before = self.drives_now()
                self.nothing_deleted(before, self.delete(self.row(), saved_ok=False))
                for entry in list(old.iterdir()):
                    if entry.name != 'library':
                        entry.unlink() if entry.is_symlink() or entry.is_file() else shutil.rmtree(entry)
                for extra in ('library/extras', 'library/downloads/music'):
                    shutil.rmtree(old / extra, ignore_errors=True)
                for entry in (old / 'library').iterdir():
                    if entry.name not in ('movies', 'tv', 'downloads'):
                        entry.unlink() if entry.is_symlink() or entry.is_file() else shutil.rmtree(entry)
                storage_jobs.note_newer(self.state, str(old), held=False)

    def test_empty_folders_alone_do_not_stop_it(self):
        self.moved()
        (self.old_copy() / 'empty/deeper').mkdir(parents=True)
        (self.old_copy() / 'library/downloads/music').mkdir(parents=True)
        row = self.row()
        self.assertIsNone(row['newer_words'])
        self.assertEqual(self.delete(row), 0, last_result(self.root))
        self.assertFalse(self.old_copy().exists())

    def test_inside_the_kinds_folders_odd_names_links_specials_and_a_file_now_a_folder(self):
        self.moved(**{'library/movies/F (2000)/f.nfo': 'a file at first'})
        films = self.old_copy() / 'library/movies'
        cases = {
            'odd names': lambda: self.files(films, **{f'Odd/{name}': text for name, text in ODD.items()}),
            'a link': lambda: os.symlink('Up (2009)/Up.mkv', films / 'a link'),
            'a hard link': lambda: os.link(films / 'Up (2009)/Up.mkv', films / 'Up (2009)/Up again.mkv'),
            'a named pipe': lambda: os.mkfifo(films / 'a pipe'),
        }
        for what, plant in cases.items():
            with self.subTest(what=what):
                plant()
                before = self.drives_now()
                self.nothing_deleted(before, self.delete(self.row()))
                for extra in ('Odd', 'a link', 'Up (2009)/Up again.mkv', 'a pipe'):
                    path = films / extra
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    elif os.path.lexists(path):
                        path.unlink()
                storage_jobs.note_newer(self.state, str(self.old_copy()), held=False)
        with self.subTest(what='at the new place a folder where the old copy has a file'):
            now = self.d3 / 'library/movies/F (2000)/f.nfo'
            now.unlink()
            self.files(now, inner='a folder now')
            before = self.drives_now()
            self.nothing_deleted(before, self.delete(self.row()))


class NotProvenIsNeverAllThere(Review6):
    """917, M1, M2, M5: what could not be compared is never read as "all there"."""

    def setUp(self):
        super().setUp()
        self.moved()

    def test_a_missing_current_folder(self):
        aside = self.root / 'aside'
        os.rename(self.d3 / 'library/movies', aside)
        self.addCleanup(lambda: aside.exists() and shutil.rmtree(aside))
        before = self.drives_now()
        self.nothing_deleted(before, self.delete(self.row()))
        self.assertIn(
            '1 file in this old copy is missing from Films and shows now, or differs from the version there: '
            'library/movies/Up (2009)/Up.mkv.',
            last_result(self.root)['message'],
        )

    def test_a_missing_current_folder_and_a_link_only_in_the_copy(self):
        os.symlink('Up (2009)', self.old_copy() / 'library/movies/the link')
        aside = self.root / 'aside'
        os.rename(self.d3 / 'library/movies', aside)
        self.addCleanup(lambda: aside.exists() and shutil.rmtree(aside))
        found = storage_jobs.only_here(self.saved(), 'movies', self.old_copy())
        self.assertEqual(sorted(found), ['library/movies/Up (2009)/Up.mkv', 'library/movies/the link'])

    def test_an_empty_current_folder(self):
        shutil.rmtree(self.d3 / 'library/movies/Up (2009)')
        before = self.drives_now()
        versions = self.versions()
        self.nothing_deleted(before, self.delete(self.row()))
        self.assertEqual(self.versions(), versions)

    def test_rsync_exit_code_23_a_folder_it_could_not_read(self):
        locked = self.old_copy() / 'library/movies/Locked (2001)'
        self.files(locked, **{'l.mkv': 'only here, in a folder rsync can not read'})
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        code = self.delete(self.row())
        locked.chmod(0o755)
        self.assertEqual(code, 1)
        self.assertIn('could not compare this old copy', last_result(self.root)['message'])
        self.assertTrue((locked / 'l.mkv').exists())
        self.assertTrue(self.old_copy().is_dir())

    def rsync_ending(self, how):
        """The real rsync, whose comparison (--dry-run) then ends `how` (a shell line)."""
        bin_ = self.root / 'bin'
        bin_.mkdir(exist_ok=True)
        real = shutil.which('rsync')
        (bin_ / 'rsync').write_text(
            f'#!/bin/sh\ncase "$*" in *--dry-run*) "{real}" "$@"; {how};; esac\nexec "{real}" "$@"\n'
        )
        (bin_ / 'rsync').chmod(0o755)
        return mock.patch.dict(os.environ, {'PATH': f'{bin_}:{os.environ["PATH"]}'})

    def test_rsync_exit_code_24_and_a_comparison_killed(self):
        self.files(self.old_copy(), **{'library/movies/Only (2001)/o.mkv': 'only here'})
        for how in ('exit 24', 'exit 23', 'kill -9 $$'):
            with self.subTest(how=how), self.rsync_ending(how):
                before = self.drives_now()
                self.nothing_deleted(before, self.delete(self.row()))
                self.assertIn('could not compare', last_result(self.root)['message'])

    def test_rsync_exit_code_24_with_everything_there_still_deletes_nothing(self):
        with self.rsync_ending('exit 24'):
            before = self.drives_now()
            self.nothing_deleted(before, self.delete(self.row()))

    def test_a_stopped_comparison_is_known_by_its_exit_code_never_by_its_words(self):
        """The line that says the comparison did not finish is for people: in other words, the
        comparison still counts as stopped, and what the copy would lose as not proven."""
        self.files(self.old_copy(), **{'library/movies/Only (2001)/o.mkv': 'only here'})
        real = migrate.differences

        def reworded(*given, **named):
            with mock.patch.object(migrate, 'COMPARISON_STOPPED', 'chopped short'):
                return real(*given, **named)

        with self.rsync_ending('exit 23'), mock.patch.object(migrate, 'differences', reworded):
            self.assertIsNone(storage_jobs.only_here(self.config, 'movies', self.old_copy()))

    def test_a_current_place_on_a_drive_that_is_away(self):
        self.files(self.old_copy(), **{'library/movies/Only (2001)/o.mkv': 'only here'})
        row = self.row()
        self.unplug('d3')
        self.assertIsNone(storage_jobs.only_here(self.config, 'movies', self.old_copy()))
        self.assertEqual(self.delete(row), 1)
        self.assertTrue((self.old_copy() / 'library/movies/Only (2001)/o.mkv').exists())

    def test_a_tick_that_is_not_true_is_no_tick(self):
        """M21: saved_ok must be exactly true to skip the check."""
        self.files(self.old_copy(), **{'library/movies/Only (2001)/o.mkv': 'only here'})
        for value in (1, 'yes', 'true', [True]):
            with self.subTest(value=value):
                before = self.drives_now()
                self.nothing_deleted(before, self.delete(self.row(), saved_ok=value))


class KeptCopyNotTheJobs(Review6):
    """918: a new copy the undo kept because something not the job's was found in it."""

    def test_it_needs_the_tick_and_its_words_promise_no_check(self):
        self.files(self.root / 'media', **UP)

        def cut(*_given, **_named):
            raise PowerCut

        with (
            mock.patch.object(migrate, 'stop_writers', cut),
            mock.patch.object(storage_jobs, 'undo_move', cut),
            self.assertRaises(PowerCut),
        ):
            self.job('move', ID, kind='movies', to='d3')
        staging = self.d3 / f'nekoserver-new-movies-{ID}'
        self.files(staging, **{'Family photos 2019/IMG_0001.jpg': 'a photo copied here, only here'})
        self.assertEqual(self.resume(), 0)
        self.assertIn("may hold files that are not NekoServer's", last_result(self.root)['message'])
        [entry] = [e for e in storage_jobs.kept_entries(self.state) if e['path'] == str(staging)]
        self.assertIs(entry.get('foreign'), True)
        row = self.kept_row(str(staging))
        self.assertIs(row['needs_tick'], True)
        self.assertNotIn('checks', row['words'])
        self.assertEqual(row['words'], storage_jobs.KEPT_WORDS_OF['new_copy_tick'])
        before = self.drives_now()
        code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS)
        self.nothing_deleted(before, code)
        self.assertIn('Set-aside files may be the only copy', last_result(self.root)['message'])
        # Even with no record of it, the check without the tick finds the photo.
        self.assertEqual(storage_jobs.only_here(self.saved(), 'movies', staging), ['Family photos 2019/IMG_0001.jpg'])
        self.assertEqual(
            self.job('delete_old', ID4, kind='movies', copy=row['id'], confirm=KEPT_WORDS, saved_ok=True), 0
        )
        self.assertFalse(staging.exists())


class KeptCopyThatFailedItsCheck(Review6):
    """919, M6: a kept new copy whose check failed needs the tick, and is then deletable."""

    def test_after_a_failed_check_the_page_and_the_server_ask_for_the_tick(self):
        row = self.kept_copy()
        self.assertIs(row['needs_tick'], False)
        # The family deletes a film from Jellyfin: it is now only in the kept copy.
        shutil.rmtree(self.root / 'media/library/movies/Old (1990)')
        before = self.drives_now()
        self.nothing_deleted(before, self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS))
        self.assertIn(
            '1 file in this copy is missing from Films and shows now, or differs from the version there: '
            'library/movies/Old (1990)/o.mkv.',
            last_result(self.root)['message'],
        )
        row = self.kept_row(row['path'])
        self.assertIs(row['needs_tick'], True)
        self.assertEqual(row['words'], storage_jobs.KEPT_WORDS_OF['new_copy_tick'])
        self.assertIsNone(row['delete_why_not'])
        before = self.drives_now()
        self.nothing_deleted(before, self.job('delete_old', ID4, kind='movies', copy=row['id'], confirm=KEPT_WORDS))
        self.assertIn('Tick that you have looked at them', last_result(self.root)['advice'])
        self.assertEqual(
            self.job('delete_old', ID4, kind='movies', copy=row['id'], confirm=KEPT_WORDS, saved_ok=True), 0
        )
        self.assertFalse(Path(row['path']).exists())
        self.assertNotIn(row['path'], storage_jobs.newer_why(self.state))

    def test_one_that_passes_its_check_is_deleted_without_the_tick(self):
        row = self.kept_copy()
        self.assertEqual(self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS), 0)
        self.assertFalse(Path(row['path']).exists())


class SavedDuringTheCheck(Review6):
    """920: a file saved into the copy while it is compared stops the delete."""

    def writing_during(self, folder, rel, text):
        real = migrate.differences

        def differences(source, target, **named):
            found = real(source, target, **named)
            if str(folder) in str(source):
                self.files(folder, **{rel: text})
            return found

        return mock.patch.object(migrate, 'differences', differences)

    def test_an_old_copy(self):
        self.moved()
        row = self.row()
        with self.writing_during(self.old_copy(), 'library/movies/Wedding (2026)/w.mkv', 'the wedding, only here'):
            code = self.delete(row)
        self.assertEqual(code, 1)
        self.assertIn('while NekoServer was checking it', last_result(self.root)['message'])
        self.assertTrue((self.old_copy() / 'library/movies/Wedding (2026)/w.mkv').exists())
        self.assertEqual(storage_jobs.newer_why(self.state).get(str(self.old_copy())), 'changed')
        self.assertIsNone(saved_journal(self.root))

    def test_a_kept_new_copy(self):
        row = self.kept_copy()
        path = Path(row['path'])
        with self.writing_during(path, 'library/movies/Up (2009)/Up.mkv.part', 'being copied in, only here'):
            code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS)
        self.assertEqual(code, 1)
        self.assertIn('while NekoServer was checking them', last_result(self.root)['message'])
        self.assertTrue((path / 'library/movies/Up (2009)/Up.mkv.part').exists())
        self.assertFalse(list(self.d3.glob('nekoserver-deleting-*')))


LIBC = ctypes.CDLL(None, use_errno=True)
MS_BIND, MS_REC, MS_PRIVATE = 4096, 16384, 1 << 18


def mount(source, target, fs, flags=0, data=None):
    if LIBC.mount(source and source.encode(), str(target).encode(), fs and fs.encode(), flags, data and data.encode()):
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(target))


def mounts_of_its_own(uid, gid):
    """In a child process: a user and mount namespace of its own (as `unshare -rm` makes), the
    caller mapped to root in it, and its mounts kept from the computer's."""
    os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNS)
    Path('/proc/self/setgroups').write_text('deny')
    Path('/proc/self/uid_map').write_text(f'0 {uid} 1')
    Path('/proc/self/gid_map').write_text(f'0 {gid} 1')
    mount(None, '/', None, MS_REC | MS_PRIVATE)


def own_mounts():
    """Whether this computer lets a test have mounts of its own and really mount in them: tried in
    a child process, which ends at once, with the same steps the tests take (a tmpfs and a bind
    mount on a temporary folder). Some computers allow the namespace but refuse the mounts."""
    if not hasattr(os, 'unshare'):
        return False
    uid, gid = os.getuid(), os.getgid()
    with tempfile.TemporaryDirectory() as folder:
        disk, bound = Path(folder, 'disk'), Path(folder, 'bound')
        disk.mkdir()
        bound.mkdir()
        pid = os.fork()
        if pid == 0:
            try:
                mounts_of_its_own(uid, gid)
                mount('tmpfs', disk, 'tmpfs', 0, 'size=1m')
                (disk / 'probe').write_text('probe')
                mount(str(disk), bound, None, MS_BIND)
                os._exit(0 if (bound / 'probe').exists() else 1)
            except BaseException:  # noqa: BLE001
                os._exit(1)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


OWN_MOUNTS = own_mounts()


@unittest.skipUnless(OWN_MOUNTS, 'this computer gives a test no mounts of its own (unshare -rm)')
class AnotherDriveInside(Review6):
    """921: a drive connected inside what a delete removes (a real tmpfs, or a bind mount of a folder
    on the same filesystem), in a child process with mounts of its own."""

    def in_own_mounts(self, work):
        """`work()` run in a child with its own user and mount namespace; its JSON answer returned."""
        reader, writer = os.pipe()
        uid, gid = os.getuid(), os.getgid()
        pid = os.fork()
        if pid == 0:
            os.close(reader)
            answer = {}
            try:
                mounts_of_its_own(uid, gid)
                answer = work()
            except BaseException as error:  # noqa: BLE001
                answer = {'error': repr(error)}
            finally:
                os.write(writer, json.dumps(answer).encode())
                os._exit(0)
        os.close(writer)
        with os.fdopen(reader) as stream:
            text = stream.read()
        os.waitpid(pid, 0)
        answer = json.loads(text)
        self.assertNotIn('error', answer, answer)
        return answer

    def other_disk(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        mount('tmpfs', folder, 'tmpfs', 0, 'size=1m')
        (folder / 'home.mkv').write_text('only here, on another disk')

    def test_an_old_copy_delete_refuses_up_front_with_or_without_the_tick(self):
        self.moved()
        inside = self.old_copy() / 'library/movies/Extra'

        def work():
            self.other_disk(inside)
            said = []
            for tick in (False, True):
                before = self.drives_now()
                code = self.delete(self.row(), saved_ok=tick)
                said.append([code, last_result(self.root)['message'], self.drives_now() == before])
            return {'said': said, 'there': (inside / 'home.mkv').exists(), 'journal': saved_journal(self.root)}

        answer = self.in_own_mounts(work)
        for code, message, same in answer['said']:
            self.assertEqual(code, 1)
            self.assertEqual(
                message,
                f'Another drive is connected inside this folder: {os.path.realpath(inside)}. Disconnect it first. '
                'Nothing was deleted.',
            )
            self.assertTrue(same)
        self.assertTrue(answer['there'])
        self.assertIsNone(answer['journal'])

    def test_another_filesystem_found_without_the_mount_table(self):
        """A computer whose mount table can not be read: the walk still finds the other filesystem."""
        self.moved()
        inside = self.old_copy() / 'library/movies/Extra'

        def work():
            self.other_disk(inside)
            with mock.patch('neko_common.mount_table', return_value=None):
                found = storage_jobs.drive_inside(self.old_copy())
            return {'found': str(found)}

        self.assertEqual(self.in_own_mounts(work)['found'], str(inside))

    def test_a_bind_mount_of_the_same_filesystem(self):
        self.moved()
        theirs = self.root / 'theirs'
        self.files(theirs, **{'mine.mkv': 'the person bound this folder in, only here'})
        inside = self.old_copy() / 'library/movies/Bound'

        def work():
            inside.mkdir()
            mount(str(theirs), inside, None, MS_BIND)
            code = self.delete(self.row(), saved_ok=True)
            return {'code': code, 'message': last_result(self.root)['message'], 'there': (theirs / 'mine.mkv').exists()}

        answer = self.in_own_mounts(work)
        self.assertEqual(answer['code'], 1)
        self.assertIn('Another drive is connected inside this folder', answer['message'])
        self.assertTrue(answer['there'])

    def test_the_start_gives_a_half_deleted_folder_its_name_back(self):
        """A delete renamed before a drive was connected inside it: the start never deletes across it,
        and never leaves a change that fails at every start."""
        self.moved()
        old = self.old_copy()
        gone = old.with_name(storage_jobs.DELETING.format(kind='movies', id=ID))
        os.rename(old, gone)
        storage_jobs.write_state(
            storage_jobs.JOURNAL,
            {
                'id': ID2,
                'job': 'delete_old',
                'phase': 'delete',
                'committed': True,
                'request': {'id': ID2, 'job': 'delete_old', 'kind': 'movies', 'copy': 'x'},
                'undo': {'deleting': str(gone), 'original': str(old), 'renamed': True},
            },
            self.state,
        )
        inside = gone / 'library/movies/Extra'

        def work():
            self.other_disk(inside)
            code = self.resume()
            result = last_result(self.root)
            return {
                'code': code,
                'result': [result['state'], result['message']],
                'journal': saved_journal(self.root),
                'named_back': old.is_dir() and not gone.exists(),
                'there': (old / 'library/movies/Extra/home.mkv').exists(),
                'film': (old / 'library/movies/Up (2009)/Up.mkv').exists(),
            }

        answer = self.in_own_mounts(work)
        self.assertEqual(answer['code'], 0)
        self.assertEqual(answer['result'][0], 'failed')
        self.assertIn(
            'NekoServer did not finish deleting the old copy. Another drive is connected', answer['result'][1]
        )
        self.assertIn('It is back where it was', answer['result'][1])
        self.assertIsNone(answer['journal'])
        self.assertTrue(answer['named_back'] and answer['there'] and answer['film'], answer)

    def test_a_waiting_delete_gives_it_its_name_back(self):
        self.moved()
        old = self.old_copy()
        gone = old.with_name(storage_jobs.DELETING.format(kind='movies', id=ID))
        os.rename(old, gone)
        storage_jobs.wait_for(self.state, {'job': 'delete_old', 'deleting': str(gone), 'place': 'media'})

        def work():
            self.other_disk(gone / 'library/movies/Extra')
            storage_jobs.waiting_work(self.saved(), self.state, out=lambda *_: None)
            return {'named_back': old.is_dir() and not gone.exists(), 'waiting': storage_jobs.waiting(self.state)}

        answer = self.in_own_mounts(work)
        self.assertTrue(answer['named_back'])
        self.assertEqual(answer['waiting'], [])


class KeptCopyTick(Review6):
    """918, 919: each reason a kept new copy needs the tick holds on its own."""

    def kept_by_hand(self, foreign=False, **files):
        copy_ = self.d3 / f'nekoserver-new-movies-{ID}'
        self.files(copy_, **files)
        entry = {'kind': 'movies', 'job': ID, 'place': 'd3', 'path': str(copy_), 'step': 'new_copy'}
        entry.update({'foreign': True} if foreign else {})
        entry['print'] = storage_jobs.kept_print(entry)
        storage_jobs.kept_save(self.state, [entry])
        return self.kept_row(str(copy_))

    def test_found_holding_what_is_not_the_jobs(self):
        row = self.kept_by_hand(foreign=True, **{'library/movies/Up (2009)/Up.mkv': 'up'})
        self.assertIs(row['needs_tick'], True)

    def test_holding_files_outside_the_kinds_folders(self):
        row = self.kept_by_hand(**{'library/movies/Up (2009)/Up.mkv': 'up', 'notes.txt': 'only here'})
        self.assertIs(row['needs_tick'], True)
        self.assertEqual(row['words'], storage_jobs.KEPT_WORDS_OF['new_copy_tick'])

    def test_one_changed_since_it_was_set_aside_is_refused_before_anything_moves(self):
        row = self.kept_by_hand(**{'library/movies/Up (2009)/Up.mkv': 'up'})
        self.files(Path(row['path']), **{'library/movies/New/n.mkv': 'saved into it later'})
        row = self.kept_row(row['path'])  # the page shows why it is not offered; a request sent anyway
        self.assertIn('changed after NekoServer set them aside', row['delete_why_not'])
        before = self.drives_now()
        code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS, saved_ok=True)
        self.nothing_deleted(before, code)
        self.assertIn('changed after NekoServer set them aside', last_result(self.root)['message'])

    def test_neither(self):
        row = self.kept_by_hand(**{'library/movies/Up (2009)/Up.mkv': 'up'})
        self.assertIs(row['needs_tick'], False)


class AnotherDriveInsideEveryDelete(Review6):
    """921: the same guard for a set-aside delete and for an undo's new copy (the mount table said by
    a stand-in here; AnotherDriveInside has the real mounts)."""

    def test_a_set_aside_delete(self):
        row = self.kept_copy()
        inside = Path(row['path']) / 'library/movies/Extra'
        before = self.drives_now()
        with mock.patch.object(storage_jobs, 'drive_inside', return_value=inside):
            code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS, saved_ok=True)
        self.nothing_deleted(before, code)
        self.assertIn(f'Another drive is connected inside this folder: {inside}.', last_result(self.root)['message'])

    def test_an_undo_keeps_its_new_copy(self):
        self.files(self.root / 'media', **UP)
        staging = self.d3 / f'nekoserver-new-movies-{ID}'
        real = storage_jobs.drive_inside
        with (
            mock.patch.object(storage_jobs, 'drive_inside', lambda f: f if Path(f) == staging else real(f)),
            mock.patch.object(migrate, 'differences', lambda *_a, **_k: ['>f+++++++++ differs']),
        ):
            self.assertEqual(self.job('move', ID, kind='movies', to='d3'), 1)
        self.assertTrue(staging.is_dir())
        [entry] = [e for e in storage_jobs.kept_entries(self.state) if e['path'] == str(staging)]
        self.assertIs(entry['foreign'], True)


class MoveBackIntoFolderInTheWay(Review6):
    """922: Move back refuses before it copies or stops anything when the folders it moves into hold
    files, and the page does not offer it then."""

    def test_refused_up_front(self):
        self.moved()
        stray = self.root / 'media/library/movies'
        self.files(stray, **{'Stray (2026)/s.mkv': 'put at the old place later'})
        row = self.row()
        self.assertIn(f'{stray} already holds files (Stray (2026))', row['back_why_not'])
        self.argvs.clear()
        stopped = mock.Mock(side_effect=AssertionError('no app may be stopped'))
        before = self.drives_now()
        with mock.patch.object(migrate, 'stop_writers', stopped):
            code = self.job('back', ID2, kind='movies', copy=ID)
        result = last_result(self.root)
        self.assertEqual(code, 1)
        self.assertTrue(result['message'].endswith('The Drives page shows these files. Nothing was changed.'))
        self.assertTrue(promises_nothing_changed(result), 'by its code too')
        self.assertNotIn('set aside', result['message'])
        self.assertEqual(self.argvs, [])  # not one copy
        self.assertEqual(self.drives_now(), before)
        self.assertEqual(storage_jobs.kept_entries(self.state), [])

    def test_a_stopped_move_back_that_set_nothing_aside_says_none(self):
        self.moved()
        with mock.patch.object(migrate, 'differences', lambda *_a, **_k: ['>f+++++++++ differs']):
            self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 1)
        message = last_result(self.root)['message']
        self.assertIn('The old copy on Media and backups drive was being brought up to date', message)
        self.assertNotIn('set aside', message)
        self.assertNotIn('Set-aside', message)

    def test_what_an_undone_move_back_left_is_said_on_that_drive(self):
        job = storage_jobs.Job(
            {'format': storage_jobs.FORMAT, 'id': ID2, 'job': 'back', 'kind': 'movies', 'copy': ID},
            self.config,
            self.settings,
            self.state,
            self.root / 'run',
        )
        job.journal('copy', False, to='media', left=['/x/a'], left_count=1, changed=['/x/b'], changed_count=1)
        words = storage_jobs.left_words(job)
        self.assertNotIn('new place', words)
        self.assertIn('On Media and backups drive, NekoServer found things it had not put there', words)


class Words(Review6):
    """923."""

    def test_try_again_says_try_again(self):
        self.files(self.root / 'media', **UP)

        def setup(job):
            if job.config['locations'].get('movies') == 'd3':
                raise PowerCut

        with mock.patch.object(storage_jobs, 'setup_again', setup), self.assertRaises(PowerCut):
            self.job('move', ID, kind='movies', to='d3')
        self.config = self.saved()
        with mock.patch.object(storage_jobs, 'run', mock.Mock()):
            self.assertEqual(self.job('retry', ID3), 0, last_result(self.root))
        message = last_result(self.root)['message']
        self.assertIn('NekoServer finished it when you pressed Retry.', message)
        self.assertNotIn('started again', message)

    def test_own_notes_on_the_system_drive(self):
        for name in ('.result.json-1a2b3c4d', 'journal.json', 'kept.json', 'old-movies-0123456789abcdef.json'):
            with self.subTest(name=name):
                plain, _ = storage_jobs.trouble(OSError(errno.EIO, 'Input/output error', name), self.config)
                self.assertEqual(
                    plain,
                    'The system drive, where NekoServer keeps its own notes, could not be read or written. It may be '
                    'failing.',
                )
        plain, _ = storage_jobs.trouble(OSError(errno.EIO, 'Input/output error', str(self.d3 / 'x')), self.config)
        self.assertEqual(plain, 'Extra drive d3 could not be read or written. It may be failing.')

    def test_a_finished_move_back_that_set_files_aside_says_so(self):
        self.moved(**{'library/movies/A/poster.jpg': 'poster A v1'})
        (self.d3 / 'library/movies/A/poster.jpg').write_text('poster A v2, longer')
        self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 0, last_result(self.root))
        message = last_result(self.root)['message']
        kept = [e['path'] for e in storage_jobs.kept_entries(self.state) if e['step'] == 'back']
        self.assertTrue(kept)
        self.assertIn(
            f'that version is set aside in {kept[0]}. The Drives page lists it under Set-aside files.', message
        )

    def test_counts(self):
        def files(n):
            return storage_jobs.counted(n, storage_jobs.FILES, count=storage_jobs.number(n))

        self.assertEqual(files(1), '1 file')
        self.assertEqual(files(2), '2 files')
        self.assertEqual(files(1200), '1,200 files')


class NoRecordNeedsTheTick(Review6):
    """The reviewer's doubt: an old copy no record names (rc.12 made it) is offered for delete only
    with the tick; without it the server proves every file in it is elsewhere first."""

    def test_the_page_asks_for_the_tick_and_the_server_checks(self):
        self.moved()
        for record in self.state.glob('old-*.json'):
            record.unlink()
        self.files(self.old_copy(), **{'library/movies/Only (2001)/o.mkv': 'only here'})
        row = self.row()
        self.assertEqual(row['newer_words'], storage_jobs.NEWER_WORDS['no_record'])
        before = self.drives_now()
        self.nothing_deleted(before, self.delete(row))
        self.assertEqual(self.delete(self.row(), saved_ok=True), 0)
        self.assertFalse(self.old_copy().exists())


class SafetyChecksHeld(Review6):
    """924: the checks the sixth review's mutations showed no test held."""

    def test_m4_a_link_only_in_the_copy_is_counted(self):
        self.moved()
        os.symlink('Up (2009)/Up.mkv', self.old_copy() / 'library/movies/the link')
        before = self.drives_now()
        self.nothing_deleted(before, self.delete(self.row()))
        self.assertIn('library/movies/the link', last_result(self.root)['message'])

    def test_m14_move_back_undone_never_renames_over_a_name_taken_meanwhile(self):
        self.moved()
        old = self.old_copy()
        real_copy = migrate.copy

        def copy(*given, **named):
            if not old.exists():
                self.files(old, **{'taken.txt': 'someone took the name meanwhile'})
            return real_copy(*given, **named)

        with (
            mock.patch.object(migrate, 'copy', copy),
            mock.patch.object(migrate, 'differences', lambda *_a, **_k: ['>f+++++++++ differs']),
        ):
            self.assertEqual(self.job('back', ID2, kind='movies', copy=ID), 1)
        self.assertEqual((old / 'taken.txt').read_text(), 'someone took the name meanwhile')
        staging = old.with_name(storage_jobs.NEW_COPY.format(kind='movies', id=ID2))
        self.assertTrue((staging / 'library/movies/Up (2009)/Up.mkv').exists())
        self.assertIsNone(saved_journal(self.root))

    def test_m15_cancel_keeps_and_lists_a_half_undone_new_copy(self):
        self.files(self.root / 'media', **UP)

        def cut(*_given, **_named):
            raise PowerCut

        with (
            mock.patch.object(migrate, 'stop_writers', cut),
            mock.patch.object(storage_jobs, 'undo_move', cut),
            self.assertRaises(PowerCut),
        ):
            self.job('move', ID, kind='movies', to='d3')
        stuck = saved_journal(self.root)
        storage_jobs.write_state(storage_jobs.JOURNAL, {**stuck, 'tried_again': True}, self.state)
        read_only = OSError(errno.EROFS, 'Read-only file system', str(self.d3))
        with mock.patch.object(storage_jobs, 'undo_move', mock.Mock(side_effect=read_only)):
            self.assertEqual(self.job('give_up', ID3), 1)
        staging = self.d3 / f'nekoserver-new-movies-{ID}'
        self.assertTrue(staging.is_dir())
        self.assertIn(str(staging), [r['path'] for r in self.look_rows()[1]])

    def test_m20_a_set_aside_delete_that_fails_puts_back_what_it_moved(self):
        self.files(self.d3, **{'library/movies/A/a.mkv': 'a, only here', 'library/movies/B/b.mkv': 'b, only here'})
        folder = self.d3 / 'library/movies'
        entry = {'kind': 'movies', 'job': ID, 'place': 'd3', 'path': str(folder), 'step': 'left', 'names': ['A', 'B']}
        entry['print'] = storage_jobs.kept_print(entry)
        storage_jobs.kept_save(self.state, [entry])
        self.config['locations']['movies'] = 'media'
        self.save_config()
        [row] = self.look_rows()[1]
        real_rename, calls = os.rename, []

        def rename(source, target, *more, **named):
            calls.append(source)
            if len(calls) == 2:
                raise OSError(errno.EIO, 'Input/output error', str(source))
            return real_rename(source, target, *more, **named)

        with mock.patch.object(storage_jobs.os, 'rename', rename):
            code = self.job('delete_old', ID3, kind='movies', copy=row['id'], confirm=KEPT_WORDS, saved_ok=True)
        self.assertEqual(code, 1)
        self.assertEqual((folder / 'A/a.mkv').read_text(), 'a, only here')
        self.assertEqual((folder / 'B/b.mkv').read_text(), 'b, only here')
        self.assertFalse(list(self.d3.glob('nekoserver-deleting-*')))


if __name__ == '__main__':
    unittest.main()
