"""The short guides at the end of setup: what to do next, in a few numbered steps and a link
to the whole guide.

The setup window's finishing page (finish_page.py) and the terminal's summary (wizard.py)
show the same ones, each {'title', 'steps': [sentence], 'link': {'label', 'url'}}. `left`
is the setup steps that did not finish: a guide to something they make is not shown.
"""

import account_store
import explanations
import wizard
from finish_states import tailscale_report
from translatable import filled, technical

DEVICES_TITLE = 'Open your dashboard on your other devices'
SIGN_IN_FIRST = (
    'First sign this server in to Tailscale: look for "Tailscale" above. Until then, your other devices can\'t open the '
    'dashboard.'
)
INSTALL_TAILSCALE = (
    'On your phone, tablet or other computer, install Tailscale from tailscale.com/download. Sign in with the account '
    'this server uses, and leave Tailscale on.'
)
OPEN_ADDRESS = 'Open {address} there and bookmark it. It is your dashboard, and its Apps page opens your everyday apps.'
NO_ADDRESS_YET = (
    'Open the dashboard\'s Tailscale address there and bookmark it. Setup shows that address here once "{step}" is '
    'finished.'
)
# The setting that keeps the dashboard off Tailscale ("remote": false): the apps still have their addresses.
THIS_SERVER_ONLY = (
    "Open your apps' Tailscale addresses there and bookmark them. The dashboard opens on this server only, because your "
    'settings say so.'
)
# What the PIN is for, then where it is and how to change it: in the window, which has a
# button that shows it; in the terminal; and when NekoServer did not save it.
PIN_FOR = (
    'Your dashboard has a PIN. Phones and other computers need it to change anything. Restarting or updating an app '
    'needs it on this server too.'
)
PIN_IN_WINDOW = (
    'To see it, press Show login next to Dashboard PIN on this page. To change it, read DASHBOARD.md, "Your PIN".'
)
PIN_IN_TERMINAL = (
    'It is saved on this server with your app logins. To see it or change it, read DASHBOARD.md, "Your PIN".'
)
PIN_NOT_SAVED = "NekoServer has no saved copy of it, so it can't show it to you. To choose a new one, read DASHBOARD.md, \"Your PIN\"."
NO_PIN = (
    "Your dashboard has no PIN yet, so it can only show information: it can't restart apps or change fans and lights. "
    'To set a PIN, run setup again.'
)
DEVICES_LINK = {
    'label': 'Read the guide',
    'url': explanations.GUIDES + 'DASHBOARD.md#open-it-on-your-other-devices',
}

NEST_TITLE = 'Set up Family Nest'
# FAMILY-NEST.md, "The short guide", in five steps.
NEST_STEPS = (
    'Agree who goes first. Home A stores the backups. Home B backs up its files.',
    'Home A: open Family Nest on the dashboard and select Sign the nest in to Tailscale. Then make room for the other '
    "home's backups. Copy the invite: the page shows it only once.",
    'Home A: in Tailscale, make a link that shares the machine whose name ends in -nest. Send the link and the invite '
    'in one private message.',
    "Home B: open the link and accept it with your server's Tailscale account. Then paste the invite on your Family "
    'Nest page and test the connection.',
    'Home B: choose the folders to back up, then save the Recovery Kit away from your server. Without it, you '
    "can't restore your files if you lose your server.",
)


def tailscale_dashboard(config):
    """The dashboard's Tailscale address, as the Tailscale step wrote it, or ''."""
    report = tailscale_report(wizard.data_folder(config))
    links = report.get('links') if report.get('status') == 'configured' else None
    found = links.get('dashboard') if isinstance(links, dict) else None
    return found if isinstance(found, str) and found.startswith('https://') else ''


def address_step(config, left):
    """What to open on the other device: the dashboard's address, or what it waits for."""
    if config.get('dashboard', {}).get('remote', True) is not True:
        return THIS_SERVER_ONLY
    address = '' if 'tailscale' in left else tailscale_dashboard(config)
    if address:
        return filled(OPEN_ADDRESS, address=technical(address))
    return filled(NO_ADDRESS_YET, step=wizard.STEPS['gateway_tailnet'])


def pin_step(config, see):
    """What the PIN is for, and how to see and change it; `see`: how, from this screen, for a saved one."""
    saved = account_store.other(config, 'dashboard_pin')
    return ' '.join((PIN_FOR, see if saved else PIN_NOT_SAVED))


def other_devices(config, left, pin):
    """How to open the dashboard on another device. `pin`: its last step (pin_step or NO_PIN), or
    '' when the screen has said it already."""
    if not wizard.dashboard_port(config) or 'dashboard' in left:
        return None
    first = [SIGN_IN_FIRST] if 'tailscale' in left else []
    steps = [*first, INSTALL_TAILSCALE, address_step(config, left), *([pin] if pin else [])]
    return {'title': DEVICES_TITLE, 'steps': steps, 'link': DEVICES_LINK}


def family_nest(config, left=()):
    """How to set up Family Nest, or None: it is off, not installed yet, or in use already
    (connected to a nest, or storing another home's backups)."""
    from modules import family_nest as nest
    from neko_common import nest_enabled

    if not nest_enabled(config) or {'family_nest', 'dashboard'} & set(left):
        return None
    try:
        if nest.paired(config) or nest.slots_kept(config):
            return None
    except OSError:
        return None  # only an administrator can look
    return {
        'title': NEST_TITLE,
        'steps': list(NEST_STEPS),
        'link': explanations.short_guide_link(explanations.EXTRA_BY_ID['family_nest']),
    }


def guides(config, left, pin):
    """The guides that are true for this server, in the order the screens show them."""
    return [guide for guide in (other_devices(config, left, pin), family_nest(config, left)) if guide]


STEP_LINE = '  {number}. {step}'
LINK_LINE = '  {label}: {url}'


def lines(guide):
    """A guide as the terminal shows it."""
    steps = [filled(STEP_LINE, number=number, step=step) for number, step in enumerate(guide['steps'], 1)]
    return ['\n' + guide['title'] + ':', *steps, filled(LINK_LINE, **guide['link'])]
