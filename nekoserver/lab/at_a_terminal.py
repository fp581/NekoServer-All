#!/usr/bin/env python3
"""Setup (install.sh, the media apps) run at a terminal, answered as a person in a hurry
answers it: Enter at each question (the recommended answer: strong passwords made, the
times shown kept, no TMDB key typed in), and "no" to a yes or no that has no recommended
answer (an extra left out, no folders of films to add). (.github/workflows/real-apps.yml, job real-setup.)

  sudo python3 lab/at_a_terminal.py      in the NekoServer folder

What setup writes is shown as it comes; each answer given is said on a line of its own.
Exits with setup's exit status."""

import os
import pty
import select
import sys
import time

# Setup's words when Enter is no answer (questions.py, yes_no).
YES_OR_NO = b'Type yes or no'
# A question waits: what was written last ends without a new line and nothing more came.
QUIET = 2.0
SETUP = ['bash', 'install.sh', '--profile', 'media', '--apply']


def answer(master, words):
    os.write(master, words + b'\n')
    sys.stdout.write(f'\n[answered: {words.decode() or "Enter"}]\n')
    sys.stdout.flush()


def run(command=SETUP):
    pid, master = pty.fork()
    if pid == 0:
        os.execvp(command[0], command)
    tail, last = b'', time.monotonic()
    while True:
        ready, _, _ = select.select([master], [], [], QUIET)
        if ready:
            try:
                data = os.read(master, 65536)
            except OSError:  # the command ended: the terminal is closed
                break
            if not data:
                break
            sys.stdout.buffer.write(data)
            sys.stdout.flush()
            tail, last = (tail + data)[-400:], time.monotonic()
            continue
        if tail and not tail.endswith(b'\n') and time.monotonic() - last >= QUIET:
            answer(master, b'no' if YES_OR_NO in tail.rsplit(b'\n', 1)[-1] else b'')
            tail = b''
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


if __name__ == '__main__':
    sys.exit(run())
