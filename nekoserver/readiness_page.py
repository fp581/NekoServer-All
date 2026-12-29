"""The page "Is this computer ready?": what readiness.py found and what setup is about to
change (readiness_changes.py), shown in the terminal before setup changes anything.

  python3 readiness_page.py show ...      the page alone (install.sh --readiness)
  python3 readiness_page.py stops ...     what stops setup, looked at right before the first change

install.sh runs it and passes what only it knows of this Linux (the options in reader()). The
terminal and the setup window show the same page (page()), so its words are here once."""

import argparse
import sys
from pathlib import Path

import neko_common
import readiness
import readiness_changes
from neko_common import read_settings
from translatable import filled, technical

ROOT = Path(__file__).resolve().parent
SETTINGS, TEMPLATE = ROOT / 'my-config.json', ROOT / 'config.json'
TITLE = 'Is this computer ready?'
LOOKING = 'Looking at this computer. This changes nothing, and takes a few seconds...'
CHECK_COMMAND = technical('sudo bash install.sh --readiness')
NOTHING_CHANGED = 'Nothing on this computer has been changed.'
ONLY_PYTHON = 'Nothing on this computer has been changed, except that Python was installed when you said yes to it.'
INTRO = '{changed} Setup only looked.'
# The three groups of the page, in its order: each kind of finding and its title.
GROUPS = (
    (readiness.STOP, 'Must be fixed first'),
    (readiness.WARNING, 'Good to know before you go on'),
    (readiness.INFO, 'What we found'),
)
CHANGES_TITLE = 'What setup is about to change on this computer'
ALL_FINE = 'Setup found nothing that stands in the way.'
EVERYTHING = 'Show everything'
SEE_EVERYTHING = filled('To see everything setup found, run  {command} .', command=CHECK_COMMAND)
CHANGED_SINCE = (
    'Something on this computer changed since the check, so setup stops here. Fix this, then run setup again:'
)


def nothing_changed(options):
    """What is true to say of this computer before setup's first change."""
    return ONLY_PYTHON if options.python_added else NOTHING_CHANGED


def groups_of(findings, kinds):
    """The page's groups of these kinds that have a finding."""
    shown = [(kind, title, readiness.of_kind(findings, kind)) for kind, title in GROUPS if kind in kinds]
    return [{'kind': kind, 'title': title, 'lines': lines} for kind, title, lines in shown if lines]


def page(findings, computer, intro, short=False):
    """The page, as the terminal and the window both show it. `short` (a server that is set up
    already): only what stops setup or is worth knowing, and what changes this time; the facts
    are in `rest`."""
    worth = (readiness.STOP, readiness.WARNING)
    kinds = worth if short else (*worth, readiness.INFO)
    changes = readiness_changes.ahead_again(computer) if short else readiness_changes.ahead(computer)
    return {
        'title': TITLE,
        'intro': intro,
        'groups': groups_of(findings, kinds),
        'fine': '' if groups_of(findings, worth) else ALL_FINE,
        'rest': {'title': EVERYTHING, 'groups': groups_of(findings, (readiness.INFO,))} if short else None,
        'changes_title': CHANGES_TITLE,
        'changes': [{'title': title, 'lines': lines} for title, lines in changes],
        'stopped': bool(readiness.of_kind(findings, readiness.STOP)),
    }


def lines_of(shown):
    """The page's lines in the terminal."""
    lines = ['', f"=== {shown['title']} ===", shown['intro']]
    for group in shown['groups']:
        lines += ['', group['title'] + ':', *('  - ' + line for line in group['lines'])]
    if shown['fine']:
        lines += ['', shown['fine']]
    if shown['rest']:
        lines += ['', SEE_EVERYTHING]
    if not shown['stopped']:
        lines += ['', shown['changes_title'] + ':']
        for part in shown['changes']:
            lines += [f"  {part['title']}:", *('    - ' + line for line in part['lines'])]
    return lines


def settings():
    """The settings of this folder, or the ones it comes with. Read only: setup makes the
    person's own file once they have agreed."""
    for path in (SETTINGS, TEMPLATE):
        try:
            return read_settings(path)
        except (OSError, RuntimeError, ValueError):
            continue
    return {}


def this_computer(options):
    """This computer as readiness.py reads it, with what install.sh passed."""
    config = settings()
    return readiness.Computer(
        config=config,
        here=readiness.found_here(SETTINGS),
        server=neko_common.server_exists(config),
        packages_at=options.packages_at,
        least_free=options.least_free,
        clean_hint=options.clean_hint,
        missing_tools=tuple(options.missing.split()),
        apps_ahead=not any(argument.startswith('--module') for argument in options.setup),
        only_looking=options.action == 'show',
    )


def show(options, output=print):
    """The page alone. 1 when something stops setup."""
    output(LOOKING)
    computer = this_computer(options)
    shown = page(readiness.gather(computer), computer, filled(INTRO, changed=nothing_changed(options)))
    for line in lines_of(shown):
        output(line)
    return int(shown['stopped'])


def stops(options, output=lambda line: print(line, file=sys.stderr)):
    """Right before setup's first change: 1, with the reasons, when something stops it now."""
    found = readiness.stops_now(this_computer(options))
    if not found:
        return 0
    for line in (nothing_changed(options), CHANGED_SINCE, *found):
        output(line)
    return 1


ACTIONS = {'show': show, 'stops': stops}


def reader():
    """What install.sh passes: the action, what it knows of this Linux, and setup's own arguments."""
    parser = argparse.ArgumentParser(prog='readiness_page.py')
    parser.add_argument('action', choices=ACTIONS)
    parser.add_argument('--packages-at', default='/', help='the folder packages are downloaded to')
    parser.add_argument('--least-free', type=int, default=0, help='the room they need there, in MB')
    parser.add_argument('--clean-hint', default='', help='the command that frees some room there')
    parser.add_argument('--missing', default='', help='the packages of the small tools that are missing')
    parser.add_argument('--python-added', action='store_true', help='Python was installed for the check')
    parser.add_argument('setup', nargs='*', help="setup's own arguments")
    return parser


def main(argv):
    options = reader().parse_args(argv)
    return ACTIONS[options.action](options)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
