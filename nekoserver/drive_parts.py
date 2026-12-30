"""One app's files on one drive, a "part": what the Drives page's cards list, and what may be
done with each (STORAGE.md, "Each app's files, drive by drive"). This file only reads;
part_jobs.py acts.

  library   the kind's own folders (placement.DATA_FOLDERS) on the drive "locations" names
  made      <drive>/media/movies, tv or music, only when the settings say NekoServer made it
            ("made" of the entry, media_locations.make)
  own       any other folder connected on the Media folders page: a person's own, or one that
            held files when it was connected. Shown; never moved, never deleted

Which folder an app uses is always taken from the settings, never from a path or a name found
on a drive. Nothing a person sees calls it a "part": the page names the files and the drive."""

import contextlib
import os
from pathlib import Path

import existing_media
import known_copies
import storage_jobs as jobs
from neko_common import SHARED, app_named, extra_drives
from translatable import counted, filled, listed, number, size_words, technical

LIBRARY, MADE, OWN = 'library', 'made', 'own'
# The kinds whose card lists parts. The backups have their own rules, on the Backups page.
KINDS = ('photos', 'movies', 'music', 'cloud')
# The kinds that can be on several drives at once; photos and Nextcloud files have one place.
SPREAD = ('movies', 'music')
# The app whose database lists the files of a kind: the two go together, so the files may be
# deleted only once the app was removed.
APP_OF = {'photos': 'immich', 'cloud': 'nextcloud'}
# That app's settings and database, as folders of the apps drive (remove_apps.py leaves them).
APP_FOLDERS = {app: (f'appdata/{app}', f'compose/{app}') for app in APP_OF.values()}
# How long deleted files wait before they are really gone (the owner's decision of 2026-12-30).
DELETED_DAYS = 7


# ---- the parts ------------------------------------------------------------------------------


def on_a_nas(config, place):
    """The drive `place` is a folder a NAS shares."""
    key = {'ssd': 'data_ssd', 'media': 'media_hdd'}.get(place, place)
    network = ((config.get('storage') or {}).get(key) or {}).get('network')
    return isinstance(network, dict) and bool(network.get('export'))


def uuid_of(config, place):
    """The filesystem the settings name for the drive `place`; '' when they name none."""
    key = {'ssd': 'data_ssd', 'media': 'media_hdd'}.get(place, place)
    return ((config.get('storage') or {}).get(key) or {}).get('uuid') or ''


def removed_app(config, kind):
    """The app that must be removed before the files of `kind` are deleted, when it is; else None."""
    import gateway_tools

    app = APP_OF.get(kind)
    return app if app and not gateway_tools.installed(config, app) else None


def entries(config, kind):
    """The folders of `kind` connected on the Media folders page (existing_media.extras)."""
    return [e for e in existing_media.extras(config) if existing_media.category_of(e['holds'])[0] == kind]


def made_on(config, entry):
    """The Extra drive NekoServer made this connected folder on, or None for a person's own: the
    settings' own mark, and only while the path is the one NekoServer gives such a folder."""
    from media_locations import made_folder

    drive = entry.get('made')
    if drive not in extra_drives(config):
        return None
    return drive if entry['path'] == str(made_folder(config, drive, entry['holds'])) else None


def library_part(config, kind):
    place = jobs.place_of(config, kind)
    folders = [
        {'place': place, 'path': str(jobs.root_of(config, place) / rel), 'skip': list(skip), 'leave': True}
        for rel, skip in zip(jobs.kind_folders(kind), jobs.kind_skips(kind))
    ]
    return {'id': LIBRARY, 'type': LIBRARY, 'kind': kind, 'what': kind, 'place': place, 'folders': folders}


def entry_part(config, kind, entry):
    drive = made_on(config, entry)
    return {
        'id': entry['slot'],
        'type': MADE if drive else OWN,
        'kind': kind,
        'what': WHAT_MADE[entry['holds']],
        'place': drive,
        'folders': [{'place': drive, 'path': entry['path'], 'skip': [], 'leave': True}],
    }


def parts(config, kind):
    """Every part of `kind`, the library first, from the settings alone."""
    spread = [entry_part(config, kind, e) for e in entries(config, kind)] if kind in SPREAD else []
    return [library_part(config, kind), *spread]


def part_named(config, kind, id_):
    return next((part for part in parts(config, kind) if part['id'] == id_), None)


def to_delete(config, part):
    """Every folder a delete of `part` sets aside, and nothing else: [{'place', 'path', 'skip',
    'leave', 'whole'}]. `skip`: names in it that are another kind's (never touched); `leave`: an
    empty folder stays in its place, as the apps use it; `whole`: put back only as one piece (a
    database). The one list, pinned by test_drive_parts.py: a new folder never joins unnoticed."""
    app = APP_OF.get(part['kind'])
    root = jobs.root_of(config, 'ssd')
    database = [
        {'place': 'ssd', 'path': str(root / rel), 'skip': [], 'leave': False, 'whole': True}
        for rel in (APP_FOLDERS[app] if app else ())
    ]
    # Beside its database, the files too are put back only as one piece.
    return [{**folder, 'whole': bool(app)} for folder in part['folders']] + database


def held(folder):
    """What a folder of a part holds that is its own, as paths to measure."""
    path = Path(folder['path'])
    return jobs.own_entries(path, folder['skip']) if folder['skip'] else [path]


# ---- what the page says of each -------------------------------------------------------------

WHAT_MADE = {'movies': 'only_films', 'tv': 'only_shows', 'music': 'music'}
# What a part holds, as its line, its question and its button say it.
NAMES = {
    'movies': 'Films and shows',
    'only_films': 'Films',
    'only_shows': 'Shows',
    'music': 'Music',
    'photos': 'Photos',
    'cloud': 'Nextcloud files',
}
# The words a person types to confirm: a format like storage_jobs.CONFIRM_DELETE, never reworded
# or translated. "delete all ...", not an old copy's "delete ...": a habit must not work here.
CONFIRM_ALL = 'delete all {what}'
CONFIRM_WHAT = {
    'movies': 'films and shows',
    'only_films': 'films',
    'only_shows': 'shows',
    'music': 'music',
    'photos': 'photos',
    'cloud': 'Nextcloud files',
}
TITLES = {
    'movies': 'Delete all films and shows on {drive}?',
    'only_films': 'Delete all films on {drive}?',
    'only_shows': 'Delete all shows on {drive}?',
    'music': 'Delete all music on {drive}?',
    'photos': 'Delete all photos on {drive}?',
    'cloud': 'Delete all Nextcloud files on {drive}?',
}
BUTTONS = {
    'movies': 'Delete all films and shows',
    'only_films': 'Delete all films',
    'only_shows': 'Delete all shows',
    'music': 'Delete all music',
    'photos': 'Delete all photos',
    'cloud': 'Delete all Nextcloud files',
}
# The first explanation, always under the button.
EXPLAINED = {
    'movies': 'Deletes every film, every show and their downloads on this drive: {size}.',
    'only_films': 'Deletes every film in this folder: {size}.',
    'only_shows': 'Deletes every show in this folder: {size}.',
    'music': 'Deletes all your music on this drive, with its downloads: {size}.',
    'photos': "Deletes every photo and video of everyone in the family, and Immich's albums, people and accounts: {size}.",
    'cloud': "Deletes every Nextcloud file of everyone in the family, and Nextcloud's settings and accounts: {size}.",
}
WAITS = 'They wait {days} days first, so you can still bring them back.'
# The window's "What is deleted".
DELETED = {
    'movies': '{size} on {drive}: {films}, {shows} and everything in their downloads folder.',
    'only_films': '{size} on {drive}: {films}.',
    'only_shows': '{size} on {drive}: {shows}.',
    'music': '{size} on {drive}: all your music there and its downloads.',
    'photos': (
        "{size}: the photos and videos of everyone in the family, on {drive}, and Immich's albums, people and "
        'accounts, on {apps}.'
    ),
    'cloud': (
        "{size}: the Nextcloud files of everyone in the family, on {drive}, and Nextcloud's settings, accounts and "
        'calendars, on {apps}.'
    ),
}
YOURS_TOO = 'That includes files you put there yourself, and anything saved there before the delete starts.'
FILMS = {'one': '{count} film', 'other': '{count} films'}
SHOWS = {'one': '{count} show', 'other': '{count} shows'}
# The window's "Can it be brought back?": first the wait, then what is left after it.
BACK_FIRST = (
    'For {days} days, yes: press Bring them back on this page. The room on the drive is free again only after those '
    '{days} days, or when you press Delete now.'
)
NO_BACKUP = 'After that, no. Films and shows are not in any of your backups.'
NO_COPY = 'After that, no. NekoServer knows of no copy of these files.'
COPIES = (
    'After that, only from a copy. NekoServer knows of these: {copies}. Files added after those days are gone for good.'
)
# The window's "What stays".
STAYS_FIRST = {
    'movies': 'Jellyfin stays installed, with its users and what they watched. Every backup and all your other files stay.',
    'only_films': (
        'Films and shows on your other drives, every backup and all your other files. Jellyfin stays installed, with '
        'its users and what they watched.'
    ),
    'only_shows': (
        'Films and shows on your other drives, every backup and all your other files. Jellyfin stays installed, with '
        'its users and what they watched.'
    ),
    'music': 'Navidrome stays installed, with its users and playlists. Every backup and all your other files stay.',
    'photos': 'Every backup, and all your other apps and files.',
    'cloud': (
        'Every backup, and all your other apps and files. NekoServer does not touch the copies on your '
        "family's computers."
    ),
}
ALSO_STAYS = 'These stay too: {places}.'
# The window's "What else happens".
PAUSE = 'Your apps pause for a minute or two, then start again by themselves.'
ELSE = {
    'movies': 'Radarr and Sonarr stop looking for these films and shows, so they are not downloaded again.',
    'only_films': 'Radarr stops looking for these films, so they are not downloaded again.',
    'only_shows': 'Sonarr stops looking for these shows, so they are not downloaded again.',
    'music': 'Lidarr stops looking for this music, so it is not downloaded again.',
}
TICK = 'I understand that these files are gone for good after {days} days.'

# Why there is no delete button, when the files are there.
REMOVE_FIRST = {
    'photos': (
        'To delete all photos, first remove Immich on the Add apps page. That keeps your photos. The delete button '
        'then appears here. To delete some photos, delete them in Immich.'
    ),
    'cloud': (
        'To delete all Nextcloud files, first remove Nextcloud on the Add apps page. That keeps your files. The delete '
        'button then appears here. To delete some files, delete them in Nextcloud.'
    ),
}
ON_A_NAS = 'This drive is a shared folder on your NAS. NekoServer cannot delete all files there from this page. Delete them on the NAS.'
OWN_WORDS = 'NekoServer never deletes files here. To stop using it, open Media folders.'
NEW_HERE = {
    'movies': 'New downloads are saved here.',
    'only_films': 'New films are saved here.',
    'only_shows': 'New shows are saved here.',
    'music': 'New music is saved here.',
}


def confirm_words(what):
    return CONFIRM_ALL.format(what=CONFIRM_WHAT[what])


def top_folders(path):
    """How many films or shows a library folder holds: each is one folder at its top."""
    try:
        return sum(1 for entry in Path(path).iterdir() if entry.is_dir() and not entry.is_symlink())
    except OSError:
        return 0


def film_counts(part):
    """{'films', 'shows'} in words, from the folders of this part that hold them."""
    found = {}
    for folder in part['folders']:
        name = Path(folder['path']).name
        for holds, forms, key in (('movies', FILMS, 'films'), ('tv', SHOWS, 'shows')):
            if name == holds:
                count = top_folders(folder['path'])
                found[key] = counted(count, forms, count=number(count))
    return found


def back_words(config, part):
    """Whether these files can be brought back, as sentences, and whether no copy is known."""
    first = filled(BACK_FIRST, days=DELETED_DAYS)
    copies = known_copies.copies_of(config, part['kind'], part['place'], part['folders'][0]['path'], jobs.place_words)
    if not copies:
        return [first, NO_BACKUP if part['kind'] == 'movies' else NO_COPY], True
    return [first, filled(COPIES, copies=listed([copy['words'] for copy in copies]))], False


def staying(config, part):
    """What stays, said by name: the other places the same app's files are in."""
    others = [
        technical(other['folders'][0]['path']) if other['type'] == OWN else named_part(other)
        for other in parts(config, part['kind'])
        if other['id'] != part['id']
    ]
    said = [STAYS_FIRST[part['what']]]
    return said + ([filled(ALSO_STAYS, places=listed(others))] if others else [])


def named_part(part):
    """A part as a sentence names it: "Films on Extra drive d3"."""
    return filled('{files} on {drive}', files=NAMES[part['what']], drive=jobs.place_words(part['place']))


def delete_window(config, part, size):
    """What the delete's window says and asks, from the facts as they are now."""
    named = {'drive': jobs.place_words(part['place']), 'apps': jobs.place_words('ssd'), 'size': size_words(size)}
    back, no_copy = back_words(config, part)
    what = part['what']
    return {
        'title': filled(TITLES[what], **named),
        'action': BUTTONS[what],
        'explained': [filled(EXPLAINED[what], **named), filled(WAITS, days=DELETED_DAYS)],
        'deleted': [filled(DELETED[what], **named, **film_counts(part)), YOURS_TOO],
        'back': back,
        'no_copy': no_copy,
        'stays': staying(config, part),
        'else': [PAUSE, *([ELSE[what]] if finds_new(config, part['kind']) else [])],
        'tick': filled(TICK, days=DELETED_DAYS),
        'confirm_words': confirm_words(what),
        # The drive as the page shows it: the job refuses another one in its place.
        'uuid': uuid_of(config, part['place']),
    }


def finds_new(config, kind):
    """Whether an app of this server looks for new files of `kind` by itself."""
    import existing_page

    return kind in SPREAD and any(existing_page.downloads(config, holds) for holds in media_of(kind))


def media_of(kind):
    """The Media folders page's names of what `kind` holds: ("movies", "tv") or ("music",)."""
    return tuple(holds for holds, (row, *_) in existing_media.CATEGORIES.items() if row == kind)


def delete_why_not(config, part):
    """Why this part has no delete button, in words, or None."""
    if part['type'] == OWN:
        return OWN_WORDS
    gone = jobs.away(config, part['place'])
    if gone:
        return gone
    if part['kind'] in APP_OF and not removed_app(config, part['kind']):
        return REMOVE_FIRST[part['kind']]
    return ON_A_NAS if on_a_nas(config, part['place']) else None


def part_targets(config, part, size):
    """The drives a folder NekoServer made on an Extra drive may move to."""
    found = []
    for to in sorted(extra_drives(config)):
        if to != part['place']:
            why = part_target_problem(config, part, to, size)
            found.append({'to': to, 'words': jobs.place_words(to), 'ok': why is None, 'why_not': why})
    return found


HAS_ONE = '{drive} already has a folder of NekoServer for these files. NekoServer does not join two folders.'
NOT_EMPTY = (
    '{path} already holds files, and NekoServer cannot tell whose they are. It moves files only into an empty folder.'
)


def part_target_problem(config, part, to, size):
    """Why the part (holding `size` bytes) can't move to the Extra drive `to`, or None."""
    from media_locations import drive_there, made_folder

    gone = jobs.away(config, to)
    if gone:
        return gone
    if to not in extra_drives(config) or not drive_there(config, to):
        return filled('{drive} cannot take these files.', drive=jobs.place_words(to))
    if jobs.same_drive(jobs.root_of(config, to), jobs.root_of(config, part['place'])):
        return filled('These files are on {drive} already.', drive=jobs.place_words(to))
    holds = Path(part['folders'][0]['path']).name
    if any(e['holds'] == holds and made_on(config, e) == to for e in entries(config, part['kind'])):
        return filled(HAS_ONE, drive=jobs.place_words(to))
    folder = made_folder(config, to, holds)
    if os.path.lexists(folder) and (folder.is_symlink() or not folder.is_dir() or any(folder.iterdir())):
        return filled(NOT_EMPTY, path=technical(folder))
    return jobs.room_problem(config, to, size, filled('moving {files}', files=NAMES[part['what']]))


def part_row(config, part, measure, new_files):
    """One part as the page's card lists it."""
    gone = jobs.away(config, part['place']) if part['place'] else None
    waiting = (
        to_delete(config, part) if part['kind'] in APP_OF and removed_app(config, part['kind']) else part['folders']
    )
    size = 0 if gone or part['type'] == OWN else measure([path for folder in waiting for path in held(folder)])
    why_not = delete_why_not(config, part)
    return {
        'id': part['id'],
        'type': part['type'],
        'words': NAMES[part['what']],
        'place': part['place'],
        'place_words': jobs.place_words(part['place']) if part['place'] else None,
        'path': part['folders'][0]['path'],
        'bytes': size,
        'new_words': NEW_HERE.get(part['what']) if new_files else None,
        'targets': part_targets(config, part, size) if part['type'] == MADE and not gone else [],
        'delete': delete_window(config, part, size) if why_not is None and size else None,
        'delete_why_not': why_not if size or gone or part['type'] == OWN else None,
    }


def new_files_in(config, part):
    """Whether the kind's new downloads are saved in this part (False when nothing downloads)."""
    import existing_page

    if part['kind'] not in SPREAD:
        return False
    if part['type'] != LIBRARY:
        entry = next(e for e in entries(config, part['kind']) if e['slot'] == part['id'])
        return entry['new_files'] and existing_page.downloads(config, entry['holds'])
    return any(
        existing_page.downloads(config, holds) and not existing_media.new_files_entry(config, holds)
        for holds in media_of(part['kind'])
    )


def look(config, measure):
    """The look's "parts": {kind: {'app_removed', 'rows', 'add'}}. A kind whose settings can not be read
    (setup says what is wrong with them) is left out: the card then shows the kind as a whole, and the
    rest of the look is never lost for it."""
    found = {}
    for kind in KINDS:
        with contextlib.suppress(RuntimeError, OSError):
            found[kind] = kind_look(config, kind, measure)
    return found


def kind_look(config, kind, measure):
    app = removed_app(config, kind)
    rows = [part_row(config, part, measure, new_files_in(config, part)) for part in parts(config, kind)]
    return {
        # Said only while files of a removed app are there: an app never added has none.
        'app_removed': filled('{app} is removed', app=app_named(app)) if app and rows[0]['bytes'] else None,
        'rows': rows,
        'add': add_drives(config, kind) if kind in SPREAD else None,
    }


def add_drives(config, kind):
    """The Extra drives "Add a drive" can give this kind a folder on: connected, and without one
    of NekoServer's folders for one of the kind's media yet (the Media folders page asks the rest)."""
    from media_locations import drives_offered

    offered = {row['drive']: row['words'] for each in media_of(kind) for row in drives_offered(config, each)}
    return [{'drive': drive, 'words': words} for drive, words in sorted(offered.items())]


# ---- the folders NekoServer does not look after ----------------------------------------------


def tops_of_nekoserver():
    """Every name NekoServer itself gives a folder at the top of a drive: the uninstaller's own
    list, which decides what it may remove, and the folder made on Extra drives."""
    import media_locations
    import uninstaller

    placed = {name for places in uninstaller.DRIVE_PLACES.values() for _drive, name in places}
    return {
        *uninstaller.SSD_DATA,
        *placed,
        *uninstaller.FILESYSTEM_OWN,
        uninstaller.GROUP_DRIVE_OWN,
        SHARED['cards']['folder'],  # the backup cards' own records, on the apps drive
        media_locations.MADE_IN,
    }


def not_looked_after(config, place, measure):
    """[{'name', 'path', 'bytes'}]: the folders at the top of the drive `place` that NekoServer
    did not make and that are not connected on the Media folders page. Only their names and sizes
    are said: what they are for is never guessed, and nothing here moves or deletes them. Hidden
    folders (a desktop's bin, a filesystem's snapshots) are left out."""
    if jobs.away(config, place):
        return []
    known = tops_of_nekoserver()
    found = []
    try:
        tops = sorted(jobs.root_of(config, place).iterdir())
    except OSError:
        return []
    for top in tops:
        ours = top.name in known or top.name.startswith(('.', 'nekoserver-'))
        if ours or top.is_symlink() or not top.is_dir() or jobs.person_folder(config, top):
            continue
        found.append({'name': top.name, 'path': str(top), 'bytes': measure([top])})
    return found


NOT_LOOKED_AFTER = {
    'one': 'This drive also holds {count} folder that NekoServer does not look after.',
    'other': 'This drive also holds {count} folders that NekoServer does not look after.',
}


def others_look(config, measure):
    """The look's "others": for each drive with such folders, the line and the folders."""
    found = []
    for place in jobs.places(config):
        rows = not_looked_after(config, place, measure)
        if rows:
            found.append(
                {
                    'place': place,
                    'place_words': jobs.place_words(place),
                    'words': counted(len(rows), NOT_LOOKED_AFTER),
                    'folders': rows,
                }
            )
    return found
