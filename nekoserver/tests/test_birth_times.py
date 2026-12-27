"""The runtime asks for a file's birth time only through common::born. Rust's own
`Metadata::created()` answers "not available" in the static musl build that a release carries,
while it works in a build on this PC: a rule that rests on it passes here and does nothing on
a server (a drive-replacement test showed the old drive's file check as the new drive's)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

SOURCES = Path(__file__).resolve().parents[1] / 'runtime' / 'src'
# `.created()`, or the method passed by name: `Metadata::created`. A comment may name it.
CREATED = re.compile(r'\.\s*created\s*\(\s*\)|\bMetadata::created\b')
COMMENT = re.compile(r'//.*')


def asks_the_library(source):
    """Whether Rust `source` asks the standard library when a file was made."""
    return bool(CREATED.search(COMMENT.sub('', source)))


class BirthTimeTests(unittest.TestCase):
    def test_the_library_call_is_found(self):
        for source in ('fs::metadata(p)?.created()', 'meta\n    .created()', '.and_then(Metadata::created)'):
            self.assertTrue(asks_the_library(source), source)
        for source in ('// Metadata::created() does not work', 'common::born(path)', 'row.created_at()'):
            self.assertFalse(asks_the_library(source), source)

    def test_no_rule_rests_on_the_library_call(self):
        sources = sorted(SOURCES.rglob('*.rs'))
        self.assertTrue(sources)
        found = [str(p.relative_to(SOURCES)) for p in sources if asks_the_library(p.read_text(encoding='utf-8'))]
        self.assertEqual(found, [], 'use common::born: created() is always unknown in the static build of a release')


if __name__ == '__main__':
    unittest.main()
