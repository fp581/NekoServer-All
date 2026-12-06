#!/bin/bash
# Family Nest with the real tools (runtime/src/nest/tests_real.rs): restic, rest-server in
# append-only mode, and slots made the way a host makes them (a disk image with ext4 in
# it, mounted through a loop device). Acceptance tests 1 (on one computer), 3 and 4; with
# NEST_LONG=1 also test 2, the interrupted upload (about 15 minutes).
# Needs root, restic, rest-server, htpasswd (apache2-utils), mkfs.ext4, losetup and about
# 4 GB free under BASE. Run it from anywhere:
#   sudo bash nekoserver/tests/nest-real-tests.sh
# RESTIC, REST_SERVER and HTPASSWD name the programs when they are not on the PATH;
# BIN is a test binary built already (cargo test --no-run, as an ordinary user).
set -u
cd "$(dirname "$0")/../runtime" || exit 2
[[ "$(id -u)" = 0 ]] || {
  echo 'Run it as root: it makes and mounts disk images.' >&2
  exit 2
}
BIN=${BIN:-$(cargo test --no-run --color never 2>&1 | sed -n 's/^ *Executable unittests src\/main.rs (\(.*\))$/\1/p' | tail -1)}
[[ -x "$BIN" ]] || {
  echo 'The test binary was not built.' >&2
  exit 2
}
for tool in "${RESTIC:-restic}" "${REST_SERVER:-rest-server}" "${HTPASSWD:-htpasswd}" mkfs.ext4 losetup; do
  command -v "$tool" >/dev/null || {
    echo "$tool is not installed." >&2
    exit 2
  }
done
BASE=${BASE:-$(mktemp -d /var/tmp/neko-nest.XXXXXX)}
mkdir -p "$BASE"
cleanup() {
  for m in "$BASE"/*/mounts/* "$BASE"/*/host-media; do umount "$m" 2>/dev/null || umount -l "$m" 2>/dev/null; done
  rm -rf "$BASE"
}
trap cleanup EXIT

NEST_BASE="$BASE" NEST_RESTIC="$(command -v "${RESTIC:-restic}")" \
  NEST_REST_SERVER="$(command -v "${REST_SERVER:-rest-server}")" NEST_HTPASSWD="$(command -v "${HTPASSWD:-htpasswd}")" \
  NEST_LONG="${NEST_LONG:-0}" "$BIN" --ignored nest::tests_real --nocapture --test-threads 1 "$@" 2>&1 | tail -60
exit "${PIPESTATUS[0]}"
