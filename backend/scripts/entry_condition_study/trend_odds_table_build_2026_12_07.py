"""Fix 524 추세 반영 확률 표 만들기 → app/services/trend_odds_table.json (주문 없음 · 연구).

cache_1h_all(522종목·180일 1시간봉) · 하루 1번 출발점 · 추세 5칸은 app.services.trend_odds.state_bits 와 같은 정의
(UTC 정렬 4H·일봉 마감 종가의 EMA20/50 · 168시간 전 종가). 결과 = 방향·상태(5비트)·유리 격자×불리 격자마다 [유리 먼저, 불리 먼저, 30일 미정] 건수.
"""
import glob, json, os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from app.services import trend_odds as T

D = os.path.dirname(os.path.abspath(__file__))
H, H4, D1 = 3_600_000, 14_400_000, 86_400_000
HZ = 30 * 24
FG = np.array(T.FAV_GRID) / 100
AG = np.array(T.ADV_GRID) / 100


def ema_arr(x, n):
    a = 2 / (n + 1); o = np.empty(len(x)); e = None
    for i, v in enumerate(x):
        e = v if e is None else a * v + (1 - a) * e; o[i] = e
    return o


def closes_by(t, c, span):
    """UTC 정렬 span 봉: (봉 끝 시각 배열, 종가 배열) — 1시간봉이 다 찬 봉만."""
    k = t // span
    ends, cl = [], []
    i = 0
    n = len(t)
    while i < n:
        j = i
        while j + 1 < n and k[j + 1] == k[i]:
            j += 1
        if j - i + 1 == span // H:
            ends.append((k[i] + 1) * span); cl.append(c[j])
        i = j + 1
    return np.array(ends), np.array(cl)


def main():
    tab = {"LONG": {}, "SHORT": {}}
    def cell(side, key):
        g = tab[side].get(key)
        if g is None:
            g = np.zeros((len(FG), len(AG), 3), dtype=np.int64); tab[side][key] = g
        return g
    files = sorted(glob.glob(os.path.join(D, "cache_1h_all", "*.json")))
    starts = 0
    for f in files:
        a = np.array([r[:5] for r in json.load(open(f))], dtype=float)
        if len(a) < 1500:
            continue
        t = a[:, 0].astype(np.int64); h, l, c = a[:, 2], a[:, 3], a[:, 4]
        e4t, c4 = closes_by(t, c, H4); edt, cd = closes_by(t, c, D1)
        if len(c4) < 60 or len(cd) < 55:
            continue
        e4_20, e4_50, ed20, ed50 = ema_arr(c4, 20), ema_arr(c4, 50), ema_arr(cd, 20), ema_arr(cd, 50)
        for s in range(168, len(a) - 1, 24):
            now = t[s] + H                                   # 봉 s 마감 시각
            j4 = np.searchsorted(e4t, now, side="right") - 1
            jd = np.searchsorted(edt, now, side="right") - 1
            if j4 < 49 or jd < 49:
                continue
            p = c[s]
            up = (p > e4_20[j4], p > e4_50[j4], p > ed20[jd], p > ed50[jd], p > c[s - 168])
            hh, ll = h[s + 1:s + 1 + HZ], l[s + 1:s + 1 + HZ]
            full = len(hh) >= HZ
            cmh = np.maximum.accumulate(hh); ncml = -np.minimum.accumulate(ll)
            starts += 1
            for side in ("LONG", "SHORT"):
                if side == "LONG":
                    fi = np.searchsorted(cmh, p * (1 + FG), side="left")
                    ai = np.searchsorted(ncml, -p * (1 - AG), side="left")
                    key = "".join(str(int(u)) for u in up)
                else:
                    fi = np.searchsorted(ncml, -p * (1 - FG), side="left")
                    ai = np.searchsorted(cmh, p * (1 + AG), side="left")
                    key = "".join(str(int(not u)) for u in up)
                L = len(hh)
                F = fi[:, None]; A = ai[None, :]
                fav = (F < A) & (F < L)
                adv = (A <= F) & (A < L)
                und = (F >= L) & (A >= L)
                g = cell(side, key)
                g[:, :, 0] += fav; g[:, :, 1] += adv
                if full:
                    g[:, :, 2] += und
                else:                                        # 기한이 다 안 찬 미정은 뺀다(결과 모름)
                    pass
    out = {"fav_grid": list(T.FAV_GRID), "adv_grid": list(T.ADV_GRID), "horizon_days": 30, "starts": starts,
           "source": "cache_1h_all 522종목 2026-06-06~12-01 · trend_odds_table_build_2026_12_07.py",
           "LONG": {k: v.tolist() for k, v in sorted(tab["LONG"].items())},
           "SHORT": {k: v.tolist() for k, v in sorted(tab["SHORT"].items())}}
    dst = os.path.join(D, "..", "..", "app", "services", "trend_odds_table.json")
    json.dump(out, open(dst, "w", encoding="utf-8"), separators=(",", ":"))
    print("starts", starts, "bytes", os.path.getsize(dst))


if __name__ == "__main__":
    main()
