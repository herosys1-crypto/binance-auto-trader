"""「모든 코인은 일반·극단·초극단으로 나누면 결국 원위치한다」 재 보기 (2027-01-01 사장님).

고정(돌리기 전 · Claude가 정함). 자료 684종목(상장폐지 포함) 1시간봉 → 4시간봉, 2021~2026-11.
 급등 단계 = 7일 저가 대비 종가 +50·+100·+200·+400% 를 처음 넘은 봉 / 급락 단계 = 7일 고가 대비 −30·−50·−70%. 24시간 거래대금 1천만 USDT 이상. 같은 종목·같은 단계는 원위치하거나 90일이 지난 뒤에만 다시 센다.
 원위치 = 급등은 그 7일 저가까지 내려옴 / 급락은 그 7일 고가까지 올라옴. 절반 = 움직인 폭의 절반을 되돌림.
 재는 것: 7·30·90·180일 안 원위치·절반 비율(그 기간을 다 볼 수 있는 것만), 원위치 전까지 거꾸로 더 간 폭(중앙·상위 10%), 상장폐지로 끊긴 비율.
 매매: 단계를 넘은 다음 봉 시가에 원위치 방향으로 1배, 손절 없음. 원위치·절반에서 익절, 90일 뒤 청산, SHORT 은 +95% 에서 강제청산(전액 손실). 비용 0.2% + 실제 펀딩.
 쓸 만함 = 2021~23 과 2024~26 둘 다 평균 > 0 이고 24~26 날짜 묶음 90% 하한 > 0, 5종목 빼도 > 0.
주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import wait_and_strike_study_2027_01_01 as W
from big_win_short_funding_lib import fund
TU, TD = (.5, 1, 2, 4), (.3, .5, .7); D90 = 540


def sym(j):
    x = np.asarray(np.load(W.P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 500: return []
    a0 = f[0] // 4 * 4 + 4; tail = len(x) - f[-1] < 48; x = x[a0:f[-1] + 1]; n = len(x) // 4; y = x[:n * 4].reshape(-1, 4, 5); t = W.T0 + (a0 + np.arange(n) * 4) * 3600
    c = y[:, 3, 3]; ff = np.maximum.accumulate(np.where(np.isfinite(c), np.arange(n), 0)); c = c[ff]; o = np.where(np.isfinite(y[:, 0, 0]), y[:, 0, 0], c); h = np.fmax(np.nanmax(y[:, :, 1], 1), c); l = np.fmin(np.nanmin(y[:, :, 2], 1), c); q = np.nan_to_num(y[:, :, 4]).sum(1)
    kf, rf = fund(W.J["syms"][j]); out = []
    for side, tiers in ((-1, TU), (1, TD)):
        for T in tiers:
            free = 0
            for i in range(48, n - 2):
                if i < free or q[i - 5:i + 1].sum() < 1e7: continue
                ref = l[i - 42:i + 1].min() if side < 0 else h[i - 42:i + 1].max(); mv = c[i] / ref - 1 if side < 0 else 1 - c[i] / ref
                if mv < T: continue
                e = o[i + 1]; half = (e + ref) / 2; w = slice(i + 1, n); hit = lambda px: next(iter(np.where((l[w] <= px) if side < 0 else (h[w] >= px))[0]), None)
                bk, hb = hit(ref), hit(half); m = min(n - i - 1, D90 if bk is None or bk > D90 else bk + 1); adv = (h[i + 1:i + 1 + m].max() / e - 1) if side < 0 else (1 - l[i + 1:i + 1 + m].min() / e); free = i + 1 + m
                rs = []
                for tgt in (ref, half):
                    k1 = min(n - 1, i + D90); r = None
                    for k in range(i + 1, k1 + 1):
                        if side < 0 and h[k] >= 1.95 * e: r = -1.; break
                        if (l[k] <= tgt) if side < 0 else (h[k] >= tgt): r = side * (tgt / e - 1); break
                    if r is None: r = side * (c[k] / e - 1)
                    fd = 0.
                    if len(kf): u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = -side * rf[u:v].sum()
                    rs.append((max(-1.05, r - .002 + (fd if r > -1 else min(0, fd))), int(t[k])))
                out.append((side, T, int(t[i]), W.J["syms"][j], bk, hb, n - i - 1, tail, adv, rs))
    return out


def main():
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(sym, range(len(W.J["syms"])), chunksize=8) for y in x]
    R = [r for r in R if r[2] >= 1609459200]; S1 = 1704067200
    for side, tiers, nm in ((-1, TU, "급등"), (1, TD, "급락")):
        for T in tiers:
            X = [r for r in R if r[0] == side and r[1] == T]; print(f"== {nm} {T*100:.0f}% · {len(X)}건")
            for tag, Y in (("21~23", [r for r in X if r[2] < S1]), ("24~26", [r for r in X if r[2] >= S1])):
                s = []
                for d in (7, 30, 90, 180):
                    b = d * 6; Z = [r for r in Y if r[6] >= b or not r[7]]          # 자료 끝이라 못 보는 것만 제외, 상장폐지는 포함
                    s.append(f"{d}일 원위치 {np.mean([r[4] is not None and r[4] < b for r in Z])*100:3.0f}% 절반 {np.mean([r[5] is not None and r[5] < b for r in Z])*100:3.0f}%")
                a = np.array([r[8] for r in Y]); print(f"  {tag} {len(Y):4d}건 | " + " · ".join(s)); print(f"        거꾸로 더 간 폭 중앙 {np.median(a)*100:.0f}% 상위10% {np.quantile(a,.9)*100:.0f}% · 2배 이상 더 감 {(a>=.95).mean()*100:.0f}% · 상폐로 끊김 {np.mean([not r[7] and r[6]<D90 for r in Y])*100:.0f}%")
                for g, gn in ((0, "원위치 익절"), (1, "절반 익절")):
                    V = [(0, 0, 0, 0, r[2], r[9][g][1], r[3], r[9][g][0]) for r in Y if r[6] >= D90 or not r[7]]
                    if len(V) > 7: print(f"        {gn}: ", W.show(W.stat(V)), f"전액손실 {np.mean([v[7]<=-1 for v in V])*100:.0f}%")


if __name__ == "__main__": main()
