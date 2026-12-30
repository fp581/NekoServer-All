"""The tests never touch the real computer: this stops one that tries.

Every test file imports this module first. From then on, for the whole run, a test that
starts one of the programs that change a system (systemctl, systemd-run, docker, mount, a
package manager, ...) or writes under /etc, /srv, /mnt, /usr or /var/lib stops at once with
TouchedTheRealComputer, which names the command or the path. A test gives the code it
tests a stand-in instead: mock.patch, a temporary folder, or a stand-in program it
writes into its temporary folder (those are let through, as are harmless programs such
as python3, node, bash -n or git).

Why a list of the dangerous programs and not of the harmless ones: the tests start many
harmless programs (interpreters, git, coreutils, stand-in scripts of their own), and a
list of those would need to grow with every new test; the programs that change this
computer are few and known. A stand-in in the temporary folder or in this repository is
always let through, so a test can still have its own systemctl. So is  docker compose
config, which only reads and checks a compose file.

TouchedTheRealComputer is a BaseException, so the code under test can't catch it with
"except Exception" or "except OSError" and carry on: the test errors with its message.
See TESTING.md, "Sealed off from the real computer"."""

import builtins
import inspect
import io
import os
import re
import shlex
import shutil
import subprocess
import tempfile

# The programs that change a system: never the real ones in a test.
DANGEROUS = frozenset(
    (
        'systemctl',
        'systemd-run',
        'docker',
        'docker-compose',
        'runuser',
        'mount',
        'umount',
        'wipefs',
        'sfdisk',
        'mkfs.ext4',
        'semanage',
        'semodule',
        'setsebool',
        'apt',
        'apt-get',
        'dnf',
        'pacman',
        'zypper',
        'sudo',
        'doas',
    )
)
# Programs that start another program: the one they start is the one checked.
# (with the shell's words that come before a command).
WRAPPERS = frozenset(
    ('env', 'nice', 'ionice', 'nohup', 'setsid', 'stdbuf', 'timeout', 'exec')
    + ('if', 'then', 'else', 'elif', 'do', 'while', 'until', '!', '{', 'time')
)
SHELLS = frozenset(('sh', 'bash', 'dash', 'zsh'))
# The system's folders a test never writes in.
PROTECTED = ('/etc', '/srv', '/mnt', '/usr', '/var/lib')
# Found before the guard is in place: finding it writes a file there (tempfile._get_default_tempdir).
TEMPORARY = (os.path.abspath(tempfile.gettempdir()), os.path.realpath(tempfile.gettempdir()))
REPOSITORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# This computer's own lookup, whatever a test makes shutil.which answer.
WHICH = shutil.which
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


class TouchedTheRealComputer(BaseException):
    """A test reached the real computer. Give the code it tests a stand-in (TESTING.md)."""


def stop(what):
    raise TouchedTheRealComputer(
        f'This test tried to {what} on the real computer. Give the code it tests a stand-in instead '
        '(mock.patch, a temporary folder or a stand-in program in it): TESTING.md, "Sealed off from the real computer".'
    )


def inside(path, folder):
    return path == folder or path.startswith(folder.rstrip('/') + '/')


def own(path):
    """True for a file of this test run's own: in the temporary folder or this repository."""
    return any(inside(path, folder) for folder in (*TEMPORARY, REPOSITORY))


def resolved(program, env=None, cwd=None):
    """Where `program` is found, as the system would find it (None when it is nowhere):
    where it was found, not where a link leads, as a stand-in may be a link to /bin/true."""
    if '/' in program:
        return os.path.abspath(os.path.join(cwd or os.getcwd(), program))
    found = WHICH(program, path=(env if env is not None else os.environ).get('PATH', os.defpath))
    return os.path.abspath(found) if found else None


# docker compose's options that take a value (-f FILE, -p NAME, ...).
COMPOSE_VALUES = frozenset(('-f', '--file', '-p', '--project-name', '--project-directory', '--env-file', '--profile'))


def only_reads_a_compose_file(words):
    """True for  docker compose ... config: it reads and checks compose files, and never
    talks to Docker itself or its containers."""
    if os.path.basename(words[0]) != 'docker' or words[1:2] != ['compose']:
        return False
    rest = words[2:]
    while rest and rest[0].startswith('-'):
        rest = rest[2:] if rest[0] in COMPOSE_VALUES else rest[1:]
    return rest[:1] == ['config']


def check_words(words, env=None, cwd=None):
    """Stops a command line (a list of words) that would start a dangerous program for real."""
    words = [os.fspath(word) if isinstance(word, os.PathLike) else str(word) for word in words]
    while words:
        name = os.path.basename(words[0])
        if name in WRAPPERS:
            words = words[1:]
            # Its own options, NAME=value settings and a duration (timeout 10 ...).
            while words and (words[0].startswith('-') or '=' in words[0] or re.fullmatch(r'[\d.]+[smhd]?', words[0])):
                words = words[1:]
            continue
        if name in SHELLS and '-c' in words[1:-1]:
            check_script(words[words.index('-c', 1) + 1], env, cwd)
            return
        if name in DANGEROUS and not only_reads_a_compose_file(words):
            path = resolved(words[0], env, cwd)
            if path is None or not own(path):
                stop(f'run  {shlex.join(words)}')
        return


def check_script(script, env=None, cwd=None):
    """Stops a shell command line that would start a dangerous program for real."""
    for part in re.split(r'[;&|\n()`]|\$\(', script):
        try:
            words = shlex.split(part, comments=True)
        except ValueError:
            words = part.split()
        while words and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', words[0]):
            words = words[1:]  # VAR=value before the command
        check_words(words, env, cwd)


def check_command(args, shell=False, executable=None, env=None, cwd=None):
    if isinstance(args, (str, bytes, os.PathLike)):
        args = os.fsdecode(args)
        if shell:
            check_script(args, env, cwd)
            return
        args = [args]
    args = list(args)
    if executable is not None and not shell and args:
        args = [os.fsdecode(executable), *args[1:]]
    check_words(args, env, cwd)


def check_write(path, dir_fd=None, what='write'):
    """Stops a change to a file or folder under the system's folders."""
    if isinstance(path, int):
        return  # an open file: checked when it was opened
    path = os.fsdecode(path)
    if not os.path.isabs(path) and dir_fd is not None:
        try:
            path = os.path.join(os.readlink(f'/proc/self/fd/{dir_fd}'), path)
        except OSError:
            return
    path = os.path.abspath(path)
    if own(path) or own(os.path.realpath(path)):
        return
    if any(inside(path, folder) for folder in PROTECTED):
        stop(f'{what} {path}')


_Popen = subprocess.Popen
_POPEN_SIGNATURE = inspect.signature(_Popen.__init__)


class GuardedPopen(_Popen):
    # Checked as the object is made, before any __init__: what the test asked for is what
    # is checked, even where something else wraps Popen.__init__ and changes the command.
    def __new__(cls, *args, **kwargs):
        given = _POPEN_SIGNATURE.bind(None, *args, **kwargs).arguments
        check_command(
            given['args'], given.get('shell', False), given.get('executable'), given.get('env'), given.get('cwd')
        )
        return super().__new__(cls)


def guarded_open(original):
    def guarded(file, mode='r', *args, **kwargs):
        if any(flag in mode for flag in 'wax+'):
            check_write(file)
        return original(file, mode, *args, **kwargs)

    return guarded


def without_accessor(args):
    """The arguments of an os function called as a method: Python 3.8's pathlib keeps
    os.mkdir, os.open and others as methods of its path accessor, so a guarded function
    there is called with the accessor first. That extra first argument is dropped."""
    if args and type(args[0]).__name__.endswith('Accessor'):
        return args[1:]
    return args


def guarded_os_open(original):
    def guarded(*args, dir_fd=None, **kwargs):
        path, flags, *args = without_accessor(args)
        if flags & WRITE_FLAGS:
            check_write(path, dir_fd)
        return original(path, flags, *args, dir_fd=dir_fd, **kwargs)

    return guarded


def guarded_change(original, *checked):
    """os.<name> with the path arguments at the positions `checked` (and their dir_fd) checked."""

    def change(*args, **kwargs):
        args = without_accessor(args)
        for position, (name, fd_name) in checked:
            if position < len(args):
                check_write(args[position], kwargs.get(fd_name), original.__name__)
            elif name in kwargs:
                check_write(kwargs[name], kwargs.get(fd_name), original.__name__)
        return original(*args, **kwargs)

    return change


def guarded_exec(original, argv_at):
    def run(*args, **kwargs):
        check_command(list(args[argv_at]))
        return original(*args, **kwargs)

    return run


def guarded_system(original):
    def system(command):
        check_command(command, shell=True)
        return original(command)

    return system


def install():
    """Puts the guard in place for this whole test run (once, however often imported)."""
    if subprocess.Popen is not _Popen:
        return
    subprocess.Popen = GuardedPopen
    builtins.open = io.open = guarded_open(io.open)
    os.open = guarded_os_open(os.open)
    one = ((0, ('path', 'dir_fd')),)
    for name in ('mkdir', 'remove', 'unlink', 'rmdir', 'chmod', 'chown', 'lchown', 'truncate', 'mknod', 'mkfifo'):
        if hasattr(os, name):
            setattr(os, name, guarded_change(getattr(os, name), *one))
    for name in ('rename', 'replace'):
        setattr(os, name, guarded_change(getattr(os, name), (0, ('src', 'src_dir_fd')), (1, ('dst', 'dst_dir_fd'))))
    # A link is made at dst; src is only what it points to.
    os.link = guarded_change(os.link, (1, ('dst', 'dst_dir_fd')))
    os.symlink = guarded_change(os.symlink, (1, ('dst', 'dir_fd')))
    os.system = guarded_system(os.system)
    for name in ('execv', 'execve', 'execvp', 'execvpe', 'posix_spawn', 'posix_spawnp'):
        if hasattr(os, name):
            setattr(os, name, guarded_exec(getattr(os, name), 1))


install()
