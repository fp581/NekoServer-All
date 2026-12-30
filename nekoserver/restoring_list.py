"""The list of what comes back after a drive was lost (restoring.json, beside the Drives
page's journal on the system drive): one line per kind of files, with the copy chosen for it and
how far it is. The page "Broken or missing drive" shows it, setup reads it to keep Nextcloud closed
(neko_common.files_awaited), and it survives restarts.

A line: {"kind", "state" (neko_common.FILES_...), "copy" (which backup, None: not chosen yet),
"folder" (where the copy is being made), "message", "advice", "files", "not_restored"}."""

import os
import time
from pathlib import Path

from neko_common import (
    FILES_PLACED,
    FILES_WAITING,
    NOT_BACK,
    RESTORING_FORMAT,
    RESTORING_LIST,
    atomic_json,
    ensure_directory,
    read_journal,
)


def path_in(state=None):
    """The list in the folder `state` (a test's own), else the server's."""
    return Path(state) / RESTORING_LIST.name if state else RESTORING_LIST


def read(state=None):
    """{"id", "place", "at", "lines": [...]}; an empty list when there is none that can be read."""
    saved = read_journal(path_in(state), RESTORING_FORMAT) or {}
    lines = saved.get('lines')
    return {
        **saved,
        'lines': [dict(line) for line in lines if isinstance(line, dict)] if isinstance(lines, list) else [],
    }


def write(saved, state=None):
    path = path_in(state)
    ensure_directory(path.parent, 0o700)
    atomic_json(path, {**saved, 'format': RESTORING_FORMAT})


def begin(job_id, place, lines, state=None):
    """The lines of the drive just replaced (`place`), written by the job `job_id`. Written again
    by the same job, after a restart, it keeps how far each line is. A line of an earlier lost
    drive that is not back yet stays, unless this drive had its kind too."""
    before = read(state)
    if before.get('id') == job_id:
        return
    kinds = {line['kind'] for line in lines}
    kept = [
        line for line in before['lines'] if line.get('state') in (*NOT_BACK, FILES_PLACED) and line['kind'] not in kinds
    ]
    write({'id': job_id, 'place': place, 'at': time.time(), 'lines': [*kept, *lines]}, state)


def line_of(kind, state=None):
    return next((line for line in read(state)['lines'] if line.get('kind') == kind), None)


def mark(kind, new_state, state=None, **more):
    """The line of `kind` is `new_state` now. What an earlier try said goes, unless given again."""
    saved = read(state)
    for line in saved['lines']:
        if line.get('kind') == kind:
            line.update({'message': None, 'advice': None, **more, 'state': new_state, 'at': time.time()})
    write(saved, state)


def drop(kind, state=None):
    """Nobody waits for the files of `kind` any more. A list that cannot be read goes whole."""
    saved = read(state)
    left = [line for line in saved['lines'] if line.get('kind') != kind]
    if left:
        write({**saved, 'lines': left}, state)
    elif os.path.lexists(path_in(state)):
        path_in(state).unlink()


def next_kinds(state=None):
    """The kinds whose restore can go on by itself: a copy is chosen, and it neither failed nor
    ended. (One that was copying was cut off, and starts again.)"""
    return [
        line['kind']
        for line in read(state)['lines']
        if line.get('state') == FILES_PLACED or (line.get('state') in NOT_BACK[:2] and line.get('copy'))
    ]


def new_line(kind, copy=None):
    return {'kind': kind, 'state': FILES_WAITING, 'copy': copy}
