import json, re, pickle
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import defaultdict
TZ=ZoneInfo("America/New_York")
bars=defaultdict(dict)  # sym -> epoch -> bar
for i in range(1,6):
    raw=open(f"wb_page{i}.json").read()
    s=raw.find('{"result"'); e=raw.rfind('}')
    d=json.loads(raw[s:e+1])
    for it in d["result"]:
        for b in it["result"]:
            dt=datetime.fromisoformat(b["time"].replace("+0000","+00:00")).astimezone(TZ)
            bars[it["symbol"]][int(dt.timestamp())]={"dt":dt,"o":float(b["open"]),"h":float(b["high"]),"l":float(b["low"]),"c":float(b["close"]),"v":int(float(b["volume"]))}
out={}
for sym,m in bars.items():
    byday=defaultdict(list)
    for t in sorted(m):
        b=m[t]; byday[b["dt"].date().isoformat()].append(b)
    out[sym]=dict(byday)
    days=sorted(byday)
    full=[d for d in days if len(byday[d])>=70]
    print(sym,len(days),"days",days[0],days[-1],"full",len(full))
pickle.dump(out,open("wb_bars.pkl","wb"))
