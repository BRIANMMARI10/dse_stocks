import datetime


def latest_metrics(conn, ticker):
    price = conn.execute(
        "SELECT * FROM latest_prices WHERE ticker = ?", (ticker,)
    ).fetchone()
    fund = conn.execute(
        "SELECT * FROM latest_fundamentals WHERE ticker = ?", (ticker,)
    ).fetchone()
    div = conn.execute(
        """SELECT SUM(dps) AS ttm FROM dividends
           WHERE ticker = ? AND ex_date >= date('now', '-1 year')""",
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
            "pe": p / eps if eps and eps > 0 else None,
            "pb": p / bvps if bvps and bvps > 0 else None,
            "earnings_yield": eps / p * 100 if eps and p else None,
            "profit_margin_pct": ni / rev * 100 if ni and rev else None,
            "debt_to_capital_pct": (
                debt / (debt + eq) * 100 if debt is not None and eq else None
            ),
            "roe_pct": ni / eq * 100 if ni and eq and eq > 0 else None,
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
    return conn.execute(
        """SELECT date, close, volume FROM prices
           WHERE ticker = ? ORDER BY date DESC LIMIT ?""",
        (ticker, days),
    ).fetchall()
