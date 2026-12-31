"""짧게 끊는 사다리 (2026-12-31 사장님 「1차에서 실패하면 짧은 손절과 그리고 2차 진입해서 짧은 익절과 그리고 3차 진입후 익절과 4차 진입대기 그리고 익절은 다시 롱진입도 가능하면 진입하고 짧은 손절과 익절」).

사전등록(돌리기 전 고정 · Claude가 정함). 684종목 · 1시간봉으로 체결 · 신호는 지금 사다리와 같은 4시간봉 새 최고점 뒤 꺾임.
 SHORT: 1차 100 → 손절되면 그보다 높은 새 최고점 뒤 꺾임에서 2차 300 → 3차 1,200 → 4차 2,400. 단계마다 손절 S(3·5·10%) · 익절 T(3·5·10·20%). 단계 사이 최장 7일 기다림(지나면 1차부터).
   익절 뒤: 처음으로(끝) / 이어감(다음 단계를 기다림). OBV 거르기: 없음 / 되돌림 25% 이상.   → 3×4×2×2 = 48칸
 LONG(SHORT 익절 뒤): 익절 T(5·10·20%) 뒤 24시간 안 · 자리 = 바로 / 첫 4시간 양봉 / 첫 양봉이면서 OBV 버팀(25% 미만) · 손절 5·10% · 익절 5·10·20%   → 54칸 (한 번에 1 로 본 손익 %)
 비용 한쪽 0.07%·실제 펀딩·같은 봉이면 손절 먼저 · 갭이면 시가로 체결.
 고르기 2020-07~2023 에서 200번 이상 중 평균 1등(SHORT 은 순환당 USDT) → 확인 2024~2026-11.
 쓸 만함 = 두 기간 모두 평균 > 0 · 확인의 월 묶음 90% 하한 > 0 · 2024·25·26 모두 이익 · 가장 좋은 3개월 빼도 이익.
주문 없음 · 연구 전용. PANEL OUTDIR"""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
from obv_hold_use_study_2026_12_31 import drop4
N = (100, 300, 1200, 2400); FEE = .0007
SC = [(s, t, md, ob) for s in (.03, .05, .1) for t in (.03, .05, .1, .2) for md in ("처음", "이어감") for ob in (0, 1)]
LC = [(t, z, s, u) for t in (.05, .1, .2) for z in ("바로", "양봉", "양봉+OBV") for s in (.05, .1) for u in (.05, .1, .2)]


def trade(o, h, l, c, f, i, sd, s, t, mx):
    """i 시간 시가 진입 → (손익률, 끝 시각, 이겼나)."""
    e = o[i]; st, tp = e * (1 - sd * s), e * (1 + sd * t); fd = 0.
    for k in range(i, min(len(c), i + mx)):
        if not np.isfinite(c[k]): continue
        if (l[k] <= st) if sd > 0 else (h[k] >= st): x = (min(st, o[k]) if sd > 0 else max(st, o[k])); return sd * (x / e - 1) - 2 * FEE + fd, k, False
        if (h[k] >= tp) if sd > 0 else (l[k] <= tp): return t - 2 * FEE + fd, k, True
        fd -= sd * f[k]
    k = min(len(c), i + mx) - 1
    x = c[k] if np.isfinite(c[k]) else e; return sd * (x / e - 1) - 2 * FEE + fd, k, False


def job(a):
    j, s, t0 = a; A = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(A) // 4 * 4; o, h, l, c, v = np.array(A[:n, j], "f8").T; fin = np.isfinite(c)
    if s in P.NON or fin.sum() < 200: return [], []
    f = np.zeros(n); p = os.path.join(P.D, "cache_funding_full", s + ".json")
    for ms, r in (json.load(open(p)) if os.path.exists(p) else []):
        k = round(ms / 3_600_000) - t0 - 1
        if 0 <= k < n: f[k] += r
    m = n // 4; g = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1); H = np.where(ok, g(h).max(1), -1); L = np.where(ok, g(l).min(1), 1e18); C = g(c)[:, 3]; O = g(o)[:, 0]; Q = np.nan_to_num(g(v)).sum(1); vv = Q / np.maximum(C, 1e-12)
    rev = np.zeros(m, bool); rev[1:] = ok[1:] & ok[:-1] & (C[1:] < O[1:]) & (C[1:] < C[:-1]); sig = []
    for k in np.where(rev)[0]:
        if k < 44 or not ok[k - 43:k + 1].all(): continue
        top = H[k - 2:k + 1].max(); pk = k - 2 + int(H[k - 2:k + 1].argmax())
        if top >= H[k - 42:k + 1].max() and Q[k - 5:k + 1].sum() >= 1e7 and top / L[max(0, pk - 6):pk + 1].min() - 1 >= .2 and k * 4 + 5 < n: sig.append((k, top, drop4(H, L, C, vv, k)))
    # 다음 단계 신호 = 앞 기준보다 높은 새 최고점 뒤 3봉 안 꺾임(급등 20%·거래대금 조건 없이, 지금 실주문과 같음)
    RV = [(k, H[k - 2:k + 1].max(), None) for k in np.where(rev)[0] if k >= 44 and ok[k - 43:k + 1].all() and k * 4 + 5 < n]; DR = {k: d for k, _, d in sig}; RK = np.array([x[0] for x in RV]); S_, L_, memo, seen = [], [], {}, set()

    def tr(i, s_, t_):
        if (i, s_, t_) not in memo: memo[i, s_, t_] = trade(o, h, l, c, f, i, -1, s_, t_, 24 * 14)
        return memo[i, s_, t_]

    def dr(k):
        if k not in DR: DR[k] = drop4(H, L, C, vv, k)
        return DR[k]
    for ci, (ss, tt, md, ob) in enumerate(SC):
        free = -1
        for k0, top, d in sig:
            if k0 <= free or (ob and d < .25): continue
            st, k, pnl, U, ref, wins = 0, k0, 0., 0, top, 0; start = k0
            while True:
                i = k * 4 + 4
                if not np.isfinite(o[i]): break
                r, e, w = tr(i, ss, tt); pnl += N[st] * r; U = max(U, N[st]); wins += w; kk = e // 4; st += 1; ex = kk
                if w and md == "처음" and ci % 1 == 0 and tt >= .05 and ss == .05 and not ob: seen.add((e, tt))
                if st == 4 or (w and md == "처음"): break
                nx = None
                for q in RV[np.searchsorted(RK, max(kk, k + 1)):]:
                    if q[0] - kk > 42: break
                    if q[1] > ref * 1.0001 and (not ob or dr(q[0]) >= .25): nx = q; break
                if nx is None: ex = kk + (42 if not w else 0); break
                k, ref = nx[0], nx[1]
            free = ex; S_.append((ci, start, pnl, st, wins))
    for li, (tt, z, s_, u) in enumerate(LC):
        for e, t_ in seen:
            if t_ != tt: continue
            i = e + 1
            if z != "바로":
                b = next((k for k in range(e // 4, min(m - 2, e // 4 + 6)) if ok[k] and k * 4 + 3 >= e and C[k] > O[k]), None)
                if b is None or (z == "양봉+OBV" and (b < 44 or dr(b) >= .25)): continue
                i = b * 4 + 4
            if i >= n - 1 or not np.isfinite(o[i]): continue
            L_.append((li, i // 4, trade(o, h, l, c, f, i, 1, s_, u, 24 * 14)[0]))
    return S_, L_


def show(k, r, t0, rng, mul=1.):
    y = (k * 4 + t0) * 3600; m = y // 2629800; u, z = np.unique(m, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (2000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .05); kp = ~np.isin(z, np.argsort(-A)[:3]); e = (0, 1735689600, 1767225600, 9e18); yy = [r[(y >= a) & (y < b)].mean() for a, b in zip(e, e[1:])]
    return lo, yy, r[kp].mean()


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; A, B = [], []
    with cf.ProcessPoolExecutor(7) as ex:
        for x, y in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6): A += x; B += y
    rng = np.random.default_rng(3); a0, a1, a2 = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01"))
    for nm, R, CL, un in (("SHORT 순환당 USDT", np.array(A), SC, 1), ("LONG 한 번 %", np.array(B), LC, 100)):
        T = []
        for ci, c in enumerate(CL):
            q = R[R[:, 0] == ci]; hh = q[:, 1] * 4; s = q[(hh >= a0) & (hh < a1)]; w = q[(hh >= a1) & (hh < a2)]
            if len(s) >= 200 and len(w) >= 100: T.append((s[:, 2].mean() * un, c, s, w))
        T.sort(key=lambda x: -x[0]); print(f"== {nm}: 칸 {len(T)} · 고르기 이익 {sum(x[0] > 0 for x in T)} · 확인 이익 {sum(x[3][:,2].mean() > 0 for x in T)} · 둘 다 {sum(x[0] > 0 and x[3][:,2].mean() > 0 for x in T)}")
        for i, (g_, c, s, w) in enumerate(T[:6] + sorted(T, key=lambda x: -x[3][:, 2].mean())[:3]):
            lo, yy, kp = show(w[:, 1], w[:, 2] * un, t0, rng); ex_ = f" 최악 {w[:,2].min():.0f} · 고르기 최악 {s[:,2].min():.0f} · 4차까지 {np.mean(w[:,3]==4)*100:.1f}%" if un == 1 else ""
            print(f" {'★' if i == 0 else '(확인 상위)' if i >= 6 else ' '}{c}: 고르기 {len(s)} {g_:+.2f} → 확인 {len(w)} 이김 {(w[:,2]>0).mean()*100:.0f}% {w[:,2].mean()*un:+.2f}(하한 {lo:+.2f}) 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 3개월 빼면 {kp:+.2f}{ex_}")
