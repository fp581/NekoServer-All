"""Read-only acceptance for managed no-sleep, log bounds and HDD boot policy."""

from pathlib import Path

import status_checks as health
from translatable import filled, technical
from modules import server_os
from neko_common import safe_path


def check(config):
    rows = []

    def row(key, name, good, said, other):
        rows.append(
            {'id': key, 'name': name, 'status': 'pass' if good else 'needs_setup', 'detail': said if good else other}
        )

    for name in server_os.TARGETS:
        code, value = health.run(['systemctl', 'show', name, '--property=LoadState'])
        row(
            'os:' + name,
            filled('No sleep: {unit}', unit=technical(name)),
            code == 0 and value.strip() == 'LoadState=masked',
            'This kind of sleep is switched off.',
            'This kind of sleep is not switched off, so the server could go to sleep. Run setup again: it switches it off.',
        )
    for name, expected in server_os.files(config).items():
        good = False
        try:
            good = safe_path(name).read_text() == expected
        except (OSError, RuntimeError):
            pass
        row(
            'os:' + Path(name).parent.name,
            filled('Server settings: {name}', name=technical(Path(name).parent.name)),
            good,
            'These settings are as setup wrote them.',
            'These settings are missing or differ from your choices. Run setup again: it writes them.',
        )
    if server_os.settings(config)[0] in ('keep_spinning', 'idle'):
        code, output = health.run(
            [
                'systemctl',
                'show',
                'nekoserver-hdd-policy.service',
                '--property=LoadState,ActiveState,UnitFileState,ExecMainStatus',
            ]
        )
        fields = {key: value for key, equals, value in (line.partition('=') for line in output.splitlines()) if equals}
        good = (
            code == 0
            and fields.get('LoadState') == 'loaded'
            and fields.get('ActiveState') == 'active'
            and fields.get('UnitFileState') == 'enabled'
            and fields.get('ExecMainStatus') == '0'
        )
        row(
            'os:hdd_policy',
            "The media drive's power setting",
            good,
            "The media drive's power setting was applied at the last start. Whether the drive follows it, only you can hear.",
            "The media drive's power setting was not applied at the last start, or is not set for every start. Run setup again: "
            'it sets it.',
        )
    return rows
