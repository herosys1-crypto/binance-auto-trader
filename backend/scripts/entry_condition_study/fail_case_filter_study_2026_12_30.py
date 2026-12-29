"""실패한 진입을 유형으로 나누고, 진입 때 아는 차트 상태로 실패를 미리 걸러 성공으로 바꿀 수 있나 (2026-12-30 사장님 「실패하는 경우를 정리해서 성공으로 개선해줘」)

사전등록(특징과 수익을 붙여 보기 전 고정 · Claude가 정함)
 자료 = 운영 가상매매(마감, id 8분의 1 표본) 규칙+무작위, 지금 청산(live) 의 비용 뺀 수익. 특징 = 진입 순간 snapshot 의 숫자 16개 + 일봉 추세 방향. 방향(LONG/SHORT)마다 따로.
 배우기 = 2026-09-15~11-27 · 판정 = 12-01~12-28(48시간 보유가 겹치지 않게 사이를 비운다).
 목표값 = 수익 − 같은 날·같은 방향 무작위 평균(시장이 오르내린 몫을 뺀다), ±40 으로 자름.
 거르기 A(한 특징) = 배우기에서 5등분한 칸 중 목표값 평균이 가장 나쁜 특징 3개의 가장 나쁜 칸을 뺀다.
 거르기 B(여러 특징) = 순위로 바꾼 특징과 그 제곱의 릿지 회귀(벌점 = 표본 수의 10%), 배우기 점수 상위 20% 문턱을 판정에 그대로 쓴다.
 성공으로 바뀜 = 판정에서 규칙 진입 중 남긴 것이 ① 건당 평균 > 0 ② 같은 날 무작위 대비 차이의 90% 하한(날 다시뽑기 2,000회) > 0 ③ 건수 200 이상. LONG·SHORT 둘 × 거르기 둘 = 칸 4개뿐.
 실패 유형 = 손절(SL) / 48시간 만료 손실(TIME·자료 끝, 이익 +5% 도 못 본 것) / 이익을 봤다가 손실 / 성공.
주문 없음 · 읽기만.  실행: 표(day|side|base|roi|hit|mfe|특징…)"""
import sys
import numpy as np
F = ["d1_atr", "d1_pctb", "d1_rsi", "d1_from_hi", "d1_from_lo", "d1_vol", "d1_width", "d1_chg", "h1_pctb", "h1_rsi", "h1_atr", "h1_from_hi", "h1_from_lo", "m15_pctb", "m15_rsi", "chg24", "d1_up"]
rows = [l.rstrip("\n").split("|") for l in open(sys.argv[1], encoding="utf-8")]; rows = [r for r in rows if len(r) == 6 + len(F)]
day = np.array([r[0] for r in rows]); side = np.array([r[1] for r in rows]); base = np.array([r[2] == "1" for r in rows]); hit = np.array([r[4] for r in rows])
num = lambda j: np.array([float(r[j]) if r[j] not in ("None", "") else np.nan for r in rows]); y, mfe, X = num(3), num(5), np.column_stack([num(6 + k) for k in range(len(F))]); rng = np.random.default_rng(7)
print("행", len(rows), "특징 없는 몫", np.round(np.isnan(X).mean(0), 2)); tr0, te0 = (day >= "2026-09-15") & (day <= "2026-11-27"), (day >= "2026-12-01") & (day <= "2026-12-28")
ref = {}
for s in ("LONG", "SHORT"):
    for d in np.unique(day):
        m = base & (side == s) & (day == d)
        if m.sum() >= 20: ref[(s, d)] = y[m].mean()
b = np.array([ref.get((s, d), np.nan) for s, d in zip(side, day)]); ex = y - b; ok = np.isfinite(ex)


def report(tag, m):
    ds = np.unique(day[m]); M = np.array([[(q := m & (day == d)).sum(), y[q].sum(), ex[q].sum(), (y[q] > 0).sum()] for d in ds]) if m.any() else np.zeros((1, 4)); t = M.sum(0); n = max(t[0], 1); i = rng.integers(0, len(M), (2000, len(M))); q = M[i].sum(1); lo = np.quantile(q[:, 2] / np.maximum(q[:, 0], 1), .05)
    print(f"| {tag} | {t[0]:.0f}건 | 승 {t[3] / n * 100:.0f}% | 건당 {t[1] / n:+.2f} | 무작위 대비 {t[2] / n:+.2f} (하한 {lo:+.2f}) |"); return t[0], t[1] / n, lo


print("== 실패 유형(규칙 진입)")
for s in ("LONG", "SHORT"):
    for nm, P in (("9~11월", tr0), ("12월", te0)):
        m = P & (side == s) & ~base; sl = np.char.startswith(hit, "SL"); lose = y <= 0
        for k, q in (("손절", lose & sl), ("안 움직이고 48시간 만료", lose & ~sl & (mfe < 5)), ("이익 봤다가 손실 만료", lose & ~sl & (mfe >= 5)), ("성공", ~lose)): q = q & m; print(f"  {s} {nm} {k}: {q.sum() / m.sum() * 100:.0f}% · 건당 {y[q].mean():+.1f} · 합 {y[q].sum():+.0f}")
for s in ("LONG", "SHORT"):
    tr, te = tr0 & ok & (side == s), te0 & ok & (side == s); print("==", s); C = []
    for k in range(len(F) - 1):
        q = np.nanquantile(X[tr, k], [.2, .4, .6, .8]); z = np.where(np.isnan(X[:, k]), -1, np.searchsorted(q, X[:, k])); e = np.clip(ex, -40, 40)
        A = [e[tr & (z == j)].mean() for j in range(5)]; j = int(np.argmin(A)); C.append((A[j], F[k], j, z == j)); print("  ", F[k], "배우기", np.round(A, 1), "판정", np.round([e[te & (z == j)].mean() if (te & (z == j)).any() else np.nan for j in range(5)], 1))
    C.sort(key=lambda c: c[0]); bad = np.any([c[3] for c in C[:3]], axis=0); print("  뺀 칸", [(c[1], c[2] + 1, round(c[0], 2)) for c in C[:3]])
    R = np.zeros((len(y), len(F)))
    for k in range(len(F)): v = np.sort(X[tr, k][np.isfinite(X[tr, k])]); R[:, k] = np.where(np.isnan(X[:, k]), 0, np.searchsorted(v, X[:, k]) / max(len(v), 1) - .5)
    Z = np.column_stack([R, R ** 2 - 1 / 12]); t = np.clip(ex[tr], -40, 40); w = np.linalg.solve(Z[tr].T @ Z[tr] + np.eye(Z.shape[1]) * .1 * tr.sum() / 12, Z[tr].T @ (t - t.mean())); sc = Z @ w; cut = np.quantile(sc[tr], .8)
    report("거르기 전 · 배우기", tr & ~base); report("거르기 전 · 판정", te & ~base)
    for nm, keep in (("A 나쁜 칸 빼기", ~bad), ("B 점수 상위 20%", sc >= cut)):
        report(nm + " · 배우기", tr & ~base & keep); n, a, lo = report(nm + " · 판정", te & ~base & keep); report(nm + " · 판정(무작위 진입에 적용)", te & base & keep); print("   →", "성공으로 바뀜" if n >= 200 and a > 0 and lo > 0 else "안 됨")
