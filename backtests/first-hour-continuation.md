# First-hour continuation backtest (long side + mirrored short side)

Run: Wed Dec 2, 2026, ~9:30 AM ET. Question from Randec: do the rules proposed after PLTR's Dec 1 continuation (gap, strong first 15m, relative strength vs SPY, hold open/VWAP, break prior-day high) actually predict 9:45-10:30 AM / close follow-through?

**No orders were placed. Webull data was read-only (`get_stock_bars`, 5m RTH bars). Yahoo daily bars (prior close / prior-day high / low) are free public data.**

## Data and sample
- Webull 5-minute regular-session bars, paged back to Aug 12, 2026 -> **77 usable sessions (Aug 13 - Dec 1, 2026)**. Yahoo's 5m history only reaches back ~60 sessions (Sep 8), so Webull was used for depth.
- Names: PLTR, AAPL, MSFT, GOOGL, AMZN, META, NVDA, TSLA, COIN, MSTR, CRCL, NBIS, HOOD, ANT = **1,008 ticker-days**. SPY is the benchmark (QQQ was fetched but is not used by any rule). ANT (Anthropic) only has ~6 usable sessions (listed Nov 19), so it barely contributes.
- Open = first 5m bar open (Webull gives the true first print). Prior close / prior-day high / low from Yahoo daily bars.
- One Webull page-boundary bar (Nov 9, 10:25) was patched; other page boundaries are mid-day bars that only touch the MAE-to-close number on those few days.

## Signal and outcome definitions (evaluated at 9:45 AM ET)
- Entry price = close of the 9:40-9:45 bar (the 9:45 price). No slippage, spread or fees are modelled.
- Rule 1 gap: open vs prior close in [+0.5%, +3%].
- Rule 2: first-15m return = 9:45 price / open - 1 >= +1.5%.
- Rule 3: RS = first-15m minus SPY first-15m >= 1.5 percentage points.
- Rule 4 open-hold: lowest low through 9:45 >= open less a **0.10% tolerance**. Strict zero tolerance is a tick-level artifact on 5m bars: PLTR on Dec 1 itself failed it by $0.0025, and only 1 signal in 77 sessions passed it (sensitivity table below). The 0.10% tolerance was fixed before looking at results by variant, but it was chosen after seeing the strict result, so treat it as a judgment call.
- Rule 5 VWAP hold: none of the three 5m closes in 9:30-9:45 is below running VWAP (typical price x volume, from 9:30).
- Rule 6: 9:45 price above the prior-day high.
- Outcomes: return 9:45 -> 10:30 (close of the 10:25 bar), 9:45 -> close (last 5m bar), and max adverse excursion (MAE) = worst low after entry vs entry, both to 10:30 and to close. Win = return > 0.
- Baseline: all names at 9:45 with first-15m > 0 (n=504).
- Short side: mirrored (gap -0.5..-3%, first-15m <= -1.5%, RS <= -1.5pp, no trade above open by >0.10%, no 5m close above VWAP, price below prior-day low); short return = -(long return), MAE = worst high vs entry.
- **Catalyst rule not tested**: there is no free, reliably timestamped historical news feed for these names, so the "own premarket news" rule is untested. The alert does not check it either; look at headlines manually.

## Verdict
- The **full 6-rule long set is NOT supported**: 10 signals over 8 days, 60% win (95% CI 31-83%), avg -0.18%, median +0.47%, profit factor 0.76. It is no better than the baseline (49% win, -0.03% avg).
- The **open-hold rule hurts** rather than helps: dropping it gives 24 signals over 16 days, **71% win (51-85%)**, avg **+0.74%**, median **+1.23%** (9:45->10:30), profit factor 2.3, but only 58% win and +0.46% avg to the close (profit factor 1.4). MAE averages -1.26% to 10:30 and -1.85% to the close, so a stop tighter than ~1.3% would have cut many winners.
- This variant, **V2 = gap 0.5-3% + first-15m >= 1.5% + RS >= 1.5pp + VWAP hold + above PDH**, is the one used by the alert script. It is the best of ~30 variants I looked at, so some of that edge is selection (a one-sided permutation test against random draws from the baseline gives p=0.006 before any correction for the ~30 variants tried, which would take it to roughly p~0.17, i.e. not significant). The sample is 16 distinct days; day-clustered it is 11 of 16 up days. Most of the edge is in the 9:45-10:30 window; it fades by the close (58% win, +0.46% avg).
- Gap band 0.5-5% and first-15m threshold 1.0% made things worse (see ablation), so the original 0.5-3% / 1.5% thresholds stay.
- Redundancy: first-15m >= 1.5% and RS >= 1.5pp are nearly the same condition whenever SPY is flat, and "above PDH" rarely binds once those hold, so ablating any single one of those three barely changes the sample.
- Relative volume did not help: of the 9 strict signals with RVOL data, the 3 with first-15m RVOL < 1.2x were all winners (n=3), while the 6 with RVOL >= 1.2x won 33%. Tiny samples; do not trade on it, but it supports "RVOL is not a gate".
- Short side: the full mirror set barely ever fires (1 signal). Dropping the no-trade-above-open rule gives 14 signals over 9 days, 64% win (39-84%), avg +0.98% to 10:30, and 86% win / +2.85% avg to the close. Interesting but too clustered and too few to alert on; **no short alert was built**.
- **Worth alerting on?** As an information flag, yes, with the printed win rate and n=24 on every line. As a tradable edge, not yet: needs out-of-sample confirmation (the alert logs every hit to state/ so the next 30-60 sessions are a true forward test).


### Main results: all 77 sessions, Aug 13 - Dec 1, 2026 (open-hold tolerance 0.10%)

| Variant | Signals (days) | Win 9:45→10:30 [95% CI] | Avg ret | Median ret | Win →close | Avg →close | Median →close | Avg MAE (to 10:30 / to close) | t |
|---|---|---|---|---|---|---|---|---|---|
| BASELINE long: all names, first15>0 | 504 (75d) | 49% [45-54] | -0.03% | -0.01% | 46% | -0.16% | -0.11% | -1.05% / -1.81% | -0.4 |
| BASELINE all names, any (unconditional long) | 1008 (77d) | 49% [45-52] | -0.00% | -0.02% | 46% | -0.15% | -0.15% | -1.01% / -1.79% | -0.1 |
| **FULL long rule set** | 10 (8d) | 60% [31-83] | -0.18% | +0.47% | 60% | -0.08% | +0.32% | -1.36% / -2.14% | -0.3 |
|   drop gap band | 17 (12d) | 59% [36-78] | -0.25% | +0.36% | 53% | -0.27% | +0.11% | -1.48% / -2.53% | -0.6 |
|   drop first15>=1.5% | 10 (8d) | 60% [31-83] | -0.18% | +0.47% | 60% | -0.08% | +0.32% | -1.36% / -2.14% | -0.3 |
|   drop RS>=1.5pp | 10 (8d) | 60% [31-83] | -0.18% | +0.47% | 60% | -0.08% | +0.32% | -1.36% / -2.14% | -0.3 |
|   drop no-trade-below-open | 24 (16d) | 71% [51-85] | +0.74% | +1.23% | 58% | +0.46% | +0.45% | -1.26% / -1.85% | 1.7 |
|   drop VWAP hold | 11 (9d) | 55% [28-79] | -0.16% | +0.36% | 55% | -0.10% | +0.11% | -1.32% / -2.04% | -0.3 |
|   drop above-PDH | 10 (8d) | 60% [31-83] | -0.18% | +0.47% | 60% | -0.08% | +0.32% | -1.36% / -2.14% | -0.3 |
|   gap band 0.5-5% | 13 (11d) | 54% [29-77] | -0.50% | +0.36% | 46% | -1.03% | -0.14% | -1.65% / -2.81% | -1.0 |
|   first15>=1.0% (RS>=1.5) | 10 (8d) | 60% [31-83] | -0.18% | +0.47% | 60% | -0.08% | +0.32% | -1.36% / -2.14% | -0.3 |
|   first15>=1.0% & RS>=1.0 | 12 (10d) | 58% [32-81] | -0.17% | +0.25% | 50% | -0.28% | -0.46% | -1.26% / -2.08% | -0.4 |
|   gap 0.5-5% & first15>=1.0% | 13 (11d) | 54% [29-77] | -0.50% | +0.36% | 46% | -1.03% | -0.14% | -1.65% / -2.81% | -1.0 |
|   gap>=0.5% (no cap), rest as full | 14 (11d) | 57% [33-79] | -0.34% | +0.47% | 50% | -0.72% | -0.02% | -1.66% / -2.74% | -0.7 |
|   gap >=0 (any positive), rest as full | 15 (11d) | 60% [36-80] | -0.25% | +0.58% | 53% | -0.55% | +0.11% | -1.55% / -2.56% | -0.5 |
|   only first15>=1.5% & RS>=1.5 | 140 (59d) | 54% [45-62] | +0.01% | +0.27% | 49% | +0.18% | -0.03% | -1.53% / -2.42% | 0.1 |
|   f15>=1.5 + RS + hold open + VWAP (no gap/PDH) | 27 (21d) | 56% [37-72] | -0.10% | +0.36% | 52% | +0.09% | +0.11% | -1.41% / -2.30% | -0.3 |
|   f15>=1.5 + RS + VWAP + PDH (no gap/open) | 54 (29d) | 65% [51-76] | +0.31% | +0.86% | 57% | +0.63% | +0.55% | -1.40% / -2.16% | 1.1 |
|   FULL + first15 RVOL>=1.2 | 6 (4d) | 33% [10-70] | -0.83% | -0.89% | 33% | -1.40% | -1.19% | -1.94% / -3.02% | -0.9 |
|   FULL + first15 RVOL<1.2 | 3 (3d) | 100% [44-100] | +0.94% | +0.93% | 100% | +2.48% | +2.62% | -0.44% / -0.44% | 4.5 |

**Short side (mirror rules, return sign flipped: win = price fell)**

| Variant | Signals (days) | Win 9:45→10:30 [95% CI] | Avg ret | Median ret | Win →close | Avg →close | Median →close | Avg MAE (to 10:30 / to close) | t |
|---|---|---|---|---|---|---|---|---|---|
| BASELINE short: all names, first15<0 | 503 (76d) | 52% [48-57] | -0.02% | +0.06% | 55% | +0.13% | +0.20% | -1.03% / -1.67% | -0.2 |
| **FULL short rule set** | 1 (1d) | 100% [21-100] | +1.85% | +1.85% | 100% | +3.01% | +3.01% | -0.07% / -0.07% | 0.0 |
|   drop gap band | 6 (5d) | 50% [19-81] | +0.26% | +0.12% | 33% | -1.62% | -1.75% | -1.33% / -2.86% | 0.5 |
|   drop first15<=-1.5% | 2 (2d) | 100% [34-100] | +2.04% | +2.04% | 100% | +3.20% | +3.20% | -0.68% / -0.68% | 10.4 |
|   drop RS<=-1.5pp | 2 (2d) | 100% [34-100] | +1.50% | +1.50% | 100% | +2.48% | +2.48% | -0.11% / -0.11% | 4.3 |
|   drop no-trade-above-open | 14 (9d) | 64% [39-84] | +0.98% | +0.71% | 86% | +2.85% | +2.67% | -1.17% / -1.50% | 1.8 |
|   drop VWAP hold | 5 (4d) | 60% [23-88] | +0.52% | +1.30% | 60% | +1.08% | +1.59% | -0.98% / -1.59% | 0.8 |
|   drop below-PDL | 2 (2d) | 50% [9-91] | +0.66% | +0.66% | 100% | +2.83% | +2.83% | -0.69% / -0.69% | 0.6 |
|   gap -0.5..-5% | 4 (4d) | 50% [15-85] | +0.62% | +0.91% | 25% | -2.15% | -2.81% | -1.59% / -3.70% | 0.8 |
|   first15<=-1.0% | 2 (2d) | 100% [34-100] | +2.04% | +2.04% | 100% | +3.20% | +3.20% | -0.68% / -0.68% | 10.4 |
|   gap -0.5..-5% & first15<=-1.0% | 5 (4d) | 60% [23-88] | +0.95% | +1.85% | 40% | -1.04% | -1.69% | -1.53% / -3.22% | 1.4 |


### Out-of-sample-ish check: excluding Dec 1 (the day the rules were derived from)

| Variant | Signals (days) | Win 9:45→10:30 [95% CI] | Avg ret | Median ret | Win →close | Avg →close | Median →close | Avg MAE (to 10:30 / to close) | t |
|---|---|---|---|---|---|---|---|---|---|
| BASELINE long: all names, first15>0 | 494 (74d) | 48% [44-53] | -0.04% | -0.02% | 46% | -0.20% | -0.12% | -1.06% / -1.83% | -0.6 |
| BASELINE all names, any (unconditional long) | 994 (76d) | 48% [45-51] | -0.01% | -0.03% | 45% | -0.16% | -0.15% | -1.02% / -1.80% | -0.3 |
| **FULL long rule set** | 9 (7d) | 56% [27-81] | -0.30% | +0.36% | 56% | -0.38% | +0.11% | -1.48% / -2.34% | -0.5 |
|   drop gap band | 16 (11d) | 56% [33-77] | -0.33% | +0.25% | 50% | -0.45% | -0.02% | -1.55% / -2.67% | -0.7 |
|   drop first15>=1.5% | 9 (7d) | 56% [27-81] | -0.30% | +0.36% | 56% | -0.38% | +0.11% | -1.48% / -2.34% | -0.5 |
|   drop RS>=1.5pp | 9 (7d) | 56% [27-81] | -0.30% | +0.36% | 56% | -0.38% | +0.11% | -1.48% / -2.34% | -0.5 |
|   drop no-trade-below-open | 22 (15d) | 68% [47-84] | +0.66% | +1.23% | 55% | +0.28% | +0.24% | -1.36% / -2.00% | 1.4 |
|   drop VWAP hold | 10 (8d) | 50% [24-76] | -0.27% | +0.17% | 50% | -0.38% | -0.10% | -1.41% / -2.21% | -0.5 |
|   drop above-PDH | 9 (7d) | 56% [27-81] | -0.30% | +0.36% | 56% | -0.38% | +0.11% | -1.48% / -2.34% | -0.5 |
|   gap band 0.5-5% | 12 (10d) | 50% [25-75] | -0.62% | -0.26% | 42% | -1.34% | -0.64% | -1.76% / -3.02% | -1.1 |
|   first15>=1.0% (RS>=1.5) | 9 (7d) | 56% [27-81] | -0.30% | +0.36% | 56% | -0.38% | +0.11% | -1.48% / -2.34% | -0.5 |
|   first15>=1.0% & RS>=1.0 | 11 (9d) | 55% [28-79] | -0.27% | +0.14% | 45% | -0.54% | -1.03% | -1.34% / -2.24% | -0.5 |
|   gap 0.5-5% & first15>=1.0% | 12 (10d) | 50% [25-75] | -0.62% | -0.26% | 42% | -1.34% | -0.64% | -1.76% / -3.02% | -1.1 |
|   gap>=0.5% (no cap), rest as full | 13 (10d) | 54% [29-77] | -0.44% | +0.36% | 46% | -0.98% | -0.14% | -1.76% / -2.92% | -0.8 |
|   gap >=0 (any positive), rest as full | 14 (10d) | 57% [33-79] | -0.33% | +0.47% | 50% | -0.78% | -0.02% | -1.64% / -2.71% | -0.6 |
|   only first15>=1.5% & RS>=1.5 | 138 (58d) | 53% [45-61] | -0.01% | +0.24% | 49% | +0.15% | -0.08% | -1.55% / -2.46% | -0.1 |
|   f15>=1.5 + RS + hold open + VWAP (no gap/PDH) | 26 (20d) | 54% [35-71] | -0.14% | +0.25% | 50% | -0.00% | +0.05% | -1.46% / -2.37% | -0.4 |
|   f15>=1.5 + RS + VWAP + PDH (no gap/open) | 52 (28d) | 63% [50-75] | +0.26% | +0.72% | 56% | +0.56% | +0.45% | -1.45% / -2.24% | 0.9 |
|   FULL + first15 RVOL>=1.2 | 6 (4d) | 33% [10-70] | -0.83% | -0.89% | 33% | -1.40% | -1.19% | -1.94% / -3.02% | -0.9 |
|   FULL + first15 RVOL<1.2 | 2 (2d) | 100% [34-100] | +0.94% | +0.94% | 100% | +2.41% | +2.41% | -0.49% / -0.49% | 2.6 |

**Short side (mirror rules, return sign flipped: win = price fell)**

| Variant | Signals (days) | Win 9:45→10:30 [95% CI] | Avg ret | Median ret | Win →close | Avg →close | Median →close | Avg MAE (to 10:30 / to close) | t |
|---|---|---|---|---|---|---|---|---|---|
| BASELINE short: all names, first15<0 | 500 (75d) | 52% [48-56] | -0.02% | +0.05% | 55% | +0.13% | +0.20% | -1.03% / -1.67% | -0.2 |
| **FULL short rule set** | 1 (1d) | 100% [21-100] | +1.85% | +1.85% | 100% | +3.01% | +3.01% | -0.07% / -0.07% | 0.0 |
|   drop gap band | 6 (5d) | 50% [19-81] | +0.26% | +0.12% | 33% | -1.62% | -1.75% | -1.33% / -2.86% | 0.5 |
|   drop first15<=-1.5% | 2 (2d) | 100% [34-100] | +2.04% | +2.04% | 100% | +3.20% | +3.20% | -0.68% / -0.68% | 10.4 |
|   drop RS<=-1.5pp | 2 (2d) | 100% [34-100] | +1.50% | +1.50% | 100% | +2.48% | +2.48% | -0.11% / -0.11% | 4.3 |
|   drop no-trade-above-open | 14 (9d) | 64% [39-84] | +0.98% | +0.71% | 86% | +2.85% | +2.67% | -1.17% / -1.50% | 1.8 |
|   drop VWAP hold | 5 (4d) | 60% [23-88] | +0.52% | +1.30% | 60% | +1.08% | +1.59% | -0.98% / -1.59% | 0.8 |
|   drop below-PDL | 2 (2d) | 50% [9-91] | +0.66% | +0.66% | 100% | +2.83% | +2.83% | -0.69% / -0.69% | 0.6 |
|   gap -0.5..-5% | 4 (4d) | 50% [15-85] | +0.62% | +0.91% | 25% | -2.15% | -2.81% | -1.59% / -3.70% | 0.8 |
|   first15<=-1.0% | 2 (2d) | 100% [34-100] | +2.04% | +2.04% | 100% | +3.20% | +3.20% | -0.68% / -0.68% | 10.4 |
|   gap -0.5..-5% & first15<=-1.0% | 5 (4d) | 60% [23-88] | +0.95% | +1.85% | 40% | -1.04% | -1.69% | -1.53% / -3.22% | 1.4 |

FULL long signals:
2026-08-13 HOOD gap +1.69 f15 +2.85 rs +2.74 ret1030 +0.36 retc +0.11 mae -0.68 rv None
2026-09-03 TSLA gap +2.58 f15 +2.20 rs +1.95 ret1030 +1.17 retc +0.56 mae -1.10 rv 2.368689784684458
2026-09-03 META gap +2.01 f15 +2.13 rs +1.89 ret1030 -0.88 retc -1.13 mae -1.24 rv 1.6143890730528545
2026-09-21 META gap +2.18 f15 +3.43 rs +3.37 ret1030 +1.25 retc +5.35 mae -0.58 rv 2.826100901782532
2026-10-02 HOOD gap +2.18 f15 +3.51 rs +3.38 ret1030 -0.91 retc -4.10 mae -2.81 rv 1.8608838278838455
2026-10-02 COIN gap +2.70 f15 +2.12 rs +1.99 ret1030 -4.69 retc -7.82 mae -4.74 rv 1.373101860179523
2026-10-05 MSFT gap +0.81 f15 +1.93 rs +1.80 ret1030 -0.90 retc -1.24 mae -1.17 rv 2.1558113584768464
2026-11-09 TSLA gap +0.57 f15 +4.39 rs +3.75 ret1030 +0.58 retc +0.53 mae -0.54 rv 0.9512499485853352
2026-11-30 GOOGL gap +1.29 f15 +1.63 rs +1.56 ret1030 +1.30 retc +4.28 mae -0.43 rv 0.9989580875282967
2026-12-01 PLTR gap +1.41 f15 +3.03 rs +2.90 ret1030 +0.93 retc +2.62 mae -0.34 rv 1.0448828125462037
FULL short signals:
2026-11-05 TSLA gap -2.90 f15 -5.26 rs -4.13 ret1030 -1.85 retc -3.01


### Open-hold tolerance sensitivity (full 6-rule set)
| Tolerance | Long signals | Long win 9:45->10:30 | Long avg | Short signals | Short win | Short avg |
|---|---|---|---|---|---|---|
| 0.00% (strict) | 1 (1d) | 0% | -4.69% | 0 | - | - |
| **0.10% (used)** | 10 (8d) | 60% [31-83] | -0.18% | 1 | 100% | +1.85% |
| 0.25% | 15 (10d) | 67% [42-85] | +0.13% | 4 | 100% [51-100] | +0.95% |
| 0.50% | 19 (12d) | 74% [51-88] | +0.62% | 9 | 67% [35-88] | +0.87% |
| open-hold dropped (V2) | **24 (16d)** | **71% [51-85]** | **+0.74%** | 14 | 64% [39-84] | +0.98% |

### V2 robustness
- First half of sample (before Oct 7): 15 signals, 60% win, avg +0.47%. Second half: 9 signals, 89% win, avg +1.18%.
- Excess vs the same-day average of all names with first-15m > 0: mean +0.57%, median +0.48%.
- Name mix: PLTR 4, TSLA 3, NBIS 3, HOOD/CRCL/META/COIN/GOOGL 2 each, MSFT/AMZN/MSTR/ANT 1 each. PLTR alone in V2: 4 signals, 50% win, avg -0.45%, i.e. PLTR is not reliably the continuation name.
- Worst V2 outcomes (9:45->10:30): COIN Oct 2 -4.69%, PLTR Nov 19 -3.49%, PLTR Sep 23 -1.89%.
- The alert script (Yahoo data, official daily open) reproduces all 19 Webull-backtest V2 hits in the overlapping 60-session window, plus 2 extra (AAPL Nov 4, PLTR Nov 9) from small Yahoo/Webull data differences.

## Caveats (read these)
- **Small sample**: 24 signals on 16 days; the 95% intervals are wide (51-85% win). Signals on the same day are correlated (e.g. Sep 3 and Oct 2 each had 3-4 hits).
- **Selection / data-snooping**: thresholds came from one day (PLTR, Dec 1), and V2 was picked after seeing ~30 variants. Excluding Dec 1 changes V2 only slightly (22 signals, 68% win, avg +0.66%), but that is not a true holdout.
- Watchlist is Randec's list of high-beta, high-attention names in a ~3.5-month window, not a general universe. Regime dependent.
- No costs or slippage. Entry at the 9:45 print is optimistic for fast movers.
- Webull and Yahoo opens differ slightly; the live script uses Yahoo's official daily open.
- Short and catalyst findings are exploratory only.

Files: `backtests/first-hour-continuation/` (`build_dataset.py`, `backtest.py`, `evaluate.py`, `rows.csv` with all 1,008 ticker-days and outcomes). Raw Webull pages live on the box at `/workspace/pltr-continuation-dec1/wb_page*.json` (not committed, ~13 MB). Alert script: `tools/first-hour-cont-alert.py`.

### Full tables, other tolerances
Re-run `python3 backtests/first-hour-continuation/evaluate.py <tolerance>` (e.g. 0.0025) after rebuilding `rows.pkl` with `backtest.py`.
