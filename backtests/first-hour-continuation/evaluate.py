import pickle, math, json
from statistics import mean, median
rows=pickle.load(open("rows.pkl","rb"))
import sys
TOL=float(sys.argv[1]) if len(sys.argv)>1 else 0.001
def wilson(w,n,z=1.96):
    if n==0: return (0,0)
    p=w/n; d=1+z*z/n; c=p+z*z/(2*n); a=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))
    return ((c-a)/d,(c+a)/d)
def stats(sel,side="long"):
    n=len(sel)
    if n==0: return dict(n=0)
    sg=1 if side=="long" else -1
    r1=[sg*x["ret1030"] for x in sel]; rc=[sg*x["retc"] for x in sel]
    m1=[(x["mae1030"] if side=="long" else x["maeS1030"]) for x in sel]
    mc=[(x["maec"] if side=="long" else x["maeSc"]) for x in sel]
    w1=sum(r>0 for r in r1); wc=sum(r>0 for r in rc)
    lo,hi=wilson(w1,n)
    sd=(sum((r-mean(r1))**2 for r in r1)/(n-1))**.5 if n>1 else 0
    t=mean(r1)/(sd/math.sqrt(n)) if sd>0 else 0
    return dict(n=n,days=len(set(x["day"] for x in sel)),w1=w1/n,wc=wc/n,a1=mean(r1)*100,m1=median(r1)*100,ac=mean(rc)*100,mc=median(rc)*100,
        mae1=mean(m1)*100,maem1=median(m1)*100,maec=mean(mc)*100,wlo=lo*100,whi=hi*100,t=t)
# rule predicates
def L(cfg):
    g0,g1,f,rs=cfg.get("g0",.005),cfg.get("g1",.03),cfg.get("f",.015),cfg.get("rs",.015)
    def pred(x,drop=()):
        c={}
        c["gap"]=g0<=x["gap"]<=g1
        c["f15"]=x["f15"]>=f
        c["rs"]=x["rs"]>=rs
        c["open"]=x["lowmin_vs_open"]>=-cfg.get("tol",TOL)
        c["vwap"]=x["vwap_long"]
        c["pdh"]=x["above_pdh"]
        return all(v for k,v in c.items() if k not in drop)
    return pred
def S(cfg):
    g0,g1,f,rs=cfg.get("g0",.005),cfg.get("g1",.03),cfg.get("f",.015),cfg.get("rs",.015)
    def pred(x,drop=()):
        c={}
        c["gap"]=-g1<=x["gap"]<=-g0
        c["f15"]=x["f15"]<=-f
        c["rs"]=x["rs"]<=-rs
        c["open"]=x["highmax_vs_open"]<=cfg.get("tol",TOL)
        c["vwap"]=x["vwap_short"]
        c["pdh"]=x["below_pdl"]
        return all(v for k,v in c.items() if k not in drop)
    return pred
def run(rowsel,side,cfg=None,drop=()):
    p=(L if side=="long" else S)(cfg or {})
    return [x for x in rowsel if p(x,drop)]
def fmt(name,s):
    if s["n"]==0: return f"| {name} | 0 | - | - | - | - | - | - | - | - |"
    return f"| {name} | {s['n']} ({s['days']}d) | {s['w1']*100:.0f}% [{s['wlo']:.0f}-{s['whi']:.0f}] | {s['a1']:+.2f}% | {s['m1']:+.2f}% | {s['wc']*100:.0f}% | {s['ac']:+.2f}% | {s['mc']:+.2f}% | {s['mae1']:.2f}% / {s['maec']:.2f}% | {s['t']:.1f} |"
hdr="| Variant | Signals (days) | Win 9:45→10:30 [95% CI] | Avg ret | Median ret | Win →close | Avg →close | Median →close | Avg MAE (to 10:30 / to close) | t |\n|---|---|---|---|---|---|---|---|---|---|"
res={}
out=[]
def section(title,rowsel,tag):
    out.append(f"\n### {title}\n")
    # baselines
    bl=[x for x in rowsel if x["f15"]>0]; bs=[x for x in rowsel if x["f15"]<0]
    out.append(hdr)
    out.append(fmt("BASELINE long: all names, first15>0",stats(bl)))
    out.append(fmt("BASELINE all names, any (unconditional long)",stats(rowsel)))
    full=run(rowsel,"long"); res[tag+"_full_long"]=stats(full)
    out.append(fmt("**FULL long rule set**",stats(full)))
    for k,lab in [("gap","drop gap band"),("f15","drop first15>=1.5%"),("rs","drop RS>=1.5pp"),("open","drop no-trade-below-open"),("vwap","drop VWAP hold"),("pdh","drop above-PDH")]:
        out.append(fmt("  "+lab,stats(run(rowsel,"long",drop=(k,)))))
    out.append(fmt("  gap band 0.5-5%",stats(run(rowsel,"long",{"g1":.05}))))
    out.append(fmt("  first15>=1.0% (RS>=1.5)",stats(run(rowsel,"long",{"f":.01}))))
    out.append(fmt("  first15>=1.0% & RS>=1.0",stats(run(rowsel,"long",{"f":.01,"rs":.01}))))
    out.append(fmt("  gap 0.5-5% & first15>=1.0%",stats(run(rowsel,"long",{"g1":.05,"f":.01}))))
    out.append(fmt("  gap>=0.5% (no cap), rest as full",stats(run(rowsel,"long",{"g1":9}))))
    out.append(fmt("  gap >=0 (any positive), rest as full",stats(run(rowsel,"long",{"g0":0,"g1":9}))))
    out.append(fmt("  only first15>=1.5% & RS>=1.5",stats(run(rowsel,"long",drop=("gap","open","vwap","pdh")))))
    out.append(fmt("  f15>=1.5 + RS + hold open + VWAP (no gap/PDH)",stats(run(rowsel,"long",drop=("gap","pdh")))))
    out.append(fmt("  f15>=1.5 + RS + VWAP + PDH (no gap/open)",stats(run(rowsel,"long",drop=("gap","open")))))
    # rvol add-on
    rv=[x for x in full if x["rvol15"] and x["rvol15"]>=1.2]; out.append(fmt("  FULL + first15 RVOL>=1.2",stats(rv)))
    rv2=[x for x in full if x["rvol15"] and x["rvol15"]<1.2]; out.append(fmt("  FULL + first15 RVOL<1.2",stats(rv2)))
    out.append("\n**Short side (mirror rules, return sign flipped: win = price fell)**\n"); out.append(hdr)
    out.append(fmt("BASELINE short: all names, first15<0",stats(bs,"short")))
    fs=run(rowsel,"short"); res[tag+"_full_short"]=stats(fs,"short")
    out.append(fmt("**FULL short rule set**",stats(fs,"short")))
    for k,lab in [("gap","drop gap band"),("f15","drop first15<=-1.5%"),("rs","drop RS<=-1.5pp"),("open","drop no-trade-above-open"),("vwap","drop VWAP hold"),("pdh","drop below-PDL")]:
        out.append(fmt("  "+lab,stats(run(rowsel,"short",drop=(k,)),"short")))
    out.append(fmt("  gap -0.5..-5%",stats(run(rowsel,"short",{"g1":.05}),"short")))
    out.append(fmt("  first15<=-1.0%",stats(run(rowsel,"short",{"f":.01}),"short")))
    out.append(fmt("  gap -0.5..-5% & first15<=-1.0%",stats(run(rowsel,"short",{"g1":.05,"f":.01}),"short")))
    return full,fs
all_full,all_fs=section("ALL sessions (Aug 13 - Dec 1, 2026)",rows,"all")
rows_ex=[x for x in rows if x["day"]!="2026-12-01"]
section("EXCLUDING Dec 1 (the day the rules were derived from)",rows_ex,"ex")
# list signals
print("\n".join(out))
print("\nFULL long signals:")
for x in sorted(all_full,key=lambda x:x["day"]):
    print(x["day"],x["sym"],f"gap {x['gap']*100:+.2f} f15 {x['f15']*100:+.2f} rs {x['rs']*100:+.2f} ret1030 {x['ret1030']*100:+.2f} retc {x['retc']*100:+.2f} mae {x['mae1030']*100:.2f} rv {x['rvol15']}")
print("FULL short signals:")
for x in sorted(all_fs,key=lambda x:x["day"]):
    print(x["day"],x["sym"],f"gap {x['gap']*100:+.2f} f15 {x['f15']*100:+.2f} rs {x['rs']*100:+.2f} ret1030 {x['ret1030']*100:+.2f} retc {x['retc']*100:+.2f}")
open("eval_out.md","w").write("\n".join(out))
