#!/usr/bin/env python3
"""Check an app snapshot, or restore it into a NEW folder of its own.

This tool never starts an app and never writes where your apps keep their files now.
"""

import sys

import snapshot_restore

if __name__ == '__main__':
    sys.exit(snapshot_restore.main(snapshot_restore.APPS, __doc__))
