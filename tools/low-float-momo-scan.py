#!/usr/bin/env python3
"""Fast low-float momentum scanner for WickHound Signals (alerts only).

Catches low-float stocks that are running *before* they clear the full
5 Pillars scan. No LLM, no browser, no orders. Webull is never touched from
this script (the Webull MCP is agent-only, see "Data" below); nothing here
places or modifies an order.

Criteria (all required unless noted; constants below):
  price      $1.00 - $25.00        (5 Pillars uses $2-$20; widened on purpose)
  float      under 20M shares      (Finviz float; Yahoo shares outstanding
                                    under 20M is accepted when Finviz has no row)
  change     up 10% or more on the day vs the prior regular-session close;
             premarket and after-hours prints count
  rel vol    cumulative volume (premarket included) at least 5x the 50-day
             average daily volume
  news       NOT required. A headline published after the prior regular close
             is shown as the catalyst; otherwise the hit says "NO NEWS".

Why it is earlier than 5 Pillars: it needs only the four quantitative gates
(not 3 of 5 with news counted), it re-prices every candidate from Yahoo 1-minute
bars including premarket on every run (Finviz is only used for discovery), and
it is built to run every ~2 minutes in 07:00-11:00 ET.

Dedupe: state/low-float-momo-YYYY-MM-DD.json (gitignored). A ticker alerts once
per session day, again on a new leg (price at least +10% above the last alerted
price), and once more if its first alert had no news and a fresh headline then
appears.

Output: one line per new hit on stdout, nothing at all when there is no new hit.
Diagnostics go to stderr.

Data (all free/public): Finviz screener (float<20M, up 8%+, exact float and
volume), Yahoo day_gainers + small_cap_gainers screeners (real-time-ish movers,
shares outstanding), Yahoo 1m chart with pre/post (live price and cumulative
volume), Yahoo daily chart (50-day avg volume, prior close, day count, splits,
200 SMA, resistance), Yahoo Finance RSS (news).

  python3 /workspace/signal-desk/tools/low-float-momo-scan.py            # live run, writes dedupe state
  python3 /workspace/signal-desk/tools/low-float-momo-scan.py --dry-run  # print hits, do not write alert state
  python3 /workspace/signal-desk/tools/low-float-momo-scan.py --force    # ignore the 07:00-11:00 ET weekday guard
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE_DIR = ROOT / "state"
sys.path.insert(0, str(HERE))

# ---- criteria -------------------------------------------------------------
PRICE_MIN = 1.0
PRICE_MAX = 25.0
FLOAT_MAX_M = 20.0
CHANGE_MIN_PCT = 10.0
RVOL_MIN = 5.0
NEW_LEG_PCT = 10.0          # re-alert when price is this much above the last alerted price
WINDOW_START = (7, 0)       # ET, inclusive
WINDOW_END = (11, 0)        # ET, exclusive
# Discovery is deliberately looser than the gates; exact values come from the 1m refresh.
DISCOVERY_CHANGE_PCT = 7.0
DISCOVERY_PRICE = (0.9, 28.0)
# Two Finviz screens run in parallel and are unioned. Many of the biggest runners
# have no float on Finviz but do have shares outstanding (EZGO, TWG, AIXI on Dec 2),
# so a float-only screen would miss them.
FINVIZ_FILTERS = ("ta_change_u8,sh_float_u20", "ta_change_u8,sh_outstanding_u20")
DISCOVERY_MIN_EST_RVOL = 1.5  # skip fetching when Finviz/Yahoo volume / 3-month avg is below this
WORKERS = 8
NEWS_RECHECK_SECONDS = 300
HEADLINE_MAX = 120
BUILDER_KEYS = ("avg50", "prevClose", "name", "exchange")


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {filename}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- shared pure helpers (also used by backtests/low-float-momo-replay.py) --
def gates(price, change, float_m, rvol) -> dict:
    return {
        "price": price is not None and PRICE_MIN <= price <= PRICE_MAX,
        "float": float_m is not None and 0 < float_m < FLOAT_MAX_M,
        "change": change is not None and change >= CHANGE_MIN_PCT,
        "rvol": rvol is not None and rvol >= RVOL_MIN,
    }


def fetch_intraday(fp, ticker: str, rng: str = "2d", interval: str = "1m") -> list[dict]:
    """Yahoo intraday bars including premarket/after-hours, oldest first.

    Each bar: {"t": epoch seconds, "date": ET date, "o","h","l","c","v"}.
    """
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(ticker)
        + f"?interval={interval}&range={rng}&includePrePost=true"
    )
    data = json.loads(fp.http_get(url, headers={"User-Agent": fp.BROWSER_UA}))
    result = ((data.get("chart") or {}).get("result") or [None])[0]
    if not result:
        return []
    ts = result.get("timestamp") or []
    q = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    out: list[dict] = []
    for i, t in enumerate(ts):
        c = (q.get("close") or [None] * (i + 1))[i]
        if c is None:
            continue
        o = (q.get("open") or [None] * (i + 1))[i]
        h = (q.get("high") or [None] * (i + 1))[i]
        lo = (q.get("low") or [None] * (i + 1))[i]
        v = (q.get("volume") or [0] * (i + 1))[i] or 0
        out.append({
            "t": t,
            "date": datetime.fromtimestamp(t, tz=fp.ET_ZONE).date(),
            "o": o, "h": h, "l": lo, "c": c, "v": v,
        })
    return out


def daily_facts(fp, bars: list[dict], session: date) -> dict:
    """prior regular close, 50-day average volume from daily bars."""
    prior = [b for b in bars if b["date"] < session]
    prev_close = prior[-1]["close"] if prior else None
    _today_vol, avg50 = fp.avg50_from_bars(bars, session)
    return {"avg50": avg50, "prevClose": prev_close}


def live_from_intraday(intra: list[dict], session: date, prev_close: float | None) -> dict | None:
    today = [b for b in intra if b["date"] == session]
    if not today or not prev_close:
        return None
    price = today[-1]["c"]
    vol = float(sum(b["v"] for b in today))
    return {
        "price": price,
        "volume": vol,
        "changePct": (price / prev_close - 1.0) * 100.0,
        "lastBarTime": today[-1]["t"],
        "high": max(b["h"] for b in today if b["h"] is not None),
    }


# ---- state ---------------------------------------------------------------
def alert_state_path(session_date: str) -> Path:
    return STATE_DIR / f"low-float-momo-{session_date}.json"


def cache_path(session_date: str) -> Path:
    return STATE_DIR / f"low-float-momo-cache-{session_date}.json"


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True))
    tmp.replace(path)


# ---- discovery -----------------------------------------------------------
def discover(fp, pa, window: str) -> dict[str, dict]:
    """Finviz low-float gainers + Yahoo gainer screeners, merged by ticker."""
    by: dict[str, dict] = {}
    results: dict[str, object] = {}
    ingest_window = window if window != "closed" else "after-hours"
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            pool.submit(lambda f=f: fp.merge_finviz([], fp.finviz_all(131, f))): f"finviz:{f}"
            for f in FINVIZ_FILTERS
        }
        futs[pool.submit(fp.yahoo_screener, "day_gainers")] = "day_gainers"
        futs[pool.submit(fp.yahoo_screener, "small_cap_gainers")] = "small_cap_gainers"
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                results[name] = fut.result()
            except Exception as err:  # noqa: BLE001
                eprint(f"{name} failed: {err}")
                results[name] = None
    for name, res in results.items():
        if name.startswith("finviz:") and isinstance(res, dict):
            for t, rec in res.items():
                cur = by.get(t)
                if cur is None:
                    by[t] = rec
                else:
                    for k, v in rec.items():
                        if v is not None and cur.get(k) is None:
                            cur[k] = v
            eprint(f"{name}: {len(res)}")
    for scr in ("day_gainers", "small_cap_gainers"):
        quotes = results.get(scr)
        if quotes:
            added = pa.ingest_yahoo_movers(fp, by, quotes, ingest_window)
            eprint(f"yahoo {scr}: {len(quotes)} quotes, {added} new")
    return by


def loose_candidate(rec: dict, cached_float: float | None) -> bool:
    price, chg = rec.get("price"), rec.get("changePct")
    if price is None or chg is None:
        return False
    if not (DISCOVERY_PRICE[0] <= price <= DISCOVERY_PRICE[1]) or chg < DISCOVERY_CHANGE_PCT:
        return False
    if resolve_float(rec, cached_float) is None:
        return False
    vol, avg = rec.get("volume"), rec.get("averageVolume")
    if vol and avg and vol / avg < DISCOVERY_MIN_EST_RVOL:
        return False
    return True


def resolve_float(rec: dict, cached_float: float | None) -> float | None:
    """Float in millions: Finviz float, else cached, else Yahoo shares outstanding (upper bound)."""
    f = rec.get("floatMillion")
    if f is not None and f > 0:
        return f
    if cached_float is not None and cached_float > 0:
        return cached_float
    so = rec.get("sharesOutstandingM")
    if so is not None and 0 < so < FLOAT_MAX_M:
        return so
    return None


# ---- per-ticker work -----------------------------------------------------
def refresh_ticker(fp, ticker: str, session: date, day_cache: dict) -> dict:
    """Live 1m refresh (always) plus daily facts (once per day)."""
    out: dict = {"ticker": ticker}
    facts = day_cache.get(ticker)
    bars = None
    if not facts or not facts.get("avg50") or not facts.get("prevClose"):
        bars = fp.fetch_yahoo_daily(ticker)
        facts = daily_facts(fp, bars, session)
        facts["exchange"] = getattr(bars, "exchange", None)
        out["newFacts"] = facts
    out["bars"] = bars
    intra = fetch_intraday(fp, ticker)
    live = live_from_intraday(intra, session, facts.get("prevClose"))
    out["live"] = live
    out["facts"] = facts
    return out


def fmt_vol(v: float | None) -> str:
    if not v:
        return "n/a"
    if v >= 1e9:
        return f"{v / 1e9:.2f}B"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}K"
    return f"{v:.0f}"


def fmt_rvol(r: float) -> str:
    return f"{r:.0f}x" if r >= 10 else f"{r:.1f}x"


def fmt_float_m(f: float) -> str:
    return f"{f:.2f}M" if f < 1 else f"{f:.1f}M"


def short_headline(fp, news: dict | None, news_ok: bool) -> str:
    if not news:
        return "NO NEWS"
    title = (news.get("headline") or "").strip()
    if len(title) > HEADLINE_MAX:
        title = title[: HEADLINE_MAX - 1].rstrip() + "…"
    when = news.get("timeET") or ""
    if news_ok:
        return f"News: {title} ({when})"
    return f"NO FRESH NEWS (last: {title}, {when})"


def main() -> int:
    ap = argparse.ArgumentParser(description="Fast low-float momentum scanner (alerts only)")
    ap.add_argument("--dry-run", action="store_true", help="print hits but do not write the dedupe state")
    ap.add_argument("--force", action="store_true", help="ignore the 07:00-11:00 ET weekday guard")
    args = ap.parse_args()

    t0 = time.monotonic()
    fp = _load("five_pillars_builder", "build-five-pillars.py")
    pa = _load("pillars_alert", "pillars-alert.py")
    from webull_quote import webull_quote_url

    now = fp.now_et()
    sess = fp.session_info(now)
    session_str = sess["sessionDate"]
    session = date.fromisoformat(session_str)
    window = sess["window"]
    hm = (now.hour, now.minute)
    in_window = fp.is_trading_day(now.date()) and WINDOW_START <= hm < WINDOW_END
    if not args.force and not in_window:
        eprint(f"outside 07:00-11:00 ET weekday window ({fp.format_time_et(now)}); use --force to run anyway")
        return 0

    eprint(f"session {window} {session_str}")
    by = discover(fp, pa, window)
    if not by:
        eprint("no universe from Finviz or Yahoo")
        return 1

    cache = read_json(cache_path(session_str))
    day_cache: dict = cache.get("daily") or {}
    float_cache: dict = cache.get("float") or {}
    news_cache: dict = cache.get("news") or {}
    # Floats seen by the 5 Pillars scan are a free extra source for Yahoo-only names.
    standing = read_json(pa.FUNDAMENTALS_PATH).get("tickers") or {}
    for t, rec in standing.items():
        if isinstance(rec, dict) and rec.get("floatMillion") is not None:
            float_cache.setdefault(t.upper(), rec["floatMillion"])

    cands = [
        rec for rec in by.values()
        if loose_candidate(rec, float_cache.get(rec["ticker"]))
    ]
    cands.sort(key=lambda r: -(r.get("changePct") or 0))
    eprint(f"discovery {len(by)} -> {len(cands)} loose candidates")

    refreshed: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(refresh_ticker, fp, rec["ticker"], session, day_cache): rec["ticker"] for rec in cands}
        for fut in as_completed(futs):
            ticker = futs[fut]
            try:
                refreshed[ticker] = fut.result()
            except Exception as err:  # noqa: BLE001
                eprint(f"refresh {ticker}: {err}")
    for ticker, r in refreshed.items():
        if r.get("newFacts"):
            day_cache[ticker] = r["newFacts"]

    passing: list[dict] = []
    for rec in cands:
        t = rec["ticker"]
        r = refreshed.get(t)
        if not r or not r.get("live"):
            continue
        live, facts = r["live"], r["facts"]
        float_m = resolve_float(rec, float_cache.get(t))
        # Volume from the 1m feed includes premarket; never go below the discovery volume.
        volume = max(live["volume"], rec.get("volume") or 0)
        rvol = volume / facts["avg50"] if facts.get("avg50") else None
        g = gates(live["price"], live["changePct"], float_m, rvol)
        if all(g.values()):
            if rec.get("floatMillion") is None and float_cache.get(t) is None:
                rec["floatNote"] = "shs out"
            passing.append({
                "rec": rec, "ticker": t, "price": live["price"], "changePct": live["changePct"],
                "volume": volume, "rvol": rvol, "floatM": float_m,
                "bars": r.get("bars"), "facts": facts,
            })
    passing.sort(key=lambda h: -h["changePct"])
    eprint(f"passing all four gates: {len(passing)}")

    # ---- dedupe: decide who is new before spending calls on news / labels ----
    state = read_json(alert_state_path(session_str))
    prev_alerts: dict = state.get("alerts") or {}
    ts_now = time.time()

    # news: first sighting, or recheck no-news names every few minutes
    need_news = []
    for h in passing:
        c = news_cache.get(h["ticker"])
        if not c or (not c.get("ok") and ts_now - c.get("checked", 0) >= NEWS_RECHECK_SECONDS):
            need_news.append(h["ticker"])
    prior_close = datetime.fromisoformat(sess["priorCloseISO"])
    if need_news:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = [pool.submit(pa.fetch_news_one, fp, t, prior_close) for t in need_news]
            for fut in as_completed(futs):
                try:
                    t, news, ok = fut.result()
                    news_cache[t] = {"news": news, "ok": ok, "checked": ts_now}
                except Exception as err:  # noqa: BLE001
                    eprint(f"news: {err}")

    new_hits: list[tuple[dict, str]] = []
    for h in passing:
        t = h["ticker"]
        prev = prev_alerts.get(t)
        n = news_cache.get(t) or {}
        news_ok = bool(n.get("ok"))
        if not prev:
            new_hits.append((h, "NEW"))
        elif h["price"] >= prev["price"] * (1 + NEW_LEG_PCT / 100.0):
            gain = (h["price"] / prev["price"] - 1) * 100
            new_hits.append((h, f"NEW LEG +{gain:.0f}% since ${prev['price']:.2f} alert"))
        elif news_ok and not prev.get("hadNews"):
            new_hits.append((h, "NEWS NOW"))

    # ---- enrich only the names we will print ----
    lines: list[str] = []
    if new_hits:
        splits_cache = fp.load_splits_cache(session_str)

        def enrich(h: dict) -> tuple[str, dict]:
            t = h["ticker"]
            bars = h.get("bars")
            if bars is None:
                bars = fp.fetch_yahoo_daily(t)
            rec = h["rec"]
            row = {"ticker": t, "price": h["price"]}
            fp.apply_chart_exchange(rec, bars)
            fp.attach_stage(row, bars, session_str, available=True)
            fp.attach_levels(row, bars, session_str, window=window, available=True)
            if t not in splits_cache:
                splits_cache[t] = fp.resolve_reverse_split(t, session_str, {})
            fp.attach_reverse_split(row, t, session_str, splits_cache)
            return t, row

        rows: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = [pool.submit(enrich, h) for h, _ in new_hits]
            for fut in as_completed(futs):
                try:
                    t, row = fut.result()
                    rows[t] = row
                except Exception as err:  # noqa: BLE001
                    eprint(f"enrich: {err}")
        try:
            fp.save_splits_cache(session_str, splits_cache, now)
        except OSError as err:
            eprint(f"splits cache write failed: {err}")

        stamp = fp.format_time_et(now)
        for h, tag in new_hits:
            t = h["ticker"]
            row = rows.get(t, {})
            n = news_cache.get(t) or {}
            stage = (row.get("stage") or {}).get("label") or "Day ? (unknown)"
            rs = (row.get("reverseSplit") or {}).get("label") or "R/S unknown"
            sma = (row.get("sma200") or {}).get("label") or ""
            res = (row.get("resistance") or {}).get("label") or ""
            rec = h["rec"]
            fl = fmt_float_m(h["floatM"]) + (" (shs out)" if rec.get("floatNote") == "shs out" else "")
            parts = [
                f"LOW-FLOAT MOMO {stamp} [{tag}]",
                f"{t} {pa.fmt_px(h['price'])} {h['changePct']:+.1f}%",
                f"float {fl}",
                f"RVOL {fmt_rvol(h['rvol'])}",
                f"vol {fmt_vol(h['volume'])}",
                stage,
                rs,
            ]
            if sma:
                parts.append(sma)
            if res:
                parts.append(res)
            parts.append(short_headline(fp, n.get("news"), bool(n.get("ok"))))
            parts.append(webull_quote_url(t, rec.get("exchange") or h["facts"].get("exchange")))
            lines.append(" · ".join(parts))
            prev_alerts[t] = {
                "price": h["price"],
                "changePct": h["changePct"],
                "rvol": h["rvol"],
                "timeET": stamp,
                "hadNews": bool(n.get("ok")),
                "tag": tag.split(" ")[0] + (" LEG" if tag.startswith("NEW LEG") else ""),
            }

    if not args.dry_run:
        write_json(alert_state_path(session_str), {
            "sessionDate": session_str,
            "updatedET": fp.format_asof(now),
            "alerts": prev_alerts,
        })
    write_json(cache_path(session_str), {
        "daily": {t: {k: v for k, v in f.items() if k in BUILDER_KEYS} for t, f in day_cache.items()},
        "float": float_cache,
        "news": news_cache,
    })

    if lines:
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
    eprint(f"hits {len(lines)} in {time.monotonic() - t0:.1f}s{' (dry-run)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as err:  # noqa: BLE001
        eprint(f"low-float-momo-scan: {err}")
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
