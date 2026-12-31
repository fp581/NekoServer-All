#!/usr/bin/env python3
"""Export only the LAN public root certificate without overwriting a destination."""

import argparse, hashlib, json, os, re, ssl
from pathlib import Path
import recovery_tools
from neko_common import SETTINGS_HELP, safe_path, checked_settings, default_settings, mount_path, without_stop

# The system's own folders: never a place for the exported copy.
SYSTEM_FOLDERS = ('/boot', '/dev', '/etc', '/proc', '/run', '/sys', '/usr', '/var')


def export_target(destination):
    """The destination as a checked path: a new .crt, .pem or .cer file (no parent steps,
    no symlinks on the way) in an existing folder that is not one of the system's."""
    target = safe_path(Path(destination).absolute())
    if not re.fullmatch(r'[A-Za-z0-9_.-]+\.(crt|pem|cer)', target.name) or any(
        top == target or top in target.parents for top in map(Path, SYSTEM_FOLDERS)
    ):
        raise RuntimeError(
            f'The certificate cannot be saved as {target}. Name a new file that ends in .crt, .pem or .cer, in a folder of your own.'
        )
    if not target.parent.is_dir():
        raise RuntimeError(f'The folder {target.parent} is not there. Name a folder that is.')
    return target


def export(config, destination):
    recovery_tools.mounts(config)
    source = safe_path(mount_path(config['data_mount']) / 'gateway/caddy-state/caddy/pki/authorities/local/root.crt')
    payload = source.read_bytes()
    if b'PRIVATE KEY' in payload or len(payload) > 32000:
        raise RuntimeError(
            'The certificate of the home addresses is damaged or is not the public one, so it was not saved. Run setup again.'
        )
    der = ssl.PEM_cert_to_DER_cert(payload.decode())
    target = export_target(destination)
    # A public certificate: the folder's default mode (usually readable by all) is right.
    with target.open('xb') as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    return hashlib.sha256(der).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        '--config',
        type=lambda v: Path(checked_settings(v)),
        default=default_settings(Path(__file__).parent),
        help=SETTINGS_HELP,
    )
    p.add_argument(
        '--export',
        required=True,
        type=Path,
        help='A new file to write the certificate to, such as nekoserver-root.crt (an existing file is never replaced)',
    )
    a = p.parse_args()
    settings = safe_path(Path(a.config).absolute())
    if settings.suffix != '.json' or not settings.is_file():
        raise RuntimeError(f'{settings} is not a settings file. Name your my-config.json with --config.')
    digest = export(json.loads(settings.read_text()), a.export)
    print(f'The certificate of the home addresses is saved as {a.export}. Its SHA-256 fingerprint: {digest}')


def reason(exc):
    """Why the export failed, in words: NekoServer's own messages as they are, a file
    error as what and where ("File exists: /home/me/root.crt"). No traceback."""
    if isinstance(exc, OSError) and exc.strerror:
        return f'{exc.strerror}: {exc.filename}' if exc.filename else exc.strerror
    if isinstance(exc, KeyError):
        return f'The settings have no {exc}'
    return str(exc) or type(exc).__name__


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Say the real reason, not one sentence for every failure: a generic message would
        # hide "the destination must be a new .crt file" or a settings file missing a line.
        raise SystemExit(f'The certificate was not saved. {without_stop(reason(exc))}.') from None
