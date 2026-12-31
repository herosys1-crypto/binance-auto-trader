"""움직인 크기 단계 × 다섯 지표 범위(점점 좁힘) × 손절·익절 (2026-12-31 사장님 「초극단 상승과 하락도 단계별로 구분해서 전략을 적용해줘」 「각각의 범위 안에 모두가 들어와야 포지션 진입」).
사전등록(돌리기 전 고정 · Claude가 정함). 최고점 쪽 단계 = 15분 종가가 7일 저가보다 <50·50~100·100~200·200~400·400%↑ / 최저점 쪽 = 7일 고점보다 <30·30~50·50~70·70%↑ 내림.
 범위 = 단계마다 2021~23 실제 끝에서 잰 다섯 지표의 가운데 80·60·40·20%(그 단계 실제 끝이 40곳 미만이면 쉼). 다섯 모두 들어오면 다음 15분봉 시가 진입.
 할 일 = 반대로(최고점 SHORT · 최저점 LONG) / 따라가기 × 손절 3·5·8·12% × 익절 1·2·3배, 최장 48시간. 비용 0.2% + 펀딩 · 한 종목에 하나.
 고르기 = 단계마다 2021~23 30건 이상이고 월 묶음 90% 하한 > 0 인 것 중 하한 1등, 없으면 쉼. 확인 = 2024~26 전체를 합쳐 judge 다섯 기준. 주문 없음. 실행: feat | run"""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shrink_range_study_2026_12_31 as R, pump_crash_extremes_study_2026_12_31 as E
Q = E.Q; D = os.path.join(Q.OUT, "shs"); BX = os.path.join(Q.OUT, "shs_box.json"); ED = {-1: [.5, 1, 2, 4], 1: [.3, .5, .7]}; NS = {-1: ("상승 50%↓", "상승 50~100%", "상승 100~200%", "상승 200~400%", "상승 400%↑"), 1: ("하락 30%↓", "하락 30~50%", "하락 50~70%", "하락 70%↑")}; PW = (80, 60, 40, 20)
SYM = sorted(set(E.PS.WIN) | set(E.C60))


def stage(h, l, c): return {-1: np.digitize(np.nan_to_num(c / E.roll(l, 672, np.min, np.nan) - 1), ED[-1]), 1: np.digitize(np.nan_to_num(1 - c / E.roll(h, 672, np.max, np.nan)), ED[1])}


def ends(s):
    Z = []
    for t, o, h, l, c, V, iu in R.base(s) or []:
        st = stage(h, l, c); n = len(t)
        for i in np.where(iu & (t < E.Y[3]) & (np.arange(n) >= 700) & (np.arange(n) < n - 100))[0]:
            if h[i] >= h[i - 32:i + 33].max() and l[i - 96:i].min() <= h[i] / 1.1 and l[i + 1:i + 97].min() <= h[i] * .9: Z.append((-1, st[-1][i], *V[i]))
            if l[i] <= l[i - 32:i + 33].min() and h[i - 96:i].max() >= l[i] * 1.1 and h[i + 1:i + 97].max() >= l[i] * 1.1: Z.append((1, st[1][i], *V[i]))
    return Z


def feat(s):
    import last_peak_study_2026_12_31 as X
    B = {(int(k.split("_")[0]), int(k.split("_")[1])): np.array(v) for k, v in json.load(open(BX)).items()}; j = E.SY.index(s); kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    for t, o, h, l, c, V, iu in R.base(s) or []:
        n = len(t); st = stage(h, l, c); ix = np.where(iu)[0]; ix = ix[(ix >= 700) & (ix < n - 194)]
        for e in (-1, 1):
            lv = np.full(len(ix), -1)
            for g in range(len(NS[e])):
                if (e, g) not in B: continue
                w = np.where(st[e][ix] == g)[0]
                for p in range(4): lo, hi = B[e, g][p]; lv[w[np.all((V[ix[w]] >= lo) & (V[ix[w]] <= hi), 1)]] = p
            z = lv >= 0
            if not z.any(): continue
            k0 = ix[z] + 1; W = k0[:, None] + np.arange(192); en = o[k0]; oo, hw, lw = o[W], h[W], l[W]; a = np.arange(len(k0)); cols = [np.full(len(k0), j), np.full(len(k0), e), st[e][ix[z]], lv[z], t[k0]]
            for sg in (e, -e):
                bad, good = (lw, hw) if sg > 0 else (hw, lw)
                for sl in R.SL:
                    sp = en * (1 - sg * sl); b = sg * (bad - sp[:, None]) <= 0; ks = np.where(b.any(1), b.argmax(1), 999)
                    for m in R.TP:
                        tp = en * (1 + sg * sl * m); b = sg * (good - tp[:, None]) >= 0; kt = np.where(b.any(1), b.argmax(1), 999); f = np.minimum(ks, kt); x = np.minimum(f, 191); op = oo[a, x]; px = np.where(f == 999, c[k0 + 191], np.where(ks <= kt, np.minimum(sp, op) if sg > 0 else np.maximum(sp, op), tp)); te = t[k0] + (x + 1) * 900
                        fd = cum[np.searchsorted(kf, te // 3600, "right")] - cum[np.searchsorted(kf, t[k0] // 3600 + 1)] if cum is not None else 0.; cols += [te, sg * (px / en - 1) - .002 - sg * fd]
            out.append(np.array(cols).T)
    if out: np.save(os.path.join(D, s + ".npy"), np.concatenate(out))


def pick(A, x, sg):
    T = np.c_[A[:, 0], np.full(len(A), sg), A[:, 4], A[:, 5 + 2 * x], A[:, 6 + 2 * x]]; fr = {}; k = []
    for i, (s, t, e) in enumerate(zip(T[:, 0].tolist(), T[:, 2].tolist(), T[:, 3].tolist())):
        if t >= fr.get(s, 0): k.append(i); fr[s] = e
    return T[k]


def ev(a):
    e, g = a; A = np.load(os.path.join(Q.OUT, "shs_all.npy"), mmap_mode="r"); A = np.array(A[(A[:, 1] == e) & (A[:, 2] == g)]); A = A[np.argsort(A[:, 4], kind="stable")]; res = []
    for p in range(4):
        Z = A[A[:, 3] >= p]
        for x in range(24):
            T = pick(Z, x, e if x < 12 else -e)
            if not len(T): continue
            u, v = T[T[:, 2] < E.Y[3]], T[T[:, 2] >= E.Y[3]]; lo = Q.stat(u, np.random.default_rng(1))[1] if len(u) >= 30 else -99; res.append((e, g, p, x, len(u), u[:, 4].mean() * 100 if len(u) else 0, lo, len(v), v[:, 4].mean() * 100 if len(v) else 0))
    return res


def main():
    if sys.argv[1] == "feat":
        os.makedirs(D, exist_ok=True); B = {}
        with cf.ProcessPoolExecutor(6) as ex:
            Z = np.array([y for x in ex.map(ends, SYM, chunksize=4) for y in x])
            for e in (-1, 1):
                for g, nm in enumerate(NS[e]):
                    z = Z[(Z[:, 0] == e) & (Z[:, 1] == g), 2:]; print(nm, "실제 끝", len(z), "" if len(z) < 40 else " / ".join(f"{p}%: " + " · ".join(f"{a:.1f}~{b:.1f}" for a, b in zip(np.percentile(z, 50 - p / 2, 0), np.percentile(z, 50 + p / 2, 0))) for p in (60, 20)))
                    if len(z) >= 40: B[f"{e}_{g}"] = [[list(np.percentile(z, 50 - p / 2, 0)), list(np.percentile(z, 50 + p / 2, 0))] for p in PW]
            json.dump(B, open(BX, "w")); list(ex.map(feat, SYM, chunksize=2))
        return
    A = np.concatenate([np.load(os.path.join(D, p)) for p in os.listdir(D)]); np.save(os.path.join(Q.OUT, "shs_all.npy"), A); print("자리", len(A)); L = [(e, g) for e in (-1, 1) for g in range(len(NS[e]))]; fin = []
    with cf.ProcessPoolExecutor(6) as ex: RR = list(ex.map(ev, L))
    f = lambda r: f"가운데 {PW[r[2]]}% {('LONG', 'SHORT')[(r[0] if r[3] < 12 else -r[0]) < 0]} 손절{R.SL[r[3] % 12 // 3]*100:.0f} 익절{R.SL[r[3] % 12 // 3]*R.TP[r[3] % 3]*100:.0f}"
    for (e, g), r in zip(L, RR):
        print("##", NS[e][g])
        for lab, k in (("반대로", lambda x: x < 12), ("따라가기", lambda x: x >= 12)): print("  ", lab, " | ".join(f"{PW[p]}% {np.mean([x[5] for x in z]):+.2f}({max(x[4] for x in z)})→{np.mean([x[8] for x in z]):+.2f}({max(x[7] for x in z)})" for p in range(4) for z in [[x for x in r if x[2] == p and k(x[3])]] if z))
        c = sorted([x for x in r if x[6] > 0], key=lambda x: -x[6])
        if not c: print("   → 쉼"); continue
        b = c[0]; print("   → 고름", f(b), f"21~23 {b[5]:+.2f}({b[4]} 하한 {b[6]:+.2f}) → 24~26 {b[8]:+.2f}({b[7]})"); Z = A[(A[:, 1] == e) & (A[:, 2] == g) & (A[:, 3] >= b[2])]; fin.append(pick(Z[np.argsort(Z[:, 4], kind="stable")], b[3], e if b[3] < 12 else -e))
    if fin: E.judge("단계별 전략 전체", np.concatenate(fin), E.bases(1))
    k = [x for r in RR for x in r if x[4] >= 30 and x[7] >= 30]; print("칸", len(k), "21~23 이익", sum(x[5] > 0 for x in k), "24~26 이익", sum(x[8] > 0 for x in k), "둘 다", sum(x[5] > 0 and x[8] > 0 for x in k))


if __name__ == "__main__": main()
