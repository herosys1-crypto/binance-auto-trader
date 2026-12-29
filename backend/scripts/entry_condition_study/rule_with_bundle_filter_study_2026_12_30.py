"""진입에 실력이 없는 규칙들을 「묶음이 고른 종목·방향」으로 거르면 고쳐지나 (2026-12-30 사장님 「문제가 있으면 문제를 해결하는 방향으로 개선해줘」)

사전등록(붙여 보기 전 고정 · Claude가 정함)
 진입 = 운영 가상매매(마감) 2026-09-01~12-28 의 규칙 37개, UTC 02시 이후 진입(그날 묶음 비중은 UTC 0시 시가까지의 자료로 정해진다). 수익 = 지금 청산(live) 의 비용 뺀 roi_net %.
 묶음 비중 = 운영 코드(bundle_logics)를 실제 바이낸스 자료로 날마다 다시 계산. 일치 = 그날 그 종목 비중의 부호가 진입 방향과 같음.
 비교 = 같은 날·같은 방향 무작위 진입(baseline).
 구간 = 9~11월(묶음을 만들 때 이미 본 시기 — 참고) · 12월(안 본 시기 — 판정).
 고쳐짐 = 12월에 ① 일치 진입 건당 평균 > 0 ② 같은 날 무작위 대비 차이의 90% 하한(날 다시뽑기 2,000회) > 0, 그리고 9~11월에도 두 값이 양수.
 규칙이 보태는 몫 = 일치 진입 − 「무작위인데 일치한 진입」. 0 이하이면 규칙은 필요 없고 묶음만 쓰면 된다.
 보는 칸은 LONG·SHORT·합 셋뿐(규칙별 표는 참고, 판정에 안 씀).  실행: 비중 npz · 진입 표(day|symbol|side|group|n|win|sum)"""
import sys
from collections import defaultdict
import numpy as np
z = np.load(sys.argv[1], allow_pickle=True); W, days, syms = z["W"], [str(d) for d in z["days"]], {s: j for j, s in enumerate(z["syms"])}; dx = {d: i for i, d in enumerate(days)}
A = defaultdict(lambda: np.zeros(3)); miss = np.zeros(2)
for l in open(sys.argv[2], encoding="utf-8"):
    p = l.rstrip("\n").split("|")
    if len(p) != 7 or p[0] not in dx: continue
    d, s, side, g = p[:4]; v = np.array([float(x) for x in p[4:]]); miss += (v[0] * (s not in syms), v[0])
    w = W[dx[d], syms[s]] if s in syms else 0.0; sg = 1 if side == "LONG" else -1; a = "일치" if w * sg > 0 else "반대" if w * sg < 0 else "없음"
    for sd in (side, "합"): A[(d, sd, g, a, side)] += v; A[(d, sd, g, "전부", side)] += v
print("묶음 목록에 없는 종목 몫", round(miss[0] / miss[1], 3)); rng = np.random.default_rng(5)


def cell(ds, sd, g, a, ref):
    """날마다 (건수, 합, 기준 건당 × 건수) — 기준은 같은 날·같은 방향."""
    R = []
    for d in ds:
        n = s = b = w = 0
        for side in ("LONG", "SHORT"):
            v, q = A.get((d, sd, g, a, side)), A.get((d, sd, *ref, side))
            if v is not None and q is not None and q[0]: n += v[0]; w += v[1]; s += v[2]; b += v[0] * q[2] / q[0]
        if n: R.append((n, s, b, w))
    return np.array(R) if R else np.zeros((1, 4))


def show(tag, ds, sd, g, a, ref):
    M = cell(ds, sd, g, a, ref); t = M.sum(0); n = max(t[0], 1); i = rng.integers(0, len(M), (2000, len(M))); q = M[i].sum(1); nn = np.maximum(q[:, 0], 1); lo = np.quantile((q[:, 1] - q[:, 2]) / nn, .05); la = np.quantile(q[:, 1] / nn, .05)
    print(f"| {tag} | {sd} | {g} {a} | {t[0]:.0f}건·{len(M)}일 | 승 {t[3] / n * 100:.0f}% | 건당 {t[1] / n:+.2f} (하한 {la:+.2f}) | 기준 대비 {(t[1] - t[2]) / n:+.2f} (하한 {lo:+.2f}) |"); return t[1] / n, (t[1] - t[2]) / n, lo


P = [("9~11월", [d for d in days if "2026-09-01" <= d <= "2026-11-30"]), ("12월", [d for d in days if "2026-12-01" <= d <= "2026-12-28"])]; res = {}
for tag, ds in P:
    for sd in ("합", "LONG", "SHORT"):
        for a in ("전부", "일치", "없음", "반대"): res[(tag, sd, a)] = show(tag, ds, sd, "규칙", a, ("무작위", "전부"))
        show(tag, ds, sd, "무작위", "일치", ("무작위", "전부")); res[(tag, sd, "보탬")] = show(tag + " 규칙이 보태는 몫", ds, sd, "규칙", "일치", ("무작위", "일치"))
for sd in ("합", "LONG", "SHORT"):
    a, b = res[("12월", sd, "일치")], res[("9~11월", sd, "일치")]; print(sd, "고쳐짐" if a[0] > 0 and a[2] > 0 and b[0] > 0 and b[1] > 0 else "안 됨")
