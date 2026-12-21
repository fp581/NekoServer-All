"""No new English grammar in code: every new sentence can be translated as one whole.

Step 3 of the wording overhaul gave the product helpers that keep a sentence whole
(translatable.py, and the "words for people" block of the two pages): filled() puts named
values into a whole sentence, counted() chooses a whole sentence per plural form, listed()
says a list as the language does. This test fails on new code that builds a sentence the
way only English can, outside translatable.py and the two pages' blocks:

- grammar chosen in code: a plural "s" added by a condition (n === 1 ? 'file' : 'files',
  'x' + 's'), or is/are, was/were, it/them ... picked by one;
- a list said with English joins: .join(', '), .join(' and '), ', '.join(...), ' or '.join(...);
- a letter's case changed on words shown to people: .toLowerCase() or .toUpperCase() in a
  line that splices words, sentenceStart(), capital(), .capitalize(), .title();
- a value spliced between two pieces of a sentence: 'Copied to ' + where + ' just now'.

What is there today is in translatable_text_allowed.json, counted per file, function and
kind; plans/wording-overhaul/fragments-for-rewrite.md lists the same sites for the rewrite.
The count may only go down: when a site is rewritten, lower its number (the test says
which), until the list is empty.

What it cannot see: grammar chosen through a table (storage_jobs.py's ONE = {'are': 'is'}),
fragments kept in constants and joined elsewhere, a sentence built over several statements
(said += ...), splices whose value is nested more than two brackets deep, joins with a
separator held in a variable, f-strings that put a fragment ({what}) where only a whole
word fits, and the Rust runtime (runtime/, which this test does not read)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import collections
import json
import re
import unittest
from pathlib import Path

from test_no_logic_on_words import product_files, walk_with_function

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_FILE = Path(__file__).resolve().parent / 'translatable_text_allowed.json'
# Each page, and the indent of its top-level functions (the setup window's are inside (() => {...})()).
PAGES = {'dashboard/app.js': 0, 'setup-gui/setup.js': 2, 'setup-gui/theme.js': 2}
# The helpers themselves, which are where a language's grammar belongs.
HELPERS = {'translatable.py'}
WORDS_BLOCK = re.compile(r'/\* -{10} words for people -{10}.*?/\* -{10} end of words for people -{10} \*/', re.S)

GRAMMAR, LIST, CASE, SPLICE = 'grammar in code', 'English list', 'case change', 'spliced value'
# Words whose singular and plural (or one-and-many) forms are not made by an "s".
PAIRS = {
    frozenset(pair)
    for pair in (
        ('is', 'are'),
        ('was', 'were'),
        ('has', 'have'),
        ('it', 'them'),
        ('it', 'they'),
        ('its', 'their'),
        ('this', 'these'),
        ('that', 'those'),
        ('copy', 'copies'),
        ('a', 'an'),
    )
}
JOINS = {', ', ' and ', ' or ', '; ', ', and ', ', or '}
WORD = re.compile(r'[A-Za-z]{2,}')


def grammar_pair(first, second):
    """Whether two texts are one word in two forms: "file"/"files", "is"/"are", " needs"/" need"."""
    a, b = first.strip().lower(), second.strip().lower()
    if a == b:
        return False
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer in (shorter + 's', shorter + 'es') or frozenset((a, b)) in PAIRS


# ---- Python ------------------------------------------------------------------------------------


def text_of(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def added(node):
    """The operands of a chain of + (a + b + c), in order."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return added(node.left) + added(node.right)
    return [node]


def spliced(operands):
    """Whether a value sits between two pieces of words in a chain of +."""
    seen_words = seen_value = False
    for operand in operands:
        words = text_of(operand)
        if words is not None and WORD.search(words) and ' ' in words:
            if seen_value:
                return True
            seen_words = True
        elif words is None and seen_words:
            seen_value = True
    return False


def case_changed(node):
    """.capitalize() or .title() on something that is not a fixed text, or x[0].upper()."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    target = node.func.value
    if node.func.attr in ('capitalize', 'title'):
        return text_of(target) is None
    return node.func.attr == 'upper' and isinstance(target, ast.Subscript)


def python_kinds(node, parent_chain):
    """The kinds of grammar in code `node` is, if any."""
    kinds = []
    if isinstance(node, ast.IfExp):
        body, other = text_of(node.body), text_of(node.orelse)
        if body is not None and other is not None and grammar_pair(body, other):
            kinds.append(GRAMMAR)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'join':
        if text_of(node.func.value) in JOINS:
            kinds.append(LIST)
    if case_changed(node):
        kinds.append(CASE)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and not parent_chain:
        operands = added(node)
        if any(text_of(o) == 's' for o in operands[1:]):
            kinds.append(GRAMMAR)
        if spliced(operands):
            kinds.append(SPLICE)
    return kinds


def tree_sites(tree):
    """(function, kind, line) for each site in a syntax tree. A chain of + is looked at once,
    from its top."""
    adds = [n for n in ast.walk(tree) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add)]
    chained = {id(part) for n in adds for part in (n.left, n.right)}
    return [
        (function, kind, node.lineno)
        for function, node in walk_with_function(tree)
        for kind in python_kinds(node, id(node) in chained)
    ]


def python_sites():
    """(file, function, kind, line) for each site in the product's Python."""
    sites = []
    for path in product_files():
        name = str(path.relative_to(ROOT))
        if name not in HELPERS:
            sites += [(name, *site) for site in tree_sites(ast.parse(path.read_text(encoding='utf-8')))]
    return sites


# ---- the pages' JavaScript ---------------------------------------------------------------------

LITERAL = r"'(?:[^'\\\n]|\\.)*'"
# A literal with words in it: letters and a space (not an id such as 'ask-page-').
WORDY = r"'(?=(?:[^'\\\n]|\\.)*[A-Za-z]{2})(?=(?:[^'\\\n]|\\.)* )(?:[^'\\\n]|\\.)*'"
# A value: names, members and calls, with brackets up to two deep.
VALUE = r"(?:[\w.$!]|\[(?:[^\[\]]|\[[^\[\]]*\])*\]|\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))+"
JS_RULES = (
    (GRAMMAR, re.compile(r'\?\s*(' + LITERAL + r')\s*:\s*(' + LITERAL + r')')),
    (GRAMMAR, re.compile(r"\+\s*'s'(?![\w'])")),
    (LIST, re.compile(r"\.join\(\s*'(?:, |; | and | or )'\s*\)")),
    (CASE, re.compile(r'\bsentenceStart\(|\bcapital\(|charAt\(0\)\.toUpperCase\(\)')),
    (SPLICE, re.compile(WORDY + r'\s*\+\s*' + VALUE + r'\s*\+\s*' + WORDY)),
)
# .toLowerCase() / .toUpperCase() count only beside words being spliced (a comparison or a
# search is not text for people).
JS_CASE = re.compile(r'\.to(?:Lower|Upper)Case\(\)')
JS_SPLICING = re.compile(WORDY + r'\s*\+|\+\s*' + WORDY)
DECLARATION = r'^ {{{indent}}}(?:async )?function (\w+)|^ {{{indent}}}(?:const|let) (\w+) ='


def without_comments(source):
    """The page's code with its comments blanked out (lines kept where they were)."""

    def blank(match):
        return re.sub(r'[^\n]', ' ', match.group(0))

    source = re.sub(r'/\*.*?\*/', blank, source, flags=re.S)
    return re.sub(r"(?m)^(\s*)//.*$|(?<=[;,{}\s])//(?=[^'\n]*$).*$", blank, source)


def code_sites(code):
    """(kind, offset) for each site in a page's code (comments blanked out)."""
    found = []
    for kind, rule in JS_RULES:
        for match in rule.finditer(code):
            if kind != GRAMMAR or not match.lastindex or grammar_pair(match[1][1:-1], match[2][1:-1]):
                found.append((kind, match.start()))
    offset = 0
    for line in code.split('\n'):
        if JS_CASE.search(line) and JS_SPLICING.search(line):
            found.append((CASE, offset))
        offset += len(line) + 1
    return found


def js_sites():
    """(page, function, kind, line) for each site in the pages, outside their words blocks."""
    sites = []
    for page, indent in PAGES.items():
        source = (ROOT / page).read_text(encoding='utf-8')
        code = without_comments(WORDS_BLOCK.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)), source))
        declared = re.finditer(DECLARATION.format(indent=indent), code, re.M)
        starts = [(m.start(), m.group(1) or m.group(2)) for m in declared]
        for kind, offset in code_sites(code):
            named = [name for start, name in starts if start <= offset]
            sites.append((page, named[-1] if named else '<page>', kind, code.count('\n', 0, offset) + 1))
    return sites


# ---- the count ---------------------------------------------------------------------------------


def counts(sites):
    """{file: {function: {kind: how many}}}."""
    found = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for name, function, kind, _ in sites:
        found[name][function][kind] += 1
    return {name: {f: dict(k) for f, k in functions.items()} for name, functions in found.items()}


def all_sites():
    return python_sites() + js_sites()


def flat(table):
    return {(n, f, k): c for n, functions in table.items() for f, kinds in functions.items() for k, c in kinds.items()}


class TranslatableTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sites = all_sites()
        cls.found = flat(counts(cls.sites))
        cls.allowed = flat(json.loads(ALLOWED_FILE.read_text(encoding='utf-8')))

    def test_no_new_english_grammar_in_code(self):
        new = sorted(
            f'{n}: {f}: {k}: {c} found, {self.allowed.get((n, f, k), 0)} allowed (lines '
            + ', '.join(str(line) for (sn, sf, sk, line) in self.sites if (sn, sf, sk) == (n, f, k))
            + ')'
            for (n, f, k), c in self.found.items()
            if c > self.allowed.get((n, f, k), 0)
        )
        self.assertEqual(new, [], 'Write the whole sentence with filled(), counted() or listed():\n' + '\n'.join(new))

    def test_the_allowed_list_only_shrinks(self):
        # A site rewritten: its number in translatable_text_allowed.json goes down with it.
        stale = sorted(
            f'{n}: {f}: {k}: allowed {c}, found {self.found.get((n, f, k), 0)}'
            for (n, f, k), c in self.allowed.items()
            if c > self.found.get((n, f, k), 0)
        )
        self.assertEqual(stale, [], 'Lower these in translatable_text_allowed.json:\n' + '\n'.join(stale))

    def test_the_scanner_finds_what_it_looks_for(self):
        sample = """
def f(n, names, kind, where):
    a = f'{n} file' + ('' if n == 1 else 's')
    b = 'is' if n == 1 else 'are'
    c = ', '.join(names) + ' and ' + ' or '.join(names)
    d = kind.capitalize() + where[0].upper()
    e = 'Copied to ' + where + ' just now.'
    fine = filled('Copied to {where} just now.', where=where) + 'x' + ', '.join
    fine2 = 'A' if n else 'B'
"""
        kinds = sorted(kind for _, kind, _ in tree_sites(ast.parse(sample)))
        self.assertEqual(kinds, sorted([GRAMMAR, GRAMMAR, LIST, LIST, CASE, CASE, SPLICE]))
        page = """
function g(n, names, who) {
  const a = n === 1 ? 'file' : 'files';
  const b = n === 1 ? ' is' : ' are';
  const c = names.join(', ') + names.join(' and ');
  const d = 'Hello ' + who.toLowerCase();
  const e = 'Copied to ' + text(who, 'it') + ' just now.';
  const fine = filled('Copied to {who}.', { who }) + names.join(' · ') + (n ? 'A' : 'B');
  const fine2 = who.toLowerCase() === 'x';
}
"""
        kinds = sorted(kind for kind, _ in code_sites(without_comments(page)))
        self.assertEqual(kinds, sorted([GRAMMAR, GRAMMAR, LIST, LIST, CASE, SPLICE]))


if __name__ == '__main__':
    unittest.main()
