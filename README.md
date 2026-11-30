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
  (GitHub Pages,      (8 tools: research,   (Lean 4 proofs of the
  auto-updated by     screening, proven     calculator math: allocation,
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

Eight tools expose the tracker to AI agents:
`list_stocks`, `stock_research`, `screen_value`, `fund_research`, `list_funds`,
`dividends_and_yield`, `run_verification`, `refresh_data`, plus calculation
tools `investment_math`, `plan_portfolio`, `dividend_plan`, `scenario_compare`,
`share_math` (backed by the Lean-verified spec).

### Adding the connector in Claude

1. Start the server (locally, or on your VPS):
   ```bash
   python3 -m soko_pulse.mcp_server --http --port 8807
   ```
2. Expose it over HTTPS. Local machine: Cloudflare quick tunnel
   (`cloudflared tunnel --url http://localhost:8807`) prints a
   `https://<random>.trycloudflare.com` URL. On a server with a domain,
   prefer a named tunnel or Caddy for a stable HTTPS endpoint.
3. In Claude (web or mobile): **Settings → Connectors → Add custom connector**,
   name it (e.g. "TZ stocks"), and paste the URL **with `/mcp` appended**:
   `https://<your-host>/mcp`
4. Claude will warn it "couldn't determine how this server signs in" — the
   server has no OAuth by design; choose **Continue anyway**.
5. Ask: *"What's CRDB's P/E?"*, *"Screen the DSE for value"*, or
   *"I have 2M TZS — how much capital do I need for a 50K gain in a month at 13%?"*

Note: Claude Free gates custom connectors by plan; the connector flow works
on paid plans. The tunnel URL changes on restart unless you use a named
tunnel or static server.

## Deployment

| Mode | Runs | Cost |
|---|---|---|
| Local (Mac) | cron `daily.sh` + tunnel for MCP | $0, needs Mac awake |
| GitHub Actions | pipeline daily; publishes dashboard to Pages | $0, always-on |
| GCP e2-micro | pipeline + 24/7 MCP server | $0 within always-free tier |

GCP quick start:
```bash
gcloud compute instances create sokopulse --machine-type=e2-micro \
  --zone=us-central1-f --image-family=debian-12 --image-project=debian-cloud
# then: clone repo, pip install -r requirements.txt, systemd unit for
# mcp_server --http, crontab for daily.sh, cloudflared or Caddy for HTTPS
```
