#!/usr/bin/env bash
# Sign-in rescue: see bin/_auth_tool.py.  Usage: bash bin/set_password.sh <email> [--role admin]
set -euo pipefail
HOME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "${HOME_DIR}/.env" ] && { set -a; . "${HOME_DIR}/.env"; set +a; }
exec "${HOME_DIR}/venv/bin/python" "${HOME_DIR}/bin/_auth_tool.py" set-password "$@"
