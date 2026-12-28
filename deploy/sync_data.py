import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import urllib.request

BASE_URL = os.environ.get(
    "SOKOPULSE_DATA_BASE_URL",
    "https://raw.githubusercontent.com/BRIANMMARI10/dse_stocks/main",
)
DB_PATH = os.environ.get(
    "SOKOPULSE_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "dse.db"),
)
BACKUP_DIR = os.environ.get(
    "SOKOPULSE_BACKUP_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "backups"),
)
REQUIRED_TABLES = {"prices", "fundamentals", "dividends", "funds", "fund_nav"}


def _download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "sokopulse-sync/1"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _sqlite_latest_date(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            raise RuntimeError(f"database is missing tables: {sorted(missing)}")
        row = conn.execute(
            "SELECT MAX(date) AS latest, COUNT(DISTINCT ticker) AS tickers FROM prices"
        ).fetchone()
        if not row[0]:
            raise RuntimeError("database has no price rows")
        if row[1] < 20:
            raise RuntimeError(f"database has only {row[1]} price tickers")
        return row[0], row[1], integrity
    finally:
        conn.close()


def _current_latest_date(path):
    if not os.path.exists(path):
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT MAX(date) FROM prices").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _rotate_backups(path):
    if not os.path.exists(path):
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    backups = sorted(
        entry for entry in os.listdir(BACKUP_DIR) if entry.startswith("dse-") and entry.endswith(".db")
    )
    target = os.path.join(BACKUP_DIR, f"dse-{int(os.path.getmtime(path))}.db")
    os.replace(path, target)
    backups.append(os.path.basename(target))
    for old in backups[:-7]:
        os.unlink(os.path.join(BACKUP_DIR, old))


def main():
    manifest_url = f"{BASE_URL}/data/manifest.json"
    db_url = f"{BASE_URL}/data/dse.db"
    manifest_data = _download(manifest_url)
    manifest = json.loads(manifest_data)
    db_data = _download(db_url)
    actual_hash = _sha256(db_data)
    if actual_hash != manifest["database_sha256"]:
        raise RuntimeError(
            f"database checksum mismatch: expected {manifest['database_sha256']}, got {actual_hash}"
        )
    db_dir = os.path.dirname(os.path.abspath(DB_PATH))
    os.makedirs(db_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".dse-", suffix=".db", dir=db_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(db_data)
        latest_date, ticker_count, integrity = _sqlite_latest_date(temp_path)
        current_latest = _current_latest_date(DB_PATH)
        if current_latest and latest_date < current_latest:
            raise RuntimeError(
                f"refusing rollback: published latest date {latest_date} is older than current {current_latest}"
            )
        _rotate_backups(DB_PATH)
        os.replace(temp_path, DB_PATH)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    print(
        json.dumps(
            {
                "status": "updated",
                "latest_price_date": latest_date,
                "price_tickers": ticker_count,
                "sha256": actual_hash,
                "integrity": integrity,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"sync failed: {exc}", file=sys.stderr)
        raise
