"""급등 정점 SHORT — 「내려온 것을 확인하고 진입」 흔들어 보기 (2026-12-14). 연구 전용 · 주문 없음.
규칙: 지금 진입 조건이 맞은 뒤 W시간 안에 1시간봉 종가가 그 가격 × (1−g) 이하로 처음 마감하면 다음 봉 시가에 SHORT. 손절 +s%(원금 2s%) · 실주문 익절 엔진.
cancel: 그 전에 +25% 를 먼저 가면(지금 로직이라면 손절) 버린다 / keep: 그 뒤라도 내려오면 들어간다."""
import collections, datetime as D, json, os, random
from dataclasses import replace
import pump_after_stop_entry_study_2026_12_14 as X
from pump_after_stop_entry_study_2026_12_14 import A, M, PF, H, S
DATA = {"old": X.load("cache_1h_old"), "new": X.load("cache_1h_all")}; P0 = PF.Params()
IX = {p: {s: {r[0]: k for k, r in enumerate(v)} for s, v in d.items()} for p, d in DATA.items()}
BARS = {p: {s: PF.indicators(M.agg(v, 4, 0)) for s, v in d.items()} for p, d in DATA.items()}


def sigs(p, prior=False):
    return [(per, s, en) for per, d in DATA.items() for s in d for b in [BARS[per][s]] for en in A.entries(s, b, [PF.is_peak_signal(b, i, p) for i in range(len(b))], p, prior)
            if en["side"] == "SHORT" and en["T"] in IX[per][s]]


def trades(sg, g, W=120, s=.25, keep=True, ref=None):
    out = []
    for per, sym, en in sg:
        rows = DATA[per][sym]; j = IX[per][sym][en["T"]]; e = en["e"]
        if g is None: q = j
        else:
            q = None
            for k in range(j, min(len(rows) - 1, j + W)):
                if not keep and rows[k][2] >= e * 1.25: break
                if rows[k][4] <= e * (1 - g): q = k + 1; break
            if q is None: continue
        px = rows[q][1]; r = S.sim(rows, q, {"side": "SHORT", "e": px, "sl": px * (1 + s)}, "now")
        out.append({"per": per, "sym": sym, "T": rows[q][0], "sig": en["T"], "p2": r["pnl"], "out": r["out"], "why": r["why"], "e": px})
    return out


if __name__ == "__main__":
    base = sigs(P0); hx = sigs(replace(P0, rise48=1.5, rsi=75.0))
    for nm, sg in (("4h", base), ("4hx", hx)):
        print(f"\n## {nm} 신호 {len(sg)}"); print("바로        ", X.st(trades(sg, None)))
        for g in (.02, .03, .05, .08, .10, .12, .15, .20): print(f"-{g*100:4.0f}% keep ", X.st(trades(sg, g)))
        for g in (.05, .08, .10): print(f"-{g*100:4.0f}% cancel", X.st(trades(sg, g, keep=False)))
    print("\n## 4h 창·손절 폭")
    for g in (.05, .08, .10):
        for W in (24, 48, 120, 240): print(f"-{g*100:.0f}% {W}h ", X.st(trades(base, g, W)))
        for s in (.10, .15, .20, .30): print(f"-{g*100:.0f}% 손절{s*100:.0f}%", X.st(trades(base, g, s=s)))
    print("\n## 분기별"); 
    for nm, g in (("바로", None), ("-5%", .05), ("-8%", .08), ("-10%", .10)):
        q = collections.defaultdict(list)
        for x in trades(base, g): d = D.datetime.utcfromtimestamp(x["T"] / 1000); q[f"{d.year%100}Q{(d.month-1)//3+1}"].append(x["p2"])
        print(nm, " ".join(f"{k}:{len(v)}건{sum(v):+.0f}" for k, v in sorted(q.items())))
    # 같은 신호끼리 짝 비교
    b0 = {(x["sym"], x["sig"]): x["p2"] for x in trades(base, None)}
    for g in (.05, .08, .10):
        t = {(x["sym"], x["sig"]): x["p2"] for x in trades(base, g)}; d = [t.get(k, 0) - v for k, v in b0.items()]; r = random.Random(3); bs = sorted(sum(r.choice(d) for _ in d) for _ in range(4000))
        L = [k for k, v in b0.items() if v < -150]; W = [k for k, v in b0.items() if v > 0]
        print(f"-{g*100:.0f}% 신호당 차이 합 {sum(d):+.0f} 부트 5~95% {bs[200]:+.0f}~{bs[3800]:+.0f} | 손절 {len(L)}건: 안 들어감 {sum(k not in t for k in L)} 이익전환 {sum(t.get(k,-1)>0 for k in L)} 또 손실 {sum(t.get(k,1)<=0 for k in L)} | 익절 {len(W)}건: 놓침 {sum(k not in t for k in W)} 손실로 {sum(t.get(k,1)<=0 for k in W)}")
    # 대조: 급등 신호 시각만 무작위로 옮긴(같은 종목) 뒤 같은 규칙
    r = random.Random(11); rnd = []
    for per, sym, en in base * 5:
        rows = DATA[per][sym]; k = r.randrange(200, len(rows) - 300) if len(rows) > 520 else None
        if k: rnd.append((per, sym, {"T": rows[k][0], "e": rows[k - 1][4], "side": "SHORT"}))
    for g in (.05, .10): print(f"대조(같은 종목 무작위 시각) -{g*100:.0f}%", X.st(trades(rnd, g)))
