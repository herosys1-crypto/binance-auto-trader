"""C3(동시 급락 뒤 과매도 LONG + BTC SHORT 절반)를 안 본 구간 2020-03~2023-12 1시간봉에 그대로 — 사전등록(결과 보기 전 커밋).

본 구간 2024~26: 63건 · 7개 중 6개 통과(이긴 달만 미달 — 거래 없는 달이 많음). 값은 하나도 바꾸지 않는다.
합격(모두): U1 비용 뒤 건당 평균 > 0 이고 급락 사건(3일 안 = 한 사건) 묶음 부트스트랩 90% 하한 > 0
            U2 같은 시각·같은 수를 그때 대상 종목(거래대금 상위 40)에서 무작위로 고른 LONG(같은 청산·헤지) 300회보다 평균이 90백분위 이상
            U3 해마다(2020~2023, 거래 5건 이상인 해) 평균 플러스가 3/4 이상 · U4 낙폭 ≤ 25%
하나라도 떨어지면 그림자도 만들지 않는다. 다 붙으면 그림자 후보로만 보고한다.
실행: PANEL1H=<2020~2023 판> A=2020-03-01 Z=2024-01-01 py -3.14 …   (A/Z 를 바꾸면 본 구간 대조)
"""
import concurrent.futures as cf, json, os, sys, warnings
import numpy as np
warnings.filterwarnings("ignore"); np.seterr(all="ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_six_logics_study_2026_12_27 as M

G = {}


def rand_run(seed):
    """실제 진입 시각·건수 그대로, 종목만 그때 상위 40 가운데 무작위(이미 든 종목·7일 쉬는 종목 제외)."""
    P, ev, a, z = G["P"], G["ev"], G["a"], G["z"]; g = np.random.default_rng(seed); C, X = P["C"], P["x"]; btc = P["syms"].index("BTCUSDT"); out = []; busy = {}
    for i, k in ev:
        s = i - 1; ids = np.where(X["ok31"][s] & (X["liq"][s] >= 2e7))[0]; ids = ids[ids != btc]; ids = ids[np.argsort(-X["liq"][s, ids], kind="stable")][:40]
        ids = [j for j in ids if busy.get(j, 0) <= i]
        for j in g.choice(ids, min(k, len(ids)), replace=False):
            r, e = trade(P, i, int(j), btc); out.append(r); busy[int(j)] = e + 168
    return float(np.mean(out))


def trade(P, i, j, btc):
    """한 벌: i 시가 진입 → 규칙대로 청산. 비용·펀딩·BTC 헤지 절반 포함 (진입 명목 대비)."""
    O, C, B = P["O"], P["C"], P["bar"]; e = O[i, j]; f = 0.0; t = i; stop = False; last = e
    while True:
        f -= B[t, j] * last / e - 0.5 * B[t, btc] * O[t, btc] / O[i, btc]
        if np.isfinite(C[t, j]):
            last = C[t, j]
        r = last / e - 1; t += 1; stop = r <= -0.10
        if stop or r >= 0.15 or t - i >= 48 or t >= len(C) - 1 or t > P["end"][j]:
            break
    x = O[t, j] if np.isfinite(O[t, j]) else last
    h = O[t, btc] / O[i, btc]
    return float(x / e - 1 - 0.001 - x / e * (0.002 if stop else 0.001) - 0.5 * (h - 1) - 0.0005 - 0.0005 * h + f), t


def main():
    P = M.hourly(); a, z = (M.day(os.environ[k]) * 24 - P["t0"] for k in ("A", "Z")); z = min(z, len(P["C"]) - 60); btc = P["syms"].index("BTCUSDT")
    E, K = M.run_lots("C3", P, 0.001, 0, a, z); E2, _ = M.run_lots("C3", P, 0.002, 0, a, z); E3, _ = M.run_lots("C3", P, 0.001, 1, a, z)
    tr = sorted((x[1], x[0]) for x in K.trades); r = np.array([trade(P, i, j, btc)[0] for i, j in tr])
    ev = {}
    for i, _ in tr:
        ev[i] = ev.get(i, 0) + 1
    G.update(P=P, ev=sorted(ev.items()), a=a, z=z); hrs = np.array([i for i, _ in tr]); cl = np.concatenate([[0], np.cumsum(np.diff(hrs) > 72)]); n = cl[-1] + 1
    g = np.random.default_rng(7); by = [r[cl == c] for c in range(n)]; bs = [np.concatenate([by[c] for c in g.integers(0, n, n)]).mean() for _ in range(4000)]
    rnd = np.array([rand_run(s) for s in range(300)]); yr = (hrs + P["t0"]).astype("datetime64[h]").astype("datetime64[Y]")
    ys = {str(y): (int((yr == y).sum()), round(float(r[yr == y].mean()) * 100, 2)) for y in np.unique(yr)}; st = M.stats(E, M.day(os.environ["A"]), 1)
    big = [v[1] > 0 for v in ys.values() if v[0] >= 5]; lo = float(np.percentile(bs, 5)); pc = float((rnd < r.mean()).mean() * 100)
    print("거래", len(r), "사건", n, "승률", round(float((r > 0).mean()), 3), "건당%", round(float(r.mean()) * 100, 2), "90%하한", round(lo * 100, 2), "중앙값", round(float(np.median(r)) * 100, 2))
    print("무작위 평균%", round(float(rnd.mean()) * 100, 2), "실제 백분위", round(pc, 1), "| 해별", ys); print("자산", st, "비용2배", M.stats(E2, 0, 1)["cagr"], "하루늦게", M.stats(E3, 0, 1)["cagr"])
    print("사건별 건당%", [(str((hrs[cl == c][0] + P["t0"]).astype("datetime64[h]").astype("datetime64[D]")), len(by[c]), round(float(by[c].mean()) * 100, 1)) for c in range(n)])
    print("U1", bool(r.mean() > 0 and lo > 0), "U2", pc >= 90, "U3", bool(big and np.mean(big) >= 0.75), "U4", st["dd"] <= 0.25)


if __name__ == "__main__":
    main()
