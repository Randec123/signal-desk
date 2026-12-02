#!/usr/bin/env bash
# Rebuild data/desk.json from the paper logs (unless --snapshots-only),
# refresh Mag 7, 5 Pillars and Chain Volume snapshots, commit data/ only if it changed,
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

# Chain Volume (DefiLlama free API, daily data). The builder itself skips the
# refetch when data/chain-volume.json is under 3 hours old. Best-effort.
if python3 tools/build-chain-volume.py && python3 - <<'PYCV'
import json
d = json.load(open("data/chain-volume.json"))
assert d.get("asOfET") and d.get("days") and isinstance(d.get("chains"), list) and d.get("volume")
PYCV
then
  FILES="${FILES} data/chain-volume.json"
else
  echo "chain-volume refresh skipped or invalid; not staging a new file" >&2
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
for name in ("data/five-pillars.json", "data/mag7.json"):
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
