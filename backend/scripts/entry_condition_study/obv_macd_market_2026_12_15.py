"""① 비트코인(또는 시장 전체)의 일봉 OBV·MACD 방향이 알트 LONG/SHORT 를 가르나 — 매일 전 종목 평균, 국면(연속 구간) 단위 다시뽑기 ② 급등 뒤 저점 부근에서 OBV 가 먼저 무너진 SHORT."""
from obv_macd_stage_2026_12_15 import *
import surge_base_llm_study_2026_12_15 as SB
EX = {"L15/30": (1, .15, .30, 30), "L15/60": (1, .15, .60, 60), "S15/15": (-1, .15, .15, 20), "S30/30": (-1, .30, .30, 30)}
def day(a):
    s, t, v = a; o = []
    i0 = int(np.argmax(t % DAY == 0))
    for q in range(i0 + 24 * 65, len(t) - 24, 24): o.append((int(t[q]) // DAY, *[run(t, v, q, g, sl, tp, None, d)[0] for g, sl, tp, d in EX.values()]))
    T, e = tfenv(t, v, 24); f = np.where(ev("(ob > oma) & (hist > 0)", e), 1, np.where(ev("(ob < oma) & (hist < 0)", e), -1, 0)); return o, [(int(a) // DAY + 1, int(b)) for a, b in zip(T[30:], f[30:])]
BR = {"OBV+MACD": ("(ob > oma) & (hist > 0)", "(ob < oma) & (hist < 0)"), "OBV만": ("ob > oma", "ob < oma"), "MACD만": ("hist > 0", "hist < 0"), "OBV+MACD선": ("(ob > oma) & (mac > 0)", "(ob < oma) & (mac < 0)"), "가격 20일선만(비교)": ("c > mb_", "c < mb_")}
def episodes(days, X, col):
    """연속 국면 하나 = 표본 하나(하루씩 겹치는 걸 막음) → 부트 5·95%"""
    E, last = [], -9
    for d in days:
        if d not in X: continue
        if d != last + 1: E.append([])
        E[-1].append(X[d][col]); last = d
    R = random.Random(1); b = sorted(np.mean(np.concatenate([E[R.randrange(len(E))] for _ in E])) for _ in range(1000)) if E else [0] * 1000; return len(E), b[50], b[949]
def weak(a):
    s, t, v = a; T, e = SB.env(t, v); T2, f = tfenv(t, v, 4); n = len(T)
    if n < 250: return s, []
    ns = {"__builtins__": {}}; e.update(ob=f["ob"], oma=f["oma"], op=f["op"], mac=f["mac"], h4=f["hist"]); base = np.nan_to_num(eval("(hi(h,120)/lo(l,180) >= 2) & (lo(l,60) < hi(h,120)*0.7) & (since_hi(120) >= 6) & (c <= lo(l,60)*1.10)", ns, e), nan=0).astype(bool); out = []
    for k, x in WK.items():
        C = base & np.nan_to_num(eval(x, ns, e), nan=0).astype(bool); free = -1
        for j in np.where(C & ~np.concatenate([[True], C[:-1]]))[0]:
            q = int((T[j] + 4 * H - t[0]) // H)
            if q <= free or q >= len(t): continue
            p, z = run(t, v, q, -1, .30, .30, None, 30); out.append((k, (int(t[q]), int(t[z]), s.split("#")[0], p, 720, q))); free = z
    return s, out
WK = {"바탕(급등·조정·저점 10%안)": "c == c", "+OBV<평균": "ob < oma", "+OBV<평균·MACD히스토<0": "(ob < oma) & (h4 < 0)", "+OBV 10일 신저점(가격은 아직)": "(ob <= lo(ob,60)) & (c > lo(c,60))", "+OBV 신저점·히스토<0": "(ob <= lo(ob,60)) & (c > lo(c,60)) & (h4 < 0)", "+OBV 하위20%·MACD선<0": "(op <= .2) & (mac < 0)", "+OBV 하위20%·MACD선<0·저점 3~7일": "(op <= .2) & (mac < 0) & (since_lo(60) >= 18) & (since_lo(60) <= 42)", "+OBV 50%↑(버팀)": "op >= .5", "+OBV<평균·히스토<0·저점 3~7일": "(ob < oma) & (h4 < 0) & (since_lo(60) >= 18) & (since_lo(60) <= 42)", "저점 3~7일만": "(since_lo(60) >= 18) & (since_lo(60) <= 42)"}
if __name__ == "__main__":
    U = universe(); jobs = [(s, t, v) for s, (t, v) in U.items()]; acc, br = {}, {}
    with Pool(10) as p:
        for o, f in p.imap_unordered(day, jobs, 8):
            for d, *x in o: acc.setdefault(d, []).append(x)
            for d, b in f: br.setdefault(d, []).append(b)
        W_ = {}
        for s, o in p.imap_unordered(weak, jobs, 8):
            for k, w in o: W_.setdefault(k, []).append(w)
    X = {d: np.mean(a, 0) for d, a in acc.items() if len(a) >= 30}; yr = lambda d: D.fromtimestamp(d * 86400, Z.utc).year; pickle.dump((X, br), open(os.environ["TEMP"] + "/mktX.pkl", "wb")); nm = list(EX)
    t, v = U["BTCUSDT"]; T, e = tfenv(t, v, 24); e["mb_"] = sma(e["c"], 20); dd = T // DAY + 1
    def rep1(tag, S):
        S = sorted(d for d in S if d in X)
        for i, n in enumerate(nm):
            if (tag.endswith("강세") and n[0] == "S") or (tag.endswith("약세") and n[0] == "L"): continue
            k, a, b = episodes(S, X, i); print(f"  {tag} {n}: {len(S)}일·국면{k} 건당{np.mean([X[d][i] for d in S]):+.2f} ({fm([np.mean([X[d][i] for d in S if yr(d) == y]) for y in (2023, 2024, 2025, 2026)])}) 90%[{a:+.1f},{b:+.1f}]", flush=True)
    print("## 아무 날"); rep1("전체", list(X))
    for k, (u, w) in BR.items(): rep1(f"BTC {k} 강세", dd[ev(u, e)].tolist()); rep1(f"BTC {k} 약세", dd[ev(w, e)].tolist())
    for th in (.5, .6, .7):
        s = {d: (np.mean(np.array(b) == 1), np.mean(np.array(b) == -1)) for d, b in br.items() if len(b) >= 30}; rep1(f"코인 OBV·MACD 강세 비율>{th} 강세", [d for d, b in s.items() if b[0] > th]); rep1(f"약세 비율>{th} 약세", [d for d, b in s.items() if b[1] > th])
    print("\n## 급등 뒤 저점 부근 SHORT + OBV·MACD"); XT2["S"]["손30/익30"] = (.30, .30, 30)
    for k in WK: rep(U, ("S", k, "", "손30/익30"), sorted(W_[k]))
