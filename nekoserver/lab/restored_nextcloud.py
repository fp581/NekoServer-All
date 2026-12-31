#!/usr/bin/env python3
"""A rebuilt server's Nextcloud (.github/workflows/real-apps.yml, job real-home): after
"everything lost", its database came back with the accounts of the server before, so the
administrator NekoServer's settings name, made up by the new setup, is not in it.

Run in the NekoServer folder of a server set up by lab/real_home.py, in this order:

  sudo python3 lab/restored_nextcloud.py state   puts the server in that state: another
                                                 administrator, whose login is the saved
                                                 one, and the settings' administrator gone
  sudo python3 lab/real_setup.py monthly         the monthly check passes all the same,
                                                 before setup ran again
  sudo python3 lab/restored_nextcloud.py setup   setup run again takes the real name into
                                                 its settings and leaves Nextcloud running
  sudo python3 lab/restored_nextcloud.py cases   the health check's own script, read from
                                                 the runtime's source, with each kind of
                                                 administrator and each reason it can fail

Each check prints PASS or FAIL with what it saw (never a password); exit 1 when one failed."""

import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

from real_home import settings
from real_setup import HERE, check, finished, json_under

CONTAINER = 'neko-nextcloud-nextcloud-1'
# The administrator of the server before. The dot: a name Nextcloud takes and setup never makes.
OWNER = 'old.owner'
SECOND = 'second-admin'  # another administrator, who never signs in
GONE = 'neko_000000000000'  # a name setup made up, which this Nextcloud does not have
INSTALLED = Path('/etc/nekoserver-backups')
PROBE = 'runtime/src/maintenance/nextcloud_probe.rs'
# The script's codes (nextcloud_probe.rs).
WORKS, NO_ADMINISTRATOR, NAME_TAKEN, FOLDER_REFUSED = 0, 3, 4, 6


def in_nextcloud(*command, password=None):
    """A command run in Nextcloud's container as its web user; `password` for occ, in its
    environment and never on the command line."""
    given = ['--env', 'OC_PASS'] if password else []
    return subprocess.run(
        ['docker', 'exec', '--user', 'www-data', *given, CONTAINER, *command],
        env={**os.environ, 'OC_PASS': password or ''},
        capture_output=True,
        text=True,
        check=False,
    )


def occ(*command, password=None):
    done = in_nextcloud('php', 'occ', *command, password=password)
    if done.returncode:
        raise SystemExit(f'occ {command[0]} ended with {done.returncode}: {(done.stdout + done.stderr).strip()}')
    return done.stdout


def make_administrator(name, password):
    occ('user:add', '--password-from-env', '--group', 'admin', '--', name, password=password)


def account_names():
    import neko_common

    return sorted(neko_common.occ_json(occ('user:list', '--output=json')))


def restored_state():
    import account_setup
    import account_store

    config = settings()
    named = config['nextcloud']['admin_user']
    password = secrets.token_urlsafe(24)
    make_administrator(OWNER, password)
    occ('user:delete', '--', named)
    # The old login, as setup saves it once it was taken from the restored list of app passwords.
    account_store.update(config, 'nextcloud', username=OWNER, password=password, allow_create=False)
    check(account_setup.signs_in(config, 'nextcloud') is True, f'the saved login ({OWNER}) signs in to Nextcloud')
    check(named not in account_names(), f'the administrator of the settings ({named}) is not in Nextcloud')
    return finished()


def run_setup():
    """Setup run again for Nextcloud and the logins, with nobody at a terminal."""
    done = subprocess.run(
        ['bash', 'install.sh', '--profile', 'cloud', '--apply'],
        env={**os.environ, 'NEKOSERVER_RELEASE_CHECKED': '1'},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    print('   setup said:\n     ' + '\n     '.join(done.stdout.strip().splitlines()[-40:]))
    check(done.returncode == 0, 'setup ran to its end', done.stderr.strip()[-2000:])


def container():
    """Which container Nextcloud runs in, and since when."""
    return subprocess.run(
        ['docker', 'inspect', '--format', '{{.Id}} {{.State.StartedAt}}', CONTAINER],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()


def names_in_settings():
    """The administrator in my-config.json, in the settings Nextcloud was installed with, and
    in those of the monthly check."""
    config = settings()
    installed = json_under(config['data_mount'], 'compose/nextcloud/managed.json')
    return {
        'my-config.json': config['nextcloud']['admin_user'],
        'managed.json': installed['settings']['admin_user'],
        'maintenance.json': json_under(INSTALLED, 'maintenance.json')['nextcloud']['admin_user'],
    }


def setup_takes_the_name():
    run_setup()
    names = names_in_settings()
    check(set(names.values()) == {OWNER}, f'setup put the real administrator ({OWNER}) in every settings file', names)
    running = container()
    run_setup()
    names = names_in_settings()
    check(set(names.values()) == {OWNER}, 'setup run once more keeps that name', names)
    check(container() == running, 'and leaves Nextcloud running: its container was not made again', container())
    return finished()


class Files:
    """Nextcloud's files folder on the drive, seen as root."""

    def __init__(self, config):
        from neko_common import cloud_files

        self.root = Path(os.path.realpath(cloud_files(config)))

    def of(self, name):
        return self.root / name / 'files'

    def left_behind(self):
        """Test files anywhere under the files folder, the trash included."""
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob('neko-maintenance-*'))


def script():
    found = re.search(r'const SCRIPT: &str = r#"(.*?)"#;', (HERE / PROBE).read_text(), re.S)
    if not found:
        raise SystemExit(f"the health check's script is not in {PROBE}")
    return found[1]


def try_script(text, expected, named=GONE, name='neko-maintenance-1-1', earlier=()):
    done = in_nextcloud('php', '-r', script(), '--', named, name, *earlier)
    said = (done.stdout + done.stderr).strip()
    check(done.returncode == expected, f'{text}: the script ends with {expected}', f'{done.returncode} {said}')


def put_file(name, content):
    """A file in the owner's files, written and listed by Nextcloud itself."""
    write = (
        'require "/var/www/html/lib/base.php";'
        '\\OCP\\Server::get(\\OCP\\Files\\IRootFolder::class)->getUserFolder($argv[1])->newFile($argv[2], $argv[3]);'
    )
    done = in_nextcloud('php', '-r', write, '--', OWNER, name, content)
    if done.returncode:
        raise SystemExit(f'{name} could not be written: {(done.stdout + done.stderr).strip()}')


def remove_file(files, name):
    (files.of(OWNER) / name).unlink()
    occ('files:scan', '--', OWNER)


def administrators(files):
    make_administrator(SECOND, secrets.token_urlsafe(24))
    try_script('the settings name nobody', WORKS)
    check(not files.of(SECOND).exists(), 'the administrator who signs in was used, not the one who never did')
    occ('user:disable', '--', OWNER)
    try_script('the settings name an administrator who is disabled', WORKS, named=OWNER)
    check(not files.of(SECOND).exists(), 'the name of the settings goes first')
    try_script('the only enabled administrator never signed in', WORKS)
    check(files.of(SECOND).is_dir(), 'that administrator was used')
    occ('user:disable', '--', SECOND)
    try_script('every administrator is disabled', NO_ADMINISTRATOR)
    occ('user:enable', '--', OWNER)
    occ('user:delete', '--', SECOND)
    check(not files.left_behind(), 'no test file was left behind', files.left_behind())


def test_files(files):
    """Files with a test file's name: one an earlier attempt left, one with other content,
    and one with the very name of this attempt."""
    ours, theirs = 'neko-maintenance-2-1', 'neko-maintenance-2-2'
    put_file(ours, ours)
    put_file(theirs, 'notes of a person')
    try_script('an earlier test file was left', WORKS, earlier=(ours, theirs))
    check(files.left_behind() == [f'{OWNER}/files/{theirs}'], 'only our own file was removed', files.left_behind())
    try_script('a file with the test name is there', NAME_TAKEN, name=theirs)
    check((files.of(OWNER) / theirs).read_text() == 'notes of a person', 'that file stays as it was')
    remove_file(files, theirs)


def refused_folder(files):
    folder = files.of(OWNER)
    was = folder.stat()
    os.chown(folder, 0, 0)
    try_script('the files folder is not Nextcloud\'s own', FOLDER_REFUSED)
    os.chown(folder, was.st_uid, was.st_gid)
    try_script('the files folder is Nextcloud\'s own again', WORKS)


def cases():
    files = Files(settings())
    administrators(files)
    test_files(files)
    refused_folder(files)
    check(not files.left_behind(), 'no test file is left at the end', files.left_behind())
    return finished()


if __name__ == '__main__':
    commands = {'state': restored_state, 'setup': setup_takes_the_name, 'cases': cases}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.path.insert(0, str(HERE))
    sys.exit(commands[sys.argv[1]]())
