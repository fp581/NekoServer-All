"""What setup has done so far of bringing a rebuilt server's apps back (bring_back.py), saved
on the apps drive after each part: after a power cut the next setup run goes on where the last
one stopped, without asking again, and nothing is brought back twice."""

import os
from pathlib import Path
import time

from neko_common import atomic_json, read_journal, safe_path

FILE = 'installer/bring-back.json'  # on the apps drive
FORMAT = 'neko-bring-back-v1'

# How far one part (an app, the logins, the download VPN, the photos, Immich's database, Nextcloud) is.
WAITING = 'waiting'  # to be brought back; nothing of it is in its place yet
# To be brought back, and what the app has here is to be set aside first (app_replace.py). Of a media
# app, the old settings are checked and complete in the staging folder by then.
ASIDE = 'aside'
PLACING = 'placing'  # checked and complete in the staging folder, being put in its place
BACK = 'back'  # in its place
HAS_DATA = 'has-data'  # the app has data on this server already, so it was left as it is
NOT_HELD = 'not-held'  # the backup does not hold it
WITHOUT = 'without'  # it could not be brought back, and the person went on without it
UNFINISHED = frozenset({WAITING, PLACING})
STILL_TO_COME = UNFINISHED | {ASIDE}

LOGINS, VPN = 'logins', 'vpn'  # the parts beside the media apps ...
# ... and what comes back in the apps' own steps: Immich's photos, its database, and Nextcloud.
PHOTOS, IMMICH, NEXTCLOUD = 'photos', 'immich', 'nextcloud'

# What else the journal keeps.
MADE = 'made'  # when the newest thing brought back was saved (seconds)
NIGHT_USED, LIST_USED = 'night', 'password_list'  # where the apps' settings and the logins come from
NOT_CHOSEN = 'not_chosen'  # the apps the backup holds that are not among the ones chosen now
DONE = 'done'  # the step of bring_back.py has nothing left to do
TAKEN = 'logins_taken'  # the apps that were given their old logins
SETTLED = 'settled'  # every login works, and the old backups may go
LOSSES = 'losses'  # the parts that are back without files nobody could read
VPN_NEEDED = 'vpn_needed'  # the old server downloaded through a VPN whose file is not here (download_vpn.held)
REPLACE_ASKED = 'replace_asked'  # the question of app_replace.py was answered, and is not asked again
# When the person's first answer came (seconds). A backup's list of files made later may be this
# server's own, of the files restored so far (files_restore.last_list).
BEGAN = 'began'
# The apps that are switched off now, which the backup jobs do not wait for (waiting_apps.rs).
# Switched on again, they come back from where they were.
SWITCHED_OFF = 'switched_off'

# What setup does about an older Immich or Nextcloud beside a new one (about_earlier).
ASKS_ABOUT_IT = (
    'Setup asks whether to put the earlier one in the place of the new one, once this server has made its first nightly '
    'backup. Run  sudo bash install.sh  in a terminal on the server then.'
)
ASKED_ALREADY = 'Setup asked about your old apps once, and does not ask again.'

# The records a part was brought back, or tried, in by this run: its last screen sums that up.
WORKED_ON = set()


class Journal:
    """The record. `answer`: the person's answer (True, False, or None when not asked yet)."""

    def __init__(self, config):
        self.path = safe_path(Path(config['data_mount']) / FILE)
        self.saved = read_journal(self.path, FORMAT) or {'format': FORMAT}

    @property
    def damaged(self):
        """It is there and can't be read: what is still to come back is not known. The backup jobs
        then wait (waiting_apps.rs) until the person deletes it."""
        return os.path.lexists(self.path) and read_journal(self.path, FORMAT) is None

    @property
    def answer(self):
        answer = self.saved.get('answer')
        return answer if isinstance(answer, bool) else None

    def begin(self, answer, parts=(), **facts):
        """The answer to setup's question, with the parts to bring back and what they come from."""
        self.saved = {
            'format': FORMAT,
            'answer': answer,
            'parts': {part: {'state': WAITING} for part in parts},
            BEGAN: time.time(),
            **facts,
        }
        self.worked_on()
        self.save()

    def extend(self, states, **facts):
        """More parts to bring back, with what they come from, in one line of the record."""
        self.saved.setdefault('parts', {}).update({part: {'state': state} for part, state in states.items()})
        self.saved.setdefault(BEGAN, time.time())
        self.worked_on()
        self.note(**facts)

    def worked_on(self):
        WORKED_ON.add(self.path)

    def fact(self, name):
        return self.saved.get(name)

    def note(self, **facts):
        self.saved.update(facts)
        self.save()

    def parts(self):
        """{part: its state}, in the order they are brought back."""
        saved = self.saved.get('parts')
        return {part: record.get('state') for part, record in saved.items()} if isinstance(saved, dict) else {}

    def state(self, part):
        return self.parts().get(part)

    def why(self, part):
        """Why a part was not brought back, in words ('' when nothing went wrong)."""
        return (self.saved.get('parts') or {}).get(part, {}).get('why', '')

    def set(self, part, state, why=''):
        self.saved.setdefault('parts', {})[part] = {'state': state, **({'why': why} if why else {})}
        self.worked_on()
        self.save()

    def unfinished(self):
        return [part for part, state in self.parts().items() if state in STILL_TO_COME]

    def save(self):
        atomic_json(self.path, self.saved)


def about_earlier(config, part):
    """What setup does about the earlier Immich or Nextcloud a backup holds, beside the one that
    runs here. None while setup is bringing it back: that is said then."""
    journal = Journal(config)
    if journal.state(part) in STILL_TO_COME:
        return None
    return ASKED_ALREADY if journal.fact(REPLACE_ASKED) else ASKS_ABOUT_IT
