#!/bin/bash
# The design's experiments 1 to 8 again, and what it says about restic without having tried it.
set -uo pipefail
. "$(dirname "$0")/common.sh"
W=$(mktemp -d /var/tmp/tried.XXXX)
cd "$W" || exit 1
mkdir -p src/alice/files/Taxes src/photos
for n in $(seq 1 40); do head -c 700000 /dev/urandom >"src/photos/IMG_$n.jpg"; done
echo 'a line only this document holds' >src/alice/files/Taxes/2025.txt
as "$SERVER" init -r repo --repository-version 2 >/dev/null
as "$SERVER" -r repo backup --tag kind=photos src >/dev/null
add_lock repo "$PASSWORD"
add_lock repo "$SHEET"

started=$SECONDS
part_locks() {
echo '== 1: every lock opens'
for p in "$SERVER" "$PASSWORD" "$SHEET"; do try "opens with ${p:0:4}..." as "$p" -r repo snapshots --compact; done
try "refuses another word" as "not the password" -r repo snapshots

echo '== 4: names are the SHA-256 of the content'
for f in repo/keys/*; do [ "$(sha256sum <"$f" | cut -d' ' -f1)" = "$(basename "$f")" ] && say "key file name = its SHA-256"; done
ls -l repo repo/keys; cat repo/keys/* | jq -c 'del(.data,.salt)'

echo '== 2: one damaged key file, on each version'
mkdir spare && cp -a repo/keys repo/config spare/
for bad in repo/keys/*; do
  chmod u+w "$bad"; printf 'XXXXXXXX' | dd of="$bad" bs=1 seek=40 conv=notrunc status=none
  for p in "$SERVER" "$PASSWORD" "$SHEET"; do try "one of 3 key files damaged ($(basename "$bad" | cut -c1-6)), ${p:0:4}" as "$p" -r repo snapshots; done
  rm -f "$bad"; cp -a "spare/keys/$(basename "$bad")" repo/keys/
done
bad=$(ls repo/keys/* | head -1); chmod u+w "$bad"; : >"$bad"
try "one key file empty" as "$SHEET" -r repo snapshots
rm -f "$bad"
for p in "$SERVER" "$PASSWORD" "$SHEET"; do try "one key file missing, ${p:0:4}" as "$p" -r repo snapshots; done
cp -a "spare/keys/$(basename "$bad")" repo/keys/
try "good copy put back" as "$SHEET" -r repo snapshots
# A stray file, as a cut copy or a Mac may leave.
echo x >repo/keys/.neko-stray; try "a stray hidden file in keys/" as "$SHEET" -r repo snapshots; rm -f repo/keys/.neko-stray

echo '== 3: config'
mv repo/config c; try "config missing" as "$SHEET" -r repo snapshots; mv c repo/config
cp repo/config c; chmod u+w repo/config; printf 'XXXX' | dd of=repo/config bs=1 seek=20 conv=notrunc status=none
try "config damaged" as "$SHEET" -r repo snapshots; rm -f repo/config; mv c repo/config
mv repo/keys k; mkdir repo/keys; try "no key files" as "$SHEET" -r repo snapshots; rmdir repo/keys; mv k repo/keys

echo '== 5: a lock added in a copy that holds only config and keys'
mkdir part && cp -a repo/keys repo/config part/
try "key add in the partial copy" add_lock part "added while away"
ls part
new=$(comm -13 <(ls repo/keys) <(ls part/keys)); cp "part/keys/$new" repo/keys/
try "it opens the real repository" as "added while away" -r repo snapshots

echo '== 6: removal, and an old key file copied back'
id=$(as "added while away" -r repo key list --json | jq -r '.[]|select(.current).id')
say "key list names it by the start of its file name: $id"
try "a key does not remove itself" as "added while away" -r repo key remove "$id"
try "key remove" as "$SERVER" -r repo key remove "$id"
try "after removal" as "added while away" -r repo snapshots
cp "part/keys/$new" repo/keys/; try "its file copied back" as "added while away" -r repo snapshots; rm -f "repo/keys/$new"
}

part_damage() {
echo '== 7: a damaged data file'
pack=$(find repo/data -type f -size +1M | head -1); chmod u+w "$pack"
printf '0123456789abcdef' | dd of="$pack" bs=1 seek=500000 conv=notrunc status=none
try "check --read-data" as "$SERVER" -r repo check --read-data
echo '-- copying from a repository with a damaged block'
as "$SERVER" init -r usb --from-repo repo --copy-chunker-params --from-password-file <(printf %s "$SERVER") >/dev/null
try "copy out of the damaged one" as "$SERVER" -r usb copy --from-repo repo --from-password-file <(printf %s "$SERVER")
say "backups in the copy after that: $(snapshots_of usb)"
try "the copy checks clean" as "$SERVER" -r usb check --read-data
try "repair packs" as "$SERVER" -r repo repair packs "$(basename "$pack")"
try "backup --force" as "$SERVER" -r repo backup --force --tag kind=photos src
try "check after" as "$SERVER" -r repo check --read-data
old=$(as "$SERVER" -r repo snapshots --json | jq -r '.[0].id'); as "$SERVER" -r repo restore "$old" --target back >/dev/null
diff -r src "back$W/src" 2>/dev/null || diff -r src back/src && say "the older backup came back identical"

echo '== copying a good one, and the shared chunking'
try "copy" as "$SERVER" -r usb copy --from-repo repo --from-password-file <(printf %s "$SERVER")
say "added when the same files go straight to the copy: $(as "$SERVER" -r usb backup --json --force src | jq 'select(.message_type=="summary").data_blobs')" "new data blobs"
}

part_commands() {
echo '== 8: a command that fails, and one that does not hang'
before=$(snapshots_of repo)
try "failing command" as "$SERVER" -r repo backup --stdin-from-command --stdin-filename db.sql -- sh -c 'echo half; exit 3'
say "backups before $before, after $(snapshots_of repo)"
hung=0; for n in $(seq 60); do RESTIC_PASSWORD=$SERVER timeout 60 "$R" --no-cache -r repo backup -q --stdin-from-command --stdin-filename db.sql -- sh -c 'head -c 3000000 /dev/urandom' >/dev/null 2>&1 || hung=$((hung + 1)); done
say "60 command backups, hung or failed: $hung"

echo '== passwords: which way in keeps every character'
for word in ' space at both ends ' 'emoji 🐱 "quote" '"'"'one'"'"' \ $HOME `x`' "$(printf 'x%.0s' $(seq 1000))"; do
  rm -rf pw; as "$SERVER" init -r pw >/dev/null
  add_lock pw "$word" >/dev/null; try "added by stdin, opened by environment: ${word:0:20}" as "$word" -r pw key list
  try "opened by stdin" sh -c 'printf "%s\n" "$1" | "$2" --no-cache -r pw key list' _ "$word" "$R"
  try "opened at a terminal" timeout 60 python3 "$OLDPWD/.github/ground/terminal.py" "$word" "$R" --no-cache -r pw key list
  try "opened by a password file" as x -r pw --password-file <(printf %s "$word") key list
  rm -rf pw; as "$SERVER" init -r pw >/dev/null
  RESTIC_PASSWORD=$SERVER "$R" --no-cache -r pw key add --new-password-file <(printf %s "$word") >/dev/null
  try "added by a file, opened by environment: ${word:0:20}" as "$word" -r pw key list
  try "added by a file, opened at a terminal" timeout 60 python3 "$OLDPWD/.github/ground/terminal.py" "$word" "$R" --no-cache -r pw key list
done

echo '== the name cache'
HOME=$W/home RESTIC_PASSWORD=$SERVER "$R" --no-cache -r repo snapshots >/dev/null; [ -e "$W/home" ] && find "$W/home"
say "--no-cache leaves files behind: $([ -e "$W/home/.cache" ] && echo yes || echo no)"
}

part_full() {
echo '== pruning a nearly full drive'
truncate -s 400M small.img; mkfs.ext4 -q small.img; mkdir small; sudo mount small.img small; sudo chown "$(id -u)" small
as "$SERVER" init -r small/r >/dev/null
for n in 1 2 3; do rm -rf night; mkdir night; for i in $(seq 9); do head -c 10000000 /dev/urandom >night/$i; done; cp src/photos/IMG_1.jpg night/; as "$SERVER" -r small/r backup night -q; done
df -k small | tail -1; dd if=/dev/zero of=small/filler bs=1M 2>/dev/null; df -k small | tail -1
try "forget on the full drive" as "$SERVER" -r small/r forget --keep-last 1
try "prune without room" as "$SERVER" -r small/r prune
try "prune --max-repack-size 0" as "$SERVER" -r small/r prune --max-repack-size 0
rm -f small/filler
try "after 1 MB made free: forget" as "$SERVER" -r small/r forget --keep-last 1
dd if=/dev/zero of=small/filler bs=1M count="$(($(df -k --output=avail small | tail -1) / 1024 - 1))" 2>/dev/null; df -k small | tail -1
try "after 1 MB made free: prune --max-repack-size 0" as "$SERVER" -r small/r prune --max-repack-size 0
df -k small | tail -1; rm -f small/filler; try "and it checks clean" as "$SERVER" -r small/r check --read-data
}

part_versions() {
local old; old=$(as "$SERVER" -r repo snapshots --json | jq -r '.[0].id')
echo '== older versions reading what 0.20.0 wrote'
for v in 0.14.0 0.15.2 0.16.4 0.16.5 0.17.3 0.18.0 0.18.1 0.19.1; do
  for p in "$PASSWORD" "$SHEET"; do R=/opt/restic/$v try "$v opens, ${p:0:4}" as "$p" -r repo --no-lock snapshots --compact; done
  rm -rf back; R=/opt/restic/$v try "$v restores" as "$SHEET" -r repo --no-lock restore "$old" --target back
  diff -r src "$(find back -type d -name src | head -1)" && say "$v: restored files identical"
  R=/opt/restic/$v try "$v checks" as "$SHEET" -r repo --no-lock check --read-data
done
}

"part_$1"
say "part $1 took $((SECONDS - started)) s"
