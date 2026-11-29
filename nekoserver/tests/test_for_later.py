"""1.1.0: a step whose own work is done, and whose rest is for the person whenever they
like, does not make a working server read "Setup is incomplete".

Seen in a real run on a real server: every app installed, signed in and answering at home
and through Tailscale, and the finishing page said "NOT FINISHED YET. Setup is incomplete",
because the phone had been left for later and no USB drive was chosen for the offline
copy. Those two results now say `later`, and are listed with the optional extras."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import finish_states  # noqa: E402
import installer  # noqa: E402
import wizard  # noqa: E402
from modules import photo_backup  # noqa: E402

LATER = {'status': 'needs_setup', 'later': True, 'reason': 'left for when you want it'}
PLAN = ['system', 'media', 'gateway_tailnet']


class ForLaterTests(unittest.TestCase):
    def test_the_two_results_that_can_wait_say_so(self):
        self.assertIs(photo_backup.NO_DRIVE_YET['later'], True)
        source = (Path(wizard.__file__).parent / 'modules' / 'gateway_tailnet.py').read_text()
        self.assertIn("'later': True,", source)
        self.assertNotIn('Private routes configured', source)  # said in plain words now

    def test_the_recorded_state_keeps_it_and_only_when_it_is_said(self):
        self.assertEqual(installer.outcome(dict(LATER), 'success'), LATER)
        plain = installer.outcome({'status': 'needs_setup', 'reason': 'sign in first'}, 'success')
        self.assertNotIn('later', plain)
        self.assertNotIn(
            'later', installer.outcome({'status': 'needs_setup', 'later': 'yes', 'reason': 'x'}, 'success')
        )

    def states(self, last):
        return {'system': {'status': 'success'}, 'media': {'status': 'success'}, 'gateway_tailnet': last}

    def test_it_is_listed_with_what_can_wait_and_the_server_is_ready(self):
        left = wizard.step_groups({}, self.states(dict(LATER)), PLAN)
        self.assertEqual((left['waiting'], left['optional']), ([], ['gateway_tailnet']))
        self.assertTrue(wizard.only_optional_left({}, self.states(dict(LATER)), PLAN))  # the first checkup runs
        self.assertEqual(wizard.judge(left, True, None), {'outcome': 'ready', 'optional': 1})

    def test_a_step_that_really_waits_still_holds_the_outcome_back(self):
        waits = {'status': 'needs_setup', 'reason': 'This server is not signed in to Tailscale yet'}
        left = wizard.step_groups({}, self.states(waits), PLAN)
        self.assertEqual((left['waiting'], left['optional']), (['gateway_tailnet'], []))
        self.assertFalse(wizard.only_optional_left({}, self.states(waits), PLAN))
        self.assertEqual(wizard.judge(left, None, None)['outcome'], 'pending')

    def test_the_finishing_page_marks_it_optional(self):
        facts = {'plan': PLAN, 'steps': {'system': 'success', 'media': 'success', 'gateway_tailnet': 'needs_setup'}}
        attention, pending = finish_states.step_items({**facts, 'later': ['gateway_tailnet']})
        self.assertEqual((attention, [item.get('optional') for item in pending]), ([], [True]))
        attention, pending = finish_states.step_items({**facts, 'later': []})
        self.assertEqual([item.get('optional') for item in pending], [None])


class WaitingForAnotherStepTests(unittest.TestCase):
    def test_a_step_that_waits_for_one_left_for_later_did_not_fail(self):
        """1.1.0, a first install in a VM: the Tailscale sign-in was left for later, so the
        step after it waited, and the finishing screen said "Setup needs attention"."""
        facts = {
            'plan': ['tailscale', 'gateway_tailnet'],
            'steps': {'tailscale': 'needs_setup', 'gateway_tailnet': 'blocked'},
        }
        attention, pending = finish_states.step_items(facts)
        self.assertEqual(attention, [])
        self.assertEqual(
            [(item['id'], item['reason']) for item in pending],
            [('step:tailscale', 'step_waits_for_you'), ('step:gateway_tailnet', 'step_waits_for_another')],
        )
        self.assertIn('step_waits_for_another', wizard.REASONS)
        # A step waiting for the person after it in the plan explains nothing: still a fault.
        later = {'plan': ['gateway_tailnet', 'tailscale'], 'steps': facts['steps']}
        attention, _ = finish_states.step_items(later)
        self.assertEqual([item['id'] for item in attention], ['step:gateway_tailnet'])
        # After a step that failed, the server still needs attention.
        facts['steps']['tailscale'] = 'failed'
        attention, pending = finish_states.step_items(facts)
        self.assertEqual(attention[0]['id'], 'step:tailscale')


class FirstPageTests(unittest.TestCase):
    def test_the_extras_are_folded_under_more_options(self):
        """The brief for 1.1.0's install: "Keep advanced options collapsed". The first page
        showed twelve cards; the apps are four."""
        page = (Path(wizard.__file__).parent / 'setup-gui' / 'setup.js').read_text()
        self.assertIn("el('details', { class: 'more-options', id: 'more-options' }, moreSummary, more)", page)
        self.assertIn("const target = extra.part && extra.part !== first ? more : box;", page)
        # Its heading counts what is switched on inside, so nothing chosen is hidden.
        self.assertIn("(on ? ' (' + on + ' switched on)' : ' (none switched on)')", page)
        # An open group of steps has its own class: "running" alone is the page's layout.
        self.assertIn("{ class: 'group group-' + kind }", page)


class AnsweredAheadReachesTheStepTests(unittest.TestCase):
    def test_the_drive_space_answer_is_seen_by_the_installers_own_copy_of_the_step(self):
        """1.1.0, found in a first install in a VM: the warning accepted on the storage page
        was asked again a minute after the approval. The installer loads each step as a
        module of its own, so the answer the wizard wrote into `modules.capacity` was not
        in the copy the installer runs. It is kept in drive_table, which both share."""
        from modules import capacity as the_wizards

        the_installers = installer.load_modules(Path(installer.__file__).parent / 'modules')['capacity']['object']
        self.assertIsNot(the_installers, the_wizards)
        self.addCleanup(the_wizards.ACCEPTED.clear)
        the_wizards.ACCEPTED.update(drives={'data_ssd': ('u1', 'ext4')}, warned={'the apps drive'})
        self.assertEqual(the_installers.ACCEPTED, the_wizards.ACCEPTED)
        self.assertIs(the_installers.ACCEPTED, the_wizards.ACCEPTED)


class AppsOnTheLinuxDiskTests(unittest.TestCase):
    def test_a_folder_bound_in_place_counts_as_mounted(self):
        """1.1.0, found by a first install in a VM (Debian 12, ext4): with the apps kept in
        a folder of the disk Linux runs from, /srv/nekoserver is that folder bound in
        place. os.path.ismount says no to it (same filesystem as its parent), and the
        install stopped at "Mounted data SSD required for installer preservation"."""
        from unittest import mock

        import neko_common

        with (
            mock.patch.object(neko_common.os.path, 'ismount', return_value=False),
            mock.patch.object(neko_common, 'mount_table', return_value=[('/', 'ext4'), ('/srv/nekoserver', 'ext4')]),
        ):
            self.assertTrue(neko_common.mounted_here('/srv/nekoserver'))
            self.assertFalse(neko_common.mounted_here('/srv/elsewhere'))
        # The steps of a first install ask it this way, not the folder alone.
        root = Path(neko_common.__file__).parent
        for name in ('modules/recovery.py', 'installer.py', 'onboard.py', 'upgrade.py', 'modules/media_monitor.py'):
            source = (root / name).read_text()
            self.assertIn('mounted_here(', source, name)
            self.assertNotIn('os.path.ismount(', source, name)


if __name__ == '__main__':
    unittest.main()
