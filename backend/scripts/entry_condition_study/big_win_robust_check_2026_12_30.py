"""big_win_pattern_study 의 두 후보 되짚기(탐색 — 채택 근거 아님). 옆 기준값에서도 이익인지 · 몇 종목/몇 날 덕인지.
 고정한 판단: 옆 기준값 6칸 중 5칸 이상이 확인 구간에서 이익이고 가장 많이 번 5건을 빼도 이익이면 가상 후보, 아니면 버림."""
import big_win_pattern_study_2026_12_30 as W
from big_win_pattern_study_2026_12_30 import *
s = int(sys.argv[1]); b, t = bars(4); I = ind(b, 4); E = (I["q"] >= 5e6) & np.isfinite(I["e200"]); o, h, c = I["o"], I["h"], I["c"]; up = c > I["e200"]; d1 = c / sft(c, 6) - 1; C = []
if s > 0:
    for th in (.15, .2, .25, .3): C.append((f"하루 −{th*100:.0f}% 뒤 양봉 · EMA200 위", (sft(d1) < -th) & (c > o) & up))
    C += [("−20% 뒤 양봉 · EMA200 위 4% 넘게", (sft(d1) < -.2) & (c > o) & (c > 1.04 * I["e200"])), ("−20% 뒤 양봉+직전 고가 돌파 · EMA200 위", (sft(d1) < -.2) & (c > sft(h)) & up)]
else:
    H3 = roll(h, 18, np.max); mxr = roll(np.nan_to_num(d1), 18, np.max)
    for p, q in ((.5, .15), (.4, .15), (.7, .15), (.5, .1), (.5, .2), (.5, .25)): C.append((f"3일 안 하루 +{p*100:.0f}% 뒤 고점 −{q*100:.0f}%", (mxr > p) & (c < (1 - q) * H3) & (sft(c) >= (1 - q) * sft(H3))))
pre = np.zeros(E.shape, bool)
for _, g in C: pre |= g
R = trail(I, E & pre, s, 180); R[-180:] = np.nan; n = 0
for nm, g in C:
    q = dedup(E & g); out = []
    for a, z in ((S0, S1), (S1, M1)):
        i, j = np.where(q & np.isfinite(R) & ((t >= a) & (t < z))[:, None]); x = R[i, j]; out.append(x)
    x, i0 = out[1], i; top = np.sort(x)[::-1]; k = np.argsort(-x)[:5]; yy = [x[(t[i0] >= D(f"{v}-01-01")) & (t[i0] < D(f"{v+1}-01-01"))].mean() * 100 for v in (2024, 2025, 2026)]; n += x.mean() > 0
    print(f"{nm}: 고르기 {len(out[0])}건 {out[0].mean()*100:+.1f}% → 확인 {len(x)}건 {len(set(i0))}시각 승률 {(x>0).mean()*100:.0f}% 건당 {x.mean()*100:+.2f}% 중앙 {np.median(x)*100:+.1f}% 해마다 {'/'.join(f'{v:+.1f}' for v in yy)} · 상위 5건 빼면 {top[5:].mean()*100:+.2f}% 최고 5건", [(J['syms'][j[u]], str(np.datetime64(int(t[i0[u]]), 's'))[:10], round(float(x[u]) * 100)) for u in k], "최악", round(float(x.min()) * 100), "%")
print("이익 칸", n, "/", len(C))
