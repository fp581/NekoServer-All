# Shared by the experiments. Every password here is a throwaway word.
R=/opt/restic/0.20.0
SERVER=throwaway-server-key-0123456789abcdef
PASSWORD='räksmörgås und "Käse" 12'
SHEET=H7KM-3QXD-W9PA-6TRE-N4YB-C8FV-2JSG-UZ5L
export RESTIC_PROGRESS_FPS=0.1
say() { echo "RESULT $*"; }
# as <password> <restic arguments...>
as() { RESTIC_PASSWORD=$1 "$R" --no-cache "${@:2}"; }
# try <name> <command...>: whether it worked, and its last words.
try() { # what restic says, and how long it took when that is long
  local out code begun=$SECONDS
  out=$("${@:2}" 2>&1) && code=0 || code=$?
  say "$1: exit $code ($((SECONDS - begun)) s): $(tail -n 2 <<<"$out" | tr '\n' ' ' | cut -c1-300)"
  return 0
}
# add_lock <repository> <new password>: the way a program can, through standard input.
add_lock() { printf '%s\n' "$2" | RESTIC_PASSWORD=$SERVER "$R" --no-cache -r "$1" key add; }
snapshots_of() { as "$SERVER" -r "$1" snapshots --json | jq length; }
