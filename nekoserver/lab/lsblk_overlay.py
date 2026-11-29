#!/usr/bin/env python3
"""lsblk as 1.2.1 reads it, for an earlier release installed on a GitHub runner whose Linux
runs from a copy-on-write overlay over its disk's partition (/dev/mapper/cow-root): the
partition beneath it, showing the same filesystem, is left out of lsblk's JSON. Earlier
releases took it for a copy of the drive left connected and stopped ("Two drives look the
same"); 1.2.1 leaves it out itself (runtime/src/startup.rs, under_overlay).
(.github/workflows/real-apps.yml, job real-setup: put first on PATH until the upgrade.)"""

import json
import subprocess
import sys

REAL = '/usr/bin/lsblk'


def without_the_partitions_beneath(rows):
    overlays = [r for r in rows if r.get('type') == 'dm' and r.get('uuid')]
    under = {(r.get('pkname'), r.get('uuid')) for r in overlays}
    return [r for r in rows if (r.get('kname'), r.get('uuid')) not in under]


def main():
    answer = subprocess.run([REAL, *sys.argv[1:]], capture_output=True, text=True, check=False)
    text = answer.stdout
    if answer.returncode == 0 and '-J' in sys.argv[1:]:
        listed = json.loads(text)
        listed['blockdevices'] = without_the_partitions_beneath(listed.get('blockdevices', []))
        text = json.dumps(listed)
    sys.stdout.write(text)
    sys.stderr.write(answer.stderr)
    return answer.returncode


if __name__ == '__main__':
    sys.exit(main())
