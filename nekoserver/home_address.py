"""Setup run again after the server's address on the home network changed.

The runtime's home-address job (runtime/src/home_address.rs, every five minutes) looks
whether the saved address is still this server's. When the home network has given it
another one that is still there a minute later, it starts this, which runs setup again
without questions, as a drive change from the dashboard does: setup finds the new address
and moves the gateway, the certificates and the shared folders to it. Setup is Python,
so this part is too.

    sudo python3 home_address.py move --to <new address> --config <the settings kept with the release>

Exit codes: 0 setup finished, 1 it did not (the job tries again later), 2 an upgrade
or a drive move is at work (the job's next look tries again).
"""

import os
import sys
from pathlib import Path

# The setup steps that use the home address (modules/): the apps' home addresses and the
# shared folders.
ADDRESS_STEPS = ('gateway_lan', 'samba')
# The link systemd keeps while the home gateway is switched on (home_address.rs GATEWAY_ON).
GATEWAY_ON = Path('/etc/systemd/system/multi-user.target.wants/nekoserver-gateway-lan.service')
NOT_FOLLOWED = 'the home addresses or the shared folders are not set up yet'
LOG_NAME = 'home-address-setup.log'
BUSY = 2  # an upgrade or a drive move holds the operation lock (migrate.with_operation)


def setup_again(config, settings, log_file, out=print):
    """This release's setup, without questions and without a system update, as an upgrade
    and a drive change run it (migrate.setup_again), with the system's umask as a drive
    change from the dashboard has it (storage_jobs.system_umask_held). RuntimeError with
    why when it did not work."""
    import migrate
    import storage_jobs

    with storage_jobs.system_umask_held():
        said = 'Home address: setup is running (a few minutes); the apps keep running meanwhile'
        migrate.setup_again(config, settings, log_file, out, said)


def not_followed(config, new):
    """The home addresses or the shared folders are not at `new`: a step that uses the
    address did not work in setup's last run, or the home gateway still serves another
    address. Setup itself counts a step that had failed before as no news
    (migrate.setup_again), so it says so here."""
    import upgrade

    states = upgrade.step_states(config)
    return any(states.get(step) == 'failed' for step in ADDRESS_STEPS) or served() not in (None, new)


def served():
    """The address the home gateway is set up to listen on, as the job reads it
    (home_address.rs served_by): None while it is switched off or was never set up."""
    import gateway_tools
    import status_checks

    if not GATEWAY_ON.is_symlink():
        return None
    model = status_checks.read_json(gateway_tools.LAN_CONFIG)
    listen = model.get('apps', {}).get('http', {}).get('servers', {}).get('portal', {}).get('listen') or [None]
    return listen[0].rpartition(':')[0] if isinstance(listen[0], str) else None


def follow_the_move(config, settings_file, new, out=print, setup=None):
    """Setup run again so the apps follow the server to `new`. Returns the exit code."""
    if config['gateway'].get('lan_ip') == new and not not_followed(config, new):
        out(f'Home address: a later setup run finished for {new}; nothing is left to do')
        return 0
    log = Path(config['data_mount']) / 'installer' / 'state' / LOG_NAME
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        # The settings kept with the release: what a change on the dashboard writes first.
        (setup or setup_again)(config, settings_file, log, out=out)
        if not_followed(config, new):
            raise RuntimeError(NOT_FOLLOWED)
    except RuntimeError as problem:
        out(f'Home address: setup did not finish ({problem}); tried again later. Its log: {log}')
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
