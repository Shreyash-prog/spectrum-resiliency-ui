#!/usr/bin/env bash
# Cox EH Framework Manager — stop everything
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COX_EH_HOME="${COX_EH_HOME:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
RUN_DIR="${COX_EH_HOME}/run"

stop_pid() {
  local label="$1" pidfile="$2"
  if [ ! -f "${pidfile}" ]; then
    echo "[${label}] no pid file (${pidfile}) — not running"
    return 0
  fi
  local pid
  pid=$(cat "${pidfile}")
  if ! kill -0 "${pid}" 2>/dev/null; then
    echo "[${label}] stale pid ${pid} — removing pid file"
    rm -f "${pidfile}"
    return 0
  fi
  echo "[${label}] stopping pid ${pid}"
  kill "${pid}" 2>/dev/null || true
  for i in $(seq 1 20); do
    sleep 0.25
    kill -0 "${pid}" 2>/dev/null || break
  done
  if kill -0 "${pid}" 2>/dev/null; then
    echo "[${label}] forcing SIGKILL on ${pid}"
    kill -9 "${pid}" 2>/dev/null || true
  fi
  rm -f "${pidfile}"
  echo "[${label}] stopped"
}

stop_pid "frontend" "${RUN_DIR}/frontend.pid"
stop_pid "backend"  "${RUN_DIR}/backend.pid"
