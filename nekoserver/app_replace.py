"""Setup puts the old server's apps in the place of apps that already have data on this server
(bring_back.py). Two servers need it: one whose Family Nest answered only after setup had started
the apps empty, and one whose person chose empty apps and thought better of it.

One question, whose main answer is no. Nothing is deleted: what an app has here is set aside,
beside its folder, once its old settings are checked and ready. An app that can't be brought back
keeps what it has. Immich and Nextcloud are set aside as a whole, with their Compose files, and
their own steps install them again as on a new apps drive."""

from dataclasses import dataclass, replace
import os
from pathlib import Path
import stat
import subprocess
import time

import account_store
import app_restore
import backup_origin
import bring_back
import guided_setup
import immich_copies
import nextcloud_anew
import nextcloud_restore
import questions
import snapshot_restore
from bring_back_journal import (
    ASIDE,
    DONE,
    IMMICH,
    LOGINS,
    LOSSES,
    MADE,
    NEXTCLOUD,
    PHOTOS,
    PLACING,
    SETTLED,
    UNFINISHED,
    VPN,
    WAITING,
    WITHOUT,
)
from bring_back_journal import REPLACE_ASKED as ASKED
from neko_common import app_named, cloud_files, immich_wanted, media_services, nextcloud_enabled
from translatable import filled, listed, technical

REPLACING = 'replacing'  # the parts that take the place of data here
STAMP = 'aside'  # when: it ends the names of the folders the data is set aside in
FILES_TOO = 'nextcloud_files_aside'  # Nextcloud's files folder is set aside as well
NEW_ID = 'nextcloud_new_id'  # the instance id of the Nextcloud that was set aside
QBITTORRENT = 'qbittorrent'
STOP_GRACE, STOP_SECONDS, LIST_SECONDS = 60, 600, 60

SET_ASIDE = '{app}: what it had on this server is set aside in {folder} .'
PUT_BACK = '{app}: it was not brought back, and it has what it had before again. {why}'
NOT_REMOVED = 'the old container of {app} could not be removed, so its data was not touched'
STILL_RUNS = '{app} did not stop, so its data was not touched'


@dataclass(frozen=True)
class Older:
    """What an earlier apps drive's backups hold for apps that have data on this one."""

    apps: tuple = ()
    night: object = None
    immich: immich_copies.Copy | None = None
    nextcloud: float | None = None
    nextcloud_copy: dict | None = None
    password_list: object = None

    @property
    def parts(self):
        """Every app it would replace."""
        whole = ((IMMICH, self.immich), (NEXTCLOUD, self.nextcloud))
        return [*self.apps, *(part for part, there in whole if there)]

    @property
    def made(self):
        if self.night:
            return self.night.made
        return self.immich.made.timestamp() if self.immich else self.nextcloud


# ---- What could be replaced ---------------------------------------------------------------


def found(config, journal):
    """Older, for the apps this journal has not brought back already and is not about to."""
    said_yes = journal.answer is True
    if backup_origin.apps_now(config) is None and not said_yes:
        return Older()  # no backup job has marked this drive yet, and nobody said it is a rebuilt server
    done = bring_back.apps_back(config) | set(journal.unfinished())
    night = bring_back.older_night(config, said_yes)
    held = bring_back.apps_in(night) if night else set()
    apps = tuple(
        app
        for app in media_services(config)
        if app in held and app not in done and not account_store.fresh(config, app)
    )
    made, copy = older_nextcloud(config) if NEXTCLOUD not in done else (None, None)
    older = Older(
        apps=apps,
        night=night if apps else None,
        immich=older_immich(config) if IMMICH not in done else None,
        nextcloud=made,
        nextcloud_copy=copy,
    )
    return replace(older, password_list=bring_back.older_list(config)) if older.parts else older


def older_immich(config):
    """The newest copy of an earlier Immich's database, where an Immich with a database is here."""
    from modules import photos

    if not immich_wanted(config) or not photos.has_files(photos.database_folder(config)):
        return None
    older = bring_back.is_older(config, 'immich')
    return immich_copies.newest(config, photos.version_supported, older)


def older_nextcloud(config):
    """(when the newest backup of an earlier Nextcloud was made, the database copy to load into a
    new one when its files are not here), where a Nextcloud is set up here."""
    if not nextcloud_enabled(config) or nextcloud_restore.untouched(Path(config['data_mount'])):
        return None, None
    older = bring_back.is_older(config, NEXTCLOUD)
    if nextcloud_restore.own_ids(cloud_files(config)) - {current_id(config)}:
        made = nextcloud_restore.newest_made(config, older)
        if made:
            return made, None
    copy = nextcloud_anew.newest_copy(config, older)
    return copy and copy['made'], copy


def current_id(config):
    """The instance id of the Nextcloud here, from its own settings."""
    try:
        text = (Path(config['data_mount']) / nextcloud_restore.CONFIG_PHP).read_bytes()
    except OSError:
        return None
    named = nextcloud_restore.INSTANCE_ID.search(text)
    return named[1].decode() if named else None


# ---- The question -------------------------------------------------------------------------


def offer(ctx, journal):
    """The question, once, when an earlier server's backup holds apps that have data here."""
    if journal.fact(ASKED) or not guided_setup.interactive(ctx):
        return
    older = found(ctx.config, journal)
    if not older.parts:
        return
    answer = questions.yes_no(
        'bring_back_replace',
        date=bring_back.shown(older.made),
        apps=listed([app_named(part) for part in older.parts]),
    )
    if answer is None:
        return  # left for the next run
    if not answer:
        journal.note(**{ASKED: True})
        return
    accepted = [part for part in journal.fact(LOSSES) or () if part not in older.parts]
    states = {part: WAITING for part in ((LOGINS, VPN) if older.password_list else ())}
    states.update(dict.fromkeys(older.apps, WAITING))
    if older.immich:
        states.update({PHOTOS: WAITING, IMMICH: ASIDE})
    if older.nextcloud:
        states[NEXTCLOUD] = ASIDE
    journal.extend(
        states,
        **{
            'answer': True,
            DONE: False,
            SETTLED: False,
            MADE: older.made,
            ASKED: True,
            REPLACING: older.parts,
            LOSSES: accepted,  # what was accepted of an earlier backup says nothing of this one
            STAMP: time.strftime('%Y-%m-%d-%H%M%S'),
            FILES_TOO: older.nextcloud_copy is not None,
            NEW_ID: current_id(ctx.config),
        },
        # Only what this question is about: a part that waits from an earlier answer keeps its source.
        **{name: source for name, source in bring_back.sources(older).items() if source is not None},
    )


# ---- Setting aside, and putting back ------------------------------------------------------


def replaces(journal, part):
    return part in (journal.fact(REPLACING) or ())


def aside_of(folder, journal):
    return folder.with_name(f'{folder.name}.before-{journal.fact(STAMP)}')


def stopped(app, run=subprocess.run):
    """The app's containers stopped, each given time to close its database. RuntimeError when one
    still runs."""
    listing = ['docker', 'ps', '-q', '--filter', f'label=com.docker.compose.project=neko-{app}']

    def running():
        return run(listing, capture_output=True, text=True, timeout=LIST_SECONDS, check=True).stdout.split()

    ids = running()
    if ids:
        stop = ['docker', 'stop', '--time', str(STOP_GRACE), *ids]
        run(stop, capture_output=True, text=True, timeout=STOP_SECONDS, check=False)
        if running():
            raise RuntimeError(filled(STILL_RUNS, app=app_named(app)))


def containers_removed(app, run=subprocess.run):
    """The stopped app's containers removed: a restart from the dashboard would start the old one,
    with the network it had. Setup makes them anew from the app's Compose file."""
    listing = ['docker', 'ps', '-aq', '--filter', f'label=com.docker.compose.project=neko-{app}']
    ids = run(listing, capture_output=True, text=True, timeout=LIST_SECONDS, check=True).stdout.split()
    if (
        ids
        and run(['docker', 'rm', *ids], capture_output=True, text=True, timeout=STOP_SECONDS, check=False).returncode
    ):
        raise RuntimeError(filled(NOT_REMOVED, app=app_named(app)))


def moved(folder, to):
    """Everything in `folder` moved into `to`, beside it and on the same drive: for an app installed
    on a drive of its own, `folder` is the one on that drive (app_restore.folders), not the apps
    drive's, where it is mounted. It stays, empty, as what is mounted. Run again after a power cut, it
    moves what is left; never over anything."""
    if not folder.is_dir():
        return
    was = folder.lstat()
    to.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(to, was.st_uid, was.st_gid, follow_symlinks=False)
    os.chmod(to, stat.S_IMODE(was.st_mode))
    for item in sorted(folder.iterdir()):
        if os.path.lexists(to / item.name):
            raise RuntimeError(filled(app_restore.ALREADY_THERE, path=technical(str(to / item.name))))
        os.rename(item, to / item.name)
    app_restore.synced(to)
    app_restore.synced(folder)


def set_aside(app, folder, journal, log):
    """A media app's data here set aside, once its old settings are checked and ready."""
    stopped(app)
    if app == QBITTORRENT:
        containers_removed(app)  # the old downloads may run only inside the VPN they ran in
    moved(folder, aside_of(folder, journal))
    log(filled(SET_ASIDE, app=app_named(app), folder=technical(str(aside_of(folder, journal)))))


def folders_of(config, journal, part):
    """The folders that make up Immich or Nextcloud on this server: its data, its Compose files,
    and Nextcloud's files when the old ones come from the USB backup drive."""
    data, _ = app_restore.folders(config, part)
    files = [cloud_files(config)] if part == NEXTCLOUD and journal.fact(FILES_TOO) else []
    return [data, Path(config['data_mount']) / 'compose' / part, *files]


def make_room(ctx, part, run=subprocess.run):
    """Immich or Nextcloud set aside at the start of its own step, which then installs it again
    and brings the old one back. Nothing when it is not to be replaced, or nobody is there."""
    journal = bring_back.Journal(ctx.config)
    if journal.state(part) != ASIDE or not guided_setup.interactive(ctx):
        return
    # The app here goes on working until the photos or files of the old one can come too.
    waiting = why_waiting(ctx.config, journal, part)
    if waiting:
        ctx.log(waiting)
        return
    stopped(part, run)
    for folder in folders_of(ctx.config, journal, part):
        moved(folder, aside_of(folder, journal))
        ctx.log(filled(SET_ASIDE, app=app_named(part), folder=technical(str(aside_of(folder, journal)))))
    journal.set(part, WAITING)


def why_waiting(config, journal, part):
    """Why the app is not set aside yet, in words; None when it can be."""
    import immich_restore

    if part == IMMICH:
        return immich_restore.wait_before_replacing(config, journal)
    if journal.fact(FILES_TOO) and nextcloud_anew.wait_for_files(config, journal):
        return nextcloud_anew.GOES_ON
    return None


def put_back(ctx, part, why, run=subprocess.run):
    """Immich or Nextcloud could not be brought back: what was set aside is in its place again, and
    what was made meanwhile is kept beside it. True when that was done; False for an app that had
    nothing here."""
    journal = bring_back.Journal(ctx.config)
    if not replaces(journal, part) or journal.state(part) not in (WAITING, PLACING, WITHOUT):
        return False
    stopped(part, run)
    for folder in folders_of(ctx.config, journal, part):
        kept = aside_of(folder, journal)
        if kept.is_dir():
            moved(folder, folder.with_name(f'{folder.name}.failed-{journal.fact(STAMP)}'))
            moved(kept, folder)
            kept.rmdir()
    for half in (part, *((PHOTOS,) if part == IMMICH else ())):
        journal.set(half, WITHOUT, why)
    ctx.log(filled(PUT_BACK, app=app_named(part), why=why))
    return True


def or_put_back(ctx, part, work):
    """`work()`: Immich's or Nextcloud's step from where the one here was set aside. It can fail
    long before the old data is loaded (a version that is refused or can't be downloaded): then the
    person can go on with the one that was here, which is put back and started."""
    try:
        return work()
    except app_restore.FAILURES as exc:
        journal = bring_back.Journal(ctx.config)
        still_aside = replaces(journal, part) and journal.state(part) in UNFINISHED
        if isinstance(exc, bring_back.StoppedHere) or not still_aside or not guided_setup.interactive(ctx):
            raise
        why = snapshot_restore.failure_reason(exc)
        bring_back.go_on_without(ctx, {part: why}, True)
        put_back(ctx, part, why)
    return work()


def set_aside_folders(config):
    """The folders that hold what apps had here before, for setup's last screen."""
    journal = bring_back.Journal(config)
    found_there = []
    for part in journal.fact(REPLACING) or ():
        folders = (
            folders_of(config, journal, part) if part in (IMMICH, NEXTCLOUD) else [app_restore.folders(config, part)[0]]
        )
        found_there += [aside_of(folder, journal) for folder in folders if aside_of(folder, journal).is_dir()]
    return found_there
