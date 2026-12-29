#!/usr/bin/env python3
"""Who may see the dashboard beside the owner, changed from the dashboard's Settings
("Who can see this dashboard").

The control service (runtime owners.rs) checks the PIN, writes the change to a request file
and starts nekoserver-dashboard-owners.service; that runs this file:

  sudo python3 dashboard_owners.py --config <kept settings> [--also <my-config.json>] --request <file>

The request is {"id", "change": "add", "remove" or "only_me", "login"}. The new list is
checked as setup checks it, saved as "owners" under "dashboard" in both copies of the
settings, and given to the running dashboard. The answer, {"id", "state", "message"}, is
written beside the request.
"""

import argparse
import copy
import json
import os
import sys
from pathlib import Path

import migrate
from media_locations import ONLY_SSD, Refusal, Settings
from modules import dashboard
from neko_common import (
    OPERATION_BUSY,
    OPERATION_LOCK,
    SETUP_LOCK,
    SHARED,
    atomic_json,
    checked_settings,
    filled,
    fresh_readings,
    held_lock_reason,
    hold_operation,
    technical,
)

FACTS = SHARED['dashboard_owners']
LONGEST_REQUEST = 4096
SETUP_RUNNING = 'Setup is running on the server right now. The list is as it was. Try again when setup is done.'
TRY_LATER = '{busy}. The list is as it was. Try again when that is done.'
NOT_A_LOGIN = (
    '“{login}” is not a Tailscale login. It often looks like an e-mail address, for example sam@example.com. The list '
    'is as it was.'
)
FULL = 'The list is full: {most} people can be added. Remove someone first.'
NOT_READ = 'The request could not be read. Reload the page and try again.'
ADDED = '{login} can see the dashboard now.'
REMOVED = '{login} can no longer see the dashboard.'
ONLY_YOU = 'Only you can see the dashboard.'


def same(one, other):
    """Tailscale's logins do not tell capitals apart."""
    return one.casefold() == other.casefold()


def changed(owners, asked):
    """(the new list, what is then said) for a change of the list `owners`."""
    change, login = asked.get('change'), asked.get('login')
    if change == 'only_me':
        return [], ONLY_YOU
    if change not in ('add', 'remove') or not isinstance(login, str):
        raise Refusal(NOT_READ)
    others = [one for one in owners if not same(one, login)]
    if change == 'remove':
        return others, filled(REMOVED, login=technical(login))
    if not dashboard.TAILSCALE_LOGIN.fullmatch(login):
        raise Refusal(filled(NOT_A_LOGIN, login=technical(login)))
    if len(others) >= dashboard.MOST_OWNERS:
        raise Refusal(filled(FULL, most=dashboard.MOST_OWNERS))
    return [*others, login], filled(ADDED, login=technical(login))


def refuse_while_busy(held):
    """Nothing is saved while setup, or another task that saves the settings, is at work."""
    if held_lock_reason([(SETUP_LOCK, SETUP_RUNNING)]):
        raise Refusal(SETUP_RUNNING)
    busy = OPERATION_BUSY if held is None else migrate.unfinished_job()
    if busy:
        raise Refusal(filled(TRY_LATER, busy=busy))


def change(settings, asked, tell=dashboard.refresh):
    """The list changed, saved and given to the dashboard. Returns what to say. Settings the
    dashboard could not be told of are put back, so the page and the settings agree."""
    config = settings.config
    before = copy.deepcopy(config)
    owners, said = changed(dashboard.owner_logins(config), asked)
    config.setdefault('dashboard', {})['owners'] = owners
    settings.save()
    try:
        tell(config, print)
    except (OSError, RuntimeError, ValueError):
        config.clear()
        config.update(before)
        settings.save()
        raise
    return f'{said} {ONLY_SSD.format(path=settings.missed)}' if settings.missed else said


def read_request(path):
    """The control service's request: root's own small file, never a link."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        if os.fstat(stream.fileno()).st_uid != os.geteuid():
            raise Refusal(NOT_READ)
        try:
            asked = json.loads(stream.read(LONGEST_REQUEST))
        except ValueError:
            asked = None
    if not isinstance(asked, dict):
        raise Refusal(NOT_READ)
    return asked


def run(settings_path, request, also=None, tell=dashboard.refresh):
    """One change; its answer is written whatever happened. A refusal is an answer, not a
    failure of the service."""
    out = {'id': '', 'state': 'refused'}
    try:
        asked = read_request(request)
        out['id'] = str(asked.get('id', ''))
        held = hold_operation(OPERATION_LOCK)
        try:
            refuse_while_busy(held)
            out['message'] = change(Settings(settings_path, also), asked, tell)
        finally:
            if held:
                held.close()
        out['state'] = 'done'
    except (OSError, RuntimeError, ValueError) as exc:
        out['message'] = str(exc)
    atomic_json(Path(request).parent / FACTS['result'], out)
    print(out['message'])
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', type=lambda value: Path(checked_settings(value)), required=True)
    parser.add_argument('--also', help='the settings file setup was run from, saved too')
    parser.add_argument('--request', default=str(Path(FACTS['folder']) / FACTS['request']))
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('This needs administrator rights. Run the same command with sudo.')
    if run(args.config, args.request, args.also)['state'] == 'done':
        fresh_readings()  # the alert about this choice goes at once
    return 0


if __name__ == '__main__':
    sys.exit(main())
