"""A text that names a button, a page or a card uses the name it has now.

"Press Scan for drives", "the Media folders page", "Server health → Health checks": when a label
changes, every text that names it must change with it, or a person looks for a button that is not
there. This test reads every text of the product's Python files and of the two pages (the
dashboard and the setup window), takes what each one tells the person to press, select or choose
and each page or card it names, and checks that the dashboard, the setup window or one of setup's
questions has it. A name of something outside NekoServer (another app's menu, a key of the
keyboard) is in ELSEWHERE, with where it is. The runtime's texts (Rust) are read too.

The guides are read the same way: what they set in bold as a button, a page, a tab or a place
("press **Save schedule**", "**Updates** → **App updates**") is there, and none of them uses a
name the glossary (WRITING-GLOSSARY.md) replaced."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ('dashboard/app.js', 'setup-gui/setup.js')
HTML = ('dashboard/index.html', 'setup-gui/index.html')

# Text, comments and regular expressions of a script, so that only its strings are read.
JS_TOKENS = re.compile(
    r"//[^\n]*|/\*.*?\*/|'((?:\\.|[^'\\\n])*)'|\"((?:\\.|[^\"\\\n])*)\"|`((?:\\.|[^`\\])*)`"
    r'|/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[gimsuy]*(?=\s*[.,;)\]])',
    re.S,
)
# Setup's and the recovery menu's questions, the steps' titles and the parts of the first page.
LABEL_FILES = (
    'questions.py',
    'wizard.py',
    'explanations.py',
    'recovery_wizard.py',
    'modules/heartbeat.py',
    'modules/notifications.py',
)
# What an earlier release wrote, kept to know its records by and never said any more.
FROZEN = re.compile(r'^(?:pub )?const OLD_HOLD_WORDS\b.*?^\];$', re.M | re.S)
RUST_STRING_JSON = re.compile(r'"([^"\\]+)"')
RUST_STRING = re.compile(r'^[ \t]*//[^\n]*$|"((?:\\.|[^"\\])*)"', re.M | re.S)

# "press X", "select X", "choose X": the words a text names a button by. What follows starts with
# a capital letter, perhaps inside quotation marks.
PRESSED = re.compile(r'\b(?:[Pp]ress|[Ss]elect|[Cc]lick|[Tt]ap|[Cc]hoose|[Rr]ight-click)\s+(?P<label>["“]?[A-Z][^\n]*)')
PAGE = re.compile(
    r"\b(?:the|The|on|On|Open|open|See|see) (?:dashboard's )?(?P<name>[A-Z][a-z]+(?: (?:&|[A-Z][a-z]+|[a-z]{4,8})){0,2}) page\b"
)
CARD = re.compile(r'\bthe ["“]?(?P<name>[A-Z][a-z]+(?: (?:a|to|for|[A-Z]+|[a-z]{4,9})){0,4})["”]? card\b')
# Names pages and parts of pages had before, where a text still sends a person there. They hold
# no word "page" to be found by, so they are looked for by name.
RETIRED = re.compile(
    r'\b(?:on|On|in|In|open|Open|see|See) (?:Your apps|Needs attention|Checks & monitoring|Backups & protection)\b'
)
PLACE = re.compile(r'(?:(?:Open|Check|See) )?(?P<page>[A-Z][A-Za-z& ]+?) → (?P<heading>[A-Z][^.,;)"”]*)')
# What may stand right after a label that is not in quotation marks; anything else means that the
# label goes on and is another one ("Delete the old copy" is not "Delete").
AFTER = re.compile(
    r'(?:$|\s*[^\w\s&]|\s+(?:on|in|and|or|again|there|under|beside|for|at|below|above|first|when|then|from|with|here|'
    r'before|after|now|button|instead|next|once|if|to|page|card|yourself|by|shows|names|says)\b)'
)

# Names of things outside NekoServer's own pages: what a text may name that no page here has.
ELSEWHERE = {
    'Enter alone': 'the keyboard',
    'Ctrl+C': 'the keyboard',
    'Ctrl+L': 'the keyboard',
    'Enabled': "Radarr's, Sonarr's, Lidarr's and Prowlarr's Authentication Required setting",
    'Form': "Bazarr's Authentication setting",
    'Select': "Radarr's and Sonarr's lists",
    'Test': "Prowlarr's form for a source",
    'Upload': "Immich's page",
    'Administration': "Nextcloud's settings",
    'Security': "a page of Nextcloud's settings",
    'Discover': "the Streamyfin app's search",
    'Grant access': "Nextcloud's sign-in page",
    'Log in': "the Nextcloud app's first page",
    'Install app': "a phone browser's menu",
    'Share': "Safari's button",
    'Share…': "Tailscale's menu of a machine",
    'Copy invite link': "Tailscale's tab for sharing a machine",
    'Copy share link': "Tailscale's button for sharing a machine",
    'Disable key expiry': "Tailscale's menu of a machine",
    'Approve': "Tailscale's page of a machine",
    'Enable HTTPS': "Tailscale's DNS page",
    'Enable MagicDNS': "Tailscale's DNS page",
    'Tailscale download': "a page of Tailscale's",
    'Disable': "Jellyfin's page of a plugin",
    'This PC': 'Windows File Explorer',
    'Go': "the Mac Finder's menu",
    'NekoServer Dashboard': "the desktop's app menu (modules/desktop.py makes it)",
    'Access controls': "a page of Tailscale's",
    'I AGREE': "a package's own answer (a format)",
    'Report a vulnerability': "GitHub's Security tab",
    'Quick Connect': "Jellyfin's sign-in screen on a TV",
    'Scan All Libraries': "Jellyfin's Dashboard, Libraries",
    'Create user': "Immich's Users page",
    'Reset password': "Immich's page of a user",
    'Edit': "Nextcloud's Accounts page",
    'Remove': "Tailscale's menu of a machine",
    'Ctrl+Alt+T': 'the keyboard',
}

# ---- the guides ----
REPOSITORY = ROOT.parent
GUIDES = [
    *(REPOSITORY / name for name in ('README.md', 'SECURITY.md', 'THREAT-MODEL.md', 'CONTRIBUTING.md')),
    *sorted(ROOT.glob('*.md')),
    *sorted((ROOT / 'tests/journeys').glob('*.md')),
]
# The two pages about writing name old labels and examples on purpose.
ABOUT_WRITING = ('WRITING.md', 'WRITING-GLOSSARY.md')
# More files with labels a guide sends a person to: the download sources and Family Nest's questions.
GUIDE_LABEL_FILES = ('media-connect.py', 'modules/family_nest.py')
# The recovery menu's choices go on after their name: "As of an earlier backup: choose the date".
MENU_FILES = ('recovery_wizard.py',)
MENU_NAME = re.compile(r'^([A-Z][^:({\n]{3,60}?)(?=:| \()')
BOLD = r'\*\*(?P<label>[A-Z][^*\n]{1,70})\*\*'
# Where a guide names a label of NekoServer's, set in bold.
GUIDE_NAMES = (
    re.compile(r'\b(?:[Pp]ress(?:es)?|[Cc]hoose|[Ss]elect|[Cc]lick|[Tt]ap)\s+' + BOLD),
    re.compile(
        r'\b(?:[Oo]pen|[Oo]n|[Uu]nder|[Tt]he|[Ii]n) (?:the )?(?:dashboard.s )?'
        + BOLD
        + r'(?= (?:page|tab|card|button)\b)'
    ),
    re.compile(BOLD + r'(?= → )'),
    re.compile(r'→ ' + BOLD),
)
# Names the glossary replaced that a guide must not bring back. Not here: a name that is still
# right elsewhere ("Needs attention" is a state, so only the page of that name is looked for).
REPLACED = re.compile(
    r'\*\*(?:Your apps|Movies and shows|Try again|Skip for now|Look again|Delete the old copy|Move back)\*\*'
    r'|\b(?:[Ss]kip for now|External drive missing|Look again|Starts by itself|Checks & monitoring|Restore tried|Add the ticked ones'
    r'|offline backup|app SSD|application SSD|media HDD|[Tt]his PC\'s|[Mm]onthly updates?|[Oo]utside heartbeat|[Ss]erver heartbeat'
    # The server settings backup, the weekly copies and the Linux updates. (The snapshot named "before the
    # monthly system update" keeps its name: snapper finds it by it.)
    r'|[Hh]ost and user snapshots?|[Hh]ost (?:backup|snapshot)s?|[Ss]ettings and (?:user files|home folders)|[Ss]ystem backups?'
    r'|[Ss]ystem and user settings|(?:[Nn]ightly|[Aa]pp and) settings backups?|USB photo backup|[Ww]eekly photo backups?'
    r'|(?<!before the monthly )[Ss]ystem updates?)\b'
    r'|\b(?:on|On|in|In|under|Under|the|The) \*{0,2}Needs attention\*{0,2}(?= (?:page|list|says|shows|lists)|[.,;)])'
)


def python_texts(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    docs = {
        id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    inside = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            inside.update(id(value) for value in node.values)
            yield ''.join(value.value if isinstance(value, ast.Constant) else '{}' for value in node.values)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs | inside:
            yield node.value


def script_texts(path):
    for found in JS_TOKENS.finditer(path.read_text(encoding='utf-8')):
        text = next((group for group in found.groups() if group is not None), None)
        if text is not None:
            yield text.replace("\\'", "'").replace('\\n', '\n')


def without_tests(source):
    """A Rust file without what it builds for its tests only. That may stand anywhere in the file:
    each item marked #[cfg(test)] goes, up to the line that closes it, and what follows stays."""
    kept, lines = [], iter(source.split('\n'))
    for line in lines:
        if not line.lstrip().startswith('#[cfg(test)]'):
            kept.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        item = next((text for text in lines if not text.lstrip().startswith(('#[', '//'))), '')
        if not item.rstrip().endswith((';', ',')):
            next((text for text in lines if re.fullmatch(re.escape(indent) + r'[}\])]+[;,]?', text.rstrip())), None)
    return '\n'.join(kept)


def rust_texts(path):
    """The strings of a Rust file without its tests, a line broken with a backslash joined again."""
    source = FROZEN.sub('', without_tests(path.read_text(encoding='utf-8')))
    for found in RUST_STRING.finditer(source):
        if found[1]:
            yield re.sub(r'\\\n\s*', '', found[1]).replace('\\"', '"').replace('\\n', '\n')


class PageTexts(HTMLParser):
    """The texts and accessible names of a page's own HTML."""

    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        self.found += [value for name, value in attrs if name in ('title', 'aria-label', 'placeholder') and value]

    def handle_data(self, data):
        if data.strip():
            self.found.append(' '.join(data.split()))


def html_texts(path):
    page = PageTexts()
    page.feed(path.read_text(encoding='utf-8'))
    return page.found


def product_python():
    return [path for path in [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py')] if not path.name.startswith('test_')]


def guide_text(path):
    """A guide's text without its code blocks and comments, each paragraph on one line, so a
    label or a name broken over two lines is read whole."""
    text = re.sub(r'```.*?```|<!--.*?-->', '', path.read_text(encoding='utf-8'), flags=re.S)
    return re.sub(r'(?<=\S)[ \t]*\n[ \t]*(?=[^\s|#>*\d-])', ' ', text)


def guide_labels():
    """What a guide's label may be beside the pages' and setup's: the other steps' questions,
    and the names of the recovery menu's choices."""
    texts = [text.strip() for name in GUIDE_LABEL_FILES for text in python_texts(ROOT / name)]
    menus = (MENU_NAME.match(text) for name in MENU_FILES for text in python_texts(ROOT / name))
    return {text for text in texts if 1 < len(text) <= 70} | {found[1].strip() for found in menus if found}


def plain(label):
    """A label as it is compared: one kind of apostrophe, no menu number, no stop."""
    return re.sub(r'^\d+\. ', '', label.replace('\u2019', "'")).rstrip('.,:;')


def unknown_in_guide(text, known, more):
    """The labels a guide sets in bold as something to press or open that no page has."""
    for pattern in GUIDE_NAMES:
        for found in pattern.finditer(text):
            label = plain(found['label'])
            if label not in more and not any(
                known.has(form) for form in (label, label.replace("'", '\u2019'), label + '?')
            ):
                yield f'{label}   in: {text[max(0, found.start() - 40) : found.end() + 20]!r}'


def as_pattern(label):
    """A label as a pattern: each {mark} in it stands for any words."""
    return re.compile(re.sub(r'\\\{\w*\\\}', '.+?', re.escape(label)))


def labels():
    """Every whole text of the pages and of setup's questions that can be a label: short, one
    line, starting with a capital letter, and no sentence."""
    texts = [text for page in PAGES for text in script_texts(ROOT / page)]
    texts += [text for page in HTML for text in html_texts(ROOT / page)]
    texts += [text for name in LABEL_FILES for text in python_texts(ROOT / name)]
    texts += RUST_STRING_JSON.findall((ROOT / 'runtime/src/shared.json').read_text(encoding='utf-8'))
    # A choice of a menu may go on after its name ("Repair a drive. A repair changes the drive ...").
    texts += [text.split('. ')[0] for text in texts if '. ' in text]
    short = (re.sub(r'\s*[→↗]$', '', text.strip()) for text in texts)
    return sorted({t for t in short if 1 < len(t) <= 70 and t[0].isupper() and '\n' not in t and not t.endswith('.')})


class Known:
    def __init__(self):
        found = labels()
        self.whole = {label for label in found if '{' not in label} | set(ELSEWHERE)
        self.patterns = [as_pattern(label) for label in found if '{' in label and re.search(r'[A-Za-z]{3,} ', label)]

    def has(self, name):
        name = name.strip()
        return name in self.whole or any(pattern.fullmatch(name) for pattern in self.patterns)

    def starts(self, text):
        """Whether `text` starts with a label that ends there."""
        words = [found.end() for found in re.finditer(r'[^\s]+', text)]
        ends = {
            end - len(cut)
            for end in words
            for cut in ('', '.', ',', ')', '),', ').', ':', ';', '?')
            if text[:end].endswith(cut)
        }
        return any(
            self.has(text[:end]) and AFTER.match(text[end:]) and not self.longer_one_meant(text, end) for end in ends
        )

    def longer_one_meant(self, text, end):
        """Whether the text goes on as a longer label does, and then differs from it: "Restore from a
        Family Nest" means "Restore from Family Nest", never a button "Restore"."""
        begun = re.match(re.escape(text[:end]) + r' [a-z]+ ', text)
        return bool(begun) and any(label.startswith(begun[0]) for label in self.whole)


def named(text):
    """What a text names: (kind, name or the text from the name on)."""
    for found in PRESSED.finditer(text):
        label = found['label']
        if label[0] in '"“':
            yield 'button', re.split(r'["”]', label[1:])[0].rstrip('.,')
        else:
            yield 'pressed', label
    for kind, pattern in (('page', PAGE), ('card', CARD)):
        for found in pattern.finditer(text):
            yield kind, found['name']
    for found in RETIRED.finditer(text):
        yield 'page', 'retired: ' + found[0]
    for found in PLACE.finditer(text):
        yield 'page', found['page'].strip()
        yield 'pressed', found['heading'].strip()


def unknown(texts, known):
    """The names in `texts` that no page has."""
    for text in texts:
        for kind, name in named(text):
            if not (known.starts(name) if kind == 'pressed' else known.has(name)):
                yield f'{kind}: {name[:80]}   in: {text[:160]!r}'


class QuotedLabelTests(unittest.TestCase):
    maxDiff = None

    def test_an_old_name_is_found_out(self):
        known = Known()
        for text in (
            'Press Try again on the page.',
            'Then press "Look again".',
            'Use the card on Your apps.',
            'Select Delete the old copy to go on.',
            'The Backup drives page shows it.',
            'See Server health → Checks & monitoring.',
            'Run setup again and choose Restore from a Family Nest (sudo bash install.sh).',
        ):
            with self.subTest(text=text):
                self.assertEqual(len(list(unknown([text], known))), 1)

    def test_what_a_rust_file_says_after_a_test_item_is_read(self):
        source = 'const A: &str = "a";\n#[cfg(test)]\nmod tests {\n    "b"\n}\n#[cfg(test)]\nuse x;\nfn c() { "c" }'
        self.assertEqual(without_tests(source), 'const A: &str = "a";\nfn c() { "c" }')

    def test_python_and_the_pages_name_what_is_there(self):
        known = Known()
        found = []
        for path in product_python():
            found += [f'{path.name}: {row}' for row in unknown(python_texts(path), known)]
        for page in PAGES:
            found += [f'{page}: {row}' for row in unknown(script_texts(ROOT / page), known)]
        for page in HTML:
            found += [f'{page}: {row}' for row in unknown(html_texts(ROOT / page), known)]
        self.assertEqual(found, [], '\n' + '\n'.join(found))

    def test_the_runtime_names_what_is_there(self):
        known = Known()
        found = []
        for path in sorted((ROOT / 'runtime/src').rglob('*.rs')):
            found += [f'{path.name}: {row}' for row in unknown(rust_texts(path), known)]
        self.assertEqual(found, [], '\n' + '\n'.join(found))

    def test_the_guides_name_what_is_there(self):
        known, more = Known(), {plain(label) for label in guide_labels()}
        found = []
        for path in GUIDES:
            if path.name not in ABOUT_WRITING:
                found += [f'{path.name}: {row}' for row in unknown_in_guide(guide_text(path), known, more)]
        self.assertEqual(found, [], '\n' + '\n'.join(found))

    def test_a_label_a_guide_makes_up_is_found_out(self):
        known, more = Known(), {plain(label) for label in guide_labels()}
        for text in (
            'Press **Look again**.',
            'Open the **Backup drives** page.',
            'See **Server health** → **Drives that fail**.',
        ):
            with self.subTest(text=text):
                self.assertEqual(len(list(unknown_in_guide(text, known, more))), 1)
        # The number of a menu's choice, and a choice that goes on after its name, are no mistake.
        for text in ('Choose **1. Restore something from a backup**.', 'Choose **As of an earlier backup**.'):
            self.assertEqual(list(unknown_in_guide(text, known, more)), [])

    def test_no_guide_brings_back_a_name_the_glossary_replaced(self):
        found = []
        for path in GUIDES:
            if path.name in ABOUT_WRITING:
                continue
            text = guide_text(path)
            found += [
                f'{path.name}: {hit[0]}   in: {text[max(0, hit.start() - 60) : hit.end() + 40]!r}'
                for hit in REPLACED.finditer(text)
            ]
        self.assertEqual(found, [], '\n' + '\n'.join(found))


if __name__ == '__main__':
    unittest.main()
