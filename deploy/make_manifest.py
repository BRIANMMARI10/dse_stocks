import datetime
import hashlib
import json
import os
import sqlite3
import sys


def main():
    db_path = sys.argv[1] if len(sys.argv) > 1 else "data/dse.db"
    manifest_path = sys.argv[2] if len(sys.argv) > 2 else "data/manifest.json"
    with open(db_path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    conn = sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {integrity}")
    latest_price = conn.execute("SELECT MAX(date) AS d FROM prices").fetchone()["d"]
    price_tickers = conn.execute(
        "SELECT COUNT(DISTINCT ticker) AS n FROM prices"
    ).fetchone()["n"]
    manifest = {
        "schema_version": 1,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "database_sha256": digest,
        "sqlite_integrity": integrity,
        "latest_price_date": latest_price,
        "price_ticker_count": price_tickers,
        "price_row_count": conn.execute("SELECT COUNT(*) AS n FROM prices").fetchone()["n"],
        "fundamentals_count": conn.execute("SELECT COUNT(*) AS n FROM fundamentals").fetchone()["n"],
        "dividends_count": conn.execute("SELECT COUNT(*) AS n FROM dividends").fetchone()["n"],
        "funds_count": conn.execute("SELECT COUNT(*) AS n FROM funds").fetchone()["n"],
        "fund_nav_count": conn.execute("SELECT COUNT(*) AS n FROM fund_nav").fetchone()["n"],
    }
    conn.close()
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
