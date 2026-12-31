#!/bin/bash
# 500,000 files, with 8 GB and with 2 GB of memory allowed (imitated by a limit without swap).
set -uo pipefail
. "$(dirname "$0")/common.sh"
W=$(mktemp -d /var/tmp/memory.XXXX); cd "$W" || exit 1
python3 - <<'PY'
import os
for folder in range(500):
    os.makedirs(f'files/{folder:03}')
    for n in range(1000):
        with open(f'files/{folder:03}/IMG_{n:04}.jpg', 'wb') as f:
            f.write(os.urandom(1200))
PY
echo "files: $(find files -type f | wc -l)"
run() { # <name> <memory> <restic arguments>
  local s e code; s=$(date +%s)
  sudo systemd-run --quiet --scope --uid="$(id -u)" -p "MemoryMax=$2" -p MemorySwapMax=0 env RESTIC_PASSWORD="$SERVER" RESTIC_FROM_PASSWORD="$SERVER" \
    /usr/bin/time -o t -f '%M KB at most' "$R" --no-cache "${@:3}" >out 2>&1; code=$?
  e=$(date +%s); say "$1, $2 allowed: exit $code, $((e - s)) s, $(tail -1 t)"; [ $code = 0 ] || tail -3 out
}
for memory in 8G 2G 1G; do
  rm -rf r usb; as "$SERVER" init -r r >/dev/null
  RESTIC_FROM_PASSWORD=$SERVER as "$SERVER" init -r usb --from-repo r --copy-chunker-params >/dev/null
  run "first backup" $memory -r r backup files
  touch files/001/IMG_0001.jpg
  run "next backup" $memory -r r backup files
  run "copy to the USB drive's" $memory -r usb copy --from-repo r
  run "check --read-data" $memory -r r check --read-data
  run "list" $memory -r r ls latest
  run "forget and prune" $memory -r r forget --keep-last 1 --prune
  rm -rf back; run "restore" $memory -r r restore latest --target back
done
