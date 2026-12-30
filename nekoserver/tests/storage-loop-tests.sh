#!/bin/bash
# Storage from the dashboard (1.0.1) on loop devices: the one erase entry point
# (tests/loop_storage_jobs.py), and a new, empty drive looked at and prepared by setup
# (tests/loop_empty_drive.py). Loop devices are the only disks the tool sees and may write
# to while NEKOSERVER_STORAGE_TEST=1. Needs root, losetup, sfdisk, wipefs, mkfs.ext4 and
# about 1 GB of free space (sparse files); each other mkfs, mdadm, pvcreate and cryptsetup that is
# installed is tried too:
#   sudo bash tests/storage-loop-tests.sh
set -u
cd "$(dirname "$0")/.." || exit 2
[[ "$(id -u)" = 0 ]] || {
  echo 'Run it as root: it makes loop devices and erases them.' >&2
  exit 2
}
NEKOSERVER_STORAGE_TEST=1 exec python3 -m unittest -v tests.loop_storage_jobs tests.loop_empty_drive
