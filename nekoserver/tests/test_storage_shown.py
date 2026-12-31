"""An erase goes on only while the disk holds what the page showed of it.

The Drives page offers "Erase and prepare" (and a mirror's replacement) from the last look
(look.json), which says whether each disk is blank and what is on it. A disk shown blank may have
been formatted on another PC since and plugged back in: the server compares the disk as it is now
with the look before it erases anything, by the look's own fields (`blank`, `contents`), never by
the words it shows; a look an older release wrote, without them, is read by its words."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage_jobs  # noqa: E402
from tests.test_storage_jobs import Jobs, last_result  # noqa: E402
from tests.test_storage_refusals import TB4, disk, part, world  # noqa: E402

BLANK = disk('sdc', serial='S-AAAA', size=TB4)
FORMATTED = disk('sdc', serial='S-AAAA', size=TB4, children=[part('sdc1', fstype='ntfs', label='Photos', uuid='u-pc')])
# How a release before the look's `blank` and `contents` wrote a blank disk's row.
OLD_BLANK_ROW = {
    'serial': 'S-AAAA',
    'size_bytes': TB4,
    'model': 'WDC WD40EFRX',
    'dev': 'sdc',
    'offer': 'erase',
    'refused': None,
    'confirm_words': '4 TB AAAA',
    'on_it': 'Nothing: the disk is blank.',
    'fs': False,
    'drive': None,
    'can_release': False,
    'why_not': None,
}


class ShownTests(Jobs):
    def setUp(self):
        super().setUp()
        self.now = BLANK
        patch = mock.patch.object(storage_jobs, 'world_now', self.world_now)
        patch.start()
        self.addCleanup(patch.stop)
        self.erased = []
        for patch in (
            mock.patch.object(storage_jobs, 'erase', self.erase_now),
            mock.patch.object(storage_jobs, 'add_drive'),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def world_now(self, config):
        """The drives as they are now: self.now, which a test changes."""
        return world(self.now)

    def erase_now(self, by_id, *given, journal, **named):
        """The one erase, as it tells the job what it made (no disk is touched)."""
        self.erased.append(by_id)
        journal({'phase': 'format', 'uuid': 'u-made', 'partuuid': 'p-made'})

    def row(self, lsblk):
        return storage_jobs.describe(dict(world(lsblk), named={}))[0]

    def asked(self):
        return {k: self.row(self.now)[k] for k in ('by_id', 'serial', 'size_bytes')}

    def shown(self, lsblk, old=False):
        """The look the page showed, of the disk as `lsblk` has it (`old`: as an older release wrote it)."""
        if not old:
            self.page_showed(lsblk)
            return
        entry = dict(OLD_BLANK_ROW, by_id=self.row(lsblk)['by_id'])
        storage_jobs.write_state(storage_jobs.LOOK, {'at': 1, 'disks': [entry]}, self.root / 'state')

    def erase(self):
        return self.run_job('use', how='erase', disk=self.asked(), confirm='4 TB AAAA')

    def assert_refused(self, code):
        self.assertEqual(code, 1)
        result = last_result(self.root)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('Nothing was erased', result['message'])
        self.assertEqual(result['promise'], 'nothing_erased', 'by its code too')
        self.assertEqual(result['advice'], 'Press Scan for drives.')
        self.assertEqual(self.erased, [])

    def test_a_disk_shown_blank_and_blank_now_is_erased(self):
        for old in (False, True):
            with self.subTest(old_look=old):
                self.erased.clear()
                self.shown(BLANK, old=old)
                self.erase()
                self.assertEqual(len(self.erased), 1, last_result(self.root))

    def test_a_disk_shown_blank_and_formatted_since_is_never_erased(self):
        for old in (False, True):
            with self.subTest(old_look=old):
                self.shown(BLANK, old=old)
                self.now = FORMATTED
                self.assert_refused(self.erase())

    def test_a_disk_whose_files_changed_since_it_was_shown_is_never_erased(self):
        self.shown(FORMATTED)
        self.now = disk('sdc', serial='S-AAAA', size=TB4, children=[part('sdc1', fstype='ext4', uuid='u-other')])
        self.assert_refused(self.erase())

    def test_a_disk_the_page_never_showed_is_never_erased(self):
        self.assert_refused(self.erase())

    def test_what_the_page_shows_of_a_disk_can_be_said_in_any_words(self):
        """The look's words for what is on a disk are only for people: in other words, a blank disk
        shown blank is still erased, and one formatted since is still refused."""
        with mock.patch.object(storage_jobs, 'on_it', return_value='Rien: le disque est vide.'):
            self.shown(BLANK)
        self.erase()
        self.assertEqual(len(self.erased), 1, last_result(self.root))
        self.now = FORMATTED
        self.erased.clear()
        self.assert_refused(self.erase())

    def test_the_mirrors_erase_is_checked_the_same_way(self):
        fake = mock.Mock(
            Context=lambda **named: named, run_job=lambda request, ctx: {'state': 'done', 'message': 'In.'}
        )
        with mock.patch.dict(sys.modules, mirror_add=fake):
            self.shown(BLANK)
            self.now = FORMATTED
            code = self.run_job('mirror_add', array='md-md0', disk=self.asked(), confirm='4 TB AAAA')
        self.assertEqual(code, 1)
        self.assertEqual(last_result(self.root)['advice'], 'Press Scan for drives.')

    def test_the_look_says_whether_a_disk_is_blank_apart_from_its_words(self):
        blank = storage_jobs.disk_entry(self.config, self.row(BLANK), 0, [])
        formatted = storage_jobs.disk_entry(self.config, self.row(FORMATTED), 0, [])
        self.assertEqual((blank['blank'], formatted['blank']), (True, False))
        self.assertEqual(blank['on_it'], 'Nothing: the disk is blank.')
        self.assertNotEqual(blank['contents'], formatted['contents'])
