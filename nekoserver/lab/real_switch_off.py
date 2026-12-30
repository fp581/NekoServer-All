#!/usr/bin/env python3
"""Prepare to switch off, for real, on a server setup has just set up
(.github/workflows/real-apps.yml, job real-switch-off), asked as a browser asks.

  sudo python3 lab/real_switch_off.py    in the NekoServer folder setup was run from

A runner cannot be switched off, so the switch itself is not pressed here: the VM cases of
TESTING.md ("Prepare to switch off") are for that. What is checked, with the pause shortened
to a few minutes:
- without the PIN nothing starts, and Switch off is refused before it is safe;
- a task at work is waited for and named, and never stopped;
- once it is ready, Docker is stopped, every app closed by itself, and an app restart, a
  backup and an upgrade are refused;
- nobody switches off: every app, timer and shared folder runs again, and every app takes its
  login;
- Start everything again does the same at once;
- the program killed in every phase: systemd starts it again, and everything runs in the end;
- the next start of the server, played with a note of an earlier start: the apps run again,
  the message says so, and nothing is left to do.

Each check prints PASS or FAIL with what it saw; exit 1 when one failed."""

import fcntl
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path.cwd())]

import neko_common  # noqa: E402
from real_restore_page import DASHBOARD, Page, choose_pin, unlocked  # noqa: E402
from real_setup import SETTINGS, SIGN_IN_PAUSE, check, finished, wait_until  # noqa: E402

FACTS = neko_common.SHARED['switch_off']
UNIT, RESUME = FACTS['unit'], FACTS['resume']
NOTE, LAST = Path(FACTS['note']), Path(FACTS['last'])
DROP_IN = Path('/run/systemd/system') / (UNIT + '.d/lab.conf')
PAUSE = 180  # seconds, in place of 2 hours
TO_READY = 20 * 60
TO_RUNNING = 20 * 60
USB_LOCK = '/run/nekoserver-photo-backup.lock'
KILLED_IN = ('waiting', 'closing', 'ready', 'starting')


def systemctl(*arguments):
    return subprocess.run(['systemctl', *arguments], capture_output=True, text=True, check=False)


def docker(*arguments):
    done = subprocess.run(['docker', *arguments], capture_output=True, text=True, check=False)
    return done.stdout.split() if done.returncode == 0 else []


def running():
    """The containers of NekoServer that run, by name."""
    return set(docker('ps', '--filter', 'label=com.docker.compose.project', '--format', '{{.Names}}'))


def timers():
    listed = systemctl(
        'list-units', '--plain', '--no-legend', '--state=active', 'nekoserver-*.timer', 'nekoserver-*.path'
    )
    return {line.split()[0] for line in listed.stdout.splitlines() if line.split()}


class Stopped(Exception):
    """What comes next needs the step that failed."""


def need(condition, text, saw=None):
    check(condition, text, saw)
    if not condition:
        raise Stopped(text)


def controls():
    """What every device reads without the PIN (GET /api/control)."""
    with urllib.request.urlopen(f'{DASHBOARD}/api/control', timeout=60) as reply:
        return json.load(reply)


def logins_work():
    """Every app answers and takes its saved login (no password is said)."""
    import account_setup
    import account_store

    config = json.loads(SETTINGS.read_text())
    time.sleep(SIGN_IN_PAUSE)
    apps = account_store.selected(config, ('media', 'photos', 'nextcloud'))
    waiting = account_setup.provision(config, apps, output=lambda line: print('  ', line))
    check(apps and not waiting, f'every app takes its saved login ({", ".join(apps)})', waiting)


def shorter_pause():
    """The preparing unit with a pause of minutes, for this run of the machine only."""
    unit = Path('/etc/systemd/system') / UNIT
    command = next(line for line in unit.read_text().splitlines() if line.startswith('ExecStart='))
    DROP_IN.parent.mkdir(parents=True, exist_ok=True)
    DROP_IN.write_text(f'[Service]\nExecStart=\n{command} --pause {PAUSE}\n')
    systemctl('daemon-reload')


class Server:
    """The page's requests, and what the server had running before."""

    def __init__(self, page):
        self.page = page
        self.apps, self.timers = running(), timers()

    def now(self):
        shown = controls()['switch_off']
        return shown['now'] or {}, shown['last'] or {}

    def phase(self):
        return self.now()[0].get('phase')

    def ask(self, name, **more):
        return self.page.ask(name, id=self.now()[0].get('id'), **more)

    def prepare(self):
        answer = self.page.ask('switch-off-prepare')
        need(answer.get('ok'), 'the preparation starts', answer)

    def gets_ready(self, text):
        need(self.reaches('ready'), text, self.now())

    def reaches(self, *phases, seconds=TO_READY):
        return wait_until(lambda: self.phase() in phases, seconds, pause=1)

    def all_runs(self, what):
        """Every app and timer that ran before runs again, and nothing is left to do."""
        done = wait_until(lambda: not NOTE.exists() and self.apps <= running(), TO_RUNNING)
        check(done, f'{what}: every app runs again', sorted(self.apps - running()))
        missing = wait_until(lambda: self.timers <= timers(), 60)
        check(missing, f'{what}: every timer is back', sorted(self.timers - timers()))
        check(self.phase() is None, f'{what}: the dashboard is not covered any more', self.phase())


def before_it_starts(server):
    early = server.page.ask('switch-off-now', id='')
    check(early.get('error') == 'E47', 'Switch off is refused before anything is prepared', early)


def a_task_is_waited_for(server):
    """The weekly USB copy's own lock held, as by the copy at work."""
    with open(USB_LOCK, 'a') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        server.prepare()
        check(server.reaches('waiting', seconds=60), 'it waits')
        named = wait_until(lambda: (server.now()[0].get('waits') or {}).get('said'), 60)
        check(named, 'the page names what it waits for', server.now()[0])
        early = server.ask('switch-off-now')
        check(early.get('error') == 'E47', 'Switch off is refused while a task is at work', early)
        time.sleep(15)
        check(server.phase() == 'waiting', 'it goes on waiting', server.phase())
        check(len(running()) >= len(server.apps) - 1, 'only qBittorrent may be closed yet', sorted(running()))
    server.gets_ready('once the task is done it gets ready')


def closed_and_held(server):
    now = server.now()[0]
    check(not now.get('forced'), 'every app closed by itself', now.get('forced'))
    check(systemctl('is-active', 'docker.service').stdout.strip() != 'active', 'Docker is stopped')
    check(not timers() & (server.timers - set(FACTS['keeps_going'])), 'no timer can start a task', sorted(timers()))
    for name, more in (('app-restart', {'app': 'navidrome'}), ('update-check', {}), ('storage-look', {})):
        refused = server.page.ask(name, **more)
        said = refused.get('message', '')
        check(refused.get('error') == 'E47' and 'switched off' in said, f'{name} is refused meanwhile', refused)
    end = now['ends']
    longer = server.ask('switch-off-longer', ends=end)
    check(longer.get('ok'), 'more time is given', longer)
    moved = wait_until(lambda: server.now()[0].get('ends', end) == end + PAUSE, 30)
    check(moved, 'the end moved once', server.now()[0])
    again = server.ask('switch-off-longer', ends=end)
    check(again.get('error') == 'E47', 'an old page does not move it again', again)


def nobody_switches_off(server):
    server.all_runs('nobody switched off')
    check(server.now()[1].get('why') == 'time_up', 'and the page says why', server.now()[1])
    logins_work()


def called_off(server):
    server.prepare()
    server.gets_ready('ready once more')
    answer = server.ask('switch-off-cancel')
    check(answer.get('ok'), 'Start everything again is taken', answer)
    server.all_runs('called off')


def killed_in(server, phase):
    """SIGKILL in this phase; systemd starts the program again. With no task at work the
    waiting is over in a moment, so there one is played until the program was killed."""
    with open(USB_LOCK, 'a') as held:
        if phase == 'waiting':
            fcntl.flock(held, fcntl.LOCK_EX)
        server.prepare()
        if phase == 'starting':
            server.gets_ready('ready before it is called off')
            server.ask('switch-off-cancel')
        reached = wait_until(lambda: server.phase() == phase, TO_READY, pause=0.1)
        check(reached, f'the phase "{phase}" is reached')
        systemctl('kill', '--signal=KILL', UNIT)
    server.all_runs(f'killed while {phase}')


def the_next_start(server):
    """The service of the next start, over a note an earlier start of the server left."""
    server.prepare()
    server.gets_ready('ready before the next start')
    systemctl('stop', UNIT)
    note = json.loads(NOTE.read_text())
    note['boot'] = 'an earlier start'
    neko_common.atomic_json(NOTE, note)
    # As at a start: Docker leaves an app stopped that was stopped by a command.
    started = systemctl('start', 'docker.service')
    check(started.returncode == 0, 'Docker starts', started.stderr)
    check(not server.apps <= running(), 'Docker alone does not start the apps again')
    done = systemctl('start', RESUME)
    check(done.returncode == 0, 'the service of the next start runs', done.stderr)
    systemctl('start', 'multi-user.target', 'timers.target')
    server.all_runs('after the next start')
    last = json.loads(LAST.read_text())
    check(last['planned'] and last['state'] == 'running', 'and the message says so', last)
    check(all(drive['there'] for drive in last['drives']), 'every drive is found', last['drives'])


def main():
    page = Page()
    if not unlocked(page, choose_pin(), 'switch-off-prepare'):
        return finished()
    shorter_pause()
    server = Server(page)
    print(f'{len(server.apps)} containers and {len(server.timers)} timers run')
    try:
        before_it_starts(server)
        a_task_is_waited_for(server)
        closed_and_held(server)
        nobody_switches_off(server)
        called_off(server)
        for phase in KILLED_IN:
            killed_in(server, phase)
        the_next_start(server)
    except Stopped as why:
        print(f'Nothing more is tried after: {why}')
    finally:
        DROP_IN.unlink(missing_ok=True)
        systemctl('daemon-reload')
    return finished()


if __name__ == '__main__':
    sys.exit(main())
