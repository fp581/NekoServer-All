"""Install nightly, versioned SSD music backups on the verified HDD."""

import subprocess

import native_runtime
from translatable import filled
from neko_common import (
    verify_storage,
    host_timezone,
    check_units,
    job_times,
    nightly_timer,
    write_units,
    SYSTEMD_UNITS,
)

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Back up your music every night to the media and backups drive, when you switch that on'


def definitions(config, binary, guard):
    time = job_times(config)['music']  # half an hour before the daily time setup asked for (backup_times)
    return {
        'nekoserver-music-backup.service': (
            '[Unit]\nDescription=NekoServer versioned music backup\n'
            f'RequiresMountsFor={config["data_mount"]} {config["media_mount"]}{music_drive(config)}\n'
            '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=6h\n'
            f'ExecStart={binary} music-backup --config {guard}\n'
        ),
        'nekoserver-music-backup.timer': nightly_timer(
            'NekoServer nightly music backup', time, host_timezone(config), persistent=False
        ),
    }


def music_drive(config):
    """' <its mount folder>' for music kept on a drive of its own, so the copy waits for it."""
    from neko_common import DRIVE_KEYS, files_root, location

    try:
        return '' if location(config, 'music') in DRIVE_KEYS else ' ' + str(files_root(config, 'music'))
    except RuntimeError:
        return ''


# What the step says when the nightly music backup does not run, and what it would do.
MUSIC_BACKUP_OFF = (
    'Music backup: off. Your music is not backed up. To switch the nightly music backup on, set "backup_enabled": '
    'true under "music" in my-config.json, then run  sudo bash install.sh  again.'
)
NO_MUSIC = 'Music backup: not set up, because Music is not part of this server.'
PLANNED = 'Music backup: every night at {time}, to the media drive. It keeps older versions and never deletes one.'


def run(ctx):
    enabled = ctx.config.get('music', {}).get('backup_enabled', True)
    if type(enabled) is not bool:
        raise RuntimeError(
            '"backup_enabled" under "music" in my-config.json must be true or false. Setup stops until it is fixed.'
        )
    from neko_common import media_group, music_backed_up

    if not music_backed_up(ctx.config):
        if ctx.apply:
            from modules._schedules import retire

            retire(
                [SYSTEMD_UNITS / ('nekoserver-music-backup.' + suffix) for suffix in ('timer', 'service')],
                subprocess.run,
            )
        ctx.log(MUSIC_BACKUP_OFF if media_group(ctx.config, 'music') else NO_MUSIC)
        return
    definitions(ctx.config, '/placeholder/runtime', '/placeholder/config')
    if not ctx.apply:
        ctx.log(filled(PLANNED, time=ctx.config.get('music', {}).get('backup_time', '03:45')))
        return
    verify_storage(ctx.config)
    binary = native_runtime.deploy_on_ssd(ctx.config)
    units = definitions(ctx.config, binary, '/etc/nekoserver-backups/storage.json')
    check_units(units, 'music backup')
    native_runtime.backup_guard(ctx.config)
    write_units(units)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    subprocess.run(
        ['systemctl', 'enable', '--now', 'nekoserver-music-backup.timer'], check=True, capture_output=True, timeout=30
    )
