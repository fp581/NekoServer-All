"""How often the rules about a drive's counters would accuse a healthy drive, and how many
failures they would have seen coming, over one quarter of Backblaze's published readings:
one a day of about 300,000 hard drives, with the day each one failed.

    python3 lab/check_drive_rules.py https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q3_2025.zip

Run by hand before a release that changes a threshold in runtime/src/drive_history.rs. The
rules are written a second time here, for one reading a day: a change there is made here too.
The archive (about 1 GB) is read over the network as it is needed, and nothing is written.
SSDs are few in this data, and there are no self-tests in it, so it proves nothing about those.
"""

import argparse
import collections
import io
import urllib.request
import zipfile

# drive_history.rs: the days in which growth counts, and the thresholds.
DAMAGE_DAYS = 30
CABLE_DAYS = 7
MANY_UNREADABLE = 10
MANY_REPLACED = 50
REPLACED_OFTEN = 3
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

    __slots__ = ('counters', 'unreadable_since', 'many_since', 'old_replaced', 'first')

    def __init__(self, day, counts):
        self.counters = {name: Grown(count) for name, count in counts.items()}
        self.unreadable_since = self.many_since = None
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
        self.unreadable_since = (self.unreadable_since or day) if places else None
        self.many_since = (self.many_since or day) if places >= MANY_UNREADABLE else None
        self.judge(day, places)

    def judge(self, day, places):
        month = day - DAMAGE_DAYS
        unreadable, lost, replaced = (self.grew(name, month) for name in ('unreadable', 'uncorrectable', 'replaced'))
        cable = self.grew('cable', day - CABLE_DAYS + 1)
        failing = (
            (self.many_since is not None and day > self.many_since)
            or (len(unreadable) >= 2 and places > 0)
            or len(lost) >= 2
            or len(replaced) >= REPLACED_OFTEN
            or sum(replaced) >= MANY_REPLACED
        )
        signs = (
            (self.unreadable_since is not None and day > self.unreadable_since) or places >= MANY_UNREADABLE,
            bool(lost),
            bool(replaced) or self.old_replaced,
        )
        if failing or sum(signs) > 1:
            self.seen('replace', day)
        elif any(signs):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archive', help="the address of one quarter's archive, or its file")
    given = parser.parse_args().archive
    source = io.BufferedReader(Remote(given), BLOCK) if given.startswith('https://') else given
    drives, failures, days, today = {}, {}, 0, 0
    with zipfile.ZipFile(source) as archive:
        for today, serial, failed, counts in read_days(archive):
            days += 1
            drive = drives.get(serial)
            if drive is None:
                drives[serial] = Drive(today, counts)
            elif counts:
                drive.read(today, counts)
            if failed:
                failures[serial] = today
    report(drives, failures, days, today + 1)


def report(drives, failures, days, quarter):
    healthy = [drive for serial, drive in drives.items() if serial not in failures]
    years = days / 365.0
    print(f'\n{len(drives)} drives over {quarter} days ({years:.0f} drive years), {len(failures)} failed')
    for level in LEVELS:
        accused = sum(drive.first[level] is not None for drive in healthy)
        rate = f'1 in {years / accused:.0f}' if accused else 'none'
        print(f'{level}: {accused} drives that did not fail ({rate} a year)')
    warned = collections.Counter()
    for serial, failed_on in failures.items():
        first = drives[serial].first
        said = [level for level in LEVELS if first[level] is not None]
        before = [level for level in said if first[level] < failed_on]
        warned['replace' if 'replace' in before else 'watch' if 'watch' in before else 'nothing'] += 1
    for what, number in warned.most_common():
        print(f'said before the day it failed: {what}: {number} of {len(failures)}')


if __name__ == '__main__':
    main()
