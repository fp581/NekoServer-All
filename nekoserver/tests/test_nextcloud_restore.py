"""Setup brings Nextcloud back: when only the SSD broke and was replaced, the HDD still
holds Nextcloud's files, so a plain first install refuses ("already holds files") and a
first-time user has no way on. Setup offers to bring this server's own Nextcloud back from
its backup on the HDD, and only that."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import nextcloud_restore  # noqa: E402
from modules import nextcloud  # noqa: E402

OWN = 'ocabc1234567'
OTHER = 'ocxyz7654321'
SNAPSHOT_AT = 1_790_000_000.0  # the monthly snapshot's time
DUMP_AT = SNAPSHOT_AT + 7 * 86400  # a week later: the weekly database copy
PINS = 'compose/nextcloud/maintenance-images.json'
PINNED = {'services': {s: {'image': 'sha256:' + c * 64} for s, c in (('nextcloud', 'a'), ('database', 'b'))}}


def config_php(instance):
    return (
        f"<?php\n$CONFIG = array (\n  'instanceid' => '{instance}',\n  'dbuser' => 'oc_admin',\n"
        "  'dbpassword' => 'secret',\n  'installed' => true,\n);\n"
    )


def tar_of(files, odd=()):
    """A tar of `files` (name: content), with their folders, and the `odd` members
    (TarInfo, no content: links, devices, names leading out) at the end."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w') as tar:
        folders = sorted({str(Path(*Path(n).parts[:i])) for n in files for i in range(1, len(Path(n).parts))})
        for folder in folders:
            info = tarfile.TarInfo(folder)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(info)
        for name, text in files.items():
            data = text.encode() if isinstance(text, str) else text
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for info in odd:
            tar.addfile(info, io.BytesIO(b'x' * info.size) if info.isfile() else None)
    return out.getvalue()


def odd_member(name, kind=tarfile.REGTYPE, link=''):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, link
    info.size = 1 if kind == tarfile.REGTYPE else 0
    return info


@contextlib.contextmanager
def python_without_the_filter():
    """Python 3.11.0 to 3.11.3 (Debian 12 has 3.11.2): no tarfile.data_filter, and
    extractall takes no filter keyword."""
    real = tarfile.TarFile.extractall

    def extractall(self, path='.', members=None, *, numeric_owner=False, **given):
        if given:
            raise TypeError(f'extractall() got an unexpected keyword argument {next(iter(given))!r}')
        return real(self, path, members, numeric_owner=numeric_owner, filter='fully_trusted')

    with mock.patch.dict(tarfile.__dict__), mock.patch.object(tarfile.TarFile, 'extractall', extractall):
        del tarfile.data_filter
        yield


class Server:
    """A server whose SSD was replaced: its HDD keeps the files folder and the backups."""

    def __init__(self, tmp, instance=OWN, sealed=False, dump=True, named=OWN, odd=(), pins=None):
        self.data, self.media = Path(tmp) / 'ssd', Path(tmp) / 'hdd'
        self.data.mkdir()
        self.config = {'data_mount': str(self.data), 'media_mount': str(self.media), 'nextcloud': {'enabled': True}}
        self.files = self.media / 'cloud/files'
        for path, text in (
            (f'appdata_{OWN}/preview/1.png', 'p'),
            ('alice/files/holiday.jpg', 'photo'),
            ('.ncdata', '# Nextcloud data directory\n'),
        ):
            (self.files / path).parent.mkdir(parents=True, exist_ok=True)
            (self.files / path).write_text(text)
        self.instance, self.sealed = instance, sealed
        managed = {
            'format': 'neko-nextcloud-v1',
            'image': 'nextcloud:32-apache',
            'model': {},
            'settings': nextcloud.settings(
                {**self.config, 'nextcloud': {'admin_user': 'alice'}}, 'nextcloud:32-apache'
            ),
        }
        members = {
            'appdata/nextcloud/html/index.php': '<?php\n',
            'appdata/nextcloud/html/version.php': "<?php\n$OC_VersionString = '32.0.3';\n",
            'appdata/nextcloud/postgres/PG_VERSION': '17\n',
            'appdata/nextcloud/postgres/base/16384/1259': b'\x00\x01path appdata_' + named.encode() + b'/preview\x00',
            'compose/nextcloud/compose.yaml': 'services: {}\n',
            'compose/nextcloud/managed.json': json.dumps(managed),
        }
        if not sealed:
            members['compose/nextcloud/.env'] = 'DB_PASSWORD=x\nADMIN_PASSWORD=y\n'
            members['appdata/nextcloud/html/config/config.php'] = config_php(instance)
        if pins:
            members[PINS] = json.dumps(pins)
        self.snapshot = self.media / f'backups/monthly/{int(SNAPSHOT_AT * 1e6)}-7'
        self.snapshot.mkdir(parents=True)
        data_tar = tar_of(members, odd)
        (self.snapshot / 'data.tar').write_bytes(data_tar)
        if sealed:
            (self.snapshot / 'secrets.tar.cms').write_bytes(b'sealed')
        (self.snapshot / 'manifest.json').write_text(
            json.dumps(
                {
                    'format': 'neko-maintenance-v1',
                    'kind': 'monthly',
                    'apps': ['nextcloud'],
                    'created_at': SNAPSHOT_AT,
                    'paths': {'data': ['appdata/nextcloud', 'compose/nextcloud'], 'media': []},
                    'sha256': {'data': hashlib.sha256(data_tar).hexdigest()},
                    'password_files': 'encrypted' if sealed else 'unencrypted_in_data_tar',
                }
            )
        )
        if dump:
            folder = self.media / 'backups/nextcloud-database'
            folder.mkdir(parents=True)
            self.dump = folder / 'nextcloud-20260901T030000Z.sql'
            self.dump.write_text(f"COPY public.oc_filecache FROM stdin;\n1\tappdata_{named}/preview\n\\.\n")
            (folder / f'{self.dump.name}.json').write_text(
                json.dumps(
                    {
                        'format': 'neko-nextcloud-dump-v1',
                        'nextcloud_version': '32.0.5',
                        'created_at': DUMP_AT,
                        'sha256': hashlib.sha256(self.dump.read_bytes()).hexdigest(),
                    }
                )
            )
        self.said, self.asked, self.calls, self.adopted = [], [], [], []
        self.ctx = SimpleNamespace(config=self.config, log=self.said.append, apply=True)

    def tree(self, root):
        return sorted(
            (str(p.relative_to(root)), p.read_bytes() if p.is_file() else None) for p in Path(root).rglob('*')
        )

    def app(self, status=None):
        return SimpleNamespace(
            # Like the real one: the pins file is added when it is there at the time of the call.
            compose_base=lambda manifest, env: (
                ['compose', str(manifest)]
                + (['-f', PINS] if (Path(manifest).parent / 'maintenance-images.json').exists() else [])
            ),
            status=status or (lambda base: {'installed': True, 'maintenance': False, 'needsDbUpgrade': False}),
            settings_problem=lambda owned: ('', owned['settings']['admin_user']),
            adopt=self.adopted.append,
        )

    def run(self, fail=None):
        def run(argv, **kw):
            stdin = kw.get('stdin')
            self.calls.append((argv, stdin.read() if stdin else b''))
            code = 1 if fail and fail in ' '.join(argv) else 0
            return subprocess.CompletedProcess(argv, code, b'' if 'stdin' in kw else '', b'ERROR: bad' if code else '')

        return run

    def offer(self, answer=True, interactive=True, fail=None, status=None, up=None):
        def ask(question):
            self.asked.append(question)
            return answer

        with (
            mock.patch.object(nextcloud_restore.os, 'chown') as self.chown,
            mock.patch.object(
                nextcloud_restore, 'checked_run', side_effect=lambda argv, *a: self.calls.append((argv, b''))
            ),
            mock.patch.object(
                nextcloud_restore,
                'compose_up',
                side_effect=up or (lambda base, *a: self.calls.append((base + ['up'], b''))),
            ),
            mock.patch.object(
                nextcloud_restore, 'downloaded', side_effect=lambda base, log: self.calls.append((base + ['pull'], b''))
            ),
            mock.patch.object(nextcloud_restore.time, 'sleep'),
            mock.patch('backup_secrets.asked_restore', side_effect=self.unseal),
        ):
            return nextcloud_restore.offered(self.ctx, self.app(status), ask, interactive, self.run(fail))

    def unseal(self, snapshot, into, out=print):
        """The sealed password files opened with the backup password (as the menu asks it)."""
        self.asked.append('backup password')
        for part, text in (
            ('compose/nextcloud/.env', 'DB_PASSWORD=x\nADMIN_PASSWORD=y\n'),
            ('appdata/nextcloud/html/config/config.php', config_php(self.instance)),
            ('secrets/accounts/APP-CREDENTIALS.txt', 'kept out'),
        ):
            (Path(into) / part).parent.mkdir(parents=True, exist_ok=True)
            (Path(into) / part).write_text(text)
        return into

    def commands(self):
        return [' '.join(argv) for argv, _ in self.calls]

    def add_nightly(self, at, named=OWN, sealed=False, sql_sum=None, version=True, instance=None, pins=None):
        """A nightly backup: the program folder and settings in
        data.tar (no database folder, no html/data), the database as nextcloud.sql."""
        run = self.media / f'backups/nextcloud-nightly/snapshot-{int(at * 1e6)}-4242'
        run.mkdir(parents=True)
        members = {
            'appdata/nextcloud/html/index.php': '<?php // nightly\n',
            'compose/nextcloud/compose.yaml': 'services: {}\n',
            'compose/nextcloud/managed.json': json.dumps(
                {
                    'format': 'neko-nextcloud-v1',
                    'image': 'nextcloud:32-apache',
                    'model': {},
                    'settings': nextcloud.settings(
                        {**self.config, 'nextcloud': {'admin_user': 'alice'}}, 'nextcloud:32-apache'
                    ),
                }
            ),
        }
        if version:
            members['appdata/nextcloud/html/version.php'] = "<?php\n$OC_VersionString = '32.0.6';\n"
        if not sealed:
            members['compose/nextcloud/.env'] = 'DB_PASSWORD=x\nADMIN_PASSWORD=y\n'
            members['appdata/nextcloud/html/config/config.php'] = config_php(instance or self.instance)
        if pins:
            members[PINS] = json.dumps(pins)
        data_tar = tar_of(members)
        (run / 'data.tar').write_bytes(data_tar)
        sql = f"COPY public.oc_filecache FROM stdin;\n1\tappdata_{named}/preview\n2\tnightly\n\\.\n".encode()
        (run / 'nextcloud.sql').write_bytes(sql)
        if sealed:
            (run / 'secrets.tar.cms').write_bytes(b'sealed')
        (run / 'manifest.json').write_text(
            json.dumps(
                {
                    'format': 'neko-maintenance-v1',
                    'kind': 'nextcloud-nightly',
                    'apps': ['nextcloud'],
                    'created_at': at,
                    'nextcloud_version': '32.0.6',
                    'paused_seconds': 12,
                    'paths': {'data': ['appdata/nextcloud/html', 'compose/nextcloud'], 'media': []},
                    'sha256': {
                        'data': hashlib.sha256(data_tar).hexdigest(),
                        'database': sql_sum or hashlib.sha256(sql).hexdigest(),
                    },
                    'password_files': 'encrypted' if sealed else 'unencrypted_in_data_tar',
                }
            )
        )
        self.nightly_sql = sql
        return run


class OfferedOnlyThenTests(unittest.TestCase):
    def test_the_offer_comes_only_when_the_ssd_is_new_and_the_files_and_this_servers_backup_are_on_the_hdd(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            restored, said = server.offer(answer=False)
            self.assertFalse(restored)
            self.assertEqual(len(server.asked), 1)
            self.assertIn('Bring Nextcloud back from the backup of', server.asked[0])
            told = '\n'.join(server.said)
            self.assertIn(f'{server.files} holds this server\'s Nextcloud files', told)
            self.assertIn('the newer copy of', told)  # the weekly database copy is newer than the snapshot
        cases = {
            'files folder empty (a new HDD: given back elsewhere)': lambda s: (
                shutil.rmtree(s.files),
                s.files.mkdir(),
            ),
            'no Nextcloud folder of its own in the files folder': lambda s: os.rename(
                s.files / f'appdata_{OWN}', s.files / 'old-stuff'
            ),
            'the SSD holds Nextcloud data already': lambda s: (
                (s.data / 'appdata/nextcloud/postgres').mkdir(parents=True),
                (s.data / 'appdata/nextcloud/postgres/PG_VERSION').write_text('17'),
            ),
        }
        for case, change in cases.items():
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)
                change(server)
                self.assertEqual(server.offer(), (False, None))
                self.assertEqual(server.asked, [])
                self.assertFalse((server.data / 'compose/nextcloud/compose.yaml').exists())


class YesRestoresTests(unittest.TestCase):
    def test_yes_brings_settings_program_and_the_newer_database_back_and_the_files_folder_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            files_before = server.tree(server.files)
            self.assertEqual(server.offer(), (True, None))
            data = server.data
            self.assertEqual((data / 'appdata/nextcloud/html/index.php').read_text(), '<?php\n')
            php = data / 'appdata/nextcloud/html/config/config.php'
            self.assertIn(OWN, php.read_text())
            # Nextcloud writes its own config.php: www-data's, not root's ("Cannot write into config directory").
            # Given to www-data while still staged, so it is never in place with the wrong owner.
            staged = data / nextcloud_restore.STAGING / 'appdata/nextcloud/html/config/config.php'
            self.assertIn(mock.call(staged, 33, 33, follow_symlinks=False), server.chown.call_args_list)
            self.assertEqual(php.stat().st_mode & 0o777, 0o640)
            self.assertEqual((data / 'compose/nextcloud/.env').stat().st_mode & 0o777, 0o600)
            self.assertTrue((data / 'compose/nextcloud/compose.yaml').is_file())
            said = server.commands()
            # The database first, the newer copy loaded as Nextcloud's own database user, then Nextcloud.
            database = next(i for i, c in enumerate(said) if c.endswith('up -d --wait database'))
            load = next(i for i, c in enumerate(said) if '-U oc_admin -d nextcloud_restoring' in c)
            up = said.index(next(c for c in said if c.endswith(' up')))
            scan = next(i for i, c in enumerate(said) if c.endswith('files:scan --all'))
            self.assertLess(database, load)
            self.assertLess(load, up)
            self.assertLess(up, scan)
            # Synced computers are told to keep their files after the older database is in and
            # before Nextcloud answers them, in a container that no computer reaches.
            told = [i for i, c in enumerate(said) if c.endswith(' occ maintenance:data-fingerprint')]
            self.assertEqual(len(told), 1)
            self.assertIn(' run --rm -T -u www-data --entrypoint php nextcloud occ ', said[told[0]])
            pulled = next(i for i, c in enumerate(said) if c.endswith(' pull'))
            self.assertTrue(load < pulled < told[0] < up)
            # And the copy is loaded only once the database answers over the network.
            answers = next(i for i, c in enumerate(said) if ' pg_isready ' in c)
            self.assertTrue(database < answers < load)
            self.assertEqual(server.calls[load][1], server.dump.read_bytes())
            self.assertTrue(any('RENAME TO nextcloud' in c for c in said))
            self.assertEqual(server.tree(server.files), files_before)
            self.assertFalse((data / nextcloud_restore.STAGING).exists())
            self.assertEqual(server.adopted, ['alice'])
            self.assertIn('Sign in with the Nextcloud login you had before', '\n'.join(server.said))

    def test_an_earlier_try_cut_off_is_cleared_only_when_it_holds_nothing_moved_aside(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            aside = server.data / nextcloud_restore.STAGING / 'before/appdata/nextcloud/kept.txt'
            aside.parent.mkdir(parents=True)
            aside.write_text('moved aside and never put back')
            restored, said = server.offer()
            self.assertFalse(restored)
            self.assertEqual(aside.read_text(), 'moved aside and never put back')
            self.assertIn(str(aside.parents[2]), said)
            # Only restored copies and empty folders: an earlier try's own, cleared.
            aside.unlink()
            (server.data / nextcloud_restore.STAGING / 'appdata/nextcloud/html').mkdir(parents=True)
            self.assertEqual(server.offer(), (True, None))

    def test_a_snapshot_with_a_backup_key_asks_the_backup_password_and_takes_only_nextclouds_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp, sealed=True, dump=False)
            self.assertEqual(server.offer(), (True, None))
            self.assertEqual(server.asked[1], 'backup password')
            self.assertIn('It asks for the backup password', '\n'.join(server.said))
            self.assertIn(OWN, (server.data / 'appdata/nextcloud/html/config/config.php').read_text())
            self.assertFalse((server.data / 'secrets').exists())  # the password list is not put on the SSD
            # No newer database copy: the snapshot's own database stays, nothing is loaded.
            self.assertFalse(any('nextcloud_restoring' in c for c in server.commands()))


class NoKeepsTheRefusalTests(unittest.TestCase):
    def test_no_changes_nothing_and_the_refusal_names_what_was_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            restored, said = server.offer(answer=False)
            self.assertFalse(restored)
            self.assertIn('You chose not to bring it back', said)
            self.assertEqual(list(server.data.iterdir()), [])
            with mock.patch.object(nextcloud, 'resolve_image', side_effect=AssertionError('not reached')):
                with self.assertRaises(RuntimeError) as refused:
                    nextcloud.first_install(
                        server.ctx,
                        {},
                        None,
                        'auto',
                        (server.data / 'compose/nextcloud', None, None, None),
                        said,
                    )
            self.assertIn(f'{server.files} already holds files', str(refused.exception))
            self.assertIn('You chose not to bring it back', str(refused.exception))
            # It never points to a section a first-time user cannot follow.
            self.assertNotIn('restore it from its backup (RECOVERY.md)', str(refused.exception))
            self.assertIn('The apps drive or the media drive broke', str(refused.exception))


class TryAgainFirstTests(unittest.TestCase):
    def test_after_a_failed_try_the_refusal_opens_with_trying_again_and_ends_with_an_empty_nextcloud(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            restored, said = server.offer(fail='nextcloud_restoring --single-transaction')
            self.assertFalse(restored)
            with (
                mock.patch.object(nextcloud, 'resolve_image', side_effect=AssertionError('not reached')),
                self.assertRaises(RuntimeError) as refused,
            ):
                nextcloud.first_install(
                    server.ctx, {}, None, 'auto', (server.data / 'compose/nextcloud', None, None, None), said
                )
            told = str(refused.exception)
            self.assertTrue(told.startswith('Setup could not bring Nextcloud back from the backup of '), told)
            self.assertLess(told.index('Try again first: choose "Retry this step"'), told.index('did not load'))
            self.assertLess(told.index('did not load'), told.index('start with a new, empty one'))
            self.assertIn(f'sudo mv {server.files} {server.files}.before', told)
            self.assertNotIn('Nextcloud is not set up yet', told)


class YoungServerTests(unittest.TestCase):
    # A server before its first night has no backup of Nextcloud at all: the refusal says
    # so, and never points to an offer that cannot come.
    def test_with_no_backup_of_its_settings_yet_the_refusal_says_so_and_what_to_do(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            shutil.rmtree(server.media / 'backups/monthly')  # only the weekly database copy is there
            restored, said = server.offer()
            self.assertFalse(restored)
            self.assertEqual(server.asked, [])
            self.assertEqual(list(server.data.iterdir()), [])
            with mock.patch.object(nextcloud, 'resolve_image', side_effect=AssertionError('not reached')):
                with self.assertRaises(RuntimeError) as refused:
                    nextcloud.first_install(
                        server.ctx, {}, None, 'auto', (server.data / 'compose/nextcloud', None, None, None), said
                    )
            told = str(refused.exception)
            self.assertIn('No backup of Nextcloud\'s settings exists yet', told)
            self.assertIn('the nightly backup saves them first in the first night after setup', told)
            self.assertIn(f'Your files stay as they are in {server.files}', told)
            self.assertIn('copy your files into Nextcloud', told)
            self.assertNotIn('No monthly snapshot', told)


class NightlyBackupTests(unittest.TestCase):
    # Nextcloud is backed up nightly, so a server younger than a month is brought back too;
    # the newest of the nightly backup, the weekly database copy and the monthly snapshot
    # is used, through the same checked code.
    def test_a_nightly_backup_alone_is_offered_and_brings_nextcloud_back(self):
        for sealed in (False, True):
            with self.subTest(sealed=sealed), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp, dump=False)
                shutil.rmtree(server.media / 'backups/monthly')
                night = SNAPSHOT_AT + 3 * 86400
                server.add_nightly(night, sealed=sealed)
                files_before = server.tree(server.files)
                self.assertEqual(server.offer(), (True, None))
                self.assertIn(f'the backup of {nextcloud_restore.shown(night)}?', server.asked[0])
                told = '\n'.join(server.said)
                self.assertIn(f'the nightly backup of {nextcloud_restore.shown(night)}', told)
                self.assertIn('database (accounts, shares, calendars, contacts): from the same backup', told)
                data = server.data
                # The program folder came back whole: never a bare config.php without version.php.
                self.assertIn('32.0.6', (data / 'appdata/nextcloud/html/version.php').read_text())
                self.assertIn(OWN, (data / 'appdata/nextcloud/html/config/config.php').read_text())
                self.assertEqual(list((data / 'appdata/nextcloud/postgres').iterdir()), [])
                self.assertTrue((data / 'appdata/nextcloud/html/data').is_dir())
                said = server.commands()
                # Its own database user is made (password on stdin only), then its database loaded.
                role = next(
                    i for i, c in enumerate(said) if c.endswith('psql -q -U nextcloud -d postgres -v ON_ERROR_STOP=1')
                )
                self.assertIn(b'CREATE ROLE "oc_admin" LOGIN PASSWORD \'secret\'', server.calls[role][1])
                self.assertFalse(any('secret' in c for c in said))
                load = next(i for i, c in enumerate(said) if '-U oc_admin -d nextcloud_restoring' in c)
                self.assertLess(role, load)
                self.assertEqual(server.calls[load][1], server.nightly_sql)
                self.assertEqual(server.tree(server.files), files_before)
                self.assertFalse((data / nextcloud_restore.STAGING).exists())

    def test_the_database_user_is_made_with_its_password_quoted_for_psql(self):
        # A password with ' and \ in config.php (PHP writes them as \' and \\) reaches psql as one literal.
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            php = rb"""<?php $CONFIG = array ('dbuser' => 'oc_alice', 'dbpassword' => 'a\'b\\c$neko:y',);"""
            nextcloud_restore.role_sql(stage, 'oc_alice', php)
            self.assertEqual(
                (stage / 'role.sql').read_text(),
                "DO $neko$BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'oc_alice') THEN "
                'CREATE ROLE "oc_alice" LOGIN PASSWORD ' + r"'a''b\c$neko:y'" + '; END IF; END$neko$;\n',
            )
            self.assertEqual((stage / 'role.sql').stat().st_mode & 0o777, 0o600)
            weird = php.replace(b':y', b'$:y').replace(b'$neko:', b'$neko$')
            elsewhere = stage / 'x'
            with self.assertRaisesRegex(RuntimeError, 'cannot be given to psql'):
                nextcloud_restore.role_sql(elsewhere, 'oc_alice', weird)

    def test_the_newest_of_nightly_backup_weekly_copy_and_monthly_snapshot_is_used(self):
        cases = {
            # (nightly time, what is loaded, what the date is)
            'the nightly backup is the newest': (DUMP_AT + 86400, 'nightly', DUMP_AT + 86400),
            'a weekly copy newer than the nightly backup': (DUMP_AT - 86400, 'weekly', DUMP_AT),
        }
        for case, (night, loaded, date) in cases.items():
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)  # monthly snapshot and a weekly copy a week later
                server.add_nightly(night)
                self.assertEqual(server.offer(), (True, None))
                self.assertIn(f'the backup of {nextcloud_restore.shown(date)}?', server.asked[0])
                # Settings and program from the nightly backup, newer than the monthly snapshot.
                self.assertIn('nightly', (server.data / 'appdata/nextcloud/html/index.php').read_text())
                said = server.commands()
                load = next(i for i, c in enumerate(said) if '-U oc_admin -d nextcloud_restoring' in c)
                expected = server.nightly_sql if loaded == 'nightly' else server.dump.read_bytes()
                self.assertEqual(server.calls[load][1], expected)

    def test_a_damaged_or_foreign_nightly_backup_is_passed_over_for_the_monthly_snapshot(self):
        for case, kw in {
            'damaged': {'sql_sum': '0' * 64},
            'another server\'s': {'named': OTHER, 'instance': OTHER},
        }.items():
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)
                server.add_nightly(DUMP_AT + 86400, **kw)
                self.assertEqual(server.offer(), (True, None))
                self.assertEqual((server.data / 'appdata/nextcloud/html/index.php').read_text(), '<?php\n')
                self.assertIn(f'the backup of {nextcloud_restore.shown(DUMP_AT)}?', server.asked[0])

    def test_a_nightly_backup_without_its_program_folder_puts_the_ssd_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp, dump=False)
            shutil.rmtree(server.media / 'backups/monthly')
            server.add_nightly(SNAPSHOT_AT, version=False)
            restored, said = server.offer()
            self.assertFalse(restored)
            self.assertIn('the backup holds no appdata/nextcloud/html/version.php', said)
            self.assertIn('The apps drive was put back as it was', said)
            self.assertEqual(list(server.data.iterdir()), [])


class PinnedImagesTests(unittest.TestCase):
    """After a monthly update compose/nextcloud keeps maintenance-images.json, which pins each
    service to an image ID. Those images lived in Docker on the dead SSD, and Docker cannot
    download an image by its ID ("pull access denied for sha256"), so the bring-back must
    not depend on the pins."""

    def brought_back(self, backup, gone):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp, pins=PINNED)
            if backup == 'nightly':
                server.add_nightly(DUMP_AT + 86400, pins=PINNED)
            self.assertEqual(server.offer(fail='image inspect' if gone else None), (True, None))
            said = server.commands()
            database = next(i for i, c in enumerate(said) if c.endswith('up -d --wait database'))
            looked = [i for i, c in enumerate(said) if 'image inspect sha256:' in c]
            self.assertTrue(looked)
            self.assertLess(max(looked), database)  # looked at before anything starts
            kept = (server.data / PINS).exists()
            self.assertEqual(PINS in said[database], kept)  # the database starts with the pins only if kept
            return kept, '\n'.join(server.said)

    def test_pins_to_images_not_on_this_pc_are_taken_out_so_the_named_versions_are_downloaded(self):
        for backup in ('monthly', 'nightly'):
            with self.subTest(backup):
                kept, told = self.brought_back(backup, gone=True)
                self.assertFalse(kept)
                self.assertIn('the next app update notes them again', told)

    def test_pins_to_images_this_pc_has_are_kept(self):
        for backup in ('monthly', 'nightly'):
            with self.subTest(backup):
                kept, told = self.brought_back(backup, gone=False)
                self.assertTrue(kept)
                self.assertNotIn('pins them again', told)


class PatternTests(unittest.TestCase):
    # \d and \w mean ASCII digits and letters only, as [0-9] and [A-Za-z0-9_] would
    # (re.ASCII on the str patterns).
    def test_folder_and_copy_names_take_ascii_digits_only(self):
        self.assertTrue(nextcloud_restore.MONTHLY.fullmatch('1790000000000000-7'))
        self.assertIsNone(nextcloud_restore.MONTHLY.fullmatch(chr(0x661) * 2 + '-7'))  # Arabic-Indic digits
        self.assertTrue(nextcloud_restore.NIGHTLY_RUN.fullmatch('snapshot-1790000000000000-4242'))
        self.assertIsNone(nextcloud_restore.NIGHTLY_RUN.fullmatch('snapshot-' + chr(0x661) + '-4242'))
        self.assertIsNone(nextcloud_restore.NIGHTLY_RUN.fullmatch('.snapshot-1790000000000000-4242.partial'))
        self.assertTrue(nextcloud_restore.DUMP.fullmatch('nextcloud-20260901T030000Z.sql'))
        self.assertIsNone(nextcloud_restore.DUMP.fullmatch('nextcloud-2026090' + chr(0x661) + 'T030000Z.sql'))
        self.assertIsNone(nextcloud_restore.DUMP.fullmatch('nextcloud-20260901T030000Zxsql'))
        self.assertEqual(nextcloud_restore.DB_USER.search(b"'dbuser' => 'oc_Alice9'")[1], b'oc_Alice9')
        self.assertIsNone(nextcloud_restore.DB_USER.search(("'dbuser' => 'oc_" + chr(0xE9) + "'").encode()))
        self.assertEqual(nextcloud_restore.VERSION.search(b"$OC_VersionString = '32.0.3';")[1], b'32')


class ForeignBackupTests(unittest.TestCase):
    def test_another_servers_backup_is_never_offered(self):
        for sealed in (False, True):
            with self.subTest(sealed=sealed), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp, instance=OTHER, sealed=sealed, named=OTHER)
                restored, said = server.offer()
                self.assertFalse(restored)
                self.assertEqual(server.asked, [])
                self.assertIn('is not this server\'s', said)
                self.assertIn(f'appdata_{OWN}', said)
                self.assertEqual(list(server.data.iterdir()), [])

    def test_a_sealed_backup_whose_config_names_another_server_is_refused_after_the_password(self):
        # Its database named this server's folder, its config.php another id: nothing is switched in.
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp, instance=OTHER, sealed=True, dump=False)
            restored, said = server.offer()
            self.assertFalse(restored)
            self.assertIn('not this server\'s (another instance id)', said)
            self.assertEqual(list(server.data.iterdir()), [])


class UnattendedNeverRestoresTests(unittest.TestCase):
    def test_a_run_nobody_watches_never_restores(self):
        for interactive in (False, None):  # None: no terminal (a dashboard upgrade, a timer)
            with self.subTest(interactive=interactive), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)
                with mock.patch.object(sys.stdin, 'isatty', return_value=False):
                    restored, said = server.offer(interactive=interactive)
                self.assertFalse(restored)
                self.assertEqual(server.asked, [])
                self.assertIn('only when you run it yourself', said)
                self.assertEqual(list(server.data.iterdir()), [])
                self.assertEqual(server.calls, [])


class OlderPythonTests(unittest.TestCase):
    """tarfile's filter came with Python 3.11.4: on Debian 12 (3.11.2) the restore must still
    work without it, never stop with a TypeError."""

    def test_the_restore_works_on_a_python_without_tarfiles_filter(self):
        with tempfile.TemporaryDirectory() as tmp, python_without_the_filter():
            server = Server(tmp)
            self.assertEqual(server.offer(), (True, None))
            self.assertEqual((server.data / 'appdata/nextcloud/html/index.php').read_text(), '<?php\n')

    def test_a_member_leading_out_of_the_folder_is_never_unpacked_with_or_without_the_filter(self):
        for case, member in (
            ('a name with ..', odd_member('appdata/nextcloud/html/../../../../../evil')),
            ('a link to an absolute path', odd_member('appdata/nextcloud/html/etc', tarfile.SYMTYPE, '/etc')),
            ('a link leading out', odd_member('appdata/nextcloud/html/up', tarfile.SYMTYPE, '../../../../../..')),
            ('a device', odd_member('appdata/nextcloud/html/disk', tarfile.BLKTYPE)),
        ):
            for old in (False, True):
                with self.subTest(case, old_python=old), tempfile.TemporaryDirectory() as tmp:
                    server = Server(tmp, odd=[member])
                    with python_without_the_filter() if old else contextlib.nullcontext():
                        restored, said = server.offer()
                    self.assertFalse(restored)
                    self.assertIn('Setup could not bring Nextcloud back', said)
                    self.assertEqual(list(server.data.iterdir()), [])
                    self.assertFalse((Path(tmp) / 'evil').exists())

    def test_a_chain_of_links_each_inside_as_text_never_climbs_out(self):
        # a -> '.', a/b -> '..', b/b2 -> '..' ... each stays inside as text, but followed on
        # the disk they climb out; without the filter (Debian 12) the file after them would
        # be written outside the folder, as root.
        escaped = f'OUT-{os.getpid()}-chain'
        part, path = 'appdata/nextcloud', 'appdata/nextcloud/a/b'
        chain = [odd_member(f'{part}/a', tarfile.SYMTYPE, '.'), odd_member(path, tarfile.SYMTYPE, '..')]
        for n in range(2, 8):
            path += f'/b{n}'
            chain.append(odd_member(path, tarfile.SYMTYPE, '..'))
        chain.append(odd_member(f'{path}/{escaped}'))
        for old in (False, True):
            with self.subTest(old_python=old), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp, odd=chain)
                with python_without_the_filter() if old else contextlib.nullcontext():
                    restored, said = server.offer()
                self.assertFalse(restored)
                self.assertIn('leads out of its folder', said)
                self.assertEqual(list(server.data.iterdir()), [])
                staging = server.data / nextcloud_restore.STAGING / '.unpacking'
                for folder in staging.parents:
                    self.assertFalse((folder / escaped).exists(), folder)


class FailedStepTests(unittest.TestCase):
    def test_a_step_that_fails_puts_the_ssd_back_as_it_was(self):
        def broken_up(base, *a):
            raise RuntimeError('Nextcloud (docker compose up) failed: no space left')

        def never_ready(base):
            return {'installed': True, 'maintenance': True}

        for case, kw in (
            ('the database never starts', {'fail': 'pg_isready'}),
            ('the database copy does not load', {'fail': 'nextcloud_restoring --single-transaction'}),
            ('synced computers cannot be told', {'fail': 'maintenance:data-fingerprint'}),
            ('Nextcloud does not start', {'up': broken_up}),
            ('the file scan fails', {'fail': 'files:scan'}),
            ('Nextcloud never answers as ready', {'status': never_ready}),
        ):
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)
                # Setup may have made Nextcloud's empty folders on the new SSD already.
                (server.data / 'appdata/nextcloud/html').mkdir(parents=True)
                (server.data / 'compose/nextcloud').mkdir(parents=True)
                ssd_before, files_before = server.tree(server.data), server.tree(server.files)
                with mock.patch.multiple(nextcloud_restore, READY_WAIT=0, DATABASE_WAIT=0):
                    restored, said = server.offer(**kw)
                self.assertFalse(restored)
                self.assertIn('Setup could not bring Nextcloud back', said)
                self.assertIn('The apps drive was put back as it was', said)
                self.assertEqual(server.tree(server.data), ssd_before)
                self.assertEqual(server.tree(server.files), files_before)
                self.assertTrue(any(c.endswith(' down') for c in server.commands()))

    def test_setup_stopped_with_ctrl_c_puts_the_ssd_back_too(self):
        def stopped(base, *a):
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            with self.assertRaises(KeyboardInterrupt):
                server.offer(up=stopped)
            self.assertEqual(list(server.data.iterdir()), [])

    def test_a_damaged_snapshot_is_never_offered(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            tar = server.snapshot / 'data.tar'
            tar.write_bytes(tar.read_bytes()[:-1] + b'x')
            restored, said = server.offer()
            self.assertFalse(restored)
            self.assertEqual(server.asked, [])
            self.assertIn('is damaged', said)


DAY = 86400


class PowerCutTests(unittest.TestCase):
    """The power goes in the middle of a restore: nothing in the code may catch it and go on."""

    class PowerCut(BaseException):
        pass

    def cut_at(self, server, count):
        """The restore, with the power gone at its `count`th command or folder switched in. False when
        it came to its end before that."""
        left = [count]

        def counted(real):
            def call(*args, **kwargs):
                left[0] -= 1
                if left[0] <= 0:
                    raise self.PowerCut
                return real(*args, **kwargs)

            return call

        rename, run = os.rename, server.run()
        with (
            mock.patch.object(nextcloud_restore.os, 'rename', counted(rename)),
            mock.patch.object(nextcloud_restore, 'put_back'),  # no time for it
            mock.patch.object(server, 'run', lambda fail=None: counted(run)),
        ):
            real = shutil.rmtree
            with mock.patch.object(nextcloud_restore.shutil, 'rmtree', lambda path, **how: left[0] > 0 and real(path)):
                try:
                    server.offer()
                except self.PowerCut:
                    return True
        return False

    def test_a_restore_cut_off_before_its_database_was_loaded_is_undone_and_offered_again(self):
        undone = 0
        for count in range(1, 60):
            with tempfile.TemporaryDirectory() as tmp:
                server = Server(tmp)
                if not self.cut_at(server, count):
                    break
                files = server.tree(server.files)
                if nextcloud_restore.cut_off(server.data):
                    undone += 1
                    calls = []
                    nextcloud_restore.undone(server.data, ['compose'], lambda argv, **kw: calls.append(argv))
                    self.assertEqual(calls, [['compose', 'down']])
                    self.assertFalse((server.data / 'compose/nextcloud/compose.yaml').exists())
                if not (server.data / 'compose/nextcloud/compose.yaml').exists():
                    self.assertEqual(server.offer(), (True, None), count)
                    self.assertEqual(server.tree(server.files), files)
                self.assertTrue((server.data / 'compose/nextcloud/compose.yaml').is_file())
                self.assertFalse(nextcloud_restore.cut_off(server.data))
        self.assertGreater(undone, 5)

    def test_one_that_was_ready_to_use_is_never_undone(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)

            def cut(*_):
                raise self.PowerCut

            with (
                mock.patch.object(nextcloud_restore, 'put_back'),
                mock.patch.object(nextcloud_restore.shutil, 'rmtree'),
                self.assertRaises(self.PowerCut),
            ):
                server.offer(up=cut)
            self.assertTrue((server.data / nextcloud_restore.STAGING / 'before').is_dir())
            self.assertFalse(nextcloud_restore.cut_off(server.data))

    def test_the_step_undoes_it_only_with_you_there_and_only_while_it_is_still_to_come(self):
        step = nextcloud
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            (server.data / nextcloud_restore.STAGING / 'before').mkdir(parents=True)
            for given, there, undone in ((True, False, 0), (False, True, 0), (True, True, 1)):
                with (
                    mock.patch.object(step, 'verify_storage'),
                    mock.patch.object(step, 'lock', lambda config: contextlib.nullcontext()),
                    mock.patch.object(step.app_replace, 'make_room'),
                    mock.patch.object(step.app_replace, 'or_put_back', return_value='installed'),
                    mock.patch.object(step.bring_back, 'nextcloud_given', return_value=given),
                    mock.patch.object(step.guided_setup, 'interactive', return_value=there),
                    mock.patch.object(nextcloud_restore, 'undone') as undo,
                ):
                    end = step.run(server.ctx)
                self.assertEqual(undo.call_count, undone)
                self.assertEqual(end, 'installed' if there else {'status': 'needs_setup', 'reason': mock.ANY})


class EarlierNextcloudLeftTests(unittest.TestCase):
    """The Family Nest answered only after setup had made a new, empty Nextcloud: the earlier
    one's nightly backup came back beside it, and setup says that it was not brought back."""

    OLD, NEW = SNAPSHOT_AT - 90 * DAY, SNAPSHOT_AT  # when each Nextcloud was installed

    def night(self, server, at, installed):
        run = server.add_nightly(at)
        rows = f'core\tinstalledat\t{installed}\t2\tf\n' if installed else ''
        (run / 'nextcloud.sql').write_text(
            'COPY public.oc_appconfig (appid, configkey, configvalue, type, lazy) FROM stdin;\n'
            f'core\tinstalled.at\t1\t2\tf\n{rows}\\.\n'
        )
        return run

    def said(self, server, running, code=0):
        answer = subprocess.CompletedProcess([], code, f'{running}\n', '')
        server.said.clear()
        nextcloud_restore.earlier_left(server.config, ['compose'], server.said.append, lambda *a, **kw: answer)
        return server.said

    def test_the_newest_backup_of_the_earlier_nextcloud_is_named_not_the_new_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            self.night(server, self.NEW - 2 * DAY, self.OLD)
            newest = self.night(server, self.NEW - DAY, self.OLD)
            self.night(server, self.NEW + DAY, self.NEW)
            (said,) = self.said(server, self.NEW)
            self.assertIn(f'with this copy: {newest / "nextcloud.sql"} .', said)
            self.assertIn('accounts, calendars, contacts and shares from before are missing', said)
            self.assertIn(str(server.files), said)
            self.assertIn(nextcloud_restore.bring_back_journal.ASKS_ABOUT_IT, said)
            # The section it names is there.
            self.assertIn("### Nextcloud's database", (ROOT / 'RECOVERY.md').read_text())
            # Loaded by hand: the running Nextcloud is the earlier one now, and the backup of
            # the empty one beside it is nothing to bring back.
            self.assertEqual(self.said(server, self.OLD), [])
            # While setup brings it back, that is said instead.
            journal = nextcloud_restore.bring_back_journal.Journal(server.config)
            journal.extend({'nextcloud': nextcloud_restore.bring_back_journal.ASIDE})
            self.assertEqual(self.said(server, self.NEW), [])

    def test_nothing_is_said_without_an_earlier_nextcloud_or_when_it_cannot_be_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            nextcloud_restore.earlier_left(server.config, ['compose'], server.said.append, self.fail)  # no backup
            self.assertEqual(server.said, [])
            self.night(server, self.NEW + DAY, self.NEW)
            self.night(server, self.NEW - 2 * DAY, None)
            self.assertEqual(self.said(server, self.NEW), [])
            self.night(server, self.NEW - DAY, self.OLD)
            self.assertEqual(self.said(server, 'not a time'), [])
            self.assertEqual(self.said(server, self.NEW, code=1), [])

    def test_nothing_is_said_once_the_owner_let_the_old_backups_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = Server(tmp)
            self.night(server, self.NEW - DAY, self.OLD)
            self.assertEqual(len(self.said(server, self.NEW)), 1)
            nextcloud_restore.backup_origin.let_go(server.config, {'nextcloud': {'earlier'}})
            self.assertEqual(self.said(server, self.NEW), [])


if __name__ == '__main__':
    unittest.main()
