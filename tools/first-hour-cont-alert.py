#!/usr/bin/env python3
"""First-hour continuation alert (long side) for Randec's watchlist.

Public data only (Yahoo chart API). No orders, no browser, ~3 s.

Rule set "V2" (the best-supported variant in the Aug 13 - Dec 1, 2026 backtest,
see backtests/first-hour-continuation.md), evaluated on the 9:30-9:45 AM ET bars:
  1. gap vs prior close between +0.5% and +3.0%
  2. first 15 minutes (open -> 9:45 price) >= +1.5%
  3. relative strength: first 15m minus SPY first 15m >= 1.5 points
  4. no 5-minute close below VWAP by 9:45 (VWAP from 9:30, typical price)
  5. 9:45 price above the prior-day high
Also reported (not required): "open-hold" = no trade below the open by more than 0.10% by 9:45
(the original 6th rule; it did NOT help in the backtest, so it is informational only).

The backtest is weak evidence (24 signals / 16 days, win rate 71% with a 51-85% 95% interval).
Every alert line carries that win rate and sample size.

Usage (America/New_York clock):
  python3 /workspace/signal-desk/tools/first-hour-cont-alert.py            # live, run ~9:46 and ~10:01 ET
  python3 /workspace/signal-desk/tools/first-hour-cont-alert.py --date 2026-12-01 --dry-run   # replay a past day (<=59 days back)
  python3 /workspace/signal-desk/tools/first-hour-cont-alert.py --all      # also show near-misses (debug)
Prints one line per NEW hit and nothing when there are none. State: state/first-hour-cont-YYYY-MM-DD.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date as Date
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
WATCHLIST = ["PLTR", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "TSLA",
             "COIN", "MSTR", "CRCL", "NBIS", "HOOD", "ANT"]
BENCH = "SPY"

# --- rule parameters (see backtest) ---
GAP_MIN, GAP_MAX = 0.005, 0.03
F15_MIN = 0.015
RS_MIN = 0.015
OPEN_HOLD_TOL = 0.001

# --- backtest stats embedded in each alert (Aug 13 - Dec 1, 2026, 76 sessions, 14 names) ---
BT_V2 = "backtest V2: 71% win 9:45->10:30 (n=24, CI 51-85%), avg +0.74%, median +1.23%"
BT_V2_HOLD = "with open-hold 60% (n=10)"
BT_NOTE = "weak evidence"

UA = {"User-Agent": "Mozilla/5.0 (compatible; first-hour-cont-alert/1.0)"}


def get_json(url: str, tries: int = 3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.4 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def fetch(sym: str, rng_5m: str):
    """Return (bars_by_day, daily_by_day). Bars are RTH 5m bars as dicts."""
    u5 = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=5m&range={rng_5m}&includePrePost=false"
    u1 = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=3mo"
    d5 = get_json(u5)["chart"]["result"][0]
    d1 = get_json(u1)["chart"]["result"][0]
    q = d5["indicators"]["quote"][0]
    bars: dict[str, list] = {}
    for i, t in enumerate(d5.get("timestamp") or []):
        if q["close"][i] is None or q["open"][i] is None:
            continue
        dt = datetime.fromtimestamp(t, TZ)
        bars.setdefault(dt.date().isoformat(), []).append(
            {"m": dt.hour * 60 + dt.minute, "o": q["open"][i], "h": q["high"][i], "l": q["low"][i],
             "c": q["close"][i], "v": q["volume"][i] or 0})
    q1 = d1["indicators"]["quote"][0]
    daily = {}
    for i, t in enumerate(d1.get("timestamp") or []):
        dt = datetime.fromtimestamp(t, TZ).date().isoformat()
        daily[dt] = {"o": q1["open"][i], "h": q1["high"][i], "l": q1["low"][i], "c": q1["close"][i]}
    return bars, daily


def features(day: str, bars: dict, daily: dict):
    """9:45 features for one symbol on one day, or None if data incomplete."""
    bs = {b["m"]: b for b in bars.get(day, [])}
    if not all(m in bs for m in (570, 575, 580)):
        return None
    ds = sorted(d for d in daily if d < day)
    if not ds:
        return None
    prev = daily[ds[-1]]
    if prev["c"] is None or prev["h"] is None:
        return None
    # Yahoo's first 5m bar "open" is not the first print; use the official daily open when available.
    today = daily.get(day) or {}
    op = today.get("o") or bs[570]["o"]
    first = [bs[570], bs[575], bs[580]]
    price = first[-1]["c"]
    gap = op / prev["c"] - 1
    f15 = price / op - 1
    num = den = 0.0
    vwap_ok = True
    vwap = None
    for b in first:
        tp = (b["h"] + b["l"] + b["c"]) / 3
        num += tp * b["v"]
        den += b["v"]
        if den:
            vwap = num / den
            if b["c"] < vwap:
                vwap_ok = False
    low = min(b["l"] for b in first)
    return {"open": op, "price": price, "prev_close": prev["c"], "pdh": prev["h"], "gap": gap, "f15": f15,
            "vwap_ok": vwap_ok if vwap else None, "vwap": vwap, "low_vs_open": low / op - 1,
            "open_hold": low >= op * (1 - OPEN_HOLD_TOL), "above_pdh": price > prev["h"]}


def evaluate_rules(f: dict, spy_f15: float):
    rs = f["f15"] - spy_f15
    checks = {
        "gap": GAP_MIN <= f["gap"] <= GAP_MAX,
        "f15": f["f15"] >= F15_MIN,
        "rs": rs >= RS_MIN,
        "vwap": bool(f["vwap_ok"]),
        "pdh": f["above_pdh"],
    }
    return all(checks.values()), checks, rs


def fmt_line(sym: str, f: dict, rs: float, now_price: float | None) -> str:
    tick = lambda ok: "✓" if ok else "✗"  # noqa: E731
    vw = f"{(f['price'] / f['vwap'] - 1) * 100:+.1f}%" if f["vwap"] else "n/a"
    pdh_pct = (f["price"] / f["pdh"] - 1) * 100
    late = ""
    if now_price is not None and abs(now_price / f["price"] - 1) > 0.002:
        late = f" · now ${now_price:.2f} ({(now_price / f['price'] - 1) * 100:+.1f}% vs 9:45)"
    tier = "OPEN-HELD" if f["open_hold"] else "open-dipped"
    return (f"{sym} ${f['price']:.2f} — first-hour continuation setup · gap {f['gap'] * 100:+.2f}% · "
            f"15m {f['f15'] * 100:+.2f}% · RS {rs * 100:+.1f}pp vs SPY · VWAP hold {tick(f['vwap_ok'])} ({vw} above) · "
            f"open-hold {tick(f['open_hold'])} (low {f['low_vs_open'] * 100:+.2f}%, {tier}) · "
            f"PDH ${f['pdh']:.2f} broken {tick(f['above_pdh'])} ({pdh_pct:+.1f}%){late} · "
            f"{BT_V2}; {BT_V2_HOLD}; {BT_NOTE}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="replay a past ET date (YYYY-MM-DD), max ~59 days back")
    ap.add_argument("--dry-run", action="store_true", help="do not read or write state")
    ap.add_argument("--all", action="store_true", help="print every name's check (debug), implies --dry-run")
    ap.add_argument("--force", action="store_true", help="ignore the time-of-day window in live mode")
    ap.add_argument("--symbols", help="comma list overriding the watchlist")
    a = ap.parse_args()

    now = datetime.now(TZ)
    day = a.date or now.date().isoformat()
    live = a.date is None
    if live:
        if now.weekday() >= 5:
            return 0
        mins = now.hour * 60 + now.minute
        if not a.force and not (585 <= mins <= 645):  # 9:45 - 10:45 ET only
            return 0
    syms = [s.strip().upper() for s in a.symbols.split(",")] if a.symbols else WATCHLIST
    rng = "5d" if live else "60d"
    names = [BENCH] + [s for s in syms if s != BENCH]
    try:
        with ThreadPoolExecutor(8) as ex:
            data = dict(zip(names, ex.map(lambda s: _safe_fetch(s, rng), names)))
    except Exception as e:  # noqa: BLE001
        print(f"first-hour-cont-alert error: {e}", file=sys.stderr)
        return 1
    spy = data.get(BENCH)
    if not spy:
        print("first-hour-cont-alert error: SPY data unavailable", file=sys.stderr)
        return 1
    spy_f = features(day, spy[0], spy[1])
    if not spy_f:
        return 0  # no 9:30-9:45 bars yet (holiday / too early / replay date outside window)

    state_path = STATE_DIR / f"first-hour-cont-{day}.json"
    dry = a.dry_run or a.all
    seen = {}
    if not dry and state_path.exists():
        try:
            seen = json.loads(state_path.read_text())
        except Exception:  # noqa: BLE001
            seen = {}
    new_lines = []
    for sym in names[1:]:
        d = data.get(sym)
        if not d:
            continue
        f = features(day, d[0], d[1])
        if not f:
            continue
        ok, checks, rs = evaluate_rules(f, spy_f["f15"])
        if a.all:
            print(f"{sym:5} {'HIT ' if ok else '    '} gap {f['gap'] * 100:+.2f} f15 {f['f15'] * 100:+.2f} rs {rs * 100:+.2f} "
                  f"vwap {f['vwap_ok']} pdh {f['above_pdh']} hold {f['open_hold']} checks {checks}")
            continue
        if not ok or sym in seen:
            continue
        last = d[0][day][-1]["c"] if live else None
        new_lines.append(fmt_line(sym, f, rs, last))
        seen[sym] = {"time": now.strftime("%H:%M"), "price": round(f["price"], 4), "gap": round(f["gap"], 5),
                     "f15": round(f["f15"], 5), "rs": round(rs, 5), "open_hold": f["open_hold"]}
    if new_lines and not dry:
        STATE_DIR.mkdir(exist_ok=True)
        state_path.write_text(json.dumps(seen, indent=1))
    for ln in new_lines:
        print(ln)
    return 0


def _safe_fetch(sym: str, rng: str):
    try:
        return fetch(sym, rng)
    except Exception as e:  # noqa: BLE001
        print(f"first-hour-cont-alert: {sym} fetch failed ({e})", file=sys.stderr)
        return None


if __name__ == "__main__":
    sys.exit(main())
