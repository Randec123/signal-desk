#!/usr/bin/env python3
"""Build data/mag7.json for the WickHound Signals Mag 7 scoreboard.

Reuses /workspace/recap/premarket/fetch.py (the Before the Bell data layer):
Yahoo Finance charts and RSS, floor pivots, and relative volume. RVOL prefers a
fresh Webull file at recap/premarket/webull-volume.json, then a cached
same-clock-window value, else a dash. Never invents a relative-volume figure.

  python3 tools/build-mag7.py
  python3 tools/build-mag7.py --out data/mag7.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from webull_quote import KNOWN_EXCHANGE  # noqa: E402
DEFAULT_OUT = ROOT / "data" / "mag7.json"
PREMARKET_LIB = Path("/workspace/recap/premarket")
ET_ZONE = ZoneInfo("America/New_York")
RVOL_HIGHLIGHT = 1.5
RVOL_MIN_DAYS = 5
RVOL_TARGET_DAYS = 10
WEBULL_FRESH_MIN = 30

sys.path.insert(0, str(PREMARKET_LIB))
import fetch as pf  # noqa: E402


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def now_et() -> datetime:
    return datetime.now(ET_ZONE)


def format_asof(dt: datetime) -> str:
    local = dt.astimezone(ET_ZONE)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{hour}{local.strftime(':%M %p')} ET, {local.strftime('%b')} {local.day}, {local.year}"


def format_time_et(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return pf.fmt_time(dt, with_date=False)


def dashboard_session(now: datetime | None = None) -> dict:
    """Session window for a live scoreboard (not the morning-show default)."""
    now = now or now_et()
    today = now.date()
    hm = now.hour * 60 + now.minute
    trading = pf.is_trading_day(today)

    if trading and 4 * 60 <= hm < 9 * 60 + 30:
        cash = today
        prior = pf.previous_trading_day(today)
        window = "premarket"
        label = "premarket"
        price_session = "premarket"
        pack_session, pack_prior, pack_window = today, prior, "premarket"
    elif trading and 9 * 60 + 30 <= hm < 16 * 60:
        cash = today
        prior = pf.previous_trading_day(today)
        window = "regular"
        label = "regular session"
        price_session = "regular"
        pack_session, pack_prior, pack_window = today, prior, "regular"
    elif trading and 16 * 60 <= hm < 20 * 60:
        cash = today
        prior = pf.previous_trading_day(today)
        window = "after-hours"
        label = "after-hours"
        price_session = "after-hours"
        pack_session, pack_prior, pack_window = pf.next_trading_day(today), today, "after-hours"
    else:
        if trading and hm >= 20 * 60:
            cash = today
        elif hm < 4 * 60:
            cash = pf.previous_trading_day(today)
        else:
            cash = today if trading else pf.previous_trading_day(today)
        prior = pf.previous_trading_day(cash)
        window = "overnight"
        label = "after-hours (last)"
        price_session = "after-hours"
        pack_session, pack_prior, pack_window = pf.next_trading_day(cash), cash, "after-hours"

    return {
        "now": now,
        "ok": True,
        "session": pack_session,
        "prior": pack_prior,
        "window": pack_window if pack_window != "regular" else "after-hours",
        "window_label": label,
        "dash_window": window,
        "price_session": price_session,
        "cash_date": cash,
        "prior_date": prior if window == "regular" or window == "premarket" else pack_prior,
        "pack_session": pack_session,
        "pack_prior": pack_prior,
        "pack_window": pack_window,
    }


def fetch_regular_pack(symbol: str, session: date, prior: date) -> dict | None:
    """Regular-hours pack: last cash print vs prior close, plus today's premarket H/L."""
    daily = pf.yahoo_chart(symbol, "1d", "6mo", prepost=False)
    time.sleep(0.12)
    intra = pf.yahoo_chart(symbol, "1m", "5d", prepost=True)
    time.sleep(0.12)
    if not daily:
        eprint(f"drop {symbol}: no daily chart")
        return None
    daily_bars = pf.parse_bars(daily)
    prior_bar = pf.bar_on_date(daily_bars, prior)
    today_bar = pf.bar_on_date(daily_bars, session)
    if not prior_bar:
        eprint(f"drop {symbol}: no regular bar on {prior}")
        return None
    intra_bars = pf.parse_bars(intra) if intra else []
    pre_bars = [b for b in intra_bars if pf._in_premarket(b["dt"], session)]
    reg_bars = [
        b for b in intra_bars
        if b["dt"].date() == session and pf._in_regular(b["dt"])
    ]
    last = reg_bars[-1] if reg_bars else None
    last_px = last["close"] if last else (today_bar["close"] if today_bar else None)
    last_dt = last["dt"] if last else None
    if last_px is None:
        eprint(f"drop {symbol}: no regular last")
        return None
    close = float(prior_bar["close"])
    chg = (float(last_px) / close - 1.0) * 100.0 if close else None
    pre_h, pre_l, dropped = pf.sane_hl(pre_bars, close) if pre_bars else (None, None, 0)
    if dropped:
        eprint(f"{symbol}: dropped {dropped} isolated premarket ticks from high/low")
    piv = pf.floor_pivots(float(prior_bar["high"]), float(prior_bar["low"]), close)
    already = [float(prior_bar["high"]), float(prior_bar["low"]), close]
    if pre_h:
        already.append(pre_h)
    if pre_l:
        already.append(pre_l)
    near = pf.nearby_pivots(float(last_px), piv, already, n=2)
    return {
        "symbol": symbol,
        "name": pf.NAMES.get(symbol, symbol),
        "spoken": pf.SPOKEN.get(symbol, symbol),
        "prior_date": prior.isoformat(),
        "prior_open": float(prior_bar["open"]),
        "prior_high": float(prior_bar["high"]),
        "prior_low": float(prior_bar["low"]),
        "prior_close": close,
        "prior_volume": float(prior_bar.get("volume") or 0),
        "ext_last": float(last_px),
        "ext_as_of": last_dt.isoformat() if last_dt else None,
        "ext_as_of_label": pf.fmt_time(last_dt, with_date=True) if last_dt else None,
        "chg_pct": chg,
        "ext_high": pre_h,
        "ext_low": pre_l,
        "ext_bar_count": len(pre_bars),
        "ext_label": "premarket",
        "pivots": piv,
        "nearby": [{"name": n, "level": lvl} for n, lvl in near],
        "futures": False,
        "exchange": ((daily.get("meta") or {}).get("fullExchangeName")
                     or (daily.get("meta") or {}).get("exchangeName")),
    }


def load_webull_file() -> dict | None:
    path = pf.WEBULL_VOLUME_PATH
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as err:
        eprint(f"webull-volume.json: {err}")
        return None
    ts = data.get("generated") or data.get("as_of")
    if not ts:
        return None
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=ET_ZONE)
    data["_when"] = when
    data["_age_min"] = (now_et() - when.astimezone(ET_ZONE)).total_seconds() / 60.0
    return data


def webull_usable(data: dict, win: dict) -> bool:
    """Fresh (≤30 min, matching kind) or a completed same-session window file."""
    if not data or not (data.get("symbols") or {}):
        return False
    file_kind = data.get("kind")
    want_kind = win["kind"]
    if file_kind and file_kind != want_kind:
        return False
    vol_date = win["vol_date"].isoformat()
    if data.get("vol_date") and data["vol_date"] != vol_date:
        return False
    age = data.get("_age_min")
    if age is None:
        return False
    if -5 <= age <= WEBULL_FRESH_MIN:
        return True
    # Completed window: the file's end is in the past on that vol_date.
    end_hm = int(data.get("end_hm") or 0)
    try:
        vd = date.fromisoformat(data.get("vol_date") or vol_date)
    except ValueError:
        return False
    end_dt = datetime(vd.year, vd.month, vd.day, end_hm // 60, end_hm % 60, tzinfo=ET_ZONE)
    return now_et() >= end_dt and age < 24 * 60


def rvol_from_cache_only(symbol: str, win: dict, cache: dict) -> dict | None:
    """Same-window RVOL from the local cache only. No Yahoo/Nasdaq live fetch."""
    kind = win["kind"]
    vol_date = win["vol_date"]
    end_hm = win["end_hm"]
    start_hm = win["start_hm"]
    rows = cache.get(symbol) or []
    today_vol = None
    today_source = None
    # Prefer a row on vol_date whose end is within 30 minutes of this window's end.
    candidates = []
    for row in rows:
        if row.get("kind") != kind or row.get("date") != vol_date.isoformat():
            continue
        if abs(int(row.get("end_hm") or 0) - end_hm) > 30:
            continue
        vol = row.get("volume")
        if vol:
            candidates.append(row)
    if candidates:
        # Closest end_hm, then latest start (more complete window).
        candidates.sort(key=lambda r: (abs(int(r.get("end_hm") or 0) - end_hm), -int(r.get("start_hm") or 0)))
        today_vol = float(candidates[0]["volume"])
        today_source = candidates[0].get("source") or "cached same-window volume"
    prior_days = pf._prior_days(vol_date, RVOL_TARGET_DAYS + 4)
    hist = pf._cache_lookup(cache, symbol, kind, end_hm, prior_days)
    if today_vol is None or len(hist) < RVOL_MIN_DAYS:
        return None
    window = hist[:RVOL_TARGET_DAYS]
    avg = sum(window) / len(window)
    if avg <= 0:
        return None
    return {
        "rvol": today_vol / avg,
        "today_vol": today_vol,
        "avg_vol": avg,
        "days": len(window),
        "source": (today_source or "cached same-window volume")
        + f", vs prior {len(window)}-session same clock window",
        "interval": None,
    }


def attach_rvol(symbol: str, win: dict, webull: dict | None, cache: dict) -> dict:
    base = {
        "rvol": None,
        "rvol_label": "—",
        "rvol_highlight": False,
        "rvol_source": None,
        "rvol_as_of_et": None,
        "rvol_window": f"{win['start_label']}–{win['end_label']}",
        "today_vol": None,
        "avg_vol": None,
        "days": 0,
    }
    if webull:
        got = pf.rvol_from_webull_row(symbol, webull, win)
        if got:
            rvol = float(got["rvol"])
            when = webull.get("_when")
            return {
                "rvol": rvol,
                "rvol_label": pf.fmt_rvol(rvol),
                "rvol_highlight": rvol >= RVOL_HIGHLIGHT,
                "rvol_source": "webull",
                "rvol_as_of_et": webull.get("as_of_label") or (format_asof(when) if when else None),
                "rvol_window": f"{webull.get('start_label') or win['start_label']}–{webull.get('end_label') or win['end_label']}",
                "today_vol": got["today_vol"],
                "avg_vol": got["avg_vol"],
                "days": got["days"],
            }
        eprint(f"RVOL {symbol}: Webull file present but no usable row")
    got = rvol_from_cache_only(symbol, win, cache)
    if got:
        rvol = float(got["rvol"])
        return {
            "rvol": rvol,
            "rvol_label": pf.fmt_rvol(rvol),
            "rvol_highlight": rvol >= RVOL_HIGHLIGHT,
            "rvol_source": "cache",
            "rvol_as_of_et": None,
            "rvol_window": f"{win['start_label']}–{win['end_label']}",
            "today_vol": got["today_vol"],
            "avg_vol": got["avg_vol"],
            "days": got["days"],
        }
    return base


def compact_news(item: dict | None) -> dict | None:
    if not item:
        return None
    pub = item.get("pub")
    time_et = item.get("pub_label")
    time_iso = pub
    if pub and not time_et:
        try:
            time_et = pf.fmt_time(datetime.fromisoformat(pub), with_date=False)
        except ValueError:
            time_et = None
    # Prefer a short clock for the tab (drop the date if fmt_time added one).
    if time_et and "," in time_et:
        # pub_label with_date is "7:51 PM ET, Nov 30, 2026" — keep the clock piece.
        time_et = time_et.split(",")[0].strip()
    return {
        "headline": item.get("title"),
        "url": item.get("link") or None,
        "source": item.get("source") or "Yahoo Finance",
        "timeET": time_et,
        "timeISO": time_iso,
        "kind": item.get("kind"),
    }


def row_from_pack(rec: dict, price_session: str, rvol: dict, news: dict | None) -> dict:
    ext_label = rec.get("ext_label")
    if not ext_label:
        if price_session == "premarket":
            ext_label = "premarket"
        elif price_session in ("after-hours", "overnight"):
            ext_label = "after-hours"
        else:
            ext_label = "premarket"
    price_as_of = rec.get("ext_as_of_label")
    if price_as_of and "," in price_as_of:
        price_as_of_clock = price_as_of.split(",")[0].strip()
    else:
        price_as_of_clock = price_as_of
    pivots = rec.get("nearby") or []
    compact_pivots = []
    for p in pivots:
        lvl = p.get("level")
        if lvl is None:
            continue
        compact_pivots.append({"name": p.get("name"), "level": round(float(lvl), 4)})
    return {
        "symbol": rec["symbol"],
        "name": rec.get("name") or rec["symbol"],
        "price": _round(rec.get("ext_last"), 4),
        "priceLabel": price_session if price_session != "overnight" else "after-hours",
        "priceAsOfET": price_as_of_clock,
        "changePct": _round(rec.get("chg_pct"), 2),
        "priorClose": _round(rec.get("prior_close"), 4),
        "rvol": _round(rvol.get("rvol"), 2),
        "rvolLabel": rvol.get("rvol_label") or "—",
        "rvolHighlight": bool(rvol.get("rvol_highlight")),
        "rvolSource": rvol.get("rvol_source"),
        "news": news,
        "exchange": rec.get("exchange") or KNOWN_EXCHANGE.get(rec["symbol"]),
        "levels": {
            "priorHigh": _round(rec.get("prior_high"), 4),
            "priorLow": _round(rec.get("prior_low"), 4),
            "priorClose": _round(rec.get("prior_close"), 4),
            "priorDate": rec.get("prior_date"),
            "extHigh": _round(rec.get("ext_high"), 4),
            "extLow": _round(rec.get("ext_low"), 4),
            "extLabel": ext_label,
            "pivots": compact_pivots,
        },
    }


def context_from_pack(rec: dict, price_session: str, rvol: dict, news: dict | None) -> dict:
    row = row_from_pack(rec, price_session, rvol, news)
    if rec.get("symbol") == "NQ=F":
        row["name"] = rec.get("name") or "Nasdaq 100 futures"
        row["displaySymbol"] = "NQ"
        row["priceLabel"] = "futures"
        # Futures have no reliable same-window RVOL in the Webull file.
        if row["rvol"] is None:
            row["rvolLabel"] = "—"
            row["rvolSource"] = None
    elif rec.get("symbol") == "QQQ":
        row["name"] = "QQQ"
    elif rec.get("symbol") == "SPY":
        row["name"] = "SPY"
    return row


def _round(v, n: int):
    if v is None:
        return None
    try:
        return round(float(v), n)
    except (TypeError, ValueError):
        return None


def build() -> dict:
    sess = dashboard_session()
    now = sess["now"]
    price_session = sess["price_session"]
    pack_session, pack_prior, pack_window = sess["pack_session"], sess["pack_prior"], sess["pack_window"]
    eprint(
        f"dashboard {sess['dash_window']} cash={sess['cash_date']} "
        f"pack session={pack_session} prior={pack_prior} window={pack_window}"
    )

    names: list[dict] = []
    dropped: list[str] = []
    for symbol, *_ in pf.MAG7:
        try:
            if pack_window == "regular":
                rec = fetch_regular_pack(symbol, pack_session, pack_prior)
            else:
                rec = pf.fetch_symbol_pack(symbol, pack_session, pack_prior, pack_window)
                time.sleep(0.12)
        except Exception as err:
            eprint(f"{symbol}: {err}")
            rec = None
        if rec is None:
            dropped.append(symbol)
            continue
        if pack_window == "regular":
            rec["ext_label"] = "premarket"
        elif price_session in ("after-hours", "overnight"):
            rec["ext_label"] = "after-hours"
        else:
            rec["ext_label"] = "premarket"
        names.append(rec)

    if len(names) < 4:
        raise RuntimeError(
            f"Not enough Mag 7 prints to build a scoreboard ({len(names)} of 7). Dropped: {dropped}"
        )

    ctx_packs: dict[str, dict] = {}
    for symbol in ("SPY", "QQQ"):
        try:
            if pack_window == "regular":
                rec = fetch_regular_pack(symbol, pack_session, pack_prior)
            else:
                rec = pf.fetch_symbol_pack(symbol, pack_session, pack_prior, pack_window)
                time.sleep(0.12)
        except Exception as err:
            eprint(f"{symbol}: {err}")
            rec = None
        if rec is None:
            dropped.append(symbol)
            continue
        rec["name"] = "SPY" if symbol == "SPY" else "QQQ"
        if pack_window == "regular":
            rec["ext_label"] = "premarket"
        elif price_session in ("after-hours", "overnight"):
            rec["ext_label"] = "after-hours"
        else:
            rec["ext_label"] = "premarket"
        ctx_packs[symbol] = rec
    try:
        nq = pf.fetch_futures_nq(pack_session, pack_prior)
        time.sleep(0.12)
    except Exception as err:
        eprint(f"NQ=F: {err}")
        nq = None
    if nq:
        nq["prior_high"] = None
        nq["prior_low"] = None
        nq["ext_high"] = None
        nq["ext_low"] = None
        nq["ext_label"] = "futures"
        nq["nearby"] = []
        nq["prior_date"] = pack_prior.isoformat()
        ctx_packs["NQ=F"] = nq
    else:
        dropped.append("NQ=F")

    # News: use pack_session / pack_prior so classify_headline's session math holds.
    try:
        news = pf.collect_news(pack_session, pack_prior, now, hours=16.0)
    except Exception as err:
        eprint(f"news: {err}")
        news = {"by_symbol": {}, "items": [], "spoken": []}

    as_ofs = []
    for rec in names:
        if rec.get("ext_as_of"):
            try:
                as_ofs.append(datetime.fromisoformat(rec["ext_as_of"]))
            except ValueError:
                pass
    as_of = max(as_ofs) if as_ofs else now

    # RVOL window uses the same session_info shape as Before the Bell.
    rvol_info = {
        "session": pack_session,
        "prior": pack_prior,
        "window": "premarket" if pack_window == "premarket" else "after-hours",
        "now": now,
    }
    # During regular hours there is no premarket/AH same-window file; show a dash
    # unless a leftover completed premarket Webull/cache row is still the morning window.
    if pack_window == "regular":
        rvol_info["window"] = "premarket"
        rvol_info["session"] = pack_session
        rvol_info["prior"] = pack_prior
    win = pf.rvol_clock_window(rvol_info, as_of)
    webull_raw = load_webull_file()
    webull = webull_raw if webull_raw and webull_usable(webull_raw, win) else None
    if webull:
        eprint(
            f"RVOL source=webull kind={webull.get('kind')} as of {webull.get('as_of_label')} "
            f"age={webull.get('_age_min'):.1f} min"
        )
    elif webull_raw:
        eprint(
            f"webull-volume.json not used (kind={webull_raw.get('kind')} "
            f"vol_date={webull_raw.get('vol_date')} age={webull_raw.get('_age_min'):.1f} min; "
            f"want kind={win['kind']} vol_date={win['vol_date']})"
        )
    cache = pf._load_rvol_cache()

    rvol_by: dict[str, dict] = {}
    for rec in names:
        rvol_by[rec["symbol"]] = attach_rvol(rec["symbol"], win, webull, cache)
        if rvol_by[rec["symbol"]]["rvol"] is None:
            eprint(f"RVOL {rec['symbol']}: — ({win['kind']} {win['start_label']}–{win['end_label']})")
    for symbol in ("SPY", "QQQ"):
        if symbol in ctx_packs:
            rvol_by[symbol] = attach_rvol(symbol, win, webull, cache)

    def top_news(symbol: str) -> dict | None:
        items = (news.get("by_symbol") or {}).get(symbol) or []
        return compact_news(items[0] if items else None)

    rows = []
    for rec in names:
        rows.append(row_from_pack(rec, price_session, rvol_by[rec["symbol"]], top_news(rec["symbol"])))
    rows.sort(key=lambda r: (r["changePct"] is None, -(r["changePct"] or 0)))

    context = []
    for symbol, display in (("SPY", "SPY"), ("QQQ", "QQQ"), ("NQ=F", "NQ")):
        rec = ctx_packs.get(symbol)
        if not rec:
            continue
        rv = rvol_by.get(symbol) or {
            "rvol": None, "rvol_label": "—", "rvol_highlight": False, "rvol_source": None,
        }
        # Context news: first headline tagged with this symbol, else none.
        item = None
        if symbol in ("SPY", "QQQ"):
            for it in news.get("items") or []:
                if symbol in (it.get("symbols") or []):
                    item = it
                    break
        row = context_from_pack(rec, price_session if symbol != "NQ=F" else "futures", rv, compact_news(item))
        row["displaySymbol"] = display
        context.append(row)

    rvol_meta_source = None
    rvol_meta_asof = None
    if any((rvol_by.get(s) or {}).get("rvol_source") == "webull" for s in rvol_by):
        rvol_meta_source = "Webull 5-minute PRE/ATH bars, same clock window vs the prior 10 trading days"
        rvol_meta_asof = next(
            (r.get("rvol_as_of_et") for r in rvol_by.values() if r.get("rvol_as_of_et")),
            None,
        )
    elif any((rvol_by.get(s) or {}).get("rvol_source") == "cache" for s in rvol_by):
        rvol_meta_source = "Cached same-clock-window volume vs the prior 10 trading days"
    else:
        rvol_meta_source = "No usable Webull or cached same-window volume; RVOL shown as a dash"

    strongest = rows[0]["symbol"] if rows else None
    weakest = rows[-1]["symbol"] if rows else None

    return {
        "asOfET": format_asof(as_of),
        "asOfISO": as_of.isoformat(),
        "generatedET": format_asof(now),
        "generatedISO": now.isoformat(),
        "session": sess["dash_window"],
        "sessionDate": sess["cash_date"].isoformat(),
        "windowLabel": sess["window_label"],
        "priceSession": price_session if price_session != "overnight" else "after-hours",
        "priorDate": sess["pack_prior"].isoformat() if pack_window != "regular" and pack_window != "premarket" else sess["prior_date"].isoformat(),
        "strongest": strongest,
        "weakest": weakest,
        "names": rows,
        "context": context,
        "rvol": {
            "source": rvol_meta_source,
            "asOfET": rvol_meta_asof,
            "window": f"{win['start_label']}–{win['end_label']}",
            "kind": win["kind"],
            "highlightAt": RVOL_HIGHLIGHT,
        },
        "dropped": dropped,
        "source": (
            "Yahoo Finance chart API (v8) daily and 1-minute bars with includePrePost=true; "
            "Yahoo Finance RSS headlines; relative volume from a fresh or completed-session "
            "Webull 5-minute PRE/ATH file when available, otherwise a cached same-clock-window "
            "value, otherwise a dash."
        ),
        "disclaimer": (
            "Snapshot of public Mag 7 and index prints, not a live feed and not financial advice. "
            "Up is teal-cyan, down is white. RVOL of 1.5x or more is highlighted. "
            "RVOL is same-window volume versus the prior 10 sessions and is shown as — when history is missing."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the WickHound Signals Mag 7 snapshot JSON")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    data = build()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    assert data.get("asOfET") and "ET" in data["asOfET"]
    assert isinstance(data.get("names"), list) and 4 <= len(data["names"]) <= 7
    tmp.replace(args.out)
    eprint(
        f"wrote {args.out} as of {data['asOfET']}: "
        f"{len(data['names'])} Mag 7, {len(data.get('context') or [])} context "
        f"(strongest {data.get('strongest')}, weakest {data.get('weakest')})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
