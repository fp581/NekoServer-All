#!/bin/bash
# The drives the clean computers get: an ext4 one and an exFAT one, as the design lays
# them out, one ext4 drive with a damaged key file, and the checksums of the first files.
set -euo pipefail
. "$(dirname "$0")/common.sh"
sudo apt-get update -qq && sudo apt-get install -yqq exfatprogs qemu-utils
O=/var/tmp/drives; S=/var/tmp/original
mkdir -p "$O" "$S/photos/2025/Übung mit Leerzeichen" "$S/alice/files/Taxes"
for n in $(seq 1 30); do head -c 500000 /dev/urandom >"$S/photos/2025/IMG_$n.jpg"; done
echo 'photo note' >"$S/photos/2025/Übung mit Leerzeichen/note.txt"
for n in $(seq 1 5); do echo "tax line $n known-plain-text" >"$S/alice/files/Taxes/$n.txt"; done
echo 'CREATE TABLE known_plain_table();' >"$S/dump.sql"
printf '%s\n' "$PASSWORD" >"$O/password"; printf '%s\n' "$SHEET" >"$O/sheet"

root() { sudo RESTIC_PASSWORD="$SERVER" "$R" --no-cache "$@"; }
lock_with() { printf '%s\n' "$2" | sudo RESTIC_PASSWORD="$SERVER" "$R" --no-cache -r "$1" key add; }
fill() { # <the drive's folder>
  local top=$1/nekoserver-encrypted name
  sudo mkdir -m 700 "$top"
  for name in files settings; do
    root init -r "$top/$name" >/dev/null
    lock_with "$top/$name" "$PASSWORD"; lock_with "$top/$name" "$SHEET"
    sudo mkdir -p "$top/spare-keys/$name"
    sudo cp -a "$top/$name/keys" "$top/$name/config" "$top/spare-keys/$name/" || sudo cp -r "$top/$name/keys" "$top/$name/config" "$top/spare-keys/$name/"
  done
  (cd "$S/photos" && root -r "$top/files" backup --tag kind=photos .)
  (cd "$S" && root -r "$top/files" backup --tag kind=nextcloud-files alice)
  root -r "$top/settings" backup --tag kind=apps "$S/dump.sql"
  sudo find "$top" -maxdepth 3 -printf '%m %u %p\n' | grep -v /data/ | head -40
}
(cd "$S/photos" && find . -type f -print0 | xargs -0 sha256sum) >"$O/photos.sha256"
(cd "$S" && find alice -type f -print0 | xargs -0 sha256sum) >"$O/cloud.sha256"

make_drive() { # <image> <mkfs words...>
  truncate -s 200M "$O/$1"
  echo 'label: gpt
type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7' | sfdisk -q "$O/$1"
  loop=$(sudo losetup -fP --show "$O/$1"); sudo "${@:2}" "${loop}p1"
  sudo mkdir -p /mnt/made && sudo mount "${loop}p1" /mnt/made
}
close_drive() { sync; sudo umount /mnt/made; sudo losetup -d "$loop"; }

make_drive good.img mkfs.ext4 -q -L nekousb
fill /mnt/made; close_drive
cp "$O/good.img" "$O/damaged.img"
loop=$(sudo losetup -fP --show "$O/damaged.img"); sudo mount "${loop}p1" /mnt/made
for name in files settings; do
  bad=$(sudo find "/mnt/made/nekoserver-encrypted/$name/keys" -type f | head -1)
  printf 'XXXXXXXX' | sudo dd of="$bad" bs=1 seek=40 conv=notrunc status=none
done
close_drive
make_drive exfat.img mkfs.exfat -q -L NEKOUSB
fill /mnt/made; close_drive
qemu-img convert -f raw -O vhdx "$O/exfat.img" "$O/exfat.vhdx"
for text in 'known-plain-text' 'known_plain_table' 'IMG_7.jpg' 'Taxes' 'photo note'; do
  for image in good.img exfat.img; do grep -aqF "$text" "$O/$image" && say "FOUND in $image: $text" || say "not readable in the raw $image: $text"; done
done
gzip "$O"/*.img; ls -lh "$O"
