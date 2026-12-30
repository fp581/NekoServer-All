"""Whether a disk is proven empty: the one place that decides it, for a disk setup may prepare.

"Empty" is what is left when every question about the disk has a clear answer, and each answer
is no (why_not_empty). A question without a clear answer counts as "not empty", and so does a
disk its maker already formatted: a person's files are worth more than a step saved.

1. Linux sees a bare disk of this computer (why_not_bare, over storage_jobs.describe's row).
2. No tool finds a trace of a filesystem, a partition table or a set of drives (why_traces).
3. What is on the disk reads as zeros, or as ones, everywhere it is read (why_written). "No
   filesystem" alone does not mean "no files": a disk that lost its partition table in a power
   cut, a whole-disk encrypted drive and a camera recorder's disk all look bare, and are full.

Nothing here writes: the disk is opened for reading only (tests/test_empty_drive.py)."""

import contextlib
import errno
import json
import mmap
import os
import secrets
import subprocess
import time
from typing import NamedTuple

import storage_jobs

# Why a disk is not empty, or may not be prepared: the codes (setup's words: new_drives.WHY).
UNKNOWN = 'unknown'  # no serial number of its own
SMALL = 'small'
IN_USE = 'in_use'
NETWORK = 'network'
CARD = 'card'
READ_ONLY = 'read_only'
SET = 'set'  # RAID, LVM, ZFS, or an encrypted drive
FORMATTED = 'formatted'
DIVIDED = 'divided'  # partitions, none with a filesystem
WRITTEN = 'written'
UNREADABLE = 'unreadable'
SLOW = 'slow'

# storage_jobs.refusal's codes that have a word of their own here; every other one is a disk in use.
REFUSED = {'unknown': UNKNOWN, 'small': SMALL, 'signature': SET, 'mirror_member': SET}

# How a disk of this computer itself is connected, as lsblk says it. None: lsblk does not say it
# for a virtual machine's disk or one behind a RAID card. A disk over the network (iscsi, fc, nbd)
# may be in use by another computer.
LOCAL = (None, '', 'ata', 'sata', 'sas', 'spi', 'usb', 'nvme', 'virtio')
CARD_NAME = 'mmcblk'  # Linux's name for an SD card or eMMC

MIB = 2**20
CHUNK = MIB  # read at once at both ends of the disk
HEAD = 2**30  # partition tables, the start of every filesystem, and ext4's first spare lists
TAIL = 64 * MIB  # GPT's second table, and the notes of RAID and ZFS
SAMPLES = 2048  # places read between the two, at even distances
SAMPLE = 64 * 2**10
BLANKS = (b'\x00', b'\xff')  # what an unwritten disk reads as: zeros, or an SSD's ones

BLKID_FOUND_NOTHING = 2  # blkid --probe's exit code for it; 8 is "several signs at once"
NOT_A_MEMBER = 1  # mdadm --examine's and cryptsetup isLuks's exit code for "no"
TOOL_SECONDS = 60
READ_SECONDS = 180  # a drive slower than this is not offered, so setup never looks stuck


class Traces(NamedTuple):
    """What the tools that look for traces answered; None for a tool that gave no clear answer."""

    blkid: int | None  # the exit code of blkid --probe
    wipefs: list | None  # the signatures wipefs found
    others: tuple = ()  # the exit codes of the second opinions installed here


def why_not_empty(disk, traces, written, minimum_bytes):
    """Why a disk is not proven empty (a code above), or None when it is: the whole rule.
    `disk`: its storage_jobs.describe row; `traces`: what the tools answered (Traces);
    `written`: what reading it said (why_written's answer)."""
    return why_not_bare(disk, minimum_bytes) or why_traces(traces) or written


def why_not_bare(disk, minimum_bytes):
    """Why Linux does not see a bare disk of this computer that nothing uses, or None."""
    refused = storage_jobs.refusal(disk, minimum_bytes)
    if refused:
        return REFUSED.get(refused['code'], IN_USE)
    if disk.get('tran') not in LOCAL:
        return NETWORK
    if str(disk.get('dev')).startswith(CARD_NAME):
        return CARD
    if disk.get('read_only') is not False:
        return READ_ONLY
    if disk.get('filesystems') != []:
        return FORMATTED
    return None if disk.get('partitions') == 0 else DIVIDED


def why_traces(traces):
    """WRITTEN unless each tool answered, clearly, that it found nothing; None then."""
    clear = (
        traces.blkid == BLKID_FOUND_NOTHING
        and traces.wipefs == []
        and all(code == NOT_A_MEMBER for code in traces.others)
    )
    return None if clear else WRITTEN


def parts_to_read(size, moved):
    """(start, length) of each part of a disk of `size` bytes that is read: its first HEAD, its
    last TAIL, and SAMPLES places between them, all moved by `moved` (0 to 1) of their distance."""
    head_end = min(HEAD, size)
    tail_start = max(head_end, (size - TAIL) // CHUNK * CHUNK)
    for start in (*range(0, head_end, CHUNK), *range(tail_start, size, CHUNK)):
        yield start, min(CHUNK, size - start)
    between = tail_start - head_end
    for n in range(SAMPLES if between else 0):
        yield head_end + int((n + moved) * between / SAMPLES) // SAMPLE * SAMPLE, SAMPLE


def why_written(read, size, moved=0.0, late=lambda: False):
    """Why the disk does not read as never written, or None: every part read is zeros, or every
    part is ones. `read(start, length)`: the bytes there; `late()`: the time is up."""
    blank = None
    for start, length in parts_to_read(size, moved):
        if late():
            return SLOW
        try:
            found = read(start, length)
        except OSError:
            return UNREADABLE
        if len(found) != length:
            return UNREADABLE
        blank = blank or found[:1]
        if blank not in BLANKS or found != blank * length:
            return WRITTEN
    return None if blank else UNREADABLE  # nothing was read: nothing is known


# ---- asking the disk itself --------------------------------------------------------------


def look(disk, minimum_bytes):
    """Why this disk (a storage_jobs.describe row) is not proven empty, or None. A disk Linux
    already shows something on is not opened at all."""
    why = why_not_bare(disk, minimum_bytes)
    if why:
        return why
    traces = traces_on(disk['path'])
    # A disk with a trace is not read through: the answer is known.
    written = why_traces(traces) or written_on(disk['path'], disk['size_bytes'])
    return why_not_empty(disk, traces, written, minimum_bytes)


def answer(argv):
    """(exit code, output) of a tool that only looks, or (None, '') when it did not answer."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=TOOL_SECONDS, check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, ''
    return done.returncode, done.stdout


def traces_on(path):
    """What the tools find on the disk (Traces). mdadm and cryptsetup are asked where they are
    installed: blkid and wipefs know their signs already."""
    import shutil

    second = (('mdadm', '--examine', path), ('cryptsetup', 'isLuks', path))
    return Traces(
        blkid=answer(['blkid', '--probe', path])[0],
        wipefs=signatures(*answer(['wipefs', '--no-act', '--json', path])),
        others=tuple(answer(list(argv))[0] for argv in second if shutil.which(argv[0])),
    )


def signatures(code, said):
    """The signatures wipefs lists, or None when it gave no clear answer. For a disk with none
    it prints an empty list or, in some releases, nothing."""
    if code != 0:
        return None
    if not said.strip():
        return []
    try:
        found = json.loads(said)
    except ValueError:
        return None
    listed = found.get('signatures') if isinstance(found, dict) else None
    return listed if isinstance(listed, list) else None


def written_on(path, size):
    """why_written of the disk itself: opened for reading alone, past Linux's cache (O_DIRECT),
    and only while nothing else holds it (O_EXCL)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_EXCL | os.O_DIRECT | os.O_CLOEXEC)
    except OSError as error:
        return IN_USE if error.errno == errno.EBUSY else UNREADABLE
    ends = time.monotonic() + READ_SECONDS
    try:
        # O_DIRECT reads into memory that starts at a page: an anonymous map does.
        with contextlib.closing(mmap.mmap(-1, CHUNK)) as room:

            def read(start, length):
                with memoryview(room) as whole, whole[:length] as part:
                    return part[: os.preadv(fd, [part], start)].tobytes()

            moved = secrets.randbelow(SAMPLES) / SAMPLES
            return why_written(read, size, moved, late=lambda: time.monotonic() > ends)
    finally:
        os.close(fd)
