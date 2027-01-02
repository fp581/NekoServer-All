"""The old server's apps put in the place of apps that have data here (app_replace.py): asked
once with no as the main answer, everything set aside and nothing deleted, and an app that can't
be brought back keeps what it has."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import contextlib
import datetime as dt
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app_replace  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import bring_back_summary  # noqa: E402
import immich_copies  # noqa: E402
import immich_restore  # noqa: E402
import neko_common  # noqa: E402
import nextcloud_restore  # noqa: E402
import questions  # noqa: E402
import recovery_tools  # noqa: E402
import snapshot_restore  # noqa: E402
from fake_postgres import PowerCut  # noqa: E402
from modules import nextcloud as nextcloud_step, photos as photos_step  # noqa: E402
from neko_common import cloud_files  # noqa: E402
from rebuilt_server import DAY, LAST_NIGHT, NEW, OLD, RebuiltServer  # noqa: E402
from roomy import roomy_drive  # noqa: E402

HELD = {'sonarr/sonarr.db': b'shows', 'sonarr/config.xml': b'<x/>', 'radarr/radarr.db': b'films'}
HERE = {'sonarr.db': b'empty', 'logs/new.txt': b'log'}


def bring_back_time(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)


class ReplaceTests(unittest.TestCase):
    def setUp(self):
        roomy_drive(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.interactive = True
        self.answers = {}
        self.asked, self.stopped = [], []
        for target, name, stand_in in (
            (snapshot_restore.os, 'geteuid', lambda: 0),
            (bring_back, 'verify_storage', lambda config: None),
            (recovery_tools, 'lock', lambda config: contextlib.nullcontext()),
            (bring_back.guided_setup, 'interactive', lambda ctx: self.interactive),
            (bring_back.account_store, 'enabled', lambda config: False),
            (questions, 'yes_no', self.yes_no),
            (app_replace, 'stopped', lambda app, run=None: self.stopped.append(app)),
        ):
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.new_server()

    def new_server(self, name='server'):
        self.server = RebuiltServer(Path(self.folder.name) / name, services=('sonarr', 'radarr'))
        self.config = self.server.config
        self.server.night(HELD)
        self.server.night({'sonarr/sonarr.db': b'empty'}, made=LAST_NIGHT + 2 * DAY, origin=NEW)
        self.server.drive_id()
        for app in ('sonarr', 'radarr', 'bazarr'):
            for name, body in HERE.items():
                path = self.server.data / 'appdata' / app / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)

    def yes_no(self, key, *args, **values):
        questions.words(key, **values)
        self.asked.append((key, values.get('apps')))
        return self.answers.get(key)

    def run_step(self):
        self.asked.clear()
        with self.server.in_place():
            return bring_back.run(self.server.ctx)

    def aside(self, app):
        found = list((self.server.data / 'appdata').glob(f'{app}.before-*'))
        self.assertLessEqual(len(found), 1)
        return (
            {str(p.relative_to(found[0])): p.read_bytes() for p in found[0].rglob('*') if p.is_file()} if found else {}
        )

    def assert_replaced(self):
        self.assertEqual(self.server.settings('sonarr'), {'sonarr.db': b'shows', 'config.xml': b'<x/>'})
        self.assertEqual(self.server.settings('radarr'), {'radarr.db': b'films'})
        self.assertEqual((self.aside('sonarr'), self.aside('radarr')), (HERE, HERE))
        self.assertEqual(self.server.settings('bazarr'), HERE)  # the backup does not hold it
        self.assertFalse((self.server.data / bring_back.app_restore.STAGING).exists())

    def test_a_nest_that_answered_late_brings_the_old_apps_back_after_one_question(self):
        self.answers['bring_back_replace'] = True
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, [('bring_back_replace', 'Sonarr and Radarr')])
        self.assertEqual(self.stopped, ['sonarr', 'radarr'])
        self.assert_replaced()
        said = ' '.join(bring_back_summary.lines(self.config))
        self.assertIn('Brought back from', said)
        self.assertIn('sonarr.before-', said)
        self.assertIsNone(self.run_step())
        self.assertEqual(self.asked, [])

    def test_an_app_of_that_night_that_was_not_chosen_is_named(self):
        self.server.night({**HELD, 'lidarr/lidarr.db': b'music'}, made=LAST_NIGHT + 60)
        self.answers['bring_back_replace'] = True
        self.run_step()
        self.assertEqual(steps.Journal(self.config).fact('not_chosen'), ['lidarr'])

    def test_losses_accepted_before_are_not_accepted_of_this_backup(self):
        """Nor are those of an app this question is not about forgotten."""
        journal = steps.Journal(self.config)
        journal.begin(False)
        journal.note(**{bring_back.LOSSES: [steps.NEXTCLOUD, steps.IMMICH]})
        self.answers['bring_back_replace'] = True
        older = app_replace.Older(immich=immich_copies.Copy('v3.4.3', bring_back_time(LAST_NIGHT), Path('/c.sql')))
        with mock.patch.object(app_replace, 'found', return_value=older):
            app_replace.offer(self.server.ctx, journal)
        self.assertEqual(steps.Journal(self.config).fact(bring_back.LOSSES), [steps.NEXTCLOUD])

    def test_no_is_the_main_answer_and_is_remembered(self):
        self.assertEqual(questions.window('bring_back_replace', date='d', apps='a')['main'], 'no')
        self.answers['bring_back_replace'] = False
        self.run_step()
        self.run_step()
        self.assertEqual(self.asked, [])
        self.assertEqual((self.server.settings('sonarr'), self.stopped), (HERE, []))
        self.assertEqual(bring_back_summary.lines(self.config), [])

    def test_with_nobody_there_nothing_is_asked_or_changed_and_the_end_says_how(self):
        self.interactive = False
        self.assertIsNone(self.run_step())
        self.assertEqual((self.asked, self.server.settings('sonarr')), ([], HERE))
        self.assertIn('setup asks about them', ' '.join(bring_back_summary.lines(self.config)))

    def test_empty_apps_chosen_by_mistake_can_be_put_right_at_the_next_run(self):
        steps.Journal(self.config).begin(False)
        self.answers['bring_back_replace'] = True
        self.run_step()
        self.assert_replaced()

    def test_cut_off_after_any_step_the_next_run_finishes_and_loses_nothing(self):
        self.answers['bring_back_replace'] = True
        for target, name in ((app_replace.os, 'rename'), (steps.Journal, 'save')):
            for cut in range(1, 100):
                self.new_server(f'{name}-{cut}')
                whole = not self.cut_off(target, name, cut)
                self.assertIsNone(self.run_step())
                self.assert_replaced()
                if whole:
                    break
            self.assertGreater(cut, 6)

    def cut_off(self, target, name, count):
        real, left = getattr(target, name), [count]

        def counted(*args, **kwargs):
            done = real(*args, **kwargs)
            left[0] -= 1
            if left[0] == 0:
                raise PowerCut
            return done

        with mock.patch.object(target, name, counted):
            try:
                self.run_step()
            except PowerCut:
                return True
        return False

    def test_a_damaged_backup_leaves_the_app_with_what_it_has(self):
        damaged = next(self.server.media.glob(f'backups/media-applications/*{LAST_NIGHT}*/payload/appdata/radarr/*.db'))
        damaged.write_bytes(b'filmz')
        self.answers.update(bring_back_replace=True, bring_back_without=True)
        self.run_step()
        self.assertEqual((self.server.settings('radarr'), self.aside('radarr')), (HERE, {}))
        self.assertEqual(self.stopped, ['sonarr'])
        self.assertEqual(self.server.settings('sonarr')['sonarr.db'], b'shows')

    def test_what_waits_from_the_first_question_keeps_where_it_comes_from(self):
        """Immich and Nextcloud still wait, for their photos and files, when the second question
        is answered yes for the other apps."""
        waiting = {'immich_copy': {'version': 'v3.4.3'}, 'nextcloud_copy': {'version': '31.0.8'}}
        steps.Journal(self.config).begin(True, [steps.IMMICH, steps.NEXTCLOUD], done=True, **waiting)
        self.answers['bring_back_replace'] = True
        self.run_step()
        self.assert_replaced()
        journal = steps.Journal(self.config)
        self.assertEqual({name: journal.fact(name) for name in waiting}, waiting)
        self.assertEqual(journal.state(steps.IMMICH), steps.WAITING)

    def test_a_part_that_still_waits_is_not_offered_to_be_replaced(self):
        self.config['nextcloud']['enabled'] = True
        steps.Journal(self.config).begin(True, [steps.NEXTCLOUD], done=True)
        with self.server.in_place(), mock.patch.object(app_replace, 'older_nextcloud', return_value=(5.0, {'x': 1})):
            self.assertIsNone(app_replace.found(self.config, steps.Journal(self.config)).nextcloud)

    def test_a_server_that_never_changed_drives_is_asked_nothing(self):
        self.server.drive_id(OLD, since=0.0)
        newer = next(self.server.media.glob(f'backups/media-applications/*{LAST_NIGHT + 2 * DAY}*/manifest.json'))
        newer.write_text(json.dumps({**json.loads(newer.read_text()), 'origin': OLD}))
        self.run_step()
        self.assertEqual(self.asked, [])


class WholeAppTests(unittest.TestCase):
    """Immich and Nextcloud, set aside with their Compose files by their own steps."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = RebuiltServer(folder.name)
        self.server.with_photos()
        self.server.config['nextcloud']['enabled'] = True
        self.config = self.server.config
        self.server.drive_id()
        for target, name, stand_in in (
            (app_replace, 'stopped', mock.Mock()),
            (app_replace.guided_setup, 'interactive', lambda ctx: True),
        ):
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.live = {}
        for path in ('appdata/immich/postgres/PG_VERSION', 'compose/immich/compose.yaml', 'compose/immich/.env'):
            self.put(path, f'new {path}')
        for path in (nextcloud_restore.VERSION_PHP, 'compose/nextcloud/compose.yaml'):
            self.put(path, f'new {path}')
        self.put(nextcloud_restore.CONFIG_PHP, "'instanceid' => 'newone',")

    def put(self, path, text):
        (self.server.data / path).parent.mkdir(parents=True, exist_ok=True)
        (self.server.data / path).write_text(text)
        self.live[path] = text

    def here(self, part):
        return {
            path: text
            for path, text in self.live.items()
            if f'/{part}/' in path and (self.server.data / path).is_file()
            if (self.server.data / path).read_text() == text
        }

    def replacing(self, part, **facts):
        journal = steps.Journal(self.config)
        known = {app_replace.REPLACING: [part], app_replace.STAMP: 'S', immich_restore.WITHOUT_PHOTOS: True}
        journal.extend({part: steps.ASIDE}, answer=True, made=LAST_NIGHT, **{**known, **facts})
        return journal

    def test_only_a_copy_of_the_earlier_immich_counts(self):
        self.server.immich_copy(b'new', stamp='20270110T020000Z')
        copy = self.server.media / 'backups/immich-database/immich-20270110T020000Z.sql.json'
        copy.write_text(json.dumps({**json.loads(copy.read_text()), 'origin': NEW}))
        with self.server.in_place():
            self.assertIsNone(app_replace.older_immich(self.config))
            old = self.server.immich_copy(b'old', stamp='20261220T020000Z')
            note = old.with_name(old.name + '.json')
            note.write_text(json.dumps({**json.loads(note.read_text()), 'origin': OLD}))
            self.assertEqual(app_replace.older_immich(self.config).path, old)

    def test_the_backup_of_the_nextcloud_here_is_not_an_older_one(self):
        files = cloud_files(self.config)
        (files / 'appdata_newone').mkdir(parents=True)
        self.assertEqual(app_replace.current_id(self.config), 'newone')
        with self.server.in_place(), mock.patch.object(nextcloud_restore, 'newest_made', return_value=5.0) as made:
            self.assertEqual(app_replace.older_nextcloud(self.config), (None, None))
            (files / 'appdata_oldone').mkdir()
            self.assertEqual(app_replace.older_nextcloud(self.config), (5.0, None))
        accepted = made.call_args.args[1]
        self.assertEqual((accepted(OLD, 1.0), accepted(NEW, 1.0)), (True, False))

    def test_immich_goes_on_until_its_old_photos_can_come(self):
        """Nobody's old photos are here and no backup of them is connected."""
        old, new = '11111111-2222-3333-4444-555555555555', '99999999-2222-3333-4444-555555555555'
        sql = f'COPY public."user" (id) FROM stdin;\n{old}\n\\.\n'.encode()
        copy = self.server.immich_copy(sql)
        library = neko_common.photo_library(self.config)
        (library / 'upload' / new).mkdir(parents=True)
        (library / 'upload' / new / 'new.jpg').write_bytes(b'new')
        source = immich_restore.to_load(immich_copies.Copy('v3.4.3', None, copy))
        journal = self.replacing(steps.IMMICH, **{immich_restore.COPY: source, immich_restore.WITHOUT_PHOTOS: False})
        with self.server.in_place(), mock.patch.object(questions, 'yes_no', return_value=False) as asked:
            app_replace.make_room(self.server.ctx, steps.IMMICH)
            self.assertEqual((app_replace.stopped.called, asked.called), (False, False))
            self.assertIn('/immich/', ' '.join(self.here('immich')))
            self.assertIn(immich_restore.GOES_ON, ' '.join(bring_back_summary.lines(self.config)))
            app_replace.make_room(self.server.ctx, steps.IMMICH)
            asked.assert_called_once_with('immich_replace_without_photos')
            self.assertNotEqual(self.here('immich'), {})
            # A Family Nest brought the old library back: its people are the ones in the copy.
            (library / 'upload' / old).mkdir()
            app_replace.make_room(self.server.ctx, steps.IMMICH)
        self.assertEqual(self.here('immich'), {})
        self.assertEqual(steps.Journal(self.config).state(steps.IMMICH), steps.WAITING)
        self.assertEqual(journal.path, steps.Journal(self.config).path)

    def test_immich_is_set_aside_whole_and_put_back_when_the_old_one_cannot_come(self):
        self.replacing(steps.IMMICH)
        app_replace.make_room(self.server.ctx, steps.IMMICH)
        self.assertEqual(self.here('immich'), {})
        self.assertEqual(steps.Journal(self.config).state(steps.IMMICH), steps.WAITING)
        self.assertEqual(len(app_replace.set_aside_folders(self.config)), 2)
        meanwhile = self.server.data / 'compose/immich/compose.yaml'
        meanwhile.write_text('made meanwhile')
        self.assertTrue(app_replace.put_back(self.server.ctx, steps.IMMICH, 'it is damaged'))
        self.assertEqual(self.here('immich'), {p: t for p, t in self.live.items() if '/immich/' in p})
        failed = self.server.data / 'compose/immich.failed-S/compose.yaml'
        self.assertEqual(failed.read_text(), 'made meanwhile')  # nothing is deleted
        self.assertEqual(steps.Journal(self.config).state(steps.IMMICH), steps.WITHOUT)

    def test_nextclouds_files_are_set_aside_only_when_the_old_ones_come_from_the_usb_drive(self):
        files = cloud_files(self.config)
        files.mkdir(parents=True)
        (files / 'someone.txt').write_text('new')
        self.replacing(steps.NEXTCLOUD)
        app_replace.make_room(self.server.ctx, steps.NEXTCLOUD)
        self.assertTrue(nextcloud_restore.untouched(self.server.data))
        self.assertTrue((files / 'someone.txt').is_file())
        self.replacing(steps.NEXTCLOUD, **{app_replace.FILES_TOO: True, app_replace.STAMP: 'T'})
        with self.server.in_place():
            app_replace.make_room(self.server.ctx, steps.NEXTCLOUD)
            self.assertTrue((files / 'someone.txt').is_file())  # not connected: the one here goes on
            (self.server.usb / 'nextcloud/ana/files').mkdir(parents=True)
            self.server.plugged_in = True
            app_replace.make_room(self.server.ctx, steps.NEXTCLOUD)
        self.assertEqual(list(files.iterdir()), [])
        self.assertTrue((files.with_name('files.before-T') / 'someone.txt').is_file())

    def step(self, *outcomes, answer=True):
        """The app's step after it was set aside, each try with its outcome; (result, tries)."""
        tries = []

        def work():
            tries.append(self.here('immich') != {})
            outcome = outcomes[len(tries) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with mock.patch.object(questions, 'yes_no', return_value=answer) as asked:
            try:
                return app_replace.or_put_back(self.server.ctx, steps.IMMICH, work), tries
            finally:
                self.asked = asked.call_count

    def test_an_old_version_that_is_refused_gives_the_working_app_back(self):
        """Its Compose file is refused, or its download fails, before the old data is loaded."""
        self.replacing(steps.IMMICH)
        app_replace.make_room(self.server.ctx, steps.IMMICH)
        refused = RuntimeError('This Immich release asks for more access')
        with self.assertRaises(bring_back.StoppedHere):
            self.step(refused, answer=False)
        self.assertEqual((self.here('immich'), self.asked), ({}, 1))  # kept aside, to try again
        self.assertEqual(self.step(refused, 'started'), ('started', [False, True]))
        self.assertEqual(steps.Journal(self.config).state(steps.IMMICH), steps.WITHOUT)

    def test_nothing_more_is_asked_when_the_person_stopped_setup_or_nothing_is_aside(self):
        self.replacing(steps.IMMICH)
        app_replace.make_room(self.server.ctx, steps.IMMICH)
        with self.assertRaises(bring_back.StoppedHere):
            self.step(bring_back.StoppedHere('stop'))
        self.assertEqual(self.asked, 0)
        steps.Journal(self.config).set(steps.IMMICH, steps.BACK)
        with self.assertRaises(RuntimeError):
            self.step(RuntimeError('Immich did not start'))
        self.assertEqual(self.asked, 0)

    def test_both_steps_are_covered_from_where_the_app_is_set_aside(self):
        for module, name in ((photos_step, '_run'), (nextcloud_step, 'run')):
            source = inspect.getsource(getattr(module, name))
            after = source[source.index('make_room(') :]
            self.assertIn('or_put_back(', after)
            self.assertNotIn('compose_up(', after)

    def test_an_app_on_a_drive_of_its_own_is_set_aside_on_that_drive(self):
        """Its folder on the apps drive is only where that drive's is mounted: everything is moved
        beside the folder on the drive itself, so nothing crosses from one drive to another."""
        drives = self.server.root / 'drives'
        self.config['storage'] = {'big': {'uuid': 'u-1', 'fstype': 'ext4'}}
        self.config['install'] = {'photos': 'big', 'cloud': 'big'}
        with mock.patch.object(neko_common, 'EXTRA_MOUNTS', drives):
            for part, held in ((steps.IMMICH, 'postgres/PG_VERSION'), (steps.NEXTCLOUD, 'html/version.php')):
                own = drives / 'big/nekoserver/appdata' / part
                (own / held).parent.mkdir(parents=True)
                (own / held).write_text('in use')
                mounted = own.stat().st_ino
                self.replacing(part)
                app_replace.make_room(self.server.ctx, part)
                aside = own.with_name(f'{part}.before-S')
                self.assertEqual((aside / held).read_text(), 'in use')
                self.assertEqual((list(own.iterdir()), own.stat().st_ino), ([], mounted))
                self.assertIn(aside, app_replace.set_aside_folders(self.config))
                (own / 'half').write_text('made meanwhile')
                app_replace.put_back(self.server.ctx, part, 'why')
                self.assertEqual((own / held).read_text(), 'in use')
                self.assertTrue((own.with_name(f'{part}.failed-S') / 'half').is_file())

    def test_an_app_that_was_not_here_is_not_put_back(self):
        steps.Journal(self.config).begin(True, [steps.IMMICH])
        self.assertFalse(app_replace.put_back(self.server.ctx, steps.IMMICH, 'why'))


class StoppedTests(unittest.TestCase):
    def test_the_old_qbittorrent_is_gone_before_its_old_downloads_are_back(self):
        """Left there, it could be started from the dashboard outside the VPN."""
        with tempfile.TemporaryDirectory() as folder:
            here = Path(folder) / 'qbittorrent'
            here.mkdir()
            (here / 'downloads').write_text('new')
            commands, refused = [], [1]

            def run(argv, **how):
                commands.append((argv[1], (here / 'downloads').exists()))
                listed = 'abc\ndef\n' if '-aq' in argv else ''
                return SimpleNamespace(stdout=listed, returncode=refused.pop() if argv[1] == 'rm' and refused else 0)

            journal = mock.Mock(fact=lambda name: 'S')
            with (
                mock.patch.object(app_replace.stopped, '__defaults__', (run,)),
                mock.patch.object(app_replace.containers_removed, '__defaults__', (run,)),
            ):
                with self.assertRaisesRegex(RuntimeError, 'could not be removed'):
                    app_replace.set_aside('qbittorrent', here, journal, lambda line: None)
                self.assertTrue((here / 'downloads').exists())
                app_replace.set_aside('qbittorrent', here, journal, lambda line: None)
                self.assertEqual(commands[-1], ('rm', True))
                self.assertFalse((here / 'downloads').exists())

    def test_an_app_that_does_not_stop_is_not_touched(self):
        for still, raises in (('', False), ('abc\n', True)):
            shown = iter(['abc\n', still])

            def run(argv, **how):
                return SimpleNamespace(stdout=next(shown) if argv[1] == 'ps' else '', returncode=0)

            with self.assertRaisesRegex(RuntimeError, 'did not stop') if raises else contextlib.nullcontext():
                app_replace.stopped('sonarr', run)


if __name__ == '__main__':
    unittest.main()
