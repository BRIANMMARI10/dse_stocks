import argparse
import datetime
import json
import os

import os

from . import db, llm_extract as L
from .bank_statements import REPORTS_DIR

REPORTS = {
    "CRDB": [
        (os.path.join(REPORTS_DIR, "Financial_Statements_Q3_2026_ENGLISH.pdf"), "Q3 2026 condensed"),
    ],
    "NMB": [
        (os.path.join(REPORTS_DIR, "nmb_2026-q2-financial-statement.pdf"), "Q2 2026 condensed"),
    ],
    "VODA": [
        (os.path.join(REPORTS_DIR, "voda_h1_2026.pdf"), "H1 to Sep 2026"),
    ],
    "TBL": [
        (os.path.join(REPORTS_DIR, "tbl_q3_2026.pdf"), "Q3 2026"),
    ],
    "TPCC": [
        (os.path.join(REPORTS_DIR, "tpcc_fy2025_ar.pdf"), "FY2025 annual report"),
    ],
}

FIELDS = ["revenue", "net_income", "eps", "total_equity", "total_assets", "total_debt"]

# For tickers whose DB row is a TTM derivative, derive the expected RAW statement-period
# figures: expected = TTM - FY + prior-year same-period. Values are the verified constants
# from the audited statements (TZS millions).
BASIS = {
    "CRDB": {"fy": {"revenue": 2_629_297, "net_income": 728_566},
             "prev_cum": {"revenue": 1_915_581, "net_income": 520_464},
             "fy_eps": 279, "prev_eps": 199},
    "NMB": {"fy": {"revenue": 2_182_793, "net_income": 760_064},
            "prev_cum": {"revenue": 1_044_220, "net_income": 358_578},
            "skip_eps": True},
    "VODA": {"fy": {"revenue": 1_879_200, "net_income": 107_100},
             "prev_cum": {"revenue": 905_333, "net_income": 41_662},
             "fy_eps": 47.75, "prev_eps": 18.56},
}


def _stored(conn, ticker, period_end):
    return conn.execute(
        "SELECT * FROM fundamentals WHERE ticker=? AND period_end=?",
        (ticker, period_end),
    ).fetchone()


def audit_one(conn, ticker, pdf_path, label, anchor=None, quiet=False):
    data = L.extract(pdf_path, ticker=ticker, anchor=anchor)
    if "error" in data:
        return {"ticker": ticker, "status": "no-statements", "detail": data["error"]}
    n = L.normalize(data)
    period_end = n["period_end"]
    stored = _stored(conn, ticker, period_end) if period_end else None
    issues = L.validate(n)
    diffs = []
    basis = BASIS.get(ticker)
    expected = {}
    if stored:
        expected = {f: stored[f] for f in FIELDS}
        if basis:
            for f in ("revenue", "net_income"):
                if stored[f] is not None:
                    expected[f] = (stored[f] - basis["fy"][f] * 1e6
                                   + basis["prev_cum"][f] * 1e6)
            if "fy_eps" not in basis:
                expected.pop("eps", None)
            elif stored["eps"] is not None:
                expected["eps"] = (stored["eps"] - basis["fy_eps"]
                                   + basis["prev_eps"])
        for f in FIELDS:
            if expected.get(f) is None or n.get(f) is None:
                continue
            ai_v = n[f]
            rel = abs(ai_v - expected[f]) / max(abs(expected[f]), 1.0)
            if rel > 0.02:
                ratio = ai_v / expected[f] if expected[f] else 0
                if 900 < ratio < 1100 or 0.0009 < ratio < 0.0011:
                    diffs.append(f"{f}: SCALE AMBIGUITY - digits match exactly but AI chose "
                                 f"wrong unit declaration ({ai_v:,.0f} vs {expected[f]:,.0f})")
                else:
                    diffs.append(f"{f}: AI {ai_v:,.0f} vs expected {expected[f]:,.0f} ({rel * 100:.1f}% off)")
    return {
        "ticker": ticker,
        "pdf": label,
        "period": period_end,
        "status": "match" if stored and not diffs else
                  ("flagged" if stored else "new-period"),
        "diffs": diffs,
        "validation": issues,
        "extracted": {f: n.get(f) for f in FIELDS},
        "eps": n["eps"],
        "shares": n["shares_outstanding"],
        "period_type": n["period_type"],
    }


def cmd_audit(args):
    conn = db.connect()
    results = []
    for ticker, pdfs in REPORTS.items():
        for path, label in pdfs:
            if not os.path.exists(path):
                print(f"SKIP {ticker}: {path} missing")
                continue
            try:
                r = audit_one(conn, ticker, path, label)
            except Exception as e:
                r = {"ticker": ticker, "pdf": label, "status": "error", "detail": str(e)}
            results.append(r)
            status = r["status"]
            mark = "OK " if status == "match" else ("!!" if status in ("flagged", "error") else "??")
            print(f"[{mark}] {ticker:<9} {label:<22} -> {status}")
            for d in r.get("diffs", []):
                print(f"       {d}")
            for v in r.get("validation", []):
                print(f"       check: {v}")
            if r.get("detail"):
                print(f"       {r['detail'][:200]}")
            if r.get("eps") is not None and r["status"] == "match":
                print(f"       AI eps {r['eps']:,.2f} ({r.get('period_type')}) agrees")
    agrees = sum(1 for r in results if r["status"] == "match")
    print(f"\n{agrees}/{len(results)} extractions agree with verified DB values")


def cmd_sync(args):
    conn = db.connect()
    path = args.pdf
    r = audit_one(conn, args.ticker.upper(), path, os.path.basename(path), quiet=True)
    if r["status"] == "flagged":
        print("MISMATCH with existing stored data - NOT overwriting:")
        for d in r["diffs"]:
            print(" ", d)
        print("Inspect the PDF manually or delete the old row first.")
        return
    n = L.normalize(L.extract(path, ticker=args.ticker.upper()))
    issues = L.validate(n)
    if issues and not args.force:
        print("Validation issues - refusing to save (use --force to override):")
        for i in issues:
            print(" ", i)
        return
    row = L.save(conn, db, n, args.ticker.upper(), os.path.basename(path))
    conn.commit()
    print(f"Saved {row['ticker']} {row['period_end']}: eps {row['eps']}, "
          f"NI {row['net_income'] / 1e9 if row['net_income'] else 0:,.1f}B")


def main(argv=None):
    p = argparse.ArgumentParser(prog="dse_tracker.ai", description="AI-powered extraction")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("audit", help="cross-check AI extraction vs verified DB values").set_defaults(
        func=cmd_audit)
    s = sub.add_parser("sync", help="extract a PDF and save fundamentals")
    s.add_argument("ticker")
    s.add_argument("--pdf", required=True)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_sync)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
