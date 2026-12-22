"""Where the person is in setup, said the same way in the terminal and in the setup
window: six stages from choosing the apps to the finished server, and the steps of
the run gathered under a few plain headings, each with one status for all its steps.

This only names and groups what setup already does: the pages before the approval and
the installer's steps keep their own order. The headings of the steps are the table
wizard.STEP_GROUPS, next to the steps' titles."""

STAGES = (
    ('choose', 'Choose what you want'),
    ('storage', 'Choose storage'),
    ('access', 'Set up access'),
    ('review', 'Review'),
    ('install', 'Install'),
    ('ready', 'Ready'),
)
ORDER = [stage for stage, _ in STAGES]

# The window's pages before the approval (setup_gui.Window.stage) and the stage each is.
PAGE_STAGES = {'apps': 'choose', 'storage': 'storage', 'review': 'review'}
# Questions asked while the steps run that belong to an earlier stage: the drives (and
# the media already on them), and the passwords and backup times that guard the server.
STORAGE_FORMS = frozenset(('storage', 'drives'))
STORAGE_STEPS = frozenset(('network_storage', 'storage', 'capacity'))
ACCESS_FORMS = frozenset(('accounts', 'backup_times', 'new_password'))
ACCESS_STEPS = frozenset(('account_credentials',))


def stage_of(page=None, form=None, step=None, finished=False, stopped=False):
    """The stage the window shows now. `page`: the page before the approval ('apps',
    'storage', 'review'), None once the steps run. `form` and `step`: the question being
    asked and the step asking it. A setup that stopped has no stage of its own: None."""
    if finished:
        return None if stopped else 'ready'
    if page is not None:
        return PAGE_STAGES.get(page, 'choose')
    if form in ACCESS_FORMS or (step in ACCESS_STEPS and form is not None):
        return 'access'
    if form in STORAGE_FORMS or (step in STORAGE_STEPS and form is not None):
        return 'storage'
    return 'install'


def stage_rows(now, seen):
    """The six stages for the window: each with its number, title and how it stands.
    'now' is the stage shown; 'active' the install while another stage is shown (it asks
    for a password, and goes on after); 'done' one gone through; 'later' one still to
    come. `seen`: the stages shown so far."""
    furthest = max((ORDER.index(stage) for stage in seen if stage in ORDER), default=-1)
    rows = []
    for number, (stage, title) in enumerate(STAGES, 1):
        if stage == now:
            state = 'now'
        elif stage == 'install' and ORDER.index(stage) == furthest:
            state = 'active'
        elif stage in seen:
            state = 'done'
        else:
            state = 'later'
        rows.append({'id': stage, 'number': number, 'title': title, 'state': state})
    return rows


def heading(stage):
    """The stage as the terminal says it: 'Stage 2 of 6: Choose storage'."""
    number = ORDER.index(stage) + 1
    return f'--- Stage {number} of {len(STAGES)}: {dict(STAGES)[stage]} ---'


_said = {'last': None, 'on': False}


def begin():
    """Setup's pages begin (wizard.run): the stage headings are said from now on."""
    _said.update(last=None, on=True)


def end():
    _said.update(last=None, on=False)


def announce(stage, output=print, again=False):
    """The stage's heading in the terminal when it begins (not twice in a row, unless
    `again`: a page shown anew). Nothing while setup's pages have not begun (a recovery
    menu asks its own passwords)."""
    if not _said['on'] or (stage == _said['last'] and not again):
        return
    _said['last'] = stage
    output('')
    output(heading(stage))


def page_opened(form, output):
    """A page of questions opens while the steps run: a password or the backup times
    begin the access stage."""
    if form in ACCESS_FORMS:
        announce('access', output)


# ----- the steps under a few headings

# The installer's states of a step. The window shows each in its own words (setup.js
# WORDS): "Action required" when the person must act, "Waiting" when another step must
# finish first.
STATES = ('success', 'running', 'needs_setup', 'failed', 'blocked', 'pending', 'unavailable')
# A group's words as a window of 2.0.0-rc.14 or earlier reads its state from them (that
# window has no state key): sent beside the state, so such a window still shows the group
# rightly. Frozen: never reworded or translated with the window's WORDS.
OLD_STATUS_WORDS = {
    'success': 'completed',
    'running': 'running',
    'needs_setup': 'needs you',
    'failed': 'failed',
    'blocked': 'waiting',
    'pending': 'waiting',
    'unavailable': 'not on this PC',
}
# A group's state, from its steps' (STATES; a step that waits for another one is
# 'pending' here): the first of these that any step has decides it. A step that failed
# wins over one that runs, so a failure is never hidden by the next step.
GROUP_ORDER = ('failed', 'needs_setup', 'running', 'pending', 'success', 'unavailable')
OPEN_STATES = ('running', 'needs_setup', 'failed')  # a group in one of these is open at first


def group_of(table, name):
    """The heading a step is under in `table` ((title, (step, ...)), ...); None for none."""
    return next((title for title, names in table if name in names), None)


def step_state(step, asking=None):
    """One step's part in its group's state: its status, 'pending' for one that waits,
    'needs_setup' for the step asking a question now (`asking`) and for an optional
    step that failed."""
    state = step['status'] if step['status'] in STATES and step['status'] != 'blocked' else 'pending'
    if step['id'] == asking and state in ('running', 'pending'):
        return 'needs_setup'
    # An optional step that failed is not "completed": the terminal lists it under
    # "Needs a look", so the window must not call its group done. It needs a look, not
    # the whole setup's attention (it never counts as a failed group).
    if state == 'failed' and step.get('optional'):
        return 'needs_setup'
    return state


def group_status(steps, asking=None):
    """One state for a group (one of STATES): 'failed' when a step that is not optional
    failed, 'needs_setup' when one waits for the person (or asks a question now: `asking`
    is that step) or an optional one failed, 'running' while one runs, 'pending' while one
    is still to run, 'success' when every step is done (one this PC cannot have aside),
    'unavailable' when none of them can be had here. `steps`: [{'id', 'status', 'optional'}]."""
    found = {step_state(step, asking) for step in steps}
    if found == {'unavailable'}:
        return 'unavailable'
    found.discard('unavailable')
    return next((state for state in GROUP_ORDER if state in found), 'pending')


def grouped(table, steps, asking=None):
    """The steps of the run under their headings, in the table's order, each heading with
    its state (and the words for it), whether it is open at first (a step of it runs,
    needs the person or failed) and an id that stays when its title changes: the first
    step the table names under it. A step the table does not name goes under the last
    heading, so none is ever left out."""
    ids = {title: names[0] if names else title for title, names in table}
    by_title = {title: [] for title, _ in table}
    last = table[-1][0] if table else 'Steps'
    for step in steps:
        by_title.setdefault(group_of(table, step['id']) or last, []).append(step)
    groups = []
    for title, members in by_title.items():
        if not members:
            continue
        state = group_status(members, asking)
        groups.append(
            {
                'id': ids.get(title, title),
                'title': title,
                'state': state,
                # The state as a window of 2.0.0-rc.14 or earlier reads it (the window of this
                # release shows WORDS by `state`).
                'status': OLD_STATUS_WORDS[state],
                # A failure is the person's to look at as well.
                'open': state in OPEN_STATES,
                'steps': [step['id'] for step in members],
            }
        )
    return groups
