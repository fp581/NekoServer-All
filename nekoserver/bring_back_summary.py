"""What the end of setup says of a rebuilt server's apps (bring_back.py): what came back and from
when, and what did not, each with its reason and the one thing to do about it."""

from pathlib import Path

import account_store
import app_replace
import bring_back
import download_vpn
import files_restore
import immich_restore
import nextcloud_anew
import photo_restore
from bring_back_journal import (
    ASIDE,
    BACK,
    HAS_DATA,
    IMMICH,
    LOGINS,
    NEXTCLOUD,
    NOT_HELD,
    PHOTOS,
    MADE,
    NOT_CHOSEN,
    STILL_TO_COME,
    VPN,
    WITHOUT,
    WORKED_ON,
    Journal,
)
from neko_common import app_named, media_services
from translatable import counted, filled, listed, technical

BACK_FROM = 'Brought back from {date}: {parts}.'
SAID_BACK = {LOGINS: 'your app logins', VPN: 'the download VPN', PHOTOS: 'your photos and videos'}
NOT_BACK_TITLE = 'Not brought back:'

BY_HAND = 'To put its settings back by hand, follow "Putting one app\'s settings back" in APP-BACKUPS.md.'
IMMICH_BY_HAND = 'To bring them back by hand, follow "Rebuild Immich from the USB drive" in RECOVERY.md.'
RUN_AGAIN = 'Run  sudo bash install.sh  again: setup goes on where it stopped.'
NEW_APP = 'The backup does not hold it, so it starts as a new app. There is nothing you need to do.'
APP_HAS_DATA = 'It already has data on this server, so setup left it as it is.'
ASKS_NEXT = 'To put the old one in its place, run  sudo bash install.sh  again: setup asks about it.'
APP_NOT_CHOSEN = 'Its settings are in the backup, but it is not one of the apps you chose.'
ADD_IT_FIRST = 'If you want it, add it on the Add apps page of the dashboard, then follow APP-BACKUPS.md.'
IMMICH_HAS_NO_COPY = 'The backups hold no copy of its database that setup can use, so it starts empty.'
LOGINS_NOT_HELD = 'The backups hold no encrypted list of app passwords.'
LOGINS_BY_HAND = 'When setup asks for the login of an app, type the one it had before.'
PHOTOS_ELSEWHERE = (
    'If you have them on a phone, add them to Immich again from there. If another backup has them, RECOVERY.md says how to '
    'get them back: see "Get the missing files from another backup".'
)
FILES_ELSEWHERE = (
    'A computer that synced them uploads the ones it still has. If another backup has them, RECOVERY.md says how to get them '
    'back: see "Get the missing files from another backup".'
)
VPN_NOT_HELD = 'The backups do not hold its file.'
QBITTORRENT_HELD = (
    'qBittorrent is stopped: your old server downloaded through a VPN, and its VPN file did not come back.'
)
QBITTORRENT_NEXT = (
    'Add the VPN file on the Apps page of the dashboard, and qBittorrent starts again. To download without the VPN, '
    'select Switch VPN off there.'
)
VPN_AGAIN = "If you used it, add your VPN provider's file again on the Apps page of the dashboard."
NEXTCLOUD_KEYS = (
    "Nextcloud: the old server's own keys were not in the backup. Its phones and computers have to sign in again, codes "
    'from an authenticator app no longer work, and passwords saved in Nextcloud for other services are lost.'
)
NEXTCLOUD_KEYS_NEXT = (
    'Sign in again on each device. Someone who used an authenticator app signs in with a backup code, then sets the app up '
    'again in Nextcloud.'
)
NOT_BROUGHT_BACK = 'It was not brought back, because {why}.'
NEXTCLOUD_WAITS = 'Its own step says why.'

# Apps with data of their own on a server that also has the backups of an earlier one, as when the
# Family Nest answered only after setup had started them.
OLDER_KEPT = {
    'one': (
        '{apps} already has data on this server, so setup left it as it is. Its older settings are in the backup of {date}.'
    ),
    'other': (
        '{apps} already have data on this server, so setup left them as they are. Their older settings are in the backup '
        'of {date}.'
    ),
}
OLDER_NEXT = (
    'To put the older ones back, run  sudo bash install.sh  in a terminal on the server: setup asks about them. If you do '
    "not need them, press Delete old backups on the dashboard's Backups page."
)
SET_ASIDE = {
    'one': 'What the replaced apps had on this server is set aside in this folder: {folders} .',
    'other': 'What the replaced apps had on this server is set aside in these folders: {folders} .',
}
DELETE_ASIDE = 'When everything works and you miss nothing, you can delete them.'


# An app that is to be replaced, and goes on until the old one's photos or files can come.
GOES_ON = {IMMICH: immich_restore.GOES_ON, NEXTCLOUD: nextcloud_anew.GOES_ON}


def said(config):
    """(the line of what came back, or '', [(what did not come back and why, what to do)]). All of
    it once, in the run that brought something back. A later run says only what still waits."""
    journal = Journal(config)
    if journal.answer is None:
        return '', older_kept(config)
    if not journal.answer:
        return '', []
    if journal.path not in WORKED_ON:
        return '', still_waiting(config, journal)
    parts = journal.parts()
    back = [SAID_BACK.get(part) or app_named(part) for part, state in parts.items() if state == BACK]
    date = bring_back.shown(journal.fact(MADE))
    missing = [row for part, state in parts.items() for row in [not_back(config, journal, part, state)] if row]
    if LOGINS not in parts:
        missing.append(row_of(LOGINS, LOGINS_NOT_HELD, LOGINS_BY_HAND))
    missing += qbittorrent_held(config)
    missing += names_lost(config, parts)
    if parts.get(NEXTCLOUD) == BACK and journal.fact(nextcloud_anew.KEYS_BACK) is False:
        missing.append((NEXTCLOUD_KEYS, NEXTCLOUD_KEYS_NEXT))
    aside = [technical(str(folder)) for folder in app_replace.set_aside_folders(config)]
    if aside:
        missing.append((counted(len(aside), SET_ASIDE, folders=listed(aside)), DELETE_ASIDE))
    missing += [row_of(app, APP_NOT_CHOSEN, ADD_IT_FIRST) for app in journal.fact(NOT_CHOSEN) or ()]
    return filled(BACK_FROM, date=date, parts=listed(back)) if back else '', missing


def still_waiting(config, journal):
    """The rows of what an earlier run could not finish, and the person still has to do something
    for."""
    rows = [not_back(config, journal, part, journal.state(part)) for part in journal.unfinished()]
    return [row for row in rows if row] + qbittorrent_held(config)


def qbittorrent_held(config):
    return [(QBITTORRENT_HELD, QBITTORRENT_NEXT)] if download_vpn.held(config) else []


def names_lost(config, parts):
    """The rows of the photos and of Nextcloud's files that no backup had a good copy of."""
    rows = []
    for part, module, todo in ((PHOTOS, photo_restore, PHOTOS_ELSEWHERE), (NEXTCLOUD, nextcloud_anew, FILES_ELSEWHERE)):
        listed = Path(config['data_mount']) / module.LIST_FILE
        count = files_restore.names_in(config, module.LIST_FILE)
        if count and parts.get(part) == BACK:
            rows.append((counted(count, module.SOME_LOST, list=technical(str(listed))), todo))
    return rows


def row_of(part, why, todo):
    return filled('{part}: {why}', part=bring_back.part_name(part), why=why), todo


def not_back(config, journal, part, state):
    """The row of a part that did not come back; None for one that did, or one nobody misses."""
    if state == BACK:
        return None
    if part == PHOTOS:  # said with Immich, which waits for them
        return None
    if part == VPN:
        return vpn_row(config, journal, state)
    if state == WITHOUT:
        todo = {LOGINS: LOGINS_BY_HAND, IMMICH: IMMICH_BY_HAND}.get(part, BY_HAND)
        return row_of(part, filled(NOT_BROUGHT_BACK, why=journal.why(part).rstrip('.')), todo)
    if state == ASIDE and part in GOES_ON:
        return GOES_ON[part], ''
    if state in STILL_TO_COME:
        return unfinished_row(config, part)
    if part == IMMICH:
        return row_of(IMMICH, APP_HAS_DATA if state == HAS_DATA else IMMICH_HAS_NO_COPY, IMMICH_BY_HAND)
    if state == HAS_DATA:
        return row_of(part, APP_HAS_DATA, BY_HAND if journal.fact(app_replace.ASKED) else ASKS_NEXT)
    return row_of(part, NEW_APP, '')


def unfinished_row(config, part):
    """A part an earlier step of this run stopped before."""
    if part == IMMICH and immich_restore.waits_for_photos(config):
        return immich_restore.PHOTOS_FIRST_SAID, ''
    if part == NEXTCLOUD and nextcloud_anew.waits_for_files(config):
        return nextcloud_anew.FILES_FIRST, ''
    return row_of(part, NEXTCLOUD_WAITS if part == NEXTCLOUD else 'It is not back yet.', RUN_AGAIN)


def vpn_row(config, journal, state):
    """The download VPN is missed only where it was used, or may have been: downloads without it
    show the home address, so that is said. Where qBittorrent waits for it, said has a row of
    its own."""
    if download_vpn.held(config):
        return None
    if state == WITHOUT:
        return row_of(VPN, filled(NOT_BROUGHT_BACK, why=journal.why(VPN).rstrip('.')), VPN_AGAIN)
    if state == NOT_HELD and download_vpn.wanted(config, config['data_mount']):
        return row_of(VPN, VPN_NOT_HELD, VPN_AGAIN)
    return None


def older_kept(config):
    """The row of the apps with data here whose settings are also in an older drive's night. Not
    once the person chose to keep what the apps have (app_replace.offer)."""
    if Journal(config).fact(app_replace.ASKED):
        return []
    night = bring_back.older_night(config)
    if night is None:
        return []
    apps = [
        app_named(app)
        for app in media_services(config)
        if app in bring_back.apps_in(night) and not account_store.fresh(config, app)
    ]
    return (
        [(counted(len(apps), OLDER_KEPT, apps=listed(apps), date=bring_back.shown(night.made)), OLDER_NEXT)]
        if apps
        else []
    )


def lines(config):
    """The same for the terminal's last screen, one text for each line."""
    back, missing = said(config)
    rows = ['  ' + ' '.join(filter(None, row)) for row in missing]
    return [line for line in (back, *([NOT_BACK_TITLE, *rows] if rows else [])) if line]


def for_page(config):
    """The same for the finishing page: titled lists of {text, todo}, as its other lists are."""
    back, missing = said(config)
    lists = [{'title': 'Your apps from before', 'items': [item(back)]}] if back else []
    if missing:
        lists.append({'title': 'Not brought back', 'items': [item(*row) for row in missing]})
    return lists


def item(text, todo=''):
    return {'text': text, 'todo': todo, 'retry': None}
