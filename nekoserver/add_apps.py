#!/usr/bin/env python3
"""Add an app or an optional extra after setup, from the dashboard's Add apps page.

  sudo python3 add_apps.py run <item>[:<choice>] --config <kept settings> [--also <my-config.json>]

Taking an app away again runs through here too ("<item>:remove"): remove_apps.py, which
shares the lock, the setup run and the report below.

The page's Add button (behind the PIN) asks the control service, which starts
nekoserver-add@<item>.service (modules/dashboard.py writes it); that service runs this
file from the installed release's own folder on the app SSD. There is no second
installer. It:
1. switches the item on in the settings, under the same key setup's first page saves
   (explanations.EXTRAS), in the kept settings and in the file setup was run from;
2. runs this release's setup with those settings, without questions and without
   updating the system, for the steps this server is set up with (upgrade.setup_profile),
   as an upgrade does: setup's own steps install the app, make its account, connect it to
   the other apps, give it its addresses, add it to the backups and show it on the
   dashboard;
3. writes what came of it to the add's report on the app SSD, which the page shows.

It holds the operation lock from start to end, so an upgrade or a drive move does not
start meanwhile and the nightly backups and the monthly check give way. It does not start
while setup, an upgrade, a backup or the monthly check is at work.

Without a keyboard, setup's input is empty, so a question it would ask ends at once; the
steps that ask something check for a terminal first and take their default or stop with
"needs setup" and a plain reason (tests/test_add_apps.py goes through each one).
"""

import argparse
import copy
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

import explanations
from translatable import filled, listed, technical
from neko_common import (
    APP_GROUPS,
    FINDING,
    OPERATION_BUSY,
    OPERATION_LOCK,
    SETUP_LOCK,
    SHARED,
    SUBTITLE_APP,
    atomic_json,
    checked_settings,
    ensure_directory,
    fresh_readings,
    hold_operation,
    immich_wanted,
    read_settings,
    safe_path,
    without_stop,
)

ROOT = Path(__file__).resolve().parent
FACTS = SHARED['add_apps']
ITEMS = tuple(FACTS['items'])
CHOICES = FACTS['choices']
FORMAT = FACTS['format']
UNIT = FACTS['unit']
# The steps whose result is the item's own: what the page says came of the add. An app is
# also given its addresses, its backup and its tile on the dashboard (CONNECTING). An
# extra's page or card is set up by the dashboard's step, so that step is its own too.
OWN_STEPS = {
    'media_photos': ('photos', 'accounts', 'photo_preservation', 'photo_backup'),
    'media_movies': ('media', 'accounts', 'onboarding'),
    'movies_downloads': ('media', 'accounts', 'onboarding'),
    'media_music': ('media', 'accounts', 'music'),
    'music_downloads': ('media', 'accounts', 'onboarding', 'music'),
    'nextcloud': ('nextcloud', 'accounts'),
    'tv': ('tv', 'dashboard'),
    'family_nest': ('family_nest', 'family_library', 'tailscale', 'dashboard'),
    'backup_cards': ('backup_cards', 'dashboard'),
}
CONNECTING = ('gateway_lan', 'gateway_tailnet', 'app_backup', 'dashboard')
TAILSCALE = 'https://login.tailscale.com/admin/machines'


# ---- the page's list -------------------------------------------------------------------


def item_apps(extra):
    """The apps that are this item (the ones it shows as installed by): Immich for Photos,
    Jellyfin for Movies and shows, Sonarr, Radarr and Seerr for finding and downloading
    films; none for an extra."""
    if extra['id'] == 'nextcloud':
        return ['nextcloud']
    if not extra.get('group'):
        return []
    key = extra['key']
    finding = set(FINDING.values()) - {key}
    return [app for app, groups in APP_GROUPS.items() if key in groups and not finding & set(groups)]


def switched_on(config, extra):
    """Whether the settings have this part switched on, as setup's first page reads them
    on a server set up already. The download VPN: setup's answer (the collector reads the
    dashboard's own switch live). Photos: Immich set up, as the photos step reads it (an
    older release switched Immich off with photos.deploy_immich alone)."""
    if extra['id'] == 'download_vpn':
        import download_vpn

        return download_vpn.setting(config)
    if extra['id'] == 'media_photos':
        return immich_wanted(config)
    # Setup sets up only the media apps on the settings' own list, when they have one
    # (media.services, as a 1.x server may have left an app off it). Bazarr is not looked
    # for there: it comes with Sonarr and Radarr whatever the list says (SUBTITLE_APP).
    services = config.get('media', {}).get('services')
    needed = set(item_apps(extra)) - {SUBTITLE_APP}
    if extra.get('group') and isinstance(services, list) and not needed <= set(services):
        return False
    return explanations.extra_state(config, extra, server=True) is True


def states(config):
    """Every part with whether the settings have it on: {id: on or off}."""
    return {extra['id']: switched_on(config, extra) for extra in explanations.EXTRAS}


def choice_of(extra, now, config):
    """The tick shown before Add, as {label, hint, default}, or None: for Movies and shows
    and for Music, their "Also find and download new ones"; for Steam, Big Picture. For a
    part switched on already (`now`), the default is its saved tick, so a Try again never
    switches on what the person turned off."""
    which = CHOICES.get(extra['id'])
    on = now[extra['id']]
    if which == 'downloads':
        finding = explanations.FINDING_SWITCH[extra['key']]
        default = now[finding['id']] if on else finding['on_default']
        return {'label': finding['title'], 'hint': finding['explanation'], 'default': default}
    if which == 'big_picture':
        import questions

        asked = questions.Q['tv_big_picture']
        # The terminal's default: Enter alone means yes.
        default = config.get('tv', {}).get('big_picture') is True if on else True
        return {'label': asked['title'].rstrip('?'), 'hint': asked['hint'], 'default': default}
    return None


def needs_said(extra):
    """What has to be on before this part is offered, in the first page's words."""
    if extra.get('needs_said'):
        return extra['needs_said']
    return listed([explanations.EXTRA_BY_ID[other]['title'] for other in extra.get('needs', ())], 'or')


class NotHere(NamedTuple):
    """Why a part can't be on this PC (`why`, None when it can). `packages`: the ones that must be
    installed first, when that is all it waits for. The dashboard looks for them again on each
    reading and each Add (collect.rs not_here_now), as `why` is written only when setup runs."""

    why: str | None
    packages: tuple = ()


CAN_BE_HERE = NotHere(None)


def catalogue(config, not_here=None):
    """The Add apps page's list, from setup's first page (explanations.EXTRAS) in its own
    words: what each part does and needs, whether the settings have it on, how it is added
    from the dashboard and, in `not_here`, why one can't be on this PC ({id: NotHere}).
    Whether each one is installed is read live by the collector (collect.rs add_apps)."""
    import remove_apps

    now = states(config)
    items = []
    for extra in explanations.shown():
        offered = not extra.get('needs') or any(explanations.counts(now, other) for other in extra['needs'])
        way = extra.get('dashboard', 'terminal')
        absent = (not_here or {}).get(extra['id'], CAN_BE_HERE)
        items.append(
            {
                'id': extra['id'],
                'title': extra['title'],
                'explanation': extra['explanation'],
                'small': extra.get('small'),
                'requires': extra.get('requires'),
                'part': 'apps' if extra['part'] == 'apps' else 'extras',
                'under': extra.get('under'),
                'step': extra['step'],
                'apps': item_apps(extra),
                'on': now[extra['id']],
                'way': way if way != 'add' or extra['id'] in ITEMS else 'terminal',
                'why': extra.get('dashboard_why'),
                'needs': None if offered else needs_said(extra),
                'not_here': absent.why,
                'missing_packages': list(absent.packages),
                'choice': choice_of(extra, now, config),
                'guide': explanations.GUIDES + extra['guide'] if extra.get('guide') else None,
                'removal': remove_apps.removal(config, extra['id']),
            }
        )
    return {'items': items, 'remove': REMOVE}


# Said under the list, for the parts without a Remove button.
REMOVE = (
    'To switch off an extra, run setup again in a terminal on the server (sudo bash install.sh) and switch '
    'it off on its first page. Its data stays saved.'
)


def not_here_reasons(config, tv_reason=None):
    """{id: why it can't be on this PC (NotHere)} for the part that depends on the PC: Steam on your
    TV needs a desktop and a Linux that has Steam (modules/tv.py decides it the same way)."""
    absent = tv_reason() if tv_reason else tv_not_here(config)
    return {'tv': absent} if absent.why else {}


# Said after host.ARCH_NEW_PACKAGES: the update it speaks of can bring a new Linux kernel, and
# install.sh then stops until the server has restarted.
ARCH_MAY_RESTART = (
    'If the update installs a new Linux kernel, setup stops and asks you to restart the server. Restart it, then '
    'run the command again.'
)


def tv_not_here(config):
    """Why Steam on your TV can't be set up on this PC (NotHere). A Flatpak Steam counts as
    Steam: the TV step uses it. On Arch every package the step would install must already
    be installed. Elsewhere the repositories are not asked here, as that refreshes the
    package lists on every setup run: the add's TV step says what to switch on, and its
    Try again looks again."""
    import host
    from modules import tv

    try:
        family = host.current()
    except (host.Unsupported, OSError, RuntimeError):
        return CAN_BE_HERE
    reason = tv.unavailable_reason(family)
    if reason:
        return NotHere(reason)
    if not tv.has_desktop():
        return NotHere(tv.NO_DESKTOP)
    if family.name != 'arch':
        return CAN_BE_HERE
    try:
        flatpak = tv.flatpak_steam(tv.desktop_user(config)[1])
    except (OSError, RuntimeError):
        flatpak = None
    wanted = tv.wanted_packages(config.get('tv', {}), tv.graphics(), bool(tv.browser()), flatpak=bool(flatpak))
    missing = [p for p in wanted if not family.installed(p)]
    try:
        unoffered = tv.unoffered(family, missing)
    except (OSError, RuntimeError):
        unoffered = []  # the package lists could not be read: the TV step says what is missing
    # Flatpak Steam runs without steam-devices: the step leaves it out when it is not offered.
    if flatpak and 'steam-devices' in unoffered:
        missing.remove('steam-devices')
        unoffered.remove('steam-devices')
    # The TV step installs whatever of its packages is missing, and an add can't on Arch.
    if not missing:
        return CAN_BE_HERE
    sentences = [
        filled('Steam on your TV needs packages that are not installed yet: {packages}.', packages=_names(missing))
    ]
    if unoffered:
        sentences.append(filled('To get {packages}: {how}', packages=_names(unoffered), how=tv.steam_source(family)))
    sentences += [host.ARCH_NEW_PACKAGES, ARCH_MAY_RESTART, "On setup's first page, switch Steam on your TV on."]
    return NotHere(' '.join(sentences), tuple(name for wanted in missing for name in family.names(wanted)))


def _names(packages):
    """Package names as a list in a sentence."""
    return listed([technical(name) for name in packages])


# ---- what an add does -----------------------------------------------------------------


def parse(instance):
    """(the item, its tick or None) from the unit's instance: "<item>" or "<item>:<choice>".
    An item that is not one the page can add, or a choice it does not have, is refused."""
    item, _, choice = str(instance).partition(':')
    if item not in ITEMS:
        raise ValueError(filled('{item} is not something the Add apps page adds.', item=technical(item)))
    if choice and choice != CHOICES.get(item):
        raise ValueError(filled('{item} has no choice "{choice}".', item=technical(item), choice=technical(choice)))
    return item, (choice == CHOICES[item]) if item in CHOICES else None


def switch_on(config, item, choice=None):
    """The item switched on in `config`, under the key setup's first page saves it with, and
    its tick saved as the page gave it: finding and downloading for Movies and shows and for
    Music, Big Picture for Steam on your TV. A part inside a card switches its card on too."""
    extra = explanations.EXTRA_BY_ID[item]
    before = with_address(config)
    explanations.set_extra(config, extra, True)
    if extra.get('under'):
        explanations.set_extra(config, explanations.EXTRA_BY_ID[extra['under']], True)
    which = CHOICES.get(item)
    if which == 'downloads':
        explanations.set_extra(config, explanations.FINDING_SWITCH[extra['key']], bool(choice))
    elif which == 'big_picture':
        config.setdefault('tv', {})['big_picture'] = bool(choice)
    if item == 'media_photos':
        config.setdefault('photos', {})['deploy_immich'] = True
    with_its_apps(config, item, downloads=bool(choice) if which == 'downloads' else bool(extra.get('under')))
    listed_addresses(config, before)
    return config


def with_address(config):
    """The apps that are set up and can have an address of their own."""
    import gateway_tools

    return {app for app in gateway_tools.DEFAULT_SERVICES if gateway_tools.installed(config, app)}


def listed_addresses(config, before):
    """The person's own list of apps with an address ("services" under "gateway"), brought up
    to date with the apps set up now: setup stops at a list that names an app that is gone,
    and gives an app left off it no address. `before`: the apps set up before the change,
    so one the person left off the list stays off it. The shipped list follows the apps by
    itself, and takes the place of a list that would be empty."""
    import gateway_tools

    gateway = config.get('gateway')
    listed_now = gateway.get('services') if isinstance(gateway, dict) else None
    if not isinstance(listed_now, list) or listed_now == list(gateway_tools.DEFAULT_SERVICES):
        return
    here = with_address(config)
    kept = [app for app in listed_now if app in here or app not in gateway_tools.DEFAULT_SERVICES]
    new = [app for app in gateway_tools.DEFAULT_SERVICES if app in here - before and app not in kept]
    gateway['services'] = [*kept, *new] or list(gateway_tools.DEFAULT_SERVICES)


def with_its_apps(config, item, downloads):
    """A media item's apps put on the settings' own list of apps ("services" under "media"),
    when the settings have one: that list wins over the switches, so an app left off it
    would not be set up, whatever the switch says. Nothing else on the list changes."""
    media = config.get('media')
    if not isinstance(media, dict) or not isinstance(media.get('services'), list):
        return
    from modules.media import SERVICES

    extra = explanations.EXTRA_BY_ID[item]
    card = explanations.EXTRA_BY_ID[extra['under']] if extra.get('under') else extra
    key = card.get('key')
    if key not in FINDING:
        return
    finding = FINDING[key]
    wanted = {app for app, groups in APP_GROUPS.items() if key in groups and (downloads or finding not in groups)}
    if downloads:
        wanted |= {app for app, groups in APP_GROUPS.items() if 'downloads' in groups}
    media['services'] = [app for app in SERVICES if app in media['services'] or app in wanted]


def save_switch(paths, item, choice, out=print):
    """The item switched on in each settings file (change_settings)."""
    change_settings(paths, lambda config: switch_on(config, item, choice), 'Switched on in {file}', out)


def change_settings(paths, change, said, out=print):
    """A switch written into each settings file (the kept one, and the one setup was run
    from when it is another): what else is in them stays, and each keeps its owner."""
    for path in dict.fromkeys(Path(p) for p in paths if p):
        if not path.is_file():
            continue
        config = read_settings(path)
        owner = (path.stat().st_uid, path.stat().st_gid)
        atomic_json(path, change(config))
        if os.geteuid() == 0:
            os.chown(path, *owner, follow_symlinks=False)
        out(filled(said, file=technical(str(path))))


def server_profile(config, modules):
    """The profile this server is set up with (upgrade.setup_profile) and its steps, in
    order; "full" when none of the settings' profiles is recorded."""
    import installer
    import upgrade

    profiles = merged_profiles(config)
    chosen = upgrade.setup_profile({**config, 'profiles': profiles}, modules)
    if chosen not in profiles:
        chosen = 'full'
    return chosen, installer.ordered(modules, profiles[chosen])


def profile_for(config, item, modules):
    """The profile an add runs, and its steps: the server's own (server_profile), or "full"
    when that one leaves the item's step out (a server set up with a smaller profile by
    hand). Its steps then connect the new app to everything else. A narrower run (the
    item's step and the ones it needs) would leave out the steps that connect it: the
    gateways, the backups and the dashboard need nothing of an app, so no app's step pulls
    them in."""
    import installer

    profile, plan = server_profile(config, modules)
    if explanations.EXTRA_BY_ID[item]['step'] in plan:
        return profile, plan
    return 'full', installer.ordered(modules, merged_profiles(config)['full'])


def every_step():
    """Every step this release's setup has."""
    import installer

    return installer.load_modules(ROOT / 'modules')


def merged_profiles(config):
    """The settings' profiles with the steps this release added (installer.template_steps)."""
    import installer

    merged = copy.deepcopy(config)
    installer.template_steps(merged)
    return merged.get('profiles') or {}


def report_path(config):
    import upgrade

    return upgrade.ssd(config) / FACTS['report']


def log_path(config):
    import upgrade

    return upgrade.ssd(config) / FACTS['log']


def write_report(config, row):
    """The add's report on the app SSD (only while it is mounted); a report that can't be
    written never stops the add."""
    import upgrade

    upgrade.keep_report(report_path(config), row)


def last_report(config):
    """The add's report as it is now ({} when there is none)."""
    import json

    try:
        report = json.loads(safe_path(report_path(config)).read_text())
    except (OSError, ValueError, RuntimeError):
        return {}
    return report if isinstance(report, dict) else {}


def failed_by(config, report):
    """The items whose adds left each step failing, from the add's report: a card that
    shares the step (Movies and Music's "Also find and download", the media step) is not
    blamed for another item's failure (collect.rs add_state). It holds only while the add
    stands: a setup run at the server, by a Drives job or on the update night leaves a
    failure that is no one's (collect.rs add_apps reads it the same)."""
    return report.get('failed_by', {}) if stands(config, report) else {}


def stands(config, report):
    """Whether setup has not run since the add of `report` ended. An add a restart or
    power cut stopped ended with the last line its setup run wrote in the add's log. A
    power cut loses the log's last seconds (setup syncs its state file, not its log), so
    the add's run is taken to reach a minute past that line."""
    import upgrade

    finished = report.get('finished_at')
    try:
        setup_ran = (upgrade.ssd(config) / upgrade.STEPS).stat().st_mtime
        if finished is None:
            # One cut off before its setup run began still has an earlier add's log.
            finished = max(log_path(config).stat().st_mtime + 60, report.get('started_at') or 0)
    except (OSError, RuntimeError):
        setup_ran = 0
    return finished is None or setup_ran <= finished


def busy(config):
    """Why an add can't start now, or None: setup, an upgrade, a drive move, a backup or
    the monthly check is at work, or the computer waits for a restart."""
    import upgrade

    recovery = upgrade.ssd(config) / 'installer/recovery.lock'
    return upgrade.nothing_at_work(lock=SETUP_LOCK, recovery=recovery, monthly=True) or upgrade.restart_pending()


def fresh_log(config):
    """The add's log, started anew (the one before kept as add.log.1)."""
    path = safe_path(log_path(config))
    ensure_directory(path.parent, 0o700)
    if path.exists():
        os.replace(path, safe_path(path.with_name(path.name + '.1')))
    return path


def run_setup(project, settings, account, log_file, profile, run=subprocess.run):
    """This release's setup for `profile`, with the saved settings, without questions and
    without updating the system, as an upgrade runs it (upgrade.launch_setup). Its exit code.
    Setup writes each line to the log at once (PYTHONUNBUFFERED), so the page shows where
    it is, and the last lines reach the log even when the add is cut off."""
    import upgrade

    arguments = ['--profile', profile, '--apply', '--config', str(settings)]
    return upgrade.launch_setup(project, arguments, account, log_file, run, {'PYTHONUNBUFFERED': '1'})


def connecting(item):
    """The steps that connect the item to the rest of the server (CONNECTING) for an app;
    none for an extra, whose steps are all its own."""
    return CONNECTING if item_apps(explanations.EXTRA_BY_ID[item]) else ()


def own_steps(item, plan):
    """The steps whose result is the item's (OWN_STEPS, with CONNECTING for an app), in
    the order setup ran them."""
    wanted = set(OWN_STEPS[item]) | set(connecting(item))
    return [step for step in plan if step in wanted]


def same_apps_waiting(record, earlier):
    """Whether the accounts step waited for the same apps in two runs (its records): by the
    list it keeps (apps_waiting), or by the words for a record an older release wrote."""
    mine, theirs = record.get('apps_waiting'), earlier.get('apps_waiting')
    if isinstance(mine, list) and isinstance(theirs, list):
        return sorted(mine) == sorted(theirs)
    return old_same_reason(record, earlier)


def old_same_reason(record, earlier):
    """For a record of 2.0.0-rc.13 or earlier, which keeps only the words: the same words."""
    return record.get('reason') == earlier.get('reason')


# What to do next, said on the Add apps page by where the person is: the item's card has a
# Retry while its add did not end well, and none once it is added.
RETRY_HERE = (
    'To try again, select Retry on its card on this page. It runs setup again for this part, so you don\'t need a '
    'terminal.'
)
TAILSCALE_SIGN_IN = (
    'Tailscale: this server is not signed in. On the server, run  sudo tailscale up  and open the link it prints.'
)
TAILSCALE_THEN_SETUP = TAILSCALE_SIGN_IN + ' Then run setup again in a terminal on the server (sudo bash install.sh).'
NO_APP_FILES = '{name} was not set up, because {apps} got no settings file (compose.yaml).'


class StepSaid(NamedTuple):
    """What one step of the item that did not end well means for its add."""

    line: str  # said on the page
    failed: bool
    waiting: bool  # for something only a person can do


def reason_of(record):
    """Why a step did not finish, as its record says it."""
    return str(record.get('reason') or 'It did not finish.')[:600]


def not_reached(why):
    """Said when setup never got to its steps; `why`: the last thing it said, or ''."""
    return filled('Setup did not get to the steps. {why}', why=why) if why else STOPPED_BEFORE_STEPS


def step_said(item, step, record, earlier):
    """What the step's `record` says for the add (StepSaid), or None when there is nothing to
    say: it is done, it can't be had on this PC, or it waits as it did before the add
    (`earlier`: its record from then)."""
    from wizard import title

    status = record.get('status')
    # A step this PC can't have is no failure, except the item's own main step: Steam on
    # your TV not available here was not added.
    main = explanations.EXTRA_BY_ID[item]['step']
    if status == 'success' or (step != main and status == 'unavailable'):
        return None
    joining = step in connecting(item)
    same_logins = step == 'accounts' and same_apps_waiting(record, earlier)
    if (joining or same_logins) and status == earlier.get('status'):
        return None
    line = f'{title(step)}: {reason_of(record)}'
    # One left for later (Photos without a backup drive, the TV's tests) is said, and
    # waits for nothing: no Retry does it.
    if record.get('later') is True:
        return StepSaid(line, failed=False, waiting=False)
    # A blocked step was skipped because a step it needs did not finish: nothing of
    # the item's own was set up. Only a connecting step may wait without failing.
    blocked = status == 'blocked' and not joining
    return StepSaid(
        line,
        failed=blocked or status in ('failed', 'running', 'unavailable', None),
        waiting=status in ('needs_setup', 'blocked'),
    )


def steps_said(item, plan, states, before):
    """What each of the item's steps says for its add (StepSaid), those with something to say."""
    each = [step_said(item, step, states.get(step, {}), before.get(step, {})) for step in own_steps(item, plan)]
    return [said for said in each if said]


def tailscale_missing(item, plan, states):
    """Whether the item is reached through Tailscale, which this server is not signed in to."""
    if 'tailscale' not in plan or states.get('tailscale', {}).get('status') == 'success':
        return False
    return bool(item_apps(explanations.EXTRA_BY_ID[item])) or item == 'family_nest'


def good_to_know(item, states, config):
    """What the page says of the item however its add ended: where its login is, and the key
    streaming still needs."""
    lines = []
    if item_apps(explanations.EXTRA_BY_ID[item]) and states.get('account_credentials', {}).get('status') == 'success':
        import guided_setup

        command = guided_setup.login_command(config, '').rstrip()
        lines.append(f'Its login is saved with your other app logins. To see it, run this on the server:  {command}')
    if item in ('media_movies', 'movies_downloads') and streaming_key_needed(config):
        lines.append(
            "To stream films you don't have, paste your TMDB key on the card on the Apps page that asks for it."
        )
    return lines


def outcome(item, plan, states, config, ran, before=None):
    """What came of the add, for the page: (status, what to say, links). "pass": every one
    of the item's steps is done; "needs_you": one waits for something only a person can do
    (each said with its reason, and the way the dashboard or Tailscale gives it); "fail":
    one failed, or setup never got to the steps (`ran` is then what it said instead of
    True). A connecting step that waited `before` the add as it waits now (the phone's
    setup, say) and logins left for the same other apps before it are not the add's doing
    and are left out; a step left for later (a USB drive for the photo copy, the TV's
    tests) is said, and waits for nothing."""
    name = explanations.EXTRA_BY_ID[item]['title']
    if ran is not True:
        return 'fail', [not_reached(ran), RETRY_HERE], []
    told = steps_said(item, plan, states, before or {})
    lines, links = [said.line for said in told], []
    failed, waiting = any(said.failed for said in told), any(said.waiting for said in told)
    missing = not_set_up(item, config)
    if missing and not failed:
        # Every step ended well, but the item's own apps are not there: it was not added.
        lines.insert(0, filled(NO_APP_FILES, name=name, apps=listed([technical(app) for app in missing])))
        failed = True
    unfinished = failed or waiting
    if tailscale_missing(item, plan, states):
        lines.append(TAILSCALE_SIGN_IN if unfinished else TAILSCALE_THEN_SETUP)
        links.append({'label': 'Tailscale machines', 'url': TAILSCALE})
    if unfinished:
        # The steps' own reasons are setup's, for a terminal: from this page, Retry is the way.
        lines.append(RETRY_HERE)
    lines += good_to_know(item, states, config)
    if unfinished:
        return ('fail' if failed else 'needs_you'), lines, links
    return 'pass', [f'{name} is added.', *lines], links


def not_set_up(item, config):
    """The item's apps that setup did not set up (no Compose file of theirs on the app SSD,
    as the collector checks): a pass is only said for what is really there."""
    data = config.get('data_mount')
    if not isinstance(data, str) or not data:
        return []
    return [
        app
        for app in item_apps(explanations.EXTRA_BY_ID[item])
        if not (Path(data) / 'compose' / app / 'compose.yaml').exists()
    ]


def streaming_key_needed(config):
    """Streaming in Jellyfin waits for a TMDB key (p2p_stream.py says so in its report)."""
    import json
    import upgrade

    try:
        found = json.loads((upgrade.ssd(config) / 'reports/streaming-needs-key.json').read_text())
    except (OSError, ValueError, RuntimeError):
        return False
    return isinstance(found, dict) and found.get('needed') is True


def setup_reached_steps(log_file, written):
    """True when setup got to its steps (its Finished line is in the log since `written`),
    otherwise a sentence with the last thing it said ('' when it said nothing)."""
    import upgrade

    said = upgrade.log_since(log_file, written)
    if upgrade.FINISHED_LINE.search(said):
        return True
    last = next((line.strip() for line in reversed(said.splitlines()) if line.strip()), '')
    return filled('What setup said last: {said}', said=last) if last else ''


# Setup ended before its steps and said nothing about why.
STOPPED_BEFORE_STEPS = 'Setup stopped before it got to the steps.'


class Words(NamedTuple):
    """What the page is told of an add or a removal that did not take place, or stopped."""

    refused: str
    stopped: str


ADD_WORDS = Words(
    refused='{title} was not added: {why}',
    stopped=(
        'Adding it stopped because of a problem. To try again, select Retry on its card on this page. The error: {problem}'
    ),
)


def new_row(item, title, instance, now, **more):
    """The report of an add or a removal as it starts."""
    extra = explanations.EXTRA_BY_ID[item]
    return {
        'format': FORMAT,
        'item': item,
        'title': title,
        'choice': None,
        'unit': UNIT + instance + '.service',
        'status': 'running',
        'started_at': now(),
        'finished_at': None,
        'plan': [],
        'said': [],
        'links': [],
        'guide': explanations.GUIDES + extra['guide'] if extra.get('guide') else None,
        **more,
    }


def add(item, choice, settings, also=None, out=print, setup=run_setup, now=time.time):
    """The whole add (see the top of this file). Returns its report row."""
    row = new_row(item, explanations.EXTRA_BY_ID[item]['title'], instance_of(item, choice), now, choice=choice)
    return at_work_alone(
        row,
        ADD_WORDS,
        settings,
        lambda config: added(item, choice, (settings, also), config, row, out, setup),
        out,
        now,
    )


def at_work_alone(row, words, settings, work, out, now, refusal=None):
    """`work(config)` run while nothing else is at work, under the operation lock, with its
    report kept from start to end; or refused with the reason: another job's, or
    `refusal(config)`'s own. Returns the report row."""
    config = read_settings(settings)
    held = hold_operation(OPERATION_LOCK)
    why = OPERATION_BUSY if held is None else busy(config)
    said = without_stop(why) + '. Nothing was changed. Try again when it has finished.' if why else None
    if not said and refusal:
        said = refusal(config)
    if said:
        if held is not None:
            held.close()
        return refused(row, said, config, held is None, words, out, now)
    with held:
        try:
            work(config)
        except Exception as exc:
            # Said on the page rather than left "running": the report is the job's only word.
            row.update(status='fail', finished_at=now(), said=[filled(words.stopped, problem=str(exc))])
            write_report(config, row)
            raise
        row['finished_at'] = now()
        write_report(config, row)
        out(f'{row["title"]}: {row["status"]}. ' + ' '.join(row['said']))
    return row


def refused(row, said, config, held_by_another, words, out, now):
    """The report of an add or a removal that did not start, saying why (`said`)."""
    row.update(status='refused', finished_at=now(), said=[said])
    earlier = last_report(config)
    if held_by_another and earlier.get('status') == 'running':
        # The page shows the add at work from its report: the refusal is said here only.
        out(filled(words.refused, title=row['title'], why=said))
        return row
    # An add that did not end well (or was cut off) stays its card's state behind the
    # refusal, with its Retry (collect.rs last_add).
    unwell = earlier.get('status') in UNWELL
    row['earlier'] = earlier if unwell else earlier.get('earlier')
    row['failed_by'] = failed_by(config, earlier)
    write_report(config, row)
    return row


# How a report ends, or stands, whose add or removal did not end well.
UNWELL = ('fail', 'needs_you', 'running')


def added(item, choice, files, config, row, out, setup):
    """The add itself, once nothing else is at work: the switch saved, setup run, and its
    outcome put in `row`. `files`: (the kept settings, the file setup was run from)."""
    import remove_apps

    profile, plan = profile_for(config, item, every_step())
    # Only the steps outcome() forgives when they are as they were: the connecting ones and
    # the logins. The collector's last_add forgives the same ones by this.
    steps = own_steps(item, plan)
    planned(row, plan, steps, [s for s in steps if s in connecting(item) or s == 'accounts'], config)
    write_report(config, row)
    # A removal a power cut stopped is over: the setup run below finishes what it left.
    remove_apps.forget_journal(config)
    save_switch(files, item, choice, out)
    out(f'Adding {row["title"]}: setup runs the {profile} profile. The log: {log_path(config)}')
    ran, stopped, after = setup_ran(files, config, profile, setup)
    status, said, links = outcome(item, plan, after, read_settings(files[0]), ran, row['before'])
    row.update(status=status, said=stopped + said, links=links)
    book_failures(row, item, after, ran)


def planned(row, plan, steps, forgiven, config):
    """The steps setup runs and the item's own, put in `row`, with those of `forgiven` as
    they were before: a problem that was there already is not this add's."""
    import upgrade
    from wizard import title

    item = row['item']
    row['plan'] = [[step, title(step)] for step in plan]
    row['steps'] = steps
    # The item's steps as they were before its add, kept in the report: a Retry after
    # this item's add did not end well compares with the first add's "before", because a
    # problem that add left is not one that was there before it. Once setup has run since
    # that add, the steps are as that run left them, and the snapshot is taken anew.
    earlier = last_report(config)
    row['failed_by'] = failed_by(config, earlier)
    # A step this item's own add left failing is never "as it was before": another app's
    # add in between (which failed_by does not blame) must not make a Retry forgive it.
    own_failures = {s for s, who in row['failed_by'].items() if isinstance(who, list) and item in who}
    earlier = earlier.get('earlier') or {} if earlier.get('status') == 'refused' else earlier
    if (
        (earlier.get('item'), earlier.get('action')) == (item, row.get('action'))
        and earlier.get('status') in UNWELL
        and 'before' in earlier
        and stands(config, earlier)
    ):
        before = earlier['before']
    else:
        records = upgrade.step_records(config)
        before = {s: {k: records[s].get(k) for k in ('status', 'reason')} for s in forgiven if s in records}
    row['before'] = {s: was for s, was in before.items() if s not in own_failures}


def setup_ran(files, config, profile, setup):
    """Setup run with the changed settings, its output in the add's log: (True once it got
    to its steps, else what it said; what to say when it was stopped; each step's record
    afterwards)."""
    import upgrade

    settings, also = files
    log_file = fresh_log(config)
    run_with = also if also and Path(also).is_file() else settings
    stopped = []
    try:
        setup(ROOT, run_with, upgrade.owner(read_settings(settings)), log_file, profile)
        ran = setup_reached_steps(log_file, 0)
    except subprocess.TimeoutExpired:
        # Stopped in the middle of its steps: their records say how far it got.
        ran = True
        stopped = [
            'Setup ran for more than six hours, so NekoServer stopped it. The next try continues where it stopped.'
        ]
    except (OSError, subprocess.SubprocessError) as exc:
        ran = filled('Setup could not start. The error: {problem}', problem=str(exc))
    return ran, stopped, upgrade.step_records(config)


def book_failures(row, item, after, ran):
    """The steps left failing (`after`: their records) put down to the item in `row`, beside
    the owners the earlier ones have (failed_by)."""
    failing = {s for s, r in after.items() if r.get('status') in ('failed', 'blocked', 'running')}
    owners = {s: who for s, who in row['failed_by'].items() if s in failing and isinstance(who, list)}
    # Setup ran every step of the plan again, so a step of the item that it left failing is
    # this add's too, also when it failed before (a cut-off add's Try again, say).
    fresh = [s for s in row['steps'] if s in failing] if ran is True else []
    row['failed_by'] = owners | {s: sorted({*owners.get(s, []), item}) for s in fresh}


def instance_of(item, choice):
    """The unit's instance for an item and its tick (parse reads it back)."""
    return item + (':' + CHOICES[item] if choice and item in CHOICES else '')


def job_of(args, also):
    """What the service was started for: a removal a power cut stopped carried on, a removal,
    or an add. An instance that is none of them raises ValueError."""
    import remove_apps

    if args.action == 'resume':
        return lambda: remove_apps.resume(args.config)
    removal_of = remove_apps.parse(args.instance)
    if removal_of:
        return lambda: remove_apps.remove(*removal_of, args.config, also)
    item, choice = parse(args.instance)
    return lambda: add(item, choice, args.config, also)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('run', 'resume'))
    parser.add_argument('instance', nargs='?', default='', help='the item, as nekoserver-add@<item>.service names it')
    parser.add_argument('--config', type=lambda v: Path(checked_settings(v)), required=True)
    parser.add_argument('--also', help='the settings file setup was run from, switched on too')
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('Run it with sudo')
    also = args.also if args.also and Path(args.also).is_file() else None
    try:
        work = job_of(args, also)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        work()
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f'The add stopped: {exc}', file=sys.stderr)
        return 1
    finally:
        # Without them the page shows the step setup was on for up to a minute after its end.
        fresh_readings()
    # What happened is in the report the page shows; the service itself ends well.
    return 0


if __name__ == '__main__':
    sys.exit(main())
