"""The copy of a drive move (migrate.copy and migrate.differences) run with the REAL rsync on small
folders, with the names a family's films, shows, music and downloads really have: every command
line the code can build is run once here, so an option set rsync refuses, or a name it reads as a
pattern, shows up in this test and not on a family's server. Skipped, with the reason, where rsync
is not installed (it is on the CI runners and on every NekoServer)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import itertools
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import migrate  # noqa: E402

RSYNC_MISSING = shutil.which('rsync') is None
SKIP_WORDS = 'rsync is not installed here: the real copy can not be run'

# Names a library really holds, and the ones that break a pattern or a command line: spaces,
# brackets, parentheses, an apostrophe, accents, a leading dash, a backslash, a star, a question
# mark, a line break, and a name of 250 bytes (the longest most filesystems take is 255).
ODD_NAMES = (
    'The Matrix (1999)',
    'Some Show S01 [1080p]',
    "Ocean's Eleven (2001).mkv",
    'Amélie (2001)',
    'Sigur Rós - ( ) [Live]',
    '-rf --delete',
    'back\\slash',
    'star*name',
    'what?.flac',
    'two\nlines',
    'L' * 246 + '.mkv',
)


def make(root, files):
    """`files` ({path: text}) written under `root`."""
    for rel, text in files.items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def tree(root):
    """{path: text} of every file under `root` (links as '-> target')."""
    found = {}
    for path in sorted(Path(root).rglob('*')):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            found[rel] = '-> ' + os.readlink(path)
        elif path.is_file():
            found[rel] = path.read_text()
    return found


@unittest.skipIf(RSYNC_MISSING, SKIP_WORDS)
class RealRsync(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name)
        self.source, self.target = self.root / 'source', self.root / 'target'
        self.source.mkdir()
        self.target.mkdir()
        self.said = []

    def copy(self, **options):
        migrate.copy(self.source, self.target, out=self.said.append, **options)

    def kept_folder(self, name='kept-1'):
        folder = self.root / name
        folder.mkdir()
        return folder


class EveryCommandLine(RealRsync):
    def test_every_option_set_the_code_can_build_runs_with_odd_names(self):
        """Each pass of every Drives job and of the terminal move: an ordinary pass, one again
        (checksums), the last one that deletes, each with or without another kind's folder left
        out; and the non-deleting pass with a list of names, a folder for what it replaces and
        the newer file left alone, in every combination the callers use."""
        files = {f'{name}/in it [1].txt': name for name in ODD_NAMES}
        files['music/kept by the other kind.flac'] = 'music'
        ordinary = itertools.product((False, True), (False, True), ((), ('music',)))
        for final, again, skip in ordinary:
            with self.subTest(final=final, again=again, skip=skip):
                shutil.rmtree(self.target)
                self.target.mkdir()
                make(self.source, files)
                (self.target / 'music').mkdir()
                self.copy(final=final, again=again, skip=skip)
                wanted = {k: v for k, v in files.items() if not (skip and k.startswith('music/'))}
                self.assertEqual(tree(self.target), wanted)
                self.assertEqual(migrate.differences(self.source, self.target, skip=skip), [])
        n = 0
        for only, keep, newest in itertools.product((None, list(ODD_NAMES)), (False, True), (False, True)):
            with self.subTest(only=only is not None, keep_in=keep, newest=newest):
                n += 1
                shutil.rmtree(self.target)
                self.target.mkdir()
                keep_in = self.kept_folder(f'kept-{n}') if keep else None
                self.copy(only=only, keep_in=keep_in, newest=newest, skip=('music',))
                wanted = {k: v for k, v in files.items() if not k.startswith('music/')}
                self.assertEqual(tree(self.target), wanted)

    def test_a_list_of_ten_thousand_names_has_no_command_line_limit(self):
        names = [f"Episode [{n}] it's here.mkv" for n in range(10_000)]
        for name in names:
            (self.source / name).write_text('x')
        (self.source / 'not named.mkv').write_text('x')
        self.copy(only=names)
        self.assertEqual(len(list(self.target.iterdir())), 10_000)
        self.assertFalse((self.target / 'not named.mkv').exists())

    def test_only_the_names_listed_are_copied_and_the_list_file_is_removed(self):
        make(self.source, {'Up (2009)/Up.mkv': 'film', 'Cars [2006]/Cars.mkv': 'film', 'left.mkv': 'x'})
        made = []
        real = tempfile.mkstemp

        def mkstemp(*args, **named):
            held = real(*args, **named)
            made.append(held[1])
            return held

        with mock.patch.object(tempfile, 'mkstemp', mkstemp):
            self.copy(only=['Up (2009)', 'Cars [2006]'])
        self.assertEqual(sorted(tree(self.target)), ['Cars [2006]/Cars.mkv', 'Up (2009)/Up.mkv'])
        self.assertEqual(len(made), 1)
        self.assertFalse(os.path.exists(made[0]), 'the list of names is removed after the copy')

    def test_an_empty_list_copies_nothing(self):
        make(self.source, {'a.mkv': 'x'})
        self.copy(only=[])
        self.assertEqual(tree(self.target), {})

    def test_a_link_named_in_the_list_is_copied_as_a_link(self):
        make(self.source, {'real/film.mkv': 'x'})
        (self.source / 'link [to real]').symlink_to('real')
        self.copy(only=['link [to real]'])
        self.assertEqual(tree(self.target), {'link [to real]': '-> real'})


class WhatIsReplacedIsKept(RealRsync):
    def test_a_replaced_file_goes_into_the_new_folder_under_its_path(self):
        make(self.target, {'Some Show [1080p]/e1.mkv': 'the older version'})
        make(self.source, {'Some Show [1080p]/e1.mkv': 'the version that wins, longer'})
        kept = self.kept_folder()
        self.copy(keep_in=kept)
        self.assertEqual(tree(self.target), {'Some Show [1080p]/e1.mkv': 'the version that wins, longer'})
        self.assertEqual(tree(kept), {'Some Show [1080p]/e1.mkv': 'the older version'})

    def test_two_passes_each_with_its_own_folder_lose_no_version(self):
        make(self.target, {'budget.ods': 'V0, only here'})
        make(self.source, {'budget.ods': 'V1 from the source'})
        first, second = self.kept_folder('kept-1'), self.kept_folder('kept-2')
        self.copy(keep_in=first)
        make(self.source, {'budget.ods': 'V2, saved between the passes'})
        self.copy(keep_in=second)
        self.assertEqual(tree(self.target), {'budget.ods': 'V2, saved between the passes'})
        self.assertEqual(tree(first), {'budget.ods': 'V0, only here'})
        self.assertEqual(tree(second), {'budget.ods': 'V1 from the source'})

    def test_a_folder_that_already_holds_something_is_refused_before_rsync(self):
        """rsync overwrites a file of the same name in its backup folder (seen with the real one):
        the copy takes only a new, empty folder, so an earlier kept version can never be lost."""
        kept = self.kept_folder()
        (kept / 'budget.ods').write_text('an earlier kept version')
        with mock.patch.object(migrate, 'run') as ran, self.assertRaises(ValueError):
            self.copy(keep_in=kept)
        ran.assert_not_called()
        self.assertEqual((kept / 'budget.ods').read_text(), 'an earlier kept version')
        with self.assertRaises(ValueError):
            self.copy(keep_in=self.root / 'not made')

    def test_rsync_itself_overwrites_a_kept_file_which_is_why_each_pass_has_its_own_folder(self):
        kept = self.kept_folder()
        (kept / 'doc.ods').write_text('EARLIER KEPT')
        make(self.target, {'doc.ods': 'at the target'})
        make(self.source, {'doc.ods': 'new'})
        migrate.run([*migrate.RSYNC, '--backup', f'--backup-dir={kept}', f'{self.source}/', f'{self.target}/'])
        self.assertEqual((kept / 'doc.ods').read_text(), 'at the target')

    def test_a_newer_file_at_the_target_is_left_and_nothing_is_kept(self):
        make(self.target, {'f.mkv': 'newer at the target'})
        make(self.source, {'f.mkv': 'older'})
        os.utime(self.source / 'f.mkv', (1, 1))
        kept = self.kept_folder()
        self.copy(keep_in=kept, newest=True)
        self.assertEqual(tree(self.target), {'f.mkv': 'newer at the target'})
        self.assertEqual(tree(kept), {})

    def test_a_file_at_the_target_where_the_source_has_a_folder_is_kept(self):
        make(self.target, {'Extras': 'a file of that name'})
        make(self.source, {'Extras/clip.mkv': 'x'})
        kept = self.kept_folder()
        self.copy(keep_in=kept)
        self.assertEqual(tree(self.target), {'Extras/clip.mkv': 'x'})
        self.assertEqual(tree(kept), {'Extras': 'a file of that name'})

    def test_a_folder_at_the_target_where_the_source_has_a_file_stops_the_pass_and_stays(self):
        make(self.target, {'Extras/only here.mkv': 'only here'})
        make(self.source, {'Extras': 'a file now'})
        kept = self.kept_folder()
        with self.assertRaises(migrate.CopyStopped) as stopped:
            self.copy(keep_in=kept)
        self.assertEqual(stopped.exception.code, 23)
        self.assertFalse(stopped.exception.full)
        self.assertEqual(tree(self.target), {'Extras/only here.mkv': 'only here'})

    def test_links_are_kept_as_links_both_ways(self):
        (self.target / 'was a link').symlink_to('/nowhere')
        make(self.target, {'was a file': 'only here'})
        make(self.source, {'was a link': 'a file now'})
        (self.source / 'was a file').symlink_to('elsewhere')
        kept = self.kept_folder()
        self.copy(keep_in=kept)
        self.assertEqual(tree(kept), {'was a file': 'only here', 'was a link': '-> /nowhere'})

    def test_a_deleting_pass_never_takes_a_list(self):
        with self.assertRaises(ValueError):
            self.copy(final=True, only=['a'])

    def test_a_deleting_pass_sets_aside_what_it_replaces_and_deletes(self):
        """Move back's last pass into an old copy (the fifth review, D2b): rsync's --backup with --delete
        moves every file it replaces or deletes into the kept folder."""
        make(self.source, {'a.mkv': 'new'})
        make(self.target, {'a.mkv': 'old version', 'gone.mkv': 'deleted at the source'})
        kept = self.kept_folder()
        self.copy(final=True, keep_in=kept)
        self.assertEqual((self.target / 'a.mkv').read_text(), 'new')
        self.assertFalse((self.target / 'gone.mkv').exists())
        self.assertEqual((kept / 'a.mkv').read_text(), 'old version')
        self.assertEqual((kept / 'gone.mkv').read_text(), 'deleted at the source')


class ErrorsAsTheyReallyAre(RealRsync):
    def test_a_place_it_can_not_write_to_stops_the_pass_and_is_not_taken_for_a_full_drive(self):
        """rsync makes a folder it copies into writable again itself, so the target is made in a
        folder it may not write to: rsync ends with code 11, the same code as a full drive."""
        if os.geteuid() == 0:
            self.skipTest('root writes into a read-only folder')
        make(self.source, {'Up (2009)/Up.mkv': 'film'})
        parent = self.root / 'read-only'
        parent.mkdir(mode=0o500)
        self.addCleanup(parent.chmod, 0o700)
        with self.assertRaises(migrate.CopyStopped) as stopped:
            migrate.copy(self.source, parent / 'target', out=self.said.append)
        self.assertEqual(stopped.exception.code, 11)
        self.assertFalse(stopped.exception.full)
        self.assertIn('Permission denied', str(stopped.exception))
        self.assertTrue(any('Permission denied' in line for line in self.said), "rsync's own words are passed on")

    def test_a_file_it_can_not_read_stops_the_pass(self):
        if os.geteuid() == 0:
            self.skipTest('root reads a file nobody may read')
        make(self.source, {'secret.mkv': 'x', 'other.mkv': 'y'})
        (self.source / 'secret.mkv').chmod(0)
        self.addCleanup((self.source / 'secret.mkv').chmod, 0o600)
        with self.assertRaises(migrate.CopyStopped) as stopped:
            self.copy()
        self.assertEqual(stopped.exception.code, 23)
        self.assertEqual(tree(self.target), {'other.mkv': 'y'})

    def test_a_full_drive_is_known_as_full(self):
        """rsync filling the drive half-way: a stand-in rsync copies the small files with the real
        one, then says what rsync says on a full drive and ends with its code 11."""
        make(self.source, {'small.srt': 's', 'big.mkv': 'b' * 4096})
        bin_ = self.root / 'bin'
        bin_.mkdir()
        real = shutil.which('rsync')
        (bin_ / 'rsync').write_text(
            '#!/bin/sh\n'
            f'"{real}" --max-size=100 "$@"\n'
            'echo \'rsync: [receiver] write failed on "big.mkv": No space left on device (28)\' >&2\n'
            "echo 'rsync error: error in file IO (code 11) at receiver.c(381) [receiver=3.2.7]' >&2\n"
            'exit 11\n'
        )
        (bin_ / 'rsync').chmod(0o755)
        with mock.patch.dict(os.environ, {'PATH': f'{bin_}:{os.environ["PATH"]}'}):
            with self.assertRaises(migrate.CopyStopped) as stopped:
                self.copy()
        self.assertTrue(stopped.exception.full)
        self.assertEqual(stopped.exception.code, 11)
        self.assertIn('the drive it writes to is full', str(stopped.exception))
        self.assertEqual(tree(self.target), {'small.srt': 's'})

    def test_a_person_s_name_is_never_made_a_pattern(self):
        for name in ('Some Show [1080p]', 'star*', 'q?', 'back\\slash', 'with space'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                migrate.excluded([name])
        self.assertEqual(migrate.excluded(['music', 'tv-shows']), ['--exclude=/music', '--exclude=/tv-shows'])


if __name__ == '__main__':
    unittest.main()
