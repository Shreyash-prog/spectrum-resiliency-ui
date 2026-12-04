#!/usr/bin/env bash
# Read-only checks of kiro-cli on this server. Safe to run as the service user (infa):
#   - it uses a THROWAWAY home folder, so it never touches any real Kiro login
#   - it does NOT run `kiro-cli login`
# Send the output file to the person integrating Kiro.
set -u
BIN="${SO_KIRO_BIN:-/opt/kiro-cli/bin/kiro-cli}"
OUT="${1:-/tmp/kiro_probe_$(date +%Y%m%d_%H%M%S).txt}"
T="$(mktemp -d /tmp/kiro_probe_home.XXXXXX)"
trap 'rm -rf "$T"' EXIT
run() { echo; echo "### $*"; "$@" 2>&1 | sed -r 's/\x1b\[[0-9;?]*[A-Za-z]//g' | head -n 80; echo "[exit ${PIPESTATUS[0]}]"; }
{
  echo "Kiro probe  $(date)  user=$(id -un)  bin=$BIN"
  [ -x "$BIN" ] || { echo "NOT EXECUTABLE: $BIN"; exit 1; }
  export HOME="$T" XDG_DATA_HOME="$T/.local/share" XDG_CONFIG_HOME="$T/.config" XDG_CACHE_HOME="$T/.cache" XDG_STATE_HOME="$T/.local/state" NO_COLOR=1 TERM=dumb
  mkdir -p "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME"
  run "$BIN" --version
  run "$BIN" login --help
  run "$BIN" logout --help
  run "$BIN" whoami --help
  run "$BIN" chat --help
  run "$BIN" acp --help
  echo; echo "### whoami in an EMPTY home (expected: not logged in, non-zero exit)"
  run "$BIN" whoami --format json
  echo; echo "### files Kiro created in the empty home (shows where it will keep a login)"
  find "$T" -maxdepth 4 | sed "s#$T#<HOME>#" | head -n 40
  echo; echo "### network: can this server reach the sign-in service?"
  for h in oidc.us-east-1.amazonaws.com charter-cloud-connect.awsapps.com; do
    if command -v curl >/dev/null; then curl -s -o /dev/null -m 10 -w "$h -> HTTP %{http_code}\n" "https://$h/" || echo "$h -> FAILED"; fi
  done
} > "$OUT" 2>&1
echo "Wrote $OUT"

