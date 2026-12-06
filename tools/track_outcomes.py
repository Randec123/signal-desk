#!/usr/bin/env python3
"""Signal outcome tracker for WickHound Signals.

Logs every alert from the five signal sources once into data/outcomes.json and
evaluates it with free public Yahoo Finance chart data (daily + 5-minute bars,
1-minute bars only to break same-bar ties). Nothing is invented: anything that
cannot be measured is left null and marked pending or unknown.

Sources (all read from files already written by the bots / build scripts):
  oss      Options Signal Scout    data/desk.json -> options.alerts  (evaluated on the UNDERLYING)
  sss      Stock Signal Scout      data/desk.json -> stocks.alerts
  pillars  5 Pillars / Pillars Scout   state/pillars-alert-YYYY-MM-DD.json
  momo     Low Float Momo Scanner  state/low-float-momo-YYYY-MM-DD.json + data/low-float-momo.json
  lowfloat Low Float News Scout    data/desk.json -> lowfloat.alerts

Usage: tools/track_outcomes.py [--dry-run] [--force-all] [--stats] [--no-network]
The Mag 7 tab is a ranked scoreboard, not an alert feed, so it is not tracked.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "data" / "desk.json"
OUT = ROOT / "data" / "outcomes.json"
STATE = ROOT / "state"
MOMO_JSON = ROOT / "data" / "low-float-momo.json"

YAHOO_UA = "Mozilla/5.0 (compatible; WickHoundSignals/1.0; +https://randec123.github.io/signal-desk/)"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?{q}"

HORIZONS = (("eod", 0), ("d1", 1), ("d3", 3), ("d5", 5))
WINDOW_DAYS = 5            # excursions and target/stop are measured through the close of +5 sessions
ENTRY_MAX_GAP_MIN = 20     # first bar must start within 20 minutes of the alert
MISMATCH = 0.5             # logged entry vs first bar open differing by more than 50% => unknown (split / bad print)
REEVAL_MINUTES = 170       # re-check unfinished alerts at most every ~3 hours
RETRY_UNKNOWN_HOURS = 24
SMALL_SAMPLE = 30

SOURCES = {
    "oss": "Options Signal Scout",
    "sss": "Stock Signal Scout",
    "pillars": "5 Pillars (Pillars Scout)",
    "momo": "Low Float Momo Scanner",
    "lowfloat": "Low Float News Scout",
}


# ----------------------------------------------------------------- helpers
def now_et() -> datetime:
    return datetime.now(ET)


def fnum(v):
    try:
        if v is None or v == "" or isinstance(v, bool):
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def parse_dt(text: str) -> datetime | None:
    text = str(text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=ET)
        except ValueError:
            pass
    return None


def parse_clock(day: str, text: str) -> datetime | None:
    """'7:49 AM ET' + '2026-12-01' -> aware ET datetime."""
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AP]M)", str(text or ""), re.I)
    if not m:
        return None
    try:
        t = datetime.strptime(f"{m.group(1)}:{m.group(2)} {m.group(3).upper()}", "%I:%M %p").time()
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return None
    return datetime.combine(d, t, tzinfo=ET)


def iso(dt: datetime) -> str:
    return dt.astimezone(ET).isoformat(timespec="seconds")


def from_iso(s: str) -> datetime:
    return datetime.fromisoformat(s).astimezone(ET)


def dir_sign(direction: str) -> int:
    return 1 if direction == "long" else -1


# ----------------------------------------------------------------- Yahoo
def yahoo_get(ticker: str, query: str, tries: int = 3):
    url = YAHOO.format(t=urllib.parse.quote(ticker.replace(".", "-")), q=query)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": YAHOO_UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                d = json.load(resp)
            res = (d.get("chart") or {}).get("result")
            if not res:
                return None
            return res[0]
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (404, 422):
                return None
            time.sleep(1.5 * (i + 1))
        except Exception as e:  # network blip
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"yahoo {ticker}: {last}")


def parse_bars(res) -> list[dict]:
    if not res:
        return []
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    bars = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        except (KeyError, IndexError, TypeError):
            continue
        if None in (o, h, l, c):
            continue
        bars.append({"t": datetime.fromtimestamp(t, ET), "o": o, "h": h, "l": l, "c": c})
    return bars


class Market:
    """Per-run cache of Yahoo series."""

    def __init__(self):
        self.daily: dict[str, dict] = {}
        self.intra: dict[str, list] = {}
        self.fail: dict[str, str] = {}

    def load(self, ticker: str):
        if ticker in self.daily or ticker in self.fail:
            return
        try:
            res = yahoo_get(ticker, "interval=1d&range=1y&events=split")
            bars = parse_bars(res)
            splits = []
            if res:
                for ev in ((res.get("events") or {}).get("splits") or {}).values():
                    splits.append(datetime.fromtimestamp(ev["date"], ET).date())
            self.daily[ticker] = {"bars": {b["t"].date(): b for b in bars}, "splits": splits}
            res5 = yahoo_get(ticker, "interval=5m&range=60d&includePrePost=true")
            self.intra[ticker] = parse_bars(res5)
            if not bars:
                self.fail[ticker] = "no Yahoo data for this symbol"
        except Exception as e:
            self.fail[ticker] = str(e)

    def minute_bars(self, ticker: str, day: date) -> list[dict]:
        start = datetime.combine(day, dtime(4, 0), tzinfo=ET)
        end = datetime.combine(day, dtime(20, 0), tzinfo=ET)
        try:
            res = yahoo_get(ticker, f"interval=1m&period1={int(start.timestamp())}&period2={int(end.timestamp())}&includePrePost=true")
            return parse_bars(res)
        except Exception:
            return []


def session_completed(d: date, now: datetime) -> bool:
    if d < now.date():
        return True
    if d == now.date():
        return now.time() >= dtime(16, 10) and now.weekday() < 5
    return False


# ----------------------------------------------------------------- loaders
SETUP_RULES = [
    (r"prior-day high|prior day high", "Prior-day high break"),
    (r"prior-day low|prior day low", "Prior-day low break"),
    (r"premarket low", "Premarket low break"),
    (r"liquidity sweep", "Liquidity sweep"),
    (r"ema.*(stack|stacking)|(stack|stacking).*ema", "EMA 8/20/50 stack"),
    (r"support|resistance|s/r|key level|reclaimed", "Key support/resistance"),
    (r"consolidation|flag|tight", "Consolidation / flag"),
    (r"sma", "SMA tap"),
    (r"52-week", "52-week level"),
]


def setup_tags(setup_type: str) -> list[str]:
    tags = []
    for seg in re.split(r"\s\+\s|,\s*after", str(setup_type or "")):
        seg_l = seg.lower().strip()
        if not seg_l:
            continue
        for pat, name in SETUP_RULES:
            if re.search(pat, seg_l) and name not in tags:
                tags.append(name)
    return tags or ["Other"]


def session_label(dt: datetime) -> str:
    t = dt.time()
    if t < dtime(9, 30):
        return "Premarket"
    if t < dtime(16, 0):
        return "Regular hours"
    return "After-hours"


def rec(source, aid, ticker, dt, direction, basis, entry, entry_src, stop=None, stop_rule=None,
        tp1=None, tp2=None, setup="", tags=None, extra=None):
    return {
        "id": aid, "source": source, "sourceName": SOURCES[source], "ticker": str(ticker).upper(),
        "alertTimeET": iso(dt), "alertDate": dt.date().isoformat(),
        "direction": direction, "directionBasis": basis,
        "entry": entry, "entrySource": entry_src,
        "stop": stop, "stopRule": stop_rule, "target": tp1, "target2": tp2,
        "setupType": setup, "setupTags": tags or [], "extra": extra or {},
    }


def load_alerts() -> list[dict]:
    out = []
    desk = json.loads(DESK.read_text()) if DESK.is_file() else {}
    for a in (desk.get("options") or {}).get("alerts", []):
        dt = parse_dt(a.get("alert_time_et"))
        side = str(a.get("side", "")).upper()
        if not dt or side not in ("CALL", "PUT"):
            continue
        out.append(rec("oss", a["alert_id"], a["ticker"], dt, "long" if side == "CALL" else "short",
                       f"{side} option alert, evaluated on the underlying stock",
                       fnum(a.get("underlying_at_alert")), "underlying price at alert (log)",
                       fnum(a.get("stop_level")), a.get("stop_rule"), fnum(a.get("tp1")), fnum(a.get("tp2")),
                       a.get("setup_type") or "", setup_tags(a.get("setup_type")),
                       {"rating": a.get("rating"), "paperStatus": a.get("status"), "contract": a.get("contract_desc")}))
    for a in (desk.get("stocks") or {}).get("alerts", []):
        dt = parse_dt(a.get("alert_time_et"))
        side = str(a.get("side", "")).upper()
        if not dt or side not in ("LONG", "SHORT"):
            continue
        out.append(rec("sss", a["alert_id"], a["ticker"], dt, side.lower(), f"{side} alert",
                       fnum(a.get("price_at_alert")), "price at alert (log)",
                       fnum(a.get("stop")), "trade through", fnum(a.get("tp1")), fnum(a.get("tp2")),
                       a.get("setup_type") or "", setup_tags(a.get("setup_type")),
                       {"rating": a.get("rating"), "paperStatus": a.get("status")}))
    for a in (desk.get("lowfloat") or {}).get("alerts", []):
        dt = parse_dt(f"{a.get('date_et')} {a.get('time_et')}")
        if not dt:
            continue
        cat = str(a.get("catalyst_tag") or "unknown")
        if cat.startswith("http"):
            cat = "unknown"
        tags = [f"Catalyst: {cat}", session_label(dt), f"{a.get('move_day')}" if a.get("move_day") else "Stage n/a"]
        out.append(rec("lowfloat", a["alert_id"], a["ticker"], dt, "long",
                       "news alert with no stated direction; measured as a long (assumed)",
                       fnum(a.get("price_at_alert")), "price at alert (log)", setup=f"News catalyst: {cat}", tags=tags,
                       extra={"headline": a.get("news_headline")}))
    for f in sorted(STATE.glob("pillars-alert-*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        day = d.get("sessionDate")
        for tkr, v in (d.get("alerts") or {}).items():
            dt = parse_clock(day, v.get("firstAlertET"))
            if not dt:
                continue
            passed = int(v.get("passed") or 0)
            same = v.get("firstAlertET") == v.get("lastAlertET")
            p = v.get("pillars") or {}
            tags = [f"{passed} of 5 pillars", "News pillar met" if p.get("news") else "No news pillar", session_label(dt)]
            out.append(rec("pillars", f"PP-{day}-{tkr}", tkr, dt, "long",
                           "stock alert with no stated direction; measured as a long (assumed)",
                           fnum(v.get("price")) if same else None,
                           "price at alert (state file)" if same else "first 5-min bar after the alert",
                           setup=f"{passed} of 5 pillars", tags=tags,
                           extra={"passed": passed, "changePctAtAlert": v.get("changePct")}))
    seen = set()
    momo_days = {}
    for f in sorted(STATE.glob("low-float-momo-20*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        momo_days[d.get("sessionDate")] = d.get("alerts") or {}
    if MOMO_JSON.is_file():
        try:
            m = json.loads(MOMO_JSON.read_text())
            for h in m.get("hits", []):
                day = str(h.get("firstFlaggedISO") or "")[:10]
                if day and day not in momo_days:
                    momo_days.setdefault(day, {})[h["ticker"]] = {
                        "price": h.get("price"), "tag": h.get("alertType"), "timeET": h.get("firstFlaggedET"),
                        "changePct": h.get("changePct"), "hadNews": bool(h.get("news")), "rvol": h.get("rvol")}
        except Exception:
            pass
    for day, alerts in momo_days.items():
        for tkr, v in alerts.items():
            dt = parse_clock(day, v.get("timeET"))
            if not dt or (day, tkr) in seen:
                continue
            seen.add((day, tkr))
            tag = v.get("tag") or "NEW"
            out.append(rec("momo", f"LM-{day}-{tkr}", tkr, dt, "long",
                           "momentum scan with no stated direction; measured as a long (assumed)",
                           fnum(v.get("price")), "price at alert (state file)",
                           setup=f"Alert type: {tag}",
                           tags=[f"Alert type: {tag}", "Had news" if v.get("hadNews") else "No news", session_label(dt)],
                           extra={"changePctAtAlert": v.get("changePct"), "rvol": v.get("rvol"),
                                  "note": "latest alert event of the day for this ticker"}))
    return out


# ----------------------------------------------------------------- evaluation
def bucket_close_events(bars: list[dict], minutes: int):
    """Yield (index_of_last_bar_in_bucket, bucket_close) for completed buckets (RTH bars only)."""
    cur = None
    last_idx = None
    last_close = None
    for i, b in enumerate(bars):
        t = b["t"]
        key = (t.date(), (t.hour * 60 + t.minute) // minutes)
        if cur is not None and key != cur:
            yield last_idx, last_close
        cur = key
        last_idx, last_close = i, b["c"]
    if cur is not None:
        # last bucket completes only if its final bar is the one ending on the bucket boundary
        t = bars[last_idx]["t"]
        end_min = (t.hour * 60 + t.minute + 5)
        if end_min % minutes == 0 or end_min >= 16 * 60:
            yield last_idx, last_close


def first_touch(bars, level, long_target: bool):
    for i, b in enumerate(bars):
        if long_target and b["h"] >= level:
            return i
        if not long_target and b["l"] <= level:
            return i
    return None


def evaluate(r: dict, mk: Market, cal: list[date], now: datetime) -> dict:
    tkr = r["ticker"]
    ev = {"evaluatedAt": iso(now), "status": "pending", "reason": None, "dataSource": "Yahoo Finance daily + 5-minute bars"}
    if tkr in mk.fail:
        ev.update(status="unknown", reason=mk.fail[tkr])
        return ev
    daily = mk.daily[tkr]
    bars_all = mk.intra.get(tkr, [])
    dt = from_iso(r["alertTimeET"])
    sign = dir_sign(r["direction"])

    # reference session: first session whose 16:00 close is after the alert
    ref_idx = next((i for i, d in enumerate(cal) if datetime.combine(d, dtime(16, 0), tzinfo=ET) > dt), None)
    if ref_idx is None:
        ev.update(reason="alert session has no price data yet")
        return ev
    ev["refSession"] = cal[ref_idx].isoformat()

    t0 = dt.replace(second=0, microsecond=0)
    after = [b for b in bars_all if b["t"] >= t0]
    first = after[0] if after else None
    intraday_ok = first is not None and (first["t"] - t0) <= timedelta(minutes=ENTRY_MAX_GAP_MIN)
    entry = r.get("entry")
    if entry is None:
        if intraday_ok:
            entry = first["o"]
            ev["entryFromBar"] = True
        else:
            if not after and t0 < now - timedelta(minutes=30):
                ev.update(status="unknown", reason="no intraday bars at the alert time (5-minute history unavailable or no trades)")
            else:
                ev.update(reason="waiting for the first price bar after the alert")
            return ev
    elif intraday_ok and abs(first["o"] / entry - 1) > MISMATCH:
        ev.update(status="unknown", reason=f"logged entry {entry} vs Yahoo bar {first['o']:.4f} differ by more than 50% (possible split or bad print)")
        return ev
    ev["entry"] = entry

    # split inside the window would break comparisons with logged prices
    end_idx = ref_idx + WINDOW_DAYS
    win_end_date = cal[end_idx] if end_idx < len(cal) else None
    horizon_end = win_end_date or cal[-1]
    if any(r["alertDate"] < s.isoformat() <= horizon_end.isoformat() for s in daily["splits"]) and r.get("entry") is not None:
        ev.update(status="unknown", reason="stock split inside the evaluation window")
        return ev

    # returns at horizons (closes of completed sessions, direction adjusted)
    rets, missing = {}, []
    all_known = True
    for name, n in HORIZONS:
        idx = ref_idx + n
        if idx >= len(cal) or not session_completed(cal[idx], now):
            rets[name] = None
            all_known = False
            continue
        bar = daily["bars"].get(cal[idx])
        if bar is None:
            rets[name] = None
            missing.append(name)
            continue
        rets[name] = round(sign * (bar["c"] / entry - 1) * 100, 3)
    ev["returns"] = rets
    ev["missingHorizons"] = missing

    window_complete = win_end_date is not None and session_completed(win_end_date, now)
    ev["windowComplete"] = window_complete

    # excursions and target/stop use 5-minute bars through the close of +5 sessions
    if intraday_ok:
        cutoff = datetime.combine(win_end_date, dtime(16, 0), tzinfo=ET) if win_end_date else None
        wb = [b for b in after if cutoff is None or b["t"] < cutoff]
        hi, lo = max(b["h"] for b in wb), min(b["l"] for b in wb)
        if sign == 1:
            mfe, mae = (hi / entry - 1) * 100, (lo / entry - 1) * 100
        else:
            mfe, mae = (1 - lo / entry) * 100, (1 - hi / entry) * 100
        ev["mfePct"], ev["maePct"] = round(max(mfe, 0.0), 3), round(min(mae, 0.0), 3)
        ev["bars"] = len(wb)
        ev["excursionBasis"] = "5-minute highs/lows incl. premarket and after-hours, alert to close of +5 sessions"
        ev.update(levelOutcome(r, wb, entry, sign, window_complete, mk))
    else:
        ev["mfePct"] = ev["maePct"] = None
        ev["levelOutcome"] = "unknown" if (r.get("stop") and r.get("target")) else "na"
        ev["levelNote"] = "intraday bars unavailable" if ev["levelOutcome"] == "unknown" else None

    if window_complete:
        ev["status"] = "final"
        if not all_known or missing:
            ev["reason"] = "window complete; some horizons had no daily bar"
    elif any(v is not None for v in rets.values()) or intraday_ok:
        ev["status"] = "partial"
    return ev


def levelOutcome(r, wb, entry, sign, window_complete, mk: Market) -> dict:
    stop, target, target2 = r.get("stop"), r.get("target"), r.get("target2")
    if not stop or not target:
        return {"levelOutcome": "na"}
    long_ = sign == 1
    if (long_ and not (stop < entry < target)) or ((not long_) and not (target < entry < stop)):
        return {"levelOutcome": "na", "levelNote": "levels not on the expected sides of the entry price"}
    rth = [b for b in wb if dtime(9, 30) <= b["t"].time() < dtime(16, 0)]
    if not rth:
        return {"levelOutcome": "pending"}
    rule = str(r.get("stopRule") or "").lower()
    # target: touch. stop: touch, or completed 15-minute / hourly close beyond the stop
    t_i = first_touch(rth, target, long_)
    if "close" in rule:
        minutes = 15 if "15m" in rule else 60
        s_i = None
        for idx, c in bucket_close_events(rth, minutes):
            if (long_ and c < stop) or ((not long_) and c > stop):
                s_i = idx
                break
    else:
        s_i = first_touch(rth, stop, not long_)
    out = {}
    if target2:
        out["target2Hit"] = first_touch(rth, target2, long_) is not None
    if t_i is None and s_i is None:
        out["levelOutcome"] = "neither" if window_complete else "pending"
        return out
    if s_i is None or (t_i is not None and t_i < s_i):
        out.update(levelOutcome="target", levelTimeET=iso(rth[t_i]["t"]))
    elif t_i is None or s_i < t_i:
        out.update(levelOutcome="stop", levelTimeET=iso(rth[s_i]["t"]))
    else:  # same 5-minute bar: refine with 1-minute bars
        day = rth[t_i]["t"].date()
        mb = [b for b in mk.minute_bars(r["ticker"], day)
              if rth[t_i]["t"] <= b["t"] < rth[t_i]["t"] + timedelta(minutes=5)]
        res = "ambiguous"
        if mb:
            tm = first_touch(mb, target, long_)
            if "close" in rule:
                if tm is not None and tm < len(mb) - 1:
                    res = "target"
            else:
                sm = first_touch(mb, stop, not long_)
                if tm is not None and sm is not None and tm != sm:
                    res = "target" if tm < sm else "stop"
        out.update(levelOutcome=res, levelTimeET=iso(rth[t_i]["t"]),
                   levelNote="target and stop in the same 5-minute bar" + ("; resolved with 1-minute bars" if res != "ambiguous" else "; unresolved"))
    return out


# ----------------------------------------------------------------- stats
def _agg_returns(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return {"n": 0, "wins": 0, "winRate": None, "avg": None, "median": None}
    wins = sum(1 for v in vals if v > 0)
    return {"n": len(vals), "wins": wins, "winRate": round(wins / len(vals), 4),
            "avg": round(sum(vals) / len(vals), 3), "median": round(statistics.median(vals), 3)}


def group_stats(alerts: list[dict]) -> dict:
    n = len(alerts)
    evs = [a.get("eval") or {} for a in alerts]
    hz = {name: _agg_returns([(e.get("returns") or {}).get(name) for e in evs]) for name, _ in HORIZONS}
    lv = {k: 0 for k in ("target", "stop", "neither", "ambiguous", "pending", "unknown")}
    for e in evs:
        o = e.get("levelOutcome")
        if o in lv:
            lv[o] += 1
    with_levels = sum(lv.values())
    decided = lv["target"] + lv["stop"]
    mfe = [e["mfePct"] for e in evs if e.get("status") == "final" and e.get("mfePct") is not None]
    mae = [e["maePct"] for e in evs if e.get("status") == "final" and e.get("maePct") is not None]
    return {
        "n": n,
        "nEvaluated": sum(1 for e in evs if e.get("status") in ("partial", "final")),
        "nFinal": sum(1 for e in evs if e.get("status") == "final"),
        "nPending": sum(1 for e in evs if e.get("status") == "pending"),
        "nUnknown": sum(1 for e in evs if e.get("status") == "unknown"),
        "smallSample": n < SMALL_SAMPLE,
        "horizons": hz,
        "levels": {**lv, "withLevels": with_levels, "decided": decided,
                   "targetBeforeStopRate": round(lv["target"] / decided, 4) if decided else None},
        "avgMfePct": round(sum(mfe) / len(mfe), 3) if mfe else None,
        "avgMaePct": round(sum(mae) / len(mae), 3) if mae else None,
        "nExcursion": len(mfe),
    }


def build_stats(alerts: list[dict]) -> dict:
    by_source = {s: group_stats([a for a in alerts if a["source"] == s]) for s in SOURCES}
    by_source = {s: v for s, v in by_source.items() if v["n"]}
    setups = {}
    for a in alerts:
        for tag in a.get("setupTags") or []:
            setups.setdefault((a["source"], tag), []).append(a)
    by_setup = [{"source": s, "sourceName": SOURCES[s], "setup": t, **group_stats(v)}
                for (s, t), v in sorted(setups.items(), key=lambda kv: (kv[0][0], -len(kv[1])))]
    return {"smallSampleThreshold": SMALL_SAMPLE, "bySource": by_source, "bySetup": by_setup,
            "all": group_stats(alerts)}


METHOD = {
    "summary": "Each alert is logged once, then measured from the alert price using free Yahoo Finance data. Direction is applied to every number: a short gains when price falls.",
    "entry": "Entry is the price in the alert log. When the log has none (5 Pillars alerts that repeated), entry is the open of the first 5-minute bar at or after the alert time, and the alert is marked unknown if no bar prints within 20 minutes.",
    "referenceSession": "End of day (EOD) is the close of the first regular session that ends after the alert, so an after-hours alert uses the next session. +1, +3 and +5 are closes that many sessions later.",
    "excursions": "Max favorable / adverse excursion (MFE / MAE) use 5-minute highs and lows, including premarket and after-hours prints, from the alert through the close of +5 sessions. Averages use finished (final) alerts only.",
    "levels": "Target-before-stop applies only to alerts that define both a stop and a first target (Options and Stock Signal Scout). Target = first take-profit (TP1), touched on a regular-session 5-minute bar. Stop = touch, or a completed 15-minute / hourly close beyond the level when the alert says so. If both land in one 5-minute bar, 1-minute bars decide; if still tied it is marked ambiguous and left out of the rate. If neither is reached by the close of +5 sessions it is 'neither'.",
    "options": "Options Signal Scout alerts are measured on the underlying stock, not on option prices (no free historical option quotes). The paper-trade P&L on the Options tab is separate.",
    "assumedDirection": "5 Pillars, Low Float Momo Scanner and Low Float News Scout alerts do not state a direction or levels; they are measured as longs (an assumption) with no target or stop.",
    "unknown": "Missing data is never filled in. Alerts without usable price bars are marked unknown with a reason; alerts whose horizons have not happened yet are pending or partial.",
    "winRate": "Win rate at a horizon = share of alerts with a positive direction-adjusted return at that horizon, among alerts that have that horizon. Flat counts as not a win.",
    "notTracked": "The Mag 7 tab is a ranked scoreboard, not an alert feed, so it is not tracked. Alerts that predate the logs (the bots' earliest days) are not recoverable.",
}


# ----------------------------------------------------------------- main
def due(existing: dict, now: datetime, force: bool) -> bool:
    ev = existing.get("eval")
    if force or not ev:
        return True
    if ev.get("status") == "final":
        return False
    last = from_iso(ev["evaluatedAt"]) if ev.get("evaluatedAt") else None
    if last is None:
        return True
    age = now - last
    if ev.get("status") == "unknown":
        return age > timedelta(hours=RETRY_UNKNOWN_HOURS)
    return age > timedelta(minutes=REEVAL_MINUTES)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force-all", action="store_true")
    ap.add_argument("--stats", action="store_true", help="print a stats summary")
    ap.add_argument("--no-network", action="store_true", help="log new alerts only; do not call Yahoo")
    args = ap.parse_args()
    now = now_et()

    stored = {}
    if OUT.is_file():
        try:
            stored = {a["id"]: a for a in json.loads(OUT.read_text()).get("alerts", [])}
        except Exception as e:
            print(f"warning: could not read {OUT}: {e}", file=sys.stderr)
    new = 0
    for r in load_alerts():
        if r["id"] not in stored:
            stored[r["id"]] = r
            new += 1
    todo = [a for a in stored.values() if due(a, now, args.force_all)]

    if todo and not args.no_network:
        mk = Market()
        tickers = sorted({a["ticker"] for a in todo} | {"SPY"})
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(mk.load, tickers))
        if "SPY" in mk.fail:
            print("SPY calendar unavailable; leaving evaluations unchanged", file=sys.stderr)
        else:
            cal = sorted(d for d in mk.daily["SPY"]["bars"])
            for a in todo:
                try:
                    a["eval"] = evaluate(a, mk, cal, now)
                except Exception as e:  # never let one alert break the run
                    a["eval"] = {"evaluatedAt": iso(now), "status": "unknown", "reason": f"evaluation error: {e}"}
    alerts = sorted(stored.values(), key=lambda a: (a["alertTimeET"], a["id"]))
    for a in alerts:
        a.setdefault("eval", {"status": "pending", "reason": "not evaluated yet"})
    payload = {
        "asOfET": now.strftime("%-I:%M %p ET, %b %-d, %Y"),
        "asOfISO": iso(now),
        "sources": SOURCES,
        "method": METHOD,
        "stats": build_stats(alerts),
        "alerts": alerts,
    }
    if args.stats or args.dry_run:
        st = payload["stats"]
        print(f"alerts logged: {len(alerts)} (new this run: {new}); evaluated this run: {len(todo)}")
        for s, g in st["bySource"].items():
            h = g["horizons"]
            f = lambda k: "n/a" if h[k]["winRate"] is None else f"{h[k]['winRate']*100:.0f}% win / {h[k]['avg']:+.2f}% avg (n={h[k]['n']})"
            print(f"- {SOURCES[s]}: n={g['n']} evaluated={g['nEvaluated']} final={g['nFinal']} unknown={g['nUnknown']} pending={g['nPending']}"
                  f"{' [small sample]' if g['smallSample'] else ''}")
            print(f"    EOD {f('eod')} | +1 {f('d1')} | +3 {f('d3')} | +5 {f('d5')}")
            lv = g["levels"]
            print(f"    levels: target-first {lv['target']}, stop-first {lv['stop']}, neither {lv['neither']}, ambiguous {lv['ambiguous']}, pending {lv['pending']}, rate={lv['targetBeforeStopRate']}")
            print(f"    avg MFE {g['avgMfePct']} / MAE {g['avgMaePct']} (n={g['nExcursion']})")
        unk = {}
        for a in alerts:
            if a["eval"].get("status") == "unknown":
                unk.setdefault(a["eval"].get("reason", "?")[:70], []).append(a["id"])
        for k, v in unk.items():
            print(f"unknown x{len(v)}: {k}  e.g. {v[:3]}")
    if args.dry_run:
        return 0
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    json.loads(tmp.read_text())
    tmp.replace(OUT)
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(alerts)} alerts ({new} new)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
