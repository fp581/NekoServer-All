"""A finished step's saved "success" is not enough on its own (resume_checks.py): before
"Continue unfinished setup" (--retry-failed) or "Retry this step" skips it, a quick look
that only reads says whether what it made is still there. Gone: the step is set up again,
with the steps that need it, in order, and one plain line says so. Could not look: nothing
changes. No look: trusted, as before. All simulated: no real Docker, drive or app."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import account_setup  # noqa: E402
import install_state  # noqa: E402
import installer  # noqa: E402
import resume_checks  # noqa: E402
import wizard  # noqa: E402

OK, GONE, NEW, UNKNOWN = resume_checks.OK, resume_checks.GONE, resume_checks.NEW, resume_checks.UNKNOWN
CONFIG = {
    'data_mount': '/srv/nekoserver',
    'media_mount': '/mnt/nekoserver-media',
    'storage': {'data_ssd': {'uuid': 'aaaa', 'fstype': 'ext4'}, 'media_hdd': {'uuid': 'bbbb', 'fstype': 'ext4'}},
}


def set_up_before(data, *apps):
    """What setup leaves of an app on the apps drive: its Compose file."""
    for app in apps:
        folder = Path(data) / 'compose' / app
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'compose.yaml').touch()


def mountinfo(tmp, *folders):
    """Linux's list of mounts with something mounted on each of `folders`."""
    path = Path(tmp) / f'mountinfo-{len(list(Path(tmp).iterdir()))}'
    lines = [
        f'{n} 1 8:1 / {folder.replace(" ", chr(92) + "040")} rw - ext4 /dev/sda1 rw' for n, folder in enumerate(folders)
    ]
    path.write_text('\n'.join(lines) + '\n')
    return path


class Looks(resume_checks.Looks):
    """Docker's list of containers as a test gives it (None: Docker did not answer)."""

    def __init__(self, containers):
        super().__init__({})
        self._containers = containers


class TheTable(unittest.TestCase):
    def test_every_step_is_either_looked_at_or_trusted_with_a_reason(self):
        steps = {path.stem for path in (ROOT / 'modules').glob('*.py') if not path.name.startswith('_')}
        self.assertEqual(set(resume_checks.CHECKS) | set(resume_checks.TRUSTED), steps)
        self.assertFalse(set(resume_checks.CHECKS) & set(resume_checks.TRUSTED))
        self.assertTrue(all(why.strip() for why in resume_checks.TRUSTED.values()))

    def test_the_drives(self):
        with tempfile.TemporaryDirectory() as tmp:
            both = mountinfo(tmp, '/', '/srv/nekoserver', '/mnt/nekoserver-media')
            cases = [
                # (what is mounted, the UUID findmnt gives, the answer)
                (both, {'/srv/nekoserver': 'aaaa', '/mnt/nekoserver-media': 'bbbb'}, OK),
                (mountinfo(tmp, '/', '/srv/nekoserver'), {'/srv/nekoserver': 'aaaa'}, GONE),
                (both, {'/srv/nekoserver': 'aaaa', '/mnt/nekoserver-media': 'cccc'}, GONE),  # another drive there
                (both, {}, OK),  # findmnt could not say: not a reason to redo anything
                (Path(tmp) / 'no-such-file', {}, UNKNOWN),
            ]
            for mounts, uuids, answer in cases:
                with (
                    self.subTest(mounts=mounts.read_text() if mounts.exists() else None, uuids=uuids),
                    mock.patch.object(resume_checks, 'MOUNTS', mounts),
                    mock.patch('shutil.which', return_value='/usr/bin/findmnt'),
                    mock.patch(
                        'neko_common.mounted_identity',
                        side_effect=lambda folder: (uuids[folder], 'ext4', '') if folder in uuids else None,
                    ),
                    mock.patch('os.path.realpath', side_effect=lambda path: str(path)),
                ):
                    self.assertEqual(resume_checks.drives(CONFIG, None)[0], answer)

    def test_a_drive_gone_is_said_in_plain_words(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch('os.path.realpath', side_effect=str):
            with (
                mock.patch.object(resume_checks, 'MOUNTS', mountinfo(tmp, '/srv/nekoserver')),
                mock.patch('neko_common.mounted_identity', return_value=('aaaa', 'ext4', '')),
            ):
                state, words = resume_checks.drives(CONFIG, None)
        self.assertEqual(state, GONE)
        self.assertEqual(
            resume_checks.said('storage', state, words),
            'The drive for the media files and the backups was set up before, but it is not connected at '
            '/mnt/nekoserver-media now: setting it up again. Nothing on your drives is erased.',
        )

    def test_the_program_that_runs_the_apps(self):
        cases = [
            ({'docker.service': 'active'}, OK),
            ({'docker.service': 'inactive', 'docker.socket': 'active'}, OK),  # starts when asked
            ({'docker.service': 'failed', 'docker.socket': 'inactive'}, GONE),
            ({}, UNKNOWN),  # systemctl could not be asked
        ]
        for units, answer in cases:
            with self.subTest(units=units), mock.patch.object(resume_checks, 'unit_state', side_effect=units.get):
                self.assertEqual(resume_checks.engine({}, None)[0], answer)

    def test_the_apps_of_a_step(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = {'data_mount': str(tmp), 'media': {'services': ['jellyfin', 'sonarr']}}
        set_up_before(tmp, 'jellyfin', 'sonarr')
        cases = [
            ({'jellyfin': ('running', 'healthy'), 'sonarr': ('running', 'not_defined')}, OK),
            ({'jellyfin': ('exited', 'unknown'), 'sonarr': ('running', 'not_defined')}, GONE),
            ({'jellyfin': ('running', 'healthy')}, GONE),  # Sonarr's container is not there at all
            ({'jellyfin': ('unknown', 'unknown'), 'sonarr': ('running', 'x')}, UNKNOWN),
            (None, UNKNOWN),  # Docker did not answer, or setup is not run as root
        ]
        for containers, answer in cases:
            with (
                self.subTest(containers=containers),
                mock.patch('finish_states.chosen_apps', return_value=[{'id': 'jellyfin'}, {'id': 'sonarr'}]),
            ):
                self.assertEqual(resume_checks.containers_of('media')(config, Looks(containers))[0], answer)

    def test_an_app_this_release_adds_is_new_and_was_not_set_up_before(self):
        # An upgrade from a release without Bazarr: its step finished then, for the other apps.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = {'data_mount': str(tmp)}
        set_up_before(tmp, 'jellyfin')
        look = resume_checks.containers_of('media')
        running = {'jellyfin': ('running', 'healthy')}
        with mock.patch('finish_states.chosen_apps', return_value=[{'id': 'bazarr'}, {'id': 'jellyfin'}]):
            added = look(config, Looks(running))
            both = look(config, Looks({}))
            set_up_before(tmp, 'bazarr')
            lost = look(config, Looks(running))
        self.assertEqual(added, (NEW, 'Bazarr is new on this server'))
        self.assertEqual(
            resume_checks.said('media', *added),
            'Bazarr is new on this server: setting it up now. Your library and settings stay as they are.',
        )
        # An app that was there and stopped is the more important one to say.
        self.assertEqual(both, (GONE, 'Jellyfin was set up before, but it is not running now'))
        self.assertEqual(lost, (GONE, 'Bazarr was set up before, but it is not running now'))

    def test_an_app_that_stopped_is_said_as_the_person_knows_it(self):
        with mock.patch('finish_states.chosen_apps', return_value=[{'id': 'jellyfin'}]):
            state, words = resume_checks.containers_of('media')({}, Looks({'jellyfin': ('exited', 'unknown')}))
        self.assertEqual(state, GONE)
        line = resume_checks.said('media', state, words)
        self.assertEqual(
            line,
            'Jellyfin was set up before, but it is not running now: setting it up again. '
            'Your library and settings stay as they are.',
        )
        self.assertNotIn('—', line)

    def test_tailscale_and_the_private_addresses(self):
        from modules import tailscale

        cases = [
            (True, True, OK, OK),
            (True, False, GONE, GONE),
            (False, False, UNKNOWN, UNKNOWN),  # Tailscale is not installed: nothing to say
        ]
        for there, connected, link, addresses in cases:
            with (
                self.subTest(there=there, connected=connected),
                mock.patch('shutil.which', return_value='/usr/bin/tailscale' if there else None),
                mock.patch.object(tailscale, 'connected', return_value=connected),
                mock.patch('gateway_tools.no_apps', return_value=False),
                mock.patch('gateway_tools.https_ready', return_value=connected),
            ):
                self.assertEqual(resume_checks.tailnet({}, None)[0], link)
                self.assertEqual(resume_checks.private_addresses({}, None)[0], addresses)

    def test_a_service_left_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            units = Path(tmp)
            (units / 'nekoserver-dashboard.socket').write_text('[Socket]\n')
            look = resume_checks.CHECKS['dashboard'][0]
            for state, answer in (('active', OK), ('inactive', GONE), ('failed', GONE), (None, UNKNOWN)):
                with (
                    self.subTest(state=state),
                    mock.patch('neko_common.SYSTEMD_UNITS', units),
                    mock.patch.object(resume_checks, 'unit_state', return_value=state),
                ):
                    self.assertEqual(look({}, None)[0], answer)
            # Never installed here (the step had nothing to do): not looked at.
            with mock.patch('neko_common.SYSTEMD_UNITS', units / 'none'):
                self.assertEqual(resume_checks.CHECKS['gateway_lan'][0]({}, None)[0], UNKNOWN)

    def test_the_saved_logins(self):
        saved = {
            'apps': {
                'jellyfin': {'state': 'verified'},
                'sonarr': {'state': 'needs_setup'},  # not proved before: not this look's
            }
        }
        refused = RuntimeError('the app did not accept the saved username and password')
        cases = [
            (None, OK),
            (refused, GONE),
            (account_setup.NotAnswering(503, 5), UNKNOWN),  # still starting: refused nothing
            (account_setup.NotRunning('not running'), UNKNOWN),
            (subprocess.TimeoutExpired('docker', 60), UNKNOWN),  # Docker slow to answer
        ]
        with tempfile.TemporaryDirectory() as tmp:
            config = {'data_mount': tmp}
            store = Path(tmp) / 'secrets' / 'accounts'
            store.mkdir(parents=True)
            (store / 'credentials.json').write_text('{}')
            for raised, answer in cases:
                with (
                    self.subTest(raised=raised),
                    mock.patch('os.geteuid', return_value=0),
                    mock.patch('account_store.load', return_value=saved),
                    mock.patch.object(account_setup, 'signs_in', side_effect=raised) as signs_in,
                ):
                    state, words = resume_checks.logins(config, Looks({'jellyfin': ('running', 'healthy')}))
                    self.assertEqual(state, answer)
                    signs_in.assert_called_once_with(config, 'jellyfin', seconds=resume_checks.LOGIN_WAIT)
            self.assertEqual(state, UNKNOWN)
            with mock.patch('os.geteuid', return_value=1000):
                self.assertEqual(resume_checks.logins(config, Looks({}))[0], UNKNOWN)  # only root reads them

    def test_a_restarting_download_vpn_is_could_not_check(self):
        # qBittorrent behind a VPN container that is restarting cannot be asked: that is
        # "could not check", never a refused login.
        vpn_id = 'b' * 64
        app = {'HostConfig': {'NetworkMode': 'container:' + vpn_id}}
        restarting = [{'State': {'Running': False, 'Restarting': True}}]
        with mock.patch.object(account_setup, 'docker', return_value=json.dumps(restarting)):
            with self.assertRaises(account_setup.NotRunning):
                account_setup.door('qbittorrent', app)

    def test_a_look_that_breaks_is_could_not_check(self):
        def broken(config, looks):
            raise KeyError('x')

        checks = {'media': (broken, ''), 'docker': (lambda c, looks: (OK, 'running'), '')}
        states = {'media': {'status': 'success'}, 'docker': {'status': 'success'}, 'photos': {'status': 'failed'}}
        found = resume_checks.looked({}, states, ['docker', 'media', 'photos', 'system'], checks)
        self.assertEqual(found, {'docker': (OK, 'running'), 'media': (UNKNOWN, 'the look stopped (KeyError)')})
        self.assertEqual(resume_checks.to_set_up(found), {})

    def test_what_needs_a_lost_step(self):
        modules = {
            'system': {'deps': []},
            'docker': {'deps': ['system']},
            'media': {'deps': ['docker']},
            'onboarding': {'deps': ['media']},
            'photos': {'deps': ['docker']},
        }
        self.assertEqual(resume_checks.needs('onboarding', modules), {'media', 'docker', 'system'})
        self.assertEqual(
            resume_checks.with_what_needs_them({'docker'}, modules, set(modules)),
            ['docker', 'media', 'onboarding', 'photos'],
        )
        self.assertEqual(resume_checks.with_what_needs_them({'media'}, modules, {'docker', 'media'}), ['media'])


class Step:
    """A setup step that notes each time it runs."""

    def __init__(self, ran, name, needs=()):
        self.ran, self.name, self.DEPENDENCIES = ran, name, list(needs)

    def run(self, ctx):
        self.ran.append(self.name)


NEEDS = {
    'system': [],
    'storage': ['system'],
    'docker': ['storage'],
    'media': ['docker'],
    'onboarding': ['media'],
    'photos': ['docker'],
    'tv': ['system'],
}


class ContinueLooksAgain(unittest.TestCase):
    """installer._execute with --retry-failed or a "Retry this step", over stand-in steps
    with the real step names, and the looks replaced by the answers a test gives."""

    def run_setup(self, states, answers, **how):
        ran, said = [], []
        modules = {name: {'object': Step(ran, name, needs), 'deps': needs} for name, needs in NEEDS.items()}
        checks = {step: ((lambda answer: lambda c, looks: answer)(answer), 'Kept.') for step, answer in answers.items()}
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.json'
            config.write_text(json.dumps({'data_mount': tmp + '/ssd', 'media_mount': tmp + '/hdd'}))
            (Path(tmp) / 'state').mkdir()
            (Path(tmp) / 'state/state.json').write_text(json.dumps(states))
            run = {'all': False, 'profile': None, 'module': None, 'retry_failed': False, 'apply': True}
            run.update(check=False, dry_run=False, config=str(config), state_dir=tmp + '/state', **how)
            args = argparse.Namespace(**run)
            with (
                mock.patch.object(installer, 'load_modules', return_value=modules),
                mock.patch.object(installer, 'validate_config'),
                mock.patch.object(installer, 'template_steps', return_value=([], False)),
                mock.patch('config_checks.validate'),
                mock.patch('native_runtime.payload'),
                mock.patch.object(installer, 'review_retention'),
                mock.patch.object(installer, 'save_profiles'),
                mock.patch.object(installer, 'tidy_old_releases'),
                mock.patch.object(installer, 'settle_upgrade'),
                mock.patch.object(installer.sys.stdin, 'isatty', return_value=False),
                mock.patch.object(resume_checks, 'CHECKS', checks),
                mock.patch('builtins.print', side_effect=lambda *a, **k: said.append(' '.join(map(str, a)))),
            ):
                code = installer._execute(args)
            after = json.loads((Path(tmp) / 'state/state.json').read_text())
        return code, ran, said, after

    DONE = {name: {'status': 'success'} for name in NEEDS} | {'photos': {'status': 'failed', 'reason': 'x'}}

    def test_a_finished_step_whose_apps_stopped_is_set_up_again_with_what_needs_it(self):
        gone = (GONE, 'Jellyfin was set up before, but it is not running now')
        code, ran, said, after = self.run_setup(
            self.DONE, {'media': gone, 'docker': (OK, 'running')}, retry_failed=True
        )
        self.assertEqual(code, 0)
        # What it needs first (as --retry-failed always ran them), then media, then what needs it.
        self.assertEqual(ran, ['system', 'storage', 'docker', 'media', 'onboarding', 'photos'])
        self.assertNotIn('tv', ran)
        line = 'Jellyfin was set up before, but it is not running now: setting it up again. Kept.'
        self.assertEqual(sum(line in text for text in said), 1)
        self.assertTrue(all(record['status'] == 'success' for record in after.values()))

    def test_a_look_that_could_not_run_changes_nothing(self):
        for answer in ((UNKNOWN, 'Docker did not answer'), (OK, 'running')):
            with self.subTest(answer=answer):
                _code, ran, said, _after = self.run_setup(self.DONE, {'media': answer}, retry_failed=True)
                self.assertEqual(ran, ['system', 'storage', 'docker', 'photos'])
                self.assertFalse(any('setting it up again' in text for text in said))

    def test_a_step_with_no_look_is_trusted_as_before(self):
        # Only "tv" would say gone, and it has no look here: its saved result stands.
        _code, ran, _said, _after = self.run_setup(self.DONE, {}, retry_failed=True)
        self.assertEqual(ran, ['system', 'storage', 'docker', 'photos'])

    def test_retry_this_step_sets_up_first_what_it_needs_that_is_gone(self):
        states = {**self.DONE, 'onboarding': {'status': 'failed', 'reason': 'x'}}
        gone = (GONE, 'The program that runs your apps (Docker) was set up before, but it is not running now')
        _code, ran, said, _after = self.run_setup(
            states, {'docker': gone, 'media': (UNKNOWN, 'Docker did not answer')}, retry_step='onboarding'
        )
        self.assertEqual(ran, ['docker', 'media', 'onboarding'])
        self.assertTrue(any(text.endswith(gone[1] + ': setting it up again. Kept.') for text in said))
        # Nothing gone: only the step, as before.
        _code, ran, _said, _after = self.run_setup(states, {'docker': (OK, 'running')}, retry_step='onboarding')
        self.assertEqual(ran, ['onboarding'])

    def test_a_full_run_looks_at_nothing(self):
        # Every step runs anyway (the wizard's usual run runs the full profile).
        args = argparse.Namespace(profile='full', module=None, retry_failed=True, retry_step=None)
        with mock.patch.object(resume_checks, 'looked') as looked:
            self.assertEqual(installer.looked_again(args, {}, self.DONE, {}), {})
        looked.assert_not_called()


PLAN = ['system', 'storage', 'docker', 'media', 'onboarding', 'dashboard']


class TheFoundPage(unittest.TestCase):
    """ "NekoServer was found on this server" after a setup that was cut off."""

    def seen(self, states, checked=None):
        return {
            'this_version': (1, 1, 0), 'settings': '/x/my-config.json', 'older': [], 'location': '/srv/nekoserver',
            'units': True, 'unit_versions': [(1, 1, 0)], 'kept_versions': [], 'engine': True, 'states': states,
            'plan': PLAN, 'optional': [], 'jobs': [], 'drives_named': True, 'missing': [], 'missing_groups': {},
            'checked': checked or {},
        }  # fmt: skip

    def test_a_run_cut_off_by_a_restart_says_so_and_what_continue_does(self):
        states = {'system': 'success', 'storage': 'success', 'docker': 'success', 'media': 'running'}
        checked = {'storage': (OK, ''), 'docker': (OK, '')}
        found = install_state.judge(self.seen(states, checked))
        job = found['job']
        self.assertEqual((found['kind'], found['default']), ('unfinished', 'continue'))
        self.assertEqual((job['step'], job['cut'], job['done'], job['checked']), ('media', True, 3, 2))
        self.assertEqual(
            wizard.found_said(found),
            [
                'Setup was cut off while it worked on Media apps (the server was restarted, or setup was '
                'closed). Finished steps stay finished. Continue picks up there. 3 other steps are finished. 2 of '
                'them were checked just now.'
            ],
        )

    def test_a_step_left_for_the_person_is_where_setup_stopped_not_the_one_waiting_for_it(self):
        """The Tailscale sign-in left for later, and the step after it waiting for it: the
        page names the sign-in, not the later step, as where setup stopped."""
        states = {'system': 'success', 'storage': 'needs_setup', 'docker': 'blocked', 'media': 'blocked'}
        job = install_state.judge(self.seen(states))['job']
        self.assertEqual((job['step'], job['done']), ('storage', 1))

    def test_the_parts_done_after_the_step_that_waits_are_counted_too(self):
        """The count of parts done includes those after the one where setup stopped, not
        only the earlier ones."""
        states = {'system': 'success', 'storage': 'needs_setup', 'docker': 'success', 'media': 'success'}
        job = install_state.judge(self.seen(states))['job']
        self.assertEqual((job['step'], job['done']), ('storage', 3))
        self.assertIn('3 other steps are finished', wizard.stopped_said(job)[0])

    def test_it_picks_up_at_the_earliest_step_whose_result_is_gone(self):
        states = {'system': 'success', 'storage': 'success', 'docker': 'success', 'media': 'failed'}
        words = 'The program that runs your apps (Docker) was set up before, but it is not running now'
        checked = {'storage': (OK, ''), 'docker': (GONE, words)}
        job = install_state.judge(self.seen(states, checked))['job']
        self.assertEqual((job['step'], job['cut'], job['done'], job['checked']), ('docker', False, 2, 1))
        self.assertEqual(
            wizard.found_said({'kind': 'unfinished', 'job': job}),
            [
                'Setup stopped at Docker. Continue picks up there. 2 other steps are finished. 1 of them was '
                'checked just now.',
                words + ': Continue sets it up again. Your apps and their settings stay as they are.',
            ],
        )

    def test_an_app_this_release_adds_is_said_as_new(self):
        states = {
            'system': 'success',
            'storage': 'success',
            'docker': 'success',
            'media': 'success',
            'onboarding': 'failed',
        }
        job = install_state.judge(self.seen(states, {'media': (NEW, 'Bazarr is new on this server')}))['job']
        self.assertEqual(job['step'], 'media')
        self.assertEqual(
            wizard.stopped_said(job)[1],
            'Bazarr is new on this server: Continue sets it up. Your library and settings stay as they are.',
        )

    def test_checked_is_said_only_of_what_was_looked_at(self):
        states = {'system': 'success', 'storage': 'success', 'docker': 'failed'}
        job = install_state.judge(self.seen(states))['job']
        self.assertEqual(
            wizard.stopped_said(job), ['Setup stopped at Docker. Continue picks up there. 2 other steps are finished.']
        )
        both = install_state.judge(self.seen(states, {'system': (OK, ''), 'storage': (OK, '')}))['job']
        self.assertIn('2 other steps are finished and were checked just now.', wizard.stopped_said(both)[0])

    def test_the_looks_are_asked_only_for_a_setup_that_was_cut_off(self):
        asked = mock.Mock(return_value={})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'nekoserver'
            root.mkdir()
            seen = install_state.look(root=root, units=Path(tmp) / 'units', journals=(), recheck=asked)
        asked.assert_not_called()  # nothing of a setup here
        self.assertEqual(seen['checked'], {})


class NoSecondAccountOnAResumedRun(unittest.TestCase):
    """A resumed run signs in to each app with the saved login first; an account is made
    only when that fails and the app has none yet. Once proved, the login is never
    allowed to make one again (allow_create off)."""

    class App:
        """An app's sign-in that takes `takes` (the saved login, or None for none)."""

        def __init__(self, takes, info=None):
            self.takes, self.info, self.calls, self.headers = takes, info or {}, [], {'Authorization': 'x'}

        def call(self, path, method='GET', body=None, **how):
            self.calls.append((method, path))
            if path in ('/Users/AuthenticateByName', '/api/auth/login', '/auth/login'):
                given = (body or {}).get('Username') or (body or {}).get('email') or (body or {}).get('username')
                if given != self.takes:
                    raise account_setup.HTTPFailure(401)
                return {
                    'User': {'Name': given, 'Policy': {'IsAdministrator': True}},
                    'AccessToken': 't',
                    'isAdmin': True,
                    'userEmail': given,
                    'accessToken': 't',
                    'username': given,
                    'token': 't',
                }
            return self.info

    MADE = {'/Startup/User', '/api/auth/admin-sign-up', '/auth/createAdmin'}

    def test_a_saved_login_that_signs_in_makes_no_account(self):
        for app in ('jellyfin', 'immich', 'navidrome'):
            with self.subTest(app=app):
                client = self.App('neko', {'StartupWizardCompleted': True})
                getattr(account_setup, app)(client, {'username': 'neko', 'password': 'pw', 'allow_create': False})
                self.assertFalse({path for _, path in client.calls} & self.MADE)

    def test_a_refused_login_on_a_resumed_run_makes_none_either(self):
        for app in ('jellyfin', 'immich', 'navidrome'):
            with self.subTest(app=app):
                client = self.App('someone-else', {'StartupWizardCompleted': False, 'isInitialized': False})
                with self.assertRaisesRegex(RuntimeError, "setup doesn't create or reset one"):
                    getattr(account_setup, app)(client, {'username': 'neko', 'password': 'pw', 'allow_create': False})
                self.assertFalse({path for _, path in client.calls} & self.MADE)

    def test_a_login_proved_once_is_never_allowed_to_make_one_again(self):
        saved = {}
        entry = {'username': 'neko', 'password': 'pw', 'allow_create': True, 'state': 'planned'}
        with (
            mock.patch.object(account_setup.store, 'get', return_value=entry),
            mock.patch.object(account_setup.store, 'update', side_effect=lambda c, a, **v: saved.update(v)),
            mock.patch.object(account_setup, 'verify_project'),
            mock.patch.object(account_setup, 'wait'),
            mock.patch.object(account_setup, 'account_step', return_value=None),
        ):
            pending = account_setup.provision({'data_mount': '/x'}, ['jellyfin'], lambda line: None, mock.Mock())
        self.assertEqual((pending, saved), ([], {'state': 'verified', 'allow_create': False}))


if __name__ == '__main__':
    unittest.main()
