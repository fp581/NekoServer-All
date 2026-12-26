"""Use the graphics chip for video in Jellyfin and Immich.

Finds the graphics chip, installs its video drivers on the server, asks the chip from
inside each app which formats it decodes and whether it can encode (with a short test
encode), then turns on hardware transcoding in Jellyfin and Immich with their saved
administrator logins, for what the chip can do. A setting you already chose
in either app is left alone. Without a usable chip both apps keep converting video in
software, which works, just more slowly.
"""

from dataclasses import dataclass
from enum import Enum
import json
import os
from pathlib import Path
import re
import subprocess

import gpu
import host
from translatable import counted, filled, listed, technical
from neko_common import atomic_json, atomic_write, compose_image_override, immich_wanted, json_object, media_services

DEPENDENCIES = ['media', 'photos', 'accounts']
DESCRIPTION = 'Use the graphics chip for video in Jellyfin and Immich'

# The decoding formats Jellyfin can hand to the chip, by the VA-API profile that offers it.
VA_CODECS = (
    ('VAProfileH264', 'h264'),
    ('VAProfileHEVC', 'hevc'),
    ('VAProfileMPEG2', 'mpeg2video'),
    ('VAProfileVC1', 'vc1'),
    ('VAProfileVP8', 'vp8'),
    ('VAProfileVP9', 'vp9'),
    ('VAProfileAV1', 'av1'),
)
HARDWARE = 'hardware.yaml'
# Where each app keeps its video settings (Jellyfin's encoding page, Immich's settings).
JELLYFIN_ENCODING = '/System/Configuration/encoding'
IMMICH_SETTINGS = '/api/system-config'


class Code(Enum):
    """What hardware video is in one app, saved in reports/hardware-video.json (`states`)
    beside its words. The values are a file format: never reworded."""

    ON = 'on'  # NekoServer switched it on, `method` names how
    DECODING_ONLY = 'decoding_only'  # the same, for a chip without a working encoder
    KEPT = 'kept'  # your own setting in the app, `method` names it
    SWITCHED_OFF = 'switched_off'  # you switched it off in the app
    CHIP_AWAY = 'chip_away'  # NekoServer switched its own setting off, the chip being gone
    SOFTWARE = 'software'  # the chip did not pass the app's check
    NO_ENCODER = 'no_encoder'
    LOW_POWER_ONLY = 'low_power_only'
    NEEDS_LOGIN = 'needs_login'
    NOT_CHANGED = 'not_changed'  # `detail` says why
    ASK_DEVICE = 'ask_device'  # `detail` names the device to choose
    UNKNOWN = 'unknown'  # an old report's words that are none of the above


@dataclass(frozen=True)
class State:
    """One app's hardware video: a code, the method or setting it is about, and a detail."""

    code: Code
    method: str = ''
    detail: str = ''


# Set by NekoServer, or yours: the app uses the graphics chip.
USING = (Code.ON, Code.DECODING_ONLY, Code.KEPT)
# What NekoServer last knew for sure (see decisive()).
DECISIVE = (*USING, Code.SWITCHED_OFF, Code.CHIP_AWAY)
# Results that are an answer (nothing left for you to do), not a step still to finish.
# A chip that decodes but cannot encode is one too: switching Immich over by hand would
# only make its video conversions fail.
ANSWERS = (Code.SOFTWARE, Code.SWITCHED_OFF, Code.LOW_POWER_ONLY, Code.NO_ENCODER, Code.CHIP_AWAY)


# The apps and the chip makers by their names as people write them.
APP_NAMES = {'jellyfin': 'Jellyfin', 'immich': 'Immich'}
VENDOR_NAMES = {'intel': 'Intel', 'amd': 'AMD', 'nvidia': 'NVIDIA'}
# What install_drivers says, by the number of drivers in each sentence.
DRIVERS_INSTALLED = {
    'one': 'The video driver for the {vendor} graphics chip is installed: {packages}.',
    'other': 'The video drivers for the {vendor} graphics chip are installed: {packages}.',
}
DRIVERS_NOT_OFFERED = {
    'one': "This system's package sources do not have {packages}, a video driver for the {vendor} graphics chip.",
    'other': (
        "This system's package sources do not have these video drivers for the {vendor} graphics chip: {packages}."
    ),
}
RPM_FUSION = (
    'intel-media-driver comes from RPM Fusion\'s "nonfree" repository: switch that on as '
    'https://rpmfusion.org/Configuration says, then run setup again.'
)
APPS_BRING_DRIVERS = 'Jellyfin and Immich bring video drivers of their own; they are tried next.'


def drivers_words(vendor, wanted, missing, family):
    """What install_drivers says: the drivers installed, those this system does not have
    (named, never "built into the system"), and what is tried next."""
    named = {'vendor': VENDOR_NAMES.get(vendor, vendor)}
    if not wanted and not missing:
        return filled('No video drivers for the {vendor} graphics chip were installed.', **named)
    sentences = [counted(len(wanted), DRIVERS_INSTALLED, packages=_packages(wanted), **named)] if wanted else []
    if missing:
        sentences.append(counted(len(missing), DRIVERS_NOT_OFFERED, packages=_packages(missing), **named))
        if 'intel-media-driver' in missing and family.name in ('fedora', 'rhel'):
            sentences.append(RPM_FUSION)
        sentences.append(APPS_BRING_DRIVERS)
    return ' '.join(sentences)


def _packages(names):
    return listed([technical(name) for name in names])


def install_drivers(vendor, log, run=subprocess.run):
    """The chip's video drivers and vainfo, where this system's repositories have them."""
    family = host.current(run)
    packages = gpu.VIDEO.get(vendor, [])
    wanted = [p for p in packages if family.available(p)]
    try:
        family.install(wanted)
    except RuntimeError as exc:
        if not os.environ.get('NEKOSERVER_KEEP_SYSTEM'):
            raise
        # An add or an upgrade from the dashboard can't install new packages on Arch. The
        # drivers are optional: the apps' own are tried, and setup in a terminal adds these.
        log(
            filled(
                'The video drivers for the {vendor} graphics chip were not installed now. {problem} Until then, '
                'Jellyfin and Immich use the video drivers they bring.',
                vendor=VENDOR_NAMES.get(vendor, vendor),
                problem=str(exc),
            )
        )
        return
    # What was not found is named, never "built into the system": a system's repositories
    # may simply not offer a driver (Fedora without RPM Fusion has no Intel driver).
    log(drivers_words(vendor, wanted, [p for p in packages if p not in wanted], family))


def container(project, service, run=subprocess.run):
    out = run(
        [
            'docker',
            'ps',
            '-q',
            '--filter',
            'label=com.docker.compose.project=' + project,
            '--filter',
            'label=com.docker.compose.service=' + service,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.split()
    return out[0] if len(out) == 1 else None


# Each app's container: (Compose project, service). Both images ship Jellyfin's ffmpeg build.
CONTAINERS = {'jellyfin': ('neko-jellyfin', 'jellyfin'), 'immich': ('neko-immich', 'immich-server')}
VAINFO = '/usr/lib/jellyfin-ffmpeg/vainfo'


def selected_apps(config):
    """The apps this server runs that can use the graphics chip, in a fixed order."""
    apps = []
    if 'jellyfin' in media_services(config):
        apps.append('jellyfin')
    if immich_wanted(config):
        apps.append('immich')
    return apps


FFMPEG = '/usr/lib/jellyfin-ffmpeg/ffmpeg'


def video_support(vainfo):
    """{'codecs': formats the chip decodes, 'encoder': whether it lists an encoder,
    'low_power_only': whether its only H.264 encoder is the low-power one} from vainfo's
    profile lines ("VAProfileH264Main : VAEntrypointVLD")."""
    codecs, entries, decodes = [], set(), set()
    for line in vainfo.splitlines():
        profile, _, entry = (part.strip() for part in line.partition(':'))
        if entry == 'VAEntrypointVLD':
            decodes.add(profile)
            codecs += [name for prefix, name in VA_CODECS if profile.startswith(prefix) and name not in codecs]
        elif entry.startswith('VAEntrypointEncSlice') and profile.startswith('VAProfileH264'):
            entries.add(entry)
    return {
        'codecs': [name for _, name in VA_CODECS if name in codecs],
        'encoder': bool(entries),
        'low_power_only': entries == {'VAEntrypointEncSliceLP'},
        # 10-bit video (much 4K and anime): only when the chip lists the 10-bit profile,
        # as many that decode HEVC or VP9 do not (Intel before Kaby Lake, for example).
        'hevc_10bit': 'VAProfileHEVCMain10' in decodes,
        'vp9_10bit': 'VAProfileVP9Profile2' in decodes,
    }


# Asks the encoder for its low-power mode (Intel's only H.264 encoder on some chips,
# Jasper Lake and Elkhart Lake for example): without it such a chip fails the test.
LOW_POWER = ['-low_power', '1']


def test_encode(cid, node, run, low_power=False):
    """One second of test video encoded on the chip (H.264), inside the app's container:
    a chip that lists an encoder but cannot use it does not pass."""
    result = run(
        [
            'docker',
            'exec',
            cid,
            FFMPEG,
            '-hide_banner',
            '-loglevel',
            'error',
            '-init_hw_device',
            'vaapi=va:' + node,
            '-filter_hw_device',
            'va',
            '-f',
            'lavfi',
            '-i',
            'testsrc=duration=1:size=320x240:rate=10',
            '-vf',
            'format=nv12,hwupload',
            '-c:v',
            'h264_vaapi',
            *(LOW_POWER if low_power else []),
            '-f',
            'null',
            '-',
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.returncode == 0


def test_qsv(cid, node, run, low_power=False):
    """The same test encode through Quick Sync. Intel chips before Broadwell (2014)
    pass the VA-API test but cannot do Quick Sync on Linux; those use VA-API."""
    result = run(
        [
            'docker',
            'exec',
            cid,
            FFMPEG,
            '-hide_banner',
            '-loglevel',
            'error',
            '-init_hw_device',
            'vaapi=va:' + node,
            '-init_hw_device',
            'qsv=qs@va',
            '-filter_hw_device',
            'qs',
            '-f',
            'lavfi',
            '-i',
            'testsrc=duration=1:size=320x240:rate=10',
            '-vf',
            'format=nv12,hwupload=extra_hw_frames=64',
            '-c:v',
            'h264_qsv',
            *(LOW_POWER if low_power else []),
            '-f',
            'null',
            '-',
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.returncode == 0


def encode_check(cid, node, run, support):
    """{'encode': bool} from the test encodes, with 'low_power': True when only the
    low-power encoder worked (tried only when it is the chip's only H.264 encoder) and
    'qsv' (the Quick Sync test) whenever an encode passed."""
    if not support['encoder']:
        return {'encode': False}
    found = {'encode': test_encode(cid, node, run)}
    if not found['encode'] and support.get('low_power_only') and test_encode(cid, node, run, low_power=True):
        found = {'encode': True, 'low_power': True}
    if found['encode']:
        found['qsv'] = test_qsv(cid, node, run, low_power=found.get('low_power', False))
    return found


def probe(app, node, run=subprocess.run):
    """What the chip does for video, asked from inside this app's container:
    {'codecs': [...], 'encode': bool}, or None when it decodes nothing there. Some chips
    decode without an encoder (AMD's RX 6400 and 6500): then only decoding is used."""
    cid = container(*CONTAINERS[app], run)
    if not cid:
        return None
    result = run(
        ['docker', 'exec', cid, VAINFO, '--display', 'drm', '--device', node],
        capture_output=True,
        text=True,
        timeout=60,
    )
    support = video_support(result.stdout) if result.returncode == 0 else {'codecs': []}
    if not support['codecs']:
        return None
    # The 10-bit profiles, named only when the chip lists them (configure_jellyfin).
    ten = {k: True for k in ('hevc_10bit', 'vp9_10bit') if support.get(k)}
    return {'codecs': support['codecs'], **ten, **encode_check(cid, node, run, support)}


def login_jellyfin(client, entry):
    result = client.call('/Users/AuthenticateByName', 'POST', {'Username': entry['username'], 'Pw': entry['password']})
    token = result.get('AccessToken')
    if not token or result.get('User', {}).get('Policy', {}).get('IsAdministrator') is not True:
        raise RuntimeError('The saved Jellyfin login is not an administrator, so it cannot change this setting.')
    client.headers['X-Emby-Token'] = token
    client.headers['Authorization'] = client.headers['Authorization'].split(', Token=')[0] + ', Token="' + token + '"'


def unset_device(current, method, device, ours, several):
    """An app already set to hardware video whose device is "choose by yourself": 'set'
    when NekoServer turned it on (an older release didn't pick the device) and it still
    uses that method; 'ask' when someone else set it and this server has several chips to
    choose from; otherwise 'keep' (your choice, and nothing to get wrong)."""
    if current != method or device not in ('', 'auto', None):
        return 'keep'
    if ours:
        return 'set'
    return 'ask' if several else 'keep'


# Jellyfin keeps the device for each method in its own setting.
JELLYFIN_DEVICE = {'qsv': 'QsvDevice', 'vaapi': 'VaapiDevice'}


def configure_jellyfin(entry, method, node, client, video, ours=False, several=False, was_on=False, replace=False):
    """Turn on hardware transcoding unless you already picked a setting yourself: decoding
    of the formats the chip decodes, and encoding only when the chip passed the test encode.
    `was_on`: it was on at the last run, so "off" now is your choice and stays."""
    login_jellyfin(client, entry)
    device = JELLYFIN_DEVICE[method]
    try:
        encoding = client.call(JELLYFIN_ENCODING)
        current = encoding.get('HardwareAccelerationType') or 'none'
        if current == 'none' and was_on:
            return State(Code.SWITCHED_OFF)
        if current != 'none' and not (replace and current == 'qsv'):
            action = unset_device(current, method, encoding.get(device), ours, several)
            if action == 'ask':
                return State(Code.ASK_DEVICE, method, node)
            if action == 'keep':
                return State(Code.KEPT, current)
        encoding.update(
            {
                'HardwareAccelerationType': method,
                device: node,
                'EnableHardwareEncoding': video['encode'],
                'HardwareDecodingCodecs': video['codecs'],
                # Jellyfin has both on by default; a chip without them fails to play
                # 10-bit files instead of letting the processor decode them.
                'EnableDecodingColorDepth10Hevc': video.get('hevc_10bit', False),
                'EnableDecodingColorDepth10Vp9': video.get('vp9_10bit', False),
            }
        )
        if video.get('low_power'):
            # The chip encodes H.264 only in its low-power mode, which Jellyfin uses only when told.
            encoding['EnableIntelLowPowerH264HwEncoder'] = True
        client.call(JELLYFIN_ENCODING, 'POST', encoding)
        return State(Code.ON if video['encode'] else Code.DECODING_ONLY, method)
    finally:
        client.call('/Sessions/Logout', 'POST')


def login_immich(client, entry):
    session = client.call('/api/auth/login', 'POST', {'email': entry['username'], 'password': entry['password']})
    if session.get('isAdmin') is not True or not session.get('accessToken'):
        raise RuntimeError('The saved Immich login is not an administrator, so it cannot change this setting.')
    client.headers['Authorization'] = 'Bearer ' + session['accessToken']


def immich_cannot(video, method):
    """Why Immich stays in software with this chip, or None: its hardware setting
    encodes too, so it needs a working encoder, and it has no low-power setting for
    VA-API (its Quick Sync picks that mode by itself)."""
    if not video['encode']:
        return State(Code.NO_ENCODER)
    if video.get('low_power') and method == 'vaapi':
        return State(Code.LOW_POWER_ONLY)
    return None


def configure_immich(entry, method, node, client, video, ours=False, several=False, was_on=False, replace=False):
    """Turn on hardware transcoding unless you already picked a setting yourself, on the
    chip that passed the check. Immich otherwise picks a device by itself, and on a
    computer with two chips that can be the other one (an AMD chip with Intel's qsv).
    Immich's hardware setting encodes too, so a chip without a working encoder stays off."""
    unusable = immich_cannot(video, method)
    if unusable:
        return unusable
    login_immich(client, entry)
    try:
        settings = client.call(IMMICH_SETTINGS)
        current = settings.get('ffmpeg', {}).get('accel') or 'disabled'
        if current == 'disabled' and was_on:
            return State(Code.SWITCHED_OFF)
        if current != 'disabled' and not (replace and current == 'qsv'):
            action = unset_device(current, method, settings['ffmpeg'].get('preferredHwDevice'), ours, several)
            if action == 'ask':
                return State(Code.ASK_DEVICE, method, node)
            if action == 'keep':
                return State(Code.KEPT, current)
        settings['ffmpeg'].update(accel=method, accelDecode=True)
        if node.startswith('/dev/dri/'):
            settings['ffmpeg']['preferredHwDevice'] = node
        client.call(IMMICH_SETTINGS, 'PUT', settings)
        return State(Code.ON, method)
    finally:
        client.call('/api/auth/logout', 'POST')


def give_immich_the_chip(config, log, run=subprocess.run):
    """Add the graphics device to Immich's server (kept across monthly updates)."""
    folder = Path(config['data_mount']) / 'compose/immich'
    compose, env = folder / 'compose.yaml', folder / '.env'
    if not compose.is_file():
        return False
    addition = json.dumps({'services': {'immich-server': {'devices': ['/dev/dri:/dev/dri']}}}, indent=2) + '\n'
    target = folder / HARDWARE
    if not target.exists() or target.read_text() != addition:
        atomic_write(target, addition, 0o600)
    base = [
        'docker',
        'compose',
        '-p',
        'neko-immich',
        '-f',
        str(compose),
        '--env-file',
        str(env),
        *compose_image_override(compose),
    ]
    run([*base, 'config', '-q'], check=True, capture_output=True, timeout=60)
    run([*base, 'up', '-d'], check=True, capture_output=True, timeout=1200)
    log('Immich: the graphics device was added, so Immich can use the graphics chip.')
    return True


GPU_DEVICE = Path('/dev/dri')


def drop_immich_chip(config, log):
    """The graphics device is gone from this PC (the chip removed or switched off, its
    driver not loading, the drives moved to another PC): Docker refuses to start a
    container whose device is missing, so Immich's addition is taken out, also for the
    monthly update. Immich itself was already started without it by the photos step;
    the next run with the chip back adds it again."""
    target = Path(config['data_mount']) / 'compose/immich' / HARDWARE
    if target.is_file() and not target.is_symlink():
        target.unlink()
        log(
            'Immich: the graphics device is no longer on this server, so setup took it out of Immich. Immich '
            'converts video in software until the chip is back.'
        )
        return True
    return False


def configure_app(app, chip, entry, client, video, before=None, several=False):
    """Turn hardware transcoding on in one app, with this chip's method, for what the
    chip does (`video`, from probe). `before`: the State the last run recorded for this
    app (Code.ON with 'qsv' when NekoServer turned it on with Quick Sync)."""
    _, node, jellyfin_method, immich_method = chip
    method = jellyfin_method if app == 'jellyfin' else immich_method
    # Quick Sync that NekoServer set on a chip that can't do it (older releases set it
    # without a test): replaced by VA-API. Quick Sync someone else set stays theirs.
    replace = method == 'qsv' and video.get('qsv') is False and set_by_setup(before) == 'qsv'
    if method == 'qsv' and video.get('qsv') is False:
        method = 'vaapi'
    ours = set_by_setup(before) == method
    # On at the last run (NekoServer's setting or yours), or already left off by you.
    was_on = before is not None and before.code in (*USING, Code.SWITCHED_OFF)
    configure = configure_jellyfin if app == 'jellyfin' else configure_immich
    return configure(entry, method, node, client, video, ours, several, was_on, replace)


# What older releases read back from the report (reports/hardware-video.json, `apps` and
# `memory`) on an upgrade's way back: they know a state only by these words (their
# state_from_old_words, OLD_FIXED below). A file format: never reworded or translated.
REPORT_ON = 'on ({method})'
REPORT_DECODING_ONLY = 'on ({method}), decoding only: the chip has no working video encoder'
REPORT_KEPT = 'kept your setting ({method})'
REPORT_FIXED = {}  # {code: its frozen words}, from OLD_FIXED below


def report_words(app, state):
    """The words the report keeps beside the codes, for older releases: the frozen ones for
    a state they know (see REPORT_*), and the words people read for any other."""
    if state.code in REPORT_FIXED:
        return REPORT_FIXED[state.code]
    if state.code == Code.ON:
        return filled(REPORT_ON, method=state.method)
    if state.code == Code.DECODING_ONLY:
        return filled(REPORT_DECODING_ONLY, method=state.method)
    if state.code == Code.KEPT:
        return filled(REPORT_KEPT, method=state.method)
    return words(app, state)


# What people read of each state, in the log and the setup window (words()): {app} the
# app's name, {method} the hardware video method or setting, {detail} the reason or device.
STATE_WORDS = {
    Code.ON: '{app} uses the graphics chip for video ({method}).',
    Code.DECODING_ONLY: (
        '{app} uses the graphics chip for video ({method}), for decoding only: the chip has no working video encoder.'
    ),
    Code.KEPT: '{app} keeps your own hardware video setting ({method}).',
    Code.SWITCHED_OFF: 'Hardware video is off in {app}: you switched it off in the app, so it stays off.',
    # The chip NekoServer set the app to is gone (or no longer passes the app's check), so
    # NekoServer took its own setting back. Not "switched off by you": the next run with a
    # working chip switches it on again.
    Code.CHIP_AWAY: (
        'Hardware video is off in {app} for now: the graphics chip it was set to cannot be used here any more, so '
        '{app} converts video in software. Setup switches it on again once the chip works.'
    ),
    Code.SOFTWARE: '{app} converts video in software: the graphics chip did not pass the video check inside {app}.',
    Code.NO_ENCODER: (
        '{app} converts video in software: the graphics chip decodes video but has no working encoder, which '
        'Immich needs.'
    ),
    Code.LOW_POWER_ONLY: (
        '{app} converts video in software: the graphics chip encodes only in its low-power mode, which Immich does '
        'not use with VA-API.'
    ),
    Code.NEEDS_LOGIN: (
        'Hardware video is not switched on in {app}: NekoServer has no saved login for {app} to do it with. Switch '
        'it on in {app} yourself (HARDWARE-VIDEO.md says how).'
    ),
    Code.NOT_CHANGED: 'Hardware video in {app} was not changed. Why: {detail}',
    Code.ASK_DEVICE: (
        "{app} is set to {method} outside NekoServer and picks its graphics device by itself, on a server with more "
        "than one. Choose {detail} in {app}'s settings (HARDWARE-VIDEO.md says how)."
    ),
}


def words(app, state):
    """What is said of one app's hardware video, made from its State."""
    if state.code not in STATE_WORDS:
        return state.detail
    return filled(
        STATE_WORDS[state.code],
        app=APP_NAMES.get(app, app),
        method=technical(state.method),
        detail=technical(state.detail) if state.code == Code.ASK_DEVICE else state.detail,
    )


# The words 2.0.0-rc.14 and earlier saved in reports/hardware-video.json for each state,
# with no code beside them. A file format now: never reworded, only read back.
OLD_ON = re.compile(r'on \((\w+)\)(, decoding only)?')
OLD_KEPT = re.compile(r'kept your setting \((.*)\)')
OLD_FIXED = {
    'off: you switched hardware video off in the app, so it is left off': Code.SWITCHED_OFF,
    (
        'off for now: the graphics chip it was set to is not usable here any more, so hardware video was switched '
        'off in the app (it converts video in software); setup switches it on again once the chip works'
    ): Code.CHIP_AWAY,
    'converts video in software: the chip did not pass the video check inside it': Code.SOFTWARE,
    (
        'converts video in software: the chip decodes video but has no working encoder, which Immich needs'
    ): Code.NO_ENCODER,
    (
        'converts video in software: the chip encodes only in its low-power mode, which Immich does not use with VA-API'
    ): Code.LOW_POWER_ONLY,
}


REPORT_FIXED.update({code: said for said, code in OLD_FIXED.items()})


def state_from_old_words(said):
    """The State an old report's words stand for (see OLD_FIXED). Words that are none of
    them (a login missing, an app not reached) are Code.UNKNOWN: never decisive."""
    if said in OLD_FIXED:
        return State(OLD_FIXED[said])
    found = OLD_ON.match(said)
    if found:
        return State(Code.DECODING_ONLY if found[2] else Code.ON, found[1])
    found = OLD_KEPT.match(said)
    if found:
        return State(Code.KEPT, found[1])
    return State(Code.UNKNOWN, detail=said)


def decisive(state):
    """What NekoServer last knew for sure about an app's hardware video: turned on (by it
    or by you), switched off by you, or switched off by NekoServer while the chip is away.
    A run that couldn't tell (the app wasn't running, didn't answer, or the chip check
    failed this time) is not."""
    return isinstance(state, State) and state.code in DECISIVE


def set_by_setup(before):
    """The method NekoServer itself switched an app to at the last run ('qsv'), or None:
    a setting you chose (Code.KEPT) is never taken back."""
    if before is not None and before.code in (Code.ON, Code.DECODING_ONLY):
        return before.method
    return None


def jellyfin_back_to_software(entry, client, method):
    """Jellyfin's hardware acceleration switched off, when it is still what NekoServer set."""
    login_jellyfin(client, entry)
    try:
        encoding = client.call(JELLYFIN_ENCODING)
        current = encoding.get('HardwareAccelerationType') or 'none'
        if current == 'none':
            return State(Code.SWITCHED_OFF)
        if current != method:
            return State(Code.KEPT, current)
        encoding['HardwareAccelerationType'] = 'none'
        client.call(JELLYFIN_ENCODING, 'POST', encoding)
        return State(Code.CHIP_AWAY)
    finally:
        client.call('/Sessions/Logout', 'POST')


def immich_back_to_software(entry, client, method):
    """Immich's hardware acceleration switched off, when it is still what NekoServer set."""
    login_immich(client, entry)
    try:
        settings = client.call(IMMICH_SETTINGS)
        current = settings.get('ffmpeg', {}).get('accel') or 'disabled'
        if current == 'disabled':
            return State(Code.SWITCHED_OFF)
        if current != method:
            return State(Code.KEPT, current)
        settings['ffmpeg']['accel'] = 'disabled'
        client.call(IMMICH_SETTINGS, 'PUT', settings)
        return State(Code.CHIP_AWAY)
    finally:
        client.call('/api/auth/logout', 'POST')


# Said when the app could not be reached to take the setting back.
STILL_SET = (
    '{app} is still set to convert video on the graphics chip ({method}), which cannot be used here now, and setup '
    'could not reach {app} to switch that off. Until then, a video that has to be converted may not play. Run  sudo '
    'bash install.sh  again once {app} runs, or switch hardware acceleration off in {app} yourself '
    '(HARDWARE-VIDEO.md says how). Why: {why}'
)


def back_to_software(app, config, before, log, client_factory=None, running=None):
    """No chip passed this app's check, and the app is still set to the one NekoServer
    switched it to at an earlier run: Jellyfin does not fall back by itself, it fails to
    play whatever has to be converted. The setting NekoServer made is taken back (yours
    never is), and remembered so that a working chip gets it again. Returns the app's
    state, or None when there is nothing of NekoServer's to take back or the app cannot
    be asked now (the last known state then stays, and the next run tries again)."""
    import account_setup
    import account_store

    method = set_by_setup(before)
    if not method:
        return None
    try:
        if not (running or container)(*CONTAINERS[app]):
            return None  # not running: nothing converts video, and nothing can be asked
    except (OSError, subprocess.SubprocessError):
        return None
    entry = account_store.get(config, app) if account_store.enabled(config) else None
    client = (client_factory or account_setup.Client)(app)
    try:
        if not entry:
            raise RuntimeError('NekoServer has no saved login for it')
        account_setup.wait(app, client, 60)
        state = (jellyfin_back_to_software if app == 'jellyfin' else immich_back_to_software)(entry, client, method)
    except (RuntimeError, OSError, KeyError, ValueError) as exc:
        log(filled(STILL_SET, app=APP_NAMES.get(app, app), method=technical(method), why=str(exc)))
        return None
    finally:
        client.close()
    log(words(app, state))
    return state


def apps_on(config, choices, log, client_factory=None, apps=None, check=probe, before=None, running=None):
    """Switch the selected apps over, each to the first chip (preferred first) that passes
    the video check inside that app's own container; returns {app: its State}."""
    import account_setup

    client_factory = client_factory or account_setup.Client
    done = {}
    for app in selected_apps(config) if apps is None else apps:
        found = next(((choice, video) for choice in choices if (video := check(app, choice[1]))), None)
        earlier = (before or {}).get(app)
        if found is None:
            # A setting NekoServer made for a chip that passed before is taken back.
            taken_back = back_to_software(app, config, earlier, log, client_factory, running)
            done[app] = taken_back or State(Code.SOFTWARE)
            if not taken_back:
                log(words(app, done[app]))
            continue
        done[app] = switched_over(app, config, found, (earlier, len(choices) > 1), client_factory, log)
    return done


def switched_over(app, config, found, how, client_factory, log):
    """One app switched to the chip that passed its check (`found`: (choice, video)),
    signed in with its saved login; its State. `how`: (the app's State
    before, whether there was more than one chip to choose from)."""
    import account_setup
    import account_store

    entry = account_store.get(config, app) if account_store.enabled(config) else None
    if not entry:
        return State(Code.NEEDS_LOGIN)
    earlier, several = how
    client = client_factory(app)
    try:
        account_setup.wait(app, client, 180)
        done = configure_app(app, found[0], entry, client, found[1], earlier, several)
    except (RuntimeError, OSError, KeyError, ValueError) as exc:
        done = State(Code.NOT_CHANGED, detail=str(exc))
    finally:
        client.close()
    log(words(app, done))
    return done


def switch_apps(ctx, choices, hold=None, check_storage=None, apps=None, before=None):
    """Recreate Immich with the chip (when it runs here) and switch the selected apps
    over while holding the lock that backups and monthly maintenance hold, so Immich is
    never restarted in the middle of their consistent snapshot or a rollback."""
    from recovery_tools import lock, mounts
    from neko_common import verify_storage

    apps = selected_apps(ctx.config) if apps is None else apps
    if hold is None:
        mounts(ctx.config)
    with (hold or lock)(ctx.config):
        (check_storage or verify_storage)(ctx.config)
        if 'immich' in apps:
            give_immich_the_chip(ctx.config, ctx.log)
        return apps_on(ctx.config, choices, ctx.log, apps=apps, before=before)


# No chip to use: the report's reason (as older releases wrote it) and the log's sentence.
NO_CHIP_WHY = {
    'nvidia': 'NVIDIA graphics need their own driver and container toolkit, which NekoServer does not install',
    'none': 'no Intel or AMD graphics chip with a video device was found',
}
NO_CHIP_SAID = {
    'nvidia': (
        'Hardware video: NVIDIA graphics need their own driver and container toolkit, which NekoServer does not '
        'install, so Jellyfin and Immich convert video in software (it works, just more slowly).'
    ),
    'none': (
        'Hardware video: no Intel or AMD graphics chip with a video device was found, so Jellyfin and Immich '
        'convert video in software (it works, just more slowly).'
    ),
}


def run(ctx):
    if not ctx.apply:
        ctx.log('Hardware video: finds the graphics chip and switches on hardware video in Jellyfin and Immich')
        return
    apps = selected_apps(ctx.config)
    if not apps:
        ctx.log('Hardware video: neither Jellyfin nor Immich runs on this server, so there is nothing to switch on.')
        return
    vendors = gpu.graphics()
    choices = gpu.video_choices(gpu.render_nodes())
    report = Path(ctx.config['data_mount']) / 'reports/hardware-video.json'
    report.parent.mkdir(parents=True, exist_ok=True)
    if not GPU_DEVICE.is_dir():
        drop_immich_chip(ctx.config, ctx.log)
    if not choices:
        nvidia = 'nvidia' in vendors
        # The report's reason (kept as it was), and the log's whole sentence.
        why = NO_CHIP_WHY['nvidia' if nvidia else 'none']
        ctx.log(NO_CHIP_SAID['nvidia' if nvidia else 'none'])
        # What you chose in the apps is remembered for when the chip is back.
        memory = {k: v for k, v in previous(report).items() if decisive(v)}
        # An app NekoServer had switched to a chip that is gone now is switched back, or
        # it would go on asking that chip to convert its video.
        for app in apps:
            taken_back = back_to_software(app, ctx.config, memory.get(app), ctx.log)
            if taken_back:
                memory[app] = taken_back
        atomic_json(report, {'status': 'software', 'reason': why, 'vendors': vendors, **saved('memory', memory)})
        return
    for vendor in dict.fromkeys(c[0] for c in choices):
        install_drivers(vendor, ctx.log)
    before = previous(report)
    return outcome(ctx, report, choices, switch_apps(ctx, choices, apps=apps, before=before), before)


# Where the report keeps each part's states as codes, beside the words under the part's
# own key ('apps', 'memory'), which older releases read on the way back.
CODES_KEY = {'apps': 'states', 'memory': 'memory_states'}


def saved(key, states):
    """One part of the report: {app: words} under `key` and {app: code} beside it."""
    return {
        key: {app: report_words(app, state) for app, state in states.items()},
        CODES_KEY[key]: {
            app: {'state': state.code.value, 'method': state.method, 'detail': state.detail}
            for app, state in states.items()
        },
    }


def state_from_record(record):
    """The State saved as {'state': code, 'method': …, 'detail': …}, or None when the
    record is missing or not one."""
    if not isinstance(record, dict) or record.get('state') not in {c.value for c in Code}:
        return None
    method, detail = record.get('method', ''), record.get('detail', '')
    if not isinstance(method, str) or not isinstance(detail, str):
        return None
    return State(Code(record['state']), method, detail)


def saved_states(value, key):
    """{app: State} of one part of the report: by its codes, or by the words of a report an
    older release wrote (state_from_old_words)."""
    said, codes = value.get(key), value.get(CODES_KEY[key])
    said = said if isinstance(said, dict) else {}
    codes = codes if isinstance(codes, dict) else {}
    found = {}
    for app in {**said, **codes}:
        state = state_from_record(codes.get(app))
        if state is None and isinstance(said.get(app), str):
            state = state_from_old_words(said[app])
        if state is not None:
            found[app] = state
    return found


def previous(report):
    """What the last run did in each app ({app: State}), or {}. Where that run couldn't
    tell (the app wasn't running, say), the last state it knew for sure is used
    (`memory`): one such run must not forget that you switched hardware video off."""
    value = json_object(report)
    found = saved_states(value, 'apps')
    found.update({app: state for app, state in saved_states(value, 'memory').items() if decisive(state)})
    return found


def remembered(done, before):
    """{app: the last decisive state}: this run's where it is one, else the earlier one."""
    memory = {}
    for app, state in done.items():
        known = state if decisive(state) else (before or {}).get(app)
        if decisive(known):
            memory[app] = known
    return memory


# The step's last line, by the number of apps that now use the chip.
NOW_USING = {
    'one': 'Hardware video: {apps} now uses the graphics chip.',
    'other': 'Hardware video: {apps} now use the graphics chip.',
}


def outcome(ctx, report, choices, done, before=None):
    """Record what each app now uses (and the last state known for sure, see previous());
    the step waits only for an app the chip works with but that couldn't be switched over."""
    using = [a for a, s in done.items() if s.code in USING]
    atomic_json(
        report,
        {
            'status': 'hardware' if using else 'software',
            'chips': [c[0] for c in choices],
            'devices': [c[1] for c in choices],
            **saved('apps', done),
            **saved('memory', remembered(done, before)),
        },
    )
    # Waiting for you: an app the chip works with but that couldn't be switched over.
    # A chip that fails an app's own check is an answer, not a step left to do.
    waiting = [a for a, s in done.items() if s.code not in USING and s.code not in ANSWERS]
    if waiting:
        return {
            'status': 'needs_setup',
            'reason': filled(
                'The graphics chip works, but setup could not switch hardware video on in {apps}. Switch it on in '
                'the app yourself (HARDWARE-VIDEO.md says how).',
                apps=listed([APP_NAMES.get(app, app) for app in waiting]),
            ),
        }
    if using:
        ctx.log(counted(len(using), NOW_USING, apps=listed([APP_NAMES.get(app, app) for app in using])))
