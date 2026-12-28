#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if [ -x ".venv/bin/python" ]; then
  PYTHON=".venv/bin/python"
fi

{
  printf '=== %s ===\n' "$(date '+%Y-%m-%d %H:%M:%S')"
  "$PYTHON" -m soko_pulse import-live
  "$PYTHON" -m soko_pulse sync-all
  "$PYTHON" -m soko_pulse etf-sync
  "$PYTHON" -m soko_pulse verify
  SKIP_BROWSER=1 "$PYTHON" -m soko_pulse dashboard
  printf '\n'
} >> daily.log 2>&1
