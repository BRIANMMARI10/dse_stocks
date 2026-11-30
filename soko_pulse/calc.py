"""Deterministic financial calculator for SokoPulse — exact Decimal math.

The MCP agent reasons; this module computes. No estimates are invented here:
every rate must be supplied (from stored data or the user), and outputs state
their assumptions.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from . import db

TWO = Decimal("0.01")


def _d(x):
    return Decimal(str(x))


def broker_fee(buy_value: Decimal) -> Decimal:
    """DSE round-trip cost estimate: ~1.6% combined (broker 1.2% + CMSA/levies)."""
    return buy_value * _d("0.016")


def required_capital(capital: float, target_gain: float,
                     annual_rate_pct: float, horizon_months: int) -> dict:
    """How much capital must earn annual_rate_pct to produce target_gain
    over horizon_months. If capital < required, also reports the shortfall."""
    r = _d(annual_rate_pct) / 100 / 12
    m = _d(horizon_months)
    factor = (1 + r) ** m
    required = _d(target_gain) / (factor - 1) if factor > 1 else None
    expected = _d(capital) * (factor - 1)
    return {
        "assumptions": {
            "annual_rate_pct": annual_rate_pct,
            "horizon_months": horizon_months,
            "compounding": "discrete monthly (annual_rate/12 per month) — "
                           "matches the Lean-proven spec in formal/Financial.lean",
        },
        "required_capital_tzs": float(required.quantize(TWO, ROUND_HALF_UP)) if required else None,
        "expected_gain_at_full_capital_tzs": float(expected.quantize(TWO, ROUND_HALF_UP)),
        "gap_tzs": float((_d(target_gain) - expected).quantize(TWO, ROUND_HALF_UP)),
        "verdict": ("target achievable with full capital"
                    if expected >= _d(target_gain) else
                    f"need {float((required / _d(capital)).quantize(TWO)) if required else '?'}x your capital"),
    }


def plan_portfolio(capital: float, allocation: str) -> dict:
    """Split capital across tickers by percentages, buy whole shares at the
    latest close, deduct estimated broker fees. allocation like 'CRDB:40,NMB:25,TBL:20,CASH:15'."""
    conn = db.connect()
    total = _d(capital)
    lines, leftover = [], total
    for part in allocation.split(","):
        part = part.strip().upper()
        if ":" not in part:
            continue
        ticker, pct = part.split(":")
        pct = _d(pct)
        amount = (total * pct / 100).quantize(TWO, ROUND_HALF_UP)
        if ticker == "CASH":
            leftover -= amount
            lines.append({"ticker": "CASH", "amount_tzs": float(amount),
                          "shares": 0, "note": "reserve"})
            continue
        row = conn.execute("SELECT close FROM latest_prices WHERE ticker=?",
                           (ticker,)).fetchone()
        if not row or not row["close"]:
            lines.append({"ticker": ticker, "error": f"no price for {ticker}"})
            continue
        price = _d(row["close"])
        fee = broker_fee(amount)
        shares = int(((amount - fee) / price).to_integral_value(ROUND_DOWN))
        cost = shares * price
        lines.append({
            "ticker": ticker,
            "allocation_pct": float(pct),
            "amount_tzs": float(amount),
            "price": float(price),
            "shares": shares,
            "cost_tzs": float(cost),
            "est_fees_tzs": float(fee.quantize(TWO)),
        })
        leftover -= amount
    return {
        "capital_tzs": float(total),
        "positions": lines,
        "unallocated_tzs": float(leftover.quantize(TWO)),
        "note": "fees estimated at 1.6% round-trip; whole shares only",
    }


def dividend_plan(capital: float, ticker: str) -> dict:
    """If you buy `capital` worth of ticker today: shares, expected annual
    dividend TZS from the last declared DPS, and when the next payment
    historically lands."""
    conn = db.connect()
    t = ticker.upper()
    p = conn.execute("SELECT close FROM latest_prices WHERE ticker=?", (t,)).fetchone()
    if not p or not p["close"]:
        return {"error": f"no price for {t}"}
    price = _d(p["close"])
    shares = int((_d(capital) / price).to_integral_value(ROUND_DOWN))
    cost = shares * price
    fee = broker_fee(cost)
    hist = conn.execute(
        """SELECT ex_date, dps, paid_date FROM dividends WHERE ticker=?
           ORDER BY ex_date DESC LIMIT 5""", (t,)).fetchall()
    latest = hist[0]["dps"] if hist else None
    annual_div = shares * _d(latest) if latest else None
    months = [r["ex_date"][5:7] for r in hist]
    return {
        "ticker": t,
        "close": float(price),
        "shares": shares,
        "cost_tzs": float(cost.quantize(TWO)),
        "est_fees_tzs": float(fee.quantize(TWO)),
        "latest_dps": float(latest) if latest else None,
        "annual_dividend_tzs": float(annual_div.quantize(TWO)) if annual_div else None,
        "yield_on_cost_pct": float((annual_div / cost * 100).quantize(TWO)) if annual_div else None,
        "historic_payout_months": sorted(set(months)),
        "note": "assumes latest DPS repeats; dividends are declared annually in advance",
    }


def compare_scenarios(capital: float, horizon_months: int,
                      mmf_rate_pct: float, bond_rate_pct: float,
                      equity_return_pct: float) -> dict:
    """Side-by-side expected outcomes for money-market, fixed income and
    equity over the horizon. Rates MUST be supplied (forward-looking rates
    are estimates; trailing returns are not predictors)."""
    r = _d(mmf_rate_pct) / 100
    b = _d(bond_rate_pct) / 100
    e = _d(equity_return_pct) / 100
    m = _d(horizon_months) / 12
    out = {}
    for name, rate in (("money_market", r), ("fixed_income", b), ("equity", e)):
        gain = _d(capital) * ((1 + rate) ** m - 1)
        out[name] = {
            "rate_used_pct": float(rate * 100),
            "expected_gain_tzs": float(gain.quantize(TWO, ROUND_HALF_UP)),
            "end_value_tzs": float((_d(capital) + gain).quantize(TWO, ROUND_HALF_UP)),
        }
    out["_caveat"] = ("equity outcome is a scenario at the rate you supplied, not a "
                      "forecast; equity can be negative; MMF/bond outcomes are near-certain "
                      "only to the extent the rate assumption holds")
    return out


def share_math(ticker: str, shares: int) -> dict:
    """Cost/break-even for a specific share count: cost at latest close, fees,
    break-even sell price after round-trip fees."""
    conn = db.connect()
    t = ticker.upper()
    p = conn.execute("SELECT close FROM latest_prices WHERE ticker=?", (t,)).fetchone()
    if not p or not p["close"]:
        return {"error": f"no price for {t}"}
    price = _d(p["close"])
    cost = price * shares
    fee = broker_fee(cost)
    breakeven = (cost + fee) / shares
    return {
        "ticker": t,
        "shares": shares,
        "cost_tzs": float(cost.quantize(TWO, ROUND_HALF_UP)),
        "est_fees_tzs": float(fee.quantize(TWO, ROUND_HALF_UP)),
        "all_in_tzs": float((cost + fee).quantize(TWO, ROUND_HALF_UP)),
        "breakeven_sell_price": float(breakeven.quantize(TWO, ROUND_HALF_UP)),
        "breakeven_vs_close_pct": float(((breakeven - price) / price * 100).quantize(TWO)),
    }