#!/usr/bin/env python3
"""Real-time 3-of-5 Pillars alert scanner for WickHound Signals.

Finds US-listed names meeting at least 3 of the 5 pillars and prints a compact
alert the first time a ticker qualifies each session day, plus a re-alert if
its pillar count later increases. No browser. Designed to finish in ~60s.

The 5 pillars (same gates as tools/build-five-pillars.py):
  1. Demand: up more than 10% vs the prior regular-session close
     (extended-hours price in premarket and after hours)
  2. RVOL: at least 5x the 50-day average volume
  3. News: a headline published after the prior regular-session close
  4. Price: between $2 and $20
  5. Float: under 20 million shares

Data: Finviz public screener (including extended-hours last price/change),
Yahoo day-gainers and small-cap-gainers (pre/post fields when present),
Yahoo chart (50-day average volume and split events), Yahoo Finance RSS headlines.

  python3 /workspace/signal-desk/tools/pillars-alert.py
  python3 /workspace/signal-desk/tools/pillars-alert.py --no-snapshot
  python3 /workspace/signal-desk/tools/pillars-alert.py --dry-run
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE_DIR = ROOT / "state"
SNAPSHOT_PATH = ROOT / "data" / "five-pillars.json"
FUNDAMENTALS_PATH = STATE_DIR / "pillars-fundamentals.json"
WORKERS = 8
ENRICH_CAP = 80
MIN_PASSED = 3

PILLAR_ORDER = ("demand", "rvol", "news", "price", "float")
PILLAR_LABEL = {
    "demand": "demand",
    "rvol": "RVOL",
    "news": "news",
    "price": "price",
    "float": "float",
}


def load_builder():
    path = HERE / "build-five-pillars.py"
    spec = importlib.util.spec_from_file_location("five_pillars_builder", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def state_path(session_date: str) -> Path:
    return STATE_DIR / f"pillars-alert-{session_date}.json"


def atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as err:
        eprint(f"ignored unreadable {path.name}: {err}")
        return {}


def seed_fundamentals(fp: Any, cache: dict[str, dict]) -> None:
    """Reuse float and 50-day volume from the tab snapshot and a standing cache."""
    standing = load_json(FUNDAMENTALS_PATH)
    for ticker, rec in (standing.get("tickers") or {}).items():
        if isinstance(rec, dict):
            cache.setdefault(ticker.upper(), {}).update(
                {k: rec[k] for k in ("avgVolume50d", "floatMillion", "name") if k in rec and rec[k] is not None}
            )
    snap = load_json(SNAPSHOT_PATH)
    for row in (snap.get("meets5") or []) + (snap.get("nearMiss") or []):
        ticker = (row.get("ticker") or "").upper()
        if not ticker:
            continue
        cur = cache.setdefault(ticker, {})
        if row.get("avgVolume50d") and not cur.get("avgVolume50d"):
            cur["avgVolume50d"] = row["avgVolume50d"]
        if row.get("floatMillion") is not None and cur.get("floatMillion") is None:
            cur["floatMillion"] = row["floatMillion"]
        if row.get("name") and not cur.get("name"):
            cur["name"] = row["name"]


def save_fundamentals(cache: dict[str, dict], now_iso: str) -> None:
    tickers: dict[str, dict] = {}
    for ticker, rec in sorted(cache.items()):
        slim = {k: rec[k] for k in ("avgVolume50d", "floatMillion", "name") if rec.get(k) is not None}
        if slim:
            tickers[ticker] = slim
    atomic_write(FUNDAMENTALS_PATH, {"updatedISO": now_iso, "tickers": tickers})


def apply_fundamentals(rec: dict, cache: dict[str, dict]) -> None:
    cached = cache.get(rec["ticker"]) or {}
    if rec.get("avgVolume50d") is None and cached.get("avgVolume50d"):
        rec["avgVolume50d"] = cached["avgVolume50d"]
        vol = rec.get("volume")
        if vol and rec["avgVolume50d"]:
            rec["rvol"] = vol / rec["avgVolume50d"]
            rec["rvolSource"] = rec.get("rvolSource") or "yahoo-50d-cache"
    if rec.get("floatMillion") is None and cached.get("floatMillion") is not None:
        rec["floatMillion"] = cached["floatMillion"]
        rec["floatSource"] = rec.get("floatSource") or "cache"
    if cached.get("name") and rec.get("name") in (None, rec["ticker"]):
        rec["name"] = cached["name"]


def ingest_yahoo_movers(fp: Any, by: dict[str, dict], quotes: list[dict], window: str) -> int:
    """Merge Yahoo gainer quotes without treating yesterday's cash session as today's premarket move.

    In premarket, Yahoo's regularMarketPreviousClose is still the *prior* session
    close (Friday on a Tuesday morning), and regularMarketPrice is the last
    completed regular close. Demand must use that last regular close. After
    hours, regularMarketPreviousClose is the prior day and postMarketPrice is
    the extended print; change is that print versus the prior close.
    """
    added = 0
    for q in quotes:
        if (q.get("quoteType") or "").upper() != "EQUITY":
            continue
        ticker = (q.get("symbol") or "").strip().upper()
        if not ticker or not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", ticker):
            continue
        pre_px, pre_chg, pre_vol = fp._f(q.get("preMarketPrice")), fp._f(q.get("preMarketChangePercent")), fp._f(q.get("preMarketVolume"))
        post_px, post_chg, post_vol = fp._f(q.get("postMarketPrice")), fp._f(q.get("postMarketChangePercent")), fp._f(q.get("postMarketVolume"))
        reg_px, reg_chg, reg_vol = fp._f(q.get("regularMarketPrice")), fp._f(q.get("regularMarketChangePercent")), fp._f(q.get("regularMarketVolume"))
        prev_reg = fp._f(q.get("regularMarketPreviousClose"))
        full_px, full_chg = fp._f(q.get("fulldayPrice")), fp._f(q.get("fulldayChangePercent"))

        px = chg = vol = prior = None
        if window == "premarket":
            if pre_px is None and pre_chg is None:
                # No premarket print. Do not import yesterday's regular-session gainers.
                if ticker in by:
                    rec = by[ticker]
                    if rec.get("name") in (None, ticker):
                        rec["name"] = q.get("shortName") or q.get("longName") or rec.get("name")
                    if rec.get("averageVolume") is None:
                        rec["averageVolume"] = fp._f(q.get("averageDailyVolume3Month") or q.get("averageDailyVolume10Day"))
                continue
            prior = reg_px or prev_reg
            px = pre_px if pre_px is not None else full_px
            if px is not None and prior not in (None, 0):
                chg = (px - prior) / prior * 100.0
            else:
                chg = pre_chg if pre_chg is not None else full_chg
            vol = pre_vol
        elif window in ("after-hours", "closed"):
            prior = prev_reg
            px = post_px if post_px is not None else (full_px if full_px is not None else reg_px)
            if px is not None and prior not in (None, 0):
                chg = (px - prior) / prior * 100.0
            else:
                chg = full_chg if full_chg is not None else reg_chg
            vol = None
            if reg_vol or post_vol:
                vol = (reg_vol or 0) + (post_vol or 0)
        else:
            prior = prev_reg
            px, chg, vol = reg_px, reg_chg, reg_vol

        rec = by.get(ticker)
        if rec is None:
            rec = {
                "ticker": ticker,
                "name": q.get("shortName") or q.get("longName") or ticker,
                "sector": None,
                "industry": None,
                "country": None,
                "exchange": q.get("fullExchangeName") or q.get("exchange"),
                "price": None,
                "prevClose": prior,
                "changePct": None,
                "volume": None,
                "averageVolume": fp._f(q.get("averageDailyVolume3Month") or q.get("averageDailyVolume10Day")),
                "relativeVolume": None,
                "floatMillion": None,
                "sharesOutstandingM": None,
                "source": "yahoo",
            }
            by[ticker] = rec
            added += 1
        else:
            if rec.get("name") in (None, ticker):
                rec["name"] = q.get("shortName") or q.get("longName") or rec.get("name")
            if rec.get("exchange") is None:
                rec["exchange"] = q.get("fullExchangeName") or q.get("exchange")
            if rec.get("averageVolume") is None:
                rec["averageVolume"] = fp._f(q.get("averageDailyVolume3Month") or q.get("averageDailyVolume10Day"))
        # Finviz already has a live extended quote in pre/post; only fill gaps
        # or replace when we have a real extended print.
        if rec.get("prevClose") is None and prior is not None:
            rec["prevClose"] = prior
        if px is not None and (rec.get("price") is None or rec.get("source") == "yahoo"):
            rec["price"] = px
        if chg is not None and (rec.get("changePct") is None or rec.get("source") == "yahoo"):
            rec["changePct"] = chg
        if vol is not None and (rec.get("volume") is None or rec.get("source") == "yahoo"):
            rec["volume"] = vol
        so = fp._f(q.get("sharesOutstanding"))
        if so and rec.get("sharesOutstandingM") is None:
            rec["sharesOutstandingM"] = so / 1_000_000.0
        if rec.get("relativeVolume") is None and rec.get("volume") and rec.get("averageVolume"):
            if rec["averageVolume"] > 0:
                rec["relativeVolume"] = rec["volume"] / rec["averageVolume"]
    return added


def fetch_finviz(fp: Any, filt: str) -> dict[str, dict]:
    rows = fp.finviz_all(141, filt)
    return fp.merge_finviz(rows, [])


def fetch_yahoo(fp: Any, scr_id: str, window: str) -> list[dict]:
    quotes = fp.yahoo_screener(scr_id)
    eprint(f"yahoo {scr_id} {len(quotes)}")
    return quotes


def collect_universe(fp: Any, window: str) -> tuple[dict[str, dict], set[str], bool, bool]:
    """Finviz + Yahoo movers, including extended-hours last prices from Finviz."""
    by: dict[str, dict] = {}
    low_float: set[str] = set()
    finviz_ok = False
    yahoo_ok = False
    screens = {
        "demand10": "ta_change_u10",
        # Up 5%+ with a reported float under 20M: catches 3/5 names that are
        # not yet up 10%, and flags the float pillar without a per-ticker page.
        "lowfloat": "ta_change_u5,sh_float_u20",
    }
    yahoo_ids = ("day_gainers", "small_cap_gainers")
    results: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            pool.submit(fetch_finviz, fp, filt): ("finviz", name)
            for name, filt in screens.items()
        }
        for scr in yahoo_ids:
            futs[pool.submit(fetch_yahoo, fp, scr, window)] = ("yahoo", scr)
        for fut in as_completed(futs):
            kind, name = futs[fut]
            try:
                results[(kind, name)] = fut.result()
            except Exception as err:
                eprint(f"{kind} {name} failed: {err}")
                results[(kind, name)] = None

    demand = results.get(("finviz", "demand10"))
    if isinstance(demand, dict) and demand:
        by.update(demand)
        finviz_ok = True
        eprint(f"finviz up10 {len(demand)}")
    low = results.get(("finviz", "lowfloat"))
    if isinstance(low, dict) and low:
        finviz_ok = True
        low_float.update(low.keys())
        for ticker, rec in low.items():
            if ticker not in by:
                by[ticker] = rec
            else:
                for k, v in rec.items():
                    if v is not None and by[ticker].get(k) is None:
                        by[ticker][k] = v
        eprint(f"finviz low-float-u20 {len(low)}")

    ingest_window = window if window != "closed" else "after-hours"
    for scr in yahoo_ids:
        quotes = results.get(("yahoo", scr))
        if quotes:
            yahoo_ok = True
            added = ingest_yahoo_movers(fp, by, quotes, ingest_window)
            eprint(f"yahoo {scr} merged, {added} new")
    return by, low_float, finviz_ok, yahoo_ok


def shortlist(rec: dict) -> bool:
    """Keep names that can still reach 3/5 once 50-day RVOL and news are filled."""
    change = rec.get("changePct") or 0.0
    price = rec.get("price")
    rvol = rec.get("rvol") if rec.get("rvol") is not None else rec.get("relativeVolume")
    float_m = rec.get("floatMillion")
    demand = change > 10.0
    price_ok = price is not None and 2.0 <= price <= 20.0
    price_near = price is not None and 1.0 <= price <= 30.0
    rvol_ok = rvol is not None and rvol >= 5.0
    rvol_near = rvol is not None and rvol >= 1.5
    float_ok = (float_m is not None and 0 < float_m < 20.0) or rec.get("floatUnder20")
    quant = int(demand) + int(price_ok) + int(bool(rvol_ok)) + int(bool(float_ok))
    if quant >= 2:
        return True
    if demand and price_near:
        return True
    if demand and float_ok and rvol_near:
        return True
    if price_ok and float_ok and (rvol_near or change > 5.0):
        return True
    return False


def enrich_one(fp: Any, rec: dict) -> None:
    ticker = rec["ticker"]
    if rec.get("avgVolume50d") is None or rec.get("dailyBars") is None:
        try:
            bars = fp.fetch_yahoo_daily(ticker)
            rec["dailyBars"] = bars
            rec["dailyBarsOk"] = True
            fp.apply_chart_exchange(rec, bars)
            today_vol, avg50 = fp.avg50_from_bars(bars, fp.now_et().date())
            if avg50 and avg50 > 0 and rec.get("avgVolume50d") is None:
                rec["avgVolume50d"] = avg50
                vol = today_vol if today_vol else rec.get("volume")
                if vol:
                    rec["rvol"] = vol / avg50
                    rec["rvolSource"] = "yahoo-50d"
                    if rec.get("volume") is None:
                        rec["volume"] = today_vol
        except Exception as err:
            rec["dailyBarsOk"] = False
            eprint(f"chart {ticker}: {err}")
    if rec.get("rvol") is None and rec.get("relativeVolume") is not None:
        rec["rvol"] = rec["relativeVolume"]
        rec["rvolSource"] = rec.get("rvolSource") or "finviz-avg"


def fetch_news_one(fp: Any, ticker: str, prior_close: datetime) -> tuple[str, dict | None, bool]:
    items = fp.fetch_news(ticker)
    news, news_ok = fp.pick_news(items, prior_close)
    return ticker, news, news_ok


def score_row(fp: Any, rec: dict, prior_close: datetime, news: dict | None, news_ok: bool) -> dict:
    row = fp.score(rec, prior_close, news, news_ok)
    if not row["pillars"]["float"] and rec.get("floatUnder20"):
        row["pillars"]["float"] = True
        row["failed"] = [k for k, v in row["pillars"].items() if not v]
        row["passed"] = 5 - len(row["failed"])
        row["floatNote"] = rec.get("floatNote") or "<20M"
    session = rec.get("session") or row.get("session")
    if session == "after-hours":
        row["session"] = "after-hours"
        row["sessionLabel"] = "after hours"
    elif session == "premarket":
        row["session"] = "premarket"
        row["sessionLabel"] = "premarket"
    else:
        row["session"] = session
        row["sessionLabel"] = session or "regular"
    return row


def apply_stage(fp: Any, rec: dict, row: dict, session_date: str, window: str | None = None) -> None:
    bars = rec.get("dailyBars")
    bars_ok = rec.get("dailyBarsOk")
    if bars is None and bars_ok is not False:
        try:
            bars = fp.fetch_yahoo_daily(rec["ticker"])
            rec["dailyBars"] = bars
            rec["dailyBarsOk"] = True
            fp.apply_chart_exchange(rec, bars)
            bars_ok = True
        except Exception as err:
            rec["dailyBarsOk"] = False
            bars_ok = False
            eprint(f"stage chart {rec.get('ticker')}: {err}")
    fp.attach_stage(row, bars, session_date, available=bars_ok is not False)
    fp.attach_levels(row, bars, session_date, window=window, available=bars_ok is not False)


def fmt_px(price: float | None) -> str:
    if price is None:
        return "n/a"
    if price < 1:
        return f"${price:.4f}"
    if price < 10:
        return f"${price:.2f}"
    return f"${price:.2f}"


def fmt_chg(change: float | None) -> str:
    if change is None:
        return "n/a"
    return f"{change:+.2f}%"


def fmt_rvol(rvol: float | None) -> str:
    if rvol is None:
        return ""
    if rvol >= 100:
        txt = f"{rvol:.0f}"
    elif rvol >= 10:
        txt = f"{rvol:.1f}"
    else:
        txt = f"{rvol:.2f}".rstrip("0").rstrip(".")
    return txt + "x"


def fmt_float(row: dict) -> str:
    val = row.get("floatMillion")
    if val is None:
        return row.get("floatNote") or "<20M"
    if val < 1:
        txt = f"{val:.2f}"
    else:
        txt = f"{val:.2f}".rstrip("0").rstrip(".")
    return txt + "M"


def pillar_bits(row: dict) -> tuple[str, str]:
    passed: list[str] = []
    pillars = row.get("pillars") or {}
    if pillars.get("demand"):
        passed.append("demand")
    if pillars.get("rvol"):
        bit = "RVOL"
        rtxt = fmt_rvol(row.get("rvol"))
        if rtxt:
            bit += f" {rtxt}"
        passed.append(bit)
    if pillars.get("news"):
        passed.append("news")
    if pillars.get("price"):
        passed.append("price")
    if pillars.get("float"):
        passed.append(f"float {fmt_float(row)}")
    missing = [PILLAR_LABEL[k] for k in PILLAR_ORDER if not pillars.get(k)]
    return ", ".join(passed), (", ".join(missing) if missing else "none")


def tradingview_url(ticker: str) -> str:
    return f"https://www.tradingview.com/chart/?symbol={ticker}"


def headline_when(fp: Any, news: dict) -> str:
    raw = news.get("timeISO") or ""
    try:
        dt = datetime.fromisoformat(raw)
        return fp.format_asof(dt)
    except (TypeError, ValueError):
        return news.get("timeET") or ""


def format_headline(fp: Any, news: dict | None, news_ok: bool) -> list[str]:
    if not news:
        return ["No recent Yahoo headline"]
    when = headline_when(fp, news)
    title = news.get("headline") or ""
    url = news.get("url") or ""
    prefix = "Headline" if news_ok else "Last headline (before prior close)"
    line = f"{prefix}: {title}"
    if when:
        line += f" ({when})"
    lines = [line]
    if url:
        lines.append(url)
    return lines


def format_name(fp: Any, row: dict, prev_passed: int | None) -> str:
    ticker = row["ticker"]
    n = row.get("passed") or 0
    passed_txt, missing_txt = pillar_bits(row)
    if prev_passed is None:
        grade = f"{n}/5"
    else:
        grade = f"upgraded {prev_passed}/5 → {n}/5"
    session = row.get("sessionLabel") or row.get("session") or ""
    stage = (row.get("stage") or {}).get("label") or ""
    head = (
        f"{ticker} {fmt_px(row.get('price'))} {fmt_chg(row.get('changePct'))} "
        f"— {grade} ({passed_txt}; missing {missing_txt}) · {session}"
    )
    if stage:
        head += f" · {stage}"
    rs = (row.get("reverseSplit") or {}).get("label") or ""
    if rs:
        head += f" · {rs}"
    sma = (row.get("sma200") or {}).get("label") or ""
    if sma:
        head += f" · {sma}"
    res = (row.get("resistance") or {}).get("label") or ""
    if res:
        head += f" · {res}"
    lines = [head]
    lines.extend(format_headline(fp, row.get("news"), bool((row.get("pillars") or {}).get("news"))))
    lines.append(tradingview_url(ticker))
    return "\n".join(lines)


def format_alerts(fp: Any, now_et_label: str, session_label: str, items: list[tuple[dict, int | None]]) -> str:
    header = f"5 Pillars alert — {now_et_label} {session_label}"
    blocks = [format_name(fp, row, prev) for row, prev in items]
    return header + "\n\n" + "\n\n".join(blocks) + "\n"


def build_snapshot(fp: Any, now: datetime, sess: dict, by: dict[str, dict], rows: list[dict], finviz_ok: bool, yahoo_ok: bool) -> dict:
    meets5 = [r for r in rows if r["passed"] == 5]
    near = [r for r in rows if r["passed"] == 4]
    meets3 = [r for r in rows if r["passed"] == 3]
    meets5.sort(key=lambda r: (-(r.get("changePct") or 0), -(r.get("rvol") or 0)))
    near.sort(key=lambda r: (-(r.get("changePct") or 0), -(r.get("rvol") or 0)))
    meets3.sort(key=lambda r: (-(r.get("changePct") or 0), -(r.get("rvol") or 0)))
    notes = [
        "Demand, relative volume, price, and float follow the thresholds spoken in the video. "
        "News is a yes/no pillar there; a headline counts here if it was published after the prior regular-session close.",
        "Demand uses the extended-hours last price versus the prior regular-session close in premarket and after hours.",
        "When a 50-day Yahoo volume average is unavailable, RVOL falls back to Finviz average volume and is labeled finviz-avg.",
        "In premarket, RVOL is premarket volume divided by the 50-day full-day average, so it often reads low before the cash open.",
        "This snapshot was written by the 3-of-5 alert scanner. A 3-out-of-5 watch list is in meets3.",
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
        "asOfET": fp.format_asof(now),
        "asOfISO": now.isoformat(),
        "session": sess["window"],
        "sessionDate": sess["sessionDate"],
        "priorCloseET": sess["priorCloseET"],
        "source": fp.SOURCE,
        "disclaimer": fp.DISCLAIMER,
        "video": fp.VIDEO,
        "gates": fp.GATES,
        "stageRule": fp.STAGE_RULE,
        "reverseSplitRule": fp.REVERSE_SPLIT_RULE,
        "levelsRule": fp.LEVELS_RULE,
        "notes": notes,
        "universeCount": len(by),
        "meets5": meets5,
        "nearMiss": near,
        "meets3": meets3,
    }


def scan(fp: Any, write_snapshot: bool, dry_run: bool = False) -> int:
    t0 = time.monotonic()
    now = fp.now_et()
    sess = fp.session_info(now)
    if not fp.is_trading_day(now.date()) and sess["window"] == "closed":
        eprint(f"not a trading session ({sess['sessionDate']}); skipping")
        return 0
    prior_close = datetime.fromisoformat(sess["priorCloseISO"])
    window = sess["window"]
    eprint(f"session {window} {sess['sessionDate']} prior close {sess['priorCloseET']}")

    by, low_float, finviz_ok, yahoo_ok = collect_universe(fp, window)
    if not by:
        raise RuntimeError("No universe from Finviz or Yahoo screeners")

    fund: dict[str, dict] = {}
    seed_fundamentals(fp, fund)
    daily_state = load_json(state_path(sess["sessionDate"]))
    for ticker, rec in (daily_state.get("fundamentals") or {}).items():
        if isinstance(rec, dict):
            fund.setdefault(ticker.upper(), {}).update(
                {k: rec[k] for k in ("avgVolume50d", "floatMillion", "name") if rec.get(k) is not None}
            )

    session_tag = "regular" if window in ("closed",) else window
    if window == "after-hours":
        session_tag = "after-hours"
    elif window == "premarket":
        session_tag = "premarket"

    for rec in by.values():
        rec["session"] = session_tag
        if rec["ticker"] in low_float:
            rec["floatUnder20"] = True
            rec.setdefault("floatNote", "<20M")
        if rec.get("relativeVolume") is None and rec.get("volume") and rec.get("averageVolume"):
            if rec["averageVolume"] > 0:
                rec["relativeVolume"] = rec["volume"] / rec["averageVolume"]
        apply_fundamentals(rec, fund)

    targets = [rec for rec in by.values() if shortlist(rec)]
    targets.sort(key=lambda r: -(r.get("changePct") or 0))
    if len(targets) > ENRICH_CAP:
        eprint(f"shortlist capped {ENRICH_CAP} of {len(targets)}")
        targets = targets[:ENRICH_CAP]
    else:
        eprint(f"shortlist {len(targets)} of {len(by)}")

    need_chart = [rec for rec in targets if rec.get("avgVolume50d") is None]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = [pool.submit(enrich_one, fp, rec) for rec in need_chart]
        for fut in as_completed(futs):
            fut.result()

    for rec in targets:
        if rec.get("rvol") is None and rec.get("relativeVolume") is not None:
            rec["rvol"] = rec["relativeVolume"]
            rec["rvolSource"] = rec.get("rvolSource") or "finviz-avg"

    news_targets = []
    for rec in targets:
        tmp = score_row(fp, rec, prior_close, None, False)
        quant = sum(1 for k in ("demand", "rvol", "price", "float") if tmp["pillars"][k])
        if quant >= 2:
            news_targets.append(rec)
    eprint(f"news targets {len(news_targets)}")

    news_map: dict[str, tuple[dict | None, bool]] = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = [pool.submit(fetch_news_one, fp, rec["ticker"], prior_close) for rec in news_targets]
        for fut in as_completed(futs):
            ticker, news, news_ok = fut.result()
            news_map[ticker] = (news, news_ok)

    rows: list[dict] = []
    rec_by_ticker: dict[str, dict] = {}
    for rec in targets:
        news, news_ok = news_map.get(rec["ticker"], (None, False))
        row = score_row(fp, rec, prior_close, news, news_ok)
        if rec.get("avgVolume50d") and rec["ticker"] not in fund:
            fund[rec["ticker"]] = {}
        if rec["ticker"] in fund or rec.get("avgVolume50d") or rec.get("floatMillion") is not None:
            cur = fund.setdefault(rec["ticker"], {})
            if rec.get("avgVolume50d"):
                cur["avgVolume50d"] = rec["avgVolume50d"]
            if rec.get("floatMillion") is not None:
                cur["floatMillion"] = rec["floatMillion"]
            if rec.get("name"):
                cur["name"] = rec["name"]
        if row["passed"] >= MIN_PASSED:
            rows.append(row)
            rec_by_ticker[row["ticker"]] = rec

    need_stage = [rec_by_ticker[r["ticker"]] for r in rows if rec_by_ticker[r["ticker"]].get("dailyBars") is None and rec_by_ticker[r["ticker"]].get("dailyBarsOk") is not False]
    if need_stage:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = [pool.submit(enrich_one, fp, rec) for rec in need_stage]
            for fut in as_completed(futs):
                fut.result()
        eprint(f"stage charts {len(need_stage)}")
    for row in rows:
        apply_stage(fp, rec_by_ticker[row["ticker"]], row, sess["sessionDate"], window=sess.get("window"))

    splits_cache = fp.load_splits_cache(sess["sessionDate"])
    need_splits = [row["ticker"] for row in rows if row["ticker"] not in splits_cache]
    if need_splits:
        def fetch_split(ticker: str) -> tuple[str, dict]:
            local: dict[str, dict] = {}
            info = fp.resolve_reverse_split(ticker, sess["sessionDate"], local)
            return ticker, info

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = [pool.submit(fetch_split, ticker) for ticker in need_splits]
            for fut in as_completed(futs):
                ticker, info = fut.result()
                splits_cache[ticker] = info
        eprint(f"split events {len(need_splits)}")
    for row in rows:
        fp.attach_reverse_split(row, row["ticker"], sess["sessionDate"], splits_cache)
    try:
        fp.save_splits_cache(sess["sessionDate"], splits_cache, now)
    except OSError as err:
        eprint(f"splits cache write failed: {err}")

    rows.sort(key=lambda r: (-r["passed"], -(r.get("changePct") or 0), -(r.get("rvol") or 0)))
    eprint(
        f"qualified {len(rows)} at 3+ "
        f"(5/5={sum(1 for r in rows if r['passed']==5)} "
        f"4/5={sum(1 for r in rows if r['passed']==4)} "
        f"3/5={sum(1 for r in rows if r['passed']==3)})"
    )

    prev_alerts: dict[str, dict] = daily_state.get("alerts") or {}
    new_items: list[tuple[dict, int | None]] = []
    next_alerts = dict(prev_alerts)
    for row in rows:
        ticker = row["ticker"]
        prev = prev_alerts.get(ticker) or {}
        prev_passed = prev.get("passed")
        if prev_passed is None or row["passed"] > int(prev_passed):
            new_items.append((row, None if prev_passed is None else int(prev_passed)))
            next_alerts[ticker] = {
                "passed": row["passed"],
                "pillars": row["pillars"],
                "price": row.get("price"),
                "changePct": row.get("changePct"),
                "firstAlertET": prev.get("firstAlertET") or fp.format_time_et(now),
                "lastAlertET": fp.format_time_et(now),
            }

    if write_snapshot:
        snap = build_snapshot(fp, now, sess, by, rows, finviz_ok, yahoo_ok)
        try:
            from continuation_tracker import enrich_five_pillars
            enrich_five_pillars(snap)
        except Exception as err:
            eprint(f"continuation enrichment skipped: {err}")
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(SNAPSHOT_PATH, snap)
        eprint(
            f"wrote {SNAPSHOT_PATH} as of {snap['asOfET']}: "
            f"{len(snap['meets5'])} meet 5/5, {len(snap['nearMiss'])} near-miss 4/5, "
            f"{len(snap['meets3'])} watch 3/5"
        )

    if dry_run:
        eprint(f"dry-run: not writing alert state; would alert {len(new_items)}")
    else:
        save_fundamentals(fund, now.isoformat())
        atomic_write(
            state_path(sess["sessionDate"]),
            {
                "sessionDate": sess["sessionDate"],
                "updatedET": fp.format_asof(now),
                "updatedISO": now.isoformat(),
                "alerts": next_alerts,
                "fundamentals": {
                    t: {k: v for k, v in rec.items() if v is not None}
                    for t, rec in fund.items()
                    if rec
                },
            },
        )

    session_label = "after hours" if window == "after-hours" else window
    if new_items:
        sys.stdout.write(format_alerts(fp, fp.format_time_et(now), session_label, new_items))
        sys.stdout.flush()
    eprint(f"alerts {len(new_items)} in {time.monotonic() - t0:.1f}s")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Print new or upgraded 3-of-5 Pillars alerts")
    parser.add_argument(
        "--no-snapshot",
        action="store_true",
        help="Do not update data/five-pillars.json",
    )
    parser.add_argument(
        "--write-snapshot",
        action="store_true",
        help="Update data/five-pillars.json (default). Kept for routine clarity.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not write alert state. Combine with --write-snapshot to refresh the JSON only.",
    )
    args = parser.parse_args()
    # Routine default writes both. --dry-run writes nothing unless
    # --write-snapshot is also set, in which case only the JSON snapshot is updated.
    if args.dry_run:
        write_snapshot = args.write_snapshot
    else:
        write_snapshot = not args.no_snapshot
    try:
        fp = load_builder()
        return scan(fp, write_snapshot=write_snapshot, dry_run=args.dry_run)
    except Exception as err:
        eprint(f"pillars-alert: {err}")
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
