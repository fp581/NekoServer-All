"""The short guides at the end of setup: what to do next, in a few numbered steps and a link
to the whole guide.

The setup window's finishing page (finish_page.py) and the terminal's summary (wizard.py)
show the same ones, each {'title', 'steps': [sentence], 'link': {'label', 'url'}}. `left`
is the setup steps that did not finish: a guide to something they make is not shown.
"""

import explanations
from translatable import filled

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


STEP_LINE = '  {number}. {step}'
LINK_LINE = '  {label}: {url}'


def lines(guide):
    """A guide as the terminal shows it."""
    steps = [filled(STEP_LINE, number=number, step=step) for number, step in enumerate(guide['steps'], 1)]
    return ['\n' + guide['title'] + ':', *steps, filled(LINK_LINE, **guide['link'])]
