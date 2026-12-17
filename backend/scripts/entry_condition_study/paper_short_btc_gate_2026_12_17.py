"""이어서: 장세를 「미리 알 수 있는 값」으로 — 진입 시점 BTC 가 이동평균 아래일 때만 SHORT 하면 이기나 (미래 참조 없음). 연구 전용 — 주문 없음.
같은 자료·청산(paper_short_regime_check_2026_12_17). 게이트(Claude가 정함): BTC 15분 종가 < SMA(7일=672봉) / < SMA(30일=2880봉) / 둘 다.
무작위 SHORT(같은 종목·같은 달 무작위 봉, 같은 손절폭) 도 같은 게이트로 나눠 본다 — 게이트 자체의 힘을 본다."""
import glob, os, random, json, numpy as np
from collections import defaultdict
import paper_short_regime_check_2026_12_17 as M
btc = M.load("BTCUSDT"); bt = np.array([b[0] for b in btc]); bc = np.array([b[4] for b in btc])
def sma(a, n):
    cs = np.cumsum(np.insert(a, 0, 0)); out = np.full(len(a), np.nan); out[n-1:] = (cs[n:] - cs[:-n]) / n; return out
s7, s30 = sma(bc, 672), sma(bc, 2880)
def gate(ms):
    k = int(np.searchsorted(bt, ms, side="right")) - 1
    if k < 0 or np.isnan(s30[k]): return None
    return (bc[k] < s7[k], bc[k] < s30[k])
rnd = random.Random(5); T = []
syms = sorted({os.path.basename(f).split("-15m-")[0] for f in glob.glob(os.path.join(M.HERE, "cache_15m_vision", "*.csv"))})
for s in syms:
    bars = M.load(s)
    if len(bars) < 4000: continue
    o, h, l, c = (np.array([b[k] for b in bars]) for k in (1, 2, 3, 4)); t = [b[0] for b in bars]
    for name, mod in M.RULES.items():
        cache = {}; p = mod.params_from(); last = -99
        for j in range(260, len(bars) - 2):
            if j - last < 8: continue
            ok, d = mod.evaluate(bars, j, "SHORT", p, cache)
            if not ok: continue
            slp = abs(float(d.get("stop") or 0) - c[j]) / c[j]
            if not (0.002 < slp < 0.08): continue
            last = j; g = gate(t[j]); k = rnd.randrange(300, len(c) - 100); gk = gate(t[k])
            if g: T.append((name, "규칙", g, M.sim(o, h, l, c, j, slp, 2 * slp), M.month(t[j])))
            if gk: T.append((name, "무작위", gk, M.sim(o, h, l, c, k, slp, 2 * slp), M.month(t[k])))
def st(v):
    if not v: return {"n": 0}
    p = [x[3] for x in v]; bs = sorted(float(np.mean([rnd.choice(p) for _ in p])) for _ in range(800))
    bym = defaultdict(list); [bym[x[4]].append(x[3]) for x in v]
    return {"n": len(p), "건당": round(float(np.mean(p)), 2), "90%": [round(bs[40], 2), round(bs[759], 2)], "플러스달": f"{sum(np.mean(q) > 0 for q in bym.values())}/{len(bym)}"}
out = {}
for name in M.RULES:
    for who in ("규칙", "무작위"):
        v = [x for x in T if x[0] == name and x[1] == who]
        row = {"게이트 없음": st(v), "BTC<7일선": st([x for x in v if x[2][0]]), "BTC<30일선": st([x for x in v if x[2][1]]),
               "둘 다 아래": st([x for x in v if x[2][0] and x[2][1]]), "둘 다 위(반대)": st([x for x in v if not x[2][0] and not x[2][1]])}
        out[f"{name}/{who}"] = row
        for g, s_ in row.items(): print(name, who, g, s_, flush=True)
json.dump(out, open(os.path.join(M.HERE, "paper_short_btc_gate_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
