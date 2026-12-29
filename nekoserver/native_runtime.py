"""Verify the native runtime built for this release (by install.sh on this PC, or the
static release build) and deploy it without compiling as root."""

from translatable import filled, listed, technical
import hashlib, json, os, platform, re, subprocess, sys, time
from pathlib import Path
import selinux_policy
from neko_common import (
    without_stop,
    RECOVERY,
    SHARED,
    SYSTEMD_UNITS,
    VERSION,
    atomic_json,
    atomic_write,
    fetch,
    photo_schedule,
    release_rank,
    safe_path,
)

TARGET = 'x86_64-unknown-linux-musl'  # the static release build
TARGETS = (TARGET, 'x86_64-unknown-linux-gnu')  # ... or this PC's own, as install.sh builds it
NAME = 'nekoserver-runtime'
SOURCES = ('Cargo.toml', 'Cargo.lock', 'build.py', 'src/shared.json')


# The record of the runtime's build next to its sources (build.py writes it).
BUILD_RECORD = 'build.json'


def expected_sources(root):
    # Every Rust source, those in folders of their own too (src/cardset/).
    return {*SOURCES, *[str(p.relative_to(root)) for p in (root / 'src').rglob('*.rs')]}


def runs_here(binary, run=subprocess.run):
    """The runtime starts on this system and names this release. A copy built on another
    Linux (kept on the SSD through a reinstall) may not: it is built again then."""
    try:
        result = run([str(binary), '--version'], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip().endswith(' ' + VERSION)


def build_needed(project, run=subprocess.run):
    """True when the release folder has no runtime yet, one built from other sources than
    these, one its record does not describe (a build cut off before its record was
    written), or one that does not run here (install.sh then builds it)."""
    root = Path(project) / 'runtime'
    try:
        manifest = json.loads((root / BUILD_RECORD).read_text())
        hashes = manifest.get('source_sha256', {})
        if not (root / 'bin' / NAME).is_file() or set(hashes) != expected_sources(root):
            return True
        if hashlib.sha256((root / 'bin' / NAME).read_bytes()).hexdigest() != manifest.get('binary_sha256'):
            return True
        if any(hashlib.sha256((root / rel).read_bytes()).hexdigest() != hashes[rel] for rel in hashes):
            return True
        return not runs_here(root / 'bin' / NAME, run)
    except (OSError, ValueError, AttributeError):
        return True


# ---- The runtime the release build made, downloaded instead of compiled ----------------
# Each published release carries the static runtime CI built from its tag, with its build
# record (.github/workflows/release-files.yml). Compiling it here takes most of an
# upgrade's 13 minutes; the download takes seconds. It is used only when its record says
# it was built from exactly the sources in this folder (each file's checksum), for this
# release and as the static build, and the binary is the one the record describes and
# runs here. Anything else, or no download, and it is compiled here as before. The
# trust is the same as for the release's own files: both come from the project's GitHub.
# A folder the install file unpacked also holds the checksum of the one program that was
# released with it (release/build_installer.py): no other download is used there. A git
# clone and an upgrade's download have no such file.
PINNED_BUILD = 'release-build.sha256'
RELEASE_DOWNLOAD = 'https://github.com/fp581/NekoServer-All/releases/download/v{version}/{name}'
RELEASE_BINARY = 'nekoserver-runtime-x86_64-linux-musl'
RELEASE_RECORD = RELEASE_BINARY + '.build.json'
LARGEST_RUNTIME = 100 * 1024 * 1024
LARGEST_RECORD = 64 * 1024


def record_problem(root, record):
    """Why the release build's record is not of this folder's runtime, or None when it
    is: the static build of this release, from these very sources. Asked before the
    program is downloaded: a folder with other sources (a checkout with changes of its
    own) fetched tens of MB only to throw them away."""
    if not isinstance(record, dict):
        return 'its record of how it was built cannot be read'
    if record.get('version') != VERSION:
        return f'it was built for {record.get("version")}, not {VERSION}'
    if record.get('target') != TARGET or record.get('static') is not True:
        return 'it is another kind of build than a release has'
    hashes = record.get('source_sha256')
    if not isinstance(hashes, dict) or set(hashes) != expected_sources(root):
        return 'it was built from other files than this folder has'
    for rel in sorted(hashes):
        if hashlib.sha256((root / rel).read_bytes()).hexdigest() != hashes[rel]:
            return f'it was built from another {rel} than this folder has'
    return None


def pinned_checksum(root):
    """The checksum of the program released with this folder's files, None when the folder
    names none. A file that names none that can be read gives one nothing matches."""
    path = root / PINNED_BUILD
    return path.read_text(errors='replace').partition(' ')[0] if path.exists() else None


def binary_problem(root, record, blob):
    """Why the downloaded program is not the one its record describes, or not the one this
    folder names (pinned_checksum), or None."""
    checksum = hashlib.sha256(blob).hexdigest()
    if checksum != record.get('binary_sha256') or blob[:6] != b'\x7fELF\x02\x01':
        return 'the download is damaged or is another program'
    if pinned_checksum(root) not in (None, checksum):
        return 'the download is not the program that was released with these files'
    return None


def tell_progress(**state):
    """How far an upgrade is, for the dashboard (runtime/build.py writes the same file
    while it compiles); never stops anything when it cannot be written."""
    try:
        atomic_write(Path(SHARED['upgrade_progress']), json.dumps({**state, 'at': time.time()}).encode(), 0o644)
    except (OSError, RuntimeError):
        pass


def take_release_build(project, get=fetch, run=subprocess.run, say=print):
    """Put the release build's runtime and its record in this folder (runtime/bin and
    build.json), when it can be downloaded and passes every check; True then. Otherwise
    says why in one line and changes nothing: install.sh compiles it. False when it is not
    of this folder or this PC, None when it could not be downloaded (the next run tries
    again)."""
    root = Path(project) / 'runtime'
    url = lambda name: RELEASE_DOWNLOAD.format(version=VERSION, name=name)  # noqa: E731
    offline = False
    try:
        record = json.loads(
            get(
                url(RELEASE_RECORD),
                "Downloading the record of NekoServer's background program",
                LARGEST_RECORD,
                timeout=60,
            )
        )
        problem = record_problem(root, record)
        if problem is None:
            blob = get(url(RELEASE_BINARY), "Downloading NekoServer's background program", LARGEST_RUNTIME, timeout=600)
            problem = binary_problem(root, record, blob)
    except (RuntimeError, OSError, ValueError) as exc:
        problem, offline = f'it could not be downloaded. {without_stop(exc)}', True
    if problem is None:
        (root / 'bin').mkdir(exist_ok=True)
        trial = root / 'bin' / ('.' + NAME + '.download')
        atomic_write(trial, blob, 0o755)
        if runs_here(trial, run):
            os.replace(trial, root / 'bin' / NAME)
            # The record last, as build.py writes it: a copy cut off between the two is built again.
            atomic_write(root / BUILD_RECORD, (json.dumps(record, indent=2) + '\n').encode(), 0o644)
            hand_over(root)
            tell_progress(runtime='ready', source='downloaded')
            say(f"NekoServer's background program for {VERSION} is downloaded and checked.")
            return True
        trial.unlink(missing_ok=True)
        problem = 'it does not start on this server'
    say(
        "The ready-made copy of NekoServer's background program is not used, so setup compiles the program here, which takes "
        f'a few minutes. The reason: {without_stop(problem)}.'
    )
    return None if offline else False


def hand_over(root):
    """The downloaded files belong to whoever owns the folder (the person who downloaded
    NekoServer), as a build of their own would: a later build as them can replace them."""
    owner = root.stat()
    for path in (root / 'bin', root / 'bin' / NAME, root / BUILD_RECORD):
        try:
            os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)
        except OSError:
            pass


def backend(config):
    """Scheduled jobs always use the bundled Rust runtime.

    There is no Python fallback: settings that say runtime.backend=python, or have no
    runtime setting, are treated as Rust; rerunning the installer rewrites their units.
    install.sh already requires x86_64, which the bundled runtime supports.
    """
    options = config.get('runtime', {})
    if not isinstance(options, dict):
        raise RuntimeError(
            '"runtime" in my-config.json must be a group of settings, {...}. Setup stops until it is fixed.'
        )
    value = options.get('backend', 'rust')
    if value not in ('rust', 'python'):
        raise RuntimeError('"backend" under "runtime" in my-config.json must be "rust". Setup stops until it is fixed.')
    return 'rust'


# How to get a runtime built from this release's sources: said wherever there is none yet,
# or one built from other sources.
BUILD_IT = 'Run  sudo bash install.sh : it builds the program, then runs setup.'


OTHER_BUILD = (
    "NekoServer's background program was built from other files than this NekoServer folder has, so this part of setup stops here. "
    + BUILD_IT
)


def payload(project, config):
    backend(config)
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise RuntimeError('NekoServer runs only on Linux on a 64-bit PC (x86-64), so setup stops here.')
    root = safe_path(Path(project) / 'runtime')
    if not (root / BUILD_RECORD).is_file() or not (root / 'bin' / NAME).is_file():
        raise RuntimeError(f"NekoServer's background program is not built yet in {root}. {BUILD_IT}")
    manifest = json.loads(safe_path(root / BUILD_RECORD).read_text())
    if manifest.get('version') != VERSION or manifest.get('target') not in TARGETS:
        raise RuntimeError(OTHER_BUILD)
    binary = safe_path(root / 'bin' / NAME).read_bytes()
    if hashlib.sha256(binary).hexdigest() != manifest.get('binary_sha256') or binary[:6] != b'\x7fELF\x02\x01':
        raise RuntimeError(
            f"NekoServer's background program in {root} is damaged, so this part of setup stops here. {BUILD_IT}"
        )
    expected = expected_sources(root)
    hashes = manifest.get('source_sha256', {})
    if set(hashes) != expected:
        raise RuntimeError(OTHER_BUILD)
    for rel in expected:
        if hashlib.sha256(safe_path(root / rel).read_bytes()).hexdigest() != hashes[rel]:
            raise RuntimeError(OTHER_BUILD)
    return binary


def ask_runtime(project, config, args, timeout=60, run=subprocess.run):
    """Run one of the runtime's checks from this release's own verified build (payload),
    for a rule that lives once, in the runtime: (exit code, what it said)."""
    payload(project, config)
    binary = safe_path(Path(project) / 'runtime' / 'bin' / NAME)
    done = run([str(binary), *args], capture_output=True, text=True, timeout=timeout, check=False)
    return done.returncode, ((done.stdout or '') + (done.stderr or '')).strip()


# The words the runtime puts around a failed check's reason (runtime/src/main.rs and
# common.rs), taken off here: what the two programs agree on, so the runtime's words are
# changed only together with these.
RUNTIME_FAILED = 'NekoServer runtime failed: '
NO_SUCCESS = ' No success recorded.'


# How the runtime names a failure's id on a line of its own, before the reason's line
# (runtime/src/main.rs REASON_ID_LINE). A runtime of 2.0.0-rc.13 or earlier writes none.
REASON_ID_LINE = 'NekoServer runtime reason id: '


def reason_id_of(said):
    """The id the runtime gave its failure (a known_fixes id, such as 'drive_missing'), or None."""
    found = [line.strip() for line in (said or '').splitlines() if line.strip().startswith(REASON_ID_LINE)]
    return found[-1].removeprefix(REASON_ID_LINE) or None if found else None


def reason_of(said, fallback):
    """Why one of the runtime's checks refused, from what it said: its last line, without
    the "NekoServer runtime failed:" around it."""
    line = (said or '').strip().splitlines()[-1].strip() if (said or '').strip() else ''
    line = line.removeprefix(RUNTIME_FAILED).removesuffix(NO_SUCCESS)
    return line or fallback


RECORD_SUFFIX = '.build.json'  # next to each copy NekoServer deploys: the build it came from


def recorded_copy(target):
    """True when the copy at target is exactly the build its record beside it describes:
    NekoServer put it there and nothing changed it since. No record, one that cannot be
    read, or one naming another build (someone's own copy, a changed one, or one from an
    old release that wrote no record) means the copy is left alone."""
    target = Path(target)
    try:
        value = json.loads(Path(str(target) + RECORD_SUFFIX).read_text())
    except (OSError, ValueError):
        return False
    return (
        isinstance(value, dict)
        and target.is_file()
        and value.get('binary_sha256') == hashlib.sha256(target.read_bytes()).hexdigest()
    )


def deploy_on_ssd(config):
    """This release's runtime put in the app SSD's folder for this version
    (installer/runtime/v<version>), where the backup and maintenance services run it."""
    return deploy(
        Path(__file__).resolve().parent, config, Path(config['data_mount']) / 'installer/runtime' / ('v' + VERSION)
    )


def deploy(project, config, destination, any_user=False):
    """Put this release's runtime at destination. A copy NekoServer put there itself (its
    build record beside it names exactly that build) is replaced when the runtime was built
    again from other sources, as after `git pull` into the same folder; a copy with no
    record, or one its record does not describe (someone's own, a changed one, or one from
    an old release that wrote no record), is never overwritten. `any_user`: a service with a
    user of its own runs it (open_to_services)."""
    blob = payload(project, config)
    target = safe_path(Path(destination) / NAME)
    record = Path(str(target) + RECORD_SUFFIX)
    manifest = (Path(project) / 'runtime/build.json').read_text()
    if target.exists() and target.read_bytes() != blob:
        if not recorded_copy(target):
            raise RuntimeError(
                f"There is another copy of NekoServer's background program at {target}, which NekoServer did not put there or "
                'which was changed since. Setup does not overwrite it, so this part of setup stops here. If you do not need that copy, move '
                f'it away with  sudo mv {target} {target}.old , then run setup again.'
            )
        atomic_write(target, blob, 0o750)
    elif not target.exists():
        atomic_write(target, blob, 0o750)
    elif target.stat().st_mode & 0o111 == 0:
        raise RuntimeError(
            f"NekoServer's background program at {target} may not be started, because its permissions were changed. This part of setup stops "
            f'here. Put them back with  sudo chmod 750 {target} , then run setup again.'
        )
    if not record.is_file() or record.read_text() != manifest:
        atomic_write(record, manifest, 0o640)
    if any_user:
        open_to_services(target)
    # Where SELinux is on, a new copy has its folder's label until it gets its own
    # (selinux_policy.file_labels: a program systemd may start).
    selinux_policy.relabel([target])
    return target


def open_to_services(binary):
    """The runtime copy a service with a user of its own runs (DynamicUser=): it and its
    folders may be read and run by any user (they hold nothing private)."""
    for path in (binary.parent.parent, binary.parent, binary):
        # Readable and runnable by everyone on purpose: a service with no rights of its own
        # must be able to start the program, and the program holds nothing private.
        os.chmod(path, 0o755)  # nosec B103  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - readable and runnable by service users on purpose; the program holds nothing private  # NOSONAR


# Where each release keeps its own copy of the runtime (modules/*.py, gateway_tools.py).
SYSTEM_HOMES = (
    'nekoserver-dashboard',
    'nekoserver-os',
    'nekoserver-heartbeat',
    'nekoserver-notifications',
    'nekoserver-gateway',
)
KEEP_BUNDLES = 2  # release bundles (installer/releases/vX) kept on the SSD: this one and the one before


def release_number(name):
    """The rank (neko_common.release_rank) of a release folder's name, "v0.28.11" or
    "v2.0.0-beta.2", to sort them; None for any other folder name."""
    return release_rank(name) if name.startswith('v') else None


def in_use(folder, units=SYSTEMD_UNITS, skip=()):
    """Some installed service definition, or a drop-in for one, still names this folder:
    Docker's start guard is named only in docker.service.d, and Docker does not start
    without it. The unit files named in `skip` do not count."""
    # The folder as a whole path part: "/v2.0.0" is also the start of "/v2.0.0-rc.1/", so a
    # plain text match would take a beta's units for the release's (and keep its folders for good).
    named = re.compile(re.escape(str(folder).rstrip('/')) + r'(?=/|\s|$|["\'])', re.MULTILINE)
    for unit in [*Path(units).glob('*'), *Path(units).glob('*.d/*')]:
        if unit.name in skip:
            continue
        try:
            if unit.is_file() and named.search(unit.read_text(errors='replace')):
                return True
        except OSError:
            return True
    return False


def release_folders(home):
    """This home's per-release folders (v0.28.9, ...), oldest first."""
    # The home may come from the settings (the SSD's runtime folder): it is listed by its
    # real path, and each folder found is named under the home as asked. A NUL byte names
    # no folder (realpath would raise on it).
    if '\x00' in str(home):
        return []
    real = os.path.realpath(home)
    if not real.startswith(os.sep) or not os.path.isdir(real):
        return []
    found = [
        Path(home) / p.name
        for p in Path(real).glob('v*')
        if p.is_dir() and not p.is_symlink() and release_number(p.name)
    ]
    return sorted(found, key=lambda p: release_number(p.name))


def settings_files(folder):
    """The settings files a kept release folder holds (config.json and its earlier copies)."""
    return [f for f in Path(folder).glob('config*.json') if f.is_file() and not f.is_symlink()]


UPGRADE_JOURNAL = RECOVERY['upgrade'][0]


def upgrade_needs(journal=UPGRADE_JOURNAL):
    """The release folder names an upgrade at work (or cut off) still needs: the release
    it would put back (its way back), and the one it upgrades to, whose upgrade.py runs a
    way back resumed after a power cut. An unreadable record keeps every release, as it
    can't say which one is needed."""
    try:
        saved = json.loads(Path(journal).read_text())
    except FileNotFoundError:
        return set()
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict):
        return None
    # The record's 'project' is the folder the new release's setup runs from (its
    # download's nekoserver/ folder), never a release folder here: nothing to protect.
    names = {Path(str(saved.get('previous') or '')).name}
    names |= {'v' + str(saved[key]).lstrip('v') for key in ('from', 'to') if saved.get(key)}
    return {n for n in names if n}


def proven_release(current, journal=UPGRADE_JOURNAL):
    """The release this server last ran and passed its check with: the one an upgrade at
    work came from (the release it is setting up has not passed yet), otherwise this one."""
    try:
        came = json.loads(Path(journal).read_text()).get('from')
    except (OSError, ValueError, AttributeError):
        return current
    return 'v' + str(came).lstrip('v') if came else current


def retire_old(data, log=print, lib=Path('/usr/local/lib'), units=SYSTEMD_UNITS, journal=UPGRADE_JOURNAL):
    """After a setup run finished: remove the runtime copies of earlier releases that no
    installed service uses any more (each release deploys its own copies, which otherwise
    stay for good), and release bundles older than the KEEP_BUNDLES newest. The current
    release, and any folder a service still points at, are never touched."""
    import shutil

    data = Path(data)
    current = 'v' + VERSION
    # An upgrade at work runs this release's setup, which ends here, before it checks
    # the result: the release it would put back must still be there then.
    needed = upgrade_needs(journal)
    if needed is None:
        log('The files of earlier NekoServer releases stay, because the note of the last upgrade cannot be read.')
        return []
    old = []
    # Docker's start guard (modules/docker.py) has its own per-release folder on the SSD.
    for home in [Path(lib) / name for name in SYSTEM_HOMES] + [data / 'installer/runtime', data / 'installer/guards']:
        old += [p for p in release_folders(home) if p.name != current and not in_use(p, units)]
    old += retired_bundles(data / 'installer/releases', current, units, proven_release(current, journal))
    old = [p for p in old if p.name.split('.replaced-')[0] not in needed]
    releases = data / 'installer/releases'
    old = [p for p in old if p.parent != releases or settings_carried(p, releases / current, log)]
    for folder in old:
        shutil.rmtree(folder, ignore_errors=True)
    if old:
        log(
            filled(
                'Removed the files of earlier NekoServer releases that nothing uses any more: {folders}.',
                folders=listed([technical(str(p)) for p in old]),
            )
        )
    return old


def settings_carried(folder, kept, log=print):
    """Whether `folder` may go as far as its settings go: a release bundle's settings (its
    config.json and the earlier copies it kept, the oldest of them from before Linux was
    reinstalled) are copied first into the kept copy of the release running now, as
    modules/recovery.set_aside does, so none is lost. One that holds none may go; one
    whose settings could not be copied stays."""
    from modules import recovery

    if not recovery.settings_files(folder):
        return True
    try:
        if not kept.is_dir():
            raise OSError(f'{kept} is not there.')
        recovery.carry_settings(folder, kept)
    except (OSError, RuntimeError) as exc:
        log(f'{folder}, from an earlier release, stays, because its settings could not be copied to {kept}. {exc}')
        return False
    return True


def retired_bundles(releases, current, units=SYSTEMD_UNITS, proven=None):
    """The release bundles kept on the SSD that retire_old removes."""
    folders = release_folders(releases)
    # The two kept are the last release that passed its check and the one before it. A
    # newer one is an upgrade still at work (kept: it is this release) or one that was
    # put back: counted among the two, it pushed out a release that worked.
    last = release_number(proven or current)
    ahead = [p for p in folders if release_number(p.name) > last and p.name != current]
    earlier = [p for p in folders if release_number(p.name) <= last][:-KEEP_BUNDLES]
    # A bundle a service still runs from (the Immich snapshot's boot hook runs recover.py
    # from it while a restart is owed) stays, as the runtime copies above do.
    bundles = [p for p in earlier if p.name != current and not in_use(p, units)]
    # A kept copy set aside by another build of its version (modules/recovery.set_aside) goes with that version,
    # unless it holds settings no remaining folder has (some copies were set aside with settings inside).
    aside = [
        p
        for p in (releases.glob('v*.replaced-*') if releases.is_dir() else [])
        if p.is_dir() and p.name.split('.replaced-')[0] != current
    ]
    # The release that was put back goes the same way: it stays if only it has some settings.
    spare = [p for p in ahead if not in_use(p, units)] + aside
    kept = [p for p in (releases.iterdir() if releases.is_dir() else []) if p.is_dir() and p not in bundles + spare]
    held = {f.read_bytes() for folder in kept for f in settings_files(folder)}
    return bundles + [p for p in spare if not any(f.read_bytes() not in held for f in settings_files(p))]


def saved_paths(config):
    """The folders setup decided for the apps' files, written down for the runtime: it reads
    them and never works them out again (common::saved_path), so the two halves can't
    disagree. Every settings file the runtime reads carries them."""
    from neko_common import (
        LOCATIONS,
        cloud_files,
        location,
        movies_library,
        music_downloads,
        music_library,
        photo_library,
    )

    paths = {
        'photos': str(photo_library(config)),
        'music': str(music_library(config)),
        'downloads': str(music_downloads(config)),
        'cloud': str(cloud_files(config)),
    }
    if location(config, 'movies') != LOCATIONS['movies'][0]:
        # The films and shows placed off the media drive: said only then, so a
        # server that has them where they always were keeps the settings files it has.
        paths['library'] = str(movies_library(config))
    return paths


# The apps that see each kind of the person's folders (their Compose files bind
# library/existing of that kind's drive): the ones stopped while its share is away.
SHARE_APPS = {
    'movies': ('jellyfin', 'radarr', 'sonarr'),
    'tv': ('jellyfin', 'radarr', 'sonarr'),
    'music': ('navidrome', 'lidarr'),
}


def shared_folders(config):
    """The person's own folders on a network share (NFS, SMB) used where they are
    (existing_media.py), as the runtime checks them: what it holds, the folder and the
    share it is on, where it is mounted into the library, and the apps that see it."""
    import existing_media
    from neko_common import media_group, media_services

    found = []
    for entry in existing_media.extras(config):
        if entry['fstype'] not in existing_media.NETWORK:
            continue
        # A folder of a group switched off (Movies and shows, say) is no app's: its own
        # apps are stopped. Guarded all the same, its share going away would stop an app
        # another group still uses (qBittorrent, kept for Music).
        if not media_group(config, existing_media.category_of(entry['holds'])[0]):
            continue
        found.append(
            {
                'holds': entry['holds'],
                'path': entry['path'],
                'mount': entry['mount'],
                'share': entry['share'],
                'point': str(existing_media.mount_point(config, entry['holds'], entry['slot'])),
                'apps': [app for app in SHARE_APPS[entry['holds']] if app in media_services(config)],
            }
        )
    return found


# The photo archive's folder on the media drive, unless the settings name another.
ARCHIVE_DIR = 'photos/archive'


def storage_config(config):
    """The drives as the runtime's jobs read them, with where each app keeps its files."""
    found = {k: config[k] for k in ('data_mount', 'media_mount', 'storage')}
    if config.get('locations'):
        found['locations'] = config['locations']
    found['paths'] = saved_paths(config)
    folder = config.get('photos', {}).get('archive_dir', ARCHIVE_DIR)
    if folder != ARCHIVE_DIR:
        found['photos'] = {'archive_dir': folder}  # where a job looks for its last photo copies
    from neko_common import made_folders

    made = made_folders(config)
    if made:
        # The drives that hold only a folder the Media folders page made: watched as the
        # ones a kind is placed on (drive_return.rs, backup.rs: common::drives_watched).
        found['placement'] = made
    import placement

    elsewhere = placement.apps_elsewhere(config)
    if elsewhere:
        # The apps whose settings are on another drive than the apps' own: the
        # app backup and the monthly update take each one's folder on that drive
        # (app_snapshot.rs). Said only then: every other server keeps its settings files.
        found['installed'] = elsewhere
    backup = config.get('photos', {}).get('external_backup_network') or {}
    if backup.get('wwn'):
        # The backup drive's NAS disk: the weekly copy checks it is that one (backup.rs).
        found['backup_drive'] = {'wwn': backup['wwn']}
    elif backup.get('transport') == 'nfs':
        # The backup drive is a folder the NAS shares: the weekly copy mounts it by this
        # address (backup.rs UsbRun).
        found['backup_drive'] = {'export': backup.get('export')}
    import existing_media

    extra = existing_media.backed_up(config)
    if extra:
        # The person's music folders the music backup copies too (music_backup.rs).
        found['music_extra'] = extra
    shares = shared_folders(config)
    if shares:
        # The person's own folders on a network share, used where they are: the
        # apps that see one stay stopped while it does not answer (shared_folders.rs).
        found['shared_folders'] = shares
    from neko_common import cards_settings

    cards = cards_settings(config)
    if cards:
        # Backup cards switched on: what the card job copies (runtime cards.rs).
        found['cards'] = cards
    nas = config.get('network_storage') or {}
    if nas.get('wanted') is True:
        # The NAS check logs in again once the NAS answers (runtime nas_watch.rs).
        found['network_storage'] = {k: nas[k] for k in ('wanted', 'portal', 'targets') if k in nas}
    return found


# The backups' own copy of storage_config (the music backup reads the music folders to
# copy from it, the photo copies the drives).
BACKUP_GUARD = Path('/etc/nekoserver-backups/storage.json')


def backup_guard(config):
    path = safe_path(BACKUP_GUARD)
    atomic_json(path, storage_config(config))
    return path


# How a unit names its settings file on its command line.
CONFIG_FLAG = '--config '


# The check behind the dashboard's alerts about the internet (modules/server_os.py): nothing
# else says so when it does not run.
LOOKUP_COMMAND = 'name-lookup-check'
LOOKUP_CHECK = 'nekoserver-name-lookup-check.service'
LOOKUP_CHECK_TIMER = 'nekoserver-name-lookup-check.timer'


def installed_jobs(config, modules):
    """The services whose program is installed under /usr/local/lib: (unit, program,
    command, whether it reads the backups' storage guard)."""
    jobs = []
    if 'dashboard' in modules:
        code = Path('/usr/local/lib/nekoserver-dashboard') / ('v' + VERSION) / NAME
        jobs += [
            ('nekoserver-dashboard.service', code, 'serve', False),
            ('nekoserver-dashboard-collect.service', code, 'collect', False),
        ]
        if config.get('dashboard', {}).get('fan_control', True):
            jobs += [('nekoserver-control.service', code, 'control', False)]
    if 'server_os' in modules:
        code = Path('/usr/local/lib/nekoserver-os') / ('v' + VERSION) / NAME
        jobs += [(LOOKUP_CHECK, code, LOOKUP_COMMAND, False)]
        if config.get('server_os', {}).get('hdd_policy', 'keep_spinning') in ('keep_spinning', 'idle'):
            jobs += [('nekoserver-hdd-policy.service', code, 'hdd-policy', False)]
    if 'heartbeat' in modules:
        jobs += [
            (
                'nekoserver-heartbeat.service',
                Path('/usr/local/lib/nekoserver-heartbeat') / ('v' + VERSION) / NAME,
                'heartbeat',
                False,
            )
        ]
    if 'notifications' in modules:
        jobs += [
            (
                'nekoserver-notifications.service',
                Path('/usr/local/lib/nekoserver-notifications') / ('v' + VERSION) / NAME,
                'notify',
                False,
            )
        ]
    return jobs


def ssd_jobs(config, modules):
    """The services whose program is kept on the app SSD, as installed_jobs gives them."""
    jobs = []
    code = Path(config['data_mount']) / 'installer/runtime' / ('v' + VERSION) / NAME
    if 'media_monitor' in modules and config.get('monitoring', {}).get('enabled', True):
        jobs += [('nekoserver-media-health.service', code, 'media-health', False)]
    if 'photo_preservation' in modules:
        jobs += [('nekoserver-immich-db-backup.service', code, 'preservation', True)]
        if photo_schedule(config) != 'weekly':
            jobs += [('nekoserver-photo-preservation.service', code, 'preservation', True)]
    if 'host_backup' in modules:
        jobs += [('nekoserver-host-backup.service', code, 'host-snapshot', False)]
    if 'maintenance' in modules:
        jobs += [('nekoserver-maintenance.service', code, 'maintenance', False)]
    if 'app_backup' in modules:
        jobs += [('nekoserver-app-backup.service', code, 'app-snapshot', False)]
    from neko_common import music_backed_up

    if 'music_backup' in modules and music_backed_up(config):
        jobs += [('nekoserver-music-backup.service', code, 'music-backup', True)]
    if 'photo_backup' in modules:
        jobs += [('nekoserver-photo-backup.service', code, 'weekly', True)]
    from neko_common import SHARED, cards_enabled

    if 'backup_cards' in modules and cards_enabled(config):
        jobs += [(SHARED['cards']['service'], code, 'cards', True)]
    return jobs


# What systemd says a service runs when it is stopped: the resume of a job cut off.
STOP_POST = '--property=ExecStopPost'


def private_file_named(private, loaded):
    """The service names `private` as its settings, and only root can read that file."""
    return CONFIG_FLAG + str(private) in loaded and private.stat().st_uid == 0 and private.stat().st_mode & 0o077 == 0


# Each check below takes how the job looked so far (`good`) and returns how it looks
# after its own part. A check that cannot be made (a file that cannot be read) ends it,
# and the job keeps what it was found to be until then.


def read_by_the_monthly_job(settings):
    """The part of the monthly job's settings file that job reads: all but the gateways'
    (the home address, which follows the router by itself). An address that moved since
    the file was written changes nothing for the job, so it is not reported."""
    return {key: value for key, value in settings.items() if key != 'gateway'}


def maintenance_ok(good, job, loaded, config, health):
    unit, binary = job[0], job[1]
    try:
        from modules import maintenance

        private = safe_path('/etc/nekoserver-backups/maintenance.json')
        good = (
            good
            # What setup writes there: the settings with the monthly time resolved and the
            # folders it decided (maintenance.guard_settings). It is compared with that, not
            # with the settings file as it is, or a job exactly as setup left it would be
            # reported as "needs setup".
            and read_by_the_monthly_job(health.read_json(private))
            == read_by_the_monthly_job(maintenance.guard_settings(config))
            and private.stat().st_uid == 0
            and private.stat().st_mode & 0o077 == 0
            and CONFIG_FLAG + str(private) in loaded
        )
        rc, recovery = health.run(['systemctl', 'show', unit, STOP_POST])
        return good and rc == 0 and str(binary) + ' maintenance-resume --config ' + str(private) in recovery
    except (OSError, RuntimeError):
        return good


def app_snapshot_ok(good, job, loaded, config, health):
    unit, binary = job[0], job[1]
    try:
        from modules import app_backup

        expected_guard = app_backup.guard_config(config)
        good = (
            good
            and health.read_json('/etc/nekoserver-backups/applications.json') == expected_guard
            and '--config /etc/nekoserver-backups/applications.json' in loaded
        )
        rc, recovery = health.run(['systemctl', 'show', unit, STOP_POST])
        return (
            good
            and rc == 0
            and str(binary) + ' app-resume --config /etc/nekoserver-backups/applications.json' in recovery
        )
    except (OSError, RuntimeError):
        return good


def host_snapshot_ok(good, job, loaded, config, health):
    unit, binary = job[0], job[1]
    try:
        from modules import host_backup

        good = (
            good
            and host_backup.same_backup(
                health.read_json('/etc/nekoserver-backups/host.json'), host_backup.expected(config)
            )
            and '--config /etc/nekoserver-backups/host.json' in loaded
        )
        rc, recovery = health.run(['systemctl', 'show', unit, STOP_POST])
        return good and rc == 0 and str(binary) + ' host-resume --config /etc/nekoserver-backups/host.json' in recovery
    except (OSError, RuntimeError):
        return good


def hdd_policy_ok(good, job, loaded, config, health):
    try:
        from modules import server_os

        return (
            good
            and health.read_json('/etc/nekoserver-os/storage.json') == server_os.hdd_guard(config)
            and '--config /etc/nekoserver-os/storage.json' in loaded
        )
    except (OSError, RuntimeError):
        return good


def lookup_check_ok(good, job, loaded, config, health):
    """Its schedule is on too: without it the check never runs, and nothing would say so."""
    rc, timer = health.run(['systemctl', 'show', LOOKUP_CHECK_TIMER, '--property=ActiveState,UnitFileState'])
    return good and rc == 0 and {'ActiveState=active', 'UnitFileState=enabled'} <= set(timer.splitlines())


def heartbeat_ok(good, job, loaded, config, health):
    try:
        private = safe_path('/etc/nekoserver-heartbeat/config.json')
        from modules import heartbeat

        return (
            good
            and private_file_named(private, loaded)
            and heartbeat.endpoint(health.read_json(private).get('endpoint'))
        )
    except (OSError, RuntimeError):
        return good


def notify_ok(good, job, loaded, config, health):
    try:
        return good and private_file_named(safe_path('/etc/nekoserver-notifications/config.json'), loaded)
    except (OSError, RuntimeError):
        return good


def serve_ok(good, job, loaded, config, health):
    try:
        return good and job[1].stat().st_mode & 0o005 == 0o005
    except (OSError, RuntimeError):
        return good


COMMAND_CHECKS = {
    'maintenance': maintenance_ok,
    'app-snapshot': app_snapshot_ok,
    'host-snapshot': host_snapshot_ok,
    'hdd-policy': hdd_policy_ok,
    LOOKUP_COMMAND: lookup_check_ok,
    'heartbeat': heartbeat_ok,
    'notify': notify_ok,
    'serve': serve_ok,
}


def job_ok(job, expected, config, health):
    """The service runs this release's program, with the command and settings it should."""
    unit, binary, command, guard = job
    good = False
    try:
        good = hashlib.sha256(safe_path(binary).read_bytes()).hexdigest() == expected
        rc, loaded = health.run(['systemctl', 'show', unit, '--property=ExecStart,FragmentPath'])
        good = (
            good
            and rc == 0
            and ('argv[]=' + str(binary) + ' ' + command + ' ') in loaded
            and ('FragmentPath=' + str(SYSTEMD_UNITS / unit)) in loaded
        )
        if guard:
            good = (
                good
                and health.read_json('/etc/nekoserver-backups/storage.json') == storage_config(config)
                and '--config /etc/nekoserver-backups/storage.json' in loaded
            )
    except (OSError, RuntimeError):
        return good
    check = COMMAND_CHECKS.get(command)
    return check(good, job, loaded, config, health) if check else good


TASK_CURRENT = 'This task runs the program of this NekoServer release.'
TASK_OUT_OF_DATE = 'This task does not run the program of this NekoServer release, or is not set up. Run setup again.'
# The lookup check ends well whatever it finds, so a run that failed is one that could not start.
LOOKUP_CHECK_STOPPED = (
    "This check can't start, so the dashboard can't tell you when your server has no internet. "
    'To see why: sudo journalctl -u nekoserver-name-lookup-check.service -n 20'
)


def lookup_check_stopped(job, health):
    if job[2] != LOOKUP_COMMAND:
        return False
    rc, state = health.run(['systemctl', 'show', job[0], '--property=Result'])
    return rc == 0 and state.strip() not in ('', 'Result=success')


def task_state(job, expected, config, health):
    """(state, what is said) of one background task."""
    if not job_ok(job, expected, config, health):
        return 'needs_setup', TASK_OUT_OF_DATE
    if lookup_check_stopped(job, health):
        return 'warning', LOOKUP_CHECK_STOPPED
    return 'pass', TASK_CURRENT


def acceptance_checks(config, modules):
    """Inspect native selection, executable bytes, private guard and loaded commands."""
    import status_checks as health

    root = Path(__file__).resolve().parent
    expected = hashlib.sha256(payload(root, config)).hexdigest()
    return [
        {
            'id': 'runtime:' + job[0],
            'name': filled('Background task: {task}', task=technical(job[0].removesuffix('.service'))),
            'status': state,
            'detail': detail,
        }
        for job in installed_jobs(config, modules) + ssd_jobs(config, modules)
        for state, detail in (task_state(job, expected, config, health),)
    ]


if __name__ == '__main__':
    # install.sh asks: exit 0 when the runtime must be built (none yet, or other sources);
    # take-release-build: exit 0 when the release build's runtime is now in place, 2 when
    # it could not be downloaded.
    here = Path(__file__).resolve().parent
    if sys.argv[1:] == ['needs-build']:
        sys.exit(0 if build_needed(here) else 1)
    if sys.argv[1:] == ['take-release-build']:
        sys.exit({True: 0, None: 2}.get(take_release_build(here), 1))
    print('usage: python3 native_runtime.py needs-build | take-release-build', file=sys.stderr)
    sys.exit(2)
