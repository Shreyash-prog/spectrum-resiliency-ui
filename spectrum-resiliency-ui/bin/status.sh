#!/usr/bin/env bash
# Cox EH Framework Manager — show running status
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COX_EH_HOME="${COX_EH_HOME:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
RUN_DIR="${COX_EH_HOME}/run"
LOG_DIR="${COX_EH_HOME}/logs"

show() {
  local label="$1" pidfile="$2" logfile="$3"
  if [ -f "${pidfile}" ] && kill -0 "$(cat "${pidfile}")" 2>/dev/null; then
    printf '  %-9s  RUNNING   pid=%s   log=%s\n' "${label}" "$(cat "${pidfile}")" "${logfile}"
  else
    printf '  %-9s  STOPPED\n' "${label}"
  fi
}

echo "Cox EH Framework Manager — status"
show "backend"  "${RUN_DIR}/backend.pid"  "${LOG_DIR}/backend.out"
show "frontend" "${RUN_DIR}/frontend.pid" "${LOG_DIR}/frontend.out"
