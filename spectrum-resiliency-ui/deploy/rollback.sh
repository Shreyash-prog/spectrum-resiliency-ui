#!/usr/bin/env bash
# Put the previous install back (the newest <name>.backup.* folder) and start it.
#   bash /export/home/infa/cox-eh/deploy/rollback.sh
#   INSTALL_NAME=cox-eh-studio bash /export/home/infa/cox-eh-studio/deploy/rollback.sh
# Without INSTALL_NAME it rolls back the install this script sits in.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${INSTALL_ROOT:-$(dirname "${HERE}")}"
INSTALL_NAME="${INSTALL_NAME:-$(basename "${HERE}")}"
case "${INSTALL_NAME}" in cox-eh*) ;; *) INSTALL_NAME=cox-eh ;; esac
case "${INSTALL_NAME}" in *.backup.*|*.failed.*|*.removed.*) INSTALL_NAME=cox-eh ;; esac
TARGET="${ROOT}/${INSTALL_NAME}"
TS="$(date +%Y%m%d_%H%M%S)"
BACKUP="$(ls -1d "${TARGET}".backup.* 2>/dev/null | sort | tail -1 || true)"
[ -n "${BACKUP}" ] || { echo "No ${TARGET}.backup.* folder found - nothing to roll back to." >&2; exit 1; }

echo "==> Rolling back ${TARGET} to ${BACKUP}"
echo "==> Stopping the current install"
[ -f "${TARGET}/bin/stop_all.sh" ] && bash "${TARGET}/bin/stop_all.sh" || true
echo "==> Moving it aside to ${TARGET}.failed.${TS}"
mv "${TARGET}" "${TARGET}.failed.${TS}"
echo "==> Restoring ${BACKUP}"
mv "${BACKUP}" "${TARGET}"
bash "${TARGET}/bin/start_all.sh"
echo "Rolled back. The release you left is kept at ${TARGET}.failed.${TS}."
