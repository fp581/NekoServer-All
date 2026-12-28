"""No new English grammar in the runtime's code: tests/test_translatable_text.py for Rust.

The runtime has the same helpers as the pages and translatable.py, in runtime/src/words.rs:
filled() puts named values into a whole sentence, counted() chooses a whole sentence per plural
form, listed() says a list as the language does. This test reads every product Rust file under
runtime/src (its tests left out, as tests/test_no_logic_on_words_rust.py does) and fails on new
code that builds a sentence the way only English can, outside words.rs:

- grammar chosen in code: the old two-form common::plural(n, one, many), or an
  `if … { "is" } else { "are" }` choosing one word's two forms;
- a list said with English joins: .join(", "), .join(" and "), .join("; "), or first_few(),
  which added " and N more";
- a letter's case changed on words shown to people: capitalised(), .to_uppercase() on a word's
  first letter;
- words pushed onto a sentence being built: push_str("…words…"), += "…words…", + "…words…".

What is there today is in translatable_text_rust_allowed.json, counted per file, function and
kind. The count may only go down: when a site is rewritten, lower its number (the test says
which), until the list is empty.

What it cannot see: a sentence glued in format!() from fragments kept elsewhere ("{what} is
done", with `what` a noun phrase), grammar chosen through a table or a match, and a list joined
with a separator held in a variable."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import collections
import json
import re
import unittest
from pathlib import Path

from test_no_logic_on_words_rust import SOURCES, code_of, function_at, lexed, product_files, without_tests
from test_translatable_text import CASE, GRAMMAR, LIST, SPLICE, grammar_pair

ALLOWED_FILE = Path(__file__).resolve().parent / 'translatable_text_rust_allowed.json'
# The helpers themselves, which are where a language's grammar belongs.
HELPERS = {'words.rs'}
LITERAL = r'"((?:[^"\\]|\\.)*)"'
# Words in a literal: two letters and a space.
WORDY = r'"(?=(?:[^"\\]|\\.)*[A-Za-z]{2})(?=(?:[^"\\]|\\.)* )(?:[^"\\]|\\.)*"'
RULES = (
    (GRAMMAR, re.compile(r'(?<![\w:])(?:common::)?plural\(')),
    (GRAMMAR, re.compile(r'\{\s*' + LITERAL + r'\s*\}\s*else\s*\{\s*' + LITERAL + r'\s*\}')),
    (LIST, re.compile(r'\.join\(\s*"(?:, |; | and | or |\. )"\s*\)')),
    (LIST, re.compile(r'(?<![\w:])(?:common::)?first_few\(')),
    (CASE, re.compile(r'(?<![\w:])capitalised\(|\.next\(\)[^;\n]{0,40}to_uppercase\(\)')),
    (SPLICE, re.compile(r'push_str\(\s*&?' + WORDY + r'|\+=?\s*&?' + WORDY)),
)


def code_sites(code):
    """(kind, offset) for each site in a file's code (comments and tests blanked out)."""
    found = []
    for kind, rule in RULES:
        for match in rule.finditer(code):
            if kind == GRAMMAR and match.lastindex and not grammar_pair(match[1], match[2]):
                continue
            found.append((kind, match.start()))
    return found


def all_sites():
    """(file, function, kind, line) for each site in the runtime's product code."""
    sites = []
    for path in product_files():
        name = str(path.relative_to(SOURCES))
        if name in HELPERS:
            continue
        code = code_of(path)
        for kind, offset in code_sites(code):
            sites.append((name, function_at(code, offset), kind, code.count('\n', 0, offset) + 1))
    return sites


def counts(sites):
    """{file: {function: {kind: how many}}}."""
    found = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for name, function, kind, _ in sites:
        found[name][function][kind] += 1
    return {name: {f: dict(k) for f, k in sorted(functions.items())} for name, functions in sorted(found.items())}


def flat(table):
    return {(n, f, k): c for n, functions in table.items() for f, kinds in functions.items() for k, c in kinds.items()}


class TranslatableRuntimeTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sites = all_sites()
        cls.found = flat(counts(cls.sites))
        cls.allowed = flat(json.loads(ALLOWED_FILE.read_text(encoding='utf-8')))

    def test_no_new_english_grammar_in_the_runtime(self):
        new = sorted(
            f'{n}: {f}: {k}: {c} found, {self.allowed.get((n, f, k), 0)} allowed (lines '
            + ', '.join(str(line) for (sn, sf, sk, line) in self.sites if (sn, sf, sk) == (n, f, k))
            + ')'
            for (n, f, k), c in self.found.items()
            if c > self.allowed.get((n, f, k), 0)
        )
        self.assertEqual(new, [], 'Write the whole sentence with words::filled, counted or listed:\n' + '\n'.join(new))

    def test_the_allowed_list_only_shrinks(self):
        # A site rewritten: its number in translatable_text_rust_allowed.json goes down with it.
        stale = sorted(
            f'{n}: {f}: {k}: allowed {c}, found {self.found.get((n, f, k), 0)}'
            for (n, f, k), c in self.allowed.items()
            if c > self.found.get((n, f, k), 0)
        )
        self.assertEqual(stale, [], 'Lower these in translatable_text_rust_allowed.json:\n' + '\n'.join(stale))

    def test_the_runtime_keeps_no_two_form_plural_helper(self):
        # common::plural(n, one, many) and first_few made grammar in code; words.rs replaces them.
        common = code_of(SOURCES / 'common.rs')
        self.assertIsNone(re.search(r'\bfn (?:plural|first_few)\b', common))

    def test_the_scanner_finds_what_it_looks_for(self):
        sample = """
fn f(n: usize, names: &[String], word: &str) -> String {
    let a = common::plural(n, "file", "files");
    let b = if n == 1 { "is" } else { "are" };
    let c = names.join(", ") + &names.join(" and ") + &first_few(names, 3);
    let d = capitalised(word);
    let mut e = String::new();
    e.push_str(" and more words");
    e += " was copied";
    let fine = filled("Copied to {where}.", &[("where", &word)]) + &names.join(" · ");
    let fine2 = if n == 1 { "ok" } else { "fail" }; // e.push_str("a comment here")
    fine2.to_string()
}
#[cfg(test)]
mod tests { fn t() { plural(1, "a", "b"); } }
"""
        code = without_tests(*lexed(sample))
        kinds = sorted(kind for kind, _ in code_sites(code))
        self.assertEqual(kinds, sorted([GRAMMAR, GRAMMAR, LIST, LIST, LIST, CASE, SPLICE, SPLICE]))


if __name__ == '__main__':
    unittest.main()
