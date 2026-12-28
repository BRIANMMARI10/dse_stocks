import math

import pytest

from soko_pulse import calc


def test_required_capital_standard_case():
    r = calc.required_capital(100000, 200000, 12, 24)
    factor = (1 + 0.12 / 12) ** 24
    assert r["required_capital_tzs"] == pytest.approx(200000 / (factor - 1), abs=0.01)
    assert r["expected_gain_at_full_capital_tzs"] == pytest.approx(100000 * (factor - 1), abs=0.01)
    assert r["gap_tzs"] == pytest.approx(200000 - 100000 * (factor - 1), abs=0.01)
    assert "need" in r["verdict"] and "capital" in r["verdict"]
    assert r["assumptions"] == {
        "annual_rate_pct": 12,
        "horizon_months": 24,
        "compounding": "discrete monthly (annual_rate/12 per month)",
    }


def test_required_capital_zero_target_and_achievable_target():
    assert calc.required_capital(100000, 0, 10, 12)["required_capital_tzs"] == 0
    assert "target is zero" in calc.required_capital(100000, 0, 10, 12)["verdict"]
    r = calc.required_capital(100000, 5000, 12, 12)
    assert "achievable" in r["verdict"]
    assert r["gap_tzs"] == 0


def test_required_capital_zero_capital_and_unreachable_rate():
    r = calc.required_capital(0, 1000, 12, 12)
    assert "impossible with zero capital" in r["verdict"]
    r = calc.required_capital(1000, 1000, -50, 12)
    assert "cannot reach" in r["verdict"]
    assert r["required_capital_tzs"] is None


@pytest.mark.parametrize(
    "args,exc,message",
    [
        ((-1, 100, 10, 12), ValueError, "capital must be positive"),
        ((1000, -1, 10, 12), ValueError, "target_gain_tzs must be positive"),
        ((1000, 100, float("nan"), 12), ValueError, "annual_rate_pct must be a finite number"),
        ((1000, 100, -100, 12), ValueError, "annual_rate_pct must be greater than -100"),
        ((1000, 100, 10, 0), ValueError, "horizon_months must be a positive whole number"),
        ((1000, 100, 10, 1.5), ValueError, "horizon_months must be a positive whole number"),
        ((1000, 100, 10, float("inf")), ValueError, "horizon_months must be a finite number"),
        (("x", 100, 10, 12), ValueError, "capital must be a finite number"),
    ],
)
def test_required_capital_validation(args, exc, message):
    with pytest.raises(exc, match=message):
        calc.required_capital(*args)


def test_compare_scenarios_values_and_caveat():
    r = calc.compare_scenarios(2_000_000, 12, 8, 10, 15)
    assert r["money_market"]["rate_used_pct"] == 8.0
    assert r["money_market"]["expected_gain_tzs"] == pytest.approx(160000.0, abs=0.01)
    assert r["fixed_income"]["end_value_tzs"] == pytest.approx(2_200_000.0, abs=0.01)
    assert r["equity"]["end_value_tzs"] == pytest.approx(2_300_000.0, abs=0.01)
    assert r["assumptions"]["horizon_months"] == 12
    assert "fractional-year" in r["assumptions"]["compounding"]
    assert "not a forecast" in r["_caveat"]


def test_compare_scenarios_fractional_and_zero_capital():
    r = calc.compare_scenarios(0, 6, 8, 10, 15)
    for key in ("money_market", "fixed_income", "equity"):
        assert r[key]["end_value_tzs"] == 0
        assert r[key]["expected_gain_tzs"] == 0
    r = calc.compare_scenarios(1_000_000, 6, 8, 10, 15)
    expected = 1_000_000 * ((1.08 ** 0.5) - 1)
    assert r["money_market"]["expected_gain_tzs"] == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    "args,message",
    [
        ((-1, 12, 8, 10, 15), "capital must be positive"),
        ((1000, 0, 8, 10, 15), "horizon_months must be positive"),
        ((1000, 12, math.nan, 10, 15), "money_market_rate_pct must be a finite number"),
        ((1000, 12, 8, -100, 15), "fixed_income_rate_pct must be greater than -100"),
        ((1000, 12, 8, 10, math.inf), "equity_rate_pct must be a finite number"),
    ],
)
def test_compare_scenarios_validation(args, message):
    with pytest.raises(ValueError, match=message):
        calc.compare_scenarios(*args)
