"""관제실 「승률 90% 이하·미확인」 전략들을 고칠 수 있나 (2026-12-30 사장님 「승률 90% 이하 미확인 전략들을 문제점을 수정해줘」)

사전등록(표를 보기 전 고정 · Claude가 정함)
 자료 = 운영 paper_trades(마감) — 규칙별 가상 진입과 무작위 기준선(baseline_LONG/SHORT), 청산 방식(engines)마다의 비용 뺀 수익(roi_net %). 하루 × 규칙 × 방향 × 장세(MKT_*) × 청산으로 모은 합만 쓴다(id 3분의 1 표본).
 고치는 손잡이 = 청산 방식 × 장세(전부·UP·FLAT·DOWN). 고르기 2026-11-01~30 · 확인 2026-12-01~28.
 규칙마다 11월에 건당 평균이 가장 큰 칸 하나(표본 30건·8일 이상)만 고른다.
 고쳐짐 = 12월에 ① 건당 평균 > 0 ② 같은 방향·장세·청산의 무작위보다 나음 ③ 날을 다시 뽑은(2,000회) 건당 평균의 90% 하한 > 0.
 승률 = roi_net > 0 비율. 승률 90% 초과 칸은 11월에 승률이 90%를 넘은 칸 전부를 12월에 따로 적는다(합계 부호와 함께).
 분해: 무작위 대비 차이(진입 실력)와 무작위 자체(장세·청산·비용 몫)를 규칙마다 나눠 적는다.
주문 없음 · 읽기만.  실행: stdin 으로 받은 표(day|rule|side|mkt|engine|n|win|sum) → 결과"""
import sys
import numpy as np
R = {}
for l in open(sys.argv[1], encoding="utf-8"):
    p = l.rstrip("\n").split("|")
    if len(p) != 8: continue
    d, r, s, k, e = p[:5]; v = np.array([float(x) for x in p[5:]])
    for kk in (k, "전부"): R.setdefault((r, s, kk, e), {}).setdefault(d, np.zeros(3)); R[(r, s, kk, e)][d] += v
D = sorted({d for v in R.values() for d in v}); NOV = [d for d in D if d < "2026-12-01"]; DEC = [d for d in D if "2026-12-01" <= d <= "2026-12-28"]
rng = np.random.default_rng(3)


def agg(key, ds):
    M = np.array([R.get(key, {}).get(d, np.zeros(3)) for d in ds]); t = M.sum(0); return (t[0], (M[:, 0] > 0).sum(), t[1] / t[0] * 100 if t[0] else 0, t[2] / t[0] if t[0] else 0, M)


def low(M): i = rng.integers(0, len(M), (2000, len(M))); s = M[i].sum(1); return float(np.quantile(s[:, 2] / np.maximum(s[:, 0], 1), .05))


print("날", len(NOV), len(DEC), "청산", sorted({k[3] for k in R})); rules = sorted({k[:2] for k in R if not k[0].startswith("baseline")}); fixed = 0
print("| 규칙 | 방향 | live 청산 12월: 건수·승률·건당 · 무작위 | 11월 1등 칸 | 11월 건당 | 12월 건수·승률·건당 | 무작위 | 90%하한 | 판정 |")
for r, s in rules:
    C = [(agg(k, NOV), k) for k in R if k[:2] == (r, s)]; C = [x for x in C if x[0][0] >= 30 and x[0][1] >= 8]; b = f"baseline_{s}"; L = agg((r, s, "전부", "live"), DEC); LB = agg((b, s, "전부", "live"), DEC)
    head = f"| {r} | {s} | {L[0]:.0f}·{L[2]:.0f}%·{L[3]:+.2f} · {LB[3]:+.2f}"
    if not C: print(head, "| 표본 부족 |"); continue
    a, k = max(C, key=lambda x: x[0][3]); z = agg(k, DEC); B = agg((b, s, k[2], k[3]), DEC); lo = low(z[4]) if z[0] else -9; ok = z[0] > 0 and z[3] > 0 and z[3] > B[3] and lo > 0; fixed += ok
    print(head, f"| {k[2]}/{k[3]} | {a[3]:+.2f} | {z[0]:.0f}·{z[2]:.0f}%·{z[3]:+.2f} | {B[3]:+.2f} | {lo:+.2f} | {'고쳐짐' if ok else '안 됨'} |")
print("고쳐짐", fixed, "/", len(rules)); W = [(k, agg(k, NOV), agg(k, DEC)) for k in R]; W = [x for x in W if x[1][0] >= 30 and x[1][1] >= 8 and x[1][2] > 90]; print("11월 승률 90% 초과 칸", len(W))
for k, a, z in W[:25]: print("  ", *k, f"11월 {a[2]:.0f}% {a[3]:+.2f} → 12월 {z[0]:.0f}건 {z[2]:.0f}% {z[3]:+.2f}")
T = [agg(k, DEC) + (k,) for k in R if k[0].startswith("baseline") and k[2] == "전부"]
for x in sorted(T, key=lambda x: -x[2]): print("무작위 12월", x[5][1], x[5][3], f"승률 {x[2]:.0f}% 건당 {x[3]:+.2f}")
