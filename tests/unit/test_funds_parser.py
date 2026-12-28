import json

import pytest

from soko_pulse import funds_fetch


def state_html(records, fund_name=None):
    latest = records if fund_name is None else records
    state = {"pinia": {"funds": {"latestFunds": latest}}}
    payload = json.dumps(state)
    return f"<html><script>window.__INITIAL_STATE__={json.dumps(payload)}</script></html>"


def test_initial_state_funds_parses_embedded_json():
    rec = {"fund_name": "iGrowth Fund", "nav_per_unit": 1000}
    html = state_html([rec])
    assert funds_fetch._initial_state_funds(html) == [rec]


def test_initial_state_funds_missing_or_invalid_returns_empty():
    assert funds_fetch._initial_state_funds("<html>no state</html>") == []
    assert funds_fetch._initial_state_funds('window.__INITIAL_STATE__="not json"') == []
    assert funds_fetch._initial_state_funds(
        'window.__INITIAL_STATE__="{\\"pinia\\":{}}"'
    ) == []


def test_state_record_exact_then_partial_match():
    records = [
        {"fund_name": "Other Fund", "nav_per_unit": 1},
        {"fund_name": "iGrowth Fund", "nav_per_unit": 2},
    ]
    assert funds_fetch._state_record(records, "iGrowth Fund")["nav_per_unit"] == 2
    assert funds_fetch._state_record(records, "growth")["nav_per_unit"] == 2
    assert funds_fetch._state_record(records, "not-there") == {}


def test_labeled_helpers():
    html = "<div>Fund size</div><span>1.5B</span>"
    assert funds_fetch._labeled(html, r"Fund size") == 1.5e9
    assert funds_fetch._labeled(html, r"Missing") is None
    assert funds_fetch._percent_labeled(
        "<div>12-month NAV return</div><span>9.8%</span>", r"12-month NAV return"
    ) == 9.8
    assert funds_fetch._percent_labeled(
        "<div>12-month NAV return</div><span>Not enough history</span>",
        r"12-month NAV return",
    ) is None


def test_fetch_fund_from_structured_state(monkeypatch):
    rec = {
        "fund_name": "iTrust EAC Large Cap ETF",
        "date": "2026-12-24",
        "closing_price": 900.0,
        "nav_per_unit": 880.0,
        "nav_total": 1_000_000_000.0,
        "units_outstanding": 1_136_364.0,
        "currency": "TZS",
        "ret_1y": 0.125,
        "ret_ytd": 0.05,
        "inception_date": "2026-01-15",
    }
    monkeypatch.setattr(funds_fetch.B, "fetch", lambda url: state_html([rec]).encode())
    out = funds_fetch.fetch_fund("IEACLC-ETF")
    assert out["date"] == "2026-12-24"
    assert out["nav_per_unit"] == 880.0
    assert out["dse_close"] == 900.0
    assert out["premium_discount_pct"] == pytest.approx((900 - 880) / 880 * 100)
    assert out["aum"] == 1_000_000_000.0
    assert out["units_outstanding"] == 1_136_364.0
    assert out["ret_1y"] == 12.5
    assert out["ret_ytd"] == 5.0
    assert out["inception_date"] == "2026-01-15"
    assert out["fund_currency"] == "TZS"


def test_fetch_fund_html_fallback_and_units_sanity(monkeypatch):
    html = """
    <div>Data as of <b>2026-12-24</b></div>
    <div>Closing price (DSE): 1,000</div>
    <div>NAV per unit: 950</div>
    <div>Fund size TZS 5B</div>
    <div>12-month NAV return 10.5%</div>
    """
    monkeypatch.setattr(funds_fetch.B, "fetch", lambda url: html.encode())
    out = funds_fetch.fetch_fund("IEACLC-ETF")
    assert out["date"] == "2026-12-24"
    assert out["dse_close"] == 1000.0
    assert out["nav_per_unit"] == 950.0
    assert out["premium_discount_pct"] == pytest.approx((1000 - 950) / 950 * 100)
    assert out["aum"] == 5e9
    assert out["ret_1y"] == 10.5
    assert out["fund_currency"] == "TZS"

    rec = {
        "fund_name": "iTrust EAC Large Cap ETF",
        "date": "2026-12-24",
        "closing_price": 1000,
        "nav_per_unit": 1,
        "nav_total": 1_000_000,
        "units_outstanding": 10,  # nav*units is far from nav_total -> drop units
        "currency": "TZS",
    }
    monkeypatch.setattr(funds_fetch.B, "fetch", lambda url: state_html([rec]).encode())
    out = funds_fetch.fetch_fund("IEACLC-ETF")
    assert out["units_outstanding"] is None
    assert out["aum"] == 1_000_000


def test_fetch_fund_unknown_page_raises():
    with pytest.raises(RuntimeError, match="No NavViewTZ page"):
        funds_fetch.fetch_fund("UNKNOWN")
