"""The Drives page of a mirror that lost a drive: which drive to take out and which to leave
in, every way NekoServer is not certain, and the light of the drive's bay (known_drives.rs
and bays.rs give the rows)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import time
import unittest

from test_dashboard_page import NODE
from test_drives_page import drives

RED = {'model': 'WDC WD40EFRX', 'serial': 'WD-WCC7K1234567', 'size_bytes': 4000787030016, 'by_id': 'ata-RED'}
WOLF = {'model': 'ST4000VN008', 'serial': 'ZDH0ABCD', 'size_bytes': 4000787030016, 'by_id': 'ata-WOLF'}
WOLF_SAID = 'ST4000VN008, 4.0 TB, serial number ZDH0ABCD'
TAKE_OUT = 'The drive to take out'
SHUT_DOWN = 'Before you take a drive out: shut your server down'
CASE = 'The serial number NekoServer sees may belong to the USB case, not to the drive inside it.'
BLINK = 'drive-blink-on'
STOP = 'drive-blink-stop-off'


def mirror(status='degraded', **more):
    return {
        'id': 'md-md0',
        'name': 'RAID1 array md0',
        'holds_names': ['Media drive'],
        'status': status,
        'layout': 'raid1',
        'reason': 'why',
        'working': [WOLF],
        **more,
    }


def shown(row, **more):
    """The page as it is drawn from readings older than any press."""
    said = drives({'arrays': [row], 'generated_at': time.time() - 3600}, **more)
    # A size keeps its unit on its line (bytes in app.js).
    return {**said, 'page': said['page'].replace('\u00a0', ' ')}


def keys(said):
    return [key for key, _ in said['controls']]


@unittest.skipUnless(NODE, 'node is not installed')
class NamedDriveTests(unittest.TestCase):
    def test_the_failed_drive_is_named_and_the_other_one_is_left_in(self):
        said = shown(mirror(failed=[RED]))['page']
        for words in (
            TAKE_OUT,
            'WDC WD40EFRX, 4.0 TB',
            'WD-WCC7K1234567',
            'Leave this one in. It holds your files.',
            WOLF_SAID,
            SHUT_DOWN,
            'Add the replacement drive',
        ):
            self.assertIn(words, said)
        self.assertNotIn('still sees this drive', said)
        self.assertNotIn(CASE, said)

    def test_a_drive_that_still_answers_and_another_that_is_failing_are_said(self):
        said = shown(mirror(failed=[{**RED, 'answers': True, 'case': True}], working=[{**WOLF, 'failing': True}]))
        self.assertIn('A loose cable can cause that too.', said['page'])
        self.assertIn('The other drive also shows signs of failing. Copy what you cannot lose', said['page'])
        self.assertIn(CASE, said['page'])

    def test_nothing_is_taken_out_while_the_new_drive_is_filled(self):
        said = shown(mirror('rebuilding', failed=[RED], progress=40))['page']
        self.assertIn('The drive that failed', said)
        self.assertIn('WD-WCC7K1234567', said)
        self.assertIn('Rebuilding: 40 % done.', said)
        self.assertNotIn(TAKE_OUT, said)
        self.assertNotIn(SHUT_DOWN, said)

    def test_files_without_a_second_copy_need_the_drive_back(self):
        said = shown(mirror(failed=[RED], layout='raid0', no_copies=True, reason='Connect the drive again.'))['page']
        self.assertIn('The drive that failed', said)
        self.assertIn('Connect the drive again.', said)
        for words in (TAKE_OUT, 'Leave this one in', 'Add the replacement drive'):
            self.assertNotIn(words, said)

    def test_a_whole_mirror_names_its_drives(self):
        said = shown(mirror('healthy', working=[RED, WOLF]))['page']
        self.assertIn('Healthy', said)
        self.assertIn('WDC WD40EFRX, 4.0 TB, serial number WD-WCC7K1234567', said)
        self.assertIn(WOLF_SAID, said)
        self.assertNotIn('A mirror lost a drive', said)
        # The readings of an earlier release name no drives: no card.
        self.assertNotIn('Mirrors', shown(mirror('healthy', working=None))['page'])

    def test_the_failed_drive_is_never_its_own_replacement(self):
        offers = {'md-md0': [{'by_id': 'ata-RED', 'ok': True}, {'by_id': 'ata-NEW', 'ok': True}]}
        said = shown(mirror(failed=[RED]), look={'mirror_offers': offers})
        self.assertIn('This is the drive that failed.', said['page'])
        self.assertEqual([label for label, _ in said['buttons']].count('Erase and use as the replacement'), 1)


@unittest.skipUnless(NODE, 'node is not installed')
class NotCertainTests(unittest.TestCase):
    """Each way NekoServer is not certain: it says so, and names no drive to take out."""

    def unsure(self, code, **more):
        said = shown(mirror(unsure=code, **more))['page']
        self.assertNotIn(TAKE_OUT, said)
        self.assertNotIn(SHUT_DOWN, said)
        return said

    def test_a_mirror_that_was_not_noted_lists_what_still_works(self):
        said = self.unsure('no_note')
        self.assertIn('NekoServer did not note this mirror’s drives before one failed', said)
        self.assertIn('This drive still works, so leave it in.', said)
        self.assertIn(WOLF_SAID, said)
        self.assertIn(
            'The failed drive is the one that is not in this list.', self.unsure('no_note', working=[RED, WOLF])
        )

    def test_a_mirror_that_changed_since_lists_what_still_works(self):
        said = self.unsure('changed')
        self.assertIn('This mirror’s drives changed after NekoServer noted them', said)
        self.assertIn(WOLF_SAID, said)

    def test_drives_with_one_serial_number_are_told_by_where_they_are_connected(self):
        port = 'pci-0000:00:17.0-ata-2'
        said = self.unsure('serials', working=[{**WOLF, 'port': port, 'case': True}])
        self.assertIn('NekoServer cannot tell these drives apart by their serial numbers.', said)
        self.assertIn('ST4000VN008, 4.0 TB, connected at ' + port, said)
        self.assertIn(CASE, said)

    def test_a_mirror_that_does_not_run_names_nothing(self):
        said = self.unsure('not_running', working=None)
        self.assertIn('The mirror is not running, so you cannot reach the files on it.', said)


@unittest.skipUnless(NODE, 'node is not installed')
class BayLightTests(unittest.TestCase):
    def test_no_button_without_a_light_that_answered(self):
        said = shown(mirror(failed=[RED]))
        self.assertNotIn(BLINK, keys(said))
        self.assertNotIn('Bay', said['page'])

    def test_a_light_is_switched_on_asked_about_and_switched_off(self):
        row = mirror(failed=[RED], blink={'number': 3, 'on': False, 'ask': True})
        self.assertIn('Bay 3', shown(row)['page'])
        # The readings are older than each press, so the page goes by what the press did.
        blinking = shown(row, steps=[('press', BLINK)])
        self.assertEqual(blinking['sent'], [['/api/control/drive-blink', {'array': 'md-md0'}]])
        self.assertIn('The light of bay 3 is blinking. It stops by itself after 30 minutes.', blinking['page'])
        self.assertIn('Do you see it blinking?', blinking['page'])
        seen = shown(row, steps=[('press', BLINK), ('press', 'drive-blink-seen-seen')])
        self.assertEqual(seen['sent'][1], ['/api/control/drive-blink-seen', {'array': 'md-md0', 'seen': True}])
        self.assertNotIn('Do you see it blinking?', seen['page'])
        self.assertIn(STOP, keys(seen))
        stopped = shown(row, steps=[('press', BLINK), ('press', STOP)])
        self.assertEqual(stopped['sent'][1], ['/api/control/drive-blink-stop', {'array': 'md-md0'}])
        self.assertIn(BLINK, keys(stopped))
        # Nobody sees it: the button goes at once.
        unseen = shown(row, steps=[('press', BLINK), ('press', 'drive-blink-seen-unseen')])
        self.assertEqual(unseen['sent'][1][1], {'array': 'md-md0', 'seen': False})
        self.assertNotIn(BLINK, keys(unseen))
        self.assertNotIn('Bay 3', unseen['page'])

    def test_a_refused_light_is_said_and_shown_as_off(self):
        row = mirror(failed=[RED], blink={'number': None, 'on': False, 'ask': False})
        refused = {'ok': False, 'error': 'E47', 'message': 'NekoServer is not sure which bay the failed drive is in.'}
        said = shown(row, steps=[('press', 'drive-blink-seen')], reply=refused)
        self.assertIn('not sure which bay', said['said'])
        self.assertIn('drive-blink-seen', keys(said))
        self.assertNotIn('Bay', said['page'].replace('Blink this drive’s bay', ''))

    def test_the_readings_say_whether_it_is_on(self):
        row = mirror(failed=[RED], blink={'number': None, 'on': True, 'ask': False})
        said = shown(row)
        self.assertIn('The light of this drive’s bay is blinking.', said['page'])
        self.assertNotIn('Do you see it blinking?', said['page'])


if __name__ == '__main__':
    unittest.main()
