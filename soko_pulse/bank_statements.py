import datetime
import os
import re
import urllib.parse
import ssl
import urllib.error
import urllib.request

from pypdf import PdfReader

NUM = r"(\d[\d,]*(?:\.\d+)?)"

REPORTS_DIR = os.path.join(os.path.dirname(__file__), "..", "reports")

PNL_LABELS = {
    "interest_income": r"1\.?\s*Interest income\b",
    "non_interest_income": r"6\.?\s*Non[- ]interest income\b",
    "net_income": r"10\s+Net income\s*\(loss\s*\)?\s*after income tax",
    "eps": r"1[34]\s+Basic earnings per share",
}
BS_LABELS = {
    "total_assets": r"16\s+TOTAL ASSETS",
    "borrowings": r"28\s+Borrowings",
    "paid_up_capital": r"31\s+Paid[- ]up share capital",
    "equity": r"37\s+TOTAL SHAREHOLDERS.{0,3}\s*FUNDS",
}


def fetch(url, timeout=120):
    url = urllib.parse.quote(url, safe=":/?&=%.")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.URLError as exc:
        if (
            not isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError)
            or os.environ.get("SOKOPULSE_ALLOW_UNVERIFIED_TLS") != "1"
        ):
            raise
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read()


def download(url, reports_dir, dest=None):
    if dest is None:
        base = urllib.parse.unquote(url.rsplit("/", 1)[-1]).split("?")[0]
        dest = os.path.join(reports_dir, re.sub(r"[^A-Za-z0-9._-]", "_", base))
    if not os.path.exists(dest) or os.path.getsize(dest) < 10_000:
        os.makedirs(reports_dir, exist_ok=True)
        with open(dest, "wb") as f:
            f.write(fetch(url))
    return dest


def _numbers_after(pattern, line):
    m = re.search(pattern, line, re.IGNORECASE)
    if not m:
        return None
    tail = line[m.end():]
    tail = tail.replace("\xa0", " ").replace("\u202f", " ").replace("\u2009", " ")
    tail = re.sub(r"(?<=\d) (?=\d(?:\s|$))", "", tail)
    return [float(n.replace(",", "")) for n in re.findall(NUM, tail)]


def parse_condensed(pdf_path):
    reader = PdfReader(pdf_path)
    pnl, bs = {}, {}
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            for field, pattern in PNL_LABELS.items():
                if field not in pnl:
                    nums = _numbers_after(pattern, line)
                    if nums:
                        pnl[field] = nums
            for field, pattern in BS_LABELS.items():
                if field not in bs:
                    nums = _numbers_after(pattern, line)
                    if nums:
                        bs[field] = nums
    missing = [k for k in PNL_LABELS if k not in pnl] + [k for k in BS_LABELS if k not in bs]
    if missing:
        raise ValueError(f"could not extract {missing} (scanned or unexpected layout)")
    return pnl, bs


def ttm_fundamentals(q_pnl, q_bs, fy_pnl, fy_bs, q_quarter=None, split=None):
    has_fy = fy_pnl is not None and len(fy_pnl["net_income"]) >= 2
    if has_fy:
        ttm_ni = fy_pnl["net_income"][0] + q_pnl["net_income"][4] - q_pnl["net_income"][5]
        ttm_rev = (
            fy_pnl["interest_income"][0] + fy_pnl["non_interest_income"][0]
            + q_pnl["interest_income"][4] + q_pnl["non_interest_income"][4]
            - q_pnl["interest_income"][5] - q_pnl["non_interest_income"][5]
        )
        shares = fy_pnl["net_income"][0] / fy_pnl["eps"][0]
        note = "TTM = FY audited + latest quarter cumulative - prior-year same cumulative"
    else:
        annualization = 4.0 / q_quarter if q_quarter else 1.0
        ttm_ni = q_pnl["net_income"][4] * annualization
        ttm_eps_basis = q_pnl["eps"][4] * annualization
        ttm_rev = (
            q_pnl["interest_income"][4] + q_pnl["non_interest_income"][4]
        ) * annualization
        shares = ttm_ni / ttm_eps_basis
        note = "annualized from latest cumulative quarter (no audited FY baseline found)"
    if split and split["effective"] <= datetime.date.today().isoformat():
        shares *= split["ratio"]
        note += f"; shares adjusted for {split['ratio']}:1 split ({split['effective']})"
    return {
        "revenue": ttm_rev * 1e6,
        "net_income": ttm_ni * 1e6,
        "eps": ttm_ni * 1e6 / (shares * 1e6),
        "bvps": q_bs["equity"][0] * 1e6 / (shares * 1e6),
        "total_assets": q_bs["total_assets"][0] * 1e6,
        "total_equity": q_bs["equity"][0] * 1e6,
        "total_debt": q_bs["borrowings"][0] * 1e6,
        "shares_outstanding": shares * 1e6,
        "note": note,
    }
