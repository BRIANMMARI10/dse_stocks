import datetime
import hashlib


def days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def add_price(conn, ticker, date="2026-12-28", close=2820.0, **fields):
    row = {
        "date": date,
        "ticker": ticker,
        "open": fields.get("open"),
        "high": fields.get("high"),
        "low": fields.get("low"),
        "close": close,
        "volume": fields.get("volume"),
        "traded_value": fields.get("traded_value"),
        "bid": fields.get("bid"),
        "bid_qty": fields.get("bid_qty"),
        "ask": fields.get("ask"),
        "ask_qty": fields.get("ask_qty"),
    }
    conn.execute(
        """INSERT INTO prices (date, ticker, open, high, low, close, volume,
                               traded_value, bid, bid_qty, ask, ask_qty)
           VALUES (:date, :ticker, :open, :high, :low, :close, :volume,
                   :traded_value, :bid, :bid_qty, :ask, :ask_qty)""",
        row,
    )
    conn.commit()
    return row


def add_fundamentals(conn, ticker="CRDB", **overrides):
    row = {
        "ticker": ticker,
        "period_end": days_ago(30),
        "period_type": "Q3",
        "currency": "TZS",
        "revenue": 3227.598e9,
        "net_income": 880.17e9,
        "eps": 337.05584669,
        "bvps": 1252.98865,
        "total_assets": 27452.24e9,
        "total_equity": 3271.989e9,
        "total_debt": 5835.449e9,
        "shares_outstanding": 2611347670.25,
        "source": "fixture",
    }
    row.update(overrides)
    conn.execute(
        """INSERT OR REPLACE INTO fundamentals
           (ticker, period_end, period_type, currency, revenue, net_income, eps,
            bvps, total_assets, total_equity, total_debt, shares_outstanding, source)
           VALUES (:ticker, :period_end, :period_type, :currency, :revenue,
                   :net_income, :eps, :bvps, :total_assets, :total_equity,
                   :total_debt, :shares_outstanding, :source)""",
        row,
    )
    conn.commit()
    return row


def add_dividend(conn, ticker="CRDB", ex_date=None, dps=90.0, paid_date=None):
    row = {
        "ticker": ticker,
        "ex_date": ex_date or days_ago(60),
        "dps": dps,
        "paid_date": paid_date,
    }
    conn.execute(
        """INSERT INTO dividends (ticker, ex_date, dps, paid_date)
           VALUES (:ticker, :ex_date, :dps, :paid_date)
           ON CONFLICT(ticker, ex_date) DO UPDATE SET
             dps=excluded.dps, paid_date=excluded.paid_date""",
        row,
    )
    conn.commit()
    return row


def seed_basic(conn):
    add_price(conn, "CRDB", date="2026-12-28", close=2820.0,
              high=2970.0, low=2870.0, volume=250779.0,
              traded_value=734742550.0, bid=2810.0, ask=2830.0)
    add_price(conn, "NMB", date="2026-12-28", close=1920.0,
              high=1970.0, low=1880.0, volume=1255042.0,
              traded_value=2335698080.0)
    add_fundamentals(conn, "CRDB")
    add_fundamentals(
        conn, "NMB",
        revenue=2502.249e9,
        net_income=851.336e9,
        eps=170.14129544,
        bvps=686.49819,
        total_assets=19308.337e9,
        total_equity=3435.031e9,
        total_debt=2160.318e9,
        shares_outstanding=5003700000.0,
        period_end=days_ago(30),
    )
    add_dividend(conn, "CRDB", ex_date=days_ago(60), dps=90.0,
                 paid_date=days_ago(45))
    add_dividend(conn, "CRDB", ex_date=days_ago(400), dps=65.0,
                 paid_date=days_ago(380))
    add_dividend(conn, "NMB", ex_date=days_ago(30), dps=61.02,
                 paid_date=days_ago(15))


def add_fund(conn, ticker="IGROWTH", fund_name="iGrowth Fund",
             fund_type="Unit Trust", mgmt_fee_pct=1.6, min_investment=100000.0):
    conn.execute(
        """INSERT OR REPLACE INTO funds
           (ticker, fund_name, manager, fund_type, benchmark, inception_date,
            listing_date, mgmt_fee_pct, min_investment, notes)
           VALUES (?, ?, 'iTrust Finance', ?, 'Mixed benchmark', '2020-01-01',
                   NULL, ?, ?, 'fixture fund')""",
        (ticker, fund_name, fund_type, mgmt_fee_pct, min_investment),
    )
    conn.commit()


def add_fund_nav(conn, ticker="IGROWTH", date="2026-12-24", nav=1000.0,
                 close=None, premium=None, aum=100e9, units=100_000_000.0,
                 ret_1y=12.5):
    conn.execute(
        """INSERT OR REPLACE INTO fund_nav
           (ticker, date, nav_per_unit, dse_close, premium_discount_pct,
            aum, units_outstanding, ret_1y_pct, source)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fixture')""",
        (ticker, date, nav, close, premium, aum, units, ret_1y),
    )
    conn.commit()


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def make_dse_pdf(rows, headers=("Ticker", "Open", "Close", "High", "Low",
                                "Volume", "Turnover")):
    """Build a small grid-line PDF that pymupdf's table finder can detect."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    xs = [20, 100, 170, 240, 310, 380, 450, 550]
    top = 40
    rowh = 20
    for ci, header in enumerate(headers):
        page.insert_text((xs[ci] + 3, top + 14), str(header), fontsize=7)
    for ri, row in enumerate(rows):
        y = top + rowh * (ri + 1)
        for ci, value in enumerate(row):
            page.insert_text((xs[ci] + 3, y + 14), str(value), fontsize=7)
    for x in xs:
        page.draw_line((x, top), (x, top + rowh * (len(rows) + 1)))
    for r in range(len(rows) + 2):
        y = top + rowh * r
        page.draw_line((xs[0], y), (xs[-1], y))
    return doc.tobytes()


def kcb_csv_rows():
    fy = "2025-12-31"
    def row(concept, value, unit):
        return {"concept": concept, "fiscal_year_end": fy,
                "value": str(value), "unit": unit}
    return [
        row("net_interest_income", 157643000000.0, "KES"),
        row("non_interest_income", 51457000000.0, "KES"),
        row("profit_for_year", 68351000000.0, "KES"),
        row("eps_basic_diluted", 20.8, "KES/share"),
        row("weighted_average_shares", 3213000000.0, "shares"),
        row("total_assets", 2147206000000.0, "KES"),
        row("total_equity", 340555000000.0, "KES"),
        row("interest_bearing_borrowings", 100000000000.0, "KES"),
    ]


def mcp_client_env(db_path):
    import os
    env = os.environ.copy()
    env["SOKOPULSE_DB_PATH"] = str(db_path)
    return env
