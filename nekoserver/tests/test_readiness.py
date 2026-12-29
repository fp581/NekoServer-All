"""The check before installing (readiness.py, readiness_changes.py, readiness_page.py): each
finding, what each stops, and that looking changes nothing."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import datetime as dt
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import capabilities  # noqa: E402
import host  # noqa: E402
import readiness  # noqa: E402
import readiness_changes  # noqa: E402
import readiness_page  # noqa: E402
from readiness import INFO, STOP, WARNING  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc)
UBUNTU = 'ID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\nPRETTY_NAME="Ubuntu 24.04.3 LTS"\n'
MINT = 'ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID="22"\nUBUNTU_CODENAME=noble\nPRETTY_NAME="Linux Mint 22"\n'
ARCH = 'ID=arch\nPRETTY_NAME="Arch Linux"\n'
FEDORA = 'ID=fedora\nVERSION_ID=44\nPRETTY_NAME="Fedora Linux 44"\n'
ROCKY = 'ID=rocky\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.0"\nPRETTY_NAME="Rocky Linux 10.0"\n'
SUSE = 'ID=opensuse-leap\nID_LIKE="suse opensuse"\nVERSION_ID="16.0"\nPRETTY_NAME="openSUSE Leap 16.0"\n'
LINUXES = {'arch': ARCH, 'debian': UBUNTU, 'fedora': FEDORA, 'rhel': ROCKY, 'suse': SUSE}
GIB_IN_KB = 1024**2
MB_FREE = 40_000
# What a program that only looks answers on a computer ready for NekoServer.
SAID = {
    'systemctl --version': 'systemd 255 (255.4)\n',
    'systemctl get-default': 'multi-user.target\n',
    'timedatectl show': 'yes\n',
}
# Programs a look may start: every one of them only prints.
LOOKS = (
    r'systemctl (--version|get-default|is-active)',
    r'timedatectl show',
    r'docker (ps|info|volume ls)',
    r'dpkg-query|rpm -q|pacman -Q|apt-cache policy',
    r'lslocks',
)


def at(hours=0):
    return readiness.Answer(date=NOW + dt.timedelta(hours=hours))


def disk(name, **more):
    return {
        'name': name,
        'size': '500107862016B',
        'type': 'disk',
        'fstype': None,
        'uuid': None,
        'mountpoint': None,
        'mountpoints': [None],
        'model': 'Samsung SSD 870',
        'rm': False,
        'tran': 'sata',
        'label': None,
        'wwn': None,
        'rota': False,
        **more,
    }


def part(name, **more):
    return disk(name, type='part', model=None, tran=None, **more)


class ReadinessCase(unittest.TestCase):
    """A made-up computer in a folder of the test's own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.said = dict(SAID)
        self.asked = []
        self.programs = {'systemctl', 'timedatectl'}
        self.write('etc/os-release', UBUNTU)
        self.write('proc/meminfo', f'MemTotal: {16 * GIB_IN_KB} kB\n')
        self.write('proc/cpuinfo', 'processor : 0\nmodel name : Intel(R) Core(TM) i5-8400\n')
        self.write('sys/fs/cgroup/cgroup.controllers', 'cpu memory\n')
        machine = mock.patch.object(capabilities.platform, 'machine', return_value='x86_64')
        machine.start()
        self.addCleanup(machine.stop)

    def write(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def run_command(self, argv, **_):
        line = ' '.join(argv)
        self.asked.append(line)
        said = next((text for start, text in self.said.items() if line.startswith(start)), None)
        return subprocess.CompletedProcess(argv, int(said is None), said or '', '')

    def computer(self, **more):
        given = {
            'run': self.run_command,
            'which': lambda name: '/usr/bin/' + name if name in self.programs else None,
            'root': str(self.root),
            'now': NOW.timestamp,
            'fetch': lambda url: at(),
            'inventory': lambda: {'blockdevices': []},
            'snapshots': list,
            'graphics': lambda: ['intel'],
            'render_nodes': lambda: [('intel', '/dev/dri/renderD128')],
            'port_taken': lambda ip, port: False,
            'port_holder': lambda port: 'lighttpd (process 812)',
            'room': lambda path: MB_FREE * readiness.MB,
            'signed_in': lambda: False,
            'packages_at': '/var/cache/apt',
            'least_free': 5120,
            'clean_hint': 'sudo apt-get clean',
        }
        return readiness.Computer(**{**given, **more})

    def found(self, check, **more):
        """The findings of one check, as (kind, words)."""
        return [(finding.kind, finding.words) for finding in check(self.computer(**more))]

    def only(self, check, **more):
        found = self.found(check, **more)
        self.assertEqual(len(found), 1, found)
        return found[0]


class LinuxTests(ReadinessCase):
    def test_a_tested_linux_is_a_fact(self):
        kind, words = self.only(readiness.linux)
        self.assertEqual(kind, INFO)
        self.assertEqual(words, 'Linux: Ubuntu 24.04.3 LTS. NekoServer is tested on this Linux with every release.')

    def test_linux_mint_is_experimental_and_its_base_is_named(self):
        self.write('etc/os-release', MINT)
        kind, words = self.only(readiness.linux)
        self.assertEqual(kind, WARNING)
        self.assertIn('Linux Mint 22 (built on Ubuntu noble)', words)
        self.assertIn('experimental', words)
        self.assertIn('keep a backup elsewhere', words)

    def test_a_linux_nekoserver_cannot_run_on_is_a_stop(self):
        self.write('etc/os-release', 'ID=alpine\nPRETTY_NAME="Alpine Linux"\n')
        self.assertEqual(self.found(readiness.linux), [])
        self.assertEqual(self.only(readiness.required)[0], STOP)

    def test_an_arm_processor_an_old_systemd_and_a_waiting_restart_are_stops(self):
        self.assertEqual(self.found(readiness.required), [])
        self.said['systemctl --version'] = 'systemd 240\n'
        self.assertIn('systemd 247 or newer is required', self.only(readiness.required)[1])
        self.said.update(SAID)
        self.write('run/reboot-required', '')
        self.assertEqual(self.only(readiness.required), (STOP, capabilities.RESTART_FIRST))
        (self.root / 'run/reboot-required').unlink()
        with mock.patch.object(capabilities.platform, 'machine', return_value='aarch64'):
            self.assertIn('x86-64 processor is required (found: aarch64)', self.only(readiness.required)[1])

    def test_selinux_stops_only_where_setup_has_no_rules_for_it(self):
        self.write('sys/fs/selinux/enforce', '1')
        self.assertEqual(self.only(readiness.required), (STOP, capabilities.SELINUX_ENFORCING))
        self.write('etc/os-release', FEDORA)
        self.assertEqual(self.found(readiness.required), [])
        self.assertIn((INFO, readiness.SELINUX_ON), self.found(readiness.system))

    def test_the_processor_is_named(self):
        self.assertEqual(self.only(readiness.processor), (INFO, 'Processor: Intel Core i5-8400.'))

    def test_memory_is_never_a_stop(self):
        for gib, kind, words in (
            (16, INFO, 'That is enough for all the apps'),
            (4, WARNING, 'With less than 8 GB'),
            (2, WARNING, 'or choose fewer apps'),
        ):
            with self.subTest(gib):
                self.write('proc/meminfo', f'MemTotal: {gib * GIB_IN_KB} kB\n')
                found = self.only(readiness.memory)
                self.assertEqual(found[0], kind)
                self.assertIn(f'Memory: {gib}.0 GB. ', found[1])
                self.assertIn(words, found[1])
        (self.root / 'proc/meminfo').unlink()
        self.assertEqual(self.only(readiness.memory)[0], INFO)


class DriveTests(ReadinessCase):
    def setUp(self):
        super().setUp()
        (self.root / 'dev').mkdir()
        for name in ('sda', 'sdb', 'sdc'):
            (self.root / 'dev' / name).touch()
        for name, answer in (('system_filesystem', ('u', 'ext4')), ('system_free_gb', 200)):
            patch = mock.patch.object(readiness.storage, name, return_value=answer)
            patch.start()
            self.addCleanup(patch.stop)
        shares = mock.patch.object(readiness.drive_table, 'mounted_shares', return_value=[])
        shares.start()
        self.addCleanup(shares.stop)

    def drives(self, *disks, **more):
        return self.found(readiness.drives, inventory=lambda: {'blockdevices': list(disks)}, **more)

    def test_a_full_system_drive_is_a_stop_that_names_the_room_and_what_to_do(self):
        kind, words = self.only(readiness.room, room=lambda path: 3500 * readiness.MB)
        self.assertEqual(kind, STOP)
        self.assertIn('only 3 GB free. Setup needs at least 5 GB', words)
        self.assertIn('sudo apt-get clean', words)
        self.assertEqual(self.found(readiness.room), [])

    def test_room_that_cannot_be_measured_is_a_warning(self):
        def unreadable(path):
            raise OSError('no')

        self.assertEqual(self.only(readiness.room, room=unreadable)[0], WARNING)

    def test_the_system_drive_and_a_new_drive(self):
        system = disk('sda', children=[part('sda1', fstype='ext4', uuid='u', mountpoint='/', mountpoints=['/'])])
        found = self.drives(system, disk('sdb', model='WD Red', rota=True, size='4000787030016B'))
        self.assertEqual([kind for kind, _ in found], [INFO, INFO])
        self.assertIn('Samsung SSD 870, 500 GB SSD, 41.9 GB free. Linux runs from this drive', found[0][1])
        self.assertIn('WD Red, 4.0 TB HDD', found[1][1])
        self.assertIn("Setup can't use it: it has no filesystem yet", found[1][1])

    def test_a_drive_that_is_not_open_is_said_not_to_be_looked_at(self):
        data = disk('sdb', children=[part('sdb1', fstype='xfs', uuid='1234', label='Familie Beispiel')])
        [(kind, words)] = self.drives(data)
        self.assertEqual(kind, INFO)
        self.assertIn('Setup can use it. It is not open, so setup did not look at what is on it.', words)
        self.assertNotIn('Beispiel', words)

    def test_a_drive_in_a_disk_array_is_a_warning(self):
        [(kind, words)] = self.drives(disk('sdc', fstype='linux_raid_member'))
        self.assertEqual(kind, WARNING)
        self.assertIn('part of a disk array (RAID)', words)

    def test_a_drive_something_else_uses_is_named_without_its_folder(self):
        mounted = part('sdb1', fstype='ext4', uuid='12', mountpoint='/mnt/Beispiel', mountpoints=['/mnt/Beispiel'])
        with mock.patch.object(readiness.drive_table, 'look_inside', return_value=(40, True)):
            [(_, words)] = self.drives(disk('sdb', children=[mounted]))
        self.assertIn(readiness.DRIVE_IN_USE, words)
        self.assertIn('about 40 % full', words)
        self.assertNotIn('Beispiel', words)

    def test_a_drive_unplugged_while_it_is_looked_at_went_away(self):
        (self.root / 'dev/sdb').unlink()
        [(kind, words)] = self.drives(disk('sdb'))
        self.assertEqual(kind, WARNING)
        self.assertIn('went away while setup was looking at it', words)

    def test_drives_that_cannot_be_listed_and_snapshots_are_warnings(self):
        def unlisted():
            raise RuntimeError('lsblk')

        self.assertEqual(self.only(readiness.drives, inventory=unlisted), (WARNING, readiness.DRIVES_UNREAD))
        [(kind, words)] = self.drives(snapshots=lambda: ['snapper'])
        self.assertEqual(kind, WARNING)
        self.assertIn('(snapper)', words)


class GraphicsTests(ReadinessCase):
    def test_each_kind_of_chip(self):
        self.assertEqual(self.only(readiness.graphics)[0], INFO)
        nvidia = self.only(readiness.graphics, graphics=lambda: ['nvidia'], render_nodes=list)
        self.assertEqual(nvidia[0], WARNING)
        self.assertIn('Graphics: NVIDIA.', nvidia[1])
        self.assertEqual(self.only(readiness.graphics, graphics=list, render_nodes=list), (WARNING, readiness.NO_CHIP))


class DockerTests(ReadinessCase):
    def container(self, name):
        self.write(f'var/lib/docker/containers/{name}/config.v2.json', f'{{"Name": "/{name}"}}')

    def test_docker_with_containers_is_a_stop_listing_their_names(self):
        self.programs.add('docker')
        self.container('portainer')
        self.container('pihole')
        kind, words = self.only(readiness.docker)
        self.assertEqual(kind, STOP)
        self.assertIn('holds 2 containers of its own (pihole and portainer)', words)
        # A Docker that does not run is never asked: with its socket switched on, that starts it.
        self.assertFalse([line for line in self.asked if line.startswith('docker')])

    def test_a_running_docker_is_asked(self):
        self.programs.add('docker')
        self.said.update({'systemctl is-active': 'active\n', 'docker ps': 'homeassistant\n'})
        self.assertIn('holds 1 container of its own (homeassistant)', self.only(readiness.docker)[1])
        self.said.update({'docker ps': '', 'docker info': '0 3\n', 'docker volume': ''})
        self.assertEqual(self.only(readiness.docker), (STOP, readiness.DOCKER_HOLDS_DATA))
        self.said['docker info'] = '0 0\n'
        self.assertEqual(self.only(readiness.docker), (INFO, readiness.DOCKER_EMPTY))

    def test_a_docker_that_gives_no_answer_is_not_called_full(self):
        self.said['systemctl is-active'] = 'active\n'
        computer = self.computer()
        [finding] = readiness.looked(readiness.docker, computer)
        self.assertEqual((finding.kind, finding.topic), (INFO, 'unchecked'))

    def test_a_snap_and_the_systems_own_container_packages_are_stops(self):
        (self.root / 'snap/docker').mkdir(parents=True)
        self.assertEqual(self.only(readiness.docker), (STOP, host.SNAP_DOCKER))
        (self.root / 'snap/docker').rmdir()
        with mock.patch.object(host.Debian, 'has', lambda self, name: name == 'docker.io'):
            kind, words = self.only(readiness.docker)
        self.assertEqual(kind, STOP)
        self.assertIn('sudo apt-get remove docker.io', words)

    def test_nekoservers_own_docker_is_no_finding(self):
        self.container('jellyfin')
        self.assertEqual(self.found(readiness.docker, server=True), [])

    def test_a_run_of_one_step_alone_is_not_stopped_by_it(self):
        self.container('portainer')
        self.assertEqual(self.only(readiness.docker, apps_ahead=False)[0], WARNING)

    def test_a_taken_port_names_the_program_and_the_app(self):
        kind, words = self.only(readiness.ports, port_taken=lambda ip, port: port == 8080)
        self.assertEqual(kind, WARNING)
        self.assertIn('Port 8080 is already used by lighttpd (process 812). qBittorrent needs this port', words)
        kind, words = self.only(readiness.ports, port_taken=lambda ip, port: port == 8787)
        self.assertIn('The dashboard normally uses this port, so setup gives it another one', words)
        self.assertEqual(self.found(readiness.ports, port_taken=lambda ip, port: True, server=True), [])


class InternetTests(ReadinessCase):
    def silent(self, *silent, problem='Connection refused'):
        return lambda url: readiness.Answer(problem=problem) if not silent or any(s in url for s in silent) else at()

    def test_no_internet_is_a_stop_and_one_blocked_registry_a_warning(self):
        self.assertEqual(self.only(readiness.internet)[0], INFO)
        self.assertEqual(self.only(readiness.internet, fetch=self.silent()), (STOP, readiness.NO_INTERNET))
        kind, words = self.only(readiness.internet, fetch=self.silent('ghcr.io'))
        self.assertEqual(kind, WARNING)
        self.assertIn("no answer from GitHub's app store (ghcr.io)", words)

    def test_a_server_set_up_already_goes_on_without_the_internet(self):
        found = self.only(readiness.internet, fetch=self.silent(), server=True)
        self.assertEqual(found, (WARNING, readiness.NO_INTERNET_SERVER))

    def test_a_wifi_login_page_is_no_internet(self):
        self.assertEqual(self.only(readiness.internet, fetch=self.silent('https://'))[0], STOP)

    def test_the_package_servers_of_this_linux_are_asked(self):
        for name, site in (
            ('debian', 'archive.ubuntu.com'),
            ('debian', 'download.docker.com'),
            ('fedora', 'pkgs.tailscale.com'),
            ('arch', 'archlinux.org'),
            ('suse', 'download.opensuse.org'),
        ):
            with self.subTest(name=name, site=site):
                self.write('etc/os-release', LINUXES[name])
                self.assertIn(site, ' '.join(readiness.sites_for(self.computer().family())))

    def test_a_site_that_never_answers_does_not_hold_the_check(self):
        waiting = readiness.threading.Event()
        self.addCleanup(waiting.set)
        answers = readiness.ask_sites({'https://a/': 'a'}, lambda url: waiting.wait(), wait=0.05)
        self.assertEqual(answers['https://a/'].problem, readiness.NO_ANSWER_IN_TIME)

    def test_a_refusal_of_the_sites_own_is_an_answer(self):
        import urllib.error

        refused = urllib.error.HTTPError('u', 401, 'no', {'Date': 'Sun, 20 Dec 2026 12:00:00 GMT'}, io.BytesIO())
        with mock.patch.object(readiness.urllib.request.OpenerDirector, 'open', side_effect=refused):
            self.assertEqual(readiness.site_answer('https://ghcr.io/'), at())
        with mock.patch.object(readiness.urllib.request.OpenerDirector, 'open', side_effect=OSError('no route')):
            self.assertEqual(readiness.site_answer('https://ghcr.io/').problem, 'no route')


class ClockTests(ReadinessCase):
    def test_clock_a_day_wrong_against_internet_is_a_stop(self):
        self.assertEqual(self.found(readiness.clock, fetch=lambda url: at(hours=20)), [])
        kind, words = self.only(readiness.clock, fetch=lambda url: at(hours=-24 * 30))
        self.assertEqual(kind, STOP)
        self.assertIn('clock says 20 December 2026, but the internet says 20 November 2026', words)
        self.assertIn('sudo timedatectl set-ntp true', words)

    def test_an_old_answer_a_site_kept_is_not_the_time(self):
        kept = self.found(readiness.clock, fetch=lambda url: at(hours=-72 if 'docker' in url else 0))
        self.assertEqual(kept, [])

    def test_a_clock_before_this_release_is_one_stop_not_two(self):
        early = dt.datetime(2025, 3, 3, tzinfo=dt.timezone.utc).timestamp
        self.assertEqual(self.found(readiness.clock, now=early), [])
        self.assertIn('2025-03-03', self.only(readiness.required, now=early)[1])

    def test_secure_downloads_refused_for_the_clock_are_not_called_no_internet(self):
        def refused(url):
            return readiness.Answer(problem='certificate verify failed: certificate is not yet valid')

        self.assertEqual(self.found(readiness.internet, fetch=refused), [])
        kind, words = self.only(readiness.clock, fetch=refused)
        self.assertEqual(kind, STOP)
        self.assertIn('clock looks wrong', words)

    def test_a_clock_the_network_does_not_keep_is_a_warning(self):
        self.said['timedatectl show'] = 'no\n'
        self.assertEqual(self.only(readiness.clock)[0], WARNING)


class OtherFindingTests(ReadinessCase):
    def test_tailscale(self):
        self.assertEqual(self.found(readiness.tailscale_here), [])
        self.programs.add('tailscale')
        self.assertEqual(self.only(readiness.tailscale_here), (INFO, readiness.TAILSCALE_THERE))
        signed_in = self.only(readiness.tailscale_here, signed_in=lambda: True)
        self.assertEqual(signed_in, (INFO, readiness.TAILSCALE_SIGNED_IN))

    def test_the_desktop_the_firewall_apparmor_and_control_groups(self):
        self.assertEqual(self.found(readiness.system), [(INFO, readiness.NO_DESKTOP)])
        self.write('etc/ufw/ufw.conf', 'ENABLED=yes\n')
        self.write('sys/module/apparmor/parameters/enabled', 'Y\n')
        (self.root / 'sys/fs/cgroup/cgroup.controllers').unlink()
        with mock.patch.object(capabilities, 'desktop_found', return_value='yes'):
            found = self.found(readiness.system)
        self.assertIn((INFO, readiness.DESKTOP), found)
        self.assertIn((INFO, readiness.APPARMOR_ON), found)
        self.assertIn((WARNING, readiness.CGROUP_OLD), found)
        [firewall] = [words for _, words in found if 'firewall is on' in words]
        self.assertIn('NekoServer never changes firewall rules itself', firewall)

    def test_secure_boot_is_said_only_when_it_is_on(self):
        self.assertEqual(self.found(readiness.secure_boot), [])
        variable = self.write(readiness.SECURE_BOOT, '')
        variable.write_bytes(b'\x06\x00\x00\x00\x01')
        self.assertEqual(self.only(readiness.secure_boot), (INFO, readiness.SECURE_BOOT_ON))
        variable.write_bytes(b'\x06\x00\x00\x00\x00')
        self.assertEqual(self.found(readiness.secure_boot), [])

    def test_a_nekoserver_that_is_here_already(self):
        here = {'kind': 'installed', 'version': '2.0.0', 'this_version': '2.1.0'}
        self.assertIn('Going on updates it to 2.1.0', self.only(readiness.already_here, here=here)[1])
        here['version'] = '2.1.0'
        self.assertIn('NekoServer 2.1.0 is already set up', self.only(readiness.already_here, here=here)[1])
        unfinished = self.only(readiness.already_here, here={'kind': 'unfinished'})
        self.assertEqual(unfinished, (INFO, readiness.PARTLY_THERE))
        self.assertEqual(self.found(readiness.already_here, here={'kind': 'nothing'}), [])

    def test_a_busy_package_manager_and_a_running_setup(self):
        self.assertEqual(self.found(readiness.at_work), [])
        self.said['lslocks'] = '/var/lib/dpkg/lock-frontend\n/run/nekoserver-setup.lock\n'
        self.assertEqual(self.found(readiness.at_work), [(INFO, readiness.PACKAGES_BUSY)])
        found = self.found(readiness.at_work, only_looking=True)
        self.assertEqual(found, [(INFO, readiness.PACKAGES_BUSY), (INFO, readiness.SETUP_RUNNING)])
        self.said['lslocks'] = ''
        self.write('var/lib/pacman/db.lck', '')
        self.assertEqual(self.found(readiness.at_work), [(INFO, readiness.PACKAGES_BUSY)])

    def test_a_check_that_cannot_read_the_computer_leaves_the_others(self):
        def broken():
            raise OSError('no')

        findings = readiness.gather(self.computer(graphics=broken))
        self.assertIn('unchecked', [finding.topic for finding in findings])
        self.assertIn('memory', [finding.topic for finding in findings])


class WholeCheckTests(ReadinessCase):
    def everything(self):
        return {str(p): p.lstat().st_mtime_ns for p in self.root.rglob('*')}

    def test_readiness_changes_nothing(self):
        for name, release in LINUXES.items():
            with self.subTest(name):
                self.write('etc/os-release', release)
                self.programs |= {'docker', 'tailscale'}
                self.said['systemctl is-active'] = 'active\n'
                before = self.everything()
                self.asked.clear()
                computer = self.computer()
                readiness.gather(computer)
                readiness_changes.ahead(computer)
                self.assertEqual(self.everything(), before)
                for line in self.asked:
                    self.assertRegex(line, '^(' + '|'.join(LOOKS) + ')')

    def test_a_container_that_appears_after_the_check_stops_setup(self):
        computer = self.computer()
        self.assertEqual(readiness.stops_now(computer), [])
        self.write('var/lib/docker/containers/x/config.v2.json', '{"Name": "/portainer"}')
        [words] = readiness.stops_now(self.computer())
        self.assertIn('portainer', words)

    def test_no_private_words_in_findings(self):
        self.write('etc/hostname', 'beispiel-pc')
        self.said['tailscale'] = '{"Self": {"HostName": "beispiel-pc"}}'
        self.programs.add('tailscale')
        mounted = part('sdb1', fstype='ext4', uuid='1-2', label='Beispiel', mountpoint='/home/beispiel/films')
        inventory = {'blockdevices': [disk('sdb', children=[mounted])]}
        with (
            mock.patch.object(readiness.drive_table, 'mounted_shares', return_value=[]),
            mock.patch.object(readiness.storage, 'system_free_gb', return_value=200),
        ):
            (self.root / 'dev').mkdir()
            (self.root / 'dev/sdb').touch()
            findings = readiness.gather(self.computer(inventory=lambda: inventory))
        self.assertIn('drive', [finding.topic for finding in findings])
        for finding in findings:
            self.assertNotIn('beispiel', finding.words.lower())
            self.assertIsNone(re.search(r'\b192\.168\.\d+\.\d+\b(?!/24)', finding.words))


class ChangesTests(ReadinessCase):
    def test_every_bootstrap_package_is_in_the_list(self):
        for name, release in LINUXES.items():
            with self.subTest(name):
                self.write('etc/os-release', release)
                computer = self.computer(missing_tools=('rsync', 'pciutils'))
                said = ' '.join(line for _, lines in readiness_changes.ahead(computer) for line in lines)
                family = computer.family()
                for wanted in (*host.APP_PACKAGES, *host.TOOLCHAIN_PACKAGES):
                    for package in family.names(wanted):
                        self.assertIn(package, said)
                self.assertIn('rsync and pciutils', said)
                self.assertEqual('pacman -Syu' in said, name == 'arch')
                self.assertEqual('download.docker.com' in said, name in ('debian', 'fedora', 'rhel'))

    def test_every_package_a_step_installs_is_named(self):
        """A package a step asks for (install(['caddy'])) is on the page, so that it can't grow
        out of date."""
        sources = [*ROOT.glob('*.py'), *ROOT.glob('modules/*.py')]
        asked = set()
        for path in sources:
            for names in re.findall(r"\.install\(\[('[^\]*]*)\]", path.read_text()):
                asked |= set(re.findall(r"'([a-z-]+)'", names))
        known = {name for wanted, _ in readiness_changes.OPTIONAL for name in wanted}
        known |= {*host.APP_PACKAGES, *host.TOOLCHAIN_PACKAGES, 'openssl'}
        # Lighting of the case, asked about on the dashboard, and a tool of dnf's own.
        self.assertEqual(asked - known - {'openrgb', 'needs-restarting', 'rustc-', 'cargo-'}, set())

    def test_the_short_form_lists_only_what_changes_this_time(self):
        self.write('etc/os-release', ARCH)
        [(_, lines)] = readiness_changes.ahead_again(self.computer())
        self.assertEqual(lines, [readiness_changes.ARCH_UPDATE, readiness_changes.KEPT])


class PageTests(ReadinessCase):
    def options(self, *argv):
        return readiness_page.reader().parse_args(argv)

    def shown(self, short=False, **more):
        computer = self.computer(**more)
        return readiness_page.page(readiness.gather(computer), computer, 'Nothing yet.', short)

    def test_the_groups_are_in_order_and_the_terminal_shows_every_word(self):
        shown = self.shown(room=lambda path: 0, graphics=list, render_nodes=list)
        self.assertEqual([group['kind'] for group in shown['groups']], [STOP, WARNING, INFO])
        self.assertTrue(shown['stopped'])
        said = '\n'.join(readiness_page.lines_of(shown))
        for group in shown['groups']:
            for line in group['lines']:
                self.assertIn('  - ' + line, said)
        self.assertNotIn(readiness_page.CHANGES_TITLE, said)  # nothing is about to change

    def test_a_ready_computer_reads_what_will_change(self):
        shown = self.shown()
        self.assertFalse(shown['stopped'])
        said = '\n'.join(readiness_page.lines_of(shown))
        self.assertIn(readiness_page.ALL_FINE, said)
        for part_shown in shown['changes']:
            for line in part_shown['lines']:
                self.assertIn(line, said)

    def test_the_short_form_leaves_the_facts_for_later(self):
        shown = self.shown(short=True, server=True)
        self.assertEqual(shown['groups'], [])
        self.assertTrue(shown['rest']['groups'])
        said = '\n'.join(readiness_page.lines_of(shown))
        self.assertNotIn('Processor:', said)
        self.assertIn('--readiness', said)

    def test_show_ends_with_1_only_when_something_stops_setup(self):
        for room, code in ((MB_FREE, 0), (0, 1)):
            said = []
            computer = self.computer(room=lambda path, room=room: room * readiness.MB)
            with mock.patch.object(readiness_page, 'this_computer', return_value=computer):
                self.assertEqual(readiness_page.show(self.options('show'), said.append), code)
            self.assertIn(readiness_page.NOTHING_CHANGED, '\n'.join(said))

    def test_the_option_shows_the_page(self):
        import installer

        with mock.patch.object(readiness_page, 'main', return_value=1) as shown:
            self.assertEqual(installer.main(['--readiness']), 1)
        shown.assert_called_once_with(['show'])

    def test_stops_says_why_and_that_nothing_was_changed(self):
        said = []
        computer = self.computer(room=lambda path: 0)
        with mock.patch.object(readiness_page, 'this_computer', return_value=computer):
            self.assertEqual(readiness_page.stops(self.options('stops'), said.append), 1)
        self.assertEqual(said[:2], [readiness_page.NOTHING_CHANGED, readiness_page.CHANGED_SINCE])
        self.assertIn('GB free', said[2])
        with mock.patch.object(readiness_page, 'this_computer', return_value=self.computer()):
            self.assertEqual(readiness_page.stops(self.options('stops'), said.append), 0)

    def test_setups_own_arguments_and_install_shs_facts_are_read(self):
        argv = ('show', '--packages-at', '/var/cache/apt', '--least-free', '5120', '--missing', 'rsync curl')
        options = self.options(*argv, '--', '--module', 'system', '--apply')
        with mock.patch.object(readiness, 'found_here', return_value={}):
            computer = readiness_page.this_computer(options)
        self.assertEqual(computer.missing_tools, ('rsync', 'curl'))
        self.assertEqual((computer.packages_at, computer.least_free), ('/var/cache/apt', 5120))
        self.assertFalse(computer.apps_ahead)
        self.assertTrue(computer.only_looking)

    def test_a_part_that_needs_no_docker_is_told_apart(self):
        config = readiness_page.read_settings(ROOT / 'config.json')
        for arguments, apps in (
            (['--wizard'], True),
            (['--profile', 'full', '--apply'], True),
            (['--profile=media', '--apply'], True),
            (['--profile', 'remote_access', '--apply'], False),
            (['--module', 'system', '--apply'], False),
        ):
            with self.subTest(arguments):
                self.assertEqual(readiness_page.installs_apps(arguments, config), apps)


class AskTests(ReadinessCase):
    """The page before setup's first change, and what each answer does."""

    def ask(self, *typed, computers=None, unattended=False, python_added=False, window=None):
        """(exit code, whether install.sh was started again, what was said) for these lines
        typed in the terminal; `computers`: the one each look finds."""
        lines, looks = iter(typed), iter(computers or [self.computer()] * 9)
        options = readiness_page.reader().parse_args(
            ['ask', *(['--unattended'] * unattended), *(['--python-added'] * python_added), '--', '--wizard']
        )
        said, started = [], []

        def prompt(question):
            said.append(question)
            try:
                return next(lines)
            except StopIteration:
                raise EOFError from None

        with (
            mock.patch.object(readiness_page, 'this_computer', side_effect=lambda _: next(looks)),
            mock.patch.object(readiness_page, 'start_setup', side_effect=lambda *given: started.append(given)),
        ):
            code = readiness_page.ask(options, said.append, prompt, lambda output: window)
        return code, bool(started), '\n'.join(said)

    def full(self):
        return self.computer(room=lambda path: 0)

    def test_only_a_yes_goes_on(self):
        for typed, starts in ((['yes'], True), (['Y'], True), (['no'], False), ([], False), (['', 'no'], False)):
            with self.subTest(typed):
                code, started, said = self.ask(*typed)
                self.assertEqual((code, started), (0, starts))
        self.assertIn(readiness_page.TYPE_YES_OR_NO, said)  # Enter alone does nothing

    def test_a_stop_offers_no_going_on(self):
        for typed in ('yes', 'go_on', ''):
            _, started, said = self.ask(typed, computers=[self.full()])
            self.assertFalse(started)
            self.assertNotIn('Go on to setup?', said)
            self.assertIn(readiness_page.NOTHING_CHANGED, said)

    def test_check_again_looks_from_scratch(self):
        _, started, said = self.ask('again', 'yes', computers=[self.full(), self.computer()])
        self.assertTrue(started)
        self.assertEqual(said.count(readiness_page.LOOKING), 2)

    def test_nobody_there_goes_on_unless_something_stops_setup(self):
        code, started, said = self.ask(unattended=True)
        self.assertTrue(started)
        self.assertNotIn('Type yes', said)
        self.assertEqual(self.ask(unattended=True, computers=[self.full()])[:2], (1, False))

    def test_python_installed_for_the_check_is_not_called_no_change(self):
        _, _, said = self.ask('no', python_added=True)
        self.assertIn(readiness_page.ONLY_PYTHON, said)
        self.assertNotIn(readiness_page.NOTHING_CHANGED, said)

    def test_looking_does_not_swap_the_prompt_the_window_answers(self):
        program = (
            'import builtins, readiness_page\n'
            'def ask(options):\n'
            '    before = builtins.input\n'
            '    import installer\n'
            '    return int(before is not builtins.input)\n'
            "readiness_page.ACTIONS['ask'] = ask\n"
            "raise SystemExit(readiness_page.main(['ask']))\n"
        )
        ran = subprocess.run([sys.executable, '-c', program], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(ran.returncode, 0, ran.stderr)

    def test_install_sh_starts_again_with_the_yes_and_its_own_arguments(self):
        started = []
        options = readiness_page.reader().parse_args(['ask', '--', '--profile', 'full', '--apply'])
        readiness_page.start_setup(options, {'WINDOW': 'x'}, lambda *given: started.append(given))
        [(program, argv, env)] = started
        self.assertEqual((program, argv), ('bash', ['bash', str(ROOT / 'install.sh'), '--profile', 'full', '--apply']))
        self.assertEqual(env['WINDOW'], 'x')
        self.assertEqual((env['NEKOSERVER_AGREED'], env['NEKOSERVER_RELEASE_CHECKED']), ('1', '1'))
        self.assertIn('"${NEKOSERVER_AGREED:-}"', (ROOT / 'install.sh').read_text())


if __name__ == '__main__':
    unittest.main()
