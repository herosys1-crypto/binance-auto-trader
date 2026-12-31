"""Fix 607 판정 모듈(services/tier_flip.py)이 백테스트(tier_flip_long_study)와 같은 거래를 내는지 한 건씩 대조. 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, "..", "..")]
import tier_flip_long_study_2027_01_01 as V
from app.services import tier_flip as F
CI = V.CFG.index((1, .15, "익절100", 0)); GO = {0: "tf_s1", 1: "tf_s2", 2: "tf_s3", 4: "tf_l1"}


def one(j):
    A = [(GO[g], b, e, round(px, 12), round(r, 9)) for _, _, L in V.sym(j, CI) for g, b, e, px, r in L]
    x = np.asarray(np.load(V.P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 800: return [], [], 0
    a0 = f[0] // 4 * 4; x = x[a0:f[-1] + 1]; o, h, l, c, q = x.T; n = len(c); bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q)
    k0 = int(np.argmax(np.isfinite(c))); T = (V.T0 + a0 + np.arange(n)) * F.H1
    B = [{"t": int(t), "o": a, "h": max(a, b, d), "l": min(a, e, d), "c": d, "qv": w} for t, a, b, e, d, w in zip(T[k0:].tolist(), o[k0:].tolist(), h[k0:].tolist(), l[k0:].tolist(), c[k0:].tolist(), q[k0:].tolist())]
    kf, rf = V.fund(V.J["syms"][j]); E = F.walk(B, [], 0, B[-1]["t"], {b["t"]: b["o"] for b in B}, True)["events"]; M = []
    for e in E:
        if e["kind"] == "close":
            a, z = np.searchsorted(kf, [e["entry_t"] // F.H1 + 1, e["end"] // F.H1]) if len(kf) else (0, 0); M.append((e["mode"], e["entry_t"] // 1000, e["end"] // 1000 - 3600, round(e["entry"], 12), round(F.net_pct(e["mode"], e["entry"], e["price"], float(rf[a:z].sum()) if len(kf) else 0.) / 100, 9)))
    return A, M, int(k0)


if __name__ == "__main__":
    n = same = 0; D = []; AL = []
    with ProcessPoolExecutor(6) as ex:
        for j, (A, M, bad) in enumerate(ex.map(one, range(len(V.J["syms"])), chunksize=8)):
            n += len(A); same += len(set(A) & set(M)); d = sorted(set(A) ^ set(M), key=lambda z: z[1])
            AL += [(j, *z) for z in M]
            if d: D.append((V.J["syms"][j], bad, len(A), len(M), len(d), d[0]))
    print("백테스트 거래", n, "똑같음", same, "다른 종목", len(D)); [print(x) for x in D if x[1] == 0]
    print("앞 빈칸이 있는 다른 종목", sum(x[1] > 0 for x in D), "/ 빈칸 없는데 다른 종목", sum(x[1] == 0 for x in D))
    C = {}; k = -1                                                            # 순환 = tf_s1 부터 다음 tf_s1 앞까지
    for z in AL:
        k += z[1] == "tf_s1"; C.setdefault(k, []).append(z)
    for nm, a, b in (("21~23", 1609459200, 1704067200), ("24~26", 1704067200, 1796083200 - 14 * 86400)):
        W = [v for v in C.values() if a <= v[0][2] < b]; r = np.array([sum(z[5] for z in v) * 100 for v in W]); u, i = np.unique([v[0][0] for v in W], return_inverse=True); g = np.bincount(i, r); w, i2 = np.unique([v[0][2] // 604800 for v in W], return_inverse=True); A2, N2 = np.bincount(i2, r), np.bincount(i2); ix = np.random.default_rng(1).integers(0, len(w), (3000, len(w)))
        print(nm, "순환", len(r), f"평균 {r.mean():+.2f} 하한 {np.quantile(A2[ix].sum(1) / N2[ix].sum(1), .1):+.2f} 5종목 빼면 {r[~np.isin(i, np.argsort(g)[-5:])].mean():+.2f} 이김 {(r > 0).mean()*100:.0f}%", {m: f"{np.mean([z[5] for v in W for z in v if z[1] == m])*100:+.1f}%({sum(z[1] == m for v in W for z in v)})" for m in F.LEGS})
