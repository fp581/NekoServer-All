"""The foreign file sentinel (tests/foreign_files.py) catches what it is for: an owner's file
removed, replaced or changed, a link followed, a "nothing was changed" that is not true, and a
job that removes the owner's files at one of its steps."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import foreign_files  # noqa: E402


class Plain:
    """The test, with subTest a plain block: unittest's own records a failure inside it and
    goes on, so assertRaises around every_step would never see one."""

    def __init__(self, test):
        self.test = test

    def subTest(self, **_params):
        return contextlib.nullcontext()

    def __getattr__(self, name):
        return getattr(self.test, name)


class SentinelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.place, self.outside = self.root / 'place', self.root / 'outside'
        (self.place / 'films').mkdir(parents=True)
        self.outside.mkdir()
        self.sentinel = foreign_files.Sentinel(self, self.outside)

    def fails(self):
        return self.assertRaises(AssertionError)

    def test_it_plants_at_the_top_one_level_down_and_in_the_colliding_names(self):
        planted = self.sentinel.plant([self.place], colliding=['nekoserver-new-movies-0123'])
        folders = {p.parent for p in planted}
        self.assertLessEqual({self.place, self.place / 'films', self.place / 'nekoserver-new-movies-0123'}, folders)
        self.assertTrue(any(p.is_symlink() for p in planted))
        self.sentinel.assert_untouched()

    def test_a_removed_a_replaced_and_a_changed_file_are_each_caught(self):
        for change in (
            lambda p: p.unlink(),
            lambda p: (p.unlink(), p.write_text(p.name)),  # same name, a new file
            lambda p: os.chmod(p, 0o600),
        ):
            with self.subTest(change=change):
                sentinel = foreign_files.Sentinel(self, self.outside)
                planted = next(p for p in sentinel.plant([self.place]) if p.suffix == '.txt')
                change(planted)
                with self.fails():
                    sentinel.assert_untouched()

    def test_a_link_followed_to_its_target_is_caught(self):
        link = next(p for p in self.sentinel.plant([self.place]) if p.is_symlink())
        link.write_text('written through the link')
        with self.fails():
            self.sentinel.assert_untouched()

    def test_nothing_was_changed_is_only_said_of_an_unchanged_tree(self):
        before = foreign_files.tree_hash(self.place)
        foreign_files.assert_unchanged_when_said(
            self, 'Nothing was changed.', before, foreign_files.tree_hash(self.place)
        )
        (self.place / 'films/new.mkv').write_text('x')
        after = foreign_files.tree_hash(self.place)
        foreign_files.assert_unchanged_when_said(self, 'Your films are on Extra drive d3 now.', before, after)
        # A Drives job's result is held to its promise's code, in whatever words it says it.
        moved = {'message': 'Your films are on Extra drive d3 now.', 'promise': None}
        foreign_files.assert_unchanged_when_said(self, moved, before, after)
        promised = [
            {'message': 'The copy stopped. Nothing was changed.', 'promise': 'nothing_changed'},
            {'message': "La copie s'est arrêtée. Rien n'a été changé.", 'promise': 'nothing_changed'},
            {'message': 'Undone. Everything is as it was before.', 'promise': 'as_before'},
        ]
        # A move's line in the terminal (no record) by migrate's promise words.
        for said in (*promised, 'The copy stopped. Nothing was changed.', 'the old drive, unchanged'):
            with self.subTest(said=said), self.fails():
                foreign_files.assert_unchanged_when_said(self, said, before, after)

    def test_every_step_catches_a_retry_that_removes_what_the_owner_added(self):
        """A toy job in two steps whose retry empties its folder first (as rsync --delete would)."""
        place = self.root / 'job'

        class Job:
            def first(self):
                (place / 'a').write_text('a')

            def second(self):
                (place / 'b').write_text('b')

        job = Job()

        def scene():
            shutil.rmtree(place, ignore_errors=True)
            place.mkdir()
            return foreign_files.Sentinel(self, self.outside)

        def run():
            job.first()
            job.second()

        def careless_retry():
            shutil.rmtree(place)
            place.mkdir()
            run()

        steps = foreign_files.Steps((job, 'first'), (job, 'second'))
        with self.fails():
            foreign_files.every_step(
                Plain(self),
                steps,
                scene,
                run,
                careless_retry,
                owner_adds=lambda s: s.plant([place]),
                modes=('failure',),
            )
        # A retry that only adds what is missing passes.
        foreign_files.every_step(self, steps, scene, run, run, owner_adds=lambda s: s.plant([place]))


if __name__ == '__main__':
    unittest.main()
