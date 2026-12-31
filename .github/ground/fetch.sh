#!/bin/bash
# restic's official releases, each checked against its published checksum, as /opt/restic/<version>.
set -euo pipefail
sudo mkdir -p /opt/restic && sudo chown "$(id -u)" /opt/restic
cd "$(mktemp -d)"
for v in "$@"; do
  base=https://github.com/restic/restic/releases/download/v$v
  curl -sSfL --retry 5 --retry-all-errors -O "$base/restic_${v}_linux_amd64.bz2"
  curl -sSfL --retry 5 --retry-all-errors "$base/SHA256SUMS" | grep " restic_${v}_linux_amd64.bz2\$" | sha256sum -c -
  bunzip2 -c "restic_${v}_linux_amd64.bz2" >"/opt/restic/$v"
  chmod 755 "/opt/restic/$v"
  "/opt/restic/$v" version
done
