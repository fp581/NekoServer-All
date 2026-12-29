"""What is known to keep an older release from being put back after a failed upgrade, cleared
before upgrade.py tries a second time (go_back). Each blocker stopped a real server once:

- a container only the newer release has holds a port the older release needs (Family
  Nest's Tailscale container kept 8765, so rc.2 could not start its nest after rc.3);
- another program is installing packages, or a pacman that was cut off left its lock;
- a setup run that ran out of time is still at work, or a small computer is so busy that
  its apps are not ready in time.

Nothing is deleted here: a container is stopped, never removed, and the older setup starts
its own again. The newer release's services are upgrade.py's (added_units), and so is the
room its download takes. Clearing can fail too: that is said, and the try goes on."""

import os
import subprocess
import time

import host
from neko_common import SETUP_LOCK, held_lock_reason
from translatable import filled, listed, technical

# NekoServer's Docker projects (neko-jellyfin, nekoserver-nest, ...).
PROJECTS = ('neko-', 'nekoserver-')
ROW = '{{.ID}}\t{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.service"}}'
ASK_LONGEST = 120  # seconds Docker gets to list its containers
STOP_LONGEST = 300  # seconds it gets to stop them
# How long the second try waits for the computer to be quiet, and how often it looks.
QUIET_LONGEST = 15 * 60
QUIET_EVERY = 15

STOPPED = 'These apps of the newer release were stopped, because they can hold what the older one needs: {apps}'
NOT_STOPPED = 'These apps of the newer release could not be stopped ({reason}): {apps}'
PACKAGES_BUSY = 'The programs that install packages are not ready: {reason}'
STILL_BUSY = 'The server was still busy after {minutes} minutes, so going back is tried anyway'


def docker(argv, limit, run):
    """What docker answered, or None when it did not or said no."""
    try:
        done = run(['docker', *argv], capture_output=True, text=True, timeout=limit, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return None if done.returncode else done.stdout


def containers(everything=False, run=None):
    """NekoServer's containers, {'project/service': its ids}: the running ones, or with
    `everything` the stopped ones too. None when Docker can't be asked."""
    said = docker(['ps', *(['-a'] if everything else []), '--format', ROW], ASK_LONGEST, run or subprocess.run)
    if said is None:
        return None
    found = {}
    for line in said.splitlines():
        ident, project, service = (*line.split('\t'), '', '')[:3]
        if ident and project.startswith(PROJECTS):
            found.setdefault(f'{project}/{service}', []).append(ident)
    return found


def names_now(run=None):
    """The names of every container of NekoServer's, for the upgrade's record; None when
    they can't be listed (then none is ever taken for the newer release's)."""
    found = containers(everything=True, run=run)
    return None if found is None else sorted(found)


def stop_newer(before, run=None):
    """The running containers the server did not have before the upgrade (`before`: the
    record's names_now), stopped. What was done, in words."""
    run = run or subprocess.run
    found = containers(run=run) if isinstance(before, list) else None
    newer = {name: ids for name, ids in (found or {}).items() if name not in before}
    if not newer:
        return []
    apps = listed([technical(name) for name in sorted(newer)])
    argv = ['docker', 'stop', *(ident for name in sorted(newer) for ident in newer[name])]
    try:
        done = run(argv, capture_output=True, text=True, timeout=STOP_LONGEST, check=False)
        reason = done.stderr.strip() if done.returncode else None
    except (OSError, subprocess.SubprocessError) as exc:
        reason = str(exc)
    if reason is None:
        return [filled(STOPPED, apps=apps)]
    return [filled(NOT_STOPPED, apps=apps, reason=technical(reason))]


def free_packages(family=None):
    """Waits for another program's package installation, removes the lock a pacman that was
    cut off left (only when no program has it open), and finishes NekoServer's own
    installation that was cut off. What is wrong still, in words."""
    try:
        family = family or host.current()
        family.wait_until_idle()
        family.reconcile()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return [filled(PACKAGES_BUSY, reason=str(exc))]
    return []


def busy(lock=SETUP_LOCK):
    """A setup run is still at work, or more programs want the processor than it has cores."""
    return bool(held_lock_reason([(lock, 'setup')])) or os.getloadavg()[0] > (os.cpu_count() or 1)


def wait_until_quiet(is_busy=busy, sleep=time.sleep):
    """Waits until the computer has caught up, up to QUIET_LONGEST seconds."""
    for _ in range(QUIET_LONGEST // QUIET_EVERY):
        if not is_busy():
            return []
        sleep(QUIET_EVERY)
    return [filled(STILL_BUSY, minutes=QUIET_LONGEST // 60)]


def clear(before):
    """Every blocker above, in this order: the newer release's containers stop first, as
    they may be what keeps the computer busy. What was done or is wrong still, in words."""
    return [*stop_newer(before), *free_packages(), *wait_until_quiet()]
