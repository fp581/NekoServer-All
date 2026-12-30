"""The Drives page's jobs on one app's files on one drive (drive_parts.py says what those are):

  move_part    a folder NekoServer made on an Extra drive goes to another Extra drive
  delete_part  "Delete these files": the files are set aside for DELETED_DAYS days
  bring_back   "Bring them back", within those days
  delete_now   "Delete now", or the timer once the days are over: gone for good

They run in storage_jobs.py like its own jobs, with its journal, its lock, its copy, its
comparison and its way of pausing the apps. What each leaves behind when the power fails at any
step is in STORAGE.md; undone(), finished() and tidy() are what the next start does about it.

A delete never deletes. It renames each folder into one of its own at the top of the same drive
(nekoserver-deleted-...), so it takes a moment whatever the size, never crosses onto another
drive, and can be undone whole. deleted.json holds what waits there. Only empty_out() removes
files, and only what that record names."""

import contextlib
import os
import shutil
import time
from pathlib import Path

import app_searches
import drive_parts
import migrate
import storage_jobs as jobs
from neko_common import app_named, extra_drives, place_holding
from readiness import day
from translatable import filled, listed, size_words, technical

DAY = 86400
RECORD = jobs.FACTS.get('deleted', 'deleted.json')
# What waits under the record's "state": to be deleted once its time comes; being deleted for
# good; being put back. The last two are finished by the next start, whatever stopped them.
WAITING, GOING, COMING = 'waiting', 'going', 'coming'
# The timer first notes that the time has come, and deletes on a later run at least this long
# after: a server whose clock was wrong when it started never deletes files days too early.
NOTED_FIRST = DAY / 2


def entries(state=None):
    """What waits to be deleted (deleted.json), the oldest first."""
    return list((jobs.read_state(RECORD, state) or {}).get('entries') or [])


def save_entries(state, kept):
    jobs.write_state(RECORD, {'entries': kept}, state)


def save_entry(state, entry):
    """This entry written into the record: in the place of the one with its id, or added."""
    kept = entries(state)
    ids = [e['id'] for e in kept]
    if entry['id'] in ids:
        kept[ids.index(entry['id'])] = entry
    else:
        kept.append(entry)
    save_entries(state, kept)


def drop_entry(state, entry):
    save_entries(state, [e for e in entries(state) if e['id'] != entry['id']])


def places_of(entry):
    return list(dict.fromkeys(item['place'] for item in entry['items']))


def tops(entry):
    """The folder of this entry on each of its drives (nekoserver-deleted-...)."""
    return [Path(top) for top in dict.fromkeys(item['top'] for item in entry['items'])]


# ---- setting aside, and putting back ----------------------------------------------------------


def set_aside(entry):
    """Each folder of the entry renamed into its own place in nekoserver-deleted-..., and an empty
    one with the same owner and permissions left where the apps use it. Done again after a cut, it
    goes on with what is left."""
    for item in entry['items']:
        source, target = Path(item['path']), Path(item['to'])
        if not os.path.lexists(source):
            continue
        if not os.path.lexists(item['top']):
            os.mkdir(item['top'], 0o700)
        target.parent.mkdir(parents=True, exist_ok=True)
        jobs.move_folder(source, target, tuple(item['skip']))
        if item['leave'] and not source.exists():
            jobs.made_like(source, target)


def there(path):
    """Whether `path` is there. A drive that does not answer raises OSError: "not there" would leave
    what is on it for good."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def out_of_reach(config, entry):
    """Why the files of this entry can't be reached now (a drive of it is away, or was pulled and
    left its mount behind), or None."""
    for place in places_of(entry):
        if place not in jobs.places(config):
            return f'{jobs.place_words(place)} is not one of your drives.'
        gone = jobs.away(config, place)
        if gone or jobs.left_behind(config, place):
            return gone or f'{jobs.place_words(place)} is not connected.'
    return None


def put_back(entry):
    """Everything set aside renamed back to where it was. A name that is taken there now is never
    replaced: that one stays in nekoserver-deleted-.... Done again after a cut, it goes on with what
    is left. Returns the folders at a drive's top that still hold something."""
    for item in entry['items']:
        source, target = Path(item['path']), Path(item['to'])
        if not there(target):
            continue
        if source.is_dir() and not source.is_symlink() and not any(source.iterdir()):
            source.rmdir()  # the empty one left for the apps
        if not os.path.lexists(source):
            source.parent.mkdir(parents=True, exist_ok=True)
            os.rename(target, source)
            continue
        for held in sorted(target.iterdir()):
            if not os.path.lexists(source / held.name):
                os.rename(held, source / held.name)
    return [top for top in tops(entry) if top.is_dir() and not jobs.remove_empty(top)]


def own_top(config, top):
    """`top`, read from the record, only when it is a folder this file made at the top of one of
    NekoServer's drives, reached through no link; else None, and it is never touched."""
    real = jobs.own_drive_path(config, top)
    place = real and place_holding(config, real)
    if place is None or real.parent != Path(os.path.realpath(jobs.root_of(config, place))):
        return None
    return real if jobs.DELETED_NAME.fullmatch(real.name) else None


# ---- delete_part: "Delete these files" ---------------------------------------------------------

GONE_SINCE = 'These files are not where the page showed them any more.'
WRONG_DRIVE = '{drive} is not the drive the page showed.'
READ_ONLY = '{drive} cannot be written to right now. It may have become read-only after a disk error.'
STILL_RUNNING = '{app} is not completely removed yet. Open the Add apps page and finish removing it first.'
CANNOT_LOOK = 'NekoServer could not check that {app} is stopped, because Docker did not answer.'
IN_THE_WAY = (
    'NekoServer cannot set {path} aside, because another drive is connected there or in it, or because it is a Btrfs '
    'subvolume of its own.'
)
APP_SILENT = (
    '{app} did not answer, so NekoServer could not tell it to stop looking for these files. It would download them '
    'again.'
)


def nothing_deleted(words, advice=None, detail=''):
    """A delete that stops with nothing deleted, said so."""
    said = jobs.said_of(words) + jobs.AND_NOTHING_DELETED
    return jobs.Stop(said.but(detail=detail) if detail else said, advice)


def delete_part(job):
    """Every step up to the commit point is undone when anything stops it, and the apps start again
    either way. Nothing is removed from a drive here."""
    entry, part = asked_delete(job)
    searches = searched_now(job, part)
    entry['searches'] = searches
    job.journal('quiet', False, entry=entry, searches=searches)
    try:
        app_searches.set_looking(job.config, searches, False)
        job.journal('stop', False, paused_at=time.time())
        job.progress('pause')
        migrate.stop_writers(
            out=job.out, note=lambda units: job.journal('stop', False, stopped=units), own=jobs.left_alone()
        )
        job.progress('set_aside')
        jobs.need(job, *places_of(entry))
        refuse_other_drives(entry)
        job.journal('set_aside', False)
        set_aside(entry)
        jobs.sync_drives(*tops(entry))
        job.journal('keep', True)
    except BaseException as error:
        if not committed(job):
            stopped_delete(job, entry, error)
        raise
    try:
        save_entry(job.state, entry)
        job.progress('apps')
    finally:
        migrate.start_again(job.undo().get('stopped'), job.out)
        jobs.paused(job)
    return deleted_words(job.config, entry, part) + forgotten(job, part)


def committed(job):
    saved = jobs.read_state(jobs.JOURNAL, job.state) or {}
    return saved.get('id') == job.id and saved.get('committed') is True


def asked_delete(job):
    """(the record's entry for what the page asked to delete, the part), or Stop: everything the
    page showed must still hold, and nothing was changed yet."""
    kind, asked = job.request['kind'], job.request
    part = drive_parts.part_named(job.config, kind, asked['part'])
    if part is None or part['type'] == drive_parts.OWN:
        raise nothing_deleted(GONE_SINCE, jobs.LOOK_AGAIN)
    drive = jobs.place_words(part['place'])
    if drive_parts.uuid_of(job.config, part['place']) != asked.get('uuid', ''):
        raise nothing_deleted(filled(WRONG_DRIVE, drive=drive), jobs.LOOK_AGAIN)
    folders = drive_parts.to_delete(job.config, part)
    jobs.need(job, *(folder['place'] for folder in folders))
    problem = drive_parts.delete_why_not(job.config, part)
    if problem:
        raise nothing_deleted(problem)
    app_is_gone(job.config, kind)
    wanted = drive_parts.confirm_words(part['what'])
    if not jobs.same_words(asked.get('confirm', ''), wanted):
        raise nothing_deleted('The words you typed do not match.', f'Type exactly: {wanted}')
    if asked.get('sure') is not True:
        raise nothing_deleted('The box that says you understand is not ticked.', 'Tick it, then try again.')
    entry = new_entry(job, part, folders)
    refuse_other_drives(entry)
    refuse_read_only(entry)
    return entry, part


def new_entry(job, part, folders):
    now = time.time()
    items = []
    for folder in folders:
        root = jobs.root_of(job.config, folder['place'])
        top = root / jobs.DELETED.format(kind=part['kind'], id=job.id)
        if os.path.lexists(top):
            raise nothing_deleted(f'Something already has the name NekoServer gives these files: {top}.')
        items.append({**folder, 'top': str(top), 'to': str(top / Path(folder['path']).relative_to(root))})
    return {
        'id': job.id,
        'state': WAITING,
        'kind': part['kind'],
        'part': part['id'],
        'what': part['what'],
        'at': now,
        'until': now + drive_parts.DELETED_DAYS * DAY,
        'bytes': jobs.du([path for folder in folders for path in drive_parts.held(folder)]),
        'items': items,
    }


def refuse_other_drives(entry):
    """Stop when a folder of the entry can not be renamed whole on its own drive: another drive is
    connected at it or in it (a delete never crosses onto one), or it is a Btrfs subvolume."""
    for item in entry['items']:
        folder = Path(item['path'])
        if not os.path.lexists(folder):
            continue
        looked = [folder] if not item['skip'] else jobs.own_entries(folder, item['skip'])
        inside = next(filter(None, map(jobs.drive_inside, looked)), None)
        if inside is None and os.path.ismount(folder):
            inside = folder
        if folder.is_symlink() or inside:
            raise nothing_deleted(filled(IN_THE_WAY, path=technical(jobs.shown_path(inside or folder))))


def refuse_read_only(entry):
    for place, top in {item['place']: item['top'] for item in entry['items']}.items():
        if os.statvfs(Path(top).parent).f_flag & os.ST_RDONLY:
            drive = jobs.place_words(place)
            raise nothing_deleted(filled(READ_ONLY, drive=drive), jobs.READ_ONLY_ADVICE.format(drive=drive))


def app_is_gone(config, kind):
    """Stop while the app whose database lists these files still has a container, running or not."""
    import subprocess

    import remove_apps

    app = drive_parts.APP_OF.get(kind)
    if app is None:
        return
    try:
        left = remove_apps.containers(app)
    except (OSError, subprocess.SubprocessError):
        raise nothing_deleted(filled(CANNOT_LOOK, app=app_named(app)), jobs.TRY_LATER) from None
    if left:
        raise nothing_deleted(filled(STILL_RUNNING, app=app_named(app)))


def searched_now(job, part):
    """What Radarr, Sonarr and Lidarr look for in these files now, or Stop: with one not answering,
    nobody knows what it would download again."""
    try:
        return app_searches.looked_for(job.config, app_searches.folders_seen(part, jobs.kind_folders(part['kind'])))
    except app_searches.NotAnswering as silent:
        raise app_silent(silent) from silent


def app_silent(silent):
    app = app_named(silent.app)
    return nothing_deleted(filled(APP_SILENT, app=app), f'Check on the Apps page that {app} runs, then try again.')


NOT_PUT_BACK = (
    'The change stopped, and NekoServer could not put every file back in its place yet. Nothing was deleted: the files '
    'are in {folders}.'
)


def stopped_delete(job, entry, error):
    """A delete stopped before its commit point: the files put back, the apps started, and what they
    were looking for ticked again. Raises Stop, saying that nothing was deleted; an undo that stops
    too keeps the journal, so Try again or the next start finish it (undone)."""
    stopped = job.undo().get('stopped')
    try:
        gone = out_of_reach(job.config, entry)
        if gone:
            raise OSError(gone)
        left = put_back(entry)
    except OSError as trouble:
        migrate.start_again(stopped, job.out)
        folders = listed([technical(top) for top in tops(entry)])
        raise RuntimeError(filled(NOT_PUT_BACK, folders=folders)) from trouble
    migrate.start_again(stopped, job.out)
    also = look_again(job, entry, wait=bool(stopped)) + kept_beside(job.state, job.config, entry, left)
    if isinstance(error, app_searches.NotAnswering):
        stop = app_silent(error)
    elif isinstance(error, jobs.Stop):
        stop = error if error.said.promise else nothing_deleted(error.said, error.advice)
    elif isinstance(error, jobs.Away):
        stop = nothing_deleted(str(error), error.advice)
    else:
        plain, raw = jobs.trouble(error, job.config)
        stop = nothing_deleted('The change stopped. ' + plain, 'Press Scan for drives, then try again.', raw)
    raise jobs.Stop(stop.said + also, stop.advice) from error


NOT_LOOKING = (
    ' {app} did not answer, so it does not look for some of these files yet. NekoServer tells it again later. In '
    '{app}, you can also set them to monitored yourself.'
)


def look_again(job, entry, wait=False):
    """What the delete unticked ticked again; '' or what to say. An app that does not answer is told
    later (a waiting work, waiting_work)."""
    searches = entry.get('searches') or {}
    if not searches:
        return ''
    try:
        if wait:
            app_searches.wait_for(list(searches))
        app_searches.set_looking(job.config, searches, True)
        return ''
    except app_searches.NotAnswering as silent:
        jobs.wait_for(job.state, look_again_waits(searches))
        return filled(NOT_LOOKING, app=app_named(silent.app))


def look_again_waits(searches):
    """The waiting entry of apps to be told to look again (storage_jobs.do_waiting): their settings
    are on the apps drive."""
    return {'job': 'look_again', 'place': 'ssd', 'searches': searches}


def kept_beside(state, config, entry, left):
    """What could not go back because its name is taken now, recorded as Set-aside files; '' or
    what to say of it."""
    if not left:
        return ''
    for top in left:
        jobs.keep_left(state, config, entry['kind'], entry['id'], top, 'not_back')
    return filled(
        ' Some files have the same name as a file that is there now, so NekoServer left them in {folders}. The Drives '
        'page lists them under Set-aside files.',
        folders=listed([technical(top) for top in left]),
    )


SET_ASIDE = {
    'movies': 'All films and shows on {drive} are deleted ({size}).',
    'only_films': 'All films on {drive} are deleted ({size}).',
    'only_shows': 'All shows on {drive} are deleted ({size}).',
    'music': 'All music on {drive} is deleted ({size}).',
    'photos': 'All photos on {drive} are deleted ({size}).',
    'cloud': 'All Nextcloud files on {drive} are deleted ({size}).',
}
UNTIL = ' They go for good on {day}. Until then, press Bring them back.'


def deleted_words(config, entry, part):
    said = filled(SET_ASIDE[part['what']], drive=jobs.place_words(part['place']), size=size_words(entry['bytes']))
    return said + filled(UNTIL, day=day(until(entry)))


def until(entry):
    import datetime as dt

    return dt.datetime.fromtimestamp(entry['until'])


STILL_LISTED = ' qBittorrent did not answer, so it may still list their downloads. You can remove them there yourself.'
# Not proven that these apps clear their list by themselves once a whole library folder is empty.
MAY_LIST = ' Radarr and Sonarr may go on listing them, but do not look for them any more.'


def forgotten(job, part):
    """After a delete: qBittorrent forgets the downloads that went with the library; what to say."""
    said = MAY_LIST if part['kind'] == 'movies' and job.undo().get('searches') else ''
    if part['type'] != drive_parts.LIBRARY or part['kind'] not in drive_parts.SPREAD:
        return said  # a folder on an Extra drive holds no downloads
    folders = [rel for rel in jobs.kind_folders(part['kind']) if '/downloads' in rel]
    skip = [f'{rel}/{name}' for rel in folders for name in jobs.inner_names(part['kind'], rel)]
    seen = app_searches.seen_as
    try:
        app_searches.wait_for(['qbittorrent'])
        app_searches.forget_downloads(job.config, [*map(seen, folders)], [*map(seen, skip)])
    except app_searches.NotAnswering as silent:
        job.out(f'qBittorrent was not told: {silent.why}')
        said += STILL_LISTED
    return said


# ---- bring_back and delete_now -------------------------------------------------------------------

NOT_WAITING = 'Those deleted files are not waiting any more.'
BACK = {
    'movies': 'Your films and shows are back on {drive}.',
    'only_films': 'Your films are back on {drive}.',
    'only_shows': 'Your shows are back on {drive}.',
    'music': 'Your music is back on {drive}.',
    'photos': 'Your photos are back on {drive}. To see them again, add Immich on the Add apps page.',
    'cloud': 'Your Nextcloud files are back on {drive}. To use them again, add Nextcloud on the Add apps page.',
}
APP_IS_HERE = '{app} is on your server again, with new settings, so its earlier files cannot be put back under it.'
WAIT_IN = 'The files wait in {folders} until {day}. Copy what you need from there.'
NOT_FREE = 'New files are in {path} now, so the earlier ones cannot be put back there.'
MOVED_SINCE = '{files} are on another drive now, so NekoServer cannot put these back by itself.'


def asked_entry(job):
    """The entry the request names, or Stop."""
    found = next((e for e in entries(job.state) if e['id'] == job.request['copy']), None)
    if found is None or found['kind'] != job.request['kind']:
        raise jobs.Stop(NOT_WAITING + jobs.AND_NOTHING_CHANGED, jobs.LOOK_AGAIN)
    return found


def back_problem(config, entry):
    """Why these files can't be put back now, or None: they go back only under the same settings and,
    with an app's database, only while that app is still removed and its folders are free."""
    part = drive_parts.part_named(config, entry['kind'], entry['part'])
    if part is None or [folder['path'] for folder in part['folders']] != [
        item['path'] for item in entry['items'] if item['leave']
    ]:
        return filled(MOVED_SINCE, files=drive_parts.NAMES[entry['what']])
    app = drive_parts.APP_OF.get(entry['kind'])
    if app and not drive_parts.removed_app(config, entry['kind']):
        return filled(APP_IS_HERE, app=app_named(app))
    for item in entry['items']:
        folder = Path(item['path'])
        if item['whole'] and os.path.lexists(folder) and (not folder.is_dir() or any(folder.iterdir())):
            return filled(NOT_FREE, path=technical(folder))
    return None


def where_advice(entry):
    folders = listed([technical(top) for top in tops(entry)])
    return filled(WAIT_IN, folders=folders, day=day(until(entry)))


def bring_back(job):
    """ "Bring them back": noted first, so a cut on the way is finished by the next start (tidy)."""
    entry = asked_entry(job)
    if entry['state'] == GOING:
        raise jobs.Stop('These files are being deleted already.' + jobs.AND_NOTHING_CHANGED)
    jobs.need(job, *places_of(entry))
    problem = back_problem(job.config, entry)
    if problem:
        raise jobs.Stop(problem + jobs.AND_NOTHING_CHANGED, where_advice(entry))
    job.progress('put_back')
    save_entry(job.state, {**entry, 'state': COMING})
    job.journal('put_back', True, entry=entry)
    left = put_back(entry)
    jobs.sync_drives(*{jobs.root_of(job.config, place) for place in places_of(entry)})
    also = look_again(job, entry) + kept_beside(job.state, job.config, entry, left)
    drop_entry(job.state, entry)
    drive = jobs.place_words(entry['items'][0]['place'])
    return filled(BACK[entry['what']], drive=drive) + also


FREED = 'The deleted files are gone for good. {size} is free again on {drive}.'
NOT_FREED = (
    'The deleted files are gone for good. The room on {drive} did not grow by as much. Snapshots of that drive you or '
    'your Linux made may still hold the files, and the room comes back when those snapshots are deleted.'
)
# Less room than this share of the size came back: something else still holds the files.
MOST = 0.5
NOT_ALL_DELETED = 'NekoServer could not delete all of these files yet. It tries again by itself every hour.'


def delete_now(job):
    """ "Delete now": the words and the PIN again, then what waited is removed from the drives."""
    entry = asked_entry(job)
    wanted = drive_parts.confirm_words(entry['what'])
    if not jobs.same_words(job.request.get('confirm', ''), wanted):
        raise nothing_deleted('The words you typed do not match.', f'Type exactly: {wanted}')
    if entry['state'] == COMING:
        raise nothing_deleted('These files are being put back already.')
    jobs.need(job, *places_of(entry))
    place = entry['items'][0]['place']
    root = jobs.root_of(job.config, place)
    before = jobs.free_bytes(root)
    job.journal('delete', True, entry=entry)
    try:
        empty_out(job.config, job.state, entry, job.progress)
    except OSError as error:
        # The record says these files are going: the timer goes on with them (timer_step).
        raise jobs.Stop(
            jobs.JobWords(NOT_ALL_DELETED + ' ') + jobs.trouble_said(error, job.config),
            jobs.READ_ONLY_ADVICE.format(drive=jobs.place_words(place)),
        ) from error
    grew = jobs.free_bytes(root) - before
    words = FREED if grew >= entry['bytes'] * MOST else NOT_FREED
    return filled(words, size=size_words(entry['bytes']), drive=jobs.place_words(place))


NOT_OURS = 'NekoServer does not know the folder {path}, so it leaves it alone. Look at it on the server.'


def empty_out(config, state, entry, progress=lambda *_given, **_named: None):
    """What waited in `entry` removed from its drives, for good: the only place in this file that
    deletes a person's files. Marked first, so a cut on the way goes on later and nothing half
    deleted is ever offered back; the record goes last. Only the folders this file made
    (own_top), never across another drive connected in one, and a link in one is removed, never
    followed."""
    save_entry(state, {**entry, 'state': GOING})
    for top in tops(entry):
        if not os.path.lexists(top):
            continue
        folder = own_top(config, top)
        inside = folder and jobs.drive_inside(folder)
        if folder is None:
            raise jobs.Stop(filled(NOT_OURS, path=technical(top)))
        if inside:
            raise jobs.Stop(jobs.drive_inside_words(inside), 'Then press Delete now again.')
        waits = [path for head in folder_heads(folder) for path in sorted(head.iterdir())]
        for done, each in enumerate(waits):
            progress('delete_files', percent=100 * done / len(waits))
            shutil.rmtree(each) if each.is_dir() and not each.is_symlink() else each.unlink()
        shutil.rmtree(folder)
    drop_entry(state, entry)


def folder_heads(folder):
    """The folders two levels down in a set-aside folder (nekoserver-deleted-.../library/movies),
    whose entries are removed one by one, so the page can say how far it is."""
    return [
        each
        for above in sorted(folder.iterdir())
        if above.is_dir() and not above.is_symlink()
        for each in sorted(above.iterdir())
        if each.is_dir() and not each.is_symlink()
    ]


# ---- the timer, and what a stop left behind ------------------------------------------------------


def due(entry, now):
    """What the timer does with an entry at the time `now`: 'go' (its time has come, and an earlier
    run said so too), 'note' (its time has come: write that down first), 'forget' (a note from
    another time, made while the clock was wrong), or None (it waits)."""
    noted = entry.get('due_noted')
    if entry['state'] == GOING:
        return 'go'
    if now < entry['until'] - NOTED_FIRST or entry['state'] != WAITING:
        return 'forget' if noted else None
    if not noted or noted > now:
        return 'note'
    return 'go' if now >= entry['until'] and now - noted >= NOTED_FIRST else None


def tidy(config, state, out=print):
    """What deleted.json asks for by now, done as far as the drives that are connected allow: files
    being put back when something stopped it, and those whose time has come."""
    for entry in entries(state):
        if out_of_reach(config, entry):
            continue
        try:
            if entry['state'] == COMING:
                finish_bringing_back(config, state, entry)
            else:
                timer_step(config, state, entry, time.time())
        except (OSError, RuntimeError) as error:
            out(f'The deleted files of {entry["kind"]} could not be finished yet: {error}')


def finish_bringing_back(config, state, entry):
    left = put_back(entry)
    for top in left:
        jobs.keep_left(state, config, entry['kind'], entry['id'], top, 'not_back')
    if entry.get('searches'):
        jobs.wait_for(state, look_again_waits(entry['searches']))
    drop_entry(state, entry)


def timer_step(config, state, entry, now):
    step = due(entry, now)
    if step == 'go':
        empty_out(config, state, entry)
    elif step == 'note':
        save_entry(state, {**entry, 'due_noted': now})
    elif step == 'forget':
        save_entry(state, {key: value for key, value in entry.items() if key != 'due_noted'})


LATER = 'Another task is at work: the deleted files are looked at again in an hour.'


def expire(config, state=None, out=print):
    """The hourly timer's run (nekoserver-deleted-files.service): under the operation lock, and only
    when nothing else is at work or waits to be finished; otherwise the next run does it."""
    from neko_common import OPERATION_LOCK, hold_operation

    if not entries(state) and not jobs.waiting(state):
        return 0
    held = hold_operation(OPERATION_LOCK)
    if held is None:
        out(LATER)
        return 0
    with held:
        if jobs.read_state(jobs.JOURNAL, state) or migrate.nothing_at_work() or jobs.nightly_at_work(config):
            out(LATER)
            return 0
        jobs.waiting_work(config, state, out)
        before = entries(state)
        tidy(config, state, out)
        if len(entries(state)) != len(before):
            look_after_the_timer(config, state, out)
    return 0


def look_after_the_timer(config, state, out):
    """The page's look written again, so it does not go on offering files that are gone."""
    try:
        jobs.write_state(jobs.LOOK, jobs.look(config, state=state), state)
    except Exception as error:  # noqa: BLE001 - the files are gone all the same
        out(f'The disks could not be scanned after the delete: {error}')


def undone(job, saved):
    """A delete or a move of a part cut off before its commit point, put back as far as its drives
    are connected (the rest once they are). Before the apps start, or with them stopped."""
    undo = saved.get('undo') or {}
    if job.action == 'move_part':
        return undone_move(job, undo)
    entry = undo['entry']
    if out_of_reach(job.config, entry):
        jobs.wait_for(job.state, put_back_waits(entry))
    else:
        kept_beside(job.state, job.config, entry, put_back(entry))
    if entry.get('searches'):
        jobs.wait_for(job.state, look_again_waits(entry['searches']))
    return None


def put_back_waits(entry):
    return {'job': 'put_back', 'place': entry['items'][0]['place'], 'entry': entry}


def do_waiting(config, waiting, state):
    """storage_jobs.do_waiting's work for this file's entries."""
    if waiting['job'] == 'look_again':
        app_searches.set_looking(config, waiting['searches'], True)
    elif waiting['job'] == 'put_back':
        entry = waiting['entry']
        gone = out_of_reach(config, entry)
        if gone:
            raise RuntimeError(gone)
        kept_beside(state, config, entry, put_back(entry))
    elif waiting['job'] == 'retire_part':
        retire_part(config, state, waiting)


def finished(job, saved, start=False):
    """A job on deleted files past its commit point, finished. `start`: the apps a delete stopped are
    started again (not before Docker at a start of the computer, which starts them itself)."""
    undo = saved['undo']
    entry = next((e for e in entries(job.state) if e['id'] == undo['entry']['id']), None)
    if job.action == 'delete_part':
        # The files are set aside already: only the record is left to write.
        save_entry(job.state, entry or undo['entry'])
        if start:
            migrate.start_again(undo.get('stopped'), job.out)
    elif entry and job.action == 'bring_back':
        finish_bringing_back(job.config, job.state, entry)
    elif entry:
        empty_out(job.config, job.state, entry, job.progress)


def cut_places(saved):
    """The drives a job of this file that was cut off still needs (its journal `saved`)."""
    undo = saved.get('undo') or {}
    if saved.get('job') == 'move_part':
        return [place for place in (undo.get('here'), undo.get('to')) if place]
    if saved.get('job') == 'delete_part' and saved.get('committed'):
        return []  # its files are set aside: only the record is left to write
    return places_of(undo['entry']) if undo.get('entry') else []


GIVEN_UP = {
    'bring_back': (
        'NekoServer stopped trying to finish the change. It puts these files back once their drive is connected again.'
    ),
    'delete_now': (
        'NekoServer stopped trying to finish the change. It deletes the rest of these files once their drive is '
        'connected again.'
    ),
    'delete_part': 'NekoServer finished the change: the files are set aside, and you can still bring them back.',
}


def given_up(job, saved):
    """Cancel this change, or Finish without that drive, past the commit point: what the record
    (deleted.json) still asks for is done later (tidy). Returns the words."""
    if job.action == 'move_part':
        return move_given_up(job)
    if job.action == 'delete_part':
        finished(job, saved, start=True)
    return GIVEN_UP[job.action]


# ---- the page's rows -----------------------------------------------------------------------------

ROW_WORDS = 'They go for good on {day}. Until then you can bring them back.'
ROW_GOING = 'NekoServer is deleting these files for good.'
ROW_COMING = 'NekoServer is putting these files back.'


def rows(config, state):
    """The look's "deleted": what waits, each with its words, whether it can be brought back and why
    not, and what "Delete now" asks for."""
    found = []
    for entry in entries(state):
        place = entry['items'][0]['place']
        gone = out_of_reach(config, entry)
        said = {GOING: ROW_GOING, COMING: ROW_COMING}.get(entry['state'])
        waits = entry['state'] == WAITING
        problem = gone or (back_problem(config, entry) if waits else None)
        found.append(
            {
                'id': entry['id'],
                'kind': entry['kind'],
                'files': drive_parts.NAMES[entry['what']],
                'place': place,
                'place_words': jobs.place_words(place),
                'bytes': entry['bytes'],
                'words': said or filled(ROW_WORDS, day=day(until(entry))),
                'can_back': waits and problem is None,
                'can_delete': entry['state'] != COMING and gone is None,
                'why_not': problem if gone or not problem else f'{problem} {where_advice(entry)}',
                'confirm_words': drive_parts.confirm_words(entry['what']),
            }
        )
    return found


ON_DRIVE = (
    'Deleted files that can still be brought back are on it. First press Bring them back or Delete now for them, on '
    'the card of those files.'
)


def on_drive(config, drive):
    """Why the connected Extra drive `drive` can't be given up yet: files wait on it; else None."""
    if jobs.away(config, drive):
        return None
    with contextlib.suppress(OSError):
        if any(jobs.DELETED_NAME.fullmatch(top.name) for top in jobs.root_of(config, drive).iterdir()):
            return ON_DRIVE
    return None


def forget_drive(state, drive):
    """What waited on a drive that is given up, forgotten: a new disk given its name never gets it."""
    kept = entries(state)
    left = [entry for entry in kept if drive not in places_of(entry)]
    if left != kept:
        save_entries(state, left)


# ---- move_part: a folder on an Extra drive goes to another -----------------------------------------

NOT_A_MADE_ONE = 'That folder cannot be moved from this page.'
NOT_CONNECTED_THERE = (
    'The folder on {drive} could not be connected to your library, so your apps go on using the one on {here}.'
)


def move_part(job):
    """The one move beside storage_jobs.move: the same copy, pause and comparison (copied_whole),
    then one entry of the settings changes its path. The apps see the same folder name as before,
    so they keep what they know of these files. The old folder stays, among the Set-aside files."""
    config, kind, to = job.config, job.request['kind'], job.request['to']
    part = drive_parts.part_named(config, kind, job.request['part'])
    if part is None or part['type'] != drive_parts.MADE:
        raise jobs.Stop(NOT_A_MADE_ONE + jobs.AND_NOTHING_CHANGED, jobs.LOOK_AGAIN)
    if to not in extra_drives(config) or to == part['place']:
        raise jobs.Stop('Choose another Extra drive for these files.' + jobs.AND_NOTHING_CHANGED, jobs.LOOK_AGAIN)
    here, source = part['place'], Path(part['folders'][0]['path'])
    jobs.need(job, here, to)
    size = jobs.du([source])
    problem = drive_parts.part_target_problem(config, part, to, size)
    if problem:
        raise jobs.Stop(problem + jobs.AND_NOTHING_CHANGED)
    staging = jobs.root_of(config, to) / jobs.NEW_COPY.format(kind=kind, id=job.id)
    if os.path.lexists(staging):
        raise jobs.Stop(
            f'Something already has the name NekoServer gives the new copy: {staging}.' + jobs.AND_NOTHING_CHANGED
        )
    target = jobs.root_of(config, to) / source.relative_to(jobs.root_of(config, here))
    job.journal(
        'copy', False, staging=str(staging), here=here, to=to, source=str(source), target=str(target), part=part['id']
    )
    copied = staging / source.name
    try:
        stopped = jobs.copied_whole(job, kind, to, [source], [copied], size)
        switch_part(job, copied, target)
    except BaseException as error:
        if not committed(job):
            undone_after(job, error)
        raise
    connect_part(job)
    return moved_words(job, part, set_up_again(job, stopped)) + jobs.free_words(config, here)


def undone_after(job, error):
    try:
        undone_move(job, job.undo())
    except Exception as trouble:  # noqa: BLE001
        raise jobs.NotUndone(error, trouble) from trouble
    finally:
        migrate.start_again(job.undo().get('stopped'), job.out)


def switch_part(job, copied, target):
    """The new copy moved to its place, and the settings written (the commit point)."""
    # What is put there, to know it again: an undo removes that and nothing else.
    job.journal('switch', False, print=migrate.contents(copied), made=not target.parent.exists())
    job.progress('switch')
    jobs.need(job, *jobs.job_places(job))
    jobs.gone_or_empty(target)
    if not target.parent.exists():
        target.parent.mkdir()
        os.chmod(target.parent, 0o755)  # as media_locations.make: the apps must get through it
    os.rename(copied, target)
    copied.parent.rmdir()
    jobs.sync_drives(target)
    row, was, now = changed_row(job.config, job.request['kind'], job.undo()['part'], target, job.undo()['to'])
    job.commit('switch', [['placement', row, now]], was=was)


def changed_row(config, kind, slot, target, to):
    """(the row of "placement" that names the folder with this slot, the row now, and the row with
    the folder at `target` on the drive `to`): its slot and everything chosen for it stay."""
    import existing_media

    table = config['placement']
    entry = next(e for e in drive_parts.entries(config, kind) if e['slot'] == slot)
    found = existing_media.check(config, entry['holds'], str(target), entry['new_files'])
    if entry['new_files'] and not (found.get('new_files') or {}).get('ok'):
        raise jobs.Stop(str(found['new_files']['reason']) + jobs.AND_NOTHING_CHANGED)
    fields = {key: found[key] for key in ('path', 'mount', 'share', 'fstype')}
    extra = [
        {**each, **fields, 'made': to, 'slot': slot}
        if each.get('holds') == entry['holds'] and existing_media.slot_of(each) == slot
        else each
        for each in existing_media.listed_extras(table, kind)
    ]
    return kind, table[kind], {**table[kind], 'extra': extra}


def connect_part(job):
    """With the apps still stopped, the new folder connected where they see the old one now. When it
    can not be, the settings name the old one again: no app has written in the new one."""
    try:
        connected = connect(job.config, job.undo()['part'], job.out)
    except (OSError, RuntimeError) as error:
        job.out(f'The folder could not be connected: {error}')
        connected = False
    if connected:
        job.journal('connected', True, connected=True)
        return
    here = back_to_old(job)
    migrate.start_again(job.undo().get('stopped'), job.out)
    raise jobs.Stop(
        filled(NOT_CONNECTED_THERE, drive=jobs.place_words(job.undo()['to']), here=here)
        + ' '
        + jobs.FILES_AND_SETTINGS_KEPT,
        'Restart your server, then try again.',
    )


def connect(config, slot, out):
    """Every connected folder bound as the settings say (existing_media.use_in_place); whether the
    one with this slot now is."""
    import existing_media

    rows = existing_media.use_in_place(config, log=out)
    return any(row['slot'] == slot and row['mounted'] for row in rows)


def back_to_old(job):
    """A switch turned round before any app used the new folder: the settings name the old one again,
    and the new copy, compared with it and not used since, is removed. Returns its drive's name."""
    undo = job.undo()
    job.journal('part_back', True, change=[['placement', job.request['kind'], undo['was']]])
    jobs.apply_change(job.config, job.undo()['change'])
    job.save_settings()
    with contextlib.suppress(OSError, RuntimeError):  # setup and the next start connect it too
        connect(job.config, undo['part'], job.out)
    if not jobs.away(job.config, undo['to']):
        undone_move(job, undo)
    return jobs.place_words(undo['here'])


def undone_move(job, undo):
    """The new copy taken away again: out of its place while it is exactly what the job put there,
    then removed. One something was saved in since is kept, and listed."""
    if jobs.away(job.config, undo['to']):
        return
    staging, target = Path(undo['staging']), Path(undo['target'])
    copied = staging / target.name
    keep = False
    if undo.get('print') and target.is_dir() and not os.path.lexists(copied):
        keep = migrate.contents(target) != undo['print'] or bool(jobs.drive_inside(target))
        staging.mkdir(mode=0o700, exist_ok=True)
        os.rename(target, copied)
    if undo.get('made'):
        with contextlib.suppress(OSError):
            target.parent.rmdir()
    if staging.is_dir():
        jobs.drop_staging(job, staging, keep)


def set_up_again(job, stopped):
    """Setup run again, so every service knows the new drive; then the old folder set aside and the
    apps started. Returns what stopped setup, or None."""
    job.journal('start', True)
    job.progress('start')
    trouble = None
    if not job.undo().get('set_up'):
        try:
            jobs.setup_again(job)
        except Exception as error:  # noqa: BLE001
            trouble = error
        job.journal('start', True, set_up=True)
    try:
        waits = retire_waits(job)
        if jobs.away(job.config, waits['place']):
            jobs.wait_for(job.state, waits)
        else:
            retire_part(job.config, job.state, waits)
    except (OSError, RuntimeError) as error:
        job.out(f'The old folder could not be set aside yet: {error}')
        jobs.wait_for(job.state, retire_waits(job))
    finally:
        migrate.start_again(stopped, job.out)
        jobs.paused(job)
    return trouble


def retire_waits(job):
    undo = job.undo()
    return {'job': 'retire_part', 'place': undo['here'], 'kind': job.request['kind'], 'id': job.id,
            'source': undo['source'], 'part': undo['part']}  # fmt: skip


def retire_part(config, state, waits):
    """The old folder of a moved part renamed out of the apps' way and recorded as Set-aside files
    with its fingerprint: deleted from the page only while it is still exactly that. Never while the
    settings still name it."""
    source = Path(waits['source'])
    named = [e['path'] for e in drive_parts.entries(config, waits['kind'])]
    if str(source) in named or not source.is_dir():
        return
    top = jobs.root_of(config, waits['place']) / jobs.OLD_PART.format(kind=waits['kind'], id=waits['id'])
    os.rename(source, top)
    jobs.keep_left(state, config, waits['kind'], waits['id'], top, 'old_part', part=waits['part'])


MOVED = '{files} are on {to} now. The old copy stays on {here}, under Set-aside files, until you delete it.'
MOVED_MUSIC = 'Music is on {to} now. The old copy stays on {here}, under Set-aside files, until you delete it.'
BUT_SETUP = ' Setup was run again for the move, and a step of it failed: {other}'


def moved_words(job, part, trouble):
    undo = job.undo()
    words = MOVED_MUSIC if part['kind'] == 'music' else MOVED
    said = filled(
        words,
        files=drive_parts.NAMES[part['what']],
        to=jobs.place_words(undo['to']),
        here=jobs.place_words(undo['here']),
    )
    if trouble is None:
        return said
    quote = jobs.Quoted(trouble)
    raise jobs.Stop(
        jobs.quoting(said + filled(BUT_SETUP, other=str(quote)), quote),
        'Once that is fixed, run setup again: sudo bash install.sh',
    )


def arrived(undo):
    """Whether every file the move copied is in the new folder: a power cut right after the switch can
    lose what a drive had not written yet."""
    return jobs.file_count(undo['target']) >= (undo.get('copied') or [0])[0]


def connect_before_docker(job, saved):
    """A move of a part cut off after its switch, at the start before any app runs: the folder on the
    new drive connected, or, when that drive is away or it can not be connected and no app has used it
    yet, the old one named again. True when the change ended here."""
    undo = saved['undo']
    turned_round = saved['phase'] == 'part_back'
    if undo.get('connected') and not turned_round:
        return False
    if not turned_round and not jobs.away(job.config, undo['to']) and arrived(undo):
        with contextlib.suppress(OSError, RuntimeError):
            if connect(job.config, undo['part'], job.out):
                job.journal('connected', True, connected=True)
                return False
    back_to_old(job)
    return True


def move_given_up(job):
    """Finish without that drive, for a move of a part past its commit point: with the new drive
    lost, the settings name the old folder again, which still has everything the move copied."""
    undo = job.undo()
    migrate.start_again(undo.get('stopped'), job.out)
    if not jobs.away(job.config, undo['to']):
        jobs.wait_for(job.state, retire_waits(job))
        return 'NekoServer stopped trying to finish the change. Run setup again so every app matches your settings: sudo bash install.sh'
    here = back_to_old(job)
    return filled(
        'NekoServer stopped trying to finish the change. Your apps use the folder on {here} again, as it was before the '
        'move. What they saved on {to} since is only there. Run setup again so every app matches your settings: sudo '
        'bash install.sh',
        here=here,
        to=jobs.place_words(undo['to']),
    )


def finish_move(job):
    """A move of a part cut off after its switch, finished once Docker is up: setup for the new drive,
    and the old folder set aside. The apps already use the new folder (connect_before_docker)."""
    trouble = set_up_again(job, job.undo().get('stopped') or [])
    if trouble:
        part = drive_parts.part_named(job.config, job.request['kind'], job.undo()['part'])
        moved_words(job, part, trouble)


def old_part_problem(config, entry):
    """Why the old copy of a moved folder must not be deleted now, or None: the drive with the new
    folder is away, so the old copy may be the only one within reach."""
    if entry.get('step') != 'old_part':
        return None
    part = drive_parts.part_named(config, entry['kind'], entry.get('part'))
    gone = part and part['place'] and jobs.away(config, part['place'])
    if not gone:
        return None
    return filled('{gone} So this old copy may be the only one you can reach.', gone=gone)


def only_in_old_part(job, entry):
    """Stop unless every file of the old copy is in the folder the apps use now, with the same
    contents (as storage_jobs.only_here_check for a whole kind)."""
    job.progress('compare')
    part = drive_parts.part_named(job.config, entry['kind'], entry.get('part'))
    found = None
    if part and part['type'] == drive_parts.MADE and Path(part['folders'][0]['path']).is_dir():
        lines = migrate.differences(entry['path'], part['folders'][0]['path'])
        if not migrate.comparison_stopped(lines):
            found = [line.split(' ', 1)[-1] for line in lines if jobs.counted_line(line)]
    jobs.refuse_only_here(job, entry['kind'], entry['path'], 'copy', found)


# ---- a new disk, then the move ---------------------------------------------------------------------
# "Erase it and move Photos there" is two jobs, never one: the disk is added to its end, and only then
# the move starts, with a journal of its own.

TOO_SMALL = 'That disk is too small: {files} need {need}, and the disk has {size}.'
# What a new ext4 filesystem keeps for itself and for root, as a share of the disk.
FILESYSTEM_KEEPS = 0.07
NOT_MOVED_YET = (
    ' Everything in {files} is still where it was. To move it, press Replace this drive… and choose {drive}.'
)
READY = '{drive} is ready. '


def drives_now(config):
    return set(extra_drives(config))


def refuse_too_small(job, row):
    """Stop before a disk is erased for a move that would not fit on it."""
    then = job.request.get('then')
    if not then:
        return
    part = drive_parts.part_named(job.config, then['kind'], then['part'])
    if part is None:
        raise jobs.Stop(GONE_SINCE + jobs.AND_NOTHING_CHANGED, jobs.LOOK_AGAIN)
    need = int(jobs.du([Path(folder['path']) for folder in part['folders']]) * jobs.MARGIN)
    if need > row['size_bytes'] * (1 - FILESYSTEM_KEEPS):
        words = filled(
            TOO_SMALL,
            files=jobs.KIND_NAMES[then['kind']],
            need=size_words(need),
            size=size_words(row['size_bytes']),
        )
        raise jobs.Stop(words + jobs.AND_NOTHING_CHANGED)


def move_after(request, before, config):
    """The move that follows the drive `request` added, as a request of its own; else None."""
    then = request.get('then')
    new = sorted(drives_now(config) - before)
    if request['job'] != 'use' or not then or len(new) != 1:
        return None
    whole = then['part'] == drive_parts.LIBRARY
    return {
        'format': jobs.FORMAT,
        'id': os.urandom(8).hex(),
        'job': 'move' if whole else 'move_part',
        'kind': then['kind'],
        'to': new[0],
        'ready': new[0],
        **({} if whole else {'part': then['part']}),
    }


def with_the_move(job, state, message):
    """`message`, the end of one of the two jobs, with what it leaves out: the move that has not begun,
    or the drive that is ready although the move did not go through."""
    then, drive = job.request.get('then'), job.undo().get('drive')
    if then and drive and state in ('done', 'resumed', 'problem'):
        named = {'files': jobs.KIND_NAMES[then['kind']], 'drive': jobs.place_words(drive)}
        return message + filled(NOT_MOVED_YET, **named)
    if job.request.get('ready') and state != 'done':
        return filled(READY, drive=jobs.place_words(job.request['ready'])) + message
    return message


# The works this file does once a drive or an app is there again (storage_jobs.do_waiting).
WAITS = ('look_again', 'put_back', 'retire_part')
WORK = {'move_part': move_part, 'delete_part': delete_part, 'bring_back': bring_back, 'delete_now': delete_now}
