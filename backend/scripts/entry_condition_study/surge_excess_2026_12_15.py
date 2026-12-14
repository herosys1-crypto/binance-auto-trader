"""「급등 뒤 조정」 상태에서 시장 몫(같은 날 아무 코인 40개 평균)을 뺀 뒤에도 해마다 같은 쪽으로 남는 조건이 있나 — 한 조건·두 조건. 2023~24 에서 고르고 2025~26 에서 확인."""
from surge_base_llm_study_2026_12_15 import *
import itertools
A, meta, XN = pickle.load(open(os.environ["TEMP"] + "/state.pkl", "rb")); U = ready(); ks = list(U); R = random.Random(4); BM = {}
def bench(day):
    if day not in BM:
        o = []
        for s in R.sample(ks, 160):
            t, w, _ = U[s]; i = int((day * DAY + 12 * H - t[0]) // H)
            if 720 <= i < len(t) - 24: o.append((run(t, w, i, 1, .15, .30, None, 30)[0], run(t, w, i, -1, .30, .30, None, 30)[0]))
            if len(o) >= 40: break
        BM[day] = np.mean(o, 0) if len(o) >= 10 else np.array([np.nan, np.nan])
    return BM[day]
B = np.array([bench(m[0] // DAY) for m in meta]); ok = np.isfinite(B[:, 0]); A, B = A[ok], B[ok]; meta = [m for m, k in zip(meta, ok) if k]
yr = np.array([D.fromtimestamp(m[0] / 1000, Z.utc).year for m in meta]); mon = np.array([m[0] // DAY // 30 for m in meta]); E = {"LONG": np.array([m[2] for m in meta]) - B[:, 0], "SHORT": np.array([m[4] for m in meta]) - B[:, 1]}
raw = {"LONG": np.array([m[2] for m in meta]), "SHORT": np.array([m[4] for m in meta])}; YS = (2023, 2024, 2025, 2026)
print("표본", len(A), "초과 평균", {k: [round(v[yr == y].mean(), 2) for y in YS] for k, v in E.items()})
G = np.stack([np.digitize(A[:, k], np.unique(np.quantile(A[:, k], [1 / 3, 2 / 3]))) for k in range(A.shape[1])], 1); cells = []
C1 = [((k, g),) for k in range(A.shape[1]) for g in range(3)]; C2 = [((a, i), (b, j)) for a, b in itertools.combinations(range(A.shape[1]), 2) for i in range(3) for j in range(3)]
for c in C1 + C2:
    m = np.all([G[:, k] == g for k, g in c], 0)
    if min((m & (yr == y)).sum() for y in YS) < 40: continue
    for s in E: cells.append((c, s, [E[s][m & (yr == y)].mean() for y in YS], raw[s][m].mean(), int(m.sum()), E[s][m & (yr <= 2024)].mean(), E[s][m & (yr >= 2025)].mean()))
nm = lambda c: " + ".join(f"{XN[k]}{['낮음','중간','높음'][g]}" for k, g in c); print("칸", len(cells))
good = [x for x in cells if min(x[2]) > 0]; print("네 해 모두 시장보다 나은 칸", len(good), "(우연이면 1/16 =", round(len(cells) / 16), ")")
for x in sorted(good, key=lambda x: -min(x[2]))[:12]: print(f"  {x[1]} {nm(x[0])}: 초과 {[round(float(a), 1) for a in x[2]]} 실제 건당 {x[3]:+.2f} n{x[4]}")
print("2023~24 상위 10칸 → 2025~26")
for s in E:
    for x in sorted([x for x in cells if x[1] == s], key=lambda x: -x[5])[:10]: print(f"  {s} {nm(x[0])}: {x[5]:+.1f} → {x[6]:+.1f}")
    a = np.array([(x[5], x[6]) for x in cells if x[1] == s]); print("  앞뒤 상관", round(np.corrcoef(a.T)[0, 1], 2))
