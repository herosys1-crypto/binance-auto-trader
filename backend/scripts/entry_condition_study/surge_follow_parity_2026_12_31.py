"""Fix 606 판정 모듈이 백테스트(shrink_stage)와 같은 거래를 내는지 대조 + 실시간 조건(본 칸 = 기간 제한 없음 · 비교 칸 = 4시간봉으로 다시 계산한 기간)으로 다시 센 성적. 주문 없음."""
import concurrent.futures as cf, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, "..", "..")]
import shrink_stage_study_2026_12_31 as T, pump_crash_extremes_study_2026_12_31 as E
from app.services import surge_follow as F


CELL = {"surge15": (-1, 3, 1, 23, 1), "srg_up1": (-1, 1, 1, 4, -1), "srg_up4": None, "srg_dn1": (1, 1, 1, 10, 1), "srg_dn2": (1, 2, 0, 11, 1), "srg_dn3": (1, 3, 0, 11, 1)}


def one(s):
    import last_peak_study_2026_12_31 as X
    v = E.PS.WIN.get(s, []) + E.C60.get(s, []); P = [np.load(p) for m in E.PS.months(v) if os.path.exists(p := os.path.join(E.M.C15, f"{s}-{m}.npy"))]
    if not P: return []
    r = np.concatenate(P); r = r[np.argsort(r[:, 0])]; t = r[:, 0].astype("i8"); cut = np.r_[0, np.where(np.diff(t) != F.M15)[0] + 1, len(t)]; kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []; j = E.SY.index(s); busy = [0] * 6
    for a, b in zip(cut, cut[1:]):
        if b - a < 1200: continue
        B = [{"t": int(x[0]), "o": x[1], "h": x[2], "l": x[3], "c": x[4], "qv": x[5] * x[4]} for x in r[a:b].tolist()]; k0 = next(k for k in range(16) if B[k]["t"] % F.H4 == 0); G = [B[k:k + 16] for k in range(k0, len(B) - 15, 16)]
        sp = F.hot_spans([{"t": g[0]["t"], "o": g[0]["o"], "h": max(x["h"] for x in g), "l": min(x["l"] for x in g), "c": g[-1]["c"], "qv": sum(x["qv"] for x in g)} for g in G]); op = {x["t"]: x["o"] for x in B}
        for q, (m, T1) in enumerate(F.TIERS.items()):
            for e in F.walk(B, None, busy[q], B[0]["t"], B[-195]["t"], op, None, T1, None if q == 0 else sp)["events"]:
                if e["kind"] == "close": fd = cum[np.searchsorted(kf, e["end"] // 3600000, "right")] - cum[np.searchsorted(kf, e["entry_t"] // 3600000 + 1)] if cum is not None else 0.; out.append((j, q, e["entry_t"] / 1000, e["end"] / 1000, F.net_pct(e["entry"], e["price"], fd, T1.side) / 100)); busy[q] = e["end"]
    return out


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(7) as ex: L = np.array([y for x in ex.map(one, T.SYM, chunksize=3) for y in x])
    A = np.load(os.path.join(E.Q.OUT, "shs_all.npy"))
    for q, m in enumerate(F.TIERS):
        M = L[L[:, 1] == q]; print("##", m, F.TIERS[m].name)
        for lab, B in (("모듈", M), ("백테스트", None)):
            if B is None:
                if CELL[m] is None: continue
                e, g, p, x, sg = CELL[m]; Z = A[(A[:, 1] == e) & (A[:, 2] == g) & (A[:, 3] >= p)]; B = T.pick(Z[np.argsort(Z[:, 4], kind="stable")], x, sg); k = {(int(y[0]), int(y[2])): y for y in M}; hit = [(y, k[int(y[0]), int(y[2])]) for y in B if (int(y[0]), int(y[2])) in k]; print("  같은 진입", len(hit), "그중 청산·수익 같음", sum(a[3] == b[3] and abs(a[4] - b[4]) < 1e-9 for a, b in hit))
            a, b = B[B[:, 2] < E.Y[3]], B[B[:, 2] >= E.Y[3]]; print("  ", lab, f"21~23 {a[:, 4].mean()*100:+.2f}%({len(a)}) 24~26 {b[:, 4].mean()*100:+.2f}%({len(b)}) 승률 {(b[:, 4] > 0).mean()*100:.0f}%")
