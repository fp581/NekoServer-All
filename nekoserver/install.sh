#!/usr/bin/env bash
# One-time bootstrap for Arch/Nyarch, Debian/Ubuntu, Fedora, RHEL / Rocky / AlmaLinux and openSUSE. Scheduled work uses the bundled Rust runtime.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# apt's lock on its package lists is held (a POSIX lock, which lslocks lists by path).
apt_lists_busy() {
  local held
  held=$'\n'"$(lslocks -n -o PATH 2>/dev/null || true)"$'\n'
  [[ "$held" == *$'\n/var/lib/apt/lists/lock\n'* ]]
}
# A package source that did not answer (a mirror hiccup, a download cut off, the network
# still coming up): the same command is run again a little later, three times in all.
# Any other failure is reported at once. (host.py does the same for the apps' packages.)
transient_pattern='failed to fetch|failed retrieving file|failed to download|cannot download|download(ing)? (\(curl\) )?(error|failed)|curl error|could not resolve|temporary failure|name resolution|connection (failed|timed out|refused|reset)|timeout (was reached|exceeded)|timed out|network is unreachable|all mirrors were tried|hash sum mismatch|operation too slow|not found on medium|http (response|error)[: ]+(404|5[0-9][0-9])|service unavailable|bad gateway'
# Another program holds the package manager's lock (automatic updates, PackageKit, a
# software centre): waited out, up to 10 minutes, without counting as an attempt.
busy_pattern='could not get lock|is held by process|failed to obtain rpm transaction lock|unable to lock database|system management is locked'
# apt-get update says these and still succeeds when a source did not answer.
stale_pattern='^W: (Failed to fetch|Some index files failed to download)'
# What a clock set wrong makes package managers and downloads say.
clock_pattern='not yet valid|not valid yet|certificate has expired|seconds? in the future|time warp|clock problem'
# The command failed (or apt only warned) because a source did not answer: worth another try.
worth_retrying() {
  local code=$1 log=$2
  if ((code != 0)); then
    grep -qiE "$transient_pattern" "$log"
  else
    grep -qE "$stale_pattern" "$log"
  fi
}
# The room the Linux update and the packages need on the system disk, in MB.
least_free=5120
# The longest one refresh of the package lists may take, in seconds (host.py allows its own
# as long): without name lookup, apt-get can wait for ever for an answer.
lists_limit=1200
limited=() # what retrying runs its command with; refresh_lists puts its time limit here
# timeout's exit codes for a command it stopped, or had to kill.
out_of_time() {
  local code=$1
  ((${#limited[@]} && (code == 124 || code == 137)))
}
retrying() {
  local program="$1" attempt=1 waited=0 code output broken off='its line under /etc/apt/sources.list.d/'
  output=$(mktemp)
  while :; do
    # (In a || list, so a failure here is judged below instead of ending the script.)
    # In English, as host.py runs them: the patterns above read what they say, and on a
    # PC in German apt would say "Fehlschlag beim Holen von" instead.
    {
      LC_ALL=C LANGUAGE=C "${limited[@]}" "$@" 2>&1 | tee "$output"
      code=${PIPESTATUS[0]}
    } || true
    if ((code != 0 && waited < 600)) && ! out_of_time "$code" && grep -qiE "$busy_pattern" "$output"; then
      ((waited)) || echo 'Another program is installing or updating packages; waiting for it to finish (up to 10 minutes)...'
      sleep 20
      waited=$((waited + 20))
      continue
    fi
    if ((attempt == 3)) || out_of_time "$code" || ! worth_retrying "$code" "$output"; then
      break
    fi
    echo "The package source did not answer; trying again in 20 seconds ($((attempt + 1)) of 3)..."
    sleep 20
    attempt=$((attempt + 1))
  done
  if out_of_time "$code"; then
    echo "Refreshing the package lists took more than $((lists_limit / 60)) minutes, so setup stopped it and goes on with the lists from before, which may be out of date. If installing fails next, check that this server is online, then run setup again."
    code=0
  elif ((code == 0)) && grep -qE "$stale_pattern" "$output"; then
    # apt says "Hit:" or "Get:" for each source that answered: with none, none did.
    if grep -qE '^(Hit|Get):' "$output"; then
      echo 'Some package sources could not be reached (the lines above say which); going on with their lists from before.'
    else
      echo 'None of the package sources could be reached (the lines above say why); going on with the lists from before, which may be out of date. If installing fails next, check that this server is online, then run setup again.'
    fi
  fi
  # The sources a failure names: apt's "E: The repository '...' does not have a Release
  # file" (an extra source with nothing for this version of the system) or "... is not
  # signed" (its signing key expired), dnf's "Failed to download metadata for repo '...'".
  broken=''
  if ((code != 0)) && [[ "$program" != env ]]; then
    broken=$(grep -oE "(^E: The repository|for repo(sitory)?) ['\"][^'\"]+['\"]" "$output" | grep -oE "['\"][^'\"]+['\"]" | sort -u | paste -sd ' ' -) || true
  fi
  if [[ -n "$broken" && "$program" == apt-get ]] && grep -qE '^(Hit|Get):' "$output" && ! grep -E '^E: ' "$output" | grep -qv "^E: The repository '"; then
    # apt refreshed every other source and leaves the broken one out: going on, as for
    # zypper's skipped repositories.
    echo "The package source $broken is broken (the lines above say why) and was left out; going on with the other sources. Turn it off ($off) if you no longer need it." >&2
    code=0
  elif grep -qiE "$clock_pattern" "$output"; then
    echo "This server's clock looks wrong (check the date and time with  timedatectl): let the network set it (sudo timedatectl set-ntp true), wait a minute, then run  sudo bash install.sh  again." >&2
  elif [[ -n "$broken" ]]; then
    [[ "$program" != dnf ]] || off='enabled=0 in its file under /etc/yum.repos.d/'
    echo "Setup stopped because the package source $broken failed (the lines above say why). Check that this server is online; if it is, that source is broken (an extra one left from an older system, or one whose signing key expired): turn it off ($off), then run  sudo bash install.sh  again." >&2
  elif ((code != 0)) && [[ "$program" != env ]] && worth_retrying "$code" "$output"; then
    # Three tries and the source still did not answer: say what to do, not only the package
    # manager's own lines (apt's say "Failed to fetch").
    # (zypper runs as env ...: zypper_run judges its codes and says them itself.)
    echo 'The package source still did not answer after 3 tries, so setup stopped here. Check that this server is online, and that its network does not block the site named above, then run  sudo bash install.sh  again.' >&2
  fi
  rm -f -- "$output"
  return "$code"
}
# zypper, as retrying runs it, waiting for another zypper or YaST (up to 10 minutes). Its
# documented "done, but" exit codes are not failures: 106 (ZYPPER_EXIT_INF_REPOS_SKIPPED)
# when a repository that did not answer was skipped for this run, and 107
# (ZYPPER_EXIT_INF_RPM_SCRIPT_FAILED) when a package's install script reported an error
# though the package is installed. A refresh where only some repositories failed says so
# ("Some of the repositories have not been refreshed"). Setup names the repository and
# goes on with the others, as it does for apt's stale lists; every other failure (one
# where no repository could be refreshed, too) stays one.
zypper_run() {
  local code output skipped
  output=$(mktemp)
  {
    retrying env ZYPP_LOCK_TIMEOUT=600 zypper --non-interactive "$@" 2>&1 | tee "$output"
    code=${PIPESTATUS[0]}
  } || true
  if ((code == 106)) || { ((code != 0)) && grep -q 'Some of the repositories have not been refreshed' "$output"; }; then
    skipped=$(grep -oE "(Skipping repository|Problem retrieving files from) '[^']+'" "$output" | grep -oE "'[^']+'" | sort -u | paste -sd ' ' -) || true
    echo "The repository ${skipped:-named above} could not be reached and was skipped; going on with the other repositories. If it stays away, turn it off with  sudo zypper modifyrepo --disable <its name>  and turn it back on later." >&2
    code=0
  elif ((code == 107)); then
    echo 'The packages were installed, but an install script of one of them reported an error (the lines above say which); going on.' >&2
    code=0
  fi
  rm -f -- "$output"
  return "$code"
}
# Refreshes the package lists only; upgrading the rest of the system stays your own routine.
# (Arch has no such step: it refreshes with its full update.)
refresh_lists() {
  local waited=0 limited=(timeout --kill-after=60)
  # At a terminal, Ctrl+C must still reach the package manager.
  [[ ! -t 0 ]] || limited+=(--foreground)
  limited+=("$lists_limit")
  case "$family" in
    debian)
      # Debian and Ubuntu also refresh the lists themselves now and then (apt-daily),
      # holding the lists' lock a minute or two: apt-get waits for dpkg's lock, not for
      # that one.
      while apt_lists_busy && ((waited < 600)); do
        ((waited)) || echo 'The system is refreshing its package lists itself; waiting for it to finish (up to 10 minutes)...'
        sleep 5
        waited=$((waited + 5))
      done
      echo 'Refreshing the package lists (apt-get update).'
      retrying apt-get "${apt_wait[@]}" update
      ;;
    fedora | rhel)
      echo 'Refreshing the package lists (dnf makecache).'
      retrying dnf -q makecache
      ;;
    suse)
      # zypper_run waits for another zypper or YaST, up to 10 minutes, instead of
      # failing at once.
      echo 'Refreshing the package lists (zypper refresh).'
      zypper_run --quiet refresh
      ;;
    arch) ;; # nothing to do: it refreshes with its full update
    *)
      echo "Setup cannot refresh the package lists: it does not know the system family '$family'." >&2
      return 1
      ;;
  esac
}
# What setup itself needs before Python takes over, and which of it is missing: the packages
# to install, in `packages`. Only looks. (Reads family; the check of what was installed
# reads prerequisites again.)
find_missing_packages() {
  local entry package command_name certificates certificate_bundle common_tools
  packages=()
  # Check commands as well as packages: an installed but incomplete package
  # must not be mistaken for a usable prerequisite.
  # package:commands it provides, in each family's package names. These are named the
  # same everywhere; the others differ by family.
  common_tools=(
    'coreutils:sha256sum du id install stat cp chmod chown df timeout'
    'tar:tar' 'curl:curl' 'openssl:openssl' 'pciutils:lspci' 'rsync:rsync')
  if [[ "$family" == debian ]]; then
    prerequisites=(
      'python3:python3'
      'util-linux:lsblk findmnt blkid flock runuser' 'mount:mount umount'
      "${common_tools[@]}" 'iproute2:ip')
    certificates=(ca-certificates)
    certificate_bundle=/etc/ssl/certs/ca-certificates.crt
  elif [[ "$family" == fedora || "$family" == rhel ]]; then
    prerequisites=(
      'python3:python3'
      'util-linux:lsblk findmnt blkid mount umount flock runuser'
      "${common_tools[@]}" 'iproute:ip')
    certificates=(ca-certificates)
    certificate_bundle=/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem
  elif [[ "$family" == suse ]]; then
    # openSUSE keeps lsblk and findmnt in a package of their own.
    prerequisites=(
      'python3:python3'
      'util-linux-systemd:lsblk findmnt' 'util-linux:blkid mount umount flock runuser'
      "${common_tools[@]}" 'iproute2:ip')
    certificates=(ca-certificates ca-certificates-mozilla)
    certificate_bundle=/etc/ssl/ca-bundle.pem
  else
    prerequisites=(
      'python:python3'
      'util-linux:lsblk findmnt blkid mount umount flock runuser'
      "${common_tools[@]}" 'iproute2:ip')
    certificates=(ca-certificates ca-certificates-utils)
    certificate_bundle=/etc/ssl/certs/ca-certificates.crt
  fi
  for entry in "${prerequisites[@]}"; do
    package="${entry%%:*}"
    for command_name in ${entry#*:}; do
      if ! command -v "$command_name" >/dev/null; then
        packages+=("$package")
        break
      fi
    done
  done
  if [[ ! -s "$certificate_bundle" ]]; then
    packages+=("${certificates[@]}")
  fi
}
# There is a Python that can run NekoServer.
python_new_enough() {
  command -v python3 >/dev/null && python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}
# The Python here is too old, and this Linux has no newer one: setup stops.
python_too_old() {
  echo "NekoServer needs Python 3.11 or newer; this system has $(python3 -c 'import platform; print(platform.python_version())')." >&2
  echo 'It comes with Arch, Debian 12, Ubuntu 24.04, Fedora 42, RHEL 10 and openSUSE Leap 16 or newer (and Tumbleweed). A system based on an older release' >&2
  echo '(such as Linux Mint 21, based on Ubuntu 22.04) does not get it from updates: upgrade to the next release first.' >&2
  exit 1
}
# The parts of Python that NekoServer uses load, not only Python itself; the error is shown
# when they do not.
python_parts_load() {
  python3 -c 'import ssl, sqlite3, pyexpat, xml.etree.ElementTree, zlib, lzma, bz2, ctypes, hashlib'
}
# The check of this computer can run. (Only openSUSE's Python can be there without its parts.)
python_ready() {
  python_new_enough && { [[ "$family" != suse ]] || python_parts_load 2>/dev/null; }
}
# openSUSE's Python packages name only the libraries' names, not their versions: on
# a system not updated for a while, a freshly installed Python can meet libraries
# too old for it (pyexpat, which the XML parser loads only when it first parses: "undefined symbol" in an old libexpat) and parts of it do not
# load. Bringing the installed packages up to date within the release fixes that
# (Tumbleweed and Slowroll are rolling and are brought up to date as a whole, as
# Arch is).
update_suse_python() {
  echo 'Python is installed, but parts of it do not load with the libraries this system has (it needs updating).'
  if [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
    # A NekoServer upgrade or drive move from the dashboard never updates the system.
    echo 'A NekoServer upgrade from the dashboard does not update the system. Run  sudo bash install.sh  in a terminal: it brings the system up to date first.' >&2
    exit 4
  elif [[ "${ID:-}" == opensuse-leap ]]; then
    echo 'Bringing the installed packages up to date (zypper update). This can take a while.'
    zypper_run update --no-recommends
  else
    echo 'Bringing the system up to date (zypper dist-upgrade). This can take a while.'
    zypper_run dist-upgrade --no-recommends
  fi
  if ! python_parts_load; then
    echo 'Parts of Python still do not load after the update; the lines above say which. Fix that, then run  sudo bash install.sh  again.' >&2
    exit 1
  fi
}
# The update and packages go on the system disk; the apps and data go on the SSD
# and HDD, which the wizard checks once you have picked them. Stop before changing
# anything when the system disk is too full for a safe update.
# GNU df: --output cannot be combined with -P. A failed measurement is reported
# plainly and does not stop the install (the package manager checks space again itself).
# Measured in MB: df rounds GB up, so 4.1 GB would have read as 5.
check_room() {
  local system_free='' df_output
  if df_output=$(df -BM --output=avail "$system_path" 2>&1); then
    system_free=$(printf '%s\n' "$df_output" | tail -n 1 | tr -dc '0-9')
  fi
  if [[ -z "$system_free" ]]; then
    echo "Could not measure the free space on the system drive ($system_path); going on." >&2
    echo 'Make sure at least 5 GB is free there before the update.' >&2
  elif ((system_free < least_free)); then
    echo "The system drive has only $((system_free / 1024)) GB free. The Linux update and the packages" >&2
    echo 'need at least 5 GB there (your apps and files go on the apps drive and the media drive instead).' >&2
    echo "Free some space (for example: $clean_hint), then run  sudo bash install.sh  again." >&2
    exit 1
  fi
}
# Installs these packages with this Linux's package manager.
install_packages() {
  # Check the complete set before changing anything.
  if [[ "$family" == debian ]]; then
    retrying apt-get "${apt_wait[@]}" install -y --no-install-recommends -- "$@"
  elif [[ "$family" == fedora || "$family" == rhel ]]; then
    # (dnf5 takes no "--" before the names; these are fixed package names.)
    retrying dnf install -y --setopt=install_weak_deps=False "$@"
  elif [[ "$family" == suse ]]; then
    zypper_run install --no-recommends "$@"
  elif [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
    echo "This release needs packages this system does not have yet ($*). On Arch they come only with a full Linux update, which a NekoServer upgrade from the dashboard does not do. Run  sudo bash install.sh  in a terminal: it updates the system first." >&2
    exit 4
  else
    pacman -Si -- "$@" >/dev/null
    retrying pacman -S --needed --noconfirm --noprogressbar -- "$@"
  fi
}
# An older NekoServer could leave a second definition of Docker's or Tailscale's
# repository, which stops apt from working at all: removed before apt first runs.
repair_sources() {
  if [[ "$family" == debian ]] && command -v python3 >/dev/null; then
    python3 "$ROOT/host.py" repair
  fi
}
# The command that checks this computer (readiness_page.py), in `check`, with what is known
# here of this Linux: where its packages go, the room they need, and the small tools it
# lacks. It changes nothing, so Python leaves no compiled files behind either (-B).
prepare_check() {
  local action=$1
  find_missing_packages
  check=(python3 -B "$ROOT/readiness_page.py" "$action"
    --packages-at "$system_path" --least-free "$least_free" --clean-hint "$clean_hint" --missing "${packages[*]}")
}
# The check is written in Python. Where Python is missing, installing it is the one change
# made before the check, and only after a yes.
ask_for_python() {
  local answer='' question='Install Python now?'
  if ! command -v python3 >/dev/null; then
    echo 'Setup first checks whether this computer is ready and shows you what it found. For that it needs Python 3, which this Linux does not have yet.'
  elif python_new_enough; then
    echo 'Setup first checks whether this computer is ready and shows you what it found. For that it needs Python 3, and parts of the Python here do not work until your Linux is brought up to date.'
    question='Bring your Linux up to date now?'
  elif [[ "$family" == arch ]]; then
    echo 'Setup first checks whether this computer is ready and shows you what it found. For that it needs a newer Python than the one this Linux has.'
  else
    python_too_old
  fi
  if [[ "$family" == arch ]]; then
    echo "On Arch-based Linux, installing Python means that all of your Linux's own programs are brought up to date first."
  fi
  echo 'Nothing else is changed before the check.'
  while ! "$unattended" && [[ "$answer" != yes && "$answer" != y ]]; do
    # (Nobody there for an hour, or no terminal to answer in: no.)
    read -r -t 3600 -p "$question Type yes or no, then press Enter: " answer || answer=no
    if [[ "$answer" == no || "$answer" == n ]]; then
      echo
      ((${#added[@]})) || echo 'Nothing on this computer has been changed.'
      echo 'Setup stopped. Run  sudo bash install.sh  when you are ready.'
      exit 0
    fi
  done
  check_room
  install_python
}
# Installs Python, or makes the one that is there work, with whatever that needs.
install_python() {
  if [[ "$family" == suse ]] && command -v python3 >/dev/null; then
    update_suse_python
  elif [[ "$family" == arch ]]; then
    update_arch
    install_packages python
  else
    refresh_lists
    install_packages python3
  fi
  if ! python_new_enough; then
    python_too_old
  fi
}
# Nothing has pacman's lock open: libalpm, which pacman and the graphical updaters use,
# keeps it open while it works, so a lock no program has open was left by a pacman that
# was cut off (killed, or the PC lost power) and nothing would ever remove it.
pacman_lock_abandoned() {
  command -v find >/dev/null && [[ -z "$(find /proc/[0-9]*/fd -lname "$pacman_lock" -print -quit 2>/dev/null)" ]]
}
# Arch supports only full upgrades: refresh and upgrade everything first, so the
# apps and their dependencies install at their current versions and match each
# other.
update_arch() {
  # pacman's lock is there while another pacman (an updater, say) works: wait for
  # it. One older than this boot was left by an update cut off before the last
  # restart, which nothing can still be running: removed, and -Syu finishes it.
  local pacman_lock=/var/lib/pacman/db.lck boot_time='' waited=0 key value
  while read -r key value _; do
    if [[ "$key" == btime ]]; then boot_time=$value; fi
  done </proc/stat
  if [[ -e "$pacman_lock" && -n "$boot_time" ]] && (($(stat -c %Y "$pacman_lock") < boot_time)); then
    rm -f -- "$pacman_lock"
    echo "pacman's lock was left by an update cut off before the last restart: removed. The update below finishes that one."
  fi
  while [[ -e "$pacman_lock" ]] && ((waited < 600)); do
    if pacman_lock_abandoned; then
      rm -f -- "$pacman_lock"
      echo "pacman's lock was left by a pacman that was cut off (no program has it open): removed. The update below finishes that one."
      break
    fi
    ((waited)) || echo 'Another package installation is running; waiting for it to finish (up to 10 minutes)...'
    sleep 5
    waited=$((waited + 5))
  done
  if [[ -e "$pacman_lock" ]]; then
    echo "pacman is still locked ($pacman_lock) after 10 minutes: another installation is running." >&2
    echo 'Let it finish, then run  sudo bash install.sh  again. If nothing is installing, the lock is left' >&2
    echo "from one that was cut off: remove it (sudo rm $pacman_lock), run  sudo pacman -Syu, then setup again." >&2
    exit 1
  fi
  echo 'Updating the system first (pacman -Syu). This can take a while.'
  if pacman -Q archlinux-keyring >/dev/null 2>&1; then
    # Arch's recommended order: a current keyring before the upgrade it signs.
    retrying pacman -Sy --needed --noconfirm --noprogressbar archlinux-keyring
  fi
  retrying pacman -Syu --noconfirm --noprogressbar
  if [[ ! -d "/usr/lib/modules/$(uname -r)" ]]; then
    echo
    echo 'A new Linux kernel was installed by the update.'
    echo 'Restart this server now (sudo reboot), then run  sudo bash install.sh  again.'
    echo 'The system packages were updated; nothing of NekoServer was set up yet. It starts from here next time.'
    exit 3
  fi
}
# Why a step before the wizard stopped setup (the apps' packages: a site that could not
# be reached, say). host.py writes it to this file; on the way out it is shown in the
# setup window as well, on a PC with a desktop: the window of the check, which waits for
# these steps, or a new one. Never for an upgrade or an add from the dashboard
# (NEKOSERVER_KEEP_SYSTEM): nobody is at the PC, and that page says what happened.
stop_note=''
show_stop_note() {
  local code=$?
  if ((code != 0)) && [[ -s "$stop_note" && -z "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
    python3 "$ROOT/setup_gui.py" stopped "$stop_note" || true
  fi
  rm -f -- "$stop_note"
}
# The release's ready-made runtime put in this folder (native_runtime.py); its exit code
# is kept, 2 when it could not be downloaded.
take_release_build() {
  taken=0
  python3 "$ROOT/native_runtime.py" take-release-build || taken=$?
  return "$taken"
}
# The build tools could not be installed; host.py said why. When they were needed only
# because the ready-made runtime could not be downloaded (a short network problem, say),
# the next run downloads it again: said last, so an upgrade from the dashboard is not
# taken as refused until a run in a terminal (Arch's new packages, which the update night
# never tries again). Otherwise host.py's own reason stays last, and Ctrl+C ends quietly.
no_build_tools() {
  local code=$?
  if [[ "$taken" == 2 && "$code" != 130 ]]; then
    echo "The release's ready-made background program could not be downloaded, and the tools to build it could not be installed (above). The next run tries the download again." >&2
  fi
  exit "$code"
}
# Where the system update downloads packages; its disk is checked before updating.
system_path=/var/cache/pacman
[[ -d "$system_path" ]] || system_path=/
# No options: the guided setup wizard. It installs, so it needs the same checks as --apply.
if (($# == 0)); then
  set -- --wizard
fi
apply=false
readonly_mode=false
recover=false
finish=false
full=false
look=false
guided=false
help=false
previous=''
for arg in "$@"; do
  case "$arg" in
    --apply) apply=true ;;
    --wizard)
      apply=true
      full=true
      guided=true
      ;;
    --recover)
      apply=true
      recover=true
      ;;
    --finish-update)
      apply=true
      finish=true
      ;;
    --readiness)
      apply=true
      look=true
      ;;
    --check | --dry-run) readonly_mode=true ;;
    --help | -h)
      readonly_mode=true
      help=true
      ;;
    *) ;; # the other arguments go to installer.py as they are
  esac
  [[ "$previous" == --profile && "$arg" == full ]] && full=true
  [[ "$arg" == --profile=full ]] && full=true
  previous="$arg"
done
if "$apply" && "$readonly_mode"; then
  echo 'Use --apply separately from --check, --dry-run, or --help.' >&2
  exit 2
fi
# The person has seen the check and said yes (readiness_page.py starts this script again
# with it). Not handed on: only this run was agreed to.
agreed=false
if [[ -n "${NEKOSERVER_AGREED:-}" ]]; then
  agreed=true
  unset NEKOSERVER_AGREED
fi
# A run that names what to do (--apply) with nobody at a terminal is not asked.
unattended=false
if ! "$guided" && [[ ! -t 0 ]]; then
  unattended=true
fi
# The processor first, for --check too, so --check never calls a configuration valid on
# a board that setup itself would refuse.
machine=$(uname -m)
if ! "$help" && [[ "$machine" != x86_64 ]]; then
  # What kind of computer that is, in words (i686 is an older 32-bit PC, not an ARM board).
  case "$machine" in
    arm* | aarch64) kind=' (a Raspberry Pi or another ARM board, say)' ;;
    i?86) kind=', a 32-bit PC' ;;
    *) kind='' ;;
  esac
  echo "NekoServer runs on 64-bit Intel or AMD PCs (x86_64); this one is $machine$kind." >&2
  exit 1
fi

if "$apply"; then
  # doas (used instead of sudo on some PCs) names the account that started it in
  # DOAS_USER; setup reads SUDO_USER to know whose account the server is for.
  if [[ -n "${DOAS_USER:-}" && -z "${SUDO_USER:-}" ]]; then
    export SUDO_USER="$DOAS_USER"
  fi
  if ((EUID != 0)); then
    if command -v sudo >/dev/null; then
      echo 'Run it with sudo:  sudo bash install.sh' >&2
    elif command -v doas >/dev/null; then
      echo 'Run it with doas:  doas bash install.sh' >&2
    else
      # Debian set up with a root password has no sudo at first.
      echo 'Setup needs administrator rights, and this server has no sudo yet. Become root with  su -  (it asks for the root password), then either:' >&2
      if command -v apt-get >/dev/null; then
        echo "  install sudo:  apt install sudo  and  usermod -aG sudo $(id -un)  then log out, log in again and run  sudo bash install.sh  here, or" >&2
      else
        # (apt is Debian's: Arch, say, installs sudo with pacman and lets the wheel group use it.)
        echo "  install sudo with your Linux's package manager and let your account use it, then log out, log in again and run  sudo bash install.sh  here, or" >&2
      fi
      echo "  run it as root with your account named:  cd $ROOT && SUDO_USER=$(id -un) bash install.sh" >&2
    fi
    exit 1
  fi
  if ! "$look" && ! "$agreed" && [[ -z "${SUDO_USER:-}" || "$SUDO_USER" == root ]] && [[ ! -e "$ROOT/my-config.json" ]]; then
    # Started as root, not with sudo from someone's account: setup cannot tell whose
    # account the server is for (the apps' files, the shared folder, the build).
    echo 'Started as root, not with sudo from your own account. To set the server up for your account, stop now (Ctrl+C) and run  SUDO_USER=<your account name> bash install.sh  instead (or  sudo bash install.sh  from your account).'
    if [[ -t 0 ]]; then
      # A moment to read it and stop, before the package lists scroll it away.
      # (Without a terminal nobody is there to read it: no wait.)
      echo 'Going on in 10 seconds...'
      sleep 10
    fi
  fi
  # One setup at a time, held until setup ends (the installer inherits it). A second
  # one stops here, before it touches packages, their records or any service. (A look
  # alone takes no lock: it changes nothing, and can be taken while setup runs.)
  if ! "$look"; then
    exec 9>>/run/nekoserver-setup.lock
    if ! flock -n 9; then
      echo 'Another NekoServer setup is running. Let it finish, then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
  fi
  # Never use a package manager on an unsupported distribution, and never a partial
  # upgrade on Arch.
  if [[ ! -r /etc/os-release ]]; then
    echo 'Cannot tell which Linux this is: /etc/os-release is missing or unreadable.' >&2
    exit 1
  fi
  . /etc/os-release
  distro=" ${ID:-} ${ID_LIKE:-} "
  # Image-based systems (Fedora Silverblue and Kinoite, SteamOS) name their family but
  # keep the system files read-only: the package manager would fail halfway through.
  # Checked before the family: one may come without its package manager (no dnf, say).
  usr_options=$(findmnt -n -o OPTIONS --target /usr 2>/dev/null || true)
  if [[ -e /run/ostree-booted || ",$usr_options," == *,ro,* ]]; then
    echo "${PRETTY_NAME:-This system} keeps its system files read-only (an image-based system), so" >&2
    echo 'NekoServer cannot install the packages it needs. Install it on Arch Linux, Debian, Ubuntu,' >&2
    echo 'Fedora Workstation or Server, or openSUSE Leap or Tumbleweed instead.' >&2
    exit 1
  fi
  if [[ "$distro" == *' arch '* || "$distro" == *' nyarch '* ]] && command -v pacman >/dev/null; then
    family=arch
    clean_hint='sudo pacman -Sc'
  elif [[ "$distro" == *' debian '* || "$distro" == *' ubuntu '* ]] && command -v apt-get >/dev/null; then
    family=debian
    clean_hint='sudo apt-get clean'
    system_path=/var/cache/apt
    [[ -d "$system_path" ]] || system_path=/
    export DEBIAN_FRONTEND=noninteractive
    # Ubuntu's needrestart could restart running services (a Docker someone already
    # runs) after an install; apt waits for automatic security updates to finish;
    # a settings file you edited is kept rather than asked about on the terminal.
    export NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l
    apt_wait=(-o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confold)
    # Python 3.11 comes with Debian 12 and Ubuntu 24.04; an older release can't get it
    # from its own packages, so say so before anything is installed.
    # (Debian testing has no VERSION_ID: not judged here; the Python check below still runs.)
    release="${VERSION_ID:-}"
    if [[ "$release" =~ ^[0-9]+ ]] && { [[ "${ID:-}" == debian && "${release%%.*}" -lt 12 ]] || [[ "${ID:-}" == ubuntu && "${release%%.*}" -lt 24 ]]; }; then
      echo "NekoServer needs Debian 12 or newer, or Ubuntu 24.04 or newer; this is ${PRETTY_NAME:-$ID $release}." >&2
      echo 'Upgrade the system first (or install a newer release), then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
  elif [[ "${ID:-}" == fedora ]] && command -v dnf >/dev/null; then
    # Fedora itself (Workstation, Server, spins). RHEL and its rebuilds name fedora in
    # ID_LIKE but have other repositories: the next branch.
    family=fedora
    clean_hint='sudo dnf clean all'
    system_path=/var/cache/libdnf5
    [[ -d "$system_path" ]] || system_path=/
    # Docker and Tailscale package the Fedora releases still supported (two at a time).
    release="${VERSION_ID:-}"
    if [[ "$release" =~ ^[0-9]+$ ]] && ((release < 42)); then
      echo "NekoServer needs Fedora 42 or newer; this is ${PRETTY_NAME:-Fedora $release}." >&2
      echo 'Upgrade the system first (sudo dnf system-upgrade), then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
  elif [[ "$distro" == *' rhel '* ]] && command -v dnf >/dev/null && ! { [[ "$distro" == *' fedora '* && " rhel rocky almalinux centos " != *" ${ID:-} "* && "${VERSION_ID%%.*}" =~ ^[0-9]+$ ]] && ((${VERSION_ID%%.*} >= 30)); }; then
    # (A Fedora derivative that also names rhel, version 30 and up, is not RHEL: below.)
    # RHEL and its rebuilds (Rocky Linux, AlmaLinux, CentOS Stream), which all name rhel
    # in ID or ID_LIKE: Docker's and Tailscale's packages for them, Caddy from EPEL.
    family=rhel
    clean_hint='sudo dnf clean all'
    system_path=/var/cache/dnf
    [[ -d "$system_path" ]] || system_path=/
    # Version 10 brings Python 3.12; version 9's Python 3.9 is older than NekoServer needs.
    release="${VERSION_ID%%.*}"
    if [[ "$release" =~ ^[0-9]+$ ]] && ((release < 10)); then
      echo "NekoServer needs version 10 or newer of ${NAME:-this system}; this is ${PRETTY_NAME:-$ID ${VERSION_ID:-}}." >&2
      echo 'Version 9 comes with Python 3.9, older than NekoServer needs: install version 10, then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
  elif [[ "$distro" == *' opensuse'*' '* ]] && command -v zypper >/dev/null; then
    # openSUSE Leap, Tumbleweed and Slowroll (and systems naming opensuse in ID_LIKE).
    # SLES names only suse, and has other repositories and a subscription: not covered.
    family=suse
    clean_hint='sudo zypper clean'
    system_path=/var/cache/zypp
    [[ -d "$system_path" ]] || system_path=/
    # Leap 15 comes with Python 3.6; Leap 16 brings 3.13. (Tumbleweed's VERSION_ID is a date.)
    release="${VERSION_ID%%.*}"
    if [[ "${ID:-}" == opensuse-leap && "$release" =~ ^[0-9]+$ ]] && ((release < 16)); then
      echo "NekoServer needs openSUSE Leap 16 or newer; this is ${PRETTY_NAME:-Leap ${VERSION_ID:-}}." >&2
      echo 'Leap 15 comes with Python 3.6, older than NekoServer needs: upgrade to Leap 16, then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
  else
    echo 'Automatic setup supports Arch Linux / Nyarch (with pacman), Debian / Ubuntu (with apt), Fedora and RHEL / Rocky / AlmaLinux (with dnf), and openSUSE (with zypper).' >&2
    exit 1
  fi
  if ! command -v systemctl >/dev/null; then
    echo 'NekoServer needs a Linux that starts with systemd, and this one does not (no systemctl).' >&2
    echo 'Under WSL, turn systemd on in /etc/wsl.conf ([boot] systemd=true), restart WSL, then run  sudo bash install.sh  again.' >&2
    exit 1
  fi
  if "$look"; then
    # Only the check of this computer (--readiness): it says what it found and ends here.
    if ! python_new_enough; then
      echo 'To show you what it found, setup first needs Python 3.11 or newer, which this Linux does not have yet. Nothing on this computer has been changed. Run  sudo bash install.sh : it asks before it installs Python, then shows you the check.' >&2
      exit 1
    fi
    prepare_check show
    "${check[@]}"
    exit
  fi
  if [[ "$family" == debian && -e /run/reboot-required ]]; then
    # A system update is only finished after a restart; change no service before it. It can
    # be one setup itself installed on an earlier run (capabilities.py RESTART_FIRST).
    echo 'NekoServer setup cannot run on this server yet.' >&2
    echo 'A restart is needed first. A Linux update, which can be one setup itself has just installed, changed parts of Linux that only take effect after a restart, and setup cannot continue safely before then. Restart this server (sudo reboot), then run  sudo bash install.sh  again: setup carries on where it stopped.' >&2
    exit 3
  fi
  if "$finish"; then
    # Only an unfinished monthly update, finished by this release: its runtime is built
    # (when needed) and its resume run; no system update, package or other step.
    if [[ ! -e /etc/nekoserver-backups/maintenance-resume.json ]]; then
      echo 'No app update is waiting to be finished. Run  sudo bash install.sh  as usual.'
      exit 0
    fi
    repair_sources
    if python3 "$ROOT/native_runtime.py" needs-build && ! take_release_build; then
      echo "Building this release's background program to finish the app update that stopped half way (needs the internet)."
      python3 "$ROOT/host.py" toolchain || no_build_tools
      NEKOSERVER_BUILD_AS_ROOT=1 python3 "$ROOT/runtime/build.py"
    fi
    # (set -e ends the script with its failure; the one setup start stays at the end.)
    python3 "$ROOT/installer.py" --finish-update
    exit 0
  fi
  # A drive move at work (or cut off) runs setup itself, with NEKOSERVER_KEEP_SYSTEM; a
  # setup started by hand meanwhile could start apps on a drive half switched.
  if [[ -e /etc/nekoserver-backups/migrate.json && -z "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
    echo "A drive move stopped half way (/etc/nekoserver-backups/migrate.json). Finish it with  sudo python3 migrate.py resume  (it runs setup itself)." >&2
    exit 1
  fi
  # The same for a NekoServer upgrade at work (runtime/src/shared.json recovery.upgrade
  # and operation_lock): it runs setup itself, with NEKOSERVER_KEEP_SYSTEM, and holds the
  # operation lock from start to end (so does the service that puts a cut-off one right
  # at boot). A setup started by hand meanwhile would take the setup lock from the
  # upgrade's own run, so it could neither set up the new release nor put the old one back.
  # A record with nothing at work is one the upgrade left to you (its way back did not
  # pass: it says to run setup), or whose resume could not start (a drive missing): setup
  # by hand is the way on, and closes the record once the server passes its check
  # (upgrade.settle_after_setup), so it must not stop here.
  if ! "$recover" && [[ -e /etc/nekoserver-backups/upgrade.json && -z "${NEKOSERVER_KEEP_SYSTEM:-}" ]] &&
    ! flock -n /run/nekoserver-operation.lock true; then
    echo 'A NekoServer upgrade is running (the Updates page of the dashboard shows how far it is). Let it finish, then run  sudo bash install.sh  again.' >&2
    exit 1
  fi
  if ! "$recover" && [[ -e /etc/nekoserver-backups/maintenance-resume.json ]]; then
    # An unfinished monthly update is finished first (by the release that started it,
    # or by this one with --finish-update); stop before the system update or any
    # NekoServer file is replaced.
    if ! command -v python3 >/dev/null; then
      echo 'A monthly update did not finish. Run  sudo systemctl start nekoserver-maintenance-resume.service  first, then run  sudo bash install.sh  again.' >&2
      exit 1
    fi
    if ! NEKO_ROOT="$ROOT" python3 -I -c 'import os, sys; sys.path.insert(0, os.environ["NEKO_ROOT"]); import neko_common; m = neko_common.pending_maintenance(); m and sys.exit(m)'; then
      exit 1
    fi
  fi
  # Is this folder the newest release? A folder never brought up to date holds the
  # release it was downloaded as, and setup then finds no update to offer
  # (release_folder.py). Asked at a terminal only: never in a dashboard upgrade
  # (NEKOSERVER_KEEP_SYSTEM), nor again after the folder was just updated.
  if ! "$recover" && ! "$finish" && [[ -t 0 && -z "${NEKOSERVER_KEEP_SYSTEM:-}${NEKOSERVER_RELEASE_CHECKED:-}" ]] &&
    python_new_enough; then
    code=0
    python3 "$ROOT/release_folder.py" || code=$?
    if ((code == 10)); then
      NEKOSERVER_RELEASE_CHECKED=1 exec bash "$ROOT/install.sh" "$@"
    fi
    # Nobody answered for an hour: setup stops rather than wait another hour at its next question.
    if ((code == 11)); then
      exit 0
    fi
  fi
  # Never an older release over a newer one the dashboard or an update night installed
  # (release_folder.py server-newer). Not while an upgrade's record is open: setup by hand
  # is then the way on or back, from whichever release the record says. A Python older
  # than 3.11 cannot run it, and no NekoServer runs there yet: setup installs a newer one.
  if ! "$recover" && [[ -z "${NEKOSERVER_KEEP_SYSTEM:-}" && ! -e /etc/nekoserver-backups/upgrade.json ]] &&
    python_new_enough &&
    ! python3 "$ROOT/release_folder.py" server-newer; then
    exit 1
  fi
  if ! "$recover" && ! "$agreed" && [[ -z "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
    # Nothing on this computer has been changed up to here. The person sees what the check
    # found and what setup is about to change, and after their yes this script starts
    # again with NEKOSERVER_AGREED (readiness_page.py). Never asked in a run from the
    # dashboard (NEKOSERVER_KEEP_SYSTEM): nobody is at the PC, and it updates no system.
    added=()
    while ! python_ready; do
      ask_for_python
      added=(--python-added)
    done
    prepare_check ask
    if "$unattended"; then
      check+=(--unattended)
    fi
    exec "${check[@]}" "${added[@]}" -- "$@"
  fi
  if ! "$recover"; then
    if "$agreed"; then
      # What stops setup, looked at once more right before the first change: a container
      # started or a disk filled since the check, say.
      prepare_check stops
      "${check[@]}" -- "$@" || exit 1
    fi
    check_room
    if python_new_enough; then
      # What setup cannot run without (an older systemd, a pending restart, SELinux
      # enforcing outside Fedora, RHEL and openSUSE), said before the system update when Python is already here; with
      # no Python yet, it is said as soon as it is installed (below).
      python3 "$ROOT/capabilities.py" preflight || exit 1
    fi
    repair_sources
    if [[ "$family" != arch ]]; then
      # Install just what is needed. A run from the dashboard (an upgrade, a drive change,
      # an app added) refreshes the lists only when a package is missing (below): most need
      # none, and after a power cut during a move the apps are off until this run ends.
      # (Before the apps' packages, host.py or the package manager refreshes them itself.)
      [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]] || refresh_lists
    elif [[ -n "${NEKOSERVER_KEEP_SYSTEM:-}" ]]; then
      # An upgrade of NekoServer started from the dashboard (upgrade.py) leaves the
      # system alone: Arch updates only as a whole, and that is a system update of its
      # own, which you start yourself. A missing package then stops setup (below).
      echo 'Leaving the system packages as they are (a NekoServer upgrade from the dashboard).'
    else
      update_arch
    fi
  fi
  find_missing_packages
  if ((${#packages[@]})); then
    [[ -z "${NEKOSERVER_KEEP_SYSTEM:-}" ]] || refresh_lists
    printf 'Checking repository availability for missing prerequisites: %s\n' "${packages[*]}"
    install_packages "${packages[@]}"
  fi
  for entry in "${prerequisites[@]}"; do
    for command_name in ${entry#*:}; do
      if ! command -v "$command_name" >/dev/null; then
        echo "Prerequisite still missing: $command_name. Repair package ${entry%%:*} before retrying." >&2
        exit 1
      fi
    done
  done
fi
if ! command -v python3 >/dev/null; then
  echo 'Python 3.11+ is missing. Running  sudo bash install.sh  installs it' >&2
  echo 'Read-only check/dry-run modes never install packages.' >&2
  exit 1
fi
if "$apply" && [[ "$family" == suse ]] && ! python_parts_load 2>/dev/null; then
  update_suse_python
fi
if ! python_new_enough; then
  python_too_old
fi
if "$apply" && ! "$recover"; then
  # What setup cannot run without (an older systemd, a restart an update is waiting
  # for, SELinux enforcing outside Fedora, RHEL and openSUSE): said now, before minutes of installing and building.
  python3 "$ROOT/capabilities.py" preflight || exit 1
fi
if "$apply" && "$full"; then
  # Every system package the apps need that is not inside their containers (host.py
  # APP_PACKAGES), installed up front so a missing one stops the setup before it
  # starts. Installing does not start Docker; its setup step does that on the SSD.
  stop_note=$(mktemp)
  export NEKOSERVER_STOP_NOTE="$stop_note"
  trap show_stop_note EXIT
  python3 "$ROOT/host.py" bootstrap
fi
# Recovery needs no runtime: its menu and every restore in it are Python, so it opens
# without the internet or Rust (on a reinstalled PC, say). Setup run afterwards builds it.
# The release build's runtime is downloaded when it matches this folder's sources
# exactly (native_runtime.take_release_build); otherwise it is compiled here.
if "$apply" && ! "$recover" && python3 "$ROOT/native_runtime.py" needs-build &&
  ! take_release_build; then
  # NekoServer's own background program (the Rust runtime) is built here, on this PC,
  # the first time and after each update: git keeps its sources, not the binary.
  echo "Building NekoServer's background program for this server."
  echo 'Setup installs the build tools it needs, then compiles the program. This can take several minutes and needs internet access.'
  python3 "$ROOT/host.py" toolchain || no_build_tools
  builder=''
  if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]] && [[ "$(stat -c %U "$ROOT")" == "$SUDO_USER" ]]; then
    # The release folder is the person's own: built as them, with their cargo cache.
    builder=$SUDO_USER
  fi
  if [[ -n "$builder" ]]; then
    # What an earlier build left as root (a build.py run with sudo, say) would stop
    # the person's own build: handed to them first.
    for left in "$ROOT/runtime/target" "$ROOT/runtime/bin" "$ROOT/runtime/build.json"; do
      [[ -e "$left" && "$(stat -c %U "$left")" != "$builder" ]] && chown -R "$builder" "$left"
    done
    runuser -u "$builder" -- env HOME="$(getent passwd "$builder" | cut -d: -f6)" python3 "$ROOT/runtime/build.py"
  else
    NEKOSERVER_BUILD_AS_ROOT=1 python3 "$ROOT/runtime/build.py"
  fi
fi
if "$apply" && ! "$recover"; then
  # Once more after the packages and the build, before setup's first page: an
  # automatic update (Ubuntu's unattended upgrades) may have installed a new kernel
  # in those minutes and be waiting for a restart.
  python3 "$ROOT/capabilities.py" preflight || exit 1
fi
if [[ -n "$stop_note" ]]; then
  # Setup itself starts now: its own window says the rest.
  trap - EXIT
  rm -f -- "$stop_note"
  unset NEKOSERVER_STOP_NOTE
fi
exec python3 "$ROOT/installer.py" "$@"
