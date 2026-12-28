import sqlite3
import os

BASE_DB = os.path.join(os.path.dirname(__file__), "..", "data", "dse.db")
DEFAULT_DB = os.environ.get("SOKOPULSE_DB_PATH") or BASE_DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    date          TEXT NOT NULL,
    ticker        TEXT NOT NULL,
    open          REAL,
    high          REAL,
    low           REAL,
    close         REAL,
    volume        REAL,
    traded_value  REAL,
    bid           REAL,
    bid_qty       REAL,
    ask           REAL,
    ask_qty       REAL,
    PRIMARY KEY (date, ticker)
);

CREATE TABLE IF NOT EXISTS fundamentals (
    ticker             TEXT NOT NULL,
    period_end         TEXT NOT NULL,
    period_type        TEXT,
    currency           TEXT DEFAULT 'TZS',
    revenue            REAL,
    net_income         REAL,
    eps                REAL,
    bvps               REAL,
    total_assets       REAL,
    total_equity       REAL,
    total_debt         REAL,
    shares_outstanding REAL,
    source             TEXT,
    entered_at         TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (ticker, period_end)
);

CREATE TABLE IF NOT EXISTS dividends (
    ticker    TEXT NOT NULL,
    ex_date   TEXT NOT NULL,
    dps       REAL NOT NULL,
    paid_date TEXT,
    PRIMARY KEY (ticker, ex_date)
);

CREATE VIEW IF NOT EXISTS latest_prices AS
SELECT p.* FROM prices p
JOIN (SELECT ticker, MAX(date) AS d FROM prices GROUP BY ticker) m
  ON p.ticker = m.ticker AND p.date = m.d;

CREATE VIEW IF NOT EXISTS latest_fundamentals AS
SELECT f.* FROM fundamentals f
JOIN (SELECT ticker, MAX(period_end) AS d FROM fundamentals GROUP BY ticker) m
  ON f.ticker = m.ticker AND f.period_end = m.d;

CREATE TABLE IF NOT EXISTS funds (
    ticker         TEXT PRIMARY KEY,
    fund_name      TEXT,
    manager        TEXT,
    fund_type      TEXT DEFAULT 'ETF',
    benchmark      TEXT,
    inception_date TEXT,
    listing_date   TEXT,
    mgmt_fee_pct   REAL,
    min_investment REAL,
    notes          TEXT
);

CREATE TABLE IF NOT EXISTS fund_nav (
    ticker               TEXT NOT NULL,
    date                 TEXT NOT NULL,
    nav_per_unit         REAL,
    dse_close            REAL,
    premium_discount_pct REAL,
    aum                  REAL,
    units_outstanding    REAL,
    ret_1y_pct           REAL,
    source               TEXT,
    PRIMARY KEY (ticker, date)
);

CREATE VIEW IF NOT EXISTS latest_fund_nav AS
SELECT n.* FROM fund_nav n
JOIN (SELECT ticker, MAX(date) AS d FROM fund_nav GROUP BY ticker) m
  ON n.ticker = m.ticker AND n.date = m.d;
"""


def connect(path: Optional[str] = None, readonly: bool = False) -> "sqlite3.Connection":
    path = path or os.environ.get("SOKOPULSE_DB_PATH") or DEFAULT_DB
    if readonly:
        uri = f"file:{os.path.abspath(path)}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    if not readonly:
        conn.executescript(SCHEMA)
        try:
            conn.execute("ALTER TABLE fund_nav ADD COLUMN ret_1y_pct REAL")
        except sqlite3.OperationalError:
            pass
    return conn


PRICE_FIELDS = (
    "date", "ticker", "open", "high", "low", "close", "volume",
    "traded_value", "bid", "bid_qty", "ask", "ask_qty",
)


def upsert_price(conn, row: dict):
    params = {k: row.get(k) for k in PRICE_FIELDS}
    conn.execute(
        """INSERT INTO prices (date, ticker, open, high, low, close, volume,
                               traded_value, bid, bid_qty, ask, ask_qty)
           VALUES (:date, :ticker, :open, :high, :low, :close, :volume,
                   :traded_value, :bid, :bid_qty, :ask, :ask_qty)
           ON CONFLICT(date, ticker) DO UPDATE SET
               open=COALESCE(excluded.open, prices.open),
               high=COALESCE(excluded.high, prices.high),
               low=COALESCE(excluded.low, prices.low),
               close=COALESCE(excluded.close, prices.close),
               volume=COALESCE(excluded.volume, prices.volume),
               traded_value=COALESCE(excluded.traded_value, prices.traded_value),
               bid=COALESCE(excluded.bid, prices.bid),
               bid_qty=COALESCE(excluded.bid_qty, prices.bid_qty),
               ask=COALESCE(excluded.ask, prices.ask),
               ask_qty=COALESCE(excluded.ask_qty, prices.ask_qty)""",
        params,
    )


def upsert_fundamentals(conn, row: dict):
    conn.execute(
        """INSERT INTO fundamentals (ticker, period_end, period_type, currency,
                                     revenue, net_income, eps, bvps, total_assets,
                                     total_equity, total_debt, shares_outstanding, source)
           VALUES (:ticker, :period_end, :period_type, :currency,
                   :revenue, :net_income, :eps, :bvps, :total_assets,
                   :total_equity, :total_debt, :shares_outstanding, :source)
           ON CONFLICT(ticker, period_end) DO UPDATE SET
               period_type=excluded.period_type, currency=excluded.currency,
               revenue=excluded.revenue, net_income=excluded.net_income,
               eps=excluded.eps, bvps=excluded.bvps, total_assets=excluded.total_assets,
               total_equity=excluded.total_equity, total_debt=excluded.total_debt,
               shares_outstanding=excluded.shares_outstanding, source=excluded.source,
               entered_at=datetime('now')""",
        row,
    )


def upsert_dividend(conn, row: dict):
    conn.execute(
        """INSERT INTO dividends (ticker, ex_date, dps, paid_date)
           VALUES (:ticker, :ex_date, :dps, :paid_date)
           ON CONFLICT(ticker, ex_date) DO UPDATE SET
               dps=excluded.dps, paid_date=excluded.paid_date""",
        row,
    )
