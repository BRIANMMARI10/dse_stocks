# SokoPulse

Daily investment tracker for the Dar es Salaam Stock Exchange (DSE) — prices,
fundamentals, computed ratios (P/E, P/B, ROE, margins, debt/capital), dividends,
ETF NAVs/premiums and unit-trust funds, with AI-assisted statement extraction
and an automated daily verification pass.

Named from *Soko* (Kiswahili: market) + pulse — the daily heartbeat of the market.

## Data sources
- iTrust Finance API — daily EOD prices, all 32 DSE securities (works worldwide)
- Company published statements — CRDB/NMB quarterly BoT-format PDFs (parsed),
  Vodacom/TBL/TPCC interim + annual reports
- africanexponent.com — sourced audited FY figures for 16 listed companies
- NavViewTZ — ETF NAV/premium/AUM and iTrust unit-trust fund data
- Baseten AI (GLM-5.3 text, Nemotron-3.5-VL vision) — statement extraction with
  validation and cross-checking

## Setup
```bash
pip3 install -r requirements.txt
echo "b10_..." > .api_key            # Baseten key for AI extraction (optional)
python3 -m soko_pulse init
```

## Daily use
```bash
python3 -m soko_pulse import-live    # today's prices (all 32 tickers)
python3 -m soko_pulse etf-sync      # ETF + fund NAVs
python3 -m soko_pulse verify        # accuracy gate
python3 -m soko_pulse dashboard     # regenerate + open the UI
```
`daily.sh` runs all four; cron: `0 17 * * 1-5 <path>/daily.sh`.

## Quarterly
```bash
python3 -m soko_pulse crdb-sync && python3 -m soko_pulse nmb-sync
python3 -m soko_pulse.ai_sync sync TICKER --pdf reports/<file>.pdf
python3 -m soko_pulse div TICKER --dps X --ex-date YYYY-MM-DD
python3 -m soko_pulse fund TICKER --period-end YYYY-MM-DD --eps ... # manual entry
```

## Explore
```bash
python3 -m soko_pulse list
python3 -m soko_pulse show CRDB --history 10
python3 -m soko_pulse fund-show VERTEX-ETF
python3 -m soko_pulse.ai_sync audit   # AI cross-check vs stored values
```

## MCP server (ask an AI agent about your stocks)
Tools: list_stocks, stock_research, screen_value, fund_research, list_funds,
dividends_and_yield, run_verification, refresh_data.

Claude Desktop / Claude Code (local):
```json
{"mcpServers": {"sokopulse": {
  "command": "/opt/homebrew/bin/python3",
  "args": ["-m", "soko_pulse.mcp_server"],
  "cwd": "/Users/brianmmari/Downloads/soko-pulse"}}}
```

Phone (remote MCP): run `python3 -m soko_pulse.mcp_server --http --port 8807`,
expose via `cloudflared tunnel --url http://localhost:8807`, add the URL in
Claude mobile → Settings → Connectors. Then just text: "what should I invest in?"

## Formal verification (Lean 4)
`formal/Financial.lean` contains machine-checked proofs of the calculator's
math: allocation splits sum to capital, fees scale linearly, break-even
= price × (1+fee), and required_capital is the true inverse of discrete
monthly compounding. Build:

```bash
cd formal && lake build Financial
```

If it compiles, the formulas in `soko_pulse/calc.py` match the proven spec —
the numeric `#eval` cross-check vectors must equal Python's outputs.
