"""차트 모양·추세선이 도움이 되나 (2027-01-01 사장님 「우리 차트 전문가를 계속 쓰면서, QuantHarness의 좋은 점만 더해서 분석하고 활용해줘」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 판정 코드 = app/services/chart_shapes.py 그대로(도구와 시험이 같은 함수).
 자료 684종목 1시간봉 2021~2026-11. 봉 = 1시간·4시간. 24시간 거래대금 1천만 이상, 상장 60일 이상. 봉 마감에 판단, 다음 1시간봉 시가 진입.
 신호 = 모양 9가지를 위/아래로 깸(교과서대로 깬 쪽) · 지지선에서 튐 · 저항선에서 막힘 · 이중·머리어깨·깃발·V자·둥근 꼭대기/바닥 = 30가지 × 봉 2 × 범위 2(전체 / 사장님 단계 일반 3배 이상) = 120칸.
 잣대 ① 1시간봉 신호 24시간·4시간봉 신호 72시간 뒤 방향 수익(비용 0.2%+실제 펀딩비) ② ±8% 중 유리한 쪽 먼저(7일). 같은 종목·같은 신호 겹침 없음.
 고르기 2021~23: 100건 이상·평균>0·주 묶음 90% 하한>0. 확인 2024~26: 평균·하한>0, 5주 빼도>0, 5종목 빼도>0, 무작위(같은 범위·방향) 평균보다 높음 → 모두면 통과.
 실거래 1,551건: 들어간 방향과 같은 모양 신호가 최근 3봉 안에 있었나/반대였나로 나눠 앞 2/3·뒤 1/3 비교(4봉 단위). 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
H0 = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H0]; sys.path.append(os.path.join(os.path.dirname(os.path.dirname(H0)), "app", "services"))
from numpy.lib.stride_tricks import sliding_window_view as sw
from big_win_short_funding_lib import fund
import chart_shapes as CS
P = os.environ["PANEL"]; S = os.environ["OUTDIR"]; J = json.load(open(P + ".json")); T0 = J["t0"]
KS = ("박스", "상승 삼각형", "하락 삼각형", "대칭 삼각형", "상승 쐐기", "하락 쐐기", "벌어지는 모양", "상승 채널", "하락 채널")
SG = [(k + e, s) for k in KS for e, s in ((" 위로 깸", 1), (" 아래로 깸", -1))] + [("지지선에서 튐", 1), ("저항선에서 막힘", -1)] + [(n + e, s) for n in ("이중", "머리어깨", "V자", "둥근") for e, s in ((" 바닥", 1), (" 꼭대기", -1))] + [("깃발 상승", 1), ("깃발 하락", -1), ("무작위", 1), ("무작위", -1)]
IX = {x: i for i, x in enumerate(SG)}


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]; off = -T0 % 24
    if len(f) < 24 * 62: return []
    a0 = max(0, -(-(f[0] - off) // 24) * 24 + off); x = x[a0:f[-1] + 1]; n = len(x) // 24 * 24; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c)
    if not n or bad[0]: return []
    c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]
    l30 = np.full(n, np.nan); l30[719:] = sw(l, 720).min(1); h7 = np.full(n, np.nan); h7[167:] = sw(h, 168).max(1); mult = h7 / l30
    kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    for tf, st, hz in ((0, 1, 24), (1, 4, 72)):
        O, H, L, C = o[::st].tolist(), h.reshape(-1, st).max(1).tolist(), l.reshape(-1, st).min(1).tolist(), c[st - 1::st].tolist(); free = {}
        for i in range(1440 // st, n // st):
            e = (i + 1) * st
            if e + 1 >= n: break
            if cq[e] - cq[e - 24] < 1e7 or bad[e - 1] or bad[e]: continue
            g = CS.read(O[i - 50:i + 1], H[i - 50:i + 1], L[i - 50:i + 1], C[i - 50:i + 1]); sg = list(g["signals"]) if g else []
            if (e * 2654435761 + j * 40503) % 997 < 20: sg += [("무작위", 1), ("무작위", -1)]
            for z in sg:
                k = IX[z]
                if free.get(k, 0) > e: continue
                free[k] = e + hz; s = z[1]; p = o[e]; m = min(e + hz, n) - 1; r = s * (c[m] / p - 1) - .002
                if cf is not None: A, B = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + m + 1]); r -= s * (cf[B] - cf[A])
                u, d = h[e:e + 168] >= p * 1.08, l[e:e + 168] <= p * .92; iu, jd = (np.argmax(y) if y.any() else 999 for y in (u, d))
                w = np.nan if iu == jd == 999 else .5 if iu == jd else float((iu < jd) == (s > 0)); out.append((tf, k, mult[e - 1], j, (T0 + a0 + e) * 3600, r, w))
    return out


def stat(V, rng):
    if len(V) < 30: return None
    r = V[:, 5] * 100; u, z = np.unique(V[:, 4] // 604800, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (2000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .1)
    drop = lambda z, A: r[~np.isin(z, np.argsort(-A)[:5])].mean() if len(A) > 5 else -9.
    _, y = np.unique(V[:, 3], return_inverse=True); return len(r), r.mean(), lo, drop(z, A), drop(y, np.bincount(y, r)), np.nanmean(V[:, 6]) * 100


def real():
    import all_trades_chart_study_2027_01_01 as AT
    T = json.load(open(S + "/tr.json")); last = {}; R = []
    for x in sorted(T, key=lambda z: z[3]):
        p = f"{S}/trk/{x[0]}.npz"
        if x[15] or not os.path.exists(p) or x[3] - last.get((x[1], x[2]), 0) < 21600: continue
        z = np.load(p); t = x[3] * 1000; m, hh, d = z["m15"], z["h1"], z["d1"]
        if len(m) < 340 or len(hh) < 60: continue
        last[x[1], x[2]] = x[3]; s = 1 if x[2] == "LONG" else -1; cut = lambda b, ms: b[b[:, 0] + ms <= t] if len(b) else b; a = cut(m, 900000); fu = m[len(a):]; e = x[5]
        if len(fu) < 98 or not e or abs(fu[0, 1] / e - 1) > .1: continue
        v = []
        for b in (a, cut(hh, 3600000), AT.h4(cut(hh, 3600000)), cut(d, 86400000)):
            if len(b) < 53: v.append(np.nan); continue
            q = 0
            for k in range(3):
                y = b[:len(b) - k]; g = CS.read(*[y[-51:, i].tolist() for i in (1, 2, 3, 4)]); q += sum(w for _, w in g["signals"]) if g else 0
            v.append(np.sign(q) * s)
        R.append([x[3], s, 100 * (s * (fu[96, 4] / e - 1) - .002)] + v)
    R = np.array(R); print(f"\n== 실거래 {len(R)}건 · 24시간 방향 수익: 모양이 내 편 / 반대 (앞 2/3 → 뒤 1/3)")
    for nm, s in (("SHORT", -1), ("LONG", 1)):
        X = R[R[:, 1] == s]; k = X[:, 0] < X[int(len(X) * 2 / 3), 0]
        for i, tf in enumerate(("15분", "1시간", "4시간", "1일")):
            f = lambda g, sg: (lambda y: f"{y.mean():+.2f}%({len(y)})" if len(y) > 4 else f"-({len(y)})")(X[g & (X[:, 3 + i] == sg), 2]); print(f"  {nm} {tf}: 내 편 {f(k,1)} → {f(~k,1)} | 반대 {f(k,-1)} → {f(~k,-1)} | 없음 {f(k,0)} → {f(~k,0)}")


def main():
    F = S + "/shape_trades.npy"
    if not os.path.exists(F):
        with ProcessPoolExecutor(6) as ex: np.save(F, np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8"))
    R = np.load(F); R = R[(R[:, 4] >= 1609459200) & (R[:, 4] < 1796083200)]; rng = np.random.default_rng(5); sp = 1704067200
    sh = lambda q: "  -" if q is None else f"{q[0]:6d}건 {q[1]:+6.2f}% 하한{q[2]:+6.2f} 5주빼면{q[3]:+6.2f} 5종목빼면{q[4]:+6.2f} ±8%이김{q[5]:.0f}%"; np_ = nc = same = tot = 0
    for uni, mk in (("전체", R[:, 2] > 0), ("3배↑", R[:, 2] >= 3)):
        for tf in (0, 1):
            X = R[mk & (R[:, 0] == tf)]; get = lambda k, A: stat(X[(X[:, 1] == k) & ((X[:, 4] < sp) == A)], rng); ctl = {s: get(IX["무작위", s], False) for s in (1, -1)}
            print(f"\n== {uni} · {('1시간','4시간')[tf]}봉"); 
            for k, (nm, s) in enumerate(SG):
                a, b = get(k, True), get(k, False); pick = nm != "무작위" and a and a[0] >= 100 and a[2] > 0; ok = pick and b and min(b[1:5]) > 0 and b[1] > ctl[s][1]; np_ += bool(pick); nc += bool(ok)
                if nm != "무작위" and a and b: tot += 1; same += (b[1] - ctl[s][1]) * (a[1] - get(IX["무작위", s], True)[1]) > 0
                print(f"{'★통과' if ok else '고름 ' if pick else '     '} {nm:12s} {'LONG ' if s>0 else 'SHORT'} |", sh(a), "|", sh(b))
    print(f"\n고른 칸 {np_} → 통과 {nc} · 무작위 대비 부호가 두 기간 같은 칸 {same}/{tot}"); real()


if __name__ == "__main__": main()
