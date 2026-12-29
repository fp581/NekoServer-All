#!/usr/bin/env python3
"""The dashboard's Restore page, done as root (DASHBOARD.md, "Restore").

The page asks the control service (restore.rs), which checks the request, writes it to a
file in its own folder and starts nekoserver-restore.service; that runs this file:

  sudo python3 restore_page.py run --request /run/nekoserver-control/restore/request.json

Four jobs, each answered in a file of its own (shared.json "restore_page"):

  look     what can be restored, from which backups and dates
  names    the files and folders of one backup, to pick one of them
  check    one restore worked out in full: which files, how big, into which new folder
  restore  the restore that was checked, and nothing else (it is named by the check's id)

Every backup is found, read, checked and copied by the recovery menu's own code
(recovery_wizard.py, snapshot_restore.py, backup_secrets.py). A restore goes into a new
folder and never replaces anything; the menu stays for the day the dashboard does not start.

The names of the person's files are only ever in the answers under /run, which root alone
can read; the output of this program, which goes to the server's log, never has one. The
backup password arrives in the request, which is deleted before anything else is done.
"""

import argparse
import contextlib
import dataclasses
import fcntl
import functools
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import stat
import subprocess
import sys
import time
from typing import Callable

import backup_origin
import gateway_tools
import neko_common
from neko_common import (
    OPERATION_BUSY,
    OPERATION_LOCK,
    SETTINGS_HELP,
    SETUP_LOCK,
    SHARED,
    atomic_json,
    checked_settings,
    default_settings,
    ensure_directory,
    held_lock_reason,
    hold_operation,
    media_services,
    read_settings,
    with_stop,
)
import recovery_wizard as wizard
import snapshot_restore
from translatable import as_given, counted, filled, size_words, technical

FACTS = SHARED['restore_page']
FORMAT = FACTS['format']
PHOTOS, CLOUD, PASSWORDS, APPS = FACTS['kinds']
LONGEST_REQUEST = 65536
EVERYTHING = 'everything'  # a backup's id for every file it ever saved, instead of one date
HDD, USB = 'hdd', 'usb'  # where a backup is; an id is one of these, ":" and the backup's name
WORKING, DONE, PARTIAL, REFUSED, FAILED = 'working', 'done', 'partial', 'refused', 'failed'
FOLDER_ENTRY, FILE_ENTRY = 'folder', 'file'
PROGRESS_EVERY = 1.0  # seconds between two writes of progress.json
# A sealed night is opened beside the restore first, so it takes its size twice.
OPENED_AND_RESTORED = 2


class Refusal(RuntimeError):
    """Something the page asked for that is not done, with why in the person's words."""


# ---- what is said --------------------------------------------------------------------------

SETUP_RUNNING = 'Setup is running on the server right now. Try again when it has finished.'
BACKUP_RUNNING = (
    'A NekoServer backup, update or monthly check is running right now. The Backups page shows which one. '
    'Nothing was restored. Try again when it has finished.'
)
GONE = 'That backup is not there any more. Nothing was restored. Refresh the backups, then choose again.'
NOT_CHECKED = 'This restore was not checked, or something else was checked since. Nothing was restored. Check it again.'
UNREADABLE_LIST = (
    'The list of files from that backup is damaged, so NekoServer cannot tell which files you had then. '
    'Choose another date, or everything ever saved.'
)
NOTHING_IN_IT = 'That backup holds no such file or folder. Nothing was restored.'
NO_PASSWORD = 'This backup opens only with its backup password. Type it, then start the restore again.'
MEDIA_AWAY = (
    'Restored files go onto the media drive, and your server cannot open it now. Connect it, then try again. '
    'The recovery menu can restore into a folder on another drive.'
)
MEDIA_NOT_SEEN = (
    'Your server cannot open the media drive, so the backups on it are not listed. Connect it or restart your '
    'server, then refresh the backups.'
)
ELSEWHERE = 'The recovery menu can restore into a folder on another drive.'
NOTHING_RESTORED = '{why} Nothing was restored.'
# After a failure half way, and after a restart in the middle.
STOPPED_IN = (
    '{why} The folder {folder} holds only part of the files. Delete it, then restore again. It goes into a new '
    'folder. Nothing else was changed.'
)
CUT_OFF = (
    'The restore stopped half way, because your server stopped or restarted during it. If the folder {folder} is '
    'there, it holds only part of the files. Delete it, then restore again. Nothing else was changed.'
)
NEWEST = {
    HDD: 'The newest backup is on the media drive: {date}.',
    USB: 'The newest backup is on the USB backup drive: {date}.',
}
DRIVE = {HDD: 'The media drive', USB: 'The USB backup drive'}
NONE_FOUND = {
    PHOTOS: 'No photo backup was found on the media drive or the USB backup drive.',
    CLOUD: 'No copy of Nextcloud’s files was found. They are only on the USB backup drive, so connect it, then refresh.',
    PASSWORDS: 'No list of app passwords was found on the media drive or the USB backup drive.',
    APPS: 'No nightly app backup was found on the media drive or the USB backup drive.',
}
EVERY_APP = 'the settings of every app in it'
RESTORED = {'one': '{count} file was restored into {folder}.', 'other': '{count} files were restored into {folder}.'}
NOT_ALL = 'Some files could not be restored:'
ENCRYPTED = (
    'These files are encrypted by Nextcloud, and the keys to read them are not in this backup. They open only on '
    'the Nextcloud that encrypted them.'
)
PHOTOS_NEXT = (
    'To put photos back, open Immich in a browser, press Upload and choose files from that folder.',
    'Each person in Immich has a folder of their own there, named with their Immich user ID. In Immich, open '
    'Administration, Users, then the person: the ID is the end of the page’s address.',
    'Upload a person’s photos with that person’s login. Uploaded with yours, they go into your library.',
)
CLOUD_NEXT = (
    'To put files back, open Nextcloud in a browser or its desktop app, and upload the ones you need.',
    'Sign in as {user} for that. Uploaded with another login, they go into that account’s files.',
)
PASSWORDS_NEXT = (
    'Only the administrator can open this folder. To read the list, run this command in a terminal on the server.',
)
PASSWORD_FILES_TOO = 'The apps’ own password files are in the folder too, under compose and appdata.'
APP_NEXT = (
    'The app still uses its present settings. To use the restored ones, run these commands in a terminal on the '
    'server, one after another.',
    'Then open the app and check it. The settings it had before are kept in {before}. APP-BACKUPS.md, "Putting one '
    'app\'s settings back", explains each step and the way back.',
)
APP_BY_HAND = (
    'The apps still use their present settings. APP-BACKUPS.md, "Putting one app\'s settings back", has the commands '
    'that put an app’s restored settings in place.'
)
APP_REMOVED = (
    'The app is not on your server now. To use the restored settings, run this command in a terminal on the server. '
    'Then add the app on the Add apps page: it starts with them.',
)
REMOVED_KEPT = 'The settings it had when it was removed are kept in {before}.'
APP_OWN_DRIVE = (
    'The app still uses its present settings. It is installed on a drive of its own, so follow APP-BACKUPS.md, '
    '"Putting one app\'s settings back", from “Device or resource busy”.'
)


# ---- the request ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Choice:
    """What the page chose: a kind, whose files or which app ('': every app), the backup's
    id, and one file or folder of it ('': all of it)."""

    what: str
    who: str = ''
    backup: str = ''
    path: str = ''

    @property
    def place(self):
        return self.backup.partition(':')[0]

    @property
    def name(self):
        return self.backup.partition(':')[2]


def words_of(raw, key):
    value = raw.get(key, '')
    if not isinstance(value, str) or '\x00' in value:
        raise Refusal('This request is not supported. Reload the page and try again.')
    return value


def choice_of(raw):
    """The request's choice. Nothing of it is ever used as a path: it is looked up in what
    the backups really hold."""
    choice = Choice(*(words_of(raw, key) for key in ('what', 'who', 'backup', 'path')))
    if choice.what not in FACTS['kinds']:
        raise Refusal('This request is not supported. Reload the page and try again.')
    return choice


def read_request(path):
    """The request, written by the control service (root's own file, closed to everyone
    else); it is deleted at once, as it can hold the backup password."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        raise Refusal('The request was not there any more. Reload the page and try again.') from None
    with os.fdopen(fd, 'rb') as stream:
        os.unlink(path)
        seen = os.fstat(stream.fileno())
        if not stat.S_ISREG(seen.st_mode) or seen.st_uid != os.geteuid() or seen.st_mode & 0o077:
            raise Refusal('The request was not written by the control service, so it was not used.')
        data = stream.read(LONGEST_REQUEST + 1)
    try:
        raw = json.loads(data) if len(data) <= LONGEST_REQUEST else None
    except ValueError:
        raw = None
    if not isinstance(raw, dict) or raw.get('job') not in JOBS or not isinstance(raw.get('id'), str):
        raise Refusal('This request is not supported. Reload the page and try again.')
    return raw


# ---- look: what can be restored ------------------------------------------------------------


def backup_id(place, name):
    return f'{place}:{name}'


def dated(place, name, words, **more):
    return {'id': backup_id(place, name), 'words': words, 'recommended': False, **more}


def file_backups(place, root, notes):
    """The dates of a backup of files, in the words and order of the recovery menu's "Which
    files?": the recommended one first; then every other date."""
    listed, newest_run = wizard.backup_lists(root)
    if not listed:
        notes.append(wizard.NO_INVENTORY)
        everything = dated(place, EVERYTHING, 'Everything ever saved')
        return [{**everything, 'recommended': True}], newest_run or ''
    options, older, earlier = wizard.scopes(listed, newest_run, notes.append)
    found = {}
    for pick, words in options:
        if pick == 'date':
            continue  # the page shows the other dates in the same list
        _, path, _ = wizard.scope_picked(pick, listed, older, earlier, (None, None))
        found.setdefault(path.name if path else EVERYTHING, words)
    first = next((name for name, words in found.items() if isinstance(words, wizard.Recommended)), next(iter(found)))
    for path, date in listed:
        found.setdefault(path.name, filled('As of the backup of {date}', date=date))
    backups = [{**dated(place, name, words), 'recommended': name == first} for name, words in found.items()]
    return backups, newest_run or listed[0][1]


def file_place(place, words, root, who=()):
    """One place that holds a backup of files, with its dates."""
    notes = []
    backups, date = file_backups(place, root, notes)
    return {
        'place': place,
        'words': words,
        'date': date,
        'who': list(who),
        'notes': [n.strip() for n in notes],
        'backups': backups,
    }


def photos_found(config, usb):
    notes = []
    places, found = wizard.photo_places(config, usb)
    shown = wizard.photo_backups(places, found, notes.append)
    return [file_place(name, words, found[name]) for name, words in shown], notes


def cloud_found(config, usb):
    users = wizard.cloud_users(usb) if usb else []
    if not users:
        return [], []
    words = f'The USB backup drive: the weekly USB copy in {usb / "nextcloud"}'
    return [file_place(USB, words, usb / 'nextcloud', users)], []


def run_place(run, usb):
    return USB if usb and Path(usb) in Path(run).parents else HDD


def run_places(rows, usb, made):
    """Runs (each a folder of its own) as [(path, its entry)], newest first, by place.
    `made(run)`: when it was made, in microseconds."""
    found = []
    for place in (HDD, USB):
        here = [(run, row) for run, row in rows if run_place(run, usb) == place]
        if not here:
            continue
        backups = [row for _, row in here]
        backups[0]['recommended'] = True
        found.append(
            {
                'place': place,
                'words': DRIVE[place],
                'date': wizard.when(made(here[0][0])),
                'who': [],
                'notes': [],
                'backups': backups,
            }
        )
    return found


def list_name(run):
    """A password list's name in its id: lists of two folders of the media drive can bear
    the same time, so the folder is part of it."""
    return f'{Path(run).parent.name}.{Path(run).name}'


def passwords_found(config, usb):
    rows = [
        (run, dated(run_place(run, usb), list_name(run), words, password=wizard.is_sealed(run)))
        for run, words in wizard.password_lists(config, usb)
    ]
    return run_places(rows, usb, lambda run: wizard.list_time(run) * 1e6), []


def night_manifest(run):
    """A night's list of files; [] when it cannot be read."""
    rows = neko_common.json_object(Path(run) / wizard.MANIFEST).get('files')
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


APPDATA = 'appdata'  # each app's settings are appdata/<app> in a night


def app_folder(app):
    return f'{APPDATA}/{app}'


def apps_in(rows):
    """The apps whose settings a night holds, from its list of files."""
    parts = (PurePosixPath(str(row.get('path', ''))).parts for row in rows)
    return sorted({p[1] for p in parts if len(p) > 1 and p[0] == APPDATA})


def nights(config, usb):
    return wizard.nights_shown(config, APPS, wizard.APP_NIGHTS, wizard.usb_app_settings(usb))


def apps_found(config, usb):
    """The nights of the app settings. The USB drive's copy is encrypted, so which apps it
    holds is seen only once it is opened: this server's own are offered."""
    rows = []
    for run, words in nights(config, usb):
        sealed = run_place(run, usb) == USB
        apps = sorted(media_services(config)) if sealed else apps_in(night_manifest(run))
        rows.append((run, dated(run_place(run, usb), run.name, words, password=sealed, apps=apps)))
    return run_places(rows, usb, wizard.night_time), []


FOUND = {PHOTOS: photos_found, CLOUD: cloud_found, PASSWORDS: passwords_found, APPS: apps_found}


def newest_said(places):
    """Which place has the newest backup, for a kind that is in more than one."""
    dates = [place for place in places if place['date']]
    if len(dates) < 2:
        return ''
    newest = max(dates, key=lambda place: place['date'])
    return filled(NEWEST[newest['place']], date=newest['date'])


def kind_found(config, usb, kind, words):
    places, notes = FOUND[kind](config, usb)
    return {
        'kind': kind,
        'words': words,
        'places': places,
        'newest': newest_said(places),
        'notes': notes if places else [*notes, NONE_FOUND[kind]],
    }


def unfinished(config):
    """The folders of restores that did not finish, a hidden one a sealed night was opened
    in included."""
    found = [
        folder for folder in wizard.incomplete_folders(wizard.PASSWORDS_HOME) if folder.name.startswith(PASSWORDS_NAME)
    ]
    if wizard.hdd_ready(config):
        home = wizard.restore_home(config)
        found += wizard.incomplete_folders(home)
        with contextlib.suppress(OSError):
            found += sorted(home.glob('.*' + wizard.OPENING))
    return [str(folder) for folder in found]


def look(config, asked, page):
    notes = []
    if not wizard.hdd_ready(config):
        notes.append(MEDIA_NOT_SEEN)
    with wizard.usb_if_free(config, notes.append) as usb:
        offered = [(kind, words) for kind, words in wizard.menu(config) if kind in FOUND]
        kinds = [kind_found(config, usb, kind, words) for kind, words in offered]
    return {'kinds': kinds, 'usb': usb is not None, 'notes': notes, 'unfinished': unfinished(config)}


# ---- the files of one backup ---------------------------------------------------------------


@contextlib.contextmanager
def usb_for(config, choice):
    """The USB drive when the chosen backup is on it, else None: a restore from the media
    drive never waits for the weekly USB copy."""
    if choice.place != USB:
        yield None
        return
    with wizard.Usb(config) as usb:
        if usb is None:
            raise Refusal('The USB backup drive is not connected. Connect it, then try again.')
        yield usb


def files_from(config, choice, usb):
    """The backup of files the choice names, with nothing picked yet (recovery_wizard.Files)."""
    if choice.what == PHOTOS:
        root = wizard.photo_places(config, usb)[1].get(choice.place)
        if root is None:
            raise Refusal(GONE)
        return wizard.photo_files(config, choice.place, root)
    if choice.who not in wizard.cloud_users(usb):
        raise Refusal(GONE)
    return wizard.cloud_files_of(config, usb, choice.who)


def picked_files(config, choice, usb):
    """The files that come back: those of the chosen date, or the newest version of every
    file ever saved, and of them only the chosen file or folder."""
    files = files_from(config, choice, usb)
    files.wanted = Path(choice.path) if choice.path else None
    if choice.name == EVERYTHING:
        files.everything(latest=True)
        return files
    listed, _ = wizard.backup_lists(files.checked.root)
    found = next(((path, date) for path, date in listed if path.name == choice.name), None)
    if found is None:
        raise Refusal(GONE)
    if not files.as_of(found, silent):
        raise Refusal(UNREADABLE_LIST)
    return files


def silent(_line):
    """What the menu would say in the terminal: here its output is the server's log, and
    the lines name the person's files."""


def can_be_shown(name):
    """A name that is not valid text cannot be sent to the page (and back)."""
    try:
        name.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def entries_in(rows, folder):
    """({folder: how many files}, {file: its saved copy}) right in `folder`."""
    folders, files = {}, {}
    for saved, target in rows:
        if folder != Path() and folder not in target.parents:
            continue
        inside = target.relative_to(folder).parts
        if len(inside) == 1:
            files[target] = saved
        else:
            below = folder / inside[0]
            folders[below] = folders.get(below, 0) + 1
    return folders, files


def entries_holding(rows, word):
    """The files whose name holds `word`, wherever they are."""
    word = word.casefold()
    return {}, {target: saved for saved, target in rows if word in target.name.casefold()}


def file_size(path):
    try:
        return path.stat().st_size
    except OSError:
        return None


def names(config, asked, page):
    """The folders and files of the chosen backup in one of its folders, or its files whose
    name holds a word; at most names_limit of them."""
    choice = choice_of(asked)
    folder, word = Path(words_of(asked, 'folder')), words_of(asked, 'find').strip()
    if choice.what not in (PHOTOS, CLOUD):
        raise Refusal('This request is not supported. Reload the page and try again.')
    with usb_for(config, choice) as usb:
        rows = [(row[0], row[1]) for row in picked_files(config, choice, usb).picked]
        folders, files = entries_holding(rows, word) if word else entries_in(rows, folder)
        shown = [path for path in [*sorted(folders), *sorted(files)] if can_be_shown(str(path))]
        limit = FACTS['names_limit']
        entries = [name_entry(path, folders, files, bool(word)) for path in shown[:limit]]
    return {
        'choice': dataclasses.asdict(choice),
        'folder': '' if folder == Path() else str(folder),
        'find': word,
        'entries': entries,
        'more': len(shown) > limit,
        'not_shown': len(folders) + len(files) - len(shown),
    }


def name_entry(path, folders, files, whole):
    """One line of the list. `whole`: a file found by a word is named with its folders."""
    entry = {'name': str(path) if whole else path.name, 'path': str(path)}
    if path in folders:
        return {**entry, 'type': FOLDER_ENTRY, 'files': folders[path]}
    return {**entry, 'type': FILE_ENTRY, 'bytes': file_size(files[path])}


# ---- check: one restore worked out ---------------------------------------------------------


@dataclasses.dataclass
class Plan:
    """A restore ready to be carried out. `carry_out(target, password, copied)` does it and
    returns the answer's fields; `copied` is called with each file's size."""

    rows: list
    carry_out: Callable
    size: int
    files: int | None = None  # None: known only once the backup is opened
    sealed: bool = False


PASSWORDS_NAME = 'nekoserver-passwords-'


def new_target(config, choice):
    """The new folder this restore goes into, named as the recovery menu names it."""
    if choice.what == PASSWORDS:
        return wizard.unused(wizard.PASSWORDS_HOME / f'{PASSWORDS_NAME}{wizard.stamp()}')
    if not wizard.hdd_ready(config):
        raise Refusal(MEDIA_AWAY)
    start = {PHOTOS: 'photos-', CLOUD: f'nextcloud-{choice.who}-', APPS: 'apps-'}[choice.what]
    return wizard.unused(wizard.restore_home(config) / f'{start}{wizard.stamp()}')


def enough_room(target, size):
    try:
        neko_common.ensure_room(wizard.standing_folder(target), size, wizard.RESTORE)
    except RuntimeError as exc:
        raise Refusal(f'{exc} {ELSEWHERE}') from None


def files_plan(config, choice, usb, target):
    files = picked_files(config, choice, usb)
    if not files.picked:
        raise Refusal(NOTHING_IN_IT)
    size = files.size()
    enough_room(target, size)
    if choice.what == PHOTOS:
        source = wizard.photo_places(config, usb)[0][choice.place]
        untouched = wizard.photos_untouched(config)
        rows = wizard.files_rows(dict(wizard.MENU)[PHOTOS], source, files, target, untouched)
    else:
        rows = wizard.cloud_rows(config, usb, choice.who, files, target)
    if choice.path:
        rows.insert(1, ('Only', technical(choice.path)))
    carry_out = functools.partial(restore_files, config, choice, files)
    return Plan(rows, carry_out, size, len(files.picked))


def chosen_run(rows, choice, usb, name=lambda run: run.name):
    """(the folder, its words) of the run the choice names."""
    for run, words in rows:
        if backup_id(run_place(run, usb), name(run)) == choice.backup:
            return run, words
    raise Refusal(GONE)


def tree_size(run, names_held):
    return sum((Path(run) / name).stat().st_size for name in names_held if (Path(run) / name).is_file())


def passwords_plan(config, choice, usb, target):
    run, words = chosen_run(wizard.password_lists(config, usb), choice, usb, list_name)
    sealed = wizard.is_sealed(run)
    size = tree_size(run, [wizard.SEALED]) if sealed else 0
    enough_room(target, size)
    rows = wizard.password_rows(run, words, target)
    return Plan(rows, functools.partial(restore_passwords, config, run), size, sealed=sealed)


def size_row(size, target):
    """The review's line with both numbers: what the restore takes, and what is free."""
    return ('Size', f'{size_words(size)} (free space where it goes: {wizard.free_space(target)})')


def apps_plan(config, choice, usb, target):
    import backup_secrets

    run, words = chosen_run(nights(config, usb), choice, usb)
    sealed = run_place(run, usb) == USB
    only = (app_folder(choice.who),) if choice.who else None
    files = None
    if sealed:
        size = OPENED_AND_RESTORED * tree_size(run, [backup_secrets.APP_ARCHIVE])
    else:
        held = night_manifest(run)
        if not held or (choice.who and choice.who not in apps_in(held)):
            raise Refusal(NOTHING_IN_IT)
        chosen = [r for r in snapshot_restore.chosen_rows({'files': held}, only) if r.get('kind') != 'directory']
        files, size = len(chosen), sum(row['size'] for row in chosen)
    enough_room(target, size)
    rows = [
        ('Restore', filled('the settings of {app}', app=as_given(choice.who)) if choice.who else EVERY_APP),
        ('From', f'{run} (the night of {words})'),
        size_row(size, target),
        ('Into', f'{target} (a new folder)'),
        *((('Password', wizard.USB_COPY_PASSWORD),) if sealed else ()),
        ('Overwritten', 'nothing. The settings the apps use now stay as they are.'),
        wizard.APPS_KEEP_RUNNING,
    ]
    return Plan(rows, functools.partial(restore_apps, config, choice.who, run, only, sealed), size, files, sealed)


PLANS = {PHOTOS: files_plan, CLOUD: files_plan, PASSWORDS: passwords_plan, APPS: apps_plan}


def check(config, asked, page):
    """The restore as it would be done, for the page to show before its button; nothing is
    written but this answer."""
    choice = choice_of(asked)
    target = new_target(config, choice)
    with usb_for(config, choice) as usb:
        plan = PLANS[choice.what](config, choice, usb, target)
    return {
        'choice': dataclasses.asdict(choice),
        'rows': [[label, str(words)] for label, words in plan.rows],
        'target': str(target),
        'files': plan.files,
        'bytes': plan.size,
        'password': plan.sealed,
    }


# ---- restore -------------------------------------------------------------------------------


def restore_files(config, choice, files, target, password, copied):
    """Photos or Nextcloud files, copied as the recovery menu copies them."""
    wizard.make_home(config, target)
    checked, said = files.checked, []
    checked.publish(wizard.MISSING, files.lost)
    checked.copied = copied
    count = files.copy(target, silent)
    wizard.report_restore(checked, target, said.append)
    handed = wizard.handed_over(config, target, checked)
    notes = [line for line in handed if not line.startswith('  ')]
    encrypted = choice.what == CLOUD and wizard.encrypted_by_nextcloud(target)
    if encrypted:
        steps = [ENCRYPTED]
    elif choice.what == CLOUD:
        steps = [filled(step, user=as_given(choice.who)) for step in CLOUD_NEXT]
    else:
        steps = list(PHOTOS_NEXT)
    left_out = bool(checked.damaged or checked.missing)
    return {
        'state': PARTIAL if left_out else DONE,
        'files': count,
        'message': counted(count, RESTORED, folder=technical(str(target))),
        'notes': [*([NOT_ALL] if left_out else []), *said, *notes],
        'next': steps,
        'commands': [line.strip() for line in handed if line.startswith('  ')],
    }


def opened_with(opening, password):
    """backup_secrets' `opening` with the password typed on the page, as recovery_wizard
    calls it (source, folder, out=...)."""
    import backup_secrets

    return lambda source, folder, out: backup_secrets.said_plainly(opening, source, folder, password, out)


def restore_passwords(config, run, target, password, copied):
    """The list of app passwords, into a folder only root can open. The answer never holds
    anything of what is in it."""
    import backup_secrets

    unseal = opened_with(backup_secrets.restore, password)
    problem = wizard.unpack_password_list(config, run, target, silent, unseal)
    if problem:
        raise RuntimeError(problem)
    too = any(target.glob('compose/*/.env')) or (target / wizard.APP_PASSWORD_FILES[1]).is_file()
    return {
        'state': DONE,
        'message': filled('The list of app passwords is in {folder}.', folder=technical(str(target))),
        'notes': [PASSWORD_FILES_TOO] if too else [],
        'next': list(PASSWORDS_NEXT),
        'commands': [f'sudo cat {shlex.quote(str(target / "secrets/accounts/APP-CREDENTIALS.txt"))}'],
    }


def restore_night(run, target, only, copied):
    """One night, checked and restored by the nightly backups' own tool, with owners and
    permissions, so a file put back works for its app."""
    snapshot_restore.restore(snapshot_restore.APPS, run, target, preserve_owners=True, only=only, copied=copied)


def restore_apps(config, app, run, only, sealed, target, password, copied):
    """The settings of one app or of every app, of one night."""
    import backup_secrets

    wizard.make_home(config, target)
    with wizard.part_way(target, silent):
        if sealed:
            unseal = opened_with(backup_secrets.open_app_settings, password)
            with wizard.opened_night(run, target, silent, unseal) as opened:
                restore_night(opened, target, only, copied)
        else:
            restore_night(run, target, only, copied)
    if not app:
        # With one app restored, the others of an old drive's backup are still only there:
        # only a restore of every app lets that backup go.
        backup_origin.restored_from(config, APPS, run, wizard.night_time(run) / 1e6)
    steps, commands = app_steps(config, app, target)
    return {
        'state': DONE,
        'message': filled('The settings are in {folder}. Every file was checked.', folder=technical(str(target))),
        'notes': [],
        'next': steps,
        'commands': commands,
    }


def app_steps(config, app, target):
    """How a restored app's settings are put in place: APP-BACKUPS.md's commands, with this
    app's name and this restore's folder in them."""
    if not app:
        return [APP_BY_HAND], []
    live = Path(config['data_mount']) / app_folder(app)
    if live.is_mount():
        return [APP_OWN_DRIVE], []
    before = f'{live}.before'
    container = shlex.quote(f'neko-{app}-{app}-1')
    restored = shlex.quote(str(target / app_folder(app)))
    aside = f'sudo mv {shlex.quote(str(live))} {shlex.quote(before)} && '
    copy = f'sudo cp -a {restored} {shlex.quote(str(live.parent))}/'
    if not gateway_tools.installed(config, app):
        # Taken away on the Add apps page (remove_apps.py): it has no container to stop.
        if not live.exists():
            return list(APP_REMOVED), [copy]
        return [*APP_REMOVED, filled(REMOVED_KEPT, before=technical(before))], [aside + copy]
    commands = [f'sudo docker stop {container}', aside + copy, f'sudo docker start {container}']
    return [filled(step, before=technical(before)) for step in APP_NEXT], commands


@contextlib.contextmanager
def nothing_else_at_work(config):
    """A restore runs alone: never beside setup, an upgrade, a drive move or a backup, and
    those wait for it. It holds the two locks they take (as a Media folders change does)."""
    import migrate
    import recovery_tools

    held = hold_operation(OPERATION_LOCK)
    with held or contextlib.nullcontext():
        reason = held_lock_reason([(SETUP_LOCK, SETUP_RUNNING)]) or (None if held else with_stop(OPERATION_BUSY))
        waits = migrate.unfinished_job()
        if reason or waits:
            raise Refusal(reason or filled('{task}. Try again when it has finished.', task=waits))
        try:
            with recovery_tools.lock(config, changes_apps=False, patient=False):
                yield
        except recovery_tools.Busy:
            raise Refusal(BACKUP_RUNNING) from None


def checked_plan(page, asked):
    """(the choice, the new folder) of the check this restore names; any other is refused."""
    plan = page.read('plan')
    if plan.get('state') != DONE or not plan.get('id') or plan['id'] != asked.get('plan'):
        raise Refusal(NOT_CHECKED)
    return choice_of(plan['choice']), Path(plan['target'])


def restore(config, asked, page):
    """The restore that was checked, into the folder the page showed."""
    choice, target = checked_plan(page, asked)
    password = words_of(asked, 'password')
    with nothing_else_at_work(config), usb_for(config, choice) as usb:
        if choice.what != PASSWORDS and not wizard.hdd_ready(config):
            raise Refusal(MEDIA_AWAY)
        problem = wizard.folder_problem(
            target, wizard.backup_trees(config, usb), made_later=wizard.restore_home(config)
        )
        if problem:
            raise Refusal(problem)
        plan = PLANS[choice.what](config, choice, usb, target)
        if plan.sealed and not password:
            raise Refusal(NO_PASSWORD)
        cut_off = filled(CUT_OFF, folder=technical(str(target)))
        page.write('result', WORKING, '', what=choice.what, target=str(target), cut_off=cut_off)
        copied = Progress(page, plan.files, plan.size)
        try:
            done = plan.carry_out(target, password, copied)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            raise RuntimeError(stopped(exc, target)) from None
    page.forget('names', 'plan')
    return {'what': choice.what, 'target': str(target), 'files': copied.files, **done}


def stopped(exc, target):
    """Why a restore did not finish and what it left. The file a system error was about is not
    named: this answer stays on the system drive. A folder that was never made leaves no
    mark behind."""
    if isinstance(exc, OSError) and exc.strerror:
        exc = OSError(exc.errno, exc.strerror)
    why = with_stop(wizard.went_wrong(exc))
    if os.path.lexists(target):
        return filled(STOPPED_IN, why=why, folder=technical(str(target)))
    wizard.incomplete_mark(target).unlink(missing_ok=True)
    return filled(NOTHING_RESTORED, why=why)


# ---- one run -------------------------------------------------------------------------------


class Page:
    """The answers' files: `result` on the system drive, so a restore cut off by a power cut
    is still said; the others in the control service's folder under /run."""

    def __init__(self, folder, state, asked_id=''):
        self.folder, self.state, self.id = Path(folder), Path(state), asked_id

    def path(self, name):
        return (self.state if name == 'result' else self.folder) / FACTS[name]

    def read(self, name):
        found = neko_common.json_object(self.path(name))
        return found if found.get('format') == FORMAT else {}

    def write(self, name, state, message, **more):
        path = self.path(name)
        ensure_directory(path.parent, 0o700)
        fixed = {'format': FORMAT, 'id': self.id, 'at': time.time(), 'state': state, 'message': message}
        atomic_json(path, {**more, **fixed})

    def forget(self, *names_of):
        for name in names_of:
            self.path(name).unlink(missing_ok=True)


class Progress:
    """How far a restore is: progress.json, at most once every PROGRESS_EVERY seconds."""

    def __init__(self, page, files_total, bytes_total, clock=time.monotonic):
        self.page, self.clock = page, clock
        self.files_total, self.bytes_total = files_total, bytes_total
        self.files = self.bytes = 0
        self.last = None

    def __call__(self, size):
        self.files += 1
        self.bytes += size
        now = self.clock()
        if self.last is not None and now - self.last < PROGRESS_EVERY:
            return
        self.last = now
        done = {'files_done': self.files, 'bytes_done': self.bytes}
        total = {'files_total': self.files_total, 'bytes_total': self.bytes_total}
        self.page.write('progress', WORKING, '', **done, **total)


# Each job: (what does it, the file its answer goes to).
JOBS = {'look': (look, 'found'), 'names': (names, 'names'), 'check': (check, 'plan'), 'restore': (restore, 'result')}


@contextlib.contextmanager
def one_at_a_time(folder):
    """This page's own lock: one job at a time (the control service starts only one too)."""
    ensure_directory(folder, 0o700)
    with open(Path(folder) / FACTS['lock'], 'a') as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refusal(FACTS['busy']) from None
        yield


def answered(job, name, page, settings_path, asked):
    """The job done and its answer written; the state it ended in. What went wrong is said
    on the page only: the words can name a file."""
    try:
        found = job(read_settings(settings_path), asked, page)
        page.write(name, found.pop('state', DONE), found.pop('message', ''), **found)
    except Refusal as refused:
        page.write(name, REFUSED, str(refused))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        page.write(name, FAILED, with_stop(wizard.went_wrong(exc)))
    finally:
        page.forget('progress')
    return page.read(name).get('state', FAILED)


def run(settings_path, request, state=FACTS['state']):
    """The unit's run: the request read and deleted, the job done, its answer written. The
    exit code is 0 also for a refusal: it is an answer, not a failure of the unit."""
    real = os.path.realpath(request)
    if not real.endswith('.json'):
        raise SystemExit(f'The request must be a .json file: {request}')
    folder = os.path.dirname(real)
    try:
        asked = read_request(real)
        with one_at_a_time(folder):
            job, name = JOBS[asked['job']]
            page = Page(folder, state, asked['id'])
            ended = answered(job, name, page, settings_path, asked)
    except Refusal as refused:
        print(f'Restore page: {refused}')
        return 0
    print(f'Restore page: {asked["job"]}: {ended}')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run',))
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    parser.add_argument('--request', default=str(Path(FACTS['folder']) / FACTS['request']))
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('This needs administrator rights. Run the same command with sudo.')
    return run(args.config, args.request)


if __name__ == '__main__':
    sys.exit(main())
