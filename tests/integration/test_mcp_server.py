import asyncio
import json

from soko_pulse import mcp_server
from tests.support import (
    add_fund, add_fund_nav, add_fundamentals, add_price,
    days_ago, seed_basic, sha256,
)


def test_list_stocks_includes_fundamentals_vintage(conn):
    seed_basic(conn)
    add_price(conn, "TBL", close=10100.0)
    text = mcp_server.list_stocks()
    assert "Ticker" in text and "Fundamentals as of" in text
    assert "CRDB" in text and "2,820" in text and "8.4" in text
    assert days_ago(30) in text
    tbl_line = next(line for line in text.splitlines() if line.startswith("TBL"))
    assert "—" in tbl_line


def test_stock_research_and_missing_ticker(conn):
    seed_basic(conn)
    text = mcp_server.stock_research("crdb")
    assert "CRDB" in text and "P/E" in text and "P/B" in text
    assert "Recent sessions (date, close, volume):" in text
    assert "2026-12-28" in text and "2,820" in text and "250,779" in text
    assert mcp_server.stock_research("nope").startswith("No price data for NOPE.")


def test_screen_value_flags_and_dividends(conn):
    seed_basic(conn)
    add_price(conn, "LOSS", close=100.0)
    add_fundamentals(conn, "LOSS", revenue=100.0, net_income=-10.0, eps=-1.0,
                     bvps=-1.0, total_equity=-5.0, total_assets=10.0,
                     total_debt=2.0, shares_outstanding=10.0)
    text = mcp_server.screen_value()
    assert "DivY%" in text
    assert "CRDB" in text and "2,820" in text
    loss_line = next(line for line in text.splitlines() if line.startswith("LOSS"))
    assert "negative equity" in loss_line and "loss-making" in loss_line
    assert "—" in loss_line


def test_dividends_and_yield(conn):
    seed_basic(conn)
    text = mcp_server.dividends_and_yield("crdb")
    assert "CRDB dividends (ex-date, TZS/share, paid):" in text
    assert "90" in text and "65" in text
    assert "TTM DPS 90 -> yield 3.19% at close 2,820" in text
    assert mcp_server.dividends_and_yield("kcb") == "No dividends recorded for KCB"


def test_funds_tools(conn):
    add_fund(conn, ticker="IGROWTH", fund_name="iGrowth Fund")
    add_fund_nav(conn, ticker="IGROWTH", date="2026-12-24", nav=1000.0,
                 close=None, premium=None, aum=100e9,
                 units=100_000_000.0, ret_1y=12.5)
    add_fund(conn, ticker="ZAN-ETF", fund_name="Zan ETF",
             fund_type="ETF", mgmt_fee_pct=None, min_investment=None)
    listing = mcp_server.list_funds()
    assert "IGROWTH" in listing and "1,000" in listing
    assert "+12.5" in listing and "100.0" in listing
    zan_line = next(line for line in listing.splitlines() if line.startswith("ZAN-ETF"))
    assert "—" in zan_line
    detail = mcp_server.fund_research("igrowth")
    assert "iGrowth Fund (IGROWTH)" in detail
    assert "12m return: +12.50%" in detail
    assert mcp_server.fund_research("nope") == "No fund data for NOPE"


def test_technical_analysis_tool(conn):
    for i in range(6):
        add_price(conn, "CRDB", date=f"2026-12-0{i + 1}", close=100.0 + i)
    text = mcp_server.technical_analysis("crdb", 5)
    assert "CRDB technical summary (price-only, unadjusted)" in text
    assert "Sessions analysed: 6" in text
    assert "5-session SMA" in text
    assert mcp_server.technical_analysis("NOPE", 5) == (
        "NOPE: insufficient price history for technical analysis"
    )


def test_run_verification_tool(conn, monkeypatch):
    seed_basic(conn)
    add_fund(conn, "IGROWTH")
    add_fund_nav(conn, "IGROWTH")
    monkeypatch.setattr(
        mcp_server.verify.itrust_fetch, "fetch_summary",
        lambda: [
            {"ticker": "CRDB", "date": "2026-12-28", "close": 2820.0},
            {"ticker": "NMB", "date": "2026-12-28", "close": 1920.0},
        ],
    )
    text = mcp_server.run_verification()
    assert "[PASS] prices: all 2 tickers match" in text
    assert "[PASS] fundamentals:" in text
    assert "[PASS] dividends: 3 records well-formed" in text
    assert "[PASS] funds: 1 funds with NAV snapshot" in text
    assert "[FAIL]" not in text


def test_math_tools_return_json(conn):
    seed_basic(conn)
    out = json.loads(mcp_server.investment_math(100000, 200000, 12, 24))
    assert out["assumptions"]["horizon_months"] == 24
    assert out["required_capital_tzs"] > 0

    out = json.loads(mcp_server.share_math("crdb", 200))
    assert out["all_in_cost_tzs"] == 568512.0
    assert out["breakeven_sell_price"] == 2865.48

    out = json.loads(mcp_server.plan_portfolio(100000, "CRDB:50,CASH:50"))
    assert out["cash_reserve_tzs"] == 50000.0
    assert out["positions"][0]["shares"] == 17

    out = json.loads(mcp_server.dividend_plan(500000, "crdb"))
    assert out["ticker"] == "CRDB"
    assert out["latest_dps"] == 90.0

    out = json.loads(mcp_server.scenario_compare(1000000, 12, 8, 10, 15))
    assert out["equity"]["end_value_tzs"] == 1150000.0
    assert "not a forecast" in out["_caveat"]


def test_tool_registry_is_read_only(conn, isolated_db_path):
    seed_basic(conn)
    before = sha256(isolated_db_path)
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "list_stocks", "stock_research", "screen_value", "fund_research",
        "list_funds", "dividends_and_yield", "run_verification",
        "technical_analysis", "investment_math", "plan_portfolio",
        "dividend_plan", "scenario_compare", "share_math",
    }
    prompts = asyncio.run(mcp_server.mcp.list_prompts())
    assert "investment_review" in {p.name for p in prompts}

    mcp_server.list_stocks()
    mcp_server.stock_research("CRDB")
    mcp_server.screen_value()
    mcp_server.dividends_and_yield("CRDB")
    assert sha256(isolated_db_path) == before
