import os
import re

from . import bank_statements as B

REPORTS_DIR = B.REPORTS_DIR


def _tokens_to_numbers(text, cap):
    out = []
    cur = None
    for raw in text.split():
        tok = re.sub(r"[^\d.]", "", raw)
        if not tok or tok.count(".") > 1 or tok == ".":
            cur = None
            continue
        if re.fullmatch(r"\d{3}", tok) and cur is not None and "." not in str(cur) and cur * 1000 + int(tok) < cap:
            cur = cur * 1000 + int(tok)
        else:
            if cur is not None:
                out.append(float(cur))
            cur = float(tok) if "." in tok else int(tok)
    if cur is not None:
        out.append(float(cur))
    return out


def _parse(pdf_path, patterns, sum_first_n=None, min_value=None):
    from pypdf import PdfReader

    reader = PdfReader(pdf_path)
    found = {k: [] for k in patterns}
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            for field, pattern in patterns.items():
                if sum_first_n and field in sum_first_n and len(found[field]) >= sum_first_n[field]:
                    continue
                m = re.search(pattern, line, re.IGNORECASE)
                if not m:
                    continue
                cap = max((min_value or {}).get(field, 1) * 1000, 10_000)
                nums = _tokens_to_numbers(line[m.end():], cap)
                if not (min_value or {}).get(field):
                    continue
                nums = [n for n in nums if n >= min_value[field]]
                if nums:
                    found[field].append(nums)
    out = {}
    for field, matches in found.items():
        if not matches:
            raise ValueError(f"{pdf_path}: could not extract '{field}'")
        if sum_first_n and field in sum_first_n:
            out[field] = sum(m[0] for m in matches[: sum_first_n[field]])
        else:
            out[field] = matches[0]
    return out


def compute_ttm(fy, q_cur, q_prev):
    return {k: fy[k] + q_cur[k] - q_prev[k] for k in ("revenue", "net_income")}


COMPANIES = {
    "TBL": {
        "currency": "TZS",
        "shares": 295.7e6,
        "fy_constants": {
            "period_end": "2025-12-31",
            "revenue": 1_657_831.0,
            "net_income": 203_695.0,
            "equity": 664_879.0,
            "total_assets": 1_162_812.0,
            "debt": 15_051.0,
            "source": "TBL 2025 Annual Report (audited, attributable PAT)",
        },
        "note": "FY2025 basis; TTM pending Q1-2026 release. Debt = lease liabilities.",
    },
    "VODA": {
        "currency": "TZS",
        "shares": 2_240e6,
        "interim_pdf": "voda_h1_2026.pdf",
        "labels": {
            "revenue": r"^\s*Revenue\s",
            "net_income": r"^\s*Profit for the period\s",
            "eps": r"[Ee]arnings per share",
            "equity": r"^\s*Total equity(?!\s+and liabilities)\s",
            "total_assets": r"^\s*Total assets\s",
            "borrowings": r"^\s*Lease liabilities\s",
        },
        "sum_first_n": {"borrowings": 2},
        "min_value": {
            "revenue": 100_000, "net_income": 10_000, "eps": 5.0,
            "equity": 100_000, "total_assets": 100_000, "borrowings": 10_000,
        },
        "fy": {"period_end": "2026-03-31", "revenue": 1_879_200.0, "net_income": 107_100.0},
        "interim_period": {"end": "2026-09-30", "prev_end": "2025-09-30", "type": "H1"},
        "note": "TTM = FY to Mar-2026 (audited) + 6M to Sep-2026 - 6M to Sep-2025; debt = lease liabilities (current + non-current)",
    },
}


def sync(conn, db_module, ticker):
    cfg = COMPANIES[ticker]
    if "fy_constants" in cfg:
        fy = cfg["fy_constants"]
        shares = cfg["shares"]
        row = {
            "ticker": ticker,
            "period_end": fy["period_end"],
            "period_type": "FY",
            "currency": cfg["currency"],
            "revenue": fy["revenue"] * 1e6,
            "net_income": fy["net_income"] * 1e6,
            "eps": fy["net_income"] * 1e6 / shares,
            "bvps": fy["equity"] * 1e6 / shares,
            "total_assets": fy["total_assets"] * 1e6,
            "total_equity": fy["equity"] * 1e6,
            "total_debt": fy["debt"] * 1e6,
            "shares_outstanding": shares,
            "source": fy["source"],
        }
        db_module.upsert_fundamentals(conn, row)
        row["note"] = cfg.get("note", "")
        return row
    path = os.path.join(REPORTS_DIR, cfg["interim_pdf"])
    if not os.path.exists(path):
        raise RuntimeError(f"{cfg['interim_pdf']} not found in reports dir")
    vals = _parse(path, cfg["labels"], cfg.get("sum_first_n"), cfg.get("min_value"))
    q_cur = {k: vals[k][0] for k in ("revenue", "net_income")}
    q_prev = {k: vals[k][1] for k in ("revenue", "net_income")}
    ttm = compute_ttm(cfg["fy"], q_cur, q_prev)
    shares = cfg["shares"]
    row = {
        "ticker": ticker,
        "period_end": cfg["interim_period"]["end"],
        "period_type": cfg["interim_period"]["type"],
        "currency": cfg["currency"],
        "revenue": ttm["revenue"] * 1e6,
        "net_income": ttm["net_income"] * 1e6,
        "eps": ttm["net_income"] * 1e6 / shares,
        "bvps": vals["equity"][0] * 1e6 / shares,
        "total_assets": vals["total_assets"][0] * 1e6,
        "total_equity": vals["equity"][0] * 1e6,
        "total_debt": vals["borrowings"] * 1e6,
        "shares_outstanding": shares,
        "source": f"{cfg['interim_pdf']} + FY to {cfg['fy']['period_end']}",
    }
    db_module.upsert_fundamentals(conn, row)
    row["note"] = cfg.get("note", "")
    return row
