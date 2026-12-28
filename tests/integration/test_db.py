import sqlite3

import pytest

from soko_pulse import db


def test_env_path_override_and_explicit_path_wins(tmp_path, monkeypatch):
    env_path = tmp_path / "env.db"
    explicit = tmp_path / "explicit.db"
    monkeypatch.setenv("SOKOPULSE_DB_PATH", str(env_path))
    c = db.connect()
    c.close()
    assert env_path.exists()
    assert not explicit.exists()

    c = db.connect(str(explicit))
    c.close()
    assert explicit.exists()

    monkeypatch.delenv("SOKOPULSE_DB_PATH", raising=False)
    # DEFAULT_DB was resolved at import time, so the original database path is used.
    assert db.DEFAULT_DB.endswith("dse.db")


def test_schema_tables_views_and_idempotent_reconnect(tmp_path):
    path = tmp_path / "dse.db"
    c = db.connect(str(path))
    tables = {r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
    )}
    assert {"prices", "fundamentals", "dividends", "funds", "fund_nav",
            "latest_prices", "latest_fundamentals", "latest_fund_nav"} <= tables
    cols = {r[1] for r in c.execute("PRAGMA table_info(fund_nav)")}
    assert "ret_1y_pct" in cols
    c.close()

    # Reconnecting should be a harmless no-op for migrations.
    c2 = db.connect(str(path))
    c2.close()


def test_upsert_price_coalesces_missing_fields(conn):
    conn.execute(
        """INSERT INTO prices (date, ticker, open, high, low, close, volume,
                               traded_value, bid, bid_qty, ask, ask_qty)
           VALUES ('2026-12-28', 'CRDB', 2800, 2850, 2790, 2820, 1000,
                   5000000, 2810, 10, 2830, 20)"""
    )
    db.upsert_price(conn, {
        "date": "2026-12-28", "ticker": "CRDB", "open": None,
        "high": 2860, "low": None, "close": 2830, "volume": None,
        "traded_value": 6000000, "bid": None, "bid_qty": None,
        "ask": 2840, "ask_qty": None,
    })
    row = conn.execute("SELECT * FROM prices WHERE date='2026-12-28'").fetchone()
    assert row["open"] == 2800
    assert row["high"] == 2860
    assert row["low"] == 2790
    assert row["close"] == 2830
    assert row["volume"] == 1000
    assert row["traded_value"] == 6000000
    assert row["bid"] == 2810
    assert row["bid_qty"] == 10
    assert row["ask"] == 2840
    assert row["ask_qty"] == 20


def test_latest_views_pick_latest_per_ticker(conn):
    conn.execute(
        "INSERT INTO prices (date, ticker, close) VALUES ('2026-12-24','CRDB',2930)"
    )
    conn.execute(
        "INSERT INTO prices (date, ticker, close) VALUES ('2026-12-28','CRDB',2820)"
    )
    conn.execute(
        "INSERT INTO prices (date, ticker, close) VALUES ('2026-12-24','NMB',1900)"
    )
    latest = {r["ticker"]: r for r in conn.execute("SELECT * FROM latest_prices")}
    assert latest["CRDB"]["date"] == "2026-12-28"
    assert latest["CRDB"]["close"] == 2820
    assert latest["NMB"]["close"] == 1900

    conn.execute(
        """INSERT INTO fundamentals (ticker, period_end, period_type, eps)
           VALUES ('CRDB','2025-12-31','FY',300)"""
    )
    conn.execute(
        """INSERT INTO fundamentals (ticker, period_end, period_type, eps)
           VALUES ('CRDB','2026-09-30','Q3',337)"""
    )
    f = conn.execute("SELECT * FROM latest_fundamentals WHERE ticker='CRDB'").fetchone()
    assert f["period_end"] == "2026-09-30"
    assert f["eps"] == 337

    conn.execute(
        "INSERT INTO fund_nav (ticker, date, nav_per_unit) VALUES ('IGROWTH','2026-12-23',999)"
    )
    conn.execute(
        "INSERT INTO fund_nav (ticker, date, nav_per_unit) VALUES ('IGROWTH','2026-12-24',1000)"
    )
    n = conn.execute("SELECT * FROM latest_fund_nav WHERE ticker='IGROWTH'").fetchone()
    assert n["date"] == "2026-12-24"
    assert n["nav_per_unit"] == 1000


def test_upsert_fundamentals_updates_existing_row(conn):
    row = {
        "ticker": "CRDB", "period_end": "2026-09-30", "period_type": "Q3",
        "currency": "TZS", "revenue": 100.0, "net_income": 10.0, "eps": 2.0,
        "bvps": 5.0, "total_assets": 1000.0, "total_equity": 200.0,
        "total_debt": 50.0, "shares_outstanding": 5.0, "source": "first",
    }
    db.upsert_fundamentals(conn, row)
    row.update({"revenue": 200.0, "source": "second", "period_type": "FY"})
    db.upsert_fundamentals(conn, row)
    rows = conn.execute("SELECT * FROM fundamentals WHERE ticker='CRDB'").fetchall()
    assert len(rows) == 1
    assert rows[0]["revenue"] == 200.0
    assert rows[0]["source"] == "second"
    assert rows[0]["period_type"] == "FY"


def test_upsert_dividend_inserts_and_updates(conn):
    db.upsert_dividend(conn, {"ticker": "CRDB", "ex_date": "2026-05-05",
                              "dps": 90.0, "paid_date": None})
    db.upsert_dividend(conn, {"ticker": "CRDB", "ex_date": "2026-05-05",
                              "dps": 90.0, "paid_date": "2026-06-02"})
    rows = conn.execute("SELECT * FROM dividends WHERE ticker='CRDB'").fetchall()
    assert len(rows) == 1
    assert rows[0]["paid_date"] == "2026-06-02"


def test_readonly_connection_rejects_writes(isolated_db_path):
    c = db.connect()
    db.upsert_price(c, {"date": "2026-12-28", "ticker": "CRDB", "close": 2820})
    c.commit()
    c.close()

    ro = db.connect(readonly=True)
    assert ro.execute("SELECT close FROM prices").fetchone()[0] == 2820
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO prices (date, ticker, close) VALUES ('2026-12-29','X',1)")
    ro.close()
