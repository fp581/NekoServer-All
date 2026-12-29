#!/usr/bin/env python3
"""Before setup starts: is this folder the newest NekoServer release? (README.md,
"Updating NekoServer").

A server is updated by running  sudo bash install.sh  in its NekoServer-All folder, and
setup offers "Review this update" when the folder holds a newer release than the server
runs. A folder that was never brought up to date still holds the release it
was downloaded as, so setup would find nothing to update and only offer to change
settings. This looks first: when GitHub has a newer
release than the folder on the server's channel, it says so and, for a folder made with
git clone, offers to get it (git checkout of the release, as the folder's owner).
install.sh then starts again with the new files.

  python3 release_folder.py

  python3 release_folder.py server-newer

Exit 0: go on with this folder. Exit 10: the folder now holds the newer release; run
install.sh again. Exit 11: nobody answered for an hour; setup stops, as it would at its
own next question. Nothing else here stops setup: no internet, GitHub not answering, a
folder git cannot update are said in a line, and setup goes on with the files it has.
With server-newer, exit 1 when the server already runs a newer release than this folder
(the dashboard or an update night upgraded it): setup from here would put the older
release back over it, so it stops and says where to get the newer one."""

import json
import os
import pwd
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import install_state
import setup_progress
from neko_common import (
    BUNDLE_MANIFEST,
    MY_SETTINGS,
    RELEASE_NUMBER,
    SHARED,
    SYSTEMD_UNITS,
    VERSION,
    release_name,
    release_rank,
    tag_rank,
)
from translatable import filled

ROOT = Path(__file__).resolve().parent
# The list the dashboard's daily check reads (runtime/src/updates.rs RELEASES).
RELEASES = 'https://api.github.com/repos/fp581/NekoServer-All/releases?per_page=30'
PAGE = 'https://github.com/fp581/NekoServer-All/releases'
INSTALL_FILE = 'nekoserver-install.sh'  # on each release's page (release/nekoserver-install.sh)
TIME_LIMIT = 15
UPDATED = 10  # install.sh: the folder changed, start again
UNANSWERED = 11  # install.sh: nobody is there, so setup stops rather than wait another hour
TAG = re.compile(SHARED['release_tag'])


def version(tag):
    """(rank, beta) of a release's tag: the rank as neko_common.tag_rank gives it, and
    whether the tag is a beta or a release candidate. None for a tag that is no release."""
    match = TAG.fullmatch(str(tag))
    return (tag_rank(tag), match.group(4) is not None) if match else None


def newest(releases, channel, current):
    """The tag of the newest release newer than `current` on `channel`, or None: the
    dashboard's rule (updates.rs newest_release). Never a draft; on the stable channel
    never a beta, nor a release GitHub marks as a pre-release. A server on 2.0.0-beta.1 is
    offered 2.0.0-beta.2, then 2.0.0-rc.1, then 2.0.0."""
    best = None
    here = tag_rank(current)
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get('draft'):
            continue
        found = version(release.get('tag_name', ''))
        if found is None or here is None:
            continue
        rank, beta = found
        if channel != 'beta' and (beta or release.get('prerelease')):
            continue
        # Of an old beta and a release of the same numbers ("v0.47.0-Beta", "v0.47.0"), the release.
        if rank > here and (best is None or (rank, not beta) > best[0]):
            best = ((rank, not beta), release['tag_name'])
    return best[1] if best else None


# The channel chosen with "Join the beta" or "Leave the beta" on the dashboard's Updates
# page, on the SSD next to the release check (runtime/src/updates.rs CHANNEL_FILE).
CHOSEN_CHANNEL = 'backups/updates/release-channel.json'
# The last upgrade's report, on the SSD (upgrade.py REPORT).
UPGRADE_REPORT = 'reports/jobs/upgrade.json'


def on_ssd(root, name):
    """The JSON file `name` on the server's SSD (my-config.json's data_mount), or None."""
    try:
        saved = json.loads((root / MY_SETTINGS).read_text())
        return json.loads((Path(str(saved.get('data_mount') or '/nonexistent')) / name).read_text())
    except (OSError, ValueError, AttributeError):
        return None


def channel(root=ROOT):
    """The server's release channel: the one chosen on the dashboard, else the settings'
    maintenance.nekoserver_channel; stable unless beta. The dashboard's choice is the newer
    one: a my-config.json that still says "stable" does not undo a "Join the beta"."""
    try:
        saved = json.loads((root / MY_SETTINGS).read_text())
    except (OSError, ValueError):
        return 'stable'
    if not isinstance(saved, dict):
        return 'stable'
    chosen = on_ssd(root, CHOSEN_CHANNEL)
    if isinstance(chosen, dict) and chosen.get('channel') in ('beta', 'stable'):
        return chosen['channel']
    wanted = (saved.get('maintenance') or {}).get('nekoserver_channel')
    return 'beta' if wanted == 'beta' else 'stable'


# Why GitHub's list could not be read (releases); each is followed by GOES_ON.
NO_REPLY = 'Setup could not look up the newest NekoServer: GitHub did not answer. Check the internet connection.'
REFUSED = 'Setup could not look up the newest NekoServer: GitHub answered with an error (HTTP {code}).'
UNREADABLE = 'Setup could not look up the newest NekoServer: GitHub gave an answer setup cannot read.'
LIMITED = (
    'Setup could not look up the newest NekoServer: GitHub allows only so many requests an hour from one internet '
    'connection, and that number is reached.'
)
LIMITED_UNTIL = LIMITED + ' It takes requests again at {time}.'
GOES_ON = 'Setup goes on with the NekoServer in this folder, and looks again the next time you run it.'


def refused(exc):
    """What to say about GitHub's HTTP error: its request limit when it says so (429, or a
    403 with no requests left), with the time it ends when GitHub gives it."""
    if exc.code != 429 and not (exc.code == 403 and exc.headers.get('x-ratelimit-remaining') == '0'):
        return filled(REFUSED, code=exc.code)
    ends = exc.headers.get('x-ratelimit-reset') or ''
    if not re.fullmatch(r'\d{1,11}', ends, re.ASCII):
        return LIMITED
    return filled(LIMITED_UNTIL, time=time.strftime('%H:%M', time.localtime(int(ends))))


def releases(opener=urllib.request.urlopen):
    """(GitHub's list of releases, None), or (None, why it could not be read)."""
    request = urllib.request.Request(
        RELEASES, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'NekoServer-setup'}
    )
    try:
        with opener(request, timeout=TIME_LIMIT) as answer:
            return json.loads(answer.read(2_000_000)), None
    except urllib.error.HTTPError as exc:
        exc.close()
        return None, refused(exc)
    except OSError:
        return None, NO_REPLY
    except ValueError:
        return None, UNREADABLE


def owner(root=ROOT):
    """The account the folder belongs to: git runs as it, so its files stay the person's."""
    try:
        return pwd.getpwuid(root.stat().st_uid).pw_name
    except (KeyError, OSError):
        return None


def is_clone(root):
    """The folder was made with git clone, which keeps .git beside the nekoserver folder."""
    return (root.parent / '.git').exists()


def git(root, *args, run=subprocess.run, user=None):
    command = ['git', '-C', str(root), *args]
    if user and user != 'root' and os.geteuid() == 0:
        command = ['runuser', '-u', user, '--', *command]
    return run(command, capture_output=True, text=True, timeout=300)


def folder_version(root=ROOT):
    """The release the folder's files are now (neko_common.py VERSION), or None."""
    try:
        text = (root / 'neko_common.py').read_text()
    except OSError:
        return None
    match = re.search(r"^VERSION = '(" + RELEASE_NUMBER + ")'", text, re.MULTILINE)
    return match.group(1) if match else None


def brought_up_to_date(root, tag, run=subprocess.run):
    """The release's tag fetched and checked out in the folder, as the folder's owner
    (git refuses when that would overwrite the person's own changes). This works whether
    the folder follows a branch or was left on an earlier release by the same advice.
    True when the folder now holds `tag` or newer; what went wrong is said."""
    user = owner(root)
    got = git(root, 'fetch', '--tags', '--quiet', run=run, user=user)
    if got.returncode == 0:
        got = git(root, 'checkout', '--quiet', tag, run=run, user=user)
    now = folder_version(root)
    if got.returncode == 0 and now is not None and tag_rank(now) >= tag_rank(tag):
        print(f'This folder now holds NekoServer {now}.')
        return True
    why = ((got.stderr or got.stdout or '').strip().splitlines() or ['git did not say why'])[-1]
    print(
        f'The folder could not be brought up to date ({why}). '
        f'Setup goes on with {VERSION}. To get {tag} by hand: run  git fetch --tags && git checkout {tag}  in {root} '
        f'(or download it from {PAGE}), then  sudo bash install.sh.'
    )
    return False


def put_back(root, tag):
    """What the last upgrade to `tag` said when it failed on this server and was put back,
    or None: the update night's rule (updates.rs put_back)."""
    last = on_ssd(root, UPGRADE_REPORT)
    if not isinstance(last, dict) or last.get('tag') != tag or last.get('status') not in ('partial', 'fail'):
        return None
    if last.get('nothing_changed') is True and last.get('put_back_before') is not True:
        return None
    return str(last.get('reason') or (last.get('missing') or ['its check did not pass'])[0])


def check(root=ROOT, ask=input, opener=urllib.request.urlopen, run=subprocess.run):
    """UPDATED when the folder was brought up to date, UNANSWERED when nobody answered,
    else 0 (see the module's words). A release that failed on this server and was put back
    is still offered, with why, but only a yes gets it: setup at a terminal has no way back.
    The copy of a release kept on the SSD is never brought up to date: setup is run there
    to finish a way back, and the newer release it would offer may be the one that failed."""
    if (root / BUNDLE_MANIFEST).is_file():
        return 0
    found, why = releases(opener)
    if why:
        print(f'{why} {GOES_ON}')
        return 0
    tag = newest(found, channel(root), VERSION)
    if tag is None:
        return 0
    print(f'\nNekoServer {tag} is out; this folder holds {VERSION}.')
    failed = put_back(root, tag)
    if failed:
        print(
            f'{tag} was tried on this server and did not pass, so the server went back to its release. What it said: {failed}'
        )
    choices = '[y/N]' if failed else '[Y/n]'
    if not is_clone(root):
        print(
            f'This folder was not made with git clone, so it cannot be updated from here. If NekoServer already runs '
            f'on this server, update it on the dashboard (Updates, then NekoServer upgrade). If not, download '
            f'{INSTALL_FILE} from {PAGE}/tag/{tag} and run  bash {INSTALL_FILE}. Setup goes on with {VERSION} now.'
        )
        return 0
    try:
        # Asked while install.sh holds setup's lock.
        with setup_progress.waiting_at_most_an_hour(print):
            question = f'Get {tag} now and update with it (git checkout {tag} in this folder)?'
            with setup_progress.asked_as('yesno', question):
                answer = (
                    ask(f'Get {tag} now and update with it (git checkout {tag} in this folder)? {choices} ')
                    .strip()
                    .lower()
                )
    except EOFError:
        if setup_progress.unanswered:
            print('Nothing was changed. Run  sudo bash install.sh  when you are ready.')
            return UNANSWERED
        answer = 'n'
    if answer not in ('y', 'yes') and (failed or answer):
        print(f'Setup goes on with {VERSION}.')
        return 0
    return UPDATED if brought_up_to_date(root, tag, run) else 0


def how_to_get(release, root):
    """How to get the files of `release`: with git in a clone, else with its install file."""
    if is_clone(root):
        return (
            f'Get {release} (git fetch --tags && git checkout v{release} in this folder, or download it from {PAGE}), '
            'then run  sudo bash install.sh  there.'
        )
    return f'Download {INSTALL_FILE} from {PAGE}/tag/v{release}, then run  bash {INSTALL_FILE}.'


def server_newer(root=ROOT, units=SYSTEMD_UNITS):
    """1 with the words said when the server runs a newer release than this folder holds
    (the one most of its services name, install_state.installed_version), else 0. The copy
    kept on the SSD is never refused: it finishes a way back to its release on purpose."""
    if (root / BUNDLE_MANIFEST).is_file():
        return 0
    named = install_state.unit_versions(units)[1]
    running = install_state.installed_version({'unit_versions': named, 'kept_versions': []})
    if running is None or running <= release_rank(VERSION):
        return 0
    newer = release_name(running)
    print(
        f'This server already runs NekoServer {newer}, and this folder holds the older {VERSION}: setup from here '
        f'would put {VERSION} back. {how_to_get(newer, root)}',
        file=sys.stderr,
    )
    return 1


if __name__ == '__main__':
    sys.exit(server_newer() if sys.argv[1:] == ['server-newer'] else check())
