"""코인이 움직인 크기로 단계 나누기 + 단계별 전략 (2026-12-31 사장님 「심볼코인이 급등락을 극단적으로 움직인 경우를 단계별로 분리하는거야」 「분류를 해서 전략을 만들어줘」).
사전등록(돌리기 전 고정 · Claude가 정함). 4시간봉 전 종목 2021-01~2026-11, 24시간 거래대금 1천만 USDT 이상.
 급등 단계 = 4시간 종가가 7일 저가 대비 처음 +50·+100·+200·+400·+900% 이상 / 급락 단계 = 7일 고점 대비 처음 −30·−50·−70·−85% 이하. 한 사건에서 단계마다 한 번(7일 동안 새 단계가 없으면 새 사건). 한 봉에 여러 단계를 넘으면 가장 높은 단계만.
 재는 것: 그 뒤 7일 — 다음 단계로 갈 확률 · 더 간 폭 · 되돌린 폭 · 1·3·7일 뒤 수익.
 할 일 4: 바로 LONG · 바로 SHORT · 꺾임 뒤 LONG · 꺾임 뒤 SHORT(꺾임 = 도달 뒤 7일 안에 종가가 그 뒤 최고가에서 15% 되돌림, 급락은 최저가에서 15% 반등). 손절 20% · 익절 40% · 최장 7일(같은 봉이면 손절). 다음 4시간봉 시가 · 왕복 0.2% + 실제 펀딩.
 단계별 전략 = 단계마다 2021~23 월 묶음 90% 하한이 0보다 큰 할 일 중 하한 1등(30건 이상), 없으면 쉼 → 2024~26 확인. 통과 = 평균 > 0 · 하한 > 0 · 해마다 > 0 · 상위 5일 빼도 > 0 · 계좌 10종목 수익 > 0, 낙폭 40% 이하. 주문 없음."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import last_peak_study_2026_12_31 as X, trend4h_turn15m_study_2026_12_31 as Q
J = X.J; t0 = J["t0"] * 3600; UP, DN = [.5, 1, 2, 4, 9], [.3, .5, .7, .85]; Y3 = Q.ts("2024-01"); ACT = ("바로 LONG", "바로 SHORT", "꺾임 뒤 LONG", "꺾임 뒤 SHORT"); EV, TR = [], []
for j, s in enumerate(J["syms"]):
    o, h, l, c, q, ok = X.bars4(j, t0); q = np.nan_to_num(q); n = len(c); kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None

    def trade(k, sg, st_, a):
        k += 1
        if k + 42 >= n or not ok[k:k + 42].all(): return
        en = o[k]; sl, tp = en * (1 - .2 * sg), en * (1 + .4 * sg); e = k + 41; px = c[e]
        for i in range(k, k + 42):
            if (l[i] <= sl) if sg > 0 else (h[i] >= sl): e, px = i, (min(sl, o[i]) if sg > 0 else max(sl, o[i])); break
            if (h[i] >= tp) if sg > 0 else (l[i] <= tp): e, px = i, tp; break
        a0, b0 = t0 + k * 14400, t0 + (e + 1) * 14400; fd = cum[np.searchsorted(kf, b0 // 3600, "right")] - cum[np.searchsorted(kf, a0 // 3600 + 1)] if cum is not None else 0.
        TR.append((j, sg, a0, b0, sg * (px / en - 1) - .002 - sg * fd, st_, a))
    for side, L in ((1, UP), (-1, DN)):
        cur, last = -1, -99
        for k in range(44, n - 44):
            if not ok[k - 42:k + 1].all() or t0 + k * 14400 < Q.ts("2021-01"): continue
            if k - last > 42: cur = -1
            mv = c[k] / l[k - 42:k + 1].min() - 1 if side > 0 else 1 - c[k] / h[k - 42:k + 1].max(); g = sum(mv >= x for x in L) - 1
            if g <= cur or q[k - 5:k + 1].sum() < 1e7: continue
            cur, last = g, k
            if not ok[k:k + 43].all(): continue
            st_ = g if side > 0 else 10 + g; b = c[k]; H, Lo = h[k + 1:k + 43], l[k + 1:k + 43]; nx = max((c[i] / l[i - 42:i + 1].min() - 1 if side > 0 else 1 - c[i] / h[i - 42:i + 1].max()) for i in range(k + 1, k + 43)) >= L[g + 1] if g + 1 < len(L) else np.nan
            EV.append((j, st_, t0 + (k + 1) * 14400, nx, H.max() / b - 1, Lo.min() / b - 1, c[k + 6] / b - 1, c[k + 18] / b - 1, c[k + 42] / b - 1)); trade(k, 1, st_, 0); trade(k, -1, st_, 1); ex = h[k] if side > 0 else l[k]
            for i in range(k + 1, k + 43):
                ex = max(ex, h[i]) if side > 0 else min(ex, l[i])
                if (c[i] <= ex * .85) if side > 0 else (c[i] >= ex * 1.15): trade(i, 1, st_, 2); trade(i, -1, st_, 3); break
E, T = np.array(EV, float), np.array(TR, float); rng = np.random.default_rng(1); nm = {**{i: f"급등 +{int(x*100)}%" for i, x in enumerate(UP)}, **{10 + i: f"급락 -{int(x*100)}%" for i, x in enumerate(DN)}}; pol = {}
for g in nm:
    e = E[E[:, 1] == g]; m = np.median(e, 0) * 100; print(f"## {nm[g]}: {len(e)}번 {len(np.unique(e[:, 0]))}종목 · 다음 단계 {np.nanmean(e[:, 3])*100:.0f}% · 7일 최고 {m[4]:+.0f} 최저 {m[5]:+.0f} · 1/3/7일 뒤 중앙 {m[6]:+.1f}/{m[7]:+.1f}/{m[8]:+.1f} 평균 {e[:, 6].mean()*100:+.1f}/{e[:, 7].mean()*100:+.1f}/{e[:, 8].mean()*100:+.1f} · 7일 뒤 내린 비율 {(e[:, 8] < 0).mean()*100:.0f}%"); best = (0, None)
    for a in range(4):
        z = T[(T[:, 5] == g) & (T[:, 6] == a)]; A, B = z[z[:, 2] < Y3], z[z[:, 2] >= Y3]
        if len(A) < 5 or len(B) < 5: continue
        ma, la, _ = Q.stat(A, rng); mb, lb, _ = Q.stat(B, rng); la = np.nan if len(A) < 30 else la; print(f"   {ACT[a]}: 21~23 {ma:+.2f}({len(A)} 하한 {la:+.2f}) → 24~26 {mb:+.2f}({len(B)} 하한 {lb:+.2f}) 승률 {(B[:, 4] > 0).mean()*100:.0f}%")
        if la > best[0]: best = (la, a)
    pol[g] = best[1]
print("고른 할 일:", {nm[g]: ACT[a] if a is not None else "쉼" for g, a in pol.items()})
B = T[(T[:, 2] >= Y3) & np.array([pol[int(x[5])] == x[6] for x in T])]
if len(B):
    B = B[np.argsort(B[:, 2], kind="stable")]; m, lo, yy = Q.stat(B, rng); u, iv = np.unique(B[:, 2] // 86400, return_inverse=True); r5 = B[~np.isin(iv, np.argsort(-np.bincount(iv, B[:, 4]))[:5]), 4].mean() * 100; ac = Q.acct(B); print(f"단계 전략 24~26: {len(B)}건 {m:+.2f}% 하한 {lo:+.2f} 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 5일빼면 {r5:+.2f} 계좌 연 {ac[0]*100:+.0f}% 낙폭 {ac[1]*100:.0f}%", "통과" if m > 0 and lo > 0 and min(yy) > 0 and r5 > 0 and ac[0] > 0 and ac[1] <= .4 else "미통과")
