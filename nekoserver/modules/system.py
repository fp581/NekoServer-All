"""Host inventory and prerequisites, and SELinux's rules for NekoServer where SELinux is on."""

from translatable import filled, technical
import os
import platform
import shutil
import subprocess

import account_store
import host
import selinux_policy
from neko_common import host_timezone, local_timezone

DEPENDENCIES = []
DESCRIPTION = "Look at this Linux and its hardware, and add NekoServer's rules where SELinux is on"


def timezone_note(config):
    if config.get('timezone', 'auto') == 'auto' and local_timezone() is None:
        return (
            "Time zone: setup could not read this server's time zone, so backups and updates run at UTC times. To change "
            'that, set "timezone" in my-config.json (such as "Europe/London") and run setup again.'
        )
    return f'Time zone for backups and updates: {host_timezone(config)}'


def run(context):
    os_release = host.os_release()
    context.log(f"Linux: {os_release.get('PRETTY_NAME', platform.system())} (kernel {platform.release()})")
    context.log(f"Processor: {platform.machine()}, {os.cpu_count()} threads")
    for cmd in context.config.get('required_commands', []):
        if not shutil.which(cmd):
            raise RuntimeError(
                f"The program {cmd}, which setup needs, is not installed. Install it with your Linux's package manager, "
                'then run setup again.'
            )
    if shutil.which('lspci'):
        p = subprocess.run(['lspci'], capture_output=True, text=True, timeout=15, check=False)
        for line in p.stdout.splitlines():
            if any(w in line.lower() for w in ('vga compatible', 'display controller', '3d controller')):
                context.log(f"Graphics: {line}")
    else:
        context.log('Graphics: not looked at, because the program lspci is not installed.')
    context.log(timezone_note(context.config))
    # Before any NekoServer service starts: the drives step (storage), which every other
    # step needs, needs this one.
    if context.apply:
        account_store.make_backup_key(context.log)
        selinux_policy.setup(context.config, getattr(context, 'plan', ()), context.log)
    elif selinux_policy.enabled():
        context.log(
            filled(
                "SELinux is {mode}: setup adds NekoServer's rules to it when it runs.",
                mode=technical(selinux_policy.mode()),
            )
        )
    context.log('System check complete.')
