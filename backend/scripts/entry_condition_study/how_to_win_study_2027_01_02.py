"""이길 방법 (2027-01-02 사장님 「이길 방법을 찾아줘」) — 10번 중 7번 지는 3·4번째 LONG 을 덜 지게 하고, 통과한 전략을 묶어 이기는 달을 늘릴 수 있나.

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 주문 없음.
 A 나오는 방법 8가지 × fc_l3 · fc_l4 (진입은 Fix 610 그대로, 손절 25, 최대 14일, 비용 0.2%+펀딩, 같은 봉이면 손절 먼저, 그 봉에서 올린 손절은 다음 봉부터):
   절반을 +25 / +50 에 팔고 나머지는 원래대로 · 같은 것에 나머지 손절을 본전으로 · +30 뒤 본전 손절 · +50 뒤 고점에서 25% 추적 · 전량 +15 · 전량 +25
   「이기는 방법」 = 두 기간 모두 이긴 비율이 기준보다 10%p 이상 높고, 평균>0, 주 묶음 90% 하한>0. 평균이 기준보다 얼마나 줄었는지도 함께 적는다.
 B 묶기: 지금 팀(Fix 608 = 606 단기 + 607 중기 + 603 묶음)에 609(차트 모양 2개) · 610(3·4번째 LONG)을 거래마다 2%, 무리마다 동시 10개로 더한다.
   「도움」 = 21-07~23 과 24~26-11 모두 샤프가 팀보다 높고, 이긴 달 비율이 낮아지지 않고, 낙폭이 3%p 넘게 커지지 않음.
   건당 2% 더 나쁜 체결에서도 24~26 수익>0 인지 본다. 606·607·609·610 은 모두 24~26 을 보고 통과시킨 것이라 숫자가 부풀어 있다 → 판정은 가상매매로."""
import os, sys, json, time, pickle, calendar
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE]
import fail_count_long_parity_2027_01_02 as Q
M, F610 = Q.M, Q.F; P, J, T0 = M.P, M.J, M.T0; OUT = os.environ["OUTDIR"]; SP = 1704067200
EX = ["기준", "절반+25", "절반+50", "절반+25·나머지 본전", "절반+50·나머지 본전", "+30 뒤 본전", "+50 뒤 추적25", "전량+15", "전량+25"]


def leave(o, h, l, c, tp, kind):
    """[(비중, 가격, 봉)]"""
    p = o[0]; stop = .75 * p; out = []; w = 1.; pk = p; half = {1: 1.25, 2: 1.5, 3: 1.25, 4: 1.5}.get(kind); take = p * {7: 1.15, 8: 1.25}.get(kind, 1 + tp)
    for i in range(len(c)):
        if l[i] <= stop: return out + [(w, min(stop, o[i]) if i else stop, i)]
        if i:
            if half and w == 1. and h[i] >= half * p:
                out.append((.5, half * p, i)); w = .5
                if kind in (3, 4): stop = p
            if h[i] >= take: return out + [(w, take, i)]
        pk = max(pk, h[i])
        if kind == 5 and pk >= 1.3 * p: stop = p
        if kind == 6 and pk >= 1.5 * p: stop = max(stop, .75 * pk)
    return out + [(w, c[-1], len(c) - 1)]


def l610(j):
    cap = []; orig = F610.walk; F610.walk = lambda *a: cap.append(orig(*a)) or cap[-1]
    try: Q.one(j)
    finally: F610.walk = orig
    if not cap: return []
    L = [e for e in cap[0]["events"] if e["kind"] == "close" and e["mode"] != "fc_s"]
    if not L: return []
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); ok = np.isfinite(x[:, 3]); c = x[np.maximum.accumulate(np.where(ok, np.arange(len(x)), np.where(ok)[0][0])), 3]; o, h, l = (np.where(ok, x[:, k], c) for k in range(3)); kf, rf = M.fund(J["syms"][j]); out = []
    for e in L:
        a = e["entry_t"] // 3_600_000 - T0; z = min(a + 336, int(np.where(ok)[0][-1]) + 1); r = []
        for k in range(len(EX)):
            v = -.2
            for w, px, m in leave(o[a:z], h[a:z], l[a:z], c[a:z], F610.LEGS[e["mode"]].tp, k): u, q = np.searchsorted(kf, [a + T0 + 1, a + T0 + m + 1]) if len(kf) else (0, 0); v += 100 * w * (px / o[a] - 1 - (rf[u:q].sum() if len(kf) else 0))
            r.append(v)
        out.append((e["mode"], J["syms"][j], e["entry_t"] // 1000, e["end"] // 1000, r))
    return out


def l609(j):
    import shape_follow_parity_2027_01_01 as R
    return [(k[0], J["syms"][j], k[1], k[1] + R.F.RULES[k[0]].hold * 3600, v * 100) for k, v in R.one(j)[1].items()]


def low(r, t, rng):
    z = np.unique(t // 604800, return_inverse=True)[1]; A, N = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(A), (3000, len(A))); return np.quantile(A[ix].sum(1) / N[ix].sum(1), .1)


def main():
    fn = OUT + "/win_trades.pkl"
    if not os.path.exists(fn):
        n = range(len(J["syms"]))
        with ProcessPoolExecutor(6) as ex: a = ex.map(l610, n, chunksize=4); b = ex.map(l609, n, chunksize=4); pickle.dump(([y for x in a for y in x], [y for x in b for y in x]), open(fn, "wb"))
    A, B = pickle.load(open(fn, "rb")); rng = np.random.default_rng(8)
    for m in ("fc_l3", "fc_l4"):
        X = [y for y in A if y[0] == m and 1609459200 <= y[2] < 1796083200]; t = np.array([y[2] for y in X]); R = np.array([y[4] for y in X]); print("\n## A", m, "21~23", (t < SP).sum(), "24~26", (t >= SP).sum())
        for k, nm in enumerate(EX):
            q = [(R[g, k].mean(), np.mean(R[g, k] > 0) * 100, low(R[g, k], t[g], rng), np.median(R[g, k])) for g in (t < SP, t >= SP)]; b0 = [np.mean(R[g, 0] > 0) * 100 for g in (t < SP, t >= SP)]
            print(f"  {'★이김' if k and all(x[0]>0 and x[2]>0 and x[1]>=b+10 for x,b in zip(q,b0)) else '     '} {nm:14s} " + " | ".join(f"평균 {x[0]:+5.1f} 이김 {x[1]:.0f}% 하한 {x[2]:+5.1f} 가운데 {x[3]:+5.1f}" for x in q))
    import bundle_money_plan_study_2026_12_31 as G
    X = pickle.load(open(OUT + "/team_trades.pkl", "rb")); u = G.run(np.ones(G.N)); D = [str(d)[:10] for d in G.DAYS]; d0 = calendar.timegm(time.strptime(D[0], "%Y-%m-%d")) // 86400; n = G.N; pan = np.load(P, mmap_mode="r"); ix = {s: i for i, s in enumerate(J["syms"])}
    X["609"] = [(s, 1, b, e, r / 100, None) for _, s, b, e, r in B]; X["610"] = [(s, 1, b, e, r[0] / 100, None) for _, s, b, e, r in A]
    def book(V, f, hurt=0.):
        r = np.zeros(n); op = []
        for s, sd, b, e, v, px in sorted(V, key=lambda t: t[2]):
            a, z = int(b // 86400) - d0, int(e // 86400) - d0
            if a < 0 or z >= n: continue
            op = [q for q in op if q >= a]
            if len(op) >= 10: continue
            op.append(z)
            if px is None: h = int(b // 3600) - T0; px = float(pan[h, ix[s], 0]) if 0 <= h < len(pan) else np.nan
            w = [0.]
            for d in range(a, z): c = float(pan[(d + d0 + 1) * 24 - 1 - T0, ix[s], 3]); y = sd * (c / px - 1); w.append(y if np.isfinite(y) else w[-1])
            r[a:z + 1] += f * np.diff(w + [v - hurt])
        return r
    mon = np.array([d[:7] for d in D]); E = min(n - 1, D.index("2026-11-16")); PR = ((D.index("2021-07-01"), D.index("2024-01-01")), (D.index("2024-01-01"), E))
    def st(r, a, b):
        x = r[a:b]; e = np.cumprod(1 + x); mm = np.array([np.prod(1 + x[mon[a:b] == m]) - 1 for m in np.unique(mon[a:b])]); q = [np.prod(1 + mm[i:i + 3]) - 1 for i in range(0, len(mm), 3)]; return e[-1] ** (365 / len(x)) - 1, 1 - (e / np.maximum.accumulate(np.r_[1, e])[1:]).min(), x.mean() / x.std() * 365 ** .5, np.mean(mm > 0), mm.min(), np.mean(np.array(q) > 0)
    sh = lambda q: f"연 {q[0]*100:+6.1f}% 낙폭 {q[1]*100:4.1f}% 샤프 {q[2]:.2f} 이긴 달 {q[3]*100:.0f}% 최악 달 {q[4]*100:+.1f}% 이긴 분기 {q[5]*100:.0f}%"
    K = {k: book(X[k], .02) for k in X}; team = u + K["단기"] + K["중기"]; b0 = [st(team, *p) for p in PR]; print("\n## B 한 계좌에 묶기 (거래마다 2%)")
    for nm, r in (("묶음만", u), ("606만", K["단기"]), ("607만", K["중기"]), ("609만", K["609"]), ("610만", K["610"]), ("팀(608)", team), ("팀+609", team + K["609"]), ("팀+610", team + K["610"]), ("팀+609+610", team + K["609"] + K["610"])):
        q = [st(r, *p) for p in PR]; good = nm.startswith("팀+") and all(x[2] > b[2] and x[3] >= b[3] and x[1] <= b[1] + .03 for x, b in zip(q, b0)); print(f"  {'★도움' if good else '     '} {nm:10s} " + " | ".join(map(sh, q)))
    H = {k: book(X[k], .02, .02) for k in X}; print("   건당 2% 더 나쁨 · 팀+609+610", " | ".join(sh(st(u + sum(H.values()), *p)) for p in PR))
    MM = np.array([[np.prod(1 + r[mon == m]) - 1 for m in np.unique(mon[PR[0][0]:E])] for r in (u, K["단기"], K["중기"], K["609"], K["610"])]); print("   달 수익 상관(묶음·606·607·609·610)\n", np.corrcoef(MM).round(2))


if __name__ == "__main__": main()
