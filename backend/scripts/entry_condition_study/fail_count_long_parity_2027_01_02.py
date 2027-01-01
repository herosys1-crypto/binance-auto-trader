"""Fix 610 판정 모듈(services/fail_count_long.py)이 과거 시험(two_fail_long_attack · nth_entry_study)과 같은 거래를 내는지 한 건씩 대조. 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE]
import third_entry_study_2027_01_01 as M
sys.path.append(os.path.join(HERE, "..", ".."))
from app.services import fail_count_long as F
P, J, T0 = M.P, M.J, M.T0


def one(j):
    A = {}
    for y in M.job(j):
        if y[0] == -1 and y[1] == 1 and y[2] == 1:
            A["fc_s", int(y[5])] = y[6]
            if y[7] < 0 and y[3] in (2, 3): A["fc_l3" if y[3] == 2 else "fc_l4", int(y[5])] = y[15 + (5 if y[3] == 2 else 4)]      # 키 = 그 탐색의 진입 시각
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 480: return A, {}, 0
    a0 = int(f[0] + (-T0 % 4 - f[0]) % 4); x = x[a0:f[-1] + 1]; n = len(x) // 4 * 4; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c)
    if not n or bad[0]: return A, {}, 0
    c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q)
    B = [{"t": (T0 + a0 + i) * F.H1, "o": a, "h": max(a, b, d), "l": min(a, e, d), "c": d, "qv": w} for i, (a, b, e, d, w) in enumerate(zip(*(z.tolist() for z in (o, h, l, c, q))))]
    kf, rf = M.fund(J["syms"][j]); R = {}; by = {}
    for e in F.walk(B, [], [], 0, B[-1]["t"], {b["t"]: b["o"] for b in B}, True)["events"]:
        if e["kind"] == "close":
            a, z = np.searchsorted(kf, [e["entry_t"] // F.H1 + 1, e["end"] // F.H1]) if len(kf) else (0, 0); v = F.net_pct(e["mode"], e["entry"], e["price"], float(rf[a:z].sum()) if len(kf) else 0.)
            if e["mode"] == "fc_s": by[e["end"]] = e["entry_t"] // 1000; R["fc_s", e["entry_t"] // 1000] = v
            else: R[e["mode"], e["entry_t"]] = v
    R = {(k if k[0] == "fc_s" else (k[0], by[k[1]])): v for k, v in R.items()}; last = (T0 + a0 + n) * 3600 - 600 * 3600
    return {k: v for k, v in A.items() if k[1] < last and np.isfinite(v)}, {k: v for k, v in R.items() if k[1] < last}, int(bad.sum())


if __name__ == "__main__":
    n = m = same = 0; D = []; R = []
    with ProcessPoolExecutor(6) as ex:
        for j, (A, B, bad) in enumerate(ex.map(one, range(len(J["syms"])), chunksize=4)):
            k = [z for z in A if z in B and abs(A[z] - B[z]) < 1e-7]; n += len(A); m += len(B); same += len(k); R += [(*z, v) for z, v in B.items()]
            if len(k) < max(len(A), len(B)): D.append((J["syms"][j], bad, len(A), len(B), len(k)))
    print("시험 거래", n, "모듈 거래", m, "똑같음", same, "다른 종목", len(D), "그중 빈 봉이 없는 종목", sum(d[1] == 0 for d in D)); print(D[:12])
    for mo in F.LEGS:
        for nm, a, b in (("21~23", 1609459200, 1704067200), ("24~26", 1704067200, 1796083200)):
            r = np.array([z[2] for z in R if z[0] == mo and a <= z[1] < b]); print(mo, nm, len(r), f"평균 {r.mean():+.2f}% 이김 {(r > 0).mean() * 100:.0f}%")
