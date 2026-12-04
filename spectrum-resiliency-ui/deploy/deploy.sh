#!/usr/bin/env bash
# ============================================================================
# Spectrum Resiliency Studio - install or upgrade (offline, no root needed)
#
#   bash deploy/deploy.sh                 # installs to /export/home/infa/cox-eh
#   INSTALL_ROOT=/some/dir bash deploy/deploy.sh
#
# Side by side with a running install (it is only read, never stopped):
#   INSTALL_NAME=cox-eh-studio SETTINGS_FROM=/export/home/infa/cox-eh \
#   BACKEND_PORT=8100 UI_PORT=8180 bash deploy/deploy.sh
# or simply:  bash deploy/deploy-side-by-side.sh
#
# What it does
#   1. Checks the server (x86_64, glibc >= 2.17).
#   2. Unpacks the bundled Python 3.11 into <root>/.cox-eh-python (system Python
#      is never used or changed).
#   3. Stops the running Studio and moves it to cox-eh.backup.<timestamp>.
#   4. Installs this release to <root>/cox-eh and carries over .env, the
#      database connections, users/access lists, state and logs.
#   5. Creates a fresh virtualenv from the bundled wheels (no internet).
#   6. Starts the Studio and checks /health.
# Roll back any time with: bash <root>/cox-eh/deploy/rollback.sh
# ============================================================================
set -euo pipefail

PKG="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${INSTALL_ROOT:-/export/home/infa}"
INSTALL_NAME="${INSTALL_NAME:-cox-eh}"
TARGET="${ROOT}/${INSTALL_NAME}"
SETTINGS_FROM="${SETTINGS_FROM:-}"
RUNTIME_PARENT="${ROOT}/.cox-eh-python"
TS="$(date +%Y%m%d_%H%M%S)"
BACKUP=""

say()  { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '    \033[32mok\033[0m  %s\n' "$*"; }
warn() { printf '    \033[33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\n\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. checks
say "Checking the server"
[ "$(uname -m)" = "x86_64" ] || die "This bundle is for x86_64 Linux; this machine is $(uname -m)."
# read the version once (no early-closing pipe: with pipefail, `ldd | head` can fail on SIGPIPE)
GLIBC="$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}')" || GLIBC=""
if [ -z "${GLIBC}" ]; then
  LDD_OUT="$(ldd --version 2>&1 || true)"
  GLIBC="$(printf '%s\n' "${LDD_OUT%%$'\n'*}" | grep -oE '[0-9]+\.[0-9]+' | tail -n 1 || true)"
fi
GLIBC="${GLIBC:-0.0}"
G_MAJ="${GLIBC%%.*}"; G_MIN="${GLIBC#*.}"; G_MIN="${G_MIN%%.*}"
case "${G_MAJ}${G_MIN}" in *[!0-9]*|"") die "Could not read the glibc version (got '${GLIBC}')." ;; esac
if [ "${G_MAJ}" -lt 2 ] || { [ "${G_MAJ}" -eq 2 ] && [ "${G_MIN}" -lt 17 ]; }; then
  die "glibc ${GLIBC} found; 2.17 or newer is required (RHEL/CentOS 7 or later)."
fi
ok "x86_64, glibc ${GLIBC}"
[ -d "${ROOT}" ] || die "Install root ${ROOT} does not exist."
[ "${PKG}" != "${TARGET}" ] || die "Run this from the unpacked release folder, not from ${TARGET}."
case "${INSTALL_NAME}" in */*|""|.|..) die "INSTALL_NAME must be a plain folder name, e.g. cox-eh-studio." ;; esac
if [ -n "${SETTINGS_FROM}" ]; then
  SETTINGS_FROM="$(cd "${SETTINGS_FROM}" 2>/dev/null && pwd)" || die "SETTINGS_FROM folder not found."
  [ "${SETTINGS_FROM}" != "${TARGET}" ] || die "SETTINGS_FROM is the install folder itself; choose another INSTALL_NAME."
  [ -d "${SETTINGS_FROM}/config" ] || die "${SETTINGS_FROM} has no config/ folder - is it a Studio install?"
  ok "settings and data will be copied from ${SETTINGS_FROM} (read only - it keeps running)"
fi
FREE_MB=$(df -Pm "${ROOT}" | awk 'NR==2{print $4}')
[ "${FREE_MB:-0}" -gt 600 ] || die "Need at least 600 MB free in ${ROOT} (have ${FREE_MB} MB)."
ok "${FREE_MB} MB free in ${ROOT}"
RUNTIME_TGZ="$(ls "${PKG}"/deploy/runtime/cpython-*.tar.gz 2>/dev/null | head -1 || true)"
[ -n "${RUNTIME_TGZ}" ] || die "Bundled Python not found in ${PKG}/deploy/runtime."
[ -n "$(ls "${PKG}"/deploy/wheels/*.whl 2>/dev/null)" ] || die "Bundled wheels not found in ${PKG}/deploy/wheels."

# ---------------------------------------------------------------- 2. python
PYVER="$(basename "${RUNTIME_TGZ}" | sed -E 's/^cpython-([0-9.]+).*/\1/')"
PYHOME="${RUNTIME_PARENT}/${PYVER}"
say "Python ${PYVER} (bundled)"
if [ ! -x "${PYHOME}/bin/python3" ]; then
  mkdir -p "${PYHOME}"
  tar -xzf "${RUNTIME_TGZ}" -C "${PYHOME}" --strip-components=1
fi
"${PYHOME}/bin/python3" -c 'import ssl, sqlite3, ctypes' || die "Bundled Python does not start on this server."
ok "${PYHOME}/bin/python3 ($("${PYHOME}/bin/python3" --version))"

# ---------------------------------------------------------------- 3. stop + backup
if [ -d "${TARGET}" ]; then
  say "Stopping the running Studio"
  if [ -x "${TARGET}/bin/stop_all.sh" ] || [ -f "${TARGET}/bin/stop_all.sh" ]; then
    bash "${TARGET}/bin/stop_all.sh" || warn "stop_all.sh reported a problem - continuing"
  fi
  for pf in "${TARGET}"/run/*.pid; do
    [ -f "${pf}" ] || continue
    pid="$(cat "${pf}")"; kill -0 "${pid}" 2>/dev/null && { kill "${pid}" 2>/dev/null || true; sleep 2; kill -9 "${pid}" 2>/dev/null || true; }
  done
fi

# ports must be free before anything is moved
ENVSRC="${TARGET}/.env"; [ -f "${ENVSRC}" ] || ENVSRC="${PKG}/deploy/env.example"
BPORT="$(grep -E '^COX_EH_PORT=' "${ENVSRC}" | tail -1 | cut -d= -f2 | tr -dc 0-9)"; BPORT="${BACKEND_PORT:-${BPORT:-8000}}"
FPORT="$(grep -E '^COX_EH_FRONTEND_PORT=' "${ENVSRC}" | tail -1 | cut -d= -f2 | tr -dc 0-9)"; FPORT="${UI_PORT:-${FPORT:-8080}}"
[ "${BPORT}" != "${FPORT}" ] || die "Backend and UI ports must differ (both ${BPORT})."
for p in "${BPORT}" "${FPORT}"; do
  if ! "${PYHOME}/bin/python3" -c "import socket,sys; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('0.0.0.0', int(sys.argv[1])))" "${p}" 2>/dev/null; then
    die "Port ${p} is still in use by another process. Find it with:  ps -ef | grep -E 'uvicorn|_spa_server' | grep -v grep
       stop it (kill <pid>), then run this script again. Nothing has been changed yet."
  fi
done
ok "ports ${BPORT} and ${FPORT} are free"

if [ -d "${TARGET}" ]; then
  if [ -n "${SETTINGS_FROM}" ] && [ ! -f "${TARGET}/.deploy-complete" ]; then
    # an earlier side-by-side attempt that did not finish: set it aside and
    # take the settings from SETTINGS_FROM again
    mv "${TARGET}" "${TARGET}.failed.${TS}"
    warn "unfinished earlier attempt moved to ${TARGET}.failed.${TS}"
  else
    BACKUP="${TARGET}.backup.${TS}"
    mv "${TARGET}" "${BACKUP}"
    ok "previous install kept at ${BACKUP}"
  fi
fi

# ---------------------------------------------------------------- 4. install files
say "Installing to ${TARGET}"
mkdir -p "${TARGET}"
( cd "${PKG}" && tar --exclude='./deploy/wheels' --exclude='./deploy/runtime' -cf - . ) | ( cd "${TARGET}" && tar -xf - )
mkdir -p "${TARGET}/deploy"
ok "release files copied"

# settings come from the previous copy of this install; on a first side-by-side
# install they come from SETTINGS_FROM instead
SRC="${BACKUP:-${SETTINGS_FROM}}"
if [ -n "${SRC}" ]; then
  say "Carrying over settings from ${SRC}"
  [ -f "${SRC}/.env" ] && cp -p "${SRC}/.env" "${TARGET}/.env" && ok ".env"
  for f in databases.yaml save_target.yml save_target.yaml email_defaults.yaml; do
    [ -f "${SRC}/config/${f}" ] && cp -p "${SRC}/config/${f}" "${TARGET}/config/${f}" && ok "config/${f}"
  done
  # any extra config file the old install had and this release does not
  for f in "${SRC}"/config/*; do
    [ -f "${f}" ] || continue
    b="$(basename "${f}")"
    [ -e "${TARGET}/config/${b}" ] || { cp -p "${f}" "${TARGET}/config/${b}"; ok "config/${b} (kept)"; }
  done
  [ -f "${SRC}/config/access_control.yaml" ] && cp -p "${SRC}/config/access_control.yaml" "${TARGET}/config/access_control.yaml.previous"
  for d in state logs; do
    [ -d "${SRC}/${d}" ] && { mkdir -p "${TARGET}/${d}"; cp -pR "${SRC}/${d}/." "${TARGET}/${d}/"; ok "${d}/"; }
  done
fi
[ -f "${TARGET}/.env" ] || { cp "${PKG}/deploy/env.example" "${TARGET}/.env"; ok "new .env from deploy/env.example"; }
chmod 600 "${TARGET}/.env"
# ports, and any absolute path that still points at the install the settings came from
"${PYHOME}/bin/python3" - "${TARGET}/.env" "${BPORT}" "${FPORT}" "${SETTINGS_FROM}" "${BACKUP}" "${TARGET}" <<'PYCODE'
import os, re, sys
env, bport, fport, *olds = sys.argv[1:]
target = olds.pop()
text = open(env).read()
for old in filter(None, olds):
    text = re.sub(re.escape(old.rstrip("/")) + r"(?=/|\s|$|[\"'])", target, text)
# addresses (base URL for links and the Glean Bridge, CORS origins, ...) follow the new ports
def _port(key):
    m = re.search(r"^%s=\s*(\d+)" % key, text, re.M)
    return m.group(1) if m else None
for key, default, new in (("COX_EH_FRONTEND_PORT", "8080", fport), ("COX_EH_PORT", "8000", bport)):
    oldp = _port(key) or default
    if oldp != new:
        text = re.sub(r"^((?:\w*(?:URL|ORIGIN|ORIGINS|HOST)\w*)=.*)$",
                      lambda m: re.sub(r"(https?://[^/\s,:\"']+):%s(?=[/\s,\"']|$)" % oldp, r"\g<1>:%s" % new, m.group(1)), text, flags=re.M)
for key, val in (("COX_EH_PORT", bport), ("COX_EH_FRONTEND_PORT", fport)):
    if re.search(r"^%s=" % key, text, re.M):
        text = re.sub(r"^%s=.*$" % key, "%s=%s" % (key, val), text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n%s=%s\n" % (key, val)
if re.search(r"^\s*COX_EH_DEMO\s*=\s*1", text, re.M) and os.environ.get("ALLOW_DEMO") != "1":
    sys.exit("\nERROR: COX_EH_DEMO=1 is set in %s - this server must use the real database.\n"
             "       Remove that line from the source .env and run the script again." % env)
open(env, "w").write(text)
PYCODE
ok "ports ${BPORT} (backend) and ${FPORT} (UI) written to .env"
chmod +x "${TARGET}"/bin/*.sh "${TARGET}"/deploy/*.sh 2>/dev/null || true

# ---------------------------------------------------------------- 5. virtualenv
say "Creating the virtualenv (offline)"
"${PYHOME}/bin/python3" -m venv "${TARGET}/venv"
"${TARGET}/venv/bin/python" -m pip install --quiet --no-index --find-links "${PKG}/deploy/wheels" \
  -r "${TARGET}/backend/requirements.txt" || die "Package install failed (see above)."
ok "$("${TARGET}/venv/bin/python" -m pip list 2>/dev/null | wc -l) packages installed"

# ---------------------------------------------------------------- 6. settings
say "Checking settings"
PY="${TARGET}/venv/bin/python"
"${PY}" - "${TARGET}" <<'PYCODE'
import re, secrets, sys
from pathlib import Path
import yaml
home = Path(sys.argv[1])
env = home / ".env"
text = env.read_text()
m = re.search(r"^COX_EH_JWT_SECRET=(.*)$", text, re.M)
cur = (m.group(1).strip().strip('"\'') if m else "")
if len(cur) < 32 or cur.upper().startswith("CHANGE"):
    new = secrets.token_urlsafe(48)
    text = re.sub(r"^COX_EH_JWT_SECRET=.*$", f"COX_EH_JWT_SECRET={new}", text, flags=re.M) if m else text.rstrip() + f"\nCOX_EH_JWT_SECRET={new}\n"
    env.write_text(text)
    print("    ok  generated COX_EH_JWT_SECRET (everyone signs in again once)")
else:
    print("    ok  COX_EH_JWT_SECRET already set")
# keep the server's user list, add the new allowed_domains setting if it is missing
prev = home / "config" / "access_control.yaml.previous"
if prev.exists():
    old = yaml.safe_load(prev.read_text()) or {}
    new = yaml.safe_load((home / "config" / "access_control.yaml").read_text()) or {}
    if "allowed_domains" not in old and "allowed_domains" in new:
        old["allowed_domains"] = new["allowed_domains"]
    (home / "config" / "access_control.yaml").write_text(yaml.safe_dump(old, sort_keys=False, allow_unicode=True))
    print("    ok  config/access_control.yaml kept from the previous install")
PYCODE

( cd "${TARGET}/backend" && COX_EH_CONFIG_DIR="${TARGET}/config" "${PY}" -c "import app.main" ) \
  || die "The application failed to import - your previous install is untouched at ${BACKUP:-<none>}; run deploy/rollback.sh"
ok "application imports cleanly"

say "Checking the sign-in database"
if ( set -a; . "${TARGET}/.env"; set +a; cd "${TARGET}" && COX_EH_CONFIG_DIR="${TARGET}/config" "${PY}" bin/_auth_tool.py doctor ); then
  :
else
  warn "people cannot sign in until the problem above is fixed (the app still starts)."
  warn "after fixing it:  bash ${TARGET}/bin/stop_all.sh && bash ${TARGET}/bin/start_all.sh"
fi

# ---------------------------------------------------------------- 7. start
say "Starting"
bash "${TARGET}/bin/start_all.sh"
set -a; . "${TARGET}/.env"; set +a
PORT="${COX_EH_PORT:-8000}"; UIPORT="${COX_EH_FRONTEND_PORT:-8080}"
for i in $(seq 1 30); do
  if "${PY}" -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:${PORT}/health', timeout=2).status==200 else 1)" 2>/dev/null; then
    ok "backend healthy on port ${PORT}"; HEALTHY=1; break
  fi
  sleep 2
done
[ "${HEALTHY:-0}" = "1" ] || { warn "backend did not answer /health in 60 s - check ${TARGET}/logs/backend.out"; exit 1; }
date > "${TARGET}/.deploy-complete"

HOST_FQDN="$(hostname -f 2>/dev/null || hostname)"
cat <<EOF

  Spectrum Resiliency Studio is running.
    UI      http://${HOST_FQDN}:${UIPORT}/
    API     http://${HOST_FQDN}:${PORT}/api/v1/
    Logs    ${TARGET}/logs/
    Stop    bash ${TARGET}/bin/stop_all.sh
    Start   bash ${TARGET}/bin/start_all.sh
    Status  bash ${TARGET}/bin/status.sh
EOF
[ -n "${BACKUP}" ] && echo "    Undo    INSTALL_NAME=${INSTALL_NAME} bash ${TARGET}/deploy/rollback.sh   (restores ${BACKUP})"
if [ -n "${SETTINGS_FROM}" ] && [ -z "${BACKUP}" ]; then
  echo "    Remove  bash ${TARGET}/bin/stop_all.sh && mv ${TARGET} ${TARGET}.removed.${TS}"
  echo
  echo "  ${SETTINGS_FROM} was only read and is still running on its own ports."
fi
echo
