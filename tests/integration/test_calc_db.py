import pytest

from soko_pulse import calc
from tests.support import add_dividend, add_price, days_ago


def seed_prices(conn):
    add_price(conn, "CRDB", date="2026-12-28", close=2820.0)
    add_price(conn, "NMB", date="2026-12-28", close=1920.0)
    add_price(conn, "TBL", date="2026-12-28", close=10100.0)


class TestShareMath:
    def test_known_crdb_200_share_math(self, conn):
        seed_prices(conn)
        r = calc.share_math("crdb", 200)
        assert r["ticker"] == "CRDB"
        assert r["shares"] == 200
        assert r["price"] == 2820.0
        assert r["price_date"] == "2026-12-28"
        assert r["cost_tzs"] == 564000.0
        assert r["buy_fees_tzs"] == 4512.0
        assert r["all_in_cost_tzs"] == 568512.0
        assert r["breakeven_sell_price"] == 2865.48
        assert r["estimated_sell_fees_at_breakeven_tzs"] == 4584.77
        assert r["breakeven_vs_close_pct"] == 1.61
        assert "0.8% estimated buy fee and 0.8% estimated sell fee" in r["note"]

    def test_missing_price_returns_error(self, conn):
        assert calc.share_math("KCB", 10) == {"error": "no price for KCB"}

    @pytest.mark.parametrize("shares", [0, -1, 1.5, "2"])
    def test_invalid_shares_raise(self, conn, shares):
        with pytest.raises(ValueError, match="positive whole number"):
            calc.share_math("CRDB", shares)


class TestPlanPortfolio:
    def test_exact_allocation_with_cash_and_rounding(self, conn):
        seed_prices(conn)
        r = calc.plan_portfolio(2_000_000, "CRDB:40,NMB:25,CASH:15")
        assert r["capital_tzs"] == 2_000_000.0
        assert r["allocation_pct_total"] == 80.0
        assert r["cash_reserve_tzs"] == 300000.0
        assert r["unallocated_tzs"] == 401917.76
        assert "0.8% buy + 0.8% sell" in r["note"]
        by_t = {p["ticker"]: p for p in r["positions"]}
        crdb = by_t["CRDB"]
        assert crdb["target_amount_tzs"] == 800000.0
        assert crdb["shares"] == 281
        assert crdb["price"] == 2820.0
        assert crdb["cost_tzs"] == 792420.0
        assert crdb["buy_fees_tzs"] == 6339.36
        assert crdb["estimated_sell_fees_tzs"] == 6339.36
        assert crdb["estimated_round_trip_fees_tzs"] == 12678.72
        assert crdb["uninvested_by_rounding_tzs"] == 1240.64
        nmb = by_t["NMB"]
        assert nmb["shares"] == 258
        assert nmb["cost_tzs"] == 495360.0
        assert nmb["buy_fees_tzs"] == 3962.88
        assert nmb["uninvested_by_rounding_tzs"] == 677.12
        cash = by_t["CASH"]
        assert cash == {
            "ticker": "CASH", "allocation_pct": 15.0, "amount_tzs": 300000.0,
            "shares": 0, "note": "cash reserve",
        }

    def test_full_allocation_and_zero_capital(self, conn):
        seed_prices(conn)
        r = calc.plan_portfolio(100000, "TBL:100")
        assert r["allocation_pct_total"] == 100.0
        tbl = r["positions"][0]
        assert tbl["shares"] == 9
        assert tbl["cost_tzs"] == 90900.0
        assert r["unallocated_tzs"] == tbl["uninvested_by_rounding_tzs"]

        r0 = calc.plan_portfolio(0, "CRDB:50,CASH:50")
        assert r0["positions"][0]["shares"] == 0
        assert r0["unallocated_tzs"] == 0.0

    def test_missing_price_is_reported_per_position(self, conn):
        seed_prices(conn)
        r = calc.plan_portfolio(100000, "NOPE:50,CASH:50")
        assert {"ticker": "NOPE", "error": "no price for NOPE"} in r["positions"]
        assert r["cash_reserve_tzs"] == 50000.0

    @pytest.mark.parametrize(
        "allocation,message",
        [
            ("", "allocation is empty"),
            ("CRDB", "invalid allocation entry"),
            ("CRDB:abc", "invalid allocation entry"),
            ("CRDB:nan", "invalid allocation entry"),
            ("CRDB:-1", "invalid allocation entry"),
            ("CRDB:0", "must total between 0 and 100"),
            ("CRDB:40,NMB:70", "must total between 0 and 100"),
            (":50", "invalid allocation entry"),
        ],
    )
    def test_invalid_allocation_raises(self, conn, allocation, message):
        with pytest.raises(ValueError, match=message):
            calc.plan_portfolio(100000, allocation)

    def test_invalid_capital_raises(self, conn):
        with pytest.raises(ValueError, match="capital must be positive"):
            calc.plan_portfolio(-1, "CRDB:100")


class TestDividendPlan:
    def test_crdb_dividend_plan_uses_latest_past_dps(self, conn):
        seed_prices(conn)
        paid_recent = days_ago(45)
        paid_old = days_ago(380)
        add_dividend(conn, "CRDB", ex_date=days_ago(60), dps=90.0,
                     paid_date=paid_recent)
        add_dividend(conn, "CRDB", ex_date=days_ago(400), dps=65.0,
                     paid_date=paid_old)
        future = (days_ago(-30))
        add_dividend(conn, "CRDB", ex_date=future, dps=100.0)

        r = calc.dividend_plan(500000, "crdb")
        assert r["ticker"] == "CRDB"
        assert r["shares"] == 175
        assert r["cost_tzs"] == 493500.0
        assert r["buy_fees_tzs"] == 3948.0
        assert r["all_in_cost_tzs"] == 497448.0
        assert r["latest_dps"] == 90.0
        assert r["annual_dividend_tzs"] == 15750.0
        assert r["yield_on_cost_pct"] == 3.19
        assert r["historic_paid_months"] == sorted(
            {paid_recent[5:7], paid_old[5:7]}
        )
        assert r["historic_ex_months"] == sorted(
            {days_ago(60)[5:7], days_ago(400)[5:7]}
        )
        assert "assumes latest declared DPS repeats" in r["note"]

    def test_no_dividends_and_missing_price(self, conn):
        seed_prices(conn)
        add_price(conn, "KCB", date="2026-12-28", close=1960.0)
        r = calc.dividend_plan(500000, "KCB")
        assert r["latest_dps"] is None
        assert r["annual_dividend_tzs"] is None
        assert r["yield_on_cost_pct"] is None
        assert r["historic_paid_months"] == []
        assert r["historic_ex_months"] == []
        assert calc.dividend_plan(1000, "NOPE") == {"error": "no price for NOPE"}

    @pytest.mark.parametrize("capital", [0, -5])
    def test_invalid_capital_raises(self, conn, capital):
        with pytest.raises(ValueError, match="capital must be positive"):
            calc.dividend_plan(capital, "CRDB")
