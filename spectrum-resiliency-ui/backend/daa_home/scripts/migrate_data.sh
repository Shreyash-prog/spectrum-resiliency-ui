#!/usr/bin/env bash
# One-off: move the data folders out of the application folder (v6.0.1).
#
#   sudo bash /opt/app/Informatica/scripts/data_analysis_agent/scripts/migrate_data.sh
#   sudo DATA_DIR=/some/other/root bash scripts/migrate_data.sh
#
#   1. stops the service
#   2. moves  $APP_HOME/uploads -> $DATA_DIR/uploads  and  $APP_HOME/users -> $DATA_DIR/users  (creates them when absent)
#   3. rewrites uploads_dir / users_dir in settings.yaml
#   4. prints the SQL that rewrites the stored absolute paths in DAA_FILES / DAA_DOCUMENTS / DAA_REPORTS
#      (run it in DBeaver as the app user; harmless when no rows point at the old place)
#   5. starts the service
set -euo pipefail
APP_HOME="${APP_HOME:-/opt/app/Informatica/scripts/data_analysis_agent}"
DATA_DIR="${DATA_DIR:-/opt/app/Informatica/scripts/daa_data}"
SERVICE="${SERVICE:-data_analysis_agent}"
SERVICE_USER="$(stat -c %U "$APP_HOME")"
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
say() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }

say "stopping $SERVICE"; systemctl stop "$SERVICE" || true
mkdir -p "$DATA_DIR"
for d in uploads users; do
  if [ -d "$APP_HOME/$d" ] && [ ! -e "$DATA_DIR/$d" ]; then
    mv "$APP_HOME/$d" "$DATA_DIR/$d"; say "moved $APP_HOME/$d -> $DATA_DIR/$d"
  elif [ -d "$APP_HOME/$d" ] && [ -d "$DATA_DIR/$d" ]; then
    cp -an "$APP_HOME/$d/." "$DATA_DIR/$d/" && rm -rf "$APP_HOME/$d"; say "merged $APP_HOME/$d into $DATA_DIR/$d"
  else
    mkdir -p "$DATA_DIR/$d"; say "$DATA_DIR/$d ready"
  fi
done
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$DATA_DIR"
chmod 700 "$DATA_DIR" "$DATA_DIR/uploads" "$DATA_DIR/users"

SET="$APP_HOME/settings.yaml"
cp -a "$SET" "$SET.bak_$(date +%Y%m%d_%H%M%S)"
if grep -qE '^uploads_dir:' "$SET"; then sed -i -E "s|^uploads_dir:.*|uploads_dir: $DATA_DIR/uploads  # uploaded documents, generated files, datasets, dashboards, reports (mode 700)|" "$SET"; else echo "uploads_dir: $DATA_DIR/uploads" >> "$SET"; fi
if grep -qE '^users_dir:' "$SET";   then sed -i -E "s|^users_dir:.*|users_dir: $DATA_DIR/users      # per-user CLAUDE_CONFIG_DIR: Claude sessions needed to resume chats (mode 700)|" "$SET"; else echo "users_dir: $DATA_DIR/users" >> "$SET"; fi
say "settings.yaml now points at $DATA_DIR (backup kept next to it)"

# the systemd unit runs with ProtectSystem=strict: the data root must be writable, and a ReadWritePaths entry that
# no longer exists stops the unit from starting at all
UNIT=/etc/systemd/system/$SERVICE.service
if [ -f "$UNIT" ]; then
  cp -a "$UNIT" "$UNIT.bak_$(date +%Y%m%d_%H%M%S)"
  sed -i -E "\|^ReadWritePaths=$APP_HOME/(users\|uploads)\$|d" "$UNIT"
  grep -qE "^ReadWritePaths=$DATA_DIR\$" "$UNIT" || sed -i -E "s|^(ReadWritePaths=/var/log/.*)$|\1\nReadWritePaths=$DATA_DIR|" "$UNIT"
  systemctl daemon-reload
  say "systemd unit: ReadWritePaths now $(grep -E '^ReadWritePaths=' "$UNIT" | grep -v -- '=-' | cut -d= -f2 | tr '\n' ' ')"
fi

cat <<EOF

Run this ONCE in DBeaver as the app user (rewrites stored absolute paths; 0 rows updated is fine):

UPDATE daa_files     SET storage_path = REPLACE(storage_path, '$APP_HOME/uploads/', '$DATA_DIR/uploads/') WHERE storage_path LIKE '$APP_HOME/uploads/%';
UPDATE daa_documents SET storage_path = REPLACE(storage_path, '$APP_HOME/uploads/', '$DATA_DIR/uploads/') WHERE storage_path LIKE '$APP_HOME/uploads/%';
UPDATE daa_reports   SET storage_path = REPLACE(storage_path, '$APP_HOME/uploads/', '$DATA_DIR/uploads/') WHERE storage_path LIKE '$APP_HOME/uploads/%';
COMMIT;

EOF
say "starting $SERVICE"; systemctl start "$SERVICE"
say "done: $(du -sh "$DATA_DIR/uploads" | cut -f1) in uploads, $(du -sh "$DATA_DIR/users" | cut -f1) in users"
