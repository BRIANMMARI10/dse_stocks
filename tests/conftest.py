import sys
from pathlib import Path

import pytest

from soko_pulse import db

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture
def isolated_db_path(tmp_path, monkeypatch):
    path = tmp_path / "dse.db"
    monkeypatch.setenv("SOKOPULSE_DB_PATH", str(path))
    return path


@pytest.fixture
def conn(isolated_db_path):
    c = db.connect()
    yield c
    c.close()
