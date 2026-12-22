#!/usr/bin/env python3
"""Build data/checklist.json: the day-trade pre-trade checklist for WickHound Signals.

Scores every ticker on Randec's Webull "Options" watchlist (/workspace/recap/watchlists.json)
on six smart-money edges, using free Yahoo Finance chart data (via
/workspace/recap/premarket/fetch.py, the same data layer the Mag 7 / 5 Pillars builders use)
and the existing Options Flow snapshot (data/options-flow.json).

Edges (each pass / fail / na, with the measured value):
  1. VWAP position and hold (regular-session VWAP)
  2. Key level: previous-day high/low, premarket high/low, 15-min opening range, break that holds
  3. Liquidity sweep of a key level and reclaim / rejection
  4. Relative strength vs SPY (percentage points, since the prior close)
  5. Volume (time-of-day relative volume) + options flow lean (put/call volume ratio)
  6. Time of day (first hour / last hour favorable, midday chop flagged) - context, same for all
Edges 1-5 are directional (long / short). Time of day is context only.

Score   = directional edges agreeing with the lean, out of 5 (time of day shown separately).
Lean    = the side with more agreeing edges (ties -> no trade).
Verdict = GO when >= 3 technical edges agree (VWAP, key level, sweep, RS) and >= 3 directional
          edges agree in total, the time of day is not midday chop, and no opposite-side
          liquidity sweep is active. WAIT when exactly 2 technical edges agree, or 3+ agree
          but it is midday chop / an opposite sweep is active / VWAP does not confirm. NO-GO otherwise (< 2 agreeing
          technical setups, Randec's confluence rule).
Outside the regular session (premarket / after hours / closed) the verdict is capped at WAIT.

  python3 tools/build-checklist.py
  python3 tools/build-checklist.py --out /tmp/checklist.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from webull_quote import webull_quote_url  # noqa: E402

sys.path.insert(0, "/workspace/recap/premarket")
import fetch as pf  # noqa: E402

ET = ZoneInfo("America/New_York")
WATCHLISTS = Path("/workspace/recap/watchlists.json")
FLOW = ROOT / "data" / "options-flow.json"
DEFAULT_OUT = ROOT / "data" / "checklist.json"

OPEN_HM = 9 * 60 + 30
OR_END_HM = 9 * 60 + 45
CLOSE_HM = 16 * 60
VWAP_MIN_PCT = 0.05      # must be at least this far from VWAP to count
RS_MIN_PP = 0.30         # relative strength threshold, percentage points vs SPY
RVOL_MIN = 1.20          # time-of-day relative volume needed to confirm
PC_CALL = 0.70           # put/call volume ratio at or below -> call lean
PC_PUT = 1.20            # put/call volume ratio at or above -> put lean
SWEEP_LOOKBACK = 12      # 5-min bars (60 min)
SWEEP_RECLAIM_BARS = 3   # reclaim/reject must close back within 3 bars (15 min)
SWEEP_MIN_PCT = 0.03     # must trade at least this % through the level
HOLD_BARS = 3            # last N completed bars must close beyond the level
STOP_MIN_PCT = 0.15      # ignore invalidation levels closer than this to price (noise)


def eprint(*a):
    print(*a, file=sys.stderr)


NOW_OVERRIDE: datetime | None = None


def now_et() -> datetime:
    return NOW_OVERRIDE or datetime.now(ET)


def fmt_asof(dt: datetime) -> str:
    dt = dt.astimezone(ET)
    h = dt.strftime("%I").lstrip("0") or "12"
    return f"{h}{dt.strftime(':%M %p')} ET, {dt.strftime('%b')} {dt.day}, {dt.year}"


def hm_of(dt: datetime) -> int:
    return dt.hour * 60 + dt.minute


def r2(v, n=2):
    return None if v is None else round(float(v), n)


def pct(a, b):
    return (a / b - 1.0) * 100.0 if a is not None and b else None


def load_watchlist() -> list[str]:
    d = json.load(open(WATCHLISTS))
    out = []
    for s in d.get("options") or []:
        s = str(s).strip().upper()
        if s and s not in out:
            out.append(s)
    return out


def session_info(now: datetime) -> dict:
    today = now.date()
    hm = hm_of(now)
    trading = pf.is_trading_day(today)
    if trading and OPEN_HM <= hm < CLOSE_HM:
        return {"session": today, "phase": "regular", "label": "regular session"}
    if trading and hm < OPEN_HM:
        if hm >= 4 * 60:
            prev = pf.previous_trading_day(today)
            return {"session": prev, "phase": "premarket", "label": f"premarket (showing the {prev.strftime('%b')} {prev.day} session)"}
        return {"session": pf.previous_trading_day(today), "phase": "closed", "label": "closed (showing last session)"}
    if trading:
        return {"session": today, "phase": "afterhours", "label": "after hours (showing today's session)"}
    return {"session": pf.previous_trading_day(today), "phase": "closed", "label": "market closed (showing last session)"}


def time_of_day(now: datetime, info: dict) -> dict:
    hm = hm_of(now)
    if info["phase"] != "regular":
        return {"status": "na", "window": info["phase"], "value": info["label"],
                "detail": "Regular session not open; checklist shows the last regular session, capped at WAIT."}
    if hm < OPEN_HM + 60:
        return {"status": "pass", "window": "first_hour", "value": "First hour (9:30-10:30)",
                "detail": "Opening drive: favorable window."}
    if hm >= 15 * 60:
        return {"status": "pass", "window": "last_hour", "value": "Last hour (3:00-4:00)",
                "detail": "Closing hour: favorable window."}
    if 11 * 60 + 30 <= hm < 14 * 60:
        return {"status": "fail", "window": "midday", "value": "Midday chop (11:30-2:00)",
                "detail": "Midday tends to chop; GO setups are downgraded to WAIT."}
    if hm < 11 * 60 + 30:
        return {"status": "fail", "window": "late_morning", "value": "Late morning (10:30-11:30)",
                "detail": "Between the first hour and midday; momentum often cools."}
    return {"status": "fail", "window": "early_afternoon", "value": "Early afternoon (2:00-3:00)",
            "detail": "Before the closing hour; not a peak window."}


SESSION_END: datetime | None = None  # set in build(); bars starting at/after it are ignored


def fetch_symbol(sym: str) -> dict:
    try:
        intra = pf.yahoo_chart(sym, "5m", "5d", prepost=True)
        daily = pf.yahoo_chart(sym, "1d", "3mo", prepost=False)
    except Exception as err:  # noqa: BLE001
        return {"symbol": sym, "error": str(err)}
    if not intra or not daily:
        return {"symbol": sym, "error": "no Yahoo chart data"}
    return {"symbol": sym, "intra": intra, "daily": daily,
            "bars5": pf.parse_bars(intra), "daily_bars": pf.parse_bars(daily)}


def edge(status, side, value, detail=""):
    return {"status": status, "side": side, "value": value, "detail": detail}


def fmt_lvl(v):
    return f"{v:,.2f}" if v is not None else "n/a"


def analyze(sym: str, data: dict, info: dict, spy: dict | None, flow: dict | None, tod: dict) -> dict:
    sess: date = info["session"]
    prior = pf.previous_trading_day(sess)
    bars5 = data["bars5"]
    daily = data["daily_bars"]
    meta = (data["intra"].get("meta") or {})
    exch = meta.get("exchangeName")

    reg = [b for b in bars5 if b["date"] == sess and OPEN_HM <= hm_of(b["dt"]) < CLOSE_HM
           and (SESSION_END is None or b["dt"] < SESSION_END)]
    pre = [b for b in bars5 if b["date"] == sess and 4 * 60 <= hm_of(b["dt"]) < OPEN_HM]
    dprev = [b for b in daily if b["date"] == prior]
    if not dprev:
        older = [b for b in daily if b["date"] < sess]
        dprev = older[-1:] if older else []
    if not reg or not dprev:
        return {"ticker": sym, "error": "no regular-session bars" if not reg else "no previous-day bar",
                "exchange": exch}

    pdh, pdl, pdc = dprev[-1]["high"], dprev[-1]["low"], dprev[-1]["close"]
    pmh = max((b["high"] for b in pre), default=None)
    pml = min((b["low"] for b in pre), default=None)
    or_bars = [b for b in reg if hm_of(b["dt"]) < OR_END_HM]
    or_done = len(reg) > len(or_bars) or info["phase"] != "regular"
    orh = max(b["high"] for b in or_bars) if or_bars and or_done else None
    orl = min(b["low"] for b in or_bars) if or_bars and or_done else None

    last = reg[-1]
    price = float(meta.get("regularMarketPrice") or last["close"]) if info["phase"] == "regular" else last["close"]
    day_open = reg[0]["open"]
    day_high = max(b["high"] for b in reg)
    day_low = min(b["low"] for b in reg)
    chg = pct(price, pdc)

    # completed bars: drop a bar that is still forming (started < 5 min ago) during the session
    comp = list(reg)
    if info["phase"] == "regular" and comp and (now_et() - comp[-1]["dt"]) < timedelta(minutes=5):
        comp = comp[:-1]
    if not comp:
        comp = list(reg)

    # ---- VWAP
    pv = vv = 0.0
    for b in reg:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        pv += tp * b["volume"]
        vv += b["volume"]
    vwap = pv / vv if vv > 0 else None
    if vwap is None:
        e_vwap = edge("na", None, "VWAP unavailable (no volume)")
    else:
        d = pct(price, vwap)
        side_now = "long" if d > 0 else "short"
        tail = comp[-HOLD_BARS:]
        held = all((b["close"] > vwap) if side_now == "long" else (b["close"] < vwap) for b in tail)
        crosses = 0
        prev_side = None
        for b in comp:
            s = b["close"] > vwap
            if prev_side is not None and s != prev_side:
                crosses += 1
            prev_side = s
        pos = f"{abs(d):.2f}% {'above' if d > 0 else 'below'} VWAP {fmt_lvl(vwap)}"
        if abs(d) < VWAP_MIN_PCT:
            e_vwap = edge("fail", None, pos + ", sitting on VWAP", f"{crosses} VWAP crosses today")
        elif held:
            e_vwap = edge("pass", side_now, pos + f", held last {len(tail)} bars", f"{crosses} VWAP crosses today")
        else:
            e_vwap = edge("fail", None, pos + ", not holding", f"{crosses} VWAP crosses today")
        e_vwap["vwap"] = r2(vwap)
        e_vwap["pct"] = r2(d)

    # ---- key levels
    levels = [("PDH", pdh, "high"), ("PDL", pdl, "low"), ("PMH", pmh, "high"), ("PML", pml, "low"),
              ("OR high", orh, "high"), ("OR low", orl, "low")]
    levels = [(n, v, k) for n, v, k in levels if v is not None]
    tail = comp[-HOLD_BARS:]
    up_held, dn_held, up_lost, dn_lost = [], [], [], []
    broke_up_any = broke_dn_any = False
    for n, v, k in levels:
        if k == "high":
            if any(b["high"] > v for b in reg):
                broke_up_any = True
            if price > v and all(b["close"] > v for b in tail):
                up_held.append((n, v))
            elif any(b["high"] > v for b in reg) and price <= v:
                up_lost.append((n, v))
        else:
            if any(b["low"] < v for b in reg):
                broke_dn_any = True
            if price < v and all(b["close"] < v for b in tail):
                dn_held.append((n, v))
            elif any(b["low"] < v for b in reg) and price >= v:
                dn_lost.append((n, v))
    lv_txt = " · ".join(f"{n} {fmt_lvl(v)}" for n, v, _ in levels)
    if up_held and not dn_held:
        e_lvl = edge("pass", "long", "Above " + ", ".join(f"{n} {fmt_lvl(v)}" for n, v in up_held) + ", holding", lv_txt)
        e_lvl["level"] = r2(max(v for _, v in up_held))
    elif dn_held and not up_held:
        e_lvl = edge("pass", "short", "Below " + ", ".join(f"{n} {fmt_lvl(v)}" for n, v in dn_held) + ", holding", lv_txt)
        e_lvl["level"] = r2(min(v for _, v in dn_held))
    else:
        bits = []
        if up_lost:
            bits.append("broke " + ", ".join(n for n, _ in up_lost) + " but fell back")
        if dn_lost:
            bits.append("broke " + ", ".join(n for n, _ in dn_lost) + " but bounced back")
        if up_held and dn_held:
            bits.append("levels conflict")
        if not bits:
            bits.append("inside key levels, no break holding" if (broke_up_any or broke_dn_any) else "inside key levels, no break")
        e_lvl = edge("fail", None, "; ".join(bits), lv_txt)
    e_lvl["levels"] = {n: r2(v) for n, v, _ in levels}

    # ---- liquidity sweep (last 60 min): a bar trades through a key level, then within
    # SWEEP_RECLAIM_BARS bars a close is back on the original side, and price is still there.
    look_start = max(0, len(comp) - SWEEP_LOOKBACK)
    bull, bear = [], []
    for idx in range(look_start, len(comp)):
        b = comp[idx]
        before = comp[:idx]
        window = comp[idx: idx + 1 + SWEEP_RECLAIM_BARS]
        for n, v, k in levels:
            if k == "low" and b["low"] < v * (1 - SWEEP_MIN_PCT / 100) and price > v:
                # must have been trading at/above the level just before the sweep
                if before and before[-1]["close"] < v:
                    continue
                rec = next((j for j, x in enumerate(window) if x["close"] > v), None)
                if rec is None:
                    continue
                ext = min(x["low"] for x in window[: rec + 1])
                bull.append((b["dt"], n, v, ext))
            if k == "high" and b["high"] > v * (1 + SWEEP_MIN_PCT / 100) and price < v:
                if before and before[-1]["close"] > v:
                    continue
                rec = next((j for j, x in enumerate(window) if x["close"] < v), None)
                if rec is None:
                    continue
                ext = max(x["high"] for x in window[: rec + 1])
                bear.append((b["dt"], n, v, ext))
    last_bull = max(bull, key=lambda x: x[0]) if bull else None
    last_bear = max(bear, key=lambda x: x[0]) if bear else None
    if last_bull and last_bear:
        if last_bull[0] > last_bear[0]:
            last_bear = None
        elif last_bear[0] > last_bull[0]:
            last_bull = None
        else:
            last_bull = last_bear = None  # both sides swept on the same bar: no clean signal
    if last_bull:
        t, n, v, ext = last_bull
        e_sw = edge("pass", "long", f"Swept {n} {fmt_lvl(v)} down to {fmt_lvl(ext)} at {t.strftime('%-I:%M')}, reclaimed",
                    "Bullish sweep: stops below the level were run, then price closed back above.")
        e_sw["extreme"] = r2(ext)
        e_sw["level"] = r2(v)
    elif last_bear:
        t, n, v, ext = last_bear
        e_sw = edge("pass", "short", f"Swept {n} {fmt_lvl(v)} up to {fmt_lvl(ext)} at {t.strftime('%-I:%M')}, rejected",
                    "Bearish sweep: stops above the level were run, then price closed back below.")
        e_sw["extreme"] = r2(ext)
        e_sw["level"] = r2(v)
    else:
        e_sw = edge("fail", None, f"No sweep and reclaim/reject in the last {min(len(comp), SWEEP_LOOKBACK) * 5} min")

    # ---- relative strength vs SPY
    if sym == "SPY":
        e_rs = edge("na", None, "SPY is the benchmark")
    elif spy is None or chg is None or spy.get("chg") is None:
        e_rs = edge("na", None, "SPY data unavailable")
    else:
        rs = chg - spy["chg"]
        txt = f"{rs:+.2f} pp vs SPY ({chg:+.2f}% vs SPY {spy['chg']:+.2f}%)"
        if rs >= RS_MIN_PP:
            e_rs = edge("pass", "long", txt)
        elif rs <= -RS_MIN_PP:
            e_rs = edge("pass", "short", txt)
        else:
            e_rs = edge("fail", None, txt + ", in line with SPY")
        e_rs["pp"] = r2(rs)

    # ---- volume + options flow
    elapsed_end = hm_of(last["dt"]) + 5
    today_vol = sum(b["volume"] for b in reg)
    prior_days = sorted({b["date"] for b in bars5 if b["date"] < sess})[-4:]
    base = []
    for d0 in prior_days:
        v = sum(b["volume"] for b in bars5 if b["date"] == d0 and OPEN_HM <= hm_of(b["dt"]) < min(elapsed_end, CLOSE_HM))
        if v > 0:
            base.append(v)
    rvol = today_vol / (sum(base) / len(base)) if base else None
    pc = None
    flow_note = "options flow n/a"
    if flow and not flow.get("error"):
        pc = flow.get("pcVolumeRatio")
        if pc is not None:
            flow_note = f"P/C vol {pc:.2f}"
    flow_side = None
    if pc is not None:
        flow_side = "long" if pc <= PC_CALL else ("short" if pc >= PC_PUT else None)
    rvol_txt = f"RVOL {rvol:.2f}x" if rvol is not None else "RVOL n/a"
    if rvol is None and pc is None:
        e_vol = edge("na", None, "Volume and options flow unavailable")
    elif rvol is not None and rvol >= RVOL_MIN and flow_side:
        e_vol = edge("pass", flow_side, f"{rvol_txt}, {flow_note} ({'calls' if flow_side == 'long' else 'puts'} lead)")
    elif rvol is not None and rvol < RVOL_MIN:
        e_vol = edge("fail", None, f"{rvol_txt} (needs {RVOL_MIN:.1f}x), {flow_note}")
    elif pc is None:
        e_vol = edge("fail", None, f"{rvol_txt}, options flow n/a")
    else:
        e_vol = edge("fail", None, f"{rvol_txt}, {flow_note} balanced")
    e_vol["rvol"] = r2(rvol)
    e_vol["pcVolumeRatio"] = r2(pc)

    edges = {"vwap": e_vwap, "level": e_lvl, "sweep": e_sw, "rs": e_rs, "volume": e_vol,
             "time": dict(tod)}

    # ---- score, lean, verdict
    directional = ["vwap", "level", "sweep", "rs", "volume"]
    technical = ["vwap", "level", "sweep", "rs"]
    longs = [k for k in directional if edges[k]["status"] == "pass" and edges[k]["side"] == "long"]
    shorts = [k for k in directional if edges[k]["status"] == "pass" and edges[k]["side"] == "short"]
    avail = [k for k in directional if edges[k]["status"] != "na"]
    if len(longs) > len(shorts):
        lean, agree = "long", longs
    elif len(shorts) > len(longs):
        lean, agree = "short", shorts
    else:
        lean, agree = "none", []
    tech_agree = [k for k in agree if k in technical]
    reasons = []
    if lean == "none":
        verdict = "no-go"
        reasons.append("No clear lean: long and short edges tie or none pass.")
    elif len(tech_agree) >= 3 and len(agree) >= 3:
        verdict = "go"
        reasons.append(f"{len(tech_agree)} technical setups agree {lean}.")
    elif len(tech_agree) >= 2:
        verdict = "wait"
        reasons.append(f"Only {len(tech_agree)} technical setup{'s' if len(tech_agree) != 1 else ''} agree {lean}; GO prefers 3.")
        if len(tech_agree) >= 3:
            verdict = "go"
    else:
        verdict = "no-go"
        reasons.append(f"{len(tech_agree)} technical setup{'s' if len(tech_agree) != 1 else ''} {'agree' if len(tech_agree) != 1 else 'agrees'}; need at least 2.")
    if verdict == "go" and tod["status"] == "fail" and tod.get("window") == "midday":
        verdict = "wait"
        reasons.append("Midday chop window.")
    opp = "short" if lean == "long" else "long"
    if verdict == "go" and e_sw["status"] == "pass" and e_sw["side"] == opp:
        verdict = "wait"
        reasons.append(f"Opposite-side liquidity sweep active ({e_sw['value']}).")
    if verdict == "go" and not (e_vwap["status"] == "pass" and e_vwap["side"] == lean):
        verdict = "wait"
        reasons.append("VWAP does not confirm the lean (" + e_vwap["value"] + ").")
    if info["phase"] != "regular" and verdict == "go":
        verdict = "wait"
        reasons.append("Outside the regular session.")

    # ---- invalidation (suggested stop)
    inval = None
    if lean in ("long", "short"):
        cands = []
        if vwap is not None:
            cands.append(("VWAP", vwap))
        if e_lvl["status"] == "pass" and e_lvl.get("level") is not None and e_lvl["side"] == lean:
            cands.append(("broken level", e_lvl["level"]))
        if e_sw["status"] == "pass" and e_sw["side"] == lean and e_sw.get("extreme") is not None:
            cands.append(("sweep extreme", e_sw["extreme"]))
        for n, v, k in levels:
            cands.append((n, v))
        cands.append(("day low", day_low))
        cands.append(("day high", day_high))
        if lean == "long":
            wrong = sorted([(n, v) for n, v in cands if v < price], key=lambda x: -x[1])
        else:
            wrong = sorted([(n, v) for n, v in cands if v > price], key=lambda x: x[1])
        pick = None
        for n, v in wrong:
            if abs(pct(v, price)) >= STOP_MIN_PCT:
                pick = (n, v)
                break
        if pick is None and wrong:
            pick = wrong[-1]
        if pick is None:
            pick = ("day low", day_low) if lean == "long" else ("day high", day_high)
        inval = {"price": r2(pick[1]), "basis": pick[0], "distancePct": r2(pct(pick[1], price))}

    expression = None
    if lean == "long":
        expression = "Calls or call debit spread (defined risk)" if verdict != "no-go" else "Calls / call debit spread only if it sets up"
    elif lean == "short":
        expression = "Puts or put debit spread (defined risk; no naked short options)"

    names = {"vwap": "VWAP", "level": "Key level", "sweep": "Sweep", "rs": "RS vs SPY", "volume": "Volume/flow"}
    return {
        "ticker": sym,
        "exchange": exch,
        "webullUrl": webull_quote_url(sym, exch),
        "price": r2(price),
        "changePct": r2(chg),
        "prevClose": r2(pdc),
        "dayOpen": r2(day_open),
        "dayHigh": r2(day_high),
        "dayLow": r2(day_low),
        "lastBarET": last["dt"].strftime("%-I:%M %p"),
        "edges": edges,
        "longCount": len(longs),
        "shortCount": len(shorts),
        "available": len(avail),
        "score": len(agree),
        "scoreMax": 5,
        "technicalAgree": len(tech_agree),
        "agreeing": [names[k] for k in agree],
        "lean": lean,
        "verdict": verdict,
        "reasons": reasons,
        "invalidation": inval,
        "expression": expression,
    }


def build() -> dict:
    t0 = time.time()
    global SESSION_END
    now = now_et()
    SESSION_END = now if NOW_OVERRIDE else None
    info = session_info(now)
    tod = time_of_day(now, info)
    syms = load_watchlist()
    fetch_list = list(dict.fromkeys(syms + ["SPY"]))
    with ThreadPoolExecutor(max_workers=8) as ex:
        fetched = {d["symbol"]: d for d in ex.map(fetch_symbol, fetch_list)}

    flow_by, flow_asof = {}, None
    try:
        fd = json.load(open(FLOW))
        flow_asof = fd.get("asOfET")
        for t in fd.get("tickers") or []:
            flow_by[str(t.get("ticker", "")).upper()] = t
    except Exception as err:  # noqa: BLE001
        eprint(f"options-flow.json not used: {err}")

    spy = None
    sd = fetched.get("SPY")
    if sd and not sd.get("error"):
        sreg = [b for b in sd["bars5"] if b["date"] == info["session"] and OPEN_HM <= hm_of(b["dt"]) < CLOSE_HM]
        dp = [b for b in sd["daily_bars"] if b["date"] < info["session"]]
        if sreg and dp:
            sp = float((sd["intra"].get("meta") or {}).get("regularMarketPrice") or sreg[-1]["close"]) if info["phase"] == "regular" else sreg[-1]["close"]
            spy = {"price": r2(sp), "prevClose": r2(dp[-1]["close"]), "chg": pct(sp, dp[-1]["close"])}

    rows, errors = [], []
    for s in syms:
        d = fetched.get(s)
        if not d or d.get("error"):
            errors.append({"ticker": s, "error": (d or {}).get("error", "fetch failed")})
            continue
        try:
            r = analyze(s, d, info, spy, flow_by.get(s), tod)
        except Exception as err:  # noqa: BLE001
            r = {"ticker": s, "error": f"{type(err).__name__}: {err}"}
        if r.get("error"):
            errors.append({"ticker": s, "error": r["error"]})
            continue
        rows.append(r)

    order = {"go": 0, "wait": 1, "no-go": 2}
    rows.sort(key=lambda r: (order[r["verdict"]], -r["score"], -abs(r["changePct"] or 0)))
    counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("go", "wait", "no-go")}
    return {
        "asOfET": fmt_asof(now),
        "asOfISO": now.isoformat(timespec="seconds"),
        "sessionDate": info["session"].isoformat(),
        "phase": info["phase"],
        "sessionLabel": info["label"],
        "timeOfDay": tod,
        "spy": spy,
        "universe": "Webull watchlist \"Options\" (/workspace/recap/watchlists.json)",
        "optionsFlowAsOfET": flow_asof,
        "source": "Yahoo Finance chart API (5-minute bars incl. pre/post, daily bars); options lean from data/options-flow.json (Yahoo chains via yfinance). Quotes may be delayed.",
        "rules": {
            "vwap": f"Pass when price is at least {VWAP_MIN_PCT}% above (long) or below (short) the regular-session VWAP and the last {HOLD_BARS} completed 5-min bars closed on that side.",
            "level": f"Pass when price is beyond the previous-day high/low, premarket high/low, or 15-minute opening range high/low and the last {HOLD_BARS} completed 5-min bars closed beyond it.",
            "sweep": f"Pass (long) when a 5-min bar in the last {SWEEP_LOOKBACK * 5} minutes traded below a key low and price is back above it; pass (short) for a run above a key high that was rejected.",
            "rs": f"Pass when the day's % change beats SPY by at least {RS_MIN_PP} pp (long) or lags by at least {RS_MIN_PP} pp (short).",
            "volume": f"Pass when time-of-day RVOL is at least {RVOL_MIN}x (today's regular volume vs the same clock window on prior sessions) and the options put/call volume ratio leans calls (<= {PC_CALL}) or puts (>= {PC_PUT}).",
            "time": "Context only: first hour (9:30-10:30) and last hour (3:00-4:00) favorable; midday (11:30-2:00) chop downgrades GO to WAIT.",
            "score": "Score = directional edges (VWAP, key level, sweep, RS, volume/flow) agreeing with the lean, out of 5.",
            "verdict": "GO: 3+ technical setups (VWAP, key level, sweep, RS) agree, not midday chop, no opposite sweep, VWAP confirms the lean. WAIT: exactly 2 technical setups agree, or 3+ but midday chop / opposite sweep / VWAP not confirming / outside regular hours. NO-GO: fewer than 2 agreeing technical setups.",
            "invalidation": "Suggested stop: the nearest of VWAP, the broken key level, the sweep extreme, a key level, or the day's low/high on the wrong side of price, at least 0.15% away.",
        },
        "counts": counts,
        "rows": rows,
        "errors": errors,
        "buildSeconds": round(time.time() - t0, 1),
        "disclaimer": "Informational and paper only. Not financial advice. No orders are placed.",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--as-of", help="testing only: ISO time in ET, e.g. 2026-12-22T10:00")
    a = ap.parse_args()
    global NOW_OVERRIDE
    if a.as_of:
        NOW_OVERRIDE = datetime.fromisoformat(a.as_of).replace(tzinfo=ET)
    out = build()
    if not out["rows"]:
        eprint("checklist: no rows built; keeping previous file")
        return 1
    p = Path(a.out)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(p)
    eprint(f"checklist: {len(out['rows'])} rows, counts {out['counts']}, errors {len(out['errors'])}, {out['buildSeconds']}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
