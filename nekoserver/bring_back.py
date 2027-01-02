"""Setup brings a rebuilt server's apps back from its backups, in one run after one question.

The case: the apps drive is new (it broke, or the whole server was built again from a Family
Nest or the USB backup drive), and the backups of the old one are there: the nightly backup of
the apps' settings, the encrypted list of app passwords and Immich's database copy. Without
this, every app would start empty beside its own backup (#199).

`found` looks for them. It reads only: whether a backup is from before the apps drive was
replaced (backup_origin.py), and which apps have nothing on this drive yet
(account_store.fresh). An app that has data already is never among them: whether
old apps take the place of those is a question of its own (app_replace.py).

`run` is the step (modules/bring_back.py), after the Family Nest's restore and before the apps
first start: the question, the old server's logins and download VPN (old_logins.py), then the
apps' settings from one night (app_restore.py). Immich's photos and database, and
Nextcloud, come back in their own steps, which find the answer in the journal (photo_restore.py,
immich_restore.py, nextcloud_restore.py, nextcloud_anew.py).
The backups are only read, and nothing is restored in a run with nobody at the terminal."""

import contextlib
from dataclasses import dataclass, replace
import getpass
from pathlib import Path
import re

import account_store
import app_restore
import backup_origin
import backup_secrets
import download_vpn
import guided_setup
import immich_copies
import nextcloud_restore
import old_logins
import questions
import saved_files
import snapshot_restore
from bring_back_journal import (
    BACK,
    BEGAN,
    DONE,
    IMMICH,
    LIST_USED,
    LOGINS,
    LOSSES,
    MADE,
    NEXTCLOUD,
    NIGHT_USED,
    NOT_CHOSEN,
    NOT_HELD,
    PHOTOS,
    SETTLED,
    SWITCHED_OFF,
    TAKEN,
    UNFINISHED,
    VPN,
    VPN_NEEDED,
    WAITING,
    WITHOUT,
    Journal,
)
from neko_common import (
    app_named,
    ensure_directory,
    immich_wanted,
    media_services,
    nextcloud_enabled,
    photo_library,
    verify_storage,
)
from still_working import said_while
from translatable import counted, filled, listed, technical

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
OWN_STEP = (PHOTOS, IMMICH, NEXTCLOUD)  # brought back by their own steps, later in the run
NOT_APPS = (LOGINS, VPN, *OWN_STEP)
RETRY, WITH_LOSSES, WITHOUT_IT = '1', '2', '3'  # the answers to 'bring_back_with_losses'
PASSWORD_TRIES = 3
# The old server's backup password, once it opened something in this run: kept in memory only,
# for the other backups it opens. Never written anywhere.
GIVEN = {}

HELD_APPS = 'the settings and lists of {apps}'
HELD_USB = 'the settings and lists of your apps'
HELD_PHOTOS = 'your photos and videos'
HELD_IMMICH = "Immich's albums and people"
HELD_LOGINS = 'your app logins, and the download VPN if you used it'
WRONG_PASSWORD = "That password doesn't open the backup. It is the backup password you chose on your old server."
WITHOUT_LOGINS = (
    'Setup goes on without the old logins. It asks for the login each app had before, once the app is back.'
)
NO_LIST_OPENED = 'the backup password of your old server was not given'
NEW_NEXTCLOUD = 'its old files were not in their folder, so setup installed a new one'
OPENED_NIGHT = 'night'  # in the staging folder
NO_PASSWORD = 'the backup on the USB backup drive opens only with the backup password of your old server'
STARTS_EMPTY = (
    'The apps start empty, as you chose. The backup of your old server stays, and RECOVERY.md says how to use it later.'
)
WITH_YOU = (
    'The backups hold the apps of your old server, and setup brings them back only when you run it yourself. Run  sudo '
    'bash install.sh  in a terminal on the server.'
)
LEFT_OUT_UNATTENDED = {
    'one': 'A backup of your old server holds settings of {apps}. Nobody is at the terminal, so it starts empty.',
    'other': 'A backup of your old server holds settings of {apps}. Nobody is at the terminal, so they start empty.',
}
STILL_OPENING = 'Still opening the app settings on the USB backup drive.'
OPENING_NIGHT = 'Opening the app settings on the USB backup drive. This can take a few minutes.'
PART_NAMES = {LOGINS: 'Your app logins', VPN: 'The download VPN', PHOTOS: 'Your photos and videos'}
FAILING = '{part}: {why}.'
NOT_BACK = '{part}: not brought back, because {why}.'
STOPPED_HERE = (
    'Setup stops here, so nothing starts empty: {parts}. The backup is not changed. Fix the problem named above, then '
    'try again.'
)


RECORD_DAMAGED = (
    "Setup can't read its record of what it brings back from your old server, {file} . Until that is solved, the backups "
    'leave out Immich\'s photos and Nextcloud\'s files. If all your old apps, photos and files are back, delete that file '
    'and run setup again. If something is still missing, get it back first, as RECOVERY.md says.'
)


class StoppedHere(RuntimeError):
    """The person chose to stop setup rather than go on without something: nothing else is asked."""


class WithoutIt(RuntimeError):
    """The person chose to go on without the part: it is not asked again. Its text says why."""


@dataclass(frozen=True)
class Run:
    """One backup: its folder (inside the USB backup drive when `on_usb`) and when it was made."""

    path: Path
    made: float
    on_usb: bool = False
    origin: str | None = None  # the apps drive it says it was made from (backup_origin.py)


@dataclass(frozen=True)
class Found:
    """What the backups hold for the apps that have nothing on this apps drive yet."""

    apps: tuple = ()  # the media apps whose settings the night holds
    night: Run | None = None
    not_in_night: tuple = ()  # chosen, with nothing here, and not in that night
    not_chosen: tuple = ()  # in that night, but not among the apps chosen now
    password_list: Run | None = None
    immich: immich_copies.Copy | None = None
    photos: bool | None = None  # Immich's photos are not here: whether a backup of them is; None when they are
    immich_starts_empty: bool = False  # chosen, with nothing here, and no copy it can use
    nextcloud: float | None = None  # when Nextcloud's newest backup was made
    nextcloud_copy: dict | None = None  # its database, when its files are gone too (nextcloud_anew.py)
    all_new: bool = False  # none of the media apps chosen has anything on this drive yet

    @property
    def anything(self):
        return bool(self.apps or self.immich or self.nextcloud)

    @property
    def made(self):
        return newest_made(self)


def newest_made(held):
    """When the newest thing that `held` (Found, or app_replace.Older) brings back was saved: the
    night first, as most apps are in it."""
    if held.night:
        return held.night.made
    return held.immich.made.timestamp() if held.immich else held.nextcloud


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


def from_the_old_drive(config, kind, runs, now=None):
    """Those of `runs` made before the apps drive was replaced, also while no backup job has
    written this drive's own id yet (`now`: when not as backup_origin.drive_now has it)."""
    made = {run.path: run.made for run in runs}
    now = now or backup_origin.drive_now(config)
    before = backup_origin.from_before(config, kind, [(path, '') for path in made], made.get, now)
    return [run for run in runs if run.path in before]


def apps_in(night):
    """The apps a nightly backup on the media drive holds settings of."""
    try:
        return {path.name for path in (night.path / APP_FOLDERS).iterdir() if path.is_dir()}
    except OSError:
        return set()


def with_origin(run):
    return replace(run, origin=backup_origin.recorded_origin(run.path))


def media_nights(config):
    """The nightly app backups on the media drive, newest first."""
    return runs_in(Path(config['media_mount']) / NIGHTS, NIGHT, backup_origin.MANIFEST)


def usb_nights(root):
    """The sealed ones on the USB backup drive, whose folder is `root`."""
    return runs_in(root / backup_secrets.USB_APP_SETTINGS, NIGHT, backup_secrets.APP_ARCHIVE)


def media_password_lists(config):
    """The encrypted lists of app passwords on the media drive, newest first."""
    media = Path(config['media_mount'])
    return password_lists_in(*(media / folder for folder in account_store.PASSWORD_LIST_FOLDERS))


def password_lists_in(*folders):
    """The encrypted lists of app passwords in `folders`, newest first."""
    runs = [run for folder in folders for run in runs_in(folder, LIST, backup_secrets.ARCHIVE_NAME)]
    return sorted(runs, key=lambda run: run.made, reverse=True)


def on_usb(config, look):
    """What `look` finds on the USB backup drive the settings name, given its folder; None
    when it isn't connected. The drive is only read. An OSError of `look` itself (a drive that
    filled up, say) is raised as it is, never taken for a drive that isn't there."""
    from modules.capacity import look_on_chosen_usb

    failed = []

    def looked(root):
        try:
            return look(root)
        except OSError as exc:
            failed.append(exc)
            return None

    found = look_on_chosen_usb(config, looked)
    if failed:
        raise failed[0]
    return found


def newest_on_usb(config, now=None):
    """(the newest night, the newest password list) from before the drive change on the USB
    backup drive, their folders as inside it; None for each it does not have. `now`: as for
    from_the_old_drive."""

    def look(root):
        found = (
            from_the_old_drive(config, APPS_KIND, usb_nights(root), now),
            from_the_old_drive(config, LISTS_KIND, password_lists_in(root / USB_LISTS), now),
        )
        newest = [with_origin(runs[0]) if runs else None for runs in found]
        return [run and replace(run, path=run.path.relative_to(root), on_usb=True) for run in newest]

    with contextlib.suppress(OSError):
        return on_usb(config, look) or (None, None)
    return None, None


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


def needs_database(config):
    """Immich is chosen, and has no database on this drive yet."""
    from modules import photos

    return immich_wanted(config) and not photos.has_files(photos.database_folder(config))


def immich_copy(config):
    """The newest copy of Immich's database that this release can put back, or None."""
    from modules import photos

    return immich_copies.newest(config, photos.version_supported)


def photos_held(config):
    """Whether a backup of Immich's photos is connected, when the photos themselves are not on
    this server; None when they are."""
    import immich_restore
    import photo_restore

    if immich_restore.photos_there(photo_library(config)):
        return None
    if saved_files.holds_photos(photo_restore.media_copy(config)):
        return True
    with contextlib.suppress(OSError):
        return bool(on_usb(config, saved_files.holds_photos))
    return False


def nextcloud_backup(config):
    """(when Nextcloud's newest backup was made, the copy of its database to load into a new
    Nextcloud, where its files are gone too); (None, None) without a backup, or where Nextcloud's
    settings are on this drive already."""
    import nextcloud_anew

    if not nextcloud_enabled(config):
        return None, None
    if nextcloud_restore.ids_to_restore(config):
        return nextcloud_restore.newest_made(config), None
    copy = None
    if nextcloud_anew.wanted(config):
        with contextlib.suppress(OSError):
            copy = nextcloud_anew.newest_copy(config)
    return copy and copy['made'], copy


def night_for(config, fresh, usb_night, now=None):
    """The newest night from before the drive change that holds one of the `fresh` apps: the
    media drive's, else the USB backup drive's (which apps that one holds shows only once it
    is opened)."""
    for night in from_the_old_drive(config, APPS_KIND, media_nights(config), now):
        if apps_in(night) & set(fresh):
            return with_origin(night)
    return usb_night()


def nothing_here(config):
    """No app chosen has anything on this apps drive yet: a server built again, or one whose first
    apps were chosen just now."""
    apps = media_services(config)
    return (
        bool(apps)
        and all(account_store.fresh(config, app) for app in apps)
        and (not immich_wanted(config) or needs_database(config))
        and (not nextcloud_enabled(config) or nextcloud_restore.untouched(Path(config['data_mount'])))
    )


def perhaps_found(config, held):
    """`found` again, with the backups that name no drive and so can't be told from this server's
    own: None unless they hold a night that `held` lacks, on a server with nothing on it."""
    if held.night or backup_origin.apps_now(config) is not None or not nothing_here(config):
        return None
    wider = found(config, backup_origin.ANY_TIME)
    return wider if wider.night else None


def found(config, now=None):
    """What setup can bring back on this server (Found). Nothing is changed. `now`: as for
    from_the_old_drive."""
    chosen = media_services(config)
    fresh = [app for app in chosen if account_store.fresh(config, app)]
    usb = []

    def usb_runs():
        """newest_on_usb, looked for once and only when something is missing on the media drive."""
        if not usb:
            usb.append(newest_on_usb(config, now))
        return usb[0]

    night = night_for(config, fresh, lambda: usb_runs()[0], now) if fresh else None
    held = set(fresh) if night is None or night.on_usb else apps_in(night)
    immich_is_new = needs_database(config)
    copy = immich_copy(config) if immich_is_new else None
    nextcloud_made, nextcloud_copy = nextcloud_backup(config)
    result = Found(
        apps=tuple(app for app in fresh if app in held) if night else (),
        night=night,
        not_in_night=tuple(app for app in fresh if app not in held) if night else (),
        not_chosen=tuple(sorted(app for app in held - set(chosen) if app in account_store.APPS)) if night else (),
        immich=copy,
        photos=photos_held(config) if copy else None,
        immich_starts_empty=immich_is_new and copy is None,
        nextcloud=nextcloud_made,
        nextcloud_copy=nextcloud_copy,
        all_new=bool(chosen) and len(fresh) == len(chosen),
    )
    if not result.anything:
        return result
    old = from_the_old_drive(config, LISTS_KIND, media_password_lists(config), now)
    return replace(result, password_list=with_origin(old[0]) if old else usb_runs()[1])


def run(ctx):
    """The step: asked once, then every part brought back, from where an earlier run left it. Its
    result, or None when it is done."""
    if not ctx.apply:
        ctx.log('This run only looked: nothing was brought back from a backup.')
        return None
    import app_replace

    journal = Journal(ctx.config)
    if journal.damaged:
        why = filled(RECORD_DAMAGED, file=technical(str(journal.path)))
        if found(ctx.config).anything:
            raise RuntimeError(why)  # an app would start empty, or with half of its files
        ctx.log(why)
        return None
    if journal.answer is None:
        waiting = begin(ctx, journal)
        if waiting:
            return waiting
    if journal.answer and not journal.fact(DONE):
        if not guided_setup.interactive(ctx):
            return waits_for_you()
        bring_all(ctx, journal)
    # Then the apps that have data here, when an older backup holds them too.
    app_replace.offer(ctx, journal)
    if journal.answer and not journal.fact(DONE):
        bring_all(ctx, journal)
    return None


def waits_for_you():
    """The step's result when nobody is at the terminal to answer."""
    return {'status': 'needs_setup', 'reason': WITH_YOU}


def begin(ctx, journal):
    """What the backups hold, and the person's answer to bringing it back, saved with where each
    part comes from. The step's result when nobody can answer yet, else None."""
    held, variant = found(ctx.config), 'old'
    perhaps = perhaps_found(ctx.config, held) if guided_setup.interactive(ctx) else None
    if perhaps:
        held, variant = perhaps, 'perhaps'
    if not held.anything:
        return None
    if not guided_setup.interactive(ctx):
        # Every app new: a server being rebuilt, whose apps must not start before the question.
        if held.all_new:
            return waits_for_you()
        if held.apps:
            names = [app_named(app) for app in held.apps]
            ctx.log(counted(len(names), LEFT_OUT_UNATTENDED, apps=listed(names)))
        return None
    answer = questions.yes_no(
        'bring_back', date=shown(held.made), place=place(held), held=listed(contents(held)), variant=variant
    )
    if answer is None:
        return waits_for_you()
    if not answer:
        journal.begin(False)
        ctx.log(STARTS_EMPTY)
        return None
    journal.begin(True, parts_of(held), **{MADE: held.made, NOT_CHOSEN: list(held.not_chosen)}, **sources(held))
    for part in (*held.not_in_night, *((IMMICH,) if held.immich_starts_empty else ())):
        journal.set(part, NOT_HELD)
    return None


def place(held):
    """Where the backup is, in the question's words."""
    first = held.night or held.immich
    on_the_usb_drive = first.on_usb if first else bool(held.nextcloud_copy and held.nextcloud_copy['on_usb'])
    return saved_files.USB_DRIVE if on_the_usb_drive else saved_files.MEDIA_DRIVE


def contents(held):
    """What the backups hold, as the question lists it."""
    rows = []
    if held.night:
        names = listed([app_named(app) for app in held.apps])
        rows.append(HELD_USB if held.night.on_usb else filled(HELD_APPS, apps=names))
    if held.photos:
        rows.append(HELD_PHOTOS)
    if held.immich:
        rows.append(HELD_IMMICH)
    if held.nextcloud:
        rows.append(app_named(NEXTCLOUD))
    if held.password_list:
        rows.append(HELD_LOGINS)
    return rows


def parts_of(held):
    """The parts to bring back, in their order: the logins and the VPN first, as the apps' first
    start needs them."""
    later = ((PHOTOS, held.photos is not None), (IMMICH, held.immich), (NEXTCLOUD, held.nextcloud))
    own_steps = [part for part, there in later if there]
    return [*((LOGINS, VPN) if held.password_list else ()), *held.apps, *own_steps]


def sources(held):
    """Where the parts come from, as the journal keeps it."""
    import immich_restore
    import nextcloud_anew

    def source(run):
        return run and {
            'folder': str(run.path),
            'name': run.path.name,
            'made': run.made,
            'on_usb': run.on_usb,
            'origin': run.origin,
        }

    return {
        NIGHT_USED: source(held.night),
        LIST_USED: source(held.password_list),
        immich_restore.COPY: held.immich and immich_restore.to_load(held.immich),
        nextcloud_anew.COPY: held.nextcloud_copy,
    }


def source_run(journal, name):
    """A source from the journal, as the Run it was."""
    saved = journal.fact(name)
    return saved and Run(Path(saved['folder']), saved['made'], saved['on_usb'], saved.get('origin'))


def bring_all(ctx, journal):
    """Every part of this step brought back. RuntimeError when setup stops for one that could not
    be, with the rest in place and the journal saying what is left."""
    import app_replace

    config = ctx.config
    verify_storage(config)
    bring_logins(ctx, journal)
    old_logins.restore_vpn(config, journal, ctx.log)
    failed = bring_apps(ctx, journal)
    if failed:
        go_on_without(ctx, failed, all(app_replace.replaces(journal, app) for app in failed))
        for app, why in failed.items():
            journal.set(app, WITHOUT, why)
    app_restore.tidied(opened_folder(config))
    if account_store.enabled(config):
        back, empty = back_and_empty(config, journal)
        taken = journal.fact(TAKEN) or []  # by an earlier run: a password changed since stays
        old_logins.take_logins(config, [app for app in back if app not in taken], empty)
        journal.note(**{TAKEN: sorted({*taken, *back})})
    journal.note(**{DONE: True})


def bring_apps(ctx, journal):
    """The media apps' settings brought back from the night; {app: why} of those that failed."""
    from recovery_tools import lock  # which loads the installer, which loads this file

    apps = [part for part in journal.parts() if part not in NOT_APPS]
    left = [app for app in apps if app in journal.unfinished()]
    night = opened_night(ctx, journal) if left else None
    if left and night is None:
        return dict.fromkeys(left, NO_PASSWORD)
    if left:
        note_not_chosen(ctx.config, journal, night)
    if 'qbittorrent' in left:
        need_the_vpn(ctx.config, journal, night)
    with lock(ctx.config):
        return app_restore.restore_apps(ctx.config, journal, apps, night, ctx.log)


def note_not_chosen(config, journal, night):
    """The apps this night holds that are not among the ones chosen now, added to the journal:
    which apps a night on the USB backup drive holds shows only once it is opened."""
    held = apps_in(Run(Path(night), 0.0)) & set(account_store.APPS)
    unchosen = held - set(media_services(config))
    journal.note(**{NOT_CHOSEN: sorted(unchosen | set(journal.fact(NOT_CHOSEN) or ()))})


def need_the_vpn(config, journal, night):
    """Noted before qBittorrent's old downloads are back: they ran inside a VPN whose file is not
    here, so it must not start without one (download_vpn.held)."""
    data = config['data_mount']
    if journal.fact(VPN_NEEDED) is None and not download_vpn.kept(data) and app_restore.used_the_vpn(night):
        download_vpn.choose(data, True)
        journal.note(**{VPN_NEEDED: True})


def bring_logins(ctx, journal):
    """The old server's logins, once its backup password opens their list."""
    if journal.state(LOGINS) != WAITING:
        return
    run = source_run(journal, LIST_USED)

    def unpack(password):
        read_from(ctx.config, run, lambda folder: old_logins.unpack(journal, folder, password, ctx.log))
        return True

    if not with_old_password(ctx, unpack):
        ctx.log(WITHOUT_LOGINS)
        for part in (LOGINS, VPN):
            journal.set(part, WITHOUT, NO_LIST_OPENED)


def with_old_password(ctx, use, variant='logins'):
    """`use(password)` with the old server's backup password: the one that opened something in
    this run already, else asked for, up to PASSWORD_TRIES times. None when the person goes on
    without it."""
    if 'password' in GIVEN:
        with contextlib.suppress(backup_secrets.WrongPassword):
            return use(GIVEN['password'])
    for _ in range(PASSWORD_TRIES):
        try:
            password = questions.ask('old_backup_password', getpass.getpass, variant=variant)
        except EOFError:
            return None
        if not password:
            return None
        try:
            done = use(password)
        except backup_secrets.WrongPassword:
            ctx.log(WRONG_PASSWORD)
            continue
        GIVEN['password'] = password
        return done
    return None


def opened_folder(config):
    """Where a night from the USB backup drive is opened: on the apps drive, for this step only."""
    return Path(config['data_mount']) / app_restore.STAGING / OPENED_NIGHT


def opened_night(ctx, journal):
    """The folder of the night to restore from. One on the USB backup drive is opened first, and
    the journal then names the opened copy, so the drive and the password are needed once. None
    without the password."""
    night = source_run(journal, NIGHT_USED)
    if not night.on_usb:
        return night.path
    into = opened_folder(ctx.config)
    ensure_directory(into.parent, 0o700)
    app_restore.tidied(into)  # half-opened by a run that was cut off
    ensure_directory(into.parent, 0o700)
    ctx.log(OPENING_NIGHT)

    def open_it(password):
        with said_while(ctx.log, lambda: STILL_OPENING):
            return read_from(
                ctx.config, night, lambda copy: backup_secrets.open_app_settings(copy, into, password, out=ctx.log)
            )

    if with_old_password(ctx, open_it, variant='usb') is None:
        return None
    journal.note(**{NIGHT_USED: {**journal.fact(NIGHT_USED), 'folder': str(into), 'on_usb': False}})
    return into


def back_and_empty(config, journal):
    """(the media apps that are back, the apps that start empty). Immich and Nextcloud get their
    old logins in their own steps."""
    states = journal.parts()
    chosen = {account.split('_')[0] for account in account_store.selected(config, account_store.LOGIN_PLAN)}
    back = sorted(app for app in chosen if states.get(app) == BACK and app not in OWN_STEP)
    return back, sorted(app for app in chosen if states.get(app) != BACK and app not in journal.unfinished())


def nextcloud_given(config):
    """For the Nextcloud step: whether the person said yes to bringing it back here already."""
    journal = Journal(config)
    return journal.answer is True and journal.state(NEXTCLOUD) in UNFINISHED


def open_for_nextcloud(ctx, run, into):
    """Nextcloud's own password files unpacked from its backup: with the password given in this
    run when it opens them, else asked for as Nextcloud's step always did."""
    if 'password' in GIVEN:
        with contextlib.suppress(backup_secrets.WrongPassword):
            return backup_secrets.restore(run, into, GIVEN['password'], out=ctx.log)
    return backup_secrets.asked_restore(run, into, out=ctx.log)


def nextcloud_back(config):
    """The Nextcloud step brought Nextcloud back."""
    journal = Journal(config)
    if journal.state(NEXTCLOUD) in UNFINISHED:
        journal.set(NEXTCLOUD, BACK)


def nextcloud_settled(config, fresh, installed_at):
    """At the end of Nextcloud's step, with Nextcloud running and nothing left to load: a part that
    still waits is closed, as the backup jobs wait with it (waiting_apps.rs). `fresh`: this run
    installed a new one. `installed_at()`: when the one that runs was installed (seconds), or None:
    one installed before the person answered is the old one, brought back by a run that was cut off."""
    journal = Journal(config)
    if journal.state(NEXTCLOUD) not in UNFINISHED:
        return
    began, made = journal.fact(BEGAN), None if fresh else installed_at()
    if fresh or (began and made and made > began):
        journal.set(NEXTCLOUD, WITHOUT, NEW_NEXTCLOUD)
    else:
        journal.set(NEXTCLOUD, BACK)


def settle(config):
    """At the end of a run: the unpacked list of app passwords goes once every login works, and
    the old drive's backups may go once every app is back as well. Until then they are kept,
    whatever number of backups the settings ask for (backup_origin.py)."""
    journal = Journal(config)
    if journal.damaged:
        return
    off = [app for app, on in ((IMMICH, immich_wanted), (NEXTCLOUD, nextcloud_enabled)) if not on(config)]
    if journal.parts() and journal.fact(SWITCHED_OFF) != off:
        journal.note(**{SWITCHED_OFF: off})
    if not journal.answer or not journal.fact(DONE) or journal.fact(SETTLED):
        return
    logins_work = not account_store.enabled(config) or old_logins.settled(
        config, account_store.selected(config, account_store.LOGIN_PLAN)
    )
    whole = (
        set(journal.parts().values()) <= {BACK, NOT_HELD}
        and not journal.fact(NOT_CHOSEN)
        and not journal.fact(LOSSES)  # a later try may read what this one could not
        and not still_in_older_nights(config, journal)
    )
    # This drive's id is written by the first backup job: without it nothing is let go yet.
    if not logins_work or not whole or backup_origin.apps_now(config) is None:
        return
    for name, kind in ((NIGHT_USED, APPS_KIND), (LIST_USED, LISTS_KIND)):
        source = source_run(journal, name)
        if source:
            backup_origin.release_origin(config, kind, source.origin, source.made)
    journal.note(**{SETTLED: True})


def still_in_older_nights(config, journal):
    """Whether a kept night of an earlier apps drive holds an app that is not back. Releasing the
    old backups lets every one of them go, not only the night that was brought back. A night on
    the USB backup drive that was not opened can't be told, so it counts, and so does a USB
    backup drive that is not connected."""
    nights = from_the_old_drive(config, APPS_KIND, media_nights(config))
    if any((apps_in(night) & set(account_store.APPS)) - apps_back(config) for night in nights):
        return True
    known = {night.path.name for night in nights} | {(journal.fact(NIGHT_USED) or {}).get('name')}

    def unopened(root):
        return any(night.path.name not in known for night in from_the_old_drive(config, APPS_KIND, usb_nights(root)))

    if not (config.get('photos') or {}).get('external_backup_uuid'):
        return False  # this server has no USB backup drive
    try:
        return on_usb(config, unopened) is not False
    except OSError:
        return True


def apps_back(config):
    """The apps whose settings came back from the old server's backup."""
    return {part for part, state in Journal(config).parts().items() if state == BACK}


def sources_are_back(config):
    """Prowlarr came back with the download sources it had, and this is still the rebuild: setup
    then offers no others, as one the person had removed would come back with them."""
    journal = Journal(config)
    return journal.state('prowlarr') == BACK and not journal.fact(SETTLED)


def older_night(config, unmarked=False):
    """The newest night of an earlier apps drive that nobody let go; None without one. `unmarked`:
    also while no backup job has written this drive's own id yet."""
    if backup_origin.apps_now(config) is None and not unmarked:
        return None
    older = from_the_old_drive(config, APPS_KIND, media_nights(config))
    return with_origin(older[0]) if older else None


def older_list(config):
    """The newest encrypted list of app passwords of an earlier apps drive, or None."""
    older = from_the_old_drive(config, LISTS_KIND, media_password_lists(config))
    return with_origin(older[0]) if older else newest_on_usb(config)[1]


def is_older(config, kind):
    """Whether a backup of `kind` is of an earlier apps drive, asked with the drive it says it was
    made from and when it was made. Not one the person let go."""
    now = backup_origin.drive_now(config)
    let_go = backup_origin.released(config, kind)[1]

    def older(recorded, made):
        origin = backup_origin.origin_of(recorded, made, now)
        return origin is not None and origin != now[0] and origin not in let_go

    return older


def replaced_nextcloud(config):
    """The instance id of the Nextcloud set aside for the old one, or None."""
    import app_replace

    journal = Journal(config)
    return journal.fact(app_replace.NEW_ID) if app_replace.replaces(journal, NEXTCLOUD) else None


def go_on_without(ctx, failed, keeps_its_data=False):
    """What could not be brought back ({part: why}), said, and the one question before an app
    starts empty: go on without it, or stop here and try again. RuntimeError when setup stops.
    `keeps_its_data`: the app has data here, which it then goes on with."""
    names = [part_name(part) for part in failed]
    for name, why in zip(names, failed.values()):
        ctx.log(filled(NOT_BACK, part=name, why=why.rstrip('.')))
    if not questions.yes_no('bring_back_without', parts=listed(names), variant='kept' if keeps_its_data else 'empty'):
        raise StoppedHere(filled(STOPPED_HERE, parts=listed(names)))


def said_gone(journal, waited, question):
    """What an app waits for is gone for good, as the person says. Asked from the second run on that
    does not find it: the first one only notes that (`waited`)."""
    if journal.fact(waited) and questions.yes_no(question):
        return True
    journal.note(**{waited: True})
    return False


def given_up(ctx, journal, part, exc):
    """Why Immich or Nextcloud could not be brought back (`exc`), once the person goes on without
    it. StoppedHere when they do not."""
    import app_replace

    if isinstance(exc, StoppedHere):
        raise exc
    why = snapshot_restore.failure_reason(exc)
    if not isinstance(exc, WithoutIt):
        go_on_without(ctx, {part: why}, app_replace.replaces(journal, part))
    return why


def go_on_with_losses(ctx, journal, part, why, names):
    """The backup's drive is failing (`why`), and the person brings `part` back without the files it
    can't read, whose names are in `names` on the apps drive. Asked once. StoppedHere to try again
    with another backup, WithoutIt to go on without the part."""
    import app_replace

    accepted = journal.fact(LOSSES) or []
    if part in accepted:
        return
    app = part_name(part)
    ctx.log(filled(FAILING, part=app, why=why.rstrip('.')))
    answer = asked_about_losses(
        app=app,
        names=Path(ctx.config['data_mount']) / names,
        variant='kept' if app_replace.replaces(journal, part) else 'empty',
    )
    if answer == RETRY:
        raise StoppedHere(filled(STOPPED_HERE, parts=app))
    if answer == WITHOUT_IT:
        raise WithoutIt(why)
    journal.note(**{LOSSES: [*accepted, part]})


def asked_about_losses(**values):
    while True:
        try:
            answer = questions.ask('bring_back_with_losses', **values).strip() or RETRY
        except EOFError:
            return RETRY
        if answer in (RETRY, WITH_LOSSES, WITHOUT_IT):
            return answer


def part_name(part):
    """What a part of the journal is called to the person: the app's name, or what it is."""
    return PART_NAMES.get(part) or app_named(part)


def shown(seconds):
    """A backup's day and time, as the questions name it (local time)."""
    return nextcloud_restore.shown(seconds)
