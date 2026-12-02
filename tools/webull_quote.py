#!/usr/bin/env python3
"""Map a Yahoo ticker + exchange to a Webull quote/chart URL.

Webull quote pages use https://www.webull.com/quote/{exchange}-{ticker}
with both parts lowercased (e.g. nasdaq-tsla, nyse-ibm, nysearca-spy,
amex-ngd). Yahoo's exchangeName / fullExchangeName (NMS, NasdaqGS, NYQ,
PCX, ASE, BTS, PNK, ...) is mapped onto those slugs. Class-share dots
become hyphens (BRK.B → nyse-brk-b). If the exchange is unknown, or the
symbol is a future/index (NQ=F, ^VIX), the URL falls back to a Webull
quote search so the click still lands on Webull rather than Yahoo.
"""
from __future__ import annotations

import re
import urllib.parse

WEBULL_QUOTE = "https://www.webull.com/quote"
WEBULL_SEARCH = "https://www.webull.com/quote?search="

# Yahoo exchangeName / fullExchangeName, after lowercasing and stripping
# non-alphanumerics, to a Webull path slug. Verified with live GETs.
_EXCHANGE_SLUGS = {
    "nms": "nasdaq",
    "ngm": "nasdaq",
    "ncm": "nasdaq",
    "nas": "nasdaq",
    "nasdaq": "nasdaq",
    "nasdaqgs": "nasdaq",
    "nasdaqgm": "nasdaq",
    "nasdaqcm": "nasdaq",
    "nasdaqglobalselect": "nasdaq",
    "nasdaqglobalmarket": "nasdaq",
    "nasdaqcapitalmarket": "nasdaq",
    "nyq": "nyse",
    "nys": "nyse",
    "nyse": "nyse",
    "pcx": "nysearca",
    "nya": "nysearca",
    "arca": "nysearca",
    "nysearca": "nysearca",
    "ase": "amex",
    "amx": "amex",
    "amex": "amex",
    "nyseamerican": "amex",
    "nyseamex": "amex",
    "nysemkt": "amex",
    "bts": "bats",
    "bats": "bats",
    "bzx": "bats",
    "cboe": "bats",
    "cboeus": "bats",
    "cboebzx": "bats",
    "cboebats": "bats",
    "pnk": "otcmkts",
    "oqb": "otcmkts",
    "oqx": "otcmkts",
    "obb": "otcmkts",
    "otc": "otcmkts",
    "otcmkts": "otcmkts",
    "otcmarkets": "otcmkts",
    "otcmarketsotcpk": "otcmkts",
    "otcmarketsotcqb": "otcmkts",
    "otcmarketsotcqx": "otcmkts",
    "otcpk": "otcmkts",
    "otcqb": "otcmkts",
    "otcqx": "otcmkts",
    "otherotc": "otcmkts",
}

# Well-known Mag 7 / context names, used when a row has no exchange yet.
KNOWN_EXCHANGE = {
    "AAPL": "NasdaqGS",
    "MSFT": "NasdaqGS",
    "GOOGL": "NasdaqGS",
    "GOOG": "NasdaqGS",
    "AMZN": "NasdaqGS",
    "META": "NasdaqGS",
    "NVDA": "NasdaqGS",
    "TSLA": "NasdaqGS",
    "QQQ": "NasdaqGM",
    "SPY": "NYSEArca",
}


def _norm(exchange: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", str(exchange or "").strip().lower())


def webull_exchange_slug(exchange: str | None) -> str | None:
    """Return the Webull path slug for a Yahoo exchange name, or None."""
    if not exchange:
        return None
    return _EXCHANGE_SLUGS.get(_norm(exchange))


def webull_ticker_slug(symbol: str) -> str | None:
    """Lowercase Webull ticker token, or None if this is not a cash quote."""
    ticker = str(symbol or "").strip()
    if not ticker or "=" in ticker or ticker.startswith("^"):
        return None
    return ticker.replace(".", "-").lower()


def webull_quote_url(symbol: str, exchange: str | None = None) -> str:
    """Webull quote URL for a symbol. Search-page fallback if unmapped."""
    ticker = str(symbol or "").strip()
    if not ticker:
        return WEBULL_QUOTE
    slug = webull_ticker_slug(ticker)
    exch = webull_exchange_slug(exchange) or webull_exchange_slug(KNOWN_EXCHANGE.get(ticker.upper()))
    if slug and exch:
        return f"{WEBULL_QUOTE}/{exch}-{urllib.parse.quote(slug)}"
    return WEBULL_SEARCH + urllib.parse.quote(ticker)


def apply_chart_exchange(rec: dict, bars) -> None:
    """Fill rec['exchange'] from Yahoo chart meta attached to daily bars."""
    chart_ex = getattr(bars, "exchange", None)
    if not chart_ex:
        return
    current = rec.get("exchange")
    if not current:
        rec["exchange"] = chart_ex
        return
    if webull_exchange_slug(current) is None and webull_exchange_slug(chart_ex):
        rec["exchange"] = chart_ex
