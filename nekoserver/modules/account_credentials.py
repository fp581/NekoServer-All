"""Collect account choices once before app deployment; never print passwords."""

from translatable import counted, listed
import os
import sys
import account_store
from neko_common import ADMINISTRATOR, mount_path, verify_storage

DEPENDENCIES = ['storage', 'recovery']
DESCRIPTION = 'Console per-app login/password choices and private credential inventory'


def navidrome_is_new(config):
    """Navidrome has no data on the SSD yet: its logins are made by this release."""
    data = os.path.realpath(mount_path(config['data_mount']))
    folder = os.path.realpath(os.path.join(data, 'appdata', 'navidrome'))
    # The SSD's path comes from the settings file: the folder is looked at only once it
    # is proved to lie on the SSD with every link followed.
    if not folder.startswith(data + os.sep):
        raise RuntimeError(account_store.OUTSIDE)
    return not os.path.isdir(folder) or not os.listdir(folder)


def administrator_is_your_music_login(ctx):
    """On a server whose Navidrome logins are made now, the login the person is given
    for Navidrome is the administrator, as in every other app (neko_common.
    navidrome_login). Saved before the logins are made, so a run cut off in between
    still knows."""
    music = ctx.config.setdefault('music', {})
    if isinstance(music, dict) and music.get('your_login') != ADMINISTRATOR:
        music['your_login'] = ADMINISTRATOR
        if hasattr(ctx, 'persist_config'):
            ctx.persist_config()


def run(ctx):
    if not account_store.enabled(ctx.config):
        return
    if not ctx.apply:
        ctx.log('Account credentials: prompt/generate only during apply; no passwords in config/logs')
        return
    verify_storage(ctx.config)
    plan = getattr(ctx, 'plan', ('media', 'photos', 'nextcloud'))
    apps = account_store.selected(ctx.config, plan)
    if not apps:
        apps = account_store.selected(ctx.config, ('media', 'photos', 'nextcloud'))
    saved = account_store.load(ctx.config)['apps']
    missing = set(apps) - saved.keys()
    unattended = bool(missing) and not sys.stdin.isatty()
    if unattended:
        waiting = without_you(ctx.config, sorted(missing), first=not saved and not set_up_already(ctx))
        if waiting:
            return waiting
    if 'navidrome' in missing and navidrome_is_new(ctx.config):
        administrator_is_your_music_login(ctx)
    # Without the shared lock: only the saved logins change (each write atomic), and the
    # backups must not wait while a person looks up or types a login.
    if unattended:
        account_store.made_for_you(ctx.config, sorted(missing), output=ctx.log)
    else:
        account_store.collect(ctx.config, apps, allow_corrections=sys.stdin.isatty())
    ctx.log('Account choices saved under the private SSD secrets/accounts directory')


def set_up_already(ctx):
    """An earlier setup run finished this server: setup's record of the steps has its
    dashboard step done (the step that installs the dashboard, its control service and the
    Add apps page's unit). A server set up without any app has no logins saved, and is no
    first installation for that (logins saved already say the same)."""
    previous = getattr(ctx, 'previous', None) or {}
    record = previous.get('dashboard')
    return isinstance(record, dict) and record.get('status') == 'success'


# Apps whose data already needs the login it knows, which only a person can give.
HAS_DATA = {
    'one': (
        '{apps} already has data of its own, so setup needs the login it knows. Run  sudo bash install.sh  in a '
        'terminal window on the server and type it in'
    ),
    'other': (
        '{apps} already have data of their own, so setup needs the logins they know. Run  sudo bash install.sh  in '
        'a terminal window on the server and type them in'
    ),
}


def without_you(config, missing, first):
    """Setup runs without a keyboard (an app added from the dashboard's Add apps page) and
    these apps have no login yet: None when each one can be given a strong login made for
    it, as "Create strong passwords for me" makes them, or the step's needs_setup result.
    A first installation (`first`: no login saved and no earlier setup run finished the
    server, set_up_already) chooses how logins are made at a terminal, and an app that has
    data already needs the login it knows, which only a person can give."""
    if first:
        return {
            'status': 'needs_setup',
            'reason': 'Run  sudo bash install.sh  in a terminal window to choose each app\'s login and password',
        }
    known = sorted({account_store.APPS[app][0] for app in missing if not account_store.fresh(config, app)})
    if known:
        return {'status': 'needs_setup', 'reason': counted(len(known), HAS_DATA, apps=listed(known))}
    return None
