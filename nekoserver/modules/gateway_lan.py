"""Independent home-network HTTPS access to selected applications."""

import subprocess
from pathlib import Path

import gateway_tools
from neko_common import SYSTEMD_UNITS, VERSION, check_units, safe_path, write_units

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Install LAN HTTPS gateway for selected apps; no Tailscale needed'


# The job that follows this server to a new address on the home network (home_address.py).
MOVE = 'nekoserver-home-address'
MOVE_UNITS = (MOVE + '.service', MOVE + '.timer')


def move_units(data, settings=None):
    """{name: text} of the job and its timer. `settings`: the file setup was run from, named as
    the dashboard's jobs name it (the job itself runs setup from the settings kept with the release)."""
    from modules.dashboard import CONFIG_FLAG, unit_word

    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    settings = settings if isinstance(settings, (str, Path)) else None
    plain = settings and not any(c in str(settings) for c in '"\\') and str(settings).isprintable()
    configs = f'--config {bundle}/config.json' + (
        CONFIG_FLAG + unit_word(settings) if plain and Path(settings) != bundle / 'config.json' else ''
    )
    said = '[Unit]\nDescription=NekoServer follows this server to a new address on the home network\n'
    return {
        MOVE_UNITS[0]: said
        + f'RequiresMountsFor={data}\nAfter=network-online.target docker.service\n'
        # Setup run again takes minutes, longer when an app's new version is downloaded.
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=6h\n'
        + f'ExecStart=/usr/bin/python3 -Es {bundle}/home_address.py run {configs}\n',
        # Two minutes after the start, then every five: a router that is still starting has
        # given no address yet (nothing is done then), and a new address is followed only
        # once it is still there a minute later (home_address.py).
        MOVE_UNITS[1]: said
        + f'[Timer]\nOnBootSec=2min\nOnUnitInactiveSec=5min\nUnit={MOVE_UNITS[0]}\n'
        + '[Install]\nWantedBy=timers.target\n',
    }


def follow_moves(ctx, run=subprocess.run):
    """The job switched on (1.1.0): a home-network address that changes is followed without
    anyone running setup."""
    data = safe_path(ctx.config['data_mount'])
    units = move_units(data, getattr(ctx, 'original_config_path', None))
    check_units(units, 'home address')
    write_units(units)
    for command in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', MOVE_UNITS[1]]):
        run(command, check=True, capture_output=True, text=True, timeout=60)


def forget_moves(run=subprocess.run):
    """No home addresses on this server (any more): the job is taken away. Its timer is
    switched off and its files go; its service is never stopped, as setup may be running
    inside it (the job runs setup again: stopping it would end that setup half way)."""
    from neko_common import MANAGED_UNIT

    there = [SYSTEMD_UNITS / name for name in MOVE_UNITS]
    there = [path for path in there if path.is_file() and path.read_text().startswith(MANAGED_UNIT)]
    if not there:
        return
    run(['systemctl', 'disable', '--now', MOVE_UNITS[1]], check=False, capture_output=True, text=True, timeout=60)
    for path in there:
        path.unlink()
    run(['systemctl', 'daemon-reload'], check=False, capture_output=True, text=True, timeout=60)


def run(ctx):
    if gateway_tools.no_apps(ctx.config):
        ctx.log('Home addresses: ' + gateway_tools.NO_APP_SAID)
        if ctx.apply:
            forget_moves()
        return None
    gateway_tools.selected(ctx.config)
    if not ctx.apply:
        ctx.log('LAN gateway: private HTTPS after LAN selection and secured app-account confirmation')
        return
    if not gateway_tools.configure(ctx, 'lan'):
        return {
            'status': 'needs_setup',
            'reason': gateway_tools.waiting_said(ctx.config),
        }
    gateway_tools.choose_lan_ports(ctx)
    result = gateway_tools.apply_lan(ctx.config)
    ctx.log('LAN gateway: ' + result['portal'])
    for note in result.pop('notes', []):
        ctx.log(note)
    follow_moves(ctx)
    # The home addresses use this exact IP; a router that hands out another one after a
    # restart moves them (NekoServer follows by itself within about ten minutes, but
    # every bookmark and phone app then has the old address; the Tailscale ones are not affected).
    ctx.log(
        'Tip: in your router, reserve '
        + ctx.config['gateway']['lan_ip']
        + ' for this server ("DHCP reservation" or "static lease") so the home addresses stay the same after a '
        'restart. If the address does change, NekoServer moves the home addresses to the new one by itself.'
    )
    return result
