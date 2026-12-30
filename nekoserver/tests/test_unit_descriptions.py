"""Every systemd unit Description NekoServer writes is a file format, not prose: setup, the
upgrade, its way back to an older release and the uninstaller recognise NekoServer's own
units by it (neko_common.OWN_UNIT_DESCRIPTION and MANAGED_UNIT, modules/_schedules.retire,
upgrade.nekoservers, and the exact Descriptions some steps look for). A unit whose
Description changed is no longer recognised by another release: setup refuses it as
"Unmanaged", the upgrade and the uninstaller leave it behind. These tests pin each one.

A new unit adds its Description here. An existing one is never reworded or translated."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import neko_common  # noqa: E402
from modules import photo_backup, server_os  # noqa: E402

# Every Description in the units tests/golden holds (as setup renders them).
RENDERED = frozenset(
    {
        'NekoServer LAN HTTPS gateway',
        'NekoServer add %i (from the dashboard)',
        'NekoServer add-only USB backup of photos and Nextcloud files',
        'NekoServer answer %i to the new recommended download sources',
        'NekoServer availability heartbeat schedule',
        'NekoServer background health notifications',
        "NekoServer bring films and shows found in Jellyfin's search into its libraries",
        'NekoServer bring the apps back when a drive returns',
        'NekoServer change your drives (from the dashboard)',
        'NekoServer change your media folders (from the dashboard)',
        'NekoServer change who can see the dashboard (from the dashboard)',
        'NekoServer check that names on the internet can be looked up',
        'NekoServer check the drives on the network storage box',
        'NekoServer check the drives on the network storage box every minute',
        'NekoServer check the name lookup every 10 minutes',
        'NekoServer daily check for app updates',
        'NekoServer daily look at the system updates waiting',
        'NekoServer dashboard collection',
        'NekoServer fan, light and app control',
        'NekoServer finish an interrupted upgrade',
        'NekoServer delete for good what was deleted on the Drives page',
        'NekoServer finish or undo a drives change a power cut stopped',
        'NekoServer look every hour for deleted files whose time has come',
        'NekoServer finish removing an app a power cut stopped',
        'NekoServer give streaming in Jellyfin its TMDB key',
        'NekoServer host and user snapshot',
        'NekoServer hourly retry of an unfinished monthly update',
        'NekoServer independent availability heartbeat',
        'NekoServer install the system updates (%i)',
        'NekoServer lighting (OpenRGB server)',
        "NekoServer lighting link (passes the control service's requests to OpenRGB)",
        'NekoServer lighting link (the socket only the control service may use)',
        'NekoServer local dashboard',
        'NekoServer local dashboard port',
        "NekoServer look for new episodes found in Jellyfin's search",
        'NekoServer media application snapshot',
        'NekoServer subtitles: stops Bazarr when an older release is put back',
        'NekoServer monthly check of every backup copy, snapshot and restore test',
        'NekoServer monthly night maintenance',
        'NekoServer nightly host and user snapshot',
        'NekoServer nightly media application snapshot',
        'NekoServer nightly music backup',
        'NekoServer periodic dashboard collection',
        'NekoServer phone alerts test message',
        'NekoServer read-only media health audit',
        'NekoServer recover Samba after interrupted snapshot',
        'NekoServer recover interrupted monthly maintenance',
        'NekoServer repair the name lookup after a power cut',
        'NekoServer restart applications after interrupted snapshot',
        'NekoServer restore from a backup (from the dashboard)',
        'NekoServer retry an unfinished monthly update',
        'NekoServer scheduled health notifications',
        'NekoServer scheduled media audit',
        'NekoServer send new downloads to the extra room when a drive is full',
        'NekoServer set up downloads through a VPN',
        'NekoServer update %i now',
        'NekoServer upgrade to %i',
        'NekoServer verified media HDD standby policy',
        'NekoServer versioned music backup',
        "NekoServer watch for films and shows found in Jellyfin's search",
        'NekoServer weekly USB backup schedule',
        'NekoServer weekly app update night',
        'NekoServer weekly protected app updates',
        'nekoserver-immich-db-backup',
        'nekoserver-immich-db-backup timer',
        'nekoserver-immich-resume',
        'nekoserver-nextcloud-resume',
        'nekoserver-photo-preservation',
        'nekoserver-photo-preservation timer',
    }
)
# Every Description written as text in the product's code (Python and the runtime),
# up to its first placeholder or line end: units not rendered in tests/golden included.
IN_THE_CODE = frozenset(
    {
        'NekoServer ',
        'NekoServer Family Nest (%i)',
        'NekoServer Family Nest backups and maintenance that are due',
        'NekoServer Family Nest slots',
        'NekoServer LAN HTTPS gateway',
        'NekoServer add %i (from the dashboard)',
        'NekoServer add-only USB backup of photos and Nextcloud files',
        'NekoServer answer %i to the new recommended download sources',
        'NekoServer availability heartbeat schedule',
        'NekoServer backup cards',
        'NekoServer bring films and shows found in Jellyfin',
        'NekoServer bring the apps back when a drive returns',
        'NekoServer change your drives (from the dashboard)',
        'NekoServer change your media folders (from the dashboard)',
        'NekoServer change who can see the dashboard (from the dashboard)',
        'NekoServer check that names on the internet can be looked up',
        'NekoServer check the drives',
        'NekoServer check the name lookup every 10 minutes',
        'NekoServer daily check for app updates',
        'NekoServer daily look at the system updates waiting',
        'NekoServer dashboard collection',
        'NekoServer fan, light and app control',
        'NekoServer favourite shows keep coming',
        'NekoServer finish an interrupted upgrade',
        'NekoServer delete for good what was deleted on the Drives page',
        'NekoServer finish or undo a drives change a power cut stopped',
        'NekoServer look every hour for deleted files whose time has come',
        'NekoServer finish removing an app a power cut stopped',
        'NekoServer follows this server to a new address on the home network',
        'NekoServer give streaming in Jellyfin its TMDB key',
        'NekoServer host and user snapshot',
        'NekoServer hourly retry of an unfinished monthly update',
        'NekoServer independent availability heartbeat',
        'NekoServer install the system updates (%i)',
        'NekoServer lighting (OpenRGB server)',
        'NekoServer lighting link (passes the control service',
        'NekoServer lighting link (the socket only the control service may use)',
        'NekoServer local dashboard',
        'NekoServer local dashboard port',
        'NekoServer look for new episodes found in Jellyfin',
        'NekoServer media application snapshot',
        'NekoServer monthly night maintenance',
        'NekoServer monthly update, tried again the next night',
        'NekoServer periodic dashboard collection',
        'NekoServer read-only media health audit',
        'NekoServer recover Samba after interrupted snapshot',
        'NekoServer recover interrupted monthly maintenance',
        'NekoServer repair the name lookup after a power cut',
        'NekoServer restart applications after interrupted snapshot',
        'NekoServer restore from a backup (from the dashboard)',
        'NekoServer retry an unfinished monthly update',
        'NekoServer scheduled health notifications',
        'NekoServer scheduled media audit',
        'NekoServer send new downloads to the extra room when a drive is full',
        'NekoServer set up downloads through a VPN',
        'NekoServer signs this PC',
        'NekoServer start a mirror that lost a disk on the disk left',
        'NekoServer upgrade to %i',
        'NekoServer versioned music backup',
        'NekoServer wait for the disks of a mirror before starting it ',
        'NekoServer watch for films and shows found in Jellyfin',
        'NekoServer weekly USB backup schedule',
        'NekoServer weekly app update night',
        'NekoServer: restart Immich after an interrupted manual snapshot',
        'Weekly NekoServer photo backup',
    }
)
DESCRIPTION_IN_CODE = re.compile(r'Description=([^\\\'"{\n]*)')


def rendered():
    found = set()
    for path in (ROOT / 'tests/golden').rglob('*'):
        if path.is_file():
            found |= {
                line.removeprefix('Description=')
                for line in path.read_text(errors='replace').splitlines()
                if line.startswith('Description=')
            }
    return found


def in_the_code():
    sources = [*ROOT.glob('*.py'), *(ROOT / 'modules').glob('*.py'), *(ROOT / 'runtime/src').rglob('*.rs')]
    return {found for path in sources for found in DESCRIPTION_IN_CODE.findall(path.read_text()) if found}


class UnitDescriptionTests(unittest.TestCase):
    def test_every_rendered_description_is_pinned(self):
        self.assertEqual(rendered(), RENDERED)

    def test_every_description_in_the_code_is_pinned(self):
        self.assertEqual(in_the_code(), IN_THE_CODE)

    def test_each_rendered_unit_is_recognised_as_nekoservers(self):
        """NekoServer's own start, or the unit's own name (the photo jobs' units)."""
        for description in RENDERED:
            with self.subTest(description=description):
                own = ('Description=' + description).startswith(neko_common.OWN_UNIT_DESCRIPTION)
                self.assertTrue(own or re.fullmatch(r'nekoserver-[a-z-]+( timer)?', description))

    def test_the_markers_keep_their_bytes(self):
        self.assertEqual(neko_common.MANAGED_UNIT, '[Unit]\nDescription=NekoServer ')
        self.assertEqual(server_os.NAS_WATCH_OWNED, '[Unit]\nDescription=NekoServer check the drives')
        self.assertEqual(server_os.HDD_DESCRIPTION, 'NekoServer verified media HDD standby policy')
        self.assertEqual(photo_backup.OLD_TIMER_UNIT, '[Unit]\nDescription=Weekly NekoServer photo backup\n')


if __name__ == '__main__':
    unittest.main()
