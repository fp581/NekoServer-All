"""Install Tailscale and guide browser authorization without storing auth secrets."""

import json
import os
import shutil
import subprocess
from urllib.parse import urlsplit

import guided_setup
import host

DEPENDENCIES = ['system']
DESCRIPTION = 'Install Tailscale; open browser authorization and verify the connection'


def run_cmd(args, timeout=240):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        last = next((line.strip() for line in reversed(result.stderr.splitlines()) if line.strip()), 'no reason given')
        raise RuntimeError(' '.join(args) + ' failed: ' + last[-300:])
    return result.stdout.strip()


def connected():
    try:
        result = subprocess.run(
            ['tailscale', 'status', '--json'], text=True, capture_output=True, timeout=20, check=False
        )
        return result.returncode == 0 and json.loads(result.stdout).get('BackendState') == 'Running'
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def login_url_in(output):
    """The sign-in link in Tailscale's JSON output, or '' when there is none.

    tailscale up --json prints consecutive JSON objects (AuthURL among them before
    login); tailscale status --json prints one object with the same AuthURL field.
    """
    remaining = output.strip()
    decoder = json.JSONDecoder()
    while remaining:
        try:
            value, end = decoder.raw_decode(remaining)
        except ValueError:
            break
        remaining = remaining[end:].lstrip()
        if not isinstance(value, dict):
            continue
        url = value.get('AuthURL', '')
        parsed = urlsplit(url) if isinstance(url, str) else None
        if (
            parsed
            and guided_setup.valid_url(url)
            and parsed.scheme == 'https'
            and parsed.hostname == 'login.tailscale.com'
            and parsed.port in (None, 443)
        ):
            return url
    return ''


# The setup window's page for the sign-in: everything on it, without the terminal.
SIGN_IN_PAGE = {
    'why': (
        'Tailscale lets your phone reach this server from anywhere, as if you were at home, without opening '
        'your home network to the internet. It is free for personal use.'
    ),
    'steps': [
        'Open the Tailscale sign-in link below and sign in, or create a free account. Use the account you '
        'will also use on your phone.',
        'Press "Connect" to add this server to your account.',
        'Keep it signed in: in the Tailscale admin console, under Machines, open this server\'s menu and choose '
        '"Disable key expiry". Otherwise it is signed out after 180 days.',
        'Come back here and press "Check again".',
    ],
    'missing': 'Setup could not get a sign-in link from Tailscale yet. Press "Not yet" to ask for a new one.',
}


def waiting_link():
    """The sign-in link Tailscale holds for a sign-in under way (its status), or ''."""
    try:
        status = subprocess.run(
            ['tailscale', 'status', '--json'], text=True, capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    return login_url_in(status.stdout)


def login_targets():
    # The link comes from Tailscale's control server, which can take a while on the
    # first contact (3 s was too short, and 15 s was once a second too short on the
    # test VM). Bound the wait; the daemon retains the approval flow after this CLI
    # exits, so when the CLI gave up first, its status still carries the link.
    # A link Tailscale already holds is used as it is: asked for again with `tailscale up`
    # on every "Not yet", the person waited up to 45 seconds each time with nothing on the
    # screen, and what they typed meanwhile was lost (1.1.0, seen in a first install).
    url = waiting_link()
    if not url:
        result = subprocess.run(
            ['tailscale', 'up', '--json', '--timeout=45s'], text=True, capture_output=True, timeout=60, check=False
        )
        url = login_url_in(result.stdout) or waiting_link()
    if url:
        return [('url', url)]
    if connected():
        return [('url', 'https://console.tailscale.com/admin/machines')]
    print(
        'No authorization link available. Run sudo tailscale up in another terminal window, '
        'follow its sign-in link, then return. Existing preferences were not reset.'
    )
    return [('url', 'https://console.tailscale.com/admin/machines')]


def run(context):
    if not context.apply:
        context.log('Tailscale preview: interactive browser sign-in runs only with --apply')
        return
    if os.geteuid() != 0:
        raise RuntimeError('Root required for Tailscale installation')
    family = host.current()
    if not shutil.which('tailscale'):
        family.install(['tailscale'])
    run_cmd(['systemctl', 'enable', '--now', family.service('tailscale')], timeout=45)
    if not connected():
        done = guided_setup.checkpoint(
            context,
            'Tailscale: connect this server',
            [
                'What this is: Tailscale lets your phone and other devices reach this server '
                'from anywhere, as if you were at home, without opening your router to the '
                'internet. It is free for personal use.',
                'Setup opens a Tailscale sign-in page in the browser (its address is below). Sign in (or create a free '
                'account) with Google, Microsoft, Apple or GitHub. Use the account you will '
                'also use on your phone.',
                'Click "Connect" (or "Authorize") to add this server to your account.',
                'If no page opened: open a second terminal, run  sudo tailscale up , open the '
                'link it prints, and come back here.',
                (
                    'Then keep it signed in: in the Tailscale admin console (login.tailscale.com, Machines), '
                    'open this server\'s menu and choose "Disable key expiry". Otherwise Tailscale signs it out '
                    'after 180 days and the app addresses on your phone stop working.'
                ),
                'Answer yes. The installer checks that this server is connected.',
            ],
            prepare=login_targets,
            verify=connected,
            ask='tailscale_connected',
            window=SIGN_IN_PAGE,
        )
        if not done:
            return {
                'status': 'needs_setup',
                'reason': 'This server is not signed in to Tailscale yet. Run  sudo bash install.sh  again to sign it '
                'in (or run  sudo tailscale up  and open the link it prints)',
            }
    context.log('Tailscale local backend connected; client access still needs a real phone test')
