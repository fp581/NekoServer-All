"""Is what a finished step made still there? For "Continue unfinished setup" and
"Retry this step", which skip a step whose last run finished: its saved "success" is only
a note of what was true then. Without a look, a container stopped since, or a drive no
longer mounted, would go unnoticed until the finishing page.

`CHECKS` is the one table: for each step with a quick look, what it looks at. Every
look only reads (a command that shows, a file, a sign-in that changes nothing), gives up
within seconds, and ends in one of four answers:

    ok       still there
    gone     not there any more: the step is set up again (its run() is the one every
             normal setup run calls, so running it again is safe)
    new      it was never here: the step finished before this release added it (an app,
             say), so the step runs again to set it up
    unknown  could not look (a tool missing, not run as root, no answer in time). Never
             a reason to redo work or to mark a step failed: the saved result stands.

A step not in `CHECKS` is trusted: its saved result stands; `TRUSTED` says why for each one. What a
person confirmed (the phone, the TV, a playback) cannot be checked by a program and stays
"confirmed by you earlier".
"""

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from translatable import counted, filled, listed

OK, GONE, NEW, UNKNOWN = 'ok', 'gone', 'new', 'unknown'

MOUNTS = Path('/proc/self/mountinfo')  # every folder something is mounted on, as Linux has it
ESCAPED = re.compile(r'\\([0-7]{3})')  # a space in a folder's name is written \040 there
DRIVES = (
    ('data_ssd', 'data_mount', 'The drive for the apps'),
    ('media_hdd', 'media_mount', 'The drive for the media files and the backups'),
)
# A sign-in to each app may wait this long for it to answer, and all of them together this
# long: an app still starting is "could not check", never "gone".
LOGIN_WAIT = 5
LOGINS_WAIT = 20


class Looks:
    """What several looks read, asked once: Docker's list of containers."""

    def __init__(self, config):
        self.config = config
        self._containers = False

    def containers(self):
        """{app: (state, health)}, or None when Docker did not answer (or not as root)."""
        if self._containers is False:
            import finish_states

            self._containers = finish_states.container_states(self.config)
        return self._containers


def mounted_folders(mounts=None):
    """The folders something is mounted on (a drive, or a folder bound there), or None
    when Linux's list cannot be read."""
    try:
        lines = Path(mounts or MOUNTS).read_text(errors='replace').splitlines()
    except OSError:
        return None
    found = set()
    for line in lines:
        fields = line.split()
        if len(fields) > 4:
            found.add(ESCAPED.sub(lambda m: chr(int(m.group(1), 8)), fields[4]))
    return found


def drives(config, looks):
    """Each of the two drives is mounted where the settings say, and it is the one setup
    chose (its UUID), when the settings name one."""
    import install_state
    from neko_common import mount_path, mounted_identity

    folders = mounted_folders()
    if folders is None:
        return UNKNOWN, 'the list of mounted drives could not be read'
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    for key, setting, what in DRIVES:
        try:
            folder = os.path.realpath(mount_path(config[setting]))
        except (KeyError, RuntimeError, TypeError, ValueError):
            return UNKNOWN, f'the settings name no folder for {what.lower()}'
        if folder not in folders:
            return GONE, f'{what} was set up before, but it is not connected at {folder} now'
        uuid = install_state.own_disk(storage.get(key))
        found = mounted_identity(folder) if uuid and shutil.which('findmnt') else None
        if found is not None and found[0] != uuid:
            return GONE, f'{what} was set up before, but another drive is connected at {folder} now'
    return OK, 'both drives are mounted where the settings say'


def unit_state(unit):
    """systemd's word for a service ('active', 'inactive', 'failed' ...), or None when
    systemctl could not be asked."""
    import status_checks

    code, said = status_checks.run(['systemctl', 'is-active', unit], 5)
    if code is None:
        return None
    return said.strip() or None


def running_or_starting(state):
    return state in ('active', 'activating', 'reloading')


def engine(config, looks):
    """The program that runs the apps (Docker) is on, or starts the moment it is asked."""
    service = unit_state('docker.service')
    if service is None:
        return UNKNOWN, 'systemd could not be asked about Docker'
    if running_or_starting(service) or running_or_starting(unit_state('docker.socket')):
        return OK, 'Docker is running'
    return GONE, 'The program that runs your apps (Docker) was set up before, but it is not running now'


# The apps a step adds that this server never had, by their number.
NEW_APPS = {'one': '{apps} is new on this server', 'other': '{apps} are new on this server'}


def state_of(app, containers):
    """The state of an app's container ('missing' when there is none)."""
    return containers.get(app, ('missing', 'unknown'))[0]


def new_apps(config, apps, containers):
    """Those of `apps` that setup never set up on this server: a release after its last
    setup added them."""
    from neko_common import app_installed

    return [app for app in apps if state_of(app, containers) == 'missing' and not app_installed(config, app)]


def containers_of(step):
    """The look for a step that starts apps: each of its apps' containers runs."""

    def look(config, looks):
        import finish_states
        from neko_common import APPS

        apps = [app['id'] for app in finish_states.chosen_apps(config) if finish_states.step_of(app['id']) == step]
        if not apps:
            return OK, 'no app of this step is chosen'
        found = looks.containers()
        if found is None:
            return UNKNOWN, 'Docker did not answer (or setup is not run as root)'
        added = new_apps(config, apps, found)
        for app in (app for app in apps if app not in added):
            state = state_of(app, found)
            if state in ('unknown', 'ambiguous'):
                return UNKNOWN, f'the state of {APPS[app][0]} could not be read'
            if state != 'running':
                return GONE, f'{APPS[app][0]} was set up before, but it is not running now'
        if added:
            return NEW, counted(len(added), NEW_APPS, apps=listed([APPS[app][0] for app in added]))
        return OK, 'its apps are running'

    return look


def tailnet(config, looks):
    """This PC is signed in to Tailscale and connected."""
    from modules import tailscale

    if not shutil.which('tailscale'):
        return UNKNOWN, 'Tailscale is not installed'
    if tailscale.connected():
        return OK, 'connected'
    return GONE, 'Tailscale was set up before, but this server is not connected to it now'


def private_addresses(config, looks):
    """The private addresses for the phone can work: Tailscale runs, with secure addresses
    switched on for this PC. (Whether the phone was set up is the person's word: kept.)"""
    import gateway_tools

    if gateway_tools.no_apps(config):
        return OK, 'no app needs an address'
    if not shutil.which('tailscale'):
        return UNKNOWN, 'Tailscale is not installed'
    if gateway_tools.https_ready():
        return OK, 'secure addresses are on'
    return GONE, 'The private addresses for your phone were set up before, but they do not work now'


def service(unit, what):
    """The look for a step that leaves a service running: the service is on. One whose
    file is not there was never set up here (the step had nothing to do): not looked at."""

    def look(config, looks):
        from neko_common import SYSTEMD_UNITS

        if not (SYSTEMD_UNITS / unit).is_file():
            return UNKNOWN, f'{unit} is not installed here'
        state = unit_state(unit)
        if state is None:
            return UNKNOWN, 'systemd could not be asked'
        if running_or_starting(state):
            return OK, 'running'
        return GONE, f'{what} was set up before, but it is not running now'

    return look


def login_signs_in(config, app):
    """True when the app takes its saved login now, False when it refuses it, None when
    it did not answer (or not in a form setup knows: nothing was refused)."""
    import account_setup

    try:
        account_setup.signs_in(config, app, seconds=LOGIN_WAIT)
    except (
        account_setup.HTTPFailure,
        account_setup.NotRunning,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ):
        return None
    except RuntimeError:
        return False
    return True


def logins(config, looks, clock=time.monotonic):
    """Each saved login the accounts step proved still signs in to its app. Only apps
    whose container runs are asked, each for a few seconds; a login the app refuses is
    gone, an app that does not answer is "could not check"."""
    import account_store
    from neko_common import APPS

    if os.geteuid() != 0 or not (account_store.folder(config) / account_store.CREDENTIALS).is_file():
        return UNKNOWN, 'the saved logins can only be read as root'
    try:
        saved = account_store.load(config)['apps']
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return UNKNOWN, 'the saved logins could not be read'
    running = looks.containers() or {}
    deadline = clock() + LOGINS_WAIT
    unsure = False
    for app, entry in sorted(saved.items()):
        # The music listener is not one signs_in tries (the music step checks it).
        if app == 'navidrome_listener' or not isinstance(entry, dict) or entry.get('state') != 'verified':
            continue
        if running.get(app, ('missing',))[0] != 'running' or clock() >= deadline:
            unsure = True
            continue
        signs_in = login_signs_in(config, app)
        if signs_in is False:
            name = APPS.get(app, (app,))[0]
            return GONE, f'The saved login for {name} worked before, but {name} did not take it just now'
        unsure = unsure or signs_in is None
    return (UNKNOWN, 'some apps could not be asked') if unsure else (OK, 'every saved login signs in')


NOTHING_LOST = 'Nothing you set up is lost.'  # what stays, for a step that keeps no files of its own
OWN_REPORT = 'a schedule whose own report says whether it ran'  # a step whose timer's report is its check
# step: (its look, what stays as it is while it is set up again)
CHECKS = {
    'storage': (drives, 'Nothing on your drives is erased.'),
    'docker': (engine, 'Your apps and their settings stay as they are.'),
    'media': (containers_of('media'), 'Your library and settings stay as they are.'),
    'photos': (containers_of('photos'), 'Your photos and settings stay as they are.'),
    'nextcloud': (containers_of('nextcloud'), 'Your files and settings stay as they are.'),
    'tailscale': (tailnet, NOTHING_LOST),
    'gateway_tailnet': (private_addresses, 'What you set up on your phone stays as it is.'),
    'gateway_lan': (service('nekoserver-gateway-lan.service', 'Access at home'), NOTHING_LOST),
    'dashboard': (service('nekoserver-dashboard.socket', 'The dashboard'), 'Its settings stay as they are.'),
    'accounts': (logins, 'No account is made again and no password is changed.'),
}

# The steps whose saved result is trusted: no quick look that only reads can
# tell whether what they made is still right. (Those that depend on a step that is gone
# are set up again with it all the same.)
TRUSTED = {
    'system': 'the packages it installs: asking the package manager is slow and differs by Linux',
    'network_storage': 'a NAS that may only be switched off; the drives step looks at what it mounts',
    'capacity': 'a measurement of free space, taken again by the steps that need it',
    'recovery': 'a copy of NekoServer on the apps drive, checked by the recovery menu when used',
    'account_credentials': 'logins chosen by you, kept in a file; the accounts step proves they sign in',
    'server_os': 'system settings (sleep, log size) that only change when someone changes them',
    'bring_back': 'keeps its own record of what is back, and goes on from it each time it runs',
    'recovery_checkpoint': 'a snapshot taken once; it is not something that runs',
    'photo_preservation': OWN_REPORT,
    'photo_backup': OWN_REPORT,
    'hardware_video': 'a settings change inside the apps, with no quick look from outside',
    'onboarding': 'connections between the apps, only seen by signing in to each',
    'music': 'the music player\'s settings; its container is the movie, TV and music apps\' step\'s',
    'music_backup': OWN_REPORT,
    'assistant': 'optional, and its model may still be downloading',
    'samba': 'its service is named differently on each Linux',
    'media_monitor': OWN_REPORT,
    'tv': 'what you confirmed on the TV: only you can say it still works',
    'desktop': 'shortcuts in the desktop\'s menu',
    'app_backup': OWN_REPORT,
    'notifications': 'what you confirmed on your phone: only you can say it still works',
    'heartbeat': OWN_REPORT,
    'host_backup': OWN_REPORT,
    'maintenance': OWN_REPORT,
    'backup_cards': 'cards printed or saved by you',
    'family_nest': 'its own jobs check their state each time they run',
    'family_library': 'the dashboard\'s Family Nest page looks at its machine each time it is opened',
}


def status_of(record):
    """A step's saved status, from its record in state.json or as install_state reads it."""
    return record.get('status') if isinstance(record, dict) else record


def looked(config, states, steps, checks=None):
    """{step: (ok | gone | new | unknown, words)} for each of `steps` whose last run finished and
    that has a look. A look that breaks is "could not check": it changes nothing."""
    checks = CHECKS if checks is None else checks
    looks = Looks(config)
    found = {}
    for step in steps:
        if status_of(states.get(step)) != 'success' or step not in checks:
            continue
        try:
            found[step] = checks[step][0](config, looks)
        except Exception as exc:  # noqa: BLE001 - a look must never stop setup or redo work
            found[step] = (UNKNOWN, f'the look stopped ({type(exc).__name__})')
    return found


def to_set_up(found):
    """{step: (gone | new, words)} of the steps that run again: what they made is not there
    any more, or this release adds to it."""
    return {step: (state, words) for step, (state, words) in found.items() if state in (GONE, NEW)}


# What setup does with a step that runs again, by what the look found ({what}: its words).
SETTING_UP = {GONE: '{what}: setting it up again.', NEW: '{what}: setting it up now.'}


def said(step, state, words, checks=None):
    """The one line said about a step that runs again: what was found, and what is kept."""
    kept = (CHECKS if checks is None else checks).get(step, (None, NOTHING_LOST))[1]
    return f'{filled(SETTING_UP[state], what=words)} {kept}'


def needs(name, modules):
    """Every step `name` needs, directly or through the steps it needs."""
    found, waiting = set(), list(modules[name]['deps'])
    while waiting:
        dep = waiting.pop()
        if dep in modules and dep not in found:
            found.add(dep)
            waiting += modules[dep]['deps']
    return found


def with_what_needs_them(lost, modules, among):
    """The steps of `among` that are lost or need one that is (through others too), in
    the order of `modules`."""
    return [name for name in modules if name in among and (name in lost or needs(name, modules) & set(lost))]
