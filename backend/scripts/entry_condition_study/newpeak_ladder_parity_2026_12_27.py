"""Fix 598 운영 판정(app/services/newpeak_ladder.py) ↔ 연구(newpeak_ladder_wide 고른 칸) 순환 1건씩 대조. 펀딩은 둘 다 0. 주문 없음."""
import concurrent.futures as cf, json, os, sys
import numpy as np
D = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [D, os.path.dirname(os.path.dirname(D))]
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W
from app.services import newpeak_ladder as L


def one(a):
    j, s, t0 = a; Z = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(Z) // 4 * 4; o, h, l, c, v = np.array(Z[:n, j], "f8").T; fin = np.isfinite(c); out = [0, 0, 0, 0.0, []]
    if s in P.NON or fin.sum() < 200:
        return out
    g4 = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1); m = n // 4; B = {"ok": ok, "h": np.where(ok, g4(h).max(1), -1), "l": np.where(ok, g4(l).min(1), 1e18), "c": g4(c)[:, 3], "o": g4(o)[:, 0], "q": np.nan_to_num(g4(v)).sum(1)}
    rev = np.zeros(m, bool); rev[1:] = ok[1:] & ok[:-1] & (B["c"][1:] < B["o"][1:]) & (B["c"][1:] < B["c"][:-1]); B["rev"] = rev; free = -1
    b4 = [{"t": (k * 4 + t0) * L.H1, "o": B["o"][k], "h": B["h"][k], "l": B["l"][k], "c": B["c"][k], "qv": B["q"][k]} for k in range(m)]
    for k in np.flatnonzero(rev):
        study = False
        if k >= 48 and ok[k - 42:k + 1].all():
            top = B["h"][k - 2:k + 1].max(); pk = k - 2 + int(B["h"][k - 2:k + 1].argmax()); study = bool(top >= B["h"][k - 42:k + 1].max() and B["q"][k - 5:k + 1].sum() >= 1e7 and top / B["l"][pk - 6:pk + 1].min() - 1 >= .2)
        if k < 48:
            continue
        live = L.first_signal(b4[k - 42:k + 1], b4[k]["t"]); out[0] += study; out[1] += study != (live is not None)
        if not study or k <= free or k * 4 + 4 >= n or live is None:
            continue
        z = W.cycle(o, h, l, c, np.zeros(n), B, k, "회복", .25, 0, P.LAD); free = z[6]; i0, i1 = k * 4, min(n, z[1] + 80)
        bars = [{"t": (i + t0) * L.H1, "o": o[i], "h": h[i], "l": l[i], "c": c[i], "qv": v[i]} for i in range(i0, i1) if np.isfinite(c[i])]
        r = L.replay(live["entry_t"], live["ref"], bars, upto=(i1 + t0) * L.H1); usd = sum(L.STAGES[g["stage"] - 1] * L.leg_pct(g["entry"], g["exit"]) / 100 for g in r["legs"] if g["closed"]); done = z[1] < n - 1
        if done:
            out[2] += 1; d = abs(usd - z[2]); out[3] = max(out[3], d)
            if d > 0.05 or len(r["legs"]) != z[4] or not r["over"]:
                out[4].append((s, str(np.datetime64(int(k * 4 + t0), "h")), round(usd, 2), round(z[2], 2), len(r["legs"]), z[4], r["over_why"]))
    return out


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); T = [0, 0, 0, 0.0, []]
    with cf.ProcessPoolExecutor(7) as ex:
        for r in ex.map(one, [(j, s, J["t0"]) for j, s in enumerate(J["syms"])], chunksize=4):
            T = [T[0] + r[0], T[1] + r[1], T[2] + r[2], max(T[3], r[3]), T[4] + r[4]]
    print("신호", T[0], "신호 불일치", T[1], "| 끝난 순환", T[2], "최대 손익 차이", round(T[3], 6), "| 다른 순환", len(T[4])); print(*T[4][:12], sep="\n")
