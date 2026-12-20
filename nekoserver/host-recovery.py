#!/usr/bin/env python3
"""Check a backup of this PC's system and user settings, or restore it into a NEW folder of its own.

This tool never starts an app and never writes to the settings your server uses now (system, users, shared folders).
"""

import sys

import snapshot_restore

if __name__ == '__main__':
    sys.exit(snapshot_restore.main(snapshot_restore.HOST, __doc__))
