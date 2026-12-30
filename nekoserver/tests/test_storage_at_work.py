"""A Drives job never waits for its own units, and only the services that write
NekoServer's data hold a move up (migrate.QUIET names the others). The job's own oneshot
is "activating" while it runs, and a LAN gateway may be waiting for its address: neither
is "at work", or every move would time out waiting for it."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import migrate  # noqa: E402
import storage_jobs  # noqa: E402

# Every other service of NekoServer's writes its data, or changes the drives or the apps,
# while it is at work: a move waits for it.
WRITE = {
    'nekoserver-app-backup.service',
    'nekoserver-app-resume.service',
    'nekoserver-cards.service',
    # Who can see the dashboard, changed in its Settings: it saves the settings, one copy of
    # them on the apps drive, which a drive change copies and saves too.
    'nekoserver-dashboard-owners.service',
    'nekoserver-drive-return.service',
    # The download VPN switched on or off on the dashboard: it sets qBittorrent up again.
    'nekoserver-download-vpn.service',
    'nekoserver-favourite-shows.service',
    'nekoserver-host-backup.service',
    'nekoserver-system-update@.service',
    'nekoserver-host-resume.service',
    'nekoserver-immich-db-backup.service',
    'nekoserver-immich-resume.service',
    'nekoserver-immich-snapshot-resume.service',
    'nekoserver-maintenance.service',
    'nekoserver-maintenance-resume.service',
    'nekoserver-maintenance-retry.service',
    'nekoserver-media-folders.service',
    # Extra room: it changes where new downloads go and tells the apps, as the page's change does.
    'nekoserver-media-overflow.service',
    'nekoserver-mirror-start.service',
    'nekoserver-music-backup.service',
    # Family Nest: its jobs read the chosen folders and keep their state on the app SSD;
    # the slots' mount service mounts the family's images before Docker.
    'nekoserver-nest@.service',
    'nekoserver-nest-mount.service',
    'nekoserver-nextcloud-resume.service',
    'nekoserver-photo-backup.service',
    'nekoserver-photo-preservation.service',
    # The dashboard's answer to the new recommended download sources: it adds them to Prowlarr.
    'nekoserver-recommended-sources@.service',
    # The Restore page: it writes the restored files onto the media drive.
    'nekoserver-restore.service',
    'nekoserver-storage.service',
    'nekoserver-storage-resume.service',
    # The TMDB key pasted on the dashboard: it changes Jellyfin's plugin settings.
    'nekoserver-streaming-key.service',
    # Prepare to switch off, and the check after the start: they stop and start every app.
    'nekoserver-switch-off.service',
    'nekoserver-switch-off-resume.service',
    'nekoserver-update-now@.service',
    'nekoserver-updates.service',
    'nekoserver-upgrade@.service',
    'nekoserver-upgrade-resume.service',
}


def unit_names():
    """Every nekoserver-*.service the code names (Python, Rust, shared.json), tests aside."""
    found = set()
    sources = [*ROOT.glob('*.py'), *(ROOT / 'modules').glob('*.py'), *(ROOT / 'runtime/src').rglob('*.rs')]
    for path in [*sources, ROOT / 'runtime/src/shared.json']:
        text = path.read_text(encoding='utf-8')
        if path.suffix == '.rs':
            text = text.split('#[cfg(test)]', 1)[0]
        found.update(re.findall(r'nekoserver-[a-z0-9-]+@?\.service', text))
    return found


class Systemd:
    """systemctl as a move sees it: `at_work` activating, `running` active, and the
    commands it was given."""

    def __init__(self, at_work=(), running=()):
        self.at_work, self.running, self.calls = list(at_work), list(running), []

    def units(self, states='active'):
        shown = self.running if 'active' in states.split(',') else []
        if 'activating' in states:
            shown = shown + self.at_work
        return list(shown)

    def run(self, argv, timeout=None, check=True, capture=True):
        self.calls.append(argv)
        if argv[:2] == ['systemctl', 'stop']:
            for listed in (self.running, self.at_work):
                if argv[2] in listed:
                    listed.remove(argv[2])
        return mock.Mock(returncode=1, stdout='')


class AtWorkTests(unittest.TestCase):
    def stop(self, systemd, own=None):
        with (
            mock.patch.object(migrate, 'nekoserver_units', systemd.units),
            mock.patch.object(migrate, 'run', systemd.run),
        ):
            own = storage_jobs.left_alone() if own is None else own
            return migrate.stop_writers(note=lambda units: None, sleep=lambda seconds: None, own=own)

    def test_a_drives_job_never_waits_for_its_own_unit_nor_a_gateway_waiting_for_its_address(self):
        systemd = Systemd(
            at_work=['nekoserver-storage.service', 'nekoserver-gateway-lan.service'],
            running=['nekoserver-immich-resume.service'],
        )
        stopped = self.stop(systemd)
        self.assertEqual(stopped, ['nekoserver-immich-resume.service', 'nekoserver-gateway-lan.service'])
        self.assertNotIn(['systemctl', 'stop', 'nekoserver-storage.service'], systemd.calls)
        self.assertEqual(systemd.at_work, ['nekoserver-storage.service'])  # the gateway was stopped

    def test_the_dashboard_keeps_showing_a_drives_job_while_the_apps_are_stopped(self):
        page = [
            'nekoserver-dashboard.socket',
            'nekoserver-dashboard.service',
            'nekoserver-dashboard-collect.service',
            'nekoserver-control.service',
        ]
        # The page, its socket and the control service (which answers about the job and
        # refuses app buttons while the job holds the operation lock) stay; the other quiet
        # ones are stopped.
        others = ['nekoserver-system-check.service', 'nekoserver-cards.service']
        systemd = Systemd(at_work=['nekoserver-storage.service'], running=[*page, *others])
        self.assertEqual(self.stop(systemd), others)
        self.assertEqual(systemd.running, page)
        # A whole-drive move stops them too: the drive they run from goes away.
        self.assertEqual(self.stop(Systemd(running=list(page)), own=()), page)
        self.assertFalse({u for u in storage_jobs.PAGE_UNITS if u.endswith('.service')} - migrate.QUIET)

    def test_the_finish_after_docker_never_waits_for_itself(self):
        self.stop(Systemd(at_work=['nekoserver-storage-finish.service']))

    def test_a_backup_at_work_still_holds_the_move_up(self):
        for unit in (
            'nekoserver-app-backup.service',
            'nekoserver-dashboard-owners.service',
            'nekoserver-something-new.service',
        ):
            systemd = Systemd(at_work=['nekoserver-storage.service', unit])
            busy = re.escape(unit) + ' is still running'
            with self.assertRaisesRegex(RuntimeError, busy):
                self.stop(systemd)

    def test_a_whole_drive_move_still_waits_for_a_drives_job(self):
        systemd = Systemd(at_work=['nekoserver-storage.service'])
        with self.assertRaisesRegex(RuntimeError, 'nekoserver-storage.service is still running'):
            self.stop(systemd, own=())

    def test_every_unit_of_nekoserver_is_either_quiet_or_waited_for(self):
        named = unit_names() - {'nekoserver-foo.service', 'nekoserver-no-such-resume.service'}
        self.assertEqual(sorted(named - migrate.QUIET - WRITE), [])
        self.assertEqual(migrate.QUIET & WRITE, set())
        self.assertFalse(set(storage_jobs.OWN_UNITS) & migrate.QUIET)


if __name__ == '__main__':
    unittest.main()
