"""Preserve an immutable installer bundle and current config on the data SSD."""

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import native_runtime
from modules import app_backup, host_backup
from neko_common import (
    JOB_NAMES,
    RECOVERY,
    VERSION,
    safe_path,
    atomic_write,
    atomic_json,
    held_lock_reason,
    json_object,
    plain_folder,
)
from neko_common import mounted_here
from translatable import filled

DEPENDENCIES = ['storage', 'capacity']
DESCRIPTION = 'Keep a copy of NekoServer and your settings on the apps drive, for recovery'


def bundle_files(project):
    """Every file a reinstall from the preserved bundle needs (the tests are left out)."""
    files = list(project.glob('*.py')) + list(project.glob('*.md')) + [project / 'install.sh', project / 'uninstall.sh']
    for directory, pattern in [('modules', '*.py'), ('compose', '*.yaml')]:
        files.extend((project / directory).glob(pattern))
    # The whole dashboard folder: its page, icons and app manifest are all installed.
    files.extend(p for p in (project / 'dashboard').iterdir() if p.is_file())
    files.extend(p for p in (project / 'setup-gui').iterdir() if p.is_file())  # the setup window's page
    files.extend(
        [
            project / 'runtime/build.py',
            project / 'runtime/Cargo.toml',
            project / 'runtime/Cargo.lock',
            project / 'runtime/build.json',
            project / 'runtime/bin/nekoserver-runtime',
        ]
    )
    files.extend((project / 'runtime/src').rglob('*.rs'))  # with the folders, src/cardset/
    files.extend(
        (
            project / 'runtime/src/shared.json',  # the facts setup and the runtime share
            project / 'recommended-indexers.json',  # the download sources setup may recommend
            project / 'linux-support.json',  # how well each Linux is supported, said at setup's start
            project / 'subtitle-languages.json',  # the languages subtitles may be found in
            project / 'runtime/THIRD-PARTY-NOTICES.md',
        )
    )
    pinned = project / 'runtime' / native_runtime.PINNED_BUILD
    if pinned.is_file():  # only in a folder the install file unpacked
        files.append(pinned)
    files.extend((project / 'prowlarr-definitions').glob('*.yml'))  # what setup adds to Prowlarr's catalogue
    files.extend(p for p in (project / 'runtime/licenses').rglob('*') if p.is_file())
    return files


MANIFEST = 'release-manifest.json'  # in the kept copy: the checksum of every file as NekoServer wrote it
SET_ASIDE = '.replaced-'  # v<VERSION>.replaced-<time>: the kept copy another build of the version replaced
SETTINGS_FILE = 'config.json'  # in the kept copy: the settings this installation runs with
INCOMING = '.incoming'  # v<VERSION>.incoming: another build of the version, filled before the swap


def own_untouched(dest):
    """True when every file of the kept copy is what its manifest recorded: NekoServer
    wrote it and nothing changed it since."""
    try:
        recorded = json.loads((dest / MANIFEST).read_text()).get('sha256')
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(recorded, dict) or not recorded:
        return False
    return all(
        (dest / rel).is_file() and hashlib.sha256((dest / rel).read_bytes()).hexdigest() == digest
        for rel, digest in recorded.items()
    )


def set_aside(dest, log, new):
    """The kept copy moved to v<VERSION>.replaced-<time>, and the complete copy `new` put
    in its place (an earlier one set aside for this version goes: one is enough to look
    at). The settings both kept (the ones from before a reinstall, say) are carried into
    `new` first, where recovery and RECOVERY.md look for them, so none is lost. Returns
    the place it was set aside at."""
    carry_settings(dest, new)
    for earlier in dest.parent.glob(dest.name + SET_ASIDE + '*'):
        carry_settings(earlier, new)
        shutil.rmtree(safe_path(earlier))
    aside = dest.with_name(dest.name + SET_ASIDE + time.strftime('%Y%m%d-%H%M%S'))
    # Two renames back to back: a task that starts meanwhile (its unit runs this copy's
    # programs) finds the old copy or the new one whole, never a folder being filled.
    dest.rename(aside)
    new.rename(dest)
    log(
        f'The apps drive had another copy of NekoServer {VERSION}. This one takes its place, and the earlier one is at '
        f'{aside}.'
    )
    return aside


def settings_files(folder):
    """The settings a release folder keeps: config.json and its earlier copies."""
    folder = Path(folder)
    return (
        sorted(p for p in folder.glob('config*.json') if p.is_file() and not p.is_symlink()) if folder.is_dir() else []
    )


def free_name(folder, stem):
    """folder/<stem>.json, or <stem>-2.json, -3, ... when that name is taken."""
    target, count = folder / (stem + '.json'), 1
    while target.exists():
        count += 1
        target = folder / f'{stem}-{count}.json'
    return target


def carry_settings(source, dest):
    """The settings kept in `source` that `dest` does not hold yet (by content) are copied
    into dest, with their dates, so the history follows a kept copy that is set aside: its
    config.json as dest's config.json when dest has none yet, otherwise as an earlier copy
    (config.previous-...). Returns the copies made."""
    dest = plain_folder(dest) if Path(dest).exists() else Path(dest)
    held = {p.read_bytes() for p in settings_files(dest)}
    made = []
    for path in settings_files(plain_folder(source)):
        payload = path.read_bytes()
        if payload in held:
            continue
        target = dest / path.name
        if target.exists():
            target = free_name(
                dest, 'config.previous-' + time.strftime('%Y%m%d-%H%M%S', time.localtime(path.stat().st_mtime))
            )
        dest.mkdir(parents=True, exist_ok=True)
        atomic_write(target, payload, 0o600)
        os.utime(target, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns))
        held.add(payload)
        made.append(target)
    return made


def preserve(data, project, config, log=print):
    """This release's files and the settings, kept on the SSD (installer/releases/v<VERSION>)
    for recovery. A kept copy from other sources of the same version is set aside when it
    is NekoServer's own and untouched (as after `git pull` into the same folder within a
    version); one someone changed is never overwritten, and setup says so."""
    data = safe_path(data)
    project = safe_path(project)
    if not mounted_here(data):
        raise RuntimeError(
            f'The apps drive is not open at {data}, so setup cannot keep its recovery copy there and this part of setup stops here. Check that '
            'the drive is connected, then run setup again: its drives step opens it.'
        )
    dest = safe_path(data / 'installer' / 'releases' / ('v' + VERSION))
    if not (project / 'runtime/bin/nekoserver-runtime').is_file() or not (project / 'runtime/build.json').is_file():
        raise RuntimeError(
            "NekoServer's background program is not built yet (runtime/bin, runtime/build.json). Run  sudo bash install.sh : it "
            'builds the program, then runs setup.'
        )
    files = bundle_files(project)
    payloads = {str(file.relative_to(project)): safe_path(file).read_bytes() for file in files}
    # Inspect all installed files before changing any of them.
    differing = [
        rel
        for rel, payload in payloads.items()
        if safe_path(dest / rel).exists() and (dest / rel).read_bytes() != payload
    ]
    if differing:
        if not own_untouched(dest):
            raise RuntimeError(
                f'The copy of NekoServer {VERSION} on the apps drive was changed after NekoServer saved it, and it differs '
                f'from this one (in {differing[0]}). Setup does not overwrite it, so this part of setup stops here. If you do not need your '
                f'changes, move that copy away with  sudo mv {dest} {dest}.old , then run setup again.'
            )
        new = dest.with_name(dest.name + INCOMING)
        if new.exists():
            shutil.rmtree(safe_path(new))  # what a run cut off before its switch left
        write_missing(new, payloads)
        set_aside(dest, log, new)
    write_missing(dest, payloads)
    atomic_json(
        dest / MANIFEST,
        {'version': VERSION, 'sha256': {rel: hashlib.sha256(payload).hexdigest() for rel, payload in payloads.items()}},
    )
    keep_previous(dest / SETTINGS_FILE, config, log)
    atomic_json(dest / SETTINGS_FILE, config)
    return dest


def write_missing(folder, payloads):
    """Each file of the release that `folder` does not hold yet."""
    for rel, payload in payloads.items():
        target = safe_path(folder / rel)
        if not target.exists():
            atomic_write(
                target,
                payload,
                0o750 if target.suffix in ('.py', '.sh') or target.name == 'nekoserver-runtime' else 0o640,
            )


PREVIOUS_KEPT = 5


def keep_previous(saved, config, log=print, now=None):
    """Settings different from the copy already kept keep that copy beside it, as
    config.previous-<time>.json: the oldest one always (after Linux is reinstalled, setup
    makes new settings before it can see the SSD and copies them here, maybe on every
    run since: the oldest is the one from before, which recovery needs) and the newest
    four after it."""
    # The release folder on the SSD, checked (absolute, no links, not a system folder).
    folder = plain_folder(Path(saved).parent)
    try:
        earlier = json.loads((folder / SETTINGS_FILE).read_text())
    except (OSError, ValueError):
        return
    if earlier == config:
        return
    stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(now))
    previous = free_name(folder, 'config.previous-' + stamp)  # two changes in one second: each keeps its own copy
    atomic_json(previous, earlier)
    # The copy keeps the date of the settings it holds, so "the oldest" stays the oldest
    # settings, also for ones carried over from a set-aside copy.
    with contextlib.suppress(OSError):
        os.utime(previous, ns=(time.time_ns(), (folder / SETTINGS_FILE).stat().st_mtime_ns))
    kept = sorted(folder.glob('config.previous-*.json'), key=lambda p: p.stat().st_mtime_ns)
    for old in kept[1 : -(PREVIOUS_KEPT - 1)] if len(kept) > PREVIOUS_KEPT else []:
        old.unlink()
    log(f'The copy of your settings on the apps drive is brought up to date. The one from before is at {previous}.')


# The nightly backups that stop something while they copy it: each one's report and name
# (JOB_NAMES), the runtime's command that starts it again after a backup was cut off, that
# backup's settings, and the records of what it stopped.
CUT_OFF_BACKUPS = (
    ('applications', 'app-resume', app_backup.GUARD, (RECOVERY['app'][0], RECOVERY['nextcloud'][0])),
    ('host', 'host-resume', host_backup.PRIVATE, (RECOVERY['host'][0],)),
)
RESUME_LONGEST = 1200  # seconds: each app stops and starts again in turn
NOT_FINISHED = (
    '{backup}: a backup had stopped half way, and what it had stopped could not be started again now. NekoServer tries '
    'again when this server next starts. {reason}'
)


def was_cut_off(data, job, records):
    """Whether a backup left something to finish, by its own records alone: a list of what it
    stopped, or a report that still says it runs. (The runtime's command checks the drives
    first: with a new drive in place it fails also when nothing was cut off.)"""
    report = data / 'reports/jobs' / (job + '.json')
    return any(record.exists() for record in records) or json_object(report).get('status') == 'running'


def finish_cut_off_backups(ctx, ask=native_runtime.ask_runtime):
    """What a backup cut off by a power cut left stopped, started again before the steps
    after this one. Setup runs the runtime itself, never the service that does it at a
    start: that one waits until no upgrade is at work, so a setup of an upgrade that waited
    for it would wait for itself. A release put back after a failed upgrade does wait for
    it, so nothing may be left for it either. While another job holds the shared lock, a
    backup may be at work: nothing is known to be cut off then."""
    data = Path(ctx.config['data_mount'])
    if held_lock_reason([(data / 'installer/recovery.lock', True)]):
        return
    project = Path(__file__).resolve().parents[1]
    for job, command, settings, records in CUT_OFF_BACKUPS:
        if not settings.is_file() or not was_cut_off(data, job, records):
            continue
        try:
            code, said = ask(project, ctx.config, [command, '--config', str(settings)], timeout=RESUME_LONGEST)
        except (OSError, subprocess.SubprocessError) as exc:
            code, said = None, str(exc)
        if code != 0:
            ctx.log(
                filled(
                    NOT_FINISHED, backup=JOB_NAMES[job], reason=native_runtime.reason_of(said, 'It did not say why.')
                )
            )


def run(ctx):
    if not ctx.apply:
        ctx.log('This run only looked: no recovery copy was made.')
        return
    dest = preserve(Path(ctx.config['data_mount']), Path(__file__).resolve().parents[1], ctx.config, ctx.log)
    ctx.log(f'A copy of NekoServer and of your settings is on the apps drive, for recovery: {dest}')
    # Future modules and retries use the persistent configuration copy.
    ctx.config_path = dest / SETTINGS_FILE
    finish_cut_off_backups(ctx)
