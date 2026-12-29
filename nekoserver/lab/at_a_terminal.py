#!/usr/bin/env python3
"""Setup (install.sh, the media apps) run at a terminal, answered as a person in a hurry
answers it: Enter at each question (the recommended answer: strong passwords made, the
times shown kept, no TMDB key typed in), and "no" to a yes or no that has no recommended
answer: "no" (an extra left out, no folders of films to add), but "yes" to going on to
setup after the check of the computer, to going on with a drive that meets the minimum (a GitHub runner's) and to adding the recommended
download sources an upgrade offers (a "no" is kept, and they are not offered again). A yes or no asked again (a step
that waits for something done by hand, such as a site Prowlarr could not add) is left
with Ctrl+D, which leaves that step for later and lets setup go on.
(.github/workflows/real-apps.yml, job real-setup.)

  sudo python3 lab/at_a_terminal.py      in the NekoServer folder

What setup writes is shown as it comes; each answer given is said on a line of its own.
Exits with setup's exit status."""

import os
import pty
import select
import sys
import time

# Setup's words when Enter is no answer (questions.py, yes_no): "no", but for the
# questions that go on with what setup found or recommends. Read from setup's terminal, so
# they follow questions.py's HOW and its question texts: changed there, changed here too
# (the wording overhaul's phase 1 leaves these words as they are).
YES_OR_NO = b'Type yes or no'
GO_ON = (
    b'Go on to setup?',
    b'Continue with this drive?',
    b'Add the new recommended download sources to Prowlarr?',
)
LEAVE = b'\x04'  # Ctrl+D at the start of a line
# A question waits: what was written last ends without a new line and nothing more came.
QUIET = 2.0
SETUP = ('bash', 'install.sh', '--profile', 'media', '--apply')


def answer(master, words):
    os.write(master, words if words == LEAVE else words + b'\n')
    said = {LEAVE: 'Ctrl+D', b'': 'Enter'}.get(words, words.decode())
    sys.stdout.write(f'\n[answered: {said}]\n')
    sys.stdout.flush()


def yes_or_no(asked, before):
    """The answer to the yes or no that `asked` (what setup wrote last) ends with;
    `before`: the yes or no questions answered already (this one is added)."""
    question = asked.replace(b'\r\n', b'\n').rsplit(b'\n\n', 1)[-1]  # a terminal's lines end in \r\n
    if question in before:
        return LEAVE
    before.add(question)
    return b'yes' if any(words in question for words in GO_ON) else b'no'


def written(master):
    """What setup wrote next, b'' once it ended (its terminal closed); None while it waits."""
    ready, _, _ = select.select([master], [], [], QUIET)
    if not ready:
        return None
    try:
        return os.read(master, 65536)
    except OSError:
        return b''


def run():
    pid, master = pty.fork()
    if pid == 0:
        os.execvp(SETUP[0], SETUP)
    tail, last, before = b'', time.monotonic(), set()
    while (data := written(master)) != b'':
        if data:
            sys.stdout.buffer.write(data)
            sys.stdout.flush()
            tail, last = (tail + data)[-2000:], time.monotonic()
        elif tail and not tail.endswith(b'\n') and time.monotonic() - last >= QUIET:
            answer(master, yes_or_no(tail, before) if YES_OR_NO in tail.rsplit(b'\n', 1)[-1] else b'')
            tail = b''
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


if __name__ == '__main__':
    sys.exit(run())
