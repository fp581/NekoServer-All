"""Immich upstream Compose deployment and additive photo archive configuration."""

import immich_copies
from translatable import counted, filled, listed, technical
from neko_common import APP_STOP_SECONDS, SHARED, checked_run, compose_image_override, compose_up, fetch, findmnt
import os, re, secrets, stat, subprocess, urllib.request, json, shutil
from pathlib import Path
from neko_common import (
    DATABASE_FOLDER_MODE,
    photo_library,
    safe_path,
    relative_path,
    atomic_write,
    ensure_directory,
    made_whole,
    verify_storage,
    host_timezone,
    immich_wanted,
)

DEPENDENCIES = ['docker', 'account_credentials']  # Immich's login is chosen before it first starts
DESCRIPTION = 'Install Immich: photos and videos from your phones'
IMMICH_COMPOSE = 'https://github.com/immich-app/immich/releases/download/{version}/docker-compose.yml'
IMMICH_MAJOR = SHARED['immich_major']['supported']
OLDEST_IMMICH_MAJOR = SHARED['immich_major']['oldest']
CACHE = SHARED['immich_cache']
ROOT_UID = 0  # setup files must belong to root (tests run as a normal user)


OPEN_THE_DRIVES = 'Check that the drive is connected, then run setup again: its drives step opens it.'


def checked_mount(target):
    target = Path(target)
    if not target.is_dir() or target.is_symlink():
        raise RuntimeError(f'The folder {target}, where a drive opens, is not there or is a link. {OPEN_THE_DRIVES}')
    if findmnt('TARGET', target) != str(target):
        raise RuntimeError(f'The drive for {target} is not open, so this part of setup stops here. {OPEN_THE_DRIVES}')
    return findmnt('SOURCE', target)


def version_ok(value):
    return bool(re.fullmatch(r'v\d+\.\d+\.\d+', value, re.ASCII))


def numbers(tag):
    """A release's numbers: v4.0.1 is (4, 0, 1)."""
    return tuple(map(int, tag[1:].split('.')))


def major(tag):
    return numbers(tag)[0]


def is_fix_release(tag):
    """Whether problems found in the release before it were fixed: v4.0.1 is one, v4.0.0 and v4.1.0 are not."""
    return numbers(tag)[2] > 0


def immich_api(path, opener):
    """GitHub's JSON answer about Immich's releases, or None when the answer is no JSON
    (a proxy's web page, say, or one cut off)."""
    answer = fetch(
        'https://api.github.com/repos/immich-app/immich/' + path,
        'Finding the current Immich release',
        100000,
        20,
        opener,
        {'Accept': 'application/vnd.github+json'},
    )
    try:
        return json.loads(answer)
    except ValueError:
        return None


NO_RELEASE = 'Setup could not find out which Immich release to install, because GitHub gave no usable answer. Run setup again later.'


def newest_fix_release(wanted_major, opener):
    """The newest fix release of an Immich major, from Immich's tags, or None while it has none."""
    refs = immich_api(f'git/matching-refs/tags/v{wanted_major}.', opener)
    if not isinstance(refs, list):
        return None
    tags = [r.get('ref', '').removeprefix('refs/tags/') for r in refs if isinstance(r, dict)]
    fixes = [t for t in tags if version_ok(t) and major(t) == wanted_major and is_fix_release(t)]
    return max(fixes, key=numbers, default=None)


def latest_release(opener):
    """The tag GitHub names as Immich's latest release: never a draft or a test version."""
    data = immich_api('releases/latest', opener)
    stable = isinstance(data, dict) and data.get('draft') is not True and data.get('prerelease') is not True
    tag = data.get('tag_name') if stable else None
    if not isinstance(tag, str) or not version_ok(tag):
        raise RuntimeError(NO_RELEASE)
    return tag


# Immich's latest release, which setup does not install, and the one it installs instead.
NEWER_MAJOR_OUT = (
    'Immich {latest} is out, but this NekoServer release supports Immich {supported}, so setup installs {chosen}. A later '
    'NekoServer release brings Immich {newer}.'
)
WAITS_FOR_FIXES = 'Immich {latest} is out, but it has no fix release yet, so setup installs {chosen} instead.'


def resolve_immich_version(value, opener=urllib.request.urlopen, log=print):
    """The release a new install sets up, found once (the installed compose/.env stays
    pinned on reruns): the newest fix release of the newest Immich major NekoServer supports
    (shared.json "immich_major"), or of the major before while that one has none."""
    if value and value != 'auto':
        if not version_ok(value):
            raise RuntimeError(
                '"immich_version" under "photos" in my-config.json must be "auto" or a release such as v2.0.1. Setup stops '
                'until it is fixed.'
            )
        if major(value) > IMMICH_MAJOR:
            raise RuntimeError(
                f'my-config.json asks for Immich {major(value)} ("immich_version": "{value}"), which this NekoServer '
                f'release does not support yet. Put "auto" there to install the newest Immich {IMMICH_MAJOR}, then run setup '
                'again.'
            )
        return value
    latest = latest_release(opener)
    if major(latest) == IMMICH_MAJOR and is_fix_release(latest):
        return latest
    majors = range(IMMICH_MAJOR, OLDEST_IMMICH_MAJOR - 1, -1)
    chosen = next(filter(None, (newest_fix_release(m, opener) for m in majors)), None)
    if chosen is None:
        raise RuntimeError(NO_RELEASE)
    if major(latest) > IMMICH_MAJOR:
        log(filled(NEWER_MAJOR_OUT, latest=latest, supported=IMMICH_MAJOR, chosen=chosen, newer=major(latest)))
    elif numbers(latest) > numbers(chosen):
        log(filled(WAITS_FOR_FIXES, latest=latest, chosen=chosen))
    return chosen


def has_files(folder):
    """True if folder exists and holds anything (an initialised database, say)."""
    try:
        return any(Path(folder).iterdir())
    except FileNotFoundError:
        return False


# Immich's own folders in its upload location. Once its database knows one, Immich checks
# the empty `.immich` file in it at every start and stops when it is gone
# (docs.immich.app/administration/system-integrity).
IMMICH_FOLDERS = ('upload', 'library', 'thumbs', 'encoded-video', 'profile', 'backups')
MARKER = '.immich'
UPLOAD_KEY = 'UPLOAD_LOCATION='  # Immich's .env line naming its photos' folder
# Immich reads its markers as root (its server runs as root in its container: setup's Compose
# check, maintenance.rs immich_binds_ok, refuses a `user`), so the owner alone may read the
# empty file; others get nothing.
MARKER_MODE = 0o600


def immich_folders_back(upload, db, log):
    """Immich's folders that a new drive lacks, made again. After a dead HDD with
    the photos on it, the database on the SSD still knows every folder, but a photo restore
    brings back only `upload` and `library`: Immich then never starts. Each missing folder
    is made empty, with its marker, owned and with the mode of the first of Immich's folders
    that is there (`upload` first); a missing marker in a folder that is there is made too.
    Nothing that exists is changed. Only for this Immich: its database has files and some of
    its folders are there (a new Immich makes its own; a drive that is not mounted has
    none). Returns what was made."""
    upload = safe_path(upload)
    if not has_files(db):
        return []
    there = [upload / name for name in IMMICH_FOLDERS if (upload / name).is_dir() and not (upload / name).is_symlink()]
    if not there:
        return []
    like = there[0].stat()
    made = []
    for name in IMMICH_FOLDERS:
        folder = upload / name
        if folder.is_symlink():
            continue  # never followed, and left as it is
        if not folder.exists():
            made_whole(folder, stat.S_IMODE(like.st_mode), like.st_uid, like.st_gid)
            made.append(name)
        marker = folder / MARKER
        if folder.is_dir() and not marker.exists() and not marker.is_symlink():
            handle = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, MARKER_MODE)
            try:
                os.fchown(handle, like.st_uid, like.st_gid)
                os.fchmod(handle, MARKER_MODE)
            finally:
                os.close(handle)
            if name not in made:
                made.append(f'{name}/{MARKER}')
    if made:
        log(
            filled(
                'Immich: these folders were missing in {upload}, and setup made them again, empty: {folders}. Immich needs '
                'them to start. It makes the thumbnails and converted videos again by itself.',
                upload=technical(str(upload)),
                folders=listed([technical(folder) for folder in made]),
            )
        )
    return made


def env_value(content, key):
    return next((line.split('=', 1)[1] for line in content.splitlines() if line.startswith(key + '=')), '')


def checked_env(env, upload, db):
    """Contents of an existing Immich .env after checking it is private and points at this layout."""
    if env.stat().st_uid != ROOT_UID or env.stat().st_mode & 0o077:
        raise RuntimeError(
            filled(
                "Immich's file with its passwords, {file}, can be read or changed by other accounts, so this part of setup stops here. "
                'Close it with  sudo chown root:root {file} && sudo chmod 600 {file} , then run setup again.',
                file=technical(str(env)),
            )
        )
    content = env.read_text()
    required = (UPLOAD_KEY + str(upload), 'DB_DATA_LOCATION=' + str(db))
    if any(r not in content.splitlines() for r in required):
        raise RuntimeError(
            f'Immich on this server keeps its photos or its database in other folders than my-config.json names (see '
            f'{env}). This part of setup stops here, because Immich would start with empty folders. Put the folders Immich uses back in '
            'my-config.json, then run setup again. To move the photos, see "Where each app keeps your files" in STORAGE.md.'
        )
    return content


def follow_drives_move(env, upload, cfg, log):
    """The photos moved from the Drives page (storage_jobs.moved_here): Immich's .env
    still names the folder they left, and setup run again for that move writes the new one
    instead of refusing. Only that line, only from exactly that folder, only in a
    .env checked_env takes; anything else is still refused there. True when written."""
    import storage_jobs

    moved = storage_jobs.moved_here(cfg, 'photos')
    if not moved or env.is_symlink() or not env.is_file() or not Path(upload).is_relative_to(moved[1]):
        return False
    if env.stat().st_uid != ROOT_UID or env.stat().st_mode & 0o077:
        return False
    lines = env.read_text().splitlines()
    old = UPLOAD_KEY + str(moved[0] / Path(upload).relative_to(moved[1]))
    if old not in lines:
        return False
    new = [UPLOAD_KEY + str(upload) if line == old else line for line in lines]
    atomic_write(env, '\n'.join(new) + '\n', 0o600)
    log(f'Immich: its photos are in {upload} now, moved there on the Drives page, and its settings name that folder.')
    return True


def follow_timezone(env, content, zone, log):
    """Immich's time zone (TZ in its .env, which its containers are started with) brought
    to the one the rest of the server uses now. It is written at the first setup, so when
    this PC's zone is set right later (or "timezone" changes in the settings) Immich would
    otherwise keep the old one, which it uses for the time of photos that carry none of
    their own. Only that line is changed; the next
    start (compose up) gives it to the containers. True when it changed."""
    if env_value(content, 'TZ') == zone:
        return False
    lines = [line for line in content.splitlines() if not line.startswith('TZ=')]
    atomic_write(env, '\n'.join([*lines, 'TZ=' + zone]) + '\n', 0o600)
    log(f'Immich: its time zone is now {zone}, the same as the rest of the server.')
    return True


UNKNOWN_FILE = (
    "The settings file that comes with this Immich release is not laid out as NekoServer expects, so setup cannot install "
    'Immich safely and this part of setup stops here. Upgrade NekoServer if a newer release is out, then run setup again. If this comes back, '
    'report it with a bug report.'
)


def localize_manifest(content):
    """Accept only the known 2283 mapping, regardless of YAML quoting style."""
    text = content.decode('utf-8') if isinstance(content, bytes) else content
    pattern = r"(?m)^([ \t]*-[ \t]*)(['\"]?)2283:2283\2[ \t]*$"
    text, count = re.subn(pattern, lambda m: m[1] + m[2] + '127.0.0.1:2283:2283' + m[2], text)
    if count != 1:
        raise RuntimeError(UNKNOWN_FILE)
    return text


def uses_cache(release):
    """Whether this Immich release has a cache folder (shared.json "immich_cache")."""
    return major(release) >= CACHE['since']


def localize_cache(text, release):
    """Immich's cache folder led to the one NekoServer makes for it on the apps drive
    (cache_folder), by the line Immich 4 brings for it. An older release has no such line."""
    pattern = r"(?m)^([ \t]*-[ \t]*)(['\"]?)" + re.escape(CACHE['upstream']) + r'\2[ \t]*$'
    ours = '${' + CACHE['setting'] + '}:' + CACHE['target']
    text, count = re.subn(pattern, lambda m: m[1] + m[2] + ours + m[2], text)
    if count != int(uses_cache(release)):
        raise RuntimeError(UNKNOWN_FILE)
    return text


FOREIGN_CACHE = (
    'The folder {folder} holds files NekoServer did not put there, and Immich needs that place, so this part of setup stops '
    'here. Move the folder somewhere else, then run setup again.'
)


def cache_folder(data):
    return data / CACHE['folder']


def make_cache_folder(data):
    """The cache folder, with the file that says NekoServer made it."""
    folder = safe_path(cache_folder(data))
    marker = folder / CACHE['marker']
    if marker.exists():
        return
    if has_files(folder):
        raise RuntimeError(filled(FOREIGN_CACHE, folder=technical(str(folder))))
    ensure_directory(folder, 0o700)
    atomic_write(marker, 'NekoServer made this folder for files Immich can download again.\n', 0o600)


GPU_DEVICE = Path('/dev/dri')
# Immich's own Compose file is used as downloaded; this addition, read with it everywhere
# (neko_common.compose_image_override, the runtime's update), gives its services the
# settings every other app has: no program in them can gain rights after it starts, and
# those that save files get time to close.
HARDENING = 'security.yaml'
IMMICH_SERVICES = ('immich-server', 'immich-machine-learning', 'redis', 'database')
IMMICH_SAVING_SERVICES = ('immich-server', 'database')


def hardening():
    """The text of Immich's security.yaml."""
    lines = ['services:']
    for service in IMMICH_SERVICES:
        lines += [f'  {service}:', '    security_opt:', '      - no-new-privileges=true']
        if service in IMMICH_SAVING_SERVICES:
            lines.append(f'    stop_grace_period: {APP_STOP_SECONDS}s')
    return '\n'.join(lines) + '\n'


def usable_additions(compose, log=print, gpu=None):
    """Immich's extra Compose files, without the graphics-device one (hardware.yaml, from
    the hardware video step) while this PC has no graphics device: Docker refuses to start a
    container whose device is missing, so Immich would not start at all. It converts video
    in software meanwhile; the hardware video step takes the file out for good."""
    extra = compose_image_override(compose)
    if (GPU_DEVICE if gpu is None else Path(gpu)).is_dir():
        return extra
    kept = []
    for flag, path in zip(extra[::2], extra[1::2]):
        if Path(path).name == 'hardware.yaml':
            log(
                'Immich: this server shows no graphics chip now, so Immich starts without it and converts video more slowly, '
                'on the processor.'
            )
            continue
        kept += [flag, path]
    return kept


ASKS_TOO_MUCH = (
    'This Immich release asks for more access to the server than NekoServer gives Immich, so setup did not start it. Upgrade '
    'NekoServer if a newer release is out, then run setup again. What it asks for: {why}'
)


def checked_model(model, upload, db, config, ask=None):
    """The downloaded Immich release's Compose file, as Docker reads it, before anything
    starts. Checked with the monthly update's own rules, which live once, in the runtime
    (`nekoserver-runtime check-compose`, maintenance.rs valid_model):
    - the four standard services, and no more rights
    - the app's port on this PC only
    - no device but the graphics chip
    - named volumes on Docker's own storage, under Immich's own name, and one that already
      exists only when Compose made it for Immich
    - binds only to the folders NekoServer gave Immich
    Then the snapshot's needs (recovery_tools.validate_model): the folders where Immich
    looks for them, one database it can be restored into."""
    import copy
    import tempfile

    import native_runtime
    import recovery_tools

    with tempfile.TemporaryDirectory(prefix='neko-compose-') as work:
        settings, models = Path(work) / 'settings.json', Path(work) / 'model.json'
        # The drives as the runtime's jobs read them, with the folders setup decided
        # (`paths`): a folder on an Extra drive is only allowed with that drive named in
        # "storage" (so films moved to an Extra drive are accepted).
        settings.write_text(json.dumps(native_runtime.storage_config(config)))
        models.write_text(json.dumps(model))
        args = ['check-compose', '--config', str(settings), '--app', 'immich', '--model', str(models)]
        code, said = (ask or native_runtime.ask_runtime)(Path(__file__).resolve().parents[1], config, args)
    if code != 0:
        raise RuntimeError(filled(ASKS_TOO_MUCH, why=technical(said.splitlines()[-1] if said else f'exit {code}')))
    model = copy.deepcopy(model)
    # The graphics chip, which the runtime's check allows, is no part of the snapshot.
    for service in (model.get('services') or {}).values():
        if isinstance(service, dict):
            service.pop('devices', None)
    try:
        recovery_tools.validate_model(model, upload, db)
    except RuntimeError as exc:
        raise RuntimeError(filled(ASKS_TOO_MUCH, why=technical(exc))) from None


# Immich switched off while some of its containers still run, by their number.
IMMICH_STILL_RUNNING = {
    'one': (
        'Immich is switched off in the settings, but {count} of its containers is still running, so this part of setup stops '
        'here. To see it, run  docker ps , then run setup again.'
    ),
    'other': (
        'Immich is switched off in the settings, but {count} of its containers are still running, so this part of setup stops '
        'here. To see them, run  docker ps , then run setup again.'
    ),
}


def switch_off(ctx, folder, run=subprocess.run, journal=None):
    """Immich switched off after it was set up: its containers are removed (under the
    shared lock, see run()), so it doesn't keep running unwatched, without monitoring,
    backups or monthly updates. Its photos, database and settings stay on the SSD:
    setting deploy_immich back to true brings it back as it was."""
    compose, env = folder / 'compose.yaml', folder / '.env'
    if not compose.is_file():
        ctx.log('Immich: switched off, and not installed.')
        return
    import neko_common

    if (journal or neko_common.MAINTENANCE_JOURNAL).exists():
        # Finishing (or rolling back) that update starts Immich again.
        raise RuntimeError(filled(neko_common.UPDATE_HALF_WAY, app='Immich'))
    project = [
        'docker',
        'compose',
        '-p',
        'neko-immich',
        '-f',
        str(compose),
        *(['--env-file', str(env)] if env.is_file() else []),
    ]
    result = run([*project, 'down', '--timeout', '60'], check=False, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(
            filled(
                'Setup could not stop Immich, so it is not switched off. Run setup again. If this comes back, a helper needs '
                'what Docker said: {said}',
                said=technical((result.stderr or '').strip()[-500:]),
            )
        )
    left = run(
        ['docker', 'ps', '-q', '--filter', 'label=com.docker.compose.project=neko-immich'],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.split()
    if left:
        raise RuntimeError(counted(len(left), IMMICH_STILL_RUNNING))
    if not neko_common.media_group(ctx.config, 'photos') and ctx.config.get('photos', {}).get('deploy_immich') is True:
        # As every other app says it (media.LEFT_OUT): the Photos switch alone brings it back.
        ctx.log(IMMICH_LEFT_OUT)
    else:
        ctx.log(
            'Immich is switched off and stopped. Its photos, database and settings stay where they are. To bring it back, '
            'set "deploy_immich" to true under "photos" in my-config.json and run setup again.'
        )


# What the log says when Immich is stopped because Photos was switched off.
IMMICH_LEFT_OUT = (
    'Immich is stopped, because Photos is switched off. Its photos, database and settings stay where they are. To start it '
    "again, run  sudo bash install.sh  and switch Photos on again on setup's first page."
)


def start_cut_off_setup_again(ctx, compose, db):
    """Setup stopped between Immich's two files (old releases wrote compose.yaml first).
    Without a database there is nothing the missing .env could unlock, so this step
    starts again; with one, its password is unknown and a person must look."""
    if has_files(db):
        raise RuntimeError(
            f'Immich has a database in {db}, but its settings file (.env), with the password of that database, is missing, '
            'so this part of setup stops here and leaves everything as it is. The monthly snapshots hold a copy of that file: run  sudo '
            'bash install.sh --recover  and choose the settings and databases of every app.'
        )
    ctx.log('Immich: an earlier setup stopped half way. Setup finishes it now.')
    compose.unlink()


# The version comes from a copy of Immich's database (version_of_copy).
VERSION_OF_COPY = (
    'Immich: setup installs {version}, the version that made your newest Immich database copy ({day}), so that you can '
    'restore that copy. To choose another version, set "immich_version" under "photos" in my-config.json before setup '
    'installs Immich.'
)


def version_of_copy(ctx, wanted):
    """On a rebuilt server, the version of the newest copy of Immich's database, said; else
    None. A version in the settings is the person's own (setup never writes one), and wins."""
    if wanted != 'auto':
        return None
    found = immich_copies.newest(ctx.config, lambda v: version_ok(v) and major(v) <= IMMICH_MAJOR)
    if found is None:
        return None
    version, made = found
    ctx.log(filled(VERSION_OF_COPY, version=version, day=made.date().isoformat()))
    return version


def immich_release(ctx, env, wanted, places):
    """The Immich release to set up: the one an interrupted setup wrote in `env` already
    (.env is written first and compose.yaml last: its version and database password are
    kept), else the one a copy of its database needs (version_of_copy), else the one
    `wanted` names. `places`: (the upload folder, the database's)."""
    if not env.exists():
        ver = version_of_copy(ctx, wanted) or resolve_immich_version(wanted, log=ctx.log)
        ctx.log(f'Installing Immich {ver}.')
        return ver
    upload, db = places
    ver = env_value(checked_env(env, upload, db), 'IMMICH_VERSION')
    if not version_ok(ver):
        raise RuntimeError(
            f"Immich's settings file, {env}, does not say which release of Immich it is for, so this part of setup stops here. Add the line "
            'IMMICH_VERSION=v2.0.1 with the release you use, then run setup again.'
        )
    ctx.log(f'Immich: an earlier setup stopped half way. Setup finishes it now, with Immich {ver}.')
    return ver


def write_immich_files(cfg, ver, files, folders):
    """Immich's folders made and its two files written: the upstream compose file of
    release `ver`, unmodified but for its port (localize_manifest) and its cache folder
    (localize_cache), and its .env (kept when there is one). `files`: (their folder,
    compose.yaml, .env); `folders`: (the database's, the upload library, the archive, the
    inbox)."""
    data = Path(cfg['data_mount'])
    compose_dir, compose, env = files
    db, upload, archive, inbox = folders
    # Network is required to obtain an upstream version-compatible manifest.
    content = fetch(IMMICH_COMPOSE.format(version=ver), f'Downloading Immich {ver}\'s compose file', 200000)
    if b'immich-server' not in content or b'DB_DATA_LOCATION' not in content:
        raise RuntimeError(UNKNOWN_FILE)
    verify_storage(cfg)
    # Allow storage and port values from a restricted .env; keep upstream manifest unmodified.
    ensure_directory(data / 'appdata', 0o755)
    ensure_directory(data / 'appdata/immich', 0o700)
    ensure_directory(compose_dir, 0o700)
    ensure_directory(db, DATABASE_FOLDER_MODE)
    for target in (upload, archive, inbox):
        ensure_directory(target, 0o755)
    # The upstream file binds 2283 to all host IPs; localize it explicitly.
    text = localize_cache(localize_manifest(content), ver)
    if uses_cache(ver):
        make_cache_folder(data)
    if not env.exists():
        cache = cache_folder(data) if uses_cache(ver) else None
        atomic_write(env, new_env((upload, db, cache), ver, host_timezone(cfg)), 0o600)
    # Written last: a compose.yaml means this step finished writing its settings.
    atomic_write(compose, text, 0o640)


def new_env(folders, ver, timezone):
    """Immich's .env for a new install: its `folders` (the upload library, the database, the
    cache or None for a release without one), its release, a new database password."""
    upload, db, cache = folders
    return (
        UPLOAD_KEY
        + str(upload)
        + '\nDB_DATA_LOCATION='
        + str(db)
        + (f"\n{CACHE['setting']}={cache}" if cache else '')
        + '\nIMMICH_VERSION='
        + ver
        + '\nDB_PASSWORD='
        + secrets.token_hex(24)
        + '\nDB_USERNAME=postgres\nDB_DATABASE_NAME=immich\nTZ='
        + timezone
        + '\n'
    )


def _run(ctx):
    cfg = ctx.config
    opts = cfg.get('photos', {})
    if not ctx.apply:
        ctx.log('This run only looked: Immich was not changed.')
        return
    if not immich_wanted(cfg):
        return switch_off(ctx, Path(cfg['data_mount']) / 'compose' / 'immich')
    data = Path(cfg['data_mount'])
    media = Path(cfg['media_mount'])
    if data == media or checked_mount(data) == checked_mount(media):
        raise RuntimeError(
            f'The apps drive and the media drive are open as one and the same ({data} and {media}), so this part of setup '
            'stops here. Check that both are connected, then run setup again.'
        )
    verify_storage(cfg)
    ver = opts.get('immich_version', 'auto')
    bind = opts.get('bind_ip', '127.0.0.1')
    if bind != '127.0.0.1':
        raise RuntimeError(
            '"bind_ip" under "photos" in my-config.json must be 127.0.0.1. Setup stops until it is fixed. (Your phones reach '
            'Immich through the secure addresses NekoServer makes.)'
        )
    if not shutil.which('docker'):
        raise RuntimeError(
            'Docker, which runs the apps, is not installed. Run setup again: its Docker step installs it.'
        )
    subprocess.run(['docker', 'info'], check=True, stdout=subprocess.DEVNULL, timeout=120)
    compose_dir = data / 'compose' / 'immich'
    db = data / 'appdata' / 'immich' / 'postgres'
    # Where setup put the photos: the SSD, or the media drive ("locations").
    upload = photo_library(cfg)
    archive = media / relative_path(opts.get('archive_dir', 'photos/archive'))
    inbox = media / relative_path(opts.get('inbox_dir', 'photos/inbox'))
    for target in (compose_dir, db, upload, archive, inbox):
        safe_path(target)
    compose = safe_path(compose_dir / 'compose.yaml')
    env = safe_path(compose_dir / '.env')
    follow_drives_move(env, upload, cfg, ctx.log)
    if compose.exists() and not env.exists():
        start_cut_off_setup_again(ctx, compose, db)
    if not compose.exists():
        ver = immich_release(ctx, env, ver, (upload, db))
        write_immich_files(cfg, ver, (compose_dir, compose, env), (db, upload, archive, inbox))
    else:
        follow_timezone(env, checked_env(env, upload, db), host_timezone(cfg), ctx.log)
    ensure_directory(db, DATABASE_FOLDER_MODE)
    for target in (upload, archive, inbox):
        ensure_directory(target, 0o755)
    verify_storage(cfg)
    immich_folders_back(upload, db, ctx.log)
    atomic_write(compose_dir / HARDENING, hardening(), 0o600)
    base = [
        'docker',
        'compose',
        '-p',
        'neko-immich',
        '-f',
        str(compose),
        '--env-file',
        str(env),
        *usable_additions(compose, ctx.log),
    ]
    shown = checked_run([*base, 'config', '--format', 'json'], 60, 'Immich (docker compose config)')
    checked_model(json.loads(shown.stdout), upload, db, cfg)
    compose_up(base, 'Immich', ctx.log, 1200)
    ctx.log(
        f'Immich is running. It keeps your photos in {upload}. A weekly copy of them goes to {archive}, a separate folder: a '
        'photo deleted in Immich stays in that copy.'
    )


def run(context):
    from recovery_tools import guarded

    return guarded(context, _run)
