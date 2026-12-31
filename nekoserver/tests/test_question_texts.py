"""The words of every question setup, the recovery menu and the uninstaller
ask are held by a golden file (tests/golden/questions.txt), so a change to a question
shows in review. They are read from the source: every text handed to something that asks
(input, getpass, yes_no, a step's `question=`, the helpers that ask in the terminal and
the window alike). A value put into a question at run time shows as {its name}. A question
kept in a constant is read through it: a module-level text or table of texts (every entry
of a table, joined by " | "), a name given a question once in the same function, and the
sentence handed to filled(). A question named by its id in questions.py shows in its words
there (the question, then " — " and the line under it).

When a change is meant, write the list again on purpose:

    NEKO_UPDATE_GOLDEN=1 python3 -m unittest tests.test_question_texts
"""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import ast
import difflib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
GOLDEN = ROOT / 'tests' / 'golden' / 'questions.txt'
UPDATE = os.environ.get('NEKO_UPDATE_GOLDEN') == '1'

# What asks: the name called, and which argument is the question.
ASKERS = {
    'input': 0,
    'getpass': 0,
    'yes_no': 0,
    'prompt': 0,
    'ask': 0,
    'input_fn': 0,
    'ask_terminal': 0,
    'typed': 1,
    'private_entry': 0,
    'ask_choice': 0,
    'ask_on_page': 1,
    'page_field': 2,
    'new_password': 0,
}
# ... and what takes it by name (a guided step's own question, a part's one question).
NAMED = ('question',)
# guided_setup.part(ctx, title, steps, question): its fourth argument.
PART_QUESTION = 3


def text_of(node, names=None):
    """A question as written: its words, with {name} for what is put in at run time. None
    for something that is not text and names no text (`names`: what the names in scope
    hold, from scope_names)."""
    names = names or {}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            else:
                parts.append('{' + ast.unparse(value.value) + '}')
        return ''.join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text_of(node.left, names), text_of(node.right, names)
        if left is None and right is None:
            return None
        return (left if left is not None else '{' + ast.unparse(node.left) + '}') + (
            right if right is not None else '{' + ast.unparse(node.right) + '}'
        )
    if isinstance(node, ast.IfExp):
        return either_of([node.body, node.orelse], names)
    return named_text(node, names)


def either_of(nodes, names):
    """Several texts one place can ask, joined by " | "; None when none is text."""
    texts = [text_of(node, names) for node in nodes]
    return ' | '.join(text for text in texts if text) or None


def named_text(node, names):
    """A question kept elsewhere: a name holding one, an entry of a table of them (every
    entry, as the entry used is chosen at run time), or the sentence filled() fills in."""
    if isinstance(node, ast.Name) and node.id in names:
        held = names[node.id]
        return text_of(held, {key: value for key, value in names.items() if key != node.id})
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        table = names.get(node.value.id)
        if isinstance(table, ast.Dict):
            return either_of(table.values, names)
    if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'filled' and node.args:
        return text_of(node.args[0], names)
    return None


def assigned_once(body_nodes):
    """The simple names given a value exactly once among these nodes, with that value."""
    seen = {}
    for node in body_nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            seen.setdefault(node.targets[0].id, []).append(node.value)
    return {name: values[0] for name, values in seen.items() if len(values) == 1}


def asked_in(node):
    """The arguments of one call that are questions."""
    name = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
    asked = []
    if name in ASKERS and len(node.args) > ASKERS[name]:
        asked.append(node.args[ASKERS[name]])
    if name == 'part' and len(node.args) > PART_QUESTION:
        asked.append(node.args[PART_QUESTION])
    return asked + [keyword.value for keyword in node.keywords if keyword.arg in NAMED]


def questions_in(source):
    """Every question in one file's source, in the order they are written."""
    tree = ast.parse(source)
    module_names = assigned_once(tree.body)
    found = []
    scopes = [(tree, module_names)]
    while scopes:
        scope, names = scopes.pop()
        for node in scope_nodes(scope):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes.append((node, {**names, **assigned_once(ast.walk(node))}))
            elif isinstance(node, ast.Call):
                for argument in asked_in(node):
                    text = text_of(argument, names)
                    if text and text.strip() and any(letter.isalpha() for letter in text):
                        found.append((node.lineno, ' '.join(by_id(text).split())))
    return [text for _, text in sorted(set(found))]


def by_id(text):
    """A question named by its id in questions.py ("keep_fewer"), in its words there: the
    question, then " — " and the line under it; one written whole for each case, each
    case's (joined by " | "). Other text is returned as it is."""
    import questions  # noqa: PLC0415  (setup's own module, from the folder the tests run in)

    def one(asked):
        return ' — '.join(filter(None, [asked.get('title'), asked.get('hint')]))

    def worded(part):
        asked = questions.Q.get(part)
        if asked is None:
            return part
        cases = asked.get('variants') or {None: {}}
        return ' | '.join(one({**asked, **case}) for case in cases.values())

    return ' | '.join(worded(part) for part in text.split(' | '))


def scope_nodes(scope):
    """Every node in one scope, with the functions inside it but not their insides."""
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            pending.extend(ast.iter_child_nodes(node))


def files(root=ROOT):
    return sorted([*root.glob('*.py'), *root.glob('modules/*.py')])


def listed(root=ROOT, read=None):
    """The golden text: each file with a question, then its questions."""
    lines = []
    for path in files(root):
        source = read(path) if read else path.read_text(encoding='utf-8')
        asked = questions_in(source)
        if asked:
            lines.append(path.relative_to(root).as_posix())
            lines += ['    ' + text for text in asked]
    return '\n'.join(lines) + '\n'


class QuestionTextTests(unittest.TestCase):
    def test_the_questions_are_the_golden_text(self):
        now = listed()
        if UPDATE:
            GOLDEN.write_bytes(now.encode())  # as written here, whatever this computer's line ends are
        kept = GOLDEN.read_bytes().decode() if GOLDEN.is_file() else ''
        diff = '\n'.join(difflib.unified_diff(kept.splitlines(), now.splitlines(), 'golden', 'now', lineterm=''))
        self.assertEqual(now, kept, 'a question changed (write the list again if it was meant):\n' + diff)

    def test_the_reader_finds_a_question_however_it_is_written(self):
        source = (
            "answer = input('Number of the drive: ')\n"
            "ok = yes_no(f'Install {GROUP_NAMES[group]}?', prompt, output)\n"
            "name = typed(input_fn, 'Type ' + name + ' to confirm: ')\n"
            "done = guided_setup.checkpoint(ctx, 'Title', [], question='Is it on?')\n"
            "part(ctx, 'Phone', steps, 'Is your phone set up?')\n"
            "x = ask(question)\n"
            "y = prompt('one' if first else 'two')\n"
            "KEEP = '{keep}: press Enter: '\n"
            "PICKS = {True: 'Numbers to add: ', False: 'Numbers (Enter skips): '}\n"
            "def times(keep):\n"
            "    page_field('daily', prompt, filled(KEEP, keep=keep))\n"
            "    question = PICKS[bool(keep)]\n"
            "    ask(question)\n"
        )
        self.assertEqual(
            questions_in(source),
            [
                'Number of the drive:',
                'Install {GROUP_NAMES[group]}?',
                'Type {name} to confirm:',
                'Is it on?',
                'Is your phone set up?',
                'one | two',
                '{keep}: press Enter:',
                'Numbers to add: | Numbers (Enter skips):',
            ],
        )

    def test_no_question_is_the_old_one_that_could_be_any_steps(self):
        self.assertNotIn('Have you completed this step successfully', listed())


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    unittest.main()
