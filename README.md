# WickHound Signals

A paper-trade desk for Options Signal Scout and Stock Signal Scout alerts, plus a Mag 7 scoreboard and a 5 Pillars US-stock scanner.

**Live site:** https://randec123.github.io/signal-desk/

Every number on the site is copied from the paper logs. No real orders, and no Webull or TradingView paper orders, are placed from these alerts.

## What’s on the site

- **Overview** — totals per bot (alert count, open / partial / closed / missed entry, closed-trade win rate, paper P&L), today’s alerts, a cumulative equity curve, a win/loss breakdown, and a per-ticker summary.
- **Options** and **Stocks** — filters for ticker, status, direction, rating, first hit, and date range; a sortable table; a detail card for each alert with a price chart (entry, stop, targets, and current/exit when available); a win/loss breakdown; and a ticker summary that follows the filters. The stock equity curve is shown in R, with a second dollars-per-share curve (the log has no share count).
- **Mag 7** — Magnificent 7 scoreboard from [`data/mag7.json`](data/mag7.json), built by [`tools/build-mag7.py`](tools/build-mag7.py). AAPL, MSFT, GOOGL, AMZN, META, NVDA, and TSLA ranked strongest to weakest, plus SPY / QQQ / NQ context cards. Ticker symbols open the Webull quote page. Last is labeled premarket or after-hours in extended hours. Percent is versus the prior regular close. RVOL prefers a fresh or completed-session Webull file at `/workspace/recap/premarket/webull-volume.json`, else a cached same-clock-window value, else a dash (never invented). RVOL of 1.5× or more is highlighted. Up is teal-cyan, down is white. Key levels: prior-day H/L/C, premarket or after-hours H/L, nearest floor pivots.
- **5 Pillars** — Replaces the old Low Float tab. US-listed names that meet Ross Cameron’s five pillars from [this video](https://www.youtube.com/watch?v=su9N4hqxffM), from [`data/five-pillars.json`](data/five-pillars.json), built by [`tools/build-five-pillars.py`](tools/build-five-pillars.py): up more than 10% on the day, RVOL ≥ 5× the 50-day average, a headline since the prior regular close, price $2–$20, float under 20 million shares. A **Near miss — 4 of 5** section is listed underneath. News shows the headline, source, and time in ET. The $1.50–$6 small-account band is a preference badge, not a hard gate. Ticker symbols open the Webull quote page. Each name also shows its daily 200 SMA (level and percent distance above or below the last price; n/a if fewer than 200 bars) and the closest daily resistance above that price (nearest prior 5-bar swing high over the past year, falling back to the 52-week high, or At highs / none above). Free public data only (Finviz public screener, Yahoo gainers, Yahoo daily charts, Yahoo RSS).

Mag 7 and 5 Pillars are snapshots, not live scans (Yahoo chart APIs have no CORS). The page re-fetches the JSON every 5 minutes. The JSON itself updates when the snapshots are rebuilt and pushed. Times are America/New_York and are labeled ET. The paper-trade pages show an “as of” stamp from when `data/desk.json` was built.

The Low Float News Scout log is still read into `desk.json` by the paper-log build, but it is no longer shown as a tab.

## How P&L and win rate are counted

- **Win rate** is closed paper trades with P&L greater than zero, divided by closed trades that have a P&L. Open, partial, and missed entries are left out.
- **Options Signal Scout** P&L is `pnl_usd` in dollars for 1 contract, after commissions, as logged. The overview shows closed-only P&L and a mark-to-market total that also includes open and partial marks.
- **Stock Signal Scout** P&L is `pnl_per_share` (dollars per share, no commission) and `r_result` (R). The stock equity curve is cumulative R. The log does not record a share count, so the site does not invent an account-dollar total.
- Equity curves plot closed trades at their last exit time. Open and partial marks are plotted at the build’s as-of time (amber dots). Missed entries are omitted because they have no fill.

Status values are the ones in the logs: `open`, `partial`, `closed`, and `missed entry`. First-hit values are `TP1`, `TP2`, `TP3`, or `stop` when logged.

Options trades may show `exit_rule` as `thirds`, `75/25`, or a hybrid such as `thirds->75/25 from 2026-11-16 17:11`. The 75/25 rule (75% at TP1, the rest at TP2, TP3 ignored) applies to new Options alerts from 5:11 PM ET on November 16, 2026, and to every Stock Signal Scout trade. Alternate re-score columns from the options log are shown on the detail card when present.

## Data

The site reads `data/desk.json` and `data/charts.json` (paper trades), plus `data/mag7.json` and `data/five-pillars.json` (snapshots). The paper-trade files are built from:

- `/workspace/trading-log/oss_alerts_log.csv` (see `oss_alerts_README.md`)
- `/workspace/trading-log/sss_alerts_log.csv` (see `sss_alerts_README.md`)
- `/workspace/trading-log/lowfloat_alerts_log.csv` (still ingested into `desk.json`, but no longer shown as a tab; see `lowfloat_alerts_README.md`)

Price history is fetched at build time from the Yahoo Finance chart API and stored in `data/charts.json`. If a ticker fetch fails, that chart is omitted and the rest of the desk still builds. Chart candles use teal for up and white for down.

**Chart at alert (stocks).** For each Stock Signal Scout alert the build makes sure `data/alert-charts/SSS_{TICKER}_{YYYYMMDD_HHMM}.png` exists. A missing one is rendered with `/workspace/stock-signal-scout/chart_alert.py` (its venv Python) from Yahoo hourly regular-session bars that had fully closed by the alert time, so no later price action shows. It has the 8/20/50 EMAs, entry zone, SL, TP1–TP3 with R labels, and prior-day high/low. Existing PNGs are reused. New ones are palette-compressed (about 30 KB each). The path is stored as `alert_chart` on the alert in `desk.json`, and the Stock detail card shows it as "Chart at alert" (lazy-loaded, tap to enlarge). If bars or the renderer fail, the chart is skipped and the reason goes in `alertChartErrors`. Set `SIGNAL_DESK_RERENDER_ALERT_CHARTS=1` to force a re-render.

Rebuild and publish:

```bash
bash /workspace/signal-desk/publish.sh
```

That script rebuilds the paper-trade JSON, then rebuilds the Mag 7 and 5 Pillars snapshots (best-effort: a failed snapshot build keeps the last good file and does not block the paper-log push). It commits files under `data/` only if they changed, pulls/rebases, and pushes. It needs `GH_TOKEN` in the environment. The token is passed through a one-time `git -c http.extraheader` and is never written to `.git/config`.

The weekday 7:00–10:30 AM ET 30-minute routine should publish only the two snapshots:

```bash
bash /workspace/signal-desk/publish.sh --snapshots-only
```

That runs `tools/build-five-pillars.py --skip-mag7` and `tools/build-mag7.py`, validates `data/five-pillars.json` and `data/mag7.json`, then commits and pushes those two files if they changed. (`build-five-pillars.py` can also build Mag 7 itself unless `--skip-mag7` is passed.)

To rebuild without publishing:

```bash
python3 /workspace/signal-desk/tools/build-data.py
python3 /workspace/signal-desk/tools/build-five-pillars.py --skip-mag7
python3 /workspace/signal-desk/tools/build-mag7.py
```

Override the log directory with `SIGNAL_DESK_LOG_DIR` if the CSVs are not in `/workspace/trading-log`.

## Local preview

```bash
python3 -m http.server 8080 --directory /workspace/signal-desk
```

Then open http://127.0.0.1:8080/

## Hosting

GitHub Pages, from the `main` branch at the repository root. The app is installable (manifest, service worker, icons). Bump `CACHE_VERSION` in `sw.js` whenever the app shell changes.
