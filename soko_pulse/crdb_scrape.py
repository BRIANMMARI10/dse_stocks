import re

from . import bank_statements as B

TICKER = "CRDB"
REPORTS_URL = "https://crdbbank.co.tz/en/investor-relations/reports?type=financial_reports"
QUARTER_ENDS = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}


def list_report_pdfs():
    html = B.fetch(REPORTS_URL).decode("utf-8", errors="replace")
    urls = [
        m for m in re.findall(r'href="(https://crdbbank\.co\.tz/storage/[^"]*\.pdf[^"]*)"', html)
    ]
    quarterly, audited = [], []
    for url in urls:
        name = re.sub(r"%20", " ", url.rsplit("/", 1)[-1]).split("?")[0]
        if re.search(r"audit", name, re.I):
            y = re.search(r"20(\d\d)", name)
            audited.append((int(y.group(1)) if y else 0, name, url))
        else:
            m = re.search(r"Q([1-4]).{0,60}?20(\d\d)", name, re.I)
            if m:
                quarterly.append((int(m.group(2)) * 10 + int(m.group(1)), name, url))
    quarterly.sort()
    audited.sort()
    return quarterly, audited


def sync(conn, db_module, ticker=TICKER):
    quarterly, audited = list_report_pdfs()
    fy_pnl = fy_bs = None
    fy_source = fy_year = None
    if audited:
        fy_source = audited[-1][1]
        fy_pnl, fy_bs = B.parse_condensed(B.download(audited[-1][2], B.REPORTS_DIR))
        fy_year = audited[-1][0] + 2000

    q_pnl = q_bs = None
    q_name = q_url = None
    q_num = None
    for num, name, url in reversed(quarterly):
        try:
            cand_pnl, cand_bs = B.parse_condensed(B.download(url, B.REPORTS_DIR))
        except ValueError:
            continue
        cy = 2000 + num // 10
        cq = num % 10
        if cand_bs["total_assets"][0] < 1e6 or cand_pnl["eps"][0] <= 0:
            continue
        if cy <= (fy_year or 0) or cq == 4:
            continue
        q_pnl, q_bs, q_name, q_url, q_num = cand_pnl, cand_bs, name, url, num
        break
    if q_pnl is None:
        raise RuntimeError("No parsable CRDB quarterly statement found.")
    q_year = 2000 + q_num // 10
    q_quarter = q_num % 10

    row = B.ttm_fundamentals(q_pnl, q_bs, fy_pnl, fy_bs, q_quarter=q_quarter)
    row.update({
        "ticker": ticker,
        "period_end": f"{q_year}-{QUARTER_ENDS[str(q_quarter)]}",
        "period_type": f"Q{q_quarter}",
        "currency": "TZS",
        "source": f"{q_name} + {fy_source}" if fy_source else q_name,
    })
    db_module.upsert_fundamentals(conn, row)
    return row
