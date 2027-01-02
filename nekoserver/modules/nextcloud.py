"""Deploy private Nextcloud, PostgreSQL, Redis and its upstream cron worker."""

import json
import account_store
import app_replace
import bring_back
from translatable import as_given, counted, filled, technical
from translatable import listed as listing  # a local "listed" (occ's answer) is in listed_accounts
import neko_common
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from types import SimpleNamespace

import guided_setup
import nextcloud_anew
import nextcloud_restore

from neko_common import (
    LOCATIONS,
    cloud_files,
    files_root,
    atomic_json,
    atomic_write,
    checked_run,
    compose_up,
    ensure_directory,
    fetch,
    mounted_identity,
    safe_path,
    verify_storage,
    compose_image_override,
)
from recovery_tools import lock

# account_credentials: Nextcloud's administrator password is chosen there before it
# is installed (the other apps get their accounts afterwards, in the accounts step).
# bring_back: a rebuilt server's one question about its backups is answered there.
DEPENDENCIES = ['docker', 'recovery', 'account_credentials', 'bring_back']
DESCRIPTION = 'Install Nextcloud: your own cloud for files, calendars and contacts'
HTML, POSTGRES = 'appdata/nextcloud/html', 'appdata/nextcloud/postgres'  # under the data SSD
DEFINITION = 'compose/nextcloud'  # the folder of its Compose file, there too
COMPOSE_FILE = 'compose.yaml'
ROOT_UID = 0  # setup files must belong to root (tests run as a normal user)


def options(config):
    opts = config.get('nextcloud', {})
    if not isinstance(opts, dict) or type(opts.get('enabled', True)) is not bool:
        raise RuntimeError(
            '"nextcloud" in my-config.json must be a group of settings, {...}, and its "enabled" true or false. Setup stops '
            'until it is fixed.'
        )
    image = opts.get('image', 'auto')
    if image != 'auto' and (
        not isinstance(image, str) or not re.fullmatch(r'nextcloud:[1-9]\d(?:\.\d+){0,2}-apache', image)
    ):
        raise RuntimeError(
            '"image" under "nextcloud" in my-config.json must be "auto" or an Apache image with its version, such as '
            '"nextcloud:31-apache". Setup stops until it is fixed.'
        )
    hosts = opts.get('trusted_hosts', ['localhost', '127.0.0.1'])
    if (
        not isinstance(hosts, list)
        or not hosts
        or any(not isinstance(h, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*(?::\d{1,5})?', h) for h in hosts)
    ):
        raise RuntimeError(
            '"trusted_hosts" under "nextcloud" in my-config.json must be a list of names or addresses, such as '
            '["localhost", "127.0.0.1"], without * . Setup stops until it is fixed.'
        )
    url = opts.get('public_url', '')
    if url and (not isinstance(url, str) or not re.fullmatch(r'https://[A-Za-z0-9][A-Za-z0-9.-]*(?::\d{1,5})?', url)):
        raise RuntimeError(
            '"public_url" under "nextcloud" in my-config.json must be an address such as https://cloud.example.com, with '
            'nothing after the name (a port may follow). Setup stops until it is fixed.'
        )
    if not administrator_name_ok(opts.get('admin_user', 'admin')):
        raise RuntimeError(
            '"admin_user" under "nextcloud" in my-config.json must be the name of a Nextcloud account: at most 64 letters, '
            "digits, spaces and _ . @ ' -, not starting with -. Setup stops until it is fixed."
        )
    return opts


def resolve_image(value):
    if value != 'auto':
        return value
    answer = fetch(
        'https://api.github.com/repos/nextcloud/server/releases/latest',
        'Finding the current Nextcloud release',
        200000,
    )
    try:
        release = json.loads(answer)
    except ValueError:
        release = None  # a web page in its place (a proxy's, say), or a cut-off answer
    return image_for_release(release if isinstance(release, dict) else {})


def image_for_release(release):
    """Docker image for a fresh install. A brand-new major (x.0.0 or x.0.1) installs the
    previous major instead: Nextcloud advises waiting for early fixes, and the official
    Docker image can lag the GitHub release by days, which would fail the install."""
    match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', release.get('tag_name', ''))
    if not match or release.get('prerelease') or release.get('draft'):
        raise RuntimeError(
            'Setup could not find out which Nextcloud release is current, because GitHub gave no usable answer. Run setup again later.'
        )
    major, minor, patch = (int(x) for x in match.groups())
    if minor == 0 and patch < 2:
        major -= 1
    return f'nextcloud:{major}-apache'


def settings(config, image):
    """What my-config.json contributes to the Compose definition: the things a person may
    have changed since the install. A changed definition with the same settings comes
    from a new release and is applied."""
    opts = options(config)
    return {
        'image': image,
        'admin_user': opts.get('admin_user', 'admin'),
        'trusted_hosts': list(opts.get('trusted_hosts', ['localhost', '127.0.0.1'])),
        'public_url': opts.get('public_url', ''),
        'data_mount': str(config['data_mount']),
        # The drive that holds Nextcloud's files (the media drive unless setup put them on
        # the SSD, "locations").
        'media_mount': str(files_root(config, 'cloud')),
    }


# The administrator names setup makes up itself (account_store.generate): never a person's choice.
GENERATED_NAME = re.compile(r'neko_[0-9a-f]{12}')


def adopt_admin(opts, owned, chosen, persist, log):
    """Settings that do not name the installed administrator while the account store on the
    SSD does: made anew (Linux reinstalled, the SSD kept: they say "admin"), or made for an
    earlier server (another name setup made up). The installed name is taken back into
    my-config.json, so the install is recognised as this one; a name a person chose is left
    to the settings check. True when the name was taken."""
    named = opts.get('admin_user', 'admin')
    if not chosen or not (named == 'admin' or GENERATED_NAME.fullmatch(named)):
        return False
    installed = settings_of(owned).get('admin_user')
    if installed in (None, 'admin', named) or installed != chosen['username']:
        return False
    opts['admin_user'] = installed
    persist()
    log(
        "Nextcloud: my-config.json did not name the administrator of the Nextcloud on the apps drive. Setup put that name "
        'in it.'
    )
    return True


def real_administrator(named, login, listed):
    """The account that takes the place of `named`, the settings' administrator: the one
    `login` signs in to, spelled as Nextcloud lists it, when Nextcloud does not have `named`;
    else None. Nextcloud reads names without regard to capital letters."""
    accounts = {name.casefold(): name for name in listed}
    return None if named.casefold() in accounts else accounts.get(login.casefold())


ADMIN_TAKEN_OVER = (
    "Nextcloud: NekoServer's settings named an administrator this Nextcloud does not have ({before}), as after its "
    'accounts were brought back from a backup. Setup put the name of your saved login in them: {now}.'
)
ADMIN_NOT_CHECKED = (
    "Nextcloud: setup could not check that the administrator in NekoServer's settings is one Nextcloud has. Nothing was "
    'changed, and the next setup run checks again.'
)


def take_real_administrator(ctx):
    """The settings' administrator is one setup made up for this server, and the Nextcloud on
    it has other accounts (its database brought back from a backup by hand, RECOVERY.md):
    the name of the saved login, just verified as an administrator's (account_setup.py), goes
    into the settings Nextcloud was installed with and into my-config.json. Nextcloud is
    asked only when the two names differ, and nothing is changed in it. True when the name
    was taken over. Never during an upgrade: a release up to 2.0.0-rc.13, put back after it,
    stops at a Nextcloud whose installed settings name another administrator than its own."""
    if neko_common.upgrade_unfinished():
        return False
    config = ctx.config
    opts = options(config)
    login = account_store.get(config, 'nextcloud', verified=True)
    folder = Path(config['data_mount']) / DEFINITION
    manifest, managed = folder / COMPOSE_FILE, folder / 'managed.json'
    named = opts.get('admin_user', 'admin')
    if not login or login['username'] == named or not managed.is_file():
        return False
    try:
        listed = listed_accounts(compose_base(manifest, folder / '.env'))
    except RuntimeError:
        ctx.log(ADMIN_NOT_CHECKED)
        return False
    real = real_administrator(named, login['username'], listed)
    if real is None or not administrator_name_ok(real):
        return False
    # The installed settings first: a run cut off in between is finished by adopt_admin, for
    # a name setup made up.
    owned = json.loads(safe_path(managed).read_text())
    atomic_json(managed, {**owned, 'settings': {**settings_of(owned), 'admin_user': real}})
    opts['admin_user'] = real
    ctx.persist_config()
    ctx.log(filled(ADMIN_TAKEN_OVER, before=technical(named), now=as_given(real)))
    return True


# The files Nextcloud checks for at the top of its files folder before it serves anything
# (.ncdata since Nextcloud 31, .ocdata before).
DATA_MARKERS = ('.ncdata', '.ocdata')
WWW_DATA = 33
# Nextcloud's files folder, under the drive that holds it (neko_common.cloud_files): the one name, from shared.json.
FILES_FOLDER = LOCATIONS['cloud'][1][0]
# Setup's note, beside Nextcloud's settings on the SSD, that the files folder was given
# back on a new HDD and its accounts' folders are still to be made. Written before the
# folder is made and removed only once the accounts' folders exist and Nextcloud's file
# list was refreshed, so a setup cut off in between (Docker slow to answer, the terminal
# closed, a restart) finishes the job at its next run instead of skipping it.
RECOVERY_NOTE = 'files-folder-given-back.json'
RECOVERY_FORMAT = 'neko-nextcloud-files-given-back-v1'
# Setup's note, beside it, that this Nextcloud is new and the computers that sync with it
# were not told yet to keep their files (new_nextcloud). Written before the install starts
# and removed only once they are told, so an install cut off (a slow drive) is finished with
# it by a later run, and a Nextcloud set up long ago never tells them again.
NEW_NOTE = 'computers-not-told-yet.json'
NEW_FORMAT = 'neko-nextcloud-computers-not-told-v1'


def files_folder_given_back(config, log, note=None):
    """A Nextcloud already set up whose files folder on the HDD is missing or empty (a new
    HDD after the old one broke, say): the folder is made, given to Nextcloud (www-data)
    and marked as its files folder, so Nextcloud starts again, with no files; the way to
    get them back is said. `note` (RECOVERY_NOTE) is written first, naming the HDD, so
    the accounts' folders are still made when this setup stops before them. True when
    that was done."""
    media = files_root(config, 'cloud')
    files = safe_path(cloud_files(config))
    if files.is_dir() and any(files.iterdir()):
        return False
    if note is not None:
        identity = mounted_identity(media)
        atomic_json(
            safe_path(note),
            {'format': RECOVERY_FORMAT, 'filesystem': list(identity) if identity else None, 'at': time.time()},
        )
    ensure_directory(safe_path(files.parent), 0o755)
    ensure_directory(files, 0o750)
    for marker in DATA_MARKERS:
        (files / marker).write_text('# Nextcloud data directory\n')
        os.chown(files / marker, WWW_DATA, WWW_DATA, follow_symlinks=False)
    os.chown(files, WWW_DATA, WWW_DATA, follow_symlinks=False)
    log(
        'Nextcloud: its files folder on the media drive was empty, as on a new drive. Setup made it Nextcloud\'s own '
        'again, so Nextcloud starts with no files. To get yours back, run  sudo bash install.sh --recover  and choose '
        '"Nextcloud files", then upload them again in Nextcloud.'
    )
    return True


def recovery_pending(config, note, log):
    """Whether an earlier setup gave the files folder back on the HDD mounted now and
    stopped before making its accounts' folders. A note about another drive (the HDD
    replaced again since) is dropped: that drive's folder is given back on its own."""
    note = safe_path(note)
    if not note.exists():
        return False
    try:
        recorded = json.loads(note.read_text())
    except (OSError, ValueError):
        recorded = None
    identity = mounted_identity(files_root(config, 'cloud'))
    if not isinstance(recorded, dict) or recorded.get('filesystem') != (list(identity) if identity else None):
        note.unlink()
        return False
    log(
        "Nextcloud: an earlier setup stopped before it had made the accounts' folders on the new media drive. Setup "
        'finishes that now.'
    )
    return True


def files_folder_to_give_back(config, folder, log):
    """Whether this run gives the files folder back on a new HDD (files_folder_given_back),
    or finishes an earlier run that did and stopped before the accounts' folders."""
    note = folder / RECOVERY_NOTE
    return files_folder_given_back(config, log, note) or recovery_pending(config, note, log)


def finish_files_folder(base, config, folder, log):
    """The accounts' folders made on the new HDD and the file list refreshed; the note
    goes only then, so a failure in either leaves it for the next run."""
    account_folders_given_back(base, safe_path(cloud_files(config)), log)
    safe_path(folder / RECOVERY_NOTE).unlink(missing_ok=True)


# Nextcloud's own rule for an account name (lib/private/User/Manager.php): letters,
# digits, spaces and _.@-' ("Mary Smith", "o'brien"); never "." or ".." (a folder name).
ACCOUNT_NAME = re.compile(r"[a-zA-Z0-9 _.@'-]+")


def valid_account(name):
    return bool(ACCOUNT_NAME.fullmatch(name)) and name.strip() == name and name not in ('.', '..')


def administrator_name_ok(name):
    """A name the settings may give as Nextcloud's administrator: any an account can have (the
    real one can be an earlier server's, take_real_administrator), at most the 64 characters
    Nextcloud's database keeps, and never one occ would read as an option."""
    return isinstance(name, str) and len(name) <= 64 and not name.startswith('-') and valid_account(name)


# Said when Nextcloud can't be asked for its accounts: nothing is guessed, and the note
# (RECOVERY_NOTE) stays, so the next setup run makes their folders.
# Accounts whose folders on the new media drive are not ready yet, by their number.
FOLDERS_NOT_READY = {
    'one': (
        "Nextcloud: this account's folder on the new media drive is not ready, so its uploads may still be refused: "
        '{accounts}. Run  sudo bash install.sh  again: it tries again.'
    ),
    'other': (
        "Nextcloud: these accounts' folders on the new media drive are not ready, so their uploads may still be "
        'refused: {accounts}. Run  sudo bash install.sh  again: it tries them again.'
    ),
}
FOLDERS_MADE = {
    'one': 'Nextcloud: the folder of its {count} account is on the new drive again, so uploads work.',
    'other': 'Nextcloud: the folders of its {count} accounts are on the new drive again, so uploads work.',
}
MISSING_FOLDERS_MADE = {
    'one': 'Nextcloud: {count} account had no folder on the drive. Setup made it, so uploads to that account work.',
    'other': 'Nextcloud: {count} accounts had no folder on the drive. Setup made them, so uploads to those accounts work.',
}
# Nextcloud's first-start install ran out of time, by its minutes.
INSTALL_TOO_LONG = {
    'one': (
        'Nextcloud did not finish installing within {count} minute, so this part of setup stops here. It may only be slow: run setup '
        'again in a few minutes. If this comes back, its log says why:  sudo docker logs neko-nextcloud-nextcloud-1'
    ),
    'other': (
        'Nextcloud did not finish installing within {count} minutes, so this part of setup stops here. It may only be slow: run setup '
        'again in a few minutes. If this comes back, its log says why:  sudo docker logs neko-nextcloud-nextcloud-1'
    ),
}
NEW_NOT_TOLD = (
    'Nextcloud is new and empty. If a computer of yours synced with an earlier Nextcloud, copy its Nextcloud folder to '
    'another place before you connect it to this one. Otherwise its files could be deleted there.'
)
UNLISTED = (
    'Nextcloud did not say which accounts it has ({why}), so their folders on the new media drive were not made '
    'yet and uploads are still refused. Check that Nextcloud is running (sudo docker ps), then run  '
    'sudo bash install.sh  again: it finishes this.'
)


def account_names(accounts):
    """The account names in occ user:list's answer ({name: display name}), or None when it
    is not such a list. PHP writes an array whose keys are exactly 0, 1, 2... as a JSON
    list, so accounts named only "0", "1"... come as a list of their display names: their
    names are the positions then (read any other way, such an answer would look like no
    list of accounts, and their folders would never be made)."""
    if isinstance(accounts, list):
        return [str(position) for position in range(len(accounts))]
    if isinstance(accounts, dict):
        return [name for name in accounts if isinstance(name, str)]
    return None


def listed_accounts(base, run=subprocess.run, signed_in=False):
    """The account names Nextcloud lists (occ user:list); with `signed_in`, only those that
    have signed in at least once (see has_signed_in). A command that fails, does not
    answer or answers with something other than a list of accounts is an error, never an
    empty list: an empty list would make no folder and still say "uploads work again"."""
    info = ['--info'] if signed_in else []
    try:
        listed = run(
            base + ['exec', '-T', '-u', 'www-data', 'nextcloud', 'php', 'occ', 'user:list', *info, '--output=json'],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(UNLISTED.format(why='it did not answer within 2 minutes')) from None
    if listed.returncode != 0:
        raise RuntimeError(UNLISTED.format(why=f'occ user:list ended with error {listed.returncode}'))
    answer = neko_common.occ_json(listed.stdout)
    names = account_names(answer)
    if names is None:
        raise RuntimeError(UNLISTED.format(why='its answer was not a list of accounts'))
    # Every account gets its folder: one whose name Nextcloud itself would not accept is
    # named, never left out without a word (its uploads would stay refused).
    odd = [name for name in names if not valid_account(name)]
    if odd:
        raise RuntimeError(
            filled(
                UNLISTED,
                why=filled(
                    'it lists accounts whose names are not valid account names: {names}',
                    names=listing([technical(repr(name)) for name in odd]),
                ),
            )
        )
    if signed_in:
        details = answer if isinstance(answer, dict) else dict(zip(names, answer))
        return [name for name in names if has_signed_in(details[name])]
    return names


def has_signed_in(details):
    """Whether occ user:list --info says this account has signed in: its last_seen is a
    date ("never" before the first sign-in; 1970-01-01 in older Nextclouds)."""
    seen = details.get('last_seen') if isinstance(details, dict) else None
    return isinstance(seen, str) and seen not in ('', 'never') and not seen.startswith('1970-01-01')


def scan_errors(text):
    """The Errors count of `occ files:scan`'s summary table, or None when it shows none
    (its answer is then not one that says the scan worked)."""
    header = None
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if 'Errors' in cells:
            header = cells
        elif header and len(cells) == len(header) and cells[header.index('Errors')].isdecimal():
            return int(cells[header.index('Errors')])
    return None


def account_folders_given_back(base, files, log, run=subprocess.run):
    """After the files folder was given back empty, Nextcloud's database still lists what
    the old drive held: it takes each account's `files` folder for present, never makes
    it again, and refuses every upload ("Could not create path"; the monthly check's test
    file with it). Each account named by Nextcloud gets the folder on the new drive, it is
    checked to be there, and a scan of that account drops the old drive's listing. A scan
    can end with exit code 0 and errors in its table: an account counts as done only with
    the folder there and its scan's Errors at 0. The number of accounts done; an error
    (naming the accounts left) otherwise, so the recovery note stays for the next run."""
    named = listed_accounts(base, run)
    folders_made(base, files, named, run)
    log(counted(len(named), FOLDERS_MADE))
    return len(named)


def account_folders_missing(base, files, log, run=subprocess.run):
    """The same for each account Nextcloud's database lists as signed in before whose
    `files` folder is not on the drive at all: its database copy put back on a server
    whose HDD is new (RECOVERY.md, "Nextcloud's database"), where the files folder was
    never empty, so nothing was given back, and without its folder every upload of a
    restored account is refused. A folder that is there is never touched. An account that
    never signed in is left alone: Nextcloud makes its folder, with its welcome files, at
    the first sign-in. This runs on every setup run (an unattended upgrade too), so a
    failure is said and setup goes on, never stopped or rolled back for it. The number
    of folders made."""
    try:
        signed_in = listed_accounts(base, run, signed_in=True)
        missing = [name for name in signed_in if not os.path.lexists(files / name / 'files')]
        if missing:
            folders_made(base, files, missing, run)
    except RuntimeError as error:
        log(
            filled(
                'Nextcloud: setup could not check that every account has its folder on the drive, so uploads to one may '
                'be refused. Run setup again to check once more. {error}',
                error=str(error),
            )
        )
        return 0
    if missing:
        log(counted(len(missing), MISSING_FOLDERS_MADE))
    return len(missing)


def folders_made(base, files, names, run=subprocess.run):
    """Each account's `files` folder made (Nextcloud's own, 755) and its file list
    refreshed; an error naming the accounts left when one is not done. Synced computers are
    told first to keep their files: the refresh drops the files that are gone."""
    nextcloud_restore.computers_keep_their_files(base, run)
    left = []
    for name in names:
        folder = safe_path(files / name / 'files')
        ensure_directory(folder, 0o755, WWW_DATA, WWW_DATA)
        if not folder.is_dir() or folder.is_symlink():
            left.append(f'{name} (its folder could not be made)')
            continue
        why = scanned(base, name, run)
        if why:
            left.append(filled('{name} ({why})', name=as_given(name), why=why))
    if left:
        raise RuntimeError(counted(len(left), FOLDERS_NOT_READY, accounts=listing(left)))


def new_nextcloud(base, note, log):
    """A new, empty Nextcloud may take the place of an earlier server's, whose synced computers
    sign in to it again: they are told to keep their files. Setup goes on when that fails, and
    `note` (NEW_NOTE) stays, so the next run tells them."""
    try:
        nextcloud_restore.computers_keep_their_files(base)
    except RuntimeError:
        log(NEW_NOT_TOLD)
        return
    note.unlink(missing_ok=True)


def account_folders(base, config, folder, given_back, log):
    """The accounts' folders after Nextcloud is up: all of them made again when the files
    folder was given back (which tells synced computers too); none on a new Nextcloud; else,
    on one set up before, those its database lists and the drive lacks."""
    note = safe_path(folder / NEW_NOTE)
    if given_back:
        finish_files_folder(base, config, folder, log)
        note.unlink(missing_ok=True)
    elif note.exists():
        new_nextcloud(base, note, log)
    else:
        account_folders_missing(base, safe_path(cloud_files(config)), log)


SCAN_ERRORS = {'one': 'its file scan found {count} error', 'other': 'its file scan found {count} errors'}


def scanned(base, name, run=subprocess.run):
    """Why refreshing the file list of the account `name` did not work, or None."""
    argv = base + ['exec', '-T', '-u', 'www-data', 'nextcloud', 'php', 'occ', 'files:scan', '--', name]
    try:
        done = run(argv, capture_output=True, text=True, timeout=1800, check=False)
    except subprocess.TimeoutExpired:
        return 'its file scan did not finish within 30 minutes'
    if done.returncode != 0:
        return f'its file scan ended with error {done.returncode}'
    errors = scan_errors(done.stdout or '')
    if errors is None:
        return 'its file scan did not say how it went'
    return counted(errors, SCAN_ERRORS) if errors else None


def settings_changed(recorded, wanted):
    """What differs between the settings Nextcloud was installed with and the ones in
    my-config.json now, named for the refusal; '' when nothing does."""
    return listing(
        [
            filled(
                '{key}: {before} is now {now}',
                key=technical(key),
                before=technical(repr(recorded.get(key))),
                now=technical(repr(wanted.get(key))),
            )
            for key in wanted
            if recorded.get(key) != wanted.get(key)
        ],
        'plain',
    )


def after_drives_move(config, recorded, log):
    """Nextcloud's files moved from the Drives page (storage_jobs.moved_here): the drive
    they left, in the settings it was installed with, taken for the one the settings name
    now, so setup run again for that move brings its definition up to date instead of
    refusing. Any other change is still refused."""
    import storage_jobs

    moved = storage_jobs.moved_here(config, 'cloud')
    if not moved or recorded.get('media_mount') != str(moved[0]) or str(files_root(config, 'cloud')) != str(moved[1]):
        return recorded
    log(f'Nextcloud: its files are on {moved[1]} now, moved there on the Drives page.')
    return {**recorded, 'media_mount': str(moved[1])}


def settings_of(owned):
    """The settings an installed definition was made from: their record (managed.json),
    or, for an older install that has none, read back from the definition itself."""
    if isinstance(owned.get('settings'), dict):
        return owned['settings']
    app = owned.get('model', {}).get('services', {}).get('nextcloud', {})
    env = app.get('environment', {})
    volumes = app.get('volumes', [])
    data = volumes[0].split(':', 1)[0].rsplit('/appdata/nextcloud/html', 1)[0] if volumes else ''
    media = volumes[1].split(':', 1)[0].rsplit(f'/{FILES_FOLDER}', 1)[0] if len(volumes) > 1 else ''
    return {
        'image': owned.get('image'),
        'admin_user': env.get('NEXTCLOUD_ADMIN_USER', 'admin'),
        'trusted_hosts': env.get('NEXTCLOUD_TRUSTED_DOMAINS', '').split(),
        'public_url': env.get('OVERWRITECLIURL', ''),
        'data_mount': data,
        'media_mount': media,
    }


def model(config, image, first_admin=None):
    """Nextcloud's Compose definition. `first_admin`: the administrator an installed one was
    made with (first_administrator), when it is not the one the settings name now."""
    opts = options(config)
    root = Path(config['data_mount']) / 'appdata/nextcloud'
    files = cloud_files(config)
    mounts = [str(root / 'html') + ':/var/www/html', str(files) + ':/var/www/html/data']
    env = {
        'POSTGRES_HOST': 'database',
        'POSTGRES_DB': 'nextcloud',
        'POSTGRES_USER': 'nextcloud',
        'POSTGRES_PASSWORD': '${DB_PASSWORD}',
        'REDIS_HOST': 'redis',
        'NEXTCLOUD_ADMIN_USER': first_admin or opts.get('admin_user', 'admin'),
        'NEXTCLOUD_ADMIN_PASSWORD': '${ADMIN_PASSWORD}',
        'NEXTCLOUD_TRUSTED_DOMAINS': ' '.join(opts.get('trusted_hosts', ['localhost', '127.0.0.1'])),
        'NEXTCLOUD_UPDATE': '1',
    }
    # External HTTPS origins are set explicitly; forwarded headers are not trusted globally.
    if opts.get('public_url'):
        env.update(
            OVERWRITEPROTOCOL='https',
            OVERWRITEHOST=opts['public_url'].split('://', 1)[1],
            OVERWRITECLIURL=opts['public_url'],
        )
    services = {
        # A minute to stop (Docker's default is 10 s): Postgres writes out what it holds in
        # memory first, so it starts again without having to recover (backups, updates and
        # shutting the PC down all stop it). An init process, so that Postgres is not PID 1:
        # as PID 1 it is handed what a health check that ran too long leaves behind, takes its
        # end for a crash of its own and restarts every connection.
        'database': {
            'image': 'postgres:17-bookworm',
            'init': True,
            'restart': 'unless-stopped',
            'stop_grace_period': '60s',
            'environment': {
                'POSTGRES_DB': 'nextcloud',
                'POSTGRES_USER': 'nextcloud',
                'POSTGRES_PASSWORD': '${DB_PASSWORD}',
            },
            'volumes': [str(root / 'postgres') + ':/var/lib/postgresql/data'],
            'healthcheck': {
                'test': ['CMD-SHELL', 'pg_isready -U nextcloud -d nextcloud'],
                'interval': '10s',
                'timeout': '5s',
                'retries': 12,
            },
        },
        'redis': {
            'image': 'redis:7-bookworm',
            'restart': 'unless-stopped',
            'command': ['redis-server', '--save', '', '--appendonly', 'no'],
        },
        'nextcloud': {
            'image': image,
            'restart': 'unless-stopped',
            'ports': ['127.0.0.1:8088:80'],
            'volumes': mounts,
            'environment': env,
            'depends_on': {'database': {'condition': 'service_healthy'}, 'redis': {'condition': 'service_started'}},
        },
        # The Apache image declares SIGWINCH as its stop signal (Apache's graceful stop),
        # which crond ignores: stopping the apps for a backup would kill it after 60 s (exit
        # 137) and the monthly update would refuse to go on. crond gets SIGTERM, through an
        # init process so that it is not PID 1 (which would ignore it too).
        'cron': {
            'image': image,
            'restart': 'unless-stopped',
            'entrypoint': '/cron.sh',
            'volumes': mounts,
            'init': True,
            'stop_signal': 'SIGTERM',
            'depends_on': ['nextcloud'],
        },
    }
    # As the other apps: no program in them can gain rights (a setuid one) after it starts.
    for service in services.values():
        service['security_opt'] = ['no-new-privileges=true']
    return {'services': services}


def first_administrator(owned):
    """The administrator's name in an installed container's environment. Nextcloud's image
    reads it only to install a new Nextcloud, so it stays when the settings take over
    another name: Docker would make the container again for nothing."""
    app = owned['model'].get('services', {}).get('nextcloud', {})
    return app.get('environment', {}).get('NEXTCLOUD_ADMIN_USER')


def quote_env(value):
    # Compose dotenv double-quoted strings decode JSON-style escapes. $$ keeps
    # literal dollars from being interpreted as environment variable references.
    return json.dumps(value, ensure_ascii=False).replace('$', '$$')


def command(args):
    checked_run(args, 1800, 'Nextcloud (docker compose)')


# What the image itself runs on its first start (entrypoint.sh), with the settings it is
# given in its environment: no password is on NekoServer's own command lines. occ takes
# the passwords only as options, so for the few seconds this install runs they are in
# its process's arguments (inside the container, also seen by `ps` on this PC), as with
# the image's own first start. It runs only when that first start gave up.
# Each value is joined to its option (--admin-pass=…): occ reads a separate value that
# starts with "-" as an option of its own, so a password "-…" (1 made-up one in 64, or
# one typed) would leave Nextcloud uninstalled on every setup run. The image's own
# first start passes them apart and fails on such a password; this install then runs.
INSTALL = (
    'php occ maintenance:install -n --admin-user="$NEXTCLOUD_ADMIN_USER" --admin-pass="$NEXTCLOUD_ADMIN_PASSWORD" '
    '--database=pgsql --database-name="$POSTGRES_DB" --database-user="$POSTGRES_USER" '
    '--database-pass="$POSTGRES_PASSWORD" --database-host="$POSTGRES_HOST" && i=0 && '
    'for domain in $NEXTCLOUD_TRUSTED_DOMAINS; do '
    'php occ config:system:set trusted_domains "$i" --value="$domain" || exit 1; i=$((i+1)); done'
)


def status(base, run=subprocess.run):
    """Nextcloud's own `occ status`, or None while it can't answer (still starting, or
    too busy starting to answer within 2 minutes)."""
    try:
        result = run(
            base + ['exec', '-T', '-u', 'www-data', 'nextcloud', 'php', 'occ', 'status', '--output=json'],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    found = neko_common.occ_json(result.stdout) if result.returncode == 0 else None
    return found if isinstance(found, dict) else None


def last_log_lines(base, run=subprocess.run):
    """The end of Nextcloud's container log; empty when Docker does not give it within a
    minute (the wait for the install then simply goes on)."""
    try:
        read = run(
            base + ['logs', '--no-color', '--tail', '300', 'nextcloud'],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ''
    return read.stdout or ''


def finish_install(base, log, run=subprocess.run, wait=900, sleep=time.sleep, now=time.monotonic):
    """The image installs Nextcloud on its first start only, retrying for about two
    minutes; when the database was out of reach that long, every later start skips the
    install and Nextcloud stays "not installed" for good (the accounts step then sees a
    login that can't match). Once the image's own attempt is over, it is finished here."""
    deadline = now() + wait
    while True:
        found = status(base, run)
        if found and found.get('installed'):
            return False
        logs = last_log_lines(base, run)
        # Apache serving without an install means the image's attempt is over (given up,
        # then restarted); "failed!" is its own last word when it gives up.
        if found is not None and ('resuming normal operations' in logs or 'Installing of nextcloud failed' in logs):
            break
        if now() > deadline:
            raise RuntimeError(counted(wait // 60, INSTALL_TOO_LONG))
        sleep(10)
    log('Nextcloud: its installation did not finish at its first start. Setup finishes it now.')
    checked_run(
        base + ['exec', '-T', '-u', 'www-data', 'nextcloud', 'sh', '-c', INSTALL],
        1800,
        'Nextcloud (finishing its install)',
    )
    found = status(base, run)
    if not (found and found.get('installed')):
        raise RuntimeError(
            'Nextcloud could not finish its installation, so it does not work yet and this part of setup stops here. Run setup again. '
            'If this comes back, its log says why:  sudo docker logs neko-nextcloud-nextcloud-1'
        )
    return True


# Written by monthly maintenance while an update is in progress; a resumed update or
# rollback starts the apps it covers again.
MAINTENANCE_JOURNAL = neko_common.MAINTENANCE_JOURNAL


def stop_installed(ctx, run_command=None, hold=None, journal=None):
    """Nextcloud turned off: never installed means nothing to do; installed means stop
    its containers (app, database, Redis, cron) and keep every file and the database.
    Stopped containers stay stopped after a reboot; turning it on again starts them.
    Runs under the lock monthly maintenance and the backups hold, so it never stops
    Nextcloud in the middle of an update, its health checks or a rollback."""
    folder = Path(ctx.config['data_mount']) / DEFINITION
    manifest, env = folder / COMPOSE_FILE, folder / '.env'
    if not manifest.is_file():
        ctx.log('Nextcloud: switched off, and not installed.')
        return
    if not ctx.apply:
        ctx.log(
            'Nextcloud: switched off. This run only looked: when setup installs, it stops Nextcloud and keeps its files.'
        )
        return
    journal = Path(journal or MAINTENANCE_JOURNAL)  # looked up now (tests point it elsewhere)
    with (hold or lock)(ctx.config):
        if journal.exists():
            raise RuntimeError(filled(neko_common.UPDATE_HALF_WAY, app='Nextcloud'))
        base = [
            'docker',
            '--host',
            'unix:///var/run/docker.sock',
            'compose',
            '-p',
            'neko-nextcloud',
            '-f',
            str(manifest),
            *(['--env-file', str(env)] if env.is_file() else []),
            *compose_image_override(manifest),
        ]
        (run_command or command)(base + ['stop'])
    try:
        folder = cloud_files(ctx.config)
    except (KeyError, RuntimeError):
        ctx.log(TURNED_OFF_NO_DRIVES)  # settings without the drives
        return
    ctx.log(filled(TURNED_OFF, folder=technical(str(folder))))


# What switching Nextcloud off keeps and what stops: the person is told where the files
# are now and that the weekly USB copy stops taking them.
SWITCHED_BACK_ON = (
    ' The weekly USB copy no longer copies Nextcloud files. To start Nextcloud again as it was, run  sudo bash install.sh  '
    "and switch Personal files on again on setup's first page."
)
TURNED_OFF = (
    'Nextcloud is switched off and stopped. Your files (in {folder}), its database and the copies already on the USB backup drive '
    'stay, and the recovery menu can still restore those copies.' + SWITCHED_BACK_ON
)
TURNED_OFF_NO_DRIVES = (
    'Nextcloud is switched off and stopped. Your files, its database and the copies already on the USB backup drive stay, and the '
    'recovery menu can still restore those copies.' + SWITCHED_BACK_ON
)


# A folder a new Nextcloud would use holds something already (another install's files or
# database): it is never written over nor made Nextcloud's without you.
EARLIER_DATA = (
    'Nextcloud is not set up yet, but the folder {folder} already holds files, perhaps from an earlier Nextcloud. Setup '
    'never writes over them, so this part of setup stops here. To start with a new, empty Nextcloud, move that folder away with  sudo mv '
    "{folder} {folder}.before , run setup again, and upload your files in Nextcloud afterwards. To bring back this server's "
    'own Nextcloud after a new apps drive, run  sudo bash install.sh  in a terminal on the server: setup offers it when '
    "it finds this server's backup on the media drive (RECOVERY.md, \"The apps drive or the media drive broke\")."
)


# After a failed try to bring Nextcloud back (nextcloud_restore.TryAgain), said last.
EMPTY_INSTEAD = (
    'Only if you do not want your earlier Nextcloud back, start with a new, empty one: move its files away with  '
    'sudo mv {folder} {folder}.before , run setup again, and upload your files in Nextcloud afterwards.'
)


def start_cut_off_setup_again(ctx, data, partial):
    """Setup stopped while writing Nextcloud's settings (compose.yaml is written last, so
    it marks a finished step). Containers start only after that, so with no app data yet
    nothing depends on these files: they are written again from the start."""
    for existing in (data / HTML, data / POSTGRES):
        if existing.exists() and any(safe_path(existing).iterdir()):
            raise RuntimeError(
                f'Setting up Nextcloud stopped half way earlier, and its folder {existing} already holds data, so this part of setup '
                'stops here and leaves it as it is. If you need nothing in that folder, move it away, then run setup '
                'again: setup then installs Nextcloud anew.'
            )
    for leftover in (*partial, data / DEFINITION / NEW_NOTE):
        safe_path(leftover).unlink(missing_ok=True)
    ctx.log('Nextcloud: an earlier setup stopped half way. Setup finishes it now.')


def holds_data(folder, found):
    """Why setup makes no new Nextcloud over `folder`, with what it `found` of a backup."""
    named = technical(str(folder))
    if isinstance(found, nextcloud_restore.TryAgain):
        return found + ' ' + filled(EMPTY_INSTEAD, folder=named)
    said = filled(EARLIER_DATA, folder=named)
    return f'{said} {found}' if found else said


def first_install(ctx, opts, chosen, image, paths, found=None):
    """A new Nextcloud's folders and its three setting files, compose.yaml last; never
    over data that is there already. `chosen`: the administrator's saved login, or None;
    `paths`: (their folder, compose.yaml, .env, managed.json); `found`: what setup found of
    a backup for the files folder (nextcloud_restore.offered), said with the refusal."""
    config = ctx.config
    data = Path(config['data_mount'])
    folder, manifest, env, managed = paths
    if chosen:
        opts['admin_user'] = chosen['username']
        ctx.persist_config()
    for existing in (data / HTML, data / POSTGRES, cloud_files(config)):
        safe_path(existing)
        if existing.exists() and any(existing.iterdir()):
            raise RuntimeError(holds_data(existing, found if existing == cloud_files(config) else None))
    image = resolve_image(image)
    payload = json.dumps(model(config, image), indent=2) + '\n'
    for target, mode in (
        (data / 'appdata', 0o755),
        (data / 'appdata/nextcloud', 0o700),
        (data / HTML, 0o755),
        (data / POSTGRES, 0o700),
        (cloud_files(config).parent, 0o755),
        (cloud_files(config), 0o750),
        (folder, 0o700),
    ):
        ensure_directory(safe_path(target), mode)
    # Nextcloud/Apache writes as www-data; only newly empty application data is initialized.
    files = safe_path(cloud_files(config))
    if not any(files.iterdir()):
        os.chown(files, WWW_DATA, WWW_DATA, follow_symlinks=False)
    password = chosen['password'] if chosen else secrets.token_hex(24)
    atomic_write(
        env,
        'DB_PASSWORD='
        + secrets.token_hex(32)
        + '\nADMIN_PASSWORD='
        + (quote_env(password) if chosen else password)
        + '\n',
        0o600,
    )
    atomic_json(folder / NEW_NOTE, {'format': NEW_FORMAT, 'at': time.time()})
    atomic_json(
        managed,
        {
            'format': 'neko-nextcloud-v1',
            'image': image,
            'model': model(config, image),
            'settings': settings(config, image),
        },
    )
    # Written last: a compose.yaml means every setting file of this step is in place.
    atomic_write(manifest, payload, 0o600)


def refuse_shared_env(env):
    """Nextcloud's .env holds its passwords: it must be root's own and closed to others."""
    safe_path(env)
    if env.stat().st_uid != ROOT_UID or env.stat().st_mode & 0o077:
        raise RuntimeError(
            filled(
                "Nextcloud's file with its passwords, {file}, can be read or changed by other accounts, so this part of setup stops "
                'here. Close it with  sudo chown root:root {file} && sudo chmod 600 {file} , then run setup again.',
                file=technical(str(env)),
            )
        )


def brought_up_to_date(ctx, owned, image, files):
    """An installed Nextcloud's settings checked against my-config.json (a change stops
    setup: a running Nextcloud is never reconfigured on a guess) and its container
    definition brought up to date when this release runs it differently. `files`:
    (compose.yaml, managed.json)."""
    config = ctx.config
    manifest, managed = files
    changed = settings_changed(after_drives_move(config, settings_of(owned), ctx.log), settings(config, image))
    if changed:
        raise RuntimeError(
            f"Nextcloud's settings in my-config.json changed since it was installed ({changed}). Setup does not change "
            'an installed Nextcloud that way, so this part of setup stops here. Put the earlier values back in my-config.json, then run '
            "setup again. (Setup sets Nextcloud's address and trusted hosts itself, and the administrator's name cannot "
            'change after the installation.)'
        )
    wanted = model(config, image, first_administrator(owned))
    if json.loads(manifest.read_text()) != wanted or owned['model'] != wanted:
        # Same settings, another definition: this release changed how Nextcloud is run
        # (a container option, say). compose up applies it to the running containers.
        atomic_json(managed, {**owned, 'model': wanted, 'settings': settings(config, image)})
        atomic_write(manifest, json.dumps(wanted, indent=2) + '\n', 0o600)
        ctx.log('Nextcloud: brought up to date with this NekoServer release. Your settings stay the same.')


def compose_base(manifest, env):
    """Docker Compose for Nextcloud's project, with its settings files."""
    base = [
        'docker',
        '--host',
        'unix:///var/run/docker.sock',
        'compose',
        '-p',
        'neko-nextcloud',
        '-f',
        str(manifest),
        '--env-file',
        str(env),
    ]
    return base + compose_image_override(manifest)


def restore_pieces(ctx, opts):
    """What bringing Nextcloud back from its backup needs of this step: its Compose
    command, its status, and the check of the backup's settings against my-config.json.
    The administrator's name setup made up (or "admin") gives way to the backed-up one, as
    adopt_admin does; any other difference refuses the restore before anything changed. Once it is back, its
    saved login is marked as one the restored accounts do not have."""
    config = ctx.config

    def settings_problem(owned):
        installed = settings_of(owned)
        wanted = settings(config, owned.get('image'))
        named, admin = opts.get('admin_user', 'admin'), installed.get('admin_user')
        if admin and named != admin and (named == 'admin' or GENERATED_NAME.fullmatch(named)):
            wanted['admin_user'] = admin
        return settings_changed(installed, wanted), wanted['admin_user']

    def adopt(admin):
        if opts.get('admin_user', 'admin') != admin:
            opts['admin_user'] = admin
            ctx.persist_config()
        if account_store.enabled(config):
            account_store.mark_restored(config, 'nextcloud')
        bring_back.nextcloud_back(config)

    return SimpleNamespace(compose_base=compose_base, status=status, settings_problem=settings_problem, adopt=adopt)


def run(ctx):
    opts = options(ctx.config)
    if not opts.get('enabled', True):
        return stop_installed(ctx)
    if not ctx.apply:
        ctx.log('This run only looked: Nextcloud was not changed.')
        return
    config = ctx.config
    verify_storage(config)
    with lock(config):
        data = Path(config['data_mount'])
        folder = safe_path(data / DEFINITION)
        app_replace.make_room(ctx, 'nextcloud')
        manifest, env = folder / COMPOSE_FILE, folder / '.env'
        base = compose_base(manifest, env) if manifest.is_file() and env.is_file() else None
        if bring_back.nextcloud_given(config) and nextcloud_restore.cut_off(data):
            if not guided_setup.interactive(ctx):
                return {'status': 'needs_setup', 'reason': nextcloud_anew.ONLY_WITH_YOU}
            nextcloud_restore.undone(data, base)
            base = None
        waiting = nextcloud_anew.nobody_there(ctx, base)
        if waiting:
            return waiting
        return app_replace.or_put_back(ctx, 'nextcloud', lambda: installed(ctx, opts, folder))


def new_one_installed(ctx, opts, chosen, image, paths):
    """Only the SSD replaced: setup offers to bring this server's own Nextcloud back from its
    backup on the HDD (nextcloud_restore), else it installs a new one. Whether it did that
    (`chosen`, `paths`: as for first_install)."""
    restored, found = nextcloud_restore.offered(
        ctx,
        restore_pieces(ctx, opts),
        given=bring_back.nextcloud_given(ctx.config),
        ask_password=lambda run_, into: bring_back.open_for_nextcloud(ctx, run_, into),
        replaced=bring_back.replaced_nextcloud(ctx.config),
    )
    # Not brought back in the place of a Nextcloud set aside for it: that one goes on.
    if restored or (found and app_replace.put_back(ctx, 'nextcloud', found)):
        return False
    first_install(ctx, opts, chosen, image, paths, found)
    return True


def installed(ctx, opts, folder):
    """Nextcloud's files written when they are missing, an old one brought back when there is one,
    and Nextcloud started. `folder`: of its Compose files."""
    config = ctx.config
    data = Path(config['data_mount'])
    manifest, env = folder / COMPOSE_FILE, folder / '.env'
    managed = folder / 'managed.json'
    partial = [f for f in (env, managed, manifest) if f.exists()]
    if partial and not manifest.exists() or manifest.exists() and len(partial) < 3:
        start_cut_off_setup_again(ctx, data, partial)
    image = nextcloud_anew.image(config, opts.get('image', 'auto'))
    chosen = account_store.get(config, 'nextcloud') if account_store.enabled(config) else None
    if account_store.enabled(config) and chosen is None:
        raise RuntimeError(
            'The login for Nextcloud is not chosen yet, so setup cannot install it. Run  sudo bash install.sh  in a '
            'terminal on the server to choose it.'
        )
    fresh = not manifest.exists() and new_one_installed(ctx, opts, chosen, image, (folder, manifest, env, managed))
    # An install already made whose files folder is gone (a new HDD): given back, and
    # its accounts' folders made again once Nextcloud answers; also when an earlier
    # setup gave it back and stopped before that (its note on the SSD).
    given_back = not fresh and files_folder_to_give_back(config, folder, ctx.log)
    refuse_shared_env(env)
    owned = json.loads(safe_path(managed).read_text())
    image = owned['image']
    adopt_admin(opts, owned, chosen, ctx.persist_config, ctx.log)
    brought_up_to_date(ctx, owned, image, (manifest, managed))
    verify_storage(config)
    base = compose_base(manifest, env)
    command(base + ['config', '-q'])
    compose_up(base, 'Nextcloud', ctx.log, 1800)
    finish_install(base, ctx.log)
    if nextcloud_anew.coming_back(config):
        waiting = nextcloud_anew.bring_back_into(ctx, base, status)
        if waiting:
            return waiting
        # Again: the Nextcloud set aside for the old one may be back, with its own files.
        base = compose_base(manifest, env)
        compose_up(base, 'Nextcloud', ctx.log, 1800)
    bring_back.nextcloud_settled(config, fresh, lambda: nextcloud_restore.installed_at(base, subprocess.run))
    account_folders(base, config, folder, given_back, ctx.log)
    if opts.get('image', 'auto') == 'auto':
        config['nextcloud']['image'] = image
        ctx.persist_config()
    ctx.log(
        'Nextcloud is running. On this server it opens at http://localhost:8088 . Later steps set up its address for '
        'your phones and other computers.'
    )
    nextcloud_restore.earlier_left(config, base, ctx.log)
