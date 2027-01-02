"""The logins and the download VPN of the server before this one, from the encrypted list of app
passwords in its backups (bring_back.py). The list opens only with that server's backup password.

It is unpacked where the recovery menu unpacks one (root's own folder, account_store.RESTORED),
so setup takes each app's login from it, and it is deleted once every login works (settled)."""

import os
from pathlib import Path
import shutil
import time

import account_store
import backup_secrets
import download_vpn
from bring_back_journal import BACK, HAS_DATA, LOGINS, NOT_HELD, VPN, WAITING, WITHOUT, Journal

OPENED = 'opened_list'  # the journal's name for the folder the list was unpacked into
VPN_BACK = 'Download VPN: its file and login are back.'
VPN_ON = (
    "Download VPN: switched on. The backup doesn't say whether it was on or off, so setup chose the safer one. To "
    "switch it off, open the Apps page on the dashboard."
)


def new_folder():
    """A folder for the unpacked list that is not there yet, named as the recovery menu names one."""
    name = account_store.RESTORED_LISTS.replace('*', time.strftime('%Y%m%d-%H%M%S'))
    folder = account_store.RESTORED / name
    tries = 1
    while os.path.lexists(folder):
        tries += 1
        folder = account_store.RESTORED / f'{name}-{tries}'
    return folder


def drop_opened(journal):
    """The unpacked list deleted: only the folder this journal says setup made."""
    folder = journal.fact(OPENED)
    if not folder:
        return
    folder = Path(folder)
    if folder.parent == account_store.RESTORED and folder.match(account_store.RESTORED_LISTS):
        shutil.rmtree(folder, ignore_errors=True)
    journal.note(**{OPENED: None})


def unpack(journal, run, password, log):
    """The list in the backup folder `run` unpacked with the backup password (WrongPassword when
    it is another one). The folder is in the journal first: one left half-made by a power cut is
    deleted by the next run."""
    drop_opened(journal)
    folder = new_folder()
    journal.note(**{OPENED: str(folder)})
    try:
        backup_secrets.restore(run, folder, password, out=log)
    except BaseException:
        drop_opened(journal)
        raise
    journal.set(LOGINS, BACK)


def restore_vpn(config, journal, log, keep=None):
    """The download VPN's file, its login and its switch put back from the unpacked list. The
    file is checked again, as one a person adds. A VPN file that is here already stays."""
    if journal.state(VPN) != WAITING or not journal.fact(OPENED):
        return
    old, data = Path(journal.fact(OPENED)), config['data_mount']
    kind = download_vpn.kept(old)
    if kind is None:
        journal.set(VPN, NOT_HELD)
        return
    if download_vpn.kept(data):
        journal.set(VPN, HAS_DATA)
        return
    saved, why = (keep or download_vpn.keep_file)(
        config, download_vpn.folder(old) / download_vpn.KINDS[kind], login(old)
    )
    if not saved:
        journal.set(VPN, WITHOUT, why)
        return
    on = download_vpn.dashboard_choice(old)
    download_vpn.choose(data, on is not False)
    journal.set(VPN, BACK)
    log(VPN_BACK)
    if on is None:
        log(VPN_ON)


def login(old):
    """The VPN's (user, password) in the unpacked list, or None when it has none."""
    if not download_vpn.has_login(old):
        return None
    folder = download_vpn.folder(old)
    return tuple((folder / download_vpn.FACTS[key]).read_text().rstrip('\n') for key in ('user', 'password'))


def take_logins(config, back, empty):
    """The apps' saved logins once the list is open: the apps that came `back` take the login
    they had; the ones that start `empty` get their new account made with it. An app's second
    account (Navidrome's listener) goes with it."""
    for app in with_second_accounts(back):
        account_store.mark_restored(config, app)
    for app in with_second_accounts(empty):
        account_store.keep_old_login(config, app)


def with_second_accounts(apps):
    return [account for app in apps for account in account_store.APPS if account.split('_')[0] == app]


def settled(config, apps):
    """Every saved login of these apps works, so the unpacked list has done its work: deleted.
    False while one does not (setup still takes logins from it)."""
    saved = account_store.load(config)['apps']
    if any(saved.get(account, {}).get('state') != 'verified' for account in apps):
        return False
    drop_opened(Journal(config))
    return True
