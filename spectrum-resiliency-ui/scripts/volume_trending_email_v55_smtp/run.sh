#!/usr/bin/env bash
# Volume Trending v27 - Spectrum EDIE report + expanded HTML attachment + inline animated GIF assets.

set -uo pipefail
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
source "${SCRIPT_DIR}/settings.sh"

TABLES_CONF="${SCRIPT_DIR}/tables.conf"
while [ $# -gt 0 ]; do
    case "$1" in
        --file-only)   export VT_MODE_SEND=file_only ;;
        --tables)      TABLES_CONF="$2"; shift ;;
        --tables=*)    TABLES_CONF="${1#--tables=}" ;;
        -h|--help)
            head -22 "$0" | sed 's/^# \?//'
            exit 0 ;;
    esac
    shift
done
export VT_TABLES_CONF="$TABLES_CONF"

mkdir -p "$(dirname "$VT_LOG")"
echo "==== $(date) volume_trending start ====" >> "$VT_LOG"
echo "tables:$VT_TABLES_CONF report_days:$VT_DAYS baseline_days:$VT_BASELINE_DAYS audit_lookback:$VT_AUDIT_LOOKBACK_DAYS change_threshold:${VT_FLUCTUATION_THRESHOLD_PCT} parallel:$VT_MAX_PARALLEL send:$VT_MODE_SEND" >> "$VT_LOG"

VENV_PY="/export/home/infa/cox-eh/venv/bin/python3"
export PYTHONPATH="/home/infa/cox-eh/backend:${PYTHONPATH:-}"
export COX_EH_CONFIG_DIR="/export/home/infa/cox-eh/config"

if [ -f /export/home/infa/cox-eh/.env ]; then
    set -a
    # shellcheck disable=SC1091
    source /export/home/infa/cox-eh/.env
    set +a
fi

"$VENV_PY" "${SCRIPT_DIR}/build_report.py" > "$VT_OUTPUT_HTML" 2> >(tee -a "$VT_LOG" >&2)
RC=$?
if [ $RC -ne 0 ]; then
    echo "$(date) BUILD FAILED (exit $RC) - see $VT_LOG" >> "$VT_LOG"
    exit $RC
fi

if [ ! -s "$VT_DETAIL_HTML" ]; then
    echo "$(date) DETAIL REPORT MISSING: $VT_DETAIL_HTML" >> "$VT_LOG"
    exit 4
fi

echo "$(date) Email body: $VT_OUTPUT_HTML ($(wc -c < "$VT_OUTPUT_HTML") bytes)" >> "$VT_LOG"
echo "$(date) Detail HTML: $VT_DETAIL_HTML ($(wc -c < "$VT_DETAIL_HTML") bytes)" >> "$VT_LOG"

if [ "$VT_MODE_SEND" = "email" ]; then
    MIXED="====vt_mixed_$(date +%s)_$$===="
    RELATED="====vt_related_$(date +%s)_$$===="
    DETAIL_NAME="$(basename "$VT_DETAIL_HTML")"
    PULSE_GIF="${SCRIPT_DIR}/assets/spectrum_pulse.gif"
    WAVE_GIF="${SCRIPT_DIR}/assets/data_wave.gif"
    FAILED_GIF="${SCRIPT_DIR}/assets/failed_pulse.gif"

    for asset in "$PULSE_GIF" "$WAVE_GIF" "$FAILED_GIF"; do
        if [ ! -s "$asset" ]; then
            echo "$(date) INLINE ASSET MISSING: $asset" >> "$VT_LOG"
            exit 5
        fi
    done

    MIME_FILE="/tmp/spectrum_edie_vt_email_$(date +%Y%m%d_%H%M%S)_$$.eml"

    {
        echo "From: $VT_EMAIL_FROM"
        echo "To: $VT_EMAIL_TO"
        [ -n "${VT_EMAIL_CC:-}" ] && echo "Cc: $VT_EMAIL_CC"
        echo "Subject: $VT_SUBJECT"
        echo "MIME-Version: 1.0"
        echo "Content-Type: multipart/mixed; boundary=\"$MIXED\""
        echo ""

        # Email body + CID images belong in a multipart/related section.
        echo "--$MIXED"
        echo "Content-Type: multipart/related; boundary=\"$RELATED\""
        echo ""

        echo "--$RELATED"
        echo "Content-Type: text/html; charset=UTF-8"
        # The generated HTML is intentionally compact and can contain very long
        # physical lines. SMTP/Outlook transport is safest when the body is
        # base64 encoded (76-char MIME lines) rather than sent as raw 8bit HTML.
        # This prevents random tag/style corruption such as a visible </span>
        # or one percentage pill losing its formatting.
        echo "Content-Transfer-Encoding: base64"
        echo ""
        base64 "$VT_OUTPUT_HTML"
        echo ""

        echo "--$RELATED"
        echo "Content-Type: image/gif; name=\"spectrum_pulse.gif\""
        echo "Content-Disposition: inline; filename=\"spectrum_pulse.gif\""
        echo "Content-Transfer-Encoding: base64"
        echo "Content-ID: <vt-spectrum-pulse>"
        echo "X-Attachment-Id: vt-spectrum-pulse"
        echo ""
        base64 "$PULSE_GIF"
        echo ""

        echo "--$RELATED"
        echo "Content-Type: image/gif; name=\"data_wave.gif\""
        echo "Content-Disposition: inline; filename=\"data_wave.gif\""
        echo "Content-Transfer-Encoding: base64"
        echo "Content-ID: <vt-data-wave>"
        echo "X-Attachment-Id: vt-data-wave"
        echo ""
        base64 "$WAVE_GIF"
        echo ""

        echo "--$RELATED"
        echo "Content-Type: image/gif; name=\"failed_pulse.gif\""
        echo "Content-Disposition: inline; filename=\"failed_pulse.gif\""
        echo "Content-Transfer-Encoding: base64"
        echo "Content-ID: <vt-failed-pulse>"
        echo "X-Attachment-Id: vt-failed-pulse"
        echo ""
        base64 "$FAILED_GIF"
        echo ""
        echo "--$RELATED--"
        echo ""

        # Detailed interactive report remains a normal attachment.
        echo "--$MIXED"
        echo "Content-Type: text/html; name=\"$DETAIL_NAME\""
        echo "Content-Disposition: attachment; filename=\"$DETAIL_NAME\""
        echo "Content-Transfer-Encoding: base64"
        echo "Content-ID: <vt-detail-report>"
        echo "X-Attachment-Id: vt-detail-report"
        echo "Content-Location: $DETAIL_NAME"
        echo ""
        base64 "$VT_DETAIL_HTML"
        echo ""
        echo "--$MIXED--"
    } > "$MIME_FILE"

    echo "$(date) SMTP relay: ${VT_SMTP_HOST}:${VT_SMTP_PORT} from:$VT_EMAIL_FROM to:$VT_EMAIL_TO" >> "$VT_LOG"
    "$VENV_PY" "${SCRIPT_DIR}/smtp_send.py" "$MIME_FILE" 2> >(tee -a "$VT_LOG" >&2)
    SEND_RC=$?
    if [ $SEND_RC -ne 0 ]; then
        echo "$(date) SMTP SEND FAILED (exit $SEND_RC) - MIME retained at $MIME_FILE" >> "$VT_LOG"
        exit $SEND_RC
    fi

    rm -f "$MIME_FILE"
    echo "$(date) EMAIL SENT via ${VT_SMTP_HOST}:${VT_SMTP_PORT} from $VT_EMAIL_FROM to $VT_EMAIL_TO with attachment $DETAIL_NAME" >> "$VT_LOG"
fi

if [ "$VT_KEEP_HTML" != "1" ] && [ "$VT_MODE_SEND" = "email" ]; then
    rm -f "$VT_OUTPUT_HTML" "$VT_DETAIL_HTML"
fi

echo "==== $(date) volume_trending done ====" >> "$VT_LOG"
