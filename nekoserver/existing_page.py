"""Media you already have: the setup page that asks about films, shows and music already on hand.

A folder of films, shows or music on this PC, on another drive or on a share that is
mounted here, is used where it is: setup checks it as the apps' account, mounts it into
the apps at every start, and makes a library for it in Jellyfin or Navidrome, so the apps
can reach it and not only their own folders. Nothing in the folder is changed.

For each kind the person says, on the page:
  - the folder;
  - whether it is used where it is, or copied into the NekoServer library (the folder
    is kept as it is either way);
  - used where it is, on a server that finds and downloads: whether new ones are saved
    there too. A folder that cannot take them (read-only) says why, and another place is
    asked for: the NekoServer library, or another folder of the person's.

This is the page's side: the questions, and the places setup acts on the answers (before
the apps start, once the library folders are there, and when the libraries are made).
The checks, the mounting, the libraries and the copy are existing_media.py's.
"""

import existing_media
import placement
import questions
import source_import
from neko_common import FINDING, Fact, media_group, typed_folder, without_stop
from translatable import as_given, counted, filled, listed, technical

# The kinds asked about, each with the group whose apps play it and its words.
KINDS = (
    ('movies', 'movies', 'films'),
    ('tv', 'movies', 'shows'),
    ('music', 'music', 'music'),
)
ASKED = 'existing_media_asked'  # true in the settings once the question was answered
# The kinds (movies, tv, music) the question was answered for, one by one: a single flag
# for all of them would also cover a kind whose folders were all refused, or one switched
# on later, and neither would ever be asked about again.
ANSWERED = 'existing_media_answered'
# The folders to copy into the library, in the settings until they are copied:
# [{"holds": "movies", "path": "/mnt/tank/films"}].
COPIES = 'existing_media_copy'
# What becomes of a folder of each kind, a whole sentence for each: used where it is, or
# copied into the library. {path} is the folder, with its share beside it on a NAS.
USED_IN_PLACE = {
    'movies': 'Your films in {path} are used where they are. Nothing is copied or changed.',
    'tv': 'Your shows in {path} are used where they are. Nothing is copied or changed.',
    'music': 'Your music in {path} is used where it is. Nothing is copied or changed.',
}
COPIED_LATER = {
    'movies': 'Your films in {path} are copied into the NekoServer library once its drive is ready. Your folder stays as it is.',
    'tv': 'Your shows in {path} are copied into the NekoServer library once its drive is ready. Your folder stays as it is.',
    'music': 'Your music in {path} is copied into the NekoServer library once its drive is ready. Your folder stays as it is.',
}
# The dashboard's Media folders page says the same (media_locations.py).
ALREADY = {
    'movies': '{path} is already connected for your films.',
    'tv': '{path} is already connected for your shows.',
    'music': '{path} is already connected for your music.',
}
# The music backup question's answer: beside the folder on the Media folders page, and said back
# as a sentence of its own (here and on that page).
BACKED_UP = {True: 'copied each night with the music backup.', False: 'not backed up by NekoServer.'}
MUSIC_BACKED_UP = {
    True: 'Your music in this folder is copied each night with the music backup.',
    False: 'NekoServer does not back up your music in this folder.',
}


# The music backup question's two cases (questions.py variants): setup asks it of a NAS share,
# the Media folders page of a folder made on an Extra drive too (hint_made).
SHARE_PLACE = 'share'
MADE_PLACE = 'made'


def backup_question():
    """The question setup asks about music on a NAS ("Back this up too?"), in its own
    words, for the dashboard's Media folders page to ask the same: {'title', 'hint',
    'hint_made' (its words for a folder made on an Extra drive), 'choices': [{'backup':
    True/False, 'label'}]}, the first one being Enter's."""
    asked = questions.words('existing_backup', variant=SHARE_PLACE)
    labels = dict(asked['choices'])
    return {
        'title': asked['title'],
        'hint': asked['hint'],
        'hint_made': questions.words('existing_backup', variant=MADE_PLACE)['hint'],
        'choices': [{'backup': True, 'label': labels[FIRST]}, {'backup': False, 'label': labels[SECOND]}],
    }


def kinds(config):
    """The kinds this server plays: none with their group switched off."""
    return [(kind, words) for kind, group, words in KINDS if media_group(config, group)]


def downloads(config, kind):
    """This server finds and downloads new ones of that kind (the switch inside its card)."""
    group = next(group for name, group, _ in KINDS if name == kind)
    return media_group(config, group) and media_group(config, FINDING[group])


def keep_table(config):
    """The saved placement table brought up to date with the settings it is worked out
    from. A table is saved only because an existing folder is kept in it; where things
    are installed and kept still follows "storage" and "locations", so those rows are
    worked out again at every run and only the folders are carried over."""
    saved = config.get('placement')
    if not isinstance(saved, dict):
        return False
    table = placement.derived({key: value for key, value in config.items() if key != 'placement'})
    for row, entry in table.items():
        extra = saved.get(row, {}).get('extra') if isinstance(saved.get(row), dict) else None
        if extra:
            entry['extra'] = extra
    if table == saved:
        return False
    config['placement'] = table
    return True


def typed(key, prompt, **values):
    """One answer, as typed; '' when the question was left (Ctrl+D, the window's Skip)."""
    try:
        return questions.ask(key, prompt, **values).strip()
    except EOFError:
        return ''


FIRST, SECOND = '1', '2'


def picked(key, asking, **values):
    """The number chosen on a question of two choices: FIRST for Enter alone or Ctrl+D (the
    question says Enter takes the first), FIRST or SECOND as typed, and anything else asked
    again. A word or a number not offered is never taken as the first choice ("no" to "Back
    this up too?" must not back it up)."""
    prompt, output = asking
    while True:
        answer = typed(key, prompt, **values) or FIRST
        if answer in (FIRST, SECOND):
            return answer
        output('Type 1 or 2.')


# Where new ones go when no folder of the person's takes them, for each kind.
NEW_IN_LIBRARY = {
    'movies': 'New films are saved in the NekoServer library.',
    'tv': 'New shows are saved in the NekoServer library.',
    'music': 'New music is saved in the NekoServer library.',
}
# No folder that can be used was given: for the first one of a kind, and for one more of it.
NO_FOLDER = {
    'movies': 'No folder of films was added. You can add one later on the dashboard\'s Media folders page.',
    'tv': 'No folder of shows was added. You can add one later on the dashboard\'s Media folders page.',
    'music': 'No folder of music was added. You can add one later on the dashboard\'s Media folders page.',
}
NO_OTHER = {
    'movies': 'No other folder of films was added. You can add one later on the dashboard\'s Media folders page.',
    'tv': 'No other folder of shows was added. You can add one later on the dashboard\'s Media folders page.',
    'music': 'No other folder of music was added. You can add one later on the dashboard\'s Media folders page.',
}


def folder_found(config, kind, asking, key='existing_folder', new_files=False, tries=3, gave_up=None, **values):
    """A folder that passed the check for this kind (what existing_media.check returned),
    or None when there is none: Enter alone, the window's Skip, or `tries` folders that
    cannot be used. A folder that cannot be used says why, in existing_media's words, and
    is asked for again. `asking`: (prompt, output). `gave_up`: a list that gets the kind
    when the tries ran out, so the kind is asked about again at the next run. `values`:
    more words for the question."""
    prompt, output = asking
    for _ in range(tries):
        folder = typed_folder(typed(key, prompt, variant=kind, **values))
        if not folder:
            return None
        try:
            return existing_media.check(config, kind, folder, new_files)
        except existing_media.Refused as refused:
            output(str(refused))
    output((NO_OTHER if key == 'existing_more_folder' else NO_FOLDER)[kind])
    if gave_up is not None:
        gave_up.append(kind)
    return None


def another_place(config, kind, asking):
    """Where new ones go when the person's folder cannot take them: [] for the NekoServer
    library, or the entry of another folder of theirs, checked for writing."""
    _, output = asking
    place = None
    if picked('existing_new_place', asking, variant=kind) == SECOND:
        place = folder_found(config, kind, asking, key='existing_new_folder', new_files=True)
    if place and place['new_files']['ok']:
        output(place['new_files']['note'])
        return [existing_media.entry_for(kind, place, use=existing_media.NEW)]
    if place:
        output(place['new_files']['reason'])
    output(NEW_IN_LIBRARY[kind])
    return []


def with_new_files(config, kind, found, asking):
    """The entries for a folder used where it is when new ones are to be saved there
    too: the folder taking them, or the folder read-only with where they go instead."""
    _, output = asking
    checked = existing_media.check(config, kind, found['path'], new_files=True)
    answer = checked['new_files']
    if answer['ok']:
        output(answer['note'])
        return [existing_media.entry_for(kind, checked, new_files=True)]
    output(answer['reason'])
    return [existing_media.entry_for(kind, found), *another_place(config, kind, asking)]


def on_network_share(found):
    """The folder is on a NAS's shared folder (NFS or SMB), not on a drive of this PC.
    Only then is the share named back ("nas:/tank"; a drive's "/dev/sdb1" says nothing
    to a person) and the music backup question asked, which is about a share."""
    return found.get('fstype') in existing_media.NETWORK and bool(found.get('share'))


def one_kind(config, kind, asking):
    """One kind's answers, put into the settings: its folders (the first one, then any
    other one until Enter alone), how each is used, and where new ones are saved. False
    when no folder typed could be used: not answered yet."""
    gave_up = []
    found = folder_found(config, kind, asking, gave_up=gave_up)
    if found is None:
        return not gave_up
    while found:
        one_folder(config, kind, found, asking)
        found = another_folder(config, kind, asking)
    return True


def connected(config, kind):
    """The folders of this kind the settings connect."""
    return [entry for entry in existing_media.extras(config) if entry['holds'] == kind]


def another_folder(config, kind, asking):
    """Any other folder of the kind (what existing_media.check returned), or None for
    Enter alone. One that is connected already is said, and another one asked for."""
    _, output = asking
    while True:
        found = folder_found(config, kind, asking, key='existing_more_folder', cap=existing_media.FOLDERS_PER_KIND)
        if found is None or found['path'] not in [entry['path'] for entry in connected(config, kind)]:
            return found
        output(filled(ALREADY[kind], path=technical(found['path'])))


def one_folder(config, kind, found, asking):
    """One folder's answers, put into the settings: used where it is (with where new ones
    go and, for music on a NAS, whether it is backed up), or copied into the library. A
    kind that has all its folders takes no more used where they are (the dashboard's
    page says the same words)."""
    prompt, output = asking
    shared = on_network_share(found) and found['share'] != found['path']
    place = technical(f"{found['path']} ({found['share']})" if shared else found['path'])
    if picked('existing_use', asking, variant=kind) == SECOND:
        wanted = {'holds': kind, 'path': found['path']}
        config[COPIES] = [*[c for c in config.get(COPIES) or [] if c != wanted], wanted]
        output(filled(COPIED_LATER[kind], path=place))
        return
    if existing_media.is_full(config, kind):
        output(existing_media.full_words(kind))
        return
    output(filled(USED_IN_PLACE[kind], path=place))
    entries = [existing_media.entry_for(kind, found)]
    if downloads(config, kind) and questions.yes_no('existing_new_files', prompt, output, variant=kind):
        entries = with_new_files(config, kind, found, asking)
    if len(connected(config, kind)) + len(entries) > existing_media.FOLDERS_PER_KIND:
        # No room for a folder of its own for the new ones: this folder is used, read-only.
        entries = entries[:1]
        output(' '.join([existing_media.full_words(kind), NEW_IN_LIBRARY[kind]]))
    if kind == 'music' and on_network_share(found):
        # On a network share: asked once whether the music
        # backup copies it too; yes unless "No". Films and shows have no NekoServer backup
        # job, so they are not asked about and stay listed as not backed up.
        backed_up = picked('existing_backup', asking, variant=SHARE_PLACE) == FIRST
        entries = [{**entry, 'backup': backed_up} for entry in entries]
        output(MUSIC_BACKED_UP[backed_up])
    staying = existing_media.download_only(config, kind) if any(e['new_files'] for e in entries) else None
    for entry in entries:
        config['placement'] = existing_media.with_choice(config, entry)['placement']
    if staying and existing_media.download_only(config, kind) != staying:
        output(existing_media.stays_words(staying))  # as the dashboard's page says it


def answered_kinds(config):
    """The kinds the question was answered for, and whether the settings were brought up
    to date for it: older settings (only the one flag, no list) count every kind this
    server plays now as answered."""
    saved = config.get(ANSWERED)
    if isinstance(saved, list):
        return {kind for kind in saved if isinstance(kind, str)}, False
    if config.get(ASKED) is True:
        done = {kind for kind, _ in kinds(config)}
        config[ANSWERED] = [kind for kind, _, _ in KINDS if kind in done]
        return done, True
    return set(), False


def ask(ctx, prompt=None, output=print):
    """The page, asked once for each kind this server plays: whether there are films,
    shows or music already, then each kind's answers (one_kind). They are saved in the
    placement table (existing_media.with_choice); a folder to copy is kept until it is
    copied (COPIES). A kind whose folders could not be used, or that was switched on
    since, is asked about at the next run. Returns True when the settings changed."""
    config = ctx.config
    changed = keep_table(config)
    done, updated = answered_kinds(config)
    changed = changed or updated
    waiting = [kind for kind, _ in kinds(config) if kind not in done]
    if not waiting:
        return changed
    answer = questions.yes_no('existing_media', prompt, output)
    if answer is None:
        return changed  # left: asked again next time
    config[ASKED] = True
    for kind in waiting:
        if not answer or one_kind(config, kind, (prompt, output)):
            done.add(kind)
    config[ANSWERED] = [kind for kind, _, _ in KINDS if kind in done]
    return True


def remount_as_it_is(argv):
    """`argv` remounts a connected folder read-only or not, and it is that already."""
    if len(argv) != 4 or argv[1] != '-o' or argv[2] not in ('remount,bind,ro', 'remount,bind,rw'):
        return False
    return existing_media.takes_new_files(argv[3]) == argv[2].endswith(',rw')


def fstab_line(config, entry):
    """The /etc/fstab line that makes a share used in place permanent (the one its check
    offers), or None: it needs none, or it is away now (use_in_place says so, never
    waiting for it)."""
    if not existing_media.folder_answers(entry['path']):
        return None  # away now: its share does not answer
    try:
        return existing_media.check(config, entry['holds'], entry['path']).get('add_to_fstab')
    except existing_media.Refused:
        return None  # away now


FOLDER_USED = 'Your own folder {path} is used where it is.'
FOLDER_AWAY = 'Your own folder {path} is not there now: {why}.'


def mount(ctx):
    """Before the apps start: every folder used in place is mounted where the apps see
    it, now and at every start. A share that is not permanent yet gets its line (the one
    the check offers). A folder that is away is said and left for the next start; it
    never fails the step."""
    config = ctx.config
    wanted = existing_media.extras(config)
    # With the last folder taken back (on the dashboard's Media folders page, say), the
    # lines setup wrote before are still there: use_in_place takes them out and
    # disconnects what they connected.
    if not wanted and not existing_media.connected_before():
        return []
    permanent = [line for line in (fstab_line(config, entry) for entry in wanted) if line]
    changed = []

    def noted(argv, timeout):
        # A folder connected, disconnected or switched between read-only and not: an app
        # already running sees none of that the way the PC does (stopped_apps_see_it).
        # A remount that leaves a folder as it is (every folder is remounted on each run)
        # changes nothing an app sees, so it is not counted: it would restart every media app
        # (Jellyfin in the middle of a film) for a change to something else.
        if argv[0] == 'umount' or (argv[0] == 'mount' and not remount_as_it_is(argv)):
            changed.append(argv)
        return existing_media.must_run(argv, timeout)

    rows = existing_media.use_in_place(config, permanent, run=noted, log=ctx.log)
    ctx.existing_mounts_changed = bool(changed)
    for row in rows:
        away = without_stop(row.get('reason') or 'it is not connected')
        said = FOLDER_USED if row.get('mounted') else FOLDER_AWAY
        ctx.log(filled(said, path=technical(row['path']), why=away))
    return rows


def copy_said(shown):
    """What a copy will do, before it starts: the files, their size, the room, and the
    files the library already has differently (left as they are)."""
    said = (
        f"Copying {shown['source']} to {shown['destination']}: {shown['files']} files, "
        f"{existing_media.size_words(shown['bytes'])}; {existing_media.size_words(shown['free'])} free. "
        'Your folder is not changed.'
    )
    if shown['conflicts']:
        names = listed([as_given(str(name)) for name in shown['conflicts'][:5]], 'plain')
        said += ' ' + counted(len(shown['conflicts']), CONFLICTS, names=names)
    return said


# Files a copy leaves alone because the library has other files of the same name.
CONFLICTS = {
    'one': '{count} file is already in the library with other content and is left as it is: {names}.',
    'other': '{count} files are already in the library with other content and are left as they are: {names}.',
}


# An import row that means the folder is in the library (source_import.import_one).
COPIED = ('copied', 'imported_earlier')
LEFT_OUT = 'Copied into the library, with files left out'
NOT_COPIED = 'Your own folder {path} was not copied: {why}. Setup tries again at its next run.'


def copied_one(ctx, config, folder):
    """One folder of the list copied into the library, said as it goes; False when it was
    not (it stays on the list for the next run)."""
    # The settings file is not trusted: copy_preview checks the kind and the folder again.
    kind, path = (folder.get('holds'), folder.get('path')) if isinstance(folder, dict) else (None, None)
    try:
        ctx.log(copy_said(existing_media.copy_preview(config, kind, path)))
        # The dashboard's page shows how far the copy is (media_locations.CopyProgress).
        told = {'progress': ctx.copy_progress(kind, path)} if hasattr(ctx, 'copy_progress') else {}
        # Asked for again, a folder copied before brings in only what is new in it: the
        # files copied before are not copied again (source_import.copied_files).
        row = existing_media.copy_now(config, kind, path, again=True, **told)
    except (RuntimeError, OSError, TypeError, source_import.DriveGone) as problem:
        ctx.log(Fact(Fact.NOT_COPIED, NOT_COPIED.format(path=path, why=without_stop(problem))))
        return False
    if row.get('status') not in COPIED:
        # The import said why it stopped (no room, the drive away, a file that could
        # not be read) without raising: the folder stays on the list, so a run after
        # fixing it copies it.
        why = row.get('reason') or 'the copy did not finish'
        ctx.log(Fact(Fact.NOT_COPIED, NOT_COPIED.format(path=path, why=without_stop(why))))
        return False
    # Files left out (a name that cannot be used, an old ".part" file) may never become
    # copyable, so they keep no folder on the list: the reason names them and says how
    # to copy them, and the Media folders page shows it as a next step.
    left_out = row.get('still_downloading') or row.get('skipped_names')
    said = f"{LEFT_OUT if left_out else 'Copied into the library'}: {row.get('copied', 0)} files from {path}" + (
        f" ({row['reason']})" if row.get('reason') else ''
    )
    ctx.log(Fact(Fact.FILES_LEFT_OUT, said) if left_out else said)
    return True


def copy(ctx):
    """Once the library folders are there: every folder the person chose to copy is
    copied into the library (existing_media.copy_now: add-only, their folder kept), after
    saying what the copy will do. One that cannot be copied now (it is away, it does not
    fit, part of it cannot be read) says why and stays on the list for the next run; it
    never fails the step. Returns the folders still to copy."""
    config = ctx.config
    wanted = config.get(COPIES)
    if not isinstance(wanted, list) or not wanted:
        return []
    left = [folder for folder in wanted if not copied_one(ctx, config, folder)]
    if left:
        config[COPIES] = left
    else:
        config.pop(COPIES, None)
    if hasattr(ctx, 'persist_config'):
        ctx.persist_config()
    return left


def libraries(config, apply=False):
    """What media_libraries.configure calls with Jellyfin's signed-in client: a library
    for each folder of films and shows used in place, and a word about a library left
    from a folder taken back since. None on a server that never had such a folder (the
    question was never answered)."""
    if not existing_media.extras(config) and not (config.get(ASKED) or config.get(ANSWERED)):
        return None
    return lambda client: existing_media.jellyfin_libraries(client, config, apply)


def music_libraries(config, apply=False):
    """Navidrome's library for the person's music folder, as rows for the connecting
    step's report; [] with no such folder."""
    return existing_media.music_libraries(config, apply)
