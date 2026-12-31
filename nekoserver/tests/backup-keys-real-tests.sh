#!/bin/bash
# The keys of the encrypted backups with the real restic (runtime/src/backup_keys/tests_real.rs):
# any password opens what it locks, a change cut off anywhere leaves a password that works,
# damaged keys are repaired, and no secret is left on a command line or in a file.
# Needs restic (0.18 or newer) and about 100 MB in the temporary folder; not root:
#   bash nekoserver/tests/backup-keys-real-tests.sh
# RESTIC names the program when it is not on the PATH; BIN is a test binary built already
# (cargo test --no-run).
set -u
cd "$(dirname "$0")/../runtime" || exit 2
BIN=${BIN:-$(cargo test --no-run --color never 2>&1 | sed -n 's/^ *Executable unittests src\/main.rs (\(.*\))$/\1/p' | tail -1)}
[[ -x "$BIN" ]] || {
  echo 'The test binary was not built.' >&2
  exit 2
}
KEYS_RESTIC=$(command -v "${RESTIC:-restic}") || {
  echo 'restic is not installed.' >&2
  exit 2
}
"$KEYS_RESTIC" version
export KEYS_RESTIC
# Three at once: with more, restic measures a busy processor and makes every lock again.
"$BIN" --ignored backup_keys::tests_real --test-threads 3 "$@"
