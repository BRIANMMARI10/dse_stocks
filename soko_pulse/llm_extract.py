import base64
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
BASETEN_URL = "https://inference.baseten.co/v1/chat/completions"
ANTHROPIC_MODEL = os.environ.get("DSE_LLM_MODEL", "claude-sonnet-4-5")
BASETEN_TEXT_MODEL = os.environ.get("DSE_LLM_MODEL", "zai-org/GLM-5.3")
BASETEN_VISION_MODEL = os.environ.get("DSE_LLM_VISION_MODEL",
                                      "nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B")
MAX_TOKENS = 8000

SYSTEM_PROMPT = """You are a precise financial-data extractor for African stock-exchange filings.
You will receive one or more pages from a listed company's financial statements (as text and/or page images).

Extract the following and return ONLY a JSON object, no prose:
{
  "company": "<company name as printed>",
  "ticker_guess": "<stock ticker if identifiable>",
  "period_end": "YYYY-MM-DD of the reporting period",
  "period_type": "Q1|Q2|Q3|Q4|FY|H1|9M - map by period end month: March=Q1, June=Q2/H1, September=Q3/9M, December=Q4/FY. Use FY for December year-end full years; use H1/9M when the statement shows cumulative multi-quarter periods.",
  "statement_kind": "consolidated/group or company-only - state which you used",
  "unit_scale": "units|thousands|millions - the unit the figures are DECLARED in (find the 'Amounts in ...' note)",
  "currency": "TZS|KES|MWK|USD...",
  "revenue": <TOTAL income/revenue for the FULL reported period, or null. For bank statements in BoT condensed format this is row '1. Interest income' PLUS row '6. Non-interest income' - NOT the 'Net interest income' row. For companies it is the top-line revenue.>,
  "net_income": <profit/net income AFTER tax, total, for the full reported period, or null>,
  "net_income_attributable": <profit attributable to owners/equity holders if shown separately, else same as net_income>,
  "eps": <basic earnings per share for the full reported period, or null>,
  "shares_outstanding": <the NUMBER OF SHARES issued/paid-up if stated (a count like 57,505,963) - NEVER the paid-up share capital which is a monetary amount like 20,000; if only paid-up capital is shown, return null and mention it in shares_note>,
  "total_assets": <or null>,
  "total_equity": <total shareholders' funds/equity, or null>,
  "borrowings": <interest-bearing borrowings/bank loans EXCLUDING deposits and lease liabilities if separable; include lease liabilities ONLY if no other debt line exists; or null>,
  "printed_ratios": {"<ratio name as printed>": <value>, ...}  // copy verbatim any ratios printed on the page (ROE, margins, NPL, shareholders funds to assets, etc.)
  "quarterly_columns_note": "<briefly describe the column layout if the statement has both quarterly and cumulative columns>"
}

RULES:
1. Transcribe numbers EXACTLY as printed - never compute or infer a value that is not printed.
2. Mind the column layout: statements often have Group and Bank/Company side by side, and current vs prior periods. Use the GROUP/consolidated, CURRENT-period column unless told otherwise.
3. If the statement shows both a single quarter and a cumulative (year-to-date) period, prefer the CUMULATIVE full-period figures for revenue/net_income/eps.
4. Mind parentheses = negative numbers: return negatives as negative JSON numbers.
5. 'unit_scale' must come from the printed unit note (e.g. 'Amounts in million shillings' -> "millions", "TZS '000" -> "thousands", plain figures with thousands separators -> "units").
6. Every null must be a real JSON null, not a string.
7. If the pages contain no financial statements at all, return {"error": "no statements on these pages"}."""


def _provider():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key and not key.startswith("b10_"):
        return key.strip(), "anthropic"
    for keyfile in (os.path.join(os.path.dirname(__file__), ".api_key"),
                    os.path.join(os.path.dirname(__file__), "..", ".api_key")):
        if not os.path.exists(keyfile):
            continue
        with open(keyfile) as f:
            key = f.read().strip()
        if key.startswith("b10_"):
            return key, "baseten"
        if key:
            return key, "anthropic"
    try:
        cred_dir = os.path.expanduser("~/.config/anthropic/credentials")
        for name in sorted(os.listdir(cred_dir)):
            with open(os.path.join(cred_dir, name)) as f:
                d = json.load(f)
            if d.get("access_token"):
                return d["access_token"], "cli-oauth"
    except Exception:
        pass
    return None, None


def _post(url, headers, body):
    r = urllib.request.Request(url, data=json.dumps(body).encode(),
                               headers=headers, method="POST")
    try:
        with urllib.request.urlopen(r, timeout=300) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"API error {e.code}: {e.read().decode()[:500]}")


def _call(content, system=SYSTEM_PROMPT, vision=False):
    key, provider = _provider()
    if not key:
        raise RuntimeError(
            "No API key. Save a key to dse_tracker/.api_key or set ANTHROPIC_API_KEY."
        )
    if provider in ("anthropic", "cli-oauth"):
        headers = {
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
            **({"x-api-key": key} if provider == "anthropic" else
               {"authorization": f"Bearer {key}", "anthropic-beta": "oauth-2025-04-20"}),
        }
        data = _post(ANTHROPIC_URL, headers, {
            "model": ANTHROPIC_MODEL,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        })
        return "".join(b.get("text", "") for b in data.get("content", []))
    has_image = any(b.get("type") == "image" for b in content)
    if has_image:
        msgs_content = [{"type": "text", "text": system}]
        for b in content:
            if b.get("type") == "image":
                msgs_content.append({
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64," + b["source"]["data"]},
                })
            else:
                msgs_content.append({"type": "text", "text": b.get("text", "")})
        messages = [{"role": "user", "content": msgs_content}]
        model = BASETEN_VISION_MODEL
    else:
        flat = system + "\n\n" + "".join(b.get("text", "") for b in content
                                         if b.get("type") == "text")
        messages = [{"role": "user", "content": flat}]
        model = BASETEN_TEXT_MODEL
    headers = {"content-type": "application/json",
               "authorization": f"Bearer {key}"}
    data = _post(BASETEN_URL, headers, {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "messages": messages,
    })
    return data["choices"][0]["message"]["content"]


def _page_text(page):
    return page.get_text("text")


def pdf_to_content(pdf_path, ticker=None, max_pages=16):
    import pymupdf

    doc = pymupdf.open(pdf_path)
    texts = [(i, _page_text(p)) for i, p in enumerate(doc)]
    total_chars = sum(len(t) for _, t in texts)

    def select_pages():
        if total_chars < 400:
            return list(range(min(max_pages, len(doc)))), "images"
        kw = re.compile(
            r"(?i)earnings per share|profit.{0,20}(after tax|for the (?:period|year))|"
            r"total shareholders|statement of (?:financial position|profit)|borrowings",
        )
        hits = [i for i, t in texts if kw.search(t)]
        if not hits:
            hits = [i for i, t in texts if len(t.strip()) > 200]
        keep = sorted(hits)[:max_pages]
        return keep, "text"

    pages, mode = select_pages()
    content = []
    label = f"Company/ticker context: {ticker}. " if ticker else ""
    content.append({"type": "text", "text": label + "Extract the financial figures."})
    for i in pages:
        page = doc[i]
        if mode == "images":
            pix = page.get_pixmap(dpi=170)
            b64 = base64.standard_b64encode(pix.tobytes("png")).decode()
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": b64},
            })
            content.append({"type": "text", "text": f"[page {i + 1} image]"})
        else:
            t = texts[i][1]
            if t.strip():
                content.append({"type": "text", "text": f"--- page {i + 1} ---\n{t}"})
    return content, mode, len(pages)


def extract(pdf_path, ticker=None, anchor=None):
    content, mode, n_pages = pdf_to_content(pdf_path, ticker)
    if anchor:
        content.append({"type": "text", "text":
            "REFERENCE CONTEXT from the same company's PREVIOUS statement (already verified, "
            "use it to identify column layout, unit scale and share counts - but extract figures "
            "ONLY from the new pages above):\n" + anchor})
    raw = _call(content, vision=(mode == "images"))
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise RuntimeError(f"Model returned no JSON: {raw[:300]}")
    data = json.loads(m.group(0))
    model = BASETEN_VISION_MODEL if mode == "images" else BASETEN_TEXT_MODEL
    data["_extraction"] = {"mode": mode, "pages": n_pages, "model": model}
    return data


SCALE = {"units": 1.0, "thousands": 1e3, "millions": 1e6, "billions": 1e9}


def normalize(data):
    scale = SCALE.get(data.get("unit_scale", "units"), 1.0)
    out = {}
    for field in ("revenue", "net_income", "net_income_attributable", "total_assets",
                  "total_equity", "borrowings"):
        v = data.get(field)
        out[field] = v * scale if isinstance(v, (int, float)) else None
    eps = data.get("eps")
    out["eps"] = eps if isinstance(eps, (int, float)) else None
    shares = data.get("shares_outstanding")
    out["shares_outstanding"] = shares if isinstance(shares, (int, float)) else None
    out["period_end"] = data.get("period_end")
    out["period_type"] = data.get("period_type")
    out["currency"] = data.get("currency", "TZS")
    pr = {}
    for k, v in (data.get("printed_ratios") or {}).items():
        if isinstance(v, (int, float)) and 0 < abs(v) <= 1.5:
            v = v * 100
        pr[k] = v
    out["printed_ratios"] = pr
    return out


def validate(n):
    issues = []
    ni = n["net_income_attributable"] or n["net_income"]
    eps, shares = n["eps"], n["shares_outstanding"]
    if eps and shares and ni:
        implied = eps * shares
        if abs(implied - ni) / max(abs(ni), 1) > 0.05:
            issues.append(
                f"EPS x shares ({implied:,.0f}) differs from net income ({ni:,.0f}) by "
                f"{abs(implied - ni) / abs(ni) * 100:.1f}%"
            )
    eq, assets = n["total_equity"], n["total_assets"]
    if eq is not None and assets is not None and eq > assets:
        issues.append("equity exceeds total assets")
    pr = n.get("printed_ratios") or {}
    roe = next((v for k, v in pr.items() if "return on average shareholders" in k.lower()
                or "return on equity" in k.lower()), None)
    ann = {"Q1": 4.0, "Q2": 2.0, "H1": 2.0, "Q3": 4 / 3, "9M": 4 / 3}.get(n.get("period_type") or "FY", 1.0)
    ni_annualised = ni * ann if ni else None
    if roe and eq and ni_annualised:
        calc = ni_annualised / eq * 100
        if isinstance(roe, str):
            roe = float(re.sub(r"[^0-9.]", "", roe) or 0)
        if roe and abs(calc - roe) / roe > 0.35:
            issues.append(f"computed ROE {calc:.1f}% vs printed {roe}% (period mismatch?)")
    return issues


def save(conn, db_module, n, ticker, source):
    ni = n["net_income_attributable"] or n["net_income"]
    shares = n["shares_outstanding"]
    row = {
        "ticker": ticker,
        "period_end": n["period_end"],
        "period_type": n["period_type"],
        "currency": "TZS",
        "revenue": n["revenue"],
        "net_income": ni,
        "eps": n["eps"],
        "bvps": (n["total_equity"] / shares) if n["total_equity"] and shares else None,
        "total_assets": n["total_assets"],
        "total_equity": n["total_equity"],
        "total_debt": n["borrowings"],
        "shares_outstanding": shares,
        "source": f"AI extraction ({source})",
    }
    db_module.upsert_fundamentals(conn, row)
    return row
