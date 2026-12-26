"""The first checkup and backup, run by the wizard once every setup step has finished.

Without it the first backup would wait for the first night (the photo copy to the USB
drive for the first Sunday), and nothing would have checked the finished server as a
whole. Each backup runs through its own scheduled service, exactly as it will at night;
only the backups whose schedules are switched on run. Then the read-only acceptance
inspection checks the apps, backups and drives, and saves its report for the dashboard.
"""

import json
import os
import subprocess
import time

from neko_common import without_stop
from translatable import counted, filled, technical

# (service, what it is, its job report in reports/jobs/), in the order they run. The
# health check comes first so a problem with an app is reported before its backup.
JOBS = (
    ('nekoserver-media-health', 'App health check', None),
    ('nekoserver-app-backup', 'App settings and databases (the apps pause for a few minutes)', 'applications'),
    ('nekoserver-host-backup', 'System and user settings', 'host'),
    ('nekoserver-music-backup', 'Music library', 'music'),
    ('nekoserver-immich-db-backup', 'Photos and the Immich database, to the media and backups drive', 'database'),
    ('nekoserver-photo-backup', 'Photos and files, to the USB backup drive', 'external'),
)


def scheduled(unit, run=subprocess.run):
    """This backup's schedule is switched on (a feature you skipped has none)."""
    result = run(['systemctl', 'is-enabled', unit + '.timer'], capture_output=True, text=True, timeout=30, check=False)
    return result.returncode == 0 and result.stdout.strip() == 'enabled'


def start(unit, run=subprocess.run):
    """Run the job now and wait for it: True when it finished without an error."""
    result = run(['systemctl', 'start', unit + '.service'], capture_output=True, text=True, check=False)
    return result.returncode == 0


def outcome(config, report):
    """How a backup that finished ended, from its own report: 'pass', 'partial' (it left
    something out, which still ends without an error) or 'fail', and why."""
    if report is None:
        return 'pass', ''
    try:
        data = os.path.realpath(config['data_mount'])
        path = os.path.realpath(os.path.join(data, 'reports', 'jobs', report + '.json'))
        # The SSD's path comes from the settings file: the report is read only once it is
        # proved to lie on the SSD with every link followed.
        if not path.startswith(data + os.sep):
            raise ValueError('a report outside the SSD')
        with open(path) as stream:
            row = json.loads(stream.read())
    except (OSError, ValueError, KeyError, TypeError):
        return 'fail', 'it left no report'
    status = row.get('status') if isinstance(row, dict) else None
    missing = row.get('missing') if isinstance(row, dict) else None
    why = (missing.get('source') or missing.get('reason') or '') if isinstance(missing, dict) else ''
    if status == 'pass':
        return 'pass', ''
    if status == 'partial':
        return 'partial', why or 'part of it was left out'
    return 'fail', str(row.get('reason', '')) if isinstance(row, dict) else ''


# How long the checkup waits for a container whose health check is still running (a
# backup it just ran paused and restarted the app; the gateway step waits the same way).
STARTING_WAIT = 120


def inspect(config, sleep=time.sleep, clock=time.monotonic):
    """The acceptance checks that run by themselves: (passed, the names of the others).
    A container the checkup's own backups restarted a moment ago is waited for while its
    health check runs, so it is not reported as a problem. (Checks still to set up fail
    with another detail and never hold the wait up; they are reported as usual.)"""
    import acceptance

    deadline = clock() + STARTING_WAIT
    while True:
        report = acceptance.inspect(config, 'full')
        checks = report.get('automatic', [])
        starting = [c for c in checks if c.get('status') != 'pass' and acceptance.still_starting(c)]
        if not starting or clock() >= deadline:
            break
        sleep(10)
    acceptance.save(config, report)
    # Anything not passed needs a look, a check still waiting for setup included.
    problems = [
        Problem(c.get('name', c.get('id', '?')), waits=c.get('status') == 'needs_setup')
        for c in checks
        if c.get('status') != 'pass'
    ]
    return sum(c.get('status') == 'pass' for c in checks), problems


STILL = ' (still to set up)'  # after the name of a check that waits for something to be set up


class Problem(str):
    """A check that did not pass, in words (its name, and STILL when it only waits for something
    to be set up), with its `name` and whether it `waits` kept apart."""

    def __new__(cls, name, waits=False):
        problem = super().__new__(cls, name + (STILL if waits else ''))
        problem.name, problem.waits = name, waits
        return problem


def waits(problem):
    """Whether a problem (a Problem) only waits for something to be set up."""
    return getattr(problem, 'waits', False) is True


def run_jobs(config, output, run):
    """Runs each scheduled backup once; returns the ones that did not fully pass."""
    failed = []
    for unit, label, report in JOBS:
        if not scheduled(unit, run):
            continue
        output(f'  {label} ...')
        status, why = outcome(config, report) if start(unit, run) else ('fail', '')
        if status == 'pass':
            output('    done')
            continue
        failed.append(unit)
        if status == 'partial':
            output(filled('    finished, but left something out: {why}', why=why))
        else:
            output(
                filled(
                    NOT_FINISHED_WHY if why else NOT_FINISHED,
                    why=without_stop(why or ''),
                    command=technical(f'journalctl -u {unit}.service -n 50'),
                )
            )
    return failed


NOT_FINISHED = "    didn't finish. Its log:  {command}"
NOT_FINISHED_WHY = "    didn't finish: {why}. Its log:  {command}"
CHECKS_PASSED = {'one': '  Checkup: {count} check passed.', 'other': '  Checkup: {count} checks passed.'}


def run(config, output=print, run=subprocess.run, checks=inspect):
    """Returns True when every backup ran and no check found something wrong. A check
    that waits for something still to be set up (the first real restart, a USB drive for
    the offline copy, a restore tried by the person) is listed apart and is not a fault:
    counted as one, every new server would end "Setup needs attention" though nothing is
    wrong."""
    output('\nFirst checkup and backup')
    output('Every step is set up, so the first backups run now instead of tonight, and NekoServer')
    output('checks your whole server once. This takes a few minutes to an hour, depending on')
    output('how much is on the drives. You can stop it with Ctrl+C. After that, the backups run at')
    output('their usual times.\n')
    failed = run_jobs(config, output, run)
    try:
        passed, problems = checks(config)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        output(
            filled(
                "  The checkup couldn't finish ({why}). Run it again later:  sudo python3 acceptance.py --save",
                why=str(exc),
            )
        )
        return False
    output(counted(passed, CHECKS_PASSED))
    waiting = [problem.name for problem in problems if waits(problem)]
    wrong = [problem for problem in problems if not waits(problem)]
    for name in wrong:
        output(filled('    Needs attention: {check}', check=name))
    if waiting:
        output('    Not checked yet: NekoServer checks these once they are set up or have happened:')
        for name in waiting:
            output(f'      {name}')
    if problems:
        output('  The checklist on the dashboard explains each one.')
    return not failed and not wrong
