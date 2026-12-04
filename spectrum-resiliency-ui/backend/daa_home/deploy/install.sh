#!/usr/bin/env bash
# One-time install on the Linux host. Run as root (or with sudo):
#   sudo bash deploy/install.sh [service_user]     (default: owner of /opt/app/Informatica, e.g. infa)
#
#   1. Copies the code to /opt/app/Informatica/scripts/data_analysis_agent (if not already there)
#   2. Creates a Python venv there and installs requirements
#   3. Places the secrets template at /opt/app/Informatica/sql1/data_analysis_agent.cfg (mode 640)
#      with a freshly generated token-encryption key
#   4. Creates /var/log/data_analysis_agent and the per-user dir
#   5. Installs the systemd unit (does NOT start it; run check_setup.py first)
#
# Claude Code itself is installed separately, by the service user:
#   curl -fsSL https://claude.ai/install.sh | bash -s stable      (see README)
set -euo pipefail

APP_HOME=/opt/app/Informatica/scripts/data_analysis_agent
DATA_DIR=/opt/app/Informatica/scripts/daa_data          # uploads/ and users/ live here, OUTSIDE the code folder (v6.0.1)
CFG_DIR=/opt/app/Informatica/sql1
CFG_FILE=$CFG_DIR/data_analysis_agent.cfg
LOG_DIR=/var/log/data_analysis_agent
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_USER="${1:-$(stat -c %U /opt/app/Informatica 2>/dev/null || echo infa)}"
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
SERVICE_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)"
# Python 3.10+ is required (mcp, fastapi, oracledb). RHEL 8's default python3 is 3.6, so look for a
# newer interpreter from AppStream first:  sudo dnf install -y python3.11
if [ -z "${PYTHON:-}" ]; then
  for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PYTHON="$cand"; break
    fi
  done
fi
if [ -z "${PYTHON:-}" ] || ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
  echo "ERROR: Python 3.10+ not found (python3 is $(python3 --version 2>&1))." >&2
  echo "       On RHEL 8:  sudo dnf install -y python3.11   then re-run this script." >&2
  echo "       Or point at one explicitly:  sudo PYTHON=/path/to/python3.11 bash $0 $SERVICE_USER" >&2
  exit 1
fi

echo "Service user: $SERVICE_USER ($SERVICE_GROUP), home $SERVICE_HOME"
echo "Python: $PYTHON ($("$PYTHON" --version 2>&1))"

# 1. code -- first install only. Upgrades go through scripts/deploy.sh, which never deletes and never touches the data.
if [ "$SRC_DIR" != "$APP_HOME" ]; then
  if [ -f "$APP_HOME/app/main.py" ]; then
    echo "ERROR: $APP_HOME already holds an installation. Upgrade with:  sudo bash $APP_HOME/scripts/deploy.sh <zip>" >&2
    exit 1
  fi
  mkdir -p "$APP_HOME"
  rsync -a --exclude .venv --exclude __pycache__ --exclude '*.pyc' --exclude users --exclude uploads "$SRC_DIR"/ "$APP_HOME"/
fi
mkdir -p "$DATA_DIR/users" "$DATA_DIR/uploads"
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$APP_HOME" "$DATA_DIR"
chmod -R o-rwx "$APP_HOME"
chmod 700 "$DATA_DIR" "$DATA_DIR/users" "$DATA_DIR/uploads"
chmod +x "$APP_HOME/scripts/deploy.sh" "$APP_HOME/scripts/migrate_data.sh" 2>/dev/null || true

# 2. venv
if [ ! -x "$APP_HOME/.venv/bin/python" ]; then
  sudo -u "$SERVICE_USER" "$PYTHON" -m venv "$APP_HOME/.venv"
fi
sudo -u "$SERVICE_USER" "$APP_HOME/.venv/bin/pip" install --upgrade pip wheel >/dev/null
sudo -u "$SERVICE_USER" "$APP_HOME/.venv/bin/pip" install -r "$APP_HOME/requirements.txt"

# 3. secrets
mkdir -p "$CFG_DIR"
if [ ! -f "$CFG_FILE" ]; then
  KEY="$("$APP_HOME/.venv/bin/python" "$APP_HOME/scripts/gen_token_key.py")"
  sed "s|REPLACE_WITH_44_CHAR_FERNET_KEY|$KEY|" "$APP_HOME/deploy/data_analysis_agent.cfg.example" > "$CFG_FILE"
  echo "Created $CFG_FILE from the template with a new token-encryption key - EDIT the credentials/targets."
fi
chown root:"$SERVICE_GROUP" "$CFG_FILE"
chmod 640 "$CFG_FILE"
chmod 750 "$CFG_DIR" 2>/dev/null || true

# 4. logs
mkdir -p "$LOG_DIR"
chown "$SERVICE_USER:$SERVICE_GROUP" "$LOG_DIR"
chmod 750 "$LOG_DIR"

# 5. systemd
sed -e "s|SERVICE_USER|$SERVICE_USER|g" -e "s|SERVICE_GROUP|$SERVICE_GROUP|g" -e "s|SERVICE_HOME|$SERVICE_HOME|g" \
    "$APP_HOME/deploy/data_analysis_agent.service" > /etc/systemd/system/data_analysis_agent.service
systemctl daemon-reload
systemctl enable data_analysis_agent >/dev/null

cat <<EOF

Installed. Next steps:
  1. Create the three credential files (DB credentials only):
       sudo -u $SERVICE_USER $APP_HOME/.venv/bin/python $APP_HOME/scripts/make_db_cfg.py --from-horizon   # or --template
     -> $CFG_DIR/daa_db_DEV.cfg, daa_db_UAT.cfg, daa_db_PROD.cfg (mode 600). $CFG_FILE already points at them.
  2. Run sql/001_app_schema.sql ONCE as CHARTER on DEV EDW (creates the DAA_* tables and views).
  3. Make sure Claude Code is installed for $SERVICE_USER:  sudo -u $SERVICE_USER $SERVICE_HOME/.local/bin/claude --version
  4. Verify:  sudo -u $SERVICE_USER $APP_HOME/.venv/bin/python $APP_HOME/scripts/check_setup.py
  5. Start:   systemctl start data_analysis_agent && journalctl -u data_analysis_agent -f
  6. nginx:   copy deploy/nginx-data_analysis_agent.conf to /etc/nginx/conf.d/, set the cert, nginx -t, reload.
  Data (uploads, Claude sessions) lives in $DATA_DIR, outside the code folder. Later code upgrades:
     sudo bash $APP_HOME/scripts/deploy.sh /export/home/infa/data_analysis_agent_v<version>.zip
EOF
