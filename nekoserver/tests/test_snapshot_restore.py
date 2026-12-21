"""The shared nightly-snapshot verify/restore used by app-recovery.py and host-recovery.py."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import snapshot_restore as sr  # noqa: E402
from roomy import roomy_drive  # noqa: E402


def make(snapshot, kind, files, extra_rows=()):
    rows = []
    for rel, body in files.items():
        path = snapshot / 'payload' / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        rows.append(
            {
                'path': rel,
                'kind': 'file',
                'uid': 0,
                'gid': 0,
                'mode': 0o644,
                'size': len(body),
                'sha256': hashlib.sha256(body).hexdigest(),
            }
        )
    rows.extend(extra_rows)
    for rel in sorted({str(Path(r).parent) for r in files} - {'.'}):
        if rel.split('/')[0] in kind.roots and '/' not in rel:
            continue  # app snapshots: top-level parents are implicit
        rows.append({'path': rel, 'kind': 'directory', 'uid': 0, 'gid': 0, 'mode': 0o755, 'size': 0})
    (snapshot / 'manifest.json').write_text(json.dumps({'format': kind.format, 'files': rows}))


class SnapshotRestoreTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_app_snapshot_verifies_restores_and_catches_tampering(self):
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/sonarr/config.xml': b'<x/>'})
        sr.verify(sr.APPS, snap)
        out = sr.restore(sr.APPS, snap, self.root / 'new')
        self.assertEqual((out / 'appdata/sonarr/config.xml').read_bytes(), b'<x/>')
        report = json.loads((out / 'restore-report.json').read_text())
        self.assertEqual(report['format'], 'neko-media-restore-v1')
        self.assertFalse(report['containers_started'])
        (snap / 'payload/appdata/sonarr/config.xml').write_bytes(b'<y/>')
        with self.assertRaisesRegex(RuntimeError, 'checksum'):
            sr.verify(sr.APPS, snap)

    def test_each_restored_file_is_checked_as_the_drive_holds_it(self):
        """Each restored file's cached pages are dropped before it is hashed: read from
        Linux's memory, a drive that did not keep the bytes would pass."""
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/sonarr/config.xml': b'<x/>'})
        dropped, real = [], sr.os.posix_fadvise

        def noted(fd, offset, length, advice):
            """posix_fadvise as it is, each call's advice written down."""
            dropped.append((offset, length, advice))
            return real(fd, offset, length, advice)

        with mock.patch.object(sr.os, 'posix_fadvise', side_effect=noted):
            sr.restore(sr.APPS, snap, self.root / 'new')
        self.assertIn((0, 0, sr.os.POSIX_FADV_DONTNEED), dropped)

    def test_host_snapshot_keeps_links_as_text_and_rejects_foreign_roots(self):
        snap = self.root / 'snap'
        link = {
            'path': 'source0/link',
            'kind': 'symlink',
            'uid': 0,
            'gid': 0,
            'mode': 0o777,
            'size': 9,
            'sha256': hashlib.sha256(b'/etc/xyz').hexdigest(),
            'link_target': '/etc/xyz',
        }
        (snap / 'payload/source0').mkdir(parents=True)
        (snap / 'payload/source0/link').write_text('/etc/xyz')
        link['size'] = 8
        make(snap, sr.HOST, {'source0/smb.conf': b'[global]'}, [link])
        out = sr.restore(sr.HOST, snap, self.root / 'new')
        self.assertEqual((out / 'source0/link').read_text(), '/etc/xyz')
        self.assertTrue(json.loads((out / 'restore-report.json').read_text())['links_are_inert_text'])
        with self.assertRaisesRegex(RuntimeError, 'does not back up'):
            sr.relative(sr.HOST, 'appdata/x')
        with self.assertRaisesRegex(RuntimeError, 'does not back up'):
            sr.relative(sr.APPS, 'source0/x')

    def test_a_backslash_in_a_name_is_restored_like_any_other_character(self):
        # Linux allows it, and the nightly snapshots record such names as they are.
        snap = self.root / 'snap'
        make(snap, sr.HOST, {'source0/notes\\2026.txt': b'notes'})
        out = sr.restore(sr.HOST, snap, self.root / 'new')
        self.assertEqual((out / 'source0' / 'notes\\2026.txt').read_bytes(), b'notes')
        for unsafe in ('source0/../x', '/source0/x', 'source0/./x', 'source0/x\x00'):
            with self.assertRaises(RuntimeError, msg=unsafe):
                sr.relative(sr.HOST, unsafe)

    def test_the_report_says_owners_were_restored_only_when_they_were(self):
        from unittest import mock

        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/sonarr/config.xml': b'<x/>'})
        report = lambda out: json.loads((out / 'restore-report.json').read_text())
        with (
            mock.patch.object(sr.os, 'geteuid', return_value=0),
            mock.patch.object(sr.os, 'chown', side_effect=PermissionError(1, 'Operation not permitted')),
        ):
            with self.assertRaises(PermissionError):
                sr.restore(sr.APPS, snap, self.root / 'failed', preserve_owners=True)
        failed = report(self.root / 'failed')
        self.assertFalse(failed['original_owners_restored'])
        self.assertEqual(failed['ownership'], 'incomplete')
        with mock.patch.object(sr.os, 'geteuid', return_value=0), mock.patch.object(sr.os, 'chown'):
            done = report(sr.restore(sr.APPS, snap, self.root / 'done', preserve_owners=True))
        self.assertTrue(done['original_owners_restored'])
        self.assertEqual(done['ownership'], 'restored')
        plain = report(sr.restore(sr.APPS, snap, self.root / 'plain'))
        self.assertEqual((plain['original_owners_restored'], plain['ownership']), (False, 'not requested'))

    def test_files_and_folders_get_their_original_times_back(self):
        snap = self.root / 'snap'
        top = {'path': 'source0', 'kind': 'directory', 'uid': 0, 'gid': 0, 'mode': 0o755, 'size': 0}
        make(snap, sr.HOST, {'source0/docs/old.txt': b'2020', 'source0/docs/deep/new.txt': b'x'}, [top])
        manifest = json.loads((snap / 'manifest.json').read_text())
        when = {
            'source0/docs/old.txt': (1_580_000_000, 123_456_789),
            'source0/docs': (1_590_000_000, 5),
            'source0/docs/deep': (1_600_000_000, 0),
        }
        for row in manifest['files']:
            if row['path'] in when:
                row['mtime'], row['mtime_nsec'] = when[row['path']]
        (snap / 'manifest.json').write_text(json.dumps(manifest))
        out = sr.restore(sr.HOST, snap, self.root / 'new')
        for rel, (seconds, nanoseconds) in when.items():
            self.assertEqual((out / rel).stat().st_mtime_ns, seconds * 10**9 + nanoseconds, rel)
        # A file without a recorded time (an older snapshot) is simply left as restored.
        self.assertGreater((out / 'source0/docs/deep/new.txt').stat().st_mtime, 1_700_000_000)
        self.assertTrue(json.loads((out / 'restore-report.json').read_text())['times_restored'])
        # A filesystem that refuses the time: the files are still restored, and the report says so.
        from unittest import mock

        with mock.patch.object(sr.os, 'utime', side_effect=PermissionError(1, 'Operation not permitted')):
            again = sr.restore(sr.HOST, snap, self.root / 'again')
        self.assertEqual((again / 'source0/docs/old.txt').read_bytes(), b'2020')
        self.assertFalse(json.loads((again / 'restore-report.json').read_text())['times_restored'])
        manifest['files'][0]['mtime'] = 'yesterday'
        (snap / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RuntimeError, 'details of a file'):
            sr.verify(sr.HOST, snap)

    def test_a_snapshot_that_recorded_set_id_bits_is_restored_without_them(self):
        """Nightly app snapshots record a file's setuid/setgid bits: the restore does not refuse
        the whole snapshot for them."""
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/a/tool': b'x'})
        manifest = json.loads((snap / 'manifest.json').read_text())
        for row in manifest['files']:
            if row['path'] == 'appdata/a/tool':
                row['mode'] = 0o6755
        (snap / 'manifest.json').write_text(json.dumps(manifest))
        sr.verify(sr.APPS, snap)
        with mock.patch.object(sr.os, 'geteuid', return_value=0), mock.patch.object(sr.os, 'chown'):
            out = sr.restore(sr.APPS, snap, self.root / 'new', preserve_owners=True)
        self.assertEqual((out / 'appdata/a/tool').stat().st_mode & 0o7777, 0o755)

    def test_the_report_is_flushed_with_its_folder(self):
        """The report's folder is flushed too, not only the file, so a power cut right after
        cannot lose the report's new name."""
        import neko_common

        folder = self.root / 'new'
        folder.mkdir()
        target = neko_common.Destination(folder)
        real, flushed = os.fsync, []
        with mock.patch.object(neko_common.os, 'fsync', side_effect=lambda fd: (flushed.append(fd), real(fd))):
            target.write_json('report.json', {'ok': True})
        self.assertIn(target.fd, flushed)
        target.close()

    def test_restore_never_reuses_an_existing_folder(self):
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'compose/a.yaml': b'a'})
        (self.root / 'exists').mkdir()
        with self.assertRaisesRegex(RuntimeError, 'must be new, and given as a full path'):
            sr.restore(sr.APPS, snap, self.root / 'exists')

    def test_a_restore_folder_that_goes_away_stops_the_restore(self):
        # Its drive unplugged (or another mounted there) after the first file: the rest
        # must not be written into a folder made anew at the same path.
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/a/one': b'1', 'appdata/a/two': b'2', 'appdata/b/three': b'3'})
        target = self.root / 'new'
        real = sr.copy_row
        copied = []

        def then_unplugged(kind, snapshot, destination, row):
            real(kind, snapshot, destination, row)
            copied.append(row['path'])
            if len(copied) == 1:
                os.rename(target, self.root / 'unplugged')

        with mock.patch.object(sr, 'copy_row', then_unplugged):
            with self.assertRaisesRegex(RuntimeError, 'is not the folder it began in any more'):
                sr.restore(sr.APPS, snap, target)
        self.assertEqual(len(copied), 1)
        self.assertFalse(target.exists())  # never made again on whatever is there now
        # Also inside one row: a folder on another drive (one mounted there) is refused.
        self.assertIn('st_dev != self.held[0]', (ROOT / 'neko_common.py').read_text())

    def test_a_folder_put_in_its_place_at_the_end_gets_no_report_and_no_metadata(self):
        """The restore folder stays open until the report, owners and times are written:
        otherwise a folder put at its path meanwhile would get them, with a report saying
        the restore was verified."""
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/a/one': b'1'})
        manifest = json.loads((snap / 'manifest.json').read_text())
        for row in manifest['files']:
            row['mtime'], row['mtime_nsec'] = 1_580_000_000, 0
        (snap / 'manifest.json').write_text(json.dumps(manifest))
        target, moved = self.root / 'new', self.root / 'moved'
        real = sr.apply_times

        def swapped_first(kind, opened, rows):
            os.rename(target, moved)
            (target / 'appdata/a').mkdir(parents=True)
            (target / 'appdata/a/one').write_bytes(b'someone else')
            return real(kind, opened, rows)

        with mock.patch.object(sr, 'apply_times', swapped_first):
            with self.assertRaisesRegex(RuntimeError, 'is not the folder it began in any more'):
                sr.restore(sr.APPS, snap, target)
        self.assertFalse((target / 'restore-report.json').exists())
        self.assertGreater((target / 'appdata/a/one').stat().st_mtime, 1_700_000_000)
        self.assertEqual((moved / 'appdata/a/one').stat().st_mtime_ns, 1_580_000_000 * 10**9)
        self.assertTrue((moved / 'restore-report.json').exists())

    def test_a_missing_parent_folder_says_what_to_do(self):
        # Said with what to do, not only "No such file or directory".
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'compose/a.yaml': b'a'})
        parent = self.root / 'not-there'
        with self.assertRaisesRegex(RuntimeError, f'sudo mkdir -p "{parent}"'):
            sr.restore(sr.APPS, snap, parent / 'restored')
        self.assertFalse(parent.exists())

    def test_a_restore_stopped_with_ctrl_c_says_so_and_what_is_left(self):
        """app-recovery.py stopped with Ctrl+C (SIGINT) while copying says so and what half
        restored folder it left, never a traceback ending in KeyboardInterrupt."""
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'appdata/a/one.bin': b'1', 'appdata/b/two.bin': b'2'})
        real, copied = sr.copy_row, []

        def then_stopped(*args):
            if copied:
                raise KeyboardInterrupt
            copied.append(real(*args))

        err = io.StringIO()
        with mock.patch.object(sr, 'copy_row', then_stopped), contextlib.redirect_stderr(err):
            code = sr.main(sr.APPS, '', ['restore', '--snapshot', str(snap), '--destination', str(self.root / 'new')])
        self.assertEqual(code, 1)
        self.assertIn('Reason: stopped with Ctrl+C', err.getvalue())
        self.assertIn(f'kept in {self.root / "new"} (incomplete)', err.getvalue())

    def test_command_line_tools_still_work(self):
        snap = self.root / 'snap'
        make(snap, sr.APPS, {'installer/x.json': b'{}'})
        for tool, ok in (('app-recovery.py', 0), ('host-recovery.py', 1)):
            result = subprocess.run(
                [sys.executable, str(ROOT / tool), 'verify', '--snapshot', str(snap)],
                capture_output=True,
                text=True,
                env={**os.environ, 'PYTHONPATH': str(ROOT)},
            )
            self.assertEqual(result.returncode, ok, tool + result.stderr)


if __name__ == '__main__':
    unittest.main()
