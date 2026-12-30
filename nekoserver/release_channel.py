"""The release channel of a rebuilt server: "Join the beta" is saved on the apps drive, so a
new apps drive would put the server back on the stable channel. Each nightly app backup
notes the channel (the runtime's app_snapshot.rs; the weekly USB copy too), and the backups
come back from the media drive, a Family Nest or the USB drive."""

from pathlib import Path
import time

import backup_origin
from neko_common import atomic_json, ensure_directory
from release_folder import CHOSEN_CHANNEL

FORMAT = 'neko-release-channel-v1'  # as the runtime's updates.rs choose_channel writes it
BETA = 'beta'
NIGHTLY = 'backups/media-applications'  # on the media drive (app_snapshot.rs)
ON_USB = 'app-settings'  # on the USB drive (usb_app_settings.rs)
MANIFEST_LIMIT = 128_000_000  # it lists every file of the backup

BETA_AGAIN = (
    'This server gets beta releases of NekoServer, as your old one did. To change that, choose "Leave the beta" on the '
    'dashboard\'s Updates page.'
)


def newest_noted(nights):
    """The channel the newest of these backups notes; None without one."""
    if not nights:
        return None
    newest = max(nights, key=backup_origin.night_made)
    return backup_origin.read(newest / backup_origin.MANIFEST, MANIFEST_LIMIT).get('release_channel')


def noted_on_usb(config):
    """newest_noted of the USB backup drive the settings name, which is only read."""
    from modules.capacity import look_on_usb

    photos = config.get('photos') or {}
    return look_on_usb(
        photos.get('external_backup_uuid', ''),
        photos.get('external_backup_fstype', 'ext4'),
        lambda root: newest_noted(backup_origin.nights(root / ON_USB)),
    )


def earlier_channel(config):
    """The channel of the server this one replaces, from its newest backup: on the media drive,
    else, while this apps drive has no backup of its own yet, on the USB backup drive."""
    folder = Path(config['media_mount']) / NIGHTLY
    if backup_origin.apps_now(config):
        return newest_noted(backup_origin.earlier_nights(config, folder))
    return newest_noted(backup_origin.nights(folder)) or noted_on_usb(config)


def carry_over(config, log):
    """Joins the beta again on a server whose apps drive is new, when the old one had joined
    it. A channel chosen on this server always stays."""
    chosen = Path(config['data_mount']) / CHOSEN_CHANNEL
    if chosen.exists() or earlier_channel(config) != BETA:
        return
    ensure_directory(chosen.parent, 0o700)
    atomic_json(chosen, {'format': FORMAT, 'channel': BETA, 'chosen_at': time.time()})
    log(BETA_AGAIN)
