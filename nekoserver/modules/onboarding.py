"""Run onboarding from the persistent installer after media deployment."""

import guided_setup
import json
from translatable import counted, filled, listed
import known_fixes
import os
import account_store
import setup_progress
import subprocess
import sys
from pathlib import Path
from neko_common import (
    app_named,
    without_stop,
    APPS,
    SYSTEMD_UNITS,
    VERSION,
    check_units,
    apps_to_connect,
    atomic_json,
    media_services,
    remember_answer,
    safe_path,
    write_units,
)

DEPENDENCIES = ['media', 'recovery']
DESCRIPTION = 'Connect the apps for films, shows and music to each other'


DOCKER_DOWN_FIRST = 'Docker, which runs the apps, is not running, so setup could not connect the apps'
DOCKER_DOWN = DOCKER_DOWN_FIRST + '. Start it with  sudo systemctl start docker , then retry this step.'


def docker_running(run=subprocess.run):
    """Docker answers: the apps this step connects run in it. Asked first, so a Docker
    that is down is said as that, with its fix, instead of each app as "unavailable"."""
    try:
        done = run(
            ['docker', 'info', '--format', '{{.ServerVersion}}'],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        done = None
    if done is None or done.returncode != 0:
        raise known_fixes.KnownFailure(DOCKER_DOWN, 'docker_down', DOCKER_DOWN_FIRST)


def logins_not_verified(ctx):
    """With the accounts switched on, also when this step is tried again alone: the apps
    whose login this step signs in with (Jellyfin's for the libraries, qBittorrent's for
    the download clients) that is not verified yet, or Seerr's when setup has still to
    make it: connected first, Seerr's first-run page would be finished by hand, with an
    account setup can never sign in to afterwards. Such an app is left out of connecting
    (Jellyfin holds up the whole step).
    The other apps are reached with their API keys, and a login changed in the app
    itself (one setup made before) does not hold it up either."""
    if not account_store.enabled(ctx.config):
        return []
    apps = set(account_store.selected(ctx.config, ['media']))
    waiting = [app for app in ('jellyfin', 'qbittorrent') if app in apps]
    waiting = [app for app in waiting if not account_store.get(ctx.config, app, verified=True)]
    seerr = account_store.get(ctx.config, 'seerr') if 'seerr' in apps else None
    if seerr and seerr['allow_create'] and seerr['state'] != 'verified':
        waiting.append('seerr')
    return waiting


def not_connected(apps):
    """The reason for the apps left out because their login is not verified yet."""
    return counted(len(apps), NOT_CONNECTED, apps=listed([APPS[app][0] for app in apps]))


# Apps left out because their login is not verified yet, by their number.
NOT_CONNECTED = {
    'one': (
        '{apps} is not connected to the other apps yet, because the step App accounts has not checked its login. That step '
        'says why. Retry App accounts, then this step.'
    ),
    'other': (
        '{apps} are not connected to the other apps yet, because the step App accounts has not checked their logins. That '
        'step says why. Retry App accounts, then this step.'
    ),
}


def connecting(ctx, settings, cmd):
    """The connecting program's command: the connections made (--configure --apply), with
    Jellyfin's libraries and Seerr's request providers when those apps are set up."""
    cmd = [*cmd, '--configure', '--apply']
    services = media_services(ctx.config)
    if settings.get('configure_libraries', True) and 'jellyfin' in services:
        cmd.append('--libraries')
    if (
        settings.get('configure_request_providers', True)
        and 'seerr' in services
        and set(services) & {'sonarr', 'radarr'}
    ):
        cmd.append('--request-providers')
    return cmd


def connected_without_you(ctx, settings, cmd):
    """Nobody at a terminal, and connecting the apps was never finished: an upgrade from
    the dashboard or on the update night, of a server an earlier release left that way
    (one that could not add the sites behind Cloudflare, say). The connecting program
    runs as at a terminal, with the download sources' answer kept or the recommended ones,
    and asks nothing: what only a person can give (the TMDB key, a site's login) waits for
    the dashboard or the next run at a terminal, and never holds the step or the upgrade
    up. Returns its exit code."""
    cmd = connecting(ctx, settings, cmd)
    if settings.get('configure_indexers', True) and 'prowlarr' in media_services(ctx.config):
        cmd += ['--indexers', '--no-picker']
    from recovery_tools import lock

    with lock(ctx.config):
        return subprocess.run(cmd, check=False, stdin=subprocess.DEVNULL).returncode


def connected_with_you(ctx, settings, cmd):
    """The connecting program run with someone at the terminal: it makes the connections
    and asks what only a person can say. Returns its exit code."""
    cmd = connecting(ctx, settings, cmd)
    services = media_services(ctx.config)
    # Media a person already has is asked on setup's storage page (existing_page.py),
    # used where it is or copied: the connecting step does not ask for "sources".
    optional = []
    if settings.get('configure_indexers', True) and 'prowlarr' in services:
        optional.append('indexers')
    # The playback test is not one of them: it is never asked during the run
    # (witness_playback), so it is no reason to ask "ask them again?".
    ctx.optional_kept = guided_setup.optional_kept(ctx, optional)
    # The download sources step runs either way: with last time's answer kept it asks
    # nothing, and still adds the recommended sources Prowlarr lacks (an upgrade).
    cmd += ['--' + question for question in optional]
    if 'indexers' in ctx.optional_kept:
        cmd.append('--no-picker')
    # With the lock backups and monthly updates take: a nightly backup stopping the apps
    # while they are being connected would fail them half-way.
    from recovery_tools import lock

    # Inside setup's own process (setup_progress.run_program): its questions about
    # download sources and sign-ins are asked in the setup window too, and the lock is
    # let go while one waits for the person (the TMDB key, a site's account).
    with lock(ctx.config, asking=True):
        return setup_progress.run_program(cmd[1], cmd[2:])


def run(ctx):
    settings = ctx.config.get('onboarding', {})
    if not ctx.apply or not settings.get('enabled', True):
        ctx.log('Connecting the apps: not done in this run.')
        return
    if not apps_to_connect(ctx.config):
        # Jellyfin with its libraries, and the download apps, are what this step connects
        # (and asks about: the download sources, the indexers, the playback test).
        ctx.log(
            'Connecting the apps: films and shows and the downloads are switched off, so there is nothing to connect.'
        )
        follow_favourite_shows(ctx)
        return
    # First, on every setup run and upgrade: the job then runs this release's copy of
    # itself, also when connecting the apps does not pass this time.
    follow_favourite_shows(ctx)
    docker_running()
    waiting = logins_not_verified(ctx)
    if 'jellyfin' in waiting:  # the libraries and Seerr's link are made with Jellyfin's login
        prowlarr_through_vpn(ctx)  # the media step may have switched the VPN all the same
        return {'status': 'needs_setup', 'reason': not_connected(waiting)}
    release = safe_path(Path(ctx.config['data_mount']) / 'installer' / 'releases' / ('v' + VERSION))
    config = release / 'config.json'
    cmd = onboard_command(release, config, settings, waiting)
    sources_left = None
    if sys.stdin.isatty():
        result = connected_with_you(ctx, settings, cmd)
        extras_said(ctx, extras_reported(ctx.config))
    else:
        result = subprocess.run([*cmd, '--report-only'], check=False).returncode
        if not connected_before(ctx):
            # Apps not all connected before (one added on the dashboard, say) are
            # connected here, whatever the check said: the check fails on exactly what
            # connecting fixes (a new Sonarr not yet in Seerr), and passing it alone
            # can still leave a connection out (Lidarr's music folder).
            result = connected_without_you(ctx, settings, cmd)
        sources_left = sources_without_a_terminal(ctx, settings, release / 'media-connect.py', config)
        # Searching in Jellyfin and in Streamyfin for films you do not have ask nothing:
        # they are set up without a terminal too, so an upgrade or a run from the weekly
        # update gives them to a server set up before they existed.
        extras_said(ctx, extras_without_a_terminal(ctx, settings, waiting))
    remove_stale(ctx, release, config)
    prowlarr_through_vpn(ctx)
    if not result and not sources_left and not waiting:
        remember_connected(ctx.config)
    if result or sources_left:
        # Something to fix, said with its reason: a row of the finishing page, never a
        # question here: nothing is asked after the one approval that does not need the
        # running server. What is left is finished in the apps; the step's
        # Retry, or setup run again, checks it.
        why = first_problem(ctx.config) if result else sources_left
        ctx.log(
            filled('The media apps are installed, but connecting them to each other is not finished: {why}', why=why)
        )
        return {
            'status': 'needs_setup',
            'reason': filled(
                'Connecting the media apps to each other is not finished: {why}. Fix that in the app, then retry this step.',
                why=without_stop(why),
            ),
        }
    if waiting:
        ctx.log(
            filled(
                'The media apps are installed, but connecting them to each other is not finished. {why}',
                why=not_connected(waiting),
            )
        )
        return {'status': 'needs_setup', 'reason': not_connected(waiting)}
    ctx.log('The media apps are connected to each other.')
    witness_playback(ctx)


def onboard_command(release, config, settings, waiting):
    """The command that runs this release's onboard.py: with the wait the settings give,
    and leaving out the apps whose logins are not verified yet (`waiting`)."""
    script = release / 'onboard.py'
    if not script.is_file():
        raise RuntimeError(
            f'A file setup needs to connect the apps is missing from its recovery copy on the apps drive ({script}). Run setup '
            'again: it makes that copy anew.'
        )
    wait = int(settings.get('wait_seconds', 180))
    if not 0 <= wait <= 600:
        raise RuntimeError(
            '"wait_seconds" under "onboarding" in my-config.json must be from 0 to 600. Setup stops until it is fixed.'
        )
    cmd = [sys.executable, str(script), '--config', str(config), '--wait', str(wait)]
    cmd += [f'--leave-out={app}' for app in waiting]
    return cmd


def prowlarr_through_vpn(ctx):
    """Prowlarr's searches through the download VPN while it is on, and back to the home
    connection once it is off (download_vpn.py; the media step set qBittorrent up). What
    it finds (a proxy of the person's own that keeps Prowlarr's searches outside the VPN,
    say) is said here and on the dashboard's card."""
    import download_vpn

    said = download_vpn.prowlarr_proxy(ctx.config, download_vpn.deployed(ctx.config['data_mount']), ctx.log)
    if said:
        ctx.log('Downloads through a VPN: ' + said)
    download_vpn.say_on_card(ctx.config, said)


# Favourite shows keep coming (favourite_shows.py): every hour, a show someone favourited in
# Jellyfin that Sonarr does not follow is given to Sonarr for its new episodes.
FAVOURITES = 'nekoserver-favourite-shows'
FAVOURITES_TIMER = FAVOURITES + '.timer'
FAVOURITES_SERVICE = FAVOURITES + '.service'


def favourite_units(data, release):
    """{name: text} of the hourly job's service and timer."""
    return {
        FAVOURITES_SERVICE: '[Unit]\nDescription=NekoServer favourite shows keep coming\n'
        f'RequiresMountsFor={data}\nAfter=docker.service\n'
        '[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=10min\n'
        f'ExecStart=/usr/bin/python3 -Es {release}/favourite_shows.py run --config {release}/config.json\n',
        FAVOURITES_TIMER: '[Unit]\nDescription=NekoServer favourite shows keep coming\n'
        f'[Timer]\nOnBootSec=15min\nOnUnitInactiveSec=60min\nUnit={FAVOURITES_SERVICE}\n'
        '[Install]\nWantedBy=timers.target\n',
    }


def follow_favourite_shows(ctx, run=subprocess.run):
    """The hourly job set up where Jellyfin and Sonarr both are, and taken away where
    they are not (an app switched off since). Setup runs as root; anything else (a dry
    look) only says what would be done."""
    services = media_services(ctx.config)
    wanted = 'jellyfin' in services and 'sonarr' in services
    if os.geteuid() != 0:
        if wanted:
            ctx.log('Favourite shows: setup switches this on when it runs with sudo.')
        return
    units = [SYSTEMD_UNITS / name for name in (FAVOURITES_TIMER, FAVOURITES_SERVICE)]
    if not wanted:
        from modules._schedules import remove

        remove(units, run, ctx.log)
        return
    data = safe_path(ctx.config['data_mount'])
    release = data / 'installer' / 'releases' / ('v' + VERSION)
    definitions = favourite_units(data, release)
    check_units(definitions, 'favourite shows')
    write_units(definitions)
    for command in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', FAVOURITES_TIMER]):
        run(command, check=True, capture_output=True, text=True, timeout=60)
    ctx.log(
        'Favourite shows: when you make a show a favourite in Jellyfin, Sonarr looks for its new episodes. Checked every hour.'
    )


def connected_before(ctx):
    """Whether an earlier run finished connecting the apps there are now. An app added since
    (on the dashboard's Add apps page, or by a setup run without a terminal) is not
    connected yet, so the apps are connected again; so are they when no record says which
    apps were connected."""
    previous = getattr(ctx, 'previous', None)
    if isinstance(previous, dict) and previous.get('onboarding', {}).get('status') != 'success':
        return False
    connected = connected_apps(ctx.config)
    return connected is not None and set(media_services(ctx.config)) <= connected


# The apps the connecting program last connected, on the app SSD.
CONNECTED_RECORD = 'reports/connected-apps.json'


def connected_apps(config):
    """The apps the last finished connecting run connected, or None without a record."""
    try:
        apps = json.loads((Path(config['data_mount']) / CONNECTED_RECORD).read_text()).get('apps')
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return set(apps) if isinstance(apps, list) else None


def remember_connected(config):
    """The apps there are now, recorded as connected (after the connecting program ended well)."""
    atomic_json(Path(config['data_mount']) / CONNECTED_RECORD, {'apps': sorted(media_services(config))})


# The apps that other apps connect to. Taken out of media.services, their containers
# are stopped (modules/media.py), and the connections setup made to them are taken away.
CONNECTED = ('sonarr', 'radarr', 'lidarr', 'qbittorrent')
# Connections to these are not taken away by setup (they were not made by NekoServer
# alone, or can't be told apart from yours), so they are named for you to remove:
# {app: (the apps that keep them, what to do)}.
BY_HAND = {
    'prowlarr': (
        ('sonarr', 'radarr', 'lidarr'),
        (
            'Prowlarr is no longer one of your apps, but the download sources (indexers) it added to Sonarr, Radarr and Lidarr '
            'still point to it, so those apps will show errors. Remove them in each app, under Settings, Indexers.'
        ),
    ),
    'jellyfin': (
        ('seerr',),
        (
            'Jellyfin is no longer one of your apps, but Seerr is still linked to it, so Seerr cannot see what your library has. '
            'Link Seerr to another media server under Settings in Seerr, or switch Seerr off too.'
        ),
    ),
    'seerr': (
        ('jellyfin',),
        (
            'Seerr is no longer one of your apps, but two plugins in Jellyfin may still send requests to it. In Jellyfin, open '
            'Dashboard, Plugins: switch Seerr off in Jellyfin Enhanced, and clear the Seerr address in the Streamyfin plugin.'
        ),
    ),
}


def seerr_let_go(ctx, factory=None):
    """Jellyfin's two plugins that ask Seerr for films no longer do, signed in with Jellyfin's
    saved login. False when that could not be done: the person is then told how
    (BY_HAND). Adding Seerr again connects both again."""
    import jellyfin_requests
    import media_libraries
    import streamyfin_plugin

    client = None
    try:
        login = account_store.get(ctx.config, 'jellyfin', verified=True)
        if not login:
            return False
        client = (factory or media_libraries.Client)('jellyfin')
        media_libraries.sign_in(client, login['username'], login['password'])
        changed = [jellyfin_requests.disconnect(client), streamyfin_plugin.clear_address(client)]
    except (RuntimeError, OSError, ValueError, TypeError, KeyError):
        return False
    finally:
        if client is not None:
            client.close()
    if any(changed):
        ctx.log('Jellyfin no longer sends requests to Seerr, because Seerr is no longer one of your apps.')
    return True


def remove_stale(ctx, release, config):
    """Take away the connections setup made to an app taken out of media.services (one
    whose Compose file is still on the SSD): Prowlarr's link to it, the qBittorrent
    client in Sonarr, Radarr and Lidarr, Seerr's request provider. Left in place, the apps
    would show errors about it for good. Only connections setup made are removed (by
    their name and where they point); never a problem for this step, only said.
    An app whose group was switched off (Music, say) is stopped the same way while it
    stays in the list, so it counts as taken out: otherwise Prowlarr would keep its link
    to the stopped Lidarr and warn about it for good."""
    services = media_services(ctx.config)
    compose = Path(ctx.config['data_mount']) / 'compose'
    removed = [a for a in CONNECTED if a not in services and (compose / a / 'compose.yaml').is_file()]
    for app, (users, what) in BY_HAND.items():
        gone = app not in services and (compose / app / 'compose.yaml').is_file()
        if gone and set(users) & set(services) and not (app == 'seerr' and seerr_let_go(ctx)):
            ctx.log(what)
    if not removed:
        return
    ctx.log(
        filled(
            'Removing the connections setup made to apps you no longer have: {apps}.',
            apps=listed([app_named(app) for app in removed]),
        )
    )
    cmd = [sys.executable, str(release / 'media-connect.py'), '--config', str(config), '--remove-stale', '--apply']
    if subprocess.run(cmd, check=False).returncode:
        ctx.log(
            'Setup could not remove every connection to those apps. The messages above say which. They only cause warnings in the '
            'other apps. Remove them there, or run  sudo bash install.sh  again.'
        )


# Said when the download sources step without a terminal did not end well.
SOURCES_LEFT = 'the download sources could not all be set up in Prowlarr (the messages above say which)'


def sources_without_a_terminal(ctx, settings, script, config, run=subprocess.run):
    """The download sources step, which asks nothing once Prowlarr has sources or the
    answer was kept: Byparr set up as Prowlarr's proxy, a site Cloudflare turned away tried
    once more through it, the recommended sources Prowlarr lacks left for the dashboard's
    question, and Jellyfin's streaming given the list. An upgrade started from the
    dashboard, or on the update night, runs setup without a terminal, so this runs there
    too: otherwise Byparr would run with Prowlarr never using it. Returns what is left
    to do when the download sources could not all be set up, else None."""
    if not settings.get('configure_indexers', True) or 'prowlarr' not in media_services(ctx.config):
        return None
    from recovery_tools import lock

    cmd = [sys.executable, str(script), '--config', str(config), '--indexers', '--no-picker', '--apply']
    with lock(ctx.config):
        done = run(cmd, check=False, stdin=subprocess.DEVNULL).returncode == 0
    if done:
        return None
    ctx.log(
        'Setup could not set up every download source. The lines above say which. Run  sudo bash install.sh  again to try once '
        'more.'
    )
    return SOURCES_LEFT


# The report's check names of Jellyfin's three extras.
SEARCH_IN_JELLYFIN = 'jellyfin:search_and_request'
SEARCH_IN_STREAMYFIN = 'jellyfin:streamyfin'
STREAMING_IN_JELLYFIN = 'jellyfin:streaming'

# Extras that never hold setup up (media_readiness.REPORTED_ONLY), and what each is to the
# person: one that is not on is said with its reason, so "search in Jellyfin finds
# nothing new" never comes without a word of why.
EXTRAS = {
    SEARCH_IN_JELLYFIN: 'Searching in Jellyfin for films and shows you do not have',
    SEARCH_IN_STREAMYFIN: 'Searching in Streamyfin (the phone app) for films and shows you do not have',
    STREAMING_IN_JELLYFIN: 'Streaming in Jellyfin the films and shows you do not have',
}


def extras_reported(config):
    """The extras' rows of the report the connecting step wrote."""
    try:
        rows = json.loads((Path(config['data_mount']) / 'reports' / 'onboarding.json').read_text()).get('checks', [])
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get('check') in EXTRAS]


def extras_without_a_terminal(ctx, settings, waiting=()):
    """Jellyfin's plugins set up with its saved login, nobody asked anything. Their rows.
    An app in `waiting` (logins_not_verified) counts as absent, as it does for connecting."""
    import media_libraries

    services = [app for app in media_services(ctx.config) if app not in waiting]
    if 'jellyfin' not in services or not settings.get('configure_libraries', True):
        return []
    root = ctx.config['data_mount']
    # Each extra switched on (searching in Jellyfin only with Seerr there).
    wanted = {
        SEARCH_IN_JELLYFIN: 'seerr' in services and settings.get('search_and_request_in_jellyfin', True),
        SEARCH_IN_STREAMYFIN: settings.get('streamyfin', True),
        STREAMING_IN_JELLYFIN: settings.get('streaming', True),
    }
    client = None
    try:
        login = account_store.get(ctx.config, 'jellyfin', verified=True)
        if not login:
            return []
        client = media_libraries.Client('jellyfin')
        media_libraries.sign_in(client, login['username'], login['password'])
        rows = []
        if 'seerr' in services:
            rows += media_libraries.search_and_request_rows(client, root, True, wanted[SEARCH_IN_JELLYFIN])
        rows += media_libraries.streamyfin_rows(client, root, True, wanted[SEARCH_IN_STREAMYFIN], 'seerr' in services)
        return rows + media_libraries.streaming_rows(
            client, root, True, wanted[STREAMING_IN_JELLYFIN], 'prowlarr' in services
        )
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        return [{'check': check, 'status': 'needs_setup', 'reason': str(exc)} for check in EXTRAS if wanted[check]]
    finally:
        if client is not None:
            client.close()


def extras_said(ctx, rows):
    """Each extra that is not on, with why, in setup's own words."""
    for row in rows:
        if row.get('status') != 'pass' and row.get('check') in EXTRAS:
            ctx.log(
                filled(
                    '{extra} is not on yet: {why}. Run  sudo bash install.sh  again to try once more.',
                    extra=EXTRAS[row['check']],
                    why=without_stop(row.get('reason') or 'setup could not finish it'),
                )
            )


# Said for the connector's row, which has no reason of its own: its messages are above.
CONNECTOR = (
    'the app connections (Prowlarr and the download sources it was given, the download client, or the '
    "library folders; setup's log says which)"
)


def first_problem(config):
    """The first check onboarding's report (reports/onboarding.json on the SSD) did not
    pass, with its reason; a failed one before one still to set up. Tests only a person
    can do (a real playback) and extras (media_readiness.REPORTED_ONLY) are left out:
    they never hold setup up."""
    from media_readiness import REPORTED_ONLY

    try:
        rows = json.loads((Path(config['data_mount']) / 'reports' / 'onboarding.json').read_text()).get('checks', [])
    except (OSError, ValueError, AttributeError):
        rows = []
    rows = [
        r for r in rows if isinstance(r, dict) and r.get('status') != 'pass' and r.get('check') not in REPORTED_ONLY
    ]
    for wanted in ('fail', 'needs_setup'):
        row = next((r for r in rows if r.get('status') == wanted), None)
        if row is not None:
            return problem_line(row)
    return 'see the messages above'


def problem_line(row):
    """One report row said as "check: reason"."""
    if row.get('check') == 'connector':
        return CONNECTOR
    return str(row.get('check')) + (': ' + str(row['reason']) if row.get('reason') else '')


def playback_record(config):
    return Path(config['data_mount']) / 'reports/onboarding/playback.json'


# Said at the end of the step: the playback test is the person's, after setup.
PLAYBACK_LATER = (
    'Playing a film or show is not tested yet. When setup has finished, play one in Jellyfin. The list of things to test at '
    'the end of setup has it.'
)


def witness_playback(ctx):
    """A real playback test is evidence only a person can give, and it never blocks
    setup, so it is not asked during the run (the server is not usable yet then): it is
    noted as not tried yet, as a skip is, and the finishing page offers it to try ("Try it")
    once the server is usable."""
    if playback_record(ctx.config).exists():
        return
    if 'jellyfin' not in media_services(ctx.config):
        # No Jellyfin on this server (a music-only one): nothing to play a film in.
        return
    remember_answer(ctx.config['data_mount'], 'playback', 'skipped')
    ctx.log(PLAYBACK_LATER)
