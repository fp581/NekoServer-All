"""Nextcloud stays closed while its files are still to come back from a lost drive
(neko_common.files_awaited, modules/nextcloud.py), and opens only after synced computers were told
to keep what they have. The list of what comes back (restoring_list.py)."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import neko_common
import restoring_list
from modules import dashboard, docker, nextcloud

ON = {'nextcloud': {'enabled': True}}


class ListTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.list = self.root / 'state/restoring.json'
        for module in (neko_common, restoring_list):
            patched = mock.patch.object(module, 'RESTORING_LIST', self.list)
            patched.start()
            self.addCleanup(patched.stop)

    def listed(self, *lines, job='a' * 16):
        restoring_list.begin(job, 'media', list(lines))

    def states(self):
        return {line['kind']: line['state'] for line in restoring_list.read()['lines']}


class ClosedTests(ListTestCase):
    def test_nextcloud_is_off_for_everything_until_its_files_are_in_their_place(self):
        self.assertTrue(neko_common.nextcloud_enabled(ON))
        self.listed(restoring_list.new_line('cloud'))
        for state in neko_common.NOT_BACK:
            restoring_list.mark('cloud', state)
            self.assertFalse(neko_common.nextcloud_enabled(ON), state)
            self.assertTrue(neko_common.nextcloud_chosen(ON), state)
        for state in (neko_common.FILES_PLACED, neko_common.FILES_BACK):
            restoring_list.mark('cloud', state)
            self.assertTrue(neko_common.nextcloud_enabled(ON), state)

    def test_other_files_never_close_nextcloud(self):
        self.listed(restoring_list.new_line('photos'))
        self.assertTrue(neko_common.nextcloud_enabled(ON))
        self.assertTrue(neko_common.files_awaited('photos'))

    def test_a_list_that_cannot_be_read_never_opens_it(self):
        self.list.parent.mkdir()
        for damaged in ('{"format": ', '{}', json.dumps({'format': neko_common.RESTORING_FORMAT, 'lines': 5})):
            self.list.write_text(damaged)
            self.assertFalse(neko_common.nextcloud_enabled(ON), damaged)
        # Opened without its files on request, a list like that goes.
        restoring_list.drop('cloud')
        self.assertTrue(neko_common.nextcloud_enabled(ON))

    def test_the_dashboard_is_told_that_it_is_closed_and_not_switched_off(self):
        config = json.loads((Path(dashboard.__file__).parents[1] / 'config.json').read_text())

        def told(nextcloud):
            return dashboard.collector_settings({**config, **nextcloud}, 3600)['nextcloud']

        self.assertEqual(told(ON), {'enabled': True})
        self.listed(restoring_list.new_line('cloud'))
        self.assertEqual(told(ON), {'enabled': False, 'closed': True})
        self.assertEqual(told({'nextcloud': {'enabled': False}}), {'enabled': False})


class SetupTests(ListTestCase):
    """Setup's Nextcloud step on a server whose Nextcloud was installed before the drive went."""

    def setUp(self):
        super().setUp()
        self.config = {'data_mount': str(self.root / 'ssd'), 'media_mount': str(self.root / 'hdd'), **ON}
        self.files = self.root / 'hdd/cloud/files'
        folder = self.root / 'ssd' / nextcloud.DEFINITION
        folder.mkdir(parents=True)
        model = nextcloud.model(self.config, 'nextcloud:31-apache')
        owned = {
            'image': 'nextcloud:31-apache',
            'model': model,
            'settings': nextcloud.settings(self.config, 'nextcloud:31-apache'),
        }
        (folder / nextcloud.COMPOSE_FILE).write_text(json.dumps(model))
        (folder / 'managed.json').write_text(json.dumps(owned))
        (folder / '.env').write_text('')
        (folder / '.env').chmod(0o600)

    def step(self, fails=None, apply=True):
        """What the step ran, in order: the words of each command after Compose's own."""
        ran, said = [], []

        def run(argv, **_):
            words = argv[argv.index('--env-file') + 2 :] if '--env-file' in argv else argv
            ran.append(' '.join(words))
            return subprocess.CompletedProcess(argv, 1 if fails and fails in ran[-1] else 0, '{}', '')

        ctx = mock.Mock(config=self.config, apply=apply, log=said.append)
        with contextlib.ExitStack() as stack:
            for module, name, value in (
                (nextcloud, 'ROOT_UID', (self.root / 'ssd').stat().st_uid),
                (nextcloud, 'verify_storage', mock.Mock()),
                (nextcloud, 'lock', lambda config: contextlib.nullcontext()),
                (nextcloud, 'compose_image_override', lambda manifest: []),
                (nextcloud, 'command', run),
                (nextcloud, 'compose_up', lambda base, *_: ran.append('up')),
                (nextcloud, 'finish_install', mock.Mock()),
                (nextcloud, 'account_folders_missing', mock.Mock()),
                (nextcloud, 'MAINTENANCE_JOURNAL', self.root / 'none'),
                (nextcloud.account_store, 'enabled', lambda config: False),
                (nextcloud.nextcloud_restore, 'downloaded', mock.Mock()),
                (nextcloud.nextcloud_restore.subprocess, 'run', run),
            ):
                stack.enter_context(mock.patch.object(module, name, value))
            nextcloud.run(ctx)
        return ran, ' '.join(map(str, said))

    def test_while_its_files_are_awaited_its_containers_go_and_no_empty_folder_is_made(self):
        self.listed(restoring_list.new_line('cloud'))
        ran, said = self.step()
        self.assertEqual(ran, ['down'])
        self.assertFalse(self.files.exists())
        self.assertIn('Nextcloud stays closed until its files are back.', said)
        self.assertEqual(self.step(apply=False)[0], [])

    def test_with_its_files_in_place_computers_are_told_before_it_opens_and_only_once(self):
        self.files.mkdir(parents=True)
        (self.files / '.ncdata').write_text('')
        self.listed(restoring_list.new_line('cloud'))
        restoring_list.mark('cloud', neko_common.FILES_PLACED)
        own = 'run --rm -T -u www-data --entrypoint php nextcloud occ '
        ran, _ = self.step()
        self.assertEqual(ran, ['config -q', own + 'maintenance:data-fingerprint', own + 'files:scan --all', 'up'])
        self.assertEqual(self.states(), {'cloud': neko_common.FILES_BACK})
        # An ordinary run later: files deleted on the server since must not come back.
        self.assertEqual(self.step()[0], ['config -q', 'up'])

    def test_it_never_opens_when_computers_could_not_be_told(self):
        self.files.mkdir(parents=True)
        (self.files / '.ncdata').write_text('')
        self.listed(restoring_list.new_line('cloud'))
        for fails in ('data-fingerprint', 'files:scan'):
            restoring_list.mark('cloud', neko_common.FILES_PLACED)
            with self.assertRaises(RuntimeError), mock.patch('builtins.print'):
                self.step(fails=fails)
            self.assertEqual(self.states(), {'cloud': neko_common.FILES_PLACED}, 'the next run tries again')

    def test_docker_just_started_closes_it_at_once(self):
        with mock.patch.object(nextcloud, 'containers_removed') as removed:
            docker.close_apps_without_files(self.config)
            removed.assert_not_called()
            self.listed(restoring_list.new_line('cloud'))
            docker.close_apps_without_files(self.config)
            removed.assert_called_once_with(self.config)
            docker.close_apps_without_files({'data_mount': str(self.root / 'none')})
            removed.assert_called_once()


class ListTests(ListTestCase):
    COPY = {'on': 'usb', 'id': 'newest'}

    def test_the_same_job_after_a_restart_keeps_how_far_each_line_is(self):
        lines = [restoring_list.new_line('photos', self.COPY), restoring_list.new_line('cloud', self.COPY)]
        self.listed(*lines)
        restoring_list.mark('photos', neko_common.FILES_BACK, files=5)
        self.listed(*lines)
        self.assertEqual(self.states(), {'photos': 'done', 'cloud': 'waiting'})
        self.assertEqual(restoring_list.line_of('photos')['files'], 5)

    def test_another_lost_drive_keeps_what_is_not_back_yet(self):
        self.listed(restoring_list.new_line('photos', self.COPY), restoring_list.new_line('music', self.COPY))
        restoring_list.mark('music', neko_common.FILES_BACK)
        self.listed(restoring_list.new_line('cloud'), job='b' * 16)
        self.assertEqual(self.states(), {'photos': 'waiting', 'cloud': 'waiting'})
        # The new drive died too, with the same files on it: their line starts over.
        restoring_list.mark('cloud', neko_common.FILES_FAILED)
        self.listed(restoring_list.new_line('cloud', self.COPY), job='c' * 16)
        self.assertEqual(restoring_list.line_of('cloud')['state'], neko_common.FILES_WAITING)

    def test_only_what_has_a_copy_and_did_not_fail_goes_on_by_itself(self):
        kinds = ('photos', 'cloud', 'music', 'movies')
        self.listed(*(restoring_list.new_line(kind, self.COPY) for kind in kinds))
        restoring_list.mark('photos', neko_common.FILES_COPYING)
        restoring_list.mark('music', neko_common.FILES_FAILED)
        restoring_list.mark('movies', neko_common.FILES_PLACED)
        self.assertEqual(restoring_list.next_kinds(), ['photos', 'cloud', 'movies'])
        self.listed(restoring_list.new_line('cloud'), job='b' * 16)
        self.assertNotIn('cloud', restoring_list.next_kinds())

    def test_a_dropped_line_is_gone_and_the_last_one_takes_the_list_with_it(self):
        self.listed(restoring_list.new_line('photos'), restoring_list.new_line('cloud'))
        restoring_list.drop('cloud')
        self.assertEqual(self.states(), {'photos': 'waiting'})
        restoring_list.drop('photos')
        self.assertFalse(self.list.exists())


if __name__ == '__main__':
    unittest.main()
