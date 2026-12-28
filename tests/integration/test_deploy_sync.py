import functools
import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from soko_pulse import db
from tests.support import add_dividend, add_fund, add_fund_nav, add_fundamentals, sha256

REPO_ROOT = Path(__file__).resolve().parents[2]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def _serve(directory):
    handler = functools.partial(QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _run(script, *args, env=None, cwd=REPO_ROOT):
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / script), *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, timeout=60,
    )


def _create_db(path, latest_date="2026-12-28", tickers=20, extras=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(str(path))
    for i in range(tickers):
        conn.execute(
            "INSERT OR REPLACE INTO prices (date, ticker, close) VALUES (?,?,?)",
            (latest_date, f"T{i:02d}", 100.0 + i),
        )
    if extras:
        add_fundamentals(conn, "CRDB")
        add_dividend(conn, "CRDB", ex_date="2026-06-01", dps=90.0)
        add_fund(conn, "IGROWTH")
        add_fund_nav(conn, "IGROWTH")
    conn.commit()
    conn.close()


def _write_manifest(site_root, db_path):
    manifest = site_root / "data" / "manifest.json"
    result = _run("deploy/make_manifest.py", str(db_path), str(manifest))
    assert result.returncode == 0, result.stderr
    return json.loads(manifest.read_text())


class TestMakeManifest:
    def test_manifest_fields_and_hash(self, tmp_path):
        db_path = tmp_path / "data" / "dse.db"
        _create_db(db_path, latest_date="2026-12-28", tickers=20, extras=True)
        manifest_path = tmp_path / "data" / "manifest.json"
        result = _run("deploy/make_manifest.py", str(db_path), str(manifest_path))
        assert result.returncode == 0, result.stderr
        manifest = json.loads(manifest_path.read_text())
        assert manifest == json.loads(result.stdout)
        assert manifest["schema_version"] == 1
        assert manifest["database_sha256"] == sha256(db_path)
        assert manifest["sqlite_integrity"] == "ok"
        assert manifest["latest_price_date"] == "2026-12-28"
        assert manifest["price_ticker_count"] == 20
        assert manifest["price_row_count"] == 20
        assert manifest["fundamentals_count"] == 1
        assert manifest["dividends_count"] == 1
        assert manifest["funds_count"] == 1
        assert manifest["fund_nav_count"] == 1
        assert manifest["generated_at"].endswith("+00:00")


class TestSyncData:
    def _prepare_site(self, tmp_path, latest_date="2026-12-28", tickers=20):
        site = tmp_path / "site"
        published = site / "data" / "dse.db"
        _create_db(published, latest_date=latest_date, tickers=tickers)
        manifest = _write_manifest(site, published)
        return site, published, manifest

    def _env(self, base_url, dest, backup_dir):
        env = os.environ.copy()
        env.update({
            "SOKOPULSE_DATA_BASE_URL": base_url,
            "SOKOPULSE_DB_PATH": str(dest),
            "SOKOPULSE_BACKUP_DIR": str(backup_dir),
        })
        return env

    def test_successful_sync_backs_up_and_replaces_database(self, tmp_path):
        site, published, manifest = self._prepare_site(tmp_path)
        dest = tmp_path / "vm" / "data" / "dse.db"
        _create_db(dest, latest_date="2026-12-27", tickers=20)
        old_hash = sha256(dest)
        backups = tmp_path / "backups"
        server, base_url = _serve(site)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode == 0, result.stderr
        out = json.loads(result.stdout)
        assert out == {
            "status": "updated",
            "latest_price_date": "2026-12-28",
            "price_tickers": 20,
            "sha256": manifest["database_sha256"],
            "integrity": "ok",
        }
        assert sha256(dest) == manifest["database_sha256"]
        backup_files = sorted(p.name for p in backups.iterdir())
        assert len(backup_files) == 1
        assert backup_files[0].startswith("dse-") and backup_files[0].endswith(".db")
        assert sha256(backups / backup_files[0]) == old_hash
        assert not list(dest.parent.glob(".dse-*"))

    def test_checksum_mismatch_leaves_destination_untouched(self, tmp_path):
        site, published, manifest = self._prepare_site(tmp_path)
        manifest["database_sha256"] = "0" * 64
        (site / "data" / "manifest.json").write_text(json.dumps(manifest))
        dest = tmp_path / "vm" / "dse.db"
        _create_db(dest, latest_date="2026-12-27")
        old_hash = sha256(dest)
        backups = tmp_path / "backups"
        server, base_url = _serve(site)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode != 0
        assert "database checksum mismatch" in result.stderr
        assert sha256(dest) == old_hash
        assert not backups.exists() or not list(backups.iterdir())

    def test_rollback_is_refused(self, tmp_path):
        site, published, manifest = self._prepare_site(tmp_path,
                                                       latest_date="2026-12-28")
        dest = tmp_path / "vm" / "dse.db"
        _create_db(dest, latest_date="2027-01-01")
        old_hash = sha256(dest)
        backups = tmp_path / "backups"
        server, base_url = _serve(site)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode != 0
        assert "refusing rollback" in result.stderr
        assert sha256(dest) == old_hash
        assert not backups.exists() or not list(backups.iterdir())

    def test_same_date_published_database_is_accepted(self, tmp_path):
        site, published, manifest = self._prepare_site(tmp_path,
                                                       latest_date="2026-12-28")
        dest = tmp_path / "vm" / "dse.db"
        _create_db(dest, latest_date="2026-12-28")
        backups = tmp_path / "backups"
        server, base_url = _serve(site)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode == 0, result.stderr
        assert sha256(dest) == manifest["database_sha256"]

    def test_published_database_validation_failures(self, tmp_path):
        # Fewer than 20 tickers is rejected.
        site = tmp_path / "site"
        published = site / "data" / "dse.db"
        _create_db(published, tickers=10)
        _write_manifest(site, published)
        dest = tmp_path / "vm" / "dse.db"
        _create_db(dest, latest_date="2026-12-27")
        old_hash = sha256(dest)
        backups = tmp_path / "backups"
        server, base_url = _serve(site)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode != 0
        assert "only 10 price tickers" in result.stderr
        assert sha256(dest) == old_hash

        # Missing required tables is rejected.
        site2 = tmp_path / "site2"
        published2 = site2 / "data" / "dse.db"
        published2.parent.mkdir(parents=True)
        import sqlite3
        c = sqlite3.connect(published2)
        c.execute("CREATE TABLE prices (date TEXT, ticker TEXT)")
        for i in range(20):
            c.execute("INSERT INTO prices VALUES ('2026-12-28', ?)", (f"T{i:02d}",))
        c.commit()
        c.close()
        manifest2 = {
            "database_sha256": sha256(published2),
        }
        (site2 / "data" / "manifest.json").write_text(json.dumps(manifest2))
        server, base_url = _serve(site2)
        try:
            result = _run("deploy/sync_data.py",
                          env=self._env(base_url, dest, backups))
        finally:
            server.shutdown()
            server.server_close()
        assert result.returncode != 0
        assert "missing tables" in result.stderr
        assert sha256(dest) == old_hash
