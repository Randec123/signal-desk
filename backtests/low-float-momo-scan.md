# Low-float momentum scanner: criteria and replay

Script: `tools/low-float-momo-scan.py` (alerts only; no orders; Webull is never called from the script).
Replay: `backtests/low-float-momo-replay.py` (Yahoo 1m bars + Webull MCP premarket volume saved in `backtests/data/`).

## Criteria (all four required)

| Gate | Rule | Note |
|---|---|---|
| Price | $1.00 to $25.00 | 5 Pillars uses $2 to $20 |
| Float | under 20M shares | Finviz float; falls back to the 5 Pillars float cache, then Yahoo shares outstanding under 20M (upper bound on float). Names with no float or share count are skipped |
| Change | up 10% or more vs prior regular close | premarket and after-hours prints count |
| Relative volume | cumulative volume (premarket included) at least 5x the 50-day average daily volume | same 50-day basis as 5 Pillars |
| News | not required | fresh headline (after prior close) is shown; otherwise `NO NEWS` / `NO FRESH NEWS (last: ...)` |

Dedupe (`state/low-float-momo-YYYY-MM-DD.json`, gitignored): one alert per ticker per day, again on a **new leg** (price 10% or more above the last alerted price), and once more as **NEWS NOW** if the first alert had no fresh news and a headline later appears.

Run window: weekdays 07:00 to 11:00 ET unless `--force`.

## Replay results

Universe limitation: only names the 5 Pillars scan logged that day (plus today's current gainers for Dec 2). Names that neither scanner caught are invisible, so this measures *timing against 5 Pillars*, not recall. Floats are hindsight (current Finviz / 5 Pillars cache). The scanner is evaluated at 2-minute slots from 07:00.

`1st met` is the first minute (from 4:00 AM) when all four gates held; `scan hit` is the first 2-minute slot at or after 07:00 where they held. `lead` = minutes the scanner hit before the first 5 Pillars alert (negative = later). Forward columns: best high and the price at 11:00 AM relative to the hit price.

### Dec 1
```
ticker  1st met  scan hit      px    chg%   rvol  5P first 5P cnt lead(min) max hi->11a  11a px
JEM     4:10 AM   7:00 AM    4.01   116.7   77.5   7:49 AM      5        49      +68.1%  +40.4%
TRUG    9:15 AM   9:16 AM    3.08   139.7   11.6   9:15 AM      4        -1      +26.9%  -35.9%
TDIC    9:20 AM   9:20 AM    1.61    19.3    5.0   7:49 AM      3       -91      +14.3%  +13.4%
BIAF   10:24 AM  10:24 AM    1.91    29.1    5.0  10:36 AM      5        12      +47.6%  +44.6%
BTLN   10:27 AM  10:30 AM    3.01    16.0   10.5   8:03 AM      5      -147       -5.3%   -5.6%
INEO   10:36 AM  10:36 AM    2.47    12.5    5.3   7:49 AM      3      -167       +1.2%   +1.2%

scanner hits 6 | earlier than 5P 2 (median lead 49 min) | same slot 0 | later 4 | never on 5P 0
after-hit move: median max-high-to-11AM +20.6%, median px at 11AM +7.3%, positive at 11AM 4/6
```
Note: the first 5 Pillars scan on Dec 1 was 7:49 AM, so the JEM lead is inflated.

### Dec 2
```
ticker  1st met  scan hit      px    chg%   rvol  5P first 5P cnt lead(min) max hi->11a  11a px
BYAH    4:30 AM   7:00 AM    2.00    66.6   15.9   7:05 AM      4         5      +12.5%   -4.0%
TWG     5:55 AM   7:00 AM    4.83   205.7   10.5   7:05 AM      4         5      +56.3%  -40.4%
VGAS    5:40 AM   7:00 AM    2.60   160.3    6.7   7:05 AM      5         5      +38.8%  +17.7%
SDOT    4:10 AM   7:04 AM    3.86    10.6   29.6   7:05 AM      5         1      +11.1%   -4.7%
EZGO    8:05 AM   8:06 AM    1.72    38.7   14.0   8:17 AM      5        11     +217.4% +106.7%
UK      9:05 AM   9:06 AM    1.73    55.9  149.1   9:03 AM      4        -3       +4.0%  -50.3%
AIXI    9:30 AM   9:30 AM    2.22    58.6    7.3   9:39 AM      4         9      +33.3%   -0.0%
HHS     9:30 AM   9:30 AM    4.43    17.5   13.8   8:26 AM      5       -64       +0.5%   +0.0%
JEM     9:30 AM   9:30 AM   23.59    68.1    5.5   7:05 AM      5      -145      +14.5%   +9.0%
SWAG    9:36 AM   9:36 AM    1.36    14.3    6.8   8:17 AM      4       -79       +2.9%   -2.9%
BFRG   10:06 AM  10:06 AM    2.39    11.1    6.6   8:02 AM      5      -124       +0.9%   -5.8%
BNGO   10:25 AM  10:26 AM    1.15    32.1    5.2   9:39 AM      4       -47       +1.8%   -6.9%

scanner hits 12 | earlier than 5P 6 (median lead 5 min) | same slot 0 | later 6 | never on 5P 0
after-hit move: median max-high-to-11AM +11.8%, median px at 11AM -3.5%, positive at 11AM 3/12
```

## Read of the results
- On the names that matter (VGAS, TWG, BYAH, SDOT, EZGO, JEM Dec 1) the scanner hits at or before 5 Pillars: 5 minutes on the 7:00 names (limited by the 07:00 start, the gates were met premarket from 4:10 to 5:55), 11 minutes on EZGO, 49 minutes on Dec 1 JEM.
- It is **later** than 5 Pillars on 6 of 12 names on Dec 2 and 4 of 6 on Dec 1. Those are names where 5 Pillars fired on 3 of 5 without the 5x rvol gate (HHS, BFRG, SWAG, TDIC, INEO, BTLN). Stricter gates mean fewer, higher-quality alerts, not earlier ones.
- Hit-then-fade is common: median price at 11 AM after the hit was -3.5% (Dec 2) and +7.3% (Dec 1), with a median best high of +11.8% / +20.6%. Treat hits as a watch list, not entries.
