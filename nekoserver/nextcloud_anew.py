"""Setup brings Nextcloud back on a rebuilt server whose Nextcloud files are gone too: both drives
lost, say, with the USB backup drive left (bring_back.py). Its program and settings are in no
backup that is left, so setup installs a new Nextcloud of the same major version, puts every
person's files back from the USB backup drive, and loads the newest copy of the old database:
the accounts, calendars, contacts and shares. RECOVERY.md has the same steps for doing it by
hand ("Nextcloud's database"). With the files still here, nextcloud_restore.py does it instead.

Nextcloud is stopped meanwhile. The journal says how far it is, and a run cut off is finished by
the next one."""

import contextlib
import os
from pathlib import Path
import re
import stat
import subprocess

import account_store
import app_replace
import app_restore
import bring_back
import files_restore
import guided_setup
import nextcloud_restore as nextcloud
import old_logins
import questions
import saved_files
from bring_back_journal import ASIDE, BACK, HAS_DATA, NEXTCLOUD, PLACING, UNFINISHED, WAITING, WITHOUT, Journal
from neko_common import (
    app_named,
    atomic_write_at,
    checked_run,
    cloud_files,
    compose_up,
    ensure_directory,
    ensure_room,
    safe_path,
)
from postgres_copy import Postgres
from still_working import said_while
from translatable import counted, filled, technical

COPY = 'nextcloud_copy'  # the journal's name for the database copy to load (newest_copy)
USB_FILES = 'nextcloud'  # on the USB backup drive: a folder for each person (backup.rs)
USB_DUMPS = 'nextcloud-database'
KEYS_BACK = 'nextcloud_keys'  # in the journal: whether the old server's own keys came with the database
# What Nextcloud locks and checks what is in its database with (two-step sign-in, the sign-ins of
# phones and computers, saved passwords): without the old ones the old database's can't be read.
OWN_KEYS = ('secret', 'passwordsalt')
WAITED = 'nextcloud_waited'  # in the journal: a run ended with Nextcloud waiting for its files
NOBODY = ()  # what the USB backup drive gives when it holds nobody's files
WITHOUT_FILES = 'nextcloud_without_files'  # ... and the person said that the files are gone
LIST_FILE = 'reports/nextcloud-files-not-restored.txt'  # on the apps drive
DATABASE = 'nextcloud'  # the database and its administrator in Nextcloud's Compose file
STOP_SECONDS, UPGRADE_SECONDS = 300, 3600
UP_TO_DATE = 3  # occ upgrade's exit code when there is nothing to upgrade

FILES = files_restore.Words(
    "Nextcloud's files",
    "Nextcloud: bringing back everyone's files from the USB backup drive. Many files can take hours.",
    "Nextcloud: still bringing back everyone's files, {done} of {total} ({size} of {whole}).",
)
# How many accounts there are besides setup's own, and how many people signed in.
USED = (
    'SELECT (SELECT count(*) - 1 FROM oc_users) + '
    "(SELECT count(*) FROM oc_preferences WHERE appid = 'login' AND configkey = 'lastLogin')"
)
IN_USE = (
    'Nextcloud: someone uses the new one already, so setup left it as it is. Run  sudo bash install.sh  again: it asks '
    'whether to put the old one in its place.'
)
LOADING = 'Nextcloud: bringing back its accounts, calendars, contacts and shares from the backup of {date}.'
STILL_LOADING = 'Nextcloud: still bringing back its accounts, calendars, contacts and shares.'
LOADED = 'Nextcloud: its accounts, calendars, contacts and shares are back, from the backup of {date}.'
FILES_FIRST = (
    'Nextcloud waits for its files: its accounts, calendars, contacts and shares are in the backup, but the USB backup '
    'drive with the files is not connected. Connect it, then run  sudo bash install.sh  again: setup brings back both.'
)
GOES_ON = (
    'Nextcloud: the one on this server goes on working for now. Your old accounts, calendars, contacts and shares are in '
    'the backup, but the USB backup drive with the files is not connected. Connect it, then run  sudo bash install.sh  '
    'again: setup puts the old Nextcloud back.'
)
NO_FILES = 'Nextcloud: it comes back without its files, as you chose.'
ENCRYPTED = (
    "Nextcloud: the files of {person} are encrypted by Nextcloud itself, and no backup holds the keys. They can't be read "
    'any more, so setup does not bring them back.'
)
SOME_LOST = {
    'one': '{count} file in Nextcloud could not be brought back. Its name is in {list} .',
    'other': '{count} files in Nextcloud could not be brought back. Their names are in {list} .',
}
CHANGED = 'the copy of its database does not match its checksum, so it is damaged or was changed'
OTHER_VERSION = (
    'the copy of its database was made by Nextcloud {made}, and another version is installed here. A copy goes back only '
    'into the same major version (the first number)'
)
NOT_UPGRADED = 'its old database could not be brought up to the version installed here (occ upgrade: error {code})'
NO_ACCOUNT = "its settings don't name the account it uses for its database"
ONLY_WITH_YOU = (
    "Nextcloud's accounts and files are in the backup, and setup brings them back only when you run it yourself. Run  "
    'sudo bash install.sh  in a terminal on the server.'
)


# ---- What the backups hold ----------------------------------------------------------------


def wanted(config):
    """Nothing of Nextcloud is on this server: neither its settings nor a file of anyone's."""
    files = cloud_files(config)
    return nextcloud.untouched(Path(config['data_mount'])) and not (files.is_dir() and any(files.iterdir()))


def dumps_in(folder, on_usb):
    """The weekly database copies in `folder`, as newest_copy gives one."""
    return [
        copy_row(path.parent, path.name, note, note.get('sha256'), on_usb)
        for path, note in nextcloud.dump_notes(Path(folder))
    ]


def copy_row(folder, name, note, sha256, on_usb):
    return {
        'folder': str(folder),
        'name': name,
        'made': note['created_at'],
        'sha256': sha256,
        'origin': note.get('origin'),
        'version': str(note.get('nextcloud_version') or ''),
        'on_usb': on_usb,
    }


def nights_in(media):
    """The database copies of Nextcloud's nightly backups."""
    return [
        copy_row(path, nextcloud.SQL, manifest, manifest['sha256'].get('database'), False)
        for path, manifest in nextcloud.monthly_snapshots(media / nextcloud.NIGHTLY_DIR, nightly=True)
    ]


def newest_copy(config, accepted=None):
    """The newest copy of Nextcloud's database that names its version and matches its checksum, on
    the media drive or the USB backup drive; None without one. `accepted(origin, made)`: which
    ones count."""
    media = Path(config['media_mount'])
    here = [*dumps_in(media / nextcloud.DUMPS_DIR, False), *nights_in(media)]
    found = newest_good(here, media, accepted)
    if found:
        return found
    return bring_back.on_usb(
        config,
        lambda root: newest_good(
            [{**row, 'folder': USB_DUMPS} for row in dumps_in(root / USB_DUMPS, True)],
            root,
            accepted,
        ),
    )


def newest_good(rows, root, accepted):
    for row in sorted(rows, key=lambda row: row['made'], reverse=True):
        if accepted and not accepted(row['origin'], row['made']):
            continue
        path = root / row['folder'] / row['name']
        if major(row) and nextcloud.read_checked(path, row['sha256'], lambda stream: True):
            return row
    return None


def major(copy):
    """The major version that made the copy ("31"), or '' when its note names none."""
    first = copy['version'].split('.')[0]
    return first if first.isdecimal() and first.isascii() else ''


# ---- Bringing it back ---------------------------------------------------------------------


def coming_back(config):
    """The database copy to load once Nextcloud is installed, while that is still to be done."""
    journal = Journal(config)
    return journal.fact(COPY) if journal.state(NEXTCLOUD) in UNFINISHED else None


def image(config, asked):
    """The image to install: the major version the copy was made by, as it goes back only into
    that one. An image the person named in the settings stays; the one setup wrote there for a
    Nextcloud set aside since does not."""
    copy = coming_back(config)
    free = asked == 'auto' or bring_back.replaced_nextcloud(config)
    return f'nextcloud:{major(copy)}-apache' if copy and free else asked


def nobody_there(ctx, base, run=subprocess.run):
    """The step's result in a run with nobody at the terminal, while the old database still waits
    to be loaded; else None. The new Nextcloud is stopped, not left running: what people add to it
    would not be in the old one that takes its place. One that people use already goes on, and so
    does one whose database can't say. `base`: its docker compose command, or None when it is not
    installed yet."""
    if not coming_back(ctx.config) or guided_setup.interactive(ctx):
        return None
    journal = Journal(ctx.config)
    in_use = False
    if base and journal.state(NEXTCLOUD) == WAITING:
        try:
            in_use = used(Postgres(base, DATABASE, DATABASE, run))
        except app_restore.FAILURES:
            in_use = None
    if in_use:
        left_as_it_is(ctx, journal)
        return None
    if in_use is False:
        app_replace.stopped(NEXTCLOUD)
    return {'status': 'needs_setup', 'reason': ONLY_WITH_YOU}


def used(postgres):
    """Someone uses the new Nextcloud: it has more accounts than the one setup made, or someone
    signed in to it."""
    return int(postgres.psql(DATABASE, ['-At', '-c', USED])) > 0


def left_as_it_is(ctx, journal):
    """People use the new Nextcloud: never replaced without the question about that (app_replace.py)."""
    journal.set(NEXTCLOUD, HAS_DATA)
    ctx.log(IN_USE)


def bring_back_into(ctx, base, status, run=subprocess.run):
    """Called with a Nextcloud just installed and running (`base`: its docker compose command;
    `status`: its own status). Returns the step's result when it must wait for its files, else
    None, and the caller then starts Nextcloud again. It stays stopped while it waits, and when the
    person stops setup here to try again, as the old database still takes its place."""
    copy = coming_back(ctx.config)
    if not copy:
        return None
    journal = Journal(ctx.config)
    try:
        return restore(ctx, journal, copy, (base, status, run))
    except app_restore.FAILURES as exc:
        why = bring_back.given_up(ctx, journal, NEXTCLOUD, exc)
        if not app_replace.put_back(ctx, NEXTCLOUD, why):
            journal.set(NEXTCLOUD, WITHOUT, why)
    return None


def wait_for_files(config, journal):
    """The step's result while the USB backup drive with the files is not connected. Loaded without
    them, the old database would lose its list of the files, and the shares with it. At a later
    run that finds no files either, the person can say that they are gone: then None."""
    if journal.fact(WITHOUT_FILES) or bring_back.on_usb(config, saved_files.cloud_users):
        return None
    if journal.fact(WAITED) and questions.yes_no('nextcloud_without_files'):
        journal.note(**{WITHOUT_FILES: True})
        return None
    journal.note(**{WAITED: True})
    return {'status': 'needs_setup', 'reason': FILES_FIRST}


def waits_for_files(config):
    """The last run ended with Nextcloud waiting for its files."""
    journal = Journal(config)
    left = journal.state(NEXTCLOUD) in (WAITING, ASIDE)
    return left and bool(journal.fact(WAITED)) and not journal.fact(WITHOUT_FILES)


def restore(ctx, journal, copy, app):
    """The files, then the database, then Nextcloud started and told what changed. The step's result
    when it must wait for the files."""
    base, status, run = app
    config, date = ctx.config, nextcloud.shown(copy['made'])
    # Redis too: it remembers the new Nextcloud's settings, and holds nothing else.
    checked_run([*base, 'stop', 'nextcloud', 'cron', 'redis'], STOP_SECONDS, 'Nextcloud (docker compose stop)')
    if installed_major(config) != major(copy):
        raise RuntimeError(filled(OTHER_VERSION, made=technical(copy['version'])))
    postgres = Postgres(base, DATABASE, DATABASE, run)
    postgres.start(app_named(NEXTCLOUD))
    if journal.state(NEXTCLOUD) == WAITING:
        if used(postgres):
            left_as_it_is(ctx, journal)
            return None
        try:
            waiting = wait_for_files(config, journal)
        except OSError:
            waiting = None  # the drive is there and fails: restore_files says so
        if waiting:
            return waiting
        # Backups made here since hold the files of the Nextcloud that was replaced.
        made = copy['made'] if app_replace.replaces(journal, NEXTCLOUD) else None
        try:
            restore_files(config, files_restore.last_list(journal, made), ctx.log, journal.fact(WITHOUT_FILES))
        except files_restore.DriveFailing as failing:
            bring_back.go_on_with_losses(ctx, journal, NEXTCLOUD, str(failing), LIST_FILE)
        ctx.log(filled(LOADING, date=date))
        with said_while(ctx.log, lambda: STILL_LOADING):
            loaded_beside(config, postgres, copy)
        journal.set(NEXTCLOUD, PLACING)
    postgres.put_in_place()
    journal.note(**{KEYS_BACK: old_keys_taken(config, journal, copy)})
    upgraded(base, run)
    nextcloud.computers_keep_their_files(base, run, started=False)
    compose_up(base, app_named(NEXTCLOUD), ctx.log, nextcloud.READY_WAIT)
    nextcloud.ready(base, status)
    ctx.log('Nextcloud: finding its files again. This can take a while.')
    nextcloud.scanned_all(base, run)
    if account_store.enabled(config):
        account_store.mark_restored(config, NEXTCLOUD)
    journal.set(NEXTCLOUD, BACK)
    ctx.log(filled(LOADED, date=date))
    return None


def own_keys(config_php):
    """{name: value as written} of Nextcloud's own keys in its settings file (bytes)."""
    found = {name: re.search(key_pattern(name), config_php) for name in OWN_KEYS}
    return {name: match[2] for name, match in found.items() if match}


def key_pattern(name):
    return rb"('" + name.encode() + rb"'\s*=>\s*')((?:[^'\\]|\\.)*)(?=')"


def old_settings(journal, copy):
    """The old Nextcloud's settings file: from the unpacked list of app passwords, or from the
    nightly backup the database copy is of, when that keeps it unsealed. b'' without one."""
    opened = journal.fact(old_logins.OPENED)
    if opened:
        with contextlib.suppress(OSError):
            return (Path(opened) / nextcloud.CONFIG_PHP).read_bytes()
    night = Path(copy['folder'])
    manifest = None if copy['on_usb'] else nextcloud.snapshot_manifest(night)
    if not manifest:
        return b''
    return nextcloud.looked_at(night, manifest, {copy['name']})[2] or b''


def old_keys_taken(config, journal, copy):
    """The old server's own keys put into the new Nextcloud's settings, before it starts with the old
    database. False when they can't be had: the last screen then says what that means."""
    old = own_keys(old_settings(journal, copy))
    path = safe_path(Path(config['data_mount']) / nextcloud.CONFIG_PHP)
    text = path.read_bytes()
    if set(old) != set(OWN_KEYS) or set(own_keys(text)) != set(OWN_KEYS):
        return False
    for name, value in old.items():
        text = re.sub(key_pattern(name), lambda match, value=value: match[1] + value, text, count=1)
    was = path.stat()
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        # Its owner goes on before its name: a file of root's would keep Nextcloud from starting.
        atomic_write_at(folder, path.name, text, stat.S_IMODE(was.st_mode), (was.st_uid, was.st_gid))
    finally:
        os.close(folder)
    return True


def installed_major(config):
    """The major version of the program installed here, from its own version file."""
    found = nextcloud.VERSION.search((Path(config['data_mount']) / nextcloud.VERSION_PHP).read_bytes())
    return found[1].decode() if found else ''


def loaded_beside(config, postgres, copy):
    """The copy, checked again as it is copied to the apps drive, loaded beside the new, empty
    database as the account Nextcloud signs in with."""
    config_php = (Path(config['data_mount']) / nextcloud.CONFIG_PHP).read_bytes()
    user = nextcloud.DB_USER.search(config_php)
    if not user:
        raise RuntimeError(NO_ACCOUNT)
    stage = safe_path(Path(config['data_mount']) / app_restore.STAGING / NEXTCLOUD)
    ensure_directory(stage, 0o700)
    sql = stage / nextcloud.SQL
    sql.unlink(missing_ok=True)
    source = bring_back.Run(Path(copy['folder']), copy['made'], copy['on_usb'])

    def fetch(folder):
        ensure_room(stage, (folder / copy['name']).stat().st_size, "Nextcloud's database")
        nextcloud.checked_copy(folder / copy['name'], sql, copy['sha256'])

    try:
        bring_back.read_from(config, source, fetch)
        postgres.load_beside(sql, user[1].decode())
    finally:
        app_restore.tidied(stage)


def upgraded(base, run):
    """The database brought up to the program's own version, when the copy was made by an earlier
    one of the same major version: until then Nextcloud takes hardly any other command. In a
    container of its own, as Nextcloud must not answer anyone yet."""
    occ = ['run', '--rm', '-T', '-u', 'www-data', '--entrypoint', 'php', 'nextcloud', 'occ', 'upgrade']
    done = run([*base, *occ, '--no-interaction'], capture_output=True, text=True, timeout=UPGRADE_SECONDS, check=False)
    if done.returncode not in (0, UP_TO_DATE):
        raise RuntimeError(filled(NOT_UPGRADED, code=done.returncode))


# ---- The files ----------------------------------------------------------------------------


def restore_files(config, until, log, given_up=False):
    """Everyone's files put back from the USB backup drive, the only backup that holds them:
    the ones there were at the last backup (`until`: as for files_restore.files_at_last_backup).
    `given_up`: the person said that they are gone, so the drive need not be there."""
    target = cloud_files(config)

    def from_usb(root):
        try:
            everyone = saved_files.cloud_users(root)
        except OSError:
            raise files_restore.DriveFailing(files_restore.DRIVE_UNLISTED) from None
        people = [person for person in everyone if readable(root, person, log)]
        if not people:
            return NOBODY
        sources = [(f'{person}/files', root / USB_FILES / person / 'files') for person in people]
        work = files_restore.bring_from(root / USB_FILES, sources, target, FILES, log, until)
        return people, work

    found = bring_back.on_usb(config, from_usb)
    if found is None and not given_up:
        raise RuntimeError(bring_back.UNREADABLE_USB)  # it was there a moment ago
    if found in (None, NOBODY):
        log(NO_FILES)
        return
    people, work = found
    for person in people:
        given_to_nextcloud(target / person)
    names = Path(config['data_mount']) / LIST_FILE
    files_restore.write_names(names, work.lost)
    if work.lost:
        log(counted(len(work.lost), SOME_LOST, list=technical(str(names))))
    files_restore.must_be_whole(target, [work])


def readable(root, person, log):
    if not saved_files.encrypted_by_nextcloud(root / USB_FILES / person / 'files'):
        return True
    log(filled(ENCRYPTED, person=technical(person)))
    return False


def given_to_nextcloud(folder):
    """The folder and everything in it belong to Nextcloud (www-data), which writes there."""
    if not folder.is_dir():
        return
    os.chown(folder, nextcloud.WWW_DATA, nextcloud.WWW_DATA, follow_symlinks=False)
    for _, dirs, names, inside in os.fwalk(folder, follow_symlinks=False):
        for name in dirs + names:
            os.chown(name, nextcloud.WWW_DATA, nextcloud.WWW_DATA, dir_fd=inside, follow_symlinks=False)
