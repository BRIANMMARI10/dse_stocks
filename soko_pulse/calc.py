import math
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from . import db

TWO = Decimal("0.01")
BUY_FEE_PCT = Decimal("0.008")
SELL_FEE_PCT = Decimal("0.008")
ROUND_TRIP_FEE_PCT = BUY_FEE_PCT + SELL_FEE_PCT


def _d(x):
    return Decimal(str(x))


def _money(value):
    return float(value.quantize(TWO, ROUND_HALF_UP))


def _validate_amount(value, name, allow_zero=False):
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"{name} must be positive")
    return _d(value)


def broker_fee(buy_value):
    return _d(buy_value) * ROUND_TRIP_FEE_PCT


def required_capital(capital, target_gain, annual_rate_pct, horizon_months):
    capital_d = _validate_amount(capital, "capital", allow_zero=True)
    target = _validate_amount(target_gain, "target_gain_tzs", allow_zero=True)
    if not math.isfinite(annual_rate_pct):
        raise ValueError("annual_rate_pct must be a finite number")
    rate = _d(annual_rate_pct)
    if rate <= -100:
        raise ValueError("annual_rate_pct must be greater than -100")
    if not math.isfinite(horizon_months):
        raise ValueError("horizon_months must be a finite number")
    months = _d(horizon_months)
    if target < 0:
        raise ValueError("target_gain_tzs must be non-negative")
    if months <= 0 or months != months.to_integral_value():
        raise ValueError("horizon_months must be a positive whole number")
    r = rate / 100 / 12
    factor = (1 + r) ** months
    expected = capital_d * (factor - 1)
    required = None
    if target == 0:
        required = Decimal("0")
    elif factor > 1:
        required = target / (factor - 1)
    gap = max(Decimal("0"), target - expected)
    if target == 0:
        verdict = "target is zero; no capital is required"
    elif expected >= target:
        verdict = "target achievable with full capital"
    elif capital_d == 0:
        verdict = "target impossible with zero capital"
    else:
        multiple = float((required / capital_d).quantize(TWO, ROUND_HALF_UP)) if required else None
        verdict = f"need {multiple}x your capital" if multiple else "rate/horizon cannot reach target"
    return {
        "assumptions": {
            "annual_rate_pct": annual_rate_pct,
            "horizon_months": horizon_months,
            "compounding": "discrete monthly (annual_rate/12 per month)",
        },
        "required_capital_tzs": _money(required) if required is not None else None,
        "expected_gain_at_full_capital_tzs": _money(expected),
        "gap_tzs": _money(gap),
        "verdict": verdict,
    }


def _parse_allocation(allocation):
    parts = []
    for raw in str(allocation).split(","):
        part = raw.strip().upper()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"invalid allocation entry: {raw!r}")
        ticker, pct = part.split(":", 1)
        ticker = ticker.strip()
        try:
            pct_value = float(pct.strip())
        except ValueError:
            raise ValueError(f"invalid allocation entry: {raw!r}")
        if not math.isfinite(pct_value):
            raise ValueError(f"invalid allocation entry: {raw!r}")
        pct_d = _d(pct_value)
        if not ticker or pct_d < 0:
            raise ValueError(f"invalid allocation entry: {raw!r}")
        parts.append((ticker, pct_d))
    if not parts:
        raise ValueError("allocation is empty")
    total_pct = sum(pct for _, pct in parts)
    if total_pct <= 0 or total_pct > 100:
        raise ValueError("allocation percentages must total between 0 and 100")
    return parts, total_pct


def plan_portfolio(capital, allocation):
    total = _validate_amount(capital, "capital", allow_zero=True)
    parts, total_pct = _parse_allocation(allocation)
    conn = db.connect(readonly=True)
    positions = []
    rounding_cash = Decimal("0")
    cash_reserve = Decimal("0")
    allocated = Decimal("0")
    for ticker, pct in parts:
        amount = (total * pct / 100).quantize(TWO, ROUND_HALF_UP)
        allocated += amount
        if ticker == "CASH":
            cash_reserve += amount
            positions.append(
                {
                    "ticker": "CASH",
                    "allocation_pct": float(pct),
                    "amount_tzs": _money(amount),
                    "shares": 0,
                    "note": "cash reserve",
                }
            )
            continue
        row = conn.execute(
            "SELECT close, date FROM latest_prices WHERE ticker=?", (ticker,)
        ).fetchone()
        if not row or not row["close"]:
            positions.append({"ticker": ticker, "error": f"no price for {ticker}"})
            continue
        price = _d(row["close"])
        affordable = amount / (price * (1 + BUY_FEE_PCT))
        shares = int(affordable.to_integral_value(ROUND_DOWN))
        cost = price * shares
        buy_fee = cost * BUY_FEE_PCT
        sell_fee = cost * SELL_FEE_PCT
        spent = cost + buy_fee
        rounding_cash += amount - spent
        positions.append(
            {
                "ticker": ticker,
                "allocation_pct": float(pct),
                "target_amount_tzs": _money(amount),
                "price": float(price),
                "price_date": row["date"],
                "shares": shares,
                "cost_tzs": _money(cost),
                "buy_fees_tzs": _money(buy_fee),
                "estimated_sell_fees_tzs": _money(sell_fee),
                "estimated_round_trip_fees_tzs": _money(buy_fee + sell_fee),
                "uninvested_by_rounding_tzs": _money(amount - spent),
            }
        )
    unallocated = total - allocated + rounding_cash
    return {
        "capital_tzs": _money(total),
        "allocation_pct_total": float(total_pct),
        "positions": positions,
        "cash_reserve_tzs": _money(cash_reserve),
        "unallocated_tzs": _money(max(Decimal("0"), unallocated)),
        "note": "fees estimated as 0.8% buy + 0.8% sell (1.6% round trip); whole shares only",
    }


def dividend_plan(capital, ticker):
    amount = _validate_amount(capital, "capital")
    conn = db.connect(readonly=True)
    t = ticker.upper()
    p = conn.execute("SELECT close, date FROM latest_prices WHERE ticker=?", (t,)).fetchone()
    if not p or not p["close"]:
        return {"error": f"no price for {t}"}
    price = _d(p["close"])
    shares = int((amount / (price * (1 + BUY_FEE_PCT))).to_integral_value(ROUND_DOWN))
    cost = price * shares
    fee = cost * BUY_FEE_PCT
    hist = conn.execute(
        """SELECT ex_date, dps, paid_date FROM dividends
           WHERE ticker=? AND ex_date <= date('now')
           ORDER BY ex_date DESC LIMIT 5""",
        (t,),
    ).fetchall()
    latest = hist[0]["dps"] if hist else None
    annual_div = shares * _d(latest) if latest is not None else None
    paid_months = sorted(
        {
            row["paid_date"][5:7]
            for row in hist
            if row["paid_date"]
        }
    )
    ex_months = sorted({row["ex_date"][5:7] for row in hist})
    return {
        "ticker": t,
        "close": float(price),
        "price_date": p["date"],
        "shares": shares,
        "cost_tzs": _money(cost),
        "buy_fees_tzs": _money(fee),
        "all_in_cost_tzs": _money(cost + fee),
        "latest_dps": float(latest) if latest is not None else None,
        "annual_dividend_tzs": _money(annual_div) if annual_div is not None else None,
        "yield_on_cost_pct": _money(annual_div / cost * 100) if annual_div is not None else None,
        "historic_paid_months": paid_months,
        "historic_ex_months": ex_months,
        "note": "assumes latest declared DPS repeats; dividends are declared annually in advance",
    }


def compare_scenarios(capital, horizon_months, mmf_rate_pct, bond_rate_pct, equity_return_pct):
    capital_d = _validate_amount(capital, "capital", allow_zero=True)
    if not math.isfinite(horizon_months):
        raise ValueError("horizon_months must be a finite number")
    months = _d(horizon_months)
    if months <= 0:
        raise ValueError("horizon_months must be positive")
    raw_rates = {
        "money_market": mmf_rate_pct,
        "fixed_income": bond_rate_pct,
        "equity": equity_return_pct,
    }
    for name, value in raw_rates.items():
        if not math.isfinite(value):
            raise ValueError(f"{name}_rate_pct must be a finite number")
    rates = {name: _d(value) for name, value in raw_rates.items()}
    for name, rate in rates.items():
        if rate <= -100:
            raise ValueError(f"{name}_rate_pct must be greater than -100")
    exponent = months / 12
    out = {}
    for name, rate in rates.items():
        gain = capital_d * ((1 + rate / 100) ** exponent - 1)
        out[name] = {
            "rate_used_pct": float(rate),
            "expected_gain_tzs": _money(gain),
            "end_value_tzs": _money(capital_d + gain),
        }
    out["assumptions"] = {
        "compounding": "effective annual rate over a fractional-year horizon",
        "horizon_months": horizon_months,
    }
    out["_caveat"] = (
        "equity outcome is a scenario at the rate you supplied, not a forecast; "
        "equity can be negative; MMF/bond outcomes are near-certain only to the "
        "extent the rate assumption holds"
    )
    return out


def share_math(ticker, shares):
    if not isinstance(shares, int) or shares <= 0:
        raise ValueError("shares must be a positive whole number")
    conn = db.connect(readonly=True)
    t = ticker.upper()
    p = conn.execute("SELECT close, date FROM latest_prices WHERE ticker=?", (t,)).fetchone()
    if not p or not p["close"]:
        return {"error": f"no price for {t}"}
    price = _d(p["close"])
    cost = price * shares
    buy_fee = cost * BUY_FEE_PCT
    all_in = cost + buy_fee
    breakeven = all_in / (shares * (1 - SELL_FEE_PCT))
    sell_fee = breakeven * shares * SELL_FEE_PCT
    return {
        "ticker": t,
        "shares": shares,
        "price": float(price),
        "price_date": p["date"],
        "cost_tzs": _money(cost),
        "buy_fees_tzs": _money(buy_fee),
        "all_in_cost_tzs": _money(all_in),
        "breakeven_sell_price": _money(breakeven),
        "estimated_sell_fees_at_breakeven_tzs": _money(sell_fee),
        "breakeven_vs_close_pct": _money((breakeven - price) / price * 100),
        "note": "0.8% estimated buy fee and 0.8% estimated sell fee",
    }
