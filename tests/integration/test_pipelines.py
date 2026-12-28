import argparse

import pytest

from soko_pulse import (
    ae_sync, backfill, cli, company_sync, db, funds_fetch,
)
from tests.support import (
    add_fund, add_fund_nav, add_price, kcb_csv_rows,
)



class TestImportLive:
    def _rows(self, count=20, date="2026-12-28", close=2820.0):
        return [
            {"ticker": f"T{i:02d}", "date": date, "open": None,
             "high": close + 50, "low": close - 50, "close": close,
             "volume": None, "traded_value": 1000000.0, "bid": None,
             "bid_qty": None, "ask": None, "ask_qty": None, "change": 10}
            for i in range(count)
        ]

    def test_import_then_update(self, conn, monkeypatch, capsys):
        monkeypatch.setattr(cli.itrust_fetch, "fetch_summary",
                            lambda: self._rows(20))
        cli.cmd_import_live(argparse.Namespace())
        assert "imported 20 stocks for trading day 2026-12-28" in capsys.readouterr().out
        assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 20

        monkeypatch.setattr(cli.itrust_fetch, "fetch_summary",
                            lambda: self._rows(20, close=2900.0))
        cli.cmd_import_live(argparse.Namespace())
        assert "updated 20 stocks for trading day 2026-12-28" in capsys.readouterr().out
        assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 20
        assert conn.execute(
            "SELECT close FROM prices WHERE ticker='T00'").fetchone()[0] == 2900.0

    def test_refuses_partial_import(self, conn, monkeypatch):
        monkeypatch.setattr(cli.itrust_fetch, "fetch_summary",
                            lambda: self._rows(19))
        with pytest.raises(RuntimeError, match="refusing partial price import"):
            cli.cmd_import_live(argparse.Namespace())
        assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 0


class TestBackfillPrices:
    def _reports(self):
        return [
            {"date": "12/23/2026", "pdfUrl": "https://example/2312.pdf"},
            {"date": "12/24/2026", "pdfUrl": "https://example/2412.pdf"},
            {"date": "bad-date", "pdfUrl": "https://example/bad.pdf"},
        ]

    def _row(self, ticker, close, open_=None, volume=None):
        return {"ticker": ticker, "open": open_, "high": None, "low": None,
                "close": close, "volume": volume, "traded_value": 123456.0,
                "bid": None, "bid_qty": None, "ask": None, "ask_qty": None}

    def test_import_new_dates_and_since_filter(self, conn, monkeypatch):
        add_price(conn, "CRDB", date="2026-12-01", close=2800.0)
        monkeypatch.setattr(backfill.itrust_fetch, "fetch_market_reports",
                            lambda: self._reports())
        monkeypatch.setattr(backfill, "_download", lambda url: url.encode())
        calls = []

        def fake_parse(data, known):
            calls.append((data.decode(), set(known)))
            return [self._row("CRDB", 2930.0, open_=2830.0, volume=250779.0),
                    self._row("NMB", 1900.0, open_=1890.0, volume=1255042.0)]

        monkeypatch.setattr(backfill, "parse_pdf", fake_parse)

        out = backfill.backfill_prices(conn, db, since="2026-12-24",
                                       sleep_seconds=0)
        assert out == ["2026-12-24: imported 2 tickers",
                       "backfill complete: 2 rows added across 1 reports"]
        assert calls == [("https://example/2412.pdf", {"CRDB"})]
        assert conn.execute(
            "SELECT COUNT(*) FROM prices WHERE date='2026-12-24'").fetchone()[0] == 2
        row = conn.execute(
            "SELECT * FROM prices WHERE ticker='CRDB' AND date='2026-12-24'"
        ).fetchone()
        assert (row["open"], row["close"], row["volume"]) == (2830.0, 2930.0, 250779.0)

    def test_force_refreshes_existing_date(self, conn, monkeypatch):
        add_price(conn, "CRDB", date="2026-12-24", close=1.0)
        monkeypatch.setattr(backfill.itrust_fetch, "fetch_market_reports",
                            lambda: [self._reports()[1]])
        monkeypatch.setattr(backfill, "_download", lambda url: b"pdf")
        monkeypatch.setattr(backfill, "parse_pdf",
                            lambda data, known: [self._row("CRDB", 2930.0, open_=2830.0,
                                                            volume=250779.0)])
        out = backfill.backfill_prices(conn, db, force=True, sleep_seconds=0)
        assert out[0] == "2026-12-24: imported 1 tickers"
        row = conn.execute(
            "SELECT * FROM prices WHERE ticker='CRDB' AND date='2026-12-24'"
        ).fetchone()
        assert row["close"] == 2930.0
        assert row["open"] == 2830.0
        assert row["volume"] == 250779.0

    def test_limit_and_fallback_known_tickers(self, conn, monkeypatch):
        monkeypatch.setattr(backfill.itrust_fetch, "fetch_market_reports",
                            lambda: self._reports())
        monkeypatch.setattr(backfill.itrust_fetch, "fetch_summary",
                            lambda: [{"ticker": "CRDB"}, {"ticker": "NMB"}])
        monkeypatch.setattr(backfill, "_download", lambda url: b"pdf")
        seen = []

        def fake_parse(data, known):
            seen.append(set(known))
            return [self._row("CRDB", 2930.0)]

        monkeypatch.setattr(backfill, "parse_pdf", fake_parse)
        out = backfill.backfill_prices(conn, db, limit=1, sleep_seconds=0)
        assert out == ["2026-12-24: imported 1 tickers",
                       "backfill complete: 1 rows added across 1 reports"]
        assert seen == [{"CRDB", "NMB"}]

    def test_download_parse_and_empty_failures(self, conn, monkeypatch):
        add_price(conn, "CRDB", close=2800.0)
        monkeypatch.setattr(backfill.itrust_fetch, "fetch_market_reports",
                            lambda: [self._reports()[1]])
        monkeypatch.setattr(backfill.time, "sleep", lambda s: None)
        monkeypatch.setattr(
            backfill, "_download",
            lambda url: (_ for _ in ()).throw(RuntimeError("404")))
        out = backfill.backfill_prices(conn, db, sleep_seconds=0)
        assert out == ["2026-12-24: FAILED to download report (404)",
                       "backfill complete: 0 rows added across 1 reports"]

        monkeypatch.setattr(backfill, "_download", lambda url: b"pdf")
        monkeypatch.setattr(
            backfill, "parse_pdf",
            lambda data, known: (_ for _ in ()).throw(ValueError("corrupt")))
        out = backfill.backfill_prices(conn, db, sleep_seconds=0)
        assert out[0] == "2026-12-24: FAILED to parse report (corrupt)"

        monkeypatch.setattr(backfill, "parse_pdf", lambda data, known: [])
        out = backfill.backfill_prices(conn, db, sleep_seconds=0)
        assert out[0] == "2026-12-24: no recognisable equity rows"


class TestAeSync:
    def test_kcb_kes_conversion_and_persistence(self, conn, monkeypatch):
        rows = kcb_csv_rows()
        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: rows)
        seen_codes = []

        def fake_fx(code):
            seen_codes.append(code)
            return 21.607566

        monkeypatch.setattr(ae_sync, "_fx_rate", fake_fx)

        row = ae_sync.sync(conn, db, "KCB", slug="kcb-group")
        assert seen_codes == ["KES"]
        fx = 21.607566
        assert row["ticker"] == "KCB"
        assert row["period_end"] == "2025-12-31"
        assert row["period_type"] == "FY"
        assert row["currency"] == "TZS"
        assert row["revenue"] == pytest.approx((157_643e6 + 51_457e6) * fx)
        assert row["net_income"] == pytest.approx(68_351e6 * fx)
        assert row["eps"] == pytest.approx(20.8 * fx)
        assert row["bvps"] == pytest.approx(340_555e6 * fx / 3_213_000_000)
        assert row["total_assets"] == pytest.approx(2_147_206e6 * fx)
        assert row["total_equity"] == pytest.approx(340_555e6 * fx)
        assert row["total_debt"] == pytest.approx(100_000e6 * fx)
        assert row["shares_outstanding"] == 3_213_000_000
        assert row["source"] == "africanexponent.com/kcb-group FY2025 audited figures"
        assert row["note"] == "FY audited (KES), converted at KES 21.608 = TZS 1"

        stored = conn.execute(
            "SELECT * FROM latest_fundamentals WHERE ticker='KCB'"
        ).fetchone()
        assert stored["eps"] == pytest.approx(20.8 * fx)
        assert stored["source"].startswith("africanexponent.com/kcb-group")
        assert stored["currency"] == "TZS"

    def test_tzs_company_does_not_call_fx(self, conn, monkeypatch):
        rows = [
            {"concept": "revenue", "fiscal_year_end": "2025-12-31", "value": "100", "unit": "TZS"},
            {"concept": "profit_for_year", "fiscal_year_end": "2025-12-31", "value": "10", "unit": "TZS"},
            {"concept": "eps_basic_diluted", "fiscal_year_end": "2025-12-31", "value": "1", "unit": "TZS"},
            {"concept": "weighted_average_shares", "fiscal_year_end": "2025-12-31", "value": "10", "unit": "shares"},
            {"concept": "total_assets", "fiscal_year_end": "2025-12-31", "value": "200", "unit": "TZS"},
            {"concept": "total_equity", "fiscal_year_end": "2025-12-31", "value": "50", "unit": "TZS"},
        ]
        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: rows)
        monkeypatch.setattr(ae_sync, "_fx_rate",
                            lambda code: pytest.fail("fx called for TZS"))
        row = ae_sync.sync(conn, db, "TESTCO", slug="testco")
        assert row["revenue"] == 100.0
        assert row["eps"] == 1.0
        assert row["bvps"] == 5.0
        assert row["total_debt"] == 0.0
        assert row["note"] == "FY audited (TZS)"

    def test_sync_errors(self, conn, monkeypatch):
        with pytest.raises(RuntimeError, match="No AfricanExponent slug"):
            ae_sync.sync(conn, db, "NOSUCH")

        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: [])
        with pytest.raises(RuntimeError, match="empty CSV"):
            ae_sync.sync(conn, db, "KCB")

        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: [
            {"concept": "revenue", "fiscal_year_end": "2025-12-31",
             "value": "1", "unit": "EUR"}
        ])
        with pytest.raises(RuntimeError, match="unexpected currency units"):
            ae_sync.sync(conn, db, "KCB")

        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: kcb_csv_rows())
        monkeypatch.setattr(ae_sync, "_fx_rate", lambda code: None)
        with pytest.raises(RuntimeError, match="no KES->TZS rate available"):
            ae_sync.sync(conn, db, "KCB")

        rows = [r for r in kcb_csv_rows() if r["concept"] != "profit_for_year"]
        monkeypatch.setattr(ae_sync, "_fetch_csv", lambda slug: rows)
        monkeypatch.setattr(ae_sync, "_fx_rate", lambda code: 20.0)
        with pytest.raises(RuntimeError, match="missing"):
            ae_sync.sync(conn, db, "KCB")

    def test_fetch_csv_skips_comments_and_pick(self, conn, monkeypatch):
        csv_text = (
            'concept,fiscal_year_end,value,unit\n'
            '# comment\n'
            'revenue,2025-12-31,"1,000",TZS\n'
        )
        monkeypatch.setattr(ae_sync.B, "fetch", lambda url: csv_text.encode())
        rows = ae_sync._fetch_csv("some-slug")
        assert len(rows) == 1
        assert ae_sync.pick(rows, "revenue", "2025-12-31") == 1000.0
        assert ae_sync.pick(rows, "revenue", "2024-12-31") is None


class TestCompanySync:
    def test_tokens_and_compute_ttm(self):
        assert company_sync._tokens_to_numbers(" 1,234.5 300", 10000) == [1234.5, 300]
        assert company_sync._tokens_to_numbers("abc - 12.34", 10000) == [12.34]
        fy = {"revenue": 100, "net_income": 10}
        cur = {"revenue": 40, "net_income": 5}
        prev = {"revenue": 30, "net_income": 4}
        assert company_sync.compute_ttm(fy, cur, prev) == {
            "revenue": 110, "net_income": 11}

    def test_tbl_fy_constants_sync(self, conn):
        row = company_sync.sync(conn, db, "TBL")
        assert row["ticker"] == "TBL"
        assert row["period_end"] == "2025-12-31"
        assert row["period_type"] == "FY"
        assert row["revenue"] == 1_657_831e6
        assert row["net_income"] == 203_695e6
        assert row["total_assets"] == 1_162_812e6
        assert row["total_equity"] == 664_879e6
        assert row["total_debt"] == 15_051e6
        assert row["shares_outstanding"] == 295.7e6
        assert row["eps"] == pytest.approx(203_695e6 / 295.7e6)
        assert row["bvps"] == pytest.approx(664_879e6 / 295.7e6)
        assert "TTM pending" in row["note"]
        stored = conn.execute(
            "SELECT * FROM latest_fundamentals WHERE ticker='TBL'").fetchone()
        assert stored["revenue"] == 1_657_831e6

    def test_voda_missing_report(self, conn, monkeypatch, tmp_path):
        monkeypatch.setattr(company_sync, "REPORTS_DIR", str(tmp_path))
        with pytest.raises(RuntimeError, match="voda_h1_2026.pdf not found"):
            company_sync.sync(conn, db, "VODA")


class TestFundsSync:
    def _valid(self, nav=1000.0):
        return {
            "date": "2026-12-24", "nav_per_unit": nav, "dse_close": 900.0,
            "premium_discount_pct": -10.0, "aum": 5e9, "units_outstanding": 5e6,
            "ret_1y": 8.5, "inception_date": "2020-01-01",
        }

    def test_sync_upserts_funds_and_rejects_invalid_nav(self, conn, monkeypatch):
        calls = []

        def fake_fetch(ticker, page):
            calls.append(ticker)
            if ticker == "ZAN TIMIZA ETF":
                return {**self._valid(), "date": "not-a-date"}
            if ticker == "VERTEX-ETF":
                return {**self._valid(), "nav_per_unit": 0}
            if ticker == "IGROWTH":
                return {**self._valid(), "date": None}
            return self._valid()

        monkeypatch.setattr(funds_fetch, "fetch_fund", fake_fetch)

        out = funds_fetch.sync(conn, db)
        assert len(calls) == 8
        assert conn.execute("SELECT COUNT(*) FROM funds").fetchone()[0] == 9
        assert any(line.startswith("ZAN TIMIZA ETF: FAIL invalid NAV date") for line in out)
        assert any(line.startswith("VERTEX-ETF: FAIL invalid NAV 0") for line in out)
        assert any(line.startswith("IGROWTH: FAIL no NAV date") for line in out)
        assert conn.execute("SELECT COUNT(*) FROM fund_nav").fetchone()[0] == 5
        row = conn.execute(
            "SELECT * FROM fund_nav WHERE ticker='IEACLC-ETF'").fetchone()
        assert row["date"] == "2026-12-24"
        assert row["nav_per_unit"] == 1000.0
        assert row["premium_discount_pct"] == -10.0
        assert row["aum"] == 5e9
        assert row["units_outstanding"] == 5e6
        assert row["ret_1y_pct"] == 8.5
        assert row["source"] == "navviewtz.com"
        inc = conn.execute(
            "SELECT inception_date FROM funds WHERE ticker='IEACLC-ETF'").fetchone()
        assert inc["inception_date"] == "2020-01-01"
        zan = conn.execute("SELECT * FROM funds WHERE ticker='ZAN-ETF'").fetchone()
        assert zan["fund_name"] == "Zan ETF"

    def test_sync_keeps_previous_snapshot_when_new_nav_invalid(self, conn, monkeypatch):
        monkeypatch.setattr(funds_fetch, "fetch_fund",
                            lambda ticker, page: self._valid(nav=1000.0))
        funds_fetch.sync(conn, db)
        assert conn.execute("SELECT COUNT(*) FROM fund_nav").fetchone()[0] == 8

        def bad(ticker, page):
            if ticker == "IGROWTH":
                return {**self._valid(), "date": None}
            return self._valid(nav=1100.0)

        monkeypatch.setattr(funds_fetch, "fetch_fund", bad)
        out = funds_fetch.sync(conn, db)
        assert any("IGROWTH: FAIL no NAV date returned; kept previous snapshot" in x
                   for x in out)
        old = conn.execute("SELECT * FROM fund_nav WHERE ticker='IGROWTH'").fetchone()
        assert old["date"] == "2026-12-24"
        assert old["nav_per_unit"] == 1000.0
        new = conn.execute(
            "SELECT * FROM fund_nav WHERE ticker='IEACLC-ETF'").fetchone()
        assert new["nav_per_unit"] == 1100.0

    def test_fund_show_and_missing(self, conn):
        assert funds_fetch.show(conn, "NOPE") == "No fund data for NOPE"
        add_fund(conn, ticker="IGROWTH", fund_name="iGrowth Fund")
        add_fund_nav(conn, ticker="IGROWTH", date="2026-12-24", nav=1000.0,
                     close=None, premium=None, aum=100e9,
                     units=100_000_000.0, ret_1y=12.5)
        text = funds_fetch.show(conn, "IGROWTH")
        assert "iGrowth Fund (IGROWTH)" in text
        assert "12m return: +12.50%" in text
        assert "2026-12-24" in text
        assert "1,000.00" in text
        assert "100.0B" in text
