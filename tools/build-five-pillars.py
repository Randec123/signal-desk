#!/usr/bin/env python3
"""Build data/five-pillars.json for the WickHound Signals 5 Pillars tab.

Gates follow Ross Cameron's five pillars of stock selection as stated in
https://www.youtube.com/watch?v=su9N4hqxffM (Day 1 of the $2k Webull
small-account challenge, published Nov 30, 2026):

  1. Demand: up more than 10% on the day (6:08)
  2. Relative volume: at least 5x the 50-day average (6:14; 50-day at 3:49)
  3. News catalyst: a headline (6:14). Counted here if published since the
     prior regular-session close.
  4. Price: between $2 and $20 (6:25). The $1.50–$6 small-account preference
     (6:25–6:30) is a badge, not a hard gate.
  5. Float: under 20 million shares (6:30)

Free public data only: Finviz public screener (universe, float, volume),
Yahoo Finance predefined gainers screener, Yahoo chart (50-day average
volume), Yahoo Finance RSS headlines. No paid APIs.

  python3 tools/build-five-pillars.py
  python3 tools/build-five-pillars.py --out data/five-pillars.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from webull_quote import apply_chart_exchange  # noqa: E402
DEFAULT_OUT = ROOT / "data" / "five-pillars.json"
ET_ZONE = ZoneInfo("America/New_York")
UA = "Mozilla/5.0 (compatible; WickHoundSignals/1.0; +https://randec123.github.io/signal-desk/)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
TIMEOUT = 20
MAX_RETRIES = 3
PAGE_SLEEP = 0.35
ITEM_SLEEP = 0.12

DEMAND_MIN_PCT = 10.0  # "up more than 10% on the day"
RVOL_MIN = 5.0
PRICE_MIN = 2.0
PRICE_MAX = 20.0
# Video (6:25): "I'd really prefer kind of more between like a $1.50 and $5, $6"
SMALL_PRICE_MIN = 1.5
SMALL_PRICE_MAX = 6.0
FLOAT_MAX_M = 20.0

VIDEO = {
    "id": "su9N4hqxffM",
    "title": "DAY 1 of My New Small Account Challenge ($2k Webull Account)",
    "channel": "Ross Cameron - Warrior Trading",
    "url": "https://www.youtube.com/watch?v=su9N4hqxffM",
}

# Common US market holidays 2025–2027 (weekdays). Weekends are skipped separately.
HOLIDAYS = {
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
    date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 4), date(2025, 9, 1),
    date(2025, 11, 27), date(2025, 12, 25),
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
    date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
    date(2027, 11, 25), date(2027, 12, 24),
}

GATES = {
    "demand": {
        "label": "Demand",
        "rule": "Up more than 10% on the day versus the prior regular-session close",
        "threshold": DEMAND_MIN_PCT,
        "videoTime": "6:08",
    },
    "rvol": {
        "label": "Relative volume",
        "rule": "At least 5x the 50-day average volume",
        "threshold": RVOL_MIN,
        "avg": "50-day",
        "videoTime": "6:14",
        "avgVideoTime": "3:49",
    },
    "news": {
        "label": "News catalyst",
        "rule": "A headline published since the prior regular-session close",
        "videoTime": "6:14",
    },
    "price": {
        "label": "Price range",
        "rule": "Between $2 and $20",
        "min": PRICE_MIN,
        "max": PRICE_MAX,
        "videoTime": "6:25",
        "smallAccountPrefer": {"min": SMALL_PRICE_MIN, "max": SMALL_PRICE_MAX, "videoTime": "6:25"},
    },
    "float": {
        "label": "Float",
        "rule": "Under 20 million shares",
        "maxMillion": FLOAT_MAX_M,
        "videoTime": "6:30",
    },
}

DISCLAIMER = (
    "Snapshot of public US-listed names, not a live feed and not financial advice. "
    "Ross often still trades a 4-out-of-5 name when the missing pillar is news."
)
SOURCE = (
    "Finviz public screener (universe, last price, session volume, reported float) "
    "plus Yahoo Finance day-gainers / small-cap-gainers screeners, Yahoo chart "
    "(50-day average volume, 2-year daily bars for the move-stage label, 200-day SMA, "
    "and closest daily resistance, and 2-year split events), "
    "and Yahoo Finance RSS headlines."
)

# A prior regular session is a "big-up day" if it closed up more than the demand
# pillar threshold, or opened more than that amount above the previous close (a gap up).
BIG_MOVE_PCT = DEMAND_MIN_PCT
GAP_UP_PCT = DEMAND_MIN_PCT
STAGE_RULE = {
    "rule": (
        "Day 1 move means the prior regular session was not a big-up day. "
        "A prior session counts as a big-up day if it closed up more than 10% versus "
        "the previous regular close, or opened more than 10% above that close (a gap up). "
        "Day 2 and Day 3 continuations count one or two consecutive prior big-up days. "
        "Three or more prior big-up days is Day 4+ extended. Premarket and after-hours "
        "are scored against completed regular-session daily bars only; today's in-progress "
        "session is always the current day of the move."
    ),
    "bigMovePct": BIG_MOVE_PCT,
    "gapUpPct": GAP_UP_PCT,
}

SPLIT_WINDOW_MONTHS = 12
STATE_DIR = ROOT / "state"
REVERSE_SPLIT_RULE = {
    "rule": (
        "A recent reverse split is a Yahoo chart split event in the last 12 months "
        "whose denominator is larger than its numerator (for example 1:10). "
        "The badge shows the ratio and date of the most recent one. Forward splits "
        "are ignored. Results are cached per session day."
    ),
    "windowMonths": SPLIT_WINDOW_MONTHS,
    "source": "yahoo-chart-splits",
}

SMA_PERIOD = 200
RESISTANCE_WINDOW_DAYS = 365
PIVOT_BARS = 5
LEVELS_RULE = {
    "sma200": {
        "rule": (
            "The daily 200 is the 200-day simple moving average of completed regular-session closes. "
            "The badge shows the level and whether the last price is above or below it, with the "
            "percent distance. Names with fewer than 200 daily bars on the current price scale "
            "(including after an unadjusted reverse-split gap in the Yahoo history) are tagged n/a."
        ),
        "period": SMA_PERIOD,
        "source": "yahoo-chart-daily",
    },
    "resistance": {
        "rule": (
            "Closest daily resistance is the nearest confirmed prior daily swing high "
            "(a pivot high with 5 bars on each side) above the last price, looking back about one year. "
            "If none of those pivots stand above price, the 52-week high is used. "
            "If the last price is at or above every swing high and the 52-week high, "
            "the badge is At highs / none above."
        ),
        "pivotBars": PIVOT_BARS,
        "windowDays": RESISTANCE_WINDOW_DAYS,
        "source": "yahoo-chart-daily",
    },
}


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def now_et() -> datetime:
    return datetime.now(ET_ZONE)


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def previous_trading_day(d: date) -> date:
    x = d - timedelta(days=1)
    while not is_trading_day(x):
        x -= timedelta(days=1)
    return x


def format_asof(dt: datetime) -> str:
    hour = dt.strftime("%I").lstrip("0")
    return f"{hour}{dt.strftime(':%M %p')} ET, {dt.strftime('%b')} {dt.day}, {dt.year}"


def format_time_et(dt: datetime) -> str:
    hour = dt.strftime("%I").lstrip("0")
    return f"{hour}{dt.strftime(':%M %p')} ET"


def session_info(now: datetime) -> dict:
    d = now.date()
    hm = now.hour * 60 + now.minute
    if is_trading_day(d) and 4 * 60 <= hm < 9 * 60 + 30:
        window = "premarket"
        session_date = d
    elif is_trading_day(d) and 9 * 60 + 30 <= hm < 16 * 60:
        window = "regular"
        session_date = d
    elif is_trading_day(d) and 16 * 60 <= hm < 20 * 60:
        window = "after-hours"
        session_date = d
    else:
        window = "closed"
        if is_trading_day(d) and hm >= 20 * 60:
            session_date = d
        elif hm < 4 * 60:
            session_date = previous_trading_day(d)
        else:
            session_date = d if is_trading_day(d) else previous_trading_day(d)
    prior = previous_trading_day(session_date)
    prior_close = datetime(prior.year, prior.month, prior.day, 16, 0, tzinfo=ET_ZONE)
    return {
        "window": window,
        "sessionDate": session_date.isoformat(),
        "priorSessionDate": prior.isoformat(),
        "priorCloseISO": prior_close.isoformat(),
        "priorCloseET": format_asof(prior_close),
    }


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = TIMEOUT) -> bytes:
    hdrs = {
        "User-Agent": UA,
        "Accept": "application/json, application/rss+xml, text/xml, text/html, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        hdrs.update(headers)
    last: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            req = urllib.request.Request(url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            last = err
            if err.code in (429, 500, 502, 503, 504) and attempt + 1 < MAX_RETRIES:
                time.sleep(0.8 * (attempt + 1) * (2 if err.code == 429 else 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last = err
            time.sleep(0.4 * (attempt + 1))
    raise last  # type: ignore[misc]


def finviz_page(view: int, filt: str, start_row: int) -> dict:
    q = urllib.parse.urlencode({
        "v": str(view),
        "f": filt,
        "ft": "4",
        "o": "-change",
        "r": str(start_row),
    })
    url = "https://finviz.com/screener/stocks?" + q
    raw = http_get(url, headers={"User-Agent": BROWSER_UA, "Referer": "https://finviz.com/"})
    txt = raw.decode("utf-8", "replace")
    for m in re.finditer(r"<script[^>]*>(.*?)</script>", txt, re.S):
        s = m.group(1).strip()
        if s.startswith("{") and "screenerType" in s and '"data"' in s:
            return json.loads(s)
    raise RuntimeError("Finviz page had no screener JSON: " + url)


def finviz_all(view: int, filt: str) -> list[dict]:
    rows: list[dict] = []
    start = 1
    total = None
    while True:
        data = finviz_page(view, filt, start)
        chunk = (data.get("data") or {}).get("rows") or []
        total = (data.get("data") or {}).get("totalCount")
        if not chunk:
            break
        rows.extend(chunk)
        eprint(f"finviz v{view} {len(rows)}/{total}")
        if total is not None and len(rows) >= total:
            break
        if len(chunk) < 10 and total is None:
            break
        start = len(rows) + 1
        time.sleep(PAGE_SLEEP)
    return rows


def parse_finviz_row(row: dict) -> dict | None:
    text = row.get("text") or {}
    nums = row.get("numbers") or {}
    ticker = (text.get("ticker") or "").strip().upper()
    if not ticker or not re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", ticker):
        return None
    stype = (text.get("securityType") or text.get("type") or "Stock").lower()
    if stype and stype not in ("stock", "adr"):
        return None
    out = {
        "ticker": ticker,
        "name": text.get("company") or ticker,
        "sector": text.get("sector") or None,
        "industry": text.get("industry") or text.get("cardIndustry") or None,
        "country": text.get("country") or None,
        "exchange": text.get("exchange") or None,
        "price": _f(nums.get("price")),
        "prevClose": _f(nums.get("prevClose")),
        "changePct": _f(nums.get("change")),
        "volume": _f(nums.get("volume")),
        "averageVolume": _f(nums.get("averageVolume")),
        "relativeVolume": _f(nums.get("relativeVolume")),
        "floatMillion": _f(nums.get("sharesFloat")),
        "sharesOutstandingM": _f(nums.get("sharesOutstanding2")),
        "source": "finviz",
    }
    if out["relativeVolume"] is None and out["volume"] and out["averageVolume"]:
        if out["averageVolume"] > 0:
            out["relativeVolume"] = out["volume"] / out["averageVolume"]
    return out


def _f(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n == n and n not in (float("inf"), float("-inf")) else None


def merge_finviz(rows_141: list[dict], rows_131: list[dict]) -> dict[str, dict]:
    by: dict[str, dict] = {}
    for row in rows_141 + rows_131:
        parsed = parse_finviz_row(row)
        if not parsed:
            continue
        cur = by.get(parsed["ticker"])
        if not cur:
            by[parsed["ticker"]] = parsed
            continue
        for k, v in parsed.items():
            if v is not None and (cur.get(k) is None or k in ("relativeVolume", "floatMillion", "averageVolume", "sharesOutstandingM", "exchange")):
                if k in ("relativeVolume", "floatMillion", "averageVolume", "sharesOutstandingM", "exchange") and v is not None:
                    cur[k] = v
                elif cur.get(k) is None:
                    cur[k] = v
        if cur.get("relativeVolume") is None and cur.get("volume") and cur.get("averageVolume"):
            if cur["averageVolume"] > 0:
                cur["relativeVolume"] = cur["volume"] / cur["averageVolume"]
    return by


def yahoo_screener(scr_id: str, count: int = 250) -> list[dict]:
    url = (
        "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"
        f"?formatted=false&lang=en-US&region=US&scrIds={urllib.parse.quote(scr_id)}&count={count}"
    )
    raw = http_get(url, headers={"User-Agent": BROWSER_UA})
    data = json.loads(raw)
    results = ((data.get("finance") or {}).get("result") or [])
    if not results:
        return []
    return results[0].get("quotes") or []


def ingest_yahoo_quotes(by: dict[str, dict], quotes: list[dict], window: str) -> None:
    for q in quotes:
        if (q.get("quoteType") or "").upper() != "EQUITY":
            continue
        ticker = (q.get("symbol") or "").strip().upper()
        if not ticker or not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", ticker):
            continue
        price, change, volume = session_quote(q, window)
        rec = by.get(ticker) or {
            "ticker": ticker,
            "name": q.get("shortName") or q.get("longName") or ticker,
            "sector": None,
            "industry": None,
            "country": None,
            "exchange": q.get("fullExchangeName") or q.get("exchange"),
            "price": None,
            "prevClose": _f(q.get("regularMarketPreviousClose")),
            "changePct": None,
            "volume": None,
            "averageVolume": _f(q.get("averageDailyVolume3Month") or q.get("averageDailyVolume10Day")),
            "relativeVolume": None,
            "floatMillion": None,
            "sharesOutstandingM": None,
            "source": "yahoo",
        }
        if rec.get("name") in (None, ticker):
            rec["name"] = q.get("shortName") or q.get("longName") or rec["name"]
        if rec.get("exchange") is None:
            rec["exchange"] = q.get("fullExchangeName") or q.get("exchange")
        if rec.get("prevClose") is None:
            rec["prevClose"] = _f(q.get("regularMarketPreviousClose"))
        # Prefer Yahoo session price/change when we are in pre/post, or when Finviz is missing.
        if price is not None and (rec.get("price") is None or window in ("premarket", "after-hours")):
            rec["price"] = price
        if change is not None and (rec.get("changePct") is None or window in ("premarket", "after-hours")):
            rec["changePct"] = change
        if volume is not None:
            # In regular / closed, Finviz volume is fine; fill if missing.
            if rec.get("volume") is None or window in ("premarket", "after-hours"):
                rec["volume"] = volume
        if rec.get("averageVolume") is None:
            rec["averageVolume"] = _f(q.get("averageDailyVolume3Month") or q.get("averageDailyVolume10Day"))
        so = _f(q.get("sharesOutstanding"))
        if so and rec.get("sharesOutstandingM") is None:
            rec["sharesOutstandingM"] = so / 1_000_000.0
        if rec.get("relativeVolume") is None and rec.get("volume") and rec.get("averageVolume"):
            if rec["averageVolume"] > 0:
                rec["relativeVolume"] = rec["volume"] / rec["averageVolume"]
        rec.setdefault("source", "yahoo")
        by[ticker] = rec


def session_quote(q: dict, window: str) -> tuple[float | None, float | None, float | None]:
    pre_px, pre_chg, pre_vol = _f(q.get("preMarketPrice")), _f(q.get("preMarketChangePercent")), _f(q.get("preMarketVolume"))
    post_px, post_chg, post_vol = _f(q.get("postMarketPrice")), _f(q.get("postMarketChangePercent")), _f(q.get("postMarketVolume"))
    reg_px, reg_chg, reg_vol = _f(q.get("regularMarketPrice")), _f(q.get("regularMarketChangePercent")), _f(q.get("regularMarketVolume"))
    full_chg = _f(q.get("fulldayChangePercent"))
    if window == "premarket" and pre_px is not None:
        return pre_px, pre_chg if pre_chg is not None else full_chg, pre_vol or reg_vol
    if window == "after-hours":
        # "On the day" is still the cash-session move; show the last extended print as price.
        px = post_px if post_px is not None else reg_px
        chg = reg_chg if reg_chg is not None else full_chg
        vol = reg_vol
        return px, chg, vol
    return reg_px, reg_chg if reg_chg is not None else full_chg, reg_vol


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def short_date(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}"


def _parse_split_events(events: dict | None) -> list[dict]:
    splits: list[dict] = []
    for item in (events or {}).values():
        if not isinstance(item, dict):
            continue
        num = item.get("numerator")
        den = item.get("denominator")
        ts = item.get("date")
        if num is None or den is None or ts is None:
            continue
        try:
            numerator = float(num)
            denominator = float(den)
            when = datetime.fromtimestamp(int(ts), tz=ET_ZONE).date()
        except (TypeError, ValueError, OSError):
            continue
        if numerator <= 0 or denominator <= 0:
            continue
        ratio = (item.get("splitRatio") or "").replace("/", ":").strip() or format_ratio(numerator, denominator)
        splits.append({
            "date": when,
            "numerator": numerator,
            "denominator": denominator,
            "ratio": ratio,
            "reverse": denominator > numerator,
        })
    splits.sort(key=lambda s: s["date"])
    return splits


def _with_splits(bars: list[dict], splits: list[dict], exchange: str | None = None) -> list[dict]:
    class _Bars(list):
        pass
    out = _Bars(bars)
    out.splits = splits
    out.exchange = exchange
    return out


def fetch_yahoo_daily(ticker: str) -> list[dict]:
    """Daily OHLCV bars from Yahoo chart (about 2 years of regular sessions)."""
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(ticker)
        + "?interval=1d&range=2y&events=splits"
    )
    raw = http_get(url, headers={"User-Agent": BROWSER_UA})
    data = json.loads(raw)
    result = ((data.get("chart") or {}).get("result") or [None])[0]
    if not result:
        return _with_splits([], [])
    meta = result.get("meta") or {}
    exchange = meta.get("fullExchangeName") or meta.get("exchangeName")
    ts = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []
    bars: list[dict] = []
    seen: set[date] = set()
    for i, t in enumerate(ts):
        if i >= len(closes) or closes[i] is None:
            continue
        d = datetime.fromtimestamp(t, tz=ET_ZONE).date()
        if d in seen:
            continue
        seen.add(d)
        vol = vols[i] if i < len(vols) else None
        bars.append({
            "date": d,
            "open": float(opens[i]) if i < len(opens) and opens[i] is not None else None,
            "high": float(highs[i]) if i < len(highs) and highs[i] is not None else None,
            "low": float(lows[i]) if i < len(lows) and lows[i] is not None else None,
            "close": float(closes[i]),
            "volume": float(vol) if vol not in (None, 0) else None,
        })
    bars.sort(key=lambda b: b["date"])
    splits = _parse_split_events(((result.get("events") or {}).get("splits")) or {})
    return _with_splits(bars, splits, exchange)


def avg50_from_bars(bars: list[dict], today: date) -> tuple[float | None, float | None]:
    """Return (today's daily volume if present, 50-day average of prior completed days)."""
    completed: list[float] = []
    today_vol = None
    for bar in bars:
        vol = bar.get("volume")
        if vol in (None, 0):
            continue
        d = bar["date"]
        if d == today:
            today_vol = float(vol)
        elif d < today:
            completed.append(float(vol))
    if len(completed) < 5:
        return today_vol, (sum(completed) / len(completed) if completed else None)
    window = completed[-50:]
    return today_vol, sum(window) / len(window)


def yahoo_avg50(ticker: str) -> tuple[float | None, float | None]:
    """Return (today's daily volume if present, 50-day average of prior completed days)."""
    return avg50_from_bars(fetch_yahoo_daily(ticker), now_et().date())


def _bar_move(prev_close: float | None, bar: dict) -> dict | None:
    close = bar.get("close")
    if prev_close in (None, 0) or close is None:
        return None
    change = round((float(close) / float(prev_close) - 1.0) * 100.0, 2)
    open_px = bar.get("open")
    gap = None if open_px in (None, 0) else round((float(open_px) / float(prev_close) - 1.0) * 100.0, 2)
    qualifies = change > BIG_MOVE_PCT or (gap is not None and gap > GAP_UP_PCT)
    return {
        "date": bar["date"],
        "changePct": change,
        "gapPct": gap,
        "qualifies": qualifies,
    }


def _fmt_move(mv: dict) -> str:
    gap = mv.get("gapPct")
    gap_txt = f", gap {gap:+.1f}%" if gap is not None else ""
    return f"{short_date(mv['date'])} {mv['changePct']:+.1f}%{gap_txt}"


def _serialize_moves(moves: list[dict]) -> list[dict]:
    out = []
    for mv in moves:
        d = mv["date"]
        out.append({
            "date": d.isoformat() if hasattr(d, "isoformat") else str(d),
            "changePct": round(float(mv["changePct"]), 2),
            "gapPct": None if mv.get("gapPct") is None else round(float(mv["gapPct"]), 2),
            "qualifies": bool(mv.get("qualifies")),
        })
    return out


def classify_stage(bars: list[dict] | None, session_date: date | str, available: bool = True) -> dict:
    """Label today as Day 1, a Day 2/3 continuation, or Day 4+ extended.

    Counts consecutive qualifying regular sessions immediately before session_date.
    Today (including premarket and after-hours) is always the current day of the move.
    """
    session = _as_date(session_date)

    def pack(day_count: int | None, basis: str, prior_moves: list[dict], unknown: bool = False) -> dict:
        if unknown or day_count is None:
            return {
                "dayCount": None,
                "label": "Unknown",
                "shortLabel": "Unknown",
                "basis": basis,
                "priorMoves": _serialize_moves(prior_moves),
            }
        if day_count <= 1:
            label, short, day_count = "Day 1 move", "Day 1", 1
        elif day_count == 2:
            label, short = "Day 2 continuation", "Day 2"
        elif day_count == 3:
            label, short = "Day 3 continuation", "Day 3"
        else:
            label, short = "Day 4+ extended", "Day 4+"
        return {
            "dayCount": day_count,
            "label": label,
            "shortLabel": short,
            "basis": basis,
            "priorMoves": _serialize_moves(prior_moves),
        }

    if not available or bars is None:
        return pack(None, "Daily bars were unavailable.", [], unknown=True)

    ordered = sorted(
        (b for b in bars if b.get("date") is not None and b.get("close") is not None),
        key=lambda b: b["date"],
    )
    if not ordered:
        return pack(None, "Daily bars were unavailable.", [], unknown=True)

    prior_bars = [b for b in ordered if b["date"] < session]
    if not prior_bars:
        return pack(
            1,
            "No prior regular session in the daily history; treated as the first day of the move.",
            [],
        )

    moves: list[dict] = []
    for i, bar in enumerate(ordered):
        if bar["date"] >= session:
            break
        if i == 0:
            continue
        mv = _bar_move(ordered[i - 1].get("close"), bar)
        if mv:
            moves.append(mv)

    if not moves:
        last = prior_bars[-1]
        return pack(
            1,
            f"Prior session {short_date(last['date'])} has no previous close to measure against; "
            "treated as the first day of the move.",
            [],
        )

    consec: list[dict] = []
    for mv in reversed(moves):
        if mv["qualifies"]:
            consec.append(mv)
        else:
            break
    last = moves[-1]
    if not consec:
        basis = (
            f"Prior session {_fmt_move(last)} was under the +{BIG_MOVE_PCT:.0f}% demand threshold "
            f"and was not a gap up of more than {GAP_UP_PCT:.0f}%."
        )
        return pack(1, basis, [last])

    chron = list(reversed(consec))
    day_count = len(consec) + 1
    n = len(consec)
    noun = "day" if n == 1 else "days"
    basis = (
        f"Continuing after {n} consecutive prior big-up {noun}: "
        + "; ".join(_fmt_move(mv) for mv in chron)
        + "."
    )
    return pack(day_count, basis, chron)


def attach_stage(row: dict, bars: list[dict] | None, session_date: date | str, available: bool = True) -> dict:
    row["stage"] = classify_stage(bars, session_date, available=available)
    return row


def split_window_start(session_date: date | str, months: int = SPLIT_WINDOW_MONTHS) -> date:
    session = _as_date(session_date)
    year = session.year
    month = session.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = session.day
    for last in (31, 30, 29, 28):
        try:
            return date(year, month, min(day, last))
        except ValueError:
            continue
    return date(year, month, 1)


def splits_cache_path(session_date: date | str) -> Path:
    return STATE_DIR / f"pillars-splits-{_as_date(session_date).isoformat()}.json"


def load_splits_cache(session_date: date | str) -> dict[str, dict]:
    path = splits_cache_path(session_date)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as err:
        eprint(f"ignored unreadable {path.name}: {err}")
        return {}
    if not isinstance(data, dict):
        return {}
    if data.get("windowMonths") not in (None, SPLIT_WINDOW_MONTHS):
        return {}
    out: dict[str, dict] = {}
    for ticker, rec in (data.get("tickers") or {}).items():
        if isinstance(rec, dict) and "recent" in rec:
            out[str(ticker).upper()] = rec
    return out


def save_splits_cache(session_date: date | str, cache: dict[str, dict], now: datetime | None = None) -> None:
    now = now or now_et()
    payload = {
        "sessionDate": _as_date(session_date).isoformat(),
        "windowMonths": SPLIT_WINDOW_MONTHS,
        "updatedET": format_asof(now),
        "updatedISO": now.isoformat(),
        "tickers": {
            ticker: rec
            for ticker, rec in sorted(cache.items())
            if isinstance(rec, dict) and "recent" in rec
        },
    }
    path = splits_cache_path(session_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def format_ratio(numerator, denominator) -> str:
    def fmt(value) -> str:
        num = float(value)
        if num.is_integer():
            return str(int(num))
        return f"{num:.4f}".rstrip("0").rstrip(".")
    return f"{fmt(numerator)}:{fmt(denominator)}"


def format_split_date(value: date, session: date) -> str:
    if value.year == session.year:
        return f"{value.strftime('%b')} {value.day}"
    return f"{value.strftime('%b')} {value.day}, {value.year}"


def fetch_yahoo_splits(ticker: str) -> list[dict]:
    """Split events from the Yahoo chart API (2-year range, filtered later)."""
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(ticker)
        + "?interval=1d&range=2y&events=splits"
    )
    raw = http_get(url, headers={"User-Agent": BROWSER_UA})
    data = json.loads(raw)
    result = ((data.get("chart") or {}).get("result") or [None])[0]
    if not result:
        return []
    events = (result.get("events") or {}).get("splits") or {}
    splits: list[dict] = []
    for item in events.values():
        if not isinstance(item, dict):
            continue
        num = item.get("numerator")
        den = item.get("denominator")
        ts = item.get("date")
        if num is None or den is None or ts is None:
            continue
        try:
            numerator = float(num)
            denominator = float(den)
            when = datetime.fromtimestamp(int(ts), tz=ET_ZONE).date()
        except (TypeError, ValueError, OSError):
            continue
        if numerator <= 0 or denominator <= 0:
            continue
        ratio = (item.get("splitRatio") or "").replace("/", ":").strip() or format_ratio(numerator, denominator)
        splits.append({
            "date": when,
            "numerator": numerator,
            "denominator": denominator,
            "ratio": ratio,
            "reverse": denominator > numerator,
        })
    splits.sort(key=lambda s: s["date"])
    return splits


def unknown_reverse_split(reason: str | None = None) -> dict:
    return {
        "recent": None,
        "label": "R/S unknown",
        "shortLabel": "R/S ?",
        "ratio": None,
        "numerator": None,
        "denominator": None,
        "date": None,
        "dateLabel": None,
        "windowMonths": SPLIT_WINDOW_MONTHS,
        "basis": reason or "Split events were unavailable.",
        "source": "yahoo-chart-splits",
    }


def _int_if_whole(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return value
    return int(num) if num.is_integer() else num


def classify_reverse_split(splits: list[dict] | None, session_date: date | str, available: bool = True) -> dict:
    session = _as_date(session_date)
    if not available or splits is None:
        return unknown_reverse_split("Split events were unavailable.")
    start = split_window_start(session)
    recent = [
        s for s in splits
        if s.get("reverse") and s.get("date") is not None and start <= _as_date(s["date"]) <= session
    ]
    if not recent:
        return {
            "recent": False,
            "label": "No recent R/S",
            "shortLabel": "No R/S",
            "ratio": None,
            "numerator": None,
            "denominator": None,
            "date": None,
            "dateLabel": None,
            "windowMonths": SPLIT_WINDOW_MONTHS,
            "basis": (
                f"No reverse split in the {SPLIT_WINDOW_MONTHS} months through "
                f"{short_date(session)}, {session.year}."
            ),
            "source": "yahoo-chart-splits",
        }
    last = max(recent, key=lambda s: _as_date(s["date"]))
    when = _as_date(last["date"])
    ratio = last.get("ratio") or format_ratio(last["numerator"], last["denominator"])
    date_label = format_split_date(when, session)
    n_extra = len(recent) - 1
    basis = (
        f"Most recent reverse split in the past {SPLIT_WINDOW_MONTHS} months: "
        f"{ratio} on {date_label}."
    )
    if n_extra:
        basis += f" {n_extra} earlier reverse split{'s' if n_extra != 1 else ''} in the same window."
    return {
        "recent": True,
        "label": f"R/S {ratio} on {date_label}",
        "shortLabel": f"R/S {ratio}",
        "ratio": ratio,
        "numerator": _int_if_whole(last["numerator"]),
        "denominator": _int_if_whole(last["denominator"]),
        "date": when.isoformat(),
        "dateLabel": date_label,
        "windowMonths": SPLIT_WINDOW_MONTHS,
        "basis": basis,
        "source": "yahoo-chart-splits",
    }


def resolve_reverse_split(ticker: str, session_date: date | str, cache: dict[str, dict]) -> dict:
    key = (ticker or "").upper()
    cached = cache.get(key)
    if isinstance(cached, dict) and "recent" in cached and cached.get("windowMonths") in (None, SPLIT_WINDOW_MONTHS):
        return cached
    try:
        info = classify_reverse_split(fetch_yahoo_splits(ticker), session_date, available=True)
    except Exception as err:
        eprint(f"splits {key}: {err}")
        info = unknown_reverse_split(str(err))
    if key:
        cache[key] = info
    return info


def attach_reverse_split(row: dict, ticker: str, session_date: date | str, cache: dict[str, dict]) -> dict:
    row["reverseSplit"] = resolve_reverse_split(ticker, session_date, cache)
    return row



def format_level_px(price) -> str:
    if price is None:
        return "n/a"
    try:
        value = float(price)
    except (TypeError, ValueError):
        return "n/a"
    if abs(value) >= 1:
        return f"${value:.2f}"
    if abs(value) >= 0.1:
        return f"${value:.3f}"
    return f"${value:.4f}"


def format_dist_pct(pct) -> str:
    return f"{float(pct):+.1f}%"


def last_completed_session_date(session_date: date | str, window: str | None) -> date:
    session = _as_date(session_date)
    if window in ("premarket", "regular"):
        return previous_trading_day(session)
    return session


def _sorted_ohlc(bars: list[dict] | None) -> list[dict]:
    if not bars:
        return []
    return sorted((b for b in bars if b.get("date") is not None), key=lambda b: b["date"])


# A one-day close change this large is treated as a price-scale break (unadjusted
# reverse-split history on Yahoo), not a tradable session, unless noted below.
SCALE_BREAK_ALWAYS = 10.0
SCALE_BREAK_WITH_SPLIT = 5.0
SCALE_BREAK_SPLIT_WINDOW_DAYS = 21


def last_same_scale_start(
    bars: list[dict] | None,
    as_of: date | str,
    splits: list[dict] | None = None,
    last_price=None,
) -> date | None:
    """First session of the current price scale, or None if the whole series is usable.

    Yahoo daily bars for frequent reverse-split names are often left unadjusted, so a
    raw 200-day SMA would mix pre-split prices of hundreds of dollars with a $2 last
    price. A scale break is:
      * a day-to-day close change of 10x or more, or of 5x or more when a reverse split
        falls within 21 calendar days (the first session *after* that jump is used, so a
        transition bar with an old-scale high is dropped);
      * or leftover pre-split closes still in the history after a 1:5 or larger reverse
        split, even when Yahoo did not print a one-day gap at the official split date.
    """
    as_of_d = _as_date(as_of)
    ordered = [
        b for b in _sorted_ohlc(bars)
        if _as_date(b["date"]) <= as_of_d and b.get("close") not in (None, 0)
    ]
    if not ordered:
        return None
    if splits is None:
        splits = getattr(bars, "splits", None) or []
    split_dates = [
        _as_date(s["date"]) for s in splits
        if s.get("date") is not None and s.get("reverse")
    ]
    starts: list[date] = []

    break_idx = 0
    for i in range(1, len(ordered)):
        prev = float(ordered[i - 1]["close"])
        cur = float(ordered[i]["close"])
        if prev <= 0 or cur <= 0:
            continue
        ratio = max(prev, cur) / min(prev, cur)
        nearby = any(
            abs((ordered[i]["date"] - sd).days) <= SCALE_BREAK_SPLIT_WINDOW_DAYS
            or abs((ordered[i - 1]["date"] - sd).days) <= SCALE_BREAK_SPLIT_WINDOW_DAYS
            for sd in split_dates
        )
        if ratio >= SCALE_BREAK_ALWAYS or (ratio >= SCALE_BREAK_WITH_SPLIT and nearby):
            break_idx = i
    if break_idx:
        # Prefer the session after the jump; the jump bar's high is often still old-scale.
        idx = break_idx + 1 if break_idx + 1 < len(ordered) else break_idx
        starts.append(_as_date(ordered[idx]["date"]))

    try:
        px = float(last_price) if last_price is not None else float(ordered[-1]["close"])
    except (TypeError, ValueError):
        px = float(ordered[-1]["close"])
    if px > 0:
        for split in splits:
            if not split.get("reverse") or split.get("date") is None:
                continue
            try:
                num = float(split["numerator"])
                den = float(split["denominator"])
            except (TypeError, ValueError, KeyError):
                continue
            if num <= 0 or den / num < 5:
                continue
            factor = den / num
            max_close = max(float(b["close"]) for b in ordered)
            # Fully adjusted (or no leftover pre-split prices): the window high stays
            # well below last price times the split factor. The 2x cushion avoids
            # treating a real runner spike as unadjusted pre-split history.
            if max_close <= px * factor * 2.0:
                continue
            # Current scale begins after the last close that is still closer to the
            # pre-split regime (geometric midpoint of last price and last * factor).
            old_level = px * (factor ** 0.5)
            last_old_idx = None
            for i, bar in enumerate(ordered):
                if float(bar["close"]) >= old_level:
                    last_old_idx = i
            if last_old_idx is None or last_old_idx + 1 >= len(ordered):
                continue
            starts.append(_as_date(ordered[last_old_idx + 1]["date"]))

    return max(starts) if starts else None


def bars_on_current_scale(
    bars: list[dict] | None,
    as_of: date | str,
    splits: list[dict] | None = None,
    last_price=None,
) -> tuple[list[dict], date | None]:
    start = last_same_scale_start(bars, as_of, splits=splits, last_price=last_price)
    ordered = _sorted_ohlc(bars)
    if start is None:
        return ordered, None
    return [b for b in ordered if _as_date(b["date"]) >= start], start


def classify_sma200(
    bars: list[dict] | None,
    session_date: date | str,
    last_price,
    window: str | None = None,
    available: bool = True,
) -> dict:
    period = SMA_PERIOD

    def pack(
        *,
        usable: bool,
        value=None,
        relation: str | None = None,
        distance_pct=None,
        bars_used: int = 0,
        last_close_date: date | None = None,
        label: str,
        short: str,
        basis: str,
    ) -> dict:
        above = None if relation is None else relation != "below"
        return {
            "available": usable,
            "value": None if value is None else round(float(value), 4),
            "above": above,
            "relation": relation,
            "distancePct": None if distance_pct is None else round(float(distance_pct), 2),
            "barsUsed": bars_used,
            "period": period,
            "asOf": last_close_date.isoformat() if last_close_date else None,
            "label": label,
            "shortLabel": short,
            "basis": basis,
            "source": "yahoo-chart-daily",
        }

    if not available or bars is None:
        return pack(usable=False, label="200 SMA n/a", short="200 n/a", basis="Daily bars were unavailable.")
    if last_price is None:
        return pack(usable=False, label="200 SMA n/a", short="200 n/a", basis="Last price was unavailable.")

    last_complete = last_completed_session_date(session_date, window)
    scaled, scale_start = bars_on_current_scale(bars, last_complete, last_price=last_price)
    closes: list[tuple[date, float]] = []
    for bar in scaled:
        if bar["date"] <= last_complete and bar.get("close") is not None:
            closes.append((_as_date(bar["date"]), float(bar["close"])))
    if len(closes) < period:
        noun = "bar" if len(closes) == 1 else "bars"
        if scale_start:
            basis = (
                f"Only {len(closes)} completed daily {noun} on the current price scale "
                f"(since {short_date(scale_start)}, {scale_start.year}, after a large reverse-split "
                f"or unadjusted data gap); {period} are required."
            )
        else:
            basis = f"Only {len(closes)} completed daily {noun} available; {period} are required."
        return pack(
            usable=False,
            bars_used=len(closes),
            last_close_date=closes[-1][0] if closes else None,
            label="200 SMA n/a",
            short="200 n/a",
            basis=basis,
        )

    window_closes = closes[-period:]
    sma = sum(close for _, close in window_closes) / period
    price = float(last_price)
    dist = (price / sma - 1.0) * 100.0
    px = format_level_px(sma)
    last_px = format_level_px(price)
    as_of = window_closes[-1][0]
    first = window_closes[0][0]
    if abs(price - sma) < 1e-9 or abs(dist) < 0.05:
        relation = "at"
        dist = 0.0
        label = f"At 200 SMA {px}"
        short = f"200 {px} 0%"
        rel_txt = "at the level."
    elif price > sma:
        relation = "above"
        label = f"Above 200 SMA {px} ({format_dist_pct(dist)})"
        short = f"200 {px} {format_dist_pct(dist)}"
        rel_txt = f"above the level by {format_dist_pct(dist)}."
    else:
        relation = "below"
        label = f"Below 200 SMA {px} ({format_dist_pct(dist)})"
        short = f"200 {px} {format_dist_pct(dist)}"
        rel_txt = f"below the level by {format_dist_pct(dist)}."
    basis = (
        f"Daily {period}-day SMA of completed regular-session closes from "
        f"{short_date(first)}, {first.year} through {short_date(as_of)}, {as_of.year} ({px}). "
        f"Last price {last_px} is {rel_txt}"
    )
    return pack(
        usable=True,
        value=sma,
        relation=relation,
        distance_pct=dist,
        bars_used=period,
        last_close_date=as_of,
        label=label,
        short=short,
        basis=basis,
    )


def find_pivot_highs(bars: list[dict], left: int = PIVOT_BARS, right: int = PIVOT_BARS) -> list[dict]:
    """Confirmed daily swing highs: high strictly greater than `left`/`right` neighbors."""
    ordered = [b for b in _sorted_ohlc(bars) if b.get("high") is not None]
    out: list[dict] = []
    for i, bar in enumerate(ordered):
        if i < left or i + right >= len(ordered):
            continue
        high = float(bar["high"])
        left_ok = all(high > float(ordered[j]["high"]) for j in range(i - left, i))
        right_ok = all(high > float(ordered[j]["high"]) for j in range(i + 1, i + right + 1))
        if left_ok and right_ok:
            out.append({"date": _as_date(bar["date"]), "price": high, "kind": "swing-high"})
    return out


def year_range_high(bars: list[dict], as_of: date, lookback_days: int = RESISTANCE_WINDOW_DAYS) -> dict | None:
    start = as_of - timedelta(days=lookback_days)
    best = None
    for bar in _sorted_ohlc(bars):
        d = _as_date(bar["date"])
        high = bar.get("high")
        if high is None or d < start or d > as_of:
            continue
        high = float(high)
        if best is None or high > best["price"] or (high == best["price"] and d > best["date"]):
            best = {"date": d, "price": high, "kind": "52-week-high"}
    return best


def classify_resistance(
    bars: list[dict] | None,
    session_date: date | str,
    last_price,
    window: str | None = None,
    available: bool = True,
) -> dict:
    def pack(
        *,
        usable: bool,
        kind: str | None = None,
        value=None,
        when: date | None = None,
        session: date | None = None,
        distance_pct=None,
        year_high=None,
        year_high_date: date | None = None,
        label: str,
        short: str,
        basis: str,
    ) -> dict:
        return {
            "available": usable,
            "kind": kind,
            "value": None if value is None else round(float(value), 4),
            "date": when.isoformat() if when else None,
            "dateLabel": format_split_date(when, session) if when and session else None,
            "distancePct": None if distance_pct is None else round(float(distance_pct), 2),
            "yearHigh": None if year_high is None else round(float(year_high), 4),
            "yearHighDate": year_high_date.isoformat() if year_high_date else None,
            "label": label,
            "shortLabel": short,
            "basis": basis,
            "source": "yahoo-chart-daily",
        }

    session = _as_date(session_date)
    if not available or bars is None:
        return pack(usable=False, session=session, label="Resistance n/a", short="Res n/a", basis="Daily bars were unavailable.")
    if last_price is None:
        return pack(usable=False, session=session, label="Resistance n/a", short="Res n/a", basis="Last price was unavailable.")

    price = float(last_price)
    last_px = format_level_px(price)
    as_of = session
    start = as_of - timedelta(days=RESISTANCE_WINDOW_DAYS)
    ordered, scale_start = bars_on_current_scale(bars, as_of, last_price=last_price)
    if scale_start and scale_start > start:
        start = scale_start
    if not any(b.get("high") is not None and start <= _as_date(b["date"]) <= as_of for b in ordered):
        return pack(
            usable=False,
            session=session,
            label="Resistance n/a",
            short="Res n/a",
            basis="No daily highs were available in the past year.",
        )

    yhigh = year_range_high(ordered, as_of, lookback_days=max(1, (as_of - start).days))
    # year_range_high uses lookback from as_of, so pass days covering start..as_of
    pivots = [p for p in find_pivot_highs(ordered) if start <= p["date"] <= as_of]
    high_name = "52-week high"
    if scale_start and scale_start > as_of - timedelta(days=RESISTANCE_WINDOW_DAYS):
        high_name = f"high since {format_split_date(scale_start, session)}"
    above = [p for p in pivots if p["price"] > price]
    if above:
        pick = min(above, key=lambda p: (p["price"], p["date"]))
        dist = (pick["price"] / price - 1.0) * 100.0
        px = format_level_px(pick["price"])
        date_label = format_split_date(pick["date"], session)
        return pack(
            usable=True,
            kind="swing-high",
            value=pick["price"],
            when=pick["date"],
            session=session,
            distance_pct=dist,
            year_high=None if yhigh is None else yhigh["price"],
            year_high_date=None if yhigh is None else yhigh["date"],
            label=f"Res {px} ({date_label}, {format_dist_pct(dist)})",
            short=f"Res {px} {format_dist_pct(dist)}",
            basis=(
                f"Nearest confirmed daily swing high (high greater than the {PIVOT_BARS} sessions "
                f"on each side) above last price {last_px}, from the past year: "
                f"{px} on {date_label} ({format_dist_pct(dist)} away)."
            ),
        )
    if yhigh and yhigh["price"] > price:
        dist = (yhigh["price"] / price - 1.0) * 100.0
        px = format_level_px(yhigh["price"])
        date_label = format_split_date(yhigh["date"], session)
        if high_name.startswith("high since") and date_label in high_name:
            long_label = f"Res {px} ({high_name}, {format_dist_pct(dist)})"
        elif high_name.startswith("high since"):
            long_label = f"Res {px} ({high_name}, {date_label}, {format_dist_pct(dist)})"
        else:
            long_label = f"Res {px} ({high_name} {date_label}, {format_dist_pct(dist)})"
        return pack(
            usable=True,
            kind="52-week-high",
            value=yhigh["price"],
            when=yhigh["date"],
            session=session,
            distance_pct=dist,
            year_high=yhigh["price"],
            year_high_date=yhigh["date"],
            label=long_label,
            short=f"Res {px} {format_dist_pct(dist)}",
            basis=(
                f"No confirmed daily swing high in the past year stands above last price {last_px}. "
                f"Fallback is the {high_name}: {px} on {date_label} ({format_dist_pct(dist)} away)."
            ),
        )
    ypx = format_level_px(yhigh["price"]) if yhigh else None
    ydate = format_split_date(yhigh["date"], session) if yhigh else None
    if yhigh:
        basis = (
            f"Last price {last_px} is at or above every confirmed daily swing high and the "
            f"{high_name} ({ypx} on {ydate}) in the past year."
        )
    else:
        basis = f"Last price {last_px} is at or above every confirmed daily swing high in the past year."
    return pack(
        usable=True,
        kind="at-highs",
        value=None if yhigh is None else yhigh["price"],
        when=None if yhigh is None else yhigh["date"],
        session=session,
        distance_pct=None,
        year_high=None if yhigh is None else yhigh["price"],
        year_high_date=None if yhigh is None else yhigh["date"],
        label="At highs / none above",
        short="At highs",
        basis=basis,
    )


def attach_levels(
    row: dict,
    bars: list[dict] | None,
    session_date: date | str,
    window: str | None = None,
    available: bool = True,
) -> dict:
    price = row.get("price")
    row["sma200"] = classify_sma200(bars, session_date, price, window=window, available=available)
    row["resistance"] = classify_resistance(bars, session_date, price, window=window, available=available)
    return row


def parse_rss_date(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            if fmt.endswith("GMT") and raw.endswith("GMT"):
                return datetime.strptime(raw, fmt).replace(tzinfo=ZoneInfo("UTC")).astimezone(ET_ZONE)
            dt = datetime.strptime(raw, fmt)
            return dt.astimezone(ET_ZONE)
        except ValueError:
            continue
    return None


def fetch_news(ticker: str, limit: int = 8) -> list[dict]:
    url = (
        "https://feeds.finance.yahoo.com/rss/2.0/headline?s="
        + urllib.parse.quote(ticker)
        + "&region=US&lang=en-US"
    )
    try:
        raw = http_get(url, headers={"Accept": "application/rss+xml, application/xml, text/xml", "User-Agent": BROWSER_UA})
        root = ET.fromstring(raw)
    except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, urllib.error.HTTPError) as err:
        eprint(f"rss {ticker}: {err}")
        return []
    items: list[dict] = []
    for item in root.findall("./channel/item"):
        title = " ".join((item.findtext("title") or "").split())
        if not title:
            continue
        link = (item.findtext("link") or "").strip()
        pub = parse_rss_date(item.findtext("pubDate") or "")
        if pub is None:
            continue
        items.append({
            "headline": title,
            "url": link,
            "source": "Yahoo Finance",
            "timeET": format_time_et(pub),
            "timeISO": pub.isoformat(),
        })
        if len(items) >= limit:
            break
    return items


def pick_news(items: list[dict], prior_close: datetime) -> tuple[dict | None, bool]:
    """Return (best headline to display, whether it counts as a catalyst)."""
    if not items:
        return None, False
    fresh = []
    for it in items:
        try:
            pub = datetime.fromisoformat(it["timeISO"])
        except (KeyError, ValueError):
            continue
        if pub >= prior_close:
            fresh.append(it)
    if fresh:
        return fresh[0], True
    # Still show the most recent headline, but do not credit the news pillar.
    return items[0], False


def score(rec: dict, prior_close: datetime, news: dict | None, news_ok: bool) -> dict:
    price = rec.get("price")
    change = rec.get("changePct")
    rvol = rec.get("rvol")
    float_m = rec.get("floatMillion")
    pillars = {
        "demand": bool(change is not None and change > DEMAND_MIN_PCT),
        "rvol": bool(rvol is not None and rvol >= RVOL_MIN),
        "news": bool(news_ok),
        "price": bool(price is not None and PRICE_MIN <= price <= PRICE_MAX),
        "float": bool(float_m is not None and 0 < float_m < FLOAT_MAX_M),
    }
    failed = [k for k, v in pillars.items() if not v]
    passed = 5 - len(failed)
    small = bool(price is not None and SMALL_PRICE_MIN <= price <= SMALL_PRICE_MAX)
    return {
        "ticker": rec["ticker"],
        "name": rec.get("name") or rec["ticker"],
        "price": _round(price, 4),
        "changePct": _round(change, 2),
        "volume": int(rec["volume"]) if rec.get("volume") else None,
        "avgVolume50d": int(rec["avgVolume50d"]) if rec.get("avgVolume50d") else None,
        "rvol": _round(rvol, 2),
        "rvolSource": rec.get("rvolSource"),
        "floatMillion": _round(float_m, 2),
        "session": rec.get("session"),
        "exchange": rec.get("exchange"),
        "country": rec.get("country"),
        "smallAccountPrice": small,
        "pillars": pillars,
        "passed": passed,
        "failed": failed,
        "news": news,
    }


def _round(v: float | None, n: int) -> float | None:
    if v is None:
        return None
    return round(float(v), n)


def yahoo_float_m(ticker: str) -> float | None:
    """Best-effort float in millions when Finviz did not report one."""
    try:
        import yfinance as yf  # optional
    except ImportError:
        return None
    try:
        info = yf.Ticker(ticker).get_info() or {}
        fs = info.get("floatShares")
        if fs and float(fs) > 0:
            return float(fs) / 1_000_000.0
    except Exception as err:
        eprint(f"float {ticker}: {err}")
    return None


def shortlist(rec: dict) -> bool:
    """Decide whether to spend a Yahoo chart + RSS request on this name."""
    change = rec.get("changePct") or 0
    if change <= DEMAND_MIN_PCT:
        return False
    price = rec.get("price")
    rvol = rec.get("relativeVolume")
    float_m = rec.get("floatMillion")
    price_ok = price is not None and PRICE_MIN <= price <= PRICE_MAX
    price_near = price is not None and 1.0 <= price <= 30.0
    rvol_ok = rvol is not None and rvol >= RVOL_MIN
    rvol_near = rvol is not None and rvol >= 2.0
    float_ok = float_m is not None and 0 < float_m < FLOAT_MAX_M
    float_near = float_m is None or float_m < 40
    # Always enrich names that already look like 3+ quantitative pillars, or
    # a strong rvol runner that might only miss price or float.
    quant = int(True) + int(bool(price_ok)) + int(bool(rvol_ok)) + int(bool(float_ok))
    if quant >= 3:
        return True
    if rvol_ok and price_near and float_near:
        return True
    if price_ok and float_ok and rvol_near:
        return True
    return False


def build() -> dict:
    now = now_et()
    sess = session_info(now)
    prior_close = datetime.fromisoformat(sess["priorCloseISO"])
    window = sess["window"]
    eprint(f"session {window} {sess['sessionDate']} prior close {sess['priorCloseET']}")

    by: dict[str, dict] = {}
    finviz_ok = False
    try:
        rows_141 = finviz_all(141, "ta_change_u10")
        time.sleep(PAGE_SLEEP)
        rows_131 = finviz_all(131, "ta_change_u10")
        by = merge_finviz(rows_141, rows_131)
        finviz_ok = True
        eprint(f"finviz universe {len(by)}")
    except Exception as err:
        eprint(f"finviz failed: {err}")

    yahoo_ok = False
    for scr in ("day_gainers", "small_cap_gainers"):
        try:
            quotes = yahoo_screener(scr)
            ingest_yahoo_quotes(by, quotes, window if window != "closed" else "after-hours")
            yahoo_ok = True
            eprint(f"yahoo {scr} {len(quotes)} (universe now {len(by)})")
        except Exception as err:
            eprint(f"yahoo {scr} failed: {err}")
        time.sleep(0.3)

    if not by:
        raise RuntimeError("No universe from Finviz or Yahoo screeners")

    for rec in by.values():
        rec["session"] = "regular" if window in ("closed", "after-hours") else window
        if rec.get("relativeVolume") is None and rec.get("volume") and rec.get("averageVolume"):
            if rec["averageVolume"] > 0:
                rec["relativeVolume"] = rec["volume"] / rec["averageVolume"]

    targets = [rec for rec in by.values() if shortlist(rec)]
    eprint(f"shortlist {len(targets)} of {len(by)} for 50-day RVOL + news")

    for i, rec in enumerate(sorted(targets, key=lambda r: -(r.get("changePct") or 0))):
        ticker = rec["ticker"]
        try:
            bars = fetch_yahoo_daily(ticker)
            rec["dailyBars"] = bars
            rec["dailyBarsOk"] = True
            apply_chart_exchange(rec, bars)
            today_vol, avg50 = avg50_from_bars(bars, now.date())
            if avg50 and avg50 > 0:
                vol = today_vol if today_vol else rec.get("volume")
                if vol:
                    rec["avgVolume50d"] = avg50
                    rec["rvol"] = vol / avg50
                    rec["rvolSource"] = "yahoo-50d"
                    if rec.get("volume") is None:
                        rec["volume"] = today_vol
        except Exception as err:
            rec["dailyBarsOk"] = False
            eprint(f"chart {ticker}: {err}")
        if rec.get("rvol") is None:
            if rec.get("relativeVolume") is not None:
                rec["rvol"] = rec["relativeVolume"]
                rec["rvolSource"] = "finviz-avg"
        if rec.get("floatMillion") is None:
            fm = yahoo_float_m(ticker)
            if fm is not None:
                rec["floatMillion"] = fm
                rec["floatSource"] = "yahoo"
        time.sleep(ITEM_SLEEP)
        if (i + 1) % 15 == 0:
            eprint(f"  enriched {i + 1}/{len(targets)}")

    # News only for names that can still make 4/5 or 5/5 once news is scored.
    news_targets = []
    for rec in targets:
        if rec.get("rvol") is None and rec.get("relativeVolume") is not None:
            rec["rvol"] = rec["relativeVolume"]
            rec["rvolSource"] = rec.get("rvolSource") or "finviz-avg"
        tmp = score(rec, prior_close, None, False)
        # Quantitative pillars excluding news
        quant_passed = sum(1 for k in ("demand", "rvol", "price", "float") if tmp["pillars"][k])
        if quant_passed >= 3:
            news_targets.append(rec)

    eprint(f"news targets {len(news_targets)}")
    news_map: dict[str, tuple[dict | None, bool]] = {}
    for i, rec in enumerate(news_targets):
        items = fetch_news(rec["ticker"])
        news_map[rec["ticker"]] = pick_news(items, prior_close)
        time.sleep(ITEM_SLEEP)
        if (i + 1) % 15 == 0:
            eprint(f"  news {i + 1}/{len(news_targets)}")

    meets5: list[dict] = []
    near: list[dict] = []
    splits_cache = load_splits_cache(sess["sessionDate"])
    considered = {r["ticker"] for r in news_targets} | {r["ticker"] for r in targets if (r.get("changePct") or 0) > DEMAND_MIN_PCT}
    # Score the news-target set (and any leftover shortlist names) into lists.
    seen: set[str] = set()
    for rec in sorted(by.values(), key=lambda r: -(r.get("changePct") or 0)):
        ticker = rec["ticker"]
        if ticker in seen:
            continue
        if rec.get("rvol") is None and rec.get("relativeVolume") is not None:
            rec["rvol"] = rec["relativeVolume"]
            rec["rvolSource"] = rec.get("rvolSource") or "finviz-avg"
        news, news_ok = news_map.get(ticker, (None, False))
        row = score(rec, prior_close, news, news_ok)
        # Only emit rows we actually evaluated enough to trust, or that clearly pass 4+ quantitative.
        if ticker not in news_map and row["passed"] < 4:
            continue
        seen.add(ticker)
        bars = rec.get("dailyBars")
        bars_ok = rec.get("dailyBarsOk")
        if bars is None and bars_ok is not False:
            try:
                bars = fetch_yahoo_daily(ticker)
                rec["dailyBars"] = bars
                rec["dailyBarsOk"] = True
                apply_chart_exchange(rec, bars)
                bars_ok = True
            except Exception as err:
                rec["dailyBarsOk"] = False
                bars_ok = False
                eprint(f"stage chart {ticker}: {err}")
        attach_stage(row, bars, sess["sessionDate"], available=bars_ok is not False)
        attach_levels(row, bars, sess["sessionDate"], window=window, available=bars_ok is not False)
        attach_reverse_split(row, ticker, sess["sessionDate"], splits_cache)
        if row["passed"] == 5:
            meets5.append(row)
        elif row["passed"] == 4:
            near.append(row)

    if splits_cache:
        try:
            save_splits_cache(sess["sessionDate"], splits_cache, now)
        except OSError as err:
            eprint(f"splits cache write failed: {err}")

    meets5.sort(key=lambda r: (-(r.get("changePct") or 0), -(r.get("rvol") or 0)))
    near.sort(key=lambda r: (-r["passed"], -(r.get("changePct") or 0), -(r.get("rvol") or 0)))

    notes = [
        "Demand, relative volume, price, and float follow the thresholds spoken in the video. "
        "News is a yes/no pillar there; a headline counts here if it was published after the prior regular-session close.",
        "The $1.50–$6 small-account price mention at 6:25 is a preference, not a hard gate. Names in that band are tagged.",
        "When a 50-day Yahoo volume average is unavailable, RVOL falls back to Finviz average volume (typically about 3 months) and is labeled finviz-avg.",
        "In premarket, RVOL is premarket volume divided by the 50-day full-day average, so it often reads low before the cash open.",
        "A 4-out-of-5 near miss is listed separately. In the video, several trades were taken at 4/5 with no news catalyst.",
        "Move stage: Day 1 means the prior regular session was not up more than 10% and did not gap up more than 10%. "
        "Day 2 and Day 3 count one or two consecutive prior big-up days; three or more is Day 4+ extended. "
        "Premarket and after-hours use completed regular-session history only.",
        "Reverse split: a Yahoo split event in the last 12 months with a larger denominator than numerator "
        "(for example 1:10). The most recent ratio and date are shown; names without one are tagged No recent R/S.",
        "Daily 200 SMA: the 200-day average of completed regular-session closes. The level and percent "
        "distance above or below the last price are shown; names with fewer than 200 daily bars are tagged n/a.",
        "Closest daily resistance: the nearest confirmed prior daily swing high (5-bar pivot) above the last "
        "price over the past year, falling back to the 52-week high. If price is at or above all of those, "
        "the tag is At highs / none above.",
    ]
    if not finviz_ok:
        notes.append("Finviz was unavailable for this build; universe and float may be incomplete.")
    if not yahoo_ok:
        notes.append("Yahoo screeners were unavailable for this build.")

    return {
        "asOfET": format_asof(now),
        "asOfISO": now.isoformat(),
        "session": window,
        "sessionDate": sess["sessionDate"],
        "priorCloseET": sess["priorCloseET"],
        "source": SOURCE,
        "disclaimer": DISCLAIMER,
        "video": VIDEO,
        "gates": GATES,
        "stageRule": STAGE_RULE,
        "reverseSplitRule": REVERSE_SPLIT_RULE,
        "levelsRule": LEVELS_RULE,
        "notes": notes,
        "universeCount": len(by),
        "meets5": meets5,
        "nearMiss": near,
    }




def maybe_build_mag7() -> None:
    """Best-effort: also refresh the Mag 7 snapshot so the 30-min morning
    routine that only invokes this script still writes data/mag7.json for WickHound Signals."""
    script = Path(__file__).resolve().parent / "build-mag7.py"
    if not script.exists():
        return
    import subprocess
    r = subprocess.run([sys.executable, str(script)], cwd=str(Path(__file__).resolve().parent.parent))
    if r.returncode != 0:
        eprint("mag7 snapshot build failed; five-pillars was still written")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the WickHound Signals 5 Pillars snapshot JSON")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--skip-mag7", action="store_true", help="Do not also build data/mag7.json")
    args = parser.parse_args()
    data = build()
    try:
        from continuation_tracker import enrich_five_pillars
        enrich_five_pillars(data)
    except Exception as err:
        eprint(f"continuation enrichment skipped: {err}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    # Sanity
    assert data.get("asOfET") and "ET" in data["asOfET"]
    assert isinstance(data.get("meets5"), list) and isinstance(data.get("nearMiss"), list)
    tmp.replace(args.out)
    eprint(
        f"wrote {args.out} as of {data['asOfET']}: "
        f"{len(data['meets5'])} meet 5/5, {len(data['nearMiss'])} near-miss 4/5 "
        f"(universe {data['universeCount']})"
    )
    if not args.skip_mag7:
        maybe_build_mag7()
    return 0


if __name__ == "__main__":
    sys.exit(main())
