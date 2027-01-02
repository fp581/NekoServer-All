"""A server built again on a new apps drive, for the tests of bring_back.py: its drives are
folders of a temporary folder, with the backups of the server before it, made in the formats
the background program writes (app_snapshot.rs, backup.rs, usb_app_settings.rs)."""

import contextlib
import errno
import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backup_secrets
import files_restore
import immich_copies
import questions
import saved_files
import snapshot_restore
from fake_postgres import PowerCut

OLD, NEW = 'a' * 32, 'b' * 32  # the ids of the apps drive that is gone, and of this one
LAST_NIGHT = 1_798_000_000  # when the old server made its newest backup
DAY = 86400
PASSWORD = 'the old backup password'


def digest(body):
    return hashlib.sha256(body).hexdigest()


def stand_in_for(test, *rows):
    """(where, name, stand-in) rows patched for the whole of `test`."""
    for target, name, stand_in in rows:
        patch = mock.patch.object(target, name, stand_in)
        patch.start()
        test.addCleanup(patch.stop)


def cut_off_after(target, name, count, work):
    """Whether `work()` was cut off by a power cut right after the `count`th call of `target`.`name`."""
    real, left = getattr(target, name), [count]

    def counted(*args, **kwargs):
        done = real(*args, **kwargs)
        left[0] -= 1
        if left[0] == 0:
            raise PowerCut
        return done

    with mock.patch.object(target, name, counted):
        try:
            work()
        except PowerCut:
            return True
    return False


@contextlib.contextmanager
def failing_drive(names, answers):
    """The backup's drive can't read the files `names`, which are too many, and the person gives
    `answers` to what setup asks then. Yields the questions asked."""
    real, left, asked = files_restore.put, list(answers), []

    def put(copy, *rest):
        if copy.name in names:
            raise files_restore.Unreadable
        return real(copy, *rest)

    def ask(key, **values):
        asked.append(questions.window(key, **values))
        return left.pop(0)

    with (
        mock.patch.object(files_restore, 'put', put),
        mock.patch.object(files_restore, 'MOST_UNREADABLE', len(names) - 1),
        mock.patch.object(questions, 'ask', ask),
    ):
        yield asked


class StoppingDrive:
    """A drive, mounted at `root`, that stops when one of the files `bad` is read: from then on it gives
    nothing, while what Linux kept of it in memory still tells which files there are. `late`: how
    many more files it gives meanwhile."""

    def __init__(self, root, *bad, late=0):
        self.root, self.bad, self.late = Path(root), bad, late
        self.stopped = False

    def read(self, path):
        path = Path(path)
        if self.root not in path.parents:
            return
        if path.name in self.bad:
            self.stopped = True
        elif self.stopped and self.late:
            self.late -= 1
            return
        if self.stopped:
            raise OSError(errno.EIO, os.strerror(errno.EIO), str(path))

    @contextlib.contextmanager
    def connected(self):
        real_open, real_sum = Path.open, saved_files.sha256_file
        real_header = saved_files.encryption_header

        def opened(path, *args, **kwargs):
            self.read(path)
            return real_open(path, *args, **kwargs)

        def summed(path):
            self.read(path)
            return real_sum(path)

        def header(name, folder):
            self.read(Path(os.readlink(f'/proc/self/fd/{folder}')) / name)
            return real_header(name, folder)

        with (
            mock.patch.object(Path, 'open', opened),
            mock.patch.object(saved_files, 'sha256_file', summed),
            mock.patch.object(saved_files, 'encryption_header', header),
        ):
            yield self


@contextlib.contextmanager
def unreadable(*places):
    """Nothing at or under these paths can be looked at or read, as on a drive with bad spots."""

    def refusing(real):
        def call(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)):
                if any(Path(path) == place or place in Path(path).parents for place in places):
                    raise OSError(errno.EIO, os.strerror(errno.EIO), str(path))
            return real(path, *args, **kwargs)

        return call

    with (
        mock.patch.object(os, 'lstat', refusing(os.lstat)),
        mock.patch.object(os, 'stat', refusing(os.stat)),
        mock.patch.object(os, 'scandir', refusing(os.scandir)),
        mock.patch.object(Path, 'open', refusing(Path.open)),
    ):
        yield


class RebuiltServer:
    """The drives, the settings, and what the old server left on its backup drive."""

    def __init__(self, root, services=('jellyfin', 'sonarr', 'radarr'), keys=None):
        self.root = Path(root)
        self.keys = keys or self.root / 'old-keys'  # the old server's; making them takes a second
        self.data, self.media, self.usb = self.root / 'ssd', self.root / 'hdd', self.root / 'usb'
        self.home = self.root / 'root'  # root's own folder, for the opened list of app passwords
        for folder in (self.data / 'installer', self.media / 'backups', self.usb, self.home):
            folder.mkdir(parents=True)
        self.plugged_in = False
        self.drive = 'SERIAL-1'  # of the drive with the backup
        self.said = []
        self.config = {
            'data_mount': str(self.data),
            'media_mount': str(self.media),
            'media': {'services': list(services), 'uid': os.getuid(), 'gid': os.getgid()},
            'media_apps': {'photos': False},
            'photos': {'deploy_immich': False, 'external_backup_uuid': 'usb-1234'},
            'nextcloud': {'enabled': False},
        }
        self.ctx = SimpleNamespace(config=self.config, log=self.said.append, apply=True, persist_config=lambda: None)

    def with_photos(self):
        self.config['media_apps']['photos'] = self.config['photos']['deploy_immich'] = True

    def look_on_usb(self, uuid, fstype, look):
        """modules/capacity.look_on_usb for this server's USB backup drive."""
        try:
            return look(self.usb) if self.plugged_in and uuid else None
        except OSError:
            return None

    @contextlib.contextmanager
    def in_place(self):
        """The USB backup drive and root's folder are this server's, never the computer's."""
        import account_store
        from modules import capacity

        with (
            mock.patch.object(capacity, 'look_on_usb', self.look_on_usb),
            mock.patch.object(files_restore, 'drive_of', lambda root: self.drive),
            mock.patch.object(files_restore, 'PROBE', 1),  # the files of a test are small
            mock.patch.object(account_store, 'RESTORED', self.home),
            mock.patch.object(account_store.restored_login, '__defaults__', (self.home,)),
            # This server's own backup key: none yet.
            mock.patch.object(backup_secrets.restore, '__defaults__', (self.root / 'new-keys', print)),
            mock.patch.object(backup_secrets.open_app_settings, '__defaults__', (self.root / 'new-keys', print)),
        ):
            yield self

    def drive_id(self, origin=NEW, since=float(LAST_NIGHT + DAY)):
        """A backup job has written this apps drive's id on it."""
        record = {'format': 'neko-origin-v1', 'id': origin, 'since': since}
        (self.data / 'installer/origin.json').write_text(json.dumps(record))

    def night(self, files, made=LAST_NIGHT, origin=OLD, folder=None, owner=None):
        """A nightly backup of the apps' settings holding `files` ({path under appdata: bytes})."""
        run = (folder or self.media / 'backups/media-applications') / f'snapshot-{made * 1_000_000}-7'
        uid, gid = owner or (os.getuid(), os.getgid())
        rows = []
        for rel, body in files.items():
            path = run / 'payload/appdata' / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            rows.append({'path': f'appdata/{rel}', 'kind': 'file', 'mode': 0o640, 'size': len(body)})
            rows[-1]['sha256'] = digest(body)
        payload = run / 'payload'
        for found in sorted((payload / 'appdata').rglob('*')):
            if found.is_dir():
                rel = str(found.relative_to(payload))
                rows.append({'path': rel, 'kind': 'directory', 'mode': 0o750, 'size': 0})
        rows = [{**row, 'uid': uid, 'gid': gid, 'mtime': made, 'mtime_nsec': 0} for row in rows]
        manifest = {'format': snapshot_restore.APPS.format, 'files': rows, 'origin': origin, 'created_at': made}
        (run / 'manifest.json').write_text(json.dumps(manifest))
        return run

    def old_key(self):
        if not self.keys.exists():
            backup_secrets.create_key(PASSWORD, self.keys)
        return self.keys

    def seal(self, folder, members, archive):
        """`members` (paths in `folder`) in the CMS envelope `archive`, with the old key beside it."""
        packed = self.root / 'packed.tar'
        subprocess.run(['tar', '--create', '--file', str(packed), '-C', str(folder), '--', *members], check=True)
        self.seal_file(packed, archive)

    def seal_file(self, plain, archive):
        """The file `plain` in the CMS envelope `archive`, with the old key beside it."""
        keys = self.old_key()
        seal = ['openssl', 'cms', '-encrypt', '-binary', '-aes256', '-outform', 'DER', '-out', str(archive)]
        subprocess.run([*seal, str(keys / backup_secrets.CERT_NAME)], input=plain.read_bytes(), check=True)
        for name in (backup_secrets.KEY_NAME, backup_secrets.CERT_NAME):
            (archive.parent / name).write_bytes((keys / name).read_bytes())

    def password_list(self, files, made=LAST_NIGHT, origin=OLD, folder=None):
        """An encrypted list of app passwords holding `files` ({path on the old apps drive: text})."""
        plain = self.root / 'old-ssd'
        for rel, text in files.items():
            path = plain / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        run = (folder or self.media / 'backups/password-lists') / f'{made * 1_000_000}-0'
        run.mkdir(parents=True)
        self.seal(plain, sorted(files), run / backup_secrets.ARCHIVE_NAME)
        sums = {
            key: digest((run / name).read_bytes())
            for key, name in (
                ('secrets', backup_secrets.ARCHIVE_NAME),
                ('secrets_key', backup_secrets.KEY_NAME),
                ('secrets_cert', backup_secrets.CERT_NAME),
            )
        }
        manifest = {'format': 'neko-maintenance-v1', 'kind': 'password-list', 'sha256': sums, 'origin': origin}
        (run / 'manifest.json').write_text(json.dumps({**manifest, 'created_at': made}))
        return run

    def immich_copy(self, sql=b'SELECT 1;\n', version='v3.4.3', stamp='20261220T020000Z', folder=None):
        """A copy of Immich's database, with its note."""
        folder = folder or self.media / 'backups' / immich_copies.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        copy = folder / f'immich-{stamp}.sql'
        copy.write_bytes(sql)
        note = {'format': immich_copies.NOTE_FORMAT, 'immich_version': version, 'sha256': digest(sql)}
        copy.with_name(copy.name + '.json').write_text(json.dumps(note))
        return copy

    def settings(self, app):
        """Every file of the app's settings on this apps drive: {path: bytes}."""
        folder = self.data / 'appdata' / app
        return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
