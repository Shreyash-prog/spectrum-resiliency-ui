#!/usr/bin/env bash
# Cox EH Framework Manager — start everything (backend + frontend)
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

"${SCRIPT_DIR}/start_backend.sh"
"${SCRIPT_DIR}/start_frontend.sh"

ENV_FILE="${COX_EH_HOME:-$(cd "${SCRIPT_DIR}/.." && pwd)}/.env"
if [ -f "${ENV_FILE}" ]; then
  # shellcheck disable=SC1090
  set -a; source "${ENV_FILE}"; set +a
fi
HOST="${COX_EH_HOST:-0.0.0.0}"
PORT="${COX_EH_FRONTEND_PORT:-8080}"

echo
echo "  ✓ Spectrum Resiliency Studio is up."
echo "  → UI:        http://${HOST}:${PORT}/"
echo "  → API root:  http://${HOST}:${COX_EH_PORT:-8000}/api/v1/"
echo "  → Health:    http://${HOST}:${COX_EH_PORT:-8000}/health"
echo
