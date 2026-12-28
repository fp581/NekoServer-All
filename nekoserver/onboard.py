#!/usr/bin/env python3
"""NekoServer media onboarding: safe orchestration of the existing connector.

Runs locally, never exports secrets, and distinguishes configuration from validation.
"""

import argparse
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import bazarr_setup
import media_libraries
import media_readiness
import seerr_providers
from setup_progress import run_program
from translatable import filled, listed
from neko_common import (
    read_settings,
    LOCATIONS,
    MEDIA_APPS,
    app_ports,
    app_wanted,
    atomic_json,
    checked_settings,
    default_settings,
    files_root,
    listed_media_apps,
    local_opener,
    music_library,
    safe_path,
)
from neko_common import mounted_here

# The apps on this computer: no proxy (sudo can keep http_proxy), no redirects.
OPENER = local_opener()

APPS = ('jellyfin', 'navidrome', 'sonarr', 'radarr', 'bazarr', 'lidarr', 'prowlarr', 'seerr', 'qbittorrent')
PORTS = app_ports(MEDIA_APPS)


def mount_ok(path):
    # The settings name the drive's folder: it is looked at only by its real path, and only
    # when that is the path asked for (a link is not a mounted drive). A NUL byte names no
    # folder, so it is no drive either (realpath would raise on it).
    if '\x00' in str(path):
        return False
    real = os.path.realpath(path)
    if not real.startswith(os.sep) or real != os.path.abspath(path):
        return False
    return os.path.isdir(real) and not os.path.islink(real) and mounted_here(real)


def report(root, media, check_http=True, apps=APPS, music=None):
    results = []
    for app in apps:
        results.append({'check': f'appdata:{app}', 'status': folder_status(safe_path(root / 'appdata' / app))})
        if check_http:
            results.append({'check': f'http:{app}', 'status': http_status(app)})
    for cat in ('movies', 'tv', 'music', 'downloads'):
        # The music library is where setup put it: on the SSD or on the media drive.
        p = (
            safe_path(music or root / LOCATIONS['music'][1][0])
            if cat == 'music'
            else safe_path(media / 'library' / cat)
        )
        results.append({'check': f'library:{cat}', 'status': folder_status(p)})
    return results


def folder_status(path):
    return 'pass' if path.is_dir() and not path.is_symlink() else 'needs_setup'


def http_status(app):
    """Whether the app answers on its own port: 'pass', 'fail' (it answers with an error)
    or 'needs_setup' (it does not answer)."""
    try:
        with OPENER.open(f'http://127.0.0.1:{PORTS[app]}/', timeout=3) as res:
            return 'pass' if res.status < 500 else 'fail'
    except urllib.error.HTTPError as exc:
        # The opener follows no redirects: an app that sends its front page to its
        # sign-in page (302), or asks for a login (401), is up.
        exc.close()
        return 'pass' if exc.code < 500 else 'fail'
    except Exception:
        return 'needs_setup'


def safe_report(output, results):
    payload = {
        'generated_utc': datetime.now(timezone.utc).isoformat(),
        'checks': results,
        'note': 'HTTP reachability does not verify API authentication, content acquisition, imports, or playback.',
    }
    atomic_json(output, payload)


def readiness_exit(findings):
    """2: a check failed; 1: an automatic check still needs setup; 0: every automatic
    check passed. Witnessed tests (a real playback) and extras are reported but never
    counted (media_readiness.REPORTED_ONLY)."""
    automatic = [x for x in findings if x.get('check') not in media_readiness.REPORTED_ONLY]
    if any(x['status'] == 'fail' for x in automatic):
        return 2
    if any(x['status'] != 'pass' for x in automatic):
        return 1
    return 0


def wait_ready(apps, seconds, probe=None, clock=time.monotonic, sleep=time.sleep):
    def default_probe(app):
        try:
            with OPENER.open(f'http://127.0.0.1:{PORTS[app]}/', timeout=1) as response:
                return response.status < 500
        except urllib.error.HTTPError as exc:
            # No redirects are followed: a sign-in redirect (302) or a login request
            # (401, 403) is an app that answers.
            code = exc.code
            exc.close()
            return code < 500
        except (OSError, ValueError):
            return False

    probe = probe or default_probe
    deadline = clock() + seconds
    pending = set(apps)
    while pending:
        pending = {app for app in pending if not probe(app)}
        if not pending or clock() >= deadline:
            break
        sleep(min(1, max(0, deadline - clock())))
    return sorted(pending)


def arguments():
    p = argparse.ArgumentParser(description='NekoServer interactive media onboarding and status')
    p.add_argument('--config', type=checked_settings, default=default_settings(Path(__file__).parent))
    p.add_argument('--data-root')
    p.add_argument('--media-root')
    p.add_argument('--apply', action='store_true', help='Allow the selected setup/import steps to save changes')
    p.add_argument('--configure', action='store_true', help='Run Prowlarr catalog, app and download-client connector')
    p.add_argument(
        '--libraries',
        action='store_true',
        help='Authenticate existing Jellyfin admin, create missing libraries, check Seerr link and sync libraries',
    )
    p.add_argument(
        '--request-providers',
        action='store_true',
        help='Test and provision absent Seerr Sonarr/Radarr request providers after Arr setup',
    )
    p.add_argument('--indexers', action='store_true', help='Also offer indexer selection')
    p.add_argument(
        '--no-picker',
        action='store_true',
        help='With --indexers: the download sources kept as they are, only the recommended ones offered',
    )
    p.add_argument(
        '--leave-out', action='append', default=[], choices=APPS, help='An app not connected (its login is not checked)'
    )
    p.add_argument('--report-only', action='store_true')
    p.add_argument('--skip-http', action='store_true')
    p.add_argument('--wait', type=int, default=0)
    p.add_argument(
        '--sources', action='store_true', help='List the files of the source folders, saved on the apps drive'
    )
    p.add_argument(
        '--import-sources',
        action='store_true',
        help='Copy the source folders into the libraries; --apply does it',
    )
    return p


def refuse_option_mixes(p, a):
    """The options that do not go together, refused before anything is read."""
    if a.apply and (not (a.configure or a.import_sources or a.libraries or a.request_providers) or a.report_only):
        p.error('--apply requires a setup/import action, without --report-only')
    if a.report_only and (a.libraries or a.request_providers):
        p.error('--report-only cannot configure libraries or request providers')
    if a.indexers and not a.configure:
        p.error('--indexers requires --configure')
    if a.no_picker and not a.indexers:
        p.error('--no-picker requires --indexers')


def apps_set_up(p, config):
    """The media apps set up: one whose group is switched off (Movies and shows on a
    music-only server, say) is stopped by the media step, so it is never checked or
    connected here."""
    listed = tuple(config.get('media', {}).get('services', APPS))
    if not set(listed) <= set(APPS):
        p.error('Unknown media service in config')
    return tuple(listed_media_apps(config, [app for app in listed if app_wanted(config, app)]))


NOT_TWO_DRIVES = 'Expected two distinct mounted data/media filesystems; refusing to proceed'


def the_two_drives(p, a, config):
    """The app SSD's and the media drive's folders: each a mounted drive of its own."""
    root = safe_path(a.data_root or config['data_mount'])
    media = safe_path(a.media_root or config['media_mount'])
    # Compared by their real paths (the settings name both): two folders of one drive are
    # refused. A NUL byte names no folder (realpath would raise on it).
    if '\x00' in str(root) or '\x00' in str(media):
        p.error(NOT_TWO_DRIVES)
    real_root, real_media = os.path.realpath(root), os.path.realpath(media)
    if not (real_root.startswith(os.sep) and real_media.startswith(os.sep)):
        p.error(NOT_TWO_DRIVES)
    if not mount_ok(root) or not mount_ok(media) or real_root == real_media:
        p.error(NOT_TWO_DRIVES)
    return root, media


def printed(results):
    """Each result on a line of its own, with its reason when it has one."""
    for r in results:
        print(f"{r['status']:>11}  {r['check']}" + (': ' + r['reason'] if r.get('reason') else ''))


def source_steps(a, root, media):
    """The source inventory (--sources) and the import (--import-sources), as results."""
    results = []
    if a.sources:
        wizard = Path(__file__).with_name('source-wizard.py')
        # Each program below runs inside this process (run_program), so what it asks is
        # asked in the setup window too when setup started this one.
        result = run_program(
            wizard,
            ['--config', Path(a.config).resolve(), '--output', root / 'config' / 'media-sources.json'],
        )
        results.append({'check': 'source_inventory', 'status': 'pass' if result == 0 else 'fail'})
    if a.import_sources or a.sources:
        script = Path(__file__).with_name('source_import.py')
        cmd = [
            '--config',
            str(Path(a.config).resolve()),
            '--sources',
            str(root / 'config' / 'media-sources.json'),
            '--data-root',
            str(root),
            '--media-root',
            str(media),
        ]
        if a.sources and not a.import_sources:
            cmd.append('--selected-only')
        if a.apply:
            cmd.append('--apply')
        result = run_program(script, cmd)
        results.append({'check': 'source_import', 'status': {0: 'pass', 1: 'needs_setup'}.get(result, 'fail')})
    return results


def library_step(a, config, root, films, apps):
    """Jellyfin's and Seerr's libraries (--libraries), as results, printed."""
    import existing_page

    results = media_libraries.configure(
        root,
        films,
        a.apply,
        apps,
        more=existing_page.libraries(config, a.apply),
        search_and_request=config.get('onboarding', {}).get('search_and_request_in_jellyfin', True),
        streamyfin=config.get('onboarding', {}).get('streamyfin', True),
        streaming=config.get('onboarding', {}).get('streaming', True),
    )
    # Navidrome's library for the person's own music folder is the Music step's
    # (modules/music.py): it must not wait for Jellyfin's libraries.
    if a.request_providers:
        results = [r for r in results if r['check'] != 'seerr:request_providers']
    printed(results)
    return results


def provider_step(a, config, root, apps):
    """Seerr's request providers (--request-providers), as results, printed."""
    results = seerr_providers.configure(root, a.apply, apps, folders=seerr_providers.request_folders(config))
    printed(results)
    return results


def subtitle_step(a, config, root, apps):
    """Bazarr linked to Sonarr and Radarr, with its languages (bazarr_setup.py), as
    results, printed. Without a terminal too: an upgrade links a Bazarr it has just added."""
    results = bazarr_setup.configure(root, a.apply, apps, config)
    printed(results)
    return results


def readiness(a, config, root, media):
    """The apps' own readiness checks, on the drives found here, without the apps left out
    (a Seerr whose login is not verified yet is not set up yet either)."""
    services = [app for app in config.get('media', {}).get('services', []) if app not in a.leave_out]
    media_settings = {**config.get('media', {}), 'services': services}
    return media_readiness.check(
        {**config, 'data_mount': str(root), 'media_mount': str(media), 'media': media_settings}
    )


def finish_without_connector(a, config, apps, root, media, output, findings):
    """--report-only, or no --configure: the report, without the app connections."""
    if a.request_providers:
        findings += provider_step(a, config, root, apps)
    print(
        'Library/source steps complete. Use --configure for Arr/download-client setup.'
        if a.libraries or a.import_sources or a.sources
        else 'No API configuration changed. Use --configure or --libraries for interactive setup.'
    )
    if a.skip_http and set(apps) & {'jellyfin', 'navidrome', 'seerr'}:
        findings.append(
            {
                'check': 'accounts_libraries_playback',
                'status': 'needs_setup',
                'reason': 'Authenticated accounts, libraries and playback still require server validation',
            }
        )
    if not a.skip_http:
        findings += readiness(a, config, root, media)
    safe_report(output, findings)
    return readiness_exit(findings)


def connector_command(a, apps, root, media):
    """media-connect.py's arguments for the apps set up, and whether it has anything to
    connect."""
    cmd = ['--config', str(Path(a.config).resolve()), '--data-root', str(root)]
    managers = {'sonarr', 'radarr', 'lidarr'} & set(apps)
    if managers:
        cmd.append('--root-folders')
        if a.media_root:
            # Otherwise the connector finds each library on the drive it is placed on.
            cmd += ['--media-root', str(media)]
    if managers and 'prowlarr' in apps:
        cmd.append('--applications')
    if managers and 'qbittorrent' in apps:
        cmd.append('--download-clients')
    has_connector = any(x in cmd for x in ('--applications', '--download-clients', '--root-folders')) or a.indexers
    if a.indexers:
        cmd.append('--indexers')
    if a.no_picker:
        cmd.append('--no-picker')
    if a.apply:
        cmd.append('--apply')
    return cmd, has_connector


def wait_for_apps(a, apps):
    """--wait: up to that many seconds for the apps to answer, saying which still do not."""
    if not a.skip_http and a.wait:
        pending = wait_ready(apps, a.wait)
        if pending:
            print(filled('Stopped waiting for the apps to start. Still not answering: {apps}.', apps=listed(pending)))


def first_report(a, config, root, media, apps):
    """The report before any step: written, printed, and returned with what it was made
    from (the music library, the films' folder) and where it is written."""
    music = music_library({**config, 'data_mount': str(root), 'media_mount': str(media)})
    # The films and shows are looked for on the drive they are placed on (the media drive
    # unless placed elsewhere, or the folder given by hand).
    films = media if a.media_root else files_root({**config, 'data_mount': str(root)}, 'movies')
    findings = report(root, films, not a.skip_http, apps, music)
    output = root / 'reports' / 'onboarding.json'
    safe_report(output, findings)
    for r in findings:
        print(f"{r['status']:>11}  {r['check']}")
    print('Report:', output)
    return music, films, findings, output


def run_connector(p, a, apps, root, media):
    """media-connect.py for the apps set up, when it has anything to connect: its exit
    code (0 when it did not run) and whether it ran."""
    script = Path(__file__).with_name('media-connect.py')
    if not script.is_file():
        p.error('media-connect.py is missing')
    cmd, has_connector = connector_command(a, apps, root, media)
    if not has_connector and not (a.libraries or a.request_providers):
        # Only apps with nothing to connect (Navidrome, or qBittorrent on its own): their
        # account and readiness checks below are all there is to do.
        print('No app connections apply to the selected apps; checking their accounts and readiness.')
    result = 0
    if has_connector:
        print('Configuring selected Arr root folders, Prowlarr and download-client connections.')
        print('Indexer selection is optional; existing sources will be preserved.')
        result = run_program(script, cmd)
    return result, has_connector


def final_findings(a, findings, has_connector, result):
    """The connector's own row and, without HTTP checks, the end-to-end reminder."""
    if has_connector:
        findings.append({'check': 'connector', 'status': 'pass' if result == 0 else 'fail'})
    if a.skip_http:
        findings.append(
            {
                'check': 'end_to_end_media',
                'status': 'needs_setup',
                'reason': 'Complete remaining accounts/request providers and verify imports/playback on the server',
            }
        )
    return findings


def main(argv=None):
    p = arguments()
    a = p.parse_args(argv)
    refuse_option_mixes(p, a)
    config = read_settings(a.config)
    apps = tuple(app for app in apps_set_up(p, config) if app not in a.leave_out)
    a.request_providers = a.request_providers and 'seerr' not in a.leave_out
    if not 0 <= a.wait <= 600:
        p.error('--wait must be 0..600')
    root, media = the_two_drives(p, a, config)
    wait_for_apps(a, apps)
    music, films, findings, output = first_report(a, config, root, media, apps)
    if a.report_only and (a.sources or a.import_sources):
        p.error('--report-only cannot configure or import sources')
    source_results = source_steps(a, root, media)
    findings += source_results
    library_results = library_step(a, config, root, films, apps) if a.libraries else []
    findings += library_results
    if a.report_only or not a.configure:
        return finish_without_connector(a, config, apps, root, media, output, findings)
    result, has_connector = run_connector(p, a, apps, root, media)
    provider_results = provider_step(a, config, root, apps) if a.request_providers else []
    subtitle_results = subtitle_step(a, config, root, apps)
    findings = report(root, films, not a.skip_http, apps, music)
    findings += source_results
    findings += library_results
    findings += provider_results
    findings += subtitle_results
    final_findings(a, findings, has_connector, result)
    if not a.skip_http:
        findings += readiness(a, config, root, media)
    safe_report(output, findings)
    return max(readiness_exit(findings), 2 if result else 0)


def failure(exc):
    """What stopped onboarding, in words: the reason its own checks give (written to
    name no secret), or what the system said for a file it could not use."""
    if isinstance(exc, OSError):
        return (exc.strerror or type(exc).__name__) + (': ' + str(exc.filename) if exc.filename else '')
    if isinstance(exc, KeyError):
        return 'a setting is missing from the settings file: ' + str(exc)
    return str(exc) or type(exc).__name__


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print('Onboarding failed:', failure(exc), file=sys.stderr)
        sys.exit(2)
