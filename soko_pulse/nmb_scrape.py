import os
import re

from . import bank_statements as B

TICKER = "NMB"
QUARTERLY_INDEX = (
    "https://www.nmbbank.co.tz/investor-relations-nmb/"
    "financial-and-regulatory-reports/quarterly-reports"
)
FY_INDEX = (
    "https://www.nmbbank.co.tz/investor-relations-nmb/"
    "financial-and-regulatory-reports/financial-reports"
)
QUARTER_ENDS = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}


def _download_links(html):
    links = re.findall(r'download=(\d+):([a-z0-9-]+)', html)
    return [(int(doc_id), slug) for doc_id, slug in links]


def list_report_pdfs():
    q_html = B.fetch(QUARTERLY_INDEX).decode("utf-8", errors="replace")
    base = QUARTERLY_INDEX.rsplit("/", 1)[0]
    quarterly = []
    for m in re.findall(r'href="([^"]*quarterly-reports/category/[^"]*)"', q_html):
        url = m if m.startswith("http") else "https://www.nmbbank.co.tz" + m
        cat_html = B.fetch(url).decode("utf-8", errors="replace")
        for doc_id, slug in _download_links(cat_html):
            qm = re.search(r"(20\d\d)-q([1-4])-financial", slug)
            if qm:
                url_d = f"{url}?download={doc_id}:{slug}"
                quarterly.append((int(qm.group(1)) * 10 + int(qm.group(2)), slug, url_d))
    fy_html = B.fetch(FY_INDEX).decode("utf-8", errors="replace")
    audited = []
    for doc_id, slug in _download_links(fy_html):
        ym = re.search(r"31s?t?-dec-(20\d\d)", slug)
        if ym:
            url_d = f"{FY_INDEX}?download={doc_id}:{slug}"
            audited.append((int(ym.group(1)), slug, url_d))
    quarterly.sort()
    audited.sort()
    return quarterly, audited


def sync(conn, db_module, ticker=TICKER):
    quarterly, audited = list_report_pdfs()
    fy_pnl = fy_bs = None
    fy_source = fy_year = None
    for _, slug, url in reversed(audited):
        try:
            fy_pnl, fy_bs = B.parse_condensed(B.download(url, B.REPORTS_DIR, dest=os.path.join(B.REPORTS_DIR, f"nmb_{slug}.pdf")))
            fy_source = slug
            fy_year = int(re.search(r"dec-(20\d\d)", slug).group(1))
            break
        except ValueError:
            continue

    q_pnl = q_bs = None
    q_used = None
    q_year = q_quarter = None
    for _, slug, url in reversed(quarterly):
        qm = re.search(r"(20\d\d)-q([1-4])", slug)
        try:
            cand_pnl, cand_bs = B.parse_condensed(B.download(url, B.REPORTS_DIR, dest=os.path.join(B.REPORTS_DIR, f"nmb_{slug}.pdf")))
        except ValueError:
            continue
        cy, cq = int(qm.group(1)), int(qm.group(2))
        if cand_bs["total_assets"][0] < 1e6 or cand_pnl["eps"][0] <= 0:
            continue
        if cy <= (fy_year or 0) or (fy_pnl is None and cq == 4):
            continue
        q_pnl, q_bs, q_used, q_year, q_quarter = cand_pnl, cand_bs, slug, cy, cq
        break
    if q_pnl is None:
        raise RuntimeError("No parsable NMB quarterly statement found.")

    row = B.ttm_fundamentals(q_pnl, q_bs, fy_pnl, fy_bs, q_quarter=q_quarter,
                             split={"ratio": 10, "effective": "2026-08-24"})
    row.update({
        "ticker": ticker,
        "period_end": f"{q_year}-{QUARTER_ENDS[str(q_quarter)]}",
        "period_type": f"Q{q_quarter}",
        "currency": "TZS",
        "source": f"{q_used} + {fy_source}" if fy_source else q_used,
    })
    db_module.upsert_fundamentals(conn, row)
    return row
