"""Pure checks for selected modules, before any installer module can mutate OS state."""

import re
from neko_common import DASHBOARD_DEFAULT_PORT, host_timezone, valid_time, whole_number
from translatable import filled, technical
from modules import (
    app_backup,
    dashboard,
    heartbeat,
    host_backup,
    notifications,
    server_os,
    nextcloud,
    maintenance,
    music,
    network_storage,
)


def nextcloud_default(config, plan=()):
    """ "enabled" missing under "nextcloud" means Nextcloud is set up, as its own step and
    the account step read it. Written in once, here, so the dashboard, the gateways, the
    backups and the monthly update (which read a missing one as false) see the same
    answer. Without a "nextcloud" section at all it is added only when this run sets
    Nextcloud up: otherwise nothing installed it, and false is right."""
    opts = config.get('nextcloud')
    if opts is None and 'nextcloud' in plan:
        opts = config['nextcloud'] = {}
    if isinstance(opts, dict):
        opts.setdefault('enabled', True)


def validate(config, plan):
    nextcloud_default(config, plan)
    steps_own_checks(config, plan)
    check_locations(config)
    check_groups(config)
    check_switches(config, plan)
    if 'media' in plan:
        check_media(config)
    check_numbers(config, plan)
    check_photos(config, plan)


def steps_own_checks(config, plan):
    """Each step's own check of its settings, for the steps of this run."""
    validators = {
        'music': music.options,
        'network_storage': network_storage.options,
        'nextcloud': nextcloud.options,
        'maintenance': maintenance.options,
        'server_os': server_os.settings,
        'dashboard': dashboard.options,
        'notifications': notifications.options,
        'heartbeat': heartbeat.interval,
        'host_backup': host_backup.settings,
        'app_backup': lambda c: app_backup.definitions(c, '/runtime', '/config'),
    }
    for name in plan:
        if name in validators:
            validators[name](config)


def check_locations(config):
    """Each place ("locations") names a drive this server has."""
    from neko_common import DRIVE_KEYS, LOCATIONS, extra_drives, not_a_drive

    places = config.get('locations', {})
    drives = {*DRIVE_KEYS, *extra_drives(config)}
    storage = config.get('storage') if isinstance(config.get('storage'), dict) else {}
    for key, value in places.items() if isinstance(places, dict) else ():
        if key in LOCATIONS and value not in drives and isinstance(storage.get(value), dict):
            raise RuntimeError(
                filled(
                    '"{key}" under "locations" in my-config.json: {why}',
                    key=technical(key),
                    why=not_a_drive(config, value),
                )
            )
    # "backups": moved to the media drive or an extra drive from the dashboard.
    if not isinstance(places, dict) or any(
        k not in (*LOCATIONS, 'backups') or v not in drives or (k, v) == ('backups', 'ssd') for k, v in places.items()
    ):
        raise RuntimeError(
            '"locations" in my-config.json may name only photos, music, cloud, movies or backups, each set to "ssd", '
            '"media" or a drive under "storage" (the backups never on "ssd"). Setup stops until it is fixed.'
        )


# A settings group or switch of the wrong kind.
MUST_BE_GROUP = (
    '"{group}" in my-config.json must be a group of settings in braces ({ ... }). Setup stops until it is fixed.'
)
MUST_BE_BOOLEAN = '"{key}" under "{group}" in my-config.json must be true or false. Setup stops until it is fixed.'


def check_groups(config):
    """The groups the steps read are objects ({...})."""
    for group in ('tv', 'onboarding', 'docker', 'photos', 'networking', 'guided_setup'):
        values = config.get(group, {})
        if not isinstance(values, dict):
            raise RuntimeError(filled(MUST_BE_GROUP, group=technical(group)))
    if type(config.get('guided_setup', {}).get('enabled', True)) is not bool:
        raise RuntimeError(filled(MUST_BE_BOOLEAN, key=technical('enabled'), group=technical('guided_setup')))


def check_switches(config, plan):
    """The on/off settings of this run's steps are true or false."""
    switches = {
        'tv': ('desktop_shortcuts', 'bluetooth', 'keep_awake', 'big_picture'),
        'onboarding': (
            'enabled',
            'collect_sources',
            'configure_indexers',
            'configure_libraries',
            'configure_request_providers',
            'search_and_request_in_jellyfin',
            'streamyfin',
            'streaming',
        ),
        'docker': ('install_engine', 'enable_service'),
        'photos': ('deploy_immich',),
        # Downloads through a VPN (download_vpn.py).
        'media': ('download_vpn',),
        'networking': ('tailnet_only', 'samba_media_write'),
    }
    for name in plan:
        group = 'networking' if name == 'samba' else name
        for key in switches.get(group, ()):
            values = config.get(group, {})
            if key in values and type(values[key]) is not bool:
                raise RuntimeError(filled(MUST_BE_BOOLEAN, key=technical(key), group=technical(group)))


def check_media(config):
    """The media apps' account, peer port and web address."""
    values = config.get('media', {})
    for key in ('uid', 'gid'):
        value = values.get(key, 1000)
        if type(value) is not int or not 1 <= value <= 2**32 - 2:
            raise RuntimeError(
                filled(
                    '"{key}" under "media" in my-config.json must be an account number from 1 to 4294967294. Setup '
                    'stops until it is fixed.',
                    key=technical(key),
                )
            )
    from modules import media as media_module

    peer = media_module.torrent_port(values)
    if peer is not None and peer == config.get('dashboard', {}).get('port', DASHBOARD_DEFAULT_PORT):
        raise RuntimeError(
            filled(
                '"torrent_port" under "media" in my-config.json is {port}, which is the dashboard\'s port. Choose '
                'another port for one of them. Setup stops until it is fixed.',
                port=peer,
            )
        )
    if values.get('bind_ip', '127.0.0.1') != '127.0.0.1':
        raise RuntimeError(
            '"bind_ip" under "media" in my-config.json must be 127.0.0.1: the media apps\' own pages open only on this '
            'server. Setup stops until it is fixed.'
        )
    check_subtitles(config)


# Said when the hidden switch of the automatic subtitles is not true or false.
SUBTITLES_SWITCH = (
    'The subtitles switch in the settings file ({setting}) must be true or false, so setup stops here. Take the '
    'line out to keep automatic subtitles, or set it to false to leave Bazarr out.'
)
SUBTITLES_GROUP = (
    '{group} in the settings file must be a group of settings, such as {example}, so setup stops here. Fix the '
    'line, or take it out.'
)


def check_subtitles(config):
    """The automatic subtitles' settings (SUBTITLES.md): the hidden switch and the languages."""
    section = config.get('subtitles', {})
    if not isinstance(section, dict):
        raise RuntimeError(
            filled(SUBTITLES_GROUP, group=technical('subtitles'), example=technical('{"languages": ["he", "en"]}'))
        )
    if 'wanted' in section and type(section['wanted']) is not bool:
        raise RuntimeError(filled(SUBTITLES_SWITCH, setting=technical('subtitles.wanted')))
    import subtitles

    subtitles.saved_languages(config)


def check_numbers(config, plan):
    """The time zone, and the waits and intervals of this run's steps."""
    if set(plan) & {'media', 'photos', 'photo_backup', 'photo_preservation', 'music_backup', 'maintenance'}:
        host_timezone(config)
    if 'media_monitor' in plan:
        whole_number(config.get('monitoring', {}), 'monitoring', 'interval_minutes', 60, 15, 1440)
    if 'onboarding' in plan:
        whole_number(config.get('onboarding', {}), 'onboarding', 'wait_seconds', 180, 0, 600)
    if set(plan) & {'account_credentials', 'accounts'}:
        import account_store

        account_store.enabled(config)
        whole_number(config.get('accounts', {}), 'accounts', 'wait_seconds', 180, 0, 600)


def check_photos(config, plan):
    """Immich's version, the photo archive's timing and the weekly copy's settings."""
    opts = config.get('photos', {})
    if 'photos' in plan:
        value = opts.get('immich_version', 'auto')
        if value != 'auto' and (not isinstance(value, str) or not re.fullmatch(r'v\d+\.\d+\.\d+', value)):
            raise RuntimeError(
                '"immich_version" under "photos" in my-config.json must be "auto" or an Immich release such as '
                'v1.135.3. Setup stops until it is fixed.'
            )
    if 'photo_preservation' in plan:
        for key, default, minimum in (('archive_interval_minutes', 60, 15), ('archive_min_age_seconds', 600, 60)):
            maximum = 10080 if key == 'archive_interval_minutes' else 31536000
            whole_number(opts, 'photos', key, default, minimum, maximum)
        _time(opts, 'database_backup_time', '02:15')
    if 'photo_backup' in plan:
        check_weekly_copy(opts)


def check_weekly_copy(opts):
    """The weekly copy of the photos: its time, its day and the backup drive's filesystem."""
    _time(opts, 'backup_time', '03:00')
    if opts.get('backup_weekday', 'Sun') not in ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'):
        raise RuntimeError(
            '"backup_weekday" under "photos" in my-config.json must be Mon, Tue, Wed, Thu, Fri, Sat or Sun. Setup '
            'stops until it is fixed.'
        )
    if opts.get('external_backup_fstype', 'ext4') not in ('ext4', 'xfs', 'btrfs', 'exfat'):
        raise RuntimeError(
            '"external_backup_fstype" under "photos" in my-config.json must be ext4, xfs, btrfs or exfat. Setup stops '
            'until it is fixed.'
        )


# Settings a release reads or writes that the template (config.json) does not show: with
# the template's own keys, the keys a mistyped one is compared with (unknown_settings).
SETTINGS_BEYOND_TEMPLATE = {
    '': (
        *('locations', 'placement', 'drives', 'media_apps', 'install', 'acceptance_scope'),
        # setup's own notes: KNOWN_STEPS, installer.RETENTION_REVIEWED, existing_page.ASKED and
        # COPIES, and "channel_reviewed", which settings files set up before 1.2.0 still hold
        *(
            'profile_steps_known',
            'retention_reviewed',
            'channel_reviewed',
            'existing_media_asked',
            'existing_media_copy',
        ),
        'existing_media_answered',  # existing_page.ANSWERED
        'cards',  # the backup cards switch (explanations.EXTRAS "backup_cards"), saved once chosen
        'family_nest',  # the Family Nest switch and its sides (modules/family_nest.py), saved once chosen
        'encrypted_backups',  # the switch of a feature still being built (runtime/src/backup_keys), off when it is not there
        'subtitles',  # the automatic subtitles' languages and hidden switch (subtitles.py, SUBTITLES.md)
    ),
    'tv': ('big_picture',),  # asked once by the TV step (modules/tv.big_picture), saved once answered
    'docker': ('persistent_root',),
    'photos': (
        'backup_time',
        'backup_weekday',
        'database_backup_time',
        'external_backup_network',
        'external_backup_wanted',
    ),
    'music': ('backup_time', 'your_login'),
    'networking': ('allow_tailnet_to_lan', 'lan_cidr', 'lan_ip'),
    'gateway': ('lan_ports',),
    'dashboard': ('remote', 'owners'),
    'subtitles': ('languages',),
}
# Groups whose keys are names you choose (a step, a profile, a drive): not checked.
FREE_NAMES = ('modules', 'profiles', 'storage', 'drives', 'placement', 'install', 'locations')


def unknown_settings(config, template, where='the settings file'):
    """A warning for each key no release knows, so a mistyped one ("media.servics") is not
    taken silently with its setting left at the default. Inside a group
    only a key close to a known one is named, since setup itself saves answers
    ("wanted") under any group."""
    import difflib

    said = []
    if not template:  # no template to compare with: nothing can be said
        return said
    top = [*template, *SETTINGS_BEYOND_TEMPLATE['']]
    for key, value in config.items():
        if key.startswith('_'):  # a comment of yours
            continue
        if key not in top:
            said.append(unknown_warning(key, difflib.get_close_matches(key, top, 1, 0.75), where))
            continue
        known = template.get(key)
        if key in FREE_NAMES or not isinstance(value, dict) or not isinstance(known, dict):
            continue
        said += unknown_inside(key, value, known, where)
    return said


def unknown_warning(name, close, where):
    """The warning for one key no release knows, with the known one it is closest to."""
    if close:
        return filled(UNKNOWN_CLOSE, name=technical(name), where=where, close=technical(close[0]))
    return filled(UNKNOWN, name=technical(name), where=where)


UNKNOWN = 'Warning: "{name}" in {where} is not a setting NekoServer knows, so it does nothing. Check its spelling.'
UNKNOWN_CLOSE = (
    'Warning: "{name}" in {where} is not a setting NekoServer knows, so it does nothing. Did you mean "{close}"? '
    'Check its spelling.'
)


def unknown_inside(key, value, known, where):
    """The warnings for the keys inside the group `key`: only one close to a known key is
    named, since setup itself saves answers ("wanted") under any group."""
    import difflib

    names = [*known, *SETTINGS_BEYOND_TEMPLATE.get(key, ()), 'wanted', 'enabled']
    said = []
    for inner in value:
        close = difflib.get_close_matches(inner, names, 1, 0.75)
        if inner not in names and not inner.startswith('_') and close:
            said.append(unknown_warning(f'{key}.{inner}', [f'{key}.{close[0]}'], where))
    return said


def _time(opts, key, default):
    """The time `key` under "photos" is a time of day as HH:MM."""
    value = opts.get(key, default)
    if not valid_time(value):
        raise RuntimeError(
            filled(
                '"{key}" under "photos" in my-config.json must be a time of day as HH:MM, not {value}. Setup stops '
                'until it is fixed.',
                key=technical(key),
                value=technical(repr(value)),
            )
        )


# ----- Steps added to the template's profiles after a settings file was made

# Where a settings file records the template's profiles as last merged into it: a step
# listed there but missing from your own profile was taken out on purpose and stays out.
KNOWN_STEPS = 'profile_steps_known'


def new_step(step, known):
    """The step is new to this settings file (not one you took out): the file's record of
    the template's steps (`known`) does not list it. A file without a record (written by
    hand) is taken as it is."""
    return known is not None and step not in known


def insert_after_neighbour(mine, template, step):
    """`step` put into `mine` after the nearest step before it in the template's order."""
    before = template[: template.index(step)]
    place = max((mine.index(s) + 1 for s in before if s in mine), default=0)
    mine.insert(place, step)


def merge_profile(name, own, steps, known):
    """One profile: the template's new steps added to your list, in their place."""
    lines = []
    for step in steps:
        if step not in own and new_step(step, known):
            insert_after_neighbour(own, steps, step)
            lines.append(
                filled(
                    'Settings: the step "{step}" (new since your settings were made) is added to the {profile} profile.',
                    step=technical(step),
                    profile=technical(name),
                )
            )
    return lines


def merge_profiles(config, template):
    """Steps a newer release added to the template's profiles are added to the settings'
    profiles of the same name (a settings file keeps the profiles it was made with, so an
    upgraded server would never run them). Your own additions stay, and so do steps you
    took out. Returns (one line per step added, whether the settings changed); the record
    of the template's steps is brought up to date."""
    theirs = template.get('profiles') if isinstance(template.get('profiles'), dict) else {}
    mine = config.setdefault('profiles', {})
    if not isinstance(mine, dict):
        return [], False
    record = config.get(KNOWN_STEPS) if isinstance(config.get(KNOWN_STEPS), dict) else {}
    lines = []
    for name, steps in theirs.items():
        if isinstance(steps, list) and isinstance(mine.get(name, []), list):
            known = record.get(name) if isinstance(record.get(name), list) else None
            lines += merge_profile(name, mine.setdefault(name, []), steps, known)
    updated = {name: list(steps) for name, steps in theirs.items() if isinstance(steps, list)}
    changed = bool(lines) or updated != record
    config[KNOWN_STEPS] = updated
    return lines, changed


def expected_steps(config, template):
    """The steps a full installation is meant to run: the template's full profile without
    the ones you took out, plus your own additions, in the template's order."""
    mine = config.get('profiles', {}).get('full', []) if isinstance(config.get('profiles'), dict) else []
    record = config.get(KNOWN_STEPS) if isinstance(config.get(KNOWN_STEPS), dict) else {}
    known = record.get('full') if isinstance(record.get('full'), list) else None
    full = template.get('profiles', {}).get('full', []) if isinstance(template.get('profiles'), dict) else []
    wanted = [s for s in full if s in mine or new_step(s, known)]
    return wanted + [s for s in mine if s not in wanted]
