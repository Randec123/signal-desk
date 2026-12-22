#!/usr/bin/env bash
# Rebuild data/desk.json from the paper logs (unless --snapshots-only),
# refresh Mag 7 and 5 Pillars snapshots, update the signal outcome tracker (data/outcomes.json),
# include the Low Float snapshot if present,
# refresh the pre-trade Checklist snapshot (data/checklist.json),
# commit data/ only if it changed,
# then pull --rebase and push to main using $GH_TOKEN (never stored in .git/config).
set -euo pipefail
cd "$(dirname "$0")"
[ -n "${GH_TOKEN:-}" ] || { echo "GH_TOKEN not set" >&2; exit 1; }

SNAPSHOTS_ONLY=0
if [ "${1:-}" = "--snapshots-only" ]; then
  SNAPSHOTS_ONLY=1
fi

FILES=""
if [ "$SNAPSHOTS_ONLY" -eq 0 ]; then
  python3 tools/build-data.py
  python3 -c "import json;json.load(open('data/desk.json'))" || { echo "invalid JSON" >&2; exit 1; }
  FILES="data/"
fi

# 5 Pillars and Mag 7 snapshots. Best-effort: a failed build keeps the last
# good file and does not block the paper-log publish.
if python3 tools/build-five-pillars.py --skip-mag7 && python3 - <<'PYFP'
import json
d = json.load(open("data/five-pillars.json"))
assert d.get("asOfET") and isinstance(d.get("meets5"), list) and isinstance(d.get("nearMiss"), list)
PYFP
then
  FILES="${FILES} data/five-pillars.json"
else
  echo "five-pillars refresh skipped or invalid; not staging a new file" >&2
  if [ -f data/five-pillars.json ] && python3 -c "import json;d=json.load(open('data/five-pillars.json'));assert isinstance(d.get('meets5'), list)"; then
    FILES="${FILES} data/five-pillars.json"
  fi
fi

if python3 tools/build-mag7.py && python3 - <<'PYM7'
import json
d = json.load(open("data/mag7.json"))
assert d.get("asOfET") and isinstance(d.get("names"), list) and 4 <= len(d["names"]) <= 7
PYM7
then
  FILES="${FILES} data/mag7.json"
else
  echo "mag7 refresh skipped or invalid; not staging a new file" >&2
  if [ -f data/mag7.json ] && python3 -c "import json;d=json.load(open('data/mag7.json'));assert isinstance(d.get('names'), list) and d['names']"; then
    FILES="${FILES} data/mag7.json"
  fi
fi

# Signal outcome tracker: logs each alert once into data/outcomes.json and measures it
# with free Yahoo data (backfills everything still in the logs). Best-effort: if it fails,
# the last good outcomes.json stays published and the rest of the publish continues.
if timeout 600 python3 tools/track_outcomes.py && python3 - <<'PYOUT'
import json
d = json.load(open("data/outcomes.json"))
assert isinstance(d.get("alerts"), list) and d.get("stats") and d.get("asOfET")
PYOUT
then
  FILES="${FILES} data/outcomes.json"
else
  echo "outcome tracker failed or invalid; keeping the last committed outcomes.json" >&2
fi

# Low Float scanner snapshot is written by tools/low-float-momo-scan.py
# (every 5 minutes during 7-11 AM ET when that routine passes --publish).
# Hourly / snapshot publishes just include the file if it is present and valid.
if [ -f data/low-float-momo.json ] && python3 - <<'PYLF'
import json
d = json.load(open("data/low-float-momo.json"))
assert d.get("asOfET") and isinstance(d.get("hits"), list)
PYLF
then
  FILES="${FILES} data/low-float-momo.json"
else
  echo "low-float snapshot missing or invalid; not staging a new file" >&2
fi

# Strong-close / Day 2-3 continuation & 2-week carry-over tracker for Low Float and 5 Pillars.
# Refreshes both snapshots in place using free Yahoo Finance daily bars (including final
# closing-bar strong-close values whenever publish.sh runs after 4:00 PM ET). Best-effort.
if [ -f tools/continuation_tracker.py ]; then
  if timeout 120 python3 tools/continuation_tracker.py --enrich-all; then
    :
  else
    echo "continuation enrichment failed; keeping existing scan snapshots" >&2
  fi
fi

# Options Flow (tools/build_options_flow.py -> data/options-flow.json, plus the
# rolling baseline in data/options-flow-history.json). Free Yahoo Finance chains
# via yfinance for the Mag 7 + Webull "Options" watchlist (data/options-flow-universe.json).
# Moved here from WickHound Terminal on Dec 15, 2026. Best-effort with a time
# budget; a failure keeps the last good file and never blocks the publish.
if [ -f tools/build_options_flow.py ]; then
  if timeout 280 python3 tools/build_options_flow.py && python3 - <<'PYOF'
import json
d = json.load(open("data/options-flow.json"))
assert d.get("asOfET") and isinstance(d.get("tickers"), list) and d["tickers"]
PYOF
  then
    :
  else
    echo "options-flow refresh failed; keeping the last good file" >&2
  fi
  if [ -f data/options-flow.json ] && python3 -c "import json;assert json.load(open('data/options-flow.json')).get('tickers')"; then
    FILES="${FILES} data/options-flow.json"
    [ -f data/options-flow-history.json ] && FILES="${FILES} data/options-flow-history.json"
    [ -f data/options-flow-universe.json ] && FILES="${FILES} data/options-flow-universe.json"
  fi
fi

# Pre-trade Checklist (tools/build-checklist.py -> data/checklist.json). Scores the Webull
# "Options" watchlist on VWAP, key levels, liquidity sweeps, RS vs SPY, volume/options flow
# and time of day. Free Yahoo chart data plus data/options-flow.json. Best-effort: a failure
# keeps the last good file and never blocks the publish.
if [ -f tools/build-checklist.py ]; then
  if timeout 180 python3 tools/build-checklist.py && python3 - <<'PYCL'
import json
d = json.load(open("data/checklist.json"))
assert d.get("asOfET") and isinstance(d.get("rows"), list) and d["rows"]
PYCL
  then
    FILES="${FILES} data/checklist.json"
  else
    echo "checklist refresh failed or invalid; keeping the last good file" >&2
    if [ -f data/checklist.json ] && python3 -c "import json;assert json.load(open('data/checklist.json')).get('rows')"; then
      FILES="${FILES} data/checklist.json"
    fi
  fi
fi

FILES=$(echo $FILES | xargs)
if [ -z "$FILES" ]; then
  echo "Nothing to publish"
  exit 0
fi

AS_OF=$(python3 - <<'PYASOF'
import json
from pathlib import Path
stamp = "unknown"
desk = Path("data/desk.json")
if desk.exists():
    try:
        s = json.load(open(desk)).get("asOfET", "")
        if s:
            stamp = s if "ET" in str(s) else f"{s} ET"
    except Exception:
        pass
# Prefer the newest snapshot stamp when publishing snapshots only, or when it is later-looking.
for name in ("data/five-pillars.json", "data/mag7.json", "data/low-float-momo.json"):
    p = Path(name)
    if not p.exists():
        continue
    try:
        s = json.load(open(p)).get("asOfET") or ""
        if s:
            stamp = s if "ET" in s else f"{s} ET"
    except Exception:
        pass
print(stamp)
PYASOF
)

git config user.name >/dev/null || git config user.name "Randec123"
git config user.email >/dev/null || git config user.email "350354584+Randec123@users.noreply.github.com"
git add $FILES
if git diff --cached --quiet; then echo "No changes to data files"; exit 0; fi
git commit -q -m "Refresh WickHound Signals data (as of ${AS_OF})"
AUTH=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
git -c http.extraheader="AUTHORIZATION: basic ${AUTH}" pull -q --rebase origin main
git -c http.extraheader="AUTHORIZATION: basic ${AUTH}" push -q origin HEAD:main
echo "Pushed Signal Desk data as of ${AS_OF}"
