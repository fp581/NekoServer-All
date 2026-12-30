"""How often the rules about a drive's counters would accuse a healthy drive, and how many
failures they would have seen coming, over one quarter of Backblaze's published readings:
one a day of about 300,000 hard drives, with the day each one failed.

    python3 lab/check_drive_rules.py https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q3_2025.zip

Run by hand before a release that changes a threshold in runtime/src/drive_history.rs. The
rules are written a second time here, for one reading a day: a change there is made here too.
The archive (about 1 GB) is read over the network as it is needed, and nothing is written unless
--keep asks for it.
SSDs are few in this data, and there are no self-tests in it, so it proves nothing about those.
"""

import argparse
import collections
import io
import json
import urllib.request
import zipfile
from pathlib import Path

# drive_history.rs: the days in which growth counts, and the thresholds.
DAMAGE_DAYS = 30
CABLE_DAYS = 7
MANY_UNREADABLE = 10
FAILING_LOST = 150
FAILING_LOST_AND_UNREADABLE = 50
FAILING_UNREADABLE = 500
FAILING_REPLACED = 20
REPLACED_BEFORE = 100
CABLE_ERRORS = 10
CABLE_ERRORS_A_DAY = 100
HIGHEST_COUNT = 2**32 - 1

COLUMNS = {'replaced': 5, 'uncorrectable': 187, 'pending': 197, 'offline': 198, 'cable': 199}
LEVELS = ('watch', 'replace', 'cable')
BLOCK = 8 * 1024 * 1024


class Remote(io.RawIOBase):
    """A file on a web server, read by ranges."""

    def __init__(self, url):
        self.url, self.at = url, 0
        with urllib.request.urlopen(urllib.request.Request(url, method='HEAD'), timeout=60) as answer:
            self.size = int(answer.headers['Content-Length'])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence=io.SEEK_SET):
        self.at = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self.at, io.SEEK_END: self.size}[whence]
        return self.at

    def readinto(self, buffer):
        if self.at >= self.size:
            return 0
        last = min(self.at + len(buffer), self.size) - 1
        request = urllib.request.Request(self.url, headers={'Range': f'bytes={self.at}-{last}'})
        with urllib.request.urlopen(request, timeout=120) as answer:
            data = answer.read()
        buffer[: len(data)] = data
        self.at += len(data)
        return len(data)


class Grown:
    """The days on which one counter rose above everything seen before, and by how much."""

    __slots__ = ('highest', 'days')

    def __init__(self, count):
        self.highest, self.days = count, ()

    def note(self, day, count):
        if count > self.highest:
            self.days += ((day, count - self.highest),)
            self.highest = count

    def since(self, first):
        return [by for day, by in self.days if day >= first]


class Drive:
    """One drive's history, judged each day as drive_history.rs does."""

    __slots__ = ('counters', 'unreadable_since', 'old_replaced', 'first')

    def __init__(self, day, counts):
        self.counters = {name: Grown(count) for name, count in counts.items()}
        self.unreadable_since = None
        self.old_replaced = counts.get('replaced', 0) >= REPLACED_BEFORE
        self.first = dict.fromkeys(LEVELS)

    def grew(self, name, first):
        counter = self.counters.get(name)
        return counter.since(first) if counter and counter.days else []

    def read(self, day, counts):
        for name, count in counts.items():
            if name in self.counters:
                self.counters[name].note(day, count)
            else:
                self.counters[name] = Grown(count)
        places = counts.get('unreadable', 0)
        if not places:
            self.unreadable_since = None
        elif self.unreadable_since is None:
            self.unreadable_since = day
        self.judge(day, places)

    def judge(self, day, places):
        month = day - DAMAGE_DAYS
        unreadable, lost, replaced = (self.grew(name, month) for name in ('unreadable', 'uncorrectable', 'replaced'))
        cable = self.grew('cable', day - CABLE_DAYS + 1)
        failing = (
            sum(lost) >= FAILING_LOST
            or (unreadable and sum(lost) >= FAILING_LOST_AND_UNREADABLE)
            or (sum(unreadable) >= FAILING_UNREADABLE and sum(replaced) >= FAILING_REPLACED)
        )
        for_a_day = self.unreadable_since is not None and day > self.unreadable_since
        if failing:
            self.seen('replace', day)
        elif for_a_day or places >= MANY_UNREADABLE or lost or replaced or self.old_replaced:
            self.seen('watch', day)
        elif ((len(cable) > 1 and sum(cable) >= CABLE_ERRORS) or max(cable, default=0) >= CABLE_ERRORS_A_DAY) and not (
            unreadable or lost or replaced
        ):
            self.seen('cable', day)

    def seen(self, level, day):
        if self.first[level] is None:
            self.first[level] = day


def counts_of(row, places):
    """The counters of one row, by what they are; those the drive does not have left out."""
    found = {}
    for name, place in places.items():
        text = row[place]
        if text:
            count = int(float(text))
            if count <= HIGHEST_COUNT:
                found[name] = count
    unreadable = [found.pop(name) for name in ('pending', 'offline') if name in found]
    if unreadable:
        found['unreadable'] = max(unreadable)
    return found


def read_days(archive):
    """(day, serial number, whether it failed that day, its counters), day after day."""
    names = sorted(n for n in archive.namelist() if n.endswith('.csv') and '__MACOSX' not in n)
    for day, name in enumerate(names):
        with archive.open(name) as raw:
            lines = io.TextIOWrapper(raw, encoding='utf-8')
            header = next(lines).rstrip('\n').split(',')
            serial, failed = header.index('serial_number'), header.index('failure')
            places = {what: header.index(f'smart_{number}_raw') for what, number in COLUMNS.items()}
            for line in lines:
                row = line.rstrip('\n').split(',')
                if len(row) == len(header):
                    yield day, row[serial], row[failed] == '1', counts_of(row, places)
        print(f'{name} read', flush=True)


def collected(archive):
    """What is needed of a quarter: each drive's first and last day, the day it failed, and for
    one that ever counted anything the days on which its counters changed."""
    seen, failures, changes = {}, {}, {}
    for day, serial, failed, counts in read_days(archive):
        seen.setdefault(serial, [day, day])[1] = day
        rows = changes.get(serial)
        if counts and (rows[-1][1] != counts if rows else any(counts.values())):
            changes.setdefault(serial, []).append([day, counts])
        if failed:
            failures[serial] = day
    return {'seen': seen, 'failures': failures, 'changes': changes}


def judged(quarter):
    """Each drive that ever counted anything, judged on every day it was there."""
    drives = {}
    for serial, rows in quarter['changes'].items():
        first, last = quarter['seen'][serial]
        changed = {day: counts for day, counts in rows}
        # Nothing was counted before the first change.
        counts = changed.get(first) or dict.fromkeys(rows[0][1], 0)
        drive = drives[serial] = Drive(first, counts)
        for day in range(first, last + 1):
            counts = changed.get(day, counts)
            drive.read(day, counts)
    return drives


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archive', help="the address of one quarter's archive, or its file, or a file --keep made")
    parser.add_argument('--keep', help='a file to keep what is needed of the archive in, for another run')
    asked = parser.parse_args()
    given = asked.archive
    if given.endswith('.json'):
        quarter = json.loads(Path(given).read_text())
    else:
        source = io.BufferedReader(Remote(given), BLOCK) if given.startswith('https://') else given
        with zipfile.ZipFile(source) as archive:
            quarter = collected(archive)
    if asked.keep:
        Path(asked.keep).write_text(json.dumps(quarter))
    report(judged(quarter), quarter)


def report(drives, quarter):
    """How often each level was said of a drive that did not fail in the quarter, and what was
    said before each failure. A drive that failed later counts as one that did not, so the
    first number is higher than the truth."""
    seen, failures = quarter['seen'], quarter['failures']
    years = sum(last - first + 1 for first, last in seen.values()) / 365.0
    print(f'{len(seen)} drives, {years:.0f} drive years, {len(failures)} failed')
    for level in LEVELS:
        said = sum(drive.first[level] is not None for serial, drive in drives.items() if serial not in failures)
        rate = f'1 in {years / said:.0f}' if said else 'none'
        print(f'{level}: said of {said} drives that did not fail ({rate} a year)')
    before = collections.Counter()
    for serial, failed_on in failures.items():
        first = drives[serial].first if serial in drives else {}
        warned = [level for level in ('replace', 'watch') if first.get(level) is not None and first[level] < failed_on]
        before[warned[0] if warned else 'nothing'] += 1
    for what, number in before.most_common():
        print(f'before the day it failed: {what}: {number} ({100 * number / len(failures):.0f}%)')


if __name__ == '__main__':
    main()
