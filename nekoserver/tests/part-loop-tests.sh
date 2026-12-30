#!/bin/bash
# Deleting one app's files on a drive, on real filesystems (tests/loop_part_jobs.py): there, back and
# gone on ext4, XFS and Btrfs, and what must stop it. Needs root, losetup, mkfs.ext4, mkfs.xfs and
# btrfs-progs, and about 300 MB of free space (sparse files). It touches only loop devices it makes
# itself, in a temporary folder:
#   sudo bash tests/part-loop-tests.sh
set -u
cd "$(dirname "$0")/.." || exit 2
[[ "$(id -u)" = 0 ]] || {
  echo 'Run it as root: it makes loop devices and mounts them.' >&2
  exit 2
}
NEKOSERVER_STORAGE_TEST=1 exec python3 -m unittest -v tests.loop_part_jobs
