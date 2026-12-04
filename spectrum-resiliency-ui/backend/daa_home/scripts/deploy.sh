#!/usr/bin/env bash
# Deploy a code zip over the running installation WITHOUT touching the data (v6.0.1).
#
#   sudo bash /opt/app/Informatica/scripts/data_analysis_agent/scripts/deploy.sh /export/home/infa/data_analysis_agent_v6.0.1.zip
#   sudo bash scripts/deploy.sh <zip> --no-pip        # skip `pip install -r requirements.txt`
#   sudo bash scripts/deploy.sh <zip> --dry-run       # show what would change, change nothing
#
# What it does, in order:
#   1. reads settings.yaml for uploads_dir / users_dir and REFUSES to run when either sits inside the app folder
#      (run scripts/migrate_data.sh first) -- the only way data was ever lost was a folder swap
#   2. measures the data folders (bytes + file count) before anything else
#   3. unzips into a scratch folder and checks it is this application (app/__init__.py with __version__)
#   4. stops the service, backs up the CODE ONLY (tar, no .venv / data) to $BACKUP_DIR
#   5. rsyncs the code over the app folder: .venv, settings.yaml, uploads/, users/, __pycache__ are never written,
#      and nothing is deleted (no --delete)
#   6. pip install -r requirements.txt (unless --no-pip), compileall
#   7. measures the data folders again: any difference aborts with a loud message (the service is still started)
#   8. starts the service and checks /api/health reports the new version
set -euo pipefail

APP_HOME="${APP_HOME:-/opt/app/Informatica/scripts/data_analysis_agent}"
SERVICE="${SERVICE:-data_analysis_agent}"
BACKUP_DIR="${BACKUP_DIR:-/export/home/infa/daa_backups}"
HEALTH_URL="${HEALTH_URL:-https://localhost/api/health}"
ZIP="${1:-}"
NO_PIP=0; DRY=0
for a in "${@:2}"; do
  case "$a" in --no-pip) NO_PIP=1 ;; --dry-run) DRY=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac
done
if [ -z "$ZIP" ] || [ ! -f "$ZIP" ]; then
  echo "usage: $0 /export/home/infa/data_analysis_agent_v<version>.zip [--no-pip] [--dry-run]" >&2; exit 2
fi
for tool in rsync unzip tar curl systemctl; do command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: $tool is required (dnf install $tool)" >&2; exit 1; }; done
SERVICE_USER="$(stat -c %U "$APP_HOME")"
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
say() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

# 1. data folders from settings.yaml (fallback: the v6.0.1 defaults)
setting() { grep -E "^$1:" "$APP_HOME/settings.yaml" 2>/dev/null | head -1 | sed -E "s/^$1:[[:space:]]*//; s/[[:space:]]+#.*$//; s/^['\"]//; s/['\"]$//"; }
UPLOADS="$(setting uploads_dir)"; USERS="$(setting users_dir)"
UPLOADS="${UPLOADS:-/opt/app/Informatica/scripts/daa_data/uploads}"; USERS="${USERS:-/opt/app/Informatica/scripts/daa_data/users}"
APP_REAL="$(readlink -f "$APP_HOME")"
for d in "$UPLOADS" "$USERS"; do
  case "$(readlink -f "$d" 2>/dev/null || echo "$d")" in
    "$APP_REAL"|"$APP_REAL"/*) die "$d is INSIDE the application folder. Run scripts/migrate_data.sh first (moves the data out and prints the SQL for the stored paths)." ;;
  esac
done
for d in "$UPLOADS" "$USERS"; do [ -d "$d" ] || die "data folder $d does not exist (check settings.yaml)"; done

# 2. measure the data
measure() { printf '%s bytes in %s files' "$(du -sb "$1" | cut -f1)" "$(find "$1" -type f | wc -l)"; }
BEFORE_U="$(measure "$UPLOADS")"; BEFORE_S="$(measure "$USERS")"
say "data before: uploads $BEFORE_U; users $BEFORE_S"

# 3. unpack and sanity-check the zip
SCRATCH="$(mktemp -d /tmp/daa_deploy.XXXXXX)"; trap 'rm -rf "$SCRATCH"' EXIT
unzip -q "$ZIP" -d "$SCRATCH"
SRC="$(find "$SCRATCH" -maxdepth 3 -name "__init__.py" -path "*/app/__init__.py" | head -1 | xargs -r dirname | xargs -r dirname)"
[ -n "$SRC" ] && [ -f "$SRC/app/main.py" ] || die "the zip does not contain the application (app/main.py)"
NEW_VERSION="$(grep -E '^__version__' "$SRC/app/__init__.py" | sed -E 's/.*"([^"]+)".*/\1/')"
OLD_VERSION="$(grep -E '^__version__' "$APP_HOME/app/__init__.py" 2>/dev/null | sed -E 's/.*"([^"]+)".*/\1/' || echo '?')"
say "code: $OLD_VERSION -> $NEW_VERSION from $ZIP"
for f in uploads users settings.yaml .venv; do [ -e "$SRC/$f" ] && say "note: the zip carries $f -- it will be ignored"; done
if [ "$DRY" = 1 ]; then
  say "dry run: files that would change:"
  rsync -rlptgoDn --itemize-changes --exclude '.venv' --exclude 'settings.yaml' --exclude 'uploads/' --exclude 'users/' --exclude '__pycache__' --exclude '*.pyc' "$SRC"/ "$APP_HOME"/ | head -200
  exit 0
fi

# 4. stop + code backup
say "stopping $SERVICE"; systemctl stop "$SERVICE" || true
mkdir -p "$BACKUP_DIR"
TARBALL="$BACKUP_DIR/code_${OLD_VERSION}_$(date +%Y%m%d_%H%M%S).tar.gz"
tar -C "$(dirname "$APP_HOME")" --exclude='.venv' --exclude='uploads' --exclude='users' --exclude='__pycache__' -czf "$TARBALL" "$(basename "$APP_HOME")"
say "code backup: $TARBALL"

# 5. overlay the code (never deletes; never writes the data folders, the venv or settings.yaml)
rsync -rlptgoD --exclude '.venv' --exclude 'settings.yaml' --exclude 'uploads/' --exclude 'users/' --exclude '__pycache__' --exclude '*.pyc' "$SRC"/ "$APP_HOME"/
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$APP_HOME"
chmod -R o-rwx "$APP_HOME"
# new settings keys the zip introduced (reported, not applied: settings.yaml is yours)
if [ -f "$SRC/settings.yaml" ]; then
  NEW_KEYS="$(grep -oE '^[a-z_]+:' "$SRC/settings.yaml" | sort -u | comm -23 - <(grep -oE '^[a-z_]+:' "$APP_HOME/settings.yaml" | sort -u) | tr -d ':' | tr '\n' ' ')"
  [ -n "$NEW_KEYS" ] && say "settings.yaml: new keys available in this version (defaults apply until you add them): $NEW_KEYS"
fi

# 6. dependencies + byte-compile
if [ "$NO_PIP" = 0 ]; then
  say "pip install -r requirements.txt"
  sudo -u "$SERVICE_USER" "$APP_HOME/.venv/bin/pip" install -q -r "$APP_HOME/requirements.txt"
fi
sudo -u "$SERVICE_USER" "$APP_HOME/.venv/bin/python" -m compileall -q "$APP_HOME/app" "$APP_HOME/scripts" >/dev/null

# 7. the data must be exactly as before
AFTER_U="$(measure "$UPLOADS")"; AFTER_S="$(measure "$USERS")"
if [ "$AFTER_U" != "$BEFORE_U" ] || [ "$AFTER_S" != "$BEFORE_S" ]; then
  systemctl start "$SERVICE" || true
  die "DATA CHANGED during the deploy (uploads: $BEFORE_U -> $AFTER_U; users: $BEFORE_S -> $AFTER_S). The service was started again; investigate before deploying further."
fi
say "data after:  uploads $AFTER_U; users $AFTER_S (unchanged)"

# 8. start + health
say "starting $SERVICE"; systemctl start "$SERVICE"
for i in $(seq 1 20); do
  sleep 1
  BODY="$(curl -sk --max-time 3 "$HEALTH_URL" 2>/dev/null || true)"
  if echo "$BODY" | grep -q "\"version\""; then
    LIVE="$(echo "$BODY" | sed -E 's/.*"version":[[:space:]]*"([^"]+)".*/\1/')"
    if [ "$LIVE" = "$NEW_VERSION" ]; then say "healthy: version $LIVE"; echo "$BODY"; exit 0; fi
    die "the service answers with version $LIVE, expected $NEW_VERSION (old workers still running? systemctl restart $SERVICE)"
  fi
done
die "no healthy answer from $HEALTH_URL within 20 s: journalctl -u $SERVICE -n 50"
