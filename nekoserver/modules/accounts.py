"""Apply saved account choices before media connectors and private gateways."""

from translatable import counted, listed, technical
import guided_setup
import account_setup
import account_store
from modules import nextcloud
from neko_common import verify_storage
from recovery_tools import lock

# The apps run in Docker: with Docker down every account check fails at once, and the
# manual "finish this app" steps could not succeed either (no app is running).
DEPENDENCIES = ['storage', 'recovery', 'docker']
DESCRIPTION = 'Set up your account in each app and check that its saved login works'


# Apps whose accounts are not set up yet, by their number.
NOT_SET_UP = {
    'one': "This app's account is not set up yet: {apps}. Its saved password stays saved.",
    'other': 'These accounts are not set up yet: {apps}. Their saved passwords stay saved.',
}


def why_waiting(config, pending):
    """Why the apps of `pending` have no checked login yet. Immich that cannot start before
    its photos are restored has an account all the same: its own reason is said."""
    without_photos = 'immich' in pending and account_setup.immich_waits_for_its_photos(config)
    others = [app for app in pending if app != 'immich' or not without_photos]
    said = ['. '.join(account_setup.photos_first(config))] if without_photos else []
    if others:
        said.append(counted(len(others), NOT_SET_UP, apps=listed([technical(app) for app in others])))
    return ' '.join(said)


def run(ctx):
    if not account_store.enabled(ctx.config):
        return
    if not ctx.apply:
        ctx.log('This run only looked: no app account was set up or changed.')
        return
    verify_storage(ctx.config)
    apps = account_store.selected(ctx.config, getattr(ctx, 'plan', ('media', 'photos', 'nextcloud')))
    if not apps:
        # Only this step is running (the accounts profile, or a retry): every app set up
        # in the settings, never an app switched off since (its saved login stays saved).
        apps = account_store.selected(ctx.config, ('media', 'photos', 'nextcloud'))
    failures = {}
    with lock(ctx.config):
        pending = account_setup.provision(ctx.config, apps, output=ctx.log, failures=failures)
    pending = finish_pending(ctx, pending, failures)
    if 'nextcloud' in apps and 'nextcloud' not in pending:
        with lock(ctx.config):
            nextcloud.take_real_administrator(ctx)
    if pending:
        return {
            'status': 'needs_setup',
            'reason': why_waiting(ctx.config, pending),
            'apps_waiting': sorted(pending),
        }
    ctx.log('Your logins for the apps work and are saved.')
    for line in where_saved(ctx.config):
        ctx.log(line)


def where_saved(config):
    """Where the logins are, and how to see one: said wherever the account step ends. The
    file is the administrator's alone, so it is always named with the command that shows a
    login: a beginner cannot open the path alone."""
    command = guided_setup.login_command(config, '').rstrip()
    return [
        'The logins are saved on the apps drive, in a file only the administrator (root) can read.',
        f'To see a login, with a QR code for a phone:  {command}  . It lists the apps, and you choose one by its number. '
        'To go straight to one, add its name, such as jellyfin.',
    ]


def old_login_works(ctx, app, verify):
    """The login an app brought back from a backup had before, asked for until one works.
    False when it is left for later, or nobody is there to type it."""
    if not guided_setup.interactive(ctx):
        return False
    try:
        while account_store.ask_old_login(ctx.config, app, output=ctx.log):
            if verify():
                return True
    except EOFError:
        pass  # left for later: the next setup run asks again
    return False


def left_for_later(ctx, app, failure, remaining):
    """No page in the browser can finish this app's account now: its app never started, is not
    ready (qBittorrent blocking this PC after wrong passwords, Immich waiting for its photos)
    or did not answer (slow, restarting, its own server error), or its step needs an
    administrator login still not right (one of `remaining`). `failure`: its error, or None."""
    if account_setup.WAITS_FOR.get(app) in remaining or not account_setup.running(ctx.config, app):
        return True
    if failure is None or isinstance(failure, account_setup.WaitsForLogin):
        return False
    return not account_setup.answered(failure)


def finish_pending(ctx, pending, failures=None):
    """Keep saved choices; open manual setup only for accounts the API could not finish.
    `failures`: each checked app's error, from provision. Returns the apps still not done."""
    failures = failures or {}
    remaining = []
    for app in pending:
        # One left for later stays pending (the provision line said why), and is tried again
        # once the app answers or the administrator login it needs is right.
        if left_for_later(ctx, app, failures.get(app), remaining) or not finish_account(ctx, app, pending):
            remaining.append(app)
    return remaining


def finish_account(ctx, app, pending):
    """One app's account, finished with the person's help where it needs it. True once its
    saved login works."""

    def verify():
        with lock(ctx.config):
            return not account_setup.provision(ctx.config, [app], output=ctx.log)

    if account_setup.WAITS_FOR.get(app) in pending and verify():
        # Its administrator's login was just made right above: its step is tried again
        # with it, as its line promised, before anything is asked of the person.
        return True
    entry = account_store.get(ctx.config, app) or {}
    if account_store.restored(entry):
        # Its accounts are the old ones: nothing in its page can make the login made in
        # this setup fit, so the login it had before is asked for, until one works.
        return old_login_works(ctx, app, verify)
    if entry and account_store.listed_login(app, entry) and old_login_works(ctx, app, verify):
        # The person restored the list of app passwords: its login is offered in this run.
        return True
    return finish_in_its_page(ctx, app, verify)


def finish_in_its_page(ctx, app, verify):
    """The steps to finish the account in the app's own page. True once `verify` takes it,
    False when the person leaves it for later."""
    title, port = account_store.APPS[app]
    return guided_setup.checkpoint(
        ctx,
        'Finish ' + title,
        [
            'Open the app and finish the steps it shows for a first start. If it already has an account of yours, '
            'sign in with that one. Do not reset the app.',
            'Use the saved username or email address and password. "Show login" in the setup window shows them, and so '
            'does the question below this list in the terminal.',
            'If the app asks you to confirm an email address, open the message it sent and confirm it. An address '
            'setup made up for this server usually needs no confirming.',
            # Ctrl+C stops all of setup here (the line under the steps says so); Ctrl+D is
            # what leaves this one for later. account-setup.py alone named no command.
            'If the app does not take the saved login (it already had an account), leave this step for later with '
            'Ctrl+D. Then run  sudo bash install.sh  again and choose c when it asks about this app, to type '
            'the login the app has now.',
            'Then come back here and answer yes. Setup tries to sign in to the app again.',
        ],
        [('url', 'http://127.0.0.1:' + str(port) + '/')],
        verify=verify,
        logins=[app],
        ask='app_signed_in',
        values={'app': title},
    )
