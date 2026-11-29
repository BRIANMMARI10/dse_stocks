import json
import urllib.request

SUMMARY_URL = "https://api.itrust.co.tz/api/market/summary"
GAINERS_LOSERS_URL = "https://api.itrust.co.tz/api/market/gainers-losers"
MARKET_REPORTS_URL = "https://api.itrust.co.tz/api/market-report"


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_summary():
    payload = _get_json(SUMMARY_URL)
    if not payload.get("success"):
        raise RuntimeError(f"iTrust API reported failure: {payload}")
    rows = []
    for rec in payload["data"]:
        rows.append(
            {
                "ticker": str(rec["Symbol"]).strip().upper(),
                "date": payload["tradeDate"],
                "open": rec.get("Open"),
                "high": rec.get("High"),
                "low": rec.get("Low"),
                "close": rec.get("Close"),
                "volume": None,
                "traded_value": rec.get("Turnover"),
                "bid": None,
                "bid_qty": None,
                "ask": None,
                "ask_qty": None,
                "change": rec.get("Change"),
            }
        )
    return rows


def fetch_market_reports():
    return _get_json(MARKET_REPORTS_URL)
