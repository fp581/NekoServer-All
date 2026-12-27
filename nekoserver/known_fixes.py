"""The failures setup knows a fix for. A step that did not finish says why (its own
reason); when the reason is one of the kinds below, setup shows the fix under it, in the
terminal and in the setup window, with "Retry this step".

A failure NekoServer raises itself names its kind where it is raised (KnownFailure, Said):
the id is saved with the step's reason (`reason_id`), and the fix is found by it. Words
the failing program itself says (apt, pacman, dnf, zypper, Docker, curl) are still read,
and so are NekoServer's own reasons as earlier releases worded them, saved before ids
were (id_from_words). Each fix is a few steps a person can do, in the order to try them. Nothing here runs a command by itself: the
only action offered is trying the step again. The dashboard shows the same fix for a
step that still waits (its Needs attention), with the command to run setup again; it
never runs setup from a web page.

Adding an entry: its words are checked against real reasons in tests/test_known_fixes.py.
For words, the first entry that matches is the one shown, so the order below matters where
a reason has two kinds of words in it (a site not reached because the connection timed
out is "could not reach a site")."""

import os
import re
from types import MappingProxyType

from translatable import filled

RETRY = 'Then press Retry this step (or answer yes to "Retry this step now?" in the terminal).'

# How a person finds the drive in setup's list (drive_table.py): by its name and size on
# its row, and, for two that look alike, by the ID behind its Details (drive_table.details:
# "UUID <id>"), the one the message above names.
DRIVE_LIST_LOOK = (
    'Run setup again and look for the drive in its list by its name and size. If two look alike, open '
    'Details under each and compare the UUID there with the one the message above names.'
)


FIXES = (
    {
        'id': 'no_internet',
        'matches': (
            r'Temporary failure in name resolution',
            r'Could not resolve host',
            r'Name or service not known',
            r'Network is unreachable',
            r'No route to host',
        ),
        'title': 'This server could not reach a site it downloads from',
        'steps': (
            'Open any web page in a browser on this server. If none opens, it is offline: check its network cable '
            'or Wi-Fi, and that the router is on.',
            'If other pages open but the site named above does not, something on your network blocks it: a '
            'router or parental filter, an ad-blocker such as Pi-hole, a proxy or a VPN. Allow that site there, or '
            'switch the VPN off for now.',
            RETRY,
        ),
    },
    {
        'id': 'package_lock',
        'matches': (
            r'Could not get lock',
            r'is another process using it',
            r'unable to lock database',
            r'System management is locked',
            r'is still locked',
            r'holding the (yum|dnf) lock',
            r'Waiting for process with pid \d+ to finish',
        ),
        'title': 'Another program is installing or updating packages right now',
        'steps': (
            'Linux installs packages for one program at a time. Most often it is the desktop\'s own updater '
            '(Software, Discover, automatic updates) working in the background.',
            'Close the software app if it is open, and give it a few minutes to finish. Do not delete lock files '
            'by hand: that can break a half-installed package.',
            RETRY,
        ),
    },
    {
        'id': 'docker_down',
        'matches': (
            r'Cannot connect to the Docker daemon',
            r'Is the docker daemon running',
            r'error during connect',
        ),
        'title': 'Docker, which runs the apps, is not running',
        'steps': (
            'In a second terminal (Ctrl+Alt+T), start it:  sudo systemctl start docker',
            'If that fails, see why:  sudo journalctl -u docker -n 30 --no-pager  . Most often one of NekoServer\'s '
            'drives is not connected: Docker waits for the apps drive and the media drive, so nothing is ever '
            'written to the wrong place. Connect the drive and start Docker again.',
            RETRY,
        ),
    },
    {
        'id': 'disk_full',
        'matches': (r'No space left on device', r'Disk quota exceeded', r'\bENOSPC\b'),
        'title': 'A drive is full',
        'steps': (
            'See which one, in a second terminal (Ctrl+Alt+T):  df -h  (the line at or near 100%).',
            'Make room on it. On the system drive (the drive Linux runs from),  sudo journalctl --vacuum-size=200M  frees old logs, '
            'and the Downloads folder is the usual place for big files. On the apps drive or the media drive, move '
            'or delete what you no longer need.',
            RETRY,
        ),
    },
    {
        'id': 'drive_missing',
        'matches': (),
        'title': 'A drive NekoServer uses is not connected',
        'steps': (
            'Check the drive named above: its cable at both ends, and its power when it has its own (a USB case, '
            'a dock). A drive that just woke up can take half a minute to appear.',
            DRIVE_LIST_LOOK,
            'If you replaced that drive on purpose, do what the message above says to choose the new one.',
            RETRY,
        ),
    },
    {
        'id': 'download_timeout',
        'matches': (
            r'timed out',
            r'TLS handshake timeout',
            r'context deadline exceeded',
            r'Connection reset by peer',
        ),
        'title': 'A download took too long or was cut off',
        'steps': (
            'This is nearly always a slow or busy connection, or a download site having a bad moment. Anything '
            'already downloaded stays saved.',
            'Wait a minute, pause other big downloads on your network if there are any, and try again. If it '
            'keeps happening, try at another time of day.',
            RETRY,
        ),
    },
    {
        'id': 'server_slow',
        'matches': (),
        'title': 'The server was too slow to finish this in time',
        'steps': (
            'Most often the server was busy with something else, or short of memory. Close programs you do not need '
            'on it, and wait a few minutes.',
            'NekoServer needs 8 GB of memory or more. To see how much this server has, open a second terminal '
            '(Ctrl+Alt+T) and run:  free -h  . If it has less, add memory or choose fewer apps.',
            RETRY,
        ),
    },
    {
        'id': 'tailscale_certificate',
        'matches': (),
        'title': "Tailscale is still getting this server's HTTPS certificate",
        'steps': (
            'Check that "HTTPS Certificates" is switched on, on the DNS page of your Tailscale account: without it, '
            'Tailscale gives no certificate at all.',
            'If it is on, wait: the certificate comes from Let\'s Encrypt through Tailscale, and the first one can '
            'take a few minutes.',
            'If the message above names a time ("it allows the next one after ..."), no retry works before then: '
            'Let\'s Encrypt limits how many certificates one machine name gets in a week. Run setup again after '
            'that time, or give this server another name in Tailscale.',
            'Otherwise wait a few minutes. ' + RETRY,
        ),
    },
)


# The kinds of failure that are not a fix of their own: a slip in setup's own code (the
# card asks for a bug report), and Let's Encrypt's weekly limit (no retry works before the
# time it names; its fix is the certificate's).
OWN_CODE = 'own_code'
RATE_LIMITED = 'certificate_rate_limited'
FIX_OF = {fix['id']: fix for fix in FIXES}
FIX_OF[RATE_LIMITED] = FIX_OF['tailscale_certificate']
REASON_IDS = frozenset(FIX_OF) | {OWN_CODE}

# NekoServer's own reasons as the releases up to 2.0.0-rc.14 worded them, before each
# step's reason was saved with its id: a step that failed before an upgrade keeps only
# these words in setup's saved state. Frozen: never reworded, whatever the reasons say now.
OLD_OWN_WORDS = MappingProxyType(
    {
        'no_internet': (r'Could not reach \S+ \(',),  # host.unreachable
        'docker_down': (r'Docker is not running',),  # modules/onboarding.py, uninstaller.py
        'drive_missing': (
            r'\(UUID [^)]+\) is not connected',  # modules/storage.py gone_said; also the Rust check-drives
            r'The drive with ID \S+ is not connected',  # modules/storage.py validate_device
            r'Drive UUID \S+ not found',
            r'Drive check failed: .* nothing is mounted there',
            r'External drive missing',  # the Rust backup's USB_MISSING (backup.rs) up to 2.0.0-rc.14
            r'The USB backup drive you chose at setup is not connected',  # the same since: still words only
        ),
        'download_timeout': (
            r'^(docker .*\bpull|apt-get|dnf|zypper|pacman|Installing)\b.* did not finish within \d+ (seconds|minutes)',
        ),
        'server_slow': (r'did not finish within \d+ (seconds|minutes)',),  # any other command
        'tailscale_certificate': (r'Tailscale has not got the HTTPS certificate',),  # gateway_tools.https_problem
    }
)
OLD_NOT_BEFORE = 'allows the next one after'  # gateway_tools.rate_limit_why
OLD_OWN_CODE = 'unexpected problem in its own code'  # installer.code_error_reason


# The commands that download, by program: the arguments that make a run of it a download. A
# package manager's trial run (`apt-get -s install`) downloads nothing.
DOWNLOADS = MappingProxyType(
    {
        'docker': frozenset(('pull', '--pull')),
        'apt-get': frozenset(('update', 'install')),
        'dnf': frozenset(('install', 'repoquery')),
        'zypper': frozenset(('install', 'search')),
        'pacman': frozenset(('-S',)),
    }
)
TRIAL_RUN = '-s'


def timeout_id(command):
    """The kind of a command that did not finish in time, by the command itself
    (subprocess.TimeoutExpired.cmd): a download that was slow, or a slow server."""
    program, *arguments = [str(word) for word in command] if isinstance(command, (list, tuple)) else [str(command)]
    downloads = DOWNLOADS.get(os.path.basename(program), frozenset()) & set(arguments)
    return 'download_timeout' if downloads and TRIAL_RUN not in arguments else 'server_slow'


class KnownFailure(RuntimeError):
    """A failure whose kind NekoServer knows where it raises it: `reason_id` (a fix's id,
    OWN_CODE or RATE_LIMITED) is saved beside the words, so the fix is found by it.
    `short`: the reason's first sentence, for the card's "What failed" line ('' to cut it
    from the words)."""

    def __init__(self, words, reason_id, short=''):
        super().__init__(words)
        self.reason_id = reason_id
        self.short = short


class Said(str):
    """A reason a step returns rather than raises (its needs_setup result), with its kind
    as KnownFailure has it. It is the words themselves wherever words are wanted."""

    def __new__(cls, words, reason_id, short=''):
        said = super().__new__(cls, words)
        said.reason_id = reason_id
        said.short = short
        return said


# Ids the runtime saves for a kind of failure whose fix is another's (backup.rs reason_id).
SAME_FIX = MappingProxyType({'usb_missing': 'drive_missing'})


def known(reason_id):
    """The id itself when it is one of REASON_IDS (read from a file: anything else is
    ignored), or the id whose fix it shares (SAME_FIX), else None."""
    if isinstance(reason_id, str):
        reason_id = SAME_FIX.get(reason_id, reason_id)
    return reason_id if isinstance(reason_id, str) and reason_id in REASON_IDS else None


def reason_id_of(failure):
    """The id a KnownFailure or a Said carries, or None."""
    return known(getattr(failure, 'reason_id', None))


def short_of(failure):
    """The first sentence a KnownFailure or a Said carries, or ''."""
    found = getattr(failure, 'short', '')
    return found if isinstance(found, str) else ''


def id_from_words(reason):
    """The kind of a reason saved with its words alone: the words other programs say, and
    NekoServer's own as earlier releases worded them (OLD_*). None when neither is known."""
    text = str(reason or '')
    if OLD_NOT_BEFORE in text:
        return RATE_LIMITED
    for fix in FIXES:
        patterns = fix['matches'] + OLD_OWN_WORDS.get(fix['id'], ())
        if any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns):
            return fix['id']
    return OWN_CODE if OLD_OWN_CODE in text else None


def recorded_id(record):
    """The kind of a step's saved failure: its `reason_id`, else read from its words."""
    return known(record.get('reason_id')) or id_from_words(record.get('reason'))


def fix_for(reason, reason_id=None):
    """The known fix for a failure: {'id', 'title', 'steps', 'retry_step'}, or None when setup knows no
    fix for it. By its id when it has one, else by its words."""
    fix = FIX_OF.get(known(reason_id) or id_from_words(reason))
    if not fix:
        return None
    # Which step is "press Retry", for the dashboard, which has no Retry button and leaves it out.
    retry = next((number for number, step in enumerate(fix['steps']) if step is RETRY), None)
    return {'id': fix['id'], 'title': fix['title'], 'steps': list(fix['steps']), 'retry_step': retry}


def fix_of(record):
    """The known fix for a step's saved state ({'reason', 'reason_id'})."""
    return fix_for(record.get('reason'), record.get('reason_id'))


def lines(fix):
    """A fix as the terminal shows it."""
    return [filled('  What usually fixes it: {fix}.', fix=fix['title'])] + [
        f'    {number}. {step}' for number, step in enumerate(fix['steps'], 1)
    ]
