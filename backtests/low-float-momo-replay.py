#!/usr/bin/env python3
"""Replay the low-float momentum scanner over a past session using Yahoo 1m bars.

  python3 backtests/low-float-momo-replay.py 2026-12-02 [--extra T1,T2] [--csv out.csv]

Universe (hindsight, documented limitation): tickers that the 5 Pillars alert
state logged that day, plus --extra, plus (for the latest session only) today's
Finviz/Yahoo gainers. Float: exact Finviz float when known, else the 5 Pillars
float flag from that day's alert state (<20M). Names with no float are skipped.

For each name it finds the first 2-minute scanner slot in 07:00-11:00 ET where all
four gates pass (price $1-25, float <20M, up 10%+, cumulative volume incl.
premarket >= 5x 50-day avg), and compares it with the first time 5 Pillars
alerted (>=3/5) and the first time it reached 5/5.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dtime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / fn)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fp = load("fp", "build-five-pillars.py")
scan = load("scan", "low-float-momo-scan.py")


def hhmm(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def parse_5p_time(s: str) -> int:
    t, ap, _ = s.split()
    h, m = map(int, t.split(":"))
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return h * 60 + m


def load_webull_pre(paths):
    """Compact Webull MCP get_stock_bars (M5, PRE) dump -> {ticker: {epoch_end: volume}}.

    Yahoo reports zero volume for premarket 1m bars, so premarket volume comes
    from Webull 5-minute PRE bars (fetched with the Webull MCP, read-only and saved in
    backtests/data/). Each bar's volume is booked at its END time.
    """
    out: dict[str, dict[int, float]] = {}
    for path in paths:
        for sym, bars in json.loads(Path(path).read_text()).items():
            d = out.setdefault(sym, {})
            for iso, vol in bars.items():
                t = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() + 300
                d[int(t)] = float(vol)
    return out


WEBULL_PRE: dict[str, dict[int, float]] = {}


def analyse(ticker: str, day: date, float_m, list_only: bool = False):
    daily = fp.fetch_yahoo_daily(ticker)
    facts = scan.daily_facts(fp, daily, day)
    if not facts["avg50"] or not facts["prevClose"] or float_m is None:
        return {"ticker": ticker, "skip": "no avg50/prevClose/float"}
    intra = scan.fetch_intraday(fp, ticker, rng="5d")
    today = [b for b in intra if b["date"] == day]
    if not today:
        return {"ticker": ticker, "skip": "no 1m bars"}
    pre_vol = [
        (t, v) for t, v in WEBULL_PRE.get(ticker, {}).items()
        if datetime.fromtimestamp(t - 1, tz=fp.ET_ZONE).date() == day
    ]
    mins = []
    for b in today:
        dt = datetime.fromtimestamp(b["t"], tz=fp.ET_ZONE)
        mins.append((dt.hour * 60 + dt.minute, b))
    def state_at(slot):
        sel = [b for m, b in mins if m <= slot]
        if not sel:
            return None
        price = sel[-1]["c"]
        cutoff = datetime.combine(day, dtime(slot // 60, slot % 60), tzinfo=fp.ET_ZONE).timestamp()
        vol = sum(b["v"] for b in sel) + sum(v for t, v in pre_vol if t <= cutoff)
        chg = (price / facts["prevClose"] - 1) * 100
        rvol = vol / facts["avg50"]
        return price, chg, vol, rvol
    res = {"ticker": ticker, "float": float_m, "prevClose": facts["prevClose"], "avg50": facts["avg50"]}
    if list_only:
        for slot in range(7 * 60, 11 * 60, 2):
            s = state_at(slot)
            if s and scan.gates(s[0], s[1], float_m, 99).get("price") and s[1] >= scan.CHANGE_MIN_PCT:
                res["cand"] = True
                break
        return res
    # first time the four gates were true at any minute (premarket from 4:00)
    first_any = None
    for m, _b in mins:
        s = state_at(m)
        if s and all(scan.gates(s[0], s[1], float_m, s[3]).values()):
            first_any = (m, s)
            break
    res["first_any"] = first_any
    first_slot = None
    for slot in range(7 * 60, 11 * 60, 2):
        s = state_at(slot)
        if s and all(scan.gates(s[0], s[1], float_m, s[3]).values()):
            first_slot = (slot, s)
            break
    res["first_slot"] = first_slot
    if first_slot:
        slot, s = first_slot
        after = [(m, b) for m, b in mins if slot < m <= 11 * 60]
        res["max_high_to_11"] = max((b["h"] for _m, b in after if b["h"]), default=s[0])
        res["px_at_11"] = state_at(11 * 60)[0]
        res["low_to_11"] = min((b["l"] for _m, b in after if b["l"]), default=s[0])
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("date")
    ap.add_argument("--extra", default="")
    ap.add_argument("--csv")
    ap.add_argument("--list-candidates", action="store_true", help="print tickers passing price/float/change at any slot (rvol ignored)")
    ap.add_argument("--webull-pre", nargs="*", default=[str(ROOT / "backtests" / "data" / "webull-premarket-5m-2026-12-01_02.json")], help="Webull get_stock_bars M5 PRE dumps for premarket volume")
    args = ap.parse_args()
    day = date.fromisoformat(args.date)
    WEBULL_PRE.update(load_webull_pre(args.webull_pre))

    state = json.loads((ROOT / "state" / f"pillars-alert-{args.date}.json").read_text())
    alerts = state.get("alerts") or {}
    fundamentals = (json.loads((ROOT / "state" / "pillars-fundamentals.json").read_text()).get("tickers") or {})
    floats: dict[str, float] = {}
    for t, a in alerts.items():
        f = fundamentals.get(t, {}).get("floatMillion")
        if f is not None:
            floats[t] = f
        elif (a.get("pillars") or {}).get("float"):
            floats[t] = 10.0  # known <20M, exact value unknown
    universe = set(alerts) | {t for t in args.extra.split(",") if t}
    if day == fp.now_et().date():
        by = fp.merge_finviz([], fp.finviz_all(131, "ta_change_u10,sh_float_u20")) | {}
        for t, rec in by.items():
            universe.add(t)
            if rec.get("floatMillion") is not None:
                floats[t] = rec["floatMillion"]
        by2 = fp.merge_finviz([], fp.finviz_all(131, "ta_change_u10,sh_outstanding_u20"))
        for t, rec in by2.items():
            universe.add(t)
            if t not in floats:
                f = fundamentals.get(t, {}).get("floatMillion")
                floats[t] = f if f is not None else rec.get("sharesOutstandingM")
    for t in universe:
        if t not in floats and fundamentals.get(t, {}).get("floatMillion") is not None:
            floats[t] = fundamentals[t]["floatMillion"]
    print(f"# universe {len(universe)} tickers; float known for {sum(1 for t in universe if t in floats)}", file=sys.stderr)

    def run(t):
        try:
            return analyse(t, day, floats.get(t), list_only=args.list_candidates)
        except Exception as e:  # noqa: BLE001
            return {"ticker": t, "skip": str(e)[:60]}

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, sorted(universe)))

    if args.list_candidates:
        print(",".join(sorted(r["ticker"] for r in results if r.get("cand"))))
        return
    hits = [r for r in results if r.get("first_slot")]
    hits.sort(key=lambda r: r["first_slot"][0])
    rows = []
    print(f"{'ticker':6} {'1st met':>8} {'scan hit':>9} {'px':>7} {'chg%':>7} {'rvol':>6} {'5P first':>9} {'5P cnt':>6} {'lead(min)':>9} {'max hi->11a':>11} {'11a px':>7}")
    for r in hits:
        slot, (px, chg, vol, rvol) = r["first_slot"]
        a = alerts.get(r["ticker"])
        p5 = parse_5p_time(a["firstAlertET"]) if a else None
        lead = (p5 - slot) if p5 is not None else None
        hi = (r["max_high_to_11"] / px - 1) * 100
        last = (r["px_at_11"] / px - 1) * 100
        rows.append((r["ticker"], hhmm(slot), px, chg, rvol, hhmm(p5) if p5 else "never", a["passed"] if a else 0, lead, hi, last))
        fa = hhmm(r["first_any"][0]) if r.get("first_any") else ""
        print(f"{r['ticker']:6} {fa:>8} {hhmm(slot):>9} {px:7.2f} {chg:7.1f} {rvol:6.1f} {(hhmm(p5) if p5 else 'never'):>9} {(a['passed'] if a else 0):>6} {(lead if lead is not None else ''):>9} {hi:+10.1f}% {last:+6.1f}%")
    n_lead = [x for x in rows if x[7] is not None and x[7] > 0]
    n_same = [x for x in rows if x[7] is not None and x[7] == 0]
    n_late = [x for x in rows if x[7] is not None and x[7] < 0]
    n_never = [x for x in rows if x[7] is None]
    print(f"\nscanner hits {len(hits)} | earlier than 5P {len(n_lead)} (median lead {sorted(x[7] for x in n_lead)[len(n_lead)//2] if n_lead else 0} min) | same slot {len(n_same)} | later {len(n_late)} | never on 5P {len(n_never)}")
    if rows:
        import statistics
        print(f"after-hit move: median max-high-to-11AM {statistics.median(x[8] for x in rows):+.1f}%, median px at 11AM {statistics.median(x[9] for x in rows):+.1f}%, positive at 11AM {sum(1 for x in rows if x[9] > 0)}/{len(rows)}")
    skipped = [r for r in results if r.get("skip")]
    print(f"skipped {len(skipped)}: " + ", ".join(f"{r['ticker']}({r['skip']})" for r in skipped[:15]))
    # 5P names that never produced a scanner hit
    miss = [t for t in alerts if t in floats and not any(h["ticker"] == t for h in hits)]
    five = [t for t in alerts if alerts[t]["passed"] >= 4]
    print(f"5P 4/5+ names with no scanner hit: " + ", ".join(sorted(t for t in five if not any(h['ticker']==t for h in hits))))
    if args.csv:
        import csv
        with open(args.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["ticker", "scan_hit_et", "px", "chg_pct", "rvol", "5p_first_et", "5p_count", "lead_min", "max_high_pct_to_11", "px_at_11_pct"])
            w.writerows(rows)

if __name__ == "__main__":
    main()
