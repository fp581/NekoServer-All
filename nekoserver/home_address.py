"""Setup run again after the server's address on the home network changed.

The runtime's home-address job (runtime/src/home_address.rs, every five minutes) looks
whether the saved address is still this server's. When the home network has given it
another one that is still there a minute later, it starts this, which runs setup again
without questions, as a drive change from the dashboard does: setup finds the new address
and moves the gateway, the certificates and the shared folders to it. Setup is Python,
so this part is too.

    sudo python3 home_address.py move --to <new address> --config <the settings kept with the release>

Exit codes: 0 setup finished, 1 it did not (the job tries again in an hour), 2 an upgrade
or a drive move is at work (the job's next look tries again).
"""

import os
import sys
from pathlib import Path

LOG_NAME = 'home-address-setup.log'
BUSY = 2  # an upgrade or a drive move holds the operation lock (migrate.with_operation)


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


def follow_the_move(config, settings_file, new, out=print, setup=None):
    """Setup run again so the apps follow the server to `new`. Returns the exit code."""
    log = Path(config['data_mount']) / 'installer' / 'state' / LOG_NAME
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        # The settings kept with the release: what a change on the dashboard writes first.
        (setup or setup_again)(config, settings_file, log, out=out)
    except RuntimeError as problem:
        out(f'Home address: setup did not finish ({problem}); tried again in an hour. Its log: {log}')
        return 1
    out(f'Home address: the apps\' home addresses and the shared folders are at {new} now')
    return 0


def move(settings_file, new, out=print, setup=None, lock=None):
    """Setup run again for `new`, holding the operation lock. Returns the exit code."""
    import migrate
    from neko_common import read_settings

    config = read_settings(settings_file)
    code = (lock or migrate.with_operation)(out, lambda: follow_the_move(config, settings_file, new, out, setup))
    if code == BUSY:
        out('Home address: an upgrade or a drive move is at work; looked at again afterwards')
    return code


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('move',))
    parser.add_argument('--to', required=True)
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print('Run it with sudo: it changes the server\'s own settings.')
        return 1
    return move(args.config, args.to)


if __name__ == '__main__':
    sys.exit(main())
