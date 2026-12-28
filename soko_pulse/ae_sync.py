import csv
import re
import io
import json
import urllib.request

from . import bank_statements as B

BASE = "https://data.africanexponent.com/company/{slug}/financials.csv"

SLUGS = {
    "AFRIPRISE": "afriprise-investment-plc",
    "DCB": "dcb-commercial-bank-plc",
    "EABL": "east-african-breweries",
    "JATU": "jatu-plc",
    "JHL": "jubilee-holdings",
    "KCB": "kcb-group",
    "KA": "kenya-airways",
    "MBP": "maendeleo-bank-plc",
    "MKCB": "mkombozi-commercial-bank-plc",
    "MCB": "mwalimu-commercial-bank-plc",
    "NMG": "nation-media-group",
    "NICO": "nico-holdings-plc",
    "TCCL": "tanga-cement-plc",
    "NIC": "national-investment-company-limited",
    "PAL": "precision-air-services-plc",
    "SWIS": "swissport-tanzania-plc",
    "TCC": "tanzania-cigarette-company-ltd",
    "USL": "uchumi-supermarkets-ltd",
}

DEBT_CONCEPTS = [
    "lease_liabilities_current", "lease_liabilities_non_current",
    "borrowings", "borrowings_current", "borrowings_non_current",
    "interest_bearing_borrowings", "long_term_borrowings",
    "short_term_borrowings", "bank_overdrafts", "debt_securities",
]


def _fetch_csv(slug):
    url = BASE.format(slug=slug)
    text = B.fetch(url).decode("utf-8", errors="replace")
    rows = list(csv.DictReader(l for l in text.splitlines() if not l.startswith("#")))
    return rows


def _fx_rate(code):
    try:
        with urllib.request.urlopen(f"https://open.er-api.com/v6/latest/{code}", timeout=30) as r:
            data = json.loads(r.read().decode())
        return data["rates"]["TZS"]
    except Exception:
        return None


def pick(rows, concept, fy):
    cand = [r for r in rows if r["concept"] == concept and r["fiscal_year_end"] == fy
            and r["value"] not in ("", None)]
    if not cand:
        return None
    return float(cand[0]["value"].replace(",", ""))


def sync(conn, db_module, ticker, slug=None):
    slug = slug or SLUGS.get(ticker)
    if not slug:
        raise RuntimeError(f"No AfricanExponent slug for {ticker}")
    rows = _fetch_csv(slug)
    if not rows:
        raise RuntimeError(f"{slug}: empty CSV")
    fys = sorted(set(r["fiscal_year_end"] for r in rows))
    fy = fys[-1]
    currency = next((r["unit"] for r in rows if r["unit"] in ("TZS", "KES", "MWK", "USD")), None)
    if currency is None:
        raise RuntimeError(f"{slug}: unexpected currency units in CSV")
    fx = None
    if currency != "TZS":
        fx = _fx_rate(currency)
    if fx is None and currency != "TZS":
        raise RuntimeError(f"{ticker}: no {currency}->TZS rate available")
    mult = fx if fx else 1.0

    revenue = pick(rows, "revenue", fy)
    if revenue is None:
        nii = pick(rows, "net_interest_income", fy) or 0.0
        non_ii = pick(rows, "non_interest_income", fy)
        if non_ii is not None:
            revenue = nii + non_ii
        else:
            parts = [nii] + [v for v in (
                pick(rows, c, fy) for c in (
                    "net_trading_income", "fee_commission_income",
                    "fx_gains_losses", "other_operating_income",
                )) if v is not None]
            revenue = sum(parts) if parts else None
    net_income = pick(rows, "profit_for_year", fy)
    nci_profit = next((pick(rows, c, fy) for c, _ in
                       [(r["concept"], None) for r in rows
                        if re.match(r".*profit.*attributable.*nci.*", r["concept"], re.I)
                        and r["fiscal_year_end"] == fy][:1]), None)
    if net_income is not None and nci_profit:
        net_income -= nci_profit
    total_assets = pick(rows, "total_assets", fy)
    if total_assets is None:
        nca = pick(rows, "non_current_assets", fy)
        ca = pick(rows, "current_assets", fy)
        if nca is not None and ca is not None:
            total_assets = nca + ca
    total_equity = pick(rows, "total_equity", fy)
    if total_equity is None:
        total_equity = pick(rows, "equity_attributable_to_owners", fy)
    eps = pick(rows, "eps_basic_diluted", fy)
    shares = pick(rows, "weighted_average_shares", fy)
    debt = sum(filter(None, (pick(rows, c, fy) for c in DEBT_CONCEPTS)))

    missing = [k for k, v in [("revenue", revenue), ("net_income", net_income),
                              ("total_assets", total_assets), ("total_equity", total_equity),
                              ("eps", eps)] if v is None]
    if missing:
        raise RuntimeError(f"{ticker} FY{fy[:4]}: missing {missing} in AfricanExponent CSV")

    if not shares and eps:
        shares = net_income / eps
    if not shares:
        raise RuntimeError(f"{ticker}: no share count available")
    if currency != "TZS":
        revenue, net_income, total_assets, total_equity, debt = (
            v * mult for v in (revenue, net_income, total_assets, total_equity, debt))
        eps = eps * mult
    elif currency != "TZS":
        raise RuntimeError(f"{ticker}: unsupported currency {currency}")

    note = f"FY audited ({currency})" + (f", converted at {currency} {mult:.3f} = TZS 1" if fx else "")
    row = {
        "ticker": ticker,
        "period_end": fy,
        "period_type": "FY",
        "currency": "TZS",
        "revenue": revenue,
        "net_income": net_income,
        "eps": eps,
        "bvps": total_equity / shares,
        "total_assets": total_assets,
        "total_equity": total_equity,
        "total_debt": debt if debt else 0.0,
        "shares_outstanding": shares,
        "source": f"africanexponent.com/{slug} FY{fy[:4]} audited figures",
        "fx_rate": mult,
        "fx_date": fy,
    }
    db_module.upsert_fundamentals(conn, row)
    row["note"] = note
    return row
