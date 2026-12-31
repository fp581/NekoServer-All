#!/bin/bash
# A first copy cut off hard: how much of it the next run finds again.
set -uo pipefail
. "$(dirname "$0")/common.sh"
W=$(mktemp -d /var/tmp/cut.XXXX); cd "$W" || exit 1
mkdir photos; for n in $(seq 1 1500); do head -c 4000000 /dev/urandom >photos/$n.jpg; done
cut_after() { # <seconds>
  rm -rf r; as "$SERVER" init -r r >/dev/null
  RESTIC_PASSWORD=$SERVER "$R" --no-cache --limit-upload 6000 -r r backup photos >/dev/null 2>&1 &
  sleep "$1"; pkill -9 -f "limit-upload 6000"; wait
  say "cut after $1 s: $(du -sm r/data | cut -f1) MB written, $(find r/index -type f | wc -l) index files, $(snapshots_of r) backups"
  try "unlock" as "$SERVER" -r r unlock
  [ -n "${2:-}" ] && try "repair index first" as "$SERVER" -r r repair index
  say "the next run added $(as "$SERVER" -r r backup --json photos | jq 'select(.message_type=="summary").data_added / 1000000 | floor') MB of 6000"
  try "and it checks clean" as "$SERVER" -r r check --read-data
}
cut_after 120 repaired
