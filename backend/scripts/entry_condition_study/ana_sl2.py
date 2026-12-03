import json, sys, os
sys.path.insert(0, os.path.abspath("../.."))
from app.services import pump_flip as PF
d=json.load(open("pump_sl_trades_2026_12_04.json",encoding="utf-8"))
mid=(d["t0"]+d["t1"])/2
def px(side,e,fav=None,adv=None):
    if side=="LONG": return e*(1+fav/100) if fav is not None else e*(1-adv/100)
    return e/(1+fav/100) if fav is not None else e*(1+adv/100)
def replay(x, be=None, tp=None, trail=None):
    """be=(arm%, lock%) : 유리 arm% 닿은 다음 봉부터 손절을 진입+lock% 로 · tp=LONG/SHORT 익절 % 교체 · trail=(arm%, gap%)"""
    s,e=x["side"],x["entry"]; armed=False; best=0
    tpv = tp
    for k,(t,fav,adv,c) in enumerate(x["path"]):
        last = k==len(x["path"])-1
        # 이번 봉: 보호 손절 먼저(보수)
        if armed:
            stop_fav = (be[1] if be else 0)
            if trail: stop_fav=max(stop_fav, best-trail[1])
            if -adv <= stop_fav:      # 이 봉 저점(LONG)이 보호선 아래
                return PF.roi_pct(s,e,px(s,e,fav=stop_fav),2),"BE"
        if tpv is not None and fav>=tpv:
            if not (last and x["why"]=="SL"):   # 원래 이 봉에 손절이면 손절 우선
                return PF.roi_pct(s,e,px(s,e,fav=tpv),2),"TP2"
        best=max(best,fav)
        if (be and best>=be[0]) or (trail and best>=trail[0]): armed=True
    return x["roi"],x["why"]
def rep(name, sel, **kw):
    out=[]
    for fam,tr in d["fams"].items():
        for side in ("SHORT","LONG"):
            t=[x for x in tr if x["side"]==side]
            r=[]; nsl=0
            for x in t:
                if not sel(fam,side,x): continue
                roi,w=replay(x,**{k:v for k,v in kw.items() if k!="side_only"}) if kw.get("side_only") in (None,side) else (x["roi"],x["why"])
                r.append((x["t"],roi,w))
            a=sum(v for tt,v,w in r if tt<mid); b=sum(v for tt,v,w in r if tt>=mid)
            out.append(f"{fam}{side[0]} n{len(r)} SL{sum(w=='SL' for _,_,w in r)} {a+b:+.0f}({a:+.0f}/{b:+.0f})")
    print(f"{name:28}", " | ".join(out))
ALL=lambda f,s,x: True
rep("기준", ALL)
for a in (8,10,15):
    rep(f"본전보호 +{a}%→+1%", ALL, be=(a,1))
rep("본전보호 +10%→+5%", ALL, be=(10,5))
rep("추적 +10%·간격8", ALL, trail=(10,8))
rep("추적 +15%·간격10", ALL, trail=(15,10))
for tp in (15,20):
    rep(f"익절 {tp}%", ALL, tp=tp)
rep("LONG prior 제외", lambda f,s,x: not(s=="LONG" and x["f"]["prior"]))
rep("LONG dd_pk>8 제외", lambda f,s,x: not(s=="LONG" and x["f"]["dd_pk"]>8))
rep("LONG dip>30 제외", lambda f,s,x: not(s=="LONG" and x["f"]["dip"]>30))
rep("SHORT dd_pk<15 제외", lambda f,s,x: not(s=="SHORT" and x["f"]["dd_pk"]<15))
rep("SHORT sl_pct<15 제외", lambda f,s,x: not(s=="SHORT" and x["f"]["sl_pct"]<15))
print("--- 민감도")
for th in (20,25,30,35,40,50):
    rep(f"LONG dip>{th} 제외", lambda f,s,x,th=th: not(s=="LONG" and x["f"]["dip"]>th))
for th in (8,10,12,15,20):
    rep(f"SHORT dd_pk<{th} 제외", lambda f,s,x,th=th: not(s=="SHORT" and x["f"]["dd_pk"]<th))
print("--- 조합")
rep("dip>30 + 추적10/8(LONG)", lambda f,s,x: not(s=="LONG" and x["f"]["dip"]>30), trail=(10,8), side_only="LONG")
rep("추적10/8 LONG만", ALL, trail=(10,8), side_only="LONG")
