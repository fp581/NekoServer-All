"""The server's address on the home network changed: NekoServer moves to the new one itself.

The home addresses of the apps (https://192.168.1.20:8443/), the dashboard's own and the
shared folders are bound to the address this server had when setup ran. A new router, or
one that hands out another address after a restart, leaves them answering nowhere; until
1.1.0 the dashboard then asked the person to run setup again in a terminal (seen on a real
server moved to another home: every home address was dead until someone did).

This job looks every few minutes (modules/gateway_lan.py installs its timer). When the
saved address is no longer this server's and the home network gives it another one, and
that other one is still there a minute later (an address on its way in or out is not
followed), it runs setup again without questions, as a drive change from the dashboard
does: setup finds the new address and moves the gateway, the certificates and the shared
folders to it. Nothing is done while the server has no home-network address at all (a
cable out, the router off): the saved one is kept, and the gateway comes back by itself.

    sudo python3 home_address.py run --config <settings> [--config <the file setup ran from>]
"""

import json
import os
import sys
import time
from pathlib import Path

# What the last look found, until the PC restarts: the address seen and what was done.
SEEN = Path('/run/nekoserver-home-address.json')
LOG_NAME = 'home-address-setup.log'
# After a setup run that did not work for an address, that address is tried again after this long.
TRY_AGAIN = 3600
SECOND_LOOK = 60  # seconds between the look that finds a new address and the one that follows it
FORMAT = 'neko-home-address-v1'


def read_seen(path=SEEN):
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict) or value.get('format') != FORMAT:
        return {}
    return {key: found for key, found in value.items() if key != 'format'}


def write_seen(found, path=SEEN):
    from neko_common import atomic_json

    atomic_json(Path(path), {'format': FORMAT, **found})


def due(config, seen, now, still_here, candidates, chosen):
    """(what to do, the new address or None): 'same' (the saved address is this server's),
    'none' (no home address chosen in the settings), 'offline' (no home-network address
    at all), 'wait' (a new one, seen for the first time, or tried not long ago) or 'move'."""
    opts = config.get('gateway') if isinstance(config.get('gateway'), dict) else {}
    if opts.get('lan_ip') in (None, '', 'auto') or opts.get('lan_cidr') in (None, '', 'auto'):
        return 'none', None
    if still_here(config):
        return 'same', None
    rows = candidates()
    if not rows:
        return 'offline', None
    new = chosen(rows)['ip']
    if seen.get('address') != new:
        return 'wait', new
    failed = seen.get('failed_at')
    if isinstance(failed, (int, float)) and now - failed < TRY_AGAIN:
        return 'wait', new
    return 'move', new


def setup_again(config, settings, log_file, out=print):
    """This release's setup, without questions and without a system update, as an upgrade
    and a drive change run it. RuntimeError with why when it did not work."""
    import upgrade
    from neko_common import VERSION, mount_path

    bundle = upgrade.kept_release(config, mount_path(config['data_mount']) / 'installer/releases' / ('v' + VERSION))
    out('Home address: setup is running (a few minutes); the apps keep running meanwhile')
    import storage_jobs

    # As a drive change from the dashboard runs it (storage_jobs.setup_again): with the
    # system's umask, not this job's private one (setup makes folders the apps use; made
    # 0700 they lock the apps out), and waiting for a backup at work instead of failing.
    wanted = storage_jobs.system_umask()
    before = None if wanted is None else os.umask(wanted)
    os.environ[storage_jobs.LOCK_WAIT] = str(storage_jobs.SETUP_LOCK_WAIT)
    try:
        problem = upgrade.setup_problem(upgrade.run_setup, bundle, settings, upgrade.owner(config), log_file)
    finally:
        os.environ.pop(storage_jobs.LOCK_WAIT, None)
        if before is not None:
            os.umask(before)
    if problem:
        raise RuntimeError(problem.replace('its setup', 'setup', 1))


GATEWAY = 'nekoserver-gateway-lan.service'


def gateway_started(run=None):
    """The home gateway started again when it is switched on and failed: after a start with
    the router off for long it gives up (six tries), and nothing started it again when the
    network came back with the same address. Called once, and only after this job itself
    saw the server without a home-network address since the PC started: a gateway that
    fails for another reason (its port taken, a NAS held back) is left to what stopped
    it, not started every five minutes. True when it was started here."""
    import subprocess

    run = run or subprocess.run

    def systemctl(*argv):
        """What systemctl prints when asked this of the gateway ('' when it could not be asked)."""
        try:
            return run(
                ['systemctl', *argv, GATEWAY], capture_output=True, text=True, timeout=30, check=False
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ''

    # Only one that failed: a gateway stopped on purpose (a NAS away, a drive under repair,
    # setup's own stop) is "inactive", and is never started from here.
    if systemctl('is-enabled') != 'enabled' or systemctl('is-active') != 'failed':
        return False
    systemctl('reset-failed')
    try:
        run(['systemctl', 'start', '--no-block', GATEWAY], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def nothing_to_move(to_do, seen, seen_path, out, gateway):
    """A look that found no move: the server is offline ('offline'), at its address
    ('same') or has none to compare ('none'). Returns the exit code (0)."""
    if to_do == 'offline':
        if not seen.get('offline'):
            write_seen({'offline': True}, seen_path)
            out('Home address: this server has no home-network address now; waiting for the network')
        return 0
    if seen:
        write_seen({}, seen_path)
    if to_do == 'same' and seen.get('offline') and (gateway or gateway_started)():
        out('Home address: the home gateway had given up waiting for the network; started again')
    return 0


def follow_the_move(config, settings_file, new, seen_path, out, now, setup):
    """Setup run again so the apps follow the server to `new`. Returns the exit code."""
    log = Path(config['data_mount']) / 'installer' / 'state' / LOG_NAME
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        # The settings kept with the release: what a change on the dashboard writes first.
        (setup or setup_again)(config, settings_file, log, out=out)
    except RuntimeError as problem:
        write_seen({'address': new, 'at': now(), 'failed_at': now()}, seen_path)
        out(f'Home address: setup did not finish ({problem}); tried again in an hour. Its log: {log}')
        return 1
    write_seen({}, seen_path)
    out(f'Home address: the apps\' home addresses and the shared folders are at {new} now')
    return 0


def run(settings_files, out=print, now=time.time, seen_path=SEEN, setup=None, lock=None, sleep=None, gateway=None):
    """One look. Returns the exit code (0 unless setup was run and did not work)."""
    import network_access
    from neko_common import read_settings

    config = read_settings(settings_files[0])

    def look(seen):
        return due(config, seen, now(), network_access.still_here, network_access.candidates, network_access.chosen)

    seen = read_seen(seen_path)
    to_do, new = look(seen)
    if to_do in ('offline', 'same', 'none'):
        return nothing_to_move(to_do, seen, seen_path, out, gateway)
    old = config['gateway']['lan_ip']
    if to_do == 'wait':
        if seen.get('address') == new:
            return 0  # tried not long ago for this address: an hour between tries
        write_seen({'address': new, 'at': now()}, seen_path)
        out(f'Home address: {old} is no longer this server\'s; it has {new} now. Looked at again in a minute')
        # The second look, a minute later, in this same run: the home addresses are back
        # some minutes sooner than with the next run of the timer.
        (sleep or time.sleep)(SECOND_LOOK)
        to_do, new = look(read_seen(seen_path))
        if to_do != 'move':
            if to_do in ('same', 'none', 'offline'):
                write_seen({}, seen_path)
            return 0
    out(f'Home address: this server moved from {old} to {new}; running setup again so the apps follow')
    import migrate

    def work():
        return follow_the_move(config, settings_files[0], new, seen_path, out, now, setup)

    code = (lock or migrate.with_operation)(out, work)
    if code == 2:
        out('Home address: an upgrade or a drive move is at work; looked at again afterwards')
        return 0
    return code


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run',))
    parser.add_argument('--config', action='append', required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print('Run it with sudo: it changes the server\'s own settings.')
        return 2
    return run(args.config)


if __name__ == '__main__':
    sys.exit(main())
