#!/usr/bin/env bash
# Install this release NEXT TO the running Studio, for testing before you switch.
#
#   bash deploy/deploy-side-by-side.sh
#
# - installs to   /export/home/infa/cox-eh-studio   (INSTALL_NAME)
# - copies .env, connections, users, state and logs from
#                 /export/home/infa/cox-eh          (SETTINGS_FROM; only read, never stopped)
# - runs on ports 8100 (backend) and 8180 (UI)      (BACKEND_PORT, UI_PORT)
#
# Both apps use the same Oracle database, so changes made in the new one are real.
# Run it again with a newer release to upgrade the side-by-side copy; its own
# settings and data are kept from then on.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export INSTALL_NAME="${INSTALL_NAME:-cox-eh-studio}"
export SETTINGS_FROM="${SETTINGS_FROM:-${INSTALL_ROOT:-/export/home/infa}/cox-eh}"
export BACKEND_PORT="${BACKEND_PORT:-8100}"
export UI_PORT="${UI_PORT:-8180}"
exec bash "${HERE}/deploy.sh"
