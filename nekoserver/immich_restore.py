"""Setup puts a rebuilt server's Immich database back from its newest copy, before Immich first
starts (bring_back.py). The copy holds the albums, the people and the accounts. The photos
themselves come first (photo_restore.py), as Immich doesn't start without the files its database
knows.

Only Immich's database runs meanwhile. The copy is loaded into a database of its own beside the
empty one, which takes the empty one's place only once it loaded without an error. The journal
says how far it is, so a run cut off anywhere is finished by the next one. RECOVERY.md has the
same commands for doing it by hand."""

import contextlib
import hashlib
import os
from pathlib import Path
import re
import subprocess

import account_store
import app_replace
import app_restore
import bring_back
import files_restore
import guided_setup
import immich_copies
import nextcloud_restore
import photo_restore
import questions
from bring_back_journal import ASIDE, BACK, HAS_DATA, IMMICH, PHOTOS, PLACING, UNFINISHED, WAITING, WITHOUT, Journal
from neko_common import app_named, ensure_directory, ensure_room, json_object, photo_library, safe_path
from postgres_copy import Postgres
from recovery_tools import staged_sql
from still_working import said_while
from translatable import filled, technical

COPY = 'immich_copy'  # the journal's name for the copy to load (to_load)
WAITED = 'immich_waited'  # ... and for a run that ended with Immich waiting for its photos
PHOTO_FOLDERS = ('upload', 'library')  # Immich's own folders that hold the originals
USER, DATABASE = 'postgres', 'immich'
WITHOUT_PHOTOS = 'immich_without_photos'  # in the journal: the person goes on without a backup of them
PERSON_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')  # a person's folder in the library

# Why Immich is not started yet, and what to do.
PHOTOS_FIRST = (
    'Immich waits for its photos: its albums and people are in the backup, but setup found no backup of the photos '
    'themselves',
    'Connect your USB backup drive, then run  sudo bash install.sh  again: setup brings the photos, albums and people '
    'back, and starts Immich.',
)
GOES_ON = (
    'Immich: the one on this server goes on working for now. Your old albums and people are in the backup, but setup found '
    'neither the old photos nor a backup of them. Connect your USB backup drive, then run  sudo bash install.sh  again: '
    'setup puts the old Immich back.'
)
PHOTOS_FIRST_SAID = '. '.join(PHOTOS_FIRST)
ONLY_WITH_YOU = (
    "Immich's photos, albums and people are in the backup, and setup brings them back only when you run it yourself. Run  sudo "
    'bash install.sh  in a terminal on the server.'
)
NO_PHOTOS = 'its photos were not on this server, and you chose to start it empty'
OTHER_VERSION = (
    'the copy of its database was made by Immich {made}, and this server has Immich {installed}. A copy goes back only '
    'into the version that made it'
)
CHANGED = 'the copy of its database does not match its checksum, so it is damaged or was changed'
LOADING = 'Immich: bringing back its albums, people and accounts from the backup of {day}. This can take a while.'
STILL_LOADING = 'Immich: still bringing back its albums, people and accounts.'
LOADED = 'Immich: its albums, people and accounts are back.'


def photos_there(upload):
    """The library holds a photo or a video, not only the empty folders a new Immich makes."""
    from modules.photos import MARKER

    return any(
        name != MARKER for part in PHOTO_FOLDERS for _, _, names in os.walk(Path(upload) / part) for name in names
    )


def before_first_start(ctx, base, upload, installed):
    """Called with Immich installed and not started yet: its database put back when setup is to
    bring Immich back. Returns the photos step's result when Immich must not start yet, else
    None. `base`: its docker compose command; `installed`: its version."""
    journal = Journal(ctx.config)
    if journal.state(IMMICH) not in UNFINISHED:
        photos_settled(journal)
        return None
    if not guided_setup.interactive(ctx):
        return {'status': 'needs_setup', 'reason': ONLY_WITH_YOU}
    try:
        if not photos_back(ctx, journal, upload):
            return wait_for_photos(ctx, journal)
        load(ctx, journal, base, installed)
    except app_restore.FAILURES as exc:
        why = bring_back.given_up(ctx, journal, IMMICH, exc)
        if not app_replace.put_back(ctx, IMMICH, why):
            go_on_empty(journal, why)
    return None


def photos_settled(journal):
    """Immich starts, whatever came back of it: its photos wait for nothing any more, and nor do the
    backup jobs (waiting_apps.rs). An Immich that is still to be replaced is left as it is."""
    if journal.state(PHOTOS) in UNFINISHED and journal.state(IMMICH) not in (None, ASIDE):
        journal.set(PHOTOS, BACK if journal.state(IMMICH) == BACK else WITHOUT)


def go_on_empty(journal, why):
    """Immich starts empty, as the person chose; photos brought back so far stay in its library."""
    for part in (PHOTOS, IMMICH):
        if journal.state(part) in UNFINISHED:
            journal.set(part, WITHOUT, why)


def photos_back(ctx, journal, upload):
    """Whether Immich's photos are on this server, brought back from a backup first when they
    were not. A library that is only partly back is finished before anything else."""
    if journal.state(PHOTOS) not in UNFINISHED:
        return photos_there(upload)
    # The photos of the Immich that was here say nothing of the old ones.
    replacing = app_replace.replaces(journal, IMMICH)
    if journal.state(PHOTOS) == WAITING and photos_there(upload) and not replacing:
        journal.set(PHOTOS, BACK)  # put back by hand meanwhile
        return True
    if not photo_restore.sources(ctx.config, lambda look: bring_back.on_usb(ctx.config, look)):
        if not replacing:
            return False
        if not old_photos_settled(ctx.config, journal):
            raise RuntimeError(bring_back.UNREADABLE_USB)  # it was there when the Immich here was set aside
        journal.set(PHOTOS, BACK)
        return True
    journal.set(PHOTOS, PLACING)
    # Backups made here since hold the photos of the Immich that was replaced.
    made = immich_copies.made_at(journal.fact(COPY)['name']).timestamp() if replacing else None
    until = files_restore.last_list(journal, made)
    try:
        photo_restore.restore(ctx.config, ctx.log, lambda look: bring_back.on_usb(ctx.config, look), until, journal)
    except files_restore.DriveFailing as failing:
        bring_back.go_on_with_losses(ctx, journal, IMMICH, str(failing), photo_restore.LIST_FILE)
    journal.set(PHOTOS, BACK)
    return True


def old_library_here(config, journal):
    """The old Immich's photos are on this server, as after a Family Nest's restore: a folder of one
    of its people is in the library. Immich names those by the person's id, which the copy of the
    old database has and a new Immich makes anew."""
    from modules.photos import IMMICH_FOLDERS

    upload, copy = photo_library(config), journal.fact(COPY)
    if not copy or not photos_there(upload):
        return False
    inside = [folder.name for name in IMMICH_FOLDERS for folder in Path(upload).glob(f'{name}/*') if folder.is_dir()]
    ids = [name.encode() for name in set(inside) if PERSON_ID.fullmatch(name)]
    if not ids:
        return False

    def names_one(folder):
        with (folder / copy['name']).open('rb') as rows:
            return nextcloud_restore.holds(rows, ids)

    with contextlib.suppress(OSError, RuntimeError):  # the copy's own drive is not connected
        return bring_back.read_from(config, bring_back.Run(Path(copy['folder']), 0.0, copy['on_usb']), names_one)
    return False


def old_photos_settled(config, journal):
    """The old photos are here, or the person said to go on with the ones there are."""
    return bool(journal.fact(WITHOUT_PHOTOS)) or old_library_here(config, journal)


def wait_before_replacing(config, journal):
    """Why an Immich that is to be replaced goes on for now, or None when the old one's photos are
    here or a backup of them is. At a later run that finds neither, the person can go on."""
    if photo_restore.sources(config, lambda look: bring_back.on_usb(config, look)) or old_photos_settled(
        config, journal
    ):
        return None
    if journal.fact(WAITED) and questions.yes_no('immich_replace_without_photos'):
        journal.note(**{WITHOUT_PHOTOS: True})
        return None
    journal.note(**{WAITED: True})
    return GOES_ON


def wait_for_photos(ctx, journal):
    """No backup of the photos is connected: Immich is not started, or, at a later run that finds
    none either, started empty when the person says the photos are gone."""
    if journal.fact(WAITED) and questions.yes_no('immich_without_photos'):
        go_on_empty(journal, NO_PHOTOS)
        return None
    journal.note(**{WAITED: True})
    return {'status': 'needs_setup', 'reason': PHOTOS_FIRST_SAID}


def load(ctx, journal, base, installed, run=subprocess.run):
    """The copy named in the journal in the place of Immich's empty database."""
    copy = journal.fact(COPY) or {}
    if copy.get('version') != installed:
        raise RuntimeError(filled(OTHER_VERSION, made=technical(copy.get('version')), installed=technical(installed)))
    postgres = Postgres(base, USER, DATABASE, run)
    nextcloud_restore.downloaded(base, ctx.log, app_named(IMMICH))
    postgres.start(app_named(IMMICH))
    if journal.state(IMMICH) == WAITING:
        if postgres.tables(DATABASE):
            journal.set(IMMICH, HAS_DATA)  # an Immich that was used: never replaced
            return
        ctx.log(filled(LOADING, day=immich_copies.made_at(copy['name']).date().isoformat()))
        with said_while(ctx.log, lambda: STILL_LOADING):
            loaded_beside(ctx.config, postgres, copy)
        journal.set(IMMICH, PLACING)
    postgres.put_in_place()
    if account_store.enabled(ctx.config):
        account_store.mark_restored(ctx.config, IMMICH)
    journal.set(IMMICH, BACK)
    ctx.log(LOADED)


def loaded_beside(config, postgres, copy):
    """The copy, made ready on the apps drive, loaded beside Immich's empty database."""
    stage = safe_path(Path(config['data_mount']) / app_restore.STAGING / IMMICH)
    ensure_directory(stage, 0o700)
    try:
        sql = stage / 'immich.sql'
        source = bring_back.Run(Path(copy['folder']), 0.0, copy['on_usb'])
        bring_back.read_from(config, source, lambda folder: ready_to_load(folder / copy['name'], sql))
        postgres.load_beside(sql)
    finally:
        app_restore.tidied(stage)


def ready_to_load(copy, target):
    """The copy written to `target` with the one line changed that Immich's own guide changes
    (recovery_tools.staged_sql), its own bytes checked against its note's checksum on the way."""
    expected = json_object(copy.with_name(copy.name + '.json')).get('sha256')
    ensure_room(target.parent, copy.stat().st_size, "Immich's database")
    digest = hashlib.sha256()

    def counted(rows):
        for row in rows:
            digest.update(row)
            yield row

    with copy.open('rb') as rows, open(target, 'wb', opener=lambda p, f: os.open(p, f, 0o600)) as out:
        out.writelines(staged_sql(counted(rows)))
    if digest.hexdigest() != expected:
        raise RuntimeError(CHANGED)


def to_load(copy):
    """What the journal says of the copy to load (immich_copies.Copy)."""
    return {
        'name': copy.path.name,
        'folder': str(copy.path.parent),
        'version': copy.version,
        'on_usb': copy.on_usb,
    }


def version_to_install(config):
    """The Immich version the copy to load needs, while Immich is still to be brought back."""
    journal = Journal(config)
    return (journal.fact(COPY) or {}).get('version') if journal.state(IMMICH) in UNFINISHED else None


def waits_for_photos(config):
    """Immich is not started yet, because its photos are not all on this server."""
    journal = Journal(config)
    return journal.state(IMMICH) in UNFINISHED and (
        journal.state(PHOTOS) in UNFINISHED or not photos_there(photo_library(config))
    )
