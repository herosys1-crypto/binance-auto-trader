"""지금까지의 실거래 차트 전수 공부 (2027-01-01 사장님 「macd 막대차트와 선차트를 잘 분석 … obv와 같이 … 다른 보조지표 … 볼밴 … 15분 … 1시간 … 1일차트도 모두 분석해서 종합적으로 판단」 · 「지금까지 모든 거래의 차트를 공부시켜줘」).

사전등록(차트를 받는 중, 결과 보기 전 고정 · 숫자는 Claude가 정함). 자료 = 실계정 첫 진입 체결(서브 복제 제외).
 봉 = 15분·1시간·4시간·1일, 진입 순간 이미 마감한 봉만. 지표: MACD(12,26,9) 막대·선, OBV, 볼밴(20,2), RSI(6), CCI(9), 거래량.
 같은 종목·같은 방향 6시간 안 재진입은 한 표로 묶음(첫 것만). 주 단위 묶음 재표본.
 잣대: ① 24시간 뒤 방향 수익(−0.2% 비용) ② 같은 거리 ±8% 중 먼저 닿은 쪽(7일 안) = 「차트만의 이김률」. 손절·물타기 방식이 섞인 실제 손익은 참고로만.
 질문 특징(방향에 맞게 부호 뒤집음, 각 봉 9개 × 4봉 = 36): MACD 막대가 내 편 부호 / 막대가 내 편으로 2봉 연속 / 빠른 선이 느린 선보다 내 편(=막대 부호라 제외하고) 빠른 선이 0 의 내 편 / 막대가 정점 뒤 줄어듦(내 편으로 되돌림 시작) / OBV 가 20봉 평균보다 내 편 / OBV 다이버전스 내 편 / 볼밴 위치가 내 편 끝(SHORT ≥ 0.9, LONG ≤ 0.1) / RSI6 내 편 끝(80/20) / CCI 내 편 끝(±150) / 거래량 1.5배.
 배우기 = 앞쪽 2/3 거래, 확인 = 뒤쪽 1/3(시간순). 배우기에서 |t|≥2 인 특징을 고르고 확인에서 같은 부호인지 센다. 종합 점수 = 고른 특징의 부호 합 → 확인에서 상위 1/3 vs 하위 1/3 차이, 주 묶음 90% 구간이 0 을 넘으면 「쓸모 있음」.
 비교 기준 = 같은 거래에서 방향만 뒤집은 값(장세 효과 확인)."""
import os, sys, json, time
import numpy as np
S = os.environ["OUTDIR"]; COST = .002
def ema(x, n):
    a = 2 / (n + 1); y = np.empty(len(x)); y[0] = x[0]
    for i in range(1, len(x)): y[i] = a * x[i] + (1 - a) * y[i - 1]
    return y
NAMES = ["막대 내 편", "막대 2봉 연속 내 편으로", "빠른 선 0의 내 편", "반대 막대 줄어듦", "OBV 평균보다 내 편", "OBV 다이버전스", "볼밴 끝", "RSI6 끝", "CCI 끝", "거래량 1.5배"]


def feats(b, sd):
    """b: 마감 봉 [t,o,h,l,c,v,q], sd +1 LONG −1 SHORT → 10개(0/1)"""
    if len(b) < 40: return [np.nan] * 10
    o, h, l, c, v = b[:, 1:6].T; f, s = ema(c, 12), ema(c, 26); m = f - s; g = ema(m, 9); H = m - g
    ob = np.concatenate([[0], np.cumsum(np.sign(np.diff(c)) * v[1:])]); w = c[-20:]; sdv = w.std() or 1e-12; pb = (c[-1] - w.mean() + 2 * sdv) / (4 * sdv)
    d = np.diff(c[-90:]); up, dn = np.maximum(d, 0), np.maximum(-d, 0); au, ad = up[:6].mean(), dn[:6].mean()
    for x, y in zip(up[6:], dn[6:]): au, ad = (au * 5 + x) / 6, (ad * 5 + y) / 6
    rs = 100 * au / max(au + ad, 1e-12); tp = (h + l + c)[-9:] / 3; md = np.abs(tp - tp.mean()).mean() or 1e-12; cci = (tp[-1] - tp.mean()) / (.015 * md)
    k = 20; pa = -np.min(l[-5:]) + np.min(l[-k - 5:-5]) if sd > 0 else np.max(h[-5:]) - np.max(h[-k - 5:-5]); oa = np.min(ob[-5:]) - np.min(ob[-k - 5:-5]) if sd > 0 else np.max(ob[-k - 5:-5]) - np.max(ob[-5:])
    e = lambda hi, lo, x: (x <= lo) if sd > 0 else (x >= hi)
    return [float(x) for x in (H[-1] * sd > 0, (H[-1] - H[-2]) * sd > 0 and (H[-2] - H[-3]) * sd > 0, m[-1] * sd > 0, H[-1] * sd < 0 and (H[-1] - H[-2]) * sd > 0, (ob[-1] - ob[-20:].mean()) * sd > 0, pa > 0 and oa > 0, e(.9, .1, pb), e(80, 20, rs), e(150, -150, cci), v[-1] > 1.5 * v[-21:-1].mean())]


def h4(b):
    k = (b[:, 0] // 14400000).astype("i8"); u, i = np.unique(k, return_index=True); out = []
    for a, z in zip(i, list(i[1:]) + [len(b)]):
        x = b[a:z]
        if len(x) == 4: out.append([x[0, 0], x[0, 1], x[:, 2].max(), x[:, 3].min(), x[-1, 4], x[:, 5].sum(), x[:, 6].sum()])
    return np.array(out) if out else np.zeros((0, 7))


def build():
    T = json.load(open(S + "/tr.json")); R = []; last = {}; miss = 0
    for x in sorted(T, key=lambda z: z[3]):
        p = f"{S}/trk/{x[0]}.npz"
        if x[15] or not os.path.exists(p): miss += not x[15]; continue
        kk = (x[1], x[2])
        if x[3] - last.get(kk, 0) < 21600: continue
        z = np.load(p); t = x[3] * 1000; m, hh, d = z["m15"], z["h1"], z["d1"]
        if len(m) < 340 or len(hh) < 60: miss += 1; continue
        last[kk] = x[3]; sd = 1 if x[2] == "LONG" else -1; cut = lambda b, ms: b[b[:, 0] + ms <= t] if len(b) else b
        a = cut(m, 900000); fu = m[len(a):]; e = x[5]
        if len(fu) < 98 or not e or abs(fu[0, 1] / e - 1) > .1: miss += 1; continue
        F = feats(a, sd) + feats(cut(hh, 3600000), sd) + feats(h4(cut(hh, 3600000)), sd) + feats(cut(d, 86400000), sd)
        def race(s):
            for b in fu[1:]:
                bad = b[3] <= e * .92 if s > 0 else b[2] >= e * 1.08; good = b[2] >= e * 1.08 if s > 0 else b[3] <= e * .92
                if bad: return 0.
                if good: return 1.
            return np.nan
        R.append([x[0], x[3], sd, sd * (fu[min(96, len(fu) - 1), 4] / e - 1) - COST, race(sd), -sd * (fu[min(96, len(fu) - 1), 4] / e - 1) - COST, float((x[9] or 0) > 0), x[9] or 0.] + F)
    print("거래", len(R), "빠짐", miss); np.save(S + "/trf.npy", np.array(R)); return np.array(R)


def main():
    R = build(); rng = np.random.default_rng(5); lab = [f"{tf} {n}" for tf in ("15분", "1시간", "4시간", "1일") for n in NAMES]
    def ci(x, w):
        u, z = np.unique(w, return_inverse=True); A, N = np.bincount(z, x), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); return np.quantile(A[ix].sum(1) / N[ix].sum(1), [.05, .95])
    for nm, sd in (("SHORT", -1), ("LONG", 1), ("둘 다", 0)):
        X = R[(R[:, 2] == sd) | (sd == 0)]; cut = X[int(len(X) * 2 / 3), 1]; a, b = X[X[:, 1] < cut], X[X[:, 1] >= cut]
        print(f"\n## {nm} {len(X)}건 · 확인 시작 {time.strftime('%m-%d', time.gmtime(cut))}")
        for t, z in (("배우기", a), ("확인", b)): print(f"  {t} {len(z)}건 24시간 {z[:,3].mean()*100:+.2f}% (방향 뒤집으면 {z[:,5].mean()*100:+.2f}%) · ±8% 이김 {np.nanmean(z[:,4])*100:.0f}% · 실제 이김 {z[:,6].mean()*100:.0f}%")
        P = []
        for k in range(40):
            v = a[:, 8 + k]; ok = np.isfinite(v); y, n = a[ok & (v == 1), 3], a[ok & (v == 0), 3]
            if min(len(y), len(n)) < 25: continue
            t = (y.mean() - n.mean()) / np.sqrt(y.var() / len(y) + n.var() / len(n)); vb = b[:, 8 + k]; yb, nb = b[vb == 1], b[vb == 0]
            if len(yb) < 10 or len(nb) < 10: continue
            P.append((t, k, len(y), (y.mean() - n.mean()) * 100, len(yb), (yb[:, 3].mean() - nb[:, 3].mean()) * 100, np.nanmean(yb[:, 4]) * 100, np.nanmean(nb[:, 4]) * 100))
        P.sort(key=lambda z: -abs(z[0])); Q = [p for p in P if abs(p[0]) >= 2]
        for t, k, n1, d1, n2, d2, w1, w2 in P[:12]: print(f"  {lab[k]:24s} t{t:+.1f} 배우기 {d1:+.2f}%p({n1}) 확인 {d2:+.2f}%p({n2}) · ±8% 이김 {w1:.0f}% vs {w2:.0f}% {'같은 부호' if d1*d2>0 else '뒤집힘'}")
        print(f"  고른 특징 {len(Q)}개 중 확인에서 같은 부호 {sum(p[3]*p[5]>0 for p in Q)}개 / 전체 {len(P)}개 중 {sum(p[3]*p[5]>0 for p in P)}개")
        if not Q: continue
        sc = lambda z: sum(np.sign(p[0]) * np.nan_to_num(z[:, 8 + p[1]]) for p in Q); g = sc(b); lo, hi = np.quantile(sc(a), [1 / 3, 2 / 3])
        for t, mk in (("점수 높음", g >= hi), ("점수 낮음", g <= lo)):
            z = b[mk]
            if len(z) > 9: c = ci(z[:, 3], z[:, 1] // 604800); print(f"  {t} {len(z)}건 24시간 {z[:,3].mean()*100:+.2f}% [{c[0]*100:+.2f}, {c[1]*100:+.2f}] ±8% 이김 {np.nanmean(z[:,4])*100:.0f}% 실제 이김 {z[:,6].mean()*100:.0f}%")


if __name__ == "__main__": main()
