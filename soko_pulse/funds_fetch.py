import datetime
import json
import re
import urllib.request

from . import bank_statements as B

FUND_PAGES = {
    "IEACLC-ETF": "https://www.navviewtz.com/funds/itrust-ieaclc",
    "VERTEX-ETF": "https://www.navviewtz.com/funds/vertex-etf",
    "ZAN TIMIZA ETF": "https://www.navviewtz.com/funds/zansec-timiza-etf",
}

UNIT_TRUSTS = {
    "IGROWTH": {
        "fund_name": "iGrowth Fund", "manager": "iTrust Finance",
        "fund_type": "Unit Trust", "category": "Balanced",
        "benchmark": "Bonds + up to 65% listed equities", "mgmt_fee_pct": 1.60,
        "min_investment": 100_000,
        "page": "https://www.navviewtz.com/funds/itrust-igrowth",
        "notes": "Largest TZS fund; long-term growth, moderate risk; top-ups from TZS 10,000",
    },
    "ISAVE": {
        "fund_name": "iSave Fund", "manager": "iTrust Finance",
        "fund_type": "Unit Trust", "category": "Fixed Income",
        "benchmark": "Long-term fixed income", "mgmt_fee_pct": 1.60,
        "min_investment": 100_000,
        "page": "https://www.navviewtz.com/funds/itrust-isave",
        "notes": "Low-risk wealth building; no payouts; NAV can dip when rates rise",
    },
    "IINCOME": {
        "fund_name": "iIncome Fund", "manager": "iTrust Finance",
        "fund_type": "Unit Trust", "category": "Fixed Income",
        "benchmark": "Short + long-term fixed income", "mgmt_fee_pct": 1.60,
        "min_investment": 10_000_000,
        "page": "https://www.navviewtz.com/funds/itrust-iincome",
        "notes": "Pays steady monthly cash by standing order; minimum TZS 10M",
    },
    "IMAAN": {
        "fund_name": "Imaan Fund", "manager": "iTrust Finance",
        "fund_type": "Unit Trust", "category": "Balanced (Shariah)",
        "benchmark": "Sukuk + halal shares + Islamic bank placements", "mgmt_fee_pct": 1.60,
        "min_investment": 100_000,
        "page": "https://www.navviewtz.com/funds/itrust-imaan",
        "notes": "Shariah-compliant balanced; no payouts",
    },
    "IDOLLAR": {
        "fund_name": "iDollar Fund", "manager": "iTrust Finance",
        "fund_type": "Unit Trust", "category": "Money Market (USD)",
        "benchmark": "USD deposits and bonds (>=70% USD)", "mgmt_fee_pct": 1.00,
        "min_investment": 1_000_000,
        "page": "https://www.navviewtz.com/funds/itrust-idollar",
        "notes": "USD-denominated; currency hedge; T+5; top-ups USD 100",
    },
}

META = {
    "IEACLC-ETF": {
        "fund_name": "iTrust EAC Large Cap ETF", "manager": "iTrust Finance",
        "benchmark": "EAC large-cap equities", "mgmt_fee_pct": 0.80,
        "min_investment": 100_000,
        "notes": "Listed Jan 2026; tracks East African large caps",
    },
    "VERTEX-ETF": {
        "fund_name": "Vertex ETF", "manager": "Vertex International Securities",
        "benchmark": "Banks, Finance & Investment Index (up to 80% NAV; 20% cash/liquid FI)",
        "mgmt_fee_pct": 1.20, "min_investment": 20_000,
        "notes": "Physically-backed open-ended ETF; aims to pay yearly cash",
    },
    "ZAN TIMIZA ETF": {
        "fund_name": "Zan Timiza ETF Fund of Funds", "manager": "Zan Securities",
        "benchmark": "Fund of funds (iTrust funds)", "mgmt_fee_pct": 1.30,
        "min_investment": 20_000,
        "notes": "Fund-of-funds ETF; listed Oct 2026",
    },
    "ZAN-ETF": {
        "fund_name": "Zan ETF", "manager": "Zan Securities",
        "benchmark": None, "mgmt_fee_pct": None, "min_investment": None,
        "notes": "Status unclear - not tracked by NavViewTZ; possibly inactive or merged with Zan Timiza",
    },
}


def _initial_state_funds(html):
    """Return the fund records embedded in NavViewTZ's __INITIAL_STATE__."""
    m = re.search(r'window\.__INITIAL_STATE__="((?:[^"\\]|\\.)*)"', html, re.S)
    if not m:
        return []
    try:
        state = json.loads(json.loads('"' + m.group(1) + '"'))
        # Some versions embed the JSON string a second time.
        if isinstance(state, str):
            state = json.loads(state)
        return state["pinia"]["funds"]["latestFunds"]
    except (ValueError, TypeError, KeyError):
        return []


def _labeled(html, label):
    text = re.sub(r"<[^>]+>", " ", html)
    m = re.search(label + r"[^0-9]{0,120}?([\d][\d,.]*)([BMK]?)", text, re.I)
    if m:
        v = float(m.group(1).replace(",", ""))
        mult = {"B": 1e9, "M": 1e6, "K": 1e3}.get(m.group(2).upper(), 1.0)
        return v * mult
    return None


def _percent_labeled(html, label):
    """Label value as a percent; returns None for 'Not enough history' etc."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    m = re.search(label + r"[^0-9%]{0,120}?(-?[\d][\d,.]*)\s*%", text, re.I)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _state_record(records, name):
    for rec in records:
        if str(rec.get("fund_name", "")).strip().lower() == name.strip().lower():
            return rec
    for rec in records:
        if name.strip().lower() in str(rec.get("fund_name", "")).strip().lower():
            return rec
    return {}


def fetch_fund(ticker, url=None):
    url = url or FUND_PAGES.get(ticker)
    if not url:
        raise RuntimeError(f"No NavViewTZ page for {ticker}")
    html = B.fetch(url).decode("utf-8", errors="replace")
    name = (META.get(ticker) or UNIT_TRUSTS.get(ticker) or {}).get("fund_name", ticker)
    rec = _state_record(_initial_state_funds(html), name)
    close = rec.get("closing_price")
    if close is None:
        close = _labeled(html, r"[Cc]losing price \(DSE\)")
    nav = rec.get("nav_per_unit")
    if nav is None:
        nav = _labeled(html, r"NAV per unit")
    date = rec.get("date")
    if not date:
        text = re.sub(r"<[^>]+>", " ", html)
        m = re.search(r"Data as of\s+(\d{4}-\d{2}-\d{2})", text)
        date = m.group(1) if m else rec.get("closing_price_date")
    if isinstance(date, str):
        date = date.replace('"', "")
    premium = None
    if close and nav:
        premium = (close - nav) / nav
    units = rec.get("units_outstanding")
    raw_aum = rec.get("nav_total")
    currency = rec.get("currency")
    aum = raw_aum
    if aum is None:
        aum = _labeled(html, r"Fund size")
        if aum is not None and currency is None:
            text = re.sub(r"<[^>]+>", " ", html)
            mcur = re.search(r"Fund size[^0-9]{0,40}(USD|TZS)", text, re.I)
            currency = mcur.group(1).upper() if mcur else None
    if aum and currency == "USD":
        try:
            with urllib.request.urlopen(
                    "https://open.er-api.com/v6/latest/USD", timeout=30) as r:
                aum *= float(json.loads(r.read().decode())["rates"]["TZS"])
        except Exception:
            pass
    if raw_aum and units and nav and abs(nav * units - raw_aum) / raw_aum > 0.25:
        units = None
    if aum is None and nav and units:
        aum = nav * units
    ret_1y = rec.get("ret_1y")
    if ret_1y is not None:
        ret_1y = float(ret_1y) * 100
    else:
        ret_1y = _percent_labeled(html, r"12-month NAV return")
    ret_ytd = rec.get("ret_ytd")
    if ret_ytd is not None:
        ret_ytd = float(ret_ytd) * 100
    inception = rec.get("inception_date")
    if inception is not None:
        inception = str(inception).replace('"', "") or None
    return {
        "date": date,
        "nav_per_unit": nav,
        "dse_close": close,
        "premium_discount_pct": premium * 100 if premium is not None else None,
        "aum": aum,
        "units_outstanding": units,
        "ret_ytd": ret_ytd,
        "ret_1y": ret_1y,
        "fund_size": aum,
        "fund_currency": currency,
        "inception_date": inception,
    }


def sync(conn, db_module):
    out = []
    for ticker, meta in list(META.items()) + list(UNIT_TRUSTS.items()):
        ftype = meta.get("fund_type", "ETF")
        conn.execute(
            """INSERT INTO funds (ticker, fund_name, manager, fund_type, benchmark,
                                  inception_date, mgmt_fee_pct, min_investment, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(ticker) DO UPDATE SET
                   fund_name=excluded.fund_name, manager=excluded.manager,
                   benchmark=excluded.benchmark, mgmt_fee_pct=excluded.mgmt_fee_pct,
                   min_investment=excluded.min_investment, notes=excluded.notes""",
            (ticker, meta["fund_name"], meta["manager"], ftype,
             meta["benchmark"], None, meta["mgmt_fee_pct"], meta["min_investment"], meta["notes"]),
        )
        if ticker not in FUND_PAGES and "page" not in meta:
            continue
        page = meta.get("page") or FUND_PAGES.get(ticker)
        try:
            d = fetch_fund(ticker, page)
        except Exception as e:
            out.append(f"{ticker}: FAIL {e}")
            continue
        if not d["date"]:
            out.append(f"{ticker}: FAIL no NAV date returned; kept previous snapshot")
            continue
        try:
            datetime.date.fromisoformat(str(d["date"]))
        except ValueError:
            out.append(f"{ticker}: FAIL invalid NAV date {d['date']!r}; kept previous snapshot")
            continue
        if d["nav_per_unit"] is None or d["nav_per_unit"] <= 0:
            out.append(f"{ticker}: FAIL invalid NAV {d['nav_per_unit']!r}; kept previous snapshot")
            continue
        if d["inception_date"] and not meta.get("inception_date"):
            conn.execute("UPDATE funds SET inception_date=? WHERE ticker=?",
                         (d["inception_date"], ticker))
        conn.execute(
            """INSERT INTO fund_nav (ticker, date, nav_per_unit, dse_close,
                                     premium_discount_pct, aum, units_outstanding,
                                     ret_1y_pct, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'navviewtz.com')
               ON CONFLICT(ticker, date) DO UPDATE SET
                   nav_per_unit=excluded.nav_per_unit, dse_close=excluded.dse_close,
                   premium_discount_pct=excluded.premium_discount_pct,
                   aum=excluded.aum, units_outstanding=excluded.units_outstanding,
                   ret_1y_pct=excluded.ret_1y_pct""",
            (ticker, d["date"], d["nav_per_unit"], d["dse_close"],
             d["premium_discount_pct"], d["aum"], d["units_outstanding"], d.get("ret_1y")),
        )
        pd = f"{d['premium_discount_pct']:+.1f}%" if d["premium_discount_pct"] is not None else "—"
        out.append(
            f"{ticker}: NAV {d['nav_per_unit'] or 0:,.2f} close {d['dse_close'] or '—'} "
            f"({pd}) AUM {d['aum'] / 1e9 if d['aum'] else 0:,.1f}B "
            f"units {d['units_outstanding'] or 0:,.0f}"
            + (f" 12m {d['ret_1y']:.2f}%" if d.get("ret_1y") is not None else "")
        )
    conn.commit()
    return out


def show(conn, ticker):
    f = conn.execute("SELECT * FROM funds WHERE ticker = ?", (ticker,)).fetchone()
    n = conn.execute(
        "SELECT * FROM fund_nav WHERE ticker = ? ORDER BY date DESC LIMIT 10", (ticker,)
    ).fetchall()
    if not f:
        return f"No fund data for {ticker}"
    latest = n[0] if n else None
    minimum = (
        f"{f['min_investment']:,.0f} TZS" if f["min_investment"] else "—"
    )
    ret_1y = (
        f"{latest['ret_1y_pct']:+.2f}%"
        if latest and latest["ret_1y_pct"] is not None
        else "—"
    )
    lines = [
        f"{f['fund_name']} ({ticker}) — managed by {f['manager']}",
        f"  Benchmark:  {f['benchmark'] or '—'}",
        f"  Fee:        {f['mgmt_fee_pct']:.2f}% p.a." if f["mgmt_fee_pct"] else "  Fee: —",
        f"  Minimum:    {minimum}",
        f"  12m return: {ret_1y}",
        f"  Inception:  {f['inception_date'] or '—'}",
        "",
        "  Date        NAV/unit      DSE close   Prem/Disc   AUM            Units",
    ]
    for r in n:
        pd = f"{r['premium_discount_pct']:+.1f}%" if r["premium_discount_pct"] is not None else "—"
        aum = f"{r['aum'] / 1e9:,.1f}B" if r["aum"] else "—"
        u = f"{r['units_outstanding']:,.0f}" if r["units_outstanding"] else "—"
        nav = f"{r['nav_per_unit']:,.2f}" if r["nav_per_unit"] else "—"
        close = f"{r['dse_close']:,.0f}" if r["dse_close"] else "—"
        lines.append(f"  {r['date']}  {nav:>10}  {close:>10}  {pd:>9}  {aum:>8}  {u:>12}")
    return "\n".join(lines)
