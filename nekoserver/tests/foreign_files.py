"""The foreign file sentinel: a job leaves alone what is not its own.

The owner's rule for every job that copies, moves or deletes: it records exactly what it made
and only reverses or replaces that; whatever it can not prove is its own stays as it was. This
helper checks that rule from the outside, the same way for every job:

- Sentinel.plant puts the owner's files where a job works: a file, a folder with a file in it
  and a link at the top of each place and one level down (in each folder already there), plus
  names that collide with the job's own naming scheme. It notes each one's bytes, mode and
  inode, and the link's target (a file outside every place, which must never be followed).
- Sentinel.assert_untouched checks each one is still there, exactly as it was.
- tree_hash and assert_unchanged_when_said: a result that promises nothing was changed (by its
  promise's code; a move's terminal line by migrate's promise words) may only be said of places
  whose whole tree is as it was before.
- Steps and every_step run a job once per step, with a failure at step N (or a power cut at
  step N, then the resume), let the owner add files before the retry, then check nothing of
  theirs was touched: one loop covers a job.

A power cut is a BaseException raised at the step: nothing the job does after it runs, except
its `finally` blocks, which Python still runs. A job that writes a promise in a `finally` is
therefore not tested by the power-cut mode for that promise."""

import contextlib
import hashlib
import os
import re
import stat
import uuid
from pathlib import Path
from unittest import mock


class Failure(RuntimeError):
    """A step that fails the ordinary way (a disk error, a refusal): the job's own error
    handling runs."""


class PowerCut(BaseException):
    """The power goes off at a step: the job's error handling does not run."""


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _seen(path):
    """What is noted of one planted item: its kind, inode, mode, and its bytes' hash or its
    link's target (a named pipe or a device is never opened: reading one waits forever)."""
    held = os.lstat(path)
    if stat.S_ISLNK(held.st_mode):
        content = os.readlink(path)
    elif not stat.S_ISREG(held.st_mode):
        content = None
    else:
        content = _digest(path)
    return held.st_ino, held.st_mode, content


class Sentinel:
    """The owner's files planted where a job works, and the check that they stayed."""

    def __init__(self, test, outside):
        """`outside`: a folder outside every place the job touches, for the links' target."""
        self.test, self.items = test, {}
        self.target = Path(outside) / f'link-target-{uuid.uuid4().hex[:8]}.txt'
        self.target.write_text('the target of an owner\'s link: never followed, never changed')
        self.target_seen = _seen(self.target)

    def plant(self, roots, colliding=(), mine=lambda folder: False):
        """Plant the owner's things at the top of each of `roots` and one level down (in
        each folder already there but those `mine(folder)` says are the job's own), and
        `colliding` (names, made as folders holding a file) at the top of the first root.
        Returns the paths planted."""
        planted = []
        for root in map(Path, roots):
            found = sorted(root.iterdir()) if root.is_dir() else []
            below = [p for p in found if p.is_dir() and not p.is_symlink() and not mine(p)]
            for folder in (root, *below):
                planted += self._plant_in(folder)
        for name in colliding:
            folder = Path(roots[0]) / name
            folder.mkdir(parents=True, exist_ok=True)
            planted.append(self._note(folder / f'owner-{uuid.uuid4().hex[:8]}.txt', 'in a colliding name'))
        return planted

    def _plant_in(self, folder):
        tag = uuid.uuid4().hex[:8]
        folder.mkdir(parents=True, exist_ok=True)
        inner = folder / f'owner-{tag}-folder'
        inner.mkdir()
        link = folder / f'owner-{tag}-link'
        os.symlink(self.target, link)
        return [
            self._note(folder / f'owner-{tag}.txt', 'an owner\'s file'),
            self._note(inner / 'kept.txt', 'a file in an owner\'s folder'),
            self._noted(inner),
            self._noted(link),
        ]

    def _note(self, path, text):
        path.write_text(f'{text}: {path.name}')
        os.chmod(path, 0o640)
        return self._noted(path)

    def _noted(self, path):
        self.items[Path(path)] = _seen(path)
        owner_wrote(self.test, path)
        return Path(path)

    def assert_untouched(self):
        """Every planted item is still there with the same inode, mode and bytes (a link with
        the same target), and the links' target was never written through them."""
        for path, before in self.items.items():
            self.test.assertTrue(os.path.lexists(path), f'the owner\'s {path} was removed')
            self.test.assertEqual(_seen(path), before, f'the owner\'s {path} was changed or replaced')
        self.test.assertEqual(_seen(self.target), self.target_seen, 'a link was followed and its target changed')


def tree_hash(*roots):
    """One hash of everything under `roots`: each entry's path, kind, mode, and its bytes or
    its link's target (links never followed)."""
    return hashlib.sha256(repr(sorted(tree_listing(*roots))).encode()).hexdigest()


def owner_wrote(test, path):
    """What the owner (or an app) put at `path`, and each folder above it, noted for a test harness
    that checks a job's promises (test_storage_jobs.Jobs.promise_checked: `not_the_jobs`), so a file
    the test writes in the middle of a job is not taken for the job's change."""
    noted = getattr(test, 'not_the_jobs', None)
    if noted is None:
        return
    path = Path(path)
    for item in (path, *path.parents):
        if os.path.lexists(item):
            noted.add((str(item), *_seen(item)[1:]))


def tree_listing(*roots):
    """Everything under `roots` as a set of (path, mode, bytes' hash or link target), so two
    listings show what was added and what went (links never followed)."""
    found = set()
    for root in map(Path, roots):
        for top, folders, files in os.walk(root):
            for name in folders + files:
                path = Path(top) / name
                found.add((str(path), *_seen(path)[1:]))
    return found


def promises_unchanged(said):
    """Whether `said` promises the places were left as they were: a Drives job's result by its
    promise's code (storage_jobs.JobWords), never its words; a move's line in the terminal
    (migrate.py, which keeps no record of what it said) by migrate's own promise words."""
    import migrate
    import storage_jobs

    if isinstance(said, dict):
        return said.get('promise') in storage_jobs.NOTHING_CHANGED_PROMISES
    words = str(said or '').casefold()
    return migrate.NOTHING_CHANGED.casefold() in words or bool(re.search(rf'\b{migrate.UNCHANGED}\b', words))


def assert_unchanged_when_said(test, said, before, after):
    """`said` (a Drives job's result, or a move's line) may promise nothing was changed only when
    the tree hash `after` equals the one taken `before`."""
    if promises_unchanged(said):
        test.assertEqual(before, after, f'said {said!r}, but the places changed')


class Steps:
    """The steps of a job: calls to the functions named (pairs of an object and an attribute
    name), counted across all of them in the order they come. failing_at(n, error) makes the
    n-th call raise `error` instead of running."""

    def __init__(self, *functions):
        self.functions = functions

    @contextlib.contextmanager
    def failing_at(self, n, error):
        calls = [0]

        def wrapped(real):
            def step(*args, **kwargs):
                calls[0] += 1
                if calls[0] - 1 == n:
                    raise error
                return real(*args, **kwargs)

            return step

        with contextlib.ExitStack() as stack:
            for owner, name in self.functions:
                stack.enter_context(mock.patch.object(owner, name, wrapped(getattr(owner, name))))
            yield calls

    def count(self, run):
        """How many steps `run` takes when nothing fails."""
        with self.failing_at(-1, None) as calls:
            run()
        return calls[0]


MODES = ('failure', 'power cut')


def every_step(test, steps, scene, run, retry, resume=None, owner_adds=None, modes=MODES):
    """For each step N of the job, and each mode, as a subTest: `scene()` makes a fresh world
    and returns its Sentinel (with what it planted); `run()` runs the job with step N failing
    (mode "failure", a Failure the job handles) or the power going off there (mode "power
    cut": then `resume()`, the job's start-up repair); `owner_adds(sentinel)` lets the owner
    put files where the job works; `retry()` tries the job again. Then nothing the owner
    planted may have been touched. `retry` and `resume` may assert more of their own."""
    if resume is None:
        modes = tuple(m for m in modes if m != 'power cut')
    scene()  # its own steps (clearing the last world away) are not the job's
    total = steps.count(run)
    test.assertGreater(total, 0, 'the job took no step that can fail')
    for n in range(total):
        for mode in modes:
            with test.subTest(step=n, mode=mode):
                sentinel = scene()
                error = Failure(f'step {n} failed (made to fail by the test)') if mode == 'failure' else PowerCut()
                with steps.failing_at(n, error), contextlib.suppress(Failure, PowerCut):
                    run()
                if mode == 'power cut':
                    resume()
                if owner_adds:
                    owner_adds(sentinel)
                retry()
                sentinel.assert_untouched()
