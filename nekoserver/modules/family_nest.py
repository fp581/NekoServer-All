"""Family Nest: this home's chosen folders backed up to a family member's
NekoServer over Tailscale, and room on this server for a family member's backups.

Switched on on setup's first page (explanations.EXTRAS "family_nest"); off, this step
writes nothing and retires what it wrote before. Everything after setup is done on the
dashboard's Family Nest page and by the runtime's `nest` job (runtime/src/nest/): this
step installs restic, writes the job's settings and units, and, when this server keeps
family backups ("host"), starts the backup service (compose/family-nest.yaml) on this
server's Tailscale address. FAMILY-NEST.md is the guide.

It runs right after Tailscale and the drives, before the apps: on a server that replaces
one that was backed up to a nest, setup offers to restore its folders from there (the
Recovery Kit, from a USB key or typed), so the apps start with them in place."""

import json
import os
import subprocess
import time
from pathlib import Path

import guided_setup
import native_runtime
from translatable import as_given, counted, filled, listed, number, technical
import questions
from neko_common import (
    EXTRA_MOUNTS,
    SHARED,
    with_stop,
    SYSTEMD_UNITS,
    atomic_json,
    atomic_write,
    check_units,
    compose_up,
    ensure_directory,
    extra_drives,
    json_object,
    mount_path,
    nest_enabled,
    safe_path,
    verify_storage,
    write_units,
)

DEPENDENCIES = ['storage', 'docker', 'tailscale']
DESCRIPTION = 'Family Nest: backups to and from a family member\'s NekoServer over Tailscale'

TITLE = 'Family Nest'
NEST = SHARED['nest']
SETTINGS = Path(NEST['settings'])
JOB = NEST['unit'] + '.service'  # nekoserver-nest@.service, one instance per job
TICK_TIMER = NEST['timer']
TICK = NEST['unit'] + 'tick.service'
MOUNTS = NEST['mounts_unit']
PROJECT = NEST['project']
MANIFEST = 'compose.yaml'
# Where setup mounts a USB key, read-only, to look for a Recovery Kit on it.
KIT_MOUNTS = Path('/run/nekoserver-kit')
# In the nest's client folder: the last restore's result, and the mark the job keeps while
# setup's restore into the folders' own places has not completed.
RESTORE_RESULT = 'restore.json'
ORIGINAL_RESTORE = 'restore-original.json'
UNITS = (JOB, TICK_TIMER, MOUNTS)


def wanted_sides(config):
    """(keeps family backups here, backs this home up to a nest). Both on with the
    switch; "family_nest": {"host": false} leaves the backup service out."""
    section = config.get('family_nest', {})
    section = section if isinstance(section, dict) else {}
    return section.get('host', True) is not False, section.get('client', True) is not False


def folders(config):
    """(the project folder of the backup service, its login folder) on the app SSD."""
    data = mount_path(config['data_mount'])
    return data / 'compose' / PROJECT, data / NEST['folder'] / 'auth'


def compose(manifest):
    return ['docker', 'compose', '-f', str(manifest), '-p', PROJECT]


def render(template, values):
    """The Compose file with this server's values in place of ${NEKO_...:-default}."""
    import re

    def value(match):
        if match.group(1) not in values:
            raise RuntimeError(f'the Family Nest template has no value for {match.group(1)}')
        return values[match.group(1)]

    return re.sub(r'\$\{NEKO_([A-Z_]+)(?::-[^}]*)?\}', value, template)


def tailscale_address(run=subprocess.run):
    """(this server's Tailscale IPv4 address, its Tailscale name), or (None, None) when
    Tailscale is not connected."""
    try:
        status = run(['tailscale', 'status', '--json'], text=True, capture_output=True, timeout=20, check=False)
        found = json.loads(status.stdout) if status.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None
    me = found.get('Self') or {}
    ipv4 = next((ip for ip in me.get('TailscaleIPs') or [] if ip.count('.') == 3), None)
    return ipv4, (me.get('DNSName') or '').rstrip('.') or None


SYSTEM_RESTIC = '/usr/bin/restic'
RELEASE = NEST['restic_release']


def restic_version(program, run=subprocess.run):
    """(major, minor, patch) from `restic version` ("restic 0.18.1 compiled with ..."),
    or None when it is not there or says something else."""
    try:
        said = run([str(program), 'version'], text=True, capture_output=True, timeout=30, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    words = said.split()
    if len(words) < 2 or words[0] != 'restic':
        return None
    try:
        return tuple(int(part) for part in (words[1].split('.') + ['0', '0'])[:3])
    except ValueError:
        return None


def numbers(version):
    return tuple(int(part) for part in version.split('.'))


def download(url, timeout=300):
    import urllib.request

    with urllib.request.urlopen(url, timeout=timeout) as answer:  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected - restic's fixed GitHub https address from shared.json; the caller checks its SHA-256
        return answer.read()


# restic is the program that makes the nest's backups.
RESTIC_MISSING = (
    '{title}: restic, the program that makes its backups, is not installed. Setup downloads restic {version} from its makers '
    'on GitHub.'
)
RESTIC_OLD = (
    '{title}: restic, the program that makes its backups, is version {found} on this Linux, and Family Nest needs {needed} or '
    'newer. Setup downloads restic {version} from its makers on GitHub.'
)


def packages(family):
    """The system's packages Family Nest needs. restic is left out when this run can't install it
    (host.Arch, in an add from the dashboard or an upgrade): restic_program then downloads its
    official release, and a later setup run in a terminal installs the system's own."""
    if family.adds_new_packages() or family.installed('restic'):
        return ['restic', 'openssl']
    return ['openssl']


def restic_program(log, run=subprocess.run, fetch=download, release=RELEASE, system=SYSTEM_RESTIC):
    """The restic Family Nest uses: the system's own when it is new enough, else restic's
    official release from GitHub (shared.json "restic_release"), checked against its
    fixed checksum and kept at its path. Family Nest needs restic 0.16.0 or newer (for its
    exit codes), and some Linux releases ship older ones (Debian 12 has 0.14.0)."""
    import bz2
    import hashlib

    wanted = numbers(NEST['minimum_restic'])
    found = restic_version(system, run)
    if found and found >= wanted:
        return system
    kept = Path(release['path'])
    if restic_version(kept, run) == numbers(release['version']):
        return str(kept)
    log(
        filled(
            RESTIC_MISSING if found is None else RESTIC_OLD,
            title=TITLE,
            found=technical('.'.join(map(str, found or ()))),
            needed=technical(NEST['minimum_restic']),
            version=technical(release['version']),
        )
    )
    try:
        packed = fetch(release['url'])
    except OSError as problem:
        raise RuntimeError(
            f'Setup could not download restic {release["version"]}, the program that makes Family Nest\'s backups. Check the '
            f'internet connection, then run  sudo bash install.sh  again. The error: {problem}'
        ) from problem
    if hashlib.sha256(packed).hexdigest() != release['sha256']:
        raise RuntimeError(
            f'The download of restic {release["version"]}, the program that makes Family Nest\'s backups, is damaged or is '
            'not the published one (its checksum differs), so setup did not use it. Run  sudo bash install.sh  again later.'
        )
    ensure_directory(kept.parent, 0o755)
    atomic_write(kept, bz2.decompress(packed), 0o755)
    if restic_version(kept, run) != numbers(release['version']):
        raise RuntimeError(
            f'restic {release["version"]}, the program that makes Family Nest\'s backups, does not start on this server, so '
            f'Family Nest is not set up. Run setup again. If this comes back, report it with a bug report. (It is at {kept}.)'
        )
    return str(kept)


def address_kept(path=SETTINGS):
    """(address, name) of the nest's last settings, when it kept family backups, or None."""
    host = json_object(path).get('host')
    if isinstance(host, dict) and host.get('enabled') and host.get('address'):
        return str(host['address']), str(host.get('host_name') or '')
    return None


def settings(config, address, name, manifest, auth, restic=SYSTEM_RESTIC):
    """What the runtime's nest job and the control service read (SETTINGS)."""
    host, client = wanted_sides(config)
    auth_file = auth / '.htpasswd'
    found = {
        'data_mount': config['data_mount'],
        'media_mount': config.get('media_mount') or config['data_mount'],
        'restic': restic,
        'tailscale': 'tailscale',
        'client': {'enabled': client},
        'host': {'enabled': bool(host and address)},
    }
    if host and address:
        found['host'].update(
            {
                'address': address,
                'host_name': name or '',
                'port': NEST['port'],
                'auth_file': str(auth_file),
                # The login of a new slot: its password on standard input, only the hash kept.
                'htpasswd': ['docker', 'exec', '-i', NEST['container'], 'htpasswd', '-iB', '/auth/.htpasswd'],
                'start': [*compose(manifest), 'up', '-d'],
            }
        )
    return found


def definitions(config, binary, guard):
    """The job's service (one instance per job: nekoserver-nest@tick.service, @backup,
    @restore...), the timer that looks every 10 minutes for a backup or a maintenance that
    is due, and the service that mounts the host's slots at every start, before Docker."""
    data, media = config['data_mount'], config.get('media_mount') or config['data_mount']
    needs = f'RequiresMountsFor={data} {media}\n'
    return {
        # The jobs need the app SSD only: this home's backups never touch the media drive,
        # and a missing one kept them from starting at all. The nest's jobs check the media
        # drive themselves (a slot not mounted is said, and tried again).
        JOB: (
            '[Unit]\nDescription=NekoServer Family Nest (%i)\n'
            + f'RequiresMountsFor={data}\n'
            + 'After=network-online.target tailscaled.service docker.service\nWants=network-online.target\n'
            '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n'
            f'ExecStart={binary} nest --config {guard} --job %i\n'
        ),
        TICK_TIMER: (
            '[Unit]\nDescription=NekoServer Family Nest backups and maintenance that are due\n'
            f'[Timer]\nOnBootSec=3min\nOnCalendar=*:0/10\nUnit={TICK}\n'
            '[Install]\nWantedBy=timers.target\n'
        ),
        MOUNTS: (
            '[Unit]\nDescription=NekoServer Family Nest slots\n' + needs + 'Before=docker.service\n'
            '[Service]\nType=oneshot\nRemainAfterExit=yes\n'
            f'ExecStart={binary} nest --config {guard} --job mount\n'
            '[Install]\nWantedBy=multi-user.target\n'
        ),
    }


def retire_all(ctx):
    from modules._schedules import retire

    retire([SYSTEMD_UNITS / name for name in (TICK_TIMER, MOUNTS)], subprocess.run)
    # A job at work or waiting to try again (for hours) would otherwise go on uploading.
    subprocess.run(['systemctl', 'stop', NEST['unit'] + '*.service'], capture_output=True, timeout=300, check=False)
    job = safe_path(SYSTEMD_UNITS / JOB)
    if job.exists():
        job.unlink()
    manifest = folders(ctx.config)[0] / MANIFEST
    if manifest.exists():
        subprocess.run([*compose(manifest), 'down'], capture_output=True, timeout=300, check=False)
    unmount_slots(ctx)


def unmount_slots(ctx, mounts=None, run=subprocess.run):
    """The slots unmounted once the backup service is down, so switching off does not leave
    them mounted until the next restart. Their images and backups are kept."""
    folder = Path(mounts or NEST['mounts'])
    if not folder.is_dir():
        return
    for slot in sorted(folder.iterdir()):
        if slot.is_dir() and os.path.ismount(slot):
            done = run(['umount', str(slot)], capture_output=True, text=True, timeout=120, check=False)
            if done.returncode != 0:
                ctx.log(
                    f'{TITLE}: one space for a family member ({slot}) could not be closed now. It closes at the next '
                    f'restart. umount said: {(done.stderr or "").strip()[:200]}'
                )


# What the step would do (a run without --apply), by what this server does in the nest.
PLANNED = {
    (True, True): (
        "backs this home's chosen folders up to a family member's server, and keeps family members' backups here, "
        'served on Tailscale addresses only'
    ),
    (False, True): "backs this home's chosen folders up to a family member's server",
    (True, False): "keeps family members' backups here, served on Tailscale addresses only",
    (False, False): '',
}


def planned(host, client):
    """What the step would do, in words (a run without --apply)."""
    return PLANNED[(bool(host), bool(client))]


def start_service(ctx, address, manifest, auth):
    """The backup service (rest-server), in the network of the nest's own Tailscale
    machine, and on this server's Tailscale address for slots paired before."""
    template = (Path(__file__).resolve().parents[1] / 'compose' / 'family-nest.yaml').read_text(encoding='utf-8')
    # Who the nest machine is in Tailscale: kept, so it stays the same machine.
    machine = auth.parent / 'tailscale'
    ensure_directory(machine, 0o700)
    values = {
        'NEST_BIND': address,
        'NEST_PORT': str(NEST['port']),
        'NEST_MOUNTS': NEST['mounts'],
        'NEST_AUTH': str(auth),
        'NEST_TAILSCALE': str(machine),
    }
    atomic_write(manifest, render(template, values), 0o600)
    # The logins' hashes: root's alone (rest-server reads them as root in its container).
    auth_file = safe_path(auth / '.htpasswd')
    if not auth_file.exists():
        atomic_write(auth_file, '', 0o600)
    else:
        auth_file.chmod(0o600)  # an older install made it 0640
    compose_up(compose(manifest), TITLE, ctx.log)


def stop_service(ctx, manifest):
    """Keeping family backups switched off while backing up to a nest stays on: the backup
    service stops, so no family member's login reaches this server any more. The slots and
    their backups stay on the media drive, so switching it back on needs no new setup."""
    if manifest.exists():
        done = subprocess.run([*compose(manifest), 'down'], capture_output=True, timeout=300, check=False)
        if done.returncode == 0:
            ctx.log(
                f'{TITLE}: this server no longer takes backups from family members. Their spaces and backups stay on the '
                'media drive.'
            )


def slots_kept(config):
    """The slots this server keeps for other homes (the runtime's host/slots.json)."""
    found = json_object(nest_folder(config) / 'host' / 'slots.json').get('slots') or []
    return [slot for slot in found if isinstance(slot, dict) and slot.get('id')]


def confirmed_stop(ctx, prompt=None):
    """Before the backup service stops on a server that keeps other homes' backups: their
    slots named, and "switch off" typed (in the window or the terminal). Those homes then
    lose their copy away from home until it is back on. Not asked again once the service is
    retired (its timer gone); an unattended run (an upgrade) never stops it, and says so."""
    slots = slots_kept(ctx.config)
    if not slots or not (SYSTEMD_UNITS / TICK_TIMER).exists():
        return
    names = listed([space_words(slot) for slot in slots])
    keep_on = (
        "Family Nest was not switched off. To keep it on, switch it on again on setup's first page, under Optional extras. "
        'To switch it off, run  sudo bash install.sh  and type switch off when setup asks.'
    )
    if not guided_setup.interactive(ctx):
        raise RuntimeError(
            f'This server keeps Family Nest backups for other homes ({names}), so setup switches it off only when a person '
            f'confirms it. {keep_on}'
        )
    try:
        answer = questions.ask('nest_switch_off', prompt, slots=names)
    except EOFError:
        answer = ''
    if answer.strip().lower() != 'switch off':
        raise RuntimeError(keep_on)


def space_words(slot):
    """One family member's space in a list: their name (or "a family member") and its size."""
    if slot.get('name'):
        return filled('{name} ({size} GB)', name=as_given(slot['name']), size=slot.get('quota_gb'))
    return filled('a family member ({size} GB)', size=slot.get('quota_gb'))


def switched_off(ctx, prompt=None):
    """Family Nest is off: its schedule and backup service are retired (their data kept)."""
    if ctx.apply:
        confirmed_stop(ctx, prompt)
        retire_all(ctx)
    ctx.log(f"{TITLE}: off. You can switch it on on setup's first page, under Optional extras.")


def backup_service(ctx, host, address, manifest, auth):
    """The backup service for family members: started when this server keeps their backups
    and has a Tailscale address, stopped when it no longer keeps them."""
    if host and address:
        start_service(ctx, address, manifest, auth)
    elif not host:
        confirmed_stop(ctx)
        stop_service(ctx, manifest)
    else:
        ctx.log(
            f'{TITLE}: Tailscale is not connected, so this server cannot take backups from family members yet. Connect '
            'Tailscale, then run setup again.'
        )


def run(ctx):
    if not nest_enabled(ctx.config):
        switched_off(ctx)
        return
    host, client = wanted_sides(ctx.config)
    definitions(ctx.config, '/placeholder/runtime', SETTINGS)
    if not ctx.apply:
        ctx.log(
            filled(
                "{title}: {planned}. You set it up on the dashboard's Family Nest page.",
                title=TITLE,
                planned=planned(host, client),
            )
        )
        return
    verify_storage(ctx.config)
    import host as host_os

    family = host_os.current()
    family.install(packages(family))
    restic = restic_program(ctx.log)
    binary = native_runtime.deploy_on_ssd(ctx.config)
    address, name = tailscale_address() if host else (None, None)
    kept = None if address or not host else address_kept(SETTINGS)
    # Before the nest's folders and its settings in /etc are written: what is missing of them
    # says that a drive is new. Saved at once, so a run cut off on the way still asks.
    answer = restore_answer(ctx.config)
    if answer is not saved_restore_answer(ctx.config):
        mark_restore_offered(ctx, answer)
    project, auth = folders(ctx.config)
    manifest = project / MANIFEST
    new = not auth.parent.exists()
    for folder in (project, auth):
        ensure_directory(folder, 0o700)
    ensure_directory(NEST['mounts'], 0o755)
    if new:
        # The Family Nest page writes in the nest folder through the dashboard's control
        # service, which may only once it has started again with the folder there.
        from modules import dashboard

        dashboard.restart_control(ctx.log)
    if kept:
        # Tailscale down while setup runs again: the nest keeps its address and its running
        # backup service. Written without one, the nest side would be switched off quietly
        # (the slots leave the page, the daily tidy-up stops) while rest-server goes on.
        address, name = kept
        ctx.log(
            f'{TITLE}: Tailscale is not connected now. The nest keeps its address ({address}), and backups work again once '
            'Tailscale is connected.'
        )
    else:
        backup_service(ctx, host, address, manifest, auth)
    ensure_directory(SETTINGS.parent, 0o700)
    atomic_json(SETTINGS, settings(ctx.config, address, name, manifest, auth, restic))
    units = definitions(ctx.config, binary, SETTINGS)
    check_units(units, TITLE)
    write_units(units)
    subprocess.run(['systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=30)
    subprocess.run(['systemctl', 'enable', MOUNTS], check=True, capture_output=True, timeout=30)
    backups_after_restore(ctx, client, binary)
    ctx.log(ready_message(bool(host and address)))


def backups_after_restore(ctx, client, binary):
    """The restore question asked (on a home server set up in a terminal), then the timer
    of the nest's backups started."""
    # Only once the restore question is answered: the timer's first backup would otherwise
    # list a snapshot of only the surviving folders as the newest restore point. Setup
    # stopped with its restore unfinished still keeps the nest's side going: this home's
    # backups wait for that restore (runtime nest client.rs tick).
    timer_on = ['systemctl', 'enable', '--now', TICK_TIMER]
    try:
        if client and guided_setup.interactive(ctx):
            restore_question(ctx, binary)
    except BaseException:
        if unfinished_restore(nest_folder(ctx.config)):
            subprocess.run(timer_on, check=True, capture_output=True, timeout=30)
        raise
    subprocess.run(timer_on, check=True, capture_output=True, timeout=30)


def restore_question(ctx, binary):
    """The restore offered when the question is due; a paired server otherwise waits for its
    restore at work."""
    if restore_asked(ctx.config):
        offer_restore(ctx, binary)
    elif paired(ctx.config):
        wait_for_running_restore(ctx)


def saved_restore_answer(config):
    """What the settings file says of the restore question: True (answered, or the restore
    has started), False (to be asked again, also on a paired server), None (never answered)."""
    return config.get('family_nest', {}).get('restore_offered')


def restore_answer(config, new_apps_drive=False):
    """The saved answer as far as it still holds: it may be about a drive that is gone.
    `new_apps_drive`: another apps drive is chosen, and not yet in the old one's place."""
    # Every run of this step makes the login folder on the apps drive. Without it the drive is
    # new, and the pairing with the nest went with the old one.
    if new_apps_drive or not folders(config)[1].is_dir():
        return None
    # A new system drive, the apps drive kept: the nest's settings in /etc are not there yet.
    # A folder renamed or a USB disk unplugged later is not a new server.
    if not SETTINGS.exists() and folders_missing(config) and not unfinished_restore(nest_folder(config)):
        return False
    # Also when nobody waited for the restore (setup stopped with Ctrl+C).
    if restored_in_part(nest_folder(config)):
        return False
    return saved_restore_answer(config)


def restored_in_part(folder):
    """Setup's last restore into the folders' own places left some out: their drive was not on
    this server, or had no room. A complete restore, or a "no", replaces this result."""
    last = json_object(folder / 'client' / RESTORE_RESULT)
    return last.get('original') is True and last.get('state') == 'completed' and bool(last.get('left_out'))


def restore_asked(config, new_apps_drive=False):
    """Setup asks whether to restore from a Family Nest. Its review says so by this too
    (explanations.asked_during), so the review and the step agree."""
    if not wanted_sides(config)[1]:
        return False
    answer = restore_answer(config, new_apps_drive)
    return answer is False or (answer is None and (new_apps_drive or not paired(config)))


READY = "{title}: installed. Set it up on the dashboard's Family Nest page (it asks for your PIN)."
READY_TO_KEEP = (
    "{title}: installed. Set it up on the dashboard's Family Nest page (it asks for your PIN). The nest has a Tailscale "
    'machine of its own: the page signs it in once, then shows the address your family members use.'
)


def ready_message(keeps):
    """The step's last line: the nest is ready, and, when it keeps backups (its backup
    service running), where new slots are made: at the nest's own Tailscale machine, which
    the Family Nest page signs in."""
    return filled(READY_TO_KEEP if keeps else READY, title=TITLE)


# ---- restoring this home's folders on a new server, during setup


def nest_folder(config):
    """The nest's own folder on the app SSD (the runtime's nest::Place)."""
    return mount_path(config['data_mount']) / NEST['folder']


def paired(config):
    return (nest_folder(config) / 'private' / 'client.json').exists()


def folders_missing(config):
    """A folder chosen for the backups to the nest is not on this server. A folder on a
    drive of NekoServer's that is away does not count: restored now, it would be written
    under that drive's empty mount folder, onto the system disk."""
    chosen = json_object(nest_folder(config) / 'client' / 'settings.json').get('folders') or []
    drives = [Path(config['media_mount'])] if config.get('media_mount') else []
    drives += [EXTRA_MOUNTS / name for name in extra_drives(config)]
    away = [drive for drive in drives if not os.path.ismount(drive)]
    # The folders are this server's own saved choice (the Family Nest page checks each one
    # before it saves it), and only whether one exists is asked.
    return any(
        isinstance(folder, str) and not Path(folder).exists()  # NOSONAR
        for folder in chosen
        if not any(Path(str(folder)).is_relative_to(drive) for drive in away)
    )


def job(name, wait=True):
    """Run the nest job `name` (nekoserver-nest@<name>.service); True when it succeeded."""
    unit = f'{NEST["unit"]}{name}.service'
    command = ['systemctl', 'start', *([] if wait else ['--no-block']), unit]
    return subprocess.run(command, capture_output=True, timeout=3600, check=False).returncode == 0


def found_kits(binary, run=subprocess.run):
    """The USB keys with a Recovery Kit on them: [{"kit", "label", "size"}] (nest-kit
    --find mounts the ones not mounted, read-only, under KIT_MOUNTS to look)."""
    done = run([str(binary), 'nest-kit', '--find', str(KIT_MOUNTS)], text=True, capture_output=True, timeout=300)
    kits = []
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        try:
            kits.append(json.loads(line))
        except ValueError:
            continue
    return [kit for kit in kits if isinstance(kit, dict) and kit.get('kit')]


def forget_kits():
    """Unmount the USB keys setup mounted to look for a kit."""
    if not KIT_MOUNTS.is_dir():
        return
    for mount in KIT_MOUNTS.iterdir():
        subprocess.run(['umount', str(mount)], capture_output=True, timeout=60, check=False)
        try:
            mount.rmdir()
        except OSError:
            pass


def opened_kit(binary, kit, passphrase, run=subprocess.run):
    """The invite inside the Recovery Kit file `kit`, or None when the passphrase is wrong
    (the passphrase goes on standard input, never on the command line)."""
    done = run(
        [str(binary), 'nest-kit', '--kit', str(kit)],
        input=passphrase + '\n',
        text=True,
        capture_output=True,
        timeout=120,
    )
    text = done.stdout.strip()
    return text if done.returncode == 0 and text.startswith(NEST['invite_prefix']) else None


def kit_label(kit):
    size = kit.get('size') or 0
    name = kit.get('label') or 'USB key'
    name = f'{name} ({size / 1e9:.0f} GB)' if size >= 1e9 else name
    return f"{name}, kit saved {kit['saved']}" if kit.get('saved') else name


def typed_kit(ask=None):
    """The kit's text, typed or pasted; '' when left."""
    with questions.shown('nest_kit_text'):
        return guided_setup.private_entry(
            questions.terminal('nest_kit_text'),
            lambda v: v.startswith(NEST['invite_prefix']),
            'That is not a Recovery Kit. The text of one starts with NEST1-. Copy it again and paste it.',
            ask=ask,
        )


def unlocked_kit(ctx, binary, kit, ask=None):
    """The invite in the kit file `kit`, its passphrase asked up to three times; None when left."""
    for _ in range(3):
        with questions.shown('nest_kit_passphrase'):
            passphrase = guided_setup.private_entry(
                questions.terminal('nest_kit_passphrase'), bool, '', ask=ask, exact=True
            )
        if not passphrase:
            return None
        text = opened_kit(binary, kit, passphrase)
        if text:
            return text
        ctx.log('That passphrase does not open this kit. Type it again, exactly as it was chosen.')
    return None


def invite_from_kit(ctx, binary, prompt=None, ask=None):
    """The invite of this home's Recovery Kit, from a USB key or typed; None when left."""
    for _ in range(5):
        kits = {str(n): kit for n, kit in enumerate(found_kits(binary), 1)}
        choices = [(n, 'USB key: ' + kit_label(kit)) for n, kit in kits.items()]
        choices += [('t', 'I will type the kit'), ('r', questions.REFRESH_USB_KEYS), ('s', 'Skip the restore')]
        try:
            answer = questions.ask('nest_kit_where', prompt, choices=choices).strip().lower()
        except EOFError:
            answer = 's'
        if answer == 's':
            return None
        text = typed_kit(ask) if answer == 't' else None
        if answer in kits:
            text = unlocked_kit(ctx, binary, kits[answer]['kit'], ask)
        if text:
            return text
    return None


WITH_FILES = {'one': '{label} ({count} file, {size} GB)', 'other': '{label} ({count} files, {size} GB)'}


def restore_point_label(point):
    """A restore point with every folder it puts back in its place, none left unnamed: the
    nest's own key can add a restore point too. With how many files and how much it holds
    (restic 0.17 notes it), so a nearly empty one made since a rebuild is told from a full
    one, and those made by this server since it was paired say so."""
    when = str(point.get('time', ''))[:16].replace('T', ' ')
    label = filled(
        '{when}: {folders}',
        when=when,
        folders=listed([technical(str(path)) for path in point.get('paths') or []], 'plain'),
    )
    if isinstance(point.get('files'), int) and isinstance(point.get('bytes'), int):
        size = f"{point['bytes'] / 1e9:.1f}"
        label = counted(point['files'], WITH_FILES, label=label, count=number(point['files']), size=size)
    if point.get('since_pairing') is True:
        label = filled('{label} (made by this server since it was paired)', label=label)
    # Listed last by the runtime (client.rs restore_points): made by a server whose clock
    # was wrong, or added by someone else with this home's key.
    if point.get('future'):
        return filled('{label} (DATED IN THE FUTURE: choose it only if you know why)', label=label)
    return label


def offer_restore(ctx, binary, prompt=None, ask=None):
    """Setup's "Restore from a Family Nest": pair with the nest the Recovery Kit names,
    test the connection, choose a restore point and start restoring it in the background.
    Asked once (restore_asked); the dashboard's Family Nest page does all of it later too."""
    wanted = questions.yes_no('nest_restore', prompt)
    if not wanted:
        declined_restore(ctx)
        return
    folder = nest_folder(ctx.config)
    # Setup's restore into the folders' own places started and did not finish (the job keeps
    # restore-original.json until it completes): setup does not go on to start the apps on
    # half-restored folders.
    retry = unfinished_restore(folder) and paired(ctx.config)
    # Marked once the restore has started (start_restore below), not at "yes": after Ctrl+C
    # at the kit, or a pairing that failed, setup must ask again. A server paired already
    # (the nest did not answer at an earlier run) uses its pairing.
    if not paired(ctx.config) and not paired_from_kit(ctx, binary, folder, prompt, ask):
        return
    points = restore_points(ctx, folder, retry)
    if points is None:
        return
    if not points:
        mark_restore_offered(ctx)
        forget_own_restore(folder)
        ctx.log(f'{TITLE}: the family nest has no backup of this home yet, so there is nothing to restore.')
        return
    point = chosen_restore_point(ctx, points, prompt)
    if point is None:
        if retry:
            return not_restored(ctx, retry, 'no backup was chosen')
        ctx.log(f"{TITLE}: nothing is restored now. You can restore later on the dashboard's Family Nest page.")
        say_backups_wait(ctx, folder)
        return
    paths = [p for p in point.get('paths') or [] if isinstance(p, str)]
    # One restore runs at a time: setup would otherwise wait for the dashboard's restore
    # into a new folder, take its end as its own, and start the apps on its folders.
    if restore_running():
        return not_restored(
            ctx, retry, "a restore started on the dashboard's Family Nest page is running, and it must finish first"
        )
    start_restore(folder, point)
    mark_restore_offered(ctx)
    ctx.log(
        filled(
            '{title}: restoring {folders}. A big backup can take hours. Setup starts the apps when the restore is done, '
            'so they find their files in place. You can press Ctrl+C to stop setup: the restore goes on, and when you run '
            'setup again it starts the apps once the restore is done.',
            title=TITLE,
            folders=listed([technical(path) for path in paths]),
        )
    )
    said_how_it_ended(ctx, waited_for_restore(ctx, folder))


def restore_points(ctx, folder, retry):
    """The restore points the nest keeps of this home, once the connection to it is
    tested; None when the nest did not answer or could not list them (not_restored)."""
    ctx.log(f'{TITLE}: testing the connection to the family nest...')
    job('check')
    check = json_object(folder / 'client' / 'check.json')
    if check.get('result') != 'ok':
        not_restored(ctx, retry, check.get('message') or 'the family nest did not answer')
        return None
    job('snapshots')
    listed = json_object(folder / 'client' / 'snapshots.json')
    points = listed.get('snapshots') or []
    # A failed listing (a slow relay, a lock on the nest) is said as such, never as "no
    # backup of this home yet", which would make the person think their backups are gone.
    if listed.get('error') and (listed.get('error_at') or 0) >= (listed.get('at') or 0):
        not_restored(ctx, retry, f'the nest could not list the backups of this home ({listed["error"]})')
        return None
    return points


def say_backups_wait(ctx, folder):
    """Said when setup does not restore while the nest holds restore points from before
    this server was paired with it: the backups to it wait (runtime nest client.rs
    pairing), so they never push those restore points out."""
    if json_object(folder / 'client' / 'pairing.json').get('old_points') == 'held':
        ctx.log(
            f'{TITLE}: the family nest holds backups from before this server was paired with it. New backups start only '
            "after you restore those, or press Start new backups on the dashboard's Family Nest page."
        )


def declined_restore(ctx):
    """The restore answered no: it is not asked about again."""
    folder = nest_folder(ctx.config)
    mark_restore_offered(ctx)
    say_backups_wait(ctx, folder)
    forget_own_restore(folder)


def forget_own_restore(folder):
    """Setup's earlier restore that did not finish, or left folders out, is not asked about
    again. A restore at work (from the dashboard's Family Nest page) keeps its result, which
    its card shows."""
    client = folder / 'client'
    (client / ORIGINAL_RESTORE).unlink(missing_ok=True)
    if not restore_running():
        (client / RESTORE_RESULT).unlink(missing_ok=True)


def paired_from_kit(ctx, binary, folder, prompt=None, ask=None):
    """Pair with the nest the Recovery Kit names; True once paired, False (said) when not."""
    try:
        text = invite_from_kit(ctx, binary, prompt, ask)
    finally:
        forget_kits()
    if not text:
        ctx.log(
            f"{TITLE}: nothing is restored now. You can restore with your Recovery Kit later, on the dashboard's Family "
            'Nest page.'
        )
        return False
    ensure_directory(folder / 'private', 0o700)
    atomic_write(folder / 'private' / 'pair-request.txt', text, 0o600)
    if not job('pair') or not paired(ctx.config):
        ctx.log(
            f'{TITLE}: this server could not connect to the nest with that Recovery Kit, so nothing is restored. Try the kit '
            "again on the dashboard's Family Nest page."
        )
        return False
    return True


def offered_points(points):
    """The ten newest `points`, and the newest one from before this server was paired with
    the nest when it is not among them: after nights of new backups the ten newest would
    all be this server's own, nearly empty ones, and the one to restore would be hidden."""
    offered = points[:10]
    before = next(
        (p for p in points if p.get('since_pairing') is False and not p.get('future')),
        None,
    )
    if before is not None and before not in offered:
        offered = offered[:9] + [before]
    return offered


def chosen_restore_point(ctx, points, prompt=None):
    """The restore point chosen of those offered (offered_points); None when skipped."""
    offered = offered_points(points)
    choices = [(str(n), restore_point_label(p)) for n, p in enumerate(offered, 1)]
    choices.append(('s', 'Skip the restore'))
    chosen = {str(n): point for n, point in enumerate(offered, 1)}
    # A typo is asked again (it dropped the restore at once); Enter or "s" skips it.
    answer = 's'
    for _ in range(3):
        try:
            answer = questions.ask('nest_restore_point', prompt, choices=choices).strip().lower()
        except EOFError:
            answer = 's'
        if answer in chosen or answer in ('s', ''):
            break
        ctx.log('Type one of the numbers listed, or s to skip the restore.')
    return chosen.get(answer)


def not_restored(ctx, retry, reason):
    """The nest did not answer, said, and the restore is offered again at the next setup run.
    On a `retry` of setup's restore into the folders' own places, setup stops as Ctrl+C stops
    it, before the apps start."""
    ctx.log(f"{TITLE}: {reason.rstrip('.')}.")
    if retry:
        ctx.log(
            'Setup stops here, so the apps do not start with only part of their files. Run  sudo bash install.sh  '
            'again once the family nest answers.'
        )
        raise KeyboardInterrupt
    mark_restore_offered(ctx, False)
    ctx.log(
        'The apps start now, without the restored files. Run  sudo bash install.sh  again once the family nest answers: '
        'setup offers the restore again. If the nest holds backups from before this server, new backups wait, so those '
        "stay, until you restore them or press Start new backups on the dashboard's Family Nest page."
    )


def wait_for_running_restore(ctx):
    """Setup stopped with Ctrl+C while the restore ran, and is run again on the paired
    server: the apps start only once the restore has ended. Setup's restore that ended
    without finishing meanwhile (a power cut, the connection lost) is said as such."""
    folder = nest_folder(ctx.config)
    if not unfinished_restore(folder):
        return
    # restore.json says the last restore, which may be one from the dashboard's Family Nest page.
    found = json_object(folder / 'client' / RESTORE_RESULT)
    mine = found.get('original') is True
    if mine and found.get('state') == 'running' and restore_running():
        ctx.log(f'{TITLE}: the restore is still running. Setup starts the apps when it is done.')
        said_how_it_ended(ctx, waited_for_restore(ctx, folder))
    else:
        said_how_it_ended(
            ctx, found if mine and found.get('state') == 'failed' else {'message': 'It stopped half way.'}
        )


def unfinished_restore(folder):
    """Setup's restore into the folders' own places has started and not completed yet."""
    return (folder / 'client' / ORIGINAL_RESTORE).exists()


def waited_for_restore(ctx, folder):
    """The restore's result, waited for. Ctrl+C stops setup (the apps must not start in
    folders still being restored) and leaves the restore at work."""
    try:
        return wait_for_restore(folder, ctx.log)
    except KeyboardInterrupt:
        ctx.log(
            f"{TITLE}: the restore goes on without setup, and the dashboard's Family Nest page says when it is done. Run  "
            'sudo bash install.sh  again then: it starts the apps.'
        )
        raise


RESTORED = '{title}: the restore is complete. {message} Backups to the nest go on with the folders this server has.'
# No word here of the backups: the message says when they wait (runtime nest client.rs completed).
RESTORED_IN_PART = '{title}: the restore is complete, but some folders were left out. {message}'


def said_how_it_ended(ctx, ended):
    """How the restore ended, said. The job itself chooses the restore's folders for
    the backups once it worked (runtime nest client.rs back_up_restored)."""
    if ended.get('state') == 'completed':
        # Folders left out (their drive or account is not on this server, or no room) are
        # named in the message.
        left_out = ended.get('left_out')
        if left_out:
            # Saved, because a later restore on the dashboard replaces this restore's result.
            mark_restore_offered(ctx, False)
        words = RESTORED_IN_PART if left_out else RESTORED
        ctx.log(filled(words, title=TITLE, message=ended.get('message') or ''))
    else:
        # Stopped as Ctrl+C stops setup: the apps must not start on half-restored folders.
        mark_restore_offered(ctx, False)
        ctx.log(
            f'{TITLE}: the restore did not finish. The error: {with_stop(ended.get("message") or "none was given")} Setup stops here, so the '
            'apps do not start with only part of their files. Run  sudo bash install.sh  again to go on with the restore. '
            'The files restored so far stay.'
        )
        raise KeyboardInterrupt


def mark_restore_offered(ctx, offered=True):
    """Setup asks about a restore no more (answered no, or the restore has started), or
    again (`offered` false: its restore did not finish or left folders out; None: a new
    apps drive)."""
    ctx.config.setdefault('family_nest', {})['restore_offered'] = offered
    guided_setup.save_settings(ctx)


def client_folder(folder, nest=''):
    """What this home keeps of its backups to one nest: the first ('') or a further one ("n2"), as
    the runtime names it (nest/mod.rs client)."""
    return folder / (f'client-{nest}' if nest else 'client')


def restore_job(nest=''):
    return f'restore.{nest}' if nest else 'restore'


def start_restore(folder, point, nest=''):
    """Ask the nest job to restore `point` into its folders' places. It is marked running
    first, as the dashboard's restore is, so the wait never takes an earlier restore's end
    for this one's."""
    client = client_folder(folder, nest)
    paths = [p for p in point.get('paths') or [] if isinstance(p, str)]
    atomic_json(client / 'restore-request.json', {'snapshot': point['id'], 'paths': paths, 'original': True})
    atomic_json(client / RESTORE_RESULT, {'state': 'running', 'original': True, 'started_at': int(time.time())})
    job(restore_job(nest), wait=False)


def restore_running(nest=''):
    """The restore job's service is starting or at work."""
    unit = f'{NEST["unit"]}{restore_job(nest)}.service'
    done = subprocess.run(['systemctl', 'is-active', unit], capture_output=True, text=True, timeout=30, check=False)
    return done.stdout.strip() in ('active', 'activating', 'deactivating', 'reloading')


STILL_RESTORING = {
    'one': '{title}: still restoring ({count} minute so far)...',
    'other': '{title}: still restoring ({count} minutes so far)...',
}


def restored_so_far(progress):
    """How far the restore is, said after "still restoring" ('' while it is not known).
    `progress` is restore.json's (runtime nest client.rs restore_progress)."""
    if not progress:
        return ''
    percent = int(progress['percent'] * 100)
    if progress['parts'] > 1:
        return ' ' + filled(
            'Part {part} of {parts}: {percent}% restored.',
            part=progress['part'],
            parts=progress['parts'],
            percent=percent,
        )
    return ' ' + filled('{percent}% restored.', percent=percent)


def wait_for_restore(
    folder, log, sleep=time.sleep, clock=time.monotonic, every=60, running=restore_running, nest='', shown=None
):
    """The restore job's result once it has ended (restore.json "completed" or "failed"),
    with a line now and then while it works. Setup waits for it: apps started while the
    restore runs in their folders would begin with empty data beside half-restored files,
    and restic would then overwrite what they had written. A job that is no longer at
    work without saying how it ended (it never started, or it was killed) ends the wait
    as failed. `shown`: told how far it is, each time it is looked at."""
    result = client_folder(folder, nest) / RESTORE_RESULT
    started = clock()
    said = started
    sleep(5)  # the job's unit takes a moment to start
    while True:
        found = json_object(result)
        if found.get('state') in ('completed', 'failed'):
            return found
        if not running():
            found = json_object(result)  # it may have ended just now
            if found.get('state') in ('completed', 'failed'):
                return found
            return {'state': 'failed', 'message': 'It stopped before it was done.'}
        if shown:
            shown(found.get('progress') or {})
        if clock() - said >= every:
            said = clock()
            log(
                counted(int((said - started) // 60), STILL_RESTORING, title=TITLE)
                + restored_so_far(found.get('progress'))
            )
        sleep(10)
