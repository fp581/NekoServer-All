"""This server's keys to the encrypted backups lie in a folder of their own, /etc/nekoserver-keys,
and no backup copies it: a key must never lie beside the lock it opens. The runtime also refuses
the folder when a person adds it to a backup by hand (host_snapshot.rs NEVER_KEPT, its own test)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

import uninstaller
from modules import host_backup

ROOT = Path(__file__).resolve().parents[1]
KEYS = Path('/etc/nekoserver-keys')
# Where the folder may be named, and why.
NAMED_IN = {
    'runtime/src/backup_keys/command.rs',  # the key keeper's own
    'runtime/src/backup_keys/keeper.rs',
    'runtime/src/backup_keys/mod.rs',
    'runtime/src/backup_keys/record.rs',
    'runtime/src/host_snapshot.rs',  # refuses to copy it
    'uninstaller.py',  # removes it
}


class KeysKeptApartTests(unittest.TestCase):
    def test_the_server_settings_backup_does_not_list_the_folder(self):
        for path in map(Path, (*host_backup.HOST_DIRS, *host_backup.HOST_FILES)):
            self.assertFalse(KEYS == path or path in KEYS.parents or KEYS in path.parents, path)

    def test_nothing_but_the_key_keeper_knows_the_folder(self):
        sources = [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py'), *ROOT.glob('runtime/src/**/*.rs')]
        named = {str(p.relative_to(ROOT)) for p in sources if re.search('nekoserver-keys', p.read_text('utf-8'))}
        self.assertEqual(named, NAMED_IN)

    def test_removing_nekoserver_removes_the_keys(self):
        self.assertIn(str(KEYS), uninstaller.SYSTEM_PATHS)


if __name__ == '__main__':
    unittest.main()
