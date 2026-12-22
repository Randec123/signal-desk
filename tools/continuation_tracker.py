#!/usr/bin/env python3
"""Strong-close / Day 2-3 continuation & 2-week carry-over tracker for WickHound Signals.

Enriches data/low-float-momo.json and data/five-pillars.json with:
  1. Strong-close / trading-near-highs highlight:
       rangeLocPct = (close - low) / (high - low) * 100
       strongClose = True when rangeLocPct >= 75.0 and dayChangePct >= 3.0
  2. Day 2 / Day 3 continuation read on every row and recent Day-1 runner:
       - dayCount (Day 1, Day 2, Day 3, Day 4+) anchored to the surge day
       - rating: GOOD / WATCH / WEAK with plain-English reasons
  3. 2-week Carry-Over Watch List (this week + previous week) of runners that are
     still holding strong, persisted in state/continuation-watchlist.json and
     backfilled from state/low-float-momo-*.json and state/pillars-alert-*.json.

Free public Yahoo Finance daily chart data only. No paid APIs, no orders.

Usage:
  python3 tools/continuation_tracker.py --enrich-all
  python3 tools/continuation_tracker.py --replay JUNS 2026-12-18 2026-12-21 2026-12-22
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA_DIR = ROOT / "data"
STATE_DIR = ROOT / "state"
WATCHLIST_PATH = STATE_DIR / "continuation-watchlist.json"
BARS_CACHE_PATH = STATE_DIR / "continuation-bars-cache.json"
FUNDAMENTALS_PATH = STATE_DIR / "pillars-fundamentals.json"
LFM_PATH = DATA_DIR / "low-float-momo.json"
FP_PATH = DATA_DIR / "five-pillars.json"

ET_ZONE = ZoneInfo("America/New_York")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
TIMEOUT = 12
WORKERS = 8

# Concrete thresholds (also exported in JSON metadata for UI transparency)
STRONG_CLOSE_RANGE_MIN = 75.0   # Top 25% of the day's regular-session range
STRONG_CLOSE_CHG_MIN = 3.0      # Must be meaningfully green on the day (+3%+)
STILL_STRONG_VS_PRESURGE_MIN = 15.0  # Still >= +15% above pre-surge close
STILL_STRONG_MAX_DRAWDOWN = 35.0     # Within 35% of the multi-day run high
COLLAPSED_MAX_DRAWDOWN = 65.0        # Down 65%+ from the run high = fully collapsed
RECLAIM_HOLD_VS_PRESURGE_MIN = 10.0  # Reclaimed names stay while still >= +10% above pre-surge close

RULES_META = {
    "strongClose": "Closing (or intraday, trading) in the top 25% of the day's range (range location >= 75%) and up at least +3% on the day.",
    "dayCount": "Trading days since the Day-1 surge (first flagged day in the 2-week window, or most recent +15% / 2x-volume surge bar).",
    "rating": "GOOD: score >= 4, range location >= 65%, holding Day-1 low (or green body on Day 1) and green/controlled pullback. WATCH: score 1-3, big Day-1 runner (+25%, 5x+ vol) that faded, or Day 2/3 reclaim of Day-1 low on strong volume. WEAK: score <= 0 (faded or broke below Day-1 low without reclaim).",
    "stillStrong": "Above Day-1 surge low, still >= +15% above pre-surge close, within 35% of the run's peak high, and either above Day-1 midpoint, in the upper half of today's range (>= 50%), or green today.",
}


def now_et() -> datetime:
    return datetime.now(ET_ZONE)


def week_window(today: date) -> tuple[date, date]:
    """Return (last_week_monday, this_week_monday) for the given date."""
    this_mon = today - timedelta(days=today.weekday())
    last_mon = this_mon - timedelta(days=7)
    return last_mon, this_mon


def _safe_float(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def _fmt_et(dt: datetime) -> str:
    h = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{h}:{dt.minute:02d} {ampm} ET, {dt.strftime('%b')} {dt.day}, {dt.year}"


def fetch_yahoo_daily_bars(ticker: str) -> dict[str, Any] | None:
    """Fetch ~1 month of daily OHLCV bars from free Yahoo Finance chart API."""
    sym = urllib.parse.quote(ticker.upper().strip())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d&includePrePost=false"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
            res = (raw.get("chart") or {}).get("result") or []
            if not res:
                return None
            item = res[0]
            meta = item.get("meta") or {}
            ts_list = item.get("timestamp") or []
            quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            vols = quote.get("volume") or []

            by_date: dict[str, dict[str, Any]] = {}
            for i, ts in enumerate(ts_list):
                if ts is None:
                    continue
                o = _safe_float(opens[i] if i < len(opens) else None)
                h = _safe_float(highs[i] if i < len(highs) else None)
                l = _safe_float(lows[i] if i < len(lows) else None)
                c = _safe_float(closes[i] if i < len(closes) else None)
                v = _safe_float(vols[i] if i < len(vols) else None) or 0.0
                if o is None or h is None or l is None or c is None:
                    continue
                if h <= 0 or l <= 0 or c <= 0:
                    continue
                d_str = datetime.fromtimestamp(int(ts), ET_ZONE).date().isoformat()
                by_date[d_str] = {
                    "date": d_str,
                    "open": round(o, 6),
                    "high": round(h, 6),
                    "low": round(l, 6),
                    "close": round(c, 6),
                    "volume": int(v),
                }
            bars = [by_date[k] for k in sorted(by_date.keys())]
            if not bars:
                return None
            return {
                "ticker": ticker.upper().strip(),
                "exchange": meta.get("exchangeName") or meta.get("fullExchangeName") or "",
                "name": meta.get("shortName") or meta.get("longName") or "",
                "regularMarketPrice": _safe_float(meta.get("regularMarketPrice")),
                "bars": bars,
            }
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            if attempt == 0:
                time.sleep(0.25)
            else:
                return None
    return None


def load_bars_cache(now: datetime) -> dict[str, Any]:
    if not BARS_CACHE_PATH.exists():
        return {}
    try:
        raw = json.loads(BARS_CACHE_PATH.read_text())
        if not isinstance(raw, dict):
            return {}
        return raw
    except Exception:
        return {}


def save_bars_cache(cache: dict[str, Any]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = BARS_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, indent=1))
        tmp.replace(BARS_CACHE_PATH)
    except Exception:
        pass


def _cache_is_fresh(entry: dict[str, Any], now: datetime) -> bool:
    fetched_iso = entry.get("fetchedAtISO")
    if not fetched_iso:
        return False
    try:
        fetched = datetime.fromisoformat(fetched_iso)
    except ValueError:
        return False
    if fetched.date() == now.date():
        if now.hour > 16 or (now.hour == 16 and now.minute >= 5):
            if fetched.hour > 16 or (fetched.hour == 16 and fetched.minute >= 1):
                return True
        return (now - fetched).total_seconds() < 480
    return False


def fetch_bars_batch(tickers: list[str], now: datetime, force_refresh: bool = False) -> dict[str, dict[str, Any]]:
    unique = sorted({t.upper().strip() for t in tickers if t and isinstance(t, str)})
    cache = load_bars_cache(now)
    out: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []
    for sym in unique:
        cached = cache.get(sym)
        if not force_refresh and isinstance(cached, dict) and cached.get("bars") and _cache_is_fresh(cached, now):
            out[sym] = cached
        else:
            to_fetch.append(sym)

    if to_fetch:
        now_iso = now.isoformat(timespec="seconds")
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(fetch_yahoo_daily_bars, sym): sym for sym in to_fetch}
            for fut in as_completed(futs):
                sym = futs[fut]
                res = fut.result()
                if res and res.get("bars"):
                    res["fetchedAtISO"] = now_iso
                    out[sym] = res
                    cache[sym] = res
        if len(cache) > 400:
            cutoff = (now - timedelta(days=3)).isoformat()
            cache = {k: v for k, v in cache.items() if isinstance(v, dict) and (v.get("fetchedAtISO") or "") >= cutoff}
        save_bars_cache(cache)
    return out


def _detect_surge_index(bars: list[dict[str, Any]], anchored_date: str | None) -> int:
    """Find index of Day-1 surge bar in bars."""
    n = len(bars)
    if n == 0:
        return 0
    if anchored_date:
        for i, b in enumerate(bars):
            if b["date"] == anchored_date:
                return i
        for i, b in enumerate(bars):
            if b["date"] > anchored_date:
                return i

    start = max(1, n - 10)
    surge_idx: int | None = None
    for i in range(start, n):
        prev_c = bars[i - 1]["close"]
        if prev_c <= 0:
            continue
        chg = (bars[i]["close"] - prev_c) / prev_c * 100.0
        hi_chg = (bars[i]["high"] - prev_c) / prev_c * 100.0
        prior_vols = [bars[j]["volume"] for j in range(max(0, i - 10), i) if bars[j]["volume"] > 0]
        avg_v = (sum(prior_vols) / len(prior_vols)) if prior_vols else 0.0
        v_mult = (bars[i]["volume"] / avg_v) if avg_v > 0 else 2.5
        if (chg >= 15.0 or hi_chg >= 25.0) and v_mult >= 2.0:
            if surge_idx is None or (i - surge_idx) > 4:
                surge_idx = i
    return surge_idx if surge_idx is not None else (n - 1)


def compute_continuation(
    bars: list[dict[str, Any]],
    *,
    as_of_date: date,
    now: datetime,
    anchored_date: str | None = None,
    float_m: float | None = None,
    rvol_hint: float | None = None,
    assume_closed: bool = False,
) -> dict[str, Any] | None:
    """Compute strong-close, day count, continuation rating, and stillStrong from daily bars."""
    as_of_str = as_of_date.isoformat()
    usable = [b for b in bars if b["date"] <= as_of_str]
    if not usable:
        return None

    cur = usable[-1]
    prev = usable[-2] if len(usable) >= 2 else None
    cur_date = cur["date"]

    if assume_closed:
        bar_phase = "closed"
        sc_label = "Strong close"
    elif cur_date == now.date().isoformat():
        mins = now.hour * 60 + now.minute
        if mins >= 16 * 60:
            bar_phase = "closed"
            sc_label = "Strong close"
        elif mins >= 9 * 60 + 30:
            bar_phase = "intraday"
            sc_label = "Near highs"
        else:
            bar_phase = "prior-close"
            sc_label = "Prior strong close"
    else:
        bar_phase = "prior-close"
        sc_label = "Prior strong close"

    o, h, l, c, v = cur["open"], cur["high"], cur["low"], cur["close"], cur["volume"]
    prev_c = prev["close"] if prev and prev["close"] > 0 else o
    day_chg_pct = ((c - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0

    if h > l:
        range_loc = max(0.0, min(100.0, (c - l) / (h - l) * 100.0))
    else:
        range_loc = 100.0 if day_chg_pct > 0 else 0.0

    strong_close = (range_loc >= STRONG_CLOSE_RANGE_MIN) and (day_chg_pct >= STRONG_CLOSE_CHG_MIN)

    surge_idx = _detect_surge_index(usable, anchored_date)
    surge_bar = usable[surge_idx]
    pre_surge_bar = usable[surge_idx - 1] if surge_idx > 0 else None
    pre_surge_close = pre_surge_bar["close"] if (pre_surge_bar and pre_surge_bar["close"] > 0) else surge_bar["open"]

    day_count = len(usable) - surge_idx
    d1_low = surge_bar["low"]
    d1_high = surge_bar["high"]
    d1_mid = (d1_low + d1_high) / 2.0
    run_bars = usable[surge_idx:]
    run_high = max(b["high"] for b in run_bars)

    vs_pre_surge_pct = ((c - pre_surge_close) / pre_surge_close * 100.0) if pre_surge_close > 0 else day_chg_pct
    from_run_high_pct = ((c - run_high) / run_high * 100.0) if run_high > 0 else 0.0

    vol_window = [usable[j]["volume"] for j in range(max(0, surge_idx - 10), surge_idx) if usable[j]["volume"] > 0]
    if not vol_window:
        vol_window = [usable[j]["volume"] for j in range(max(0, len(usable) - 11), len(usable) - 1) if usable[j]["volume"] > 0]
    avg_vol = (sum(vol_window) / len(vol_window)) if vol_window else 0.0
    calc_rvol = (v / avg_vol) if avg_vol > 0 else None
    # Use the higher of bars-based RVOL vs snapshot hint so intraday snapshots never downgrade a ticker inconsistently
    if calc_rvol is not None and rvol_hint is not None and rvol_hint > 0:
        rvol = max(calc_rvol, rvol_hint)
    else:
        rvol = calc_rvol if calc_rvol is not None else (rvol_hint if (rvol_hint is not None and rvol_hint > 0) else None)

    score = 0
    reasons: list[str] = []

    verb = "Trading" if bar_phase == "intraday" else "Closed"
    if strong_close:
        score += 2
        reasons.append(f"{verb} at {range_loc:.0f}% of range (top 25%)")
    elif range_loc >= 50.0 and day_chg_pct >= 0:
        score += 1
        reasons.append(f"{verb} in upper half ({range_loc:.0f}% of range)")
    elif range_loc < 35.0:
        score -= 1
        reasons.append(f"Faded to {range_loc:.0f}% of range")
    else:
        reasons.append(f"{verb} at {range_loc:.0f}% of range")

    if day_count == 1:
        if c >= o:
            score += 1
            holding_status = "Day 1 green body"
            reasons.append("Held above Day-1 open")
        else:
            holding_status = "Day 1 faded"
            reasons.append(f"Below Day-1 open (${o:.2f})")
    else:
        if c >= d1_mid:
            score += 2
            holding_status = "Holding > D1 mid"
            reasons.append(f"Above Day-1 mid (${d1_mid:.2f})")
        elif c >= d1_low:
            score += 1
            if prev and prev["close"] < d1_low:
                holding_status = "Reclaimed D1 low"
                reasons.append(f"Reclaimed Day-1 low (${d1_low:.2f})")
            else:
                holding_status = "Holding > D1 low"
                reasons.append(f"Held above Day-1 low (${d1_low:.2f})")
        else:
            score -= 1
            holding_status = "Below D1 low"
            reasons.append(f"Below Day-1 low (${d1_low:.2f})")

    if rvol is not None:
        if rvol >= 3.0:
            score += 1
            reasons.append(f"Vol {rvol:.1f}x avg" if rvol < 100 else f"Vol {rvol:.0f}x avg")
        elif rvol < 1.2 and bar_phase != "intraday":
            score -= 1
            reasons.append(f"Light vol ({rvol:.1f}x)")

    if from_run_high_pct >= -20.0:
        score += 1
    elif from_run_high_pct <= -40.0:
        score -= 1
        reasons.append(f"{abs(from_run_high_pct):.0f}% off run high")

    if float_m is not None and 0 < float_m < 20.0:
        reasons.append(f"Float {float_m:.1f}M")

    reclaimed_d1_low = (day_count >= 2 and c >= d1_low and prev is not None and prev["close"] < d1_low and day_chg_pct >= 10.0)
    big_day1_runner = (day_count == 1 and day_chg_pct >= 25.0 and (rvol is None or rvol >= 5.0))

    if (
        score >= 4
        and range_loc >= 65.0
        and ((day_count == 1 and c >= o) or (day_count >= 2 and c >= d1_low))
        and (day_chg_pct >= 0 or (day_count >= 2 and day_chg_pct >= -3.0 and c >= d1_mid))
    ):
        rating = "GOOD"
    elif score >= 1 or big_day1_runner or reclaimed_d1_low:
        rating = "WATCH"
    else:
        rating = "WEAK"

    still_strong = (
        rating != "WEAK"
        and c >= d1_low
        and vs_pre_surge_pct >= STILL_STRONG_VS_PRESURGE_MIN
        and from_run_high_pct >= -STILL_STRONG_MAX_DRAWDOWN
        and (c >= d1_mid or range_loc >= 50.0 or day_chg_pct > 0)
    )

    return {
        "rangeLocPct": round(range_loc, 1),
        "strongClose": strong_close,
        "strongCloseLabel": sc_label,
        "barDate": cur_date,
        "barPhase": bar_phase,
        "dayOpen": round(o, 4),
        "dayHigh": round(h, 4),
        "dayLow": round(l, 4),
        "dayClose": round(c, 4),
        "dayChangePct": round(day_chg_pct, 2),
        "dayCount": day_count,
        "surgeDate": surge_bar["date"],
        "preSurgeClose": round(pre_surge_close, 4),
        "surgeLow": round(d1_low, 4),
        "surgeMid": round(d1_mid, 4),
        "surgeHigh": round(d1_high, 4),
        "runHigh": round(run_high, 4),
        "vsPreSurgePct": round(vs_pre_surge_pct, 1),
        "fromRunHighPct": round(from_run_high_pct, 1),
        "rvol": round(rvol, 1) if rvol is not None else None,
        "rating": rating,
        "score": score,
        "holdingStatus": holding_status,
        "stillStrong": still_strong,
        "reasons": reasons[:4],
    }


def _load_fundamentals_floats() -> dict[str, float]:
    out: dict[str, float] = {}
    if not FUNDAMENTALS_PATH.exists():
        return out
    try:
        raw = json.loads(FUNDAMENTALS_PATH.read_text())
        if isinstance(raw, dict):
            for sym, info in raw.items():
                if isinstance(info, dict):
                    fm = _safe_float(info.get("floatMillion") or info.get("float_m"))
                    if fm and fm > 0:
                        out[sym.upper()] = fm
    except Exception:
        pass
    return out


def sync_watchlist(
    today: date,
    lfm_payload: dict[str, Any] | None = None,
    fp_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load, backfill from state files, merge current snapshots, prune to 2-week window, and save."""
    last_mon, this_mon = week_window(today)
    win_start_str = last_mon.isoformat()
    today_str = today.isoformat()

    entries: dict[str, dict[str, Any]] = {}
    if WATCHLIST_PATH.exists():
        try:
            saved = json.loads(WATCHLIST_PATH.read_text())
            if isinstance(saved, dict) and isinstance(saved.get("entries"), dict):
                entries = saved["entries"]
        except Exception:
            entries = {}

    floats = _load_fundamentals_floats()

    def _record(
        sym: str,
        flagged_date: str,
        source: str,
        *,
        name: str | None = None,
        exchange: str | None = None,
        float_m: float | None = None,
    ) -> None:
        sym = sym.upper().strip()
        if not sym or flagged_date < win_start_str or flagged_date > today_str:
            return
        rec = entries.get(sym)
        if not rec:
            rec = {
                "ticker": sym,
                "firstFlaggedDate": flagged_date,
                "lastFlaggedDate": flagged_date,
                "sources": [source],
                "name": name or "",
                "exchange": exchange or "",
                "floatMillion": float_m if (float_m and float_m > 0) else floats.get(sym),
            }
            entries[sym] = rec
        else:
            if flagged_date < rec["firstFlaggedDate"]:
                rec["firstFlaggedDate"] = flagged_date
            if flagged_date > rec["lastFlaggedDate"]:
                rec["lastFlaggedDate"] = flagged_date
            if source not in rec["sources"]:
                rec["sources"] = sorted(set(rec["sources"] + [source]))
            if name and not rec.get("name"):
                rec["name"] = name
            if exchange and not rec.get("exchange"):
                rec["exchange"] = exchange
            if float_m and float_m > 0:
                rec["floatMillion"] = float_m
            elif not rec.get("floatMillion") and sym in floats:
                rec["floatMillion"] = floats[sym]

    for path in sorted(glob.glob(str(STATE_DIR / "low-float-momo-????-??-??.json"))):
        base = os.path.basename(path)
        d_str = base.replace("low-float-momo-", "").replace(".json", "")
        if d_str < win_start_str or d_str > today_str:
            continue
        try:
            d = json.loads(Path(path).read_text())
            for sym in (d.get("alerts") or {}).keys():
                _record(sym, d_str, "lowfloat")
        except Exception:
            continue

    for path in sorted(glob.glob(str(STATE_DIR / "pillars-alert-????-??-??.json"))):
        base = os.path.basename(path)
        d_str = base.replace("pillars-alert-", "").replace(".json", "")
        if d_str < win_start_str or d_str > today_str:
            continue
        try:
            d = json.loads(Path(path).read_text())
            for sym, info in (d.get("alerts") or {}).items():
                if isinstance(info, dict) and (info.get("passed") or 0) >= 4:
                    _record(sym, d_str, "pillars")
        except Exception:
            continue

    if isinstance(lfm_payload, dict):
        d_str = lfm_payload.get("sessionDate") or today_str
        for row in lfm_payload.get("hits") or []:
            if isinstance(row, dict) and row.get("ticker"):
                _record(
                    row["ticker"],
                    d_str,
                    "lowfloat",
                    name=row.get("name"),
                    exchange=row.get("exchange"),
                    float_m=_safe_float(row.get("floatMillion")),
                )

    if isinstance(fp_payload, dict):
        d_str = fp_payload.get("sessionDate") or today_str
        for bucket in ("meets5", "nearMiss"):
            for row in fp_payload.get(bucket) or []:
                if isinstance(row, dict) and row.get("ticker"):
                    _record(
                        row["ticker"],
                        d_str,
                        "pillars",
                        name=row.get("name"),
                        exchange=row.get("exchange"),
                        float_m=_safe_float(row.get("floatMillion")),
                    )

    entries = {k: v for k, v in entries.items() if (v.get("firstFlaggedDate") or "") >= win_start_str}

    state_doc = {
        "updatedET": _fmt_et(now_et()),
        "windowStart": win_start_str,
        "thisWeekStart": this_mon.isoformat(),
        "windowEnd": today_str,
        "entries": entries,
    }
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = WATCHLIST_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state_doc, indent=1, sort_keys=True) + "\n")
        tmp.replace(WATCHLIST_PATH)
    except Exception:
        pass
    return state_doc


def _day_label(n: int) -> str:
    return f"Day {max(1, int(n))}"


def classify_carry_over(
    bars: list[dict[str, Any]],
    cont: dict[str, Any],
    *,
    as_of_date: date,
) -> dict[str, Any] | None:
    """Decide whether a tracked runner belongs on the 2-week carry-over list and how to label it.

    Returns None when the name should not be listed. Otherwise returns
    {carryStatus, carryLabel, collapsed, pulledBack, brokeD1Low, ...}.
    """
    c = float(cont["dayClose"])
    d1_low = float(cont["surgeLow"])
    pre = float(cont["preSurgeClose"])
    day_count = int(cont["dayCount"])
    off_high = float(cont["fromRunHighPct"])
    vs_pre = float(cont["vsPreSurgePct"])

    usable = [b for b in bars if b["date"] <= as_of_date.isoformat()]
    surge_idx = next((i for i, b in enumerate(usable) if b["date"] == cont["surgeDate"]), 0)
    after = usable[surge_idx + 1:]
    broke_days = [b["date"] for b in after if b["close"] < d1_low]
    broke = bool(broke_days)
    # WEAK on any completed day after Day 1, or WEAK right now
    weak_before = False
    for b in after[:-1]:
        cc = compute_continuation(bars, as_of_date=date.fromisoformat(b["date"]), now=now_et(),
                                  anchored_date=cont["surgeDate"], assume_closed=True)
        if cc and cc.get("rating") == "WEAK":
            weak_before = True
            break
    pulled_back = broke or weak_before or cont.get("rating") == "WEAK"
    collapsed = (c <= pre) or (off_high <= -COLLAPSED_MAX_DRAWDOWN)
    phase = cont.get("barPhase")
    # After the close (or before the next open) the candidate is for the next session.
    # A Day-2 pullback sets up a Day-3 reclaim, so the candidate day is never before Day 3.
    target_day = max(3, day_count if phase == "intraday" else day_count + 1)

    base = {
        "collapsed": collapsed,
        "pulledBack": pulled_back,
        "brokeD1Low": broke,
        "brokeD1LowDates": broke_days,
    }
    if cont.get("stillStrong"):
        reclaimed = broke and c >= d1_low and day_count >= 2
        return {**base, "carryStatus": "reclaimed" if reclaimed else "strong",
                "carryLabel": (f"{_day_label(day_count)} {cont['rating']} · reclaimed D1 low" if reclaimed
                               else f"{_day_label(day_count)} {cont['rating']}")}
    if day_count < 2 or not pulled_back or collapsed:
        return None
    if c < d1_low:
        return {**base, "carryStatus": "reclaim-watch",
                "carryLabel": f"{_day_label(target_day)} reclaim candidate"}
    if broke:
        if vs_pre < RECLAIM_HOLD_VS_PRESURGE_MIN:
            return None
        return {**base, "carryStatus": "reclaimed",
                "carryLabel": f"{_day_label(day_count)} {cont['rating']} · reclaimed D1 low"}
    return {**base, "carryStatus": "pullback-watch",
            "carryLabel": f"{_day_label(target_day)} pullback watch"}


def _build_carry_over_list(
    watchlist: dict[str, Any],
    bars_map: dict[str, dict[str, Any]],
    now: datetime,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    today = now.date()
    last_mon, this_mon = week_window(today)
    this_mon_str = this_mon.isoformat()
    entries = watchlist.get("entries") or {}

    carry: list[dict[str, Any]] = []
    strong_close_count = 0

    for sym, rec in entries.items():
        bar_data = bars_map.get(sym)
        if not bar_data or not bar_data.get("bars"):
            continue
        cont = compute_continuation(
            bar_data["bars"],
            as_of_date=today,
            now=now,
            anchored_date=rec.get("firstFlaggedDate"),
            float_m=_safe_float(rec.get("floatMillion")),
        )
        if not cont:
            continue
        carry_cls = classify_carry_over(bar_data["bars"], cont, as_of_date=today)
        if not carry_cls:
            continue
        if cont.get("strongClose"):
            strong_close_count += 1
        first_d = rec.get("firstFlaggedDate") or cont["surgeDate"]
        carry.append({
            "ticker": sym,
            "name": rec.get("name") or bar_data.get("name") or "",
            "exchange": rec.get("exchange") or bar_data.get("exchange") or "",
            "sources": rec.get("sources") or [],
            "firstFlaggedDate": first_d,
            "lastFlaggedDate": rec.get("lastFlaggedDate") or first_d,
            "weekBucket": "this-week" if first_d >= this_mon_str else "last-week",
            "floatMillion": _safe_float(rec.get("floatMillion")),
            "price": cont["dayClose"],
            "dayChangePct": cont["dayChangePct"],
            "rvol": cont["rvol"],
            "continuation": cont,
            "carryStatus": carry_cls["carryStatus"],
            "carryLabel": carry_cls["carryLabel"],
            "brokeD1LowDates": carry_cls["brokeD1LowDates"],
        })

    status_rank = {"strong": 0, "reclaimed": 1, "reclaim-watch": 2, "pullback-watch": 3}
    rating_rank = {"GOOD": 0, "WATCH": 1, "WEAK": 2}
    carry.sort(
        key=lambda x: (
            status_rank.get(x.get("carryStatus"), 4),
            rating_rank.get(x["continuation"]["rating"], 3),
            0 if x["continuation"]["strongClose"] else 1,
            -x["continuation"]["rangeLocPct"],
            -x["continuation"]["vsPreSurgePct"],
        )
    )

    meta = {
        "asOfET": _fmt_et(now),
        "windowStart": last_mon.isoformat(),
        "thisWeekStart": this_mon_str,
        "windowEnd": today.isoformat(),
        "totalTracked": len(entries),
        "stillStrongCount": sum(1 for x in carry if x.get("carryStatus") == "strong" or (x.get("carryStatus") == "reclaimed" and x["continuation"].get("stillStrong"))),
        "listedCount": len(carry),
        "reclaimedCount": sum(1 for x in carry if x.get("carryStatus") == "reclaimed"),
        "reclaimWatchCount": sum(1 for x in carry if x.get("carryStatus") == "reclaim-watch"),
        "pullbackWatchCount": sum(1 for x in carry if x.get("carryStatus") == "pullback-watch"),
        "collapsedRule": "Close at or below the pre-surge close, or down 65% or more from the run high.",
        "strongCloseCount": strong_close_count,
        "rules": RULES_META,
    }
    return carry, meta


def _enrich_rows(
    rows: list[dict[str, Any]],
    bars_map: dict[str, dict[str, Any]],
    watchlist_entries: dict[str, Any],
    now: datetime,
) -> int:
    today = now.date()
    sc_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("ticker") or "").upper().strip()
        bar_data = bars_map.get(sym)
        if not bar_data or not bar_data.get("bars"):
            continue
        wl = watchlist_entries.get(sym) or {}
        cont = compute_continuation(
            bar_data["bars"],
            as_of_date=today,
            now=now,
            anchored_date=wl.get("firstFlaggedDate"),
            float_m=_safe_float(row.get("floatMillion") or wl.get("floatMillion")),
            rvol_hint=_safe_float(row.get("rvol")),
        )
        if cont:
            row["continuation"] = cont
            if cont.get("strongClose"):
                sc_count += 1
    return sc_count


def enrich_payloads(
    lfm_payload: dict[str, Any] | None = None,
    fp_payload: dict[str, Any] | None = None,
    *,
    force_refresh: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    now = now_et()
    today = now.date()
    watchlist = sync_watchlist(today, lfm_payload=lfm_payload, fp_payload=fp_payload)
    wl_entries = watchlist.get("entries") or {}

    tickers: set[str] = set(wl_entries.keys())
    if isinstance(lfm_payload, dict):
        for r in lfm_payload.get("hits") or []:
            if isinstance(r, dict) and r.get("ticker"):
                tickers.add(str(r["ticker"]).upper().strip())
    if isinstance(fp_payload, dict):
        for bucket in ("meets5", "nearMiss", "meets3"):
            for r in fp_payload.get(bucket) or []:
                if isinstance(r, dict) and r.get("ticker"):
                    tickers.add(str(r["ticker"]).upper().strip())

    bars_map = fetch_bars_batch(sorted(tickers), now, force_refresh=force_refresh)
    carry_over, carry_meta = _build_carry_over_list(watchlist, bars_map, now)

    if isinstance(lfm_payload, dict):
        sc_n = _enrich_rows(lfm_payload.get("hits") or [], bars_map, wl_entries, now)
        lfm_payload["strongCloseCount"] = sc_n
        lfm_payload["continuationAsOfET"] = carry_meta["asOfET"]
        lfm_payload["continuationRules"] = RULES_META
        lfm_payload["carryOver"] = carry_over
        lfm_payload["carryOverMeta"] = carry_meta

    if isinstance(fp_payload, dict):
        sc5 = _enrich_rows(fp_payload.get("meets5") or [], bars_map, wl_entries, now)
        sc4 = _enrich_rows(fp_payload.get("nearMiss") or [], bars_map, wl_entries, now)
        _enrich_rows(fp_payload.get("meets3") or [], bars_map, wl_entries, now)
        fp_payload["strongCloseCount"] = sc5 + sc4
        fp_payload["continuationAsOfET"] = carry_meta["asOfET"]
        fp_payload["continuationRules"] = RULES_META
        fp_payload["carryOver"] = carry_over
        fp_payload["carryOverMeta"] = carry_meta

    return lfm_payload, fp_payload


def enrich_low_float(payload: dict[str, Any], *, force_refresh: bool = False) -> dict[str, Any]:
    out, _ = enrich_payloads(lfm_payload=payload, fp_payload=None, force_refresh=force_refresh)
    return out or payload


def enrich_five_pillars(payload: dict[str, Any], *, force_refresh: bool = False) -> dict[str, Any]:
    _, out = enrich_payloads(lfm_payload=None, fp_payload=payload, force_refresh=force_refresh)
    return out or payload


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    tmp.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser(description="Enrich WickHound Signals scans with strong-close & Day 2/3 continuation")
    ap.add_argument("--enrich-all", action="store_true", help="Enrich data/low-float-momo.json and data/five-pillars.json in place")
    ap.add_argument("--force", action="store_true", help="Bypass short-term Yahoo daily bar cache")
    ap.add_argument("--replay", nargs="+", metavar="ARG", help="Replay a ticker on dates: --replay JUNS 2026-12-18 2026-12-21 2026-12-22")
    args = ap.parse_args()

    if args.replay:
        sym = args.replay[0].upper()
        dates = args.replay[1:] or [now_et().date().isoformat()]
        bar_data = fetch_yahoo_daily_bars(sym)
        if not bar_data:
            print(f"Could not fetch Yahoo bars for {sym}", file=sys.stderr)
            return 1
        anchor = dates[0]
        floats = _load_fundamentals_floats()
        now = now_et()
        for d_str in dates:
            d = date.fromisoformat(d_str)
            is_today = (d == now.date())
            cont = compute_continuation(
                bar_data["bars"],
                as_of_date=d,
                now=now,
                anchored_date=anchor,
                float_m=floats.get(sym),
                assume_closed=not is_today,
            )
            print(f"=== {sym} on {d_str} (anchored {anchor}) ===")
            print(json.dumps(cont, indent=2))
            if cont:
                # classification as it would be after that day's close
                cc = dict(cont)
                if not is_today:
                    cc["barPhase"] = "closed"
                cls = classify_carry_over(bar_data["bars"], cc, as_of_date=d)
                wl_first = None
                try:
                    wl_first = (json.loads(WATCHLIST_PATH.read_text()).get("entries") or {}).get(sym, {}).get("firstFlaggedDate")
                except Exception:
                    pass
                print("carry-over:", json.dumps(cls) if cls else "not listed", f"(first flagged {wl_first})")
        return 0

    if args.enrich_all:
        lfm = json.loads(LFM_PATH.read_text()) if LFM_PATH.exists() else None
        fp = json.loads(FP_PATH.read_text()) if FP_PATH.exists() else None
        t0 = time.monotonic()
        lfm_out, fp_out = enrich_payloads(lfm_payload=lfm, fp_payload=fp, force_refresh=args.force)
        if lfm_out is not None:
            _atomic_write_json(LFM_PATH, lfm_out)
        if fp_out is not None:
            _atomic_write_json(FP_PATH, fp_out)
        dt = time.monotonic() - t0
        meta = (lfm_out or fp_out or {}).get("carryOverMeta") or {}
        print(
            f"Enriched in {dt:.1f}s | tracked={meta.get('totalTracked')} "
            f"| carryOver={meta.get('listedCount', meta.get('stillStrongCount'))} "
            f"(stillStrong={meta.get('stillStrongCount')} reclaimed={meta.get('reclaimedCount')} "
            f"reclaimWatch={meta.get('reclaimWatchCount')} pullbackWatch={meta.get('pullbackWatchCount')}) "
            f"| lfmStrongClose={lfm_out.get('strongCloseCount') if lfm_out else 0} "
            f"| fpStrongClose={fp_out.get('strongCloseCount') if fp_out else 0}"
        )
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
