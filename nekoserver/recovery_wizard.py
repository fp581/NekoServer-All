"""Guided recovery: `sudo bash install.sh --recover`.

A menu over the existing restore tools, in three sections:

1. "What would you like to restore?": which backup, which date or version, which files
   and where they go. Asking only: nothing is written.
2. "Review this restore": the exact backup, the exact folder, what is (not) overwritten
   and which apps stop. One approval; only after it is anything written. Everything is
   restored into a NEW folder; live data is never overwritten.
3. "Check or repair a drive": a check and a repair are two actions with two approvals,
   and neither is ever run on a drive that is still mounted or on a network share.

Each restore ends with what to do next.
"""

import builtins
import contextlib
import datetime as dt
import errno
import fcntl
import functools
import gzip
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import zlib

import backup_origin
import nfs_exports
import setup_progress
from neko_restore import read_at_most
from translatable import counted, filled, size_words, technical
from translatable import listed as listing  # this file's own listed() reads integrity sections
from neko_common import typed_folder as typed_folder_named

# tar's messages ("Not found in archive") are read in English whatever language the PC is
# set to, or a password list without an app's .env would be refused as damaged.
from neko_common import in_english, without_stop
from neko_common import (
    cards_enabled,
    take_places,
    nextcloud_enabled,
    OPERATION_BUSY,
    OPERATION_LOCK,
    SHARED,
    hold_operation,
    nest_slots,
    cloud_files,
    media_group,
    location,
    photo_library,
    music_library,
    FOLDER_FLAGS,
    Destination,
    DestinationGone,  # noqa: F401 (the restores raise it; callers catch it from here)
    file_count,
    LEDGER_NAME,
    QUARANTINE,
    BackupDamaged,
    atomic_json,
    backup_files,
    copy_checked,
    copy_checked_into,
    ledger_dates,
    ensure_room,
    findmnt,
    identity_matches,
    json_object,
    is_mount_point,
    mounted_identity,
    read_ledger,
    record_ledger,
    settings_path,
    sha256_file,
    valid_ledger_path,
    usb_mount_command,
    private_mount_options,
    latest_note,
    saved_names,
    saved_versions,
)

ROOT = Path(__file__).resolve().parent
# The weekly USB backup holds this lock while it mounts, copies and unmounts the drive.
USB_LOCK = Path('/run/nekoserver-photo-backup.lock')
RESTORE = 'The restore'  # how the room check names a restore in its message
WHICH_FILES = 'Which files'  # the line of a restore's review that says which files come back
SNAPSHOT = re.compile(r'^snapshot-(\d+)-\d+$')
MONTHLY = re.compile(r'^(\d+)-\d+$')

# The menu's choices that messages name (the runtime's too): one wording, in shared.json.
DRIVE_SECTION = SHARED['recovery_menu']['drive_section']
CHECK_NAME = SHARED['recovery_menu']['check_drive']
FIX_NAME = SHARED['recovery_menu']['fix_copies']
PASSWORD_LIST = SHARED['recovery_menu']['password_list']
FROM_CARDS = SHARED['recovery_menu']['cards']

# The recovery menu's two parts (its first question).
SECTIONS = [
    ('restore', 'Restore something from a backup'),
    ('drive', DRIVE_SECTION),
]

# Section 1: what can be restored.
MENU = [
    ('photos', 'Photos and videos (Immich)'),
    ('cloud', 'Nextcloud files'),
    ('passwords', f"{PASSWORD_LIST} (and the apps' own password files)"),
    ('apps', 'App settings, from a nightly backup'),
    ('host', 'Steam and Samba settings, from a nightly backup'),
    ('music', 'Music files, from the nightly music backup'),
    ('monthly', 'The settings and databases of every app, from a monthly snapshot (for rebuilding a server)'),
    ('cards', f'{FROM_CARDS}: photos, videos and documents from an SD card or USB stick of the set'),
]

# Section 3: a check and a repair are different actions, and so is fixing backup copies.
DRIVE_MENU = [
    ('check', f'{CHECK_NAME}. A check only looks: it changes nothing on the drive'),
    ('repair', 'Repair a drive. A repair changes the drive, and damaged files can be lost'),
    ('copies', f'{FIX_NAME} (files on the backup drives that the checksum checks found damaged)'),
]


def menu(config):
    """Section 1's list as this server has it: only what it has (no "Nextcloud files" on a
    server without Nextcloud). With the media apps left out ("Install the
    media apps too?" answered no), the two items that only hold their backups (Immich's
    photo archive, the nightly app snapshots) are offered only while such a backup is
    there to restore: a server that had the apps keeps everything it had, its backups
    too. Nextcloud switched off is offered only when it was set up before (as
    modules/nextcloud.py runs it: on unless "enabled" is false)."""
    media = Path(config['media_mount'])
    # Whether the apps an item restores are part of this server (its app groups).
    on = {
        'photos': media_group(config, 'photos'),
        'apps': media_group(config, 'movies') or media_group(config, 'music'),
        'cloud': nextcloud_on(config),
    }
    held = {
        'photos': media / config.get('photos', {}).get('archive_dir', ARCHIVE_DIR),
        'apps': media / 'backups/media-applications',
    }

    def offered(key):
        if key == 'cards':
            # Offered while backup cards are on, and after, while the server keeps a set.
            data = config.get('data_mount')
            return cards_enabled(config) or bool(data and (Path(data) / SHARED['cards']['folder']).is_dir())
        if key == 'music':
            # Offered where there is a music backup to restore (it runs only on some
            # servers: music_backed_up), also after Music was switched off.
            return bool(music_snapshots(config))
        if on.get(key, True):
            return True
        if key == 'cloud':
            # Switched off after it was set up: its copies on the USB drive stay, and so
            # does the way to get them back.
            return nextcloud_set_up(config)
        return key in held and has_entries(held[key])

    return [(key, words) for key, words in MENU if offered(key)]


def nextcloud_on(config):
    """Nextcloud is part of this server (neko_common.nextcloud_enabled)."""
    return nextcloud_enabled(config)


def nextcloud_set_up(config):
    """Nextcloud was installed on this server (its Compose file is on the SSD), whether it
    is switched on now or not."""
    return bool(config.get('data_mount')) and (Path(config['data_mount']) / 'compose/nextcloud/compose.yaml').is_file()


def has_entries(folder):
    try:
        return folder.is_dir() and any(folder.iterdir())
    except OSError:
        return False


MONTHLY_DIR = 'backups/monthly'  # monthly snapshots, on the HDD
PASSWORD_LISTS = 'backups/password-lists'  # the lists setup makes, on the HDD (backup.rs seal_passwords)
USB_PASSWORDS = 'passwords'  # the weekly copy's folder on the USB drive for the newest password lists
MANIFEST = 'manifest.json'  # what every monthly snapshot folder must contain
SEALED = 'secrets.tar.cms'  # a monthly snapshot's encrypted password list
ARCHIVE_DIR = 'photos/archive'  # the photo archive's default folder on the HDD


def say(output, *lines):
    for line in lines:
        output(line)


# How many questions were answered yes in this run of the menu: only after one can
# anything have been restored, repaired or stopped (menu_loop says so when stopped).
APPROVALS = [0]


def approved(answer):
    if answer:
        APPROVALS[0] += 1
    return answer


def asked(key, prompt=input, output=print, **values):
    """A yes/no question of questions.py, in its own words in the window and the terminal:
    yes -> True, no -> False; Ctrl+D or Ctrl+C stops the recovery menu."""
    import questions

    answer = questions.yes_no(key, prompt, output, **values)
    if answer is None:
        raise EOFError
    return approved(answer)


class Recommended(str):
    """The label of the choice Enter alone takes (recommended)."""


def recommended(label):
    """A choice's label, said as the recommended one, which Enter alone takes."""
    return Recommended(label + RECOMMENDED)


RECOMMENDED = ' (recommended)'
CHOOSE_ASKED = 'Choose a number'  # a numbered choice, in the setup window's words


def choose(title, options, prompt=input, output=print, leave='Back'):
    """Numbered choice; returns the chosen value or None for 0 (`leave`: "Back", or
    "Quit" in the top menu). Enter alone takes the recommended one (recommended()), as
    everywhere in setup."""
    output('\n' + title)
    menu = [(str(number), label) for number, (_, label) in enumerate(options, 1)] + [('0', leave)]
    for number, label in menu:
        setup_progress.say_as(setup_progress.CHOICE, output, f'  {number}. {label}')
    best = next((n for n, (_, label) in enumerate(options, 1) if isinstance(label, Recommended)), None)
    asked = f'Choose a number (Enter for {best}): ' if best else 'Choose a number: '
    while True:
        with setup_progress.asked_as('choice', CHOOSE_ASKED, menu, default=str(best) if best else None):
            answer = prompt(asked).strip()
        if answer == '' and best:
            return options[best - 1][0]
        if answer == '0':
            return None
        if answer.isdecimal() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][0]
        output('Please type one of the numbers shown.')


# Dates are shown in this computer's own time, with its zone, as the dashboard shows
# them (the backups record UTC).
SHOWN = '%Y-%m-%d %H:%M %Z'


def when(micros):
    try:
        return dt.datetime.fromtimestamp(int(micros) / 1e6, dt.timezone.utc).astimezone().strftime(SHOWN)
    except (ValueError, OverflowError, OSError):
        return 'unknown date'


def snapshots(folder):
    """(path, label) for nightly snapshot-<time>-<pid> folders, newest first."""
    folder = Path(folder)
    found = []
    for path in folder.iterdir() if folder.is_dir() else ():
        match = SNAPSHOT.match(path.name)
        if match and path.is_dir() and not path.is_symlink() and (path / MANIFEST).is_file():
            found.append((int(match[1]), path))
    return [(path, when(stamp)) for stamp, path in sorted(found, reverse=True)]


def steam_left_out(run):
    """A nightly host snapshot made while Steam was open keeps no Steam files."""
    try:
        return bool(json.loads((Path(run) / MANIFEST).read_text()).get('left_out'))
    except (OSError, ValueError, AttributeError):
        return False


def run_time(stamp):
    """A monthly snapshot's (or password list's) time in microseconds. Older password lists
    are named in seconds: they are read as microseconds too, so the newest list is the
    newest whatever made it (as the runtime's backup.rs snapshot_stamp)."""
    stamp = int(stamp)
    return stamp * 1_000_000 if stamp < 10**12 else stamp


def monthly_snapshots(folder, need=None):
    """(path, label) for complete monthly snapshots, newest first; `need` = required file."""
    folder = Path(folder)
    found = []
    for path in folder.iterdir() if folder.is_dir() else ():
        match = MONTHLY.match(path.name)
        if (
            match
            and path.is_dir()
            and not path.is_symlink()
            and (path / MANIFEST).is_file()
            and (need is None or (path / need).is_file())
        ):
            found.append((run_time(match[1]), path))
    return [(path, when(stamp)) for stamp, path in sorted(found, reverse=True)]


def cloud_users(usb):
    folder = Path(usb) / 'nextcloud'
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if (p / 'files').is_dir() and not p.is_symlink())


def standing_folder(path):
    """The nearest folder above `path` that exists: the drive a new folder will be on."""
    path = Path(path)
    while not path.is_dir() and path != path.parent:
        path = path.parent
    return path


def free_space(path):
    """The free space where a new folder `path` will be, in words; '' when it can't be told."""
    import shutil

    try:
        return size_words(shutil.disk_usage(standing_folder(path)).free)
    except OSError:
        return ''


def folder_problem(path, avoid=(), refuse=(), made_later=None):
    """Why a restore destination cannot be used, or None if it can. `avoid`: the backup
    trees: a restore inside one would become part of that backup (and of the next restore
    from it), and one around a backup would hold it. `refuse`: where a drive should be
    mounted but is not: a folder there would be on the system disk. `made_later`: the
    parent folder a restore makes itself once it is approved (the HDD's restore folder)."""
    for mount in refuse:
        mount = Path(mount)
        if path == mount or mount in path.parents:
            return f'Your server cannot open the media drive at {mount}, so that folder would be on the system drive. Pick a folder on another drive.'
    for tree in avoid:
        tree = Path(tree)
        if path == tree or tree in path.parents or path in tree.parents:
            return f'That folder is inside (or around) a backup ({tree}). A restore there would mix with it. Pick another folder.'
    try:
        path.lstat()
        return 'That folder already exists, and a restore never overwrites anything. Pick another folder.'
    except FileNotFoundError:
        pass
    except OSError as exc:
        # A place this PC may not look into (a NAS folder that refuses root, say): said, not a crash.
        return f'That folder cannot be opened from this server ({exc.strerror or exc}). Pick a folder on one of its own drives.'
    if not path.parent.is_dir() and path.parent != made_later:
        return 'The folder it would be in does not exist. Pick another.'
    return None


NEW_FOLDER_ASKED = 'Type the full name of a NEW folder, for example /home/you/restored-photos'


def typed_folder(prompt, output):
    """A typed absolute path without '..', or None when the user goes back."""
    while True:
        with setup_progress.asked_as('text', NEW_FOLDER_ASKED):
            typed = typed_folder_named(
                prompt(
                    'Type the full name of a NEW folder, for example /home/you/restored-photos '
                    '(Enter alone goes back, with nothing restored): '
                )
            )
        if not typed:
            return None
        candidate = Path(typed)
        if candidate.is_absolute() and '..' not in candidate.parts:
            return candidate
        output('Please type a full path starting with /, without "..".')


def backup_trees(config, usb=None):
    """Every backup a restore reads from: the photo archive and the snapshots on the HDD,
    and the USB drive."""
    media = Path(config['media_mount'])
    trees = [media / config.get('photos', {}).get('archive_dir', ARCHIVE_DIR), media / 'backups']
    return trees + ([Path(usb)] if usb else [])


FOLDER_CHOICES = [('use', 'Yes, use this folder'), ('other', 'No, I will type another folder')]


def new_folder(suggested, prompt=input, output=print, avoid=(), refuse=(), made_later=None):
    """Section 1's last field: where the restore goes. Always a folder that does not exist
    yet, inside an existing folder (or `made_later`) and outside every backup tree in
    `avoid` (and every missing drive's folder in `refuse`): nothing there can be
    overwritten. With no suggestion (None), you type one. Nothing is made here."""
    path = Path(suggested) if suggested is not None else None
    while True:
        if path is None:
            path = typed_folder(prompt, output)
            if path is None:
                return None
        problem = folder_problem(path, avoid, refuse, made_later)
        if problem is not None:
            output(problem)
            path = None
            continue
        pick = folder_offered(path, prompt, output)
        if pick != 'other':
            return path if pick == 'use' else None
        path = None


def folder_offered(path, prompt, output):
    """The folder new_folder found, shown with the free space there: 'use', 'other' or None."""
    room = free_space(path)
    say(
        output,
        '\nWhere should the restored files go?',
        'They go into a new folder, so none of your current files is overwritten:',
        f'  {path}' + (f'  (free space on that drive: {room})' if room else ''),
    )
    return choose('Restore into this folder?', FOLDER_CHOICES, prompt, output)


# Inside a restore folder: the damaged copies a restore found, as they are on the backup
# (a photo or PDF with a few bad bytes often still opens in part). Never checked.
DAMAGED_AS_IS = 'damaged-as-is'
NOT_RESTORED = 'NOT-RESTORED.txt'


LEFT_OUT = SHARED['left_out']


def left_out(root):
    """The saved copies the weekly copy left off this (exFAT) USB drive, as its names can't
    be stored there (backup.rs note_left_out): they are on the HDD, never missing here."""
    try:
        value = json.loads((Path(root) / LEFT_OUT['file']).read_text())
        files = value.get('files') if value.get('format') == LEFT_OUT['format'] else None
    except (OSError, ValueError, AttributeError):
        return set()
    return (
        {key for key in files if isinstance(key, str) and valid_ledger_path(key)} if isinstance(files, list) else set()
    )


def retired_copies(root):
    """{path in the backup: why} for the saved copies accepted as lost in the repair menu
    (the ledger's "retired" part, written by neko_common.record_ledger)."""
    try:
        value = json.loads((Path(root) / LEDGER_NAME).read_text())
        retired = value.get('retired') if value.get('format') == 'neko-ledger-v1' else None
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(retired, dict):
        return {}
    return {
        key: row['why']
        for key, row in retired.items()
        if valid_ledger_path(key) and isinstance(row, dict) and isinstance(row.get('why'), str)
    }


def original_date(name, folder, changed):
    """Give the restored file `name` (in the open `folder`, or a path when None) the date
    its original was last changed (`changed`, ns; None: not noted, the file keeps the
    time of the restore). A drive that can't hold that date leaves the file as it is."""
    if changed is not None:
        with contextlib.suppress(OSError, OverflowError):
            os.utime(name, ns=(changed, changed), dir_fd=folder, follow_symlinks=False)


# The words of a restore's checked copies (Checked), each a whole sentence.
KEPT_OFF = {
    'one': (
        "{count} file ({examples}) is not on this USB backup drive, because its filesystem (exFAT) can't store its "
        "name. The photo copy on the media drive holds it: restore it from there."
    ),
    'other': (
        "{count} files (for example {examples}) are not on this USB backup drive, because its filesystem (exFAT) "
        "can't store their names. The photo copy on the media drive holds them: restore them from there."
    ),
}
UNVERIFIED = {
    'one': (
        '{count} file had no recorded checksum yet, so it could not be checked: the backup that copied it did '
        'not finish, or it was backed up before NekoServer saved checksums.'
    ),
    'other': (
        '{count} files had no recorded checksum yet, so they could not be checked: the backup that copied them '
        'did not finish, or they were backed up before NekoServer saved checksums.'
    ),
}
ACCEPTED_NOT_RESTORED = {
    'one': 'Not restored ({count} file): you accepted it as lost when fixing damaged backup copies.',
    'other': 'Not restored ({count} files): you accepted them as lost when fixing damaged backup copies.',
}
LEDGER_UNUSABLE = "This backup's checksum list could not be used, so no file was checked. {problem}"
OTHER_BACKUP = 'Get them from {other}, if it has them.'
FIX_LISTED = 'They are now listed for {fix}, which replaces them with a copy that still matches.'
FIX_OFFERED = '{fix} replaces damaged or missing copies with a copy that still matches.'
DAMAGED_KEPT = (
    'NekoServer saved the damaged copies as they are in {folder}. Some may still partly open; none of them was checked.'
)


class Checked:
    """Restores check every file against the backup tree's checksum ledger. A file the
    ledger has no checksum for yet is restored but counted as unverified. A file damaged
    on this backup, or missing from it, is not restored and is listed (the other backup
    may have it): one bad file never keeps all the good ones from coming back. A damaged
    copy is still kept, as it is, in the restore's damaged-as-is folder."""

    def __init__(self, ledger_root, other=None):
        self.root = Path(ledger_root) if ledger_root else None
        # Where else these files are backed up ("the HDD", "the USB drive"), if anywhere.
        self.other = other
        self.ledger_problem = None
        try:
            self.sums = read_ledger(self.root) if self.root else {}
        except RuntimeError as exc:
            # A checksum list the drive lost mid-write: the files are restored unchecked.
            self.sums, self.ledger_problem = {}, str(exc)
        # When each original was last changed, where the backup noted it: a restored file
        # gets that date back (a saved copy's own date is when the backup wrote it).
        # Immich files a photo without EXIF data under its file date.
        self.dates = ledger_dates(self.root) if self.root else {}
        self.lost = retired_copies(self.root) if self.root else {}
        # Photos the exFAT USB drive can't hold (names it can't store): safe on the HDD.
        self.left_out = left_out(self.root) if self.root else set()
        self.kept_off = []  # those of them a restore would have looked for
        # The restore folder, opened once (begin) and written only through that open
        # folder: its (device, inode) is checked again before every write (Destination).
        self.destination = None
        self.target = None
        self.verified = 0
        self.unverified = 0
        self.damaged = []
        self.missing = []
        self.uncertain = []
        self.accepted = []
        # Where what a restore finds is published for the repair option and the dashboard:
        # report(kind, {saved copy: recorded checksum}) -> True once written (note_findings).
        self.report = None
        # Whether what was found was handed to the repair option.
        self.reported = False
        # Called with each file's size once it is copied (the Restore page's progress).
        self.copied = None

    def publish(self, kind, copies):
        """Hand damaged or missing copies ({saved copy: checksum or None}) to the repair option."""
        if copies and self.report is not None and self.report(kind, copies):
            self.reported = True

    def begin(self, destination):
        """The new restore folder is made and opened; files are copied into it next."""
        destination.mkdir(mode=0o700)
        self.destination = destination
        self.target = Destination(destination)

    def restored(self):
        return self.verified + self.unverified + len(self.damaged)

    def keep_damaged(self, folder, name, relative):
        """Move a damaged copy just written as `name` in the open `folder` (at `relative` in
        the restore) into the damaged-as-is folder."""
        kept = self.target.folder((DAMAGED_AS_IS, *relative.parent.parts))
        try:
            os.rename(name, relative.name, src_dir_fd=folder, dst_dir_fd=kept)
        finally:
            os.close(kept)

    def copy(self, source, target, expected=None):
        """Copy one file, checked against `expected` (a list of the files you had names
        the content it means) or else the checksum list's entry for the file."""
        key = None
        if self.root:
            try:
                key = Path(source).relative_to(self.root).as_posix()
            except ValueError:
                key = None
        expected = expected or self.sums.get(key)
        try:
            self.write(source, target, expected, self.dates.get(key))
        except BackupDamaged:
            self.damaged.append(key or str(source))
            return
        if expected:
            self.verified += 1
        else:
            self.unverified += 1

    def write(self, source, target, expected, changed=None):
        """Copy `source` to `target` through the restore folder's open folder (copy_checked
        without a begun restore). Raises DestinationGone, with nothing written, once the
        restore folder is no longer the one opened. `changed`: when the original was last
        changed (ns), given to the restored file once its copy is checked."""
        if self.target is None:
            copy_checked(source, target, expected)
            original_date(target, None, changed)
            return
        relative = Path(target).relative_to(self.destination)
        self.target.check(self.restored())
        folder = self.target.folder(relative.parent.parts)
        try:
            with open(source, 'rb') as src:
                copy_checked_into(src, folder, relative.name, expected, source)
            original_date(relative.name, folder, changed)
        except BackupDamaged:
            self.keep_damaged(folder, relative.name, relative)
            raise
        finally:
            os.close(folder)

    def accepted_as_lost(self, key, copy):
        """Why a listed file (`key`, kept as `copy` beside it) was accepted as lost in the
        repair menu, or None."""
        return self.lost.get(key) or self.lost.get(key.rsplit('/', 1)[0] + '/' + copy)

    def require_present(self, sources):
        """The files the ledger lists under the folders being restored that are not on
        this backup any more (listed, and asked about, before anything is copied)."""
        if not self.root:
            return []
        missing = []
        for _, folder in sources:
            try:
                prefix = Path(folder).relative_to(self.root).as_posix() + '/'
            except ValueError:
                continue
            here = (
                {path.relative_to(self.root).as_posix() for path, _ in backup_files(folder)}
                if Path(folder).is_dir()
                else set()
            )
            missing += sorted(k for k in self.sums if k.startswith(prefix) and k not in here)
        return self.not_left_out(missing)

    def not_left_out(self, missing):
        """`missing` without the photos left off this USB drive on purpose (left_out): those
        are named apart (`kept_off`), never offered to the repair."""
        self.kept_off = sorted({*self.kept_off, *(k for k in missing if k in self.left_out)})
        return [k for k in missing if k not in self.left_out]

    def kept_off_note(self):
        """The review's note about the photos this USB drive can't hold, or None."""
        kept_off = self.kept_off
        if not kept_off:
            return None
        return counted(len(kept_off), KEPT_OFF, examples=listing(kept_off[:3]))

    def where_else(self):
        """What to do about files this backup can't give back."""
        fix = filled(FIX_LISTED if self.reported else FIX_OFFERED, fix=FIX_COPIES)
        return filled(OTHER_BACKUP, other=self.other) + ' ' + fix if self.other else fix

    def summary(self, destination=None):
        said = [filled('Checksums matched for {files}.', files=file_count(self.verified))]
        if self.unverified:
            said.append(counted(self.unverified, UNVERIFIED))
        if self.ledger_problem:
            said.append(filled(LEDGER_UNUSABLE, problem=self.ledger_problem))
        if self.uncertain:
            said.append(filled('Left out ({files}): {why}', files=file_count(len(self.uncertain)), why=UNCERTAIN_WHY))
        if self.accepted:
            said.append(counted(len(self.accepted), ACCEPTED_NOT_RESTORED))
        left = self.damaged + self.missing
        if left:
            said.append(
                filled(
                    'NOT restored ({files}): {damaged} damaged on this backup, {missing} no longer on it. {where}',
                    files=file_count(len(left)),
                    damaged=len(self.damaged),
                    missing=len(self.missing),
                    where=self.where_else(),
                )
            )
            if self.damaged and destination is not None:
                said.append(filled(DAMAGED_KEPT, folder=technical(str(Path(destination) / DAMAGED_AS_IS))))
        if (left or self.accepted) and destination is not None and self.write_list():
            said.append(filled('Their names are in {file}.', file=technical(str(Path(destination) / NOT_RESTORED))))
        return ' '.join(said)

    def write_list(self):
        """NOT-RESTORED.txt, written into the restore folder through its open folder; False
        when there is none or it is not the folder the restore began in any more."""
        if self.target is None or not self.target.same():
            return False
        fd = os.open(
            NOT_RESTORED,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=self.target.fd,
        )
        with os.fdopen(fd, 'w') as stream:
            stream.write(self.not_restored())
        return True

    def not_restored(self):
        return (
            ''.join(f'damaged: {k}\n' for k in self.damaged)
            + ''.join(f'missing: {k}\n' for k in self.missing)
            + ''.join(f'accepted as lost: {k} ({why})\n' for k, why in self.accepted)
        )


def every_file(sources):
    """[(folder name in the restore, backup folder, saved copy)]: every saved copy, every version."""
    return [
        (name, Path(source), path)
        for name, source in sources
        if Path(source).is_dir()
        for path, _ in backup_files(source)
    ]


def copy_new(sources, destination, checked=None, files=None):
    """Copy every file (every version) into a new destination. A missing or unreadable
    file, or one that fails its checksum, stops the restore. Returns file count. `files`:
    every_file(sources), when section 1 has looked them up already."""
    checked = checked or Checked(None)
    files = every_file(sources) if files is None else files
    ensure_room(destination.parent, sum(p.stat().st_size for _, _, p in files), RESTORE)
    checked.begin(destination)
    return copy_each(
        checked, destination, [(path, Path(name) / path.relative_to(source), None) for name, source, path in files]
    )


def copy_each(checked, destination, files):
    """Copy each (saved copy, path in the restore, checksum or None) into the begun
    restore; returns how many. A drive that fills up meanwhile is said as out_of_room,
    whichever versions were chosen, never as a bare "[Errno 28] No space left on device"."""
    for done, (path, target, expected) in enumerate(files):
        try:
            checked.copy(path, destination / target, expected)
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            raise RuntimeError(out_of_room(destination, done, len(files))) from None
        if checked.copied is not None:
            checked.copied(path.stat().st_size)
    return len(files)


def out_of_room(destination, done, total):
    """The drive filled up while the restore was copying (something else wrote to it, or
    the room checked at the start was taken meanwhile): what is there stays, and the
    way to go on is said."""
    return (
        f'the drive filled up after {done} of {total} files were copied to {destination}. Those files are '
        f'there as they are. Free space on that drive (or remove {destination}) and run the restore again, '
        'or restore into a folder on another drive.'
    )


# The weekly backup never overwrites: the first copy keeps the file's own name, and
# each later edit is kept beside it as name.neko-<UTC time the backup saw it>[-n].ext.
# So the dated copies are the NEWER versions.
# A name that ends in a dot ("notes.") keeps it: its versions are notes.neko-<date>. (an
# empty extension, not none).
VERSIONED = re.compile(r'^(?P<stem>.+)\.neko-(?P<stamp>\d{8}T\d{6}Z)(?:-(?P<n>\d+))?(?:\.(?P<ext>[^.]*))?$')


def own_name(match):
    """The name a dated version belongs to: its stem and its extension (an empty one
    kept: notes. stays notes.)."""
    return match['stem'] + ('' if match['ext'] is None else '.' + match['ext'])


class Versions:
    """What a backup folder establishes about its dated copies. A dated name is a version
    of another file only when the backup said so: it records which file each version
    belongs to, and the note naming a file's current copy names one of its versions.
    Anything else, a name that merely looks dated (report.neko-20250101T120000Z.txt saved
    in its own right) or an older version from a backup without that record, is restored
    as a file of its own: two files are never merged into one on a guess, so nothing is
    lost (at worst an older version comes back as an extra file)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.names = saved_names(folder)
        self.recorded = saved_versions(folder)

    def original(self, name, match):
        if name in self.recorded:
            return self.recorded[name]
        guess = self.names.get(match['stem']) or own_name(match)
        return guess if noted_latest(self.folder, guess) == name else None


def live_name(key, root=None):
    """Where the live original of a backup copy is: a dated version
    (photo.neko-20261020T010000Z.jpg) is an earlier state of photo.jpg. With `root` (the
    backup tree) its folder says so; without it, the name alone is taken."""
    path = Path(key)
    record = Versions(Path(root) / path.parent) if root is not None else None
    return str(path.with_name(version_of(path.name, record)[0]))


def version_of(name, record=None):
    """(the file's own name, sort key); the first copy (no date) sorts oldest. `record`:
    what the file's backup folder says about its versions (Versions)."""
    match = VERSIONED.match(name)
    if not match:
        return name, ('', 0)
    if record is None:
        original = own_name(match)
    else:
        original = record.original(name, match)
        if original is None:
            return name, ('', 0)
    return original, (match['stamp'], int(match['n'] or 0))


def readable(stamp):
    try:
        return (
            dt.datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc).astimezone().strftime(SHOWN)
        )
    except ValueError:
        return 'first backup'


def noted_latest(folder, original):
    """The saved copy the weekly backup last saw as current (from its note), or None.
    Old backups have no notes; then the newest date wins."""
    try:
        # The note holds the name exactly as the runtime wrote it (backup.rs mark_latest, no
        # newline): taken as it is, not trimmed, so a name that starts or ends with a space
        # stays itself and names the right version.
        name = (folder / latest_note(original)).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    return name if name and '/' not in name else None


def version_groups(sources):
    """{path in the restore: [(sort key, saved copy, the file's own name)]}: every saved
    copy of each file, its first copy and its dated versions together."""
    groups, names = {}, {}
    for name, source in sources:
        if not Path(source).is_dir():
            continue
        for path, _ in backup_files(source):
            if path.parent not in names:
                names[path.parent] = Versions(path.parent)
            original, key = version_of(path.name, names[path.parent])
            groups.setdefault(Path(name) / path.parent.relative_to(source) / original, []).append((key, path, original))
    return groups


def latest_versions(sources):
    """[(source file, path in the restore, date of that version, how many versions)]:
    the current version of every file, restored under the file's own name."""
    groups = version_groups(sources)
    chosen = []
    for target, found in groups.items():
        found.sort()
        key, path, original = found[-1]
        noted = noted_latest(path.parent, original) if len(found) > 1 else None
        for candidate in found:
            if candidate[1].name == noted:
                key, path, _ = candidate
        chosen.append((path, target, readable(key[0]) if key[0] else 'first backup', len(found)))
    return chosen


def copy_latest(sources, destination, output=print, checked=None, chosen=None):
    """Copy only the newest version of each file, under its own name. Shows the dates
    of files that had several versions, so you can see which one you get. `chosen`:
    latest_versions(sources), when section 1 has looked them up already."""
    checked = checked or Checked(None)
    chosen = latest_versions(sources) if chosen is None else chosen
    ensure_room(destination.parent, sum(p.stat().st_size for p, _, _, _ in chosen), RESTORE)
    checked.begin(destination)
    copy_each(checked, destination, [(path, target, None) for path, target, _, _ in chosen])
    several = [(t, when, n) for _, t, when, n in chosen if n > 1]
    if several:
        output(
            f'{file_count(len(several))} had more than one version. You get '
            + ('its newest one:' if len(several) == 1 else 'the newest of each:')
        )
        for target, when, count in sorted(several)[:10]:
            output(f'  {target}: version from {when} ({count} versions on the backup)')
        if len(several) > 10:
            output(f'  ... and {len(several) - 10} more')
    return len(chosen)


# Each weekly copy that finishes writes which files you had then (their path in the
# backup and the saved copy holding each one's content then), as
# .neko-inventory/<UTC time>.json.gz at the backup's root (runtime inventory.rs). In
# format v2 each entry also has that content's SHA-256 (v1 has none): a saved copy can be
# moved later (into neko-replaced, when a file became a folder) and a new file can take
# its old name, so the checksum, not the name, says which content the list meant.
INVENTORY_DIR = '.neko-inventory'
INVENTORY_NAME = re.compile(r'^(\d{8}T\d{6}Z)(?:-(\d{1,9}))?\.json\.gz$')
INVENTORY_LIMIT = 1 << 30  # unpacked; a list this big is not trusted


def inventories(root):
    """[(path, date)] of a backup's lists of the files you had, newest first."""
    folder = Path(root) / INVENTORY_DIR
    found = []
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.iterdir():
            match = INVENTORY_NAME.match(path.name)
            if match and path.is_file() and not path.is_symlink():
                found.append(((match[1], int(match[2] or 0)), path))
    return [(path, readable(key[0])) for key, path in sorted(found, reverse=True)]


LAST_RUN = 'last-run.json'  # which list stands for the newest run (runtime inventory.rs LAST_RUN)
STAMP = re.compile(r'^\d{8}T\d{6}Z$')


def last_run(root, listed):
    """(the date of the newest backup run, whether the newest list covers it) as that run's
    note says, or None for a backup with no note that can be read (an old one)."""
    note = Path(root) / INVENTORY_DIR / LAST_RUN
    try:
        value = json.loads(note.read_text()) if note.is_file() and not note.is_symlink() else None
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict) or value.get('format') != 'neko-last-run-v1':
        return None
    at = value.get('at')
    if not isinstance(at, str) or not STAMP.match(at):
        return None
    newest = listed[0][0].name if listed else None
    covered = newest is not None and value.get('state', 'complete') == 'complete' and value.get('list') == newest
    return readable(at), covered


def list_gap(root, listed):
    """The date of the newest backup run when the newest list does not cover it (that
    run was cut off part-way, or its list could not be written: its note still says
    "pending"), else None. An old backup with no note: its newest list is taken as its
    newest run."""
    date, covered = last_run(root, listed) or (None, True)
    return None if covered else date


def dated_by_last_run(root, listed):
    """`listed` with the newest list dated by the newest run it covers: a run that finds the
    files of the list before it writes no new one, and is the last backup all the same."""
    date, covered = last_run(root, listed) or (None, False)
    return [(listed[0][0], date), *listed[1:]] if covered else listed


INVENTORY_FORMATS = ('neko-inventory-v1', 'neko-inventory-v2')
SHA256 = re.compile(r'^[0-9a-f]{64}$')


def inventory_entry(value):
    """(saved copy's name, its SHA-256 or None for a v1 list) of one list entry, or None
    when the entry is not one NekoServer writes."""
    if isinstance(value, str):
        copy, sha = value, None
    elif isinstance(value, dict) and isinstance(value.get('sha256'), str) and SHA256.match(value['sha256']):
        copy, sha = value.get('copy'), value['sha256']
    else:
        return None
    if not isinstance(copy, str) or not valid_ledger_path(copy) or '/' in copy:
        return None
    return copy, sha


def read_inventory(path):
    """{path in the backup: (name of the saved copy beside it, its SHA-256 or None)}, or
    None when the list is missing, damaged or of an unknown kind (then nothing is
    restored from it). A v2 list's entries all have a checksum; a v1 list's have none."""
    try:
        with gzip.open(path, 'rb') as stream:
            raw = read_at_most(stream, INVENTORY_LIMIT)
        value = json.loads(raw) if len(raw) <= INVENTORY_LIMIT else None
    except (OSError, EOFError, ValueError, zlib.error):
        return None
    kind = value.get('format') if isinstance(value, dict) else None
    files = value.get('files') if kind in INVENTORY_FORMATS else None
    if not isinstance(files, dict):
        return None
    out = {}
    for key, raw in files.items():
        entry = inventory_entry(raw)
        if not valid_ledger_path(key) or entry is None or (entry[1] is None) != (kind == 'neko-inventory-v1'):
            return None
        out[key] = entry
    return out


def plain_file(root, key):
    """A regular file at `key` under `root`, reached without following any link."""
    path = Path(root)
    for part in key.split('/'):
        path = path / part
        if path.is_symlink():
            return False
    return path.is_file()


REPLACED = 'neko-replaced'  # <user>/neko-replaced/<when>/<path in files> (runtime backup.rs)


def replaced_since(key, sums):
    """A Nextcloud file (<user>/files/<path>) whose place was taken over by a folder, or
    one of whose folders was once a file: the backup moved what stood in the way into
    <user>/neko-replaced/<when>/, so a name in an old list may now hold other content."""
    user, _, rest = key.partition('/')
    if not rest.startswith('files/'):
        return False
    inside = rest[len('files/') :]
    aside = re.compile(re.escape(user) + '/' + REPLACED + r'/[^/]+/(.+)$')
    for saved in sums:
        moved = aside.match(saved)
        if moved and (moved[1] == inside or moved[1].startswith(inside + '/') or inside.startswith(moved[1] + '/')):
            return True
    return False


class Located:
    """Where the content a list names is now. With its checksum (v2 lists): the
    saved copy beside the file when it still holds that content, else any saved copy the
    checksum list records with that checksum (a copy moved into neko-replaced, say). Never
    a copy whose content differs, even under the same name."""

    def __init__(self, root, sums):
        self.root, self.sums = Path(root), sums
        self.by_sum = {}
        for key, sha in sums.items():
            self.by_sum.setdefault(sha, []).append(key)

    def holds(self, saved, sha):
        if not plain_file(self.root, saved):
            return False
        recorded = self.sums.get(saved)
        if recorded is not None:
            return recorded == sha
        try:
            return sha256_file(self.root / saved) == sha
        except OSError:
            return False

    def find(self, key, copy, sha):
        """The saved copy (a path in the backup) holding `sha`, or None."""
        saved = key.rsplit('/', 1)[0] + '/' + copy
        if self.holds(saved, sha):
            return saved
        # The same name first (the copy moved aside keeps it), then any other.
        others = sorted(self.by_sum.get(sha, []), key=lambda k: (k.rsplit('/', 1)[-1] != copy, k))
        return next((k for k in others if k != saved and plain_file(self.root, k)), None)


def listed_place(located, key, copy, sha):
    """Where one listed file's content is: a saved copy's path in the backup, None when no
    saved copy holds it, or UNCERTAIN (a list without checksums, and a file that changed
    between file and folder since)."""
    if sha is not None:
        return located.find(key, copy, sha)
    if replaced_since(key, located.sums):
        return UNCERTAIN
    saved = key.rsplit('/', 1)[0] + '/' + copy
    return saved if plain_file(located.root, saved) else None


UNCERTAIN = object()
UNCERTAIN_WHY = (
    'they became a folder (or a folder became a file) after that backup, and its list is from before '
    '0.39.7, which saved no checksums, so NekoServer can\'t tell which saved copy is theirs. "Everything ever '
    'saved" brings back every saved copy of them.'
)


def listed_versions(sources, root, files, sums=None):
    """([(saved copy, path in the restore, checksum or None)], [paths missing from the
    backup], [paths a list without checksums can't place]) for the files an inventory
    lists under the restored folders."""
    located = Located(root, sums or {})
    chosen, missing, uncertain = [], [], []
    for name, folder in sources:
        try:
            prefix = Path(folder).relative_to(root).as_posix() + '/'
        except ValueError:
            continue
        for key, (copy, sha) in sorted(files.items()):
            if not key.startswith(prefix):
                continue
            saved = listed_place(located, key, copy, sha)
            if saved is UNCERTAIN:
                uncertain.append(key)
            elif saved is None:
                missing.append(key)
            else:
                chosen.append((Path(root) / saved, Path(name) / key[len(prefix) :], sha))
    return chosen, missing, uncertain


def copy_listed(chosen, destination, checked):
    """Copy each listed file's saved copy under the file's own name, checked against the
    checksum the list recorded (when it has one)."""
    ensure_room(destination.parent, sum(p.stat().st_size for p, _, _ in chosen), RESTORE)
    checked.begin(destination)
    return copy_each(checked, destination, chosen)


NO_INVENTORY = (
    'This backup has no list yet of which files you had at each backup (it is written by each '
    'weekly backup since 0.39.6), so files you deleted or renamed come back too.'
)


def stale_list_options(listed, newest_run, output):
    """The choices when the newest backup has no list of its own: everything ever kept
    first (it has that backup's files), the older list named by its date."""
    output(
        f'\nThe newest backup ({newest_run}) did not finish: it was cut off half way (a power cut, a '
        'restart), or its list of the files you had then could not be written. So it has no such list. '
        f'The newest complete list is from {listed[0][1]} and leaves out every file backed up after it.'
    )
    return recommend_everything(listed)


def damaged_list_options(listed, output):
    """The choices when the newest backup's list is damaged (a power cut or a failing
    drive while it was written): said as damaged, not as an empty backup, with everything
    ever kept first, as it has that backup's files."""
    output(
        f'\nThe list of files of the newest backup ({listed[0][1]}) is damaged and cannot be read '
        '(a power cut or a drive error while it was written). Your files from that backup are still '
        'saved. Only the list of which files you had then is lost. The next weekly backup writes a new list.'
    )
    older = next(((path, date) for path, date in listed[1:] if read_inventory(path) is not None), None)
    options = recommend_everything(listed)[:1]
    if older:
        options.append(('older', f'As of {older[1]} (an older list: files backed up after it are left out)'))
    return options, older


def recommend_everything(listed):
    """Everything ever kept first, as it has the newest backup's files; then the newest list."""
    return [
        (
            'everything',
            (
                'Everything ever saved, also files you deleted or renamed (recommended: it has '
                'the newest backup\'s files)'
            ),
        ),
        ('last', f'As of {listed[0][1]} (an older list: files backed up after it are left out)'),
    ]


def restore_scope(listed, prompt, output, newest_run=None):
    """('as_of', inventory path, date) or ('everything', None, None); None to go back.
    `newest_run`: the date of a newer backup run that has no list (see list_gap)."""
    if not listed:
        output(NO_INVENTORY)
        return 'everything', None, None
    options, older, earlier = scopes(listed, newest_run, output)
    pick = choose('Which files?', options, prompt, output)
    return scope_picked(pick, listed, older, earlier, (prompt, output))


def scopes(listed, newest_run, output):
    """What "Which files?" offers for these lists: (its choices, the older list a damaged
    newest one points to, the last list with files when the newest names none). Asks nothing."""
    damaged = not newest_run and read_inventory(listed[0][0]) is None
    earlier = newest_with_files(listed) if not (newest_run or damaged) else None
    options, older = scope_options(listed, newest_run, damaged, earlier, output)
    if len(listed) > 1:
        options.append(('date', 'As of an earlier backup: choose the date'))
    if not (newest_run or damaged):
        options.append(('everything', 'Everything ever saved, also files you deleted or renamed'))
    return options, older, earlier


def scope_options(listed, newest_run, damaged, earlier, output):
    """(the first choices of "Which files?", the older list a damaged newest one points to):
    for a backup run with no list of its own, a damaged list, a last backup that lists no
    files (`earlier`: the last one that does), or the usual last backup."""
    if newest_run:
        return stale_list_options(listed, newest_run, output), None
    if damaged:
        return damaged_list_options(listed, output)
    if earlier:
        output(
            f'The last backup ({listed[0][1]}) lists no files: the folder was empty then, as after a new '
            f'drive. The last backup that lists files is the one of {earlier[1]}.'
        )
        return [
            ('earlier', recommended(f'As of the backup of {earlier[1]}: the last one that lists files')),
            ('last', f'As of the last backup ({listed[0][1]}): nothing, as it lists no files'),
        ], None
    return [('last', recommended(f'As of the last backup ({listed[0][1]}): only the files you had then'))], None


def scope_picked(pick, listed, older, earlier, asking):
    """restore_scope's answer for the choice made (`asking`: prompt, output, for the date)."""
    prompt, output = asking
    if pick == 'older' and older:
        return 'as_of', older[0], older[1]
    if pick == 'date':
        path = choose('As of which backup?', listed[1:], prompt, output)
        return None if path is None else ('as_of', path, dict(listed)[path])
    if pick == 'last':
        return 'as_of', listed[0][0], listed[0][1]
    if pick == 'earlier' and earlier:
        return 'as_of', earlier[0], earlier[1]
    return None if pick is None else ('everything', None, None)


def newest_with_files(listed):
    """The newest list that names any file, when the newest of all names none (the files
    folder was empty at that backup: a new HDD, say, before anything was put back);
    (path, date), else None."""
    if read_inventory(listed[0][0]):
        return None
    return next(((path, date) for path, date in listed[1:] if read_inventory(path)), None)


COPYING = 'Copying... this can take a while for a big backup.'
# Where a restored password list goes unless another folder is named: root's own home,
# which only root can open (the restore runs as root).
PASSWORDS_HOME = Path('/root')
# What the recovery menu calls the repair of backup copies (DRIVE_MENU), where a message names it.
FIX_COPIES = f'"{FIX_NAME}" (in the recovery menu, under "{DRIVE_SECTION}")'


def recorded_copy(key, copy, sha, sums):
    """(the saved copy, its recorded checksum) of a listed file (`key`, kept as `copy`
    beside it, with the list's checksum `sha` or None) that is missing from the backup;
    (None, None) when no saved copy is known to have held it (its name holds other
    content now, and no other saved copy has that checksum)."""
    saved = key.rsplit('/', 1)[0] + '/' + copy
    if sha is None:
        return saved, sums.get(saved)
    if sums.get(saved) not in (None, sha):
        saved = next((k for k in sorted(sums) if sums[k] == sha), None)
    return (saved, sha) if saved else (None, None)


def missing_copies(missing, files_listed, sums):
    """{saved copy: recorded checksum} for the listed files missing from the backup."""
    pairs = (recorded_copy(key, *files_listed[key], sums) for key in missing)
    return {copy: sha for copy, sha in pairs if copy is not None}


# Why a saved copy was accepted as lost, as accept_lost writes it into the backup ledgers
# ("retired") and every release reads it back (lost_note, accepted_check): a format kept on
# the backup drives, never reworded or translated (tests pin it).
LOST_MISSING = 'missing'
LOST_DAMAGED = 'damaged; kept in ' + QUARANTINE + '/{aside}'
ACCEPTED = ', accepted as lost in the recovery menu'  # how accept_lost ends its reason
KEPT_ASIDE = re.compile(r'kept in ' + re.escape(QUARANTINE) + r'/([0-9TZ]+)')


def lost_note(root, key, why):
    """What became of a saved copy accepted as lost: where its damaged copy still is."""
    aside = KEPT_ASIDE.search(why)
    if aside is None:
        return 'it was already missing'
    return f'its damaged copy is still on the backup, as it is: {Path(root) / QUARANTINE / aside[1] / key}'


# The files a restore leaves out because they were accepted as lost, with the first of them.
ACCEPTED_NAMED = {
    'one': 'Not restored, as you accepted it as lost when fixing damaged backup copies: {count} file ({file}: {why}).',
    'other': (
        'Not restored, as you accepted them as lost when fixing damaged backup copies: {count} files (for '
        'example {file}: {why}).'
    ),
}


def accepted_check(missing, checked, files_listed, output):
    """Take the files accepted as lost in the repair menu out of `missing`: they were
    given up on purpose, so they are named, not asked about as new damage."""
    accepted, rest = [], []
    for key in missing:
        copy = files_listed[key][0]
        why = checked.accepted_as_lost(key, copy)
        if why is None:
            rest.append(key)
        else:
            saved = key.rsplit('/', 1)[0] + '/' + copy
            accepted.append((key, why.removesuffix(ACCEPTED) + '; ' + lost_note(checked.root, saved, why)))
    if accepted:
        output(counted(len(accepted), ACCEPTED_NAMED, file=technical(accepted[0][0]), why=accepted[0][1]))
    checked.accepted = accepted
    return rest


VERSION_CHOICES = [
    ('latest', recommended('Only the newest version of each file')),
    ('all', 'Every version of each file, the older ones too (takes longer and needs more room)'),
]


# What the review says about files this backup lost, and what to do when it was not approved.
MISSING_HERE = {
    'one': (
        '{count} file that was backed up and checked before is not on this backup any more ({examples}), so it '
        'cannot come back from it.'
    ),
    'other': (
        '{count} files that were backed up and checked before are not on this backup any more (for example '
        '{examples}), so they cannot come back from it.'
    ),
}
MISSING_ELSEWHERE = {'one': 'It may still be on {other}.', 'other': 'They may still be on {other}.'}
NOT_RESTORED_USE_OTHER = 'Nothing was restored. For the missing files, use {other} instead, or choose {fix}.'
NOT_RESTORED_FIX = 'Nothing was restored. For the missing files, choose {fix}.'


class Files:
    """What section 1 settled about a restore of files (photos, Nextcloud files): which
    files, in which versions, and what this backup can no longer give back. Looking only:
    nothing is copied before `copy`, which section 2's approval comes before."""

    def __init__(self, sources, checked):
        self.sources, self.checked = sources, checked
        self.date = None  # the backup whose list of files is restored ("as of"), else None
        self.latest = True  # only the newest version of each file
        self.picked = []  # what is copied, as the copying function for this choice takes it
        self.lost = {}  # {saved copy: recorded checksum} missing from this backup, for the repair
        self.notes = []  # what was left out on purpose, said in the review
        self.wanted = None  # only this file or folder (its path in the restore), else all of them

    def wants(self, target):
        """`target` (a path in the restore) is the wanted file, or in the wanted folder."""
        return self.wanted is None or target == self.wanted or self.wanted in target.parents

    def wants_key(self, key):
        """The same for a file's path in the backup."""
        if self.wanted is None:
            return True
        for name, folder in self.sources:
            prefix = Path(folder).relative_to(self.checked.root).as_posix() + '/'
            if key.startswith(prefix):
                return self.wants(Path(name) / key[len(prefix) :])
        return False

    def as_of(self, inventory, output):
        """Only the files a backup's list names, each as it was then. False: the list is unusable."""
        path, self.date = inventory
        files = read_inventory(path)
        if files is None:
            output(
                f'The list of files from {self.date} could not be read, so everything ever saved is offered instead.'
            )
            self.date = None
            return False
        files = {key: entry for key, entry in files.items() if self.wants_key(key)}
        checked = self.checked
        self.picked, missing, checked.uncertain = listed_versions(self.sources, checked.root, files, checked.sums)
        if checked.uncertain:
            self.notes.append(
                filled(
                    'Left out ({files}, for example {some}): {why}',
                    files=file_count(len(checked.uncertain)),
                    some=listing(checked.uncertain[:5]),
                    why=UNCERTAIN_WHY,
                )
            )
        checked.missing = accepted_check(checked.not_left_out(missing), checked, files, self.notes.append)
        self.lost = missing_copies(checked.missing, files, checked.sums)
        self.notes += [checked.kept_off_note()] if checked.kept_off_note() else []
        return True

    def everything(self, latest):
        """Every file this backup ever kept: the newest version of each, or every version."""
        checked = self.checked
        checked.missing = [key for key in checked.require_present(self.sources) if self.wants_key(key)]
        checked.kept_off = [key for key in checked.kept_off if self.wants_key(key)]
        self.lost = {key: checked.sums[key] for key in checked.missing}
        self.notes += [checked.kept_off_note()] if checked.kept_off_note() else []
        self.latest = latest
        if latest:
            self.picked = [row for row in latest_versions(self.sources) if self.wants(row[1])]
        else:
            self.picked = every_file(self.sources)

    def copies(self):
        """The saved copies that will be read."""
        if self.date is not None or self.latest:
            return [row[0] for row in self.picked]
        return [path for _, _, path in self.picked]

    def size(self):
        return sum(path.stat().st_size for path in self.copies())

    def which(self):
        """The files that come back, in words, for the review."""
        count = file_count(len(self.picked))
        if self.date is not None:
            return filled(
                'the {count} you had at the backup of {date}, each as it was then', count=count, date=self.date
            )
        if self.latest:
            return filled(
                'everything this backup ever saved, also files you deleted or renamed, in the newest version of each '
                '({count})',
                count=count,
            )
        return filled('everything this backup ever saved, with every older version of each file ({count})', count=count)

    def missing(self):
        """What this backup lost, for the review: said before the approval, never asked apart."""
        missing, other = self.checked.missing, self.checked.other
        if not missing:
            return None
        said = counted(len(missing), MISSING_HERE, examples=listing(missing[:5]))
        return said + ' ' + counted(len(missing), MISSING_ELSEWHERE, other=other) if other else said

    def not_restored(self):
        """What to do next when the review was not approved."""
        if not self.checked.missing:
            return NOTHING_RESTORED
        other = self.checked.other
        return filled(NOT_RESTORED_USE_OTHER if other else NOT_RESTORED_FIX, other=other, fix=FIX_COPIES)

    def copy(self, target, output):
        """The copying itself, after the approval. Returns how many files came back whole."""
        with part_way(target, output):
            return self.copy_all(target, output)

    def copy_all(self, target, output):
        checked = self.checked
        if self.date is not None:
            output(
                filled(
                    'Restoring the {count} you had at the backup of {date}. {copying}',
                    count=file_count(len(self.picked)),
                    date=self.date,
                    copying=COPYING,
                )
            )
            count = copy_listed(self.picked, target, checked)
        else:
            output(COPYING)
            copier = copy_latest if self.latest else copy_new
            arguments = (output, checked, self.picked) if self.latest else (checked, self.picked)
            count = copier(self.sources, target, *arguments)
        return count - len(checked.damaged)


def files_of(sources, ledger_root=None, other=None, report=None):
    """The files of a backup, nothing chosen yet (Files). Every file will be checked against
    the checksum ledger at `ledger_root`; `other`: where else these files are backed up, if
    anywhere; `report`: where damaged and missing copies are published for the repair
    option (Checked.report)."""
    checked = Checked(ledger_root, other)
    checked.report = report
    return Files(sources, checked)


def backup_lists(ledger_root):
    """(a backup's dated lists of the files you had, newest first; the date of a newer run
    that has no list, or None)."""
    listed = dated_by_last_run(ledger_root, inventories(ledger_root))
    return listed, list_gap(ledger_root, listed)


def choose_files(chosen, prompt, output):
    """Section 1 for files (`chosen`: files_of): the files you had at a backup (when the
    backup lists them; recommended), else everything ever kept, in its newest version or in
    every version. Returns the choice, or None when you went back. Nothing is written."""
    ledger_root = chosen.checked.root
    listed, newest_run = backup_lists(ledger_root) if ledger_root else ([], None)
    scope = restore_scope(listed, prompt, output, newest_run)
    if scope is None:
        return None
    if scope[0] == 'as_of' and chosen.as_of(scope[1:], output):
        return chosen
    versions = choose('Which versions of each file?', VERSION_CHOICES, prompt, output)
    if versions is None:
        return None
    chosen.everything(versions == 'latest')
    return chosen


# A restore not approved: nothing was copied (the backup drive opened to look at it is closed again).
NOTHING_RESTORED = 'Nothing was restored.'


def review(rows, prompt, output):
    """Section 2: everything section 1 settled, shown once, then the one approval. `rows`:
    [(what the line is about, its words)]. True only for a typed yes: Enter alone asks
    again. Nothing has been written when this is asked."""
    output('\nReview this restore')
    for label, text in rows:
        output(f'  {label + ":":<14}{text}')
    return asked('restore_approve', prompt, output)


# The review's last lines for a restore that stops no app.
APPS_KEEP_RUNNING = ('Apps', 'none is stopped. They keep running during the restore.')
# A USB copy opens with the password of the server that made it: on a rebuilt server that is
# the old one, not the one its new setup chose.
USB_COPY_PASSWORD = (
    'it asks for the backup password of the server that made this backup, the one chosen in its setup. '
    'On a rebuilt server, that is the old password, not a new one chosen since'
)


def files_rows(what, source, chosen, target, untouched):
    """The review of a restore of files, line by line. `untouched`: the live files that stay
    as they are. A restore with no room where it goes stops here."""
    size = chosen.size()
    ensure_room(standing_folder(target), size, RESTORE)
    return [
        ('Restore', what),
        ('From', source),
        (WHICH_FILES, chosen.which()),
        ('Size', f'{size_words(size)} (free space where it goes: {free_space(target)})'),
        ('Into', f'{target} (a new folder)'),
        *([('Missing', chosen.missing())] if chosen.missing() else []),
        *(('Note', note) for note in chosen.notes),
        ('Overwritten', f'nothing. {untouched}'),
        APPS_KEEP_RUNNING,
    ]


def files_approved(config, rows, chosen, target, prompt, output):
    """Section 2 for a restore of files (`rows`: files_rows); True once approved. What this
    backup lost is listed for the repair option whatever the answer (after it: nothing is
    written before)."""
    approved = review(rows, prompt, output)
    chosen.checked.publish(MISSING, chosen.lost)
    if not approved:
        output(chosen.not_restored())
        return False
    make_home(config, target)
    return True


VERSIONS_EXPLAINED = (
    'Every version was copied. A file\'s own name is its FIRST backed-up version. '
    'Copies named ".neko-<date>" are LATER edits, saved on the date in the name. '
    'An edit can be undone later, so the latest date is not always the current '
    'file: "newest only" restores the one the backup last saw.'
)


def restore_home(config):
    """The HDD folder that holds restores (made by `restored`, once a restore is approved)."""
    return Path(config['media_mount']) / 'restored'


def restored(config):
    """The HDD folder that holds restores, created privately on first use."""
    folder = restore_home(config)
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def make_home(config, target):
    """After the approval: the HDD's restore folder is made, when the restore goes into it."""
    if Path(target).parent == restore_home(config):
        restored(config)


def hdd_ready(config):
    """The HDD is mounted where the settings say, and it is the drive they name. When it
    has failed or is unplugged, its folder is a plain one on the system disk."""
    return identity_matches(Path(config['media_mount']), config.get('storage', {}).get('media_hdd', {}))


HDD_MISSING = (
    'Your server cannot open the media drive at {mount}. It may be unplugged, or another drive may be there. '
    'The usual restore folder there would then be on the system drive and could fill it up. Plug in the media '
    'drive (or restart) and try again, or type a folder on another drive with enough room.'
)


def restore_target(config, name, prompt, output, usb=None):
    """A NEW folder for a restore: suggested in the HDD's restore folder, but only while
    the HDD is mounted and is the right drive (never on the system disk under its empty
    folder); otherwise you type one on another drive. Nothing is made yet (make_home)."""
    avoid = backup_trees(config, usb)
    if hdd_ready(config):
        home = restore_home(config)
        return new_folder(unused(home / name), prompt, output, avoid, made_later=home)
    output(HDD_MISSING.format(mount=config['media_mount']))
    return new_folder(None, prompt, output, avoid, refuse=(Path(config['media_mount']),))


def stamp():
    return dt.datetime.now().strftime('%Y%m%d-%H%M%S')


def unused(path):
    """`path`, or path-2, path-3... when it exists already: a restore made again soon
    after (one file was missing, say) is offered a folder of its own, not a refusal."""
    path = candidate = Path(path)
    number = 1
    while os.path.lexists(candidate):  # False when it can't be looked at: new_folder then says so
        number += 1
        candidate = path.with_name(f'{path.name}-{number}')
    return candidate


def nas_disk_of(device, run=subprocess.run):
    """The WWN of the disk under `device` (lsblk, from the device down to its disk), or ''."""
    shown = run(
        ['lsblk', '-n', '-s', '-o', 'TYPE,WWN', str(device)], capture_output=True, text=True, timeout=30, check=False
    )
    for line in (shown.stdout or '').splitlines():
        kind, _, wwn = line.strip().partition(' ')
        if kind == 'disk':
            return wwn.strip()
    return ''


class Usb:
    """Mount the backup USB drive (read-only unless `writable`), if it is not mounted."""

    def __init__(self, config, writable=False):
        self.writable = writable
        self.mount = Path(config.get('external_backup_mount', '/mnt/nekoserver-photos'))
        photos = config.get('photos', {})
        self.uuid = photos.get('external_backup_uuid', '')
        self.fstype = photos.get('external_backup_fstype', 'ext4')
        # On a NAS: the NAS disk setup chose (photo_backup.same_nas_disk), as the weekly copy checks.
        self.wwn = (photos.get('external_backup_network') or {}).get('wwn')
        # A folder the NAS shares over NFS (nfs_exports.py): its address, else None.
        self.export = nfs_exports.export_of({'network': photos.get('external_backup_network')})
        self.mounted_here = False
        self.lock = None

    def __enter__(self):
        if not self.uuid:
            return None
        # Never share the drive with a running weekly backup: it unmounts when done.
        fd = os.open(USB_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise RuntimeError(
                'the weekly USB copy is using the USB backup drive right now. '
                'Try again when it has finished (usually within an hour)'
            ) from None
        self.lock = fd
        try:
            return self.open()
        except BaseException:
            # A refused or failed open still unmounts what it mounted and frees the drive.
            self.__exit__()
            raise

    def same_nas_disk(self, device):
        """On a NAS: `device` (the one about to be mounted, or the one mounted) is on the NAS
        disk setup chose (its WWN), never a restored or copied LUN with the same filesystem
        UUID. The device itself is looked at, not the UUID's link: with two LUNs of one
        UUID, that link names only one of them."""
        if self.wwn and nas_disk_of(device) != self.wwn:
            raise RuntimeError(
                'the USB backup drive has its UUID but is on another NAS disk than setup chose (most likely a '
                'restored or copied LUN). Run  sudo bash install.sh  to choose which one to use'
            )

    def open_shared_folder(self):
        """The backup drive is a folder the NAS shares: mounted by its address when it is
        not (read-only unless `writable`), and used only when what is mounted there is
        that folder. None when the NAS does not answer."""
        if findmnt('TARGET', self.mount) is None:
            self.mount.mkdir(parents=True, exist_ok=True)
            options = nfs_exports.options(self.fstype) + (',rw' if self.writable else ',ro')
            mounted = subprocess.run(
                ['mount', '-t', 'nfs', '-o', options, self.export, str(self.mount)],
                capture_output=True,
                timeout=120,
                check=False,
            )
            if mounted.returncode != 0:
                return None
            self.mounted_here = True
        return self.mount if mounted_identity(self.mount) == (self.uuid, self.fstype, '') else None

    def open(self):
        if self.export:
            return self.open_shared_folder()
        try:
            listed = subprocess.run(
                ['findmnt', '-n', '--mountpoint', str(self.mount)], capture_output=True, check=False, timeout=30
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                filled(
                    'this server did not say within 30 seconds whether the USB backup drive is open at {folder}. Check that the '
                    'drive is plugged in, then try again',
                    folder=technical(str(self.mount)),
                )
            ) from None
        if listed.returncode != 0:
            link = Path('/dev/disk/by-uuid') / self.uuid
            if not link.exists():
                return None
            device = os.path.realpath(link)
            self.same_nas_disk(device)  # before it is mounted: the very device mounted next
            self.mount.mkdir(parents=True, exist_ok=True)
            if (
                subprocess.run(
                    usb_mount_command(self.fstype, self.writable, device, self.mount),
                    capture_output=True,
                    timeout=60,
                    check=False,
                ).returncode
                != 0
            ):
                return None
            self.mounted_here = True
        found = (findmnt('UUID,OPTIONS,SOURCE', self.mount) or '').split()
        if len(found) != 3 or found[0].lower() != self.uuid.lower():
            return None
        # Mounted already (by the weekly copy, by hand): the device mounted there is checked
        # all the same, as a copied LUN may be the one mounted.
        self.same_nas_disk(found[2].partition('[')[0])
        if not private_mount_options(found[1], self.fstype):
            raise RuntimeError(
                filled(
                    'the USB backup drive is open in a way that lets other accounts on this server read it. Close it '
                    '(sudo umount {folder}) and try again. NekoServer then opens it privately',
                    folder=technical(str(self.mount)),
                )
            )
        return self.mount

    def __exit__(self, *exc):
        try:
            if self.mounted_here:
                self.mounted_here = False
                subprocess.run(['umount', str(self.mount)], capture_output=True, timeout=60, check=False)
        finally:
            if self.lock is not None:
                os.close(self.lock)
                self.lock = None


def tool(name, *args):
    """Run one of NekoServer's restore tools; True on success."""
    return subprocess.run([sys.executable, str(ROOT / name), *args], check=False).returncode == 0


PART_WAY = (
    '\nThe restore stopped half way, so {target} holds only part of it. Delete that folder '
    '(sudo rm -r "{target}") and run the restore again. It goes into a new folder. Nothing else was changed.'
)


INCOMPLETE = '-INCOMPLETE.txt'


def incomplete_mark(target):
    """The file beside a restore's folder that says it is not finished. Beside it, not in
    it: the restore tools make their folder themselves and refuse one that exists."""
    return Path(target).with_name(Path(target).name + INCOMPLETE)


@contextlib.contextmanager
def part_way(target, output):
    """Around a restore's writing: stopped there (Ctrl+C, a closed terminal), the folder it
    was writing is named as incomplete, so a folder with only some of the files never
    reads as a finished restore. Killed or cut off by a power cut, nothing can be said
    then: the mark written first stays, and the next menu run names the folder."""
    mark = incomplete_mark(target)
    try:
        mark.write_text(PART_WAY.format(target=target).strip() + '\n')
    except OSError:
        pass  # no mark: the restore itself is not stopped for it
    finished = False
    try:
        yield
        finished = True
    except KeyboardInterrupt:
        if os.path.lexists(target):
            output(PART_WAY.format(target=target))
        raise
    finally:
        # Only a restore that ran to its end loses the mark; one stopped by anything
        # (Ctrl+C, an error, the menu closed) is not finished, and keeps it.
        if finished:
            mark.unlink(missing_ok=True)


def incomplete_folders(home):
    """Every folder in `home` that a restore left marked as incomplete (killed, a power
    cut). Nothing is deleted but a mark whose folder is gone already."""
    try:
        marks = sorted(Path(home).glob('*' + INCOMPLETE))
    except OSError:
        return []
    found = []
    for mark in marks:
        folder = mark.with_name(mark.name[: -len(INCOMPLETE)])
        if os.path.lexists(folder):
            found.append(folder)
        else:
            mark.unlink(missing_ok=True)
    return found


def name_incomplete(config, output):
    """When the menu starts: every folder under restored/ that is incomplete is named, with
    the words Ctrl+C says."""
    for folder in incomplete_folders(restore_home(config)):
        output(PART_WAY.format(target=folder))


@contextlib.contextmanager
def usb_if_free(config, output):
    """The USB drive (as Usb opens it), or None, said, when it can't be opened now: the
    weekly copy holds it, or it is refused. For a restore that has the HDD's backup too,
    which then goes on with that: the weekly copy can hold the drive for hours, and the
    HDD's backup needs no USB drive. Only opening the drive is caught: the restore's own
    failure (a mistyped backup password, say) is never taken for the drive's."""
    with contextlib.ExitStack() as held:
        try:
            usb = held.enter_context(Usb(config))
        except RuntimeError as exc:
            output(f'The USB backup drive is not looked at: {without_stop(exc)}.')
            usb = None
        yield usb


# A photo backup's folder that is there with no photo in it (a new drive, say): said, and not
# offered as a place to restore from.
NO_PHOTOS_IN = {
    'hdd': 'The media drive holds no photo backup: there are no photos in {folder}.',
    'usb': 'The USB backup drive holds no photo backup: there are no photos in {folder}.',
}
LOOKED_IN = 5000  # folders looked in for a first file, at most


def holds_a_file(folders):
    """One of these folders holds a file, in it or below. It stops at the first one found; a tree
    of more than LOOKED_IN folders without a file in them is taken to hold some."""
    left = [Path(folder) for folder in folders]
    for _ in range(LOOKED_IN):
        if not left:
            return False
        try:
            with os.scandir(left.pop()) as entries:
                for entry in entries:
                    if entry.is_file(follow_symlinks=False):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        left.append(Path(entry.path))
        except (NotADirectoryError, FileNotFoundError):
            continue
        except OSError:
            return True  # one that can't be read is not called empty
    return True


def holds_photos(base):
    """A photo backup at `base` holds a photo: under the folders a restore takes them from."""
    return holds_a_file(base / name for name in ('upload', 'library', REPLACED))


def photo_backups(places, found, output):
    """The photo backups that hold photos, as choices: (name, its words in `places`). `found`:
    each one's folder, or None. One that is there without photos is said."""
    sources = []
    for name, folder in found.items():
        if folder and holds_photos(folder):
            sources.append((name, places[name]))
        elif folder:
            output(filled(NO_PHOTOS_IN[name], folder=technical(folder)))
    return sources


def photo_archive(config):
    """The photo copy's folder on the media drive."""
    return Path(config['media_mount']) / config.get('photos', {}).get('archive_dir', ARCHIVE_DIR)


def photo_places(config, usb):
    """Where photos are backed up: ({name: its words}, {name: its folder, or None})."""
    archive = photo_archive(config)
    places = {
        'hdd': f'The media drive: the photo copy in {archive}',
        'usb': f'The USB backup drive: the weekly USB copy in {usb}',
    }
    return places, {'hdd': archive if archive.is_dir() else None, 'usb': usb}


def photo_files(config, where, base):
    """The photos of the backup at `base` (`where`: hdd or usb), nothing chosen yet (Files)."""
    sources = [('upload', base / 'upload'), ('library', base / 'library')]
    # What a file that became a folder (or back) replaced, kept at the archive's top.
    if (base / REPLACED).is_dir() and not (base / REPLACED).is_symlink():
        sources.append((REPLACED_FOLDER, base / REPLACED))
    return files_of(
        sources,
        ledger_root=base,
        other='the USB backup drive' if where == 'hdd' else 'the media drive',
        report=functools.partial(note_findings, config, 'archive' if where == 'hdd' else 'usb_photos'),
    )


def photos_untouched(config):
    """The review's words for the photos that stay as they are."""
    return f'Your Immich library ({photo_library(config)}) stays as it is.'


def restore_photos(config, prompt, output):
    with usb_if_free(config, output) as usb:
        places, found = photo_places(config, usb)
        sources = photo_backups(places, found, output)
        if not sources:
            output(
                'No photo backup was found on the media drive or the USB backup drive. Is the USB backup drive plugged in?'
            )
            return
        where = choose('Which backup of your photos?', sources, prompt, output)
        if where is None:
            return
        chosen = choose_files(photo_files(config, where, found[where]), prompt, output)
        target = restore_target(config, f'photos-{stamp()}', prompt, output, usb) if chosen else None
        if target is None:
            output(NOTHING_RESTORED)
            return
        rows = files_rows(MENU[0][1], places[where], chosen, target, photos_untouched(config))
        if not files_approved(config, rows, chosen, target, prompt, output):
            return
        count, latest, checked = chosen.copy(target, output), chosen.latest, chosen.checked
        report_restore(checked, target, output)
    say(
        output,
        f'\nDone: {file_count(count)} copied to {target}',
        *(() if latest else (VERSIONS_EXPLAINED,)),
        *handed_over(config, target, checked),
        'To get them back into Immich: open Immich in a browser, click "Upload" and choose',
        'files from that folder (for thousands of files, the Immich command-line uploader is',
        'faster: see https://immich.app/docs/features/command-line-interface).',
        # Every person's photos come back together; uploaded with the administrator's
        # login, a family member's photos would land in the administrator's library.
        *PHOTOS_OF_EACH_PERSON,
        f'Your current Immich library ({photo_library(config)}) was not touched.',
        'Rebuilding Immich after losing its drive (RECOVERY.md, "Rebuild Immich from the',
        'USB drive")? Then put both folders into the library Immich uses instead:',
        f'  sudo cp -a -n {shlex.quote(str(target / "upload"))} {shlex.quote(str(target / "library"))} '
        f'{shlex.quote(str(photo_library(config)))}/',
        "Then run  sudo bash install.sh  again: it makes Immich's other folders (thumbnails,",
        'converted videos) on that drive, which Immich needs to start.',
    )


PHOTOS_OF_EACH_PERSON = (
    'Each person in Immich has a folder of their own in it (in upload and in library),',
    'named with their Immich user ID. In Immich, open Administration, Users, then the person:',
    'the ID is the end of the page\'s address. Upload a person\'s photos signed in to Immich',
    'with THEIR login: uploaded with yours, they go into your library, not theirs.',
)


def report_restore(checked, target, output):
    """Damage a restore found goes where the checks put theirs (so the repair option and
    the dashboard see it; missing copies went there before the copying began), then the
    restore's summary is said."""
    checked.publish(DAMAGED, {key: checked.sums.get(key) for key in checked.damaged})
    output(checked.summary(target))


# What the checksum checks found (written by the runtime, backup.rs save_integrity).
INTEGRITY_REPORT = 'reports/integrity.json'
INTEGRITY_FORMAT = 'neko-integrity-v1'
DAMAGED = 'damaged'
MISSING = 'missing'


def ssd_ready(config):
    """The SSD is mounted where the settings say, and it is the drive they name."""
    return identity_matches(Path(config['data_mount']), config.get('storage', {}).get('data_ssd', {}))


def holder_ready(config, what):
    """The drive that holds `what` (photos, cloud: neko_common.files_root) is mounted where
    the settings say, and is the drive they name."""
    return ssd_ready(config) if location(config, what) == 'ssd' else hdd_ready(config)


def note_findings(config, section, kind, copies):
    """Add the damaged or missing copies (`kind`) a restore found ({saved copy: its
    recorded checksum or None}) to reports/integrity.json under `section` (the backup
    tree's checks: archive, usb_photos, usb_nextcloud), as a quick check adds what it
    finds: the repair option works from that list, and the dashboard shows it. Their
    checksums are kept beside the list ("checksums"), for a copy no ledger records. The
    next full check of that tree replaces the list. True once written."""
    path = Path(config['data_mount']) / INTEGRITY_REPORT
    if not ssd_ready(config) or not path.parent.is_dir():
        return False
    try:
        value = json.loads(path.read_text()) if path.exists() else {'format': INTEGRITY_FORMAT, 'sections': {}}
    except (OSError, ValueError):
        return False  # never written over: the runtime may be the one that can read it
    sections = value.get('sections') if isinstance(value, dict) and value.get('format') == INTEGRITY_FORMAT else None
    if not isinstance(sections, dict):
        return False
    entry = sections.get(section)
    if not isinstance(entry, dict):
        entry = sections[section] = {}
    rows = [k for k in entry.get(kind, []) if isinstance(k, str)]
    added = sorted({k for k in copies if valid_ledger_path(k)} - set(rows))
    entry[kind] = rows + added
    counts = entry.setdefault('counts', {})
    counts[kind] = max(counts.get(kind, 0), len(rows)) + len(added)
    sums = entry[CHECKSUMS] if isinstance(entry.get(CHECKSUMS), dict) else {}
    sums.update(
        (k, sha) for k, sha in copies.items() if valid_ledger_path(k) and isinstance(sha, str) and SHA256.match(sha)
    )
    entry[CHECKSUMS] = sums
    entry['found_by_restore_at'] = dt.datetime.now(dt.timezone.utc).timestamp()
    atomic_json(path, value)
    return True


def owner(config):
    """Whose restored photos and files these are: the account that ran sudo, else the
    account the settings name for media (media.uid and media.gid)."""
    uid, gid = os.environ.get('SUDO_UID', ''), os.environ.get('SUDO_GID', '')
    if uid.isdecimal() and gid.isdecimal() and int(uid) != 0:
        return int(uid), int(gid)
    media = config.get('media', {})
    return int(media.get('uid', 1000)), int(media.get('gid', 1000))


def give_to(folder, uid, gid, dir_fd=None):
    """Make a restore folder and everything in it belong to `uid`:`gid`. Walked through
    open folders (os.fwalk), never through a link: nothing outside it changes owner.
    `dir_fd`: the restore folder already open (Destination): walked from it, not its path."""
    walk = (
        os.fwalk('.', dir_fd=dir_fd, follow_symlinks=False)
        if dir_fd is not None
        else os.fwalk(folder, follow_symlinks=False)
    )
    for _, dirs, names, fd in walk:
        os.fchown(fd, uid, gid)
        for name in dirs + names:
            os.chown(name, uid, gid, dir_fd=fd, follow_symlinks=False)


def reachable(path, uid, gid):
    """Whether account `uid` (in group `gid`) can get through every folder above `path`."""
    for parent in Path(path).parents:
        info = parent.stat()
        if info.st_uid == uid:
            bit = 0o100
        elif info.st_gid == gid:
            bit = 0o010
        else:
            bit = 0o001
        if not info.st_mode & bit:
            return False
    return True


def account(uid):
    """(name, home folder) of account `uid`, or None when this PC has no such account."""
    try:
        found = pwd.getpwuid(uid)
        return found.pw_name, found.pw_dir
    except KeyError:
        return None


def no_such_account(uid, target):
    """The lines for files whose account is gone (the settings' media account was removed,
    or this PC was set up again with other accounts): they stay root's, as no account
    could open them under that number."""
    return [
        f'This server has no account number {uid} any more (the account the settings name for your files), so the '
        'restored files stay root\'s for now. To give them to your own account, run this with the name you log '
        'in with (whoami shows it) in place of YOU:',
        f'  sudo chown -R YOU: "{target}"',
    ]


def handed_over(config, target, checked=None):
    """Restored photos and files are for you to open (and upload) from your own account,
    which can't read root's private files: they are given to that account. The HDD's
    restore folder lets that account's group in (other restores in it stay private to
    root). Returns the lines that say so, or how to get at them when that did not work.
    `checked`: the restore (Checked), whose open folder is walked, and only while it is
    still the folder the restore was made in."""
    uid, gid = owner(config)
    held = checked.target if checked is not None else None
    if held is not None and not held.same():
        return [
            (
                f'{target} is not the folder the restore was made in any more (its drive was disconnected or '
                'changed), so nothing in it was handed over to your account.'
            )
        ]
    if account(uid) is None:
        return no_such_account(uid, target)
    name, home = account(uid)
    try:
        give_to(target, uid, gid, held.fd if held is not None else None)
        if Path(target).parent == Path(config['media_mount']) / 'restored':
            os.chown(Path(target).parent, 0, gid)
            os.chmod(Path(target).parent, 0o750)  # nosec B103  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - owner and group only; nothing for other accounts
    except OSError as exc:
        return [
            f'They belong to root ({exc.strerror}), so your account can\'t open them yet. Run:',
            f'  sudo chown -R {name}: "{target}"',
        ]
    if not reachable(target, uid, gid):
        return [
            f'The folder now belongs to {name}, but that account can\'t get to where it is. Move it home:',
            f'  sudo mv "{target}" "{home}/"',
        ]
    return [f'The folder and its files now belong to {name}, so you can open them from your desktop.']


# Beside a user's backed-up files, in REPLACED: what a later change of shape replaced (a
# file that became a folder, or a folder that became a file), under the date it was set
# aside and its own path (backup.rs REPLACED).
REPLACED_FOLDER = 'replaced earlier'  # its name in a restore


def cloud_sources(usb, user):
    """The user's files, and what was set aside when a file became a folder (or back)."""
    sources = [('files', usb / 'nextcloud' / user / 'files')]
    replaced = usb / 'nextcloud' / user / REPLACED
    if replaced.is_dir() and not replaced.is_symlink():
        sources.append((REPLACED_FOLDER, replaced))
    return sources


def cloud_files_of(config, usb, user):
    """The user's files in the weekly USB copy, nothing chosen yet (Files). The USB drive
    holds the only copy of Nextcloud files: no "other backup"."""
    report = functools.partial(note_findings, config, 'usb_nextcloud')
    return files_of(cloud_sources(usb, user), ledger_root=usb / 'nextcloud', report=report)


def cloud_rows(config, usb, user, chosen, target):
    """The review of a restore of `user`'s Nextcloud files (files_rows)."""
    source = f'The USB backup drive: the weekly USB copy of {user}\'s files in {usb / "nextcloud" / user}'
    untouched = f'The files in Nextcloud now ({cloud_files(config)}) stay as they are.'
    return files_rows(f'{MENU[1][1]} of {user}', source, chosen, target, untouched)


def restore_cloud(config, prompt, output):
    with Usb(config) as usb:
        users = cloud_users(usb) if usb else []
        if not users:
            output('No Nextcloud copy found on the USB backup drive (is it plugged in?).')
            return
        output(f'\nNextcloud files are backed up in one place: the weekly USB copy ({usb / "nextcloud"}).')
        user = choose('Whose Nextcloud files?', [(u, u) for u in users], prompt, output)
        if user is None:
            return
        chosen = choose_files(cloud_files_of(config, usb, user), prompt, output)
        target = restore_target(config, f'nextcloud-{user}-{stamp()}', prompt, output, usb) if chosen else None
        if target is None:
            output(NOTHING_RESTORED)
            return
        rows = cloud_rows(config, usb, user, chosen, target)
        if not files_approved(config, rows, chosen, target, prompt, output):
            return
        count, latest, checked = chosen.copy(target, output), chosen.latest, chosen.checked
        report_restore(checked, target, output)
    ready = handed_over(config, target, checked)
    if encrypted_by_nextcloud(target):
        say(
            output,
            f'\nDone: {file_count(count)} copied to {target}, but they are ENCRYPTED by Nextcloud\'s',
            'server-side encryption, and the keys to read them are not in this backup.',
            'Uploading them would not make them readable. They open only on the Nextcloud',
            'server that encrypted them (with its data folder and keys). Your current Nextcloud',
            'files were not touched.',
        )
        return
    say(
        output,
        f'\nDone: {file_count(count)} copied to {target}',
        *(() if latest else (VERSIONS_EXPLAINED,)),
        *(
            ()
            if not (target / REPLACED_FOLDER).is_dir()
            else (
                '"replaced earlier" holds what was in the way when a file became a folder (or a folder',
                'a file), in a folder named after the date it was set aside.',
            )
        ),
        *ready,
        'To put them back: open Nextcloud in a browser (or the desktop app) and upload the',
        'files you need. Your current Nextcloud files were not touched.',
        # Uploaded with the administrator's login, a family member's files would go into
        # the administrator's own files, not back to them.
        f'Upload them signed in to Nextcloud as {user}: uploaded with another login, they go',
        'into that account\'s files, not back to theirs.',
    )


def encrypted_by_nextcloud(folder, sample=200):
    """Nextcloud's server-side encryption starts each file with an "HBEGIN:" header. The
    first `sample` files are read through their open folders (os.fwalk), as the restore
    wrote them: by its whole path, a file deep in long folder names is longer than Linux
    opens (4096 bytes), and the menu stopped with a traceback after the restore."""
    seen = 0
    for _, dirs, names, folder_fd in os.fwalk(folder, follow_symlinks=False):
        dirs.sort()
        for name in sorted(names):
            if seen >= sample:
                return False
            header = encryption_header(name, folder_fd)
            if header is None:
                continue
            seen += 1
            if header:
                return True
    return False


def encryption_header(name, folder_fd):
    """Whether the file `name` in the open folder starts with Nextcloud's "HBEGIN:"; None
    when it is no file to count (a symlink, something else, or one that can't be opened)."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder_fd)
    except OSError:
        return None  # a symlink, or not readable
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        try:
            return os.read(fd, 7) == b'HBEGIN:'
        except OSError:
            return False  # a file, counted, that could not be read
    except OSError:
        return None
    finally:
        os.close(fd)


def plain_password_list(run):
    """A monthly snapshot made without a backup key keeps the password list in data.tar
    (its manifest says "unencrypted_in_data_tar")."""
    manifest = json_object(Path(run) / MANIFEST)
    return (
        manifest.get('password_files') == 'unencrypted_in_data_tar'
        and 'secrets/accounts' in (manifest.get('paths') or {}).get('data', [])
        and (Path(run) / 'data.tar').is_file()
    )


def recorded_checksum(run, name):
    """The checksum a monthly snapshot's manifest recorded for its `<name>.tar`, or None."""
    try:
        expected = json.loads((Path(run) / MANIFEST).read_text())['sha256'][name]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return expected if isinstance(expected, str) and len(expected) == 64 else None


# What a monthly snapshot made without a backup key keeps in data.tar of the files that
# hold passwords (the same ones a key would have encrypted: maintenance.rs
# SEALED_EXCLUDES and sealed_members): the account list is always there; each app's
# Compose .env and Nextcloud's config.php only for the apps installed.
PASSWORD_FILES = ('secrets/accounts',)
APP_PASSWORD_FILES = ('compose/*/.env', 'appdata/nextcloud/html/config/config.php')


def not_found_only(said, optional):
    """Whether tar's complaints are only that some of the `optional` names were not in
    the archive (an app not installed has no .env)."""
    missing = {f'{name}: Not found in archive' for name in optional}
    for line in (line.strip() for line in said.splitlines()):
        # tar starts each line with its own name as it was started ("tar:", "/usr/bin/tar:").
        _, _, words = line.partition('tar: ')
        if line and words not in missing and not words.startswith('Exiting with failure status'):
            return False
    return True


def take_out_checked(run, name, members, target, optional=()):
    """Take `members` (and those of `optional` that are there; tar patterns) out of a
    monthly snapshot's `<name>.tar` into `target` (a new, empty folder), using only bytes
    that match the checksum recorded when the snapshot was made.
    The archive is opened once and the same bytes are both checked and unpacked, so a file
    replaced in between (another job writing to the HDD, a drive failing) is never
    unpacked unchecked. Unpacked into a hidden folder first and moved into place only when
    the checksum matched. Returns why nothing was taken out, or None."""
    expected = recorded_checksum(run, name)
    if expected is None:
        return f'This snapshot has no checksum for its {name}.tar.'
    unpacking = Path(target) / '.unpacking'
    unpacking.mkdir(mode=0o700)
    digest = hashlib.sha256()
    with (
        open(os.open(Path(run) / f'{name}.tar', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), 'rb') as archive,
        open(os.open(unpacking / 'tar-errors', os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), 'w+') as errors,
    ):
        tar = subprocess.Popen(
            ['tar', '--extract', '--file', '-', '--directory', str(unpacking), '--no-same-owner', '--wildcards']
            + list(members)
            + list(optional),
            stdin=subprocess.PIPE,
            stderr=errors,
            env=in_english(),
        )
        checked_into(archive, tar.stdin, digest)
        failed = tar.wait()
        errors.seek(0)
        said = errors.read().strip()
    if digest.hexdigest() != expected:
        shutil.rmtree(unpacking)
        return f'The {name}.tar in this snapshot is damaged (checksum mismatch).'
    if failed and not (not_found_only(said, optional) and all((unpacking / m).exists() for m in members)):
        shutil.rmtree(unpacking)
        return 'Could not take the password list out of that snapshot: ' + (said or 'tar failed')
    os.unlink(unpacking / 'tar-errors')
    for entry in os.listdir(unpacking):
        os.rename(unpacking / entry, Path(target) / entry)
    os.rmdir(unpacking)
    return None


def checked_into(archive, pipe, digest):
    """Every byte of `archive` counted into `digest` and written to tar's input `pipe`,
    which is closed at the end. A tar that stopped early closes the pipe; the rest is
    still checked."""
    for chunk in iter(lambda: archive.read(1024 * 1024), b''):
        digest.update(chunk)
        if pipe and not pipe.closed:
            try:
                pipe.write(chunk)
            except BrokenPipeError:
                pipe.close()  # tar stopped early; the rest is still checked
    if not pipe.closed:
        try:
            pipe.close()
        except BrokenPipeError:
            pass


def password_snapshots(config):
    """(path, label) of the password lists on the HDD, newest first: the monthly
    snapshots' and the ones setup makes after each run (so there is one before the first
    monthly snapshot, and a newer one when passwords changed since)."""
    media = Path(config['media_mount'])
    monthly = [
        (p, d + ('' if (p / SEALED).is_file() else ' (not encrypted: made without a backup key)'))
        for p, d in monthly_snapshots(media / MONTHLY_DIR)
        if (p / SEALED).is_file() or plain_password_list(p)
    ]
    made = [(p, d + ' (made by setup)') for p, d in monthly_snapshots(media / PASSWORD_LISTS, need=SEALED)]
    return newest_first(monthly + made)


def newest_first(runs):
    """(path, label) runs from several folders, newest first by the time in their names."""
    return sorted(runs, key=lambda run: run_time(MONTHLY.match(run[0].name)[1]), reverse=True)


def usb_password_lists(usb):
    """(path, label) of the password lists the weekly copy keeps on the USB drive (the
    newest monthly snapshots' encrypted lists, with what opens them), newest first."""
    if not usb:
        return []
    return [
        (p, d + ' (copy on the USB backup drive)') for p, d in monthly_snapshots(Path(usb) / USB_PASSWORDS, need=SEALED)
    ]


def password_lists(config, usb):
    """(path, label) of every password list there is, newest first."""
    runs = newest_first(password_snapshots(config) + usb_password_lists(usb))
    return backup_origin.marked(config, 'passwords', runs, list_time)


def restore_passwords(config, prompt, output):
    """Every password list there is, newest first: the HDD's (the monthly snapshots' and
    setup's) and the USB drive's copies, when it is plugged in: a newer list on the USB
    drive is offered even when the HDD has lists too."""
    with usb_if_free(config, output) as usb:
        runs = password_lists(config, usb)
        if runs:
            return restore_password_list(config, runs, prompt, output)
    output('No password list was found on the media drive, nor on the USB backup drive (or it is not plugged in).')


def list_time(run):
    """When a password list or a monthly snapshot (a "<time>-<number>" folder) was made, in seconds."""
    return run_time(Path(run).name.split('-')[0]) / 1e6


def password_rows(run, label, target):
    """The review of a restore of the password list in `run` (made `label`)."""
    return [
        ('Restore', MENU[2][1]),
        ('From', f'{run} (made {label})'),
        ('Into', f'{target} (a new folder that only the administrator, root, can open)'),
        (
            'Password',
            'it asks for the backup password of the server that made this list, the one chosen in its setup. On a '
            'rebuilt server, that is the old password, not a new one chosen since. For lists made before 0.28.5, '
            'it is the sudo password you had then'
            if is_sealed(run)
            else 'none is asked: this list was saved without a backup key',
        ),
        ('Overwritten', 'nothing. No app\'s password changes. The list is only unpacked for you to read.'),
        APPS_KEEP_RUNNING,
    ]


def is_sealed(run):
    """The password list in `run` is encrypted for the backup password."""
    return (Path(run) / SEALED).is_file()


def unpack_password_list(config, run, target, output, unseal):
    """The approved password list, unpacked into the new folder `target`: why nothing was
    restored, or None. `unseal(run, target, out=output)` opens an encrypted one."""
    if is_sealed(run):
        with part_way(target, output):
            unseal(run, target, out=output)
    else:
        # Only bytes that match the checksum recorded when the snapshot was made are
        # taken out: a changed byte would change a password.
        target.mkdir(mode=0o700)
        with part_way(target, output):
            problem = take_out_checked(run, 'data', PASSWORD_FILES, target, APP_PASSWORD_FILES)
        if problem:
            shutil.rmtree(target)
            return problem + ' Nothing was restored. Use another monthly snapshot.'
    backup_origin.restored_from(config, 'passwords', run, list_time(run))
    return None


def restore_password_list(config, runs, prompt, output):
    run = choose('Which password list? The newest is first.', [(p, d) for p, d in runs], prompt, output)
    if run is None:
        return
    target = new_folder(
        unused(PASSWORDS_HOME / f'nekoserver-passwords-{stamp()}'), prompt, output, backup_trees(config)
    )
    if target is None:
        output(NOTHING_RESTORED)
        return
    if not review(password_rows(run, dict(runs)[run], target), prompt, output):
        output(NOTHING_RESTORED)
        return
    import backup_secrets

    # Asked here, not by backup_secrets.py run as a program of its own, so the password
    # question reaches the setup window too, not only the terminal.
    problem = unpack_password_list(config, run, target, output, backup_secrets.asked_restore)
    if problem:
        output(problem)
    else:
        say(output, *password_list_done(target))


def password_list_done(target):
    """What a finished password list restore says: where the list is, and the apps' own
    password files that came with it (each app's .env, Nextcloud's config.php), as the
    menu promised. Said the same for an encrypted and an unencrypted snapshot, so the
    Nextcloud guide's way to the old config.php always leads somewhere."""
    lines = [f'\nDone. Open it with:  sudo cat {target}/secrets/accounts/APP-CREDENTIALS.txt']
    envs = sorted(Path(target).glob('compose/*/.env'))
    config_php = Path(target) / 'appdata/nextcloud/html/config/config.php'
    if envs or config_php.is_file():
        lines.append('The apps\' own password files are there too (for rebuilding from a monthly snapshot):')
        lines += [f'  {path}' for path in envs]
        if config_php.is_file():
            lines.append(f'  {config_php}')
    return lines


USB_APP_SETTINGS = 'app-settings'  # the weekly copy's folder on the USB drive for the newest app settings
FROM_USB = ' (copy on the USB backup drive, opened with the backup password)'


def usb_app_settings(usb):
    """(path, label) of the app settings the weekly copy keeps on the USB drive (the
    newest nightly backup, sealed for the backup key), newest first."""
    if not usb:
        return []
    return [(p, d + FROM_USB) for p, d in snapshots(Path(usb) / USB_APP_SETTINGS)]


def restore_nightly(config, kind, prompt, output):
    """A night's backup of the app settings (or of Steam and Samba), into a new folder.
    The app settings are on the USB drive too: with the HDD lost, the weekly
    copy's is listed with the HDD's, newest first."""
    if kind != 'apps':
        return restore_night(config, kind, prompt, output, None)
    with usb_if_free(config, output) as usb:
        return restore_night(config, kind, prompt, output, usb)


def nights_shown(config, kind, folder, on_usb):
    """(path, label) of the nights to choose from, newest first: the HDD's and, for the
    app settings, the USB drive's copies; of the same night, the HDD's comes first (it
    needs no password). A night Steam was open has no Steam files: said in the list,
    not found out later. After a drive change (or a new Linux), the nights from before it
    and those since are said, as a copy of the new, empty apps can be the newest."""
    runs = sorted(
        snapshots(Path(config['media_mount']) / folder) + on_usb,
        key=lambda r: night_time(r[0]),
        reverse=True,
    )
    runs = backup_origin.marked(config, kind, runs, lambda run: night_time(run) / 1e6)
    return [
        (p, d + (' (no Steam files: Steam was open)' if kind == 'host' and steam_left_out(p) else '')) for p, d in runs
    ]


def night_time(run):
    """When a nightly backup was made, in microseconds, from its name."""
    return int(SNAPSHOT.match(Path(run).name)[1])


def night_restored(kind, run, target):
    """What a finished nightly restore says: where it is and how a file is put back."""
    lines = [f'\nDone: restored into {target} (checksums verified), with each file\'s owner and permissions.']
    if kind == 'host' and steam_left_out(run):
        lines.append('This night has no Steam files (Steam was open then): choose another night for those.')
    if kind == 'host':
        lines += [
            'Its folders are named source0, source1 and so on, one for each folder that was backed up.',
            f'{target / "restore-report.json"} says which original folder each one is.',
        ]
    return lines + [
        'To use a file from it, stop the app first, copy the file back keeping its owner',
        '(sudo cp -a <file> <where it belongs>), then start the app.',
        'See APP-BACKUPS.md or HOST-BACKUPS.md for the exact steps.',
    ]


APP_NIGHTS = 'backups/media-applications'  # the nightly app backups, on the HDD


def restore_night(config, kind, prompt, output, usb):
    folder, script, label = (
        (APP_NIGHTS, 'app-recovery.py', 'app settings')
        if kind == 'apps'
        else ('backups/host-user', 'host-recovery.py', 'Steam and Samba settings')
    )
    on_usb = usb_app_settings(usb) if kind == 'apps' else []
    shown = nights_shown(config, kind, folder, on_usb)
    if not shown:
        output(
            f'No nightly backup of {label} was found on the media drive yet'
            + (', nor on the USB backup drive (or it is not plugged in).' if kind == 'apps' else '.')
        )
        return
    run = choose(f'Which night\'s backup of the {label}? The newest is first.', shown, prompt, output)
    if run is None:
        return
    sealed = run in dict(on_usb)
    target = restore_target(config, f'{kind}-{stamp()}', prompt, output, usb)
    if target is None:
        output(NOTHING_RESTORED)
        return
    rows = [
        ('Restore', dict(MENU)[kind]),
        ('From', f'{run} (the night of {dict(shown)[run]})'),
        ('Into', f'{target} (a new folder)'),
        *((('Password', USB_COPY_PASSWORD),) if sealed else ()),
        (
            'Overwritten',
            'nothing. The settings the apps use now stay as they are. To use a restored file you copy it back '
            'yourself afterwards; the steps are said at the end.',
        ),
        APPS_KEEP_RUNNING,
    ]
    if not review(rows, prompt, output):
        output(NOTHING_RESTORED)
        return
    make_home(config, target)
    # With their owners and permissions, so a file copied back works for its app.
    with part_way(target, output):
        if sealed:
            done = restore_sealed_night(run, target, script, output)
        else:
            done = tool(script, 'restore', '--snapshot', str(run), '--destination', str(target), '--preserve-owners')
    if done:
        # Restored from: the backups of its drive (if another) may go from now on.
        backup_origin.restored_from(config, kind, run, night_time(run) / 1e6)
        say(output, *night_restored(kind, run, target))


OPENING = '-opening'  # the end of the hidden folder a sealed night is opened in


@contextlib.contextmanager
def opened_night(copy, target, output, unseal):
    """The USB drive's copy of a night's app settings, opened by `unseal(copy, folder,
    out=output)` into a private folder beside `target`: that folder, a night like one on the
    HDD. It is removed afterwards, whatever happened."""
    opened = unused(Path(target).parent / f'.{Path(target).name}{OPENING}')
    try:
        unseal(copy, opened, out=output)
        yield opened
    finally:
        shutil.rmtree(opened, ignore_errors=True)


def restore_sealed_night(copy, target, script, output):
    """The USB drive's copy of a night's app settings: opened with the backup password, then
    restored by the same tool and checks as a night on the HDD (every file against the
    night's own manifest)."""
    import backup_secrets

    with opened_night(copy, target, output, backup_secrets.asked_open_app_settings) as opened:
        return tool(script, 'restore', '--snapshot', str(opened), '--destination', str(target), '--preserve-owners')


MUSIC_BACKUP = 'backups/music'  # the nightly music backup on the HDD (runtime music_backup.rs)
MUSIC_SNAPSHOT = re.compile(r'^(\d+)-\d+\.json$')  # one run's list: <microseconds>-<pid>.json


def music_snapshots(config):
    """(path, label) of the nightly music backup's runs on the HDD, newest first."""
    folder = Path(config['media_mount']) / MUSIC_BACKUP / 'snapshots'
    found = []
    for path in folder.iterdir() if folder.is_dir() else ():
        match = MUSIC_SNAPSHOT.match(path.name)
        if match and path.is_file() and not path.is_symlink():
            found.append((int(match[1]), path))
    return [(path, when(stamp)) for stamp, path in sorted(found, reverse=True)]


def music_tool():
    """music-recovery.py, the music backup's own checked restore (its name has a hyphen)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location('music_recovery', ROOT / 'music-recovery.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def restore_music(config, prompt, output):
    """The music library as one night's music backup had it, into a new folder, made the
    media account's (Navidrome and Lidarr run as it), with the line that copies it back."""
    runs = music_snapshots(config)
    if not runs:
        output('No nightly music backup was found on the media drive.')
        return
    run = choose('Which night\'s music backup? The newest is first.', runs, prompt, output)
    if run is None:
        return
    try:
        files = json.loads(run.read_text())['files']
        size = sum(row['size'] for row in files)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f'The list of that night\'s music backup ({run}) cannot be read. Choose another night'
        ) from exc
    target = restore_target(config, f'music-{stamp()}', prompt, output)
    if target is None:
        output(NOTHING_RESTORED)
        return
    ensure_room(standing_folder(target), size, RESTORE)
    library = music_library(config)
    rows = [
        ('Restore', dict(MENU)['music']),
        ('From', f'{run} (the night of {dict(runs)[run]})'),
        (WHICH_FILES, f'your music as that night\'s backup had it: {file_count(len(files))}'),
        ('Size', f'{size_words(size)} (free space where it goes: {free_space(target)})'),
        ('Into', f'{target} (a new folder)'),
        ('Overwritten', f'nothing. Your music library ({library}) stays as it is.'),
        APPS_KEEP_RUNNING,
    ]
    if not review(rows, prompt, output):
        output(NOTHING_RESTORED)
        return
    make_home(config, target)
    output(COPYING)
    with part_way(target, output):
        count = music_tool().restore(Path(config['media_mount']) / MUSIC_BACKUP, run, target)
    # Navidrome reads the library, and Lidarr writes it, as the media account: files that
    # stayed root's private ones would be copied back unreadable for them.
    media = config.get('media', {})
    uid, gid = int(media.get('uid', 1000)), int(media.get('gid', 1000))
    if account(uid) is None:
        handed = no_such_account(uid, target)
    else:
        name = account(uid)[0]
        try:
            give_to(target, uid, gid)
            if Path(target).parent == restore_home(config):
                os.chown(Path(target).parent, 0, gid)
                os.chmod(Path(target).parent, 0o750)  # nosec B103  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - owner and group only; nothing for other accounts
            handed = [f'The folder and its files now belong to {name}, the account the music apps run as.']
        except OSError as exc:
            handed = [
                f'They belong to root ({exc.strerror}), so the music apps can\'t read them yet. Run:',
                f'  sudo chown -R {name}: "{target}"',
            ]
    say(
        output,
        f'\nDone: {file_count(count)} copied to {target} (checksums verified)',
        *handed,
        'To put them back into your music library, without replacing a file that is there now:',
        f'  sudo cp -a -n {shlex.quote(str(target))}/. {shlex.quote(str(library))}/',
        '(or copy only the folders you need from it). Navidrome finds them at its next scan, within the hour.',
        *(
            (f'Files of your own music folders are under {target / "your-own"}: copy those back to where they were.',)
            if (Path(target) / 'your-own').is_dir()
            else ()
        ),
    )


def restore_monthly(config, prompt, output):
    runs = monthly_snapshots(Path(config['media_mount']) / MONTHLY_DIR, need='restore-tests.json')
    if not runs:
        output('There is no complete monthly snapshot on the media drive yet.')
        return
    runs = backup_origin.marked(config, 'monthly', runs, list_time)
    run = choose('Which monthly snapshot? The newest is first.', [(p, d) for p, d in runs], prompt, output)
    if run is None:
        return
    target = restore_target(config, f'monthly-{stamp()}', prompt, output)
    if target is None:
        output(NOTHING_RESTORED)
        return
    images, versions = app_versions(run, prompt, output)
    rows = [
        ('Restore', dict(MENU)['monthly']),
        ('From', f'{run} (made {dict(runs)[run]})'),
        ('Apps in it', listing(snapshot_apps(run), 'plain') or 'not listed in this snapshot'),
        (
            'Not in it',
            'Linux itself, your photos, your Nextcloud files, films, shows and music. A monthly snapshot never holds those.',
        ),
        ('Into', f'{target} (a new folder)'),
        ('App versions', versions),
        (
            'Overwritten',
            'nothing. NekoServer checks the snapshot and unpacks it into the new folder. No app\'s settings or '
            'database is replaced. Rebuilding a server from it is a separate task, described at the end.',
        ),
        APPS_KEEP_RUNNING,
    ]
    if not review(rows, prompt, output):
        output(NOTHING_RESTORED)
        return
    make_home(config, target)
    args = ['--snapshot', str(run), '--stage', str(target)] + (['--load-images'] if images else [])
    with part_way(target, output):
        done = tool('monthly-recovery.py', *args)
    if done:
        backup_origin.restored_from(config, 'monthly', run, list_time(run))
        try:
            sealed = json.loads((Path(run) / MANIFEST).read_text()).get('password_files') != 'unencrypted_in_data_tar'
        except (OSError, ValueError, AttributeError):
            sealed = True
        say(
            output,
            f'\nDone: checked and unpacked into {target}.',
            *(
                (
                    'Nothing live was replaced. The app password files (.env files and Nextcloud\'s',
                    'config.php) are not in it: get them with "The list of app passwords" in this menu.',
                )
                if sealed
                else (
                    'Nothing live was replaced. This snapshot was made without a backup key, so the app',
                    'password files (.env files and Nextcloud\'s config.php) are in it, unencrypted.',
                )
            ),
            'To rebuild a server from it, follow "disaster recovery" in MONTHLY-MAINTENANCE.md.',
        )


IMAGES = 'images.tar'  # the saved app versions (Docker images) in a monthly snapshot
DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
IMAGE_ID = re.compile(r'^[0-9a-f]{64}$')


def snapshot_apps(run):
    """The apps a monthly snapshot says it holds (its manifest's "apps")."""
    try:
        apps = json.loads((Path(run) / MANIFEST).read_text()).get('apps')
    except (OSError, ValueError, AttributeError):
        return []
    return [name for name in apps if isinstance(name, str)] if isinstance(apps, list) else []


def saved_app_versions(run):
    """The IDs of the app versions (Docker images) a monthly snapshot saved, from the list
    Docker wrote inside its images.tar; None when that list can't be read. Only read for
    what to offer: the archive is checked against its checksum before anything is loaded
    (monthly-recovery.py)."""
    import tarfile

    try:
        with tarfile.open(Path(run) / IMAGES) as archive:
            rows = json.loads(archive.extractfile('manifest.json').read(4 << 20))
        names = {Path(row['Config']).name.removesuffix('.json') for row in rows}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, tarfile.TarError):
        return None
    return sorted('sha256:' + name for name in names) if names and all(map(IMAGE_ID.match, names)) else None


def versions_missing(ids, run=subprocess.run):
    """Which of those app versions Docker on this PC does not have; None when Docker is
    not installed or does not answer."""
    try:
        if run([*DOCKER, 'version'], capture_output=True, timeout=60, check=False).returncode:
            return None
        return [
            name
            for name in ids
            if run([*DOCKER, 'image', 'inspect', name], capture_output=True, timeout=60, check=False).returncode
        ]
    except (OSError, subprocess.SubprocessError):
        return None


def app_versions(run, prompt, output):
    """Whether the app versions saved in a monthly snapshot are put back into Docker with
    it, and the review's words for that: (load them, words). Decided from what the
    snapshot holds and what this PC has, never from "is this a new server?". Asked only
    when there is a real choice: some of them are not on this PC."""
    archive = Path(run) / IMAGES
    if not archive.is_file():
        return False, 'this snapshot has no saved app versions, so none is put back'
    ids = saved_app_versions(run)
    gone = versions_missing(ids or [])
    if gone is None:
        return False, (
            'not put back: the program that runs the apps (Docker) is not installed or not running on this server. '
            'To put them back, install NekoServer first (sudo bash install.sh), then restore this snapshot again'
        )
    if ids is not None and not gone:
        return (
            False,
            f'all {len(ids)} app versions this snapshot was made with are on this server already, so none is put back',
        )
    found = (
        'Which of the app versions in this snapshot are already on this server could not be told.'
        if ids is None
        else f'{len(gone)} of the {len(ids)} app versions this snapshot was made with are not on this server.'
    )
    size = size_words(archive.stat().st_size)
    if asked('restore_app_versions', prompt, output, found=found, size=size):
        return True, f'put back too ({size} more in Docker\'s storage). {found} No app is started or replaced'
    return False, f'not put back: you chose to unpack only the settings and databases. {found}'


PROBLEM_LISTS = (DAMAGED, 'both_damaged', 'disagree', MISSING)


def integrity_sections(config):
    """What the last checksum checks found, per backup tree (reports/integrity.json)."""
    value = json_object(Path(config['data_mount']) / INTEGRITY_REPORT)
    return value.get('sections', {}) if value.get('format') == INTEGRITY_FORMAT else {}


def listed(section):
    """Files a check reported as damaged or mismatched (only plain relative paths)."""
    return sorted(
        {
            key
            for name in PROBLEM_LISTS
            for key in section.get(name, [])
            if isinstance(key, str) and valid_ledger_path(key)
        }
    )


DRIVE_NAMES = {'HDD': 'media drive', 'USB': 'USB backup drive'}


class DriveGone(OSError):
    """A drive the repair writes to is not the one it opened any more (unplugged, or
    another drive mounted at its folder)."""


class Tree:
    """One backup tree the repair reads and writes (the HDD's photo archive, the USB
    drive's copies), on a drive whose identity was checked (`ready`: its UUID, filesystem
    and Btrfs subvolume, as the settings name them). The drive's folder is opened once and
    every file is reached from that open folder, never by its path again: when the drive
    is unplugged mid-repair (or another drive is mounted there), a write can't land in the
    empty folder on the system disk, nor on the other drive. A folder inside the tree that
    is on another filesystem is refused too. Before each write the drive is checked again,
    so a drive that went away is said, and nothing more is written to it."""

    def __init__(self, label, mount, rel, ready):
        self.label, self.mount, self.ready = label, Path(mount), ready
        self.parts = rel.split('/') if rel else []
        self.root = self.mount.joinpath(*self.parts)
        self.fd = self.dev = None
        self.gone = (
            None
            if rel is not None
            else (
                f'the {self.drive()}\'s backup folder in the settings ("archive_dir") is not a plain folder inside it'
            )
        )

    def drive(self):
        return DRIVE_NAMES[self.label]

    def open(self):
        """Open the drive's folder; True when it is the right drive. Otherwise `gone` says why."""
        if self.gone is None and self.ready():
            self.fd = os.open(self.mount, FOLDER_FLAGS)
            self.dev = os.fstat(self.fd).st_dev
            if self.same():  # still the drive that was checked, now that it is open
                return True
            self.close()
        self.gone = self.gone or (
            f'your server cannot open the {self.drive()} at {self.mount} (it may be unplugged, or another drive may be there)'
        )
        return False

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def same(self):
        """The drive mounted at its folder is still the right one, and the one opened."""
        try:
            now, held = os.stat(self.mount), os.fstat(self.fd)
        except OSError:
            return False
        return (now.st_dev, now.st_ino) == (held.st_dev, held.st_ino) and self.ready()

    def usable(self):
        """Checked right before each write: False (and `gone` says why) once the drive left."""
        if self.gone is None and not self.same():
            self.gone = f'the {self.drive()} was disconnected or changed during the repair'
        return self.gone is None

    def step(self, folder, part, create):
        """Open the folder `part` inside the open `folder`, made when missing and `create`."""
        try:
            found = os.open(part, FOLDER_FLAGS, dir_fd=folder)
        except FileNotFoundError:
            if not create:
                raise
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=folder)
            found = os.open(part, FOLDER_FLAGS, dir_fd=folder)
        if os.fstat(found).st_dev != self.dev:
            os.close(found)
            raise DriveGone(errno.EXDEV, f'"{part}" in the {self.drive()} is on another drive (one opened there)')
        return found

    def folder(self, parts, create=False):
        """An open folder of this tree (`parts` below its root), reached from the drive's
        open folder without following a link. The caller closes it."""
        if self.fd is None:
            raise DriveGone(errno.ENODEV, self.gone or f'the {self.drive()} is not open')
        fd = os.dup(self.fd)
        try:
            for part in (*self.parts, *parts):
                found = self.step(fd, part, create)
                os.close(fd)
                fd = found
        except BaseException:
            os.close(fd)
            raise
        return fd


class Saved:
    """One saved copy (`key`) in a Tree, read and written only through the tree's open folders."""

    def __init__(self, tree, key):
        self.tree, self.key = tree, key
        *self.dirs, self.name = key.split('/')

    def __str__(self):
        return str(self.tree.root / self.key)

    def reader(self):
        """The copy, open for reading; OSError when it is not a regular file there."""
        folder = self.tree.folder(self.dirs)
        try:
            fd = os.open(self.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
        finally:
            os.close(folder)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise OSError(errno.EINVAL, 'not a regular file', str(self))
        return os.fdopen(fd, 'rb')

    def checksum(self):
        """Its SHA-256, or None when there is no regular file to read."""
        try:
            with self.reader() as stream:
                return hashlib.file_digest(stream, 'sha256').hexdigest()
        except OSError:
            return None

    def stat(self):
        with self.reader() as stream:
            return os.fstat(stream.fileno())

    def lexists(self):
        """Something (a file, a link, anything) is there under its name."""
        try:
            folder = self.tree.folder(self.dirs)
        except OSError:
            return False
        try:
            os.stat(self.name, dir_fd=folder, follow_symlinks=False)
            return True
        except OSError:
            return False
        finally:
            os.close(folder)

    def set_aside(self, aside):
        """Move it to <tree>/neko-damaged/<aside>/<key> (kept, never deleted)."""
        folder = self.tree.folder(self.dirs)
        try:
            kept = self.tree.folder([QUARANTINE, aside, *self.dirs], create=True)
            try:
                os.rename(self.name, self.name, src_dir_fd=folder, dst_dir_fd=kept)
            finally:
                os.close(kept)
        finally:
            os.close(folder)

    def replace(self, good, expected, aside):
        """Move this copy (if any) aside, then copy the good one (a Saved, or the live
        original's path) in its place, checked against `expected` (SHA-256). DriveGone
        when the drive is not the one opened any more: then nothing is written."""
        if not self.tree.usable():
            raise DriveGone(errno.ENODEV, self.tree.gone)
        if self.lexists():
            self.set_aside(aside)
        folder = self.tree.folder(self.dirs, create=True)
        try:
            with good.reader() if isinstance(good, Saved) else open(good, 'rb') as source:
                copy_checked_into(source, folder, self.name, expected, str(good))
        finally:
            os.close(folder)


ORIGINAL = 'Original'  # the label of the live file, beside the backup copies (settle_conflict)


def describe(label, path):
    """One copy as a choice: where it is, its size and when it last changed."""
    info = path.stat()
    when = dt.datetime.fromtimestamp(info.st_mtime).strftime('%Y-%m-%d %H:%M')
    if label == ORIGINAL:
        return filled('The original: {size} bytes, last changed {when}', size=info.st_size, when=when)
    drive = DRIVE_NAMES.get(label, label)
    return filled(
        'The copy on the {drive}: {size} bytes, last changed {when}', drive=drive, size=info.st_size, when=when
    )


def settle_unrecorded(key, present, sums, live, prompt, output):
    """A file with no recorded checksum whose copies differ: the original decides when it
    matches one of them, otherwise you choose. Returns (checksum, good path) or (None, why)."""
    candidates = [(label, path, sums[label]) for label, _, path in present if sums[label]]
    chosen = next((c for c in candidates if live and c[2] == live), None)
    if chosen is None and len(candidates) < 2:
        return None, 'Skipped: there is no second copy to compare it with.'
    if chosen is None:
        output(f'\n{key} differs between the backups and has no recorded checksum:')
        options = [(c, describe(c[0], c[1])) for c in candidates]
        chosen = choose('Which copy is the right one?', options + [(None, 'Keep both as they are')], prompt, output)
        if chosen is None:
            return None, 'Both copies were kept as they are.'
    return chosen[2], chosen[1]


def settle_conflict(key, present, sums, recorded, live, original, prompt, output):
    """The ledgers record different checksums for this file: neither decides. Each copy is
    shown with the ledger it matches and you choose, or keep both as they are. Returns
    (checksum, good path) or (None, why)."""
    matches = {sha: [label for label, sha2 in recorded.items() if sha2 == sha] for sha in recorded.values()}
    candidates = [(label, path, sums[label]) for label, _, path in present if sums[label] in matches]
    if live in matches:
        candidates.append((ORIGINAL, original, live))
    if not candidates:
        return None, 'The backups record different checksums, and no copy matches either. Every copy was left as it is.'
    output(f'\n{key}: the backups disagree about this file. Each one\'s checksum list records a')
    output('different version, so neither can be trusted to decide. Choose the right one, or keep both.')
    options = [
        (
            c,
            filled(
                '{copy} (matches the checksum list on the {drives})',
                copy=describe(c[0], c[1]),
                drives=listing([DRIVE_NAMES.get(label, label) for label in matches[c[2]]]),
            ),
        )
        for c in candidates
    ]
    chosen = choose('Which copy is the right one?', options + [(None, 'Keep both as they are')], prompt, output)
    if chosen is None:
        return None, 'The backups disagree. Both copies were left as they are.'
    return chosen[2], chosen[1]


NO_GOOD_COPY = 'No copy matches its recorded checksum any more. Every copy was left as it is.'


class NoGoodCopy(str):
    """decide's why when no copy holds what was recorded (said in NO_GOOD_COPY's words)."""


LOST_OPTION = (
    'Accept that this saved copy is lost: move it to the "neko-damaged" folder (it is kept there, not '
    'deleted) and stop checking it, so the monthly snapshot and updates go on'
)


def decide(key, present, sums, recorded, expected, live, original, prompt, output):
    """Which content is right for this file: (checksum, a path holding it), or (None, why
    nothing was changed)."""
    if len(set(recorded.values())) > 1:
        # Two ledgers, two answers: nothing changes until you choose.
        return settle_conflict(key, present, sums, recorded, live, original, prompt, output)
    if expected is None:
        return settle_unrecorded(key, present, sums, live, prompt, output)
    good = next((path for label, _, path in present if sums[label] == expected), None)
    good = good or (original if live == expected else None)
    if good is None:
        return None, NoGoodCopy(NO_GOOD_COPY)
    return expected, good


def undecided(key, why, present, ledgers, every_copy, asking):
    """Nothing could be repaired (`why`). With no good copy left anywhere (and every copy
    looked at), you may accept that the saved copy is lost; otherwise nothing changes."""
    if isinstance(why, NoGoodCopy) and every_copy and all(tree.usable() for _, tree, _ in present):
        return accept_lost(key, present, ledgers, *asking)
    return why, set()


# A saved copy no copy can repair, and what accepting it as lost did.
LOST_TAIL = (
    'No other copy (nor the original, which changed or is gone) holds what was saved, so it cannot be repaired. '
    'Until you decide, the monthly check finds it again, and the monthly snapshot and updates wait.'
)
LOST_GONE = '{key}: the saved copy is missing. ' + LOST_TAIL
LOST_CHANGED = '{key}: the saved copy no longer matches its recorded checksum. ' + LOST_TAIL
ACCEPTED_DAMAGED = 'Accepted as lost. The damaged copy is saved in {folder}.'


def accept_lost(key, present, ledgers, prompt, output, aside):
    """No copy holds what was recorded for this file, and its original can't stand in
    (edited since, or gone): it can't be repaired. You decide: keep it as it is (the
    monthly check then keeps stopping the monthly snapshot and updates), or accept that
    the saved copy is lost: it goes to <tree>/neko-damaged/<time>/ (kept, never
    deleted), and its checksum entry is retired, with why, so the checks pass again."""
    gone = not any(saved.lexists() for _, _, saved in present)
    output('\n' + filled(LOST_GONE if gone else LOST_CHANGED, key=technical(key)))
    pick = choose(
        'What do you want to do?', [('keep', 'Keep it as it is for now'), ('lost', LOST_OPTION)], prompt, output
    )
    if pick != 'lost':
        return NO_GOOD_COPY, set()
    if not all(tree.usable() for _, tree, _ in present):  # a drive went away while you chose
        return filled('Nothing was changed: {why}.', why=listing([t.gone for _, t, _ in present if t.gone])), set()
    for _, _, saved in present:
        if saved.lexists():
            saved.set_aside(aside)
    why = (LOST_MISSING if gone else LOST_DAMAGED.format(aside=aside)) + ACCEPTED
    for tree, known in ledgers:
        if key in known and tree.usable():
            record_ledger(tree.root, {}, 'lost', retire={key: why})
            del known[key]
    said = 'Accepted as lost.' if gone else filled(ACCEPTED_DAMAGED, folder=technical(f'{QUARANTINE}/{aside}'))
    return said, {label for label, _, _ in present}


def put_copies(present, sums, good, expected, aside):
    """Write the good copy over each copy that does not match `expected`. Returns (labels
    repaired, {label: why it was NOT repaired}) (a drive that went away, a write refused)."""
    fixed, failed = [], {}
    for label, _, saved in present:
        if sums[label] == expected:
            continue
        try:
            saved.replace(good, expected, aside)
            fixed.append(label)
        except OSError as exc:
            failed[label] = exc.strerror or str(exc)
    return fixed, failed


def record_sums(key, ledgers, expected, settled, failed):
    """The checksum recorded in each tree's ledger, after the files are in place (it is
    never replaced): not in a tree whose copy could not be repaired, nor on a drive that
    went away. Returns {label: why} for the trees whose checksum could not be recorded."""
    unrecorded = {}
    for tree, known in ledgers:
        if tree.label in failed or (key in known and known[key] == expected):
            continue
        if not tree.usable():
            unrecorded[tree.label] = tree.gone
            continue
        record_ledger(tree.root, {key: expected}, 'chosen', replace=settled)
        known[key] = expected
    return unrecorded


# What the repair did to one file's copies, a whole sentence each.
REPAIRED = {
    'one': 'The copy on the {drives} was repaired.',
    'other': 'The copies on the {drives} were repaired.',
}
NOT_REPAIRED = 'The copy on the {drive} was NOT repaired: {why}.'
NOT_RECORDED = 'The copy on the {drive} was written, but its checksum was NOT saved ({why}), so it stays listed.'
INTACT = 'Already intact.'
INTACT_HERE = 'The copies that could be checked are already intact.'  # another drive's copy was away


def repair_said(fixed, failed, unrecorded):
    """What happened to one file's copies, in words ('' when nothing needed repairing)."""
    done = [DRIVE_NAMES.get(label, label) for label in fixed if label not in unrecorded]
    said = [counted(len(done), REPAIRED, drives=listing(done))] if done else []
    said += [
        filled(NOT_REPAIRED, drive=DRIVE_NAMES.get(label, label), why=without_stop(why))
        for label, why in failed.items()
    ]
    said += [filled(NOT_RECORDED, drive=DRIVE_NAMES.get(label, label), why=why) for label, why in unrecorded.items()]
    return ' '.join(said)


def repair_one(key, trees, ledgers, original, prompt, output, aside, every_copy=True, hint=None):
    """Repair one file of a tree. `trees`: the Trees that should hold it under `key` (HDD
    archive and USB copy, or just one of them); `ledgers`: [(tree, its ledger)];
    `original`: a live source (the Immich library or Nextcloud) that may still hold it, or
    None. `every_copy`: all of the file's copies are here (False while the drive with its
    other photo copy is not connected: a copy can't be given up as lost then). `hint`: the
    checksum a restore recorded for it, used when no ledger has one.
    Returns (what happened, labels of the copies now verified to match)."""
    present = [(tree.label, tree, Saved(tree, key)) for tree in trees]
    recorded = {tree.label: known[key] for tree, known in ledgers if key in known}
    expected = next(iter(recorded.values()), hint)
    sums = {label: saved.checksum() for label, _, saved in present}
    live = sha256_file(original) if original and original.is_file() else None
    if live is not None and live_name(key) != key and expected is None:
        # The live file is a later edit of a dated version: it can only stand in for
        # it when it matches the recorded checksum, and there is none.
        live = None
    conflict = len(set(recorded.values())) > 1
    expected, good = decide(key, present, sums, recorded, expected, live, original, prompt, output)
    if expected is None:
        return undecided(key, good, present, ledgers, every_copy, (prompt, output, aside))
    fixed, failed = put_copies(present, sums, good, expected, aside)
    unrecorded = record_sums(key, ledgers, expected, {key} if conflict else set(), failed)
    return repair_said(fixed, failed, unrecorded), {label for label, _, _ in present} - set(failed) - set(unrecorded)


INTEGRITY_SECTIONS = ('archive', 'usb_photos', 'usb_nextcloud')
# A warning is cleared only for the copies it is about, once each was checked: the
# archive check is about the HDD copy, the USB checks about the USB copies.
NEEDS = {'archive': {'HDD'}, 'usb_photos': {'HDD', 'USB'}, 'usb_nextcloud': {'USB'}}
CHECKSUMS = 'checksums'  # {saved copy: recorded SHA-256} beside a restore's findings (note_findings)


def usb_ready(config, mount):
    """The USB drive mounted at `mount` is the one the settings name: its UUID and
    filesystem, the whole filesystem (as the weekly backup and Usb mount it)."""
    photos = config.get('photos', {})
    found = mounted_identity(Path(mount))
    return (
        found is not None
        and found[0].lower() == str(photos.get('external_backup_uuid', '')).lower()
        and found[1] == photos.get('external_backup_fstype', 'ext4')
        and found[2] == ''
    )


def open_trees(config, usb, output):
    """{'hdd', 'usb', 'cloud'}: the backup trees the repair works on, each opened only when
    its drive is the one the settings name. One that can't be used is said, once."""
    rel = str(config.get('photos', {}).get('archive_dir', ARCHIVE_DIR)).rstrip('/')
    trees = {
        'hdd': Tree(
            'HDD', config['media_mount'], rel if valid_ledger_path(rel) else None, functools.partial(hdd_ready, config)
        )
    }
    if usb:
        ready = functools.partial(usb_ready, config, usb)
        trees.update(usb=Tree('USB', usb, '', ready), cloud=Tree('USB', usb, 'nextcloud', ready))
    for tree in trees.values():
        tree.open()
    for tree in {tree.label: tree for tree in trees.values() if tree.gone}.values():
        output(
            f'  Not used: {tree.gone}. Its copies were NOT repaired, and their warnings stay listed. '
            f'Connect the right drive (or restart the server), then choose this again.'
        )
    return trees


def repair_jobs(config, work, trees, output):
    """[(keys, trees, originals folder or None, sections, every copy here, trees away)]."""
    hdd, usb = trees["hdd"], trees.get("usb")
    photos = [tree for tree in (hdd, usb) if tree is not None and not tree.gone]
    away = [tree for tree in (hdd, usb) if tree is not None and tree.gone]
    keys = sorted(set(work['archive']) | set(work['usb_photos']))
    # A live original is read only from the drive the settings name (Immich's on the
    # SSD, Nextcloud's on the HDD).
    jobs = []
    if keys and photos:
        # A photo copy is given up as lost only when both of its copies were looked at.
        jobs.append(
            (
                keys,
                photos,
                photo_library(config) if holder_ready(config, 'photos') else None,
                ('archive', 'usb_photos'),
                len(photos) == 2,
                away,
            )
        )
    jobs += cloud_job(work, trees, config, output)
    return jobs


def cloud_job(work, trees, config, output):
    """The Nextcloud copy's repair job (repair_jobs), or none: Nextcloud's live files are
    read only from the drive the settings name for them."""
    usb, cloud = trees.get('usb'), trees.get('cloud')
    if cloud is not None and not cloud.gone:
        live = cloud_files(config) if holder_ready(config, 'cloud') else None
        return [(work['usb_nextcloud'], [cloud], live, ('usb_nextcloud',), True, [])]
    if usb is None and (work['usb_nextcloud'] or work['usb_photos']):
        output('  The USB backup drive is not plugged in: its copies were not checked and stay listed.')
    return []


def reported_sums(sections):
    """{saved copy: checksum} a restore recorded beside its findings (when the sections agree)."""
    sums = {}
    for name in INTEGRITY_SECTIONS:
        found = sections.get(name, {}).get(CHECKSUMS)
        for key, sha in found.items() if isinstance(found, dict) else ():
            if valid_ledger_path(key) and isinstance(sha, str) and SHA256.match(sha):
                sums[key] = sha if sums.get(key, sha) == sha else None
    return {key: sha for key, sha in sums.items() if sha}


def repair_job(job, hints, asking, resolved):
    """Repair every file of one job (repair_jobs), adding what is now fixed to `resolved`."""
    keys, trees, originals, names, every_copy, away = job
    prompt, output, aside = asking
    ledgers = [(tree, read_ledger(tree.root)) for tree in trees]
    for key in keys:
        original = originals / live_name(key, trees[0].root) if originals else None
        result, verified = repair_one(key, trees, ledgers, original, prompt, output, aside, every_copy, hints.get(key))
        said = [result or (INTACT_HERE if away else INTACT)]
        said += [filled(NOT_REPAIRED, drive=tree.drive(), why=tree.gone) for tree in away]
        output(f'  {key}: ' + ' '.join(said))
        for name in names:
            if NEEDS[name] <= verified:
                resolved[name].append(key)


# What writes to NekoServer's drives: stopped before a drive is checked, started again after.
# The same names the runtime's NAS check uses (runtime/src/shared.json).
WRITERS = tuple(SHARED['writers'])
NAS_WATCH = SHARED['nas_watch']['service']
NAS_WATCH_STATE = Path(SHARED['nas_watch']['state'])
NAS_WATCH_LOCK = SHARED['nas_watch']['lock']  # its record's lock (nas_watch.rs state_lock)
PROBE_DIR = SHARED['nas_watch']['probe_dir']


WRITE_WAIT = 20  # seconds a test write may take (as nas_watch.rs): a NAS away makes it wait


def takes_writes(folder, wait=WRITE_WAIT):
    """A small file written, synced and removed at the drive's top (nas_watch.rs does the
    same): Linux still shows an aborted ext4 as mounted read-write, so only a write tells.
    A write still waiting after `wait` seconds (the NAS away, within its ten-minute wait)
    stops the check with a message instead of freezing the menu."""
    import threading

    # A daemon thread: quitting the menu never waits for a write still stuck (a thread
    # pool's threads would be waited for at exit).
    answered, answer = threading.Event(), {}

    def write():
        answer['writes'] = test_write(folder)
        answered.set()

    threading.Thread(target=write, daemon=True).start()
    if not answered.wait(wait):
        raise RuntimeError(
            f'A test write to {folder} is still waiting after {wait} s: the network storage box is not answering '
            '(writes wait up to ten minutes for it). Check it is on and connected, then choose this again.'
        )
    return answer['writes']


def test_write(folder):
    """takes_writes' write itself: True when it worked."""
    probe = Path(folder) / PROBE_DIR
    try:
        probe.mkdir(mode=0o700, exist_ok=True)
        if probe.is_symlink():
            return False
        target = probe / f'menu-{os.getpid()}'
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, b'NekoServer checks that this drive takes writes\n')
            os.fsync(fd)
        finally:
            os.close(fd)
        target.unlink()
        return True
    except OSError:
        return False


def ext4_errors(folder, sys_ext4=Path('/sys/fs/ext4')):
    """The errors Linux counted on the ext4 filesystem mounted at `folder` (common.rs
    ext4_errors): kept until the filesystem is checked and repaired. 0 when unknown."""
    source = (findmnt('SOURCE', folder) or '').split('[')[0]
    if not source.startswith('/dev/'):
        return 0
    try:
        return int((sys_ext4 / Path(os.path.realpath(source)).name / 'errors_count').read_text().strip())
    except (OSError, ValueError):
        return 0


def drive_rows(config):
    """(name, folder, its settings) of the SSD and the media drive."""
    storage = config.get('storage', {})
    return [
        ('the apps drive', Path(config['data_mount']), storage.get('data_ssd', {})),
        ('the media drive', Path(config['media_mount']), storage.get('media_hdd', {})),
    ]


AT_WORK = 'activating,deactivating,reloading'


def setup_lock_is_ours(lock=None):
    """True when this very process holds setup's lock. install.sh takes the lock before it
    starts the recovery menu (installer.py --recover inherits the open file), so the menu
    holds it for as long as it is open: a try of the lock from inside the menu fails, and
    must not be read as "Setup is running"."""
    if lock is None:
        lock = SHARED['setup_lock']
    try:
        wanted = os.stat(lock)
    except OSError:
        return False
    for name in os.listdir('/proc/self/fd'):
        try:
            opened = os.fstat(int(name))
        except (OSError, ValueError):
            continue
        if (opened.st_dev, opened.st_ino) == (wanted.st_dev, wanted.st_ino):
            return True
    return False


def repair_blocked(config, run=subprocess.run):
    """Why a drive can't be checked now, or None: a drive move, an upgrade, an unfinished
    app update, setup, or a backup or job at work: a repair stops the apps and unmounts
    the drive, which must not happen under any of them. The backups' lock is on the SSD,
    so it is only tried here, never held: holding it would keep the SSD from unmounting."""
    import upgrade

    recovery = Path(config['data_mount']) / 'installer/recovery.lock'
    # Setup's lock is left out when this menu holds it itself (see setup_lock_is_ours):
    # tried here, the menu would count as the running setup and refuse every time.
    setup_lock = None if setup_lock_is_ours() else upgrade.SETUP_LOCK
    busy = upgrade.nothing_at_work(lock=setup_lock, recovery=recovery if recovery.parent.is_dir() else None)
    if busy:
        return busy
    listed = run(
        ['systemctl', 'list-units', '--plain', '--no-legend', '--state=' + AT_WORK, 'nekoserver-*'],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    working = [line.split()[0] for line in (listed.stdout or '').splitlines() if line.split()]
    working = [unit for unit in working if unit != NAS_WATCH]
    return (
        counted(len(working), TASKS_RUNNING, units=listing([technical(unit) for unit in working])) if working else None
    )


# NekoServer's own tasks that are running, said where a check or repair must wait for them.
TASKS_RUNNING = {
    'one': 'A NekoServer task is running ({units})',
    'other': 'Some NekoServer tasks are running ({units})',
}


CHECK, REPAIR = 'check', 'repair'  # section 3's two actions on a drive
# A shared folder's filesystem is on the machine that shares it: never checked or repaired from here.
SHARES = ('nfs', 'nfs4', 'cifs', 'smb3', 'smbfs', 'fuse.sshfs', '9p')


def check_read_only(
    config, prompt, output, run=subprocess.run, writes=takes_writes, errors=ext4_errors, hold=None, action=CHECK
):
    """See checked_drive: the same, holding the operation lock (in /run, which drive moves
    and upgrades take too) from start to end, so none of them can start meanwhile."""
    held = (hold or hold_operation)(OPERATION_LOCK)
    if held is None:
        output(OPERATION_BUSY + '. Choose this again once it has finished.')
        return
    with held:
        checked_drive(config, prompt, output, run, writes, errors, action)


def mounted_drive(folder, run):
    """(device, kind of filesystem, UUID) of what is mounted at `folder` now, each '' when
    it can't be told: what is shown, and what the check or repair would work on."""
    shown = run(
        ['findmnt', '-rno', 'SOURCE,FSTYPE,UUID', '--mountpoint', str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    lines = (shown.stdout or '').strip().splitlines()
    found = lines[-1].split() if lines else []  # mounts stacked on one folder: the last is in use
    return tuple((found + ['', '', ''])[:3])


def on_the_drive(config, folder):
    """What NekoServer keeps on the drive mounted at `folder`, in words."""
    if Path(folder) == Path(config['data_mount']):
        return 'the apps themselves, their settings and their databases'
    return 'films, shows and music, and the backups NekoServer keeps there'


# A drive's problem in drive_facts: whether it takes new files, then Linux's count of errors.
TAKES_FILES = 'It takes new files.'
NO_NEW_FILES = 'It does NOT take new files any more.'
ERRORS_COUNTED = {'one': 'Linux counted {count} error on it.', 'other': 'Linux counted {count} errors on it.'}


def drive_facts(name, folder, found, config, writes, errors):
    """The exact drive a check or repair is about, and what it costs: said before the question."""
    device, fstype, uuid = found
    problem = (TAKES_FILES if writes(folder) else NO_NEW_FILES) + ' ' + counted(errors(folder), ERRORS_COUNTED)
    return [
        f'\nThe drive: {name}',
        f'  Device:       {device or "unknown"}' + (f' (identity {uuid})' if uuid else ''),
        f'  Connected at: {folder} (formatted as {fstype or "unknown"})',
        f'  Holds:        {on_the_drive(config, folder)}',
        f'  Problem:      {problem}',
        '  Apps:         EVERY app is stopped while this runs, the ones on the other drive too, and so are the '
        'shared folders (Samba). Nothing can be watched, uploaded or downloaded meanwhile.',
        '  How long:     a few minutes on a small drive, an hour or more on a large or badly damaged one.',
    ]


SHARED_FOLDER = (
    'NekoServer never checks or repairs a shared folder from this server: the drive behind it belongs to the '
    'network storage box (NAS), and only the NAS can check it.'
)


# A drive that needs no check or repair, or that can't be looked at: said per action.
DRIVE_AWAY = (
    'Not checked: {name} ({folder}) is not plugged in, or your server cannot open it. Plug it in, then run  sudo '
    'bash install.sh . Setup opens the drives and says if one is not the one chosen.'
)
BOTH_FINE = {
    CHECK: 'Both drives take new files, and Linux counted no errors on them: there is nothing to check.',
    REPAIR: 'Both drives take new files, and Linux counted no errors on them: there is nothing to repair.',
}
ONE_FINE = {
    CHECK: 'Linux counted no errors on {name}, and it takes new files: there is nothing to check.',
    REPAIR: 'Linux counted no errors on {name}, and it takes new files: there is nothing to repair.',
}


def nothing_to_do(rows, action, output):
    """No mounted drive needs a check or repair: said for each drive, as it is. A drive
    that is not mounted is named, never counted as one that takes new files."""
    away = [(name, folder) for name, folder, _ in rows if not is_mount_point(folder)]
    for name, folder in away:
        output(filled(DRIVE_AWAY, name=name, folder=technical(str(folder))))
    if not away:
        output(BOTH_FINE[action])
    elif len(away) < len(rows):
        here = next(name for name, folder, _ in rows if is_mount_point(folder))
        output(filled(ONE_FINE[action], name=here))


def not_now(config, uuid, folder, run):
    """Why the drive can't be unmounted now, as the sentence to say: another task is at work,
    or it is mounted in another place too. None when nothing is in the way."""
    busy = repair_blocked(config, run)
    if busy:
        return filled('{busy}. Choose this again once it has finished. Nothing was changed.', busy=busy)
    elsewhere = also_connected(uuid, folder, run)
    return elsewhere + ' Nothing was changed: the apps keep running.' if elsewhere else None


def checked_drive(config, prompt, output, run, writes, errors, action=CHECK):
    """Section 3, for a drive Linux stopped writing to after errors (a NAS away for over
    ten minutes, a loose cable). Two separate actions, each with its own approval, asked
    before anything is stopped:
    a check (CHECK) only looks (e2fsck -n) and changes nothing on the drive;
    a repair (REPAIR) changes the drive (e2fsck -p) and is approved by typing its name.
    For either, the apps are stopped and the drive is unmounted (never by force); a drive
    that is still mounted anywhere is never touched, and a shared folder never at all."""
    rows = drive_rows(config)
    failing = [(n, f, r) for n, f, r in rows if is_mount_point(f) and (not writes(f) or errors(f))]
    if not failing:
        nothing_to_do(rows, action, output)
        return
    name, folder, record = failing[0]
    export = nfs_exports.export_of(record)
    # A share by the settings is never even looked at; else what is mounted there decides.
    found = ('', '', '') if export else mounted_drive(folder, run)
    if export or found[1] in SHARES:
        say(
            output,
            '\n'
            + filled(
                'The folder {folder} ({name}) is shared by the NAS ({export}), and it does not take new files.',
                folder=technical(str(folder)),
                name=name,
                export=technical(export or found[0]),
            ),
            SHARED_FOLDER,
            'On the NAS, check that its disks are healthy, that the volume is not full or read-only,',
            'and that this server still has read and write access to the shared folder.',
            'The apps start again by themselves once it takes new files. Nothing was changed.',
        )
        return
    uuid, fstype = named_drive(name, folder, record, found)
    say(output, *drive_facts(name, folder, found, config, writes, errors))
    if not drive_approved(action, found[0], fstype, prompt, output):
        output('Nothing was changed: the apps keep running and the drive is as it was.')
        return
    in_the_way = not_now(config, uuid, folder, run)
    if in_the_way:
        output(in_the_way)
        return
    timers = stopped_timers(run)
    run(['systemctl', 'stop', *WRITERS], capture_output=True, text=True, timeout=600, check=False)
    unmounted(folder, run)
    device = f'/dev/disk/by-uuid/{uuid}'
    not_mounted(uuid, found[0], run)
    if fstype != 'ext4':
        raise RuntimeError(
            f'The apps are stopped and {folder} is disconnected, as its own tool needs. Now run  '
            f'{own_tool(action, fstype, device)} . Then run  sudo bash install.sh  to connect it again and start '
            'the apps.'
        )
    damaged = looked_at(device, output, run) if action == CHECK else repaired(device, output, run)
    mounted_again(folder, run, writes if not damaged else None)
    if damaged:
        say(
            output,
            f'The check found damage on {found[0]}. Nothing on the drive was changed.',
            f'It is connected again at {folder}, so you can copy what you can\'t lose to another drive.',
            'The apps stay stopped, so that they write nothing more to a damaged drive.',
            'Next: choose "Repair a drive" in this menu. To start the apps without a repair, run  sudo bash install.sh',
        )
        return
    output(
        f'{folder}: the check found no damage. It is connected again and takes new files.'
        if action == CHECK
        else f'{folder} is repaired, connected again and takes new files.'
    )
    if timers:
        run(['systemctl', 'start', *timers], capture_output=True, text=True, timeout=300, check=False)
    start_apps(run, output, config)


def stopped_timers(run):
    """NekoServer's timers that are switched on, stopped, and returned to be started again
    after a check that found nothing: a job one of them starts meanwhile needs the drive, and
    systemd would mount it again in the middle of the check (which then reads a drive in use
    and reports damage that is not there). Stopped they stay after damage or an error, until
    a later check or repair ends well or sudo bash install.sh starts everything again; each
    is listed by being switched on, so one an earlier check stopped is started again too.
    The outside heartbeat (as through a move) and the phone alerts touch no drive and keep
    ticking, so the server is never reported down meanwhile and alerts still come after damage."""
    from migrate import HEARTBEAT

    listed = run(
        ['systemctl', 'list-unit-files', '--plain', '--no-legend', '--type=timer', '--state=enabled', 'nekoserver-*'],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    ticking = (*HEARTBEAT, 'nekoserver-notifications.timer')
    timers = [line.split()[0] for line in (listed.stdout or '').splitlines() if line.split()]
    timers = [timer for timer in timers if timer not in ticking]
    if timers:
        run(['systemctl', 'stop', *timers], capture_output=True, text=True, timeout=600, check=False)
    return timers


def named_drive(name, folder, record, found):
    """(UUID, filesystem) of the drive the settings name for `folder`, checked to be the
    one mounted there (`found`: mounted_drive's answer). Raises when it is not."""
    uuid, fstype = record.get('uuid', ''), record.get('fstype', '')
    if not re.fullmatch(r'[A-Za-z0-9-]{8,80}', uuid or ''):
        raise RuntimeError(
            f'{name} has no drive identity in the settings ("uuid" under "storage" in my-config.json), so it '
            'cannot be checked. Nothing was changed. lsblk -f shows the UUID of the drive: put it back there, then '
            'choose this again.'
        )
    if found[2] != uuid:
        # Another drive mounted there (or settings out of date): unmounting one filesystem
        # and checking another, the saved UUID's, must never happen.
        raise RuntimeError(
            f'{folder} holds another drive than the settings name (UUID {found[2] or "unknown"}, '
            f'not {uuid}). Nothing was changed. Run  sudo bash install.sh  so setup sees which drive it is.'
        )
    return uuid, fstype


def own_tool(action, fstype, device):
    """The command that checks (or repairs) a drive NekoServer does not check itself."""
    tools = {
        ('xfs', CHECK): f'sudo xfs_repair -n {device}',
        ('xfs', REPAIR): f'sudo xfs_repair {device}',
        ('btrfs', CHECK): f'sudo btrfs check {device}',
        ('btrfs', REPAIR): f'sudo btrfs check {device}',
    }
    return tools.get((fstype, action), f'the checking tool of {fstype or "its kind of formatting"}')


# A drive NekoServer does not check or repair itself (drive_approved).
OWN_TOOL_NEEDED = {
    CHECK: 'NekoServer checks only drives formatted as ext4 itself. This one is formatted as {fstype}.',
    REPAIR: 'NekoServer repairs only drives formatted as ext4 itself. This one is formatted as {fstype}.',
}


def drive_approved(action, device, fstype, prompt, output):
    """The approval of a check or of a repair, asked before anything is stopped. A check: a
    typed yes. A repair: the drive's own name typed out, after the warning; Enter alone,
    "yes" or anything else leaves the drive as it is."""
    import questions

    if fstype != 'ext4':
        say(
            output,
            filled(OWN_TOOL_NEEDED[action], fstype=technical(fstype or 'unknown')),
            'It can stop the apps and disconnect the drive for you, then show the command to run for it.',
        )
    if action == CHECK:
        return asked('check_drive', prompt, output)
    name = Path(device).name
    if not name:
        raise RuntimeError('the drive\'s device name could not be read, so a repair cannot be approved')
    say(
        output,
        '\nWhat a repair does: it rewrites parts of the drive\'s filing system, the index that says where every',
        'file is. It can NOT be undone. A file that was damaged can come back empty, cut short, or be moved to a',
        'folder named lost+found under a number instead of its name. Some may be lost.',
        'First copy anything on this drive that you can\'t lose and that has no backup to another drive. Run',
        f'"{CHECK_NAME}" first if you have not: it shows the damage and changes nothing.',
    )
    return questions.ask('repair_drive', prompt, name=name).strip() == name


def also_connected(uuid, folder, run):
    """Why the drive can not be disconnected at `folder` alone, or None: it is also connected
    elsewhere (a second folder of a drive that holds both the apps and the media, or the
    disk Linux runs from), or another drive is mounted inside it (a media folder of the
    person's, backups on an extra drive, apps on another drive) or from it (Family Nest's
    slots, whose disk images are on it), which Linux will not unmount it under. Asked
    before anything is stopped, so a check that could never go on leaves the apps running.
    Docker's own mounts in its folder on the drive (overlay, tmpfs) are left out: they go
    when the apps stop."""
    found = []
    for where in (['-S', f'UUID={uuid}'], ['-R', str(folder)]):
        said = run(
            ['findmnt', '-rno', 'TARGET,FSTYPE', *where], capture_output=True, text=True, timeout=30, check=False
        ).stdout
        found += [row[0] for row in map(str.split, (said or '').splitlines()) if row[-1] not in ('overlay', 'tmpfs')]
    others = [t for t in dict.fromkeys(found + nest_slots(folder)) if t != str(folder)]
    if not others:
        return None
    return filled(
        '{folder} cannot be disconnected on its own: it is also connected, or holds another drive, at {others}. '
        'Start the server from a Linux USB stick and check the drive there with e2fsck instead.',
        folder=technical(str(folder)),
        others=listing([technical(other) for other in others]),
    )


def not_mounted(uuid, device, run):
    """Refuse to go on while the drive is still mounted anywhere (a second folder of it
    connected elsewhere, an unmount that did not take): a check or repair of a drive in
    use reads it wrongly, and a repair would damage it."""
    still = run(
        ['findmnt', '-rno', 'TARGET', '-S', f'UUID={uuid}'], capture_output=True, text=True, timeout=30, check=False
    )
    where = (still.stdout or '').split()
    if where:
        raise RuntimeError(
            filled(
                '{device} is still open at {where}, so it was NOT checked or repaired: NekoServer never does that '
                'on a drive in use. Nothing on the drive was changed. The apps stay stopped. Run  sudo bash '
                'install.sh  to connect everything again and start them.',
                device=technical(device),
                where=listing([technical(place) for place in where]),
            )
        )


def unmounted(folder, run):
    """The drive unmounted, never by force: a program still using it is named."""
    done = run(['umount', str(folder)], capture_output=True, text=True, timeout=120, check=False)
    if done.returncode:
        users = run(['fuser', '-vm', str(folder)], capture_output=True, text=True, timeout=30, check=False)
        raise RuntimeError(
            f'{folder} could not be closed ({(done.stderr or "").strip()[:200]}). A program still uses it:\n'
            + ((users.stderr or '') + (users.stdout or '')).strip()[:1500]
            + '\nClose it (or restart the server), then choose this again. The apps stay stopped until then.'
        )


FSCK_HOURS = 6  # the longest a check or repair is waited for

# A check or repair given up after FSCK_HOURS, said with what is left as it is.
FSCK_TIMED_OUT = (
    'the {program} did not finish within {hours} hours, so NekoServer stopped it. {state} The apps stay stopped. '
    'Run  sudo bash install.sh  to connect the drive again and start them. A drive this slow is often failing, '
    'so copy what you can\'t lose from it first.'
)


def fsck(argv, program, state, run):
    """e2fsck run on the unmounted drive, its output kept. Its input is closed: its words
    are not shown while it runs, so a question it asked (an unusual e2fsck, a drive
    mounted meanwhile) would wait unseen for hours. Given up after FSCK_HOURS, said in
    words, not as Python's "Command [...] timed out"."""
    try:
        return run(
            argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=FSCK_HOURS * 3600, check=False
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(FSCK_TIMED_OUT.format(program=program, hours=FSCK_HOURS, state=state)) from None


def looked_at(device, output, run):
    """The unmounted ext4 drive only looked at (e2fsck -n opens it read-only and answers
    "no" to every fix): True when it found damage, False when it found none."""
    output('Checking, without changing anything (on a large drive this takes a few minutes)...')
    fsck_run = fsck(['e2fsck', '-f', '-n', device], 'check', 'Nothing on the drive was changed.', run)
    output((fsck_run.stdout or '').strip()[-1500:])
    # 0: no damage. 4: damage found and, as asked, left as it is. Anything else (8 and up:
    # the check itself could not run; a negative code: it was stopped) is not an answer.
    if fsck_run.returncode not in (0, 4):
        raise RuntimeError(
            f'the check could not be done (the checking program, e2fsck, stopped with code {fsck_run.returncode}). '
            'Nothing on the drive was changed. The apps stay stopped. Run  sudo bash install.sh  to connect the '
            'drive again and start them.'
        )
    return fsck_run.returncode == 4


def repaired(device, output, run):
    """The unmounted ext4 drive repaired (e2fsck -p: the fixes it makes without asking).
    Returns False (no damage is left) once it finished."""
    output('Repairing (on a large drive this takes a few minutes)...')
    state = 'The drive may be repaired in part only, and it stays disconnected.'
    fsck_run = fsck(['e2fsck', '-f', '-p', device], 'repair', state, run)
    output((fsck_run.stdout or '').strip()[-1500:])
    # 0: clean, 1: repaired, 2: repaired, restart advised. Anything else, also a negative
    # code (e2fsck killed part-way), is not a finished repair.
    code = fsck_run.returncode
    if code not in (0, 1, 2):
        raise RuntimeError(repair_failed(code, device))
    return False


def repair_failed(code, device):
    """What a repair that did not finish means, by e2fsck's exit code: 4 is damage it
    leaves for a person to approve; 8 and up is e2fsck unable to work on the drive at all
    (a damaged start of the filesystem, a device that does not answer). The two are said
    apart."""
    after = 'Then run  sudo bash install.sh  to connect the drive again and start the apps.'
    if code < 0 or 4 <= code < 8:
        what = (
            'was stopped before it finished'
            if code < 0
            else f'found problems it does not fix without asking (exit {code})'
        )
        then = f'Run  sudo e2fsck -f {device}  yourself: it asks before each change.'
    else:
        what = f'could not work on the drive at all (exit {code}; its words are above)'
        then = (
            'The drive may be failing or not answering, or the start of its filing system is damaged. Copy what you '
            'can from it if it still opens, and ask for help with the words above (SUPPORT.md).'
        )
    return f'the repair program (e2fsck) {what}. The drive is not repaired, and it stays disconnected with the apps stopped. {then} {after}'


def mounted_again(folder, run, writes):
    """The drive mounted again by its own mount unit, and taking writes (`writes` None: not
    tried, after a check that found damage)."""
    unit = run(
        ['systemd-escape', '--path', '--suffix=mount', str(folder)],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    ).stdout.strip()
    run(['systemctl', 'start', unit], capture_output=True, text=True, timeout=300, check=True)
    if writes is not None and not writes(folder):
        raise RuntimeError(
            f'{folder} is open again but still does not take writes. Check the drive (or the NAS) and its cable'
        )


def nas_main_drive(config):
    """True when the SSD or the HDD is on a NAS (the NAS check starts the apps then). Only the
    backup drive there: the apps are started here, as the NAS check has no drive to look
    at then and would never lift its hold."""
    return any(isinstance(r, dict) and r.get('network') for r in (config or {}).get('storage', {}).values())


# Services that did not start again after a check or repair (start_apps).
NOT_STARTED = {
    'one': '{units} did not start again. Its log says why:  journalctl -u {first}',
    'other': '{units} did not start again. The log of each says why, for example:  journalctl -u {first}',
}


def start_apps(run, output, config=None):
    """The apps started again: through the NAS check when it is there (it starts them only
    once every drive on the NAS takes writes, through the drive-return checks), else the
    services that write to the drives, those switched on."""
    if nas_main_drive(config) and Path('/etc/systemd/system', NAS_WATCH).is_file():
        # Under the check's own lock (a check at work would write over the note), then a
        # check of its own, which starts them through the drive checks.
        with open(NAS_WATCH_LOCK, 'a') as turn:
            fcntl.flock(turn, fcntl.LOCK_EX)
            saved = nas_watch_state()
            atomic_json(NAS_WATCH_STATE, {**saved, 'held': True})
        ran = run(['systemctl', 'start', NAS_WATCH], capture_output=True, text=True, timeout=1200, check=False)
        if ran.returncode or nas_watch_state().get('held'):
            output(
                'The apps were not started yet: the NAS check refused (see  journalctl -u '
                f'{NAS_WATCH} ). They start by themselves once every drive on the NAS checks out.'
            )
            return
    else:
        failed = [
            unit
            for unit in WRITERS
            if run(['systemctl', 'is-enabled', '--quiet', unit], timeout=30, check=False).returncode == 0
            and run(['systemctl', 'start', unit], capture_output=True, text=True, timeout=300, check=False).returncode
        ]
        if failed:
            output(
                counted(
                    len(failed),
                    NOT_STARTED,
                    units=listing([technical(unit) for unit in failed]),
                    first=technical(failed[0]),
                )
            )
            return
    output('The apps are started again.')


def nas_watch_state():
    """What the NAS check wrote last ({} when nothing, or it can't be read)."""
    return json_object(NAS_WATCH_STATE)


def repair_backups(config, prompt, output):
    """Fix the files the checksum checks reported, from a copy that still matches. Only
    drives that are the ones the settings name are read or written (see Tree)."""
    from recovery_tools import lock

    sections = integrity_sections(config)
    work = {name: listed(sections.get(name, {})) for name in INTEGRITY_SECTIONS}
    if not any(work.values()):
        output('The last checksum checks found nothing to repair.')
        return
    aside = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    counts = {
        'the photo copy on the media drive': len(work['archive']),
        'the photo copy on the USB backup drive': len(work['usb_photos']),
        'the Nextcloud copy on the USB backup drive': len(work['usb_nextcloud']),
    }
    say(
        output,
        '\n' + FIX_NAME,
        'The last checks found backup copies that are damaged or missing:',
        *(f'  {file_count(count)} in {place}' for place, count in counts.items() if count),
        'Each one is compared with the checksum recorded when it was backed up, and',
        'replaced by a copy that still matches it: the other backup\'s, or your own file in the app.',
        'A damaged copy is moved to a folder named "neko-damaged" on the same drive, where it is kept, not deleted.',
        'Your own photos and files in the apps are only read. No app is stopped.',
    )
    if not asked('fix_copies', prompt, output):
        output('Nothing was changed.')
        return
    resolved = {name: [] for name in work}
    hints = reported_sums(sections)
    with lock(config, changes_apps=False), Usb(config, writable=True) as usb:
        trees = open_trees(config, usb, output)
        try:
            for job in repair_jobs(config, work, trees, output):
                repair_job(job, hints, (prompt, output, aside), resolved)
        finally:
            # Closed before the USB drive is unmounted: an open folder would keep it busy.
            for tree in trees.values():
                tree.close()
    clear_resolved(config, resolved)
    say(output, '\nDone. The next backup run checks everything again.')


def clear_resolved(config, resolved):
    """Take repaired files off the dashboard's list until the next check runs (on the SSD
    the settings name only)."""
    path = Path(config['data_mount']) / INTEGRITY_REPORT
    try:
        value = json.loads(path.read_text()) if ssd_ready(config) else None
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict):
        return
    for name, keys in resolved.items():
        section = value.get('sections', {}).get(name)
        if isinstance(section, dict) and keys:
            drop_resolved(section, keys)
    atomic_json(path, value)


def drop_resolved(section, keys):
    """One integrity section without the repaired files `keys` (lists, counts, checksums)."""
    for kind in PROBLEM_LISTS:
        rows = section.get(kind, [])
        section[kind] = [k for k in rows if k not in keys]
        counts = section.setdefault('counts', {})
        counts[kind] = max(0, counts.get(kind, len(rows)) - (len(rows) - len(section[kind])))
    if isinstance(section.get(CHECKSUMS), dict):
        section[CHECKSUMS] = {k: v for k, v in section[CHECKSUMS].items() if k not in keys}


def settings(config_path=None, output=None):
    """The chosen settings file (--config), else my-config.json, else the settings of the
    server set up here (a release folder fresh from git pull has none), else config.json."""
    candidates = [settings_path(config_path)] if config_path else [ROOT / 'my-config.json']
    if not config_path and not candidates[0].is_file():
        import wizard

        earlier = wizard.earlier_settings(ROOT)
        if earlier is not None:
            if output:
                output('Using the settings of the server set up here: ' + str(earlier))
            candidates.append(earlier)
        candidates.append(ROOT / 'config.json')
    for path in candidates:
        if path.is_file():
            config = json.loads(path.read_text())
            # The Drives page's places; the release's own example stays as it is.
            take_places(config, [] if path == ROOT / 'config.json' else [path], out=output or print)
            return config
    raise RuntimeError(
        filled(
            'No settings file was found. NekoServer looked for {files}.',
            files=listing([technical(str(p)) for p in candidates], 'or'),
        )
    )


def stop_on_sigterm():
    """A terminal closed or a `kill` ends the menu the way Ctrl+C does: the USB drive it
    mounted is unmounted again (left mounted read-only, the weekly copy could not use it)."""

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)


NO_SETTINGS = (
    'No NekoServer settings were found on this server: there is no my-config.json next to install.sh, and '
    'no copy of it on the apps drive (on a new Linux the apps drive is not open yet). Without them this menu does not know '
    'your drives, so it cannot find their backups. Put your saved settings file next to install.sh as '
    'my-config.json, or take setup\'s copy from the apps drive as RECOVERY.md says ("Replace the OS and reattach the '
    'existing store", "If you did not save the settings file"), then run  sudo bash install.sh --recover  again.'
)


def names_drives(config):
    """Whether the settings name any drive: the release's own config.json names none (its
    UUIDs are empty) until setup has chosen them."""
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    drives = [storage.get('data_ssd'), storage.get('media_hdd')]
    return any(isinstance(drive, dict) and drive.get('uuid') for drive in drives)


def run(prompt=input, output=print, config_path=None):
    if os.geteuid() != 0:
        output('Run it with sudo:  sudo bash install.sh --recover')
        return 2
    stop_on_sigterm()
    config = settings(config_path, output)
    if not names_drives(config):
        # A fresh download: the release's own settings, which name no drive. Said so, not
        # as "The HDD is not mounted" of a drive that is plugged in.
        output(NO_SETTINGS)
        return 2
    if prompt is not builtins.input:
        return menu_loop(config, prompt, output)  # asked by a test, or another program: no window
    import setup_gui

    # With a desktop, the setup window shows the menu too and either place answers;
    # without one, or with a broken one, the terminal alone.
    with setup_gui.session('NekoServer recovery', config, output):
        return menu_loop(config, prompt, output)


# ---- from backup cards: the restore tool every card carries ------------------------------
# The release's own copy of the tool: the same program as NekoBackup/tools/neko-restore.py
# on the card. The one on the card is never run here as root: anyone who held the card
# could have changed it.
RESTORE_TOOL = ROOT / 'neko_restore.py'
NO_CARD = (
    'No backup card is plugged in and open. Plug one in. On the desktop it opens by itself. '
    'Without a desktop, open it read-only (lsblk -f shows its name, sdb1 say):',
    '  sudo mkdir -p /mnt/card && sudo mount -o ro /dev/sdb1 /mnt/card',
    'then choose this again.',
)


def unescaped(field):
    """A mount point as /proc/self/mounts writes it ("My\\040Card" for "My Card")."""
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), field)


def plugged_cards(mounts='/proc/self/mounts'):
    import neko_restore  # where it reads a card with --card: mounted there only

    """The folders where a backup card is mounted now: a NekoBackup folder with its
    identity.json at the top of a mount under /media, /run/media or /mnt."""
    try:
        lines = Path(mounts).read_text().splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        parts = line.split()
        if len(parts) < 2:
            continue
        where = unescaped(parts[1])
        if where.startswith(neko_restore.CARD_ROOTS) and (Path(where) / 'NekoBackup' / 'identity.json').is_file():
            found.append(where)
    return sorted(set(found))


def card_tool(card, *args, capture=True):
    """The restore tool on `card`: (exit status, what it said). 0: all fine; 1: something
    was damaged, missing, skipped or not restored (its lines say what); 2: the card or
    the command could not be used."""
    done = subprocess.run(
        [sys.executable, str(RESTORE_TOOL), '--card', str(card), *args],
        capture_output=capture,
        text=True,
        timeout=None,
        check=False,
    )
    return done.returncode, ((done.stdout or '') + (done.stderr or '')).strip()


# The card restore's question, in the setup window's words, and what Enter alone takes.
CARD_WORD_ASKED = 'Only files whose folder or name holds this word'
EVERY_CARD_FILE = 'every file on the card'


def restore_from_cards(config, prompt, output, mounts='/proc/self/mounts'):
    """The files of one backup card, into a new folder, with the tool the card carries
    (CARD-RECOVERY.md is the way without NekoServer). Nothing on the card or on the
    server is changed; a file whose place is taken is skipped, never overwritten."""
    cards = plugged_cards(mounts)
    if not cards:
        say(output, *NO_CARD)
        return
    card = cards[0] if len(cards) == 1 else choose('Which card?', [(c, c) for c in cards], prompt, output)
    if card is None:
        return
    status, info = card_tool(card, 'info')
    if status == 2:
        output('That card cannot be read: ' + (info.splitlines()[-1] if info else 'the tool said nothing'))
        return
    say(output, '', info)
    with setup_progress.asked_as('text', CARD_WORD_ASKED, default=EVERY_CARD_FILE):
        word = prompt('Only files whose folder or name holds this word (press Enter for every file on the card): ')
    word = (word or '').strip()
    target = restore_target(config, f'card-{stamp()}', prompt, output)
    if target is None:
        output(NOTHING_RESTORED)
        return
    rows = [
        ('Restore', FROM_CARDS),
        ('From', f'the card mounted at {card}'),
        (WHICH_FILES, f'those with "{word}" in their folder or name' if word else 'every file on this card'),
        ('Into', f'{target} (a new folder; each file is checked against its checksum)'),
        ('Overwritten', 'nothing. Nothing on the card or in your apps is changed.'),
        APPS_KEEP_RUNNING,
    ]
    if not review(rows, prompt, output):
        output(NOTHING_RESTORED)
        return
    make_home(config, target)
    Path(target).mkdir(parents=True, exist_ok=True)
    output(COPYING)
    args = ['restore', str(target), *(['--search', word] if word else [])]
    with part_way(target, output):
        status, _ = card_tool(card, *args, capture=False)
    # Photos and documents are for you to open from your own account, as after a photo or
    # Nextcloud restore: the tool runs as root and the restore folder is root's only, so
    # without this the desktop user could not open them.
    given = handed_over(config, target)
    if status == 0:
        say(
            output,
            f'\nDone: the files are in {target}.',
            *given,
            'The other cards of the set hold the rest: plug in the next one and choose this again.',
        )
    else:
        say(
            output,
            f'\nThe restore into {target} finished, but not every file came back: the lines above say which and why.',
            *given,
            'Files whose place was taken were skipped, never overwritten (CARD-RECOVERY.md, "Restore").',
        )


RESTORES = {
    'photos': restore_photos,
    'cloud': restore_cloud,
    'passwords': restore_passwords,
    'apps': lambda c, p, o: restore_nightly(c, 'apps', p, o),
    'host': lambda c, p, o: restore_nightly(c, 'host', p, o),
    'music': restore_music,
    'monthly': restore_monthly,
    'cards': restore_from_cards,
}
DRIVE_ACTIONS = {
    'check': check_read_only,
    'repair': lambda c, p, o: check_read_only(c, p, o, action=REPAIR),
    'copies': repair_backups,
}


# The restores whose backups the HDD keeps, and those of them the USB drive may hold too.
# Without the HDD, "no backup found" would read as "no backup was ever made".
KEPT_ON_HDD = {'photos', 'passwords', 'apps', 'host', 'music', 'monthly'}
ALSO_ON_USB = {'photos', 'passwords', 'apps'}
HDD_AWAY = (
    'Your server cannot open the media drive at {mount}. It may be unplugged, or another drive may be there. '
    'So NekoServer cannot see the backups it stores on it. Plug it in (or restart the server), then choose this again.'
)


# Films, shows and music have no backup (README.md, "Backups"). Said where the list is,
# so someone who deleted a film is not left looking for a line that is never there.
NO_MEDIA_BACKUP = (
    'Films, shows and music are not backed up, so they are not in this list. A film or show',
    'deleted by mistake: search for it again in Radarr or Sonarr (if you use them), or copy it',
    'again from where you got it. Jellyfin\'s own settings (what you watched) are under "App settings".',
)
# The same where the nightly music backup ran: music is in the list.
NO_FILM_BACKUP = (
    'Films and shows are not backed up, so they are not in this list. A film or show deleted by',
    'mistake: search for it again in Radarr or Sonarr (if you use them), or copy it again from where',
    'you got it. Jellyfin\'s own settings (what you watched) are under "App settings". Your music is',
    'under "Music files", from its nightly backup.',
)


# Immich and Nextcloud keep what was deleted in their own trash for 30 days (their
# defaults; NekoServer does not change them). It is the quicker way back, and the only one
# for a photo or file newer than the last weekly backup, which no backup holds yet. So it
# is named before the backups.
TRASH_FIRST = (
    'Deleted a photo or a file in the last 30 days? Look in the app\'s own trash first: in Immich,',
    '"Trash" in the menu; in Nextcloud, "Deleted files" in Files. Restoring it there puts it back',
    'where it was, also one newer than the last weekly backup, which no backup holds yet.',
)


def restore_section(config, prompt, output):
    """Sections 1 and 2: what to restore is chosen here; each restore then asks for its
    backup, date, files and folder, shows the review, and writes only once approved."""
    say(
        output,
        '\nRestored files go into a new folder. Your current files stay in place and apps keep running.',
        'First choose what to restore, from which backup and where to. You then see all of it together and',
        'approve it once. Nothing is written before you approve.',
        'A restore brings back files, settings and databases. It does not reinstall Linux or your apps.',
    )
    if music_snapshots(config):
        say(output, *NO_FILM_BACKUP)
    elif media_group(config, 'movies') or media_group(config, 'music'):
        say(output, *NO_MEDIA_BACKUP)
    if media_group(config, 'photos') or nextcloud_on(config):
        say(output, *TRASH_FIRST)
    pick = choose('What would you like to restore?', menu(config), prompt, output)
    if pick is None:
        return
    if pick in KEPT_ON_HDD and not hdd_ready(config):
        output(HDD_AWAY.format(mount=config['media_mount']))
        if pick not in ALSO_ON_USB:
            return  # nowhere else to look
    RESTORES[pick](config, prompt, output)


def drive_section(config, prompt, output):
    """Section 3: a check, a repair and the fixing of backup copies, each its own action."""
    say(
        output,
        '\nA check and a repair are two different things. A check only looks. A repair changes the drive,',
        'so it has a warning and an approval of its own. Neither is started by choosing it here: each',
        'first shows the exact drive and asks.',
    )
    pick = choose(DRIVE_SECTION, DRIVE_MENU, prompt, output)
    if pick is not None:
        DRIVE_ACTIONS[pick](config, prompt, output)


# What to do about the system errors a restore or a check meets most (after their words).
SYSTEM_ERROR_ADVICE = {
    errno.EROFS: f'The drive takes no new files: choose a folder on another drive, or check it with "{CHECK_NAME}".',
    errno.ENOSPC: 'The drive is full. Free some space there, or choose a folder on another drive.',
}


def went_wrong(exc):
    """Why something in the menu did not go through, in words: a system error as its own
    description with the file it was about and, where there is one, what to do (Python's
    "[Errno 30] Read-only file system: '/mnt/usb'" said neither plainly)."""
    if isinstance(exc, OSError) and exc.strerror:
        where = f' ({exc.filename})' if exc.filename else ''
        advice = SYSTEM_ERROR_ADVICE.get(exc.errno)
        return exc.strerror + where + ('. ' + advice if advice else '')
    return str(exc)


DID_NOT_FINISH = "That didn't finish: {why}"
# The menu closed (Ctrl+C, Ctrl+D) after something was approved, or before anything was.
STOPPED_AFTER_APPROVAL = (
    'Recovery menu closed. NekoServer makes no further changes, and what was already restored or repaired '
    'stays as it is. If a drive check or repair was running, the apps may still be stopped: run  sudo bash '
    'install.sh  to connect the drives again and start them.'
)
STOPPED_BEFORE_APPROVAL = 'Recovery menu closed. Nothing was approved, so nothing was restored or repaired.'


def menu_loop(config, prompt, output):
    """The recovery menu itself: one restore, check or repair after another, until Quit."""
    say(
        output,
        '\nNekoServer recovery',
        'Choosing an item changes nothing yet. Before anything is restored or repaired, you see exactly what',
        'will happen and are asked to approve it. Pressing Enter alone never approves anything.',
    )
    name_incomplete(config, output)
    sections = {'restore': restore_section, 'drive': drive_section}
    # Something may have changed only once a question was answered yes: after only
    # looking around, "what was already restored or repaired stays" would name work never
    # done.
    before = APPROVALS[0]
    try:
        while True:
            pick = choose('What do you need to do?', SECTIONS, prompt, output, leave='Quit')
            if pick is None:
                output('Done.')
                return 0
            try:
                sections[pick](config, prompt, output)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                output(filled(DID_NOT_FINISH, why=went_wrong(exc)))
    except (EOFError, KeyboardInterrupt):
        # Restores and repairs finished before this stay as they are.
        output('\n' + (STOPPED_AFTER_APPROVAL if APPROVALS[0] > before else STOPPED_BEFORE_APPROVAL))
        return 1
