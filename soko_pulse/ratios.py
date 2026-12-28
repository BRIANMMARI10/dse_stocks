import datetime
import statistics
from typing import Optional, Dict, Any


def latest_metrics(conn: sqlite3.Connection, ticker: str) -> Dict[str, Any]:
    price = conn.execute(
        "SELECT * FROM latest_prices WHERE ticker = ?", (ticker,)
    ).fetchone()
    fund = conn.execute(
        "SELECT * FROM latest_fundamentals WHERE ticker = ?", (ticker,)
    ).fetchone()
    div = conn.execute(
        """SELECT SUM(dps) AS ttm FROM dividends
           WHERE ticker = ? AND ex_date >= date('now','-1 year')
             AND ex_date <= date('now')""",
        (ticker,),
    ).fetchone()
    if not price:
        return {"error": f"No price data for {ticker}. Import a report first."}
    out = {
        "ticker": ticker,
        "price_date": price["date"],
        "close": price["close"],
        "volume": price["volume"],
        "bid": price["bid"],
        "ask": price["ask"],
        "spread_pct": (
            (price["ask"] - price["bid"]) / price["ask"] * 100
            if price["ask"] and price["bid"]
            else None
        ),
    }
    if not fund:
        out["note"] = "No fundamentals recorded yet — add quarterly figures with `fund`."
        return out
    p = price["close"]
    eps, bvps = fund["eps"], fund["bvps"]
    ni, rev = fund["net_income"], fund["revenue"]
    eq, debt = fund["total_equity"], fund["total_debt"]
    shares = fund["shares_outstanding"]
    out.update(
        {
            "period_end": fund["period_end"],
            "currency": fund["currency"],
            "pe": p / eps if eps is not None and eps > 0 else None,
            "pb": p / bvps if bvps is not None and bvps > 0 else None,
            "earnings_yield": eps / p * 100 if eps is not None and p else None,
            "profit_margin_pct": ni / rev * 100 if ni is not None and rev else None,
            "debt_to_capital_pct": (
                debt / (debt + eq) * 100
                if debt is not None and eq is not None and (debt + eq) != 0
                else None
            ),
            "roe_pct": ni / eq * 100 if ni is not None and eq is not None and eq > 0 else None,
            "eps": eps,
            "bvps": bvps,
        }
    )
    if div["ttm"] and p:
        out["div_yield_pct"] = div["ttm"] / p * 100
        out["ttm_dps"] = div["ttm"]
    if eps and shares:
        out["implied_earnings"] = eps * shares
    return out


def format_metrics(m):
    if "error" in m:
        return m["error"]
    lines = [
        f"{m['ticker']}  (price {m['close']:,.0f} on {m['price_date']})",
    ]
    if "note" in m:
        lines.append(f"  {m['note']}")
        return "\n".join(lines)
    rows = [
        ("P/E", m.get("pe"), "{:,.1f}"),
        ("P/B", m.get("pb"), "{:,.2f}"),
        ("Earnings yield", m.get("earnings_yield"), "{:,.2f}%"),
        ("Profit margin", m.get("profit_margin_pct"), "{:,.1f}%"),
        ("Debt/capital", m.get("debt_to_capital_pct"), "{:,.1f}%"),
        ("ROE", m.get("roe_pct"), "{:,.1f}%"),
        ("Div yield (TTM)", m.get("div_yield_pct"), "{:,.2f}%"),
    ]
    for label, val, fmt in rows:
        lines.append(f"  {label:<16}" + (fmt.format(val) if val is not None else "—"))
    lines.append(f"  Fundamentals as of {m['period_end']} ({m['currency']})")
    bid, ask = m.get("bid"), m.get("ask")
    if bid and ask:
        lines.append(
            f"  Bid {bid:,.0f} / Ask {ask:,.0f}  (spread {m['spread_pct']:.2f}%)"
        )
    return "\n".join(lines)


def history(conn, ticker, days=90):
    days = max(1, min(int(days), 5000))
    return conn.execute(
        """SELECT date, close, volume FROM prices
           WHERE ticker = ? ORDER BY date DESC LIMIT ?""",
        (ticker, days),
    ).fetchall()


def technical(conn, ticker, window=20):
    window = max(2, min(int(window), 252))
    rows = conn.execute(
        """SELECT date, close, volume, traded_value FROM prices
           WHERE ticker = ? AND close IS NOT NULL
           ORDER BY date DESC LIMIT ?""",
        (ticker, window + 1),
    ).fetchall()
    if len(rows) < 2:
        return f"{ticker}: insufficient price history for technical analysis"
    rows = list(reversed(rows))
    closes = [float(r["close"]) for r in rows]
    dates = [r["date"] for r in rows]
    returns = [
        (closes[i] / closes[i - 1] - 1) * 100
        for i in range(1, len(closes))
        if closes[i - 1]
    ]
    latest = closes[-1]
    first = closes[0]
    span_return = (latest / first - 1) * 100 if first else None
    sma = sum(closes[-window:]) / min(len(closes), window)
    volatility = (
        statistics.stdev(returns) * (252 ** 0.5)
        if len(returns) >= 2
        else None
    )
    peak = closes[0]
    drawdown = 0.0
    for close in closes:
        peak = max(peak, close)
        if peak:
            drawdown = min(drawdown, (close / peak - 1) * 100)
    turnovers = [
        float(r["traded_value"])
        for r in rows
        if r["traded_value"] is not None
    ]
    volumes = [float(r["volume"]) for r in rows if r["volume"] is not None]
    avg_turnover = sum(turnovers[-window:]) / len(turnovers[-window:]) if turnovers else None
    avg_volume = sum(volumes[-window:]) / len(volumes[-window:]) if volumes else None

    def fmt(value, suffix=""):
        return f"{value:,.2f}{suffix}" if value is not None else "—"

    trend = (
        "above"
        if latest > sma
        else "below" if latest < sma else "at"
    )
    return (
        f"{ticker} technical summary (price-only, unadjusted)\n"
        f"  Sessions analysed: {len(rows)} ({dates[0]} to {dates[-1]})\n"
        f"  Latest close:       {latest:,.0f} on {dates[-1]}\n"
        f"  {window}-session SMA: {sma:,.0f} (latest {trend} average)\n"
        f"  Span return:        {fmt(span_return, '%')}\n"
        f"  Annualised volatility: {fmt(volatility, '%')}\n"
        f"  Max drawdown:       {fmt(drawdown, '%')}\n"
        f"  Avg volume/session: {fmt(avg_volume)}\n"
        f"  Avg turnover/session: TZS {fmt(avg_turnover)}\n"
        f"  Data basis: unadjusted closing prices; corporate actions are not modelled"
    )
