#!/bin/bash
# Photos (random bytes, as compressed pictures are): first copy and the next one, with the
# processor's AES support, without it (imitated: Go's own switch), and with half a core.
set -uo pipefail
. "$(dirname "$0")/common.sh"
W=$(mktemp -d /var/tmp/speed.XXXX); cd "$W" || exit 1
df -h /var/tmp | tail -1; lscpu | grep 'Model name'
mkdir photos; for n in $(seq 1 1000); do head -c 4000000 /dev/urandom >photos/$n.jpg; done
OFF=cpu.aes=off,cpu.pclmulqdq=off,cpu.vaes=off,cpu.avx2=off,cpu.avx=off,cpu.sha=off,cpu.ssse3=off,cpu.sse41=off,cpu.avx512f=off
limited() { sudo systemd-run --quiet --scope --uid="$(id -u)" -p "CPUQuota=$1" -p MemoryMax=2G "${@:2}"; }
run() { # <name> <share> <GODEBUG> <restic arguments>
  sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
  local s e; s=$(date +%s%N)
  limited "$2" env "GODEBUG=$3" RESTIC_PASSWORD="$SERVER" /usr/bin/time -o t -f '%M KB, %U s of processor' "$R" --no-cache -r r "${@:4}" >out 2>&1 || { tail -3 out; say "$1 FAILED"; }
  e=$(date +%s%N); say "$1: $(((e - s) / 1000000)) ms for 4 GB = $((4000000 / ((e - s) / 1000000))) MB/s, $(cat t)"
}
for case in "whole processor|400%|" "whole, no AES|400%|$OFF" "one core|100%|" "one core, no AES|100%|$OFF" "half a core, no AES|50%|$OFF"; do
  IFS='|' read -r name share debug <<<"$case"
  rm -rf r; as "$SERVER" init -r r >/dev/null
  run "first copy, $name" "$share" "$debug" backup photos
  run "next night, $name" "$share" "$debug" backup photos
  run "check --read-data, $name" "$share" "$debug" check --read-data
done
