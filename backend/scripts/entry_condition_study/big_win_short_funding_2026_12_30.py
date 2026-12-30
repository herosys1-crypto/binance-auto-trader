"""급등 뒤 되돌림 SHORT(4시간봉 · 3일 안 하루 +50% → 고점 −N%) — 실제 펀딩비를 넣어 다시 계산. 고정한 판단: 펀딩 뒤에도 6칸 중 5칸 이상 이익 · 상위 5건 빼도 이익이면 가상 후보."""
import glob
import big_win_pattern_study_2026_12_30 as W
from big_win_pattern_study_2026_12_30 import *
HERE = os.path.dirname(os.path.abspath(__file__)); FC = {}


def fund(sym):
    if sym not in FC:
        z = {}
        for d in ("cache_funding_vision", "cache_funding_full"):
            for p in glob.glob(os.path.join(HERE, d, sym + "*")):
                try: a = json.load(open(p))
                except Exception: continue
                for x in (a.items() if isinstance(a, dict) else a):
                    if isinstance(x, dict): x = (x.get("fundingTime"), x.get("fundingRate"))
                    z[int(x[0]) // 3600000 if int(x[0]) > 1e11 else int(x[0]) // 3600 if int(x[0]) > 1e8 else int(x[0])] = float(x[1])
        k = np.array(sorted(z)); FC[sym] = (k, np.array([z[i] for i in k]) if len(k) else k)
    return FC[sym]


b, t = bars(4); I = ind(b, 4); E = (I["q"] >= 5e6) & np.isfinite(I["e200"]); o, h, l, c, atr = (I[k] for k in ("o", "h", "l", "c", "atr")); d1 = c / sft(c, 6) - 1; H3 = roll(h, 18, np.max); mxr = roll(np.nan_to_num(d1), 18, np.max); good = 0
for p, q in ((.5, .15), (.4, .15), (.7, .15), (.5, .1), (.5, .2), (.5, .25)):
    g = dedup(E & (mxr > p) & (c < (1 - q) * H3) & (sft(c) >= (1 - q) * sft(H3))); T = []
    for i, j in zip(*np.where(g & ((t >= S0) & (t < M1 - 180 * 14400))[:, None])):
        e, A = float(o[i + 1, j]), float(atr[i, j]); st, best, k = e + 2 * A, e, 0
        if not np.isfinite(e): continue
        while True:
            k += 1; n = i + k
            if k > 180 or not np.isfinite(c[n, j]): x = float(c[n - 1, j]); n -= 1; break
            if h[n, j] >= st: x = max(st, float(o[n, j])); break
            best = min(best, float(c[n, j])); st = min(st, best + 4 * A)
        kf, rf = fund(J["syms"][j]); a, z = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[n] // 3600 + 4]) if len(kf) else (0, 0); T.append((t[i], 1 - x / e - COST, float(rf[a:z].sum()) if len(kf) else 0., z > a, n - i, j))
    T = np.array(T); cf = T[T[:, 0] >= S1]; pf = T[T[:, 0] < S1]; net = cf[:, 1] + cf[:, 2]; yy = [net[(cf[:, 0] >= D(f"{v}-01-01")) & (cf[:, 0] < D(f"{v+1}-01-01"))].mean() * 100 for v in (2024, 2025, 2026)]; good += net.mean() > 0
    m = (np.datetime64("1970-01-01") + (cf[:, 0] // 86400).astype(int)).astype("M8[M]").astype(int); u, zz = np.unique(m, return_inverse=True); s1, n1 = np.bincount(zz, net), np.bincount(zz); rg = np.random.default_rng(1).integers(0, len(u), (3000, len(u))); lo = np.quantile(s1[rg].sum(1) / n1[rg].sum(1), .05)
    print(f"+{p*100:.0f}%/−{q*100:.0f}%: 고르기 {len(pf)}건 {(pf[:,1]+pf[:,2]).mean()*100:+.2f}% | 확인 {len(cf)}건 펀딩 전 {cf[:,1].mean()*100:+.2f}% 펀딩 {cf[:,2].mean()*100:+.2f}%(자료 있음 {cf[:,3].mean()*100:.0f}%) → {net.mean()*100:+.2f}%(월 하한 {lo*100:+.2f}) 승률 {(net>0).mean()*100:.0f}% 이길 때 {net[net>0].mean()*100:+.0f} 질 때 {net[net<0].mean()*100:.0f} 해마다 {'/'.join(f'{v:+.1f}' for v in yy)} 상위5 빼면 {np.sort(net)[:-5].mean()*100:+.2f}% 최악 {net.min()*100:.0f}% 보유 중앙 {np.median(cf[:,4])*4/24:.1f}일 이익 달 {(s1>0).sum()}/{len(u)}", flush=True)
print("이익 칸", good, "/ 6")
