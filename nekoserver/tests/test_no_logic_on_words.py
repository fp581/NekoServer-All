"""Program behaviour never hangs on the words people read.

Phase 1 of the wording overhaul made what NekoServer decides independent of its display text:
a flag, a code, an id or an exception's kind carries each fact, and the words are only shown.
This test keeps it so. It reads every product Python file and the two pages' JavaScript, and
fails on code that compares, searches, splits or rewrites text by a string that holds two or
more English words (a literal, or a constant holding one): rewording or translating those words
would silently change what the code does.

What may still do it is listed in ALLOWED, each with its reason: formats that are frozen (never
reworded or translated, and pinned by their own tests), compatibility paths that read what an
older release wrote (OLD_ constants), and the output of other programs (run in English, or
English only). Anything else found is a bug to fix, not an entry to add."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Two English words in a row: what makes a string words for people rather than an id or a token.
WORDS = re.compile(r'[A-Za-z]{2,}[ ]+[A-Za-z]{2,}')
# The str methods that search, split or rewrite text by their first argument.
TEXT_METHODS = {
    'startswith',
    'endswith',
    'find',
    'rfind',
    'index',
    'rindex',
    'count',
    'split',
    'rsplit',
    'partition',
    'rpartition',
    'replace',
    'removeprefix',
    'removesuffix',
    'strip',
    'lstrip',
    'rstrip',
}
# The re functions that take a pattern first.
RE_FUNCTIONS = {'search', 'match', 'fullmatch', 'findall', 'finditer', 'sub', 'subn', 'split', 'compile'}
COMPARING = (ast.Eq, ast.NotEq, ast.In, ast.NotIn)

# What may still decide by words, as 'file: name' (the constant, or the function whose literal
# it is, or for a page 'page: the words'), each with why. An entry is a frozen format (its bytes
# pinned by its own test), another program's English output, or one still open (named so). A
# constant named OLD_... is allowed without an entry: it holds an older release's words, read
# back by the one compatibility function that uses it (phase1-rules.md, rule 3).
PACKAGES = "the package managers' own output, read under LC_ALL=C (host.environment)"
OWN_FILE = 'a mark NekoServer writes into a file and knows it by (tests/test_ownership_marks.py)'
SAMBA_CONF = "smb.conf's own syntax, in a file NekoServer wrote"
NOT_TRANSLATED = "dumpe2fs's field names, which e2fsprogs does not translate"
ALLOWED = {
    'account_setup.py: immich_waits_for_its_photos': "Immich's log, English only",
    'account_setup.py: nextcloud_two_factor': "Nextcloud's occ output, English only",
    'account_setup.py: qbittorrent': "qBittorrent's log (its temporary password), English only",
    'custom_indexers.py: MARK': OWN_FILE,
    'drive_table.py: ext_fullness': NOT_TRANSLATED,
    'mirror_make.py: filesystem_end': NOT_TRANSLATED,
    'existing_media.py: BEGIN': OWN_FILE + ' (/etc/fstab)',
    'existing_media.py: END': OWN_FILE + ' (/etc/fstab)',
    'existing_media.py: YOUR_FOLDER': 'part of the library names NekoServer gives in Jellyfin, which find them again',
    'gateway_tools.py: RATE_LIMITED': "the tailscale command's output (Go, English only)",
    'gateway_tools.py: route_off': "the tailscale command's output (Go, English only)",
    'gpu.py: lspci_vendors': "lspci's device classes, from the PCI ID list (English only)",
    'host.py: BUSY': PACKAGES,
    'host.py: CLOCK': PACKAGES,
    'host.py: DPKG_INTERRUPTED': PACKAGES,
    'host.py: GAVE_UP_FETCHING': PACKAGES,
    'host.py: KEY_REJECTED': PACKAGES,
    'host.py: NO_NAME_SERVICE': PACKAGES,
    'host.py: OUR_POLICY': OWN_FILE + ' (policy-rc.d)',
    'host.py: REFUSED': PACKAGES,
    'host.py: SKIPPED_REPOSITORY': PACKAGES,
    'host.py: STALE_LISTS': PACKAGES,
    'host.py: TRANSIENT': PACKAGES,
    'installer.py: NO_SETTINGS': 'a stand-in value for a missing settings path (argparse default), compared with itself',
    'neko_common.py: NO_SETTINGS': 'a stand-in value for a missing settings path (argparse default), compared with itself',
    'media-connect.py: byparr_starting': "Prowlarr's API error, English only",
    'media_libraries.py: READINESS_APP': 'the name of the API key NekoServer makes in Jellyfin, which finds it again',
    'migrate.py: __init__': "rsync's own line (rsync has no translations)",
    'modules/capacity.py: free_before_mount': NOT_TRANSLATED,
    'modules/docker.py: validate_daemon': "dockerd's output (Go, English only)",
    'modules/family_nest.py: confirmed_stop': 'the typed confirmation "switch off" (a token, phase1-rules.md rule 5)',
    'modules/media.py: VPN_ENV_MARK': OWN_FILE + ' (a Compose file)',
    'modules/media.py: VPN_FILE_MARK': OWN_FILE + ' (a Compose file)',
    'modules/nextcloud.py: finish_install': "Nextcloud's container log, English only",
    'modules/samba.py: call': 'systemctl, run under LC_ALL=C (neko_common.in_english)',
    'modules/samba.py: check_rewrite': SAMBA_CONF,
    'modules/samba.py: previous_account': SAMBA_CONF,
    'modules/server_os.py: NAS_WATCH_OWNED': "a unit's Description NekoServer knows its own unit by (frozen)",
    'modules/storage.py: INSTALL_BEGIN': OWN_FILE + ' (/etc/fstab)',
    'native_runtime.py: NO_SUCCESS': "OPEN (B16): the Rust runtime's failure line; it is to send the reason as a field",
    'native_runtime.py: REASON_ID_LINE': "the runtime's line naming a failure's id (main.rs REASON_ID_LINE, a format pinned on both sides)",
    'native_runtime.py: RUNTIME_FAILED': "OPEN (B16): the Rust runtime's failure line; it is to send the reason as a field",
    'neko_common.py: BROKEN_PROGRAM': "a container's own output (the C library's message), English",
    'neko_common.py: _not_downloaded': "Python's ssl error (OpenSSL), English only",
    'nfs_exports.py: mount_refused': 'mount.nfs, run under LC_ALL=C (neko_common.in_english)',
    'readiness.py: PROCESSOR_NAME': "a field of /proc/cpuinfo, which the kernel does not translate",
    'recovery_wizard.py: ACCEPTED': 'the reason the backup ledgers keep, read back by every release (frozen)',
    'recovery_wizard.py: not_found_only': 'tar, run under LC_ALL=C (in_english)',
    'storage_jobs.py: OLD_STEP_PROMISES': "setup's steps' promise sentences, as its log gives them (frozen)",
    'uninstaller.py: OUR_POLICY': OWN_FILE + ' (policy-rc.d)',
    'uninstaller.py: share_accounts': SAMBA_CONF,
    'dashboard/app.js: ASK_BUG_REPORT': "the marker Ask Neko's model is told to write (a protocol, frozen)",
    'setup-gui/setup.js: \\bpress Enter\\b': (
        "the window's reading of a terminal prompt that came without its form (setup_progress.asked_as): "
        'every NekoServer question gives it now; this stays for a prompt that does not'
    ),
    'setup-gui/setup.js: number|which one|choose|type 1 or 2|\\[1\\]': (
        "the window's reading of a terminal prompt that came without its form (setup_progress.asked_as): "
        'every NekoServer question gives it now; this stays for a prompt that does not'
    ),
}


def allowed(key):
    """Whether a finding (as 'file: name') may decide by words: listed in ALLOWED, or an OLD_
    constant of an older release's words."""
    return key in ALLOWED or key.split(': ', 1)[-1].startswith('OLD_')


def product_files():
    """Every product Python file: not the tests, not the lab's drivers (CI's and the labs' own
    tools, which play a person at the terminal), not the Rust runtime's folder."""
    for path in sorted(ROOT.rglob('*.py')):
        rel = path.relative_to(ROOT)
        if rel.parts[0] in ('tests', 'lab', 'runtime') or '__pycache__' in rel.parts:
            continue
        yield path


def wordy(value):
    """Whether a constant value is, or holds, words for people."""
    if isinstance(value, str):
        return bool(WORDS.search(value))
    if isinstance(value, (tuple, list, set, frozenset)):
        return any(wordy(item) for item in value)
    return False


def constant_value(node):
    """The value of a string, or of a tuple, list or set of strings, or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        items = [constant_value(item) for item in node.elts]
        return tuple(items) if all(isinstance(item, str) for item in items) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = constant_value(node.left), constant_value(node.right)
        return left + right if isinstance(left, str) and isinstance(right, str) else None
    return None


class Module:
    """One file's syntax tree, its module-level text constants, and what it imports by name."""

    def __init__(self, path):
        self.path = path
        self.name = str(path.relative_to(ROOT))
        self.tree = ast.parse(path.read_text(encoding='utf-8'))
        self.constants, self.imported = {}, {}
        for node in self.tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                value = constant_value(node.value)
                if value is not None:
                    self.constants[node.targets[0].id] = value
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                for alias in node.names:
                    self.imported[alias.asname or alias.name] = (node.module, alias.name)


class Scanner:
    """Finds where product code decides by words: (file, the constant or function, line, words)."""

    def __init__(self):
        self.modules = {path: Module(path) for path in product_files()}
        self.by_name = {m.name.removesuffix('.py').replace('/', '.'): m for m in self.modules.values()}

    def resolved(self, module, node):
        """(the constant's name, its value) for a literal or a text constant in `node`, or None."""
        value = constant_value(node)
        if value is not None:
            return None, value
        if isinstance(node, ast.Name):
            if node.id in module.constants:
                return node.id, module.constants[node.id]
            if node.id in module.imported:
                source, name = module.imported[node.id]
                other = self.by_name.get(source)
                if other and name in other.constants:
                    return name, other.constants[name]
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            other = self.by_name.get(node.value.id)
            if other and node.attr in other.constants:
                return node.attr, other.constants[node.attr]
        return None

    def searched(self, node):
        """The nodes a comparison or a call searches, splits or rewrites text by."""
        if isinstance(node, ast.Compare) and any(isinstance(op, COMPARING) for op in node.ops):
            return [node.left, *node.comparators]
        if not isinstance(node, ast.Call) or not node.args or not isinstance(node.func, ast.Attribute):
            return []
        func = node.func
        if func.attr in RE_FUNCTIONS and isinstance(func.value, ast.Name) and func.value.id == 're':
            return [node.args[0]]
        if func.attr in TEXT_METHODS:
            return [node.args[0]]
        return []

    def found(self):
        hits = []
        for module in self.modules.values():
            for function, node in walk_with_function(module.tree):
                for searched in self.searched(node):
                    known = self.resolved(module, searched)
                    if known and wordy(known[1]):
                        hits.append((module.name, known[0] or function, node.lineno, known[1]))
        return hits


def walk_with_function(tree, function='<module>'):
    """(the name of the function around it, or of the constant a module-level line assigns, node)
    for every node."""
    for node in ast.iter_child_nodes(tree):
        inner = function
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = node.name
        elif function == '<module>' and isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            inner = node.targets[0].id
        yield function, node
        yield from walk_with_function(node, inner)


# ---- the two pages' JavaScript ----------------------------------------------------------------

PAGES = ('dashboard/app.js', 'setup-gui/setup.js')
QUOTED = r"""('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`)"""
JS_SEARCHES = (
    re.compile(r'\.(?:includes|startsWith|endsWith|indexOf|lastIndexOf|split|replace|replaceAll)\(\s*' + QUOTED),
    re.compile(r'[!=]==?\s*' + QUOTED),
    re.compile(QUOTED + r'\s*[!=]==?'),
    re.compile(r'/((?:[^/\\\n]|\\.)+)/[gimsuy]*\.(?:test|exec)\('),
    re.compile(r'\.(?:match|search|replace|replaceAll|split)\(\s*/((?:[^/\\\n]|\\.)+)/'),
)


# A page's constant that holds words (a string or a regular expression), and its uses that
# search, split, rewrite or compare text by it.
JS_CONSTANT = re.compile(r'\bconst ([A-Z][A-Z0-9_]*)\s*=\s*(' + QUOTED[1:-1] + r'|/(?:[^/\\\n]|\\.)+/[gimsuy]*)\s*;')
JS_USES = (
    r'\.(?:includes|startsWith|endsWith|indexOf|lastIndexOf|split|replace|replaceAll|match|search)\(\s*{name}\b',
    r'[!=]==?\s*{name}\b',
    r'\b{name}\s*[!=]==?',
    r'\b{name}\.(?:test|exec)\(',
)


def code_lines(page):
    """(line number, the line without a comment) of a page."""
    for number, line in enumerate((ROOT / page).read_text(encoding='utf-8').splitlines(), 1):
        yield number, line.split('//', 1)[0] if not line.lstrip().startswith('*') else ''


def js_found():
    """(page, line number, words or the constant holding them) for each place a page searches or
    compares text by words."""
    hits = []
    for page in PAGES:
        lines = list(code_lines(page))
        constants = {m[1] for _, code in lines for m in JS_CONSTANT.finditer(code) if WORDS.search(m[2])}
        uses = [(name, re.compile(use.format(name=name))) for name in sorted(constants) for use in JS_USES]
        for number, code in lines:
            for pattern in JS_SEARCHES:
                hits += [(page, number, m.group(1)) for m in pattern.finditer(code) if WORDS.search(m.group(1))]
            hits += [(page, number, name) for name, use in uses if use.search(code)]
    return hits


class NoLogicOnWordsTests(unittest.TestCase):
    def test_python_decides_by_codes_not_by_words(self):
        hits = sorted({(f'{name}: {what}', line, words) for name, what, line, words in Scanner().found()})
        unexplained = [hit for hit in hits if not allowed(hit[0])]
        self.assertEqual(unexplained, [], '\n'.join(f'{w} (line {n}): {t!r}' for w, n, t in unexplained))

    def test_the_pages_decide_by_codes_not_by_words(self):
        unexplained = [hit for hit in js_found() if not allowed(f'{hit[0]}: {hit[2]}')]
        self.assertEqual(unexplained, [], '\n'.join(f'{p}:{n}: {t}' for p, n, t in unexplained))

    def test_every_allowed_entry_is_still_needed(self):
        python = {f'{name}: {what}' for name, what, _, _ in Scanner().found()}
        pages = {f'{page}: {words}' for page, _, words in js_found()}
        self.assertEqual(sorted(set(ALLOWED) - python - pages), [])

    def test_the_scanner_finds_what_it_looks_for(self):
        """Each way of deciding by words is found, in a literal and in a constant (imported too),
        and an id or a single word is not."""
        module = ast.parse(SAMPLE)
        found = sorted({line for _, node in walk_with_function(module) for line in sample_hits(node)})
        self.assertEqual(found, [5, 6, 7, 8, 9, 10, 11])


SAMPLE = """import re
from known_fixes import OLD_OWN_CODE
WORDS = 'is not running'
def f(text, state):
    if text == 'Docker is not running': pass
    if WORDS in text: pass
    text.startswith(('a', 'two words'))
    re.search('no such file', text)
    text.split('. Then run ')
    if OLD_OWN_CODE in text: pass
    x = text.replace('the server address below', 'x')
    if state == 'needs_setup' or 'id' in text or text.split(': ') or text == 'Docker': pass
"""


def sample_hits(node):
    """The lines a SAMPLE node is found on by the Scanner's rules (SAMPLE's constants, and the
    real known_fixes' for what it imports)."""
    scanner = Scanner.__new__(Scanner)
    scanner.by_name = {'known_fixes': Module(ROOT / 'known_fixes.py')}
    sample = Module.__new__(Module)
    sample.tree = ast.parse(SAMPLE)
    sample.constants, sample.imported = {'WORDS': 'is not running'}, {'OLD_OWN_CODE': ('known_fixes', 'OLD_OWN_CODE')}
    for searched in scanner.searched(node):
        known = scanner.resolved(sample, searched)
        if known and wordy(known[1]):
            yield node.lineno


if __name__ == '__main__':
    unittest.main()
