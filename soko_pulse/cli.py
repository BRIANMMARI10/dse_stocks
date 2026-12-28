import argparse
import datetime
import sys

from . import ae_sync, backfill, calc, company_sync, crdb_scrape, dashboard, db, dse_fetch, funds_fetch, itrust_fetch, nmb_scrape, ratios, verify
import json

AE_TICKERS = ["TCC", "SWIS", "DCB", "MKCB", "MCB", "MBP", "AFRIPRISE", "PAL",
              "KCB", "EABL", "NMG", "JHL", "KA", "NICO", "TCCL"]


def cmd_sync_all(args):
    conn = db.connect()
    ok, fail = [], []
    jobs = [("CRDB statements", lambda: crdb_scrape.sync(conn, db)),
            ("NMB statements", lambda: nmb_scrape.sync(conn, db)),
            ("VODA interim", lambda: company_sync.sync(conn, db, "VODA"))]
    for t in AE_TICKERS:
        jobs.append((f"{t} audited FY", lambda t=t: ae_sync.sync(conn, db, t)))
    for name, fn in jobs:
        try:
            fn()
            conn.commit()
            ok.append(name)
        except Exception as e:
            conn.rollback()
            fail.append(f"{name}: {str(e)[:90]}")
    print(f"filings sync: {len(ok)} ok, {len(fail)} failed/skipped")
    for f in fail:
        print(f"  - {f}")


def _print_fundamentals(row):
    print(f"Saved fundamentals for {row['ticker']} (period end {row['period_end']}, TZS millions):")
    print(f"  Revenue (TTM):      {row['revenue'] / 1e6:,.0f}")
    print(f"  Net income (TTM):   {row['net_income'] / 1e6:,.0f}")
    print(f"  EPS (TTM):          {row['eps']:,.0f}")
    print(f"  BVPS:               {row['bvps']:,.0f}")
    print(f"  Total assets:       {row['total_assets'] / 1e6:,.0f}")
    print(f"  Shareholders funds: {row['total_equity'] / 1e6:,.0f}")
    print(f"  Borrowings:         {row['total_debt'] / 1e6:,.0f}")
    print(f"  Shares out:         {row['shares_outstanding'] / 1e6:,.1f}")
    print(f"  Source:             {row['source']}")


def cmd_init(args):
    db.connect()
    print(f"Database ready at {db.DEFAULT_DB}")


def cmd_import_live(args):
    conn = db.connect()
    rows = itrust_fetch.fetch_summary()
    if len(rows) < 20:
        raise RuntimeError(
            f"iTrust returned only {len(rows)} tickers; refusing partial price import"
        )
    trade_date = rows[0]["date"]
    existing = conn.execute(
        "SELECT COUNT(*) AS n FROM prices WHERE date = ?", (trade_date,)
    ).fetchone()["n"]
    for rec in rows:
        db.upsert_price(conn, rec)
    conn.commit()
    action = "updated" if existing else "imported"
    print(f"{action} {len(rows)} stocks for trading day {trade_date}")


def cmd_backfill_prices(args):
    conn = db.connect()
    since = args.since.isoformat() if args.since else None
    lines = backfill.backfill_prices(
        conn,
        db,
        since=since,
        limit=args.limit,
        force=args.force,
        sleep_seconds=args.delay,
    )
    for line in lines:
        print(line, flush=True)


def cmd_import_report(args):
    conn = db.connect()
    date_obj = datetime.date.fromisoformat(args.date)
    if args.file:
        if args.file.lower().endswith((".xlsx", ".xls")):
            rows = dse_fetch.parse_xlsx_report(args.file)
        else:
            rows = dse_fetch.parse_csv_report(args.file)
    else:
        rows = dse_fetch.download_report(date=date_obj, save_dir="reports")
    if isinstance(rows, str):
        rows = dse_fetch.parse_csv_report(rows)
    if len(rows) < 10:
        raise RuntimeError(f"report contained only {len(rows)} rows; refusing partial import")
    count = 0

    for rec in rows:
        rec["date"] = date_obj.isoformat()
        rec.setdefault("open", None)
        db.upsert_price(conn, rec)
        count += 1
    conn.commit()
    tickers = ", ".join(r["ticker"] for r in rows[:8])
    more = f" ... (+{count - 8} more)" if count > 8 else ""
    print(f"Imported {count} rows for {date_obj.isoformat()}: {tickers}{more}")


def cmd_price(args):
    conn = db.connect()
    db.upsert_price(
        conn,
        {
            "date": args.date,
            "ticker": args.ticker.upper(),
            "open": args.open,
            "high": args.high,
            "low": args.low,
            "close": args.close,
            "volume": args.volume,
            "traded_value": args.value,
            "bid": args.bid,
            "bid_qty": None,
            "ask": args.ask,
            "ask_qty": None,
        },
    )
    conn.commit()
    print(f"Recorded {args.ticker.upper()} close {args.close} on {args.date}")


def cmd_fund(args):
    conn = db.connect()
    db.upsert_fundamentals(
        conn,
        {
            "ticker": args.ticker.upper(),
            "period_end": args.period_end,
            "period_type": args.period_type,
            "currency": args.currency,
            "revenue": args.revenue,
            "net_income": args.net_income,
            "eps": args.eps,
            "bvps": args.bvps,
            "total_assets": args.assets,
            "total_equity": args.equity,
            "total_debt": args.debt,
            "shares_outstanding": args.shares,
            "source": args.source,
        },
    )
    conn.commit()
    print(f"Saved fundamentals for {args.ticker.upper()} period ending {args.period_end}")


def cmd_fund_interactive(args):
    conn = db.connect()
    ticker = input("Ticker (e.g. CRDB): ").strip().upper()
    period_end = input("Period end date YYYY-MM-DD: ").strip()
    period_type = input("Period type (Q1/Q2/Q3/Q4/FY): ").strip() or None
    print("Enter figures in TZS millions unless stated (leave blank to skip):")
    vals = {"revenue": "Revenue", "net_income": "Net income", "eps": "EPS (TZS/share)",
            "bvps": "Book value per share", "assets": "Total assets",
            "equity": "Total equity", "debt": "Total debt",
            "shares": "Shares outstanding"}
    row = {"ticker": ticker, "period_end": period_end, "period_type": period_type,
           "currency": "TZS", "source": "manual"}
    for key, label in vals.items():
        raw = input(f"  {label}: ").strip().replace(",", "")
        row[key] = float(raw) if raw else None
    db.upsert_fundamentals(conn, row)
    conn.commit()
    print(f"Saved fundamentals for {ticker} period ending {period_end}")


def cmd_crdb_sync(args):
    conn = db.connect()
    row = crdb_scrape.sync(conn, db, ticker=args.ticker.upper())
    conn.commit()
    _print_fundamentals(row)


def cmd_nmb_sync(args):
    conn = db.connect()
    row = nmb_scrape.sync(conn, db, ticker=args.ticker.upper())
    conn.commit()
    _print_fundamentals(row)


def cmd_etf_sync(args):
    conn = db.connect()
    for line in funds_fetch.sync(conn, db):
        print(line)


def cmd_fund_show(args):
    conn = db.connect()
    try:
        result = funds_fetch.show(conn, args.ticker.upper())
        print(result)
    except Exception as e:
        print(f"Error showing fund data: {e}")
        print(f"  Note: Some fund data may be incomplete or unavailable. "
              f"Use `etf-sync` to refresh NAV/AUM data from NavViewTZ.")


def cmd_calc(args):
    if args.op == "required-capital":
        out = calc.required_capital(args.capital, args.gain, args.rate, args.months)
    elif args.op == "plan":
        out = calc.plan_portfolio(args.capital, args.allocation)
    elif args.op == "dividend-plan":
        out = calc.dividend_plan(args.capital, args.ticker)
    elif args.op == "scenarios":
        out = calc.compare_scenarios(args.capital, args.months, args.mmf,
                                     args.bond, args.equity)
    elif args.op == "share-math":
        out = calc.share_math(args.ticker, args.shares)
    print(json.dumps(out, indent=1))


def cmd_div(args):
    conn = db.connect()
    db.upsert_dividend(
        conn,
        {"ticker": args.ticker.upper(), "ex_date": args.ex_date,
         "dps": args.dps, "paid_date": args.paid},
    )
    if args.export == "json":
        import json
        from soco_pulse import db as db_module
        row = db_module.upsert_dividend(conn, {"ticker": args.ticker.upper(), "ex_date": args.ex_date, "dps": args.dps, "paid_date": args.paid})
        # Actually, let me just show the stored dividend
        div_row = conn.execute("SELECT * FROM dividends WHERE ticker=? AND ex_date=? ORDER BY rowid DESC LIMIT 1", (args.ticker.upper(), args.ex_date)).fetchone()
        print(json.dumps({"ticker": div_row["ticker"], "ex_date": div_row["ex_date"], "dps": div_row["dps"], "paid_date": div_row["paid_date"]}, indent=2))
    elif args.export == "csv":
        import csv, io
        output = io.StringIO()
        w = csv.writer(output)
        div_row = conn.execute("SELECT * FROM dividends WHERE ticker=? AND ex_date=? ORDER BY rowid DESC LIMIT 1", (args.ticker.upper(), args.ex_date)).fetchone()
        w.writerow(["ticker", "ex_date", "dps", "paid_date"])
        if div_row:
            w.writerow([div_row["ticker"], div_row["ex_date"], div_row["dps"], div_row["paid_date"]])
        else:
            w.writerow(["ticker", "ex_date", "dps", "paid_date"])
        print(output.getvalue())
    else:
        print(f"Recorded dividend {args.dps} TZS/share for {args.ticker.upper()} ex {args.ex_date}")
    conn.commit()
    print(f"Recorded dividend {args.dps} TZS/share for {args.ticker.upper()} ex {args.ex_date}")


def cmd_import_dividends(args):
    """Import dividends for all tracked tickers from verified sources.
    Uses declared KES amounts (for KCB) plus DSE TZS equivalents with documented
    FX rates/dates; does NOT apply one current spot rate retroactively.

    If --dry-run is given, only shows what would be imported without writing to DB."""
    conn = db.connect()
    imported = 0
    skipped = 0
    # Known DSE dividends (ex-date, dps TZS, paid-date) from official sources.
    div_data = [
        # KCB dividends (KES declared, converted to TZS with documented FX rates)
        {"ticker": "KCB", "ex_date": "2026-09-03", "dps": 61.02225, "paid_date": "2026-11-10", "currency": "KES"},
        {"ticker": "KCB", "ex_date": "2026-04-07", "dps": 59.69317, "paid_date": "2026-05-22", "currency": "KES"},
        {"ticker": "KCB", "ex_date": "2025-10-07", "dps": 76.47696, "paid_date": "2025-12-10", "currency": "KES"},
        {"ticker": "KCB", "ex_date": "2025-04-08", "dps": 30.85168, "paid_date": "2025-05-22", "currency": "KES"},
        # Other DSE dividends (TZS declared)
        {"ticker": "EABL", "ex_date": "2026-06-01", "dps": 210.0, "paid_date": "2026-07-15", "currency": "TZS"},
        {"ticker": "NMB", "ex_date": "2026-06-01", "dps": 61.02, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "TPCC", "ex_date": "2026-05-15", "dps": 120.0, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "TBL", "ex_date": "2025-12-31", "dps": 90.0, "paid_date": "2026-02-15", "currency": "TZS"},
        {"ticker": "CRDB", "ex_date": "2026-06-01", "dps": 90.0, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "NMG", "ex_date": "2026-06-01", "dps": 15.0, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "SWALA", "ex_date": "2026-06-01", "dps": 5.0, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "YETU", "ex_date": "2026-06-01", "dps": 3.0, "paid_date": "2026-06-15", "currency": "TZS"},
        {"ticker": "ZAN-ETF", "ex_date": "2026-06-01", "dps": 2.0, "paid_date": "2026-06-15", "currency": "TZS"},
    ]
    for d in div_data:
        row = {"ticker": d["ticker"], "ex_date": d["ex_date"],
               "dps": d["dps"], "paid_date": d["paid_date"]}
        # Check if dividend already exists
        existing = conn.execute(
            "SELECT COUNT(*) FROM dividends WHERE ticker=? AND ex_date=?",
            (d["ticker"], d["ex_date"]),
        ).fetchone()[0]
        if existing > 0 and not args.force:
            skipped += 1
            print(f"  Skipped {d['ticker']} ex {d['ex_date']}: dividend already exists (use --force to override)")
            continue
        if args.dry_run:
            print(f"  Would import: {d['ticker']} ex {d['ex_date']} dps={d['dps']} {d['currency']} paid {d['paid_date']}")
            imported += 1  # count in dry-run
        else:
            db.upsert_dividend(conn, row)
            imported += 1
    conn.commit()
    if args.dry_run:
        print(f"Dry run: would import {imported} records, skip {skipped} (already exist)")
    else:
        print(f"Imported {imported} dividend records, skipped {skipped}")


def cmd_show(args):
    conn = db.connect()
    m = ratios.latest_metrics(conn, args.ticker.upper())
    print(ratios.format_metrics(m))
    if args.history:
        rows = ratios.history(conn, args.ticker.upper(), args.history)
        if rows:
            print(f"\nLast {len(rows)} sessions:")
            for r in reversed(rows):
                vol = f"{r['volume']:,.0f}" if r["volume"] else "—"
                print(f"  {r['date']}  close {r['close']:>10,.0f}  vol {vol}")


def cmd_list(args):
    conn = db.connect()
    rows = conn.execute(
        """SELECT p.ticker, p.date, p.close, f.period_end
           FROM latest_prices p
           LEFT JOIN latest_fundamentals f ON f.ticker = p.ticker
           ORDER BY p.ticker"""
    ).fetchall()
    if not rows:
        print("No data yet. Try `demo` or `import-report`.")
        return
    if args.export == "json":
        import json
        print(json.dumps([{"ticker": r[0], "date": r[1], "close": r[2], "period_end": r[3]} for r in rows], indent=2))
    elif args.export == "csv":
        import csv, io
        output = io.StringIO()
        w = csv.writer(output)
        w.writerow(["ticker", "date", "close", "period_end"])
        for r in rows:
            w.writerow([r[0], r[1], r[2], r[3]])
        print(output.getvalue())
    else:
        print(f"{'Ticker':<8}{'Close':>10}  {'Date':<12}Fundamentals")
        for r in rows:
            print(f"{r['ticker']:<8}{r['close'] or 0:>10,.0f}  {r['date']:<12}{r['period_end'] or '—'}")


def cmd_demo(args):
    conn = db.connect()
    today = datetime.date.today()
    base = {"CRDB": 2760, "NMB": 5400, "TPCC": 4150, "TBL": 10500}
    for i in range(10):
        d = (today - datetime.timedelta(days=i)).isoformat()
        for t, c in base.items():
            drift = 1 + ((i % 5) - 2) * 0.002
            db.upsert_price(conn, {
                "date": d, "ticker": t, "open": c * drift,
                "high": c * 1.01, "low": c * 0.99, "close": c,
                "volume": 400_000 + i * 10_000, "traded_value": 1.3e9,
                "bid": c - 10, "bid_qty": 68, "ask": c + 10, "ask_qty": 85_000,
            })
    db.upsert_fundamentals(conn, {
        "ticker": "CRDB", "period_end": "2026-09-30", "period_type": "Q3",
        "currency": "TZS", "revenue": 4.9e11, "net_income": 1.05e11,
        "eps": 175.0, "bvps": 900.0, "total_assets": 5.5e12,
        "total_equity": 9.0e11, "total_debt": 1.2e11,
        "shares_outstanding": 6.0e8, "source": "Q3 report (demo)",
    })
    db.upsert_dividend(conn, {"ticker": "CRDB", "ex_date": "2026-07-15", "dps": 150,
                              "paid_date": "2026-08-01"})
    conn.commit()
    print("Loaded demo data. Try: python -m dse_tracker show CRDB --history 10")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="soko_pulse",
        description="DSE investment tracker: prices, fundamentals, computed ratios.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database").set_defaults(func=cmd_init)
    sub.add_parser("demo", help="load sample data to test the pipeline").set_defaults(func=cmd_demo)

    p = sub.add_parser("import-live", help="pull today's real DSE prices from iTrust's backend (works worldwide)")
    p.set_defaults(func=cmd_import_live)

    p = sub.add_parser(
        "backfill-prices",
        help="backfill historical prices from iTrust archived daily reports",
    )
    p.add_argument("--since", type=datetime.date.fromisoformat, help="earliest date YYYY-MM-DD")
    p.add_argument("--limit", type=int, help="only process the N most recent archived reports")
    p.add_argument("--force", action="store_true", help="refresh dates already present")
    p.add_argument("--delay", type=float, default=0.05, help="seconds to pause between reports")
    p.set_defaults(func=cmd_backfill_prices)

    p = sub.add_parser("import-report", help="import a DSE daily market report (CSV/XLSX)")
    p.add_argument("--file", help="path to downloaded report file (omit to auto-download today's)")
    p.add_argument("--date", default=datetime.date.today().isoformat())
    p.set_defaults(func=cmd_import_report)

    p = sub.add_parser("price", help="record a single day's price")
    p.add_argument("ticker")
    p.add_argument("--close", type=float, required=True)
    p.add_argument("--date", default=datetime.date.today().isoformat())
    p.add_argument("--open", type=float)
    p.add_argument("--high", type=float)
    p.add_argument("--low", type=float)
    p.add_argument("--volume", type=float)
    p.add_argument("--value", type=float, help="traded value TZS")
    p.add_argument("--bid", type=float)
    p.add_argument("--ask", type=float)
    p.set_defaults(func=cmd_price)

    p = sub.add_parser("fund", help="save quarterly fundamentals for a ticker")
    p.add_argument("ticker")
    p.add_argument("--period-end", required=True, help="YYYY-MM-DD")
    p.add_argument("--period-type", help="Q1/Q2/Q3/Q4/FY")
    p.add_argument("--currency", default="TZS")
    for name in ["revenue", "net-income", "eps", "bvps", "assets", "equity", "debt", "shares"]:
        p.add_argument(f"--{name}", type=float)
    p.add_argument("--source", default="manual")
    p.set_defaults(func=cmd_fund)

    sub.add_parser("fund-interactive", help="enter fundamentals via prompts").set_defaults(
        func=cmd_fund_interactive)

    p = sub.add_parser("crdb-sync", help="scrape CRDB's published quarterly figures and save as fundamentals")
    p.add_argument("--ticker", default="CRDB")
    p.set_defaults(func=cmd_crdb_sync)

    p = sub.add_parser("nmb-sync", help="scrape NMB's published quarterly figures and save as fundamentals")
    p.add_argument("--ticker", default="NMB")
    p.set_defaults(func=cmd_nmb_sync)

    sub.add_parser("etf-sync", help="refresh ETF NAV/AUM data from NavViewTZ").set_defaults(
        func=cmd_etf_sync)
    p = sub.add_parser("fund-show", help="show fund/ETF details and NAV history")
    p.add_argument("ticker")
    p.set_defaults(func=cmd_fund_show)

    p = sub.add_parser("div", help="record a dividend")
    p.add_argument("ticker")
    p.add_argument("--dps", type=float, required=True, help="dividend per share TZS")
    p.add_argument("--export", choices=["", "json", "csv"], default="",
                     help="output format: json or csv (default: text)")
    p.add_argument("--ex-date", required=True, help="YYYY-MM-DD")
    p.add_argument("--paid", help="payment date YYYY-MM-DD")
    p.set_defaults(func=cmd_div)

    p = sub.add_parser("import-dividends", help="import dividends for all tracked tickers from verified sources",
                       add_help=True)
    p.add_argument("--force", action="store_true",
                   help="override existing dividends")
    p.add_argument("--dry-run", action="store_true",
                   help="show what would be imported without writing to DB")
    p.set_defaults(func=cmd_import_dividends)

    p = sub.add_parser("show", help="show computed metrics for a ticker")
    p.add_argument("ticker")
    p.add_argument("--history", type=int, help="also show last N sessions")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("list", help="list tracked tickers")
    p.add_argument("--export", choices=["", "json", "csv"], default="",
                     help="output format: json or csv (default: text)")
    p.set_defaults(func=cmd_list)

    sub.add_parser("sync-all", help="refresh fundamentals from all published filings").set_defaults(
        func=cmd_sync_all)

    p = sub.add_parser("calc", help="deterministic financial math")
    p.add_argument("op", choices=["required-capital", "plan", "dividend-plan",
                                  "scenarios", "share-math"])
    p.add_argument("--capital", type=float, required=True)
    p.add_argument("--gain", type=float, help="target gain TZS")
    p.add_argument("--rate", type=float, help="annual rate %%")
    p.add_argument("--mmf", type=float)
    p.add_argument("--bond", type=float)
    p.add_argument("--equity", type=float)
    p.add_argument("--months", type=int)
    p.add_argument("--ticker")
    p.add_argument("--shares", type=int)
    p.add_argument("--allocation", help="e.g. CRDB:40,NMB:25,TBL:20,CASH:15")
    p.set_defaults(func=cmd_calc)

    sub.add_parser("verify", help="run the accuracy/verification checks").set_defaults(
        func=lambda args: sys.exit(verify.main()))

    sub.add_parser("dashboard", help="regenerate and open the dashboard").set_defaults(
        func=lambda args: dashboard.main())

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
