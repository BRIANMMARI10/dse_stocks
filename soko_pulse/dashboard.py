import datetime
import os
import sqlite3
import webbrowser

from . import db, ratios

OUT = os.path.join(os.path.dirname(__file__), "..", "dashboard.html")


def _fmt(v, fmt="{:,.2f}", dash="—"):
    return fmt.format(v) if isinstance(v, (int, float)) else dash


def _card(rows):
    body = "".join(
        f'<div class="row"><span>{k}</span><span class="val">{v}</span></div>'
        for k, v in rows
    )
    return f'<div class="card">{body}</div>'


def _etf_section(conn):
    funds = conn.execute("SELECT * FROM funds ORDER BY fund_type, ticker").fetchall()
    if not funds:
        return ""
    groups, order = {}, []
    for f in funds:
        if f["fund_type"] not in groups:
            groups[f["fund_type"]] = []
            order.append(f["fund_type"])
        groups[f["fund_type"]].append(f)

    out = []
    for ftype in order:
        out.append(f'<h2 style="margin-top:6px">{ftype}s</h2><div class="grid">')
        for f in groups[ftype]:
            n = conn.execute(
                "SELECT * FROM fund_nav WHERE ticker=? ORDER BY date DESC LIMIT 1",
                (f["ticker"],),
            ).fetchone()
            label = f["fund_type"] or "Fund"
            cat = f" · {f['notes'][:38]}" if f["fund_type"] != "ETF" and f["notes"] else ""
            head = (f'<div class="row"><span><b>{f["ticker"]}</b> · {f["fund_name"]}'
                    f'{cat}</span><span class="val">{label}</span></div>')
            if not n:
                out.append(f'<div class="card fcard">{head}'
                           f'<div class="row"><span>Manager</span>'
                           f'<span class="val">{f["manager"]}</span></div></div>')
                continue
            fee = f"{f['mgmt_fee_pct']:.2f}%" if f["mgmt_fee_pct"] else "—"
            aum = f"{n['aum'] / 1e9:,.1f}B TZS" if n["aum"] else "—"
            extra = ""
            if f["fund_type"] == "ETF":
                pd = n["premium_discount_pct"]
                pd_txt = f"{pd:+.1f}%" if pd is not None else "—"
                pd_cls = "down" if (pd or 0) < -1 else ("up" if (pd or 0) > 1 else "")
                if n["dse_close"]:
                    extra += (f'<div class="row"><span>DSE close</span>'
                              f'<span class="val">{n["dse_close"]:,.0f}</span></div>')
                extra += (f'<div class="row"><span>Price vs NAV</span>'
                          f'<span class="val {pd_cls}">{pd_txt}</span></div>')
                if n["units_outstanding"]:
                    extra += (f'<div class="row"><span>Units outstanding</span>'
                              f'<span class="val">{n["units_outstanding"]:,.0f}</span></div>')
            else:
                if n["ret_1y_pct"] is not None:
                    cls = "up" if n["ret_1y_pct"] > 0 else "down"
                    extra += (f'<div class="row"><span>12-mo NAV return</span>'
                              f'<span class="val {cls}">{n["ret_1y_pct"]:+.1f}%</span></div>')
                if f["min_investment"]:
                    extra += (f'<div class="row"><span>Minimum investment</span>'
                              f'<span class="val">{f["min_investment"]:,.0f} TZS</span></div>')
            out.append(f"""<div class="card fcard">{head}
              <div class="row"><span>NAV/unit</span><span class="val">{n['nav_per_unit']:,.2f}</span></div>
              {extra}
              <div class="row"><span>AUM</span><span class="val">{aum}</span></div>
              <div class="row"><span>Fee p.a.</span><span class="val">{fee}</span></div>
            </div>""")
        out.append("</div>")
    return "".join(out)


def render(conn):
    tickers = [r["ticker"] for r in conn.execute(
        "SELECT DISTINCT ticker FROM prices ORDER BY ticker")]
    tabs = "".join(
        f'<button class="tab{" active" if i == 0 else ""}" data-t="{t}" '
        f'onclick="sel(\'{t}\')">{t}</button>' for i, t in enumerate(tickers))
    sections = ""
    for i, t in enumerate(tickers):
        m = ratios.latest_metrics(conn, t)
        price = m.get("close")
        hist = conn.execute(
            "SELECT close FROM prices WHERE ticker=? ORDER BY date DESC LIMIT 2", (t,)
        ).fetchall()
        prev_close = hist[1]["close"] if len(hist) > 1 else None
        chg = (price - prev_close) if price and prev_close else None
        chg_pct = (chg / prev_close * 100) if chg is not None and prev_close else None
        chg_cls = "up" if (chg or 0) >= 0 else "down"
        chg_txt = (
            f"{_fmt(chg, '{:+,.0f}')} ({_fmt(chg_pct, '{:+.2f}%')})"
            if chg is not None else ""
        )
        range_txt = dash = "—"
        lo = conn.execute(
            "SELECT MIN(low) l, MAX(high) h FROM prices WHERE ticker=?", (t,)
        ).fetchone()
        span = conn.execute(
            "SELECT MIN(date) f, MAX(date) x, COUNT(*) n FROM prices WHERE ticker=?", (t,)
        ).fetchone()
        range_label = "52-week range"
        try:
            d0 = datetime.date.fromisoformat(span["f"])
            if (datetime.date.today() - d0).days < 300 or span["n"] < 30:
                range_label = f"Range since {d0.strftime('%b %Y')} (tracking)"
        except (TypeError, ValueError):
            pass
        g = m.get
        tv = conn.execute(
            "SELECT traded_value FROM prices WHERE ticker=? AND date=?", (t, m["price_date"])
        ).fetchone()[0]
        stats = _card([
            ("Price / earnings (TTM)", _fmt(g("pe"), "{:,.1f}")),
            ("Price / book", _fmt(g("pb"), "{:,.2f}")),
            ("Profit margin (TTM)", _fmt(g("profit_margin_pct"), "{:,.1f}%")),
            ("Debt / capital", _fmt(g("debt_to_capital_pct"), "{:,.1f}%")),
            ("Return on equity (TTM)", _fmt(g("roe_pct"), "{:,.1f}%")),
            ("Earnings yield", _fmt(g("earnings_yield"), "{:,.2f}%")),
            ("EPS (TTM)", _fmt(g("eps"), "{:,.0f} TZS")),
            ("Book value / share", _fmt(g("bvps"), "{:,.0f} TZS")),
        ])
        mkt = _card([
            (range_label, f"{_fmt(lo['l'], '{:,.0f}')} – {_fmt(lo['h'], '{:,.0f}')} over {span['n']} sessions" if lo["l"] else "—"),
            ("Turnover (TZS)", _fmt(tv, "{:,.0f}")),
            ("Bid / ask", (f"{m['bid']:,.0f} / {m['ask']:,.0f}" if g("bid") and g("ask") else "—")),
            ("Spread", _fmt(g("spread_pct"), "{:,.2f}%")),
        ])
        div_rows = [
            (r["ex_date"], f"{r['dps']:,.0f} TZS")
            for r in conn.execute(
                "SELECT ex_date, dps FROM dividends WHERE ticker=? ORDER BY ex_date DESC LIMIT 4", (t,))
        ]
        has_dividends = len(div_rows) > 0
        divs = _card(div_rows or [("No dividends recorded", "—")])
        if not has_dividends and m.get("close"):
            # Coverage gap note
            note_txt = "No dividends recorded – coverage gap (use `div` command to add)"
            divs = _card([("Dividend coverage", note_txt)])
        own = _card([
            ("Shares outstanding", _fmt(conn.execute(
                "SELECT shares_outstanding FROM latest_fundamentals WHERE ticker=?", (t,)
            ).fetchone()[0] if conn.execute(
                "SELECT 1 FROM latest_fundamentals WHERE ticker=?", (t,)).fetchone() else None, "{:,.0f}")),
            ("Currency", g("currency") or "TZS"),
        ])
        coverage = _card([
            ("Analyst coverage", "None published for DSE stocks"),
            ("Funding context", "Equity/assets (bank leverage)"),
            ("", _fmt(conn.execute(
                "SELECT total_equity/total_assets*100 FROM latest_fundamentals WHERE ticker=?", (t,)
            ).fetchone()[0] if conn.execute(
                "SELECT 1 FROM latest_fundamentals WHERE ticker=?", (t,)).fetchone() else None, "{:,.1f}%")),
        ])
        note = g("note")
        note_html = f'<p class="note">{note}</p>' if note else ""
        sections += f"""
        <section id="s-{t}" class="stock" style="display:{'block' if i == 0 else 'none'}">
          <div class="head">
            <div><h1>{t}</h1>
            <div class="price">{_fmt(price, "{:,.0f} TZS")}
              <span class="{chg_cls}">{chg_txt}</span></div>
            <div class="sub">Close of {m.get('price_date') or '—'} · DSE</div></div>
          </div>
          <h2>Key statistics</h2>{stats}
          <h2>Market</h2>{mkt}
          <h2>Ownership</h2>{own}
          <h2>Dividends</h2>{divs}
          <h2>Analyst ratings</h2>{coverage}
          {note_html}
        </section>"""
    etfs_html = _etf_section(conn)
    today = datetime.date.today().isoformat()
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>DSE Tracker</title><style>
body{{background:#111;color:#eee;font-family:-apple-system,Helvetica,sans-serif;margin:0 auto;max-width:920px;padding:16px}}
h1{{margin:0;font-size:34px}} h2{{font-size:20px;margin:26px 0 8px}}
.card{{background:#1e1e1e;border-radius:12px;padding:8px 16px;margin-bottom:4px}}
.row{{display:flex;justify-content:space-between;padding:11px 0;border-bottom:1px solid #333;font-size:15px}}
.row:last-child{{border-bottom:none}}
.val{{font-weight:600}} .up{{color:#4caf50}} .down{{color:#f44336}}
.price{{font-size:24px;margin-top:6px}} .sub{{color:#999;font-size:13px}}
.tab{{background:#1e1e1e;color:#ccc;border:none;border-radius:20px;padding:8px 16px;margin:2px;cursor:pointer;font-size:14px}}
.cat{{background:#333;color:#ccc;border:none;border-radius:22px;padding:10px 22px;margin:2px 4px 12px 0;cursor:pointer;font-size:16px;font-weight:600}}
.cat.active{{background:#4caf50;color:#111}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}}
.fcard .row{{padding:8px 0;font-size:13.5px}}
.tab.active{{background:#4caf50;color:#111;font-weight:700}}
.note{{color:#f0ad4e;font-size:14px}}
.foot{{color:#777;font-size:12px;margin-top:30px}}
</style></head><body>
<h1 style="margin-bottom:10px">SokoPulse</h1>
<div class="nav">
  <button class="cat active" id="catbtn-stocks" onclick="selCat('stocks')">Stocks</button>
  <button class="cat" id="catbtn-funds" onclick="selCat('funds')">ETFs &amp; Funds</button>
</div>
<div id="cat-stocks">
  <div>{tabs}</div>
  {sections}
</div>
<div id="cat-funds" style="display:none">
{etfs_html}
</div>
<script>
function sel(t){{document.querySelectorAll('.stock').forEach(s=>s.style.display='none');
document.getElementById('s-'+t).style.display='block';
document.querySelectorAll('.tab').forEach(b=>b.classList.toggle('active',b.dataset.t===t));}}
function selCat(c){{document.getElementById('cat-stocks').style.display=c==='stocks'?'block':'none';
document.getElementById('cat-funds').style.display=c==='funds'?'block':'none';
document.getElementById('catbtn-stocks').classList.toggle('active',c==='stocks');
document.getElementById('catbtn-funds').classList.toggle('active',c==='funds');}}
</script>
</body></html>"""


def main():
    conn = db.connect()
    html = render(conn)
    out = os.environ.get("SOKOPULSE_DASHBOARD_PATH") or OUT
    with open(out, "w") as f:
        f.write(html)
    if not os.environ.get("SKIP_BROWSER"):
        webbrowser.open(f"file://{out}")
    print(f"Dashboard written to {out}")


if __name__ == "__main__":
    main()
