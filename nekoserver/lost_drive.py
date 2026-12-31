"""A new drive in the place of one that is lost for good: the Drives page's job "replace_lost"
(storage_jobs.py runs it, with its journal and its lock), for the media drive and the Extra drives.

The new disk is erased by the one entry point (storage_jobs.erase), or used as it is when an empty
Linux filesystem is on it. It keeps the lost drive's name, so everything placed "on d3" stays
there. Before its commit point nothing but the new disk changed; after it, the settings name the
new drive, the lost one is noted in "replaced_drives" and never used in its place again, and
restoring.json says which files come back (lost_files.py brings them). Nothing is ever written on the
lost drive."""

import os
import time
from pathlib import Path

import disk_contents
import lost_files
import neko_common
import restoring_list
import storage_jobs as jobs
from neko_common import (
    REPLACED_DRIVES,
    STORAGE_KEYS,
    ensure_directory,
    files_awaited,
    json_object,
)
from translatable import filled, listed, size_words

# What the collector noted of the drives, on the system drive (runtime known_drives.rs, broken_drive.rs).
NOTES = Path('/var/lib/nekoserver-drives')
KNOWN, LOST = 'known.json', 'lost.json'
GIB = 1024**3
PLACES = ('media',)  # beside the Extra drives; the apps drive holds this program

NOT_IN_SETTINGS = 'That drive is not in your settings any more.'
APPS_DRIVE = 'NekoServer itself runs from the Apps drive, so it cannot replace that drive from here.'
IN_THE_BOX = (
    'This drive is in your network storage box. NekoServer cannot erase or replace it from here. Check the box.'
)
SYSTEM_FOLDER = 'This is a folder of the drive Linux runs from, so there is no drive to replace.'
TICK_FIRST = 'First tick that the old drive is broken or lost for good.'
IT_ANSWERS = (
    'Your server can see {drive} now, so it is not lost. Check its cable, then restart your server. If you want to replace '
    'a drive that still works, move its files to another drive first.'
)
APPS_ON_IT = (
    '{apps} kept their settings on this drive, and NekoServer cannot bring those back from here. Run setup on your '
    'server to replace this drive: sudo bash install.sh'
)
NOT_ENCRYPTED = (
    'The lost drive was encrypted, and the new one will not be. Tick that this is all right, then try again.'
)
THE_LOST_ONE = 'That disk is the drive you said is lost. NekoServer changes nothing on it. Choose another disk.'
UNREADABLE = 'NekoServer cannot read the backup chosen for {kind}: {why}'
CONNECT_FIRST = 'Connect the drive with that backup, or choose to restore these files later. Then try again.'
READY = '{drive} is new and ready to use: {model}, {size}.'
FILES_NEXT = 'Your files come back next. This page shows how far they are.'


# ---- what is lost ----------------------------------------------------------------------------------


def setting_key(place):
    return STORAGE_KEYS.get(place, place)


def lost_record(job):
    """The settings' record of the drive the request says is lost, once it may be replaced from here."""
    from neko_common import extra_drives

    place = job.request['place']
    if place not in PLACES and place not in extra_drives(job.config):
        raise refused(APPS_DRIVE if place == 'ssd' else NOT_IN_SETTINGS)
    record = (job.config.get('storage') or {}).get(setting_key(place)) or {}
    if not record.get('uuid') or record['uuid'] != job.request.get('uuid'):
        raise refused(NOT_IN_SETTINGS)
    if record.get('network'):
        raise refused(IN_THE_BOX)
    if record.get('folder'):
        raise refused(SYSTEM_FOLDER)
    if job.request.get('gone_ok') is not True:
        raise refused(TICK_FIRST)
    if connected(job.config, place, record['uuid']):
        raise refused(filled(IT_ANSWERS, drive=jobs.place_words(place)), jobs.LOOK_AGAIN)
    return record


def refused(words, advice=None):
    return jobs.Stop(words + jobs.AND_NOTHING_CHANGED, advice)


def connected(config, place, uuid):
    """Whether the drive answers: its filesystem is open in its place on a device that is there, or
    its ID is on any connected disk."""
    if jobs.away(config, place) is None and not jobs.left_behind(config, place):
        return True
    return any(row.get('uuid') == uuid for row, _ in jobs.walk(jobs.world_now(config)['lsblk']))


def apps_on(config, place):
    import placement
    from neko_common import APPS

    return [APPS[app][0] for app, drive in sorted(placement.apps_elsewhere(config).items()) if drive == place]


def noted(place, uuid, folder=None):
    """What the collector noted of this drive while it was there (known_drives.rs); {} without a note
    of this very drive."""
    drives = json_object((folder or NOTES) / KNOWN).get('drives')
    found = drives.get(setting_key(place)) if isinstance(drives, dict) else None
    return found if isinstance(found, dict) and found.get('uuid') == uuid else {}


def noted_sizes(place, uuid, folder=None):
    """{kind: the bytes it had when it was last measured}, noted when the drive went (broken_drive.rs)."""
    rows = json_object((folder or NOTES) / LOST).get('drives')
    for row in rows if isinstance(rows, list) else []:
        if row.get('id') == setting_key(place) and row.get('uuid') == uuid:
            return {k.get('kind'): int(k.get('bytes') or 0) for k in row.get('kinds') or [] if not k.get('made')}
    return {}


# ---- the new disk ------------------------------------------------------------------------------------


def smallest(place):
    """The smallest disk that can take this place: setup's own minimum for the media drive."""
    from modules import storage

    if place == 'media':
        return int(storage.sizes('media_hdd')[0] * GIB * storage.OVERHEAD)
    return jobs.FACTS['min_bytes']


def disk_for(size):
    """The smallest disk whose new filesystem holds `size` bytes and still has free what a restore
    must leave (neko_common.room_to_keep: 5% of it at least)."""
    from modules import storage

    room = max(size + neko_common.LEAST_KEPT_FREE, size / (1 - neko_common.SHARE_KEPT_FREE))
    return int(room * storage.OVERHEAD) if size else 0


def new_disk(job, minimum):
    """The disk the page showed, as it is now, once it may be the new drive."""
    disk = jobs.chosen_disk(job, minimum)
    if not jobs.same_words(job.request.get('confirm', ''), jobs.confirm_words(disk)):
        raise jobs.Stop(
            'The words you typed do not match the disk.' + jobs.AND_NOTHING_ERASED,
            f'Type exactly: {jobs.confirm_words(disk)}',
        )
    before = noted(job.request['place'], job.request['uuid'])
    if any(old.get('serial') and old['serial'] == disk['serial'] for old in before.get('disks') or []):
        raise refused(THE_LOST_ONE)
    jobs.may_be_erased(job, disk)
    return disk


# ---- what comes back ----------------------------------------------------------------------------------


def lines_and_size(job, place):
    """(the lines of restoring.json for the kinds on the lost drive that have or may have a backup, the
    bytes they need on the new one)."""
    sizes = noted_sizes(place, job.request['uuid'])
    copies = job.request.get('copies') or {}
    lines, size = [], 0
    for kind in jobs.KINDS:
        if kind == 'backups' or jobs.place_of(job.config, kind) != place or not lost_files.in_use(job.config, kind):
            continue
        copy = copies.get(kind)
        if copy or lost_files.may_have_copy(job.config, kind):
            lines.append(restoring_list.new_line(kind, copy))
            size += size_of(job, kind, copy, sizes)
    return lines, size


def size_of(job, kind, copy, sizes):
    """The bytes of `kind` that come back: measured in the backup when it can be read now, else what
    was on the lost drive."""
    before = sizes.get(kind, 0)
    if not copy or copy['on'] == lost_files.ON_NEST:
        return before
    try:
        return lost_files.measured(job.config, kind, copy)[1]
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        why = filled(UNREADABLE, kind=jobs.KIND_NAMES[kind], why=str(error))
        raise refused(why, CONNECT_FIRST) from error


# ---- the job ---------------------------------------------------------------------------------------------


def first_checks(job):
    """What must hold before a stopped move is ended for this job: the drive is lost, and the disk is
    the one the person chose."""
    lost_record(job)
    new_disk(job, smallest(job.request['place']))


def replace_lost(job):
    """See the top of this file."""
    place = job.request['place']
    record = lost_record(job)
    apps = apps_on(job.config, place)
    if apps:
        raise refused(filled(APPS_ON_IT, apps=listed(apps)))
    if noted(place, record['uuid']).get('encrypted') and job.request.get('plain_ok') is not True:
        raise refused(NOT_ENCRYPTED)
    lines, size = lines_and_size(job, place)
    needed = max(smallest(place), disk_for(size))
    disk = new_disk(job, needed)
    plan = {
        'place': place,
        'old': record['uuid'],
        'disks': [
            {'model': d.get('model'), 'serial': d.get('serial')}
            for d in noted(place, record['uuid']).get('disks') or []
        ],
        'lines': lines,
        'model': disk['model'],
        'size': disk['size_bytes'],
    }
    jobs.let_go_of_dead_mounts(job, [place])
    committed(job, plan, *new_filesystem(job, disk, plan, needed))
    return ready(job)


def new_filesystem(job, disk, plan, needed):
    """(UUID, type) of the filesystem of the new drive: the empty one that is there, or a new one."""
    there = jobs.taken_over(disk)
    if there and disk_contents.empty_linux_filesystem(there):
        return there['uuid'], there['fstype']
    job.progress('erase')

    def tell(fields):
        job.journal(fields['phase'], False, replacing=plan, erased=fields)
        job.progress(fields['phase'])

    asked, label = job.request['disk'], f'neko-{plan["place"]}'
    jobs.erase(
        asked['by_id'],
        asked['serial'],
        asked['size_bytes'],
        label=label,
        config=job.config,
        minimum_bytes=needed,
        journal=tell,
    )
    return job.undo()['erased']['uuid'], jobs.NEW_FILESYSTEM


def committed(job, plan, uuid, fstype):
    """The commit point: the settings name the new drive in the lost one's place, and the lost one as
    replaced. What was only true of the old filesystem (its subvolume, say) goes."""
    key = setting_key(plan['place'])
    new = {'uuid': uuid, 'fstype': fstype}
    before = job.config['storage'][key]
    new |= {name: before[name] for name in ('added', 'previous_drive') if name in before}
    gone = {'place': plan['place'], 'disks': plan['disks'], 'at': time.time(), 'by': new}
    change = [['storage', key, new], [REPLACED_DRIVES, plan['old'], gone]]
    job.commit('mount', change, replacing=plan)


def after_a_cut(job, saved):
    """An erase cut off after the filesystem was made with the ID the journal holds: the drive takes
    its place after all. Never erased again. False when it was not made."""
    undo = saved.get('undo') or {}
    erased = undo.get('erased') or {}
    if erased.get('phase') != 'format' or not jobs.uuid_there(erased.get('uuid')):
        return False
    committed(job, undo['replacing'], erased['uuid'], jobs.NEW_FILESYSTEM)
    return True


def ready(job):
    """The rest after the commit point, which can be done again after a power cut: the list of what
    comes back, before setup runs; the lost drive forgotten; setup, which opens the new drive."""
    plan = job.undo()['replacing']
    place = plan['place']
    restoring_list.begin(job.id, place, plan['lines'], job.state)
    forget(job, place)
    close_nextcloud(job)
    media_folders_again(job, place)
    job.progress('mount')
    set_up(job, place)
    words = filled(
        READY, drive=jobs.place_words(place), model=plan['model'] or 'the disk', size=size_words(plan['size'])
    )
    return f'{words} {FILES_NEXT}' if restoring_list.next_kinds(job.state) else words


def set_up(job, place):
    """Setup run again. A step that fails and does not use the drives themselves (Immich waits for
    its photos, say) does not stop the restore: setup runs once more after it."""
    try:
        jobs.setup_again(job)
    except RuntimeError as error:
        quote = jobs.Quoted(error)
        if jobs.refused_place(job, None) or not os.path.ismount(jobs.root_of(job.config, place)):
            raise RuntimeError(quote.unpromised) from error
        job.out(f'Setup said that a step which does not use the drive failed: {quote}')


def close_nextcloud(job):
    """Nextcloud, when Docker runs it now, is closed before setup starts (setup's Docker step closes
    it when Docker did not run)."""
    from modules import nextcloud

    definition = Path(job.config['data_mount']) / nextcloud.DEFINITION / nextcloud.COMPOSE_FILE
    if not files_awaited('cloud', restoring_list.path_in(job.state)) or not definition.is_file():
        return
    try:
        jobs.run(['systemctl', 'is-active', '--quiet', 'docker.service'], timeout=30)
    except RuntimeError:
        return
    nextcloud.containers_removed(job.config)


def media_folders_again(job, place):
    """The folders the Media folders page made on the lost drive, made again, empty, on the new one:
    they are still connected. Before setup opens the drive, so its steps find them."""
    import existing_media

    root = jobs.root_of(job.config, place)
    made = [Path(entry['path']) for entry in existing_media.extras(job.config) if entry.get('made') == place]
    record = job.config['storage'][setting_key(place)]
    if not made or os.path.ismount(root):
        return
    device = f'/dev/disk/by-uuid/{record["uuid"]}'
    with disk_contents.opened(device, record['fstype'], options='rw') as top:
        for folder in made if top else ():
            inside = top / folder.relative_to(root)
            ensure_directory(inside.parent, 0o755)
            ensure_directory(inside, 0o2775, *existing_media.app_user(job.config))


def forget(job, place):
    """Work that waited for the lost drive, its old copies and what was set aside on it: dropped. A new
    disk with its name must never get them."""
    root = jobs.root_of(job.config, place)

    def on_it(path):
        return root in Path(str(path)).parents

    jobs.drop_waiting(job.state, place)
    jobs.kept_save(job.state, [entry for entry in jobs.kept_entries(job.state) if not on_it(entry.get('path'))])
    for path in jobs.newer_copies(job.state):
        if on_it(path):
            jobs.note_newer(job.state, path, held=False)
    for record in job.state.glob('old-*.json'):
        if on_it((jobs.read_state(record.name, job.state) or {}).get('path')):
            record.unlink()
    looked = jobs.read_state(jobs.LOOK, job.state)
    if looked:
        copies = [copy for copy in looked.get('old_copies') or [] if copy.get('place') != place]
        jobs.write_state(jobs.LOOK, {**looked, 'old_copies': copies}, job.state)
