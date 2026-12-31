#!/bin/bash
# The password stretching restic chooses, on this processor and with a share of it only
# (imitated: a slow processor is not a fast one that pauses), and what each lock costs.
set -uo pipefail
. "$(dirname "$0")/common.sh"
W=$(mktemp -d /var/tmp/locks.XXXX); cd "$W" || exit 1
lscpu | grep -E 'Model name|MHz|^CPU\(s\)'
limited() { sudo systemd-run --quiet --scope --uid="$(id -u)" -p "CPUQuota=$1" "${@:2}"; }
export RESTIC_PASSWORD=$SERVER
for share in 400% 100% 50% 25% 10% 5%; do
  for n in 1 2 3; do
    rm -rf r; limited $share env RESTIC_PASSWORD=$SERVER $R --no-cache init -r r >/dev/null 2>&1
    s=$(date +%s%N); limited $share env RESTIC_PASSWORD=$SERVER $R --no-cache -r r key list >/dev/null 2>&1; e=$(date +%s%N)
    say "share $share: $(jq -c '{N,r,p}' r/keys/*) opened in $(((e - s) / 1000000)) ms"
  done
done
echo '== while four programs keep the processor busy'
for n in 1 2 3 4 5 6 7 8; do (timeout 60 sh -c 'while :; do :; done' &) ; done
for n in 1 2 3; do rm -rf r; $R --no-cache init -r r >/dev/null; say "busy: $(jq -c '{N,r,p}' r/keys/*)"; done
sleep 55
echo '== memory of one opening, and more locks'
/usr/bin/time -f 'RESULT opening takes %M KB' $R --no-cache -r r key list >/dev/null
for n in 2 3 4 5 6 7 8; do
  printf 'word number %s\n' "$n" | $R --no-cache -r r key add >/dev/null
  s=$(date +%s%N); RESTIC_PASSWORD='not one of them' $R --no-cache -r r key list >/dev/null 2>&1; code=$?; e=$(date +%s%N)
  say "$n locks, a wrong password is refused (exit $code) in $(((e - s) / 1000000)) ms"
done
