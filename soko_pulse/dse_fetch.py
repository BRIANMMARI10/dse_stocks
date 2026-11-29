import csv
import datetime
import io
import os
import re
import urllib.request

COLUMN_ALIASES = {
    "ticker": ["ticker", "symbol", "security", "stock", "code", "counter"],
    "open": ["open", "opening price", "o"],
    "high": ["high", "high price", "h"],
    "low": ["low", "low price", "l"],
    "close": ["close", "closing price", "last", "last traded price", "price", "c"],
    "volume": ["volume", "volume (shares)", "shares traded", "vol", "v"],
    "traded_value": ["traded value", "value", "turnover", "value (tzs)", "amount"],
    "bid": ["bid", "bid price", "best bid"],
    "bid_qty": ["bid size", "bid qty", "bid volume", "bid shares"],
    "ask": ["ask", "offer", "ask price", "offer price", "best offer"],
    "ask_qty": ["ask size", "offer size", "ask qty", "offer qty", "offer volume"],
}

NUM_RE = re.compile(r"[-+]?[\d,]*\.?\d+")


def to_number(value):
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "")
    m = NUM_RE.search(text)
    if not m:
        return None
    try:
        num = float(m.group())
    except ValueError:
        return None
    lowered = text.lower()
    if lowered.endswith("k"):
        num *= 1_000
    elif lowered.endswith("m"):
        num *= 1_000_000
    elif lowered.endswith("b"):
        num *= 1_000_000_000
    return num


def match_column(header):
    h = header.strip().lower()
    for field, aliases in COLUMN_ALIASES.items():
        if any(a == h or (len(a) > 3 and a in h) for a in aliases):
            return field
    return None


def parse_rows(headers, rows):
    mapping = {}
    for i, header in enumerate(headers):
        field = match_column(header)
        if field and field not in mapping:
            mapping[field] = i
    if "ticker" not in mapping or "close" not in mapping:
        raise ValueError(
            f"Could not identify ticker/close columns. Headers seen: {headers}. "
            "Adjust COLUMN_ALIASES in dse_fetch.py to match the report layout."
        )
    out = []
    for row in rows:
        if not row or not any(str(c or "").strip() for c in row):
            continue
        ticker = str(row[mapping["ticker"]]).strip().upper()
        if not ticker or len(ticker) > 10 or " " in ticker:
            continue
        rec = {"ticker": ticker, "open": None, "high": None, "low": None,
               "close": None, "volume": None, "traded_value": None,
               "bid": None, "bid_qty": None, "ask": None, "ask_qty": None}
        for field, idx in mapping.items():
            if field != "ticker":
                rec[field] = to_number(row[idx]) if idx < len(row) else None
        out.append(rec)
    return out


def parse_csv_report(path_or_text):
    if os.path.exists(path_or_text):
        with open(path_or_text, newline="", encoding="utf-8-sig") as f:
            content = f.read()
    elif "\n" not in path_or_text:
        raise FileNotFoundError(f"Report file not found: {path_or_text}")
    else:
        content = path_or_text
    lines = [ln for ln in content.splitlines() if ln.strip()]
    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    rows = list(reader)
    for i, row in enumerate(rows):
        if match_column(row[0]) == "ticker" or "ticker" in [c.strip().lower() for c in row]:
            return parse_rows(row, rows[i + 1:])
    raise ValueError("No header row found in report.")


def parse_xlsx_report(path):
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    for sheet in wb.sheetnames:
        ws = wb[sheet]
        rows = [[c for c in row] for row in ws.iter_rows(values_only=True)]
        for i, row in enumerate(rows):
            cells = [str(c).strip().lower() for c in row if c is not None]
            if any(c == "ticker" or c == "symbol" for c in cells):
                headers = [str(c) if c is not None else "" for c in row]
                return parse_rows(headers, rows[i + 1:])
    raise ValueError("No header row found in any sheet of the workbook.")


DSE_URLS = [
    "https://www.dse.co.tz/static/market_reports/dmr_{date:%d%m%Y}.xlsx",
    "https://www.dse.co.tz/static/market_reports/dmr_{date:%d%m%Y}.csv",
    "https://www.dse.co.tz/downloads/daily-market-report-{date:%Y-%m-%d}.xlsx",
]


def download_report(date=None, save_dir=None):
    date = date or datetime.date.today()
    last_err = None
    for template in DSE_URLS:
        url = template.format(date=date)
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
            if save_dir:
                os.makedirs(save_dir, exist_ok=True)
                fname = os.path.join(save_dir, f"dmr_{date:%Y-%m-%d}" + os.path.splitext(url)[1])
                with open(fname, "wb") as f:
                    f.write(data)
                return fname
            if url.endswith(".csv"):
                return parse_csv_report(data.decode("utf-8", errors="replace"))
            import tempfile

            tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
            tmp.write(data)
            tmp.close()
            rows = parse_xlsx_report(tmp.name)
            os.unlink(tmp.name)
            return rows
        except Exception as exc:
            last_err = exc
    raise RuntimeError(
        f"Could not download DSE report for {date}. "
        f"Last error: {last_err}. "
        "Download it manually from dse.co.tz and use import-report instead."
    )
