"""Setup puts a rebuilt server's Immich database back from its newest copy, before Immich first
starts (bring_back.py). The copy holds the albums, the people and the accounts. The photos
themselves come first (photo_restore.py), as Immich doesn't start without the files its database
knows.

Only Immich's database runs meanwhile. The copy is loaded into a database of its own beside the
empty one, which takes the empty one's place only once it loaded without an error. The journal
says how far it is, so a run cut off anywhere is finished by the next one. RECOVERY.md has the
same commands for doing it by hand."""

import hashlib
import os
from pathlib import Path
import subprocess

import account_store
import app_restore
import bring_back
import guided_setup
import immich_copies
import nextcloud_restore
import photo_restore
import questions
import snapshot_restore
from bring_back_journal import BACK, HAS_DATA, IMMICH, PHOTOS, PLACING, UNFINISHED, WAITING, WITHOUT, Journal
from neko_common import checked_run, ensure_directory, ensure_room, json_object, photo_library, safe_path
from recovery_tools import staged_sql
from still_working import said_while
from translatable import filled, technical

COPY = 'immich_copy'  # the journal's name for the copy to load (to_load)
WAITED = 'immich_waited'  # ... and for a run that ended with Immich waiting for its photos
PHOTO_FOLDERS = ('upload', 'library')  # Immich's own folders that hold the originals
USER, ADMIN_DATABASE = 'postgres', 'postgres'
DATABASE, RESTORING, BEFORE = 'immich', 'immich_restoring', 'immich_before'
START_SECONDS, ASK_SECONDS, LOAD_SECONDS = 1800, 300, 6 * 3600

# Why Immich is not started yet, and what to do.
PHOTOS_FIRST = (
    'Immich waits for its photos: its albums and people are in the backup, but setup found no backup of the photos '
    'themselves',
    'Connect your USB backup drive, then run  sudo bash install.sh  again: setup brings the photos, albums and people '
    'back, and starts Immich.',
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
NOT_LOADED = 'the copy of its database did not load. What the database said: {said}'
EMPTY_COPY = 'the copy of its database holds nothing'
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
        return None
    if not guided_setup.interactive(ctx):
        return {'status': 'needs_setup', 'reason': ONLY_WITH_YOU}
    try:
        if not photos_back(ctx, journal, upload):
            return wait_for_photos(ctx, journal)
        load(ctx, journal, base, installed)
    except app_restore.FAILURES as exc:
        why = snapshot_restore.failure_reason(exc)
        bring_back.go_on_without(ctx, {IMMICH: why})
        go_on_empty(journal, why)
    return None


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
    if journal.state(PHOTOS) == WAITING and photos_there(upload):
        journal.set(PHOTOS, BACK)  # put back by hand meanwhile
        return True
    if not photo_restore.sources(ctx.config, lambda look: bring_back.on_usb(ctx.config, look)):
        return False
    journal.set(PHOTOS, PLACING)
    photo_restore.restore(ctx.config, ctx.log, lambda look: bring_back.on_usb(ctx.config, look))
    journal.set(PHOTOS, BACK)
    return True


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
    nextcloud_restore.downloaded(base, ctx.log, 'Immich')
    checked_run([*base, 'up', '-d', '--wait', 'database'], START_SECONDS, "Immich's database (docker compose up)")
    nextcloud_restore.database_started(base, run, USER)
    if journal.state(IMMICH) == WAITING:
        if tables(base, run, DATABASE):
            journal.set(IMMICH, HAS_DATA)  # an Immich that was used: never replaced
            return
        ctx.log(filled(LOADING, day=immich_copies.made_at(copy['name']).date().isoformat()))
        with said_while(ctx.log, lambda: STILL_LOADING):
            loaded_beside(ctx.config, base, run, copy)
        journal.set(IMMICH, PLACING)
    put_in_place(base, run)
    if account_store.enabled(ctx.config):
        account_store.mark_restored(ctx.config, IMMICH)
    journal.set(IMMICH, BACK)
    ctx.log(LOADED)


def loaded_beside(config, base, run, copy):
    """The copy loaded into a new database beside Immich's, all of it or nothing."""
    stage = safe_path(Path(config['data_mount']) / app_restore.STAGING / IMMICH)
    ensure_directory(stage, 0o700)
    try:
        sql = stage / 'immich.sql'
        source = bring_back.Run(Path(copy['folder']), 0.0, copy['on_usb'])
        bring_back.read_from(config, source, lambda folder: ready_to_load(folder / copy['name'], sql))
        asked(base, run, f'DROP DATABASE IF EXISTS {RESTORING}', f'CREATE DATABASE {RESTORING}')
        with sql.open('rb') as rows:
            psql(base, run, RESTORING, ['-q', '--single-transaction'], LOAD_SECONDS, rows)
    finally:
        app_restore.tidied(stage)
    if not tables(base, run, RESTORING):
        raise RuntimeError(EMPTY_COPY)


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


def put_in_place(base, run):
    """The loaded database takes the name of the empty one, both renames together or neither. Run
    again after a power cut, it does what is left."""
    if RESTORING in databases(base, run):
        renames = (f'ALTER DATABASE {DATABASE} RENAME TO {BEFORE}', f'ALTER DATABASE {RESTORING} RENAME TO {DATABASE}')
        psql(base, run, ADMIN_DATABASE, ['--single-transaction', *commands(renames)], ASK_SECONDS)
    asked(base, run, f'DROP DATABASE IF EXISTS {BEFORE}')


def commands(sql):
    return [part for command in sql for part in ('-c', command)]


def asked(base, run, *sql):
    """What Postgres answers to these commands, each on its own, as lines."""
    return psql(base, run, ADMIN_DATABASE, ['-At', *commands(sql)], ASK_SECONDS).split()


def databases(base, run):
    return asked(base, run, 'SELECT datname FROM pg_database')


def tables(base, run, database):
    """How many tables of Immich's own the database holds: none in one no Immich has used."""
    counted = "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
    return int(psql(base, run, database, ['-At', *commands([counted])], ASK_SECONDS))


def psql(base, run, database, args, seconds, rows=None):
    """psql in Immich's database container, stopped at the first error; what it printed."""
    argv = [*base, 'exec', '-T', 'database', 'psql', '-U', USER, '-d', database]
    argv += ['-v', nextcloud_restore.STOP_ON_ERROR, *args]
    done = run(argv, stdin=rows or subprocess.DEVNULL, capture_output=True, timeout=seconds, check=False)
    if done.returncode:
        said = (done.stderr or b'').decode(errors='replace').strip().splitlines()[-1:] or ['no details']
        raise RuntimeError(filled(NOT_LOADED, said=technical(said[0])))
    return done.stdout.decode(errors='replace').strip()


def to_load(copy):
    """What the journal says of the copy to load (immich_copies.Copy)."""
    return {
        'name': copy.path.name,
        'folder': str(copy.path.parent),
        'version': copy.version,
        'on_usb': copy.on_usb,
    }


def waits_for_photos(config):
    """Immich is not started yet, because its photos are not all on this server."""
    journal = Journal(config)
    return journal.state(IMMICH) in UNFINISHED and (
        journal.state(PHOTOS) in UNFINISHED or not photos_there(photo_library(config))
    )
