import datetime
import re
from typing import List, Tuple, Optional

from . import db, itrust_fetch, funds_fetch, ratios


def _check(results: List[Tuple[str, str]], level: str, msg: str) -> None:
    results.append((level, msg))


def verify_prices(conn, r):
    try:
        live = {x["ticker"]: x for x in itrust_fetch.fetch_summary()}
    except Exception as e:
        _check(r, "WARN", f"prices: could not reach iTrust feed ({e})")
        return
    if not live:
        _check(r, "WARN", "prices: iTrust feed returned no tickers")
        return
    stored = {row["ticker"]: row for row in conn.execute("SELECT * FROM latest_prices")}
    stored_dates = {row["date"] for row in stored.values()}
    # Phase 1 fix: detect duplicate/spurious sessions (e.g. 2026-12-25 Christmas session
    # where all tickers mirror the prior day).
    if len(stored_dates) > 1:
        _check(r, "WARN", f"prices: multiple trade dates in stored data: {sorted(stored_dates)}")
    # Check for dates that appear more than once across tickers (possible duplicate import).
    date_counts = {}
    for row in conn.execute("SELECT date, ticker FROM prices ORDER BY date, ticker"):
        date_counts[row[0]] = date_counts.get(row[0], 0) + 1
    dup_dates = {d: c for d, c in date_counts.items() if c > 1}
    if dup_dates:
        _check(r, "WARN", f"prices: duplicate session(s) detected: {dup_dates}")
    trade_dates = {x["date"] for x in live.values()}
    if len(trade_dates) != 1:
        _check(r, "WARN", f"prices: live feed has inconsistent dates {sorted(trade_dates)}")
        return
    trade_date = next(iter(trade_dates))
    mismatch = 0
    matched = 0
    for ticker, x in live.items():
        s = stored.get(ticker)
        if not s:
            _check(r, "WARN", f"prices: {ticker} live but not stored")
            continue
        if s["date"] != trade_date:
            _check(r, "WARN", f"prices: {ticker} stored {s['date']} vs live {trade_date}")
            continue
        if s["close"] != x["close"]:
            _check(r, "FAIL", f"prices: {ticker} stored close {s['close']} != live {x['close']}")
            mismatch += 1
        else:
            matched += 1
    if mismatch == 0 and matched == len(live):
        _check(r, "PASS", f"prices: all {len(live)} tickers match iTrust feed for {trade_date}")
    else:
        _check(
            r,
            "WARN",
            f"prices: {matched}/{len(live)} tickers matched, "
            f"{mismatch} close mismatches for {trade_date}",
        )


def verify_fundamentals(conn: sqlite3.Connection, r: dict) -> List[Tuple[str, str]]:
    rows = conn.execute(
        """SELECT f.*, p.close FROM latest_fundamentals f
           LEFT JOIN latest_prices p ON p.ticker = f.ticker"""
    ).fetchall()
    today = datetime.date.today()
    stale = []
    checks = 0
    fails = 0
    for f in rows:
        t = f["ticker"]
        ni, eps, shares = f["net_income"], f["eps"], f["shares_outstanding"]
        rev, eq, assets = f["revenue"], f["total_equity"], f["total_assets"]
    for f in rows:
        t = f["ticker"]
        ni, eps, shares = f["net_income"], f["eps"], f["shares_outstanding"]
        rev, eq, assets = f["revenue"], f["total_equity"], f["total_assets"]
        age_days = None
        try:
            pe = f["period_end"]
            age_days = (today - datetime.date.fromisoformat(pe)).days
        except (TypeError, ValueError):
            _check(r, "WARN", f"{t}: invalid fundamentals period_end {f['period_end']!r}")
        if age_days is not None:
            if age_days > 550:
                stale.append(f"{t} ({pe})")
            # Period-age check: FY fundamentals older than 3 years are stale;
            # TTM (quarterly) older than 18 months are stale.
            if f["period_type"] == "FY" and age_days > 1095:
                stale.append(f"{t} FY fundamentals older than 3 years")
            elif f["period_type"] in ("Q3", "Q1", "Q2") and age_days > 550:
                stale.append(f"{t} TTM fundamentals older than 18 months")
        if eps is not None and shares is not None and ni is not None:
            checks += 1
            implied = eps * shares
            if abs(implied - ni) / max(abs(ni), 1) > 0.10:
                _check(r, "WARN", f"{t}: EPS×shares ({implied:,.0f}) vs NI ({ni:,.0f}) "
                                  f"off by >10% (rounding or convention)")
        if rev is not None and ni is not None:
            checks += 1
            margin = ni / rev * 100 if rev else None
            if margin is not None and (margin > 90 or margin < -300):
                _check(r, "WARN", f"{t}: profit margin {margin:.0f}% is unusual")
        if eq is not None and assets is not None:
            checks += 1
            if eq > assets:
                _check(r, "FAIL", f"{t}: equity exceeds total assets")
                fails += 1
        if eps is not None and eps > 0 and f["close"]:
            checks += 1
            pe_ratio = f["close"] / eps
            if pe_ratio < 0.8 or pe_ratio > 200:
                _check(r, "WARN", f"{t}: implied P/E {pe_ratio:,.1f} is extreme")
        if ni is not None and ni < 0 and (eps or 0) > 0:
            _check(r, "FAIL", f"{t}: negative net income but positive EPS")
            fails += 1
    if stale:
        _check(r, "WARN", f"stale fundamentals (>18 months): {', '.join(stale)}")
    if fails == 0:
        _check(r, "PASS", f"fundamentals: {len(rows)} tickers, {checks} consistency checks passed")
    else:
        _check(r, "FAIL", f"fundamentals: {len(rows)} tickers, {fails} failed checks")


def verify_dividends(conn, r):
    bad = 0
    # Collect dividend ex-dates per ticker for coverage check.
    dividend_dates_by_ticker = {}
    for d in conn.execute("SELECT * FROM dividends"):
        try:
            ex = datetime.date.fromisoformat(d["ex_date"])
        except (TypeError, ValueError):
            _check(r, "FAIL", f"dividend {d['ticker']}: bad ex_date {d['ex_date']}")
            bad += 1
            continue
        if ex > datetime.date.today() + datetime.timedelta(days=30):
            _check(r, "WARN", f"dividend {d['ticker']}: ex_date {d['ex_date']} in the future")
        if d["dps"] <= 0:
            _check(r, "FAIL", f"dividend {d['ticker']}: non-positive dps")
            bad += 1
        dividend_dates_by_ticker.setdefault(d["ticker"], []).append(ex)
    # Coverage check: warn if a ticker with price data has no recorded dividends.
    price_tickers = {row["ticker"] for row in conn.execute("SELECT DISTINCT ticker FROM prices").fetchall()}
    for t in price_tickers:
        if t not in dividend_dates_by_ticker:
            _check(r, "WARN", f"dividends: no recorded dividend for {t} – coverage gap")
    n = conn.execute("SELECT COUNT(*) FROM dividends").fetchone()[0]
    if not bad:
        _check(r, "PASS", f"dividends: {n} records well-formed")


def verify_funds(conn, r):
    for n in conn.execute("SELECT * FROM latest_fund_nav"):
        t = n["ticker"]
        if n["nav_per_unit"] is not None and n["nav_per_unit"] <= 0:
            _check(r, "FAIL", f"{t}: non-positive NAV")
        pd = n["premium_discount_pct"]
        if pd is not None and abs(pd) > 30:
            _check(r, "WARN", f"{t}: premium/discount {pd:+.1f}% is extreme - verify NAV date "
                              f"({n['date']}) matches price date")
        if n["dse_close"]:
            p = conn.execute("SELECT close FROM latest_prices WHERE ticker=?", (t,)).fetchone()
            if p and p["close"] and abs(p["close"] - n["dse_close"]) > 1:
                _check(r, "WARN", f"{t}: fund table close {n['dse_close']} vs price table "
                                  f"{p['close']} (dates may differ)")
    cnt = conn.execute("SELECT COUNT(*) FROM latest_fund_nav").fetchone()[0]
    _check(r, "PASS" if cnt else "WARN", f"funds: {cnt} funds with NAV snapshot")


def verify(conn, prices=True, fundamentals=True, dividends=True, funds=True):
    r = []
    if prices:
        verify_prices(conn, r)
    if fundamentals:
        verify_fundamentals(conn, r)
    if dividends:
        verify_dividends(conn, r)
    if funds:
        verify_funds(conn, r)
    return r


def main():
    conn = db.connect(readonly=True)
    results = verify(conn)
    fails = sum(1 for lvl, _ in results if lvl == "FAIL")
    warns = sum(1 for lvl, _ in results if lvl == "WARN")
    passes = sum(1 for lvl, _ in results if lvl == "PASS")
    for lvl, msg in results:
        print(f"[{lvl:<4}] {msg}")
    print(f"\n{'✓' if fails == 0 else '✗'} {len(results)} checks: "
          f"{passes} passed, {fails} failed, {warns} warnings")
    return 1 if fails else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
