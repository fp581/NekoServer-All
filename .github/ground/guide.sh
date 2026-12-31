#!/bin/bash
# The blocks of the design's 5.1, word by word, as an ordinary user with sudo, on a system
# that has its own package of restic only. "typed" gives the password to restic's question.
set -uo pipefail
if command -v apt-get >/dev/null; then
  apt-get update -qq; apt-get install -yqq sudo util-linux python3 >/dev/null; install='apt install -y restic'
elif command -v dnf >/dev/null; then
  dnf install -yq sudo util-linux python3 findutils >/dev/null; install='dnf install -y restic'
else
  pacman -Sy --noconfirm sudo python >/dev/null; install='pacman -S --noconfirm restic'
fi
useradd -m helper; echo 'helper ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/helper
cat >/tmp/typed.sh <<'IN'
say() { echo "RESULT $*"; }
step() { local name=$1 out code; shift; out=$(timeout 90 "$@" 2>&1) && code=0 || code=$?; say "$name: exit $code: $(tail -n 3 <<<"$out" | tr '\n\r' '  ' | cut -c1-300)"; }
IN
cat >/tmp/helper.sh <<'IN'
. /tmp/typed.sh
export USER=helper
for drive in "$GOOD" "$DAMAGED"; do
  echo "== $drive"
  cd ~ && rm -rf ~/repaired; sudo rm -rf ~/restored ~/cloud
  lsblk -o NAME,SIZE,FSTYPE,LABEL | grep -i loop
  sudo mkdir -p /mnt/backup
  step 'mount -o ro' sudo mount -o ro "$drive" /mnt/backup
  step 'as written: cd and ls' sh -c 'cd /mnt/backup/nekoserver-encrypted && ls'
  T=/mnt/backup/nekoserver-encrypted
  for word in password sheet; do
    step "snapshots with the $word" sh -c 'sudo restic -r "$1" --no-lock snapshots <"$2"' _ "$T/files" "/words/$word"
    step "settings with the $word" sh -c 'sudo restic -r "$1" --no-lock snapshots <"$2"' _ "$T/settings" "/words/$word"
  done
  step 'snapshots, typed at the terminal' python3 /tmp/terminal.py "$(cat /words/password)" /usr/bin/sudo restic -r "$T/files" --no-lock snapshots
  step 'restore latest photos' sh -c 'sudo restic -r "$1" --no-lock restore latest --tag kind=photos --target /home/$USER/restored </words/password' _ "$T/files"
  sudo chown -R "$USER": /home/$USER/restored
  step 'photos identical' sh -c 'cd ~/restored && sha256sum --quiet -c /words/photos.sha256 && echo all identical'
  step 'one folder' sh -c 'sudo restic -r "$1" --no-lock restore latest --tag kind=nextcloud-files --include /alice/files/Taxes --target ~/cloud </words/sheet && sudo chown -R helper: ~/cloud && cd ~/cloud && sha256sum --quiet -c /words/cloud.sha256 && echo all identical' _ "$T/files"
  if [ "$drive" = "$DAMAGED" ]; then
    mkdir ~/repaired && cd ~/repaired
    for part in data index snapshots; do ln -s "$T/files/$part"; done
    step 'step 5 as written: cp' sh -c "cp -r $T/spare-keys/files/* ."
    step 'step 5 with sudo: cp' sudo cp -r "$T/spare-keys/files/." .
    for word in password sheet; do step "step 5: snapshots with the $word" sh -c 'sudo restic -r ~/repaired --no-lock snapshots </words/$1' _ "$word"; done
    step 'step 5: restore' sh -c 'sudo restic -r ~/repaired --no-lock restore latest --tag kind=photos --target /home/$USER/restored </words/sheet; sudo chown -R helper: ~/restored; cd ~/restored && sha256sum --quiet -c /words/photos.sha256 && echo all identical'
  fi
  cd ~ && step 'umount' sudo umount /mnt/backup
done
IN
cat >/tmp/terminal.py <<'IN'
import os, pty, sys
child, terminal = pty.fork()
if child == 0:
    os.execv(sys.argv[2], sys.argv[2:])
said, answered = b'', 0
while True:
    try:
        part = os.read(terminal, 4096)
    except OSError:
        break
    if not part:
        break
    said += part
    if said.count(b'enter password') > answered:
        os.write(terminal, sys.argv[1].encode() + b'\n')
        answered += 1
sys.stdout.write(said.decode(errors='replace'))
sys.exit(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
IN
. /tmp/typed.sh
. /etc/os-release
step "$PRETTY_NAME: $install" $install
say "$PRETTY_NAME has $(restic version)"
chmod 755 /tmp/*.sh /tmp/terminal.py
sudo -u helper --preserve-env=GOOD,DAMAGED -H bash /tmp/helper.sh
