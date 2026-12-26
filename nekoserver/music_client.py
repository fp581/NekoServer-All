"""Ad hoc authenticated Navidrome setup; periodic monitoring is native Rust."""

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import urllib.parse
import urllib.request

from neko_common import app_port, safe_path, atomic_json, local_opener

FORMAT = 'neko-music-client-v1'


def credential_path(config):
    return safe_path(Path(config['data_mount']) / 'appdata/navidrome/nekoserver-client.json')


DAMAGED = 'The saved login of the music account is damaged or cannot be read. Run setup again.'
ODD_ANSWER = 'Navidrome gave an answer NekoServer cannot read. Check that Navidrome is up to date.'


def credential(user, password):
    if not isinstance(user, str) or not user.strip() or len(user) > 128 or any(ord(c) < 32 for c in user):
        raise RuntimeError(
            'That username cannot be used: it is empty, longer than 128 characters or has a character that cannot be typed.'
        )
    if not password:
        raise RuntimeError('Type the password of the music account too.')
    salt = secrets.token_hex(16)
    # Token+salt MD5 is required by the Subsonic protocol, not a password-storage scheme.
    # nosemgrep: python.lang.security.audit.md5-used-as-password.md5-used-as-password - the Subsonic protocol requires this token; it is not password storage
    token = hashlib.md5((password + salt).encode(), usedforsecurity=False).hexdigest()
    return {'format': FORMAT, 'user': user, 'salt': salt, 'token': token}


def validate(value):
    if not isinstance(value, dict) or value.get('format') != FORMAT:
        raise RuntimeError(DAMAGED)
    user = value.get('user')
    if not isinstance(user, str) or not user.strip() or len(user) > 128 or any(ord(c) < 32 for c in user):
        raise RuntimeError(DAMAGED)
    if any(not isinstance(value.get(k), str) or not re.fullmatch(r'[a-f0-9]{32}', value[k]) for k in ('salt', 'token')):
        raise RuntimeError(DAMAGED)


# Navidrome on this server, and nowhere else: plain http on the server's own address.
LOCAL = 'http://127.0.0.1:'
NAVIDROME = f"{LOCAL}{app_port('navidrome')}"


def inspect(value, base=NAVIDROME):
    validate(value)
    if not base.startswith(LOCAL) or not re.fullmatch(r'\d{1,5}', base[len(LOCAL) :], re.ASCII):
        raise RuntimeError('Music setup only contacts the local server')
    opener = local_opener()

    def call(endpoint, **extras):
        params = {
            'u': value['user'],
            't': value['token'],
            's': value['salt'],
            'v': '1.16.1',
            'c': 'NekoServer',
            'f': 'json',
            **extras,
        }
        url = base + '/rest/' + endpoint + '.view?' + urllib.parse.urlencode(params)
        try:
            with opener.open(url, timeout=8) as response:
                data = response.read(64001)
            if len(data) > 64000:
                raise RuntimeError(ODD_ANSWER)
            result = json.loads(data).get('subsonic-response', {})
            if result.get('status') != 'ok':
                raise RuntimeError(
                    'Navidrome did not accept the saved login of the music account. Check its password in Navidrome.'
                )
            return result
        except (OSError, ValueError, AttributeError):
            raise RuntimeError('Navidrome does not answer. Check that it runs.') from None

    call('ping')

    def mapping(value):
        if not isinstance(value, dict):
            raise RuntimeError(ODD_ANSWER)
        return value

    user = mapping(call('getUser', username=value['user']).get('user', {}))
    if user.get('username') != value['user'] or user.get('adminRole') is not False:
        raise RuntimeError(
            'The saved music account is an administrator in Navidrome. Music apps and checks need an ordinary account.'
        )
    folders = mapping(call('getMusicFolders').get('musicFolders', {})).get('musicFolder', [])
    if not isinstance(folders, list) or not folders:
        raise RuntimeError('Navidrome has no music library this account may play.')
    albums = mapping(call('getAlbumList2', type='newest', size=1).get('albumList2', {})).get('album', [])
    if not isinstance(albums, list):
        raise RuntimeError(ODD_ANSWER)
    return {
        'status': 'pass',
        'authenticated': True,
        'non_admin_listener': True,
        'library_configured': True,
        'library_empty': not albums,
        'playback_verified': False,
    }


def check(config):
    data = os.path.realpath(config['data_mount'])
    path = os.path.realpath(credential_path(config))
    # The SSD's path comes from the settings file: the file is looked at only once it is
    # proved to lie on the SSD with every link followed.
    if not path.startswith(data + os.sep):
        raise RuntimeError('Refusing a music monitor credential outside the SSD')
    if not os.path.exists(path):
        return {
            'status': 'needs_setup',
            'reason': 'No music account for phones and checks is saved yet. Run setup again: its accounts step makes one.',
        }
    try:
        info = os.stat(path)
        if info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > 64000:
            raise RuntimeError('The file with the login of the music account can be read by other accounts.')
        with open(path) as stream:
            result = inspect(json.loads(stream.read()))
    except RuntimeError as exc:
        # inspect's own words (an administrator used, no music library, a wrong password,
        # Navidrome not answering) say what to change; they hold no secret.
        return {'status': 'fail', 'reason': f'The music check did not work. {exc}'}
    except (OSError, ValueError):
        return {
            'status': 'fail',
            'reason': f'The music check did not work. {DAMAGED}',
        }
    return result


def save(config, value):
    result = inspect(value)
    atomic_json(credential_path(config), value)
    return result
