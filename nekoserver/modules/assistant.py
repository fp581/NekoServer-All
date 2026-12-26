"""The optional AI assistant (ASSISTANT.md): Ollama runs a language model on this PC, and the
dashboard's "Ask Neko" page asks it to explain what the dashboard shows.

Setup asks once, with a choice of the models that fit this PC and what each one costs it;
the answer is "no assistant" unless the person picks one, and a run with nobody at the
terminal never installs it. Before anything is downloaded it checks the processor, the free
memory, the SSD space and the port. No other step needs it, and nothing that goes wrong here
fails setup: a problem is said ("the AI assistant needs a look", with the reason) or the PC
is "not available" for it, and every other step runs as usual. It runs as a Compose project
of its own with a hard memory limit, half the processor cores at most, the lowest priority,
and Linux stops it first when memory runs out: the other apps come before it.

Every check reads kernel files and Python's own library only (/proc/meminfo, /proc/cpuinfo,
platform.machine, a socket, the SSD's free space): no program of a package is run, so no
checking tool can be missing. Docker comes from the docker step, which this one needs.
"""

from translatable import filled
from translatable import listed as listing  # "listed" is a local name in this file
import questions
import json
import math
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import guided_setup
import setup_progress
import importlib.util
from finish_states import BROKEN_STEP
from neko_common import (
    NEEDS_ROOT,
    ASSISTANT,
    OLLAMA_PORT,
    atomic_json,
    atomic_write,
    checked_run,
    compose_up,
    ensure_directory,
    mount_path,
    safe_path,
    verify_storage,
)

DEPENDENCIES = ['docker']
DESCRIPTION = 'Install the optional AI assistant for the dashboard (Ask Neko)'

TITLE = 'AI assistant'
# The dashboard PIN (wizard.PIN_FILE): asking Neko is an app action, so it needs one.
PIN_FILE = Path('/etc/nekoserver-control/pin.json')
NO_PIN = (
    'Ask Neko needs a PIN, and this server has none yet. To choose one, run setup again in a '
    'terminal on the server: sudo bash install.sh'
)
# The dashboard collector's settings (dashboard.COLLECTOR_SETTINGS): the dashboard step
# runs first, so the assistant tells it itself that Ask Neko is there.
COLLECTOR_SETTINGS = Path('/etc/nekoserver-dashboard/config.json')
PROJECT = 'neko-' + ASSISTANT
# Its Compose file in its project folder on the SSD.
MANIFEST = 'compose.yaml'
# The models setup offers, smallest first: (model, its download in GB, the memory it needs
# while it answers in GiB, what its answers are like). The memory is the model's own
# memory (the container's anon memory, the weights and the 8192-token context, with the
# model loaded) measured at 2.2, 3.7 and 6.7 GiB, with 20 % to spare and rounded
# up; it is also the model's hard memory limit, so a model that needs more than that is
# stopped instead of the server running out. The small one is the 4-bit build of the 2b
# (the plain 2b tag is an 8-bit build that needs 2.9 GiB).
MODELS = (
    ('qwen3.5:2b-q4_K_M', 1.9, 3, 'short, simple answers, the quickest, but the weakest'),
    ('qwen3.5:4b', 3.3, 5, 'good everyday answers'),
    ('qwen3.5:9b', 6.6, 9, 'the best answers it can give here, the slowest'),
)
# A model named by hand under "model" (as Ollama names it: "qwen3.5:4b", "gemma4:12b",
# "qwen3.5:2b-q4_K_M": a tag may have capitals, the name has none).
MODEL_NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}(?::[A-Za-z0-9][A-Za-z0-9._-]{0,63})?', re.ASCII)
# A model named by hand has no known size: its download is taken as this for the SSD
# check, and it gets all the memory left for a model, which must be NAMED_MODEL_GIB at least.
UNKNOWN_MODEL_GB = 7
NAMED_MODEL_GIB = 1
# Memory: the assistant gets only what is free with every other app running, less a
# reserve for them to grow into (Immich's face recognition, a video being converted, a
# backup): at least RESERVE_GIB, or RESERVE_SHARE of the memory when that is more. Limits
# worked out from the total memory alone can add up to more than is free, and a 6 GB
# server then stalls under memory pressure while the model loads.
RESERVE_GIB = 2
RESERVE_SHARE = 0.2
# An app set up for the first time in this run has just started, at its peak (Immich most
# of all): an 8 GB PC can have 4.6 GB free then, and 5.4 GB a minute later. Then, when
# the model does not fit at first, the free memory is measured again every SETTLE_EVERY
# seconds, for up to SETTLE_SECONDS, and the most seen counts. A later
# run, with the apps running for days, measures once and waits for nothing.
SETTLE_SECONDS = 180
SETTLE_EVERY = 15
# The steps whose apps use the most memory while they start.
APP_STEPS = ('photos', 'nextcloud', 'media', 'music')
# How long after the last question the model leaves memory (OLLAMA_KEEP_ALIVE in the template).
IDLE_MINUTES = 5
# Room the SSD must keep: Ollama's image (about 3.4 GB to download, more unpacked), plus
# 10 GB for everything else.
IMAGES_GB = 5
SPARE_GB = 10
# The processors Ollama's image is built for.
MACHINES = {'x86_64': 'x86_64', 'amd64': 'x86_64', 'aarch64': 'aarch64', 'arm64': 'aarch64'}
# How long Ollama may take to answer after a start.
START_WAIT = 120
EXPLAIN = (
    'Ask Neko is an assistant on the dashboard. It explains what the dashboard shows, reads the logs of a problem (with',
    'known passwords and keys taken out), and can suggest a fix from a short list. A fix runs only when you press Run',
    'this fix. The assistant runs on this server, not at an outside service.',
    'Your other apps come first: it has a memory limit and the lowest priority, and everything works without it.',
    'Setup downloads its model from the Ollama library on the internet and stores it on the apps drive. The backups do',
    'not include the model.',
)


class NotHere(Exception):
    """This PC cannot have the assistant (its processor, too little memory or space, the
    port taken): not a problem to fix, and setup goes on."""


def run(ctx):
    """The setup step. It never raises: whatever stops the assistant is said and left for
    later, so the rest of setup is never held up by it (Ctrl+C still stops setup)."""
    try:
        return _run(ctx)
    except NotHere as exc:
        ctx.log(filled('{title}: not set up. {why}', title=TITLE, why=str(exc)))
        return {'status': 'unavailable', 'reason': str(exc)}
    except Exception as exc:  # noqa: BLE001 - nothing here may fail setup
        reason = filled(
            '{title}: not set up, because of a problem. Everything else works without it. Run setup again to try once more. '
            '{why}',
            title=TITLE,
            why=str(exc),
        )
        ctx.log(reason)
        return {'status': 'needs_setup', 'reason': reason}


def _run(ctx):
    opts = options(ctx.config)
    if not ctx.apply:
        ctx.log(f'{TITLE}: optional. This run only looked, so nothing was asked.')
        return None
    if opts.get('wanted') is False:
        stop(ctx.config, ctx.log)
        return None
    chosen = opts.get('wanted') is True and opts.get('model', 'auto') != 'auto'
    if not chosen and not guided_setup.interactive(ctx):
        ctx.log(f'{TITLE}: not chosen yet. Run  sudo bash install.sh  in a terminal on the server to choose.')
        return None
    if os.geteuid() != 0:
        raise RuntimeError(NEEDS_ROOT)
    verify_storage(ctx.config)
    try:
        processor_ok()
        port_free_for_us(ctx.config)
        own = own_use_gib(ctx.config)
        if apps_just_started(ctx):
            total, available = settled_memory(least_need(ctx.config, chosen), own, ctx.log)
        else:
            total, available = memory_now()
        room = memory_for_model(total, available, own)
        if not chosen:
            model = ask_model(ctx, total, room, os.cpu_count())
            if model is None:
                return None
            if model == 'none':
                save_choice(ctx, False, 'auto')
                return None
            save_choice(ctx, True, model)
        model, size, memory = fitting(ctx.config, total, room)
        check_space(ctx.config, model, size)
        need_pin(ctx)
    except NotHere:
        # Not here (any more): one that runs is stopped, so it can never squeeze the
        # other apps out of memory or keep a port the person's own program needs.
        stop(ctx.config, ctx.log)
        raise
    install(ctx, model, memory)
    return None


def need_pin(ctx, ask=None):
    """Asking Neko is an app action, like restarting an app, so it needs the dashboard
    PIN on every device, the server too. Without one the page could never answer, so no
    model of several GB is downloaded for it: the PIN is asked here (the dashboard step
    just before lets one skip it), or the assistant is left for later. NotHere while
    there is still none."""
    if PIN_FILE.exists():
        return
    dashboard = dashboard_step()
    binary = dashboard.runtime_binary()
    if not binary.exists():
        raise NotHere(
            'Ask Neko is part of the dashboard, and the dashboard is not set up yet. Finish the dashboard step first, then run setup again.'
        )
    if not guided_setup.interactive(ctx):
        raise NotHere(NO_PIN)
    print('\nAsk Neko needs a dashboard PIN. Choose one now. The same PIN is used to change apps on the dashboard.')
    chosen = dashboard.choose_pin(binary, ctx.log, ask) if ask else dashboard.choose_pin(binary, ctx.log)
    if not chosen:
        raise NotHere(NO_PIN)
    # The control service reads the PIN when it starts, and the dashboard step started it.
    dashboard.restart_control(ctx.log)


def dashboard_step():
    """modules/dashboard.py, which asks the PIN and knows where the control program is."""
    spec = importlib.util.spec_from_file_location('nekoserver_dashboard_step', Path(__file__).with_name('dashboard.py'))
    step = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(step)
    return step


def tell_dashboard(settings=COLLECTOR_SETTINGS):
    """The dashboard shows Ask Neko once its collector knows the assistant is wanted (its
    "assistant" setting, which the dashboard step writes from the choice). This step runs
    after the dashboard's, so the choice is passed on here. Without a dashboard, nothing."""
    if not settings.is_file() or settings.is_symlink():
        return
    cfg = json.loads(settings.read_text(encoding='utf-8'))
    if cfg.get(ASSISTANT) != {'wanted': True}:
        cfg[ASSISTANT] = {'wanted': True}
        atomic_json(settings, cfg)


def options(config):
    """The assistant's settings ("assistant" in my-config.json), checked."""
    opts = config.get(ASSISTANT, {})
    if not isinstance(opts, dict):
        raise RuntimeError(
            '"assistant" in my-config.json must be a group of settings, {...}. Correct it, then run setup again.'
        )
    if 'wanted' in opts and type(opts['wanted']) is not bool:
        raise RuntimeError(
            '"wanted" under "assistant" in my-config.json must be true or false. Correct it, then run setup again.'
        )
    model = opts.get('model', 'auto')
    if not isinstance(model, str) or (model != 'auto' and not MODEL_NAME.fullmatch(model)):
        raise RuntimeError(
            '"model" under "assistant" in my-config.json must be "auto" or a model name such as qwen3.5:4b. Correct it, then '
            'run setup again.'
        )
    return opts


# ---- the checks before anything is downloaded ------------------------------------------


def processor_ok(machine=platform.machine, cpuinfo='/proc/cpuinfo'):
    """The processor is one Ollama's image is built for: 64-bit Intel or AMD with SSE4.2
    (every one made since about 2010), or 64-bit ARM."""
    kind = MACHINES.get(machine().lower())
    if kind is None:
        raise NotHere(
            f'The assistant needs a 64-bit Intel, AMD or ARM processor, and this server has another kind ({machine()}).'
        )
    if kind == 'x86_64' and 'sse4_2' not in cpu_flags(cpuinfo):
        raise NotHere("This server's processor is too old for the assistant: it lacks SSE4.2, which Ollama needs.")
    return kind


def cpu_flags(cpuinfo='/proc/cpuinfo'):
    try:
        for line in Path(cpuinfo).read_text().splitlines():
            if line.startswith('flags'):
                return set(line.partition(':')[2].split())
    except OSError:
        pass
    return set()


def port_free_for_us(config, connect=socket.create_connection):
    """Port 11434 is free, or ours already (setup run again). A program of the person's own
    there (an Ollama they installed themselves) keeps it: nothing is installed beside it."""
    if (folders(config)[0] / MANIFEST).is_file():
        return
    try:
        connect(('127.0.0.1', OLLAMA_PORT), timeout=2).close()
    except OSError:
        return
    raise NotHere(
        f'Another program on this server uses port {OLLAMA_PORT}, which the assistant needs (perhaps an Ollama of your own). '
        'NekoServer leaves that program alone. To use Ask Neko, stop it, then run setup again.'
    )


def memory_now(meminfo='/proc/meminfo'):
    """(total, available) memory in GiB, as Linux counts it (0, 0 when it cannot be read)."""
    found = {}
    try:
        for line in Path(meminfo).read_text().splitlines():
            key, _, rest = line.partition(':')
            if key in ('MemTotal', 'MemAvailable'):
                found[key] = int(rest.split()[0]) / 1024**2
    except (OSError, ValueError, IndexError):
        return 0, 0
    return found.get('MemTotal', 0), found.get('MemAvailable', 0)


def own_use_gib(config, run=checked_run):
    """The memory the assistant's own container uses now (setup run again): it counts as
    free for it, or each run would leave it less. 0 when it is not running."""
    manifest = folders(config)[0] / MANIFEST
    if not manifest.is_file():
        return 0
    try:
        ids = run([*compose(manifest), 'ps', '-q'], 60, f'{TITLE} (docker compose ps)').stdout.split()
        if not ids:
            return 0
        shown = run(['docker', 'stats', '--no-stream', '--format', '{{.MemUsage}}', *ids], 60, TITLE).stdout
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return 0
    return sum(size_gib(line.split('/')[0]) for line in shown.splitlines())


def size_gib(text):
    """Docker's "879.6MiB" or "1.2GiB" in GiB (0 for anything else)."""
    found = re.fullmatch(r'\s*([\d.]+)\s*([KMG])i?B\s*', text)
    if not found:
        return 0
    return float(found.group(1)) * {'K': 1024**-2, 'M': 1024**-1, 'G': 1}[found.group(2)]


def reserve_gib(total):
    """The memory kept for the other apps to grow into, in GiB."""
    return max(RESERVE_GIB, total * RESERVE_SHARE)


def memory_for_model(total, available, own=0):
    """The memory left for a model, in GiB: what is free now (MemAvailable, the figure the
    dashboard shows too, with the assistant's own use counted as free) less the reserve
    the other apps keep."""
    return available + own - reserve_gib(total)


def least_need(config, chosen):
    """The memory, in GiB, the assistant needs at the least: the chosen model's, or the
    smallest model's when it is still to be chosen."""
    if not chosen:
        return MODELS[0][2]
    known = {m[0]: m[2] for m in MODELS}
    return known.get(options(config).get('model'), NAMED_MODEL_GIB)


def apps_just_started(ctx):
    """Whether an app may start for the first time in this run: its step is in the run, and
    the run before has no record of it or left it where the app may not have run (failed,
    blocked, cut off). A step left as 'needs_setup' (Music waiting for its listener, say)
    has its app running already."""
    plan = getattr(ctx, 'plan', None) or ()
    previous = getattr(ctx, 'previous', None) or {}

    def new(name):
        return name not in previous or (previous[name] or {}).get('status') in BROKEN_STEP

    return any(name in plan and new(name) for name in APP_STEPS)


def settled_memory(need, own, log, read=None, sleep=None, clock=None):
    """(total, available) memory in GiB, measured once the other apps have settled: while
    the room left for a model is under `need`, it is measured again (SETTLE_EVERY seconds
    apart, for up to SETTLE_SECONDS) and the most free that was seen counts. Nothing is
    waited for when the model fits at once."""
    read, sleep, clock = read or memory_now, sleep or time.sleep, clock or time.monotonic
    total, available = read()
    until = clock() + SETTLE_SECONDS
    if memory_for_model(total, available, own) < need and clock() < until:
        log(
            f'{TITLE}: less memory is free than a model needs; measuring it again while the apps that just '
            f'started settle (up to {SETTLE_SECONDS // 60} minutes)'
        )
    while memory_for_model(total, available, own) < need and clock() < until:
        sleep(SETTLE_EVERY)
        total, now = read()
        available = max(available, now)
    return total, available


def room_said(total, room, running=True):
    """The free memory, the reserve and what that leaves, in numbers: "0.0 GB free with
    your apps running" alone, on a server with 1.6 GB free and 2 GB kept for the apps,
    reads as if the memory were measured wrongly."""
    kept = reserve_gib(total)
    with_apps = ' with your apps running' if running else ''
    return (
        f'{max(room + kept, 0):.1f} GB free{with_apps}, and keeps {kept:.1f} GB for the apps to grow into, '
        f'which leaves {max(room, 0):.1f} GB for the assistant'
    )


def downloaded(config, model):
    """The model is on the SSD already: Ollama keeps a record of each model it has
    finished downloading (models/manifests/<where from>/<whose>/<name>/<tag>)."""
    name, tag = tagged(model).rsplit(':', 1)
    parts = name.split('/')
    if len(parts) == 1:
        parts = ['library', *parts]  # Ollama's own models
    if len(parts) == 2:
        parts = ['registry.ollama.ai', *parts]  # the Ollama library
    store = os.path.realpath(folders(config)[1] / 'models' / 'manifests')
    record = os.path.realpath(os.path.join(store, *parts, tag))
    # A name can't point outside Ollama's own folder (its manifests).
    return record.startswith(store + os.sep) and os.path.isfile(record)


def check_space(config, model, size, usage=shutil.disk_usage):
    """The SSD has room for what is still to download (Ollama's image, the chosen model),
    with room left for everything else. What is on the SSD already is not counted again:
    the image once the assistant is set up, the model once it is downloaded. Another
    model than the one there is a new download, so a bigger model is not let through
    because a smaller one is already on the SSD."""
    free = usage(config['data_mount']).free / 1000**3
    parts = []
    if not (folders(config)[0] / MANIFEST).is_file():
        parts.append((IMAGES_GB, "Ollama's image"))
    if not downloaded(config, model):
        parts.append((size, f'the model {model}'))
    needed = math.ceil(sum(amount for amount, _ in parts) + SPARE_GB)
    if free < needed:
        shares = [filled('{amount} GB for {what}', amount=f'{amount:g}', what=what) for amount, what in parts]
        shares.append(filled('{amount} GB left free for everything else', amount=SPARE_GB))
        raise NotHere(
            filled(
                'It needs {needed} GB free on the apps drive ({shares}), and there are only {free} GB. Free up space there, '
                'then run setup again.',
                needed=needed,
                shares=listing(shares, 'plain'),
                free=f'{free:.0f}',
            )
        )


# ---- the choice -------------------------------------------------------------------------


def fits(room):
    """The models that fit in `room`, smallest first."""
    return [m for m in MODELS if m[2] <= room]


def choices(total, room, cores):
    """The lines setup shows: what this PC has, one numbered choice per model that fits
    (the biggest marked as recommended) with what it costs this PC, and one line for each
    one that does not. Returns (lines, {answer: model})."""
    usable = fits(room)
    cpus = max(1, (cores or 1) // 2)
    lines = [
        f'This server has {total:.0f} GB of memory: {room_said(total, room)}.',
        '  0) No assistant',
    ]
    answers = {'0': 'none', '': 'none'}
    for number, (model, download, need, answers_like) in enumerate(usable, 1):
        mark = ' (recommended)' if number == len(usable) else ''
        lines += [
            f'  {number}) {model}{mark}: {answers_like}.',
            f'     The download is {download} GB. While it answers, it uses up to {need} GB of your {total:.0f} GB of memory',
            f'     and up to {cpus} of your {cores or 1} processor cores, so converting a film in Jellyfin or adding new photos',
            f'     in Immich is slower then. {IDLE_MINUTES} minutes after the last question, its memory is free again.',
        ]
        answers[str(number)] = model
    for model, _, need, _ in MODELS[len(usable) :]:
        lines.append(
            f'  Not possible here: {model}. It needs about {need} GB, and this server has {room_said(total, room)}.'
        )
    return lines, answers


def ask_model(ctx, total, room, cores, prompt=None, output=None):
    """The model the person picks, 'none', or None (Ctrl+D: asked again next time).
    Enter is "no assistant", unless the setup window's switch for it was turned on: then
    Enter takes the recommended model. NotHere when no model fits."""
    if not fits(room):
        raise NotHere(not_enough(total, room, MODELS[0][2]))
    prompt, output = prompt or input, output or print
    setup_progress.say_as(setup_progress.HEADING, output, f'\n=== Optional: {TITLE} ("Ask Neko" in the dashboard) ===')
    for line in EXPLAIN:
        output(line)
    lines, answers = choices(total, room, cores)
    for line in lines:
        output(line)
    switched_on = options(ctx.config).get('wanted') is True
    default = str(len(fits(room))) if switched_on else '0'
    last = len(answers) - 2
    listed = [(number, model if model != 'none' else 'No assistant') for number, model in answers.items() if number]
    kept = answers[default] if switched_on else 'no assistant'
    while True:
        typed = model_typed(prompt, listed, kept)
        if typed is None:
            output('')
            return None
        typed = typed or default
        if typed in answers:
            return answers[typed]
        output(f'Type a number from 0 to {last}, or press Enter.')


def model_typed(prompt, listed, kept):
    """What was typed at the model question; None when it was left (Ctrl+D)."""
    try:
        return questions.ask('assistant_model', prompt, choices=listed, default=kept).strip()
    except EOFError:
        return None


def save_choice(ctx, wanted, model):
    opts = ctx.config.setdefault(ASSISTANT, {})
    opts['wanted'] = wanted is True
    # Only a name from the table above is ever saved here (or "auto").
    opts['model'] = next((name for name, *_ in MODELS if name == model), 'auto')
    guided_setup.save_settings(ctx)
    if not wanted:
        ctx.log(
            f'{TITLE}: none chosen. To add one later, run  sudo bash install.sh  again and choose '
            '"Add a local AI assistant" on the first page.'
        )


def fitting(config, total, room):
    """(model, its download in GB, its memory limit like "5g") for the chosen model, when it
    fits in `room` now. NotHere when it does not (the other apps may have grown)."""
    named = options(config).get('model', 'auto')
    known = {m[0]: m for m in MODELS}
    if named in known:
        model, download, need, _ = known[named]
        if need > room:
            raise NotHere(not_enough(total, room, need, model))
        return model, download, f'{need}g'
    if room < NAMED_MODEL_GIB:
        raise NotHere(not_enough(total, room, NAMED_MODEL_GIB, named))
    return named, UNKNOWN_MODEL_GB, f'{math.floor(room)}g'


def not_enough(total, room, need, model='a model'):
    return (
        f'There is not enough free memory. The assistant needs about {need} GB for {model}, and this server has '
        f'{room_said(total, room)}.'
    )


# ---- installing it ----------------------------------------------------------------------


def render(template, values):
    """The Compose file with this server's values in place of ${NEKO_...:-default}."""

    def value(match):
        if match.group(1) not in values:
            raise RuntimeError(
                f'The settings file of the assistant (compose/assistant.yaml) asks for {match.group(1)}, which setup does not '
                'know. Download this NekoServer release again, then run setup again.'
            )
        return values[match.group(1)]

    return re.sub(r'\$\{NEKO_([A-Z_]+)(?::-[^}]*)?\}', value, template)


def folders(config):
    """(project folder, models folder) on the app SSD."""
    data = mount_path(config['data_mount'])
    return data / 'compose' / ASSISTANT, data / 'appdata' / ASSISTANT / 'models'


def cpus(cores):
    """The model's processor share: half the cores, at least one."""
    return str(max(1, (cores or 1) // 2))


def install(ctx, model, memory):
    config = ctx.config
    project, models = folders(config)
    # The SSD's path comes from the settings file: each folder is made only once it is
    # proved to lie on the SSD with every link followed, and that checked path is the one
    # passed on.
    data = os.path.realpath(mount_path(config['data_mount']))
    for folder in (project, models):
        checked = os.path.realpath(folder)
        if not checked.startswith(data + os.sep):
            raise RuntimeError(
                f'The folder {folder} is not on the apps drive, because a link leads away from it. Replace the link with a real folder.'
            )
        safe_path(folder)
        if folder.is_symlink():
            raise RuntimeError(f'The folder {folder} is a link to another place. Replace it with a real folder.')
        ensure_directory(checked, 0o700)
    share = cpus(os.cpu_count())
    template = (Path(__file__).resolve().parents[1] / 'compose' / 'assistant.yaml').read_text(encoding='utf-8')
    values = {'DATA': config['data_mount'], 'CPUS': share, 'MODEL_MEMORY': memory}
    manifest = project / MANIFEST
    atomic_write(manifest, render(template, values), 0o600)
    base = compose(manifest)
    compose_up(base, TITLE, ctx.log)
    wait_until_answering()
    note, model_id = fetch_model(base, model, ctx.log)
    report(
        config,
        {'model': model, 'model_id': model_id, 'cpus': share, 'memory': memory, 'model_ready': note == 'ready'},
    )
    tell_dashboard()
    ctx.log(
        f'{TITLE}: running with {model}. It uses at most {share} processor cores and {memory} of memory, and every other app '
        "goes first. You find it on the dashboard's Ask Neko page."
    )


def report(config, values):
    """What the dashboard shows about the assistant (reports/assistant.json on the SSD)."""
    atomic_json(Path(config['data_mount']) / 'reports' / 'assistant.json', {'format': 'neko-assistant-v1', **values})


def compose(manifest):
    return ['docker', 'compose', '-f', str(manifest), '-p', PROJECT]


def wait_until_answering(opener=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic, wait=START_WAIT):
    """Ollama answers on this PC (127.0.0.1) once it has started."""
    deadline = clock() + wait
    while True:
        try:
            with opener(f'http://127.0.0.1:{OLLAMA_PORT}/api/version', timeout=5) as answer:
                if json.loads(answer.read(4000)).get('version'):
                    return
        except (OSError, ValueError, AttributeError):
            pass
        if clock() >= deadline:
            raise RuntimeError(
                f'Ollama, the program that runs the assistant, did not answer within {wait // 60} minutes.'
            )
        sleep(5)


def tagged(model):
    """A model's name as Ollama lists it: one without a tag is its ":latest" ("qwen3.5"
    is "qwen3.5:latest"). A colon before the last "/" is a port, not a tag."""
    return model if ':' in model.rsplit('/', 1)[-1] else model + ':latest'


def fetch_model(base, model, log, run=checked_run):
    """('ready', its ID) when the model is already there; else its download from the
    Ollama library is started in the background ('downloading', None): Ask Neko says so
    until it is in, and says it is not downloaded when the download was cut off. The next
    setup run starts it again. The model is never part of NekoServer itself."""
    listed = run([*base, 'exec', '-T', 'ollama', 'ollama', 'list'], 60, f'{TITLE} (ollama list)').stdout
    for line in listed.splitlines():
        fields = line.split()
        if fields and tagged(fields[0]) == tagged(model):
            return 'ready', fields[1] if len(fields) > 1 else None
    run([*base, 'exec', '-d', '-T', 'ollama', 'ollama', 'pull', model], 60, f'{TITLE} (ollama pull)')
    log(
        f'{TITLE}: the model {model} is being downloaded from the Ollama library. Setup goes on meanwhile, and Ask Neko '
        'answers when the download is done.'
    )
    return 'downloading', None


def stop(config, log, run=checked_run):
    """No assistant (chosen, or not possible here any more): it is stopped and its container
    removed; its model stays on the SSD, so choosing it again starts it as it was."""
    manifest = folders(config)[0] / MANIFEST
    if not manifest.is_file() or manifest.is_symlink():
        return
    run([*compose(manifest), 'down'], 300, f'{TITLE} (docker compose down)')
    manifest.rename(manifest.with_name('compose.yaml.stopped'))
    report(config, {'model': None, 'stopped': True})
    log(f'{TITLE}: stopped. Its model stays on the apps drive. To start it again, choose the assistant in setup.')
