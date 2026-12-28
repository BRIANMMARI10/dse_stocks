# SokoPulse

A verified data-and-reasoning layer for the Dar es Salaam Stock Exchange:
32 listed securities, company fundamentals from published filings, fund/ETF
NAVs, a formally verified financial calculator, and an MCP server that lets
AI agents query all of it.

* Soko (Kiswahili: market) + pulse — the daily heartbeat of the exchange.

## Architecture

```
            ┌── DATA SOURCES ──────────────────────────────────┐
            │ iTrust Finance API     daily EOD prices, 32 tickers
            │ Company investor pages  CRDB/NMB quarterly BoT-format
            │                         statements (scraped + parsed)
            │ africanexponent.com     audited FY figures, page-cited
            │ africanfinancials.com   report documents + summaries
            │ NavViewTZ               ETF NAV/premium + unit-trust funds
            │ tanzaniainvest etc.     cross-check sources
            └──────────────┬───────────────────────────────────┘
                           │
              ┌────────────▼────────────┐
              │  PIPELINE (soko_pulse)  │
              │  import-live  prices    │
              │  sync-all     filings   │──► scrapers / AI extraction
              │  etf-sync     funds     │    (GLM-5.3 text, Nemotron-VL
              │  verify       gate      │     vision via Baseten)
              └────────────┬────────────┘
                           │
              ┌────────────▼────────────┐
              │  data/dse.db (SQLite)   │
              │  prices · fundamentals  │
              │  dividends · funds ·    │
              │  fund_nav               │
              └────────────┬────────────┘
                           │
        ┌──────────────────┼──────────────────────┐
        ▼                  ▼                      ▼
  dashboard.html      MCP server            formal/Financial.lean
  (GitHub Pages,      (13 tools: research,   (Lean 4 proofs of the
  auto-updated by     screening, technical,  calculator math: allocation,
  GitHub Actions)     calculator, verify)   fees, break-even, compounding)
```

### Trust chain

Every number is either (a) transcribed from a primary filing with a citation,
(b) derived from such numbers by code whose formulas are machine-checked in
Lean 4, or (c) flagged as unverified. A daily verification pass re-checks
prices against the live feed and all stored arithmetic for internal
consistency; failures surface as FAIL lines rather than silent corruption.

### Verification layers

1. **Consistency** (`verify.py`) — EPS×shares≈net income, equity≤assets,
   printed-ratio cross-checks, prices vs live feed.
2. **AI cross-checking** (`ai_sync.py`) — LLM extraction must agree with
   independently stored figures before anything is written.
3. **Formal proofs** (`formal/Financial.lean`) — Lean 4 theorems over exact
   rationals: allocation splits sum to capital, fees scale linearly,
   break-even = price × (1+fee), and `required_capital` is the true inverse
   of discrete monthly compounding. Build: `cd formal && lake build Financial`.

## MCP server

Thirteen read-only tools expose the tracker to AI agents:
`list_stocks`, `stock_research`, `technical_analysis`, `screen_value`,
`fund_research`, `list_funds`, `dividends_and_yield`, `run_verification`,
plus calculation tools `investment_math`, `plan_portfolio`, `dividend_plan`,
`scenario_compare`, and `share_math`.

The server is intentionally read-only. Daily refreshes run in GitHub Actions,
which commits a validated `data/dse.db` plus `data/manifest.json`; the VM’s
systemd timer downloads that publication, verifies its SHA-256 and SQLite
integrity, and atomically swaps it into place.

### Historical backfill

iTrust keeps an archive of daily market-wrap PDFs. To backfill every available
trading day from that archive:

```bash
python3 -m soko_pulse backfill-prices
```

The parser accepts the stable six- and seven-column report layouts and skips
older ambiguous five-column layouts rather than inventing prices. Reruns are
idempotent; use `--force` to refresh an already imported date.

### Adding the connector in Claude

1. Start the server on the VM:
   ```bash
   python3 -m soko_pulse.mcp_server --http --host 127.0.0.1 --port 8807
   ```
2. Expose it through Caddy or another HTTPS reverse proxy. The deployed
   configuration uses `deploy/Caddyfile`.
3. In Claude (web or mobile): **Settings → Connectors → Add custom connector**,
   name it (e.g. "TZ stocks"), and paste the URL **with `/mcp` appended**:
   `https://<your-host>/mcp`
4. Claude will warn it "couldn't determine how this server signs in" — the
   public connector has no OAuth by design; choose **Continue anyway**.
5. Ask: *"What's CRDB's P/E?"*, *"Screen the DSE for value"*, or *"Run a
   technical analysis on NMB"*.

Note: Claude Free gates custom connectors by plan; the connector flow works
on paid plans. The VM endpoint is read-only, so Claude cannot trigger data
refreshes or modify the database.

## Deployment

| Mode | Runs | Cost |
|---|---|---|
| Local (Mac) | `daily.sh` + local MCP for development | $0, needs Mac awake |
| GitHub Actions + GCP e2-micro | Actions update/validate/commit data; VM serves read-only MCP 24/7 | $0 within always-free tier |

GCP deployment used by this project:

```bash
gcloud compute instances create tz-stock --machine-type=e2-micro \
  --zone=us-central1-c --image-family=debian-13 \
  --image-project=debian-cloud --tags=sokopulse-mcp
gcloud compute firewall-rules create allow-sokopulse-http-https \
  --network=default --direction=INGRESS --action=ALLOW \
  --rules=tcp:80,tcp:443 --source-ranges=0.0.0.0/0 \
  --target-tags=sokopulse-mcp
```

On the VM:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo install -m 0644 deploy/sokopulse.service /etc/systemd/system/
sudo install -m 0644 deploy/sokopulse-sync.service /etc/systemd/system/
sudo install -m 0644 deploy/sokopulse-sync.timer /etc/systemd/system/
sudo install -m 0644 deploy/Caddyfile /etc/caddy/Caddyfile
sudo systemctl daemon-reload
sudo systemctl enable --now sokopulse.service caddy.service
sudo systemctl enable --now sokopulse-sync.timer
```

`deploy/sync_data.py` downloads `data/manifest.json` and `data/dse.db` from
GitHub, verifies the SHA-256, opens the candidate database read-only, checks
SQLite integrity and required tables, refuses rollbacks to an older price
date, keeps seven local backups, and atomically replaces the live database.

## Testing

Install the dev dependency and run the suite:

```bash
pip install -r requirements.txt -r requirements-dev.txt
python3 -m pytest -q
```

Tests use temporary SQLite databases, generated PDFs, and a local HTTP server
for deployment checks; no live market feeds or production database are
touched. `SOKOPULSE_DB_PATH` and `SOKOPULSE_DASHBOARD_PATH` point CLI and
dashboard tests at temporary files. The `tests` workflow runs the suite on
every push/PR, and the daily workflow runs it before importing live data.
