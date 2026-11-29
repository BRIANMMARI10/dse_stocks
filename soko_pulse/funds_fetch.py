import datetime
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


def _record_fields(html, fund_name_substring):
    fields = {}
    for m in re.finditer(r'"fund_name\\":\\"([^"\\]+)\\"', html):
        window = html[m.start():m.start() + 9000]
        pairs = re.findall(r'\\"(\w+)\\":(\\"[^"\\]*\\"|[\d.eE+-]+|null|true|false)', window)
        if fund_name_substring.lower() in m.group(1).lower():
            fields.update(pairs)
            break
    clean = {}
    for k, v in fields.items():
        v = v.strip('"').replace("\\", "")
        if v in ("null", "true", "false", ""):
            continue
        try:
            clean[k] = float(v) if re.fullmatch(r"-?[\d.]+(e[-+]?\d+)?", v) else v
        except ValueError:
            clean[k] = v
    return clean


def _labeled(html, label):
    text = re.sub(r"<[^>]+>", " ", html)
    m = re.search(label + r"[^0-9]{0,120}?([\d][\d,.]*)([BMK]?)", text, re.I)
    if m:
        v = float(m.group(2 - 1).replace(",", ""))
        mult = {"B": 1e9, "M": 1e6, "K": 1e3}.get(m.group(2).upper(), 1.0)
        return v * mult
    return None


def fetch_fund(ticker, url=None):
    url = url or FUND_PAGES.get(ticker)
    if not url:
        raise RuntimeError(f"No NavViewTZ page for {ticker}")
    html = B.fetch(url).decode("utf-8", errors="replace")
    name = (META.get(ticker) or UNIT_TRUSTS.get(ticker) or {}).get("fund_name", ticker)
    rec = _record_fields(html, name)
    profile = html.lower()
    close = _labeled(html, r"[Cc]losing price \(DSE\)")
    nav = _labeled(html, r"NAV per unit") or rec.get("nav_per_unit") or rec.get("nav_e")
    date = rec.get("date") or rec.get("headline_metric_date")
    if isinstance(date, str):
        date = date.replace('"', "")
    premium = None
    if close and nav:
        premium = (close - nav) / nav
    units = rec.get("units_outstanding")
    size = _labeled(html, r"Fund size")
    text = re.sub(r"<[^>]+>", " ", html)
    mcur = re.search(r"Fund size[^0-9]{0,40}(USD|TZS)", text, re.I)
    currency = mcur.group(1).upper() if mcur else None
    aum = size or rec.get("nav_total") or rec.get("aum")
    if aum and currency == "USD":
        try:
            import json as _json
            with urllib.request.urlopen(
                    "https://open.er-api.com/v6/latest/USD", timeout=30) as r:
                aum *= float(_json.loads(r.read().decode())["rates"]["TZS"])
        except Exception:
            pass
    if aum is None and nav and units:
        aum = nav * units
    if aum and units and nav and abs(nav * units - aum) / aum > 0.25:
        units = None
    ret_1y = _labeled(html, r"12-month NAV return")
    return {
        "date": date,
        "nav_per_unit": nav,
        "dse_close": close,
        "premium_discount_pct": premium * 100 if premium is not None else None,
        "aum": aum,
        "units_outstanding": units,
        "ret_ytd": rec.get("ret_ytd"),
        "ret_1y": ret_1y if ret_1y is not None else rec.get("ret_1y") or rec.get("ret_1y_ear"),
        "fund_size": size,
        "fund_currency": "USD" if "USD" in html[max(0, html.lower().find("fund size")-0):][:400] else None,
        "inception_date": str(rec.get("inception_date", "")).replace('"', "") or None,
    }


def sync(conn, db_module):
    out = []
    today = datetime.date.today().isoformat()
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
        if ticker not in FUND_PAGES:
            page = meta["page"]
        else:
            page = FUND_PAGES[ticker]
            continue
        try:
            d = fetch_fund(ticker, page)
        except Exception as e:
            out.append(f"{ticker}: FAIL {e}")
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
            (ticker, d["date"] or today, d["nav_per_unit"], d["dse_close"],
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
    lines = [
        f"{f['fund_name']} ({ticker}) — managed by {f['manager']}",
        f"  Benchmark:  {f['benchmark'] or '—'}",
        f"  Fee:        {f['mgmt_fee_pct']:.2f}% p.a." if f["mgmt_fee_pct"] else "  Fee: —",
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
