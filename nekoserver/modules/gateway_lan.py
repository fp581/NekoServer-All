"""Independent home-network HTTPS access to selected applications."""

from translatable import filled, technical
import subprocess
from pathlib import Path

import gateway_tools
import known_fixes
from neko_common import SYSTEMD_UNITS, VERSION, check_units, safe_path, write_units

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Give the apps secure addresses on your home network'


# The job that follows this server to a new address on the home network: the runtime's
# home-address look (runtime/src/home_address.rs), which has home_address.py run setup
# again when the address really changed.
MOVE = 'nekoserver-home-address'
MOVE_UNITS = (MOVE + '.service', MOVE + '.timer')
# The runtime the home gateway's own start check runs (gateway_tools.apply_lan deploys it).
GATEWAY_CODE = Path('/usr/local/lib/nekoserver-gateway')


def move_units(data):
    """{name: text} of the job and its timer. It reads the settings kept with the release,
    and home_address.py beside them runs setup again from them."""
    import native_runtime

    bundle = Path(data) / 'installer/releases' / ('v' + VERSION)
    runtime = GATEWAY_CODE / ('v' + VERSION) / native_runtime.NAME
    said = '[Unit]\nDescription=NekoServer follows this server to a new address on the home network\n'
    return {
        MOVE_UNITS[0]: said
        + f'RequiresMountsFor={data}\nAfter=network-online.target docker.service\n'
        # Setup run again takes minutes, longer when an app's new version is downloaded.
        + '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=6h\n'
        + f'ExecStart={runtime} home-address --config {bundle}/config.json\n',
        # Two minutes after the start, then every five: a router that is still starting has
        # given no address yet (nothing is done then), and a new address is followed only
        # once it is still there a minute later.
        MOVE_UNITS[1]: said
        + f'[Timer]\nOnBootSec=2min\nOnUnitInactiveSec=5min\nUnit={MOVE_UNITS[0]}\n'
        + '[Install]\nWantedBy=timers.target\n',
    }


def follow_moves(ctx, run=subprocess.run):
    """The job switched on: a home-network address that changes is followed without
    anyone running setup."""
    data = safe_path(ctx.config['data_mount'])
    units = move_units(data)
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


def forget_addresses(ctx, run=subprocess.run):
    """The last app with a home address was switched off: the home gateway is stopped and its
    service and report are taken away, so no address leads to an app that is gone. Its
    settings and its certificates stay, so the devices that trust them still do when an
    app is switched on again. Nothing happens where there is no gateway of NekoServer's."""
    from neko_common import MANAGED_UNIT

    unit = SYSTEMD_UNITS / gateway_tools.GATEWAY_LAN_UNIT
    if unit.is_file() and unit.read_text().startswith(MANAGED_UNIT):
        run(['systemctl', 'disable', '--now', unit.name], check=True, capture_output=True, text=True, timeout=120)
        unit.unlink()
        run(['systemctl', 'daemon-reload'], check=True, capture_output=True, text=True, timeout=60)
        ctx.log('The home addresses are off, because no app is left that has one.')
    safe_path(Path(ctx.config['data_mount']) / gateway_tools.LAN_REPORT).unlink(missing_ok=True)


def run(ctx):
    if gateway_tools.no_apps(ctx.config):
        ctx.log(gateway_tools.NO_APP_SAID)
        if ctx.apply:
            forget_moves()
            forget_addresses(ctx)
        return None
    gateway_tools.selected(ctx.config)
    if not ctx.apply:
        ctx.log('This run only looked: the home addresses were not changed.')
        return
    if not gateway_tools.configure(ctx, 'lan'):
        return {
            'status': 'needs_setup',
            'reason': gateway_tools.waiting_said(ctx.config),
        }
    gateway_tools.choose_lan_ports(ctx)
    result = gateway_tools.apply_lan(ctx.config)
    ctx.log(
        filled('The home addresses are on. The page that lists them: {address}', address=technical(result['portal']))
    )
    for note in result.pop('notes', []):
        ctx.log(note)
    follow_moves(ctx)
    # The home addresses use this exact IP; a router that hands out another one after a
    # restart moves them (NekoServer follows by itself within about ten minutes, but
    # every bookmark and phone app then has the old address; the Tailscale ones are not affected).
    ctx.log(
        filled(
            'Tip: in your router, reserve {address} for this server ("DHCP reservation" or "static lease") so the home '
            'addresses stay the same after a restart. If the address does change, NekoServer moves the home addresses '
            'to the new one by itself.',
            address=technical(ctx.config['gateway']['lan_ip']),
        )
    )
    if 'left_out' in result:
        raise known_fixes.failure_of(result['left_out'])
    return result
