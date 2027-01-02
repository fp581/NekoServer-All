"""qBittorrent came back from an old server that downloaded through a VPN, and the VPN's file did
not (download_vpn.held): it never goes on with the old downloads from the home address until the
file is here or the person switches the VPN off on purpose."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app_restore  # noqa: E402
import bring_back  # noqa: E402
import bring_back_journal as steps  # noqa: E402
import bring_back_summary  # noqa: E402
import download_vpn  # noqa: E402
from modules import media  # noqa: E402
from rebuilt_server import LAST_NIGHT, RebuiltServer  # noqa: E402


class HeldTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = RebuiltServer(folder.name, services=('sonarr', 'prowlarr', 'qbittorrent'))
        self.config = self.server.config
        self.config['media_apps']['downloads'] = True
        self.data = self.config['data_mount']
        self.said = []

    def night(self, compose):
        night = self.server.night({'qbittorrent/qBittorrent.conf': b'x'})
        path = night / 'payload/compose/qbittorrent/compose.yaml'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(compose)
        return night

    def brought_back(self, compose=None):
        """The journal once qBittorrent is back from a night with this Compose file."""
        journal = steps.Journal(self.config)
        journal.begin(True, ['qbittorrent'], made=LAST_NIGHT)
        bring_back.need_the_vpn(self.config, journal, self.night(media.BEHIND_VPN if compose is None else compose))
        journal.set('qbittorrent', steps.BACK)

    def keep_file(self):
        path = download_vpn.folder(self.data) / download_vpn.KINDS['wireguard']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('[Interface]\n')

    def for_setup(self, interactive=True, file=None, without=None):
        with mock.patch('questions.yes_no', return_value=without) as asked:
            kind = download_vpn.for_setup(self.config, self.said.append, interactive, lambda config, log: file)
        return kind, [call.args[0] for call in asked.call_args_list]

    def test_it_is_held_only_after_a_server_that_used_a_vpn(self):
        self.brought_back(compose='services:\n  qbittorrent:\n')
        self.assertFalse(download_vpn.held(self.config))
        self.assertIsNone(download_vpn.dashboard_choice(self.data))
        self.brought_back()
        self.assertTrue(download_vpn.held(self.config))
        self.assertIs(download_vpn.dashboard_choice(self.data), True)

    def test_a_vpn_file_that_is_here_holds_nothing_back(self):
        self.keep_file()
        self.brought_back()
        self.assertFalse(download_vpn.held(self.config))

    def test_setup_asks_for_the_file_and_leaves_it_stopped_without_an_answer(self):
        self.brought_back()
        self.assertEqual(self.for_setup(without=False), (None, ['vpn_go_without']))
        self.assertEqual(self.for_setup(interactive=False), (None, []))
        self.assertTrue(download_vpn.held(self.config))  # the switch was not turned off for it
        self.assertEqual(self.for_setup(file='wireguard')[0], 'wireguard')

    def test_only_a_choice_made_on_purpose_lets_it_go_without(self):
        self.brought_back()
        self.assertEqual(self.for_setup(without=True)[0], None)
        self.assertFalse(download_vpn.held(self.config))
        download_vpn.forget_dashboard_choice(self.config)  # the first page answered again
        self.assertFalse(download_vpn.held(self.config))

    def test_answering_the_first_page_again_is_not_such_a_choice(self):
        self.brought_back()
        download_vpn.forget_dashboard_choice(self.config)
        self.assertTrue(download_vpn.held(self.config))

    def test_its_container_has_no_way_out_and_is_not_started(self):
        values = (self.data, self.data, 1000, 1000, 'UTC', '127.0.0.1', self.data)
        prepared = media.prepared_manifests(['qbittorrent'], Path(self.data) / 'compose', values, {}, None, True)
        dest, content = prepared[0]['qbittorrent']
        self.assertNotIn('nekoserver-media', content)
        self.assertTrue(content.endswith('\nnetworks:\n  no-way-out:\n    internal: true\n'), content)
        plain = media.render(media.template('qbittorrent'), *values)
        self.assertEqual(media.without_host_adaptations(content), plain)
        ran = []
        context = mock.Mock(config=self.config)
        with (
            mock.patch.object(media, 'run_cmd', lambda argv, **how: ran.append(argv[-1])),
            mock.patch.object(media, 'verify_storage'),
            mock.patch.object(media, 'services_to_pull', return_value=[]),
            mock.patch.object(media, 'compose_up', side_effect=AssertionError('started')),
        ):
            self.assertIsNone(media.deployed(context, 'qbittorrent', (dest, content), None, []))
        self.assertEqual(ran, ['-q', 'stop', 'create'])

    def test_the_dashboards_retry_does_not_start_it_and_switching_off_does(self):
        self.brought_back()
        Path(self.data, 'reports').mkdir()
        given = []
        with (
            mock.patch.object(media, 'run_cmd'),
            mock.patch.object(media, 'deployed', lambda context, name, manifest, *more: given.append(manifest[1])),
            mock.patch('recovery_tools.lock', return_value=mock.MagicMock()),
            mock.patch.object(download_vpn, 'prowlarr_host_settings', side_effect=AssertionError('asked')) as asked,
        ):
            self.assertEqual(download_vpn.apply_once(self.config, self.said.append), 0)
            report = json.loads(Path(self.data, download_vpn.FACTS['report']).read_text())
            self.assertEqual((report['on'], report['wanted'], report['message']), (False, True, download_vpn.HELD_SAID))
            download_vpn.choose(self.data, False)
            asked.side_effect = OSError('stopped')
            download_vpn.apply_once(self.config, self.said.append)
        self.assertEqual([media.NO_WAY_OUT in content for content in given], [True, False])

    def test_the_end_of_setup_says_it_plainly(self):
        self.brought_back()
        rows = dict(bring_back_summary.said(self.config)[1])
        self.assertIn('Switch VPN off', rows[bring_back_summary.QBITTORRENT_HELD])

    def test_a_night_without_qbittorrent_says_nothing_of_a_vpn(self):
        self.assertFalse(app_restore.used_the_vpn(self.server.night({'sonarr/sonarr.db': b'x'})))


if __name__ == '__main__':
    unittest.main()
