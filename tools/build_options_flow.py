#!/usr/bin/env python3
"""WickHound Signals Options Flow builder (Unusual Whales-style, free data only).

For each ticker in data/options-flow-universe.json (Mag 7 + Randec's Webull
"Options" watchlist) pulls the Yahoo Finance options chain through yfinance for
the nearest expirations within ~45 days (up to 4) and writes
data/options-flow.json: per-ticker call/put volume, open interest, put/call
volume ratio, volume/OI, average IV, call volume vs a stored baseline, and a
ranked list of unusual contracts (volume > open interest and volume >= 500),
ranked by estimated premium.

Baseline: data/options-flow-history.json keeps one record per ticker per ET
trading day (the latest run of that day, i.e. close to the day's totals) and is
pruned to 30 days. "Call vol vs avg" compares today's call volume with the
average of the previous stored days (up to 20). Intraday the comparison reads
low early in the session because volume is still building.

No trade execution. Nothing here touches Webull or any broker.
"""
import json, math, os, sys, time
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
UNIVERSE = os.path.join(DATA, "options-flow-universe.json")
OUT = os.path.join(DATA, "options-flow.json")
HISTORY = os.path.join(DATA, "options-flow-history.json")
ET = ZoneInfo("America/New_York")

MAX_EXPIRIES = 4
MAX_DAYS = 45
MIN_VOL = 500
TOP_UNUSUAL = 75
DELAY = 0.25
HIST_KEEP_DAYS = 30
BASELINE_DAYS = 20


def num(x, default=None):
    try:
        if x is None:
            return default
        f = float(x)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except Exception:
        return default


def load_json(path, fallback):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return fallback


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"), allow_nan=False)
        f.write("\n")
    os.replace(tmp, path)


def retry(fn, tries=3, wait=2.0):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # network / rate limit
            last = e
            time.sleep(wait * (i + 1))
    raise last


def pick_expiries(exps, today):
    out = []
    for e in exps:
        try:
            d = date.fromisoformat(e)
        except Exception:
            continue
        if d < today:
            continue
        if (d - today).days <= MAX_DAYS:
            out.append(e)
        if len(out) >= MAX_EXPIRIES:
            break
    if not out and exps:
        out = [e for e in exps if date.fromisoformat(e) >= today][:1]
    return out


def aggression(last, bid, ask):
    """Where the last trade printed inside the bid/ask spread."""
    if last is None or bid is None or ask is None or ask <= 0 or ask < bid:
        return "unknown", None
    spread = ask - bid
    if spread <= 0:
        return "mid", 0.5
    pos = (last - bid) / spread  # 0 = at bid, 1 = at ask
    if pos >= 0.6:
        return "ask", round(pos, 2)
    if pos <= 0.4:
        return "bid", round(pos, 2)
    return "mid", round(pos, 2)


def side_read(kind, nearer):
    """Plain-English read. Buying at the ask is aggressive; for puts that is bearish."""
    if nearer == "ask":
        return "bought at ask (bullish)" if kind == "call" else "bought at ask (bearish)"
    if nearer == "bid":
        return "sold at bid (bearish)" if kind == "call" else "sold at bid (bullish)"
    if nearer == "mid":
        return "mid-spread"
    return "unknown"


def scan_ticker(sym, today):
    t = yf.Ticker(sym)
    exps = list(retry(lambda: t.options) or [])
    time.sleep(DELAY)
    chosen = pick_expiries(exps, today)
    price = None
    try:
        price = num(t.fast_info.last_price)
    except Exception:
        price = None
    res = {
        "ticker": sym, "price": round(price, 2) if price else None, "expiries": chosen,
        "callVolume": 0, "putVolume": 0, "callOI": 0, "putOI": 0,
        "callPremium": 0.0, "putPremium": 0.0, "staleVolumeSkipped": 0,
    }
    session_day = today
    ivs = []
    contracts = []
    for e in chosen:
        ch = retry(lambda: t.option_chain(e))
        und = getattr(ch, "underlying", None) or {}
        if not price:
            price = num(und.get("regularMarketPrice"))
            res["price"] = round(price, 2) if price else None
        time.sleep(DELAY)
        for kind, df in (("call", ch.calls), ("put", ch.puts)):
            if df is None or df.empty:
                continue
            for r in df.to_dict("records"):
                vol = int(num(r.get("volume"), 0) or 0)
                oi = int(num(r.get("openInterest"), 0) or 0)
                bid = num(r.get("bid"))
                ask = num(r.get("ask"))
                last = num(r.get("lastPrice"))
                iv = num(r.get("impliedVolatility"))
                strike = num(r.get("strike"))
                ltd = r.get("lastTradeDate")
                try:
                    ltd_day = ltd.tz_convert(ET).date() if ltd is not None and hasattr(ltd, "tz_convert") else None
                except Exception:
                    ltd_day = None
                if ltd_day != session_day:
                    # Yahoo keeps the previous session's volume on contracts that
                    # have not traded yet today; don't count it as today's flow.
                    res["staleVolumeSkipped"] += vol
                    vol = 0
                if kind == "call":
                    res["callVolume"] += vol
                    res["callOI"] += oi
                else:
                    res["putVolume"] += vol
                    res["putOI"] += oi
                if iv and 0.01 < iv < 5 and (vol > 0 or oi > 0) and price and strike and abs(strike / price - 1) <= 0.2:
                    ivs.append(iv)
                mid = None
                quoted = bid is not None and ask is not None and ask > 0 and ask >= bid
                if quoted:
                    mid = (bid + ask) / 2
                elif last:
                    mid = last
                prem = vol * (mid or 0) * 100
                if kind == "call":
                    res["callPremium"] += prem
                else:
                    res["putPremium"] += prem
                if vol >= MIN_VOL and vol > oi and strike and quoted:
                    nearer, pos = aggression(last, bid, ask)
                    if price:
                        otm = (strike / price - 1) * 100 if kind == "call" else (1 - strike / price) * 100
                    else:
                        otm = None
                    contracts.append({
                        "contract": r.get("contractSymbol"),
                        "ticker": sym, "type": kind, "expiry": e, "strike": strike,
                        "price": round(price, 2) if price else None,
                        "otmPct": round(otm, 1) if otm is not None else None,
                        "volume": vol, "openInterest": oi,
                        "volOI": round(vol / oi, 2) if oi else None,
                        "bid": bid, "ask": ask, "last": last,
                        "mid": round(mid, 3) if mid is not None else None,
                        "premium": round(prem),
                        "iv": round(iv, 4) if iv else None,
                        "nearer": nearer, "spreadPos": pos,
                        "read": side_read(kind, nearer),
                        "lastTrade": ltd.isoformat() if ltd is not None and hasattr(ltd, "isoformat") else None,
                    })
    cv, pv, co, po = res["callVolume"], res["putVolume"], res["callOI"], res["putOI"]
    res["totalVolume"] = cv + pv
    res["totalOI"] = co + po
    res["pcVolumeRatio"] = round(pv / cv, 2) if cv else None
    res["pcOIRatio"] = round(po / co, 2) if co else None
    res["volumeOIRatio"] = round((cv + pv) / (co + po), 3) if (co + po) else None
    res["avgIV"] = round(sum(ivs) / len(ivs), 4) if ivs else None
    res["callPremium"] = round(res["callPremium"])
    res["putPremium"] = round(res["putPremium"])
    return res, contracts


def main():
    t0 = time.time()
    now = datetime.now(ET)
    today = now.date()
    uni = load_json(UNIVERSE, {})
    tickers = []
    for s in (uni.get("mag7") or []) + (uni.get("watchlist") or []):
        s = str(s).strip().upper()
        if s and s not in tickers:
            tickers.append(s)
    if not tickers:
        print("no tickers in universe", file=sys.stderr)
        return 1
    hist = load_json(HISTORY, {"days": {}})
    days = hist.setdefault("days", {})

    rows, unusual, errors = [], [], []
    for sym in tickers:
        try:
            res, cons = scan_ticker(sym, today)
            if not res["expiries"]:
                res["note"] = "no listed options found"
            rows.append(res)
            unusual.extend(cons)
        except Exception as e:
            errors.append({"ticker": sym, "error": str(e)[:200]})
            rows.append({"ticker": sym, "error": str(e)[:200]})
        time.sleep(DELAY)

    ok = [r for r in rows if "error" not in r and r.get("expiries")]
    if not ok:
        print("all tickers failed; keeping last good file", file=sys.stderr)
        return 1

    # baseline: previous stored days (not today)
    prev_days = sorted(d for d in days if d < today.isoformat())[-BASELINE_DAYS:]
    for r in rows:
        if "error" in r:
            continue
        vals = [days[d][r["ticker"]]["callVolume"] for d in prev_days
                if r["ticker"] in days.get(d, {}) and days[d][r["ticker"]].get("callVolume") is not None]
        avg = sum(vals) / len(vals) if vals else None
        r["callVolumeAvg"] = round(avg) if avg else None
        r["callVolumeVsAvg"] = round(r["callVolume"] / avg, 2) if avg else None
        r["baselineDays"] = len(vals)
        pvals = [days[d][r["ticker"]]["putVolume"] for d in prev_days
                 if r["ticker"] in days.get(d, {}) and days[d][r["ticker"]].get("putVolume") is not None]
        pavg = sum(pvals) / len(pvals) if pvals else None
        r["putVolumeVsAvg"] = round(r["putVolume"] / pavg, 2) if pavg else None

    # record today's snapshot (latest run of the day wins)
    days[today.isoformat()] = {
        r["ticker"]: {"callVolume": r["callVolume"], "putVolume": r["putVolume"],
                      "callOI": r["callOI"], "putOI": r["putOI"], "at": now.strftime("%H:%M")}
        for r in ok
    }
    cutoff = (today - timedelta(days=HIST_KEEP_DAYS)).isoformat()
    for d in [d for d in days if d < cutoff]:
        del days[d]
    hist["updatedET"] = now.strftime("%b %-d, %Y %-I:%M %p ET")
    save_json(HISTORY, hist)

    unusual.sort(key=lambda c: c["premium"], reverse=True)
    tot_c = sum(r["callVolume"] for r in ok)
    tot_p = sum(r["putVolume"] for r in ok)
    out = {
        "asOfET": now.strftime("%b %-d, %Y %-I:%M %p ET"),
        "asOfISO": now.isoformat(timespec="seconds"),
        "source": "Yahoo Finance options chains via yfinance (free; quotes may be delayed ~15 min)",
        "universe": {"source": uni.get("source"), "watchlistName": uni.get("watchlistName"), "tickers": tickers},
        "rules": {
            "expiries": "nearest %d expirations within %d days" % (MAX_EXPIRIES, MAX_DAYS),
            "unusual": "contract volume > open interest and volume >= %d; ranked by estimated premium (volume x mid x 100)" % MIN_VOL,
            "volume": "only contracts whose last trade is on the current ET session date count toward volume; Yahoo carries the prior session's volume on contracts that have not traded yet today",
            "baseline": "call volume vs the average of the previous stored trading days (up to %d); builds up over time" % BASELINE_DAYS,
            "aggression": "last trade position in the bid/ask spread: >=60% toward ask = at ask, <=40% = at bid",
        },
        "totals": {"callVolume": tot_c, "putVolume": tot_p,
                   "pcVolumeRatio": round(tot_p / tot_c, 2) if tot_c else None,
                   "unusualCount": len(unusual)},
        "baselineDaysAvailable": len(prev_days),
        "tickers": rows,
        "unusual": unusual[:TOP_UNUSUAL],
        "errors": errors,
        "buildSeconds": None,
    }
    out["buildSeconds"] = round(time.time() - t0, 1)
    save_json(OUT, out)
    print("options-flow: %d/%d tickers ok, %d unusual contracts, %.1fs" % (len(ok), len(tickers), len(unusual), time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
