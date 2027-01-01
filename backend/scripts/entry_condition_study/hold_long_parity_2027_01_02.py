"""Fix 611 모듈 ↔ 과거 시험 대조. 급등 초입은 surge_start_nostop_attack 의 numpy 판정과 한 건씩, 따라 여는 둘은 fc_l3·fc_l4 거래로 다시 돌린다.
사다리 셋은 long_ladder_1x_study 와 한 순환씩.
알려진 차이(운영이 더 엄격): 진입 봉의 익절은 세지 않는다 · 빈 봉이 있으면 720봉이 다시 찰 때까지 신호를 내지 않는다."""
import os, sys, pickle
from pathlib import Path
import numpy as np
from concurrent.futures import ProcessPoolExecutor
H = Path(__file__).resolve(); sys.path[:0] = [str(H.parent), str(H.parents[2])]
import surge_start_nostop_attack_2027_01_02 as S
import long_ladder_1x_study_2027_01_02 as Z
from app.services import hold_long as F
P, J, T0, HR = S.P, S.J, S.T0, 3_600_000; OUT = os.environ["OUTDIR"]; SRC = pickle.load(open(OUT + "/win_trades.pkl", "rb"))[0]


def col(j): x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); ok = np.where(np.isfinite(x[:, 3]))[0]; return [dict(t=int(T0 + i) * HR, o=float(x[i, 0]), h=float(x[i, 1]), l=float(x[i, 2]), c=float(x[i, 3]), qv=float(x[i, 4])) for i in ok], x


def one(a):
    j, btc = a; bars, x = col(j); s = J["syms"][j]
    if len(bars) < 768 or j == S.C.BT: return []
    src = sorted(({"mode": m, "entry": float(x[b // 3600 - T0, 0]), "entry_t": int(b) * 1000} for m, y, b, _, _ in SRC if y == s), key=lambda e: e["entry_t"]); hot = []
    cs = np.array([b["c"] for b in bars]); i = np.arange(24, len(bars)); hot = set((i[cs[i] >= 1.29 * cs[i - 24]]).tolist()); ev = []
    orig = F.signal; F.signal = lambda run, k, _h={bars[q]["t"] for q in hot}: run[k]["t"] in _h and orig(run, k)      # 속도용 — 24시간 상승이 모자란 봉은 어차피 거짓
    try: ev = F.walk(bars, [], {}, src, bars[0]["t"], bars[-1]["t"], {b["t"]: b["o"] for b in bars}, btc)["events"]
    finally: F.signal = orig
    kf, rf = S.C.fund(s); out = []
    for e in ev:
        if e["kind"] == "close":
            if e["fills"]:
                fee = lambda t, z=e["end"] // HR: float(rf[slice(*np.searchsorted(kf, [t // HR + 1, z]))].sum()) if len(kf) else 0.   # noqa: E731
                out.append((e["mode"], j, e["entry_t"] // 1000, F.ladder_pct(e["fills"], e["price"], fee)[0], e["why"])); continue
            u, w = np.searchsorted(kf, [e["entry_t"] // HR + 1, e["end"] // HR]) if len(kf) else (0, 0); out.append((e["mode"], j, e["entry_t"] // 1000, F.net_pct(e["mode"], e["entry"], e["price"], float(rf[u:w].sum()) if len(kf) else 0.), e["why"]))
    return out


if __name__ == "__main__":
    b, _ = col(S.C.BT); btc = {}; run = np.array([x["c"] for x in b]); cs = np.r_[0, np.cumsum(run)]; tt = [x["t"] for x in b]
    btc = {tt[i]: bool(run[i] > (cs[i + 1] - cs[i - 479]) / 480) for i in range(479, len(b)) if tt[i] - tt[i - 479] == 479 * HR}
    q = F.btc_up(b[:900], b[899]["t"]); assert all(btc[t] == v for t, v in q.items() if t in btc) and len(q) == sum(t <= b[899]["t"] for t in btc)
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(one, [(j, btc) for j in range(len(J["syms"]))], chunksize=4) for y in x]
    N = np.load(OUT + "/nostop.npy"); N = N[N[:, 0] == S.NV.index("익절50")]; A = {(int(x[1]), int(x[2])): x[4] for x in N if x[2] >= 1609459200}; B = {(j, t): (v, w) for m, j, t, v, w in R if m == F.START and t >= 1609459200}
    same = [k for k in A if k in B]; near = sum(abs(A[k] - B[k][0]) < .02 for k in same); print("급등 초입: 과거", len(A), "모듈", len(B), "같은 진입", len(same), "손익까지 같음", near)
    for k in [k for k in same if abs(A[k] - B[k][0]) >= .02][:5]: print("   손익 다름", J["syms"][k[0]], k[1], round(A[k], 2), B[k])
    for nm, d in (("과거에만", set(A) - set(B)), ("모듈에만", set(B) - set(A))): print("  ", nm, len(d), [(J["syms"][a], str(np.datetime64(t, "s"))) for a, t in sorted(d)[:5]])
    KEEP = {"ss_l1l": (0, Z.G.index((-1, .2, .5, 720)), "사다리"), "fc_l3l": (1, Z.G.index((1, .1, .5, 720)), "사다리"), "fc_l4l": (2, Z.G.index((1, .1, .5, 720)), "사다리")}
    with ProcessPoolExecutor(6) as ex: Q = [y for x in ex.map(Z.job, range(len(J["syms"])), [list(KEEP.values())] * len(J["syms"]), chunksize=4) for y in x]
    for m, k in KEEP.items():
        a = {(r[3], int(r[4])): r[6] for r in Q if r[:3] == k and r[4] >= 1609459200}; b = {(r[1], r[2]): r[3] for r in R if r[0] == m and r[2] >= 1609459200}; c = a.keys() & b.keys(); far = [x for x in c if abs(a[x] - b[x]) > .5]
        print(m, "과거", len(a), "모듈", len(b), "같은 진입", len(c), "손익까지 같음(0.5 USDT)", len(c) - len(far), [(J["syms"][x[0]], x[1], round(a[x]), round(b[x])) for x in far[:3]])
    for m in F.LEGS:
        for nm, lo, hi in (("21~23", 1609459200, S.SP), ("24~26", S.SP, 1796083200)): v = np.array([r[3] for r in R if r[0] == m and lo <= r[2] < hi]); print(m, nm, len(v), f"평균 {v.mean():+,.2f}{' USDT' if isinstance(F.LEGS[m], F.Ladder) else '%'} 이김 {np.mean(v>0)*100:.0f}%")
