#!/bin/bash
# SokoPulse daily routine: prices, ETF/fund NAVs, verification, dashboard.
cd "$(dirname "$0")" || exit 1
LOG="daily.log"
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') ==="
  /opt/homebrew/bin/python3 -m soko_pulse import-live
  /opt/homebrew/bin/python3 -m soko_pulse sync-all
  /opt/homebrew/bin/python3 -m soko_pulse etf-sync
  /opt/homebrew/bin/python3 -m soko_pulse verify
  /opt/homebrew/bin/python3 -m soko_pulse dashboard > /dev/null && echo "dashboard regenerated"
  echo ""
} >> "$LOG" 2>&1
