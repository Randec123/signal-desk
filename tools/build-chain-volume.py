#!/usr/bin/env python3
"""Build data/chain-volume.json for the WickHound Signals "Chain Volume" tab.

Free public data only: DefiLlama's open DEX-volume endpoints (api.llama.fi),
daily volume per chain in USD. No LLM, no API key. Nothing is estimated: a day
with no reported volume for a chain is stored as null and shown as a dash.

DefiLlama's perps/derivatives endpoints return HTTP 402 (paid plan) on the free
tier, so there is no perps toggle; the file records that under "perps".

  python3 tools/build-chain-volume.py            # fetch if older than 3 hours
  python3 tools/build-chain-volume.py --force    # always fetch
  python3 tools/build-chain-volume.py --summary  # (fetch if stale), then print the daily ranking
  python3 tools/build-chain-volume.py --summary --no-fetch   # print only, from the saved file
  python3 tools/build-chain-volume.py --summary --day 2026-11-30
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "chain-volume.json"
API = "https://api.llama.fi/overview/dexs"
ET = ZoneInfo("America/New_York")
FRESH_HOURS = 3
HISTORY_DAYS = 90
DISCLAIMER = (
    "DEX volume from DefiLlama's free public API, reported in USD per UTC day. "
    "It counts spot swaps on DEXs only (not perps, CEX or bridges) and some chains' "
    "totals can include wash or incentive-driven trading. Not a trade signal."
)

# id, label, DefiLlama chain name, note
CHAINS = [
    ("bnb", "BNB Chain", "BSC", ""),
    ("sol", "Solana", "Solana", ""),
    ("robinhood", "Robinhood Chain", "Robinhood Chain", "DefiLlama lists it as \"Robinhood Chain\"; young chain, data starts Jun 2026."),
    ("elysium", "Elysium", "Elysium", "DefiLlama lists it as \"Elysium\" (not the tiny \"Elys\" network); data starts Oct 2026."),
    ("eth", "Ethereum", "Ethereum", ""),
    ("base", "Base", "Base", ""),
    ("arb", "Arbitrum", "Arbitrum", ""),
    ("hl", "Hyperliquid", "Hyperliquid L1", "DefiLlama's \"Hyperliquid L1\" DEX volume is spot only; Hyperliquid perps are not included. There is no separate HyperEVM entry."),
    ("tron", "Tron", "Tron", ""),
    ("sui", "Sui", "Sui", ""),
    ("avax", "Avalanche", "Avalanche", ""),
    ("poly", "Polygon", "Polygon", ""),
]


def eprint(*a: object) -> None:
    print(*a, file=sys.stderr)


def get_json(url: str, tries: int = 3) -> dict:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "wickhound-signals/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def series(url: str) -> dict[str, float]:
    d = get_json(url)
    out: dict[str, float] = {}
    for ts, v in d.get("totalDataChart") or []:
        day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        out[day] = float(v or 0)
    return out


def load_existing(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return None


def is_fresh(d: dict | None) -> bool:
    if not d or not d.get("fetchedAtUTC") or not d.get("days"):
        return False
    try:
        t = datetime.fromisoformat(d["fetchedAtUTC"])
    except ValueError:
        return False
    return datetime.now(timezone.utc) - t < timedelta(hours=FRESH_HOURS)


def fmt_asof(dt: datetime) -> str:
    local = dt.astimezone(ET)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{hour}{local.strftime(':%M %p')} ET, {local.strftime('%b')} {local.day}, {local.year}"


def build() -> dict:
    qs = "?excludeTotalDataChart=false&excludeTotalDataChartBreakdown=true"
    total = series(API + qs)
    per: dict[str, dict[str, float]] = {}
    for cid, _label, llama, _note in CHAINS:
        per[cid] = series(f"{API}/{urllib.parse.quote(llama)}{qs}")
        time.sleep(0.3)
    all_days = sorted(total)
    days = all_days[-HISTORY_DAYS:]
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    latest_complete = max((d for d in days if d < today_utc), default=days[-1])
    partial_day = days[-1] if days[-1] >= today_utc else None

    chains_out = []
    volume: dict[str, list] = {}
    for cid, label, llama, note in CHAINS:
        s = per[cid]
        vals = [round(s[d], 2) if d in s and s[d] > 0 else None for d in days]
        has = any(v is not None for v in vals)
        first = min((d for d, v in s.items() if v > 0), default=None)
        chains_out.append({
            "id": cid, "name": label, "defillama": llama, "note": note,
            "hasData": has, "firstDay": first,
        })
        volume[cid] = vals
    tot = [round(total[d], 2) for d in days]
    other = []
    for i, d in enumerate(days):
        listed = sum((volume[c[0]][i] or 0) for c in CHAINS)
        other.append(round(max(tot[i] - listed, 0), 2))
        if listed > tot[i] * 1.02:
            eprint(f"warning: listed chains exceed DefiLlama total on {d}")
    now = datetime.now(timezone.utc)
    return {
        "asOfET": fmt_asof(now),
        "fetchedAtUTC": now.isoformat(timespec="seconds"),
        "source": "DefiLlama free API (api.llama.fi/overview/dexs, per chain), daily DEX volume in USD, UTC days",
        "disclaimer": DISCLAIMER,
        "days": days,
        "latestCompleteDay": latest_complete,
        "partialDay": partial_day,
        "chains": chains_out,
        "volume": volume,
        "other": other,
        "total": tot,
        "perps": {
            "available": False,
            "note": "DefiLlama's perps/derivatives endpoints require a paid plan (HTTP 402), so perps volume by chain is not included.",
        },
    }


def money(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 1e9:
        return f"${v / 1e9:.2f}B"
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    return f"${v / 1e3:.0f}K"


def summary(d: dict, day: str | None, top: int = 6) -> str:
    days = d["days"]
    day = day or d["latestCompleteDay"]
    if day not in days:
        return f"No data for {day} (range {days[0]} to {days[-1]})."
    i = days.index(day)
    rows = []
    for c in d["chains"]:
        v = d["volume"][c["id"]][i]
        prev = d["volume"][c["id"]][i - 1] if i > 0 else None
        chg = (v / prev - 1) * 100 if v and prev else None
        rows.append((c["name"], v, chg, c))
    rows.sort(key=lambda r: r[1] or 0, reverse=True)
    tot = d["total"][i]
    ptot = d["total"][i - 1] if i > 0 else None
    tchg = (tot / ptot - 1) * 100 if ptot else None

    def line(rank: int, r: tuple) -> str:
        share = f"{(r[1] / tot * 100):.1f}%" if r[1] and tot else "—"
        chg = f"{r[2]:+.1f}%" if r[2] is not None else "n/a"
        return f"{rank}. {r[0]}: {money(r[1])} ({share} of all DEX volume, {chg} d/d)"

    out = [f"DEX volume by chain, {day} (UTC day){' [partial day]' if day == d.get('partialDay') else ''}",
           f"All chains: {money(tot)}" + (f" ({tchg:+.1f}% d/d)" if tchg is not None else "")]
    shown = set()
    for n, r in enumerate(rows[:top], 1):
        out.append(line(n, r))
        shown.add(r[0])
    for n, r in enumerate(rows, 1):
        if r[3]["id"] in ("robinhood", "elysium") and r[0] not in shown:
            out.append(line(n, r))
    out.append(f"Source: DefiLlama free API. Data as of {d['asOfET']}.")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--force", action="store_true", help="fetch even if the file is under 3 hours old")
    ap.add_argument("--no-fetch", action="store_true", help="never fetch; use the saved file")
    ap.add_argument("--summary", action="store_true", help="print the daily ranking")
    ap.add_argument("--day", help="YYYY-MM-DD for --summary (default: latest complete day)")
    a = ap.parse_args()
    out = Path(a.out)
    existing = load_existing(out)
    if not a.no_fetch and (a.force or not is_fresh(existing)):
        try:
            data = build()
            tmp = out.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            tmp.replace(out)
            existing = data
            eprint(f"chain-volume: fetched, latest complete day {data['latestCompleteDay']}")
        except Exception as e:  # noqa: BLE001
            eprint(f"chain-volume: refresh failed, keeping last file: {e}")
            if not existing:
                return 1
    else:
        eprint("chain-volume: fresh (under 3h old) or --no-fetch; skipped refetch")
    if a.summary:
        if not existing:
            eprint("no data file")
            return 1
        print(summary(existing, a.day))
    return 0


if __name__ == "__main__":
    sys.exit(main())
