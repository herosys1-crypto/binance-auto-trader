"""1번(급등 정점 4H SHORT) 진입 시점 · 진입 뒤 관리 · 손실 고정 크기 — 기획 A·B·C (2026-12-22, 사장님 「진입 시점·관리·손실 고정 연구 바로 진행해줘」).
신호 = 운영 pump_flip 판정(events("SHORT"), pump_wait7_entry 와 같음) · 진입·청산 = 운영 그림자 함수 pump_flip_confirm.find_entry·find_rise·indicator_gate·replay 그대로.
2배 · 손절 가격 30%(ROI −60) · 증거금 1,000 · 체결당 0.1% · 60일 기한 · 동시 3. 인자 seen | unseen. 사전등록 = 볼트 「진입·진입 후 관리 개선 기획 2026-12-22」 6절.
연구 전용 — 주문 없음 · 키 없음 · 바이낸스 요청 없음."""
import glob, json, os, pickle, random, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A
from pump_add_study_2026_12_07 import PF, M, H
from app.services import pump_flip_confirm as CF
# 메모리 절약(12/22 PC 여유 4GB): 전 종목을 한꺼번에 올리지 않고 종목 하나씩 신호·진입·청산을 계산한다. 신호 판정은 pump_wait7_entry.events 와 같다.
HERE = os.path.dirname(os.path.abspath(__file__))
DAY = 24 * H
P0 = PF.Params()
which = sys.argv[1] if len(sys.argv) > 1 else "seen"


def boot(p, n=3000):
    r = random.Random(1); b = sorted(sum(r.choice(p) for _ in p) for _ in range(n)); return b[n // 20], b[-n // 20]


def cap(v, n):
    act, out = [], []
    for x in sorted(v, key=lambda z: z["T"]):
        act = [a for a in act if a["out"] > x["T"]]
        if len(act) < n and all(a["sym"] != x["sym"] for a in act): act.append(x); out.append(x)
    return out


def signals(rows):
    """(j, e): 1번 SHORT 진입(4H 마감) 위치 · 신호가. 운영 pump_flip 판정 그대로."""
    if len(rows) < 240:
        return []
    b = PF.indicators(M.agg(rows, 4, 0)); ix = {int(r[0]): k for k, r in enumerate(rows)}
    return [(ix[en["T"]], float(en["e"])) for en in A.entries("x", b, [PF.is_peak_signal(b, i, P0) for i in range(len(b))], P0, False)
            if en["side"] == "SHORT" and en["T"] in ix]


def seen_iter():
    names = sorted({os.path.basename(f)[:-5] for d in ("cache_1h_old", "cache_1h_all") for f in glob.glob(os.path.join(HERE, d, "*.json"))})
    for s in names:
        parts = []
        for d in ("cache_1h_old", "cache_1h_all"):
            f = os.path.join(HERE, d, s + ".json")
            parts.append(json.load(open(f)) if os.path.exists(f) else [])
        sig = [(int(parts[k][j][0]), e) for k in (0, 1) for j, e in signals(parts[k])]
        rows = {int(r[0]): r for part in parts for r in part}
        rows = [rows[t] for t in sorted(rows)]
        ix = {int(r[0]): k for k, r in enumerate(rows)}
        yield s, rows, sorted({(ix[t], e) for t, e in sig if t in ix})


LO = {}
def unseen_iter():
    """pump548_unseen.inject 와 같은 구간 자르기(급등 ×1.5 앞 60일~뒤 80일) — 종목 하나씩."""
    for d in ("cache_1h_old", "cache_1h_all"):
        for f in glob.glob(os.path.join(HERE, d, "*.json")):
            r = json.load(open(f))
            if r:
                s = os.path.basename(f)[:-5]; LO[s] = min(LO.get(s, 1 << 62), int(r[0][0]))
    U = pickle.load(open(os.environ["TEMP"] + "/surgeU.pkl", "rb"))
    for k in list(U):
        t, v = U.pop(k)[:2]
        a = int(np.argmax(t % (4 * H) == 0)); c = v[a + 3::4, 3]; i = np.where(c[12:] / c[:-12] >= 1.5)[0] + 12
        if not len(i):
            continue
        w = []
        for x in a + i * 4:
            lo, hi = max(a, int(x) - 24 * 60), min(len(t), int(x) + 24 * 80)
            lo = a + (lo - a) // 4 * 4
            if w and lo <= w[-1][1]: w[-1][1] = hi
            else: w.append([lo, hi])
        for lo, hi in w:
            if hi - lo > 24 * 10:
                rows = [[int(t[q]), *map(float, v[q])] for q in range(lo, hi)]
                yield f"{k.split('#')[0]}@{t[lo]}", rows, signals(rows)


from datetime import datetime as _D, timezone as _Z
_ms = lambda *a: int(_D(*a, tzinfo=_Z.utc).timestamp() * 1000)   # noqa: E731
def grp(s, T):
    s = s.split("@")[0]
    return "안 본 시기 2023" if T < _ms(2024, 1, 1) else "안 본 시기 2024" if T < _ms(2024, 12, 14) else "만들 때 쓴 시기·종목" if s in LO and T >= LO[s] else "쓴 시기·안 본 종목(상폐 등)"


keep = (lambda v: v) if which == "seen" else (lambda v: [x for x in v if grp(x["sym"], x["T"]) != "만들 때 쓴 시기·종목"])   # noqa: E731
SL = 0.30
M0 = 1000.0
RISK = M0 * 2 * SL                                 # 지금 최대 손실 600
MCAP = 3000.0
BASE = dict(TP_LADDER=CF.TP_LADDER, TRAIL=CF.TRAIL, MAX_DAYS=CF.MAX_DAYS)


def dicts(rows):
    return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]),
             "v": float(r[5]) if len(r) > 5 else 0.0, "done": True} for r in rows]


def entries_of(rows, j, e):
    D = dicts(rows[j:j + 24 * 70])
    if len(D) < 30:
        return None, None
    t0 = D[0]["t"]
    gate = CF.indicator_gate(dicts(rows[max(0, j - 420):j + 24 * 6]))
    hi = max(float(r[2]) for r in rows[max(0, j - 4):j]) if j >= 1 else e
    E = {}
    E["A0 바로"] = (t0, D[0]["o"], False)
    r = CF.find_rise(t0, e, D, 0.07, 72)
    E["A1 +7% 대기(지금)"] = (r[0], r[1], True) if isinstance(r, tuple) else None
    for nm, drop, g in (("A2 3% 내려온 뒤", 0.03, None), ("A3 10% 내려온 뒤", 0.10, None),
                        ("A4 지표 약세 뒤", None, gate), ("A5 3%+지표", 0.03, gate)):
        r = CF.find_entry(e, t0, D, drop, 120, g)
        E[nm] = (r[0], r[1], False) if isinstance(r, tuple) else None
    a4 = E["A4 지표 약세 뒤"]
    if a4:
        r = CF.find_rise(a4[0], a4[1], D, 0.07, 72)
        E["A6 지표 뒤 +7%"] = (r[0], r[1], True) if isinstance(r, tuple) else None
    else:
        E["A6 지표 뒤 +7%"] = None
    return E, (D, hi)


EXITS = {
    "X0 지금(사다리25·추적5)": dict(),
    "X1 +확장(−58%에 500)": dict(ext=(58.0, 0.5, 60.0)),
    "X2 TP1 35·되돌림15": dict(cfg=dict(TP_LADDER=tuple(35.0 + 5.0 * k for k in range(20)), TRAIL=15.0)),
    "X3 추적 10": dict(cfg=dict(TRAIL=10.0)),
    "X4 전량익절 ROI25": dict(tp=0.125),
    "X5 전량익절 ROI50": dict(tp=0.25),
    "X6 48시간 기한": dict(cfg=dict(MAX_DAYS=2)),
    "X7 72시간 기한": dict(cfg=dict(MAX_DAYS=3)),
    "X8 10일 기한": dict(cfg=dict(MAX_DAYS=10)),
    "X9 확장+TP1 35·되돌림15(사전등록 밖)": dict(ext=(58.0, 0.5, 60.0), cfg=dict(TP_LADDER=tuple(35.0 + 5.0 * k for k in range(20)), TRAIL=15.0)),
}


def run(D, t, px, fill, sl=SL, ext=None, tp=None, cfg=None):
    for k, v in {**BASE, **(cfg or {})}.items():
        setattr(CF, k, v)
    try:
        r = CF.replay(px, px * (1 + sl), t, D, tp_all=(px * (1 - tp) if tp else None), lev=2, ext=ext, fill_bar=fill)
    finally:
        for k, v in BASE.items():
            setattr(CF, k, v)
    if r["roi"] is None:
        r["roi"], r["closed_ts"] = r["mark_roi"], r["last_ts"]
    return r


def line(nm, v, nsig, show_boot=False):
    v = cap(keep(v), 3)
    p = [x["p"] for x in v]
    if not p:
        print(f"  {nm:24s} 0건"); return
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    b = boot(p) if show_boot else None
    print(f"  {nm:24s} {len(p):4d}건 승{100*sum(x > 0 for x in p)/len(p):5.1f}% 합{sum(p):+9,.0f} 신호당{sum(p)/max(nsig,1):+7.1f} 건당{np.mean(p):+7.1f} "
          f"최악{min(p):+6.0f} 낙폭{dd:+8,.0f}" + (f" 다시뽑기90%[{b[0]:+,.0f},{b[1]:+,.0f}]" if b else ""), flush=True)


ALL = []
for s, rows, sig in (seen_iter() if which == "seen" else unseen_iter()):
    for j, e in sig:
        if which != "seen" and grp(s, int(rows[j][0])) == "만들 때 쓴 시기·종목":
            continue
        E, ctx = entries_of(rows, j, e)
        if E is not None:
            ALL.append((s, int(rows[j][0]), e, E, ctx))
nsig = len(ALL)
print(f"#### {which} · 1번 SHORT 신호 {nsig}")

print("\n## A 진입 시점 (청산 = 지금 X0 · 증거금 1,000)")
for arm in ("A0 바로", "A1 +7% 대기(지금)", "A2 3% 내려온 뒤", "A3 10% 내려온 뒤", "A4 지표 약세 뒤", "A5 3%+지표", "A6 지표 뒤 +7%"):
    v = []
    for s, j, e, E, (D, hi) in ALL:
        x = E.get(arm)
        if x:
            r = run(D, *x)
            v.append({"p": r["roi"] * M0 / 100, "T": x[0], "out": r["closed_ts"], "sym": s, "why": r["why"]})
    line(arm, v, nsig, show_boot=True)

for base in ("A1 +7% 대기(지금)", "A0 바로"):
    print(f"\n## B 진입 뒤 관리 (진입 = {base} · 증거금 1,000)")
    for nm, kw in EXITS.items():
        v = []
        for s, j, e, E, (D, hi) in ALL:
            x = E.get(base)
            if x:
                r = run(D, *x, **kw)
                v.append({"p": r["roi"] * M0 / 100, "T": x[0], "out": r["closed_ts"], "sym": s})
        line(nm, v, nsig)

for base in ("A1 +7% 대기(지금)", "A0 바로"):
    print(f"\n## C 손실 고정 (진입 = {base} · 청산 = 지금 · 손절 걸리면 ≈{RISK:,.0f} 잃도록 증거금, 상한 {MCAP:,.0f})")
    for nm in ("손절 30%(지금)", "손절 20%", "손절 15%", "신호 4H 고가 +2%"):
        v = []
        for s, j, e, E, (D, hi) in ALL:
            x = E.get(base)
            if not x:
                continue
            d = {"손절 30%(지금)": 0.30, "손절 20%": 0.20, "손절 15%": 0.15}.get(nm)
            if d is None:
                d = max(hi * 1.02 / x[1] - 1, 0.03)
            m = min(RISK / (2 * d), MCAP)
            r = run(D, *x, sl=d)
            v.append({"p": r["roi"] * m / 100, "T": x[0], "out": r["closed_ts"], "sym": s})
        line(nm, v, nsig)
