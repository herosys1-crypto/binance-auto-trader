"""큰손(상위 트레이더)·미결제약정·거래소 지갑 입출금이 다음 며칠의 수익을 알려 주나 (2026-12-30 사장님 「학습과 차트분석 그리고 심볼코인의 주요지갑의 움직음등등 도 파악해서 할수 있으면 참고할수 있게 해줘」)

사전등록(자료를 보기 전 고정 · Claude가 정함)
 자료 A: data.binance.vision 일별 metrics(5분마다) 2021-12-01~2026-11-30 — 상위 트레이더(증거금 상위 20%) 포지션·계정 비율, 전체 계정 비율, 미결제약정, 체결 주도 비율.
   하루 값 = 그날 마지막 줄(체결 주도는 하루 평균). 종목 = 그날까지 30일 거래대금 중앙값 상위 60(상장폐지 포함). 하루가 끝난 뒤 다음 날 시가에 산다.
 신호 7개(값이 큰 5분의 1 과 작은 5분의 1 을 맞세움, 같은 금액 LONG/SHORT · 자료 있는 종목 30개 이상일 때만):
   W1 상위 포지션 비율(로그)의 30일 표준점수 · W2 그 비율의 7일 변화 · W3 상위 포지션 − 전체 계정(로그 차)의 30일 표준점수 · W4 전체 계정 비율의 30일 표준점수
   W5 미결제약정 7일 변화 · W6 체결 주도 비율 7일 평균의 30일 표준점수 · W7 미결제약정 7일 변화 × 가격 7일 방향(부호)
 보유 1·3·7일(겹쳐 나눠 듦) → 21칸. 방향(큰 쪽 LONG 인지 SHORT 인지)은 2022~2023 에서만 정한다. 비용 0.10%(거래액 한쪽마다) · 실제 펀딩.
 고르기 = 2022~2023 비용 뒤 샤프 상위 3칸(샤프 ≥ 0.7 인 것만). 확인 = 2024-01~2026-11.
 쓸 만함 = 확인 구간에서 ① 샤프 ≥ 0.7 ② 2024·2025·2026 모두 이익 ③ 비용 0.20% 에서도 이익 ④ 8개 묶음에 9번째로 더했을 때(각각 변동성 15%로 맞춰 평균) 묶음 샤프가 오름.
   21칸을 봤으므로 확인 구간 t값 ≥ 2 도 함께 적는다.
 자료 B: CoinMetrics 공개 자료 BTC·ETH 거래소 지갑 하루 순유입 ÷ 최근 365일 평균 총이동량. 하루 늦게 나오므로 d 날 값은 d+2 날 시가부터 쓴다.
   신호 = 순유입 7일 합의 180일 표준점수. 규칙 = 순유출(점수 < −0.5)이면 LONG · 순유입(> +0.5)이면 (가)현금 (나)SHORT. 자산 2 × 규칙 2 = 4칸 · 고르기 2018~2021 · 확인 2022~2026-11.
   쓸 만함 = 그냥 들고 있기보다 샤프가 높고 낙폭이 작음 — 두 구간 모두.
주문 없음 · 연구 전용. OUTDIR = bundle_T.npz 와 내려받은 요약(metrics_day.npz)을 두는 폴더.  실행: … fetch → … run"""
import io, json, os, sys, threading, time, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_six_logics_study_2026_12_27 as M

OUT = os.environ["OUTDIR"]; z = np.load(os.path.join(OUT, "bundle_T.npz"), allow_pickle=True)
T, O, C, bar, cb, syms = (z[k] for k in ("T", "O", "C", "bar", "cb", "syms")); N, m = O.shape
D0 = np.datetime64("1970-01-01") + M.A0; DAYS = D0 + np.arange(N); ix = lambda s: int((np.datetime64(s) - D0).astype(int))      # noqa: E731
A, SP, Z = ix("2022-01-01"), ix("2024-01-01"), ix("2026-12-01")
URL = "https://data.binance.vision/data/futures/um/daily/metrics/{0}/{0}-metrics-{1}.zip"; FILE = os.path.join(OUT, "metrics_day.npz")


def universe():
    P = M.daily(); a = M.A0 - P["t0"]; assert list(P["syms"]) == list(syms); Q = P["Q"][a:a + N]; U = np.zeros((N, m), bool)
    for i in range(31, N):                                        # i 날 시가에 아는 것 = i-1 날까지
        w = Q[i - 30:i]; ok = np.isfinite(w).all(0) & np.isfinite(O[i]); q = np.where(ok, np.median(np.nan_to_num(w), 0), -1); top = np.argsort(-q)[:60]; U[i, top[q[top] > 0]] = True
    return U


def one(a):
    s, d = a
    for k in range(4):
        try:
            raw = urllib.request.urlopen(URL.format(s, d), timeout=20).read(); zf = zipfile.ZipFile(io.BytesIO(raw)); L = zf.read(zf.namelist()[0]).decode().splitlines(); h = L[0].split(",")
            R = sorted(x.split(",") for x in L[1:] if x.startswith(d)); f = lambda r, c: float(r[h.index(c)] or "nan")      # noqa: E731
            e = R[-1]; tk = [f(r, "sum_taker_long_short_vol_ratio") for r in R]
            return [f(e, "sum_open_interest"), f(e, "sum_toptrader_long_short_ratio"), f(e, "count_long_short_ratio"), float(np.nanmean(tk)) if tk else np.nan, f(e, "count_toptrader_long_short_ratio")]
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(1 + 2 * k)
        except Exception:  # noqa: BLE001
            time.sleep(1 + 2 * k)
    return "ERR"


def fetch():
    X = np.full((N, m, 5), np.nan); done = np.zeros((N, m), bool)
    if os.path.exists(FILE): q = np.load(FILE); X, done = q["X"], q["done"]
    U = universe(); W = np.zeros((N, m), bool)
    for j in range(m):
        for i in np.where(U[:, j])[0]: W[max(0, i - 40):i, j] = True
    W &= np.isfinite(C) & ~done; W[:ix("2021-12-01")] = False; W[Z:] = False
    todo = [(i, j) for i, j in zip(*np.where(W))]; print("받을 것", len(todo), flush=True); t0 = time.time(); lk = threading.Lock(); st = {"n": 0, "404": 0, "err": 0}

    def go(ij):
        r = one((str(syms[ij[1]]), str(DAYS[ij[0]])))
        with lk:
            st["n"] += 1
            if r == "ERR": st["err"] += 1; return
            done[ij] = True
            if r is None: st["404"] += 1
            else: X[ij] = r
    LIM = float(os.environ.get("SEC", 3000))
    with ThreadPoolExecutor(32) as ex:
        for k in range(0, len(todo), 4000):
            list(ex.map(go, todo[k:k + 4000])); np.savez_compressed(FILE, X=X, done=done); print(st, round(time.time() - t0), "초", flush=True)
            if time.time() - t0 > LIM: break


def zs(x, w=30):
    r = np.full(x.shape, np.nan)
    for i in range(w, len(x)):
        y = x[i - w:i + 1]; n = np.isfinite(y).sum(0); s = np.nanstd(y, 0); r[i] = np.where((n >= 25) & (s > 1e-9), (y[-1] - np.nanmean(y, 0)) / np.where(s > 0, s, 1), np.nan)
    return r


def chg(x, k):
    r = np.full(x.shape, np.nan); r[k:] = x[k:] - x[:-k]; return r


def book(F, h, U):
    """F[i-1] 을 보고 i 날 시가부터 h 일 — h 묶음으로 나눠 든 비중(합 |w| = 1)."""
    W = np.zeros((N, m))
    for i in range(A - h, Z):
        f = np.where(U[i], F[i - 1], np.nan); g = np.where(np.isfinite(f))[0]
        if len(g) < 30: continue
        o = g[np.argsort(f[g], kind="stable")]; q = len(g) // 5; k = min(Z, i + h); W[i:k, o[-q:]] += .5 / q / h; W[i:k, o[:q]] -= .5 / q / h
    return np.where(np.isfinite(O), W, 0)


def pnl(W, c):
    nx = np.vstack([O[1:], O[-1:]]); x = np.nan_to_num(np.where(np.isfinite(nx), nx, C) / O - 1); f = np.where(cb > 0, bar, 0); t = np.abs(np.diff(W, axis=0, prepend=np.zeros((1, m)))).sum(1)
    return (W * x - W * f).sum(1) - c * t


def sh(r): return float(r.mean() / r.std() * 365 ** .5) if r.std() > 0 else 0.0
def dd(r): e = np.cumprod(1 + r); return float((1 - e / np.maximum.accumulate(e)).max())


def vt(r, tgt=.15):
    k = np.zeros(len(r))
    for i in range(90, len(r)): s = r[i - 90:i].std() * 365 ** .5; k[i] = min(3, tgt / s) if s > 0 else 0
    return r * k


def run():
    q = np.load(FILE); X = np.where(q["X"] > 0, q["X"], np.nan); U = universe(); lg = np.log(X); oi, top, al, tk = (lg[:, :, k] for k in range(4)); p7 = chg(np.log(C), 7)
    print("칸 채움(상위 60, 2022~)", round(float(np.isfinite(top[A - 1:Z - 1][U[A:Z]]).mean()), 3)); tk7 = np.full(tk.shape, np.nan)
    for i in range(6, N): tk7[i] = np.nanmean(tk[i - 6:i + 1], 0)
    F = {"W1 상위 포지션": zs(top), "W2 상위 7일 변화": chg(top, 7), "W3 상위−전체": zs(top - al), "W4 전체 계정": zs(al), "W5 미결제 7일": chg(oi, 7), "W6 체결 주도": zs(tk7), "W7 미결제×가격": chg(oi, 7) * np.sign(p7)}
    R = []
    for nm, f in F.items():
        for h in (1, 3, 7):
            W = book(f, h, U); g = 1 if pnl(W, 0)[A:SP].mean() > 0 else -1; r, r2, r0 = pnl(g * W, .001), pnl(g * W, .002), pnl(g * W, 0); R.append((sh(r[A:SP]), nm, h, g, r, r2, r0))
    R.sort(key=lambda x: -x[0]); base = pnl(T, .001); Y = [("2024", SP, ix("2025-01-01")), ("2025", ix("2025-01-01"), ix("2026-01-01")), ("2026", ix("2026-01-01"), Z)]
    print("| 신호 | 보유 | 큰 쪽 | 고르기 샤프 | 확인 비용0 | 확인 0.10% | 0.20% | t | 낙폭 | 24/25/26 % |")
    for s, nm, h, g, r, r2, r0 in R:
        v = r[SP:Z]; print(f"| {nm} | {h} | {'LONG' if g > 0 else 'SHORT'} | {s:.2f} | {sh(r0[SP:Z]):.2f} | {sh(v):.2f} | {sh(r2[SP:Z]):.2f} | {v.mean() / v.std() * len(v) ** .5:.1f} | {dd(v) * 100:.0f}% | " + "/".join(f"{r[a:b].sum() * 100:+.0f}" for _, a, b in Y) + " |")
    print("묶음 확인 샤프", round(sh(base[SP:Z]), 2)); b = vt(base)
    for s, nm, h, g, r, r2, r0 in R[:3]:
        w = vt(r); mix = (8 * b + w) / 9; ok = [s >= .7, sh(r[SP:Z]) >= .7, all(r[a:c].sum() > 0 for _, a, c in Y), r2[SP:Z].sum() > 0, sh(mix[SP:Z]) > sh(b[SP:Z])]
        print("고른 칸", nm, h, "묶음과 상관", round(float(np.corrcoef(b[SP:Z], w[SP:Z])[0, 1]), 2), "묶음 샤프", round(sh(b[SP:Z]), 3), "→", round(sh(mix[SP:Z]), 3), ok, "통과" if all(ok) else "탈락")
    chain()


def chain():
    for s in ("btc", "eth"):
        rows, u = [], f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets={s}&metrics=FlowInExNtv,FlowOutExNtv,PriceUSD&frequency=1d&start_time=2016-06-01&end_time=2026-11-30&page_size=10000"
        while u: d = json.load(urllib.request.urlopen(u, timeout=60)); rows += d["data"]; u = d.get("next_page_url")
        rows = sorted((r for r in rows if all(r.get(k) for k in ("FlowInExNtv", "FlowOutExNtv", "PriceUSD"))), key=lambda r: r["time"]); t = np.array([r["time"][:10] for r in rows]); i_, o_, p = (np.array([float(r[k]) for r in rows]) for k in ("FlowInExNtv", "FlowOutExNtv", "PriceUSD"))
        n = len(p); S = np.zeros(n); tot = np.array([(i_ + o_)[max(0, k - 364):k + 1].mean() for k in range(n)]); f7 = np.array([(i_ - o_)[max(0, k - 6):k + 1].sum() / tot[k] for k in range(n)])
        for k in range(180, n): y = f7[k - 179:k + 1]; S[k] = (y[-1] - y.mean()) / y.std()
        ret = np.append(p[1:] / p[:-1] - 1, 0)                    # PriceUSD = 그날 끝 가격 → d 끝에서 d+1 끝
        for nm, lo in (("현금", 0), ("SHORT", -1)):
            pos = np.zeros(n); pos[1:] = np.where(S[:-1] < -.5, 1, np.where(S[:-1] > .5, lo, 0)); pos[:182] = 0; r = pos * ret - .001 * np.abs(np.diff(pos, prepend=0))
            for tag, a, b in (("2018~21", "2018-01-01", "2022-01-01"), ("2022~26", "2022-01-01", "2026-12-01")):
                g = (t >= a) & (t < b); print(s, "순유입이면", nm, tag, "샤프", round(sh(r[g]), 2), "낙폭", round(dd(r[g]) * 100), "| 들고 있기", round(sh(ret[g]), 2), round(dd(ret[g]) * 100))


if __name__ == "__main__": {"fetch": fetch, "run": run, "chain": chain}[sys.argv[1]]()
