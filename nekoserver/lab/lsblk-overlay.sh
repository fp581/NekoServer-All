#!/bin/bash
# lsblk as 1.2.3 reads it, for an earlier release installed on a GitHub runner whose Linux
# runs from a copy-on-write overlay over its disk's partition (/dev/mapper/cow-root): the
# partition beneath it, showing the same filesystem, is left out of lsblk's JSON. Earlier
# releases took it for a copy of the drive left connected and stopped ("Two drives look
# the same"); 1.2.3 leaves it out itself (runtime/src/startup.rs, under_overlay).
# (.github/workflows/real-apps.yml, job real-setup: first on PATH until the upgrade.)
set -o pipefail
readonly REAL=/usr/bin/lsblk
for arg in "$@"; do
  if [[ "$arg" == -J ]]; then
    "$REAL" "$@" | jq -c '
      [.blockdevices[] | select(.type == "dm" and .uuid != null) | [.pkname, .uuid]] as $under
      | .blockdevices |= map(select([.kname, .uuid] as $me | $under | index([$me]) | not))'
    exit
  fi
done
exec "$REAL" "$@"
