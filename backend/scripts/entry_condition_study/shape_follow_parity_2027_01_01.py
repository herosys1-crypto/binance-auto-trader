"""Fix 609 판정 모듈(services/shape_follow.py)이 과거 시험(chart_shapes_attack 의 「기준」 칸)과 같은 거래를 내는지 한 건씩 대조. 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE]
import chart_shapes_attack_2027_01_01 as V
sys.path.append(os.path.join(HERE, "..", ".."))
from app.services import shape_follow as F
P, J, T0 = V.P, V.J, V.T0
MODE = {1: "cs_sup", 2: "cs_tri"}


def one(j):
    A = {(MODE[r[0]], int(r[3])): r[4] for r in V.job(j) if r[0] in MODE and r[1] == 0}
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]; off = -T0 % 24
    if len(f) < 24 * 62: return A, {}, 0
    a0 = int(max(0, -(-(f[0] - off) // 24) * 24 + off)); x = x[a0:f[-1] + 1]; n = len(x) // 24 * 24; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c)
    if not n or bad[0]: return A, {}, 0
    c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q)
    B = [{"t": (T0 + a0 + i) * F.H1, "o": a, "h": max(a, b, d), "l": min(a, e, d), "c": d, "qv": w} for i, (a, b, e, d, w) in enumerate(zip(o.tolist(), h.tolist(), l.tolist(), c.tolist(), q.tolist()))]
    kf, rf = V.fund(J["syms"][j]); M = {}
    for e in F.walk(B, {}, 0, B[-1]["t"], {b["t"]: b["o"] for b in B}, (T0 + a0 + 1) * F.H1)["events"]:       # 시험은 61일째 첫 봉을 건너뛴다
        if e["kind"] == "close":
            a, z = np.searchsorted(kf, [e["entry_t"] // F.H1 + 1, e["end"] // F.H1]) if len(kf) else (0, 0); M[e["mode"], e["entry_t"] // 1000] = F.net_pct(e["entry"], e["price"], float(rf[a:z].sum()) if len(kf) else 0.) / 100
    last = (T0 + a0 + n) * 3600 - 96 * 3600
    return {k: v for k, v in A.items() if k[1] < last}, {k: v for k, v in M.items() if k[1] < last}, int(bad.sum())


if __name__ == "__main__":
    n = m = same = 0; D = []; R = []
    with ProcessPoolExecutor(6) as ex:
        for j, (A, M, bad) in enumerate(ex.map(one, range(len(J["syms"])), chunksize=4)):
            k = [z for z in A if z in M and abs(A[z] - M[z]) < 1e-9]; n += len(A); m += len(M); same += len(k); R += [(*z, v) for z, v in M.items()]
            if len(k) < max(len(A), len(M)): D.append((J["syms"][j], bad, len(A), len(M), len(k)))
    print("시험 거래", n, "모듈 거래", m, "똑같음", same, "다른 종목", len(D), "그중 빈 봉이 없는 종목", sum(d[1] == 0 for d in D)); print(D[:12])
    for mo in F.RULES:
        for nm, a, b in (("21~23", 1609459200, 1704067200), ("24~26", 1704067200, 1796083200)):
            r = np.array([z[2] for z in R if z[0] == mo and a <= z[1] < b]) * 100; print(mo, nm, len(r), f"평균 {r.mean():+.2f}% 이김 {(r > 0).mean() * 100:.0f}%")
