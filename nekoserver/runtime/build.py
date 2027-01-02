#!/usr/bin/env python3
"""Build the locked Linux runtime and write its record (build.json).

Static (musl, linked by rust-lld) when the toolchain has the musl standard library and
rust-lld and a musl C compiler is installed, as the release builds are; otherwise for this PC alone, with its own C
library, which is what `sudo bash install.sh` builds on the PC that installs NekoServer
(git keeps the sources, not the binary). As an ordinary user, or as root from
install.sh (NEKOSERVER_BUILD_AS_ROOT=1)."""

import hashlib, json, os, platform, re, secrets, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = 'x86_64-unknown-linux-musl'
# Not part of the program: left out of a release download and of the record (native_runtime.py has
# the same, and compares the record with the files there).
TEST_ONLY = re.compile(r'(tests_\w+|testkit)\.rs')


def oldest_rust():
    """(major, minor) of the oldest Rust that builds the runtime (Cargo.toml's rust-version)."""
    match = re.search(r'^rust-version\s*=\s*"(\d+)\.(\d+)', (ROOT / 'Cargo.toml').read_text(), re.MULTILINE)
    return (int(match[1]), int(match[2])) if match else (0, 0)


def rust_version(rustc):
    match = re.search(
        r'rustc (\d+)\.(\d+)',
        subprocess.run([rustc, '--version'], capture_output=True, text=True, timeout=60, check=False).stdout or '',
    )
    return (int(match[1]), int(match[2])) if match else (0, 0)


def pairs(which=shutil.which, listing=None):
    """Every (cargo, rustc) on PATH: the plain pair, then the versioned ones Ubuntu
    installs beside an older plain Rust (cargo-1.89 with rustc-1.89), newest first."""
    found = []
    if which('cargo') and which('rustc'):
        found.append((which('cargo'), which('rustc')))
    names = (
        listing
        if listing is not None
        else [
            p.name for d in os.environ.get('PATH', '').split(os.pathsep) for p in Path(d or '.').glob('cargo-1.*') if d
        ]
    )
    versions = sorted(
        {
            tuple(int(n) for n in name[len('cargo-') :].split('.')[:2])
            for name in names
            if re.fullmatch(r'cargo-1\.\d+(\.\d+)?', name)
        },
        reverse=True,
    )
    for major, minor in versions:
        cargo, rustc = which(f'cargo-{major}.{minor}'), which(f'rustc-{major}.{minor}')
        if cargo and rustc:
            found.append((cargo, rustc))
    return found


def toolchain():
    """(cargo, rustc, host triple, sysroot, rustc line) of a Rust on PATH that is new
    enough; cargo is told which rustc goes with it (RUSTC)."""
    oldest = oldest_rust()
    for cargo, rustc in pairs():
        if rust_version(rustc) >= oldest:
            os.environ['RUSTC'] = rustc
            details = subprocess.check_output([rustc, '-vV'], text=True, timeout=60)
            host = next(line.split(': ', 1)[1] for line in details.splitlines() if line.startswith('host: '))
            sysroot = Path(subprocess.check_output([rustc, '--print', 'sysroot'], text=True, timeout=60).strip())
            return cargo, rustc, host, sysroot, details.splitlines()[0]
    raise RuntimeError(
        'Rust %d.%d or newer (cargo and rustc) is needed; sudo bash install.sh installs it on the server' % oldest
    )


# A C compiler for musl: SQLite (the catalogue of the removable-media backup sets) is C,
# compiled with the runtime. Debian and Ubuntu's musl-tools has both names, others musl-gcc.
MUSL_CC = ('x86_64-linux-musl-gcc', 'musl-gcc')


def musl_cc(which=shutil.which):
    """The musl C compiler on PATH, or None."""
    return next((which(name) for name in MUSL_CC if which(name)), None)


def plan(host, sysroot, which=shutil.which):
    """(target, cargo arguments): static when the toolchain can (the musl library,
    rust-lld and a musl C compiler), else this PC's own."""
    linker = sysroot / 'lib/rustlib' / host / 'bin/rust-lld'
    cc = musl_cc(which)
    if (sysroot / 'lib/rustlib' / STATIC / 'lib').is_dir() and linker.is_file() and cc:
        return STATIC, [
            '--target',
            STATIC,
            '--config',
            f'target.{STATIC}.linker=' + json.dumps(str(linker)),
            '--config',
            'env.CC_x86_64_unknown_linux_musl=' + json.dumps(cc),
        ]
    return host, []


NEEDED_MB = 1024  # free space the build wants here: the build folder takes ~150 MB, Cargo's cache ~30 MB, with room for the rest


def free_megabytes(path=ROOT, statvfs=os.statvfs):
    """Free space (MB) on the filesystem holding path, for the account building."""
    s = statvfs(path)
    return s.f_bavail * s.f_frsize // (1024 * 1024)


# A full build (link-time optimised in one piece, as Cargo.toml asks) needs about this
# much free memory: the compiler alone takes 1.3 GB at the end. With less, it is built
# one step at a time without that optimisation, which works the same and takes longer;
# a 2.5 GB server with its apps running had the compiler killed for lack of memory.
FULL_BUILD_MB = 3072
LIGHT_BUILD = ['-j1', '--config', 'profile.release.lto=false', '--config', 'profile.release.codegen-units=16']


def kernel_figure(pattern, path):
    """A number the kernel says in `path` (/proc), or None when it cannot be read."""
    try:
        found = re.search(pattern, Path(path).read_text(), re.MULTILINE)
    except OSError:
        return None
    return int(found[1]) if found else None


def available_megabytes(meminfo='/proc/meminfo'):
    """The memory free for a new program, in MB (Linux's MemAvailable), or None."""
    kilobytes = kernel_figure(r'^MemAvailable:\s+(\d+) kB$', meminfo)
    return None if kilobytes is None else kilobytes // 1024


def oom_kills(vmstat='/proc/vmstat'):
    """How many programs Linux has stopped for lack of memory since it started, or None."""
    return kernel_figure(r'^oom_kill (\d+)$', vmstat)


def built_path(target, arguments, environ=os.environ):
    """Where cargo put the executable: under CARGO_TARGET_DIR when that is set (a shared
    build folder), else runtime/target; in the target's own folder for a cross build."""
    base = Path(environ.get('CARGO_TARGET_DIR') or ROOT / 'target')
    return base / (target if arguments else '') / 'release/nekoserver-runtime'


FETCH_TRIES = 3
FETCH_PAUSE = 20  # crates.io can be slow or away for a moment: its downloads are tried this often


def fetch(cargo, target_arguments, run=None, sleep=time.sleep, say=print):
    """Download the locked dependencies, tried again a little later when that fails; the
    build after it then needs no network (--offline), so only this part is retried."""
    for attempt in range(1, FETCH_TRIES + 1):
        if (run or subprocess.run)(
            [cargo, 'fetch', '--locked', *target_arguments], cwd=ROOT, check=False
        ).returncode == 0:
            return
        if attempt < FETCH_TRIES:
            say(
                f'Downloading what the background program is built from did not work. Trying again in {FETCH_PAUSE} seconds (attempt {attempt + 1} of {FETCH_TRIES})...'
            )
            sleep(FETCH_PAUSE)
    raise RuntimeError(
        f'Downloading what the background program is built from did not work {FETCH_TRIES} times. The lines above say why. Check that this server is connected to the internet, then run  sudo bash install.sh  again.'
    )


def cargo_step(argv, what):
    """One cargo step; a failure is said in one line (cargo has printed why just above)."""
    if subprocess.run(argv, cwd=ROOT, check=False).returncode:
        raise RuntimeError(
            f'{what} did not work. The lines above say why. Fix that, then run  sudo bash install.sh  again.'
        )


# ---- How far the compile is: crates compiled of those Cargo.lock holds for this build ----
# An upgrade from the dashboard spends most of its time here (about 10 of 13 minutes on a
# real server), and nothing said how far it was. The dashboard shows it from this file
# (shared.json "upgrade_progress"); a run without a terminal (the upgrade's log) says it
# in a line every tenth of the way. At a terminal, cargo's own progress bar says it.
PROGRESS_KEY = 'upgrade_progress'
SAY_EVERY = 10  # percent


def progress_file(shared=None):
    """Where the dashboard reads how far an upgrade is, or None when this build cannot
    write there (an ordinary user's build at a terminal: cargo's own bar says it then)."""
    if os.geteuid() != 0:
        return None
    try:
        return Path(json.loads((shared or ROOT / 'src/shared.json').read_text())[PROGRESS_KEY])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def tell_progress(path, **state):
    """`state` for the dashboard in `path`, whole or not at all; a file that cannot be
    written never stops the build."""
    if path is None:
        return
    try:
        replace_file(path, json.dumps({**state, 'at': time.time()}).encode(), 0o644)
    except OSError:
        pass


def crates_to_build(cargo, target, run=None):
    """How many crates this build compiles: Cargo.lock's packages that `target` uses
    (cargo metadata; 41 of Cargo.lock's 71 for this PC's own build in 1.2.8), else every
    package Cargo.lock holds."""
    done = (run or subprocess.run)(
        [cargo, 'metadata', '--locked', '--offline', '--format-version', '1', '--filter-platform', target],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return len(json.loads(done.stdout)['resolve']['nodes'])
    except (ValueError, KeyError, TypeError):
        pass
    try:
        return (ROOT / 'Cargo.lock').read_text().count('[[package]]')
    except OSError:
        return 0  # not known: the count grows with what is compiled


class Compiled:
    """Counts the crates cargo has compiled (its compiler-artifact messages, one package
    once, those already built before included) and says how far it is."""

    def __init__(self, total, path=None, say=print, tty=None):
        self.total, self.path, self.say = max(total, 1), path, say
        self.tty = sys.stderr.isatty() if tty is None else tty
        self.packages, self.said, self.written = set(), 0, 0.0

    def line(self, text):
        """One line of cargo's standard output: a JSON message, or a build script's own
        line, which is passed on as cargo would print it."""
        try:
            message = json.loads(text)
        except ValueError:
            self.say(text.rstrip('\n'))
            return
        if not isinstance(message, dict) or message.get('reason') != 'compiler-artifact':
            return
        self.packages.add(message.get('package_id'))
        done = len(self.packages)
        # A crate built for both the build machine and the target can be counted past the
        # total Cargo.lock gives: the total then grows with it.
        self.total = max(self.total, done)
        if time.monotonic() - self.written >= 1:
            self.written = time.monotonic()
            tell_progress(self.path, runtime='building', crates_done=done, crates_total=self.total)
        percent = done * 100 // self.total
        if not self.tty and percent >= self.said + SAY_EVERY:
            self.said = percent - percent % SAY_EVERY
            self.say(f'Compiling the runtime: {done} of {self.total} crates')


def compile_runtime(argv, compiled, popen=None):
    """cargo build, its messages read as they come (compiled.line); its own words and its
    progress bar go to the terminal as usual (standard error). A failure is said in one line."""
    killed = oom_kills()
    with (popen or subprocess.Popen)(
        [*argv, '--message-format', 'json-render-diagnostics'], cwd=ROOT, stdout=subprocess.PIPE, text=True
    ) as process:
        for text in process.stdout:
            compiled.line(text)
    if process.returncode and oom_kills() != killed:
        raise RuntimeError(
            'This server ran out of memory while building the background program of NekoServer, so Linux stopped it. '
            'Stop some apps for a while, or give this server more memory, then run  sudo bash install.sh  again.'
        )
    if process.returncode:
        raise RuntimeError(
            'Building the background program of NekoServer did not work. The lines above say why. Fix that, then run  sudo bash install.sh  again.'
        )


# Built into the binary (main.rs BUILD_MARK): a mark new to each build, so the binary
# copied is known to be the one this build made. Two builds sharing one CARGO_TARGET_DIR
# each copied what the other had just compiled, and recorded their own sources beside it
# (deep check plan 210).
MARK_VARIABLE = 'NEKOSERVER_BUILD_MARK'


def this_build(blob, mark, built):
    """`blob` (read from `built`) is the binary this build compiled, carrying `mark`."""
    if mark.encode() not in blob:
        raise RuntimeError(
            f'The runtime at {built} is not the one this build just compiled: another build that uses the '
            f'same build folder ({built.parents[1]}) replaced it meanwhile. Nothing was copied. Run the build '
            'again when the other one has finished (or give each build its own CARGO_TARGET_DIR).'
        )


def replace_file(path, data, mode):
    """path gets data whole or not at all (written beside it, then renamed over it): a
    build cut off half-way never leaves half a binary, or a record of another one."""
    temporary = path.with_name('.' + path.name + '.new')
    temporary.write_bytes(data)
    temporary.chmod(mode)
    os.replace(temporary, path)


def main():
    if os.geteuid() == 0 and os.environ.get('NEKOSERVER_BUILD_AS_ROOT') != '1':
        raise RuntimeError('Build as an ordinary user (or let sudo bash install.sh build it)')
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise RuntimeError('This release build targets x86_64 Linux')
    free = free_megabytes()
    if free < NEEDED_MB:
        raise RuntimeError(
            f'Building the runtime needs about {NEEDED_MB} MB free where NekoServer\'s folder is ({ROOT.parent}); {free} MB is free. Make room there and run  sudo bash install.sh  again.'
        )
    cargo, _, host, sysroot, rustc_line = toolchain()
    target, arguments = plan(host, sysroot)
    # The runtime itself is always compiled again: cargo trusts file times, and after the
    # clock went back an older build looked newer than the sources, so the binary came out
    # unchanged while the manifest named the new sources. Dependencies stay cached.
    # The download comes first, with its retries: cleaning one package reads crates.io's
    # index too, so after it everything runs offline and a crates.io that does not answer
    # is reported as such, not as a failed clean.
    target_arguments = ['--target', target] if arguments else []
    progress = progress_file()
    tell_progress(progress, runtime='fetching')
    fetch(cargo, target_arguments)
    cargo_step(
        [cargo, 'clean', '--release', '--offline', *target_arguments, '-p', 'nekoserver-runtime'],
        'Cleaning the earlier runtime build',
    )
    mark = secrets.token_hex(16)
    os.environ[MARK_VARIABLE] = mark
    compiled = Compiled(crates_to_build(cargo, target), progress)
    memory = available_megabytes()
    light = LIGHT_BUILD if memory is not None and memory < FULL_BUILD_MB else []
    if light:
        print(
            f'{memory} MB of memory is free, less than the {FULL_BUILD_MB} MB a full build wants: the runtime is '
            'compiled one step at a time without link-time optimisation. It takes longer and works the same.'
        )
    compile_runtime([cargo, 'build', '--release', '--locked', '--offline', *arguments, *light], compiled)
    built = built_path(target, arguments)
    # The binary first, its record (build.json) last: install.sh compares the two, so a
    # build cut off between them is built again.
    blob = built.read_bytes()
    this_build(blob, mark, built)
    out = ROOT / 'bin/nekoserver-runtime'
    out.parent.mkdir(exist_ok=True)
    replace_file(out, blob, 0o750)
    sources = [
        ROOT / 'Cargo.toml',
        ROOT / 'Cargo.lock',
        ROOT / 'build.py',
        ROOT / 'src/shared.json',
        *sorted(p for p in (ROOT / 'src').rglob('*.rs') if not TEST_ONLY.fullmatch(p.name)),  # src/cardset/ too
    ]
    version = subprocess.check_output([out, '--version'], text=True, timeout=60).strip().split()[-1]
    metadata = {'version': version}
    metadata.update(
        target=target,
        static=target == STATIC,
        rustc=rustc_line,
        binary_sha256=hashlib.sha256(blob).hexdigest(),
        source_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
    )
    replace_file(ROOT / 'build.json', (json.dumps(metadata, indent=2) + '\n').encode(), 0o644)
    tell_progress(progress, runtime='ready', source='built')
    print(('Static' if target == STATIC else 'This PC\'s') + ' runtime built and its record written')


def cli():
    """main() for the command line: a failure in one plain line, never a traceback."""
    try:
        main()
    except KeyboardInterrupt:
        print('\nStopped. Run  sudo bash install.sh  again to build the runtime.', file=sys.stderr)
        return 130
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.stdout.flush()  # the last line of the log says why, not the progress held back
        print('ERROR: building the runtime: ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(cli())
