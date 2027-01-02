"""The media apps' settings put back from one nightly backup, before the apps first start on a
new apps drive (bring_back.py).

One app at a time: its files are restored and checked in a staging folder on the drive the app
is installed on, given to the account the apps run as here, and only then moved into the app's
own empty folder. An app that has data already is left as it is, unless the person chose to put the
old one in its place (app_replace.py): then what it has is set aside first. Each step is in the journal
first (bring_back_journal.py), so a run cut off anywhere is finished by the next one."""

import contextlib
import os
from pathlib import Path
import shutil
import stat
import subprocess

import account_store
import snapshot_restore
from bring_back_journal import ASIDE, BACK, HAS_DATA, NOT_HELD, PLACING, WAITING
from neko_common import app_named, ensure_directory, safe_path
from still_working import Progress, said_while
from translatable import filled, technical

STAGING = '.nekoserver-bringing-back'  # on the drive an app is installed on
APP_FOLDER = 'appdata/{app}'  # an app's settings, in a nightly backup and on the apps drive
FAILURES = (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError)

APP_BACK = '{app}: its settings and lists are back.'
STARTED = '{app}: bringing back its settings and lists.'
STILL = '{app}: still bringing back its settings and lists, {percent}% done.'
ALREADY_THERE = '{path} is there already, so the restored copy was not put over it'


def folders(config, app):
    """(the app's own settings folder, the staging folder on the same drive)."""
    elsewhere = account_store.kept_elsewhere(config, app)
    if elsewhere:  # <drive>/nekoserver/appdata/<app>, which is mounted at the apps drive's place
        return elsewhere, safe_path(elsewhere.parents[1] / STAGING / app)
    data = Path(config['data_mount'])
    return safe_path(data / APP_FOLDER.format(app=app)), safe_path(data / STAGING / app)


def synced(folder):
    """What was moved into or out of `folder` survives a power cut from here on."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def handed_over(folder, uid, gid):
    """The app's files given to the account the apps run as on this server: the old server may
    have had another number for it. What belonged to anyone else (root, say) stays theirs."""
    owner = folder.lstat()
    if owner.st_uid == 0 or (owner.st_uid, owner.st_gid) == (uid, gid):
        return
    inside = [Path(parent) / name for parent, dirs, files in os.walk(folder) for name in dirs + files]
    for path in [*inside, folder]:
        now = path.lstat()
        to = uid if now.st_uid == owner.st_uid else now.st_uid, gid if now.st_gid == owner.st_gid else now.st_gid
        os.chown(path, *to, follow_symlinks=False)


def staged(night, app, stage, account, log):
    """The app's settings from the backup `night`, checked, in the new folder `stage`; returns
    their folder there, or None when the backup holds none. It says how far it is on the way."""
    held = APP_FOLDER.format(app=app)
    source = Path(night) / 'payload' / held
    if not source.is_dir() or not any(source.iterdir()):
        return None
    ensure_directory(stage.parent, 0o700)
    if stage.exists():
        shutil.rmtree(stage)  # an earlier try that was cut off: only its own half-made copy
    progress = Progress()
    with said_while(log, lambda: filled(STILL, app=app_named(app), percent=progress.percent)):
        snapshot_restore.restore(
            snapshot_restore.APPS, night, stage, preserve_owners=True, within=held, progress=progress
        )
    handed_over(stage / held, *account)
    return stage / held


def contents_moved(source, target):
    """Everything in `source` moved into the folder `target` on the same drive. Nothing that is there
    already is written over. Run again after a power cut, it moves what is left."""
    for item in sorted(source.iterdir()):
        if os.path.lexists(target / item.name):
            raise RuntimeError(filled(ALREADY_THERE, path=technical(str(target / item.name))))
        os.rename(item, target / item.name)


def placed(source, target):
    """Everything in the staged folder `source` moved into the app's own folder `target`, which
    may be a drive's mount and so can't itself be replaced."""
    ensure_directory(target, 0o750)
    contents_moved(source, target)
    was = source.lstat()
    os.chown(target, was.st_uid, was.st_gid, follow_symlinks=False)
    os.chmod(target, stat.S_IMODE(was.st_mode))
    synced(target)
    synced(source)


def bring(config, journal, app, night, log):
    """One app brought back, from where an earlier run left it."""
    import app_replace

    replacing = app_replace.replaces(journal, app)
    target, stage = folders(config, app)
    if journal.state(app) == WAITING:
        if not replacing and not account_store.fresh(config, app):
            journal.set(app, HAS_DATA)
            return
        log(filled(STARTED, app=app_named(app)))
        settings = config.get('media', {})
        account = int(settings.get('uid', 1000)), int(settings.get('gid', 1000))
        if staged(night, app, stage, account, log) is None:
            journal.set(app, NOT_HELD)
            return
        journal.set(app, ASIDE if replacing else PLACING)
    if journal.state(app) == ASIDE:
        app_replace.set_aside(app, target, journal, log)
        journal.set(app, PLACING)
    placed(stage / APP_FOLDER.format(app=app), target)
    journal.set(app, BACK)  # first: with its staging folder gone, a run cut off here couldn't go on
    tidied(stage)
    log(filled(APP_BACK, app=app_named(app)))


def used_the_vpn(night):
    """qBittorrent ran inside the download VPN on the night of this backup."""
    from modules.media import BEHIND_VPN

    try:
        return BEHIND_VPN in (Path(night) / 'payload/compose/qbittorrent/compose.yaml').read_text(encoding='utf-8')
    except (OSError, ValueError):
        return False


def tidied(stage):
    """The app's staging folder removed, and the one they share once it is empty."""
    shutil.rmtree(stage, ignore_errors=True)
    with contextlib.suppress(OSError):
        stage.parent.rmdir()


def restore_apps(config, journal, apps, night, log):
    """The settings of `apps` brought back from the backup `night`, each on its own: one that
    fails holds no other up. Returns {app: why} of those that failed; they stay unfinished in
    the journal, with nothing of theirs in the app's folder unless it was complete."""
    failed = {}
    for app in apps:
        if app not in journal.unfinished():
            tidied(folders(config, app)[1])  # what a run cut off right at its end left there
            continue
        try:
            bring(config, journal, app, night, log)
        except FAILURES as exc:
            failed[app] = snapshot_restore.failure_reason(exc)
    return failed
