"""운영(그림자) 방식과 연구 방식 차이 재기: 연구는 BTC 로 거르기 전에 겹침을 막았고(걸러진 거래도 30일 자리를 차지), 운영은 BTC 약세 날 실제로 연 거래만 자리를 차지한다."""
from obv_macd_final_2026_12_15 import *
KEYS = {"bwk1": "(ob < oma) & (h4 < 0) & (since_lo(60) >= 18) & (since_lo(60) <= 42)", "bwk0": "(since_lo(60) >= 18) & (since_lo(60) <= 42)"}
def weak2(a):
    s, t, v, g = a; T, e = SB.env(t, v); T2, f = tfenv(t, v, 4); n = len(T)
    if n < 250: return s, []
    ns = {"__builtins__": {}}; e.update(ob=f["ob"], oma=f["oma"], h4=f["hist"]); base = np.nan_to_num(eval("(hi(h,120)/lo(l,180) >= 2) & (lo(l,60) < hi(h,120)*0.7) & (since_hi(120) >= 6) & (c <= lo(l,60)*1.10)", ns, e), nan=0).astype(bool); out = []
    for k, x in KEYS.items():
        C = base & np.nan_to_num(eval(x, ns, e), nan=0).astype(bool); free = -1
        for j in np.where(C & ~np.concatenate([[True], C[:-1]]))[0]:
            q = int((T[j] + 4 * H - t[0]) // H)
            if q <= free or q >= len(t) or g.get(int(t[q]) // DAY, 0) != -1: continue
            p, z = run(t, v, q, -1, .30, .30, None, 30); out.append((k, (int(t[q]), int(t[z]), s.split("#")[0], p))); free = z
    return s, out
if __name__ == "__main__":
    U = universe(); g = reg(U); R = {}
    with Pool(10) as p:
        for s, o in p.imap_unordered(weak2, [(s, t, v, g) for s, (t, v) in U.items()], 8):
            for k, w in o: R.setdefault(k, []).append(w)
    yr = lambda ms: D.fromtimestamp(ms / 1000, Z.utc).year
    for k, w in R.items():
        p = np.array([x[3] for x in w]); print(k, f"{len(w)}건 승 {np.mean(p > 0):.1%} 건당 {p.mean():+.2f}", {y: f"{np.mean([x[3] for x in w if yr(x[0]) == y]):+.2f}({sum(yr(x[0]) == y for x in w)})" for y in (2023, 2024, 2025, 2026)})
