import datetime
import json
from pathlib import Path

import pytest

from soko_pulse import backfill, dse_fetch, itrust_fetch
from tests.support import make_dse_pdf

SAMPLE_CSV = Path(__file__).resolve().parents[2] / "soko_pulse" / "sample_report.csv"


class TestItrustFetch:
    def test_fetch_summary_maps_fields(self, monkeypatch):
        payload = {
            "success": True,
            "tradeDate": "2026-12-28",
            "data": [
                {"Symbol": " crdb ", "Open": None, "High": 2970, "Low": 2870,
                 "Close": 2930, "Turnover": 734742550, "Change": 100},
            ],
        }
        monkeypatch.setattr(itrust_fetch, "_get_json", lambda url: payload)
        rows = itrust_fetch.fetch_summary()
        assert rows == [{
            "ticker": "CRDB", "date": "2026-12-28", "open": None,
            "high": 2970, "low": 2870, "close": 2930, "volume": None,
            "traded_value": 734742550, "bid": None, "bid_qty": None,
            "ask": None, "ask_qty": None, "change": 100,
        }]

    def test_fetch_summary_rejects_failed_payload(self, monkeypatch):
        monkeypatch.setattr(itrust_fetch, "_get_json",
                            lambda url: {"success": False, "error": "down"})
        with pytest.raises(RuntimeError, match="reported failure"):
            itrust_fetch.fetch_summary()

    def test_fetch_market_reports_passthrough(self, monkeypatch):
        reports = [{"date": "12/24/2026", "pdfUrl": "https://example/r.pdf"}]
        monkeypatch.setattr(itrust_fetch, "_get_json", lambda url: reports)
        assert itrust_fetch.fetch_market_reports() == reports


class TestDseFetch:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("1,234.5", 1234.5),
            ("1.2k", 1200.0),
            ("3M", 3_000_000.0),
            ("2b", 2_000_000_000.0),
            ("12.5%", 12.5),
            ("TZS 500", 500.0),
            ("n/a", None),
            (None, None),
        ],
    )
    def test_to_number(self, raw, expected):
        assert dse_fetch.to_number(raw) == expected

    @pytest.mark.parametrize(
        "header,field",
        [
            ("Ticker", "ticker"),
            ("Symbol", "ticker"),
            ("Last Traded Price", "close"),
            ("Ask Size", "ask_qty"),
            ("Bid Size", "bid_qty"),
            ("Volume (shares)", "volume"),
            ("Unknown", None),
        ],
    )
    def test_match_column(self, header, field):
        assert dse_fetch.match_column(header) == field

    def test_parse_rows(self):
        headers = ["Symbol", "Open", "High", "Low", "Close", "Volume",
                   "Turnover", "Bid", "Bid Size", "Ask", "Ask Size"]
        rows = [
            ["CRDB", "2,700", "2,800", "2,690", "2,760", "479,300",
             "1.3b", "2760", "68", "2770", "85000"],
            ["", "", "", "", "", "", "", "", "", "", ""],
            ["BAD TICKER", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1"],
            ["NMB", None, None, None, "5,400", None, None, None, None, None, None],
        ]
        parsed = dse_fetch.parse_rows(headers, rows)
        assert [r["ticker"] for r in parsed] == ["CRDB", "NMB"]
        assert parsed[0]["open"] == 2700
        assert parsed[0]["close"] == 2760
        assert parsed[0]["traded_value"] == 1_300_000_000
        assert parsed[0]["bid_qty"] == 68
        assert parsed[1]["close"] == 5400
        assert parsed[1]["volume"] is None

    def test_parse_rows_requires_ticker_and_close(self):
        with pytest.raises(ValueError, match="Could not identify"):
            dse_fetch.parse_rows(["Ticker", "Volume"], [["CRDB", "100"]])

    def test_parse_csv_report_file_and_text(self):
        rows = dse_fetch.parse_csv_report(str(SAMPLE_CSV))
        assert len(rows) == 4
        assert rows[0]["ticker"] == "CRDB"
        assert rows[0]["close"] == 2760.0

        text = "Ticker;Close;Volume\nCRDB;2,820;1,000\nNMB;1,920;2,000\n"
        rows = dse_fetch.parse_csv_report(text)
        assert [(r["ticker"], r["close"], r["volume"]) for r in rows] == [
            ("CRDB", 2820.0, 1000.0), ("NMB", 1920.0, 2000.0)]

    def test_parse_csv_report_errors(self):
        with pytest.raises(ValueError, match="No header row"):
            dse_fetch.parse_csv_report("foo,bar\n1,2\n")
        with pytest.raises(FileNotFoundError):
            dse_fetch.parse_csv_report("does-not-exist")


class TestBackfillHelpers:
    @pytest.mark.parametrize(
        "value,count,expected",
        [
            ("1,234", 1, [1234.0]),
            ("100\n200", 2, [100.0, 200.0]),
            ("100 200", 2, [100.0, 200.0]),
            ("bad", 1, None),
            ("100\nbad", 2, None),
        ],
    )
    def test_aligned_numbers(self, value, count, expected):
        assert backfill._aligned_numbers(value, count) == expected

    def test_last_and_paired_numbers(self):
        assert backfill._last_numbers("1 2\n3 4", 2) == [2.0, 4.0]
        assert backfill._last_numbers("1 2", 1) == [2.0]
        assert backfill._last_numbers("1 2 3 4", 2) is None
        assert backfill._paired_numbers("100 110\n200 210", 2) == ([100.0, 200.0], [110.0, 210.0])
        assert backfill._paired_numbers("100 110 200 210", 2) == ([100.0, 200.0], [110.0, 210.0])
        assert backfill._paired_numbers("100 110", 1) == ([100.0], [110.0])
        assert backfill._paired_numbers("100", 1) is None

    def test_rows_from_table_width_seven(self):
        row = ["CRDB\nNMB", "2830\n1890", "2930\n1900", "x\ny", "a\nb",
               "250,779\n1,255,042", "734,742,550\n2,335,698,080"]
        rows = backfill._rows_from_table(row, {"CRDB", "NMB"})
        assert len(rows) == 2
        assert rows[0] == {
            "ticker": "CRDB", "open": 2830.0, "high": None, "low": None,
            "close": 2930.0, "volume": 250779.0, "traded_value": 734742550.0,
            "bid": None, "bid_qty": None, "ask": None, "ask_qty": None,
        }
        assert rows[1]["ticker"] == "NMB"
        assert rows[1]["close"] == 1900.0

    def test_rows_from_table_width_six(self):
        row6 = ["CRDB\nNMB", "2830\n1890", "2930\n1900", "x\ny",
                "10 250,779\n20 1,255,042", "734,742,550\n2,335,698,080"]
        rows = backfill._rows_from_table(row6, {"CRDB", "NMB"})
        assert [r["volume"] for r in rows] == [250779.0, 1255042.0]
        assert [(r["open"], r["close"]) for r in rows] == [
            (2830.0, 2930.0), (1890.0, 1900.0)]

    def test_rows_from_table_rejects_unknown_or_bad_shape(self):
        assert backfill._rows_from_table(["XYZ", "1", "2", "3", "4", "5", "6"], {"CRDB"}) == []
        assert backfill._rows_from_table(["CRDB", "1", "2", "3"], {"CRDB"}) == []
        assert backfill._rows_from_table(["CRDB", "bad", "2", "3", "4", "5", "6"], {"CRDB"}) == []

    def test_report_date(self):
        assert backfill._report_date({"date": "12/24/2026"}) == "2026-12-24"
        with pytest.raises(ValueError):
            backfill._report_date({"date": "not-a-date"})

    def test_parse_pdf_from_generated_table(self):
        data = make_dse_pdf([
            ["CRDB", "2830", "2930", "2970", "2870", "250779", "734742550"],
            ["NMB", "1890", "1900", "1970", "1880", "1255042", "2335698080"],
        ])
        rows = backfill.parse_pdf(data, ["CRDB", "NMB", "TBL"])
        assert [r["ticker"] for r in rows] == ["CRDB", "NMB"]
        assert rows[0]["open"] == 2830.0
        assert rows[0]["close"] == 2930.0
        assert rows[0]["volume"] == 250779.0
        assert rows[0]["traded_value"] == 734742550.0
        assert rows[0]["high"] is None
