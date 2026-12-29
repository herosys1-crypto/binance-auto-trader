"""100,000 USDT 로 월 10% — 레버리지 사다리 + 현물·선물 펀딩 차익 (2026-12-30 사장님 「100000USDT를 투자해서 월 10% 이상 수익을 만들 수 있는 로직을 찾아줘」).

사전등록(돌리기 전 고정 · Claude가 정함)
 A. 8개 묶음(bundle_T.npz 의 하루 목표 비중)을 k = 1·2·3·4·6·8 배로 든다. 자본 100,000 · 비용 0.10% 와 0.20% · 실제 펀딩 · 하루 한 번.
    장중: 종목마다 그날 나쁜 끝(LONG 저가·SHORT 고가)을 모두 동시에 맞은 자본이 총노출의 2% 이하면 강제청산(자본 0) — 실제보다 엄격하다.
 B. 펀딩 차익 = 현물 매수 + 같은 양 선물 SHORT. 최근 7일 펀딩 연율 ≥ 문턱이면 넣고 0 미만이면 뺀다. 자본의 75% 를 현물, 나머지를 증거금으로. 최대 K 종목 똑같이.
    비용 = 넣을 때 0.2% · 뺄 때 0.2%(두 다리). 유동성 30일 중앙값 ≥ 2,000만 · 상장 60일 이상. 가격 차(베이시스) 손익은 자료가 없어 뺐다. 칸 = 문턱 10·20·30% × K 10·20 (6칸).
    고르기 = 2021~2023 샤프 1등 한 칸만, 확인 = 2024-01~2026-11.
 C. A 의 묶음 k 배 + B 고른 칸(같은 자본, 합산).
 월 10% 합격 = 확인 구간(2024~) ① 월평균 ≥ 10% ② 최대 낙폭 ≤ 40% ③ 비용 0.20% 에서도 월평균 ≥ 10% ④ 강제청산 0 · 그리고 2021~2023 에서도 월평균 ≥ 10%.
 D. 이론 한계: 샤프 S 인 로직의 가장 빠른 성장은 연 S²/2(로그). 월 10% = 연 로그 1.144 → 필요한 S ≥ 1.51(그때 변동성 151%).
주문 없음 · 연구 전용. OUTDIR = bundle_T.npz 폴더."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_six_logics_study_2026_12_27 as M

z = np.load(os.path.join(os.environ["OUTDIR"], "bundle_T.npz"), allow_pickle=True)
T, O, C, bar, cb, syms = (z[k] for k in ("T", "O", "C", "bar", "cb", "syms")); N, m = T.shape; CAP = 100_000.0
D0 = np.datetime64("1970-01-01") + M.A0; DAYS = D0 + np.arange(N)
SPLIT = int((np.datetime64("2024-01-01") - D0).astype(int))


def hilo():
    P = M.daily(); a = M.A0 - P["t0"]; assert list(P["syms"]) == list(syms)
    x = M.daily.__globals__
    return P["H"][a:a + N], P["L"][a:a + N], P


def rep(r, a, b, tag):
    r = r[a:b]; e = np.cumprod(1 + r); y = len(r) / 365; mo = DAYS[a:b].astype("datetime64[M]"); q = np.array([np.prod(1 + r[mo == u]) - 1 for u in np.unique(mo)])
    dd = 1 - (e / np.maximum.accumulate(np.append(1, e))[1:]).min(); g = e[-1] ** (1 / (12 * y)) - 1 if e[-1] > 0 else -1
    s = r.mean() / r.std() * 365 ** .5 if r.std() > 0 else 0
    print(f"{tag:34s} 월평균(복리) {g*100:+6.2f}% 샤프 {s:5.2f} 낙폭 {dd*100:5.1f}% 월10%이상 {np.mean(q>=.1)*100:3.0f}% 손실월 {np.mean(q<0)*100:3.0f}% 최악월 {q.min()*100:6.1f}%", flush=True)
    return g, dd, s


def bundle(k, cost, H, L):
    r = np.zeros(N); w0 = np.zeros(m); dead = False
    for i in range(180, N - 1):
        w = T[i] * k; ok = np.isfinite(O[i]); w = np.where(ok, w, 0)
        nx = np.where(np.isfinite(O[i + 1]), O[i + 1], C[i]); x = np.nan_to_num(nx / O[i] - 1)
        f = np.where(cb[i] > 0, bar[i] * w, 0.0003 * np.maximum(w, 0)).sum(); c = np.abs(w - w0).sum() * cost
        bad = np.where(w > 0, np.nan_to_num(L[i] / O[i] - 1), np.nan_to_num(H[i] / O[i] - 1))
        if 1 + (w * bad).sum() - c - f <= 0.02 * np.abs(w).sum():
            r[i] = -1; dead = True; return r, str(DAYS[i])
        r[i] = (w * x).sum() - c - f; w0 = w * (1 + x) / (1 + r[i])
    return r, None


PX = None


def carry(th, K, P):
    a = M.A0 - P["t0"]; Q, Cc, sig = PX[6], P["C"], M.funding(list(syms), P["t0"] * 24, len(P["C"]), 24)[0]; r = np.zeros(N); held = {}; n = 0
    c7 = np.cumsum(np.vstack([np.zeros((1, m)), sig]), 0); age = np.cumsum(np.isfinite(Cc), 0); nost = np.array([s not in M.STAB for s in syms])
    for i in range(180, N - 1):
        d = a + i; f7 = (c7[d] - c7[d - 7]) * 365 / 7; liq = np.nan_to_num(np.nanmedian(np.where(np.isfinite(Q[d - 30:d]), Q[d - 30:d], 0), 0)); alive = np.isfinite(O[i]) & np.isfinite(O[i + 1])
        u = alive & nost & (liq >= 2e7) & (age[d - 1] >= 60); ch = 0
        for j in list(held):
            if not np.isfinite(O[i][j]) or f7[j] < 0:
                del held[j]; ch += 1
        for j in np.argsort(-np.where(u, f7, -9)):
            if len(held) >= K or not u[j] or f7[j] < th: break
            if j not in held: held[j] = 1; ch += 1
        w = 0.75 / K; r[i] = sum(bar[i][j] for j in held) * w - ch * w * 0.002; n += len(held)
    return r, n / (N - 180) / K


if __name__ == "__main__":
    import breakout_trail_study_2026_12_27 as X
    H, L, P = hilo(); PX = X.panel(True); assert list(PX[0]) == list(syms) and PX[1] == P["t0"]; print("일수", N, DAYS[0], DAYS[-1], "종목", m)
    seg = ((180, SPLIT, "21~23"), (SPLIT, N - 1, "24~26"))
    R = {}
    KS = [int(x) for x in os.environ.get('KS', '1,2,3,4,6,8').split(',')]
    for k in KS:
        for cost in (0.001, 0.002):
            r, dead = bundle(k, cost, H, L); R[k, cost] = r
            for a, b, t in seg: rep(r, a, b, f"묶음 ×{k} 비용{cost*100:.1f}% {t}")
            if dead: print("   강제청산", dead)
    best = None
    for th in (.1, .2, .3):
        for K in (10, 20):
            r, use = carry(th, K, P); g = rep(r, 180, SPLIT, f"차익 ≥{th*100:.0f}% {K}종목 21~23")
            print("     자리 사용", round(use, 2)); best = max(best or (-9,), (g[2], th, K, r), key=lambda v: v[0])
    print("고른 칸", best[1:3]); rep(best[3], SPLIT, N - 1, "차익 확인 24~26")
    for k in KS:
        for cost in (0.001, 0.002):
            for a, b, t in seg: rep(R[k, cost] + best[3], a, b, f"합 ×{k}+차익 비용{cost*100:.1f}% {t}")
