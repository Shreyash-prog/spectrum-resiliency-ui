#!/usr/bin/env bash
# =============================================================================
# daily_run_wrapper.sh
# =============================================================================
# Orchestrates the daily volume-trending refresh:
#
#   1. Run daily_run_check.py  -> rewrites tables.conf with the extracts whose
#      incremental load (EH + S3) is complete for today.
#   2. If tables.conf has at least one DATA line, run run.sh.
#      If tables.conf has no data lines (only header/comments/blank), SKIP
#      run.sh entirely - run.sh cannot cleanly handle an empty table list
#      (build_report.py would produce an empty report and run.sh would either
#      exit 4 on the missing detail HTML or email a meaningless report).
#
# Scheduling: this wrapper is invoked THREE times a day by cron/scheduler at
# 10:00, 15:00, 18:00. Each invocation performs one check+refresh cycle. The
# wrapper does NOT sleep/loop across the day - the scheduler owns the timing.
# (A one-shot wrapper is safer than a long-running daemon: no drift, restart is
# trivial, and a missed slot is just a missed cron line.) See CRON block below.
#
# Logging: everything goes to the SAME log file run.sh uses ($VT_LOG, defined in
# settings.sh), so the wrapper log and run.sh log are one file and the wrapper
# log shows run.sh's output inline.
#
# Exit codes:
#   0  cycle completed (run.sh ran and succeeded, OR was correctly skipped)
#   2  environment/setup error (missing files, settings.sh, python, etc.)
#   3  daily_run_check.py failed
#   5  run.sh failed
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# --- Locate companion scripts -------------------------------------------------
SETTINGS_SH="${SCRIPT_DIR}/settings.sh"
RUN_SH="${SCRIPT_DIR}/run.sh"
DAILY_CHECK="${SCRIPT_DIR}/daily_run_check.py"
TABLES_CONF="${SCRIPT_DIR}/tables.conf"

# daily_run_check.py connects through the framework's own registry (app.database),
# exactly like build_report.py. It therefore needs the SAME environment run.sh
# sets up before calling build_report.py:
#   * PYTHONPATH        so `import app.database` resolves
#   * COX_EH_CONFIG_DIR so the framework finds its connection config
#   * cox-eh/.env       so the framework's password_env vars are populated
# No Oracle credentials are handled by this wrapper anymore.
COX_EH_HOME="/export/home/infa/cox-eh"
COX_EH_BACKEND="/home/infa/cox-eh/backend"          # matches run.sh PYTHONPATH
COX_EH_CONFIG="${COX_EH_HOME}/config"
COX_EH_ENV="${COX_EH_HOME}/.env"

# Python interpreter: prefer the cox-eh venv (same one run.sh uses), fall back
# to python3 on PATH.
VENV_PY="${COX_EH_HOME}/venv/bin/python3"
PY_BIN="$VENV_PY"
[ -x "$PY_BIN" ] || PY_BIN="$(command -v python3 || true)"

# --- Source settings.sh to obtain VT_LOG (the shared log path) ---------------
# We source it so the wrapper writes to EXACTLY the file run.sh writes to.
if [ ! -f "$SETTINGS_SH" ]; then
    echo "FATAL: settings.sh not found at $SETTINGS_SH" >&2
    exit 2
fi
# shellcheck disable=SC1090
source "$SETTINGS_SH"

if [ -z "${VT_LOG:-}" ]; then
    echo "FATAL: VT_LOG is not defined by settings.sh; cannot determine shared log path" >&2
    exit 2
fi

mkdir -p "$(dirname "$VT_LOG")"

# --- Logging helper: every line lands in the shared VT_LOG -------------------
log() {
    # [WRAPPER] tag distinguishes wrapper lines from run.sh's own lines in the
    # shared file. run.sh already timestamps with $(date); we match that style.
    echo "$(date) [WRAPPER] $*" >> "$VT_LOG"
}

log "==== daily_run_wrapper start (pid $$) ===="
log "script_dir=$SCRIPT_DIR tables_conf=$TABLES_CONF"

# --- Preflight checks --------------------------------------------------------
fail_setup() { log "FATAL(setup): $*"; log "==== daily_run_wrapper aborted ===="; exit 2; }

[ -n "$PY_BIN" ] && [ -x "$PY_BIN" ] || fail_setup "python3 not found (looked for $VENV_PY then PATH)"
[ -f "$DAILY_CHECK" ]                || fail_setup "daily_run_check.py not found at $DAILY_CHECK"
[ -f "$RUN_SH" ]                     || fail_setup "run.sh not found at $RUN_SH"
[ -d "$COX_EH_BACKEND" ]             || fail_setup "cox-eh backend dir not found at $COX_EH_BACKEND"

# --- Set up the framework environment (same as run.sh does for build_report.py)
# daily_run_check.py imports app.database and lets the framework own the Oracle
# connection + credentials. We provide PYTHONPATH, COX_EH_CONFIG_DIR and source
# cox-eh/.env so the framework's password_env vars are populated. No Oracle
# credentials are read or logged by this wrapper.
export PYTHONPATH="${COX_EH_BACKEND}:${PYTHONPATH:-}"
export COX_EH_CONFIG_DIR="$COX_EH_CONFIG"

if [ -f "$COX_EH_ENV" ]; then
    set -a
    # shellcheck disable=SC1090
    source "$COX_EH_ENV"
    set +a
    log "framework env loaded: PYTHONPATH(+backend) COX_EH_CONFIG_DIR=$COX_EH_CONFIG_DIR env_file=$COX_EH_ENV"
else
    # Not fatal: the framework may pick up secrets another way, but warn loudly.
    log "WARN: cox-eh .env not found at $COX_EH_ENV - relying on ambient env for framework secrets"
fi

# =============================================================================
# STEP 1 - daily_run_check.py rewrites tables.conf
# =============================================================================
log "STEP 1: running daily_run_check.py"

# Capture the checker's stdout+stderr into the shared log while it runs.
# We do NOT use 'set -e'; we inspect the exit code explicitly.
"$PY_BIN" "$DAILY_CHECK" \
    --tables-conf "$TABLES_CONF" \
    --cfg-table "${CFG_TABLE:-CHARTER.INFA_PROCESS_METADATA_CFG}" \
    >> "$VT_LOG" 2>&1
CHECK_RC=$?

if [ $CHECK_RC -ne 0 ]; then
    log "daily_run_check.py FAILED (exit $CHECK_RC) - tables.conf may be unchanged; NOT running run.sh"
    log "==== daily_run_wrapper done (rc=3) ===="
    exit 3
fi
log "STEP 1: daily_run_check.py completed OK"

# =============================================================================
# STEP 2 - decide whether to run run.sh
# =============================================================================
# tables.conf is "empty of data" when it has zero non-comment, non-blank lines.
# Count data lines robustly (ignore CRLF, comments, whitespace-only lines).
count_data_lines() {
    # tr -d '\r' strips CRLF; grep keeps lines that are not blank and not '#...'
    tr -d '\r' < "$TABLES_CONF" 2>/dev/null \
        | grep -vE '^[[:space:]]*($|#)' \
        | grep -c .
}

if [ ! -f "$TABLES_CONF" ]; then
    log "tables.conf does not exist after check - treating as empty; SKIPPING run.sh"
    log "==== daily_run_wrapper done (rc=0, skipped) ===="
    exit 0
fi

DATA_LINES="$(count_data_lines)"
log "STEP 2: tables.conf data lines = $DATA_LINES"

if [ "$DATA_LINES" -eq 0 ]; then
    log "No extracts complete for today -> tables.conf empty -> SKIPPING run.sh (nothing to report)"
    log "==== daily_run_wrapper done (rc=0, skipped) ===="
    exit 0
fi

# =============================================================================
# STEP 3 - run.sh (only reached when there is at least one extract to report)
# =============================================================================
log "STEP 3: running run.sh with $DATA_LINES table(s)"

# run.sh writes its own lines to $VT_LOG directly (it sources the same settings.sh).
# To ALSO capture anything run.sh emits on stdout/stderr into the shared log
# (belt and suspenders), redirect its fds to the log as well.
bash "$RUN_SH" >> "$VT_LOG" 2>&1
RUN_RC=$?

if [ $RUN_RC -ne 0 ]; then
    log "run.sh FAILED (exit $RUN_RC)"
    log "==== daily_run_wrapper done (rc=5) ===="
    exit 5
fi

log "run.sh completed OK"
log "==== daily_run_wrapper done (rc=0) ===="
exit 0

# =============================================================================
# CRON (install with `crontab -e` for the infa service account).
# Times are the server's local timezone. Adjust the paths to the deploy dir.
# The wrapper is one-shot; cron fires it three times a day.
#
#   0 10 * * *  /path/to/daily_run_wrapper.sh   # 10:00
#   0 15 * * *  /path/to/daily_run_wrapper.sh   # 15:00
#   0 18 * * *  /path/to/daily_run_wrapper.sh   # 18:00
#
# If run.sh must send email, ensure the cron environment provides whatever
# settings.sh / cox-eh .env supply (cron has a minimal env). This wrapper already
# sources settings.sh (VT_LOG + email vars) and cox-eh/.env, and exports
# PYTHONPATH + COX_EH_CONFIG_DIR, so both the metadata check (app.database) and
# run.sh/build_report.py have the environment they need.
# =============================================================================
