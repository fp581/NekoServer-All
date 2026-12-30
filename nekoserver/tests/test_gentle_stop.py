"""Every app that saves files gets two minutes to close when the server switches off, as in
the nightly backup, and Docker's service waits for them."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import neko_common  # noqa: E402
from modules import docker, nextcloud, photos  # noqa: E402

GRACE = f'{neko_common.APP_STOP_SECONDS}s'
CONFIG = {
    'data_mount': '/srv/nekoserver',
    'media_mount': '/mnt/nekoserver-media',
    'nextcloud': {},
    'storage': {},
}
# Nothing is lost when one of these is ended at once: a browser for searches, the VPN, the
# assistant (its model is only read) and Tailscale's machines (their state is written as it
# changes).
SAVES_NOTHING = {'byparr', 'gluetun', 'ollama', 'tailscale'}


def templates():
    """(service, its text) for each service of the Compose templates."""
    for file in sorted((ROOT / 'compose').glob('*.yaml')):
        services = file.read_text(encoding='utf-8').split('\nservices:\n')[-1].removeprefix('services:\n')
        services = re.split(r'\n(?=\S)', services)[0]
        for part in re.split(r'^(?=  [a-z])', services, flags=re.MULTILINE):
            name = re.match(r'  ([a-z-]+):\n', part)
            if name:
                yield name.group(1), part


class GentleStopTests(unittest.TestCase):
    def test_each_app_of_the_templates_gets_time_to_close(self):
        found = dict(templates())
        self.assertLessEqual({'jellyfin', 'sonarr', 'qbittorrent', 'rest-server'} | SAVES_NOTHING, set(found))
        for name, text in templates():
            with self.subTest(service=name):
                said = re.findall(r'^    stop_grace_period: (\S+)$', text, re.MULTILINE)
                self.assertEqual(said, [] if name in SAVES_NOTHING else [GRACE])

    def test_nextcloud_and_immich_get_time_to_close(self):
        services = nextcloud.model(CONFIG, 'nextcloud:31-apache')['services']
        given = {name for name, service in services.items() if service.get('stop_grace_period') == GRACE}
        self.assertEqual(given, {'database', 'nextcloud', 'cron'})
        text = photos.hardening()
        for name in ('immich-server', 'database'):
            self.assertRegex(text, rf'  {name}:\n(    .*\n)*    stop_grace_period: {GRACE}\n')
        self.assertEqual(text.count('stop_grace_period'), 2)

    def test_it_is_the_time_the_nightly_backup_gives(self):
        runtime = (ROOT / 'runtime/src/clean_stop.rs').read_text(encoding='utf-8')
        self.assertIn(f'const STOP_LIMIT: &str = "{neko_common.APP_STOP_SECONDS}";', runtime)

    def test_dockers_service_waits_longer_than_an_app_takes(self):
        self.assertGreater(docker.DOCKER_STOP_SECONDS, neko_common.APP_STOP_SECONDS + 5)
        golden = (ROOT / 'tests/golden').rglob('docker.service.d-10-nekoserver-storage.conf')
        texts = [file.read_text(encoding='utf-8') for file in golden]
        self.assertTrue(texts)
        for text in texts:
            service = text.split('[Service]\n')[1]
            self.assertIn(f'TimeoutStopSec={docker.DOCKER_STOP_SECONDS}\n', service)


if __name__ == '__main__':
    unittest.main()
