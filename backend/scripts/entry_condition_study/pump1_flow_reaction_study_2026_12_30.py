"""1번(급등 정점 SHORT) 진입·보유 종목을 「실자료」로 대처하면 나아지나 (2026-12-30 사장님 「자동매매가 가능한 종목과 자동매매 진입한 심볼코인은 실자료를 분석해서 대처하고 싶어」)

사전등록(자료를 붙여 보기 전 고정 · Claude가 정함)
 거래 = pump1_live_exact_2026_12_23.py 의 L0(지금 실주문: +7% 대기·손절 25%·2배·증거금 1,000·동시 3·차단기). 고르기 = seen(24개월) · 확인 = unseen(2023~ + 상장폐지).
 자료 = data.binance.vision metrics(5분, 2021-12~) + 바이낸스 펀딩. 시각 t 에는 t−5분 이전 줄만 본다.
 특징 6: F1 미결제약정(계약 수) 24시간 변화 · F2 상위 트레이더 포지션 비율 24시간 변화 · F3 상위 포지션 − 전체 계정(로그 차) · F4 전체 계정 비율(로그) · F5 체결 주도 비율 24시간 평균(로그) · F6 마지막 펀딩비.
 쓰임 2: (가) 진입할 때 특징이 나쁜 3분의 1 이면 건너뛴다 · (나) 진입 12시간 뒤 아직 열려 있고 특징이 나쁜 3분의 1 이면 그때 값에 닫는다.
 → 6 × 2 × 양쪽 끝(큰 쪽·작은 쪽) = 24칸. 경계(3분위)와 끝은 seen 에서만 정한다. seen 합계가 가장 많이 느는 2칸만 확인한다.
 쓸 만함 = ① seen 에서 특징을 거래끼리 뒤섞은 1,000회의 「24칸 중 최고 개선」보다 큼(p < 0.10) ② unseen 합계도 늘고 낙폭이 나빠지지 않음 ③ unseen 에서 건너뛴/일찍 닫은 거래의 원래 건당 손익이 0 미만.
 셋 다 아니면 매매 판단에 넣지 않고 화면 참고로만 쓴다. 주문 없음 · 연구 전용.  실행: dump seen|unseen → fetch → run (OUTDIR 에 저장)"""
import io, json, os, sys, time, zipfile
import numpy as np, requests
D_ = os.path.dirname(os.path.abspath(__file__)); OUT = os.environ["OUTDIR"]; L0 = "L0 지금 실주문(+7%·손절25)"; HR = 3_600_000
f_ = lambda k: os.path.join(OUT, f"p1flow_{k}.json")            # noqa: E731


def dump(mode):
    src = open(os.path.join(D_, "pump1_live_exact_2026_12_23.py"), encoding="utf-8").read()
    a = '"sym": s, "why": r["why"] or "보유"}'; assert src.count(a) == 1
    src = src.replace(a, '"sym": s, "why": r["why"] or "보유", "e": float(x[1])}'); sys.argv = ["x", mode]
    g = {"__name__": "x", "__file__": os.path.join(D_, "pump1_live_exact_2026_12_23.py")}; exec(compile(src, "p1", "exec"), g)
    v, _ = g["live_cap"]([r[L0] for _, _, r in g["sigs"] if L0 in r]); v = [{**x, "sym": x["sym"].split("@")[0]} for x in v]; json.dump(v, open(f_(mode), "w")); print(mode, len(v), v[0])


def fetch():
    from concurrent.futures import ThreadPoolExecutor
    s = requests.Session(); tr = {k: json.load(open(f_(k))) for k in ("seen", "unseen")}; day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t / 1000))    # noqa: E731
    todo = sorted({(x["sym"], day(t)) for v in tr.values() for x in v for t in (x["T"] - 24 * HR, x["T"], x["T"] + 12 * HR)})

    def one(a):
        for k in range(4):
            try:
                q = s.get(f"https://data.binance.vision/data/futures/um/daily/metrics/{a[0]}/{a[0]}-metrics-{a[1]}.zip", timeout=20)
                if q.status_code == 404: return a, None
                q.raise_for_status(); zf = zipfile.ZipFile(io.BytesIO(q.content)); L = zf.read(zf.namelist()[0]).decode().splitlines(); h = L[0].split(",")
                c = [h.index(n) for n in ("create_time", "sum_open_interest", "sum_open_interest_value", "sum_toptrader_long_short_ratio", "count_long_short_ratio", "sum_taker_long_short_vol_ratio")]
                return a, [[r[c[0]]] + [float(r[j] or "nan") for j in c[1:]] for r in (x.split(",") for x in L[1:])]
            except Exception: time.sleep(1 + k)      # noqa: BLE001
        raise RuntimeError(a)
    with ThreadPoolExecutor(8) as ex: M = {"|".join(a): r for a, r in ex.map(one, todo)}
    fr = {}
    for x in {(x["sym"], x["T"]) for v in tr.values() for x in v}:
        q = s.get("https://fapi.binance.com/fapi/v1/fundingRate", params=dict(symbol=x[0], startTime=x[1] - 24 * HR, endTime=x[1] + 12 * HR, limit=100), timeout=20); fr[f"{x[0]}|{x[1]}"] = [[r["fundingTime"], float(r["fundingRate"])] for r in q.json()] if q.ok else []; time.sleep(.15)
    json.dump({"m": M, "f": fr}, open(f_("data"), "w")); print("파일", len(todo), "없음", sum(r is None for r in M.values()), "펀딩 없음", sum(not v for v in fr.values()))


def feats(x, t, d):
    rows = []
    for k in sorted({time.strftime("%Y-%m-%d", time.gmtime(u / 1000)) for u in (t - 24 * HR, t)}): rows += d["m"].get(f"{x['sym']}|{k}") or []
    iso = lambda u: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(u / 1000)); w = sorted(r for r in rows if iso(t - 25 * HR) <= r[0] <= iso(t - 300_000))    # noqa: E731
    if len(w) < 200: return None, None
    a, b = w[0], w[-1]; lg = lambda v: float(np.log(v)) if v and v > 0 else np.nan     # noqa: E731
    fr = [r for r in d["f"].get(f"{x['sym']}|{x['T']}", []) if r[0] <= t - 60_000]
    return [lg(b[1]) - lg(a[1]), lg(b[3]) - lg(a[3]), lg(b[3]) - lg(b[4]), lg(b[4]), lg(np.nanmean([r[5] for r in w])), fr[-1][1] if fr else np.nan], (b[2] / b[1] if b[1] else np.nan)


def load(k, d):
    R = []
    for x in json.load(open(f_(k))):
        A, _ = feats(x, x["T"], d); t2 = x["T"] + 12 * HR; B, px = feats(x, t2, d) if x["out"] > t2 else (None, None)
        early = 1000 * 2 * (1 - px / x["e"]) - 4 if B and px == px else None; R.append((x, A, B, early))
    return R


def cells(R):
    """(칸, 특징값, 규칙을 쓸 때 바뀌는 손익)"""
    p = np.array([r[0]["p"] for r in R]); out = []
    for j in range(6):
        out.append((("진입", j), np.array([r[1][j] if r[1] else np.nan for r in R]), -p)); e = np.array([r[3] if r[3] is not None else np.nan for r in R]); out.append((("12시간 뒤", j), np.array([r[2][j] if r[2] else np.nan for r in R]), np.nan_to_num(e - p)))
    return p, out


def pick(C):
    G = []
    for nm, v, g in C:
        ok = np.isfinite(v)
        if ok.sum() < 20: continue
        lo, hi = np.quantile(v[ok], [1 / 3, 2 / 3])
        for side, cut, m in (("작은 쪽", lo, ok & (v <= lo)), ("큰 쪽", hi, ok & (v >= hi))): G.append((float(g[m].sum()), nm, side, float(cut), int(m.sum())))
    return sorted(G, reverse=True)


def dd(R, q): o = np.argsort([r[0]["out"] for r in R]); c = np.append(0, np.cumsum(q[o])); return float((c - np.maximum.accumulate(c)).min())


def run():
    d = json.load(open(f_("data"))); N = ["미결제 24h 변화", "상위 포지션 24h 변화", "상위−전체", "전체 계정 비율", "체결 주도", "펀딩"]
    S, U = load("seen", d), load("unseen", d); p, C = cells(S); G = pick(C); rng = np.random.default_rng(7); best = []
    print("seen", len(S), "합", round(p.sum()), "자료 있음", sum(r[1] is not None for r in S), "| unseen", len(U), "합", round(sum(r[0]["p"] for r in U)), "자료 있음", sum(r[1] is not None for r in U))
    for _ in range(1000):
        i, k = rng.permutation(len(S)), []
        for nm, v, g in C:
            w = v.copy(); o = np.isfinite(v); w[o] = v[o][np.argsort(rng.random(o.sum()))]; k.append((nm, w, g))
        best.append(pick(k)[0][0])
    pu, CU = cells(U); CU = {nm: (v, g) for nm, v, g in CU}
    for n_, (gain, nm, side, cut, n) in enumerate(G):
        v, g = CU[nm]; m = np.isfinite(v) & ((v <= cut) if side == "작은 쪽" else (v >= cut)); q = pu + np.where(m, g, 0); P = float(np.mean(np.array(best) >= gain)); ok = [P < .10, q.sum() > pu.sum() and dd(U, q) >= dd(U, pu), m.any() and pu[m].mean() < 0]
        print("★" if n_ < 2 else " ", nm[0], N[nm[1]], side, f"경계 {cut:.4f} | seen {n}건 개선 {gain:+.0f} p {P:.3f} | unseen {int(m.sum())}건 개선 {q.sum() - pu.sum():+.0f} 원래 건당 {pu[m].mean() if m.any() else 0:+.0f} 낙폭 {dd(U, pu):.0f}→{dd(U, q):.0f}", ok if n_ < 2 else "")


if __name__ == "__main__": dump(sys.argv[2]) if sys.argv[1] == "dump" else {"fetch": fetch, "run": run}[sys.argv[1]]()
