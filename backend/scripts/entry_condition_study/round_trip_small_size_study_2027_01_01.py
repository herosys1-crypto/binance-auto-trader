"""「급등은 결국 되돌린다」를 작은 크기로 견디며 매매 (2027-01-01, round_trip_study 다음 단계).

고정(돌리기 전 · Claude가 정함). 급등 단계(7일 저가 대비 +50·100·200·400%)를 처음 넘은 다음 4시간봉 시가 SHORT. 손절 대신 「진입가에서 L 배 더 오르면 끝」 L = 95·200·400·900%.
 자리마다 묶는 돈 M, 주문 금액 = M / L → 끝까지 견디면 잃는 돈은 M 전부. 수익률은 모두 묶은 돈 M 기준.
 익절 = 오른 폭의 절반 되돌림 / 전부 되돌림. 180일 뒤 청산. 비용 0.2% + 실제 펀딩(주문 금액 기준). 180일을 다 볼 수 있는 진입만(상장폐지는 마지막 가격으로 청산).
 고르기 2021~23 = 40건 이상 · 평균 > 0 중 날짜 묶음 90% 하한 최대 한 칸. 확인 2024~ 에서 ① 평균·하한 > 0 ② 5일·5종목 빼도 > 0 ③ 동시 20자리(자본 1/20씩) 낙폭 40% 이하 ④ 40건 이상.
주문 없음."""
import os
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import wait_and_strike_study_2027_01_01 as W
from big_win_short_funding_lib import fund
TU, LS, HZ = (.5, 1, 2, 4), (.95, 2, 4, 9), 1080


def sym(j):
    x = np.asarray(np.load(W.P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 500: return []
    a0 = f[0] // 4 * 4 + 4; tail = len(x) - f[-1] < 48; x = x[a0:f[-1] + 1]; n = len(x) // 4; y = x[:n * 4].reshape(-1, 4, 5); t = W.T0 + (a0 + np.arange(n) * 4) * 3600
    c = y[:, 3, 3]; ff = np.maximum.accumulate(np.where(np.isfinite(c), np.arange(n), 0)); c = c[ff]; o = np.where(np.isfinite(y[:, 0, 0]), y[:, 0, 0], c); h = np.fmax(np.nanmax(y[:, :, 1], 1), c); l = np.fmin(np.nanmin(y[:, :, 2], 1), c); q = np.nan_to_num(y[:, :, 4]).sum(1)
    kf, rf = fund(W.J["syms"][j]); cf = np.concatenate([[0.], np.cumsum(rf)]) if len(kf) else None; out = []
    for T in TU:
        for g in (0, 1):
            for L in LS:
                free = 0
                for i in range(48, n - 2):
                    if i < free or q[i - 5:i + 1].sum() < 1e7 or (tail and n - i - 1 < HZ): continue
                    ref = l[i - 42:i + 1].min()
                    if c[i] / ref - 1 < T: continue
                    e = o[i + 1]; tg = (e + ref) / 2 if g else ref; z = min(n, i + 1 + HZ); up = np.where(h[i + 1:z] >= e * (1 + L))[0]; dn = np.where(l[i + 1:z] <= tg)[0]; a, b = (up[0] if len(up) else 10**9), (dn[0] if len(dn) else 10**9)
                    if a <= b and a < 10**9: k, r = i + 1 + a, -L
                    elif b < 10**9: k, r = i + 1 + b, 1 - tg / e
                    else: k = z - 1; r = 1 - c[k] / e
                    fd = 0.
                    if cf is not None: u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = cf[v] - cf[u]
                    free = k + 1; out.append((T, g, L, 0, int(t[i + 1]), int(t[k]), W.J["syms"][j], max(-1., (r - .002 + fd) / L)))
    return out


def main():
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(sym, range(len(W.J["syms"])), chunksize=8) for y in x]
    S1 = 1704067200; B = {}; acc = W.account; W.account = lambda X, slots=20: acc(X, slots)
    for r in R:
        if r[4] >= 1609459200: B.setdefault(r[:3], ([], []))[r[4] >= S1].append(r)
    Q = {k: (W.stat(a) if len(a) >= 8 else None, W.stat(b) if len(b) >= 8 else None) for k, (a, b) in B.items()}
    for k in sorted(Q):
        for tag, q in zip(("21~23", "24~26"), Q[k]):
            if q: print(f"+{k[0]*100:.0f}% {'절반' if k[1] else '전부'} 한도+{k[2]*100:.0f}% {tag}", W.show(q))
    C = sorted([(q[0]["lo"], k) for k, q in Q.items() if q[0] and q[0]["n"] >= 40 and q[0]["m"] > 0], reverse=True)
    if C:
        k = C[0][1]; w = Q[k][1]; v = B[k][1]; print("고름", k, "→", W.show(w), "판정", "통과" if min(w["m"], w["lo"], w["d5"], w["s5"]) > 0 and w["dd"] <= .4 and w["n"] >= 40 else "탈락")
        print("전액손실", f"{np.mean([x[7] <= -.99 for x in v])*100:.0f}%", "보유 중앙 일", np.median([(x[5] - x[4]) / 86400 for x in v]), "해마다", {y: f"{np.mean([x[7] for x in v if 1970 + x[4] / 31556952 // 1 == y])*100:+.2f}" for y in (2024, 2025, 2026)})
    else: print("고를 칸 없음")


if __name__ == "__main__": main()
