"""Radarr, Sonarr and Lidarr told not to look for files a delete takes away, and to look again.

What they look for is what they have ticked as "monitored". A film whose file is gone and that
is still monitored is downloaded again, so a delete unticks what is in its folders first
(part_jobs.py), notes exactly which it unticked, and "Bring them back" ticks those again and
nothing else. qBittorrent is told to forget the downloads whose files went with them.

The apps are asked through the clients setup itself uses (media-connect.py, qbit_setup.py),
with the keys and the login they have already."""

import functools
import importlib.util
from pathlib import Path

import existing_media
import qbit_setup
from neko_common import app_named, media_services
from translatable import filled

# Each app that finds new files: the media it holds, its list of them, and where many are
# changed at once (its own API), with the name that call gives their numbers.
FINDERS = {
    'movies': ('radarr', '/movie', '/movie/editor', 'movieIds'),
    'tv': ('sonarr', '/series', '/series/editor', 'seriesIds'),
    'music': ('lidarr', '/artist', '/artist/editor', 'artistIds'),
}
MEDIA_OF = {app: holds for holds, (app, *_) in FINDERS.items()}
# The library as every app sees it (compose files): <drive>/library is /data.
LIBRARY, DATA = 'library/', '/data/'
# One request may hold this many: a big library in one call would take the app too long.
AT_ONCE = 200
REQUEST_SECONDS = 60
# How long an app that was just started is waited for before it is told something.
ANSWER_WAIT = 180


class NotAnswering(RuntimeError):
    """An app did not answer, or refused what it was asked: its name, and why."""

    def __init__(self, app, why):
        super().__init__(filled('{app} did not answer.', app=app_named(app)))
        self.app, self.why = app, str(why)


@functools.cache
def connector():
    """media-connect.py, whose name no import statement can hold."""
    spec = importlib.util.spec_from_file_location('media_connect', Path(__file__).with_name('media-connect.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def asked(config, app, endpoint, method='GET', payload=None):
    try:
        tool = connector()
        key = tool.app_key(app, config['data_mount'])
        return tool.request(app, key, endpoint, method, payload, timeout=REQUEST_SECONDS)
    except (RuntimeError, OSError, ValueError) as error:
        raise NotAnswering(app, error) from error


def seen_as(rel):
    """A folder of a drive ("library/movies") as the apps see it ("/data/movies")."""
    return DATA + rel.removeprefix(LIBRARY)


def folders_seen(part, kind_folders):
    """The folders of a part (drive_parts.py) as the apps see them. `kind_folders`: the kind's own
    (storage_jobs.kind_folders)."""
    if part['type'] == 'library':
        return [seen_as(rel) for rel in kind_folders]
    return [existing_media.container_path(Path(part['folders'][0]['path']).name, part['id'])]


def inside(path, folders):
    """Whether `path`, as an app says it, is one of `folders` or in one."""
    path = str(path or '').rstrip('/')
    return any(path == folder or path.startswith(folder + '/') for folder in folders)


def looked_for(config, folders):
    """{app: [ids]} of what each app is looking for now in `folders`. NotAnswering when an app of
    this server does not say: then nobody knows, and nothing may be deleted."""
    found = {}
    for app, endpoint, _editor, _ids in FINDERS.values():
        if app not in media_services(config):
            continue
        rows = asked(config, app, endpoint)
        if not isinstance(rows, list):
            raise NotAnswering(app, 'its list is not a list')
        ids = [r['id'] for r in rows if r.get('monitored') is True and inside(r.get('path'), folders)]
        if ids:
            found[app] = sorted(ids)
    return found


def set_looking(config, searches, wanted):
    """What `searches` ({app: [ids]}) names ticked as looked for (`wanted`), or not. What the person
    took out of the app since is left out: the app refuses a call that names one it does not have."""
    for app, ids in searches.items():
        if app not in media_services(config):
            continue  # removed since: nothing looks for these files any more
        _app, endpoint, editor, name = FINDERS[MEDIA_OF[app]]
        there = {row.get('id') for row in asked(config, app, endpoint) if isinstance(row, dict)}
        known = [i for i in ids if i in there]
        for start in range(0, len(known), AT_ONCE):
            asked(config, app, editor, 'PUT', {name: known[start : start + AT_ONCE], 'monitored': wanted})


def wait_for(apps, seconds=ANSWER_WAIT):
    """The apps of `apps`, just started, waited for until they answer."""
    import onboard
    from media_locations import really_answers

    known = [app for app in apps if app in onboard.PORTS]
    if known:
        onboard.wait_ready(known, seconds, probe=really_answers)


def forget_downloads(config, folders, skip=()):
    """qBittorrent's downloads whose files are in `folders` (as the apps see them; never one in
    `skip`) taken off its list. Their files were set aside already, so none is deleted by it.
    Returns how many. NotAnswering when it can not be told."""
    if 'qbittorrent' not in media_services(config):
        return 0
    import account_store

    login = account_store.get(config, 'qbittorrent', verified=True)
    if not login:
        raise NotAnswering('qbittorrent', 'its login is not saved')
    client = qbit_setup.Client()
    try:
        client.login(login['username'], login['password'])
        rows = client.call('/torrents/info', json_result=True)
        gone = [
            row['hash']
            for row in (rows if isinstance(rows, list) else [])
            if inside(row.get('content_path') or row.get('save_path'), folders)
            and not inside(row.get('content_path') or row.get('save_path'), skip)
        ]
        if gone:
            client.call('/torrents/delete', {'hashes': '|'.join(gone), 'deleteFiles': 'false'})
        return len(gone)
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        raise NotAnswering('qbittorrent', error) from error
    finally:
        client.close()
