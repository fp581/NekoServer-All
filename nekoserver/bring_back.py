"""Setup brings a rebuilt server's apps back from its backups.

The case: the apps drive is new (it broke, or the whole server was built again from a Family
Nest or the USB backup drive), and the backups of the old one are there: the nightly backup of
the apps' settings, the encrypted list of app passwords and Immich's database copy. Without
this, every app would start empty beside its own backup (#199).

`found` looks for them. It reads only: whether a backup is from before the apps drive was
replaced (backup_origin.py), and which apps have nothing on this drive yet
(account_store.fresh). An app that has data already is never among them."""

import contextlib
from dataclasses import dataclass, replace
from pathlib import Path
import re

import account_store
import backup_origin
import backup_secrets
import immich_copies
import nextcloud_restore
import questions
from bring_back_journal import LOGINS, VPN
from neko_common import app_named, immich_wanted, media_services, nextcloud_enabled
from translatable import filled, listed

NIGHTS = 'backups/media-applications'  # the nightly app backups, on the media drive (app_snapshot.rs)
NIGHT = re.compile(r'snapshot-(\d+)-\d+', re.ASCII)
APP_FOLDERS = 'payload/appdata'  # in a nightly backup: one folder for each app it holds
LIST = re.compile(r'(\d+)-\d+', re.ASCII)
USB_LISTS = 'passwords'  # the weekly copy's folder for the newest password lists (backup.rs USB_PASSWORDS)
MICROSECONDS = 1e6  # the times in the backups' folder names
APPS_KIND, LISTS_KIND = 'apps', 'passwords'  # as backup_origin names them
UNREADABLE_USB = (
    "Setup couldn't read the USB backup drive. Check that it is connected and that no backup is running on it, then "
    'try again.'
)
PART_NAMES = {LOGINS: 'Your app logins', VPN: 'The download VPN'}
NOT_BACK = '{part}: not brought back, because {why}.'
STOPPED_HERE = (
    'Setup stops here, so nothing starts empty: {parts}. The backup is not changed. Fix the problem named above, then '
    'try again.'
)


@dataclass(frozen=True)
class Run:
    """One backup: its folder (inside the USB backup drive when `on_usb`) and when it was made."""

    path: Path
    made: float
    on_usb: bool = False


@dataclass(frozen=True)
class Found:
    """What the backups hold for the apps that have nothing on this apps drive yet."""

    apps: tuple = ()  # the media apps whose settings the night holds
    night: Run | None = None
    not_in_night: tuple = ()  # chosen, with nothing here, and not in that night
    not_chosen: tuple = ()  # in that night, but not among the apps chosen now
    password_list: Run | None = None
    immich: immich_copies.Copy | None = None
    nextcloud: bool = False

    @property
    def anything(self):
        return bool(self.apps or self.immich or self.nextcloud)

    @property
    def made(self):
        """When the newest thing it brings back was saved: the night first, as most apps are in it."""
        if self.night:
            return self.night.made
        return self.immich.made.timestamp() if self.immich else None


def runs_in(folder, named, needs):
    """The finished backups in `folder` whose names match `named` and that hold the file `needs`,
    newest first."""
    with contextlib.suppress(OSError):
        dated = [(named.fullmatch(path.name), path) for path in Path(folder).iterdir()]
        found = [
            Run(path, int(match[1]) / MICROSECONDS)
            for match, path in dated
            if match
            and path.is_dir()
            and not path.is_symlink()
            and (path / backup_origin.MANIFEST).is_file()
            and (path / needs).is_file()
        ]
        return sorted(found, key=lambda run: run.made, reverse=True)
    return []


def from_the_old_drive(config, kind, runs):
    """Those of `runs` made before the apps drive was replaced: all of them while no backup job
    has written this drive's own id yet, as on a drive setup has just begun with."""
    if backup_origin.apps_now(config) is None:
        return runs
    made = {run.path: run.made for run in runs}
    before = backup_origin.from_before(config, kind, [(path, '') for path in made], made.get)
    return [run for run in runs if run.path in before]


def apps_in(night):
    """The apps a nightly backup on the media drive holds settings of."""
    try:
        return {path.name for path in (night.path / APP_FOLDERS).iterdir() if path.is_dir()}
    except OSError:
        return set()


def password_lists_in(*folders):
    """The encrypted lists of app passwords in `folders`, newest first."""
    runs = [run for folder in folders for run in runs_in(folder, LIST, backup_secrets.ARCHIVE_NAME)]
    return sorted(runs, key=lambda run: run.made, reverse=True)


def on_usb(config, look):
    """What `look` finds on the USB backup drive the settings name, given its folder; None
    when it isn't connected. The drive is only read."""
    from modules.capacity import look_on_usb

    photos = config.get('photos') or {}
    return look_on_usb(photos.get('external_backup_uuid', ''), photos.get('external_backup_fstype', 'ext4'), look)


def newest_on_usb(config):
    """(the newest night, the newest password list) from before the drive change on the USB
    backup drive, their folders as inside it; None for each it does not have."""

    def look(root):
        nights = runs_in(root / backup_secrets.USB_APP_SETTINGS, NIGHT, backup_secrets.APP_ARCHIVE)
        found = (
            from_the_old_drive(config, APPS_KIND, nights),
            from_the_old_drive(config, LISTS_KIND, password_lists_in(root / USB_LISTS)),
        )
        return [replace(runs[0], path=runs[0].path.relative_to(root), on_usb=True) if runs else None for runs in found]

    return on_usb(config, look) or (None, None)


def read_from(config, run, use):
    """What `use` makes of the backup's folder. A backup on the USB backup drive is read while
    that drive is opened for it, read-only."""
    if not run.on_usb:
        return use(run.path)
    done = []

    def look(root):
        done.append(use(root / run.path))
        return True

    if not on_usb(config, look):
        raise RuntimeError(UNREADABLE_USB)
    return done[0]


def immich_copy(config):
    """The newest copy of Immich's database that can go into an Immich with none yet; None
    without one, or where Immich has a database already."""
    from modules import photos

    if not immich_wanted(config) or photos.has_files(photos.database_folder(config)):
        return None
    return immich_copies.newest(config, photos.version_supported)


def nextcloud_waits(config):
    """This server's Nextcloud files are here, its settings are not, and there is a backup of it."""
    return (
        nextcloud_enabled(config)
        and bool(nextcloud_restore.ids_to_restore(config))
        and nextcloud_restore.has_backups(config)
    )


def night_for(config, fresh, usb_night):
    """The newest night from before the drive change that holds one of the `fresh` apps: the
    media drive's, else the USB backup drive's (which apps that one holds shows only once it
    is opened)."""
    nights = runs_in(Path(config['media_mount']) / NIGHTS, NIGHT, backup_origin.MANIFEST)
    for night in from_the_old_drive(config, APPS_KIND, nights):
        if apps_in(night) & set(fresh):
            return night
    return usb_night()


def found(config):
    """What setup can bring back on this server (Found). Nothing is changed."""
    chosen = media_services(config)
    fresh = [app for app in chosen if account_store.fresh(config, app)]
    usb = []

    def usb_runs():
        """newest_on_usb, looked for once and only when something is missing on the media drive."""
        if not usb:
            usb.append(newest_on_usb(config))
        return usb[0]

    night = night_for(config, fresh, lambda: usb_runs()[0]) if fresh else None
    held = set(fresh) if night is None or night.on_usb else apps_in(night)
    media = Path(config['media_mount'])
    lists = password_lists_in(*(media / folder for folder in account_store.PASSWORD_LIST_FOLDERS))
    result = Found(
        apps=tuple(app for app in fresh if app in held) if night else (),
        night=night,
        not_in_night=tuple(app for app in fresh if app not in held) if night else (),
        not_chosen=tuple(sorted(app for app in held - set(chosen) if app in account_store.APPS)) if night else (),
        immich=immich_copy(config),
        nextcloud=nextcloud_waits(config),
    )
    if not result.anything:
        return result
    old = from_the_old_drive(config, LISTS_KIND, lists)
    return replace(result, password_list=old[0] if old else usb_runs()[1])


def go_on_without(ctx, failed):
    """What could not be brought back ({part: why}), said, and the one question before an app
    starts empty: go on without it, or stop here and try again. RuntimeError when setup stops."""
    names = [part_name(part) for part in failed]
    for name, why in zip(names, failed.values()):
        ctx.log(filled(NOT_BACK, part=name, why=why.rstrip('.')))
    if not questions.yes_no('bring_back_without', parts=listed(names)):
        raise RuntimeError(filled(STOPPED_HERE, parts=listed(names)))


def part_name(part):
    """What a part of the journal is called to the person: the app's name, or what it is."""
    return PART_NAMES.get(part) or app_named(part)


def shown(seconds):
    """A backup's day and time, as the questions name it (local time)."""
    return nextcloud_restore.shown(seconds)
