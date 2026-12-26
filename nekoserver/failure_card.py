"""What a step that did not finish says, the same in the terminal and in the setup
window: what failed, what still works, what you can do, and whether trying it again is
safe. Each is one short line, worked out from the run itself (which steps are done,
which wait for this one), not a fixed text. The step's own reason and the log file stay
with it as the details.

Every step of setup is written to be run again: it looks at what is there and does only
what is missing, which is how running setup again "continues where it stopped". So a
retry is safe, and the card says so. Where a retry cannot work yet (Let's Encrypt's
weekly limit names a time) or would fail the same way until something is done first
(a drive to plug in, a full disk), the card says that instead of a plain yes."""

import known_fixes
from translatable import counted, filled, listed, technical

MOST_NAMED = 3  # steps named in a line before "and 4 more"
SHORT = 220  # the reason in the "What failed" line; the whole of it is in the details
RUN_AGAIN = 'sudo bash install.sh'
CAN_DO = 'What you can do'  # two of the card's headings
CAN_DO_LINE = 2  # where card() puts it: the known fix's steps go under that line
SAFE_TO_RETRY = 'Is it safe to try again'
# Fixes whose steps must be done before a retry can work: until then it fails the same way.
FIRST = frozenset(('no_internet', 'package_lock', 'docker_down', 'disk_full', 'drive_missing'))


def needed_by(name, needs, plan):
    """The steps of the run that need `name`, directly or through another of them, in the
    run's order (a step comes after every step it needs)."""
    held, found = {name}, []
    for step in plan:
        if step != name and held & set(needs.get(step) or ()):
            held.add(step)
            found.append(step)
    return found


def waits_for(name, states, needs=None, plan=()):
    """The steps that wait for this one and are not done: those that need it in this run,
    and those already recorded as waiting for it."""
    named = needed_by(name, needs or {}, plan)
    named += [step for step, record in states.items() if name in ((record or {}).get('waiting_for') or [])]
    return [
        step
        for step in dict.fromkeys(named)
        if step != name and (states.get(step) or {}).get('status') not in ('success', 'unavailable')
    ]


def said(names, title):
    """'A, B and C', or 'A, B, C and 4 more'."""
    words = [title(name) for name in names]
    if len(words) > MOST_NAMED + 1:
        words = words[:MOST_NAMED] + [filled('{count} more', count=len(names) - MOST_NAMED)]
    return listed(words)


def short(reason, first=''):
    """The reason's first sentence, cut to a line; the whole of it is in the details.
    `first`: that sentence as the step gave it (known_fixes.KnownFailure), else it is cut
    from the reason at its first full stop."""
    text = ' '.join(str(reason or 'no reason recorded').split())
    first = ' '.join(first.split()).rstrip('.') if first else text.split('. ')[0].rstrip('.')
    return first if len(first) <= SHORT else first[: SHORT - 1].rstrip() + '…'


def what_failed(name, status, said, title):
    """`said`: the reason's first sentence (short)."""
    if status == 'needs_setup':
        # Nothing failed: the step waits for the person, and its reason says for what.
        return ['What is left', filled('{reason}.', reason=said)]
    return ['What failed', filled("Couldn't finish {step}: {reason}.", step=title(name), reason=said)]


def still_works(name, states, waiting, plan, title, optional):
    """Which finished parts this does not touch, what goes on without it, what waits for it."""
    order = list(dict.fromkeys([*plan, *states]))
    done = [step for step in order if step != name and (states.get(step) or {}).get('status') == 'success']
    ahead = [
        step
        for step in plan
        if step != name and step not in waiting and (states.get(step) or {}).get('status') in (None, 'pending')
    ]
    parts = ["This step is optional. The rest of your server doesn't need it."] if optional else []
    # A count, not their names: "System check, Tailscale, Drives on the NAS and 29 more"
    # tells a person nothing (and can name a part their server does not have).
    parts.append(counted(len(done), DONE_NOT_AFFECTED) if done else 'No other step has finished yet.')
    if ahead:
        parts.append(counted(len(ahead), GOES_ON_WITH))
    parts.append(
        filled('Waiting for this step: {steps}.', steps=said(waiting, title))
        if waiting
        else 'No other step waits for this one.'
    )
    return ['What still works', ' '.join(parts)]


# The steps a step that did not finish leaves alone, and those setup goes on with.
DONE_NOT_AFFECTED = {
    'one': 'The one step already finished is not affected.',
    'other': 'The {count} steps already finished are not affected.',
}
GOES_ON_WITH = {
    'one': "Setup continues with the one step that doesn't need it.",
    'other': "Setup continues with the {count} steps that don't need it.",
}
TRIED_OUT = {
    'one': "Setup tried it once and it still doesn't finish, so setup stops offering it for now. "
    'Run  {command}  again later. It tries only what did not finish.',
    'other': "Setup tried it {count} times and it still doesn't finish, so setup stops offering it for now. "
    'Run  {command}  again later. It tries only what did not finish.',
}
RETRY_RUNS = {
    'none': 'Yes. Trying again runs only this step. Finished steps stay finished.',
    'one': 'Yes. Trying again runs only this step and the step waiting for it. Finished steps stay finished.',
    'other': 'Yes. Trying again runs only this step and the {count} steps waiting for it. Finished steps stay '
    'finished.',
}


def you_can_do(reason_id, fix, tried_out, waits=False):
    if waits and not tried_out and not fix:
        return [
            CAN_DO,
            filled(
                'Do it now, here. Or leave it for later: setup comes back to it whenever you run  {command}  again.',
                command=technical(RUN_AGAIN),
            ),
        ]
    if tried_out:
        return [CAN_DO, counted(tried_out, TRIED_OUT, command=technical(RUN_AGAIN))]
    if fix:
        return [CAN_DO, filled('What usually fixes it: {fix}. Do the steps below, then try again.', fix=fix['title'])]
    if reason_id == known_fixes.OWN_CODE:
        return [
            CAN_DO,
            'Try it again once. If it stops here again, send the setup log with a bug report. The details name the log.',
        ]
    return [
        CAN_DO,
        # Words true wherever the card is shown: at a terminal setup asks "Retry this step
        # now?" right under it, which "offers to retry it once the other steps are done"
        # would contradict; in the window the retry comes once the others are done.
        filled(
            'Setup asks whether to try it again. Or try later: run  {command}  again, '
            'and setup tries only what did not finish. The details say what the step reported.',
            command=technical(RUN_AGAIN),
        ),
    ]


def safe_to_retry(reason_id, fix, waiting, tried_out):
    if reason_id == known_fixes.RATE_LIMITED:
        return [
            SAFE_TO_RETRY,
            "It is safe, but it can't work before the time named in the details. Trying earlier fails the "
            'same way. Finished steps stay finished.',
        ]
    if tried_out:
        return [SAFE_TO_RETRY, 'Yes, later. Finished steps stay finished.']
    words = counted(len(waiting), RETRY_RUNS) if waiting else RETRY_RUNS['none']
    if fix and fix['id'] in FIRST:
        return [SAFE_TO_RETRY, filled(FIX_FIRST, retry=words)]
    return [SAFE_TO_RETRY, words]


FIX_FIRST = '{retry} Do what usually fixes it first, or it fails the same way.'


def card(name, record, states, title, needs=None, plan=(), log_path='', tried_out=0, optional=False):
    """The four lines for a step that did not finish (`record`: its state, with its
    reason), and what goes with them: the known fix, the whole reason and the log file.
    `needs`: each step's own steps it needs ({step: [steps]}); `plan`: the run's steps in
    order; `tried_out`: how many times it was retried before setup stopped offering it."""
    record = record or {}
    reason = record.get('reason') or 'no reason recorded'
    status = record.get('status', 'failed')
    # For later (installer.outcome): the server does not need it, as an optional extra.
    optional = bool(optional) or record.get('later') is True
    reason_id = known_fixes.recorded_id(record)
    fix = known_fixes.fix_for(reason, reason_id)
    waiting = waits_for(name, states, needs, plan)
    first = record.get('short') if isinstance(record.get('short'), str) else ''
    return {
        'lines': [
            what_failed(name, status, short(reason, first), title),
            still_works(name, states, waiting, list(plan), title, optional),
            you_can_do(reason_id, fix, tried_out, waits=status == 'needs_setup'),
            safe_to_retry(reason_id, fix, waiting, tried_out),
        ],
        'fix': fix,
        'reason': str(reason),
        'log': str(log_path or ''),
        'optional': bool(optional),
        'waiting': [title(step) for step in waiting],
    }


def lines(found, indent='    ', first=None):
    """The card as the terminal shows it: a line for each of the four, the known fix's
    steps under "What you can do", then the details. `first`: what the first line starts
    with instead of the indent (its number in a list of steps, "  1) ")."""
    shown = []
    for number, (label, text) in enumerate(found['lines']):
        shown.append(f'{indent if shown or first is None else first}{label}: {text}')
        if number == CAN_DO_LINE and found.get('fix'):
            shown += [f'{indent}  {number}. {step}' for number, step in enumerate(found['fix']['steps'], 1)]
    shown.append(f'{indent}Details: {found["reason"]}')
    if found.get('log'):
        shown.append(f'{indent}The full log: {found["log"]}')
    return shown
