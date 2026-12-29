"""The runtime's behaviour never hangs on the words people read: tests/test_no_logic_on_words.py
for the Rust runtime.

It reads every product Rust file under runtime/src (its tests left out: #[cfg(test)] items,
tests_*.rs, testkit.rs) and fails on code that compares, searches, splits, rewrites or matches
text by a string holding two or more English words (a literal, or a constant holding one):
rewording or translating those words would silently change what the runtime does. An error's
kind is common::ErrorKind, a saved fact is a field beside the words.

What may still do it is listed in ALLOWED, each with its reason: formats that are frozen (never
reworded or translated, and pinned by their own tests), compatibility paths that read what an
older release wrote (OLD_ constants, allowed without an entry), and the output of other programs
(run under LC_ALL=C, or English only). Anything else found is a bug to fix, not an entry to add."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / 'runtime' / 'src'

# Two English words in a row, as in tests/test_no_logic_on_words.py.
WORDS = re.compile(r'[A-Za-z]{2,}[ ]+[A-Za-z]{2,}')
LITERAL = r'"(?:[^"\\]|\\.)*"'
NAME = r'(?:[a-z_]+::)*[A-Z][A-Z0-9_]+'
# A literal or a constant, as an argument: "words", &"words", Some(NAME), &NAME, crate::x::NAME.
ARGUMENT = rf'&?\s*(?:Some\(\s*)?&?(?:(?P<literal>{LITERAL})|(?P<constant>{NAME})\b)'
EITHER = rf'(?:(?P<literal>{LITERAL})|(?P<constant>{NAME}))'
METHODS = (
    'contains|starts_with|ends_with|strip_prefix|strip_suffix|find|rfind|split|splitn|rsplit|'
    'split_once|rsplit_once|split_terminator|replace|replacen|matches|match_indices|'
    'trim_start_matches|trim_end_matches|trim_matches'
)
SEARCHES = (
    re.compile(rf'\.(?:{METHODS})\(\s*{ARGUMENT}'),
    re.compile(rf'[!=]=\s*{ARGUMENT}'),
    re.compile(rf'{EITHER}\s*[!=]='),
    re.compile(rf'Regex::new\(\s*{ARGUMENT}'),
    re.compile(rf'{EITHER}\s*(?:\|[^=]*)?=>'),
    re.compile(rf'\b(?P<constant>{NAME})\s*\.\s*contains\('),
    re.compile(
        rf'\b(?P<constant>{NAME})\s*\.\s*iter\(\)\s*\.\s*(?:any|find|position)\(\s*\|[^|]*\|[^)]*?\.'
        rf'(?:{METHODS})\('
    ),
)
CONSTANT = re.compile(rf'\bconst ([A-Z][A-Z0-9_]*)\s*:[^=]*=\s*(.*?);', re.S)

FORMAT = 'a format, never reworded or translated, pinned by its own test'
LC_ALL_C = "another program's output, read under LC_ALL=C (common::command)"
STRERROR = "the system's own error words (C strerror: Rust never sets a locale), carried in an error"
SAME_RUN = 'an in-memory value compared with the very constant it was made from, in the same run (never saved)'
ALLOWED = {
    'app_snapshot.rs: docker_failed': LC_ALL_C + " (the docker client's own words, X7); only which words are said",
    'assist.rs: CUT_OFF': SAME_RUN,
    'assist.rs: LENGTH_LIMIT': SAME_RUN,
    'assist.rs: plain_error': "Ollama's own error words over its HTTP API (English only); only which advice is shown",
    'backup.rs: dump_complete': "pg_dump's own last line (not translated), which proves a dump whole",
    'collect.rs: SETTLE_START': (
        'OPEN (B2 readable): where to cut a saved reason to keep its repair advice, presentation only; '
        'needs the reason saved as its cause and an advice id (the rewrite phase)'
    ),
    'collect.rs: metrics': "/proc/cpuinfo's field name (the kernel's format)",
    'collect.rs: with_full_usb_advice': STRERROR,
    'live.rs: cpu': "/proc/cpuinfo's field name (the kernel's format)",
    'maintenance.rs: NOT_REACHED': LC_ALL_C + " (Docker's and curl's own words; only which advice is shown)",
    'maintenance.rs: PERMANENT': LC_ALL_C + " (Docker's and curl's own words, read in Error::program_said only)",
    'maintenance.rs: TRANSIENT': LC_ALL_C + " (Docker's and curl's own words, read in Error::program_said only)",
    'maintenance.rs: shown_version': "docker's own '<no value>' for a missing label",
    'name_lookup.rs: TAILSCALES_MARK': "the first line of the file Tailscale writes (not translated), pinned",
    'nest/check.rs: RESTIC_DAMAGE': "restic's own words for damage (no output for programs before 0.18), pinned",
    'nest/client.rs: restore_problems': "restic's own output (X9), presentation only",
    'nest/client.rs: restore_reason': "restic's own output (X9), presentation only",
    'nest/connect.rs: PONG': "tailscale ping's own words (no --json), pinned",
    'nest/kit.rs: FIRST_LINE': "the Recovery Kit's first line (" + FORMAT + ')',
    'nest/library.rs: plain': STRERROR + ', presentation only',
    'system_check.rs: upgraded': LC_ALL_C + " (dpkg's \"Setting up\")",
    'report_filter.rs: SYSTEM_ERRORS': STRERROR + ', kept from a log line the report cuts',
    'system_update.rs: RESTART_LATER': SAME_RUN + ' (recorded()); the saved report names them (restart_lines)',
    'system_update.rs: RESTART_REFUSED': SAME_RUN + ' (recorded()); the saved report names them (restart_lines)',
    'system_update.rs: RESTART_STILL': SAME_RUN + ' (recorded()); the saved report names them (restart_lines)',
    'system_update.rs: SNAPSHOT_NAME': 'the description snapper keeps for good (' + FORMAT + ')',
    'system_update.rs: fetch_failure': LC_ALL_C + " (apt's \"Failed to fetch\")",
    'system_update.rs: step_failed': LC_ALL_C + ' (pacman, dnf)',
}


CHARACTER = re.compile(r"'(?:\\[^']{1,10}|[^\\'\n])'")
RAW = re.compile(r'r(#*)"')


def lexed(text):
    """(`text` with its comments blanked out, the same with what is inside its literals
    blanked out too): both the same length as `text`, so lines keep their numbers."""
    code, shape, at, size = [], [], 0, len(text)

    def keep(part, inside=False):
        code.append(part)
        shape.append(part[0] + re.sub(r'[^\n]', ' ', part[1:-1]) + part[-1] if inside else part)

    while at < size:
        two = text[at : at + 2]
        if two in ('//', '/*'):
            end = text.find('\n' if two == '//' else '*/', at + 2)
            end = size if end < 0 else end + (0 if two == '//' else 2)
            blank = re.sub(r'[^\n]', ' ', text[at:end])
            code.append(blank)
            shape.append(blank)
        elif text[at] == '"' or (RAW.match(text, at) and not text[at - 1 : at].isalnum()):
            end = literal_end(text, at)
            keep(text[at:end], inside=True)
        elif text[at] == "'" and CHARACTER.match(text, at):
            end = CHARACTER.match(text, at).end()
            keep(text[at:end], inside=True)
        else:
            keep(text[at])
            end = at + 1
        at = end
    return ''.join(code), ''.join(shape)


def literal_end(text, at):
    """Where the string literal starting at `at` ends (a plain or a raw one)."""
    raw = RAW.match(text, at)
    if raw:
        close = '"' + raw[1]
        return text.index(close, raw.end()) + len(close)
    end = at + 1
    while text[end] != '"':
        end += 2 if text[end] == '\\' else 1
    return end + 1


def without_tests(text, shape):
    """`text` with each #[cfg(test)] item blanked out (lines keep their numbers); `shape` is
    `text` with its literals blanked, where its braces are counted."""
    while True:
        mark = shape.find('#[cfg(test)]')
        if mark < 0:
            return text
        start = shape.find('{', mark)
        semicolon = shape.find(';', mark)
        if semicolon >= 0 and (start < 0 or semicolon < start):
            end = semicolon + 1
        else:
            depth, end = 0, start
            while True:
                depth += {'{': 1, '}': -1}.get(shape[end], 0)
                end += 1
                if depth == 0:
                    break
        blank = re.sub(r'[^\n]', ' ', text[mark:end])
        text, shape = text[:mark] + blank + text[end:], shape[:mark] + blank + shape[end:]


def product_files():
    for path in sorted(SOURCES.rglob('*.rs')):
        if path.name.startswith('tests_') or path.name == 'testkit.rs':
            continue
        yield path


def code_of(path):
    return without_tests(*lexed(path.read_text(encoding='utf-8')))


def constants(code):
    """{name: its literals} of the file's text constants that hold words."""
    found = {}
    for name, value in CONSTANT.findall(code):
        literals = [bytes(lit[1:-1], 'utf-8').decode('unicode_escape', 'ignore') for lit in re.findall(LITERAL, value)]
        if any(WORDS.search(lit) for lit in literals):
            found[name] = literals
    return found


def function_at(code, at):
    """The name of the function a position lies in (the last `fn` before it), or '<file>'."""
    names = re.findall(r'\bfn ([a-z_0-9]+)', code[:at])
    return names[-1] if names else '<file>'


def found():
    """(file, the constant or function, line, words) for each place that decides by words."""
    files = {path: code_of(path) for path in product_files()}
    known = {}
    for code in files.values():
        known.update(constants(code))
    hits = set()
    for path, code in files.items():
        name = str(path.relative_to(SOURCES))
        for pattern in SEARCHES:
            for match in pattern.finditer(code):
                literal, constant = match.groupdict().get('literal'), match['constant']
                constant = constant.rsplit('::', 1)[-1] if constant else None
                if literal and WORDS.search(literal):
                    what, words = function_at(code, match.start()), literal
                elif constant in known:
                    what, words = constant, ' | '.join(known[constant])
                else:
                    continue
                hits.add((f'{name}: {what}', code.count('\n', 0, match.start()) + 1, words))
    return sorted(hits)


def allowed(key):
    return key in ALLOWED or key.split(': ', 1)[-1].startswith('OLD_')


class NoLogicOnWordsInTheRuntimeTests(unittest.TestCase):
    def test_the_runtime_decides_by_kinds_and_codes_not_by_words(self):
        unexplained = [hit for hit in found() if not allowed(hit[0])]
        self.assertEqual(unexplained, [], '\n'.join(f'{w} (line {n}): {t}' for w, n, t in unexplained))

    def test_every_allowed_entry_is_still_needed(self):
        self.assertEqual(sorted(set(ALLOWED) - {key for key, _, _ in found()}), [])

    def test_the_scanner_finds_what_it_looks_for(self):
        """Each way of deciding by words is found, in a literal and in a constant; an id, a
        single word, a comment and a test are not."""
        sample = '''
const WORDS: &str = "is not running";
fn f(text: &str) {
    if text == "Docker is not running" {}
    if text.contains(WORDS) {}
    text.starts_with("two words");
    let _ = Regex::new("no such file");
    match text { "the night ended" => {}, _ => {} }
    if text == "needs_setup" || text.contains("id") {} // text == "a comment here"
}
#[cfg(test)]
mod tests { fn t(x: &str) { x == "only in a test"; } }
'''
        code = without_tests(*lexed(sample))
        known = constants(code)
        lines = set()
        for pattern in SEARCHES:
            for match in pattern.finditer(code):
                literal, constant = match.groupdict().get('literal'), match['constant']
                if (literal and WORDS.search(literal)) or (constant and constant in known):
                    lines.add(code.count('\n', 0, match.start()) + 1)
        self.assertEqual(sorted(lines), [4, 5, 6, 7, 8])


if __name__ == '__main__':
    unittest.main()
