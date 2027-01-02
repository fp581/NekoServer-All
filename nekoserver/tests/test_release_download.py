"""What a release download (GitHub's source archive, `git archive`) leaves out: every file only the
tests use (.gitattributes). Setup can build the runtime from it, so the Rust files among them are
part of no build but the tests', and of no build's record. CI builds the runtime from such an
archive (.github/workflows/ci.yml, build-runtime)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import io
import re
import shutil
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import native_runtime  # noqa: E402

SOURCES = ROOT / 'runtime/src'
FOR_TESTS = re.compile(r'(^|/)(tests|lab|fixtures)/|(^|/)((tests?_|conftest)[^/]*\.(rs|py)|testkit\.rs)$')


@unittest.skipUnless(shutil.which('git') and (ROOT.parent / '.git').exists(), 'not a git checkout')
class ReleaseDownloadTests(unittest.TestCase):
    def setUp(self):
        packed = subprocess.run(
            ['git', 'archive', '--worktree-attributes', 'HEAD'], cwd=ROOT.parent, capture_output=True, check=True
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
            self.held = {member.name for member in archive if member.isfile()}

    def test_it_holds_no_test_file(self):
        self.assertIn('nekoserver/install.sh', self.held)
        self.assertEqual([name for name in sorted(self.held) if FOR_TESTS.search(name)], [])

    def test_it_holds_every_file_the_runtime_is_built_from(self):
        wanted = {f'nekoserver/runtime/{name}' for name in native_runtime.expected_sources(ROOT / 'runtime')}
        self.assertEqual(wanted - self.held, set())


class RustTestFilesTests(unittest.TestCase):
    def test_the_rust_files_left_out_are_declared_for_the_tests_only(self):
        left_out = {path.stem for path in SOURCES.rglob('*.rs') if native_runtime.TEST_ONLY.fullmatch(path.name)}
        self.assertIn('testkit', left_out)
        declared = set()
        for path in SOURCES.rglob('*.rs'):
            lines = path.read_text().splitlines()
            for before, line in zip(['', *lines], lines):
                found = re.fullmatch(r'\s*(?:pub(?:\([a-z]+\))? )?mod (\w+);', line)
                if found and found[1] in left_out:
                    declared.add(found[1])
                    self.assertEqual(before.strip(), '#[cfg(test)]', f'{path.name}: {line}')
        self.assertEqual(declared, left_out)


if __name__ == '__main__':
    unittest.main()
