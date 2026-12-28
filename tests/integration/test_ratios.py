import statistics

import pytest

from soko_pulse import ratios
from tests.support import add_dividend, add_fundamentals, add_price, days_ago


def test_latest_metrics_full_case(conn):
    add_price(conn, "CRDB", date="2026-12-28", close=2820.0, high=2970.0,
              low=2870.0, volume=250779.0, traded_value=734742550.0,
              bid=2810.0, ask=2830.0)
    add_fundamentals(conn, "CRDB")
    add_dividend(conn, "CRDB", ex_date="2026-06-01", dps=90.0)
    add_dividend(conn, "CRDB", ex_date="2020-01-01", dps=65.0)

    m = ratios.latest_metrics(conn, "CRDB")
    assert m["ticker"] == "CRDB"
    assert m["price_date"] == "2026-12-28"
    assert m["close"] == 2820.0
    assert m["spread_pct"] == pytest.approx((2830 - 2810) / 2830 * 100)
    assert m["period_end"] == days_ago(30)
    assert m["currency"] == "TZS"
    assert m["pe"] == pytest.approx(2820 / 337.05584669)
    assert m["pb"] == pytest.approx(2820 / 1252.98865)
    assert m["earnings_yield"] == pytest.approx(337.05584669 / 2820 * 100)
    assert m["profit_margin_pct"] == pytest.approx(880.17 / 3227.598 * 100)
    assert m["debt_to_capital_pct"] == pytest.approx(
        5835.449 / (5835.449 + 3271.989) * 100)
    assert m["roe_pct"] == pytest.approx(880.17 / 3271.989 * 100)
    assert m["ttm_dps"] == 90.0
    assert m["div_yield_pct"] == pytest.approx(90.0 / 2820.0 * 100)
    assert m["implied_earnings"] == pytest.approx(337.05584669 * 2611347670.25)


def test_latest_metrics_missing_price_and_missing_fundamentals(conn):
    assert ratios.latest_metrics(conn, "NOPE") == {
        "error": "No price data for NOPE. Import a report first."
    }
    add_price(conn, "TBL", close=10100.0, bid=10050.0, ask=10150.0)
    m = ratios.latest_metrics(conn, "TBL")
    assert m["close"] == 10100.0
    assert "note" in m and "No fundamentals recorded" in m["note"]
    assert "pe" not in m


def test_latest_metrics_handles_zero_and_negative_fundamentals(conn):
    add_price(conn, "LOSS", close=100.0)
    add_fundamentals(conn, "LOSS", eps=-5.0, bvps=0.0, net_income=-10.0,
                     total_equity=0.0, total_debt=5.0)
    m = ratios.latest_metrics(conn, "LOSS")
    assert m["pe"] is None
    assert m["pb"] is None
    assert m["roe_pct"] is None
    assert m["earnings_yield"] == pytest.approx(-5.0)
    assert m["debt_to_capital_pct"] == pytest.approx(100.0)


def test_format_metrics_variants(conn):
    add_price(conn, "CRDB", date="2026-12-28", close=2820.0,
              bid=2810.0, ask=2830.0)
    add_fundamentals(conn, "CRDB")
    add_dividend(conn, "CRDB", ex_date="2026-06-01", dps=90.0)
    text = ratios.format_metrics(ratios.latest_metrics(conn, "CRDB"))
    assert text.startswith("CRDB  (price 2,820 on 2026-12-28)")
    assert "P/E" in text and "P/B" in text
    assert "Div yield (TTM)" in text
    assert "Fundamentals as of" in text and "(TZS)" in text
    assert "Bid 2,810 / Ask 2,830" in text and "spread 0.71%" in text
    assert "—" not in text.split("Earnings yield")[0]

    assert ratios.format_metrics({"error": "No price data for X."}) == "No price data for X."
    assert ratios.format_metrics({
        "ticker": "X", "close": 10, "price_date": "2026-12-28",
        "note": "No fundamentals recorded yet.",
    }) == "X  (price 10 on 2026-12-28)\n  No fundamentals recorded yet."

    add_price(conn, "NOFUND", close=10.0)
    text = ratios.format_metrics(ratios.latest_metrics(conn, "NOFUND"))
    assert "No fundamentals recorded yet" in text

    add_price(conn, "EMPTYFUND", close=10.0)
    add_fundamentals(conn, "EMPTYFUND", revenue=None, net_income=None, eps=None,
                     bvps=None, total_assets=None, total_equity=None,
                     total_debt=None, shares_outstanding=None)
    text = ratios.format_metrics(ratios.latest_metrics(conn, "EMPTYFUND"))
    assert f"  {'P/E':<16}—" in text
    assert f"  {'Div yield (TTM)':<16}—" in text
    assert "Bid / Ask" not in text


def test_history_limit_and_clamping(conn):
    for i in range(5):
        add_price(conn, "CRDB", date=f"2026-12-2{i}", close=100 + i)
    rows = ratios.history(conn, "CRDB", 2)
    assert [r["date"] for r in rows] == ["2026-12-24", "2026-12-23"]
    assert len(ratios.history(conn, "CRDB", 0)) == 1
    assert len(ratios.history(conn, "CRDB", 999999)) == 5


def test_technical_insufficient_history(conn):
    assert "insufficient" in ratios.technical(conn, "CRDB")
    add_price(conn, "CRDB", close=100.0)
    assert "insufficient" in ratios.technical(conn, "CRDB", 20)


def test_technical_summary_exact_metrics(conn):
    dates = [f"2026-12-0{i}" for i in range(1, 7)]
    closes = [100.0, 102.0, 101.0, 105.0, 107.0, 110.0]
    volumes = [1000.0, 2000.0, 3000.0, 4000.0, 5000.0, 6000.0]
    values = [10000.0 * i for i in range(1, 7)]
    for d, c, v, tv in zip(dates, closes, volumes, values):
        add_price(conn, "CRDB", date=d, close=c, volume=v, traded_value=tv)

    text = ratios.technical(conn, "CRDB", 5)
    returns = [(closes[i] / closes[i - 1] - 1) * 100 for i in range(1, len(closes))]
    vol = statistics.stdev(returns) * (252 ** 0.5)
    assert "Sessions analysed: 6 (2026-12-01 to 2026-12-06)" in text
    assert "Latest close:       110 on 2026-12-06" in text
    assert "5-session SMA: 105 (latest above average)" in text
    assert "Span return:        10.00%" in text
    assert f"Annualised volatility: {vol:,.2f}%" in text
    assert "Max drawdown:       -0.98%" in text
    assert "Avg volume/session: 4,000.00" in text
    assert "Avg turnover/session: TZS 40,000.00" in text
    assert "unadjusted closing prices" in text


def test_technical_window_clamping_and_missing_liquidity(conn):
    for i in range(3):
        add_price(conn, "CRDB", date=f"2026-12-2{i}", close=100 + i)
    text = ratios.technical(conn, "CRDB", 1)
    assert "2-session SMA" in text
    assert "Avg volume/session: —" in text
    assert "Avg turnover/session: TZS —" in text
    text = ratios.technical(conn, "CRDB", 999)
    assert "252-session SMA" in text
