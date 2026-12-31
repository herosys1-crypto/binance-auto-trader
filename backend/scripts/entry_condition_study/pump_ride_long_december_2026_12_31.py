"""강한 급등 올라타기 LONG — 한 번도 안 쓴 2026-12 자료로 확인 (2026-12-31). 공격(623be2a)에서 기준 둘(낙폭 40% · 주변 20칸/해마다 5해)을 못 넘었으므로, 통과해도 가상매매 후보까지만.
고정: 7일 저가 +100% 이상 · 7일 고점 15% 안 · RSI6 ≥ 70 · 1시간마다 · 손절 2시간 저점 · 나가기 24시간 / 2배 익절. 진입 12-01~12-30(UTC), 안 끝난 것은 마지막 가격.
통과 = 두 나가기 모두 건당 > 0 이고 같은 코인·같은 기간 LONG 아무 때나보다 좋고, 가장 많이 번 코인 하나를 빼도 > 0. 실행: get | run"""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
DD = os.path.join(E.Q.OUT, "dec15"); T0, T1 = 1796083200, 1798588800


def g(p):
    try: r = urllib.request.urlopen("https://fapi.binance.com" + urllib.parse.quote(p, safe="/?=&"), timeout=20)
    except urllib.error.HTTPError as e:
        if e.code == 400: print('시세 없음', p, flush=True); return []
        raise
    w = int(r.headers.get("X-MBX-USED-WEIGHT-1M") or 0); d = json.load(r)
    if w > 700: time.sleep(25)
    return d


def get():
    os.makedirs(DD, exist_ok=True); S = [s["symbol"] for s in g("/fapi/v1/exchangeInfo")["symbols"] if s["contractType"] in ("PERPETUAL", "") and s["quoteAsset"] == "USDT"]; hit = []
    for s in S:
        k = g(f"/fapi/v1/klines?symbol={s}&interval=1d&limit=42"); h = [float(b[2]) for b in k]; l = [float(b[3]) for b in k]; time.sleep(.06)
        if any(h[i] >= 2 * min(l[max(0, i - 8):i + 1]) for i in range(len(k)) if k[i][0] / 1000 >= T0 - 7 * 86400): hit.append(s)
    print("종목", len(S), "12월 급등", len(hit), flush=True)
    for s in hit:
        L, st = [], (T0 - 16 * 86400) * 1000
        while True:
            k = g(f"/fapi/v1/klines?symbol={s}&interval=15m&startTime={st}&limit=1500"); L += k; time.sleep(.6)
            if len(k) < 1500: break
            st = k[-1][0] + 1
        now = time.time() * 1000; z = np.array([[float(x) for x in b[:6]] + [float(b[7])] for b in L if b[6] < now]); f = g(f"/fapi/v1/fundingRate?symbol={s}&startTime={(T0-86400)*1000}&limit=1000"); np.savez(os.path.join(DD, s), z=z, ft=[x["fundingTime"] // 3600000 for x in f], fr=[float(x["fundingRate"]) for x in f]); time.sleep(.7)
    print("받음", len(hit))


def run():
    import last_peak_study_2026_12_31 as X
    E.D = os.path.join(DD, "f"); E.M.C15 = os.path.join(DD, "c"); [os.makedirs(p, exist_ok=True) for p in (E.D, E.M.C15)]; E.PS.WIN.clear(); E.C60.clear(); E.PS.months = lambda v: ["2026-12"]; out = []; nm = []
    for p in sorted(os.listdir(DD)):
        if not p.endswith(".npz"): continue
        s = p[:-4]; d = np.load(os.path.join(DD, p)); z = d["z"]; v = []
        if len(z) < 750: continue
        t = z[:, 0] / 1000; b4 = t // 14400
        for b in np.unique(b4):
            i = np.where(b4 == b)[0][-1]
            if i >= 672 and (t[i] + 900) % 14400 == 0 and z[i - 671:i + 1, 2].max() > 0 and z[i - 15:i + 1, 2].max() >= 2 * z[i - 671:i + 1, 3].min() and z[i - 95:i + 1, 6].sum() >= 1e7: x = t[i] + 900; v = v[:-1] + [[v[-1][0], x + 7 * 86400]] if v and x <= v[-1][1] else v + [[x, x + 7 * 86400]]
        if not v: continue
        pad = np.repeat(z[-1:, :6], 600, 0); pad[:, 0] = z[-1, 0] + 900000 * np.arange(1, 601); pad[:, 1:5] = z[-1, 4]; np.save(os.path.join(E.M.C15, f"{s}-2026-12.npy"), np.r_[z[:, :6], pad]); E.PS.WIN[s] = v; X.fund = lambda s, d=d: (d["ft"], d["fr"])
        if s not in E.SY: E.SY.append(s)
        E.feat(s); G = np.load(os.path.join(E.D, s + "-gr.npy"))
        if len(G): G = G[(G[:, 1] > 0) & (G[:, 2] >= T0) & (G[:, 2] < T1)]; out.append(G)
    G = np.concatenate(out); w = (G[:, 26] >= 1) & (-G[:, 25] <= .15) & (G[:, 9] >= 70); print("급등 코인", len(out), "자리", w.sum())
    for ex, nm in ((1, "24시간"), (0, "2배 익절")):
        T = E.tr(G, ex); A = T[w]; A = A[np.argsort(A[:, 2], kind="stable")]; fr = {}; k = []
        for i, x in enumerate(A):
            if x[2] >= fr.get(x[0], 0): k.append(i); fr[x[0]] = x[3]
        B = A[k]; cs = {E.SY[int(j)]: B[B[:, 0] == j, 4].sum() * 100 for j in np.unique(B[:, 0])}; o = sorted(cs, key=lambda s: -cs[s]); r = B[:, 4] * 100; ac = [E.Q.acct(B, n)[1] * 100 for n in (5, 10)]; eq = [(np.prod(1 + B[:, 4] / n) - 1) * 100 for n in (5, 10)]
        print(f"{nm}: {len(B)}건 {len(cs)}종목 평균 {r.mean():+.2f}% 중앙 {np.median(r):+.1f} 승률 {(r > 0).mean()*100:.0f}% · 같은 코인 아무 때나 {T[np.isin(T[:, 0], B[:, 0]), 4].mean()*100:+.2f} · 1등 {o[0]} 빼면 {B[B[:, 0] != E.SY.index(o[0]), 4].mean()*100:+.2f} · MAGMA 빼면 {B[B[:, 0] != (E.SY.index('MAGMAUSDT') if 'MAGMAUSDT' in E.SY else -1), 4].mean()*100:+.2f} · 이익 종목 {sum(x > 0 for x in cs.values())} · 위 {[(s, round(cs[s])) for s in o[:4]]} 아래 {[(s, round(cs[s])) for s in o[-4:]]} · 낙폭5/10 {ac[0]:.0f}/{ac[1]:.0f}%")


if __name__ == "__main__": {"get": get, "run": run}[sys.argv[1]]()
