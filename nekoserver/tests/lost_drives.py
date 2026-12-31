"""A server whose media drive or Extra drive is lost, for the tests of its replacement
(test_lost_drive.py) and of its files coming back (test_lost_files.py): the drives are folders, as in
test_storage_jobs.Jobs, and the backups are written as the weekly copy leaves them."""

import contextlib
import gzip
import hashlib
import json
import os
from pathlib import Path
from unittest import mock

import disk_contents
import lost_drive
import lost_files
import recovery_wizard as wizard
import restoring_list
import storage_jobs
from tests.test_storage_jobs import Jobs
from tests.test_storage_refusals import disk, part, world

OLD_RUN, NEW_RUN = '20261025T030000Z', '20261101T030000Z'
NEW_SERIAL = 'WD-NEW4T2K'
TB8 = 8001563222016


# As they are, before a test's stand-ins (test_storage_jobs.Jobs opens no disk).
LOOKS_INTO_DISKS = {name: getattr(disk_contents, name) for name in ('disk_holds_backups', 'empty_linux_filesystem')}
NOT_SHOWN = disk_contents.not_shown


class PowerCut(BaseException):
    """The server stops here: nothing after it runs, no handler included."""


def sha(body):
    return hashlib.sha256(body).hexdigest()


class LostDrive(Jobs):
    def setUp(self):
        super().setUp()
        self.state, self.usb, self.notes = self.root / 'state', self.root / 'usb', self.root / 'notes'
        for folder in (self.usb, self.notes):
            folder.mkdir()
        self.config |= {
            'photos': {'archive_dir': 'photos/archive', 'external_backup_uuid': 'usb-1', 'deploy_immich': True},
            'nextcloud': {'enabled': True},
            'media': {'services': ['jellyfin', 'navidrome'], 'uid': os.getuid(), 'gid': os.getgid()},
            'locations': {'photos': 'media', 'cloud': 'media', 'movies': 'media', 'music': 'd3'},
        }
        self.usb_there = True
        self.new = disk('sde', serial=NEW_SERIAL, size=TB8)
        self.inside = {}  # what a filesystem on a disk holds: {device: folder}
        self.docker, self.lists = [], []
        real_access = lost_files.access_of

        def own_access(config, kind):
            wanted = real_access(config, kind)
            return lost_files.Access(os.getuid(), os.getgid(), wanted.folders, wanted.files)

        for patch in (
            mock.patch.object(lost_drive, 'NOTES', self.notes),
            mock.patch.object(lost_drive, 'smallest', return_value=16 * 10**9),
            mock.patch.object(lost_drive, 'close_nextcloud'),
            mock.patch.object(lost_files, 'access_of', own_access),
            mock.patch.object(lost_files, 'docker', self.docker.append),
            mock.patch('modules.storage.containers_of', lambda app: [app]),
            mock.patch.object(storage_jobs, 'setup_again', self.setup_runs),
            mock.patch.object(storage_jobs, 'world_now', lambda config: self.world()),
            mock.patch.object(storage_jobs, 'erase', self.erased),
            mock.patch.object(storage_jobs, 'uuid_there', lambda uuid: self.made == uuid),
            mock.patch.object(disk_contents, 'opened', self.opened),
            mock.patch.object(wizard.Usb, '__enter__', side_effect=lambda *_: self.usb if self.usb_there else None),
            mock.patch.object(wizard.Usb, '__exit__', return_value=None),
            mock.patch('os.path.ismount', lambda folder: self.mounted(folder) is not None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        # A default bound when disk_contents was read.
        for name, real in LOOKS_INTO_DISKS.items():
            patch = mock.patch.object(disk_contents, name, lambda row, real=real: real(row, self.opened))
            patch.start()
            self.addCleanup(patch.stop)
        # What is really on the new disk, when that is more than Linux noted of it.
        self.on_the_disk, self.noted_again = [], []
        for name, stand_in in (
            ('not_shown', lambda row: NOT_SHOWN(row, lambda _: self.on_the_disk)),
            ('noted_again', lambda row: self.noted_again.append(row['path'])),
        ):
            patch = mock.patch.object(disk_contents, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.made, self.cut_at, self.setup_fails = None, None, None
        self.lose('media')

    # ---- the drives ----

    def lose(self, place):
        self.unplug(place)
        self.lost = place

    def world(self):
        return world(self.new, *getattr(self, 'others', ()))

    def erased(self, by_id, serial, size, label=None, *, config, minimum_bytes, journal):
        """storage_jobs.erase, told each step as it does; `cut_at`: the step the server stops after."""
        ids = {'uuid': 'new-uuid', 'partuuid': 'new-part'}
        for phase in ('erase', 'partition', 'format'):
            journal({'phase': phase, **ids})
            if phase == 'format' and self.cut_at == 'before mkfs':
                raise PowerCut(phase)
            if phase == 'format':
                self.made = ids['uuid']
            if self.cut_at == phase:
                raise PowerCut(phase)
        return '/dev/sde1'

    @contextlib.contextmanager
    def opened(self, device, fstype, run=None, options=None):
        yield self.inside.get(str(device))

    def setup_runs(self, job):
        """Setup, which opens the new drive in the lost one's place."""
        self.setups.append(json.loads(json.dumps(job.config)))
        self.lists.append({line['kind']: line['state'] for line in restoring_list.read(self.state)['lines']})
        self.plug_in(self.lost)
        if self.setup_fails:
            raise RuntimeError(self.setup_fails)

    # ---- what was noted, and the backups ----

    def known(self, place='media', serial='WD-OLD1', **more):
        key = lost_drive.setting_key(place)
        uuid = self.config['storage'][key]['uuid']
        disks = [{'model': 'WDC WD40EFRX', 'serial': serial}]
        self.note('known.json', {'drives': {key: {'uuid': uuid, 'disks': disks, 'encrypted': False, **more}}})

    def note(self, name, payload):
        (self.notes / name).write_text(json.dumps(payload))

    def write(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def backup(self, root, runs):
        """A backup of files as the weekly copy leaves it: `runs` {time: {path: content}}, each with its
        list and every content's checksum."""
        sums = {}
        for stamp, files in runs.items():
            for path, body in files.items():
                self.write(root / path, body)
                sums[path] = sha(body)
            entries = {p: {'copy': Path(p).name, 'sha256': sha(b)} for p, b in files.items()}
            listed = json.dumps({'format': 'neko-inventory-v2', 'files': entries}).encode()
            self.write(root / '.neko-inventory' / f'{stamp}.json.gz', gzip.compress(listed))
        ledger = {'format': 'neko-ledger-v1', 'entries': {path: {'sha256': found} for path, found in sums.items()}}
        self.write(root / wizard.LEDGER_NAME, json.dumps(ledger).encode())

    # ---- the page's requests ----

    def asked(self):
        [row] = [r for r in storage_jobs.describe(dict(self.world(), named={})) if r['serial'] == NEW_SERIAL]
        return {key: row[key] for key in ('by_id', 'serial', 'size_bytes')}

    def replace(self, place='media', **fields):
        """The page's "Erase and restore" for the lost drive `place`: the job's exit code."""
        self.page_showed(*self.world()['lsblk'])
        uuid = self.config['storage'].get(lost_drive.setting_key(place), {}).get('uuid')
        request = {'place': place, 'uuid': uuid, 'disk': self.asked(), 'confirm': '8 TB 4T2K', 'gone_ok': True}
        return self.run_job('replace_lost', **{**request, **fields})

    def resume(self):
        """The server starts again: the resume before Docker, then the finish after it."""
        given = (self.config, self.settings, self.state, self.root / 'run')
        with mock.patch.object(storage_jobs, 'hand_to_finish'):
            storage_jobs.resume(*given, out=lambda *_: None)
        return storage_jobs.finish(*given, out=lambda *_: None)

    def result(self):
        return storage_jobs.read_state('result.json', self.state)

    def line(self, kind):
        return restoring_list.line_of(kind, self.state)


__all__ = ['LostDrive', 'PowerCut', 'NEW_RUN', 'OLD_RUN', 'NEW_SERIAL', 'disk', 'part', 'sha', 'world']
