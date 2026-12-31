"""A folder a NAS shares over NFS, used as NekoServer's media
drive or its backup drive. network_storage.py finds the shared folders and asks which
one is which; this file holds what an NFS folder is to NekoServer.

NFS is not a disk. The NAS keeps the filesystem and this server sees its files over the
network, so there is no device, nothing to format and no UUID:
- A shared folder is named by its address, "192.168.1.20:/volume1/media" (the NAS, then
  the folder as the NAS calls it). Where the rest of NekoServer names a drive by its
  UUID (the drive checks, the dashboard, each backup's records), a shared folder gets
  `identity(address)`: "nfs-" and the start of the address's SHA-256. The runtime works
  it out the same way from what is mounted (common.rs, nfs_identity).
- Only the media drive and the backup drive may be one. The application SSD (the apps'
  settings and databases) never is: a database needs a disk that does not go away.
- Before a shared folder is used it is tried out (`tried`): mounted privately, then
  written to and read back as root and as the apps' user, with the owner, the
  permissions and a file lock checked, and its free space read. A NAS set up in a way
  that would lose who owns a file, or that has no locks, is refused with what to change
  on the NAS.
- The media drive is mounted at every start once the network is up, and again by
  itself the first time it is used after the NAS was away (a systemd automount), so a
  NAS that is off never keeps this server from starting. A write waits for a NAS that
  stopped answering (`hard`) instead of failing half-way.
"""

import errno
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from neko_common import in_english
from translatable import filled, technical

TRANSPORT = 'nfs'
PORT = 2049  # NFS's port
# How Linux names a mounted shared folder: NFS version 4, or version 3.
FILESYSTEMS = ('nfs4', 'nfs')
# A shared folder as the NAS names it: /volume1/media. No spaces (a line of /etc/fstab
# cannot hold one plainly) and no "..".
FOLDER = re.compile(r'(/[A-Za-z0-9_+@~-][A-Za-z0-9_.+@~-]*)+')
# The same, in words for a person whose folder is called otherwise ("My Films", "Música").
FOLDER_RULE = (
    'NekoServer can use only a shared folder whose name has no spaces and only the letters A to Z, digits and '
    '. _ - + @ ~ (the name goes into /etc/fstab as it is).'
)
HOST = re.compile(r'(\d{1,3}(\.\d{1,3}){3}|[A-Za-z0-9][A-Za-z0-9.-]{0,252})')

WHAT_FOR = (
    'A folder shared over NFS is for films, shows, music and backups. The apps and their databases stay on the apps drive, '
    'which is connected to this server itself.'
)


def address(host, folder):
    """host and /folder as one address ("192.168.1.20:/volume1/media"), or None when
    either is not one NekoServer can use."""
    host, folder = str(host).strip(), str(folder).strip().rstrip('/')
    if not HOST.fullmatch(host) or not FOLDER.fullmatch(folder):
        return None
    return f'{host}:{folder}'


def parts(export):
    """(host, folder) of a shared folder's address; RuntimeError when it is not one."""
    host, _, folder = str(export).partition(':')
    if address(host, folder) != export:
        raise RuntimeError(
            f'"{export}" in my-config.json is not the address of a folder shared over NFS, which looks like '
            '192.168.1.20:/volume1/media. Setup stops until it is fixed.'
        )
    return host, folder


def identity(export):
    """What stands in for a drive's UUID: "nfs-" and 32 hex digits made from the
    address. The same address always gives the same one, here and in the runtime."""
    return 'nfs-' + hashlib.sha256(export.encode()).hexdigest()[:32]


def export_of(record):
    """The address of the shared folder a drive's saved record names (`network`:
    {"transport": "nfs", "export": ...}), or None for a drive that is not one."""
    network = record.get('network') if isinstance(record, dict) else None
    if not isinstance(network, dict) or network.get('transport') != TRANSPORT:
        return None
    return network.get('export')


def checked_record(record, what):
    """The address of the shared folder `record` names, with the record checked whole:
    its identity is the one made from the address and its type one NFS has. None for a
    drive that is not a shared folder. `what`: the setting, for the message."""
    export = export_of(record)
    if export is None:
        return None
    parts(export)
    if record.get('uuid') != identity(export) or record.get('fstype') not in FILESYSTEMS:
        raise RuntimeError(
            f'{what} names the shared folder {export}, but its "uuid" or "fstype" was changed by hand. Take '
            f'{what} out of my-config.json and run  sudo bash install.sh  again: setup asks for the folder anew.'
        )
    return export


def record_for(export, fstype):
    """What the settings keep for a shared folder used as a drive."""
    return {'uuid': identity(export), 'fstype': fstype, 'network': {'transport': TRANSPORT, 'export': export}}


# --- Mounting -----------------------------------------------------------------------

# hard: a write waits for a NAS that stopped answering, and goes on when it is back
# (with soft it would fail half-way, and a backup or a download would keep a cut-off
# file). nodev, nosuid: nothing on a shared folder is a device or runs as root.
OPTIONS = 'hard,nodev,nosuid'
# In /etc/fstab: mounted once the network is up (_netdev), never holding up the start
# (nofail), and mounted when first used after the NAS was away (automount); an attempt
# gives up after 30 seconds instead of making whatever asked wait for minutes.
AT_START = '_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=30s'


def options(fstype):
    """The mount options of a shared folder mounted as `fstype` (nfs4, or nfs for
    version 3): the version it was tried out with, so it is the same one at every start."""
    return f"nfsvers={'3' if fstype == 'nfs' else '4'},{OPTIONS}"


def fstab_line(export, mountpoint, fstype):
    """The line that mounts the media drive's shared folder at every start."""
    if any(c.isspace() for c in mountpoint):
        raise RuntimeError(
            f'A drive cannot open at a folder with a space in its name: {mountpoint}. Change that folder in '
            'my-config.json, then run setup again.'
        )
    return f'{export} {mountpoint} nfs {options(fstype)},{AT_START} 0 0'


def own_line(fields):
    """These fields of an /etc/fstab line are one NekoServer wrote for a shared folder."""
    return (
        len(fields) == 6
        and fields[2] == 'nfs'
        and fields[4:] == ['0', '0']
        and fields[3] in tuple(f'{options(fstype)},{AT_START}' for fstype in FILESYSTEMS)
    )


def mounted(found):
    """(identity, type) of a mounted shared folder from findmnt's "FSTYPE SOURCE" (its
    UUID column is empty for one), or None when what is mounted is not a shared folder."""
    fields = (found or '').split()
    if len(fields) == 2 and fields[0] in FILESYSTEMS:
        return identity(fields[1]), fields[0]
    return None


# --- Finding the shared folders -------------------------------------------------------


def run_tool(argv, timeout=60, run=subprocess.run):
    """A tool run with its messages in English: mount_refused reads mount.nfs's."""
    return run(argv, capture_output=True, text=True, timeout=timeout, check=False, env=in_english())


def answers(host, timeout=5, port=PORT):
    """Something answers on the NAS's NFS port (a connection opened and closed again)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def this_pc(host, port=PORT):
    """This server's address as the NAS sees it (the one its NFS permissions must allow), or
    '' when it can't be told. No packet is sent: a UDP socket is only pointed at the NAS."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((host, port))
            return probe.getsockname()[0]
    except OSError:
        return ''


def shared_folders(host, run=subprocess.run, left_out=None):
    """The folders the NAS says it shares: [(folder, who may use it)], from `showmount -e`.
    Empty when it gives no list: a NAS that speaks only NFS version 4 has none to give,
    and the folder is then typed as the NAS's own page shows it. `left_out` (a list)
    gets the folders it shares that NekoServer cannot use (see `listed`)."""
    try:
        done = run_tool(['showmount', '-e', '--no-headers', host], 30, run)
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode:
        return []
    return listed(done.stdout, left_out)


def listed(text, left_out=None):
    """showmount's lines ("/volume1/media 192.168.1.0/24,192.168.1.30") as [(folder,
    who)]; a folder NekoServer could not name in /etc/fstab (a space in it, a letter
    other than A to Z) is left out, and added to `left_out` when given, so setup can say
    why it is not offered (a folder such as "/volume1/My Films" is never silently missing)."""
    found = []
    for line in text.splitlines():
        # The folder, then who may use it (one word, the last on the line).
        folder, _, who = line.strip().rpartition(' ')
        folder = folder.strip().rstrip('/')
        if FOLDER.fullmatch(folder):
            found.append((folder, who))
        elif folder and left_out is not None:
            left_out.append(folder)
    return found


# --- Trying a shared folder out -------------------------------------------------------


class Refused(RuntimeError):
    """A shared folder NekoServer cannot use: the reason, and what to change on the NAS."""


# For the test only: a NAS that stops answering in the middle fails the test after
# about half a minute instead of making setup wait for it.
TEST_OPTIONS = 'soft,timeo=100,retrans=2,nodev,nosuid'
TEST_FOLDER = Path('/run/nekoserver-nfs-test')


def tried(export, uid, gid, run=subprocess.run, folder=TEST_FOLDER):
    """The shared folder mounted privately and tried out as root and as the apps' user
    (uid, gid). Returns {'fstype': 'nfs4' or 'nfs', 'size': bytes, 'free': bytes};
    raises Refused with the first thing that would not work, and what to change."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fstype = mount_for_test(export, folder, run)
    try:
        return {'fstype': fstype, **try_out(folder, export, uid, gid)}
    finally:
        if run_tool(['umount', str(folder)], 60, run).returncode:
            run_tool(['umount', '-l', str(folder)], 60, run)
        try:
            folder.rmdir()
        except OSError:
            pass


def mount_for_test(export, folder, run=subprocess.run):
    """Mounted at `folder`: NFS version 4, or 3 when the NAS has no 4. Returns the type
    Linux mounted it as."""
    said = []
    for version, fstype in (('4', 'nfs4'), ('3', 'nfs')):
        mount = ['mount', '-t', 'nfs', '-o', f'nfsvers={version},{TEST_OPTIONS}', export, str(folder)]
        try:
            done = run_tool(mount, 90, run)
        except subprocess.TimeoutExpired:
            said.append('no answer within 90 seconds')
            continue
        if done.returncode == 0:
            return fstype
        lines = (done.stderr or done.stdout or '').strip().splitlines()
        said.append(lines[-1].strip()[:200] if lines else f'exit {done.returncode}')
    raise Refused(mount_refused(export, said))


def mount_refused(export, said):
    """Why the NAS would not let this server mount the folder, with what to change there."""
    host, folder = parts(export)
    words = ' / '.join(dict.fromkeys(said))
    named = {'export': technical(export), 'folder': technical(folder), 'me': address_words(host)}
    low = words.lower()
    if 'access denied' in low or 'permission denied' in low or 'operation not permitted' in low:
        why = NOT_ALLOWED
    elif 'no such file' in low:
        why = NOT_FOUND
    else:
        why = NOT_OPENED
    return ' '.join([filled(why, **named), filled(MOUNT_SAID, said=technical(words))])


def address_words(host):
    """This server as the NAS's settings name it: "this server (192.168.1.30)"."""
    me = this_pc(host)
    return filled('this server ({address})', address=technical(me)) if me else 'this server'


# Why a shared folder did not open, by what mount said.
NOTHING_TOUCHED = 'Setup changed no drive and none of your files.'  # tools for the NAS may be installed by then
AGAIN = 'then run setup again. ' + NOTHING_TOUCHED
NOT_ALLOWED = (
    'The NAS does not allow this server to open {export}. On the NAS, allow {me} to use that shared folder over NFS, with '
    'read and write access, ' + AGAIN
)
NOT_FOUND = (
    'The NAS has no shared folder {folder}, so setup could not open {export}. On the NAS, look up the full path of the '
    'folder in its NFS settings (such as /volume1/media), then run setup again and type that. ' + NOTHING_TOUCHED
)
NOT_OPENED = (
    'Setup could not open {export}. On the NAS, check that NFS is switched on (version 4, or 3) and that {me} may use that '
    'shared folder, ' + AGAIN
)
MOUNT_SAID = 'mount said: {said}'


def try_out(folder, export, uid, gid, as_user=None):
    """Every check, in a folder of NekoServer's own made for it and removed after: only
    once this call made it, so one already there under its name is never removed."""
    spot = Path(folder) / f'.nekoserver-check-{os.getpid()}'
    try:
        spot.mkdir(mode=0o755)
    except FileExistsError:
        raise Refused(
            f'Setup tests a shared folder in a small folder of its own, but {export} already has one with that name '
            f'({spot.name}). Setup left it as it is. Remove it if you do not need it, {AGAIN}'
        ) from None
    except OSError as exc:
        raise not_written(exc, export) from None
    try:
        root_writes(spot, export)
        owner_kept(spot, export, uid, gid)
        apps_user_works(spot, export, uid, gid, as_user or run_as)
        return room(folder, export)
    finally:
        shutil.rmtree(spot, ignore_errors=True)


def not_written(exc, export):
    """The refusal for a write to the shared folder that failed."""
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return Refused(
            filled(
                'This server may open {export}, but not write to it, so it cannot be used as a drive. On the NAS, give '
                '{me} read and write access in the NFS permissions of that shared folder, and do not turn its '
                'administrator into a guest ("root squash"), {again} The error: {error}',
                export=technical(export),
                me=address_words(parts(export)[0]),
                again=AGAIN,
                error=technical(exc.strerror),
            )
        )
    return Refused(
        f'Setup could not write a test file to {export}, so it cannot be used as a drive. Check the NAS and its disks, '
        f'{AGAIN} The error: {exc.strerror}'
    )


def root_writes(spot, export):
    """Root writes a file in the check's folder (made by try_out), reads it back, and still owns it."""
    try:
        note = spot / 'root-file'
        with note.open('wb') as out:
            out.write(CONTENT)
            out.flush()
            os.fsync(out.fileno())
        back = note.read_bytes()
    except OSError as exc:
        raise not_written(exc, export) from None
    if back != CONTENT:
        raise Refused(
            f'A test file written to {export} did not read back the same, so files there would not be safe. Check the NAS '
            f'and its disks, {AGAIN}'
        )
    # Setup runs as root: on a NAS that squashes root the file belongs to its guest account.
    if note.stat().st_uid != os.geteuid():
        raise Refused(squashed(export))


CONTENT = b'NekoServer checks that this shared folder keeps files as they are written\n'


def squashed(export):
    return (
        f'The NAS turns this server\'s administrator (root) into a guest on {export} ("root squash"). A backup '
        'kept there could not record who owns each file, and a restore would give every file to the wrong '
        'account. On the NAS, switch that off for this server in the shared folder\'s NFS permissions (it is called '
        f'"no_root_squash", "Squash: no mapping" or "Maproot user: root", depending on the NAS), {AGAIN}'
    )


def owner_kept(spot, export, uid, gid):
    """A file given to the apps' user stays theirs, with the permissions set on it."""
    mine = spot / 'apps'
    try:
        mine.mkdir(mode=0o700)
        os.chown(mine, uid, gid, follow_symlinks=False)
        os.chmod(mine, 0o2770)  # nosec B103  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions - the apps' own folder on the NAS: owner and the apps' group only
    except OSError as exc:
        if exc.errno in (errno.EPERM, errno.EACCES, errno.EINVAL):
            raise Refused(squashed(export)) from None
        raise Refused(
            f'Setup could not set who owns a test folder on {export}, which the apps need. Check the NAS, {AGAIN} The '
            f'error: {exc.strerror}'
        ) from None
    seen = mine.stat()
    if (seen.st_uid, seen.st_gid) != (uid, gid):
        raise Refused(
            f'The NAS does not keep who owns a file on {export}: a test folder given to the account of the apps '
            f'({uid}:{gid}) came back as {seen.st_uid}:{seen.st_gid}. It stores every file as one account ("all squash" '
            'or "map all users"). On the NAS, switch that off for this server in the shared folder\'s NFS permissions, '
            f'{AGAIN}'
        )
    if seen.st_mode & 0o7777 != 0o2770:
        raise Refused(
            f'The NAS does not keep the permissions of a file on {export} (set to 2770, read back as '
            f'{seen.st_mode & 0o7777:o}). Most likely it is on a disk formatted for Windows (NTFS, exFAT or FAT). Share a '
            f'folder on a volume of the NAS formatted for Linux (ext4, Btrfs, XFS or ZFS), {AGAIN}'
        )


# What the apps' user does there, in a process of its own running as that user. It says
# one word for what failed (below), or "ok".
AS_THE_APPS = r"""
import fcntl, os, sys
folder, uid, gid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
path = os.path.join(folder, 'apps-file')
try:
    with open(path, 'wb') as out:
        out.write(b'written by the apps\n')
        out.flush()
        os.fsync(out.fileno())
    with open(path, 'rb') as back:
        if back.read() != b'written by the apps\n':
            sys.exit('read')
except OSError as exc:
    sys.exit('write ' + (exc.strerror or str(exc)))
seen = os.stat(path)
if (seen.st_uid, seen.st_gid) != (uid, gid):
    sys.exit('owner %d:%d' % (seen.st_uid, seen.st_gid))
held = open(path, 'rb')
try:
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError as exc:
    sys.exit('lock ' + (exc.strerror or str(exc)))
child = os.fork()
if child == 0:
    # Another program asking for the same lock must be told it is taken.
    try:
        fcntl.flock(open(path, 'rb'), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os._exit(0)
    except OSError:
        os._exit(2)
    os._exit(1)
_, status = os.waitpid(child, 0)
if os.waitstatus_to_exitcode(status) != 0:
    sys.exit('shared')
print('ok')
"""


def run_as(uid, gid, folder, run=subprocess.run):
    """The apps' user's part of the test: (what it said, '' when all is well)."""
    try:
        done = run(
            [sys.executable, '-I', '-c', AS_THE_APPS, str(folder), str(uid), str(gid)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            user=uid,
            group=gid,
            extra_groups=[],
        )
    except subprocess.TimeoutExpired:
        return 'lock no answer within 90 seconds'
    if done.returncode == 0 and done.stdout.strip() == 'ok':
        return ''
    said = (done.stderr or done.stdout or '').strip().splitlines()
    return said[-1] if said else f'stopped (exit {done.returncode})'


def apps_user_works(spot, export, uid, gid, as_user):
    """The apps' user writes a file of its own, reads it back, owns it, and can lock it."""
    said = as_user(uid, gid, spot / 'apps')
    if not said:
        return
    kind, _, detail = said.partition(' ')
    if kind == 'owner':
        raise Refused(
            f'A test file the account of the apps ({uid}:{gid}) wrote to {export} belongs to {detail} there: the NAS '
            'maps every account to one of its own ("all squash" or "map all users"). On the NAS, switch that off for '
            f'this server in the shared folder\'s NFS permissions, {AGAIN}'
        )
    if kind in ('lock', 'shared'):
        why = detail or 'a lock one program held was given to another as well'
        raise Refused(
            f'File locks do not work on {export}. The apps and the backups need them, so that two programs never write '
            'one file at once. On the NAS, switch on NFS version 4 (4.1 where it is offered), or its lock service for '
            f'version 3 (NLM, "lockd"), {AGAIN} The error: {why}'
        )
    raise Refused(
        f'The account of the apps ({uid}:{gid}) could not use a test folder of its own on {export}. On the NAS, check the '
        'shared folder\'s NFS permissions, and that its top level lets other accounts pass (permissions 755), '
        f'{AGAIN} The error: {said}'
    )


def room(folder, export):
    """The size and the free space the NAS reports, when they make sense."""
    seen = os.statvfs(folder)
    size, free = seen.f_blocks * seen.f_frsize, seen.f_bavail * seen.f_frsize
    if size <= 0 or free > size or size >= 2**62:
        raise Refused(
            f'The NAS gives no size that makes sense for {export} ({size} bytes, {free} free), so NekoServer could not '
            f'tell when it is full. Check the shared folder and its quota on the NAS, {AGAIN}'
        )
    return {'size': size, 'free': free}
