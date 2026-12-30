"""Family Nest during setup (modules/family_nest.py): the Recovery Kit chosen from the USB
keys plugged in or typed, and the restore point chosen, without root or a real nest."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import explanations  # noqa: E402
import questions  # noqa: E402
from modules import family_nest  # noqa: E402

INVITE = 'NEST1-abc'
# A server with neither Immich nor Nextcloud (an answer missing means Nextcloud is on).
NO_APPS = {'nextcloud': {'enabled': False}}
KIT = {'kit': '/run/nekoserver-kit/sdb1/nekoserver-recovery.kit', 'label': 'GRAN', 'size': 16e9}


def answers(*typed):
    """A prompt that answers with `typed`, in order."""
    left = list(typed)
    return lambda _question: left.pop(0)


class AppFoldersTests(unittest.TestCase):
    """The apps' own folders written for the runtime (nest/client.rs APP_FOLDERS)."""

    HOME = {
        'data_mount': '/srv/nekoserver',
        'media_mount': '/mnt/nekoserver-media',
        'photos': {'deploy_immich': True},
        'nextcloud': {'enabled': True},
    }

    def written(self, config):
        return family_nest.settings(config, None, None, Path('/x/compose.yaml'), Path('/x/auth'))['app_folders']

    def test_they_are_where_the_apps_keep_their_files(self):
        self.assertEqual(
            self.written(self.HOME),
            {'photos': '/srv/nekoserver/photos/immich-library', 'cloud': '/mnt/nekoserver-media/cloud/files'},
        )
        # Moved on the Drives page: to the media drive, and to an Extra drive.
        moved = {'locations': {'photos': 'media', 'cloud': 'd3'}, 'storage': {'d3': {'uuid': 'x', 'fstype': 'ext4'}}}
        self.assertEqual(
            self.written({**self.HOME, **moved}),
            {
                'photos': '/mnt/nekoserver-media/photos/immich-library',
                'cloud': '/mnt/nekoserver-drives/d3/cloud/files',
            },
        )

    def test_an_app_this_server_does_not_have_is_not_named(self):
        self.assertEqual(list(self.written({**self.HOME, **NO_APPS})), ['photos'])
        self.assertEqual(self.written({**self.HOME, **NO_APPS, 'photos': {'deploy_immich': False}}), {})

    def test_the_runtime_knows_the_same_ids(self):
        client = (ROOT / 'runtime' / 'src' / 'nest' / 'client.rs').read_text()
        for app in family_nest.app_folders(self.HOME):
            self.assertRegex(client, rf'pub const [A-Z_]+: &str = "{app}";')


class KitTests(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(log=mock.Mock())
        self.opened = []

    def opened_kit(self, _binary, kit, passphrase):
        self.opened.append((kit, passphrase))
        return INVITE if passphrase == 'right passphrase' else None

    def invite(self, kits, prompt, ask):
        with (
            mock.patch.object(family_nest, 'found_kits', return_value=kits),
            mock.patch.object(family_nest, 'opened_kit', self.opened_kit),
        ):
            return family_nest.invite_from_kit(self.ctx, '/bin/runtime', prompt, ask)

    def test_a_usb_key_is_chosen_from_the_list_and_its_passphrase_opens_it(self):
        found = self.invite([KIT], answers('1'), answers('wrong', 'right passphrase'))
        self.assertEqual(found, INVITE)
        self.assertEqual(self.opened, [(KIT['kit'], 'wrong'), (KIT['kit'], 'right passphrase')])
        self.ctx.log.assert_called_once()  # the wrong passphrase was said

    def test_the_kit_can_be_typed_instead(self):
        self.assertEqual(self.invite([KIT], answers('t'), answers(INVITE)), INVITE)
        self.assertEqual(self.opened, [])

    def test_skip_and_a_line_that_is_not_listed(self):
        self.assertIsNone(self.invite([KIT], answers('s'), answers()))
        # "2" is no USB key here: asked again, then skipped.
        self.assertIsNone(self.invite([KIT], answers('2', '²', 's'), answers()))
        self.assertEqual(self.opened, [])

    def test_the_label_says_the_size(self):
        self.assertEqual(family_nest.kit_label(KIT), 'GRAN (16 GB)')
        self.assertEqual(family_nest.kit_label({'kit': 'x'}), 'USB key')
        # One key can hold the kits of several nests: each names its nest.
        both = {'kit': 'x', 'label': 'GRAN', 'saved': "2026-11-30 (nest: Grandma's house)"}
        self.assertEqual(family_nest.kit_label(both), "GRAN, kit saved 2026-11-30 (nest: Grandma's house)")


class ReadyLineTests(unittest.TestCase):
    def test_new_slots_are_said_to_be_at_the_nest_machine_not_this_server(self):
        line = family_nest.ready_message(True)
        self.assertIn("The nest has a Tailscale machine of its own", line)
        self.assertIn('signs it in once', line)
        self.assertNotIn('Tailscale address', line)
        self.assertNotIn('slot', family_nest.ready_message(False))


class RestorePointTests(unittest.TestCase):
    def test_the_newest_restore_point_from_before_the_pairing_is_always_offered(self):
        # After twelve nights of this server's own backups, the ten newest are all its own.
        new = [{'id': f'n{n}', 'since_pairing': True} for n in range(12)]
        old = [{'id': 'old1', 'since_pairing': False}, {'id': 'old2', 'since_pairing': False}]
        offered = family_nest.offered_points(new + old)
        self.assertEqual(len(offered), 10)
        self.assertEqual(offered[-1]['id'], 'old1')
        # Among the ten newest already: the list is the ten newest.
        self.assertEqual(family_nest.offered_points(old + new), (old + new)[:10])

    def test_setup_says_the_backups_wait_while_the_nest_holds_older_restore_points(self):
        ctx = SimpleNamespace(log=mock.Mock())
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            family_nest.say_backups_wait(ctx, folder)
            ctx.log.assert_not_called()
            (folder / 'client').mkdir()
            (folder / 'client' / 'pairing.json').write_text('{"old_points": "held"}')
            family_nest.say_backups_wait(ctx, folder)
        self.assertIn('Start new backups', ctx.log.call_args[0][0])

    def test_a_restore_point_is_named_by_its_time_and_every_folder(self):
        point = {'time': '2026-11-30T02:00:41.1Z', 'paths': ['/a', '/b', '/c', '/d', '/e']}
        self.assertEqual(family_nest.restore_point_label(point), '2026-11-30 02:00: /a, /b, /c, /d, /e')
        self.assertEqual(family_nest.restore_point_label({'time': '', 'paths': None}), ': ')
        # Its size, when restic noted it, and whether this server made it since it was paired.
        sized = dict(point, files=41203, bytes=812_400_000_000, since_pairing=True)
        self.assertEqual(
            family_nest.restore_point_label(sized),
            '2026-11-30 02:00: /a, /b, /c, /d, /e (41,203 files, 812.4 GB) (made by this server since it was paired)',
        )
        # One dated in the future (the runtime lists it last) is never shown as an ordinary one.
        future = dict(point, time='2027-09-01T02:00:00Z', future=True)
        self.assertIn('DATED IN THE FUTURE', family_nest.restore_point_label(future))
        # The question says what the restore does (client.rs restores in place, never overwriting).
        hint = questions.Q['nest_restore_point']['hint']
        self.assertIn('A file already there stays as it is and is never overwritten', hint)
        self.assertNotIn('beside it', hint)

    def test_the_restore_is_asked_into_the_folders_own_places(self):
        # The restore job itself chooses the restored folders for the backups once it
        # worked (runtime nest client.rs back_up_restored): nothing is chosen before.
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(family_nest, 'job') as job:
            folder = Path(folder)
            (folder / 'client').mkdir()
            # An earlier restore's end is never read as this one's.
            (folder / 'client' / 'restore.json').write_text('{"state": "completed"}')
            family_nest.start_restore(folder, {'id': 'ab12', 'paths': ['/srv/photos']})
            request = family_nest.json_object(folder / 'client' / 'restore-request.json')
            self.assertEqual(request, {'snapshot': 'ab12', 'paths': ['/srv/photos'], 'original': True})
            job.assert_called_once_with('restore', wait=False)
            self.assertEqual(family_nest.json_object(folder / 'client' / 'restore.json')['state'], 'running')
            self.assertEqual(family_nest.json_object(folder / 'client' / 'settings.json'), {})

    def test_ctrl_c_during_the_restore_stops_setup_before_the_apps_start(self):
        said = []
        ctx = SimpleNamespace(log=said.append)
        with (
            mock.patch.object(family_nest, 'wait_for_restore', side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            family_nest.waited_for_restore(ctx, Path('/nonexistent'))
        self.assertIn('Run  sudo bash install.sh  again then: it starts the apps.', said[-1])

    def setup_run(self, ctx, folder, **patched):
        """Family Nest's setup step on a paired server whose nest folder is `folder`, with
        the nest's settings in /etc there unless `SETTINGS` names a file that is not."""
        patched.setdefault('SETTINGS', folder / 'client')
        patched.setdefault('wanted_sides', mock.Mock(return_value=(False, True)))
        with (
            # One patch for the module's own names: Python 3.11 allows only 20 nested blocks.
            mock.patch.multiple(
                family_nest,
                nest_enabled=mock.Mock(return_value=True),
                definitions=mock.Mock(return_value=[]),
                folders=mock.Mock(return_value=(folder / 'p', folder)),
                nest_folder=mock.Mock(return_value=folder),
                restore_running=mock.Mock(return_value=True),
                **dict.fromkeys(
                    (
                        'verify_storage',
                        'restic_program',
                        'ensure_directory',
                        'backup_service',
                        'atomic_json',
                        'settings',
                        'check_units',
                        'write_units',
                    ),
                    mock.DEFAULT,
                )
                | patched,
            ),
            mock.patch.object(family_nest.os, 'geteuid', return_value=0),
            mock.patch.dict(sys.modules, {'host': mock.Mock()}),
            mock.patch.object(family_nest.native_runtime, 'deploy', return_value=Path('/bin/runtime')),
            mock.patch.object(family_nest.subprocess, 'run'),
            mock.patch.object(family_nest.guided_setup, 'interactive', return_value=True),
            mock.patch.object(family_nest.guided_setup, 'save_settings'),
        ):
            family_nest.run(ctx)

    def test_a_nest_with_no_tailscale_address_offers_no_slot(self):
        """Tailscale down on a new nest: its backup service is not started, so setup's last
        line offers no slot."""
        with tempfile.TemporaryDirectory() as folder:
            said = []
            ctx = SimpleNamespace(log=said.append, config={**NO_APPS, 'data_mount': folder}, apply=True)
            self.setup_run(
                ctx,
                Path(folder),
                wanted_sides=mock.Mock(return_value=(True, False)),
                tailscale_address=mock.Mock(return_value=(None, None)),
                address_kept=mock.Mock(return_value=None),
            )
            self.assertIn('installed.', said[-1])
            self.assertNotIn('slot', said[-1])

    def paired_folder(self, folder):
        folder = Path(folder)
        (folder / 'client').mkdir()
        (folder / 'private').mkdir()
        (folder / 'private' / 'client.json').write_text('{}')
        return folder

    def test_setup_run_again_waits_for_a_restore_still_at_work(self):
        """Ctrl+C stopped setup while the restore ran; the server is paired by then, and
        setup run again waits for the restore before the apps start."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            (folder / 'client' / 'restore.json').write_text(json.dumps({'state': 'running', 'original': True}))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            said = []
            config = {**NO_APPS, 'data_mount': str(folder), 'family_nest': {'restore_offered': True}}
            ctx = SimpleNamespace(log=said.append, config=config, apply=True)
            waited = mock.Mock(return_value={'state': 'completed'})
            self.setup_run(ctx, folder, wait_for_restore=waited)
            waited.assert_called_once()
            self.assertTrue(any('restore' in line for line in said))

    def test_a_paired_server_missing_its_backed_up_folders_is_offered_the_restore(self):
        """A new disk for Linux, the app SSD kept: the folders that lived on the old disk
        can go back into their own places."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            new_linux = {'SETTINGS': folder / 'not-in-etc-yet.json'}
            chosen = {'folders': [str(folder)]}
            (folder / 'client' / 'settings.json').write_text(json.dumps(chosen))
            config = {**NO_APPS, 'data_mount': str(folder), 'family_nest': {'restore_offered': True}}
            ctx = SimpleNamespace(log=mock.Mock(), config=config, apply=True)
            offered = mock.Mock()
            self.setup_run(ctx, folder, offer_restore=offered, **new_linux)
            offered.assert_not_called()
            chosen['folders'].append(str(folder / 'Documents'))
            (folder / 'client' / 'settings.json').write_text(json.dumps(chosen))
            self.setup_run(ctx, folder, offer_restore=offered, **new_linux)
            offered.assert_called_once()
            # A run cut off after the nest's settings are written still asks the next time.
            config['family_nest']['restore_offered'] = True
            with self.assertRaises(OSError):
                self.setup_run(ctx, folder, write_units=mock.Mock(side_effect=OSError), **new_linux)
            self.assertIs(config['family_nest']['restore_offered'], False)

    def review_asks(self, config):
        """The review, before the approval, says that setup stops for the restore question."""
        asked = dict(explanations.review(config))['Setup stops to ask you']
        return explanations.ASKED_DURING['family_nest'] in asked

    def run_asks(self, config):
        """The setup step, run with a person there, asks the restore question."""
        ctx = SimpleNamespace(log=mock.Mock(), config=config, apply=True)
        commands = {
            'native_runtime': mock.Mock(),
            'restic_program': mock.Mock(return_value='restic'),
            'write_units': mock.Mock(),
        }
        with (
            mock.patch.multiple(family_nest, verify_storage=mock.Mock(), check_units=mock.Mock(), **commands),
            mock.patch.object(family_nest, 'offer_restore') as offered,
            mock.patch.object(family_nest, 'backup_service'),
            mock.patch.object(family_nest, 'switched_off'),
            mock.patch.object(family_nest, 'tailscale_address', return_value=(None, None)),
            mock.patch.object(family_nest.subprocess, 'run'),
            mock.patch.object(family_nest.guided_setup, 'interactive', return_value=True),
            mock.patch.dict(sys.modules, {'host': mock.Mock()}),
            mock.patch('modules.dashboard.restart_control'),
        ):
            family_nest.run(ctx)
        return offered.called

    def server(self, answered, linux_kept=True, apps_kept=True, **nest):
        """The settings of a server with Family Nest on, its drives under a folder of the test."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = root / 'apps'
        settings = root / 'etc' / 'nest.json'
        self.enterContext(
            mock.patch.multiple(
                family_nest, SETTINGS=settings, NEST={**family_nest.NEST, 'mounts': str(root / 'slots')}
            )
        )
        if linux_kept:
            settings.parent.mkdir()
            settings.write_text('{}')
        if apps_kept:
            for part in ('auth', 'client', 'private'):
                (data / family_nest.NEST['folder'] / part).mkdir(parents=True)
        section = {'enabled': True, 'restore_offered': answered, **nest}
        return {**NO_APPS, 'data_mount': str(data), 'family_nest': section}

    def pair(self, config, folders=()):
        folder = family_nest.nest_folder(config)
        (folder / 'private' / 'client.json').write_text('{}')
        (folder / 'client' / 'settings.json').write_text(json.dumps({'folders': [str(path) for path in folders]}))
        return config

    def assert_asks(self, config, asks):
        """The review and the step agree (the review first, as in setup)."""
        self.assertIs(self.review_asks(config), asks)
        self.assertIs(self.run_asks(config), asks)

    def test_a_new_apps_drive_on_the_old_linux_asks_the_question_again(self):
        config = self.server(answered=True, apps_kept=False)
        self.assert_asks(config, True)
        # Not answered yet (setup was stopped): asked at the next run too, and not once answered.
        self.assert_asks(config, True)
        config['family_nest']['restore_offered'] = True
        self.assert_asks(config, False)

    def test_connected_on_the_dashboard_after_a_new_apps_drive_it_is_not_asked(self):
        config = self.server(answered=True, apps_kept=False)
        self.assert_asks(config, True)
        for part in ('client', 'private'):
            (family_nest.nest_folder(config) / part).mkdir()
        self.assert_asks(self.pair(config), False)

    def test_setup_again_on_a_healthy_server_does_not_ask(self):
        self.assert_asks(self.pair(self.server(answered=True)), False)
        self.assert_asks(self.pair(self.server(answered=None)), False)  # connected on the dashboard

    def test_a_new_linux_asks_when_a_backed_up_folder_is_missing(self):
        config = self.server(answered=True, linux_kept=False)
        self.assert_asks(self.pair(config, [Path(config['data_mount']) / 'gone']), True)
        self.assert_asks(self.server(answered=None, linux_kept=False, apps_kept=False), True)

    def restored(self, left_out=(), original=True):
        """A paired server whose last restore has completed, with these folders left out."""
        config = self.pair(self.server(answered=True))
        self.last_restore(config, left_out, original)
        return config

    def last_restore(self, config, left_out=(), original=True):
        result = {'state': 'completed', 'original': original, 'left_out': list(left_out)}
        (family_nest.nest_folder(config) / 'client' / family_nest.RESTORE_RESULT).write_text(json.dumps(result))

    def test_a_restore_that_left_folders_out_asks_again_until_all_are_back(self):
        config = self.restored(left_out=['/mnt/away/Photos'])
        self.assert_asks(config, True)
        # Not restored at that run either (the nest was away, say): asked at the next one too.
        self.assert_asks(config, True)
        # Restored again, as offer_restore does it: marked as offered, and nothing left out.
        config['family_nest']['restore_offered'] = True
        self.last_restore(config)
        self.assert_asks(config, False)
        self.assert_asks(config, False)

    def test_a_restore_that_left_folders_out_is_not_asked_about_after_a_no(self):
        config = self.restored(left_out=['/mnt/away/Photos'])
        self.assert_asks(config, True)
        ctx = SimpleNamespace(log=mock.Mock(), config=config)
        with (
            mock.patch.object(family_nest, 'restore_running', return_value=False),
            mock.patch.object(family_nest.questions, 'yes_no', return_value=False),
            mock.patch.object(family_nest.guided_setup, 'save_settings'),
        ):
            family_nest.offer_restore(ctx, '/bin/runtime')
        self.assert_asks(config, False)

    def test_folders_left_out_are_asked_about_also_after_a_restore_on_the_dashboard(self):
        config = self.restored(left_out=['/mnt/away/Photos'])
        ctx = SimpleNamespace(log=mock.Mock(), config=config)
        with mock.patch.object(family_nest.guided_setup, 'save_settings'):
            family_nest.said_how_it_ended(ctx, {'state': 'completed', 'left_out': ['/mnt/away/Photos']})
        self.last_restore(config, original=False)
        self.assert_asks(config, True)

    def test_a_complete_restore_or_one_of_the_dashboard_is_not_asked_about(self):
        self.assert_asks(self.restored(), False)
        self.assert_asks(self.restored(left_out=['/a'], original=False), False)

    def test_a_server_that_does_not_use_a_nest_is_not_asked(self):
        self.assert_asks(self.server(answered=True), False)  # answered no, never connected
        self.assert_asks(self.server(answered=None, apps_kept=False, enabled=False), False)
        self.assert_asks(self.server(answered=None, apps_kept=False, client=False), False)

    def test_the_review_knows_another_apps_drive_is_chosen_while_the_old_one_is_still_in_place(self):
        config = self.pair(self.server(answered=True))
        config['storage'] = {'data_ssd': {'uuid': 'old'}}
        with mock.patch.dict('drive_table.ROLES_ASKED', {'data_ssd': 'new'}):
            self.assertTrue(self.review_asks(config))

    def test_no_backup_runs_before_the_restore_question_is_answered(self):
        """The timer's first backup would list a snapshot of only the surviving folders as
        the newest restore point, so it starts after the restore question."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            chosen = {'folders': [str(folder / 'Documents')]}
            (folder / 'client' / 'settings.json').write_text(json.dumps(chosen))
            config = {**NO_APPS, 'data_mount': str(folder), 'family_nest': {'restore_offered': False}}
            ctx = SimpleNamespace(log=mock.Mock(), config=config, apply=True)
            runs = []
            offered = mock.Mock(side_effect=lambda *_: runs.append(family_nest.subprocess.run))
            self.setup_run(ctx, folder, offer_restore=offered)
            commands = [call.args[0] for call in runs[0].call_args_list]
            self.assertNotIn(family_nest.TICK_TIMER, [word for command in commands[:-1] for word in command])
            self.assertEqual(commands[-1], ['systemctl', 'enable', '--now', family_nest.TICK_TIMER])

    def test_setup_stopped_with_its_restore_unfinished_keeps_the_timer_on(self):
        """The nest's side (mounts, tidy-up, its backup service) runs from the timer, so setup
        stopped part-way still enables it; this home's backups wait (client.rs tick)."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            config = {**NO_APPS, 'data_mount': str(folder), 'family_nest': {'restore_offered': False}}
            ctx = SimpleNamespace(log=mock.Mock(), config=config, apply=True)
            runs = []

            def stopped(*_):
                runs.append(family_nest.subprocess.run)
                (folder / 'client' / family_nest.ORIGINAL_RESTORE).write_text('{}')
                raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                self.setup_run(ctx, folder, offer_restore=mock.Mock(side_effect=stopped))
            commands = [call.args[0] for call in runs[0].call_args_list]
            self.assertEqual(commands[-1], ['systemctl', 'enable', '--now', family_nest.TICK_TIMER])

    def test_a_restore_that_left_folders_out_is_said_as_restored_in_part(self):
        said = []
        ctx = SimpleNamespace(log=said.append, config={})
        in_part = {'state': 'completed', 'message': 'Not restored: /a.', 'left_out': ['/a']}
        with mock.patch.object(family_nest.guided_setup, 'save_settings'):
            family_nest.said_how_it_ended(ctx, in_part)
        family_nest.said_how_it_ended(ctx, {'state': 'completed', 'message': 'Restored into /b.'})
        self.assertIn('some folders were left out', said[0])
        # The message says when the backups wait, so setup never says that they go on.
        self.assertNotIn('Backups to the nest go on', said[0])
        self.assertIn('Backups to the nest go on', said[1])
        self.assertNotIn('in part', said[1])
        self.assertNotIn('same folders', ' '.join(said))

    def test_a_folder_missing_on_a_server_that_kept_its_linux_is_not_a_new_server(self):
        """A backed-up folder renamed, or a USB disk unplugged, on a server that has run for
        months: setup does not ask the new-server restore question at every run."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            chosen = {'folders': [str(folder / 'Pictures/2024')]}
            (folder / 'client' / 'settings.json').write_text(json.dumps(chosen))
            config = {**NO_APPS, 'data_mount': str(folder), 'family_nest': {'restore_offered': True}}
            ctx = SimpleNamespace(log=mock.Mock(), config=config, apply=True)
            offered = mock.Mock()
            self.setup_run(ctx, folder, offer_restore=offered)
            offered.assert_not_called()

    def test_a_folder_on_a_drive_that_is_away_is_not_offered_for_restore(self):
        """The media drive is unplugged and its empty mount folder is still there: a restore
        of a folder on it would be written onto the system disk, so it is not offered."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            media = folder / 'media-mount'
            media.mkdir()
            chosen = {'folders': [str(media / 'Photos')]}
            (folder / 'client' / 'settings.json').write_text(json.dumps(chosen))
            config = {**NO_APPS, 'data_mount': str(folder), 'media_mount': str(media)}
            with mock.patch.object(family_nest, 'nest_folder', return_value=folder):
                self.assertFalse(family_nest.folders_missing(config))
                with mock.patch('os.path.ismount', return_value=True):
                    self.assertTrue(family_nest.folders_missing(config))

    def test_an_app_s_files_missing_on_a_new_server_are_offered_unless_unticked(self):
        """Immich's library goes to the nest without being on the list of folders, so a new
        drive without it is a reason to offer the restore too."""
        with tempfile.TemporaryDirectory() as folder:
            folder = self.paired_folder(folder)
            photos = {'photos': {'deploy_immich': True}}
            config = {**NO_APPS, **photos, 'data_mount': str(folder), 'media_mount': str(folder / 'media')}
            chosen = folder / 'client' / 'settings.json'
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch('os.path.ismount', return_value=True),
            ):
                chosen.write_text(json.dumps({'folders': []}))
                self.assertTrue(family_nest.folders_missing(config))
                chosen.write_text(json.dumps({'folders': [], 'opted_out': ['photos']}))
                self.assertFalse(family_nest.folders_missing(config))
                chosen.write_text(json.dumps({'folders': []}))
                (folder / 'photos' / 'immich-library').mkdir(parents=True)
                self.assertFalse(family_nest.folders_missing(config))

    def test_a_restore_that_did_not_finish_stops_setup_and_is_offered_again(self):
        """Setup's restore into the folders' own places failed while nobody waited (a power
        cut): setup run again stops before the apps start, and asks about the restore again."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            failed = {'state': 'failed', 'original': True, 'message': 'connection lost'}
            (folder / 'client' / 'restore.json').write_text(json.dumps(failed))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            said = []
            ctx = SimpleNamespace(log=said.append, config={'family_nest': {'restore_offered': True}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
                self.assertRaises(KeyboardInterrupt),
            ):
                family_nest.wait_for_running_restore(ctx)
        self.assertIs(ctx.config['family_nest']['restore_offered'], False)
        self.assertIn('the restore did not finish. The error: connection lost. Setup stops here', said[-1])

    def test_no_to_the_restore_keeps_the_result_of_a_restore_at_work(self):
        """A restore from the dashboard's Family Nest page runs while setup asks: a "no"
        leaves its result, so its card still shows it and a second Restore is refused. The
        mark of setup's own earlier restore goes, so the next run does not take the
        dashboard's restore for a cut-off one of setup's."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'restore.json').write_text('{"state": "running"}')
            (folder / 'client' / 'restore-original.json').write_text('{}')
            ctx = SimpleNamespace(log=mock.Mock(), config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'restore_running', return_value=True),
                mock.patch.object(family_nest.questions, 'yes_no', return_value=False),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            self.assertTrue((folder / 'client' / 'restore.json').exists())
            self.assertFalse(family_nest.unfinished_restore(folder))

    def test_a_retried_restore_reuses_the_pairing_and_stops_setup_while_the_nest_is_away(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'failed'}))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            said = []
            ctx = SimpleNamespace(log=said.append, config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'job') as job,
                mock.patch.object(family_nest, 'invite_from_kit') as kit,
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                self.assertRaises(KeyboardInterrupt),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            kit.assert_not_called()
            job.assert_called_once_with('check')
        self.assertIn('Setup stops here', said[-1])

    def test_a_nest_that_does_not_answer_at_the_first_try_is_offered_again(self):
        """Pairing worked but the nest did not answer: the next setup run asks again, so the
        folders can still go back into their own places."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'failed'}))
            said = []
            ctx = SimpleNamespace(log=said.append, config={})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'job', return_value=True),
                mock.patch.object(family_nest, 'invite_from_kit', return_value=INVITE),
                mock.patch.object(family_nest, 'forget_kits'),
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
        self.assertIs(ctx.config['family_nest']['restore_offered'], False)
        self.assertIn('setup offers the restore again', said[-1])

    def test_a_retried_restore_skipped_at_the_restore_point_stops_setup(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'ok'}))
            listed = {'snapshots': [{'id': 'ab12', 'paths': ['/srv/photos']}]}
            (folder / 'client' / 'snapshots.json').write_text(json.dumps(listed))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            said = []
            ctx = SimpleNamespace(log=said.append, config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'job'),
                mock.patch.object(family_nest, 'start_restore') as started,
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                mock.patch.object(family_nest.questions, 'ask', return_value=''),
                self.assertRaises(KeyboardInterrupt),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            started.assert_not_called()
        self.assertIn('Setup stops here', said[-1])

    def test_switching_off_stops_the_jobs_at_work(self):
        with (
            tempfile.TemporaryDirectory() as units,
            mock.patch.object(family_nest, 'SYSTEMD_UNITS', Path(units)),
            mock.patch('modules._schedules.retire'),
            mock.patch.object(family_nest, 'folders', return_value=[Path(units)]),
            mock.patch.object(family_nest, 'unmount_slots'),
            mock.patch.object(family_nest.subprocess, 'run') as run,
        ):
            family_nest.retire_all(SimpleNamespace(config={}))
        self.assertIn(['systemctl', 'stop', 'nekoserver-nest@*.service'], [call.args[0] for call in run.call_args_list])

    def test_a_nest_with_nothing_to_restore_ends_the_unfinished_restore(self):
        """A retry against a nest with no backups yet ends setup's old restore, so later
        setup runs do not stop at it."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'ok'}))
            (folder / 'client' / 'snapshots.json').write_text(json.dumps({'snapshots': []}))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            in_part = {'state': 'completed', 'original': True, 'left_out': ['/a']}
            (folder / 'client' / 'restore.json').write_text(json.dumps(in_part))
            ctx = SimpleNamespace(log=mock.Mock(), config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'restore_running', return_value=False),
                mock.patch.object(family_nest, 'job'),
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            self.assertFalse(family_nest.unfinished_restore(folder))
            self.assertFalse(family_nest.restored_in_part(folder))
        self.assertIs(ctx.config['family_nest']['restore_offered'], True)

    def test_a_nest_still_away_after_its_first_try_lets_setup_go_on(self):
        """The nest did not answer at the first run, so no restore started: the apps run on
        the folders by now, and a nest still away does not stop setup."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'failed'}))
            said = []
            ctx = SimpleNamespace(log=said.append, config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'job'),
                mock.patch.object(family_nest, 'invite_from_kit') as kit,
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            kit.assert_not_called()
        self.assertIn('setup offers the restore again', said[-1])

    def test_a_dashboard_restore_does_not_hide_setups_unfinished_one(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'restore-original.json').write_text('{}')
            (folder / 'client' / 'restore.json').write_text(json.dumps({'state': 'completed'}))
            ctx = SimpleNamespace(log=mock.Mock(), config={'family_nest': {'restore_offered': True}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest.guided_setup, 'save_settings'),
                self.assertRaises(KeyboardInterrupt),
            ):
                family_nest.wait_for_running_restore(ctx)
        self.assertIs(ctx.config['family_nest']['restore_offered'], False)

    def test_setup_does_not_restore_while_the_dashboards_restore_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'check.json').write_text(json.dumps({'result': 'ok'}))
            listed = {'snapshots': [{'id': 'ab12', 'paths': ['/srv/photos']}]}
            (folder / 'client' / 'snapshots.json').write_text(json.dumps(listed))
            (folder / 'client' / 'restore-original.json').write_text('{}')
            said = []
            ctx = SimpleNamespace(log=said.append, config={'family_nest': {'restore_offered': False}})
            with (
                mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                mock.patch.object(family_nest, 'paired', return_value=True),
                mock.patch.object(family_nest, 'job'),
                mock.patch.object(family_nest, 'restore_running', return_value=True),
                mock.patch.object(family_nest, 'start_restore') as started,
                mock.patch.object(family_nest.questions, 'yes_no', return_value=True),
                mock.patch.object(family_nest.questions, 'ask', return_value='1'),
                self.assertRaises(KeyboardInterrupt),
            ):
                family_nest.offer_restore(ctx, '/bin/runtime')
            started.assert_not_called()
        self.assertIs(ctx.config['family_nest']['restore_offered'], False)
        self.assertIn('Setup stops here', said[-1])

    def test_a_dashboard_restore_into_a_new_folder_does_not_hold_setup(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            for state in ('running', 'failed'):
                page = {'state': state, 'original': False, 'message': 'connection lost'}
                (folder / 'client' / 'restore.json').write_text(json.dumps(page))
                ctx = SimpleNamespace(log=mock.Mock(), config={'family_nest': {}})
                with (
                    mock.patch.object(family_nest, 'nest_folder', return_value=folder),
                    mock.patch.object(family_nest, 'restore_running', return_value=True),
                    mock.patch.object(family_nest, 'wait_for_restore') as waited,
                ):
                    family_nest.wait_for_running_restore(ctx)
                waited.assert_not_called()
                self.assertEqual(ctx.config, {'family_nest': {}})

    def test_setup_waits_for_the_restore_and_says_how_it_goes(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            result = folder / 'client' / 'restore.json'
            result.write_text(json.dumps({'state': 'running'}))
            said, now = [], [0.0]

            def sleep(seconds):
                now[0] += seconds
                if now[0] > 200:
                    result.write_text(json.dumps({'state': 'completed', 'message': 'Restored into /.'}))

            ended = family_nest.wait_for_restore(
                folder, said.append, sleep=sleep, clock=lambda: now[0], running=lambda: True
            )
            self.assertEqual(ended['state'], 'completed')
            self.assertTrue(any('still restoring' in line for line in said))

    def test_setup_says_how_much_is_restored(self):
        self.assertEqual(family_nest.restored_so_far(None), '')
        progress = {'percent': 0.349, 'bytes_done': 349, 'total_bytes': 1000, 'part': 1, 'parts': 1}
        self.assertEqual(family_nest.restored_so_far(progress), ' 34% restored.')
        progress.update(part=2, parts=2)
        self.assertEqual(family_nest.restored_so_far(progress), ' Part 2 of 2: 34% restored.')

    def test_a_restore_job_that_is_gone_ends_the_wait(self):
        """The restore job was killed (or never started), leaving restore.json 'running':
        setup stops waiting instead of waiting for ever."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'client').mkdir()
            (folder / 'client' / 'restore.json').write_text(json.dumps({'state': 'running'}))
            sleeps = []
            ended = family_nest.wait_for_restore(
                folder, lambda line: None, sleep=sleeps.append, clock=lambda: 0.0, running=lambda: False
            )
            self.assertEqual(ended['state'], 'failed')
            self.assertIn('stopped before it was done', ended['message'])
            self.assertLess(len(sleeps), 3)


class HostSwitchedOffTests(unittest.TestCase):
    """Switching Family Nest off (or only its keeping of family backups) on a nest that keeps
    other homes' backups: the slots are named, and a typed answer is needed."""

    def nest_with_slots(self, folder):
        data = Path(folder)
        (data / 'nest' / 'host').mkdir(parents=True)
        slots = '{"slots": [{"id": "nest-a", "name": "Amy", "quota_gb": 500}, {"id": "nest-b", "quota_gb": 20}]}'
        (data / 'nest' / 'host' / 'slots.json').write_text(slots)
        units = data / 'units'
        units.mkdir()
        (units / family_nest.TICK_TIMER).write_text('')
        return SimpleNamespace(log=mock.Mock(), apply=True, config={**NO_APPS, 'data_mount': str(data)}), units

    def test_switching_off_names_the_slots_and_needs_switch_off_typed(self):
        with tempfile.TemporaryDirectory() as folder:
            ctx, units = self.nest_with_slots(folder)
            with (
                mock.patch.object(family_nest, 'SYSTEMD_UNITS', units),
                mock.patch.object(family_nest.guided_setup, 'interactive', return_value=True),
                mock.patch.object(family_nest, 'retire_all') as retire,
            ):
                asked = []

                def prompt(question):
                    asked.append(question)
                    return 'no'

                with self.assertRaises(RuntimeError) as kept:
                    family_nest.switched_off(ctx, prompt)
                retire.assert_not_called()
                self.assertIn('Amy (500 GB)', asked[0])
                self.assertIn('a family member (20 GB)', asked[0])
                self.assertIn('switch it on again', str(kept.exception))
                family_nest.switched_off(ctx, lambda _q: ' Switch off ')
                retire.assert_called_once()

    def test_an_unattended_run_never_switches_off_a_nest_that_keeps_backups(self):
        with tempfile.TemporaryDirectory() as folder:
            ctx, units = self.nest_with_slots(folder)
            with (
                mock.patch.object(family_nest, 'SYSTEMD_UNITS', units),
                mock.patch.object(family_nest.guided_setup, 'interactive', return_value=False),
                mock.patch.object(family_nest, 'retire_all') as retire,
            ):
                with self.assertRaises(RuntimeError) as kept:
                    family_nest.switched_off(ctx)
                retire.assert_not_called()
                self.assertIn('Amy', str(kept.exception))
            # Switched off before (its timer retired): nothing is asked again.
            (units / family_nest.TICK_TIMER).unlink()
            with mock.patch.object(family_nest, 'SYSTEMD_UNITS', units), mock.patch.object(family_nest, 'retire_all'):
                family_nest.switched_off(ctx)

    def test_the_backup_service_stops_and_the_slots_stay(self):
        ctx = SimpleNamespace(log=mock.Mock())
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(family_nest.subprocess, 'run') as run:
            manifest = Path(folder) / 'compose.yaml'
            family_nest.stop_service(ctx, manifest)  # never set up: nothing to stop
            run.assert_not_called()
            manifest.write_text('services: {}\n')
            run.return_value = SimpleNamespace(returncode=0)
            family_nest.stop_service(ctx, manifest)
            self.assertEqual(run.call_args.args[0][-1], 'down')
            self.assertIn('spaces and backups stay', ctx.log.call_args.args[0])


if __name__ == '__main__':
    unittest.main()


class SetupAgainTests(unittest.TestCase):
    """Setup run again: Tailscale down must not switch the nest side off, and switching
    Family Nest off unmounts its slots."""

    def test_the_nest_keeps_its_last_address_when_tailscale_is_down(self):
        folder = Path(tempfile.mkdtemp())
        saved = folder / 'settings.json'
        saved.write_text(json.dumps({'host': {'enabled': True, 'address': '100.1.2.3', 'host_name': 'gran'}}))
        self.assertEqual(family_nest.address_kept(saved), ('100.1.2.3', 'gran'))
        saved.write_text(json.dumps({'host': {'enabled': False}}))
        self.assertIsNone(family_nest.address_kept(saved))
        self.assertIsNone(family_nest.address_kept(folder / 'missing.json'))

    def test_switched_off_its_mounted_slots_are_unmounted(self):
        folder = Path(tempfile.mkdtemp())
        (folder / 'nest-a').mkdir()
        (folder / 'nest-b').mkdir()
        ran = []

        def run(argv, **_):
            ran.append(argv)
            return SimpleNamespace(returncode=0, stderr='')

        with mock.patch.object(family_nest.os.path, 'ismount', side_effect=lambda p: str(p).endswith('nest-a')):
            family_nest.unmount_slots(SimpleNamespace(log=mock.Mock()), folder, run)
        self.assertEqual(ran, [['umount', str(folder / 'nest-a')]])
