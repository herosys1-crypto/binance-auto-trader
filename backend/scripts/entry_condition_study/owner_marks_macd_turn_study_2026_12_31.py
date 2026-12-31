"""사장님이 MAGMA 15분 차트에 표시한 자리(파랑·보라 SHORT, 노랑 LONG)의 공통점을 규칙으로 (2026-12-31 「파란색 숏 노랑색 롱으로 분석해줘」).

사전등록(돌리기 전 고정 · Claude가 정함). 규칙은 MAGMA(2026-12) 네 자리에서만 뽑았고, 시험 자료(2021-01~2026-11)에는 그 구간이 없다.
 SHORT = 최근 2시간 안에 RSI(6) 이 기준 위 + 볼린저(20,2) 위쪽 5% 안까지 감 · MACD(12,26,9) 막대가 최근 8시간에서 가장 길어진 뒤 2봉 연속 줄어듦(아직 양수). LONG 은 정반대.
 기준: A = 80 / 35(네 자리 모두 맞음) · B = 85 / 25(더 극단)
 손절 = 최근 2시간 고점(저점) 0.5% 밖(최대 35%, 넘으면 안 들어감). 나가기: E1 반대 신호(A 기준)에서 갈아탐 · E2 손절폭 2배 익절 · 최장 5일.
 대상 = 7일에 2배 넘게 오른 뒤 7일(폭등 구간). 다음 15분봉 시가 진입 · 왕복 0.2% + 실제 펀딩 · 한 종목에 하나 · 계좌 동시 10종목.
 비교 R = 같은 구간에서 같은 수·같은 방향·같은 손절폭으로 아무 때나.
 판정: 4칸(A·B × E1·E2) 각각 2021~23 과 2024~26 **둘 다** 평균 > 0 · R 보다 좋음 · 합쳐서 월 묶음 90% 하한 > 0 · 해마다(2024~26) 이익 · 계좌 수익 > 0 이고 낙폭 40% 이하. LONG·SHORT 도 따로 적는다.
주문 없음 · 연구 전용. 실행: run | magma"""
import concurrent.futures as cf, json, os, sys, time, urllib.request
import numpy as np
from scipy.signal import lfilter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_swing15m_study_2026_12_31 as PS
Q, M = PS.Q, PS.M; SW = np.lib.stride_tricks.sliding_window_view
ema = lambda x, n: lfilter([2 / (n + 1)], [1, 2 / (n + 1) - 1], x, zi=[x[0] * (1 - 2 / (n + 1))])[0]
roll = lambda x, n, f, z: np.r_[np.full(n - 1, z), f(SW(x, n), 1)]


def signals(h, l, c):
    d = np.diff(c, prepend=c[0]); r = 100 - 100 / (1 + ema(np.maximum(d, 0), 11) / np.maximum(ema(np.maximum(-d, 0), 11), 1e-15)); m = ema(c, 12) - ema(c, 26); hs = m - ema(m, 9); b = roll(c, 20, np.mean, np.nan); sd = roll(c, 20, np.std, np.nan); pb = np.nan_to_num((c - b + 2 * sd) / np.maximum(4 * sd, 1e-15), nan=.5); out = {}
    for sd_, x, hi, y in ((-1, hs, {"A": r >= 80, "B": r >= 85}, pb >= .95), (1, -hs, {"A": r <= 35, "B": r <= 25}, pb <= .05)):
        top = roll(x, 32, np.max, np.inf); pk = np.r_[False, False, x[:-2] >= top[:-2]] & (x > 0); turn = pk & np.r_[False, False, (x[1:-1] < x[:-2]) & (x[2:] < x[1:-1])]; bb = roll(y * 1., 8, np.max, 0) > 0
        for k, z in hi.items(): out[k, sd_] = turn & bb & (roll(z * 1., 8, np.max, 0) > 0)
    return out


def job(a, live=None):
    import last_peak_study_2026_12_31 as X
    s, v, j = a; P = [np.load(p) for m in PS.months(v) if os.path.exists(p := os.path.join(M.C15, f"{s}-{m}.npy"))] if live is None else [live]
    if not P: return []
    r = np.concatenate(P); r = r[np.argsort(r[:, 0])]; tt = (r[:, 0] / 1000).astype("i8"); cut = np.r_[0, np.where(np.diff(tt) != 900)[0] + 1, len(tt)]; kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; R = []; rng = np.random.default_rng(j)
    for a_, b_ in zip(cut, cut[1:]):
        if b_ - a_ < 700: continue
        t = tt[a_:b_]; o, h, l, c = r[a_:b_, 1:5].T; n = len(t); iu = np.zeros(n, bool)
        for x, y in v: iu |= (t >= x) & (t < y)
        G = signals(h, l, c); hh, ll = roll(h, 8, np.max, np.nan), roll(l, 8, np.min, np.nan); W = np.where(iu[200:n - 482])[0] + 200
        if not len(W): continue

        def trade(i, sd, ex, ds=None):
            en = o[i + 1]; ds = ds or ((hh[i] * 1.005 / en - 1) if sd < 0 else 1 - ll[i] * .995 / en)
            if not .003 < ds <= .35: return None
            st = en * (1 - sd * ds); e = i + 481; k0 = i + 1; b = np.where(l[k0:e] <= st if sd > 0 else h[k0:e] >= st)[0]; ks = k0 + b[0] if len(b) else e
            if ex == "E2": q = en * (1 + 2 * sd * ds); b = np.where(h[k0:e] >= q if sd > 0 else l[k0:e] <= q)[0]; kt = k0 + b[0] if len(b) else e; px = q
            else: b = np.where(G["A", -sd][k0:e])[0]; kt = k0 + b[0] if len(b) else e; px = o[kt + 1] if kt < e else None
            if q_ := (ks <= kt and ks < e): k, px = ks, (min(st, o[ks]) if sd > 0 else max(st, o[ks]))
            elif kt < e: k = kt
            else: k = e - 1; px = c[k]
            fd = cum[np.searchsorted(kf, (t[k] + 899) // 3600, "right")] - cum[np.searchsorted(kf, t[k0] // 3600 + 1)] if cum is not None else 0.
            return t[k0], t[k] + 900, sd * (px / en - 1) - .002 - sd * fd, ds, en, px
        for gi, g in enumerate("AB"):
            S = sorted([(i, sd) for sd in (1, -1) for i in np.where(G[g, sd] & iu)[0] if 200 <= i < n - 482])
            for ei, ex in enumerate(("E1", "E2")):
                fr = 0
                for i, sd in S:
                    if t[i + 1] < fr: continue
                    z = trade(i, sd, ex)
                    if z is None: continue
                    fr = z[1]; R.append((j, sd, z[0], z[1], z[2], gi * 2 + ei, 0, z[4], z[5]))
                    if live is None and (y := trade(int(rng.choice(W)), sd, ex, z[3])): R.append((j, sd, y[0], y[1], y[2], gi * 2 + ei, 1, 0, 0))
    return R


def run():
    J = json.load(open(os.environ["PANEL"] + ".json"))
    with cf.ProcessPoolExecutor(6) as ex: A = np.array([y for x in ex.map(job, [(s, v, J["syms"].index(s)) for s, v in PS.WIN.items()], chunksize=4) for y in x])
    rng = np.random.default_rng(1)
    for q in range(4):
        B = A[(A[:, 5] == q) & (A[:, 6] == 0)]; B = B[np.argsort(B[:, 2], kind="stable")]; N = A[(A[:, 5] == q) & (A[:, 6] == 1)]; m = lambda z, f=slice(None): z[f, 4].mean() * 100; a, b = B[:, 2] < Q.S1, B[:, 2] >= Q.S1; na, nb = N[:, 2] < Q.S1, N[:, 2] >= Q.S1; _, lo, _ = Q.stat(B, rng); _, _, yy = Q.stat(B[b], rng); ac = Q.acct(B); r = np.sort(B[:, 4])[::-1]
        ok = [m(B, a) > 0 and m(B, b) > 0, m(B, a) > m(N, na) and m(B, b) > m(N, nb), lo > 0, min(yy) > 0, ac[0] > 0 and ac[1] <= .4]
        print(f"{'AB'[q // 2]} {('E1 갈아탐', 'E2 2배')[q % 2]}: 21~23 {a.sum()}건 {m(B, a):+.2f}%(무작위 {m(N, na):+.2f}) | 24~26 {b.sum()}건 {m(B, b):+.2f}%(무작위 {m(N, nb):+.2f}) 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} | 하한 {lo:+.2f} 승률 {(r > 0).mean()*100:.0f}% 이길때 {r[r > 0].mean()*100:+.1f} 질때 {r[r <= 0].mean()*100:+.1f} 상위1%빼면 {r[len(r)//100:].mean()*100:+.2f} | LONG {m(B, B[:, 1] > 0):+.2f}({(B[:,1]>0).sum()}) SHORT {m(B, B[:, 1] < 0):+.2f}({(B[:,1]<0).sum()}) | 계좌 연 {ac[0]*100:+.0f}% 낙폭 {ac[1]*100:.0f}% {[int(v) for v in ok]}{' 통과' if all(ok) else ''}")


def magma():
    import last_peak_study_2026_12_31 as X
    get = lambda p: json.load(urllib.request.urlopen("https://fapi.binance.com" + p, timeout=20)); s = "MAGMAUSDT"; now = time.time() * 1000; fr = get(f"/fapi/v1/fundingRate?symbol={s}&limit=500"); X.fund = lambda s: (np.array([x["fundingTime"] // 3600000 for x in fr]), np.array([float(x["fundingRate"]) for x in fr]))
    z = np.array([[float(x) for x in b[:6]] for b in get(f"/fapi/v1/klines?symbol={s}&interval=15m&limit=1500") if b[6] < now]); pad = np.repeat(z[-1:], 600, 0); pad[:, 0] = z[-1, 0] + 900000 * np.arange(1, 601); pad[:, 1:5] = z[-1, 4]; f = lambda x: time.strftime("%d일 %H:%M", time.localtime(x))
    R = job((s, [[1798329600, int(now / 1000)]], 0), np.r_[z, pad])
    for q in (0, 1): B = [x for x in R if x[5] == q]; print(("갈아탐", "2배 익절")[q], len(B), "건 합", f"{sum(x[4] for x in B)*100:+.0f}%"); [print("  ", "LONG " if x[1] > 0 else "SHORT", f(x[2]), f"{x[7]:.4g} →", f(x[3]) if x[3] * 1000 < now else "보유 중", f"{x[8]:.4g} {x[4]*100:+.1f}%") for x in B]


if __name__ == "__main__": {"run": run, "magma": magma}[sys.argv[1]]()
