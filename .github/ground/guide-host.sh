#!/bin/bash
# Gives a fresh container of <image> the drives as block devices, and types the guide in it.
set -euo pipefail
cd /var/tmp/drives && gunzip -f ./*.gz
good=$(sudo losetup -fP --show good.img); damaged=$(sudo losetup -fP --show damaged.img)
docker run --rm --privileged -v /dev:/dev -v "$GITHUB_WORKSPACE/.github/ground/guide.sh:/guide.sh:ro" \
  -v /var/tmp/drives:/words:ro -e GOOD="${good}p1" -e DAMAGED="${damaged}p1" "$1" bash /guide.sh
