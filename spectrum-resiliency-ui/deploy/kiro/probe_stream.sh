#!/usr/bin/env bash
# Captures a real sample of Kiro's stream-json output (and proves Spectrum's MCP tools load) so the step display can be checked.
# Usage:  bash deploy/kiro/probe_stream.sh <kiro-home-folder-of-a-signed-in-person> [out-file]
#   e.g.  bash deploy/kiro/probe_stream.sh /export/home/infa/spectrum-one-data/kiro/users/<hash>/home
# It runs ONE short prompt that asks Kiro to call the `plan` tool, in a throwaway work folder, read-only. It spends a few Kiro credits.
set -u
KHOME="${1:?give the person's Kiro home folder (…/kiro/users/<hash>/home)}"
OUT="${2:-/tmp/kiro_stream_sample_$(date +%Y%m%d_%H%M%S).jsonl}"
BIN="${SO_KIRO_BIN:-/opt/kiro-cli/bin/kiro-cli}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
W="$(mktemp -d /tmp/kiro_stream_work.XXXXXX)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/.kiro/settings"
cat > "$W/.kiro/settings/mcp.json" <<EOF
{"mcpServers":{"spectrum":{"command":"$PY","args":["-c","import os,sys,runpy;os.chdir(sys.argv[1]);sys.argv=['mcp_server'];runpy.run_module('app.copilot.mcp_server',run_name='__main__')","$ROOT/backend"],
 "env":{"PYTHONPATH":"$ROOT/backend","SO_MCP_ACTOR":"probe","SO_MCP_ENV":"DEV","SO_DEMO":"${SO_DEMO:-1}"}}}}
EOF
cd "$W" || exit 1
HOME="$KHOME" XDG_DATA_HOME="$KHOME/.local/share" XDG_CONFIG_HOME="$KHOME/.config" XDG_CACHE_HOME="$KHOME/.cache" XDG_STATE_HOME="$KHOME/.local/state" NO_COLOR=1 TERM=dumb \
  "$BIN" chat --no-interactive --trust-workspace --require-mcp-startup --trust-tools=@spectrum --output-format stream-json \
  "Call the spectrum tool 'plan' with steps ['say hello'] and intent 'probe', then call 'find_tables' with words 'account', then reply with the single word DONE." \
  > "$OUT" 2> "$OUT.err"
echo "exit code: $?"
echo "sample: $OUT   (stderr: $OUT.err)"
echo "--- first 40 lines"; head -n 40 "$OUT" | cut -c1-300
echo "--- event kinds seen"; grep -o '"sessionUpdate":"[a-z_]*"' "$OUT" | sort | uniq -c

