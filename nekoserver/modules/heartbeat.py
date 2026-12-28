"""Configure an OS-local Rust heartbeat to an independently hosted monitor."""

import guided_setup
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import native_runtime
import outside_request
from neko_common import (
    NEEDS_CURL,
    NEEDS_ROOT,
    SERVICE_SANDBOX,
    SHARED,
    VERSION,
    atomic_json,
    safe_path,
    check_units,
    write_units,
)
from translatable import counted, filled, technical

DEPENDENCIES = ['system', 'recovery']
DESCRIPTION = 'Let an outside service warn you when this server goes offline'
PRIVATE = SHARED['private_settings']['heartbeat']


def endpoint(value):
    if not isinstance(value, str):
        return False
    match = re.fullmatch(r'https://[A-Za-z0-9][A-Za-z0-9.-]*(?::(\d{1,5}))?/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*', value)
    return bool(
        match
        and len(value) <= 2048
        and value.rsplit('/', 1)[-1] not in ('start', 'fail')
        and (match[1] is None or 0 < int(match[1]) <= 65535)
    )


def interval(config):
    opts = config.get('heartbeat', {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"heartbeat" in my-config.json must be a group of settings, {...}. Setup stops until it is fixed.'
        )
    value = opts.get('interval_seconds', 300)
    if type(value) is not int or not 60 <= value <= 3600:
        raise RuntimeError(
            '"interval_seconds" under "heartbeat" in my-config.json must be a whole number from 60 to 3600. Setup stops until '
            'it is fixed.'
        )
    return value


TIME_UNITS = {
    'hour': {'one': '{count} hour', 'other': '{count} hours'},
    'minute': {'one': '{count} minute', 'other': '{count} minutes'},
    'second': {'one': '{count} second', 'other': '{count} seconds'},
}


def plain_time(seconds):
    """A number of seconds as a person sets it at the monitor: "5 minutes", "90 seconds"."""
    if seconds % 3600 == 0:
        number, unit = seconds // 3600, 'hour'
    elif seconds % 60 == 0:
        number, unit = seconds // 60, 'minute'
    else:
        number, unit = seconds, 'second'
    return counted(number, TIME_UNITS[unit])


def schedule(config):
    """What to set at the outside monitor so it agrees with this server's check-ins.

    The period is the timer's own (OnUnitInactiveSec in definitions, from
    heartbeat.interval_seconds; five minutes unless changed). The grace time is twice
    the period: one check-in may fail and the next one follows a period and up to 40
    seconds later (the job's time limit), so a single lost check-in raises no warning.
    The monitor warns about period + grace after the last check-in it got.

    Returns {'interval_seconds', 'grace_seconds', 'interval_words', 'grace_words',
             'warns_after_seconds', 'warns_after_words'}.
    """
    period = interval(config)
    grace = 2 * period
    return {
        'interval_seconds': period,
        'grace_seconds': grace,
        'interval_words': plain_time(period),
        'grace_words': plain_time(grace),
        'warns_after_seconds': period + grace,
        'warns_after_words': plain_time(period + grace),
    }


def send_test_checkin(address, opener=None):
    """Send one check-in to the monitor's ping address, as the scheduled job does, and
    say what the monitor answered.

    Returns {'address': 'ok' | 'invalid',
             'server': 'accepted' | 'wrong_address' | 'busy' | 'server_error' | 'rejected'
                       | 'timed_out' | 'unreachable' | 'untrusted' | 'redirected' | 'not_sent',
             'http_status': the answer's number, or None when there was no answer,
             'timing': 'not_tested',
             'warning': 'not_tested'}
    "accepted" means the monitor took one check-in. Whether its period and grace time
    are set as schedule() says, and whether its warning reaches the person, are theirs
    to look at and are kept apart (outside_request.observed).
    The address is in no log, no command line and not in the result.
    """
    result = {
        'address': 'ok' if endpoint(address) else 'invalid',
        'server': outside_request.NOT_SENT,
        'http_status': None,
        'timing': outside_request.NOT_TESTED,
        'warning': outside_request.NOT_TESTED,
    }
    if result['address'] != 'ok':
        return result
    happened, status = outside_request.send(address, 'GET', None, None, opener)
    word = outside_request.kind(happened, status)
    result.update(server='rejected' if word == outside_request.REFUSED else word, http_status=status)
    return result


def set_up_later():
    """The step's result when the person chooses "Set up outage warnings later": it stays
    on the list of things still to do, nothing is installed and nothing is claimed."""
    return {
        'status': 'needs_setup',
        'reason': 'Outage warnings are not set up yet. Everything else works without them. '
        'Run setup again when you want them.',
    }


FORM_TITLE = 'Warn me if the server stops checking in'
# The form's skip button, and its note, which names it.
LATER_LABEL = 'Set up outage warnings later'
LATER = 'Leave the address empty, or select Set up outage warnings later, to do this another time. Nothing else waits for it.'
ADDRESS_HINT = (
    'That is not a check-in address. It starts with https:// and looks like https://hc-ping.com/1a2b3c4d-... '
    "Copy the Ping URL from the check's details, not the web page's address."
)


def form_lines(config):
    """What to do at the monitoring service, said with the form."""
    timing = schedule(config)
    return [
        '1. Open an account at a check-in service outside your home, such as Healthchecks.io (free).',
        f"2. Add a check there. Period: {timing['interval_words']}. Grace time: {timing['grace_words']}. This server "
        f"checks in every {timing['interval_words']}; the service warns you when no check-in came for about "
        f"{timing['warns_after_words']}.",
        '3. Tell the service how to reach you (email, or its phone app). NekoServer cannot do that for you.',
        "4. Copy the check's Ping URL and put it in the box here.",
        'Setup then sends one test check-in.',
    ]


def monitor_form(context, ask=None):
    """The check-in address of the outside monitor, on one page with the steps: the
    address, or '' when it is left for later. Typed hidden and in no log."""
    import getpass
    import setup_progress

    ask = ask or getpass.getpass
    lines = form_lines(context.config)
    for line in lines:
        print(line)
    rows = [{'key': 'address', 'label': 'Check-in address (the Ping URL of your check)', 'secret': True}]
    with setup_progress.page(
        'fields', {'address': ''}, what=FORM_TITLE, rows=rows, lines=lines, note=LATER, skip_label=LATER_LABEL
    ):
        for _ in range(3):
            try:
                address = setup_progress.page_field(
                    'address', ask, 'The check-in address (hidden; Enter alone sets this up later): '
                )
            except EOFError:
                return ''
            address = address.strip().rstrip('/')
            if not address or endpoint(address):
                return address
            print(ADDRESS_HINT)
    return ''


# What each answer of the monitor means, in the person's words (send_test_checkin).
TEST_SAID = {
    'accepted': 'The outside service accepted a check-in. Open the check on its website and look for it in its log. '
    'Whether its warning reaches you is not tested yet: switch this server off for a while, or use the '
    "service's own test, to see it.",
    'wrong_address': "The outside service has no check at this address (it answered \"not found\"). Copy the Ping URL from "
    "the check's details again (not the web page's address), then enter it again.",
    'rejected': 'The outside service refused the check-in. Retry this step in a few minutes. If it keeps happening, look at '
    "the check's settings on its website.",
    'busy': 'The outside service is busy now. Your address is fine. Retry this step in a few minutes.',
    'server_error': 'The outside service has a problem now: it answered with an error. Your address is fine. Retry this step later.',
    'redirected': 'This address leads to another address, and NekoServer does not follow it. Use the Ping URL itself.',
    'timed_out': 'The outside service did not answer in time. Check that this server is connected to the internet, then retry this '
    'step.',
    'unreachable': 'NekoServer could not reach the outside service. Check that this server is connected to the internet, then retry '
    'this step.',
    'untrusted': "The outside service's security certificate could not be checked, so nothing was sent.",
    'not_sent': 'No test check-in was sent: the address is not one NekoServer can send to.',
}


def test_checkin(context, address):
    """One test check-in sent to the address just saved. None when the monitor took it
    (said with what that does and does not show); a needs_setup result with the reason
    when it did not."""
    result = send_test_checkin(address)
    said = TEST_SAID.get(result['server'], TEST_SAID['not_sent'])
    context.log('Outage warnings test: ' + said)
    outside_request.mark_tested(safe_path(PRIVATE), result['server'])
    if result['server'] == 'accepted':
        return None
    return {
        'status': 'needs_setup',
        'reason': filled('The check-in address is saved, but no test check-in got through. {why}', why=said),
    }


def definitions(config, binary, private):
    return {
        'nekoserver-heartbeat.service': (
            '[Unit]\nDescription=NekoServer independent availability heartbeat\nAfter=network-online.target\n'
            # A user of its own (it only sends one HTTPS request): systemd hands it a copy of
            # the root-only settings file (LoadCredential), which the runtime reads.
            '[Service]\nType=oneshot\nDynamicUser=yes\nUMask=0077\n'
            'RuntimeDirectory=nekoserver-heartbeat\nRuntimeDirectoryMode=0755\nRuntimeDirectoryPreserve=yes\n'
            f'LoadCredential=config:{private}\n'
            f'ExecStart={binary} heartbeat --config {private}\n'
            'TimeoutStartSec=40\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\n'
            'PrivateDevices=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\n'
            'RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX\nCapabilityBoundingSet=\n'
            + SERVICE_SANDBOX
            + 'InaccessiblePaths=-/run/docker.sock -/var/run/docker.sock\n'
        ),
        'nekoserver-heartbeat.timer': (
            '[Unit]\nDescription=NekoServer availability heartbeat schedule\n'
            f'[Timer]\nOnBootSec=90s\nOnUnitInactiveSec={interval(config)}s\nAccuracySec=1s\n'
            '[Install]\nWantedBy=timers.target\n'
        ),
    }


def saved_endpoint(private):
    """The ping URL set up before ('' when none), from its root-only file."""
    if not private.exists():
        return ''
    if private.stat().st_uid != 0 or private.stat().st_mode & 0o077:
        raise RuntimeError(
            filled(
                'The file with your check-in address, {file}, can be read or changed by other accounts, so this part of setup stops here. '
                'Close it with  sudo chown root:root {file} && sudo chmod 600 {file} , then run setup again.',
                file=technical(str(private)),
            )
        )
    return json.loads(private.read_text()).get('endpoint', '')


OUTAGE_LEFT_OUT = 'Outage warnings: not set up, as you chose.'


def run(context):
    interval(context.config)
    if not context.apply:
        context.log('This run only looked: outage warnings were not changed.')
        return
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    from modules._schedules import installed, switched_off

    # Skipping at the question saves "wanted": false too: only a monitor that was set up
    # has an outside check to pause, and a server that never had one must not be asked to.
    was_set_up = installed('nekoserver-heartbeat')
    if switched_off(context.config, 'heartbeat', 'nekoserver-heartbeat', context.log):
        context.log(
            'Outage warnings: off, as you chose. This server no longer checks in, so pause or delete its check at the outside '
            'service too. Otherwise that service warns you of an outage.'
            if was_set_up
            else OUTAGE_LEFT_OUT
        )
        return
    private = safe_path(PRIVATE)
    address = saved_endpoint(private)
    if (
        not address
        and guided_setup.wanted(
            context,
            'heartbeat',
            'Outage warnings when this server goes offline',
            [
                'An outside service (such as Healthchecks.io) can email you when this server stops checking in, for example '
                'after a power cut.',
                'You need a free account there. Most people leave this out.',
            ],
        )
        is False
    ):
        context.log(OUTAGE_LEFT_OUT)
        return
    address = asked_if_needed(context, private, address)
    if not address:
        return set_up_later()
    # An address just typed in, one saved at a run whose test was not taken, and one that
    # changed since are tried for real (install keeps the record only for the same
    # address): a retry never passes without a check-in the monitor took. The test goes to
    # this step's own address, the one just saved.
    install_result = install(context, address)
    if install_result:
        return install_result
    return test_checkin(context, address) if outside_request.untested(private) else None


def asked_if_needed(context, private, address):
    """The check-in address to use: the saved one, or the form when there is none or the
    monitor had no check at the saved one (only a wrong address is asked again)."""
    wrong = bool(address) and outside_request.wrong_address(private)
    if (wrong or not address) and sys.stdin.isatty():
        if wrong:
            context.log(
                'Outage warnings: the outside service has no check at the saved address, so setup asks for it again.'
            )
        return monitor_form(context)
    return address


def install(context, address):
    """Save the ping address (root-only) and start the check-in timer. For a caller that
    has the address already (the setup window's outage form): nothing is asked."""
    private = safe_path(PRIVATE)
    if not endpoint(address):
        raise RuntimeError(
            'The check-in address is not one NekoServer can use, so outage warnings are not set up. Run setup again and enter '
            'the Ping URL again.'
        )
    if not shutil.which('curl'):
        raise RuntimeError(NEEDS_CURL)
    project = Path(__file__).resolve().parents[1]
    binary = native_runtime.deploy(
        project, context.config, Path('/usr/local/lib/nekoserver-heartbeat') / ('v' + VERSION), any_user=True
    )
    units = definitions(context.config, binary, private)
    check_units(units, 'outage warnings')
    atomic_json(private, {'endpoint': address, **outside_request.kept_test(private, endpoint=address)})
    write_units(units)
    for args in (['systemctl', 'daemon-reload'], ['systemctl', 'enable', '--now', 'nekoserver-heartbeat.timer']):
        subprocess.run(args, check=True, capture_output=True, timeout=30)
    context.log(
        'Outage warnings are on: this server checks in with the outside service. How that service reaches you is set in your '
        'account there.'
    )
