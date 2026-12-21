"""The marks by which NekoServer knows the configuration files it wrote (a comment at their
start, the lines around its own part of /etc/fstab, a desktop entry's key) are a format
read by every release's setup, upgrade and uninstaller, not prose: reworded, a file
NekoServer wrote would be kept as "yours", refused by setup, or left by the uninstaller.
These tests pin their bytes; they are never reworded or translated."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import custom_indexers  # noqa: E402
import existing_media  # noqa: E402
import host  # noqa: E402
import neko_common  # noqa: E402
import recovery_wizard  # noqa: E402
import uninstaller  # noqa: E402
from modules import dashboard, network_storage, samba, storage  # noqa: E402


class OwnershipMarkTests(unittest.TestCase):
    def test_the_marks_keep_their_bytes(self):
        self.assertEqual(neko_common.OWN_FILE_MARK, '# Managed by NekoServer')
        self.assertEqual(samba.MANAGED_HEADER, '# Managed by NekoServer')
        self.assertEqual(uninstaller.MANAGED, '# Managed by NekoServer')
        self.assertEqual(uninstaller.OS_MARKER, '# Managed by NekoServer server_os')
        self.assertEqual(uninstaller.SHORTCUT_MARK, b'NekoServer')
        self.assertEqual(host.Repository.MARKER, '# Managed by NekoServer\n')
        self.assertEqual(
            host.OUR_POLICY, '#!/bin/sh\n# NekoServer: no service starts while packages install.\nexit 101\n'
        )
        self.assertEqual(dashboard.MANAGED, 'X-NekoServer-Managed=true')
        self.assertTrue(network_storage.RULE.startswith('# NekoServer: disks on a NAS (iSCSI) wait for it'))
        self.assertEqual(
            storage.INSTALL_BEGIN,
            '# NekoServer: apps installed on another drive (written by setup from my-config.json)',
        )
        self.assertEqual(storage.INSTALL_END, '# NekoServer: end of apps installed on another drive')
        self.assertEqual(
            existing_media.BEGIN, '# NekoServer: existing media used where it is (written by setup from my-config.json)'
        )
        self.assertEqual(existing_media.END, '# NekoServer: end of existing media')
        self.assertEqual(
            custom_indexers.MARK,
            '# Installed by NekoServer (custom_indexers.py); setup replaces this file, edits are lost.\n',
        )

    def test_the_backup_ledgers_reason_for_a_copy_accepted_as_lost_keeps_its_bytes(self):
        """Written into the ledgers on the backup drives and read back by every release."""
        damaged = recovery_wizard.LOST_DAMAGED.format(aside='20261201T010203Z') + recovery_wizard.ACCEPTED
        self.assertEqual(
            damaged, 'damaged; kept in neko-damaged/20261201T010203Z, accepted as lost in the recovery menu'
        )
        self.assertEqual(
            recovery_wizard.LOST_MISSING + recovery_wizard.ACCEPTED, 'missing, accepted as lost in the recovery menu'
        )
        # A reason as 2.0.0-rc.14 and earlier wrote it is read back.
        self.assertIn(
            '/srv/usb/neko-damaged/20261201T010203Z/photos/a.jpg',
            recovery_wizard.lost_note('/srv/usb', 'photos/a.jpg', damaged),
        )
        self.assertEqual(
            recovery_wizard.lost_note('/srv/usb', 'photos/a.jpg', 'missing, accepted as lost in the recovery menu'),
            'it was already missing',
        )


if __name__ == '__main__':
    unittest.main()
