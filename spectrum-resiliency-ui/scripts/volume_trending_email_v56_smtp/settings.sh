# EDIE volume trending runtime settings - sourced by run.sh

# ---- Reporting / baseline windows ----
# Visible HTML/email trend window.
export VT_DAYS=7
# Stable anomaly baseline window. Target tables are queried for this many days.
export VT_BASELINE_DAYS=30
# Require at least this many eligible non-history observations before alerting.
export VT_BASELINE_MIN_OBSERVATIONS=5
export VT_MODE=daily

# ---- Audit / history-backfill awareness ----
export VT_AUDIT_HISTORY_ENABLED=1
export VT_AUDIT_REQUIRED=1
export VT_AUDIT_LOOKBACK_DAYS=30
export VT_AUDIT_TABLE=CHARTER.INFA_PROCESS_EXEC_AUDIT
export VT_TIMEZONE=America/New_York

# ---- Parallelism ----
export VT_MAX_PARALLEL=5

# ---- DB ----
export VT_CONNECTION=CHARTER_PEDW
export VT_ENV=PROD

# ---- Spectrum branding / report presentation ----
# Internal Spectrum-styled presentation. Replace with approved brand assets/colors if required.
export VT_BRAND_NAME="Spectrum"
export VT_BRAND_TAGLINE="CHARTER"
export VT_REPORT_NAME="EDIE Column-Level Volume Trending Report"
export VT_BRAND_NAVY="#061A2D"
export VT_BRAND_BLUE="#0073D1"
export VT_BRAND_CYAN="#00C7F2"
export VT_BRAND_GREEN="#67C93D"
export VT_BRAND_VIOLET="#7259FF"
export VT_DETAIL_PAGE_SIZE=1
export VT_CHART_MAX_SERIES=6

# ---- Trend fluctuation alerting ----
# Null/Negative/Zero: percentage-point deviation ABOVE the eligible 30-day average.
# ROWS: two-sided percent deviation from the eligible 30-day average.
# Object/metric overrides in tables.conf still take precedence.
export VT_FLUCTUATION_THRESHOLD_PCT=10
# Max alerts shown in quick-summary sections; all alerts are retained in object detail.
export VT_FLUCTUATION_SUMMARY_LIMIT=8  # detailed HTML can show more; email quick view caps at 5

# ---- Leadership highlights ----
# High peak values are contextual only (not failures). Show up to 3 stable objects
# with a peak Null/Negative/Zero percentage at or above this value.
export VT_EXEC_PEAK_WATCH_PCT=90
export VT_EXEC_PEAK_WATCH_LIMIT=3

# ---- Email / Spectrum SMTP relay ----
# Uses Python smtplib against the Spectrum relay rather than /usr/sbin/sendmail.
export VT_SMTP_HOST="142.136.234.140"
export VT_SMTP_PORT=25
export VT_SMTP_TIMEOUT=30
# auto = use STARTTLS when the relay advertises it; required = fail if unavailable; off = plain SMTP.
export VT_SMTP_STARTTLS="auto"

export VT_EMAIL_TO="DL-BIDay1Rpt-Dev@spectrum.com,Michael.Emry@spectrum.com,Jake.Edwards@spectrum.com,Jose.Arciaga@spectrum.com,C-Sriram.Kothandaraman@spectrum.com,C-Harshil.Joshi@spectrum.com,C-Sridevi.Somasekaran@spectrum.com"
export VT_EMAIL_CC=""
export VT_EMAIL_FROM="Resiliency_Team_DQ_Automation@spectrum.com"
export VT_SUBJECT="BI Reporting - Column-Level Volume Trending Report - $(date +%Y-%m-%d)"

# ---- Output ----
export VT_OUTPUT_HTML=/tmp/spectrum_edie_vt_email_$(date +%Y%m%d).html
export VT_DETAIL_HTML=/tmp/Spectrum_EDIE_Volume_Trending_Detail_$(date +%Y%m%d_%H%M%S).html

# Optional web URL used by the glowy OPEN HTML REPORT button.
# A hosted HTTP(S) URL is the most reliable option in Outlook and webmail.
# Example:
# export VT_DETAIL_REPORT_URL="https://internal-report-host/path/Spectrum_EDIE_Volume_Trending_Detail_$(date +%Y%m%d_%H%M%S).html"
export VT_DETAIL_REPORT_URL=""

export VT_LOG=/export/home/infa/cox-eh/logs/volume_trending.log
export VT_KEEP_HTML=1

# email | file_only
export VT_MODE_SEND=email
