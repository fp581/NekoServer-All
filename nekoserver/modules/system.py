"""Host inventory and prerequisites, and SELinux's rules for NekoServer where SELinux is on."""

from translatable import filled, technical
import os
import platform
import shutil
import subprocess

import host
import selinux_policy
from neko_common import host_timezone, local_timezone

DEPENDENCIES = []
DESCRIPTION = "Inspect distribution, hardware and basic prerequisites; add SELinux's rules where it is on"


def timezone_note(config):
    if config.get('timezone', 'auto') == 'auto' and local_timezone() is None:
        return (
            'Timezone: this PC\'s timezone could not be read, so backups and updates run at UTC times '
            '(set "timezone" in my-config.json, e.g. "Europe/London", to change that)'
        )
    return f'Timezone for backups and updates: {host_timezone(config)}'


def run(context):
    os_release = host.os_release()
    context.log(f"OS: {os_release.get('PRETTY_NAME', platform.system())}; kernel: {platform.release()}")
    context.log(f"Architecture: {platform.machine()}; available CPUs: {os.cpu_count()}")
    for cmd in context.config.get('required_commands', []):
        if not shutil.which(cmd):
            raise RuntimeError(f"Missing required command: {cmd}")
    if shutil.which('lspci'):
        p = subprocess.run(['lspci'], capture_output=True, text=True, timeout=15, check=False)
        for line in p.stdout.splitlines():
            if any(w in line.lower() for w in ('vga compatible', 'display controller', '3d controller')):
                context.log(f"GPU: {line}")
    else:
        context.log('GPU inspection skipped: lspci not installed')
    context.log(timezone_note(context.config))
    # Before any NekoServer service starts: the drives step (storage), which every other
    # step needs, needs this one.
    if context.apply:
        selinux_policy.setup(context.config, getattr(context, 'plan', ()), context.log)
    elif selinux_policy.enabled():
        context.log(
            filled(
                "SELinux is {mode}: setup adds NekoServer's rules to it when it runs.",
                mode=technical(selinux_policy.mode()),
            )
        )
    context.log('System check complete.')
