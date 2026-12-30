"""Take an app away from the dashboard's Add apps page, and keep its data.

  sudo python3 add_apps.py run <item>:remove --config <kept settings> [--also <my-config.json>]

The page's Remove button (behind the PIN) asks the control service, which starts the same
service as an add (nekoserver-add@<item>:remove). There is no second way of removing an app:
this switches the item off in the settings, as setup's first page does, and runs setup. Each
of setup's own steps then takes its part of the app away: the containers (`docker compose
down`, never with volumes), its schedules, its addresses, what the other apps know of it,
and its place on the dashboard, in the backups and on the update night. No step deletes the
app's Compose file, its settings, its database, a file of the person's or a backup, so an
Add later starts the app as it was.

The report, the lock and the setup run are the add's (add_apps.at_work_alone). A removal at
work keeps a journal on the apps drive: when a power cut or a restart stops it,
nekoserver-remove-resume.service carries it on at the next start (resume).
"""

import copy
import json
import subprocess
import time
from pathlib import Path

import add_apps
import explanations
from neko_common import (
    APP_GROUPS,
    DOWNLOADS,
    FINDING,
    LOCATIONS,
    app_named,
    atomic_json,
    cloud_files,
    ensure_directory,
    files_root,
    music_downloads,
    music_library,
    photo_library,
    read_settings,
    safe_path,
)
from status_checks import DOCKER_ANSWERS
from translatable import counted, filled, listed, technical

FACTS = add_apps.FACTS['remove']
ITEMS = tuple(FACTS['items'])
WORDS = {FACTS['word']: False, FACTS['together']: True}
JOURNAL_FORMAT = 'neko-remove-v1'
REMOVE = 'remove'
# The two small switches have the same title on their cards: a removal names each in full.
NAMES = {
    'movies_downloads': 'Finding and downloading films and shows',
    'music_downloads': 'Finding and downloading music',
}


def name_of(item):
    return NAMES.get(item) or explanations.EXTRA_BY_ID[item]['title']


def parse(instance):
    """(the item, whether the apps that need it go with it) from the unit's instance, or None
    when it names no removal."""
    item, _, word = str(instance).partition(':')
    return (item, WORDS[word]) if item in ITEMS and word in WORDS else None


# ---- what goes and what stays --------------------------------------------------------------


def goes_with(config, item):
    """The parts that count now and no longer do without `item`, as they need it: finding and
    downloading films without Films and shows, the download VPN without any download app."""
    now = add_apps.states(config)
    without = {**now, item: False}
    return [
        extra['id']
        for extra in explanations.EXTRAS
        if extra['id'] != item
        and explanations.counts(now, extra['id'])
        and not explanations.counts(without, extra['id'])
    ]


def inside(config, item):
    """The parts inside the item's own card that go with it: they are apps of their own."""
    return [other for other in goes_with(config, item) if explanations.EXTRA_BY_ID[other].get('under') == item]


def switch_off(config, item):
    """`item` switched off in `config` as setup's first page saves it, with the switches inside
    its card. The download VPN keeps its own switch: downloads added again later never start
    without the VPN the person chose."""
    before = add_apps.with_address(config)
    for part in [*inside(config, item), item]:
        explanations.set_extra(config, explanations.EXTRA_BY_ID[part], False)
    add_apps.listed_addresses(config, before)
    return config


def set_up(config, app):
    import gateway_tools

    return gateway_tools.installed(config, app)


def apps_of(item):
    """Every app the item can have a part in: its own, those of the switch inside its card, and
    the ones both kinds of downloads share. Which of them go depends on what stays on."""
    if item == 'nextcloud':
        return ['nextcloud']
    key = explanations.EXTRA_BY_ID[item]['key']
    shared = {DOWNLOADS} if key in {*FINDING, *FINDING.values()} else set()
    return [app for app, groups in APP_GROUPS.items() if {key, *shared} & set(groups)]


def leaving(config, item):
    """The apps that are set up now and no longer are without `item`."""
    without = switch_off(copy.deepcopy(config), item)
    return [app for app in apps_of(item) if set_up(config, app) and not set_up(without, app)]


def names(apps):
    return [app_named(app) for app in apps]


def file_folders(config, item):
    """[(what, folder)]: where the person's own files of this item are."""
    if item == 'media_photos':
        return [('Your photos', photo_library(config))]
    if item == 'media_music':
        return [('Your music', music_library(config))]
    if item == 'music_downloads':
        return [('Downloaded music', music_downloads(config))]
    if item == 'nextcloud':
        return [('Your files', cloud_files(config))]
    films, shows, downloads = (files_root(config, 'movies') / folder for folder in LOCATIONS['movies'][1])
    if item == 'movies_downloads':
        return [('Downloads', downloads)]
    return [('Your films', films), ('Your shows', shows)]


def folders(config, item):
    """[{what, path}]: every folder of the item that stays, for the page. Settings that name
    no usable drive folder (setup says so by itself) leave the person's files out."""
    own = add_apps.item_apps(explanations.EXTRA_BY_ID[item])
    root = Path(config['data_mount']) / 'appdata'
    settings = root / own[0] if len(own) == 1 else root
    try:
        files = file_folders(config, item)
    except RuntimeError:
        files = []
    rows = [(filled('Settings of {apps}', apps=listed(names(own))), settings), *files]
    return [{'what': what, 'path': str(path)} for what, path in rows]


def removal(config, item):
    """What the page says before a removal, or None for a part that is no app: its name, the
    apps that go, those of them that need it (`needed_by`: they go only when the person
    says so), the extras that stop with it, and the folders that stay."""
    if item not in ITEMS or not config.get('data_mount'):
        return None
    own = add_apps.item_apps(explanations.EXTRA_BY_ID[item])
    inner = inside(config, item)
    apps = leaving(config, item)
    return {
        'name': name_of(item),
        'apps': names(apps),
        'needed_by': names([app for app in apps if app not in own]) if inner else [],
        'stops': [explanations.EXTRA_BY_ID[part]['title'] for part in goes_with(config, item) if part not in inner],
        'folders': folders(config, item),
    }


# ---- the removal ---------------------------------------------------------------------------

REMOVE_WORDS = add_apps.Words(
    refused='{title} was not removed: {why}',
    stopped=(
        'Removing it stopped because of a problem. Its data is still on your server. To try again, select Retry on its '
        'card on this page. The error: {problem}'
    ),
)
NEEDED = '{name} is needed by {apps}. Nothing was changed. Remove them together with it, or remove them first.'


def remove(item, together, settings, also=None, out=print, setup=add_apps.run_setup, now=time.time, docker=None):
    """The whole removal (see the top of this file). Returns its report row."""
    word = FACTS['together'] if together else FACTS['word']
    row = add_apps.new_row(item, name_of(item), f'{item}:{word}', now, action=REMOVE)

    def refusal(config):
        """Why this removal may not go ahead by itself: apps need the item."""
        needed_by = [] if together else (removal(config, item) or {}).get('needed_by')
        return filled(NEEDED, name=name_of(item), apps=listed(needed_by)) if needed_by else None

    return add_apps.at_work_alone(
        row,
        REMOVE_WORDS,
        settings,
        lambda config: removed(item, (settings, also), config, row, out, setup, docker or containers),
        out,
        now,
        refusal,
    )


def removed(item, files, config, row, out, setup, docker):
    """The removal itself, once nothing else is at work. The journal goes once the outcome is
    known, whichever it is: from then on the page's Retry is the way."""
    # The steps the server has, never more: a step that never ran here has nothing of the item
    # to take away, and a removal must not set up what the person left out.
    profile, plan = add_apps.server_profile(config, add_apps.every_step())
    steps = steps_of(config, item, plan)
    # Every step that waits or failed before the removal is as it was: none of its doing.
    add_apps.planned(row, plan, steps, steps, config)
    add_apps.write_report(config, row)
    keep_journal(config, row['unit'])
    try:
        add_apps.change_settings(files, lambda c: switch_off(c, item), 'Switched off in {file}', out)
        out(f'Removing {row["title"]}: setup runs the {profile} profile. The log: {add_apps.log_path(config)}')
        ran, stopped, after = add_apps.setup_ran(files, config, profile, setup)
        status, said = outcome(item, row, after, read_settings(files[0]), ran, docker)
        row.update(status=status, said=stopped + said)
        add_apps.book_failures(row, item, after, ran)
    finally:
        forget_journal(config)


def steps_of(config, item, plan):
    """The steps that take the item, and what is inside its card, away: in setup's order."""
    wanted = {step for part in [item, *inside(config, item)] for step in add_apps.own_steps(part, plan)}
    return [step for step in plan if step in wanted]


def containers(app):
    """The IDs of the app's containers, running or not."""
    done = subprocess.run(
        ['docker', 'ps', '-aq', '--filter', f'label=com.docker.compose.project=neko-{app}'],
        capture_output=True,
        text=True,
        timeout=DOCKER_ANSWERS,
        check=True,
    )
    return done.stdout.split()


def still_there(item, config, docker):
    """The item's apps that are switched off and still have a container, or None when Docker
    did not say."""
    try:
        return [app for app in apps_of(item) if not set_up(config, app) and docker(app)]
    except (OSError, subprocess.SubprocessError):
        return None


REMOVED = '{name} is removed. Its data is still on your server.'
FIND_IT_AGAIN = 'To use it again, select Add on its card. It then finds its settings and files again.'
STAYS = 'Nothing was deleted: its data is still on your server.'
STILL_THERE = {
    'one': '{apps} is not removed yet.',
    'other': '{apps} are not removed yet.',
}
NOT_KNOWN = 'NekoServer could not check whether its apps are stopped, because Docker did not answer.'
STOPPED_ONLY = '{name} is stopped, but a part of your server may still list it.'


def outcome(item, row, after, config, ran, docker):
    """What came of the removal, for the page: (status, what to say). "pass" only when none of
    its apps has a container left and no step failed that worked before."""
    left = still_there(item, config, docker)
    failed = failures(row, after) if ran is True else [add_apps.not_reached(ran)]
    if left == [] and not failed:
        return 'pass', [filled(REMOVED, name=row['title']), FIND_IT_AGAIN]
    if left is None:
        first = NOT_KNOWN
    elif left:
        first = counted(len(left), STILL_THERE, apps=listed(names(left)))
    else:
        first = filled(STOPPED_ONLY, name=row['title'])
    return 'fail', [first, *failed, STAYS, add_apps.RETRY_HERE]


FAILING = ('failed', 'blocked', 'running')


def failures(row, after):
    """A line for each step of the removal that did not finish, unless it was left the same way
    before (row's "before")."""
    from wizard import title

    lines = []
    for step in row['steps']:
        record, before = after.get(step, {}), row['before'].get(step, {})
        same = all(record.get(key) == before.get(key) for key in ('status', 'reason'))
        if record.get('status') in FAILING and not same:
            lines.append(f'{title(step)}: {add_apps.reason_of(record)}')
    return lines


# ---- a removal a power cut stopped ---------------------------------------------------------


def journal_path(config):
    import upgrade

    return safe_path(upgrade.ssd(config) / FACTS['journal'])


def keep_journal(config, unit):
    path = journal_path(config)
    ensure_directory(path.parent, 0o700)
    atomic_json(path, {'format': JOURNAL_FORMAT, 'unit': unit})


def forget_journal(config):
    journal_path(config).unlink(missing_ok=True)


def unfinished(config):
    """The service of the removal a power cut stopped, or None. Only one that names a removal
    this release knows: its name is given to systemctl."""
    try:
        saved = json.loads(journal_path(config).read_text())
    except (OSError, ValueError):
        return None
    unit = saved.get('unit') if isinstance(saved, dict) and saved.get('format') == JOURNAL_FORMAT else None
    prefix, suffix = add_apps.UNIT, '.service'
    if not isinstance(unit, str) or not (unit.startswith(prefix) and unit.endswith(suffix)):
        return None
    return unit if parse(unit[len(prefix) : -len(suffix)]) else None


# At a start the backups and the check a night missed may be at work first: the removal waits
# for them this long, looking this often (seconds). After that the page's Retry finishes it,
# or the next start.
RESUME_WAIT = 2 * 60 * 60
RESUME_LOOK = 30


def resume(settings, out=print, run=subprocess.run, sleep=time.sleep, clock=time.monotonic):
    """At a start of the server: the removal that was cut off is run again, in the service it
    ran in, so the page shows it at work. Nothing is left to do when setup has run since (it
    takes away what is switched off). Returns whether it was started."""
    config = read_settings(settings)
    unit = unfinished(config)
    report = add_apps.last_report(config)
    if unit is None or (report.get('unit') == unit and not add_apps.stands(config, report)):
        forget_journal(config)
        return False
    until = clock() + RESUME_WAIT
    while add_apps.busy(config):
        if clock() >= until:
            out('The removal that was cut off was not carried on: another job is still at work.')
            return False
        sleep(RESUME_LOOK)
    if unfinished(config) != unit:
        return False  # the person finished it with Retry, or added the app again, meanwhile
    out(f'Carrying on the removal that was cut off: {technical(unit)}')
    run(['systemctl', 'start', '--no-block', unit], check=True, capture_output=True, text=True, timeout=60)
    return True
