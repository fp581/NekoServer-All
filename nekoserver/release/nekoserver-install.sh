#!/usr/bin/env bash
# Installs NekoServer @RELEASE@. Run it in a terminal, from your own account:
#
#   bash nekoserver-install.sh
#
# What it does, in this order:
#   1. Checks that NekoServer supports this computer and that no other release runs on it.
#   2. Asks for your password (sudo): setup needs administrator rights.
#   3. Downloads the files of NekoServer @RELEASE@ from its release page on GitHub.
#   4. Compares their checksum with the one written below, and stops when it differs.
#   5. Unpacks them into /opt/nekoserver/@RELEASE@ and starts setup (install.sh) there.
# Setup then checks the computer, shows what it is about to change and waits for your yes.
set -euo pipefail

readonly RELEASE='@RELEASE@'
readonly ARCHIVE_SHA256='@ARCHIVE_SHA256@'
readonly RELEASES_PAGE='https://github.com/fp581/NekoServer-All/releases'
readonly ARCHIVE_URL="$RELEASES_PAGE/download/v$RELEASE/nekoserver-$RELEASE.tar.gz"
readonly FOLDER="/opt/nekoserver/$RELEASE"
readonly OS_RELEASE=/etc/os-release
readonly SERVICES=/etc/systemd/system

# Where the download and the unpacked files are until they are complete (fetch_release).
download_folder=''
unpack_folder=''

stop() {
  local reason=$1
  printf '%s\n' "$reason" >&2
  exit 1
}

clean_up() {
  rm -rf -- "$download_folder" "$unpack_folder"
}

# The oldest version of each Linux that NekoServer runs on (0: any).
oldest_version() {
  local linux=$1
  case "$linux" in
    debian) echo 12 ;;
    ubuntu) echo 24 ;;
    fedora) echo 42 ;;
    rhel | rocky | almalinux | centos) echo 10 ;;
    opensuse-leap) echo 16 ;;
    *) echo 0 ;;
  esac
}

check_computer() {
  local machine linux related version name oldest
  machine=$(uname -m)
  [[ "$machine" == x86_64 ]] ||
    stop "NekoServer needs a 64-bit Intel or AMD computer (x86_64). This one is $machine. Nothing was changed."
  [[ -r "$OS_RELEASE" ]] ||
    stop "NekoServer runs on Linux, and this computer does not say which Linux it has ($OS_RELEASE is missing). Nothing was changed."
  # One line each, read in a shell of its own, so that nothing else in that file counts here.
  {
    read -r linux
    read -r related
    read -r version
    read -r name
  } < <(
    . "$OS_RELEASE"
    printf '%s\n' "${ID:-}" "${ID_LIKE:-}" "${VERSION_ID:-}" "${PRETTY_NAME:-${NAME:-this Linux}}"
  )
  case " $linux $related " in
    " fedora "* | *' arch '* | *' nyarch '* | *' debian '* | *' ubuntu '* | *' rhel '* | *' opensuse'*) ;;
    *) stop "NekoServer does not support $name. It runs on Debian, Ubuntu, Arch, Fedora, RHEL and openSUSE, and on systems based on them. Nothing was changed." ;;
  esac
  oldest=$(oldest_version "$linux")
  version=${version%%.*}
  if [[ "$version" =~ ^[0-9]+$ ]] && ((version < oldest)); then
    stop "$name is too old for NekoServer, which needs version $oldest or newer. Upgrade your Linux first. Nothing was changed."
  fi
}

# The release most of NekoServer's services on this computer run from; nothing when it has none.
running_release() {
  local release=''
  read -r _ release < <(
    grep -HosE '/v[0-9]+\.[0-9]+\.[0-9]+[^/]*/' "$SERVICES"/nekoserver-*.service |
      sort -u | cut -d : -f 2 | tr -d /v | sort | uniq -c | sort -rn
  ) || true
  echo "$release"
}

check_no_other_release() {
  local running
  running=$(running_release)
  [[ -z "$running" || "$running" == "$RELEASE" ]] ||
    stop "This server already runs NekoServer $running, and this file installs $RELEASE. Nothing was changed.
To update, open the dashboard: Updates, then NekoServer upgrade.
To run setup again, use the folder you installed NekoServer from, or the nekoserver-install.sh of $running if its page has one: $RELEASES_PAGE/tag/v$running"
}

check_tools() {
  local tool
  for tool in tar gzip sha256sum; do
    command -v "$tool" >/dev/null || stop "This needs the program $tool, which this computer does not have. Install it, then try again."
  done
  command -v curl >/dev/null || command -v wget >/dev/null ||
    stop 'This needs curl or wget to download NekoServer. Install one of them, then try again.'
}

# Starts this file again with administrator rights, so that no other program of your account
# can change the download between the check and the start of setup.
become_administrator() {
  local file=$1
  if command -v sudo >/dev/null; then
    exec sudo bash "$file"
  elif command -v doas >/dev/null; then
    exec doas bash "$file"
  fi
  stop "Setup needs administrator rights, and this computer has no sudo. Type  su -  to become root, then run:
  SUDO_USER=$(id -un) bash $(readlink -f "$file")"
}

download() {
  local file=$1
  if command -v curl >/dev/null; then
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
      --connect-timeout 30 --speed-limit 1 --speed-time 60 --retry 2 --output "$file" "$ARCHIVE_URL"
  else
    wget --no-verbose --timeout=60 --tries=3 --output-document="$file" "$ARCHIVE_URL"
  fi
}

# Puts this release's files in $FOLDER, or stops and leaves nothing behind.
fetch_release() {
  local archive
  trap clean_up EXIT
  download_folder=$(mktemp -d)
  archive="$download_folder/nekoserver.tar.gz"
  echo "Downloading NekoServer $RELEASE."
  download "$archive" ||
    stop 'NekoServer could not be downloaded; the line above says why. Nothing was changed. Check the internet connection, then try again.'
  echo "$ARCHIVE_SHA256  $archive" | sha256sum --check --status ||
    stop "The download is not the file that belongs to NekoServer $RELEASE, so it was deleted and nothing was changed. It may have been cut off or altered on the way. Try again. If this message comes back, please report it: https://github.com/fp581/NekoServer-All/issues"
  mkdir -p "${FOLDER%/*}"
  unpack_folder=$(mktemp -d "$FOLDER.XXXXXX")
  tar --extract --gzip --file "$archive" --directory "$unpack_folder" --strip-components=1 --no-same-owner ||
    stop "NekoServer could not be unpacked into ${FOLDER%/*}; the lines above say why. Setup did not start."
  chmod 755 "$unpack_folder"
  mv --no-target-directory "$unpack_folder" "$FOLDER"
  clean_up
  trap - EXIT
  echo "The download is complete and its checksum is right."
}

start_setup() {
  cd "$FOLDER/nekoserver"
  echo "Starting setup. To run it again later:  sudo bash $FOLDER/nekoserver/install.sh"
  exec bash install.sh
}

main() {
  local file=$1 # empty when this was piped into a shell, not saved
  (($# == 1)) || stop 'This file takes no options. Run it with:  bash nekoserver-install.sh'
  [[ -f "$file" ]] || stop 'Save this file first, then run it with:  bash nekoserver-install.sh'
  umask 022
  check_computer
  check_no_other_release
  check_tools
  if [[ "$(id -u)" != 0 ]]; then
    echo "This installs NekoServer $RELEASE. Setup needs administrator rights, so you may be asked for your password."
    become_administrator "$file"
  fi
  # The folder is there when an earlier run checked and unpacked this release.
  [[ -d "$FOLDER" ]] || fetch_release
  start_setup
}

main "${BASH_SOURCE[0]:-}" "$@"
