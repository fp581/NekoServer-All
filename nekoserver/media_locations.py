#!/usr/bin/env python3
"""The dashboard's Media folders page, done as root (DASHBOARD.md, "Media folders").

After setup, a person can connect more folders of films, shows or music, take one away,
and choose where new downloads go, on the dashboard. The page asks the control service
(control.rs), which checks the request, writes it to a file in its own folder and starts
nekoserver-media-folders.service; that runs this file:

  sudo python3 media_locations.py run --request /run/nekoserver-control/media-folders/request.json
  sudo python3 media_locations.py look      what the page shows, in a terminal

Every change is made by the code setup uses for the same choice (existing_media.py and
existing_page.py): the folder is checked as the apps' account, saved in the settings
(both copies: the one on the SSD and the one setup was run from), bound into the
library, and the apps that see it are told (restarted, given the library, the root
folder). So a change here and a setup run give the same server. The person's files are
never changed, moved or deleted; taking a folder away only disconnects it.

The answer goes to result.json beside the request, which the page shows: what was done,
what each app said, and the next step when something needs the person.
"""

from translatable import counted, filled, listed, technical
import argparse
import contextlib
import copy
import fcntl
import json
import os
import re
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import account_store
import existing_media
import existing_page
import neko_common
from neko_common import (
    DRIVE_NAME,
    Fact,
    SETTINGS_HELP,
    SETUP_LOCK,
    OPERATION_BUSY,
    OPERATION_LOCK,
    SHARED,
    answered_within,
    atomic_json,
    atomic_write,
    checked_settings,
    default_settings,
    ensure_directory,
    facts,
    extra_drives,
    files_root,
    findmnt,
    held_lock_reason,
    hold_operation,
    json_object,
    media_group,
    media_services,
    music_library,
    on_a_share,
    read_settings,
    verify_storage,
)

FACTS = SHARED['media_folders']
FORMAT = FACTS['format']
FOLDER = Path(FACTS['folder'])
KINDS = tuple(FACTS['kinds'])
CHANGES, HOW = (tuple(FACTS[key]) for key in ('changes', 'how'))
# A remove or target request names a folder by its slot (existing_media.slot_of);
# "library" is NekoServer's own library.
LIBRARY, IN_PLACE, NEW = 'library', existing_media.IN_PLACE, existing_media.NEW
LONGEST_REQUEST = 8192
WORDS = {kind: words for kind, _, words in existing_page.KINDS}  # films, shows, music
# The same kinds at the start of a line ("Films: ...").
HEADINGS = {'movies': 'Films', 'tv': 'Shows', 'music': 'Music'}
GROUP = {kind: group for kind, group, _ in existing_page.KINDS}  # the group whose apps play it


class Refusal(RuntimeError):
    """A change that is not made, with why in the person's words. Nothing was changed."""


class PageBusy(Refusal):
    """Another change of this page is at work (one_at_a_time): that run writes the answer."""


class SwitchWaits(Refusal):
    """The extra-room timer's switch held back by a job left unfinished, which can last for
    days: said on the page, and so in an alert, though nobody pressed for it."""


# ---- what is said --------------------------------------------------------------------------

BUSY = FACTS['busy']  # the control service says the same (media_folders.rs)
AWAY = FACTS['away']  # ... and this, when a share does not answer the folder picker
SETUP_RUNNING = (
    'Setup is running on the server right now and may change the same folders. Try again once it has finished.'
)
BACKUP_RUNNING = (
    'A NekoServer backup, update or monthly check is running right now (the Backups page shows which one). Your folders '
    'were not changed. Try again once it has finished.'
)
NOT_ON = 'This server does not play {words} (switched off in setup), so there is nothing to connect them to.'
NO_DOWNLOADS = (
    'This server does not find and download new {words} (switched off in setup), so there is no place for new '
    'downloads to choose. Connect the folder without it.'
)
ALREADY = existing_page.ALREADY  # setup says the same
NOT_CONNECTED = 'That folder is not connected for your {words}, or not any more. Nothing was changed.'
CHANGED = (
    'Your folders were changed since this page showed them, perhaps on another device: {path} is not the folder '
    'there any more. Nothing was changed. Press Refresh folders to see them as they are now, then try again.'
)
KEPT = 'NekoServer did not touch the files in {path}. Nothing there was deleted, moved or changed.'
# A folder inside a connected one, one that has a connected one in it, or one connected
# for another kind: the apps would list the same files twice (or as the wrong kind).
INSIDE = (
    '{path} is inside {other}, which is connected already for your {other_words}, so the apps would show what is '
    'in it twice. Nothing was changed. NekoServer uses {other} as it is. To use only parts of it, press Disconnect '
    'folder on {other} first, then add those folders one by one.'
)
HAS_INSIDE = (
    '{path} has {other} in it, which is connected already for your {other_words}, so the apps would show what is '
    'in that twice. Nothing was changed. Press Disconnect folder on {other} first, then add {path}.'
)
OTHER_KIND = (
    '{path} is connected already for your {other_words}, so NekoServer does not connect it for your {words} too. '
    'The apps would show the same files in both. Nothing was changed. Keep your {words} in a folder of their own, '
    'and add that one.'
)
NOT_SAVED = 'The settings could not be saved ({why}), so nothing was changed.'
HALF_SAVED = {
    'one': (
        'The settings could not be saved ({why}), and NekoServer could not put {paths} back as it was, so it has '
        'the new choice. Run setup again to make the folders match it.'
    ),
    'other': (
        'The settings could not be saved ({why}), and NekoServer could not put {paths} back as they were, so they '
        'have the new choice. Run setup again to make the folders match it.'
    ),
}
# "A folder on this Extra drive": <drive>/media/<kind>, made by NekoServer.
MADE_IN = 'media'
NOT_EXTRA = '{drive} is not an Extra drive of this server. Reload the page and try again.'
DRIVE_AWAY = (
    'Extra drive {drive} is not connected, so NekoServer made no folder on it. Plug it in (the Drives page shows '
    'it), then try again.'
)
NOT_MADE = 'NekoServer cannot make the folder {path}, because a file or a link is in its place. Nothing was changed.'
MADE = 'A folder for your {words} on Extra drive {drive} is ready: {path}.'
# One there already with files in it is the person's, connected as theirs.
THEIRS = (
    '{path} was already on the drive, with files in it, so NekoServer connects it as your folder. NekoServer '
    'never treats it as its own.'
)
ONLY_SSD = (
    'NekoServer saved the copy of the settings on the apps drive. {path} was not there, so setup run from that '
    'folder still has the old choice.'
)


# ---- the request ---------------------------------------------------------------------------


def plain_path(value):
    """An absolute path as written: no '..', '.', empty parts, trailing slash, control
    characters or backslashes. The folder itself is checked by existing_media."""
    return (
        isinstance(value, str)
        and 1 < len(value) <= 4096
        and value.startswith('/')
        and os.path.normpath(value) == value
        and not value.startswith('//')
        and not any(ord(c) < 32 or c in '\\\x7f' for c in value)
    )


def checked_request(raw):
    """The request as the control service wrote it, every field checked again here (it is
    root's own file, but this is the side that acts on it). Refusal otherwise."""
    if not isinstance(raw, dict):
        raise Refusal('The request was not readable. Reload the page and try again.')
    change = raw.get('change')
    if change not in CHANGES:
        raise Refusal('That is not a change this page makes. Reload the page and try again.')
    asked = {'change': change, 'id': raw.get('id') if isinstance(raw.get('id'), str) else ''}
    if not re.fullmatch(r'[0-9a-f]{8,64}', asked['id']):
        raise Refusal('The request was not readable. Reload the page and try again.')
    if change == 'look':
        return asked
    if raw.get('kind') not in KINDS:
        raise Refusal('Choose films, shows or music.')
    asked['kind'] = raw['kind']
    if change == 'add':
        return checked_add(raw, asked)
    if change in ('remove', 'target'):
        return checked_slot_change(raw, asked)
    if change == 'make':
        return checked_make(raw, asked)
    return asked


def checked_make(raw, asked):
    """checked_request for a folder made on an Extra drive: the drive (by its name), where
    new downloads go, and for music whether the music backup copies it."""
    if not isinstance(raw.get('drive'), str) or not DRIVE_NAME.fullmatch(raw['drive']):
        raise Refusal('Which Extra drive? Reload the page and try again.')
    if type(raw.get('downloads')) is not bool:
        raise Refusal('Should new downloads go there? Reload the page and try again.')
    asked.update(drive=raw['drive'], downloads=raw['downloads'])
    if 'backup' in raw and type(raw['backup']) is not bool:
        raise Refusal('Should the music backup copy it too? Reload the page and try again.')
    if 'backup' in raw and asked['kind'] == 'music':
        asked['backup'] = raw['backup']
    # "Add as extra room": the folder takes new downloads once the place they go
    # to now is full, not before.
    if 'when_full' in raw and type(raw['when_full']) is not bool:
        raise Refusal('How should the drive be used? Reload the page and try again.')
    if raw.get('when_full'):
        if asked['downloads']:
            raise Refusal('Choose one: new downloads go there now, or once the drive they go to is full.')
        asked['when_full'] = True
    return asked


def checked_slot_change(raw, asked):
    """checked_request for a folder taken away ('remove') or made the place for new
    downloads ('target'), with the folder the page showed under that slot."""
    if asked['change'] == 'remove':
        if not existing_media.is_slot(asked['kind'], raw.get('slot')):
            raise Refusal('Which folder? Reload the page and try again.')
        asked['slot'] = raw['slot']
    else:
        wanted = raw.get('target')
        if wanted != LIBRARY and not existing_media.is_slot(asked['kind'], wanted):
            raise Refusal('Where should new downloads go? Reload the page and try again.')
        asked['target'] = wanted
        if raw.get('full') is True:
            asked['full'] = True  # the job's own switch, when the place they went to is full (overflow)
    # The folder the page showed under that slot (a slot is given again to a folder added
    # after one was taken away): checked against the settings by shown_there.
    if 'path' in raw:
        if not plain_path(raw['path']):
            raise Refusal('Which folder? Reload the page and try again.')
        asked['path'] = raw['path']
    return asked


def checked_add(raw, asked):
    """checked_request for a folder added: its path, how it is used, where new downloads
    go, and for music used where it is, whether the music backup copies it."""
    if not plain_path(raw.get('path')):
        raise Refusal('Type the folder as a full path, starting with / (for example /mnt/nas/films).')
    if raw.get('how') not in HOW or type(raw.get('downloads')) is not bool:
        raise Refusal('Choose whether to use the folder where it is or copy it, and where new downloads go.')
    asked.update(path=raw['path'], how=raw['how'], downloads=raw['downloads'])
    if asked['how'] == 'copy' and asked['downloads']:
        raise Refusal('A folder that is copied is not connected, so new downloads cannot go there.')
    # Setup's "Back this up too?", for music used where it is (used only on a NAS).
    if 'backup' in raw and type(raw['backup']) is not bool:
        raise Refusal('Should the music backup copy it too? Reload the page and try again.')
    if 'backup' in raw and asked['kind'] == 'music' and asked['how'] == 'in_place':
        asked['backup'] = raw['backup']
    return asked


def read_request(path):
    """The request file: root's own (written by the control service, closed to everyone
    else), not a link, small. Its fields are checked by checked_request."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        raise Refusal('The request was not there any more. Reload the page and try again.') from None
    with os.fdopen(fd, 'rb') as stream:
        seen = os.fstat(stream.fileno())
        # Written by the control service, which runs as root as this does.
        if not stat.S_ISREG(seen.st_mode) or seen.st_uid != os.geteuid() or seen.st_mode & 0o022:
            raise Refusal('The request was not written by the control service, so it was not used.')
        data = stream.read(LONGEST_REQUEST + 1)
    try:
        raw = json.loads(data) if len(data) <= LONGEST_REQUEST else None
    except ValueError:
        raw = None
    return checked_request(raw)


# ---- what the page shows -------------------------------------------------------------------


def library_folder(config, kind):
    """The folder NekoServer's own library of this kind is in on this PC."""
    if kind == 'music':
        return music_library(config)
    return files_root(config, 'movies') / 'library' / kind


def kind_state(config, kind, rows):
    """One kind's part of the page: NekoServer's library, the person's folders (with
    available()'s words for one that is not ready), where new downloads go, and the
    folders waiting to be copied."""
    mine = [row for row in rows if row['holds'] == kind]
    target = next((row for row in mine if row['new_files']), None)
    # The music backup's answer for each folder (None: never asked, not on a NAS or an
    # Extra drive), and the Extra drive of a folder NekoServer made there.
    saved = {e['slot']: e for e in existing_media.extras(config) if e['holds'] == kind}
    backup = {slot: e.get('backup') for slot, e in saved.items()}
    downloads = existing_page.downloads(config, kind)
    # Where new downloads go: one of the person's folders, or the library (None: no downloads).
    new_go_to = None
    if downloads:
        new_go_to = target['slot'] if target else LIBRARY
    copies = [
        c['path']
        for c in config.get(existing_page.COPIES) or []
        if isinstance(c, dict) and c.get('holds') == kind and isinstance(c.get('path'), str)
    ]
    return {
        'kind': kind,
        'words': WORDS[kind],
        'library': str(library_folder(config, kind)),
        'downloads': downloads,
        'target': new_go_to,
        'folders': [
            {
                'slot': row['slot'],
                'use': row['use'],
                'path': row['path'],
                'new_files': row['new_files'],
                'ready': row['ready'],
                'reason': row['reason'],
                'backup': backup.get(row['slot']),
                'backup_said': existing_page.BACKED_UP.get(backup.get(row['slot'])),
                'made': (saved.get(row['slot']) or {}).get('made'),
                # Extra room: it takes new downloads once the place they go to now is full.
                'when_full': (saved.get(row['slot']) or {}).get(WHEN_FULL) is True,
            }
            for row in mine
        ],
        # The Extra drives a folder for this kind can be made on now (MADE_IN).
        'drives': drives_offered(config, kind),
        'copies': copies,
        # How many more folders may be connected, and what is said when there is no room.
        'room': max(0, existing_media.FOLDERS_PER_KIND - len(mine)),
        'full': existing_media.full_words(kind) if len(mine) >= existing_media.FOLDERS_PER_KIND else None,
        # Asked on the page as setup asks it, for music on a NAS used where it is.
        'backup_question': existing_page.backup_question() if kind == 'music' else None,
    }


def made_folder(config, drive, kind):
    """Where NekoServer makes the folder for `kind` on an Extra drive."""
    return neko_common.drive_folder(config, drive) / MADE_IN / kind


def drive_there(config, drive):
    """The Extra drive is one of NekoServer's own drives (not a NAS's shared folder) and
    is mounted now."""
    record = extra_drives(config).get(drive)
    network = record.get('network') if isinstance(record, dict) else None
    if record is None or (isinstance(network, dict) and network.get('export')):
        return False
    top = neko_common.drive_folder(config, drive)
    return findmnt('TARGET', top) == str(top)


def drives_offered(config, kind):
    """[{'drive', 'words', 'path'}]: the Extra drives connected now that have no folder of
    this kind made on them yet."""
    taken = {e.get('made') for e in existing_media.extras(config) if e['holds'] == kind}
    return [
        {'drive': drive, 'words': f'Extra drive {drive}', 'path': str(made_folder(config, drive, kind))}
        for drive in sorted(extra_drives(config))
        if drive not in taken and drive_there(config, drive)
    ]


def page_state(config, available=None):
    """Every kind this server plays, as the page shows them."""
    rows = (available or existing_media.available)(config)
    return [kind_state(config, kind, rows) for kind, _ in existing_page.kinds(config)]


# ---- the changes ---------------------------------------------------------------------------


def entries_of(config, kind):
    """{slot: the saved entry} of this kind's folders, in the settings' order."""
    return {entry['slot']: entry for entry in existing_media.extras(config) if entry['holds'] == kind}


def shown_there(asked, entry):
    """Refusal when the page showed another folder under the slot asked about: a page
    left open on a second device took away (or sent the downloads to) the folder added
    on the first one since, which had been given the slot of the one it showed."""
    if 'path' in asked and entry['path'] != asked['path']:
        raise Refusal(CHANGED.format(path=asked['path']))


def answered(config, kind):
    """The kind counts as answered on setup's page: setup does not ask about it again (a
    folder chosen here would otherwise be asked for once more)."""
    done, _ = existing_page.answered_kinds(config)
    done.add(kind)
    config[existing_page.ANSWERED] = [name for name, _, _ in existing_page.KINDS if name in done]


WHEN_FULL = 'when_full'
FULL_BELOW = int(FACTS.get('full_below_gb', 10)) * 1024**3
EXTRA_ROOM = (
    ' It takes new {words} by itself once the drive they go to now is full. Until then, they keep going to {now}.'
)
NOW_FULL = 'The drive your new {words} were saved on is full (less than {gb} GB free), so they go to the next one now. '
DOWNLOADS_ON_FULL = (
    'qBittorrent still downloads into {downloads}, on the drive that is full, before each file is copied over. '
    'Free up space there too: downloads stop when it is full.'
)


def kept_flags(entry, old):
    """A remade entry keeps what was chosen for it before (the music backup's answer, the
    Extra drive NekoServer made it on)."""
    for key in ('backup', 'made'):
        if old and key in old:
            entry[key] = old[key]
    return entry


LOOK_SECONDS = 15


def answering(path):
    """Refusal when `path` is on a share that does not answer within LOOK_SECONDS. setup's
    checks look at the folder in this process, and on a share that stopped answering
    such a look waits for as long as it is away. This run has no time limit (a copy takes
    hours) and holds the lock the backups wait for: one look that never ends would stop
    the nightly backups and every later change until the PC restarts, with the page
    saying "Working on it" for good."""
    if on_a_share(path) and answered_within(['test', '-d', path + '/.'], LOOK_SECONDS) is None:
        raise Refusal(AWAY)


def overlapping(config, kind, real):
    """Refusal when `real` is, holds, or lies in a folder connected already (of any kind):
    each would be bound into the library on its own, and Jellyfin, Navidrome and the
    others would list every file under both (a drive added, then the films folder on it,
    would show every film twice)."""
    for entry in existing_media.extras(config):
        other, named = entry['path'], {'path': real, 'other': entry['path'], 'words': WORDS[kind]}
        named['other_words'] = WORDS[entry['holds']]
        if other == real:
            raise Refusal(OTHER_KIND.format(**named))
        if existing_media.within(real, other):
            raise Refusal(INSIDE.format(**named))
        if existing_media.within(other, real):
            raise Refusal(HAS_INSIDE.format(**named))


# Radarr, Sonarr and Lidarr keep each film, show or artist they have in the root folder it
# was added to: a new root folder counts only for what is added from then on.
APP_KEEPS = {
    'movies': ('Radarr', 'films', 'a better copy of one of them'),
    'tv': ('Sonarr', 'shows', 'a new episode of a show you follow'),
    'music': ('Lidarr', 'artists', 'a new album of an artist you follow'),
}
KEPT_BY_APP = (
    '{app} keeps saving the {things} it already has in their folders in {old}. For example, {example} still goes '
    'there{closed}. '
    'To move them to {new} too, open {app}, press Select, tick them, press Edit, choose {new} as the Root Folder '
    'and answer yes to moving the files.'
)
CLOSED = ', but that folder is read-only now, so {app} cannot save it there until they are moved'


def kept_by_the_app(config, kind, old, out):
    """Said when new downloads of `kind` go elsewhere than `old` (where the apps saw the
    place before). "New shows are saved in ... now" is not the whole story: Sonarr (and
    Radarr, Lidarr) keep saving into a show's old folder for the shows they have already,
    which may be a full drive or a folder made read-only. This says so."""
    new = existing_media.new_files_folder(config, kind)
    if new == old or ARR[kind] not in media_services(config):
        return
    app, things, example = APP_KEEPS[kind]
    stays_open = old == existing_media.new_files_folder({}, kind) or any(
        existing_media.open_to_the_apps(e) and existing_media.container_path(e['holds'], e['slot']) == old
        for e in existing_media.extras(config)
    )
    closed = '' if stays_open else CLOSED.format(app=app)
    said = KEPT_BY_APP.format(app=app, things=things, old=old, example=example, closed=closed, new=new)
    out['notes'].append(said)


AWAY_FOLDER = (
    '{path} is on {drive}, which is not connected now (or another disk is in its place). Plug it in and try again.'
)


def folder_drive_there(config, path):
    """Refusal when the folder is on one of NekoServer's drives that is away, so an empty
    mount folder in its place is never taken for the drive."""
    from neko_common import PLACE_NAMES, drive_away, place_holding

    place = place_holding(config, path)
    if place and drive_away(config, place):
        raise Refusal(AWAY_FOLDER.format(path=path, drive=PLACE_NAMES.get(place) or f'Extra drive {place}'))


def folder_that_can_be_added(config, kind, asked):
    """existing_media.check's answer for a folder to use where it is; Refusal for one that
    is connected already, inside or around one that is, one too many, or one the check
    turns down."""
    real = os.path.realpath(asked['path'])
    folder_drive_there(config, asked['path'])
    if any(entry['path'] in (asked['path'], real) for entry in entries_of(config, kind).values()):
        raise Refusal(filled(ALREADY[kind], path=technical(real)))
    overlapping(config, kind, real)
    if existing_media.is_full(config, kind):
        raise Refusal(existing_media.full_words(kind))
    try:
        return existing_media.check(config, kind, asked['path'], asked['downloads'])
    except existing_media.Refused as refused:
        raise Refusal(str(refused)) from None


# The page's sentences about one kind of media, whole for each kind (music "is", films "are").
CONNECTED = {
    'movies': 'Your films in {path} are connected, used where they are.',
    'tv': 'Your shows in {path} are connected, used where they are.',
    'music': 'Your music in {path} is connected, used where it is.',
}
SAVED_THERE = {
    'movies': 'New films are saved there from now on.',
    'tv': 'New shows are saved there from now on.',
    'music': 'New music is saved there from now on.',
}
COPIED_IN = {
    'movies': 'Your films in {path} are copied into the library. Your folder is not changed.',
    'tv': 'Your shows in {path} are copied into the library. Your folder is not changed.',
    'music': 'Your music in {path} is copied into the library. Your folder is not changed.',
}
SAVED_IN_LIBRARY = {
    'movies': 'New films are saved in the NekoServer library ({folder}) now.',
    'tv': 'New shows are saved in the NekoServer library ({folder}) now.',
    'music': 'New music is saved in the NekoServer library ({folder}) now.',
}
SAVED_IN = {
    'movies': 'New films are saved in {path} now.',
    'tv': 'New shows are saved in {path} now.',
    'music': 'New music is saved in {path} now.',
}


def made_and_backed_up(entry, found, asked, made, out):
    """The entry of a folder made on an Extra drive names it (`made`), and music asked
    about the backup has the answer: as setup does, only music on a NAS (or in a folder
    made on an Extra drive) is asked; yes unless the answer was no."""
    if made:
        entry['made'] = made
    if entry['holds'] == 'music' and (made or existing_page.on_network_share(found)):
        entry['backup'] = asked.get('backup', True)
        out['notes'].append(existing_page.MUSIC_BACKED_UP[entry['backup']])


def add(config, asked, out, made=None):
    """Connect a folder (or have it copied). Returns the kinds whose apps are to be told.
    `made`: the Extra drive NekoServer made the folder on (make), saved with it."""
    kind, words = asked['kind'], WORDS[asked['kind']]
    if not media_group(config, GROUP[kind]):
        raise Refusal(NOT_ON.format(words=words))
    if asked['downloads'] and not existing_page.downloads(config, kind):
        raise Refusal(NO_DOWNLOADS.format(words=words))
    answering(asked['path'])
    if asked['how'] == 'copy':
        return copy_in(config, kind, asked['path'], out)
    found = folder_that_can_be_added(config, kind, asked)
    answer = found['new_files'] or {}
    if asked['downloads'] and not answer.get('ok'):
        # As setup does: the folder is still used (read-only), and why new downloads
        # can't go there is said; they go where they went before.
        out['notes'].append(
            answer.get('reason') or 'New downloads cannot be saved in that folder, so they go where they went before.'
        )
    elif asked['downloads']:
        out['notes'].append(answer['note'])
    entry = existing_media.entry_for(kind, found, new_files=bool(answer.get('ok')))
    made_and_backed_up(entry, found, asked, made, out)
    staying = existing_media.download_only(config, kind) if entry['new_files'] else None
    before = existing_media.new_files_folder(config, kind)
    config['placement'] = existing_media.with_choice(config, entry)['placement']
    answered(config, kind)
    if staying:
        out['notes'].append(existing_media.stays_words(staying))
    kept_by_the_app(config, kind, before, out)
    out['message'] = filled(CONNECTED[kind], path=technical(entry['path']))
    if entry['new_files']:
        out['message'] += ' ' + SAVED_THERE[kind]
    return [kind]


def copy_in(config, kind, path, out):
    """ "Copy its files into the library": checked and sized first (copy_preview), then
    put on setup's list of folders to copy, which the copy step works through."""
    try:
        shown = existing_media.copy_preview(config, kind, path)
    except existing_media.Refused as refused:
        raise Refusal(str(refused)) from None
    except existing_media.source_import.IncompleteSource as exc:
        raise Refusal(f'NekoServer cannot read a part of {path}, so nothing was copied. {exc}') from None
    if not shown['fits']:
        raise Refusal(
            existing_media.NO_ROOM.format(
                source=shown['source'],
                need=existing_media.size_words(shown['bytes']),
                destination=shown['destination'],
                free=existing_media.size_words(shown['free']),
            )
        )
    wanted = {'holds': kind, 'path': shown['source']}
    listed = [c for c in config.get(existing_page.COPIES) or [] if c != wanted]
    config[existing_page.COPIES] = [*listed, wanted]
    answered(config, kind)
    out['copy'] = existing_page.copy_said(shown)
    out['message'] = filled(COPIED_IN[kind], path=technical(shown['source']))
    return [kind]


DISCONNECTED = {
    'movies': '{path} is disconnected from your films.',
    'tv': '{path} is disconnected from your shows.',
    'music': '{path} is disconnected from your music.',
}


def remove(config, asked, out):
    """Take a folder away: out of the settings, so setup's own code disconnects it. Its
    files are never touched."""
    kind, words = asked['kind'], WORDS[asked['kind']]
    entry = entries_of(config, kind).get(asked['slot'])
    if not entry:
        raise Refusal(NOT_CONNECTED.format(words=words))
    shown_there(asked, entry)
    config.update(existing_media.without_choice(config, kind, asked['slot']))
    gone = filled(DISCONNECTED[kind], path=technical(entry['path']))
    out['message'] = filled('{gone} {kept}', gone=gone, kept=KEPT.format(path=entry['path']))
    if entry['new_files']:
        out['notes'].append(filled(SAVED_IN_LIBRARY[kind], folder=technical(str(library_folder(config, kind)))))
    return [kind]


def say_now_full(config, kind, full, out):
    """The answer to a change made because the folder new files went to (`full`) ran full:
    its message says so first, and a note says when the downloads are on that drive too."""
    out['message'] = NOW_FULL.format(words=WORDS[kind], gb=FULL_BELOW // 1024**3) + out['message']
    downloads = existing_media.downloads_folder(config, kind)
    with contextlib.suppress(OSError):
        if os.stat(downloads).st_dev == os.stat(full).st_dev:
            out['notes'].append(DOWNLOADS_ON_FULL.format(downloads=downloads))


def target(config, asked, out):
    """Where new downloads of a kind go: NekoServer's library, or one of the folders used
    where they are (checked for writing as the apps' account first)."""
    kind, words = asked['kind'], WORDS[asked['kind']]
    if not existing_page.downloads(config, kind):
        raise Refusal(NO_DOWNLOADS.format(words=words))
    entries = entries_of(config, kind)
    now = next((name for name, entry in entries.items() if entry['new_files']), LIBRARY)
    wanted = asked['target']
    if wanted == now:
        out['message'] = f'New {words} already go there. Nothing was changed.'
        return []
    if wanted != LIBRARY and wanted not in entries:
        raise Refusal(NOT_CONNECTED.format(words=words))
    if wanted != LIBRARY:
        shown_there(asked, entries[wanted])
        folder_drive_there(config, entries[wanted]['path'])
    staying = existing_media.download_only(config, kind)
    before = existing_media.new_files_folder(config, kind)
    full = new_files_place(config, kind)
    if wanted == LIBRARY:
        config.update(existing_media.without_new_files(config, kind))
        out['message'] = filled(SAVED_IN_LIBRARY[kind], folder=technical(str(library_folder(config, kind))))
    else:
        old = entries[wanted]
        answering(old['path'])
        try:
            found = existing_media.check(config, kind, old['path'], True)
        except existing_media.Refused as refused:
            raise Refusal(str(refused)) from None
        if not found['new_files']['ok']:
            raise Refusal(found['new_files']['reason'])
        out['notes'].append(found['new_files']['note'])
        entry = kept_flags(existing_media.entry_for(kind, found, new_files=True), old)
        config['placement'] = existing_media.with_choice(config, entry)['placement']
        mark(config, kind, entry['path'], False)  # it has the new downloads now: no longer waiting for them
        out['message'] = filled(SAVED_IN[kind], path=technical(entry['path']))
        if asked.get('full'):
            say_now_full(config, kind, full, out)
    if staying:
        out['notes'].append(existing_media.stays_words(staying))
    kept_by_the_app(config, kind, before, out)
    return [kind]


def make_refusal(config, asked):
    """The folder "A folder on this Extra drive" makes, or the plain reason it is not made."""
    kind, words, drive = asked['kind'], WORDS[asked['kind']], asked['drive']
    if not media_group(config, GROUP[kind]):
        raise Refusal(NOT_ON.format(words=words))
    if (asked['downloads'] or asked.get('when_full')) and not existing_page.downloads(config, kind):
        raise Refusal(NO_DOWNLOADS.format(words=words))
    if drive not in extra_drives(config):
        raise Refusal(NOT_EXTRA.format(drive=drive))
    if not drive_there(config, drive):
        raise Refusal(DRIVE_AWAY.format(drive=drive))
    path = made_folder(config, drive, kind)
    if any(entry['path'] == str(path) for entry in entries_of(config, kind).values()):
        raise Refusal(filled(ALREADY[kind], path=technical(path)))
    if existing_media.is_full(config, kind):
        raise Refusal(existing_media.full_words(kind))
    for folder in (path.parent, path):
        if os.path.islink(folder) or (os.path.lexists(folder) and not os.path.isdir(folder)):
            raise Refusal(NOT_MADE.format(path=folder))
    return path


def make(config, asked, out):
    """ "A folder on this Extra drive": <drive>/media/<kind> made for the apps (the folder
    above it root's, 0755; the kind's the apps' account's, 2775, as the library's), then
    connected as a folder used where it is, saved as NekoServer's folder on that drive.
    One made before (then taken away) is used as it is."""
    kind, words, drive = asked['kind'], WORDS[asked['kind']], asked['drive']
    path = make_refusal(config, asked)
    theirs = path.is_dir() and any(path.iterdir())
    if not theirs:
        uid, gid = existing_media.app_user(config)
        ensure_directory(path.parent, 0o755)
        ensure_directory(path, 0o2775, uid, gid)
    kinds = add(config, {**asked, 'path': str(path), 'how': 'in_place'}, out, made=None if theirs else drive)
    if theirs:
        out['notes'].insert(0, THEIRS.format(path=path))
    else:
        out['message'] = MADE.format(words=words, drive=drive, path=path)
        if any(e['new_files'] and e['path'] == str(path) for e in entries_of(config, kind).values()):
            out['message'] += ' ' + SAVED_THERE[kind]
    # "Add as extra room" holds for a folder that had files in it too. Dropping the choice
    # there would leave the drive never switched to once the other one is full, silently.
    if asked.get('when_full'):
        mark(config, kind, str(path), True)
        out['message'] += EXTRA_ROOM.format(words=words, now=new_files_place(config, kind))
    return kinds


def mark(config, kind, path, waiting):
    """A connected folder marked as extra room (it takes new downloads once the place they
    go to is full), or the mark taken off. Nothing else of its entry changes."""
    table = config.get('placement') if isinstance(config.get('placement'), dict) else {}
    for row in table.values():
        for entry in row.get('extra', []) if isinstance(row, dict) else []:
            if isinstance(entry, dict) and entry.get('holds') == kind and entry.get('path') == path:
                if waiting:
                    entry[WHEN_FULL] = True
                else:
                    entry.pop(WHEN_FULL, None)


def new_files_place(config, kind):
    """The folder on this PC new downloads of a kind are saved in now: one of the person's
    folders, or NekoServer's library."""
    now = next((e for e in entries_of(config, kind).values() if e['new_files']), None)
    return now['path'] if now else str(library_folder(config, kind))


def free_bytes(path):
    """The room left on the drive a folder is on; None when it can not be read (away)."""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def overflow_due(config, free=free_bytes):
    """[(kind, slot)]: for each kind, the extra-room folder that takes over now, because
    the drive new downloads go to has less than FULL_BELOW free. The first one, in the
    order they were connected, whose own drive is there and has that much room: a full or
    absent one is passed over (and nothing changes when none has room)."""
    due = []
    for kind, _ in existing_page.kinds(config):
        if not existing_page.downloads(config, kind):
            continue
        left = free(new_files_place(config, kind))
        if left is None or left >= FULL_BELOW:
            continue
        slot = extra_room_with_space(config, kind, free)
        if slot is not None:
            due.append((kind, slot))
    return due


def extra_room_with_space(config, kind, free):
    """The first extra-room folder of `kind` (in the order they were connected) whose
    drive is there and has FULL_BELOW free, or None."""
    for slot, entry in entries_of(config, kind).items():
        if not entry.get(WHEN_FULL) or entry['new_files']:
            continue
        room = free(entry['path'])
        if room is not None and room >= FULL_BELOW:
            return slot
    return None


def overflow(settings_path, also=None, folder=FOLDER, due=overflow_due, run_change=None):
    """The timer's run: each kind whose drive is full is switched to its extra room, as
    "Send new downloads here" on the page does it (the same change, told to the apps the
    same way, its end shown on the page). Nothing is done, and nothing written, while no
    drive is full. Never fails the timer's unit: what went wrong is printed for its log."""
    try:
        waiting = due(read_settings(settings_path))
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        print(
            f'Media folders: NekoServer could not check the extra room for new downloads. It tries again in ten minutes. {exc}'
        )
        return
    answers = []
    for kind, slot in waiting:
        request = Path(folder) / FACTS.get('overflow_request', 'overflow-request.json')
        asked = {'change': 'target', 'id': os.urandom(8).hex(), 'kind': kind, 'target': slot, 'full': True}
        Path(folder).mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_json(request, asked)
        (run_change or run)(settings_path, str(request), also, quiet=True)
        answer = json_object(Path(folder) / FACTS['result'])
        if answer.get('id') == asked['id']:  # a quiet refusal writes none
            answers.append((kind, answer))
    if len(answers) > 1:
        write_result(folder, one_answer(answers))


# How bad a change's end is, worst first: the timer's one answer for several kinds takes the worst.
STATES = ('failed', 'refused', 'partial', 'done')


def one_answer(answers):
    """One answer for a timer run that switched several kinds ([(kind, its answer)]): each
    run wrote the one answer the page reads over the one before, so a kind that ended badly
    would never be said. The worst state, and each kind's own words."""
    worst = min((a for _, a in answers), key=lambda a: STATES.index(a['state']) if a.get('state') in STATES else 0)
    return {
        **answers[-1][1],  # the page's view of the folders, as the last run left it
        'id': worst.get('id'),
        'asked': worst.get('asked'),
        'state': worst.get('state'),
        'message': ' '.join(
            filled('{kind}: {message}', kind=HEADINGS.get(kind, kind), message=a.get('message', ''))
            for kind, a in answers
        ),
        'notes': [note for _, a in answers for note in a.get('notes') or []],
        'failed': sorted({step for _, a in answers for step in a.get('failed') or []}),
        'log': [line for _, a in answers for line in a.get('log') or []][-40:],
    }


DO = {'add': add, 'remove': remove, 'target': target, 'make': make}


# ---- telling the apps ----------------------------------------------------------------------
# The same steps setup takes after these choices: the folders bound (existing_page.mount),
# the apps that see them restarted (media.restart_for_own_folders), the copy made
# (existing_page.copy), Jellyfin's and Navidrome's libraries (existing_page), the root
# folders of Sonarr, Radarr and Lidarr (media-connect.py --root-folders) and Seerr's
# folder for requests (seerr_providers).

FILMS_AND_SHOWS = ('movies', 'tv')
ARR = {'movies': 'radarr', 'tv': 'sonarr', 'music': 'lidarr'}


class Context:
    """What setup's steps are given: the settings, a log, and for the copy a way to save
    and a way to say how far it is (copy_progress; existing_page.copy uses it)."""

    def __init__(self, config, log, persist, progress=None):
        self.config, self.log, self.apply = config, log, True
        self.persist_config = persist
        if progress:
            self.copy_progress = progress


COPYING = (
    'Copying {source} into the library. Backups, updates and the monthly check wait for the copy. If it takes longer than '
    'three hours, they run at their next time instead. This page shows how far it has got.'
)


class CopyProgress:
    """How far a copy into the library is, for the page: written to progress.json beside
    the result (root's folder) at most once every `every` seconds and when it ends, so a
    reload or a second browser sees the same. The control service hands it over while
    the change is at work (media_folders.rs)."""

    def __init__(self, folder, asked_id, working, every=1.0, clock=time.monotonic):
        self.path = Path(folder) / FACTS['progress']
        self.asked_id, self.working, self.every, self.clock = asked_id, working, every, clock
        self.last = None

    def __call__(self, kind, source):
        """The progress callback for one folder's copy (source_import.copy_entries)."""
        self.working(COPYING.format(source=source))

        def told(files_done, bytes_done, files_total, bytes_total):
            now = self.clock()
            if self.last is not None and now - self.last < self.every and files_done < files_total:
                return
            self.last = now
            said = {'files_done': files_done, 'files_total': files_total, 'bytes_done': bytes_done}
            said['bytes_total'] = bytes_total
            atomic_json(self.path, {'format': FORMAT, 'id': self.asked_id, 'kind': kind, 'source': source, **said})

        return told

    def done(self):
        with contextlib.suppress(OSError):
            self.path.unlink()


def manifests(config):
    """{app: (its Compose file, the file's text)} of the media apps set up here, as
    modules/media.py hands them to restart_for_own_folders."""
    found = {}
    for name in media_services(config):
        dest = Path(config['data_mount']) / 'compose' / name / 'compose.yaml'
        with contextlib.suppress(OSError):
            if dest.is_file() and not dest.is_symlink():
                found[name] = (dest, dest.read_text(encoding='utf-8'))
    return found


ROOT_FOLDERS = 'root folders'  # the step that gives Sonarr, Radarr and Lidarr their folders
# A step after the settings were saved that did not finish (nothing is undone):
# (what was not done, what to do), said with why on the page.
STEP_FAILED = {
    'mount': (
        'Your folders were not connected to the library',
        'Run setup again, or restart the server: both connect them.',
    ),
    'restart': (
        'The apps that show these folders were not restarted, so they may still show them as before',
        'Restart the server, or run setup again.',
    ),
    'copy': (
        'The copy into the library did not finish',
        'Check that the folder and the library drive are both connected. Then copy the folder again here, or run  sudo bash '
        'install.sh  in a terminal on the server. Either goes on with the copy.',
    ),
    'jobs': ("The backups' own list of your folders was not brought up to date", 'Run setup again.'),
    'jellyfin': (
        "Jellyfin's library was not updated",
        'Check that Jellyfin runs on the Apps page, then run setup again.',
    ),
    'navidrome': (
        "Navidrome's library was not updated",
        'Check that Navidrome runs on the Apps page, then run setup again.',
    ),
    ROOT_FOLDERS: (
        'The folder for new downloads in Sonarr, Radarr or Lidarr was not updated',
        'Check that they run on the Apps page, then run setup again.',
    ),
    'seerr': (
        "Seerr's folder for requests was not updated",
        'Check that Seerr runs on the Apps page, then run setup again.',
    ),
}
PARTLY = 'Your settings have the change, but not every step after it finished. What to do next says what is left.'


def failed(out, step, reason):
    """A step that did not finish, said with why and what to do (STEP_FAILED)."""
    done, todo = STEP_FAILED[step]
    why = str(reason or '').strip().rstrip('.') or 'It did not answer'
    out['next'].append(f'{done}. {todo} The error: {why}')
    out['failed'].append(step)


def app_rows(rows, out, label, step):
    """Rows of setup's library and provider steps, said on the page: a step left for the
    person goes to the next steps, a failure is said with the step it is."""
    for row in rows:
        status, reason = row.get('status'), row.get('reason')
        if status == 'needs_setup' and reason:
            out['next'].append(f'{label}: {reason}')
        elif status == 'fail':
            failed(out, step, reason)


# How long an app restarted for a folder is waited for before it is told about the folder.
ANSWER_WAIT = 180


def answering_again(out, apps, wait=None):
    """The apps of `apps` that this change restarted (restart_apps), waited for until they
    answer: the step that calls this talks to them next, and asking Jellyfin for its
    libraries while it is still starting would end the change as "Partly done" though
    nothing is wrong. One that still does not answer is left to the step itself, which
    says so."""
    restarted = [app for app in apps if app in (out.get('restarted') or [])]
    if not restarted:
        return
    if wait is None:
        import onboard

        restarted = [app for app in restarted if app in onboard.PORTS]
        wait = lambda waited_for, seconds: onboard.wait_ready(waited_for, seconds, probe=really_answers)
    wait(restarted, ANSWER_WAIT)


# A page that answers only once the app itself has started. Jellyfin's own first page
# answers at once while Jellyfin is still starting behind it (and its API says 503), so
# it is asked for what its API gives.
STARTED = {'jellyfin': '/System/Info/Public'}


def really_answers(app, opener=None):
    """The app answers as one that has started: its page of STARTED with 200, any other
    app's first page with anything but a server error (a sign-in redirect is an answer)."""
    import urllib.error

    import onboard

    page = f'http://127.0.0.1:{onboard.PORTS[app]}{STARTED.get(app, "/")}'
    try:
        with (opener or onboard.OPENER).open(page, timeout=3) as response:
            return response.status == 200 if app in STARTED else response.status < 500
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        return app not in STARTED and code < 500
    except (OSError, ValueError):
        return False


def jellyfin(config, out):
    import media_libraries

    answering_again(out, ['jellyfin'])

    root = Path(config['data_mount'])
    if not account_store.get(config, 'jellyfin', verified=True):
        out['next'].append('Jellyfin: its administrator login is not saved yet; run setup again to finish Jellyfin.')
        return

    def no_question(_):
        raise EOFError  # the saved login is used; nothing is asked here

    rows = media_libraries.configure(
        root,
        files_root(config, 'movies'),
        True,
        ('jellyfin',),
        username=no_question,
        password=no_question,
        more=existing_page.libraries(config, True),
        plugins=False,
    )
    shown = [r for r in rows if r['check'].startswith('jellyfin:existing') or r['status'] != 'pass']
    app_rows(shown, out, 'Jellyfin', 'jellyfin')


def navidrome(config, out):
    answering_again(out, ['navidrome'])
    app_rows(existing_page.music_libraries(config, True), out, 'Navidrome', 'navidrome')


def root_folders(config, settings, out, run=subprocess.run):
    """Sonarr's, Radarr's and Lidarr's folders, as setup's connecting step makes them."""
    answering_again(out, list(ARR.values()))
    script = Path(__file__).with_name('media-connect.py')
    with tempfile.TemporaryDirectory(prefix='nekoserver-root-folders-') as folder:
        problems = Path(folder) / 'problems.json'
        argv = [sys.executable, '-Es', str(script), '--config', str(settings), '--root-folders', '--apply']
        try:
            done = run([*argv, '--problems', str(problems)], capture_output=True, text=True, timeout=600, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            failed(out, ROOT_FOLDERS, exc)
            return
        said = problems_said(problems)
    if done.returncode:
        failed(out, ROOT_FOLDERS, listed(said[-3:], 'plain') or 'see the service log')


def problems_said(path):
    """The lines media-connect.py wrote to --problems (a JSON list of lines), or []."""
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [line for line in value if isinstance(line, str)] if isinstance(value, list) else []


def seerr(config, out):
    import seerr_providers
    from modules import onboarding

    if 'seerr' in onboarding.logins_not_verified(types.SimpleNamespace(config=config)):
        # Seerr finished by hand now would get a login setup can never sign in to.
        out['next'].append("Seerr: its login is not made yet; run setup again to finish Seerr.")
        return
    answering_again(out, ['seerr', 'sonarr', 'radarr'])

    apps = media_services(config)
    rows = seerr_providers.configure(
        Path(config['data_mount']), True, apps, folders=seerr_providers.request_folders(config)
    )
    app_rows(rows, out, 'Seerr', 'seerr')


def jobs(config, out):
    """The scheduled jobs that keep their own copy of the drives and the person's folders
    (native_runtime.storage_config): each one installed brought up to date, as a setup
    run leaves them. Without it a change here would count only from the next setup run:
    the music backup would not copy a music folder it was told to back up, and the apps
    would not be stopped while a new folder's share is away."""
    import native_runtime
    from modules import app_backup, dashboard, host_backup, media_monitor, server_os
    from neko_common import refresh_settings

    log = out['log'].append
    wanted = {
        native_runtime.BACKUP_GUARD: ('Backups', lambda: native_runtime.storage_config(config)),
        server_os.DRIVE_SETTINGS: ('Drive return', lambda: native_runtime.storage_config(config)),
        server_os.HDD_GUARD: ('Media drive power', lambda: server_os.hdd_guard(config)),
    }
    for target, (label, settings) in wanted.items():
        refresh_settings(target, settings(), log, label)
    app_backup.refresh(config, log)
    host_backup.refresh(config, log)
    # The hourly check of the apps compares their download folders with its own copy:
    # left old, it would report a folder changed here as wrong until setup ran.
    media_monitor.refresh(config, log)
    # The dashboard's own copy: a folder made on an Extra drive makes that drive one it
    # watches.
    # Each on its own: one that can not be done never keeps the next from being done; the
    # first trouble is still said (the step shows as not finished).
    trouble = []
    for refresh in (
        lambda: dashboard.refresh(config, log),
        lambda: server_os.refresh_drive_unit(config, log),
        lambda: music_schedule(config, log),
    ):
        try:
            refresh()
        except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            trouble.append(exc)
    if trouble:
        raise trouble[0]


MUSIC_TIMER = 'nekoserver-music-backup.timer'


def timer_on(unit, run=subprocess.run):
    """Whether systemd starts this timer (enabled), as it says itself."""
    done = run(['systemctl', 'is-enabled', unit], capture_output=True, text=True, timeout=30, check=False)
    return done.returncode == 0 and done.stdout.strip() == 'enabled'


def music_schedule(config, log, on=timer_on, setup_step=None):
    """The nightly music copy switched on, or off, when the settings say otherwise than
    systemd has it: setup's own step for it (modules/music_backup.py), as a setup run
    takes it. A music folder answered "Yes, back it up" on a server whose music backup
    was off needs the timer now: the page already says it is "copied each night with the
    music backup". Nothing is done when it is as the settings say already."""
    from neko_common import music_backed_up

    if music_backed_up(config) == on(MUSIC_TIMER):
        return
    if setup_step is None:
        from modules import music_backup

        setup_step = music_backup.run
    setup_step(types.SimpleNamespace(config=config, apply=True, log=log))
    log('Music backup: ' + ('switched on, each night' if music_backed_up(config) else 'switched off'))


def tell_apps(ctx, kinds, settings, out, steps=None, copies=True):
    """After the settings changed: the folders bound as they say, the apps restarted
    when a folder was connected, taken away or switched between read-only and not, the
    copy made, and each app given its library and folders. A step that does not finish is said
    with why and what to do (failed), and never stops the next one; nothing is undone.
    `copies`: False for the extra-room timer's switch, which nobody watches: a copy waiting
    from before stays waiting for a setup run in a terminal."""
    config, apps = ctx.config, set(media_services(ctx.config))
    steps = steps or STEPS
    bind_folders(ctx, steps, out)
    if getattr(ctx, 'existing_mounts_changed', False):
        restart_apps(ctx, steps, out)
    if copies and config.get(existing_page.COPIES):
        copy_waiting(ctx, steps, out)
    tell_each_app(config, kinds, settings, out, steps, apps)


def bind_folders(ctx, steps, out):
    """tell_apps' first step: the folders bound as the settings say, with why one is not."""
    logged = len(out['log'])
    try:
        rows = steps['mount'](ctx)
    except Exception as exc:  # the next steps still run: each says what it could do
        failed(out, 'mount', exc)
        rows = []
    for row in rows:
        if not row.get('mounted') and row.get('reason'):
            out['notes'].append(str(row['reason']))
    # A folder an app holds open stays connected until a restart (existing_media says so
    # in its log): that is the person's next step, never only a line in the log.
    for line in facts(out['log'][logged:], Fact.STILL_CONNECTED):
        if line not in out['next']:
            out['next'].append(line)
    out['connected'] = [row['path'] for row in rows if row.get('mounted')]


def restart_apps(ctx, steps, out):
    """The media apps restarted, as a folder they see changed; one not restarted is said."""
    logged = len(out['log'])
    try:
        out['restarted'] = steps['restart'](manifests(ctx.config), {}, ctx.log)
    except Exception as exc:
        failed(out, 'restart', exc)
    # An app not restarted still sees the folders as before (one switched to
    # read-only stays writable for it): a step not done, never only a log line.
    for line in facts(out['log'][logged:], Fact.NOT_RESTARTED):
        failed(out, 'restart', line.split(';')[0])


def copy_waiting(ctx, steps, out):
    """The folders waiting to be copied into the library, copied; one that was not is
    said, and one copied with files left out is a next step."""
    logged = len(out['log'])
    try:
        left = steps['copy'](ctx)
    except Exception as exc:
        left = [exc]
    said = out['log'][logged:]
    out['next'] += facts(said, Fact.FILES_LEFT_OUT)
    if left:
        not_copied = facts(said, Fact.NOT_COPIED)
        failed(out, 'copy', not_copied[-1] if not_copied else left[-1])


def tell_each_app(config, kinds, settings, out, steps, apps):
    """Each app that uses these kinds given its library and folders (and the backups'
    own list); one app's trouble is said and never stops the next."""
    wanted = [
        ('jobs', True, lambda: steps['jobs'](config, out)),
        ('jellyfin', set(kinds) & set(FILMS_AND_SHOWS) and 'jellyfin' in apps, lambda: steps['jellyfin'](config, out)),
        ('navidrome', 'music' in kinds and 'navidrome' in apps, lambda: steps['navidrome'](config, out)),
        (
            ROOT_FOLDERS,
            any(ARR[k] in apps for k in kinds),
            lambda: steps['root_folders'](config, settings, out),
        ),
        (
            'seerr',
            set(kinds) & set(FILMS_AND_SHOWS) and 'seerr' in apps and apps & {'sonarr', 'radarr'},
            lambda: steps['seerr'](config, out),
        ),
    ]
    for name, needed, step in wanted:
        if not needed:
            continue
        try:
            step()
        except Exception as exc:  # one app's trouble never hides what the others said
            failed(out, name, exc)


def restart(found, failed, log):
    from modules import media

    return media.restart_for_own_folders(found, failed, log)


STEPS = {
    'mount': existing_page.mount,
    'restart': restart,
    'copy': existing_page.copy,
    'jellyfin': jellyfin,
    'navidrome': navidrome,
    'root_folders': root_folders,
    'seerr': seerr,
    'jobs': jobs,
}


# ---- one run -------------------------------------------------------------------------------


def write_result(folder, answer):
    atomic_json(Path(folder) / FACTS['result'], {'format': FORMAT, 'at': time.time(), **answer})


def last_change(folder):
    """How the last change ended, from the answer a look is about to replace, so the page
    still says it (a copy that failed overnight); one left "working" was cut off. None
    when there was no change."""
    try:
        earlier = json.loads((Path(folder) / FACTS['result']).read_text())
    except (OSError, ValueError):
        return None
    if earlier.get('asked', {}).get('change') == 'look':
        return earlier.get('last_change')
    if earlier.get('state') == 'working':
        earlier.update(state='failed', message='The change stopped before it had finished (the server restarted).')
    earlier.pop('kinds', None)
    return earlier


@contextlib.contextmanager
def one_at_a_time(folder):
    """This page's own lock: one change at a time (the control service starts one too,
    but a run from a terminal could meet one from the page)."""
    Path(folder).mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(Path(folder) / FACTS['lock'], 'a') as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PageBusy(BUSY) from None
        yield


def apps_lock(config):
    """The lock backups and monthly updates hold: the apps are not restarted under them."""
    from recovery_tools import lock

    return lock(config, patient=False)


class Settings:
    """The settings, read from the copy on the SSD and saved into both copies (the one
    setup was run from too, `also`), the way setup saves what a run changed."""

    def __init__(self, path, also=None):
        import installer

        self.path, self.also = Path(path), Path(also) if also else None
        config = read_settings(self.path)
        self.context = installer.Context(config, print, apply=True, config_path=self.path, saved=config)
        self.context.original_config_path = self.also if self.also and self.also.is_file() else None
        self.missed = self.also if self.also and not self.also.is_file() else None

    @property
    def config(self):
        return self.context.config

    def save(self):
        """Both copies, or neither: a copy saved before the other failed is put back as it
        was. Otherwise setup's copy would keep a change the page said was not made, and
        the next setup run would make it."""
        copies = [p for p in (self.context.original_config_path, self.path) if p is not None]
        before = {path: path.read_bytes() if path.is_file() else None for path in copies}
        try:
            self.context.persist_config()
        except (OSError, RuntimeError) as exc:
            changed = put_back(before)
            if changed:
                paths = listed([technical(str(path)) for path in changed])
                raise Refusal(counted(len(changed), HALF_SAVED, why=exc, paths=paths)) from None
            raise Refusal(NOT_SAVED.format(why=exc)) from None


def put_back(before):
    """Each settings file as it was (bytes, owner and mode kept). Returns the ones that
    still have the new choice: they could not be put back."""
    changed = []
    for path, old in before.items():
        try:
            if old is None:
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
            elif path.read_bytes() != old:
                st = path.stat()
                atomic_write(path, old, mode=stat.S_IMODE(st.st_mode))
                if os.geteuid() == 0:
                    os.chown(path, st.st_uid, st.st_gid, follow_symlinks=False)
        except (OSError, RuntimeError):
            changed.append(path)
    return changed


def leaving(config, asked):
    """The settings the drives are checked with before a change. For "Take away": as they
    will be without that folder, so the drive it is on need not be there. A folder on an
    Extra drive that died must still be possible to take away: otherwise the drive check
    would refuse it, and the dead drive could never be given up. Every other drive is
    checked as always."""
    if asked.get('change') != 'remove' or asked.get('slot') not in entries_of(config, asked.get('kind')):
        return config
    return {**config, **existing_media.without_choice(config, asked['kind'], asked['slot'])}


def change(settings, asked, folder, out, steps=None, lock=apps_lock):
    """One change, made and told to the apps. `out`: the answer, filled in."""
    config = settings.config
    if asked['change'] == 'look':
        out['message'] = 'Your folders as they are now.'
        return
    verify_storage(leaving(config, asked))
    before = copy.deepcopy(config)
    with lock(config):
        kinds = DO[asked['change']](config, asked, out)
        if config == before:
            return
        write_result(folder, {**out, 'state': 'working', 'message': out['message'] + ' Now the apps are told…'})
        settings.save()
        if settings.missed:
            out['notes'].append(ONLY_SSD.format(path=settings.missed))
        progress = CopyProgress(
            folder, out['id'], lambda said: write_result(folder, {**out, 'state': 'working', 'message': said})
        )
        # A Fact stays one: the next steps read them (bind_folders, restart_apps, copy_waiting).
        ctx = Context(
            config,
            lambda line: out['log'].append(line if isinstance(line, str) else str(line)),
            settings.save,
            progress,
        )
        try:
            tell_apps(ctx, kinds, settings.path, out, steps, copies=not asked.get('full'))
        finally:
            progress.done()
        if asked.get('full') and {'mount', ROOT_FOLDERS, 'seerr'} & set(out['failed']):
            # The extra-room timer's switch, with an app not told where new downloads go: put
            # back as it was, so its next run, ten minutes on, makes it again until every app
            # is told. Nobody watches the page for it. Any other step (a library) would hold
            # the switch back for good, so it does not count.
            config.clear()
            config.update(before)
            settings.save()
            out['state'] = 'partial'
            out['message'] = (
                'NekoServer could not tell every app about the extra room, so it tries the switch again in ten minutes.'
            )
        elif out['failed']:
            out['state'] = 'partial'
            out['message'] += ' ' + PARTLY


def change_or_refuse(settings, asked, folder, out, steps, lock):
    """change(), with a setup step that stopped said as the page's refusal."""
    from recovery_tools import Busy

    try:
        change(settings, asked, folder, out, steps, lock)
    except Refusal:
        raise
    except RuntimeError as exc:
        raise Refusal(BACKUP_RUNNING if isinstance(exc, Busy) else str(exc)) from None


def refuse_while_busy(held, asked):
    """A change is refused while setup runs, while another operation holds the lock (`held`
    is None then), or while an app update, upgrade, drive move or Drives change is left
    unfinished: it restarts the media apps and writes into their settings, which an
    update's undo would put back, and a half-moved drive must keep them stopped. Any app
    update counts, whichever app it names: the backups' shared lock, which the change takes
    next, waits for every one. A look is never refused."""
    import migrate

    if asked['change'] == 'look':
        return
    reason = held_lock_reason([(SETUP_LOCK, SETUP_RUNNING)]) or (
        None if held else OPERATION_BUSY + '. Try again once that has finished.'
    )
    if reason:
        raise Refusal(reason)
    unfinished = migrate.unfinished_job()
    if unfinished and asked.get('full'):
        raise SwitchWaits(
            filled(
                'The drive new downloads go to is full, and they still go to it. The switch to the extra room has to wait: '
                '{busy}. NekoServer makes it within ten minutes after that has finished.',
                busy=unfinished,
            )
        )
    if unfinished:
        raise Refusal(unfinished + '. Try again once it has finished.')


def run(settings_path, request, also=None, steps=None, lock=apps_lock, available=None, quiet=False):
    """The unit's run: the request read, the change made, the answer written. Returns
    the exit code (0 also for a refusal: it is an answer, not a failure of the unit).

    `quiet`: a change nobody pressed for (the extra-room timer, overflow). Its refusal
    (a backup at work, setup running) is only logged, and nothing is written before the
    change is under way: the page shows the last answer, and the person's own answer must
    not be replaced by "Try again once it has finished" for a change they never asked
    for, every ten minutes of a backup night. A switch held back by a job left unfinished
    is said all the same (SwitchWaits): that can last for days."""
    # Every file this run touches is beside the request: its path (from the command
    # line) is taken only as the real path of a .json file, and the folder from it.
    real = os.path.realpath(request)
    if not (real.startswith(os.sep) and real.endswith('.json')):
        raise SystemExit(f'The request must be a .json file: {request}')
    request, folder = real, Path(os.path.dirname(real))
    out = {'id': '', 'state': 'done', 'message': '', 'notes': [], 'next': [], 'failed': [], 'log': []}
    try:
        with one_at_a_time(folder):
            asked = read_request(request)
            out['id'], out['asked'] = asked['id'], asked
            if asked['change'] == 'look':
                out['last_change'] = last_change(folder)
            if not quiet:
                write_result(folder, {**out, 'state': 'working', 'message': 'Working on it…'})
            with contextlib.suppress(FileNotFoundError):
                os.unlink(request)  # taken: the control service may accept the next one once this ends
            # A change holds the operation lock: never at the same time as an upgrade or a
            # drive move, and the nightly jobs waiting for it are postponed, never failed,
            # however many hours a copy into the library takes.
            look = asked['change'] == 'look'
            held = None if look else hold_operation(OPERATION_LOCK)
            with held or contextlib.nullcontext():
                refuse_while_busy(held, asked)
                settings = Settings(settings_path, also)
                change_or_refuse(settings, asked, folder, out, steps, lock)
                out['kinds'] = page_state(settings.config, available)
    except Refusal as refused:
        if not refusal_said(refused, out, quiet, settings_path, available):
            return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        out.update(
            state='failed',
            message=f'The change stopped before it was finished. Run setup again: it makes the folders match your settings. The error: {exc}',
        )
    out['log'] = out['log'][-40:]
    write_result(folder, out)
    if out.get('asked', {}).get('change') != 'look' and os.geteuid() == 0:
        neko_common.fresh_readings()  # the Drives page shows the folders made on its drives
    print(f'Media folders: {out["state"]}: {out["message"]}')
    return 0


def refusal_said(refused, out, quiet, settings_path, available):
    """`out` filled in with a refusal, with the page as it is now; False when this run
    leaves the answer alone: the run at work writes it (or, for a quiet one, the person's
    last answer stays shown)."""
    waits = isinstance(refused, SwitchWaits)
    out.update(state='partial' if waits else 'refused', message=str(refused))
    if isinstance(refused, PageBusy) or (quiet and not waits):
        print(f'Media folders: refused: {refused}')
        return False
    with contextlib.suppress(RuntimeError, OSError):
        out['kinds'] = page_state(read_settings(settings_path), available)
    return True


LOOK_IN_PLACE = '  {path} (used where it is): {state}'
LOOK_NEW_ONLY = '  {path} (for new downloads only): {state}'


def look(settings_path):
    """The page's view, in a terminal."""
    for kind in page_state(read_settings(settings_path)):
        print(
            filled(
                '{kind}: the NekoServer library, {library}',
                kind=HEADINGS[kind['kind']],
                library=technical(kind['library']),
            )
        )
        for folder in kind['folders']:
            words = LOOK_IN_PLACE if folder['use'] == IN_PLACE else LOOK_NEW_ONLY
            state = 'ready' if folder['ready'] else folder['reason']
            print(filled(words, path=technical(folder['path']), state=state))
        if kind['downloads']:
            where = next((f['path'] for f in kind['folders'] if f['new_files']), kind['library'])
            print(f'  New downloads go to {where}')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run', 'look', 'overflow'))
    parser.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    parser.add_argument('--also', help='the settings file setup was run from, saved too')
    parser.add_argument('--request', default=str(FOLDER / FACTS['request']))
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('This needs administrator rights. Run the same command with sudo.')
    if args.action == 'look':
        try:
            return look(args.config)
        except RuntimeError as exc:
            print(f'The media folders could not be shown. {exc}', file=sys.stderr)
            return 1
    if args.action == 'overflow':
        overflow(args.config, args.also)
        return 0
    return run(args.config, args.request, args.also)


if __name__ == '__main__':
    sys.exit(main())
