"""The releases an upgrade can start from, as they were published: their own code, taken from
the project's git tags, for the tests that ask what an older release makes of a file this
one writes. When an upgrade fails, that release is put back by its own setup, and nothing
can change it any more: it must read every file the newer one may have written by then."""

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
WORKFLOW = PROJECT / '.github/workflows/real-apps.yml'


def supported():
    """The releases CI upgrades from for real: the one list there is of them."""
    listed = re.search(r'^        from: \[(.*)\]$', WORKFLOW.read_text(), re.MULTILINE).group(1)
    return [tag.strip() for tag in listed.split(',') if tag.strip().startswith('v')]


@lru_cache(maxsize=None)
def folder(tag):
    """That release's nekoserver folder. Skipped where its tag is not here (a downloaded
    copy without git); CI fetches the tags, so there a missing one fails."""
    packed = subprocess.run(['git', 'archive', tag, 'nekoserver'], cwd=PROJECT, capture_output=True, check=False)
    if packed.returncode:
        if os.environ.get('CI'):
            raise AssertionError(f'{tag} is not here (ci.yml fetches it): {packed.stderr.decode()}')
        raise unittest.SkipTest(f'{tag} is not in this copy of the project')
    target = tempfile.mkdtemp(prefix='neko-older-')
    atexit.register(shutil.rmtree, target, ignore_errors=True)
    subprocess.run(['tar', '--extract', '--directory', target], input=packed.stdout, check=True)
    return Path(target) / 'nekoserver'


def names(tag, word):
    """Whether that release's own setup names `word` anywhere (a service, say)."""
    release = folder(tag)
    return any(word in file.read_text() for file in (*release.glob('*.py'), *release.glob('modules/*.py')))


def ask(tag, code, value):
    """What that release's own code answers: `code` runs in its folder with `value` (any
    JSON) and leaves its answer in `answer`. An error it raises is the test's."""
    program = f'import json, sys\nvalue = json.load(sys.stdin)\n{code}\nprint(json.dumps(answer))'
    done = subprocess.run(
        [sys.executable, '-B', '-c', program],
        cwd=folder(tag),
        input=json.dumps(value),
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise AssertionError(f'{tag} refuses it: {done.stderr.strip().splitlines()[-1]}')
    return json.loads(done.stdout)


if __name__ == '__main__':
    # For ci.yml, whose checkout has no tags: what git fetches them by.
    print(*(f'refs/tags/{tag}:refs/tags/{tag}' for tag in supported()))
