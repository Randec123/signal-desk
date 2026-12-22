#!/usr/bin/env bash
# After-close refresh of the strong-close / Day 2-3 continuation data and the
# 2-week Carry-Over watch list (including reclaim / pullback watch names).
#
# Re-reads data/low-float-momo.json and data/five-pillars.json, fetches fresh free
# Yahoo Finance daily bars (--force bypasses the short cache, so after 4:00 PM ET the
# bars are the final closing bars), updates the local state in state/ (gitignored),
# then commits ONLY those two data files, pulls --rebase (autostash keeps other
# uncommitted work on the box intact) and pushes to main. Never prints $GH_TOKEN.
#
# Usage (weekdays, around 4:15 PM ET):
#   bash continuation-after-close.sh            # refresh + commit + pull --rebase + push
#   bash continuation-after-close.sh --no-push  # refresh only (local files)
set -euo pipefail
cd "$(dirname "$0")"

PUSH=1
if [ "${1:-}" = "--no-push" ]; then PUSH=0; fi
if [ "$PUSH" -eq 1 ] && [ -z "${GH_TOKEN:-}" ]; then echo "GH_TOKEN not set" >&2; exit 1; fi

timeout 300 python3 tools/continuation_tracker.py --enrich-all --force

python3 - <<'PYCHK'
import json, sys
for name in ("data/low-float-momo.json", "data/five-pillars.json"):
    d = json.load(open(name))
    assert isinstance(d.get("carryOver"), list), f"{name}: carryOver missing"
    assert isinstance(d.get("carryOverMeta"), dict), f"{name}: carryOverMeta missing"
    phases = {x.get("continuation", {}).get("barPhase") for x in d["carryOver"]}
    meta = d["carryOverMeta"]
    print(f"{name}: listed={len(d['carryOver'])} stillStrong={meta.get('stillStrongCount')} "
          f"reclaimed={meta.get('reclaimedCount')} reclaimWatch={meta.get('reclaimWatchCount')} "
          f"pullbackWatch={meta.get('pullbackWatchCount')} phases={sorted(p for p in phases if p)} "
          f"bars as of {meta.get('asOfET')}")
PYCHK

if [ "$PUSH" -eq 0 ]; then echo "Refreshed continuation data (not pushed)"; exit 0; fi

git config user.name >/dev/null || git config user.name "Randec123"
git config user.email >/dev/null || git config user.email "350354584+Randec123@users.noreply.github.com"

AUTH=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
BRANCH=$(git rev-parse --abbrev-ref HEAD)
if [ "$BRANCH" != "main" ]; then echo "Not on main (on $BRANCH); aborting" >&2; exit 1; fi

# Bring in remote commits first so the data commit lands on top of them.
git -c http.extraheader="AUTHORIZATION: basic ${AUTH}" pull -q --rebase --autostash origin main

git add data/low-float-momo.json data/five-pillars.json
if git diff --cached --quiet; then
  echo "No changes to continuation data files"
else
  STAMP=$(python3 -c "import json;print(json.load(open('data/low-float-momo.json')).get('continuationAsOfET') or '')")
  git commit -q -m "Refresh strong-close / continuation & carry-over data after close (bars as of ${STAMP})"
fi

git -c http.extraheader="AUTHORIZATION: basic ${AUTH}" pull -q --rebase --autostash origin main
git -c http.extraheader="AUTHORIZATION: basic ${AUTH}" push -q origin HEAD:main
echo "Pushed continuation data ($(git rev-parse --short HEAD))"
