"""폭등한 코인에서만 4시간 방향 + 15분 최고점·최저점 (2026-12-31 사장님 MAGMA 차트 「15분 포지션 진입과 4시간으로 차트로 분석해봐 진입하고 빠리고 잘 보는데」).

사전등록(돌리기 전 고정 · Claude가 정함). 신호·나가기 = trend4h_turn15m_study 와 같음(S1~S4 · T1~T3 · X1~X3 = 36칸). 바꾼 것 셋:
 ① 종목·기간 = 684종목 중 7일 저가의 2배를 넘긴 4시간봉이 마감된 뒤 7일 동안만(24시간 거래대금 1천만 USDT 이상) ② 손절 거리 최대 12% ③ 왕복 비용 0.2%.
 고르기 2021~23 100건 이상 중 건당 1등 → 확인 2024~26-11. 기준은 앞과 같음(평균·하한·해마다·방향 안 볼 때보다 좋음·계좌 10종목 수익 > 0, 낙폭 30% 이하).
 magma: 2026-12 MAGMAUSDT 를 바이낸스 공개 시세로 재현(참고 · 이 차트를 보고 고른 종목이라 증거가 아님).
주문 없음 · 연구 전용. 실행: fetch | run | magma"""
import concurrent.futures as cf, json, os, sys, time, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trend4h_turn15m_study_2026_12_31 as Q
M = Q.M; WN = os.path.join(Q.OUT, "ps_win.json"); src = open(Q.__file__, encoding="utf-8").read(); src = src[src.index("def job(a):"):src.index("def pick(")]
a = src.index("    for m in months: a_ = ts(m); inu"); b = src.index("    for a_, b_ in zip(cut, cut[1:]):"); src = src[:a] + "    for x, y in WIN[s]: inu |= (tt >= x) & (tt < y)\n" + src[b:]
for x, y in (("if ds > .06", "if ds > .12"), ("- .0014 -", "- .002 -")): assert x in src; src = src.replace(x, y)
WIN = json.load(open(WN)) if os.path.exists(WN) else {}
exec(compile(src, "pumpjob", "exec"), globals().update({k: getattr(Q, k) for k in ("MS", "M", "dt", "ts")}) or globals())
mon = M.mon


def windows():
    import last_peak_study_2026_12_31 as X
    J = X.J; t0 = J["t0"] * 3600; W = {}
    for j, s in enumerate(J["syms"]):
        o, h, l, c, q, ok = X.bars4(j, t0); q = np.nan_to_num(q); v = []
        for k in range(44, len(c)):
            if ok[k - 42:k + 1].all() and q[k - 5:k + 1].sum() >= 1e7 and h[k] >= 2 * l[k - 42:k + 1].min():
                x = t0 + (k + 1) * 14400
                if 1609459200 <= x < 1796083200 - 7 * 86400: v = v[:-1] + [[v[-1][0], x + 7 * 86400]] if v and x <= v[-1][1] else v + [[x, x + 7 * 86400]]
        if v: W[s] = v
    json.dump(W, open(WN, "w")); return W


def months(v): return sorted({m for x, y in v for m in Q.MS if Q.ts(m) < y + 6 * 86400 and mon(x - 4 * 86400) <= m})


def fetch():
    W = windows(); need = [(s, m) for s, v in W.items() for m in months(v)]
    with cf.ThreadPoolExecutor(12) as ex: R = list(ex.map(M.get, need))
    print("종목", len(W), "폭등 구간", sum(map(len, W.values())), "파일", len(need), {k: R.count(k) for k in set(R)})


def wrap(a): s, v, t0, j = a; return job((s, months(v), t0, j))


def run():
    J = json.load(open(os.environ["PANEL"] + ".json"))
    with cf.ProcessPoolExecutor(6) as ex:
        A = np.concatenate([x for x in ex.map(wrap, [(s, v, J["t0"] * 3600, J["syms"].index(s)) for s, v in WIN.items()], chunksize=4) if x is not None]); os.makedirs(os.path.join(Q.OUT, "ps"), exist_ok=True); np.save(os.path.join(Q.OUT, "ps", "t4_r.npy"), A); print("신호", len(A), "종목", len(np.unique(A[:, 0])))
        T = list(ex.map(cell2, [(a, b, c) for a in range(4) for b in (0, 1, 2, None) for c in range(3)]))
    base = {(k[0], k[2]): x for k, *x in T if k[1] is None}; T = sorted((x for x in T if x[0][1] is not None and x[1] >= 100), key=lambda x: -x[2]); print(f"칸 {len(T)} · 고르기 이익 {sum(x[2]>0 for x in T)} · 확인 이익 {sum(x[5][0]>0 for x in T)} · 상관 {np.corrcoef([x[2] for x in T],[x[5][0] for x in T])[0,1]:.2f}")
    for i, (k, ns, ms, as_, nf, (m, lo, yy), af, wr, sd) in enumerate(T):
        b = base[k[0], k[2]][4][0]; ok = [m > 0, lo > 0, min(yy) > 0, m > b, af[0] > 0 and af[1] <= .3]
        if i < 8 or sum(ok) >= 4: print(f"{'★' if i == 0 else ' '}{Q.SG[k[0]]} {Q.TR[k[1]]} {Q.EX[k[2]]}: 고르기 {ns}건 {ms:+.2f}% → 확인 {nf}건 승률 {wr:.0f}% {m:+.2f}%(하한 {lo:+.2f}) L {sd[0]:+.2f} S {sd[1]:+.2f} 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 방향무시 {b:+.2f} 계좌 연 {af[0]*100:+.0f}% 낙폭 {af[1]*100:.0f}% {[int(v) for v in ok]}{' 통과' if all(ok) else ''}")


def cell2(k): Q.OUT = os.path.join(os.environ["OUTDIR"], "ps"); return Q.cell(k)


def magma():
    import last_peak_study_2026_12_31 as X
    get = lambda p: json.load(urllib.request.urlopen("https://fapi.binance.com" + p, timeout=20)); s = "MAGMAUSDT"; now = time.time() * 1000
    k4 = [[float(x) for x in b] for b in get(f"/fapi/v1/klines?symbol={s}&interval=4h&limit=1000") if b[6] < now]; v = np.array(k4); X.bars4 = lambda j, t0: (v[:, 1], v[:, 2], v[:, 3], v[:, 4], v[:, 7], np.ones(len(v), bool)); fr = get(f"/fapi/v1/fundingRate?symbol={s}&limit=500"); X.fund = lambda s: (np.array([x["fundingTime"] // 3600000 for x in fr]), np.array([float(x["fundingRate"]) for x in fr]))
    z = np.array([[float(x) for x in b[:6]] for b in get(f"/fapi/v1/klines?symbol={s}&interval=15m&limit=1500") if b[6] < now]); pad = np.repeat(z[-1:], 600, 0); pad[:, 0] = z[-1, 0] + 900000 * np.arange(1, 601); pad[:, 1:5] = z[-1, 4]; M.C15 = os.path.join(Q.OUT, "c15mg"); os.makedirs(M.C15, exist_ok=True); np.save(os.path.join(M.C15, s + "-2026-12.npy"), np.r_[z, pad]); Q.MS.extend(["2026-12"]) if "2026-12" not in Q.MS else 0
    t1 = 1798329600; WIN[s] = [[t1, int(now / 1000)]]; A = job((s, ["2026-12"], v[0, 0] / 1000, 0)); f = lambda x: time.strftime("%d일 %H:%M", time.localtime(x)); px = {int(a / 1000): o for a, o in zip(z[:, 0], z[:, 1])}
    for k in [(a, b, c) for a in range(4) for b in (0, 1, 2) for c in range(3)]:
        B = Q.pick(A, *k); print(Q.SG[k[0]], Q.TR[k[1]], Q.EX[k[2]], f"{len(B)}건 승 {(B[:,4]>0).sum()} 합 {B[:,4].sum()*100:+.0f}% L {B[B[:,1]>0,4].sum()*100:+.0f} S {B[B[:,1]<0,4].sum()*100:+.0f}")
    for k in ((3, 0, 1), (0, 0, 1)):
        print("--", Q.SG[k[0]], Q.TR[k[1]], Q.EX[k[2]])
        for _, sd, a, b, r in Q.pick(A, *k): print("  ", "LONG " if sd > 0 else "SHORT", f(a), px.get(int(a)), "→", f(b) if b * 1000 < now else "보유 중", f"{r*100:+.1f}%")
    c, h, l = z[:, 4], z[:, 2], z[:, 3]; print("지금 15분: 종가", c[-1], "4시간 고·저(16봉)", h[-16:].max(), l[-16:].min(), "MA20", c[-20:].mean().round(3), "8h 저", l[-32:].min(), "24h 고저", h[-96:].max(), l[-96:].min(), "4h종가", v[-3:, 4])


if __name__ == "__main__": {"fetch": fetch, "run": run, "magma": magma}[sys.argv[1]]()
