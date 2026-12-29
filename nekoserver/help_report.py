"""The report for a helper from a terminal: sudo bash install.sh --report.

For a server whose dashboard does not open. NekoServer's own program makes the report
(runtime/src/report.rs), the same as on the dashboard's Help page: every rule about what may
be in it lives there. This file finds that program, shows the text and saves it beside the
person. When no such program runs here yet, it makes a short report of its own, from fixed
fields alone and without a single line of a log.
"""

import contextlib
import datetime
import json
import os
import platform
import pydoc
import re
import subprocess
import sys
from pathlib import Path

import native_runtime
from neko_common import MY_SETTINGS, SHARED, VERSION, release_rank
from translatable import filled

ROOT = Path(__file__).resolve().parent
LIST = SHARED['diagnostic_report']
INSTALLED = Path('/usr/local/lib/nekoserver-dashboard')
DASHBOARD_SETTINGS = Path('/etc/nekoserver-dashboard/config.json')  # modules/dashboard.py COLLECTOR_SETTINGS
SETUP_STATE = Path('/root/.local/state/nekoserver/state.json')
OS_RELEASE = Path('/etc/os-release')
# Longer than the program takes by itself (report.rs TIME, and a drive that is slow to answer).
WAIT_SECONDS = 60
# The first line of every report. A temporary file that starts with it is one of ours.
HEADING = 'NekoServer report'
TEMPORARY = '.nekoserver-report-'
# What a Linux calls itself, as report.rs MODEL_FORM allows it.
LINUX_NAME = re.compile(r'[A-Za-z0-9 ()/.,:+_@-]{1,120}')

SHORT = (
    "The full report could not be made, because NekoServer's background program did not run. "
    'This shorter one has the basics.'
)
SAVED = 'Saved as {path}'
READ_IT = (
    'The report leaves out your passwords, keys, addresses, names and the names of your files. Read it before you '
    'send it. If you see anything private, do not send it, and tell us. NekoServer does not send it anywhere.'
)
NOT_SAVED = (
    'Could not save the report here: {why}. It is shown above. You can also run the command from another folder.'
)


def programs(root=ROOT, installed=INSTALLED):
    """The NekoServer programs that may make the report: the installed ones, the newest
    first, then this folder's own (setup stopped before it installed one)."""
    found = sorted(
        (path for path in Path(installed).glob('v*') if release_rank(path.name)),
        key=lambda path: release_rank(path.name),
        reverse=True,
    )
    return [folder / native_runtime.NAME for folder in found] + [Path(root) / 'runtime/bin' / native_runtime.NAME]


def settings(root=ROOT, installed=DASHBOARD_SETTINGS):
    """The settings the report starts from: the installed ones, else this folder's."""
    return installed if Path(installed).is_file() else Path(root) / MY_SETTINGS


def full_report(run=subprocess.run):
    """The report as NekoServer's program makes it, or None when none runs here."""
    for program in programs():
        if not program.is_file():
            continue
        command = [str(program), 'diagnostic-report', '--config', str(settings())]
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            made = run(command, capture_output=True, text=True, timeout=WAIT_SECONDS, check=False)
            if made.returncode == 0 and made.stdout.startswith(HEADING + '\n'):
                return made.stdout
    return None


def label(section, field):
    """The field's name, only when the list of what may be in a report has it."""
    fields = next(s['fields'] for s in LIST['sections'] if s['id'] == section)
    return next(f['label'] for f in fields if f['id'] == field)


def linux_name(path=OS_RELEASE):
    try:
        lines = Path(path).read_text(errors='replace').splitlines()
    except OSError:
        return 'unknown'
    named = [line.partition('=')[2].strip('"') for line in lines if line.startswith('PRETTY_NAME=')]
    return named[0] if named and LINUX_NAME.fullmatch(named[0]) else 'unknown'


def setup_steps(path=SETUP_STATE):
    """[(step, how it ended)] of setup's own record, without its reasons: they are free text."""
    try:
        states = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    known = {name: state for name, state in states.items() if name in LIST['steps'] and isinstance(state, dict)}
    ended = {name: state.get('status') for name, state in known.items()}
    return [(name, status if status in LIST['words'] else 'unknown') for name, status in ended.items()]


def short_report(now):
    """The report without NekoServer's program: only what these few lines ask for."""
    lines = [
        HEADING,
        f'Format: {LIST["format"]}',
        SHORT,
        f'{label("about", "made_at")}: {now:%Y-%m-%d %H:%M}',
        f'{label("nekoserver", "version")}: {VERSION}',
        f'{label("computer", "linux")}: {linux_name()}',
        f'{label("computer", "kernel")}: {platform.release()}',
        *(f'{label("nekoserver", "step")}: {name}: {status}' for name, status in setup_steps()),
    ]
    return '\n'.join(lines) + '\n'


def cleared(folder):
    """A temporary file a cut-off run of this command left here goes, when its first line
    proves that it is one."""
    for path in Path(folder).glob(TEMPORARY + '*.tmp'):
        with contextlib.suppress(OSError):
            if path.is_symlink() or not path.is_file():
                continue
            with path.open(errors='replace') as file:
                ours = file.readline() == HEADING + '\n'
            if ours:
                path.unlink()


def new_file(path):
    """`path` made and opened for writing: refused when anything is there already."""
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)


def free_name(folder, now):
    """The report's name in `folder`, taken for it: with -2, -3 when the name is in use."""
    name = f'nekoserver-report-{now:%Y-%m-%d-%H%M}'
    number = 1
    while True:
        path = folder / (f'{name}.txt' if number == 1 else f'{name}-{number}.txt')
        try:
            os.close(new_file(path))
            return path
        except FileExistsError:
            number += 1


def save(text, folder, now, owner=None):
    """The report as a new file in `folder` that only `owner` can read. It is written whole
    under a temporary name first; a file that was there is never touched."""
    folder = Path(folder)
    cleared(folder)
    temporary = folder / f'{TEMPORARY}{os.urandom(4).hex()}.tmp'
    file = new_file(temporary)
    try:
        with os.fdopen(file, 'wb') as stream:
            stream.write(text.encode())
            stream.flush()
            if owner:
                # A USB stick (exFAT) keeps no owners: whoever plugged it in can read it.
                with contextlib.suppress(PermissionError):
                    os.fchown(stream.fileno(), *owner)
            os.fsync(stream.fileno())
        path = free_name(folder, now)
        try:
            os.replace(temporary, path)
        except OSError:
            path.unlink()  # the empty file that held the name
            raise
        return path
    finally:
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()


def person():
    """(uid, gid) of the person who ran sudo, or None for root itself."""
    ids = os.environ.get('SUDO_UID', ''), os.environ.get('SUDO_GID', '')
    return tuple(map(int, ids)) if all(value.isdecimal() for value in ids) else None


def main():
    if os.geteuid() != 0:
        print('Run it with sudo:  sudo bash install.sh --report', file=sys.stderr)
        return 1
    print('Making the report. This can take up to a minute...', flush=True)
    now = datetime.datetime.now()
    text = full_report() or short_report(now)
    # At a terminal a page at a time; else as it is.
    pydoc.pager(text)
    print(READ_IT)
    try:
        path = save(text, Path.cwd(), now, person())
    except OSError as exc:
        print(filled(NOT_SAVED, why=exc.strerror or 'an unknown error'), file=sys.stderr)
        return 1
    print(filled(SAVED, path=path))
    return 0
