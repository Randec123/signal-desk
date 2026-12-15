#!/usr/bin/env python3
"""WickHound Signals options-flow alerts: print NEW notable unusual contracts since the last run.

Reads data/options-flow.json (built by tools/build_options_flow.py). Prints at
most 5 short plain-text lines, or nothing at all when there is nothing new.
State (contracts already alerted, per ET session day) is kept in
data/options-flow-alerts-state.json.

Notable = unusual contract (volume > open interest, volume >= 500) with
estimated premium >= $1,000,000. A contract already alerted today is only
reported again if its volume has grown by 50%+ and by 1,000+ contracts since
("added"). On the first run of a session day the current list becomes the
baseline and nothing is printed, so the backlog is not dumped as "new".
Free data only; no trade execution.
"""
import json, os, sys
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "options-flow.json")
STATE = os.path.join(ROOT, "state", "options-flow-alerts-state.json")  # kept out of git (state/ is gitignored)
ET = ZoneInfo("America/New_York")
MIN_PREMIUM = 1_000_000
MAX_ALERTS = 5


def money(v):
    v = float(v or 0)
    if v >= 1e9:
        return "$%.2fB" % (v / 1e9)
    if v >= 1e6:
        return "$%.1fM" % (v / 1e6)
    if v >= 1e3:
        return "$%.0fK" % (v / 1e3)
    return "$%.0f" % v


def load(path, fb):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return fb


def main():
    d = load(SRC, None)
    if not d or not isinstance(d.get("unusual"), list):
        return 0
    try:
        as_of = datetime.fromisoformat(d["asOfISO"]).astimezone(ET)
    except Exception:
        return 0
    now = datetime.now(ET)
    # don't alert on a snapshot from an earlier day
    if as_of.date() != now.date():
        return 0
    day = as_of.date().isoformat()
    state = load(STATE, {})
    first_run_today = state.get("day") != day
    seen = {} if first_run_today else dict(state.get("seen") or {})

    notable = [c for c in d["unusual"] if (c.get("premium") or 0) >= MIN_PREMIUM]
    new = []
    for c in notable:
        key = c.get("contract")
        if not key:
            continue
        prev = seen.get(key)
        vol = c.get("volume") or 0
        if prev is None:
            if not first_run_today:
                new.append((c, "new"))
        elif vol >= prev * 1.5 and vol - prev >= 1000:
            new.append((c, "added"))
        seen[key] = max(vol, prev or 0)

    new.sort(key=lambda x: x[0].get("premium") or 0, reverse=True)
    shown = new[:MAX_ALERTS]
    for c, kind in shown:
        exp = c.get("expiry", "")
        try:
            exp = datetime.fromisoformat(exp).strftime("%b %-d")
        except Exception:
            pass
        otm = c.get("otmPct")
        otm_s = "" if otm is None else (" %.1f%% OTM" % otm if otm >= 0 else " %.1f%% ITM" % -otm)
        voi = c.get("volOI")
        strike = c.get("strike")
        strike_s = ("%g" % strike) if strike is not None else "?"
        line = "%s %s %s%s %s%s: volume %s vs OI %s%s, about %s premium, last %s, %s" % (
            "Unusual" if kind == "new" else "More volume on",
            c.get("ticker"), strike_s, "C" if c.get("type") == "call" else "P", exp, otm_s,
            format(int(c.get("volume") or 0), ","), format(int(c.get("openInterest") or 0), ","),
            (" (%.1fx)" % voi) if voi else "",
            money(c.get("premium")),
            ("$%.2f" % c["last"]) if c.get("last") is not None else "n/a",
            c.get("read") or "side unknown",
        )
        print(line)
    # contracts not shown this run stay unalerted only if they were not new; mark shown ones
    for c, kind in shown:
        seen[c["contract"]] = c.get("volume") or 0
    # new ones beyond top 5 are left unseen so they can surface next run if still notable
    for c, kind in new[MAX_ALERTS:]:
        if kind == "new":
            seen.pop(c["contract"], None)

    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"day": day, "seen": seen, "lastRunET": now.strftime("%b %-d, %Y %-I:%M %p ET"),
                   "lastSnapshot": d.get("asOfISO")}, f, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, STATE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
