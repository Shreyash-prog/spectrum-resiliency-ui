#!/usr/bin/env bash
# ============================================================================
# Cox EH Framework Manager — backend launcher (uvicorn under nohup)
# ----------------------------------------------------------------------------
# Reads ${COX_EH_HOME}/.env, activates the venv, and starts uvicorn in the
# background. PID is written to ${COX_EH_HOME}/run/backend.pid; stdout/stderr
# stream into ${COX_EH_HOME}/logs/backend.out (rotated by size by the app's
# RotatingFileHandler in app/utils/logger.py).
# ============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COX_EH_HOME="${COX_EH_HOME:-$(cd "${SCRIPT_DIR}/.." && pwd)}"

ENV_FILE="${COX_EH_HOME}/.env"
if [ -f "${ENV_FILE}" ]; then
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
fi

# Defaults if env didn't define them
COX_EH_HOST="${COX_EH_HOST:-0.0.0.0}"
COX_EH_PORT="${COX_EH_PORT:-8000}"
COX_EH_WORKERS="${COX_EH_WORKERS:-2}"
COX_EH_LOG_LEVEL="${COX_EH_LOG_LEVEL:-info}"
COX_EH_CONFIG_DIR="${COX_EH_CONFIG_DIR:-${COX_EH_HOME}/config}"
export COX_EH_CONFIG_DIR

VENV_DIR="${COX_EH_HOME}/venv"
LOG_DIR="${COX_EH_HOME}/logs"
RUN_DIR="${COX_EH_HOME}/run"
BACKEND_DIR="${COX_EH_HOME}/backend"
PID_FILE="${RUN_DIR}/backend.pid"
OUT_FILE="${LOG_DIR}/backend.out"

mkdir -p "${LOG_DIR}" "${RUN_DIR}"

# Already running?
if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
  echo "[backend] already running (pid $(cat "${PID_FILE}"))"
  exit 0
fi

if [ ! -d "${VENV_DIR}" ]; then
  echo "[backend] venv missing at ${VENV_DIR}. Run deploy/install.sh first." >&2
  exit 1
fi

cd "${BACKEND_DIR}"

# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"

echo "[backend] starting on ${COX_EH_HOST}:${COX_EH_PORT} (workers=${COX_EH_WORKERS})"
nohup python -m uvicorn app.main:app \
  --host "${COX_EH_HOST}" \
  --port "${COX_EH_PORT}" \
  --workers "${COX_EH_WORKERS}" \
  --log-level "${COX_EH_LOG_LEVEL}" \
  --no-access-log \
  >> "${OUT_FILE}" 2>&1 &

PID=$!
echo "${PID}" > "${PID_FILE}"
disown "${PID}" 2>/dev/null || true

sleep 1
if kill -0 "${PID}" 2>/dev/null; then
  echo "[backend] started (pid ${PID})"
  echo "[backend] log: ${OUT_FILE}"
else
  echo "[backend] FAILED to start. Check ${OUT_FILE}." >&2
  rm -f "${PID_FILE}"
  exit 1
fi
