#!/bin/bash
# Storage from the dashboard on loop devices: the one erase entry point (tests/loop_storage_jobs.py),
# and a lost drive replaced with its photos brought back (tests/loop_lost_drive.py). Loop devices are
# the only disks the tool sees and may write to while NEKOSERVER_STORAGE_TEST=1. Needs root,
# losetup, sfdisk, wipefs, mkfs.ext4, the tools of XFS, Btrfs, exFAT and FAT, and about 2 GB of free
# space (sparse files):
#   sudo bash tests/storage-loop-tests.sh
set -u
cd "$(dirname "$0")/.." || exit 2
[[ "$(id -u)" = 0 ]] || {
  echo 'Run it as root: it makes loop devices and erases them.' >&2
  exit 2
}
NEKOSERVER_STORAGE_TEST=1 exec python3 -m unittest -v tests.loop_storage_jobs tests.loop_lost_drive
