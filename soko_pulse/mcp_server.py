"""SokoPulse MCP server — exposes the tracker to AI agents.

Run locally (stdio) for Claude Desktop / Claude Code:
    python3 -m soko_pulse.mcp_server

Run as remote HTTP (for phone clients) once deployed:
    python3 -m soko_pulse.mcp_server --http --port 8807
"""
import argparse
import json
import os
import sys

from mcp.server.fastmcp import FastMCP

from . import calc, db, funds_fetch, ratios, verify

from mcp.server.transport_security import TransportSecuritySettings

_allowed_hosts = [
    host.strip()
    for host in os.environ.get(
        "SOKOPULSE_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*"
    ).split(",")
    if host.strip()
]

mcp = FastMCP(
    "sokopulse",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts,
    ),
)


def _conn():
    return db.connect(readonly=True)


@mcp.tool()
def list_stocks() -> str:
    """All tracked DSE tickers with latest price, fundamentals vintage and P/E."""
    conn = _conn()
    rows = conn.execute(
        """SELECT p.ticker, p.date, p.close, f.period_end, f.period_type, f.eps
           FROM latest_prices p LEFT JOIN latest_fundamentals f ON f.ticker=p.ticker
           ORDER BY p.ticker"""
    ).fetchall()
    out = [f"{'Ticker':<10}{'Close':>10}{'P/E':>8}  Price date  Fundamentals as of"]
    for t, price_date, close, pe_d, pt, eps in rows:
        pe = f"{close/eps:,.1f}" if eps and eps > 0 and close else "—"
        ptype = pt or "—"
        out.append(
            f"{t:<10}{close or 0:>10,.0f}{pe:>8}  {price_date or '—'}    {pe_d or '—'}  [{ptype}]"
        )
    return "\n".join(out)


@mcp.tool()
def stock_research(ticker: str) -> str:
    """Deep research view for one DSE stock: price, P/E, P/B, ROE, margins,
    debt/capital, dividend yield, bid/ask, plus recent price history."""
    conn = _conn()
    m = ratios.latest_metrics(conn, ticker.upper())
    lines = [ratios.format_metrics(m), ""]
    hist = ratios.history(conn, ticker.upper(), 10)
    if hist:
        lines.append("Recent sessions (date, close, volume):")
        for r in reversed(hist):
            vol = f"{r['volume']:,.0f}" if r["volume"] else "—"
            lines.append(f"  {r['date']}  {r['close']:>10,.0f}  vol {vol}")
    return "\n".join(lines)


@mcp.tool()
def screen_value() -> str:
    """Compare all stocks by valuation: P/E, P/B, ROE, profit margin, dividend
    yield, data vintage — the table used for stock-picking analysis."""
    conn = _conn()
    rows = conn.execute(
        """SELECT p.ticker, p.date, p.close, f.period_end, f.period_type, f.eps, f.bvps, f.net_income,
                  f.total_equity, f.revenue,
                  (SELECT SUM(dps) FROM dividends d WHERE d.ticker=p.ticker
                   AND d.ex_date >= date('now','-1 year')
                   AND d.ex_date <= date('now'))
           FROM latest_prices p LEFT JOIN latest_fundamentals f ON f.ticker=p.ticker
           ORDER BY p.ticker"""
    ).fetchall()
    out = [
        f"{'Ticker':<10}{'Close':>9}{'P/E':>7}{'P/B':>6}{'ROE%':>7}{'Mgn%':>7}"
        f"{'DivY%':>7}  Price date  Vintage   Flags"
    ]
    for t, price_date, close, pe_d, pt, eps, bvps, ni, eq, rev, dps in rows:
        if close is None:
            continue
        pe = close / eps if eps is not None and eps > 0 else None
        pb = close / bvps if bvps is not None and bvps > 0 else None
        roe = ni / eq * 100 if eq is not None and eq > 0 and ni is not None else None
        mgn = ni / rev * 100 if rev is not None and ni is not None else None
        dy = dps / close * 100 if dps is not None and close else None
        f = lambda v: f"{v:,.1f}" if v is not None else "—"
        ptype = pt or "—"
        flags = []
        if eq is not None and eq < 0:
            flags.append("negative equity")
        if ni is not None and ni < 0:
            flags.append("loss-making")
        out.append(
            f"{t:<10}{close:>9,.0f}{f(pe):>7}{f(pb):>6}{f(roe):>7}{f(mgn):>7}"
            f"{f(dy):>7}  {price_date}  [{ptype}]  {'; '.join(flags)}"
        )
    return "\n".join(out)


@mcp.tool()
def fund_research(ticker: str) -> str:
    """ETF or unit-trust details: NAV, price-vs-NAV premium, 12m return, AUM,
    fee, minimum, manager."""
    conn = _conn()
    return funds_fetch.show(conn, ticker.upper())


@mcp.tool()
def list_funds() -> str:
    """All tracked ETFs and unit-trust funds with their key numbers."""
    conn = _conn()
    out = [f"{'Ticker':<16}{'Type':<12}{'NAV':>10}{'12m%':>8}{'AUM(B)':>8}{'Fee%':>6}"]
    for f in conn.execute("SELECT * FROM funds ORDER BY fund_type, ticker"):
        n = conn.execute(
            "SELECT * FROM fund_nav WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (f["ticker"],)).fetchone()
        nav = f"{n['nav_per_unit']:,.0f}" if n and n["nav_per_unit"] else "—"
        r1 = f"{n['ret_1y_pct']:+.1f}" if n and n["ret_1y_pct"] is not None else "—"
        aum = f"{n['aum']/1e9:,.1f}" if n and n["aum"] else "—"
        fee = f"{f['mgmt_fee_pct']:.2f}" if f["mgmt_fee_pct"] else "—"
        out.append(f"{f['ticker']:<16}{f['fund_type'] or '':<12}{nav:>10}{r1:>8}{aum:>8}{fee:>6}")
    return "\n".join(out)


@mcp.tool()
def dividends_and_yield(ticker: str) -> str:
    """Dividend history and trailing yield for a ticker."""
    conn = _conn()
    rows = conn.execute(
        """SELECT ex_date, dps, paid_date FROM dividends
           WHERE ticker=? AND ex_date <= date('now') ORDER BY ex_date DESC""",
        (ticker.upper(),),
    ).fetchall()
    if not rows:
        return f"No dividends recorded for {ticker.upper()}"
    p = conn.execute("SELECT close FROM latest_prices WHERE ticker=?",
                     (ticker.upper(),)).fetchone()
    ttm = conn.execute(
        """SELECT SUM(dps) FROM dividends
           WHERE ticker=? AND ex_date >= date('now','-1 year')
             AND ex_date <= date('now')""",
        (ticker.upper(),),
    ).fetchone()[0]
    out = [f"{ticker.upper()} dividends (ex-date, TZS/share, paid):"]
    for r in rows:
        out.append(f"  {r['ex_date']}  {r['dps']:>8,.0f}  {r['paid_date'] or '—'}")
    if ttm and p and p["close"]:
        out.append(f"TTM DPS {ttm:,.0f} -> yield {ttm/p['close']*100:.2f}% at close {p['close']:,.0f}")
    return "\n".join(out)


@mcp.tool()
def run_verification() -> str:
    """Run the data-accuracy checks (prices vs live feed, fundamentals
    consistency, funds sanity) and return the report."""
    conn = _conn()
    results = verify.verify(conn)
    return "\n".join(f"[{lvl}] {msg}" for lvl, msg in results)


@mcp.tool()
def technical_analysis(ticker: str, window: int = 20) -> str:
    """Price-only technical summary for one DSE ticker: recent trend, returns,
    volatility, drawdown, and liquidity. Reports insufficient history instead
    of inventing indicators."""
    conn = _conn()
    return ratios.technical(conn, ticker.upper(), window)


@mcp.tool()
def investment_math(capital_tzs: float, target_gain_tzs: float,
                    annual_rate_pct: float, horizon_months: int) -> str:
    """Exact math: how much capital is needed to earn target_gain_tzs at
    annual_rate_pct over horizon_months (and what full capital would earn).
    ALWAYS use this for return/position-size arithmetic instead of mental math."""
    r = calc.required_capital(capital_tzs, target_gain_tzs, annual_rate_pct, horizon_months)
    return json.dumps(r, indent=1)


@mcp.tool()
def plan_portfolio(capital_tzs: float, allocation: str) -> str:
    """Turn an allocation like 'CRDB:40,NMB:25,TBL:20,CASH:15' into exact TZS
    amounts, whole-share counts at latest closes, and estimated fees."""
    r = calc.plan_portfolio(capital_tzs, allocation)
    return json.dumps(r, indent=1)


@mcp.tool()
def dividend_plan(capital_tzs: float, ticker: str) -> str:
    """If you buy capital_tzs of ticker today: shares, expected annual dividend
    TZS from the last declared DPS, yield on cost, and historic payout months."""
    r = calc.dividend_plan(capital_tzs, ticker)
    return json.dumps(r, indent=1)


@mcp.tool()
def scenario_compare(capital_tzs: float, horizon_months: int,
                     mmf_rate_pct: float, bond_rate_pct: float,
                     equity_return_pct: float) -> str:
    """Compare expected outcomes across money-market, fixed income and equity
    at rates you supply. Rates must come from the user or current market data,
    never invented."""
    r = calc.compare_scenarios(capital_tzs, horizon_months, mmf_rate_pct,
                               bond_rate_pct, equity_return_pct)
    return json.dumps(r, indent=1)


@mcp.tool()
def share_math(ticker: str, shares: int) -> str:
    """Exact cost, fees and break-even sell price for buying N shares."""
    r = calc.share_math(ticker, shares)
    return json.dumps(r, indent=1)


@mcp.prompt()
def investment_review() -> str:
    """Guided portfolio review prompt for the agent."""
    return (
        "Act as a Tanzanian stock-market analyst using SokoPulse data. "
        "1) Call run_verification first and disclose any failures, warnings, or stale data. "
        "2) Call screen_value to compare all DSE stocks, comparing within sector where possible. "
        "3) For promising names, call stock_research and technical_analysis; do not recommend a "
        "stock when valuation, fundamentals, or trading history are insufficient. "
        "4) Call list_funds for fund alternatives. "
        "5) Summarise: qualified picks with reasoning from the actual numbers, the best fund "
        "alternative, key risks including liquidity and data vintage, and remind the user this "
        "is analysis, not licensed financial advice. Say explicitly when no qualifying pick exists."
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--http", action="store_true", help="run as streamable-HTTP server")
    ap.add_argument("--host", default="0.0.0.0", help="HTTP bind address")
    ap.add_argument("--port", type=int, default=8807)
    args = ap.parse_args()
    if args.http:
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()