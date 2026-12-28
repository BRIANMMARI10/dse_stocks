import csv
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from tests.support import days_ago

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_cli(env, *args):
    return subprocess.run(
        [sys.executable, "-m", "soko_pulse", *args],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=60,
    )


def _write_report_csv(path, count=12):
    tickers = ["CRDB", "NMB", "TBL", "TPCC"] + [f"T{i:02d}" for i in range(count - 4)]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Ticker", "Open", "High", "Low", "Close", "Volume",
                    "Turnover", "Bid", "Bid Size", "Ask", "Ask Size"])
        for i, t in enumerate(tickers):
            w.writerow([t, 1000 + i, 1010 + i, 990 + i, 1005 + i, 10000 + i,
                        10_000_000 + i, 1004 + i, 50, 1006 + i, 60])


def _env(tmp_path):
    env = os.environ.copy()
    env["SOKOPULSE_DB_PATH"] = str(tmp_path / "dse.db")
    env["SOKOPULSE_DASHBOARD_PATH"] = str(tmp_path / "dashboard.html")
    env["SKIP_BROWSER"] = "1"
    return env


def test_full_local_cli_pipeline(tmp_path):
    env = _env(tmp_path)
    db_path = Path(env["SOKOPULSE_DB_PATH"])
    dashboard = Path(env["SOKOPULSE_DASHBOARD_PATH"])

    # Keep production/repo data untouched even if it exists.
    prod_db = REPO_ROOT / "data" / "dse.db"
    prod_before = prod_db.read_bytes() if prod_db.exists() else None

    r = _run_cli(env, "init")
    assert r.returncode == 0, r.stderr
    assert db_path.exists()

    report_csv = tmp_path / "report.csv"
    _write_report_csv(report_csv)
    r = _run_cli(env, "import-report", "--file", str(report_csv),
                 "--date", "2026-12-28")
    assert r.returncode == 0, r.stderr
    assert "Imported 12 rows" in r.stdout
    assert "CRDB" in r.stdout

    r = _run_cli(env, "price", "CRDB", "--date", "2026-12-28",
                 "--open", "2800", "--high", "2850", "--low", "2790",
                 "--close", "2820", "--volume", "250000",
                 "--value", "700000000", "--bid", "2810", "--ask", "2830")
    assert r.returncode == 0, r.stderr
    assert "Recorded CRDB close 2820.0 on 2026-12-28" in r.stdout

    r = _run_cli(env, "fund", "CRDB", "--period-end", days_ago(30),
                 "--period-type", "Q3", "--currency", "TZS",
                 "--revenue", "3227598000000", "--net-income", "880170000000",
                 "--eps", "337.05584669", "--bvps", "1252.98865",
                 "--assets", "27452240000000", "--equity", "3271989000000",
                 "--debt", "5835449000000", "--shares", "2611347670.25",
                 "--source", "e2e fixture")
    assert r.returncode == 0, r.stderr
    assert "Saved fundamentals for CRDB" in r.stdout

    r = _run_cli(env, "div", "CRDB", "--dps", "90",
                 "--ex-date", days_ago(60), "--paid", days_ago(45))
    assert r.returncode == 0, r.stderr
    assert "Recorded dividend 90.0 TZS/share for CRDB" in r.stdout

    r = _run_cli(env, "list")
    assert r.returncode == 0, r.stderr
    assert "CRDB" in r.stdout and "2,820" in r.stdout
    assert days_ago(30) in r.stdout

    r = _run_cli(env, "show", "CRDB", "--history", "5")
    assert r.returncode == 0, r.stderr
    assert "CRDB  (price 2,820 on 2026-12-28)" in r.stdout
    assert "P/E" in r.stdout and "Div yield (TTM)" in r.stdout
    assert f"Fundamentals as of {days_ago(30)} (TZS)" in r.stdout
    assert "2026-12-28" in r.stdout

    r = _run_cli(env, "calc", "share-math", "--capital", "1",
                 "--ticker", "crdb", "--shares", "200")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["all_in_cost_tzs"] == 568512.0
    assert out["breakeven_sell_price"] == 2865.48

    r = _run_cli(env, "calc", "required-capital", "--capital", "100000",
                 "--gain", "200000", "--rate", "12", "--months", "24")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["required_capital_tzs"] > 0

    r = _run_cli(env, "calc", "plan", "--capital", "2000000",
                 "--allocation", "CRDB:40,NMB:25,CASH:15")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["cash_reserve_tzs"] == 300000.0

    r = _run_cli(env, "calc", "dividend-plan", "--capital", "500000",
                 "--ticker", "CRDB")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["latest_dps"] == 90.0

    r = _run_cli(env, "calc", "scenarios", "--capital", "1000000",
                 "--months", "12", "--mmf", "8", "--bond", "10", "--equity", "15")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["equity"]["end_value_tzs"] == 1150000.0

    r = _run_cli(env, "dashboard")
    assert r.returncode == 0, r.stderr
    assert f"Dashboard written to {dashboard}" in r.stdout
    html = dashboard.read_text()
    assert "<title>DSE Tracker</title>" in html
    assert "SokoPulse" in html
    assert "CRDB" in html and "Price / earnings" in html and "Return on equity" in html

    manifest_path = tmp_path / "manifest.json"
    r = subprocess.run(
        [sys.executable, "deploy/make_manifest.py", str(db_path), str(manifest_path)],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, r.stderr
    manifest = json.loads(manifest_path.read_text())
    assert manifest["latest_price_date"] == "2026-12-28"
    assert manifest["price_ticker_count"] == 12
    assert manifest["sqlite_integrity"] == "ok"
    assert manifest["fundamentals_count"] == 1
    assert manifest["dividends_count"] == 1

    if prod_db.exists():
        assert prod_db.read_bytes() == prod_before


def test_import_report_refuses_partial_and_reports_errors(tmp_path):
    env = _env(tmp_path)
    db_path = Path(env["SOKOPULSE_DB_PATH"])
    assert _run_cli(env, "init").returncode == 0
    small_csv = tmp_path / "small.csv"
    small_csv.write_text("Ticker,Close,Volume\nCRDB,2820,100\nNMB,1920,200\n")
    r = _run_cli(env, "import-report", "--file", str(small_csv),
                 "--date", "2026-12-28")
    assert r.returncode == 1
    assert "refusing partial import" in r.stderr
    con = sqlite3.connect(db_path)
    assert con.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 0
    con.close()

    r = _run_cli(env, "calc", "share-math", "--ticker", "CRDB",
                 "--shares", "0", "--capital", "1")
    assert r.returncode == 1
    assert "positive whole number" in r.stderr
