"""terminal.py <password> <command...>: type the password at the command's terminal, as a person does."""

import os
import pty
import sys

password, command = sys.argv[1], sys.argv[2:]
child, terminal = pty.fork()
if child == 0:
    os.execv(command[0], command)
said, answered = b'', 0
while True:
    try:
        part = os.read(terminal, 4096)
    except OSError:
        break
    if not part:
        break
    said += part
    if said.count(b'enter password') > answered:
        os.write(terminal, password.encode() + b'\n')
        answered += 1
sys.stdout.write(said.decode(errors='replace'))
sys.exit(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
