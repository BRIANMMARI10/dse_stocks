import datetime
import re
import time
import urllib.parse
import urllib.request

import pymupdf

from . import itrust_fetch


def _split_lines(value):
    return [part.strip() for part in re.split(r"\s*\n\s*", str(value or "")) if part.strip()]


def _numbers(value):
    text = str(value or "").replace(",", "")
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _aligned_numbers(value, count):
    lines = _split_lines(value)
    if len(lines) == count:
        out = []
        for line in lines:
            nums = _numbers(line)
            if not nums:
                return None
            out.append(nums[0])
        return out
    nums = _numbers(value)
    if len(nums) == count:
        return nums
    if count == 1 and nums:
        return [nums[0]]
    return None


def _last_numbers(value, count):
    lines = _split_lines(value)
    if len(lines) == count:
        out = []
        for line in lines:
            nums = _numbers(line)
            if not nums:
                return None
            out.append(nums[-1])
        return out
    nums = _numbers(value)
    if count == 1 and nums:
        return [nums[-1]]
    return None


def _paired_numbers(value, count):
    lines = _split_lines(value)
    if len(lines) == count:
        opens, closes = [], []
        for line in lines:
            nums = _numbers(line)
            if len(nums) < 2:
                return None
            opens.append(nums[0])
            closes.append(nums[1])
        return opens, closes
    nums = _numbers(value)
    if count == 1 and len(nums) >= 2:
        return [nums[0]], [nums[1]]
    if count > 1 and len(nums) == count * 2:
        return nums[0::2], nums[1::2]
    return None


def _rows_from_table(row, known_tickers):
    tickers = [t.upper() for t in _split_lines(row[0]) if t.upper() in known_tickers]
    if not tickers or len(row) not in (6, 7):
        return []
    count = len(tickers)
    width = len(row)
    opens = closes = volumes = turnovers = None
    if width == 7:
        opens = _aligned_numbers(row[1], count)
        closes = _aligned_numbers(row[2], count)
        volumes = _aligned_numbers(row[5], count)
        turnovers = _aligned_numbers(row[6], count)
    elif width == 6:
        opens = _aligned_numbers(row[1], count)
        closes = _aligned_numbers(row[2], count)
        volumes = _last_numbers(row[4], count)
        turnovers = _aligned_numbers(row[5], count)
    elif width == 5:
        pair = _paired_numbers(row[1], count)
        if pair:
            opens, closes = pair
        volumes = _aligned_numbers(row[3], count)
        turnovers = _aligned_numbers(row[4], count)
    if not opens or not closes:
        return []
    out = []
    for i, ticker in enumerate(tickers):
        def pick(values):
            return values[i] if values and i < len(values) else None
        out.append(
            {
                "ticker": ticker,
                "open": pick(opens),
                "high": None,
                "low": None,
                "close": pick(closes),
                "volume": pick(volumes),
                "traded_value": pick(turnovers),
                "bid": None,
                "bid_qty": None,
                "ask": None,
                "ask_qty": None,
            }
        )
    return out


def parse_pdf(data, known_tickers):
    known = {t.upper() for t in known_tickers}
    doc = pymupdf.open(stream=data, filetype="pdf")
    rows = []
    seen = set()
    for page in doc:
        for table in page.find_tables().tables:
            if table.col_count not in (6, 7):
                continue
            for row in table.extract():
                for rec in _rows_from_table(row, known):
                    key = rec["ticker"]
                    if key not in seen:
                        seen.add(key)
                        rows.append(rec)
    return rows


def _download(url):
    quoted = urllib.parse.quote(url, safe=":/?&=%")
    req = urllib.request.Request(quoted, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def _report_date(report):
    return datetime.datetime.strptime(report["date"], "%m/%d/%Y").date().isoformat()


def backfill_prices(conn, db_module, since=None, limit=None, force=False, sleep_seconds=0.05):
    reports = itrust_fetch.fetch_market_reports()
    by_date = {}
    for report in reports:
        try:
            date = _report_date(report)
        except (KeyError, ValueError):
            continue
        if since and date < since:
            continue
        by_date[date] = report
    dates = sorted(by_date)
    if limit is not None:
        dates = dates[-limit:]
    known = {
        row["ticker"]
        for row in conn.execute("SELECT DISTINCT ticker FROM prices")
    }
    if not known:
        known = {row["ticker"] for row in itrust_fetch.fetch_summary()}
    out = []
    imported = 0
    for date in dates:
        existing = conn.execute(
            "SELECT COUNT(*) AS n FROM prices WHERE date = ?", (date,)
        ).fetchone()["n"]
        if existing and not force:
            out.append(f"{date}: skipped, {existing} rows already present")
            continue
        report = by_date[date]
        data = None
        last_error = None
        for _ in range(2):
            try:
                data = _download(report["pdfUrl"])
                break
            except Exception as exc:
                last_error = exc
                time.sleep(0.5)
        if data is None:
            out.append(f"{date}: FAILED to download report ({last_error})")
            continue
        try:
            rows = parse_pdf(data, known)
        except Exception as exc:
            out.append(f"{date}: FAILED to parse report ({exc})")
            continue
        if not rows:
            out.append(f"{date}: no recognisable equity rows")
            continue
        for rec in rows:
            rec["date"] = date
            db_module.upsert_price(conn, rec)
        conn.commit()
        imported += len(rows)
        out.append(f"{date}: imported {len(rows)} tickers")
        if sleep_seconds:
            time.sleep(sleep_seconds)
    out.append(f"backfill complete: {imported} rows added across {len(dates)} reports")
    return out
