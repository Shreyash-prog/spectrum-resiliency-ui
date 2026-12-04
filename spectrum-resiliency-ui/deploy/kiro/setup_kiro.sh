#!/usr/bin/env bash
# One-time server setup for the per-person Kiro folders. Run as the service user (infa). Safe to run again.
#   deploy/kiro/setup_kiro.sh /export/home/infa/spectrum-one-data/kiro
set -eu
ROOT="${1:-${SO_KIRO_ROOT:-}}"
[ -n "$ROOT" ] || { echo "usage: $0 <kiro-root-folder>   (keep it OUTSIDE the code tree, e.g. <SO_DATA_DIR>/kiro)"; exit 2; }
BIN="${SO_KIRO_BIN:-/opt/kiro-cli/bin/kiro-cli}"
[ -x "$BIN" ] || { echo "kiro-cli not found or not executable at $BIN"; exit 1; }
umask 077
mkdir -p "$ROOT/users"
chmod 700 "$ROOT" "$ROOT/users"
echo "Kiro folders ready: $ROOT  (mode 700, owner $(id -un))"
echo "Per-person folders are created on first use under $ROOT/users/<hash>/ (home/ and work/)."
echo "Next: set SO_KIRO_BIN / SO_KIRO_START_URL / SO_KIRO_REGION / SO_KIRO_ROOT in backend/.env, then restart the service."
echo "NOTE: never run 'kiro-cli login' as the shared service account - people sign in from the app."

