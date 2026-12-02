import json, pickle, math, itertools
from datetime import datetime, time
from zoneinfo import ZoneInfo
from statistics import mean, median
TZ=ZoneInfo("America/New_York")
W=pickle.load(open("wb_bars.pkl","rb"))
SYMS=[s for s in W if s not in ("SPY","QQQ")]
def daily(sym):
    d=json.load(open(f"yahoo/{sym}_1d_fresh.json"))["chart"]["result"][0]
    q=d["indicators"]["quote"][0]; out={}
    for i,t in enumerate(d["timestamp"]):
        if q["close"][i] is None: continue
        dt=datetime.fromtimestamp(t,TZ).date().isoformat()
        out[dt]={"o":q["open"][i],"h":q["high"][i],"l":q["low"][i],"c":q["close"][i],"v":q["volume"][i]}
    return out
D={s:daily(s) for s in W}
def hm(b): return b["dt"].hour*60+b["dt"].minute
def feat(sym,day):
    bs=W[sym].get(day)
    if not bs or hm(bs[0])!=570: return None
    ds=sorted(D[sym]); 
    if day not in D[sym]: return None
    i=ds.index(day)
    if i==0: return None
    prev=D[sym][ds[i-1]]
    m={hm(b):b for b in bs}
    for need in (570,575,580,585): 
        if need not in m: return None
    if 625 not in m: return None  # need through 10:25 bar
    pre=[m[k] for k in (570,575,580)]
    op=pre[0]["o"]
    entry=pre[-1]["c"]   # price at 9:45
    f15=entry/op-1
    gap=op/prev["c"]-1
    # VWAP on 5m bars (typical price)
    num=den=0; vw_ok_long=True; vw_ok_short=True; vwap_last=None
    for b in pre:
        tp=(b["h"]+b["l"]+b["c"])/3; num+=tp*b["v"]; den+=b["v"]; vw=num/den
        if b["c"]<vw: vw_ok_long=False
        if b["c"]>vw: vw_ok_short=False
        vwap_last=vw
    lowmin=min(b["l"] for b in pre); highmax=max(b["h"] for b in pre)
    after=[b for b in bs if hm(b)>=585]   # from 9:45 bar
    to1030=[b for b in after if hm(b)<=625]
    c1030=m[625]["c"]; cl=bs[-1]["c"]
    ret1030=c1030/entry-1; retc=cl/entry-1
    mae1030=min(b["l"] for b in to1030)/entry-1; mfe1030=max(b["h"] for b in to1030)/entry-1
    maec=min(b["l"] for b in after)/entry-1; mfec=max(b["h"] for b in after)/entry-1
    maeS1030=entry/max(b["h"] for b in to1030)-1  # short adverse (neg)
    maeSc=entry/max(b["h"] for b in after)-1
    # first-15 volume vs trailing 20-day avg first-15 volume
    v15=sum(b["v"] for b in pre)
    hist=[]
    for d2 in sorted(W[sym]):
        if d2>=day: break
        b2=W[sym][d2]
        if len(b2)>=3 and hm(b2[0])==570:
            hist.append(sum(x["v"] for x in b2[:3]))
    rv=(v15/mean(hist[-20:])) if len(hist)>=10 else None
    return dict(sym=sym,day=day,open=op,entry=entry,prev_close=prev["c"],pdh=prev["h"],pdl=prev["l"],gap=gap,f15=f15,
        vwap_long=vw_ok_long,vwap_short=vw_ok_short,holdopen_long=lowmin>=op,holdopen_short=highmax<=op,
        lowmin_vs_open=lowmin/op-1,highmax_vs_open=highmax/op-1,
        above_pdh=entry>prev["h"],below_pdl=entry<prev["l"],
        ret1030=ret1030,retc=retc,mae1030=mae1030,maec=maec,maeS1030=maeS1030,maeSc=maeSc,rvol15=rv,vwap=vwap_last)
days=sorted(set(d for s in W for d in W[s]))
rows=[]; 
spy={}
for d in days:
    f=feat("SPY",d)
    if f: spy[d]=f
for d in days:
    if d not in spy: continue
    for s in SYMS:
        f=feat(s,d)
        if f:
            f["rs"]=f["f15"]-spy[d]["f15"]; f["spy_f15"]=spy[d]["f15"]; rows.append(f)
print("sessions with SPY",len(spy),"rows",len(rows),"range",min(spy),max(spy))
pickle.dump(rows,open("rows.pkl","wb"))
