"""추세 반영 「먼저 닿을 확률」 (2026-12-07 사장님 「추세를 반영해서 알려줘 앞으로 진행중인 전략인스턴스는 추세를 반영한 분석도 같이 알려줘」).

거리 공식(Fix 518)은 추세를 안 본다 → 과거 실측으로 보완:
  cache_1h_all(522종목·180일)에서 하루 1번 출발점마다 추세 상태를 매기고,
  출발가 대비 위 +u / 아래 −d 중 어느 선에 먼저 닿았는지(1시간봉 고가·저가, 같은 봉에 둘 다면 불리 쪽) 센다.
  추세 상태 = 4H 종가 vs EMA20·EMA50 · 일봉 종가 vs EMA20·EMA50 · 7일 변화 부호 (LONG 기준 「위」=1)
  같은 상태(5칸 모두 같음) → 비슷한 상태(4H 2칸 + 일봉 2칸) → 전체 순으로 표본을 넓혀 보여 준다.
  기한: 30일 안에 둘 다 안 닿으면 「미정」으로 따로 센다.
사용: py trend_barrier_prob.py SYMBOL LONG|SHORT 유리%/불리% [...]   (예: 哈基米USDT LONG 21.2/50.4 42.3/50.4)
  · LONG: 위 = 유리(본전·익절), 아래 = 불리(청산) · SHORT: 아래 = 유리, 위 = 불리 — 인자는 「유리 거리 % · 불리 거리 %」
주문 없음 · 연구/보고용.
"""
import glob, json, os, sys, urllib.parse, urllib.request
import numpy as np

D = os.path.dirname(os.path.abspath(__file__))
H = 3_600_000
HORIZON = 30 * 24


def ema(x, n):
    k = 2 / (n + 1); o = np.empty(len(x)); e = x[0]
    for i, v in enumerate(x):
        e = v if i == 0 else e + k * (v - e); o[i] = e
    return o


def states(c1h):
    """1시간 종가 배열 → 각 시점(그 시점까지 마감된 봉 기준) 추세 5칸. 4H·일봉은 1시간 종가를 4·24개마다 뽑은 근사."""
    n = len(c1h)
    out = np.zeros((n, 5), dtype=np.int8)
    c4 = c1h[3::4]; c1d = c1h[23::24]
    e4_20, e4_50 = ema(c4, 20), ema(c4, 50)
    ed20, ed50 = ema(c1d, 20), ema(c1d, 50)
    for i in range(n):
        j4 = (i + 1) // 4 - 1; jd = (i + 1) // 24 - 1
        if j4 < 50 or jd < 50 or i < 168:
            out[i] = -1; continue
        p = c1h[i]
        out[i] = (p > e4_20[j4], p > e4_50[j4], p > ed20[jd], p > ed50[jd], p > c1h[i - 168])
    return out


def load():
    data = []
    for f in sorted(glob.glob(os.path.join(D, "cache_1h_all", "*.json"))):
        rows = json.load(open(f))
        if len(rows) < 2000: continue
        a = np.array([r[:5] for r in rows], dtype=float)
        data.append((os.path.basename(f)[:-5], a))
    return data


def race(a, st, up, dn, side):
    """출발점(하루 1번)마다 (상태, 결과) — 결과 1=유리 먼저 · 0=불리 먼저 · -1=미정."""
    h, l, c = a[:, 2], a[:, 3], a[:, 4]
    res = []
    for s in range(168, len(a) - 1, 24):
        if st[s][0] < 0: continue
        p = c[s]
        hh, ll = h[s + 1:s + 1 + HORIZON], l[s + 1:s + 1 + HORIZON]
        if side == "LONG":
            fav = np.nonzero(hh >= p * (1 + up))[0]; adv = np.nonzero(ll <= p * (1 - dn))[0]
        else:
            fav = np.nonzero(ll <= p * (1 - up))[0]; adv = np.nonzero(hh >= p * (1 + dn))[0]
        f = fav[0] if len(fav) else None; d = adv[0] if len(adv) else None
        if f is None and d is None:
            r = -1 if len(hh) >= HORIZON else None
        elif d is None or (f is not None and f < d):
            r = 1
        else:
            r = 0                                         # 같은 봉이면 불리(보수)
        if r is None: continue
        sv = st[s] if side == "LONG" else 1 - st[s]       # SHORT 는 「유리 추세」 방향을 뒤집어 같은 칸으로
        res.append((tuple(int(x) for x in sv), r))
    return res


def live_state(sym, side):
    u = f"https://fapi.binance.com/fapi/v1/klines?symbol={urllib.parse.quote(sym)}&interval=1h&limit=1500"
    rows = json.load(urllib.request.urlopen(u, timeout=20))
    c = np.array([float(r[4]) for r in rows[:-1]])          # 마감 봉만
    s = states(c)[-1]
    return tuple(int(x) for x in (s if side == "LONG" else 1 - s)), c[-1]


def summarize(res, key, label):
    g = [r for s, r in res if key(s)]
    n = len(g); w = sum(1 for r in g if r == 1); lo = sum(1 for r in g if r == 0); un = n - w - lo
    dec = w + lo
    return {"label": label, "n": n, "fav_first": round(w / dec * 100, 1) if dec else None,
            "fav": w, "adv": lo, "undecided": un, "undecided_pct": round(un / n * 100, 1) if n else None}


def main():
    """인자: SYMBOL SIDE 「유리%/불리%」 여러 개 (예: 哈基米USDT LONG 76.9/51.3 21.2/50.4) — 자료는 한 번만 읽는다."""
    sym, side = sys.argv[1], sys.argv[2].upper()
    pairs = [tuple(float(v) / 100 for v in a.split("/")) for a in sys.argv[3:]]
    cur, px = live_state(sym, side)
    names = ["4H EMA20 위", "4H EMA50 위", "일봉 EMA20 위", "일봉 EMA50 위", "7일 상승"]
    if side == "SHORT":
        names = ["4H EMA20 아래", "4H EMA50 아래", "일봉 EMA20 아래", "일봉 EMA50 아래", "7일 하락"]
    print(f"{sym} {side} 현재 1H 종가 {px:g}")
    print("지금 추세: " + " · ".join(f"{n} {'✅' if v else '❌'}" for n, v in zip(names, cur)))
    data = [(a, states(a[:, 4])) for _, a in load()]
    allout = []
    for up, dn in pairs:
        res = []
        for a, st in data:
            res += race(a, st, up, dn, side)
        out = [summarize(res, lambda s: s == cur, "같은 추세(5칸 모두)"),
               summarize(res, lambda s: s[:4] == cur[:4], "비슷한 추세(4H·일봉 4칸)"),
               summarize(res, lambda s: s[2:4] == cur[2:4], "일봉만 같음"),
               summarize(res, lambda s: True, "추세 무시(전체)")]
        print(f"■ 유리 +{up*100:.1f}% / 불리 −{dn*100:.1f}%")
        for o in out:
            print(f"  {o['label']:<16} 표본 {o['n']:>6,} · 유리 먼저 {o['fav_first']}% ({o['fav']:,} : {o['adv']:,}) · 30일 미정 {o['undecided_pct']}%")
        allout.append({"up": up, "dn": dn, "rows": out})
    print(json.dumps({"sym": sym, "side": side, "state": cur, "pairs": allout}, ensure_ascii=False))


if __name__ == "__main__":
    main()
