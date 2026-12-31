"""각 지표가 끝을 찍은 순간의 다른 지표 범위 ± 1·3·5% (2026-12-31 사장님 「최저 최고일때 각각의 범위가 나오잖아 그것을 정리하고 … 앞뒤로 더하고 빼기를 1-5%정도 해서」).
사전등록(돌리기 전 고정 · Claude가 정함). 범위 = MAGMA 표시 자리(SHORT 2곳 · LONG 2곳)에서 CCI·RSI6·볼밴·가격·MACD 막대·MACD 빠른 선이 각각 끝일 때의 볼밴 위치·RSI6·CCI·막대(가격 대비 %)·빠른 선(가격 대비 %). 두 자리의 최소~최대를 그 값의 p% 만큼 양쪽으로 넓힘(p = 1·3·5).
 시험 = pump_crash_extremes 자료(급등·급락 647종목, 1시간마다)에서 다섯 지표가 모두 범위 안이면 다음 시가 진입(고점 순간 SHORT · 저점 순간 LONG), 손절 2시간 끝, 24시간 / 2배 익절. MAGMA 12월은 시험 자료에 없음.
 6순간 × 2방향 × 3폭 × 2나가기 = 72칸(서로 많이 겹침). 후보 = 21~23·24~26 각 30건 이상이고 둘 다 평균 > 0, 24~26 월 묶음 하한 > 0. 주문 없음."""
import calendar, json, os, sys, time, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
O = E.O; em, roll = E.ema, E.roll; z = np.array([[float(x) for x in b[:6]] for b in json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=MAGMAUSDT&interval=15m&limit=1500", timeout=20))]); t = z[:, 0] / 1000; o, h, l, c, v = z[:, 1:].T
d = np.diff(c, prepend=c[0]); r6 = 100 - 100 / (1 + em(np.maximum(d, 0), 11) / np.maximum(em(np.maximum(-d, 0), 11), 1e-15)); m = em(c, 12) - em(c, 26); hs = m - em(m, 9); mb, sd = roll(c, 20, np.mean, np.nan), roll(c, 20, np.std, np.nan); pb = 100 * (c - mb + 2 * sd) / (4 * sd); tp = (h + l + c) / 3; w = O.SW(tp, 9); cc = np.r_[np.zeros(8), (w[:, -1] - w.mean(1)) / (.015 * np.abs(w - w.mean(1)[:, None]).mean(1))]
K = lambda s: calendar.timegm(time.strptime("2026-12-" + s, "%Y-%m-%d %H:%M")) - 32400; V = np.c_[pb, r6, cc, hs / c * 100, m / c * 100]; NM = ("볼밴%", "RSI6", "CCI", "막대%", "빠른선%"); MO = ("CCI", "RSI6", "볼밴", "가격", "MACD막대", "빠른선")
SP = {-1: (("29 22:00", "30 04:00"), ("31 00:00", "31 05:00")), 1: (("30 18:00", "30 23:45"), ("31 04:00", "31 10:00"))}; R = {}
for sg in SP:
    for k, mo in enumerate(MO):
        P = [cc, r6, pb, h if sg < 0 else l, hs, m][k]; rows = []
        for a, b in SP[sg]: q = np.where((t >= K(a)) & (t <= K(b)))[0]; rows.append(V[q[(-sg * P[q]).argmax()]])
        R[sg, k] = np.min(rows, 0), np.max(rows, 0)
G = np.load(os.path.join(E.Q.OUT, "pcx_gr.npy"), mmap_mode="r"); X = np.c_[G[:, 8], G[:, 9], G[:, 12], G[:, 13] * 100, G[:, 14] * 100]; side = np.asarray(G[:, 1]); TR = [E.tr(G, 0), E.tr(G, 1)]; rng = np.random.default_rng(1); n = 0
for sg in (-1, 1):
    for k, mo in enumerate(MO):
        lo, hi = R[sg, k]; print(f"## {('LONG 저점', 'SHORT 고점')[sg < 0]} · {mo} 끝:", " · ".join(f"{NM[i]} {lo[i]:.2f}~{hi[i]:.2f} [±5% {lo[i]-abs(lo[i])*.05:.2f}~{hi[i]+abs(hi[i])*.05:.2f}]" for i in range(5)))
        for p in (.01, .03, .05):
            w = (side == sg) & np.all((X >= lo - np.abs(lo) * p) & (X <= hi + np.abs(hi) * p), 1); s = f"   ±{p*100:.0f}%:"
            for ex in (1, 0):
                T = TR[ex][w]; T = T[np.argsort(T[:, 2], kind="stable")]; fr = {}; kk = []
                for i, x in enumerate(T):
                    if x[2] >= fr.get(x[0], 0): kk.append(i); fr[x[0]] = x[3]
                T = T[kk]; A, B = T[T[:, 2] < E.Y[3]], T[T[:, 2] >= E.Y[3]]; ok = 0
                if len(B): bm = B[:, 4].mean() * 100; bl = E.Q.stat(B, rng)[1] if len(B) > 9 else np.nan; am = A[:, 4].mean() * 100 if len(A) else np.nan; ok = len(A) >= 30 and len(B) >= 30 and am > 0 and bm > 0 and bl > 0; n += ok; s += f" {('2배', '24h')[ex]} 21~23 {am:+.2f}({len(A)}) 24~26 {bm:+.2f}({len(B)} 하한 {bl:+.2f} 승률 {(B[:, 4] > 0).mean()*100:.0f}%){' ★' if ok else ''} |"
                else: s += f" {('2배', '24h')[ex]} 0건 |"
            print(s)
print("후보 칸", n, "/ 72")
