#!/usr/bin/env python3
"""Keep the app password files out of plain sight in monthly backups.

The password folder (secrets/accounts) is stored in each monthly snapshot only as
an OpenSSL CMS envelope, ``secrets.tar.cms``. The unattended backup encrypts it to
a public certificate, so it needs no password at night. The matching private key
is protected by a backup password chosen once during setup and typed twice (on
setup's accounts page, before anything is installed; PBKDF2-SHA256, 600,000 iterations), and a copy travels with every snapshot, so
restoring needs only that password. Backups made before release 0.28.5 open with
the sudo password that was current when they were made.

Usage:
  sudo python3 backup_secrets.py --setup            # choose the backup password (asks once)
  sudo python3 backup_secrets.py --new-password     # forgot it: choose a new one
  sudo python3 backup_secrets.py --restore RUN --to NEW_DIR
"""

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from neko_common import atomic_write, safe_path, verify_storage, without_stop
import native_runtime
import snapshot_restore
from translatable import filled, technical

KEY_DIR = Path('/etc/nekoserver-backups')
KEY_NAME = 'secrets-key.p8'
CERT_NAME = 'secrets-recipient.pem'
ARCHIVE_NAME = 'secrets.tar.cms'
SUBJECT = '/CN=NekoServer backup secrets'
MIN_LENGTH = 8
CONFIRM_BACKUP = 'Confirm backup password'  # the second entry's label, in the terminal and the window
# Said when the password opens this server's backup key but the backup was sealed with an
# earlier one (the key made again: a new install, or a new backup password). "Wrong
# password" would be misleading here: the password is right, just not for this backup.
EARLIER_KEY = (
    'This backup was made with an earlier backup key, before this server\'s key was made again '
    '(a new install, or a new backup password), so your current backup password does not open it. '
    'Enter the backup password you had when this backup was made; nothing was restored'
)
# Said for a password that opens neither the backup nor this server's key: which password
# it is, and what to do when it is forgotten, so the person is not left typing guesses.
WRONG_PASSWORD = (
    'Wrong password for this backup; nothing was restored. It is the backup password of the server that made '
    'this backup, chosen in its setup (on a rebuilt server, the old one; not your login password, unless you '
    'chose that). Forgotten it? Then this list cannot be opened. While '
    'the server works, each app\'s login is still shown by  account-setup.py show  (README.md, "Passwords"), '
    'and  sudo python3 backup_secrets.py --new-password  chooses a new backup password for the backups from '
    'now on'
)
NOT_WRITTEN = 'Nothing was restored: {reason}. Choose a folder on a drive you can write to, with free space.'


class WrongPassword(RuntimeError):
    """The password given does not open the backup: another one may."""


def openssl(args, data=b'', password=None, timeout=120):
    """Run openssl, handing any password over a pipe (never argv or environment)."""
    fds = ()
    if password is not None:
        if '\n' in password or '\r' in password:
            raise RuntimeError('Password cannot contain line breaks')
        read, write = os.pipe()
        os.write(write, password.encode() + b'\n')
        os.close(write)
        fds = (read,)
        args = [a.replace('{fd}', str(read)) for a in args]
    try:
        result = subprocess.run(
            ['openssl', *args], input=data, capture_output=True, pass_fds=fds, timeout=timeout, check=False
        )
    finally:
        for fd in fds:
            os.close(fd)
    if result.returncode:
        raise RuntimeError('openssl ' + args[0] + ' failed')
    return result.stdout


def configured(key_dir=KEY_DIR):
    return (key_dir / KEY_NAME).is_file() and (key_dir / CERT_NAME).is_file()


def create_key(password, key_dir=KEY_DIR):
    """Make the key pair. The private key never touches disk unencrypted."""
    if not password:
        raise RuntimeError('An empty password cannot protect the backup key')
    plain = openssl(['genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:3072'])
    try:
        locked = openssl(
            [
                'pkcs8',
                '-topk8',
                '-v2',
                'aes-256-cbc',
                '-v2prf',
                'hmacWithSHA256',
                '-iter',
                '600000',
                '-passout',
                'fd:{fd}',
            ],
            plain,
            password,
        )
    finally:
        del plain
    cert = openssl(
        ['req', '-new', '-x509', '-key', '/dev/stdin', '-passin', 'fd:{fd}', '-subj', SUBJECT, '-days', '36500'],
        locked,
        password,
    )
    safe_path(key_dir).mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(key_dir / KEY_NAME, locked, 0o600)
    atomic_write(key_dir / CERT_NAME, cert, 0o600)


def unlocks(password, key_path):
    """True when ``password`` opens the private key at ``key_path``."""
    try:
        openssl(['pkey', '-in', str(key_path), '-passin', 'fd:{fd}', '-noout'], b'', password)
        return True
    except RuntimeError:
        return False


KEPT_KEY = (
    'Your backup password is still the one chosen on {day}. It also locks the backups made from now on, even if a '
    'data drive is new, because its key stays on this server ({folder}). Forgotten it? Then  sudo python3 backup_secrets.py --new-password  chooses a new one.'
)


def kept_key(key_dir=KEY_DIR):
    """Which backup password is in force: the key is kept in /etc, not on the data drives,
    so after new drives setup goes on with a password chosen long before."""
    import datetime

    day = datetime.date.fromtimestamp((key_dir / KEY_NAME).stat().st_mtime).isoformat()
    return KEPT_KEY.format(day=day, folder=key_dir)


# Said when the key is made with the backup password chosen on the accounts page.
MADE_AHEAD = (
    'Backup key created with the backup password you chose before the install started. Restoring the '
    'password list will ask for it.'
)


def setup(ask=getpass.getpass, out=print, key_dir=KEY_DIR, tries=3, intro=True, chosen=None):
    """Interactively create the key, protected by a backup password typed twice: a typo
    can't become the password without being noticed. (sudo's own check is not used: a
    passwordless sudo rule lets any text through.) `chosen`: the backup password typed
    twice on setup's accounts page before the approval; the key is then made with it and
    nothing is asked."""
    if configured(key_dir):
        out(kept_key(key_dir))
        return
    if chosen:
        create_key(chosen, key_dir)
        out(MADE_AHEAD)
        return
    if intro:
        out(
            'Monthly backups keep a list of your app logins. It is locked with a backup password, which you choose now.'
        )
        out('Type it twice (at least 8 characters; your login password is fine too).')
        out('You are asked for it only now. Nightly and monthly backups run on their own and never ask.')
    out('Write it down somewhere safe: without it the password list in your backups cannot be recovered.')
    import setup_progress

    # In the setup window the two entries are one page; the terminal is asked twice.
    with setup_progress.password_page('Backup password', again_label=CONFIRM_BACKUP, least=MIN_LENGTH):
        for _ in range(tries):
            password = setup_progress.page_field('password', ask, 'Backup password: ')
            if len(password) < MIN_LENGTH:
                out(f'Use at least {MIN_LENGTH} characters.')
                continue
            if setup_progress.page_field('again', ask, CONFIRM_BACKUP + ': ') != password:
                out('The two passwords differ. Try again.')
                continue
            create_key(password, key_dir)
            out('Backup key created. Restoring the password list will ask for this backup password.')
            return
    raise RuntimeError(
        'Backup key not created: no backup password was confirmed. Run  sudo python3 backup_secrets.py --setup  to try again'
    )


NO_PASSWORD_LIST = (
    'Setup could not bring the encrypted list of app passwords up to date, so the USB backup drive and Family Nest may '
    'miss it or get an older one. Run setup again to try once more. The error: {why}'
)
SEAL_SECONDS = 300


def seal_password_list(config, log, guard=None):
    """The encrypted list of app passwords on the media drive (backup.rs seal_passwords),
    made again when a password or the backup key changed. The weekly USB copy and Family
    Nest take it from there, so it is made on every server with a backup password, with or
    without a USB backup drive. Nothing is made without one (the monthly backups step says
    so). `guard`: the saved drives file to use as it is; without one it is written from
    `config`, which must then hold the drives as they are now. A failure is said and stops
    nothing."""
    try:
        if not configured():
            return
        # The list is read from the apps drive: never from the empty folder left on the
        # system drive while that drive is away.
        verify_storage(config, keys=('data_ssd',))
        # This release's own verified program, from its folder: its place does not depend on
        # the settings file.
        code, said = native_runtime.ask_runtime(
            Path(__file__).resolve().parent,
            config,
            ['seal-passwords', '--config', str(guard or native_runtime.backup_guard(config))],
            timeout=SEAL_SECONDS,
        )
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        log(filled(NO_PASSWORD_LIST, why=technical(exc)))
        return
    if code == 0 and said:
        log(said.splitlines()[-1])
    else:
        log(filled(NO_PASSWORD_LIST, why=technical(native_runtime.reason_of(said, said))))


# Said after a new backup password.
NEW_LIST_BY_SETUP = 'Now run  sudo bash install.sh  once: it makes a new password list with the new backup password.'


def new_password(ask=getpass.getpass, out=print, key_dir=KEY_DIR, stamp=None):
    """The backup password was forgotten: a new key, locked with a new password, for the
    backups from now on. The old key is kept beside it, renamed, never deleted: each
    backup carries its own copy of the key it was made with, so an old password that
    comes back to mind still opens those. Until the new key is whole, the old one stays
    in place and in use (without a key, a backup would keep the passwords unencrypted)."""
    if not configured(key_dir):
        return setup(ask, out, key_dir)
    out('A new backup password, for the backups from now on.')
    out('Backups made before keep the password they were made with: they open only with that one.')
    out('Choose the new backup password (at least 8 characters; your login password is fine too).')
    stamp = stamp or time.strftime('%Y%m%d-%H%M%S')
    # The new key is made in a folder of its own while the password is asked: the key in
    # use stays where it is until the new one is whole, so a backup running meanwhile
    # always finds a key and never keeps the passwords unencrypted.
    staging = key_dir / f'.new-key-{stamp}'
    try:
        setup(ask, out, staging, intro=False)
        for name in (KEY_NAME, CERT_NAME):
            os.link(key_dir / name, key_dir / f'{name}.before-{stamp}')  # the old one, kept
        for name in (CERT_NAME, KEY_NAME):
            os.replace(staging / name, key_dir / name)
    except RuntimeError:
        raise RuntimeError(
            'No new backup password was confirmed, so nothing changed: the backup password is the one you '
            'had. Run  sudo python3 backup_secrets.py --new-password  to try again'
        ) from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    out(NEW_LIST_BY_SETUP)


# The password a restore asks for, in the setup window's words, and as the terminal asks it.
RESTORE_ASKED = (
    'Backup password that protected this backup (for backups made before 0.28.5: your sudo password at the time)'
)
RESTORE_PROMPT = RESTORE_ASKED + ': '


def absolute(value, what):
    """An absolute, symlink-free path without '..'. Absolute paths start with '/',
    so they can never be read as a command-line option by openssl or tar."""
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or '\x00' in str(path):
        raise RuntimeError(f'{what} must be an absolute path without ".."')
    return safe_path(path)


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def snapshot_files(snapshot):
    """Check that ``snapshot`` is a monthly snapshot whose encrypted password archive matches
    its recorded checksum, and return its three files and whether its key copy is
    damaged (its checksum doesn't match; older snapshots record none)."""
    snapshot = absolute(snapshot, 'Snapshot')
    if not snapshot.is_dir():
        raise RuntimeError('That snapshot folder does not exist. Check the path, then try again.')
    try:
        manifest = json.loads((snapshot / 'manifest.json').read_text())
    except (OSError, ValueError):
        raise RuntimeError('Not a monthly snapshot: manifest.json missing or unreadable') from None
    if not isinstance(manifest, dict) or manifest.get('format') != 'neko-maintenance-v1':
        raise RuntimeError('Not a monthly snapshot')
    files = []
    for name in (ARCHIVE_NAME, KEY_NAME, CERT_NAME):
        path = safe_path(snapshot / name)
        if not path.is_file():
            raise RuntimeError(
                'This snapshot holds no encrypted password files'
                if name == ARCHIVE_NAME
                else 'The copy of the backup key is missing from this snapshot. Use another monthly snapshot.'
            )
        files.append(path)
    # CMS decryption does not detect damage: a changed byte gives changed passwords.
    # The checksum recorded when the snapshot was made is checked before anything else.
    expected = manifest.get('sha256', {}).get('secrets') if isinstance(manifest.get('sha256'), dict) else None
    if not isinstance(expected, str) or len(expected) != 64:
        raise RuntimeError(
            'This snapshot has no checksum for its encrypted password files, so NekoServer cannot tell whether they are '
            'undamaged and does not restore them. Use another monthly snapshot.'
        )
    if sha256(files[0]) != expected:
        raise RuntimeError(
            'The encrypted password files in this snapshot are damaged (checksum mismatch); '
            'nothing was restored. Use another monthly snapshot.'
        )
    return (*files, key_damaged(manifest['sha256'], files[1], files[2]))


def key_damaged(sums, key, cert):
    """Whether the snapshot's key copy fails its checksum (older snapshots record none, and
    pass). A damaged certificate stops the restore: no other copy can stand in for it."""
    if sums.get('secrets_cert') and sha256(cert) != sums['secrets_cert']:
        raise RuntimeError(
            'The backup certificate in this snapshot is damaged (checksum mismatch); '
            'nothing was restored. Use another monthly snapshot.'
        )
    return bool(sums.get('secrets_key')) and sha256(key) != sums['secrets_key']


def opening_key(key, cert, password, damaged, key_dir=KEY_DIR, out=print):
    """The key that opens this snapshot with ``password``: its own copy, or, when that
    copy is damaged, this server's own key if it is the same one (same certificate). A
    damaged copy is never reported as a wrong password."""
    if not damaged and unlocks(password, key):
        return key
    own_key, own_cert = Path(key_dir) / KEY_NAME, Path(key_dir) / CERT_NAME
    same = own_key.is_file() and own_cert.is_file() and own_cert.read_bytes() == Path(cert).read_bytes()
    if same and unlocks(password, own_key):
        # The same key opens with this password where the snapshot's copy didn't (or
        # failed its checksum): the copy is damaged, not the password wrong.
        out('The key copy in this snapshot is damaged; this server\'s own backup key (the same key) opens it instead.')
        return own_key
    if damaged:
        raise RuntimeError(
            'The backup key copy in this snapshot is damaged (checksum mismatch), and this server has no '
            'copy of the same key; nothing was restored. Use another monthly snapshot.'
        )
    if not same and own_cert.is_file() and unlocks(password, own_key):
        # The password is right for this server's key, which was made after this backup.
        raise WrongPassword(EARLIER_KEY)
    raise WrongPassword(WRONG_PASSWORD)


def restore_password():
    """The backup password typed for a restore, hidden (in the setup window too)."""
    import setup_progress

    with setup_progress.asked_as('secret', RESTORE_ASKED):
        return getpass.getpass(RESTORE_PROMPT)


def asked_restore(snapshot, destination, out=print):
    """restore, with the backup password asked through getpass, so the setup window asks
    it too while it watches the prompts (the recovery menu calls this in its own process)."""
    try:
        return restore(snapshot, destination, restore_password(), out=out)
    except OSError as exc:
        # A folder on a read-only or full drive: said as one plain line, with what to do,
        # not as a traceback.
        raise RuntimeError(NOT_WRITTEN.format(reason=without_stop(snapshot_restore.failure_reason(exc)))) from None


NEW_FOLDER = 'Choose a new folder, inside an existing folder, for the restored password files'


def restore(snapshot, destination, password, key_dir=KEY_DIR, out=print):
    """Decrypt a snapshot's password folder into a new private directory."""
    archive, key, cert, damaged = snapshot_files(snapshot)
    destination = absolute(destination, 'Restore directory')
    if destination.exists() or not destination.parent.is_dir():
        raise RuntimeError(NEW_FOLDER)
    # The folder is named on the command line: it is made only once it is proved to be a
    # new folder inside the folder named, with every link followed.
    parent = os.path.realpath(destination.parent)
    destination = Path(os.path.realpath(destination))
    if not str(destination).startswith(parent.rstrip(os.sep) + os.sep):
        raise RuntimeError(NEW_FOLDER)
    key = opening_key(key, cert, password, damaged, key_dir, out)
    plain = openssl(
        [
            'cms',
            '-decrypt',
            '-binary',
            '-inform',
            'DER',
            '-in',
            str(archive),
            '-inkey',
            str(key),
            '-passin',
            'fd:{fd}',
            '-recip',
            str(cert),
        ],
        b'',
        password,
        timeout=600,
    )
    destination.mkdir(mode=0o700)
    try:
        # Unpacked inside the new folder (its working directory), so the folder's name is
        # never an argument tar could read as an option.
        unpacked = subprocess.run(
            ['tar', '--extract', '--file', '-', '--no-same-owner', '--no-same-permissions'],
            input=plain,
            capture_output=True,
            timeout=600,
            check=False,
            cwd=destination,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        unpacked = None
        reason = str(exc)
    if unpacked is None or unpacked.returncode:
        if unpacked is not None:
            reason = (unpacked.stderr or b'').decode(errors='replace').strip().splitlines()[-1:] or ['no reason given']
            reason = reason[0]
        # Nothing half-unpacked is left behind to be mistaken for the full list.
        shutil.rmtree(destination, ignore_errors=True)
        raise RuntimeError(
            f'The password files could not be unpacked ({reason}); nothing was restored. '
            'Check the free space there, or choose another folder and try again'
        )
    return destination


USB_APP_SETTINGS = 'app-settings'  # the weekly copy's folder on the USB drive (runtime usb_app_settings.rs)
USB_APP_SETTINGS_FORMAT = 'neko-usb-app-settings-v1'
APP_ARCHIVE = 'settings.tar.enc'
APP_ARCHIVE_KEY = 'archive-key.cms'
# How the archive's password makes its key: the same as the weekly copy (usb_app_settings.rs ENC_ARGS).
APP_ENC_ARGS = ['-aes-256-ctr', '-pbkdf2', '-iter', '100000', '-salt']
APP_COPY_DAMAGED = (
    'The copy of the app settings on the USB backup drive is damaged ({what} does not match its checksum); '
    'nothing was restored. Use a nightly backup on the media drive, or the next weekly USB copy'
)


def app_settings_files(copy):
    """The files of a weekly copy of the app settings on the USB drive, each checked
    against the checksum the copy recorded (decryption does not notice a changed byte),
    and whether its key copy is damaged."""
    copy = absolute(copy, 'Copy')
    try:
        manifest = json.loads((copy / 'manifest.json').read_text())
    except (OSError, ValueError):
        raise RuntimeError('Not a copy of the app settings: manifest.json missing or unreadable') from None
    if not isinstance(manifest, dict) or manifest.get('format') != USB_APP_SETTINGS_FORMAT:
        raise RuntimeError('Not a copy of the app settings')
    sums = manifest.get('sha256') if isinstance(manifest.get('sha256'), dict) else {}
    files = {}
    for key, name, what in (
        ('archive', APP_ARCHIVE, 'the archive'),
        ('archive_key', APP_ARCHIVE_KEY, 'its sealed password'),
        ('secrets_key', KEY_NAME, 'its backup key'),
        ('secrets_cert', CERT_NAME, 'its backup certificate'),
    ):
        path = safe_path(copy / name)
        expected = sums.get(key)
        if not path.is_file() or not isinstance(expected, str):
            raise RuntimeError(APP_COPY_DAMAGED.format(what=what))
        # A damaged key copy can still be stood in for by this server's own key (opening_key).
        if key != 'secrets_key' and sha256(path) != expected:
            raise RuntimeError(APP_COPY_DAMAGED.format(what=what))
        files[key] = path
    return files, sha256(files['secrets_key']) != sums['secrets_key']


# Said before the copy is read, checked and decrypted, which shows nothing until it is done.
OPENING_APP_SETTINGS = (
    'Opening the app settings from the USB backup drive. This can take a few minutes. Keep the drive connected.'
)


def open_app_settings(copy, into, password, key_dir=KEY_DIR, out=print):
    """Decrypt a weekly copy of the app settings (USB drive, app-settings/<snapshot>) into
    `into`, a new private folder: the nightly snapshot it was made of, its manifest and
    payload, for app-recovery.py to restore and check file by file as one on the HDD."""
    out(OPENING_APP_SETTINGS)
    files, damaged = app_settings_files(copy)
    into = absolute(into, 'Folder')
    if into.exists() or not into.parent.is_dir():
        raise RuntimeError(NEW_FOLDER)
    key = opening_key(files['secrets_key'], files['secrets_cert'], password, damaged, key_dir, out)
    secret = openssl(
        [
            'cms',
            '-decrypt',
            '-binary',
            '-inform',
            'DER',
            '-in',
            str(files['archive_key']),
            '-inkey',
            str(key),
            '-passin',
            'fd:{fd}',
            '-recip',
            str(files['secrets_cert']),
        ],
        b'',
        password,
    )
    into.mkdir(mode=0o700)
    # The archive's password over a pipe (never argv), decrypted straight into tar: the
    # settings can be gigabytes (Jellyfin's pictures), never held in memory.
    read, write = os.pipe()
    os.write(write, secret + b'\n')
    os.close(write)
    try:
        dec = subprocess.Popen(
            ['openssl', 'enc', '-d', *APP_ENC_ARGS, '-pass', f'fd:{read}', '-in', str(files['archive'])],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            pass_fds=(read,),
        )
        try:
            # Unpacked inside the new folder (its working directory), so no path is an
            # argument tar could read as an option.
            unpacked = subprocess.run(
                ['tar', '--extract', '--file', '-', '--no-same-owner', '--no-same-permissions'],
                stdin=dec.stdout,
                capture_output=True,
                timeout=6 * 3600,
                check=False,
                cwd=into,
            )
        finally:
            dec.stdout.close()
            decrypted = dec.wait()
    except (OSError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(into, ignore_errors=True)
        raise RuntimeError(f'The app settings could not be unpacked ({exc}); nothing was restored') from None
    finally:
        os.close(read)
    if decrypted or unpacked.returncode:
        reason = (unpacked.stderr or b'').decode(errors='replace').strip().splitlines()[-1:] or ['it did not decrypt']
        shutil.rmtree(into, ignore_errors=True)
        raise RuntimeError(
            f'The app settings could not be unpacked ({reason[0]}); nothing was restored. '
            'Check the free space there, or choose another folder and try again'
        )
    return into


def asked_open_app_settings(copy, into, out=print):
    """open_app_settings, with the backup password asked as asked_restore asks it (the
    recovery menu's "App settings, from a nightly backup", for the USB drive's copy)."""
    try:
        return open_app_settings(copy, into, restore_password(), out=out)
    except OSError as exc:
        raise RuntimeError(NOT_WRITTEN.format(reason=without_stop(snapshot_restore.failure_reason(exc)))) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        '--setup', action='store_true', help='Create the backup key, protected by a backup password you choose'
    )
    parser.add_argument(
        '--new-password',
        action='store_true',
        help='Forgot the backup password: choose a new one for the backups from now on',
    )
    parser.add_argument(
        '--restore', type=Path, metavar='SNAPSHOT', help='Monthly snapshot directory (backups/monthly/RUN)'
    )
    parser.add_argument('--to', type=Path, metavar='NEW_DIR', help='New directory for the decrypted password files')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run with sudo')
    try:
        if args.setup:
            setup()
        elif args.new_password:
            new_password()
        elif args.restore and args.to:
            done = asked_restore(args.restore, args.to)
            print(f'Password files restored to {done}')
        else:
            parser.error('Use --setup, --new-password, or --restore SNAPSHOT --to NEW_DIR')
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit('\nStopped.')


if __name__ == '__main__':
    main()
