"""The files of a lost drive brought back into their own place on the new one: the Drives page's
job "restore_lost", one kind of files at a time (storage_jobs.py runs it, with its journal and its
lock; restoring_list.py is the list of the kinds).

A backup is copied into a new folder at the top of the new drive (RESTORING), each file checked
against its checksum, and that folder is then renamed to the kind's own place, only where nothing
of the family's is. Until the rename a cut-off copy is thrown away and starts again; from the
rename on it goes on. The backup it reads is never written to."""

import contextlib
import dataclasses
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import neko_common
import recovery_wizard as wizard
import restore_page
import restoring_list
import storage_jobs as jobs
from neko_common import (
    FILES_BACK,
    FILES_COPYING,
    FILES_FAILED,
    FILES_PLACED,
    FILES_WAITING,
    BackupDamaged,
    ensure_directory,
    files_awaited,
    immich_wanted,
    json_object,
    media_group,
    nextcloud_chosen,
    read_ledger,
    safe_path,
    with_stop,
)
from translatable import counted, filled, technical

RESTORING_NAME = re.compile(r'nekoserver-restoring-(photos|cloud|music|movies)-[0-9a-f]{16}')
INTO = 'files'  # the folder in it that becomes the kind's own
HDD, USB = restore_page.HDD, restore_page.USB
NEWEST = 'newest'  # a copy's id for the newest backup of its place, whatever its date is
# Copies on this server's own drives and the USB backup drive, and in a Family Nest.
ON_BACKUP, ON_NEST = 'backup', 'nest'
WWW_DATA = 33
# The folders of a backup that hold the files themselves. Its other folders (what a later
# version replaced) stay in the backup.
ORIGINALS = {'photos': ('upload', 'library'), 'cloud': ('files',)}
OWN_MUSIC = 'your-own'  # where the music backup keeps the person's own music folders
KEPT_NAMES = 1000  # how many names of files that did not come back are listed


@dataclasses.dataclass(frozen=True)
class Access:
    """The owner and the modes an app needs of its files."""

    uid: int
    gid: int
    folders: int
    files: int


def access_of(config, kind):
    if kind == 'photos':
        return Access(0, 0, 0o750, 0o640)  # Immich's server runs as root (modules/photos.py)
    if kind == 'cloud':
        return Access(WWW_DATA, WWW_DATA, 0o750, 0o640)
    media = config.get('media', {})
    return Access(int(media.get('uid', 1000)), int(media.get('gid', 1000)), 0o2775, 0o664)


def brought_back(files, size, lacking=()):
    """What a copy brought back, as the list keeps it: how many files and bytes, how many files it
    could not bring back (`lacking`: their names), and the first of those names."""
    names = sorted(lacking)
    return {'files': files, 'bytes': size, 'lacking': len(names), 'not_restored': names[:KEPT_NAMES]}


class NotRestored(RuntimeError):
    """A restore that cannot go on, in the person's words, with what to do."""

    def __init__(self, words, advice=None):
        super().__init__(str(words))
        self.advice = advice


# ---- what is said ----------------------------------------------------------------------------

RETRY = 'Then press Retry.'
CONNECT_USB = 'Connect the USB backup drive again, then press Retry.'
NOT_WAITING = 'NekoServer is not waiting for these files.'
NO_COPY = 'No backup is chosen for these files yet. Press Check these backups, then choose one.'
NOTHING_IN_IT = 'That backup holds none of these files, so nothing was restored.'
USB_WENT = 'The USB backup drive was disconnected during the restore, so your files are not back yet.'
STOPPED = 'The restore stopped, so these files are not back yet. {why}'
IN_THE_WAY = (
    'The folder {folder} on the new drive is not empty, and NekoServer never replaces files that are there. So these '
    'files are not back yet.'
)
MOVE_IT_AWAY = 'Look at that folder, and move its files to another place. Then press Retry.'
BY_NEXTCLOUD = (
    'These files are encrypted by Nextcloud, and the keys to read them were on the lost drive. So they cannot be brought '
    'back into Nextcloud. The Restore page can still copy them as they are.'
)
BACK_AGAIN = {
    'photos': {
        'one': '{count} photo or video is back, and checked.',
        'other': '{count} photos and videos are back, each one checked.',
    },
    'cloud': {
        'one': '{count} Nextcloud file is back, and checked. Nextcloud is open again.',
        'other': '{count} Nextcloud files are back, each one checked. Nextcloud is open again.',
    },
    'music': {
        'one': '{count} music file is back, and checked.',
        'other': '{count} music files are back, each one checked.',
    },
    'movies': {
        'one': '{count} file of your films and shows is back.',
        'other': '{count} files of your films and shows are back.',
    },
}
NOT_ALL = {
    'one': '{count} file could not be brought back, because it is damaged or missing in every backup NekoServer can read.',
    'other': (
        '{count} files could not be brought back, because they are damaged or missing in every backup NekoServer can read.'
    ),
}
SETUP_NOT_DONE = (
    'The files are in their place on the new drive, but setup, which tells the app about them, did not finish: {why}'
)
NOT_IN_NEST = 'The Family Nest has no backup of these files that NekoServer knows of, so nothing was restored.'
NEST_LIST = 'Open Family Nest, press Refresh backup list, then press Retry here.'
NEST_STOPPED = (
    'The restore from the Family Nest did not finish, so these files are not back yet. What it brought back stays. The '
    'Family Nest page shows what went wrong.'
)
CANCELLED = 'You cancelled the restore, so these files are not back yet.'
OPEN_WITHOUT = 'Nextcloud is open again, without the files that were on the lost drive.'
CLOSED_NOT = 'Nextcloud is not waiting for its files, so there is nothing to change.'


# ---- which copies there are ------------------------------------------------------------------


def in_use(config, kind):
    """Whether this server keeps files of `kind`: its app is part of it."""
    if kind == 'photos':
        return immich_wanted(config)
    if kind == 'cloud':
        return nextcloud_chosen(config)
    return media_group(config, kind)


def may_have_copy(config, kind):
    """Whether a backup of `kind` may be on a drive that is not connected now: the weekly USB copy
    takes photos and Nextcloud files."""
    return kind in ('photos', 'cloud') and bool((config.get('photos') or {}).get('external_backup_uuid'))


def newest_backup(root):
    """The name of the newest backup at `root` whose list of files can be read; EVERYTHING when there
    is none (an old backup without such lists: files deleted long ago come back too)."""
    listed, _ = wizard.backup_lists(root)
    return next((path.name for path, _ in listed if wizard.read_inventory(path)), restore_page.EVERYTHING)


def choice(kind, copy, root, who=''):
    place, _, name = copy['id'].partition(':')
    name = newest_backup(root) if name == NEWEST else name
    return restore_page.Choice(kind, who, restore_page.backup_id(place, name))


@contextlib.contextmanager
def usb_drive(config, copy):
    """The USB backup drive, opened read-only: needed when `copy` is on it, else only when it can be
    had now (it may hold a good copy of a damaged file)."""
    if copy['id'].startswith(USB + ':'):
        with restore_page.usb_for(config, restore_page.Choice('', backup=copy['id'])) as usb:
            yield usb
        return
    with wizard.usb_if_free(config, restore_page.silent) as usb:
        yield usb


def photo_root(config, usb, place):
    root = wizard.photo_places(config, usb)[1].get(place)
    if root is None:
        raise NotRestored(restore_page.GONE)
    return root


def photo_files(config, copy, usb):
    root = photo_root(config, usb, copy['id'].partition(':')[0])
    return originals('photos', restore_page.picked_files(config, choice('photos', copy, root), usb))


def originals(kind, files):
    files.sources = [source for source in files.sources if source[0] in ORIGINALS[kind]]
    files.picked = [row for row in files.picked if row[1].parts[0] in ORIGINALS[kind]]
    return files


def cloud_files(config, copy, usb):
    """{account: its files in the backup}."""
    root = usb / 'nextcloud'
    found = {}
    for user in wizard.cloud_users(usb):
        files = originals('cloud', restore_page.picked_files(config, choice('cloud', copy, root, user), usb))
        if files.picked:
            found[user] = files
    return found


def music_rows(config, copy):
    """The rows of one night's music backup that belong in the library."""
    wanted = copy['id'].partition(':')[2]
    nights = [path for path, _ in wizard.music_snapshots(config)]
    night = nights[0] if nights and wanted == NEWEST else next((path for path in nights if path.name == wanted), None)
    if night is None:
        raise NotRestored(restore_page.GONE)
    rows = wizard.music_tool().listed_files(music_backup(config), night)
    return [row for row in rows if Path(str(row.get('path'))).parts[:1] != (OWN_MUSIC,)]


def music_backup(config):
    return Path(config['media_mount']) / wizard.MUSIC_BACKUP


def measured(config, kind, copy):
    """(files, bytes) of `copy` as it is now; a RuntimeError in the person's words when it cannot be
    read. A Family Nest is asked only when its restore runs."""
    if kind == 'music':
        rows = music_rows(config, copy)
        return len(rows), sum(row['size'] for row in rows)
    with usb_drive(config, copy) as usb:
        files = [photo_files(config, copy, usb)] if kind == 'photos' else cloud_files(config, copy, usb).values()
        return sum(len(f.picked) for f in files), sum(f.size() for f in files)


# ---- the copy, into a new folder ---------------------------------------------------------------


class Shown:
    """How far a copy is, on the page: at most once a second (restore_page.Progress)."""

    def __init__(self, job, files, size):
        self.job, self.files, self.size = job, files, size
        self.done = self.bytes = 0
        self.last = 0.0

    def __call__(self, size):
        self.done += 1
        self.bytes += size
        now = time.monotonic()
        if now - self.last < restore_page.PROGRESS_EVERY:
            return
        self.last = now
        percent = min(100, 100 * self.bytes / self.size) if self.size else None
        counts = {'files_done': self.done, 'files_total': self.files, 'bytes_done': self.bytes}
        self.job.progress('restore', **counts, bytes_total=self.size, percent=percent)


def room(job, place, size):
    """Stop before a copy that would not leave the new drive the room every restore leaves: asked
    again, as time went by since the drive was chosen (lost_drive.disk_for)."""
    root = jobs.root_of(job.config, place)
    if jobs.free_bytes(root) < size + neko_common.room_to_keep(shutil.disk_usage(root)):
        kind = jobs.KIND_NAMES[job.request['kind']]
        words = jobs.full_words(job.config, place, size, filled('the restore of {kind}', kind=kind))
        raise NotRestored(words, 'Make room on that drive. ' + RETRY)


def copy_photos(job, copy, into, place):
    with usb_drive(job.config, copy) as usb:
        files = photo_files(job.config, copy, usb)
        room(job, place, files.size())
        others = [root for root in wizard.photo_places(job.config, usb)[1].values() if root]
        shown = Shown(job, len(files.picked), files.size())
        count, lacking = copied(files, into, others, shown)
    return brought_back(count, shown.bytes, lacking)


def copy_cloud(job, copy, into, place):
    with usb_drive(job.config, copy) as usb:
        accounts = cloud_files(job.config, copy, usb)
        size = sum(files.size() for files in accounts.values())
        room(job, place, size)
        into.mkdir(mode=0o700)
        shown = Shown(job, sum(len(files.picked) for files in accounts.values()), size)
        count, lacking = 0, []
        for user, files in accounts.items():
            some, left = copied(files, into / user, [], shown)
            if wizard.encrypted_by_nextcloud(into / user):
                raise NotRestored(BY_NEXTCLOUD)
            count += some
            lacking += [f'{user}/{name}' for name in left]
    if not count:
        raise NotRestored(NOTHING_IN_IT)
    marked_as_nextclouds(into)
    return brought_back(count, shown.bytes, lacking)


def marked_as_nextclouds(folder):
    """The files Nextcloud looks for in its files folder before it serves anything."""
    from modules import nextcloud

    for marker in nextcloud.DATA_MARKERS:
        if not (folder / marker).exists():
            (folder / marker).write_text('# Nextcloud data directory\n')


def wanted_files(files):
    """{path in the restore: its checksum, or None} of every file this backup should give back,
    the ones it lost included."""
    root, inventory = files.checked.root, None
    if files.date is not None:
        listed, _ = wizard.backup_lists(root)
        inventory = next((wizard.read_inventory(path) for path, date in listed if date == files.date), None)
    if inventory is None:
        return {row[1]: files.checked.sums.get(Path(row[0]).relative_to(root).as_posix()) for row in files.picked}
    wanted = {}
    for name, folder in files.sources:
        prefix = Path(folder).relative_to(root).as_posix() + '/'
        wanted |= {
            Path(name) / key[len(prefix) :]: sha for key, (_, sha) in inventory.items() if key.startswith(prefix)
        }
    return wanted


def copied(files, into, others, shown):
    """The backup `files` copied into the new folder `into`: (how many files came back, the names of
    those that did not). A file that is damaged in it or missing from it is taken from the next
    backup of `others` that has the same content."""
    if not files.picked:
        raise NotRestored(NOTHING_IN_IT)
    wanted, checked = wanted_files(files), files.checked
    checked.copied = shown
    files.copy(into, restore_page.silent)
    lacking = {target: sha for target, sha in wanted.items() if not (into / target).is_file()}
    for root in others:
        if root != checked.root and lacking:
            lacking = lacking_after(checked, root, lacking, into)
    shutil.rmtree(into / wizard.DAMAGED_AS_IS, ignore_errors=True)  # the backup has them still
    return len(wanted) - len(lacking), [str(target) for target in lacking]


def lacking_after(checked, root, lacking, into):
    """What `lacking` ({path in the restore: checksum}) still lacks once every file the backup at
    `root` holds with the same checksum was copied from it."""
    try:
        located = wizard.Located(root, read_ledger(root))
    except RuntimeError:
        return lacking  # its checksum list is damaged: nothing in it can be told from a damaged copy
    left = {}
    for target, sha in lacking.items():
        key = target.as_posix()
        saved = located.find(key, target.name, sha) if sha else None
        try:
            if saved is None:
                raise BackupDamaged(key)
            checked.write(Path(root) / saved, into / target, sha)
        except BackupDamaged:
            left[target] = sha
    return left


def copy_music(job, copy, into, place):
    """One night's music backup. Every copy in it is read and compared first, so a damaged one is
    left out and named, and never stops the others."""
    tool = wizard.music_tool()
    root = safe_path(music_backup(job.config))
    rows = music_rows(job.config, copy)
    size = sum(row['size'] for row in rows)
    room(job, place, size)
    shown, seen, good, lacking = Shown(job, len(rows), size), set(), [], []
    for row in rows:
        try:
            good.append(tool.checked_file(root, row, seen))
        except RuntimeError:
            lacking.append(str(row.get('path')))
        shown(row['size'])
    if not good:
        raise NotRestored(NOTHING_IN_IT)
    tool.restore_into(root, into, good)
    return brought_back(len(good), sum(source.stat().st_size for source, *_ in good), lacking)


COPIERS = {'photos': copy_photos, 'cloud': copy_cloud, 'music': copy_music}


def given_to(folder, access):
    """The owner and modes of `access` for everything in `folder`, reached through open folders and
    never through a link."""
    for _, dirs, names, fd in os.fwalk(folder, follow_symlinks=False):
        os.fchown(fd, access.uid, access.gid)
        os.fchmod(fd, access.folders)
        for name in names:
            os.chown(name, access.uid, access.gid, dir_fd=fd, follow_symlinks=False)
            os.chmod(name, access.files, dir_fd=fd)


# ---- from a Family Nest ---------------------------------------------------------------------------


def from_nest(job, kind, copy):
    """The kind's folders restored from a Family Nest straight into their own places, by the nest's
    own job: it checks each file, keeps files that are there, and goes on after a cut."""
    from modules import family_nest

    nest, folder = copy.get('nest') or '', family_nest.nest_folder(job.config)
    client = family_nest.client_folder(folder, nest)
    point = nest_point(json_object(client / 'snapshots.json').get('snapshots'), kind_places(job.config, kind), copy)
    if point is None:
        raise NotRestored(NOT_IN_NEST, NEST_LIST)
    job.journal('nest', False, to=jobs.place_of(job.config, kind))
    restoring_list.mark(kind, FILES_COPYING, job.state, copy=copy)
    job.progress('restore')

    def shown(progress):
        job.progress('restore', percent=100 * progress['percent'] if 'percent' in progress else None)

    # Immich would start in the middle, as soon as the first of its folders are there.
    with apps_stopped(kind) if kind == 'photos' else contextlib.nullcontext():
        family_nest.start_restore(folder, point, nest)
        ended = family_nest.wait_for_restore(
            folder, job.out, running=lambda: family_nest.restore_running(nest), nest=nest, shown=shown
        )
    if ended.get('state') != 'completed' or ended.get('left_out'):
        raise NotRestored(NEST_STOPPED, RETRY)
    if kind == 'cloud':
        marked_as_nextclouds(place_for(job.config, kind))
    files = sum(jobs.file_count(folder) for folder in kind_places(job.config, kind) if folder.is_dir())
    restoring_list.mark(kind, FILES_PLACED, job.state, **brought_back(files, ended.get('bytes')))


def kind_places(config, kind):
    root = jobs.root_of(config, jobs.place_of(config, kind))
    return [root / folder for folder in jobs.kind_folders(kind)]


def nest_point(points, folders, copy):
    """The backup in the nest to restore from, with only the lost `folders` of it: the one `copy`
    names, else the newest that has any of them. None when there is none."""
    for point in points if isinstance(points, list) else []:
        named = copy.get('snapshot') in (None, point.get('id'))
        paths = [path for folder in folders for path in held_of(point.get('paths') or [], folder)]
        if named and paths and point.get('future') is not True:
            return {'id': point['id'], 'paths': paths}
    return None


def held_of(paths, folder):
    """What a nest's backup of `paths` has of `folder`: all of it, or the chosen folders in it."""
    paths = [Path(path) for path in paths if isinstance(path, str)]
    if any(path == folder or path in folder.parents for path in paths):
        return [str(folder)]
    return [str(path) for path in paths if folder in path.parents]


# ---- into its place ------------------------------------------------------------------------------


def place_for(config, kind):
    """The kind's own folder on its drive, where the restored one goes."""
    return jobs.root_of(config, jobs.place_of(config, kind)) / jobs.kind_folders(kind)[0]


def free_for(target):
    """Nothing of the family's is at `target`: no folder, or one with only empty folders in it, which
    setup or an app made. Else NotRestored, naming it."""
    if not os.path.lexists(target):
        return
    if target.is_symlink() or not target.is_dir() or any(names for _, _, names in os.walk(target)):
        raise NotRestored(filled(IN_THE_WAY, folder=technical(str(target))), MOVE_IT_AWAY)


def put_in_place(into, target):
    """The restored folder renamed to the kind's own. Done again after a power cut, it goes on: once
    renamed, there is nothing left to do."""
    if not into.is_dir():
        if target.is_dir():
            return
        raise NotRestored(filled(STOPPED, why='The restored files are not there any more.'), RETRY)
    free_for(target)
    if target.is_dir():
        jobs.remove_empty(target)
        jobs.gone_or_empty(target)
    ensure_directory(target.parent, 0o755)
    os.rename(into, target)


@contextlib.contextmanager
def apps_stopped(kind):
    """The apps that use the files of `kind` stopped while their folder is changed for another (they
    would keep the old one open), and started again."""
    import placement
    from modules import storage

    found = [ids for app in placement.apps_of(kind) for ids in storage.containers_of(app)]
    docker(['stop', *found])
    try:
        yield
    finally:
        docker(['start', *found])


def docker(words):
    if len(words) > 1:
        subprocess.run(['docker', *words], capture_output=True, timeout=600, check=False)


def own_leftover(config, path):
    """`path` when it is a folder a restore of this file's made, on one of the drives, else None."""
    real = jobs.own_drive_path(config, path or '/')
    return real if real and RESTORING_NAME.fullmatch(real.name) and real.is_dir() else None


def half_filled_gone(config, path):
    """The folder a cut-off or stopped copy filled, deleted: it holds only what came from the backup."""
    folder = own_leftover(config, path)
    if folder:
        shutil.rmtree(folder)


# ---- the job --------------------------------------------------------------------------------------


def restore_lost(job):
    """One kind of files of a lost drive brought back (see the top of this file)."""
    kind = job.request['kind']
    line = restoring_list.line_of(kind, job.state)
    if line is None or line['state'] == FILES_BACK:
        raise jobs.Stop(NOT_WAITING + jobs.AND_NOTHING_CHANGED)
    if line['state'] == FILES_PLACED:
        return app_told(job, kind)
    copy = job.request.get('copy') or line.get('copy')
    if not copy:
        raise jobs.Stop(NO_COPY + jobs.AND_NOTHING_CHANGED)
    place = jobs.place_of(job.config, kind)
    jobs.need(job, place)
    half_filled_gone(job.config, line.get('folder'))
    try:
        if copy['on'] == ON_NEST:
            from_nest(job, kind, copy)
        else:
            from_backup(job, kind, copy, place)
    except NotRestored as stopped:
        raise given_up(job, kind, stopped, stopped.advice) from stopped
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        if isinstance(error, jobs.Away):
            restoring_list.mark(kind, FILES_WAITING, job.state)
            raise
        raise given_up(job, kind, *why_stopped(job.config, copy, error)) from error
    return app_told(job, kind)


def why_stopped(config, copy, error):
    """(words, advice) of a copy that stopped with `error`. The person's files are not named: the
    words stay in a file and in the server's log."""
    uuid = (config.get('photos') or {}).get('external_backup_uuid')
    if str(copy.get('id')).startswith(USB + ':') and not os.path.exists(f'/dev/disk/by-uuid/{uuid}'):
        return USB_WENT, CONNECT_USB
    if isinstance(error, OSError) and error.strerror:
        error = OSError(error.errno, error.strerror)
    return filled(STOPPED, why=with_stop(wizard.went_wrong(error))), RETRY


def given_up(job, kind, words, advice):
    """The restore of `kind` ends here: what it copied is deleted, its line says why, and Retry
    starts it again."""
    half_filled_gone(job.config, job.undo().get('staging'))
    restoring_list.mark(kind, FILES_FAILED, job.state, message=str(words), advice=advice)
    return jobs.Stop(str(words), advice)


def from_backup(job, kind, copy, place):
    target = place_for(job.config, kind)
    free_for(target)  # asked again right before the rename: known now, no copy is made for nothing
    root = jobs.root_of(job.config, place)
    staging = root / jobs.RESTORING.format(kind=kind, id=job.id)
    job.journal('restore', False, staging=str(staging), to=place)
    restoring_list.mark(kind, FILES_COPYING, job.state, copy=copy, folder=str(staging))
    job.progress('restore')
    staging.mkdir(mode=0o700)
    back = COPIERS[kind](job, copy, staging / INTO, place)
    given_to(staging / INTO, access_of(job.config, kind))
    jobs.need(job, place)
    jobs.sync_drives(root)
    # The commit point: every file is on the new drive and checked.
    job.journal('place', True, back=back)
    placed(job, kind)


def placed(job, kind):
    """The restored folder in its place and noted; also after a power cut (finish)."""
    undo = job.undo()
    staging, target = Path(undo['staging']), place_for(job.config, kind)
    job.progress('place')
    with apps_stopped(kind):
        put_in_place(staging / INTO, target)
    jobs.sync_drives(jobs.root_of(job.config, jobs.place_of(job.config, kind)))
    restoring_list.mark(kind, FILES_PLACED, job.state, **undo['back'])
    half_filled_gone(job.config, staging)


def app_told(job, kind):
    """Setup runs again: the app finds its files (Immich's other folders are made, Nextcloud opens
    and reads its files again), and the backups go on."""
    job.journal('setup', True)
    job.progress('tell')
    try:
        jobs.setup_again(job)
    except RuntimeError as error:
        if jobs.refused_place(job, kind):
            quote = jobs.Quoted(error)
            words = filled(SETUP_NOT_DONE, why=quote.unpromised)
            restoring_list.mark(kind, FILES_PLACED, job.state, message=words, advice=RETRY)
            raise jobs.Stop(words, RETRY) from error
        job.out(f'Setup said that a step which does not use these files failed: {error}')
    line = restoring_list.line_of(kind, job.state)
    words = [counted(line.get('files') or 0, BACK_AGAIN[kind])]
    if line.get('lacking'):
        words.append(counted(line['lacking'], NOT_ALL))
    restoring_list.mark(kind, FILES_BACK, job.state, message=' '.join(words))
    return ' '.join(words)


def open_without(job):
    """ "Start Nextcloud without these files": nobody waits for them any more, and setup opens
    Nextcloud with an empty files folder, after it told synced computers to keep theirs."""
    if not files_awaited('cloud', restoring_list.path_in(job.state)):
        raise jobs.Stop(CLOSED_NOT + jobs.AND_NOTHING_CHANGED)
    line = restoring_list.line_of('cloud', job.state) or {}
    half_filled_gone(job.config, line.get('folder'))
    job.journal('setup', True)
    return opened_without(job)


def opened_without(job):
    """open_without's work after its commit point; also after a power cut."""
    restoring_list.drop('cloud', job.state)
    job.progress('tell')
    jobs.told_every_service(job, OPEN_WITHOUT)
    return OPEN_WITHOUT


def cut_off(job, saved):
    """A restore the server stopped before its rename: it starts again from the beginning."""
    half_filled_gone(job.config, (saved.get('undo') or {}).get('staging'))
    if restoring_list.line_of(job.request['kind'], job.state):
        restoring_list.mark(job.request['kind'], FILES_WAITING, job.state)


def cancelled(job):
    """The person cancelled a restore that stopped half way: it does not start again by itself."""
    line = restoring_list.line_of(job.request['kind'], job.state)
    if line and line['state'] not in (FILES_PLACED, FILES_BACK):
        restoring_list.mark(line['kind'], FILES_FAILED, job.state, message=CANCELLED, advice=RETRY)


def finish(job, saved):
    """A restore the server stopped after its commit point."""
    kind = job.request['kind']
    if saved.get('phase') == 'place':
        try:
            placed(job, kind)
        except NotRestored as stopped:
            raise given_up(job, kind, stopped, stopped.advice) from stopped
    return app_told(job, kind)
