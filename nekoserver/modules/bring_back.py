"""Bring the apps of a rebuilt server back from its backups, before they first start.

A step of its own that the app steps need (DEPENDENCIES of media, photos and nextcloud), so it
runs in every profile that installs apps; in a full setup the Family Nest's restore comes
before it. What it does is in bring_back.py."""

import bring_back

DEPENDENCIES = ['storage', 'recovery', 'account_credentials']  # the drives are open, the logins exist
DESCRIPTION = 'Bring your apps back from the backups of your old server, when there are any'


def run(ctx):
    return bring_back.run(ctx)
