"""Install a scheduled, read-only audit after media deployment."""

import os
from pathlib import Path
import shutil
import subprocess

import native_runtime
from neko_common import (
    VERSION,
    atomic_json,
    apps_to_connect,
    refresh_settings,
    safe_path,
    check_units,
    write_units,
    SYSTEMD_UNITS,
)
from neko_common import mounted_here

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Install scheduled media connection checks (Rust runtime)'


def command_line(binary, config, report):
    """The runtime command the timer runs (tests check it against the real program)."""
    return f'{binary} media-health --config {config} --output {report}'


def refresh(config, log, target=None):
    """After every setup run: the installed monitor checks the apps set up now (an app
    added or taken out of media.services, say). Nothing happens when it is not installed."""
    return refresh_settings(
        target or Path(config['data_mount']) / 'scripts' / 'config.json', config, log, 'Media monitor'
    )


def retire_monitor(context):
    """The monitor switched off (or nothing for it to check): its schedule is taken away
    when applied."""
    if context.apply:
        if os.geteuid() != 0:
            raise RuntimeError('Root required')
        from modules._schedules import retire

        retire(
            [SYSTEMD_UNITS / ('nekoserver-media-health.' + suffix) for suffix in ('timer', 'service')],
            subprocess.run,
        )
    context.log('nekoserver-media-health: disabled; any old managed schedule is retired when applied')


def run(context):
    enabled = context.config.get('monitoring', {}).get('enabled', True)
    if type(enabled) is not bool:
        raise RuntimeError('Schedule enable switch must be boolean')
    # The hourly check is of Jellyfin and the download apps working together.
    if not enabled or not apps_to_connect(context.config):
        retire_monitor(context)
        return
    if not context.apply:
        context.log('Media monitor available; use --apply to install its systemd timer')
        return
    if os.geteuid() != 0:
        raise RuntimeError('Requires sudo')
    data = safe_path(context.config['data_mount'])
    if not data.is_dir() or not mounted_here(data):
        raise RuntimeError('Dedicated SSD mount required')
    if not shutil.which('systemctl'):
        raise RuntimeError('systemd required')
    interval = context.config.get('monitoring', {}).get('interval_minutes', 60)
    if type(interval) is not int or not 15 <= interval <= 1440:
        raise RuntimeError('Monitor interval must be an integer from 15 to 1440 minutes')
    project = Path(__file__).resolve().parents[1]
    # Validate native integrity before writing any live monitoring files.
    native_runtime.payload(project, context.config)
    config = safe_path(data / 'scripts' / 'config.json')
    report = data / 'reports' / 'media' / 'latest.json'
    runtime = data / 'installer' / 'runtime' / ('v' + VERSION)
    binary = native_runtime.deploy(project, context.config, runtime)
    command = command_line(binary, config, report)
    service = (
        '[Unit]\nDescription=NekoServer read-only media health audit\n'
        f'RequiresMountsFor={data} {context.config["media_mount"]}\n'
        'After=docker.service\n[Service]\nType=oneshot\n'
        # Exit 3 means remaining setup; a runtime failure (1) stays a failed unit.
        'SuccessExitStatus=3\n'
        f'TimeoutStartSec=300\nExecStart={command}\n'
    )
    timer = (
        '[Unit]\nDescription=NekoServer scheduled media audit\n[Timer]\n'
        f'OnBootSec=5min\nOnUnitInactiveSec={interval}min\n'
        'Persistent=true\nUnit=nekoserver-media-health.service\n'
        '[Install]\nWantedBy=timers.target\n'
    )
    definitions = {
        'nekoserver-media-health.service': service,
        'nekoserver-media-health.timer': timer,
    }
    check_units(definitions, 'media monitor')
    atomic_json(config, context.config)
    write_units(definitions)
    for command in (
        ['systemctl', 'daemon-reload'],
        ['systemctl', 'enable', '--now', 'nekoserver-media-health.timer'],
    ):
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
    context.log('Installed scheduled media audit; results at ' + str(report))
